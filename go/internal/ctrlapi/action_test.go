package ctrlapi

import (
	"encoding/json"
	"strings"
	"testing"

	"neko-olmr/go/internal/registry"
)

const actionFixture = `{"version":1,"default":"a","models":{"a":{"backend":"static"},"b":{"backend":"static"}}}`

func TestActionPinDefault(t *testing.T) {
	srv, ts := newTestServer(t, actionFixture)
	resp, body := postJSON(t, ts.URL+"/api/ui/action", `{"action":"pin-default","name":"b"}`)
	if resp.StatusCode != 200 {
		t.Fatalf("status=%d body=%s", resp.StatusCode, body)
	}
	var m map[string]any
	if err := json.Unmarshal(body, &m); err != nil {
		t.Fatal(err)
	}
	if m["ok"] != true || m["default"] != "b" {
		t.Fatalf("unexpected: %s", body)
	}
	raw := srv.Reg.Get("default")
	if raw != "b" {
		t.Fatalf("registry default = %v", raw)
	}
	reloaded, err := registry.Load(srv.Reg.Path)
	if err != nil {
		t.Fatal(err)
	}
	if got := reloaded.Get("default"); got != "b" {
		t.Fatalf("persisted default = %v", got)
	}
	resp, body = postJSON(t, ts.URL+"/api/ui/action", `{"action":"pin-default","name":"nope"}`)
	if resp.StatusCode != 404 || !strings.Contains(string(body), "unknown model nope") {
		t.Fatalf("missing model: %d %s", resp.StatusCode, body)
	}
}

func TestActionErrors(t *testing.T) {
	_, ts := newTestServer(t, actionFixture)
	resp, body := postJSON(t, ts.URL+"/api/ui/action", `{"action":"dance"}`)
	if resp.StatusCode != 400 || !strings.Contains(string(body), "unknown action dance") {
		t.Fatalf("unknown action: %d %s", resp.StatusCode, body)
	}
	resp, body = postJSON(t, ts.URL+"/api/ui/action", `{"action":"start","name":"nope"}`)
	if resp.StatusCode != 404 || !strings.Contains(string(body), "unknown backend nope") {
		t.Fatalf("start unknown: %d %s", resp.StatusCode, body)
	}
	resp, body = postJSON(t, ts.URL+"/api/ui/action", `{"action":"stop","name":"nope"}`)
	if resp.StatusCode != 404 || !strings.Contains(string(body), "unknown backend nope") {
		t.Fatalf("stop unknown: %d %s", resp.StatusCode, body)
	}
	resp, body = postJSON(t, ts.URL+"/api/ui/action", `{`)
	if resp.StatusCode != 400 || !strings.Contains(string(body), "JSON 解析失败") {
		t.Fatalf("bad json: %d %s", resp.StatusCode, body)
	}
}

func TestActionPinDefaultReadOnly(t *testing.T) {
	srv, ts := newTestServer(t, actionFixture)
	srv.Reg.SetReadOnly(true)
	resp, body := postJSON(t, ts.URL+"/api/ui/action", `{"action":"pin-default","name":"b"}`)
	if resp.StatusCode != 409 || !strings.Contains(string(body), "registry 写者不是本进程（D9 单写者）") {
		t.Fatalf("readonly pin: %d %s", resp.StatusCode, body)
	}
}

func TestActionDataPlaneActionsNeedDataPlane(t *testing.T) {
	_, ts := newTestServer(t, actionFixture)
	for _, a := range []string{"clear-sessions", "clear-blacklist", "clear-metrics", "probe-online"} {
		resp, body := postJSON(t, ts.URL+"/api/ui/action", `{"action":"`+a+`"}`)
		if resp.StatusCode != 503 || !strings.Contains(string(body), "数据面未配置（OLMR_DATA_PLANE_URL）") {
			t.Fatalf("%s: %d %s", a, resp.StatusCode, body)
		}
	}
}
