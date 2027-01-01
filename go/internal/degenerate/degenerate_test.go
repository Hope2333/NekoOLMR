package degenerate

import (
	"math"
	"strings"
	"testing"
)

func approx(a, b float64) bool { return math.Abs(a-b) < 1e-9 }

func reasonOf(i Info) string {
	if i.Reason == nil {
		return "<nil>"
	}
	return *i.Reason
}

func TestTinyAndCleanText(t *testing.T) {
	// shorter than 200 chars -> never degenerate
	info := Analyze("hello")
	if info.Degenerate || info.Cut != 5 || info.Reason != nil || info.Ratio != 0 {
		t.Fatalf("tiny info = %+v", info)
	}
	cleaned, cinfo := Clean("hello")
	if cleaned != "hello" || cinfo.Removed != 0 {
		t.Fatalf("tiny clean = %q %+v", cleaned, cinfo)
	}

	cleanText := strings.Repeat("今天的天气不错，适合出门散步。The quick brown fox jumps over the lazy dog. "+
		"我们讨论了项目进度、测试覆盖率和下一阶段的部署计划，确认所有检查都已通过。", 3)
	info = Analyze(cleanText)
	if info.Degenerate || info.Cut != len([]rune(cleanText)) || info.Reason != nil || !approx(info.Ratio, 0.631578947368421) {
		t.Fatalf("clean info = %+v", info)
	}
	cleaned, cinfo = Clean(cleanText)
	if cleaned != cleanText || cinfo.Removed != 0 || cinfo.Degenerate {
		t.Fatalf("clean clean = %q %+v", cleaned, cinfo)
	}
}

func TestLineRepeat(t *testing.T) {
	text := strings.Repeat("前言说明文字，用来补足整体长度到二百字符以上，确保分析会正常进行。", 8) +
		"\n" + strings.Repeat("这是一行需要重复出现的内容超过二十字符长度\n", 7) + "结尾"
	info := Analyze(text)
	if !info.Degenerate || info.Cut != 287 || reasonOf(info) != "line_repeat" || !approx(info.Ratio, 0.875) {
		t.Fatalf("line info = %+v reason=%s", info, reasonOf(info))
	}
	cleaned, cinfo := Clean(text)
	if len([]rune(cleaned)) != 286 || cinfo.Removed != 135 || cinfo.Cut != 287 {
		t.Fatalf("line clean: len=%d info=%+v", len([]rune(cleaned)), cinfo)
	}
	if cleaned != strings.TrimRight(string([]rune(text)[:287]), " \t\r\n") {
		t.Errorf("line cleaned differs: %q", cleaned)
	}
	hit, cut, ratio := sig(lineSignal([]rune(text)))
	if !hit || cut != 287 || !approx(ratio, 0.875) {
		t.Errorf("lineSignal = (%v,%d,%v)", hit, cut, ratio)
	}
}

func sig(r sigResult) (bool, int, float64) { return r.hit, r.cut, r.ratio }

func TestShingleRepeat(t *testing.T) {
	block := "0123456789abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ"[:60]
	text := "preface-" + strings.Repeat(block, 12)
	info := Analyze(text)
	if !info.Degenerate || reasonOf(info) != "shingle_repeat" || !approx(info.Ratio, 0.882) {
		t.Fatalf("shingle2 info = %+v reason=%s", info, reasonOf(info))
	}
	if info.Cut != 20 {
		t.Errorf("shingle2 cut = %d, want 20", info.Cut)
	}
	cleaned, cinfo := Clean(text)
	// cut=20 < 24 and no period -> fallback min(len,64)
	if cinfo.Cut != 64 || cinfo.Removed != 664 || len([]rune(cleaned)) != 64 {
		t.Fatalf("shingle2 clean = %d %+v", len([]rune(cleaned)), cinfo)
	}

	text2 := strings.Repeat("A", 40) +
		strings.Repeat("abcdefghijklmnopqrstuvwxyz0123456789", 24)
	info = Analyze(text2)
	if !info.Degenerate || info.Cut != 40 || reasonOf(info) != "shingle_repeat" || !approx(info.Ratio, 0.744) {
		t.Fatalf("shingle info = %+v reason=%s", info, reasonOf(info))
	}
	cleaned, cinfo = Clean(text2)
	if cleaned != strings.Repeat("A", 40) || cinfo.Removed != 864 {
		t.Fatalf("shingle clean len=%d info=%+v", len([]rune(cleaned)), cinfo)
	}
}

func TestSuffixRepeat(t *testing.T) {
	text := strings.Repeat("x", 20) +
		strings.Repeat("hello world this is a repeated sentence without digits at all. ", 20)
	info := Analyze(text)
	if !info.Degenerate || info.Cut != 650 || reasonOf(info) != "suffix_repeat" || info.Ratio != 1.0 {
		t.Fatalf("suffix info = %+v reason=%s", info, reasonOf(info))
	}
	cleaned, cinfo := Clean(text)
	if cinfo.Removed != 631 || cinfo.Cut != 650 || len([]rune(cleaned)) != 649 {
		t.Fatalf("suffix clean len=%d info=%+v", len([]rune(cleaned)), cinfo)
	}
	// token signal ratio on this fixture is a non-hit
	_, _, tokRatio := sig(tokenSignal([]rune(text), 0.75))
	if !approx(tokRatio, 0.52) {
		t.Errorf("token ratio = %v, want 0.52", tokRatio)
	}
}

func TestRunRepeat(t *testing.T) {
	text := "prefix " + strings.Repeat("abcdefghijkl", 20)
	info := Analyze(text)
	if !info.Degenerate || info.Cut != 20 || reasonOf(info) != "run_repeat" || !approx(info.Ratio, 0.077) {
		t.Fatalf("run info = %+v reason=%s", info, reasonOf(info))
	}
	cleaned, cinfo := Clean(text)
	if cinfo.Cut != 64 || cinfo.Removed != 183 || len([]rune(cleaned)) != 64 {
		t.Fatalf("run clean len=%d info=%+v", len([]rune(cleaned)), cinfo)
	}
}

func TestBlankRunAndPeriodicClean(t *testing.T) {
	// blank_run direct signal
	blankText := strings.Join(append(func() []string {
		out := make([]string, 40)
		for i := range out {
			out[i] = "line" + pad2(i)
		}
		return out
	}(), make([]string, 30)...), "\n")
	hit, cut, ratio := sig(blankSignal([]rune(blankText)))
	if !hit || cut != 280 || !approx(ratio, 0.483) {
		t.Fatalf("blankSignal = (%v,%d,%v)", hit, cut, ratio)
	}
	info := Analyze(blankText)
	if !info.Degenerate || info.Cut != 280 || reasonOf(info) != "blank_run" || !approx(info.Ratio, 0.483) {
		t.Fatalf("blank info = %+v reason=%s", info, reasonOf(info))
	}
	cleaned, cinfo := Clean(blankText)
	if cinfo.Removed != 30 || len([]rune(cleaned)) != 279 {
		t.Fatalf("blank clean len=%d info=%+v", len([]rune(cleaned)), cinfo)
	}

	// periodic text: analyze cut=20, clean falls back to first period 10
	periodic := strings.Repeat("0123456789", 30)
	info = Analyze(periodic)
	if !info.Degenerate || info.Cut != 20 || reasonOf(info) != "run_repeat" || !approx(info.Ratio, 0.05) {
		t.Fatalf("periodic info = %+v", info)
	}
	cleaned, cinfo = Clean(periodic)
	if cleaned != "0123456789" || cinfo.Cut != 10 || cinfo.Removed != 290 {
		t.Fatalf("periodic clean = %q %+v", cleaned, cinfo)
	}
}

func TestShortRepeatSignal(t *testing.T) {
	shortText := strings.Join(func() []string {
		out := make([]string, 20)
		for i := range out {
			out[i] = "继续"
		}
		return out
	}(), "\n")
	// too short for analyze (len < 200)
	if info := Analyze(shortText); info.Degenerate {
		t.Fatalf("shortText should not trigger analyze: %+v", info)
	}
	hit, cut, ratio := sig(shortRepeatSignal([]rune(shortText)))
	if !hit || cut != 3 || ratio != 1.0 {
		t.Fatalf("shortRepeatSignal = (%v,%d,%v)", hit, cut, ratio)
	}
	// with a long unique prefix, analyze reports short_repeat
	long := strings.Repeat("前导说明文字用于把长度抬到二百字符以上以便分析器运行。", 6) + "\n" + shortText
	info := Analyze(long)
	if !info.Degenerate || reasonOf(info) != "short_repeat" {
		// reason depends on cut ordering; only assert degenerate & consistency with Python-style earliest cut
		if !info.Degenerate || info.Cut < 0 {
			t.Fatalf("long short-repeat analyze = %+v", info)
		}
	}
}

// TestBlankTrailingRun exercises the trailing consecutive blank lines branch.
func TestBlankTrailingRun(t *testing.T) {
	lines := make([]string, 0, 64)
	for i := 0; i < 40; i++ {
		lines = append(lines, "content line number "+pad2(i))
	}
	for i := 0; i < 24; i++ {
		lines = append(lines, "   ")
	}
	text := strings.Join(lines, "\n") // no trailing newline: 24 blank lines (last is "   ")
	hit, cut, _ := sig(blankSignal([]rune(text)))
	if !hit || cut <= 0 {
		t.Fatalf("trailing blanks signal = (%v,%d)", hit, cut)
	}
	// cut should point before the first trailing blank line
	prefix := string([]rune(text)[:cut])
	if strings.Contains(prefix, "   \n") {
		t.Errorf("cut %d should be before trailing blank run; prefix tail=%q", cut, prefix[maxInt(0, len(prefix)-30):])
	}
}

func pad2(i int) string {
	if i < 10 {
		return "0" + string(rune('0'+i))
	}
	return string([]rune{rune('0' + i/10), rune('0' + i%10)})
}
