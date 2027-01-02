// Package blueprints ports the blueprint/preset section of gateway.py:
// builtin blueprints, RULE_PRESETS, spec validation and user blueprint store.
package blueprints

import (
	"encoding/json"
	"strconv"
	"strings"
	"time"
	"unicode"

	"neko-olmr/go/internal/bluegraph"
	"neko-olmr/go/internal/configapi"
	"neko-olmr/go/internal/registry"
)

// ErrorClasses lists the 8 gateway error classes.
var ErrorClasses = configapi.ErrorClasses

// ActionKinds lists the 6 action kinds.
var ActionKinds = configapi.ActionKinds

var hedgePresetRetry = func() *registry.OrderedObject {
	o := registry.NewOrderedObject()
	o.Set("n", 2)
	o.Set("delay_ms", 300)
	return o
}()

// PresetDef holds a RULE_PRESETS entry.
type PresetDef struct {
	Label string
	Hint  string
	Retry *registry.OrderedObject
}

func instantRetry() *registry.OrderedObject {
	retryOn := registry.NewOrderedObject()
	act := func() []any {
		a := registry.NewOrderedObject()
		a.Set("kind", "retry")
		a.Set("wait_ms", 0)
		return []any{a}
	}
	for _, cls := range []string{"rate_limit", "server", "timeout"} {
		retryOn.Set(cls, act())
	}
	o := registry.NewOrderedObject()
	o.Set("max", -1)
	o.Set("ignore_retry_after", true)
	o.Set("no_cooldown", true)
	o.Set("on", retryOn)
	return o
}

func hedgeRetry(n, delay int, adaptive bool, maxParallel int, withAdaptive bool) *registry.OrderedObject {
	o := instantRetry()
	h := registry.NewOrderedObject()
	h.Set("n", n)
	h.Set("delay_ms", delay)
	if withAdaptive {
		h.Set("adaptive", adaptive)
	}
	if maxParallel > 0 {
		h.Set("max_parallel", maxParallel)
	}
	o.Set("hedge", h)
	return o
}

func accelerateRetry() *registry.OrderedObject {
	o := instantRetry()
	h := registry.NewOrderedObject()
	h.Set("n", 4)
	h.Set("delay_ms", 320)
	h.Set("adaptive", false)
	h.Set("max_parallel", 4)
	o.Set("hedge", h)
	b := registry.NewOrderedObject()
	b.Set("max_wall_s", 120)
	b.Set("max_waves", 120)
	b.Set("max_parallel", 4)
	o.Set("budget", b)
	return o
}

// Presets returns the 5 preset definitions (ordered: instant, hedged, accelerate, backoff, off).
func Presets() []struct {
	Key string
	Def PresetDef
} {
	backoff := registry.NewOrderedObject()
	backoff.Set("max", 3)
	off := registry.NewOrderedObject()
	off.Set("max", 0)
	return []struct {
		Key string
		Def PresetDef
	}{
		{"instant", PresetDef{"无限立即重试（0ms）", "429 / 5xx / timeout 由网关立刻重发，不限次数，忽略上游 Retry-After", instantRetry()}},
		{"hedged", PresetDef{"对冲重试（并行 2 路 · 错峰 300ms）", "立即重试之上再加一层：每次重发并行两路，先成功者胜，其余取消", hedgeRetry(2, 300, false, 0, false)}},
		{"accelerate", PresetDef{"加量提速（替补池：每 320ms 增派 · 最多 4 路）", "每 320ms 增派一个替补，最多 4 路并行；任一成功立即撤销其余；预算 120s / 120 波", accelerateRetry()}},
		{"backoff", PresetDef{"指数退避（默认）", "1s → 2s → 4s，最多 3 次；采信上游 Retry-After", backoff}},
		{"off", PresetDef{"不重试（上游错误直接透传）", "禁用该提供者的网关侧重试", off}},
	}
}

// PresetOf mirrors _preset_of(retry).
func PresetOf(retry any) string {
	obj, ok := bluegraph.AsObj(retry)
	if !ok || obj.Len() == 0 {
		return ""
	}
	if h, ok := bluegraph.AsObj(obj.GetOrNil("hedge")); ok && bluegraph.Truthy(h.GetOrNil("adaptive")) {
		return "accelerate"
	}
	if bluegraph.Truthy(obj.GetOrNil("hedge")) {
		return "hedged"
	}
	if v, has := obj.Get("max"); has && v != nil {
		if n, ok := pyInt(v); ok {
			if n < 0 {
				return "instant"
			}
			if n == 0 {
				return "off"
			}
		}
	}
	return "backoff"
}

// Builtin blueprint records (label, hint, retry, limits).
type builtinDef struct {
	Label  string
	Hint   string
	Retry  func() *registry.OrderedObject
	Limits func() *registry.OrderedObject
}

var builtinOrder = []string{"instant", "accelerate", "hedged", "backoff", "cost-saver", "strict"}

func builtins() map[string]builtinDef {
	return map[string]builtinDef{
		"instant":    {"立即重试", "429/5xx/timeout 立即重发，不限次数", instantRetry, func() *registry.OrderedObject { return registry.NewOrderedObject() }},
		"accelerate": {"加量提速", "每 320ms 增派替补，最多 4 路 · 预算 120s", accelerateRetry, func() *registry.OrderedObject { return registry.NewOrderedObject() }},
		"hedged":     {"固定对冲", "并行 2 路错峰 300ms，先成功者胜", func() *registry.OrderedObject { return hedgeRetry(2, 300, false, 0, false) }, func() *registry.OrderedObject { return registry.NewOrderedObject() }},
		"backoff": {"指数退避", "1s→2s→4s，最多 3 次，采信 Retry-After", func() *registry.OrderedObject {
			o := registry.NewOrderedObject()
			o.Set("max", 3)
			return o
		}, func() *registry.OrderedObject { return registry.NewOrderedObject() }},
		"cost-saver": {"省额度", "不重试；rpm 60 / 并发 2", func() *registry.OrderedObject {
			o := registry.NewOrderedObject()
			o.Set("max", 0)
			return o
		}, func() *registry.OrderedObject {
			o := registry.NewOrderedObject()
			o.Set("rpm", 60)
			o.Set("concurrency", 2)
			return o
		}},
		"strict": {"严格串行", "不重试不并发，错误原样返回", func() *registry.OrderedObject {
			o := registry.NewOrderedObject()
			o.Set("max", 0)
			return o
		}, func() *registry.OrderedObject {
			o := registry.NewOrderedObject()
			o.Set("concurrency", 1)
			return o
		}},
	}
}

// BuiltinIDs returns the builtin blueprint ids in order.
func BuiltinIDs() []string { return append([]string{}, builtinOrder...) }

// BuiltinSpec returns the spec for a builtin id (nil if unknown).
func BuiltinSpec(id string) *registry.OrderedObject {
	b, ok := builtins()[id]
	if !ok {
		return nil
	}
	spec := registry.NewOrderedObject()
	spec.Set("label", b.Label)
	spec.Set("hint", b.Hint)
	spec.Set("retry", b.Retry())
	spec.Set("limits", b.Limits())
	spec.Set("notify", registry.NewOrderedObject())
	return spec
}

// PresetOwner maps preset kind -> unique builtin owner id.
func PresetOwner() map[string]string {
	owners := map[string]string{}
	ambiguous := map[string]bool{}
	bs := builtins()
	for _, id := range builtinOrder {
		b := bs[id]
		p := PresetOf(b.Retry())
		if p == "" {
			continue
		}
		if _, exists := owners[p]; exists {
			ambiguous[p] = true
		} else {
			owners[p] = id
		}
	}
	for p := range ambiguous {
		delete(owners, p)
	}
	return owners
}

func pyInt(v any) (int64, bool) {
	switch t := v.(type) {
	case bool:
		if t {
			return 1, true
		}
		return 0, true
	case json.Number:
		if i, err := strconv.ParseInt(string(t), 10, 64); err == nil {
			return i, true
		}
		f, err := t.Float64()
		if err != nil {
			return 0, false
		}
		return int64(f), true
	case float64:
		return int64(t), true
	case int:
		return int64(t), true
	case int64:
		return t, true
	case string:
		i, err := strconv.ParseInt(strings.TrimSpace(t), 10, 64)
		return i, err == nil
	}
	return 0, false
}

func deepCopy(v any) any {
	switch t := v.(type) {
	case *registry.OrderedObject:
		o := registry.NewOrderedObject()
		for _, k := range t.Keys() {
			o.Set(k, deepCopy(t.GetOrNil(k)))
		}
		return o
	case []any:
		out := make([]any, len(t))
		for i := range t {
			out[i] = deepCopy(t[i])
		}
		return out
	case map[string]any:
		o, _ := bluegraph.AsObj(t)
		return deepCopy(o)
	}
	return v
}

// ValidateRetry validates a retry payload and returns the cleaned object.
func ValidateRetry(raw any) (*registry.OrderedObject, string) {
	if raw == nil {
		return registry.NewOrderedObject(), ""
	}
	obj, ok := bluegraph.AsObj(raw)
	if !ok {
		return nil, "retry 必须是对象"
	}
	out := registry.NewOrderedObject()
	if v, has := obj.Get("max"); has {
		n, ok := pyInt(v)
		if !ok {
			return nil, "retry.max 必须是整数"
		}
		if n < -1 {
			return nil, "retry.max 必须 >= -1（-1 表示不限）"
		}
		out.Set("max", n)
	}
	for _, key := range []string{"backoff_cap_ms", "cooldown_cap_s"} {
		if v, has := obj.Get(key); has {
			n, ok := pyInt(v)
			if !ok {
				return nil, "retry." + key + " 必须是整数"
			}
			if n < 0 {
				return nil, "retry." + key + " 必须 >= 0"
			}
			out.Set(key, n)
		}
	}
	for _, key := range []string{"ignore_retry_after", "no_cooldown"} {
		if v, has := obj.Get(key); has {
			out.Set(key, bluegraph.Truthy(v))
		}
	}
	if v, has := obj.Get("hedge"); has && v != nil {
		h, ok := bluegraph.AsObj(v)
		if !ok {
			return nil, "retry.hedge 必须是对象"
		}
		ho := registry.NewOrderedObject()
		n := int64(0)
		if hv, hasN := h.Get("n"); hasN {
			pv, ok := pyInt(hv)
			if !ok {
				return nil, "retry.hedge.n 必须是整数"
			}
			n = pv
		}
		if n < 2 || n > 4 {
			return nil, "retry.hedge.n 必须在 2..4"
		}
		ho.Set("n", n)
		d := int64(0)
		if dv, hasD := h.Get("delay_ms"); hasD {
			pv, ok := pyInt(dv)
			if !ok {
				return nil, "retry.hedge.delay_ms 必须是整数"
			}
			d = pv
		}
		if d < 0 {
			return nil, "retry.hedge.delay_ms 必须 >= 0"
		}
		ho.Set("delay_ms", d)
		for _, key := range []string{"min_delay_ms", "max_delay_ms", "max_parallel", "escalate_after"} {
			if hv, hasK := h.Get(key); hasK {
				pv, ok := pyInt(hv)
				if !ok {
					return nil, "retry.hedge." + key + " 必须是整数"
				}
				if pv < 0 {
					return nil, "retry.hedge." + key + " 必须 >= 0"
				}
				ho.Set(key, pv)
			}
		}
		if av, hasA := h.Get("adaptive"); hasA {
			ho.Set("adaptive", bluegraph.Truthy(av))
		}
		out.Set("hedge", ho)
	}
	if v, has := obj.Get("budget"); has && v != nil {
		bo, ok := bluegraph.AsObj(v)
		if !ok {
			return nil, "retry.budget 必须是对象"
		}
		oo := registry.NewOrderedObject()
		for _, key := range []string{"max_wall_s", "max_waves", "max_parallel"} {
			if bv, hasK := bo.Get(key); hasK {
				pv, ok := pyInt(bv)
				if !ok {
					return nil, "retry.budget." + key + " 必须是整数"
				}
				if pv < 0 {
					return nil, "retry.budget." + key + " 必须 >= 0"
				}
				oo.Set(key, pv)
			}
		}
		out.Set("budget", oo)
	}
	if v, has := obj.Get("on"); has && v != nil {
		on, ok := bluegraph.AsObj(v)
		if !ok {
			return nil, "retry.on 必须是对象"
		}
		oo := registry.NewOrderedObject()
		for _, cls := range on.Keys() {
			known := false
			for _, ec := range ErrorClasses {
				if ec == cls {
					known = true
					break
				}
			}
			if !known {
				return nil, "未知错误类: " + cls
			}
			actsRaw := on.GetOrNil(cls)
			actsList, ok := actsRaw.([]any)
			if !ok {
				return nil, "retry.on." + cls + " 必须是动作数组"
			}
			cleanActs := make([]any, 0, len(actsList))
			for _, aRaw := range actsList {
				a, ok := bluegraph.AsObj(aRaw)
				if !ok {
					return nil, "retry.on." + cls + " 必须是动作数组"
				}
				kind, _ := a.GetString("kind")
				kind = strings.TrimSpace(kind)
				knownAct := false
				for _, k := range ActionKinds {
					if k == kind {
						knownAct = true
						break
					}
				}
				if !knownAct {
					return nil, "retry.on." + cls + " 含未知动作: " + kind
				}
				ca := registry.NewOrderedObject()
				ca.Set("kind", kind)
				if kind == "retry" {
					if wv, hasW := a.Get("wait_ms"); hasW {
						pv, ok := pyInt(wv)
						if !ok {
							return nil, "wait_ms 必须是整数"
						}
						ca.Set("wait_ms", pv)
					}
				}
				cleanActs = append(cleanActs, ca)
			}
			oo.Set(cls, cleanActs)
		}
		out.Set("on", oo)
	}
	return out, ""
}

// ValidateLimits validates a limits payload.
func ValidateLimits(raw any) (*registry.OrderedObject, string) {
	if raw == nil {
		return registry.NewOrderedObject(), ""
	}
	obj, ok := bluegraph.AsObj(raw)
	if !ok {
		return nil, "limits 必须是对象"
	}
	out := registry.NewOrderedObject()
	for _, key := range []string{"rpm", "tpm", "concurrency"} {
		if v, has := obj.Get(key); has {
			n, ok := pyInt(v)
			if !ok {
				return nil, "limits." + key + " 必须是整数"
			}
			if n < 0 {
				return nil, "limits." + key + " 必须 >= 0"
			}
			out.Set(key, n)
		}
	}
	return out, ""
}

func validateCtxRange(raw any) ([]any, string) {
	list, ok := raw.([]any)
	if !ok || len(list) != 2 {
		return nil, "ctx_range 须为 [lo, hi]"
	}
	for _, v := range list {
		if _, isBool := v.(bool); isBool {
			return nil, "ctx_range 元素必须是整数"
		}
		if _, isNum := v.(json.Number); !isNum {
			switch v.(type) {
			case float64, int, int64:
			default:
				return nil, "ctx_range 元素必须是整数"
			}
		}
	}
	lo, _ := pyInt(list[0])
	hi, _ := pyInt(list[1])
	if lo < 0 || hi < 0 || (hi != 0 && hi < lo) {
		return nil, "ctx_range 须非负且 hi >= lo（或 hi=0）"
	}
	return []any{lo, hi}, ""
}

func validateNotify(raw any) (*registry.OrderedObject, string) {
	obj, ok := bluegraph.AsObj(raw)
	if !ok {
		return nil, "notify 必须是对象"
	}
	out := registry.NewOrderedObject()
	if v, has := obj.Get("events"); has && v != nil {
		list, ok := v.([]any)
		if !ok {
			return nil, "notify.events 必须是字符串数组"
		}
		events := make([]any, 0, len(list))
		for _, e := range list {
			s, ok := e.(string)
			if !ok {
				return nil, "notify.events 必须是字符串数组"
			}
			events = append(events, s)
		}
		out.Set("events", events)
	}
	if v, has := obj.Get("webhook"); has && v != nil {
		s, ok := v.(string)
		if !ok {
			return nil, "notify.webhook 必须是字符串"
		}
		out.Set("webhook", strings.TrimSpace(s))
	}
	return out, ""
}

// ValidateSpec mirrors _validate_blueprint_spec.
func ValidateSpec(raw any) (*registry.OrderedObject, string) {
	obj, ok := bluegraph.AsObj(raw)
	if !ok {
		return nil, "spec 必须是对象"
	}
	out := registry.NewOrderedObject()
	if g := obj.GetOrNil("graph"); g != nil {
		clean, errMsg := bluegraph.ValidateGraph(g)
		if errMsg != "" || clean == nil {
			if errMsg == "" {
				errMsg = "graph 非法"
			}
			return nil, "graph: " + errMsg
		}
		compiled, cerr := bluegraph.CompileGraph(clean)
		if cerr != "" || compiled == nil {
			if cerr == "" {
				cerr = "graph 编译失败"
			}
			return nil, "graph: " + cerr
		}
		out.Set("graph", clean)
		out.Set("retry", compiled.GetOrNil("retry"))
		if lv, hasL := obj.Get("limits"); hasL {
			if _, isObj := bluegraph.AsObj(lv); isObj {
				lim, lerr := ValidateLimits(lv)
				if lerr != "" {
					return nil, lerr
				}
				out.Set("limits", lim)
			} else {
				out.Set("limits", compiled.GetOrNil("limits"))
			}
		} else {
			out.Set("limits", compiled.GetOrNil("limits"))
		}
		if nv, hasN := obj.Get("notify"); hasN && nv != nil {
			if _, isObj := bluegraph.AsObj(nv); isObj {
				cleanN, _ := validateNotify(nv)
				if cleanN != nil {
					out.Set("notify", cleanN)
				} else {
					out.Set("notify", nv)
				}
			} else if cn, ok := compiled.GetOrNil("notify").(*registry.OrderedObject); ok && cn.Len() > 0 {
				out.Set("notify", cn)
			}
		} else if cn, ok := compiled.GetOrNil("notify").(*registry.OrderedObject); ok && cn.Len() > 0 {
			out.Set("notify", cn)
		}
	} else {
		r, errMsg := ValidateRetry(obj.GetOrNil("retry"))
		if errMsg != "" {
			return nil, "retry: " + errMsg
		}
		l, lerr := ValidateLimits(obj.GetOrNil("limits"))
		if lerr != "" {
			return nil, "limits: " + lerr
		}
		out.Set("retry", r)
		out.Set("limits", l)
		if v, has := obj.Get("notify"); has && v != nil {
			n, nerr := validateNotify(v)
			if nerr != "" {
				return nil, nerr
			}
			out.Set("notify", n)
		}
	}
	if v, has := obj.Get("ctx_range"); has && v != nil {
		rng, rerr := validateCtxRange(v)
		if rerr != "" {
			return nil, rerr
		}
		out.Set("ctx_range", rng)
	}
	return out, ""
}

// Slug mirrors _slug.
func Slug(text string) string {
	var b strings.Builder
	for _, ch := range text {
		if unicode.IsLetter(ch) || unicode.IsDigit(ch) {
			b.WriteRune(unicode.ToLower(ch))
		} else {
			b.WriteByte('-')
		}
	}
	s := b.String()
	for strings.Contains(s, "--") {
		s = strings.ReplaceAll(s, "--", "-")
	}
	s = strings.Trim(s, "-")
	rs := []rune(s)
	if len(rs) > 48 {
		rs = rs[:48]
	}
	s = string(rs)
	if s == "" {
		return "blueprint"
	}
	return s
}

// Store returns the ordered map of user blueprints from registry data.
func Store(reg *registry.Registry) *registry.OrderedObject {
	if reg == nil || reg.Data == nil {
		return registry.NewOrderedObject()
	}
	v := reg.Data.GetOrNil("blueprints")
	if m, ok := v.(*registry.OrderedObject); ok && m != nil {
		return m
	}
	// Missing/non-object -> create and attach empty store.
	store := registry.NewOrderedObject()
	reg.Data.Set("blueprints", store)
	return store
}

// Bindings computes blueprint -> applied targets from providers/teams.
func Bindings(reg *registry.Registry) map[string][]any {
	out := map[string][]any{}
	if reg == nil || reg.Data == nil {
		return out
	}
	owners := PresetOwner()
	add := func(kind, id, bid string) {
		item := registry.NewOrderedObject()
		item.Set("kind", kind)
		item.Set("id", id)
		out[bid] = append(out[bid], item)
	}
	scan := func(kind string, coll *registry.OrderedObject) {
		if coll == nil {
			return
		}
		for _, id := range coll.Keys() {
			ent, ok := bluegraph.AsObj(coll.GetOrNil(id))
			if !ok {
				continue
			}
			bp := ""
			if s, ok := ent.GetString("blueprint"); ok && strings.TrimSpace(s) != "" {
				bp = strings.TrimSpace(s)
			} else if r, ok := bluegraph.AsObj(ent.GetOrNil("retry")); ok && r.Len() > 0 {
				if owner, exists := owners[PresetOf(r)]; exists {
					bp = owner
				}
			}
			if bp != "" {
				add(kind, id, bp)
			}
		}
	}
	if provs, ok := reg.Data.GetObj("providers"); ok {
		scan("provider", provs)
	}
	if teamsObj, ok := reg.Data.GetObj("teams"); ok {
		scan("team", teamsObj)
	}
	return out
}

// View builds the view object for a blueprint.
func View(reg *registry.Registry, bid string, spec *registry.OrderedObject, builtin bool) *registry.OrderedObject {
	label, _ := spec.GetString("label")
	if label == "" {
		label = bid
	}
	hint, _ := spec.GetString("hint")
	o := registry.NewOrderedObject()
	o.Set("id", bid)
	o.Set("label", label)
	o.Set("hint", hint)
	o.Set("builtin", builtin)
	r, _ := bluegraph.AsObj(spec.GetOrNil("retry"))
	if r == nil {
		r = registry.NewOrderedObject()
	}
	o.Set("retry", r)
	l, _ := bluegraph.AsObj(spec.GetOrNil("limits"))
	if l == nil {
		l = registry.NewOrderedObject()
	}
	o.Set("limits", l)
	n, _ := bluegraph.AsObj(spec.GetOrNil("notify"))
	if n == nil {
		n = registry.NewOrderedObject()
	}
	o.Set("notify", n)
	if rng, ok := spec.GetSlice("ctx_range"); ok && len(rng) == 2 {
		o.Set("ctx_range", rng)
	} else {
		o.Set("ctx_range", []any{0, 0})
	}
	o.Set("preset", PresetOf(r))
	g := spec.GetOrNil("graph")
	if g == nil {
		o.Set("graph", nil)
	} else {
		o.Set("graph", g)
	}
	binds := Bindings(reg)[bid]
	if binds == nil {
		binds = []any{}
	}
	o.Set("applied_to", binds)
	return o
}

// All returns the blueprint list views (builtin first, then user store).
func All(reg *registry.Registry) []any {
	bs := builtins()
	out := make([]any, 0, len(bs)+4)
	for _, id := range builtinOrder {
		out = append(out, View(reg, id, BuiltinSpec(id), true))
	}
	store := Store(reg)
	for _, id := range store.Keys() {
		if _, isBuiltin := bs[id]; isBuiltin {
			continue
		}
		spec, ok := bluegraph.AsObj(store.GetOrNil(id))
		if !ok {
			continue
		}
		out = append(out, View(reg, id, spec, false))
	}
	return out
}

// PresetsView returns the {blueprints, presets, preset_graphs} payload.
func PresetsView(reg *registry.Registry) *registry.OrderedObject {
	presets := registry.NewOrderedObject()
	graphs := registry.NewOrderedObject()
	for _, item := range Presets() {
		p := registry.NewOrderedObject()
		p.Set("label", item.Def.Label)
		p.Set("hint", item.Def.Hint)
		presets.Set(item.Key, p)
		graphs.Set(item.Key, bluegraph.PresetGraph(item.Key))
	}
	out := registry.NewOrderedObject()
	out.Set("blueprints", All(reg))
	out.Set("presets", presets)
	out.Set("preset_graphs", graphs)
	return out
}

// NowISO returns UTC ISO-8601 with microseconds and Z suffix.
func NowISO() string {
	return time.Now().UTC().Format("2006-01-02T15:04:05.000000Z")
}

// lookupSpec finds a blueprint spec by id from user store or builtins.
func lookupSpec(reg *registry.Registry, bpID string) *registry.OrderedObject {
	if s, ok := bluegraph.AsObj(Store(reg).GetOrNil(bpID)); ok {
		return s
	}
	return BuiltinSpec(bpID)
}

// ApplyResult carries the response fields for save/delete/apply ops.
type ApplyResult struct {
	OK      bool
	Status  int
	Error   string
	Payload *registry.OrderedObject
}

func errResult(status int, msg string) ApplyResult {
	return ApplyResult{OK: false, Status: status, Error: msg}
}

// Save saves a user blueprint. Returns the result and whether persistence is needed.
func Save(reg *registry.Registry, body *registry.OrderedObject) (ApplyResult, bool) {
	name := strings.TrimSpace(strOf(body.GetOrNil("name")))
	idRaw := body.GetOrNil("id")
	bid := Slug(strOf(idRaw))
	if strOf(idRaw) == "" {
		bid = Slug(name)
	}
	if name == "" {
		return errResult(400, "蓝图需要名称"), false
	}
	if _, isBuiltin := builtins()[bid]; isBuiltin {
		return errResult(400, bid+" 是内置蓝图；请用新 id 另存（例如 "+bid+"-copy）"), false
	}
	spec, verr := ValidateSpec(body.GetOrNil("spec"))
	if verr != "" {
		return errResult(400, verr), false
	}
	record := registry.NewOrderedObject()
	record.Set("label", name)
	record.Set("hint", strings.TrimSpace(strOf(body.GetOrNil("hint"))))
	record.Set("retry", spec.GetOrNil("retry"))
	record.Set("limits", spec.GetOrNil("limits"))
	if n := spec.GetOrNil("notify"); n != nil {
		record.Set("notify", n)
	} else {
		record.Set("notify", registry.NewOrderedObject())
	}
	if r := spec.GetOrNil("ctx_range"); r != nil {
		record.Set("ctx_range", r)
	} else {
		record.Set("ctx_range", []any{0, 0})
	}
	if g := spec.GetOrNil("graph"); g != nil {
		record.Set("graph", g)
	} else {
		record.Set("graph", nil)
	}
	record.Set("updated_at", NowISO())
	Store(reg).Set(bid, record)
	out := registry.NewOrderedObject()
	out.Set("ok", true)
	out.Set("op", "save")
	out.Set("id", bid)
	bpView := View(reg, bid, record, false)
	bpView.Delete("applied_to")
	out.Set("blueprint", bpView)
	return ApplyResult{OK: true, Status: 200, Payload: out}, true
}

// Delete removes a user blueprint.
func Delete(reg *registry.Registry, body *registry.OrderedObject) (ApplyResult, bool) {
	bid := strOf(body.GetOrNil("id"))
	if _, isBuiltin := builtins()[bid]; isBuiltin {
		return errResult(400, "内置蓝图不可删除"), false
	}
	store := Store(reg)
	if _, has := store.Get(bid); !has {
		return errResult(404, "蓝图 "+bid+" 不存在"), false
	}
	store.Delete(bid)
	out := registry.NewOrderedObject()
	out.Set("ok", true)
	out.Set("op", "delete")
	out.Set("id", bid)
	return ApplyResult{OK: true, Status: 200, Payload: out}, true
}

func strOf(v any) string {
	switch t := v.(type) {
	case nil:
		return ""
	case string:
		return t
	case json.Number:
		return string(t)
	case bool:
		if t {
			return "True"
		}
		return "False"
	default:
		return ""
	}
}

// ApplyProvider applies a blueprint to a provider and its models.
func ApplyProvider(reg *registry.Registry, body *registry.OrderedObject) (ApplyResult, bool) {
	bpID := strOf(body.GetOrNil("blueprint"))
	spec := lookupSpec(reg, bpID)
	if spec == nil {
		return errResult(404, "蓝图 "+bpID+" 不存在"), false
	}
	target := strOf(body.GetOrNil("name"))
	providers, _ := reg.Data.GetObj("providers")
	if providers == nil {
		providers = registry.NewOrderedObject()
	}
	prov, ok := bluegraph.AsObj(providers.GetOrNil(target))
	if !ok {
		return errResult(404, "提供者 "+target+" 不存在"), false
	}
	for _, key := range []string{"retry", "limits", "notify"} {
		if sv, has := spec.Get(key); has && bluegraph.Truthy(sv) {
			prov.Set(key, deepCopy(sv))
		} else {
			prov.Delete(key)
		}
	}
	// Clear same keys on provider children and mirror entries.
	clearChildren := func(child *registry.OrderedObject) {
		if child == nil {
			return
		}
		for _, key := range []string{"retry", "limits", "notify"} {
			if _, has := spec.Get(key); has {
				child.Delete(key)
			}
		}
	}
	if models, ok := bluegraph.AsObj(prov.GetOrNil("models")); ok && models != nil {
		mirrors, _ := bluegraph.AsObj(reg.Models())
		for _, mname := range models.Keys() {
			child, ok := bluegraph.AsObj(models.GetOrNil(mname))
			if !ok {
				continue
			}
			clearChildren(child)
			if mirrors != nil {
				if mchild, ok := bluegraph.AsObj(mirrors.GetOrNil(mname)); ok {
					clearChildren(mchild)
				}
			}
		}
	}
	prov.Set("blueprint", bpID)
	out := registry.NewOrderedObject()
	out.Set("ok", true)
	out.Set("op", "apply-provider")
	out.Set("blueprint", bpID)
	out.Set("applied_to", "provider:"+target)
	return ApplyResult{OK: true, Status: 200, Payload: out}, true
}

// ApplyTeam applies a blueprint to a team.
func ApplyTeam(reg *registry.Registry, body *registry.OrderedObject) (ApplyResult, bool) {
	bpID := strOf(body.GetOrNil("blueprint"))
	spec := lookupSpec(reg, bpID)
	if spec == nil {
		return errResult(404, "蓝图 "+bpID+" 不存在"), false
	}
	target := strOf(body.GetOrNil("name"))
	teamsObj, _ := reg.Data.GetObj("teams")
	if teamsObj == nil {
		teamsObj = registry.NewOrderedObject()
	}
	team, ok := bluegraph.AsObj(teamsObj.GetOrNil(target))
	if !ok {
		return errResult(404, "团组 "+target+" 不存在"), false
	}
	for _, key := range []string{"retry", "limits"} {
		if sv, has := spec.Get(key); has && bluegraph.Truthy(sv) {
			team.Set(key, deepCopy(sv))
		} else {
			team.Delete(key)
		}
	}
	if rng, ok := spec.GetSlice("ctx_range"); ok && len(rng) == 2 {
		lo, _ := pyInt(rng[0])
		hi, _ := pyInt(rng[1])
		if lo != 0 || hi != 0 {
			team.Set("ctx_range", deepCopy(rng))
		}
	}
	team.Set("blueprint", bpID)
	out := registry.NewOrderedObject()
	out.Set("ok", true)
	out.Set("op", "apply-team")
	out.Set("blueprint", bpID)
	out.Set("applied_to", "team:"+target)
	return ApplyResult{OK: true, Status: 200, Payload: out}, true
}
