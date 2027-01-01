// scope.go ports gateway/gp_scope.py: /GP/ mirror API scope, canonical <->
// member translation, GP model cards and the /GP prefix rewrite middleware.
package gp

import (
	"context"
	"fmt"
	"net/http"
	"sort"
	"strings"

	"neko-olmr/go/internal/registry"
	"neko-olmr/go/internal/teams"
)

// GPPrefix is the /GP path prefix (mirrors _GP_PREFIX).
const GPPrefix = "/GP"

type gpScopeKey struct{}

// WithGP marks ctx as being in /GP/ scope (replaces ContextVar.set(True)).
func WithGP(ctx context.Context) context.Context {
	return context.WithValue(ctx, gpScopeKey{}, true)
}

// IsGP reports whether ctx is /GP/ scoped (mirrors is_gp / GP_SCOPE.get()).
func IsGP(ctx context.Context) bool {
	if ctx == nil {
		return false
	}
	v, _ := ctx.Value(gpScopeKey{}).(bool)
	return v
}

// canonOf mirrors _canon_of: model name -> (canonical, had GP/ prefix).
func canonOf(model any) (string, bool) {
	m := ""
	if s, ok := model.(string); ok {
		m = strings.TrimSpace(s)
	} else if model != nil {
		m = strings.TrimSpace(modelString(model))
	}
	if strings.HasPrefix(m, "GP/") {
		return strings.TrimSpace(m[3:]), true
	}
	return m, false
}

func modelString(model any) string {
	if s, ok := model.(string); ok {
		return s
	}
	return fmt.Sprintf("%v", model)
}

// Translate mirrors translate: resolve a model name in GP scope to a team
// member model. Returns (memberModel, errMsg); at most one is non-empty.
//
//	GP/<canon>: non-gp team -> "GP 模型不存在: GP/<canon>"; gp team with no
//	usable member -> "GP 模型 <canon> 无可用成员（<reason>）"; else member.
//	bare name matching a gp team id -> selects member; otherwise ("", "")
//	(pass through to global resolution).
//	model nil -> ("", "") (default model).
//	health: probe cooldown (model -> deadline monotonic) passed to selection.
func Translate(reg any, model any, ctxHint int, health map[string]float64) (string, string) {
	if model == nil {
		return "", ""
	}
	canon, prefixed := canonOf(model)
	if canon == "" {
		if prefixed {
			return "", fmt.Sprintf("GP 模型不存在: %s", modelString(model))
		}
		return "", ""
	}
	team := teams.GetTeam(reg, canon)
	kind := ""
	if team != nil {
		kv, _ := team.Get("kind")
		kind, _ = kv.(string)
	}
	if team == nil || kind != "gp" {
		if prefixed {
			return "", "GP 模型不存在: GP/" + canon
		}
		return "", ""
	}
	member, reason := teams.SelectMember(team, reg, ctxHint, health, nil, nil)
	if member == nil {
		return "", fmt.Sprintf("GP 模型 %s 无可用成员（%s）", canon, reason)
	}
	return member.Model, ""
}

// CanonicalNames mirrors canonical_names: all kind=gp team ids, ascending.
func CanonicalNames(reg any) []string {
	out := make([]string, 0)
	all := teams.ListTeams(reg)
	for _, tid := range all.Keys() {
		v, _ := all.Get(tid)
		team, ok := v.(*registry.OrderedObject)
		if !ok || team == nil {
			continue
		}
		kv, _ := team.Get("kind")
		if kind, _ := kv.(string); kind == "gp" {
			out = append(out, tid)
		}
	}
	sort.Strings(out)
	return out
}

// MemberNames mirrors _member_names: dedup member names in order, stripping
// the type prefix before the first ":" (ref.split(":", 1)[-1]).
func MemberNames(team *registry.OrderedObject) []string {
	out := make([]string, 0)
	if team == nil {
		return out
	}
	list, _ := team.GetOrNil("members").([]any)
	for _, raw := range list {
		var refVal any = raw
		if obj, ok := raw.(*registry.OrderedObject); ok {
			if obj == nil {
				continue
			}
			refVal = obj.GetOrNil("ref")
		}
		ref, ok := refVal.(string)
		if !ok || ref == "" {
			continue
		}
		name := ref
		if idx := strings.Index(ref, ":"); idx >= 0 {
			name = ref[idx+1:]
		}
		if name == "" {
			continue
		}
		seen := false
		for _, existing := range out {
			if existing == name {
				seen = true
				break
			}
		}
		if !seen {
			out = append(out, name)
		}
	}
	return out
}

// modelCfgGet returns field from a model cfg (OrderedObject or map).
func modelCfgGet(cfg any, field string) (any, bool) {
	switch t := cfg.(type) {
	case *registry.OrderedObject:
		if t == nil {
			return nil, false
		}
		return t.Get(field)
	case map[string]any:
		if t == nil {
			return nil, false
		}
		v, ok := t[field]
		return v, ok
	}
	return nil, false
}

func modelsLookup(models any, name string) any {
	switch t := models.(type) {
	case *registry.OrderedObject:
		if t == nil {
			return nil
		}
		return t.GetOrNil(name)
	case map[string]any:
		if t == nil {
			return nil
		}
		return t[name]
	}
	return nil
}

func cardFor(models any, canon string, team *registry.OrderedObject, ownedBy string) *registry.OrderedObject {
	names := MemberNames(team)
	maxCtx := 0
	vision := false
	for _, n := range names {
		cfg := modelsLookup(models, n)
		if ctxVal, ok := modelCfgGet(cfg, "ctx"); ok && gpTruthy(ctxVal) {
			c := gpRInt(ctxVal, 0)
			if c > maxCtx {
				maxCtx = c
			}
		}
		if mm, ok := modelCfgGet(cfg, "mmproj"); ok && gpTruthy(mm) {
			vision = true
		}
		if kv, ok := modelCfgGet(cfg, "kind"); ok {
			if ks, ok := kv.(string); ok && ks == "vision" {
				vision = true
			}
		}
	}
	card := registry.NewOrderedObject()
	card.Set("id", "GP/"+canon)
	card.Set("object", "model")
	card.Set("created", 0)
	card.Set("owned_by", ownedBy)
	ctxLen := maxCtx
	if ctxLen == 0 {
		ctxLen = 32768
	}
	card.Set("context_length", ctxLen)
	caps := []string{"completion", "chat"}
	if vision {
		caps = append(caps, "vision")
	}
	card.Set("capabilities", caps)
	meta := registry.NewOrderedObject()
	meta.Set("kind", "gp")
	meta.Set("members", len(names))
	card.Set("meta", meta)
	return card
}

// ModelCards mirrors model_cards: one card per kind=gp team, id = "GP/<canonical>",
// sorted by canonical; ctx = max member ctx; vision when any member has
// mmproj or kind == "vision".
func ModelCards(reg any, models any, ownedBy string) []*registry.OrderedObject {
	all := teams.ListTeams(reg)
	keys := make([]string, 0, all.Len())
	for _, k := range all.Keys() {
		keys = append(keys, k)
	}
	sort.Strings(keys)
	cards := make([]*registry.OrderedObject, 0)
	for _, canon := range keys {
		v, _ := all.Get(canon)
		team, ok := v.(*registry.OrderedObject)
		if !ok || team == nil {
			continue
		}
		kv, _ := team.Get("kind")
		if kind, _ := kv.(string); kind != "gp" {
			continue
		}
		cards = append(cards, cardFor(models, canon, team, ownedBy))
	}
	return cards
}

// NamedTeam is a (team id, team view) pair (Python tuple[str, dict]).
type NamedTeam struct {
	ID   string
	Team *registry.OrderedObject
}

// PassthroughTeams mirrors passthrough_teams: kind=gp and truthy passthrough,
// ascending by team id.
func PassthroughTeams(reg any) []NamedTeam {
	all := teams.ListTeams(reg)
	keys := make([]string, 0, all.Len())
	for _, k := range all.Keys() {
		keys = append(keys, k)
	}
	sort.Strings(keys)
	out := make([]NamedTeam, 0)
	for _, tid := range keys {
		v, _ := all.Get(tid)
		team, ok := v.(*registry.OrderedObject)
		if !ok || team == nil {
			continue
		}
		kv, _ := team.Get("kind")
		kind, _ := kv.(string)
		if kind == "gp" && gpTruthy(team.GetOrNil("passthrough")) {
			out = append(out, NamedTeam{ID: tid, Team: team})
		}
	}
	return out
}

// PassthroughAliasCards mirrors passthrough_alias_cards: cards only for
// passthrough=True gp teams (default false -> empty list).
func PassthroughAliasCards(reg any, models any, ownedBy string) []*registry.OrderedObject {
	pts := PassthroughTeams(reg)
	cards := make([]*registry.OrderedObject, 0, len(pts))
	for _, pt := range pts {
		cards = append(cards, cardFor(models, pt.ID, pt.Team, ownedBy))
	}
	return cards
}

// ScopePath applies the pure path rules of the /GP middleware:
//
//	path == "/GP"        -> redirect=true (307 to /GP/v1/models)
//	path starts "/GP/"   -> rewritten = path[len("/GP"):], scoped=true
//	otherwise            -> unchanged, scoped=false, redirect=false
func ScopePath(path string) (rewritten string, scoped bool, redirect bool) {
	if path == GPPrefix {
		return path, false, true
	}
	if strings.HasPrefix(path, GPPrefix+"/") {
		return path[len(GPPrefix):], true, false
	}
	return path, false, false
}

type gpScopeHandler struct {
	next http.Handler
}

func (h *gpScopeHandler) ServeHTTP(w http.ResponseWriter, r *http.Request) {
	rewritten, scoped, redirect := ScopePath(r.URL.Path)
	if redirect {
		w.Header().Set("Location", "/GP/v1/models")
		w.Header().Set("Content-Length", "0")
		w.WriteHeader(http.StatusTemporaryRedirect)
		return
	}
	if !scoped {
		h.next.ServeHTTP(w, r)
		return
	}
	r2 := r.Clone(WithGP(r.Context()))
	r2.URL.Path = rewritten
	if r.URL.RawPath != "" {
		if strings.HasPrefix(r.URL.RawPath, GPPrefix+"/") {
			r2.URL.RawPath = r.URL.RawPath[len(GPPrefix):]
		}
	}
	h.next.ServeHTTP(w, r2)
}

// Install wraps app with the /GP prefix rewrite layer (port of gp_scope.install
// as stdlib net/http middleware). Idempotent: an already wrapped app is
// returned unchanged.
func Install(app http.Handler) http.Handler {
	if app == nil {
		return nil
	}
	if _, ok := app.(*gpScopeHandler); ok {
		return app
	}
	return &gpScopeHandler{next: app}
}
