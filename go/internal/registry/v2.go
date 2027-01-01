package registry

import (
	"encoding/json"
	"fmt"
	"strings"
)

// LiftCandidates are the fields that may be lifted from a model cfg up to its
// provider base (gateway/registry.py LIFT_CANDIDATES). model_prefix is
// deliberately absent (it carries pin semantics).
var LiftCandidates = []string{
	"backend", "base_url", "key_path", "proxy",
	"retry", "limits", "notify", "accounts",
}

// FrozenFields are provider/global-layer-only fields; a model child override
// must never set them (gateway/registry.py FROZEN_FIELDS).
var FrozenFields = []string{"base_url", "key_path", "proxy", "dialect"}

var metaKeys = map[string]bool{
	"id": true, "models": true, "enabled": true, "provider_group": true,
}

var frozenSet = map[string]bool{
	"base_url": true, "key_path": true, "proxy": true, "dialect": true,
}

var liftSet = map[string]bool{
	"backend": true, "base_url": true, "key_path": true, "proxy": true,
	"retry": true, "limits": true, "notify": true, "accounts": true,
}

// providerEnabled mirrors _provider_enabled: enabled defaults to true; only an
// explicitly false value disables it.
func providerEnabled(p *OrderedObject) bool {
	if p == nil {
		return false
	}
	v, ok := p.Get("enabled")
	if !ok {
		return true
	}
	return pyTruthy(v)
}

func pyTruthy(v any) bool {
	switch t := v.(type) {
	case nil:
		return false
	case bool:
		return t
	case string:
		return t != ""
	case json.Number:
		f, _ := t.Float64()
		return f != 0
	case float64:
		return t != 0
	case int:
		return t != 0
	case *OrderedObject:
		return t != nil && t.Len() > 0
	case []any:
		return len(t) > 0
	default:
		return true
	}
}

// pyStr renders a value like Python str() for the handful of scalar types
// appearing in registry JSON.
func pyStr(v any) string {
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
	case interface{ String() string }:
		return t.String()
	default:
		return fmt.Sprint(v)
	}
}

func backendLower(cfg *OrderedObject) string {
	if cfg == nil {
		return ""
	}
	v, _ := cfg.Get("backend")
	return strings.ToLower(strings.TrimSpace(pyStrOrEmpty(v)))
}

func pyStrOrEmpty(v any) string {
	if v == nil {
		return ""
	}
	if s, ok := v.(string); ok {
		return s
	}
	return pyStr(v)
}

// hostSlug maps base_url → readable provider id:
// https://apihub.agnes-ai.com/v1 → apihub-agnes-ai-com.
func hostSlug(baseURL string) string {
	if baseURL == "" {
		return "local"
	}
	host := baseURL
	if i := strings.Index(host, "//"); i >= 0 {
		host = host[i+2:]
	}
	if j := strings.Index(host, "/"); j >= 0 {
		host = host[:j]
	}
	return strings.ReplaceAll(host, ".", "-")
}

// baseFields returns provider defaults without meta keys and nil values.
func baseFields(provider *OrderedObject) *OrderedObject {
	out := NewOrderedObject()
	if provider == nil {
		return out
	}
	for _, k := range provider.Keys() {
		if metaKeys[k] {
			continue
		}
		v, _ := provider.Get(k)
		if v == nil {
			continue
		}
		out.Set(k, v)
	}
	return out
}

// diff returns cfg minus base (fields that differ), skipping meta & FROZEN keys.
func diff(cfg, base *OrderedObject) *OrderedObject {
	out := NewOrderedObject()
	if cfg == nil {
		return out
	}
	for _, k := range cfg.Keys() {
		if metaKeys[k] || frozenSet[k] {
			continue
		}
		v, _ := cfg.Get(k)
		if !ValueEqual(base.GetOrNil(k), v) {
			out.Set(k, CloneValue(v))
		}
	}
	return out
}

func deepMerge(dst, src *OrderedObject) *OrderedObject {
	if src == nil {
		return dst
	}
	for _, k := range src.Keys() {
		v, _ := src.Get(k)
		if srcObj, ok := v.(*OrderedObject); ok {
			if dstObj, ok2 := dst.GetObj(k); ok2 {
				deepMerge(dstObj, srcObj)
				continue
			}
		}
		dst.Set(k, CloneValue(v))
	}
	return dst
}

func valueToObj(v any) *OrderedObject {
	if obj, ok := v.(*OrderedObject); ok && obj != nil {
		return obj
	}
	return NewOrderedObject()
}

func (r *Registry) findChild(name string) (*OrderedObject, *OrderedObject, bool) {
	providers, ok := r.Data.GetObj("providers")
	if !ok {
		return nil, nil, false
	}
	for _, pid := range providers.Keys() {
		provider, _ := providers.GetObj(pid)
		children, ok := provider.GetObj("models")
		if !ok {
			continue
		}
		if v, exists := children.Get(name); exists {
			return provider, valueToObj(v), true
		}
	}
	return nil, nil, false
}

func checkOverride(name string, override *OrderedObject) error {
	var bad []string
	if override != nil {
		for _, k := range override.Keys() {
			if frozenSet[k] {
				bad = append(bad, k)
			}
		}
	}
	if len(bad) == 0 {
		return nil
	}
	// Python sorted(FROZEN_FIELDS & set(override)).
	for i := 1; i < len(bad); i++ {
		for j := i; j > 0 && bad[j] < bad[j-1]; j-- {
			bad[j], bad[j-1] = bad[j-1], bad[j]
		}
	}
	return &FrozenError{Msg: fmt.Sprintf(
		"模型 %s 覆盖了不可继承字段: %s（仅 provider/全局层可设置）",
		name, strings.Join(bad, ", "))}
}

func (r *Registry) validateOverrides() error {
	providers, ok := r.Data.GetObj("providers")
	if !ok {
		return nil
	}
	for _, pid := range providers.Keys() {
		provider, _ := providers.GetObj(pid)
		children, ok := provider.GetObj("models")
		if !ok {
			continue
		}
		for _, child := range children.Keys() {
			v, _ := children.Get(child)
			if err := checkOverride(child, valueToObj(v)); err != nil {
				return err
			}
		}
	}
	return nil
}

func (r *Registry) globalLayer() *OrderedObject {
	if layer, ok := r.Data.GetObj("policy_global"); ok {
		return layer
	}
	return NewOrderedObject()
}

// Models returns the flat model view. In v1 it is data["models"] itself (live);
// in v2 it rebuilds the derived mirror in place.
func (r *Registry) Models() *OrderedObject {
	if r.HasProviders() {
		if !r.derivedValid {
			r.rebuildMirror()
			r.derivedValid = true
		}
		m, ok := r.Data.GetObj("models")
		if !ok || m == nil {
			m = NewOrderedObject()
			r.Data.Set("models", m)
		}
		return m
	}
	m, ok := r.Data.GetObj("models")
	if !ok || m == nil {
		m = NewOrderedObject()
		r.Data.Set("models", m)
	}
	return m
}

// DerivedModels returns a deep copy of Models().
func (r *Registry) DerivedModels() *OrderedObject {
	return r.Models().Clone()
}

// ResolveModel deep-merges global defaults < provider base < model override
// (v1 models combine global layer + own cfg). Returns a fresh object.
func (r *Registry) ResolveModel(name string) (*OrderedObject, error) {
	merged := NewOrderedObject()
	deepMerge(merged, r.globalLayer())
	if r.HasProviders() {
		if provider, override, ok := r.findChild(name); ok {
			if err := checkOverride(name, override); err != nil {
				return nil, err
			}
			deepMerge(merged, baseFields(provider))
			deepMerge(merged, override)
			return merged, nil
		}
	}
	m := r.Models()
	v, exists := m.Get(name)
	if !exists {
		return nil, &MissingError{Msg: name}
	}
	cfg, ok := v.(*OrderedObject)
	if !ok {
		return nil, &ValueError{Msg: fmt.Sprintf("模型 %s 配置不是对象", name)}
	}
	deepMerge(merged, cfg)
	return merged, nil
}

// Overrides returns the sorted override field names of a provider child.
// v1 / non-child models return an empty slice.
func (r *Registry) Overrides(name string) []string {
	if !r.HasProviders() {
		return nil
	}
	_, override, ok := r.findChild(name)
	if !ok {
		return nil
	}
	var out []string
	for _, k := range override.Keys() {
		if !metaKeys[k] {
			out = append(out, k)
		}
	}
	sortStrings(out)
	return out
}

// RestoreInherit deletes child override fields (all when fields == nil) and
// rebuilds the mirror. v1 is a no-op returning an empty slice.
func (r *Registry) RestoreInherit(name string, fields []string) ([]string, error) {
	if !r.HasProviders() {
		return nil, nil
	}
	_, override, ok := r.findChild(name)
	if !ok {
		return nil, &MissingError{Msg: name}
	}
	var removed []string
	if fields == nil {
		removed = override.Keys()
	} else {
		for _, f := range fields {
			if _, exists := override.Get(f); exists {
				removed = append(removed, f)
			}
		}
	}
	for _, f := range removed {
		override.Delete(f)
	}
	r.rebuildMirror()
	r.derivedValid = false
	sortStrings(removed)
	return removed, nil
}

func sortStrings(s []string) {
	for i := 1; i < len(s); i++ {
		for j := i; j > 0 && s[j] < s[j-1]; j-- {
			s[j], s[j-1] = s[j-1], s[j]
		}
	}
}

func toolEnabled(provider *OrderedObject) bool { return providerEnabled(provider) }

// ProvidersView returns the provider view. v2: a deep copy of data["providers"].
// v1: synthesized on the fly by (base_url, key_path, proxy) triples (read-only).
func (r *Registry) ProvidersView() *OrderedObject {
	if r.HasProviders() {
		providers, ok := r.Data.GetObj("providers")
		if !ok || providers == nil {
			return NewOrderedObject()
		}
		return providers.Clone()
	}
	view := NewOrderedObject()
	type item struct {
		name string
		cfg  *OrderedObject
	}
	type group struct {
		baseURL any
		keyPath any
		proxy   any
		items   []item
	}
	var order []string
	groups := map[string]*group{}
	for _, name := range r.Models().Keys() {
		v, _ := r.Models().Get(name)
		cfg, ok := v.(*OrderedObject)
		if !ok {
			continue
		}
		if backendLower(cfg) != "online" {
			continue
		}
		bu := cfg.GetOrNil("base_url")
		kp := cfg.GetOrNil("key_path")
		px := cfg.GetOrNil("proxy")
		key := fmt.Sprintf("%T:%v\x00%T:%v\x00%T:%v", bu, bu, kp, kp, px, px)
		g, exists := groups[key]
		if !exists {
			g = &group{baseURL: bu, keyPath: kp, proxy: px}
			groups[key] = g
			order = append(order, key)
		}
		g.items = append(g.items, item{name: name, cfg: cfg})
	}
	for _, key := range order {
		g := groups[key]
		pid := hostSlug(pyStrOrEmpty(g.baseURL))
		for {
			if _, taken := view.Get(pid); !taken {
				break
			}
			pid += "-2"
		}
		common := newLiftMap()
		for _, k := range LiftCandidates {
			if len(g.items) == 0 {
				break
			}
			common[k] = g.items[0].cfg.GetOrNil(k)
		}
		for _, it := range g.items[1:] {
			for _, k := range LiftCandidates {
				if !ValueEqual(it.cfg.GetOrNil(k), common[k]) {
					common[k] = nil
				}
			}
		}
		base := NewOrderedObject()
		base.Set("id", pid)
		base.Set("backend", "online")
		base.Set("base_url", g.baseURL)
		base.Set("key_path", g.keyPath)
		base.Set("proxy", g.proxy)
		for _, k := range LiftCandidates {
			v := common[k]
			if v == nil {
				continue
			}
			if k == "base_url" || k == "key_path" || k == "proxy" {
				continue
			}
			base.Set(k, CloneValue(v))
		}
		for _, k := range []string{"base_url", "key_path", "proxy"} {
			if base.GetOrNil(k) == nil {
				base.Delete(k)
			}
		}
		children := NewOrderedObject()
		for _, it := range g.items {
			children.Set(it.name, diff(it.cfg, base))
		}
		base.Set("models", children)
		view.Set(pid, base)
	}
	return view
}

func newLiftMap() map[string]any {
	return map[string]any{}
}

// resplitV2 writes the mirror's online entries back into providers, then
// rebuilds the mirror (gateway/registry.py _resplit_v2).
func (r *Registry) resplitV2() {
	providers, ok := r.Data.GetObj("providers")
	if !ok || providers == nil {
		providers = NewOrderedObject()
		r.Data.Set("providers", providers)
	}
	mirror, _ := r.Data.GetObj("models")
	online := NewOrderedObject()
	if mirror != nil {
		for _, name := range mirror.Keys() {
			v, _ := mirror.Get(name)
			cfg, ok := v.(*OrderedObject)
			if !ok {
				continue
			}
			if backendLower(cfg) == "online" {
				online.Set(name, cfg)
			}
		}
	}
	// 1) attributed children: update overrides from mirror; drop vanished ones.
	for _, pid := range providers.Keys() {
		p, _ := providers.GetObj(pid)
		if !providerEnabled(p) {
			continue
		}
		base := baseFields(p)
		kept := NewOrderedObject()
		if children, ok := p.GetObj("models"); ok {
			for _, child := range children.Keys() {
				if v, exists := online.Get(child); exists {
					cfg, ok := v.(*OrderedObject)
					if ok {
						kept.Set(child, diff(cfg, base))
					}
				}
			}
		}
		p.Set("models", kept)
	}
	// 2) unattributed online entries: attach to a matching provider or create adhoc.
	attributed := map[string]bool{}
	for _, pid := range providers.Keys() {
		p, _ := providers.GetObj(pid)
		if children, ok := p.GetObj("models"); ok {
			for _, child := range children.Keys() {
				attributed[child] = true
			}
		}
	}
	for _, name := range online.Keys() {
		if attributed[name] {
			continue
		}
		v, _ := online.Get(name)
		cfg := valueToObj(v)
		owner := ""
		for _, pid := range providers.Keys() {
			p, _ := providers.GetObj(pid)
			if !providerEnabled(p) {
				continue
			}
			base := baseFields(p)
			same := true
			for _, k := range []string{"base_url", "key_path", "proxy"} {
				if !ValueEqual(base.GetOrNil(k), cfg.GetOrNil(k)) {
					same = false
					break
				}
			}
			if !same {
				continue
			}
			if children, ok := p.GetObj("models"); ok {
				if _, exists := children.Get(name); exists {
					continue
				}
			}
			owner = pid
			break
		}
		if owner != "" {
			p, _ := providers.GetObj(owner)
			children, ok := p.GetObj("models")
			if !ok || children == nil {
				children = NewOrderedObject()
				p.Set("models", children)
			}
			children.Set(name, diff(cfg, baseFields(p)))
			continue
		}
		bu := cfg.GetOrNil("base_url")
		kp := cfg.GetOrNil("key_path")
		px := cfg.GetOrNil("proxy")
		pid := hostSlug(pyStrOrEmpty(bu))
		for {
			if _, taken := providers.Get(pid); !taken {
				break
			}
			pid += "-2"
		}
		base := NewOrderedObject()
		base.Set("id", pid)
		base.Set("backend", "online")
		for _, kv := range []struct {
			k string
			v any
		}{{"base_url", bu}, {"key_path", kp}, {"proxy", px}} {
			if kv.v != nil {
				base.Set(kv.k, CloneValue(kv.v))
			}
		}
		for _, k := range LiftCandidates {
			if v, ok := cfg.Get(k); ok && v != nil {
				base.Set(k, CloneValue(v))
			}
		}
		children := NewOrderedObject()
		children.Set(name, diff(cfg, base))
		base.Set("models", children)
		providers.Set(pid, base)
	}
	// 3) drop empty providers, rebuild mirror.
	filtered := NewOrderedObject()
	for _, pid := range providers.Keys() {
		p, _ := providers.GetObj(pid)
		children, ok := p.GetObj("models")
		if ok && children != nil && children.Len() > 0 {
			filtered.Set(pid, p)
		}
	}
	r.Data.Set("providers", filtered)
	r.rebuildMirror()
}

// rebuildMirror recomputes data["models"] in place (non-online local entries +
// enabled providers' base+override), keeping the pointer identity.
func (r *Registry) rebuildMirror() {
	out := NewOrderedObject()
	if mirror, ok := r.Data.GetObj("models"); ok && mirror != nil {
		for _, name := range mirror.Keys() {
			v, _ := mirror.Get(name)
			if cfg, ok := v.(*OrderedObject); ok {
				if backendLower(cfg) != "online" {
					out.Set(name, cfg)
				}
			} else {
				out.Set(name, v)
			}
		}
	}
	if providers, ok := r.Data.GetObj("providers"); ok && providers != nil {
		for _, pid := range providers.Keys() {
			p, _ := providers.GetObj(pid)
			if !providerEnabled(p) {
				continue
			}
			base := baseFields(p)
			children, ok := p.GetObj("models")
			if !ok || children == nil {
				continue
			}
			for _, child := range children.Keys() {
				v, _ := children.Get(child)
				override := valueToObj(v)
				merged := base.Clone()
				for _, k := range override.Keys() {
					merged.Set(k, CloneValue(override.GetOrNil(k)))
				}
				out.Set(child, merged)
			}
		}
	}
	mirror, ok := r.Data.GetObj("models")
	if !ok || mirror == nil {
		r.Data.Set("models", out)
	} else {
		mirror.Clear()
		for _, k := range out.Keys() {
			mirror.Set(k, out.GetOrNil(k))
		}
	}
	r.derivedValid = false
}

// ---- mutation primitives (mirrors gateway/registry.py) ---------------------

// AddModel adds a model: online goes through provider placement; non-online
// (local/static/router) lives directly in data["models"].
func (r *Registry) AddModel(name string, cfg *OrderedObject) error {
	c := cfg.Clone()
	if c == nil {
		c = NewOrderedObject()
	}
	if _, exists := r.Models().Get(name); exists {
		return &ConflictError{Msg: name}
	}
	if backendLower(c) != "online" {
		m := r.Models()
		m.Set(name, c)
		r.derivedValid = false
		return nil
	}
	return r.placeModel(name, c)
}

// UpdateModel replaces a model's cfg and re-diffs it into its provider.
func (r *Registry) UpdateModel(name string, cfg *OrderedObject) error {
	c := cfg.Clone()
	if c == nil {
		c = NewOrderedObject()
	}
	if _, exists := r.Models().Get(name); !exists {
		return &MissingError{Msg: name}
	}
	if backendLower(c) != "online" || !r.HasProviders() {
		m := r.Models()
		m.Set(name, c)
		r.derivedValid = false
		return nil
	}
	if raw, ok := r.Data.GetObj("models"); ok && raw != nil {
		raw.Delete(name)
	}
	return r.placeModel(name, c)
}

// RemoveModel deletes a model and prunes empty providers in v2.
func (r *Registry) RemoveModel(name string) error {
	if _, exists := r.Models().Get(name); !exists {
		return &MissingError{Msg: name}
	}
	if !r.HasProviders() {
		if m, ok := r.Data.GetObj("models"); ok && m != nil {
			m.Delete(name)
		}
		r.derivedValid = false
		return nil
	}
	if rawCfg, ok := r.Models().GetObj(name); ok && backendLower(rawCfg) != "online" {
		if m, ok := r.Data.GetObj("models"); ok && m != nil {
			m.Delete(name)
		}
	}
	if providers, ok := r.Data.GetObj("providers"); ok && providers != nil {
		for _, pid := range providers.Keys() {
			p, _ := providers.GetObj(pid)
			if children, ok := p.GetObj("models"); ok && children != nil {
				children.Delete(name)
			}
		}
	}
	r.pruneProviders()
	r.rebuildMirror()
	r.derivedValid = false
	return nil
}

func (r *Registry) ensureProviders() *OrderedObject {
	if !r.HasProviders() {
		r.Data.Set("providers", r.ProvidersView())
		r.derivedValid = false
	}
	providers, ok := r.Data.GetObj("providers")
	if !ok || providers == nil {
		providers = NewOrderedObject()
		r.Data.Set("providers", providers)
	}
	return providers
}

func (r *Registry) providerForTriple(cfg *OrderedObject) string {
	providers, ok := r.Data.GetObj("providers")
	if !ok || providers == nil {
		return ""
	}
	for _, pid := range providers.Keys() {
		p, _ := providers.GetObj(pid)
		if !providerEnabled(p) {
			continue
		}
		base := baseFields(p)
		same := true
		for _, k := range []string{"base_url", "key_path", "proxy"} {
			if !ValueEqual(base.GetOrNil(k), cfg.GetOrNil(k)) {
				same = false
				break
			}
		}
		if same {
			return pid
		}
	}
	return ""
}

func (r *Registry) nextAdhoc() string {
	providers, _ := r.Data.GetObj("providers")
	n := 1
	for {
		id := fmt.Sprintf("adhoc-%d", n)
		if providers == nil {
			return id
		}
		if _, taken := providers.Get(id); !taken {
			return id
		}
		n++
	}
}

func (r *Registry) pruneProviders() {
	providers, ok := r.Data.GetObj("providers")
	if !ok || providers == nil {
		return
	}
	kept := NewOrderedObject()
	for _, pid := range providers.Keys() {
		p, _ := providers.GetObj(pid)
		children, ok := p.GetObj("models")
		if ok && children != nil && children.Len() > 0 {
			kept.Set(pid, p)
		}
	}
	r.Data.Set("providers", kept)
}

func (r *Registry) placeModel(name string, cfg *OrderedObject) error {
	providers := r.ensureProviders()
	for _, pid := range providers.Keys() {
		p, _ := providers.GetObj(pid)
		if children, ok := p.GetObj("models"); ok && children != nil {
			children.Delete(name)
		}
	}
	pid := r.providerForTriple(cfg)
	if pid == "" {
		pid = r.nextAdhoc()
		base := NewOrderedObject()
		base.Set("id", pid)
		base.Set("backend", "online")
		for _, k := range []string{"base_url", "key_path", "proxy"} {
			if v, ok := cfg.Get(k); ok && v != nil {
				base.Set(k, CloneValue(v))
			}
		}
		base.Set("models", NewOrderedObject())
		providers.Set(pid, base)
	}
	provider, _ := providers.GetObj(pid)
	// FROZEN fields can only live on the provider base: lift them.
	for _, k := range FrozenFields {
		if v, ok := cfg.Get(k); ok && v != nil {
			provider.Set(k, CloneValue(v))
		}
	}
	children, ok := provider.GetObj("models")
	if !ok || children == nil {
		children = NewOrderedObject()
		provider.Set("models", children)
	}
	children.Set(name, diff(cfg, baseFields(provider)))
	r.pruneProviders()
	r.rebuildMirror()
	r.derivedValid = false
	return nil
}

func (r *Registry) assertChildrenUnique(children *OrderedObject, excludePid string) error {
	if children == nil {
		return nil
	}
	for _, child := range children.Keys() {
		p, _, ok := r.findChild(child)
		if !ok {
			continue
		}
		pid, _ := p.GetString("id")
		if pid != excludePid {
			return &ConflictError{Msg: fmt.Sprintf("子模型 %s 已属提供者 %s", child, pid)}
		}
	}
	return nil
}

// AddProvider adds a provider entity (upgrading v1 to v2 via providers_view).
func (r *Registry) AddProvider(pid string, cfg *OrderedObject) error {
	providers := r.ensureProviders()
	if _, exists := providers.Get(pid); exists {
		return &ConflictError{Msg: pid}
	}
	c := cfg.Clone()
	if c == nil {
		c = NewOrderedObject()
	}
	models := NewOrderedObject()
	if v, ok := c.Get("models"); ok {
		c.Delete("models")
		models = valueToObj(v)
	}
	if err := r.assertChildrenUnique(models, ""); err != nil {
		return err
	}
	for _, child := range models.Keys() {
		if err := checkOverride(child, valueToObj(models.GetOrNil(child))); err != nil {
			return err
		}
	}
	if _, ok := c.Get("provider_group"); ok {
		g, err := r.checkProviderGroup(c.GetOrNil("provider_group"))
		if err != nil {
			return err
		}
		c.Set("provider_group", g)
	}
	base := NewOrderedObject()
	base.Set("id", pid)
	for _, k := range c.Keys() {
		if k == "id" {
			continue
		}
		base.Set(k, CloneValue(c.GetOrNil(k)))
	}
	if _, ok := base.Get("backend"); !ok {
		base.Set("backend", "online")
	}
	base.Set("models", models)
	providers.Set(pid, base)
	r.rebuildMirror()
	r.derivedValid = false
	return nil
}

// UpdateProvider replaces a provider entity (models kept when omitted).
func (r *Registry) UpdateProvider(pid string, cfg *OrderedObject) error {
	providers := r.ensureProviders()
	old, ok := providers.GetObj(pid)
	if !ok {
		return &MissingError{Msg: pid}
	}
	c := cfg.Clone()
	if c == nil {
		c = NewOrderedObject()
	}
	var models *OrderedObject
	if v, ok := c.Get("models"); ok {
		c.Delete("models")
		models = valueToObj(v)
	}
	if _, ok := c.Get("provider_group"); ok {
		g, err := r.checkProviderGroup(c.GetOrNil("provider_group"))
		if err != nil {
			return err
		}
		c.Set("provider_group", g)
	}
	base := NewOrderedObject()
	base.Set("id", pid)
	for _, k := range c.Keys() {
		if k == "id" {
			continue
		}
		base.Set(k, CloneValue(c.GetOrNil(k)))
	}
	if _, ok := base.Get("backend"); !ok {
		if bv, ok := old.Get("backend"); ok && bv != nil {
			base.Set("backend", bv)
		} else {
			base.Set("backend", "online")
		}
	}
	if models == nil {
		if oldChildren, ok := old.GetObj("models"); ok && oldChildren != nil {
			models = oldChildren
		} else {
			models = NewOrderedObject()
		}
	}
	if err := r.assertChildrenUnique(models, pid); err != nil {
		return err
	}
	base.Set("models", models)
	providers.Set(pid, base)
	for _, child := range models.Keys() {
		if err := checkOverride(child, valueToObj(models.GetOrNil(child))); err != nil {
			return err
		}
	}
	r.rebuildMirror()
	r.derivedValid = false
	return nil
}

func (r *Registry) checkProviderGroup(group any) (string, error) {
	g := strings.TrimSpace(pyStrOrEmpty(group))
	if g == "" {
		return "", nil
	}
	ids := map[string]bool{}
	if raw, ok := r.Data.Get("provider_groups"); ok {
		if list, ok := raw.([]any); ok {
			for _, item := range list {
				obj, ok := item.(*OrderedObject)
				if !ok {
					continue
				}
				if id, ok := obj.Get("id"); ok && id != nil {
					ids[pyStr(id)] = true
				}
			}
		}
	}
	if !ids[g] {
		return "", &ValueError{Msg: fmt.Sprintf("provider_group '%s' 不存在于 provider_groups", g)}
	}
	return g, nil
}

// ProviderGroup is the normalized provider_groups entry.
type ProviderGroup struct {
	ID   string
	Name string
}

// ProviderGroups returns the normalized group list (missing/non-list → empty).
func (r *Registry) ProviderGroups() []ProviderGroup {
	var out []ProviderGroup
	raw, ok := r.Data.Get("provider_groups")
	if !ok {
		return out
	}
	list, ok := raw.([]any)
	if !ok {
		return out
	}
	for _, item := range list {
		obj, ok := item.(*OrderedObject)
		if !ok {
			continue
		}
		idRaw, _ := obj.Get("id")
		if !pyTruthy(idRaw) {
			continue
		}
		id := pyStr(idRaw)
		name := id
		if n, ok := obj.Get("name"); ok && pyTruthy(n) {
			name = pyStr(n)
		}
		out = append(out, ProviderGroup{ID: id, Name: name})
	}
	return out
}

// AddProviderGroup appends a new g-<n> group and returns it.
func (r *Registry) AddProviderGroup(name string) (*OrderedObject, error) {
	gname := strings.TrimSpace(name)
	if gname == "" {
		return nil, &ValueError{Msg: "name 必填"}
	}
	var groups []any
	if raw, ok := r.Data.Get("provider_groups"); ok {
		if list, ok := raw.([]any); ok {
			groups = list
		}
	}
	taken := map[string]bool{}
	for _, item := range groups {
		if obj, ok := item.(*OrderedObject); ok {
			if id, ok := obj.Get("id"); ok && id != nil {
				taken[pyStr(id)] = true
			}
		}
	}
	n := 1
	for taken[fmt.Sprintf("g-%d", n)] {
		n++
	}
	grp := NewOrderedObject()
	grp.Set("id", fmt.Sprintf("g-%d", n))
	grp.Set("name", gname)
	groups = append(groups, grp)
	r.Data.Set("provider_groups", groups)
	return grp.Clone(), nil
}

// RenameProviderGroup renames an existing group.
func (r *Registry) RenameProviderGroup(gid, name string) (*OrderedObject, error) {
	gname := strings.TrimSpace(name)
	if gname == "" {
		return nil, &ValueError{Msg: "name 必填"}
	}
	raw, ok := r.Data.Get("provider_groups")
	if ok {
		if list, ok := raw.([]any); ok {
			for _, item := range list {
				obj, ok := item.(*OrderedObject)
				if !ok {
					continue
				}
				if id, _ := obj.GetString("id"); id == gid {
					obj.Set("name", gname)
					out := NewOrderedObject()
					out.Set("id", id)
					out.Set("name", gname)
					return out, nil
				}
			}
		}
	}
	return nil, &MissingError{Msg: gid}
}

// RemoveProviderGroup removes a group and clears provider references to it.
func (r *Registry) RemoveProviderGroup(gid string) error {
	raw, ok := r.Data.Get("provider_groups")
	if !ok {
		return &MissingError{Msg: gid}
	}
	list, ok := raw.([]any)
	if !ok {
		return &MissingError{Msg: gid}
	}
	var kept []any
	removed := false
	for _, item := range list {
		if obj, ok := item.(*OrderedObject); ok {
			if id, _ := obj.GetString("id"); id == gid {
				removed = true
				continue
			}
		}
		kept = append(kept, item)
	}
	if !removed {
		return &MissingError{Msg: gid}
	}
	if kept == nil {
		kept = []any{}
	}
	r.Data.Set("provider_groups", kept)
	if providers, ok := r.Data.GetObj("providers"); ok && providers != nil {
		for _, pid := range providers.Keys() {
			p, _ := providers.GetObj(pid)
			if g, _ := p.GetString("provider_group"); g == gid {
				p.Set("provider_group", "")
			}
		}
	}
	return nil
}

// SetProviderGroup validates and assigns a provider's group.
func (r *Registry) SetProviderGroup(pid string, group any) (string, error) {
	providers := r.ensureProviders()
	p, ok := providers.GetObj(pid)
	if !ok {
		return "", &MissingError{Msg: pid}
	}
	g, err := r.checkProviderGroup(group)
	if err != nil {
		return "", err
	}
	p.Set("provider_group", g)
	return g, nil
}

// SetProviderEnabled toggles provider enabled and rebuilds the mirror.
func (r *Registry) SetProviderEnabled(pid string, enabled bool) error {
	providers := r.ensureProviders()
	p, ok := providers.GetObj(pid)
	if !ok {
		return &MissingError{Msg: pid}
	}
	p.Set("enabled", enabled)
	r.rebuildMirror()
	r.derivedValid = false
	return nil
}

// SetProviderDisplayName sets or removes provider_display_name.
func (r *Registry) SetProviderDisplayName(pid, displayName string) error {
	providers := r.ensureProviders()
	p, ok := providers.GetObj(pid)
	if !ok {
		return &MissingError{Msg: pid}
	}
	name := strings.TrimSpace(displayName)
	if name != "" {
		p.Set("provider_display_name", name)
	} else {
		p.Delete("provider_display_name")
	}
	r.rebuildMirror()
	r.derivedValid = false
	return nil
}

// RemoveProvider deletes a provider (refusing non-empty children unless cascade).
func (r *Registry) RemoveProvider(pid string, cascade bool) error {
	providers := r.ensureProviders()
	p, ok := providers.GetObj(pid)
	if !ok {
		return &MissingError{Msg: pid}
	}
	var children []string
	if c, ok := p.GetObj("models"); ok && c != nil {
		children = c.Keys()
	}
	if len(children) > 0 && !cascade {
		return &ConflictError{Msg: pid}
	}
	if def, ok := r.Data.GetString("default"); ok && def != "" {
		for _, c := range children {
			if c == def {
				return &ConflictError{Msg: fmt.Sprintf(
					"默认模型 %s 属于该 provider（先 pin-default 换一个）", def)}
			}
		}
	}
	providers.Delete(pid)
	r.rebuildMirror()
	r.derivedValid = false
	return nil
}
