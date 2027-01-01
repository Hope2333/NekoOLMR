package ctrlapi

import (
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"math"
	"net"
	"net/http"
	"net/url"
	"os"
	"regexp"
	"sort"
	"strings"
	"time"

	"neko-olmr/go/internal/registry"
)

// builtinProviders mirrors gateway.py _BUILTIN_PROVIDERS.
var builtinProviders = map[string]bool{
	"token-sensenova-cn":                true,
	"apihub-agnes-ai-com":               true,
	"generativelanguage-googleapis-com": true,
	"api-agnes-ai-cn":                   true,
}

func (s *Server) rawProviders() *registry.OrderedObject {
	if s.Reg == nil || s.Reg.Data == nil {
		return nil
	}
	p, ok := s.Reg.Data.GetObj("providers")
	if !ok {
		return nil
	}
	return p
}

func (s *Server) rawProvider(pid string) *registry.OrderedObject {
	provs := s.rawProviders()
	if provs == nil {
		return nil
	}
	p, ok := provs.GetObj(pid)
	if !ok {
		return nil
	}
	return p
}

func (s *Server) providerGroupsList() []any {
	out := make([]any, 0)
	for _, g := range s.Reg.ProviderGroups() {
		out = append(out, orderedKV("id", g.ID, "name", g.Name))
	}
	return out
}

func keysProviderLabel(pid string, pv *registry.OrderedObject) string {
	if pv != nil {
		if v := pv.GetOrNil("provider_display_name"); isTruthy(v) {
			return pyStrAny(v)
		}
		if v := pv.GetOrNil("display_name"); isTruthy(v) {
			return pyStrAny(v)
		}
	}
	return pid
}

// keysView mirrors gateway.py _keys_view (never echoes key contents).
func (s *Server) keysView() *registry.OrderedObject {
	keys := make([]any, 0)
	providers := make([]any, 0)
	provs := s.rawProviders()
	if provs != nil {
		ids := provs.Keys()
		sort.Strings(ids)
		for _, pid := range ids {
			pv, _ := provs.GetObj(pid)
			if pv == nil {
				pv = registry.NewOrderedObject()
			}
			label := keysProviderLabel(pid, pv)
			grp := ""
			if v, ok := pv.GetString("provider_group"); ok {
				grp = v
			}
			enabled := true
			if v, ok := pv.GetBool("enabled"); ok {
				enabled = v
			} else if v, ok := pv.Get("enabled"); ok {
				enabled = isTruthy(v)
			}
			builtin := builtinProviders[pid]
			providers = append(providers, orderedKV(
				"id", pid, "label", label, "group", grp,
				"enabled", enabled, "builtin", builtin,
			))
			var accounts []*registry.OrderedObject
			accs := pv.GetOrNil("accounts")
			if list, ok := accs.([]any); ok && len(list) > 0 {
				for _, a := range list {
					if ao, ok := a.(*registry.OrderedObject); ok && ao != nil {
						accounts = append(accounts, ao)
					} else {
						accounts = append(accounts, registry.NewOrderedObject())
					}
				}
			} else if kp := pv.GetOrNil("key_path"); isTruthy(kp) {
				accounts = append(accounts, orderedKV("name", "主", "key_path", kp))
			}
			modelsCount := 0
			if m, ok := pv.GetObj("models"); ok && m != nil {
				modelsCount = m.Len()
			}
			for _, acc := range accounts {
				kp := ""
				if v := acc.GetOrNil("key_path"); isTruthy(v) {
					kp = pyStrAny(v)
				} else if v := pv.GetOrNil("key_path"); isTruthy(v) {
					kp = pyStrAny(v)
				}
				accName := "主"
				if v := acc.GetOrNil("name"); isTruthy(v) {
					accName = pyStrAny(v)
				}
				exists := false
				if kp != "" {
					if _, err := os.Stat(expandUserTilde(kp, s.homeDir())); err == nil {
						exists = true
					}
				}
				keys = append(keys, orderedKV(
					"provider", pid,
					"account", accName,
					"key_path", kp,
					"exists", exists,
					"models", modelsCount,
					"provider_label", label,
					"provider_group", grp,
					"provider_enabled", enabled,
					"provider_builtin", builtin,
				))
			}
		}
	}
	return orderedKV(
		"keys", keys,
		"providers", providers,
		"groups", s.providerGroupsList(),
	)
}

func (s *Server) handleKeysGet(w http.ResponseWriter, r *http.Request) {
	writeJSON(w, http.StatusOK, s.keysView())
}

// ---- SSRF gates ------------------------------------------------------------

var blockedPublicHostnames = map[string]bool{
	"localhost":                true,
	"metadata.google.internal": true,
	"metadata.goog":            true,
	"169.254.169.254":          true,
	"100.100.100.200":          true,
	"190.0.0.1":                true,
	"169.254.170.2":            true,
}

var cloudMetadataHosts = map[string]bool{
	"169.254.169.254":          true,
	"metadata.google.internal": true,
	"metadata.goog":            true,
	"100.100.100.200":          true,
	"190.0.0.1":                true,
	"169.254.170.2":            true,
}

var reservedCIDRs = func() []*net.IPNet {
	cidrs := []string{
		"100.64.0.0/10", "192.0.0.0/24", "192.0.2.0/24", "198.18.0.0/15",
		"198.51.100.0/24", "203.0.113.0/24", "240.0.0.0/4", "255.255.255.255/32",
		"2001:db8::/32",
	}
	out := make([]*net.IPNet, 0, len(cidrs))
	for _, c := range cidrs {
		_, n, err := net.ParseCIDR(c)
		if err == nil {
			out = append(out, n)
		}
	}
	return out
}()

func ipIsPublic(ip net.IP) bool {
	if ip4 := ip.To4(); ip4 != nil {
		ip = ip4
	}
	if !ip.IsGlobalUnicast() || ip.IsPrivate() || ip.IsLoopback() ||
		ip.IsLinkLocalUnicast() || ip.IsLinkLocalMulticast() ||
		ip.IsMulticast() || ip.IsUnspecified() {
		return false
	}
	for _, n := range reservedCIDRs {
		if n.Contains(ip) {
			return false
		}
	}
	return true
}

// inetAtonLegacy approximates Python socket.inet_aton for loose IPv4 forms
// (dotted 1-4 parts, decimal/octal/hex integer parts).
func inetAtonLegacy(host string) (net.IP, bool) {
	parts := strings.Split(host, ".")
	if len(parts) < 1 || len(parts) > 4 {
		return nil, false
	}
	vals := make([]uint64, 0, len(parts))
	for _, p := range parts {
		if p == "" {
			return nil, false
		}
		base := 10
		s := p
		if strings.HasPrefix(s, "0x") || strings.HasPrefix(s, "0X") {
			base = 16
			s = s[2:]
			if s == "" {
				s = "0"
			}
		} else if len(s) > 1 && strings.HasPrefix(s, "0") {
			base = 8
			s = s[1:]
		}
		var v uint64
		if _, err := fmt.Sscanf(s, "%d", &v); err != nil {
			return nil, false
		}
		// Reject non-digit leftovers (Sscanf is permissive).
		for _, r := range s {
			switch {
			case base == 10 && (r < '0' || r > '9'):
				return nil, false
			case base == 8 && (r < '0' || r > '7'):
				return nil, false
			case base == 16 && !((r >= '0' && r <= '9') || (r >= 'a' && r <= 'f') || (r >= 'A' && r <= 'F')):
				return nil, false
			}
		}
		// Re-parse by base.
		var parsed uint64
		if _, err := fmt.Sscanf(s, map[int]string{10: "%d", 8: "%o", 16: "%x"}[base], &parsed); err != nil {
			return nil, false
		}
		vals = append(vals, parsed)
	}
	var result uint64
	switch len(vals) {
	case 1:
		result = vals[0]
	case 2:
		if vals[0] > 0xff || vals[1] > 0xffffff {
			return nil, false
		}
		result = vals[0]<<24 | vals[1]
	case 3:
		if vals[0] > 0xff || vals[1] > 0xff || vals[2] > 0xffff {
			return nil, false
		}
		result = vals[0]<<24 | vals[1]<<16 | vals[2]
	case 4:
		if vals[0] > 0xff || vals[1] > 0xff || vals[2] > 0xff || vals[3] > 0xff {
			return nil, false
		}
		result = vals[0]<<24 | vals[1]<<16 | vals[2]<<8 | vals[3]
	}
	if result > 0xffffffff {
		return nil, false
	}
	return net.IPv4(byte(result>>24), byte(result>>16), byte(result>>8), byte(result)), true
}

// urlPublicAllowed mirrors gateway/notify.py url_public_allowed.
func urlPublicAllowed(raw string) bool {
	u, err := url.Parse(strings.TrimSpace(raw))
	if err != nil {
		return false
	}
	scheme := strings.ToLower(u.Scheme)
	if scheme != "http" && scheme != "https" {
		return false
	}
	host := strings.ToLower(u.Hostname())
	host = strings.TrimRight(host, ".")
	if host == "" {
		return false
	}
	if blockedPublicHostnames[host] || strings.HasSuffix(host, ".localhost") {
		return false
	}
	if ip := net.ParseIP(host); ip != nil {
		return ipIsPublic(ip)
	}
	if ip, ok := inetAtonLegacy(host); ok {
		return ipIsPublic(ip)
	}
	return true
}

// urlAllowed mirrors gateway.py _url_allowed (cloud metadata blacklist only).
func urlAllowed(raw string) bool {
	u, err := url.Parse(raw)
	if err != nil {
		return false
	}
	host := strings.ToLower(u.Hostname())
	return host != "" && !cloudMetadataHosts[host]
}

func (s *Server) publicURLAllowed(raw string) bool {
	if s.PublicURLAllowed != nil {
		return s.PublicURLAllowed(raw)
	}
	return urlPublicAllowed(raw)
}

// ---- key files / upstream probes -------------------------------------------

// loadAPIKeys mirrors gateway.py _load_api_keys: reads 1..N keys from key_path
// (semicolon/comma separated), skipping paths outside the secret whitelist.
func (s *Server) loadAPIKeys(path string) []string {
	if strings.TrimSpace(path) == "" {
		return nil
	}
	var out []string
	seen := map[string]bool{}
	for _, part := range strings.FieldsFunc(path, func(r rune) bool { return r == ';' || r == ',' }) {
		part = strings.TrimSpace(part)
		if part == "" || seen[part] {
			continue
		}
		seen[part] = true
		if !s.secretPathAllowed(part) {
			continue
		}
		data, err := os.ReadFile(expandUserTilde(part, s.homeDir()))
		if err != nil {
			continue
		}
		key := strings.TrimSpace(string(data))
		if key != "" {
			out = append(out, key)
		}
	}
	return out
}

func (s *Server) newProbeClient(proxy string, timeout time.Duration) (*http.Client, error) {
	if s.ProbeClient != nil {
		return s.ProbeClient(proxy, timeout)
	}
	tr := &http.Transport{DisableCompression: true}
	proxy = strings.TrimSpace(proxy)
	if proxy != "" {
		pu, err := url.Parse(proxy)
		if err != nil || pu.Scheme == "" || pu.Host == "" {
			if err == nil {
				err = errors.New("invalid proxy url")
			}
			return nil, err
		}
		tr.Proxy = http.ProxyURL(pu)
	} else {
		tr.Proxy = http.ProxyFromEnvironment
	}
	return &http.Client{
		Timeout: timeout,
		CheckRedirect: func(req *http.Request, via []*http.Request) error {
			return http.ErrUseLastResponse
		},
		Transport: tr,
	}, nil
}

func (s *Server) probeModels(base, key, proxy string, timeout time.Duration) (int, []byte, error) {
	client, err := s.newProbeClient(proxy, timeout)
	if err != nil {
		return 0, nil, err
	}
	req, err := http.NewRequest(http.MethodGet, strings.TrimRight(base, "/")+"/models", nil)
	if err != nil {
		return 0, nil, err
	}
	if key != "" {
		req.Header.Set("Authorization", "Bearer "+key)
	}
	resp, err := client.Do(req)
	if err != nil {
		return 0, nil, err
	}
	defer resp.Body.Close()
	body, err := io.ReadAll(resp.Body)
	if err != nil {
		return resp.StatusCode, nil, err
	}
	return resp.StatusCode, body, nil
}

func truncateRunes(s string, n int) string {
	r := []rune(s)
	if len(r) <= n {
		return s
	}
	return string(r[:n])
}

func round1(v float64) float64 {
	return math.RoundToEven(v*10) / 10
}

// probeOnline mirrors gateway.py _probe_online: GET {base_url}/models
// (does not consume tokens); result cached for overview reuse.
func (s *Server) probeOnline(name string) *registry.OrderedObject {
	cfg, err := s.Reg.ResolveModel(name)
	backend := ""
	if err == nil && cfg != nil {
		backend = strings.ToLower(strings.TrimSpace(pyStrAny(cfg.GetOrNil("backend"))))
	}
	if err != nil || backend != "online" {
		return orderedKV("ok", false, "error", "not an online backend")
	}
	base := ""
	if v := cfg.GetOrNil("base_url"); isTruthy(v) {
		base = pyStrAny(v)
	} else if v := cfg.GetOrNil("url"); isTruthy(v) {
		base = pyStrAny(v)
	}
	base = strings.TrimRight(base, "/")
	if !urlAllowed(base) {
		result := orderedKV(
			"ok", false, "status", 0, "ms", 0.0,
			"ts", round1(float64(time.Now().UnixNano())/1e9),
			"error", "base_url 命中云元数据地址黑名单（SSRF 防护）",
		)
		s.storeProbe(name, result)
		return result
	}
	key := ""
	if isTruthy(cfg.GetOrNil("key_path")) {
		if keys := s.loadAPIKeys(pyStrAny(cfg.GetOrNil("key_path"))); len(keys) > 0 {
			key = keys[0]
		}
	}
	proxy := ""
	if v := cfg.GetOrNil("proxy"); isTruthy(v) {
		proxy = pyStrAny(v)
	}
	t0 := time.Now()
	var result *registry.OrderedObject
	status, bodyResp, perr := s.probeModels(base, key, proxy, 20*time.Second)
	_ = bodyResp
	if perr != nil {
		result = orderedKV(
			"ok", false, "status", 0,
			"ms", round1(float64(time.Since(t0).Microseconds())/1000.0),
			"ts", round1(float64(time.Now().UnixNano())/1e9),
			"error", truncateRunes("ProbeError: "+perr.Error(), 200),
		)
	} else {
		result = orderedKV(
			"ok", status < 400, "status", status,
			"ms", round1(float64(time.Since(t0).Microseconds())/1000.0),
			"ts", round1(float64(time.Now().UnixNano())/1e9),
		)
	}
	s.storeProbe(name, result)
	return result
}

func (s *Server) storeProbe(name string, result *registry.OrderedObject) {
	s.stateMu.Lock()
	defer s.stateMu.Unlock()
	if s.probeCache == nil {
		s.probeCache = map[string]any{}
	}
	s.probeCache[name] = result
}

func (s *Server) probeCacheView() *registry.OrderedObject {
	s.stateMu.Lock()
	defer s.stateMu.Unlock()
	out := registry.NewOrderedObject()
	for _, k := range sortedKeys(s.probeCache) {
		out.Set(k, s.probeCache[k])
	}
	return out
}

func sortedKeys(m map[string]any) []string {
	keys := make([]string, 0, len(m))
	for k := range m {
		keys = append(keys, k)
	}
	sort.Strings(keys)
	return keys
}

var upstreamModelIDRe = regexp.MustCompile(`^[A-Za-z0-9][A-Za-z0-9._:/@+-]{0,199}$`)

// mergeUpstreamModels mirrors gateway.py _merge_upstream_models.
func (s *Server) mergeUpstreamModels(pid string, items []any) []string {
	pv := s.rawProvider(pid)
	if pv == nil {
		pv = registry.NewOrderedObject()
	}
	var template *registry.OrderedObject
	if children, ok := pv.GetObj("models"); ok && children != nil && children.Len() > 0 {
		if v, _ := children.GetOrNil(children.Keys()[0]).(*registry.OrderedObject); v != nil {
			template = v
		}
	}
	registered := s.registeredModelNames()
	added := make([]string, 0)
	for _, raw := range items {
		it, ok := raw.(map[string]any)
		if !ok {
			if o, ok2 := raw.(*registry.OrderedObject); ok2 && o != nil {
				it = cfgToPlain(o)
			} else {
				continue
			}
		}
		mid := strings.TrimSpace(pyStrAny(it["id"]))
		if mid == "" || registered[mid] || strings.Contains(mid, "..") || !upstreamModelIDRe.MatchString(mid) {
			continue
		}
		outs := []string{"text"}
		if om, ok := it["output_modalities"]; ok && om != nil {
			if arr, ok := om.([]any); ok {
				outs = make([]string, 0, len(arr))
				for _, x := range arr {
					outs = append(outs, fmt.Sprint(x))
				}
			}
		}
		hasText := false
		for _, o := range outs {
			if o == "text" {
				hasText = true
				break
			}
		}
		if !hasText {
			continue
		}
		var cfg *registry.OrderedObject
		if template != nil {
			cfg = template.Clone()
		} else {
			cfg = registry.NewOrderedObject()
			cfg.Set("backend", "online")
			prov := pid
			if v := pv.GetOrNil("provider"); isTruthy(v) {
				prov = pyStrAny(v)
			}
			cfg.Set("provider", prov)
			cfg.Set("kind", "text")
		}
		ctxVal := 131072
		if rawCtx, ok := it["context_length"]; ok && isTruthy(rawCtx) {
			if n, ok := parseIntStrict(rawCtx); ok {
				ctxVal = int(n)
			}
		} else if cv := cfg.GetOrNil("ctx"); isTruthy(cv) {
			if n, ok := parseIntStrict(cv); ok {
				ctxVal = int(n)
			}
		}
		cfg.Set("upstream_model", mid)
		cfg.Set("ctx", ctxVal)
		cfg.Set("kind", "text")
		for _, stale := range []string{
			"canonical_model_id", "note", "ctx_source", "cost", "max_output",
			"reasoning", "tool_call", "attachment", "modalities", "upstream_model",
		} {
			cfg.Delete(stale)
		}
		cfg.Set("upstream_model", mid)
		if err := s.Reg.AddModel(mid, cfg); err != nil {
			continue
		}
		registered[mid] = true
		added = append(added, mid)
	}
	return added
}

// syncProviderModels mirrors gateway.py _sync_provider_models.
func (s *Server) syncProviderModels(pid string) *registry.OrderedObject {
	pv := s.rawProvider(pid)
	if pv == nil {
		pv = registry.NewOrderedObject()
	}
	base := strings.TrimRight(pyStrAny(pv.GetOrNil("base_url")), "/")
	if base != "" && !s.publicURLAllowed(base) {
		return orderedKV("ok", false, "added", []any{}, "error", "base_url 不允许（私网/回环/元数据地址）")
	}
	var keys []string
	if accs, ok := pv.GetOrNil("accounts").([]any); ok {
		for _, a := range accs {
			if ao, ok := a.(*registry.OrderedObject); ok && ao != nil {
				keys = append(keys, s.loadAPIKeys(pyStrAny(ao.GetOrNil("key_path")))...)
			}
		}
	}
	if len(keys) == 0 {
		keys = s.loadAPIKeys(pyStrAny(pv.GetOrNil("key_path")))
	}
	if base == "" || len(keys) == 0 {
		return orderedKV("ok", false, "added", []any{})
	}
	proxy := pyStrAny(pv.GetOrNil("proxy"))
	limit := len(keys)
	if limit > 3 {
		limit = 3
	}
	var status int
	var body []byte
	var callErr error
	for i := 0; i < limit; i++ {
		status, body, callErr = s.probeModels(base, keys[i], proxy, 20*time.Second)
		if callErr != nil {
			return orderedKV("ok", false, "added", []any{},
				"error", truncateRunes(callErr.Error(), 120))
		}
		if status < 400 {
			break
		}
	}
	if callErr != nil || status >= 400 {
		return orderedKV("ok", false, "added", []any{})
	}
	var parsed map[string]any
	if err := json.Unmarshal(body, &parsed); err != nil {
		return orderedKV("ok", false, "added", []any{},
			"error", truncateRunes(err.Error(), 120))
	}
	var items []any
	if data, ok := parsed["data"].([]any); ok {
		items = data
	}
	added := s.mergeUpstreamModels(pid, items)
	if len(added) > 0 {
		if _, err := s.Reg.Save(); err != nil {
			return orderedKV("ok", false, "added", []any{},
				"error", truncateRunes(err.Error(), 120))
		}
	}
	return orderedKV("ok", true, "added", added)
}

func (s *Server) handleKeysPost(w http.ResponseWriter, r *http.Request) {
	body, err := readJSONBody(r)
	if err != nil {
		var bad *badJSONError
		if errors.As(err, &bad) {
			writeBadJSON(w, r, bad.msg)
			return
		}
		writeErr(w, http.StatusBadRequest, err.Error())
		return
	}
	op := ""
	if v, ok := body.GetOrNil("op").(string); ok {
		op = v
	}
	if op != "test" && s.Reg.ReadOnly() {
		writeReadOnly(w)
		return
	}
	bodyBase := ""
	if op == "test" || op == "sync-models" {
		bodyBase = strings.TrimSpace(pyStrAny(body.GetOrNil("base_url")))
		if bodyBase != "" && !s.publicURLAllowed(bodyBase) {
			writeErr(w, http.StatusBadRequest, "base_url 不允许（私网/回环/元数据地址）")
			return
		}
	}
	if op == "test" {
		s.handleKeysTest(w, body, bodyBase)
		return
	}
	pid := pyStrAny(body.GetOrNil("provider"))
	pv := s.rawProvider(pid)
	if pv == nil {
		writeErr(w, http.StatusNotFound, "provider 不存在")
		return
	}
	switch op {
	case "add-account":
		name := strings.TrimSpace(pyStrAny(body.GetOrNil("name")))
		kp := strings.TrimSpace(pyStrAny(body.GetOrNil("key_path")))
		if name == "" || kp == "" {
			writeErr(w, http.StatusBadRequest, "name 与 key_path 必填")
			return
		}
		if msg := s.keyPathError(kp); msg != "" {
			writeErr(w, http.StatusBadRequest, msg)
			return
		}
		accs := pv.GetOrNil("accounts")
		list, ok := accs.([]any)
		if !ok {
			list = []any{}
		}
		for _, a := range list {
			if ao, ok := a.(*registry.OrderedObject); ok && ao != nil {
				if n, _ := ao.GetString("name"); n == name {
					writeErr(w, http.StatusConflict, "帐号名重复")
					return
				}
			}
		}
		list = append(list, orderedKV("name", name, "key_path", kp))
		pv.Set("accounts", list)
	case "sync-models":
		base := strings.TrimRight(bodyBase, "/")
		if base == "" {
			base = strings.TrimRight(pyStrAny(pv.GetOrNil("base_url")), "/")
		}
		if base == "" || !s.publicURLAllowed(base) {
			writeErr(w, http.StatusBadRequest, "base_url 不允许（私网/回环/元数据地址）")
			return
		}
		res := s.syncProviderModels(pid)
		view := s.keysView()
		writeJSON(w, http.StatusOK, orderedKV(
			"ok", true, "sync", res, "keys", view.GetOrNil("keys")))
		return
	case "update-account":
		name := strings.TrimSpace(pyStrAny(body.GetOrNil("name")))
		if name == "" {
			writeErr(w, http.StatusBadRequest, "name 必填")
			return
		}
		var accs []any
		raw := pv.GetOrNil("accounts")
		if list, ok := raw.([]any); ok && len(list) > 0 {
			accs = list
		} else if kp := pv.GetOrNil("key_path"); isTruthy(kp) {
			accs = []any{orderedKV("name", "主", "key_path", kp)}
			pv.Set("accounts", accs)
		}
		var acc *registry.OrderedObject
		for _, a := range accs {
			if ao, ok := a.(*registry.OrderedObject); ok && ao != nil {
				if n, _ := ao.GetString("name"); n == name {
					acc = ao
					break
				}
			}
		}
		if acc == nil {
			writeErr(w, http.StatusNotFound, "帐号 "+name+" 不存在")
			return
		}
		newName := strings.TrimSpace(pyStrAny(body.GetOrNil("new_name")))
		kp := strings.TrimSpace(pyStrAny(body.GetOrNil("key_path")))
		if newName != "" && newName != name {
			for _, a := range accs {
				if ao, ok := a.(*registry.OrderedObject); ok && ao != nil {
					if n, _ := ao.GetString("name"); n == newName {
						writeErr(w, http.StatusConflict, "帐号名重复")
						return
					}
				}
			}
		}
		if kp != "" {
			if msg := s.keyPathError(kp); msg != "" {
				writeErr(w, http.StatusBadRequest, msg)
				return
			}
		}
		if newName != "" && newName != name {
			acc.Set("name", newName)
		}
		if kp != "" {
			acc.Set("key_path", kp)
		}
		if _, err := s.Reg.Save(); err != nil {
			writeErr(w, http.StatusInternalServerError, "写盘失败: "+err.Error())
			return
		}
		view := s.keysView()
		writeJSON(w, http.StatusOK, orderedKV(
			"ok", true,
			"keys", view.GetOrNil("keys"),
			"providers", view.GetOrNil("providers"),
		))
		return
	case "remove-account":
		name := strings.TrimSpace(pyStrAny(body.GetOrNil("name")))
		var accs []any
		if list, ok := pv.GetOrNil("accounts").([]any); ok {
			accs = list
		}
		if len(accs) <= 1 {
			writeErr(w, http.StatusConflict, "至少保留一个帐号")
			return
		}
		kept := make([]any, 0, len(accs)-1)
		for _, a := range accs {
			if ao, ok := a.(*registry.OrderedObject); ok && ao != nil {
				if n, _ := ao.GetString("name"); n == name {
					continue
				}
			}
			kept = append(kept, a)
		}
		pv.Set("accounts", kept)
	default:
		writeErr(w, http.StatusBadRequest, "未知 op")
		return
	}
	if _, err := s.Reg.Save(); err != nil {
		writeSaveError(w, err)
		return
	}
	sync := orderedKV("ok", false, "added", []any{})
	if op == "add-account" {
		sync = s.syncProviderModels(pid)
	}
	view := s.keysView()
	writeJSON(w, http.StatusOK, orderedKV(
		"ok", true, "sync", sync, "keys", view.GetOrNil("keys")))
}

func (s *Server) handleKeysTest(w http.ResponseWriter, body *registry.OrderedObject, bodyBase string) {
	pid := pyStrAny(body.GetOrNil("provider"))
	pv := s.rawProvider(pid)
	if pv == nil {
		writeErr(w, http.StatusNotFound, "provider 不存在")
		return
	}
	kp := pyStrAny(body.GetOrNil("key_path"))
	if strings.TrimSpace(kp) == "" {
		account := body.GetOrNil("account")
		if accs, ok := pv.GetOrNil("accounts").([]any); ok {
			for _, a := range accs {
				if ao, ok := a.(*registry.OrderedObject); ok && ao != nil {
					if v, _ := ao.Get("name"); v == account {
						kp = pyStrAny(ao.GetOrNil("key_path"))
						break
					}
				}
			}
		}
	}
	if strings.TrimSpace(kp) == "" {
		kp = pyStrAny(pv.GetOrNil("key_path"))
	}
	if msg := s.keyPathError(kp); msg != "" {
		writeErr(w, http.StatusBadRequest, msg)
		return
	}
	var keys []string
	if strings.TrimSpace(kp) != "" {
		keys = s.loadAPIKeys(kp)
	}
	if len(keys) == 0 {
		writeErr(w, http.StatusBadRequest, "key 文件不存在或为空")
		return
	}
	base := strings.TrimRight(bodyBase, "/")
	if base == "" {
		base = strings.TrimRight(pyStrAny(pv.GetOrNil("base_url")), "/")
	}
	if base == "" || !s.publicURLAllowed(base) {
		writeErr(w, http.StatusBadRequest, "base_url 不允许（私网/回环/元数据地址）")
		return
	}
	proxy := pyStrAny(pv.GetOrNil("proxy"))
	status, respBody, err := s.probeModels(base, keys[0], proxy, 20*time.Second)
	if err != nil {
		writeJSON(w, http.StatusOK, orderedKV(
			"ok", false, "error", truncateRunes(err.Error(), 120)))
		return
	}
	ok := status < 400
	n := 0
	if ok {
		var parsed map[string]any
		if json.Unmarshal(respBody, &parsed) == nil {
			if data, ok := parsed["data"].([]any); ok {
				n = len(data)
			}
		}
	}
	writeJSON(w, http.StatusOK, orderedKV(
		"ok", ok, "status", status, "count", n))
}
