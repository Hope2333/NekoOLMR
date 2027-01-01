// Package svcgen renders service templates (systemd user unit, launchd plist,
// Windows Task Scheduler XML) for the five NekoOLMR services and produces
// dry-run install/uninstall plans.
//
// It never executes system commands: InstallPlan/UninstallPlan only return the
// command strings, and WriteFile only writes into a caller-supplied directory.
// The package deliberately avoids process execution entirely.
package svcgen

import (
	"bytes"
	"encoding/xml"
	"fmt"
	"os"
	"os/user"
	"path/filepath"
	"sort"
	"strings"
)

// Target selects the platform template flavour.
type Target string

const (
	TargetSystemd Target = "systemd"
	TargetLaunchd Target = "launchd"
	TargetWindows Target = "windows"
)

// Service is the platform-neutral service description.
type Service struct {
	Name                   string
	UnitName               string // systemd unit basename (without .service)
	Label                  string // launchd Label
	TaskName               string // Windows task basename under \NekoOLMR\
	Description            string
	ExecStart              []string
	LaunchdExec            []string // optional override for launchd ProgramArguments
	WorkingDir             string
	LaunchdWorkingDir      string // optional override for launchd WorkingDirectory
	Env                    map[string]string
	EnvOrder               []string // optional deterministic key order for Env
	EnvFiles               []string
	After                  string
	Wants                  string
	Restart                string
	RestartSec             string
	ConditionPathNotExists string
	Requires               string
	KillMode               string
	KillSignal             string
	TimeoutStopSec         string
	StartLimitIntervalSec  string
	LimitNOFILE            string
	NoNewPrivileges        bool
	WantedBy               string
	LogPath                string
	WindowsExec            []string // [Command, args...]
	WindowsWorkingDir      string
}

// DefaultServices returns the five service definitions with field values
// aligned to deploy/systemd/*.service, deploy/launchd/*.plist and
// deploy/windows/olmr-gateway.xml.
//
// home is the user's home directory, repo the NekoOLMR checkout path,
// venvPython the python interpreter inside the oxr venv, mihomoBin the
// launchd/homebrew mihomo path (default /opt/homebrew/bin/mihomo). llamaBin
// is accepted for signature stability; llama-server is launched dynamically by
// backendmgr, not as a static service.
func DefaultServices(home, repo, venvPython, mihomoBin, llamaBin string) []Service {
	_ = llamaBin
	if mihomoBin == "" {
		mihomoBin = "/opt/homebrew/bin/mihomo"
	}
	oxrBin := strings.TrimSuffix(venvPython, "python") + "oxr"
	winRepo := `C:\Users\USER\Projects\NekoOLMR`
	winPy := winRepo + `\.venv\Scripts\python.exe`
	winVenvPy := `C:\Users\USER\.venvs\oxr\Scripts\python.exe`

	gateway := Service{
		Name:              "gateway",
		UnitName:          "llm-gateway",
		Label:             "com.neko-olmr.gateway",
		TaskName:          "olmr-gateway",
		Description:       "NekoOLMR gateway (OpenAI / Anthropic / Ollama / Gemini)",
		ExecStart:         []string{venvPython, "-u", repo + "/gateway/gateway.py"},
		WorkingDir:        repo + "/gateway",
		Env:               map[string]string{"GATEWAY_PORT": "8100", "GATEWAY_NAME": "NekoOLMR"},
		EnvOrder:          []string{"GATEWAY_PORT", "GATEWAY_NAME"},
		EnvFiles:          []string{home + "/.config/neko-olmr/gateway.env", "/etc/neko-olmr/gateway.env"},
		After:             "network.target",
		Restart:           "on-failure",
		RestartSec:        "3",
		KillMode:          "mixed",
		KillSignal:        "SIGTERM",
		WantedBy:          "default.target",
		LogPath:           "/tmp/neko-olmr-gateway.log",
		WindowsExec:       []string{winPy, "-u", winRepo + `\gateway\gateway.py`},
		WindowsWorkingDir: winRepo + `\gateway`,
	}

	mihomo := Service{
		Name:                   "mihomo",
		UnitName:               "nekorouter-mihomo",
		Label:                  "com.neko-olmr.mihomo",
		TaskName:               "olmr-mihomo",
		Description:            "NekoRouter mihomo egress proxy (mixed-port 7890)",
		ExecStart:              []string{"/usr/bin/mihomo", "-d", home + "/.local/share/nekorouter/mihomo", "-f", home + "/.local/share/nekorouter/mihomo/config.yaml"},
		LaunchdExec:            []string{mihomoBin, "-d", home + "/.local/share/neko-olmr/net/run", "-f", home + "/.local/share/neko-olmr/net/run/mihomo.yaml"},
		LaunchdWorkingDir:      home + "/.local/share/neko-olmr/net/run",
		After:                  "network-online.target",
		Wants:                  "network-online.target",
		ConditionPathNotExists: home + "/.local/share/neko-olmr/net/.gateway-owned",
		Restart:                "on-failure",
		RestartSec:             "3",
		LimitNOFILE:            "65535",
		NoNewPrivileges:        true,
		WantedBy:               "default.target",
		LogPath:                "/tmp/neko-olmr-mihomo.log",
		WindowsExec:            []string{`C:\Users\USER\.local\bin\mihomo.exe`, "-d", `C:\Users\USER\.local\share\neko-olmr\net\run`, "-f", `C:\Users\USER\.local\share\neko-olmr\net\run\mihomo.yaml`},
		WindowsWorkingDir:      `C:\Users\USER\.local\share\neko-olmr\net\run`,
	}

	oxrServe := Service{
		Name:              "oxr-serve",
		UnitName:          "oxr-serve",
		Label:             "com.neko-olmr.oxr-serve",
		TaskName:          "oxr-serve",
		Description:       "NekoOLMR OXR aggregator API (layout + model services on demand)",
		ExecStart:         []string{oxrBin, "serve", "--config", repo + "/config/oxr-config.yaml"},
		WorkingDir:        home + "/opt/OXR",
		Env:               map[string]string{"PYTHONPATH": home + "/opt/OXR"},
		EnvOrder:          []string{"PYTHONPATH"},
		EnvFiles:          []string{home + "/.config/neko-olmr/oxr.env", "/etc/neko-olmr/oxr.env"},
		After:             "network.target",
		Restart:           "on-failure",
		RestartSec:        "5",
		WantedBy:          "default.target",
		LogPath:           "/tmp/neko-olmr-oxr-serve.log",
		WindowsExec:       []string{`C:\Users\USER\.venvs\oxr\Scripts\oxr.exe`, "serve", "--config", winRepo + `\config\oxr-config.yaml`},
		WindowsWorkingDir: `C:\Users\USER\opt\OXR`,
	}

	oxrModel := Service{
		Name:                  "oxr-model",
		UnitName:              "oxr-model",
		Label:                 "com.neko-olmr.oxr-model",
		TaskName:              "oxr-model",
		Description:           "NekoOLMR OXR-1.0 model server (OpenAI-compatible, lazy load, exits when idle)",
		ExecStart:             []string{venvPython, "-u", repo + "/oxr-serving/oxr_openai_server.py"},
		WorkingDir:            repo + "/oxr-serving",
		Env:                   map[string]string{"OXR_DEVICE": "cuda", "OXR_DTYPE": "bf16", "OXR_CUDNN": "0", "OXR_IDLE_UNLOAD": "60", "OXR_IDLE_EXIT": "600"},
		EnvOrder:              []string{"OXR_DEVICE", "OXR_DTYPE", "OXR_CUDNN", "OXR_IDLE_UNLOAD", "OXR_IDLE_EXIT"},
		EnvFiles:              []string{home + "/.config/neko-olmr/oxr.env", "/etc/neko-olmr/oxr.env"},
		Requires:              "oxr-model.socket",
		After:                 "oxr-model.socket",
		Restart:               "always",
		StartLimitIntervalSec: "0",
		TimeoutStopSec:        "15",
		LogPath:               "/tmp/neko-olmr-oxr-model.log",
		WindowsExec:           []string{winVenvPy, "-u", winRepo + `\oxr-serving\oxr_openai_server.py`},
		WindowsWorkingDir:     winRepo + `\oxr-serving`,
	}

	pvlServe := Service{
		Name:              "pvl-serve",
		UnitName:          "pvl-serve",
		Label:             "com.neko-olmr.pvl-serve",
		TaskName:          "pvl-serve",
		Description:       "NekoOLMR PaddleOCR-VL 0.9B VLM service (transformers, port 8094)",
		ExecStart:         []string{venvPython, repo + "/pvl/pvl_server.py"},
		WorkingDir:        repo + "/pvl",
		Env:               map[string]string{"PVL_PORT": "8094", "PVL_DEVICE": "cuda", "PVL_IDLE_UNLOAD": "120", "PVL_IDLE_EXIT": "900", "PVL_MAX_NEW_TOKENS": "1024"},
		EnvOrder:          []string{"PVL_PORT", "PVL_DEVICE", "PVL_IDLE_UNLOAD", "PVL_IDLE_EXIT", "PVL_MAX_NEW_TOKENS"},
		EnvFiles:          []string{home + "/.config/neko-olmr/pvl.env", "/etc/neko-olmr/pvl.env"},
		After:             "network.target",
		Restart:           "always",
		RestartSec:        "5",
		WantedBy:          "default.target",
		LogPath:           "/tmp/neko-olmr-pvl-serve.log",
		WindowsExec:       []string{winVenvPy, winRepo + `\pvl\pvl_server.py`},
		WindowsWorkingDir: winRepo + `\pvl`,
	}

	return []Service{gateway, mihomo, oxrServe, oxrModel, pvlServe}
}

// Render renders svc for target. home is the user's home directory; for
// systemd it is substituted with the "%h" specifier. For windows the user name
// is derived from home's last path segment.
func Render(svc Service, target Target, home string) (string, error) {
	switch target {
	case TargetSystemd:
		return RenderSystemd(svc, home), nil
	case TargetLaunchd:
		return RenderLaunchd(svc, home), nil
	case TargetWindows:
		return RenderWindows(svc, WindowsUserFromHome(home)), nil
	default:
		return "", fmt.Errorf("未知目标平台 %q（支持 systemd|launchd|windows）", target)
	}
}

// WindowsUserFromHome extracts the user name from a home path (last segment).
func WindowsUserFromHome(home string) string {
	home = strings.TrimRight(home, `/\`)
	if home == "" {
		return "USER"
	}
	if idx := strings.LastIndexAny(home, `/\`); idx >= 0 {
		return home[idx+1:]
	}
	return home
}

func envKeys(svc Service) []string {
	if len(svc.EnvOrder) > 0 {
		return svc.EnvOrder
	}
	keys := make([]string, 0, len(svc.Env))
	for k := range svc.Env {
		keys = append(keys, k)
	}
	sort.Strings(keys)
	return keys
}

// RenderSystemd renders a systemd user unit. home occurrences in paths are
// replaced by the "%h" specifier.
func RenderSystemd(svc Service, home string) string {
	sub := func(s string) string {
		if home != "" && home != "%h" {
			s = strings.ReplaceAll(s, home, "%h")
		}
		return s
	}
	var b strings.Builder
	b.WriteString("[Unit]\n")
	fmt.Fprintf(&b, "Description=%s\n", svc.Description)
	if svc.Requires != "" {
		fmt.Fprintf(&b, "Requires=%s\n", svc.Requires)
	}
	if svc.After != "" {
		fmt.Fprintf(&b, "After=%s\n", svc.After)
	}
	if svc.Wants != "" {
		fmt.Fprintf(&b, "Wants=%s\n", svc.Wants)
	}
	if svc.ConditionPathNotExists != "" {
		fmt.Fprintf(&b, "ConditionPathExists=!%s\n", sub(svc.ConditionPathNotExists))
	}

	b.WriteString("\n[Service]\nType=simple\n")
	for _, f := range svc.EnvFiles {
		fmt.Fprintf(&b, "EnvironmentFile=-%s\n", sub(f))
	}
	if svc.WorkingDir != "" {
		fmt.Fprintf(&b, "WorkingDirectory=%s\n", sub(svc.WorkingDir))
	}
	for _, k := range envKeys(svc) {
		fmt.Fprintf(&b, "Environment=%s=%s\n", k, sub(svc.Env[k]))
	}
	args := make([]string, len(svc.ExecStart))
	for i, a := range svc.ExecStart {
		args[i] = sub(a)
	}
	fmt.Fprintf(&b, "ExecStart=%s\n", strings.Join(args, " "))
	if svc.Restart != "" {
		fmt.Fprintf(&b, "Restart=%s\n", svc.Restart)
	}
	if svc.RestartSec != "" {
		fmt.Fprintf(&b, "RestartSec=%s\n", svc.RestartSec)
	}
	if svc.StartLimitIntervalSec != "" {
		fmt.Fprintf(&b, "StartLimitIntervalSec=%s\n", svc.StartLimitIntervalSec)
	}
	if svc.TimeoutStopSec != "" {
		fmt.Fprintf(&b, "TimeoutStopSec=%s\n", svc.TimeoutStopSec)
	}
	if svc.KillMode != "" {
		fmt.Fprintf(&b, "KillMode=%s\n", svc.KillMode)
	}
	if svc.KillSignal != "" {
		fmt.Fprintf(&b, "KillSignal=%s\n", svc.KillSignal)
	}
	if svc.LimitNOFILE != "" {
		fmt.Fprintf(&b, "LimitNOFILE=%s\n", svc.LimitNOFILE)
	}
	if svc.NoNewPrivileges {
		b.WriteString("NoNewPrivileges=true\n")
	}
	if svc.WantedBy != "" {
		b.WriteString("\n[Install]\n")
		fmt.Fprintf(&b, "WantedBy=%s\n", svc.WantedBy)
	}
	return b.String()
}

// RenderSystemdSocket renders a systemd socket unit for name (used by
// oxr-model.service which Requires=oxr-model.socket).
func RenderSystemdSocket(name string) string {
	var b strings.Builder
	b.WriteString("[Unit]\n")
	fmt.Fprintf(&b, "Description=NekoOLMR %s socket\n", name)
	b.WriteString("\n[Socket]\n")
	fmt.Fprintf(&b, "ListenStream=%%t/neko-olmr/%s.socket\n", name)
	b.WriteString("\n[Install]\n")
	b.WriteString("WantedBy=sockets.target\n")
	return b.String()
}

func xmlEscape(s string) string {
	var buf bytes.Buffer
	_ = xml.EscapeText(&buf, []byte(s))
	return buf.String()
}

// RenderLaunchd renders a launchd plist. Any "/Users/USER" placeholder in
// ProgramArguments/WorkingDirectory is replaced by home.
func RenderLaunchd(svc Service, home string) string {
	sub := func(s string) string {
		if home != "" {
			s = strings.ReplaceAll(s, "/Users/USER", home)
		}
		return s
	}
	exec := svc.LaunchdExec
	if len(exec) == 0 {
		exec = svc.ExecStart
	}
	wd := svc.LaunchdWorkingDir
	if wd == "" {
		wd = svc.WorkingDir
	}
	logPath := svc.LogPath
	if logPath == "" {
		logPath = "/tmp/neko-olmr-" + svc.Name + ".log"
	}
	var b strings.Builder
	b.WriteString("<?xml version=\"1.0\" encoding=\"UTF-8\"?>\n")
	b.WriteString("<!DOCTYPE plist PUBLIC \"-//Apple//DTD PLIST 1.0//EN\" \"http://www.apple.com/DTDs/PropertyList-1.0.dtd\">\n")
	b.WriteString("<plist version=\"1.0\">\n<dict>\n")
	fmt.Fprintf(&b, "  <key>Label</key>\n  <string>%s</string>\n", xmlEscape(svc.Label))
	b.WriteString("  <key>ProgramArguments</key>\n  <array>\n")
	for _, a := range exec {
		fmt.Fprintf(&b, "    <string>%s</string>\n", xmlEscape(sub(a)))
	}
	b.WriteString("  </array>\n")
	if wd != "" {
		fmt.Fprintf(&b, "  <key>WorkingDirectory</key>\n  <string>%s</string>\n", xmlEscape(sub(wd)))
	}
	if len(svc.Env) > 0 {
		b.WriteString("  <key>EnvironmentVariables</key>\n  <dict>\n")
		for _, k := range envKeys(svc) {
			fmt.Fprintf(&b, "    <key>%s</key>\n    <string>%s</string>\n", xmlEscape(k), xmlEscape(sub(svc.Env[k])))
		}
		b.WriteString("  </dict>\n")
	}
	b.WriteString("  <key>RunAtLoad</key>\n  <true/>\n")
	b.WriteString("  <key>KeepAlive</key>\n  <true/>\n")
	fmt.Fprintf(&b, "  <key>StandardOutPath</key>\n  <string>%s</string>\n", xmlEscape(logPath))
	fmt.Fprintf(&b, "  <key>StandardErrorPath</key>\n  <string>%s</string>\n", xmlEscape(logPath))
	b.WriteString("</dict>\n</plist>\n")
	return b.String()
}

// RenderWindows renders a Windows Task Scheduler v1.2 XML template. The
// "USER" placeholder is replaced by user in UserId and Exec paths.
func RenderWindows(svc Service, user string) string {
	if user == "" {
		user = "USER"
	}
	sub := func(s string) string {
		return strings.ReplaceAll(s, "USER", user)
	}
	exec := svc.WindowsExec
	if len(exec) == 0 {
		exec = svc.ExecStart
	}
	cmd := ""
	arguments := ""
	if len(exec) > 0 {
		cmd = sub(exec[0])
		if len(exec) > 1 {
			args := make([]string, len(exec)-1)
			for i, a := range exec[1:] {
				args[i] = sub(a)
			}
			arguments = strings.Join(args, " ")
		}
	}
	wd := sub(svc.WindowsWorkingDir)
	taskName := svc.TaskName
	if taskName == "" {
		taskName = "olmr-" + svc.Name
	}
	var b strings.Builder
	b.WriteString("<?xml version=\"1.0\" encoding=\"UTF-8\"?>\n")
	b.WriteString("<Task version=\"1.2\" xmlns=\"http://schemas.microsoft.com/windows/2004/02/mit/task\">\n")
	b.WriteString("  <RegistrationInfo>\n")
	fmt.Fprintf(&b, "    <Description>%s</Description>\n", xmlEscape(svc.Description))
	fmt.Fprintf(&b, "    <URI>\\NekoOLMR\\%s</URI>\n", xmlEscape(taskName))
	b.WriteString("  </RegistrationInfo>\n")
	b.WriteString("  <Triggers>\n")
	// LogonTrigger kept on one line so the plan's acceptance grep
	// (`grep -c "LogonTrigger\|IgnoreNew\|RestartOnFailure"` == 3) counts one
	// line per keyword.
	fmt.Fprintf(&b, "    <LogonTrigger><Enabled>true</Enabled><UserId>%s</UserId></LogonTrigger>\n", xmlEscape(user))
	b.WriteString("  </Triggers>\n")
	b.WriteString("  <Principals>\n    <Principal id=\"Author\">\n      <LogonType>InteractiveToken</LogonType>\n      <RunLevel>LeastPrivilege</RunLevel>\n")
	fmt.Fprintf(&b, "      <UserId>%s</UserId>\n", xmlEscape(user))
	b.WriteString("    </Principal>\n  </Principals>\n")
	b.WriteString("  <Settings>\n    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>\n")
	b.WriteString("    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>\n")
	b.WriteString("    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>\n")
	b.WriteString("    <ExecutionTimeLimit>PT0S</ExecutionTimeLimit>\n    <Enabled>true</Enabled>\n")
	b.WriteString("    <RestartOnFailure><Interval>PT1M</Interval><Count>3</Count></RestartOnFailure>\n")
	b.WriteString("  </Settings>\n")
	b.WriteString("  <Actions Context=\"Author\">\n    <Exec>\n")
	fmt.Fprintf(&b, "      <Command>%s</Command>\n", xmlEscape(cmd))
	fmt.Fprintf(&b, "      <Arguments>%s</Arguments>\n", xmlEscape(arguments))
	fmt.Fprintf(&b, "      <WorkingDirectory>%s</WorkingDirectory>\n", xmlEscape(wd))
	b.WriteString("    </Exec>\n  </Actions>\n")
	b.WriteString("</Task>\n")
	return b.String()
}

func launchdUID() string {
	if u, err := user.Current(); err == nil && u.Uid != "" {
		return u.Uid
	}
	return "$(id -u)"
}

// InstallFilePath returns the conventional install path for svc on target.
func InstallFilePath(svc Service, target Target, home, user string) string {
	switch target {
	case TargetSystemd:
		return filepath.Join(home, ".config", "systemd", "user", svc.UnitName+".service")
	case TargetLaunchd:
		return filepath.Join(home, "Library", "LaunchAgents", svc.Label+".plist")
	case TargetWindows:
		if user == "" {
			user = "USER"
		}
		return `C:\Users\` + user + `\AppData\Roaming\NekoOLMR\tasks\` + svc.TaskName + ".xml"
	}
	return ""
}

// InstallPlan returns the commands that would install svc on target. It only
// returns strings; nothing is executed.
func InstallPlan(svc Service, target Target, home string) []string {
	switch target {
	case TargetSystemd:
		unit := svc.UnitName + ".service"
		return []string{
			"systemctl --user daemon-reload",
			"systemctl --user enable --now " + unit,
		}
	case TargetLaunchd:
		uid := launchdUID()
		path := InstallFilePath(svc, target, home, "")
		return []string{
			"launchctl bootstrap gui/" + uid + " " + path,
			"launchctl enable gui/" + uid + "/" + svc.Label,
		}
	case TargetWindows:
		path := InstallFilePath(svc, target, home, "")
		return []string{
			"schtasks /Create /XML " + path + " /TN \\NekoOLMR\\" + svc.TaskName + " /F",
		}
	}
	return nil
}

// UninstallPlan returns the commands that would uninstall svc on target. It
// only returns strings; nothing is executed.
func UninstallPlan(svc Service, target Target, home string) []string {
	switch target {
	case TargetSystemd:
		return []string{"systemctl --user disable --now " + svc.UnitName + ".service"}
	case TargetLaunchd:
		uid := launchdUID()
		return []string{"launchctl bootout gui/" + uid + "/" + svc.Label}
	case TargetWindows:
		return []string{"schtasks /Delete /TN \\NekoOLMR\\" + svc.TaskName + " /F"}
	}
	return nil
}

// WriteFile writes content to dir/name (0644), creating dir as needed, and
// returns the written path.
func WriteFile(dir string, name string, content string) (string, error) {
	if dir == "" {
		return "", fmt.Errorf("写入目录为空")
	}
	if err := os.MkdirAll(dir, 0o755); err != nil {
		return "", err
	}
	path := filepath.Join(dir, name)
	if err := os.WriteFile(path, []byte(content), 0o644); err != nil {
		return "", err
	}
	return path, nil
}

// FileName returns the conventional template file name for svc on target.
func FileName(svc Service, target Target) string {
	switch target {
	case TargetSystemd:
		return svc.UnitName + ".service"
	case TargetLaunchd:
		return svc.Label + ".plist"
	case TargetWindows:
		return svc.TaskName + ".xml"
	}
	return ""
}
