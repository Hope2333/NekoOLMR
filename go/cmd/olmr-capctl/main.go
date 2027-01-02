// Command olmr-capctl is the capability-probe CLI of the Go port (P2.4 T2).
//
// It wraps internal/capabilities (the Go port of gateway/capabilities.py) so
// the capability snapshot can be inspected, degraded-smoke-tested, and fed
// into the Python<->Go parity check without a running gateway.
//
// Usage:
//
//	olmr-capctl capabilities [name] [--all] [--json] [--repo-root DIR]
//	olmr-capctl --version
//
// Defaults: `capabilities` with no arguments is `--all --json` — a single-line
// JSON document {schema_version, platform, capabilities} with the fixed 11
// capability ids. Non-JSON mode prints a tab-separated table with the
// columns id, available, reason, version. Unknown capability names are
// reported on stderr with exit 2 (the tool never panics on them).
package main

import (
	"encoding/json"
	"flag"
	"fmt"
	"io"
	"os"
	"strings"

	"neko-olmr/go/internal/capabilities"
)

// version mirrors internal/ctrlapi.Version (the Go implementation version
// reported by /health). It is defined here, not read from net.go, because
// net.go carries no version constant (P2.1 shipped the net layer without
// one); the value must stay in sync with internal/ctrlapi/server.go:30.
const version = "0.1.0"

const usage = `usage: olmr-capctl <command> [args]
commands:
  capabilities [name] [--all] [--json] [--repo-root DIR]
      Prints the capability snapshot (internal/capabilities.ProbeAll / Probe).
      No arguments: --all --json, a single-line JSON snapshot with the fixed
      11 capability ids. With a capability name: probes that one capability.
      --all             probe all 11 capabilities (default)
      --json            single-line JSON output (default; --json=false prints
                       a tab-separated table: id <TAB> available <TAB> reason
                       <TAB> version)
      --repo-root DIR   sets NEKO_REPO_ROOT for this invocation (RepoRoot
                       resolution: env -> executable -> cwd)
  --version
      Prints olmr-capctl <version> and exits 0.
exit codes: 0 success; 2 unknown command / unknown capability / bad usage.`

func main() {
	defer func() {
		if r := recover(); r != nil {
			fmt.Fprintf(os.Stderr, "olmr-capctl: internal error: %v\n", r)
			os.Exit(2)
		}
	}()
	args := os.Args[1:]
	if len(args) == 0 {
		fmt.Fprintln(os.Stderr, usage)
		os.Exit(2)
	}
	switch args[0] {
	case "--version":
		fmt.Printf("olmr-capctl %s\n", version)
	case "capabilities":
		os.Exit(runCapabilities(args[1:]))
	default:
		fmt.Fprintf(os.Stderr, "olmr-capctl: unknown command %q\n\n", args[0])
		fmt.Fprintln(os.Stderr, usage)
		os.Exit(2)
	}
}

func runCapabilities(args []string) int {
	flags, names := reorderFlags(args)

	fs := flag.NewFlagSet("capabilities", flag.ContinueOnError)
	fs.SetOutput(io.Discard)
	fs.Bool("all", true, "probe all 11 capabilities (default)")
	jsonOut := fs.Bool("json", true, "single-line JSON output (default); --json=false prints a tab-separated table")
	repoRoot := fs.String("repo-root", "", "set NEKO_REPO_ROOT for this invocation")
	fs.Bool("version", false, "print the olmr-capctl version and exit")
	if err := fs.Parse(flags); err != nil {
		fmt.Fprintln(os.Stderr, usage)
		return 2
	}
	if *repoRoot != "" {
		if err := os.Setenv("NEKO_REPO_ROOT", *repoRoot); err != nil {
			fmt.Fprintf(os.Stderr, "olmr-capctl: cannot set NEKO_REPO_ROOT: %v\n", err)
			return 2
		}
	}
	if len(names) > 1 {
		fmt.Fprintf(os.Stderr, "olmr-capctl: at most one capability name expected, got %d\n", len(names))
		return 2
	}
	if len(names) == 1 {
		return probeOne(names[0], *jsonOut)
	}
	snap := capabilities.ProbeAll()
	if *jsonOut {
		return writeJSON(os.Stdout, snap)
	}
	printAllTable()
	return 0
}

// probeOne handles `capabilities <name>`; unknown names exit 2 on stderr.
func probeOne(name string, jsonOut bool) int {
	if !knownCapability(name) {
		fmt.Fprintf(os.Stderr, "olmr-capctl: unknown capability %q (expected one of: %s)\n",
			name, strings.Join(capabilities.CapabilityIDs, ", "))
		return 2
	}
	p := capabilities.Probe(name)
	if jsonOut {
		return writeJSON(os.Stdout, p)
	}
	printProbeRow(name, p)
	return 0
}

func knownCapability(name string) bool {
	for _, id := range capabilities.CapabilityIDs {
		if id == name {
			return true
		}
	}
	return false
}

// writeJSON prints v as a single-line JSON document without HTML escaping.
func writeJSON(w io.Writer, v any) int {
	enc := json.NewEncoder(w)
	enc.SetEscapeHTML(false)
	if err := enc.Encode(v); err != nil {
		fmt.Fprintf(os.Stderr, "olmr-capctl: %v\n", err)
		return 2
	}
	return 0
}

func printAllTable() {
	printTableHeader()
	for _, id := range capabilities.CapabilityIDs {
		printProbeRow(id, capabilities.Probe(id))
	}
}

func printTableHeader() {
	fmt.Fprintln(os.Stdout, "id\tavailable\treason\tversion")
}

func printProbeRow(id string, p capabilities.ProbeResult) {
	fmt.Fprintf(os.Stdout, "%s\t%t\t%s\t%s\n",
		id, p.Available, deref(p.Reason), deref(p.Version))
}

func deref(p *string) string {
	if p == nil {
		return ""
	}
	return *p
}

// reorderFlags moves flags (and the space-separated value of --repo-root)
// before positional names so `capabilities gpu --json=false` parses the same
// as `capabilities --json=false gpu`. A token starting with "-" is treated
// as a flag; --repo-root additionally consumes its following value.
func reorderFlags(args []string) (flags, positional []string) {
	for i := 0; i < len(args); i++ {
		a := args[i]
		if !strings.HasPrefix(a, "-") || a == "-" {
			positional = append(positional, a)
			continue
		}
		flags = append(flags, a)
		base := strings.TrimLeft(a, "-")
		if eq := strings.IndexByte(base, '='); eq >= 0 {
			base = base[:eq] // --repo-root=DIR form is self-contained
		}
		if base == "repo-root" && i+1 < len(args) && !strings.HasPrefix(args[i+1], "-") {
			flags = append(flags, args[i+1])
			i++
		}
	}
	return flags, positional
}
