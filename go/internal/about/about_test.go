package about

import (
	"testing"

	"neko-olmr/go/internal/registry"
)

func TestInfoWithoutGitFallsBack(t *testing.T) {
	// TempDir is not inside a git repository: all git probes fail -> defaults.
	tmp := t.TempDir()
	out := Info(tmp)
	if name, _ := out.GetString("name"); name != "NekoOLMR" {
		t.Errorf("name=%q", name)
	}
	if ver, _ := out.GetString("version"); ver != "unknown" {
		t.Errorf("version=%q want unknown", ver)
	}
	git, ok := out.GetObj("git")
	if !ok || git == nil {
		t.Fatal("missing git block")
	}
	if c, _ := git.GetString("commit"); c != "unknown" {
		t.Errorf("commit=%q want unknown", c)
	}
	if s, _ := git.GetString("short"); s != "unknown" {
		t.Errorf("short=%q want unknown", s)
	}
	if d, _ := git.GetBool("dirty"); d {
		t.Errorf("dirty should be false")
	}
	patches, _ := out.GetObj("patches")
	if n, _ := patches.GetInt("count"); n != 0 {
		t.Errorf("patches.count=%d want 0", n)
	}
	if recent, _ := patches.GetSlice("recent"); len(recent) != 0 {
		t.Errorf("patches.recent=%v", recent)
	}
	uncommitted, _ := out.GetObj("uncommitted")
	if n, _ := uncommitted.GetInt("count"); n != 0 {
		t.Errorf("uncommitted.count=%d want 0", n)
	}
	rt, _ := out.GetObj("runtime")
	if py, has := rt.Get("python"); !has || py != nil {
		t.Errorf("runtime.python=%v want null (documented deviation)", py)
	}
	if g, _ := rt.GetString("go"); g == "" {
		t.Errorf("runtime.go missing")
	}
	if _, ok := rt.Get("started_at"); !ok {
		t.Errorf("runtime.started_at missing")
	}
	if _, ok := rt.Get("uptime_s"); !ok {
		t.Errorf("runtime.uptime_s missing")
	}
	// Cached second call returns identical payload.
	again := Info(tmp)
	a, _ := registry.MarshalOrdered(out)
	b, _ := registry.MarshalOrdered(again)
	if string(a) != string(b) {
		t.Errorf("cached result differs:\n%s\n%s", a, b)
	}
}
