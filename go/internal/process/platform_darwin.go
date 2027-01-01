//go:build darwin

package process

import "os/exec"

// setParentDeathSignal is a no-op on macOS: there is no PDEATHSIG, so the child
// does NOT exit when the parent dies. Degradation is covered by the pid file
// (run/<name>.pid) plus the supervisor selfheal/reap loop.
func setParentDeathSignal(cmd *exec.Cmd) {}
