// Package service holds the service-agnostic launch specifications for the
// supervised processes (mihomo, llama-server, oxr-serve, oxr-model, pvl-serve).
// Parameter construction mirrors the Python reference in gateway/gateway.py
// (llama) and deploy/systemd/*.service (oxr/pvl defaults).
package service

import (
	"fmt"
	"math"
	"os"
	"os/exec"
	"path/filepath"
	"strconv"
	"strings"

	"neko-olmr/go/internal/preflight"
	"neko-olmr/go/internal/process"
)

// Readiness selects the post-spawn readiness probe strategy.
type Readiness int

const (
	// ReadyHTTPHealth polls GET http://127.0.0.1:<port>/health for 200.
	ReadyHTTPHealth Readiness = iota
	// ReadyMihomoVersion polls the mihomo external controller /version.
	ReadyMihomoVersion
	// ReadyTCP checks the TCP port accepts connections.
	ReadyTCP
)

// Spec describes a launchable service.
type Spec struct {
	Name          string
	Kind          string
	Binary        string
	Args          []string
	Env           map[string]string
	Dir           string
	Port          int
	Readiness     Readiness
	RestartPolicy string
}

func envOr(key, fallback string) string {
	if value := os.Getenv(key); value != "" {
		return value
	}
	return fallback
}

func homeDir() string {
	home, err := os.UserHomeDir()
	if err != nil {
		return ""
	}
	return home
}

// MihomoSpec builds the mihomo launch spec: -d <stateDir>/run -f <stateDir>/run/mihomo.yaml.
func MihomoSpec(stateDir, mihomoBin string) Spec {
	runDir := filepath.Join(stateDir, "run")
	return Spec{
		Name:          "mihomo",
		Kind:          "mihomo",
		Binary:        mihomoBin,
		Args:          []string{"-d", runDir, "-f", filepath.Join(runDir, "mihomo.yaml")},
		Dir:           runDir,
		Readiness:     ReadyMihomoVersion,
		RestartPolicy: "on-failure",
	}
}

// OxrSpec builds the oxr-serve default spec (deploy/systemd/oxr-serve.service).
func OxrSpec() Spec {
	home := homeDir()
	oxrDir := filepath.Join(home, "opt", "OXR")
	binary := envOr("OXR_BIN", filepath.Join(home, ".venvs", "oxr", "bin", "oxr"))
	configPath := envOr("OXR_CONFIG", filepath.Join(home, "Projects", "NekoOLMR", "config", "oxr-config.yaml"))
	return Spec{
		Name:          "oxr-serve",
		Kind:          "oxr",
		Binary:        binary,
		Args:          []string{"serve", "--config", configPath},
		Env:           map[string]string{"PYTHONPATH": oxrDir},
		Dir:           oxrDir,
		Readiness:     ReadyTCP,
		RestartPolicy: "on-failure",
	}
}

// OxrModelSpec builds the oxr-model default spec (deploy/systemd/oxr-model.service).
func OxrModelSpec() Spec {
	home := homeDir()
	serveDir := filepath.Join(home, "Projects", "NekoOLMR", "oxr-serving")
	binary := envOr("OXR_PYTHON", filepath.Join(home, ".venvs", "oxr", "bin", "python"))
	return Spec{
		Name:   "oxr-model",
		Kind:   "oxr-model",
		Binary: binary,
		Args:   []string{"-u", filepath.Join(serveDir, "oxr_openai_server.py")},
		Env: map[string]string{
			"OXR_DEVICE":      "cuda",
			"OXR_DTYPE":       "bf16",
			"OXR_CUDNN":       "0",
			"OXR_IDLE_UNLOAD": "60",
			"OXR_IDLE_EXIT":   "600",
		},
		Dir:           serveDir,
		Readiness:     ReadyTCP,
		RestartPolicy: "always",
	}
}

// PvlSpec builds the pvl-serve default spec (deploy/systemd/pvl-serve.service).
func PvlSpec() Spec {
	home := homeDir()
	serveDir := filepath.Join(home, "Projects", "NekoOLMR", "pvl")
	binary := envOr("PVL_BIN", envOr("OXR_PYTHON", filepath.Join(home, ".venvs", "oxr", "bin", "python")))
	port := 8094
	if raw := os.Getenv("PVL_PORT"); raw != "" {
		if parsed, err := strconv.Atoi(raw); err == nil && parsed > 0 {
			port = parsed
		}
	}
	return Spec{
		Name:   "pvl-serve",
		Kind:   "pvl",
		Binary: binary,
		Args:   []string{filepath.Join(serveDir, "pvl_server.py")},
		Env: map[string]string{
			"PVL_PORT":           strconv.Itoa(port),
			"PVL_DEVICE":         "cuda",
			"PVL_IDLE_UNLOAD":    "120",
			"PVL_IDLE_EXIT":      "900",
			"PVL_MAX_NEW_TOKENS": "1024",
		},
		Dir:           serveDir,
		Port:          port,
		Readiness:     ReadyTCP,
		RestartPolicy: "always",
	}
}

// expand home-relative paths like Python's os.path.expanduser(str(path)).
func expand(path string) string {
	if path == "~" || strings.HasPrefix(path, "~/") {
		home := homeDir()
		if path == "~" {
			return home
		}
		return filepath.Join(home, path[2:])
	}
	return path
}

// pyStr renders a config value like Python's str(): ints without decimal,
// float64 in shortest form with a trailing ".0" for integral values.
func pyStr(value any) string {
	switch v := value.(type) {
	case nil:
		return "None"
	case string:
		return v
	case bool:
		if v {
			return "True"
		}
		return "False"
	case int:
		return strconv.Itoa(v)
	case int64:
		return strconv.FormatInt(v, 10)
	case float64:
		if math.IsNaN(v) || math.IsInf(v, 0) {
			return strconv.FormatFloat(v, 'g', -1, 64)
		}
		if v == math.Trunc(v) {
			return strconv.FormatFloat(v, 'f', 1, 64)
		}
		return strconv.FormatFloat(v, 'f', -1, 64)
	case float32:
		return pyStr(float64(v))
	default:
		return fmt.Sprint(value)
	}
}

func cfgGet(cfg map[string]any, key string, fallback any) any {
	if cfg == nil {
		return fallback
	}
	if value, ok := cfg[key]; ok && value != nil {
		return value
	}
	return fallback
}

func cfgStr(cfg map[string]any, key, fallback string) string {
	return pyStr(cfgGet(cfg, key, fallback))
}

func truthy(value any) bool {
	switch v := value.(type) {
	case nil:
		return false
	case bool:
		return v
	case string:
		return v != ""
	case int:
		return v != 0
	case int64:
		return v != 0
	case float64:
		return v != 0
	default:
		return true
	}
}

func cfgInt(cfg map[string]any, key string, fallback int) int {
	value := cfgGet(cfg, key, fallback)
	switch v := value.(type) {
	case int:
		return v
	case int64:
		return int(v)
	case float64:
		return int(v)
	case string:
		if parsed, err := strconv.Atoi(v); err == nil {
			return parsed
		}
	}
	return fallback
}

// LlamaSpec builds the llama-server launch spec/args aligned with
// gateway/gateway.py:1905-1948. The returned args slice excludes the binary
// (Spec.Binary carries it). cfg["vision"] enables --mmproj (the gateway only
// passes mmproj for vision requests).
func LlamaSpec(cfg map[string]any) (Spec, []string) {
	name := cfgStr(cfg, "name", cfgStr(cfg, "alias", "llama"))
	if name == "" {
		name = "llama"
	}
	host := cfgStr(cfg, "host", envOr("GATEWAY_HOST", "127.0.0.1"))
	port := cfgInt(cfg, "port", 0)
	ctxVal := cfgInt(cfg, "ctx", 32768)
	if ctxVal <= 0 {
		ctxVal = cfgInt(cfg, "ctx", 32768)
	}
	if ctxVal <= 0 {
		ctxVal = 32768
	}
	useVision := truthy(cfgGet(cfg, "vision", false))

	args := []string{
		"--model", expand(cfgStr(cfg, "path", "")),
		"--ctx-size", strconv.Itoa(ctxVal),
		"--parallel", pyStr(cfgGet(cfg, "parallel", 1)),
		"--flash-attn", "on",
		"--jinja",
		"--reasoning", cfgStr(cfg, "reasoning", "off"),
		"--host", host,
		"--port", strconv.Itoa(port),
		"--alias", name,
		"--threads", pyStr(cfgGet(cfg, "threads", 12)),
		"--temp", pyStr(cfgGet(cfg, "temp", 0.7)),
		"--top-p", pyStr(cfgGet(cfg, "top_p", 0.80)),
		"--min-p", pyStr(cfgGet(cfg, "min_p", 0)),
		"--presence-penalty", pyStr(cfgGet(cfg, "presence_penalty", 1.0)),
		"--repeat-penalty", "1.0",
		"--repeat-last-n", "64",
		"--n-gpu-layers", pyStr(cfgGet(cfg, "n_gpu_layers", 0)),
		"--device", cfgStr(cfg, "device", "none"),
	}
	if extra, ok := cfg["extra_args"]; ok && extra != nil {
		switch list := extra.(type) {
		case []any:
			if len(list) > 0 {
				for _, item := range list {
					args = append(args, pyStr(item))
				}
			}
		case []string:
			args = append(args, list...)
		}
	}
	if topK, ok := cfg["top_k"]; ok && truthy(topK) {
		args = append(args, "--top-k", pyStr(topK))
	}
	if override, ok := cfg["override"]; ok && truthy(override) {
		switch ov := override.(type) {
		case string:
			args = append(args, "-ot", ov)
		case []any:
			parts := make([]string, 0, len(ov))
			for _, item := range ov {
				parts = append(parts, pyStr(item))
			}
			args = append(args, "-ot", strings.Join(parts, ","))
		case []string:
			args = append(args, "-ot", strings.Join(ov, ","))
		}
	}
	if useVision {
		if mmproj, ok := cfg["mmproj"]; ok && truthy(mmproj) {
			args = append(args, "--mmproj", expand(pyStr(mmproj)))
		}
	}
	if cacheType, ok := cfg["cache_type"]; ok && truthy(cacheType) {
		value := pyStr(cacheType)
		args = append(args, "--cache-type-k", value, "--cache-type-v", value)
	}
	if mtp, ok := cfg["mtp"]; ok && truthy(mtp) {
		args = append(args,
			"--model-draft", expand(pyStr(mtp)),
			"--spec-type", cfgStr(cfg, "spec_type", "draft-mtp"),
			"--spec-draft-n-max", pyStr(cfgGet(cfg, "spec_n_max", 4)),
			"--spec-draft-n-min", pyStr(cfgGet(cfg, "spec_n_min", 0)),
			"--spec-draft-p-min", pyStr(cfgGet(cfg, "spec_p_min", 0)),
		)
	} else if specType, ok := cfg["spec_type"]; ok && truthy(specType) {
		args = append(args, "--spec-type", pyStr(specType))
	}

	binary := os.Getenv("GATEWAY_LLAMA_BIN")
	spec := Spec{
		Name:          name,
		Kind:          "llama",
		Binary:        binary,
		Args:          args,
		Port:          port,
		Readiness:     ReadyHTTPHealth,
		RestartPolicy: "on-failure",
	}
	return spec, args
}

func isExecutable(path string) bool {
	info, err := os.Stat(path)
	return err == nil && info.Mode().IsRegular() && info.Mode()&0o111 != 0
}

// ResolveBinary resolves the executable path for spec. Missing binaries return
// a *process.ErrProcess with an actionable hint (bin/get-mihomo.sh for mihomo,
// GATEWAY_LLAMA_BIN for llama, OXR_BIN/OXR_PYTHON/PVL_BIN for the others).
func ResolveBinary(spec Spec) (string, error) {
	switch spec.Kind {
	case "mihomo":
		check := preflight.CheckMihomo(spec.Binary)
		if hint := check.Hint(); hint != nil {
			return "", &process.ErrProcess{Message: *hint}
		}
		return check.Path, nil
	case "llama":
		candidate := expand(spec.Binary)
		if candidate == "" {
			candidate = expand(os.Getenv("GATEWAY_LLAMA_BIN"))
		}
		if candidate == "" {
			if located, err := exec.LookPath("llama-server"); err == nil {
				candidate = located
			}
		}
		if candidate == "" || !isExecutable(candidate) {
			return "", &process.ErrProcess{Message: fmt.Sprintf(
				"llama-server 不可执行：%q。请在 gateway.env 设置 GATEWAY_LLAMA_BIN=<llama-server 绝对路径>，或把 llama-server 放入 PATH。",
				candidate)}
		}
		return candidate, nil
	default:
		hintEnv := "OXR_BIN"
		switch spec.Kind {
		case "oxr-model":
			hintEnv = "OXR_PYTHON"
		case "pvl":
			hintEnv = "PVL_BIN"
		}
		candidate := expand(spec.Binary)
		if candidate == "" || !isExecutable(candidate) {
			return "", &process.ErrProcess{Message: fmt.Sprintf(
				"%s 可执行文件不可用：%q。请设置 %s 指向可执行文件。",
				spec.Name, candidate, hintEnv)}
		}
		return candidate, nil
	}
}

// EnvSlice converts Spec.Env into KEY=VALUE entries (sorted for determinism).
func EnvSlice(env map[string]string) []string {
	if len(env) == 0 {
		return nil
	}
	keys := make([]string, 0, len(env))
	for key := range env {
		keys = append(keys, key)
	}
	// small maps: insertion sort keeps stdlib-only and deterministic
	for i := 1; i < len(keys); i++ {
		for j := i; j > 0 && keys[j] < keys[j-1]; j-- {
			keys[j], keys[j-1] = keys[j-1], keys[j]
		}
	}
	out := make([]string, 0, len(keys))
	for _, key := range keys {
		out = append(out, key+"="+env[key])
	}
	return out
}
