package ctrlapi

import (
	"net/http"

	"neko-olmr/go/internal/plugins"
	"neko-olmr/go/internal/registry"
)

func pluginsViewObject(regData any) []any {
	out := make([]any, 0)
	for _, pv := range plugins.View(regData) {
		out = append(out, orderedKV(
			"id", pv.ID,
			"name", pv.Name,
			"version", pv.Version,
			"description", pv.Description,
			"page", pv.Page,
			"level", pv.Level,
			"enabled", pv.Enabled,
		))
	}
	return out
}

func (s *Server) handlePluginsGet(w http.ResponseWriter, r *http.Request) {
	writeJSON(w, http.StatusOK, orderedKV(
		"plugins", pluginsViewObject(s.Reg.Data)))
}

func (s *Server) handlePluginsPost(w http.ResponseWriter, r *http.Request) {
	body, err := readJSONBody(r)
	if err != nil {
		writeErr(w, http.StatusBadRequest, "invalid json")
		return
	}
	if s.Reg.ReadOnly() {
		writeReadOnly(w)
		return
	}
	pid := trimStr(body.GetOrNil("id"))
	known := false
	for _, id := range plugins.PluginIDs {
		if id == pid {
			known = true
			break
		}
	}
	if !known {
		writeErr(w, http.StatusNotFound, "未知插件："+pid)
		return
	}
	data := s.Reg.Data
	if data == nil {
		data = registry.NewOrderedObject()
	}
	var pluginsObj *registry.OrderedObject
	if raw, has := data.Get("plugins"); has {
		po, ok := raw.(*registry.OrderedObject)
		if !ok || po == nil {
			writeErr(w, http.StatusInternalServerError, "plugins 配置损坏")
			return
		}
		pluginsObj = po
	} else {
		pluginsObj = registry.NewOrderedObject()
		data.Set("plugins", pluginsObj)
	}
	var entry *registry.OrderedObject
	if raw, has := pluginsObj.Get(pid); has {
		eo, ok := raw.(*registry.OrderedObject)
		if !ok || eo == nil {
			writeErr(w, http.StatusInternalServerError, "plugins 配置损坏")
			return
		}
		entry = eo
	} else {
		entry = registry.NewOrderedObject()
		pluginsObj.Set(pid, entry)
	}
	entry.Set("enabled", isTruthy(body.GetOrNil("enabled")))
	if _, err := s.Reg.Save(); err != nil {
		msg := "持久化失败：" + err.Error()
		r := []rune(msg)
		if len(r) > 300 {
			msg = string(r[:300])
		}
		writeErr(w, http.StatusInternalServerError, msg)
		return
	}
	writeJSON(w, http.StatusOK, orderedKV(
		"ok", true,
		"plugins", pluginsViewObject(s.Reg.Data),
	))
}
