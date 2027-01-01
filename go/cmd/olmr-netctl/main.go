// Command omlr-netctl is the standalone CLI of the Go net port (P2.1).
//
// It is a library + CLI coexistence tool: it never touches the production
// config/state unless explicit paths are passed and it does not take over
// production from Python net/ (switch-over is P2.3/P4).
//
// Usage:
//
//	omlr-netctl genconfig --config <path> --state <path> [--ports k=v[,k=v]] [--enhanced-mode fake-ip|redir-host]
//	omlr-netctl genconfig < input.json            # dual-run stdin mode (JSON/YAML)
//	omlr-netctl validate-config <path>
//	omlr-netctl parse-links <file|-> [--json]
//	omlr-netctl state show <path>
//
// Stdin JSON shape for `genconfig`:
//
//	{"config": {"bindings": {...}, "nodes": [...], "subscriptions": [...]},
//	 "state": {"secret": "..."},
//	 "ports": {"muse": 7999},          # optional
//	 "enhanced_mode": "fake-ip"}       # optional
package main

import (
	"bytes"
	"encoding/json"
	"flag"
	"fmt"
	"io"
	"os"
	"path/filepath"
	"strconv"
	"strings"

	"gopkg.in/yaml.v3"

	"neko-olmr/go/internal/genconfig"
	"neko-olmr/go/internal/linkparser"
	"neko-olmr/go/internal/netlayer"
	"neko-olmr/go/internal/store"
	"neko-olmr/go/internal/svcgen"
)

const usage = `usage: omlr-netctl <command> [args]
commands:
  genconfig [--config <path> --state <path>] [--ports k=v[,k=v]] [--enhanced-mode fake-ip|redir-host]
      With --config/--state renders mihomo YAML from those files.
      Without them reads {"config","state","ports","enhanced_mode"} from stdin
      (JSON or YAML); with no stdin it renders the built-in minimal input.
  validate-config <path>
      Validates a config YAML file with store.ValidateConfig; prints ok or the error.
  parse-links <file|-> [--json]
      Parses share links: default prints the mihomo proxies: YAML section;
      --json prints {"proxies","subscriptions","duplicates","errors"}.
  state show <path>
      Prints a state.json file in canonical form (sorted keys, 2-space indent, no HTML escaping).
  svc render --target systemd|launchd|windows --service gateway|mihomo|oxr-serve|oxr-model|pvl-serve
             [--home DIR] [--user USER] [--repo DIR] [--venv-python PATH] [--mihomo-bin PATH] [--out FILE]
      Renders the service template to stdout (or --out FILE). Never runs system commands.
  svc install --target … --service … [--dir DIR] [--dry-run] [--home DIR] [--user USER] ...
      Prints the target path and the install commands (dry-run by default); with --dir writes
      the template file into DIR. Never executes systemctl/launchctl/schtasks.
  svc uninstall --target … --service … [--dir DIR] [--dry-run] [--home DIR] [--user USER] ...
      Prints the uninstall commands. Never executes system commands.
  net status|start|stop|restart|ensure [--state-dir DIR]
      Drives the Go netlayer (mihomo lifecycle). Prints canonical JSON status;
      status/ensure/start always report the degraded state as JSON (exit 0 for
      status even when available=false).`

func main() {
	if len(os.Args) < 2 {
		fmt.Fprintln(os.Stderr, usage)
		os.Exit(2)
	}
	var err error
	switch os.Args[1] {
	case "genconfig":
		err = runGenconfigCmd(os.Args[2:], os.Stdin, os.Stdout)
	case "validate-config":
		err = runValidateConfig(os.Args[2:], os.Stdout)
	case "parse-links":
		err = runParseLinks(os.Args[2:], os.Stdin, os.Stdout)
	case "state":
		if len(os.Args) < 4 || os.Args[2] != "show" {
			fmt.Fprintln(os.Stderr, usage)
			os.Exit(2)
		}
		err = runStateShow(os.Args[3], os.Stdout)
	case "svc":
		err = runSvcCmd(os.Args[2:], os.Stdout)
	case "net":
		err = runNetCmd(os.Args[2:], os.Stdout)
	case "-h", "--help", "help":
		fmt.Fprintln(os.Stdout, usage)
		return
	default:
		fmt.Fprintln(os.Stderr, usage)
		os.Exit(2)
	}
	if err != nil {
		fmt.Fprintf(os.Stderr, "omlr-netctl: %v\n", err)
		os.Exit(1)
	}
}

// --- genconfig --------------------------------------------------------------

type portsFlag map[string]int

func (p portsFlag) String() string { return "" }

func (p portsFlag) Set(value string) error {
	for _, part := range strings.Split(value, ",") {
		part = strings.TrimSpace(part)
		if part == "" {
			continue
		}
		key, num, ok := strings.Cut(part, "=")
		if !ok || strings.TrimSpace(key) == "" {
			return fmt.Errorf("ports 需要 k=v 形式，实际是 %q", part)
		}
		port, err := strconv.Atoi(strings.TrimSpace(num))
		if err != nil {
			return fmt.Errorf("ports.%s 必须是整数，实际是 %q", key, num)
		}
		p[strings.TrimSpace(key)] = port
	}
	return nil
}

func runGenconfigCmd(args []string, in io.Reader, out io.Writer) error {
	fs := flag.NewFlagSet("genconfig", flag.ContinueOnError)
	fs.SetOutput(io.Discard)
	configPath := fs.String("config", "", "config YAML path")
	statePath := fs.String("state", "", "state JSON/YAML path")
	enhancedMode := fs.String("enhanced-mode", "fake-ip", "fake-ip|redir-host")
	ports := portsFlag{}
	fs.Var(ports, "ports", "k=v[,k=v] listener port overrides (repeatable)")
	if err := fs.Parse(args); err != nil {
		return err
	}

	if *configPath != "" || *statePath != "" {
		if *configPath == "" || *statePath == "" {
			return fmt.Errorf("--config 与 --state 必须同时提供")
		}
		config, err := parseOrderedFile(*configPath)
		if err != nil {
			return err
		}
		state, err := parseOrderedFile(*statePath)
		if err != nil {
			return err
		}
		var portOverrides map[string]int
		if len(ports) > 0 {
			portOverrides = map[string]int(ports)
		}
		cfg, err := genconfig.GenerateConfig(config, state, portOverrides, *enhancedMode)
		if err != nil {
			return err
		}
		_, err = io.WriteString(out, genconfig.RenderYAML(cfg))
		return err
	}
	return runGenconfig(in, out)
}

func parseOrderedFile(path string) (*genconfig.OrderedMap, error) {
	data, err := os.ReadFile(path)
	if err != nil {
		return nil, fmt.Errorf("无法读取 %s：%v", path, err)
	}
	return genconfig.ParseOrderedYAML(data)
}

func runGenconfig(in io.Reader, out io.Writer) error {
	data, err := readStdin(in)
	if err != nil {
		return err
	}
	var (
		config       *genconfig.OrderedMap
		state        *genconfig.OrderedMap
		ports        map[string]int
		enhancedMode = "fake-ip"
	)
	if len(strings.TrimSpace(string(data))) == 0 {
		config, state = minimalInput()
	} else {
		root, err := genconfig.ParseOrderedYAML(data)
		if err != nil {
			return err
		}
		config, state, ports, enhancedMode, err = decodeInput(root)
		if err != nil {
			return err
		}
	}
	cfg, err := genconfig.GenerateConfig(config, state, ports, enhancedMode)
	if err != nil {
		return err
	}
	_, err = io.WriteString(out, genconfig.RenderYAML(cfg))
	return err
}

func readStdin(in io.Reader) ([]byte, error) {
	if file, ok := in.(*os.File); ok {
		info, err := file.Stat()
		if err == nil && info.Mode()&os.ModeCharDevice != 0 {
			// Terminal: do not block waiting for input; use built-in minimal input.
			return nil, nil
		}
	}
	return io.ReadAll(in)
}

func minimalInput() (*genconfig.OrderedMap, *genconfig.OrderedMap) {
	bindings := genconfig.NewOrderedMap()
	muse := genconfig.NewOrderedMap()
	muse.Set("node", "")
	bindings.Set("muse", muse)
	config := genconfig.NewOrderedMap()
	config.Set("bindings", bindings)
	config.Set("nodes", []any{})
	config.Set("subscriptions", []any{})
	state := genconfig.NewOrderedMap()
	state.Set("secret", strings.Repeat("00", 32))
	return config, state
}

func decodeInput(root *genconfig.OrderedMap) (*genconfig.OrderedMap, *genconfig.OrderedMap, map[string]int, string, error) {
	config, state, ports, enhancedMode := (*genconfig.OrderedMap)(nil), (*genconfig.OrderedMap)(nil), map[string]int(nil), "fake-ip"

	configVal, hasConfig := root.Get("config")
	if !hasConfig {
		return nil, nil, nil, "", fmt.Errorf("stdin 缺少 config 字段")
	}
	config, ok := configVal.(*genconfig.OrderedMap)
	if !ok {
		return nil, nil, nil, "", fmt.Errorf("config 必须是映射")
	}
	stateVal, hasState := root.Get("state")
	if !hasState {
		return nil, nil, nil, "", fmt.Errorf("stdin 缺少 state 字段")
	}
	state, ok = stateVal.(*genconfig.OrderedMap)
	if !ok {
		return nil, nil, nil, "", fmt.Errorf("state 必须是映射")
	}
	if portsVal, hasPorts := root.Get("ports"); hasPorts && portsVal != nil {
		portsMap, ok := portsVal.(*genconfig.OrderedMap)
		if !ok {
			return nil, nil, nil, "", fmt.Errorf("ports 必须是映射")
		}
		ports = make(map[string]int, portsMap.Len())
		for _, name := range portsMap.Keys() {
			value, _ := portsMap.Get(name)
			var port int
			switch v := value.(type) {
			case int64:
				port = int(v)
			case int:
				port = v
			default:
				return nil, nil, nil, "", fmt.Errorf("ports.%s 必须是整数", name)
			}
			ports[name] = port
		}
	}
	if modeVal, hasMode := root.Get("enhanced_mode"); hasMode && modeVal != nil {
		mode, ok := modeVal.(string)
		if !ok {
			return nil, nil, nil, "", fmt.Errorf("enhanced_mode 必须是字符串")
		}
		enhancedMode = mode
	}
	return config, state, ports, enhancedMode, nil
}

// --- validate-config --------------------------------------------------------

func runValidateConfig(args []string, out io.Writer) error {
	if len(args) != 1 {
		return fmt.Errorf("用法: validate-config <path>")
	}
	raw, err := os.ReadFile(args[0])
	if err != nil {
		return fmt.Errorf("无法读取配置文件 %s：%v", args[0], err)
	}
	var decoded any
	if err := yaml.Unmarshal(raw, &decoded); err != nil {
		return fmt.Errorf("配置解析失败（%s）：%v", args[0], err)
	}
	if decoded == nil {
		return fmt.Errorf("配置文件为空：%s", args[0])
	}
	if _, err := store.ValidateConfig(decoded); err != nil {
		return err
	}
	_, err = fmt.Fprintln(out, "ok")
	return err
}

// --- parse-links ------------------------------------------------------------

func runParseLinks(args []string, in io.Reader, out io.Writer) error {
	asJSON := false
	path := ""
	for _, arg := range args {
		switch arg {
		case "--json":
			asJSON = true
		case "-h", "--help":
			return fmt.Errorf("用法: parse-links <file|-> [--json]")
		default:
			if path != "" {
				return fmt.Errorf("用法: parse-links <file|-> [--json]")
			}
			path = arg
		}
	}
	if path == "" {
		return fmt.Errorf("用法: parse-links <file|-> [--json]")
	}
	var (
		raw []byte
		err error
	)
	if path == "-" {
		raw, err = io.ReadAll(in)
	} else {
		raw, err = os.ReadFile(path)
	}
	if err != nil {
		return fmt.Errorf("无法读取 %s：%v", path, err)
	}
	result := linkparser.ParseText(string(raw))

	if !asJSON {
		for _, lerr := range result.Errors {
			fmt.Fprintf(os.Stderr, "line %s: %s\n", lerr.Line, lerr.Message)
		}
		_, err = io.WriteString(out, result.ToYAML())
		return err
	}

	proxies := make([]map[string]any, 0, len(result.Proxies))
	for _, proxy := range result.Proxies {
		proxies = append(proxies, proxy.ToMap())
	}
	subscriptions := result.Subscriptions
	if subscriptions == nil {
		subscriptions = []string{}
	}
	duplicates := make([]map[string]any, 0, len(result.Duplicates))
	for _, dup := range result.Duplicates {
		duplicates = append(duplicates, map[string]any{
			"key":        dup.Key,
			"name":       dup.Name,
			"first_line": dup.FirstLine,
			"line":       dup.Line,
		})
	}
	errorsList := make([]map[string]any, 0, len(result.Errors))
	for _, lerr := range result.Errors {
		errorsList = append(errorsList, map[string]any{
			"kind":    string(lerr.Kind),
			"message": lerr.Message,
			"scheme":  lerr.Scheme,
			"line":    lerr.Line,
		})
	}
	payload := map[string]any{
		"proxies":       proxies,
		"subscriptions": subscriptions,
		"duplicates":    duplicates,
		"errors":        errorsList,
	}
	return writeCanonicalJSON(out, payload)
}

// --- state show -------------------------------------------------------------

func runStateShow(path string, out io.Writer) error {
	raw, err := os.ReadFile(path)
	if err != nil {
		return fmt.Errorf("无法读取状态文件 %s：%v", path, err)
	}
	if strings.TrimSpace(string(raw)) == "" {
		return fmt.Errorf("运行时状态文件为空：%s", path)
	}
	dec := json.NewDecoder(bytes.NewReader(raw))
	dec.UseNumber()
	var decoded any
	if err := dec.Decode(&decoded); err != nil {
		return fmt.Errorf("状态 JSON 解析失败（%s）：%v", path, err)
	}
	if _, ok := decoded.(map[string]any); !ok {
		return fmt.Errorf("运行时状态根必须是映射：%s", path)
	}
	return writeCanonicalJSON(out, decoded)
}

// writeCanonicalJSON mirrors Python json.dumps(..., ensure_ascii=False, indent=2,
// sort_keys=True) + "\n": Go's encoder sorts map keys, keeps unicode readable
// when SetEscapeHTML(false), and appends a trailing newline.
func writeCanonicalJSON(out io.Writer, value any) error {
	var buf bytes.Buffer
	enc := json.NewEncoder(&buf)
	enc.SetEscapeHTML(false)
	enc.SetIndent("", "  ")
	if err := enc.Encode(value); err != nil {
		return err
	}
	_, err := out.Write(buf.Bytes())
	return err
}

// --- svc --------------------------------------------------------------------

func defaultHome() string {
	if h, err := os.UserHomeDir(); err == nil && h != "" {
		return h
	}
	return os.Getenv("HOME")
}

func runSvcCmd(args []string, out io.Writer) error {
	if len(args) < 1 {
		return fmt.Errorf("用法: svc render|install|uninstall ...")
	}
	action := args[0]
	fs := flag.NewFlagSet("svc "+action, flag.ContinueOnError)
	fs.SetOutput(io.Discard)
	targetFlag := fs.String("target", "", "systemd|launchd|windows")
	serviceName := fs.String("service", "", "gateway|mihomo|oxr-serve|oxr-model|pvl-serve")
	home := fs.String("home", defaultHome(), "user home directory")
	userFlag := fs.String("user", "", "windows user name")
	repo := fs.String("repo", "", "NekoOLMR repo path")
	venvPython := fs.String("venv-python", "", "venv python path")
	mihomoBin := fs.String("mihomo-bin", "", "mihomo binary path for launchd")
	dir := fs.String("dir", "", "directory to write the template into")
	outPath := fs.String("out", "", "output file for render")
	dryRun := fs.Bool("dry-run", true, "print commands only (system commands are never executed)")
	if err := fs.Parse(args[1:]); err != nil {
		return err
	}
	_ = *dryRun // svc never executes system commands, with or without --dry-run

	target := svcgen.Target(*targetFlag)
	switch target {
	case svcgen.TargetSystemd, svcgen.TargetLaunchd, svcgen.TargetWindows:
	default:
		return fmt.Errorf("未知 --target %q（支持 systemd|launchd|windows）", *targetFlag)
	}

	h := *home
	r := *repo
	if r == "" {
		r = h + "/Projects/NekoOLMR"
	}
	vp := *venvPython
	if vp == "" {
		vp = h + "/.venvs/oxr/bin/python"
	}
	mb := *mihomoBin
	if mb == "" {
		mb = "/opt/homebrew/bin/mihomo"
	}
	user := *userFlag
	if user == "" {
		user = svcgen.WindowsUserFromHome(h)
	}

	var svc *svcgen.Service
	for _, candidate := range svcgen.DefaultServices(h, r, vp, mb, "") {
		if candidate.Name == *serviceName {
			c := candidate
			svc = &c
			break
		}
	}
	if svc == nil {
		return fmt.Errorf("未知 --service %q（支持 gateway|mihomo|oxr-serve|oxr-model|pvl-serve）", *serviceName)
	}

	render := func() (string, error) {
		if target == svcgen.TargetWindows {
			return svcgen.RenderWindows(*svc, user), nil
		}
		return svcgen.Render(*svc, target, h)
	}

	switch action {
	case "render":
		rendered, err := render()
		if err != nil {
			return err
		}
		if *outPath != "" {
			path, err := svcgen.WriteFile(filepath.Dir(*outPath), filepath.Base(*outPath), rendered)
			if err != nil {
				return err
			}
			_, err = fmt.Fprintln(out, path)
			return err
		}
		_, err = io.WriteString(out, rendered)
		return err
	case "install":
		rendered, err := render()
		if err != nil {
			return err
		}
		path := svcgen.InstallFilePath(*svc, target, h, user)
		if *dir != "" {
			written, err := svcgen.WriteFile(*dir, svcgen.FileName(*svc, target), rendered)
			if err != nil {
				return err
			}
			path = written
		}
		if _, err := fmt.Fprintf(out, "target=%s\n", path); err != nil {
			return err
		}
		for _, cmd := range svcgen.InstallPlan(*svc, target, h) {
			if _, err := fmt.Fprintln(out, cmd); err != nil {
				return err
			}
		}
		return nil
	case "uninstall":
		for _, cmd := range svcgen.UninstallPlan(*svc, target, h) {
			if _, err := fmt.Fprintln(out, cmd); err != nil {
				return err
			}
		}
		return nil
	default:
		return fmt.Errorf("未知 svc 动作 %q（支持 render|install|uninstall）", action)
	}
}

// --- net --------------------------------------------------------------------

func runNetCmd(args []string, out io.Writer) error {
	if len(args) < 1 {
		return fmt.Errorf("用法: net status|start|stop|restart|ensure [--state-dir DIR]")
	}
	action := args[0]
	switch action {
	case "status", "start", "stop", "restart", "ensure":
	default:
		return fmt.Errorf("未知 net 动作 %q（支持 status|start|stop|restart|ensure）", action)
	}
	fs := flag.NewFlagSet("net "+action, flag.ContinueOnError)
	fs.SetOutput(io.Discard)
	stateDir := fs.String("state-dir", "", "override netlayer state directory")
	if err := fs.Parse(args[1:]); err != nil {
		return err
	}
	if fs.NArg() > 0 {
		return fmt.Errorf("net %s: 多余的参数 %q", action, fs.Arg(0))
	}
	layer := netlayer.NewNetLayer()
	if *stateDir != "" {
		layer.SetStateDir(*stateDir)
	}
	var result map[string]any
	switch action {
	case "status":
		result = layer.Status()
	case "ensure":
		result = layer.EnsureRunning()
	default:
		result = layer.Action(action)
	}
	return writeCanonicalJSON(out, result)
}
