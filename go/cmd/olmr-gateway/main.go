// Command olmr-gateway is the Go control-plane gateway (P2.3).
package main

import (
	"context"
	"errors"
	"flag"
	"fmt"
	"log"
	"net"
	"net/http"
	"net/url"
	"os"
	"os/signal"
	"strconv"
	"strings"
	"syscall"
	"time"

	"neko-olmr/go/internal/ctrlapi"
	"neko-olmr/go/internal/registry"
	"neko-olmr/go/internal/settings"
	"neko-olmr/go/internal/webui"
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
	webuiDir := flag.String("webui", "", "optional webui directory (disk mode); empty uses embedded assets")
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
		WebUI: *webuiDir,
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

	// /ui is served by internal/webui (embed by default, disk when --webui is set);
	// everything else falls through to the ctrlapi handler.
	uiMode := webui.ModeEmbed
	if strings.TrimSpace(*webuiDir) != "" {
		uiMode = webui.ModeDisk
	}
	uiHandler := webui.Handler(*webuiDir, uiMode)
	base := srv.Handler()
	root := http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		p := r.URL.Path
		if p == "/ui" || strings.HasPrefix(p, "/ui/") {
			uiHandler.ServeHTTP(w, r)
			return
		}
		base.ServeHTTP(w, r)
	})

	addr := net.JoinHostPort(*bind, strconv.Itoa(*port))
	ln, err := net.Listen("tcp", addr)
	if err != nil {
		fmt.Fprintf(os.Stderr, "[olmr-gateway] listen %s: %v\n", addr, err)
		os.Exit(1)
	}
	httpSrv := &http.Server{Handler: root}
	errCh := make(chan error, 1)
	go func() {
		err := httpSrv.Serve(ln)
		if errors.Is(err, http.ErrServerClosed) {
			err = nil
		}
		errCh <- err
	}()

	log.Printf("[olmr-gateway] listening on %s (registry=%s, data-plane=%v, webui=%s)", addr, *configPath, dp != nil, uiMode)
	select {
	case <-ctx.Done():
		shutCtx, cancel := context.WithTimeout(context.Background(), 5*time.Second)
		defer cancel()
		_ = httpSrv.Shutdown(shutCtx)
		if err := <-errCh; err != nil {
			fmt.Fprintf(os.Stderr, "[olmr-gateway] server error: %v\n", err)
			os.Exit(1)
		}
	case err := <-errCh:
		if err != nil {
			fmt.Fprintf(os.Stderr, "[olmr-gateway] server error: %v\n", err)
			os.Exit(1)
		}
	}
}
