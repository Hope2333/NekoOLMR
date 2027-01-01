package ctrlapi

import (
	"encoding/json"
	"errors"
	"math"
	"net/http"
	"os"
	"path/filepath"
	"regexp"
	"sort"
	"strconv"
	"strings"
	"time"
	"unicode/utf8"

	"neko-olmr/go/internal/backendmgr"
	"neko-olmr/go/internal/registry"
)

// ---- generic Python-ish value helpers ----

func pyStrAny(v any) string {
	switch t := v.(type) {
	case nil:
		return ""
	case string:
		return t
	case bool:
		if t {
			return "True"
		}
		return "False"
	case json.Number:
		return string(t)
	case float64:
		return formatPyFloat(t)
	case int:
		return strconv.Itoa(t)
	case int64:
		return strconv.FormatInt(t, 10)
	default:
		return ""
	}
}

func formatPyFloat(f float64) string {
	s := strconv.FormatFloat(f, 'g', -1, 64)
	if !strings.ContainsAny(s, ".eE") {
		s += ".0"
	}
	return s
}

func isTruthy(v any) bool {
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
	case float64:
		return t != 0
	case int:
		return t != 0
	case int64:
		return t != 0
	case *registry.OrderedObject:
		return t != nil && t.Len() > 0
	case []any:
		return len(t) > 0
	default:
		return true
	}
}

func parseFloatAny(v any) (float64, bool) {
	switch t := v.(type) {
	case json.Number:
		f, err := t.Float64()
		return f, err == nil
	case float64:
		return t, true
	case float32:
		return float64(t), true
	case int:
		return float64(t), true
	case int64:
		return float64(t), true
	case string:
		f, err := strconv.ParseFloat(strings.TrimSpace(t), 64)
		return f, err == nil
	default:
		return 0, false
	}
}

// parseFloatStrict rejects bools (Python float(True) would succeed, but for
// config validation bools are treated as invalid numeric values).
func parseFloatStrict(v any) (float64, bool) {
	if _, isBool := v.(bool); isBool {
		return 0, false
	}
	return parseFloatAny(v)
}

func parseIntStrict(v any) (int64, bool) {
	if _, isBool := v.(bool); isBool {
		return 0, false
	}
	switch t := v.(type) {
	case json.Number:
		if i, err := t.Int64(); err == nil {
			return i, true
		}
		f, err := t.Float64()
		if err != nil {
			return 0, false
		}
		return int64(f), true
	case float64:
		return int64(t), true
	case int:
		return int64(t), true
	case int64:
		return t, true
	case string:
		s := strings.TrimSpace(t)
		if i, err := strconv.ParseInt(s, 10, 64); err == nil {
			return i, true
		}
		if f, err := strconv.ParseFloat(s, 64); err == nil {
			return int64(f), true
		}
		return 0, false
	default:
		return 0, false
	}
}

func isBlankValue(v any) bool {
	if v == nil {
		return true
	}
	if s, ok := v.(string); ok && s == "" {
		return true
	}
	return false
}

// ---- model config validation ----

var (
	reCurrency = regexp.MustCompile(`^[A-Za-z]{3}$`)
	reHoliday  = regexp.MustCompile(`^\d{4}-\d{2}-\d{2}$`)
	reHHMM     = regexp.MustCompile(`^([01]\d|2[0-3]):[0-5]\d$`)
)

func checkKeyPath(part string) string {
	home, err := os.UserHomeDir()
	if err != nil {
		return "key_path 不允许：" + part + "（仅允许 ~/.secrets/ 或 ~/.config/neko-olmr/ 内的密钥文件）"
	}
	p := strings.TrimSpace(part)
	if p == "~" || strings.HasPrefix(p, "~/") {
		p = filepath.Join(home, strings.TrimPrefix(p, "~"))
	} else if !filepath.IsAbs(p) {
		wd, _ := os.Getwd()
		p = filepath.Join(wd, p)
	}
	if resolved, err := filepath.EvalSymlinks(p); err == nil {
		p = resolved
	}
	p = filepath.Clean(p)
	roots := []string{
		filepath.Join(home, ".secrets"),
		filepath.Join(home, ".config", "neko-olmr"),
	}
	for _, root := range roots {
		rr := root
		if resolved, err := filepath.EvalSymlinks(root); err == nil {
			rr = resolved
		}
		rr = filepath.Clean(rr)
		if p == rr || strings.HasPrefix(p, rr+string(os.PathSeparator)) {
			return ""
		}
	}
	return "key_path 不允许：" + part + "（仅允许 ~/.secrets/ 或 ~/.config/neko-olmr/ 内的密钥文件）"
}

func validateKeyPaths(cfg *registry.OrderedObject) string {
	var parts []string
	if s, ok := cfg.GetString("key_path"); ok && strings.TrimSpace(s) != "" {
		parts = append(parts, s)
	}
	if accs, ok := cfg.GetSlice("accounts"); ok {
		for _, a := range accs {
			if ao, ok := a.(*registry.OrderedObject); ok && ao != nil {
				if s, ok := ao.GetString("key_path"); ok && strings.TrimSpace(s) != "" {
					parts = append(parts, s)
				}
			}
		}
	}
	for _, raw := range parts {
		segs := strings.FieldsFunc(raw, func(r rune) bool { return r == ';' || r == ',' })
		for _, seg := range segs {
			seg = strings.TrimSpace(seg)
			if seg == "" {
				continue
			}
			if msg := checkKeyPath(seg); msg != "" {
				return msg
			}
		}
	}
	return ""
}

func validateReservedFields(cfg *registry.OrderedObject, name string) string {
	tag := ""
	if name != "" {
		tag = "（模型 " + name + "）"
	}
	if v, ok := cfg.Get("accounts"); ok && v != nil {
		if _, ok := v.([]any); !ok {
			return "accounts 须为 list（预留字段，当前忽略）" + tag
		}
	}
	if v, ok := cfg.Get("exposure"); ok && v != nil && v != "" {
		s := pyStrAny(v)
		if s != "group" && s != "raw" {
			return "exposure 须为 'group' 或 'raw'（预留字段，当前忽略）" + tag
		}
	}
	if v, ok := cfg.Get("priority"); ok && v != nil && v != "" {
		if _, ok := parseIntStrict(v); !ok {
			return "priority 须为 int（预留字段，当前忽略）" + tag
		}
	}
	if v, ok := cfg.Get("canonical_model_id"); ok && v != nil && v != "" {
		if _, ok := v.(string); !ok {
			return "canonical_model_id 须为 str（预留字段，当前忽略）" + tag
		}
	}
	if v, ok := cfg.Get("alias"); ok && v != nil && v != "" {
		switch t := v.(type) {
		case string:
		case []any:
			for _, item := range t {
				if _, ok := item.(string); !ok {
					return "alias 须为字符串或字符串数组（模型别名）" + tag
				}
			}
		default:
			return "alias 须为字符串或字符串数组（模型别名）" + tag
		}
	}
	return ""
}

func validateOnlineCfg(cfg *registry.OrderedObject, isImage bool) string {
	base := strings.TrimSpace(pyStrAny(cfg.GetOrNil("base_url")))
	if !isImage || base != "" {
		if base == "" {
			return "base_url 必填（如 https://host/v1）"
		}
		if !strings.HasPrefix(base, "http://") && !strings.HasPrefix(base, "https://") {
			return "base_url 须以 http:// 或 https:// 开头"
		}
	}
	proxy := strings.TrimSpace(pyStrAny(cfg.GetOrNil("proxy")))
	if proxy != "" &&
		!strings.HasPrefix(proxy, "http://") &&
		!strings.HasPrefix(proxy, "https://") &&
		!strings.HasPrefix(proxy, "socks5://") {
		return "proxy 须为 http(s):// 或 socks5:// 开头"
	}
	if v, ok := cfg.Get("proxy_mode"); ok && v != nil && v != "" {
		mode := strings.TrimSpace(pyStrAny(v))
		if mode != "inherit" && mode != "direct" && mode != "always" && mode != "on_error" {
			return "proxy_mode 须为 inherit / direct / always / on_error 之一"
		}
		if mode == "always" && proxy == "" {
			return "proxy_mode=always 但未配置 proxy"
		}
	}
	if v := cfg.GetOrNil("ctx"); !isBlankValue(v) {
		iv, ok := parseIntStrict(v)
		if !ok {
			return "ctx 须为整数"
		}
		if iv <= 0 {
			return "ctx 须为正整数"
		}
	}
	return ""
}

func (s *Server) registeredModelNames() map[string]bool {
	set := map[string]bool{}
	if s.Reg == nil {
		return set
	}
	if m := s.Reg.Models(); m != nil {
		for _, k := range m.Keys() {
			set[k] = true
		}
	}
	return set
}

func (s *Server) validateRouterCfg(cfg *registry.OrderedObject) string {
	registered := s.registeredModelNames()
	v := cfg.GetOrNil("tiers")
	arr, ok := v.([]any)
	if !ok || len(arr) == 0 {
		return "router tiers 须为非空列表（低→高，每项为已注册模型名）"
	}
	var missing []string
	for _, item := range arr {
		name, ok := item.(string)
		if !ok || strings.TrimSpace(name) == "" {
			return "router tiers 须为非空列表（低→高，每项为已注册模型名）"
		}
		if !registered[strings.TrimSpace(name)] {
			missing = append(missing, strings.TrimSpace(name))
		}
	}
	if len(missing) > 0 {
		return "tiers 引用了未注册模型：" + strings.Join(missing, ", ")
	}
	if pv := cfg.GetOrNil("prefer"); pv != nil {
		if parr, ok := pv.([]any); ok {
			var pm []string
			for _, item := range parr {
				name, ok := item.(string)
				if ok && !registered[strings.TrimSpace(name)] {
					pm = append(pm, strings.TrimSpace(name))
				}
			}
			if len(pm) > 0 {
				return "prefer 引用了未注册模型：" + strings.Join(pm, ", ")
			}
		}
	}
	return ""
}

func validateCostCfg(cost any) string {
	if cost == nil {
		return ""
	}
	co, ok := cost.(*registry.OrderedObject)
	if !ok {
		return "cost 须为对象"
	}
	for _, k := range []string{"input", "output", "cache_read", "cache_write", "reasoning", "input_audio"} {
		v := co.GetOrNil(k)
		if isBlankValue(v) {
			continue
		}
		f, ok := parseFloatStrict(v)
		if !ok || math.IsNaN(f) || math.IsInf(f, 0) || f < 0 {
			return "cost." + k + " 须为非负有限数"
		}
	}
	if v := co.GetOrNil("currency"); !isBlankValue(v) {
		s := strings.TrimSpace(pyStrAny(v))
		if !reCurrency.MatchString(s) {
			return "cost.currency 须为 3 位币种代码（如 CNY/USD）"
		}
	}
	if v := co.GetOrNil("time_tz"); !isBlankValue(v) {
		s, ok := v.(string)
		if !ok {
			return "cost.time_tz 须为时区名（如 Asia/Shanghai）"
		}
		tz := strings.TrimSpace(s)
		if tz == "" {
			return "cost.time_tz 无效：'" + tz + "'"
		}
		if _, err := time.LoadLocation(tz); err != nil {
			return "cost.time_tz 无效：'" + tz + "'"
		}
	}
	if v := co.GetOrNil("holidays"); v != nil {
		arr, ok := v.([]any)
		if !ok {
			return "cost.holidays 须为 YYYY-MM-DD 日期数组"
		}
		for _, item := range arr {
			hs, ok := item.(string)
			if !ok || !reHoliday.MatchString(hs) {
				return "cost.holidays 含无效日期：" + pyRepr(pyStrAny(item)) + "（须 YYYY-MM-DD）"
			}
		}
	}
	if v := co.GetOrNil("time_tiers"); v != nil {
		arr, ok := v.([]any)
		if !ok {
			return "cost.time_tiers 须为数组"
		}
		if len(arr) > 32 {
			return "cost.time_tiers 最多 32 条"
		}
		defaults := 0
		for i, item := range arr {
			prefix := "cost.time_tiers[" + strconv.Itoa(i) + "]"
			t, ok := item.(*registry.OrderedObject)
			if !ok || t == nil {
				return prefix + " 须为对象"
			}
			isDef := isTruthy(t.GetOrNil("default"))
			if isDef {
				defaults++
				if !isBlankValue(t.GetOrNil("start")) || !isBlankValue(t.GetOrNil("end")) {
					return prefix + " 兜底时段（default:true）不得同时设 start/end"
				}
			} else {
				st := strings.TrimSpace(pyStrAny(t.GetOrNil("start")))
				en := strings.TrimSpace(pyStrAny(t.GetOrNil("end")))
				if !reHHMM.MatchString(st) || !reHHMM.MatchString(en) {
					return prefix + " 须有 start/end（HH:MM）或标记 default:true"
				}
				if st == en {
					return prefix + " start 与 end 不得相同"
				}
			}
			if dv, ok := t.Get("days"); ok && dv != nil {
				days, ok := dv.([]any)
				if !ok {
					return prefix + ".days 须为 0-6 数组（0=周一）"
				}
				for _, d := range days {
					iv, ok := parseIntStrict(d)
					if !ok || iv < 0 || iv > 6 {
						return prefix + ".days 须为 0-6 数组（0=周一）"
					}
				}
			}
			if mv, ok := t.Get("multiplier"); ok {
				f, ok := parseFloatStrict(mv)
				if !ok || math.IsNaN(f) || math.IsInf(f, 0) || f <= 0 {
					return prefix + ".multiplier 须为正数"
				}
			}
			if pv, ok := t.Get("prices"); ok && pv != nil {
				po, ok := pv.(*registry.OrderedObject)
				if !ok {
					return prefix + ".prices 须为对象"
				}
				for _, pk := range po.Keys() {
					f, ok := parseFloatStrict(po.GetOrNil(pk))
					if !ok || math.IsNaN(f) || math.IsInf(f, 0) || f < 0 {
						return prefix + ".prices." + pk + " 须为非负有限数"
					}
				}
			}
		}
		if defaults > 1 {
			return "cost.time_tiers 最多一个 default:true 兜底时段"
		}
	}
	return ""
}

func pyRepr(s string) string {
	return "'" + strings.ReplaceAll(s, "'", "\\'") + "'"
}

func pyListRepr(items []string) string {
	quoted := make([]string, len(items))
	for i, it := range items {
		quoted[i] = pyRepr(it)
	}
	return "[" + strings.Join(quoted, ", ") + "]"
}

func (s *Server) validateModelOp(core, name string, cfgRaw any, isImage bool) string {
	if name == "" || strings.Contains(name, "/") {
		return "name 必填且不可含 /"
	}
	if core == "remove" {
		return ""
	}
	cfg, ok := cfgRaw.(*registry.OrderedObject)
	if !ok || cfg == nil || cfg.Len() == 0 {
		return "cfg 须为非空对象"
	}
	if msg := validateKeyPaths(cfg); msg != "" {
		return msg
	}
	if msg := validateCostCfg(cfg.GetOrNil("cost")); msg != "" {
		return msg
	}
	if v := cfg.GetOrNil("display_name"); v != nil {
		dn, ok := v.(string)
		if !ok || utf8.RuneCountInString(dn) > 200 {
			return "display_name 须为字符串（≤200 字符）"
		}
	}
	backendKind := strings.ToLower(strings.TrimSpace(pyStrAny(cfg.GetOrNil("backend"))))
	if (backendKind == "online" || backendKind == "auto") && !isImage {
		if msg := validateOnlineCfg(cfg, false); msg != "" {
			return msg
		}
	}
	if isImage {
		if base := strings.TrimSpace(pyStrAny(cfg.GetOrNil("base_url"))); base != "" {
			if msg := validateOnlineCfg(cfg, true); msg != "" {
				return msg
			}
		}
	}
	if (backendKind == "router" || backendKind == "auto") && !isImage {
		if msg := s.validateRouterCfg(cfg); msg != "" {
			return msg
		}
	}
	if msg := validateReservedFields(cfg, name); msg != "" {
		return msg
	}
	for _, key := range []string{"ctx", "max_output", "rpm", "tpm", "concurrency"} {
		v := cfg.GetOrNil(key)
		if isBlankValue(v) {
			continue
		}
		f, ok := parseFloatStrict(v)
		if !ok {
			return key + " 须为数字"
		}
		if math.IsNaN(f) || math.IsInf(f, 0) || f < 0 {
			return key + " 须为非负有限数"
		}
	}
	return ""
}

// ---- GET /api/ui/registry ----

func (s *Server) handleRegistryGet(w http.ResponseWriter, r *http.Request) {
	data := registry.NewOrderedObject()
	if s.Reg != nil && s.Reg.Data != nil {
		data = s.Reg.Data.Clone()
	}
	var tags []string
	if teams, ok := s.Reg.Get("teams").(*registry.OrderedObject); ok && teams != nil {
		for _, name := range teams.Keys() {
			entry, ok := teams.GetObj(name)
			if !ok || entry == nil {
				continue
			}
			kind, _ := entry.GetString("kind")
			if kind == "tag" {
				tags = append(tags, name)
			}
		}
	}
	sort.Strings(tags)
	_, hasOnlineGroups := data.Get("online_groups")
	if len(tags) > 0 || hasOnlineGroups {
		og := make([]any, len(tags))
		for i, t := range tags {
			og[i] = t
		}
		data.Set("online_groups", og)
	}
	runtime := registry.NewOrderedObject()
	if s.Reg != nil {
		if models := s.Reg.Models(); models != nil {
			for _, name := range models.Keys() {
				runtime.Set(name, s.backendRuntime(name))
			}
		}
	}
	root := orderedKV("registry", data, "runtime", runtime)
	body, err := compactJSON(root)
	if err != nil {
		writeErr(w, http.StatusInternalServerError, "json encode error")
		return
	}
	writeJSONETag(w, r, body)
}

func (s *Server) handleRegistryPost(w http.ResponseWriter, r *http.Request) {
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
	op := strings.TrimSpace(pyStrAny(body.GetOrNil("op")))
	name := strings.TrimSpace(pyStrAny(body.GetOrNil("name")))

	if s.Reg.ReadOnly() {
		writeReadOnly(w)
		return
	}

	// 1. set-tool-mode
	if op == "set-tool-mode" {
		mode := strings.TrimSpace(pyStrAny(body.GetOrNil("mode")))
		if mode != "inject" && mode != "passthrough" && mode != "none" {
			writeErr(w, http.StatusBadRequest, "mode 须为 inject|passthrough|none")
			return
		}
		if err := s.Reg.SetToolMode(mode); err != nil {
			writeRegistryOpError(w, err)
			return
		}
		backup, err := s.Reg.Save()
		if err != nil {
			writeSaveError(w, err)
			return
		}
		writeJSON(w, http.StatusOK, orderedKV(
			"ok", true, "op", op, "tool_mode", mode, "backup", backup))
		return
	}

	// 2. meta ops
	switch op {
	case "add-online-group", "remove-online-group", "rename-group",
		"clone-group", "save-template", "remove-template":
		if name == "" {
			writeErr(w, http.StatusBadRequest, "name 必填")
			return
		}
		if err := s.Reg.MetaOp(op, name, body); err != nil {
			writeRegistryOpError(w, err)
			return
		}
		backup, err := s.Reg.Save()
		if err != nil {
			writeSaveError(w, err)
			return
		}
		writeJSON(w, http.StatusOK, orderedKV(
			"ok", true, "op", op, "name", name, "backup", backup))
		return
	}

	// 3. model ops
	isImage := strings.HasSuffix(op, "-image-model")
	core := op
	if isImage {
		core = strings.TrimSuffix(op, "-image-model")
	} else if strings.HasSuffix(op, "-model") {
		core = strings.TrimSuffix(op, "-model")
	}
	if core != "add" && core != "update" && core != "remove" {
		writeErr(w, http.StatusBadRequest, "unknown op "+pyRepr(op))
		return
	}
	rawCfg := body.GetOrNil("cfg")
	cfg, cfgOK := rawCfg.(*registry.OrderedObject)
	if rawCfg == nil {
		cfg = registry.NewOrderedObject()
		cfgOK = true
	}
	var cfgArg any
	if cfgOK {
		cfgArg = cfg
	} else {
		cfgArg = rawCfg
	}
	if msg := s.validateModelOp(core, name, cfgArg, isImage); msg != "" {
		writeErr(w, http.StatusBadRequest, msg)
		return
	}

	if isImage {
		if msg := s.applyImageModelOp(core, name, cfg); msg != "" {
			status := http.StatusConflict
			if strings.HasSuffix(msg, "不在 image_models") {
				status = http.StatusNotFound
			}
			writeErr(w, status, msg)
			return
		}
		backup, err := s.Reg.Save()
		if err != nil {
			writeSaveError(w, err)
			return
		}
		writeJSON(w, http.StatusOK, orderedKV(
			"ok", true, "op", core+"-image-model", "name", name,
			"section", "image_models", "backup", backup))
		return
	}

	// model ops (non-image)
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
	if err := s.applyModelOp(core, name, cfg); err != nil {
		writeRegistryOpErrorForModel(w, err, name)
		return
	}
	// Best-effort stop a running backend when the model is removed.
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

func (s *Server) applyImageModelOp(core, name string, cfg *registry.OrderedObject) string {
	switch core {
	case "add":
		if imgs, ok := s.Reg.Get("image_models").(*registry.OrderedObject); ok && imgs != nil {
			if _, exists := imgs.Get(name); exists {
				return name + " 已存在于 image_models"
			}
		}
		if err := s.Reg.AddImageModel(name, cfg); err != nil {
			return err.Error()
		}
	case "update":
		if objs, ok := s.Reg.Get("image_models").(*registry.OrderedObject); !ok || objs == nil {
			return name + " 不在 image_models"
		} else if _, exists := objs.Get(name); !exists {
			return name + " 不在 image_models"
		}
		if err := s.Reg.UpdateImageModel(name, cfg); err != nil {
			return err.Error()
		}
	case "remove":
		if objs, ok := s.Reg.Get("image_models").(*registry.OrderedObject); !ok || objs == nil {
			return name + " 不在 image_models"
		} else if _, exists := objs.Get(name); !exists {
			return name + " 不在 image_models"
		}
		if err := s.Reg.RemoveImageModel(name); err != nil {
			return err.Error()
		}
	}
	return ""
}

func (s *Server) applyModelOp(core, name string, cfg *registry.OrderedObject) error {
	switch core {
	case "add":
		return s.Reg.AddModel(name, cfg)
	case "update":
		return s.Reg.UpdateModel(name, cfg)
	case "remove":
		return s.Reg.RemoveModel(name)
	}
	return nil
}

func writeRegistryOpError(w http.ResponseWriter, err error) {
	status := registryErrorStatus(err)
	writeErr(w, status, err.Error())
}

func writeRegistryOpErrorForModel(w http.ResponseWriter, err error, name string) {
	var c *registry.ConflictError
	if errors.As(err, &c) {
		msg := c.Msg
		if msg == "" {
			msg = name
		}
		if msg == name {
			msg = name + " 已存在"
		}
		writeErr(w, http.StatusConflict, msg)
		return
	}
	var m *registry.MissingError
	if errors.As(err, &m) {
		msg := m.Msg
		if msg == "" || msg == name {
			msg = name + " 不在 models"
		}
		writeErr(w, http.StatusNotFound, msg)
		return
	}
	writeRegistryOpError(w, err)
}

// ---- runtime helper ----

func (s *Server) backendRuntime(name string) *registry.OrderedObject {
	o := registry.NewOrderedObject()
	o.Set("static", false)
	o.Set("online", false)
	o.Set("running", false)
	o.Set("port", nil)
	o.Set("active", false)
	o.Set("idle_seconds", nil)
	o.Set("cooldown_seconds", 0.0)
	o.Set("pid", nil)
	backendKind := ""
	if s.Reg != nil {
		if models := s.Reg.Models(); models != nil {
			if cfg, ok := models.GetObj(name); ok && cfg != nil {
				backendKind = strings.ToLower(strings.TrimSpace(pyStrAny(cfg.GetOrNil("backend"))))
			}
		}
	}
	isStatic := backendKind == "static"
	isOnline := backendKind == "online"
	o.Set("static", isStatic)
	o.Set("online", isOnline)
	o.Set("running", isStatic)
	if s.Backends == nil {
		return o
	}
	var st *backendState
	for _, b := range s.Backends.List() {
		if b.Name == name {
			cp := b
			st = &cp
			break
		}
	}
	if st == nil {
		return o
	}
	o.Set("running", isStatic || st.Alive)
	if st.Port > 0 {
		o.Set("port", st.Port)
	}
	o.Set("active", st.Active > 0)
	if !st.LastUsed.IsZero() {
		sec := time.Since(st.LastUsed).Seconds()
		if sec < 0 {
			sec = 0
		}
		o.Set("idle_seconds", math.Round(sec*10)/10)
	}
	o.Set("cooldown_seconds", 0.0)
	if st.Alive && st.PID > 0 {
		o.Set("pid", st.PID)
	}
	return o
}

// backendState is a local alias to keep the helper readable.
type backendState = backendmgr.BackendState
