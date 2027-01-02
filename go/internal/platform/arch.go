package platform

import (
	"os"
	"path/filepath"
	"runtime"
)

// ArchName returns the architecture name spelled the way Python's
// platform.machine() reports it on each OS. The capabilities contract
// (contracts/capabilities/capabilities.schema.json) stores this raw value:
//
//	linux  amd64 -> x86_64     linux  arm64 -> aarch64
//	darwin amd64 -> x86_64     darwin arm64 -> arm64
//	windows amd64 -> AMD64
//
// Any other OS/arch pair falls back to runtime.GOARCH unchanged so callers
// never get an empty string.
func ArchName() string {
	switch OSName() {
	case "linux":
		switch runtime.GOARCH {
		case "amd64":
			return "x86_64"
		case "arm64":
			return "aarch64"
		}
	case "darwin":
		switch runtime.GOARCH {
		case "amd64":
			return "x86_64"
		case "arm64":
			return "arm64"
		}
	case "windows":
		if runtime.GOARCH == "amd64" {
			return "AMD64"
		}
	}
	return runtime.GOARCH
}

// RepoRoot resolves the NekoOLMR repository root (the directory that contains
// ocr/config.json and the go/ module). Resolution order:
//
//  1. NEKO_REPO_ROOT environment variable (non-empty, returned verbatim);
//  2. walk up from the executable directory until a directory containing
//     go.mod is found (the Go module lives in <root>/go, so its parent is
//     the repo root);
//  3. walk up from os.Getwd() the same way;
//  4. fall back to os.Getwd() (or "." if even that fails).
func RepoRoot() string {
	if env := os.Getenv("NEKO_REPO_ROOT"); env != "" {
		return env
	}
	if exe, err := os.Executable(); err == nil {
		if root, ok := findGoModRoot(filepath.Dir(exe)); ok {
			return root
		}
	}
	if cwd, err := os.Getwd(); err == nil {
		if root, ok := findGoModRoot(cwd); ok {
			return root
		}
		return cwd
	}
	return "."
}

// findGoModRoot walks up from start looking for go.mod. When go.mod sits in a
// directory named "go" (the module root of this repo), the parent repo root is
// returned instead, matching gateway/capabilities.py REPO_ROOT.
func findGoModRoot(start string) (string, bool) {
	dir := filepath.Clean(start)
	for {
		if _, err := os.Stat(filepath.Join(dir, "go.mod")); err == nil {
			if filepath.Base(dir) == "go" {
				parent := filepath.Dir(dir)
				if parent != dir {
					return parent, true
				}
			}
			return dir, true
		}
		parent := filepath.Dir(dir)
		if parent == dir {
			return "", false
		}
		dir = parent
	}
}
