package registry

import (
	"errors"
	"fmt"
	"log"
	"os"
	"path/filepath"
	"sort"
	"strings"
	"sync"
	"time"
)

// CurrentSchemaVersion is the data-plane contract version written into
// data["version"] on save (gateway/registry.py CURRENT_SCHEMA_VERSION = 1).
const CurrentSchemaVersion = 1

// ModalityToolModes lists the accepted tool_mode values.
var ModalityToolModes = []string{"inject", "passthrough", "none"}

// ConflictError maps to HTTP 409 (name already exists).
type ConflictError struct{ Msg string }

func (e *ConflictError) Error() string { return e.Msg }

// MissingError maps to HTTP 404 (name does not exist).
type MissingError struct{ Msg string }

func (e *MissingError) Error() string { return e.Msg }

// FrozenError is returned when a model child overrides a FROZEN field.
type FrozenError struct{ Msg string }

func (e *FrozenError) Error() string { return e.Msg }

// ValueError mirrors Python ValueError (HTTP 400).
type ValueError struct{ Msg string }

func (e *ValueError) Error() string { return e.Msg }

// nowFunc is overridable in tests for deterministic backup stamps.
var nowFunc = time.Now

func stamp() string {
	return nowFunc().Format("20060102-150405")
}

// Registry is the in-memory registry document plus save/mutation semantics.
type Registry struct {
	Path       string
	Data       *OrderedObject
	Version    int
	LastBackup string

	mu           sync.Mutex
	readOnly     bool
	derivedValid bool
}

// New wraps a parsed document for path.
func New(path string, data *OrderedObject) (*Registry, error) {
	if data == nil {
		data = NewOrderedObject()
	}
	r := &Registry{Path: path, Data: data}
	if raw, ok := data.Get("version"); ok {
		r.Version = parseVersion(raw)
	}
	if r.HasProviders() {
		if err := r.validateOverrides(); err != nil {
			return nil, err
		}
	}
	return r, nil
}

func parseVersion(raw any) int {
	// Python: _v if isinstance(_v, int) and _v >= 0 else 0.
	// A json.Number carrying a fraction/exponent is not an int literal.
	switch t := raw.(type) {
	case int:
		if t >= 0 {
			return t
		}
	case int64:
		if t >= 0 {
			return int(t)
		}
	case float64:
		// A Go-created integral float is Python float, not int, so reject.
		return 0
	case jsonNumberStringer:
		s := t.String()
		if strings.ContainsAny(s, ".eE") {
			return 0
		}
		var v int
		if _, err := fmt.Sscanf(s, "%d", &v); err == nil && v >= 0 {
			return v
		}
	}
	return 0
}

// jsonNumberStringer lets parseVersion avoid a hard dependency on the
// encoding/json import name in this file.
type jsonNumberStringer interface{ String() string }

// Load reads and parses a registry document. Error texts mirror
// gateway.registry.load().
func Load(path string) (*Registry, error) {
	raw, err := os.ReadFile(path)
	if err != nil {
		return nil, fmt.Errorf("registry 不可读 %s: %v", path, err)
	}
	obj, err := DecodeOrderedBytes(raw)
	if err != nil {
		if errors.Is(err, ErrNotObject) {
			return nil, fmt.Errorf("registry 顶层必须是对象 %s", path)
		}
		return nil, fmt.Errorf("registry JSON 损坏 %s: %v", path, err)
	}
	return New(path, obj)
}

// HasProviders reports whether the document is v2 (has a "providers" key).
func (r *Registry) HasProviders() bool {
	if r == nil || r.Data == nil {
		return false
	}
	_, ok := r.Data.Get("providers")
	return ok
}

// ReadOnly reports whether the process failed to acquire the single-writer lock.
func (r *Registry) ReadOnly() bool {
	r.mu.Lock()
	defer r.mu.Unlock()
	return r.readOnly
}

// SetReadOnly toggles the read-only flag (used when AcquireLock fails).
func (r *Registry) SetReadOnly(v bool) {
	r.mu.Lock()
	defer r.mu.Unlock()
	r.readOnly = v
}

// Get returns data[key] or nil when absent.
func (r *Registry) Get(key string) any {
	v, _ := r.Data.Get(key)
	return v
}

// GetOr returns data[key] or def when absent.
func (r *Registry) GetOr(key string, def any) any {
	if v, ok := r.Data.Get(key); ok {
		return v
	}
	return def
}

// Set stores data[key] = value (matching Registry.__setitem__ invalidation).
func (r *Registry) Set(key string, value any) {
	r.Data.Set(key, value)
	r.derivedValid = false
}

func (r *Registry) backupPath() string {
	st := stamp()
	dir := filepath.Dir(r.Path)
	base := filepath.Base(r.Path)
	bak := filepath.Join(dir, base+".bak-"+st)
	n := 1
	for {
		if _, err := os.Stat(bak); err != nil {
			return bak
		}
		bak = filepath.Join(dir, fmt.Sprintf("%s.bak-%s-%d", base, st, n))
		n++
	}
}

// Save mirrors Registry.save(): v2 re-split first, backup old text, enforce
// version rules, atomic tmp+rename with rollback of the in-memory version on
// failure, prune backups to the newest 10 and return the backup path (or "").
func (r *Registry) Save() (string, error) {
	r.mu.Lock()
	defer r.mu.Unlock()
	if r.HasProviders() {
		r.resplitV2()
	}
	r.derivedValid = false
	r.LastBackup = ""
	if info, err := os.Stat(r.Path); err == nil && !info.IsDir() {
		raw, err := os.ReadFile(r.Path)
		if err != nil {
			return "", err
		}
		bak := r.backupPath()
		if err := os.WriteFile(bak, raw, 0o644); err != nil {
			return "", err
		}
		r.LastBackup = bak
	}
	oldVersion := r.Version
	oldVersionPresent := false
	var oldVersionVal any
	if v, ok := r.Data.Get("version"); ok {
		oldVersionPresent = true
		oldVersionVal = v
	}
	if r.Version > CurrentSchemaVersion {
		log.Printf("[registry] save(): registry version=%d > CURRENT=%d，保持版本不递增（避免伪装更高版本）",
			r.Version, CurrentSchemaVersion)
	} else {
		r.Version++
		r.Data.Set("version", r.Version)
	}
	dir := filepath.Dir(r.Path)
	tmp := filepath.Join(dir, "."+filepath.Base(r.Path)+".tmp")
	rollback := func() {
		r.Version = oldVersion
		if oldVersionPresent {
			r.Data.Set("version", oldVersionVal)
		} else {
			r.Data.Delete("version")
		}
		r.derivedValid = false
		_ = os.Remove(tmp)
	}
	text, err := MarshalOrdered(r.Data)
	if err != nil {
		rollback()
		return "", err
	}
	if err := os.WriteFile(tmp, text, 0o644); err != nil {
		rollback()
		return "", err
	}
	if err := os.Rename(tmp, r.Path); err != nil {
		rollback()
		return "", err
	}
	r.pruneBackups(10)
	return r.LastBackup, nil
}

// pruneBackups keeps the newest keep files matching <name>.bak-* by mtime.
func (r *Registry) pruneBackups(keep int) {
	dir := filepath.Dir(r.Path)
	base := filepath.Base(r.Path)
	entries, err := os.ReadDir(dir)
	if err != nil {
		return
	}
	type item struct {
		path string
		mod  time.Time
	}
	var baks []item
	prefix := base + ".bak-"
	for _, e := range entries {
		if e.IsDir() || !strings.HasPrefix(e.Name(), prefix) {
			continue
		}
		info, err := e.Info()
		if err != nil {
			continue
		}
		baks = append(baks, item{filepath.Join(dir, e.Name()), info.ModTime()})
	}
	sort.SliceStable(baks, func(i, j int) bool {
		return baks[i].mod.After(baks[j].mod)
	})
	for i := keep; i < len(baks); i++ {
		_ = os.Remove(baks[i].path)
	}
}

// SetDefault sets data["default"] after checking the model exists.
func (r *Registry) SetDefault(name string) error {
	if _, ok := r.Models().Get(name); !ok {
		return &MissingError{Msg: "unknown model " + name}
	}
	r.Data.Set("default", name)
	return nil
}

// SetToolMode validates mode against ModalityToolModes and stores tool_mode.
func (r *Registry) SetToolMode(mode string) error {
	ok := false
	for _, m := range ModalityToolModes {
		if m == mode {
			ok = true
			break
		}
	}
	if !ok {
		return &ValueError{Msg: "mode 须为 inject|passthrough|none"}
	}
	r.Data.Set("tool_mode", mode)
	return nil
}

// AddImageModel adds a top-level image_models entry.
func (r *Registry) AddImageModel(name string, cfg *OrderedObject) error {
	table, ok := r.Data.GetObj("image_models")
	if !ok {
		table = NewOrderedObject()
		r.Data.Set("image_models", table)
	}
	if _, exists := table.Get(name); exists {
		return &ConflictError{Msg: name + " 已存在于 image_models"}
	}
	table.Set(name, CloneValue(cfg))
	return nil
}

// UpdateImageModel replaces a top-level image_models entry.
func (r *Registry) UpdateImageModel(name string, cfg *OrderedObject) error {
	table, ok := r.Data.GetObj("image_models")
	if !ok {
		return &MissingError{Msg: name + " 不在 image_models"}
	}
	if _, exists := table.Get(name); !exists {
		return &MissingError{Msg: name + " 不在 image_models"}
	}
	table.Set(name, CloneValue(cfg))
	return nil
}

// RemoveImageModel deletes a top-level image_models entry.
func (r *Registry) RemoveImageModel(name string) error {
	table, ok := r.Data.GetObj("image_models")
	if !ok {
		return &MissingError{Msg: name + " 不在 image_models"}
	}
	if !table.Delete(name) {
		return &MissingError{Msg: name + " 不在 image_models"}
	}
	return nil
}

// MetaOp implements the registry meta operations
// (add-online-group/remove-online-group/rename-group/clone-group/
// save-template/remove-template). Callers persist via Save().
func (r *Registry) MetaOp(op, name string, body *OrderedObject) error {
	if name == "" {
		return &ValueError{Msg: "name 必填"}
	}
	if body == nil {
		body = NewOrderedObject()
	}
	bodyTo := ""
	if v, ok := body.Get("to"); ok && v != nil {
		bodyTo = strings.TrimSpace(fmt.Sprint(v))
	}
	switch op {
	case "add-online-group":
		teams, _ := r.Data.GetObj("teams")
		if teams == nil {
			teams = NewOrderedObject()
			r.Data.Set("teams", teams)
		}
		if entry, ok := teams.GetObj(name); ok {
			if kind, _ := entry.GetString("kind"); kind == "tag" {
				return &ConflictError{Msg: "在线组 " + name + " 已存在"}
			}
		}
		entry := NewOrderedObject()
		entry.Set("kind", "tag")
		entry.Set("name", name)
		entry.Set("passthrough", true)
		entry.Set("members", []any{})
		teams.Set(name, entry)
	case "remove-online-group":
		teams, ok := r.Data.GetObj("teams")
		entry, eok := teams.GetObj(name)
		if !ok || !eok {
			return &MissingError{Msg: "在线组 " + name + " 不存在"}
		}
		if kind, _ := entry.GetString("kind"); kind != "tag" {
			return &MissingError{Msg: "在线组 " + name + " 不存在"}
		}
		teams.Delete(name)
		if models, ok := r.Data.GetObj("models"); ok {
			for _, mk := range models.Keys() {
				cfg, _ := models.GetObj(mk)
				if cfg == nil {
					continue
				}
				if g, _ := cfg.GetString("group"); g == name {
					cfg.Delete("group")
				}
			}
		}
	case "rename-group":
		teams, ok := r.Data.GetObj("teams")
		entry, eok := teams.GetObj(name)
		if !ok || !eok {
			return &MissingError{Msg: "在线组 " + name + " 不存在"}
		}
		if kind, _ := entry.GetString("kind"); kind != "tag" {
			return &MissingError{Msg: "在线组 " + name + " 不存在"}
		}
		if bodyTo == "" || bodyTo == name {
			return &ValueError{Msg: "新组名须非空且不同于原名"}
		}
		if !validGroupName(bodyTo) {
			return &ValueError{Msg: "组名只允许 字/数/下划线/连字符（1-40）"}
		}
		if _, exists := teams.Get(bodyTo); exists {
			return &ConflictError{Msg: "组 " + bodyTo + " 已存在"}
		}
		newEntry := entry.Clone()
		newEntry.Set("name", bodyTo)
		teams.Delete(name)
		teams.Set(bodyTo, newEntry)
		if models, ok := r.Data.GetObj("models"); ok {
			for _, mk := range models.Keys() {
				cfg, _ := models.GetObj(mk)
				if cfg == nil {
					continue
				}
				if g, _ := cfg.GetString("group"); g == name {
					cfg.Set("group", bodyTo)
				}
			}
		}
	case "clone-group":
		teams, ok := r.Data.GetObj("teams")
		entry, eok := teams.GetObj(name)
		if !ok || !eok {
			return &MissingError{Msg: "在线组 " + name + " 不存在"}
		}
		if kind, _ := entry.GetString("kind"); kind != "tag" {
			return &MissingError{Msg: "在线组 " + name + " 不存在"}
		}
		if bodyTo == "" || bodyTo == name {
			return &ValueError{Msg: "新组名须非空且不同于原名"}
		}
		if !validGroupName(bodyTo) {
			return &ValueError{Msg: "组名只允许 字/数/下划线/连字符（1-40）"}
		}
		if _, exists := teams.Get(bodyTo); exists {
			return &ConflictError{Msg: "组 " + bodyTo + " 已存在"}
		}
		newEntry := entry.Clone()
		newEntry.Set("name", bodyTo)
		teams.Set(bodyTo, newEntry)
		if copyMembers, _ := body.GetBool("copy_members"); copyMembers {
			if models, ok := r.Data.GetObj("models"); ok {
				for _, mk := range models.Keys() {
					cfg, _ := models.GetObj(mk)
					if cfg == nil {
						continue
					}
					if g, _ := cfg.GetString("group"); g == name {
						cfg.Set("group", bodyTo)
					}
				}
			}
		}
	case "save-template":
		fields, ok := body.GetObj("fields")
		if !ok {
			fields, ok = body.GetObj("cfg")
		}
		if !ok || fields.Len() == 0 {
			return &ValueError{Msg: "fields 须为非空对象"}
		}
		templates, _ := r.Data.GetObj("templates")
		if templates == nil {
			templates = NewOrderedObject()
			r.Data.Set("templates", templates)
		}
		typ := "online"
		if v, ok := body.Get("type"); ok && v != nil {
			typ = fmt.Sprint(v)
			if typ == "" {
				typ = "online"
			}
		}
		note := ""
		if v, ok := body.Get("note"); ok && v != nil {
			note = fmt.Sprint(v)
		}
		entry := NewOrderedObject()
		entry.Set("type", typ)
		entry.Set("fields", fields.Clone())
		entry.Set("note", note)
		templates.Set(name, entry)
	case "remove-template":
		templates, ok := r.Data.GetObj("templates")
		if !ok {
			return &MissingError{Msg: "模板 " + name + " 不存在"}
		}
		if !templates.Delete(name) {
			return &MissingError{Msg: "模板 " + name + " 不存在"}
		}
	default:
		return &ValueError{Msg: fmt.Sprintf("unknown meta op '%s'", op)}
	}
	r.derivedValid = false
	return nil
}

// validGroupName matches Python re.fullmatch(r"[\w\u4e00-\u9fa5-]{1,40}", to):
// word chars (ASCII letters/digits/_), CJK unified ideographs U+4E00..U+9FA5
// and hyphen, length 1..40 runes.
func validGroupName(s string) bool {
	runes := []rune(s)
	if len(runes) < 1 || len(runes) > 40 {
		return false
	}
	for _, c := range runes {
		switch {
		case c == '_' || c == '-':
		case c >= '0' && c <= '9':
		case c >= 'a' && c <= 'z':
		case c >= 'A' && c <= 'Z':
		case c >= 0x4e00 && c <= 0x9fa5:
		default:
			return false
		}
	}
	return true
}
