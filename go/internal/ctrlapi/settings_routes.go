package ctrlapi

import (
	"encoding/json"
	"errors"
	"math"
	"net/http"
	"strconv"

	"neko-olmr/go/internal/registry"
	"neko-olmr/go/internal/settings"
)

func numOrInt(number float64) any {
	if math.IsNaN(number) || math.IsInf(number, 0) {
		return nil
	}
	return jsonNumber(strconv.FormatFloat(number, 'g', -1, 64))
}

// jsonNumber is an alias for registry-friendly json.Number without importing
// encoding/json here twice.
type jsonNumber = json.Number

func (s *Server) handleSettingsGet(w http.ResponseWriter, r *http.Request) {
	values := settings.Values(s.Reg)
	ids := settings.ImageModelIDs(s.Reg)

	groups := make([]any, 0, len(settings.GroupLabels))
	for _, gl := range settings.GroupLabels {
		items := make([]any, 0)
		for _, item := range settings.Spec {
			if item.Group != gl.ID {
				continue
			}
			e := registry.NewOrderedObject()
			e.Set("key", item.Key)
			e.Set("label", item.Label)
			e.Set("group", item.Group)
			e.Set("type", item.Type)
			if item.HasMin {
				e.Set("min", numOrInt(item.Min))
			}
			if item.HasMax {
				e.Set("max", numOrInt(item.Max))
			}
			if item.HasStep {
				e.Set("step", numOrInt(item.Step))
			}
			if item.Unit != "" {
				e.Set("unit", item.Unit)
			}
			e.Set("default", item.Default)
			if item.Desc != "" {
				e.Set("desc", item.Desc)
			}
			if len(item.Options) > 0 && item.Type != "model" {
				opts := make([]any, len(item.Options))
				for i, o := range item.Options {
					opts[i] = o
				}
				e.Set("options", opts)
			}
			e.Set("value", values[item.Key])
			if item.Type == "model" {
				opts := make([]any, 0, len(ids)+1)
				opts = append(opts, "inherit")
				for _, id := range ids {
					opts = append(opts, id)
				}
				e.Set("options", opts)
			}
			items = append(items, e)
		}
		groups = append(groups, orderedKV(
			"id", gl.ID, "label", gl.Label, "items", items))
	}
	root := orderedKV(
		"groups", groups,
		"values", values,
		"hot", true,
	)
	writeJSON(w, http.StatusOK, root)
}

func (s *Server) handleSettingsPost(w http.ResponseWriter, r *http.Request) {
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
	if s.Reg.ReadOnly() {
		writeReadOnly(w)
		return
	}
	var changes *registry.OrderedObject
	if v, ok := body.Get("changes"); ok && v != nil {
		if co, ok := v.(*registry.OrderedObject); ok {
			changes = co
		}
	}
	applied, err := settings.Apply(s.Reg, changes, true, s.Hooks)
	if err != nil {
		var ve *registry.ValueError
		if errors.As(err, &ve) {
			writeErr(w, http.StatusBadRequest, ve.Msg)
			return
		}
		writeSaveError(w, err)
		return
	}
	values := settings.Values(s.Reg)
	root := orderedKV(
		"ok", true,
		"applied", applied,
		"values", values,
	)
	writeJSON(w, http.StatusOK, root)
}
