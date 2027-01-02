//! 对冲（hedge）+ 自适应错峰（P1.4 T4）：对齐 `gateway/gateway.py` 的
//! `_hedge_cfg` / `_recent_p50_ms` / `_hedge_plan` / `_hedge_post_json` /
//! `_hedge_open_stream`。
//!
//! - `hedge_cfg`：`retry.hedge={n,delay_ms}`；`n<2` 关闭 → `(0, 0.0)`。
//! - `hedge_plan`：`(n, delay_s, parallel_cap)`；`parallel` 缺省 3、夹在
//!   `[2,6]`，`n=min(n,parallel)`；`adaptive` 时按近期 p50（0.6×p50，夹在
//!   `min_delay_ms`(150)..`max_delay_ms`(1200)）错峰，近期 `rate_limit` 计数
//!   `>= escalate_after`(2) 时升到 `min(parallel,3)` 路。
//! - 持续替补池：每 `delay` 秒增派一路，最多 `cap` 路在飞；首个 2xx 胜出并
//!   撤销其余；总发射数受 `max_launches` 限制；墙钟受 `max_wall_s` 限制。

use crate::retry::{AttemptItem, PolicyState};
use crate::upstream::UpstreamError;
use serde_json::Value;
use std::future::Future;
use std::time::Duration;
use tokio::task::JoinSet;
use tokio::time::Instant;

/// Python 真值语义。
fn truthy(v: &Value) -> bool {
    match v {
        Value::Null => false,
        Value::Bool(b) => *b,
        Value::Number(n) => n.as_f64().map(|x| x != 0.0).unwrap_or(true),
        Value::String(s) => !s.is_empty(),
        Value::Array(a) => !a.is_empty(),
        Value::Object(o) => !o.is_empty(),
    }
}

/// Python `int(v or 0)` 语义：假值 → 0；不能转换 → Err。
fn py_int_or_zero(v: Option<&Value>) -> Result<i64, ()> {
    match v {
        None => Ok(0),
        Some(val) if !truthy(val) => Ok(0),
        Some(Value::Bool(b)) => Ok(*b as i64),
        Some(Value::Number(n)) => n
            .as_i64()
            .or_else(|| n.as_u64().and_then(|u| i64::try_from(u).ok()))
            .or_else(|| n.as_f64().filter(|f| f.is_finite()).map(|f| f.trunc() as i64))
            .ok_or(()),
        Some(Value::String(s)) => s.trim().parse::<i64>().map_err(|_| ()),
        Some(_) => Err(()),
    }
}

/// Python `float(v or 0)` 语义（`default` 用于 `or <default>` 的假值分支）。
fn py_float_or(v: Option<&Value>, default: f64) -> Result<f64, ()> {
    match v {
        None => Ok(default),
        Some(val) if !truthy(val) => Ok(default),
        Some(Value::Bool(b)) => Ok(if *b { 1.0 } else { 0.0 }),
        Some(Value::Number(n)) => n.as_f64().filter(|f| f.is_finite()).ok_or(()),
        Some(Value::String(s)) => s.trim().parse::<f64>().ok().filter(|f| f.is_finite()).ok_or(()),
        Some(_) => Err(()),
    }
}

fn hedge_obj(cfg: &Value) -> Option<&serde_json::Map<String, Value>> {
    cfg.get("retry")
        .and_then(|r| r.get("hedge"))
        .and_then(|h| h.as_object())
}

/// 对冲重试配置：`retry.hedge={n,delay_ms}`；`n<2` 视为关闭。返回 `(n, delay_s)`。
pub fn hedge_cfg(cfg: &Value) -> (u32, f64) {
    let Some(h) = hedge_obj(cfg) else {
        return (0, 0.0);
    };
    let n = match py_int_or_zero(h.get("n")) {
        Ok(n) => n,
        Err(_) => return (0, 0.0),
    };
    let delay_ms = match py_float_or(h.get("delay_ms"), 0.0) {
        Ok(v) => v,
        Err(_) => return (0, 0.0),
    };
    if n >= 2 {
        (n.min(u32::MAX as i64) as u32, delay_ms.max(0.0) / 1000.0)
    } else {
        (0, 0.0)
    }
}

/// 近期成功调用时长的中位数（ms），取 `latency_ring` 最近 `window` 条
/// （默认 40；`window==0` 等价于全部，对齐 Python 切片 `[-0:]`）。无样本 → 0.0。
pub fn recent_p50_ms(state: &PolicyState, window: usize) -> f64 {
    let ring = state
        .latency_ring
        .lock()
        .unwrap_or_else(|e| e.into_inner());
    let skip = if window == 0 {
        0
    } else {
        ring.len().saturating_sub(window)
    };
    let mut samples: Vec<f64> = ring
        .iter()
        .skip(skip)
        .filter(|v| v.is_finite() && **v > 0.0)
        .copied()
        .collect();
    if samples.is_empty() {
        return 0.0;
    }
    samples.sort_by(|a, b| a.partial_cmp(b).unwrap_or(std::cmp::Ordering::Equal));
    samples[samples.len() / 2]
}

/// 对冲计划：`(n, delay_s, parallel_cap)`（对齐 Python `_hedge_plan`）。
///
/// `parallel = clamp(max_parallel or 3, 2..=6)`；`n = min(n, parallel)`；
/// `adaptive` → `delay_ms = p50>0 ? clamp(0.6*p50, min_delay_ms?, max_delay_ms?) : min_delay_ms?`
/// 且 `rate_limit_hits >= escalate_after(缺省 2)` → `n = min(parallel, 3)`。
pub fn hedge_plan(cfg: &Value, state: &PolicyState) -> (u32, f64, u32) {
    let Some(h) = hedge_obj(cfg) else {
        return (0, 0.0, 3);
    };
    let n = match py_int_or_zero(h.get("n")) {
        Ok(n) => n,
        Err(_) => return (0, 0.0, 3),
    };
    if n < 2 {
        return (0, 0.0, 3);
    }
    let parallel = match py_int_or_zero(h.get("max_parallel")) {
        Ok(p) if p != 0 => p.clamp(2, 6),
        _ => 3,
    };
    let n = n.min(parallel);
    let mut delay_ms = py_float_or(h.get("delay_ms"), 0.0).unwrap_or(0.0);
    if h.get("adaptive").map(truthy).unwrap_or(false) {
        let (lo, hi) = match (
            py_float_or(h.get("min_delay_ms"), 150.0),
            py_float_or(h.get("max_delay_ms"), 1200.0),
        ) {
            (Ok(lo), Ok(hi)) => (lo, hi),
            _ => (150.0, 1200.0),
        };
        let p50 = recent_p50_ms(state, 40);
        delay_ms = if p50 > 0.0 {
            (p50 * 0.6).max(lo).min(hi)
        } else {
            lo
        };
        let escalate = match py_int_or_zero(h.get("escalate_after")) {
            Ok(v) if v != 0 => v,
            _ => 2,
        };
        let hits = state.rate_limit_hits.load(std::sync::atomic::Ordering::SeqCst) as i64;
        if hits >= escalate {
            let escalated = parallel.min(3);
            return (escalated.max(0) as u32, max_zero(delay_ms) / 1000.0, parallel.max(0) as u32);
        }
    }
    (
        n.max(0) as u32,
        max_zero(delay_ms) / 1000.0,
        parallel.max(0) as u32,
    )
}

fn max_zero(v: f64) -> f64 {
    if v.is_finite() {
        v.max(0.0)
    } else {
        0.0
    }
}

/// 事件（内部调度用）。
enum RaceEvent<T> {
    Done(Option<Result<Result<AttemptItem<T>, UpstreamError>, tokio::task::JoinError>>),
    Tick,
}

/// 持续替补池核心：`cap` 路在飞上限、每 `delay_s` 增派一路、`max_launches`
/// 总发射上限（0=不限）、`max_wall_s` 墙钟上限（0=不限）。首个 2xx 胜出并
/// 撤销其余；全败返回 `(None, launches)`。
pub async fn hedge_race<T, F, Fut>(
    launch: F,
    cap: u32,
    delay_s: f64,
    max_wall_s: f64,
    max_launches: u32,
) -> (Option<AttemptItem<T>>, u32)
where
    T: Send + 'static,
    F: Fn() -> Fut + Send + Sync + 'static,
    Fut: Future<Output = Result<AttemptItem<T>, UpstreamError>> + Send + 'static,
{
    let cap = cap.max(2);
    let delay_s = max_zero(delay_s);
    let t0 = Instant::now();
    let deadline = if max_wall_s.is_finite() && max_wall_s > 0.0 {
        Some(t0 + Duration::from_secs_f64(max_wall_s))
    } else {
        None
    };
    let delay = Duration::from_secs_f64(delay_s);
    let mut set: JoinSet<Result<AttemptItem<T>, UpstreamError>> = JoinSet::new();
    let mut launches: u32 = 0;
    let mut next_at = t0;

    loop {
        if let Some(dl) = deadline {
            if Instant::now() >= dl {
                set.abort_all();
                break;
            }
        }
        while (set.len() as u32) < cap && (max_launches == 0 || launches < max_launches) {
            if let Some(dl) = deadline {
                if Instant::now() >= dl {
                    break;
                }
            }
            if !set.is_empty() && delay_s > 0.0 && Instant::now() < next_at {
                break;
            }
            set.spawn(launch());
            launches += 1;
            if delay_s > 0.0 {
                next_at = Instant::now() + delay;
                break;
            }
        }
        if set.is_empty() {
            break;
        }
        let can_launch_more =
            (set.len() as u32) < cap && (max_launches == 0 || launches < max_launches);
        let wake_launch = if can_launch_more && delay_s > 0.0 {
            Some(next_at)
        } else {
            None
        };
        let wake = match (wake_launch, deadline) {
            (Some(a), Some(b)) => Some(a.min(b)),
            (Some(a), None) => Some(a),
            (None, Some(b)) => Some(b),
            (None, None) => None,
        };
        let ev = match wake {
            Some(w) => tokio::select! {
                joined = set.join_next() => RaceEvent::Done(joined),
                _ = tokio::time::sleep_until(w) => RaceEvent::Tick,
            },
            None => RaceEvent::Done(set.join_next().await),
        };
        if let RaceEvent::Done(Some(Ok(Ok(item)))) = ev {
            if matches!(item, AttemptItem::Success { .. }) {
                set.abort_all();
                return (Some(item), launches);
            }
        }
    }
    (None, launches)
}

/// 非流式对冲（对齐 Python `_hedge_post_json`）：返回胜出的 `AttemptItem` 与发射数；
/// 全败返回 `(None, launches)`。
pub async fn hedge_post_json<T, F, Fut>(
    launch: F,
    n: u32,
    delay_s: f64,
    max_wall_s: f64,
    max_launches: u32,
) -> (Option<AttemptItem<T>>, u32)
where
    T: Send + 'static,
    F: Fn() -> Fut + Send + Sync + 'static,
    Fut: Future<Output = Result<AttemptItem<T>, UpstreamError>> + Send + 'static,
{
    hedge_race(launch, n, delay_s, max_wall_s, max_launches).await
}

/// 流式对冲（对齐 Python `_hedge_open_stream`）：首个 2xx 响应头胜出，其余撤销；
/// 返回胜出的 `AttemptItem` 与发射数。
pub async fn hedge_open_stream<T, F, Fut>(
    launch: F,
    n: u32,
    delay_s: f64,
    max_wall_s: f64,
    max_launches: u32,
) -> (Option<AttemptItem<T>>, u32)
where
    T: Send + 'static,
    F: Fn() -> Fut + Send + Sync + 'static,
    Fut: Future<Output = Result<AttemptItem<T>, UpstreamError>> + Send + 'static,
{
    hedge_race(launch, n, delay_s, max_wall_s, max_launches).await
}
