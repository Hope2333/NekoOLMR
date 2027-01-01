package backendmgr

import (
	"fmt"
	"net/http"
	"os"
	"strconv"
	"strings"
	"sync"
	"sync/atomic"
	"testing"
	"time"

	"neko-olmr/go/internal/process"
	"neko-olmr/go/internal/service"
)

// TestHelperProcess is a fake backend child: the test binary re-runs itself
// with GO_WANT_HELPER_PROCESS=1 and `-- <mode> [port]`, so no real backend
// binary is ever executed.
func TestHelperProcess(t *testing.T) {
	if os.Getenv("GO_WANT_HELPER_PROCESS") != "1" {
		return
	}
	mode := "sleep"
	port := 0
	for i, arg := range os.Args {
		if arg == "--" && i+2 <= len(os.Args) {
			if i+1 < len(os.Args) {
				mode = os.Args[i+1]
			}
			if i+2 < len(os.Args) {
				port, _ = strconv.Atoi(os.Args[i+2])
			}
			break
		}
	}
	switch mode {
	case "llama-health":
		mux := http.NewServeMux()
		mux.HandleFunc("/health", func(w http.ResponseWriter, r *http.Request) {
			w.WriteHeader(http.StatusOK)
			_, _ = w.Write([]byte(`{"status":"ok"}`))
		})
		server := &http.Server{Addr: fmt.Sprintf("127.0.0.1:%d", port), Handler: mux}
		if err := server.ListenAndServe(); err != nil {
			os.Exit(2)
		}
	case "exit0":
		os.Exit(0)
	}
	os.Exit(0)
}

func helperSpec(port int) service.Spec {
	return service.Spec{
		Name:      "test-llama",
		Kind:      "llama",
		Binary:    os.Args[0],
		Args:      []string{"-test.run=TestHelperProcess", "--", "llama-health", strconv.Itoa(port)},
		Env:       map[string]string{"GO_WANT_HELPER_PROCESS": "1"},
		Port:      port,
		Readiness: service.ReadyHTTPHealth,
	}
}

func newTestManager(t *testing.T, models map[string]any) *Manager {
	t.Helper()
	t.Setenv("HOME", t.TempDir())
	m := NewManager(map[string]any{
		"models":    models,
		"port_pool": []any{18310, 18360},
	})
	m.host = "127.0.0.1"
	m.pollEvery = 25 * time.Millisecond
	m.maxPolls = 80
	m.buildSpec = func(name string, cfg map[string]any, port int) (service.Spec, error) {
		return helperSpec(port), nil
	}
	return m
}

func TestEnsureStartReuseAndStop(t *testing.T) {
	m := newTestManager(t, map[string]any{
		"test-llama": map[string]any{"path": "/models/test.gguf"},
	})
	t.Cleanup(func() { _ = m.Stop("test-llama") })

	if states := m.List(); len(states) != 0 {
		t.Fatalf("initial list = %+v", states)
	}
	backend, err := m.Ensure("test-llama", false)
	if err != nil {
		t.Fatalf("Ensure: %v", err)
	}
	if backend.Handle == nil || !backend.Handle.Alive() || backend.Handle.PID <= 0 || backend.Port <= 0 {
		t.Fatalf("backend = %+v", backend)
	}
	pid1, port1 := backend.Handle.PID, backend.Port

	// second Ensure reuses the live process
	again, err := m.Ensure("test-llama", false)
	if err != nil {
		t.Fatalf("second Ensure: %v", err)
	}
	if again.Handle.PID != pid1 || again.Port != port1 {
		t.Fatalf("second Ensure started new process: pid %d->%d port %d->%d", pid1, again.Handle.PID, port1, again.Port)
	}

	states := m.List()
	if len(states) != 1 || !states[0].Alive || states[0].PID != pid1 || states[0].Port != port1 || states[0].Name != "test-llama" {
		t.Fatalf("list = %+v", states)
	}

	if err := m.Stop("test-llama"); err != nil {
		t.Fatalf("Stop: %v", err)
	}
	if process.IsAlive(pid1) {
		t.Fatalf("pid %d still alive after Stop", pid1)
	}
	states = m.List()
	if states[0].Alive || states[0].PID != 0 {
		t.Fatalf("list after stop = %+v", states[0])
	}
	if err := m.Stop("test-llama"); err != nil {
		t.Fatalf("idempotent Stop: %v", err)
	}
	if err := m.Stop("nope"); err == nil || !strings.Contains(err.Error(), "unknown backend") {
		t.Fatalf("Stop unknown err = %v", err)
	}
	if _, err := m.Ensure("nope", false); err == nil || !strings.Contains(err.Error(), "unknown backend") {
		t.Fatalf("Ensure unknown err = %v", err)
	}
}

func TestEnsureReapIdle(t *testing.T) {
	m := newTestManager(t, map[string]any{
		"test-llama": map[string]any{"path": "/models/test.gguf"},
	})
	t.Cleanup(func() { _ = m.Stop("test-llama") })
	backend, err := m.Ensure("test-llama", false)
	if err != nil {
		t.Fatalf("Ensure: %v", err)
	}
	pid := backend.Handle.PID
	base := time.Now()

	// freshly used → not reaped
	m.UpdateLastUsed("test-llama", base)
	if reaped := m.Reap(base.Add(10 * time.Second)); len(reaped) != 0 {
		t.Fatalf("reaped too early: %v", reaped)
	}
	if !process.IsAlive(pid) {
		t.Fatal("process died early")
	}
	// active != 0 → not reaped even when idle
	backend.mu.Lock()
	backend.Active = 1
	backend.mu.Unlock()
	m.UpdateLastUsed("test-llama", base)
	if reaped := m.Reap(base.Add(10 * time.Minute)); len(reaped) != 0 {
		t.Fatalf("reaped active backend: %v", reaped)
	}
	backend.mu.Lock()
	backend.Active = 0
	backend.mu.Unlock()

	// idle beyond 300s default → reaped
	m.UpdateLastUsed("test-llama", base)
	reaped := m.Reap(base.Add(DefaultIdle + time.Second))
	if len(reaped) != 1 || reaped[0] != "test-llama" {
		t.Fatalf("reaped = %v", reaped)
	}
	if process.IsAlive(pid) {
		t.Fatalf("pid %d still alive after Reap", pid)
	}
	if states := m.List(); states[0].Alive {
		t.Fatalf("list after reap = %+v", states[0])
	}
	// repeated Reap is a no-op
	if reaped := m.Reap(base.Add(2 * DefaultIdle)); len(reaped) != 0 {
		t.Fatalf("second reap = %v", reaped)
	}
}

func TestEnsureConcurrentSerialized(t *testing.T) {
	m := newTestManager(t, map[string]any{
		"test-llama": map[string]any{"path": "/models/test.gguf"},
	})
	t.Cleanup(func() { _ = m.Stop("test-llama") })
	var inFlight int32
	var maxInFlight int32
	inner := m.buildSpec
	m.buildSpec = func(name string, cfg map[string]any, port int) (service.Spec, error) {
		current := atomic.AddInt32(&inFlight, 1)
		for {
			prev := atomic.LoadInt32(&maxInFlight)
			if current <= prev || atomic.CompareAndSwapInt32(&maxInFlight, prev, current) {
				break
			}
		}
		time.Sleep(120 * time.Millisecond)
		spec, err := inner(name, cfg, port)
		atomic.AddInt32(&inFlight, -1)
		return spec, err
	}

	var wg sync.WaitGroup
	pids := make([]int, 2)
	errs := make([]error, 2)
	for i := 0; i < 2; i++ {
		wg.Add(1)
		go func(idx int) {
			defer wg.Done()
			backend, err := m.Ensure("test-llama", false)
			errs[idx] = err
			if backend != nil && backend.Handle != nil {
				pids[idx] = backend.Handle.PID
			}
		}(i)
	}
	wg.Wait()
	for i, err := range errs {
		if err != nil {
			t.Fatalf("goroutine %d Ensure: %v", i, err)
		}
	}
	if atomic.LoadInt32(&maxInFlight) != 1 {
		t.Fatalf("launch lock not serialized: max concurrent buildSpec = %d", maxInFlight)
	}
	if pids[0] == 0 || pids[0] != pids[1] {
		t.Fatalf("concurrent Ensure did not share process: pids=%v", pids)
	}
}

func TestEnsureProcessExitsDuringStartup(t *testing.T) {
	m := newTestManager(t, map[string]any{
		"test-llama": map[string]any{"path": "/models/test.gguf"},
	})
	m.buildSpec = func(name string, cfg map[string]any, port int) (service.Spec, error) {
		return service.Spec{
			Name:   name,
			Kind:   "llama",
			Binary: os.Args[0],
			Args:   []string{"-test.run=TestHelperProcess", "--", "exit0"},
			Env:    map[string]string{"GO_WANT_HELPER_PROCESS": "1"},
		}, nil
	}
	_, err := m.Ensure("test-llama", false)
	if err == nil || !strings.Contains(err.Error(), "exited during startup") {
		t.Fatalf("err = %v", err)
	}
	states := m.List()
	if len(states) != 1 || states[0].Alive || states[0].PID != 0 {
		t.Fatalf("list after failed start = %+v", states)
	}
}

func TestEnsureRejectsNonExecutableBinary(t *testing.T) {
	t.Setenv("HOME", t.TempDir())
	t.Setenv("GATEWAY_LLAMA_BIN", t.TempDir()+"/missing")
	t.Setenv("PATH", t.TempDir())
	m := NewManager(map[string]any{
		"models": map[string]any{"test-llama": map[string]any{"path": "/models/test.gguf"}},
	})
	_, err := m.Ensure("test-llama", false)
	if err == nil || !strings.Contains(err.Error(), "GATEWAY_LLAMA_BIN") {
		t.Fatalf("err = %v", err)
	}
}

func TestEnsureVisionSwitchRestarts(t *testing.T) {
	m := newTestManager(t, map[string]any{
		"test-llama": map[string]any{"path": "/models/test.gguf", "mmproj": "/models/mmproj.gguf"},
	})
	t.Cleanup(func() { _ = m.Stop("test-llama") })

	backend, err := m.Ensure("test-llama", false)
	if err != nil {
		t.Fatalf("Ensure text: %v", err)
	}
	pid1 := backend.Handle.PID
	if backend.Vision {
		t.Fatal("vision should be false initially")
	}
	// non-vision request keeps the same process
	again, err := m.Ensure("test-llama", false)
	if err != nil || again.Handle.PID != pid1 {
		t.Fatalf("text Ensure reused=%v err=%v", again != nil && again.Handle != nil && again.Handle.PID == pid1, err)
	}
	// vision request restarts with mmproj loaded
	switched, err := m.Ensure("test-llama", true)
	if err != nil {
		t.Fatalf("Ensure vision: %v", err)
	}
	if !switched.Vision {
		t.Fatal("vision flag not set after switch")
	}
	if switched.Handle.PID == pid1 {
		t.Fatal("vision switch must start a new process")
	}
	if process.IsAlive(pid1) {
		t.Fatalf("old pid %d still alive after vision switch", pid1)
	}
	// already vision → reuse
	pid2 := switched.Handle.PID
	reused, err := m.Ensure("test-llama", true)
	if err != nil || reused.Handle.PID != pid2 {
		t.Fatalf("vision reuse failed: %v", err)
	}
}

func TestEnsureTerminatesOtherBackends(t *testing.T) {
	m := newTestManager(t, map[string]any{
		"test-a": map[string]any{"path": "/models/a.gguf"},
		"test-b": map[string]any{"path": "/models/b.gguf"},
	})
	t.Cleanup(func() {
		_ = m.Stop("test-a")
		_ = m.Stop("test-b")
	})
	a, err := m.Ensure("test-a", false)
	if err != nil {
		t.Fatalf("Ensure a: %v", err)
	}
	pidA := a.Handle.PID
	b, err := m.Ensure("test-b", false)
	if err != nil {
		t.Fatalf("Ensure b: %v", err)
	}
	if process.IsAlive(pidA) {
		t.Fatalf("backend a pid %d still alive after starting b", pidA)
	}
	if !b.Handle.Alive() {
		t.Fatal("backend b should be alive")
	}
	if a.Handle != nil {
		t.Fatal("backend a handle should be cleared")
	}
}

func TestNewManagerIdleFromConfig(t *testing.T) {
	t.Setenv("GATEWAY_IDLE", "")
	m := NewManager(map[string]any{"idle_seconds": 42.0})
	if m.idle != 42*time.Second {
		t.Fatalf("idle = %v", m.idle)
	}
	t.Setenv("GATEWAY_IDLE", "7")
	m = NewManager(map[string]any{"idle_seconds": 42.0})
	if m.idle != 7*time.Second {
		t.Fatalf("env idle = %v", m.idle)
	}
	t.Setenv("GATEWAY_IDLE", "")
	if got := NewManager(nil).idle; got != DefaultIdle {
		t.Fatalf("default idle = %v", got)
	}
}
