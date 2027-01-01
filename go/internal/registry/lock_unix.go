//go:build !windows

package registry

import (
	"errors"
	"os"
	"syscall"
)

// ErrLocked is returned when another process holds the single-writer lock.
var ErrLocked = errors.New("registry 写者不是本进程（D9 单写者）")

// FileLock is an advisory exclusive lock on <registry>.lock.
type FileLock struct {
	f    *os.File
	path string
}

// AcquireLock takes a non-blocking exclusive flock on path.
func AcquireLock(path string) (*FileLock, error) {
	f, err := os.OpenFile(path, os.O_CREATE|os.O_RDWR, 0o644)
	if err != nil {
		return nil, err
	}
	if err := syscall.Flock(int(f.Fd()), syscall.LOCK_EX|syscall.LOCK_NB); err != nil {
		_ = f.Close()
		return nil, ErrLocked
	}
	return &FileLock{f: f, path: path}, nil
}

// Release unlocks and closes the lock file (idempotent).
func (l *FileLock) Release() error {
	if l == nil || l.f == nil {
		return nil
	}
	_ = syscall.Flock(int(l.f.Fd()), syscall.LOCK_UN)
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
