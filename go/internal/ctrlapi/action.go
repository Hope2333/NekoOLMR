package ctrlapi

import (
	"bytes"
	"fmt"
	"io"
	"net/http"
	"strings"

	"neko-olmr/go/internal/registry"
)

var dataPlaneActions = map[string]bool{
	"clear-sessions":  true,
	"clear-blacklist": true,
	"clear-metrics":   true,
	"probe-online":    true,
}

func (s *Server) handleAction(w http.ResponseWriter, r *http.Request) {
	var raw []byte
	var err error
	if r.Body != nil {
		raw, err = io.ReadAll(r.Body)
	}
	if err != nil {
		writeBadJSON(w, r, formatJSONErr(raw, err))
		return
	}
	if len(bytes.TrimSpace(raw)) == 0 {
		writeBadJSON(w, r, "Expecting value（第 1 行第 1 列）")
		return
	}
	body, derr := registry.DecodeOrderedBytes(raw)
	if derr != nil {
		writeBadJSON(w, r, formatJSONErr(raw, derr))
		return
	}
	action := strings.TrimSpace(pyStrAny(body.GetOrNil("action")))
	name := strings.TrimSpace(pyStrAny(body.GetOrNil("name")))

	switch action {
	case "start":
		if !s.knownBackend(name) {
			writeErr(w, http.StatusNotFound, "unknown backend "+name)
			return
		}
		if s.Backends == nil {
			writeErr(w, http.StatusInternalServerError, "backend manager unavailable")
			return
		}
		if _, err := s.Backends.Ensure(name, false); err != nil {
			if strings.Contains(err.Error(), "unknown backend") {
				writeErr(w, http.StatusNotFound, "unknown backend "+name)
				return
			}
			writeErr(w, http.StatusInternalServerError, err.Error())
			return
		}
		writeJSON(w, http.StatusOK, orderedKV(
			"ok", true, "action", "start", "name", name,
			"runtime", s.backendRuntime(name)))
		return
	case "stop":
		if !s.knownBackend(name) {
			writeErr(w, http.StatusNotFound, "unknown backend "+name)
			return
		}
		if s.Backends != nil {
			if err := s.Backends.Stop(name); err != nil {
				if strings.Contains(err.Error(), "unknown backend") {
					writeErr(w, http.StatusNotFound, "unknown backend "+name)
					return
				}
				writeErr(w, http.StatusInternalServerError, err.Error())
				return
			}
		}
		writeJSON(w, http.StatusOK, orderedKV(
			"ok", true, "action", "stop", "name", name,
			"runtime", s.backendRuntime(name)))
		return
	case "pin-default":
		if !s.knownBackend(name) {
			writeErr(w, http.StatusNotFound, "unknown model "+name)
			return
		}
		if s.Reg.ReadOnly() {
			writeReadOnly(w)
			return
		}
		s.Reg.Set("default", name)
		backup, err := s.Reg.Save()
		if err != nil {
			writeJSON(w, http.StatusOK, orderedKV(
				"ok", false, "action", "pin-default",
				"warning", "in-memory only: "+fmt.Sprintf("%T", err)))
			return
		}
		writeJSON(w, http.StatusOK, orderedKV(
			"ok", true, "action", "pin-default", "default", name,
			"backup", backup))
		return
	}
	if dataPlaneActions[action] {
		s.forward(w, r, "/api/ui/action", raw)
		return
	}
	writeErr(w, http.StatusBadRequest, "unknown action "+action)
}

func (s *Server) knownBackend(name string) bool {
	if name == "" {
		return false
	}
	if s.Reg != nil {
		if models := s.Reg.Models(); models != nil {
			if _, ok := models.Get(name); ok {
				return true
			}
		}
	}
	if s.Backends != nil {
		for _, b := range s.Backends.List() {
			if b.Name == name {
				return true
			}
		}
	}
	return false
}
