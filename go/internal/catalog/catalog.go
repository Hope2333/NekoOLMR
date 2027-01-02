// Package catalog ports the opencode model catalog and model cost DB
// sections of gateway.py (/api/ui/opencode-catalog, /api/ui/model-cost-db).
package catalog

import (
	"encoding/json"
	"os"
	"path/filepath"
	"sort"
	"strconv"
	"strings"
	"unicode"

	"neko-olmr/go/internal/registry"
)

var aggregatorProviders = map[string]bool{
	"crossmodel": true, "merge-gateway": true, "openrouter": true,
	"standardcompute": true, "auriko": true, "tokenrouter": true,
	"opencode-go": true, "nano-gpt": true, "synthetic": true,
}

var keyFileHints = map[string]string{
	"google":    "~/.secrets/gemini-api-key",
	"sensenova": "~/.secrets/sensenova-api-key",
	"agnes":     "~/.secrets/agnes-api-key",
}

var keyHintOrder = []string{"google", "sensenova", "agnes"}

// CatalogSourceLabel is the literal source string reported in responses.
const CatalogSourceLabel = "~/.cache/opencode/models.json"

// CatalogPath resolves the opencode catalog file path.
func CatalogPath() string {
	if p := strings.TrimSpace(os.Getenv("NEKO_OPENCODE_CATALOG_PATH")); p != "" {
		return p
	}
	home, err := os.UserHomeDir()
	if err != nil || home == "" {
		home = os.Getenv("HOME")
	}
	return filepath.Join(home, ".cache", "opencode", "models.json")
}

type modelEntry struct {
	id          string
	name        string
	description string
	ctx         any
	output      any
}

type providerEntry struct {
	id     string
	name   string
	env    []any
	models []modelEntry
}

func parseLimits(v any) (any, any) {
	m, ok := v.(map[string]any)
	if !ok {
		return nil, nil
	}
	return m["context"], m["output"]
}

func jsonStr(v any) string {
	s, _ := v.(string)
	return s
}

func parseCatalogFile(path string) []providerEntry {
	data, err := os.ReadFile(path)
	if err != nil {
		return nil
	}
	var raw map[string]any
	if err := json.Unmarshal(data, &raw); err != nil {
		return nil
	}
	// Deterministic ordering: providers by id; models by insertion order is
	// unavailable from a Go map, so sort by model id (stable and reproducible).
	pids := make([]string, 0, len(raw))
	for pid := range raw {
		pids = append(pids, pid)
	}
	sort.Strings(pids)
	out := make([]providerEntry, 0, len(pids))
	for _, pid := range pids {
		pobj, ok := raw[pid].(map[string]any)
		if !ok {
			continue
		}
		pe := providerEntry{id: pid, name: jsonStr(pobj["name"])}
		if env, ok := pobj["env"].([]any); ok {
			pe.env = env
		}
		if models, ok := pobj["models"].(map[string]any); ok {
			mids := make([]string, 0, len(models))
			for mid := range models {
				mids = append(mids, mid)
			}
			sort.Strings(mids)
			for _, mid := range mids {
				mv, ok := models[mid].(map[string]any)
				if !ok {
					continue
				}
				ctxV, outV := parseLimits(mv["limit"])
				pe.models = append(pe.models, modelEntry{
					id:          mid,
					name:        jsonStr(mv["name"]),
					description: jsonStr(mv["description"]),
					ctx:         ctxV,
					output:      outV,
				})
			}
		}
		out = append(out, pe)
	}
	return out
}

func intVal(v any) int64 {
	switch t := v.(type) {
	case float64:
		return int64(t)
	case int:
		return int64(t)
	case int64:
		return t
	case json.Number:
		i, err := t.Int64()
		if err == nil {
			return i
		}
	}
	return 0
}

func keyHint(pid string) string {
	for _, k := range keyHintOrder {
		if strings.Contains(strings.ToLower(pid), k) {
			return keyFileHints[k]
		}
	}
	return ""
}

type catalogHit struct {
	tier      int
	provTier  int
	negCtx    int64
	pid       string
	modelL    string
	provider  string
	provName  string
	model     string
	modelName string
	ctx       any
	output    any
	keyEnv    []any
	hint      string
	note      string
}

func catalogRank(pid string, m modelEntry, qn string) (int, int, int64) {
	modelL := strings.ToLower(m.id)
	nameL := strings.ToLower(m.name)
	tier := 3
	if qn != "" {
		switch {
		case pid == qn || modelL == qn:
			tier = 0
		case strings.HasPrefix(modelL, qn) || strings.HasPrefix(nameL, qn):
			tier = 1
		case strings.Contains(modelL, qn):
			tier = 2
		default:
			tier = 3
		}
	}
	provTier := 0
	if aggregatorProviders[pid] {
		provTier = 1
	}
	return tier, provTier, -intVal(m.ctx)
}

// CatalogSearch returns the /api/ui/opencode-catalog payload.
func CatalogSearch(q string, limit int, dedupe bool) *registry.OrderedObject {
	if limit < 1 {
		limit = 1
	}
	if limit > 200 {
		limit = 200
	}
	qn := strings.ToLower(strings.TrimSpace(q))
	providers := parseCatalogFile(CatalogPath())
	hits := []catalogHit{}
	for _, p := range providers {
		provName := p.name
		if provName == "" {
			provName = p.id
		}
		for _, m := range p.models {
			hay := strings.ToLower(p.id + " " + p.name + " " + m.id + " " + m.name + " " + m.description)
			if qn != "" && !strings.Contains(hay, qn) {
				continue
			}
			tier, provTier, negCtx := catalogRank(p.id, m, qn)
			env := p.env
			if len(env) > 2 {
				env = env[:2]
			}
			if env == nil {
				env = []any{}
			}
			name := m.name
			if name == "" {
				name = m.id
			}
			note := m.description
			rs := []rune(note)
			if len(rs) > 160 {
				note = string(rs[:160])
			}
			hits = append(hits, catalogHit{
				tier: tier, provTier: provTier, negCtx: negCtx,
				pid: p.id, modelL: strings.ToLower(m.id),
				provider: p.id, provName: provName, model: m.id, modelName: name,
				ctx: m.ctx, output: m.output, keyEnv: env,
				hint: keyHint(p.id), note: note,
			})
		}
	}
	sort.SliceStable(hits, func(i, j int) bool {
		a, b := hits[i], hits[j]
		if a.tier != b.tier {
			return a.tier < b.tier
		}
		if a.provTier != b.provTier {
			return a.provTier < b.provTier
		}
		if a.negCtx != b.negCtx {
			return a.negCtx < b.negCtx
		}
		if a.pid != b.pid {
			return a.pid < b.pid
		}
		return a.modelL < b.modelL
	})
	items := []any{}
	seenModels := map[string]bool{}
	truncated := false
	for _, h := range hits {
		if dedupe && seenModels[h.model] {
			continue
		}
		if len(items) >= limit {
			truncated = true
			break
		}
		seenModels[h.model] = true
		it := registry.NewOrderedObject()
		it.Set("provider", h.provider)
		it.Set("provider_name", h.provName)
		it.Set("model", h.model)
		it.Set("model_name", h.modelName)
		it.Set("ctx", h.ctx)
		it.Set("output", h.output)
		it.Set("key_env", h.keyEnv)
		it.Set("key_hint", h.hint)
		it.Set("note", h.note)
		items = append(items, it)
	}
	out := registry.NewOrderedObject()
	out.Set("q", q)
	out.Set("count", len(items))
	out.Set("items", items)
	out.Set("source", CatalogSourceLabel)
	out.Set("deduped", dedupe)
	out.Set("total_matches", len(hits))
	out.Set("truncated", truncated)
	return out
}

// ---- model cost DB ----

func normModelKey(v string) string {
	s := strings.ToLower(strings.TrimSpace(v))
	if idx := strings.LastIndex(s, "/"); idx >= 0 {
		s = s[idx+1:]
	}
	s = strings.TrimLeft(s, "~")
	var b strings.Builder
	for _, r := range s {
		if (r >= 'a' && r <= 'z') || (r >= '0' && r <= '9') {
			b.WriteRune(r)
		}
	}
	return b.String()
}

func normQueryLiteral(v string) string {
	s := strings.ToLower(strings.TrimSpace(v))
	if idx := strings.LastIndex(s, "/"); idx >= 0 {
		s = s[idx+1:]
	}
	return strings.TrimLeft(s, "~")
}

func isASCIIWord(r rune) bool {
	return unicode.IsLetter(r) || unicode.IsDigit(r) || r == '_'
}

// sequenceMatcherRatio approximates Python difflib.SequenceMatcher(None, a, b).ratio().
func sequenceMatcherRatio(a, b string) float64 {
	ra := []rune(a)
	rb := []rune(b)
	total := len(ra) + len(rb)
	if total == 0 {
		return 1.0
	}
	matches := matchingBlocks(ra, rb)
	return 2.0 * float64(matches) / float64(total)
}

func matchingBlocks(a, b []rune) int {
	total := 0
	type span struct{ alo, ahi, blo, bhi int }
	stack := []span{{0, len(a), 0, len(b)}}
	for len(stack) > 0 {
		s := stack[len(stack)-1]
		stack = stack[:len(stack)-1]
		bestI, bestJ, bestSize := 0, 0, 0
		// b2j map (no autojunk for typical short keys; apply autojunk for len>=200 like Python)
		b2j := map[rune][]int{}
		autojunk := len(b) >= 200
		popular := map[rune]bool{}
		if autojunk {
			freq := map[rune]int{}
			for _, r := range b[s.blo:s.bhi] {
				freq[r]++
			}
			limit := len(b[s.blo:s.bhi])/100 + 1
			for r, c := range freq {
				if c > limit {
					popular[r] = true
				}
			}
		}
		for j := s.blo; j < s.bhi; j++ {
			r := b[j]
			if !popular[r] {
				b2j[r] = append(b2j[r], j)
			}
		}
		j2len := map[int]int{}
		for i := s.alo; i < s.ahi; i++ {
			newj2len := map[int]int{}
			for _, j := range b2j[a[i]] {
				k := 1
				if prev, ok := j2len[j-1]; ok {
					k = prev + 1
				}
				newj2len[j] = k
				if k > bestSize {
					bestI, bestJ, bestSize = i-k+1, j-k+1, k
				}
			}
			j2len = newj2len
		}
		if bestSize > 0 {
			total += bestSize
			if s.alo < bestI && s.blo < bestJ {
				stack = append(stack, span{s.alo, bestI, s.blo, bestJ})
			}
			if bestI+bestSize < s.ahi && bestJ+bestSize < s.bhi {
				stack = append(stack, span{bestI + bestSize, s.ahi, bestJ + bestSize, s.bhi})
			}
		}
	}
	return total
}

func roundHalfEven(x float64, places int) float64 {
	s := strconv.FormatFloat(x, 'f', places, 64)
	v, err := strconv.ParseFloat(s, 64)
	if err != nil {
		return x
	}
	return v
}
