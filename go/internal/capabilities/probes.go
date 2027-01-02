package capabilities

import (
	"encoding/json"
	"errors"
	"os"
	"path/filepath"
	"strconv"
	"strings"
	"time"

	"neko-olmr/go/internal/platform"
)

// probes maps each capability id to its probe function.
var probes = map[string]func() ProbeResult{
	"gpu":             probeGPU,
	"fs_mounts":       probeFSMounts,
	"compsize":        probeCompsize,
	"zfs":             probeZFS,
	"ffmpeg":          probeFFmpeg,
	"ffprobe":         probeFFprobe,
	"git":             probeGit,
	"chromium":        probeChromium,
	"xz":              probeXZ,
	"paddle_worker":   probePaddleWorker,
	"service_manager": probeServiceManager,
}

func probeGPU() ProbeResult {
	path := which("nvidia-smi")
	if path == "" {
		return unavailProbe("missing_binary", nil, nil)
	}
	res, errReason := execCommand("gpu", []string{
		path,
		"--query-gpu=name,memory.total,memory.used,memory.free,utilization.gpu",
		"--format=csv,noheader,nounits",
	}, 1500*time.Millisecond)
	if errReason != "" {
		return unavailProbe(errReason, &path, nil)
	}
	if res.returncode != 0 {
		return unavailProbe("nonzero_exit", &path, map[string]any{
			"returncode": res.returncode,
			"stdout":     truncate(res.stdout, 500),
		})
	}
	line := firstLine(res.stdout)
	if line == "" {
		return unavailProbe("parse_error", &path, nil)
	}
	parts := strings.Split(line, ",")
	if len(parts) < 5 {
		return unavailProbe("parse_error", &path, nil)
	}
	for i := range parts {
		parts[i] = strings.TrimSpace(parts[i])
	}
	vals := make([]float64, 4)
	for i := 0; i < 4; i++ {
		v, err := strconv.ParseFloat(parts[i+1], 64)
		if err != nil {
			return unavailProbe("parse_error", &path, nil)
		}
		vals[i] = v
	}
	detail := map[string]any{
		"name":      parts[0],
		"total_mib": num(vals[0]),
		"used_mib":  num(vals[1]),
		"free_mib":  num(vals[2]),
		"util_pct":  num(vals[3]),
	}
	var version *string
	vres, verr := execCommand("gpu", []string{
		path,
		"--query-gpu=driver_version",
		"--format=csv,noheader,nounits",
	}, 1500*time.Millisecond)
	if verr == "" && vres.returncode == 0 {
		version = versionFrom(vres.stdout)
	}
	return okProbe(&path, version, detail)
}

func probeCompsize() ProbeResult {
	if currentOS() != "linux" {
		return unavailProbe("not_supported_platform", nil, nil)
	}
	path := which("compsize")
	if path == "" {
		return unavailProbe("missing_binary", nil, nil)
	}
	res, errReason := execCommand("compsize", []string{path, "-b", platform.RepoRoot()}, 5000*time.Millisecond)
	if errReason != "" {
		return unavailProbe(errReason, &path, nil)
	}
	detail := map[string]any{
		"stdout":     truncate(res.stdout, 2000),
		"returncode": res.returncode,
		"applicable": res.returncode == 0,
	}
	if res.returncode != 0 {
		return unavailProbe("nonzero_exit", &path, detail)
	}
	return okProbe(&path, nil, detail)
}

func probeZFS() ProbeResult {
	if currentOS() == "win32" {
		return unavailProbe("not_supported_platform", nil, nil)
	}
	path := which("zfs")
	if path == "" {
		return unavailProbe("missing_binary", nil, nil)
	}
	res, errReason := execCommand("zfs", []string{
		path, "get", "-H", "-p", "-o", "value,property",
		"compressratio,used,logicalused", platform.RepoRoot(),
	}, 5000*time.Millisecond)
	if errReason != "" {
		return unavailProbe(errReason, &path, nil)
	}
	detail := map[string]any{
		"stdout":     truncate(res.stdout, 2000),
		"returncode": res.returncode,
		"applicable": res.returncode == 0,
	}
	if res.returncode != 0 {
		return unavailProbe("nonzero_exit", &path, detail)
	}
	return okProbe(&path, nil, detail)
}

func versionedBinary(name, binary string, detail map[string]any) ProbeResult {
	path := which(binary)
	if path == "" {
		return unavailProbe("missing_binary", nil, nil)
	}
	res, errReason := execCommand(name, []string{path, "-version"}, 5000*time.Millisecond)
	if errReason != "" {
		return unavailProbe(errReason, &path, nil)
	}
	if res.returncode != 0 {
		return unavailProbe("nonzero_exit", &path, nil)
	}
	if detail == nil {
		detail = map[string]any{}
	}
	if name == "ffmpeg" {
		detail["path"] = path
	}
	return okProbe(&path, versionFrom(res.stdout), detail)
}

func probeFFmpeg() ProbeResult {
	return versionedBinary("ffmpeg", "ffmpeg", nil)
}

func probeFFprobe() ProbeResult {
	return versionedBinary("ffprobe", "ffprobe", map[string]any{"duration_s": nil})
}

func probeGit() ProbeResult {
	path := which("git")
	if path == "" {
		return unavailProbe("missing_binary", nil, nil)
	}
	res, errReason := execCommand("git", []string{path, "--version"}, 3000*time.Millisecond)
	if errReason != "" {
		return unavailProbe(errReason, &path, nil)
	}
	if res.returncode != 0 {
		return unavailProbe("nonzero_exit", &path, nil)
	}
	version := versionFrom(res.stdout)

	bestEffort := func(args ...string) *string {
		argv := append([]string{path, "-C", platform.RepoRoot()}, args...)
		gres, gerr := execCommand("git", argv, 3000*time.Millisecond)
		if gerr != "" || gres.returncode != 0 {
			return nil
		}
		v := strings.TrimSpace(gres.stdout)
		if v == "" {
			return nil
		}
		return &v
	}
	orDefault := func(p *string, def string) string {
		if p == nil {
			return def
		}
		return *p
	}
	commit := bestEffort("rev-parse", "HEAD")
	short := bestEffort("rev-parse", "--short", "HEAD")
	branch := bestEffort("rev-parse", "--abbrev-ref", "HEAD")
	describe := bestEffort("describe", "--tags", "--always")
	date := bestEffort("log", "-1", "--format=%cI")
	subject := bestEffort("log", "-1", "--format=%s")
	porcelain := bestEffort("status", "--porcelain")
	remote := bestEffort("remote", "get-url", "origin")

	dirty := false
	if porcelain != nil && strings.TrimSpace(*porcelain) != "" {
		dirty = true
	}
	detail := map[string]any{
		"commit":   orDefault(commit, "unknown"),
		"short":    orDefault(short, "unknown"),
		"branch":   orDefault(branch, ""),
		"describe": orDefault(describe, ""),
		"date":     orDefault(date, ""),
		"subject":  orDefault(subject, ""),
		"dirty":    dirty,
		"remote":   orDefault(remote, ""),
	}
	return okProbe(&path, version, detail)
}

func probeChromium() ProbeResult {
	if env := os.Getenv("CHROME_BIN"); env != "" {
		resolved := which(env)
		if resolved == "" && isFile(env) {
			resolved = env
		}
		detail := map[string]any{"source": "env:CHROME_BIN"}
		if resolved == "" {
			return unavailProbe("missing_binary", nil, detail)
		}
		return okProbe(&resolved, nil, detail)
	}
	if currentOS() == "linux" {
		if resolved := which("chromium"); resolved != "" {
			return okProbe(&resolved, nil, map[string]any{"source": "default_path"})
		}
	}
	return unavailProbe("missing_binary", nil, map[string]any{"source": nil})
}

func probeXZ() ProbeResult {
	path := which("xz")
	if path == "" {
		return unavailProbe("missing_binary", nil, nil)
	}
	res, errReason := execCommand("xz", []string{path, "--version"}, 5000*time.Millisecond)
	if errReason != "" {
		return unavailProbe(errReason, &path, nil)
	}
	if res.returncode != 0 {
		return unavailProbe("nonzero_exit", &path, nil)
	}
	return okProbe(&path, versionFrom(res.stdout), map[string]any{})
}

func probePaddleWorker() ProbeResult {
	if currentOS() == "win32" {
		return unavailProbe("not_supported_platform", nil, nil)
	}
	detail := map[string]any{
		"paddle_python": nil,
		"paddle_worker": nil,
	}
	cfgPath := filepath.Join(platform.RepoRoot(), "ocr", "config.json")
	data, err := os.ReadFile(cfgPath)
	if err != nil {
		if errors.Is(err, os.ErrNotExist) {
			return unavailProbe("missing_binary", nil, detail)
		}
		return unavailProbe("probe_failed", nil, nil)
	}
	var raw any
	if err := json.Unmarshal(data, &raw); err != nil {
		return unavailProbe("probe_failed", nil, nil)
	}
	cfg, ok := raw.(map[string]any)
	if !ok {
		return unavailProbe("parse_error", nil, nil)
	}
	pyStr, pyOK := cfg["paddle_python"].(string)
	workerStr, workerOK := cfg["paddle_worker"].(string)
	if pyOK && pyStr != "" {
		detail["paddle_python"] = pyStr
	}
	if workerOK && workerStr != "" {
		detail["paddle_worker"] = workerStr
	}
	if !pyOK || pyStr == "" || !workerOK || workerStr == "" || !isFile(pyStr) || !isFile(workerStr) {
		return unavailProbe("missing_binary", nil, detail)
	}
	return okProbe(&pyStr, nil, detail)
}

func probeServiceManager() ProbeResult {
	binary, manager := platform.ServiceManager()
	if manager == "" {
		return unavailProbe("not_supported_platform", nil, map[string]any{})
	}
	detail := map[string]any{
		"manager": manager,
	}
	if binary == "" {
		return unavailProbe("missing_binary", nil, detail)
	}
	res, errReason := execCommand("service_manager", []string{binary, "--version"}, 3000*time.Millisecond)
	if errReason != "" {
		return unavailProbe(errReason, &binary, detail)
	}
	if res.returncode != 0 {
		return unavailProbe("nonzero_exit", &binary, detail)
	}
	return okProbe(&binary, versionFrom(res.stdout), detail)
}

func isFile(path string) bool {
	info, err := os.Stat(path)
	if err != nil {
		return false
	}
	return !info.IsDir()
}
