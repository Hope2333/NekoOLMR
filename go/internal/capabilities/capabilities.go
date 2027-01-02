// Package capabilities is the Go port of gateway/capabilities.py.
//
// It reports the capability snapshot defined by
// contracts/capabilities/capabilities.schema.json: 11 capability probes, a
// 5-second TTL cache, RunCmd as the shared guarded-execution primitive, and
// ProbeAll for the full snapshot.
package capabilities

import (
	"context"
	"errors"
	"io"
	"os"
	"os/exec"
	"strings"
	"sync"
	"time"
	"unicode/utf8"

	"neko-olmr/go/internal/platform"
)

// SchemaVersion is the capabilities contract version.
const SchemaVersion = "1"

// TTL is how long a cached probe result and LookPath hit stays fresh.
const TTL = 5 * time.Second

// CapabilityIDs lists the 11 capability ids in contract order.
var CapabilityIDs = []string{
	"gpu",
	"fs_mounts",
	"compsize",
	"zfs",
	"ffmpeg",
	"ffprobe",
	"git",
	"chromium",
	"xz",
	"paddle_worker",
	"service_manager",
}

// Reasons is the closed set of degradation reasons allowed by the contract.
var Reasons = []string{
	"missing_binary",
	"not_supported_platform",
	"timeout",
	"nonzero_exit",
	"parse_error",
	"probe_failed",
}

// Probe is one capability entry. Pointer fields marshal to null when absent
// and Detail is never nil.
type ProbeResult struct {
	Available bool           `json:"available"`
	Reason    *string        `json:"reason"`
	ToolPath  *string        `json:"tool_path"`
	Version   *string        `json:"version"`
	Detail    map[string]any `json:"detail"`
}

// Platform identifies the host OS (linux|darwin|win32) and arch spelling.
type Platform struct {
	OS   string `json:"os"`
	Arch string `json:"arch"`
}

// Result is the full snapshot returned by ProbeAll.
type Result struct {
	SchemaVersion string                 `json:"schema_version"`
	Platform      Platform               `json:"platform"`
	Capabilities  map[string]ProbeResult `json:"capabilities"`
}

// Test seams. Production code uses the defaults; tests may swap them.
var (
	lookPath = exec.LookPath
	now      = time.Now

	// runCommand runs argv with a timeout and returns captured stdout, the
	// process exit code, and an error only for execution failures (not found,
	// timeout, other OS error). A non-zero exit returns rc with nil error.
	runCommand = defaultRunCommand

	// currentOS is swappable so tests can exercise the darwin/win32 matrix.
	currentOS = normalizedOS
)

func normalizedOS() string {
	switch platform.OSName() {
	case "windows":
		return "win32"
	case "linux":
		return "linux"
	case "darwin":
		return "darwin"
	default:
		return platform.OSName()
	}
}

// binaries maps capability id to the binary looked up by LookPath.
var binaries = map[string]string{
	"gpu":             "nvidia-smi",
	"ffmpeg":          "ffmpeg",
	"ffprobe":         "ffprobe",
	"git":             "git",
	"xz":              "xz",
	"zfs":             "zfs",
	"compsize":        "compsize",
	"chromium":        "chromium",
	"service_manager": "systemctl",
}

type cacheEntry struct {
	ts    time.Time
	probe ProbeResult
}

type whichEntry struct {
	ts   time.Time
	path string
}

var (
	cacheMu     sync.Mutex
	probeCache  = map[string]cacheEntry{}
	whichCache  = map[string]whichEntry{}
	lastReasons = map[string]string{}
)

// defaultRunCommand is the real implementation behind runCommand.
func defaultRunCommand(argv []string, timeout time.Duration) (string, int, error) {
	if len(argv) == 0 {
		return "", -1, errors.New("empty argv")
	}
	ctx, cancel := context.WithTimeout(context.Background(), timeout)
	defer cancel()
	cmd := exec.CommandContext(ctx, argv[0], argv[1:]...)
	var out strings.Builder
	cmd.Stdout = &out
	cmd.Stderr = io.Discard
	err := cmd.Run()
	if err != nil {
		if errors.Is(ctx.Err(), context.DeadlineExceeded) {
			return out.String(), -1, context.DeadlineExceeded
		}
		var exitErr *exec.ExitError
		if errors.As(err, &exitErr) {
			return out.String(), exitErr.ExitCode(), nil
		}
		return out.String(), -1, err
	}
	return out.String(), 0, nil
}

// which resolves binary through lookPath, caching both hits and misses for TTL.
func which(binary string) string {
	if binary == "" {
		return ""
	}
	cacheMu.Lock()
	if ent, ok := whichCache[binary]; ok && now().Sub(ent.ts) < TTL {
		cacheMu.Unlock()
		return ent.path
	}
	cacheMu.Unlock()

	path, err := lookPath(binary)
	if err != nil {
		path = ""
	}
	ts := now()
	cacheMu.Lock()
	whichCache[binary] = whichEntry{ts: ts, path: path}
	cacheMu.Unlock()
	return path
}

type cmdResult struct {
	stdout     string
	returncode int
}

// mapExecErr maps an execution error onto a contract reason.
func mapExecErr(err error) string {
	if err == nil {
		return ""
	}
	if errors.Is(err, context.DeadlineExceeded) {
		return "timeout"
	}
	if errors.Is(err, exec.ErrNotFound) || errors.Is(err, os.ErrNotExist) {
		return "missing_binary"
	}
	var execErr *exec.Error
	if errors.As(err, &execErr) {
		return "missing_binary"
	}
	return "probe_failed"
}

// execCommand runs argv through the runCommand seam and maps errors to reasons.
func execCommand(name string, argv []string, timeout time.Duration) (cmdResult, string) {
	_ = name // kept for parity with Python's _exec(name, ...)
	stdout, rc, err := runCommand(argv, timeout)
	res := cmdResult{stdout: stdout, returncode: rc}
	if err != nil {
		return res, mapExecErr(err)
	}
	return res, ""
}

func recordReason(name, reason string) {
	if !isReason(reason) {
		reason = "probe_failed"
	}
	cacheMu.Lock()
	lastReasons[name] = reason
	cacheMu.Unlock()
}

// LastReason returns the most recently recorded degradation reason for name,
// or nil if none was recorded since the last ClearCache.
func LastReason(name string) *string {
	cacheMu.Lock()
	defer cacheMu.Unlock()
	reason, ok := lastReasons[name]
	if !ok {
		return nil
	}
	out := reason
	return &out
}

func isReason(reason string) bool {
	for _, r := range Reasons {
		if r == reason {
			return true
		}
	}
	return false
}

// precheck validates the platform/binary prerequisites for name without
// executing anything. Empty string means the capability may proceed.
func precheck(name string) string {
	osName := currentOS()
	switch name {
	case "fs_mounts", "compsize":
		if osName != "linux" {
			return "not_supported_platform"
		}
		return ""
	case "zfs":
		if osName == "win32" {
			return "not_supported_platform"
		}
	case "chromium":
		if os.Getenv("CHROME_BIN") != "" {
			return ""
		}
		if osName == "linux" && which("chromium") != "" {
			return ""
		}
		return "missing_binary"
	case "service_manager":
		binary, manager := platform.ServiceManager()
		if manager == "" {
			return "not_supported_platform"
		}
		if binary == "" {
			return "missing_binary"
		}
		return ""
	case "paddle_worker":
		if osName == "win32" {
			return "not_supported_platform"
		}
		return ""
	}
	binary, ok := binaries[name]
	if !ok {
		return "probe_failed"
	}
	if which(binary) == "" {
		return "missing_binary"
	}
	return ""
}

// RunCmd is the guarded execution primitive. It validates the capability name,
// applies precheck, records the latest degradation reason, truncates stdout to
// 2000 characters and never panics.
//
// ok mirrors Python's non-nil CompletedProcess: true when a process actually
// ran, even if rc != 0 (in which case reason is "nonzero_exit"). Callers that
// want success should check reason == nil.
func RunCmd(name string, args []string, timeout time.Duration) (stdout string, rc int, reason *string, ok bool) {
	defer func() {
		if r := recover(); r != nil {
			recordReason(name, "probe_failed")
			rs := "probe_failed"
			stdout, rc, reason, ok = "", -1, &rs, false
		}
	}()
	if !isKnown(name) {
		recordReason(name, "probe_failed")
		rs := "probe_failed"
		return "", -1, &rs, false
	}
	if pre := precheck(name); pre != "" {
		recordReason(name, pre)
		rs := pre
		return "", -1, &rs, false
	}
	if len(args) == 0 {
		recordReason(name, "probe_failed")
		rs := "probe_failed"
		return "", -1, &rs, false
	}
	if timeout <= 0 {
		recordReason(name, "timeout")
		rs := "timeout"
		return "", -1, &rs, false
	}
	res, errReason := execCommand(name, args, timeout)
	if errReason != "" {
		recordReason(name, errReason)
		rs := errReason
		return "", -1, &rs, false
	}
	if res.returncode != 0 {
		recordReason(name, "nonzero_exit")
		rs := "nonzero_exit"
		return truncate(res.stdout, 2000), res.returncode, &rs, true
	}
	return truncate(res.stdout, 2000), res.returncode, nil, true
}

// Probe returns the (cached) probe result for name. Unknown names and
// panicking probes degrade to probe_failed instead of propagating.
func Probe(name string) (out ProbeResult) {
	defer func() {
		if r := recover(); r != nil {
			out = probeObj(false, "probe_failed", nil, nil, nil)
		}
	}()
	fn, ok := probes[name]
	if !ok {
		return probeObj(false, "probe_failed", nil, nil, nil)
	}
	cacheMu.Lock()
	if ent, found := probeCache[name]; found && now().Sub(ent.ts) < TTL {
		p := cloneProbe(ent.probe)
		cacheMu.Unlock()
		return p
	}
	cacheMu.Unlock()

	ts := now()
	res := normalizeProbe(fn())
	cacheMu.Lock()
	probeCache[name] = cacheEntry{ts: ts, probe: cloneProbe(res)}
	cacheMu.Unlock()
	return cloneProbe(res)
}

// ProbeAll returns the full capability snapshot.
func ProbeAll() Result {
	caps := make(map[string]ProbeResult, len(CapabilityIDs))
	for _, id := range CapabilityIDs {
		caps[id] = Probe(id)
	}
	return Result{
		SchemaVersion: SchemaVersion,
		Platform: Platform{
			OS:   currentOS(),
			Arch: platform.ArchName(),
		},
		Capabilities: caps,
	}
}

// ClearCache resets the probe cache, LookPath cache, and last-reason records.
func ClearCache() {
	cacheMu.Lock()
	probeCache = map[string]cacheEntry{}
	whichCache = map[string]whichEntry{}
	lastReasons = map[string]string{}
	cacheMu.Unlock()
}

func isKnown(name string) bool {
	for _, id := range CapabilityIDs {
		if id == name {
			return true
		}
	}
	return false
}

// ---- Probe constructors / normalisation ----

func probeObj(available bool, reason string, toolPath, version *string, detail map[string]any) ProbeResult {
	p := ProbeResult{
		Available: available,
		ToolPath:  toolPath,
		Version:   version,
		Detail:    detail,
	}
	if p.Detail == nil {
		p.Detail = map[string]any{}
	}
	if available {
		p.Reason = nil
	} else {
		if !isReason(reason) {
			reason = "probe_failed"
		}
		rs := reason
		p.Reason = &rs
	}
	return p
}

func okProbe(toolPath, version *string, detail map[string]any) ProbeResult {
	return probeObj(true, "", toolPath, version, detail)
}

func unavailProbe(reason string, toolPath *string, detail map[string]any) ProbeResult {
	return probeObj(false, reason, toolPath, nil, detail)
}

func normalizeProbe(p ProbeResult) ProbeResult {
	return probeObj(p.Available, derefStr(p.Reason), p.ToolPath, p.Version, p.Detail)
}

func derefStr(p *string) string {
	if p == nil {
		return ""
	}
	return *p
}

func strPtr(s string) *string {
	return &s
}

func cloneProbe(p ProbeResult) ProbeResult {
	return ProbeResult{
		Available: p.Available,
		Reason:    cloneStrPtr(p.Reason),
		ToolPath:  cloneStrPtr(p.ToolPath),
		Version:   cloneStrPtr(p.Version),
		Detail:    cloneDetail(p.Detail),
	}
}

func cloneStrPtr(p *string) *string {
	if p == nil {
		return nil
	}
	s := *p
	return &s
}

func cloneDetail(m map[string]any) map[string]any {
	if m == nil {
		return map[string]any{}
	}
	out := make(map[string]any, len(m))
	for k, v := range m {
		out[k] = cloneValue(v)
	}
	return out
}

func cloneValue(v any) any {
	switch t := v.(type) {
	case map[string]any:
		return cloneDetail(t)
	case []any:
		out := make([]any, len(t))
		for i, item := range t {
			out[i] = cloneValue(item)
		}
		return out
	case []string:
		return append([]string(nil), t...)
	default:
		return v
	}
}

func truncate(s string, max int) string {
	if max <= 0 || utf8.RuneCountInString(s) <= max {
		return s
	}
	i := 0
	for pos := range s {
		if i == max {
			return s[:pos]
		}
		i++
	}
	return s
}

func firstLine(text string) string {
	for _, line := range strings.Split(text, "\n") {
		line = strings.TrimSpace(line)
		if line != "" {
			return line
		}
	}
	return ""
}

func versionFrom(stdout string) *string {
	line := firstLine(stdout)
	if line == "" {
		return nil
	}
	return &line
}

func num(v float64) any {
	if v == float64(int64(v)) {
		return int(v)
	}
	return v
}
