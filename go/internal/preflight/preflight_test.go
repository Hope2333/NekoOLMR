package preflight

import (
	"os"
	"path/filepath"
	"strings"
	"testing"

	"neko-olmr/go/internal/constants"
	"neko-olmr/go/internal/store"
)

func setupHome(t *testing.T) string {
	t.Helper()
	home := t.TempDir()
	t.Setenv("HOME", home)
	t.Setenv(MihomoBinEnv, "")
	t.Setenv(LegacyMihomoBinEnv, "")
	t.Setenv(constants.MihomoBinEnv, "")
	DefaultMihomoBin = filepath.Join(home, "no-such-default-mihomo")
	return home
}

func makeExecutable(t *testing.T, path string) string {
	t.Helper()
	if err := os.MkdirAll(filepath.Dir(path), 0o755); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(path, []byte("#!/bin/sh\nexit 0\n"), 0o700); err != nil {
		t.Fatal(err)
	}
	return path
}

func TestDefaultCandidatesCoverBothLayouts(t *testing.T) {
	home := setupHome(t)
	paths := MihomoCandidatePaths("")
	if len(paths) != 3 {
		t.Fatalf("paths = %v", paths)
	}
	if paths[0] != filepath.Join(home, "no-such-default-mihomo") {
		t.Fatalf("paths[0] = %s", paths[0])
	}
	if paths[1] != filepath.Join(home, ".local/share/nekorouter/bin/mihomo") {
		t.Fatalf("paths[1] = %s", paths[1])
	}
	if paths[2] != filepath.Join(home, ".local/share/nekorouter/mihomo/mihomo") {
		t.Fatalf("paths[2] = %s", paths[2])
	}
}

func TestExplicitPathShortCircuits(t *testing.T) {
	setupHome(t)
	paths := MihomoCandidatePaths("/tmp/elsewhere/mihomo")
	if len(paths) != 1 || paths[0] != "/tmp/elsewhere/mihomo" {
		t.Fatalf("paths = %v", paths)
	}
}

func TestEnvOverridesCandidates(t *testing.T) {
	setupHome(t)
	t.Setenv(MihomoBinEnv, "/tmp/from-env/mihomo")
	paths := MihomoCandidatePaths("")
	if len(paths) != 1 || paths[0] != "/tmp/from-env/mihomo" {
		t.Fatalf("paths = %v", paths)
	}
}

func TestMissingExplicitPathYieldsHint(t *testing.T) {
	setupHome(t)
	absent := filepath.Join(t.TempDir(), "definitely-not-here", "mihomo")
	if FindMihomoBinary(absent) != "" {
		t.Fatalf("expected not found")
	}
	result := CheckMihomo(absent)
	if result.Found || result.Path != "" || result.Executable || result.Hint() == nil {
		t.Fatalf("unexpected result: %+v", result)
	}
	if !strings.Contains(*result.Hint(), GetMihomoScript) || !strings.Contains(*result.Hint(), absent) {
		t.Fatalf("hint = %s", *result.Hint())
	}
}

func TestMissingHintListsSearchedPaths(t *testing.T) {
	setupHome(t)
	hint := MissingMihomoHint(nil)
	for _, path := range MihomoCandidatePaths("") {
		if !strings.Contains(hint, path) {
			t.Fatalf("hint missing %s: %s", path, hint)
		}
	}
	if !strings.Contains(hint, GetMihomoScript) {
		t.Fatalf("hint missing script: %s", hint)
	}
}

func TestFoundExecutableHasNoHint(t *testing.T) {
	setupHome(t)
	binary := makeExecutable(t, filepath.Join(t.TempDir(), "mihomo"))
	result := CheckMihomo(binary)
	if !result.Found || result.Path != binary || !result.Executable || result.Hint() != nil {
		t.Fatalf("unexpected result: %+v", result)
	}
}

func TestFoundNotExecutableReportsChmod(t *testing.T) {
	setupHome(t)
	binary := filepath.Join(t.TempDir(), "mihomo")
	if err := os.WriteFile(binary, []byte("data"), 0o600); err != nil {
		t.Fatal(err)
	}
	result := CheckMihomo(binary)
	if !result.Found || result.Executable || result.Hint() == nil || !strings.Contains(*result.Hint(), "chmod 700") {
		t.Fatalf("unexpected result: %+v", result)
	}
}

func TestEnvOverrideLocatesInstalledBinary(t *testing.T) {
	setupHome(t)
	binary := makeExecutable(t, filepath.Join(t.TempDir(), "custom-mihomo"))
	t.Setenv(MihomoBinEnv, binary)
	result := CheckMihomo("")
	if !result.Found || result.Path != binary || result.Hint() != nil {
		t.Fatalf("unexpected result: %+v", result)
	}
}

func TestLegacyEnvStillCompatible(t *testing.T) {
	setupHome(t)
	binary := makeExecutable(t, filepath.Join(t.TempDir(), "legacy-mihomo"))
	t.Setenv(LegacyMihomoBinEnv, binary)
	paths := MihomoCandidatePaths("")
	if len(paths) != 1 || paths[0] != binary {
		t.Fatalf("paths = %v", paths)
	}
	if CheckMihomo("").Path != binary {
		t.Fatalf("expected legacy binary")
	}
}

func TestNewEnvPreferredOverLegacy(t *testing.T) {
	setupHome(t)
	dir := t.TempDir()
	newBin := makeExecutable(t, filepath.Join(dir, "new-mihomo"))
	oldBin := makeExecutable(t, filepath.Join(dir, "old-mihomo"))
	t.Setenv(MihomoBinEnv, newBin)
	t.Setenv(LegacyMihomoBinEnv, oldBin)
	if CheckMihomo("").Path != newBin {
		t.Fatalf("expected new env binary")
	}
}

func TestConstantsFallbackFound(t *testing.T) {
	setupHome(t)
	binary := makeExecutable(t, filepath.Join(t.TempDir(), "const-mihomo"))
	DefaultMihomoBin = binary
	result := CheckMihomo("")
	if !result.Found || result.Path != binary || result.Hint() != nil {
		t.Fatalf("unexpected result: %+v", result)
	}
}

func TestDefaultLayoutBinaryFound(t *testing.T) {
	home := setupHome(t)
	target := filepath.Join(home, ".local/share/nekorouter/bin/mihomo")
	makeExecutable(t, target)
	result := CheckMihomo("")
	if !result.Found || result.Path != target || result.Hint() != nil {
		t.Fatalf("unexpected result: %+v", result)
	}
}

func TestStoreLayoutBinaryFoundAsFallback(t *testing.T) {
	home := setupHome(t)
	target := filepath.Join(home, ".local/share/nekorouter/mihomo/mihomo")
	makeExecutable(t, target)
	if got := FindMihomoBinary(""); got != target {
		t.Fatalf("got %s, want %s", got, target)
	}
}

func TestRequirementProbeReportsMissingModule(t *testing.T) {
	checks := CheckRuntimeRequirements([]Requirement{
		{Module: "fmt", Package: "fmt"},
		{Module: "definitely_missing_xyz", Package: "definitely-missing"},
	})
	if len(checks) != 2 {
		t.Fatalf("checks = %+v", checks)
	}
	if !checks[0].Available || checks[0].Origin == nil {
		t.Fatalf("fmt should be available: %+v", checks[0])
	}
	if checks[1].Available || checks[1].Origin != nil {
		t.Fatalf("missing module should be unavailable: %+v", checks[1])
	}
}

func TestRuntimeRequirementsDefault(t *testing.T) {
	checks := CheckRuntimeRequirements(RuntimeRequirements)
	if len(checks) != 1 || checks[0].Package != "gopkg.in/yaml.v3" {
		t.Fatalf("checks = %+v", checks)
	}
	if !checks[0].Available {
		t.Fatalf("yaml dependency should be available: %+v", checks[0])
	}
}

func TestMissingRequirementHintNamesPackagesAndPip(t *testing.T) {
	hint := MissingRequirementHint([]RequirementCheck{{Module: "aiohttp", Package: "aiohttp", Available: false}})
	if !strings.Contains(hint, "aiohttp") || !strings.Contains(hint, "-m pip install") {
		t.Fatalf("hint = %s", hint)
	}
}

func TestPreflightDoesNotTouchStateSecret(t *testing.T) {
	home := setupHome(t)
	state := filepath.Join(home, ".local/share/nekorouter/run/state.json")
	if err := os.MkdirAll(filepath.Dir(state), 0o755); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(state, []byte(`{"msg_seq": 1, "secret": "deadbeef"}`), 0o600); err != nil {
		t.Fatal(err)
	}
	before, _ := os.Stat(state)
	CheckMihomo("")
	CheckRuntimeRequirements(RuntimeRequirements)
	data, _ := os.ReadFile(state)
	if string(data) != `{"msg_seq": 1, "secret": "deadbeef"}` {
		t.Fatalf("state changed: %s", data)
	}
	after, _ := os.Stat(state)
	if !after.ModTime().Equal(before.ModTime()) {
		t.Fatalf("state mtime changed")
	}
}

func TestStoreDataDirMatchesLayout(t *testing.T) {
	home := setupHome(t)
	if store.DataDir() != filepath.Join(home, ".local/share/nekorouter") {
		t.Fatalf("DataDir = %s", store.DataDir())
	}
}
