// Package proxymode ports gateway/proxy_mode.py: four-state provider proxy
// bypass logic (inherit / direct / always / on_error). Pure logic, no I/O.
//
//   - inherit: current behaviour (use cfg.proxy if set, else direct)
//   - direct: ignore cfg.proxy, never proxy
//   - always: force proxy; missing proxy -> ProxyConfigError (never silently direct)
//   - on_error: try direct first; retry once via proxy only on connection-level
//     failures; read timeout / stream cut / 4xx / 5xx are not retried.
package proxymode

import (
	"encoding/json"
	"errors"
	"fmt"
	"net"
	"strconv"
	"strings"
	"sync"

	"neko-olmr/go/internal/registry"
)

// Modes mirrors proxy_mode.py MODES.
var Modes = []string{"inherit", "direct", "always", "on_error"}

var proxyPrefixes = []string{"http://", "https://", "socks5://"}

// ProxyConfigError mirrors ProxyConfigError (invalid enum / always without
// proxy / invalid proxy URL).
type ProxyConfigError struct {
	Msg string
}

func (e *ProxyConfigError) Error() string { return e.Msg }

// ProxyPlan mirrors the ProxyPlan dataclass. Empty string stands for None.
type ProxyPlan struct {
	Mode          string
	Proxy         string
	FallbackProxy string
}

// bypassRetries mirrors _NET_BYPASS_RETRIES: provider name -> retry count.
// Guarded by bypassMu for safe use from concurrent HTTP handlers.
var (
	bypassMu      sync.Mutex
	bypassRetries = map[string]int{}
)

// BypassStats mirrors bypass_retries() dict: total + per-provider detail.
type BypassStats struct {
	Total      int            `json:"total"`
	ByProvider map[string]int `json:"by_provider"`
}

// NoteBypassRetry records one on_error direct-failure proxy retry and returns
// the accumulated count for that provider.
func NoteBypassRetry(provider string) int {
	key := provider
	if key == "" {
		key = "?"
	}
	bypassMu.Lock()
	defer bypassMu.Unlock()
	bypassRetries[key]++
	return bypassRetries[key]
}

// BypassRetries returns the metric view: total + per-provider detail (copy).
func BypassRetries() BypassStats {
	bypassMu.Lock()
	defer bypassMu.Unlock()
	out := BypassStats{ByProvider: make(map[string]int, len(bypassRetries))}
	total := 0
	for k, v := range bypassRetries {
		out.ByProvider[k] = v
		total += v
	}
	out.Total = total
	return out
}

// ValidateProxyURL mirrors validate_proxy_url: empty passes, invalid returns
// the Chinese error string ("" when valid).
func ValidateProxyURL(proxy string) string {
	p := strings.TrimSpace(proxy)
	if p != "" {
		ok := false
		for _, prefix := range proxyPrefixes {
			if strings.HasPrefix(p, prefix) {
				ok = true
				break
			}
		}
		if !ok {
			return "proxy 须为 http(s):// 或 socks5:// 开头"
		}
	}
	return ""
}

// ValidateMode mirrors validate_mode: nil / "" passes, invalid returns the
// Chinese error string ("" when valid).
func ValidateMode(value any) string {
	if value == nil || value == "" {
		return ""
	}
	mode := strings.TrimSpace(pyStr(value))
	for _, m := range Modes {
		if mode == m {
			return ""
		}
	}
	return "proxy_mode 须为 " + strings.Join(Modes, " / ") + " 之一"
}

// ResolveMode mirrors resolve_mode: backend cfg.proxy_mode takes priority;
// missing or inherit falls back to the global net_proxy_mode; global missing
// or inherit -> "inherit". Invalid values return *ProxyConfigError.
//
// cfg accepts nil, map[string]any, *registry.OrderedObject or *registry.Registry.
func ResolveMode(cfg any, globalDefault any) (string, error) {
	raw := getField(cfg, "proxy_mode")
	mode := ""
	if raw != nil {
		mode = strings.TrimSpace(pyStr(raw))
	}
	if mode == "" {
		mode = "inherit"
	}
	if !containsMode(mode) {
		return "", &ProxyConfigError{Msg: fmt.Sprintf("proxy_mode 取值非法：%s（可选 %s）", mode, strings.Join(Modes, " / "))}
	}
	if mode != "inherit" {
		return mode, nil
	}
	g := ""
	if globalDefault != nil {
		g = strings.TrimSpace(pyStr(globalDefault))
	}
	if g == "" {
		g = "inherit"
	}
	if !containsMode(g) {
		return "", &ProxyConfigError{Msg: fmt.Sprintf("全局 net_proxy_mode 取值非法：%s（可选 %s）", g, strings.Join(Modes, " / "))}
	}
	return g, nil
}

// PlanFor mirrors plan_for: resolve the four-state mode into an executable
// proxy plan. Local backends (online=false) ignore bypass and stay direct
// (plan mode inherit, no proxy).
func PlanFor(cfg any, globalDefault any, legacyProxy string, online bool) (ProxyPlan, error) {
	if !online {
		return ProxyPlan{Mode: "inherit"}, nil
	}
	mode, err := ResolveMode(cfg, globalDefault)
	if err != nil {
		return ProxyPlan{}, err
	}
	var proxy string
	if legacyProxy != "" {
		proxy = strings.TrimSpace(legacyProxy)
	}
	switch mode {
	case "inherit":
		return ProxyPlan{Mode: "inherit", Proxy: proxy}, nil
	case "direct":
		return ProxyPlan{Mode: "direct"}, nil
	case "always":
		if proxy == "" {
			return ProxyPlan{}, &ProxyConfigError{Msg: "proxy_mode=always 但未配置 proxy（请填写代理地址或改为 direct/inherit）"}
		}
		if errMsg := ValidateProxyURL(proxy); errMsg != "" {
			return ProxyPlan{}, &ProxyConfigError{Msg: "proxy_mode=always：" + errMsg}
		}
		return ProxyPlan{Mode: "always", Proxy: proxy}, nil
	default: // on_error: direct first; keep proxy as fallback when set
		return ProxyPlan{Mode: "on_error", FallbackProxy: proxy}, nil
	}
}

// IsConnectError reports whether err is a connection-level failure
// (ConnectError / ConnectTimeout / DNS) eligible for the on_error proxy retry.
//
// Python checks httpx.ConnectError / httpx.ConnectTimeout. Go adaptation:
// *net.DNSError and *net.OpError with Op == "dial" (which covers connect
// timeout and refused at dial phase). Read/write errors are NOT retryable.
func IsConnectError(err error) bool {
	if err == nil {
		return false
	}
	var dnsErr *net.DNSError
	if errors.As(err, &dnsErr) {
		return true
	}
	var opErr *net.OpError
	if errors.As(err, &opErr) && opErr.Op == "dial" {
		return true
	}
	return false
}

func containsMode(mode string) bool {
	for _, m := range Modes {
		if m == mode {
			return true
		}
	}
	return false
}

// getField mirrors cfg.get(key) for nil / map / OrderedObject / Registry.
func getField(cfg any, key string) any {
	switch t := cfg.(type) {
	case nil:
		return nil
	case map[string]any:
		return t[key]
	case *registry.OrderedObject:
		if t == nil {
			return nil
		}
		return t.GetOrNil(key)
	case *registry.Registry:
		if t == nil || t.Data == nil {
			return nil
		}
		return t.Data.GetOrNil(key)
	}
	return nil
}

// pyStr approximates Python str() for scalar config values.
func pyStr(value any) string {
	switch t := value.(type) {
	case nil:
		return "None"
	case string:
		return t
	case bool:
		if t {
			return "True"
		}
		return "False"
	case json.Number:
		return string(t)
	case int:
		return strconv.Itoa(t)
	case int64:
		return strconv.FormatInt(t, 10)
	case float64:
		if t == float64(int64(t)) {
			return strconv.FormatFloat(t, 'f', 1, 64)
		}
		return strconv.FormatFloat(t, 'g', -1, 64)
	case float32:
		return pyStr(float64(t))
	}
	return fmt.Sprintf("%v", value)
}
