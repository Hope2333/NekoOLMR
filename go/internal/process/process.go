// Package process is the Go port of net/process.py: mihomo subprocess
// lifecycle (start/stop/restart), process-group signalling, sanitized
// rotating log pipe, and external-controller readiness polling.
package process

import (
	"bufio"
	"fmt"
	"io"
	"os"
	"os/exec"
	"path/filepath"
	"strings"
	"sync"
	"time"

	"neko-olmr/go/internal/constants"
	"neko-olmr/go/internal/ctlclient"
	"neko-olmr/go/internal/genconfig"
	omllog "neko-olmr/go/internal/log"
	"neko-olmr/go/internal/preflight"
	"neko-olmr/go/internal/store"
)

const (
	// MihomoLogFilename is the rotated log file name under logs/.
	MihomoLogFilename = "mihomo.log"
	// StartTimeout is the default seconds to poll GET /version.
	StartTimeout = 15.0
	// StopGrace is the seconds between SIGTERM and SIGKILL.
	StopGrace = 5.0
	// LogMaxBytes is the rotation threshold for mihomo.log.
	LogMaxBytes = 5242880
	// LogBackups is the number of rotated backups kept.
	LogBackups = 3
)

// ErrProcess is a mihomo lifecycle error (missing binary / start failure / timeout).
type ErrProcess struct {
	Message string
	Err     error
}

func (e *ErrProcess) Error() string { return e.Message }
func (e *ErrProcess) Unwrap() error { return e.Err }

var (
	// MihomoRestartLock serializes stop/start pairs across subscription refresh
	// fallback and gateway startup, preventing orphan mihomo processes.
	MihomoRestartLock sync.Mutex

	netdLog = omllog.MustGetLogger("netd")

	// findMihomoBinary is a test seam (mirrors monkeypatching net.process).
	findMihomoBinary = preflight.FindMihomoBinary
	// newMihomoClient is a test seam for wait_ready.
	newMihomoClient = func(baseURL, secret string) *ctlclient.Client {
		return ctlclient.NewClient(baseURL, secret)
	}
	// stopGraceSeconds is a test seam; production uses StopGrace.
	stopGraceSeconds = StopGrace
)

// LogWriter reads the child's combined pipe line by line, sanitizes each line
// and appends it to a size-rotated log file.
type LogWriter struct {
	mu       sync.Mutex
	path     string
	maxBytes int64
	backups  int
	file     *os.File
	size     int64
	done     chan struct{}
	closed   bool
}

// NewLogWriter starts the reader goroutine on pipe.
func NewLogWriter(pipe io.ReadCloser, path string, maxBytes int64, backups int) (*LogWriter, error) {
	if maxBytes <= 0 {
		maxBytes = LogMaxBytes
	}
	if backups <= 0 {
		backups = LogBackups
	}
	if err := os.MkdirAll(filepath.Dir(path), 0o700); err != nil {
		return nil, err
	}
	file, err := os.OpenFile(path, os.O_CREATE|os.O_APPEND|os.O_WRONLY, 0o600)
	if err != nil {
		return nil, err
	}
	info, _ := file.Stat()
	writer := &LogWriter{path: path, maxBytes: maxBytes, backups: backups, file: file, done: make(chan struct{})}
	if info != nil {
		writer.size = info.Size()
	}
	go writer.run(pipe)
	return writer, nil
}

func (w *LogWriter) run(pipe io.ReadCloser) {
	defer close(w.done)
	defer func() { _ = pipe.Close() }()
	scanner := bufio.NewScanner(pipe)
	scanner.Buffer(make([]byte, 0, 64*1024), 4*1024*1024)
	for scanner.Scan() {
		w.writeLine(omllog.SanitizeLine(scanner.Text()))
	}
}

func (w *LogWriter) writeLine(line string) {
	w.mu.Lock()
	defer w.mu.Unlock()
	if w.closed || w.file == nil {
		return
	}
	payload := line + "\n"
	if w.size+int64(len(payload)) > w.maxBytes {
		w.rotateLocked()
	}
	n, err := w.file.WriteString(payload)
	if err == nil {
		w.size += int64(n)
	}
}

func (w *LogWriter) rotateLocked() {
	if w.file != nil {
		_ = w.file.Close()
		w.file = nil
	}
	for i := w.backups - 1; i >= 1; i-- {
		from := fmt.Sprintf("%s.%d", w.path, i)
		to := fmt.Sprintf("%s.%d", w.path, i+1)
		_ = os.Rename(from, to)
	}
	if w.backups > 0 {
		_ = os.Rename(w.path, fmt.Sprintf("%s.1", w.path))
	} else {
		_ = os.Remove(w.path)
	}
	file, err := os.OpenFile(w.path, os.O_CREATE|os.O_APPEND|os.O_WRONLY, 0o600)
	if err == nil {
		w.file = file
		w.size = 0
	}
}

// Close waits for the reader goroutine to drain the pipe (up to 2s) and closes
// the file, so the last log lines written before process exit are not lost.
func (w *LogWriter) Close() {
	if w == nil {
		return
	}
	select {
	case <-w.done:
	case <-time.After(2 * time.Second):
	}
	w.mu.Lock()
	defer w.mu.Unlock()
	if w.closed {
		return
	}
	w.closed = true
	if w.file != nil {
		_ = w.file.Close()
		w.file = nil
	}
}

// Handle is the mihomo subprocess handle.
type Handle struct {
	PID        int
	ConfigPath string

	cmd       *exec.Cmd
	logWriter *LogWriter
	done      chan struct{}
	waitErr   error

	mu              sync.Mutex
	stopped         bool
	lifecycleQueues []chan string
}

// Alive reports whether the process is still running.
func (h *Handle) Alive() bool {
	if h == nil || h.done == nil {
		return false
	}
	select {
	case <-h.done:
		return false
	default:
		return true
	}
}

// Wait blocks until the process exits or timeout seconds elapse.
func (h *Handle) Wait(timeout float64) (int, error) {
	if h == nil || h.done == nil {
		return -1, &ErrProcess{Message: "无效的 mihomo 进程句柄"}
	}
	timer := time.NewTimer(time.Duration(timeout * float64(time.Second)))
	defer timer.Stop()
	select {
	case <-h.done:
		if h.cmd != nil && h.cmd.ProcessState != nil {
			return h.cmd.ProcessState.ExitCode(), nil
		}
		return -1, h.waitErr
	case <-timer.C:
		return -1, &ErrProcess{Message: fmt.Sprintf("等待 mihomo 退出超时（%.0fs）", timeout)}
	}
}

// Stop gracefully stops the process (SIGTERM → grace → SIGKILL).
func (h *Handle) Stop() { StopMihomo(h) }

// WaitReady polls GET /version until the external controller is ready.
func (h *Handle) WaitReady(timeout float64, baseURL, secret string) error {
	if timeout <= 0 {
		timeout = StartTimeout
	}
	if baseURL == "" {
		baseURL = constants.ECURL
	}
	if secret == "" {
		stateFile := filepath.Join(constants.StateDir(), "run", "state.json")
		if state, err := store.LoadState(stateFile); err == nil {
			if value, ok := state["secret"].(string); ok {
				secret = value
			}
		}
	}
	client := newMihomoClient(baseURL, secret)
	deadline := time.Now().Add(time.Duration(timeout * float64(time.Second)))
	var lastError error
	for time.Now().Before(deadline) {
		if !h.Alive() {
			return &ErrProcess{Message: fmt.Sprintf("mihomo 进程已退出（pid=%d），启动失败", h.PID)}
		}
		if _, err := client.Get("/version"); err == nil {
			return nil
		} else {
			lastError = err
		}
		time.Sleep(200 * time.Millisecond)
	}
	return &ErrProcess{Message: fmt.Sprintf("mihomo 启动超时（%.0fs）：%v", timeout, lastError)}
}

// Restart stops the current process and starts a new one with the same config.
func (h *Handle) Restart(path, mihomo string, extraArgs ...string) (*Handle, error) {
	MihomoRestartLock.Lock()
	defer MihomoRestartLock.Unlock()
	if h != nil {
		stopMihomoUnlocked(h)
	}
	if path == "" && h != nil {
		path = h.ConfigPath
	}
	next, err := startMihomoUnlocked(path, mihomo, extraArgs...)
	if err != nil {
		return nil, err
	}
	if h != nil {
		h.mu.Lock()
		queues := append([]chan string(nil), h.lifecycleQueues...)
		h.mu.Unlock()
		next.mu.Lock()
		next.lifecycleQueues = queues
		next.mu.Unlock()
	}
	next.emit("restart")
	return next, nil
}

// SubscribeLifecycle registers a channel for start/stop/restart events.
func (h *Handle) SubscribeLifecycle(queue chan string) {
	h.mu.Lock()
	defer h.mu.Unlock()
	h.lifecycleQueues = append(h.lifecycleQueues, queue)
}

func (h *Handle) emit(event string) {
	h.mu.Lock()
	queues := append([]chan string(nil), h.lifecycleQueues...)
	h.mu.Unlock()
	for _, queue := range queues {
		select {
		case queue <- event:
		default:
		}
	}
}

func runDir() string  { return filepath.Join(constants.StateDir(), "run") }
func logsDir() string { return filepath.Join(constants.StateDir(), "logs") }

func startMihomoUnlocked(path, mihomo string, extraArgs ...string) (*Handle, error) {
	binary := findMihomoBinary(mihomo)
	if binary == "" {
		return nil, &ErrProcess{Message: preflight.MissingMihomoHint(nil)}
	}
	if _, err := store.EnsureRuntimeDirs(constants.StateDir()); err != nil {
		return nil, &ErrProcess{Message: fmt.Sprintf("无法创建运行时目录：%v", err), Err: err}
	}
	runDirectory := runDir()
	if path == "" {
		generated, err := genconfig.WriteConfig(nil, nil, filepath.Join(runDirectory, genconfig.ConfigFilename), nil, "fake-ip")
		if err != nil {
			return nil, &ErrProcess{Message: fmt.Sprintf("生成 mihomo 配置失败：%v", err), Err: err}
		}
		path = generated
	}
	args := append([]string{"-d", runDirectory, "-f", path}, extraArgs...)
	cmd := exec.Command(binary, args...)
	cmd.Dir = runDirectory
	reader, writer, err := os.Pipe()
	if err != nil {
		return nil, &ErrProcess{Message: fmt.Sprintf("无法创建 mihomo 管道：%v", err), Err: err}
	}
	cmd.Stdout = writer
	cmd.Stderr = writer
	applyPopenSessionAttrs(cmd)
	if err := cmd.Start(); err != nil {
		_ = reader.Close()
		_ = writer.Close()
		return nil, &ErrProcess{Message: fmt.Sprintf("无法启动 mihomo（%s）：%v", binary, err), Err: err}
	}
	_ = writer.Close()

	logPath := filepath.Join(logsDir(), MihomoLogFilename)
	logWriter, err := NewLogWriter(reader, logPath, LogMaxBytes, LogBackups)
	if err != nil {
		_ = reader.Close()
		_ = cmd.Process.Kill()
		return nil, &ErrProcess{Message: fmt.Sprintf("无法打开 mihomo 日志 %s：%v", logPath, err), Err: err}
	}
	handle := &Handle{
		PID:        cmd.Process.Pid,
		ConfigPath: path,
		cmd:        cmd,
		logWriter:  logWriter,
		done:       make(chan struct{}),
	}
	go func() {
		handle.waitErr = cmd.Wait()
		close(handle.done)
	}()
	netdLog.Info(fmt.Sprintf("mihomo started pid=%d config=%s extra_args=%v", handle.PID, path, extraArgs), "event", "start")
	handle.emit("start")
	return handle, nil
}

// StartMihomo starts the mihomo subprocess (process group, cwd=run) under the
// global restart lock.
func StartMihomo(path, mihomo string, extraArgs ...string) (*Handle, error) {
	MihomoRestartLock.Lock()
	defer MihomoRestartLock.Unlock()
	return startMihomoUnlocked(path, mihomo, extraArgs...)
}

// RestartMihomo stops the old handle (if any) and starts a new instance under
// the global restart lock.
func RestartMihomo(handle *Handle, path, mihomo string, extraArgs ...string) (*Handle, error) {
	MihomoRestartLock.Lock()
	defer MihomoRestartLock.Unlock()
	if handle != nil {
		stopMihomoUnlocked(handle)
	}
	return startMihomoUnlocked(path, mihomo, extraArgs...)
}

// StopMihomo stops mihomo: SIGTERM → grace → SIGKILL (process group).
func StopMihomo(handle *Handle) {
	if handle == nil {
		return
	}
	stopMihomoUnlocked(handle)
}

func stopMihomoUnlocked(handle *Handle) {
	if handle == nil {
		return
	}
	handle.mu.Lock()
	if handle.stopped {
		handle.mu.Unlock()
		return
	}
	handle.stopped = true
	handle.mu.Unlock()

	if handle.Alive() {
		_ = signalGroup(handle, syscallSIGTERM)
		select {
		case <-handle.done:
		case <-time.After(time.Duration(stopGraceSeconds * float64(time.Second))):
			_ = signalGroup(handle, syscallSIGKILL)
			select {
			case <-handle.done:
			case <-time.After(time.Duration(stopGraceSeconds * float64(time.Second))):
			}
		}
	}
	handle.mu.Lock()
	logWriter := handle.logWriter
	handle.logWriter = nil
	handle.mu.Unlock()
	if logWriter != nil {
		logWriter.Close()
	}
	netdLog.Info(fmt.Sprintf("mihomo stopped pid=%d", handle.PID), "event", "stop")
	handle.emit("stop")
}

// 确保 strings 包在无额外引用时仍被使用（错误信息拼接用）。
var _ = strings.TrimSpace
