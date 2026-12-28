// Package store is the Go port of net/store.py: configuration and runtime
// state persistence for NekoRouter.
//
// Responsibilities (identical to the Python module):
//   - read/validate ~/.config/nekorouter/config.yaml, generating the built-in
//     template (dir 0700, file 0600) when missing;
//   - create the runtime directory tree ~/.local/share/nekorouter/{mihomo,logs,run};
//   - read/write ~/.local/share/nekorouter/run/state.json (0600): msg_seq is
//     monotonically increasing and secret is generated once and persisted.
//
// The module contains no business logic: it starts no process, makes no
// network request and wires no logger.
package store

import (
	"bytes"
	"crypto/rand"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"os"
	"path/filepath"
	"reflect"
	"sort"
	"strconv"
	"strings"

	"gopkg.in/yaml.v3"
)

// --- Constants (net/store.py:73-99) -----------------------------------------

const (
	AppName        = "nekorouter"
	ConfigFilename = "config.yaml"
	StateFilename  = "state.json"

	// DirectBinding is the reserved binding name meaning "direct connection"
	// (no listener is generated for it).
	DirectBinding = "direct"
	// MuseBinding is the binding built into the template for muse-* models.
	MuseBinding = "muse"
	// PoolAuto asks the nodeguard failover pool for its head node.
	PoolAuto = "pool:auto"
	// MuseProbeOnDemand is the only accepted health.muse_probe value.
	MuseProbeOnDemand = "on-demand"

	DirMode  os.FileMode = 0o700
	FileMode os.FileMode = 0o600

	// NewStateMsgSeq is the msg_seq start of a brand new state.
	NewStateMsgSeq int64 = 0
)

var (
	logLevels      = []string{"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"}
	loopbackListen = []string{"127.0.0.1", "::1", "localhost"}
	// RuntimeSubdirs are created under data_dir() by EnsureRuntimeDirs.
	RuntimeSubdirs = []string{"mihomo", "logs", "run"}
	// UserOwnedSections are taken wholesale from the config file, never merged
	// with defaults (so users can clear models/bindings/nodes/subscriptions).
	UserOwnedSections = []string{"models", "bindings", "nodes", "subscriptions"}
	// LoopbackListen is the whitelist for router.listen.
	LoopbackListen = loopbackListen
)

// defaultSectionOrder mirrors the insertion order of DEFAULT_CONFIG.
var defaultSectionOrder = []string{
	"router", "models", "bindings", "nodes", "subscriptions", "api_keys",
	"attach", "health", "privacy", "logging", "cache", "notify",
}

// nestedKeyOrder mirrors the insertion order inside DEFAULT_CONFIG sections.
var nestedKeyOrder = map[string][]string{
	"router":   {"listen", "port", "retry", "translate_responses", "passthrough_session_header"},
	"attach":   {"port", "path"},
	"health":   {"probe_interval", "pool_size", "muse_probe", "ip_ttl", "free_tier_rotate_ttl"},
	"privacy":  {"https_only", "body_variation", "per_ip_sessions", "redact_logs"},
	"logging":  {"level", "file", "console", "max_bytes", "backups"},
	"cache":    {"enabled", "ttl_seconds", "max_entries"},
	"notify":   {"enabled", "cooldown", "available_floor", "heartbeat_max_age", "morgue_ratio", "morgue_min_group", "gate3_failures"},
	"bindings": {"muse"},
}

// --- Errors (net/store.py:164-173) ------------------------------------------

// StoreError is the readable base error of the store layer.
type StoreError struct {
	Message string
}

func (e *StoreError) Error() string { return e.Message }

// ConfigError reports a missing/unreadable/corrupt/invalid configuration file.
type ConfigError struct {
	StoreError
}

// StateError reports an unreadable/corrupt/illegal runtime state file.
type StateError struct {
	StoreError
}

func configErrorf(format string, args ...any) *ConfigError {
	return &ConfigError{StoreError{Message: fmt.Sprintf(format, args...)}}
}

func stateErrorf(format string, args ...any) *StateError {
	return &StateError{StoreError{Message: fmt.Sprintf(format, args...)}}
}

func storeErrorf(format string, args ...any) *StoreError {
	return &StoreError{Message: fmt.Sprintf(format, args...)}
}

// --- Default config (net/store.py:105-158) ---------------------------------

// DefaultConfig returns a fresh copy of the built-in 12-section template.
// Values mirror net/store.py DEFAULT_CONFIG key-by-key and value-by-value.
func DefaultConfig() map[string]any {
	return map[string]any{
		"router": map[string]any{
			"listen":                     "127.0.0.1",
			"port":                       8317,
			"retry":                      2,
			"translate_responses":        false,
			"passthrough_session_header": false,
		},
		"models": map[string]any{},
		"bindings": map[string]any{
			"muse": map[string]any{"node": ""},
		},
		"nodes":         []any{},
		"subscriptions": []any{},
		"api_keys":      []any{},
		"attach": map[string]any{
			"port": 8318,
			"path": "",
		},
		"health": map[string]any{
			"probe_interval":       600,
			"pool_size":            5,
			"muse_probe":           "on-demand",
			"ip_ttl":               600,
			"free_tier_rotate_ttl": 3600,
		},
		"privacy": map[string]any{
			"https_only":      true,
			"body_variation":  true,
			"per_ip_sessions": true,
			"redact_logs":     true,
		},
		"logging": map[string]any{
			"level":     "INFO",
			"file":      true,
			"console":   true,
			"max_bytes": 5242880,
			"backups":   3,
		},
		"cache": map[string]any{
			"enabled":     false,
			"ttl_seconds": 3600,
			"max_entries": 256,
		},
		"notify": map[string]any{
			"enabled":           true,
			"cooldown":          300.0,
			"available_floor":   1,
			"heartbeat_max_age": 90.0,
			"morgue_ratio":      0.5,
			"morgue_min_group":  2,
			"gate3_failures":    3,
		},
	}
}

// --- Paths (net/store.py:179-216) -------------------------------------------

func homeDir() string {
	home, err := os.UserHomeDir()
	if err != nil {
		return ""
	}
	return home
}

// ConfigDir returns ~/.config/nekorouter.
func ConfigDir() string {
	return filepath.Join(homeDir(), ".config", AppName)
}

// ConfigPath returns ~/.config/nekorouter/config.yaml.
func ConfigPath() string {
	return filepath.Join(ConfigDir(), ConfigFilename)
}

// DataDir returns ~/.local/share/nekorouter.
func DataDir() string {
	return filepath.Join(homeDir(), ".local", "share", AppName)
}

// MihomoDir returns ~/.local/share/nekorouter/mihomo.
func MihomoDir() string {
	return filepath.Join(DataDir(), "mihomo")
}

// LogsDir returns ~/.local/share/nekorouter/logs.
func LogsDir() string {
	return filepath.Join(DataDir(), "logs")
}

// RunDir returns ~/.local/share/nekorouter/run.
func RunDir() string {
	return filepath.Join(DataDir(), "run")
}

// StatePath returns ~/.local/share/nekorouter/run/state.json.
func StatePath() string {
	return filepath.Join(RunDir(), StateFilename)
}

func expandUser(path string) string {
	if path == "~" {
		return homeDir()
	}
	if strings.HasPrefix(path, "~/") || strings.HasPrefix(path, "~\\") {
		return filepath.Join(homeDir(), path[2:])
	}
	return path
}

func resolvePath(path, fallback string) string {
	if path == "" {
		return fallback
	}
	return expandUser(path)
}

// --- Low-level helpers (net/store.py:222-280) -------------------------------

func typename(value any) string {
	switch value.(type) {
	case nil:
		return "空值(null)"
	case bool:
		return "布尔值"
	case int, int8, int16, int32, int64, uint, uint8, uint16, uint32, uint64:
		return "整数"
	case float32, float64:
		return "浮点数"
	case string:
		return "字符串"
	case json.Number:
		if isIntegerSyntax(string(value.(json.Number))) {
			return "整数"
		}
		return "浮点数"
	}
	rv := reflect.ValueOf(value)
	switch rv.Kind() {
	case reflect.Map:
		return "映射"
	case reflect.Slice, reflect.Array:
		return "列表"
	}
	return fmt.Sprintf("%T", value)
}

func isIntegerSyntax(s string) bool {
	if s == "" {
		return false
	}
	return !strings.ContainsAny(s, ".eE")
}

// asMap converts value to map[string]any, accepting map[any]any (YAML).
func asMap(value any) (map[string]any, bool) {
	switch m := value.(type) {
	case map[string]any:
		return m, true
	case map[any]any:
		out := make(map[string]any, len(m))
		for k, v := range m {
			ks, ok := k.(string)
			if !ok {
				return nil, false
			}
			out[ks] = v
		}
		return out, true
	}
	return nil, false
}

func asList(value any) ([]any, bool) {
	if value == nil {
		return nil, false
	}
	if list, ok := value.([]any); ok {
		return list, true
	}
	rv := reflect.ValueOf(value)
	if rv.Kind() != reflect.Slice && rv.Kind() != reflect.Array {
		return nil, false
	}
	out := make([]any, rv.Len())
	for i := 0; i < rv.Len(); i++ {
		out[i] = rv.Index(i).Interface()
	}
	return out, true
}

func asInt64(value any) (int64, bool) {
	switch v := value.(type) {
	case bool:
		return 0, false
	case int:
		return int64(v), true
	case int8:
		return int64(v), true
	case int16:
		return int64(v), true
	case int32:
		return int64(v), true
	case int64:
		return v, true
	case uint:
		if uint64(v) > uint64(1<<63-1) {
			return 0, false
		}
		return int64(v), true
	case uint8:
		return int64(v), true
	case uint16:
		return int64(v), true
	case uint32:
		return int64(v), true
	case uint64:
		if v > uint64(1<<63-1) {
			return 0, false
		}
		return int64(v), true
	case json.Number:
		s := string(v)
		if !isIntegerSyntax(s) {
			return 0, false
		}
		n, err := strconv.ParseInt(s, 10, 64)
		if err != nil {
			return 0, false
		}
		return n, true
	}
	return 0, false
}

func asFloat64(value any) (float64, bool) {
	switch v := value.(type) {
	case bool:
		return 0, false
	case int:
		return float64(v), true
	case int8:
		return float64(v), true
	case int16:
		return float64(v), true
	case int32:
		return float64(v), true
	case int64:
		return float64(v), true
	case uint:
		return float64(v), true
	case uint8:
		return float64(v), true
	case uint16:
		return float64(v), true
	case uint32:
		return float64(v), true
	case uint64:
		return float64(v), true
	case float32:
		return float64(v), true
	case float64:
		return v, true
	case json.Number:
		f, err := strconv.ParseFloat(string(v), 64)
		if err != nil {
			return 0, false
		}
		return f, true
	}
	return 0, false
}

func pyFloatRepr(f float64) string {
	if f != f {
		return "nan"
	}
	if f > 1.7976931348623157e308 {
		return "inf"
	}
	if f < -1.7976931348623157e308 {
		return "-inf"
	}
	abs := f
	if abs < 0 {
		abs = -abs
	}
	if abs == 0 || (abs >= 1e-4 && abs < 1e16) {
		s := strconv.FormatFloat(f, 'f', -1, 64)
		if !strings.Contains(s, ".") {
			s += ".0"
		}
		return s
	}
	s := strconv.FormatFloat(f, 'g', -1, 64)
	if !strings.ContainsAny(s, ".eE") {
		s += ".0"
	}
	return s
}

func pyStrRepr(s string) string {
	quote := byte('\'')
	if strings.ContainsRune(s, '\'') && !strings.ContainsRune(s, '"') {
		quote = '"'
	}
	var b strings.Builder
	b.WriteByte(quote)
	for _, r := range s {
		switch r {
		case '\\':
			b.WriteString(`\\`)
		case '\n':
			b.WriteString(`\n`)
		case '\r':
			b.WriteString(`\r`)
		case '\t':
			b.WriteString(`\t`)
		default:
			if r == rune(quote) {
				b.WriteByte('\\')
			}
			b.WriteRune(r)
		}
	}
	b.WriteByte(quote)
	return b.String()
}

func pyRepr(value any) string {
	switch v := value.(type) {
	case nil:
		return "None"
	case bool:
		if v {
			return "True"
		}
		return "False"
	case string:
		return pyStrRepr(v)
	case json.Number:
		return string(v)
	}
	if iv, ok := asInt64(value); ok {
		return strconv.FormatInt(iv, 10)
	}
	if fv, ok := asFloat64(value); ok {
		return pyFloatRepr(fv)
	}
	if list, ok := asList(value); ok {
		parts := make([]string, len(list))
		for i, item := range list {
			parts[i] = pyRepr(item)
		}
		return "[" + strings.Join(parts, ", ") + "]"
	}
	if m, ok := asMap(value); ok {
		keys := orderedKeys(m, nil)
		parts := make([]string, len(keys))
		for i, k := range keys {
			parts[i] = pyStrRepr(k) + ": " + pyRepr(m[k])
		}
		return "{" + strings.Join(parts, ", ") + "}"
	}
	return fmt.Sprintf("%v", value)
}

func pyNumberMsg(value any) string {
	if iv, ok := asInt64(value); ok {
		if _, isNum := value.(json.Number); isNum {
			return string(value.(json.Number))
		}
		return strconv.FormatInt(iv, 10)
	}
	if fv, ok := asFloat64(value); ok {
		if _, isNum := value.(json.Number); isNum {
			return string(value.(json.Number))
		}
		return pyFloatRepr(fv)
	}
	return pyRepr(value)
}

func ensureDir(path string, mode os.FileMode) error {
	if err := os.MkdirAll(path, mode); err != nil {
		return storeErrorf("无法创建/设置目录 %s（权限 %04o）：%v", path, mode.Perm(), err)
	}
	if err := os.Chmod(path, mode); err != nil {
		return storeErrorf("无法创建/设置目录 %s（权限 %04o）：%v", path, mode.Perm(), err)
	}
	return nil
}

// AtomicWrite writes text atomically (same-directory temp file + rename) and
// forces mode regardless of umask. The parent directory is created with 0700.
func AtomicWrite(path, text string, mode os.FileMode) error {
	parent := filepath.Dir(path)
	if err := ensureDir(parent, DirMode); err != nil {
		return err
	}
	tmp, err := os.CreateTemp(parent, "."+filepath.Base(path)+".*.tmp")
	if err != nil {
		return storeErrorf("无法创建临时文件（目录 %s）：%v", parent, err)
	}
	tmpName := tmp.Name()
	cleanup := func() {
		_ = os.Remove(tmpName)
	}
	if _, err := tmp.WriteString(text); err != nil {
		_ = tmp.Close()
		cleanup()
		return storeErrorf("无法写入临时文件 %s：%v", tmpName, err)
	}
	if err := tmp.Sync(); err != nil {
		_ = tmp.Close()
		cleanup()
		return storeErrorf("无法写入临时文件 %s：%v", tmpName, err)
	}
	if err := tmp.Close(); err != nil {
		cleanup()
		return storeErrorf("无法写入临时文件 %s：%v", tmpName, err)
	}
	if err := os.Chmod(tmpName, mode); err != nil {
		cleanup()
		return storeErrorf("无法设置文件权限 %s（权限 %04o）：%v", tmpName, mode.Perm(), err)
	}
	if err := os.Rename(tmpName, path); err != nil {
		cleanup()
		return storeErrorf("无法落盘 %s：%v", path, err)
	}
	if err := os.Chmod(path, mode); err != nil {
		return storeErrorf("无法设置文件权限 %s（权限 %04o）：%v", path, mode.Perm(), err)
	}
	return nil
}

// EnsureRuntimeDirs creates {mihomo,logs,run} under base (data_dir() when base
// is empty) with mode 0700 and returns the created paths.
func EnsureRuntimeDirs(base string) (map[string]string, error) {
	root := base
	if root == "" {
		root = DataDir()
	}
	created := make(map[string]string, len(RuntimeSubdirs))
	for _, name := range RuntimeSubdirs {
		target := filepath.Join(root, name)
		if err := ensureDir(target, DirMode); err != nil {
			return nil, err
		}
		created[name] = target
	}
	return created, nil
}

// --- Validation (net/store.py:286-507) --------------------------------------

func asMapErr(value any, where string, errs *[]string) map[string]any {
	if m, ok := asMap(value); ok {
		return m
	}
	*errs = append(*errs, fmt.Sprintf("%s 必须是映射，实际是 %s", where, typename(value)))
	return nil
}

func checkBool(value any, where string, errs *[]string) {
	if _, ok := value.(bool); !ok {
		*errs = append(*errs, fmt.Sprintf("%s 必须是布尔值（true/false），实际是 %s", where, typename(value)))
	}
}

func checkInt(value any, where string, errs *[]string, minimum, maximum *int64) {
	if value == nil {
		*errs = append(*errs, fmt.Sprintf("%s 缺失或为 null", where))
		return
	}
	iv, ok := asInt64(value)
	if !ok {
		*errs = append(*errs, fmt.Sprintf("%s 必须是整数，实际是 %s", where, typename(value)))
		return
	}
	if minimum != nil && iv < *minimum {
		*errs = append(*errs, fmt.Sprintf("%s=%d 小于下限 %d", where, iv, *minimum))
	}
	if maximum != nil && iv > *maximum {
		*errs = append(*errs, fmt.Sprintf("%s=%d 超过上限 %d", where, iv, *maximum))
	}
}

func checkNumber(value any, where string, errs *[]string, minimum, maximum *float64) {
	if value == nil {
		*errs = append(*errs, fmt.Sprintf("%s 缺失或为 null", where))
		return
	}
	fv, ok := asFloat64(value)
	if !ok {
		*errs = append(*errs, fmt.Sprintf("%s 必须是数值，实际是 %s", where, typename(value)))
		return
	}
	shown := pyNumberMsg(value)
	if minimum != nil && fv < *minimum {
		*errs = append(*errs, fmt.Sprintf("%s=%s 小于下限 %s", where, shown, formatBound(*minimum)))
	}
	if maximum != nil && fv > *maximum {
		*errs = append(*errs, fmt.Sprintf("%s=%s 超过上限 %s", where, shown, formatBound(*maximum)))
	}
}

func formatBound(f float64) string {
	return strconv.FormatFloat(f, 'g', -1, 64)
}

func int64Ptr(v int64) *int64       { return &v }
func float64Ptr(v float64) *float64 { return &v }

func sortedKeys(m map[string]any) []string {
	keys := make([]string, 0, len(m))
	for k := range m {
		keys = append(keys, k)
	}
	sort.Strings(keys)
	return keys
}

func pyStrListRepr(list []string) string {
	parts := make([]string, len(list))
	for i, s := range list {
		parts[i] = pyStrRepr(s)
	}
	return "[" + strings.Join(parts, ", ") + "]"
}

// ValidateConfig validates the whole configuration and returns a new copy of
// the same content. All problems are collected and reported at once through a
// ConfigError, mirroring net/store.py validate_config.
func ValidateConfig(config any) (map[string]any, error) {
	cfg, ok := asMap(config)
	if !ok {
		return nil, configErrorf("配置根必须是映射，实际是 %s", typename(config))
	}

	var errs []string
	knownSections := []string{"router", "models", "bindings", "nodes", "subscriptions", "health", "privacy", "logging"}
	for _, section := range knownSections {
		if _, exists := cfg[section]; !exists {
			errs = append(errs, fmt.Sprintf("缺少配置段 %s（删除 %s 可重建内置模板）", pyStrRepr(section), ConfigFilename))
		}
	}

	router := asMapErr(cfg["router"], "router", &errs)
	if router != nil {
		listen := router["listen"]
		listenStr, isStr := listen.(string)
		trimmed := strings.TrimSpace(listenStr)
		if !isStr || trimmed == "" {
			errs = append(errs, "router.listen 必须是非空字符串（只允许本机回环：127.0.0.1 / ::1 / localhost）")
		} else if !containsString(loopbackListen, trimmed) {
			errs = append(errs, fmt.Sprintf(
				"router.listen=%s 不是本机回环地址；本项目红线是所有监听只绑本机（允许值：%s）",
				pyStrRepr(listenStr), strings.Join(loopbackListen, " / "),
			))
		}
		checkInt(router["port"], "router.port", &errs, int64Ptr(1), int64Ptr(65535))
		checkInt(router["retry"], "router.retry", &errs, int64Ptr(0), int64Ptr(10))
		checkBool(router["passthrough_session_header"], "router.passthrough_session_header", &errs)
	}

	bindings := asMapErr(cfg["bindings"], "bindings", &errs)
	bindingNames := map[string]bool{}
	if bindings != nil {
		for _, name := range sortedKeys(bindings) {
			bindingNames[name] = true
			entry := bindings[name]
			if name == "" {
				errs = append(errs, "bindings 的键必须是非空字符串（绑定名）")
				continue
			}
			where := "bindings." + name
			if name == DirectBinding {
				errs = append(errs, fmt.Sprintf("%s 是保留名，不得在 bindings 中定义（direct 表示直连、不生成 listener）", where))
				continue
			}
			entryMap := asMapErr(entry, where, &errs)
			if entryMap == nil {
				continue
			}
			node, hasNode := entryMap["node"]
			if !hasNode {
				errs = append(errs, fmt.Sprintf("%s.node 缺失（空串表示尚未指派）", where))
				continue
			}
			nodeStr, isStr := node.(string)
			if !isStr {
				errs = append(errs, fmt.Sprintf(
					"%s.node 必须是字符串（节点名 / %s / 空串表示尚未指派 / 链式 '段1|段2'，'|' 分隔首可用者胜），实际是 %s",
					where, pyStrRepr(PoolAuto), typename(node),
				))
			} else if strings.Contains(nodeStr, "|") {
				segments := strings.Split(nodeStr, "|")
				hasEmpty := false
				for _, seg := range segments {
					if seg == "" {
						hasEmpty = true
						break
					}
				}
				if hasEmpty {
					errs = append(errs, fmt.Sprintf("%s.node 链式绑定含空段（'|' 分隔，各段不得为空）：%s", where, pyStrRepr(nodeStr)))
				}
				for i, seg := range segments {
					if seg == "direct" && (i != len(segments)-1 || len(segments) == 1) {
						errs = append(errs, fmt.Sprintf("%s.node 链式绑定 direct 只能作为末段兜底：%s", where, pyStrRepr(nodeStr)))
					}
				}
			} else if nodeStr == "direct" {
				errs = append(errs, fmt.Sprintf("%s.node direct 只能作为链式绑定的末段兜底：%s", where, pyStrRepr(nodeStr)))
			}
		}
	}

	models := asMapErr(cfg["models"], "models", &errs)
	if models != nil {
		for _, modelID := range sortedKeys(models) {
			entry := models[modelID]
			if modelID == "" {
				errs = append(errs, "models 的键必须是非空字符串（模型 id 逐字透传，不得改写）")
				continue
			}
			where := "models." + modelID
			entryMap := asMapErr(entry, where, &errs)
			if entryMap == nil {
				continue
			}
			enabled, hasEnabled := entryMap["enabled"]
			if !hasEnabled {
				errs = append(errs, fmt.Sprintf("%s.enabled 缺失", where))
			} else {
				checkBool(enabled, where+".enabled", &errs)
			}
			binding := entryMap["binding"]
			bindingStr, isStr := binding.(string)
			if !isStr || bindingStr == "" {
				errs = append(errs, fmt.Sprintf("%s.binding 必须是非空字符串（%s 或 bindings 键名）", where, pyStrRepr(DirectBinding)))
			} else if bindingStr != DirectBinding && !bindingNames[bindingStr] {
				names := make([]string, 0, len(bindingNames))
				for n := range bindingNames {
					names = append(names, n)
				}
				sort.Strings(names)
				errs = append(errs, fmt.Sprintf(
					"%s.binding=%s 未在 bindings 中定义（允许：%s 或 %s）",
					where, pyStrRepr(bindingStr), pyStrRepr(DirectBinding), pyStrListRepr(names),
				))
			}
		}
	}

	for _, key := range []string{"nodes", "subscriptions"} {
		value := cfg[key]
		list, isList := asList(value)
		if !isList {
			errs = append(errs, fmt.Sprintf("%s 必须是列表，实际是 %s", key, typename(value)))
			continue
		}
		for index, item := range list {
			if key == "nodes" {
				if _, ok := asMap(item); !ok {
					errs = append(errs, fmt.Sprintf("%s[%d] 必须是映射，实际是 %s", key, index, typename(item)))
				}
			} else {
				if _, ok := item.(string); !ok {
					errs = append(errs, fmt.Sprintf("%s[%d] 必须是 URL 字符串，实际是 %s", key, index, typename(item)))
				}
			}
		}
	}

	health := asMapErr(cfg["health"], "health", &errs)
	if health != nil {
		checkInt(health["probe_interval"], "health.probe_interval", &errs, int64Ptr(1), nil)
		checkInt(health["pool_size"], "health.pool_size", &errs, int64Ptr(1), nil)
		checkInt(health["ip_ttl"], "health.ip_ttl", &errs, int64Ptr(1), nil)
		checkInt(health["free_tier_rotate_ttl"], "health.free_tier_rotate_ttl", &errs, int64Ptr(1), nil)
		museProbe := health["muse_probe"]
		museProbeStr, isStr := museProbe.(string)
		if !isStr || museProbeStr != MuseProbeOnDemand {
			errs = append(errs, fmt.Sprintf(
				"health.muse_probe 只能是 %s（实际 %s）；本项目红线是 muse 零周期性流量，仅在按需时探测",
				pyStrRepr(MuseProbeOnDemand), pyRepr(museProbe),
			))
		}
	}

	privacy := asMapErr(cfg["privacy"], "privacy", &errs)
	if privacy != nil {
		for _, key := range []string{"https_only", "body_variation", "per_ip_sessions", "redact_logs"} {
			value, exists := privacy[key]
			if !exists {
				errs = append(errs, fmt.Sprintf("privacy.%s 缺失", key))
			} else {
				checkBool(value, "privacy."+key, &errs)
			}
		}
	}

	loggingSection := asMapErr(cfg["logging"], "logging", &errs)
	if loggingSection != nil {
		level := loggingSection["level"]
		levelStr, isStr := level.(string)
		if !isStr || !containsString(logLevels, strings.ToUpper(levelStr)) {
			errs = append(errs, fmt.Sprintf(
				"logging.level 必须是 %s 之一，实际是 %s",
				strings.Join(logLevels, "/"), pyRepr(level),
			))
		}
		for _, key := range []string{"file", "console"} {
			value, exists := loggingSection[key]
			if !exists {
				errs = append(errs, fmt.Sprintf("logging.%s 缺失", key))
			} else {
				checkBool(value, "logging."+key, &errs)
			}
		}
		checkInt(loggingSection["max_bytes"], "logging.max_bytes", &errs, int64Ptr(1), nil)
		checkInt(loggingSection["backups"], "logging.backups", &errs, int64Ptr(0), nil)
	}

	notifySection := asMapErr(cfg["notify"], "notify", &errs)
	if notifySection != nil {
		if enabled, exists := notifySection["enabled"]; exists {
			checkBool(enabled, "notify.enabled", &errs)
		}
		countKeys := []struct {
			key string
			min int64
		}{
			{"available_floor", 1},
			{"morgue_min_group", 2},
			{"gate3_failures", 1},
		}
		for _, item := range countKeys {
			if value, exists := notifySection[item.key]; exists {
				checkInt(value, "notify."+item.key, &errs, int64Ptr(item.min), nil)
			}
		}
		numKeys := []struct {
			key string
			min float64
			max *float64
		}{
			{"cooldown", 0, nil},
			{"heartbeat_max_age", 1, nil},
			{"morgue_ratio", 0, float64Ptr(1)},
		}
		for _, item := range numKeys {
			if value, exists := notifySection[item.key]; exists {
				checkNumber(value, "notify."+item.key, &errs, float64Ptr(item.min), item.max)
			}
		}
	}

	if len(errs) > 0 {
		return nil, configErrorf("配置校验失败：\n  - %s", strings.Join(errs, "\n  - "))
	}
	out := make(map[string]any, len(cfg))
	for k, v := range cfg {
		out[k] = v
	}
	return out, nil
}

func containsString(list []string, target string) bool {
	for _, item := range list {
		if item == target {
			return true
		}
	}
	return false
}

// --- Config read/write (net/store.py:513-590) -------------------------------

func describeYAMLError(err error) string {
	msg := strings.ReplaceAll(err.Error(), "\n", " ")
	return strings.TrimSpace(msg)
}

func isUserOwned(key string) bool {
	return containsString(UserOwnedSections, key)
}

func deepCopy(value any) any {
	switch v := value.(type) {
	case map[string]any:
		out := make(map[string]any, len(v))
		for k, item := range v {
			out[k] = deepCopy(item)
		}
		return out
	case []any:
		out := make([]any, len(v))
		for i, item := range v {
			out[i] = deepCopy(item)
		}
		return out
	default:
		return value
	}
}

// MergeDefaults fills missing fields from the built-in template. User-owned
// sections are taken wholesale from data; other sections are shallow-merged.
func MergeDefaults(data map[string]any) map[string]any {
	merged := DefaultConfig()
	for key, value := range data {
		if isUserOwned(key) {
			merged[key] = deepCopy(value)
			continue
		}
		if section, ok := merged[key].(map[string]any); ok {
			if incoming, ok := asMap(value); ok {
				for k, v := range incoming {
					section[k] = deepCopy(v)
				}
				continue
			}
		}
		merged[key] = deepCopy(value)
	}
	return merged
}

func orderedKeys(m map[string]any, order []string) []string {
	out := make([]string, 0, len(m))
	seen := make(map[string]bool, len(m))
	for _, k := range order {
		if _, exists := m[k]; exists && !seen[k] {
			out = append(out, k)
			seen[k] = true
		}
	}
	rest := make([]string, 0, len(m))
	for k := range m {
		if !seen[k] {
			rest = append(rest, k)
		}
	}
	sort.Strings(rest)
	return append(out, rest...)
}

func buildYAMLNode(value any, path string) *yaml.Node {
	switch v := value.(type) {
	case nil:
		return &yaml.Node{Kind: yaml.ScalarNode, Tag: "!!null", Value: "null"}
	case bool:
		text := "false"
		if v {
			text = "true"
		}
		return &yaml.Node{Kind: yaml.ScalarNode, Tag: "!!bool", Value: text}
	case string:
		return &yaml.Node{Kind: yaml.ScalarNode, Tag: "!!str", Value: v}
	case json.Number:
		if isIntegerSyntax(string(v)) {
			return &yaml.Node{Kind: yaml.ScalarNode, Tag: "!!int", Value: string(v)}
		}
		return &yaml.Node{Kind: yaml.ScalarNode, Tag: "!!float", Value: string(v)}
	}
	if iv, ok := asInt64(value); ok {
		return &yaml.Node{Kind: yaml.ScalarNode, Tag: "!!int", Value: strconv.FormatInt(iv, 10)}
	}
	if fv, ok := asFloat64(value); ok {
		return &yaml.Node{Kind: yaml.ScalarNode, Tag: "!!float", Value: pyFloatRepr(fv)}
	}
	if list, ok := asList(value); ok {
		node := &yaml.Node{Kind: yaml.SequenceNode, Tag: "!!seq"}
		for _, item := range list {
			node.Content = append(node.Content, buildYAMLNode(item, path+"[]"))
		}
		return node
	}
	if m, ok := asMap(value); ok {
		node := &yaml.Node{Kind: yaml.MappingNode, Tag: "!!map"}
		var order []string
		if path == "" {
			order = defaultSectionOrder
		} else if path == "bindings.*" {
			order = []string{"node"}
		} else if keys, exists := nestedKeyOrder[path]; exists {
			order = keys
		}
		for _, key := range orderedKeys(m, order) {
			childPath := key
			if path != "" {
				if path == "bindings" {
					childPath = "bindings.*"
				} else {
					childPath = path + "." + key
				}
			}
			keyNode := &yaml.Node{Kind: yaml.ScalarNode, Tag: "!!str", Value: key}
			node.Content = append(node.Content, keyNode, buildYAMLNode(m[key], childPath))
		}
		return node
	}
	return &yaml.Node{Kind: yaml.ScalarNode, Tag: "!!str", Value: fmt.Sprintf("%v", value)}
}

func marshalConfigYAML(config map[string]any) (string, error) {
	root := buildYAMLNode(config, "")
	var buf bytes.Buffer
	enc := yaml.NewEncoder(&buf)
	enc.SetIndent(2)
	if err := enc.Encode(root); err != nil {
		return "", configErrorf("无法序列化配置：%v", err)
	}
	if err := enc.Close(); err != nil {
		return "", configErrorf("无法序列化配置：%v", err)
	}
	return buf.String(), nil
}

// LoadConfig loads and validates the configuration, generating the built-in
// template (0600) when the file is missing. path == "" uses ConfigPath();
// create == false raises ConfigError instead of creating the file.
func LoadConfig(path string, create bool) (map[string]any, error) {
	target := resolvePath(path, ConfigPath())
	if _, err := os.Stat(target); err != nil {
		if !errors.Is(err, os.ErrNotExist) {
			return nil, configErrorf("无法读取配置文件 %s：%v", target, err)
		}
		if !create {
			return nil, configErrorf("配置文件不存在：%s", target)
		}
		config := DefaultConfig()
		if _, err := SaveConfig(config, target); err != nil {
			return nil, err
		}
		return config, nil
	}

	raw, err := os.ReadFile(target)
	if err != nil {
		return nil, configErrorf("无法读取配置文件 %s：%v", target, err)
	}
	var decoded any
	if err := yaml.Unmarshal(raw, &decoded); err != nil {
		return nil, configErrorf(
			"配置解析失败（%s）：%s；修复该文件或删除它以重建内置模板",
			target, describeYAMLError(err),
		)
	}
	if decoded == nil {
		return nil, configErrorf("配置文件为空：%s（删除该文件可重建内置模板）", target)
	}
	data, ok := asMap(decoded)
	if !ok {
		return nil, configErrorf("配置根必须是映射，实际是 %s：%s", typename(decoded), target)
	}
	config := MergeDefaults(data)
	if _, err := ValidateConfig(config); err != nil {
		return nil, err
	}
	return config, nil
}

// SaveConfig validates first, then atomically writes the config (dir 0700,
// file 0600) and returns the written path.
func SaveConfig(config any, path string) (string, error) {
	target := resolvePath(path, ConfigPath())
	validated, err := ValidateConfig(config)
	if err != nil {
		return "", err
	}
	text, err := marshalConfigYAML(validated)
	if err != nil {
		return "", err
	}
	if err := AtomicWrite(target, text, FileMode); err != nil {
		return "", err
	}
	return target, nil
}

// --- Runtime state (net/store.py:596-693) -----------------------------------

// GenerateSecret returns 32 random bytes as 64 lowercase hex characters.
func GenerateSecret() (string, error) {
	buf := make([]byte, 32)
	if _, err := rand.Read(buf); err != nil {
		return "", stateErrorf("无法生成 secret：%v", err)
	}
	return hex.EncodeToString(buf), nil
}

// NewState returns a brand new runtime state (msg_seq 0, fresh secret, empty
// usage and sessions).
func NewState() (map[string]any, error) {
	secret, err := GenerateSecret()
	if err != nil {
		return nil, err
	}
	return map[string]any{
		"msg_seq": NewStateMsgSeq,
		"secret":  secret,
		"usage": map[string]any{
			"models":   map[string]any{},
			"bindings": map[string]any{},
		},
		"sessions": map[string]any{},
	}, nil
}

func checkMsgSeq(value any, where string) (int64, error) {
	iv, ok := asInt64(value)
	if !ok || iv < 0 {
		return 0, stateErrorf("%s 必须是非负整数（msg_seq 单调递增），实际是 %s", where, pyRepr(value))
	}
	return iv, nil
}

func jsonErrorLineCol(text string, offset int64) (int, int) {
	if offset < 0 {
		offset = 0
	}
	if int(offset) > len(text) {
		offset = int64(len(text))
	}
	line := 1
	lineStart := 0
	for i := 0; i < int(offset); i++ {
		if text[i] == '\n' {
			line++
			lineStart = i + 1
		}
	}
	return line, int(offset) - lineStart + 1
}

func decodeStateJSON(stripped, target string) (any, error) {
	dec := json.NewDecoder(strings.NewReader(stripped))
	dec.UseNumber()
	var data any
	if err := dec.Decode(&data); err != nil {
		var offset int64 = 0
		var syntaxErr *json.SyntaxError
		var typeErr *json.UnmarshalTypeError
		switch {
		case errors.As(err, &syntaxErr):
			offset = syntaxErr.Offset
		case errors.As(err, &typeErr):
			offset = typeErr.Offset
		}
		line, col := jsonErrorLineCol(stripped, offset)
		msg := err.Error()
		if errors.Is(err, io.EOF) {
			msg = "Expecting value"
		}
		return nil, stateErrorf(
			"运行时状态解析失败（%s）：第 %d 行第 %d 列 %s；删除该文件可重建（msg_seq 归零）",
			target, line, col, msg,
		)
	}
	var extra any
	if err := dec.Decode(&extra); !errors.Is(err, io.EOF) {
		line, col := jsonErrorLineCol(stripped, int64(len(stripped)))
		return nil, stateErrorf(
			"运行时状态解析失败（%s）：第 %d 行第 %d 列 Extra data；删除该文件可重建（msg_seq 归零）",
			target, line, col,
		)
	}
	return data, nil
}

// LoadState reads the runtime state from disk (no in-process cache). A
// missing file creates a new state; missing secret/msg_seq/usage/sessions are
// filled in and persisted.
func LoadState(path string) (map[string]any, error) {
	target := resolvePath(path, StatePath())
	if _, err := os.Stat(target); err != nil {
		if !errors.Is(err, os.ErrNotExist) {
			return nil, stateErrorf("无法读取运行时状态 %s：%v", target, err)
		}
		state, err := NewState()
		if err != nil {
			return nil, err
		}
		if _, err := SaveState(state, target); err != nil {
			return nil, err
		}
		return state, nil
	}

	raw, err := os.ReadFile(target)
	if err != nil {
		return nil, stateErrorf("无法读取运行时状态 %s：%v", target, err)
	}
	text := string(raw)
	stripped := strings.TrimSpace(text)
	if stripped == "" {
		return nil, stateErrorf("运行时状态文件为空：%s（删除该文件可重建）", target)
	}
	decoded, err := decodeStateJSON(stripped, target)
	if err != nil {
		return nil, err
	}
	data, ok := asMap(decoded)
	if !ok {
		return nil, stateErrorf("运行时状态根必须是映射，实际是 %s：%s", typename(decoded), target)
	}

	state := make(map[string]any, len(data))
	for k, v := range data {
		state[k] = v
	}
	changed := false
	secret, isStr := state["secret"].(string)
	if !isStr || secret == "" {
		generated, err := GenerateSecret()
		if err != nil {
			return nil, err
		}
		state["secret"] = generated
		changed = true
	}
	if _, exists := state["msg_seq"]; !exists {
		state["msg_seq"] = NewStateMsgSeq
		changed = true
	}
	if _, exists := state["usage"]; !exists {
		state["usage"] = map[string]any{"models": map[string]any{}, "bindings": map[string]any{}}
		changed = true
	}
	if _, exists := state["sessions"]; !exists {
		state["sessions"] = map[string]any{}
		changed = true
	}
	if _, err := checkMsgSeq(state["msg_seq"], "state.msg_seq"); err != nil {
		return nil, err
	}
	if changed {
		if _, err := SaveState(state, target); err != nil {
			return nil, err
		}
	}
	return state, nil
}

// SaveState atomically writes the runtime state (0600) and returns the path.
// Unknown fields are preserved; output is byte-identical to Python's
// json.dumps(..., ensure_ascii=False, indent=2, sort_keys=True) + "\n".
func SaveState(state any, path string) (string, error) {
	target := resolvePath(path, StatePath())
	m, ok := asMap(state)
	if !ok {
		return "", stateErrorf("state 必须是映射，实际是 %s", typename(state))
	}
	if _, err := checkMsgSeq(m["msg_seq"], "state.msg_seq"); err != nil {
		return "", err
	}
	secret, isStr := m["secret"].(string)
	if !isStr || secret == "" {
		return "", stateErrorf("state.secret 必须是非空字符串（应为 generate_secret() 的持久值）")
	}
	var buf bytes.Buffer
	enc := json.NewEncoder(&buf)
	enc.SetEscapeHTML(false)
	enc.SetIndent("", "  ")
	if err := enc.Encode(m); err != nil {
		return "", stateErrorf("无法序列化运行时状态：%v", err)
	}
	if err := AtomicWrite(target, buf.String(), FileMode); err != nil {
		return "", err
	}
	return target, nil
}

// NextMsgSeq increments state["msg_seq"] in place and returns the new value.
func NextMsgSeq(state map[string]any) (int64, error) {
	current, err := checkMsgSeq(state["msg_seq"], "state.msg_seq")
	if err != nil {
		return 0, err
	}
	next := current + 1
	state["msg_seq"] = next
	return next, nil
}

// --- Model defaults (net/store.py:699-720) ----------------------------------

// DefaultModelEntry returns the default entry of a new model: enabled=true,
// muse-* binds to "muse", everything else to "direct".
func DefaultModelEntry(modelID string) (map[string]any, error) {
	if modelID == "" {
		return nil, configErrorf("模型 id 必须是非空字符串")
	}
	binding := DirectBinding
	if strings.HasPrefix(modelID, "muse-") {
		binding = MuseBinding
	}
	return map[string]any{"enabled": true, "binding": binding}, nil
}

// EnsureModels merges model ids into config["models"], adding only missing
// entries (existing enabled/binding are untouched). It returns the ids added.
func EnsureModels(config map[string]any, modelIDs []string) ([]string, error) {
	models, ok := asMap(config["models"])
	if !ok {
		return nil, configErrorf("config['models'] 必须是映射")
	}
	added := []string{}
	for _, modelID := range modelIDs {
		if _, exists := models[modelID]; exists {
			continue
		}
		entry, err := DefaultModelEntry(modelID)
		if err != nil {
			return added, err
		}
		models[modelID] = entry
		added = append(added, modelID)
	}
	return added, nil
}
