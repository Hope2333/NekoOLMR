package ctrlapi

import (
	"encoding/json"
	"strings"
	"testing"
)

func TestPolicyGetAndSetGlobal(t *testing.T) {
	srv, ts := newTestServer(t, v2Fixture)
	resp, body := postJSON(t, ts.URL+"/api/ui/policy", `{"op":"get-global"}`)
	if resp.StatusCode != 200 {
		t.Fatalf("get-global: %d %s", resp.StatusCode, body)
	}
	var got struct {
		OK                 bool                        `json:"ok"`
		PolicyGlobal       map[string]any              `json:"policy_global"`
		Defaults           map[string][]map[string]any `json:"defaults"`
		DegeneracyDefaults map[string]any              `json:"degeneracy_defaults"`
	}
	if err := json.Unmarshal(body, &got); err != nil {
		t.Fatal(err)
	}
	if !got.OK || len(got.PolicyGlobal) != 0 {
		t.Fatalf("get-global: %s", body)
	}
	if got.DegeneracyDefaults["enabled"] != true || got.DegeneracyDefaults["sensitivity"] != 0.75 {
		t.Fatalf("degeneracy defaults: %s", body)
	}
	if len(got.Defaults["rate_limit"]) == 0 {
		t.Fatalf("defaults: %s", body)
	}

	payload := `{"op":"set-global","global":{
		"retry":{"max":1,"backoff_cap_ms":1000,"on":{"rate_limit":[
			{"kind":"retry","wait_ms":500},
			{"kind":"notify","event":"x"}
		]}},
		"limits":{"rpm":5,"tpm":0,"concurrency":3},
		"notify":{"events":["rate_exhausted"],"webhook":"  http://example.com/hook  "},
		"degeneracy":{"enabled":true,"sensitivity":0.126,"max_retries":2}
	}}`
	resp, body = postJSON(t, ts.URL+"/api/ui/policy", payload)
	if resp.StatusCode != 200 {
		t.Fatalf("set-global: %d %s", resp.StatusCode, body)
	}
	var out struct {
		OK           bool           `json:"ok"`
		Op           string         `json:"op"`
		PolicyGlobal map[string]any `json:"policy_global"`
		Backup       string         `json:"backup"`
	}
	if err := json.Unmarshal(body, &out); err != nil {
		t.Fatal(err)
	}
	if !out.OK || out.Op != "set-global" || out.Backup == "" {
		t.Fatalf("set-global response: %s", body)
	}
	retry := out.PolicyGlobal["retry"].(map[string]any)
	if retry["max"] != float64(1) || retry["backoff_cap_ms"] != float64(1000) {
		t.Fatalf("retry: %s", body)
	}
	on := retry["on"].(map[string]any)
	acts := on["rate_limit"].([]any)
	first := acts[0].(map[string]any)
	if _, hasWait := first["wait_ms"]; hasWait {
		t.Fatalf("wait_ms should be converted: %s", body)
	}
	bm, ok := first["backoff_ms"].([]any)
	if !ok || len(bm) != 1 || bm[0] != float64(500) {
		t.Fatalf("backoff_ms conversion: %s", body)
	}
	if acts[1].(map[string]any)["event"] != "x" {
		t.Fatalf("event: %s", body)
	}
	limits := out.PolicyGlobal["limits"].(map[string]any)
	if limits["rpm"] != float64(5) || limits["concurrency"] != float64(3) {
		t.Fatalf("limits: %s", body)
	}
	notify := out.PolicyGlobal["notify"].(map[string]any)
	if notify["webhook"] != "http://example.com/hook" {
		t.Fatalf("webhook trim: %s", body)
	}
	deg := out.PolicyGlobal["degeneracy"].(map[string]any)
	if deg["sensitivity"] != 0.13 || deg["max_retries"] != float64(2) || deg["enabled"] != true {
		t.Fatalf("degeneracy: %s", body)
	}
	if _, ok := srv.Reg.Data.Get("policy_global"); !ok {
		t.Fatal("policy_global not stored")
	}

	// reset-global
	resp, body = postJSON(t, ts.URL+"/api/ui/policy", `{"op":"reset-global"}`)
	if resp.StatusCode != 200 || !strings.Contains(string(body), `"op":"reset-global"`) {
		t.Fatalf("reset: %d %s", resp.StatusCode, body)
	}
	if _, ok := srv.Reg.Data.Get("policy_global"); ok {
		t.Fatal("policy_global still present after reset")
	}
	_, body = postJSON(t, ts.URL+"/api/ui/policy", `{"op":"get-global"}`)
	if !strings.Contains(string(body), `"policy_global":{}`) {
		t.Fatalf("get after reset: %s", body)
	}
}

func TestPolicyValidationErrors(t *testing.T) {
	_, ts := newTestServer(t, v2Fixture)
	cases := []struct {
		payload string
		want    string
	}{
		{`{"op":"bogus"}`, "未知 op: bogus"},
		{`{"op":"set-global","global":[]}`, "global 必须是对象"},
		{`{"op":"set-global","global":{}}`, "global 无有效字段（全空视为非法）"},
		{`{"op":"set-global","global":{"retry":{"max":true}}}`, "retry.max 须为非负整数"},
		{`{"op":"set-global","global":{"retry":{"max":1.5}}}`, "retry.max 须为非负整数"},
		{`{"op":"set-global","global":{"retry":{"on":{"bogus":[]}}}}`, "未知错误类: bogus"},
		{`{"op":"set-global","global":{"retry":{"on":{"rate_limit":[{"kind":"bogus"}]}}}}`, "未知动作 kind: bogus"},
		{`{"op":"set-global","global":{"limits":{"rpm":-1}}}`, "limits.rpm 须为非负整数（0=不限）"},
		{`{"op":"set-global","global":{"notify":{"events":"x"}}}`, "notify.events 须为字符串数组"},
		{`{"op":"set-global","global":{"notify":{"webhook":123}}}`, "notify.webhook 须为字符串 URL"},
		{`{"op":"set-global","global":{"degeneracy":{"enabled":"yes"}}}`, "degeneracy.enabled 须为布尔"},
		{`{"op":"set-global","global":{"degeneracy":{"sensitivity":2}}}`, "degeneracy.sensitivity 须在 0..1"},
		{`{"op":"set-global","global":{"degeneracy":{"max_retries":3}}}`, "degeneracy.max_retries 须为 0..2 整数"},
	}
	for _, tc := range cases {
		resp, body := postJSON(t, ts.URL+"/api/ui/policy", tc.payload)
		if resp.StatusCode != 400 || !strings.Contains(string(body), tc.want) {
			t.Errorf("payload %s: got %d %s want %q", tc.payload, resp.StatusCode, body, tc.want)
		}
	}
}

func TestPolicyReadOnly(t *testing.T) {
	srv, ts := newTestServer(t, v2Fixture)
	srv.Reg.SetReadOnly(true)
	resp, body := postJSON(t, ts.URL+"/api/ui/policy", `{"op":"get-global"}`)
	if resp.StatusCode != 200 {
		t.Fatalf("readonly get-global: %d %s", resp.StatusCode, body)
	}
	resp, body = postJSON(t, ts.URL+"/api/ui/policy", `{"op":"set-global","global":{"limits":{"rpm":1}}}`)
	if resp.StatusCode != 409 {
		t.Fatalf("readonly set-global: %d %s", resp.StatusCode, body)
	}
	resp, body = postJSON(t, ts.URL+"/api/ui/policy", `{"op":"reset-global"}`)
	if resp.StatusCode != 409 {
		t.Fatalf("readonly reset-global: %d %s", resp.StatusCode, body)
	}
}
