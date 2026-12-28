// Package constants holds the shared defaults of the net layer (port of
// net/constants.py). Values are kept in one place so the gateway and the
// network layer do not scatter magic numbers.
package constants

import (
	"os"
	"path/filepath"
)

const (
	// MixedPort is the default mihomo mixed proxy port.
	MixedPort = 7890
	// ECURL is the default external-controller URL.
	ECURL = "http://127.0.0.1:9090"
	// ListenerBasePort is the first port assigned to per-binding listeners.
	ListenerBasePort = 7891
	// MihomoBinDefault is used when NEKO_MIHOMO_BIN is unset.
	MihomoBinDefault = "/usr/bin/mihomo"
	// MihomoBinEnv is the environment variable overriding the mihomo binary.
	MihomoBinEnv = "NEKO_MIHOMO_BIN"
)

// StateDir returns ~/.local/share/neko-olmr/net (the net layer state root).
// It is a function (not a package variable) so HOME overrides in tests and
// callers on other platforms resolve correctly.
func StateDir() string {
	home, err := os.UserHomeDir()
	if err != nil {
		home = ""
	}
	return filepath.Join(home, ".local", "share", "neko-olmr", "net")
}

// MihomoBin returns NEKO_MIHOMO_BIN when set, otherwise /usr/bin/mihomo.
func MihomoBin() string {
	if value := os.Getenv(MihomoBinEnv); value != "" {
		return value
	}
	return MihomoBinDefault
}
