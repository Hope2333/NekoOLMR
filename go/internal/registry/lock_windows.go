//go:build windows

package registry

import (
	"errors"
	"os"
	"syscall"
	"unsafe"
)

// ErrLocked is returned when another process holds the single-writer lock.
var ErrLocked = errors.New("registry 写者不是本进程（D9 单写者）")

var (
	modkernel32     = syscall.NewLazyDLL("kernel32.dll")
	procLockFileEx  = modkernel32.NewProc("LockFileEx")
	procUnlockFileE = modkernel32.NewProc("UnlockFileEx")
)

const (
	lockfileExclusiveLock   = 0x00000002
	lockfileFailImmediately = 0x00000001
)

// FileLock is an advisory exclusive lock on <registry>.lock.
type FileLock struct {
	f    *os.File
	path string
	ol   syscall.Overlapped
}

// AcquireLock takes a non-blocking exclusive LockFileEx lock on path.
func AcquireLock(path string) (*FileLock, error) {
	f, err := os.OpenFile(path, os.O_CREATE|os.O_RDWR, 0o644)
	if err != nil {
		return nil, err
	}
	l := &FileLock{f: f, path: path}
	r1, _, _ := procLockFileEx.Call(
		uintptr(syscall.Handle(f.Fd())),
		uintptr(lockfileExclusiveLock|lockfileFailImmediately),
		0, 1, 0,
		uintptr(unsafe.Pointer(&l.ol)),
	)
	if r1 == 0 {
		_ = f.Close()
		return nil, ErrLocked
	}
	return l, nil
}

// Release unlocks and closes the lock file (idempotent).
func (l *FileLock) Release() error {
	if l == nil || l.f == nil {
		return nil
	}
	procUnlockFileE.Call(
		uintptr(syscall.Handle(l.f.Fd())),
		0, 1, 0,
		uintptr(unsafe.Pointer(&l.ol)),
	)
	err := l.f.Close()
	l.f = nil
	return err
}

// Lock acquires <Path>.lock. Failure marks the registry read-only.
func (r *Registry) Lock() (*FileLock, error) {
	l, err := AcquireLock(r.Path + ".lock")
	if err != nil {
		r.SetReadOnly(true)
		return nil, err
	}
	r.SetReadOnly(false)
	return l, nil
}
