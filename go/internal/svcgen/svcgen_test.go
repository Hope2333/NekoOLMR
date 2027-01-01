package svcgen

import (
	"bytes"
	"encoding/xml"
	"os"
	"os/exec"
	"path/filepath"
	"strings"
	"testing"
)

const (
	testHome = "/Users/USER"
	testRepo = "/Users/USER/Projects/NekoOLMR"
	testVenv = "/Users/USER/.venvs/oxr/bin/python"
	testMih  = "/opt/homebrew/bin/mihomo"
)

func testServices() []Service {
	return DefaultServices(testHome, testRepo, testVenv, testMih, "")
}

func findService(t *testing.T, name string) Service {
	t.Helper()
	for _, svc := range testServices() {
		if svc.Name == name {
			return svc
		}
	}
	t.Fatalf("service %q not found in DefaultServices", name)
	return Service{}
}

func repoRoot(t *testing.T) string {
	t.Helper()
	root, err := filepath.Abs(filepath.Join("..", "..", ".."))
	if err != nil {
		t.Fatal(err)
	}
	return root
}

// normalizeSystemd drops comment lines and blank lines.
func normalizeSystemd(text string) []string {
	var out []string
	for _, line := range strings.Split(text, "\n") {
		trimmed := strings.TrimRight(line, " \t\r")
		st := strings.TrimSpace(trimmed)
		if st == "" || strings.HasPrefix(st, "#") {
			continue
		}
		out = append(out, trimmed)
	}
	return out
}

// normalizeXML collapses whitespace runs to single spaces (whitespace-insensitive
// XML comparison). The renderer keeps LogonTrigger/RestartOnFailure on one line
// to satisfy the plan's grep acceptance (== 3), so raw line-by-line equality
// with deploy/windows/olmr-gateway.xml is not used for XML templates.
func normalizeXML(text string) []string {
	j := strings.Join(strings.Fields(text), " ")
	for strings.Contains(j, "> <") {
		j = strings.ReplaceAll(j, "> <", "><")
	}
	return []string{j}
}

func TestParityDeployTemplates(t *testing.T) {
	root := repoRoot(t)
	cases := []struct {
		name    string
		svc     string
		target  Target
		file    string
		systemd bool
	}{
		{"systemd-gateway", "gateway", TargetSystemd, "deploy/systemd/llm-gateway.service", true},
		{"systemd-mihomo", "mihomo", TargetSystemd, "deploy/systemd/nekorouter-mihomo.service", true},
		{"systemd-oxr-model", "oxr-model", TargetSystemd, "deploy/systemd/oxr-model.service", true},
		{"systemd-oxr-serve", "oxr-serve", TargetSystemd, "deploy/systemd/oxr-serve.service", true},
		{"systemd-pvl-serve", "pvl-serve", TargetSystemd, "deploy/systemd/pvl-serve.service", true},
		{"launchd-gateway", "gateway", TargetLaunchd, "deploy/launchd/olmr-gateway.plist", false},
		{"launchd-mihomo", "mihomo", TargetLaunchd, "deploy/launchd/olmr-mihomo.plist", false},
		{"windows-gateway", "gateway", TargetWindows, "deploy/windows/olmr-gateway.xml", false},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			svc := findService(t, tc.svc)
			var rendered string
			var err error
			switch tc.target {
			case TargetWindows:
				rendered = RenderWindows(svc, "USER")
			default:
				rendered, err = Render(svc, tc.target, testHome)
				if err != nil {
					t.Fatal(err)
				}
			}
			raw, err := os.ReadFile(filepath.Join(root, tc.file))
			if err != nil {
				t.Fatalf("read deploy template: %v", err)
			}
			var got, want []string
			if tc.systemd {
				got = normalizeSystemd(rendered)
				want = normalizeSystemd(string(raw))
			} else {
				got = normalizeXML(rendered)
				want = normalizeXML(string(raw))
			}
			if len(got) != len(want) {
				t.Fatalf("line count mismatch: rendered=%d deploy=%d\n--- rendered ---\n%s\n--- deploy ---\n%s",
					len(got), len(want), rendered, string(raw))
			}
			for i := range got {
				if got[i] != want[i] {
					t.Fatalf("line %d differs:\n rendered: %q\n deploy:   %q", i+1, got[i], want[i])
				}
			}
		})
	}
}

func TestNewLaunchdTemplatesKeyFields(t *testing.T) {
	for _, name := range []string{"oxr-serve", "oxr-model", "pvl-serve"} {
		svc := findService(t, name)
		out, err := Render(svc, TargetLaunchd, testHome)
		if err != nil {
			t.Fatal(err)
		}
		for _, needle := range []string{
			"<key>Label</key>",
			"<key>ProgramArguments</key>",
			"<key>WorkingDirectory</key>",
			"<key>RunAtLoad</key>",
			"<key>KeepAlive</key>",
			"<key>StandardOutPath</key>",
			"<key>StandardErrorPath</key>",
			svc.Label,
		} {
			if !strings.Contains(out, needle) {
				t.Errorf("%s launchd missing %q", name, needle)
			}
		}
		if len(svc.Env) > 0 && !strings.Contains(out, "<key>EnvironmentVariables</key>") {
			t.Errorf("%s launchd missing EnvironmentVariables", name)
		}
	}
	// gateway keeps EnvironmentVariables; mihomo has none.
	gw, _ := Render(findService(t, "gateway"), TargetLaunchd, testHome)
	if !strings.Contains(gw, "<key>EnvironmentVariables</key>") {
		t.Error("gateway launchd missing EnvironmentVariables")
	}
	mh, _ := Render(findService(t, "mihomo"), TargetLaunchd, testHome)
	if strings.Contains(mh, "<key>EnvironmentVariables</key>") {
		t.Error("mihomo launchd should not have EnvironmentVariables")
	}
}

func TestWindowsTemplatesXMLParse(t *testing.T) {
	type taskXML struct {
		XMLName xml.Name `xml:"Task"`
		Version string   `xml:"version,attr"`
	}
	for _, name := range []string{"gateway", "mihomo", "oxr-serve", "oxr-model", "pvl-serve"} {
		svc := findService(t, name)
		out := RenderWindows(svc, "USER")
		for _, needle := range []string{
			"<LogonTrigger>", "<UserId>USER</UserId>", "<LogonType>InteractiveToken</LogonType>",
			"<RunLevel>LeastPrivilege</RunLevel>", "<MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>",
			"<ExecutionTimeLimit>PT0S</ExecutionTimeLimit>", "<RestartOnFailure>",
			"<Interval>PT1M</Interval>", "<Count>3</Count>", "<Command>", "<Arguments>", "<WorkingDirectory>",
			`<URI>\NekoOLMR\` + svc.TaskName + `</URI>`,
		} {
			if !strings.Contains(out, needle) {
				t.Errorf("%s windows xml missing %q", name, needle)
			}
		}
		var parsed taskXML
		if err := xml.Unmarshal([]byte(out), &parsed); err != nil {
			t.Fatalf("%s windows xml parse error: %v\n%s", name, err, out)
		}
		if parsed.Version != "1.2" {
			t.Errorf("%s windows xml version = %q, want 1.2", name, parsed.Version)
		}
	}
}

func TestWindowsSpecialCharsEscaped(t *testing.T) {
	svc := findService(t, "gateway")
	out := RenderWindows(svc, "张 三 & <x>")
	var parsed struct {
		XMLName xml.Name `xml:"Task"`
	}
	if err := xml.Unmarshal([]byte(out), &parsed); err != nil {
		t.Fatalf("xml parse with special chars: %v\n%s", err, out)
	}
	if !strings.Contains(out, "张 三 &amp; &lt;x&gt;") {
		t.Error("user name not XML-escaped")
	}
}

func TestLaunchdSpecialCharsEscaped(t *testing.T) {
	svc := findService(t, "gateway")
	home := "/home/张 三 & <x>"
	out, err := Render(svc, TargetLaunchd, home)
	if err != nil {
		t.Fatal(err)
	}
	if strings.Contains(out, "<string>/home/张 三 & <x>") {
		t.Error("home with special chars must be XML-escaped in plist")
	}
	if !strings.Contains(out, "/home/张 三 &amp; &lt;x&gt;") {
		t.Errorf("expected escaped home in plist output:\n%s", out)
	}
}

func TestLaunchdPlistParsesWithPlistlib(t *testing.T) {
	python := filepath.Join(os.Getenv("HOME"), ".venvs", "neko-test", "bin", "python")
	if _, err := os.Stat(python); err != nil {
		t.Skipf("SKIP: python not found at %s: %v", python, err)
	}
	for _, svc := range testServices() {
		out, err := Render(svc, TargetLaunchd, testHome)
		if err != nil {
			t.Fatal(err)
		}
		cmd := exec.Command(python, "-c",
			"import plistlib,sys; d=plistlib.loads(sys.stdin.buffer.read()); assert d.get('Label'), 'missing Label'; print('ok')")
		cmd.Stdin = strings.NewReader(out)
		var stderr bytes.Buffer
		cmd.Stderr = &stderr
		if err := cmd.Run(); err != nil {
			t.Fatalf("%s plist failed plistlib parse: %v\nstderr: %s\n%s", svc.Name, err, stderr.String(), out)
		}
	}
}

func TestSystemdSocketForOxrModel(t *testing.T) {
	sock := RenderSystemdSocket("oxr-model")
	for _, needle := range []string{"[Socket]", "ListenStream=", "oxr-model.socket", "[Install]", "WantedBy=sockets.target"} {
		if !strings.Contains(sock, needle) {
			t.Errorf("oxr-model.socket missing %q:\n%s", needle, sock)
		}
	}
	svc := findService(t, "oxr-model")
	unit := RenderSystemd(svc, testHome)
	if !strings.Contains(unit, "Requires=oxr-model.socket") {
		t.Error("oxr-model.service missing Requires=oxr-model.socket")
	}
}

func TestInstallPlanVerbs(t *testing.T) {
	svc := findService(t, "mihomo")
	systemd := strings.Join(InstallPlan(svc, TargetSystemd, testHome), "\n")
	for _, needle := range []string{"systemctl --user daemon-reload", "systemctl --user enable --now nekorouter-mihomo.service"} {
		if !strings.Contains(systemd, needle) {
			t.Errorf("systemd InstallPlan missing %q: %s", needle, systemd)
		}
	}
	launchd := strings.Join(InstallPlan(svc, TargetLaunchd, testHome), "\n")
	if !strings.Contains(launchd, "launchctl bootstrap gui/") || !strings.Contains(launchd, svc.Label+".plist") {
		t.Errorf("launchd InstallPlan unexpected: %s", launchd)
	}
	windows := strings.Join(InstallPlan(svc, TargetWindows, testHome), "\n")
	if !strings.Contains(windows, "schtasks /Create /XML ") || !strings.Contains(windows, `/TN \NekoOLMR\olmr-mihomo`) {
		t.Errorf("windows InstallPlan unexpected: %s", windows)
	}
}

func TestUninstallPlanVerbs(t *testing.T) {
	svc := findService(t, "gateway")
	if got := UninstallPlan(svc, TargetSystemd, testHome); len(got) == 0 || !strings.Contains(got[0], "systemctl --user disable --now llm-gateway.service") {
		t.Errorf("systemd UninstallPlan unexpected: %v", got)
	}
	if got := UninstallPlan(svc, TargetLaunchd, testHome); len(got) == 0 || !strings.Contains(got[0], "launchctl bootout gui/") {
		t.Errorf("launchd UninstallPlan unexpected: %v", got)
	}
	if got := UninstallPlan(svc, TargetWindows, testHome); len(got) == 0 || !strings.Contains(got[0], `schtasks /Delete /TN \NekoOLMR\olmr-gateway`) {
		t.Errorf("windows UninstallPlan unexpected: %v", got)
	}
}

func TestWriteFileAndInstallPath(t *testing.T) {
	dir := t.TempDir()
	svc := findService(t, "gateway")
	out, err := Render(svc, TargetSystemd, testHome)
	if err != nil {
		t.Fatal(err)
	}
	path, err := WriteFile(filepath.Join(dir, "sub"), FileName(svc, TargetSystemd), out)
	if err != nil {
		t.Fatal(err)
	}
	raw, err := os.ReadFile(path)
	if err != nil {
		t.Fatal(err)
	}
	if string(raw) != out {
		t.Error("written file content mismatch")
	}
	if got := InstallFilePath(svc, TargetSystemd, testHome, ""); !strings.HasSuffix(got, "/.config/systemd/user/llm-gateway.service") {
		t.Errorf("systemd install path unexpected: %s", got)
	}
	if got := InstallFilePath(svc, TargetLaunchd, testHome, ""); !strings.HasSuffix(got, "/Library/LaunchAgents/com.neko-olmr.gateway.plist") {
		t.Errorf("launchd install path unexpected: %s", got)
	}
	if got := InstallFilePath(svc, TargetWindows, testHome, "USER"); !strings.HasSuffix(got, `tasks\olmr-gateway.xml`) {
		t.Errorf("windows install path unexpected: %s", got)
	}
}

func TestRenderUnknownTarget(t *testing.T) {
	if _, err := Render(findService(t, "gateway"), Target("plan9"), testHome); err == nil {
		t.Error("expected error for unknown target")
	}
}

func TestWindowsUserFromHome(t *testing.T) {
	cases := map[string]string{
		"/home/miao":    "miao",
		`C:\Users\USER`: "USER",
		"/Users/USER/":  "USER",
		"":              "USER",
	}
	for in, want := range cases {
		if got := WindowsUserFromHome(in); got != want {
			t.Errorf("WindowsUserFromHome(%q) = %q, want %q", in, got, want)
		}
	}
}

func TestSourceHasNoExec(t *testing.T) {
	raw, err := os.ReadFile("svcgen.go")
	if err != nil {
		t.Fatal(err)
	}
	src := string(raw)
	for _, banned := range []string{"os/exec", "exec.Command", "exec.Run"} {
		if strings.Contains(src, banned) {
			t.Errorf("svcgen.go must not contain %q", banned)
		}
	}
}
