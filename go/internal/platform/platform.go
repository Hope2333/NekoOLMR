// Package platform holds the minimal cross-platform detection helpers of the
// Go control plane (P2.2 T4). Behavior mirrors gateway/capabilities.py:69-71
// and :518-549 (_SERVICE_MANAGERS / _probe_service_manager / _probe_obj).
package platform

import (
	"context"
	"errors"
	"os/exec"
	"runtime"
	"strings"
	"time"
)

// ProbeTimeout is the `--version` probe budget (capabilities.py uses 3.0s).
const ProbeTimeout = 3 * time.Second

type serviceManagerSpec struct {
	binary  string
	manager string
}

// _SERVICE_MANAGERS equivalent, keyed by OSName().
var serviceManagers = map[string]serviceManagerSpec{
	"linux":   {binary: "systemctl", manager: "systemd"},
	"darwin":  {binary: "launchctl", manager: "launchd"},
	"windows": {binary: "schtasks", manager: "schtasks"},
}

// OSName normalizes runtime.GOOS to linux|darwin|windows. Unknown platforms
// are returned unchanged so callers never see an empty OS string.
func OSName() string {
	switch runtime.GOOS {
	case "linux", "darwin", "windows":
		return runtime.GOOS
	default:
		return runtime.GOOS
	}
}

// Which mirrors shutil.which: returns the executable path or "" when missing.
func Which(binary string) string {
	if binary == "" {
		return ""
	}
	found, err := exec.LookPath(binary)
	if err != nil {
		return ""
	}
	return found
}

// ServiceManager returns the service manager binary path and manager name for
// the current OS. On unsupported platforms it returns "", "". A missing binary
// yields "" for the path but the manager name is still returned.
func ServiceManager() (binary, manager string) {
	spec, ok := serviceManagers[OSName()]
	if !ok {
		return "", ""
	}
	return Which(spec.binary), spec.manager
}

// ProbeServiceManager runs `<binary> --version` (3s) and returns a probe object
// shaped like gateway/capabilities.py _probe_obj: available/reason/tool_path/
// version/detail. The T4 brief also names the boolean `ok`, so it is included
// as an alias of available (capabilities schemas allow extra keys).
func ProbeServiceManager() map[string]any {
	return probeServiceManager()
}

func probeServiceManager() map[string]any {
	spec, ok := serviceManagers[OSName()]
	if !ok {
		return probeObject(false, "not_supported_platform", nil, nil, map[string]any{})
	}
	detail := map[string]any{"manager": spec.manager}
	path := Which(spec.binary)
	if path == "" {
		return probeObject(false, "missing_binary", nil, nil, detail)
	}
	version, reason := probeVersion(path)
	if reason != "" {
		return probeObject(false, reason, path, nil, detail)
	}
	return probeObject(true, "", path, version, detail)
}

// probeVersion executes `<path> --version` and returns (first stdout line,
// failure reason). An empty reason means success.
func probeVersion(path string) (string, string) {
	ctx, cancel := context.WithTimeout(context.Background(), ProbeTimeout)
	defer cancel()
	cmd := exec.CommandContext(ctx, path, "--version")
	out, err := cmd.Output()
	if err != nil {
		if errors.Is(ctx.Err(), context.DeadlineExceeded) {
			return "", "timeout"
		}
		var exitErr *exec.ExitError
		if errors.As(err, &exitErr) {
			return "", "nonzero_exit"
		}
		if errors.Is(err, exec.ErrNotFound) {
			return "", "missing_binary"
		}
		return "", "probe_failed"
	}
	return firstLine(string(out)), ""
}

func firstLine(text string) string {
	for _, line := range strings.Split(text, "\n") {
		trimmed := strings.TrimSpace(line)
		if trimmed != "" {
			return trimmed
		}
	}
	return ""
}

// probeObject builds the shared probe shape. reason is nil when available;
// tool_path/version are nil when absent.
func probeObject(available bool, reason string, toolPath any, version any, detail map[string]any) map[string]any {
	var reasonValue any
	if !available {
		reasonValue = reason
		if reasonValue == "" {
			reasonValue = "probe_failed"
		}
	}
	if detail == nil {
		detail = map[string]any{}
	}
	return map[string]any{
		"available": available,
		"ok":        available,
		"reason":    reasonValue,
		"tool_path": toolPath,
		"version":   version,
		"detail":    detail,
	}
}
