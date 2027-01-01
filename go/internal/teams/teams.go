// Package teams ports gateway/teams.py (team resolver: member resolution,
// weight/ctx dual-control scoring, cooling) and the team-editing/health pure
// helpers extracted from gateway.py (_TEAM_EDIT_FIELDS whitelist validation,
// TEAM_HEALTH probe cooldown / cooling view).
//
// Pure logic, no I/O. Team definitions live in registry.data["teams"][id].
//
// Member forms (unknown fields ignored):
//
//	"model:<name>"                       # shorthand
//	"provider:<provider id>"             # resolves provider.default_model
//	{"ref": "model:x", "weight": 1.0, "min_ctx": 0, "ctx_pref": 0}
//
// Score formula (t12 spec-amendment): baseline 8192, negative log clamped 0:
//
//	score = weight * (1 + ctx_pref/100 * max(log2(model_ctx / 8192), 0))
//
// ctx missing or <= 0 -> score 0. Ties pick lexicographically smaller ref.
// Unavailable reasons: no_members / all_filtered / all_cooling.
//
// vram-tier teams dispatch to injected vram_selector(ctx_hint); the selector's
// nvidia-smi side effect stays with the caller (this package does no I/O).
package teams

import (
	"encoding/json"
	"fmt"
	"log"
	"math"
	"strconv"
	"strings"
	"time"

	"neko-olmr/go/internal/registry"
)

// CtxBase is the ctx preference reference baseline: no ctx boost below it.
const CtxBase = 8192

// DefaultMaxChain is the chain-level retry cap when a team omits max_chain.
const DefaultMaxChain = 2

// SelectMember unavailable reasons.
const (
	NoMembers   = "no_members"
	AllFiltered = "all_filtered"
	AllCooling  = "all_cooling"
)

// VramTier is the team kind with its own selector (t16 T1 VRAM tiering).
const VramTier = "vram-tier"

// TeamProbeCooldown mirrors TEAM_PROBE_COOLDOWN (seconds) in gateway.py: a
// failed probe sets TEAM_HEALTH[model] = now + 300.0; success deletes it.
const TeamProbeCooldown = 300.0

// TeamEditFields mirrors _TEAM_EDIT_FIELDS: edit-field whitelist types.
// Sorted keys are used verbatim in validation error strings.
var TeamEditFields = map[string]string{
	"ctx_min":     "int",
	"ctx_pref":    "int",
	"ctx_range":   "list",
	"passthrough": "bool",
	"retry":       "dict",
	"limits":      "dict",
	"weight":      "int|float",
	"notes":       "str",
}

var teamEditFieldOrder = []string{
	"ctx_min", "ctx_pref", "ctx_range", "limits", "notes", "passthrough", "retry", "weight",
}

// Member is the normalized member parsed from a raw team member entry.
type Member struct {
	Ref     string
	Weight  float64
	MinCtx  int
	CtxPref float64
}

// Selected is the member selection output: {"ref","model","provider","score","ctx"}.
// Provider is "" when the model's owning provider cannot be resolved (Python None).
type Selected struct {
	Ref      string
	Model    string
	Provider string
	Score    float64
	Ctx      int
}

// CooldownLimits is the Python limits object protocol used by teams._cooling:
// callable pending_cooldown_s(provider) -> >0 when cooling.
type CooldownLimits interface {
	PendingCooldownS(provider string) float64
}

// ---- team object (read-only views) ----------------------------------------

func defaultPassthrough(kind any) bool {
	s, ok := kind.(string)
	return !(ok && s == "gp")
}

func maxChain(team *registry.OrderedObject) int {
	if team == nil {
		return DefaultMaxChain
	}
	if v, ok := team.Get("max_chain"); ok {
		if n, ok2 := strictInt(v); ok2 && n >= 1 {
			return n
		}
	}
	if rv, ok := team.Get("retry"); ok && pyTruthy(rv) {
		if obj, ok := rv.(*registry.OrderedObject); ok && obj != nil {
			if v, ok := obj.Get("max_chain"); ok {
				if n, ok2 := strictInt(v); ok2 && n >= 1 {
					return n
				}
			}
		} else if m, ok := rv.(map[string]any); ok {
			if v, ok := m["max_chain"]; ok {
				if n, ok2 := strictInt(v); ok2 && n >= 1 {
					return n
				}
			}
		}
	}
	return DefaultMaxChain
}

// NormalizeTeam mirrors normalize_team: copy team preserving fields, filling
// defaults (kind/id/name/passthrough/max_chain/members; members not expanded).
func NormalizeTeam(team *registry.OrderedObject, teamID string) *registry.OrderedObject {
	var out *registry.OrderedObject
	if team == nil {
		out = registry.NewOrderedObject()
	} else {
		out = team.Clone()
	}
	kind := any("policy")
	if v, ok := out.Get("kind"); ok && pyTruthy(v) {
		kind = v
	}
	out.Set("kind", kind)
	if !pyTruthy(out.GetOrNil("id")) {
		out.Set("id", teamID)
	}
	if !pyTruthy(out.GetOrNil("name")) {
		out.Set("name", teamID)
	}
	if _, ok := out.Get("passthrough"); !ok {
		out.Set("passthrough", defaultPassthrough(kind))
	}
	out.Set("max_chain", maxChain(out))
	if mv, ok := out.Get("members"); !ok || !isList(mv) {
		out.Set("members", []any{})
	}
	return out
}

// teamsOf mirrors _teams_of: registry may be *registry.Registry or
// *registry.OrderedObject (data). Returns nil when absent/non-object.
func teamsOf(reg any) *registry.OrderedObject {
	data := regData(reg)
	if data == nil {
		return nil
	}
	teams, ok := data.GetObj("teams")
	if !ok || teams == nil {
		return nil
	}
	return teams
}

func regData(reg any) *registry.OrderedObject {
	switch t := reg.(type) {
	case *registry.Registry:
		if t == nil {
			return nil
		}
		return t.Data
	case *registry.OrderedObject:
		return t
	}
	return nil
}

// GetTeam mirrors get_team: normalized team by id; missing/non-object -> nil.
func GetTeam(reg any, teamID string) *registry.OrderedObject {
	teams := teamsOf(reg)
	if teams == nil {
		return nil
	}
	v, ok := teams.Get(teamID)
	if !ok {
		return nil
	}
	obj, ok := v.(*registry.OrderedObject)
	if !ok || obj == nil {
		return nil
	}
	return NormalizeTeam(obj, teamID)
}

// ListTeams mirrors list_teams: {team_id: normalized team} preserving
// registry order (values are *registry.OrderedObject).
func ListTeams(reg any) *registry.OrderedObject {
	out := registry.NewOrderedObject()
	teams := teamsOf(reg)
	if teams == nil {
		return out
	}
	for _, tid := range teams.Keys() {
		v, _ := teams.Get(tid)
		obj, ok := v.(*registry.OrderedObject)
		if !ok || obj == nil {
			continue
		}
		out.Set(tid, NormalizeTeam(obj, tid))
	}
	return out
}

// PassthroughTeams mirrors passthrough_teams: teams whose passthrough is
// exactly True (preserves order).
func PassthroughTeams(reg any) *registry.OrderedObject {
	out := registry.NewOrderedObject()
	all := ListTeams(reg)
	for _, tid := range all.Keys() {
		v, _ := all.Get(tid)
		team, ok := v.(*registry.OrderedObject)
		if !ok || team == nil {
			continue
		}
		pv, ok := team.Get("passthrough")
		if b, ok2 := pv.(bool); ok && ok2 && b {
			out.Set(tid, team)
		}
	}
	return out
}

// ---- member resolution -----------------------------------------------------

func parseMember(raw any) (Member, bool) {
	var fields *registry.OrderedObject
	if s, ok := raw.(string); ok {
		fields = registry.NewOrderedObject()
		fields.Set("ref", s)
	} else if obj, ok := raw.(*registry.OrderedObject); ok && obj != nil {
		fields = obj
	} else {
		return Member{}, false
	}
	ref := ""
	if v, ok := fields.Get("ref"); ok {
		if s, ok2 := v.(string); ok2 && s != "" {
			ref = s
		}
	}
	if ref == "" {
		return Member{}, false
	}
	return Member{
		Ref:     ref,
		Weight:  rFloat(fields.GetOrNil("weight"), 1.0),
		MinCtx:  maxInt(rInt(fields.GetOrNil("min_ctx"), 0), 0),
		CtxPref: rFloat(fields.GetOrNil("ctx_pref"), 0.0),
	}, true
}

func providerOfModel(reg any, name string) string {
	data := regData(reg)
	if data == nil {
		return ""
	}
	providers, ok := data.GetObj("providers")
	if !ok || providers == nil {
		return ""
	}
	for _, pid := range providers.Keys() {
		v, _ := providers.Get(pid)
		provider, ok := v.(*registry.OrderedObject)
		if !ok || provider == nil {
			continue
		}
		models, ok := provider.GetObj("models")
		if !ok || models == nil {
			continue
		}
		if _, exists := models.Get(name); exists {
			return pid
		}
	}
	return ""
}

type resolvedMember struct {
	Model    string
	Provider string
	Ctx      int
}

func resolveMember(reg any, m Member) (resolvedMember, bool) {
	idx := strings.Index(m.Ref, ":")
	if idx < 0 {
		return resolvedMember{}, false
	}
	kind := m.Ref[:idx]
	name := m.Ref[idx+1:]
	if name == "" {
		return resolvedMember{}, false
	}
	switch kind {
	case "model":
		cfg := cfgOfModel(reg, name)
		if cfg == nil {
			return resolvedMember{}, false
		}
		return resolvedMember{
			Model:    name,
			Provider: providerOfModel(reg, name),
			Ctx:      rInt(cfg.GetOrNil("ctx"), 0),
		}, true
	case "provider":
		data := regData(reg)
		if data == nil {
			return resolvedMember{}, false
		}
		providers, ok := data.GetObj("providers")
		if !ok || providers == nil {
			return resolvedMember{}, false
		}
		pv, _ := providers.Get(name)
		provider, ok := pv.(*registry.OrderedObject)
		if !ok || provider == nil {
			return resolvedMember{}, false
		}
		modelV, _ := provider.Get("default_model")
		model, ok := modelV.(string)
		if !ok || model == "" {
			return resolvedMember{}, false
		}
		models, ok := provider.GetObj("models")
		if !ok || models == nil {
			return resolvedMember{}, false
		}
		if _, exists := models.Get(model); !exists {
			return resolvedMember{}, false
		}
		cfg := cfgOfModel(reg, model)
		if cfg == nil {
			return resolvedMember{}, false
		}
		return resolvedMember{
			Model:    model,
			Provider: name,
			Ctx:      rInt(cfg.GetOrNil("ctx"), 0),
		}, true
	}
	return resolvedMember{}, false
}

// cfgOfModel mirrors _cfg_of_model: Registry resolves via ResolveModel (v1/v2
// merge); plain OrderedObject data falls back to data.models.
func cfgOfModel(reg any, name string) *registry.OrderedObject {
	if r, ok := reg.(*registry.Registry); ok && r != nil {
		cfg, err := r.ResolveModel(name)
		if err == nil && cfg != nil {
			return cfg
		}
		return nil
	}
	if obj, ok := reg.(*registry.OrderedObject); ok && obj != nil {
		models, ok := obj.GetObj("models")
		if !ok || models == nil {
			return nil
		}
		if v, ok := models.Get(name); ok {
			if cfg, ok := v.(*registry.OrderedObject); ok {
				return cfg
			}
		}
	}
	return nil
}

func score(m Member, ctx int) float64 {
	if ctx <= 0 {
		return 0.0
	}
	boost := 0.0
	if ctx > CtxBase {
		boost = math.Log2(float64(ctx) / CtxBase)
	}
	return m.Weight * (1.0 + m.CtxPref/100.0*boost)
}

func cooling(model string, provider string, health map[string]float64, limits CooldownLimits, now float64) bool {
	if health != nil {
		if deadline, ok := health[model]; ok && now < deadline {
			return true
		}
	}
	if limits != nil && provider != "" {
		if limits.PendingCooldownS(provider) > 0 {
			return true
		}
	}
	return false
}

// CtxRangeOf mirrors ctx_range_of: (lo, hi); hi == 0 means no upper bound;
// malformed/missing -> (0, 0).
func CtxRangeOf(team *registry.OrderedObject) (int, int) {
	if team == nil {
		return 0, 0
	}
	raw := team.GetOrNil("ctx_range")
	var items []any
	switch t := raw.(type) {
	case []any:
		items = t
	case []int:
		if len(t) == 2 {
			items = []any{t[0], t[1]}
		}
	default:
		return 0, 0
	}
	if len(items) != 2 {
		return 0, 0
	}
	lo := maxInt(rInt(items[0], 0), 0)
	hi := maxInt(rInt(items[1], 0), 0)
	if hi != 0 && hi < lo {
		lo, hi = hi, lo
	}
	return lo, hi
}

// Now returns the clock used by SelectMember/SelectForKind when now == nil and
// the recommended clock for RecordProbe/CoolingView (seconds since Unix epoch;
// replaces Python time.monotonic() so all TEAM_HEALTH math shares one epoch).
func Now() float64 {
	return float64(time.Now().UnixNano()) / 1e9
}

// SelectMember mirrors select_member: ctx filter -> score -> cooling filter ->
// pick best. Returns (member, "") or (nil, reason). now == nil uses wall clock
// (callers with TEAM_HEALTH cooldown should pass the same clock they store).
func SelectMember(team *registry.OrderedObject, reg any, ctxHint int, health map[string]float64, limits CooldownLimits, now *float64) (*Selected, string) {
	nowVal := 0.0
	if now != nil {
		nowVal = *now
	} else {
		nowVal = Now()
	}
	var rawMembers []any
	if team != nil {
		if list, ok := team.GetOrNil("members").([]any); ok {
			rawMembers = list
		}
	}
	if len(rawMembers) == 0 {
		return nil, NoMembers
	}
	requiredHint := maxInt(ctxHint, 0)
	rangeLo, rangeHi := CtxRangeOf(team)
	var parsed []Selected
	var preRange []Selected
	anyCtxOK := false
	for _, raw := range rawMembers {
		member, ok := parseMember(raw)
		if !ok {
			continue
		}
		resolved, ok := resolveMember(reg, member)
		if !ok {
			continue
		}
		ctx := resolved.Ctx
		required := requiredHint
		if member.MinCtx > required {
			required = member.MinCtx
		}
		if ctx < required {
			continue
		}
		anyCtxOK = true
		entry := Selected{
			Ref:      member.Ref,
			Model:    resolved.Model,
			Provider: resolved.Provider,
			Score:    score(member, ctx),
			Ctx:      ctx,
		}
		preRange = append(preRange, entry)
		if rangeLo != 0 && ctx < rangeLo {
			continue
		}
		parsed = append(parsed, entry)
	}
	// lower bound is hard, but fall back with warning if it empties the team
	if len(parsed) == 0 && len(preRange) > 0 {
		log.Printf("ctx_range 下界 %d 过滤后无成员，回退忽略区间（团队配置可能过严）", rangeLo)
		parsed = append([]Selected(nil), preRange...)
	}
	// upper bound is soft: use in-range members if any, else ignore upper bound
	pool := parsed
	if rangeHi != 0 {
		var inRange []Selected
		for _, m := range parsed {
			if m.Ctx <= rangeHi {
				inRange = append(inRange, m)
			}
		}
		if len(inRange) > 0 {
			pool = inRange
		}
	}
	var candidates []Selected
	for _, m := range pool {
		if cooling(m.Model, m.Provider, health, limits, nowVal) {
			continue
		}
		candidates = append(candidates, m)
	}
	if anyCtxOK && len(candidates) == 0 {
		return nil, AllCooling
	}
	if len(candidates) == 0 {
		return nil, AllFiltered
	}
	best := candidates[0]
	for _, c := range candidates[1:] {
		if c.Score > best.Score || (c.Score == best.Score && c.Ref < best.Ref) {
			best = c
		}
	}
	b := best
	return &b, ""
}

// SelectForKind mirrors select_for_kind: dispatch by team kind (t16).
// vram-tier uses vramSelector(ctx_hint) -> tier model name; nil selector or
// missing tier/model -> (nil, no_members). Other kinds delegate to SelectMember.
func SelectForKind(team *registry.OrderedObject, reg any, ctxHint int, health map[string]float64, limits CooldownLimits, now *float64, vramSelector func(int) string) (*Selected, string) {
	kind := ""
	if team != nil {
		if v, ok := team.Get("kind"); ok && pyTruthy(v) {
			if s, ok := v.(string); ok {
				kind = s
			}
		}
	}
	if kind != VramTier {
		return SelectMember(team, reg, ctxHint, health, limits, now)
	}
	if vramSelector == nil {
		return nil, NoMembers
	}
	tier := vramSelector(ctxHint)
	if tier == "" {
		return nil, NoMembers
	}
	cfg := cfgOfModel(reg, tier)
	if cfg == nil {
		return nil, NoMembers
	}
	return &Selected{
		Ref:      "model:" + tier,
		Model:    tier,
		Provider: providerOfModel(reg, tier),
		Score:    0.0,
		Ctx:      rInt(cfg.GetOrNil("ctx"), 0),
	}, ""
}

// ---- team edit whitelist / health (from gateway.py) ------------------------

// ValidateTeamCfg mirrors gateway.py _validate_team_cfg: validate editable
// team fields against _TEAM_EDIT_FIELDS and return normalized field dict.
// Returns *registry.ValueError with the exact Chinese error strings.
func ValidateTeamCfg(raw any) (map[string]any, error) {
	var obj *registry.OrderedObject
	switch t := raw.(type) {
	case *registry.OrderedObject:
		if t == nil {
			return nil, &registry.ValueError{Msg: "cfg 须为对象"}
		}
		obj = t
	case map[string]any:
		if t == nil {
			return nil, &registry.ValueError{Msg: "cfg 须为对象"}
		}
		obj = registry.NewOrderedObject()
		for _, k := range sortedMapKeys(t) {
			obj.Set(k, t[k])
		}
	default:
		return nil, &registry.ValueError{Msg: "cfg 须为对象"}
	}
	out := map[string]any{}
	for _, key := range obj.Keys() {
		value := obj.GetOrNil(key)
		if _, ok := TeamEditFields[key]; !ok {
			return nil, &registry.ValueError{Msg: fmt.Sprintf("字段 %s 不可编辑（白名单：%s）", key, strings.Join(teamEditFieldOrder, ", "))}
		}
		switch key {
		case "ctx_min", "ctx_pref":
			if floatNonFinite(value) {
				return nil, &registry.ValueError{Msg: fmt.Sprintf("%s 须为有限数值", key)}
			}
			n, ok := numericToInt(value)
			if !ok || n < 0 {
				return nil, &registry.ValueError{Msg: fmt.Sprintf("%s 须为非负整数", key)}
			}
			out[key] = n
		case "ctx_range":
			items, ok := asPair(value)
			if !ok || len(items) != 2 {
				return nil, &registry.ValueError{Msg: "ctx_range 须为 [lo, hi] 两元素数组（hi=0 表示无上界）"}
			}
			pair := make([]int, 0, 2)
			for _, v := range items {
				if floatNonFinite(v) {
					return nil, &registry.ValueError{Msg: "ctx_range 元素须为有限数值"}
				}
				n, ok := numericToInt(v)
				if !ok || n < 0 {
					return nil, &registry.ValueError{Msg: "ctx_range 元素须为非负整数"}
				}
				pair = append(pair, n)
			}
			lo, hi := pair[0], pair[1]
			if hi != 0 && hi < lo {
				return nil, &registry.ValueError{Msg: "ctx_range 上界须不小于下界（或为 0 表示无上界）"}
			}
			out[key] = []any{lo, hi}
		case "passthrough":
			b, ok := value.(bool)
			if !ok {
				return nil, &registry.ValueError{Msg: "passthrough 须为布尔"}
			}
			out[key] = b
		case "weight":
			if floatNonFinite(value) {
				return nil, &registry.ValueError{Msg: "weight 须为有限数值"}
			}
			f, ok := numericToFloat(value)
			if !ok || math.IsInf(f, 0) || math.IsNaN(f) || f <= 0 {
				return nil, &registry.ValueError{Msg: "weight 须为正数"}
			}
			out[key] = f
		case "retry", "limits":
			cloned, ok := objectClone(value)
			if !ok {
				return nil, &registry.ValueError{Msg: fmt.Sprintf("%s 须为对象", key)}
			}
			out[key] = cloned
		default: // notes
			out[key] = pyStr(value)
		}
	}
	if len(out) == 0 {
		return nil, &registry.ValueError{Msg: "cfg 无可写字段"}
	}
	return out, nil
}

// CoolingView mirrors the cooling dict of ui_teams_view:
// {model: round(deadline - now, 1)} for active deadlines (deadline > now).
func CoolingView(health map[string]float64, now float64) map[string]float64 {
	out := make(map[string]float64)
	for model, deadline := range health {
		if deadline > now {
			out[model] = math.RoundToEven((deadline-now)*10) / 10
		}
	}
	return out
}

// RecordProbe mirrors the TEAM_HEALTH update in gateway.py ui probe:
// success clears the model; failure sets cooldown until now + TeamProbeCooldown.
func RecordProbe(health map[string]float64, model string, ok bool, now float64) {
	if ok {
		delete(health, model)
		return
	}
	health[model] = now + TeamProbeCooldown
}

// ---- coercion helpers ------------------------------------------------------

func rFloat(value any, def float64) float64 {
	switch t := value.(type) {
	case bool, nil:
		return def
	case float64:
		return t
	case float32:
		return float64(t)
	case int:
		return float64(t)
	case int64:
		return float64(t)
	case int32:
		return float64(t)
	case json.Number:
		if f, err := t.Float64(); err == nil {
			return f
		}
		return def
	case string:
		f, err := strconv.ParseFloat(strings.TrimSpace(t), 64)
		if err != nil {
			return def
		}
		return f
	}
	return def
}

func rInt(value any, def int) int {
	switch t := value.(type) {
	case bool, nil:
		return def
	case int:
		return t
	case int64:
		return int(t)
	case int32:
		return int(t)
	case float64:
		return int(t)
	case float32:
		return int(t)
	case json.Number:
		if n, err := t.Int64(); err == nil {
			return int(n)
		}
		if f, err := t.Float64(); err == nil {
			return int(f)
		}
		return def
	case string:
		n, err := strconv.Atoi(strings.TrimSpace(t))
		if err != nil {
			return def
		}
		return n
	}
	return def
}

// strictInt mirrors Python isinstance(value, int) and not bool for JSON
// decoded values (json.Number without "." / exponent parses as Int64).
func strictInt(v any) (int, bool) {
	switch t := v.(type) {
	case int:
		return t, true
	case int64:
		return int(t), true
	case int32:
		return int(t), true
	case json.Number:
		if n, err := t.Int64(); err == nil {
			return int(n), true
		}
		return 0, false
	}
	return 0, false
}

func isList(v any) bool {
	switch v.(type) {
	case []any:
		return true
	}
	return false
}

func floatNonFinite(v any) bool {
	switch t := v.(type) {
	case float64:
		return math.IsNaN(t) || math.IsInf(t, 0)
	case float32:
		f := float64(t)
		return math.IsNaN(f) || math.IsInf(f, 0)
	}
	return false
}

// numericToInt accepts Python int/float (not bool) and json.Number.
func numericToInt(v any) (int, bool) {
	switch t := v.(type) {
	case bool, nil, string:
		return 0, false
	case int:
		return t, true
	case int64:
		return int(t), true
	case int32:
		return int(t), true
	case float64:
		if math.IsNaN(t) || math.IsInf(t, 0) {
			return 0, false
		}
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
	}
	return 0, false
}

func numericToFloat(v any) (float64, bool) {
	switch t := v.(type) {
	case bool, nil, string:
		return 0, false
	case int:
		return float64(t), true
	case int64:
		return float64(t), true
	case int32:
		return float64(t), true
	case float64:
		return t, true
	case float32:
		return float64(t), true
	case json.Number:
		f, err := t.Float64()
		if err != nil {
			return 0, false
		}
		return f, true
	}
	return 0, false
}

func asPair(v any) ([]any, bool) {
	switch t := v.(type) {
	case []any:
		return t, true
	case []int:
		out := make([]any, len(t))
		for i, n := range t {
			out[i] = n
		}
		return out, true
	}
	return nil, false
}

func objectClone(v any) (any, bool) {
	switch t := v.(type) {
	case *registry.OrderedObject:
		if t == nil {
			return nil, false
		}
		return t.Clone(), true
	case map[string]any:
		if t == nil {
			return nil, false
		}
		cp := make(map[string]any, len(t))
		for k, val := range t {
			cp[k] = val
		}
		return cp, true
	}
	return nil, false
}

func sortedMapKeys(m map[string]any) []string {
	keys := make([]string, 0, len(m))
	for k := range m {
		keys = append(keys, k)
	}
	for i := 1; i < len(keys); i++ {
		for j := i; j > 0 && keys[j] < keys[j-1]; j-- {
			keys[j], keys[j-1] = keys[j-1], keys[j]
		}
	}
	return keys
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

func pyStr(v any) string {
	switch t := v.(type) {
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
	return fmt.Sprintf("%v", v)
}

func maxInt(a, b int) int {
	if a > b {
		return a
	}
	return b
}
