package process

import (
	"context"
	"fmt"
	"os"
	"os/signal"
	"path/filepath"
	"runtime"
	"strings"
	"syscall"
	"testing"
	"time"

	"neko-olmr/go/internal/constants"
)

// TestHelperProcess is the self-exec helper: the test binary re-runs itself
// with GO_WANT_HELPER_PROCESS=1 and `-- <mode>` so generic Start/Stop tests do
// not depend on any external binary.
func TestHelperProcess(t *testing.T) {
	if os.Getenv("GO_WANT_HELPER_PROCESS") != "1" {
		return
	}
	mode := "sleep"
	for i, arg := range os.Args {
		if arg == "--" && i+1 < len(os.Args) {
			mode = os.Args[i+1]
			break
		}
	}
	switch mode {
	case "sleep":
		time.Sleep(30 * time.Second)
	case "exit0":
		os.Exit(0)
	case "exit3":
		os.Exit(3)
	case "ignore-term":
		signal.Ignore(syscall.SIGTERM)
		fmt.Fprintln(os.Stdout, "READY-IGNORE-TERM")
		time.Sleep(30 * time.Second)
	case "log":
		for i := 0; i < 100; i++ {
			fmt.Fprintf(os.Stdout, "log-line-%03d-padding-padding-padding\n", i)
		}
		os.Exit(0)
	}
	os.Exit(0)
}

func helperSpec(t *testing.T, mode, name string) Spec {
	t.Helper()
	return Spec{
		Name:      name,
		Binary:    os.Args[0],
		Args:      []string{"-test.run=TestHelperProcess", "--", mode},
		Env:       []string{"GO_WANT_HELPER_PROCESS=1"},
		StopGrace: 0.3,
	}
}

func waitForLogContains(t *testing.T, path, needle string, timeout time.Duration) {
	t.Helper()
	deadline := time.Now().Add(timeout)
	for time.Now().Before(deadline) {
		data, err := os.ReadFile(path)
		if err == nil && strings.Contains(string(data), needle) {
			return
		}
		time.Sleep(20 * time.Millisecond)
	}
	t.Fatalf("log %s did not contain %q within %v", path, needle, timeout)
}

func TestGenericStartStop(t *testing.T) {
	t.Run("normal-start-pidfile-and-exit", func(t *testing.T) {
		setupProcessHome(t)
		handle, err := Start(helperSpec(t, "sleep", "generic-sleep"))
		if err != nil {
			t.Fatalf("start: %v", err)
		}
		defer handle.Stop()
		if !handle.Alive() {
			t.Fatal("expected child alive after Start")
		}
		if handle.Name != "generic-sleep" || handle.PID <= 0 {
			t.Fatalf("handle name=%q pid=%d", handle.Name, handle.PID)
		}
		info, err := ReadPidFile("generic-sleep")
		if err != nil {
			t.Fatalf("read pid file: %v", err)
		}
		if info.PID != handle.PID || info.Name != "generic-sleep" || info.Exe != os.Args[0] || info.StartedAt == "" {
			t.Fatalf("pid info = %+v", info)
		}
		if st, err := os.Stat(filepath.Join(constants.StateDir(), "run", "generic-sleep.pid")); err != nil {
			t.Fatalf("pid file stat: %v", err)
		} else if st.Mode().Perm() != 0o600 {
			t.Fatalf("pid file mode = %o", st.Mode().Perm())
		}
		handle.Stop()
		if handle.Alive() {
			t.Fatal("child still alive after Stop")
		}
		if IsAlive(handle.PID) {
			t.Fatalf("pid %d still alive", handle.PID)
		}
		if _, err := os.Stat(filepath.Join(constants.StateDir(), "run", "generic-sleep.pid")); !os.IsNotExist(err) {
			t.Fatalf("pid file should be removed after Stop, err=%v", err)
		}

		// immediate-exit child reports its exit code via Wait.
		exitHandle, err := Start(helperSpec(t, "exit3", "generic-exit"))
		if err != nil {
			t.Fatalf("start exit0: %v", err)
		}
		code, err := exitHandle.Wait(5.0)
		if err != nil {
			t.Fatalf("wait: %v", err)
		}
		if code != 3 {
			t.Fatalf("exit code = %d, want 3", code)
		}
		if exitHandle.Alive() {
			t.Fatal("exited child reported alive")
		}
		exitHandle.Stop()
	})

	t.Run("sigterm-ignored-then-sigkill", func(t *testing.T) {
		if runtime.GOOS == "windows" {
			t.Skip("POSIX SIGTERM ignore semantics")
		}
		setupProcessHome(t)
		spec := helperSpec(t, "ignore-term", "generic-ignore")
		spec.StopGrace = 0.3
		handle, err := Start(spec)
		if err != nil {
			t.Fatalf("start: %v", err)
		}
		logPath := filepath.Join(constants.StateDir(), "logs", "generic-ignore.log")
		waitForLogContains(t, logPath, "READY-IGNORE-TERM", 3*time.Second)
		start := time.Now()
		handle.Stop()
		elapsed := time.Since(start)
		if handle.Alive() {
			t.Fatal("unresponsive child still alive after SIGKILL")
		}
		if elapsed < 250*time.Millisecond {
			t.Fatalf("stop returned too fast (%v): SIGTERM grace was not honored", elapsed)
		}
		if elapsed > 3*time.Second {
			t.Fatalf("stop took too long: %v", elapsed)
		}
	})

	t.Run("log-write-and-rotate", func(t *testing.T) {
		setupProcessHome(t)
		spec := helperSpec(t, "log", "generic-log")
		spec.LogMaxBytes = 256
		spec.LogBackups = 2
		handle, err := Start(spec)
		if err != nil {
			t.Fatalf("start: %v", err)
		}
		if _, err := handle.Wait(5.0); err != nil {
			t.Fatalf("wait: %v", err)
		}
		handle.Stop()
		logPath := filepath.Join(constants.StateDir(), "logs", "generic-log.log")
		data, err := os.ReadFile(logPath)
		if err != nil {
			t.Fatalf("read log: %v", err)
		}
		if !strings.Contains(string(data), "log-line-") {
			t.Fatalf("log content missing lines: %q", string(data))
		}
		if _, err := os.Stat(logPath + ".1"); err != nil {
			t.Fatalf("expected rotated backup .1: %v", err)
		}
	})

	t.Run("stale-pid-cleanup", func(t *testing.T) {
		setupProcessHome(t)
		exitHandle, err := Start(helperSpec(t, "exit0", "generic-stale"))
		if err != nil {
			t.Fatalf("start: %v", err)
		}
		if _, err := exitHandle.Wait(5.0); err != nil {
			t.Fatalf("wait: %v", err)
		}
		deadPID := exitHandle.PID
		exitHandle.Stop()

		if err := WritePidFile("stale-proc", PidInfo{
			Name:      "stale-proc",
			PID:       deadPID,
			StartedAt: time.Now().UTC().Format(time.RFC3339),
			Exe:       "/nonexistent/bin",
		}); err != nil {
			t.Fatalf("write stale pid: %v", err)
		}
		info, cleaned := CleanupStalePid("stale-proc")
		if !cleaned || info == nil || info.PID != deadPID {
			t.Fatalf("CleanupStalePid = (%+v, %v), want stale %d", info, cleaned, deadPID)
		}
		if _, err := ReadPidFile("stale-proc"); !os.IsNotExist(err) {
			t.Fatalf("stale pid file not removed: %v", err)
		}

		// A live pid (our own) must not be cleaned.
		if err := WritePidFile("live-proc", PidInfo{Name: "live-proc", PID: os.Getpid()}); err != nil {
			t.Fatalf("write live pid: %v", err)
		}
		if _, cleaned := CleanupStalePid("live-proc"); cleaned {
			t.Fatal("live pid file treated as stale")
		}
		if _, err := ReadPidFile("live-proc"); err != nil {
			t.Fatalf("live pid file missing: %v", err)
		}
		_ = RemovePidFile("live-proc")
	})

	t.Run("ready-callback-failure-kills-child", func(t *testing.T) {
		setupProcessHome(t)
		spec := helperSpec(t, "sleep", "generic-ready-fail")
		spec.Ready = func(ctx context.Context, h *Handle) error {
			return fmt.Errorf("not ready")
		}
		spec.StartTimeout = 1.0
		_, err := Start(spec)
		if err == nil {
			t.Fatal("expected ready failure")
		}
		if !strings.Contains(err.Error(), "not ready") {
			t.Fatalf("error = %v", err)
		}
	})
}
