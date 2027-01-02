package ctrlapi

import (
	"net/http"
	"strconv"
	"strings"

	"neko-olmr/go/internal/catalog"
	"neko-olmr/go/internal/settings"
)

func (s *Server) handleOpencodeCatalog(w http.ResponseWriter, r *http.Request) {
	q := r.URL.Query().Get("q")
	limit := 60
	if raw := strings.TrimSpace(r.URL.Query().Get("limit")); raw != "" {
		if n, err := strconv.Atoi(raw); err == nil {
			limit = n
		}
	}
	dedupe := true
	if raw := strings.TrimSpace(r.URL.Query().Get("dedupe")); raw != "" {
		switch strings.ToLower(raw) {
		case "false", "0", "no", "off":
			dedupe = false
		case "true", "1", "yes", "on":
			dedupe = true
		default:
			if b, err := strconv.ParseBool(raw); err == nil {
				dedupe = b
			}
		}
	}
	writeJSON(w, http.StatusOK, catalog.CatalogSearch(q, limit, dedupe))
}

func (s *Server) handleModelCostDB(w http.ResponseWriter, r *http.Request) {
	q := r.URL.Query().Get("q")
	limit := 10
	if raw := strings.TrimSpace(r.URL.Query().Get("limit")); raw != "" {
		if n, err := strconv.Atoi(raw); err == nil {
			limit = n
		}
	}
	vals := settings.Values(s.Reg)
	billing := catalog.BillingFromSettings(vals)
	writeJSON(w, http.StatusOK, catalog.CostDBResponse(q, limit, billing))
}
