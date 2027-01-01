// Package gp ports gateway/gp.py (GP auto-grouping: propose / apply / refresh /
// manual protection) and gateway/gp_scope.py (/GP/ mirror API scope).
//
// Pure logic, no I/O (the ASGI prefix middleware is ported as stdlib
// net/http middleware in scope.go; request-scoped GP_SCOPE contextvar is a
// context.Context value).
//
// Normalization rules (normalize_name):
//   - canonical_model_id, when non-empty, wins (cross-provider merge).
//   - otherwise: take last path segment after "/", lowercase, "_" -> "-",
//     repeatedly strip variant suffixes -flash/-lite/-preview/-latest/-alpha/
//     -beta/-it; capability names like -pro/-omni are kept; if stripping
//     empties the name, fall back to the normalized base.
//
// Members use teams.py syntax {"ref": "model:<name>"}. Only model: refs are
// proposed. Manual protection: teams[canonical]["manual"] is True and non-gp
// teams with the same id are skipped by apply/refresh.
package gp

import (
	"encoding/json"
	"sort"
	"strconv"
	"strings"

	"neko-olmr/go/internal/registry"
)

// GPKind is the team kind written by auto-grouping.
const GPKind = "gp"

// QualifierSuffixes mirrors QUALIFIER_SUFFIXES (variant tails stripped during
// normalization; capability names like pro/omni intentionally kept).
var QualifierSuffixes = []string{
	"flash",
	"lite",
	"preview",
	"latest",
	"alpha",
	"beta",
	"it",
}

// DefaultModelOwner mirrors the default owned_by param of model_cards /
// passthrough_alias_cards.
const DefaultModelOwner = "neko-olmr/gp"

// NormalizeName mirrors normalize_name: model name -> family stem key.
// The returned value is always non-empty unless name is empty.
func NormalizeName(name string) string {
	base := strings.TrimSpace(name)
	if idx := strings.LastIndex(base, "/"); idx >= 0 {
		base = base[idx+1:]
	}
	base = strings.ReplaceAll(strings.ToLower(base), "_", "-")
	stem := base
	changed := true
	for changed {
		changed = false
		for _, suffix := range QualifierSuffixes {
			tail := "-" + suffix
			if strings.HasSuffix(stem, tail) && len(stem) > len(tail) {
				stem = strings.TrimRight(stem[:len(stem)-len(tail)], "-")
				changed = true
			}
		}
	}
	if stem != "" {
		return stem
	}
	return base
}

// CanonicalOf mirrors canonical_of: canonical_model_id preferred (non-empty
// trimmed string), else NormalizeName(name). cfg may be nil.
func CanonicalOf(name string, cfg *registry.OrderedObject) string {
	if cfg != nil {
		if raw, ok := cfg.Get("canonical_model_id"); ok {
			if s, ok2 := raw.(string); ok2 && strings.TrimSpace(s) != "" {
				return strings.TrimSpace(s)
			}
		}
	}
	return NormalizeName(name)
}

func providersView(reg any) *registry.OrderedObject {
	switch t := reg.(type) {
	case *registry.Registry:
		if t == nil {
			return nil
		}
		return t.ProvidersView()
	case *registry.OrderedObject:
		if t == nil {
			return nil
		}
		if providers, ok := t.GetObj("providers"); ok && providers != nil {
			return providers
		}
		return nil
	}
	return nil
}

// Propose mirrors propose: aggregate online models into
// {canonical: [sorted member model names...]}.
func Propose(reg any) map[string][]string {
	groups := make(map[string][]string)
	view := providersView(reg)
	if view == nil {
		return groups
	}
	for _, pid := range view.Keys() {
		pv, _ := view.Get(pid)
		provider, ok := pv.(*registry.OrderedObject)
		if !ok || provider == nil {
			continue
		}
		children, ok := provider.GetObj("models")
		if !ok || children == nil {
			continue
		}
		for _, name := range children.Keys() {
			if name == "" {
				continue
			}
			cv, _ := children.Get(name)
			var cfg *registry.OrderedObject
			if obj, ok := cv.(*registry.OrderedObject); ok {
				cfg = obj
			}
			canonical := CanonicalOf(name, cfg)
			members := groups[canonical]
			found := false
			for _, m := range members {
				if m == name {
					found = true
					break
				}
			}
			if !found {
				groups[canonical] = append(members, name)
			}
		}
	}
	for canonical := range groups {
		sort.Strings(groups[canonical])
	}
	return groups
}

// ProposeOrdered is Propose with canonical keys sorted in an OrderedObject
// (values are []string), preserving Python's sorted-key output order for JSON.
func ProposeOrdered(reg any) *registry.OrderedObject {
	groups := Propose(reg)
	keys := make([]string, 0, len(groups))
	for k := range groups {
		keys = append(keys, k)
	}
	sort.Strings(keys)
	out := registry.NewOrderedObject()
	for _, k := range keys {
		out.Set(k, groups[k])
	}
	return out
}

// teamsContainer mirrors gp._teams: returns data["teams"], creating it when
// absent/non-object; returns nil when registry data is unavailable.
func teamsContainer(reg any) *registry.OrderedObject {
	var data *registry.OrderedObject
	switch t := reg.(type) {
	case *registry.Registry:
		if t != nil {
			data = t.Data
		}
	case *registry.OrderedObject:
		data = t
	}
	if data == nil {
		return nil
	}
	teamsObj, ok := data.GetObj("teams")
	if !ok || teamsObj == nil {
		teamsObj = registry.NewOrderedObject()
		data.Set("teams", teamsObj)
	}
	return teamsObj
}

// memberRefs mirrors _member_refs: team members -> ref strings.
func memberRefs(team *registry.OrderedObject) []string {
	refs := make([]string, 0)
	if team == nil {
		return refs
	}
	list, ok := team.GetOrNil("members").([]any)
	if !ok {
		return refs
	}
	for _, raw := range list {
		switch m := raw.(type) {
		case string:
			refs = append(refs, m)
		case *registry.OrderedObject:
			if m == nil {
				continue
			}
			if rv, ok := m.Get("ref"); ok {
				if s, ok := rv.(string); ok {
					refs = append(refs, s)
				}
			}
		}
	}
	return refs
}

func sameMembers(team *registry.OrderedObject, names []string) bool {
	refs := memberRefs(team)
	if len(refs) != len(names) {
		return false
	}
	for i, name := range names {
		if refs[i] != "model:"+name {
			return false
		}
	}
	return true
}

// IsProtected mirrors is_protected: manual:true or a non-gp team with the
// same id (user-owned, e.g. a policy shell).
func IsProtected(reg any, canonical string) bool {
	container := teamsContainer(reg)
	if container == nil {
		return false
	}
	v, ok := container.Get(canonical)
	if !ok {
		return false
	}
	team, ok := v.(*registry.OrderedObject)
	if !ok || team == nil {
		return false
	}
	if mv, ok := team.Get("manual"); ok {
		if b, ok2 := mv.(bool); ok2 && b {
			return true
		}
	}
	kv, _ := team.Get("kind")
	kind, _ := kv.(string)
	return kind != GPKind
}

func gpTeam(names []string) *registry.OrderedObject {
	team := registry.NewOrderedObject()
	team.Set("kind", GPKind)
	team.Set("passthrough", false)
	members := make([]any, 0, len(names))
	for _, name := range names {
		m := registry.NewOrderedObject()
		m.Set("ref", "model:"+name)
		members = append(members, m)
	}
	team.Set("members", members)
	return team
}

// ApplyTeams mirrors apply_teams: write proposal into teams[canonical],
// returning canonical ids actually written (idempotent). proposed == nil
// uses Propose(reg). Protected groups and unchanged gp groups are skipped.
func ApplyTeams(reg any, proposed map[string][]string) []string {
	groups := proposed
	if groups == nil {
		groups = Propose(reg)
	}
	container := teamsContainer(reg)
	if container == nil {
		container = registry.NewOrderedObject() // detached, mirrors Python {} fallback
	}
	applied := make([]string, 0)
	keys := make([]string, 0, len(groups))
	for k := range groups {
		keys = append(keys, k)
	}
	sort.Strings(keys)
	for _, canonical := range keys {
		names := groups[canonical]
		if IsProtected(reg, canonical) {
			continue
		}
		if existing, ok := container.Get(canonical); ok {
			if obj, ok := existing.(*registry.OrderedObject); ok && obj != nil && sameMembers(obj, names) {
				continue
			}
		}
		container.Set(canonical, gpTeam(names))
		applied = append(applied, canonical)
	}
	return applied
}

// RefreshResult mirrors refresh's return dict:
// {"added": [...], "updated": [...], "skipped_manual": [...]}.
type RefreshResult struct {
	Added         []string `json:"added"`
	Updated       []string `json:"updated"`
	SkippedManual []string `json:"skipped_manual"`
}

// Refresh mirrors refresh: re-propose and refresh gp teams. Protected groups
// (manual:true or same-id non-gp team) are reported in SkippedManual and not
// overwritten; unchanged gp groups are silently skipped.
func Refresh(reg any) RefreshResult {
	groups := Propose(reg)
	container := teamsContainer(reg)
	if container == nil {
		container = registry.NewOrderedObject()
	}
	res := RefreshResult{Added: []string{}, Updated: []string{}, SkippedManual: []string{}}
	keys := make([]string, 0, len(groups))
	for k := range groups {
		keys = append(keys, k)
	}
	sort.Strings(keys)
	for _, canonical := range keys {
		names := groups[canonical]
		existing, ok := container.Get(canonical)
		var existingObj *registry.OrderedObject
		if ok {
			if obj, isObj := existing.(*registry.OrderedObject); isObj && obj != nil {
				existingObj = obj
			}
		}
		if existingObj != nil {
			if IsProtected(reg, canonical) {
				res.SkippedManual = append(res.SkippedManual, canonical)
				continue
			}
			if sameMembers(existingObj, names) {
				continue
			}
			container.Set(canonical, gpTeam(names))
			res.Updated = append(res.Updated, canonical)
			continue
		}
		container.Set(canonical, gpTeam(names))
		res.Added = append(res.Added, canonical)
	}
	return res
}

// MarkManual mirrors mark_manual: set manual:true on an existing team.
// Missing group -> false (never creates a team).
func MarkManual(reg any, canonical string) bool {
	container := teamsContainer(reg)
	if container == nil {
		return false
	}
	v, ok := container.Get(canonical)
	if !ok {
		return false
	}
	team, ok := v.(*registry.OrderedObject)
	if !ok || team == nil {
		return false
	}
	team.Set("manual", true)
	return true
}

// ---- shared coercion helpers for scope cards --------------------------------

func gpRInt(value any, def int) int {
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

func gpTruthy(v any) bool {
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
	case *registry.OrderedObject:
		return t != nil && t.Len() > 0
	case map[string]any:
		return len(t) > 0
	}
	return true
}
