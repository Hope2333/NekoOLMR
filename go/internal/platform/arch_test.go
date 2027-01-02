package platform

import (
	"os"
	"path/filepath"
	"testing"
)

func TestArchName(t *testing.T) {
	if got := ArchName(); got == "" {
		t.Fatal("ArchName() is empty")
	}
}

func TestRepoRootEnvOverride(t *testing.T) {
	want := t.TempDir()
	t.Setenv("NEKO_REPO_ROOT", want)
	if got := RepoRoot(); got != want {
		t.Fatalf("RepoRoot() = %q, want %q", got, want)
	}
}

func TestRepoRootFindsRepo(t *testing.T) {
	t.Setenv("NEKO_REPO_ROOT", "")
	root := RepoRoot()
	if _, err := os.Stat(filepath.Join(root, "ocr", "config.json")); err != nil {
		t.Fatalf("RepoRoot() = %q, no ocr/config.json: %v", root, err)
	}
}
