package subscriptions

import (
	"encoding/json"
	"errors"
	"os"
	"path/filepath"
	"strings"
	"testing"

	"neko-olmr/go/internal/process"
	"neko-olmr/go/internal/store"
)

func setupHome(t *testing.T) string {
	t.Helper()
	home := t.TempDir()
	t.Setenv("HOME", home)
	return home
}

func proxy(name, server string, port int, extra map[string]any) map[string]any {
	item := map[string]any{"name": name, "type": "ss", "server": server, "port": port}
	for key, value := range extra {
		item[key] = value
	}
	return item
}

func TestClassifySubscription(t *testing.T) {
	cases := []struct {
		name      string
		url       string
		overrides map[string]string
		want      string
	}{
		{"target clash", "https://example.com/sub?target=clash", nil, Aggregation},
		{"clash yaml", "https://example.com/sub?clash=yaml", nil, Aggregation},
		{"plain", "https://example.com/sub", nil, Airport},
		{"target other", "https://example.com/sub?target=singbox", nil, Airport},
		{"manual override", "https://example.com/sub?target=clash", map[string]string{"https://example.com/sub?target=clash": Manual}, Manual},
		{"override beats url", "https://example.com/sub", map[string]string{"https://example.com/sub": Aggregation}, Aggregation},
		{"invalid override ignored", "https://example.com/sub", map[string]string{"https://example.com/sub": "bogus"}, Airport},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			if got := ClassifySubscription(tc.url, tc.overrides); got != tc.want {
				t.Fatalf("got %s want %s", got, tc.want)
			}
		})
	}
}

func TestNodeKeyAndFingerprint(t *testing.T) {
	item := proxy("node-a", "1.2.3.4", 443, map[string]any{"password": "secret-one"})
	if got := NodeKey(item); got != "ss:1.2.3.4:443" {
		t.Fatalf("key = %s", got)
	}
	fp := NodeFingerprint(item)
	if len(fp) != 64 {
		t.Fatalf("fingerprint len = %d", len(fp))
	}
	if strings.Contains(fp, "secret-one") {
		t.Fatal("fingerprint leaked secret")
	}
	rotated := proxy("node-a", "1.2.3.4", 443, map[string]any{"password": "secret-two"})
	if NodeFingerprint(rotated) == fp {
		t.Fatal("secret rotation should change fingerprint")
	}
}

func TestRecordHistoryAndDiff(t *testing.T) {
	setupHome(t)
	urlA := "https://example.com/sub?target=clash"
	first := []map[string]any{
		proxy("a", "1.2.3.4", 443, map[string]any{"password": "p1"}),
		proxy("b", "5.6.7.8", 443, map[string]any{"password": "p2"}),
	}
	now := 1000.0
	entry, err := RecordHistory(urlA, first, &now)
	if err != nil {
		t.Fatal(err)
	}
	if entry["last_refresh"] != 1000.0 {
		t.Fatalf("entry = %+v", entry)
	}
	data, err := os.ReadFile(store.StatePath())
	if err != nil {
		t.Fatal(err)
	}
	if strings.Contains(string(data), "p1") || strings.Contains(string(data), "p2") {
		t.Fatalf("plaintext secret in state: %s", data)
	}
	second := []map[string]any{
		proxy("a", "1.2.3.4", 443, map[string]any{"password": "p1-rotated"}),
		proxy("c", "9.9.9.9", 443, map[string]any{"password": "p3"}),
	}
	now = 4600.0
	entry, err = RecordHistory(urlA, second, &now)
	if err != nil {
		t.Fatal(err)
	}
	intervals, _ := entry["intervals"].([]any)
	if len(intervals) != 1 || intervals[0] != 3600.0 {
		t.Fatalf("intervals = %v", intervals)
	}
	diff, _ := entry["last_diff"].(map[string]any)
	added, _ := diff["added"].([]string)
	removed, _ := diff["removed"].([]string)
	changed, _ := diff["param_changed"].([]string)
	if len(added) != 1 || added[0] != "ss:9.9.9.9:443" {
		t.Fatalf("added = %v", added)
	}
	if len(removed) != 1 || removed[0] != "ss:5.6.7.8:443" {
		t.Fatalf("removed = %v", removed)
	}
	if len(changed) != 1 || changed[0] != "ss:1.2.3.4:443" {
		t.Fatalf("changed = %v", changed)
	}
}

func TestHistoryTrimsTo30(t *testing.T) {
	setupHome(t)
	urlA := "https://example.com/sub?target=clash"
	for i := 0; i < 34; i++ {
		now := float64(1000 + i)
		_, err := RecordHistory(urlA, []map[string]any{proxy("n", "1.2.3.4", 4000+i, nil)}, &now)
		if err != nil {
			t.Fatal(err)
		}
	}
	state, err := store.LoadState("")
	if err != nil {
		t.Fatal(err)
	}
	history := state["subscription_history"].(map[string]any)
	entry := history[urlA].(map[string]any)
	if snapshots, _ := entry["snapshots"].([]any); len(snapshots) != 30 {
		t.Fatalf("snapshots = %d", len(snapshots))
	}
	if intervals, _ := entry["intervals"].([]any); len(intervals) != 30 {
		t.Fatalf("intervals = %d", len(intervals))
	}
	if last, ok := toFloat(entry["last_refresh"]); !ok || last != 1033.0 {
		t.Fatalf("last_refresh = %v", entry["last_refresh"])
	}
}

func TestRecordRefreshHistoryOnlyAggregation(t *testing.T) {
	setupHome(t)
	config := map[string]any{
		"zone": map[string]any{"subscription_overrides": map[string]any{"https://manual.example/sub": Aggregation}},
	}
	perURL := map[string][]map[string]any{
		"https://airport.example/sub": {{"name": "a"}},
		"https://manual.example/sub":  {{"name": "b"}},
	}
	recorded, err := RecordRefreshHistory(config, perURL, nil)
	if err != nil {
		t.Fatal(err)
	}
	if len(recorded) != 1 || recorded[0] != "https://manual.example/sub" {
		t.Fatalf("recorded = %v", recorded)
	}
}

func TestRecommendedInterval(t *testing.T) {
	cases := []struct {
		name  string
		entry map[string]any
		want  float64
	}{
		{"nil", nil, DefaultRefreshInterval},
		{"empty", map[string]any{}, DefaultRefreshInterval},
		{"no intervals", map[string]any{"intervals": []any{}}, DefaultRefreshInterval},
		{"median clamped low", map[string]any{"intervals": []any{3600.0, 43200.0, 7200.0}}, 28800.0},
		{"median in range", map[string]any{"intervals": []any{28800.0, 43200.0, 60000.0}}, 43200.0},
		{"clamp low", map[string]any{"intervals": []any{60.0}}, MinRefreshInterval},
		{"clamp high", map[string]any{"intervals": []any{172800.0}}, MaxRefreshInterval},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			if got := RecommendedIntervalSeconds(tc.entry); got != tc.want {
				t.Fatalf("got %v want %v", got, tc.want)
			}
		})
	}
}

func TestMergeNodesManualProtected(t *testing.T) {
	manual := map[string]any{"name": "my", "source": Manual, "_mihomo": map[string]any{"name": "my", "type": "ss", "server": "1.1.1.1", "port": 443}}
	old := map[string]any{"name": "old", "source": "sub1", "_mihomo": map[string]any{"name": "old", "type": "ss", "server": "2.2.2.2", "port": 443}}
	kept := map[string]any{"name": "kept", "source": "sub2", "_mihomo": map[string]any{"name": "kept", "type": "ss", "server": "3.3.3.3", "port": 443}}
	updates := map[string][]map[string]any{
		"sub1": {{"name": "new", "type": "ss", "server": "4.4.4.4", "port": 443}},
	}
	merged := MergeNodes([]any{manual, old, kept}, updates)
	if len(merged) != 3 {
		t.Fatalf("merged len = %d: %+v", len(merged), merged)
	}
	byName := map[string]map[string]any{}
	for _, item := range merged {
		entry := item.(map[string]any)
		byName[entry["name"].(string)] = entry
	}
	if byName["my"]["source"] != Manual || byName["kept"]["source"] != "sub2" || byName["new"]["source"] != "sub1" {
		t.Fatalf("merged = %+v", byName)
	}
	if _, ok := byName["old"]; ok {
		t.Fatal("old sub1 node should be replaced")
	}
}

func TestMergeNodesManualDedupeInPlace(t *testing.T) {
	manual := map[string]any{"name": "my", "source": Manual, "_mihomo": map[string]any{"name": "my", "type": "ss", "server": "1.1.1.1", "port": 443}}
	updates := map[string][]map[string]any{
		Manual: {{"name": "my-updated", "type": "ss", "server": "1.1.1.1", "port": 443}},
	}
	merged := MergeNodes([]any{manual}, updates)
	if len(merged) != 1 {
		t.Fatalf("merged = %+v", merged)
	}
	entry := merged[0].(map[string]any)
	if entry["name"] != "my-updated" {
		t.Fatalf("entry = %+v", entry)
	}
}

func TestMergeNodesEmptyExistingAndGlobalDedupe(t *testing.T) {
	updates := map[string][]map[string]any{
		"sub1": {{"name": "a", "type": "ss", "server": "1.1.1.1", "port": 443}},
	}
	merged := MergeNodes(nil, updates)
	if len(merged) != 1 {
		t.Fatalf("merged = %+v", merged)
	}
	existing := []any{
		map[string]any{"name": "first", "source": "subA", "_mihomo": map[string]any{"name": "first", "type": "ss", "server": "1.1.1.1", "port": 443}},
	}
	dup := map[string][]map[string]any{
		"subB": {{"name": "second", "type": "ss", "server": "1.1.1.1", "port": 443}},
	}
	merged = MergeNodes(existing, dup)
	if len(merged) != 1 || merged[0].(map[string]any)["source"] != "subA" {
		t.Fatalf("global dedupe first should win: %+v", merged)
	}
}

func writeStoreConfig(t *testing.T, dir string) string {
	t.Helper()
	config := store.DefaultConfig()
	config["nodes"] = []any{}
	path := filepath.Join(dir, "config.yaml")
	if _, err := store.SaveConfig(config, path); err != nil {
		t.Fatal(err)
	}
	return path
}

func writeYAML(t *testing.T, path, text string) {
	t.Helper()
	if err := os.WriteFile(path, []byte(text), 0o600); err != nil {
		t.Fatal(err)
	}
}

func readHistory(t *testing.T, path string) []map[string]any {
	t.Helper()
	data, err := os.ReadFile(path)
	if err != nil {
		t.Fatal(err)
	}
	records := []map[string]any{}
	for _, line := range strings.Split(strings.TrimSpace(string(data)), "\n") {
		if line == "" {
			continue
		}
		var record map[string]any
		if err := json.Unmarshal([]byte(line), &record); err != nil {
			t.Fatal(err)
		}
		records = append(records, record)
	}
	return records
}

func TestRefreshSubscriptionsHappyPath(t *testing.T) {
	setupHome(t)
	dir := t.TempDir()
	configPath := writeStoreConfig(t, dir)
	sourceFile := filepath.Join(dir, "sub.yaml")
	writeYAML(t, sourceFile, "proxies:\n  - {name: a, type: ss, server: 1.2.3.4, port: 443, password: p1}\n  - {name: b, type: ss, server: 5.6.7.8, port: 443, password: p2}\n")
	yamlPath := filepath.Join(dir, "mihomo.yaml")
	historyPath := filepath.Join(dir, "history.jsonl")
	netConfig := map[string]any{
		"sources": []any{map[string]any{"kind": "file", "id": "flclash", "path": sourceFile, "priority": 1}},
	}
	reloadCalls := 0
	opts := RefreshOptions{
		State: map[string]any{"msg_seq": 0}, StoreConfigPath: configPath, MihomoYAML: yamlPath,
		HistoryPath: historyPath, BaseURL: "http://127.0.0.1:9090", Secret: "s",
		Timeout: 1,
		Validate: func(tmpPath string, config, state map[string]any, mihomoBin string, timeout float64) (map[string]any, error) {
			return map[string]any{"ok": true, "output": ""}, nil
		},
		Reload: func(tmpPath, baseURL, secret string, timeout float64) error {
			reloadCalls++
			return os.WriteFile(tmpPath, []byte("proxies: ok\n"), 0o600)
		},
	}
	result, err := RefreshSubscriptions(netConfig, opts)
	if err != nil {
		t.Fatal(err)
	}
	if result["ok"] != true || result["source"] != "flclash" || result["total"] != 2 || result["alive"] != 2 || result["reload"] != "hot" || result["error"] != nil {
		t.Fatalf("result = %+v", result)
	}
	if reloadCalls != 1 {
		t.Fatalf("reloadCalls = %d", reloadCalls)
	}
	data, err := os.ReadFile(yamlPath)
	if err != nil {
		t.Fatal(err)
	}
	if string(data) != "proxies: ok\n" {
		t.Fatalf("yaml = %q", data)
	}
	records := readHistory(t, historyPath)
	if len(records) != 1 || records[0]["source"] != "flclash" || records[0]["total"] != 2.0 || records[0]["alive"] != 2.0 || records[0]["reload"] != "hot" || records[0]["error"] != nil {
		t.Fatalf("history = %+v", records)
	}
	saved, err := store.LoadConfig(configPath, false)
	if err != nil {
		t.Fatal(err)
	}
	nodes, _ := saved["nodes"].([]any)
	if len(nodes) != 2 {
		t.Fatalf("saved nodes = %+v", saved["nodes"])
	}
}

func TestRefreshSubscriptionsPrioritySkipsEmpty(t *testing.T) {
	setupHome(t)
	dir := t.TempDir()
	configPath := writeStoreConfig(t, dir)
	emptyFile := filepath.Join(dir, "empty.yaml")
	writeYAML(t, emptyFile, "proxies: []\n")
	goodFile := filepath.Join(dir, "good.yaml")
	writeYAML(t, goodFile, "proxies:\n  - {name: a, type: ss, server: 1.2.3.4, port: 443}\n")
	netConfig := map[string]any{
		"sources": []any{
			map[string]any{"kind": "file", "id": "low", "path": emptyFile, "priority": 1},
			map[string]any{"kind": "file", "id": "high", "path": goodFile, "priority": 2},
		},
	}
	result, err := RefreshSubscriptions(netConfig, RefreshOptions{
		StoreConfigPath: configPath, MihomoYAML: filepath.Join(dir, "mihomo.yaml"),
		HistoryPath: filepath.Join(dir, "history.jsonl"), Timeout: 1,
		Validate: func(string, map[string]any, map[string]any, string, float64) (map[string]any, error) {
			return map[string]any{"ok": true}, nil
		},
		Reload: func(string, string, string, float64) error { return nil },
	})
	if err != nil {
		t.Fatal(err)
	}
	if result["source"] != "high" {
		t.Fatalf("source = %v", result["source"])
	}
}

func TestRefreshSubscriptionsMissingFile(t *testing.T) {
	setupHome(t)
	dir := t.TempDir()
	configPath := writeStoreConfig(t, dir)
	yamlPath := filepath.Join(dir, "mihomo.yaml")
	historyPath := filepath.Join(dir, "history.jsonl")
	netConfig := map[string]any{
		"sources": []any{map[string]any{"kind": "file", "id": "missing", "path": filepath.Join(dir, "nope.yaml"), "priority": 1}},
	}
	result, err := RefreshSubscriptions(netConfig, RefreshOptions{
		StoreConfigPath: configPath, MihomoYAML: yamlPath, HistoryPath: historyPath, Timeout: 1,
	})
	if err != nil {
		t.Fatal(err)
	}
	if result["ok"] != false || result["error"] != "no available subscription source" || result["source"] != nil {
		t.Fatalf("result = %+v", result)
	}
	if _, err := os.Stat(yamlPath); !os.IsNotExist(err) {
		t.Fatalf("yaml should not exist: %v", err)
	}
	records := readHistory(t, historyPath)
	if len(records) != 1 || records[0]["error"] != "no available subscription source" || records[0]["total"] != 0.0 {
		t.Fatalf("history = %+v", records)
	}
}

func TestRefreshSubscriptionsValidationFailureKeepsYAML(t *testing.T) {
	setupHome(t)
	dir := t.TempDir()
	configPath := writeStoreConfig(t, dir)
	sourceFile := filepath.Join(dir, "sub.yaml")
	writeYAML(t, sourceFile, "proxies:\n  - {name: a, type: ss, server: 1.2.3.4, port: 443}\n")
	yamlPath := filepath.Join(dir, "mihomo.yaml")
	writeYAML(t, yamlPath, "proxies: old\n")
	historyPath := filepath.Join(dir, "history.jsonl")
	reloadCalls := 0
	result, err := RefreshSubscriptions(map[string]any{
		"sources": []any{map[string]any{"kind": "file", "id": "s", "path": sourceFile}},
	}, RefreshOptions{
		StoreConfigPath: configPath, MihomoYAML: yamlPath, HistoryPath: historyPath, Timeout: 1,
		Validate: func(string, map[string]any, map[string]any, string, float64) (map[string]any, error) {
			return map[string]any{"ok": false, "output": "bad config"}, nil
		},
		Reload: func(string, string, string, float64) error { reloadCalls++; return nil },
	})
	if err != nil {
		t.Fatal(err)
	}
	if result["ok"] != false || !strings.Contains(result["error"].(string), "校验失败") {
		t.Fatalf("result = %+v", result)
	}
	if reloadCalls != 0 {
		t.Fatalf("reload called %d times", reloadCalls)
	}
	data, _ := os.ReadFile(yamlPath)
	if string(data) != "proxies: old\n" {
		t.Fatalf("yaml changed: %q", data)
	}
	records := readHistory(t, historyPath)
	if len(records) != 1 || records[0]["alive"] != 0.0 || !strings.Contains(records[0]["error"].(string), "校验失败") {
		t.Fatalf("history = %+v", records)
	}
}

func TestRefreshSubscriptionsReloadFailure(t *testing.T) {
	setupHome(t)
	dir := t.TempDir()
	configPath := writeStoreConfig(t, dir)
	sourceFile := filepath.Join(dir, "sub.yaml")
	writeYAML(t, sourceFile, "proxies:\n  - {name: a, type: ss, server: 1.2.3.4, port: 443}\n")
	yamlPath := filepath.Join(dir, "mihomo.yaml")
	historyPath := filepath.Join(dir, "history.jsonl")
	result, err := RefreshSubscriptions(map[string]any{
		"sources": []any{map[string]any{"kind": "file", "id": "s", "path": sourceFile}},
	}, RefreshOptions{
		StoreConfigPath: configPath, MihomoYAML: yamlPath, HistoryPath: historyPath, Timeout: 1,
		Validate: func(string, map[string]any, map[string]any, string, float64) (map[string]any, error) {
			return map[string]any{"ok": true}, nil
		},
		Reload: func(string, string, string, float64) error { return errors.New("boom") },
	})
	if err != nil {
		t.Fatal(err)
	}
	if result["ok"] != false || result["reload"] != nil || !strings.Contains(result["error"].(string), "热载失败") {
		t.Fatalf("result = %+v", result)
	}
	if _, err := os.Stat(yamlPath); !os.IsNotExist(err) {
		t.Fatalf("yaml should not be written: %v", err)
	}
	records := readHistory(t, historyPath)
	if len(records) != 1 || records[0]["alive"] != 0.0 {
		t.Fatalf("history = %+v", records)
	}
}

func TestRefreshIntervalSeconds(t *testing.T) {
	cases := []struct {
		name   string
		config map[string]any
		def    float64
		want   float64
	}{
		{"default", map[string]any{}, 1800, 1800},
		{"override", map[string]any{"refresh": map[string]any{"interval_s": 3600}}, 1800, 3600},
		{"bad string", map[string]any{"refresh": map[string]any{"interval_s": "bad"}}, 1800, 1800},
		{"negative", map[string]any{"refresh": map[string]any{"interval_s": -5}}, 1800, 1800},
		{"custom default", map[string]any{}, 60, 60},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			if got := RefreshIntervalSeconds(tc.config, tc.def); got != tc.want {
				t.Fatalf("got %v want %v", got, tc.want)
			}
		})
	}
}

func TestURLSourceValidation(t *testing.T) {
	setupHome(t)
	calls := 0
	fetch := func(rawURL string, timeout float64, insecure bool) (string, error) {
		calls++
		return "proxies:\n  - {name: a, type: ss, server: 1.2.3.4, port: 443}\n", nil
	}
	netConfig := map[string]any{
		"sources": []any{map[string]any{"kind": "url", "id": "u", "url": "http://example.com/sub"}},
	}
	source, _, _ := SelectSource(netConfig, 1, fetch)
	if source != "" || calls != 0 {
		t.Fatalf("http source without insecure should be rejected before network: source=%q calls=%d", source, calls)
	}
	netConfig = map[string]any{
		"sources": []any{map[string]any{"kind": "url", "id": "u", "url": "http://example.com/sub", "insecure": true}},
	}
	source, _, _ = SelectSource(netConfig, 1, fetch)
	if source != "u" || calls != 1 {
		t.Fatalf("http insecure should be allowed: source=%q calls=%d", source, calls)
	}
	netConfig = map[string]any{
		"sources": []any{map[string]any{"kind": "url", "id": "u", "url": "https://example.com/sub"}},
	}
	source, proxies, digest := SelectSource(netConfig, 1, fetch)
	if source != "u" || len(proxies) != 1 || len(digest) != 64 || calls != 2 {
		t.Fatalf("https should be allowed: source=%q proxies=%d digest=%q calls=%d", source, len(proxies), digest, calls)
	}
	if _, err := FetchURLSource("http://127.0.0.1:1/sub", 0.1, false); err == nil || !strings.Contains(err.Error(), "non-https") {
		t.Fatalf("FetchURLSource should reject http before network: %v", err)
	}
}

func TestRefreshFallbackRestart(t *testing.T) {
	setupHome(t)
	dir := t.TempDir()
	configPath := writeStoreConfig(t, dir)
	sourceFile := filepath.Join(dir, "sub.yaml")
	writeYAML(t, sourceFile, "proxies:\n  - {name: a, type: ss, server: 1.2.3.4, port: 443}\n")
	script := filepath.Join(dir, "fake-mihomo.sh")
	if err := os.WriteFile(script, []byte("#!/bin/sh\nsleep 30\n"), 0o700); err != nil {
		t.Fatal(err)
	}
	configFile := filepath.Join(dir, "initial.yaml")
	writeYAML(t, configFile, "mixed-port: 7890\n")
	handle, err := process.StartMihomo(configFile, script)
	if err != nil {
		t.Fatalf("start: %v", err)
	}
	var restartedHandle *process.Handle
	result, err := RefreshSubscriptions(map[string]any{
		"sources": []any{map[string]any{"kind": "file", "id": "s", "path": sourceFile}},
	}, RefreshOptions{
		StoreConfigPath: configPath, MihomoYAML: filepath.Join(dir, "mihomo.yaml"),
		HistoryPath: filepath.Join(dir, "history.jsonl"), Timeout: 1,
		ProcessHandle: handle, MihomoBin: script,
		OnRestart: func(next *process.Handle) { restartedHandle = next },
		Validate: func(string, map[string]any, map[string]any, string, float64) (map[string]any, error) {
			return map[string]any{"ok": false, "output": "invalid"}, nil
		},
		Reload: func(string, string, string, float64) error { return nil },
	})
	if err != nil {
		t.Fatal(err)
	}
	if restartedHandle != nil {
		defer process.StopMihomo(restartedHandle)
	}
	if restartedHandle == nil {
		t.Fatal("on_restart not called")
	}
	if handle.Alive() {
		t.Fatal("old handle still alive after fallback restart")
	}
	if result["restarted"] != true || !strings.Contains(result["error"].(string), "已回退重启") {
		t.Fatalf("result = %+v", result)
	}
	if restartedHandle.ConfigPath != filepath.Join(dir, "mihomo.yaml") {
		t.Fatalf("restarted config = %s", restartedHandle.ConfigPath)
	}
}

func TestExtractProxiesEmptyYAMLList(t *testing.T) {
	if got := ExtractProxies("proxies: []\n"); len(got) != 0 {
		t.Fatalf("got = %+v", got)
	}
	got := ExtractProxies("proxies:\n  - {name: a, type: ss, server: 1.2.3.4, port: 443}\n")
	if len(got) != 1 || got[0]["name"] != "a" {
		t.Fatalf("got = %+v", got)
	}
}
