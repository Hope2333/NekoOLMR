//go:build windows

package process

import (
	"os/exec"
	"syscall"
	"unsafe"
)

var (
	syscallSIGTERM = syscall.Signal(15)
	syscallSIGKILL = syscall.Signal(9)
)

const createNewProcessGroup = 0x00000200

const (
	processQueryLimitedInformation = 0x1000
	stillActiveExitCode            = 259
)

var (
	kernel32               = syscall.NewLazyDLL("kernel32.dll")
	procOpenProcess        = kernel32.NewProc("OpenProcess")
	procGetExitCodeProcess = kernel32.NewProc("GetExitCodeProcess")
	procCloseHandle        = kernel32.NewProc("CloseHandle")
)

// applyPopenSessionAttrs maps start_new_session to CREATE_NEW_PROCESS_GROUP.
func applyPopenSessionAttrs(cmd *exec.Cmd) {
	cmd.SysProcAttr = &syscall.SysProcAttr{CreationFlags: createNewProcessGroup}
}

// setParentDeathSignal is a no-op on Windows (no PDEATHSIG equivalent; pid file
// + supervisor loop covers orphan cleanup).
func setParentDeathSignal(cmd *exec.Cmd) {}

// signalGroup degrades to TerminateProcess: Windows has no graceful process-group
// signal, so both SIGTERM and SIGKILL terminate the child immediately.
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

// isAlive uses OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION) +
// GetExitCodeProcess(STILL_ACTIVE) via stdlib syscall (no x/sys dependency).
func isAlive(pid int) bool {
	if pid <= 0 {
		return false
	}
	handle, _, _ := procOpenProcess.Call(processQueryLimitedInformation, 0, uintptr(uint32(pid)))
	if handle == 0 {
		return false
	}
	defer procCloseHandle.Call(handle)
	var code uint32
	ok, _, _ := procGetExitCodeProcess.Call(handle, uintptr(unsafe.Pointer(&code)))
	if ok == 0 {
		return false
	}
	return code == stillActiveExitCode
}
