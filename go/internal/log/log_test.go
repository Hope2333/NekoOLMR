package log

import (
	"io"
	"log/slog"
	"os"
	"path/filepath"
	"regexp"
	"strings"
	"testing"
	"time"
)

const (
	sentinel     = "S3NT1NEL9f2a"
	tokenSecret  = "TOKENSECRET9f2a"
	passSecret   = "PASSSECRET9f2a"
	uuidSecret   = "UUIDSECRET9f2a"
	bodySecret   = "BODYSECRET9f2a"
	extraSecret  = "EXTRASECRET9f2a"
	vmessPayload = "Vm0wd2QyUXlVWGxWV0d4V1YwZDRWMVl3WkRSV01WbDNXa1JTVjAxV2JETlhhMUpUVjBaS2RHVkdXbFpOCg=="
	hex64        = "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef"
	longBase64   = "QUJDREVGR0hJSktMTU5PUFFSU1RVVldYWVphYmNkZWZnaGlqa2xtbm9wcXJzdHV2d3h5ejAxMjM0NTY3ODk="
	nodeAlias    = "hk-01"
	hostPort     = "203.0.113.7:443"
	loopbackPort = "127.0.0.1:7890"
)

var alnum39 = strings.Repeat("Zx9", 13)

var formatRe = regexp.MustCompile(`^\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}:\d{2}(?:[,.]\d{1,6})?\s+(?:DEBUG|INFO|WARNING|ERROR|CRITICAL)\s+\[([^\]]+)\]\s+\S`)

func withFakeHome(t *testing.T) string {
	t.Helper()
	home := t.TempDir()
	t.Setenv("HOME", home)
	ResetForTest()
	t.Cleanup(ResetForTest)
	return home
}

func logPath() string {
	return filepath.Join(os.Getenv("HOME"), ".local", "share", "neko-olmr", "net", "logs", LogFilename)
}

func readLog(t *testing.T) string {
	t.Helper()
	data, err := os.ReadFile(logPath())
	if err != nil {
		t.Fatalf("log file missing: %v", err)
	}
	return string(data)
}

func cfg(overrides map[string]any) map[string]any {
	section := defaultLoggingSection()
	for k, v := range overrides {
		section[k] = v
	}
	return map[string]any{"logging": section}
}

func TestModuleConstants(t *testing.T) {
	if LogFormat != "%(asctime)s %(levelname)s [%(name)s] %(message)s" {
		t.Fatalf("unexpected format %q", LogFormat)
	}
	if Redacted != "[REDACTED]" {
		t.Fatalf("unexpected redacted marker %q", Redacted)
	}
	if LogFilename != "nekorouter.log" {
		t.Fatalf("unexpected filename %q", LogFilename)
	}
	if strings.Join(ComponentNames, ",") != "netd,gateway,forward,health,tui,store" {
		t.Fatalf("unexpected components %v", ComponentNames)
	}
	if len(ExtraWhitelist) != 10 || len(ForbiddenKeys) != 11 {
		t.Fatalf("unexpected whitelist/forbidden sizes: %d/%d", len(ExtraWhitelist), len(ForbiddenKeys))
	}
}

func TestGetLoggerReturnsComponentLogger(t *testing.T) {
	for _, name := range ComponentNames {
		logger, err := GetLogger(name)
		if err != nil {
			t.Fatalf("GetLogger(%q): %v", name, err)
		}
		if logger == nil {
			t.Fatalf("nil logger for %q", name)
		}
	}
	a, _ := GetLogger("netd")
	b, _ := GetLogger("netd")
	c, _ := GetLogger("gateway")
	if a != b || a == c {
		t.Fatalf("logger identity mismatch")
	}
}

func TestGetLoggerRejectsUnknownComponent(t *testing.T) {
	for _, bad := range []string{"", "unknown", "NETD", "netd.sub", "nekorouter"} {
		_, err := GetLogger(bad)
		if err == nil {
			t.Fatalf("expected error for %q", bad)
		}
		if !strings.Contains(err.Error(), bad) {
			t.Fatalf("error %q does not contain %q", err.Error(), bad)
		}
	}
}

func TestSanitizeLine(t *testing.T) {
	cases := []struct {
		name string
		raw  string
		want []string // substrings that must be absent
		keep string   // substring that must remain
	}{
		{"query token", "GET /providers?token=" + tokenSecret + " HTTP/1.1", []string{tokenSecret}, "token="},
		{"query mid token", "GET /a?x=1&token=" + tokenSecret + "&y=2", []string{tokenSecret}, "token="},
		{"query password", "GET /a?password=" + passSecret, []string{passSecret}, "password="},
		{"query secret", "GET /a?secret=" + passSecret, []string{passSecret}, "secret="},
		{"query uuid", "GET /a?uuid=" + uuidSecret, []string{uuidSecret}, "uuid="},
		{"plain password", "upstream password=" + passSecret + " retry=2", []string{passSecret}, "password="},
		{"plain secret", "upstream secret=" + passSecret, []string{passSecret}, "secret="},
		{"plain uuid", "node uuid=" + uuidSecret, []string{uuidSecret}, "uuid="},
		{"json password", `{"password": "` + passSecret + `"}`, []string{passSecret}, `"password":`},
		{"json uuid", `{"uuid": "` + uuidSecret + `", "server": "203.0.113.7"}`, []string{uuidSecret}, "203.0.113.7"},
		{"bearer", "Authorization: Bearer " + tokenSecret, []string{tokenSecret}, "Authorization="},
		{"url chat", "https://api.example.com/v1/chat/completions", []string{"https://", "example.com"}, Redacted},
		{"url http", "http://203.0.113.7:8080/status", []string{"http://"}, Redacted},
		{"url creds", "GET https://user:pw@example.com/path/x HTTP/1.1", []string{"https://", "example.com"}, "GET "},
		{"url subscribe", "subscribe https://sub.example.com/link?token=abc", []string{"https://", "example.com"}, Redacted},
		{"vmess link", "vmess://" + vmessPayload, []string{"vmess://", vmessPayload}, Redacted},
		{"payload", "import payload " + vmessPayload, []string{vmessPayload}, Redacted},
		{"json data", `{"data": "` + vmessPayload + `"}`, []string{vmessPayload}, Redacted},
		{"hex secret", "controller secret " + hex64 + " end", []string{hex64}, Redacted},
		{"long base64", "payload " + longBase64 + " done", []string{longBase64}, Redacted},
	}
	for _, tc := range cases {
		out := SanitizeLine(tc.raw)
		for _, secret := range tc.want {
			if strings.Contains(out, secret) {
				t.Errorf("%s: secret %q leaked in %q", tc.name, secret, out)
			}
		}
		if !strings.Contains(out, tc.keep) {
			t.Errorf("%s: expected %q in %q", tc.name, tc.keep, out)
		}
	}
}

func TestSanitizeLineKeepsHostPortAndAlias(t *testing.T) {
	raw := "mihomo started listener " + loopbackPort + " bind-address 127.0.0.1 " +
		"node " + nodeAlias + " peer " + hostPort + " match Match using DIRECT latency=0.42"
	if got := SanitizeLine(raw); got != raw {
		t.Fatalf("benign line changed: %q", got)
	}
}

func TestSanitizeLineKeeps39CharAlnum(t *testing.T) {
	if len(alnum39) != 39 {
		t.Fatalf("fixture length = %d", len(alnum39))
	}
	raw := "payload " + alnum39 + " done"
	if got := SanitizeLine(raw); got != raw {
		t.Fatalf("39-char alnum was redacted: %q", got)
	}
}

func TestSanitizeLineBenignMihomoLineUnchanged(t *testing.T) {
	raw := "[TCP] 203.0.113.7:54321 --> example.com:443 match Match using DIRECT"
	if got := SanitizeLine(raw); got != raw {
		t.Fatalf("benign mihomo line changed: %q", got)
	}
}

func TestSanitizeLineIdempotent(t *testing.T) {
	for _, raw := range []string{
		"GET /a?token=" + tokenSecret,
		"vmess://" + vmessPayload,
		"plain info line",
		Redacted,
	} {
		once := SanitizeLine(raw)
		if SanitizeLine(once) != once {
			t.Fatalf("not idempotent: %q -> %q -> %q", raw, once, SanitizeLine(once))
		}
	}
}

func TestSanitizeLineNodeLinks(t *testing.T) {
	links := []struct{ scheme, link string }{
		{"vmess", "vmess://eyJ2IjoiMiIsInBzIjoiZmFrZSJ9"},
		{"vless", "vless://0f3a1b2c-3d4e-5f60-7182-93a4b5c6d7e8@203.0.113.7:443?type=ws"},
		{"ss", "ss://YWVzLTI1Ni1jZmI6RkFLRVBBU1M=@203.0.113.7:8388"},
		{"ssr", "ssr://" + strings.Repeat("aB3-_", 12)},
		{"trojan", "trojan://FAKEPASS9f2a@203.0.113.7:443#hk-01"},
		{"hysteria2", "hysteria2://FAKEPASS9f2a@203.0.113.7:443"},
		{"tuic", "tuic://0f3a1b2c-3d4e-5f60-7182-93a4b5c6d7e8:FAKEPASS9f2a@203.0.113.7:443"},
	}
	for _, tc := range links {
		raw := "import " + tc.link + " done"
		out := SanitizeLine(raw)
		if strings.Contains(out, tc.scheme+"://") {
			t.Errorf("%s link not redacted: %q", tc.scheme, out)
		}
		if strings.Contains(out, strings.SplitN(tc.link, "://", 2)[1]) {
			t.Errorf("%s payload remains: %q", tc.scheme, out)
		}
		if !strings.HasPrefix(out, "import ") || !strings.HasSuffix(out, " done") {
			t.Errorf("surrounding text lost: %q", out)
		}
		if SanitizeLine(out) != out {
			t.Errorf("node link redaction not idempotent: %q", out)
		}
	}
}

func TestSanitizeLineSchemeRuleDoesNotTouchBenign(t *testing.T) {
	for _, raw := range []string{
		"127.0.0.1:7890",
		"203.0.113.7:443",
		"hk-01",
		"[TCP] dial DIRECT www.gstatic.com:443 match Match",
		"type=ss match Match using DIRECT",
		"address://127.0.0.1:7890",
	} {
		if got := SanitizeLine(raw); got != raw {
			t.Errorf("benign text changed: %q -> %q", raw, got)
		}
	}
}

func TestInitLoggingCreatesFileSinkWithFormat(t *testing.T) {
	withFakeHome(t)
	if _, err := os.Stat(filepath.Dir(logPath())); !os.IsNotExist(err) {
		t.Fatalf("logs dir should not exist before init")
	}
	if err := InitLogging(cfg(nil), false); err != nil {
		t.Fatalf("InitLogging: %v", err)
	}
	logger, _ := GetLogger("netd")
	logger.Info("listener ready " + sentinel)
	text := readLog(t)
	lines := linesWith(text, sentinel)
	if len(lines) != 1 {
		t.Fatalf("expected 1 line, got %d: %q", len(lines), text)
	}
	m := formatRe.FindStringSubmatch(lines[0])
	if m == nil || m[1] != "netd" || !strings.Contains(lines[0], " INFO ") {
		t.Fatalf("bad line format: %q", lines[0])
	}
}

func linesWith(text, needle string) []string {
	var out []string
	for _, line := range strings.Split(text, "\n") {
		if strings.Contains(line, needle) {
			out = append(out, line)
		}
	}
	return out
}

func captureStderr(t *testing.T, fn func()) string {
	t.Helper()
	old := os.Stderr
	r, w, err := os.Pipe()
	if err != nil {
		t.Fatal(err)
	}
	os.Stderr = w
	fn()
	_ = w.Close()
	os.Stderr = old
	data, _ := io.ReadAll(r)
	_ = r.Close()
	return string(data)
}

func TestInitLoggingConsoleSinkGoesToStderr(t *testing.T) {
	withFakeHome(t)
	var stderr string
	stderr = captureStderr(t, func() {
		if err := InitLogging(cfg(nil), false); err != nil {
			t.Fatalf("InitLogging: %v", err)
		}
		logger, _ := GetLogger("gateway")
		logger.Warn("console sink " + sentinel)
	})
	lines := linesWith(stderr, sentinel)
	if len(lines) != 1 {
		t.Fatalf("expected 1 stderr line, got %d: %q", len(lines), stderr)
	}
	m := formatRe.FindStringSubmatch(lines[0])
	if m == nil || m[1] != "gateway" {
		t.Fatalf("bad stderr format: %q", lines[0])
	}
}

func TestInitLoggingConsoleDisabledWritesNoStderr(t *testing.T) {
	withFakeHome(t)
	var stderr string
	stderr = captureStderr(t, func() {
		if err := InitLogging(cfg(map[string]any{"console": false}), false); err != nil {
			t.Fatal(err)
		}
		logger, _ := GetLogger("netd")
		logger.Info("silent console " + sentinel)
	})
	if strings.Contains(stderr, sentinel) {
		t.Fatalf("sentinel leaked to stderr: %q", stderr)
	}
	if len(linesWith(readLog(t), sentinel)) != 1 {
		t.Fatalf("file sink not working")
	}
}

func TestInitLoggingFileDisabledCreatesNoFile(t *testing.T) {
	withFakeHome(t)
	var stderr string
	stderr = captureStderr(t, func() {
		if err := InitLogging(cfg(map[string]any{"file": false}), false); err != nil {
			t.Fatal(err)
		}
		logger, _ := GetLogger("netd")
		logger.Info("no file sink " + sentinel)
	})
	if _, err := os.Stat(logPath()); !os.IsNotExist(err) {
		t.Fatalf("log file created despite file=false")
	}
	if len(linesWith(stderr, sentinel)) != 1 {
		t.Fatalf("console sink missing: %q", stderr)
	}
}

func TestInitLoggingConfiguresAllComponents(t *testing.T) {
	withFakeHome(t)
	if err := InitLogging(cfg(nil), false); err != nil {
		t.Fatal(err)
	}
	for _, name := range ComponentNames {
		logger, _ := GetLogger(name)
		logger.Info("component " + name + " " + sentinel)
	}
	text := readLog(t)
	for _, name := range ComponentNames {
		lines := linesWith(text, "component "+name+" "+sentinel)
		if len(lines) != 1 {
			t.Fatalf("component %s: got %d lines", name, len(lines))
		}
		m := formatRe.FindStringSubmatch(lines[0])
		if m == nil || m[1] != name {
			t.Fatalf("bad format for %s: %q", name, lines[0])
		}
	}
}

func TestInitLoggingHonoursLevel(t *testing.T) {
	withFakeHome(t)
	if err := InitLogging(cfg(map[string]any{"level": "WARNING"}), false); err != nil {
		t.Fatal(err)
	}
	logger, _ := GetLogger("netd")
	logger.Debug("debug " + sentinel)
	logger.Info("info " + sentinel)
	logger.Warn("warning " + sentinel)
	lines := linesWith(readLog(t), sentinel)
	if len(lines) != 1 || !strings.Contains(lines[0], " WARNING ") {
		t.Fatalf("unexpected lines: %v", lines)
	}
}

func TestInitLoggingVerbosePersistsDebug(t *testing.T) {
	withFakeHome(t)
	if err := InitLogging(cfg(nil), true); err != nil {
		t.Fatal(err)
	}
	logger, _ := GetLogger("forward")
	logger.Debug("debug detail " + sentinel)
	lines := linesWith(readLog(t), sentinel)
	if len(lines) != 1 || !strings.Contains(lines[0], " DEBUG ") {
		t.Fatalf("unexpected lines: %v", lines)
	}
}

func TestInitLoggingFileUTF8(t *testing.T) {
	withFakeHome(t)
	if err := InitLogging(cfg(nil), false); err != nil {
		t.Fatal(err)
	}
	logger, _ := GetLogger("tui")
	logger.Info("中文日志 " + sentinel)
	if !strings.Contains(readLog(t), "中文日志") {
		t.Fatalf("utf-8 message lost")
	}
}

func TestInitLoggingRotation(t *testing.T) {
	withFakeHome(t)
	if err := InitLogging(cfg(map[string]any{"max_bytes": 1024, "backups": 3}), false); err != nil {
		t.Fatal(err)
	}
	logger, _ := GetLogger("netd")
	word := "rotate9f2a"
	filler := strings.Repeat(word+" ", 25)
	for i := 0; i < 40; i++ {
		logger.Info(filler + " " + itoa(i))
	}
	main := logPath()
	if _, err := os.Stat(main); err != nil {
		t.Fatalf("main log missing: %v", err)
	}
	backup1 := main + ".1"
	info, err := os.Stat(backup1)
	if err != nil || info.Size() == 0 {
		t.Fatalf("backup not created: %v", err)
	}
	if _, err := os.Stat(main + ".4"); err == nil {
		t.Fatalf("backups > 3 created")
	}
	data, _ := os.ReadFile(main)
	if !strings.Contains(string(data), word) {
		t.Fatalf("rotated main file unreadable")
	}
}

func itoa(i int) string {
	if i == 0 {
		return "0"
	}
	var digits []byte
	for i > 0 {
		digits = append([]byte{byte('0' + i%10)}, digits...)
		i /= 10
	}
	return string(digits)
}

func TestRedactionFilterSetsForbiddenExtraToMarker(t *testing.T) {
	for _, key := range ForbiddenKeys {
		rec := &Record{Message: "payload", Extras: map[string]any{key: extraSecret}}
		if !(RedactionFilter{}).FilterRecord(rec) {
			t.Fatalf("filter dropped record for %s", key)
		}
		if rec.Extras[key] != Redacted {
			t.Fatalf("extra %s not redacted: %v", key, rec.Extras[key])
		}
	}
}

func TestForbiddenExtraNeverReachesFile(t *testing.T) {
	withFakeHome(t)
	if err := InitLogging(cfg(nil), false); err != nil {
		t.Fatal(err)
	}
	for _, key := range ForbiddenKeys {
		logger, _ := GetLogger("gateway")
		logger.Info("request", key, extraSecret)
	}
	logger, _ := GetLogger("forward")
	logger.Info("chat request", "messages", []map[string]any{{"role": "user", "content": bodySecret}})
	text := readLog(t)
	if strings.Contains(text, extraSecret) || strings.Contains(text, bodySecret) {
		t.Fatalf("forbidden extra leaked: %q", text)
	}
	if !strings.Contains(text, "chat request") {
		t.Fatalf("message missing")
	}
}

func TestWhitelistedExtraRenderedOnce(t *testing.T) {
	withFakeHome(t)
	if err := InitLogging(cfg(nil), false); err != nil {
		t.Fatal(err)
	}
	logger, _ := GetLogger("gateway")
	for _, key := range ExtraWhitelist {
		value := key + "_value"
		if key == "status" {
			value = "200"
		}
		if key == "latency" {
			value = "0.42"
		}
		if key == "attempt" {
			value = "1"
		}
		logger.Info("meta line", key, value)
	}
	text := readLog(t)
	for _, key := range ExtraWhitelist {
		value := key + "_value"
		if key == "status" {
			value = "200"
		}
		if key == "latency" {
			value = "0.42"
		}
		if key == "attempt" {
			value = "1"
		}
		lines := linesWith(text, key+"="+value)
		if len(lines) != 1 {
			t.Fatalf("extra %s=%s rendered %d times", key, value, len(lines))
		}
	}
}

func TestRedactionFilterScrubsMessageCredentialsAndBase64(t *testing.T) {
	withFakeHome(t)
	if err := InitLogging(cfg(nil), false); err != nil {
		t.Fatal(err)
	}
	logger, _ := GetLogger("netd")
	logger.Info("provider refresh token=" + tokenSecret + " url=https://sub.example.com/link?token=" + tokenSecret + " payload=vmess://" + vmessPayload)
	text := readLog(t)
	if strings.Contains(text, tokenSecret) || strings.Contains(text, vmessPayload) || strings.Contains(text, "example.com") {
		t.Fatalf("credentials leaked: %q", text)
	}
	if !strings.Contains(text, Redacted) {
		t.Fatalf("marker missing")
	}
}

func TestRedactionFilterScrubsBodyForms(t *testing.T) {
	withFakeHome(t)
	if err := InitLogging(cfg(nil), false); err != nil {
		t.Fatal(err)
	}
	bodies := []string{
		`{"model":"big-pickle","messages":[{"role":"user","content":"` + bodySecret + `"}]}`,
		`{"content":"` + bodySecret + `"}`,
		`{"input":"` + bodySecret + `"}`,
		`{"output":"` + bodySecret + `"}`,
		`{"prompt":"` + bodySecret + `"}`,
		`{"body":"` + bodySecret + `"}`,
	}
	logger, _ := GetLogger("gateway")
	for _, body := range bodies {
		logger.Info("upstream body " + body)
	}
	text := readLog(t)
	if strings.Contains(text, bodySecret) {
		t.Fatalf("body leaked: %q", text)
	}
}

func TestInitLoggingIdempotent(t *testing.T) {
	withFakeHome(t)
	if err := InitLogging(cfg(nil), false); err != nil {
		t.Fatal(err)
	}
	if err := InitLogging(cfg(nil), false); err != nil {
		t.Fatal(err)
	}
	logger, _ := GetLogger("netd")
	logger.Info("idempotent " + sentinel)
	if n := strings.Count(readLog(t), sentinel); n != 1 {
		t.Fatalf("expected 1 occurrence, got %d", n)
	}
}

func TestRedactingFormatterFormat(t *testing.T) {
	rec := &Record{
		Time:    time.Date(2026, 1, 2, 3, 4, 5, 6000000, time.UTC),
		Level:   "INFO",
		Name:    "netd",
		Message: "token=" + tokenSecret,
		Extras:  map[string]any{"node": nodeAlias, "password": passSecret, "ignored": "x"},
	}
	line := RedactingFormatter{}.Format(rec)
	if strings.Contains(line, tokenSecret) || strings.Contains(line, passSecret) {
		t.Fatalf("secret leaked in formatted line: %q", line)
	}
	if !strings.Contains(line, "node="+nodeAlias) || strings.Contains(line, "ignored=") {
		t.Fatalf("extra rendering wrong: %q", line)
	}
	if !formatRe.MatchString(line) {
		t.Fatalf("line format mismatch: %q", line)
	}
	_ = slog.LevelInfo
}
