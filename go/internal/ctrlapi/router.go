package ctrlapi

import (
	"net/http"
)

// RouteKind distinguishes native Go handlers from data-plane bridge proxies.
type RouteKind int

const (
	// RouteNative is a route served by Go control-plane handlers.
	RouteNative RouteKind = iota
	// RouteBridge is proxied to OLMR_DATA_PLANE_URL.
	RouteBridge
)

// Route describes one registered /api/ui/* endpoint.
type Route struct {
	Method string
	Path   string
	Kind   RouteKind
}

// routeTable lists all 45 /api/ui/* routes (29 native + 16 bridge).
var routeTable = []Route{
	// ---- T2 native: registry / settings / action ----
	{"GET", "/api/ui/registry", RouteNative},
	{"POST", "/api/ui/registry", RouteNative},
	{"GET", "/api/ui/settings", RouteNative},
	{"POST", "/api/ui/settings", RouteNative},
	{"POST", "/api/ui/action", RouteNative},

	// ---- T3 native (registered; handlers land in wave 3) ----
	{"GET", "/api/ui/providers", RouteNative},
	{"POST", "/api/ui/providers", RouteNative},
	{"GET", "/api/ui/keys", RouteNative},
	{"POST", "/api/ui/keys", RouteNative},
	{"GET", "/api/ui/check-key", RouteNative},
	{"GET", "/api/ui/teams", RouteNative},
	{"POST", "/api/ui/teams", RouteNative},
	{"GET", "/api/ui/rules", RouteNative},
	{"POST", "/api/ui/rules", RouteNative},
	{"POST", "/api/ui/policy", RouteNative},
	{"GET", "/api/ui/plugins", RouteNative},
	{"POST", "/api/ui/plugins", RouteNative},
	{"GET", "/api/ui/gp/propose", RouteNative},
	{"POST", "/api/ui/gp/apply", RouteNative},
	{"POST", "/api/ui/gp/refresh", RouteNative},

	// ---- T4 native (registered; handlers land in wave 4) ----
	{"GET", "/api/ui/blueprints", RouteNative},
	{"POST", "/api/ui/blueprints", RouteNative},
	{"GET", "/api/ui/config/schema", RouteNative},
	{"GET", "/api/ui/config/handbook", RouteNative},
	{"POST", "/api/ui/config/lint", RouteNative},
	{"POST", "/api/ui/config/complete", RouteNative},
	{"GET", "/api/ui/opencode-catalog", RouteNative},
	{"GET", "/api/ui/model-cost-db", RouteNative},
	{"GET", "/api/ui/about", RouteNative},

	// ---- 16 data-plane bridge routes ----
	{"GET", "/api/ui/overview", RouteBridge},
	{"GET", "/api/ui/metrics", RouteBridge},
	{"GET", "/api/ui/metrics/history", RouteBridge},
	{"GET", "/api/ui/analysis", RouteBridge},
	{"GET", "/api/ui/billing", RouteBridge},
	{"POST", "/api/ui/billing/fx/refresh", RouteBridge},
	{"GET", "/api/ui/settlement", RouteBridge},
	{"GET", "/api/ui/logs", RouteBridge},
	{"POST", "/api/ui/logs", RouteBridge},
	{"GET", "/api/ui/notifications", RouteBridge},
	{"POST", "/api/ui/notifications/read-all", RouteBridge},
	{"POST", "/api/ui/notifications/{ntf_id}/read", RouteBridge},
	{"GET", "/api/ui/model-health", RouteBridge},
	{"POST", "/api/ui/model-health", RouteBridge},
	{"GET", "/api/ui/storage", RouteBridge},
	{"POST", "/api/ui/storage", RouteBridge},
}

// RouteTable returns a copy of the explicit route table.
func RouteTable() []Route {
	out := make([]Route, len(routeTable))
	copy(out, routeTable)
	return out
}

// registerRoutes wires /health, all 45 /api/ui/* routes and the JSON 404.
func (s *Server) registerRoutes(mux *http.ServeMux) {
	mux.HandleFunc("GET /health", s.handleHealth)
	for _, rt := range routeTable {
		route := rt
		pattern := route.Method + " " + route.Path
		var h http.HandlerFunc
		if route.Kind == RouteBridge {
			h = s.bridgeHandler
		} else {
			h = s.nativeHandler(route.Method, route.Path)
		}
		mux.HandleFunc(pattern, h)
	}
	// Catch-all: unknown paths get JSON 404.
	mux.HandleFunc("/", func(w http.ResponseWriter, r *http.Request) {
		writeErr(w, http.StatusNotFound, "not found")
	})
}

// nativeHandler returns the T2 handler when implemented, else a 501 placeholder
// (T3/T4 replace these in later waves).
func (s *Server) nativeHandler(method, path string) http.HandlerFunc {
	switch method + " " + path {
	case "GET /api/ui/registry":
		return s.handleRegistryGet
	case "POST /api/ui/registry":
		return s.handleRegistryPost
	case "GET /api/ui/settings":
		return s.handleSettingsGet
	case "POST /api/ui/settings":
		return s.handleSettingsPost
	case "POST /api/ui/action":
		return s.handleAction
	case "GET /api/ui/providers":
		return s.handleProvidersGet
	case "POST /api/ui/providers":
		return s.handleProvidersPost
	case "GET /api/ui/keys":
		return s.handleKeysGet
	case "POST /api/ui/keys":
		return s.handleKeysPost
	case "GET /api/ui/check-key":
		return s.handleCheckKey
	case "GET /api/ui/teams":
		return s.handleTeamsGet
	case "POST /api/ui/teams":
		return s.handleTeamsPost
	case "GET /api/ui/rules":
		return s.handleRulesGet
	case "POST /api/ui/rules":
		return s.handleRulesPost
	case "POST /api/ui/policy":
		return s.handlePolicyPost
	case "GET /api/ui/plugins":
		return s.handlePluginsGet
	case "POST /api/ui/plugins":
		return s.handlePluginsPost
	case "GET /api/ui/gp/propose":
		return s.handleGPPropose
	case "POST /api/ui/gp/apply":
		return s.handleGPApply
	case "POST /api/ui/gp/refresh":
		return s.handleGPRefresh
	case "GET /api/ui/blueprints":
		return s.handleBlueprintsGet
	case "POST /api/ui/blueprints":
		return s.handleBlueprintsPost
	case "GET /api/ui/config/schema":
		return s.handleConfigSchema
	case "GET /api/ui/config/handbook":
		return s.handleConfigHandbook
	case "POST /api/ui/config/lint":
		return s.handleConfigLint
	case "POST /api/ui/config/complete":
		return s.handleConfigComplete
	case "GET /api/ui/opencode-catalog":
		return s.handleOpencodeCatalog
	case "GET /api/ui/model-cost-db":
		return s.handleModelCostDB
	case "GET /api/ui/about":
		return s.handleAbout
	}
	return notImplementedHandler
}

// notImplementedHandler is the shared 501 placeholder for unwired native routes.
func notImplementedHandler(w http.ResponseWriter, r *http.Request) {
	writeErr(w, http.StatusNotImplemented, "not implemented")
}

func (s *Server) handleHealth(w http.ResponseWriter, r *http.Request) {
	resp := orderedKV(
		"ok", true,
		"service", "olmr-gateway",
		"impl", "go",
		"version", s.Cfg.Version,
	)
	writeJSON(w, http.StatusOK, resp)
}
