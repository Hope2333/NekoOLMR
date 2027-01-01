// Package degenerate ports gateway/degenerate.py: generation degeneration
// detection and cleanup. Pure text logic, no gateway/network dependency.
//
// Three (plus extra) signals, earliest trigger wins:
//  1. line repeat: within recent window a non-empty line (len >= 20) repeats
//     >= 5 times and >= 45% of lines.
//  2. shingle repeat: 60-char sliding windows, duplicate ratio over threshold
//     (threshold = 0.90 - 0.30 * sensitivity, default 0.75 -> 0.675).
//  3. short-run high frequency: same 12-char fragment >= 12 times in last 400.
//
// Additional signals ported from the Python source: token_repeat,
// suffix_repeat, blank_run, short_repeat.
//
// cut points at the start of the repetition, keeping normal content before it.
// All string math is performed on runes (Python str indexes code points).
package degenerate

import (
	"math"
	"strings"
	"unicode"
	"unicode/utf8"
)

// Defaults mirrors DEFAULTS.
var Defaults = map[string]any{
	"enabled":     true,
	"sensitivity": 0.75,
	"max_retries": 1,
}

const defaultSensitivity = 0.75

const (
	shingle      = 60
	shingleStep  = 20
	lineMinLen   = 20
	lineMinCount = 5
	lineRatio    = 0.45
	tokenN       = 24
	runLen       = 12
	runWindow    = 400
	runMinCount  = 12
)

const (
	blankTailMin  = 24 // trailing consecutive blank lines threshold
	blankTailRato = 0.6
	shortLineMax  = 6
)

// Info mirrors analyze() return dict: {"degenerate","cut","reason","ratio"}.
type Info struct {
	Degenerate bool    `json:"degenerate"`
	Cut        int     `json:"cut"`
	Reason     *string `json:"reason"`
	Ratio      float64 `json:"ratio"`
}

// CleanInfo mirrors clean()'s info dict: analyze keys plus removed.
type CleanInfo struct {
	Info
	Removed int `json:"removed"`
}

// Analyze mirrors analyze(text, sensitivity=DEFAULTS["sensitivity"]).
// sensitivity may be omitted to use 0.75.
func Analyze(text string, sensitivity ...float64) Info {
	sens := effectiveSensitivity(sensitivity)
	tr := []rune(text)
	if len(tr) < 200 {
		return Info{Degenerate: false, Cut: len(tr), Reason: nil, Ratio: 0.0}
	}
	type check struct {
		name string
		sig  sigResult
	}
	checks := []check{
		{"line_repeat", lineSignal(tr)},
		{"shingle_repeat", shingleSignal(tr, sens)},
		{"token_repeat", tokenSignal(tr, sens)},
		{"suffix_repeat", suffixSignal(tr)},
		{"run_repeat", runSignal(tr)},
		{"blank_run", blankSignal(tr)},
		{"short_repeat", shortRepeatSignal(tr)},
	}
	var bestName string
	bestCut := 0
	bestRatio := 0.0
	found := false
	worst := 0.0
	for _, c := range checks {
		if c.sig.ratio > worst {
			worst = c.sig.ratio
		}
		if c.sig.hit {
			if !found || c.sig.cut < bestCut {
				found = true
				bestName = c.name
				bestCut = c.sig.cut
				bestRatio = c.sig.ratio
			}
		}
	}
	if !found {
		return Info{Degenerate: false, Cut: len(tr), Reason: nil, Ratio: worst}
	}
	name := bestName
	return Info{Degenerate: true, Cut: bestCut, Reason: &name, Ratio: round3(bestRatio)}
}

type sigResult struct {
	hit   bool
	cut   int
	ratio float64
}

// Clean mirrors clean(text, sensitivity=DEFAULTS["sensitivity"]). Returns the
// cleaned text and info dict (with removed + final cut).
func Clean(text string, sensitivity ...float64) (string, CleanInfo) {
	sens := effectiveSensitivity(sensitivity)
	info := Analyze(text, sens)
	if !info.Degenerate {
		return text, CleanInfo{Info: info}
	}
	tr := []rune(text)
	n := len(tr)
	cut := info.Cut
	if cut < 0 {
		cut = 0
	}
	if cut > n {
		cut = n
	}
	if cut < 24 {
		// entire text repeating: keep one period instead of truncating to empty
		period := firstPeriod(tr)
		if period != 0 {
			cut = period
		} else if n < 64 {
			cut = n
		} else {
			cut = 64
		}
	}
	cleanedRunes := trimRight(tr[:cut])
	cleaned := string(cleanedRunes)
	info.Cut = cut
	return cleaned, CleanInfo{Info: info, Removed: n - len(cleanedRunes)}
}

func effectiveSensitivity(sensitivity []float64) float64 {
	if len(sensitivity) > 0 && !math.IsNaN(sensitivity[0]) {
		return sensitivity[0]
	}
	return defaultSensitivity
}

func threshold(sensitivity float64) float64 {
	s := sensitivity
	if math.IsNaN(s) {
		s = defaultSensitivity
	}
	if s < 0 {
		s = 0
	}
	if s > 1 {
		s = 1
	}
	return 0.90 - 0.30*s
}

func lineSignal(tr []rune) sigResult {
	tail := tailRunes(tr, 6000)
	rawLines := splitLines(tail)
	lines := make([][]rune, 0, len(rawLines))
	keys := make([]string, 0, len(rawLines))
	for _, ln := range rawLines {
		s := trimRunes(ln)
		if len(s) >= lineMinLen {
			lines = append(lines, s)
			keys = append(keys, string(s))
		}
	}
	if len(lines) < lineMinCount {
		return sigResult{}
	}
	key, count := mostCommon(keys)
	ratio := float64(count) / float64(len(lines))
	if count >= lineMinCount && ratio >= lineRatio {
		lineRunes := []rune(key)
		first := findRunes(tr, lineRunes, 0)
		second := -1
		if first >= 0 {
			second = findRunes(tr, lineRunes, first+len(lineRunes))
		}
		cut := len(tr) - 6000
		if second >= 0 {
			cut = second
		}
		if cut < 0 {
			cut = 0
		}
		return sigResult{true, cut, ratio}
	}
	return sigResult{}
}

func shingleSignal(tr []rune, sensitivity float64) sigResult {
	tail := tailRunes(tr, 12000)
	if len(tail) < shingle*6 {
		return sigResult{}
	}
	var starts []int
	var shingles []string
	for i := 0; i+shingle <= len(tail); i += shingleStep {
		starts = append(starts, i)
		shingles = append(shingles, string(tail[i:i+shingle]))
	}
	counts := map[string]int{}
	dup := 0
	for _, sh := range shingles {
		counts[sh]++
	}
	for _, v := range counts {
		if v > 1 {
			dup += v - 1
		}
	}
	ratio := float64(dup) / float64(maxInt(1, len(shingles)))
	if ratio >= threshold(sensitivity) {
		seen := map[string]int{}
		cutLocal := len(tail)
		for idx, st := range starts {
			sh := shingles[idx]
			if first, ok := seen[sh]; ok {
				if first < cutLocal {
					cutLocal = first
				}
			} else {
				seen[sh] = st
			}
		}
		base := len(tr) - len(tail)
		cut := base + cutLocal
		if cut < 0 {
			cut = 0
		}
		return sigResult{true, cut, ratio}
	}
	return sigResult{false, 0, ratio}
}

func runSignal(tr []rune) sigResult {
	tail := tailRunes(tr, runWindow)
	if len(tail) < runLen*runMinCount {
		return sigResult{}
	}
	var keys []string
	for i := 0; i+runLen <= len(tail); i += 4 {
		keys = append(keys, string(tail[i:i+runLen]))
	}
	frag, count := mostCommon(keys)
	if count >= runMinCount {
		base := len(tr) - len(tail)
		fragR := []rune(frag)
		first := findRunes(tail, fragR, 0)
		second := -1
		if first >= 0 {
			second = findRunes(tail, fragR, first+runLen)
		}
		cut := base
		if second >= 0 {
			cut = base + second
		}
		if cut < 0 {
			cut = 0
		}
		return sigResult{true, cut, float64(count) / float64(maxInt(1, len(tail)))}
	}
	return sigResult{}
}

func tokenSignal(tr []rune, sensitivity float64) sigResult {
	tail := tailRunes(tr, 12000)
	lowered := []rune(strings.ToLower(string(tail)))
	var toks []string
	var pos []int
	for i := 0; i < len(lowered); {
		r := lowered[i]
		if isAsciiWord(r) {
			start := i
			for i < len(lowered) && isAsciiWord(lowered[i]) {
				i++
			}
			toks = append(toks, string(lowered[start:i]))
			pos = append(pos, start)
		} else if r >= 0x4e00 && r <= 0x9fff {
			toks = append(toks, string(r))
			pos = append(pos, i)
			i++
		} else {
			i++
		}
	}
	if len(toks) < tokenN*6 {
		return sigResult{}
	}
	step := maxInt(1, tokenN/3)
	var starts []int
	var grams []string
	for i := 0; i+tokenN <= len(toks); i += step {
		starts = append(starts, i)
		grams = append(grams, strings.Join(toks[i:i+tokenN], "\x01"))
	}
	counts := map[string]int{}
	dup := 0
	for _, g := range grams {
		counts[g]++
	}
	for _, v := range counts {
		if v > 1 {
			dup += v - 1
		}
	}
	ratio := float64(dup) / float64(maxInt(1, len(grams)))
	if ratio >= threshold(sensitivity) {
		seen := map[string]int{}
		cutTok := len(toks)
		for idx, st := range starts {
			g := grams[idx]
			if first, ok := seen[g]; ok {
				if first < cutTok {
					cutTok = first
				}
			} else {
				seen[g] = st
			}
		}
		base := len(tr) - len(tail)
		add := 0
		if cutTok >= 0 && cutTok < len(pos) {
			add = pos[cutTok]
		}
		cut := base + add
		if cut < 0 {
			cut = 0
		}
		return sigResult{true, cut, ratio}
	}
	return sigResult{false, 0, ratio}
}

func suffixSignal(tr []rune) sigResult {
	// re.sub(r"\d+", "#", text) then re.sub(r"\s+", " ", ...)
	step1 := make([]rune, 0, len(tr))
	inDigit := false
	for _, r := range tr {
		if unicode.IsDigit(r) {
			if !inDigit {
				step1 = append(step1, '#')
				inDigit = true
			}
			continue
		}
		inDigit = false
		step1 = append(step1, r)
	}
	norm := make([]rune, 0, len(step1))
	inSpace := false
	for _, r := range step1 {
		if isPySpace(r) {
			if !inSpace {
				norm = append(norm, ' ')
				inSpace = true
			}
			continue
		}
		inSpace = false
		norm = append(norm, r)
	}
	n := len(norm)
	for _, L := range []int{1600, 1200, 900, 600, 400} {
		if n < L*2 {
			continue
		}
		pattern := norm[n-L:]
		pos := findRunes(norm[:n-L], pattern, 0)
		if pos >= 0 {
			cut := int(float64(pos+L) * float64(len(tr)) / float64(n))
			if cut < 0 {
				cut = 0
			}
			if cut > len(tr) {
				cut = len(tr)
			}
			return sigResult{true, cut, 1.0}
		}
	}
	return sigResult{}
}

func blankSignal(tr []rune) sigResult {
	lines := splitLines(tr)
	if len(lines) < 30 {
		return sigResult{}
	}
	run := 0
	for i := len(lines) - 1; i >= 0; i-- {
		if len(trimRunes(lines[i])) == 0 {
			run++
		} else {
			break
		}
	}
	tailStart := 0
	if len(lines) > 60 {
		tailStart = len(lines) - 60
	}
	tailLines := lines[tailStart:]
	blanks := 0
	for _, ln := range tailLines {
		if len(trimRunes(ln)) == 0 {
			blanks++
		}
	}
	tailN := float64(len(tailLines))
	ratio := math.Max(float64(run)/tailN, float64(blanks)/tailN)
	if run >= blankTailMin || float64(blanks)/tailN >= blankTailRato {
		var cut int
		if run > 0 {
			sum := 0
			for i := len(lines) - run; i < len(lines); i++ {
				sum += len(lines[i]) + 1
			}
			cut = len(tr) - sum
		} else {
			first := 0
			for i, ln := range tailLines {
				if len(trimRunes(ln)) == 0 {
					first = i
					break
				}
			}
			idx := len(lines) - len(tailLines) + first
			sum := 0
			for i := 0; i < idx; i++ {
				sum += len(lines[i]) + 1
			}
			cut = sum
		}
		if cut < 0 {
			cut = 0
		}
		if ratio > 1 {
			ratio = 1
		}
		return sigResult{true, cut, round3(ratio)}
	}
	return sigResult{}
}

func shortRepeatSignal(tr []rune) sigResult {
	tail := tailRunes(tr, 6000)
	rawLines := splitLines(tail)
	var short []string
	for _, ln := range rawLines {
		s := trimRunes(ln)
		if len(s) >= 1 && len(s) <= shortLineMax {
			short = append(short, string(s))
		}
	}
	if len(short) < 16 {
		return sigResult{}
	}
	key, count := mostCommon(short)
	if count >= 12 && float64(count)/float64(len(short)) >= 0.8 {
		lineR := []rune(key)
		first := findRunes(tr, lineR, 0)
		second := -1
		if first >= 0 {
			second = findRunes(tr, lineR, first+len(lineR))
		}
		cut := len(tr)
		if second >= 0 {
			cut = second
		}
		if cut < 0 {
			cut = 0
		}
		return sigResult{true, cut, round3(float64(count) / float64(len(short)))}
	}
	return sigResult{}
}

func firstPeriod(tr []rune) int {
	limit := len(tr) / 2
	if limit > 2000 {
		limit = 2000
	}
	for period := 8; period <= limit; period++ {
		if runesEqual(tr[:period], tr[period:2*period]) {
			return period
		}
	}
	return 0
}

// ---- rune helpers ---------------------------------------------------------

func tailRunes(r []rune, n int) []rune {
	if len(r) > n {
		return r[len(r)-n:]
	}
	return r
}

func isPySpace(r rune) bool {
	return unicode.IsSpace(r) || (r >= 0x1c && r <= 0x1f)
}

func trimRunes(r []rune) []rune {
	start := 0
	for start < len(r) && isPySpace(r[start]) {
		start++
	}
	end := len(r)
	for end > start && isPySpace(r[end-1]) {
		end--
	}
	return r[start:end]
}

func trimRight(r []rune) []rune {
	end := len(r)
	for end > 0 && isPySpace(r[end-1]) {
		end--
	}
	return r[:end]
}

func isLineBreak(r rune) bool {
	switch r {
	case '\n', '\r', 0x0b, 0x0c, 0x1c, 0x1d, 0x1e, 0x85, 0x2028, 0x2029:
		return true
	}
	return false
}

// splitLines mirrors Python str.splitlines (trailing break yields no extra
// empty line; \r\n is one break).
func splitLines(r []rune) [][]rune {
	var out [][]rune
	start := 0
	for i := 0; i < len(r); {
		ch := r[i]
		if isLineBreak(ch) {
			out = append(out, r[start:i])
			if ch == '\r' && i+1 < len(r) && r[i+1] == '\n' {
				i++
			}
			i++
			start = i
			continue
		}
		i++
	}
	if start < len(r) {
		out = append(out, r[start:])
	}
	return out
}

// findRunes mirrors str.find(sub, start): returns rune index or -1. Caller
// passes start >= 0; out-of-range start returns -1 unless needle empty.
func findRunes(hay []rune, needle []rune, start int) int {
	if start < 0 {
		start = 0
	}
	if len(needle) == 0 {
		if start > len(hay) {
			return len(hay)
		}
		return start
	}
	if start > len(hay)-len(needle) {
		return -1
	}
	for i := start; i+len(needle) <= len(hay); i++ {
		match := true
		for j := range needle {
			if hay[i+j] != needle[j] {
				match = false
				break
			}
		}
		if match {
			return i
		}
	}
	return -1
}

func runesEqual(a, b []rune) bool {
	if len(a) != len(b) {
		return false
	}
	for i := range a {
		if a[i] != b[i] {
			return false
		}
	}
	return true
}

func mostCommon(keys []string) (string, int) {
	counts := make(map[string]int, len(keys))
	order := make([]string, 0, len(keys))
	for _, k := range keys {
		if _, ok := counts[k]; !ok {
			order = append(order, k)
		}
		counts[k]++
	}
	if len(order) == 0 {
		return "", 0
	}
	bestKey := order[0]
	bestCount := counts[bestKey]
	for _, k := range order[1:] {
		if counts[k] > bestCount {
			bestKey = k
			bestCount = counts[k]
		}
	}
	return bestKey, bestCount
}

func isAsciiWord(r rune) bool {
	return (r >= '0' && r <= '9') || (r >= 'a' && r <= 'z') || (r >= 'A' && r <= 'Z') || r == '_'
}

func maxInt(a, b int) int {
	if a > b {
		return a
	}
	return b
}

// round3 mirrors Python round(x, 3) (round half to even).
func round3(x float64) float64 {
	return math.RoundToEven(x*1000) / 1000
}

// RuneLen exposes Python-equivalent len(str) for tests/callers.
func RuneLen(s string) int { return utf8.RuneCountInString(s) }
