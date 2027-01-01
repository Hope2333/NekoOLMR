// Package nodeguard is the Go port of net/nodeguard.py: two-level node health
// probing through the mihomo external controller, a latency-sorted backup pool,
// single-flight pool:auto resolution, pre-use checks and budget/unhealthy TTL
// windows.
package nodeguard

import (
	"fmt"
	"sort"
	"strings"
	"sync"
	"time"

	"neko-olmr/go/internal/ctlclient"
	omllog "neko-olmr/go/internal/log"
	"neko-olmr/go/internal/store"
)

const (
	// L1TimeoutMs is the delay probe timeout in milliseconds.
	L1TimeoutMs = 5000
	// L1URL is the delay probe target URL.
	L1URL = "https://www.gstatic.com/generate_204"
	// PoolSize is the default backup pool capacity.
	PoolSize = 5
	// FreeTierRotateTTL is the default FreeTier budget recovery window (seconds).
	FreeTierRotateTTL = 3600.0
	// DefaultUnhealthyTTL is the default failover unhealthy window (seconds).
	DefaultUnhealthyTTL = 60.0
)

var healthLog = omllog.MustGetLogger("health")

// Controller is the subset of ctlclient.Client used by nodeguard.
type Controller interface {
	Get(path string) (map[string]any, error)
	GetProxies() (map[string]any, error)
	PutProxy(name, proxyName string) error
}

// ProbeResult is the outcome of one probe.
type ProbeResult struct {
	NodeName  string
	OK        bool
	LatencyMs *int
	Error     string
}

// NodeHealth is the health record of a single candidate node.
type NodeHealth struct {
	NodeName  string
	State     string // unknown | alive | dead
	LatencyMs *int
	FailCount int
	LastProbe float64
}

// PoolUnavailable is raised when a pool:auto/chain binding has no usable node.
type PoolUnavailable struct{ Message string }

func (e *PoolUnavailable) Error() string { return e.Message }

// DelayPath builds the mihomo delay endpoint path with percent-encoded node
// name and URL (Python quote(safe="") semantics).
func DelayPath(nodeName string) string {
	return fmt.Sprintf("/proxies/%s/delay?timeout=%d&url=%s", pythonQuote(nodeName), L1TimeoutMs, pythonQuote(L1URL))
}

func pythonQuote(text string) string {
	var builder strings.Builder
	for i := 0; i < len(text); i++ {
		c := text[i]
		if (c >= 'a' && c <= 'z') || (c >= 'A' && c <= 'Z') || (c >= '0' && c <= '9') || c == '_' || c == '.' || c == '-' || c == '~' {
			builder.WriteByte(c)
		} else {
			builder.WriteString(fmt.Sprintf("%%%02X", c))
		}
	}
	return builder.String()
}

// L1Probe performs a light delay probe and returns the latency or error.
func L1Probe(client Controller, nodeName string) ProbeResult {
	data, err := client.Get(DelayPath(nodeName))
	if err != nil {
		return ProbeResult{NodeName: nodeName, OK: false, Error: err.Error()}
	}
	if delay, ok := numericDelay(data["delay"]); ok {
		value := int(delay)
		return ProbeResult{NodeName: nodeName, OK: true, LatencyMs: &value}
	}
	return ProbeResult{NodeName: nodeName, OK: false, Error: fmt.Sprintf("delay 响应异常：%v", data)}
}

func numericDelay(value any) (float64, bool) {
	switch v := value.(type) {
	case float64:
		if v >= 0 {
			return v, true
		}
	case float32:
		if v >= 0 {
			return float64(v), true
		}
	case int:
		if v >= 0 {
			return float64(v), true
		}
	case int64:
		if v >= 0 {
			return float64(v), true
		}
	case int32:
		if v >= 0 {
			return float64(v), true
		}
	}
	return 0, false
}

func findSelectorGroup(client Controller, nodeName string) string {
	proxies, err := client.GetProxies()
	if err != nil {
		return ""
	}
	rawProxies, _ := proxies["proxies"].(map[string]any)
	for name, rawInfo := range rawProxies {
		info, ok := rawInfo.(map[string]any)
		if !ok {
			continue
		}
		if info["type"] != "Selector" {
			continue
		}
		all, _ := info["all"].([]any)
		for _, candidate := range all {
			if text, ok := candidate.(string); ok && text == nodeName {
				return name
			}
		}
	}
	return ""
}

// L2Probe selects the node in its Selector group and then runs an L1 probe
// through the node's exit.
func L2Probe(client Controller, nodeName string) ProbeResult {
	group := findSelectorGroup(client, nodeName)
	if group == "" {
		return ProbeResult{NodeName: nodeName, OK: false, Error: fmt.Sprintf("节点 %s 不在任何 Selector 组", nodeName)}
	}
	if err := client.PutProxy(group, nodeName); err != nil {
		return ProbeResult{NodeName: nodeName, OK: false, Error: fmt.Sprintf("选中 %s → %s 失败：%v", group, nodeName, err)}
	}
	return L1Probe(client, nodeName)
}

// GuardOptions configures NodeGuard.
type GuardOptions struct {
	PoolSize      int
	ProbeInterval int
	Clock         func() float64 // monotonic clock for TTL windows
	WallClock     func() float64 // wall clock for epoch export
}

type poolCall struct {
	done chan struct{}
	node string
	err  error
}

// NodeGuard maintains the backup pool and resolves bindings.
type NodeGuard struct {
	client        Controller
	bindings      map[string]any
	poolSize      int
	probeInterval int
	clock         func() float64
	wallClock     func() float64

	mu            sync.Mutex
	candidates    map[string]*NodeHealth
	firstUseDone  map[string]bool
	unhealthy     map[string]float64
	budget        map[string]float64
	inflight      map[string]*poolCall
	resolvePoolFn func(bindingName string) (string, error)
}

// NewNodeGuard creates a guard. bindings maps binding name to {"node": ...}.
func NewNodeGuard(client Controller, bindings map[string]any, opts GuardOptions) *NodeGuard {
	if bindings == nil {
		bindings = map[string]any{}
	}
	poolSize := opts.PoolSize
	if poolSize <= 0 {
		poolSize = PoolSize
	}
	probeInterval := opts.ProbeInterval
	if probeInterval <= 0 {
		probeInterval = 600
	}
	clock := opts.Clock
	if clock == nil {
		clock = func() float64 { return float64(time.Now().UnixNano()) / 1e9 }
	}
	wallClock := opts.WallClock
	if wallClock == nil {
		wallClock = func() float64 { return float64(time.Now().UnixNano()) / 1e9 }
	}
	guard := &NodeGuard{
		client:        client,
		bindings:      bindings,
		poolSize:      poolSize,
		probeInterval: probeInterval,
		clock:         clock,
		wallClock:     wallClock,
		candidates:    map[string]*NodeHealth{},
		firstUseDone:  map[string]bool{},
		unhealthy:     map[string]float64{},
		budget:        map[string]float64{},
		inflight:      map[string]*poolCall{},
	}
	guard.resolvePoolFn = guard.resolvePool
	return guard
}

// Client returns the external-controller client.
func (g *NodeGuard) Client() Controller { return g.client }

// SetResolvePool overrides the pool resolver (test seam).
func (g *NodeGuard) SetResolvePool(fn func(bindingName string) (string, error)) {
	g.mu.Lock()
	defer g.mu.Unlock()
	g.resolvePoolFn = fn
}

// RegisterNode registers a candidate node (idempotent).
func (g *NodeGuard) RegisterNode(nodeName string) {
	g.mu.Lock()
	defer g.mu.Unlock()
	if _, ok := g.candidates[nodeName]; !ok {
		g.candidates[nodeName] = &NodeHealth{NodeName: nodeName, State: "unknown"}
	}
}

// PoolNodes returns up to poolSize alive nodes sorted by latency ascending.
func (g *NodeGuard) PoolNodes() []string {
	g.mu.Lock()
	defer g.mu.Unlock()
	now := g.clock()
	for name, expiry := range g.unhealthy {
		if expiry <= now {
			delete(g.unhealthy, name)
		}
	}
	for name, expiry := range g.budget {
		if expiry <= now {
			delete(g.budget, name)
		}
	}
	alive := make([]*NodeHealth, 0, len(g.candidates))
	for _, health := range g.candidates {
		if health.State != "alive" {
			continue
		}
		if _, bad := g.unhealthy[health.NodeName]; bad {
			continue
		}
		if _, limited := g.budget[health.NodeName]; limited {
			continue
		}
		alive = append(alive, health)
	}
	sort.SliceStable(alive, func(i, j int) bool {
		li, lj := 1_000_000_000, 1_000_000_000
		if alive[i].LatencyMs != nil {
			li = *alive[i].LatencyMs
		}
		if alive[j].LatencyMs != nil {
			lj = *alive[j].LatencyMs
		}
		if li != lj {
			return li < lj
		}
		return alive[i].NodeName < alive[j].NodeName
	})
	if len(alive) > g.poolSize {
		alive = alive[:g.poolSize]
	}
	names := make([]string, 0, len(alive))
	for _, health := range alive {
		names = append(names, health.NodeName)
	}
	return names
}

// MaintainPool probes every candidate with L1 and returns the pool.
func (g *NodeGuard) MaintainPool() []string {
	g.mu.Lock()
	names := make([]string, 0, len(g.candidates))
	for name := range g.candidates {
		names = append(names, name)
	}
	g.mu.Unlock()
	for _, name := range names {
		g.ProbeL1(name)
	}
	return g.PoolNodes()
}

// MarkUnhealthy marks a registered node unavailable for ttl seconds.
func (g *NodeGuard) MarkUnhealthy(nodeName string, ttl float64) {
	if ttl <= 0 {
		ttl = DefaultUnhealthyTTL
	}
	g.mu.Lock()
	defer g.mu.Unlock()
	if _, ok := g.candidates[nodeName]; !ok {
		return
	}
	g.unhealthy[nodeName] = g.clock() + ttl
}

// MarkBudgetExhausted marks a registered node's budget exhausted for ttl seconds.
func (g *NodeGuard) MarkBudgetExhausted(nodeName string, ttl float64) {
	if ttl <= 0 {
		ttl = FreeTierRotateTTL
	}
	g.mu.Lock()
	defer g.mu.Unlock()
	if _, ok := g.candidates[nodeName]; !ok {
		return
	}
	g.budget[nodeName] = g.clock() + ttl
}

// BudgetExhaustedUntil exports {node: epoch seconds} for active budget windows.
func (g *NodeGuard) BudgetExhaustedUntil() map[string]float64 {
	g.mu.Lock()
	defer g.mu.Unlock()
	now := g.clock()
	result := map[string]float64{}
	for name, expiry := range g.budget {
		if expiry > now {
			result[name] = g.wallClock() + (expiry - now)
		}
	}
	return result
}

func (g *NodeGuard) record(nodeName string, result ProbeResult) {
	g.mu.Lock()
	health, ok := g.candidates[nodeName]
	if !ok {
		health = &NodeHealth{NodeName: nodeName, State: "unknown"}
		g.candidates[nodeName] = health
	}
	health.LastProbe = g.clock()
	if result.OK {
		health.State = "alive"
		health.LatencyMs = result.LatencyMs
		health.FailCount = 0
	} else {
		health.FailCount++
		health.State = "dead"
	}
	g.mu.Unlock()
	latency := any(nil)
	if result.LatencyMs != nil {
		latency = *result.LatencyMs
	}
	status := "fail"
	if result.OK {
		status = "ok"
	}
	healthLog.Info(fmt.Sprintf("probe node=%s ok=%v latency=%v", nodeName, result.OK, latency),
		"node", nodeName, "status", status, "latency", latency)
}

// ProbeL1 runs an L1 probe and updates the health record.
func (g *NodeGuard) ProbeL1(nodeName string) ProbeResult {
	g.RegisterNode(nodeName)
	result := L1Probe(g.client, nodeName)
	g.record(nodeName, result)
	return result
}

// ProbeL2 runs an L2 probe and updates the health record.
func (g *NodeGuard) ProbeL2(nodeName string) ProbeResult {
	g.RegisterNode(nodeName)
	result := L2Probe(g.client, nodeName)
	g.record(nodeName, result)
	return result
}

// PreUseCheck runs L1 and reports whether the node passed.
func (g *NodeGuard) PreUseCheck(nodeName string) bool {
	return g.ProbeL1(nodeName).OK
}

// FirstUseCheck runs L2 once per node on first use.
func (g *NodeGuard) FirstUseCheck(nodeName string) bool {
	g.mu.Lock()
	if g.firstUseDone[nodeName] {
		g.mu.Unlock()
		return true
	}
	g.mu.Unlock()
	result := g.ProbeL2(nodeName)
	if result.OK {
		g.mu.Lock()
		g.firstUseDone[nodeName] = true
		g.mu.Unlock()
	}
	return result.OK
}

func (g *NodeGuard) bindingNode(bindingName string) string {
	raw, ok := g.bindings[bindingName]
	if !ok {
		return ""
	}
	binding, ok := raw.(map[string]any)
	if !ok {
		return ""
	}
	node, _ := binding["node"].(string)
	return node
}

// ResolveBinding resolves a binding's node, supporting chains and pool:auto.
func (g *NodeGuard) ResolveBinding(bindingName string) (string, error) {
	node := g.bindingNode(bindingName)
	if strings.Contains(node, "|") {
		return g.resolveChain(bindingName, node)
	}
	if node == store.PoolAuto {
		return g.poolHeadSingleflight(bindingName)
	}
	if node != "" {
		g.mu.Lock()
		expiry, limited := g.budget[node]
		now := g.clock()
		g.mu.Unlock()
		if limited && expiry > now {
			return "", &PoolUnavailable{Message: fmt.Sprintf("binding=%s 节点 %s budget 耗尽", bindingName, node)}
		}
	}
	return node, nil
}

func (g *NodeGuard) poolHeadSingleflight(bindingName string) (string, error) {
	g.mu.Lock()
	if call, ok := g.inflight[bindingName]; ok {
		g.mu.Unlock()
		<-call.done
		return call.node, call.err
	}
	call := &poolCall{done: make(chan struct{})}
	g.inflight[bindingName] = call
	resolver := g.resolvePoolFn
	g.mu.Unlock()

	node, err := resolver(bindingName)

	g.mu.Lock()
	call.node, call.err = node, err
	if current, ok := g.inflight[bindingName]; ok && current == call {
		delete(g.inflight, bindingName)
	}
	close(call.done)
	g.mu.Unlock()
	return node, err
}

func (g *NodeGuard) resolveChain(bindingName, chain string) (string, error) {
	last := ""
	for _, segment := range strings.Split(chain, "|") {
		segment = strings.TrimSpace(segment)
		if segment == store.DirectBinding {
			return store.DirectBinding, nil
		}
		if segment == store.PoolAuto {
			node, err := g.poolHeadSingleflight(bindingName)
			if err == nil {
				return node, nil
			}
			last = err.Error()
			continue
		}
		if segment != "" {
			g.mu.Lock()
			expiry, limited := g.budget[segment]
			now := g.clock()
			g.mu.Unlock()
			if limited && expiry > now {
				continue
			}
			return segment, nil
		}
	}
	message := fmt.Sprintf("binding=%s 链式绑定全部耗尽：%q", bindingName, chain)
	if last != "" {
		message += fmt.Sprintf("（%s）", last)
	}
	return "", &PoolUnavailable{Message: message}
}

func (g *NodeGuard) resolvePool(bindingName string) (string, error) {
	pool := g.PoolNodes()
	if len(pool) == 0 {
		return "", &PoolUnavailable{Message: fmt.Sprintf("binding=%s 池空（无可用节点）", bindingName)}
	}
	return pool[0], nil
}

// Refresh idempotently switches every pool:auto binding to the pool head.
func (g *NodeGuard) Refresh() {
	g.mu.Lock()
	names := make([]string, 0, len(g.bindings))
	for name := range g.bindings {
		names = append(names, name)
	}
	g.mu.Unlock()
	for _, bindingName := range names {
		raw := g.bindings[bindingName]
		binding, ok := raw.(map[string]any)
		if !ok || binding["node"] != store.PoolAuto {
			continue
		}
		node, err := g.ResolveBinding(bindingName)
		if err != nil {
			healthLog.Info(fmt.Sprintf("refresh skip binding=%s reason=pool_empty", bindingName),
				"node", bindingName, "status", "fail", "event", "refresh_skip")
			continue
		}
		if err := g.client.PutProxy(bindingName, node); err != nil {
			healthLog.Warn(fmt.Sprintf("refresh binding=%s put failed (%v), continue", bindingName, err),
				"node", bindingName, "status", "fail", "event", "refresh_put_fail")
			continue
		}
		healthLog.Info(fmt.Sprintf("refresh binding=%s node=%s", bindingName, node),
			"node", node, "status", "ok", "event", "refresh")
	}
}

// 确保 ctlclient.Client 实现 Controller 接口（编译期断言）。
var _ Controller = (*ctlclient.Client)(nil)
