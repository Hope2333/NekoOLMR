// Package netlayer is the Go port of the net layer orchestration semantics in
// gateway/netctl.py (P2.2 T4): disabled/available status, mihomo start/stop
// lifecycle, restart and the 8-key status snapshot consumed by the gateway.
package netlayer

import (
	"errors"
	"fmt"
	"os"
	"path/filepath"
	"sort"
	"sync"
	"time"

	"neko-olmr/go/internal/constants"
	"neko-olmr/go/internal/ctlclient"
	"neko-olmr/go/internal/genconfig"
	"neko-olmr/go/internal/process"
	"neko-olmr/go/internal/store"
)

// Timeouts mirror gateway/netctl.py:56-60.
const (
	NetReadyTimeout  = 8 * time.Second
	readyPollTimeout = 6 * time.Second
	readyPollEvery   = 200 * time.Millisecond
)

// Package vars are overridden by tests to avoid waiting the full 6s deadline.
var (
	ensureTimeout     = NetReadyTimeout
	readyPollDeadline = readyPollTimeout
	readyPollInterval = readyPollEvery
)

// NetLayer holds the lifecycle state of the mihomo network layer.
type NetLayer struct {
	disabled   bool
	available  bool
	reason     string
	restarts   int
	handle     *process.Handle
	mu         sync.Mutex
	startMu    sync.Mutex
	stateDir   string
	runDir     string
	configPath string
	statePath  string
	mihomoYaml string
	binaryEnv  func() string
}

// NewNetLayer constructs a NetLayer with zero side effects. disabled comes
// from NEKO_NET_DISABLED in {"1","true","yes"} (gateway/netctl.py:52).
func NewNetLayer() *NetLayer {
	nl := &NetLayer{
		binaryEnv: func() string { return os.Getenv(constants.MihomoBinEnv) },
	}
	switch os.Getenv("NEKO_NET_DISABLED") {
	case "1", "true", "yes":
		nl.disabled = true
		nl.reason = "disabled"
	default:
		nl.reason = "not-started"
	}
	nl.SetStateDir(constants.StateDir())
	return nl
}

// SetStateDir overrides where config.yaml, run/state.json and run/mihomo.yaml
// live (used by the CLI --state-dir flag and tests). No directories are created.
func (nl *NetLayer) SetStateDir(stateDir string) {
	if stateDir == "" {
		stateDir = constants.StateDir()
	}
	nl.stateDir = stateDir
	nl.runDir = filepath.Join(stateDir, "run")
	nl.configPath = filepath.Join(stateDir, "config.yaml")
	nl.statePath = filepath.Join(nl.runDir, "state.json")
	nl.mihomoYaml = filepath.Join(nl.runDir, genconfig.ConfigFilename)
}

// Disabled reports whether the network layer is disabled by environment.
func (nl *NetLayer) Disabled() bool {
	return nl.disabled
}

// Available reports whether the mihomo layer is currently available.
func (nl *NetLayer) Available() bool {
	nl.mu.Lock()
	defer nl.mu.Unlock()
	return nl.available
}

// Status mirrors netctl.py:118-130: keys available, disabled, restarts,
// reason, state_dir, pid. pid is only set while the handle is alive.
func (nl *NetLayer) Status() map[string]any {
	nl.mu.Lock()
	defer nl.mu.Unlock()
	return nl.statusLocked()
}

func (nl *NetLayer) statusLocked() map[string]any {
	var pid any
	if nl.handle != nil && nl.handle.Alive() {
		pid = nl.handle.PID
	}
	var reason any
	if !nl.available {
		reason = nl.reason
	}
	return map[string]any{
		"available": nl.available,
		"disabled":  nl.disabled,
		"restarts":  nl.restarts,
		"reason":    reason,
		"state_dir": nl.stateDir,
		"pid":       pid,
	}
}

// EnsureRunning is idempotent: when already available and alive it returns
// status immediately. Failures never panic or throw; they degrade to
// available=false with reason "<Type>: <message>" (netctl.py:176-200).
func (nl *NetLayer) EnsureRunning() map[string]any {
	if nl.disabled {
		return nl.Status()
	}
	nl.startMu.Lock()
	defer nl.startMu.Unlock()

	nl.mu.Lock()
	if nl.available && nl.handle != nil && nl.handle.Alive() {
		status := nl.statusLocked()
		nl.mu.Unlock()
		return status
	}
	nl.mu.Unlock()

	type startResult struct {
		handle *process.Handle
		err    error
	}
	resultCh := make(chan startResult, 1)
	go func() {
		handle, err := nl.startBlocking()
		resultCh <- startResult{handle: handle, err: err}
	}()

	timer := time.NewTimer(ensureTimeout)
	defer timer.Stop()
	select {
	case result := <-resultCh:
		nl.mu.Lock()
		defer nl.mu.Unlock()
		if result.err != nil {
			nl.available = false
			nl.handle = nil
			nl.reason = exceptionText(result.err)
			return nl.statusLocked()
		}
		nl.handle = result.handle
		nl.available = true
		nl.reason = ""
		return nl.statusLocked()
	case <-timer.C:
		reason := fmt.Sprintf("TimeoutError: network layer start exceeded %gs", ensureTimeout.Seconds())
		// A late success must not leak a background mihomo process.
		go func() {
			result := <-resultCh
			if result.handle != nil {
				process.StopMihomo(result.handle)
			}
			nl.mu.Lock()
			if nl.handle == nil {
				nl.available = false
				nl.reason = reason
			}
			nl.mu.Unlock()
		}()
		nl.mu.Lock()
		defer nl.mu.Unlock()
		nl.available = false
		nl.handle = nil
		nl.reason = reason
		return nl.statusLocked()
	}
}

// startBlocking regenerates mihomo.yaml from config.yaml/state.json, starts
// mihomo under process.MihomoRestartLock and waits for GET /version.
func (nl *NetLayer) startBlocking() (*process.Handle, error) {
	nl.mu.Lock()
	old := nl.handle
	if nl.available && old != nil && old.Alive() {
		nl.mu.Unlock()
		return old, nil
	}
	nl.handle = nil
	nl.available = false
	nl.mu.Unlock()

	if _, err := store.EnsureRuntimeDirs(nl.stateDir); err != nil {
		return nil, err
	}
	rawConfig, err := store.LoadConfig(nl.configPath, true)
	if err != nil {
		if old != nil && old.Alive() {
			process.StopMihomo(old)
		}
		return nil, err
	}
	rawState, err := store.LoadState(nl.statePath)
	if err != nil {
		if old != nil && old.Alive() {
			process.StopMihomo(old)
		}
		return nil, err
	}
	config, ok := orderedValue(rawConfig).(*genconfig.OrderedMap)
	if !ok {
		return nil, errors.New("config does not map to an ordered mapping")
	}
	state, ok := orderedValue(rawState).(*genconfig.OrderedMap)
	if !ok {
		return nil, errors.New("state does not map to an ordered mapping")
	}
	configPath, err := genconfig.WriteConfig(config, state, nl.mihomoYaml, nil, "fake-ip")
	if err != nil {
		if old != nil && old.Alive() {
			process.StopMihomo(old)
		}
		return nil, err
	}

	// RestartMihomo owns process.MihomoRestartLock (Go mutexes are not
	// re-entrant), so it performs the stop-old/start-new pair atomically.
	binary := nl.resolveBinary()
	handle, err := process.RestartMihomo(old, configPath, binary)
	if err != nil {
		return nil, err
	}

	secret, _ := rawState["secret"].(string)
	client := ctlclient.NewClient(constants.ECURL, secret)
	deadline := time.Now().Add(readyPollDeadline)
	var lastErr error
	for {
		if !handle.Alive() {
			process.StopMihomo(handle)
			return nil, &process.ErrProcess{
				Message: fmt.Sprintf("mihomo 进程已退出（pid=%d），启动失败", handle.PID),
			}
		}
		if _, err := client.Get("/version"); err == nil {
			return handle, nil
		} else {
			lastErr = err
		}
		if time.Now().After(deadline) {
			process.StopMihomo(handle)
			return nil, &process.ErrProcess{
				Message: fmt.Sprintf("mihomo 启动超时（%gs）：%v", readyPollDeadline.Seconds(), lastErr),
			}
		}
		time.Sleep(readyPollInterval)
	}
}

func (nl *NetLayer) resolveBinary() string {
	if nl.binaryEnv != nil {
		if value := nl.binaryEnv(); value != "" {
			return value
		}
	}
	return constants.MihomoBinDefault
}

// Shutdown stops the mihomo process (netctl.py:202-217). Idempotent.
func (nl *NetLayer) Shutdown() {
	if nl.disabled {
		return
	}
	nl.mu.Lock()
	handle := nl.handle
	nl.handle = nil
	nl.available = false
	nl.reason = "stopped"
	nl.mu.Unlock()
	if handle != nil {
		process.StopMihomo(handle)
	}
}

// Action mirrors netctl.py:501-514: start|stop|restart. Unknown operations and
// disabled start/restart return {"ok":false,"error":...}; stop is always ok.
func (nl *NetLayer) Action(op string) map[string]any {
	switch op {
	case "start", "stop", "restart":
	default:
		return map[string]any{"ok": false, "error": "unknown action: " + op}
	}
	if op == "stop" {
		nl.Shutdown()
		return mergeOK(nl.Status())
	}
	if nl.disabled {
		return map[string]any{"ok": false, "error": "network layer disabled"}
	}
	if op == "restart" {
		nl.Shutdown()
	}
	return mergeOK(nl.EnsureRunning())
}

func mergeOK(status map[string]any) map[string]any {
	out := map[string]any{"ok": true}
	for key, value := range status {
		out[key] = value
	}
	return out
}

// StatusSnapshot returns the 8-key snapshot aligned with
// contracts/schemas/net-status.schema.json and gateway.py net_status. When
// available=false, nodes/egress are zero-value objects and all keys are present.
func (nl *NetLayer) StatusSnapshot() map[string]any {
	nl.mu.Lock()
	available := nl.available
	var pid any
	if nl.handle != nil && nl.handle.Alive() {
		pid = nl.handle.PID
	}
	nl.mu.Unlock()

	nodes := map[string]any{"total": 0, "alive": 0, "selected": ""}
	if available && pid != nil {
		nodes = nl.nodesInfo()
	}
	running := available && pid != nil
	return map[string]any{
		"available":  available,
		"running":    running,
		"pid":        pid,
		"mixed_port": constants.MixedPort,
		"ec_url":     constants.ECURL,
		"nodes":      nodes,
		"egress":     map[string]any{"ip": "", "country": "", "ms": 0},
		"updated_at": time.Now().UTC().Format("2006-01-02T15:04:05.000000Z"),
	}
}

// nodesInfo mirrors netctl.nodes() + netctl.groups() counting for the status
// snapshot. It performs read-only controller queries and falls back to zeros.
func (nl *NetLayer) nodesInfo() map[string]any {
	info := map[string]any{"total": 0, "alive": 0, "selected": ""}
	client := ctlclient.NewClient(constants.ECURL, nl.stateSecret())
	response, err := client.GetProxies()
	if err != nil {
		return info
	}
	proxies, _ := response["proxies"].(map[string]any)
	total, alive := 0, 0
	type groupRow struct {
		name string
		now  string
	}
	var groups []groupRow
	for name, raw := range proxies {
		total++
		proxy, ok := raw.(map[string]any)
		if !ok {
			continue
		}
		if isAlive, _ := proxy["alive"].(bool); isAlive {
			alive++
		}
		switch proxyType, _ := proxy["type"].(string); proxyType {
		case "Selector", "URLTest", "Fallback", "LoadBalance", "Relay":
			now, _ := proxy["now"].(string)
			groups = append(groups, groupRow{name: name, now: now})
		}
	}
	sort.Slice(groups, func(i, j int) bool { return groups[i].name < groups[j].name })
	selected := ""
	if len(groups) > 0 {
		bindings := map[string]bool{}
		if config, err := store.LoadConfig(nl.configPath, false); err == nil {
			if rawBindings, ok := config["bindings"].(map[string]any); ok {
				for name := range rawBindings {
					bindings[name] = true
				}
			}
		}
		chosen := groups[0]
		for _, group := range groups {
			if bindings[group.name] {
				chosen = group
				break
			}
		}
		selected = chosen.now
	}
	info["total"] = total
	info["alive"] = alive
	info["selected"] = selected
	return info
}

func (nl *NetLayer) stateSecret() string {
	if _, err := os.Stat(nl.statePath); err != nil {
		return ""
	}
	state, err := store.LoadState(nl.statePath)
	if err != nil {
		return ""
	}
	secret, _ := state["secret"].(string)
	return secret
}

// orderedValue converts decoded YAML maps into genconfig.OrderedMap values
// (sorted keys at each level, matching genconfig's own map handling).
func orderedValue(value any) any {
	switch node := value.(type) {
	case map[string]any:
		ordered := genconfig.NewOrderedMap()
		keys := make([]string, 0, len(node))
		for key := range node {
			keys = append(keys, key)
		}
		sort.Strings(keys)
		for _, key := range keys {
			ordered.Set(key, orderedValue(node[key]))
		}
		return ordered
	case []any:
		out := make([]any, len(node))
		for index, item := range node {
			out[index] = orderedValue(item)
		}
		return out
	default:
		return value
	}
}

// exceptionText formats errors as "<Type>: <message>" (Python exception name
// style from netctl.py:195).
func exceptionText(err error) string {
	var processErr *process.ErrProcess
	if errors.As(err, &processErr) {
		return "ProcessError: " + processErr.Error()
	}
	var configErr *store.ConfigError
	if errors.As(err, &configErr) {
		return "ConfigError: " + configErr.Error()
	}
	var stateErr *store.StateError
	if errors.As(err, &stateErr) {
		return "StateError: " + stateErr.Error()
	}
	var storeErr *store.StoreError
	if errors.As(err, &storeErr) {
		return "StoreError: " + storeErr.Error()
	}
	var genErr *genconfig.GenConfigError
	if errors.As(err, &genErr) {
		return "GenConfigError: " + genErr.Error()
	}
	return "Exception: " + err.Error()
}
