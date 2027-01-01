// Command olmr-gateway is the Go control-plane gateway (P2.3).
package main

import (
	"context"
	"flag"
	"fmt"
	"log"
	"net/url"
	"os"
	"os/signal"
	"strconv"
	"strings"
	"syscall"

	"neko-olmr/go/internal/ctrlapi"
	"neko-olmr/go/internal/registry"
	"neko-olmr/go/internal/settings"
)

func envOr(key, def string) string {
	if v := os.Getenv(key); v != "" {
		return v
	}
	return def
}

func main() {
	defaultConfig := envOr("GATEWAY_REGISTRY", "./gateway/registry.json")
	defaultPortStr := envOr("GATEWAY_PORT", "8100")
	defaultPort, err := strconv.Atoi(defaultPortStr)
	if err != nil {
		defaultPort = 8100
	}
	defaultBind := envOr("GATEWAY_BIND_HOST", "127.0.0.1")
	defaultDataPlane := os.Getenv("OLMR_DATA_PLANE_URL")

	configPath := flag.String("config", defaultConfig, "path to registry.json")
	port := flag.Int("port", defaultPort, "listen port")
	bind := flag.String("bind", defaultBind, "listen address")
	webui := flag.String("webui", "", "optional webui directory (consumed in T5)")
	dataPlaneURL := flag.String("data-plane-url", defaultDataPlane, "data plane base URL")
	flag.Parse()

	reg, err := registry.Load(*configPath)
	if err != nil {
		log.Fatalf("[olmr-gateway] load registry %s: %v", *configPath, err)
	}

	var dp *url.URL
	if raw := strings.TrimSpace(*dataPlaneURL); raw != "" {
		u, err := url.Parse(raw)
		if err != nil || u.Scheme == "" || u.Host == "" {
			log.Printf("[olmr-gateway] invalid data plane URL %q: %v", raw, err)
		} else {
			dp = u
		}
	}

	srv := ctrlapi.New(reg, ctrlapi.Config{
		Bind:  *bind,
		Port:  *port,
		WebUI: *webui,
	})
	srv.DataPlane = dp

	// Apply persisted settings (hooks update LAN access + idle threshold).
	settings.ApplyPersisted(reg, srv.Hooks)

	// Single-writer lock: on failure enter read-only mode with warning.
	lock, err := reg.Lock()
	if err != nil {
		reg.SetReadOnly(true)
		log.Printf("[olmr-gateway] WARNING: registry lock unavailable (%v); running read-only (D9 single writer)", err)
	} else if lock != nil {
		defer lock.Release()
	}

	ctx, stop := signal.NotifyContext(context.Background(), syscall.SIGINT, syscall.SIGTERM)
	defer stop()

	log.Printf("[olmr-gateway] listening on %s:%d (registry=%s, data-plane=%v)", *bind, *port, *configPath, dp != nil)
	if err := srv.Run(ctx); err != nil {
		fmt.Fprintf(os.Stderr, "[olmr-gateway] server error: %v\n", err)
		os.Exit(1)
	}
}
