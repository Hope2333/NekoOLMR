//go:build linux

package process

import (
	"os/exec"
	"syscall"
)

// setParentDeathSignal asks the kernel to SIGTERM the child when the parent
// thread dies (prctl(PR_SET_PDEATHSIG, SIGTERM), same as gateway.py _die_with_parent).
func setParentDeathSignal(cmd *exec.Cmd) {
	if cmd.SysProcAttr == nil {
		cmd.SysProcAttr = &syscall.SysProcAttr{}
	}
	cmd.SysProcAttr.Pdeathsig = syscall.SIGTERM
}
