package genconfig

import (
	"bytes"
	"errors"
	"os"
	"path/filepath"
	"strconv"
	"strings"
	"testing"

	"gopkg.in/yaml.v3"

	"neko-olmr/go/internal/store"
)

// om builds an insertion-ordered mapping from alternating key/value args.
func om(kv ...any) *OrderedMap {
	m := NewOrderedMap()
	for i := 0; i+1 < len(kv); i += 2 {
		m.Set(kv[i].(string), kv[i+1])
	}
	return m
}

func sampleConfig() *OrderedMap {
	bindings := om(
		"muse", om("node", "node-a"),
		"work", om("node", "pool:auto"),
	)
	nodes := []any{
		om(
			"name", "node-a",
			"type", "ss",
			"server", "example.com",
			"port", 443,
			"cipher", "aes-128-gcm",
			"password", "test-secret",
		),
		om(
			"name", "node-b",
			"type", "vmess",
			"server", "vm.example.com",
			"port", 8443,
			"uuid", "test-uuid",
			"alterId", 0,
			"cipher", "auto",
		),
	}
	subscriptions := []any{"https://example.com/sub1", "https://example.com/sub2"}
	return om("bindings", bindings, "nodes", nodes, "subscriptions", subscriptions)
}

func sampleState() *OrderedMap {
	return om("secret", strings.Repeat("ab", 32))
}

func mustString(t *testing.T, m *OrderedMap, key string) string {
	t.Helper()
	value, ok := m.Get(key)
	if !ok {
		t.Fatalf("missing key %q", key)
	}
	s, ok := value.(string)
	if !ok {
		t.Fatalf("key %q: want string, got %T", key, value)
	}
	return s
}

func mustMap(t *testing.T, m *OrderedMap, key string) *OrderedMap {
	t.Helper()
	value, ok := m.Get(key)
	if !ok {
		t.Fatalf("missing key %q", key)
	}
	child, ok := value.(*OrderedMap)
	if !ok {
		t.Fatalf("key %q: want map, got %T", key, value)
	}
	return child
}

func mustList(t *testing.T, m *OrderedMap, key string) []any {
	t.Helper()
	value, ok := m.Get(key)
	if !ok {
		t.Fatalf("missing key %q", key)
	}
	list, ok := value.([]any)
	if !ok {
		t.Fatalf("key %q: want list, got %T", key, value)
	}
	return list
}

func firstDiff(got, want []byte) string {
	n := len(got)
	if len(want) < n {
		n = len(want)
	}
	for i := 0; i < n; i++ {
		if got[i] != want[i] {
			lo := i - 60
			if lo < 0 {
				lo = 0
			}
			hiG := i + 120
			if hiG > len(got) {
				hiG = len(got)
			}
			hiW := i + 120
			if hiW > len(want) {
				hiW = len(want)
			}
			return "first diff at byte " + strconv.Itoa(i) +
				"\n  got : " + strconv.Quote(string(got[lo:hiG])) +
				"\n  want: " + strconv.Quote(string(want[lo:hiW]))
		}
	}
	return "length differs: got " + strconv.Itoa(len(got)) + " want " + strconv.Itoa(len(want))
}

func loadGoldenCases(t *testing.T) []*OrderedMap {
	t.Helper()
	raw, err := os.ReadFile(filepath.Join("testdata", "cases.json"))
	if err != nil {
		t.Fatalf("read cases.json: %v", err)
	}
	var doc yaml.Node
	if err := yaml.Unmarshal(raw, &doc); err != nil {
		t.Fatalf("parse cases.json: %v", err)
	}
	if len(doc.Content) == 0 {
		t.Fatal("cases.json is empty")
	}
	value := yamlNodeToValue(doc.Content[0])
	list, ok := value.([]any)
	if !ok {
		t.Fatalf("cases.json root must be a list, got %T", value)
	}
	cases := make([]*OrderedMap, 0, len(list))
	for i, item := range list {
		m, ok := item.(*OrderedMap)
		if !ok {
			t.Fatalf("cases[%d] must be an object, got %T", i, item)
		}
		cases = append(cases, m)
	}
	return cases
}

func portOverridesFrom(t *testing.T, value any) map[string]int {
	t.Helper()
	if value == nil {
		return nil
	}
	m, ok := value.(*OrderedMap)
	if !ok {
		t.Fatalf("ports must be a map, got %T", value)
	}
	out := make(map[string]int, m.Len())
	for _, name := range m.Keys() {
		raw, _ := m.Get(name)
		port, ok := asInt(raw)
		if !ok {
			t.Fatalf("ports.%s must be an int, got %T", name, raw)
		}
		out[name] = port
	}
	return out
}

// TestGoldenByteEqual asserts Go RenderYAML(GenerateConfig(...)) equals the
// Python-generated golden YAML byte-for-byte for every scenario.
func TestGoldenByteEqual(t *testing.T) {
	cases := loadGoldenCases(t)
	if len(cases) < 9 {
		t.Fatalf("expected at least 9 golden scenarios, got %d", len(cases))
	}
	seen := map[string]bool{}
	for _, c := range cases {
		name := mustString(t, c, "name")
		seen[name] = true
		t.Run(name, func(t *testing.T) {
			config := mustMap(t, c, "config")
			state := mustMap(t, c, "state")
			portsValue, _ := c.Get("ports")
			ports := portOverridesFrom(t, portsValue)
			enhancedMode := mustString(t, c, "enhanced_mode")

			cfg, err := GenerateConfig(config, state, ports, enhancedMode)
			if err != nil {
				t.Fatalf("GenerateConfig: %v", err)
			}
			if gotKeys, wantKeys := cfg.Keys(), TopLevelKeys; strings.Join(gotKeys, ",") != strings.Join(wantKeys, ",") {
				t.Fatalf("top-level key order mismatch:\n got: %v\nwant: %v", gotKeys, wantKeys)
			}
			got := []byte(RenderYAML(cfg))
			if !bytes.HasPrefix(got, []byte(header)) {
				t.Fatal("rendered YAML does not start with the Python _HEADER")
			}
			want, err := os.ReadFile(filepath.Join("testdata", name+".yaml"))
			if err != nil {
				t.Fatalf("read golden: %v", err)
			}
			if !bytes.Equal(got, want) {
				t.Fatalf("golden mismatch for %s: %s", name, firstDiff(got, want))
			}
		})
	}
	for _, required := range []string{
		"minimal", "zero_bindings", "single_node_single_binding",
		"multi_nodes_multi_bindings", "special_char_binding", "ports_override",
		"mihomo_override", "quoted_scalars", "zero_nodes_multi_bindings",
	} {
		if !seen[required] {
			t.Errorf("missing required golden scenario %q", required)
		}
	}
}

func TestGenerateConfigStructure(t *testing.T) {
	cfg, err := GenerateConfig(sampleConfig(), sampleState(), nil, "fake-ip")
	if err != nil {
		t.Fatalf("GenerateConfig: %v", err)
	}
	if strings.Join(cfg.Keys(), ",") != strings.Join(TopLevelKeys, ",") {
		t.Fatalf("top-level key order = %v", cfg.Keys())
	}
	if got := mustString(t, cfg, "bind-address"); got != BindAddress {
		t.Errorf("bind-address = %q", got)
	}
	if got := mustString(t, cfg, "external-controller"); got != ControllerAddr {
		t.Errorf("external-controller = %q", got)
	}
	if got := mustString(t, cfg, "secret"); got != strings.Repeat("ab", 32) {
		t.Errorf("secret = %q", got)
	}
	if got := mustString(t, cfg, "mode"); got != "rule" {
		t.Errorf("mode = %q", got)
	}
	if got := mustString(t, cfg, "log-level"); got != "info" {
		t.Errorf("log-level = %q", got)
	}
	for _, key := range []string{"geo-auto-update", "ipv6"} {
		if got, _ := cfg.Get(key); got != false {
			t.Errorf("%s = %v, want false", key, got)
		}
	}
	if got, _ := cfg.Get("mixed-port"); got != MixedPort {
		t.Errorf("mixed-port = %v, want %d", got, MixedPort)
	}
	if cfg.Has("socks-port") {
		t.Error("generated config must not contain socks-port")
	}

	dns := mustMap(t, cfg, "dns")
	if got := dns.Keys(); strings.Join(got, ",") != "enable,nameserver,ipv6,enhanced-mode" {
		t.Errorf("dns key order = %v", got)
	}
	if got, _ := dns.Get("enable"); got != true {
		t.Errorf("dns.enable = %v", got)
	}
	if got, _ := dns.Get("ipv6"); got != false {
		t.Errorf("dns.ipv6 = %v", got)
	}
	if got := mustString(t, dns, "enhanced-mode"); got != "fake-ip" {
		t.Errorf("dns.enhanced-mode = %q", got)
	}
	nameservers := mustList(t, dns, "nameserver")
	if len(nameservers) != 2 || nameservers[0] != "223.5.5.5" || nameservers[1] != "119.29.29.29" {
		t.Errorf("dns.nameserver = %v", nameservers)
	}

	proxies := mustList(t, cfg, "proxies")
	if len(proxies) != 2 {
		t.Fatalf("proxies len = %d, want 2", len(proxies))
	}

	groups := mustList(t, cfg, "proxy-groups")
	if len(groups) != 2 {
		t.Fatalf("proxy-groups len = %d, want 2", len(groups))
	}
	for i, wantName := range []string{"muse", "work"} {
		group, ok := groups[i].(*OrderedMap)
		if !ok {
			t.Fatalf("group %d is %T", i, groups[i])
		}
		if got := mustString(t, group, "name"); got != wantName {
			t.Errorf("group[%d].name = %q, want %q", i, got, wantName)
		}
		if got := mustString(t, group, "type"); got != "select" {
			t.Errorf("group[%d].type = %q", i, got)
		}
		groupProxies := mustList(t, group, "proxies")
		if len(groupProxies) != 3 || groupProxies[0] != "DIRECT" || groupProxies[1] != "node-a" || groupProxies[2] != "node-b" {
			t.Errorf("group[%d].proxies = %v, want [DIRECT node-a node-b]", i, groupProxies)
		}
	}

	listeners := mustList(t, cfg, "listeners")
	if len(listeners) != 2 {
		t.Fatalf("listeners len = %d, want 2", len(listeners))
	}
	for i, wantName := range []string{"muse", "work"} {
		listener, ok := listeners[i].(*OrderedMap)
		if !ok {
			t.Fatalf("listener %d is %T", i, listeners[i])
		}
		if got := listener.Keys(); strings.Join(got, ",") != "name,type,port,listen,bind-address,udp,proxy" {
			t.Errorf("listener[%d] key order = %v", i, got)
		}
		if got := mustString(t, listener, "name"); got != wantName {
			t.Errorf("listener[%d].name = %q", i, got)
		}
		if got := mustString(t, listener, "type"); got != "mixed" {
			t.Errorf("listener[%d].type = %q", i, got)
		}
		if got, _ := listener.Get("port"); got != ListenerBasePort+i {
			t.Errorf("listener[%d].port = %v, want %d", i, got, ListenerBasePort+i)
		}
		for _, key := range []string{"listen", "bind-address"} {
			if got := mustString(t, listener, key); got != BindAddress {
				t.Errorf("listener[%d].%s = %q, want 127.0.0.1", i, key, got)
			}
		}
		if got, _ := listener.Get("udp"); got != true {
			t.Errorf("listener[%d].udp = %v", i, got)
		}
		if got := mustString(t, listener, "proxy"); got != wantName {
			t.Errorf("listener[%d].proxy = %q, want %q", i, got, wantName)
		}
	}

	providers := mustMap(t, cfg, "proxy-providers")
	if got := providers.Keys(); strings.Join(got, ",") != "provider-0,provider-1" {
		t.Errorf("proxy-providers keys = %v", got)
	}
	for i, wantURL := range []string{"https://example.com/sub1", "https://example.com/sub2"} {
		provider := mustMap(t, providers, "provider-"+strconv.Itoa(i))
		if got := mustString(t, provider, "type"); got != "http" {
			t.Errorf("provider-%d.type = %q", i, got)
		}
		if got := mustString(t, provider, "url"); got != wantURL {
			t.Errorf("provider-%d.url = %q, want %q", i, got, wantURL)
		}
		if got, _ := provider.Get("interval"); got != ProviderInterval {
			t.Errorf("provider-%d.interval = %v", i, got)
		}
	}

	rules := mustList(t, cfg, "rules")
	if len(rules) != 1 || rules[0] != "MATCH,GLOBAL" {
		t.Errorf("rules = %v, want [MATCH,GLOBAL]", rules)
	}

	text := RenderYAML(cfg)
	if !strings.HasPrefix(text, header) {
		t.Error("RenderYAML must start with header")
	}
	if !strings.Contains(text, "  listen: 127.0.0.1\n  bind-address: 127.0.0.1\n") {
		t.Error("listener must write both listen and bind-address 127.0.0.1")
	}
	if !strings.Contains(text, "  - DIRECT\n") {
		t.Error("proxy group proxies must start with DIRECT")
	}
}

func TestGenerateConfigDefaultEmptyNodes(t *testing.T) {
	config := om(
		"bindings", om("muse", om("node", "")),
		"nodes", []any{},
		"subscriptions", []any{},
	)
	cfg, err := GenerateConfig(config, sampleState(), nil, "fake-ip")
	if err != nil {
		t.Fatalf("GenerateConfig: %v", err)
	}
	if got := mustList(t, cfg, "proxies"); len(got) != 0 {
		t.Errorf("proxies = %v, want []", got)
	}
	groups := mustList(t, cfg, "proxy-groups")
	if len(groups) != 1 {
		t.Fatalf("proxy-groups len = %d, want 1", len(groups))
	}
	group := groups[0].(*OrderedMap)
	if got := mustList(t, group, "proxies"); len(got) != 1 || got[0] != "DIRECT" {
		t.Errorf("group.proxies = %v, want [DIRECT]", got)
	}
	listeners := mustList(t, cfg, "listeners")
	if len(listeners) != 1 {
		t.Fatalf("listeners len = %d, want 1", len(listeners))
	}
	listener := listeners[0].(*OrderedMap)
	if got, _ := listener.Get("port"); got != ListenerBasePort {
		t.Errorf("listener.port = %v, want %d", got, ListenerBasePort)
	}
	providers := mustMap(t, cfg, "proxy-providers")
	if providers.Len() != 0 {
		t.Errorf("proxy-providers = %v, want empty", providers.Keys())
	}
}

func TestGenerateConfigRedirHostAndInvalidMode(t *testing.T) {
	cfg, err := GenerateConfig(sampleConfig(), sampleState(), nil, "redir-host")
	if err != nil {
		t.Fatalf("GenerateConfig redir-host: %v", err)
	}
	dns := mustMap(t, cfg, "dns")
	if got := mustString(t, dns, "enhanced-mode"); got != "redir-host" {
		t.Errorf("dns.enhanced-mode = %q, want redir-host", got)
	}
	_, err = GenerateConfig(sampleConfig(), sampleState(), nil, "bogus")
	if err == nil || !strings.Contains(err.Error(), "enhanced_mode") {
		t.Fatalf("invalid enhanced_mode error = %v, want message mentioning enhanced_mode", err)
	}
}

func TestGenerateConfigThreeBindingsDefaultPorts(t *testing.T) {
	config := sampleConfig()
	bindings := mustMap(t, config, "bindings")
	bindings.Set("third", om("node", ""))
	cfg, err := GenerateConfig(config, sampleState(), nil, "fake-ip")
	if err != nil {
		t.Fatalf("GenerateConfig: %v", err)
	}
	listeners := mustList(t, cfg, "listeners")
	if len(listeners) != 3 {
		t.Fatalf("listeners len = %d, want 3", len(listeners))
	}
	for i, item := range listeners {
		listener := item.(*OrderedMap)
		if got, _ := listener.Get("port"); got != ListenerBasePort+i {
			t.Errorf("listener[%d].port = %v, want %d", i, got, ListenerBasePort+i)
		}
	}
}

func TestAssignListenerPortsErrors(t *testing.T) {
	config := sampleConfig()

	t.Run("duplicate", func(t *testing.T) {
		_, err := GenerateConfig(config, sampleState(), map[string]int{"muse": 7891, "work": 7891}, "fake-ip")
		if err == nil || !strings.Contains(err.Error(), "端口重复") || !strings.Contains(err.Error(), "7891") {
			t.Fatalf("duplicate port error = %v", err)
		}
	})
	t.Run("mixed_port_collision", func(t *testing.T) {
		_, err := GenerateConfig(config, sampleState(), map[string]int{"muse": MixedPort, "work": 7891}, "fake-ip")
		if err == nil || !strings.Contains(err.Error(), "mixed-port") || !strings.Contains(err.Error(), "bindings.muse") {
			t.Fatalf("mixed-port collision error = %v", err)
		}
	})
	t.Run("out_of_range_zero", func(t *testing.T) {
		_, err := GenerateConfig(config, sampleState(), map[string]int{"muse": 0, "work": 7891}, "fake-ip")
		if err == nil || !strings.Contains(err.Error(), "1-65535") || !strings.Contains(err.Error(), "bindings.muse") {
			t.Fatalf("port out of range error = %v", err)
		}
	})
	t.Run("out_of_range_high", func(t *testing.T) {
		_, err := GenerateConfig(config, sampleState(), map[string]int{"muse": 70000, "work": 7891}, "fake-ip")
		if err == nil || !strings.Contains(err.Error(), "1-65535") {
			t.Fatalf("high port error = %v", err)
		}
	})
	t.Run("missing_binding_in_override", func(t *testing.T) {
		_, err := GenerateConfig(config, sampleState(), map[string]int{"muse": 7891}, "fake-ip")
		if err == nil || !strings.Contains(err.Error(), "bindings.work") || !strings.Contains(err.Error(), "1-65535") {
			t.Fatalf("missing binding port error = %v", err)
		}
	})
	t.Run("ports_override_ok", func(t *testing.T) {
		cfg, err := GenerateConfig(config, sampleState(), map[string]int{"muse": 7999, "work": 8000}, "fake-ip")
		if err != nil {
			t.Fatalf("ports override: %v", err)
		}
		listeners := mustList(t, cfg, "listeners")
		first := listeners[0].(*OrderedMap)
		second := listeners[1].(*OrderedMap)
		if p1, _ := first.Get("port"); p1 != 7999 {
			t.Errorf("muse port = %v, want 7999", p1)
		}
		if p2, _ := second.Get("port"); p2 != 8000 {
			t.Errorf("work port = %v, want 8000", p2)
		}
	})
}

func TestBindingNameCollidesWithNode(t *testing.T) {
	config := om(
		"bindings", om("node-a", om("node", "")),
		"nodes", []any{om("name", "node-a", "type", "ss", "server", "example.com", "port", 443, "cipher", "aes-128-gcm", "password", "pw")},
		"subscriptions", []any{},
	)
	_, err := GenerateConfig(config, sampleState(), nil, "fake-ip")
	if err == nil || !strings.Contains(err.Error(), "节点名冲突") || !strings.Contains(err.Error(), "node-a") {
		t.Fatalf("binding/node collision error = %v", err)
	}
}

func TestGenerateConfigMihomoOverride(t *testing.T) {
	proxy := om("name", "real-node", "type", "trojan", "server", "t.example.com", "port", 443, "password", "pw", "sni", "sni.example.com")
	config := om(
		"bindings", om("muse", om("node", "real-node")),
		"nodes", []any{om("name", "wrapper-name", "_mihomo", proxy)},
		"subscriptions", []any{},
	)
	cfg, err := GenerateConfig(config, sampleState(), nil, "fake-ip")
	if err != nil {
		t.Fatalf("GenerateConfig: %v", err)
	}
	proxies := mustList(t, cfg, "proxies")
	if len(proxies) != 1 {
		t.Fatalf("proxies len = %d, want 1", len(proxies))
	}
	out := proxies[0].(*OrderedMap)
	if got := strings.Join(out.Keys(), ","); got != "name,type,server,port,password,sni" {
		t.Errorf("_mihomo proxy keys = %s", got)
	}
	if out.Has("_mihomo") {
		t.Error("_mihomo wrapper must not leak into proxies")
	}
	groups := mustList(t, cfg, "proxy-groups")
	groupProxies := mustList(t, groups[0].(*OrderedMap), "proxies")
	if len(groupProxies) != 2 || groupProxies[0] != "DIRECT" || groupProxies[1] != "real-node" {
		t.Errorf("group proxies = %v, want [DIRECT real-node]", groupProxies)
	}
}

func TestWriteConfigModesAndDefaultPath(t *testing.T) {
	home := t.TempDir()
	t.Setenv("HOME", home)

	target, err := WriteConfig(sampleConfig(), sampleState(), "", nil, "fake-ip")
	if err != nil {
		t.Fatalf("WriteConfig: %v", err)
	}
	wantTarget := filepath.Join(home, ".local", "share", "nekorouter", "run", ConfigFilename)
	if target != wantTarget {
		t.Errorf("target = %q, want %q", target, wantTarget)
	}
	info, err := os.Stat(target)
	if err != nil {
		t.Fatalf("stat target: %v", err)
	}
	if info.Mode().Perm() != FileMode {
		t.Errorf("file mode = %04o, want %04o", info.Mode().Perm(), FileMode)
	}
	parentInfo, err := os.Stat(filepath.Dir(target))
	if err != nil {
		t.Fatalf("stat parent: %v", err)
	}
	if parentInfo.Mode().Perm() != DirMode {
		t.Errorf("dir mode = %04o, want %04o", parentInfo.Mode().Perm(), DirMode)
	}
	content, err := os.ReadFile(target)
	if err != nil {
		t.Fatalf("read target: %v", err)
	}
	if !bytes.HasPrefix(content, []byte(header)) {
		t.Error("written file must start with header")
	}
	if !strings.Contains(string(content), "mixed-port: 7890\n") {
		t.Error("written file missing mixed-port")
	}

	custom := filepath.Join(t.TempDir(), "custom", "mihomo.yaml")
	customTarget, err := WriteConfig(sampleConfig(), sampleState(), custom, nil, "fake-ip")
	if err != nil {
		t.Fatalf("WriteConfig custom: %v", err)
	}
	if customTarget != custom {
		t.Errorf("custom target = %q, want %q", customTarget, custom)
	}
	customInfo, err := os.Stat(custom)
	if err != nil {
		t.Fatalf("stat custom: %v", err)
	}
	if customInfo.Mode().Perm() != FileMode {
		t.Errorf("custom file mode = %04o, want %04o", customInfo.Mode().Perm(), FileMode)
	}
}

func TestWriteConfigDuplicatePortWritesNothing(t *testing.T) {
	home := t.TempDir()
	t.Setenv("HOME", home)
	_, err := WriteConfig(sampleConfig(), sampleState(), "", map[string]int{"muse": 7891, "work": 7891}, "fake-ip")
	if err == nil || !strings.Contains(err.Error(), "端口重复") {
		t.Fatalf("WriteConfig duplicate port error = %v", err)
	}
	if _, statErr := os.Stat(filepath.Join(store.RunDir(), ConfigFilename)); !os.IsNotExist(statErr) {
		t.Errorf("mihomo.yaml must not be written on validation error (stat err=%v)", statErr)
	}
}

func writeScript(t *testing.T, body string) string {
	t.Helper()
	path := filepath.Join(t.TempDir(), "fake-mihomo")
	if err := os.WriteFile(path, []byte(body), 0o700); err != nil {
		t.Fatalf("write script: %v", err)
	}
	if err := os.Chmod(path, 0o700); err != nil {
		t.Fatalf("chmod script: %v", err)
	}
	return path
}

func TestValidateConfigHappy(t *testing.T) {
	home := t.TempDir()
	t.Setenv("HOME", home)
	script := writeScript(t, "#!/bin/sh\nprintf '%s\\n' \"$*\" >> \"$0.calls\"\necho \"configuration file test is successful\"\nexit 0\n")
	target := filepath.Join(home, "run", ConfigFilename)

	result, err := ValidateConfig(sampleConfig(), sampleState(), target, script)
	if err != nil {
		t.Fatalf("ValidateConfig: %v", err)
	}
	if !result.OK || result.Fallback || result.EnhancedMode != "fake-ip" {
		t.Errorf("result = %+v, want ok=true fallback=false enhanced_mode=fake-ip", result)
	}
	if !strings.Contains(strings.ToLower(result.Output), "successful") {
		t.Errorf("output = %q, want successful", result.Output)
	}
	text, err := os.ReadFile(target)
	if err != nil {
		t.Fatalf("read target: %v", err)
	}
	if !strings.Contains(string(text), "enhanced-mode: fake-ip") {
		t.Error("target should keep fake-ip")
	}
	calls, err := os.ReadFile(script + ".calls")
	if err != nil {
		t.Fatalf("read calls: %v", err)
	}
	callLines := strings.Split(strings.TrimSpace(string(calls)), "\n")
	if len(callLines) != 1 {
		t.Fatalf("expected 1 mihomo call, got %d: %q", len(callLines), string(calls))
	}
	wantArgs := "-t -d " + filepath.Dir(target) + " -f " + target
	if callLines[0] != wantArgs {
		t.Errorf("mihomo args = %q, want %q", callLines[0], wantArgs)
	}
}

func TestValidateConfigFallback(t *testing.T) {
	home := t.TempDir()
	t.Setenv("HOME", home)
	script := writeScript(t, `#!/bin/sh
printf '%s\n' "$*" >> "$0.calls"
cfg=""
prev=""
for arg in "$@"; do
  if [ "$prev" = "-f" ]; then cfg="$arg"; fi
  prev="$arg"
done
if grep -q '^  enhanced-mode: fake-ip' "$cfg" 2>/dev/null; then
  echo "unsupported enhanced-mode: fake-ip" >&2
  exit 1
fi
echo "configuration file $cfg test is successful"
exit 0
`)
	target := filepath.Join(home, "run", ConfigFilename)

	result, err := ValidateConfig(sampleConfig(), sampleState(), target, script)
	if err != nil {
		t.Fatalf("ValidateConfig: %v", err)
	}
	if !result.OK || !result.Fallback || result.EnhancedMode != "redir-host" {
		t.Errorf("result = %+v, want ok=true fallback=true enhanced_mode=redir-host", result)
	}
	text, err := os.ReadFile(target)
	if err != nil {
		t.Fatalf("read target: %v", err)
	}
	if !strings.Contains(string(text), "enhanced-mode: redir-host") {
		t.Error("target should be rewritten with redir-host")
	}
	calls, err := os.ReadFile(script + ".calls")
	if err != nil {
		t.Fatalf("read calls: %v", err)
	}
	if got := len(strings.Split(strings.TrimSpace(string(calls)), "\n")); got != 2 {
		t.Fatalf("expected 2 mihomo calls (fake-ip then redir-host), got %d", got)
	}
}

func TestValidateConfigHardFailureNoFallback(t *testing.T) {
	home := t.TempDir()
	t.Setenv("HOME", home)
	script := writeScript(t, "#!/bin/sh\necho \"yaml: line 3: bad indentation\" >&2\nexit 1\n")
	target := filepath.Join(home, "run", ConfigFilename)

	result, err := ValidateConfig(sampleConfig(), sampleState(), target, script)
	if err != nil {
		t.Fatalf("ValidateConfig: %v", err)
	}
	if result.OK || result.Fallback || result.EnhancedMode != "fake-ip" {
		t.Errorf("result = %+v, want ok=false fallback=false enhanced_mode=fake-ip", result)
	}
	if !strings.Contains(result.Output, "bad indentation") {
		t.Errorf("output = %q, want bad indentation", result.Output)
	}
	text, err := os.ReadFile(target)
	if err != nil {
		t.Fatalf("read target: %v", err)
	}
	if !strings.Contains(string(text), "enhanced-mode: fake-ip") {
		t.Error("hard failure must not rewrite to redir-host")
	}
}

func TestValidateConfigMihomoMissing(t *testing.T) {
	home := t.TempDir()
	t.Setenv("HOME", home)
	missing := filepath.Join(home, "no-such-mihomo")
	t.Setenv(MihomoBinEnv, missing)
	t.Setenv(LegacyMihomoBinEnv, "")

	_, err := ValidateConfig(sampleConfig(), sampleState(), "", "")
	if err == nil {
		t.Fatal("expected error when mihomo is missing")
	}
	var gce *GenConfigError
	if !errors.As(err, &gce) {
		t.Fatalf("error type = %T, want *GenConfigError: %v", err, err)
	}
	if !strings.Contains(err.Error(), "get-mihomo.sh") {
		t.Errorf("error = %q, want mention of bin/get-mihomo.sh", err.Error())
	}
	if !strings.Contains(err.Error(), missing) {
		t.Errorf("error = %q, want searched path %q", err.Error(), missing)
	}
}

func TestHeaderByteEqualGolden(t *testing.T) {
	want, err := os.ReadFile(filepath.Join("testdata", "minimal.yaml"))
	if err != nil {
		t.Fatalf("read minimal golden: %v", err)
	}
	if !bytes.HasPrefix(want, []byte(header)) {
		t.Fatal("minimal golden does not start with Go header constant")
	}
	if !strings.Contains(header, "# NekoRouter 生成的 mihomo 配置 — 由 net/genconfig.py 生成，勿手改。\n") {
		t.Fatal("header constant missing expected Chinese first line")
	}
}
