//go:build !windows

package process

import (
	"errors"
	"os/exec"
	"syscall"
)

var (
	syscallSIGTERM = syscall.SIGTERM
	syscallSIGKILL = syscall.SIGKILL
)

// applyPopenSessionAttrs starts the child in its own session/process group
// (POSIX setsid, mirroring start_new_session=True).
func applyPopenSessionAttrs(cmd *exec.Cmd) {
	cmd.SysProcAttr = &syscall.SysProcAttr{Setpgid: true}
}

// signalGroup sends sig to the child's process group.
func signalGroup(handle *Handle, sig syscall.Signal) error {
	if handle == nil || handle.cmd == nil || handle.cmd.Process == nil {
		return nil
	}
	return syscall.Kill(-handle.PID, sig)
}

// isAlive reports whether pid exists (kill(pid, 0); EPERM still means alive).
func isAlive(pid int) bool {
	if pid <= 0 {
		return false
	}
	err := syscall.Kill(pid, 0)
	if err == nil {
		return true
	}
	return errors.Is(err, syscall.EPERM)
}
