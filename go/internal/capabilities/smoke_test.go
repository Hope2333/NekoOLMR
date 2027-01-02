package capabilities

import (
	"context"
	"encoding/json"
	"testing"
	"time"
)

func TestProbeAllSmoke(t *testing.T) {
	t.Setenv("PATH", t.TempDir())
	t.Setenv("CHROME_BIN", "")
	ClearCache()
	defer ClearCache()

	snap := ProbeAll()
	if snap.SchemaVersion != "1" {
		t.Fatalf("schema_version = %q, want 1", snap.SchemaVersion)
	}
	switch snap.Platform.OS {
	case "linux", "darwin", "win32":
	default:
		t.Fatalf("platform.os = %q, want linux|darwin|win32", snap.Platform.OS)
	}
	if snap.Platform.Arch == "" {
		t.Fatal("platform.arch is empty")
	}
	if len(CapabilityIDs) != 11 || len(snap.Capabilities) != 11 {
		t.Fatalf("capability count: ids=%d snap=%d, want 11", len(CapabilityIDs), len(snap.Capabilities))
	}
	for _, id := range CapabilityIDs {
		p, ok := snap.Capabilities[id]
		if !ok {
			t.Fatalf("snapshot missing capability %q", id)
		}
		if p.Detail == nil {
			t.Fatalf("%s: detail is nil", id)
		}
		if p.Available {
			if p.Reason != nil {
				t.Fatalf("%s: available probe has reason %q", id, *p.Reason)
			}
		} else {
			if p.Reason == nil || !isReason(*p.Reason) {
				t.Fatalf("%s: unavailable probe has invalid reason %v", id, p.Reason)
			}
		}
	}

	raw, err := json.Marshal(snap)
	if err != nil {
		t.Fatal(err)
	}
	var decoded map[string]any
	if err := json.Unmarshal(raw, &decoded); err != nil {
		t.Fatal(err)
	}
	caps, _ := decoded["capabilities"].(map[string]any)
	for _, id := range CapabilityIDs {
		entry, ok := caps[id].(map[string]any)
		if !ok {
			t.Fatalf("%s: missing from JSON snapshot", id)
		}
		for _, key := range []string{"available", "reason", "tool_path", "version", "detail"} {
			if _, exists := entry[key]; !exists {
				t.Fatalf("%s: JSON missing key %q", id, key)
			}
		}
	}
}

func TestProbeTTLAndClearCacheSmoke(t *testing.T) {
	oldLook, oldRun, oldNow := lookPath, runCommand, now
	ClearCache()
	t.Cleanup(func() {
		lookPath, runCommand, now = oldLook, oldRun, oldNow
		ClearCache()
	})

	fixed := time.Unix(1000, 0)
	now = func() time.Time { return fixed }
	lookPath = func(binary string) (string, error) { return "/usr/bin/" + binary, nil }
	calls := 0
	runCommand = func(argv []string, timeout time.Duration) (string, int, error) {
		calls++
		return "git version 2.40.0\n", 0, nil
	}

	p1 := Probe("git")
	if !p1.Available || p1.Reason != nil {
		t.Fatalf("git probe = available:%v reason:%v", p1.Available, p1.Reason)
	}
	n := calls
	Probe("git")
	if calls != n {
		t.Fatalf("second Probe within TTL re-ran commands: %d -> %d", n, calls)
	}

	now = func() time.Time { return fixed.Add(TTL + time.Second) }
	Probe("git")
	if calls <= n {
		t.Fatalf("Probe after TTL did not re-probe: %d -> %d", n, calls)
	}

	ClearCache()
	if got := Probe("no_such_capability"); got.Available || got.Reason == nil || *got.Reason != "probe_failed" {
		t.Fatalf("unknown probe = %+v", got)
	}
	if LastReason("git") != nil {
		t.Fatalf("LastReason not cleared: %v", *LastReason("git"))
	}
}

func TestRunCmdSmoke(t *testing.T) {
	oldLook, oldRun := lookPath, runCommand
	ClearCache()
	t.Cleanup(func() {
		lookPath, runCommand = oldLook, oldRun
		ClearCache()
	})

	if _, _, reason, ok := RunCmd("bogus", []string{"true"}, time.Second); ok || reason == nil || *reason != "probe_failed" {
		t.Fatalf("unknown RunCmd = reason:%v ok:%v", reason, ok)
	}

	lookPath = func(binary string) (string, error) { return "/usr/bin/" + binary, nil }
	runCommand = func(argv []string, timeout time.Duration) (string, int, error) {
		return "fatal\n", 128, nil
	}
	ClearCache()
	out, rc, reason, ok := RunCmd("git", []string{"git", "rev-parse"}, time.Second)
	if !ok || rc != 128 || reason == nil || *reason != "nonzero_exit" || out != "fatal\n" {
		t.Fatalf("nonzero RunCmd = out:%q rc:%d reason:%v ok:%v", out, rc, reason, ok)
	}
	if lr := LastReason("git"); lr == nil || *lr != "nonzero_exit" {
		t.Fatalf("LastReason(git) = %v, want nonzero_exit", lr)
	}

	runCommand = func(argv []string, timeout time.Duration) (string, int, error) {
		return "", -1, context.DeadlineExceeded
	}
	ClearCache()
	_, _, reason, ok = RunCmd("git", []string{"git", "--version"}, time.Second)
	if ok || reason == nil || *reason != "timeout" {
		t.Fatalf("timeout RunCmd = reason:%v ok:%v", reason, ok)
	}
}
