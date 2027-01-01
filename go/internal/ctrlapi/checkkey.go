package ctrlapi

import (
	"net/http"
	"os"
	"path/filepath"
	"strconv"
	"strings"
)

// homeDir returns the effective home directory (Server.HomeDir override wins).
func (s *Server) homeDir() string {
	if s.HomeDir != "" {
		return s.HomeDir
	}
	h, err := os.UserHomeDir()
	if err != nil {
		return ""
	}
	return h
}

// expandUserTilde mirrors os.path.expanduser for "~" and "~/...".
func expandUserTilde(p, home string) string {
	if p == "~" {
		return home
	}
	if strings.HasPrefix(p, "~/") && home != "" {
		return filepath.Join(home, p[2:])
	}
	return p
}

// resolvePath mirrors Path(p).resolve() best-effort: absolute + symlink
// resolution (falls back to Clean when the target does not exist).
func resolvePath(p string) string {
	if abs, err := filepath.Abs(p); err == nil {
		p = abs
	}
	if r, err := filepath.EvalSymlinks(p); err == nil {
		return r
	}
	return filepath.Clean(p)
}

// secretRoots mirrors gateway.py _SECRET_PATH_ROOTS.
func (s *Server) secretRoots() []string {
	home := s.homeDir()
	return []string{
		resolvePath(filepath.Join(home, ".secrets")),
		resolvePath(filepath.Join(home, ".config", "neko-olmr")),
	}
}

// secretPathAllowed mirrors gateway.py _secret_path_allowed.
func (s *Server) secretPathAllowed(raw string) bool {
	raw = strings.TrimSpace(raw)
	if raw == "" {
		return false
	}
	resolved := resolvePath(expandUserTilde(raw, s.homeDir()))
	for _, root := range s.secretRoots() {
		if resolved == root || strings.HasPrefix(resolved, root+string(os.PathSeparator)) {
			return true
		}
	}
	return false
}

// keyPathError mirrors gateway.py _key_path_error: accepts semicolon/comma
// separated multi-paths; returns the Chinese error or "" (ok).
func (s *Server) keyPathError(path string) string {
	if strings.TrimSpace(path) == "" {
		return ""
	}
	for _, part := range strings.FieldsFunc(path, func(r rune) bool { return r == ';' || r == ',' }) {
		part = strings.TrimSpace(part)
		if part != "" && !s.secretPathAllowed(part) {
			return "key_path 不允许：" + part + "（仅允许 ~/.secrets/ 或 ~/.config/neko-olmr/ 内的密钥文件）"
		}
	}
	return ""
}

// handleCheckKey mirrors GET /api/ui/check-key (gateway.py ui_check_key).
func (s *Server) handleCheckKey(w http.ResponseWriter, r *http.Request) {
	p := strings.TrimSpace(r.URL.Query().Get("path"))
	if p == "" {
		writeJSON(w, http.StatusOK, orderedKV(
			"ok", false, "exists", false, "error", "path 为空"))
		return
	}
	home := s.homeDir()
	fp := expandUserTilde(p, home)
	secretsRoot := resolvePath(filepath.Join(home, ".secrets"))
	resolved := resolvePath(fp)
	allowed := secretsRoot == resolved ||
		strings.HasPrefix(resolved, secretsRoot+string(os.PathSeparator))
	if !allowed {
		writeJSON(w, http.StatusOK, orderedKV(
			"ok", false, "exists", false, "path", p,
			"error", "仅允许 ~/.secrets/ 内的密钥文件"))
		return
	}
	info, err := os.Stat(fp)
	exists := err == nil && !info.IsDir()
	out := orderedKV("ok", true, "path", p, "exists", exists)
	if exists {
		out.Set("bytes", info.Size())
		out.Set("mode", "0o"+strconv.FormatInt(int64(info.Mode().Perm()), 8))
	}
	writeJSON(w, http.StatusOK, out)
}
