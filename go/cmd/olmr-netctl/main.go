// Command omlr-netctl is a minimal CLI for the Go net port (P2.1 T3 subset).
//
// Usage:
//
//	omlr-netctl genconfig            # minimal built-in input -> mihomo YAML on stdout
//	omlr-netctl genconfig < input.json
//
// stdin JSON shape:
//
//	{"config": {"bindings": {...}, "nodes": [...], "subscriptions": [...]},
//	 "state": {"secret": "..."},
//	 "ports": {"muse": 7999},          # optional
//	 "enhanced_mode": "fake-ip"}       # optional
//
// It does not touch the production config/state unless paths are supplied.
package main

import (
	"fmt"
	"io"
	"os"
	"strings"

	"neko-olmr/go/internal/genconfig"
)

const usage = `usage: omlr-netctl genconfig [< input.json]
  genconfig reads {"config": ..., "state": ..., "ports": ..., "enhanced_mode": ...}
  from stdin (JSON or YAML); with no stdin it renders the built-in minimal input.`

func main() {
	if len(os.Args) < 2 || os.Args[1] != "genconfig" {
		fmt.Fprintln(os.Stderr, usage)
		os.Exit(2)
	}
	if err := runGenconfig(os.Stdin, os.Stdout); err != nil {
		fmt.Fprintf(os.Stderr, "omlr-netctl: %v\n", err)
		os.Exit(1)
	}
}

func runGenconfig(in io.Reader, out io.Writer) error {
	data, err := readStdin(in)
	if err != nil {
		return err
	}
	var (
		config       *genconfig.OrderedMap
		state        *genconfig.OrderedMap
		ports        map[string]int
		enhancedMode = "fake-ip"
	)
	if len(strings.TrimSpace(string(data))) == 0 {
		config, state = minimalInput()
	} else {
		root, err := genconfig.ParseOrderedYAML(data)
		if err != nil {
			return err
		}
		config, state, ports, enhancedMode, err = decodeInput(root)
		if err != nil {
			return err
		}
	}
	cfg, err := genconfig.GenerateConfig(config, state, ports, enhancedMode)
	if err != nil {
		return err
	}
	_, err = io.WriteString(out, genconfig.RenderYAML(cfg))
	return err
}

func readStdin(in io.Reader) ([]byte, error) {
	if file, ok := in.(*os.File); ok {
		info, err := file.Stat()
		if err == nil && info.Mode()&os.ModeCharDevice != 0 {
			// Terminal: do not block waiting for input; use built-in minimal input.
			return nil, nil
		}
	}
	return io.ReadAll(in)
}

func minimalInput() (*genconfig.OrderedMap, *genconfig.OrderedMap) {
	bindings := genconfig.NewOrderedMap()
	muse := genconfig.NewOrderedMap()
	muse.Set("node", "")
	bindings.Set("muse", muse)
	config := genconfig.NewOrderedMap()
	config.Set("bindings", bindings)
	config.Set("nodes", []any{})
	config.Set("subscriptions", []any{})
	state := genconfig.NewOrderedMap()
	state.Set("secret", strings.Repeat("00", 32))
	return config, state
}

func decodeInput(root *genconfig.OrderedMap) (*genconfig.OrderedMap, *genconfig.OrderedMap, map[string]int, string, error) {
	config, state, ports, enhancedMode := (*genconfig.OrderedMap)(nil), (*genconfig.OrderedMap)(nil), map[string]int(nil), "fake-ip"

	configVal, hasConfig := root.Get("config")
	if !hasConfig {
		return nil, nil, nil, "", fmt.Errorf("stdin 缺少 config 字段")
	}
	config, ok := configVal.(*genconfig.OrderedMap)
	if !ok {
		return nil, nil, nil, "", fmt.Errorf("config 必须是映射")
	}
	stateVal, hasState := root.Get("state")
	if !hasState {
		return nil, nil, nil, "", fmt.Errorf("stdin 缺少 state 字段")
	}
	state, ok = stateVal.(*genconfig.OrderedMap)
	if !ok {
		return nil, nil, nil, "", fmt.Errorf("state 必须是映射")
	}
	if portsVal, hasPorts := root.Get("ports"); hasPorts && portsVal != nil {
		portsMap, ok := portsVal.(*genconfig.OrderedMap)
		if !ok {
			return nil, nil, nil, "", fmt.Errorf("ports 必须是映射")
		}
		ports = make(map[string]int, portsMap.Len())
		for _, name := range portsMap.Keys() {
			value, _ := portsMap.Get(name)
			var port int
			switch v := value.(type) {
			case int64:
				port = int(v)
			case int:
				port = v
			default:
				return nil, nil, nil, "", fmt.Errorf("ports.%s 必须是整数", name)
			}
			ports[name] = port
		}
	}
	if modeVal, hasMode := root.Get("enhanced_mode"); hasMode && modeVal != nil {
		mode, ok := modeVal.(string)
		if !ok {
			return nil, nil, nil, "", fmt.Errorf("enhanced_mode 必须是字符串")
		}
		enhancedMode = mode
	}
	return config, state, ports, enhancedMode, nil
}
