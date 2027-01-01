package supervisor

import (
	"errors"
	"os"
	"path/filepath"
	"testing"

	"neko-olmr/go/internal/constants"
)

type fakeHandle struct{ alive bool }

func (f *fakeHandle) Alive() bool { return f.alive }

func TestWatchCrashed(t *testing.T) {
	sup := NewSupervisor(nil, Options{LivenessInterval: 0.001})
	result := sup.Watch(&fakeHandle{alive: false})
	if result != "crashed" || sup.RestartCount != 1 || sup.GaveUp {
		t.Fatalf("result=%s count=%d gaveUp=%v", result, sup.RestartCount, sup.GaveUp)
	}
}

func TestWatchGivesUpAfterBudget(t *testing.T) {
	sup := NewSupervisor(nil, Options{LivenessInterval: 0.001, MaxRestarts: 3, RestartWindow: 600, Now: func() float64 { return 103.0 }})
	for i := 0; i < 3; i++ {
		now := float64(100 + i)
		if !sup.RecordCrash(&now) {
			t.Fatalf("crash %d should be allowed", i)
		}
	}
	if sup.RestartCount != 3 {
		t.Fatalf("restart count = %d", sup.RestartCount)
	}
	now := 103.0
	if sup.RecordCrash(&now) {
		t.Fatal("4th crash should exhaust budget")
	}
	if !sup.GaveUp || sup.RestartCount != 3 {
		t.Fatalf("gaveUp=%v count=%d", sup.GaveUp, sup.RestartCount)
	}
	if result := sup.Watch(&fakeHandle{alive: false}); result != "gave_up" {
		t.Fatalf("watch = %s", result)
	}
}

func TestCrashCountRetainedAndPruned(t *testing.T) {
	sup := NewSupervisor(nil, Options{MaxRestarts: 2, RestartWindow: 100})
	now := 10.0
	if !sup.RecordCrash(&now) {
		t.Fatal("first should pass")
	}
	now = 20.0
	if !sup.RecordCrash(&now) {
		t.Fatal("second should pass")
	}
	if sup.RestartCount != 2 {
		t.Fatalf("count = %d", sup.RestartCount)
	}
	now = 500.0 // outside window → pruned
	if !sup.RecordCrash(&now) {
		t.Fatal("after window prune crash should pass")
	}
	if sup.RestartCount != 3 {
		t.Fatalf("count = %d", sup.RestartCount)
	}
}

func TestDefaults(t *testing.T) {
	sup := NewSupervisor(nil, Options{})
	if sup.MaxRestarts != 5 || sup.RestartWindow != 600 || sup.LivenessInterval != 30 || sup.MaxProbeFailures != 3 {
		t.Fatalf("defaults = %+v", sup)
	}
}

func TestConfigOverrides(t *testing.T) {
	config := map[string]any{
		"health": map[string]any{
			"liveness_interval":  5.0,
			"max_restarts":       9,
			"restart_window":     120.0,
			"max_probe_failures": 7,
		},
	}
	sup := NewSupervisor(config, Options{})
	if sup.LivenessInterval != 5 || sup.MaxRestarts != 9 || sup.RestartWindow != 120 || sup.MaxProbeFailures != 7 {
		t.Fatalf("config overrides = %+v", sup)
	}
	sup = NewSupervisor(config, Options{LivenessInterval: 1, MaxRestarts: 2})
	if sup.LivenessInterval != 1 || sup.MaxRestarts != 2 {
		t.Fatalf("explicit opts should win: %+v", sup)
	}
}

func TestGatewayOwnedSentinel(t *testing.T) {
	home := t.TempDir()
	t.Setenv("HOME", home)
	path := GatewayOwnedSentinel()
	want := filepath.Join(home, ".local/share/neko-olmr/net/.gateway-owned")
	if path != want {
		t.Fatalf("sentinel = %s want %s", path, want)
	}
	if GatewayOwned("") {
		t.Fatal("sentinel should not exist yet")
	}
	if err := os.MkdirAll(filepath.Dir(path), 0o700); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(path, nil, 0o600); err != nil {
		t.Fatal(err)
	}
	if !GatewayOwned("") {
		t.Fatal("sentinel should exist")
	}
	custom := filepath.Join(t.TempDir(), "marker")
	if err := os.WriteFile(custom, nil, 0o600); err != nil {
		t.Fatal(err)
	}
	if !GatewayOwned(custom) {
		t.Fatal("custom sentinel should exist")
	}
}

func TestBackoffSchedule(t *testing.T) {
	sup := NewSupervisor(nil, Options{})
	cases := map[int]float64{0: 0, -1: 0, 1: 3, 2: 6, 3: 12, 4: 30, 5: 30, 10: 30}
	for attempt, want := range cases {
		if got := sup.Backoff(attempt); got != want {
			t.Fatalf("attempt %d: got %v want %v", attempt, got, want)
		}
	}
}

func TestRecordActionCountersAndMetrics(t *testing.T) {
	ResetCounters()
	RecordAction("restart", map[string]any{"attempt": 1, "backoff": 3.0})
	RecordAction("force_refresh", map[string]any{"failures": 3})
	RecordAction("gave_up", map[string]any{"restarts": 5})
	RecordAction("restart_failed", map[string]any{"error": "x"})
	got := Counters()
	if got["net_restarts"] != 1 || got["net_force_refresh"] != 1 {
		t.Fatalf("counters = %+v", got)
	}
	entries := Metrics()
	if len(entries) != 4 {
		t.Fatalf("metrics len = %d", len(entries))
	}
	if entries[0]["event"] != "restart" || entries[0]["attempt"] != 1 {
		t.Fatalf("entry = %+v", entries[0])
	}
	if _, ok := entries[0]["ts"]; !ok {
		t.Fatal("entry missing ts")
	}
	ResetCounters()
	if got := Counters(); got["net_restarts"] != 0 || got["net_force_refresh"] != 0 || len(Metrics()) != 0 {
		t.Fatalf("after reset = %+v", got)
	}
}

func TestMetricsBounded(t *testing.T) {
	ResetCounters()
	for i := 0; i < MetricsMax+20; i++ {
		RecordAction("probe", map[string]any{"i": i})
	}
	entries := Metrics()
	if len(entries) != MetricsMax {
		t.Fatalf("metrics len = %d", len(entries))
	}
	if entries[len(entries)-1]["i"] != MetricsMax+19 {
		t.Fatalf("last = %+v", entries[len(entries)-1])
	}
	ResetCounters()
}

func TestSelfhealRestartsWithBackoffAndGivesUp(t *testing.T) {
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

	sup := NewSupervisor(nil, Options{
		LivenessInterval: 0.001,
		MaxRestarts:      2,
		RestartWindow:    600,
		Sentinel:         sentinel,
	})
	restarts := 0
	result := sup.SelfhealLoop(&fakeHandle{alive: false}, SelfhealOptions{
		Restart: func() (Handle, error) {
			restarts++
			return &fakeHandle{alive: false}, nil
		},
	})
	if result != "gave_up" {
		t.Fatalf("result = %s", result)
	}
	if restarts != 2 || Counters()["net_restarts"] != 2 {
		t.Fatalf("restarts=%d counters=%+v", restarts, Counters())
	}
	if sup.RestartCount != 2 || !sup.GaveUp {
		t.Fatalf("sup = %+v", sup)
	}
}

func TestSelfhealRestartFailureRecorded(t *testing.T) {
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
	sup := NewSupervisor(nil, Options{
		LivenessInterval: 0.001,
		MaxRestarts:      1,
		Sentinel:         sentinel,
	})
	result := sup.SelfhealLoop(&fakeHandle{alive: false}, SelfhealOptions{
		Restart: func() (Handle, error) { return nil, errors.New("boom") },
	})
	if result != "gave_up" {
		t.Fatalf("result = %s", result)
	}
	found := false
	for _, entry := range Metrics() {
		if entry["event"] == "restart_failed" {
			found = true
		}
	}
	if !found {
		t.Fatalf("metrics = %+v", Metrics())
	}
}

func TestSelfhealForceRefreshAfterProbeFailures(t *testing.T) {
	home := t.TempDir()
	t.Setenv("HOME", home)
	sentinel := filepath.Join(home, "sentinel")
	if err := os.WriteFile(sentinel, nil, 0o600); err != nil {
		t.Fatal(err)
	}
	ResetCounters()
	stop := make(chan struct{})
	refreshed := make(chan struct{}, 1)
	sup := NewSupervisor(nil, Options{
		LivenessInterval: 0.001,
		MaxProbeFailures: 3,
		Sentinel:         sentinel,
	})
	done := make(chan string, 1)
	go func() {
		done <- sup.SelfhealLoop(&fakeHandle{alive: true}, SelfhealOptions{
			Probe: func() []string { return nil },
			Refresh: func() error {
				select {
				case refreshed <- struct{}{}:
				default:
				}
				return nil
			},
			Stop: stop,
		})
	}()
	<-refreshed
	close(stop)
	if result := <-done; result != "stopped" {
		t.Fatalf("result = %s", result)
	}
	if Counters()["net_force_refresh"] < 1 {
		t.Fatalf("counters = %+v", Counters())
	}
}

func TestSelfhealProbeHealthyResets(t *testing.T) {
	home := t.TempDir()
	t.Setenv("HOME", home)
	sentinel := filepath.Join(home, "sentinel")
	if err := os.WriteFile(sentinel, nil, 0o600); err != nil {
		t.Fatal(err)
	}
	ResetCounters()
	stop := make(chan struct{})
	probes := make(chan struct{}, 4)
	sup := NewSupervisor(nil, Options{
		LivenessInterval: 0.001,
		MaxProbeFailures: 3,
		Sentinel:         sentinel,
	})
	done := make(chan string, 1)
	go func() {
		done <- sup.SelfhealLoop(&fakeHandle{alive: true}, SelfhealOptions{
			Probe: func() []string {
				select {
				case probes <- struct{}{}:
				default:
				}
				return []string{"node-a"}
			},
			Refresh: func() error { return nil },
			Stop:    stop,
		})
	}()
	<-probes
	close(stop)
	if result := <-done; result != "stopped" {
		t.Fatalf("result = %s", result)
	}
	if Counters()["net_force_refresh"] != 0 {
		t.Fatalf("healthy probe should not refresh: %+v", Counters())
	}
}

func TestSelfhealStopped(t *testing.T) {
	sup := NewSupervisor(nil, Options{Sentinel: filepath.Join(t.TempDir(), "none")})
	stop := make(chan struct{})
	close(stop)
	if result := sup.SelfhealLoop(&fakeHandle{alive: true}, SelfhealOptions{Stop: stop}); result != "stopped" {
		t.Fatalf("result = %s", result)
	}
}

func TestSelfhealWaitsForSentinel(t *testing.T) {
	home := t.TempDir()
	t.Setenv("HOME", home)
	ResetCounters()
	stop := make(chan struct{})
	sup := NewSupervisor(nil, Options{LivenessInterval: 0.001, Sentinel: filepath.Join(home, "absent")})
	done := make(chan string, 1)
	go func() {
		done <- sup.SelfhealLoop(&fakeHandle{alive: false}, SelfhealOptions{
			Restart: func() (Handle, error) { return &fakeHandle{alive: false}, nil },
			Stop:    stop,
		})
	}()
	close(stop)
	if result := <-done; result != "stopped" {
		t.Fatalf("result = %s", result)
	}
	if sup.RestartCount != 0 {
		t.Fatalf("should not restart without sentinel: %d", sup.RestartCount)
	}
	if constants.StateDir() == "" {
		t.Fatal("unexpected empty state dir")
	}
}
