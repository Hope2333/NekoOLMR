// Package webui serves the NekoOLMR WebUI static assets for /ui in either
// embedded (binary) or disk mode (P2.3 T5).
//
// Routes (mirrors rust/crates/olmr-gateway/src/static_ui.rs):
//   - GET /ui, GET /ui/        index.html with `/ui/assets/<asset>` rewritten to `?v=<version>`
//   - GET /ui/assets/{asset}   containment-checked asset, `.js` relative imports versioned,
//     media type mapped, `Cache-Control: no-cache, must-revalidate`
//   - GET /ui/{frag...}        307 redirect to `/ui#{frag}`
package webui

import (
	"encoding/json"
	"io"
	"io/fs"
	"net/http"
	"os"
	"path"
	"path/filepath"
	"strconv"
	"strings"
)

// Mode selects the asset source.
const (
	// ModeEmbed serves assets embedded in the binary (sync-webui.sh copies webui/ into assets/).
	ModeEmbed = "embed"
	// ModeDisk serves assets from a directory on disk (e.g. the repo's webui/).
	ModeDisk = "disk"
)

// source abstracts where webui assets are read from.
type source interface {
	read(name string) ([]byte, bool)
	version(name string) (string, bool)
	expected() string
}

// Handler returns the /ui HTTP handler.
//
// root is the webui directory (used by ModeDisk; ignored by ModeEmbed).
// mode is ModeEmbed or ModeDisk (empty defaults to ModeEmbed).
func Handler(root string, mode string) http.Handler {
	if mode == ModeDisk {
		return newHandler(newDiskSource(root))
	}
	sub, err := fs.Sub(FS(), "assets")
	if err != nil {
		// assets/ is always embedded (placeholder .keep); keep a safe fallback.
		return newHandler(newEmbedSource(FS(), "embedded:index.html"))
	}
	return newHandler(newEmbedSource(sub, "embedded:index.html"))
}

type handler struct {
	src source
}

func newHandler(src source) *handler {
	return &handler{src: src}
}

func (h *handler) ServeHTTP(w http.ResponseWriter, r *http.Request) {
	if r.Method != http.MethodGet && r.Method != http.MethodHead {
		writeErrJSON(w, http.StatusNotFound, "error", "not found")
		return
	}
	p := r.URL.Path
	switch {
	case p == "/ui" || p == "/ui/":
		h.serveIndex(w, r)
	case strings.HasPrefix(p, "/ui/assets/"):
		h.serveAsset(w, r, strings.TrimPrefix(p, "/ui/assets/"))
	case strings.HasPrefix(p, "/ui/"):
		frag := strings.TrimPrefix(r.URL.EscapedPath(), "/ui/")
		w.Header().Set("Location", "/ui#"+frag)
		w.WriteHeader(http.StatusTemporaryRedirect)
	default:
		writeErrJSON(w, http.StatusNotFound, "error", "not found")
	}
}

// serveIndex serves GET /ui and GET /ui/.
func (h *handler) serveIndex(w http.ResponseWriter, r *http.Request) {
	data, ok := h.src.read("index.html")
	if !ok {
		writeErrJSON(w, http.StatusServiceUnavailable, "error", "webui not built", "expected", h.src.expected())
		return
	}
	body := rewriteIndexHTML(string(data), h.src)
	w.Header().Set("Content-Type", "text/html; charset=utf-8")
	w.WriteHeader(http.StatusOK)
	_, _ = io.WriteString(w, body)
}

// serveAsset serves GET /ui/assets/{asset...}.
func (h *handler) serveAsset(w http.ResponseWriter, r *http.Request, name string) {
	data, ok := h.src.read(name)
	if !ok {
		writeErrJSON(w, http.StatusNotFound, "error", "not found")
		return
	}
	ext := strings.ToLower(path.Ext(name))
	if ext == ".js" {
		body := versionedJS(string(data), name, h.src)
		w.Header().Set("Content-Type", "application/javascript")
		w.Header().Set("Cache-Control", "no-cache, must-revalidate")
		w.WriteHeader(http.StatusOK)
		_, _ = io.WriteString(w, body)
		return
	}
	mt := "application/octet-stream"
	switch ext {
	case ".css":
		mt = "text/css"
	case ".html":
		mt = "text/html"
	}
	w.Header().Set("Content-Type", mt)
	w.Header().Set("Cache-Control", "no-cache, must-revalidate")
	w.WriteHeader(http.StatusOK)
	_, _ = w.Write(data)
}

// writeErrJSON writes a compact JSON error object preserving field order.
func writeErrJSON(w http.ResponseWriter, status int, fields ...string) {
	var b strings.Builder
	b.WriteByte('{')
	for i := 0; i+1 < len(fields); i += 2 {
		if i > 0 {
			b.WriteByte(',')
		}
		kb, _ := json.Marshal(fields[i])
		vb, _ := json.Marshal(fields[i+1])
		b.Write(kb)
		b.WriteByte(':')
		b.Write(vb)
	}
	b.WriteByte('}')
	w.Header().Set("Content-Type", "application/json")
	w.WriteHeader(status)
	_, _ = io.WriteString(w, b.String())
}

// safeRel validates an asset relative path (no absolute, no backslash, no `..`).
func safeRel(name string) (string, bool) {
	if name == "" || strings.HasPrefix(name, "/") || strings.Contains(name, "\\") || strings.ContainsRune(name, 0) {
		return "", false
	}
	for _, seg := range strings.Split(name, "/") {
		if seg == ".." {
			return "", false
		}
	}
	clean := path.Clean(name)
	if clean == "." || clean == ".." || strings.HasPrefix(clean, "../") {
		return "", false
	}
	return clean, true
}

// diskSource reads assets from a directory with realpath containment checks.
type diskSource struct {
	root      string
	rootCanon string
}

func newDiskSource(root string) *diskSource {
	canon, err := filepath.EvalSymlinks(root)
	if err != nil {
		canon = root
	}
	if abs, err := filepath.Abs(canon); err == nil {
		canon = abs
	}
	return &diskSource{root: root, rootCanon: canon}
}

// resolve canonicalizes root/name and requires the result to be a regular
// file strictly inside the webui root.
func (s *diskSource) resolve(name string) (string, bool) {
	clean, ok := safeRel(name)
	if !ok {
		return "", false
	}
	// Join against the canonical absolute root so EvalSymlinks always yields an
	// absolute path comparable with rootCanon (also when root is relative).
	joined := filepath.Join(s.rootCanon, filepath.FromSlash(clean))
	target, err := filepath.EvalSymlinks(joined)
	if err != nil {
		return "", false
	}
	if target == s.rootCanon || !strings.HasPrefix(target, s.rootCanon+string(filepath.Separator)) {
		return "", false
	}
	info, err := os.Stat(target)
	if err != nil || !info.Mode().IsRegular() {
		return "", false
	}
	return target, true
}

func (s *diskSource) read(name string) ([]byte, bool) {
	target, ok := s.resolve(name)
	if !ok {
		return nil, false
	}
	data, err := os.ReadFile(target)
	if err != nil {
		return nil, false
	}
	return data, true
}

func (s *diskSource) version(name string) (string, bool) {
	target, ok := s.resolve(name)
	if !ok {
		return "", false
	}
	info, err := os.Stat(target)
	if err != nil || !info.Mode().IsRegular() {
		return "", false
	}
	return strconv.FormatInt(info.ModTime().Unix(), 10), true
}

func (s *diskSource) expected() string {
	return filepath.Join(s.root, "index.html")
}

// embedSource reads assets from an fs.FS; versions are sha1(content)[:8] because
// the embedded FS carries no mtime.
type embedSource struct {
	fsys  fs.FS
	label string
}

func newEmbedSource(fsys fs.FS, label string) *embedSource {
	return &embedSource{fsys: fsys, label: label}
}

func (s *embedSource) read(name string) ([]byte, bool) {
	if s.fsys == nil {
		return nil, false
	}
	if !fs.ValidPath(name) || name == "." {
		return nil, false
	}
	data, err := fs.ReadFile(s.fsys, name)
	if err != nil {
		return nil, false
	}
	return data, true
}

func (s *embedSource) version(name string) (string, bool) {
	data, ok := s.read(name)
	if !ok {
		return "", false
	}
	return sha1Version(data), true
}

func (s *embedSource) expected() string {
	if s.label != "" {
		return s.label
	}
	return "embedded:index.html"
}
