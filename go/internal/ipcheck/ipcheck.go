// Package ipcheck is the Go port of net/ipcheck.py: exit IP detection with
// primary/fallback geoip endpoints, TTL cache and single-flight de-duplication,
// plus the per-binding IpChecker that routes echo requests through the local
// listener port (never direct).
package ipcheck

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"math"
	"net"
	"net/http"
	"net/url"
	"os"
	"sort"
	"strings"
	"sync"
	"time"

	"neko-olmr/go/internal/store"
)

const (
	// IPSBURL is the primary geoip endpoint (free, HTTPS, no key).
	IPSBURL = "https://api.ip.sb/geoip"
	// IPAPIURL is the fallback geoip endpoint.
	IPAPIURL = "https://ipapi.co/json/"
	// DefaultIPTTL is the success cache TTL in seconds.
	DefaultIPTTL = 600.0
	// FailTTL is the failure cache TTL in seconds (IpChecker only).
	FailTTL = 60.0
	// RequestTimeout is the per-request timeout in seconds.
	RequestTimeout = 10.0
	// ListenerPortBase is the first binding listener port (7891 + index).
	ListenerPortBase = 7891
)

// IPCheckError is returned when every geoip endpoint fails.
type IPCheckError struct{ Message string }

func (e *IPCheckError) Error() string { return e.Message }

// RedactIP masks an exit IP: keep the first two IPv4 octets or the first three
// IPv6 groups. Empty input yields "<none>".
func RedactIP(ip any) string {
	text := ""
	if ip != nil {
		text = fmt.Sprint(ip)
	}
	if text == "" {
		return "<none>"
	}
	if strings.Contains(text, ":") {
		parts := strings.Split(text, ":")
		if len(parts) > 3 {
			parts = parts[:3]
		}
		return strings.Join(parts, ":") + ":…"
	}
	parts := strings.Split(text, ".")
	if len(parts) == 4 {
		return strings.Join(parts[:2], ".") + ".x.x"
	}
	return "<redacted>"
}

// NormalizeGeoIP maps both ip.sb and ipapi.co response shapes to a fixed set
// of keys (missing values are nil).
func NormalizeGeoIP(data any) map[string]any {
	object, _ := data.(map[string]any)
	if object == nil {
		object = map[string]any{}
	}
	org := firstTruthy(object["asn_organization"], object["organization"], object["org"])
	return map[string]any{
		"ip":           object["ip"],
		"country":      firstTruthy(object["country"], object["country_name"]),
		"country_code": object["country_code"],
		"region":       object["region"],
		"asn":          object["asn"],
		"org":          org,
		"isp":          firstTruthy(object["isp"], org),
	}
}

func firstTruthy(values ...any) any {
	for _, value := range values {
		switch v := value.(type) {
		case nil:
			continue
		case string:
			if v != "" {
				return v
			}
		default:
			return v
		}
	}
	return nil
}

// defaultHTTPClient builds a client that ignores proxy environment variables
// and uses a 10s timeout (mirrors httpx trust_env=False).
func defaultHTTPClient() *http.Client {
	return &http.Client{
		Timeout: time.Duration(RequestTimeout * float64(time.Second)),
		Transport: &http.Transport{
			Proxy: nil,
		},
	}
}

type cacheKey struct {
	primary   string
	fallback  string
	ttlMillis int64
}

type cacheEntry struct {
	result map[string]any
	expiry float64
}

type inflightCall struct {
	done   chan struct{}
	result map[string]any
	err    error
}

// CheckIPCache holds cached check_ip results and in-flight calls.
type CheckIPCache struct {
	mu       sync.Mutex
	entries  map[cacheKey]cacheEntry
	inflight map[cacheKey]*inflightCall
}

// NewCheckIPCache returns an empty cache.
func NewCheckIPCache() *CheckIPCache {
	return &CheckIPCache{
		entries:  map[cacheKey]cacheEntry{},
		inflight: map[cacheKey]*inflightCall{},
	}
}

var defaultCheckIPCache = NewCheckIPCache()

// CheckIPOptions configures CheckIP. Zero values select the Python defaults.
type CheckIPOptions struct {
	HTTPClient  *http.Client
	PrimaryURL  string
	FallbackURL *string // nil => IPAPIURL; pointer to "" disables fallback
	TTL         float64 // <= 0 => DefaultIPTTL
	Clock       func() float64
	Cache       *CheckIPCache
}

func geoipFetch(ctx context.Context, client *http.Client, rawURL string) (any, string, error) {
	request, err := http.NewRequestWithContext(ctx, http.MethodGet, rawURL, nil)
	if err != nil {
		return nil, "ValueError", err
	}
	response, err := client.Do(request)
	if err != nil {
		if isTimeout(err) {
			return nil, "TimeoutError", err
		}
		return nil, "HTTPError", err
	}
	defer response.Body.Close()
	if response.StatusCode < 200 || response.StatusCode >= 300 {
		return nil, "HTTPError", fmt.Errorf("geoip status %d", response.StatusCode)
	}
	body, err := io.ReadAll(response.Body)
	if err != nil {
		return nil, "HTTPError", err
	}
	var decoded any
	if err := json.Unmarshal(body, &decoded); err != nil {
		return nil, "ValueError", err
	}
	return decoded, "", nil
}

func isTimeout(err error) bool {
	if err == nil {
		return false
	}
	if errors.Is(err, context.DeadlineExceeded) || errors.Is(err, os.ErrDeadlineExceeded) {
		return true
	}
	var netErr net.Error
	return errors.As(err, &netErr) && netErr.Timeout()
}

// CheckIP detects the exit IP and returns normalized fields. Primary failures
// (non-2xx, timeout, bad JSON) fall back to FallbackURL. Results are cached for
// TTL seconds keyed by (primary, fallback, ttl); concurrent callers share one
// in-flight fetch; failures are never cached.
func CheckIP(ctx context.Context, opts CheckIPOptions) (map[string]any, error) {
	primary := opts.PrimaryURL
	if primary == "" {
		primary = IPSBURL
	}
	fallback := IPAPIURL
	if opts.FallbackURL != nil {
		fallback = *opts.FallbackURL
	}
	ttl := opts.TTL
	if ttl <= 0 {
		ttl = DefaultIPTTL
	}
	clock := opts.Clock
	if clock == nil {
		clock = func() float64 { return float64(time.Now().UnixNano()) / 1e9 }
	}
	cache := opts.Cache
	if cache == nil {
		cache = defaultCheckIPCache
	}
	client := opts.HTTPClient
	if client == nil {
		client = defaultHTTPClient()
	}

	key := cacheKey{primary: primary, fallback: fallback, ttlMillis: int64(math.Round(ttl * 1000))}
	now := clock()
	cache.mu.Lock()
	if entry, ok := cache.entries[key]; ok && entry.expiry > now {
		result := entry.result
		cache.mu.Unlock()
		return result, nil
	}
	if call, ok := cache.inflight[key]; ok {
		cache.mu.Unlock()
		select {
		case <-call.done:
		case <-ctx.Done():
			return nil, ctx.Err()
		}
		if call.err != nil {
			return nil, call.err
		}
		return call.result, nil
	}
	call := &inflightCall{done: make(chan struct{})}
	cache.inflight[key] = call
	cache.mu.Unlock()

	urls := []string{primary}
	if fallback != "" {
		urls = append(urls, fallback)
	}
	var errorsList []string
	var data any
	success := false
	for _, endpoint := range urls {
		decoded, kind, err := geoipFetch(ctx, client, endpoint)
		if err != nil {
			label := kind
			if label == "" {
				label = "HTTPError"
			}
			errorsList = append(errorsList, fmt.Sprintf("%s: %s: %v", endpoint, label, err))
			continue
		}
		data = decoded
		success = true
		break
	}

	cache.mu.Lock()
	delete(cache.inflight, key)
	if success {
		result := NormalizeGeoIP(data)
		cache.entries[key] = cacheEntry{result: result, expiry: clock() + ttl}
		call.result = result
	} else {
		message := strings.Join(errorsList, "; ")
		if message == "" {
			message = "no geoip endpoint configured"
		}
		call.err = &IPCheckError{Message: message}
	}
	close(call.done)
	cache.mu.Unlock()
	if call.err != nil {
		return nil, call.err
	}
	return call.result, nil
}

// CheckerOptions configures IpChecker. Zero values select Python defaults.
type CheckerOptions struct {
	TTL        float64
	FailTTL    float64
	URL        string
	Order      []string
	HTTPClient *http.Client
	ProxyURL   func(port int) string
	Clock      func() float64
}

// IpChecker checks the exit IP of each binding through its listener port.
type IpChecker struct {
	client     any
	bindings   map[string]any
	order      []string
	ttl        float64
	failTTL    float64
	url        string
	httpClient *http.Client
	proxyURL   func(port int) string
	clock      func() float64

	mu    sync.Mutex
	cache map[string]cacheEntry
}

// NewIpChecker creates a checker for the given bindings. Order gives the
// listener port assignment (7891 + index); nil sorts the keys.
func NewIpChecker(client any, bindings map[string]any, opts CheckerOptions) *IpChecker {
	if bindings == nil {
		bindings = map[string]any{}
	}
	order := opts.Order
	if len(order) == 0 {
		order = make([]string, 0, len(bindings))
		for name := range bindings {
			order = append(order, name)
		}
		sort.Strings(order)
	}
	ttl := opts.TTL
	if ttl <= 0 {
		ttl = DefaultIPTTL
	}
	failTTL := opts.FailTTL
	if failTTL <= 0 {
		failTTL = FailTTL
	}
	rawURL := opts.URL
	if rawURL == "" {
		rawURL = IPAPIURL
	}
	proxyURL := opts.ProxyURL
	if proxyURL == nil {
		proxyURL = func(port int) string { return fmt.Sprintf("http://127.0.0.1:%d", port) }
	}
	clock := opts.Clock
	if clock == nil {
		clock = func() float64 { return float64(time.Now().UnixNano()) / 1e9 }
	}
	return &IpChecker{
		client:     client,
		bindings:   bindings,
		order:      order,
		ttl:        ttl,
		failTTL:    failTTL,
		url:        rawURL,
		httpClient: opts.HTTPClient,
		proxyURL:   proxyURL,
		clock:      clock,
		cache:      map[string]cacheEntry{},
	}
}

// ListenerPort returns 7891 + index of name in the binding order.
func (c *IpChecker) ListenerPort(name string) (int, bool) {
	if _, ok := c.bindings[name]; !ok {
		return 0, false
	}
	for index, candidate := range c.order {
		if candidate == name {
			return ListenerPortBase + index, true
		}
	}
	// Present in bindings but missing from explicit order: append after known.
	return ListenerPortBase + len(c.order), true
}

// Snapshot returns unexpired cached results keyed by binding.
func (c *IpChecker) Snapshot() map[string]map[string]any {
	c.mu.Lock()
	defer c.mu.Unlock()
	now := c.clock()
	result := map[string]map[string]any{}
	for name, entry := range c.cache {
		if entry.expiry > now {
			result[name] = entry.result
		}
	}
	return result
}

func (c *IpChecker) clientFor(proxyURL string) *http.Client {
	if c.httpClient != nil {
		return c.httpClient
	}
	parsed, _ := url.Parse(proxyURL)
	return &http.Client{
		Timeout: time.Duration(RequestTimeout * float64(time.Second)),
		Transport: &http.Transport{
			Proxy: http.ProxyURL(parsed),
		},
	}
}

// CheckBinding checks one binding's exit IP through its listener port. Failures
// are returned as {"error": ...} and cached for failTTL.
func (c *IpChecker) CheckBinding(ctx context.Context, bindingName string) map[string]any {
	c.mu.Lock()
	now := c.clock()
	if entry, ok := c.cache[bindingName]; ok && entry.expiry > now {
		result := entry.result
		c.mu.Unlock()
		return result
	}
	c.mu.Unlock()

	port, known := c.ListenerPort(bindingName)
	if !known {
		result := map[string]any{"error": fmt.Sprintf("binding '%s' 未在 bindings 中定义", bindingName)}
		c.mu.Lock()
		c.cache[bindingName] = cacheEntry{result: result, expiry: now + c.failTTL}
		c.mu.Unlock()
		return result
	}

	proxy := c.proxyURL(port)
	start := time.Now()
	client := c.clientFor(proxy)
	request, err := http.NewRequestWithContext(ctx, http.MethodGet, c.url, nil)
	if err != nil {
		return c.storeFailure(bindingName, map[string]any{"error": err.Error()}, now)
	}
	response, err := client.Do(request)
	if err != nil {
		if isTimeout(err) {
			return c.storeFailure(bindingName, map[string]any{"error": "timeout"}, now)
		}
		return c.storeFailure(bindingName, map[string]any{"error": err.Error()}, now)
	}
	defer response.Body.Close()
	if response.StatusCode != http.StatusOK {
		return c.storeFailure(bindingName, map[string]any{"error": fmt.Sprintf("echo status %d", response.StatusCode)}, now)
	}
	body, err := io.ReadAll(response.Body)
	if err != nil {
		return c.storeFailure(bindingName, map[string]any{"error": err.Error()}, now)
	}
	var data map[string]any
	if err := json.Unmarshal(body, &data); err != nil {
		return c.storeFailure(bindingName, map[string]any{"error": err.Error()}, now)
	}
	latency := int(time.Since(start).Milliseconds())
	result := map[string]any{
		"ip":           stringOr(data["ip"], ""),
		"country":      stringOr(firstTruthy(data["country_name"], data["country"]), ""),
		"country_code": data["country_code"],
		"region":       stringOr(data["region"], ""),
		"asn":          data["asn"],
		"org":          firstTruthy(data["org"], data["isp"], data["organization"]),
		"isp":          stringOr(data["org"], ""),
		"latency_ms":   latency,
	}
	c.mu.Lock()
	c.cache[bindingName] = cacheEntry{result: result, expiry: now + c.ttl}
	c.mu.Unlock()
	return result
}

func (c *IpChecker) storeFailure(bindingName string, result map[string]any, now float64) map[string]any {
	c.mu.Lock()
	c.cache[bindingName] = cacheEntry{result: result, expiry: now + c.failTTL}
	c.mu.Unlock()
	return result
}

func stringOr(value any, fallback string) string {
	if value == nil {
		return fallback
	}
	if text, ok := value.(string); ok {
		return text
	}
	return fmt.Sprint(value)
}

// CheckAll checks every non-direct binding concurrently.
func (c *IpChecker) CheckAll(ctx context.Context) map[string]map[string]any {
	var names []string
	for _, name := range c.order {
		if name != store.DirectBinding {
			names = append(names, name)
		}
	}
	results := make(map[string]map[string]any, len(names))
	var mu sync.Mutex
	var wait sync.WaitGroup
	for _, name := range names {
		name := name
		wait.Add(1)
		go func() {
			defer wait.Done()
			result := c.CheckBinding(ctx, name)
			mu.Lock()
			results[name] = result
			mu.Unlock()
		}()
	}
	wait.Wait()
	return results
}

// Close releases resources; the checker owns no persistent client.
func (c *IpChecker) Close() error { return nil }
