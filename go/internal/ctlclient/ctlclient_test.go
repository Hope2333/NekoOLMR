package ctlclient

import (
	"encoding/json"
	"errors"
	"io"
	"net/http"
	"net/http/httptest"
	"strings"
	"sync"
	"testing"
	"time"
)

type capturedRequest struct {
	Method  string
	Path    string
	Headers http.Header
	Body    string
}

func newTestServer(t *testing.T, handler http.HandlerFunc) (*httptest.Server, *[]capturedRequest) {
	t.Helper()
	var mu sync.Mutex
	captured := []capturedRequest{}
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		body, _ := io.ReadAll(r.Body)
		mu.Lock()
		captured = append(captured, capturedRequest{
			Method:  r.Method,
			Path:    r.URL.Path,
			Headers: r.Header.Clone(),
			Body:    string(body),
		})
		mu.Unlock()
		handler(w, r)
	}))
	t.Cleanup(server.Close)
	return server, &captured
}

func TestPutProxyIssuesPutWithBody(t *testing.T) {
	server, captured := newTestServer(t, func(w http.ResponseWriter, _ *http.Request) {
		w.Header().Set("Content-Type", "application/json")
		_, _ = w.Write([]byte(`{"ok":true}`))
	})
	client := NewClient(server.URL, "")
	if err := client.PutProxy("G", "n1"); err != nil {
		t.Fatalf("PutProxy: %v", err)
	}
	if len(*captured) != 1 {
		t.Fatalf("expected 1 request, got %d", len(*captured))
	}
	req := (*captured)[0]
	if req.Method != http.MethodPut || req.Path != "/proxies/G" {
		t.Fatalf("unexpected request: %+v", req)
	}
	var body map[string]any
	if err := json.Unmarshal([]byte(req.Body), &body); err != nil {
		t.Fatalf("body is not JSON: %q", req.Body)
	}
	if body["name"] != "n1" {
		t.Fatalf("unexpected body: %v", body)
	}
}

func TestSecretCarriesBearerHeader(t *testing.T) {
	server, captured := newTestServer(t, func(w http.ResponseWriter, r *http.Request) {
		if r.Header.Get("Authorization") != "Bearer s3cret" {
			w.WriteHeader(http.StatusUnauthorized)
			_, _ = w.Write([]byte(`{"message":"Unauthorized"}`))
			return
		}
		_, _ = w.Write([]byte(`{"proxies":{}}`))
	})
	client := NewClient(server.URL, "s3cret")
	if _, err := client.GetProxies(); err != nil {
		t.Fatalf("GetProxies: %v", err)
	}
	if got := (*captured)[0].Headers.Get("Authorization"); got != "Bearer s3cret" {
		t.Fatalf("Authorization = %q", got)
	}
}

func Test401RaisesWithStatusInMessage(t *testing.T) {
	server, _ := newTestServer(t, func(w http.ResponseWriter, _ *http.Request) {
		w.WriteHeader(http.StatusUnauthorized)
		_, _ = w.Write([]byte(`{"message":"Unauthorized"}`))
	})
	client := NewClient(server.URL, "")
	_, err := client.GetProxies()
	if err == nil {
		t.Fatalf("expected error")
	}
	if !strings.Contains(err.Error(), "401") {
		t.Fatalf("error %q lacks status 401", err.Error())
	}
	var mihomoErr *ErrMihomo
	if !errors.As(err, &mihomoErr) || mihomoErr.Status != 401 {
		t.Fatalf("error is not *ErrMihomo with status 401: %#v", err)
	}
}

func TestClosedPortRaisesNotNone(t *testing.T) {
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, _ *http.Request) {}))
	url := server.URL
	server.Close()

	client := NewClient(url, "")
	_, err := client.GetProxies()
	if err == nil {
		t.Fatalf("expected connection error")
	}
	msg := err.Error()
	if !strings.Contains(msg, "连接被拒绝") && !strings.Contains(msg, "网络错误") {
		t.Fatalf("unexpected message: %q", msg)
	}
}

func TestGetProxyEscapesNameAndGetConnections(t *testing.T) {
	server, captured := newTestServer(t, func(w http.ResponseWriter, r *http.Request) {
		switch r.URL.Path {
		case "/proxies/a b":
			_, _ = w.Write([]byte(`{"name":"a b"}`))
		case "/connections":
			_, _ = w.Write([]byte(`{"connections":[]}`))
		default:
			w.WriteHeader(http.StatusNotFound)
		}
	})
	client := NewClient(server.URL, "")
	proxy, err := client.GetProxy("a b")
	if err != nil || proxy["name"] != "a b" {
		t.Fatalf("GetProxy: %v %v", proxy, err)
	}
	conns, err := client.GetConnections()
	if err != nil {
		t.Fatalf("GetConnections: %v", err)
	}
	if _, ok := conns["connections"]; !ok {
		t.Fatalf("unexpected connections response: %v", conns)
	}
	if len(*captured) != 2 {
		t.Fatalf("expected 2 requests, got %d", len(*captured))
	}
}

func TestNoContentReturnsEmptyObject(t *testing.T) {
	server, _ := newTestServer(t, func(w http.ResponseWriter, _ *http.Request) {
		w.WriteHeader(http.StatusNoContent)
	})
	client := NewClient(server.URL, "")
	result, err := client.Get("/proxies")
	if err != nil {
		t.Fatalf("Get: %v", err)
	}
	if result == nil || len(result) != 0 {
		t.Fatalf("expected empty map, got %#v", result)
	}
}

func TestNonJSONResponseRaises(t *testing.T) {
	server, _ := newTestServer(t, func(w http.ResponseWriter, _ *http.Request) {
		_, _ = w.Write([]byte("not-json"))
	})
	client := NewClient(server.URL, "")
	_, err := client.Get("/proxies")
	if err == nil || !strings.Contains(err.Error(), "响应非 JSON") {
		t.Fatalf("expected non-JSON error, got %v", err)
	}
}

func TestTimeoutRaises(t *testing.T) {
	server, _ := newTestServer(t, func(w http.ResponseWriter, _ *http.Request) {
		time.Sleep(200 * time.Millisecond)
		_, _ = w.Write([]byte(`{}`))
	})
	client := New(server.URL, "", &http.Client{Timeout: 20 * time.Millisecond})
	_, err := client.Get("/proxies")
	if err == nil {
		t.Fatalf("expected timeout error")
	}
	if !strings.Contains(err.Error(), "超时") {
		t.Fatalf("expected timeout message, got %q", err.Error())
	}
}
