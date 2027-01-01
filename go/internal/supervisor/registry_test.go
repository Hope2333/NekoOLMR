package supervisor

import (
	"os"
	"path/filepath"
	"testing"

	"neko-olmr/go/internal/process"
)

func TestRegistryIndependentCrashWindows(t *testing.T) {
	reg := NewRegistry()
	now := func() float64 { return 100.0 }
	reg.Register("svc-a", &fakeHandle{alive: true}, Options{MaxRestarts: 2, RestartWindow: 100, Now: now})
	reg.Register("svc-b", &fakeHandle{alive: true}, Options{MaxRestarts: 3, RestartWindow: 100, Now: now})

	ts10, ts20, ts30 := 10.0, 20.0, 30.0
	if !reg.RecordCrashFor("svc-a", &ts10) || !reg.RecordCrashFor("svc-a", &ts20) {
		t.Fatal("svc-a first two crashes should be allowed")
	}
	if reg.RecordCrashFor("svc-a", &ts30) {
		t.Fatal("svc-a third crash should exhaust its own budget")
	}
	// svc-b has its own independent window
	if !reg.RecordCrashFor("svc-b", &ts10) || !reg.RecordCrashFor("svc-b", &ts20) || !reg.RecordCrashFor("svc-b", &ts30) {
		t.Fatal("svc-b crashes must not be affected by svc-a budget")
	}
	if reg.RecordCrashFor("svc-b", &ts30) {
		t.Fatal("svc-b 4th crash should exhaust budget")
	}
	if reg.RecordCrashFor("missing", &ts10) {
		t.Fatal("unknown service must not record crashes")
	}
}

func TestRegistrySelfhealTagsServiceAndGlobalCounters(t *testing.T) {
	home := t.TempDir()
	t.Setenv("HOME", home)
	sentinel := filepath.Join(home, "sentinel")
	if err := os.WriteFile(sentinel, nil, 0o600); err != nil {
		t.Fatal(err)
	}
	oldSchedule := BackoffSchedule
	BackoffSchedule = []float64{0, 0, 0, 0}
	defer func() { BackoffSchedule = oldSchedule }()
	ResetCounters()

	reg := NewRegistry()
	reg.Register("svc-a", &fakeHandle{alive: false}, Options{
		LivenessInterval: 0.001,
		MaxRestarts:      1,
		RestartWindow:    600,
		Sentinel:         sentinel,
	})
	reg.Register("svc-b", &fakeHandle{alive: false}, Options{
		LivenessInterval: 0.001,
		MaxRestarts:      1,
		RestartWindow:    600,
		Sentinel:         sentinel,
	})
	restartsA := 0
	result := reg.SelfhealFor("svc-a", SelfhealOptions{
		Restart: func() (Handle, error) {
			restartsA++
			return &fakeHandle{alive: false}, nil
		},
	})
	if result != "gave_up" || restartsA != 1 {
		t.Fatalf("result=%s restartsA=%d", result, restartsA)
	}
	if got := Counters()["net_restarts"]; got != 1 {
		t.Fatalf("global net_restarts = %d", got)
	}
	sawRestart, sawGaveUp := false, false
	for _, entry := range Metrics() {
		if entry["service"] != "svc-a" {
			continue
		}
		if entry["event"] == "restart" {
			sawRestart = true
		}
		if entry["event"] == "gave_up" {
			sawGaveUp = true
		}
	}
	if !sawRestart || !sawGaveUp {
		t.Fatalf("metrics missing service-tagged events: %+v", Metrics())
	}

	// svc-b is unaffected by svc-a's exhausted budget
	restartsB := 0
	result = reg.SelfhealFor("svc-b", SelfhealOptions{
		Restart: func() (Handle, error) {
			restartsB++
			return &fakeHandle{alive: false}, nil
		},
	})
	if result != "gave_up" || restartsB != 1 {
		t.Fatalf("svc-b result=%s restartsB=%d", result, restartsB)
	}
	if got := Counters()["net_restarts"]; got != 2 {
		t.Fatalf("global net_restarts after svc-b = %d", got)
	}
	ResetCounters()
}

func TestRegistrySelfhealPidHygiene(t *testing.T) {
	home := t.TempDir()
	t.Setenv("HOME", home)
	sentinel := filepath.Join(home, "sentinel")
	if err := os.WriteFile(sentinel, nil, 0o600); err != nil {
		t.Fatal(err)
	}
	oldSchedule := BackoffSchedule
	BackoffSchedule = []float64{0, 0, 0, 0}
	defer func() { BackoffSchedule = oldSchedule }()
	ResetCounters()

	// stale pid file from a dead pid must be cleaned up before restart
	if err := process.WritePidFile("svc-pid", process.PidInfo{Name: "svc-pid", PID: 999999}); err != nil {
		t.Fatal(err)
	}
	reg := NewRegistry()
	reg.Register("svc-pid", &fakeHandle{alive: false}, Options{
		LivenessInterval: 0.001,
		MaxRestarts:      1,
		Sentinel:         sentinel,
	})
	next := &process.Handle{Name: "svc-pid", PID: 4242}
	result := reg.SelfhealFor("svc-pid", SelfhealOptions{
		Restart: func() (Handle, error) { return next, nil },
	})
	if result != "gave_up" {
		t.Fatalf("result = %s", result)
	}
	info, err := process.ReadPidFile("svc-pid")
	if err != nil {
		t.Fatalf("pid file not written after restart: %v", err)
	}
	if info.PID != 4242 {
		t.Fatalf("pid file pid = %d want 4242", info.PID)
	}
	if handle, ok := reg.Get("svc-pid"); !ok || handle != next {
		t.Fatalf("registry handle not updated: %v ok=%v", handle, ok)
	}
	ResetCounters()
}

func TestRegistrySentinelGating(t *testing.T) {
	home := t.TempDir()
	t.Setenv("HOME", home)
	ResetCounters()
	reg := NewRegistry()
	reg.Register("svc-s", &fakeHandle{alive: false}, Options{
		LivenessInterval: 0.001,
		MaxRestarts:      3,
		Sentinel:         filepath.Join(home, "absent-sentinel"),
	})
	restarted := false
	stop := make(chan struct{})
	close(stop)
	result := reg.SelfhealFor("svc-s", SelfhealOptions{
		Restart: func() (Handle, error) {
			restarted = true
			return &fakeHandle{alive: false}, nil
		},
		Stop: stop,
	})
	if result != "stopped" || restarted {
		t.Fatalf("result=%s restarted=%v", result, restarted)
	}
	if Counters()["net_restarts"] != 0 {
		t.Fatalf("should not restart without sentinel: %+v", Counters())
	}
	ResetCounters()
}

func TestRegistryGetWatchUnregister(t *testing.T) {
	reg := NewRegistry()
	h := &fakeHandle{alive: false}
	reg.Register("svc-g", h, Options{LivenessInterval: 0.001})
	got, ok := reg.Get("svc-g")
	if !ok || got != h {
		t.Fatalf("Get = %v ok=%v", got, ok)
	}
	if result := reg.WatchFor("svc-g"); result != "crashed" {
		t.Fatalf("WatchFor = %s", result)
	}
	reg.Unregister("svc-g")
	if _, ok := reg.Get("svc-g"); ok {
		t.Fatal("Get after Unregister should fail")
	}
	if result := reg.WatchFor("svc-g"); result != "unknown" {
		t.Fatalf("WatchFor unknown = %s", result)
	}
	if result := reg.SelfhealFor("svc-g", SelfhealOptions{}); result != "unknown" {
		t.Fatalf("SelfhealFor unknown = %s", result)
	}
}
