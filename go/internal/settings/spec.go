package settings

import (
	"encoding/json"
	"fmt"
	"strconv"
)

// SpecItem mirrors one entry of gateway.py _SETTINGS_SPEC.
type SpecItem struct {
	Key     string
	Label   string
	Group   string
	Type    string
	HasMin  bool
	Min     float64
	HasMax  bool
	Max     float64
	HasStep bool
	Step    float64
	Unit    string
	Default any
	Desc    string
	Options []string
}

// GroupLabel pairs a settings group id with its display label.
type GroupLabel struct {
	ID    string
	Label string
}

func float(x float64) any { return x }
func intv(x int) any      { return x }

// Spec is the ordered 51-item system settings specification
// (gateway/gateway.py:9924-9978). Order matters (UI + golden).
var Spec = []SpecItem{
	{Key: "metrics_max", Label: "指标原始行上限", Group: "system", Type: "int", HasMin: true, Min: 200, HasMax: true, Max: 50000, HasStep: true, Step: 100, Unit: "条", Default: intv(4000), Desc: "超出后最旧批次压入分钟聚合，趋势不丢"},
	{Key: "metrics_flush_s", Label: "遥测落盘间隔", Group: "system", Type: "float", HasMin: true, Min: 5, HasMax: true, Max: 600, HasStep: true, Step: 5, Unit: "秒", Default: float(30)},
	{Key: "session_ttl_s", Label: "会话活跃窗口", Group: "system", Type: "float", HasMin: true, Min: 60, HasMax: true, Max: 86400, HasStep: true, Step: 60, Unit: "秒", Default: float(1800)},
	{Key: "team_probe_cooldown_s", Label: "探活失败冷却", Group: "system", Type: "float", HasMin: true, Min: 30, HasMax: true, Max: 3600, HasStep: true, Step: 30, Unit: "秒", Default: float(300)},
	{Key: "model_hide_after", Label: "死模型隐藏阈值", Group: "system", Type: "int", HasMin: true, Min: 0, HasMax: true, Max: 50, HasStep: true, Step: 1, Unit: "次失败", Default: intv(3)},
	{Key: "model_hide_ttl_s", Label: "死模型隐藏时长", Group: "system", Type: "float", HasMin: true, Min: 60, HasMax: true, Max: 86400, HasStep: true, Step: 60, Unit: "秒", Default: float(600)},
	{Key: "lan_access", Label: "开放到局域网", Group: "system", Type: "bool", Default: false, Desc: "开启后允许局域网设备访问本网关（需绑定 0.0.0.0，由 GATEWAY_BIND_HOST 控制）；关闭时仅本机回环可访问"},
	{Key: "idle_seconds", Label: "本地模型空闲卸载", Group: "local", Type: "float", HasMin: true, Min: 30, HasMax: true, Max: 7200, HasStep: true, Step: 30, Unit: "秒", Default: float(300)},
	{Key: "t1_reserve_mib", Label: "T1 显存安全余量", Group: "local", Type: "int", HasMin: true, Min: 128, HasMax: true, Max: 2048, HasStep: true, Step: 64, Unit: "MiB", Default: intv(384)},
	{Key: "raw_keep_s", Label: "原始调用保留时长", Group: "telemetry", Type: "float", HasMin: true, Min: 3600, HasMax: true, Max: 7776000, HasStep: true, Step: 3600, Unit: "秒", Default: float(604800), Desc: "超时或超容时按整块删除"},
	{Key: "raw_max_mib", Label: "原始调用容量上限", Group: "telemetry", Type: "int", HasMin: true, Min: 8, HasMax: true, Max: 4096, HasStep: true, Step: 8, Unit: "MiB", Default: intv(256)},
	{Key: "rollup_keep_s", Label: "分钟聚合保留时长", Group: "telemetry", Type: "float", HasMin: true, Min: 0, HasMax: true, Max: 31536000, HasStep: true, Step: 86400, Unit: "秒", Default: float(2592000), Desc: "保留多久；0 = 永久保存（不自动删除，含容量上限不生效）"},
	{Key: "rollup_max_mib", Label: "分钟聚合容量上限", Group: "telemetry", Type: "int", HasMin: true, Min: 8, HasMax: true, Max: 2048, HasStep: true, Step: 8, Unit: "MiB", Default: intv(64), Desc: "超容时按块整体删除；保留时长=0（永久）时忽略"},
	{Key: "rollup_split_s", Label: "聚合文件分割周期", Group: "telemetry", Type: "float", HasMin: true, Min: 0, HasMax: true, Max: 604800, HasStep: true, Step: 3600, Unit: "秒", Default: float(86400), Desc: "聚合历史按此时长切分文件（默认 86400=按天）；0 = 仅按块容量分块"},
	{Key: "rollup_xz_after_s", Label: "聚合文件压制期", Group: "telemetry", Type: "float", HasMin: true, Min: 0, HasMax: true, Max: 2592000, HasStep: true, Step: 60, Unit: "秒", Default: float(3600), Desc: "封存文件超过此时长后逐个用 xz -9 压制（.jsonl.xz，仍可查询）；0 = 关闭压制"},
	{Key: "telemetry_block_mib", Label: "遥测块大小", Group: "telemetry", Type: "int", HasMin: true, Min: 1, HasMax: true, Max: 64, HasStep: true, Step: 1, Unit: "MiB", Default: intv(1), Desc: "每块写满即滚动新块"},
	{Key: "billing_currency", Label: "结算货币", Group: "billing", Type: "select", Options: []string{"USD", "CNY", "EUR", "JPY", "HKD", "GBP"}, Default: "USD"},
	{Key: "fx_source", Label: "汇率来源", Group: "billing", Type: "select", Options: []string{"custom", "upstream"}, Default: "custom", Desc: "custom=自定义绑定（下方 fx_usd_* 手动汇率）；upstream=真实外部上游（open.er-api.com 实时，懒刷新；过期会后台刷新，取不到时回落自定义值）"},
	{Key: "billing_budget_monthly", Label: "月度预算（结算货币）", Group: "billing", Type: "float", HasMin: true, Min: 0, HasMax: true, Max: 1000000, HasStep: true, Step: 1, Default: float(0), Desc: "0=不限；按当前结算货币计，本月消费超过 80% 提示、超过 100% 标超支"},
	{Key: "fx_usd_cny", Label: "USD→CNY 汇率", Group: "billing", Type: "float", HasMin: true, Min: 0.0001, HasMax: true, Max: 100, HasStep: true, Step: 0.0001, Default: float(7.2), Desc: "1 USD 折合 X"},
	{Key: "fx_usd_eur", Label: "USD→EUR 汇率", Group: "billing", Type: "float", HasMin: true, Min: 0.0001, HasMax: true, Max: 100, HasStep: true, Step: 0.0001, Default: float(0.92), Desc: "1 USD 折合 X"},
	{Key: "fx_usd_jpy", Label: "USD→JPY 汇率", Group: "billing", Type: "float", HasMin: true, Min: 0.0001, HasMax: true, Max: 100, HasStep: true, Step: 0.0001, Default: float(150), Desc: "1 USD 折合 X"},
	{Key: "fx_usd_hkd", Label: "USD→HKD 汇率", Group: "billing", Type: "float", HasMin: true, Min: 0.0001, HasMax: true, Max: 100, HasStep: true, Step: 0.0001, Default: float(7.8), Desc: "1 USD 折合 X"},
	{Key: "fx_usd_gbp", Label: "USD→GBP 汇率", Group: "billing", Type: "float", HasMin: true, Min: 0.0001, HasMax: true, Max: 100, HasStep: true, Step: 0.0001, Default: float(0.79), Desc: "1 USD 折合 X"},
	{Key: "img_mode", Label: "图像模式", Group: "mt_img", Type: "select", Options: []string{"compressed", "original"}, Default: "compressed", Desc: "original=原图直传，受 img_original_max_mib 上限保护（P3）"},
	{Key: "img_format", Label: "图像格式", Group: "mt_img", Type: "select", Options: []string{"JPEG", "PNG", "WEBP"}, Default: "WEBP"},
	{Key: "img_container", Label: "图像容器", Group: "mt_img", Type: "select", Options: []string{"auto", "jpeg", "png", "webp"}, Default: "auto", Desc: "auto=跟随格式"},
	{Key: "img_encoder", Label: "图像编码器", Group: "mt_img", Type: "select", Options: []string{"auto", "ffmpeg", "pil"}, Default: "auto"},
	{Key: "img_size_mode", Label: "体积控制方式", Group: "mt_img", Type: "select", Options: []string{"bitrate", "ratio"}, Default: "ratio", Desc: "bitrate=目标码率；ratio=压制比（D2 二选一）"},
	{Key: "img_bitrate_kbps", Label: "图像目标码率", Group: "mt_img", Type: "int", HasMin: true, Min: 16, HasMax: true, Max: 8192, HasStep: true, Step: 16, Unit: "kbps", Default: intv(512)},
	{Key: "img_ratio_pct", Label: "图像压制比", Group: "mt_img", Type: "int", HasMin: true, Min: 10, HasMax: true, Max: 100, HasStep: true, Step: 5, Unit: "%", Default: intv(70)},
	{Key: "img_original_max_mib", Label: "原图体积上限", Group: "mt_img", Type: "int", HasMin: true, Min: 4, HasMax: true, Max: 64, HasStep: true, Step: 1, Unit: "MiB", Default: intv(20), Desc: "超过即明确报错，不静默降级（P3）"},
	{Key: "img_max_side", Label: "图像最长边", Group: "mt_img", Type: "int", HasMin: true, Min: 256, HasMax: true, Max: 4096, HasStep: true, Step: 64, Unit: "px", Default: intv(1568)},
	{Key: "vid_frame_mode", Label: "视频抽帧方式", Group: "mt_video", Type: "select", Options: []string{"fps", "frames"}, Default: "fps"},
	{Key: "vid_fps", Label: "抽帧帧率", Group: "mt_video", Type: "int", HasMin: true, Min: 1, HasMax: true, Max: 60, HasStep: true, Step: 1, Unit: "fps", Default: intv(4)},
	{Key: "vid_frames", Label: "抽帧总帧数", Group: "mt_video", Type: "int", HasMin: true, Min: 1, HasMax: true, Max: 256, HasStep: true, Step: 8, Unit: "帧", Default: intv(24)},
	{Key: "vid_container", Label: "视频容器", Group: "mt_video", Type: "select", Options: []string{"mp4", "webm", "mkv"}, Default: "mp4"},
	{Key: "vid_encoder", Label: "视频编码器", Group: "mt_video", Type: "select", Options: []string{"h264", "h265", "vp9", "av1"}, Default: "h264"},
	{Key: "vid_size_mode", Label: "体积控制方式", Group: "mt_video", Type: "select", Options: []string{"bitrate", "ratio"}, Default: "ratio"},
	{Key: "vid_bitrate_kbps", Label: "视频目标码率", Group: "mt_video", Type: "int", HasMin: true, Min: 128, HasMax: true, Max: 20000, HasStep: true, Step: 128, Unit: "kbps", Default: intv(2048)},
	{Key: "vid_ratio_pct", Label: "视频压制比", Group: "mt_video", Type: "int", HasMin: true, Min: 10, HasMax: true, Max: 100, HasStep: true, Step: 5, Unit: "%", Default: intv(70)},
	{Key: "vid_source_max_mib", Label: "视频源体积上限", Group: "mt_video", Type: "int", HasMin: true, Min: 16, HasMax: true, Max: 4096, HasStep: true, Step: 16, Unit: "MiB", Default: intv(256), Desc: "超限直接拒绝并提示（P7）"},
	{Key: "vid_process_timeout_s", Label: "视频处理超时", Group: "mt_video", Type: "int", HasMin: true, Min: 10, HasMax: true, Max: 3600, HasStep: true, Step: 10, Unit: "秒", Default: intv(300), Desc: "防 MCP 卡死（P7）"},
	{Key: "gen_img_size", Label: "文生图尺寸", Group: "mt_gen", Type: "select", Options: []string{"512x512", "768x768", "1024x1024", "1024x1536", "1536x1024", "2048x2048"}, Default: "1024x1024"},
	{Key: "gen_img_n", Label: "文生图数量", Group: "mt_gen", Type: "int", HasMin: true, Min: 1, HasMax: true, Max: 4, HasStep: true, Step: 1, Unit: "张", Default: intv(1)},
	{Key: "gen_img_model", Label: "文生图模型", Group: "mt_gen", Type: "model", Default: "inherit", Desc: "inherit=沿用 registry image_models 默认"},
	{Key: "gen_edit_model", Label: "图生图模型", Group: "mt_gen", Type: "model", Default: "inherit", Desc: "inherit=沿用 registry image_models 默认"},
	{Key: "gen_vid_duration", Label: "文生视频时长", Group: "mt_gen", Type: "int", HasMin: true, Min: 1, HasMax: true, Max: 30, HasStep: true, Step: 1, Unit: "秒", Default: intv(4)},
	{Key: "gen_vid_fps", Label: "文生视频帧率", Group: "mt_gen", Type: "int", HasMin: true, Min: 8, HasMax: true, Max: 60, HasStep: true, Step: 1, Unit: "fps", Default: intv(24)},
	{Key: "gen_vid_resolution", Label: "文生视频清晰度", Group: "mt_gen", Type: "select", Options: []string{"480p", "720p", "1080p"}, Default: "720p"},
	{Key: "net_proxy_mode", Label: "提供者绕行全局默认", Group: "mt_net", Type: "select", Options: []string{"inherit", "direct", "always", "on_error"}, Default: "inherit", Desc: "D3 四态；逐提供者覆盖见 provider cfg.proxy_mode"},
}

// GroupLabels is the ordered group display list (gateway.py:9980-9989).
var GroupLabels = []GroupLabel{
	{"system", "遥测与存储"},
	{"telemetry", "遥测历史块（保留/分割/压制）"},
	{"billing", "计费与汇率"},
	{"local", "本地模型"},
	{"mt_img", "图像理解（multi-tool）"},
	{"mt_video", "视频理解（multi-tool）"},
	{"mt_gen", "生成类（multi-tool）"},
	{"mt_net", "网络绕行（multi-tool）"},
}

// SettingTarget names a Go runtime injection point (Python _SETTING_TARGETS).
type SettingTarget struct {
	Key  string
	Name string
	Type string // "int" | "float" | "bool"
}

// SettingTargets lists the runtime globals the gateway maps settings onto.
var SettingTargets = []SettingTarget{
	{"metrics_max", "METRICS_MAX", "int"},
	{"metrics_flush_s", "METRICS_FLUSH_MIN_S", "float"},
	{"session_ttl_s", "SESSION_SEEN_TTL", "float"},
	{"team_probe_cooldown_s", "TEAM_PROBE_COOLDOWN", "float"},
	{"model_hide_after", "MODEL_HIDE_AFTER", "int"},
	{"model_hide_ttl_s", "MODEL_HIDE_TTL_S", "float"},
	{"t1_reserve_mib", "T1_RESERVE_MIB", "int"},
	{"lan_access", "LAN_ACCESS", "bool"},
}

var specByKey = func() map[string]SpecItem {
	m := make(map[string]SpecItem, len(Spec))
	for _, it := range Spec {
		m[it.Key] = it
	}
	return m
}()

// Lookup returns the spec item for key.
func Lookup(key string) (SpecItem, bool) {
	it, ok := specByKey[key]
	return it, ok
}

// TelemetryDefaults mirrors gateway/telemetry.py DEFAULTS.
var TelemetryDefaults = map[string]any{
	"raw_keep_s":          float(604800.0),
	"raw_max_mib":         256,
	"rollup_keep_s":       float(2592000.0),
	"rollup_max_mib":      64,
	"telemetry_block_mib": 1,
	"rollup_split_s":      float(86400.0),
	"rollup_xz_after_s":   float(3600.0),
}

// formatNumber renders numbers the way Python str() renders the spec
// literals (no trailing .0 for integral values).
func formatNumber(v float64) string {
	if v == float64(int64(v)) {
		return strconv.FormatInt(int64(v), 10)
	}
	return strconv.FormatFloat(v, 'f', -1, 64)
}

// pyStrLike renders raw values like Python str() for the coerce messages.
func pyStrLike(v any) string {
	switch t := v.(type) {
	case nil:
		return "None"
	case string:
		return t
	case bool:
		if t {
			return "True"
		}
		return "False"
	case json.Number:
		return string(t)
	case float64:
		return formatNumber(t)
	case int:
		return strconv.Itoa(t)
	case int64:
		return strconv.FormatInt(t, 10)
	default:
		return fmt.Sprint(v)
	}
}
