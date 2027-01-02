#!/usr/bin/env bash
# Sync repo webui/ into go/internal/webui/assets/ for the embedded binary
# (P2.3 T5). Idempotent: re-running with unchanged sources is a no-op.
#
# Usage: bash go/scripts/sync-webui.sh
# .keep is the committed placeholder so `//go:embed all:assets` always compiles.
set -euo pipefail

GO_DIR="$(cd "$(dirname "$0")/.." && pwd)"
REPO_DIR="$(cd "$GO_DIR/.." && pwd)"
SRC="$REPO_DIR/webui/"
DST="$GO_DIR/internal/webui/assets/"

mkdir -p "$DST"
touch "$DST/.keep"

if command -v rsync >/dev/null 2>&1; then
  # --exclude .keep keeps the placeholder from being deleted by --delete.
  rsync -a --delete --exclude .keep "$SRC" "$DST"
else
  # Portable fallback (e.g. Git Bash on Windows CI without rsync).
  find "$DST" -mindepth 1 -maxdepth 1 ! -name .keep -exec rm -rf {} +
  cp -R "$SRC." "$DST"
fi

echo "synced webui -> go/internal/webui/assets"
