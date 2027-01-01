package ctrlapi

import (
	"encoding/json"
	"strings"
	"testing"
)

func TestPluginsGetAndPost(t *testing.T) {
	srv, ts := newTestServer(t, v2Fixture)
	resp, body := doReq(t, "GET", ts.URL+"/api/ui/plugins", "", nil, nil)
	if resp.StatusCode != 200 {
		t.Fatalf("status=%d body=%s", resp.StatusCode, body)
	}
	var out struct {
		Plugins []struct {
			ID      string `json:"id"`
			Enabled bool   `json:"enabled"`
		} `json:"plugins"`
	}
	if err := json.Unmarshal(body, &out); err != nil {
		t.Fatal(err)
	}
	if len(out.Plugins) != 2 || out.Plugins[0].ID != "nekorouter" || out.Plugins[1].ID != "wsprobe" {
		t.Fatalf("plugins: %s", body)
	}
	if out.Plugins[0].Enabled || !out.Plugins[1].Enabled {
		t.Fatalf("default enabled wrong: %s", body)
	}

	resp, body = postJSON(t, ts.URL+"/api/ui/plugins", `{"id":"nekorouter","enabled":true}`)
	if resp.StatusCode != 200 {
		t.Fatalf("post status=%d body=%s", resp.StatusCode, body)
	}
	if err := json.Unmarshal(body, &out); err != nil {
		t.Fatal(err)
	}
	if !out.Plugins[0].Enabled {
		t.Fatalf("not enabled after post: %s", body)
	}
	pluginsObj, ok := srv.Reg.Data.GetObj("plugins")
	if !ok {
		t.Fatal("plugins not persisted in registry")
	}
	entry, ok := pluginsObj.GetObj("nekorouter")
	if !ok || !isTruthy(entry.GetOrNil("enabled")) {
		t.Fatalf("registry entry: %v", entry)
	}

	resp, body = postJSON(t, ts.URL+"/api/ui/plugins", `{"id":"bogus","enabled":true}`)
	if resp.StatusCode != 404 || !strings.Contains(string(body), "未知插件：bogus") {
		t.Fatalf("unknown: %d %s", resp.StatusCode, body)
	}
	resp, body = postJSON(t, ts.URL+"/api/ui/plugins", `{bad`)
	if resp.StatusCode != 400 || !strings.Contains(string(body), `"invalid json"`) {
		t.Fatalf("bad json: %d %s", resp.StatusCode, body)
	}

	srv.Reg.SetReadOnly(true)
	resp, body = postJSON(t, ts.URL+"/api/ui/plugins", `{"id":"wsprobe","enabled":false}`)
	if resp.StatusCode != 409 {
		t.Fatalf("readonly: %d %s", resp.StatusCode, body)
	}
}

func TestPluginsCorruptConfig(t *testing.T) {
	_, ts := newTestServer(t, `{"version":1,"default":"a","models":{"a":{"backend":"static"}},"plugins":[]}`)
	resp, body := postJSON(t, ts.URL+"/api/ui/plugins", `{"id":"wsprobe","enabled":true}`)
	if resp.StatusCode != 500 || !strings.Contains(string(body), "plugins 配置损坏") {
		t.Fatalf("corrupt: %d %s", resp.StatusCode, body)
	}
}
