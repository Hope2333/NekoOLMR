// Package genconfig is the Go port of net/genconfig.py: turn the store config
// and runtime state into the mihomo configuration dictionary, render it to
// YAML, write it atomically, and validate it with `mihomo -t`.
//
// Security red line (same as Python): every listening port binds 127.0.0.1
// explicitly (top-level bind-address plus per-listener listen + bind-address);
// mihomo's default listener listen is 0.0.0.0 (= LAN exposure).
package genconfig

import (
	"bytes"
	"context"
	"errors"
	"fmt"
	"os"
	"os/exec"
	"path/filepath"
	"strings"
	"time"

	"neko-olmr/go/internal/constants"
	"neko-olmr/go/internal/store"
)

// --- Constants (net/genconfig.py:60-69) -------------------------------------

const (
	MixedPort        = 7890
	ControllerAddr   = "127.0.0.1:9090"
	ListenerBasePort = 7891
	ProviderInterval = 86400
	BindAddress      = "127.0.0.1"
	ConfigFilename   = "mihomo.yaml"

	FileMode os.FileMode = 0o600
	DirMode  os.FileMode = 0o700

	MihomoBinaryName   = "mihomo"
	MihomoBinEnv       = constants.MihomoBinEnv
	LegacyMihomoBinEnv = "NEKOROUTER_MIHOMO_BIN"
	GetMihomoScript    = "bin/get-mihomo.sh"
)

// DNSNameservers mirrors net/genconfig.py DNS_NAMESERVERS.
var DNSNameservers = []string{"223.5.5.5", "119.29.29.29"}

// EnhancedModes mirrors net/genconfig.py ENHANCED_MODES.
var EnhancedModes = []string{"fake-ip", "redir-host"}

// header is a byte-for-byte copy of net/genconfig.py:72 _HEADER (Chinese kept).
const header = "# NekoRouter 生成的 mihomo 配置 — 由 net/genconfig.py 生成，勿手改。\n" +
	"# 安全红线：所有监听端口显式绑定 127.0.0.1（顶层 bind-address 兜底 + 每 listener 显式写死）；\n" +
	"# mihomo 的 listener listen 缺省绑 0.0.0.0（= LAN 暴露），故每个 listener 必须显式写 127.0.0.1。\n" +
	"# DNS enhanced-mode: fake-ip — 代理绑定的域查询由节点侧解析，CN DNS 不再看到；\n" +
	"# direct 绑定域名仍经 nameserver 解析（直连固有）。若 mihomo 不支持 fake-ip，\n" +
	"# 验证门自动回退 enhanced-mode: redir-host 并记录回退。\n"

// --- Errors (net/genconfig.py:83) -------------------------------------------

// GenConfigError is the readable error type of the genconfig layer (mirrors
// Python GenConfigError / ValueError failures from this module).
type GenConfigError struct {
	Message string
}

func (e *GenConfigError) Error() string { return e.Message }

func genConfigErrorf(format string, args ...any) *GenConfigError {
	return &GenConfigError{Message: fmt.Sprintf(format, args...)}
}

// --- Result type (net/genconfig.py:89) --------------------------------------

// ValidationResult is the outcome of `mihomo -t`. Fallback=true means the
// config was switched from fake-ip to redir-host; EnhancedMode is the final
// effective mode.
type ValidationResult struct {
	OK           bool
	Output       string
	Fallback     bool
	EnhancedMode string
}

// --- Low-level helpers (net/genconfig.py:102-149) ---------------------------

func expandUser(path string) string {
	if path == "~" || strings.HasPrefix(path, "~/") || strings.HasPrefix(path, "~\\") {
		home, err := os.UserHomeDir()
		if err != nil {
			return path
		}
		if path == "~" {
			return home
		}
		return filepath.Join(home, path[2:])
	}
	return path
}

func pyReprString(s string) string {
	quote := byte('\'')
	if strings.ContainsRune(s, '\'') && !strings.ContainsRune(s, '"') {
		quote = '"'
	}
	var b strings.Builder
	b.WriteByte(quote)
	for _, r := range s {
		switch r {
		case '\\':
			b.WriteString(`\\`)
		case '\n':
			b.WriteString(`\n`)
		case '\r':
			b.WriteString(`\r`)
		case '\t':
			b.WriteString(`\t`)
		default:
			if r == rune(quote) {
				b.WriteByte('\\')
			}
			b.WriteRune(r)
		}
	}
	b.WriteByte(quote)
	return b.String()
}

// atomicWrite writes text via a same-directory temp file + rename and forces
// mode regardless of umask; parent directories are created with 0700.
func atomicWrite(path, text string, mode os.FileMode) error {
	parent := filepath.Dir(path)
	if err := os.MkdirAll(parent, DirMode); err != nil {
		return genConfigErrorf("无法创建/设置目录 %s（权限 %04o）：%v", parent, DirMode.Perm(), err)
	}
	if err := os.Chmod(parent, DirMode); err != nil {
		return genConfigErrorf("无法创建/设置目录 %s（权限 %04o）：%v", parent, DirMode.Perm(), err)
	}
	tmp, err := os.CreateTemp(parent, "."+filepath.Base(path)+".*.tmp")
	if err != nil {
		return genConfigErrorf("无法创建临时文件（目录 %s）：%v", parent, err)
	}
	tmpName := tmp.Name()
	cleanup := func() { _ = os.Remove(tmpName) }
	if _, err := tmp.WriteString(text); err != nil {
		_ = tmp.Close()
		cleanup()
		return genConfigErrorf("无法写入临时文件 %s：%v", tmpName, err)
	}
	if err := tmp.Sync(); err != nil {
		_ = tmp.Close()
		cleanup()
		return genConfigErrorf("无法写入临时文件 %s：%v", tmpName, err)
	}
	if err := tmp.Close(); err != nil {
		cleanup()
		return genConfigErrorf("无法写入临时文件 %s：%v", tmpName, err)
	}
	if err := os.Chmod(tmpName, mode); err != nil {
		cleanup()
		return genConfigErrorf("无法设置文件权限 %s（权限 %04o）：%v", tmpName, mode.Perm(), err)
	}
	if err := os.Rename(tmpName, path); err != nil {
		cleanup()
		return genConfigErrorf("无法落盘 %s：%v", path, err)
	}
	if err := os.Chmod(path, mode); err != nil {
		return genConfigErrorf("无法设置文件权限 %s（权限 %04o）：%v", path, mode.Perm(), err)
	}
	return nil
}

// assignListenerPorts assigns listener ports (default 7891+index) and checks
// uniqueness, collision with mixed-port and range 1-65535.
func assignListenerPorts(bindings *OrderedMap, ports map[string]int) (map[string]int, error) {
	names := bindings.Keys()
	assigned := make(map[string]int, len(names))
	seen := make(map[int]bool, len(names))
	for index, name := range names {
		var port int
		if ports != nil {
			value, ok := ports[name]
			if !ok {
				return nil, genConfigErrorf(
					"listener 端口必须是不重复的整数（1-65535），bindings.%s=None", name)
			}
			port = value
		} else {
			port = ListenerBasePort + index
		}
		if port < 1 || port > 65535 {
			return nil, genConfigErrorf(
				"listener 端口必须是不重复的整数（1-65535），bindings.%s=%d", name, port)
		}
		if seen[port] || port == MixedPort {
			return nil, genConfigErrorf(
				"listener 端口重复或与 mixed-port 冲突：%d（bindings.%s）", port, name)
		}
		seen[port] = true
		assigned[name] = port
	}
	return assigned, nil
}

// --- Generation (net/genconfig.py:152-237) ---------------------------------

func sliceContains(list []string, target string) bool {
	for _, item := range list {
		if item == target {
			return true
		}
	}
	return false
}

func asOrderedInput(config *OrderedMap, key string) (*OrderedMap, error) {
	value, exists := config.Get(key)
	if !exists {
		return nil, genConfigErrorf("config[%s] 缺失", pyReprString(key))
	}
	ordered, ok := asOrdered(value)
	if !ok {
		return nil, genConfigErrorf("config[%s] 必须是映射", pyReprString(key))
	}
	return ordered, nil
}

func asListInput(config *OrderedMap, key string) ([]any, error) {
	value, exists := config.Get(key)
	if !exists {
		return nil, genConfigErrorf("config[%s] 缺失", pyReprString(key))
	}
	list, ok := asList(value)
	if !ok {
		return nil, genConfigErrorf("config[%s] 必须是列表", pyReprString(key))
	}
	return list, nil
}

func loadConfigOrdered(config *OrderedMap) (*OrderedMap, error) {
	if config != nil {
		return config, nil
	}
	loaded, err := store.LoadConfig("", true)
	if err != nil {
		return nil, err
	}
	ordered, ok := asOrdered(loaded)
	if !ok {
		return nil, genConfigErrorf("store 配置根必须是映射")
	}
	return ordered, nil
}

func loadStateOrdered(state *OrderedMap) (*OrderedMap, error) {
	if state != nil {
		return state, nil
	}
	loaded, err := store.LoadState("")
	if err != nil {
		return nil, err
	}
	ordered, ok := asOrdered(loaded)
	if !ok {
		return nil, genConfigErrorf("运行时状态根必须是映射")
	}
	return ordered, nil
}

// GenerateConfig builds the mihomo configuration dictionary from the store
// config and runtime state. It is pure: no disk writes, no subprocesses.
// ports == nil uses 7891+index; non-nil ports must cover every binding.
func GenerateConfig(config, state *OrderedMap, ports map[string]int, enhancedMode string) (*OrderedMap, error) {
	config, err := loadConfigOrdered(config)
	if err != nil {
		return nil, err
	}
	state, err = loadStateOrdered(state)
	if err != nil {
		return nil, err
	}
	if !sliceContains(EnhancedModes, enhancedMode) {
		return nil, genConfigErrorf(
			"enhanced_mode 必须是 %s 之一，实际是 %s",
			strings.Join(EnhancedModes, "/"), pyReprString(enhancedMode),
		)
	}

	bindings, err := asOrderedInput(config, "bindings")
	if err != nil {
		return nil, err
	}
	nodes, err := asListInput(config, "nodes")
	if err != nil {
		return nil, err
	}
	subscriptions, err := asListInput(config, "subscriptions")
	if err != nil {
		return nil, err
	}

	listenerPorts, err := assignListenerPorts(bindings, ports)
	if err != nil {
		return nil, err
	}

	// proxies: nodes[] are already mihomo proxy dicts; a node may wrap its
	// proxy dict under "_mihomo" (item.get("_mihomo", item)).
	proxies := make([]any, 0, len(nodes))
	proxyNames := make([]string, 0, len(nodes))
	for index, item := range nodes {
		node, ok := asOrdered(item)
		if !ok {
			return nil, genConfigErrorf("nodes[%d] 必须是映射", index)
		}
		proxy := node
		if wrapped, exists := node.Get("_mihomo"); exists {
			inner, ok := asOrdered(wrapped)
			if !ok {
				return nil, genConfigErrorf("nodes[%d]._mihomo 必须是映射", index)
			}
			proxy = inner
		}
		proxies = append(proxies, proxy)
		name := ""
		if value, exists := proxy.Get("name"); exists {
			name = pyString(value)
		}
		proxyNames = append(proxyNames, name)
	}

	bindingNames := bindings.Keys()
	groups := make([]any, 0, len(bindingNames))
	for _, name := range bindingNames {
		if sliceContains(proxyNames, name) {
			return nil, genConfigErrorf(
				"binding 名 %s 与节点名冲突（mihomo 组名/节点名同命名空间，无法生成）",
				pyReprString(name),
			)
		}
		groupProxies := make([]any, 0, len(proxyNames)+1)
		groupProxies = append(groupProxies, "DIRECT")
		for _, proxyName := range proxyNames {
			groupProxies = append(groupProxies, proxyName)
		}
		group := NewOrderedMap()
		group.Set("name", name)
		group.Set("type", "select")
		group.Set("proxies", groupProxies)
		groups = append(groups, group)
	}

	listeners := make([]any, 0, len(bindingNames))
	for _, name := range bindingNames {
		listener := NewOrderedMap()
		listener.Set("name", name)
		listener.Set("type", "mixed")
		listener.Set("port", listenerPorts[name])
		listener.Set("listen", BindAddress)
		listener.Set("bind-address", BindAddress)
		listener.Set("udp", true)
		listener.Set("proxy", name)
		listeners = append(listeners, listener)
	}

	providers := NewOrderedMap()
	for index, url := range subscriptions {
		provider := NewOrderedMap()
		provider.Set("type", "http")
		provider.Set("url", pyString(url))
		provider.Set("interval", ProviderInterval)
		providers.Set(fmt.Sprintf("provider-%d", index), provider)
	}

	secret, exists := state.Get("secret")
	if !exists {
		return nil, genConfigErrorf("state 缺少 %s 字段", pyReprString("secret"))
	}

	dns := NewOrderedMap()
	dns.Set("enable", true)
	nameservers := make([]any, len(DNSNameservers))
	for i, server := range DNSNameservers {
		nameservers[i] = server
	}
	dns.Set("nameserver", nameservers)
	dns.Set("ipv6", false)
	dns.Set("enhanced-mode", enhancedMode)

	out := NewOrderedMap()
	out.Set("bind-address", BindAddress)
	out.Set("mixed-port", MixedPort)
	out.Set("external-controller", ControllerAddr)
	out.Set("secret", secret)
	out.Set("geo-auto-update", false)
	out.Set("mode", "rule")
	out.Set("log-level", "info")
	out.Set("ipv6", false)
	out.Set("dns", dns)
	out.Set("proxies", proxies)
	out.Set("proxy-groups", groups)
	out.Set("proxy-providers", providers)
	// mixed-port fallback exit: GLOBAL selector so blocked traffic is not sent
	// direct by MATCH,DIRECT.
	out.Set("rules", []any{"MATCH,GLOBAL"})
	out.Set("listeners", listeners)
	return out, nil
}

// TopLevelKeys is the fixed key order of GenerateConfig output (14 keys).
var TopLevelKeys = []string{
	"bind-address", "mixed-port", "external-controller", "secret",
	"geo-auto-update", "mode", "log-level", "ipv6", "dns", "proxies",
	"proxy-groups", "proxy-providers", "rules", "listeners",
}

// RenderYAML renders the config dictionary to YAML text with the header
// comment, matching Python yaml.safe_dump(allow_unicode=True, sort_keys=False,
// default_flow_style=False) byte-for-byte.
func RenderYAML(cfg *OrderedMap) string {
	return header + emitYAML(cfg)
}

// WriteConfig generates and atomically writes the config (dir 0700, file
// 0600), returning the written path. path == "" uses store.RunDir()/mihomo.yaml.
func WriteConfig(config, state *OrderedMap, path string, ports map[string]int, enhancedMode string) (string, error) {
	target := path
	if target == "" {
		target = filepath.Join(store.RunDir(), ConfigFilename)
	} else {
		target = expandUser(target)
	}
	cfg, err := GenerateConfig(config, state, ports, enhancedMode)
	if err != nil {
		return "", err
	}
	if err := atomicWrite(target, RenderYAML(cfg), FileMode); err != nil {
		return "", err
	}
	return target, nil
}

// --- Validation (net/genconfig.py:260-306) ---------------------------------

// runMihomoTest executes `mihomo -t -d <runDir> -f <configPath>` with a 30s
// timeout. It returns the exit code and stdout followed by stderr (the same
// concatenation order as Python proc.stdout + proc.stderr).
func runMihomoTest(binary, runDir, configPath string) (int, string, error) {
	ctx, cancel := context.WithTimeout(context.Background(), 30*time.Second)
	defer cancel()
	cmd := exec.CommandContext(ctx, binary, "-t", "-d", runDir, "-f", configPath)
	var stdout, stderr bytes.Buffer
	cmd.Stdout = &stdout
	cmd.Stderr = &stderr
	err := cmd.Run()
	if ctx.Err() == context.DeadlineExceeded {
		return 0, "", genConfigErrorf("mihomo -t 验证超时（30s）：%s", binary)
	}
	output := stdout.String() + stderr.String()
	if err != nil {
		var exitErr *exec.ExitError
		if errors.As(err, &exitErr) {
			return exitErr.ExitCode(), output, nil
		}
		return 0, output, genConfigErrorf("无法运行 mihomo 验证（%s）：%v", binary, err)
	}
	return 0, output, nil
}

func isRegularFile(path string) bool {
	info, err := os.Stat(path)
	return err == nil && !info.IsDir()
}

// mihomoCandidatePaths mirrors net/preflight.py mihomo_candidate_paths.
// explicit != "" (or NEKO_MIHOMO_BIN / legacy NEKOROUTER_MIHOMO_BIN) searches
// only that path; otherwise constants.MihomoBinDefault then both data-dir
// layouts, deduplicated in order.
func mihomoCandidatePaths(explicit string) []string {
	if explicit == "" {
		explicit = os.Getenv(MihomoBinEnv)
		if explicit == "" {
			explicit = os.Getenv(LegacyMihomoBinEnv)
		}
	}
	if explicit != "" {
		return []string{expandUser(explicit)}
	}
	candidates := []string{
		expandUser(constants.MihomoBinDefault),
		filepath.Join(store.DataDir(), "bin", MihomoBinaryName),
		filepath.Join(store.MihomoDir(), MihomoBinaryName),
	}
	out := make([]string, 0, len(candidates))
	seen := make(map[string]bool, len(candidates))
	for _, path := range candidates {
		if !seen[path] {
			seen[path] = true
			out = append(out, path)
		}
	}
	return out
}

// findMihomoBinary mirrors net/preflight.py find_mihomo_binary(): an explicit
// env path is checked alone (no fallback); default candidates fall back to PATH.
func findMihomoBinary() string {
	explicit := os.Getenv(MihomoBinEnv)
	if explicit == "" {
		explicit = os.Getenv(LegacyMihomoBinEnv)
	}
	for _, candidate := range mihomoCandidatePaths("") {
		if isRegularFile(candidate) {
			return candidate
		}
	}
	if explicit == "" {
		if located, err := exec.LookPath(MihomoBinaryName); err == nil {
			return located
		}
	}
	return ""
}

// missingMihomoHint mirrors net/preflight.py missing_mihomo_hint().
func missingMihomoHint(searched []string) string {
	return fmt.Sprintf(
		"nekorouter: 未找到 mihomo 二进制（已查找：%s）；网络层暂不可用。请先执行 %s 下载安装。",
		strings.Join(searched, ", "), GetMihomoScript,
	)
}

// ValidateConfig generates + writes + validates via `mihomo -t`. If the check
// fails and the output mentions fake-ip, it regenerates with redir-host and
// rechecks (fallback=true, enhanced_mode="redir-host"). Missing mihomo raises
// GenConfigError(missing_mihomo_hint()).
func ValidateConfig(config, state *OrderedMap, path, mihomo string) (ValidationResult, error) {
	target := path
	if target == "" {
		target = filepath.Join(store.RunDir(), ConfigFilename)
	} else {
		target = expandUser(target)
	}
	binary := ""
	if mihomo != "" {
		binary = expandUser(mihomo)
	} else {
		binary = findMihomoBinary()
		if binary == "" {
			return ValidationResult{}, &GenConfigError{Message: missingMihomoHint(mihomoCandidatePaths(""))}
		}
	}

	// 1. fake-ip generation + validation
	if _, err := WriteConfig(config, state, target, nil, "fake-ip"); err != nil {
		return ValidationResult{}, err
	}
	code, output, err := runMihomoTest(binary, filepath.Dir(target), target)
	if err != nil {
		return ValidationResult{}, err
	}
	if code == 0 {
		return ValidationResult{OK: true, Output: output, Fallback: false, EnhancedMode: "fake-ip"}, nil
	}

	// 2. fake-ip unsupported (output mentions fake-ip) -> regenerate redir-host + recheck
	if strings.Contains(output, "fake-ip") {
		if _, err := WriteConfig(config, state, target, nil, "redir-host"); err != nil {
			return ValidationResult{}, err
		}
		code2, output2, err := runMihomoTest(binary, filepath.Dir(target), target)
		if err != nil {
			return ValidationResult{}, err
		}
		return ValidationResult{OK: code2 == 0, Output: output2, Fallback: true, EnhancedMode: "redir-host"}, nil
	}

	return ValidationResult{OK: false, Output: output, Fallback: false, EnhancedMode: "fake-ip"}, nil
}
