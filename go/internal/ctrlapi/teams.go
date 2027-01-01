package ctrlapi

import (
	"errors"
	"net/http"
	"sort"
	"strings"

	"neko-olmr/go/internal/policy"
	"neko-olmr/go/internal/registry"
	"neko-olmr/go/internal/teams"
)

func (s *Server) teamHealthSnapshot() map[string]float64 {
	s.stateMu.Lock()
	defer s.stateMu.Unlock()
	out := make(map[string]float64, len(s.teamHealth))
	for k, v := range s.teamHealth {
		out[k] = v
	}
	return out
}

func (s *Server) teamHealthWith(fn func(map[string]float64)) map[string]float64 {
	s.stateMu.Lock()
	defer s.stateMu.Unlock()
	if s.teamHealth == nil {
		s.teamHealth = map[string]float64{}
	}
	fn(s.teamHealth)
	out := make(map[string]float64, len(s.teamHealth))
	for k, v := range s.teamHealth {
		out[k] = v
	}
	return out
}

func coolingObject(cool map[string]float64) *registry.OrderedObject {
	out := registry.NewOrderedObject()
	keys := make([]string, 0, len(cool))
	for k := range cool {
		keys = append(keys, k)
	}
	sort.Strings(keys)
	for _, k := range keys {
		out.Set(k, cool[k])
	}
	return out
}

func orderedRuleSources(src map[string]string) *registry.OrderedObject {
	out := registry.NewOrderedObject()
	for _, f := range policy.RuleFields {
		out.Set(f, src[f])
	}
	return out
}

func (s *Server) handleTeamsGet(w http.ResponseWriter, r *http.Request) {
	now := teams.Now()
	cooling := teams.CoolingView(s.teamHealthSnapshot(), now)
	teamsObj := teams.ListTeams(s.Reg)
	for _, tid := range append([]string{}, teamsObj.Keys()...) {
		t, ok := teamsObj.GetObj(tid)
		if ok && t != nil {
			if kind, _ := t.GetString("kind"); kind == "tag" {
				teamsObj.Delete(tid)
			}
		}
	}
	var rawTeams *registry.OrderedObject
	if s.Reg.Data != nil {
		if rt, ok := s.Reg.Data.GetObj("teams"); ok {
			rawTeams = rt
		}
	}
	var global any
	if s.Reg.Data != nil {
		global = s.Reg.Data.GetOrNil("policy_global")
	}
	for _, tid := range teamsObj.Keys() {
		t, _ := teamsObj.GetObj(tid)
		if t == nil {
			continue
		}
		var ent *registry.OrderedObject
		if rawTeams != nil {
			if e, ok := rawTeams.GetObj(tid); ok && e != nil {
				ent = e
			}
		}
		bp := ""
		if ent != nil {
			if v := ent.GetOrNil("blueprint"); isTruthy(v) {
				bp = pyStrAny(v)
			}
		}
		t.Set("blueprint", bp)
		t.Set("rule_sources", orderedRuleSources(policy.TeamRuleSources(s.Reg.Data, ent, global)))
		teamsObj.Set(tid, t)
	}
	writeJSON(w, http.StatusOK, orderedKV(
		"teams", teamsObj,
		"cooling", coolingObject(cooling),
		"probe_cache", s.probeCacheView(),
	))
}

func pySplitLast(s, sep string) string {
	if i := strings.Index(s, sep); i >= 0 {
		return s[i+len(sep):]
	}
	return s
}

func (s *Server) localBackendAlive(name string) bool {
	if s.Backends == nil {
		return false
	}
	for _, st := range s.Backends.List() {
		if st.Name == name {
			return st.Alive
		}
	}
	return false
}

func teamMemberModel(raw any) string {
	ref := raw
	if ro, ok := raw.(*registry.OrderedObject); ok && ro != nil {
		ref = ro.GetOrNil("ref")
	} else if m, ok := raw.(map[string]any); ok {
		ref = m["ref"]
	}
	v := ""
	if isTruthy(ref) {
		v = pyStrAny(ref)
	}
	return pySplitLast(v, ":")
}

func (s *Server) handleTeamsPost(w http.ResponseWriter, r *http.Request) {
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
	op := trimStr(body.GetOrNil("op"))
	name := trimStr(body.GetOrNil("name"))
	if op != "probe" && s.Reg.ReadOnly() {
		writeReadOnly(w)
		return
	}
	team := teams.GetTeam(s.Reg, name)
	if team == nil {
		writeErr(w, http.StatusNotFound, "团组不存在: "+name)
		return
	}
	switch op {
	case "update":
		rawCfg := body.GetOrNil("cfg")
		validated, verr := teams.ValidateTeamCfg(rawCfg)
		if verr != nil {
			writeErr(w, http.StatusBadRequest, verr.Error())
			return
		}
		var rawTeams *registry.OrderedObject
		if s.Reg.Data != nil {
			if rt, ok := s.Reg.Data.GetObj("teams"); ok {
				rawTeams = rt
			}
		}
		var rawTeam *registry.OrderedObject
		if rawTeams != nil {
			if rt, ok := rawTeams.GetObj(name); ok && rt != nil {
				rawTeam = rt
			}
		}
		if rawTeam == nil {
			writeErr(w, http.StatusNotFound, "团组不存在: "+name)
			return
		}
		fieldNames := make([]string, 0, len(validated))
		for k, v := range validated {
			rawTeam.Set(k, v)
			fieldNames = append(fieldNames, k)
		}
		sort.Strings(fieldNames)
		backup, err := s.Reg.Save()
		if err != nil {
			writeSaveError(w, err)
			return
		}
		if fieldNames == nil {
			fieldNames = []string{}
		}
		writeJSON(w, http.StatusOK, orderedKV(
			"ok", true, "op", "update", "team", name,
			"fields", fieldNames, "backup", backup))
	case "probe":
		results := make([]any, 0)
		members, _ := team.GetOrNil("members").([]any)
		now := teams.Now()
		for _, raw := range members {
			model := teamMemberModel(raw)
			if model == "" {
				continue
			}
			modelsObj := s.Reg.Models()
			known := modelsObj != nil
			if known {
				_, known = modelsObj.Get(model)
			}
			if !known {
				results = append(results, orderedKV(
					"model", model, "ok", false, "error", "unknown model"))
				s.teamHealthWith(func(h map[string]float64) {
					h[model] = now + teams.TeamProbeCooldown
				})
				continue
			}
			be := ""
			if cfg, rerr := s.Reg.ResolveModel(model); rerr == nil && cfg != nil {
				be = strings.ToLower(strings.TrimSpace(pyStrAny(cfg.GetOrNil("backend"))))
			}
			if be == "online" {
				probe := s.probeOnline(model)
				entry := registry.NewOrderedObject()
				entry.Set("model", model)
				for _, k := range probe.Keys() {
					entry.Set(k, probe.GetOrNil(k))
				}
				okVal := isTruthy(probe.GetOrNil("ok"))
				s.teamHealthWith(func(h map[string]float64) {
					if okVal {
						delete(h, model)
					} else {
						h[model] = now + teams.TeamProbeCooldown
					}
				})
				results = append(results, entry)
			} else {
				alive := false
				if be == "static" || be == "" {
					alive = true
				} else {
					alive = s.localBackendAlive(model)
				}
				results = append(results, orderedKV(
					"model", model, "ok", alive, "state", "local"))
				s.teamHealthWith(func(h map[string]float64) {
					if !alive {
						h[model] = now + teams.TeamProbeCooldown
					} else {
						delete(h, model)
					}
				})
			}
		}
		now2 := teams.Now()
		writeJSON(w, http.StatusOK, orderedKV(
			"ok", true, "op", "probe", "team", name,
			"results", results,
			"cooling", coolingObject(teams.CoolingView(s.teamHealthSnapshot(), now2))))
	case "manual":
		var rawTeams *registry.OrderedObject
		if s.Reg.Data != nil {
			if rt, ok := s.Reg.Data.GetObj("teams"); ok {
				rawTeams = rt
			}
		}
		var rawTeam *registry.OrderedObject
		if rawTeams != nil {
			if rt, ok := rawTeams.GetObj(name); ok && rt != nil {
				rawTeam = rt
			}
		}
		if rawTeam == nil {
			writeErr(w, http.StatusNotFound, "团组不存在: "+name)
			return
		}
		rawTeam.Set("manual", true)
		backup, err := s.Reg.Save()
		if err != nil {
			writeSaveError(w, err)
			return
		}
		writeJSON(w, http.StatusOK, orderedKV(
			"ok", true, "op", "manual", "team", name, "backup", backup))
	default:
		writeErr(w, http.StatusBadRequest, "未知 op: "+op)
	}
}
