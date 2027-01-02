package webui

import "embed"

// embeddedAssets holds the webui assets synced into assets/ by
// go/scripts/sync-webui.sh (only the placeholder .keep is committed).
//
//go:embed all:assets
var embeddedAssets embed.FS

// FS returns the embedded webui filesystem (root contains assets/...).
func FS() embed.FS {
	return embeddedAssets
}
