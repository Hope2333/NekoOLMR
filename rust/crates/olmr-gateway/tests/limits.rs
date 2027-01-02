//! `olmr_gateway::limits` 单测：逐条镜像 `tests/test_limits.py` 用例
//! （rpm / 窗口滑动 / tpm / record / 并发 / 冷却 / 持久化 / 损坏文件 /
//! decay / 单条宽限 / 慢请求 record 幂等 / 注入时钟 / 桶键隔离）。
//!
//! 全部使用临时目录状态文件（pid + 计数器唯一名），不写真实 `$HOME`。

use olmr_gateway::limits::{
    Bucket, Clock, LimitManager, PERSIST_THROTTLE_S, WINDOW_S,
};
use serde_json::{json, Value};
use std::fs;
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicU64, Ordering};
use std::sync::{Arc, Mutex};
use std::time::{SystemTime, UNIX_EPOCH};

/// 可推进的假时钟（now_fn 注入用）。
#[derive(Clone)]
struct FakeClock {
    now: Arc<Mutex<f64>>,
}

impl FakeClock {
    fn new(t: f64) -> Self {
        Self {
            now: Arc::new(Mutex::new(t)),
        }
    }

    fn advance(&self, dt: f64) {
        *self.now.lock().unwrap() += dt;
    }

    fn clock(&self) -> Clock {
        let now = Arc::clone(&self.now);
        Arc::new(move || *now.lock().unwrap())
    }
}

/// 每个测试独有的临时状态文件路径（Drop 时清理 .json 与 .json.tmp）。
struct TempPath {
    path: PathBuf,
}

impl TempPath {
    fn new(tag: &str) -> Self {
        static COUNTER: AtomicU64 = AtomicU64::new(0);
        let n = COUNTER.fetch_add(1, Ordering::SeqCst);
        let mut p = std::env::temp_dir();
        p.push(format!(
            "olmr-limits-test-{}-{}-{}.json",
            std::process::id(),
            tag,
            n
        ));
        let _ = fs::remove_file(&p);
        TempPath { path: p }
    }

    fn path(&self) -> &Path {
        &self.path
    }
}

impl Drop for TempPath {
    fn drop(&mut self) {
        let _ = fs::remove_file(&self.path);
        let mut tmp = self.path.as_os_str().to_os_string();
        tmp.push(".tmp");
        let _ = fs::remove_file(PathBuf::from(tmp));
    }
}

fn read_json(path: &Path) -> Value {
    serde_json::from_str(&fs::read_to_string(path).unwrap()).unwrap()
}

// 1. rpm ------------------------------------------------------------------------

#[test]
fn test_rpm_60_in_window_ok_61st_blocked() {
    let mut b = Bucket::new(60, 0, 0);
    for _ in 0..60 {
        b.try_acquire_at(0, Some(0.0)).unwrap();
    }
    let e = b.try_acquire_at(0, Some(0.0)).unwrap_err();
    assert_eq!(e.reason, "rpm");
    assert!(e.wait_s > 0.0);
}

// 2. 窗口滑动 -------------------------------------------------------------------

#[test]
fn test_window_slide_decays_old_requests() {
    let mut b = Bucket::new(2, 0, 0);
    b.try_acquire_at(0, Some(0.0)).unwrap();
    b.try_acquire_at(0, Some(5.0)).unwrap();
    assert!(b.try_acquire_at(0, Some(59.0)).is_err()); // 窗口 (-1, 59]：两条都在
    b.try_acquire_at(0, Some(60.5)).unwrap(); // ts=0 衰减出窗，剩 1 条 → 可准入
    assert!(b.try_acquire_at(0, Some(60.5)).is_err()); // 刚准的 1 条 + ts=5 → 满
}

// 3. tpm 边界 --------------------------------------------------------------------

#[test]
fn test_tpm_boundary_61st_over_limit() {
    let mut b = Bucket::new(0, 6000, 0);
    for _ in 0..60 {
        b.try_acquire_at(100, Some(0.0)).unwrap(); // 60×100 = 6000，恰 = 限额
    }
    let e = b.try_acquire_at(100, Some(0.0)).unwrap_err();
    assert_eq!(e.reason, "tpm");
    assert!(e.wait_s > 0.0);
}

// 4. record est→actual ------------------------------------------------------------

#[test]
fn test_record_corrects_est_to_actual() {
    let mut b = Bucket::new(0, 105, 0);
    let mut l1 = b.try_acquire_at(100, Some(0.0)).unwrap();
    b.record_at(&mut l1, 5, Some(0.0)); // est 100 → actual 5
    let mut l2 = b.try_acquire_at(100, Some(0.0)).unwrap(); // 5 + 100 = 105 恰 = 限额
    assert_eq!(b.in_flight(), 1);
    b.record_at(&mut l2, 0, Some(0.0));
    assert_eq!(b.in_flight(), 0);
}

// 5. concurrency ------------------------------------------------------------------

#[test]
fn test_concurrency_cap_blocks_fourth() {
    let mut b = Bucket::new(0, 0, 3);
    let mut l1 = b.try_acquire_at(0, Some(0.0)).unwrap();
    b.try_acquire_at(0, Some(0.0)).unwrap();
    b.try_acquire_at(0, Some(0.0)).unwrap();
    assert_eq!(b.in_flight(), 3);
    let e = b.try_acquire_at(0, Some(0.0)).unwrap_err();
    assert_eq!(e.wait_s, 0.0);
    assert_eq!(e.reason, "concurrency");
    b.record_at(&mut l1, 0, Some(0.0));
    assert_eq!(b.in_flight(), 2);
    b.try_acquire_at(0, Some(0.0)).unwrap(); // 第 4 个通过
    assert_eq!(b.in_flight(), 3);
}

// 6. 无限额 -----------------------------------------------------------------------

#[test]
fn test_unlimited_never_raises() {
    let mut b = Bucket::new(0, 0, 0);
    for _ in 0..500 {
        b.try_acquire_at(1_000_000_000, Some(0.0)).unwrap();
    }
    assert_eq!(b.in_flight(), 500);
}

// 7. 冷却 --------------------------------------------------------------------------

#[test]
fn test_cooldown() {
    let tmp = TempPath::new("cooldown");
    let clock = FakeClock::new(0.0);
    let mgr = LimitManager::with_clock(Some(tmp.path().to_path_buf()), clock.clock());
    assert!(!mgr.in_cooldown("p"));
    assert_eq!(mgr.pending_cooldown_s("p"), 0.0);
    mgr.cooldown("p", 30.0);
    assert!(mgr.in_cooldown("p"));
    let p = mgr.pending_cooldown_s("p");
    assert!(p > 0.0 && p <= 30.0);
    clock.advance(29.0);
    assert!(mgr.in_cooldown("p"));
    let p = mgr.pending_cooldown_s("p");
    assert!(p > 0.0 && p < 30.0);
    clock.advance(1.5); // t=30.5 → 冷却过期
    assert!(!mgr.in_cooldown("p"));
    assert_eq!(mgr.pending_cooldown_s("p"), 0.0);
}

// 8. 持久化 round-trip ---------------------------------------------------------------

#[test]
fn test_persist_load_roundtrip() {
    let state = TempPath::new("roundtrip");
    std::env::set_var("GATEWAY_LIMITS_STATE", state.path());
    let clock = FakeClock::new(1000.0);
    let mgr = LimitManager::with_clock(None, clock.clock()); // state_path=None → env
    assert_eq!(mgr.state_path(), state.path());
    let b = mgr.bucket("prov", "acct", 100, 0, 0);
    for _ in 0..5 {
        b.lock().unwrap().try_acquire_at(0, Some(1000.0)).unwrap();
    }
    let b2 = mgr.bucket("prov", "", 0, 100, 0);
    b2.lock()
        .unwrap()
        .try_acquire_at(50, Some(1000.0))
        .unwrap();
    mgr.flush(); // persist() 有 5s 节流，强制落盘用 flush()
    let payload = read_json(state.path());
    assert_eq!(
        payload["buckets"]["prov"]["acct"]["entries"]
            .as_array()
            .unwrap()
            .len(),
        5
    );

    // 重建：构造即 load()。rpm 计数保留（5 + 95 = 100 满），tokens 降级为 0
    let mgr_a = LimitManager::with_clock(None, FakeClock::new(1000.0).clock());
    let ba = mgr_a.bucket("prov", "acct", 100, 0, 0);
    for _ in 0..95 {
        ba.lock()
            .unwrap()
            .try_acquire_at(0, Some(1000.0))
            .unwrap();
    }
    assert!(ba.lock().unwrap().try_acquire_at(0, Some(1000.0)).is_err());
    let ta = mgr_a.bucket("prov", "", 0, 100, 0);
    // 0+100 ≤ 100（若 tokens 未降级 50+100 超限会 Err）
    ta.lock()
        .unwrap()
        .try_acquire_at(100, Some(1000.0))
        .unwrap();
}

#[test]
fn test_corrupt_state_starts_clean() {
    let state = TempPath::new("corrupt");
    fs::write(state.path(), "{not json").unwrap();
    // 显式路径：env 回退由 roundtrip 用例覆盖（避免并行测试竞争进程环境变量）
    let mgr = LimitManager::with_clock(Some(state.path().to_path_buf()), FakeClock::new(0.0).clock()); // 损坏：干净启动，永不 panic
    let msg = mgr
        .load_with_message()
        .expect("corrupt state must report a message");
    assert!(msg.starts_with(&format!(
        "[limits] state corrupted, starting clean ({}): ",
        state.path().display()
    )));
    assert!(msg.contains("clean"));
    let b = mgr.bucket("p", "", 100, 0, 0);
    for _ in 0..100 {
        // 干净启动：额度全满可用
        b.lock().unwrap().try_acquire_at(0, Some(0.0)).unwrap();
    }
    assert!(b.lock().unwrap().try_acquire_at(0, Some(0.0)).is_err());
}

// 9. decay_from_persisted -----------------------------------------------------------

#[test]
fn test_decay_expired_and_partial_window() {
    let mut b = Bucket::new(100, 0, 0);
    b.decay_from_persisted(&json!({"entries": [[0.0, 50], [10.0, 30]]}), 71.0);
    // 窗口 (11, 71]：两条都过期 → 请求数 0
    for _ in 0..100 {
        b.try_acquire_at(0, Some(71.0)).unwrap();
    }
    assert_eq!(
        b.try_acquire_at(0, Some(71.0)).unwrap_err().reason,
        "rpm"
    );

    let mut c = Bucket::new(100, 0, 0);
    c.decay_from_persisted(&json!({"entries": [[0.0, 50], [20.0, 30]]}), 70.0);
    // 窗口 (10, 70]：ts=20 保留 → 请求数 1（tokens 降级 0）
    for _ in 0..99 {
        c.try_acquire_at(0, Some(70.0)).unwrap();
    }
    assert!(c.try_acquire_at(0, Some(70.0)).is_err());

    // limits 由 data 原地恢复；in-flight 不恢复（在途请求不跨重启）
    let mut d = Bucket::new(0, 0, 0);
    d.decay_from_persisted(&json!({"rpm": 7, "in_flight": 3, "entries": [[20.0, 5]]}), 70.0);
    assert_eq!(d.rpm(), 7);
    assert_eq!(d.in_flight(), 0);
    for _ in 0..6 {
        // 1 + 6 = 7 满
        d.try_acquire_at(0, Some(70.0)).unwrap();
    }
    assert_eq!(
        d.try_acquire_at(0, Some(70.0)).unwrap_err().reason,
        "rpm"
    );
}

// 10. P2-3：est > tpm 单条宽限 -------------------------------------------------------

#[test]
fn test_over_tpm_single_request_grace() {
    let mut b = Bucket::new(0, 100, 0);
    let mut lease = b.try_acquire_at(200, Some(0.0)).unwrap(); // 空桶 + est>tpm → 放行
    assert_eq!(b.in_flight(), 1);
    b.record_at(&mut lease, 200, Some(0.0));
    // 窗口内已有 200 > tpm：再来一条 est>tpm 须等待（不是永久 429）
    let e = b.try_acquire_at(200, Some(1.0)).unwrap_err();
    assert_eq!(e.reason, "tpm");
    assert!(e.wait_s > 0.0);
    // 等满窗口排空后可再次走宽限
    let mut lease2 = b.try_acquire_at(200, Some(61.0)).unwrap();
    assert_eq!(b.in_flight(), 1);
    b.record_at(&mut lease2, 0, Some(61.0));
}

#[test]
fn test_over_tpm_grace_not_applied_to_nonempty_bucket() {
    let mut b = Bucket::new(0, 100, 0);
    b.try_acquire_at(50, Some(0.0)).unwrap(); // 桶非空（50 tokens）
    let e = b.try_acquire_at(200, Some(0.0)).unwrap_err(); // est>tpm 但桶非空 → 等待
    assert_eq!(e.reason, "tpm");
    assert!(e.wait_s > 0.0);
    b.try_acquire_at(200, Some(60.5)).unwrap(); // ts=0 出窗 → 桶空 → 宽限放行
}

// 11. P2-3：慢请求 record 不丢 actual ------------------------------------------------

#[test]
fn test_slow_request_record_after_purge_keeps_actual() {
    let mut b = Bucket::new(0, 1000, 0);
    let mut lease = b.try_acquire_at(100, Some(0.0)).unwrap();
    // 其它请求在 t=70 触发 purge：慢请求条目（done=false）已被清掉
    b.try_acquire_at(10, Some(70.0)).unwrap();
    b.record_at(&mut lease, 1500, Some(70.0)); // 找不到 lease → 补回 actual 记录
    assert_eq!(b.in_flight(), 1); // 只剩 t=70 那条
    let e = b.try_acquire_at(100, Some(70.0)).unwrap_err(); // 10 + 1500 > 1000 → tpm 生效
    assert_eq!(e.reason, "tpm");
    assert!(e.wait_s > 0.0);
}

#[test]
fn test_slow_request_record_without_purge_keeps_actual() {
    let mut b = Bucket::new(0, 1000, 0);
    let mut lease = b.try_acquire_at(100, Some(0.0)).unwrap();
    b.record_at(&mut lease, 1500, Some(70.0)); // 无其它准入触发 purge，但条目已滑出窗口
    let e = b.try_acquire_at(100, Some(70.0)).unwrap_err();
    assert_eq!(e.reason, "tpm");
    // 锚点移到完成时刻 ts=70：等待恰为 70+60-70=60s（若锚点仍在 0 则条目已被 purge）
    assert_eq!(e.wait_s, WINDOW_S);
}

#[test]
fn test_slow_request_record_idempotent() {
    let mut b = Bucket::new(0, 1000, 0);
    let mut lease = b.try_acquire_at(100, Some(0.0)).unwrap();
    b.record_at(&mut lease, 500, Some(70.0));
    b.record_at(&mut lease, 9999, Some(80.0)); // 幂等：第二次不覆写
    // actual 500 入账：500 + 500 <= 1000 → 可准入；若被 9999 覆盖则拒绝
    b.try_acquire_at(500, Some(70.0)).unwrap();
}

// 12. 时钟注入 / 单调时钟 -------------------------------------------------------------

#[test]
fn test_bucket_uses_injected_clock() {
    let clock = FakeClock::new(500.0);
    let mut b = Bucket::new(0, 100, 0);
    b.set_clock(clock.clock());
    b.try_acquire(50).unwrap();
    let e = b.try_acquire(60).unwrap_err();
    assert_eq!(e.reason, "tpm");
    assert!((e.wait_s - WINDOW_S).abs() < 1e-9);
    clock.advance(WINDOW_S);
    b.try_acquire(60).unwrap(); // 无需真实等待
}

#[test]
fn test_cooldown_persist_roundtrip_wall_clock() {
    let state = TempPath::new("cd-persist");
    let clock = FakeClock::new(1000.0);
    let mgr = LimitManager::with_clock(Some(state.path().to_path_buf()), clock.clock());
    mgr.cooldown("p", 30.0);
    mgr.flush();
    let payload = read_json(state.path());
    let stored = payload["cooldowns"]["p"].as_f64().unwrap();
    let wall_now = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .unwrap()
        .as_secs_f64();
    assert!((stored - (wall_now + 30.0)).abs() < 5.0); // 文件里是墙钟
    let c2 = FakeClock::new(1000.0);
    let mgr2 = LimitManager::with_clock(Some(state.path().to_path_buf()), c2.clock());
    assert!(mgr2.in_cooldown("p"));
    let pending = mgr2.pending_cooldown_s("p");
    assert!(pending > 20.0 && pending <= 30.0 + 1e-3);
    c2.advance(31.0); // 推进注入钟：无需真实等待
    assert!(!mgr2.in_cooldown("p"));
}

// 13. 桶键隔离 + 限额原地更新 ---------------------------------------------------------

#[test]
fn test_bucket_key_isolation_and_limit_update() {
    let tmp = TempPath::new("iso");
    let mgr = LimitManager::with_clock(Some(tmp.path().to_path_buf()), FakeClock::new(0.0).clock());
    let ba = mgr.bucket("prov", "a", 1, 0, 0);
    let bb = mgr.bucket("prov", "b", 1, 0, 0);
    assert!(!Arc::ptr_eq(&ba, &bb));
    ba.lock().unwrap().try_acquire_at(0, Some(0.0)).unwrap();
    assert!(ba.lock().unwrap().try_acquire_at(0, Some(0.0)).is_err());
    // 另一 account 桶独立计数，不受影响
    bb.lock().unwrap().try_acquire_at(0, Some(0.0)).unwrap();
    assert!(bb.lock().unwrap().try_acquire_at(0, Some(0.0)).is_err());
    // limits 原地更新：同一 key 返回同一桶对象
    let ba2 = mgr.bucket("prov", "a", 2, 0, 0);
    assert!(Arc::ptr_eq(&ba, &ba2));
    ba2.lock().unwrap().try_acquire_at(0, Some(0.0)).unwrap();
}

// 14. persist 5s 节流 ----------------------------------------------------------------

#[test]
fn test_persist_throttle_5s() {
    let tmp = TempPath::new("throttle");
    let clock = FakeClock::new(0.0);
    let throttle = FakeClock::new(0.0);
    let wall = FakeClock::new(1_000_000.0);
    let mgr = LimitManager::with_clocks(
        Some(tmp.path().to_path_buf()),
        clock.clock(),
        wall.clock(),
        throttle.clock(),
    );
    let b = mgr.bucket("p", "", 100, 0, 0);
    b.lock().unwrap().try_acquire_at(0, Some(0.0)).unwrap();
    mgr.persist(); // 首次必写
    assert!(tmp.path().exists());
    fs::write(tmp.path(), "SENTINEL").unwrap(); // 哨兵：检测是否被重写
    throttle.advance(PERSIST_THROTTLE_S - 2.0);
    b.lock().unwrap().try_acquire_at(0, Some(0.0)).unwrap();
    mgr.persist(); // 3s < 5s → 节流，不写
    assert_eq!(fs::read_to_string(tmp.path()).unwrap(), "SENTINEL");
    throttle.advance(2.0); // 累计 5s → 允许写
    mgr.persist();
    let payload = read_json(tmp.path());
    assert_eq!(
        payload["buckets"]["p"][""]["entries"]
            .as_array()
            .unwrap()
            .len(),
        2
    );
}
