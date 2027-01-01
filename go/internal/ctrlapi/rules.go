package ctrlapi

import (
	"encoding/json"
	"errors"
	"net/http"
	"sort"
	"strconv"
	"strings"

	"neko-olmr/go/internal/policy"
	"neko-olmr/go/internal/registry"
)

// pyIntStrict mirrors Python isinstance(x, int) and not isinstance(x, bool).
func pyIntStrict(v any) (int64, bool) {
	if _, isBool := v.(bool); isBool {
		return 0, false
	}
	switch t := v.(type) {
	case json.Number:
		s := string(t)
		if s == "" || strings.ContainsAny(s, ".eE") {
			return 0, false
		}
		n, err := strconv.ParseInt(s, 10, 64)
		return n, err == nil
	case int:
		return int64(t), true
	case int64:
		return t, true
	case int32:
		return int64(t), true
	}
	return 0, false
}

func pyIntCoerce(v any) (int64, bool) {
	if b, ok := v.(bool); ok {
		if b {
			return 1, true
		}
		return 0, true
	}
	return parseIntStrict(v)
}

func pyStrPy(v any) string {
	if v == nil {
		return "None"
	}
	if b, ok := v.(bool); ok {
		if b {
			return "True"
		}
		return "False"
	}
	return pyStrAny(v)
}

func asObjAny(v any) (*registry.OrderedObject, bool) {
	switch t := v.(type) {
	case *registry.OrderedObject:
		if t == nil {
			return nil, false
		}
		return t, true
	case map[string]any:
		o := registry.NewOrderedObject()
		keys := make([]string, 0, len(t))
		for k := range t {
			keys = append(keys, k)
		}
		sort.Strings(keys)
		for _, k := range keys {
			o.Set(k, t[k])
		}
		return o, true
	}
	return nil, false
}

func isNonEmptyObj(v any) bool {
	o, ok := asObjAny(v)
	return ok && o.Len() > 0
}

func pyRound2(v float64) float64 {
	return float64(int64(v*100+0.5*sign(v))) / 100
}

func sign(v float64) float64 {
	if v < 0 {
		return -1
	}
	return 1
}

func normalizeJSONValue(v any) any {
	switch t := v.(type) {
	case []int:
		out := make([]any, 0, len(t))
		for _, x := range t {
			out = append(out, x)
		}
		return out
	case []string:
		out := make([]any, 0, len(t))
		for _, x := range t {
			out = append(out, x)
		}
		return out
	case []any:
		out := make([]any, 0, len(t))
		for _, x := range t {
			out = append(out, normalizeJSONValue(x))
		}
		return out
	case map[string]any:
		o := registry.NewOrderedObject()
		for k, x := range t {
			o.Set(k, normalizeJSONValue(x))
		}
		return o
	}
	return v
}

func orderedPolicyActions(acts []map[string]any) []any {
	out := make([]any, 0, len(acts))
	keyOrder := []string{"kind", "backoff_ms", "event", "wait_ms"}
	for _, act := range acts {
		o := registry.NewOrderedObject()
		for _, k := range keyOrder {
			if v, ok := act[k]; ok {
				o.Set(k, normalizeJSONValue(v))
			}
		}
		rest := make([]string, 0)
		for k := range act {
			found := false
			for _, kk := range keyOrder {
				if k == kk {
					found = true
				}
			}
			if !found {
				rest = append(rest, k)
			}
		}
		sort.Strings(rest)
		for _, k := range rest {
			o.Set(k, normalizeJSONValue(act[k]))
		}
		out = append(out, o)
	}
	return out
}

func orderedDefaultPolicy() *registry.OrderedObject {
	out := registry.NewOrderedObject()
	for _, cls := range policy.ErrorClasses {
		out.Set(cls, orderedPolicyActions(policy.DefaultPolicy[cls]))
	}
	return out
}

type rulePreset struct {
	label string
	hint  string
	retry func() *registry.OrderedObject
}

func baseInstantRetry() *registry.OrderedObject {
	on := registry.NewOrderedObject()
	retryAct := orderedKV("kind", "retry", "wait_ms", 0)
	for _, cls := range []string{"rate_limit", "server", "timeout"} {
		on.Set(cls, []any{retryAct.Clone()})
	}
	return orderedKV(
		"max", -1,
		"ignore_retry_after", true,
		"no_cooldown", true,
		"on", on,
	)
}

func rulePresets() []struct {
	name   string
	preset rulePreset
} {
	return []struct {
		name   string
		preset rulePreset
	}{
		{"instant", rulePreset{
			label: "无限立即重试（0ms）",
			hint:  "429 / 5xx / timeout 由网关立刻重发，不限次数，忽略上游 Retry-After",
			retry: func() *registry.OrderedObject { return baseInstantRetry() },
		}},
		{"hedged", rulePreset{
			label: "对冲重试（并行 2 路 · 错峰 300ms）",
			hint:  "立即重试之上再加一层：每次重发并行两路，先成功者胜，其余取消",
			retry: func() *registry.OrderedObject {
				r := baseInstantRetry()
				r.Set("hedge", orderedKV("n", 2, "delay_ms", 300))
				return r
			},
		}},
		{"accelerate", rulePreset{
			label: "加量提速（替补池：每 320ms 增派 · 最多 4 路）",
			hint:  "每 320ms 增派一个替补，最多 4 路并行；任一成功立即撤销其余；预算 120s / 120 波",
			retry: func() *registry.OrderedObject {
				r := baseInstantRetry()
				r.Set("hedge", orderedKV("n", 4, "delay_ms", 320, "adaptive", false, "max_parallel", 4))
				r.Set("budget", orderedKV("max_wall_s", 120, "max_waves", 120, "max_parallel", 4))
				return r
			},
		}},
		{"backoff", rulePreset{
			label: "指数退避（默认）",
			hint:  "1s → 2s → 4s，最多 3 次；采信上游 Retry-After",
			retry: func() *registry.OrderedObject { return orderedKV("max", 3) },
		}},
		{"off", rulePreset{
			label: "不重试（上游错误直接透传）",
			hint:  "禁用该提供者的网关侧重试",
			retry: func() *registry.OrderedObject { return orderedKV("max", 0) },
		}},
	}
}

func presetByName(name string) (rulePreset, bool) {
	for _, p := range rulePresets() {
		if p.name == name {
			return p.preset, true
		}
	}
	return rulePreset{}, false
}

func presetsObject() *registry.OrderedObject {
	out := registry.NewOrderedObject()
	for _, p := range rulePresets() {
		out.Set(p.name, orderedKV("label", p.preset.label, "hint", p.preset.hint))
	}
	return out
}

func presetOf(retry any) string {
	r, ok := asObjAny(retry)
	if !ok || r == nil || r.Len() == 0 {
		return ""
	}
	if h, ok := asObjAny(r.GetOrNil("hedge")); ok && h != nil {
		if isTruthy(h.GetOrNil("adaptive")) {
			return "accelerate"
		}
		if isTruthy(h) {
			return "hedged"
		}
	}
	m := int64(0)
	if v, has := r.Get("max"); has && isTruthy(v) {
		if n, ok := parseIntStrict(v); ok {
			m = n
		}
	}
	if m < 0 {
		return "instant"
	}
	if m == 0 {
		return "off"
	}
	return "backoff"
}

func validateRetryPayload(raw any) (*registry.OrderedObject, string) {
	if raw == nil {
		return registry.NewOrderedObject(), ""
	}
	retry, ok := asObjAny(raw)
	if !ok {
		return nil, "retry 必须是对象"
	}
	out := registry.NewOrderedObject()
	if v, has := retry.Get("max"); has {
		n, ok := pyIntCoerce(v)
		if !ok {
			return nil, "retry.max 必须是整数"
		}
		if n < -1 {
			return nil, "retry.max 必须 >= -1（-1 表示不限）"
		}
		out.Set("max", n)
	}
	for _, k := range []string{"backoff_cap_ms", "cooldown_cap_s"} {
		if v, has := retry.Get(k); has {
			n, ok := pyIntCoerce(v)
			if !ok {
				return nil, "retry." + k + " 必须是整数"
			}
			if n < 0 {
				return nil, "retry." + k + " 必须 >= 0"
			}
			out.Set(k, n)
		}
	}
	for _, k := range []string{"ignore_retry_after", "no_cooldown"} {
		if v, has := retry.Get(k); has {
			out.Set(k, isTruthy(v))
		}
	}
	if hv, has := retry.Get("hedge"); has && hv != nil {
		h, ok := asObjAny(hv)
		if !ok {
			return nil, "retry.hedge 必须是对象"
		}
		n := int64(0)
		if v := h.GetOrNil("n"); isTruthy(v) {
			nv, ok := pyIntCoerce(v)
			if !ok {
				return nil, "retry.hedge.n / delay_ms 必须是整数"
			}
			n = nv
		}
		d := int64(0)
		if v := h.GetOrNil("delay_ms"); isTruthy(v) {
			dv, ok := pyIntCoerce(v)
			if !ok {
				return nil, "retry.hedge.n / delay_ms 必须是整数"
			}
			d = dv
		}
		if n < 2 || n > 4 {
			return nil, "retry.hedge.n 必须在 2..4"
		}
		if d < 0 {
			return nil, "retry.hedge.delay_ms 必须 >= 0"
		}
		clean := orderedKV("n", n, "delay_ms", d)
		for _, k := range []string{"min_delay_ms", "max_delay_ms", "max_parallel", "escalate_after"} {
			if v, has := h.Get(k); has {
				nv, ok := pyIntCoerce(v)
				if !ok {
					return nil, "retry.hedge." + k + " 必须是整数"
				}
				if nv < 0 {
					return nil, "retry.hedge." + k + " 必须 >= 0"
				}
				clean.Set(k, nv)
			}
		}
		if v, has := h.Get("adaptive"); has {
			clean.Set("adaptive", isTruthy(v))
		}
		out.Set("hedge", clean)
	}
	if bv, has := retry.Get("budget"); has && bv != nil {
		b, ok := asObjAny(bv)
		if !ok {
			return nil, "retry.budget 必须是对象"
		}
		clean := registry.NewOrderedObject()
		for _, k := range []string{"max_wall_s", "max_waves", "max_parallel"} {
			if v, has := b.Get(k); has {
				nv, ok := pyIntCoerce(v)
				if !ok {
					return nil, "retry.budget." + k + " 必须是整数"
				}
				if nv < 0 {
					return nil, "retry.budget." + k + " 必须 >= 0"
				}
				clean.Set(k, nv)
			}
		}
		out.Set("budget", clean)
	}
	if ov, has := retry.Get("on"); has && ov != nil {
		on, ok := asObjAny(ov)
		if !ok {
			return nil, "retry.on 必须是对象"
		}
		validClasses := map[string]bool{}
		for _, c := range policy.ErrorClasses {
			validClasses[c] = true
		}
		validKinds := map[string]bool{
			"retry": true, "next_provider": true, "stop": true,
			"strip_and_retry": true, "blacklist_model": true, "notify": true,
		}
		onOut := registry.NewOrderedObject()
		for _, cls := range on.Keys() {
			if !validClasses[cls] {
				return nil, "未知错误类: " + cls
			}
			arr, ok := on.GetOrNil(cls).([]any)
			if !ok {
				return nil, "retry.on." + cls + " 必须是动作数组"
			}
			cleanActs := make([]any, 0, len(arr))
			for _, rawAct := range arr {
				act, ok := asObjAny(rawAct)
				if !ok {
					return nil, "retry.on." + cls + " 必须是动作数组"
				}
				rawKind := act.GetOrNil("kind")
				kind := pyStrAny(rawKind)
				if !validKinds[kind] {
					return nil, "retry.on." + cls + " 含未知动作: " + pyStrPy(rawKind)
				}
				actOut := act.Clone()
				if kind == "retry" {
					if wv := act.GetOrNil("wait_ms"); wv != nil {
						n, ok := pyIntCoerce(wv)
						if !ok {
							return nil, "wait_ms 必须是整数"
						}
						actOut.Set("wait_ms", n)
					}
				}
				cleanActs = append(cleanActs, actOut)
			}
			onOut.Set(cls, cleanActs)
		}
		out.Set("on", onOut)
	}
	return out, ""
}

func validateLimitsPayload(raw any) (*registry.OrderedObject, string) {
	if raw == nil {
		return registry.NewOrderedObject(), ""
	}
	limits, ok := asObjAny(raw)
	if !ok {
		return nil, "limits 必须是对象"
	}
	out := registry.NewOrderedObject()
	for _, k := range []string{"rpm", "tpm", "concurrency"} {
		if v, has := limits.Get(k); has {
			n, ok := pyIntCoerce(v)
			if !ok {
				return nil, "limits." + k + " 必须是整数"
			}
			if n < 0 {
				return nil, "limits." + k + " 必须 >= 0"
			}
			out.Set(k, n)
		}
	}
	return out, ""
}

func orderedRuleSourcesMap(src map[string]string) *registry.OrderedObject {
	out := registry.NewOrderedObject()
	for _, f := range policy.RuleFields {
		out.Set(f, src[f])
	}
	return out
}

const rulesClientNote = "规则只应在网关侧维护：opencode 的 sensenova provider 已指向本网关、agnes 仅保留直连图像/视频，聊天模型统一经 neko-olmr；客户端自带重试仅作最后兜底（改完 opencode.json 需重启 opencode 生效）。"

func (s *Server) handleRulesGet(w http.ResponseWriter, r *http.Request) {
	data := s.Reg.Data
	global := any(registry.NewOrderedObject())
	if data != nil {
		if cur, ok := data.GetOrNil("policy_global").(*registry.OrderedObject); ok && cur != nil {
			global = cur
		}
	}
	providersOut := registry.NewOrderedObject()
	var provs *registry.OrderedObject
	if data != nil {
		if p, ok := data.GetObj("providers"); ok {
			provs = p
		}
	}
	if provs != nil {
		ids := provs.Keys()
		sort.Strings(ids)
		for _, pid := range ids {
			prov, _ := provs.GetObj(pid)
			if prov == nil {
				continue
			}
			label := pid
			if v := prov.GetOrNil("label"); isTruthy(v) {
				label = pyStrAny(v)
			}
			modelsCount := 0
			var children *registry.OrderedObject
			if m, ok := prov.GetObj("models"); ok && m != nil {
				modelsCount = m.Len()
				children = m
			}
			retry := prov.GetOrNil("retry")
			if _, ok := asObjAny(retry); !ok {
				retry = registry.NewOrderedObject()
			}
			limits := prov.GetOrNil("limits")
			if _, ok := asObjAny(limits); !ok {
				limits = registry.NewOrderedObject()
			}
			notify := prov.GetOrNil("notify")
			if _, ok := asObjAny(notify); !ok {
				notify = registry.NewOrderedObject()
			}
			bp := ""
			if v := prov.GetOrNil("blueprint"); isTruthy(v) {
				bp = pyStrAny(v)
			}
			childOverrides := registry.NewOrderedObject()
			rc, lc := 0, 0
			if children != nil {
				for _, cid := range children.Keys() {
					child, _ := children.GetObj(cid)
					if child == nil {
						continue
					}
					if rv, ok := child.Get("retry"); ok && isNonEmptyObj(rv) {
						rc++
					}
					if lv, ok := child.Get("limits"); ok && isNonEmptyObj(lv) {
						lc++
					}
				}
			}
			childOverrides.Set("retry", rc)
			childOverrides.Set("limits", lc)
			providersOut.Set(pid, orderedKV(
				"id", pid,
				"label", label,
				"models_count", modelsCount,
				"retry", retry,
				"limits", limits,
				"notify", notify,
				"preset", presetOf(retry),
				"blueprint", bp,
				"sources", orderedRuleSourcesMap(policy.RuleSources(global, prov, nil)),
				"child_overrides", childOverrides,
			))
		}
	}
	writeJSON(w, http.StatusOK, orderedKV(
		"ok", true,
		"global", global,
		"defaults", orderedDefaultPolicy(),
		"providers", providersOut,
		"presets", presetsObject(),
		"client_note", rulesClientNote,
	))
}

func (s *Server) handleRulesPost(w http.ResponseWriter, r *http.Request) {
	body, err := readJSONBody(r)
	if err != nil {
		var bad *badJSONError
		if errors.As(err, &bad) {
			writeBadJSON(w, r, bad.msg)
			return
		}
		writeErr(w, http.StatusBadRequest, err.Error())
		return
	}
	if s.Reg.ReadOnly() {
		writeReadOnly(w)
		return
	}
	op := trimStr(body.GetOrNil("op"))
	pid := trimStr(body.GetOrNil("provider"))
	var provs *registry.OrderedObject
	if s.Reg.Data != nil {
		provs, _ = s.Reg.Data.GetObj("providers")
	}
	var prov *registry.OrderedObject
	if provs != nil {
		prov, _ = provs.GetObj(pid)
	}
	if prov == nil {
		shown := pid
		if shown == "" {
			shown = "(空)"
		}
		writeErr(w, http.StatusNotFound, "未知提供者: "+shown)
		return
	}
	switch op {
	case "apply":
		presetName := trimStr(body.GetOrNil("preset"))
		p, ok := presetByName(presetName)
		if !ok {
			shown := presetName
			if shown == "" {
				shown = "(空)"
			}
			writeErr(w, http.StatusBadRequest, "未知预设: "+shown)
			return
		}
		prov.Set("retry", p.retry())
	case "set-provider":
		retryVal, retryHas := body.Get("retry")
		limitsVal, limitsHas := body.Get("limits")
		parsedRetry, msg := validateRetryPayload(retryVal)
		if msg != "" {
			writeErr(w, http.StatusBadRequest, msg)
			return
		}
		parsedLimits, msg := validateLimitsPayload(limitsVal)
		if msg != "" {
			writeErr(w, http.StatusBadRequest, msg)
			return
		}
		if (!retryHas || retryVal == nil) && (!limitsHas || limitsVal == nil) {
			writeErr(w, http.StatusBadRequest, "retry 与 limits 至少给一项")
			return
		}
		if retryHas && retryVal != nil {
			if isNonEmptyObj(parsedRetry) {
				prov.Set("retry", parsedRetry)
			} else {
				prov.Set("retry", registry.NewOrderedObject())
			}
		}
		if limitsHas && limitsVal != nil {
			if isNonEmptyObj(parsedLimits) {
				prov.Set("limits", parsedLimits)
			} else {
				prov.Set("limits", registry.NewOrderedObject())
			}
		}
		prov.Delete("blueprint")
	case "clear-provider":
		prov.Delete("retry")
		prov.Delete("limits")
		prov.Delete("blueprint")
	default:
		shown := op
		if shown == "" {
			shown = "(空)"
		}
		writeErr(w, http.StatusBadRequest, "未知 op: "+shown)
		return
	}
	for _, key := range []string{"retry", "limits"} {
		if children, ok := prov.GetObj("models"); ok && children != nil {
			for _, cid := range children.Keys() {
				if child, ok := children.GetObj(cid); ok && child != nil {
					child.Delete(key)
				}
			}
		}
	}
	if s.Reg.Data != nil {
		if m, ok := s.Reg.Data.GetObj("models"); ok && m != nil {
			for _, mid := range m.Keys() {
				if mc, ok := m.GetObj(mid); ok && mc != nil {
					mc.Delete("retry")
					mc.Delete("limits")
				}
			}
		}
	}
	backup, err := s.Reg.Save()
	if err != nil {
		writeSaveError(w, err)
		return
	}
	writeJSON(w, http.StatusOK, orderedKV(
		"ok", true, "op", op, "provider", pid,
		"preset", presetOf(prov.GetOrNil("retry")), "backup", backup))
}
