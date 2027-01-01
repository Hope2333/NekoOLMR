// Package ctlclient is the Go port of net/ctlclient.py: a tiny HTTP client for
// mihomo's external controller (EC).
//
// It carries the Bearer secret when configured, uses a 5 second default
// timeout, maps non-2xx / non-JSON / connection failures to ErrMihomo with the
// same readable Chinese messages as Python, and treats an empty body (204) as
// an empty JSON object.
package ctlclient

import (
	"bytes"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net"
	"net/http"
	"net/url"
	"os"
	"strings"
	"syscall"
	"time"

	"neko-olmr/go/internal/constants"
)

const (
	// DefaultBaseURL mirrors net/ctlclient.py DEFAULT_BASE_URL.
	DefaultBaseURL = constants.ECURL
	// RequestTimeout is the default per-request timeout in seconds.
	RequestTimeout = 5.0
)

// ErrMihomo is the structured error returned by every client failure.
type ErrMihomo struct {
	Method  string
	Path    string
	Status  int
	Body    string
	Message string
	Err     error
}

func (e *ErrMihomo) Error() string { return e.Message }
func (e *ErrMihomo) Unwrap() error { return e.Err }

// MihomoError is an alias kept for callers mirroring the Python name.
type MihomoError = ErrMihomo

// Client talks to the mihomo external controller.
type Client struct {
	BaseURL    string
	Secret     string
	HTTPClient *http.Client
}

// NewClient returns a client with the default 5s HTTP client.
func NewClient(baseURL, secret string) *Client {
	if baseURL == "" {
		baseURL = DefaultBaseURL
	}
	return &Client{
		BaseURL:    strings.TrimRight(baseURL, "/"),
		Secret:     secret,
		HTTPClient: &http.Client{Timeout: time.Duration(RequestTimeout * float64(time.Second))},
	}
}

// New returns a client with an injected HTTP client (timeout left as provided).
func New(baseURL, secret string, httpClient *http.Client) *Client {
	client := NewClient(baseURL, secret)
	if httpClient != nil {
		client.HTTPClient = httpClient
	}
	return client
}

func (c *Client) baseURL() string {
	base := c.BaseURL
	if base == "" {
		base = DefaultBaseURL
	}
	return strings.TrimRight(base, "/")
}

func (c *Client) httpClient() *http.Client {
	if c.HTTPClient != nil {
		return c.HTTPClient
	}
	return &http.Client{Timeout: time.Duration(RequestTimeout * float64(time.Second))}
}

func (c *Client) do(method, path string, body any) (map[string]any, error) {
	var payload []byte
	if body != nil {
		var err error
		payload, err = json.Marshal(body)
		if err != nil {
			return nil, &ErrMihomo{Method: method, Path: path, Message: fmt.Sprintf("%s %s 请求体编码失败：%v", method, path, err), Err: err}
		}
	}

	request, err := http.NewRequest(method, c.baseURL()+path, bytes.NewReader(payload))
	if err != nil {
		return nil, &ErrMihomo{Method: method, Path: path, Message: fmt.Sprintf("%s %s 请求构造失败：%v", method, path, err), Err: err}
	}
	if c.Secret != "" {
		request.Header.Set("Authorization", "Bearer "+c.Secret)
	}
	if body != nil {
		request.Header.Set("Content-Type", "application/json")
	}

	response, err := c.httpClient().Do(request)
	if err != nil {
		return nil, c.networkError(method, path, err)
	}
	defer response.Body.Close()
	raw, readErr := io.ReadAll(response.Body)
	if readErr != nil {
		return nil, &ErrMihomo{Method: method, Path: path, Message: fmt.Sprintf("%s %s 读取响应失败：%v", method, path, readErr), Err: readErr}
	}

	if response.StatusCode < 200 || response.StatusCode >= 300 {
		bodyText := truncate200(string(raw))
		return nil, &ErrMihomo{
			Method:  method,
			Path:    path,
			Status:  response.StatusCode,
			Body:    bodyText,
			Message: fmt.Sprintf("%s %s 失败（HTTP %d）：%s", method, path, response.StatusCode, bodyText),
		}
	}
	if len(bytes.TrimSpace(raw)) == 0 {
		return map[string]any{}, nil
	}
	var decoded any
	if err := json.Unmarshal(raw, &decoded); err != nil {
		return nil, &ErrMihomo{
			Method:  method,
			Path:    path,
			Body:    truncate200(string(raw)),
			Message: fmt.Sprintf("%s %s 响应非 JSON：%s", method, path, truncate200(string(raw))),
			Err:     err,
		}
	}
	if decoded == nil {
		return map[string]any{}, nil
	}
	object, ok := decoded.(map[string]any)
	if !ok {
		return nil, &ErrMihomo{
			Method:  method,
			Path:    path,
			Body:    truncate200(string(raw)),
			Message: fmt.Sprintf("%s %s 响应非 JSON：%s", method, path, truncate200(string(raw))),
		}
	}
	return object, nil
}

func (c *Client) networkError(method, path string, err error) *ErrMihomo {
	base := c.baseURL()
	message := ""
	var netErr net.Error
	switch {
	case errors.Is(err, os.ErrDeadlineExceeded) || (errors.As(err, &netErr) && netErr.Timeout()):
		message = fmt.Sprintf("%s %s 超时（%.0fs）", method, path, RequestTimeout)
	case errors.Is(err, syscall.ECONNREFUSED) || strings.Contains(strings.ToLower(err.Error()), "connection refused"):
		message = fmt.Sprintf("%s %s 连接被拒绝（%s）：mihomo 可能未运行", method, path, base)
	default:
		message = fmt.Sprintf("%s %s 网络错误：%v", method, path, err)
	}
	return &ErrMihomo{Method: method, Path: path, Message: message, Err: err}
}

func truncate200(text string) string {
	if len(text) <= 200 {
		return text
	}
	return text[:200]
}

// Get issues GET path and decodes the JSON object response.
func (c *Client) Get(path string) (map[string]any, error) {
	return c.do(http.MethodGet, path, nil)
}

// Put issues PUT path with a JSON body and decodes the response.
func (c *Client) Put(path string, body any) (map[string]any, error) {
	return c.do(http.MethodPut, path, body)
}

// GetProxies returns GET /proxies.
func (c *Client) GetProxies() (map[string]any, error) {
	return c.Get("/proxies")
}

// GetProxy returns GET /proxies/{name}.
func (c *Client) GetProxy(name string) (map[string]any, error) {
	return c.Get("/proxies/" + url.PathEscape(name))
}

// PutProxy selects proxyName in the selector group name (PUT /proxies/{name}).
func (c *Client) PutProxy(name, proxyName string) error {
	_, err := c.Put("/proxies/"+url.PathEscape(name), map[string]any{"name": proxyName})
	return err
}

// GetConnections returns GET /connections.
func (c *Client) GetConnections() (map[string]any, error) {
	return c.Get("/connections")
}
