package genconfig

// Minimal YAML block-style emitter reproducing PyYAML 6 safe_dump output for
// the node shapes genconfig produces (ordered maps, lists, scalars):
//   - 2-space indent for nested mappings;
//   - INDENTLESS block sequences (items share the mapping key column, which is
//     what PyYAML default_flow_style=False emits; yaml.v3 always indents them);
//   - scalar quoting per PyYAML analyze_scalar + implicit resolver rules
//     (e.g. '000...0' single-quoted because it resolves as an int, Chinese kept
//     plain because allow_unicode=True, MATCH,GLOBAL plain because the comma
//     is only a flow indicator).
// Rationale: yaml.v3 cannot reproduce PyYAML's indentless sequences or quote
// style, and render_yaml must be byte-identical to net/genconfig.py:239.
// ADR/risk-1 in .omo/plans/go-net-port.md permits this minimal emitter.

import (
	"fmt"
	"math"
	"regexp"
	"strconv"
	"strings"
)

var (
	yamlBoolRE  = regexp.MustCompile(`^(?:yes|Yes|YES|no|No|NO|true|True|TRUE|false|False|FALSE|on|On|ON|off|Off|OFF)$`)
	yamlNullRE  = regexp.MustCompile(`^(?:~|null|Null|NULL|)$`)
	yamlIntRE   = regexp.MustCompile(`^(?:[-+]?0b[0-1_]+|[-+]?0[0-7_]+|[-+]?(?:0|[1-9][0-9_]*)|[-+]?0x[0-9a-fA-F_]+|[-+]?[1-9][0-9_]*(?::[0-5]?[0-9])+)$`)
	yamlFloatRE = regexp.MustCompile(`^(?:[-+]?(?:[0-9][0-9_]*)\.[0-9_]*(?:[eE][-+][0-9]+)?|\.[0-9][0-9_]*(?:[eE][-+][0-9]+)?|[-+]?[0-9][0-9_]*(?::[0-5]?[0-9])+\.[0-9_]*|[-+]?\.(?:inf|Inf|INF)|\.(?:nan|NaN|NAN))$`)
	yamlTimeRE  = regexp.MustCompile(`^(?:[0-9]{4}-[0-9]{2}-[0-9]{2}|[0-9]{4}-[0-9]{1,2}-[0-9]{1,2}(?:[Tt]|[ \t]+)[0-9]{1,2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]*)?(?:[ \t]*(?:Z|[-+][0-9]{1,2}(?::[0-9]{2})?))?)$`)
)

type emitter struct {
	b strings.Builder
}

func emitYAML(v any) string {
	e := &emitter{}
	switch node := v.(type) {
	case *OrderedMap:
		if node.Len() == 0 {
			return "{}\n"
		}
		e.emitMapEntries(node, 0, false)
	case map[string]any:
		m, _ := asOrdered(node)
		if m.Len() == 0 {
			return "{}\n"
		}
		e.emitMapEntries(m, 0, false)
	case []any:
		if len(node) == 0 {
			return "[]\n"
		}
		e.emitSeqBlock(node, 0)
	default:
		e.b.WriteString(scalarText(v, 2))
		e.b.WriteByte('\n')
	}
	return e.b.String()
}

// emitMapEntries writes a mapping block. When firstInline is true the first
// key is written without indentation (used after a "- " sequence marker).
func (e *emitter) emitMapEntries(m *OrderedMap, keyIndent int, firstInline bool) {
	for index, key := range m.Keys() {
		if index > 0 || !firstInline {
			e.b.WriteString(strings.Repeat(" ", keyIndent))
		}
		value, _ := m.Get(key)
		e.b.WriteString(scalarText(key, keyIndent+2))
		e.b.WriteByte(':')
		e.emitValueAfterColon(value, keyIndent)
	}
}

func (e *emitter) emitValueAfterColon(value any, keyIndent int) {
	switch node := value.(type) {
	case *OrderedMap:
		if node.Len() == 0 {
			e.b.WriteString(" {}\n")
			return
		}
		e.b.WriteByte('\n')
		e.emitMapEntries(node, keyIndent+2, false)
	case map[string]any:
		m, _ := asOrdered(node)
		if m.Len() == 0 {
			e.b.WriteString(" {}\n")
			return
		}
		e.b.WriteByte('\n')
		e.emitMapEntries(m, keyIndent+2, false)
	case []any:
		if len(node) == 0 {
			e.b.WriteString(" []\n")
			return
		}
		e.b.WriteByte('\n')
		e.emitSeqBlock(node, keyIndent)
	case []string:
		if len(node) == 0 {
			e.b.WriteString(" []\n")
			return
		}
		e.b.WriteByte('\n')
		items := make([]any, len(node))
		for i, item := range node {
			items[i] = item
		}
		e.emitSeqBlock(items, keyIndent)
	default:
		e.b.WriteByte(' ')
		e.b.WriteString(scalarText(value, keyIndent+2))
		e.b.WriteByte('\n')
	}
}

// emitSeqBlock writes a block sequence with items at indent (PyYAML indentless).
func (e *emitter) emitSeqBlock(items []any, indent int) {
	for _, item := range items {
		e.b.WriteString(strings.Repeat(" ", indent))
		e.b.WriteString("- ")
		e.emitSeqItem(item, indent+2)
	}
}

func (e *emitter) emitSeqItem(value any, contentIndent int) {
	switch node := value.(type) {
	case *OrderedMap:
		if node.Len() == 0 {
			e.b.WriteString("{}\n")
			return
		}
		e.emitMapEntries(node, contentIndent, true)
	case map[string]any:
		m, _ := asOrdered(node)
		if m.Len() == 0 {
			e.b.WriteString("{}\n")
			return
		}
		e.emitMapEntries(m, contentIndent, true)
	case []any:
		if len(node) == 0 {
			e.b.WriteString("[]\n")
			return
		}
		e.b.WriteString("- ")
		items := node
		for i, item := range items {
			if i > 0 {
				e.b.WriteString(strings.Repeat(" ", contentIndent+2))
			}
			e.b.WriteString("- ")
			e.emitSeqItem(item, contentIndent+4)
		}
	default:
		e.b.WriteString(scalarText(value, contentIndent))
		e.b.WriteByte('\n')
	}
}

func scalarText(value any, contIndent int) string {
	switch v := value.(type) {
	case nil:
		return "null"
	case string:
		return scalarString(v, contIndent)
	case bool:
		if v {
			return "true"
		}
		return "false"
	case int:
		return strconv.Itoa(v)
	case int64:
		return strconv.FormatInt(v, 10)
	case int32:
		return strconv.Itoa(int(v))
	case float64:
		return pyFloat(v)
	case float32:
		return pyFloat(float64(v))
	default:
		return scalarString(fmt.Sprint(v), contIndent)
	}
}

func pyFloat(f float64) string {
	if math.IsNaN(f) {
		return ".nan"
	}
	if math.IsInf(f, 1) {
		return ".inf"
	}
	if math.IsInf(f, -1) {
		return "-.inf"
	}
	s := strconv.FormatFloat(f, 'g', -1, 64)
	if !strings.ContainsAny(s, ".eE") {
		s += ".0"
	}
	return s
}

func scalarString(s string, contIndent int) string {
	allowPlain, allowSingle := analyzeScalar(s)
	if allowPlain && s != "" && !resolvesToNonString(s) {
		return s
	}
	if allowSingle {
		return singleQuote(s, contIndent)
	}
	return doubleQuote(s)
}

func isWhitespace(r rune) bool {
	switch r {
	case 0, ' ', '\t', '\r', '\n', 0x85, 0x2028, 0x2029:
		return true
	}
	return false
}

func isBreak(r rune) bool {
	return r == '\n' || r == 0x85 || r == 0x2028 || r == 0x2029
}

// analyzeScalar mirrors PyYAML Emitter.analyze_scalar for allow_unicode=True.
func analyzeScalar(s string) (allowPlain, allowSingle bool) {
	if s == "" {
		return true, true
	}
	chars := []rune(s)
	blockIndicators := false
	flowIndicators := false
	lineBreaks := false
	specialCharacters := false
	leadingSpace := false
	leadingBreak := false
	trailingSpace := false
	trailingBreak := false
	breakSpace := false
	spaceBreak := false

	if strings.HasPrefix(s, "---") || strings.HasPrefix(s, "...") {
		blockIndicators = true
		flowIndicators = true
	}

	previousSpace := false
	previousBreak := false

	for i := 0; i < len(chars); i++ {
		ch := chars[i]
		precededByWhitespace := i > 0 && isWhitespace(chars[i-1])
		followedByWhitespace := i+1 >= len(chars) || isWhitespace(chars[i+1])
		if i == 0 {
			if strings.ContainsRune("#,[]{}&*!|>'\"%@`", ch) {
				flowIndicators = true
				blockIndicators = true
			}
			if ch == '?' || ch == ':' {
				flowIndicators = true
				if followedByWhitespace {
					blockIndicators = true
				}
			}
			if ch == '-' && followedByWhitespace {
				flowIndicators = true
				blockIndicators = true
			}
		} else {
			if strings.ContainsRune(",?[]{}", ch) {
				flowIndicators = true
			}
			if ch == ':' {
				flowIndicators = true
				if followedByWhitespace {
					blockIndicators = true
				}
			}
			if ch == '#' && precededByWhitespace {
				flowIndicators = true
				blockIndicators = true
			}
		}
		if isBreak(ch) {
			lineBreaks = true
		}
		if !(ch == '\n' || (ch >= 0x20 && ch <= 0x7E)) {
			if (ch == 0x85 || (ch >= 0xA0 && ch <= 0xD7FF) || (ch >= 0xE000 && ch <= 0xFFFD) || (ch >= 0x10000 && ch < 0x10FFFF)) && ch != 0xFEFF {
				// unicode_characters: allowed because allow_unicode=True
			} else {
				specialCharacters = true
			}
		}
		if ch == ' ' {
			if i == 0 {
				leadingSpace = true
			}
			if i == len(chars)-1 {
				trailingSpace = true
			}
			if previousBreak {
				breakSpace = true
			}
			previousSpace = true
			previousBreak = false
		} else if isBreak(ch) {
			if i == 0 {
				leadingBreak = true
			}
			if i == len(chars)-1 {
				trailingBreak = true
			}
			if previousSpace {
				spaceBreak = true
			}
			previousSpace = false
			previousBreak = true
		} else {
			previousSpace = false
			previousBreak = false
		}
	}

	allowPlain = true
	allowSingle = true
	if leadingSpace || leadingBreak || trailingSpace || trailingBreak {
		allowPlain = false
	}
	if breakSpace {
		allowPlain = false
		allowSingle = false
	}
	if spaceBreak || specialCharacters {
		allowPlain = false
		allowSingle = false
	}
	if lineBreaks {
		allowPlain = false
	}
	if flowIndicators {
		// flow plain is disallowed; block plain is unaffected
	}
	if blockIndicators {
		allowPlain = false
	}
	return allowPlain, allowSingle
}

// resolvesToNonString reports whether PyYAML's implicit resolvers would tag a
// plain scalar as something other than !!str (forcing quotes on represent_str).
func resolvesToNonString(s string) bool {
	if yamlNullRE.MatchString(s) || yamlBoolRE.MatchString(s) {
		return true
	}
	if yamlIntRE.MatchString(s) || yamlFloatRE.MatchString(s) {
		return true
	}
	if yamlTimeRE.MatchString(s) {
		return true
	}
	return s == "<<" || s == "="
}

func singleQuote(s string, contIndent int) string {
	var b strings.Builder
	b.WriteByte('\'')
	for _, ch := range s {
		switch {
		case ch == '\'':
			b.WriteString("''")
		case isBreak(ch):
			// PyYAML write_single_quoted folds a line break into an empty line
			// plus the current continuation indent.
			b.WriteByte('\n')
			if ch == '\n' {
				b.WriteByte('\n')
			}
			b.WriteString(strings.Repeat(" ", contIndent))
		default:
			b.WriteRune(ch)
		}
	}
	b.WriteByte('\'')
	return b.String()
}

func doubleQuote(s string) string {
	var b strings.Builder
	b.WriteByte('"')
	for _, ch := range s {
		switch ch {
		case 0:
			b.WriteString(`\0`)
		case 7:
			b.WriteString(`\a`)
		case 8:
			b.WriteString(`\b`)
		case 9:
			b.WriteString(`\t`)
		case 10:
			b.WriteString(`\n`)
		case 11:
			b.WriteString(`\v`)
		case 12:
			b.WriteString(`\f`)
		case 13:
			b.WriteString(`\r`)
		case 0x1b:
			b.WriteString(`\e`)
		case '"':
			b.WriteString(`\"`)
		case '\\':
			b.WriteString(`\\`)
		case 0x85:
			b.WriteString(`\N`)
		case 0xA0:
			b.WriteString(`\_`)
		case 0x2028:
			b.WriteString(`\L`)
		case 0x2029:
			b.WriteString(`\P`)
		default:
			if ch >= 0x20 && ch <= 0x7E {
				b.WriteRune(ch)
			} else if (ch >= 0xA0 && ch <= 0xD7FF) || (ch >= 0xE000 && ch <= 0xFFFD) || (ch >= 0x10000 && ch < 0x10FFFF) {
				b.WriteRune(ch)
			} else if ch <= 0xFF {
				b.WriteString(fmt.Sprintf(`\x%02X`, ch))
			} else if ch <= 0xFFFF {
				b.WriteString(fmt.Sprintf(`\u%04X`, ch))
			} else {
				b.WriteString(fmt.Sprintf(`\U%08X`, ch))
			}
		}
	}
	b.WriteByte('"')
	return b.String()
}
