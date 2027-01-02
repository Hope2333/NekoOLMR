//go:build !linux

package capabilities

// probeFSMounts is only supported on Linux.
func probeFSMounts() ProbeResult {
	return unavailProbe("not_supported_platform", nil, nil)
}
