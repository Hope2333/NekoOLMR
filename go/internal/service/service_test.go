package service

import (
	"os"
	"path/filepath"
	"reflect"
	"regexp"
	"runtime"
	"sort"
	"strings"
	"testing"

	"neko-olmr/go/internal/preflight"
	"neko-olmr/go/internal/process"
)

func TestLlamaSpecMinimal(t *testing.T) {
	t.Setenv("HOME", "/tmp/neko-home")
	spec, args := LlamaSpec(map[string]any{
		"name": "m1",
		"path": "/models/m.gguf",
		"port": 8310,
		"host": "127.0.0.1",
	})
	want := []string{
		"--model", "/models/m.gguf",
		"--ctx-size", "32768",
		"--parallel", "1",
		"--flash-attn", "on",
		"--jinja",
		"--reasoning", "off",
		"--host", "127.0.0.1",
		"--port", "8310",
		"--alias", "m1",
		"--threads", "12",
		"--temp", "0.7",
		"--top-p", "0.8",
		"--min-p", "0",
		"--presence-penalty", "1.0",
		"--repeat-penalty", "1.0",
		"--repeat-last-n", "64",
		"--n-gpu-layers", "0",
		"--device", "none",
	}
	if !reflect.DeepEqual(args, want) {
		t.Fatalf("args mismatch\n got: %q\nwant: %q", args, want)
	}
	if !reflect.DeepEqual(spec.Args, args) {
		t.Fatal("spec.Args must equal returned args")
	}
	if spec.Name != "m1" || spec.Kind != "llama" || spec.Port != 8310 || spec.Readiness != ReadyHTTPHealth {
		t.Fatalf("spec = %+v", spec)
	}
}

// llamaCases is the embedded expectation table captured from the Python
// reference (gateway/gateway.py:1905-1948) for the six required config groups.
func TestLlamaSpecTable(t *testing.T) {
	t.Setenv("HOME", "/tmp/neko-home")
	t.Setenv("GATEWAY_LLAMA_BIN", "")
	baseExpected := func(cfg map[string]any, extra ...string) []string {
		name, _ := cfg["name"].(string)
		port := cfg["port"]
		return append([]string{
			"--model", cfg["path"].(string),
			"--ctx-size", "32768",
			"--parallel", "1",
			"--flash-attn", "on",
			"--jinja",
			"--reasoning", "off",
			"--host", "127.0.0.1",
			"--port", pyStr(port),
			"--alias", name,
			"--threads", "12",
			"--temp", "0.7",
			"--top-p", "0.8",
			"--min-p", "0",
			"--presence-penalty", "1.0",
			"--repeat-penalty", "1.0",
			"--repeat-last-n", "64",
			"--n-gpu-layers", "0",
			"--device", "none",
		}, extra...)
	}

	t.Run("minimal", func(t *testing.T) {
		cfg := map[string]any{"name": "min", "path": "/m/min.gguf", "port": 8310}
		_, args := LlamaSpec(cfg)
		if want := baseExpected(cfg); !reflect.DeepEqual(args, want) {
			t.Fatalf("got %q want %q", args, want)
		}
	})

	t.Run("vision_mmproj", func(t *testing.T) {
		cfg := map[string]any{
			"name": "vlm", "path": "/m/v.gguf", "port": 8311,
			"ctx": 8192, "vision": true, "mmproj": "~/mmproj.gguf",
		}
		_, args := LlamaSpec(cfg)
		want := baseExpected(cfg,
			"--mmproj", "/tmp/neko-home/mmproj.gguf",
		)
		want[3] = "8192" // --ctx-size value
		if !reflect.DeepEqual(args, want) {
			t.Fatalf("got %q want %q", args, want)
		}
		// mmproj without vision must be ignored (gateway only passes it for vision requests)
		cfg["vision"] = false
		_, args = LlamaSpec(cfg)
		wantNoMM := baseExpected(cfg)
		wantNoMM[3] = "8192"
		if !reflect.DeepEqual(args, wantNoMM) {
			t.Fatalf("non-vision args %q want %q", args, wantNoMM)
		}
	})

	t.Run("mtp", func(t *testing.T) {
		cfg := map[string]any{
			"name": "mtp", "path": "/m/m.gguf", "port": 8312,
			"mtp": "/m/draft.gguf",
		}
		_, args := LlamaSpec(cfg)
		want := baseExpected(cfg,
			"--model-draft", "/m/draft.gguf",
			"--spec-type", "draft-mtp",
			"--spec-draft-n-max", "4",
			"--spec-draft-n-min", "0",
			"--spec-draft-p-min", "0",
		)
		if !reflect.DeepEqual(args, want) {
			t.Fatalf("got %q want %q", args, want)
		}
	})

	t.Run("cache_type", func(t *testing.T) {
		cfg := map[string]any{
			"name": "ct", "path": "/m/c.gguf", "port": 8313,
			"cache_type": "q8_0",
		}
		_, args := LlamaSpec(cfg)
		want := baseExpected(cfg,
			"--cache-type-k", "q8_0",
			"--cache-type-v", "q8_0",
		)
		if !reflect.DeepEqual(args, want) {
			t.Fatalf("got %q want %q", args, want)
		}
	})

	t.Run("override_string", func(t *testing.T) {
		cfg := map[string]any{
			"name": "ovs", "path": "/m/o.gguf", "port": 8314,
			"override": "exps=CPU",
		}
		_, args := LlamaSpec(cfg)
		want := baseExpected(cfg, "-ot", "exps=CPU")
		if !reflect.DeepEqual(args, want) {
			t.Fatalf("got %q want %q", args, want)
		}
	})

	t.Run("override_array", func(t *testing.T) {
		cfg := map[string]any{
			"name": "ova", "path": "/m/o.gguf", "port": 8315,
			"override": []any{"exps=CPU", "blk.0=CPU"},
		}
		_, args := LlamaSpec(cfg)
		want := baseExpected(cfg, "-ot", "exps=CPU,blk.0=CPU")
		if !reflect.DeepEqual(args, want) {
			t.Fatalf("got %q want %q", args, want)
		}
	})

	t.Run("extra_args_top_k", func(t *testing.T) {
		cfg := map[string]any{
			"name": "ex", "path": "/m/e.gguf", "port": 8316,
			"extra_args": []any{"--no-mmap", "--verbose"}, "top_k": 20,
		}
		_, args := LlamaSpec(cfg)
		want := baseExpected(cfg,
			"--no-mmap", "--verbose",
			"--top-k", "20",
		)
		if !reflect.DeepEqual(args, want) {
			t.Fatalf("got %q want %q", args, want)
		}
	})

	t.Run("spec_type_only", func(t *testing.T) {
		cfg := map[string]any{
			"name": "st", "path": "/m/s.gguf", "port": 8317,
			"spec_type": "ngram",
		}
		_, args := LlamaSpec(cfg)
		want := baseExpected(cfg, "--spec-type", "ngram")
		if !reflect.DeepEqual(args, want) {
			t.Fatalf("got %q want %q", args, want)
		}
	})
}

// fullLlamaCfg enables every conditional branch.
func fullLlamaCfg() map[string]any {
	return map[string]any{
		"name":             "full",
		"path":             "/m/full.gguf",
		"port":             8398,
		"parallel":         2,
		"reasoning":        "on",
		"threads":          8,
		"temp":             0.5,
		"top_p":            0.9,
		"min_p":            0.05,
		"presence_penalty": 0.5,
		"n_gpu_layers":     99,
		"device":           "cuda",
		"extra_args":       []any{"--no-mmap"},
		"top_k":            20,
		"override":         "exps=CPU",
		"vision":           true,
		"mmproj":           "/m/mmproj.gguf",
		"cache_type":       "q8_0",
		"mtp":              "/m/draft.gguf",
	}
}

func TestLlamaFlagNamesMatchPythonReference(t *testing.T) {
	_, goArgs := LlamaSpec(fullLlamaCfg())
	goFlags := map[string]bool{}
	for _, arg := range goArgs {
		if !strings.HasPrefix(arg, "-") {
			continue
		}
		if arg == "--no-mmap" { // user extra_args value, not a flag constructed by LlamaSpec
			continue
		}
		goFlags[arg] = true
	}

	_, thisFile, _, ok := runtime.Caller(0)
	if !ok {
		t.Fatal("runtime.Caller failed")
	}
	repoRoot := filepath.Join(filepath.Dir(thisFile), "..", "..", "..")
	sourcePath := filepath.Join(repoRoot, "gateway", "gateway.py")
	data, err := os.ReadFile(sourcePath)
	if err != nil {
		t.Fatalf("cannot read python reference %s: %v", sourcePath, err)
	}
	source := string(data)
	startMarker := "args = [\n                LLAMA_BIN,"
	endMarker := "log_path = os.path.join(tempfile.gettempdir(), f\"llama-backend-{name}.log\")"
	start := strings.Index(source, startMarker)
	end := strings.Index(source, endMarker)
	if start < 0 || end < 0 || end <= start {
		t.Fatalf("python reference anchors not found in %s (gateway/gateway.py:1905-1948)", sourcePath)
	}
	segment := source[start:end]
	flagRe := regexp.MustCompile(`"(--[a-z0-9-]+|-ot)"`)
	pyFlags := map[string]bool{}
	for _, match := range flagRe.FindAllStringSubmatch(segment, -1) {
		pyFlags[match[1]] = true
	}
	if len(pyFlags) == 0 {
		t.Fatal("no flags extracted from python reference segment")
	}
	if !reflect.DeepEqual(goFlags, pyFlags) {
		goList := make([]string, 0, len(goFlags))
		for flag := range goFlags {
			goList = append(goList, flag)
		}
		pyList := make([]string, 0, len(pyFlags))
		for flag := range pyFlags {
			pyList = append(pyList, flag)
		}
		sort.Strings(goList)
		sort.Strings(pyList)
		t.Fatalf("flag set mismatch\ngo: %v\npy: %v", goList, pyList)
	}
}

func TestMihomoSpecAndResolve(t *testing.T) {
	home := t.TempDir()
	t.Setenv("HOME", home)
	oldDefault := preflight.DefaultMihomoBin
	preflight.DefaultMihomoBin = filepath.Join(home, "no-such-mihomo")
	defer func() { preflight.DefaultMihomoBin = oldDefault }()
	t.Setenv(preflight.MihomoBinEnv, "")
	t.Setenv(preflight.LegacyMihomoBinEnv, "")
	t.Setenv("PATH", t.TempDir())

	stateDir := filepath.Join(home, "state")
	spec := MihomoSpec(stateDir, "")
	wantArgs := []string{"-d", filepath.Join(stateDir, "run"), "-f", filepath.Join(stateDir, "run", "mihomo.yaml")}
	if !reflect.DeepEqual(spec.Args, wantArgs) || spec.Dir != filepath.Join(stateDir, "run") || spec.Kind != "mihomo" {
		t.Fatalf("spec = %+v", spec)
	}
	_, err := ResolveBinary(spec)
	if err == nil {
		t.Fatal("missing mihomo should error")
	}
	var procErr *process.ErrProcess
	if !asErrProcess(err, &procErr) || !strings.Contains(err.Error(), "bin/get-mihomo.sh") {
		t.Fatalf("err = %v", err)
	}

	fakeBin := filepath.Join(t.TempDir(), "mihomo")
	if err := os.WriteFile(fakeBin, []byte("#!/bin/sh\n"), 0o700); err != nil {
		t.Fatal(err)
	}
	t.Setenv(preflight.MihomoBinEnv, fakeBin)
	spec = MihomoSpec(stateDir, "")
	resolved, err := ResolveBinary(spec)
	if err != nil || resolved != fakeBin {
		t.Fatalf("resolved=%q err=%v", resolved, err)
	}
}

func asErrProcess(err error, target **process.ErrProcess) bool {
	procErr, ok := err.(*process.ErrProcess)
	if ok {
		*target = procErr
	}
	return ok
}

func TestLlamaResolveBinary(t *testing.T) {
	home := t.TempDir()
	t.Setenv("HOME", home)
	t.Setenv("GATEWAY_LLAMA_BIN", filepath.Join(home, "missing-llama-server"))
	if _, err := ResolveBinary(LlamaSpecMust(t, map[string]any{"path": "/m.gguf"})); err == nil || !strings.Contains(err.Error(), "GATEWAY_LLAMA_BIN") {
		t.Fatalf("err = %v", err)
	}

	binDir := t.TempDir()
	llamaPath := filepath.Join(binDir, "llama-server")
	if err := os.WriteFile(llamaPath, []byte("#!/bin/sh\n"), 0o700); err != nil {
		t.Fatal(err)
	}
	t.Setenv("GATEWAY_LLAMA_BIN", "")
	t.Setenv("PATH", binDir)
	resolved, err := ResolveBinary(LlamaSpecMust(t, map[string]any{"path": "/m.gguf"}))
	if err != nil || resolved != llamaPath {
		t.Fatalf("resolved=%q err=%v", resolved, err)
	}
	t.Setenv("GATEWAY_LLAMA_BIN", llamaPath)
	resolved, err = ResolveBinary(LlamaSpecMust(t, map[string]any{"path": "/m.gguf"}))
	if err != nil || resolved != llamaPath {
		t.Fatalf("env resolved=%q err=%v", resolved, err)
	}
}

func LlamaSpecMust(t *testing.T, cfg map[string]any) Spec {
	t.Helper()
	spec, _ := LlamaSpec(cfg)
	return spec
}

func TestOxrPvlSpecsAndEnvOverrides(t *testing.T) {
	home := t.TempDir()
	t.Setenv("HOME", home)
	t.Setenv("OXR_BIN", "")
	t.Setenv("OXR_PYTHON", "")
	t.Setenv("PVL_BIN", "")
	t.Setenv("PVL_PORT", "")

	oxr := OxrSpec()
	if oxr.Kind != "oxr" || oxr.Dir != filepath.Join(home, "opt", "OXR") || oxr.Env["PYTHONPATH"] != filepath.Join(home, "opt", "OXR") {
		t.Fatalf("oxr = %+v", oxr)
	}
	wantOxrArgs := []string{"serve", "--config", filepath.Join(home, "Projects", "NekoOLMR", "config", "oxr-config.yaml")}
	if !reflect.DeepEqual(oxr.Args, wantOxrArgs) {
		t.Fatalf("oxr args = %q", oxr.Args)
	}

	model := OxrModelSpec()
	if model.Kind != "oxr-model" || model.Env["OXR_DEVICE"] != "cuda" || model.Env["OXR_IDLE_EXIT"] != "600" || model.RestartPolicy != "always" {
		t.Fatalf("oxr-model = %+v", model)
	}
	wantModelArgs := []string{"-u", filepath.Join(home, "Projects", "NekoOLMR", "oxr-serving", "oxr_openai_server.py")}
	if !reflect.DeepEqual(model.Args, wantModelArgs) {
		t.Fatalf("oxr-model args = %q", model.Args)
	}

	pvl := PvlSpec()
	if pvl.Kind != "pvl" || pvl.Port != 8094 || pvl.Env["PVL_PORT"] != "8094" || pvl.Env["PVL_DEVICE"] != "cuda" || pvl.Env["PVL_IDLE_EXIT"] != "900" {
		t.Fatalf("pvl = %+v", pvl)
	}
	wantPvlArgs := []string{filepath.Join(home, "Projects", "NekoOLMR", "pvl", "pvl_server.py")}
	if !reflect.DeepEqual(pvl.Args, wantPvlArgs) {
		t.Fatalf("pvl args = %q", pvl.Args)
	}

	// missing binaries: errors carry the override env hint
	if _, err := ResolveBinary(oxr); err == nil || !strings.Contains(err.Error(), "OXR_BIN") {
		t.Fatalf("oxr resolve err = %v", err)
	}
	if _, err := ResolveBinary(model); err == nil || !strings.Contains(err.Error(), "OXR_PYTHON") {
		t.Fatalf("oxr-model resolve err = %v", err)
	}
	if _, err := ResolveBinary(pvl); err == nil || !strings.Contains(err.Error(), "PVL_BIN") {
		t.Fatalf("pvl resolve err = %v", err)
	}

	exe := filepath.Join(t.TempDir(), "fake-bin")
	if err := os.WriteFile(exe, []byte("#!/bin/sh\n"), 0o700); err != nil {
		t.Fatal(err)
	}
	t.Setenv("OXR_BIN", exe)
	t.Setenv("OXR_PYTHON", exe)
	t.Setenv("PVL_BIN", exe)
	t.Setenv("PVL_PORT", "8194")
	for name, spec := range map[string]Spec{"oxr": OxrSpec(), "oxr-model": OxrModelSpec(), "pvl": PvlSpec()} {
		resolved, err := ResolveBinary(spec)
		if err != nil || resolved != exe {
			t.Fatalf("%s resolved=%q err=%v", name, resolved, err)
		}
	}
	if port := PvlSpec().Port; port != 8194 {
		t.Fatalf("PVL_PORT override not applied: %d", port)
	}
}

func TestEnvSliceSorted(t *testing.T) {
	got := EnvSlice(map[string]string{"B": "2", "A": "1", "C": "3"})
	want := []string{"A=1", "B=2", "C=3"}
	if !reflect.DeepEqual(got, want) {
		t.Fatalf("got %q want %q", got, want)
	}
	if EnvSlice(nil) != nil {
		t.Fatal("nil env should yield nil slice")
	}
}

func TestPyStr(t *testing.T) {
	cases := []struct {
		value any
		want  string
	}{
		{1, "1"},
		{0.7, "0.7"},
		{0.80, "0.8"},
		{1.0, "1.0"},
		{0.0, "0.0"},
		{"x", "x"},
		{true, "True"},
	}
	for _, tc := range cases {
		if got := pyStr(tc.value); got != tc.want {
			t.Fatalf("pyStr(%v) = %q want %q", tc.value, got, tc.want)
		}
	}
}
