package store

import (
	"bytes"
	"encoding/json"
	"errors"
	"os"
	"path/filepath"
	"reflect"
	"regexp"
	"strconv"
	"strings"
	"testing"
)

// --- helpers ----------------------------------------------------------------

func decodeJSONFile(t *testing.T, path string, target any) {
	t.Helper()
	raw, err := os.ReadFile(path)
	if err != nil {
		t.Fatalf("read %s: %v", path, err)
	}
	dec := json.NewDecoder(bytes.NewReader(raw))
	dec.UseNumber()
	if err := dec.Decode(target); err != nil {
		t.Fatalf("decode %s: %v", path, err)
	}
}

func canonicalize(value any) any {
	switch v := value.(type) {
	case json.Number:
		s := string(v)
		if !strings.ContainsAny(s, ".eE") {
			if n, err := strconv.ParseInt(s, 10, 64); err == nil {
				return n
			}
			return s
		}
		f, err := strconv.ParseFloat(s, 64)
		if err != nil {
			return s
		}
		return f
	case map[string]any:
		out := make(map[string]any, len(v))
		for k, item := range v {
			out[k] = canonicalize(item)
		}
		return out
	case []any:
		out := make([]any, len(v))
		for i, item := range v {
			out[i] = canonicalize(item)
		}
		return out
	case int:
		return int64(v)
	case int8:
		return int64(v)
	case int16:
		return int64(v)
	case int32:
		return int64(v)
	case int64:
		return v
	case uint:
		return int64(v)
	case uint8:
		return int64(v)
	case uint16:
		return int64(v)
	case uint32:
		return int64(v)
	case uint64:
		return int64(v)
	}
	return value
}

func assertEqualCanonical(t *testing.T, label string, got, want any) {
	t.Helper()
	g := canonicalize(got)
	w := canonicalize(want)
	if !reflect.DeepEqual(g, w) {
		t.Fatalf("%s mismatch:\n got: %#v\nwant: %#v", label, g, w)
	}
}

func fileMode(t *testing.T, path string) os.FileMode {
	t.Helper()
	info, err := os.Stat(path)
	if err != nil {
		t.Fatalf("stat %s: %v", path, err)
	}
	return info.Mode().Perm()
}

func copyMap(m map[string]any) map[string]any {
	out := make(map[string]any, len(m))
	for k, v := range m {
		out[k] = deepCopy(v)
	}
	return out
}

// --- 1. paths + default config vs Python golden -----------------------------

func TestPathsFollowHome(t *testing.T) {
	home := t.TempDir()
	t.Setenv("HOME", home)

	if got, want := ConfigDir(), filepath.Join(home, ".config", "nekorouter"); got != want {
		t.Fatalf("ConfigDir = %q, want %q", got, want)
	}
	if got, want := ConfigPath(), filepath.Join(home, ".config", "nekorouter", "config.yaml"); got != want {
		t.Fatalf("ConfigPath = %q, want %q", got, want)
	}
	dataDir := filepath.Join(home, ".local", "share", "nekorouter")
	if got := DataDir(); got != dataDir {
		t.Fatalf("DataDir = %q, want %q", got, dataDir)
	}
	if got := MihomoDir(); got != filepath.Join(dataDir, "mihomo") {
		t.Fatalf("MihomoDir = %q", got)
	}
	if got := LogsDir(); got != filepath.Join(dataDir, "logs") {
		t.Fatalf("LogsDir = %q", got)
	}
	if got := RunDir(); got != filepath.Join(dataDir, "run") {
		t.Fatalf("RunDir = %q", got)
	}
	if got := StatePath(); got != filepath.Join(dataDir, "run", "state.json") {
		t.Fatalf("StatePath = %q", got)
	}
}

func TestDefaultConfigMatchesPythonGolden(t *testing.T) {
	var golden any
	decodeJSONFile(t, filepath.Join("testdata", "default_config.json"), &golden)

	got := DefaultConfig()
	assertEqualCanonical(t, "DefaultConfig", got, golden)

	if len(got) != 12 {
		t.Fatalf("DefaultConfig has %d sections, want 12", len(got))
	}
	// Mutating a returned config must not affect subsequent calls.
	got["router"].(map[string]any)["port"] = 1
	fresh := DefaultConfig()
	if fresh["router"].(map[string]any)["port"] != 8317 {
		t.Fatalf("DefaultConfig returned shared mutable state")
	}
}

func TestDefaultModelEntryMatchesPythonGolden(t *testing.T) {
	var golden map[string]any
	decodeJSONFile(t, filepath.Join("testdata", "default_model_entries.json"), &golden)

	for modelID, want := range golden {
		got, err := DefaultModelEntry(modelID)
		if err != nil {
			t.Fatalf("DefaultModelEntry(%q): %v", modelID, err)
		}
		assertEqualCanonical(t, "DefaultModelEntry("+modelID+")", got, want)
	}
	if _, err := DefaultModelEntry(""); err == nil {
		t.Fatalf("DefaultModelEntry(\"\") should fail")
	}
}

// --- 2. validate_config vs Python golden ------------------------------------

type validateCase struct {
	Name   string  `json:"name"`
	Config any     `json:"config"`
	Error  *string `json:"error"`
}

func TestValidateConfigMatchesPythonGolden(t *testing.T) {
	var cases []validateCase
	decodeJSONFile(t, filepath.Join("testdata", "validate_cases.json"), &cases)
	if len(cases) == 0 {
		t.Fatal("no validate cases in golden")
	}

	for _, tc := range cases {
		t.Run(tc.Name, func(t *testing.T) {
			got, err := ValidateConfig(tc.Config)
			if tc.Error == nil {
				if err != nil {
					t.Fatalf("unexpected error: %v", err)
				}
				assertEqualCanonical(t, "returned config", got, tc.Config)
				return
			}
			if err == nil {
				t.Fatalf("expected error %q, got nil", *tc.Error)
			}
			if err.Error() != *tc.Error {
				t.Fatalf("error mismatch:\n got: %q\nwant: %q", err.Error(), *tc.Error)
			}
			var cfgErr *ConfigError
			if !errors.As(err, &cfgErr) {
				t.Fatalf("error is %T, want *ConfigError", err)
			}
		})
	}
}

// --- 3. config load/save + atomic write -------------------------------------

func TestLoadConfigGeneratesTemplateWith0600(t *testing.T) {
	home := t.TempDir()
	t.Setenv("HOME", home)
	configPath := ConfigPath()
	if _, err := os.Stat(configPath); !errors.Is(err, os.ErrNotExist) {
		t.Fatalf("config should not exist yet: %v", err)
	}

	config, err := LoadConfig("", true)
	if err != nil {
		t.Fatalf("LoadConfig: %v", err)
	}
	if _, err := os.Stat(configPath); err != nil {
		t.Fatalf("config file not created: %v", err)
	}
	if got := fileMode(t, configPath); got != 0o600 {
		t.Fatalf("config file mode = %04o, want 0600", got)
	}
	if got := fileMode(t, filepath.Dir(configPath)); got != 0o700 {
		t.Fatalf("config dir mode = %04o, want 0700", got)
	}
	assertEqualCanonical(t, "generated config", config, DefaultConfig())

	// create=false on a missing file must raise ConfigError.
	if err := os.Remove(configPath); err != nil {
		t.Fatal(err)
	}
	if _, err := LoadConfig("", false); err == nil || !strings.Contains(err.Error(), "配置文件不存在") {
		t.Fatalf("expected ConfigError 配置文件不存在, got %v", err)
	}
}

func TestSaveConfigRoundTripPreservesUnknownAndUserOwned(t *testing.T) {
	home := t.TempDir()
	t.Setenv("HOME", home)
	path := filepath.Join(home, "custom", "config.yaml")

	config := DefaultConfig()
	config["models"] = map[string]any{
		"gpt-x": map[string]any{"enabled": true, "binding": "direct"},
	}
	config["bindings"] = map[string]any{}
	config["router"].(map[string]any)["port"] = 9000
	config["custom"] = map[string]any{"flag": true, "note": "中文"}

	written, err := SaveConfig(config, path)
	if err != nil {
		t.Fatalf("SaveConfig: %v", err)
	}
	if written != path {
		t.Fatalf("SaveConfig path = %q, want %q", written, path)
	}
	if got := fileMode(t, path); got != 0o600 {
		t.Fatalf("config file mode = %04o, want 0600", got)
	}

	loaded, err := LoadConfig(path, true)
	if err != nil {
		t.Fatalf("LoadConfig: %v", err)
	}
	assertEqualCanonical(t, "roundtrip config", loaded, config)
	if bindings := loaded["bindings"].(map[string]any); len(bindings) != 0 {
		t.Fatalf("user-owned bindings were merged with defaults: %#v", bindings)
	}
	if custom := loaded["custom"].(map[string]any); custom["note"] != "中文" {
		t.Fatalf("unknown section not preserved: %#v", loaded["custom"])
	}

	// A partial file fills missing scalar defaults but keeps user-owned sections empty.
	partial := filepath.Join(home, "partial.yaml")
	text := "router:\n  port: 9999\nbindings: {}\nmodels: {}\nnodes: []\nsubscriptions: []\n"
	if err := os.WriteFile(partial, []byte(text), 0o600); err != nil {
		t.Fatal(err)
	}
	merged, err := LoadConfig(partial, true)
	if err != nil {
		t.Fatalf("LoadConfig partial: %v", err)
	}
	router := merged["router"].(map[string]any)
	if router["port"] != 9999 {
		t.Fatalf("router.port = %v, want 9999", router["port"])
	}
	if router["listen"] != "127.0.0.1" {
		t.Fatalf("router.listen default not filled: %v", router["listen"])
	}
	if len(merged["bindings"].(map[string]any)) != 0 {
		t.Fatalf("user-owned bindings should stay empty: %#v", merged["bindings"])
	}
	if health := merged["health"].(map[string]any); health["pool_size"] != 5 {
		t.Fatalf("health defaults not merged: %#v", health)
	}
}

func TestLoadConfigErrors(t *testing.T) {
	home := t.TempDir()
	t.Setenv("HOME", home)

	cases := []struct {
		name    string
		text    string
		wantSub string
	}{
		{"empty", "", "配置文件为空"},
		{"bad_yaml", "router: [unclosed\n", "配置解析失败"},
		{"root_not_map", "- a\n- b\n", "配置根必须是映射"},
		{"invalid_value", "router:\n  listen: 0.0.0.0\n", "配置校验失败"},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			path := filepath.Join(home, tc.name+".yaml")
			if err := os.WriteFile(path, []byte(tc.text), 0o600); err != nil {
				t.Fatal(err)
			}
			_, err := LoadConfig(path, true)
			if err == nil {
				t.Fatalf("expected error containing %q", tc.wantSub)
			}
			if !strings.Contains(err.Error(), tc.wantSub) {
				t.Fatalf("error = %q, want substring %q", err.Error(), tc.wantSub)
			}
			var cfgErr *ConfigError
			if !errors.As(err, &cfgErr) {
				t.Fatalf("error is %T, want *ConfigError", err)
			}
		})
	}
}

func TestAtomicWriteModeAndContent(t *testing.T) {
	root := t.TempDir()
	target := filepath.Join(root, "nested", "dir", "file.txt")

	if err := AtomicWrite(target, "第一版\n", 0o600); err != nil {
		t.Fatalf("AtomicWrite: %v", err)
	}
	if got := fileMode(t, target); got != 0o600 {
		t.Fatalf("file mode = %04o, want 0600", got)
	}
	if got := fileMode(t, filepath.Dir(target)); got != 0o700 {
		t.Fatalf("dir mode = %04o, want 0700", got)
	}
	raw, err := os.ReadFile(target)
	if err != nil {
		t.Fatal(err)
	}
	if string(raw) != "第一版\n" {
		t.Fatalf("content = %q", raw)
	}

	// Overwrite must replace content and re-force mode (even if it was loosened).
	if err := os.Chmod(target, 0o644); err != nil {
		t.Fatal(err)
	}
	if err := AtomicWrite(target, "second", 0o600); err != nil {
		t.Fatalf("AtomicWrite overwrite: %v", err)
	}
	raw, err = os.ReadFile(target)
	if err != nil {
		t.Fatal(err)
	}
	if string(raw) != "second" {
		t.Fatalf("content after overwrite = %q", raw)
	}
	if got := fileMode(t, target); got != 0o600 {
		t.Fatalf("mode after overwrite = %04o, want 0600", got)
	}
	entries, err := os.ReadDir(filepath.Dir(target))
	if err != nil {
		t.Fatal(err)
	}
	if len(entries) != 1 || entries[0].Name() != "file.txt" {
		t.Fatalf("temp files left behind: %v", entries)
	}
}

func TestEnsureRuntimeDirs(t *testing.T) {
	root := t.TempDir()
	created, err := EnsureRuntimeDirs(root)
	if err != nil {
		t.Fatalf("EnsureRuntimeDirs: %v", err)
	}
	for _, name := range []string{"mihomo", "logs", "run"} {
		dir, ok := created[name]
		if !ok {
			t.Fatalf("missing runtime dir %q in %v", name, created)
		}
		if dir != filepath.Join(root, name) {
			t.Fatalf("dir %q = %q", name, dir)
		}
		if got := fileMode(t, dir); got != 0o700 {
			t.Fatalf("%s mode = %04o, want 0700", name, got)
		}
	}
}

// --- 4. state: load/save vs Python golden -----------------------------------

type saveStateCase struct {
	Name         string `json:"name"`
	State        any    `json:"state"`
	ExpectedText string `json:"expected_text"`
}

func TestSaveStateMatchesPythonGoldenBytes(t *testing.T) {
	var cases []saveStateCase
	decodeJSONFile(t, filepath.Join("testdata", "save_state_cases.json"), &cases)
	if len(cases) == 0 {
		t.Fatal("no save_state cases in golden")
	}

	for _, tc := range cases {
		t.Run(tc.Name, func(t *testing.T) {
			dir := t.TempDir()
			path := filepath.Join(dir, "state.json")
			written, err := SaveState(tc.State, path)
			if err != nil {
				t.Fatalf("SaveState: %v", err)
			}
			if written != path {
				t.Fatalf("path = %q, want %q", written, path)
			}
			raw, err := os.ReadFile(path)
			if err != nil {
				t.Fatal(err)
			}
			if string(raw) != tc.ExpectedText {
				t.Fatalf("bytes mismatch:\n got: %q\nwant: %q", raw, tc.ExpectedText)
			}
			if got := fileMode(t, path); got != 0o600 {
				t.Fatalf("state mode = %04o, want 0600", got)
			}
			if got := fileMode(t, dir); got != 0o700 {
				t.Fatalf("state dir mode = %04o, want 0700", got)
			}
		})
	}
}

func TestSaveStateRejectsInvalid(t *testing.T) {
	dir := t.TempDir()
	path := filepath.Join(dir, "state.json")

	cases := []struct {
		name    string
		state   any
		wantSub string
	}{
		{"not_map", []any{}, "state 必须是映射"},
		{"missing_msg_seq", map[string]any{"secret": "x"}, "state.msg_seq"},
		{"negative_msg_seq", map[string]any{"msg_seq": -1, "secret": "x"}, "state.msg_seq"},
		{"bool_msg_seq", map[string]any{"msg_seq": true, "secret": "x"}, "state.msg_seq"},
		{"missing_secret", map[string]any{"msg_seq": 0}, "state.secret"},
		{"empty_secret", map[string]any{"msg_seq": 0, "secret": ""}, "state.secret"},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			_, err := SaveState(tc.state, path)
			if err == nil {
				t.Fatalf("expected error containing %q", tc.wantSub)
			}
			if !strings.Contains(err.Error(), tc.wantSub) {
				t.Fatalf("error = %q, want substring %q", err.Error(), tc.wantSub)
			}
			var stateErr *StateError
			if !errors.As(err, &stateErr) {
				t.Fatalf("error is %T, want *StateError", err)
			}
		})
	}
}

type loadStateCase struct {
	Name                  string   `json:"name"`
	Text                  string   `json:"text"`
	ExpectError           bool     `json:"expect_error"`
	ErrorContains         []string `json:"error_contains"`
	ExpectState           any      `json:"expect_state"`
	ExpectSecretGenerated bool     `json:"expect_secret_generated"`
}

func TestLoadStateMatchesPythonGolden(t *testing.T) {
	var cases []loadStateCase
	decodeJSONFile(t, filepath.Join("testdata", "load_state_cases.json"), &cases)
	if len(cases) == 0 {
		t.Fatal("no load_state cases in golden")
	}
	secretRe := regexp.MustCompile(`^[0-9a-f]{64}$`)

	for _, tc := range cases {
		t.Run(tc.Name, func(t *testing.T) {
			dir := t.TempDir()
			path := filepath.Join(dir, "state.json")
			if err := os.WriteFile(path, []byte(tc.Text), 0o600); err != nil {
				t.Fatal(err)
			}
			got, err := LoadState(path)
			if tc.ExpectError {
				if err == nil {
					t.Fatalf("expected error")
				}
				var stateErr *StateError
				if !errors.As(err, &stateErr) {
					t.Fatalf("error is %T, want *StateError", err)
				}
				for _, sub := range tc.ErrorContains {
					if !strings.Contains(err.Error(), sub) {
						t.Fatalf("error = %q, want substring %q", err.Error(), sub)
					}
				}
				return
			}
			if err != nil {
				t.Fatalf("LoadState: %v", err)
			}
			if tc.ExpectSecretGenerated {
				secret, _ := got["secret"].(string)
				if !secretRe.MatchString(secret) {
					t.Fatalf("generated secret = %q, want 64 hex chars", secret)
				}
				delete(got, "secret")
			}
			assertEqualCanonical(t, "loaded state", got, tc.ExpectState)

			// Persisted file must still be valid JSON with mode 0600.
			raw, err := os.ReadFile(path)
			if err != nil {
				t.Fatal(err)
			}
			var persisted map[string]any
			if err := json.Unmarshal(raw, &persisted); err != nil {
				t.Fatalf("persisted state is not valid JSON: %v", err)
			}
			if got := fileMode(t, path); got != 0o600 {
				t.Fatalf("state mode = %04o, want 0600", got)
			}
		})
	}
}

func TestLoadStateMissingFileCreatesNewState(t *testing.T) {
	dir := t.TempDir()
	path := filepath.Join(dir, "run", "state.json")
	if _, err := os.Stat(path); !errors.Is(err, os.ErrNotExist) {
		t.Fatalf("state file should not exist yet: %v", err)
	}

	state, err := LoadState(path)
	if err != nil {
		t.Fatalf("LoadState: %v", err)
	}
	if _, err := os.Stat(path); err != nil {
		t.Fatalf("state file not created: %v", err)
	}
	if got := fileMode(t, path); got != 0o600 {
		t.Fatalf("state mode = %04o, want 0600", got)
	}
	if got := fileMode(t, filepath.Dir(path)); got != 0o700 {
		t.Fatalf("run dir mode = %04o, want 0700", got)
	}
	if got, _ := asInt64(state["msg_seq"]); got != 0 {
		t.Fatalf("msg_seq = %v, want 0", state["msg_seq"])
	}
	if secret, _ := state["secret"].(string); len(secret) != 64 {
		t.Fatalf("secret = %q, want 64 hex chars", secret)
	}
	usage := state["usage"].(map[string]any)
	if _, ok := usage["models"].(map[string]any); !ok {
		t.Fatalf("usage.models missing: %#v", usage)
	}
	if _, ok := usage["bindings"].(map[string]any); !ok {
		t.Fatalf("usage.bindings missing: %#v", usage)
	}
	if sessions, ok := state["sessions"].(map[string]any); !ok || len(sessions) != 0 {
		t.Fatalf("sessions = %#v, want empty map", state["sessions"])
	}

	// Second load returns the same secret (persisted, not regenerated).
	again, err := LoadState(path)
	if err != nil {
		t.Fatalf("LoadState second: %v", err)
	}
	if again["secret"] != state["secret"] {
		t.Fatalf("secret not persisted: %v != %v", again["secret"], state["secret"])
	}
}

func TestNextMsgSeq(t *testing.T) {
	state := map[string]any{"msg_seq": 5}
	next, err := NextMsgSeq(state)
	if err != nil {
		t.Fatalf("NextMsgSeq: %v", err)
	}
	if next != 6 {
		t.Fatalf("next = %d, want 6", next)
	}
	if got, _ := asInt64(state["msg_seq"]); got != 6 {
		t.Fatalf("state msg_seq = %v, want 6", state["msg_seq"])
	}
	if _, err := NextMsgSeq(map[string]any{"msg_seq": -1}); err == nil {
		t.Fatalf("negative msg_seq should fail")
	}
}

func TestGenerateSecret(t *testing.T) {
	a, err := GenerateSecret()
	if err != nil {
		t.Fatalf("GenerateSecret: %v", err)
	}
	b, err := GenerateSecret()
	if err != nil {
		t.Fatalf("GenerateSecret: %v", err)
	}
	re := regexp.MustCompile(`^[0-9a-f]{64}$`)
	if !re.MatchString(a) || !re.MatchString(b) {
		t.Fatalf("secrets not 64 hex chars: %q %q", a, b)
	}
	if a == b {
		t.Fatalf("two generated secrets are equal")
	}
}

// --- 5. model helpers -------------------------------------------------------

func TestEnsureModels(t *testing.T) {
	config := DefaultConfig()
	config["models"].(map[string]any)["muse-existing"] = map[string]any{
		"enabled": false,
		"binding": "muse",
	}

	added, err := EnsureModels(config, []string{"muse-1", "gpt-5", "muse-1"})
	if err != nil {
		t.Fatalf("EnsureModels: %v", err)
	}
	if !reflect.DeepEqual(added, []string{"muse-1", "gpt-5"}) {
		t.Fatalf("added = %v, want [muse-1 gpt-5]", added)
	}
	models := config["models"].(map[string]any)
	assertEqualCanonical(t, "muse-1", models["muse-1"], map[string]any{"enabled": true, "binding": "muse"})
	assertEqualCanonical(t, "gpt-5", models["gpt-5"], map[string]any{"enabled": true, "binding": "direct"})
	assertEqualCanonical(t, "muse-existing", models["muse-existing"], map[string]any{"enabled": false, "binding": "muse"})

	// Existing entries must not be touched on a second call.
	added, err = EnsureModels(config, []string{"muse-existing", "gpt-5"})
	if err != nil {
		t.Fatalf("EnsureModels second: %v", err)
	}
	if len(added) != 0 {
		t.Fatalf("second call added = %v, want none", added)
	}

	bad := DefaultConfig()
	bad["models"] = []any{}
	if _, err := EnsureModels(bad, []string{"x"}); err == nil {
		t.Fatalf("EnsureModels should fail when models is not a map")
	}
}

func TestMergeDefaults(t *testing.T) {
	data := map[string]any{
		"models":   map[string]any{"gpt-x": map[string]any{"enabled": true, "binding": "direct"}},
		"bindings": map[string]any{},
		"router":   map[string]any{"port": 9000},
		"extra":    map[string]any{"k": "v"},
	}
	merged := MergeDefaults(data)

	router := merged["router"].(map[string]any)
	if router["port"] != 9000 || router["listen"] != "127.0.0.1" {
		t.Fatalf("router merge wrong: %#v", router)
	}
	if len(merged["bindings"].(map[string]any)) != 0 {
		t.Fatalf("bindings should be taken wholesale: %#v", merged["bindings"])
	}
	assertEqualCanonical(t, "extra", merged["extra"], map[string]any{"k": "v"})

	// Mutating merged must not leak into data or into a fresh DefaultConfig.
	router["port"] = 1
	if data["router"].(map[string]any)["port"] != 9000 {
		t.Fatalf("MergeDefaults mutated input")
	}
	if DefaultConfig()["router"].(map[string]any)["port"] != 8317 {
		t.Fatalf("MergeDefaults mutated DefaultConfig")
	}
}
