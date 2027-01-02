package ctrlapi

import (
	"errors"
	"net/http"
	"strconv"

	"neko-olmr/go/internal/configapi"
	"neko-olmr/go/internal/registry"
)

func (s *Server) handleConfigSchema(w http.ResponseWriter, r *http.Request) {
	writeJSON(w, http.StatusOK, configapi.SchemaView())
}

func (s *Server) handleConfigHandbook(w http.ResponseWriter, r *http.Request) {
	key := r.URL.Query().Get("key")
	writeJSON(w, http.StatusOK, configapi.Handbook(key))
}

func (s *Server) handleConfigComplete(w http.ResponseWriter, r *http.Request) {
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
	text := trimStr(body.GetOrNil("text"))
	pos := 0
	if v := body.GetOrNil("pos"); isTruthy(v) {
		if n, ok := pyIntCoerce(v); ok {
			pos = int(n)
		} else if s, ok := v.(string); ok {
			if n, err2 := strconv.Atoi(trimStr(s)); err2 == nil {
				pos = n
			}
		}
	}
	writeJSON(w, http.StatusOK, configapi.Complete(text, pos))
}

func (s *Server) handleConfigLint(w http.ResponseWriter, r *http.Request) {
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
	text := trimStr(body.GetOrNil("text"))
	res := configapi.Lint(text)
	if res.TooDeep {
		diag := registry.NewOrderedObject()
		diag.Set("line", 1)
		diag.Set("col", 1)
		diag.Set("severity", "error")
		diag.Set("message", "配置嵌套过深（超过递归上限），请减少图的层级或节点数")
		writeJSON(w, http.StatusBadRequest, orderedKV(
			"ok", false, "diagnostics", []any{diag}))
		return
	}
	writeJSON(w, http.StatusOK, res.Body)
}
