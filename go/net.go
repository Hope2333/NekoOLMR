// Package net is the Go port of the Python net layer (net/__init__.py).
//
// The Python package deliberately re-exports only the linkparser public API
// at the top level and keeps import side effects at zero (no directory
// creation, no file writes, no processes). The Go package follows the same
// rule: this file has no imports and no initialisation side effects.
//
// The linkparser re-exports (Link, ParseResult, ParseLine, ParseLines,
// ParseText, EmitYAML, ...) are added here when internal/linkparser lands
// (P2.1 T2); store/log stay in their own internal packages.
package net
