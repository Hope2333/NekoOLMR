package webui

import (
	"crypto/sha1"
	"encoding/hex"
	"path"
	"strings"
)

// sha1Version returns the first 8 hex chars of sha1(data); used as the `?v=`
// cache-buster for embedded assets (the embed FS has no mtime).
func sha1Version(data []byte) string {
	sum := sha1.Sum(data)
	return hex.EncodeToString(sum[:])[:8]
}

func isAssetChar(c byte) bool {
	return (c >= 'a' && c <= 'z') || (c >= 'A' && c <= 'Z') || (c >= '0' && c <= '9') ||
		c == '_' || c == '.' || c == '/' || c == '-'
}

// rewriteIndexHTML rewrites each `/ui/assets/<asset>` in html to include
// `?v=<version>` when the asset exists (mirrors `_ui_entry_html`).
func rewriteIndexHTML(html string, src source) string {
	const needle = "/ui/assets/"
	var out strings.Builder
	out.Grow(len(html) + 64)
	rest := html
	for {
		pos := strings.Index(rest, needle)
		if pos < 0 {
			out.WriteString(rest)
			break
		}
		out.WriteString(rest[:pos+len(needle)])
		after := rest[pos+len(needle):]
		end := 0
		for end < len(after) && isAssetChar(after[end]) {
			end++
		}
		asset := after[:end]
		if asset == "" {
			rest = after
			continue
		}
		if v, ok := src.version(asset); ok {
			out.WriteString(asset)
			out.WriteString("?v=")
			out.WriteString(v)
		} else {
			out.WriteString(asset)
		}
		rest = after[end:]
	}
	return out.String()
}

func isJSIdentByte(c byte) bool {
	return (c >= 'a' && c <= 'z') || (c >= 'A' && c <= 'Z') || (c >= '0' && c <= '9') || c == '_' || c == '$'
}

func isWS(c byte) bool {
	return c == ' ' || c == '\t' || c == '\n' || c == '\r'
}

func isRelJS(rel string) bool {
	return (strings.HasPrefix(rel, "./") || strings.HasPrefix(rel, "../")) && strings.HasSuffix(rel, ".js")
}

// versionedJS rewrites relative `.js` imports (`from "./x.js"` / `import("./x.js")`)
// to append `?v=<version>` when the target asset exists. Byte-level scan with no
// regexp dependency (keeps the dependency whitelist empty).
func versionedJS(src string, asset string, s source) string {
	dir := path.Dir(asset)
	var out strings.Builder
	out.Grow(len(src) + 64)
	i := 0
	for i < len(src) {
		prevOK := i == 0 || !isJSIdentByte(src[i-1])
		if prevOK && strings.HasPrefix(src[i:], "from") {
			if next, ok := rewriteImportAt(src, i+4, dir, s, &out); ok {
				i = next
				continue
			}
		} else if strings.HasPrefix(src[i:], "import(") {
			if next, ok := rewriteImportAt(src, i+7, dir, s, &out); ok {
				i = next
				continue
			}
		}
		out.WriteByte(src[i])
		i++
	}
	return out.String()
}

// rewriteImportAt scans whitespace then a quote starting at j; on success it
// appends src[:contentStart], rel, optional ?v=, quote and returns the next index.
func rewriteImportAt(src string, j int, dir string, s source, out *strings.Builder) (int, bool) {
	for j < len(src) && isWS(src[j]) {
		j++
	}
	if j >= len(src) || (src[j] != '"' && src[j] != '\'') {
		return 0, false
	}
	quote := src[j]
	cs := j + 1
	end := strings.IndexByte(src[cs:], quote)
	if end < 0 {
		return 0, false
	}
	rel := src[cs : cs+end]
	out.WriteString(src[:cs])
	out.WriteString(rel)
	if isRelJS(rel) {
		target := path.Clean(path.Join(dir, rel))
		if v, ok := s.version(target); ok {
			out.WriteString("?v=")
			out.WriteString(v)
		}
	}
	out.WriteByte(quote)
	return cs + end + 1, true
}
