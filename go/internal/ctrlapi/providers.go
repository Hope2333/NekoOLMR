package ctrlapi

import (
	"errors"
	"net/http"
	"sort"
	"strings"

	"neko-olmr/go/internal/proxymode"
	"neko-olmr/go/internal/registry"
)

func trimStr(v any) string { return strings.TrimSpace(pyStrAny(v)) }

func pyOrEmptyStr(v any) string {
	if !isTruthy(v) {
		return ""
	}
	return pyStrAny(v)
}

func (s *Server) providerKeyPathError(cfg *registry.OrderedObject) string {
	if cfg == nil {
		return ""
	}
	if msg := s.keyPathError(pyStrAny(cfg.GetOrNil("key_path"))); msg != "" {
		return msg
	}
	if accs, ok := cfg.GetOrNil("accounts").([]any); ok {
		for _, a := range accs {
			if ao, ok := a.(*registry.OrderedObject); ok && ao != nil {
				if msg := s.keyPathError(pyStrAny(ao.GetOrNil("key_path"))); msg != "" {
					return msg
				}
			}
		}
	}
	return ""
}

func sortedStringSlice(v any) []string {
	switch t := v.(type) {
	case []string:
		out := append([]string{}, t...)
		sort.Strings(out)
		return out
	case []any:
		out := make([]string, 0, len(t))
		for _, x := range t {
			out = append(out, pyStrAny(x))
		}
		sort.Strings(out)
		return out
	}
	return []string{}
}

func (s *Server) handleProvidersGet(w http.ResponseWriter, r *http.Request) {
	view := s.Reg.ProvidersView()
	for _, pid := range view.Keys() {
		provider, _ := view.GetObj(pid)
		if provider == nil {
			continue
		}
		children, _ := provider.GetObj("models")
		enriched := registry.NewOrderedObject()
		childNames := []string{}
		if children != nil {
			childNames = children.Keys()
			for _, child := range childNames {
				resolved, err := s.Reg.ResolveModel(child)
				if err != nil || resolved == nil {
					if cv, ok := children.GetObj(child); ok && cv != nil {
						resolved = cv.Clone()
					} else {
						resolved = registry.NewOrderedObject()
					}
				}
				ov := s.Reg.Overrides(child)
				if ov == nil {
					ov = []string{}
				}
				resolved.Set("overrides", ov)
				enriched.Set(child, resolved)
			}
		}
		provider.Set("models", enriched)
		provider.Set("health", nil)
		provider.Set("builtin", builtinProviders[pid])
		enabled := true
		if v, ok := provider.Get("enabled"); ok {
			enabled = isTruthy(v)
		}
		provider.Set("enabled", enabled)
		pg := ""
		if v := provider.GetOrNil("provider_group"); isTruthy(v) {
			pg = pyStrAny(v)
		}
		provider.Set("provider_group", pg)
		view.Set(pid, provider)
	}
	writeJSON(w, http.StatusOK, orderedKV(
		"providers", view,
		"count", view.Len(),
		"groups", s.providerGroupsList(),
	))
}

func providerModelsSet(view *registry.OrderedObject, pid string) map[string]bool {
	out := map[string]bool{}
	if view == nil {
		return out
	}
	p, ok := view.GetObj(pid)
	if !ok || p == nil {
		return out
	}
	if m, ok := p.GetObj("models"); ok && m != nil {
		for _, k := range m.Keys() {
			out[k] = true
		}
	}
	return out
}

func setToSorted(m map[string]bool) []string {
	out := make([]string, 0, len(m))
	for k := range m {
		out = append(out, k)
	}
	sort.Strings(out)
	return out
}

func minusSet(a, b map[string]bool) map[string]bool {
	out := map[string]bool{}
	for k := range a {
		if !b[k] {
			out[k] = true
		}
	}
	return out
}

func (s *Server) writeProviderErr(w http.ResponseWriter, err error) {
	var c *registry.ConflictError
	if errors.As(err, &c) {
		writeErr(w, http.StatusConflict, c.Msg)
		return
	}
	var m *registry.MissingError
	if errors.As(err, &m) {
		writeErr(w, http.StatusNotFound, m.Msg)
		return
	}
	var v *registry.ValueError
	if errors.As(err, &v) {
		writeErr(w, http.StatusBadRequest, v.Msg)
		return
	}
	var f *registry.FrozenError
	if errors.As(err, &f) {
		writeErr(w, http.StatusBadRequest, f.Msg)
		return
	}
	writeErr(w, http.StatusBadRequest, err.Error())
}

func (s *Server) handleProvidersPost(w http.ResponseWriter, r *http.Request) {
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
	if s.Reg.ReadOnly() {
		writeReadOnly(w)
		return
	}
	op := trimStr(body.GetOrNil("op"))

	if op == "add-group" {
		gname := trimStr(body.GetOrNil("name"))
		if gname == "" {
			writeErr(w, http.StatusBadRequest, "name 必填")
			return
		}
		grp, err := s.Reg.AddProviderGroup(gname)
		if err != nil {
			s.writeProviderErr(w, err)
			return
		}
		backup, err := s.Reg.Save()
		if err != nil {
			writeSaveError(w, err)
			return
		}
		writeJSON(w, http.StatusOK, orderedKV("ok", true, "group", grp, "backup", backup))
		return
	}
	if op == "rename-group" {
		gid := trimStr(body.GetOrNil("id"))
		gname := trimStr(body.GetOrNil("name"))
		if gid == "" || gname == "" {
			writeErr(w, http.StatusBadRequest, "id 与 name 必填")
			return
		}
		grp, err := s.Reg.RenameProviderGroup(gid, gname)
		if err != nil {
			var m *registry.MissingError
			if errors.As(err, &m) {
				writeErr(w, http.StatusNotFound, m.Msg)
			} else {
				s.writeProviderErr(w, err)
			}
			return
		}
		backup, err := s.Reg.Save()
		if err != nil {
			writeSaveError(w, err)
			return
		}
		writeJSON(w, http.StatusOK, orderedKV("ok", true, "group", grp, "backup", backup))
		return
	}
	if op == "remove-group" {
		gid := trimStr(body.GetOrNil("id"))
		if gid == "" {
			writeErr(w, http.StatusBadRequest, "id 必填")
			return
		}
		if err := s.Reg.RemoveProviderGroup(gid); err != nil {
			var m *registry.MissingError
			if errors.As(err, &m) {
				writeErr(w, http.StatusNotFound, m.Msg)
			} else {
				s.writeProviderErr(w, err)
			}
			return
		}
		backup, err := s.Reg.Save()
		if err != nil {
			writeSaveError(w, err)
			return
		}
		writeJSON(w, http.StatusOK, orderedKV("ok", true, "id", gid, "backup", backup))
		return
	}
	if op == "set-group" {
		pid := trimStr(body.GetOrNil("name"))
		if pid == "" {
			pid = trimStr(body.GetOrNil("id"))
		}
		if pid == "" {
			writeErr(w, http.StatusBadRequest, "provider name 必填")
			return
		}
		group := trimStr(body.GetOrNil("group"))
		if _, err := s.Reg.SetProviderGroup(pid, group); err != nil {
			var m *registry.MissingError
			if errors.As(err, &m) {
				writeErr(w, http.StatusNotFound, m.Msg)
				return
			}
			s.writeProviderErr(w, err)
			return
		}
		backup, err := s.Reg.Save()
		if err != nil {
			writeSaveError(w, err)
			return
		}
		writeJSON(w, http.StatusOK, orderedKV(
			"ok", true, "op", op, "name", pid, "group", group, "backup", backup))
		return
	}
	if op == "set-enabled" {
		pid := trimStr(body.GetOrNil("name"))
		if pid == "" {
			pid = trimStr(body.GetOrNil("id"))
		}
		if pid == "" {
			writeErr(w, http.StatusBadRequest, "provider name 必填")
			return
		}
		enabled, ok := body.GetOrNil("enabled").(bool)
		if !ok {
			writeErr(w, http.StatusBadRequest, "enabled 须为布尔值")
			return
		}
		beforeView := s.Reg.ProvidersView()
		before, ok := beforeView.GetObj(pid)
		if !ok || before == nil {
			writeErr(w, http.StatusNotFound, "provider "+pid+" 不存在")
			return
		}
		var children []string
		if m, ok := before.GetObj("models"); ok && m != nil {
			children = m.Keys()
		}
		if err := s.Reg.SetProviderEnabled(pid, enabled); err != nil {
			s.writeProviderErr(w, err)
			return
		}
		backup, err := s.Reg.Save()
		if err != nil {
			writeSaveError(w, err)
			return
		}
		if !enabled && s.Backends != nil {
			for _, child := range children {
				_ = s.Backends.Stop(child)
			}
		}
		writeJSON(w, http.StatusOK, orderedKV(
			"ok", true, "op", op, "name", pid, "enabled", enabled, "backup", backup))
		return
	}

	rawCfg := body.GetOrNil("cfg")
	cfgObj, _ := rawCfg.(*registry.OrderedObject)
	if cfgObj == nil {
		if po, ok := body.GetOrNil("provider").(*registry.OrderedObject); ok && po != nil {
			cfgObj = po
		} else {
			cfgObj = registry.NewOrderedObject()
		}
	}

	if op == "add-model" || op == "update-model" || op == "remove-model" {
		model := trimStr(body.GetOrNil("model"))
		if model == "" {
			model = trimStr(body.GetOrNil("name"))
		}
		core := strings.TrimSuffix(op, "-model")
		if msg := s.validateModelOp(core, model, cfgObj, false); msg != "" {
			writeErr(w, http.StatusBadRequest, msg)
			return
		}
		s.writeModelCore(w, core, model, cfgObj)
		return
	}
	if op == "restore-inherit" {
		model := trimStr(body.GetOrNil("model"))
		if model == "" {
			model = trimStr(body.GetOrNil("name"))
		}
		if model == "" {
			writeErr(w, http.StatusBadRequest, "model 必填")
			return
		}
		var fields []string
		fieldsNil := true
		if raw := body.GetOrNil("fields"); raw != nil {
			arr, ok := raw.([]any)
			if !ok {
				writeErr(w, http.StatusBadRequest, "fields 须为字符串数组（省略=全部）")
				return
			}
			fields = make([]string, 0, len(arr))
			for _, x := range arr {
				sx, ok := x.(string)
				if !ok {
					writeErr(w, http.StatusBadRequest, "fields 须为字符串数组（省略=全部）")
					return
				}
				fields = append(fields, sx)
			}
			fieldsNil = false
		}
		var removed []string
		var rerr error
		if fieldsNil {
			removed, rerr = s.Reg.RestoreInherit(model, nil)
		} else {
			removed, rerr = s.Reg.RestoreInherit(model, fields)
		}
		if rerr != nil {
			var m *registry.MissingError
			if errors.As(rerr, &m) {
				writeErr(w, http.StatusNotFound, model+" 不存在或无 provider 子条目")
				return
			}
			s.writeProviderErr(w, rerr)
			return
		}
		backup, err := s.Reg.Save()
		if err != nil {
			writeSaveError(w, err)
			return
		}
		if _, merr := s.Reg.Models().Get(model); merr {
			if s.Backends != nil {
				_ = s.Backends.Stop(model)
			}
		}
		if removed == nil {
			removed = []string{}
		}
		sort.Strings(removed)
		writeJSON(w, http.StatusOK, orderedKV(
			"ok", true, "op", op, "model", model, "removed", removed, "backup", backup))
		return
	}
	if op == "set-provider-display" {
		pid := trimStr(body.GetOrNil("name"))
		if pid == "" {
			pid = trimStr(body.GetOrNil("id"))
		}
		if pid == "" {
			writeErr(w, http.StatusBadRequest, "provider name 必填")
			return
		}
		if err := s.Reg.SetProviderDisplayName(pid, pyOrEmptyStr(body.GetOrNil("display_name"))); err != nil {
			var m *registry.MissingError
			if errors.As(err, &m) {
				writeErr(w, http.StatusNotFound, m.Msg)
				return
			}
			s.writeProviderErr(w, err)
			return
		}
		backup, err := s.Reg.Save()
		if err != nil {
			writeSaveError(w, err)
			return
		}
		writeJSON(w, http.StatusOK, orderedKV(
			"ok", true, "op", op, "name", pid, "backup", backup))
		return
	}
	if op != "add" && op != "update" && op != "remove" {
		writeErr(w, http.StatusBadRequest, "unknown op "+pyRepr(op))
		return
	}
	pid := trimStr(body.GetOrNil("name"))
	if pid == "" {
		pid = trimStr(body.GetOrNil("id"))
	}
	if pid == "" || strings.Contains(pid, "/") {
		writeErr(w, http.StatusBadRequest, "provider name 必填且不可含 /")
		return
	}
	if op == "remove" && builtinProviders[pid] {
		writeErr(w, http.StatusConflict, "内置提供者不可删除（可禁用）")
		return
	}
	if op == "add" || op == "update" {
		if msg := s.providerKeyPathError(cfgObj); msg != "" {
			writeErr(w, http.StatusBadRequest, msg)
			return
		}
		if msg := proxymode.ValidateMode(cfgObj.GetOrNil("proxy_mode")); msg != "" {
			writeErr(w, http.StatusBadRequest, msg)
			return
		}
		if msg := proxymode.ValidateProxyURL(pyStrAny(cfgObj.GetOrNil("proxy"))); msg != "" {
			writeErr(w, http.StatusBadRequest, msg)
			return
		}
		if trimStr(cfgObj.GetOrNil("proxy_mode")) == "always" {
			oldProxy := ""
			if op == "update" {
				if pv, ok := s.Reg.ProvidersView().GetObj(pid); ok && pv != nil {
					oldProxy = pyStrAny(pv.GetOrNil("proxy"))
				}
			}
			proxy := pyStrAny(cfgObj.GetOrNil("proxy"))
			if strings.TrimSpace(proxy) == "" && strings.TrimSpace(oldProxy) == "" {
				writeErr(w, http.StatusBadRequest, "proxy_mode=always 但未配置 proxy")
				return
			}
		}
	}
	viewBefore := s.Reg.ProvidersView()
	before := providerModelsSet(viewBefore, pid)
	var rerr error
	switch op {
	case "add":
		rerr = s.Reg.AddProvider(pid, cfgObj)
	case "update":
		rerr = s.Reg.UpdateProvider(pid, cfgObj)
	case "remove":
		rerr = s.Reg.RemoveProvider(pid, isTruthy(body.GetOrNil("cascade")))
	}
	if rerr != nil {
		s.writeProviderErr(w, rerr)
		return
	}
	backup, err := s.Reg.Save()
	if err != nil {
		writeSaveError(w, err)
		return
	}
	viewAfter := s.Reg.ProvidersView()
	after := providerModelsSet(viewAfter, pid)
	enabledAfter := true
	if pv, ok := viewAfter.GetObj(pid); ok && pv != nil {
		if v, exists := pv.Get("enabled"); exists {
			enabledAfter = isTruthy(v)
		}
	}
	liveAfter := after
	if !enabledAfter {
		liveAfter = map[string]bool{}
	}
	removed := minusSet(before, liveAfter)
	for child := range removed {
		if s.Backends != nil {
			_ = s.Backends.Stop(child)
		}
	}
	writeJSON(w, http.StatusOK, orderedKV(
		"ok", true, "op", op, "name", pid,
		"models", setToSorted(after),
		"removed", setToSorted(removed),
		"backup", backup,
	))
}

// writeModelCore mirrors the model branch of gateway.py _registry_model_write.
func (s *Server) writeModelCore(w http.ResponseWriter, core, name string, cfg *registry.OrderedObject) {
	if core == "remove" {
		if def, _ := s.Reg.Get("default").(string); def == name {
			writeErr(w, http.StatusConflict, "不能删除默认模型（先 pin-default 换一个）")
			return
		}
	}
	if core == "update" && s.Reg.HasProviders() {
		if old, err := s.Reg.ResolveModel(name); err == nil && old != nil {
			var changed []string
			for _, k := range registry.FrozenFields {
				if nv, ok := cfg.Get(k); ok && nv != nil && !registry.ValueEqual(nv, old.GetOrNil(k)) {
					changed = append(changed, k)
				}
			}
			sort.Strings(changed)
			if len(changed) > 0 {
				writeErr(w, http.StatusBadRequest,
					"FROZEN 字段 "+pyListRepr(changed)+
						" 不可经模型级覆盖修改（须走父级 provider update：op=update，name=provider id）")
				return
			}
		}
	}
	var err error
	switch core {
	case "add":
		err = s.Reg.AddModel(name, cfg)
	case "update":
		err = s.Reg.UpdateModel(name, cfg)
	case "remove":
		err = s.Reg.RemoveModel(name)
	}
	if err != nil {
		writeRegistryOpErrorForModel(w, err, name)
		return
	}
	if core == "remove" && s.Backends != nil {
		_ = s.Backends.Stop(name)
	}
	backup, err := s.Reg.Save()
	if err != nil {
		writeSaveError(w, err)
		return
	}
	writeJSON(w, http.StatusOK, orderedKV(
		"ok", true, "op", core+"-model", "name", name,
		"section", "models", "backup", backup))
}
