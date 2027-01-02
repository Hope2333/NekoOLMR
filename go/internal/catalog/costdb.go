// Cost DB search (model_costs.json embedded in the binary).
package catalog

import (
	_ "embed"
	"encoding/json"
	"os"
	"sort"
	"strings"
	"sync"

	"neko-olmr/go/internal/registry"
)

//go:embed model_costs.json
var bundledCostDB []byte

type costDB struct {
	entries *registry.OrderedObject
	count   int
}

var (
	costMu    sync.Mutex
	costCache = map[string]*costDB{}
)

func loadCostDB() *costDB {
	path := strings.TrimSpace(os.Getenv("NEKO_MODEL_COSTS_PATH"))
	if path == "" {
		return loadCostBytes("<embedded>", bundledCostDB)
	}
	costMu.Lock()
	if db, ok := costCache[path]; ok {
		costMu.Unlock()
		return db
	}
	costMu.Unlock()
	data, err := os.ReadFile(path)
	if err != nil {
		return &costDB{entries: registry.NewOrderedObject()}
	}
	return loadCostBytes(path, data)
}

func loadCostBytes(key string, data []byte) *costDB {
	parsed, err := registry.DecodeOrderedBytes(data)
	db := &costDB{entries: registry.NewOrderedObject()}
	if err == nil {
		if ent, ok := parsed.GetObj("entries"); ok && ent != nil {
			db.entries = ent
		}
	}
	db.count = db.entries.Len()
	if key != "<embedded>" {
		costMu.Lock()
		costCache[key] = db
		costMu.Unlock()
	}
	return db
}

// CostDBEntries returns the number of entries in the active cost DB.
func CostDBEntries() int {
	return loadCostDB().count
}

type costScore struct {
	score float64
	lit   float64
	mid   string
	kind  string
}

func scoreCostEntry(q, qLit string, entry *registry.OrderedObject, mid string) (float64, string, bool) {
	key := normModelKey(mid)
	if key == "" {
		return 0, "", false
	}
	score := 0.0
	kind := ""
	switch {
	case key == q:
		score, kind = 1.0, "exact"
	case strings.HasPrefix(key, q) || strings.HasPrefix(q, key):
		score, kind = 0.94, "prefix"
	case strings.Contains(key, q) || strings.Contains(q, key):
		score, kind = 0.86, "contains"
	default:
		score = sequenceMatcherRatio(q, key)
		kind = "similar"
	}
	if score < 0.55 {
		return 0, "", false
	}
	_ = entry
	return score, kind, true
}

// ModelCostMatch mirrors _model_cost_match(query, limit, cny_rate).
func ModelCostMatch(query string, limit int, cnyRate *float64) []any {
	q := normModelKey(query)
	if q == "" {
		return []any{}
	}
	if limit < 1 {
		limit = 1
	}
	if limit > 50 {
		limit = 50
	}
	rate := 0.0
	if cnyRate != nil && *cnyRate > 0 {
		rate = *cnyRate
	}
	qLit := normQueryLiteral(query)
	db := loadCostDB()
	entries := db.entries
	scored := make([]costScore, 0)
	for _, mid := range entries.Keys() {
		ent, _ := entries.GetObj(mid)
		score, kind, ok := scoreCostEntry(q, qLit, ent, mid)
		if !ok {
			continue
		}
		lit := sequenceMatcherRatio(qLit, strings.ToLower(mid))
		if strings.ToLower(mid) == qLit {
			lit = 1.0
		}
		scored = append(scored, costScore{score: score, lit: lit, mid: mid, kind: kind})
	}
	sort.SliceStable(scored, func(i, j int) bool {
		a, b := scored[i], scored[j]
		if a.score != b.score {
			return a.score > b.score
		}
		if a.lit != b.lit {
			return a.lit > b.lit
		}
		return a.mid < b.mid
	})
	if len(scored) > limit {
		scored = scored[:limit]
	}
	out := make([]any, 0)
	for _, sc := range scored {
		var entList []any
		if list, ok := entries.GetSlice(sc.mid); ok {
			entList = list
		}
		hasCNY := false
		for _, e := range entList {
			if eo, ok := e.(*registry.OrderedObject); ok {
				if cur, _ := eo.GetString("currency"); strings.ToUpper(cur) == "CNY" {
					hasCNY = true
					break
				}
			}
		}
		take := entList
		if len(take) > 3 {
			take = take[:3]
		}
		for _, e := range take {
			eo, ok := e.(*registry.OrderedObject)
			if !ok {
				continue
			}
			row := eo.Clone()
			row.Set("id", sc.mid)
			row.Set("score", roundHalfEven(sc.score, 3))
			row.Set("match", sc.kind)
			out = append(out, row)
		}
		if rate > 0 && !hasCNY {
			var usd *registry.OrderedObject
			for _, e := range entList {
				eo, ok := e.(*registry.OrderedObject)
				if !ok {
					continue
				}
				cur, has := eo.GetString("currency")
				if !has {
					cur = "USD"
				}
				if strings.ToUpper(cur) == "USD" {
					usd = eo
					break
				}
			}
			if usd != nil {
				d := registry.NewOrderedObject()
				d.Set("currency", "CNY")
				d.Set("derived", true)
				d.Set("source", "换算")
				d.Set("rate", roundHalfEven(rate, 6))
				for _, k := range []string{"input", "output", "cache_read", "cache_write"} {
					if v, has := usd.Get(k); has {
						if f, ok := registry.AsFloat(v); ok {
							d.Set(k, roundHalfEven(f*rate, 4))
						}
					}
				}
				d.Set("id", sc.mid)
				d.Set("score", roundHalfEven(sc.score, 3))
				d.Set("match", sc.kind)
				out = append(out, d)
			}
		}
	}
	cap := limit * 4
	if cap < limit {
		cap = limit
	}
	if len(out) > cap {
		out = out[:cap]
	}
	return out
}

// Billing holds the billing view derived from gateway settings.
type Billing struct {
	Currency string
	Symbol   string
	Rate     float64
	USDToCNY *float64
}

var symbolByCurrency = map[string]string{
	"USD": "$", "CNY": "¥", "EUR": "€", "JPY": "JP¥", "HKD": "HK$", "GBP": "£",
}

// BillingFromSettings builds the billing block from settings values.
func BillingFromSettings(vals map[string]any) Billing {
	cur := "USD"
	if s, ok := vals["billing_currency"].(string); ok && s != "" {
		cur = s
	}
	curU := strings.ToUpper(cur)
	sym := symbolByCurrency[curU]
	if sym == "" {
		sym = "$"
	}
	rate := 1.0
	if curU != "USD" {
		key := "fx_usd_" + strings.ToLower(curU)
		if f, ok := registry.AsFloat(vals[key]); ok {
			rate = f
		}
	}
	var cny *float64
	if f, ok := registry.AsFloat(vals["fx_usd_cny"]); ok && f > 0 {
		v := f
		cny = &v
	}
	return Billing{Currency: cur, Symbol: sym, Rate: rate, USDToCNY: cny}
}

// CostDBResponse builds the /api/ui/model-cost-db payload.
func CostDBResponse(q string, limit int, b Billing) *registry.OrderedObject {
	matches := ModelCostMatch(q, limit, b.USDToCNY)
	bl := registry.NewOrderedObject()
	bl.Set("currency", b.Currency)
	bl.Set("symbol", b.Symbol)
	bl.Set("rate", b.Rate)
	if b.USDToCNY == nil {
		bl.Set("usd_to_cny", nil)
	} else {
		bl.Set("usd_to_cny", *b.USDToCNY)
	}
	out := registry.NewOrderedObject()
	out.Set("query", q)
	out.Set("count", len(matches))
	out.Set("matches", matches)
	out.Set("entries", CostDBEntries())
	out.Set("billing", bl)
	return out
}

var _ = json.Number("")
