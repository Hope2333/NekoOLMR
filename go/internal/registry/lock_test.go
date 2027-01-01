package registry

import (
	"errors"
	"os"
	"path/filepath"
	"testing"
)

func TestAcquireLockExclusive(t *testing.T) {
	dir := t.TempDir()
	lockPath := filepath.Join(dir, "registry.json.lock")
	first, err := AcquireLock(lockPath)
	if err != nil {
		t.Fatalf("first AcquireLock: %v", err)
	}
	defer first.Release()
	second, err := AcquireLock(lockPath)
	if err == nil {
		second.Release()
		t.Fatal("second AcquireLock must fail while first holds the lock")
	}
	if !errors.Is(err, ErrLocked) {
		t.Fatalf("second lock error = %v, want ErrLocked", err)
	}
	if err := first.Release(); err != nil {
		t.Fatalf("Release: %v", err)
	}
	third, err := AcquireLock(lockPath)
	if err != nil {
		t.Fatalf("AcquireLock after release: %v", err)
	}
	if err := third.Release(); err != nil {
		t.Fatalf("third Release: %v", err)
	}
}

func TestRegistryLockMarksSecondInstanceReadOnly(t *testing.T) {
	dir := t.TempDir()
	path := filepath.Join(dir, "registry.json")
	if err := os.WriteFile(path, []byte(`{"default": "m", "models": {"m": {}}}`), 0o644); err != nil {
		t.Fatal(err)
	}
	reg1, err := Load(path)
	if err != nil {
		t.Fatal(err)
	}
	reg2, err := Load(path)
	if err != nil {
		t.Fatal(err)
	}
	lock1, err := reg1.Lock()
	if err != nil {
		t.Fatalf("reg1.Lock: %v", err)
	}
	if reg1.ReadOnly() {
		t.Fatal("reg1 should remain writable after taking the lock")
	}
	if _, err := reg2.Lock(); err == nil {
		t.Fatal("reg2.Lock must fail while reg1 holds the lock")
	}
	if !reg2.ReadOnly() {
		t.Fatal("failed Lock must mark registry readOnly")
	}
	if err := lock1.Release(); err != nil {
		t.Fatal(err)
	}
}
