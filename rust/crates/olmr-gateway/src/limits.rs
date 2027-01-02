//! provider/account 级 rpm/tpm/并发三维滑动窗口桶 + 冷却 + 持久化。
//!
//! 逐条对齐 `gateway/limits.py` 全文（纯逻辑 + 文件状态，无新依赖）：
//! - 窗口：半开滑动 60s 窗口 `(now - 60, now]`。purge 丢弃 `ts <= now - 60` 的条目，
//!   因此 `RateLimited.wait_s` 严格可行——等待恰好 `wait_s` 后最早那条条目已出窗。
//! - limit 0 = 不限。`try_acquire` 检查顺序：concurrency（硬顶，`wait_s = 0.0`）
//!   → rpm → tpm。
//! - tpm 单条宽限：窗口内已计 token 为 0（空桶）且单请求 `est_tokens > tpm`
//!   时直接放行该条；非空桶时仍等待窗口排空后再走宽限。
//! - 并发：in-flight = 已 acquire 未 record；`record()` 释放一个。in-flight
//!   不随重启恢复（在途请求不跨重启）。
//! - est→actual 修正：`record(lease, actual)` 把该条目 tokens 覆写为 actual。
//!   慢请求（> WINDOW_S）的条目可能已被 `_purge` 清掉：record 找不到 lease 时补回
//!   一条以完成时刻为锚点的 done 条目；条目仍在但已滑出窗口时把锚点移到完成时刻。
//! - 时钟：窗口/冷却使用可注入时钟（默认单调时钟语义：`Instant` 起点 + elapsed）；
//!   持久化时间戳以墙钟写出，load 时换算回内部时钟。
//! - 持久化：`persist()` 5s 节流（实墙时钟内至多写一次）；`flush()`/`close()` 必写。
//!   `load()` 在构造时执行：文件缺失 = 干净启动；文件损坏 = 干净启动 + stderr 日志，
//!   永不 panic。
//! - 重启降级：load() 恢复的条目 token 计数不可信，一律降为 0——只保留请求数
//!   （rpm 有效），不放大 tpm 额度。

use serde_json::{json, Map, Value};
use std::collections::{HashMap, VecDeque};
use std::fmt;
use std::fs;
use std::path::{Path, PathBuf};
use std::sync::{Arc, Mutex, MutexGuard};
use std::time::{Instant, SystemTime, UNIX_EPOCH};

pub const WINDOW_S: f64 = 60.0;
pub const PERSIST_THROTTLE_S: f64 = 5.0;

/// 单调时钟（秒）；默认实现以 `Instant` 起点 + `elapsed()` 模拟 `time.monotonic`。
pub type Clock = Arc<dyn Fn() -> f64 + Send + Sync>;
/// 墙钟（Unix epoch 秒）；用于持久化时间戳。
pub type WallClock = Clock;

/// 状态文件默认路径：`$HOME/.local/share/neko-olmr/gateway/limits.json`。
pub fn default_state_path() -> PathBuf {
    let home = std::env::var_os("HOME")
        .map(PathBuf::from)
        .unwrap_or_default();
    home.join(".local/share/neko-olmr/gateway/limits.json")
}

fn monotonic_clock() -> Clock {
    let origin = Instant::now();
    Arc::new(move || origin.elapsed().as_secs_f64())
}

fn wall_clock() -> WallClock {
    Arc::new(|| {
        SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .map(|d| d.as_secs_f64())
            .unwrap_or(0.0)
    })
}

fn lock<T>(m: &Mutex<T>) -> MutexGuard<'_, T> {
    m.lock().unwrap_or_else(|e| e.into_inner())
}

/// 准入失败：`wait_s` 秒后可再尝试（`reason == "concurrency"` 时 `wait_s = 0.0`）。
#[derive(Debug, Clone, PartialEq)]
pub struct RateLimited {
    pub wait_s: f64,
    pub reason: &'static str,
}

impl fmt::Display for RateLimited {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        write!(f, "rate limited ({}): wait {:.3}s", self.reason, self.wait_s)
    }
}

impl std::error::Error for RateLimited {}

/// 一次请求的准入凭据；完成后须经 `Bucket::record()` 回写 actual tokens。
#[derive(Debug, Clone)]
pub struct Lease {
    pub provider: String,
    pub account: String,
    pub est_tokens: u64,
    recorded: bool,
    /// 桶内唯一 id（对应 Python `e[1] is lease` 的对象身份比较）。
    id: u64,
}

/// 槽位条目：(锚点 ts, lease（reload 降级条目为 None）, tokens, done)。
type Entry = (f64, Option<Lease>, u64, bool);

/// sliding 60s window per (provider, account): rpm + tpm + concurrency cap.
/// limit 0 = unlimited。
pub struct Bucket {
    rpm: u32,
    tpm: u32,
    concurrency: u32,
    entries: VecDeque<Entry>,
    in_flight: u32,
    provider: String,
    account: String,
    now_fn: Clock,
    next_id: u64,
}

impl Bucket {
    pub fn new(rpm: u32, tpm: u32, concurrency: u32) -> Self {
        Self {
            rpm,
            tpm,
            concurrency,
            entries: VecDeque::new(),
            in_flight: 0,
            provider: String::new(),
            account: String::new(),
            now_fn: monotonic_clock(),
            next_id: 0,
        }
    }

    /// 注入时钟（单测用）。
    pub fn set_clock(&mut self, clock: Clock) {
        self.now_fn = clock;
    }

    pub fn rpm(&self) -> u32 {
        self.rpm
    }

    pub fn tpm(&self) -> u32 {
        self.tpm
    }

    pub fn concurrency(&self) -> u32 {
        self.concurrency
    }

    pub fn in_flight(&self) -> u32 {
        self.in_flight
    }

    // -- 内部 -----------------------------------------------------------------

    fn resolve_now(&self, now: Option<f64>) -> f64 {
        match now {
            Some(t) => t,
            None => (self.now_fn)(),
        }
    }

    fn purge(&mut self, now: f64) {
        let cutoff = now - WINDOW_S;
        while let Some(front) = self.entries.front() {
            if front.0 <= cutoff {
                self.entries.pop_front();
            } else {
                break;
            }
        }
    }

    fn tpm_wait(&self, est_tokens: u64, t: f64) -> f64 {
        if est_tokens > self.tpm as u64 {
            return WINDOW_S; // 空窗也放不下：等满一个窗口
        }
        let mut running: u128 = self.entries.iter().map(|e| e.2 as u128).sum();
        for (ts, _lease, tok, _done) in &self.entries {
            running = running.saturating_sub(*tok as u128);
            if running + est_tokens as u128 <= self.tpm as u128 {
                return ts + WINDOW_S - t; // 该条目恰好于 ts+60 出窗，严格可行
            }
        }
        WINDOW_S // est_tokens <= tpm 时不可达（全清后必满足）
    }

    fn used_tokens(&self) -> u128 {
        self.entries.iter().map(|e| e.2 as u128).sum()
    }

    // -- 对外 -----------------------------------------------------------------

    /// 准入（默认时钟）。成功返回 `Lease`；额度/并发不足返回 `Err(RateLimited)`。
    pub fn try_acquire(&mut self, est_tokens: u64) -> Result<Lease, RateLimited> {
        self.try_acquire_at(est_tokens, None)
    }

    /// 准入（显式 `now` 覆盖注入时钟）。
    pub fn try_acquire_at(
        &mut self,
        est_tokens: u64,
        now: Option<f64>,
    ) -> Result<Lease, RateLimited> {
        let t = self.resolve_now(now);
        self.purge(t);
        if self.concurrency > 0 && self.in_flight >= self.concurrency {
            return Err(RateLimited {
                wait_s: 0.0,
                reason: "concurrency",
            });
        }
        if self.rpm > 0 && self.entries.len() >= self.rpm as usize {
            let oldest = self.entries.front().map(|e| e.0).unwrap_or(t);
            return Err(RateLimited {
                wait_s: oldest + WINDOW_S - t,
                reason: "rpm",
            });
        }
        if self.tpm > 0 {
            let used = self.used_tokens();
            if used + est_tokens as u128 > self.tpm as u128 {
                // 单条宽限：空桶且单请求估值超 tpm 时放行；非空桶仍返回
                // wait_s 等待排空。
                if !(est_tokens > self.tpm as u64 && used == 0) {
                    return Err(RateLimited {
                        wait_s: self.tpm_wait(est_tokens, t),
                        reason: "tpm",
                    });
                }
            }
        }
        let id = self.next_id;
        self.next_id = self.next_id.wrapping_add(1);
        let lease = Lease {
            provider: self.provider.clone(),
            account: self.account.clone(),
            est_tokens,
            recorded: false,
            id,
        };
        self.entries.push_back((t, Some(lease.clone()), est_tokens, false));
        self.in_flight += 1;
        Ok(lease)
    }

    /// 完成回写：est→actual 修正 + 释放一个 in-flight（幂等，默认时钟）。
    pub fn record(&mut self, lease: &mut Lease, actual_tokens: u64) {
        self.record_at(lease, actual_tokens, None);
    }

    /// 完成回写（显式 `now` 覆盖注入时钟）。
    pub fn record_at(&mut self, lease: &mut Lease, actual_tokens: u64, now: Option<f64>) {
        let t = self.resolve_now(now);
        if lease.recorded {
            return;
        }
        lease.recorded = true;
        let actual = actual_tokens;
        let found_idx: Option<usize> = self.entries.iter().position(|e| {
            e.1.as_ref().map(|l| l.id == lease.id).unwrap_or(false)
        });
        match found_idx {
            Some(idx) if self.entries[idx].0 <= t - WINDOW_S => {
                // 慢请求（>WINDOW_S）的条目已滑出窗口（本会随即被 purge）：把锚点
                // 移到完成时刻，actual tokens 计入完成后的窗口。
                self.entries.remove(idx);
                self.entries
                    .push_back((t, Some(lease.clone()), actual, true));
            }
            Some(idx) => {
                self.entries[idx].2 = actual;
                self.entries[idx].3 = true;
            }
            None => {
                // 条目已被 purge 清掉（慢请求在途期间有其它准入触发 purge）：
                // 补回一条以完成时刻为锚点的 done 条目，actual tokens 仍入账。
                self.entries
                    .push_back((t, Some(lease.clone()), actual, true));
            }
        }
        self.in_flight = self.in_flight.saturating_sub(1);
        self.purge(t);
    }

    /// reload 合并：过 60s 窗的条目衰减丢弃；部分窗口保留请求计数。
    ///
    /// token 计数重载后不可信——一律降级为 0；in-flight 不恢复；
    /// limits 仅对 data 中出现的键原地更新，缺键保留现值。
    pub fn decay_from_persisted(&mut self, data: &Value, now: f64) {
        self.decay_from_persisted_offset(data, now, 0.0);
    }

    /// `decay_from_persisted` 带墙钟→内部时钟偏移（load() 路径用）。
    pub(crate) fn decay_from_persisted_offset(&mut self, data: &Value, now: f64, offset: f64) {
        if let Some(obj) = data.as_object() {
            if obj.contains_key("rpm") {
                self.rpm = value_as_u32(&obj["rpm"]);
            }
            if obj.contains_key("tpm") {
                self.tpm = value_as_u32(&obj["tpm"]);
            }
            if obj.contains_key("concurrency") {
                self.concurrency = value_as_u32(&obj["concurrency"]);
            }
        }
        let cutoff = now - WINDOW_S;
        let mut kept: Vec<f64> = Vec::new();
        if let Some(entries) = data.get("entries").and_then(|v| v.as_array()) {
            for e in entries {
                let Some(arr) = e.as_array() else { continue };
                if arr.len() < 2 {
                    continue;
                }
                let Some(ts_raw) = value_as_f64(&arr[0]) else {
                    continue;
                };
                let ts = ts_raw - offset;
                // e[1]（tokens）刻意不用：重载后 tokens 不可信 → 降级为 0
                if ts > cutoff {
                    kept.push(ts);
                }
            }
        }
        self.entries.clear();
        self.in_flight = 0;
        for ts in kept {
            self.entries.push_back((ts, None, 0, true));
        }
    }
}

/// 桶注册表 + 冷却注册表 + 状态持久化（状态文件 I/O 只发生在这里）。
pub struct LimitManager {
    buckets: Mutex<HashMap<(String, String), Arc<Mutex<Bucket>>>>,
    cooldowns: Mutex<HashMap<String, f64>>,
    state_path: PathBuf,
    clock: Clock,
    wall: WallClock,
    /// persist() 节流时钟（Python 用 `time.monotonic`，与窗口时钟独立）。
    throttle: Clock,
    last_persist: Mutex<Option<f64>>,
}

impl LimitManager {
    /// 构造并执行 `load()`。`state_path = None` → `GATEWAY_LIMITS_STATE` 否则默认路径。
    pub fn new(state_path: Option<PathBuf>) -> Self {
        Self::with_clocks(state_path, monotonic_clock(), wall_clock(), monotonic_clock())
    }

    /// 构造但不执行 `load()`（main 显式 `load()`；避免构造/显式 load 双读）。
    pub fn new_deferred(state_path: Option<PathBuf>) -> Self {
        Self {
            buckets: Mutex::new(HashMap::new()),
            cooldowns: Mutex::new(HashMap::new()),
            state_path: resolve_state_path(state_path),
            clock: monotonic_clock(),
            wall: wall_clock(),
            throttle: monotonic_clock(),
            last_persist: Mutex::new(None),
        }
    }

    /// 注入内部时钟（窗口/冷却）；墙钟与节流钟取默认。
    pub fn with_clock(state_path: Option<PathBuf>, clock: Clock) -> Self {
        Self::with_clocks(state_path, clock, wall_clock(), monotonic_clock())
    }

    /// 同时注入内部时钟、墙钟与节流钟（单测用）。
    pub fn with_clocks(
        state_path: Option<PathBuf>,
        clock: Clock,
        wall: WallClock,
        throttle: Clock,
    ) -> Self {
        let mgr = Self {
            buckets: Mutex::new(HashMap::new()),
            cooldowns: Mutex::new(HashMap::new()),
            state_path: resolve_state_path(state_path),
            clock,
            wall,
            throttle,
            last_persist: Mutex::new(None),
        };
        mgr.load();
        mgr
    }

    pub fn state_path(&self) -> &Path {
        &self.state_path
    }

    /// create-or-get；limits 原地更新（registry 限额变化时调一遍即生效）。
    pub fn bucket(
        &self,
        provider: &str,
        account: &str,
        rpm: u32,
        tpm: u32,
        concurrency: u32,
    ) -> Arc<Mutex<Bucket>> {
        let arc = {
            let mut buckets = lock(&self.buckets);
            let key = (provider.to_string(), account.to_string());
            let entry = buckets.entry(key).or_insert_with(|| {
                let mut b = Bucket::new(0, 0, 0);
                b.provider = provider.to_string();
                b.account = account.to_string();
                b.now_fn = self.clock.clone();
                Arc::new(Mutex::new(b))
            });
            Arc::clone(entry)
        };
        {
            let mut b = lock(&arc);
            b.rpm = rpm;
            b.tpm = tpm;
            b.concurrency = concurrency;
        }
        arc
    }

    // -- 冷却 -----------------------------------------------------------------

    pub fn cooldown(&self, provider: &str, seconds: f64) {
        let deadline = (self.clock)() + seconds;
        lock(&self.cooldowns).insert(provider.to_string(), deadline);
    }

    pub fn in_cooldown(&self, provider: &str) -> bool {
        let deadline = lock(&self.cooldowns).get(provider).copied();
        match deadline {
            Some(d) => d > (self.clock)(),
            None => false,
        }
    }

    pub fn pending_cooldown_s(&self, provider: &str) -> f64 {
        let deadline = lock(&self.cooldowns).get(provider).copied();
        match deadline {
            Some(d) => (d - (self.clock)()).max(0.0),
            None => 0.0,
        }
    }

    // -- 持久化 ----------------------------------------------------------------

    fn snapshot(&self) -> Value {
        let now = (self.clock)();
        let wall_now = (self.wall)();
        let offset = wall_now - now; // 内部时钟（单调/注入钟）→ 墙钟
        let mut buckets_map = Map::new();
        {
            let buckets = lock(&self.buckets);
            for ((provider, account), b) in buckets.iter() {
                let bg = lock(b);
                let entries: Vec<Value> = bg
                    .entries
                    .iter()
                    .map(|e| json!([e.0 + offset, e.2]))
                    .collect();
                let bobj = json!({
                    "rpm": bg.rpm,
                    "tpm": bg.tpm,
                    "concurrency": bg.concurrency,
                    "in_flight": bg.in_flight(),
                    "entries": entries,
                });
                let pentry = buckets_map
                    .entry(provider.clone())
                    .or_insert_with(|| Value::Object(Map::new()));
                if let Some(pobj) = pentry.as_object_mut() {
                    pobj.insert(account.clone(), bobj);
                }
            }
        }
        let mut cooldowns_map = Map::new();
        {
            let cds = lock(&self.cooldowns);
            for (p, d) in cds.iter() {
                if *d > now {
                    cooldowns_map.insert(p.clone(), json!(d + offset));
                }
            }
        }
        json!({
            "version": 1,
            "ts": wall_now,
            "cooldowns": cooldowns_map,
            "buckets": buckets_map,
        })
    }

    /// 节流持久化：实墙时钟 5s 内至多写一次（首次必写）。
    pub fn persist(&self) {
        let wall = (self.throttle)();
        if let Some(last) = *lock(&self.last_persist) {
            if wall - last < PERSIST_THROTTLE_S {
                return;
            }
        }
        self.flush();
    }

    /// 无条件写盘（关闭/关机路径与测试强制落盘用）：同目录 tmp + rename 原子替换。
    pub fn flush(&self) {
        let path = &self.state_path;
        if let Some(parent) = path.parent() {
            if !parent.as_os_str().is_empty() {
                let _ = fs::create_dir_all(parent);
            }
        }
        let payload = self.snapshot();
        let text = serde_json::to_string(&payload).unwrap_or_else(|_| "{}".to_string());
        let mut tmp_os = path.as_os_str().to_os_string();
        tmp_os.push(".tmp");
        let tmp = PathBuf::from(tmp_os);
        let wrote = match fs::write(&tmp, &text) {
            Ok(()) => match fs::rename(&tmp, path) {
                Ok(()) => true,
                Err(first_err) => {
                    // Windows 上 rename 覆盖已存在文件可能失败：退一步删目标再 rename。
                    let _ = fs::remove_file(path);
                    match fs::rename(&tmp, path) {
                        Ok(()) => true,
                        Err(second_err) => {
                            eprintln!(
                                "[limits] failed to persist state ({}): {first_err} / {second_err}",
                                path.display()
                            );
                            false
                        }
                    }
                }
            },
            Err(e) => {
                eprintln!("[limits] failed to persist state ({}): {e}", path.display());
                false
            }
        };
        if wrote {
            *lock(&self.last_persist) = Some((self.throttle)());
        }
    }

    /// 关闭路径：无条件 flush。
    pub fn close(&self) {
        self.flush();
    }

    /// 构造时执行：文件缺失 = 干净启动；损坏 = 干净启动 + stderr，永不 panic。
    pub fn load(&self) {
        if let Some(msg) = self.load_with_message() {
            eprintln!("{msg}");
        }
    }

    /// `load()` 的错误报告版：损坏时返回
    /// `[limits] state corrupted, starting clean ({path}): {exc}`（同时已干净启动）。
    pub fn load_with_message(&self) -> Option<String> {
        let path = &self.state_path;
        let raw = match fs::read_to_string(path) {
            Ok(r) => r,
            Err(_) => return None,
        };
        let data: Value = match serde_json::from_str::<Value>(&raw) {
            Ok(v) if v.is_object() => v,
            Ok(_) => {
                return Some(format!(
                    "[limits] state corrupted, starting clean ({}): top-level is not an object",
                    path.display()
                ));
            }
            Err(exc) => {
                return Some(format!(
                    "[limits] state corrupted, starting clean ({}): {exc}",
                    path.display()
                ));
            }
        };
        let now = (self.clock)();
        let wall_now = (self.wall)();
        let offset = wall_now - now; // 文件里的墙钟 ts → 内部时钟
        if let Some(buckets) = data.get("buckets").and_then(|v| v.as_object()) {
            for (provider, accounts) in buckets {
                let Some(accounts) = accounts.as_object() else {
                    continue;
                };
                for (account, bdata) in accounts {
                    if !bdata.is_object() {
                        continue;
                    }
                    let b = self.bucket(provider, account, 0, 0, 0);
                    let mut bg = lock(&b);
                    bg.decay_from_persisted_offset(bdata, now, offset);
                }
            }
        }
        if let Some(cooldowns) = data.get("cooldowns").and_then(|v| v.as_object()) {
            for (provider, deadline) in cooldowns {
                let Some(wall_deadline) = value_as_f64(deadline) else {
                    continue;
                };
                let d = wall_deadline - offset;
                if d > now {
                    lock(&self.cooldowns).insert(provider.clone(), d);
                }
            }
        }
        None
    }
}

fn resolve_state_path(state_path: Option<PathBuf>) -> PathBuf {
    match state_path {
        Some(p) => p,
        None => std::env::var_os("GATEWAY_LIMITS_STATE")
            .map(PathBuf::from)
            .unwrap_or_else(default_state_path),
    }
}

fn value_as_f64(v: &Value) -> Option<f64> {
    match v {
        Value::Number(n) => n.as_f64(),
        Value::String(s) => s.trim().parse::<f64>().ok(),
        _ => None,
    }
}

fn value_as_u32(v: &Value) -> u32 {
    match v {
        Value::Number(n) => {
            if let Some(u) = n.as_u64() {
                u.min(u32::MAX as u64) as u32
            } else if let Some(f) = n.as_f64() {
                if f.is_finite() && f > 0.0 {
                    f as u32
                } else {
                    0
                }
            } else {
                0
            }
        }
        Value::String(s) => {
            let t = s.trim();
            if let Ok(u) = t.parse::<u32>() {
                u
            } else if let Ok(f) = t.parse::<f64>() {
                if f.is_finite() && f > 0.0 {
                    f as u32
                } else {
                    0
                }
            } else {
                0
            }
        }
        Value::Bool(b) => {
            if *b {
                1
            } else {
                0
            }
        }
        _ => 0,
    }
}
