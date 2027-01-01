// Package preflight is the Go port of net/preflight.py: non-blocking startup
// checks for the mihomo binary and runtime dependencies.
package preflight

import (
	"fmt"
	"go/build"
	"os"
	"os/exec"
	"path/filepath"
	"runtime/debug"
	"strings"

	"neko-olmr/go/internal/constants"
	"neko-olmr/go/internal/store"
)

const (
	// MihomoBinaryName is the external binary name.
	MihomoBinaryName = "mihomo"
	// MihomoBinEnv explicitly overrides the binary path.
	MihomoBinEnv = "NEKO_MIHOMO_BIN"
	// LegacyMihomoBinEnv is the legacy override name (new name wins).
	LegacyMihomoBinEnv = "NEKOROUTER_MIHOMO_BIN"
	// GetMihomoScript is the repository script hint printed when missing.
	GetMihomoScript = "bin/get-mihomo.sh"
)

// DefaultMihomoBin is the constants fallback (variable so tests can isolate
// the machine's /usr/bin/mihomo, mirroring the Python monkeypatch fixture).
var DefaultMihomoBin = constants.MihomoBinDefault

// Requirement is a dependency whitelist entry: module import name + package.
type Requirement struct {
	Module  string
	Package string
}

// RuntimeRequirements is the runtime dependency whitelist. The Go port only
// depends on gopkg.in/yaml.v3 (aiohttp/PyYAML were Python-only).
var RuntimeRequirements = []Requirement{
	{Module: "yaml", Package: "gopkg.in/yaml.v3"},
}

// DevRequirements is the dev dependency whitelist (Go tests use stdlib).
var DevRequirements = []Requirement{}

// RequirementCheck is the probe result of one dependency.
type RequirementCheck struct {
	Module    string
	Package   string
	Available bool
	Origin    *string
}

// MihomoCheck is the mihomo binary preflight result.
type MihomoCheck struct {
	Found      bool
	Path       string
	Searched   []string
	Executable bool
}

// Hint returns the readable guidance when missing/not executable, nil when ok.
func (m MihomoCheck) Hint() *string {
	if !m.Found {
		text := MissingMihomoHint(m.Searched)
		return &text
	}
	if !m.Executable {
		text := fmt.Sprintf("nekorouter: mihomo 二进制 %s 不可执行（缺少执行位）；请执行 chmod 700 %s，或重新运行 %s", m.Path, m.Path, GetMihomoScript)
		return &text
	}
	return nil
}

func venvPython() string {
	if value := os.Getenv("NEKOROUTER_PYTHON"); value != "" {
		return value
	}
	return ".venv/bin/python"
}

func expandUser(path string) string {
	if path == "~" || strings.HasPrefix(path, "~/") {
		if home, err := os.UserHomeDir(); err == nil {
			if path == "~" {
				return home
			}
			return filepath.Join(home, path[2:])
		}
	}
	return path
}

// MihomoCandidatePaths returns the search order (deduped, order preserved).
// An explicit path (argument, then NEKO_MIHOMO_BIN, then the legacy env var)
// restricts the search to that single path.
func MihomoCandidatePaths(explicit string) []string {
	if explicit == "" {
		explicit = os.Getenv(MihomoBinEnv)
	}
	if explicit == "" {
		explicit = os.Getenv(LegacyMihomoBinEnv)
	}
	if explicit != "" {
		return []string{expandUser(explicit)}
	}
	candidates := []string{
		expandUser(DefaultMihomoBin),
		filepath.Join(store.DataDir(), "bin", MihomoBinaryName),
		filepath.Join(store.MihomoDir(), MihomoBinaryName),
	}
	ordered := make([]string, 0, len(candidates))
	seen := map[string]bool{}
	for _, path := range candidates {
		if !seen[path] {
			seen[path] = true
			ordered = append(ordered, path)
		}
	}
	return ordered
}

func isRegularFile(path string) bool {
	info, err := os.Stat(path)
	return err == nil && info.Mode().IsRegular()
}

// FindMihomoBinary locates the mihomo binary; returns "" when not found.
func FindMihomoBinary(explicit string) string {
	candidates := MihomoCandidatePaths(explicit)
	for _, candidate := range candidates {
		if isRegularFile(candidate) {
			return candidate
		}
	}
	if len(candidates) > 1 {
		if located, err := exec.LookPath(MihomoBinaryName); err == nil {
			return located
		}
	}
	return ""
}

// CheckMihomo performs the non-blocking binary preflight.
func CheckMihomo(explicit string) MihomoCheck {
	searched := MihomoCandidatePaths(explicit)
	found := FindMihomoBinary(explicit)
	if found == "" {
		return MihomoCheck{Found: false, Path: "", Searched: searched, Executable: false}
	}
	info, err := os.Stat(found)
	executable := err == nil && info.Mode()&0o111 != 0
	return MihomoCheck{Found: true, Path: found, Searched: searched, Executable: executable}
}

func findSpec(module, pkg string) (string, bool) {
	ctx := build.Default
	if info, err := ctx.Import(module, "", build.FindOnly); err == nil && info.Dir != "" {
		return info.Dir, true
	}
	if info, err := ctx.Import(pkg, "", build.FindOnly); err == nil && info.Dir != "" {
		return info.Dir, true
	}
	if buildInfo, ok := debug.ReadBuildInfo(); ok {
		for _, dep := range buildInfo.Deps {
			if dep.Path == module || dep.Path == pkg {
				return dep.Path, true
			}
		}
	}
	return "", false
}

// CheckRuntimeRequirements probes each dependency without executing code.
func CheckRuntimeRequirements(requirements []Requirement) []RequirementCheck {
	results := make([]RequirementCheck, 0, len(requirements))
	for _, req := range requirements {
		origin, available := findSpec(req.Module, req.Package)
		check := RequirementCheck{Module: req.Module, Package: req.Package, Available: available}
		if available {
			value := origin
			check.Origin = &value
		}
		results = append(results, check)
	}
	return results
}

// MissingRequirementHint returns the readable guidance for missing deps.
func MissingRequirementHint(missing []RequirementCheck) string {
	names := make([]string, 0, len(missing))
	for _, item := range missing {
		names = append(names, item.Package)
	}
	return fmt.Sprintf("nekorouter: 缺少运行时依赖 %s；请先执行 `%s -m pip install aiohttp PyYAML pytest pytest-asyncio`", strings.Join(names, ", "), venvPython())
}

// MissingMihomoHint returns the readable guidance for a missing binary.
func MissingMihomoHint(searched []string) string {
	if len(searched) == 0 {
		searched = MihomoCandidatePaths("")
	}
	where := strings.Join(searched, ", ")
	return fmt.Sprintf("nekorouter: 未找到 mihomo 二进制（已查找：%s）；网络层暂不可用。请先执行 %s 下载安装。", where, GetMihomoScript)
}
