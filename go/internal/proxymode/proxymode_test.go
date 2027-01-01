package proxymode

import (
	"errors"
	"fmt"
	"io"
	"net"
	"strings"
	"testing"
)

func TestValidateProxyURL(t *testing.T) {
	cases := []struct {
		in   string
		want string
	}{
		{"", ""},
		{"   ", ""},
		{"http://127.0.0.1:7890", ""},
		{"https://proxy.example.com:443", ""},
		{"socks5://127.0.0.1:1080", ""},
		{"  http://127.0.0.1:7890  ", ""},
		{"ftp://127.0.0.1:21", "proxy 须为 http(s):// 或 socks5:// 开头"},
		{"127.0.0.1:7890", "proxy 须为 http(s):// 或 socks5:// 开头"},
		{"socks4://127.0.0.1:1080", "proxy 须为 http(s):// 或 socks5:// 开头"},
	}
	for _, tc := range cases {
		if got := ValidateProxyURL(tc.in); got != tc.want {
			t.Errorf("ValidateProxyURL(%q) = %q, want %q", tc.in, got, tc.want)
		}
	}
}

func TestValidateMode(t *testing.T) {
	for _, ok := range []any{nil, "", "inherit", "direct", "always", "on_error", " direct "} {
		if got := ValidateMode(ok); got != "" {
			t.Errorf("ValidateMode(%v) = %q, want empty", ok, got)
		}
	}
	want := "proxy_mode 须为 inherit / direct / always / on_error 之一"
	for _, bad := range []any{"auto", "proxy", 1} {
		if got := ValidateMode(bad); got != want {
			t.Errorf("ValidateMode(%v) = %q, want %q", bad, got, want)
		}
	}
}

func TestResolveMode(t *testing.T) {
	// cfg takes priority
	got, err := ResolveMode(map[string]any{"proxy_mode": "direct"}, "always")
	if err != nil || got != "direct" {
		t.Fatalf("cfg priority: got (%q,%v), want (direct,nil)", got, err)
	}
	// missing cfg falls back to global
	got, err = ResolveMode(nil, "always")
	if err != nil || got != "always" {
		t.Fatalf("global fallback: got (%q,%v)", got, err)
	}
	// both missing -> inherit
	got, err = ResolveMode(map[string]any{}, nil)
	if err != nil || got != "inherit" {
		t.Fatalf("default: got (%q,%v)", got, err)
	}
	// cfg inherit falls back to global
	got, err = ResolveMode(map[string]any{"proxy_mode": "inherit"}, "on_error")
	if err != nil || got != "on_error" {
		t.Fatalf("inherit fallback: got (%q,%v)", got, err)
	}
	// whitespace around values
	got, err = ResolveMode(map[string]any{"proxy_mode": "  always "}, "inherit")
	if err != nil || got != "always" {
		t.Fatalf("trimmed: got (%q,%v)", got, err)
	}
	// invalid cfg value
	_, err = ResolveMode(map[string]any{"proxy_mode": "auto"}, "inherit")
	var pce *ProxyConfigError
	if !errors.As(err, &pce) {
		t.Fatalf("want ProxyConfigError, got %v", err)
	}
	wantCfgErr := "proxy_mode 取值非法：auto（可选 inherit / direct / always / on_error）"
	if err.Error() != wantCfgErr {
		t.Errorf("err = %q, want %q", err.Error(), wantCfgErr)
	}
	// invalid global when cfg inherit
	_, err = ResolveMode(nil, "bogus")
	if !errors.As(err, &pce) || err.Error() != "全局 net_proxy_mode 取值非法：bogus（可选 inherit / direct / always / on_error）" {
		t.Errorf("invalid global err = %v", err)
	}
	// invalid global ignored when cfg non-inherit
	got, err = ResolveMode(map[string]any{"proxy_mode": "direct"}, "bogus")
	if err != nil || got != "direct" {
		t.Errorf("non-inherit should ignore global: (%q,%v)", got, err)
	}
}

func TestPlanFor(t *testing.T) {
	// offline ignores everything
	plan, err := PlanFor(map[string]any{"proxy_mode": "always"}, "always", "http://127.0.0.1:7890", false)
	if err != nil || plan != (ProxyPlan{Mode: "inherit"}) {
		t.Fatalf("offline plan = (%+v,%v)", plan, err)
	}
	// inherit keeps legacy proxy
	plan, err = PlanFor(nil, "inherit", " http://127.0.0.1:7890 ", true)
	if err != nil || plan.Mode != "inherit" || plan.Proxy != "http://127.0.0.1:7890" || plan.FallbackProxy != "" {
		t.Fatalf("inherit plan = (%+v,%v)", plan, err)
	}
	// direct drops legacy proxy
	plan, err = PlanFor(map[string]any{"proxy_mode": "direct"}, "inherit", "http://127.0.0.1:7890", true)
	if err != nil || plan.Mode != "direct" || plan.Proxy != "" || plan.FallbackProxy != "" {
		t.Fatalf("direct plan = (%+v,%v)", plan, err)
	}
	// always requires proxy
	_, err = PlanFor(map[string]any{"proxy_mode": "always"}, "inherit", "", true)
	if err == nil || err.Error() != "proxy_mode=always 但未配置 proxy（请填写代理地址或改为 direct/inherit）" {
		t.Fatalf("always no proxy err = %v", err)
	}
	// always validates url
	_, err = PlanFor(nil, "always", "ftp://x", true)
	if err == nil || err.Error() != "proxy_mode=always：proxy 须为 http(s):// 或 socks5:// 开头" {
		t.Fatalf("always bad url err = %v", err)
	}
	// always valid
	plan, err = PlanFor(nil, "always", "socks5://127.0.0.1:1080", true)
	if err != nil || plan.Mode != "always" || plan.Proxy != "socks5://127.0.0.1:1080" {
		t.Fatalf("always plan = (%+v,%v)", plan, err)
	}
	// on_error keeps proxy as fallback and clears primary proxy
	plan, err = PlanFor(map[string]any{"proxy_mode": "on_error"}, "inherit", "http://127.0.0.1:7890", true)
	if err != nil || plan.Mode != "on_error" || plan.Proxy != "" || plan.FallbackProxy != "http://127.0.0.1:7890" {
		t.Fatalf("on_error plan = (%+v,%v)", plan, err)
	}
	// on_error without proxy is fine
	plan, err = PlanFor(map[string]any{"proxy_mode": "on_error"}, "inherit", "", true)
	if err != nil || plan.Mode != "on_error" || plan.FallbackProxy != "" {
		t.Fatalf("on_error no proxy plan = (%+v,%v)", plan, err)
	}
	// invalid mode propagates
	_, err = PlanFor(map[string]any{"proxy_mode": "nope"}, "inherit", "", true)
	if err == nil || !strings.Contains(err.Error(), "proxy_mode 取值非法：nope") {
		t.Fatalf("invalid mode err = %v", err)
	}
}

func TestBypassRetries(t *testing.T) {
	// deterministic: run in fresh state by resetting package var
	bypassRetries = map[string]int{}
	if got := NoteBypassRetry(""); got != 1 {
		t.Fatalf("empty provider count = %d, want 1", got)
	}
	if got := NoteBypassRetry("neko"); got != 1 {
		t.Fatalf("neko count = %d, want 1", got)
	}
	if got := NoteBypassRetry("neko"); got != 2 {
		t.Fatalf("neko second count = %d, want 2", got)
	}
	stats := BypassRetries()
	if stats.Total != 3 {
		t.Errorf("total = %d, want 3", stats.Total)
	}
	if stats.ByProvider["?"] != 1 || stats.ByProvider["neko"] != 2 {
		t.Errorf("by_provider = %v", stats.ByProvider)
	}
	// returned map is a copy
	stats.ByProvider["neko"] = 99
	if BypassRetries().ByProvider["neko"] != 2 {
		t.Errorf("BypassRetries should return a copy")
	}
}

func TestIsConnectError(t *testing.T) {
	if IsConnectError(nil) {
		t.Error("nil should not be a connect error")
	}
	if !IsConnectError(&net.DNSError{Err: "no such host", Name: "example.invalid"}) {
		t.Error("DNSError should be connect error")
	}
	if !IsConnectError(&net.OpError{Op: "dial", Net: "tcp", Err: errors.New("refused")}) {
		t.Error("dial OpError should be connect error")
	}
	if IsConnectError(&net.OpError{Op: "read", Net: "tcp", Err: io.ErrUnexpectedEOF}) {
		t.Error("read OpError must not be retryable")
	}
	if IsConnectError(fmt.Errorf("wrapped: %w", &net.OpError{Op: "write", Net: "tcp", Err: errors.New("reset")})) {
		t.Error("write OpError must not be retryable")
	}
	if IsConnectError(errors.New("plain")) {
		t.Error("plain error should not be connect error")
	}
}
