// Package log is the Go port of net/log.py: a stdlib-only logging subsystem
// with component whitelisting, redaction filters and a rotating file sink.
//
// The Python module exposes six component loggers (netd/gateway/forward/
// health/tui/store), a conservative redaction rule set shared by
// sanitize_line and RedactionFilter, and one assembly entry point
// (init_logging) that re-attaches the console and file sinks on every call.
// This package mirrors those contracts with log/slog.
package log

import (
	"context"
	"fmt"
	"io"
	"log/slog"
	"os"
	"path/filepath"
	"regexp"
	"strings"
	"sync"
	"time"

	"neko-olmr/go/internal/constants"
)

const (
	// LogFilename is the file sink name under constants.StateDir()/logs.
	LogFilename = "nekorouter.log"
	// LogFormat mirrors net/log.py LOG_FORMAT.
	LogFormat = "%(asctime)s %(levelname)s [%(name)s] %(message)s"
	// Redacted replaces any sensitive value.
	Redacted = "[REDACTED]"

	levelCritical slog.Level = slog.LevelError + 4
)

// ComponentNames is the closed set of component logger names.
var ComponentNames = []string{"netd", "gateway", "forward", "health", "tui", "store"}

// ExtraWhitelist lists the only extra attributes rendered at line end.
var ExtraWhitelist = []string{
	"msg_id",
	"model",
	"binding",
	"status",
	"latency",
	"attempt",
	"node",
	"event",
	"reason",
	"session",
}

// ForbiddenKeys lists message-body forms and credential keys that must never
// reach a sink in plaintext.
var ForbiddenKeys = []string{
	"messages",
	"input",
	"output",
	"content",
	"body",
	"prompt",
	"password",
	"secret",
	"token",
	"uuid",
	"authorization",
}

// --- Conservative redaction rule set (net/log.py:129-151) --------------------

var (
	jsonSecretRe = regexp.MustCompile(
		`(?i)"(messages|input|output|content|body|prompt|password|secret|token|uuid|authorization)"` +
			`\s*:\s*("[^"]*"|\[[^\]]*\]|\{[^{}]*\}|[^,}\s]+)`,
	)
	bearerRe      = regexp.MustCompile(`(?i)(Bearer\s+)\S+`)
	urlRe         = regexp.MustCompile(`(?i)https?://[^\s"'<>\\]+`)
	querySecretRe = regexp.MustCompile(
		`(?i)([?&](?:token|access_token|password|secret|uuid|key)=)([^\s&"']+)`,
	)
	kvSecretRe = regexp.MustCompile(
		`(?i)\b(password|secret|token|uuid|authorization)\s*[:=]\s*"?([^\s"',}]+)"?`,
	)
	base64Re = regexp.MustCompile(`[A-Za-z0-9+/]{40,}={0,2}`)
	// Go's regexp (RE2) has no lookbehind, so the word boundary
	// (?<![A-Za-z0-9_-]) is emulated by consuming one preceding non-word
	// character (or start of string) and re-emitting it in the replacer.
	nodeLinkRe = regexp.MustCompile(
		`(?:^|[^A-Za-z0-9_-])(?:vmess|vless|ss|ssr|trojan|hysteria2|tuic)://[^\s]+`,
	)
	nodeSchemes = []string{"vmess", "vless", "ss", "ssr", "trojan", "hysteria2", "tuic"}
)

// SanitizeLine redacts a single line with the same rules and order as
// net/log.py:163 sanitize_line. The transformation is idempotent.
func SanitizeLine(line string) string {
	text := line
	text = jsonSecretRe.ReplaceAllStringFunc(text, func(m string) string {
		sub := jsonSecretRe.FindStringSubmatch(m)
		return `"` + sub[1] + `":` + Redacted
	})
	text = bearerRe.ReplaceAllStringFunc(text, func(m string) string {
		sub := bearerRe.FindStringSubmatch(m)
		return sub[1] + Redacted
	})
	text = urlRe.ReplaceAllString(text, Redacted)
	text = querySecretRe.ReplaceAllStringFunc(text, func(m string) string {
		sub := querySecretRe.FindStringSubmatch(m)
		return sub[1] + Redacted
	})
	text = kvSecretRe.ReplaceAllStringFunc(text, func(m string) string {
		sub := kvSecretRe.FindStringSubmatch(m)
		return sub[1] + "=" + Redacted
	})
	text = base64Re.ReplaceAllString(text, Redacted)
	text = nodeLinkRe.ReplaceAllStringFunc(text, func(m string) string {
		for _, scheme := range nodeSchemes {
			if strings.HasPrefix(strings.ToLower(m), scheme+"://") {
				return Redacted
			}
		}
		// Keep the leading boundary character and redact the link itself.
		return m[:1] + Redacted
	})
	return text
}

// Record is a formatted log record used by the filter and formatter.
type Record struct {
	Time    time.Time
	Level   string
	Name    string
	Message string
	Extras  map[string]any
}

// RedactionFilter mirrors net/log.py RedactionFilter: it sanitizes the message
// and forces forbidden extra keys to Redacted. It never drops a record.
type RedactionFilter struct{}

// FilterRecord sanitizes rec in place and always returns true.
func (RedactionFilter) FilterRecord(rec *Record) bool {
	if rec == nil {
		return true
	}
	rec.Message = SanitizeLine(rec.Message)
	if rec.Extras != nil {
		for _, key := range ForbiddenKeys {
			if _, ok := rec.Extras[key]; ok {
				rec.Extras[key] = Redacted
			}
		}
	}
	return true
}

// FilterMessage is a convenience wrapper around SanitizeLine.
func (RedactionFilter) FilterMessage(message string) string { return SanitizeLine(message) }

// FilterExtras returns a copy of extras with forbidden keys replaced by Redacted.
func (RedactionFilter) FilterExtras(extras map[string]any) map[string]any {
	out := make(map[string]any, len(extras))
	for key, value := range extras {
		out[key] = value
	}
	for _, key := range ForbiddenKeys {
		if _, ok := out[key]; ok {
			out[key] = Redacted
		}
	}
	return out
}

// RedactingFormatter renders a Record as one log line: timestamp, level,
// [component], sanitized message and whitelisted extras in fixed order.
type RedactingFormatter struct{}

// Format renders rec. It applies RedactionFilter first, then appends
// whitelisted extras as key=value pairs.
func (RedactingFormatter) Format(rec *Record) string {
	if rec == nil {
		return ""
	}
	RedactionFilter{}.FilterRecord(rec)
	timestamp := rec.Time
	if timestamp.IsZero() {
		timestamp = time.Now()
	}
	line := fmt.Sprintf("%s %s [%s] %s",
		timestamp.Format("2006-01-02 15:04:05.000"), rec.Level, rec.Name, rec.Message)
	for _, key := range ExtraWhitelist {
		if value, ok := rec.Extras[key]; ok {
			line += fmt.Sprintf(" %s=%v", key, value)
		}
	}
	return line
}

// --- Level helpers ----------------------------------------------------------

func parseLevel(name string) slog.Level {
	switch strings.ToUpper(strings.TrimSpace(name)) {
	case "DEBUG":
		return slog.LevelDebug
	case "WARNING", "WARN":
		return slog.LevelWarn
	case "ERROR":
		return slog.LevelError
	case "CRITICAL":
		return levelCritical
	default:
		return slog.LevelInfo
	}
}

func levelName(level slog.Level) string {
	switch {
	case level >= levelCritical:
		return "CRITICAL"
	case level >= slog.LevelError:
		return "ERROR"
	case level >= slog.LevelWarn:
		return "WARNING"
	case level >= slog.LevelInfo:
		return "INFO"
	default:
		return "DEBUG"
	}
}

// --- Sinks ------------------------------------------------------------------

type sink struct {
	mu     sync.Mutex
	writer io.Writer
	closer io.Closer
}

func (s *sink) write(line string) {
	s.mu.Lock()
	defer s.mu.Unlock()
	if s.writer == nil {
		return
	}
	_, _ = io.WriteString(s.writer, line+"\n")
}

func (s *sink) close() {
	s.mu.Lock()
	defer s.mu.Unlock()
	if s.closer != nil {
		_ = s.closer.Close()
		s.closer = nil
	}
	s.writer = nil
}

// rotatingWriter implements the RotatingFileHandler semantics: when a write
// would exceed maxBytes, the current file is rotated to .1 and backups are
// shifted up to backupCount.
type rotatingWriter struct {
	mu          sync.Mutex
	path        string
	maxBytes    int64
	backupCount int
	file        *os.File
	size        int64
}

func newRotatingWriter(path string, maxBytes int64, backupCount int) (*rotatingWriter, error) {
	if err := os.MkdirAll(filepath.Dir(path), 0o700); err != nil {
		return nil, err
	}
	file, err := os.OpenFile(path, os.O_CREATE|os.O_WRONLY|os.O_APPEND, 0o600)
	if err != nil {
		return nil, err
	}
	info, err := file.Stat()
	if err != nil {
		_ = file.Close()
		return nil, err
	}
	return &rotatingWriter{
		path:        path,
		maxBytes:    maxBytes,
		backupCount: backupCount,
		file:        file,
		size:        info.Size(),
	}, nil
}

func (w *rotatingWriter) Write(p []byte) (int, error) {
	w.mu.Lock()
	defer w.mu.Unlock()
	if w.file == nil {
		return 0, os.ErrClosed
	}
	if w.maxBytes > 0 && w.size > 0 && w.size+int64(len(p)) > w.maxBytes {
		if err := w.rotateLocked(); err != nil {
			return 0, err
		}
	}
	n, err := w.file.Write(p)
	w.size += int64(n)
	return n, err
}

func (w *rotatingWriter) rotateLocked() error {
	if err := w.file.Close(); err != nil {
		return err
	}
	w.file = nil
	if w.backupCount > 0 {
		for i := w.backupCount - 1; i >= 1; i-- {
			oldPath := fmt.Sprintf("%s.%d", w.path, i)
			newPath := fmt.Sprintf("%s.%d", w.path, i+1)
			if _, err := os.Stat(oldPath); err == nil {
				_ = os.Rename(oldPath, newPath)
			}
		}
		_ = os.Rename(w.path, fmt.Sprintf("%s.1", w.path))
	} else {
		_ = os.Remove(w.path)
	}
	file, err := os.OpenFile(w.path, os.O_CREATE|os.O_WRONLY|os.O_TRUNC, 0o600)
	if err != nil {
		return err
	}
	w.file = file
	w.size = 0
	return nil
}

func (w *rotatingWriter) Close() error {
	w.mu.Lock()
	defer w.mu.Unlock()
	if w.file == nil {
		return nil
	}
	err := w.file.Close()
	w.file = nil
	return err
}

// --- Global assembly --------------------------------------------------------

type logCore struct {
	mu     sync.Mutex
	level  slog.Level
	sinks  []*sink
	closed bool
}

var (
	coreMu  sync.Mutex
	core    = &logCore{level: slog.LevelInfo, sinks: []*sink{{writer: os.Stderr}}}
	loggers = map[string]*slog.Logger{}
)

func (c *logCore) emit(component string, record slog.Record) {
	if record.Level < c.level {
		return
	}
	rec := &Record{
		Time:    record.Time,
		Level:   levelName(record.Level),
		Name:    component,
		Message: record.Message,
		Extras:  map[string]any{},
	}
	record.Attrs(func(attr slog.Attr) bool {
		if attr.Value.Kind() == slog.KindGroup {
			for _, sub := range attr.Value.Group() {
				rec.Extras[sub.Key] = sub.Value.Any()
			}
			return true
		}
		rec.Extras[attr.Key] = attr.Value.Any()
		return true
	})
	line := RedactingFormatter{}.Format(rec)
	c.mu.Lock()
	sinks := append([]*sink(nil), c.sinks...)
	c.mu.Unlock()
	for _, s := range sinks {
		s.write(line)
	}
}

type componentHandler struct {
	component string
	core      *logCore
}

func (h *componentHandler) Enabled(_ context.Context, level slog.Level) bool {
	h.core.mu.Lock()
	defer h.core.mu.Unlock()
	return level >= h.core.level
}

func (h *componentHandler) Handle(_ context.Context, record slog.Record) error {
	h.core.emit(h.component, record)
	return nil
}

func (h *componentHandler) WithAttrs(_ []slog.Attr) slog.Handler { return h }
func (h *componentHandler) WithGroup(_ string) slog.Handler      { return h }

// GetLogger returns the component logger. Unknown component names return an
// error containing the bad name and the allowed list.
func GetLogger(name string) (*slog.Logger, error) {
	for _, allowed := range ComponentNames {
		if name == allowed {
			coreMu.Lock()
			defer coreMu.Unlock()
			if logger, ok := loggers[name]; ok {
				return logger, nil
			}
			logger := slog.New(&componentHandler{component: name, core: core})
			loggers[name] = logger
			return logger, nil
		}
	}
	return nil, fmt.Errorf("未知日志组件名 %q；允许：%s", name, strings.Join(ComponentNames, "/"))
}

// MustGetLogger is GetLogger for internal callers that only use valid names.
func MustGetLogger(name string) *slog.Logger {
	logger, err := GetLogger(name)
	if err != nil {
		return slog.New(&componentHandler{component: "netd", core: core})
	}
	return logger
}

// InitLogging is the single assembly entry point (net/log.py:234). Every call
// rebuilds the sinks: old handlers are closed and replaced, so repeated calls
// neither grow handler lists nor duplicate lines.
func InitLogging(config any, verbose bool) error {
	section := defaultLoggingSection()
	if cfg, ok := config.(map[string]any); ok {
		if given, ok := cfg["logging"].(map[string]any); ok {
			for key, value := range given {
				section[key] = value
			}
		}
	}

	level := parseLevel(stringValue(section["level"], "INFO"))
	if verbose {
		level = slog.LevelDebug
	}

	var sinks []*sink
	if boolValue(section["console"], true) {
		sinks = append(sinks, &sink{writer: os.Stderr})
	}
	if boolValue(section["file"], true) {
		path := filepath.Join(constants.StateDir(), "logs", LogFilename)
		writer, err := newRotatingWriter(path,
			int64Value(section["max_bytes"], 5242880),
			intValue(section["backups"], 3))
		if err != nil {
			return err
		}
		sinks = append(sinks, &sink{writer: writer, closer: writer})
	}

	core.mu.Lock()
	old := core.sinks
	core.sinks = sinks
	core.level = level
	core.mu.Unlock()
	for _, s := range old {
		s.close()
	}
	return nil
}

func defaultLoggingSection() map[string]any {
	return map[string]any{
		"level":     "INFO",
		"file":      true,
		"console":   true,
		"max_bytes": 5242880,
		"backups":   3,
	}
}

func stringValue(value any, fallback string) string {
	if s, ok := value.(string); ok {
		return s
	}
	return fallback
}

func boolValue(value any, fallback bool) bool {
	if b, ok := value.(bool); ok {
		return b
	}
	return fallback
}

func int64Value(value any, fallback int64) int64 {
	switch v := value.(type) {
	case int:
		return int64(v)
	case int64:
		return v
	case float64:
		return int64(v)
	case uint64:
		return int64(v)
	}
	return fallback
}

func intValue(value any, fallback int) int {
	return int(int64Value(value, int64(fallback)))
}

// ResetForTest restores the package to the pre-init state (stderr sink).
// It is exported for tests in this package and downstream test helpers.
func ResetForTest() {
	core.mu.Lock()
	old := core.sinks
	core.sinks = []*sink{{writer: os.Stderr}}
	core.level = slog.LevelInfo
	core.mu.Unlock()
	for _, s := range old {
		s.close()
	}
}
