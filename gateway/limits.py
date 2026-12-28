"""gateway.limits — provider/account 级 tpm/rpm/并发三维滑动窗口桶 + 冷却（todo 7）。

纯 stdlib 模块：不 import 任何 web 框架或 HTTP 客户端库，不 import 任何
gateway.* 模块，import 时无 I/O（状态文件只在 LimitManager.load/persist/flush/close
里读写）。接入上游调用点（路由前 acquire、成功后 record）在 todo 9，本
模块不触碰 gateway/gateway.py。

语义约定
--------
- 窗口：半开滑动 60s 窗口 (now-60, now]。purge 丢弃 ts <= now-60 的条目，
  因此 RateLimited.wait_s 严格可行——等待恰好 wait_s 后最早那条条目已出窗。
- limit 0 = 不限。try_acquire 检查顺序：concurrency（硬顶，wait_s=0.0）
  → rpm → tpm。
- tpm 单条宽限：窗口内已计 token 为 0（空桶）且单请求 est_tokens > tpm
  时直接放行该条，不再返回 RateLimited(wait_s=60) 造成该请求永久 429；
  非空桶时仍等待窗口排空后再走该宽限。宽限条目照常计入窗口（est→actual）。
- 并发：in-flight = 已 acquire 未 record；record() 释放一个。in-flight
  不随重启恢复（在途请求不跨重启）。
- est→actual 修正：record(lease, actual) 把该条目 tokens 覆写为 actual，
  tpm 按 actual 计。慢请求（>WINDOW_S）的条目可能已被 _purge 清掉：record
  找不到 lease 时补回一条以完成时刻为锚点的 done 条目；条目仍在但已滑出
  窗口时把锚点移到完成时刻——两种情况下 actual tokens 都计入完成后的窗口。
- 时钟：窗口/冷却使用可注入时钟（Bucket 默认 time.monotonic，LimitManager
  默认同为 time.monotonic），对外 wait_s 语义不变，不受墙钟回拨影响。
- 持久化：状态为 JSON（时间戳以墙钟写出，load 时换算回内部时钟）。
  persist() 节流——实墙时钟 5s 内至多写一次；flush()/close() 必写。load()
  在构造时执行：文件缺失 = 干净启动；文件损坏 = 干净启动 + stderr 日志，
  永不 raise。
- 重启降级（计划 §2.4 不变量 4）：load() 恢复的条目 token 计数不可信，
  一律降为 0——只保留请求数（rpm 有效），不放大 tpm 额度。
"""

from __future__ import annotations

import json
import os
import sys
import time
from collections import deque
from pathlib import Path
from typing import Any, Callable

WINDOW_S = 60.0
PERSIST_THROTTLE_S = 5.0
_DEFAULT_STATE_PATH = str(Path.home() / ".local/share/neko-olmr/gateway/limits.json")


class RateLimited(Exception):
    """准入失败：wait_s 秒后可再尝试（reason="concurrency" 时 wait_s=0.0）。"""

    def __init__(self, wait_s: float, reason: str):
        self.wait_s = wait_s
        self.reason = reason
        super().__init__(f"rate limited ({reason}): wait {wait_s:.3f}s")


class Lease:
    """一次请求的准入凭据；完成后须经 Bucket.record() 回写 actual tokens。"""

    def __init__(self, provider: str, account: str, est_tokens: int):
        self.provider = provider
        self.account = account
        self.est_tokens = est_tokens
        self._recorded = False


class Bucket:
    """sliding 60s window per (provider, account): rpm + tpm + concurrency cap. limit 0 = unlimited."""

    def __init__(self, rpm: int = 0, tpm: int = 0, concurrency: int = 0):
        self.rpm = int(rpm)
        self.tpm = int(tpm)
        self.concurrency = int(concurrency)
        # 条目形态 [ts, lease, tokens, done]；lease 可为 None（reload 降级条目）
        self._entries: deque[list[Any]] = deque()
        self._in_flight = 0
        self._now_fn: Callable[[], float] = time.monotonic
        self._provider = ""
        self._account = ""

    # -- 内部 -----------------------------------------------------------------

    def _resolve_now(self, now: float | None) -> float:
        return self._now_fn() if now is None else float(now)

    def _purge(self, now: float) -> None:
        cutoff = now - WINDOW_S
        entries = self._entries
        while entries and entries[0][0] <= cutoff:
            entries.popleft()

    def _tpm_wait(self, est_tokens: int, t: float) -> float:
        if est_tokens > self.tpm:
            return WINDOW_S  # 空窗也放不下：等满一个窗口
        running = sum(e[2] for e in self._entries)
        for ts, _lease, tok, _done in self._entries:
            running -= tok
            if running + est_tokens <= self.tpm:
                return ts + WINDOW_S - t  # 该条目恰好于 ts+60 出窗，严格可行
        return WINDOW_S  # est_tokens <= tpm 时不可达（全清后必满足）

    # -- 对外 -----------------------------------------------------------------

    def try_acquire(self, est_tokens: int = 0, *, now: float | None = None) -> Lease | RateLimited:
        """准入。成功返回 Lease；额度/并发不足抛 RateLimited。"""
        t = self._resolve_now(now)
        self._purge(t)
        if self.concurrency > 0 and self._in_flight >= self.concurrency:
            raise RateLimited(0.0, "concurrency")
        if self.rpm > 0 and len(self._entries) >= self.rpm:
            oldest = self._entries[0][0]
            raise RateLimited(oldest + WINDOW_S - t, "rpm")
        if self.tpm > 0:
            used = sum(e[2] for e in self._entries)
            if used + est_tokens > self.tpm:
                # 单条宽限：空桶且单请求估值超 tpm 时放行（否则每轮都等满窗口
                # 返回 429，该请求永久不可达）。非空桶仍返回 wait_s 等待排空。
                if not (est_tokens > self.tpm and used == 0):
                    raise RateLimited(self._tpm_wait(est_tokens, t), "tpm")
        lease = Lease(self._provider, self._account, est_tokens)
        self._entries.append([t, lease, int(est_tokens), False])
        self._in_flight += 1
        return lease

    async def aquire(self, est_tokens: int = 0, *, now: float | None = None) -> Lease | RateLimited:
        """try_acquire 的薄 async 包装（todo 9 调用点可直接 await）。"""
        return self.try_acquire(est_tokens=est_tokens, now=now)

    def record(self, lease: Lease, actual_tokens: int, *, now: float | None = None) -> None:
        """完成回写：est→actual 修正 + 释放一个 in-flight（幂等）。"""
        t = self._resolve_now(now)
        if lease._recorded:
            return
        lease._recorded = True
        actual = int(actual_tokens)
        entries = self._entries
        found_idx: int | None = None
        for i, e in enumerate(entries):
            if e[1] is lease:
                found_idx = i
                break
        if found_idx is not None and entries[found_idx][0] <= t - WINDOW_S:
            # 慢请求（>WINDOW_S）的条目已滑出窗口（本会随即被 purge）：把锚点
            # 移到完成时刻，actual tokens 计入完成后的窗口。
            del entries[found_idx]
            entries.append([t, lease, actual, True])
        elif found_idx is not None:
            entries[found_idx][2] = actual
            entries[found_idx][3] = True
        else:
            # 条目已被 _purge 清掉（慢请求在途期间有其它准入触发 purge）：
            # 补回一条以完成时刻为锚点的 done 条目，actual tokens 仍入账。
            entries.append([t, lease, actual, True])
        self._in_flight = max(self._in_flight - 1, 0)
        self._purge(t)

    def in_flight(self) -> int:
        return self._in_flight

    def decay_from_persisted(self, data: dict, *, now: float, offset: float = 0.0) -> None:
        """reload 合并：过 60s 窗的条目衰减丢弃；部分窗口保留请求计数。

        token 计数重载后不可信——一律降级为 0（只计请求数，不放大 tpm 额度）；
        in-flight 不恢复（在途请求不跨重启）；limits 仅对 data 中出现的键原地更新，
        缺键保留现值（load() 路径上桶为新建，现值即 0，行为不变）。
        offset = 持久化墙钟 ts − 内部 now 时钟，用于把文件里的墙钟 ts 换算回内部时钟。
        """
        if "rpm" in data:
            self.rpm = int(data.get("rpm") or 0)
        if "tpm" in data:
            self.tpm = int(data.get("tpm") or 0)
        if "concurrency" in data:
            self.concurrency = int(data.get("concurrency") or 0)
        cutoff = now - WINDOW_S
        kept: list[float] = []
        for e in data.get("entries") or []:
            if not isinstance(e, (list, tuple)) or len(e) < 2:
                continue
            try:
                ts = float(e[0]) - offset
            except (TypeError, ValueError):
                continue
            # e[1]（tokens）刻意不用：重载后 tokens 不可信 → 降级为 0
            if ts > cutoff:
                kept.append(ts)
        self._entries.clear()
        self._in_flight = 0
        for ts in kept:
            self._entries.append([ts, None, 0, True])


class LimitManager:
    """桶注册表 + 冷却注册表 + 状态持久化（状态文件 I/O 只发生在这里）。"""

    def __init__(self, state_path: str | None = None, *, now_fn: Callable[[], float] = time.monotonic):
        self._now_fn = now_fn
        self._buckets: dict[tuple[str, str], Bucket] = {}
        self._cooldowns: dict[str, float] = {}
        if state_path is None:
            state_path = os.environ.get("GATEWAY_LIMITS_STATE", _DEFAULT_STATE_PATH)
        self._state_path: str = state_path
        self._last_write_wall: float | None = None
        self.load()

    def state_path(self) -> str:
        return self._state_path

    def bucket(
        self,
        provider: str,
        account: str = "",
        rpm: int = 0,
        tpm: int = 0,
        concurrency: int = 0,
    ) -> Bucket:
        """create-or-get；limits 原地更新（registry 限额变化时调一遍即生效）。"""
        key = (provider, account)
        b = self._buckets.get(key)
        if b is None:
            b = Bucket()
            b._provider = provider
            b._account = account
            b._now_fn = self._now_fn
            self._buckets[key] = b
        b.rpm = int(rpm)
        b.tpm = int(tpm)
        b.concurrency = int(concurrency)
        return b

    # -- 冷却 -----------------------------------------------------------------

    def cooldown(self, provider: str, seconds: float) -> None:
        self._cooldowns[provider] = self._now_fn() + float(seconds)

    def in_cooldown(self, provider: str) -> bool:
        deadline = self._cooldowns.get(provider)
        return deadline is not None and deadline > self._now_fn()

    def pending_cooldown_s(self, provider: str) -> float:
        deadline = self._cooldowns.get(provider)
        if deadline is None:
            return 0.0
        return max(deadline - self._now_fn(), 0.0)

    # -- 持久化 ----------------------------------------------------------------

    def _snapshot(self) -> dict[str, Any]:
        now = self._now_fn()
        wall_now = time.time()
        offset = wall_now - now  # 内部时钟（单调/注入钟）→ 墙钟，持久化可跨进程读
        buckets: dict[str, dict[str, dict[str, Any]]] = {}
        for (provider, account), b in self._buckets.items():
            buckets.setdefault(provider, {})[account] = {
                "rpm": b.rpm,
                "tpm": b.tpm,
                "concurrency": b.concurrency,
                "in_flight": b.in_flight(),
                "entries": [[e[0] + offset, e[2]] for e in b._entries],
            }
        return {
            "version": 1,
            "ts": wall_now,
            "cooldowns": {p: d + offset for p, d in self._cooldowns.items() if d > now},
            "buckets": buckets,
        }

    def persist(self) -> None:
        """节流持久化：实墙时钟 5s 内至多写一次（首次必写）。"""
        wall = time.monotonic()
        if self._last_write_wall is not None and wall - self._last_write_wall < PERSIST_THROTTLE_S:
            return
        self.flush()

    def flush(self) -> None:
        """无条件写盘（关闭/关机路径与测试强制落盘用）。"""
        path = Path(self._state_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(path.name + ".tmp")
        tmp.write_text(json.dumps(self._snapshot()), encoding="utf-8")
        os.replace(tmp, path)
        self._last_write_wall = time.monotonic()

    def close(self) -> None:
        self.flush()

    def load(self) -> None:
        """构造时执行：文件缺失 = 干净启动；损坏 = 干净启动 + stderr，永不 raise。"""
        path = Path(self._state_path)
        try:
            raw = path.read_text(encoding="utf-8")
        except OSError:
            return
        try:
            data = json.loads(raw)
            if not isinstance(data, dict):
                raise ValueError("top-level is not an object")
        except ValueError as exc:
            print(f"[limits] state corrupted, starting clean ({path}): {exc}", file=sys.stderr)
            return
        now = self._now_fn()
        offset = time.time() - now  # 文件里的墙钟 ts → 内部时钟
        for provider, accounts in (data.get("buckets") or {}).items():
            if not isinstance(accounts, dict):
                continue
            for account, bdata in accounts.items():
                if not isinstance(bdata, dict):
                    continue
                self.bucket(str(provider), str(account)).decay_from_persisted(
                    bdata, now=now, offset=offset
                )
        for provider, deadline in (data.get("cooldowns") or {}).items():
            try:
                d = float(deadline) - offset
            except (TypeError, ValueError):
                continue
            if d > now:
                self._cooldowns[str(provider)] = d
