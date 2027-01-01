package ctrlapi

import (
	"encoding/json"
	"errors"
	"math"
	"net/http"
	"sort"

	"neko-olmr/go/internal/policy"
	"neko-olmr/go/internal/registry"
)

func pyNumberStrict(v any) (float64, bool) {
	if _, isBool := v.(bool); isBool {
		return 0, false
	}
	switch t := v.(type) {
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
	case int32:
		return float64(t), true
	}
	return 0, false
}

func orderedDegenerateDefaults() *registry.OrderedObject {
	return orderedKV("enabled", true, "sensitivity", 0.75, "max_retries", 1)
}

func sortedPolicyClasses() []string {
	out := append([]string{}, policy.ErrorClasses...)
	sort.Strings(out)
	return out
}

func (s *Server) handlePolicyPost(w http.ResponseWriter, r *http.Request) {
	body, err := readJSONBody(r)
	if err != nil {
		var bad *badJSONError
		if errors.As(err, &bad) {
			writeBadJSON(w, r, bad.msg)
			return
		}
		writeErr(w, http.StatusBadRequest, err.Error())
		return
	}
	op := trimStr(body.GetOrNil("op"))
	var data *registry.OrderedObject
	if s.Reg.Data != nil {
		data = s.Reg.Data
	}
	if op == "get-global" {
		var cur any
		if data != nil {
			cur = data.GetOrNil("policy_global")
		}
		if _, ok := cur.(*registry.OrderedObject); !ok {
			cur = registry.NewOrderedObject()
		}
		writeJSON(w, http.StatusOK, orderedKV(
			"ok", true,
			"policy_global", cur,
			"defaults", orderedDefaultPolicy(),
			"degeneracy_defaults", orderedDegenerateDefaults(),
		))
		return
	}
	if s.Reg.ReadOnly() {
		writeReadOnly(w)
		return
	}
	if op == "reset-global" {
		if data != nil {
			data.Delete("policy_global")
		}
		backup, err := s.Reg.Save()
		if err != nil {
			writeSaveError(w, err)
			return
		}
		writeJSON(w, http.StatusOK, orderedKV(
			"ok", true, "op", "reset-global", "backup", backup))
		return
	}
	if op != "set-global" {
		shown := op
		if shown == "" {
			shown = "(空)"
		}
		writeErr(w, http.StatusBadRequest, "未知 op: "+shown)
		return
	}
	g, ok := asObjAny(body.GetOrNil("global"))
	if !ok {
		writeErr(w, http.StatusBadRequest, "global 必须是对象")
		return
	}
	out := registry.NewOrderedObject()

	if retry, ok := asObjAny(g.GetOrNil("retry")); ok && retry.Len() > 0 {
		rOut := registry.NewOrderedObject()
		for _, k := range []string{"max", "backoff_cap_ms", "cooldown_cap_s"} {
			if v, has := retry.Get(k); has {
				n, ok := pyIntStrict(v)
				if !ok || n < 0 {
					writeErr(w, http.StatusBadRequest, "retry."+k+" 须为非负整数")
					return
				}
				rOut.Set(k, n)
			}
		}
		if onVal, has := retry.Get("on"); has && onVal != nil {
			on, ok := asObjAny(onVal)
			if !ok {
				writeErr(w, http.StatusBadRequest, "retry.on 须为对象 {错误类: [动作…]}")
				return
			}
			validClasses := map[string]bool{}
			for _, c := range policy.ErrorClasses {
				validClasses[c] = true
			}
			validKinds := map[string]bool{
				"retry": true, "next_provider": true, "stop": true,
				"strip_and_retry": true, "blacklist_model": true, "notify": true,
			}
			onOut := registry.NewOrderedObject()
			for _, cls := range on.Keys() {
				if !validClasses[cls] {
					writeErr(w, http.StatusBadRequest,
						"未知错误类: "+cls+"（可用 "+pyListRepr(sortedPolicyClasses())+"）")
					return
				}
				arr, ok := on.GetOrNil(cls).([]any)
				if !ok {
					writeErr(w, http.StatusBadRequest, "retry.on."+cls+" 须为动作数组")
					return
				}
				cleanSeq := make([]any, 0, len(arr))
				for _, rawAct := range arr {
					act, ok := asObjAny(rawAct)
					if !ok {
						writeErr(w, http.StatusBadRequest, "retry.on."+cls+" 含非对象动作")
						return
					}
					rawKind := act.GetOrNil("kind")
					kind := pyStrAny(rawKind)
					if !validKinds[kind] {
						writeErr(w, http.StatusBadRequest,
							"未知动作 kind: "+pyStrPy(rawKind)+"（可用 "+pyListRepr(sortedValidKinds(validKinds))+"）")
						return
					}
					clean := orderedKV("kind", kind)
					if kind == "retry" {
						for _, bk := range []string{"wait_ms", "backoff_ms"} {
							vv, has := act.Get(bk)
							if !has {
								continue
							}
							if bk == "backoff_ms" {
								if fv, ok := pyNumberStrict(vv); ok && fv >= 0 && fv <= 600000 {
									clean.Set(bk, []any{int64(fv)})
								} else if list, ok := vv.([]any); ok && len(list) >= 1 && len(list) <= 32 {
									allOK := true
									vals := make([]any, 0, len(list))
									for _, x := range list {
										n, ok := pyIntStrict(x)
										if !ok || n < 0 || n > 600000 {
											allOK = false
											break
										}
										vals = append(vals, n)
									}
									if allOK {
										clean.Set(bk, vals)
									}
								}
							} else if n, ok := pyIntStrict(vv); ok && n >= 0 && n <= 600000 {
								clean.Set(bk, n)
							}
						}
						if wv, has := clean.Get("wait_ms"); has {
							clean.Delete("wait_ms")
							if _, hasB := clean.Get("backoff_ms"); !hasB {
								clean.Set("backoff_ms", []any{wv})
							}
						}
					} else if kind == "notify" {
						if ev, ok := act.GetOrNil("event").(string); ok {
							clean.Set("event", ev)
						}
					}
					cleanSeq = append(cleanSeq, clean)
				}
				onOut.Set(cls, cleanSeq)
			}
			if onOut.Len() > 0 {
				rOut.Set("on", onOut)
			}
		}
		if rOut.Len() > 0 {
			out.Set("retry", rOut)
		}
	}

	if limits, ok := asObjAny(g.GetOrNil("limits")); ok && limits.Len() > 0 {
		lOut := registry.NewOrderedObject()
		for _, k := range []string{"rpm", "tpm", "concurrency"} {
			if v, has := limits.Get(k); has {
				n, ok := pyIntStrict(v)
				if !ok || n < 0 {
					writeErr(w, http.StatusBadRequest, "limits."+k+" 须为非负整数（0=不限）")
					return
				}
				lOut.Set(k, n)
			}
		}
		if lOut.Len() > 0 {
			out.Set("limits", lOut)
		}
	}

	if notify, ok := asObjAny(g.GetOrNil("notify")); ok && notify.Len() > 0 {
		nOut := registry.NewOrderedObject()
		if ev, has := notify.Get("events"); has {
			arr, ok := ev.([]any)
			if !ok {
				writeErr(w, http.StatusBadRequest, "notify.events 须为字符串数组")
				return
			}
			strs := make([]any, 0, len(arr))
			for _, x := range arr {
				sx, ok := x.(string)
				if !ok {
					writeErr(w, http.StatusBadRequest, "notify.events 须为字符串数组")
					return
				}
				strs = append(strs, sx)
			}
			nOut.Set("events", strs)
		}
		if wh, has := notify.Get("webhook"); has {
			ws, ok := wh.(string)
			if !ok {
				writeErr(w, http.StatusBadRequest, "notify.webhook 须为字符串 URL")
				return
			}
			nOut.Set("webhook", trimStr(ws))
		}
		if nOut.Len() > 0 {
			out.Set("notify", nOut)
		}
	}

	if deg, ok := asObjAny(g.GetOrNil("degeneracy")); ok {
		_, hasEnabled := deg.Get("enabled")
		_, hasSens := deg.Get("sensitivity")
		_, hasMax := deg.Get("max_retries")
		if hasEnabled || hasSens || hasMax {
			dOut := registry.NewOrderedObject()
			if hasEnabled {
				v := deg.GetOrNil("enabled")
				b, ok := v.(bool)
				if !ok {
					writeErr(w, http.StatusBadRequest, "degeneracy.enabled 须为布尔")
					return
				}
				dOut.Set("enabled", b)
			}
			if hasSens {
				v := deg.GetOrNil("sensitivity")
				fv, ok := pyNumberStrict(v)
				if !ok || fv < 0 || fv > 1 {
					writeErr(w, http.StatusBadRequest, "degeneracy.sensitivity 须在 0..1")
					return
				}
				dOut.Set("sensitivity", math.RoundToEven(fv*100)/100)
			}
			if hasMax {
				v := deg.GetOrNil("max_retries")
				n, ok := pyIntStrict(v)
				if !ok || n < 0 || n > 2 {
					writeErr(w, http.StatusBadRequest, "degeneracy.max_retries 须为 0..2 整数")
					return
				}
				dOut.Set("max_retries", n)
			}
			if dOut.Len() > 0 {
				out.Set("degeneracy", dOut)
			}
		}
	}

	if out.Len() == 0 {
		writeErr(w, http.StatusBadRequest, "global 无有效字段（全空视为非法）")
		return
	}
	if data != nil {
		data.Set("policy_global", out)
	}
	backup, err := s.Reg.Save()
	if err != nil {
		writeSaveError(w, err)
		return
	}
	writeJSON(w, http.StatusOK, orderedKV(
		"ok", true, "op", "set-global", "policy_global", out, "backup", backup))
}

func sortedValidKinds(m map[string]bool) []string {
	out := make([]string, 0, len(m))
	for k := range m {
		out = append(out, k)
	}
	sort.Strings(out)
	return out
}
