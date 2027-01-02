package webui

import (
	"encoding/json"
	"io/fs"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"strconv"
	"strings"
	"testing"
	"testing/fstest"
)

func writeFile(t *testing.T, dir, rel, content string) {
	t.Helper()
	full := filepath.Join(dir, filepath.FromSlash(rel))
	if err := os.MkdirAll(filepath.Dir(full), 0o755); err != nil {
		t.Fatalf("mkdir %s: %v", full, err)
	}
	if err := os.WriteFile(full, []byte(content), 0o644); err != nil {
		t.Fatalf("write %s: %v", full, err)
	}
}

func doGet(t *testing.T, h http.Handler, target string) *httptest.ResponseRecorder {
	t.Helper()
	req := httptest.NewRequest(http.MethodGet, target, nil)
	rec := httptest.NewRecorder()
	h.ServeHTTP(rec, req)
	return rec
}

func diskStamp(t *testing.T, path string) string {
	t.Helper()
	info, err := os.Stat(path)
	if err != nil {
		t.Fatalf("stat %s: %v", path, err)
	}
	return strconv.FormatInt(info.ModTime().Unix(), 10)
}

func TestDiskIndexAndAssets(t *testing.T) {
	root := t.TempDir()
	writeFile(t, root, "index.html",
		`<!doctype html><link rel="stylesheet" href="/ui/assets/app.css">`+
			`<script type="module" src="/ui/assets/ui/bind.js"></script>`+
			`<script src="/ui/assets/missing.js"></script>`)
	writeFile(t, root, "app.css", "body{color:#fff}")
	writeFile(t, root, "ui/bind.js",
		"import { a } from \"./core.js\";\n"+
			"export * from \"../app.js\";\n"+
			"const m = import(\"./lazy.js\");\n"+
			"const s = \"from './notreal.js'\";\n"+
			"const t = 'from \"./also-not.js\"';\n")
	writeFile(t, root, "ui/core.js", "export const a = 1;")
	writeFile(t, root, "app.js", "export default 1;")
	writeFile(t, root, "ui/lazy.js", "export default 2;")

	h := Handler(root, ModeDisk)

	// /ui and /ui/ serve the same rewritten index.
	rec := doGet(t, h, "/ui")
	if rec.Code != http.StatusOK {
		t.Fatalf("/ui status=%d body=%s", rec.Code, rec.Body.String())
	}
	if ct := rec.Header().Get("Content-Type"); ct != "text/html; charset=utf-8" {
		t.Fatalf("/ui Content-Type=%q", ct)
	}
	recSlash := doGet(t, h, "/ui/")
	if recSlash.Code != http.StatusOK {
		t.Fatalf("/ui/ status=%d", recSlash.Code)
	}
	if rec.Body.String() != recSlash.Body.String() {
		t.Fatalf("/ui and /ui/ bodies differ")
	}
	body := rec.Body.String()
	cssStamp := diskStamp(t, filepath.Join(root, "app.css"))
	jsStamp := diskStamp(t, filepath.Join(root, "ui", "bind.js"))
	if !strings.Contains(body, `/ui/assets/app.css?v=`+cssStamp+`"`) {
		t.Fatalf("index missing versioned css: %s", body)
	}
	if !strings.Contains(body, `/ui/assets/ui/bind.js?v=`+jsStamp+`"`) {
		t.Fatalf("index missing versioned js: %s", body)
	}
	if strings.Contains(body, `/ui/assets/missing.js?v=`) || !strings.Contains(body, `/ui/assets/missing.js"`) {
		t.Fatalf("missing asset should stay unversioned: %s", body)
	}

	// CSS: media type + no-cache.
	rec = doGet(t, h, "/ui/assets/app.css")
	if rec.Code != http.StatusOK {
		t.Fatalf("css status=%d", rec.Code)
	}
	if ct := rec.Header().Get("Content-Type"); ct != "text/css" {
		t.Fatalf("css Content-Type=%q", ct)
	}
	if cc := rec.Header().Get("Cache-Control"); cc != "no-cache, must-revalidate" {
		t.Fatalf("css Cache-Control=%q", cc)
	}
	if rec.Body.String() != "body{color:#fff}" {
		t.Fatalf("css body=%q", rec.Body.String())
	}

	// JS: media type + no-cache + relative import versioning.
	rec = doGet(t, h, "/ui/assets/ui/bind.js")
	if rec.Code != http.StatusOK {
		t.Fatalf("js status=%d body=%s", rec.Code, rec.Body.String())
	}
	if ct := rec.Header().Get("Content-Type"); ct != "application/javascript" {
		t.Fatalf("js Content-Type=%q", ct)
	}
	if cc := rec.Header().Get("Cache-Control"); cc != "no-cache, must-revalidate" {
		t.Fatalf("js Cache-Control=%q", cc)
	}
	js := rec.Body.String()
	coreStamp := diskStamp(t, filepath.Join(root, "ui", "core.js"))
	appStamp := diskStamp(t, filepath.Join(root, "app.js"))
	lazyStamp := diskStamp(t, filepath.Join(root, "ui", "lazy.js"))
	for _, want := range []string{
		`"./core.js?v=` + coreStamp + `"`,
		`"../app.js?v=` + appStamp + `"`,
		`"./lazy.js?v=` + lazyStamp + `"`,
	} {
		if !strings.Contains(js, want) {
			t.Fatalf("js missing %q in:\n%s", want, js)
		}
	}
	// String literals containing `from '...'` must stay untouched.
	if !strings.Contains(js, `const s = "from './notreal.js'";`) {
		t.Fatalf("string literal was rewritten: %s", js)
	}
	if strings.Contains(js, `notreal.js?v=`) {
		t.Fatalf("non-import string got versioned: %s", js)
	}
}

func TestDiskTraversalAndNotFound(t *testing.T) {
	parent := t.TempDir()
	root := filepath.Join(parent, "webui")
	writeFile(t, root, "index.html", "<html></html>")
	writeFile(t, parent, "secret.txt", "top secret")

	h := Handler(root, ModeDisk)

	for _, target := range []string{
		"/ui/assets/../secret.txt",
		"/ui/assets/%2e%2e/secret.txt",
		"/ui/assets/..%2fsecret.txt",
		"/ui/assets//etc/passwd",
		"/ui/assets/nope.js",
		"/ui/assets/",
	} {
		rec := doGet(t, h, target)
		if rec.Code != http.StatusNotFound {
			t.Fatalf("%s status=%d body=%s", target, rec.Code, rec.Body.String())
		}
		if rec.Body.String() != `{"error":"not found"}` {
			t.Fatalf("%s body=%q", target, rec.Body.String())
		}
	}

	// Symlink escaping the root is rejected too.
	if err := os.Symlink(filepath.Join(parent, "secret.txt"), filepath.Join(root, "link.txt")); err == nil {
		rec := doGet(t, h, "/ui/assets/link.txt")
		if rec.Code != http.StatusNotFound {
			t.Fatalf("symlink escape status=%d", rec.Code)
		}
	}

	// Non-GET is not served.
	req := httptest.NewRequest(http.MethodPost, "/ui", nil)
	rec := httptest.NewRecorder()
	h.ServeHTTP(rec, req)
	if rec.Code != http.StatusNotFound {
		t.Fatalf("POST /ui status=%d", rec.Code)
	}
}

func TestDiskMissingEntry503(t *testing.T) {
	root := t.TempDir()
	h := Handler(root, ModeDisk)
	rec := doGet(t, h, "/ui")
	if rec.Code != http.StatusServiceUnavailable {
		t.Fatalf("status=%d body=%s", rec.Code, rec.Body.String())
	}
	if ct := rec.Header().Get("Content-Type"); ct != "application/json" {
		t.Fatalf("Content-Type=%q", ct)
	}
	var doc map[string]string
	if err := json.Unmarshal(rec.Body.Bytes(), &doc); err != nil {
		t.Fatalf("decode body %q: %v", rec.Body.String(), err)
	}
	if doc["error"] != "webui not built" {
		t.Fatalf("error=%q", doc["error"])
	}
	want := filepath.Join(root, "index.html")
	if doc["expected"] != want {
		t.Fatalf("expected=%q want %q", doc["expected"], want)
	}
}

func TestDiskRelativeRoot(t *testing.T) {
	root := t.TempDir()
	writeFile(t, root, "index.html", "<html></html>")
	cwd, err := os.Getwd()
	if err != nil {
		t.Fatalf("getwd: %v", err)
	}
	rel, err := filepath.Rel(cwd, root)
	if err != nil {
		t.Fatalf("rel: %v", err)
	}
	h := Handler(rel, ModeDisk)
	if rec := doGet(t, h, "/ui"); rec.Code != http.StatusOK {
		t.Fatalf("relative root /ui status=%d body=%s", rec.Code, rec.Body.String())
	}
}

func TestDeepLinkRedirect(t *testing.T) {
	root := t.TempDir()
	writeFile(t, root, "index.html", "<html></html>")
	h := Handler(root, ModeDisk)

	for target, want := range map[string]string{
		"/ui/settings":   "/ui#settings",
		"/ui/teams/abc":  "/ui#teams/abc",
		"/ui/wsprobe/x/": "/ui#wsprobe/x/",
	} {
		rec := doGet(t, h, target)
		if rec.Code != http.StatusTemporaryRedirect {
			t.Fatalf("%s status=%d", target, rec.Code)
		}
		if loc := rec.Header().Get("Location"); loc != want {
			t.Fatalf("%s Location=%q want %q", target, loc, want)
		}
	}
}

func TestEmbedMissingEntry503(t *testing.T) {
	// An embed source without index.html (the state of the repo before
	// sync-webui.sh runs) answers 503 with the expected marker.
	h := newHandler(newEmbedSource(fstest.MapFS{}, "embedded:index.html"))
	rec := doGet(t, h, "/ui")
	if rec.Code != http.StatusServiceUnavailable {
		t.Fatalf("status=%d body=%s", rec.Code, rec.Body.String())
	}
	var doc map[string]string
	if err := json.Unmarshal(rec.Body.Bytes(), &doc); err != nil {
		t.Fatalf("decode: %v", err)
	}
	if doc["error"] != "webui not built" {
		t.Fatalf("error=%q", doc["error"])
	}
	if doc["expected"] != "embedded:index.html" {
		t.Fatalf("expected=%q", doc["expected"])
	}
}

func TestEmbedFSContainsPlaceholder(t *testing.T) {
	if _, err := fs.Stat(FS(), "assets/.keep"); err != nil {
		t.Fatalf("embedded FS missing assets/.keep: %v", err)
	}
}

// TestEmbedHandlerState asserts Handler("", ModeEmbed) matches the sync state:
// before sync-webui.sh (only .keep embedded) it is 503; after sync it serves
// the versioned index.
func TestEmbedHandlerState(t *testing.T) {
	h := Handler("", ModeEmbed)
	rec := doGet(t, h, "/ui")
	if _, err := fs.Stat(FS(), "assets/index.html"); err != nil {
		if rec.Code != http.StatusServiceUnavailable {
			t.Fatalf("unsynced embed status=%d want 503", rec.Code)
		}
		return
	}
	if rec.Code != http.StatusOK {
		t.Fatalf("synced embed status=%d body=%s", rec.Code, rec.Body.String())
	}
	body := rec.Body.String()
	if !strings.Contains(body, "/ui/assets/app.css?v=") || !strings.Contains(body, "/ui/assets/ui/bind.js?v=") {
		t.Fatalf("synced embed index not versioned: %.300s", body)
	}
	js := doGet(t, h, "/ui/assets/ui/bind.js")
	if js.Code != http.StatusOK {
		t.Fatalf("synced embed js status=%d", js.Code)
	}
	if cc := js.Header().Get("Cache-Control"); cc != "no-cache, must-revalidate" {
		t.Fatalf("synced embed js Cache-Control=%q", cc)
	}
}

func TestEmbedVersioning(t *testing.T) {
	fsys := fstest.MapFS{
		"index.html": &fstest.MapFile{Data: []byte(`<link href="/ui/assets/app.css"><script type="module" src="/ui/assets/ui/bind.js"></script>`)},
		"app.css":    &fstest.MapFile{Data: []byte("body{}")},
		"ui/bind.js": &fstest.MapFile{Data: []byte("import { a } from \"./core.js\";\nconst b = import('./lazy.js');\n")},
		"ui/core.js": &fstest.MapFile{Data: []byte("export const a = 1;")},
		"ui/lazy.js": &fstest.MapFile{Data: []byte("export default 2;")},
	}
	h := newHandler(newEmbedSource(fsys, "embedded:index.html"))

	rec := doGet(t, h, "/ui")
	if rec.Code != http.StatusOK {
		t.Fatalf("/ui status=%d body=%s", rec.Code, rec.Body.String())
	}
	body := rec.Body.String()
	cssV := sha1Version(fsys["app.css"].Data)
	bindV := sha1Version(fsys["ui/bind.js"].Data)
	if len(cssV) != 8 {
		t.Fatalf("sha1 version len=%d", len(cssV))
	}
	if !strings.Contains(body, `/ui/assets/app.css?v=`+cssV+`"`) {
		t.Fatalf("index missing embed css version: %s", body)
	}
	if !strings.Contains(body, `/ui/assets/ui/bind.js?v=`+bindV+`"`) {
		t.Fatalf("index missing embed js version: %s", body)
	}

	rec = doGet(t, h, "/ui/assets/ui/bind.js")
	if rec.Code != http.StatusOK {
		t.Fatalf("js status=%d", rec.Code)
	}
	js := rec.Body.String()
	coreV := sha1Version(fsys["ui/core.js"].Data)
	lazyV := sha1Version(fsys["ui/lazy.js"].Data)
	if !strings.Contains(js, `"./core.js?v=`+coreV+`"`) {
		t.Fatalf("embed js missing core version: %s", js)
	}
	if !strings.Contains(js, `'./lazy.js?v=`+lazyV+`'`) {
		t.Fatalf("embed js missing lazy version: %s", js)
	}
}
