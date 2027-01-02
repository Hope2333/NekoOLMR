//go:build linux

package capabilities

import (
	"os"
	"path/filepath"
	"strings"
	"syscall"

	"neko-olmr/go/internal/platform"
)

// probeFSMounts reports the filesystem type of the mount containing the repo
// root, plus total/free/used bytes from statfs. Linux only.
func probeFSMounts() ProbeResult {
	if currentOS() != "linux" {
		return unavailProbe("not_supported_platform", nil, nil)
	}
	const procMounts = "/proc/mounts"
	data, err := os.ReadFile(procMounts)
	if err != nil {
		return unavailProbe("probe_failed", strPtr(procMounts), nil)
	}
	repoRoot := platform.RepoRoot()
	real := repoRoot
	if resolved, rerr := filepath.EvalSymlinks(repoRoot); rerr == nil {
		real = resolved
	}

	bestMount := ""
	bestFstype := ""
	for _, line := range strings.Split(string(data), "\n") {
		cols := strings.Fields(line)
		if len(cols) < 3 {
			continue
		}
		mount, fstype := cols[1], cols[2]
		matches := mount == "/" ||
			real == mount ||
			strings.HasPrefix(real, strings.TrimRight(mount, "/")+"/")
		if !matches {
			continue
		}
		if bestMount == "" || len(mount) > len(bestMount) {
			bestMount = mount
			bestFstype = fstype
		}
	}
	if bestMount == "" {
		return unavailProbe("parse_error", strPtr(procMounts), nil)
	}

	var st syscall.Statfs_t
	if err := syscall.Statfs(repoRoot, &st); err != nil {
		return unavailProbe("probe_failed", strPtr(procMounts), nil)
	}
	bsize := uint64(st.Bsize)
	total := st.Blocks * bsize
	free := st.Bavail * bsize
	used := (st.Blocks - st.Bfree) * bsize
	detail := map[string]any{
		"path":        repoRoot,
		"fstype":      bestFstype,
		"mount":       bestMount,
		"total_bytes": total,
		"free_bytes":  free,
		"used_bytes":  used,
	}
	return okProbe(strPtr(procMounts), nil, detail)
}
