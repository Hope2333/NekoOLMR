// Package ctrlapi implements the Go control-plane HTTP API for the
// olmr-gateway binary (P2.3). It mirrors the /api/ui/* routes of gateway.py.
package ctrlapi

import (
	"bytes"
	"context"
	"crypto/sha1"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"math"
	"net"
	"net/http"
	"net/url"
	"sort"
	"strconv"
	"strings"
	"sync"
	"sync/atomic"
	"time"

	"neko-olmr/go/internal/backendmgr"
	"neko-olmr/go/internal/registry"
	"neko-olmr/go/internal/settings"
)

// Version is the reported implementation version for /health.
const Version = "0.1.0"

// LockMsg is the single-writer read-only error text (registry.ErrLocked).
const LockMsg = "registry 写者不是本进程（D9 单写者）"

// Config holds runtime configuration for the control plane server.
type Config struct {
	Bind    string
	Port    int
	WebUI   string
	Version string
}

// Server is the control-plane HTTP server state.
type Server struct {
	Reg       *registry.Registry
	Cfg       Config
	Hooks     settings.Hooks
	DataPlane *url.URL
	Backends  *backendmgr.Manager
	// MaxBodyBytes caps request bodies (NEKO_MAX_BODY_BYTES, default 32 MiB).
	MaxBodyBytes int64
	// LanAccess mirrors settings.lan_access and controls host checks.
	LanAccess atomic.Bool
	// IdleSeconds mirrors settings.idle_seconds for the backend manager.
	IdleSeconds atomic.Int64 // stored as milli-seconds to keep atomic simple
	// Client is used by the data-plane bridge (30s timeout, no redirects).
	Client *http.Client
	// Router mux built by Handler; kept for tests.
	mux *http.ServeMux

	// HomeDir overrides os.UserHomeDir for key-path checks (tests only).
	HomeDir string
	// PublicURLAllowed overrides the SSRF public-URL gate for offline tests.
	PublicURLAllowed func(string) bool
	// ProbeClient overrides the HTTP client factory used for upstream probes.
	ProbeClient func(proxy string, timeout time.Duration) (*http.Client, error)

	// In-memory runtime state (mirrors Python TEAM_HEALTH / ONLINE_PROBE).
	stateMu    sync.Mutex
	teamHealth map[string]float64
	probeCache map[string]any
}

const defaultMaxBodyBytes int64 = 32 * 1024 * 1024

// New returns a Server with defaults filled in.
func New(reg *registry.Registry, cfg Config) *Server {
	if cfg.Bind == "" {
		cfg.Bind = "127.0.0.1"
	}
	if cfg.Version == "" {
		cfg.Version = Version
	}
	s := &Server{
		Reg:          reg,
		Cfg:          cfg,
		MaxBodyBytes: defaultMaxBodyBytes,
		teamHealth:   map[string]float64{},
		probeCache:   map[string]any{},
	}
	if reg != nil {
		vals := settings.Values(reg)
		if b, ok := vals["lan_access"].(bool); ok {
			s.LanAccess.Store(b)
		}
		if f, ok := registry.AsFloat(vals["idle_seconds"]); ok {
			s.SetIdleSeconds(f)
		}
		if s.Backends == nil {
			s.Backends = backendmgr.NewManager(managerConfig(reg, s.IdleSecondsValue()))
		}
	}
	// Default hooks (may be overridden by caller, e.g. main.go in T5).
	s.Hooks = settings.Hooks{
		LanAccess:   func(b bool) { s.LanAccess.Store(b) },
		IdleSeconds: s.SetIdleSeconds,
	}
	s.Client = &http.Client{
		Timeout: 30 * time.Second,
		CheckRedirect: func(req *http.Request, via []*http.Request) error {
			return http.ErrUseLastResponse
		},
		Transport: &http.Transport{
			Proxy:              http.ProxyFromEnvironment,
			DisableCompression: true,
		},
	}
	return s
}

// SetIdleSeconds stores the idle threshold (hook target).
func (s *Server) SetIdleSeconds(v float64) {
	if math.IsNaN(v) || math.IsInf(v, 0) {
		return
	}
	s.IdleSeconds.Store(int64(math.Round(v * 1000)))
}

// IdleSecondsValue returns the current idle threshold in seconds.
func (s *Server) IdleSecondsValue() float64 {
	return float64(s.IdleSeconds.Load()) / 1000.0
}

// managerConfig builds the backendmgr configuration map from the registry data.
func managerConfig(reg *registry.Registry, idleSeconds float64) map[string]any {
	out := map[string]any{}
	if reg == nil || reg.Data == nil {
		return out
	}
	if idleSeconds > 0 {
		out["idle_seconds"] = idleSeconds
	} else if v, ok := registry.AsFloat(reg.Data.GetOrNil("idle_seconds")); ok {
		out["idle_seconds"] = v
	}
	if v := reg.Data.GetOrNil("port_pool"); v != nil {
		out["port_pool"] = v
	}
	models := map[string]any{}
	if m := reg.Models(); m != nil {
		for _, name := range m.Keys() {
			cfg, ok := m.GetObj(name)
			if !ok || cfg == nil {
				continue
			}
			models[name] = cfgToPlain(cfg)
		}
	}
	out["models"] = models
	return out
}

func cfgToPlain(o *registry.OrderedObject) map[string]any {
	m := map[string]any{}
	if o == nil {
		return m
	}
	for _, k := range o.Keys() {
		m[k] = cfgValueToPlain(o.GetOrNil(k))
	}
	return m
}

func cfgValueToPlain(v any) any {
	switch t := v.(type) {
	case *registry.OrderedObject:
		return cfgToPlain(t)
	case []any:
		out := make([]any, len(t))
		for i := range t {
			out[i] = cfgValueToPlain(t[i])
		}
		return out
	default:
		return v
	}
}

// Handler returns the fully wrapped HTTP handler (middleware + routes).
func (s *Server) Handler() http.Handler {
	mux := http.NewServeMux()
	s.registerRoutes(mux)
	s.mux = mux
	var h http.Handler = mux
	h = s.withBodyCap(h)
	h = s.withCSRF(h)
	h = s.withHostCheck(h)
	h = s.withGzip(h)
	h = s.withNoCache(h)
	return h
}

// Run listens on Bind:Port until ctx is cancelled then shuts down gracefully.
func (s *Server) Run(ctx context.Context) error {
	addr := net.JoinHostPort(s.Cfg.Bind, strconv.Itoa(s.Cfg.Port))
	ln, err := net.Listen("tcp", addr)
	if err != nil {
		return err
	}
	srv := &http.Server{Handler: s.Handler()}
	errCh := make(chan error, 1)
	go func() {
		if err := srv.Serve(ln); err != nil && !errors.Is(err, http.ErrServerClosed) {
			errCh <- err
			return
		}
		errCh <- nil
	}()
	select {
	case <-ctx.Done():
		shutCtx, cancel := context.WithTimeout(context.Background(), 5*time.Second)
		defer cancel()
		_ = srv.Shutdown(shutCtx)
		return <-errCh
	case err := <-errCh:
		return err
	}
}

// ---- JSON helpers ----

// writeCompact renders v as compact JSON with no HTML escaping and Python-like
// number formatting, preserving OrderedObject key order.
func writeCompact(b *bytes.Buffer, v any) error {
	switch t := v.(type) {
	case nil:
		b.WriteString("null")
	case bool:
		if t {
			b.WriteString("true")
		} else {
			b.WriteString("false")
		}
	case string:
		enc := json.NewEncoder(b)
		enc.SetEscapeHTML(false)
		if err := enc.Encode(t); err != nil {
			return err
		}
		// encoder appends '\n'
		bs := b.Bytes()
		if len(bs) > 0 && bs[len(bs)-1] == '\n' {
			b.Truncate(len(bs) - 1)
		}
	case json.Number:
		b.WriteString(string(t))
	case int:
		b.WriteString(strconv.Itoa(t))
	case int64:
		b.WriteString(strconv.FormatInt(t, 10))
	case int32:
		b.WriteString(strconv.FormatInt(int64(t), 10))
	case float64:
		if math.IsNaN(t) || math.IsInf(t, 0) {
			return fmt.Errorf("unsupported float value: %v", t)
		}
		s := strconv.FormatFloat(t, 'g', -1, 64)
		if !strings.ContainsAny(s, ".eE") {
			s += ".0"
		}
		b.WriteString(s)
	case float32:
		s := strconv.FormatFloat(float64(t), 'g', -1, 32)
		if !strings.ContainsAny(s, ".eE") {
			s += ".0"
		}
		b.WriteString(s)
	case *registry.OrderedObject:
		b.WriteByte('{')
		if t != nil && t.Len() > 0 {
			for i, k := range t.Keys() {
				if i > 0 {
					b.WriteByte(',')
				}
				if err := writeCompact(b, k); err != nil {
					return err
				}
				b.WriteByte(':')
				if err := writeCompact(b, t.GetOrNil(k)); err != nil {
					return err
				}
			}
		}
		b.WriteByte('}')
	case map[string]any:
		b.WriteByte('{')
		keys := make([]string, 0, len(t))
		for k := range t {
			keys = append(keys, k)
		}
		sort.Strings(keys)
		for i, k := range keys {
			if i > 0 {
				b.WriteByte(',')
			}
			if err := writeCompact(b, k); err != nil {
				return err
			}
			b.WriteByte(':')
			if err := writeCompact(b, t[k]); err != nil {
				return err
			}
		}
		b.WriteByte('}')
	case map[string]string:
		b.WriteByte('{')
		keys := make([]string, 0, len(t))
		for k := range t {
			keys = append(keys, k)
		}
		sort.Strings(keys)
		for i, k := range keys {
			if i > 0 {
				b.WriteByte(',')
			}
			_ = writeCompact(b, k)
			b.WriteByte(':')
			_ = writeCompact(b, t[k])
		}
		b.WriteByte('}')
	case []any:
		b.WriteByte('[')
		for i, item := range t {
			if i > 0 {
				b.WriteByte(',')
			}
			if err := writeCompact(b, item); err != nil {
				return err
			}
		}
		b.WriteByte(']')
	case []string:
		b.WriteByte('[')
		for i, item := range t {
			if i > 0 {
				b.WriteByte(',')
			}
			if err := writeCompact(b, item); err != nil {
				return err
			}
		}
		b.WriteByte(']')
	default:
		return fmt.Errorf("unsupported JSON value %T", v)
	}
	return nil
}

// compactJSON returns compact JSON bytes (no trailing newline).
func compactJSON(v any) ([]byte, error) {
	var b bytes.Buffer
	if err := writeCompact(&b, v); err != nil {
		return nil, err
	}
	return b.Bytes(), nil
}

// writeJSON writes a compact JSON response.
func writeJSON(w http.ResponseWriter, status int, v any) {
	bs, err := compactJSON(v)
	if err != nil {
		http.Error(w, `{"error":"internal json encode error"}`, http.StatusInternalServerError)
		return
	}
	w.Header().Set("Content-Type", "application/json")
	w.WriteHeader(status)
	_, _ = w.Write(bs)
}

// writeRawJSON writes pre-encoded JSON bytes.
func writeRawJSON(w http.ResponseWriter, status int, bs []byte) {
	w.Header().Set("Content-Type", "application/json")
	w.WriteHeader(status)
	_, _ = w.Write(bs)
}

// writeErr writes {"error": msg}.
func writeErr(w http.ResponseWriter, status int, msg string) {
	writeJSON(w, status, orderedKV("error", msg))
}

func orderedKV(kv ...any) *registry.OrderedObject {
	o := registry.NewOrderedObject()
	for i := 0; i+1 < len(kv); i += 2 {
		o.Set(fmt.Sprint(kv[i]), kv[i+1])
	}
	return o
}

// etagJSON computes W/"<sha1hex>" over encoded JSON bytes.
func etagJSON(body []byte) string {
	sum := sha1.Sum(body)
	return `W/"` + hex.EncodeToString(sum[:]) + `"`
}

// writeJSONETag writes body with ETag; If-None-Match match yields 304 empty body.
func writeJSONETag(w http.ResponseWriter, r *http.Request, body []byte) {
	etag := etagJSON(body)
	w.Header().Set("ETag", etag)
	if inm := strings.TrimSpace(r.Header.Get("If-None-Match")); inm != "" && inm == etag {
		w.WriteHeader(http.StatusNotModified)
		return
	}
	writeRawJSON(w, http.StatusOK, body)
}

// errValue is a lightweight error carrying a status (used in helpers/tests).
type errValue struct {
	status int
	msg    string
}

func (e *errValue) Error() string { return e.msg }

// readUIError distinguishes JSON decode failures to produce the bad-JSON body.
type badJSONError struct {
	msg string
}

func (e *badJSONError) Error() string { return e.msg }

// registryErrorStatus maps registry sentinel errors to HTTP statuses.
func registryErrorStatus(err error) int {
	var c *registry.ConflictError
	if errors.As(err, &c) {
		return http.StatusConflict
	}
	var m *registry.MissingError
	if errors.As(err, &m) {
		return http.StatusNotFound
	}
	var v *registry.ValueError
	if errors.As(err, &v) {
		return http.StatusBadRequest
	}
	var f *registry.FrozenError
	if errors.As(err, &f) {
		return http.StatusBadRequest
	}
	return http.StatusInternalServerError
}

// writeSaveError writes a save failure (ValueError -> 400, else 500 写盘失败).
func writeSaveError(w http.ResponseWriter, err error) {
	var v *registry.ValueError
	if errors.As(err, &v) {
		writeErr(w, http.StatusBadRequest, v.Msg)
		return
	}
	writeErr(w, http.StatusInternalServerError, "写盘失败: "+err.Error())
}

// writeReadOnly writes the 409 single-writer error.
func writeReadOnly(w http.ResponseWriter) {
	writeErr(w, http.StatusConflict, LockMsg)
}
