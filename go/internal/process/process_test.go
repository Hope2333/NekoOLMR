package process

import (
	"fmt"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"

	"neko-olmr/go/internal/constants"
	"neko-olmr/go/internal/preflight"
	"neko-olmr/go/internal/store"
)

func setupProcessHome(t *testing.T) string {
	t.Helper()
	home := t.TempDir()
	t.Setenv("HOME", home)
	t.Setenv(constants.MihomoBinEnv, "")
	t.Setenv(preflight.LegacyMihomoBinEnv, "")
	preflight.DefaultMihomoBin = filepath.Join(home, "no-such-default-mihomo")
	return home
}

func writeScript(t *testing.T, body string) string {
	t.Helper()
	path := filepath.Join(t.TempDir(), "fake-mihomo.sh")
	if err := os.WriteFile(path, []byte("#!/bin/sh\n"+body+"\n"), 0o700); err != nil {
		t.Fatal(err)
	}
	return path
}

func writeConfig(t *testing.T) string {
	t.Helper()
	path := filepath.Join(t.TempDir(), "mihomo.yaml")
	if err := os.WriteFile(path, []byte("mixed-port: 7890\n"), 0o600); err != nil {
		t.Fatal(err)
	}
	return path
}

func TestStartMihomoMissingBinaryHint(t *testing.T) {
	setupProcessHome(t)
	old := findMihomoBinary
	findMihomoBinary = func(string) string { return "" }
	defer func() { findMihomoBinary = old }()

	start := time.Now()
	_, err := StartMihomo("", "")
	if err == nil {
		t.Fatal("expected error")
	}
	if !strings.Contains(err.Error(), "未找到 mihomo 二进制") || !strings.Contains(err.Error(), preflight.GetMihomoScript) {
		t.Fatalf("error = %v", err)
	}
	if elapsed := time.Since(start); elapsed > time.Second {
		t.Fatalf("missing binary check too slow: %v", elapsed)
	}
}

func TestStartMihomoBadBinaryReportsPath(t *testing.T) {
	setupProcessHome(t)
	old := findMihomoBinary
	missing := filepath.Join(t.TempDir(), "missing-mihomo")
	findMihomoBinary = func(string) string { return missing }
	defer func() { findMihomoBinary = old }()

	start := time.Now()
	_, err := StartMihomo(writeConfig(t), "")
	if err == nil {
		t.Fatal("expected error")
	}
	if !strings.Contains(err.Error(), "无法启动 mihomo") || !strings.Contains(err.Error(), missing) {
		t.Fatalf("error = %v", err)
	}
	if elapsed := time.Since(start); elapsed > time.Second {
		t.Fatalf("bad binary error too slow: %v", elapsed)
	}
}

func TestStartMihomoDefaultConfigPath(t *testing.T) {
	setupProcessHome(t)
	old := findMihomoBinary
	binary := writeScript(t, "sleep 30")
	findMihomoBinary = func(string) string { return binary }
	defer func() { findMihomoBinary = old }()

	handle, err := StartMihomo("", "")
	if err != nil {
		t.Fatalf("start: %v", err)
	}
	defer StopMihomo(handle)
	if handle.ConfigPath == "" || !strings.HasSuffix(handle.ConfigPath, ".yaml") {
		t.Fatalf("config path = %q", handle.ConfigPath)
	}
	if _, err := os.Stat(handle.ConfigPath); err != nil {
		t.Fatalf("generated config missing: %v", err)
	}
}

func TestStopMihomoDeadHandleIdempotent(t *testing.T) {
	setupProcessHome(t)
	handle, err := StartMihomo(writeConfig(t), writeScript(t, "exit 0"))
	if err != nil {
		t.Fatalf("start: %v", err)
	}
	if _, err := handle.Wait(2.0); err != nil {
		t.Fatalf("wait: %v", err)
	}
	if handle.Alive() {
		t.Fatal("expected process dead")
	}
	StopMihomo(handle)
	StopMihomo(handle)
	handle.Stop()
	StopMihomo(nil)
	handle.mu.Lock()
	stopped := handle.stopped
	handle.mu.Unlock()
	if !stopped {
		t.Fatal("handle not marked stopped")
	}
}

func TestLogWriterDrainsPipe(t *testing.T) {
	setupProcessHome(t)
	reader, writer, err := os.Pipe()
	if err != nil {
		t.Fatal(err)
	}
	logPath := filepath.Join(t.TempDir(), "logs", MihomoLogFilename)
	logWriter, err := NewLogWriter(reader, logPath, LogMaxBytes, LogBackups)
	if err != nil {
		t.Fatal(err)
	}
	if _, err := writer.WriteString("first-line\nsecond-line\n"); err != nil {
		t.Fatal(err)
	}
	_ = writer.Close()
	logWriter.Close()
	data, err := os.ReadFile(logPath)
	if err != nil {
		t.Fatal(err)
	}
	text := string(data)
	if !strings.Contains(text, "first-line") || !strings.Contains(text, "second-line") {
		t.Fatalf("log = %q", text)
	}
}

func TestLogWriterSanitizesAndRotates(t *testing.T) {
	setupProcessHome(t)
	reader, writer, err := os.Pipe()
	if err != nil {
		t.Fatal(err)
	}
	logPath := filepath.Join(t.TempDir(), "mihomo.log")
	logWriter, err := NewLogWriter(reader, logPath, 40, 2)
	if err != nil {
		t.Fatal(err)
	}
	for i := 0; i < 5; i++ {
		fmt.Fprintf(writer, "Authorization: Bearer secret-token-%d\n", i)
	}
	_ = writer.Close()
	logWriter.Close()
	if _, err := os.Stat(logPath + ".1"); err != nil {
		t.Fatalf("expected rotated backup: %v", err)
	}
	data, _ := os.ReadFile(logPath + ".1")
	if strings.Contains(string(data), "secret-token") {
		t.Fatalf("secret leaked into rotated log: %s", data)
	}
}

func TestWaitReadySuccessReadsStateSecret(t *testing.T) {
	setupProcessHome(t)
	var gotAuth string
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.URL.Path == "/version" {
			gotAuth = r.Header.Get("Authorization")
			w.Header().Set("Content-Type", "application/json")
			_, _ = w.Write([]byte(`{"version":"v1"}`))
			return
		}
		w.WriteHeader(http.StatusNotFound)
	}))
	defer server.Close()
	statePath := filepath.Join(constants.StateDir(), "run", "state.json")
	if err := os.MkdirAll(filepath.Dir(statePath), 0o700); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(statePath, []byte(`{"msg_seq":0,"secret":"deadbeef"}`), 0o600); err != nil {
		t.Fatal(err)
	}

	handle, err := StartMihomo(writeConfig(t), writeScript(t, "sleep 30"))
	if err != nil {
		t.Fatalf("start: %v", err)
	}
	defer StopMihomo(handle)
	if err := handle.WaitReady(2.0, server.URL, ""); err != nil {
		t.Fatalf("wait ready: %v", err)
	}
	if gotAuth != "Bearer deadbeef" {
		t.Fatalf("auth header = %q", gotAuth)
	}
}

func TestWaitReadyTimeoutIsFast(t *testing.T) {
	setupProcessHome(t)
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		w.WriteHeader(http.StatusInternalServerError)
	}))
	defer server.Close()

	handle, err := StartMihomo(writeConfig(t), writeScript(t, "sleep 30"))
	if err != nil {
		t.Fatalf("start: %v", err)
	}
	defer StopMihomo(handle)
	start := time.Now()
	err = handle.WaitReady(0.1, server.URL, "secret")
	if err == nil {
		t.Fatal("expected timeout error")
	}
	if !strings.Contains(err.Error(), "mihomo 启动超时（0s）") && !strings.Contains(err.Error(), "mihomo 启动超时") {
		t.Fatalf("error = %v", err)
	}
	if elapsed := time.Since(start); elapsed > 2*time.Second {
		t.Fatalf("timeout took too long: %v", elapsed)
	}
}

func TestWaitReadyProcessExited(t *testing.T) {
	setupProcessHome(t)
	handle, err := StartMihomo(writeConfig(t), writeScript(t, "exit 1"))
	if err != nil {
		t.Fatalf("start: %v", err)
	}
	defer StopMihomo(handle)
	if _, err := handle.Wait(2.0); err != nil {
		t.Fatalf("wait: %v", err)
	}
	err = handle.WaitReady(1.0, "http://127.0.0.1:1", "secret")
	if err == nil || !strings.Contains(err.Error(), "mihomo 进程已退出") {
		t.Fatalf("error = %v", err)
	}
}

func TestHandleRestartAndLifecycle(t *testing.T) {
	setupProcessHome(t)
	handle, err := StartMihomo(writeConfig(t), writeScript(t, "sleep 30"))
	if err != nil {
		t.Fatalf("start: %v", err)
	}
	events := make(chan string, 8)
	handle.SubscribeLifecycle(events)
	next, err := handle.Restart("", "")
	if err != nil {
		t.Fatalf("restart: %v", err)
	}
	defer StopMihomo(next)
	if next.PID == handle.PID {
		t.Fatalf("restart did not spawn new pid")
	}
	if handle.Alive() {
		t.Fatal("old handle still alive")
	}
	if event := <-events; event != "stop" {
		t.Fatalf("event = %q", event)
	}
	if event := <-events; event != "restart" {
		t.Fatalf("event = %q", event)
	}
}

func TestStopMihomoKillsUnresponsiveChild(t *testing.T) {
	setupProcessHome(t)
	old := stopGraceSeconds
	stopGraceSeconds = 0.1
	defer func() { stopGraceSeconds = old }()
	handle, err := StartMihomo(writeConfig(t), writeScript(t, "trap '' TERM\nsleep 30"))
	if err != nil {
		t.Fatalf("start: %v", err)
	}
	start := time.Now()
	StopMihomo(handle)
	if handle.Alive() {
		t.Fatal("unresponsive child still alive")
	}
	if elapsed := time.Since(start); elapsed > 2*time.Second {
		t.Fatalf("stop took too long: %v", elapsed)
	}
}

func TestRestartMihomoGlobal(t *testing.T) {
	setupProcessHome(t)
	first, err := StartMihomo(writeConfig(t), writeScript(t, "sleep 30"))
	if err != nil {
		t.Fatalf("start: %v", err)
	}
	second, err := RestartMihomo(first, writeConfig(t), writeScript(t, "sleep 30"))
	if err != nil {
		t.Fatalf("restart: %v", err)
	}
	defer StopMihomo(second)
	if first.Alive() || !second.Alive() {
		t.Fatalf("alive first=%v second=%v", first.Alive(), second.Alive())
	}
	if store.DataDir() == "" {
		t.Fatal("unexpected empty data dir")
	}
}
