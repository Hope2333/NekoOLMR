package process

import (
	"encoding/json"
	"fmt"
	"os"
	"path/filepath"

	"neko-olmr/go/internal/constants"
)

// PidInfo is the JSON payload of run/<name>.pid.
type PidInfo struct {
	Name      string `json:"name"`
	PID       int    `json:"pid"`
	StartedAt string `json:"started_at"`
	Exe       string `json:"exe"`
}

func pidFilePath(name string) string {
	return filepath.Join(constants.StateDir(), "run", name+".pid")
}

// WritePidFile atomically writes run/<name>.pid (mode 0600).
func WritePidFile(name string, info PidInfo) error {
	if name == "" {
		return fmt.Errorf("pid 文件缺少 name")
	}
	path := pidFilePath(name)
	if err := os.MkdirAll(filepath.Dir(path), 0o700); err != nil {
		return err
	}
	payload, err := json.Marshal(info)
	if err != nil {
		return err
	}
	tmp, err := os.CreateTemp(filepath.Dir(path), name+".pid.*")
	if err != nil {
		return err
	}
	tmpName := tmp.Name()
	if _, err := tmp.Write(payload); err != nil {
		_ = tmp.Close()
		_ = os.Remove(tmpName)
		return err
	}
	if err := tmp.Chmod(0o600); err != nil {
		_ = tmp.Close()
		_ = os.Remove(tmpName)
		return err
	}
	if err := tmp.Close(); err != nil {
		_ = os.Remove(tmpName)
		return err
	}
	if err := os.Rename(tmpName, path); err != nil {
		_ = os.Remove(tmpName)
		return err
	}
	return nil
}

// ReadPidFile reads and parses run/<name>.pid.
func ReadPidFile(name string) (*PidInfo, error) {
	if name == "" {
		return nil, fmt.Errorf("pid 文件缺少 name")
	}
	data, err := os.ReadFile(pidFilePath(name))
	if err != nil {
		return nil, err
	}
	var info PidInfo
	if err := json.Unmarshal(data, &info); err != nil {
		return nil, err
	}
	return &info, nil
}

// RemovePidFile deletes run/<name>.pid (missing file is not an error).
func RemovePidFile(name string) error {
	if name == "" {
		return nil
	}
	err := os.Remove(pidFilePath(name))
	if err != nil && os.IsNotExist(err) {
		return nil
	}
	return err
}

// removePidFileIfOwned removes run/<name>.pid only when it still points at pid.
func removePidFileIfOwned(name string, pid int) {
	info, err := ReadPidFile(name)
	if err != nil || info.PID != pid {
		return
	}
	_ = RemovePidFile(name)
}

// IsAlive reports whether pid refers to a live process.
func IsAlive(pid int) bool {
	if pid <= 0 {
		return false
	}
	return isAlive(pid)
}

// CleanupStalePid removes run/<name>.pid when its pid is no longer alive.
// It returns the stale info and true when a stale file was removed.
func CleanupStalePid(name string) (*PidInfo, bool) {
	info, err := ReadPidFile(name)
	if err != nil {
		return nil, false
	}
	if !IsAlive(info.PID) {
		_ = RemovePidFile(name)
		return info, true
	}
	return nil, false
}
