package netlayer

import (
	"encoding/json"
	"os"
	"path/filepath"
	"runtime"
	"strings"
	"testing"
	"time"

	"neko-olmr/go/internal/constants"
)

func setupTestLayer(t *testing.T) *NetLayer {
	t.Helper()
	t.Setenv("HOME", t.TempDir())
	t.Setenv("NEKO_NET_DISABLED", "")
	t.Setenv("NEKO_MIHOMO_BIN", "")
	nl := NewNetLayer()
	nl.SetStateDir(t.TempDir())
	t.Cleanup(func() { nl.Shutdown() })
	return nl
}

func writeFakeMihomo(t *testing.T, body string) string {
	t.Helper()
	if runtime.GOOS == "windows" {
		t.Skip("fake mihomo shell script requires sh")
	}
	dir := t.TempDir()
	path := filepath.Join(dir, "fake-mihomo")
	if err := os.WriteFile(path, []byte("#!/bin/sh\n"+body+"\n"), 0o755); err != nil {
		t.Fatalf("write fake mihomo: %v", err)
	}
	return path
}

func TestNewNetLayerZeroSideEffects(t *testing.T) {
	home := t.TempDir()
	t.Setenv("HOME", home)
	t.Setenv("NEKO_NET_DISABLED", "")
	stateDir := filepath.Join(home, "not-created-state")
	nl := NewNetLayer()
	nl.SetStateDir(stateDir)

	if nl.Disabled() {
		t.Fatal("expected disabled=false")
	}
	if nl.Available() {
		t.Fatal("expected available=false")
	}
	status := nl.Status()
	for _, key := range []string{"available", "disabled", "restarts", "reason", "state_dir", "pid"} {
		if _, ok := status[key]; !ok {
			t.Fatalf("status missing key %q: %v", key, status)
		}
	}
	if len(status) != 6 {
		t.Fatalf("status keys = %d, want 6: %v", len(status), status)
	}
	if status["reason"] != "not-started" {
		t.Fatalf("reason = %v, want not-started", status["reason"])
	}
	if status["state_dir"] != stateDir {
		t.Fatalf("state_dir = %v, want %q", status["state_dir"], stateDir)
	}
	if status["pid"] != nil {
		t.Fatalf("pid = %v, want nil", status["pid"])
	}
	if _, err := os.Stat(stateDir); !os.IsNotExist(err) {
		t.Fatalf("construction created stateDir: err=%v", err)
	}
}

func TestDisabledEnvValues(t *testing.T) {
	home := t.TempDir()
	t.Setenv("HOME", home)
	for _, value := range []string{"1", "true", "yes"} {
		t.Run("disabled="+value, func(t *testing.T) {
			t.Setenv("NEKO_NET_DISABLED", value)
			if !NewNetLayer().Disabled() {
				t.Fatalf("NEKO_NET_DISABLED=%q did not disable layer", value)
			}
		})
	}
	t.Run("disabled=0", func(t *testing.T) {
		t.Setenv("NEKO_NET_DISABLED", "0")
		if NewNetLayer().Disabled() {
			t.Fatal("NEKO_NET_DISABLED=0 should not disable layer")
		}
	})
}

func TestEnsureRunningDisabled(t *testing.T) {
	home := t.TempDir()
	t.Setenv("HOME", home)
	t.Setenv("NEKO_NET_DISABLED", "1")
	stateDir := filepath.Join(home, "disabled-state")
	nl := NewNetLayer()
	nl.SetStateDir(stateDir)

	status := nl.Status()
	if status["disabled"] != true {
		t.Fatalf("disabled = %v, want true", status["disabled"])
	}
	if status["available"] != false {
		t.Fatalf("available = %v, want false", status["available"])
	}
	if status["reason"] != "disabled" {
		t.Fatalf("reason = %v, want disabled", status["reason"])
	}

	ensure := nl.EnsureRunning()
	if ensure["available"] != false || ensure["disabled"] != true {
		t.Fatalf("EnsureRunning = %v", ensure)
	}
	if ensure["reason"] != "disabled" {
		t.Fatalf("EnsureRunning reason = %v, want disabled", ensure["reason"])
	}

	start := nl.Action("start")
	if start["ok"] != false || start["error"] != "network layer disabled" {
		t.Fatalf("Action(start) = %v", start)
	}
	restart := nl.Action("restart")
	if restart["ok"] != false || restart["error"] != "network layer disabled" {
		t.Fatalf("Action(restart) = %v", restart)
	}
	stop := nl.Action("stop")
	if stop["ok"] != true || stop["disabled"] != true || stop["available"] != false {
		t.Fatalf("Action(stop) = %v", stop)
	}

	if _, err := os.Stat(stateDir); !os.IsNotExist(err) {
		t.Fatalf("disabled EnsureRunning created stateDir: err=%v", err)
	}
}

func TestActionUnknownAndStopIdempotent(t *testing.T) {
	nl := setupTestLayer(t)

	unknown := nl.Action("bogus")
	if unknown["ok"] != false || unknown["error"] != "unknown action: bogus" {
		t.Fatalf("Action(bogus) = %v", unknown)
	}
	for i := 0; i < 2; i++ {
		stop := nl.Action("stop")
		if stop["ok"] != true {
			t.Fatalf("Action(stop) run %d = %v", i, stop)
		}
		if stop["available"] != false || stop["reason"] != "stopped" {
			t.Fatalf("Action(stop) run %d = %v", i, stop)
		}
		if stop["pid"] != nil {
			t.Fatalf("Action(stop) pid = %v, want nil", stop["pid"])
		}
	}
	// Shutdown itself is idempotent as well.
	nl.Shutdown()
	nl.Shutdown()
}

func TestEnsureRunningMissingBinaryDegrades(t *testing.T) {
	nl := setupTestLayer(t)
	missing := filepath.Join(t.TempDir(), "missing-mihomo")
	t.Setenv("NEKO_MIHOMO_BIN", missing)

	started := time.Now()
	result := nl.EnsureRunning()
	if time.Since(started) > 5*time.Second {
		t.Fatalf("EnsureRunning missing binary took too long: %v", time.Since(started))
	}
	if result["disabled"] != false {
		t.Fatalf("disabled = %v, want false", result["disabled"])
	}
	if result["available"] != false {
		t.Fatalf("available = %v, want false", result["available"])
	}
	if result["pid"] != nil {
		t.Fatalf("pid = %v, want nil", result["pid"])
	}
	reason, _ := result["reason"].(string)
	if reason == "" {
		t.Fatal("reason is empty, want non-empty degradation reason")
	}
	if !strings.HasPrefix(reason, "ProcessError: ") {
		t.Fatalf("reason = %q, want ProcessError prefix", reason)
	}

	for _, path := range []string{
		filepath.Join(nl.stateDir, "config.yaml"),
		filepath.Join(nl.stateDir, "run", "state.json"),
		filepath.Join(nl.stateDir, "run", "mihomo.yaml"),
	} {
		if _, err := os.Stat(path); err != nil {
			t.Fatalf("expected explicit stateDir artifact %s: %v", path, err)
		}
	}

	// Repeated EnsureRunning stays degraded and does not panic.
	again := nl.EnsureRunning()
	if again["available"] != false || again["reason"] == "" {
		t.Fatalf("second EnsureRunning = %v", again)
	}
}

func TestActionStartAndRestartDegrade(t *testing.T) {
	nl := setupTestLayer(t)
	t.Setenv("NEKO_MIHOMO_BIN", filepath.Join(t.TempDir(), "missing-mihomo"))

	start := nl.Action("start")
	if start["ok"] != true {
		t.Fatalf("Action(start) ok = %v, want true (ensure degrades inside)", start["ok"])
	}
	if start["available"] != false {
		t.Fatalf("Action(start) available = %v, want false", start["available"])
	}
	if reason, _ := start["reason"].(string); !strings.HasPrefix(reason, "ProcessError: ") {
		t.Fatalf("Action(start) reason = %q", start["reason"])
	}

	restart := nl.Action("restart")
	if restart["ok"] != true || restart["available"] != false {
		t.Fatalf("Action(restart) = %v", restart)
	}
	if reason, _ := restart["reason"].(string); !strings.HasPrefix(reason, "ProcessError: ") {
		t.Fatalf("Action(restart) reason = %q", restart["reason"])
	}
}

func TestEnsureRunningFakeMihomoExits(t *testing.T) {
	nl := setupTestLayer(t)
	t.Setenv("NEKO_MIHOMO_BIN", writeFakeMihomo(t, "exit 1"))

	started := time.Now()
	result := nl.EnsureRunning()
	if time.Since(started) > 5*time.Second {
		t.Fatalf("exit quick took too long: %v", time.Since(started))
	}
	if result["available"] != false {
		t.Fatalf("available = %v, want false", result["available"])
	}
	reason, _ := result["reason"].(string)
	if !strings.HasPrefix(reason, "ProcessError: ") {
		t.Fatalf("reason = %q, want ProcessError prefix", reason)
	}
	if !strings.Contains(reason, "进程已退出") {
		t.Fatalf("reason = %q, want exit message", reason)
	}
}

func TestEnsureRunningFakeMihomoTimeout(t *testing.T) {
	oldDeadline, oldInterval := readyPollDeadline, readyPollInterval
	readyPollDeadline = 300 * time.Millisecond
	readyPollInterval = 50 * time.Millisecond
	t.Cleanup(func() {
		readyPollDeadline = oldDeadline
		readyPollInterval = oldInterval
	})

	home := t.TempDir()
	t.Setenv("HOME", home)
	t.Setenv("NEKO_NET_DISABLED", "")
	nl := NewNetLayer()
	nl.SetStateDir(t.TempDir())
	t.Cleanup(func() { nl.Shutdown() })
	t.Setenv("NEKO_MIHOMO_BIN", writeFakeMihomo(t, "sleep 30"))

	started := time.Now()
	result := nl.EnsureRunning()
	if time.Since(started) > 8*time.Second {
		t.Fatalf("timeout test took too long: %v", time.Since(started))
	}
	if result["available"] != false {
		t.Fatalf("available = %v, want false", result["available"])
	}
	reason, _ := result["reason"].(string)
	if !strings.HasPrefix(reason, "ProcessError: ") {
		t.Fatalf("reason = %q, want ProcessError prefix", reason)
	}
	if !strings.Contains(reason, "超时") {
		t.Fatalf("reason = %q, want timeout message", reason)
	}
	pidPath := filepath.Join(home, ".local", "share", "neko-olmr", "net", "run", "mihomo.pid")
	if _, err := os.Stat(pidPath); !os.IsNotExist(err) {
		t.Fatalf("fake mihomo pid file should be removed after timeout: err=%v", err)
	}
	if nl.Status()["pid"] != nil {
		t.Fatalf("Status pid = %v, want nil", nl.Status()["pid"])
	}
}

func TestStatusSnapshotSchema(t *testing.T) {
	t.Setenv("HOME", t.TempDir())
	t.Setenv("NEKO_NET_DISABLED", "1")
	nl := NewNetLayer()
	nl.SetStateDir(t.TempDir())

	schemaBytes, err := os.ReadFile(filepath.Join("..", "..", "..", "contracts", "schemas", "net-status.schema.json"))
	if err != nil {
		t.Fatalf("read net-status schema: %v", err)
	}
	var schema struct {
		Required   []string       `json:"required"`
		Properties map[string]any `json:"properties"`
	}
	if err := json.Unmarshal(schemaBytes, &schema); err != nil {
		t.Fatalf("parse net-status schema: %v", err)
	}
	if len(schema.Required) != 8 {
		t.Fatalf("schema required keys = %d, want 8: %v", len(schema.Required), schema.Required)
	}

	snapshot := nl.StatusSnapshot()
	if len(snapshot) != len(schema.Required) {
		t.Fatalf("snapshot keys = %d, want %d: %v", len(snapshot), len(schema.Required), snapshot)
	}
	want := make(map[string]bool, len(schema.Required))
	for _, key := range schema.Required {
		want[key] = true
		if _, ok := snapshot[key]; !ok {
			t.Fatalf("snapshot missing schema key %q: %v", key, snapshot)
		}
		if _, ok := schema.Properties[key]; !ok {
			t.Fatalf("schema property %q missing", key)
		}
	}
	for key := range snapshot {
		if !want[key] {
			t.Fatalf("snapshot has extra key %q not in schema required", key)
		}
	}

	encoded, err := json.Marshal(snapshot)
	if err != nil {
		t.Fatalf("json.Marshal(snapshot): %v", err)
	}
	var decoded map[string]any
	if err := json.Unmarshal(encoded, &decoded); err != nil {
		t.Fatalf("json.Unmarshal(snapshot): %v", err)
	}
	if available, ok := decoded["available"].(bool); !ok || available {
		t.Fatalf("available = %v, want false", decoded["available"])
	}
	if running, ok := decoded["running"].(bool); !ok || running {
		t.Fatalf("running = %v, want false", decoded["running"])
	}
	if decoded["pid"] != nil {
		t.Fatalf("pid = %v, want nil", decoded["pid"])
	}
	if mixedPort, ok := decoded["mixed_port"].(float64); !ok || int(mixedPort) != constants.MixedPort {
		t.Fatalf("mixed_port = %v, want %d", decoded["mixed_port"], constants.MixedPort)
	}
	if decoded["ec_url"] != constants.ECURL {
		t.Fatalf("ec_url = %v, want %s", decoded["ec_url"], constants.ECURL)
	}
	nodes, ok := decoded["nodes"].(map[string]any)
	if !ok {
		t.Fatalf("nodes = %T, want object", decoded["nodes"])
	}
	if len(nodes) != 3 || nodes["total"] != float64(0) || nodes["alive"] != float64(0) || nodes["selected"] != "" {
		t.Fatalf("nodes = %v, want zero object", nodes)
	}
	egress, ok := decoded["egress"].(map[string]any)
	if !ok {
		t.Fatalf("egress = %T, want object", decoded["egress"])
	}
	if len(egress) != 3 || egress["ip"] != "" || egress["country"] != "" || egress["ms"] != float64(0) {
		t.Fatalf("egress = %v, want zero object", egress)
	}
	updatedAt, ok := decoded["updated_at"].(string)
	if !ok || !strings.HasSuffix(updatedAt, "Z") {
		t.Fatalf("updated_at = %v, want UTC Z timestamp", decoded["updated_at"])
	}
	if _, err := time.Parse(time.RFC3339Nano, updatedAt); err != nil {
		t.Fatalf("updated_at %q not RFC3339: %v", updatedAt, err)
	}
}
