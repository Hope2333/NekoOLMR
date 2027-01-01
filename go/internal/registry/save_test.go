package registry

import (
	"bytes"
	"os"
	"path/filepath"
	"regexp"
	"strings"
	"testing"
	"time"
)

func withFixedNow(t *testing.T, ts time.Time) {
	t.Helper()
	old := nowFunc
	nowFunc = func() time.Time { return ts }
	t.Cleanup(func() { nowFunc = old })
}

func writeTempRegistry(t *testing.T, content string) string {
	t.Helper()
	dir := t.TempDir()
	path := filepath.Join(dir, "registry.json")
	if err := os.WriteFile(path, []byte(content), 0o644); err != nil {
		t.Fatal(err)
	}
	return path
}

func TestSaveBackupNamingAndSameSecondSuffix(t *testing.T) {
	withFixedNow(t, time.Date(2027, 1, 2, 12, 0, 0, 0, time.UTC))
	path := writeTempRegistry(t, "{\"a\": 1}\n")
	reg, err := Load(path)
	if err != nil {
		t.Fatal(err)
	}
	bak1, err := reg.Save()
	if err != nil {
		t.Fatalf("Save 1: %v", err)
	}
	if filepath.Base(bak1) != "registry.json.bak-20270102-120000" {
		t.Fatalf("backup 1 name = %s", filepath.Base(bak1))
	}
	if reg.LastBackup != bak1 {
		t.Fatalf("LastBackup = %q, want %q", reg.LastBackup, bak1)
	}
	// Backup holds the pre-save content.
	got, err := os.ReadFile(bak1)
	if err != nil {
		t.Fatal(err)
	}
	if string(got) != "{\"a\": 1}\n" {
		t.Fatalf("backup content = %q", got)
	}
	bak2, err := reg.Save()
	if err != nil {
		t.Fatalf("Save 2: %v", err)
	}
	if filepath.Base(bak2) != "registry.json.bak-20270102-120000-1" {
		t.Fatalf("backup 2 name = %s (same-second collision should get -1)", filepath.Base(bak2))
	}
	bak3, err := reg.Save()
	if err != nil {
		t.Fatalf("Save 3: %v", err)
	}
	if filepath.Base(bak3) != "registry.json.bak-20270102-120000-2" {
		t.Fatalf("backup 3 name = %s", filepath.Base(bak3))
	}
}

func TestSaveVersionRules(t *testing.T) {
	// Missing version (0) -> 1 -> 2; once > CURRENT_SCHEMA_VERSION(1) it stays.
	path := writeTempRegistry(t, "{\"a\": 1}\n")
	reg, err := Load(path)
	if err != nil {
		t.Fatal(err)
	}
	if reg.Version != 0 {
		t.Fatalf("initial version = %d, want 0", reg.Version)
	}
	if _, err := reg.Save(); err != nil {
		t.Fatal(err)
	}
	if reg.Version != 1 {
		t.Fatalf("after 1st save version = %d, want 1", reg.Version)
	}
	if _, err := reg.Save(); err != nil {
		t.Fatal(err)
	}
	if reg.Version != 2 {
		t.Fatalf("after 2nd save version = %d, want 2", reg.Version)
	}
	raw, err := os.ReadFile(path)
	if err != nil {
		t.Fatal(err)
	}
	reloaded, err := DecodeOrderedBytes(raw)
	if err != nil {
		t.Fatal(err)
	}
	if v, _ := reloaded.GetInt("version"); v != 2 {
		t.Fatalf("data.version = %v, want 2", reloaded.GetOrNil("version"))
	}
	if _, err := reg.Save(); err != nil {
		t.Fatal(err)
	}
	if reg.Version != 2 {
		t.Fatalf("version > CURRENT must stay unchanged, got %d", reg.Version)
	}
}

func TestSaveFailureRollsBackVersionAndLeavesFile(t *testing.T) {
	withFixedNow(t, time.Date(2027, 1, 2, 12, 0, 0, 0, time.UTC))
	path := writeTempRegistry(t, "{\"a\": 1}\n")
	reg, err := Load(path)
	if err != nil {
		t.Fatal(err)
	}
	// Block the tmp file path so writing fails.
	tmp := filepath.Join(filepath.Dir(path), "."+filepath.Base(path)+".tmp")
	if err := os.Mkdir(tmp, 0o755); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(filepath.Join(tmp, "blocker"), []byte("x"), 0o644); err != nil {
		t.Fatal(err)
	}
	before, _ := os.ReadFile(path)
	if _, err := reg.Save(); err == nil {
		t.Fatal("Save should fail when tmp path is blocked")
	}
	if reg.Version != 0 {
		t.Fatalf("version must roll back to 0, got %d", reg.Version)
	}
	if _, exists := reg.Data.Get("version"); exists {
		t.Fatal("data.version must be rolled back (removed) on failure")
	}
	after, _ := os.ReadFile(path)
	if !bytes.Equal(before, after) {
		t.Fatal("registry file must remain unchanged after failed Save")
	}
}

func TestPruneBackupsKeepsNewestTen(t *testing.T) {
	dir := t.TempDir()
	path := filepath.Join(dir, "registry.json")
	if err := os.WriteFile(path, []byte("{\"a\": 1}\n"), 0o644); err != nil {
		t.Fatal(err)
	}
	base := time.Date(2020, 1, 1, 0, 0, 0, 0, time.UTC)
	for i := 0; i < 15; i++ {
		b := filepath.Join(dir, "registry.json.bak-20200101-0000"+string(rune('0'+i/10))+string(rune('0'+i%10)))
		if err := os.WriteFile(b, []byte("old"), 0o644); err != nil {
			t.Fatal(err)
		}
		ts := base.Add(time.Duration(i) * time.Minute)
		if err := os.Chtimes(b, ts, ts); err != nil {
			t.Fatal(err)
		}
	}
	reg, err := Load(path)
	if err != nil {
		t.Fatal(err)
	}
	if _, err := reg.Save(); err != nil {
		t.Fatal(err)
	}
	entries, err := os.ReadDir(dir)
	if err != nil {
		t.Fatal(err)
	}
	var baks []string
	for _, e := range entries {
		if strings.HasPrefix(e.Name(), "registry.json.bak-") {
			baks = append(baks, e.Name())
		}
	}
	if len(baks) != 10 {
		t.Fatalf("backup count = %d, want 10 (%v)", len(baks), baks)
	}
	// Newest must be kept, oldest dropped.
	for _, b := range baks {
		if strings.HasSuffix(b, "000000") || strings.HasSuffix(b, "000001") || strings.HasSuffix(b, "000002") ||
			strings.HasSuffix(b, "000003") || strings.HasSuffix(b, "000004") || strings.HasSuffix(b, "000005") {
			t.Fatalf("old backup %s should have been pruned", b)
		}
	}
}

func TestSaveParityWithPythonGolden(t *testing.T) {
	metaRaw, err := os.ReadFile("testdata/registry.meta.json")
	if err != nil {
		t.Fatal(err)
	}
	meta, err := DecodeOrderedBytes(metaRaw)
	if err != nil {
		t.Fatal(err)
	}
	expected, err := os.ReadFile("testdata/registry.saved.expected.json")
	if err != nil {
		t.Fatal(err)
	}
	input, err := os.ReadFile("testdata/registry.input.json")
	if err != nil {
		t.Fatal(err)
	}
	work := filepath.Join(t.TempDir(), "registry.json")
	if err := os.WriteFile(work, input, 0o644); err != nil {
		t.Fatal(err)
	}
	reg, err := Load(work)
	if err != nil {
		t.Fatal(err)
	}
	versionBefore, _ := meta.GetInt("version_before")
	if reg.Version != versionBefore {
		t.Fatalf("version_before = %d, meta says %d", reg.Version, versionBefore)
	}
	ops, _ := meta.GetSlice("ops")
	if len(ops) != 5 {
		t.Fatalf("ops len = %d, want 5", len(ops))
	}
	for i, rawOp := range ops {
		op, ok := rawOp.(*OrderedObject)
		if !ok {
			t.Fatalf("op %d not an object", i)
		}
		kind, _ := op.GetString("op")
		name, _ := op.GetString("name")
		switch kind {
		case "add-model":
			cfg, _ := op.GetObj("cfg")
			if err := reg.AddModel(name, cfg); err != nil {
				t.Fatalf("op %d add-model: %v", i, err)
			}
		case "update-model":
			cfg, _ := op.GetObj("cfg")
			if err := reg.UpdateModel(name, cfg); err != nil {
				t.Fatalf("op %d update-model: %v", i, err)
			}
		case "remove-model":
			if err := reg.RemoveModel(name); err != nil {
				t.Fatalf("op %d remove-model: %v", i, err)
			}
		case "set-tool-mode":
			mode, _ := op.GetString("mode")
			if err := reg.SetToolMode(mode); err != nil {
				t.Fatalf("op %d set-tool-mode: %v", i, err)
			}
		case "set-default":
			if err := reg.SetDefault(name); err != nil {
				t.Fatalf("op %d set-default: %v", i, err)
			}
		default:
			t.Fatalf("op %d unknown kind %q", i, kind)
		}
		if _, err := reg.Save(); err != nil {
			t.Fatalf("op %d save: %v", i, err)
		}
	}
	versionAfter, _ := meta.GetInt("version_after")
	if reg.Version != versionAfter {
		t.Fatalf("version_after = %d, meta says %d", reg.Version, versionAfter)
	}
	if reg.LastBackup == "" {
		t.Fatal("LastBackup must be set after saves on existing file")
	}
	pattern := `^registry\.json\.bak-\d{8}-\d{6}(-\d+)?$`
	if !regexp.MustCompile(pattern).MatchString(filepath.Base(reg.LastBackup)) {
		t.Fatalf("backup name %q does not match backup_pattern", filepath.Base(reg.LastBackup))
	}
	got, err := os.ReadFile(work)
	if err != nil {
		t.Fatal(err)
	}
	if !bytes.Equal(got, expected) {
		// Report first differing byte for debugging.
		idx := -1
		for i := 0; i < len(got) && i < len(expected); i++ {
			if got[i] != expected[i] {
				idx = i
				break
			}
		}
		if idx < 0 {
			idx = len(got)
			if len(expected) < idx {
				idx = len(expected)
			}
		}
		lo := idx - 80
		if lo < 0 {
			lo = 0
		}
		gh := idx + 80
		if gh > len(got) {
			gh = len(got)
		}
		eh := idx + 80
		if eh > len(expected) {
			eh = len(expected)
		}
		t.Fatalf("saved bytes differ from Python golden at byte %d (got %d bytes, want %d)\n got: %q\nwant: %q",
			idx, len(got), len(expected), got[lo:gh], expected[lo:eh])
	}
}
