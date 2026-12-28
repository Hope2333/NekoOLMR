package linkparser

import (
	"bytes"
	"encoding/base64"
	"encoding/json"
	"fmt"
	"os"
	"path/filepath"
	"reflect"
	"sort"
	"strconv"
	"strings"
	"testing"

	"gopkg.in/yaml.v3"
)

// --- golden decoding helpers -------------------------------------------------

type goldenLineError struct {
	Kind    string `json:"kind"`
	Scheme  string `json:"scheme"`
	Line    string `json:"line"`
	Message string `json:"message"`
}

type goldenLineResult struct {
	Kind      string         `json:"kind"`
	Scheme    string         `json:"scheme"`
	URL       *string        `json:"url"`
	Proxy     map[string]any `json:"proxy"`
	ProxyKeys []string       `json:"proxy_keys"`
}

type goldenLineCase struct {
	Name        string            `json:"name"`
	Input       string            `json:"input"`
	ExpectError bool              `json:"expect_error"`
	Error       *goldenLineError  `json:"error"`
	Result      *goldenLineResult `json:"result"`
}

type goldenDuplicate struct {
	Key       string `json:"key"`
	Name      string `json:"name"`
	FirstLine int    `json:"first_line"`
	Line      int    `json:"line"`
}

type goldenLinesExpect struct {
	Proxies       []map[string]any  `json:"proxies"`
	ProxyKeys     [][]string        `json:"proxy_keys"`
	Subscriptions []string          `json:"subscriptions"`
	Duplicates    []goldenDuplicate `json:"duplicates"`
	Errors        []goldenLineError `json:"errors"`
}

type goldenLinesCase struct {
	Name   string            `json:"name"`
	Text   string            `json:"text"`
	Expect goldenLinesExpect `json:"expect"`
}

func decodeGolden(t *testing.T, name string, target any) {
	t.Helper()
	raw, err := os.ReadFile(filepath.Join("testdata", name))
	if err != nil {
		t.Fatalf("read testdata/%s: %v", name, err)
	}
	dec := json.NewDecoder(bytes.NewReader(raw))
	dec.UseNumber()
	if err := dec.Decode(target); err != nil {
		t.Fatalf("decode testdata/%s: %v", name, err)
	}
}

// canonicalize normalizes Go values and JSON-decoded numbers for deep compare.
func canonicalize(value any) any {
	switch v := value.(type) {
	case json.Number:
		s := string(v)
		if !strings.ContainsAny(s, ".eE") {
			if n, err := strconv.ParseInt(s, 10, 64); err == nil {
				return n
			}
			return s
		}
		f, err := strconv.ParseFloat(s, 64)
		if err != nil {
			return s
		}
		return f
	case map[string]any:
		out := make(map[string]any, len(v))
		for k, item := range v {
			out[k] = canonicalize(item)
		}
		return out
	case []any:
		out := make([]any, len(v))
		for i, item := range v {
			out[i] = canonicalize(item)
		}
		return out
	case []string:
		out := make([]any, len(v))
		for i, item := range v {
			out[i] = item
		}
		return out
	case int:
		return int64(v)
	case int8:
		return int64(v)
	case int16:
		return int64(v)
	case int32:
		return int64(v)
	case int64:
		return v
	case uint:
		return int64(v)
	case uint8:
		return int64(v)
	case uint16:
		return int64(v)
	case uint32:
		return int64(v)
	case uint64:
		return int64(v)
	}
	return value
}

func diffAny(path string, got, want any) []string {
	got = canonicalize(got)
	want = canonicalize(want)
	gm, gok := got.(map[string]any)
	wm, wok := want.(map[string]any)
	if gok && wok {
		diffs := []string{}
		seen := map[string]bool{}
		keys := make([]string, 0, len(gm)+len(wm))
		for k := range gm {
			keys = append(keys, k)
			seen[k] = true
		}
		for k := range wm {
			if !seen[k] {
				keys = append(keys, k)
			}
		}
		sort.Strings(keys)
		for _, k := range keys {
			gv, gexists := gm[k]
			wv, wexists := wm[k]
			if !gexists {
				diffs = append(diffs, fmt.Sprintf("%s[%s]: missing in actual (want %v)", path, k, wv))
			} else if !wexists {
				diffs = append(diffs, fmt.Sprintf("%s[%s]: unexpected in actual (got %v)", path, k, gv))
			} else {
				diffs = append(diffs, diffAny(path+"["+k+"]", gv, wv)...)
			}
		}
		return diffs
	}
	gs, gok := got.([]any)
	ws, wok := want.([]any)
	if gok && wok {
		diffs := []string{}
		if len(gs) != len(ws) {
			diffs = append(diffs, fmt.Sprintf("%s: length got %d want %d", path, len(gs), len(ws)))
		}
		for i := 0; i < len(gs) && i < len(ws); i++ {
			diffs = append(diffs, diffAny(fmt.Sprintf("%s[%d]", path, i), gs[i], ws[i])...)
		}
		return diffs
	}
	if !reflect.DeepEqual(got, want) {
		return []string{fmt.Sprintf("%s: got %#v want %#v", path, got, want)}
	}
	return nil
}

func diffError(path string, actual *LinkParseError, want goldenLineError) []string {
	if actual == nil {
		return []string{fmt.Sprintf("%s: got nil error, want kind=%s scheme=%s line=%s message=%s",
			path, want.Kind, want.Scheme, want.Line, want.Message)}
	}
	diffs := []string{}
	if string(actual.Kind) != want.Kind {
		diffs = append(diffs, fmt.Sprintf("%s.kind: got %s want %s", path, actual.Kind, want.Kind))
	}
	if actual.Scheme != want.Scheme {
		diffs = append(diffs, fmt.Sprintf("%s.scheme: got %q want %q", path, actual.Scheme, want.Scheme))
	}
	if actual.Line != want.Line {
		diffs = append(diffs, fmt.Sprintf("%s.line: got %q want %q", path, actual.Line, want.Line))
	}
	if actual.Message != want.Message {
		diffs = append(diffs, fmt.Sprintf("%s.message: got %q want %q", path, actual.Message, want.Message))
	}
	return diffs
}

func diffStringSlice(path string, got, want []string) []string {
	diffs := []string{}
	if len(got) != len(want) {
		diffs = append(diffs, fmt.Sprintf("%s: length got %d want %d", path, len(got), len(want)))
	}
	for i := 0; i < len(got) && i < len(want); i++ {
		if got[i] != want[i] {
			diffs = append(diffs, fmt.Sprintf("%s[%d]: got %q want %q", path, i, got[i], want[i]))
		}
	}
	return diffs
}

func reportDiffs(t *testing.T, diffs []string) {
	t.Helper()
	for _, d := range diffs {
		t.Errorf("%s", d)
	}
}

// --- golden tests ------------------------------------------------------------

func TestGoldenParseLine(t *testing.T) {
	var cases []goldenLineCase
	decodeGolden(t, "parse_line_cases.json", &cases)
	if len(cases) == 0 {
		t.Fatal("parse_line_cases.json is empty")
	}
	for _, tc := range cases {
		tc := tc
		t.Run(tc.Name, func(t *testing.T) {
			link, err := ParseLine(tc.Input)
			diffs := []string{}
			if tc.ExpectError {
				if err == nil {
					diffs = append(diffs, "expected error, got nil")
				} else {
					diffs = append(diffs, diffError("error", err, *tc.Error)...)
				}
				if link != nil {
					diffs = append(diffs, "expected nil link on error")
				}
			} else {
				if err != nil {
					diffs = append(diffs, fmt.Sprintf("unexpected error: kind=%s scheme=%s line=%s msg=%s",
						err.Kind, err.Scheme, err.Line, err.Message))
				} else if link == nil {
					diffs = append(diffs, "got nil link and nil error")
				} else if tc.Result != nil {
					if link.Kind != tc.Result.Kind {
						diffs = append(diffs, fmt.Sprintf("link.kind: got %q want %q", link.Kind, tc.Result.Kind))
					}
					if link.Scheme != tc.Result.Scheme {
						diffs = append(diffs, fmt.Sprintf("link.scheme: got %q want %q", link.Scheme, tc.Result.Scheme))
					}
					wantURL := ""
					if tc.Result.URL != nil {
						wantURL = *tc.Result.URL
					}
					if link.URL != wantURL {
						diffs = append(diffs, fmt.Sprintf("link.url: got %q want %q", link.URL, wantURL))
					}
					if tc.Result.Proxy != nil {
						if link.Proxy == nil {
							diffs = append(diffs, "link.proxy: got nil want map")
						} else {
							diffs = append(diffs, diffStringSlice("proxy_keys", link.Proxy.Keys(), tc.Result.ProxyKeys)...)
							diffs = append(diffs, diffAny("proxy", link.Proxy.ToMap(), tc.Result.Proxy)...)
						}
					} else if link.Proxy != nil {
						diffs = append(diffs, "link.proxy: got non-nil want nil")
					}
				} else {
					diffs = append(diffs, "golden result missing")
				}
			}
			if len(diffs) > 0 {
				reportDiffs(t, diffs)
			} else {
				t.Logf("PASS %s", tc.Name)
			}
		})
	}
}

func TestGoldenParseLines(t *testing.T) {
	var cases []goldenLinesCase
	decodeGolden(t, "parse_lines_cases.json", &cases)
	if len(cases) == 0 {
		t.Fatal("parse_lines_cases.json is empty")
	}
	for _, tc := range cases {
		tc := tc
		t.Run(tc.Name, func(t *testing.T) {
			result := ParseText(tc.Text)
			diffs := []string{}
			if len(result.Proxies) != len(tc.Expect.Proxies) {
				diffs = append(diffs, fmt.Sprintf("proxies: length got %d want %d", len(result.Proxies), len(tc.Expect.Proxies)))
			}
			for i := 0; i < len(result.Proxies) && i < len(tc.Expect.Proxies); i++ {
				if i < len(tc.Expect.ProxyKeys) {
					diffs = append(diffs, diffStringSlice(fmt.Sprintf("proxy_keys[%d]", i), result.Proxies[i].Keys(), tc.Expect.ProxyKeys[i])...)
				}
				diffs = append(diffs, diffAny(fmt.Sprintf("proxies[%d]", i), result.Proxies[i].ToMap(), tc.Expect.Proxies[i])...)
			}
			diffs = append(diffs, diffStringSlice("subscriptions", result.Subscriptions, tc.Expect.Subscriptions)...)
			if len(result.Duplicates) != len(tc.Expect.Duplicates) {
				diffs = append(diffs, fmt.Sprintf("duplicates: length got %d want %d", len(result.Duplicates), len(tc.Expect.Duplicates)))
			}
			for i := 0; i < len(result.Duplicates) && i < len(tc.Expect.Duplicates); i++ {
				got := result.Duplicates[i]
				want := tc.Expect.Duplicates[i]
				if got.Key != want.Key {
					diffs = append(diffs, fmt.Sprintf("duplicates[%d].key: got %q want %q", i, got.Key, want.Key))
				}
				if got.Name != want.Name {
					diffs = append(diffs, fmt.Sprintf("duplicates[%d].name: got %q want %q", i, got.Name, want.Name))
				}
				if got.FirstLine != want.FirstLine {
					diffs = append(diffs, fmt.Sprintf("duplicates[%d].first_line: got %d want %d", i, got.FirstLine, want.FirstLine))
				}
				if got.Line != want.Line {
					diffs = append(diffs, fmt.Sprintf("duplicates[%d].line: got %d want %d", i, got.Line, want.Line))
				}
			}
			if len(result.Errors) != len(tc.Expect.Errors) {
				diffs = append(diffs, fmt.Sprintf("errors: length got %d want %d", len(result.Errors), len(tc.Expect.Errors)))
			}
			for i := 0; i < len(result.Errors) && i < len(tc.Expect.Errors); i++ {
				diffs = append(diffs, diffError(fmt.Sprintf("errors[%d]", i), result.Errors[i], tc.Expect.Errors[i])...)
			}
			if len(diffs) > 0 {
				reportDiffs(t, diffs)
			} else {
				t.Logf("PASS %s", tc.Name)
			}
		})
	}
}

// --- unit tests --------------------------------------------------------------

func TestConstantsMatchSevenProtocols(t *testing.T) {
	want := []string{"vmess", "vless", "ss", "ssr", "trojan", "hysteria2", "tuic"}
	if !reflect.DeepEqual(SupportedSchemes, want) {
		t.Fatalf("SupportedSchemes = %v want %v", SupportedSchemes, want)
	}
	if !reflect.DeepEqual(SubscriptionSchemes, []string{"http", "https"}) {
		t.Fatalf("SubscriptionSchemes = %v", SubscriptionSchemes)
	}
}

func TestB64ToTextForms(t *testing.T) {
	cases := []struct {
		token string
		want  string
		err   bool
	}{
		{"YWVzLTI1Ni1nY206RkFLRXNzUHcwMQ==", "aes-256-gcm:FAKEssPw01", false},
		{"YQ", "a", false},
		{"YQ==", "a", false},
		{"fn5-", "~~~", false},
		{"fn5+", "~~~", false},
		{"5Lit5paH", "中文", false},
		{"载荷", "", true},
		{"-_8", "", true},
	}
	for _, tc := range cases {
		got, err := b64ToText(tc.token)
		if tc.err {
			if err == nil {
				t.Errorf("b64ToText(%q) expected error, got %q", tc.token, got)
			}
			continue
		}
		if err != nil {
			t.Errorf("b64ToText(%q) unexpected error: %v", tc.token, err)
			continue
		}
		if got != tc.want {
			t.Errorf("b64ToText(%q) = %q want %q", tc.token, got, tc.want)
		}
	}
}

func TestQueryValueMatchesParseQs(t *testing.T) {
	got := queryValue("x=1&x=2&a=%2F%20b&b=&=z&q=a+b%2Bc")
	want := map[string]string{
		"x": "1",
		"a": "/ b",
		"b": "",
		"":  "z",
		"q": "a b+c",
	}
	if !reflect.DeepEqual(got, want) {
		t.Fatalf("queryValue = %#v want %#v", got, want)
	}
	if got := queryValue(""); len(got) != 0 {
		t.Fatalf("queryValue('') = %#v", got)
	}
}

func TestUniqueNameSuffixes(t *testing.T) {
	used := map[string]bool{}
	name1 := uniqueName("shared-name", used)
	used[name1] = true
	name2 := uniqueName("shared-name", used)
	used[name2] = true
	name3 := uniqueName("shared-name", used)
	if name1 != "shared-name" || name2 != "shared-name-2" || name3 != "shared-name-3" {
		t.Fatalf("unique names = %q, %q, %q", name1, name2, name3)
	}
}

func TestParseLineRejectionsAndMessages(t *testing.T) {
	for _, bad := range []string{"", "   ", "\n", "this line has no scheme at all", "example.com:443", "://missing-scheme"} {
		link, err := ParseLine(bad)
		if link != nil || err == nil {
			t.Errorf("ParseLine(%q) = (%v, %v), want error", bad, link, err)
			continue
		}
		if err.Kind != InvalidLink || err.IsUnsupported() {
			t.Errorf("ParseLine(%q) kind = %s, want InvalidLink", bad, err.Kind)
		}
		if err.Line != bad {
			t.Errorf("ParseLine(%q) error.line = %q", bad, err.Line)
		}
		if strings.TrimSpace(err.Error()) == "" {
			t.Errorf("ParseLine(%q) empty error message", bad)
		}
	}

	_, err := ParseLine("snell://FAKEsnellPw@snell.example.com:8388#snell-node")
	if err == nil {
		t.Fatal("snell should be UnsupportedScheme")
	}
	if err.Kind != UnsupportedScheme || !err.IsUnsupported() || err.IsInvalid() {
		t.Fatalf("snell kind = %s", err.Kind)
	}
	if err.Scheme != "snell" {
		t.Fatalf("snell scheme = %q", err.Scheme)
	}
	for _, proto := range SupportedSchemes {
		if !strings.Contains(err.Message, proto) {
			t.Errorf("unsupported message %q does not list %q", err.Message, proto)
		}
	}
	if !strings.Contains(err.Message, "snell") {
		t.Errorf("unsupported message %q does not name scheme", err.Message)
	}

	for _, bad := range []string{
		"vless://00000000-0000-4000-8000-000000000098@v.example.com:99999#bad-port",
		"vless://00000000-0000-4000-8000-000000000098@v.example.com:notaport#bad-port",
	} {
		_, err := ParseLine(bad)
		if err == nil || err.Kind != InvalidLink || err.Scheme != "vless" || err.Line != bad {
			t.Errorf("bad port %q -> %+v", bad, err)
		}
		if err != nil && strings.Contains(err.Message, bad) {
			t.Errorf("error message echoes full link: %q", err.Message)
		}
	}
}

func TestParseLineUppercaseSchemeAndSubscription(t *testing.T) {
	link, err := ParseLine("  HTTPS://sub.example.com/x?token=FAKETOKEN000000  ")
	if err != nil {
		t.Fatalf("uppercase subscription: %v", err)
	}
	if link.Kind != KindSubscription || link.Scheme != "https" {
		t.Fatalf("link = kind %q scheme %q", link.Kind, link.Scheme)
	}
	if link.URL != "HTTPS://sub.example.com/x?token=FAKETOKEN000000" {
		t.Fatalf("subscription url = %q", link.URL)
	}
	if link.Proxy != nil {
		t.Fatal("subscription link must have nil proxy")
	}
}

func TestVmessBadAidMessageMentionsAidOrInt(t *testing.T) {
	payload := map[string]any{
		"v": "2", "ps": "bad-vmess", "add": "bad-vmess.example.com", "port": "443",
		"id": "00000000-0000-4000-8000-000000000099", "aid": "abc", "scy": "auto", "net": "tcp",
	}
	raw, _ := json.Marshal(payload)
	line := "vmess://" + base64.RawURLEncoding.EncodeToString(raw)
	_, err := ParseLine(line)
	if err == nil || err.Kind != InvalidLink || err.Scheme != "vmess" || err.Line != line {
		t.Fatalf("bad aid -> %+v", err)
	}
	if !strings.Contains(err.Message, "aid") && !strings.Contains(err.Message, "int") && !strings.Contains(err.Message, "非法") {
		t.Fatalf("bad aid message = %q", err.Message)
	}
}

func TestParseLinesMalformedInputsDoNotPanic(t *testing.T) {
	inner := base64.RawURLEncoding.EncodeToString([]byte("pw"))
	ssrZero := "ssr://" + base64.RawURLEncoding.EncodeToString([]byte("h:0:origin:aes-256-cfb:plain:"+inner))
	malformed := []string{
		"vmess://",
		"vmess://====",
		"vmess://!!!!",
		"vmess://bm90LWpzb24=",
		"vmess://" + base64.RawURLEncoding.EncodeToString([]byte("[]")),
		"vless://",
		"vless://@",
		"vless://@:443",
		"vless://vless-broken.example.com",
		"vless://uuid@host:notaport",
		"vless://uuid@host:99999",
		"vless://[::1",
		"ss://",
		"ss://@host:8388",
		"ss://:@host:8388",
		"ss://ZmFrZQ@host:8388",
		"ss://!!!@host:8388",
		"ss://YWVzLTI1Ni1nY206RkFLRXNzUHcwMQ==@host:notaport",
		"ssr://",
		"ssr://!!!",
		"ssr://bm90LWFuLXNzci1saW5r",
		ssrZero,
		"trojan://",
		"trojan://@host:443",
		"trojan://pass@:443",
		"trojan://pass@host:badport",
		"hysteria2://",
		"hysteria2://@host:443",
		"hysteria2://pw@host:99999",
		"tuic://",
		"tuic://u@host:443",
		"tuic://u:p@host",
		"tuic://u:p@host:99999",
		"this line has no scheme",
		"example.com:443",
		"://missing-scheme",
		"socks5://x:y@h:1080#x",
	}
	if len(malformed) < 20 {
		t.Fatalf("malformed table too small: %d", len(malformed))
	}
	for i, line := range malformed {
		link, err := ParseLine(line)
		if err == nil || link != nil {
			t.Errorf("case %d %q: expected error, got link=%v err=%v", i, line, link, err)
		}
	}
	text := strings.Join(malformed, "\n")
	result := ParseText(text)
	if len(result.Proxies) != 0 {
		t.Errorf("malformed batch yielded %d proxies", len(result.Proxies))
	}
	if len(result.Errors) != len(malformed) {
		t.Errorf("malformed batch errors = %d want %d", len(result.Errors), len(malformed))
	}
	for i, line := range malformed {
		if i < len(result.Errors) {
			if result.Errors[i].Line != line {
				t.Errorf("error[%d].line = %q want %q", i, result.Errors[i].Line, line)
			}
		}
	}
}

func TestApplyTransportOnlyWritesWsOpts(t *testing.T) {
	wsPath := NewProxy()
	applyTransport(wsPath, "ws", "", "/only-path")
	opts, ok := wsPath.Get("ws-opts")
	if !ok {
		t.Fatal("ws with only path must produce ws-opts")
	}
	optsProxy := opts.(*Proxy)
	if keys := optsProxy.Keys(); !reflect.DeepEqual(keys, []string{"path"}) {
		t.Fatalf("path-only ws-opts keys = %v", keys)
	}

	wsHost := NewProxy()
	applyTransport(wsHost, "ws", "cdn.example.com", "")
	opts, _ = wsHost.Get("ws-opts")
	if keys := opts.(*Proxy).Keys(); !reflect.DeepEqual(keys, []string{"headers"}) {
		t.Fatalf("host-only ws-opts keys = %v", keys)
	}

	wsEmpty := NewProxy()
	applyTransport(wsEmpty, "ws", "", "")
	if wsEmpty.Has("ws-opts") {
		t.Fatal("ws without host/path must not produce ws-opts")
	}

	grpc := NewProxy()
	applyTransport(grpc, "grpc", "host.example.com", "/svc")
	if grpc.String("network") != "grpc" {
		t.Fatalf("network = %q", grpc.String("network"))
	}
	if grpc.Has("ws-opts") || grpc.Has("grpc-opts") || grpc.Has("h2-opts") {
		t.Fatalf("actual source only implements ws-opts; unexpected keys: %v", grpc.Keys())
	}
}

func TestParseTextCRLFMatchesLF(t *testing.T) {
	lines := []string{
		"# comment",
		"vmess://eyJ2IjoiMiIsInBzIjoidm1lc3Mtd3MtdGxzIiwiYWRkIjoidm1lc3Mtd3MuZXhhbXBsZS5jb20iLCJwb3J0IjoiNDQzIiwiaWQiOiIwMDAwMDAwMC0wMDAwLTQwMDAtODAwMC0wMDAwMDAwMDAwMDEiLCJhaWQiOiIwIiwic2N5IjoiYXV0byIsIm5ldCI6IndzIiwidHlwZSI6Im5vbmUiLCJob3N0IjoiY2RuLmV4YW1wbGUuY29tIiwicGF0aCI6Ii92bWVzcy13cy1wYXRoIiwidGxzIjoidGxzIiwic25pIjoic25pLmV4YW1wbGUuY29tIiwiYWxwbiI6ImgyLGh0dHAvMS4xIn0=",
		"",
		"trojan://FAKEtrojanPw01@trojan-a.example.com:443?sni=sni.example.com#trojan-a",
		"socks5://FAKEsocksUser:FAKEsocksPw@socks.example.com:1080#socks5-node",
	}
	lfText := strings.Join(lines, "\n") + "\n"
	crlfText := strings.Join(lines, "\r\n") + "\r\n"
	lf := ParseText(lfText)
	crlf := ParseText(crlfText)
	if len(lf.Proxies) != len(crlf.Proxies) || len(lf.Errors) != len(crlf.Errors) {
		t.Fatalf("lf proxies/errors %d/%d != crlf %d/%d", len(lf.Proxies), len(lf.Errors), len(crlf.Proxies), len(crlf.Errors))
	}
	for i := range lf.Proxies {
		if !reflect.DeepEqual(lf.Proxies[i].ToMap(), crlf.Proxies[i].ToMap()) {
			t.Errorf("proxy[%d] differs between LF and CRLF", i)
		}
	}
	for i := range lf.Errors {
		if lf.Errors[i].Line != crlf.Errors[i].Line || lf.Errors[i].Message != crlf.Errors[i].Message {
			t.Errorf("error[%d] differs between LF and CRLF", i)
		}
	}
}

func TestParseLinesLineNumbersCommentsAndSubscriptions(t *testing.T) {
	text := "# comment\n\n   \n" +
		"https://sub.example.com/a\n" +
		"https://sub.example.com/a\n" +
		"trojan://FAKEtrojanPw01@t.example.com:443#first\n" +
		"trojan://FAKEtrojanPw02@t.example.com:443#second\n" +
		"\"bad line\"\n"
	result := ParseText(text)
	if len(result.Subscriptions) != 1 || result.Subscriptions[0] != "https://sub.example.com/a" {
		t.Fatalf("subscriptions = %v", result.Subscriptions)
	}
	if len(result.Proxies) != 1 || result.Proxies[0].String("name") != "first" {
		t.Fatalf("proxies = %v", result.Proxies)
	}
	if len(result.Duplicates) != 1 {
		t.Fatalf("duplicates = %v", result.Duplicates)
	}
	dup := result.Duplicates[0]
	if dup.Key != "trojan:t.example.com:443" || dup.Name != "second" || dup.FirstLine != 6 || dup.Line != 7 {
		t.Fatalf("duplicate = %+v", dup)
	}
	if len(result.Errors) != 1 || result.Errors[0].Line != `"bad line"` {
		t.Fatalf("errors = %v", result.Errors)
	}
}

func TestParseResultDefaultsAreEmptyCollections(t *testing.T) {
	result := newParseResult()
	if result.Proxies == nil || result.Subscriptions == nil || result.Duplicates == nil || result.Errors == nil {
		t.Fatal("default collections must be non-nil")
	}
	if len(result.Proxies)+len(result.Subscriptions)+len(result.Duplicates)+len(result.Errors) != 0 {
		t.Fatal("default collections must be empty")
	}
}

func TestEmitYAMLRoundTripDeterministicAndReadable(t *testing.T) {
	text := strings.Join([]string{
		"trojan://FAKEtrojanPw01@trojan-a.example.com:443?sni=sni.example.com&alpn=h2%2Chttp%2F1.1#东京-节点①",
		"vless://00000000-0000-4000-8000-000000000011@vless-ws.example.com:443?encryption=none&security=tls&sni=sni.example.com&type=ws&host=cdn.example.com&path=%2Fvless-ws-path&alpn=h2%2Chttp%2F1.1#vless-ws-tls",
		"tuic://00000000-0000-4000-8000-000000000021:FAKEtuicPw01@tuic-a.example.com:443?sni=sni.example.com&alpn=h3&congestion_control=bbr&udp_relay_mode=native#tuic-a",
	}, "\n")
	result := ParseText(text)
	if len(result.Proxies) != 3 || len(result.Errors) != 0 {
		t.Fatalf("parse got %d proxies / %d errors", len(result.Proxies), len(result.Errors))
	}
	out := EmitYAML(result.Proxies)
	if !strings.HasPrefix(out, "proxies:") {
		t.Fatalf("YAML must start with proxies:, got %q", out[:40])
	}
	if !strings.Contains(out, "东京-节点①") {
		t.Fatal("Chinese node name must not be escaped")
	}
	if out != EmitYAML(result.Proxies) {
		t.Fatal("EmitYAML must be byte-deterministic")
	}
	if result.ToYAML() != out {
		t.Fatal("ParseResult.ToYAML must equal EmitYAML(result.Proxies)")
	}

	var doc map[string]any
	if err := yaml.Unmarshal([]byte(out), &doc); err != nil {
		t.Fatalf("unmarshal emitted YAML: %v", err)
	}
	proxiesAny, ok := doc["proxies"].([]any)
	if !ok {
		t.Fatalf("proxies key has type %T", doc["proxies"])
	}
	if len(proxiesAny) != len(result.Proxies) {
		t.Fatalf("roundtrip proxies length = %d want %d", len(proxiesAny), len(result.Proxies))
	}
	for i, item := range proxiesAny {
		diffs := diffAny(fmt.Sprintf("roundtrip.proxies[%d]", i), item, result.Proxies[i].ToMap())
		reportDiffs(t, diffs)
	}

	// Key order follows Proxy insertion order.
	posName := strings.Index(out, "name:")
	posType := strings.Index(out, "type:")
	posServer := strings.Index(out, "server:")
	posPort := strings.Index(out, "port:")
	posPassword := strings.Index(out, "password:")
	if !(posName >= 0 && posName < posType && posType < posServer && posServer < posPort && posPort < posPassword) {
		t.Fatalf("proxy key order not preserved: name=%d type=%d server=%d port=%d password=%d",
			posName, posType, posServer, posPort, posPassword)
	}
	posWsOpts := strings.Index(out, "ws-opts:")
	posPath := strings.Index(out, "path:")
	posHeaders := strings.Index(out, "headers:")
	if !(0 <= posWsOpts && posWsOpts < posPath && posPath < posHeaders) {
		t.Fatalf("ws-opts key order not preserved: ws-opts=%d path=%d headers=%d", posWsOpts, posPath, posHeaders)
	}
}

func TestEmitYAMLEmptyList(t *testing.T) {
	out := EmitYAML([]*Proxy{})
	if !strings.HasPrefix(out, "proxies:") {
		t.Fatalf("empty YAML = %q", out)
	}
	if out != EmitYAML(nil) {
		t.Fatal("empty and nil slices must emit identically")
	}
	var doc map[string]any
	if err := yaml.Unmarshal([]byte(out), &doc); err != nil {
		t.Fatalf("unmarshal: %v", err)
	}
	proxies, ok := doc["proxies"].([]any)
	if !ok || len(proxies) != 0 {
		t.Fatalf("expected empty proxies list, got %#v", doc)
	}
}
