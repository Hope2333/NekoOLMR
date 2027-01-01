package platform

import (
	"os"
	"path/filepath"
	"runtime"
	"testing"
)

func expectedManager(osName string) string {
	switch osName {
	case "linux":
		return "systemd"
	case "darwin":
		return "launchd"
	case "windows":
		return "schtasks"
	default:
		return ""
	}
}

func expectedBinary(osName string) string {
	switch osName {
	case "linux":
		return "systemctl"
	case "darwin":
		return "launchctl"
	case "windows":
		return "schtasks"
	default:
		return ""
	}
}

func TestOSName(t *testing.T) {
	got := OSName()
	switch runtime.GOOS {
	case "linux", "darwin", "windows":
		if got != runtime.GOOS {
			t.Fatalf("OSName() = %q, want %q", got, runtime.GOOS)
		}
	default:
		if got == "" {
			t.Fatalf("OSName() is empty on %q", runtime.GOOS)
		}
	}
}

func TestWhichMissing(t *testing.T) {
	t.Setenv("PATH", t.TempDir())
	if got := Which("definitely-not-a-real-binary-xyz"); got != "" {
		t.Fatalf("Which() = %q, want empty", got)
	}
	if got := Which(""); got != "" {
		t.Fatalf("Which(\"\") = %q, want empty", got)
	}
}

func TestServiceManager(t *testing.T) {
	osName := OSName()
	wantManager := expectedManager(osName)
	wantBinary := expectedBinary(osName)

	binary, manager := ServiceManager()
	if manager != wantManager {
		t.Fatalf("ServiceManager() manager = %q, want %q", manager, wantManager)
	}
	if osName == "linux" || osName == "darwin" || osName == "windows" {
		// The manager name must not depend on whether the binary is installed.
		t.Setenv("PATH", t.TempDir())
		missingBinary, missingManager := ServiceManager()
		if missingBinary != "" {
			t.Fatalf("ServiceManager() binary = %q with empty PATH, want \"\"", missingBinary)
		}
		if missingManager != wantManager {
			t.Fatalf("ServiceManager() manager = %q with empty PATH, want %q", missingManager, wantManager)
		}
		if got := Which(wantBinary); got != "" {
			t.Fatalf("Which(%q) = %q with empty PATH, want \"\"", wantBinary, got)
		}
		return
	}
	if binary != "" && Which(wantBinary) == "" {
		t.Fatalf("ServiceManager() binary = %q without Which hit", binary)
	}
}

func TestProbeServiceManagerMissingBinary(t *testing.T) {
	t.Setenv("PATH", t.TempDir())

	probe := ProbeServiceManager()
	assertProbeKeys(t, probe)
	if probe["ok"] != false || probe["available"] != false {
		t.Fatalf("ok=%v available=%v, want both false", probe["ok"], probe["available"])
	}
	if probe["reason"] != "missing_binary" {
		t.Fatalf("reason = %v, want missing_binary", probe["reason"])
	}
	if probe["tool_path"] != nil || probe["version"] != nil {
		t.Fatalf("tool_path=%v version=%v, want both nil", probe["tool_path"], probe["version"])
	}
	detail, ok := probe["detail"].(map[string]any)
	if !ok {
		t.Fatalf("detail = %T, want map[string]any", probe["detail"])
	}
	if detail["manager"] != expectedManager(OSName()) {
		t.Fatalf("detail.manager = %v, want %q", detail["manager"], expectedManager(OSName()))
	}
}

func TestProbeServiceManagerFakeBinaryOK(t *testing.T) {
	if runtime.GOOS == "windows" {
		t.Skip("sh script test")
	}
	osName := OSName()
	if expectedBinary(osName) == "" {
		t.Skip("unsupported platform")
	}
	dir := t.TempDir()
	script := filepath.Join(dir, expectedBinary(osName))
	if err := os.WriteFile(script, []byte("#!/bin/sh\necho 'fake-manager 1.2.3'\nexit 0\n"), 0o755); err != nil {
		t.Fatal(err)
	}
	t.Setenv("PATH", dir)

	probe := ProbeServiceManager()
	assertProbeKeys(t, probe)
	if probe["ok"] != true || probe["available"] != true {
		t.Fatalf("ok=%v available=%v, want both true (reason=%v)", probe["ok"], probe["available"], probe["reason"])
	}
	if probe["reason"] != nil {
		t.Fatalf("reason = %v, want nil", probe["reason"])
	}
	if probe["tool_path"] != script {
		t.Fatalf("tool_path = %v, want %q", probe["tool_path"], script)
	}
	if probe["version"] != "fake-manager 1.2.3" {
		t.Fatalf("version = %v, want fake-manager 1.2.3", probe["version"])
	}
	detail, _ := probe["detail"].(map[string]any)
	if detail["manager"] != expectedManager(osName) {
		t.Fatalf("detail.manager = %v, want %q", detail["manager"], expectedManager(osName))
	}
}

func TestProbeServiceManagerNonzeroExit(t *testing.T) {
	if runtime.GOOS == "windows" {
		t.Skip("sh script test")
	}
	osName := OSName()
	if expectedBinary(osName) == "" {
		t.Skip("unsupported platform")
	}
	dir := t.TempDir()
	script := filepath.Join(dir, expectedBinary(osName))
	if err := os.WriteFile(script, []byte("#!/bin/sh\nexit 7\n"), 0o755); err != nil {
		t.Fatal(err)
	}
	t.Setenv("PATH", dir)

	probe := ProbeServiceManager()
	assertProbeKeys(t, probe)
	if probe["ok"] != false || probe["reason"] != "nonzero_exit" {
		t.Fatalf("ok=%v reason=%v, want false/nonzero_exit", probe["ok"], probe["reason"])
	}
	if probe["tool_path"] != script || probe["version"] != nil {
		t.Fatalf("tool_path=%v version=%v", probe["tool_path"], probe["version"])
	}
}

func assertProbeKeys(t *testing.T, probe map[string]any) {
	t.Helper()
	for _, key := range []string{"ok", "available", "reason", "tool_path", "version", "detail"} {
		if _, exists := probe[key]; !exists {
			t.Fatalf("probe missing key %q: %v", key, probe)
		}
	}
}
