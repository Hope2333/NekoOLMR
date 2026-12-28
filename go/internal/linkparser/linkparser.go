// Package linkparser is the Go port of net/linkparser.py: parse the 7 proxy
// share-link protocols (vmess / vless / ss / ssr / trojan / hysteria2 / tuic)
// into mihomo `proxies` dictionaries, collect http(s) subscription URLs, skip
// duplicate nodes and render the `proxies:` YAML section.
//
// Field mappings are kept identical to the Python module (sources and
// negative assertions live in net/linkparser.py):
//   - vmess / vless TLS SNI maps to mihomo `servername` (never `sni`);
//   - trojan TLS SNI maps to mihomo `sni` (never `servername`);
//   - hysteria2 URI `insecure=1` maps to mihomo `skip-cert-verify: true`;
//   - emulation is offline and pure: no network, no env, no disk access.
//
// The module currently implements only the fields net/linkparser.py implements;
// `_apply_transport` writes `network` and (for ws only) `ws-opts`.
package linkparser

import (
	"bytes"
	"encoding/base64"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"regexp"
	"strconv"
	"strings"
	"unicode/utf8"

	"gopkg.in/yaml.v3"
)

// --- Constants --------------------------------------------------------------

// SupportedSchemes are the 7 proxy link protocols parsed as proxies.
var SupportedSchemes = []string{"vmess", "vless", "ss", "ssr", "trojan", "hysteria2", "tuic"}

// SubscriptionSchemes are the schemes classified as subscription URLs.
var SubscriptionSchemes = []string{"http", "https"}

const (
	hysteria2DefaultPort = 443
	KindProxy            = "proxy"
	KindSubscription     = "subscription"
)

var ssPluginAliases = map[string]string{
	"obfs-local":  "obfs",
	"simple-obfs": "obfs",
}

var ssrBodyRE = regexp.MustCompile(`^(\S+):(\d+?):(\S+?):(\S+?):(\S+?):(\S+)$`)

var schemeRE = regexp.MustCompile(`^[A-Za-z][A-Za-z0-9+.\-]*$`)

// --- Errors -----------------------------------------------------------------

// ErrorKind distinguishes unsupported schemes from malformed links.
type ErrorKind string

const (
	UnsupportedScheme ErrorKind = "unsupported_scheme"
	InvalidLink       ErrorKind = "invalid_link"
)

// LinkParseError mirrors net/linkparser.py LinkParseError (and its subclasses
// UnsupportedScheme / InvalidLink) through the Kind field.
type LinkParseError struct {
	Kind    ErrorKind
	Message string
	Scheme  string
	Line    string
}

func (e *LinkParseError) Error() string { return e.Message }

func (e *LinkParseError) IsUnsupported() bool { return e.Kind == UnsupportedScheme }

func (e *LinkParseError) IsInvalid() bool { return e.Kind == InvalidLink }

func invalidLink(message, scheme, line string) *LinkParseError {
	return &LinkParseError{Kind: InvalidLink, Message: message, Scheme: scheme, Line: line}
}

func unsupportedScheme(message, scheme, line string) *LinkParseError {
	return &LinkParseError{Kind: UnsupportedScheme, Message: message, Scheme: scheme, Line: line}
}

var errBase64Decode = errors.New("base64 载荷无法解码为文本")

// --- Ordered Proxy ----------------------------------------------------------

// Proxy is an insertion-ordered string-keyed mapping: it preserves the field
// order of the Python dict so EmitYAML matches sort_keys=False.
type Proxy struct {
	keys []string
	vals map[string]any
}

// NewProxy creates an empty ordered proxy.
func NewProxy() *Proxy { return &Proxy{vals: make(map[string]any)} }

// Set inserts or updates a key, preserving the first insertion position.
func (p *Proxy) Set(key string, value any) {
	if p.vals == nil {
		p.vals = make(map[string]any)
	}
	if _, exists := p.vals[key]; !exists {
		p.keys = append(p.keys, key)
	}
	p.vals[key] = value
}

// Get returns the value for key.
func (p *Proxy) Get(key string) (any, bool) {
	v, ok := p.vals[key]
	return v, ok
}

// Has reports whether key exists.
func (p *Proxy) Has(key string) bool {
	_, ok := p.vals[key]
	return ok
}

// Keys returns the keys in insertion order.
func (p *Proxy) Keys() []string {
	out := make([]string, len(p.keys))
	copy(out, p.keys)
	return out
}

// Clone returns a shallow copy preserving key order.
func (p *Proxy) Clone() *Proxy {
	c := &Proxy{keys: make([]string, len(p.keys)), vals: make(map[string]any, len(p.vals))}
	copy(c.keys, p.keys)
	for k, v := range p.vals {
		c.vals[k] = v
	}
	return c
}

// String returns the value at key as a string ("" when absent).
func (p *Proxy) String(key string) string {
	v, ok := p.Get(key)
	if !ok {
		return ""
	}
	return pyStr(v)
}

// ToMap converts the ordered proxy recursively into plain maps/slices.
func (p *Proxy) ToMap() map[string]any {
	out := make(map[string]any, len(p.keys))
	for _, k := range p.keys {
		out[k] = plainValue(p.vals[k])
	}
	return out
}

func plainValue(v any) any {
	switch t := v.(type) {
	case *Proxy:
		return t.ToMap()
	case []string:
		out := make([]any, len(t))
		for i, item := range t {
			out[i] = item
		}
		return out
	case []any:
		out := make([]any, len(t))
		for i, item := range t {
			out[i] = plainValue(item)
		}
		return out
	default:
		return v
	}
}

// --- Result types -----------------------------------------------------------

// Link is the result of ParseLine: either a proxy or a subscription URL.
type Link struct {
	Kind   string
	Proxy  *Proxy
	URL    string
	Scheme string
}

// DuplicateEvent records a skipped duplicate node.
type DuplicateEvent struct {
	Key       string
	Name      string
	FirstLine int
	Line      int
}

// ParseResult is the batch result of ParseLines / ParseText.
type ParseResult struct {
	Proxies       []*Proxy
	Subscriptions []string
	Duplicates    []DuplicateEvent
	Errors        []*LinkParseError
}

// ToYAML renders the parsed proxies with EmitYAML.
func (r *ParseResult) ToYAML() string { return EmitYAML(r.Proxies) }

func newParseResult() *ParseResult {
	return &ParseResult{
		Proxies:       []*Proxy{},
		Subscriptions: []string{},
		Duplicates:    []DuplicateEvent{},
		Errors:        []*LinkParseError{},
	}
}

// --- Generic helpers --------------------------------------------------------

func pyStr(v any) string {
	switch t := v.(type) {
	case nil:
		return ""
	case string:
		return t
	case json.Number:
		return t.String()
	case bool:
		if t {
			return "True"
		}
		return "False"
	case float64:
		return strconv.FormatFloat(t, 'g', -1, 64)
	case int:
		return strconv.Itoa(t)
	case int64:
		return strconv.FormatInt(t, 10)
	default:
		return fmt.Sprint(t)
	}
}

func pyFalsy(v any) bool {
	switch t := v.(type) {
	case nil:
		return true
	case bool:
		return !t
	case string:
		return t == ""
	case json.Number:
		s := t.String()
		if strings.ContainsAny(s, ".eE") {
			f, err := strconv.ParseFloat(s, 64)
			return err == nil && f == 0
		}
		n, err := strconv.ParseInt(s, 10, 64)
		return err == nil && n == 0
	case float64:
		return t == 0
	case int:
		return t == 0
	case int64:
		return t == 0
	}
	return false
}

func pyInt(s string) (int, error) {
	trimmed := strings.TrimSpace(s)
	n, err := strconv.Atoi(trimmed)
	if err != nil {
		return 0, fmt.Errorf("invalid literal for int() with base 10: '%s'", s)
	}
	return n, nil
}

func isDigits(s string) bool {
	if s == "" {
		return false
	}
	for i := 0; i < len(s); i++ {
		if s[i] < '0' || s[i] > '9' {
			return false
		}
	}
	return true
}

// b64ToText decodes URL-safe or standard base64 (padding optional) to UTF-8,
// tolerating stray characters like Python's non-validating b64decode.
func b64ToText(token string) (string, error) {
	for _, r := range token {
		if r > 127 {
			return "", errBase64Decode
		}
	}
	var filtered strings.Builder
	for i := 0; i < len(token); i++ {
		c := token[i]
		switch {
		case c == '-':
			filtered.WriteByte('+')
		case c == '_':
			filtered.WriteByte('/')
		case c >= 'A' && c <= 'Z', c >= 'a' && c <= 'z', c >= '0' && c <= '9', c == '+', c == '/', c == '=':
			filtered.WriteByte(c)
		}
	}
	s := filtered.String()
	if rem := len(s) % 4; rem != 0 {
		s += strings.Repeat("=", 4-rem)
	}
	raw, err := base64.StdEncoding.DecodeString(s)
	if err != nil {
		return "", errBase64Decode
	}
	if !utf8.Valid(raw) {
		return "", errBase64Decode
	}
	return string(raw), nil
}

func isHex(c byte) bool {
	return (c >= '0' && c <= '9') || (c >= 'a' && c <= 'f') || (c >= 'A' && c <= 'F')
}

func hexVal(c byte) byte {
	switch {
	case c >= '0' && c <= '9':
		return c - '0'
	case c >= 'a' && c <= 'f':
		return c - 'a' + 10
	default:
		return c - 'A' + 10
	}
}

// pyUnquote mimics urllib.parse.unquote(errors="replace"): decodes valid %XX
// sequences, leaves malformed sequences literal and replaces invalid UTF-8.
func pyUnquote(s string) string {
	if !strings.Contains(s, "%") {
		return s
	}
	var buf []byte
	for i := 0; i < len(s); i++ {
		if s[i] == '%' && i+2 < len(s) && isHex(s[i+1]) && isHex(s[i+2]) {
			buf = append(buf, hexVal(s[i+1])<<4|hexVal(s[i+2]))
			i += 2
		} else {
			buf = append(buf, s[i])
		}
	}
	return strings.ToValidUTF8(string(buf), "\uFFFD")
}

func pyUnquotePlus(s string) string {
	if strings.Contains(s, "+") {
		s = strings.ReplaceAll(s, "+", " ")
	}
	return pyUnquote(s)
}

// queryValue parses query text into key -> first value, matching
// `{k: v[0] for k,v in parse_qs(raw, keep_blank_values=True).items()}`.
func queryValue(raw string) map[string]string {
	out := map[string]string{}
	if raw == "" {
		return out
	}
	for _, pair := range strings.Split(raw, "&") {
		if pair == "" {
			continue
		}
		key, value, _ := strings.Cut(pair, "=")
		decodedKey := pyUnquotePlus(key)
		decodedValue := pyUnquotePlus(value)
		if _, exists := out[decodedKey]; !exists {
			out[decodedKey] = decodedValue
		}
	}
	return out
}

func splitAlpn(value string) []string {
	parts := strings.Split(value, ",")
	out := make([]string, 0, len(parts))
	for _, part := range parts {
		trimmed := strings.TrimSpace(part)
		if trimmed != "" {
			out = append(out, trimmed)
		}
	}
	return out
}

func applyTransport(proxy *Proxy, network, host, path string) {
	proxy.Set("network", network)
	if network != "ws" || (host == "" && path == "") {
		return
	}
	opts := NewProxy()
	if path != "" {
		opts.Set("path", path)
	}
	if host != "" {
		headers := NewProxy()
		headers.Set("Host", host)
		opts.Set("headers", headers)
	}
	proxy.Set("ws-opts", opts)
}

func uniqueName(base string, used map[string]bool) string {
	if !used[base] {
		return base
	}
	index := 2
	for used[fmt.Sprintf("%s-%d", base, index)] {
		index++
	}
	return fmt.Sprintf("%s-%d", base, index)
}

// --- Python-compatible URL parsing ------------------------------------------

type pyURL struct {
	scheme      string
	netloc      string
	userinfoRaw string
	username    string
	password    string
	hasPassword bool
	hostname    string
	hasHostname bool
	portStr     string
	hasPortStr  bool
	path        string
	query       string
	fragment    string
}

func splitSchemeURL(raw string) (string, string) {
	for i := 0; i < len(raw); i++ {
		switch raw[i] {
		case ':':
			cand := raw[:i]
			if schemeRE.MatchString(cand) {
				return strings.ToLower(cand), raw[i+1:]
			}
			return "", raw
		case '/', '?', '#':
			return "", raw
		}
	}
	return "", raw
}

func parsePyURL(raw string) (*pyURL, error) {
	u := &pyURL{}
	scheme, rest := splitSchemeURL(raw)
	u.scheme = scheme
	if strings.HasPrefix(rest, "//") {
		rest = rest[2:]
		end := len(rest)
		for i := 0; i < len(rest); i++ {
			if rest[i] == '/' || rest[i] == '?' || rest[i] == '#' {
				end = i
				break
			}
		}
		u.netloc = rest[:end]
		rest = rest[end:]
	}
	if idx := strings.IndexByte(rest, '#'); idx >= 0 {
		u.fragment = rest[idx+1:]
		rest = rest[:idx]
	}
	if idx := strings.IndexByte(rest, '?'); idx >= 0 {
		u.query = rest[idx+1:]
		rest = rest[:idx]
	}
	u.path = rest

	hostport := u.netloc
	if idx := strings.LastIndexByte(hostport, '@'); idx >= 0 {
		u.userinfoRaw = hostport[:idx]
		hostport = hostport[idx+1:]
		if c := strings.IndexByte(u.userinfoRaw, ':'); c >= 0 {
			u.username = u.userinfoRaw[:c]
			u.password = u.userinfoRaw[c+1:]
			u.hasPassword = true
		} else {
			u.username = u.userinfoRaw
		}
	}

	if strings.HasPrefix(hostport, "[") {
		end := strings.IndexByte(hostport, ']')
		if end < 0 {
			return nil, errors.New("Invalid IPv6 URL")
		}
		host := hostport[1:end]
		after := hostport[end+1:]
		if after != "" {
			if !strings.HasPrefix(after, ":") {
				return nil, errors.New("Invalid IPv6 URL")
			}
			u.portStr = after[1:]
			u.hasPortStr = true
		}
		u.hostname = strings.ToLower(host)
		u.hasHostname = host != ""
	} else {
		if idx := strings.LastIndexByte(hostport, ':'); idx >= 0 {
			host := hostport[:idx]
			u.portStr = hostport[idx+1:]
			u.hasPortStr = true
			u.hostname = strings.ToLower(host)
			u.hasHostname = host != ""
		} else {
			u.hostname = strings.ToLower(hostport)
			u.hasHostname = hostport != ""
		}
	}
	return u, nil
}

func (u *pyURL) port() (int, bool, error) {
	if !u.hasPortStr || u.portStr == "" {
		return 0, false, nil
	}
	n, err := strconv.Atoi(strings.TrimSpace(u.portStr))
	if err != nil {
		return 0, false, fmt.Errorf("Port could not be cast to integer value as '%s'", u.portStr)
	}
	if n < 0 || n > 65535 {
		return 0, false, errors.New("Port out of range 0-65535")
	}
	return n, true, nil
}

func (u *pyURL) userinfo() string {
	if u.netloc == "" || !strings.Contains(u.netloc, "@") {
		return ""
	}
	return pyUnquote(u.userinfoRaw)
}

// --- Protocol parsers -------------------------------------------------------

func parseVmess(raw, line string) (*Proxy, error) {
	payload := raw[len("vmess://"):]
	text, err := b64ToText(payload)
	if err != nil {
		return nil, invalidLink("vmess 载荷不是合法 base64/UTF-8："+err.Error(), "vmess", line)
	}
	dec := json.NewDecoder(strings.NewReader(text))
	dec.UseNumber()
	var dataAny any
	if err := dec.Decode(&dataAny); err != nil {
		return nil, invalidLink("vmess 载荷 base64 解码后不是合法 JSON", "vmess", line)
	}
	// Reject trailing content after the first JSON value.
	var trailing any
	if err := dec.Decode(&trailing); err != io.EOF {
		return nil, invalidLink("vmess 载荷 base64 解码后不是合法 JSON", "vmess", line)
	}
	data, ok := dataAny.(map[string]any)
	if !ok {
		return nil, invalidLink("vmess 载荷 JSON 根必须是对象", "vmess", line)
	}

	strOr := func(key, fallback string) string {
		v, exists := data[key]
		if !exists || pyFalsy(v) {
			return fallback
		}
		return pyStr(v)
	}
	server := strOr("add", "")
	portText := strOr("port", "")
	uuid := strOr("id", "")
	if server == "" || uuid == "" || !isDigits(portText) {
		return nil, invalidLink("vmess 缺 add(server) / port / id(uuid)", "vmess", line)
	}
	portVal, err := pyInt(portText)
	if err != nil {
		return nil, err
	}
	aidVal, hasAid := data["aid"]
	if !hasAid || pyFalsy(aidVal) {
		aidVal = 0
	}
	aidStr := pyStr(aidVal)
	if aidStr == "" {
		aidStr = "0"
	}
	alterID, err := pyInt(aidStr)
	if err != nil {
		return nil, err
	}

	proxy := NewProxy()
	proxy.Set("name", strOr("ps", ""))
	proxy.Set("type", "vmess")
	proxy.Set("server", server)
	proxy.Set("port", portVal)
	proxy.Set("uuid", uuid)
	proxy.Set("alterId", alterID)
	proxy.Set("cipher", strOr("scy", "auto"))
	if s := strOr("tls", ""); s != "" {
		proxy.Set("tls", true)
	}
	if s := strOr("sni", ""); s != "" {
		proxy.Set("servername", s)
	}
	if s := strOr("alpn", ""); s != "" {
		proxy.Set("alpn", splitAlpn(s))
	}
	applyTransport(proxy, strOr("net", "tcp"), strOr("host", ""), strOr("path", ""))
	return proxy, nil
}

func parseVless(raw, line string) (*Proxy, error) {
	parsed, err := parsePyURL(raw)
	if err != nil {
		return nil, err
	}
	uuid := pyUnquote(parsed.username)
	portVal, hasPort, portErr := parsed.port()
	if uuid == "" || !parsed.hasHostname || portErr != nil || !hasPort || portVal == 0 {
		if uuid == "" || !parsed.hasHostname {
			return nil, invalidLink("vless 缺 uuid / server / port", "vless", line)
		}
		if portErr != nil {
			return nil, portErr
		}
		return nil, invalidLink("vless 缺 uuid / server / port", "vless", line)
	}
	query := queryValue(parsed.query)

	proxy := NewProxy()
	proxy.Set("name", pyUnquote(parsed.fragment))
	proxy.Set("type", "vless")
	proxy.Set("server", parsed.hostname)
	proxy.Set("port", portVal)
	proxy.Set("uuid", uuid)
	if query["security"] == "tls" {
		proxy.Set("tls", true)
	}
	if v := query["sni"]; v != "" {
		proxy.Set("servername", v)
	}
	if v := query["flow"]; v != "" {
		proxy.Set("flow", v)
	}
	if v := query["alpn"]; v != "" {
		proxy.Set("alpn", splitAlpn(v))
	}
	network := query["type"]
	if network == "" {
		network = "tcp"
	}
	applyTransport(proxy, network, query["host"], query["path"])
	return proxy, nil
}

func parseSS(raw, line string) (*Proxy, error) {
	parsed, err := parsePyURL(raw)
	if err != nil {
		return nil, err
	}
	portVal, hasPort, portErr := parsed.port()
	if !parsed.hasHostname {
		return nil, invalidLink("ss 缺 server / port", "ss", line)
	}
	if portErr != nil {
		return nil, portErr
	}
	if !hasPort || portVal == 0 {
		return nil, invalidLink("ss 缺 server / port", "ss", line)
	}

	userinfo := parsed.userinfo()
	var cipher, password string
	if idx := strings.IndexByte(userinfo, ':'); idx >= 0 {
		cipher, password = userinfo[:idx], userinfo[idx+1:]
	} else {
		decoded, err := b64ToText(userinfo)
		if err != nil {
			return nil, errBase64LinkError()
		}
		idx := strings.IndexByte(decoded, ':')
		if idx < 0 {
			return nil, invalidLink("ss userinfo 不是 method:password 形态", "ss", line)
		}
		cipher, password = decoded[:idx], decoded[idx+1:]
	}
	if cipher == "" || password == "" {
		return nil, invalidLink("ss 缺 cipher / password", "ss", line)
	}

	proxy := NewProxy()
	proxy.Set("name", pyUnquote(parsed.fragment))
	proxy.Set("type", "ss")
	proxy.Set("server", parsed.hostname)
	proxy.Set("port", portVal)
	proxy.Set("cipher", cipher)
	proxy.Set("password", password)
	if plugin := queryValue(parsed.query)["plugin"]; plugin != "" {
		applySSPlugin(proxy, plugin)
	}
	return proxy, nil
}

func errBase64LinkError() *LinkParseError {
	return invalidLink("base64 载荷无法解码为文本", "", "")
}

func applySSPlugin(proxy *Proxy, plugin string) {
	parts := make([]string, 0)
	for _, part := range strings.Split(plugin, ";") {
		if part != "" {
			parts = append(parts, part)
		}
	}
	if len(parts) == 0 {
		proxy.Set("plugin", "")
		proxy.Set("plugin-opts", NewProxy())
		return
	}
	vendor := parts[0]
	args := parts[1:]
	mihomoVendor := vendor
	if alias, ok := ssPluginAliases[vendor]; ok {
		mihomoVendor = alias
	}
	opts := NewProxy()
	for _, arg := range args {
		if key, value, ok := strings.Cut(arg, "="); ok {
			value = strings.ReplaceAll(value, `\=`, "=")
			value = strings.ReplaceAll(value, `\,`, ",")
			value = strings.ReplaceAll(value, `\\`, `\`)
			opts.Set(key, value)
		} else {
			opts.Set(arg, true)
		}
	}
	if mihomoVendor == "obfs" {
		normalized := NewProxy()
		if v, ok := opts.Get("obfs"); ok {
			normalized.Set("mode", v)
		}
		if v, ok := opts.Get("obfs-host"); ok {
			normalized.Set("host", v)
		}
		if !normalized.Has("host") {
			if v, ok := opts.Get("host"); ok {
				normalized.Set("host", v)
			}
		}
		if !normalized.Has("mode") {
			if v, ok := opts.Get("mode"); ok {
				normalized.Set("mode", v)
			}
		}
		opts = normalized
	}
	proxy.Set("plugin", mihomoVendor)
	proxy.Set("plugin-opts", opts)
}

func parseSSR(raw, line string) (*Proxy, error) {
	decoded, err := b64ToText(raw[len("ssr://"):])
	if err != nil {
		return nil, errBase64LinkError()
	}
	body, queryText, _ := strings.Cut(decoded, "/?")
	match := ssrBodyRE.FindStringSubmatch(body)
	if match == nil {
		return nil, invalidLink("ssr 载荷缺少 host:port:protocol:method:obfs:password 六段结构", "ssr", line)
	}
	server, portText, protocol, method, obfs, passwordToken := match[1], match[2], match[3], match[4], match[5], match[6]
	portVal, err := pyInt(portText)
	if !isDigits(portText) || err != nil || portVal < 1 || portVal > 65535 {
		return nil, invalidLink("ssr 的 server / port 非法", "ssr", line)
	}
	if server == "" {
		return nil, invalidLink("ssr 的 server / port 非法", "ssr", line)
	}

	query := queryValue(queryText)
	remarks := ""
	if v := query["remarks"]; v != "" {
		remarks, err = b64ToText(v)
		if err != nil {
			return nil, errBase64LinkError()
		}
	}
	password, err := b64ToText(passwordToken)
	if err != nil {
		return nil, errBase64LinkError()
	}

	proxy := NewProxy()
	proxy.Set("name", remarks)
	proxy.Set("type", "ssr")
	proxy.Set("server", server)
	proxy.Set("port", portVal)
	proxy.Set("cipher", method)
	proxy.Set("password", password)
	proxy.Set("protocol", protocol)
	proxy.Set("obfs", obfs)
	obfsParam := query["obfs-param"]
	if obfsParam == "" {
		obfsParam = query["obfsparam"]
	}
	if obfsParam != "" {
		decodedParam, err := b64ToText(obfsParam)
		if err != nil {
			return nil, errBase64LinkError()
		}
		proxy.Set("obfs-param", decodedParam)
	}
	protocolParam := query["protocol-param"]
	if protocolParam == "" {
		protocolParam = query["protoparam"]
	}
	if protocolParam != "" {
		decodedParam, err := b64ToText(protocolParam)
		if err != nil {
			return nil, errBase64LinkError()
		}
		proxy.Set("protocol-param", decodedParam)
	}
	return proxy, nil
}

func parseTrojan(raw, line string) (*Proxy, error) {
	parsed, err := parsePyURL(raw)
	if err != nil {
		return nil, err
	}
	password := ""
	if parsed.hasPassword {
		password = pyUnquote(parsed.password)
	}
	if password == "" {
		password = pyUnquote(parsed.username)
	}
	if !parsed.hasHostname {
		return nil, invalidLink("trojan 缺 password / server / port", "trojan", line)
	}
	if password == "" {
		return nil, invalidLink("trojan 缺 password / server / port", "trojan", line)
	}
	portVal, hasPort, portErr := parsed.port()
	if portErr != nil {
		return nil, portErr
	}
	if !hasPort || portVal == 0 {
		return nil, invalidLink("trojan 缺 password / server / port", "trojan", line)
	}
	query := queryValue(parsed.query)

	proxy := NewProxy()
	proxy.Set("name", pyUnquote(parsed.fragment))
	proxy.Set("type", "trojan")
	proxy.Set("server", parsed.hostname)
	proxy.Set("port", portVal)
	proxy.Set("password", password)
	if v := query["sni"]; v != "" {
		proxy.Set("sni", v)
	}
	if v := query["alpn"]; v != "" {
		proxy.Set("alpn", splitAlpn(v))
	}
	network := query["type"]
	if network == "" {
		network = "tcp"
	}
	applyTransport(proxy, network, query["host"], query["path"])
	return proxy, nil
}

func parseHysteria2(raw, line string) (*Proxy, error) {
	parsed, err := parsePyURL(raw)
	if err != nil {
		return nil, err
	}
	password := ""
	if parsed.hasPassword {
		password = pyUnquote(parsed.password)
	}
	if password == "" {
		password = pyUnquote(parsed.username)
	}
	if password == "" || !parsed.hasHostname {
		return nil, invalidLink("hysteria2 缺 password / server", "hysteria2", line)
	}
	portVal, hasPort, portErr := parsed.port()
	if portErr != nil {
		return nil, portErr
	}
	if !hasPort || portVal == 0 {
		portVal = hysteria2DefaultPort
	}
	query := queryValue(parsed.query)

	proxy := NewProxy()
	proxy.Set("name", pyUnquote(parsed.fragment))
	proxy.Set("type", "hysteria2")
	proxy.Set("server", parsed.hostname)
	proxy.Set("port", portVal)
	proxy.Set("password", password)
	if v := query["sni"]; v != "" {
		proxy.Set("sni", v)
	}
	if query["insecure"] == "1" {
		proxy.Set("skip-cert-verify", true)
	}
	if v := query["obfs"]; v != "" {
		proxy.Set("obfs", v)
	}
	if v := query["obfs-password"]; v != "" {
		proxy.Set("obfs-password", v)
	}
	if v := query["alpn"]; v != "" {
		proxy.Set("alpn", splitAlpn(v))
	}
	return proxy, nil
}

func parseTuic(raw, line string) (*Proxy, error) {
	parsed, err := parsePyURL(raw)
	if err != nil {
		return nil, err
	}
	uuid := pyUnquote(parsed.username)
	password := ""
	if parsed.hasPassword {
		password = pyUnquote(parsed.password)
	}
	if uuid == "" || password == "" || !parsed.hasHostname {
		return nil, invalidLink("tuic 缺 uuid / password / server / port", "tuic", line)
	}
	portVal, hasPort, portErr := parsed.port()
	if portErr != nil {
		return nil, portErr
	}
	if !hasPort || portVal == 0 {
		return nil, invalidLink("tuic 缺 uuid / password / server / port", "tuic", line)
	}
	query := queryValue(parsed.query)

	proxy := NewProxy()
	proxy.Set("name", pyUnquote(parsed.fragment))
	proxy.Set("type", "tuic")
	proxy.Set("server", parsed.hostname)
	proxy.Set("port", portVal)
	proxy.Set("uuid", uuid)
	proxy.Set("password", password)
	if v := query["sni"]; v != "" {
		proxy.Set("sni", v)
	}
	if v := query["alpn"]; v != "" {
		proxy.Set("alpn", splitAlpn(v))
	}
	if v := query["udp_relay_mode"]; v != "" {
		proxy.Set("udp-relay-mode", v)
	}
	if v := query["congestion_control"]; v != "" {
		proxy.Set("congestion-controller", v)
	}
	return proxy, nil
}

var parsers = map[string]func(raw, line string) (*Proxy, error){
	"vmess":     parseVmess,
	"vless":     parseVless,
	"ss":        parseSS,
	"ssr":       parseSSR,
	"trojan":    parseTrojan,
	"hysteria2": parseHysteria2,
	"tuic":      parseTuic,
}

// --- Public entry points ----------------------------------------------------

func containsString(list []string, target string) bool {
	for _, item := range list {
		if item == target {
			return true
		}
	}
	return false
}

func hasUnmatchedBracket(raw string) bool {
	schemeEnd := strings.Index(raw, "://")
	if schemeEnd < 0 {
		return false
	}
	rest := raw[schemeEnd+3:]
	end := len(rest)
	for i := 0; i < len(rest); i++ {
		if rest[i] == '/' || rest[i] == '?' || rest[i] == '#' {
			end = i
			break
		}
	}
	netloc := rest[:end]
	open := strings.IndexByte(netloc, '[')
	if open < 0 {
		return false
	}
	return strings.IndexByte(netloc[open:], ']') < 0
}

// ParseLine parses a single share link. Empty and comment lines are rejected
// (batch parsing skips them via isSkippable).
func ParseLine(line string) (*Link, *LinkParseError) {
	raw := strings.TrimSpace(line)
	if !strings.Contains(raw, "://") {
		return nil, invalidLink("不是分享链接（缺少 scheme:// 前缀）", "", line)
	}
	if hasUnmatchedBracket(raw) {
		return nil, invalidLink("链接格式非法：Invalid IPv6 URL", "", line)
	}
	scheme, _ := splitSchemeURL(raw)
	if scheme == "" {
		return nil, invalidLink("不是分享链接（scheme 为空）", "", line)
	}
	if containsString(SubscriptionSchemes, scheme) {
		return &Link{Kind: KindSubscription, URL: raw, Scheme: scheme}, nil
	}
	if !containsString(SupportedSchemes, scheme) {
		return nil, unsupportedScheme(
			fmt.Sprintf("不支持的协议 '%s'；本工具仅解析 %s", scheme, strings.Join(SupportedSchemes, "/")),
			scheme, line,
		)
	}
	parser := parsers[scheme]
	proxy, err := parser(raw, line)
	if err != nil {
		if lpe, ok := err.(*LinkParseError); ok {
			return nil, lpe
		}
		return nil, invalidLink(fmt.Sprintf("%s 链接字段值非法：%s", scheme, err.Error()), scheme, line)
	}
	return &Link{Kind: KindProxy, Proxy: proxy, Scheme: scheme}, nil
}

func isSkippable(line string) bool {
	stripped := strings.TrimSpace(line)
	return stripped == "" || strings.HasPrefix(stripped, "#")
}

func proxyPort(p *Proxy) int {
	v, _ := p.Get("port")
	switch t := v.(type) {
	case int:
		return t
	case int64:
		return int(t)
	}
	return 0
}

// ParseLines parses lines one by one: errors are collected per line, duplicate
// nodes (key = type:server:port) are skipped with a DuplicateEvent, and line
// numbers are 1-based physical positions (blank/comment lines counted).
func ParseLines(lines []string) *ParseResult {
	result := newParseResult()
	firstSeen := map[string]int{}
	usedNames := map[string]bool{}

	for index, line := range lines {
		lineNo := index + 1
		if isSkippable(line) {
			continue
		}
		link, lerr := ParseLine(line)
		if lerr != nil {
			if lerr.Line == "" {
				lerr.Line = line
			}
			result.Errors = append(result.Errors, lerr)
			continue
		}
		if link.Kind == KindSubscription {
			if !containsString(result.Subscriptions, link.URL) {
				result.Subscriptions = append(result.Subscriptions, link.URL)
			}
			continue
		}
		proxy := link.Proxy.Clone()
		nameVal, _ := proxy.Get("name")
		baseName := ""
		if !pyFalsy(nameVal) {
			baseName = pyStr(nameVal)
		}
		if baseName == "" {
			baseName = fmt.Sprintf("%s-%s:%d", proxy.String("type"), proxy.String("server"), proxyPort(proxy))
		}
		name := uniqueName(baseName, usedNames)
		key := fmt.Sprintf("%s:%s:%d", proxy.String("type"), proxy.String("server"), proxyPort(proxy))
		if firstLine, exists := firstSeen[key]; exists {
			result.Duplicates = append(result.Duplicates, DuplicateEvent{
				Key:       key,
				Name:      name,
				FirstLine: firstLine,
				Line:      lineNo,
			})
			continue
		}
		proxy.Set("name", name)
		usedNames[name] = true
		firstSeen[key] = lineNo
		result.Proxies = append(result.Proxies, proxy)
	}
	return result
}

// splitLines mimics Python str.splitlines: splits on CRLF, LF, CR, VT, FF,
// file/group/record separators, NEL, LS and PS; a trailing line break does
// not produce a final empty line.
func splitLines(text string) []string {
	if text == "" {
		return []string{}
	}
	out := []string{}
	start := 0
	for i := 0; i < len(text); {
		b := text[i]
		if b == '\r' {
			out = append(out, text[start:i])
			if i+1 < len(text) && text[i+1] == '\n' {
				i += 2
			} else {
				i++
			}
			start = i
			continue
		}
		if b == '\n' || b == '\v' || b == '\f' || b == 0x1c || b == 0x1d || b == 0x1e {
			out = append(out, text[start:i])
			i++
			start = i
			continue
		}
		if b == 0xc2 && i+1 < len(text) && text[i+1] == 0x85 {
			out = append(out, text[start:i])
			i += 2
			start = i
			continue
		}
		if b == 0xe2 && i+2 < len(text) && text[i+1] == 0x80 && (text[i+2] == 0xa8 || text[i+2] == 0xa9) {
			out = append(out, text[start:i])
			i += 3
			start = i
			continue
		}
		i++
	}
	if start < len(text) {
		out = append(out, text[start:])
	}
	return out
}

// ParseText splits text with Python splitlines semantics and parses lines.
func ParseText(text string) *ParseResult {
	return ParseLines(splitLines(text))
}

// --- YAML emission ----------------------------------------------------------

func yamlStringNode(s string) *yaml.Node {
	return &yaml.Node{Kind: yaml.ScalarNode, Tag: "!!str", Value: s}
}

func yamlNodeFor(v any) *yaml.Node {
	switch t := v.(type) {
	case *Proxy:
		node := &yaml.Node{Kind: yaml.MappingNode, Tag: "!!map"}
		for _, key := range t.keys {
			node.Content = append(node.Content, yamlStringNode(key), yamlNodeFor(t.vals[key]))
		}
		return node
	case []string:
		node := &yaml.Node{Kind: yaml.SequenceNode, Tag: "!!seq"}
		for _, item := range t {
			node.Content = append(node.Content, yamlStringNode(item))
		}
		return node
	case []any:
		node := &yaml.Node{Kind: yaml.SequenceNode, Tag: "!!seq"}
		for _, item := range t {
			node.Content = append(node.Content, yamlNodeFor(item))
		}
		return node
	case map[string]any:
		node := &yaml.Node{Kind: yaml.MappingNode, Tag: "!!map"}
		for _, key := range sortedKeys(t) {
			node.Content = append(node.Content, yamlStringNode(key), yamlNodeFor(t[key]))
		}
		return node
	case bool:
		val := "false"
		if t {
			val = "true"
		}
		return &yaml.Node{Kind: yaml.ScalarNode, Tag: "!!bool", Value: val}
	case int:
		return &yaml.Node{Kind: yaml.ScalarNode, Tag: "!!int", Value: strconv.Itoa(t)}
	case int64:
		return &yaml.Node{Kind: yaml.ScalarNode, Tag: "!!int", Value: strconv.FormatInt(t, 10)}
	case string:
		return yamlStringNode(t)
	case nil:
		return &yaml.Node{Kind: yaml.ScalarNode, Tag: "!!null", Value: "null"}
	default:
		return yamlStringNode(fmt.Sprint(t))
	}
}

func sortedKeys(m map[string]any) []string {
	keys := make([]string, 0, len(m))
	for k := range m {
		keys = append(keys, k)
	}
	for i := 1; i < len(keys); i++ {
		for j := i; j > 0 && keys[j] < keys[j-1]; j-- {
			keys[j], keys[j-1] = keys[j-1], keys[j]
		}
	}
	return keys
}

// EmitYAML renders proxies as a mihomo `proxies:` YAML section. Indentation is
// 2 spaces, unicode stays readable, and key order follows Proxy insertion order.
func EmitYAML(proxies []*Proxy) string {
	root := &yaml.Node{Kind: yaml.MappingNode, Tag: "!!map"}
	seq := &yaml.Node{Kind: yaml.SequenceNode, Tag: "!!seq"}
	for _, proxy := range proxies {
		if proxy == nil {
			seq.Content = append(seq.Content, yamlNodeFor(nil))
			continue
		}
		seq.Content = append(seq.Content, yamlNodeFor(proxy))
	}
	root.Content = append(root.Content, yamlStringNode("proxies"), seq)

	var buf bytes.Buffer
	enc := yaml.NewEncoder(&buf)
	enc.SetIndent(2)
	if err := enc.Encode(root); err != nil {
		_ = enc.Close()
		return ""
	}
	_ = enc.Close()
	return buf.String()
}
