// Package about ports _git_info / _about_info from gateway.py.
package about

import (
	"context"
	"os"
	"os/exec"
	"runtime"
	"strings"
	"sync"
	"time"

	"neko-olmr/go/internal/registry"
)

var StartedAt = float64(time.Now().UnixNano()) / 1e9

var (
	cacheMu   sync.Mutex
	cacheData = map[string]cachedAbout{}
)

type cachedAbout struct {
	at  time.Time
	val *registry.OrderedObject
}

const cacheTTL = 30 * time.Second

func runGit(dir string, args ...string) (string, bool) {
	ctx, cancel := context.WithTimeout(context.Background(), 3*time.Second)
	defer cancel()
	cmd := exec.CommandContext(ctx, "git", append([]string{"-C", dir}, args...)...)
	out, err := cmd.Output()
	if err != nil {
		return "", false
	}
	return string(out), true
}

func gitInfo(dir string) *registry.OrderedObject {
	commit, short, branch, describe, date, subject, remote := "unknown", "unknown", "", "", "", "", ""
	dirty := false
	if out, ok := runGit(dir, "rev-parse", "HEAD"); ok {
		commit = strings.TrimSpace(out)
	}
	if commit != "" && commit != "unknown" {
		rs := []rune(commit)
		if len(rs) > 7 {
			short = string(rs[:7])
		} else {
			short = commit
		}
	}
	if out, ok := runGit(dir, "rev-parse", "--abbrev-ref", "HEAD"); ok {
		branch = strings.TrimSpace(out)
	}
	if out, ok := runGit(dir, "describe", "--tags", "--always", "--dirty"); ok {
		describe = strings.TrimSpace(out)
	}
	if out, ok := runGit(dir, "log", "-1", "--format=%cI|%s"); ok {
		line := strings.TrimSpace(out)
		parts := strings.SplitN(line, "|", 2)
		date = parts[0]
		if len(parts) > 1 {
			subject = parts[1]
		}
	}
	if out, ok := runGit(dir, "status", "--porcelain"); ok {
		dirty = strings.TrimSpace(out) != ""
	}
	if out, ok := runGit(dir, "remote", "get-url", "origin"); ok {
		remote = strings.TrimSpace(out)
	}
	o := registry.NewOrderedObject()
	o.Set("commit", commit)
	o.Set("short", short)
	o.Set("branch", branch)
	o.Set("describe", describe)
	o.Set("date", date)
	o.Set("subject", subject)
	o.Set("dirty", dirty)
	o.Set("remote", remote)
	return o
}

func recentPatches(dir string) []any {
	out := []any{}
	o, ok := runGit(dir, "log", "-10", "--format=%h|%cs|%s")
	if !ok {
		return out
	}
	for _, line := range strings.Split(o, "\n") {
		line = strings.TrimRight(line, "\r")
		if strings.TrimSpace(line) == "" {
			continue
		}
		parts := strings.SplitN(line, "|", 3)
		hash := parts[0]
		date := ""
		subject := ""
		if len(parts) > 1 {
			date = parts[1]
		}
		if len(parts) > 2 {
			subject = parts[2]
		}
		p := registry.NewOrderedObject()
		p.Set("hash", hash)
		p.Set("date", date)
		p.Set("subject", subject)
		out = append(out, p)
	}
	return out
}

func uncommittedFiles(dir string) []any {
	out := []any{}
	o, ok := runGit(dir, "status", "--porcelain")
	if !ok {
		return out
	}
	for _, line := range strings.Split(o, "\n") {
		line = strings.TrimRight(line, "\r")
		if len(line) > 3 {
			rest := strings.TrimSpace(line[3:])
			if rest != "" {
				out = append(out, rest)
			}
		}
	}
	return out
}

func resolveDir(repoDir string) string {
	if repoDir != "" {
		return repoDir
	}
	if env := strings.TrimSpace(os.Getenv("NEKO_ABOUT_REPO")); env != "" {
		return env
	}
	wd, err := os.Getwd()
	if err != nil {
		return "."
	}
	return wd
}

// Info mirrors _about_info (30s cache). repoDir "" uses NEKO_ABOUT_REPO or cwd.
func Info(repoDir string) *registry.OrderedObject {
	dir := resolveDir(repoDir)
	now := time.Now()
	cacheMu.Lock()
	if c, ok := cacheData[dir]; ok && now.Sub(c.at) < cacheTTL {
		cacheMu.Unlock()
		return c.val
	}
	cacheMu.Unlock()

	val := buildInfo(dir, now)
	cacheMu.Lock()
	cacheData[dir] = cachedAbout{at: now, val: val}
	cacheMu.Unlock()
	return val
}

func buildInfo(dir string, now time.Time) *registry.OrderedObject {
	git := gitInfo(dir)
	recent := recentPatches(dir)
	files := uncommittedFiles(dir)
	shown := files
	if len(shown) > 20 {
		shown = shown[:20]
	}
	version := "unknown"
	if d, _ := git.GetString("describe"); d != "" {
		version = d
	} else if s, _ := git.GetString("short"); s != "" {
		version = s
	}
	patches := registry.NewOrderedObject()
	patches.Set("count", len(recent))
	patches.Set("recent", recent)
	uncommitted := registry.NewOrderedObject()
	uncommitted.Set("count", len(files))
	uncommitted.Set("files", shown)
	rt := registry.NewOrderedObject()
	rt.Set("python", nil)
	rt.Set("go", runtime.Version())
	rt.Set("started_at", StartedAt)
	uptime := now.Unix() - int64(StartedAt)
	if uptime < 0 {
		uptime = 0
	}
	rt.Set("uptime_s", uptime)
	out := registry.NewOrderedObject()
	out.Set("name", "NekoOLMR")
	out.Set("version", version)
	out.Set("git", git)
	out.Set("patches", patches)
	out.Set("uncommitted", uncommitted)
	out.Set("runtime", rt)
	return out
}
