//go:build windows

package process

import (
	"os/exec"
	"syscall"
)

var (
	syscallSIGTERM = syscall.Signal(15)
	syscallSIGKILL = syscall.Signal(9)
)

const createNewProcessGroup = 0x00000200

// applyPopenSessionAttrs maps start_new_session to CREATE_NEW_PROCESS_GROUP.
func applyPopenSessionAttrs(cmd *exec.Cmd) {
	cmd.SysProcAttr = &syscall.SysProcAttr{CreationFlags: createNewProcessGroup}
}

// signalGroup degrades to Terminate/Kill (Windows has no process-group signals).
func signalGroup(handle *Handle, sig syscall.Signal) error {
	if handle == nil || handle.cmd == nil || handle.cmd.Process == nil {
		return nil
	}
	if sig == syscallSIGKILL {
		return handle.cmd.Process.Kill()
	}
	if err := handle.cmd.Process.Kill(); err != nil {
		return err
	}
	return nil
}
