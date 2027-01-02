package capabilities

import (
	"context"
	"encoding/json"
	"errors"
	"os"
	"os/exec"
	"path/filepath"
	"strings"
	"testing"
	"time"
)

// schemaPath is relative to go/internal/capabilities (go test's cwd).
// The repo layout is <root>/contracts and <root>/go/internal/capabilities,
// so three levels up is the repo root (the plan text said ../../contracts,
// which lands inside go/; corrected here).
const schemaPath = "../../../contracts/capabilities/capabilities.schema.json"

type schemaDoc struct {
	Required   []string `json:"required"`
	Properties struct {
		SchemaVersion struct {
			Enum []string `json:"enum"`
		} `json:"schema_version"`
		Platform struct {
			Required   []string `json:"required"`
			Properties struct {
				OS struct {
					Enum []string `json:"enum"`
				} `json:"os"`
			} `json:"properties"`
		} `json:"platform"`
		Capabilities struct {
			Required             []string `json:"required"`
			AdditionalProperties *bool    `json:"additionalProperties"`
			Properties           map[string]struct {
				Required   []string `json:"required"`
				Properties struct {
					Reason struct {
						AnyOf []struct {
							Type string   `json:"type"`
							Enum []string `json:"enum"`
						} `json:"anyOf"`
					} `json:"reason"`
				} `json:"properties"`
			} `json:"properties"`
		} `json:"capabilities"`
	} `json:"properties"`
}

func loadSchema(t *testing.T) schemaDoc {
	t.Helper()
	data, err := os.ReadFile(schemaPath)
	if err != nil {
		t.Fatalf("read schema %s: %v", schemaPath, err)
	}
	var doc schemaDoc
	if err := json.Unmarshal(data, &doc); err != nil {
		t.Fatalf("parse schema: %v", err)
	}
	return doc
}

func schemaReasonEnum(doc schemaDoc) []string {
	for _, prop := range doc.Properties.Capabilities.Properties {
		for _, alt := range prop.Properties.Reason.AnyOf {
			if len(alt.Enum) > 0 {
				return alt.Enum
			}
		}
	}
	return nil
}

// installSeams swaps every package-level test seam for deterministic defaults
// (nothing found, nothing runs, fixed OS = linux) and restores them, plus the
// caches, on cleanup. No shell fake binaries are created, so the tests behave
// the same on Windows.
func installSeams(t *testing.T) {
	t.Helper()
	oldLook, oldRun, oldNow, oldOS := lookPath, runCommand, now, currentOS
	ClearCache()
	t.Cleanup(func() {
		lookPath, runCommand, now, currentOS = oldLook, oldRun, oldNow, oldOS
		ClearCache()
	})
	now = time.Now
	lookPath = func(string) (string, error) { return "", exec.ErrNotFound }
	runCommand = func([]string, time.Duration) (string, int, error) {
		return "", -1, exec.ErrNotFound
	}
	currentOS = func() string { return "linux" }
}

func findReasonEnum(doc schemaDoc, want string) bool {
	for _, r := range schemaReasonEnum(doc) {
		if r == want {
			return true
		}
	}
	return false
}

func stringSet(items []string) map[string]bool {
	out := make(map[string]bool, len(items))
	for _, s := range items {
		out[s] = true
	}
	return out
}

// 1. Capability ids match the schema's capabilities.required (11).
func TestCapabilityKeySetMatchesSchema(t *testing.T) {
	doc := loadSchema(t)
	required := doc.Properties.Capabilities.Required
	if len(required) != 11 {
		t.Fatalf("schema capabilities.required has %d entries, want 11", len(required))
	}
	if len(CapabilityIDs) != 11 {
		t.Fatalf("CapabilityIDs has %d entries, want 11", len(CapabilityIDs))
	}
	want := stringSet(required)
	got := stringSet(CapabilityIDs)
	if len(got) != len(want) {
		t.Fatalf("CapabilityIDs size %d != schema required %d", len(got), len(want))
	}
	for id := range want {
		if !got[id] {
			t.Errorf("CapabilityIDs missing schema id %q", id)
		}
	}
	for id := range got {
		if !want[id] {
			t.Errorf("CapabilityIDs has extra id %q not in schema", id)
		}
	}
}

// 2. Schema shape of the JSON snapshot.
func TestSchemaShape(t *testing.T) {
	doc := loadSchema(t)
	if doc.Properties.Capabilities.AdditionalProperties == nil ||
		*doc.Properties.Capabilities.AdditionalProperties {
		t.Fatal("schema capabilities.additionalProperties must be false")
	}
	topRequired := stringSet(doc.Required)
	for _, key := range []string{"schema_version", "platform", "capabilities"} {
		if !topRequired[key] {
			t.Fatalf("schema top-level required missing %q", key)
		}
	}
	osEnum := stringSet(doc.Properties.Platform.Properties.OS.Enum)
	reasonEnum := stringSet(schemaReasonEnum(doc))
	if len(reasonEnum) != 6 {
		t.Fatalf("schema reason enum has %d words, want 6", len(reasonEnum))
	}

	installSeams(t)
	t.Setenv("CHROME_BIN", "")
	t.Setenv("NEKO_REPO_ROOT", t.TempDir())
	ClearCache()

	snap := ProbeAll()
	raw, err := json.Marshal(snap)
	if err != nil {
		t.Fatal(err)
	}
	var decoded map[string]any
	if err := json.Unmarshal(raw, &decoded); err != nil {
		t.Fatal(err)
	}
	if len(decoded) != 3 {
		t.Fatalf("top-level keys = %v, want exactly schema_version/platform/capabilities", decoded)
	}
	for key := range topRequired {
		if _, ok := decoded[key]; !ok {
			t.Fatalf("snapshot missing top-level key %q", key)
		}
	}
	if decoded["schema_version"] != SchemaVersion || SchemaVersion != "1" {
		t.Fatalf("schema_version = %v (SchemaVersion=%q)", decoded["schema_version"], SchemaVersion)
	}
	plat, ok := decoded["platform"].(map[string]any)
	if !ok {
		t.Fatalf("platform is not an object: %T", decoded["platform"])
	}
	osVal, _ := plat["os"].(string)
	if !osEnum[osVal] {
		t.Fatalf("platform.os = %q not in schema enum %v", osVal, doc.Properties.Platform.Properties.OS.Enum)
	}
	if _, ok := plat["arch"].(string); !ok {
		t.Fatalf("platform.arch is not a string: %T", plat["arch"])
	}

	caps, ok := decoded["capabilities"].(map[string]any)
	if !ok {
		t.Fatalf("capabilities is not an object: %T", decoded["capabilities"])
	}
	if len(caps) != len(doc.Properties.Capabilities.Required) {
		t.Fatalf("capabilities count %d != schema required %d", len(caps), len(doc.Properties.Capabilities.Required))
	}
	required := stringSet(doc.Properties.Capabilities.Required)
	for cid, rawProbe := range caps {
		if !required[cid] {
			t.Fatalf("capabilities has extra key %q not in schema required", cid)
		}
		entry, ok := rawProbe.(map[string]any)
		if !ok {
			t.Fatalf("%s: probe is not an object", cid)
		}
		if len(entry) != 5 {
			t.Fatalf("%s: probe keys = %v, want exactly the 5 required keys", cid, entry)
		}
		for _, key := range []string{"available", "reason", "tool_path", "version", "detail"} {
			if _, exists := entry[key]; !exists {
				t.Fatalf("%s: missing required key %q", cid, key)
			}
		}
		available, ok := entry["available"].(bool)
		if !ok {
			t.Fatalf("%s: available is not bool: %T", cid, entry["available"])
		}
		if entry["tool_path"] != nil {
			if _, ok := entry["tool_path"].(string); !ok {
				t.Fatalf("%s: tool_path must be string or null", cid)
			}
		}
		if entry["version"] != nil {
			if _, ok := entry["version"].(string); !ok {
				t.Fatalf("%s: version must be string or null", cid)
			}
		}
		if _, ok := entry["detail"].(map[string]any); !ok {
			t.Fatalf("%s: detail must be an object", cid)
		}
		if available {
			if entry["reason"] != nil {
				t.Fatalf("%s: available=true but reason=%v", cid, entry["reason"])
			}
		} else {
			reason, ok := entry["reason"].(string)
			if !ok || !reasonEnum[reason] {
				t.Fatalf("%s: unavailable reason=%v not in schema enum", cid, entry["reason"])
			}
		}
	}
}

// 3. Reason invariant for every probe (mirrors tests/test_capabilities.py:330).
func TestReasonInvariant(t *testing.T) {
	installSeams(t)
	t.Setenv("CHROME_BIN", "")
	t.Setenv("NEKO_REPO_ROOT", t.TempDir())
	ClearCache()

	snap := ProbeAll()
	for _, id := range CapabilityIDs {
		p, ok := snap.Capabilities[id]
		if !ok {
			t.Fatalf("snapshot missing %q", id)
		}
		if p.Detail == nil {
			t.Fatalf("%s: detail is nil", id)
		}
		if p.Available {
			if p.Reason != nil {
				t.Fatalf("%s: available probe has reason %q", id, *p.Reason)
			}
		} else {
			if p.Reason == nil || !isReason(*p.Reason) {
				t.Fatalf("%s: unavailable probe has invalid reason %v", id, p.Reason)
			}
		}
		// Probe() must satisfy the same invariant standalone.
		single := Probe(id)
		if single.Available != (single.Reason == nil) {
			t.Fatalf("%s: Probe() breaks available/reason invariant: %+v", id, single)
		}
	}
}

// 4. Unknown capability name degrades to probe_failed.
func TestProbeUnknownIsProbeFailed(t *testing.T) {
	installSeams(t)
	p := Probe("nope")
	if p.Available {
		t.Fatal("Probe(\"nope\") returned available=true")
	}
	if p.Reason == nil || *p.Reason != "probe_failed" {
		t.Fatalf("Probe(\"nope\") reason = %v, want probe_failed", p.Reason)
	}
	if len(p.Detail) != 0 {
		t.Fatalf("Probe(\"nope\") detail = %v, want {}", p.Detail)
	}
}

// 5. runCommand seam error/rc mapping and panic recovery.
func TestRunCommandSeamMapping(t *testing.T) {
	cases := []struct {
		name       string
		runErr     error
		stdout     string
		rc         int
		wantReason string
		wantOK     bool
		wantRC     int
		wantOutLen int // >0: exact rune length; 0: unchecked
	}{
		{
			name: "missing_binary_err_not_found", runErr: exec.ErrNotFound,
			stdout: "", rc: -1, wantReason: "missing_binary", wantOK: false, wantRC: -1,
		},
		{
			name: "missing_binary_os_not_exist", runErr: os.ErrNotExist,
			stdout: "", rc: -1, wantReason: "missing_binary", wantOK: false, wantRC: -1,
		},
		{
			name: "timeout_deadline_exceeded", runErr: context.DeadlineExceeded,
			stdout: "", rc: -1, wantReason: "timeout", wantOK: false, wantRC: -1,
		},
		{
			name: "other_error_probe_failed", runErr: errors.New("exec format error"),
			stdout: "", rc: -1, wantReason: "probe_failed", wantOK: false, wantRC: -1,
		},
		{
			name: "nonzero_exit_truncates_stdout", runErr: nil,
			stdout: strings.Repeat("x", 3000), rc: 7, wantReason: "nonzero_exit", wantOK: true,
			wantRC: 7, wantOutLen: 2000,
		},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			installSeams(t)
			lookPath = func(binary string) (string, error) { return "/usr/bin/" + binary, nil }
			runCommand = func(argv []string, timeout time.Duration) (string, int, error) {
				return tc.stdout, tc.rc, tc.runErr
			}
			out, rc, reason, ok := RunCmd("git", []string{"git", "--version"}, time.Second)
			if ok != tc.wantOK {
				t.Fatalf("ok = %v, want %v", ok, tc.wantOK)
			}
			if rc != tc.wantRC {
				t.Fatalf("rc = %d, want %d", rc, tc.wantRC)
			}
			if reason == nil || *reason != tc.wantReason {
				t.Fatalf("reason = %v, want %s", reason, tc.wantReason)
			}
			if lr := LastReason("git"); lr == nil || *lr != tc.wantReason {
				t.Fatalf("LastReason(git) = %v, want %s", lr, tc.wantReason)
			}
			if tc.wantOutLen > 0 {
				if got := len([]rune(out)); got != tc.wantOutLen {
					t.Fatalf("stdout rune length = %d, want %d", got, tc.wantOutLen)
				}
				if out != strings.Repeat("x", tc.wantOutLen) {
					t.Fatal("truncated stdout does not match prefix")
				}
			}
		})
	}

	t.Run("unparseable_nvidia_smi_is_parse_error", func(t *testing.T) {
		installSeams(t)
		lookPath = func(binary string) (string, error) { return "/usr/bin/" + binary, nil }
		runCommand = func(argv []string, timeout time.Duration) (string, int, error) {
			return "NVIDIA RTX, bogus, 1024, 2048, 3\n", 0, nil
		}
		ClearCache()
		p := Probe("gpu")
		if p.Available || p.Reason == nil || *p.Reason != "parse_error" {
			t.Fatalf("gpu probe = %+v, want parse_error", p)
		}
	})

	t.Run("panicking_run_command_is_recovered", func(t *testing.T) {
		installSeams(t)
		lookPath = func(binary string) (string, error) { return "/usr/bin/" + binary, nil }
		runCommand = func(argv []string, timeout time.Duration) (string, int, error) {
			panic("seam exploded")
		}
		out, rc, reason, ok := RunCmd("git", []string{"git", "--version"}, time.Second)
		if ok || rc != -1 || out != "" {
			t.Fatalf("panicking RunCmd = out:%q rc:%d ok:%v", out, rc, ok)
		}
		if reason == nil || *reason != "probe_failed" {
			t.Fatalf("panicking RunCmd reason = %v, want probe_failed", reason)
		}
		if lr := LastReason("git"); lr == nil || *lr != "probe_failed" {
			t.Fatalf("LastReason(git) = %v, want probe_failed", lr)
		}
	})

	t.Run("panicking_probe_is_recovered", func(t *testing.T) {
		installSeams(t)
		old, had := probes["git"]
		probes["git"] = func() ProbeResult { panic("probe exploded") }
		t.Cleanup(func() {
			if had {
				probes["git"] = old
			} else {
				delete(probes, "git")
			}
		})
		ClearCache()
		p := Probe("git")
		if p.Available || p.Reason == nil || *p.Reason != "probe_failed" {
			t.Fatalf("panicking Probe = %+v, want probe_failed", p)
		}
	})
}

// 6. Platform matrix: darwin/win32 rules (via currentOS seam).
func TestPlatformMatrix(t *testing.T) {
	t.Run("darwin", func(t *testing.T) {
		installSeams(t)
		currentOS = func() string { return "darwin" }
		t.Setenv("CHROME_BIN", "")
		t.Setenv("NEKO_REPO_ROOT", t.TempDir())
		ClearCache()

		snap := ProbeAll()
		if snap.Platform.OS != "darwin" {
			t.Fatalf("platform.os = %q, want darwin", snap.Platform.OS)
		}
		for _, id := range []string{"fs_mounts", "compsize"} {
			p := snap.Capabilities[id]
			if p.Available || p.Reason == nil || *p.Reason != "not_supported_platform" {
				t.Fatalf("%s on darwin = %+v, want not_supported_platform", id, p)
			}
		}
		if p := snap.Capabilities["chromium"]; p.Available || p.Reason == nil || *p.Reason != "missing_binary" {
			t.Fatalf("chromium on darwin without CHROME_BIN = %+v, want missing_binary", p)
		}
	})

	t.Run("win32", func(t *testing.T) {
		installSeams(t)
		currentOS = func() string { return "win32" }
		t.Setenv("CHROME_BIN", "")
		t.Setenv("NEKO_REPO_ROOT", t.TempDir())
		ClearCache()

		snap := ProbeAll()
		if snap.Platform.OS != "win32" {
			t.Fatalf("platform.os = %q, want win32", snap.Platform.OS)
		}
		for _, id := range []string{"fs_mounts", "compsize", "zfs", "paddle_worker"} {
			p := snap.Capabilities[id]
			if p.Available || p.Reason == nil || *p.Reason != "not_supported_platform" {
				t.Fatalf("%s on win32 = %+v, want not_supported_platform", id, p)
			}
		}
	})
}

// 7. TTL cache with a fixed clock + ClearCache + deep-copy isolation.
func TestTTLAndClearCache(t *testing.T) {
	installSeams(t)
	fixed := time.Unix(1000, 0)
	now = func() time.Time { return fixed }
	lookPath = func(binary string) (string, error) { return "/usr/bin/" + binary, nil }
	calls := 0
	runCommand = func(argv []string, timeout time.Duration) (string, int, error) {
		calls++
		return "git version 2.40.0\n", 0, nil
	}

	p1 := Probe("git")
	if !p1.Available || p1.Reason != nil {
		t.Fatalf("git probe = %+v, want available", p1)
	}
	afterFirst := calls
	if afterFirst == 0 {
		t.Fatal("first Probe(git) did not invoke runCommand")
	}

	// Second call within TTL must be served from cache.
	p2 := Probe("git")
	if calls != afterFirst {
		t.Fatalf("Probe within TTL re-ran commands: %d -> %d", afterFirst, calls)
	}
	// Mutating a returned copy must not pollute the cache.
	p2.Detail["commit"] = "mutated"
	p3 := Probe("git")
	if p3.Detail["commit"] == "mutated" {
		t.Fatal("Probe returned a shared Detail map; cache was mutated")
	}

	// Past TTL: re-probe.
	now = func() time.Time { return fixed.Add(TTL + time.Second) }
	Probe("git")
	if calls <= afterFirst {
		t.Fatalf("Probe after TTL did not re-probe: %d -> %d", afterFirst, calls)
	}

	// ClearCache forces a fresh probe even within TTL.
	beforeClear := calls
	ClearCache()
	Probe("git")
	if calls <= beforeClear {
		t.Fatalf("Probe after ClearCache did not re-probe: %d -> %d", beforeClear, calls)
	}
	if lr := LastReason("git"); lr != nil {
		t.Fatalf("LastReason(git) after ClearCache = %q, want nil", *lr)
	}
}

// 8. CHROME_BIN environment handling for chromium.
func TestChromiumChromeBin(t *testing.T) {
	t.Run("env_chrome_bin", func(t *testing.T) {
		installSeams(t)
		exe := filepath.Join(t.TempDir(), "chromium")
		if err := os.WriteFile(exe, []byte("#!/bin/sh\n"), 0o755); err != nil {
			t.Fatal(err)
		}
		t.Setenv("CHROME_BIN", exe)
		ClearCache()

		p := Probe("chromium")
		if !p.Available || p.Reason != nil {
			t.Fatalf("chromium = %+v, want available", p)
		}
		if p.ToolPath == nil || *p.ToolPath != exe {
			t.Fatalf("tool_path = %v, want %s", p.ToolPath, exe)
		}
		if got := p.Detail["source"]; got != "env:CHROME_BIN" {
			t.Fatalf("detail.source = %v, want env:CHROME_BIN", got)
		}
	})

	t.Run("unset_non_linux_missing_binary", func(t *testing.T) {
		installSeams(t)
		currentOS = func() string { return "darwin" }
		t.Setenv("CHROME_BIN", "")
		ClearCache()

		p := Probe("chromium")
		if p.Available || p.Reason == nil || *p.Reason != "missing_binary" {
			t.Fatalf("chromium = %+v, want missing_binary", p)
		}
		if got, exists := p.Detail["source"]; !exists || got != nil {
			t.Fatalf("detail.source = %v (exists=%v), want null", got, exists)
		}
	})

	t.Run("linux_default_path", func(t *testing.T) {
		installSeams(t)
		lookPath = func(binary string) (string, error) {
			if binary == "chromium" {
				return "/usr/bin/chromium", nil
			}
			return "", exec.ErrNotFound
		}
		t.Setenv("CHROME_BIN", "")
		ClearCache()

		p := Probe("chromium")
		if !p.Available || p.Reason != nil {
			t.Fatalf("chromium = %+v, want available", p)
		}
		if p.ToolPath == nil || *p.ToolPath != "/usr/bin/chromium" {
			t.Fatalf("tool_path = %v", p.ToolPath)
		}
		if got := p.Detail["source"]; got != "default_path" {
			t.Fatalf("detail.source = %v, want default_path", got)
		}
	})
}

// 9. ProbeAll with every command failing still returns all 11 keys and never panics.
func TestProbeAllAllFailNoPanic(t *testing.T) {
	t.Run("win32_all_unavailable", func(t *testing.T) {
		installSeams(t)
		currentOS = func() string { return "win32" }
		t.Setenv("CHROME_BIN", "")
		t.Setenv("NEKO_REPO_ROOT", t.TempDir())
		ClearCache()

		snap := ProbeAll()
		if snap.SchemaVersion != "1" {
			t.Fatalf("schema_version = %q", snap.SchemaVersion)
		}
		if len(snap.Capabilities) != 11 {
			t.Fatalf("capabilities = %d, want 11", len(snap.Capabilities))
		}
		for _, id := range CapabilityIDs {
			p, ok := snap.Capabilities[id]
			if !ok {
				t.Fatalf("missing capability %q", id)
			}
			if p.Available {
				t.Fatalf("%s unexpectedly available: %+v", id, p)
			}
			if p.Reason == nil || !isReason(*p.Reason) {
				t.Fatalf("%s reason = %v, want a valid reason", id, p.Reason)
			}
			if p.Detail == nil {
				t.Fatalf("%s detail is nil", id)
			}
		}
	})

	t.Run("linux_fs_mounts_is_the_only_allowed_available", func(t *testing.T) {
		installSeams(t)
		t.Setenv("CHROME_BIN", "")
		t.Setenv("NEKO_REPO_ROOT", t.TempDir())
		ClearCache()

		snap := ProbeAll()
		if len(snap.Capabilities) != 11 {
			t.Fatalf("capabilities = %d, want 11", len(snap.Capabilities))
		}
		for _, id := range CapabilityIDs {
			p := snap.Capabilities[id]
			if p.Available && id != "fs_mounts" {
				t.Fatalf("%s unexpectedly available under failing seams: %+v", id, p)
			}
			if !p.Available && (p.Reason == nil || !isReason(*p.Reason)) {
				t.Fatalf("%s invalid reason %v", id, p.Reason)
			}
		}
	})
}

// 10. paddle_worker reads RepoRoot()/ocr/config.json (injected via NEKO_REPO_ROOT).
func TestPaddleWorkerRepoRootInjection(t *testing.T) {
	setup := func(t *testing.T) (root, py, worker string) {
		t.Helper()
		installSeams(t)
		root = t.TempDir()
		t.Setenv("NEKO_REPO_ROOT", root)
		if err := os.MkdirAll(filepath.Join(root, "ocr"), 0o755); err != nil {
			t.Fatal(err)
		}
		py = filepath.Join(root, "py")
		worker = filepath.Join(root, "worker.py")
		if err := os.WriteFile(py, []byte("#!/bin/sh\n"), 0o755); err != nil {
			t.Fatal(err)
		}
		if err := os.WriteFile(worker, []byte("# worker\n"), 0o644); err != nil {
			t.Fatal(err)
		}
		writeConfig(t, root, map[string]any{
			"paddle_python": py,
			"paddle_worker": worker,
		})
		ClearCache()
		return root, py, worker
	}

	t.Run("ok_with_files", func(t *testing.T) {
		_, py, worker := setup(t)
		p := Probe("paddle_worker")
		if !p.Available || p.Reason != nil {
			t.Fatalf("paddle_worker = %+v, want available", p)
		}
		if p.ToolPath == nil || *p.ToolPath != py {
			t.Fatalf("tool_path = %v, want %s", p.ToolPath, py)
		}
		if p.Detail["paddle_python"] != py || p.Detail["paddle_worker"] != worker {
			t.Fatalf("detail = %v", p.Detail)
		}
	})

	t.Run("missing_keys", func(t *testing.T) {
		root, _, _ := setup(t)
		writeConfig(t, root, map[string]any{"unrelated": true})
		ClearCache()
		p := Probe("paddle_worker")
		if p.Available || p.Reason == nil || *p.Reason != "missing_binary" {
			t.Fatalf("paddle_worker = %+v, want missing_binary", p)
		}
		if p.Detail["paddle_python"] != nil || p.Detail["paddle_worker"] != nil {
			t.Fatalf("detail = %v, want nil fields", p.Detail)
		}
	})

	t.Run("missing_config_file", func(t *testing.T) {
		root, _, _ := setup(t)
		if err := os.Remove(filepath.Join(root, "ocr", "config.json")); err != nil {
			t.Fatal(err)
		}
		ClearCache()
		p := Probe("paddle_worker")
		if p.Available || p.Reason == nil || *p.Reason != "missing_binary" {
			t.Fatalf("paddle_worker = %+v, want missing_binary", p)
		}
	})

	t.Run("non_object_config_is_parse_error", func(t *testing.T) {
		root, _, _ := setup(t)
		if err := os.WriteFile(filepath.Join(root, "ocr", "config.json"), []byte("[]"), 0o644); err != nil {
			t.Fatal(err)
		}
		ClearCache()
		p := Probe("paddle_worker")
		if p.Available || p.Reason == nil || *p.Reason != "parse_error" {
			t.Fatalf("paddle_worker = %+v, want parse_error", p)
		}
	})

	t.Run("win32_not_supported_platform", func(t *testing.T) {
		_, _, _ = setup(t)
		currentOS = func() string { return "win32" }
		ClearCache()
		p := Probe("paddle_worker")
		if p.Available || p.Reason == nil || *p.Reason != "not_supported_platform" {
			t.Fatalf("paddle_worker = %+v, want not_supported_platform", p)
		}
	})
}

func writeConfig(t *testing.T, root string, cfg map[string]any) {
	t.Helper()
	data, err := json.Marshal(cfg)
	if err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(filepath.Join(root, "ocr", "config.json"), data, 0o644); err != nil {
		t.Fatal(err)
	}
}
