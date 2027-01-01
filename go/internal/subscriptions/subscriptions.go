// Package subscriptions is the Go port of net/subscriptions.py: subscription
// classification, node snapshots/fingerprints, history recording, node merging
// and the async refresh pipeline (validate → hot reload → fallback restart).
package subscriptions

import (
	"bytes"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"fmt"
	"io"
	"math"
	"net/http"
	"net/url"
	"os"
	"path/filepath"
	"sort"
	"strconv"
	"strings"
	"time"

	"gopkg.in/yaml.v3"

	"neko-olmr/go/internal/ctlclient"
	"neko-olmr/go/internal/genconfig"
	"neko-olmr/go/internal/linkparser"
	"neko-olmr/go/internal/process"
	"neko-olmr/go/internal/store"
)

const (
	// Aggregation marks subscription-fed sources (clash yaml providers).
	Aggregation = "aggregation"
	// Airport marks direct node links.
	Airport = "airport"
	// Manual marks user-authored nodes that are never overwritten by refresh.
	Manual = "manual"
	// HistoryMaxSnapshots is how many node snapshots are kept per URL.
	HistoryMaxSnapshots = 30
	// HistoryMaxIntervals is how many refresh intervals are kept per URL.
	HistoryMaxIntervals = 30
	// DefaultRefreshInterval is the fallback recommended refresh interval (12h).
	DefaultRefreshInterval = 12 * 3600.0
	// MinRefreshInterval is the clamp floor (8h).
	MinRefreshInterval = 8 * 3600.0
	// MaxRefreshInterval is the clamp ceiling (24h).
	MaxRefreshInterval = 24 * 3600.0
)

// SubscriptionTypes lists the valid subscription type labels.
var SubscriptionTypes = []string{Aggregation, Airport, Manual}

// SecretFields are the proxy fields treated as credentials for fingerprinting.
var SecretFields = []string{"password", "uuid", "psk", "key", "token"}

// Diff is the snapshot delta between two node snapshots.
type Diff struct {
	Added        []string
	Removed      []string
	ParamChanged []string
}

// ToMap converts the diff to the JSON-shaped map stored in state.json.
func (d Diff) ToMap() map[string]any {
	return map[string]any{
		"added":         nonNil(d.Added),
		"removed":       nonNil(d.Removed),
		"param_changed": nonNil(d.ParamChanged),
	}
}

func nonNil(list []string) []string {
	if list == nil {
		return []string{}
	}
	return list
}

// RefreshRecord is one line appended to the refresh history JSONL file.
type RefreshRecord struct {
	TS     float64
	Source string
	Total  int
	Alive  int
	Reload string
	Error  string
	Digest string
}

// ValidateFunc checks the generated temp yaml (default: mihomo -t).
type ValidateFunc func(tmpPath string, config, state map[string]any, mihomoBin string, timeout float64) (map[string]any, error)

// ReloadFunc hot-reloads the temp yaml into the running mihomo.
type ReloadFunc func(tmpPath, baseURL, secret string, timeout float64) error

// RefreshOptions carries the refresh pipeline dependencies.
type RefreshOptions struct {
	State           map[string]any
	StoreConfigPath string
	MihomoYAML      string
	HistoryPath     string
	BaseURL         string
	Secret          string
	MihomoBin       string
	ProcessHandle   *process.Handle
	Timeout         float64
	Now             *float64
	OnRestart       func(*process.Handle)
	Validate        ValidateFunc
	Reload          ReloadFunc
	FetchURL        func(url string, timeout float64, insecure bool) (string, error)
}

func stringOf(value any) string {
	switch t := value.(type) {
	case nil:
		return ""
	case string:
		return t
	default:
		return fmt.Sprint(t)
	}
}

// ClassifySubscription classifies a URL as aggregation or airport; overrides
// win when they name a valid type.
func ClassifySubscription(rawURL string, overrides map[string]string) string {
	if overrides != nil {
		if override, ok := overrides[rawURL]; ok && isSubscriptionType(override) {
			return override
		}
	}
	parsed, err := url.Parse(rawURL)
	if err != nil {
		return Airport
	}
	query := parsed.Query()
	if values := query["target"]; len(values) > 0 && values[0] == "clash" {
		return Aggregation
	}
	if values := query["clash"]; len(values) > 0 && values[0] == "yaml" {
		return Aggregation
	}
	return Airport
}

func isSubscriptionType(value string) bool {
	for _, item := range SubscriptionTypes {
		if item == value {
			return true
		}
	}
	return false
}

// NodeKey is the coarse identity of a proxy: type:server:port.
func NodeKey(proxy map[string]any) string {
	return stringOf(proxy["type"]) + ":" + stringOf(proxy["server"]) + ":" + stringOf(proxy["port"])
}

func secretOf(proxy map[string]any) string {
	for _, field := range SecretFields {
		if value := proxy[field]; value != nil {
			if text := stringOf(value); text != "" {
				return text
			}
		}
	}
	return ""
}

func sha256Hex(text string) string {
	sum := sha256.Sum256([]byte(text))
	return hex.EncodeToString(sum[:])
}

// NodeFingerprint hashes the node identity plus a hash of its secret fields,
// so credential rotation is detected without persisting plaintext secrets.
func NodeFingerprint(proxy map[string]any) string {
	keyHash := sha256Hex(secretOf(proxy))
	raw := fmt.Sprintf("%s|%s|%s|%s", stringOf(proxy["type"]), stringOf(proxy["server"]), stringOf(proxy["port"]), keyHash)
	return sha256Hex(raw)
}

// BuildSnapshot maps each proxy's coarse key to its fingerprint.
func BuildSnapshot(proxies []map[string]any) map[string]string {
	snapshot := make(map[string]string, len(proxies))
	for _, proxy := range proxies {
		snapshot[NodeKey(proxy)] = NodeFingerprint(proxy)
	}
	return snapshot
}

// DiffSnapshots compares two snapshots.
func DiffSnapshots(old, new map[string]string) Diff {
	diff := Diff{Added: []string{}, Removed: []string{}, ParamChanged: []string{}}
	for key := range new {
		if _, ok := old[key]; !ok {
			diff.Added = append(diff.Added, key)
		}
	}
	for key, oldValue := range old {
		if newValue, ok := new[key]; !ok {
			diff.Removed = append(diff.Removed, key)
		} else if newValue != oldValue {
			diff.ParamChanged = append(diff.ParamChanged, key)
		}
	}
	sort.Strings(diff.Added)
	sort.Strings(diff.Removed)
	sort.Strings(diff.ParamChanged)
	return diff
}

func toFloat(value any) (float64, bool) {
	switch t := value.(type) {
	case float64:
		return t, true
	case float32:
		return float64(t), true
	case int:
		return float64(t), true
	case int64:
		return float64(t), true
	case int32:
		return float64(t), true
	case uint64:
		return float64(t), true
	case json.Number:
		f, err := t.Float64()
		return f, err == nil
	}
	return 0, false
}

func snapshotFromAny(value any) map[string]string {
	switch t := value.(type) {
	case map[string]string:
		return t
	case map[string]any:
		out := make(map[string]string, len(t))
		for key, item := range t {
			out[key] = stringOf(item)
		}
		return out
	}
	return map[string]string{}
}

// RecordHistory appends a node snapshot to state["subscription_history"][url],
// tracking the diff and refresh interval, trimming both to 30 entries.
func RecordHistory(rawURL string, proxies []map[string]any, now *float64) (map[string]any, error) {
	timestamp := float64(time.Now().UnixNano()) / 1e9
	if now != nil {
		timestamp = *now
	}
	state, err := store.LoadState("")
	if err != nil {
		return nil, err
	}
	history, ok := state["subscription_history"].(map[string]any)
	if !ok || history == nil {
		history = map[string]any{}
		state["subscription_history"] = history
	}
	entry, ok := history[rawURL].(map[string]any)
	if !ok || entry == nil {
		entry = map[string]any{"snapshots": []any{}, "intervals": []any{}, "last_refresh": nil}
	}
	intervals, _ := entry["intervals"].([]any)
	if intervals == nil {
		intervals = []any{}
	}
	snapshots, _ := entry["snapshots"].([]any)
	if snapshots == nil {
		snapshots = []any{}
	}
	last, hasLast := toFloat(entry["last_refresh"])
	if hasLast && timestamp >= last {
		intervals = append(intervals, timestamp-last)
		if len(intervals) > HistoryMaxIntervals {
			intervals = intervals[len(intervals)-HistoryMaxIntervals:]
		}
	}
	snapshot := BuildSnapshot(proxies)
	snapshots = append(snapshots, snapshot)
	if len(snapshots) > HistoryMaxSnapshots {
		snapshots = snapshots[len(snapshots)-HistoryMaxSnapshots:]
	}
	entry["intervals"] = intervals
	entry["snapshots"] = snapshots
	entry["last_refresh"] = timestamp
	if len(snapshots) >= 2 {
		previous := snapshotFromAny(snapshots[len(snapshots)-2])
		current := snapshotFromAny(snapshots[len(snapshots)-1])
		entry["last_diff"] = DiffSnapshots(previous, current).ToMap()
	} else {
		entry["last_diff"] = Diff{}.ToMap()
	}
	history[rawURL] = entry
	if _, err := store.SaveState(state, ""); err != nil {
		return nil, err
	}
	return entry, nil
}

// RecordRefreshHistory records history for every aggregation source.
func RecordRefreshHistory(config map[string]any, perURL map[string][]map[string]any, now *float64) ([]string, error) {
	overrides := map[string]string{}
	if zone, ok := config["zone"].(map[string]any); ok {
		if raw, ok := zone["subscription_overrides"].(map[string]any); ok {
			for key, value := range raw {
				if text, ok := value.(string); ok {
					overrides[key] = text
				}
			}
		}
	}
	recorded := []string{}
	for rawURL, proxies := range perURL {
		if ClassifySubscription(rawURL, overrides) != Aggregation {
			continue
		}
		if _, err := RecordHistory(rawURL, proxies, now); err != nil {
			return recorded, err
		}
		recorded = append(recorded, rawURL)
	}
	return recorded, nil
}

// RecommendedIntervalSeconds returns the median refresh interval clamped to
// [8h, 24h]; empty history falls back to 12h.
func RecommendedIntervalSeconds(entry map[string]any) float64 {
	if len(entry) == 0 {
		return DefaultRefreshInterval
	}
	raw, _ := entry["intervals"].([]any)
	intervals := make([]float64, 0, len(raw))
	for _, value := range raw {
		if number, ok := toFloat(value); ok && number > 0 {
			intervals = append(intervals, number)
		}
	}
	if len(intervals) == 0 {
		return DefaultRefreshInterval
	}
	sort.Float64s(intervals)
	var median float64
	if len(intervals)%2 == 1 {
		median = intervals[len(intervals)/2]
	} else {
		median = (intervals[len(intervals)/2-1] + intervals[len(intervals)/2]) / 2
	}
	return math.Min(MaxRefreshInterval, math.Max(MinRefreshInterval, median))
}

func copyMap(source map[string]any) map[string]any {
	out := make(map[string]any, len(source))
	for key, value := range source {
		out[key] = value
	}
	return out
}

func nodeEntry(proxy map[string]any, source string) map[string]any {
	name, _ := proxy["name"].(string)
	if name == "" {
		name = "unnamed"
	}
	return map[string]any{
		"name":    name,
		"source":  source,
		"_mihomo": copyMap(proxy),
	}
}

func entryCoarseKey(entry map[string]any) string {
	if inner, ok := entry["_mihomo"].(map[string]any); ok && inner != nil {
		return NodeKey(inner)
	}
	return ""
}

// PriorityKey extracts a source's numeric priority (default 1e9).
func PriorityKey(source map[string]any) float64 {
	value, ok := source["priority"]
	if !ok || value == nil {
		return 1e9
	}
	switch t := value.(type) {
	case float64:
		return t
	case int:
		return float64(t)
	case int64:
		return float64(t)
	case string:
		if parsed, err := strconv.ParseFloat(strings.TrimSpace(t), 64); err == nil {
			return parsed
		}
	}
	return 1e9
}

// MergeNodes merges refreshed proxies into the existing node list: manual
// entries are preserved/updated in place, refreshed sources are replaced,
// unrefreshed sources kept, then coarse duplicates are collapsed (manual wins).
func MergeNodes(existing []any, updates map[string][]map[string]any) []any {
	nodes := make([]map[string]any, 0, len(existing))
	for _, item := range existing {
		if entry, ok := item.(map[string]any); ok {
			nodes = append(nodes, copyMap(entry))
		}
	}
	manualIndex := map[string]int{}
	for index, entry := range nodes {
		if entry["source"] != Manual {
			continue
		}
		key := entryCoarseKey(entry)
		if key == "" {
			continue
		}
		if _, exists := manualIndex[key]; !exists {
			manualIndex[key] = index
		}
	}
	for _, proxy := range updates[Manual] {
		entry := nodeEntry(proxy, Manual)
		key := entryCoarseKey(entry)
		if index, exists := manualIndex[key]; exists && key != "" {
			nodes[index] = entry
		} else {
			if key != "" {
				manualIndex[key] = len(nodes)
			}
			nodes = append(nodes, entry)
		}
	}

	result := make([]map[string]any, 0, len(nodes))
	replaced := map[string]bool{}
	for _, entry := range nodes {
		source, _ := entry["source"].(string)
		if source != Manual {
			if proxies, ok := updates[source]; ok {
				if !replaced[source] {
					replaced[source] = true
					for _, proxy := range proxies {
						result = append(result, nodeEntry(proxy, source))
					}
				}
				continue
			}
		}
		result = append(result, entry)
	}
	sources := make([]string, 0, len(updates))
	for source := range updates {
		sources = append(sources, source)
	}
	sort.Strings(sources)
	for _, source := range sources {
		if source == Manual || replaced[source] {
			continue
		}
		for _, proxy := range updates[source] {
			result = append(result, nodeEntry(proxy, source))
		}
	}

	byKey := map[string]map[string]any{}
	noKey := []map[string]any{}
	for _, entry := range result {
		key := entryCoarseKey(entry)
		if key == "" {
			noKey = append(noKey, entry)
			continue
		}
		current, exists := byKey[key]
		if !exists || (entry["source"] == Manual && current["source"] != Manual) {
			byKey[key] = entry
		}
	}
	keys := make([]string, 0, len(byKey))
	for key := range byKey {
		keys = append(keys, key)
	}
	sort.Strings(keys)
	merged := make([]any, 0, len(noKey)+len(keys))
	for _, entry := range noKey {
		merged = append(merged, entry)
	}
	for _, key := range keys {
		merged = append(merged, byKey[key])
	}
	return merged
}

func nullableString(value string) any {
	if value == "" {
		return nil
	}
	return value
}

// AppendRefreshHistory appends one JSON line to the refresh history file.
func AppendRefreshHistory(path string, record RefreshRecord) (map[string]any, error) {
	entry := map[string]any{
		"ts":     record.TS,
		"source": record.Source,
		"total":  record.Total,
		"alive":  record.Alive,
		"reload": nullableString(record.Reload),
		"error":  nullableString(record.Error),
		"digest": nullableString(record.Digest),
	}
	if err := os.MkdirAll(filepath.Dir(path), 0o755); err != nil {
		return nil, err
	}
	var buffer bytes.Buffer
	encoder := json.NewEncoder(&buffer)
	encoder.SetEscapeHTML(false)
	if err := encoder.Encode(entry); err != nil {
		return nil, err
	}
	file, err := os.OpenFile(path, os.O_CREATE|os.O_APPEND|os.O_WRONLY, 0o600)
	if err != nil {
		return nil, err
	}
	defer file.Close()
	if _, err := file.Write(buffer.Bytes()); err != nil {
		return nil, err
	}
	return entry, nil
}

// RefreshIntervalSeconds reads net_config.refresh.interval_s with fallback.
func RefreshIntervalSeconds(netConfig map[string]any, def float64) float64 {
	if def <= 0 {
		def = 1800.0
	}
	refresh, ok := netConfig["refresh"].(map[string]any)
	if !ok || refresh == nil {
		return def
	}
	value, exists := refresh["interval_s"]
	if !exists {
		return def
	}
	if number, ok := toFloat(value); ok && number > 0 {
		return number
	}
	return def
}

func yamlMapToMap(value any) map[string]any {
	switch t := value.(type) {
	case map[string]any:
		return t
	case map[any]any:
		out := map[string]any{}
		for key, item := range t {
			if text, ok := key.(string); ok {
				out[text] = item
			}
		}
		return out
	}
	return nil
}

// ExtractProxies parses a subscription body: clash yaml (proxies list) or
// share links via linkparser.
func ExtractProxies(text string) []map[string]any {
	var document any
	if err := yaml.Unmarshal([]byte(text), &document); err == nil {
		if mapping := yamlMapToMap(document); mapping != nil {
			if raw, ok := mapping["proxies"].([]any); ok {
				proxies := make([]map[string]any, 0, len(raw))
				for _, item := range raw {
					if proxy := yamlMapToMap(item); proxy != nil {
						proxies = append(proxies, proxy)
					}
				}
				return proxies
			}
		}
	}
	result := linkparser.ParseText(text)
	proxies := make([]map[string]any, 0, len(result.Proxies))
	for _, proxy := range result.Proxies {
		proxies = append(proxies, proxy.ToMap())
	}
	return proxies
}

func expandUser(path string) string {
	if path == "~" || strings.HasPrefix(path, "~/") {
		if home, err := os.UserHomeDir(); err == nil {
			if path == "~" {
				return home
			}
			return filepath.Join(home, path[2:])
		}
	}
	return path
}

// ReadFileSource reads a local subscription file.
func ReadFileSource(path string) (string, error) {
	data, err := os.ReadFile(expandUser(path))
	if err != nil {
		return "", err
	}
	return string(data), nil
}

func isHTTPS(rawURL string) bool {
	parsed, err := url.Parse(rawURL)
	return err == nil && strings.EqualFold(parsed.Scheme, "https")
}

// ValidateURLSource validates a url source entry, returning (url, insecure).
func ValidateURLSource(source map[string]any, sourceID string) (string, bool, error) {
	rawURL := stringOf(source["url"])
	if rawURL == "" {
		return "", false, fmt.Errorf("subscription source %q 缺少 url", sourceID)
	}
	insecure := false
	if value, ok := source["insecure"].(bool); ok {
		insecure = value
	}
	if !isHTTPS(rawURL) && !insecure {
		return "", false, fmt.Errorf("subscription source %q 使用非 https URL（明文 HTTP 有 MITM 风险）；如确需放行请在该源显式设置 insecure: true", sourceID)
	}
	return rawURL, insecure, nil
}

// FetchURLSource downloads a subscription body; plain HTTP is rejected unless
// insecure is true, and redirects to non-https are rejected likewise.
func FetchURLSource(rawURL string, timeout float64, insecure bool) (string, error) {
	if !isHTTPS(rawURL) && !insecure {
		return "", fmt.Errorf("non-https subscription url rejected（需显式 insecure: true）")
	}
	if timeout <= 0 {
		timeout = 10.0
	}
	client := &http.Client{Timeout: time.Duration(timeout * float64(time.Second))}
	response, err := client.Get(rawURL)
	if err != nil {
		return "", err
	}
	defer response.Body.Close()
	if !insecure && response.Request != nil && response.Request.URL != nil && !isHTTPS(response.Request.URL.String()) {
		return "", fmt.Errorf("subscription redirect to non-https rejected: %s", response.Request.URL.String())
	}
	if response.StatusCode < 200 || response.StatusCode >= 300 {
		return "", fmt.Errorf("subscription fetch failed: HTTP %d", response.StatusCode)
	}
	data, err := io.ReadAll(response.Body)
	if err != nil {
		return "", err
	}
	return string(data), nil
}

// SelectSource picks the highest-priority source that yields at least one
// proxy; returns ("", nil, "") when none is available.
func SelectSource(netConfig map[string]any, timeout float64, fetchURL func(url string, timeout float64, insecure bool) (string, error)) (string, []map[string]any, string) {
	if timeout <= 0 {
		timeout = 10.0
	}
	rawSources, _ := netConfig["sources"].([]any)
	sources := make([]map[string]any, 0, len(rawSources))
	for _, item := range rawSources {
		if mapping, ok := item.(map[string]any); ok {
			sources = append(sources, mapping)
		}
	}
	sort.SliceStable(sources, func(i, j int) bool { return PriorityKey(sources[i]) < PriorityKey(sources[j]) })
	for _, source := range sources {
		kind := strings.ToLower(stringOf(source["kind"]))
		sourceID := stringOf(source["id"])
		if sourceID == "" {
			sourceID = kind
		}
		var text string
		var err error
		switch kind {
		case "file":
			text, err = ReadFileSource(stringOf(source["path"]))
		case "url":
			var rawURL string
			var insecure bool
			rawURL, insecure, err = ValidateURLSource(source, sourceID)
			if err == nil {
				if fetchURL != nil {
					text, err = fetchURL(rawURL, timeout, insecure)
				} else {
					text, err = FetchURLSource(rawURL, timeout, insecure)
				}
			}
		default:
			continue
		}
		if err != nil {
			continue
		}
		proxies := ExtractProxies(text)
		digest := sha256Hex(text)
		if len(proxies) > 0 {
			return sourceID, proxies, digest
		}
	}
	return "", nil, ""
}

func toOrderedValue(value any) any {
	switch t := value.(type) {
	case map[string]any:
		ordered := genconfig.NewOrderedMap()
		keys := make([]string, 0, len(t))
		for key := range t {
			keys = append(keys, key)
		}
		sort.Strings(keys)
		for _, key := range keys {
			ordered.Set(key, toOrderedValue(t[key]))
		}
		return ordered
	case []any:
		out := make([]any, 0, len(t))
		for _, item := range t {
			out = append(out, toOrderedValue(item))
		}
		return out
	default:
		return value
	}
}

func toOrdered(value any) *genconfig.OrderedMap {
	if value == nil {
		return nil
	}
	if ordered, ok := toOrderedValue(value).(*genconfig.OrderedMap); ok {
		return ordered
	}
	return nil
}

func defaultValidate(tmpPath string, config, state map[string]any, mihomoBin string, _ float64) (map[string]any, error) {
	result, err := genconfig.ValidateConfig(toOrdered(config), toOrdered(state), tmpPath, mihomoBin)
	if err != nil {
		return nil, err
	}
	return map[string]any{"ok": result.OK, "output": result.Output}, nil
}

func defaultReload(tmpPath, baseURL, secret string, _ float64) error {
	client := ctlclient.NewClient(baseURL, secret)
	_, err := client.Put("/configs?force=true", map[string]any{"path": tmpPath})
	return err
}

func truncate(text string, limit int) string {
	runes := []rune(text)
	if len(runes) <= limit {
		return text
	}
	return string(runes[:limit])
}

// RefreshSubscriptions runs one subscription refresh: select source → merge
// nodes → validate → hot reload (rename + save config) → on failure fallback
// restart → append history. The result map mirrors the Python return dict.
func RefreshSubscriptions(netConfig map[string]any, opts RefreshOptions) (map[string]any, error) {
	ts := float64(time.Now().UnixNano()) / 1e9
	if opts.Now != nil {
		ts = *opts.Now
	}
	timeout := opts.Timeout
	if timeout <= 0 {
		timeout = 15.0
	}
	validateFn := opts.Validate
	if validateFn == nil {
		validateFn = defaultValidate
	}
	reloadFn := opts.Reload
	if reloadFn == nil {
		reloadFn = defaultReload
	}
	sourceID, proxies, digest := SelectSource(netConfig, timeout, opts.FetchURL)
	total := len(proxies)
	if sourceID == "" {
		message := "no available subscription source"
		record, err := AppendRefreshHistory(opts.HistoryPath, RefreshRecord{
			TS: ts, Source: "", Total: 0, Alive: 0, Error: message,
		})
		if err != nil {
			return nil, err
		}
		return map[string]any{
			"ok": false, "source": nil, "total": 0, "alive": 0, "reload": nil,
			"error": message, "path": opts.MihomoYAML, "record": record,
		}, nil
	}

	config, err := store.LoadConfig(opts.StoreConfigPath, false)
	if err != nil {
		return nil, err
	}
	existing, _ := config["nodes"].([]any)
	merged := MergeNodes(existing, map[string][]map[string]any{sourceID: proxies})
	config = copyMap(config)
	config["nodes"] = merged

	target := opts.MihomoYAML
	if err := os.MkdirAll(filepath.Dir(target), 0o755); err != nil {
		return nil, err
	}
	tempFile, err := os.CreateTemp(filepath.Dir(target), "*.yaml")
	if err != nil {
		return nil, err
	}
	tmpPath := tempFile.Name()
	_ = tempFile.Close()
	_ = os.Chmod(tmpPath, 0o600)

	errorMessage := ""
	reloadMode := ""
	verdict, validateErr := validateFn(tmpPath, config, opts.State, opts.MihomoBin, timeout)
	if validateErr != nil {
		errorMessage = fmt.Sprintf("刷新异常：%v", validateErr)
	} else if ok, _ := verdict["ok"].(bool); !ok {
		output := stringOf(verdict["output"])
		errorMessage = "mihomo -t 校验失败：" + truncate(output, 200)
	} else {
		if reloadErr := reloadFn(tmpPath, opts.BaseURL, opts.Secret, timeout); reloadErr != nil {
			errorMessage = fmt.Sprintf("热载失败：%v", reloadErr)
		} else {
			reloadMode = "hot"
			if renameErr := os.Rename(tmpPath, target); renameErr != nil {
				errorMessage = fmt.Sprintf("热载失败：%v", renameErr)
				reloadMode = ""
			} else {
				_, _ = store.SaveConfig(config, opts.StoreConfigPath)
			}
		}
	}
	if _, statErr := os.Stat(tmpPath); statErr == nil {
		_ = os.Remove(tmpPath)
	}

	restarted := false
	if errorMessage != "" && opts.ProcessHandle != nil {
		next, restartErr := process.RestartMihomo(opts.ProcessHandle, target, opts.MihomoBin)
		if restartErr != nil {
			errorMessage += fmt.Sprintf("（回退失败：%v）", restartErr)
		} else {
			if opts.OnRestart != nil {
				opts.OnRestart(next)
			}
			errorMessage += "（已回退重启）"
			restarted = true
		}
	}
	alive := total
	if errorMessage != "" {
		alive = 0
	}
	record, err := AppendRefreshHistory(opts.HistoryPath, RefreshRecord{
		TS: ts, Source: sourceID, Total: total, Alive: alive,
		Reload: reloadMode, Error: errorMessage, Digest: digest,
	})
	if err != nil {
		return nil, err
	}
	return map[string]any{
		"ok":        errorMessage == "",
		"source":    sourceID,
		"total":     total,
		"alive":     alive,
		"reload":    nullableString(reloadMode),
		"error":     nullableString(errorMessage),
		"digest":    digest,
		"restarted": restarted,
		"path":      target,
		"record":    record,
	}, nil
}
