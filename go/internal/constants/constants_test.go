package constants

import (
	"path/filepath"
	"testing"
)

func TestDefaults(t *testing.T) {
	if MixedPort != 7890 {
		t.Fatalf("MixedPort = %d, want 7890", MixedPort)
	}
	if ECURL != "http://127.0.0.1:9090" {
		t.Fatalf("ECURL = %q", ECURL)
	}
	if ListenerBasePort != 7891 {
		t.Fatalf("ListenerBasePort = %d, want 7891", ListenerBasePort)
	}
}

func TestStateDirFollowsHome(t *testing.T) {
	home := t.TempDir()
	t.Setenv("HOME", home)
	want := filepath.Join(home, ".local", "share", "neko-olmr", "net")
	if got := StateDir(); got != want {
		t.Fatalf("StateDir = %q, want %q", got, want)
	}
}

func TestMihomoBinEnvOverride(t *testing.T) {
	t.Setenv(MihomoBinEnv, "")
	if got := MihomoBin(); got != MihomoBinDefault {
		t.Fatalf("default MihomoBin = %q, want %q", got, MihomoBinDefault)
	}
	t.Setenv(MihomoBinEnv, "/opt/mihomo")
	if got := MihomoBin(); got != "/opt/mihomo" {
		t.Fatalf("override MihomoBin = %q", got)
	}
}
