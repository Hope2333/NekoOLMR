// Package policy ports gateway/policy.py: upstream error classifier and the
// retry action matrix (429 adjudication core). Pure logic, no I/O.
//
// It also carries the pure layering helpers extracted from gateway.py
// (policy_global merge / effective rule source computation), because
// policy.py's docstring references that layering:
//   - MergeGlobalRetry: global retry merged under provider retry
//   - RuleSources: team > provider > global > default
//   - TeamRuleSources: same, resolving member providers from registry data
//
// Action dict shape (same as Python):
//
//	{"kind":"retry","wait_ms":int} / {"kind":"next_provider"} /
//	{"kind":"strip_and_retry"} / {"kind":"stop"} /
//	{"kind":"blacklist_model"} / {"kind":"notify","event":str}
//
// Retry cap defaults to max_chain=2 (attempt 0/1 retryable, attempt==cap is
// exhausted); provider_cfg["retry"]["max"] overrides cap; max=-1 means
// unlimited. retry["ignore_retry_after"]=true ignores upstream Retry-After
// and uses wait_ms/backoff. pinned=True downgrades next_provider to stop.
// Notifications are deterministic: {"event","error_class","ts":0}.
package policy

import (
	"encoding/json"
	"fmt"
	"strconv"
	"strings"

	"neko-olmr/go/internal/registry"
)

// ErrorClasses mirrors ERROR_CLASSES.
var ErrorClasses = []string{
	"rate_limit",
	"server",
	"auth",
	"model_missing",
	"bad_request",
	"timeout",
	"moderation",
	"other",
}

// ModerationMarkers mirrors MODERATION_MARKERS.
var ModerationMarkers = []string{
	"content policy",
	"content_filter",
	"safety",
	"moderation",
	"inappropriate",
}

// RateLimitMarkers mirrors RATE_LIMIT_MARKERS.
var RateLimitMarkers = []string{
	"rps",
	"rate",
	"throttl",
	"too many",
	"quota",
	"cooldown",
	"retry-after",
	"tpm",
}

// DefaultBackoffMs mirrors _DEFAULT_BACKOFF_MS.
var DefaultBackoffMs = []int{1000, 2000, 4000}

// RetryAfterMinWaitMs mirrors _RETRY_AFTER_MIN_WAIT_MS.
const RetryAfterMinWaitMs = 100

// DefaultMaxChain mirrors the default max_chain=2.
const DefaultMaxChain = 2

// DefaultPolicy mirrors DEFAULT_POLICY: per error class ordered action list.
var DefaultPolicy = map[string][]map[string]any{
	"rate_limit": {
		{"kind": "retry", "backoff_ms": []int{1000, 2000, 4000}},
		{"kind": "next_provider"},
		{"kind": "notify", "event": "rate_exhausted"},
	},
	"server": {
		{"kind": "retry", "backoff_ms": []int{1000, 2000, 4000}},
		{"kind": "next_provider"},
	},
	"auth": {
		{"kind": "stop"},
		{"kind": "notify", "event": "auth_fail"},
	},
	"model_missing": {
		{"kind": "blacklist_model"},
		{"kind": "next_provider"},
	},
	"bad_request": {
		{"kind": "strip_and_retry"},
	},
	"timeout": {
		{"kind": "retry", "backoff_ms": []int{1000, 2000, 4000}},
		{"kind": "next_provider"},
	},
	"moderation": {
		{"kind": "stop"},
		{"kind": "notify", "event": "moderation"},
	},
	"other": {
		{"kind": "stop"},
		{"kind": "notify", "event": "upstream_error"},
	},
}

// Classify mirrors classify: decide one of 8 error_class values.
//
//   - exc non-nil and status is not a valid HTTP status code (connection
//     layer: 0/None) -> "timeout"
//   - 429 -> "rate_limit"
//   - 401/403 -> "auth" (never retried)
//   - 404 -> "model_missing"
//   - 500-599 -> "rate_limit" if body has rate-limit marker else "server"
//   - 400/422 -> "moderation" if body has moderation marker else "bad_request"
//   - everything else -> "other"
func Classify(status int, body string, exc error) string {
	if exc != nil && !looksLikeHTTPStatus(status) {
		return "timeout"
	}
	low := strings.ToLower(body)
	if status == 429 {
		return "rate_limit"
	}
	if status == 401 || status == 403 {
		return "auth"
	}
	if status == 404 {
		return "model_missing"
	}
	if status >= 500 && status <= 599 {
		if containsAny(low, RateLimitMarkers) {
			return "rate_limit"
		}
		return "server"
	}
	if status == 400 || status == 422 {
		if containsAny(low, ModerationMarkers) {
			return "moderation"
		}
		return "bad_request"
	}
	return "other"
}

func looksLikeHTTPStatus(status int) bool {
	return status >= 100 && status <= 599
}

func containsAny(s string, subs []string) bool {
	for _, sub := range subs {
		if strings.Contains(s, sub) {
			return true
		}
	}
	return false
}

// ActionOptions carries the keyword arguments of actions_for (zero values
// match the Python defaults: attempt=0, pinned=false, retry_after_s=None,
// stripped=false).
type ActionOptions struct {
	Attempt     int
	Pinned      bool
	RetryAfterS *float64
	Stripped    bool
}

// PolicyEngine mirrors PolicyEngine: per-provider policy engine that returns
// the action list for an error_class and request context.
//
// provider_cfg may carry:
//
//	{"id": <provider>, "model": <model>,
//	 "retry": {"max": int, "on": {<error_class>: [action dict, ...]}}}
type PolicyEngine struct {
	cap              int
	overrides        map[string][]map[string]any
	model            any
	provider         any
	backoffCapMs     int
	ignoreRetryAfter bool
	onBlacklist      func(model, provider any)
	blacklisted      map[string]struct{}
	// Notifications mirrors self.notifications (deterministic, ts always 0).
	Notifications []map[string]any
}

// NewEngine mirrors PolicyEngine.__init__(provider_cfg, max_chain=..., on_blacklist=None).
// Pass DefaultMaxChain (2) for Python's default max_chain.
func NewEngine(providerCfg any, maxChain int, onBlacklist func(model, provider any)) *PolicyEngine {
	retryMap, _ := objectMap(getField(providerCfg, "retry"))
	if retryMap == nil {
		retryMap = map[string]any{}
	}
	capVal := maxChain
	if v, ok := retryMap["max"]; ok {
		if n, ok2 := pyInt(v); ok2 {
			capVal = n
		}
		// Python int() would raise on non-numeric; Go keeps maxChain.
	}
	overrides := map[string][]map[string]any{}
	if onRaw, ok := retryMap["on"]; ok && pyTruthy(onRaw) {
		if onMap, ok2 := objectMap(onRaw); ok2 {
			for k, v := range onMap {
				overrides[k] = toActionList(v)
			}
		}
	}
	var model any
	if v, ok := getFieldOK(providerCfg, "model"); ok {
		model = v
	}
	var provider any
	if v, ok := getFieldOK(providerCfg, "id"); ok && v != nil {
		provider = v
	} else if v, ok := getFieldOK(providerCfg, "provider"); ok {
		provider = v
	}
	backoffCap := 0
	if v, ok := retryMap["backoff_cap_ms"]; ok && pyTruthy(v) {
		if n, ok2 := pyInt(v); ok2 {
			backoffCap = n
		}
	}
	ignoreRA := false
	if v, ok := retryMap["ignore_retry_after"]; ok {
		if b, ok2 := v.(bool); ok2 && b {
			ignoreRA = true
		}
	}
	return &PolicyEngine{
		cap:              capVal,
		overrides:        overrides,
		model:            model,
		provider:         provider,
		backoffCapMs:     backoffCap,
		ignoreRetryAfter: ignoreRA,
		onBlacklist:      onBlacklist,
		blacklisted:      map[string]struct{}{},
		Notifications:    []map[string]any{},
	}
}

// NewDefaultEngine is a convenience wrapper using DefaultMaxChain.
func NewDefaultEngine(providerCfg any, onBlacklist func(model, provider any)) *PolicyEngine {
	return NewEngine(providerCfg, DefaultMaxChain, onBlacklist)
}

func (e *PolicyEngine) waitMs(spec map[string]any, errorClass string, attempt int, retryAfterS *float64) int {
	var wait int
	if retryAfterS != nil && errorClass == "rate_limit" && !e.ignoreRetryAfter {
		wait = int(*retryAfterS * 1000)
		if wait < RetryAfterMinWaitMs {
			wait = RetryAfterMinWaitMs
		}
	} else if v, ok := spec["wait_ms"]; ok && v != nil {
		if n, ok2 := pyInt(v); ok2 {
			wait = n
		}
	} else {
		ladder := intSlice(spec["backoff_ms"])
		if len(ladder) == 0 {
			ladder = DefaultBackoffMs
		}
		if attempt >= 0 && attempt < len(ladder) {
			wait = ladder[attempt]
		} else {
			wait = ladder[len(ladder)-1]
		}
	}
	if e.backoffCapMs != 0 && wait > e.backoffCapMs {
		wait = e.backoffCapMs
	}
	return wait
}

func (e *PolicyEngine) blacklistOnce() {
	if e.onBlacklist == nil {
		return
	}
	key := fmt.Sprintf("%T:%v\x00%T:%v", e.model, e.model, e.provider, e.provider)
	if _, seen := e.blacklisted[key]; seen {
		return
	}
	e.blacklisted[key] = struct{}{}
	e.onBlacklist(e.model, e.provider)
}

func (e *PolicyEngine) sequenceFor(errorClass string) []map[string]any {
	if seq, ok := e.overrides[errorClass]; ok {
		return seq
	}
	if seq, ok := DefaultPolicy[errorClass]; ok {
		return seq
	}
	return DefaultPolicy["other"]
}

// ActionsFor mirrors PolicyEngine.actions_for: returns the actions to execute
// now (same input always yields same output except blacklist side-effect and
// notification append, as in Python).
func (e *PolicyEngine) ActionsFor(errorClass string, opts ActionOptions) []map[string]any {
	out := []map[string]any{}
	for _, spec := range e.sequenceFor(errorClass) {
		switch spec["kind"] {
		case "retry":
			if e.cap < 0 || opts.Attempt < e.cap {
				out = append(out, map[string]any{
					"kind":    "retry",
					"wait_ms": e.waitMs(spec, errorClass, opts.Attempt, opts.RetryAfterS),
				})
				return out
			}
			continue // exhausted: skip retry slot, run then actions
		case "next_provider":
			kind := "next_provider"
			if opts.Pinned {
				kind = "stop"
			}
			out = append(out, map[string]any{"kind": kind})
		case "stop":
			out = append(out, map[string]any{"kind": "stop"})
		case "strip_and_retry":
			if !opts.Stripped {
				out = append(out, map[string]any{"kind": "strip_and_retry"})
			} else {
				out = append(out, map[string]any{"kind": "stop"})
			}
		case "blacklist_model":
			e.blacklistOnce()
			out = append(out, map[string]any{"kind": "blacklist_model"})
		case "notify":
			event, ok := spec["event"]
			if !ok {
				event = "upstream_error"
			}
			e.Notifications = append(e.Notifications, map[string]any{
				"event":       event,
				"error_class": errorClass,
				"ts":          0,
			})
			out = append(out, map[string]any{"kind": "notify", "event": event})
		default:
			out = append(out, cloneMap(spec))
		}
	}
	if len(out) == 0 { // pure retry override exhausted still needs termination
		kind := "next_provider"
		if opts.Pinned {
			kind = "stop"
		}
		out = append(out, map[string]any{"kind": kind})
	}
	return out
}

// RuleFields mirrors _RULE_FIELDS.
var RuleFields = []string{"retry", "limits", "notify"}

// RuleSources mirrors gateway.py _rule_sources: which layer provides each rule
// field: team / provider / global / default (priority team > provider > global).
func RuleSources(global any, provider any, team any) map[string]string {
	out := make(map[string]string, len(RuleFields))
	for _, field := range RuleFields {
		if isNonEmptyObject(getField(team, field)) {
			out[field] = "team"
		} else if isNonEmptyObject(getField(provider, field)) {
			out[field] = "provider"
		} else if isNonEmptyObject(getField(global, field)) {
			out[field] = "global"
		} else {
			out[field] = "default"
		}
	}
	return out
}

// TeamRuleSources mirrors gateway.py _team_rule_sources: effective layer for
// a team, resolving member refs (model:<name> / provider:<id>) to provider ids.
// global is registry.policy_global; data is registry data (map/OrderedObject)
// holding providers/models.
func TeamRuleSources(data any, team any, global any) map[string]string {
	provIDs := map[string]bool{}
	providers, _ := objectMap(getField(data, "providers"))
	models, _ := objectMap(getField(data, "models"))
	members, _ := getField(team, "members").([]any)
	for _, raw := range members {
		ref := ""
		if obj, ok := asObject(raw); ok {
			ref = pyStrOrEmpty(obj["ref"])
		} else {
			ref = pyStrOrEmpty(raw)
		}
		kind, name := ref, ""
		if idx := strings.Index(ref, ":"); idx >= 0 {
			kind, name = ref[:idx], ref[idx+1:]
		}
		if kind == "provider" {
			if _, ok := providers[name]; ok {
				provIDs[name] = true
			}
		} else if name != "" {
			matched := false
			for pid, prov := range providers {
				pm, _ := objectMap(getField(prov, "models"))
				if _, ok := pm[name]; ok {
					provIDs[pid] = true
					matched = true
					break
				}
			}
			if !matched {
				cfgAny, _ := models[name]
				cfg, _ := objectMap(cfgAny)
				if cfg != nil {
					pid := cfg["provider_id"]
					if !pyTruthy(pid) {
						pid = cfg["provider"]
					}
					if s, ok := pid.(string); ok {
						if _, exists := providers[s]; exists {
							provIDs[s] = true
						}
					}
				}
			}
		}
	}
	out := make(map[string]string, len(RuleFields))
	for _, field := range RuleFields {
		if isNonEmptyObject(getField(team, field)) {
			out[field] = "team"
			continue
		}
		found := false
		for pid := range provIDs {
			if isNonEmptyObject(getField(providers[pid], field)) {
				found = true
				break
			}
		}
		if found {
			out[field] = "provider"
		} else if isNonEmptyObject(getField(global, field)) {
			out[field] = "global"
		} else {
			out[field] = "default"
		}
	}
	return out
}

// MergeGlobalRetry mirrors gateway.py _global_retry_cfg: merge global retry
// layer under provider retry; "on" maps are merged per error_class with
// provider winning; scalar fields provider override global.
func MergeGlobalRetry(globalRetry any, providerRetry any) map[string]any {
	g, _ := objectMap(globalRetry)
	if g == nil {
		g = map[string]any{}
	}
	p, _ := objectMap(providerRetry)
	if p == nil {
		p = map[string]any{}
	}
	merged := map[string]any{}
	for k, v := range g {
		if k != "on" {
			merged[k] = cloneValue(v)
		}
	}
	for k, v := range p {
		if k != "on" {
			merged[k] = cloneValue(v)
		}
	}
	on := map[string]any{}
	if gOn, ok := objectMap(g["on"]); ok {
		for k, v := range gOn {
			if list, ok := v.([]any); ok {
				on[k] = append([]any(nil), list...)
			}
		}
	}
	if pOn, ok := objectMap(p["on"]); ok {
		for k, v := range pOn {
			if list, ok := v.([]any); ok {
				on[k] = append([]any(nil), list...)
			}
		}
	}
	if len(on) > 0 {
		merged["on"] = on
	}
	return merged
}

// toActionList mirrors list(v) over action dicts.
func toActionList(v any) []map[string]any {
	out := []map[string]any{}
	switch list := v.(type) {
	case []any:
		for _, item := range list {
			if m, ok := objectMap(item); ok && m != nil {
				out = append(out, m)
			} else {
				out = append(out, map[string]any{})
			}
		}
	case []map[string]any:
		for _, item := range list {
			out = append(out, cloneMap(item))
		}
	}
	return out
}

func cloneMap(m map[string]any) map[string]any {
	out := make(map[string]any, len(m))
	for k, v := range m {
		out[k] = v
	}
	return out
}

func cloneValue(v any) any {
	switch t := v.(type) {
	case map[string]any:
		return cloneMap(t)
	case *registry.OrderedObject:
		if t == nil {
			return nil
		}
		return t.Clone()
	case []any:
		return append([]any(nil), t...)
	}
	return v
}

func isNonEmptyObject(v any) bool {
	m, ok := objectMap(v)
	return ok && len(m) > 0
}

// asObject returns the dict-like value as map[string]any (shallow values).
func asObject(v any) (map[string]any, bool) {
	return objectMap(v)
}

func objectMap(v any) (map[string]any, bool) {
	switch t := v.(type) {
	case nil:
		return nil, false
	case map[string]any:
		return t, true
	case *registry.OrderedObject:
		if t == nil {
			return nil, false
		}
		out := make(map[string]any, t.Len())
		for _, k := range t.Keys() {
			out[k] = t.GetOrNil(k)
		}
		return out, true
	case *registry.Registry:
		if t == nil || t.Data == nil {
			return nil, false
		}
		return objectMap(t.Data)
	}
	return nil, false
}

// getField mirrors obj.get(key) / OrderedObject.GetOrNil for field lookup.
func getField(cfg any, key string) any {
	v, _ := getFieldOK(cfg, key)
	return v
}

func getFieldOK(cfg any, key string) (any, bool) {
	switch t := cfg.(type) {
	case nil:
		return nil, false
	case map[string]any:
		v, ok := t[key]
		return v, ok
	case *registry.OrderedObject:
		if t == nil {
			return nil, false
		}
		return t.Get(key)
	case *registry.Registry:
		if t == nil || t.Data == nil {
			return nil, false
		}
		return t.Data.Get(key)
	}
	return nil, false
}

// intSlice converts a numeric list (e.g. backoff_ms) to []int.
func intSlice(v any) []int {
	var raw []any
	switch t := v.(type) {
	case []any:
		raw = t
	case []int:
		return append([]int(nil), t...)
	default:
		return nil
	}
	out := make([]int, 0, len(raw))
	for _, item := range raw {
		if n, ok := pyInt(item); ok {
			out = append(out, n)
		} else {
			out = append(out, 0)
		}
	}
	return out
}

// pyInt approximates Python int(v) for JSON scalars and numeric strings.
func pyInt(v any) (int, bool) {
	switch t := v.(type) {
	case bool:
		if t {
			return 1, true
		}
		return 0, true
	case int:
		return t, true
	case int64:
		return int(t), true
	case int32:
		return int(t), true
	case float64:
		return int(t), true
	case float32:
		return int(t), true
	case json.Number:
		if n, err := t.Int64(); err == nil {
			return int(n), true
		}
		if f, err := t.Float64(); err == nil {
			return int(f), true
		}
		return 0, false
	case string:
		n, err := strconv.Atoi(strings.TrimSpace(t))
		if err != nil {
			return 0, false
		}
		return n, true
	}
	return 0, false
}

func pyTruthy(v any) bool {
	switch t := v.(type) {
	case nil:
		return false
	case bool:
		return t
	case string:
		return t != ""
	case json.Number:
		f, err := t.Float64()
		return err == nil && f != 0
	case int:
		return t != 0
	case int64:
		return t != 0
	case float64:
		return t != 0
	case float32:
		return t != 0
	case []any:
		return len(t) > 0
	case map[string]any:
		return len(t) > 0
	case *registry.OrderedObject:
		return t != nil && t.Len() > 0
	}
	return true
}

// pyStrOrEmpty mirrors str(v or ""): falsy values become "".
func pyStrOrEmpty(v any) string {
	if !pyTruthy(v) {
		return ""
	}
	if s, ok := v.(string); ok {
		return s
	}
	return fmt.Sprintf("%v", v)
}
