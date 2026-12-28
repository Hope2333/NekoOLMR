// Package net is the Go port of the Python net layer (net/__init__.py).
//
// The Python package deliberately re-exports only the linkparser public API
// at the top level and keeps import side effects at zero (no directory
// creation, no file writes, no processes). The Go package follows the same
// rule: this file only re-exports internal/linkparser and has no
// initialisation side effects. store/log stay in their own internal packages.
package net

import "neko-olmr/go/internal/linkparser"

// Type aliases for the linkparser public API.
type (
	Link           = linkparser.Link
	Proxy          = linkparser.Proxy
	DuplicateEvent = linkparser.DuplicateEvent
	ParseResult    = linkparser.ParseResult
	LinkParseError = linkparser.LinkParseError
	ErrorKind      = linkparser.ErrorKind
)

const (
	KindProxy         = linkparser.KindProxy
	KindSubscription  = linkparser.KindSubscription
	UnsupportedScheme = linkparser.UnsupportedScheme
	InvalidLink       = linkparser.InvalidLink
)

var (
	SupportedSchemes    = linkparser.SupportedSchemes
	SubscriptionSchemes = linkparser.SubscriptionSchemes
)

// NewProxy creates an empty insertion-ordered proxy.
func NewProxy() *Proxy { return linkparser.NewProxy() }

// ParseLine parses a single share link.
func ParseLine(line string) (*Link, *LinkParseError) { return linkparser.ParseLine(line) }

// ParseLines parses lines collecting errors, duplicates and subscriptions.
func ParseLines(lines []string) *ParseResult { return linkparser.ParseLines(lines) }

// ParseText splits text with Python splitlines semantics and parses lines.
func ParseText(text string) *ParseResult { return linkparser.ParseText(text) }

// EmitYAML renders proxies as a mihomo `proxies:` YAML section.
func EmitYAML(proxies []*Proxy) string { return linkparser.EmitYAML(proxies) }
