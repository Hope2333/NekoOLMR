package ctrlapi

import (
	"bytes"
	"io"
	"net/http"
	"strings"
	"time"
)

var hopByHopHeaders = map[string]bool{
	"connection":          true,
	"keep-alive":          true,
	"proxy-authenticate":  true,
	"proxy-authorization": true,
	"te":                  true,
	"trailer":             true,
	"transfer-encoding":   true,
	"upgrade":             true,
}

func copyHeadersFiltered(dst, src http.Header) {
	drop := map[string]bool{}
	for _, conn := range src.Values("Connection") {
		for _, tok := range strings.Split(conn, ",") {
			t := strings.ToLower(strings.TrimSpace(tok))
			if t != "" {
				drop[t] = true
			}
		}
	}
	for k, vs := range src {
		lk := strings.ToLower(k)
		if hopByHopHeaders[lk] || drop[lk] {
			continue
		}
		for _, v := range vs {
			dst.Add(k, v)
		}
	}
}

func (s *Server) bridgeHandler(w http.ResponseWriter, r *http.Request) {
	s.forward(w, r, r.URL.Path, nil)
}

// forward proxies one request to the data plane at targetPath.
// rawBody overrides r.Body when non-nil (used by action's 4 data-plane actions).
func (s *Server) forward(w http.ResponseWriter, r *http.Request, targetPath string, rawBody []byte) {
	if s.DataPlane == nil {
		writeErr(w, http.StatusServiceUnavailable, "数据面未配置（OLMR_DATA_PLANE_URL）")
		return
	}
	target := *s.DataPlane
	basePath := strings.TrimSuffix(target.Path, "/")
	target.Path = basePath + targetPath
	target.RawQuery = r.URL.RawQuery

	var body io.Reader
	if rawBody != nil {
		body = bytes.NewReader(rawBody)
	} else if r.Body != nil {
		body = r.Body
	}
	req, err := http.NewRequestWithContext(r.Context(), r.Method, target.String(), body)
	if err != nil {
		writeErr(w, http.StatusServiceUnavailable, "数据面不可达: "+err.Error())
		return
	}
	copyHeadersFiltered(req.Header, r.Header)
	req.Host = target.Host
	// Explicitly rewrite Host even if the incoming request carried one.
	req.Header.Del("Host")

	client := s.Client
	if client == nil {
		client = &http.Client{
			Timeout: 30 * time.Second,
			CheckRedirect: func(req *http.Request, via []*http.Request) error {
				return http.ErrUseLastResponse
			},
			Transport: &http.Transport{DisableCompression: true},
		}
	}
	resp, err := client.Do(req)
	if err != nil {
		writeErr(w, http.StatusServiceUnavailable, "数据面不可达: "+err.Error())
		return
	}
	defer resp.Body.Close()

	copyHeadersFiltered(w.Header(), resp.Header)
	w.WriteHeader(resp.StatusCode)
	_, _ = io.Copy(w, resp.Body)
}
