// Package configapi ports gateway/config_api.py: pure logic for the config
// editor (schema / handbook / completion / lint).
package configapi

import (
	"encoding/json"
	"regexp"
	"strconv"
	"strings"
	"unicode"
	"unicode/utf8"

	"neko-olmr/go/internal/bluegraph"
	"neko-olmr/go/internal/registry"
)

// ErrorClasses lists the 8 gateway error classes.
var ErrorClasses = []string{
	"rate_limit", "server", "auth", "model_missing",
	"bad_request", "timeout", "moderation", "other",
}

// ActionKinds lists the 6 action kinds.
var ActionKinds = []string{
	"retry", "next_provider", "stop",
	"strip_and_retry", "blacklist_model", "notify",
}

// NodeTypes lists the 6 node types.
var NodeTypes = []string{"trigger", "condition", "action", "hedge", "budget", "limits"}

type childField struct {
	Name string
	F    *fieldMeta
}

type fieldMeta struct {
	Type          string
	Default       any
	HasDefault    bool
	Doc           string
	Children      []childField
	EnumKeys      []string
	ChildEnum     []string
	EnumNodeTypes []string
}

func (f *fieldMeta) child(name string) *fieldMeta {
	for _, c := range f.Children {
		if c.Name == name {
			return c.F
		}
	}
	return nil
}

var topFields = []childField{
	{"label", &fieldMeta{Type: "string", Doc: "配置显示名称，例如「夜间加速」。"}},
	{"hint", &fieldMeta{Type: "string", Doc: "一句话说明这套规则解决什么问题，仅作展示。"}},
	{"ctx_range", &fieldMeta{
		Type: "[int, int]", HasDefault: true, Default: []any{0, 0},
		Doc: "上下文窗口区间 [下界, 上界]。下界为硬门槛（低于则不选该成员），上界为软偏好；[0,0] 表示不限。",
	}},
	{"retry", &fieldMeta{
		Type: "object",
		Doc:  "重试策略对象。max=-1 表示无限；on 为「错误类 → 动作链」映射。",
		Children: []childField{
			{"max", &fieldMeta{Type: "int", HasDefault: true, Default: -1, Doc: "最大重试次数。-1=无限，0=不重试。"}},
			{"backoff_cap_ms", &fieldMeta{Type: "int", Doc: "退避上限（毫秒），限制单步等待。"}},
			{"cooldown_cap_s", &fieldMeta{Type: "int", Doc: "冷却上限（秒）。"}},
			{"ignore_retry_after", &fieldMeta{Type: "bool", Doc: "忽略上游 Retry-After 头。"}},
			{"no_cooldown", &fieldMeta{Type: "bool", Doc: "禁用冷却：429/5xx 后立即重试，不标记后端冷却。"}},
			{"hedge", &fieldMeta{
				Type: "object",
				Doc:  "对冲（并行替补）配置。首个成功即撤销其余在飞请求。",
				Children: []childField{
					{"n", &fieldMeta{Type: "int", HasDefault: true, Default: 2, Doc: "替补路数（含主请求）。accelerate 预设用 4。"}},
					{"delay_ms", &fieldMeta{Type: "int", HasDefault: true, Default: 320, Doc: "固定错峰间隔（毫秒）。"}},
					{"adaptive", &fieldMeta{Type: "bool", Doc: "自适应错峰：按最近 P50 延迟计算间隔。"}},
					{"min_delay_ms", &fieldMeta{Type: "int", Doc: "自适应错峰下限。"}},
					{"max_delay_ms", &fieldMeta{Type: "int", Doc: "自适应错峰上限。"}},
					{"max_parallel", &fieldMeta{Type: "int", Doc: "在飞请求硬上限。"}},
					{"escalate_after", &fieldMeta{Type: "int", Doc: "429 累计达该值后升档到更多路。"}},
				},
			}},
			{"budget", &fieldMeta{
				Type: "object",
				Doc:  "重试预算护栏，防止无限放大请求。",
				Children: []childField{
					{"max_wall_s", &fieldMeta{Type: "int", HasDefault: true, Default: 120, Doc: "总墙钟预算（秒）。"}},
					{"max_waves", &fieldMeta{Type: "int", HasDefault: true, Default: 120, Doc: "最大重试轮数（轮≠路）。"}},
					{"max_parallel", &fieldMeta{Type: "int", Doc: "并行替补上限。"}},
				},
			}},
			{"on", &fieldMeta{
				Type:      "object",
				Doc:       "错误类 → 动作链。键为 8 个错误类之一，值为动作对象数组。",
				EnumKeys:  append([]string{}, ErrorClasses...),
				ChildEnum: append([]string{}, ActionKinds...),
			}},
		},
	}},
	{"limits", &fieldMeta{
		Type: "object",
		Doc:  "限流配置（按 provider+account 分桶）。",
		Children: []childField{
			{"rpm", &fieldMeta{Type: "int", Doc: "每分钟请求数上限。"}},
			{"tpm", &fieldMeta{Type: "int", Doc: "每分钟 token 上限。"}},
			{"concurrency", &fieldMeta{Type: "int", Doc: "并发上限。"}},
		},
	}},
	{"notify", &fieldMeta{
		Type: "object",
		Doc:  "通知配置。events 为要通知的事件名数组，webhook 为回调 URL。",
		Children: []childField{
			{"events", &fieldMeta{Type: "string[]", Doc: "事件名数组，如 rate_exhausted/auth_fail。"}},
			{"webhook", &fieldMeta{Type: "string", Doc: "webhook URL（可选）。"}},
		},
	}},
	{"graph", &fieldMeta{
		Type:          "object",
		Doc:           "蓝图节点图：nodes[{id,type,x,y,props}] + edges[{from,to}]。与 retry/limits 二选一或共存（graph 编译时覆盖）。",
		EnumNodeTypes: append([]string{}, NodeTypes...),
	}},
}

func topField(name string) *fieldMeta {
	for _, c := range topFields {
		if c.Name == name {
			return c.F
		}
	}
	return nil
}

func strSliceToAny(list []string) []any {
	out := make([]any, len(list))
	for i, s := range list {
		out[i] = s
	}
	return out
}

func fieldObject(f *fieldMeta) *registry.OrderedObject {
	o := registry.NewOrderedObject()
	o.Set("type", f.Type)
	if f.HasDefault {
		o.Set("default", f.Default)
	}
	o.Set("doc", f.Doc)
	if len(f.Children) > 0 {
		ch := registry.NewOrderedObject()
		for _, c := range f.Children {
			ch.Set(c.Name, fieldObject(c.F))
		}
		o.Set("children", ch)
	}
	if len(f.EnumKeys) > 0 {
		o.Set("enum_keys", strSliceToAny(f.EnumKeys))
	}
	if len(f.ChildEnum) > 0 {
		o.Set("child_enum", strSliceToAny(f.ChildEnum))
	}
	if len(f.EnumNodeTypes) > 0 {
		o.Set("enum_node_types", strSliceToAny(f.EnumNodeTypes))
	}
	return o
}

// SchemaView returns the complete schema for the front-end editor.
func SchemaView() *registry.OrderedObject {
	fields := registry.NewOrderedObject()
	for _, c := range topFields {
		fields.Set(c.Name, fieldObject(c.F))
	}
	out := registry.NewOrderedObject()
	out.Set("fields", fields)
	out.Set("error_classes", strSliceToAny(ErrorClasses))
	out.Set("action_kinds", strSliceToAny(ActionKinds))
	out.Set("node_types", strSliceToAny(NodeTypes))
	out.Set("presets", strSliceToAny([]string{
		"instant", "accelerate", "hedged", "backoff", "cost-saver", "strict", "off",
	}))
	return out
}

func notFound(key, doc string) *registry.OrderedObject {
	o := registry.NewOrderedObject()
	o.Set("key", key)
	o.Set("title", key)
	o.Set("doc", doc)
	o.Set("found", false)
	return o
}

// Handbook resolves a dot-separated field path against FIELDS.
func Handbook(key string) *registry.OrderedObject {
	parts := []string{}
	if key != "" {
		for _, p := range strings.Split(key, ".") {
			if p != "" {
				parts = append(parts, p)
			}
		}
	}
	// Python node begins as the FIELDS mapping itself (not a meta object);
	// with an empty key it reports node.get("type","any") == "any", doc "", default None,
	// children sorted FIELDS keys.
	if len(parts) == 0 {
		o := registry.NewOrderedObject()
		o.Set("key", key)
		o.Set("title", "配置")
		o.Set("type", "any")
		o.Set("default", nil)
		o.Set("doc", "")
		o.Set("children", []any{})
		o.Set("enum_keys", []any{})
		o.Set("child_enum", []any{})
		o.Set("found", true)
		return o
	}
	var cur *fieldMeta
	for i, p := range parts {
		if i == 0 {
			cur = topField(p)
			if cur == nil {
				// Python: FIELDS is a dict, p not in it, no children key, type not object -> 未知字段
				return notFound(key, "未知字段")
			}
			continue
		}
		if cur == nil {
			return notFound(key, "未知字段")
		}
		// Python: p in node (meta dict keys) takes priority over children lookup;
		// landing on a non-dict node (e.g. "retry.type" -> "int") ends as not found.
		switch p {
		case "type", "default", "doc", "children", "enum_keys", "child_enum", "enum_node_types":
			return notFound(key, "未知字段")
		}
		if c := cur.child(p); c != nil {
			cur = c
			continue
		}
		if cur.Type == "object" {
			return notFound(key, "「"+p+"」不是已知字段；用 Tab 查看候选。")
		}
		return notFound(key, "未知字段")
	}
	if cur == nil {
		return notFound(key, "未知字段")
	}
	title := parts[len(parts)-1]
	children := make([]string, 0, len(cur.Children))
	for _, c := range cur.Children {
		children = append(children, c.Name)
	}
	sortStrings(children)
	o := registry.NewOrderedObject()
	o.Set("key", key)
	o.Set("title", title)
	o.Set("type", cur.Type)
	if cur.HasDefault {
		o.Set("default", cur.Default)
	} else {
		o.Set("default", nil)
	}
	o.Set("doc", cur.Doc)
	o.Set("children", strSliceToAny(children))
	o.Set("enum_keys", strSliceToAny(cur.EnumKeys))
	o.Set("child_enum", strSliceToAny(cur.ChildEnum))
	o.Set("found", true)
	return o
}

func sortStrings(s []string) {
	for i := 1; i < len(s); i++ {
		for j := i; j > 0 && s[j] < s[j-1]; j-- {
			s[j], s[j-1] = s[j-1], s[j]
		}
	}
}

var (
	reJSONKeyColon = regexp.MustCompile(`"[\p{L}\p{N}_]+"\s*:`)
	reBraceScan    = regexp.MustCompile(`"([\p{L}\p{N}_]+)"\s*:\s*\{|\{|\}`)
)

func isWordRune(r rune) bool {
	return r == '_' || unicode.IsLetter(r) || unicode.IsDigit(r)
}

func prefixBefore(text string, pos int) string {
	rs := []rune(text)
	if pos < 0 {
		pos = 0
	}
	if pos > len(rs) {
		pos = len(rs)
	}
	return string(rs[:pos])
}

func tailRun(s string, allowDot bool) string {
	i := len(s)
	start := i
	for i > 0 {
		r, size := utf8.DecodeLastRuneInString(s[:i])
		if isWordRune(r) || (allowDot && r == '.') {
			i -= size
			start = i
			continue
		}
		break
	}
	return s[start:]
}

func keyPathBefore(text string, pos int) ([]string, string) {
	prefix := prefixBefore(text, pos)
	raw := tailRun(prefix, true)
	if raw != "" && strings.Contains(raw, ".") {
		runes := []rune(prefix)
		keep := len([]rune(raw)) + 2
		start := len(runes) - keep
		if start < 0 {
			start = 0
		}
		window := string(runes[start:])
		if !reJSONKeyColon.MatchString(window) {
			parts := strings.Split(raw, ".")
			return parts[:len(parts)-1], parts[len(parts)-1]
		}
	}
	stack := []string{}
	for _, m := range reBraceScan.FindAllStringSubmatch(prefix, -1) {
		if m[1] != "" {
			stack = append(stack, m[1])
		} else if m[0] == "{" {
			stack = append(stack, "")
		} else if m[0] == "}" && len(stack) > 0 {
			stack = stack[:len(stack)-1]
		}
	}
	parents := []string{}
	for _, p := range stack {
		if p != "" {
			parents = append(parents, p)
		}
	}
	tail := prefix
	if idx := strings.LastIndex(prefix, "{"); idx >= 0 {
		tail = prefix[idx+1:]
	}
	stem := tailRun(tail, true)
	return parents, stem
}

func resolvePath(parts []string) *fieldMeta {
	if len(parts) == 0 {
		return nil
	}
	cur := topField(parts[0])
	if cur == nil {
		return nil
	}
	for _, p := range parts[1:] {
		switch p {
		case "type", "doc", "children", "enum_keys", "child_enum", "enum_node_types":
			return nil
		case "default":
			if cur.HasDefault {
				return nil
			}
		}
		c := cur.child(p)
		if c == nil {
			return nil
		}
		cur = c
	}
	return cur
}

func truncRunes(s string, n int) string {
	rs := []rune(s)
	if len(rs) <= n {
		return s
	}
	return string(rs[:n])
}

// Complete returns LSP-style candidates for the cursor position.
func Complete(text string, pos int) *registry.OrderedObject {
	parts, stem := keyPathBefore(text, pos)
	var parent *fieldMeta
	if len(parts) > 0 {
		parent = resolvePath(parts)
	}
	items := make([]any, 0)
	add := func(label, kind, insert, doc string) {
		if strings.HasPrefix(strings.ToLower(label), strings.ToLower(stem)) {
			it := registry.NewOrderedObject()
			it.Set("label", label)
			it.Set("kind", kind)
			it.Set("insert", insert)
			it.Set("doc", doc)
			items = append(items, it)
		}
	}
	if parent != nil {
		for _, c := range parent.Children {
			add(c.Name, "field", c.Name, truncRunes(c.F.Doc, 120))
		}
		for _, k := range parent.EnumKeys {
			add(k, "enum", `"`+k+`": []`, "错误类")
		}
		for _, k := range parent.ChildEnum {
			add(k, "action", `{"kind": "`+k+`"}`, "动作")
		}
		for _, k := range parent.EnumNodeTypes {
			add(k, "node", `{"type": "`+k+`"}`, "节点类型")
		}
	}
	if len(parts) == 0 && stem == "" {
		for _, p := range []string{"instant", "accelerate", "hedged", "backoff"} {
			add("preset:"+p, "value", `"preset": "`+p+`"`, "预设快捷方式")
		}
	}
	if len(items) > 40 {
		items = items[:40]
	}
	out := registry.NewOrderedObject()
	out.Set("items", items)
	out.Set("prefix", stem)
	return out
}

func pyInt(v any) (int64, bool) {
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
	case int:
		return int64(t), true
	case int64:
		return t, true
	case string:
		s := strings.TrimSpace(t)
		i, err := strconv.ParseInt(s, 10, 64)
		return i, err == nil
	}
	return 0, false
}

func firstRuneUpper(s string) string { return s }

// LintResult holds lint response plus the too-deep signal (gateway maps it to 400).
type LintResult struct {
	Body    *registry.OrderedObject
	TooDeep bool
}

func diagItem(line, col int, severity, message string) *registry.OrderedObject {
	d := registry.NewOrderedObject()
	d.Set("line", line)
	d.Set("col", col)
	d.Set("severity", severity)
	d.Set("message", message)
	return d
}

func lintResult(diags []any, ok bool) *registry.OrderedObject {
	o := registry.NewOrderedObject()
	o.Set("ok", ok)
	o.Set("diagnostics", diags)
	return o
}

func lineCol(data []byte, off int) (int, int) {
	if off < 0 {
		off = 0
	}
	if off > len(data) {
		off = len(data)
	}
	before := string(data[:off])
	line := 1 + strings.Count(before, "\n")
	last := strings.LastIndex(before, "\n")
	col := 1 + utf8.RuneCountInString(before[last+1:])
	return line, col
}

func decodeMessage(msg string) string {
	switch {
	case strings.Contains(msg, "looking for beginning of object key string"):
		return "Expecting property name enclosed in double quotes"
	case strings.Contains(msg, "looking for beginning of value"):
		return "Expecting value"
	case strings.Contains(msg, "invalid character") && strings.Contains(msg, "in string literal"):
		return "Invalid control character"
	}
	return msg
}

// Lint validates config text: JSON syntax then structural checks.
func Lint(text string) LintResult {
	diags := []any{}
	if strings.TrimSpace(text) == "" {
		diags = append(diags, diagItem(1, 1, "error", "配置为空"))
		return LintResult{Body: lintResult(diags, false)}
	}
	dec := json.NewDecoder(strings.NewReader(text))
	dec.UseNumber()
	var specVal any
	if err := dec.Decode(&specVal); err != nil {
		off := 0
		msg := decodeMessage(err.Error())
		if se, ok := err.(*json.SyntaxError); ok {
			// json.SyntaxError.Offset is 1-based byte offset of the byte after the error position.
			off = int(se.Offset)
			if off > 0 {
				off--
			}
		} else if strings.Contains(err.Error(), "unexpected EOF") || strings.Contains(err.Error(), "unexpected end of JSON input") {
			off = len(text)
			msg = "Expecting value"
		}
		line, col := lineCol([]byte(text), off)
		diags = append(diags, diagItem(line, col, "error", "JSON 语法："+msg))
		return LintResult{Body: lintResult(diags, false)}
	}
	// Reject trailing garbage like Python json.loads: find first non-whitespace after value.
	restStart := int(dec.InputOffset())
	for restStart < len(text) {
		c := text[restStart]
		if c == ' ' || c == '\t' || c == '\n' || c == '\r' {
			restStart++
			continue
		}
		break
	}
	if restStart < len(text) {
		line, col := lineCol([]byte(text), restStart)
		diags = append(diags, diagItem(line, col, "error", "JSON 语法：Extra data"))
		return LintResult{Body: lintResult(diags, false)}
	}
	// Nesting depth guard (Python raises RecursionError on deeply nested input).
	if jsonDepthExceeds(specVal, 900) {
		return LintResult{TooDeep: true}
	}
	// Normalize into OrderedObject for ordered traversal.
	rawBytes, _ := json.Marshal(specVal)
	spec, derr := registry.DecodeOrderedBytes(rawBytes)
	if derr != nil {
		diags = append(diags, diagItem(1, 1, "error", "配置根节点必须是对象"))
		return LintResult{Body: lintResult(diags, false)}
	}
	for _, c := range topFields {
		v, has := spec.Get(c.Name)
		if !has {
			continue
		}
		switch c.F.Type {
		case "object":
			if _, ok := v.(*registry.OrderedObject); !ok {
				diags = append(diags, diagItem(1, 1, "error", c.Name+" 必须是对象"))
			}
		case "string":
			if _, ok := v.(string); !ok {
				diags = append(diags, diagItem(1, 1, "error", c.Name+" 必须是字符串"))
			}
		case "[int, int]":
			list, ok := v.([]any)
			if !ok || len(list) != 2 {
				diags = append(diags, diagItem(1, 1, "error", c.Name+" 必须是 [int, int]"))
			}
		}
	}
	if graph := spec.GetOrNil("graph"); graph != nil {
		if gobj, ok := bluegraph.AsObj(graph); ok {
			clean, err := bluegraph.ValidateGraph(gobj)
			if err != "" || clean == nil {
				if err == "" {
					err = "结构非法"
				}
				diags = append(diags, diagItem(1, 1, "error", "graph: "+err))
			} else {
				compiled, cerr := bluegraph.CompileGraph(clean)
				if cerr != "" || compiled == nil {
					if cerr == "" {
						cerr = "失败"
					}
					diags = append(diags, diagItem(1, 1, "error", "graph 编译: "+cerr))
				}
			}
		}
	}
	if retry, ok := spec.Get("retry"); ok {
		if ro, ok := bluegraph.AsObj(retry); ok {
			if onRaw, has := ro.Get("on"); has {
				if onObj, ok := bluegraph.AsObj(onRaw); ok {
					for _, cls := range onObj.Keys() {
						known := false
						for _, ec := range ErrorClasses {
							if ec == cls {
								known = true
								break
							}
						}
						if !known {
							diags = append(diags, diagItem(1, 1, "warning",
								"未知错误类「"+cls+"」，可能被忽略"))
						}
					}
				}
			}
		}
	}
	ok := true
	for _, d := range diags {
		if do, ok2 := d.(*registry.OrderedObject); ok2 {
			if sev, _ := do.GetString("severity"); sev == "error" {
				ok = false
			}
		}
	}
	return LintResult{Body: lintResult(diags, ok)}
}

func jsonDepthExceeds(v any, max int) bool {
	type frame struct {
		v     any
		depth int
	}
	stack := []frame{{v, 1}}
	for len(stack) > 0 {
		top := stack[len(stack)-1]
		stack = stack[:len(stack)-1]
		if top.depth > max {
			return true
		}
		switch t := top.v.(type) {
		case map[string]any:
			for _, child := range t {
				stack = append(stack, frame{child, top.depth + 1})
			}
		case []any:
			for _, child := range t {
				stack = append(stack, frame{child, top.depth + 1})
			}
		}
	}
	return false
}
