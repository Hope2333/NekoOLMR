package ctrlapi

import (
	"bytes"
	"compress/gzip"
	"encoding/json"
	"errors"
	"io"
	"net"
	"net/http"
	"os"
	"strconv"
	"strings"

	"neko-olmr/go/internal/registry"
)

// responseRecorder buffers a handler response so gzip middleware can inspect
// the final body size and content type before flushing to the client.
type responseRecorder struct {
	hdr         http.Header
	status      int
	wroteHeader bool
	body        bytes.Buffer
}

func newResponseRecorder() *responseRecorder {
	return &responseRecorder{hdr: make(http.Header)}
}

func (rc *responseRecorder) Header() http.Header { return rc.hdr }

func (rc *responseRecorder) WriteHeader(status int) {
	if !rc.wroteHeader {
		rc.status = status
		rc.wroteHeader = true
	}
}

func (rc *responseRecorder) Write(p []byte) (int, error) {
	if !rc.wroteHeader {
		rc.WriteHeader(http.StatusOK)
	}
	return rc.body.Write(p)
}

// withNoCache sets Cache-Control on /ui and /ui/* paths (before next runs).
func (s *Server) withNoCache(next http.Handler) http.Handler {
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		p := r.URL.Path
		if p == "/ui" || strings.HasPrefix(p, "/ui/") {
			w.Header().Set("Cache-Control", "no-cache, must-revalidate")
		}
		next.ServeHTTP(w, r)
	})
}

// withGzip compresses responses >= 1024 bytes (except text/event-stream) when
// the client accepts gzip; sets Vary: Accept-Encoding.
func (s *Server) withGzip(next http.Handler) http.Handler {
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		rc := newResponseRecorder()
		next.ServeHTTP(rc, r)
		status := rc.status
		if status == 0 {
			status = http.StatusOK
		}
		hdr := rc.hdr
		body := rc.body.Bytes()
		ct := strings.ToLower(hdr.Get("Content-Type"))
		ae := strings.ToLower(r.Header.Get("Accept-Encoding"))
		shouldGzip := len(body) >= 1024 &&
			!strings.HasPrefix(ct, "text/event-stream") &&
			hdr.Get("Content-Encoding") == "" &&
			strings.Contains(ae, "gzip") &&
			status != http.StatusNotModified && status != http.StatusNoContent &&
			r.Method != http.MethodHead
		if shouldGzip {
			var buf bytes.Buffer
			zw := gzip.NewWriter(&buf)
			if _, err := zw.Write(body); err == nil && zw.Close() == nil {
				body = buf.Bytes()
				hdr.Set("Content-Encoding", "gzip")
				hdr.Del("Content-Length")
				addVary(hdr, "Accept-Encoding")
			}
		}
		for k, vs := range hdr {
			for _, v := range vs {
				w.Header().Add(k, v)
			}
		}
		w.WriteHeader(status)
		if status != http.StatusNotModified && status != http.StatusNoContent {
			_, _ = w.Write(body)
		}
	})
}

func addVary(h http.Header, value string) {
	for _, v := range h.Values("Vary") {
		for _, part := range strings.Split(v, ",") {
			if strings.EqualFold(strings.TrimSpace(part), value) {
				return
			}
		}
	}
	h.Add("Vary", value)
}

func remoteHost(r *http.Request) string {
	host := r.RemoteAddr
	if h, _, err := net.SplitHostPort(host); err == nil {
		host = h
	}
	host = strings.TrimSpace(host)
	host = strings.TrimPrefix(host, "[")
	host = strings.TrimSuffix(host, "]")
	return strings.ToLower(host)
}

func isLoopbackAddr(host string) bool {
	host = strings.ToLower(strings.TrimSpace(host))
	if host == "" || host == "testclient" || host == "localhost" {
		return true
	}
	host = strings.Trim(host, "[]")
	if ip := net.ParseIP(host); ip != nil {
		return ip.IsLoopback()
	}
	return false
}

func isLANAddr(host string) bool {
	if isLoopbackAddr(host) {
		return true
	}
	host = strings.Trim(host, "[]")
	ip := net.ParseIP(host)
	if ip == nil {
		return false
	}
	return ip.IsPrivate() || ip.IsLinkLocalUnicast() || ip.IsLinkLocalMulticast()
}

func hostName(hostHeader string) string {
	h := strings.ToLower(strings.TrimSpace(hostHeader))
	if strings.HasPrefix(h, "[") {
		if i := strings.Index(h, "]"); i >= 0 {
			return h[:i+1]
		}
		return h
	}
	if strings.Count(h, ":") == 1 {
		if i := strings.Index(h, ":"); i >= 0 {
			return h[:i]
		}
	}
	return h
}

func allowedHostNames() map[string]bool {
	set := map[string]bool{
		"127.0.0.1": true,
		"localhost": true,
		"[::1]":     true,
		"::1":       true,
	}
	raw := os.Getenv("NEKO_ALLOWED_HOSTS")
	for _, part := range strings.Split(raw, ",") {
		h := strings.ToLower(strings.TrimSpace(part))
		if h == "" {
			continue
		}
		set[h] = true
		bare := strings.Trim(h, "[]")
		set[bare] = true
		set["["+bare+"]"] = true
	}
	return set
}

// withHostCheck enforces the host allow-list and loopback/lan_access gate.
func (s *Server) withHostCheck(next http.Handler) http.Handler {
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		host := strings.TrimSpace(r.Host)
		if host == "" {
			writeErr(w, http.StatusForbidden, "缺少 Host 头")
			return
		}
		clientHost := remoteHost(r)
		if !isLoopbackAddr(clientHost) {
			if !s.LanAccess.Load() {
				writeErr(w, http.StatusForbidden, "局域网访问未开启（设置 → 系统 → 开放到局域网）")
				return
			}
			if !isLANAddr(clientHost) {
				writeErr(w, http.StatusForbidden, "来源地址不允许："+clientHost)
				return
			}
		}
		hn := hostName(host)
		ok := allowedHostNames()[hn]
		if !ok && s.LanAccess.Load() {
			bare := strings.Trim(hn, "[]")
			if net.ParseIP(bare) != nil {
				ok = true
			} else if strings.HasSuffix(hn, ".local") || strings.HasSuffix(hn, ".lan") || strings.HasSuffix(hn, ".home.arpa") {
				ok = true
			}
		}
		if !ok {
			writeErr(w, http.StatusForbidden, "Host 不允许："+host)
			return
		}
		next.ServeHTTP(w, r)
	})
}

// withCSRF requires application/json for write methods under /api/ui/.
func (s *Server) withCSRF(next http.Handler) http.Handler {
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		switch r.Method {
		case http.MethodPost, http.MethodPut, http.MethodPatch, http.MethodDelete:
			p := r.URL.Path
			if strings.HasPrefix(p, "/api/ui/") || strings.HasPrefix(p, "/api/plugins/") || strings.HasPrefix(p, "/api/net/") {
				ct := r.Header.Get("Content-Type")
				if i := strings.Index(ct, ";"); i >= 0 {
					ct = ct[:i]
				}
				if strings.ToLower(strings.TrimSpace(ct)) != "application/json" {
					writeErr(w, http.StatusUnsupportedMediaType, "写端点要求 Content-Type: application/json")
					return
				}
			}
		}
		next.ServeHTTP(w, r)
	})
}

// withBodyCap rejects bodies whose Content-Length exceeds MaxBodyBytes.
func (s *Server) withBodyCap(next http.Handler) http.Handler {
	capBytes := s.MaxBodyBytes
	if capBytes <= 0 {
		capBytes = defaultMaxBodyBytes
	}
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.ContentLength > capBytes {
			writeErr(w, http.StatusRequestEntityTooLarge,
				"请求体超过上限 "+strconv.FormatInt(capBytes, 10)+" 字节")
			return
		}
		if r.Body != nil {
			r.Body = http.MaxBytesReader(w, r.Body, capBytes)
		}
		next.ServeHTTP(w, r)
	})
}

// readJSONBody parses an ordered JSON object body; bad JSON yields *badJSONError.
func readJSONBody(r *http.Request) (*registry.OrderedObject, error) {
	var data []byte
	var err error
	if r.Body != nil {
		data, err = io.ReadAll(r.Body)
	}
	if err != nil {
		return nil, &badJSONError{msg: formatJSONErr(data, err)}
	}
	trimmed := bytes.TrimSpace(data)
	if len(trimmed) == 0 {
		return nil, &badJSONError{msg: "Expecting value（第 1 行第 1 列）"}
	}
	obj, derr := registry.DecodeOrderedBytes(data)
	if derr != nil {
		return nil, &badJSONError{msg: formatJSONErr(data, derr)}
	}
	return obj, nil
}

// formatJSONErr mirrors Python's JSONDecodeError detail with line/column.
func formatJSONErr(data []byte, err error) string {
	msg := err.Error()
	line, col := 1, 1
	var syn *json.SyntaxError
	var typeErr *json.UnmarshalTypeError
	switch {
	case errors.As(err, &syn):
		off := int(syn.Offset) - 1
		if off < 0 {
			off = 0
		}
		if off > len(data) {
			off = len(data)
		}
		line, col = lineCol(data, off)
	case errors.As(err, &typeErr):
		line, col = lineCol(data, int(typeErr.Offset))
	case errors.Is(err, io.EOF), errors.Is(err, io.ErrUnexpectedEOF):
		msg = "Expecting value"
	}
	if msg == "unexpected end of JSON input" {
		msg = "Expecting value"
	}
	return msg + "（第 " + strconv.Itoa(line) + " 行第 " + strconv.Itoa(col) + " 列）"
}

func lineCol(data []byte, off int) (int, int) {
	line, col := 1, 1
	if off > len(data) {
		off = len(data)
	}
	for i := 0; i < off; i++ {
		if data[i] == '\n' {
			line++
			col = 1
		} else {
			col++
		}
	}
	return line, col
}

// writeBadJSON writes the structured 400 bad-JSON response for /api/ui/*.
func writeBadJSON(w http.ResponseWriter, r *http.Request, detail string) {
	if strings.HasPrefix(r.URL.Path, "/api/ui/") {
		writeJSON(w, http.StatusBadRequest, orderedKV("ok", false, "error", "JSON 解析失败："+detail))
		return
	}
	writeJSON(w, http.StatusBadRequest, orderedKV("error", orderedKV(
		"message", "JSON 解析失败："+detail, "type", "invalid_request_error")))
}
