package nodeguard

import (
	"fmt"
	"strings"
	"sync"
	"sync/atomic"
	"testing"
	"time"
)

type mockClient struct {
	mu          sync.Mutex
	delays      map[string]int
	proxies     map[string]any
	failDelay   bool
	failPut     bool
	failProxies bool
	putCalls    [][2]string
	getCalls    []string
}

func newMock(delays map[string]int, proxies map[string]any) *mockClient {
	if proxies == nil {
		proxies = map[string]any{"proxies": map[string]any{"GLOBAL": map[string]any{"type": "Selector", "all": []any{}}}}
	}
	return &mockClient{delays: delays, proxies: proxies}
}

func selectorProxies(nodes ...string) map[string]any {
	all := make([]any, 0, len(nodes))
	for _, n := range nodes {
		all = append(all, n)
	}
	return map[string]any{"proxies": map[string]any{"GLOBAL": map[string]any{"type": "Selector", "all": all}}}
}

func (m *mockClient) Get(path string) (map[string]any, error) {
	m.mu.Lock()
	defer m.mu.Unlock()
	m.getCalls = append(m.getCalls, path)
	if strings.Contains(path, "/delay") {
		if m.failDelay {
			return nil, fmt.Errorf("delay 探测失败（节点不可达）")
		}
		rest := strings.SplitN(path, "/proxies/", 2)[1]
		node := strings.SplitN(rest, "/delay", 2)[0]
		delay, ok := m.delays[node]
		if !ok {
			return nil, fmt.Errorf("节点 %s 不可用", node)
		}
		return map[string]any{"delay": delay}, nil
	}
	if path == "/proxies" {
		return m.proxies, nil
	}
	return map[string]any{}, nil
}

func (m *mockClient) GetProxies() (map[string]any, error) {
	m.mu.Lock()
	defer m.mu.Unlock()
	if m.failProxies {
		return nil, fmt.Errorf("get_proxies 失败")
	}
	return m.proxies, nil
}

func (m *mockClient) PutProxy(name, proxyName string) error {
	m.mu.Lock()
	defer m.mu.Unlock()
	if m.failPut {
		return fmt.Errorf("put_proxy 失败")
	}
	m.putCalls = append(m.putCalls, [2]string{name, proxyName})
	return nil
}

func TestL1ProbeSuccessAndTimeout(t *testing.T) {
	client := newMock(map[string]int{"node-a": 42}, nil)
	result := L1Probe(client, "node-a")
	if !result.OK || result.LatencyMs == nil || *result.LatencyMs != 42 || result.Error != "" {
		t.Fatalf("unexpected result: %+v", result)
	}
	if !strings.Contains(client.getCalls[0], "/proxies/node-a/delay") || !strings.Contains(client.getCalls[0], "timeout=5000") {
		t.Fatalf("unexpected delay path: %s", client.getCalls[0])
	}
	if !strings.Contains(client.getCalls[0], "url=https%3A%2F%2Fwww.gstatic.com%2Fgenerate_204") {
		t.Fatalf("url not percent-encoded: %s", client.getCalls[0])
	}

	bad := newMock(map[string]int{}, nil)
	bad.failDelay = true
	failed := L1Probe(bad, "node-a")
	if failed.OK || failed.LatencyMs != nil || failed.Error == "" {
		t.Fatalf("unexpected failed result: %+v", failed)
	}
}

func TestL1ProbeAbnormalDelayPayload(t *testing.T) {
	client := &staticClient{delay: "not-a-number"}
	result := L1Probe(client, "node-a")
	if result.OK || result.Error == "" {
		t.Fatalf("expected abnormal delay error, got %+v", result)
	}
}

type staticClient struct {
	delay any
}

func (s *staticClient) Get(string) (map[string]any, error) {
	return map[string]any{"delay": s.delay}, nil
}
func (s *staticClient) GetProxies() (map[string]any, error) { return map[string]any{}, nil }
func (s *staticClient) PutProxy(string, string) error       { return nil }

func TestL2ProbeSuccess(t *testing.T) {
	client := newMock(map[string]int{"node-a": 88}, selectorProxies("node-a", "node-b"))
	result := L2Probe(client, "node-a")
	if !result.OK || result.LatencyMs == nil || *result.LatencyMs != 88 {
		t.Fatalf("unexpected result: %+v", result)
	}
	if len(client.putCalls) != 1 || client.putCalls[0] != [2]string{"GLOBAL", "node-a"} {
		t.Fatalf("unexpected put calls: %v", client.putCalls)
	}
}

func TestL2ProbeNodeNotInSelector(t *testing.T) {
	client := newMock(map[string]int{"node-a": 88}, selectorProxies("other"))
	result := L2Probe(client, "node-a")
	if result.OK || !strings.Contains(result.Error, "不在任何 Selector 组") {
		t.Fatalf("unexpected result: %+v", result)
	}
}

func TestL2ProbePutFailure(t *testing.T) {
	client := newMock(map[string]int{"node-a": 88}, selectorProxies("node-a"))
	client.failPut = true
	result := L2Probe(client, "node-a")
	if result.OK || !strings.Contains(result.Error, "选中 GLOBAL → node-a 失败") {
		t.Fatalf("unexpected result: %+v", result)
	}
}

func TestSingleFlightResolvePoolOnce(t *testing.T) {
	client := newMock(map[string]int{"node-a": 10}, nil)
	guard := NewNodeGuard(client, map[string]any{"muse": map[string]any{"node": "pool:auto"}}, GuardOptions{})
	var calls int32
	guard.SetResolvePool(func(string) (string, error) {
		atomic.AddInt32(&calls, 1)
		time.Sleep(10 * time.Millisecond)
		return "node-a", nil
	})
	var wait sync.WaitGroup
	results := make([]string, 5)
	for i := 0; i < 5; i++ {
		i := i
		wait.Add(1)
		go func() {
			defer wait.Done()
			node, err := guard.ResolveBinding("muse")
			if err != nil {
				t.Errorf("ResolveBinding: %v", err)
				return
			}
			results[i] = node
		}()
	}
	wait.Wait()
	for _, result := range results {
		if result != "node-a" {
			t.Fatalf("unexpected result %q", result)
		}
	}
	if atomic.LoadInt32(&calls) != 1 {
		t.Fatalf("expected single resolve, got %d", calls)
	}
}

func TestPoolAutoSelectLowestLatency(t *testing.T) {
	client := newMock(map[string]int{"node-a": 50, "node-b": 30}, nil)
	guard := NewNodeGuard(client, map[string]any{"muse": map[string]any{"node": "pool:auto"}}, GuardOptions{})
	guard.RegisterNode("node-a")
	guard.RegisterNode("node-b")
	guard.ProbeL1("node-a")
	guard.ProbeL1("node-b")
	node, err := guard.ResolveBinding("muse")
	if err != nil || node != "node-b" {
		t.Fatalf("ResolveBinding = %q, %v", node, err)
	}
}

func TestPoolAutoEmptyRaises(t *testing.T) {
	client := newMock(map[string]int{}, nil)
	guard := NewNodeGuard(client, map[string]any{"muse": map[string]any{"node": "pool:auto"}}, GuardOptions{})
	if _, err := guard.ResolveBinding("muse"); err == nil {
		t.Fatalf("expected PoolUnavailable")
	} else if _, ok := err.(*PoolUnavailable); !ok {
		t.Fatalf("expected *PoolUnavailable, got %T", err)
	}
}

func TestPreUseCheck(t *testing.T) {
	client := newMock(map[string]int{"node-a": 20}, nil)
	guard := NewNodeGuard(client, nil, GuardOptions{})
	if !guard.PreUseCheck("node-a") {
		t.Fatalf("expected node-a to pass")
	}
	client.failDelay = true
	if guard.PreUseCheck("node-b") {
		t.Fatalf("expected node-b to fail")
	}
}

func TestFirstUseCheckRunsL2Once(t *testing.T) {
	client := newMock(map[string]int{"node-a": 66}, selectorProxies("node-a"))
	guard := NewNodeGuard(client, nil, GuardOptions{})
	if !guard.FirstUseCheck("node-a") {
		t.Fatalf("first check should pass")
	}
	if len(client.putCalls) != 1 || client.putCalls[0] != [2]string{"GLOBAL", "node-a"} {
		t.Fatalf("unexpected put calls: %v", client.putCalls)
	}
	if !guard.FirstUseCheck("node-a") {
		t.Fatalf("second check should pass")
	}
	if len(client.putCalls) != 1 {
		t.Fatalf("expected only one L2 selection, got %d", len(client.putCalls))
	}
	bad := newMock(map[string]int{}, selectorProxies("node-b"))
	bad.failDelay = true
	guard2 := NewNodeGuard(bad, nil, GuardOptions{})
	if guard2.FirstUseCheck("node-b") {
		t.Fatalf("expected failure")
	}
}

func TestPoolKeepsTopFive(t *testing.T) {
	delays := map[string]int{}
	for i := 1; i <= 7; i++ {
		delays[fmt.Sprintf("node-%d", i)] = i * 10
	}
	client := newMock(delays, nil)
	guard := NewNodeGuard(client, nil, GuardOptions{PoolSize: 5})
	for i := 1; i <= 7; i++ {
		name := fmt.Sprintf("node-%d", i)
		guard.RegisterNode(name)
		guard.ProbeL1(name)
	}
	pool := guard.PoolNodes()
	want := []string{"node-1", "node-2", "node-3", "node-4", "node-5"}
	if len(pool) != 5 {
		t.Fatalf("pool = %v", pool)
	}
	for i := range want {
		if pool[i] != want[i] {
			t.Fatalf("pool = %v, want %v", pool, want)
		}
	}
}

func TestMaintainPoolProbesAll(t *testing.T) {
	client := newMock(map[string]int{"A": 30, "B": 40}, nil)
	guard := NewNodeGuard(client, nil, GuardOptions{})
	guard.RegisterNode("A")
	guard.RegisterNode("B")
	pool := guard.MaintainPool()
	if len(pool) != 2 || pool[0] != "A" || pool[1] != "B" {
		t.Fatalf("pool = %v", pool)
	}
}

func TestChainResolutionFirstAvailable(t *testing.T) {
	client := newMock(map[string]int{"A": 30, "B": 40}, nil)
	guard := NewNodeGuard(client, map[string]any{"muse": map[string]any{"node": "A|B"}}, GuardOptions{})
	guard.RegisterNode("A")
	guard.RegisterNode("B")
	if node, err := guard.ResolveBinding("muse"); err != nil || node != "A" {
		t.Fatalf("ResolveBinding = %q, %v", node, err)
	}
	guard.MarkBudgetExhausted("A", 3600)
	if node, err := guard.ResolveBinding("muse"); err != nil || node != "B" {
		t.Fatalf("ResolveBinding = %q, %v", node, err)
	}
}

func TestChainDirectTail(t *testing.T) {
	client := newMock(map[string]int{"A": 30}, nil)
	guard := NewNodeGuard(client, map[string]any{"muse": map[string]any{"node": "A|direct"}}, GuardOptions{})
	guard.RegisterNode("A")
	if node, err := guard.ResolveBinding("muse"); err != nil || node != "A" {
		t.Fatalf("ResolveBinding = %q, %v", node, err)
	}
	guard.MarkBudgetExhausted("A", 3600)
	if node, err := guard.ResolveBinding("muse"); err != nil || node != "direct" {
		t.Fatalf("ResolveBinding = %q, %v", node, err)
	}
}

func TestChainPoolAutoSegment(t *testing.T) {
	client := newMock(map[string]int{"A": 30}, nil)
	guard := NewNodeGuard(client, map[string]any{"muse": map[string]any{"node": "pool:auto|direct"}}, GuardOptions{})
	if node, err := guard.ResolveBinding("muse"); err != nil || node != "direct" {
		t.Fatalf("empty pool chain should fall back to direct: %q %v", node, err)
	}
	guard.RegisterNode("A")
	guard.ProbeL1("A")
	if node, err := guard.ResolveBinding("muse"); err != nil || node != "A" {
		t.Fatalf("pool chain should resolve A: %q %v", node, err)
	}
}

func TestChainAllExhaustedRaises(t *testing.T) {
	client := newMock(map[string]int{"A": 30, "B": 40}, nil)
	guard := NewNodeGuard(client, map[string]any{"muse": map[string]any{"node": "A|B"}}, GuardOptions{})
	guard.RegisterNode("A")
	guard.RegisterNode("B")
	guard.MarkBudgetExhausted("A", 3600)
	guard.MarkBudgetExhausted("B", 3600)
	if _, err := guard.ResolveBinding("muse"); err == nil || !strings.Contains(err.Error(), "链式绑定全部耗尽") {
		t.Fatalf("expected PoolUnavailable, got %v", err)
	}
}

func TestBudgetExhaustedTTLExpiry(t *testing.T) {
	client := newMock(map[string]int{"A": 30, "B": 40}, nil)
	guard := NewNodeGuard(client, map[string]any{"muse": map[string]any{"node": "pool:auto"}}, GuardOptions{})
	guard.RegisterNode("A")
	guard.RegisterNode("B")
	guard.ProbeL1("A")
	guard.ProbeL1("B")
	guard.MarkBudgetExhausted("A", 0.05)
	if node, _ := guard.ResolveBinding("muse"); node != "B" {
		t.Fatalf("expected B, got %q", node)
	}
	time.Sleep(80 * time.Millisecond)
	if node, _ := guard.ResolveBinding("muse"); node != "A" {
		t.Fatalf("expected A after ttl, got %q", node)
	}
}

func TestMarkUnknownNodeIgnored(t *testing.T) {
	guard := NewNodeGuard(newMock(nil, nil), nil, GuardOptions{})
	guard.MarkBudgetExhausted("ghost", 3600)
	guard.MarkUnhealthy("ghost", 60)
	if len(guard.BudgetExhaustedUntil()) != 0 {
		t.Fatalf("unknown node should be ignored")
	}
}

func TestBudgetExhaustedUntilEpoch(t *testing.T) {
	client := newMock(map[string]int{"A": 30, "B": 40}, nil)
	guard := NewNodeGuard(client, map[string]any{"muse": map[string]any{"node": "A|B"}}, GuardOptions{})
	guard.RegisterNode("A")
	guard.RegisterNode("B")
	guard.MarkBudgetExhausted("A", 1800)
	guard.MarkBudgetExhausted("B", 3600)
	exported := guard.BudgetExhaustedUntil()
	if len(exported) != 2 {
		t.Fatalf("exported = %v", exported)
	}
	now := float64(time.Now().UnixNano()) / 1e9
	for name, epoch := range exported {
		if epoch <= now {
			t.Fatalf("%s epoch %v not in future (now %v)", name, epoch, now)
		}
	}
	if delta := exported["A"] - now; delta < 1798 || delta > 1802 {
		t.Fatalf("A window off: %v", delta)
	}
	if delta := exported["B"] - now; delta < 3598 || delta > 3602 {
		t.Fatalf("B window off: %v", delta)
	}
}

func TestSingleValueBudgetExhaustedRaises(t *testing.T) {
	client := newMock(map[string]int{"A": 30}, nil)
	guard := NewNodeGuard(client, map[string]any{"muse": map[string]any{"node": "A"}}, GuardOptions{})
	guard.RegisterNode("A")
	guard.MarkBudgetExhausted("A", 3600)
	if _, err := guard.ResolveBinding("muse"); err == nil {
		t.Fatalf("expected PoolUnavailable")
	} else if _, ok := err.(*PoolUnavailable); !ok {
		t.Fatalf("expected *PoolUnavailable, got %T", err)
	}
}

func TestUnhealthyFilteredFromPool(t *testing.T) {
	client := newMock(map[string]int{"A": 30, "B": 40}, nil)
	guard := NewNodeGuard(client, map[string]any{"muse": map[string]any{"node": "pool:auto"}}, GuardOptions{})
	guard.RegisterNode("A")
	guard.RegisterNode("B")
	guard.ProbeL1("A")
	guard.ProbeL1("B")
	guard.MarkUnhealthy("A", 3600)
	if node, _ := guard.ResolveBinding("muse"); node != "B" {
		t.Fatalf("expected B, got %q", node)
	}
}

func TestRefreshSwitchesPoolAutoBindings(t *testing.T) {
	client := newMock(map[string]int{"A": 30}, nil)
	guard := NewNodeGuard(client, map[string]any{
		"muse":  map[string]any{"node": "pool:auto"},
		"fixed": map[string]any{"node": "B"},
	}, GuardOptions{})
	// Empty pool: skip without PUT.
	guard.Refresh()
	if len(client.putCalls) != 0 {
		t.Fatalf("empty pool must not PUT: %v", client.putCalls)
	}
	guard.RegisterNode("A")
	guard.ProbeL1("A")
	guard.Refresh()
	if len(client.putCalls) != 1 || client.putCalls[0] != [2]string{"muse", "A"} {
		t.Fatalf("unexpected put calls: %v", client.putCalls)
	}
}
