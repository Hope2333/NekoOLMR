// Package settings ports the gateway system-settings spec, coercion, hot
// apply and registry persistence (gateway/gateway.py:9924-10124).
package settings

import (
	"encoding/json"
	"fmt"
	"log"
	"math"
	"strconv"
	"strings"

	registry "neko-olmr/go/internal/registry"
)

// Hooks let the caller mirror side effects the Python gateway performs on
// module globals (LAN_ACCESS, IDLE, target globals, telemetry re-apply).
type Hooks struct {
	LanAccess   func(bool)
	IdleSeconds func(float64)
	Target      func(key string, value any)
	Telemetry   func()
}

func valueError(msg string) error { return &registry.ValueError{Msg: msg} }

// ImageModelIDs returns the image model ids usable by multi-tool generation
// (gateway.py _mt_image_model_ids): keys of image_models + models whose
// kind.lower() == "image".
func ImageModelIDs(reg *registry.Registry) []string {
	var ids []string
	if reg == nil || reg.Data == nil {
		return ids
	}
	if imgs, ok := reg.Data.GetObj("image_models"); ok && imgs != nil {
		ids = append(ids, imgs.Keys()...)
	}
	models := reg.Models()
	for _, k := range models.Keys() {
		cfg, ok := models.GetObj(k)
		if !ok || cfg == nil {
			continue
		}
		kind := pyStrLike(cfg.GetOrNil("kind"))
		if strings.ToLower(kind) == "image" {
			ids = append(ids, k)
		}
	}
	return ids
}

func contains(list []string, s string) bool {
	for _, x := range list {
		if x == s {
			return true
		}
	}
	return false
}

func toFloat(raw any) (float64, bool) {
	switch t := raw.(type) {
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
	case int32:
		return float64(t), true
	case string:
		s := strings.TrimSpace(t)
		if s == "" {
			return 0, false
		}
		f, err := strconv.ParseFloat(s, 64)
		return f, err == nil
	}
	return 0, false
}

func toInt(raw any) (int, bool) {
	switch t := raw.(type) {
	case bool:
		if t {
			return 1, true
		}
		return 0, true
	case json.Number:
		s := string(t)
		if strings.ContainsAny(s, ".eE") {
			f, err := t.Float64()
			if err != nil {
				return 0, false
			}
			return int(f), true
		}
		v, err := strconv.ParseInt(s, 10, 64)
		return int(v), err == nil
	case int:
		return t, true
	case int64:
		return int(t), true
	case int32:
		return int(t), true
	case float64:
		return int(t), true
	case float32:
		return int(t), true
	case string:
		s := strings.TrimSpace(t)
		v, err := strconv.ParseInt(s, 10, 64)
		return int(v), err == nil
	}
	return 0, false
}

// Coerce validates and converts raw to the spec item's type, reproducing
// gateway.py _coerce_setting messages verbatim.
func Coerce(item SpecItem, raw any, ids ...[]string) (any, error) {
	var imageIDs []string
	if len(ids) > 0 {
		imageIDs = ids[0]
	}
	switch item.Type {
	case "bool":
		if b, ok := raw.(bool); ok {
			return b, nil
		}
		text := strings.ToLower(strings.TrimSpace(pyStrLike(raw)))
		switch text {
		case "1", "true", "on", "yes":
			return true, nil
		case "0", "false", "off", "no", "":
			return false, nil
		}
		return nil, valueError(fmt.Sprintf("%s 需要布尔值", item.Label))
	case "select":
		value := pyStrLike(raw)
		if !contains(item.Options, value) {
			return nil, valueError(fmt.Sprintf("%s 取值需为 %s", item.Label, strings.Join(item.Options, " / ")))
		}
		return value, nil
	case "model":
		value := pyStrLike(raw)
		if value == "inherit" || contains(imageIDs, value) {
			return value, nil
		}
		return nil, valueError(fmt.Sprintf("%s 需为 inherit 或 registry 中的图像模型", item.Label))
	}
	if item.Type == "float" {
		f, ok := toFloat(raw)
		if !ok {
			return nil, valueError(fmt.Sprintf("%s 需要数字", item.Label))
		}
		if f < item.Min || f > item.Max {
			return nil, valueError(fmt.Sprintf("%s 需在 %s..%s 之间",
				item.Label, formatNumber(item.Min), formatNumber(item.Max)))
		}
		return f, nil
	}
	// int
	v, ok := toInt(raw)
	if !ok {
		return nil, valueError(fmt.Sprintf("%s 需要数字", item.Label))
	}
	fv := float64(v)
	if fv < item.Min || fv > item.Max {
		return nil, valueError(fmt.Sprintf("%s 需在 %s..%s 之间",
			item.Label, formatNumber(item.Min), formatNumber(item.Max)))
	}
	return v, nil
}

// Values mirrors _settings_values(): defaults per spec, top-level
// registry.idle_seconds as the single source for idle_seconds, and saved
// registry.settings overrides for every other key. Persisted overrides are
// coerced/validated as one batch (same rule as ApplyPersisted): if any saved
// value is invalid the whole saved batch is ignored and defaults are used.
func Values(reg *registry.Registry) map[string]any {
	values := make(map[string]any, len(Spec))
	var saved *registry.OrderedObject
	if reg != nil && reg.Data != nil {
		if s, ok := reg.Data.GetObj("settings"); ok {
			saved = s
		}
	}
	// Coerce the persisted override batch first (idle_seconds copy ignored).
	batchOK := true
	savedVals := map[string]any{}
	if saved != nil && saved.Len() > 0 {
		ids := ImageModelIDs(reg)
		for _, k := range saved.Keys() {
			if k == "idle_seconds" {
				continue
			}
			item, known := Lookup(k)
			if !known {
				continue
			}
			v, err := Coerce(item, saved.GetOrNil(k), ids)
			if err != nil {
				batchOK = false
				break
			}
			savedVals[k] = v
		}
	}
	for _, item := range Spec {
		if item.Key == "idle_seconds" {
			f := 300.0
			if def, ok := item.Default.(float64); ok {
				f = def
			}
			if reg != nil && reg.Data != nil {
				if v, ok := reg.Data.Get("idle_seconds"); ok {
					if fv, ok := registry.AsFloat(v); ok {
						f = fv
					}
				}
			}
			values[item.Key] = f
			continue
		}
		if batchOK {
			if v, ok := savedVals[item.Key]; ok {
				values[item.Key] = v
				continue
			}
		}
		values[item.Key] = item.Default
	}
	return values
}

// Apply coerces every change first, then hot-applies in change order and
// (when persist) writes registry.settings + saves. idle_seconds goes to the
// top-level registry.idle_seconds and never into registry.settings.
func Apply(reg *registry.Registry, changes *registry.OrderedObject, persist bool, hookArgs ...Hooks) (*registry.OrderedObject, error) {
	var hooks Hooks
	if len(hookArgs) > 0 {
		hooks = hookArgs[0]
	}
	if changes == nil || changes.Len() == 0 {
		return nil, valueError("changes 不能为空")
	}
	var unknown []string
	for _, k := range changes.Keys() {
		if _, ok := Lookup(k); !ok {
			unknown = append(unknown, k)
		}
	}
	if len(unknown) > 0 {
		return nil, valueError(fmt.Sprintf("未知设置项: %s", strings.Join(unknown, ", ")))
	}
	imageIDs := ImageModelIDs(reg)
	applied := registry.NewOrderedObject()
	for _, k := range changes.Keys() {
		item, _ := Lookup(k)
		v, err := Coerce(item, changes.GetOrNil(k), imageIDs)
		if err != nil {
			return nil, err
		}
		applied.Set(k, v)
	}
	telemetryTouched := false
	for _, key := range applied.Keys() {
		value := applied.GetOrNil(key)
		item, _ := Lookup(key)
		if key == "idle_seconds" {
			f, _ := value.(float64)
			if reg != nil && reg.Data != nil {
				reg.Data.Set("idle_seconds", f)
			}
			if hooks.IdleSeconds != nil {
				hooks.IdleSeconds(f)
			}
			continue
		}
		if item.Group == "telemetry" {
			telemetryTouched = true
			continue
		}
		if strings.HasPrefix(item.Group, "mt_") || item.Group == "billing" {
			continue
		}
		if key == "lan_access" {
			if b, ok := value.(bool); ok && hooks.LanAccess != nil {
				hooks.LanAccess(b)
			}
		}
		if hooks.Target != nil {
			hooks.Target(key, value)
		}
	}
	if persist && reg != nil {
		if reg.ReadOnly() {
			return nil, valueError("registry 只读（无写锁）")
		}
		hasPatch := false
		for _, k := range applied.Keys() {
			if k != "idle_seconds" {
				hasPatch = true
				break
			}
		}
		if hasPatch {
			settingsObj, ok := reg.Data.GetObj("settings")
			if !ok || settingsObj == nil {
				settingsObj = registry.NewOrderedObject()
				reg.Data.Set("settings", settingsObj)
			}
			for _, k := range applied.Keys() {
				if k == "idle_seconds" {
					continue
				}
				settingsObj.Set(k, registry.CloneValue(applied.GetOrNil(k)))
			}
		}
		if _, err := reg.Save(); err != nil {
			return nil, err
		}
	}
	if telemetryTouched && hooks.Telemetry != nil {
		hooks.Telemetry()
	}
	return applied, nil
}

// ApplyPersisted re-applies registry.settings at startup (persist=false).
// idle_seconds copies in settings are ignored (single source: top-level).
// Invalid persisted values log a warning and are skipped.
func ApplyPersisted(reg *registry.Registry, hookArgs ...Hooks) {
	var hooks Hooks
	if len(hookArgs) > 0 {
		hooks = hookArgs[0]
	}
	if reg == nil || reg.Data == nil {
		return
	}
	saved, ok := reg.Data.GetObj("settings")
	if !ok || saved == nil || saved.Len() == 0 {
		return
	}
	changes := registry.NewOrderedObject()
	for _, k := range saved.Keys() {
		if k == "idle_seconds" {
			continue
		}
		if _, known := Lookup(k); known {
			changes.Set(k, registry.CloneValue(saved.GetOrNil(k)))
		}
	}
	if _, err := Apply(reg, changes, false, hooks); err != nil {
		log.Printf("[settings] 忽略无效持久设置: %v", err)
	}
}

// IsFinite reports whether v is a finite float64 (helper for tests/callers).
func IsFinite(v float64) bool {
	return !math.IsNaN(v) && !math.IsInf(v, 0)
}
