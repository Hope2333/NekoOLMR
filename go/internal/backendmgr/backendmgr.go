// Package backendmgr is the Go port of the gateway local-backend orchestration
// (gateway/gateway.py ensure / reaper / stop): one local llama-server at a
// time, temporary port allocation, readiness polling, idle reaping.
package backendmgr

import (
	"fmt"
	"log/slog"
	"net"
	"net/http"
	"os"
	"sort"
	"strconv"
	"sync"
	"time"

	omllog "neko-olmr/go/internal/log"
	"neko-olmr/go/internal/process"
	"neko-olmr/go/internal/service"
)

const (
	// DefaultIdle is the idle timeout before a local backend is reaped.
	DefaultIdle = 300 * time.Second
	// DefaultPortPoolStart and DefaultPortPoolEnd bound the temporary backend port range.
	DefaultPortPoolStart = 8310
	DefaultPortPoolEnd   = 8399
	// healthPollInterval / healthMaxPolls mirror the 360×0.5s readiness loop.
	healthPollInterval = 500 * time.Millisecond
	healthMaxPolls     = 360
	// llamaStopGrace mirrors the 10s terminate→kill window.
	llamaStopGrace = 10.0
)

// Backend is one managed local backend instance.
type Backend struct {
	Name     string
	cfg      map[string]any
	Handle   *process.Handle
	Port     int
	LastUsed time.Time
	Active   int
	Vision   bool

	mu sync.Mutex
}

// BackendState is the read-only snapshot returned by List().
type BackendState struct {
	Name     string    `json:"name"`
	PID      int       `json:"pid"`
	Port     int       `json:"port"`
	Alive    bool      `json:"alive"`
	LastUsed time.Time `json:"last_used"`
	Active   int       `json:"active"`
}

// Manager orchestrates the local backends.
type Manager struct {
	mu         sync.Mutex
	launchLock chan struct{}
	backends   map[string]*Backend
	modelsCfg  map[string]map[string]any
	idle       time.Duration
	now        func() time.Time

	host       string
	portStart  int
	portEnd    int
	pollEvery  time.Duration
	maxPolls   int
	httpClient *http.Client

	// buildSpec is a test seam; production uses defaultBuildSpec.
	buildSpec func(name string, cfg map[string]any, port int) (service.Spec, error)

	mgrLog *slog.Logger
}

// NewManager builds a Manager from optional config (idle_seconds, port_pool,
// models). idle falls back to GATEWAY_IDLE, then 300s (gateway.py:320).
func NewManager(cfg map[string]any) *Manager {
	m := &Manager{
		launchLock: make(chan struct{}, 1),
		backends:   map[string]*Backend{},
		modelsCfg:  map[string]map[string]any{},
		idle:       DefaultIdle,
		now:        time.Now,
		host:       "127.0.0.1",
		portStart:  DefaultPortPoolStart,
		portEnd:    DefaultPortPoolEnd,
		pollEvery:  healthPollInterval,
		maxPolls:   healthMaxPolls,
		httpClient: &http.Client{Timeout: 2 * time.Second},
		mgrLog:     omllog.MustGetLogger("backendmgr"),
	}
	m.buildSpec = m.defaultBuildSpec
	if host := os.Getenv("GATEWAY_HOST"); host != "" {
		m.host = host
	}
	if raw := os.Getenv("GATEWAY_IDLE"); raw != "" {
		if seconds, err := strconv.ParseFloat(raw, 64); err == nil && seconds > 0 {
			m.idle = time.Duration(seconds * float64(time.Second))
		}
	}
	if cfg != nil {
		if raw, ok := cfg["idle_seconds"]; ok {
			if seconds := anyFloat(raw); seconds > 0 && os.Getenv("GATEWAY_IDLE") == "" {
				m.idle = time.Duration(seconds * float64(time.Second))
			}
		}
		if pool, ok := cfg["port_pool"].([]any); ok && len(pool) == 2 {
			start, end := anyInt(pool[0], 0), anyInt(pool[1], 0)
			if start > 0 && end >= start {
				m.portStart, m.portEnd = start, end
			}
		}
		if models, ok := cfg["models"].(map[string]any); ok {
			for name, raw := range models {
				if entry, ok := raw.(map[string]any); ok {
					m.modelsCfg[name] = entry
				}
			}
		}
	}
	return m
}

func anyFloat(value any) float64 {
	switch v := value.(type) {
	case float64:
		return v
	case int:
		return float64(v)
	case int64:
		return float64(v)
	}
	return 0
}

func anyInt(value any, fallback int) int {
	switch v := value.(type) {
	case int:
		return v
	case int64:
		return int(v)
	case float64:
		return int(v)
	}
	return fallback
}

func (m *Manager) defaultBuildSpec(name string, cfg map[string]any, port int) (service.Spec, error) {
	cfgCopy := make(map[string]any, len(cfg)+2)
	for key, value := range cfg {
		cfgCopy[key] = value
	}
	cfgCopy["name"] = name
	cfgCopy["port"] = port
	spec, _ := service.LlamaSpec(cfgCopy)
	binary, err := service.ResolveBinary(spec)
	if err != nil {
		return spec, err
	}
	spec.Binary = binary
	return spec, nil
}

func (m *Manager) lookup(name string) (*Backend, error) {
	m.mu.Lock()
	defer m.mu.Unlock()
	if backend, ok := m.backends[name]; ok {
		return backend, nil
	}
	modelCfg, ok := m.modelsCfg[name]
	if !ok {
		return nil, fmt.Errorf("unknown backend %s", name)
	}
	backend := &Backend{Name: name, cfg: modelCfg}
	m.backends[name] = backend
	return backend, nil
}

func (m *Manager) acquireLaunch() { m.launchLock <- struct{}{} }
func (m *Manager) releaseLaunch() { <-m.launchLock }

// pickPort mirrors _pick_port(): skip ports owned by other backends, bind-test
// candidates in [portStart, portEnd].
func (m *Manager) pickPort() (int, error) {
	m.mu.Lock()
	taken := map[int]bool{}
	for _, backend := range m.backends {
		if backend.Port > 0 {
			taken[backend.Port] = true
		}
	}
	m.mu.Unlock()
	for candidate := m.portStart; candidate <= m.portEnd; candidate++ {
		if taken[candidate] {
			continue
		}
		listener, err := net.Listen("tcp", net.JoinHostPort(m.host, strconv.Itoa(candidate)))
		if err != nil {
			continue
		}
		_ = listener.Close()
		return candidate, nil
	}
	return 0, fmt.Errorf("no free backend port")
}

func hasMMProj(cfg map[string]any) bool {
	if cfg == nil {
		return false
	}
	if value, ok := cfg["mmproj"]; ok && value != nil {
		if text, ok := value.(string); !ok || text != "" {
			return true
		}
	}
	return false
}

func (m *Manager) stopBackend(backend *Backend) {
	if backend == nil {
		return
	}
	if backend.Handle != nil {
		if backend.Handle.Alive() {
			backend.Handle.Stop()
		}
		backend.Handle = nil
	}
	backend.Port = 0
}

// Ensure starts (or returns the already running) local backend. It serializes
// all local launches with a global lock, terminates other local backends,
// allocates a temporary port and polls GET /health for 200 (360×0.5s).
func (m *Manager) Ensure(name string, vision bool) (*Backend, error) {
	backend, err := m.lookup(name)
	if err != nil {
		return nil, err
	}
	m.acquireLaunch()
	defer m.releaseLaunch()
	backend.mu.Lock()
	defer backend.mu.Unlock()

	backend.LastUsed = m.now()
	useVision := vision && hasMMProj(backend.cfg)
	if backend.Handle != nil && backend.Handle.Alive() {
		if useVision && !backend.Vision {
			m.mgrLog.Info(fmt.Sprintf("[ensure] %s: 视觉请求 → 重启并加载 mmproj", name), "event", "vision_restart")
			m.stopBackend(backend)
		} else {
			return backend, nil
		}
	}

	port, err := m.pickPort()
	if err != nil {
		return nil, err
	}
	spec, err := m.buildSpec(name, backend.cfg, port)
	if err != nil {
		return nil, err
	}
	backend.Vision = useVision
	// terminate other live local backends (single local model at a time)
	m.mu.Lock()
	others := make([]*Backend, 0, len(m.backends))
	for _, other := range m.backends {
		if other != backend {
			others = append(others, other)
		}
	}
	m.mu.Unlock()
	for _, other := range others {
		other.mu.Lock()
		if other.Handle != nil && other.Handle.Alive() {
			m.stopBackend(other)
		}
		other.mu.Unlock()
	}

	procSpec := process.Spec{
		Name:      name,
		Binary:    spec.Binary,
		Args:      spec.Args,
		Dir:       spec.Dir,
		Env:       service.EnvSlice(spec.Env),
		StopGrace: llamaStopGrace,
	}
	handle, err := process.Start(procSpec)
	if err != nil {
		return nil, err
	}
	backend.Handle = handle
	backend.Port = port
	backend.LastUsed = m.now()
	m.mgrLog.Info(fmt.Sprintf("[ensure] %s: started pid=%d port=%d vision=%v", name, handle.PID, port, useVision), "event", "start")

	if err := m.waitHealth(backend); err != nil {
		if backend.Handle != nil {
			backend.Handle.Stop()
			backend.Handle = nil
		}
		backend.Port = 0
		return nil, fmt.Errorf("%s: %w", name, err)
	}
	return backend, nil
}

func (m *Manager) waitHealth(backend *Backend) error {
	url := fmt.Sprintf("http://127.0.0.1:%d/health", backend.Port)
	for i := 0; i < m.maxPolls; i++ {
		time.Sleep(m.pollEvery)
		if backend.Handle == nil || !backend.Handle.Alive() {
			return fmt.Errorf("llama-server exited during startup")
		}
		resp, err := m.httpClient.Get(url)
		if err == nil {
			_ = resp.Body.Close()
			if resp.StatusCode == http.StatusOK {
				return nil
			}
		}
	}
	return fmt.Errorf("startup timeout")
}

// Stop stops one backend: SIGTERM → wait (grace) → SIGKILL, clearing the handle.
func (m *Manager) Stop(name string) error {
	backend, err := m.lookup(name)
	if err != nil {
		return err
	}
	backend.mu.Lock()
	defer backend.mu.Unlock()
	m.stopBackend(backend)
	m.mgrLog.Info(fmt.Sprintf("[stop] %s: stopped", name), "event", "stop")
	return nil
}

// Reap stops every idle backend (active==0 && now-lastUsed > idle) and returns
// the stopped backend names. A single backend failure does not abort the loop.
func (m *Manager) Reap(now time.Time) []string {
	m.mu.Lock()
	snapshot := make([]*Backend, 0, len(m.backends))
	for _, backend := range m.backends {
		snapshot = append(snapshot, backend)
	}
	m.mu.Unlock()
	reaped := []string{}
	for _, backend := range snapshot {
		func() {
			backend.mu.Lock()
			defer backend.mu.Unlock()
			if backend.Handle == nil || !backend.Handle.Alive() {
				return
			}
			if backend.Active != 0 || now.Sub(backend.LastUsed) <= m.idle {
				return
			}
			m.stopBackend(backend)
			reaped = append(reaped, backend.Name)
			m.mgrLog.Info(fmt.Sprintf("[reaper] backend %s reaped (idle)", backend.Name), "event", "reap")
		}()
	}
	return reaped
}

// List returns a deterministic snapshot of all known backends.
func (m *Manager) List() []BackendState {
	m.mu.Lock()
	snapshot := make([]*Backend, 0, len(m.backends))
	for _, backend := range m.backends {
		snapshot = append(snapshot, backend)
	}
	m.mu.Unlock()
	out := make([]BackendState, 0, len(snapshot))
	for _, backend := range snapshot {
		backend.mu.Lock()
		state := BackendState{
			Name:     backend.Name,
			Port:     backend.Port,
			LastUsed: backend.LastUsed,
			Active:   backend.Active,
		}
		if backend.Handle != nil && backend.Handle.Alive() {
			state.PID = backend.Handle.PID
			state.Alive = true
		}
		backend.mu.Unlock()
		out = append(out, state)
	}
	sort.Slice(out, func(i, j int) bool { return out[i].Name < out[j].Name })
	return out
}

// UpdateLastUsed bumps a backend's last-used timestamp (test/helper surface).
func (m *Manager) UpdateLastUsed(name string, when time.Time) {
	backend, err := m.lookup(name)
	if err != nil {
		return
	}
	backend.mu.Lock()
	backend.LastUsed = when
	backend.mu.Unlock()
}
