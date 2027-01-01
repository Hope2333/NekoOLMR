// Package supervisor is the Go port of net/supervisor.py: crash counting,
// exponential backoff and the self-heal loop (restart on crash, force refresh
// after repeated probe failures) gated by the gateway-owned sentinel.
package supervisor

import (
	"fmt"
	"math"
	"os"
	"path/filepath"
	"sync"
	"time"

	"neko-olmr/go/internal/constants"
	omllog "neko-olmr/go/internal/log"
	"neko-olmr/go/internal/process"
	"neko-olmr/go/internal/store"
)

const (
	// DefaultMaxRestarts is how many crashes within the window are tolerated.
	DefaultMaxRestarts = 5
	// DefaultRestartWindow is the crash counting window in seconds.
	DefaultRestartWindow = 600.0
	// DefaultLivenessInterval is the watch poll interval in seconds.
	DefaultLivenessInterval = 30.0
	// DefaultMaxProbeFailures is how many empty probes trigger a force refresh.
	DefaultMaxProbeFailures = 3
	// MetricsMax caps the in-memory action ledger.
	MetricsMax = 500
)

// BackoffSchedule is the exponential-ish restart delay ladder (seconds).
var BackoffSchedule = []float64{3.0, 6.0, 12.0, 30.0}

// GatewayOwnedSentinel is the marker file meaning the gateway owns mihomo.
func GatewayOwnedSentinel() string {
	return filepath.Join(constants.StateDir(), ".gateway-owned")
}

// GatewayOwned reports whether the gateway-owned sentinel exists.
func GatewayOwned(sentinel string) bool {
	if sentinel == "" {
		sentinel = GatewayOwnedSentinel()
	}
	_, err := os.Stat(sentinel)
	return err == nil
}

var (
	countersMu sync.Mutex
	counters   = map[string]int{"net_restarts": 0, "net_force_refresh": 0}
	metrics    = []map[string]any{}
	actionLog  = omllog.MustGetLogger("netd")
)

// Counters returns a snapshot copy of the action counters.
func Counters() map[string]int {
	countersMu.Lock()
	defer countersMu.Unlock()
	out := make(map[string]int, len(counters))
	for key, value := range counters {
		out[key] = value
	}
	return out
}

// Metrics returns a copy of the recorded action ledger.
func Metrics() []map[string]any {
	countersMu.Lock()
	defer countersMu.Unlock()
	out := make([]map[string]any, len(metrics))
	copy(out, metrics)
	return out
}

// ResetCounters zeroes the counters and clears the action ledger.
func ResetCounters() {
	countersMu.Lock()
	defer countersMu.Unlock()
	for key := range counters {
		counters[key] = 0
	}
	metrics = []map[string]any{}
}

// RecordAction records a self-heal event: bumps the matching counter, appends
// to the bounded ledger and logs it.
func RecordAction(event string, fields map[string]any) map[string]any {
	counterKey := ""
	switch event {
	case "restart":
		counterKey = "net_restarts"
	case "force_refresh":
		counterKey = "net_force_refresh"
	}
	entry := map[string]any{
		"ts":    math.Round(float64(time.Now().UnixNano())/1e9*1000) / 1000,
		"event": event,
	}
	for key, value := range fields {
		entry[key] = value
	}
	countersMu.Lock()
	if counterKey != "" {
		counters[counterKey]++
	}
	metrics = append(metrics, entry)
	if len(metrics) > MetricsMax {
		metrics = metrics[len(metrics)-MetricsMax:]
	}
	countersMu.Unlock()
	actionLog.Warn(fmt.Sprintf("selfheal %s %v", event, fields))
	return entry
}

// Handle is the liveness surface used by Watch/SelfhealLoop (satisfied by
// *process.Handle and by test fakes).
type Handle interface {
	Alive() bool
}

// Options configures a Supervisor. Zero values fall back to the config health
// section, then package defaults.
type Options struct {
	LivenessInterval float64
	MaxRestarts      int
	RestartWindow    float64
	MaxProbeFailures int
	Sentinel         string
	Now              func() float64
}

// Supervisor tracks crashes and drives the self-heal loop.
type Supervisor struct {
	LivenessInterval float64
	MaxRestarts      int
	RestartWindow    float64
	MaxProbeFailures int
	Sentinel         string

	RestartCount int
	GaveUp       bool

	crashes []float64
	now     func() float64
}

// NewSupervisor builds a Supervisor from config["health"] plus explicit opts.
func NewSupervisor(config map[string]any, opts Options) *Supervisor {
	sup := &Supervisor{
		LivenessInterval: DefaultLivenessInterval,
		MaxRestarts:      DefaultMaxRestarts,
		RestartWindow:    DefaultRestartWindow,
		MaxProbeFailures: DefaultMaxProbeFailures,
		Sentinel:         GatewayOwnedSentinel(),
		now:              func() float64 { return float64(time.Now().UnixNano()) / 1e9 },
	}
	if health, ok := config["health"].(map[string]any); ok {
		if value, ok := health["liveness_interval"].(float64); ok && value > 0 {
			sup.LivenessInterval = value
		}
		if value, ok := health["restart_window"].(float64); ok && value > 0 {
			sup.RestartWindow = value
		}
		if value, ok := health["max_restarts"].(int); ok && value > 0 {
			sup.MaxRestarts = value
		}
		if value, ok := health["max_probe_failures"].(int); ok && value > 0 {
			sup.MaxProbeFailures = value
		}
	}
	if opts.LivenessInterval > 0 {
		sup.LivenessInterval = opts.LivenessInterval
	}
	if opts.MaxRestarts > 0 {
		sup.MaxRestarts = opts.MaxRestarts
	}
	if opts.RestartWindow > 0 {
		sup.RestartWindow = opts.RestartWindow
	}
	if opts.MaxProbeFailures > 0 {
		sup.MaxProbeFailures = opts.MaxProbeFailures
	}
	if opts.Sentinel != "" {
		sup.Sentinel = opts.Sentinel
	}
	if opts.Now != nil {
		sup.now = opts.Now
	}
	return sup
}

func (s *Supervisor) prune(now float64) {
	threshold := now - s.RestartWindow
	kept := s.crashes[:0]
	for _, ts := range s.crashes {
		if ts >= threshold {
			kept = append(kept, ts)
		}
	}
	s.crashes = kept
}

// RecordCrash counts a crash; returns false (and sets GaveUp) when the crash
// budget within the window is exhausted.
func (s *Supervisor) RecordCrash(now *float64) bool {
	timestamp := s.now()
	if now != nil {
		timestamp = *now
	}
	s.prune(timestamp)
	if len(s.crashes) >= s.MaxRestarts {
		s.GaveUp = true
		actionLog.Error(fmt.Sprintf("mihomo crashed %d times within %.0fs window; giving up auto-restart", len(s.crashes), s.RestartWindow))
		return false
	}
	s.crashes = append(s.crashes, timestamp)
	s.RestartCount++
	return true
}

// Backoff returns the delay for the given attempt (0 → 0, 1 → 3, 2 → 6, ...).
func (s *Supervisor) Backoff(attempt int) float64 {
	if attempt <= 0 {
		return 0
	}
	if len(BackoffSchedule) == 0 {
		return 0
	}
	index := attempt - 1
	if index >= len(BackoffSchedule) {
		index = len(BackoffSchedule) - 1
	}
	return BackoffSchedule[index]
}

func (s *Supervisor) sleepOrStop(seconds float64, stop <-chan struct{}) bool {
	if seconds <= 0 {
		select {
		case <-stop:
			return false
		default:
			return true
		}
	}
	timer := time.NewTimer(time.Duration(seconds * float64(time.Second)))
	defer timer.Stop()
	select {
	case <-stop:
		return false
	case <-timer.C:
		return true
	}
}

// Watch polls handle liveness until it dies; returns "crashed" when a restart
// is allowed, "gave_up" when the crash budget is exhausted.
func (s *Supervisor) Watch(handle Handle) string {
	for {
		if handle == nil || !handle.Alive() {
			if s.RecordCrash(nil) {
				return "crashed"
			}
			return "gave_up"
		}
		time.Sleep(time.Duration(s.LivenessInterval * float64(time.Second)))
	}
}

// SelfhealOptions injects the restart/probe/refresh callbacks and stop signal.
type SelfhealOptions struct {
	Restart func() (Handle, error)
	Probe   func() []string
	Refresh func() error
	Stop    <-chan struct{}
}

// SelfhealLoop runs the self-heal loop until stopped or the crash budget is
// exhausted. Returns "stopped" or "gave_up".
func (s *Supervisor) SelfhealLoop(handle Handle, opts SelfhealOptions) string {
	stop := opts.Stop
	if stop == nil {
		stop = make(chan struct{})
	}
	current := handle
	probeFailures := 0
	attempt := 0
	for {
		select {
		case <-stop:
			return "stopped"
		default:
		}
		if !GatewayOwned(s.Sentinel) {
			if !s.sleepOrStop(s.LivenessInterval, stop) {
				return "stopped"
			}
			continue
		}
		if current == nil || !current.Alive() {
			if !s.RecordCrash(nil) {
				RecordAction("gave_up", map[string]any{"restarts": s.RestartCount})
				return "gave_up"
			}
			delay := s.Backoff(attempt)
			if delay > 0 {
				if !s.sleepOrStop(delay, stop) {
					return "stopped"
				}
			}
			attempt++
			restart := opts.Restart
			if restart == nil {
				restart = func() (Handle, error) {
					next, err := process.StartMihomo("", "")
					if err != nil {
						return nil, err
					}
					return next, nil
				}
			}
			next, err := restart()
			if err != nil {
				RecordAction("restart_failed", map[string]any{"attempt": attempt, "error": fmt.Sprintf("%T: %v", err, err)})
			} else {
				current = next
				RecordAction("restart", map[string]any{"attempt": attempt, "backoff": delay})
			}
			if !s.sleepOrStop(s.LivenessInterval, stop) {
				return "stopped"
			}
			continue
		}
		aliveNodes := []string{}
		if opts.Probe != nil {
			aliveNodes = opts.Probe()
		}
		if len(aliveNodes) > 0 {
			attempt = 0
			probeFailures = 0
		} else {
			probeFailures++
			if probeFailures >= s.MaxProbeFailures {
				probeFailures = 0
				if opts.Refresh != nil {
					if err := opts.Refresh(); err != nil {
						RecordAction("force_refresh_failed", map[string]any{"error": fmt.Sprintf("%T: %v", err, err)})
					} else {
						RecordAction("force_refresh", map[string]any{"failures": s.MaxProbeFailures})
					}
				}
			}
		}
		if !s.sleepOrStop(s.LivenessInterval, stop) {
			return "stopped"
		}
	}
}

// 确保 store 包在默认重启路径不可用时仍有引用（运行时目录由 process 管理）。
var _ = store.DataDir
