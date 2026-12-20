"""订阅池化（todo 7）：订阅类型判定 + 节点指纹历史 + 差异合并。

职责：
- :func:`classify_subscription`：URL → ``"aggregation" | "airport" | "manual"`` 纯函数。
  含 ``clash=yaml`` 或 ``target=clash`` 参数 → 聚合订阅；否则机场订阅；
  ``config["zone"]["subscription_overrides"]``（URL→类型映射）可人工覆盖（TUI 手工裁定入口）。
- :func:`node_fingerprint` / :func:`build_snapshot` / :func:`diff_snapshots`：
  快照只存节点指纹（``server+port+type+key_hash`` 经 sha256），**永不落密钥明文**。
- :func:`record_history`：聚合订阅每次刷新记一个快照 + 刷新间隔，保留最近 30 份（state.json
  的 ``subscription_history`` 段）；机场订阅**不记历史**（由 :func:`record_refresh_history` 把关）。
- :func:`recommended_interval_seconds`：从高频期刷新间隔学习规律，给出未来调度建议
  （1–3 次/天 ⇔ 8h–24h，取中位数并夹紧）。
- :func:`merge_nodes`：刷新入库走**差异合并**而非整体覆盖——manual 源（受保护池）永不自动删除，
  各订阅 URL 的节点按源整组替换，其余源原样保留。

本模块不做网络请求；抓取仍走既有路径（``bin/import-links.py`` ← ``/ctl/subscriptions/refresh``）。
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import statistics
import tempfile
import time
import urllib.parse
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any, Callable

__all__ = [
    "AGGREGATION",
    "AIRPORT",
    "MANUAL",
    "SUBSCRIPTION_TYPES",
    "HISTORY_MAX_SNAPSHOTS",
    "HISTORY_MAX_INTERVALS",
    "DEFAULT_REFRESH_INTERVAL",
    "MIN_REFRESH_INTERVAL",
    "MAX_REFRESH_INTERVAL",
    "classify_subscription",
    "node_key",
    "node_fingerprint",
    "build_snapshot",
    "diff_snapshots",
    "record_history",
    "record_refresh_history",
    "recommended_interval_seconds",
    "merge_nodes",
    "append_refresh_history",
    "refresh_interval_seconds",
    "refresh_subscriptions",
]

# 订阅类型
AGGREGATION = "aggregation"
AIRPORT = "airport"
MANUAL = "manual"
SUBSCRIPTION_TYPES = (AGGREGATION, AIRPORT, MANUAL)

# 历史保留上限（快照与刷新间隔各自裁剪到最近 30 条）
HISTORY_MAX_SNAPSHOTS = 30
HISTORY_MAX_INTERVALS = 30

# 自适应调度：1–3 次/天 ⇔ 8h–24h；无学习数据时默认 12h（2 次/天）
DEFAULT_REFRESH_INTERVAL = 12 * 3600.0
MIN_REFRESH_INTERVAL = 8 * 3600.0
MAX_REFRESH_INTERVAL = 24 * 3600.0

# 指纹用密钥字段（按序取第一个非空值；只取 hash，不落明文）
_SECRET_FIELDS = ("password", "uuid", "psk", "key", "token")


# --- 类型判定 ---------------------------------------------------------------


def classify_subscription(url: str, *, overrides: Mapping[str, Any] | None = None) -> str:
    """判定订阅类型：``"aggregation" | "airport" | "manual"``（纯函数，无 I/O）。

    优先级：``overrides[url]``（合法值才生效）> URL 参数（``target=clash`` 或
    ``clash=yaml`` → 聚合）> 默认机场。
    """
    if overrides:
        override = overrides.get(url)
        if override in SUBSCRIPTION_TYPES:
            return str(override)
    try:
        query = urllib.parse.urlsplit(url).query
        parsed = urllib.parse.parse_qs(query)
    except ValueError:
        return AIRPORT
    if parsed.get("target", [None])[0] == "clash" or parsed.get("clash", [None])[0] == "yaml":
        return AGGREGATION
    return AIRPORT


# --- 指纹与快照 -------------------------------------------------------------


def node_key(proxy: Mapping[str, Any]) -> str:
    """节点粗键 ``type:server:port``（不含密钥，用于差异分类与去重）。"""
    return f"{proxy.get('type', '')}:{proxy.get('server', '')}:{proxy.get('port', '')}"


def _secret_of(proxy: Mapping[str, Any]) -> str:
    for field in _SECRET_FIELDS:
        value = proxy.get(field)
        if value:
            return str(value)
    return ""


def node_fingerprint(proxy: Mapping[str, Any]) -> str:
    """节点指纹 = sha256(``type|server|port|sha256(密钥)``)。密钥只以 hash 形态参与，不落明文。"""
    key_hash = hashlib.sha256(_secret_of(proxy).encode("utf-8")).hexdigest()
    raw = f"{proxy.get('type', '')}|{proxy.get('server', '')}|{proxy.get('port', '')}|{key_hash}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def build_snapshot(proxies: Iterable[Mapping[str, Any]]) -> dict[str, str]:
    """一组节点 → 快照 ``{粗键: 指纹}``。只含指纹，无密钥明文。"""
    return {node_key(p): node_fingerprint(p) for p in proxies}


def diff_snapshots(
    old: Mapping[str, str], new: Mapping[str, str]
) -> dict[str, list[str]]:
    """两份快照求差异：``added`` / ``removed`` / ``param_changed``（均为粗键列表）。

    ``param_changed`` = 粗键相同但指纹不同（如密码/uuid 轮换、端口参数变化）。
    """
    added = sorted(k for k in new if k not in old)
    removed = sorted(k for k in old if k not in new)
    param_changed = sorted(k for k in new if k in old and new[k] != old[k])
    return {"added": added, "removed": removed, "param_changed": param_changed}


# --- 历史（state.json: subscription_history） --------------------------------


def record_history(
    url: str,
    proxies: Iterable[Mapping[str, Any]],
    *,
    now: float | None = None,
) -> dict[str, Any]:
    """为一条订阅记录刷新历史（快照 + 间隔），裁剪到最近 30 份，落盘 state.json。

    :return: 该订阅更新后的历史条目。
    """
    from net import store  # 局部导入避免环形依赖（迁入 neko-olmr）

    timestamp = time.time() if now is None else float(now)
    state = store.load_state()
    history = state.setdefault("subscription_history", {})
    entry = history.get(url)
    if not isinstance(entry, dict):
        entry = {"snapshots": [], "intervals": [], "last_refresh": None}
        history[url] = entry

    last = entry.get("last_refresh")
    if isinstance(last, (int, float)) and timestamp >= last:
        intervals = entry.setdefault("intervals", [])
        intervals.append(timestamp - float(last))
        del intervals[:-HISTORY_MAX_INTERVALS]

    snapshots = entry.setdefault("snapshots", [])
    snapshots.append(build_snapshot(proxies))
    del snapshots[:-HISTORY_MAX_SNAPSHOTS]
    entry["last_refresh"] = timestamp
    entry["last_diff"] = diff_snapshots(snapshots[-2], snapshots[-1]) if len(snapshots) >= 2 else {
        "added": [], "removed": [], "param_changed": []
    }

    store.save_state(state)
    return entry


def record_refresh_history(
    config: Mapping[str, Any],
    per_url: Mapping[str, Iterable[Mapping[str, Any]]],
    *,
    now: float | None = None,
) -> list[str]:
    """按分类结果记账：**只有聚合订阅**记历史，机场订阅不记。返回已记账的 URL 列表。

    覆盖项读 ``config["zone"]["subscription_overrides"]``（缺省空）。
    """
    zone = config.get("zone")
    overrides = zone.get("subscription_overrides") if isinstance(zone, Mapping) else None
    recorded: list[str] = []
    for url, proxies in per_url.items():
        if classify_subscription(url, overrides=overrides) == AGGREGATION:
            record_history(url, list(proxies), now=now)
            recorded.append(url)
    return recorded


def recommended_interval_seconds(entry: Mapping[str, Any] | None) -> float:
    """从历史刷新间隔学习规律，给出下次刷新建议间隔（秒）。

    无数据 → 默认 12h；有数据 → 最近间隔中位数夹紧到 [8h, 24h]（即 1–3 次/天）。
    """
    if not entry:
        return DEFAULT_REFRESH_INTERVAL
    intervals = [v for v in entry.get("intervals", []) if isinstance(v, (int, float)) and v > 0]
    if not intervals:
        return DEFAULT_REFRESH_INTERVAL
    return min(MAX_REFRESH_INTERVAL, max(MIN_REFRESH_INTERVAL, statistics.median(intervals)))


# --- 差异合并（不整体覆盖） ---------------------------------------------------


def _node_entry(proxy: Mapping[str, Any], source: str) -> dict[str, Any]:
    return {"name": proxy.get("name", "unnamed"), "source": source, "_mihomo": dict(proxy)}


def _entry_coarse(entry: Mapping[str, Any]) -> str | None:
    mihomo = entry.get("_mihomo")
    if not isinstance(mihomo, Mapping):
        return None
    return node_key(mihomo)


def _priority_key(s: Mapping[str, Any]) -> float:
    """配置里的 priority 可能是 2 / "1" / None，统一成数值，避免 str<int TypeError。"""
    try:
        return float(s.get("priority", 1e9))
    except (TypeError, ValueError):
        return 1e9


def merge_nodes(
    existing: Iterable[Mapping[str, Any]],
    updates: Mapping[str, Iterable[Mapping[str, Any]]],
) -> list[dict[str, Any]]:
    """把本次抓到的节点**合并**进 ``config["nodes"]``，而非整体覆盖。

    - ``manual`` 源 = 受保护池：既有条目全部保留，新条目按粗键原位更新或追加，**永不自动删除**；
    - 各订阅 URL：该源整组替换为最新节点（本源旧条目移除）；
    - 其他源（本次未刷新的 URL）：原样保留；
    - 全局按粗键 ``type:server:port`` 去重（先到先得，manual 优先）；无 ``_mihomo`` 的手写条目不参与去重。
    """
    nodes = [dict(e) for e in existing if isinstance(e, Mapping)]

    # 1) manual 受保护池：既有保留，新 manual 按粗键原位更新或追加
    manual_index: dict[str, int] = {}
    for i, entry in enumerate(nodes):
        if entry.get("source") == MANUAL:
            key = _entry_coarse(entry)
            if key is not None and key not in manual_index:
                manual_index[key] = i
    for proxy in updates.get(MANUAL, []):
        entry = _node_entry(proxy, MANUAL)
        key = _entry_coarse(entry)
        idx = manual_index.get(key) if key is not None else None
        if idx is not None:
            nodes[idx] = entry
        else:
            if key is not None:
                manual_index[key] = len(nodes)
            nodes.append(entry)

    # 2) 订阅源整组替换；未刷新的源原样保留
    result: list[dict[str, Any]] = []
    replaced: set[str] = set()
    for entry in nodes:
        source = entry.get("source")
        if source != MANUAL and source in updates:
            if source not in replaced:
                replaced.add(source)
                result.extend(_node_entry(p, str(source)) for p in updates[source])
            continue
        result.append(entry)
    for source, proxies in updates.items():
        if source != MANUAL and source not in replaced:
            result.extend(_node_entry(p, str(source)) for p in proxies)

    # 3) 全局粗键去重：manual 受保护——同 server:port 时 manual 覆盖订阅条目，
    #    无论它在列表中的顺序（旧实现假设 manual 已排最前，实际不总成立）。
    by_key: dict[str, dict[str, Any]] = {}
    no_key: list[dict[str, Any]] = []
    for entry in result:
        key = _entry_coarse(entry)
        if key is None:
            no_key.append(entry)
            continue
        cur = by_key.get(key)
        if cur is None or (entry.get("source") == MANUAL and cur.get("source") != MANUAL):
            by_key[key] = entry
    return no_key + list(by_key.values())


# --- 热刷编排（todo 12 迁入新增） --------------------------------------------
#
# 与上面的「纯池化逻辑」分层：本节负责把订阅源抓取 → 解析 → 临时配置 + mihomo -t
# 校验 → ``PUT /configs?force=true`` 热载的完整流程串起来，**不打断在途请求**：
#   - 同步 IO（读文件 / mihomo -t / httpx PUT）全部走 ``asyncio.to_thread``；
#   - 刷新期间不持有任何 httpx 客户端（ctlclient 每轮现建现用）；
#   - 校验/热载失败 → 原子替换不发生，回退 ``process.stop/start`` 用旧配置重启，
#     mihomo 仍在跑、旧配置未被破坏；
#   - 每轮向 history jsonl 追加一行 ``{ts,source,total,alive,reload,error,digest}``
#     （``digest`` = 订阅 body 的 sha256，用于变更审计）；
#   - url 源默认只允许 https；明文 HTTP 源须显式 ``insecure: true`` 才放行（MITM 风险）。
# ``validate`` / ``reload`` 可注入，便于测试用假实现跑通 happy/failure 两条路径。

def append_refresh_history(
    path: str | os.PathLike[str],
    *,
    ts: float,
    source: str | None,
    total: int,
    alive: int,
    reload: str | None,
    error: str | None = None,
    digest: str | None = None,
) -> dict[str, Any]:
    """向 history jsonl 追加一行刷新记录（原子性不追求，追加写即可）。返回写入的记录。

    ``digest`` = 订阅 body 的 sha256 十六进制摘要（变更可审计；不含明文内容）。
    """
    record = {
        "ts": ts,
        "source": source,
        "total": total,
        "alive": alive,
        "reload": reload,
        "error": error,
        "digest": digest,
    }
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(record, ensure_ascii=False) + "\n")
    return record


def refresh_interval_seconds(net_config: Mapping[str, Any], default: float = 1800.0) -> float:
    """读 ``config/net.json`` 的 ``refresh.interval_s``；缺省/非法回落 ``default``。"""
    refresh = net_config.get("refresh") or {}
    value = refresh.get("interval_s", default) if isinstance(refresh, Mapping) else default
    try:
        value = float(value)
    except (TypeError, ValueError):
        return float(default)
    return value if value > 0 else float(default)


def _extract_proxies(text: str) -> list[dict[str, Any]]:
    """从订阅文本解析节点：clash profile（``proxies:`` 列表）优先，否则按订阅链接解析。"""
    import yaml

    try:
        data = yaml.safe_load(text)
    except yaml.YAMLError:
        data = None
    if isinstance(data, dict) and isinstance(data.get("proxies"), list):
        return [dict(p) for p in data["proxies"] if isinstance(p, Mapping)]
    from net.linkparser import parse_text

    return [dict(p) for p in parse_text(text).proxies]


def _read_file_source(path: str) -> str:
    return Path(path).expanduser().read_text(encoding="utf-8")


def _is_https_url(url: str) -> bool:
    return urllib.parse.urlparse(url).scheme.lower() == "https"


def _validate_url_source(src: Mapping[str, Any], source_id: str) -> tuple[str, bool]:
    """校验 url 源安全策略：非 https 必须该源显式 ``insecure: true``（明文 HTTP 可被 MITM）。

    返回 ``(url, insecure)``；不合规抛 ``ValueError``（由调用方跳过该源）。
    """
    url = str(src.get("url") or "")
    if not url:
        raise ValueError(f"subscription source {source_id!r} 缺少 url")
    insecure = bool(src.get("insecure", False))
    if not _is_https_url(url) and not insecure:
        raise ValueError(
            f"subscription source {source_id!r} 使用非 https URL（明文 HTTP 有 MITM 风险）；"
            "如确需放行请在该源显式设置 insecure: true"
        )
    return url, insecure


def _fetch_url_source(url: str, timeout: float, *, insecure: bool = False) -> str:
    """同步拉取订阅 URL（调用方用 to_thread 包裹）。

    安全约束：默认只允许 https；非 https 或 https 重定向到非 https 一律拒绝，
    除非源配置显式 ``insecure: true``（已知 MITM 风险，配置侧须注明）。
    """
    import httpx

    if not _is_https_url(url) and not insecure:
        raise ValueError("non-https subscription url rejected（需显式 insecure: true）")
    resp = httpx.get(url, timeout=timeout, follow_redirects=True)
    if not insecure and not _is_https_url(str(resp.url)):
        resp.close()
        raise ValueError(f"subscription redirect to non-https rejected: {resp.url}")
    resp.raise_for_status()
    return resp.text


def _select_source(
    net_config: Mapping[str, Any],
    *,
    timeout: float,
    fetch_url: Callable[[str, float], str] | None = None,
) -> tuple[str | None, list[dict[str, Any]], str | None]:
    """按 ``priority`` 升序取第一个能取到节点的源。

    返回 ``(source_id, proxies, digest)`` 或 ``(None, [], None)``；``digest`` 为订阅
    body 的 sha256（变更可审计）。
    """
    sources = sorted(
        (s for s in (net_config.get("subscription_sources") or []) if isinstance(s, Mapping)),
        key=_priority_key,
    )
    for src in sources:
        kind = str(src.get("kind", "")).lower()
        source_id = str(src.get("id") or kind)
        try:
            if kind == "file":
                text = _read_file_source(str(src["path"]))
            elif kind == "url":
                url, insecure = _validate_url_source(src, source_id)
                if fetch_url is not None:
                    text = fetch_url(url, timeout)
                else:
                    text = _fetch_url_source(url, timeout, insecure=insecure)
            else:
                continue
            proxies = _extract_proxies(text)
            digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
        except Exception:  # noqa: BLE001 - 单源失败跳过，试下一个 priority
            continue
        if proxies:
            return source_id, proxies, digest
    return None, [], None


async def _default_validate(
    tmp_path: Path,
    config: Mapping[str, Any],
    state: Mapping[str, Any],
    mihomo_bin: str | None,
    timeout: float,
) -> dict[str, Any]:
    """默认校验：``genconfig.validate_config``（写临时文件 + ``mihomo -t``），走 to_thread。"""
    from net import genconfig

    def _work() -> dict[str, Any]:
        vr = genconfig.validate_config(config, state, path=str(tmp_path), mihomo=mihomo_bin)
        return {"ok": bool(vr.ok), "output": vr.output}

    return await asyncio.to_thread(_work)


async def _default_reload(
    tmp_path: Path,
    base_url: str,
    secret: str,
    timeout: float,
) -> dict[str, Any]:
    """默认热载：``PUT /configs?force=true`` 指向临时配置，走 to_thread（现建现用 client）。"""
    from net.ctlclient import MihomoClient

    def _work() -> dict[str, Any]:
        client = MihomoClient(base_url=base_url, secret=secret)
        return client.put("/configs?force=true", {"path": str(tmp_path)})

    return await asyncio.to_thread(_work)


async def refresh_subscriptions(
    net_config: Mapping[str, Any],
    *,
    state: Mapping[str, Any],
    store_config_path: str | os.PathLike[str],
    mihomo_yaml: str | os.PathLike[str],
    history_path: str | os.PathLike[str],
    base_url: str,
    secret: str,
    mihomo_bin: str | None = None,
    process_handle: Any = None,
    timeout: float = 15.0,
    now: float | None = None,
    on_restart: Callable[[Any], None] | None = None,
    validate: Callable[..., Any] | None = None,
    reload: Callable[..., Any] | None = None,
) -> dict[str, Any]:
    """订阅热刷编排（见本节 docstring）。永不抛，结果/错误经返回值 + history jsonl 体现。

    :param net_config: ``config/net.json`` 解析结果（读 ``subscription_sources``）。
    :param state: 本仓运行时状态（含 ``secret``）。
    :param store_config_path: 本仓 ``config.yaml``（生成 mihomo 配置的基底）。
    :param mihomo_yaml: 正式 mihomo 配置路径（热载成功后原子替换）。
    :param history_path: refresh-history jsonl 追加路径。
    :param base_url / secret: mihomo external-controller 地址与密钥。
    :param mihomo_bin: mihomo 二进制（缺省交给 genconfig 自行解析）。
    :param process_handle: 当前 mihomo 进程句柄（提供则失败时回退重启）。
    :param on_restart: 回退重启成功后的回调，传入新的进程句柄；调用方（netctl）用它
        写回 ``_handle``，避免旧句柄滞留导致新进程脱管成孤儿（Round4 P0-1）。
    :param validate / reload: 可注入的校验/热载协程（默认真实现）。
    """
    ts = float(now if now is not None else time.time())
    validate_fn = validate or _default_validate
    reload_fn = reload or _default_reload

    # 1) 按 priority 取最新源（同步 IO → to_thread）
    source_id, proxies, digest = await asyncio.to_thread(_select_source, net_config, timeout=timeout)
    total = len(proxies)
    if not source_id:
        record = append_refresh_history(
            history_path, ts=ts, source=None, total=0, alive=0, reload=None,
            error="no available subscription source", digest=None,
        )
        return {"ok": False, "source": None, "total": 0, "alive": 0, "reload": None,
                "error": record["error"], "path": str(Path(mihomo_yaml)), "record": record}

    # 2) 合并进当前 store 配置（manual 受保护池保留）
    from net import store  # 局部导入避免环形依赖（同 record_history）

    config = await asyncio.to_thread(store.load_config, str(store_config_path))
    merged = merge_nodes(config.get("nodes", []), {source_id: proxies})
    config = dict(config)
    config["nodes"] = merged

    # 3) 临时配置 + mihomo -t 校验
    target = Path(mihomo_yaml)
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(suffix=".yaml", dir=str(target.parent))
    os.close(fd)
    tmp_path = Path(tmp_name)

    error: str | None = None
    reload_mode: str | None = None
    try:
        verdict = await validate_fn(tmp_path, config, state, mihomo_bin, timeout)
        if not verdict.get("ok"):
            error = f"mihomo -t 校验失败：{str(verdict.get('output', ''))[:200]}"
        else:
            # 4) 热载（不打断在途请求）→ 成功才原子替换正式配置
            try:
                await reload_fn(tmp_path, base_url, secret, timeout)
                reload_mode = "hot"
                os.replace(tmp_path, target)
                # 持久化合并后的节点（手动池 + 订阅池），供下次刷新与其它读面使用
                try:
                    await asyncio.to_thread(store.save_config, config, str(store_config_path))
                except Exception:  # noqa: BLE001 - 持久化失败不回滚已生效配置
                    pass
            except Exception as exc:  # noqa: BLE001
                error = f"热载失败：{type(exc).__name__}: {exc}"
    except Exception as exc:  # noqa: BLE001
        error = f"刷新异常：{type(exc).__name__}: {exc}"

    # 5) 清理临时文件（成功路径已被 os.replace 移走；此处兜底删除残留）
    if tmp_path.exists():
        try:
            tmp_path.unlink()
        except OSError:
            pass

    # 6) 回退：校验/热载失败 → 用旧配置重启 mihomo（旧配置未被破坏）
    #    stop/start 是同步阻塞 IO（proc.wait(5s)×2），整体走 to_thread 不卡事件循环；
    #    新句柄经 on_restart 上抛给调用方写回，避免旧句柄脱管、新进程成孤儿。
    restarted = False
    if error is not None and process_handle is not None:
        try:
            from net import process as _process

            def _restart() -> Any:
                # 与 gateway.netctl 的启动路径共用 net.process.MIHOMO_RESTART_LOCK：
                # 停旧 + 起新在锁内完成，杜绝并发双起 mihomo 产生孤儿（Round12 P1-1）。
                return _process.restart_mihomo(
                    process_handle, path=str(target), mihomo=mihomo_bin
                )

            new_handle = await asyncio.to_thread(_restart)
            if new_handle is not None and on_restart is not None:
                on_restart(new_handle)
            error += "（已回退重启）"
            restarted = True
        except Exception as rb_exc:  # noqa: BLE001
            error += f"（回退失败：{rb_exc}）"

    alive = total if error is None else 0
    record = append_refresh_history(
        history_path, ts=ts, source=source_id, total=total, alive=alive,
        reload=reload_mode, error=error, digest=digest,
    )
    return {
        "ok": error is None,
        "source": source_id,
        "total": total,
        "alive": alive,
        "reload": reload_mode,
        "error": error,
        "digest": digest,
        "restarted": restarted,
        "path": str(target),
        "record": record,
    }
