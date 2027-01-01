package ctrlapi

import (
	"net/http"
	"sort"

	"neko-olmr/go/internal/gp"
)

func (s *Server) handleGPPropose(w http.ResponseWriter, r *http.Request) {
	groups := gp.ProposeOrdered(s.Reg)
	kind := "v1"
	if s.Reg.HasProviders() {
		kind = "v2"
	}
	writeJSON(w, http.StatusOK, orderedKV(
		"groups", groups,
		"count", groups.Len(),
		"registry", kind,
	))
}

func (s *Server) handleGPApply(w http.ResponseWriter, r *http.Request) {
	if s.Reg.ReadOnly() {
		writeReadOnly(w)
		return
	}
	groups := gp.Propose(s.Reg)
	keys := make([]string, 0, len(groups))
	for k := range groups {
		keys = append(keys, k)
	}
	sort.Strings(keys)
	skipped := make([]string, 0)
	for _, k := range keys {
		if gp.IsProtected(s.Reg, k) {
			skipped = append(skipped, k)
		}
	}
	applied := gp.ApplyTeams(s.Reg, groups)
	if applied == nil {
		applied = []string{}
	}
	if len(applied) > 0 {
		if _, err := s.Reg.Save(); err != nil {
			writeSaveError(w, err)
			return
		}
	}
	writeJSON(w, http.StatusOK, orderedKV(
		"applied", applied,
		"skipped", skipped,
		"count", len(groups),
	))
}

func (s *Server) handleGPRefresh(w http.ResponseWriter, r *http.Request) {
	if s.Reg.ReadOnly() {
		writeReadOnly(w)
		return
	}
	res := gp.Refresh(s.Reg)
	if len(res.Added) > 0 || len(res.Updated) > 0 {
		if _, err := s.Reg.Save(); err != nil {
			writeSaveError(w, err)
			return
		}
	}
	writeJSON(w, http.StatusOK, orderedKV(
		"added", res.Added,
		"updated", res.Updated,
		"skipped_manual", res.SkippedManual,
	))
}
