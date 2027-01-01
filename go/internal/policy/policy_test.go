package policy

import (
	"errors"
	"reflect"
	"testing"

	"neko-olmr/go/internal/registry"
)

func TestClassify(t *testing.T) {
	cases := []struct {
		name   string
		status int
		body   string
		exc    error
		want   string
	}{
		{"429", 429, "", nil, "rate_limit"},
		{"401", 401, "", nil, "auth"},
		{"403", 403, "forbidden", nil, "auth"},
		{"404", 404, "no such model", nil, "model_missing"},
		{"500 plain", 500, "internal error", nil, "server"},
		{"503 rate marker", 503, "Too Many Requests, retry-after 5", nil, "rate_limit"},
		{"502 tpm", 502, "TPM exceeded", nil, "rate_limit"},
		{"400 plain", 400, "invalid json", nil, "bad_request"},
		{"400 moderation", 400, "blocked by Content Policy", nil, "moderation"},
		{"422 safety", 422, "SAFETY violation", nil, "moderation"},
		{"200 other", 200, "", nil, "other"},
		{"exc status 0", 0, "", errors.New("dial"), "timeout"},
		{"exc status 599 is valid", 599, "", errors.New("x"), "server"},
		{"exc status 429 wins", 429, "", errors.New("x"), "rate_limit"},
	}
	for _, tc := range cases {
		if got := Classify(tc.status, tc.body, tc.exc); got != tc.want {
			t.Errorf("%s: Classify = %q, want %q", tc.name, got, tc.want)
		}
	}
}

func TestDefaultPolicyShape(t *testing.T) {
	for _, ec := range ErrorClasses {
		if _, ok := DefaultPolicy[ec]; !ok {
			t.Errorf("missing DefaultPolicy[%s]", ec)
		}
	}
	rl := DefaultPolicy["rate_limit"]
	if len(rl) != 3 || rl[0]["kind"] != "retry" || rl[1]["kind"] != "next_provider" || rl[2]["event"] != "rate_exhausted" {
		t.Fatalf("rate_limit policy = %v", rl)
	}
	backoff, ok := rl[0]["backoff_ms"].([]int)
	if !ok || !reflect.DeepEqual(backoff, []int{1000, 2000, 4000}) {
		t.Errorf("backoff = %v", rl[0]["backoff_ms"])
	}
}

func TestEngineDefaultRateLimitFlow(t *testing.T) {
	e := NewDefaultEngine(nil, nil)
	// attempt 0 -> retry 1000
	got := e.ActionsFor("rate_limit", ActionOptions{Attempt: 0})
	if len(got) != 1 || got[0]["kind"] != "retry" || got[0]["wait_ms"] != 1000 {
		t.Fatalf("attempt0 = %v", got)
	}
	// attempt 1 -> retry 2000
	got = e.ActionsFor("rate_limit", ActionOptions{Attempt: 1})
	if len(got) != 1 || got[0]["wait_ms"] != 2000 {
		t.Fatalf("attempt1 = %v", got)
	}
	// attempt 2 == cap -> exhausted: next_provider + notify
	got = e.ActionsFor("rate_limit", ActionOptions{Attempt: 2})
	if len(got) != 2 || got[0]["kind"] != "next_provider" || got[1]["kind"] != "notify" || got[1]["event"] != "rate_exhausted" {
		t.Fatalf("attempt2 = %v", got)
	}
	if len(e.Notifications) != 1 {
		t.Fatalf("notifications = %v", e.Notifications)
	}
	n := e.Notifications[0]
	if n["event"] != "rate_exhausted" || n["error_class"] != "rate_limit" || n["ts"] != 0 {
		t.Errorf("notification = %v", n)
	}
	// pinned -> next_provider downgraded to stop, notify still emitted
	got = e.ActionsFor("rate_limit", ActionOptions{Attempt: 2, Pinned: true})
	if len(got) != 2 || got[0]["kind"] != "stop" || got[1]["kind"] != "notify" {
		t.Fatalf("pinned = %v", got)
	}
	// attempt beyond ladder (cap large) uses last backoff
	big := NewEngine(map[string]any{"retry": map[string]any{"max": 10}}, DefaultMaxChain, nil)
	got = big.ActionsFor("rate_limit", ActionOptions{Attempt: 5})
	if len(got) != 1 || got[0]["wait_ms"] != 4000 {
		t.Fatalf("attempt5 = %v", got)
	}
}

func TestEngineRetryAfterAndIgnore(t *testing.T) {
	e := NewDefaultEngine(nil, nil)
	ra := 1.5
	got := e.ActionsFor("rate_limit", ActionOptions{Attempt: 0, RetryAfterS: &ra})
	if got[0]["wait_ms"] != 1500 {
		t.Errorf("retry_after 1.5 -> %v", got[0]["wait_ms"])
	}
	small := 0.01
	got = e.ActionsFor("rate_limit", ActionOptions{Attempt: 0, RetryAfterS: &small})
	if got[0]["wait_ms"] != 100 {
		t.Errorf("min wait -> %v, want 100", got[0]["wait_ms"])
	}
	// rate_limit does not honor retry_after for non-rate_limit classes
	got = e.ActionsFor("server", ActionOptions{Attempt: 0, RetryAfterS: &ra})
	if got[0]["wait_ms"] != 1000 {
		t.Errorf("server with retry_after -> %v, want backoff 1000", got[0]["wait_ms"])
	}
	// ignore_retry_after=true: use backoff ladder
	ign := NewEngine(map[string]any{"retry": map[string]any{"ignore_retry_after": true}}, DefaultMaxChain, nil)
	got = ign.ActionsFor("rate_limit", ActionOptions{Attempt: 1, RetryAfterS: &ra})
	if got[0]["wait_ms"] != 2000 {
		t.Errorf("ignore_retry_after -> %v, want 2000", got[0]["wait_ms"])
	}
	// non-bool ignore_retry_after is NOT true (Python `is True`)
	ign2 := NewEngine(map[string]any{"retry": map[string]any{"ignore_retry_after": 1}}, DefaultMaxChain, nil)
	got = ign2.ActionsFor("rate_limit", ActionOptions{Attempt: 0, RetryAfterS: &ra})
	if got[0]["wait_ms"] != 1500 {
		t.Errorf("ignore_retry_after=1 should not ignore -> %v, want 1500", got[0]["wait_ms"])
	}
	// backoff_cap_ms caps both backoff and retry-after
	capped := NewEngine(map[string]any{"retry": map[string]any{"backoff_cap_ms": 500}}, DefaultMaxChain, nil)
	got = capped.ActionsFor("rate_limit", ActionOptions{Attempt: 0})
	if got[0]["wait_ms"] != 500 {
		t.Errorf("capped backoff -> %v, want 500", got[0]["wait_ms"])
	}
	ok := 10.0
	got = capped.ActionsFor("rate_limit", ActionOptions{Attempt: 0, RetryAfterS: &ok})
	if got[0]["wait_ms"] != 500 {
		t.Errorf("capped retry_after -> %v, want 500", got[0]["wait_ms"])
	}
}

func TestEngineOtherClasses(t *testing.T) {
	e := NewDefaultEngine(nil, nil)
	// server exhausted -> next_provider (no notify)
	got := e.ActionsFor("server", ActionOptions{Attempt: 2})
	if len(got) != 1 || got[0]["kind"] != "next_provider" {
		t.Fatalf("server exhausted = %v", got)
	}
	got = e.ActionsFor("server", ActionOptions{Attempt: 2, Pinned: true})
	if len(got) != 1 || got[0]["kind"] != "stop" {
		t.Fatalf("server pinned = %v", got)
	}
	// auth -> stop + notify auth_fail
	got = e.ActionsFor("auth", ActionOptions{})
	if len(got) != 2 || got[0]["kind"] != "stop" || got[1]["event"] != "auth_fail" {
		t.Fatalf("auth = %v", got)
	}
	// moderation -> stop + notify moderation
	got = e.ActionsFor("moderation", ActionOptions{})
	if len(got) != 2 || got[0]["kind"] != "stop" || got[1]["event"] != "moderation" {
		t.Fatalf("moderation = %v", got)
	}
	// other -> stop + notify upstream_error (also unknown error_class)
	got = e.ActionsFor("unknown_class", ActionOptions{})
	if len(got) != 2 || got[0]["kind"] != "stop" || got[1]["event"] != "upstream_error" {
		t.Fatalf("other = %v", got)
	}
	if e.Notifications[len(e.Notifications)-1]["error_class"] != "unknown_class" {
		t.Errorf("notification error_class = %v", e.Notifications)
	}
	// bad_request: strip_and_retry once, then stop
	got = e.ActionsFor("bad_request", ActionOptions{})
	if len(got) != 1 || got[0]["kind"] != "strip_and_retry" {
		t.Fatalf("bad_request = %v", got)
	}
	got = e.ActionsFor("bad_request", ActionOptions{Stripped: true})
	if len(got) != 1 || got[0]["kind"] != "stop" {
		t.Fatalf("bad_request stripped = %v", got)
	}
	// timeout retry
	got = e.ActionsFor("timeout", ActionOptions{Attempt: 1})
	if len(got) != 1 || got[0]["kind"] != "retry" || got[0]["wait_ms"] != 2000 {
		t.Fatalf("timeout attempt1 = %v", got)
	}
}

func TestEngineBlacklist(t *testing.T) {
	var calls []string
	var gotModel, gotProvider any
	cfg := map[string]any{
		"id":       "prov-id",
		"provider": "prov-key",
		"model":    "m1",
	}
	e := NewDefaultEngine(cfg, func(model, provider any) {
		gotModel, gotProvider = model, provider
		calls = append(calls, "hit")
	})
	out := e.ActionsFor("model_missing", ActionOptions{})
	if len(out) != 2 || out[0]["kind"] != "blacklist_model" || out[1]["kind"] != "next_provider" {
		t.Fatalf("model_missing = %v", out)
	}
	out = e.ActionsFor("model_missing", ActionOptions{Pinned: true})
	if len(out) != 2 || out[1]["kind"] != "stop" {
		t.Fatalf("model_missing pinned = %v", out)
	}
	if len(calls) != 1 {
		t.Fatalf("blacklist callback calls = %d, want 1 (idempotent)", len(calls))
	}
	if gotModel != "m1" || gotProvider != "prov-id" {
		t.Errorf("callback args = (%v,%v), want (m1,prov-id)", gotModel, gotProvider)
	}
	// provider fallback to "provider" when "id" absent
	e2 := NewDefaultEngine(map[string]any{"provider": "prov-key", "model": "m2"}, func(model, provider any) {
		gotProvider = provider
	})
	e2.ActionsFor("model_missing", ActionOptions{})
	if gotProvider != "prov-key" {
		t.Errorf("provider fallback = %v", gotProvider)
	}
	// nil callback safe
	e3 := NewDefaultEngine(nil, nil)
	out = e3.ActionsFor("model_missing", ActionOptions{})
	if len(out) != 2 || out[0]["kind"] != "blacklist_model" {
		t.Errorf("nil callback out = %v", out)
	}
}

func TestEngineOverridesAndLimits(t *testing.T) {
	// max=-1 unlimited immediate retry
	cfg := map[string]any{
		"model": "m",
		"retry": map[string]any{
			"max":                -1,
			"ignore_retry_after": true,
			"on": map[string]any{
				"rate_limit": []any{map[string]any{"kind": "retry", "wait_ms": 0}},
			},
		},
	}
	e := NewDefaultEngine(cfg, nil)
	for attempt := 0; attempt < 50; attempt++ {
		out := e.ActionsFor("rate_limit", ActionOptions{Attempt: attempt, RetryAfterS: ptr(9.0)})
		if len(out) != 1 || out[0]["kind"] != "retry" || out[0]["wait_ms"] != 0 {
			t.Fatalf("attempt %d = %v", attempt, out)
		}
	}
	// override with max=1: attempt0 retry, attempt1 falls through to no then -> stop/next_provider
	cfg2 := map[string]any{
		"retry": map[string]any{
			"max": 1,
			"on": map[string]any{
				"rate_limit": []any{map[string]any{"kind": "retry", "wait_ms": 50}},
			},
		},
	}
	e2 := NewDefaultEngine(cfg2, nil)
	out := e2.ActionsFor("rate_limit", ActionOptions{Attempt: 0})
	if len(out) != 1 || out[0]["wait_ms"] != 50 {
		t.Fatalf("custom attempt0 = %v", out)
	}
	out = e2.ActionsFor("rate_limit", ActionOptions{Attempt: 1})
	if len(out) != 1 || out[0]["kind"] != "next_provider" {
		t.Fatalf("custom exhausted = %v", out)
	}
	out = e2.ActionsFor("rate_limit", ActionOptions{Attempt: 1, Pinned: true})
	if len(out) != 1 || out[0]["kind"] != "stop" {
		t.Fatalf("custom exhausted pinned = %v", out)
	}
	// max=0: attempt 0 immediately exhausted
	e0 := NewEngine(map[string]any{"retry": map[string]any{"max": 0}}, DefaultMaxChain, nil)
	out = e0.ActionsFor("server", ActionOptions{Attempt: 0})
	if len(out) != 1 || out[0]["kind"] != "next_provider" {
		t.Fatalf("max=0 = %v", out)
	}
	// override replaces the whole sequence (auth gets retry instead of stop)
	cfg3 := map[string]any{
		"retry": map[string]any{
			"on": map[string]any{
				"auth": []any{map[string]any{"kind": "retry", "wait_ms": 7}},
			},
		},
	}
	e3 := NewDefaultEngine(cfg3, nil)
	out = e3.ActionsFor("auth", ActionOptions{Attempt: 0})
	if len(out) != 1 || out[0]["kind"] != "retry" || out[0]["wait_ms"] != 7 {
		t.Fatalf("auth override = %v", out)
	}
	// unknown action kind is copied verbatim
	cfg4 := map[string]any{
		"retry": map[string]any{
			"on": map[string]any{
				"other": []any{map[string]any{"kind": "custom", "x": 42}},
			},
		},
	}
	e4 := NewDefaultEngine(cfg4, nil)
	out = e4.ActionsFor("other", ActionOptions{})
	if len(out) != 1 || out[0]["kind"] != "custom" || out[0]["x"] != 42 {
		t.Fatalf("custom action = %v", out)
	}
}

func TestEngineOrderedObjectCfg(t *testing.T) {
	cfg := registry.NewOrderedObject()
	cfg.Set("id", "p1")
	cfg.Set("model", "m1")
	retry := registry.NewOrderedObject()
	retry.Set("max", 1)
	cfg.Set("retry", retry)
	e := NewDefaultEngine(cfg, nil)
	out := e.ActionsFor("server", ActionOptions{Attempt: 0})
	if len(out) != 1 || out[0]["kind"] != "retry" {
		t.Fatalf("ordered cfg attempt0 = %v", out)
	}
	out = e.ActionsFor("server", ActionOptions{Attempt: 1})
	if len(out) != 1 || out[0]["kind"] != "next_provider" {
		t.Fatalf("ordered cfg attempt1 = %v", out)
	}
}

func TestRuleSourcesAndTeamRuleSources(t *testing.T) {
	global := map[string]any{"retry": map[string]any{"max": 1}, "limits": map[string]any{}}
	provider := map[string]any{"retry": map[string]any{"max": 2}, "limits": map[string]any{"rpm": 10}}
	team := map[string]any{"retry": map[string]any{"max": 3}}

	rs := RuleSources(global, provider, team)
	if rs["retry"] != "team" || rs["limits"] != "provider" || rs["notify"] != "default" {
		t.Errorf("RuleSources = %v", rs)
	}
	// empty dict does not count as a layer
	rs = RuleSources(global, provider, map[string]any{"retry": map[string]any{}})
	if rs["retry"] != "provider" || rs["limits"] != "provider" {
		t.Errorf("empty team dict: %v", rs)
	}
	// no provider/team -> global, then default
	rs = RuleSources(global, nil, nil)
	if rs["retry"] != "global" || rs["limits"] != "default" || rs["notify"] != "default" {
		t.Errorf("global only: %v", rs)
	}

	// team member model resolves owning provider; provider fields win
	data := map[string]any{
		"providers": map[string]any{
			"p1": map[string]any{
				"models": map[string]any{"m1": map[string]any{}},
				"retry":  map[string]any{"max": 1},
			},
			"p2": map[string]any{
				"models": map[string]any{"m2": map[string]any{}},
				"limits": map[string]any{"rpm": 3},
			},
		},
		"models": map[string]any{},
	}
	team2 := map[string]any{
		"members": []any{"model:m1", map[string]any{"ref": "provider:p2"}},
	}
	rs = TeamRuleSources(data, team2, map[string]any{"notify": map[string]any{"url": "x"}})
	if rs["retry"] != "provider" || rs["limits"] != "provider" || rs["notify"] != "global" {
		t.Errorf("TeamRuleSources = %v", rs)
	}
	// team's own field wins
	team2["retry"] = map[string]any{"max": 9}
	rs = TeamRuleSources(data, team2, map[string]any{})
	if rs["retry"] != "team" || rs["limits"] != "provider" || rs["notify"] != "default" {
		t.Errorf("TeamRuleSources team override = %v", rs)
	}
	// provider fallback via model cfg provider_id
	data2 := map[string]any{
		"providers": map[string]any{
			"p9": map[string]any{"limits": map[string]any{"rpm": 1}},
		},
		"models": map[string]any{
			"mx": map[string]any{"provider_id": "p9"},
		},
	}
	rs = TeamRuleSources(data2, map[string]any{"members": []any{"model:mx"}}, nil)
	if rs["limits"] != "provider" {
		t.Errorf("model provider_id fallback = %v", rs)
	}
}

func TestMergeGlobalRetry(t *testing.T) {
	global := map[string]any{
		"max":                3,
		"backoff_cap_ms":     800,
		"ignore_retry_after": true,
		"on": map[string]any{
			"rate_limit": []any{map[string]any{"kind": "retry", "wait_ms": 1}},
			"server":     []any{map[string]any{"kind": "stop"}},
		},
	}
	provider := map[string]any{
		"max": 1,
		"on": map[string]any{
			"rate_limit": []any{map[string]any{"kind": "retry", "wait_ms": 2}},
			"auth":       "not-a-list",
		},
	}
	m := MergeGlobalRetry(global, provider)
	if m["max"] != 1 {
		t.Errorf("provider max should win: %v", m["max"])
	}
	if m["backoff_cap_ms"] != 800 || m["ignore_retry_after"] != true {
		t.Errorf("global scalars should remain: %v", m)
	}
	on, ok := m["on"].(map[string]any)
	if !ok {
		t.Fatalf("on = %v", m["on"])
	}
	rl := on["rate_limit"].([]any)
	if len(rl) != 1 || rl[0].(map[string]any)["wait_ms"] != 2 {
		t.Errorf("provider on should win: %v", rl)
	}
	if _, ok := on["server"]; !ok {
		t.Errorf("global on server should survive: %v", on)
	}
	if _, ok := on["auth"]; ok {
		t.Errorf("non-list on entry should be ignored: %v", on)
	}
	// no "on" in either -> key omitted
	m2 := MergeGlobalRetry(map[string]any{"max": 2}, nil)
	if _, ok := m2["on"]; ok {
		t.Errorf("unexpected on key: %v", m2)
	}
	// non-dict inputs tolerated
	m3 := MergeGlobalRetry("bad", []int{1})
	if len(m3) != 0 {
		t.Errorf("bad inputs -> %v", m3)
	}
}

func ptr(f float64) *float64 { return &f }
