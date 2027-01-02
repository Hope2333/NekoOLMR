package ctrlapi

import (
	"errors"
	"net/http"

	"neko-olmr/go/internal/blueprints"
	"neko-olmr/go/internal/registry"
)

func (s *Server) handleBlueprintsGet(w http.ResponseWriter, r *http.Request) {
	writeJSON(w, http.StatusOK, blueprints.PresetsView(s.Reg))
}

func (s *Server) handleBlueprintsPost(w http.ResponseWriter, r *http.Request) {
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
	if op == "validate" {
		spec, errMsg := blueprints.ValidateSpec(body.GetOrNil("spec"))
		if errMsg != "" {
			writeJSON(w, http.StatusBadRequest, orderedKV("ok", false, "error", errMsg))
			return
		}
		writeJSON(w, http.StatusOK, orderedKV("ok", true, "spec", spec))
		return
	}
	if s.Reg.ReadOnly() {
		writeReadOnly(w)
		return
	}
	var res blueprints.ApplyResult
	var persist bool
	switch op {
	case "save":
		res, persist = blueprints.Save(s.Reg, body)
	case "delete":
		res, persist = blueprints.Delete(s.Reg, body)
	case "apply-provider":
		res, persist = blueprints.ApplyProvider(s.Reg, body)
	case "apply-team":
		res, persist = blueprints.ApplyTeam(s.Reg, body)
	default:
		writeJSON(w, http.StatusBadRequest, orderedKV("ok", false, "error", "未知 op: "+op))
		return
	}
	if !res.OK {
		status := res.Status
		if status == 0 {
			status = http.StatusBadRequest
		}
		writeJSON(w, status, orderedKV("ok", false, "error", res.Error))
		return
	}
	backup := ""
	if persist {
		b, serr := s.Reg.Save()
		if serr != nil {
			writeSaveError(w, serr)
			return
		}
		backup = b
	}
	switch op {
	case "save":
		bid, _ := res.Payload.GetString("id")
		bp := res.Payload.GetOrNil("blueprint")
		writeJSON(w, http.StatusOK, orderedKV(
			"ok", true, "op", op, "id", bid, "backup", backup, "blueprint", bp))
	case "delete":
		bid, _ := res.Payload.GetString("id")
		writeJSON(w, http.StatusOK, orderedKV(
			"ok", true, "op", op, "id", bid, "backup", backup))
	default:
		bp, _ := res.Payload.GetString("blueprint")
		applied, _ := res.Payload.GetString("applied_to")
		writeJSON(w, http.StatusOK, orderedKV(
			"ok", true, "op", op, "blueprint", bp, "applied_to", applied, "backup", backup))
	}
}

var _ = registry.NewOrderedObject
