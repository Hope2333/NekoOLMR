// Package bluegraph ports gateway/bluegraph.py: a Blender-style node graph
// compiler (graph JSON -> retry/limits/notify config).
package bluegraph

import (
	"encoding/json"
	"sort"
	"strconv"
	"strings"

	"neko-olmr/go/internal/registry"
)

// ErrorClasses lists the 8 gateway error classes.
var ErrorClasses = []string{
	"rate_limit", "server", "auth", "model_missing",
	"bad_request", "timeout", "moderation", "other",
}

// ActionKinds lists the 6 action node kinds.
var ActionKinds = []string{
	"retry", "next_provider", "stop",
	"strip_and_retry", "blacklist_model", "notify",
}

// NodeTypes lists the 6 node types.
var NodeTypes = []string{"trigger", "condition", "action", "hedge", "budget", "limits"}

var intProps = map[string][]string{
	"action":    {"wait_ms", "max"},
	"hedge":     {"n", "delay_ms", "min_delay_ms", "max_delay_ms", "max_parallel", "escalate_after"},
	"budget":    {"max_wall_s", "max_waves", "max_parallel"},
	"limits":    {"rpm", "tpm", "concurrency"},
	"condition": {"attempt_gt"},
}

var boolProps = map[string][]string{
	"action": {"ignore_retry_after", "no_cooldown"},
	"hedge":  {"adaptive"},
}

func inList(list []string, s string) bool {
	for _, x := range list {
		if x == s {
			return true
		}
	}
	return false
}

// AsObj converts an OrderedObject or map[string]any into an OrderedObject.
func AsObj(v any) (*registry.OrderedObject, bool) {
	switch t := v.(type) {
	case *registry.OrderedObject:
		if t == nil {
			return nil, false
		}
		return t, true
	case map[string]any:
		o := registry.NewOrderedObject()
		keys := make([]string, 0, len(t))
		for k := range t {
			keys = append(keys, k)
		}
		sort.Strings(keys)
		for _, k := range keys {
			o.Set(k, normalize(t[k]))
		}
		return o, true
	}
	return nil, false
}

func normalize(v any) any {
	switch t := v.(type) {
	case map[string]any:
		o, _ := AsObj(t)
		return o
	case []map[string]any:
		out := make([]any, len(t))
		for i := range t {
			out[i] = normalize(t[i])
		}
		return out
	case []any:
		out := make([]any, len(t))
		for i := range t {
			out[i] = normalize(t[i])
		}
		return out
	}
	return v
}

// Truthy mirrors Python truthiness.
func Truthy(v any) bool {
	switch t := v.(type) {
	case nil:
		return false
	case bool:
		return t
	case string:
		return t != ""
	case json.Number:
		f, err := t.Float64()
		return err == nil && f != 0
	case float64:
		return t != 0
	case float32:
		return t != 0
	case int:
		return t != 0
	case int64:
		return t != 0
	case *registry.OrderedObject:
		return t != nil && t.Len() > 0
	case []any:
		return len(t) > 0
	default:
		return true
	}
}

// PyStr mirrors Python str() for JSON scalar values.
func PyStr(v any) string {
	switch t := v.(type) {
	case nil:
		return "None"
	case string:
		return t
	case bool:
		if t {
			return "True"
		}
		return "False"
	case json.Number:
		return string(t)
	case float64:
		s := strconv.FormatFloat(t, 'g', -1, 64)
		if !strings.ContainsAny(s, ".eE") {
			s += ".0"
		}
		return s
	case int:
		return strconv.Itoa(t)
	case int64:
		return strconv.FormatInt(t, 10)
	default:
		return ""
	}
}

func strOrEmpty(v any) string {
	if !Truthy(v) {
		return ""
	}
	return PyStr(v)
}

// PyInt mirrors Python int() coercion.
func PyInt(v any) (int64, bool) {
	switch t := v.(type) {
	case bool:
		if t {
			return 1, true
		}
		return 0, true
	case json.Number:
		if i, err := strconv.ParseInt(string(t), 10, 64); err == nil {
			return i, true
		}
		f, err := t.Float64()
		if err != nil {
			return 0, false
		}
		return int64(f), true
	case float64:
		return int64(t), true
	case float32:
		return int64(t), true
	case int:
		return int64(t), true
	case int64:
		return t, true
	case string:
		s := strings.TrimSpace(t)
		if i, err := strconv.ParseInt(s, 10, 64); err == nil {
			return i, true
		}
		return 0, false
	}
	return 0, false
}

func pyFloat(v any) (float64, bool) {
	if !Truthy(v) {
		return 0, true
	}
	switch t := v.(type) {
	case bool:
		if t {
			return 1, true
		}
		return 0, true
	case json.Number:
		f, err := t.Float64()
		return f, err == nil
	case float64:
		return t, true
	case float32:
		return float64(t), true
	case int:
		return float64(t), true
	case int64:
		return float64(t), true
	case string:
		f, err := strconv.ParseFloat(strings.TrimSpace(t), 64)
		return f, err == nil
	}
	return 0, false
}

// ValidateGraph mirrors validate_graph: structural validation and cleaning.
func ValidateGraph(raw any) (*registry.OrderedObject, string) {
	obj, ok := AsObj(raw)
	if !ok {
		return nil, "graph 必须是对象"
	}
	nodesRaw := obj.GetOrNil("nodes")
	edgesRaw := obj.GetOrNil("edges")
	if !Truthy(edgesRaw) {
		edgesRaw = []any{}
	}
	nodes, ok := nodesRaw.([]any)
	if !ok || len(nodes) == 0 {
		return nil, "graph.nodes 必须是非空数组"
	}
	edges, ok := edgesRaw.([]any)
	if !ok {
		return nil, "graph.edges 必须是数组"
	}

	cleanNodes := make([]any, 0, len(nodes))
	ids := map[string]bool{}
	for i, nraw := range nodes {
		node, ok := AsObj(nraw)
		if !ok {
			return nil, "nodes[" + strconv.Itoa(i) + "] 必须是对象"
		}
		nid := strings.TrimSpace(strOrEmpty(node.GetOrNil("id")))
		ntype := strings.TrimSpace(strOrEmpty(node.GetOrNil("type")))
		if nid == "" {
			return nil, "nodes[" + strconv.Itoa(i) + "] 缺少 id"
		}
		if ids[nid] {
			return nil, "节点 id 重复: " + nid
		}
		if !inList(NodeTypes, ntype) {
			shown := ntype
			if shown == "" {
				shown = "(空)"
			}
			return nil, "节点 " + nid + " 类型非法: " + shown + "（可选 " + strings.Join(NodeTypes, ", ") + "）"
		}
		propsRaw := node.GetOrNil("props")
		if !Truthy(propsRaw) {
			propsRaw = registry.NewOrderedObject()
		}
		pr, ok := AsObj(propsRaw)
		if !ok {
			return nil, "节点 " + nid + " 的 props 必须是对象"
		}
		props := registry.NewOrderedObject()
		switch ntype {
		case "trigger":
			clsRaw := pr.GetOrNil("classes")
			if !Truthy(clsRaw) {
				clsRaw = []any{}
			}
			clsList, ok := clsRaw.([]any)
			if !ok {
				return nil, "节点 " + nid + " 的 classes 必须是字符串数组"
			}
			cleaned := make([]any, 0, len(clsList))
			var bad []string
			seen := map[string]bool{}
			for _, c := range clsList {
				cs, isStr := c.(string)
				if !isStr {
					return nil, "节点 " + nid + " 的 classes 必须是字符串数组"
				}
				if !inList(ErrorClasses, cs) {
					bad = append(bad, cs)
				}
				if !seen[cs] {
					seen[cs] = true
					cleaned = append(cleaned, cs)
				}
			}
			if len(bad) > 0 {
				return nil, "节点 " + nid + " 含未知错误类: " + strings.Join(bad, ", ")
			}
			props.Set("classes", cleaned)
		case "condition":
			cls := pr.GetOrNil("class")
			if cls != nil {
				cs, isStr := cls.(string)
				if !isStr || !inList(ErrorClasses, cs) {
					return nil, "节点 " + nid + " 的 class 非法: " + PyStr(cls)
				}
				props.Set("class", cs)
			}
			if v, has := pr.Get("attempt_gt"); has {
				n, ok := PyInt(v)
				if !ok {
					return nil, "节点 " + nid + " 的 attempt_gt 必须是整数"
				}
				props.Set("attempt_gt", n)
			}
		case "action":
			kind := strings.TrimSpace(strOrEmpty(pr.GetOrNil("kind")))
			if !inList(ActionKinds, kind) {
				shown := kind
				if shown == "" {
					shown = "(空)"
				}
				return nil, "节点 " + nid + " 的 kind 非法: " + shown
			}
			props.Set("kind", kind)
		}
		for _, key := range intProps[ntype] {
			if v, has := pr.Get(key); has && v != nil {
				n, ok := PyInt(v)
				if !ok {
					return nil, "节点 " + nid + " 的 " + key + " 必须是整数"
				}
				if n < 0 && !(ntype == "action" && key == "max") {
					return nil, "节点 " + nid + " 的 " + key + " 不能为负"
				}
				props.Set(key, n)
			}
		}
		for _, key := range boolProps[ntype] {
			if v, has := pr.Get(key); has {
				props.Set(key, Truthy(v))
			}
		}
		nx, ok := pyFloat(node.GetOrNil("x"))
		if !ok {
			return nil, "节点 " + nid + " 的坐标 x/y 必须是数字"
		}
		ny, ok := pyFloat(node.GetOrNil("y"))
		if !ok {
			return nil, "节点 " + nid + " 的坐标 x/y 必须是数字"
		}
		clean := registry.NewOrderedObject()
		clean.Set("id", nid)
		clean.Set("type", ntype)
		clean.Set("x", nx)
		clean.Set("y", ny)
		clean.Set("props", props)
		cleanNodes = append(cleanNodes, clean)
		ids[nid] = true
	}

	cleanEdges := make([]any, 0, len(edges))
	seenEdges := map[string]bool{}
	for i, eraw := range edges {
		edge, ok := AsObj(eraw)
		if !ok {
			return nil, "edges[" + strconv.Itoa(i) + "] 必须是对象"
		}
		src := strOrEmpty(edge.GetOrNil("from"))
		dst := strOrEmpty(edge.GetOrNil("to"))
		for _, pair := range []struct{ side, ref string }{{"from", src}, {"to", dst}} {
			nodeID := strings.SplitN(pair.ref, ":", 2)[0]
			if !ids[nodeID] {
				shown := pair.ref
				if shown == "" {
					shown = "(空)"
				}
				return nil, "edges[" + strconv.Itoa(i) + "]." + pair.side + " 指向不存在的节点: " + shown
			}
		}
		if strings.SplitN(src, ":", 2)[0] == strings.SplitN(dst, ":", 2)[0] {
			return nil, "edges[" + strconv.Itoa(i) + "] 不能自连: " + src
		}
		key := src + "\x00" + dst
		if seenEdges[key] {
			continue
		}
		seenEdges[key] = true
		ce := registry.NewOrderedObject()
		ce.Set("from", src)
		ce.Set("to", dst)
		cleanEdges = append(cleanEdges, ce)
	}

	hasTrigger := false
	for _, n := range cleanNodes {
		no := n.(*registry.OrderedObject)
		if no.GetOrNil("type") == "trigger" {
			hasTrigger = true
			break
		}
	}
	if !hasTrigger {
		return nil, "graph 至少需要一个 trigger 节点"
	}
	if hasCycle(cleanNodes, cleanEdges) {
		return nil, "graph 存在环（动作链必须是 DAG）"
	}
	out := registry.NewOrderedObject()
	out.Set("nodes", cleanNodes)
	out.Set("edges", cleanEdges)
	return out, ""
}

func hasCycle(nodes []any, edges []any) bool {
	succ := map[string][]string{}
	ids := make([]string, 0, len(nodes))
	for _, n := range nodes {
		id, _ := n.(*registry.OrderedObject).GetString("id")
		ids = append(ids, id)
		succ[id] = nil
	}
	for _, e := range edges {
		eo := e.(*registry.OrderedObject)
		src, _ := eo.GetString("from")
		dst, _ := eo.GetString("to")
		s := strings.SplitN(src, ":", 2)[0]
		d := strings.SplitN(dst, ":", 2)[0]
		succ[s] = append(succ[s], d)
	}
	state := map[string]int{}
	for _, start := range ids {
		if state[start] != 0 {
			continue
		}
		// iterative DFS: stack of (node, next child index)
		type frame struct {
			id string
			i  int
		}
		stack := []frame{{start, 0}}
		state[start] = 1
		for len(stack) > 0 {
			top := &stack[len(stack)-1]
			children := succ[top.id]
			if top.i < len(children) {
				nxt := children[top.i]
				top.i++
				if state[nxt] == 1 {
					return true
				}
				if state[nxt] == 0 {
					state[nxt] = 1
					stack = append(stack, frame{nxt, 0})
				}
			} else {
				state[top.id] = 2
				stack = stack[:len(stack)-1]
			}
		}
	}
	return false
}

func actionPayload(node *registry.OrderedObject) *registry.OrderedObject {
	props, _ := AsObj(node.GetOrNil("props"))
	if props == nil {
		props = registry.NewOrderedObject()
	}
	kind, _ := props.GetString("kind")
	out := registry.NewOrderedObject()
	out.Set("kind", kind)
	if kind == "retry" {
		w := int64(0)
		if v, ok := PyInt(props.GetOrNil("wait_ms")); ok && Truthy(props.GetOrNil("wait_ms")) {
			w = v
		}
		out.Set("wait_ms", w)
		if v, has := props.Get("max"); has {
			m, _ := PyInt(v)
			out.Set("max", m)
		}
	}
	if Truthy(props.GetOrNil("ignore_retry_after")) {
		out.Set("ignore_retry_after", true)
	}
	if Truthy(props.GetOrNil("no_cooldown")) {
		out.Set("no_cooldown", true)
	}
	return out
}

func chainFrom(startID string, nodes map[string]*registry.OrderedObject, nextOf map[string]string) []any {
	out := []any{}
	seen := map[string]bool{}
	cur := nextOf[startID]
	for cur != "" && !seen[cur] {
		seen[cur] = true
		node := nodes[cur]
		if node != nil {
			if nt, _ := node.GetString("type"); nt == "action" {
				out = append(out, actionPayload(node))
			}
		}
		cur = nextOf[cur]
	}
	return out
}

func classesOf(trig *registry.OrderedObject) []string {
	props, _ := AsObj(trig.GetOrNil("props"))
	if props != nil {
		if raw, ok := props.Get("classes"); ok {
			if list, ok := raw.([]any); ok && len(list) > 0 {
				out := make([]string, 0, len(list))
				for _, c := range list {
					if s, ok := c.(string); ok {
						out = append(out, s)
					}
				}
				return out
			}
		}
	}
	return append([]string{}, ErrorClasses...)
}

// CompileGraph mirrors compile_graph: compile a graph into {retry, limits, notify}.
func CompileGraph(raw any) (*registry.OrderedObject, string) {
	clean, errMsg := ValidateGraph(raw)
	if errMsg != "" || clean == nil {
		if errMsg == "" {
			errMsg = "graph 非法"
		}
		return nil, errMsg
	}
	nodes := map[string]*registry.OrderedObject{}
	var order []string
	nodeList, _ := clean.GetSlice("nodes")
	for _, n := range nodeList {
		no := n.(*registry.OrderedObject)
		id, _ := no.GetString("id")
		nodes[id] = no
		order = append(order, id)
	}
	nextOf := map[string]string{}
	if edges, ok := clean.GetSlice("edges"); ok {
		for _, e := range edges {
			eo := e.(*registry.OrderedObject)
			src, _ := eo.GetString("from")
			dst, _ := eo.GetString("to")
			nextOf[strings.SplitN(src, ":", 2)[0]] = strings.SplitN(dst, ":", 2)[0]
		}
	}

	var triggers []string
	for _, id := range order {
		if t, _ := nodes[id].GetString("type"); t == "trigger" {
			triggers = append(triggers, id)
		}
	}
	reachable := map[string]bool{}
	var reachOrder []string
	mark := func(id string) {
		if !reachable[id] {
			reachable[id] = true
			reachOrder = append(reachOrder, id)
		}
	}
	var walk func(id string)
	walk = func(id string) {
		seen := map[string]bool{}
		cur := id
		for cur != "" && !seen[cur] {
			seen[cur] = true
			mark(cur)
			cur = nextOf[cur]
		}
	}
	for _, t := range triggers {
		walk(t)
	}
	// Modifiers are accepted even when orphaned.
	for _, id := range order {
		if t, _ := nodes[id].GetString("type"); t == "hedge" || t == "budget" || t == "limits" {
			mark(id)
		}
	}

	limits := registry.NewOrderedObject()
	hedge := registry.NewOrderedObject()
	budget := registry.NewOrderedObject()
	for _, id := range reachOrder {
		node := nodes[id]
		ntype, _ := node.GetString("type")
		props, _ := AsObj(node.GetOrNil("props"))
		if props == nil {
			props = registry.NewOrderedObject()
		}
		switch ntype {
		case "hedge":
			n := int64(2)
			if v := props.GetOrNil("n"); Truthy(v) {
				if pv, ok := PyInt(v); ok {
					n = pv
				}
			}
			d := int64(300)
			if v := props.GetOrNil("delay_ms"); Truthy(v) {
				if pv, ok := PyInt(v); ok {
					d = pv
				}
			}
			hedge = registry.NewOrderedObject()
			hedge.Set("n", n)
			hedge.Set("delay_ms", d)
			for _, key := range []string{"adaptive", "min_delay_ms", "max_delay_ms", "max_parallel", "escalate_after"} {
				if v, has := props.Get(key); has {
					hedge.Set(key, v)
				}
			}
		case "budget":
			budget = registry.NewOrderedObject()
			for _, key := range []string{"max_wall_s", "max_waves", "max_parallel"} {
				n := int64(0)
				if v, has := props.Get(key); has && Truthy(v) {
					if pv, ok := PyInt(v); ok {
						n = pv
					}
				}
				budget.Set(key, n)
			}
		case "limits":
			for _, key := range []string{"rpm", "tpm", "concurrency"} {
				if v, has := props.Get(key); has && Truthy(v) {
					if pv, ok := PyInt(v); ok {
						limits.Set(key, pv)
					}
				}
			}
		}
	}

	retryOn := registry.NewOrderedObject()
	var maxSeen *int64
	ignoreRA := false
	noCooldown := false
	notify := registry.NewOrderedObject()
	for _, tid := range triggers {
		classes := classesOf(nodes[tid])
		chain := chainFrom(tid, nodes, nextOf)
		if len(chain) == 0 {
			continue
		}
		for _, cls := range classes {
			retryOn.Set(cls, chain)
		}
		for _, a := range chain {
			ao := a.(*registry.OrderedObject)
			kind, _ := ao.GetString("kind")
			if kind == "retry" {
				val := int64(-1)
				if v, has := ao.Get("max"); has {
					if iv, ok := PyInt(v); ok {
						val = iv
					}
				}
				if maxSeen == nil || val == -1 {
					if val == -1 {
						v := int64(-1)
						maxSeen = &v
					}
				} else if *maxSeen != -1 {
					if val > *maxSeen {
						*maxSeen = val
					}
				}
				if Truthy(ao.GetOrNil("ignore_retry_after")) {
					ignoreRA = true
				}
				if Truthy(ao.GetOrNil("no_cooldown")) {
					noCooldown = true
				}
			}
			if kind == "notify" {
				if _, has := notify.Get("events"); !has {
					notify.Set("events", []any{})
				}
			}
		}
	}
	if retryOn.Len() == 0 {
		return nil, "图中没有任何 trigger 连到 action（至少一条链路）"
	}
	retry := registry.NewOrderedObject()
	retry.Set("on", retryOn)
	if maxSeen == nil || *maxSeen == -1 {
		retry.Set("max", int64(-1))
	} else {
		retry.Set("max", *maxSeen)
	}
	if ignoreRA {
		retry.Set("ignore_retry_after", true)
	}
	if noCooldown {
		retry.Set("no_cooldown", true)
	}
	if hedge.Len() > 0 {
		retry.Set("hedge", hedge)
	}
	if budget.Len() > 0 {
		retry.Set("budget", budget)
	}
	out := registry.NewOrderedObject()
	out.Set("retry", retry)
	out.Set("limits", limits)
	out.Set("notify", notify)
	return out, ""
}

func nodeObj(id, typ string, x, y int, props *registry.OrderedObject) *registry.OrderedObject {
	n := registry.NewOrderedObject()
	n.Set("id", id)
	n.Set("type", typ)
	n.Set("x", x)
	n.Set("y", y)
	n.Set("props", props)
	return n
}

// PresetGraph mirrors preset_graph: expand RULE_PRESETS equivalents into a node graph.
func PresetGraph(kind string) *registry.OrderedObject {
	trig := registry.NewOrderedObject()
	trig.Set("classes", []any{"rate_limit", "server", "timeout"})
	nodes := []any{nodeObj("t1", "trigger", 40, 120, trig)}
	if kind == "off" {
		props := registry.NewOrderedObject()
		props.Set("kind", "stop")
		nodes = append(nodes, nodeObj("a1", "action", 320, 120, props))
		edges := []any{edgeObj("t1:out", "a1:in")}
		out := registry.NewOrderedObject()
		out.Set("nodes", nodes)
		out.Set("edges", edges)
		return out
	}
	props := registry.NewOrderedObject()
	props.Set("kind", "retry")
	if kind == "instant" || kind == "accelerate" {
		props.Set("wait_ms", 0)
	} else {
		props.Set("wait_ms", 300)
	}
	props.Set("max", -1)
	if kind == "instant" || kind == "accelerate" {
		props.Set("ignore_retry_after", true)
		props.Set("no_cooldown", true)
	}
	if kind == "backoff" {
		props.Delete("max")
		props.Set("wait_ms", 1000)
	}
	nodes = append(nodes, nodeObj("a1", "action", 320, 120, props))
	if kind == "hedged" || kind == "accelerate" {
		hp := registry.NewOrderedObject()
		if kind == "hedged" {
			hp.Set("n", 2)
			hp.Set("delay_ms", 300)
		} else {
			hp.Set("n", 4)
			hp.Set("delay_ms", 320)
			hp.Set("adaptive", false)
			hp.Set("max_parallel", 4)
		}
		nodes = append(nodes, nodeObj("h1", "hedge", 560, 120, hp))
	}
	if kind == "accelerate" {
		bp := registry.NewOrderedObject()
		bp.Set("max_wall_s", 120)
		bp.Set("max_waves", 120)
		bp.Set("max_parallel", 4)
		nodes = append(nodes, nodeObj("b1", "budget", 560, 280, bp))
	}
	out := registry.NewOrderedObject()
	out.Set("nodes", nodes)
	out.Set("edges", []any{edgeObj("t1:out", "a1:in")})
	return out
}

func edgeObj(from, to string) *registry.OrderedObject {
	e := registry.NewOrderedObject()
	e.Set("from", from)
	e.Set("to", to)
	return e
}
