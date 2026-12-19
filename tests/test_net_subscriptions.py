"""订阅池化测试（todo 7）：类型判定 + 指纹历史 + 差异合并。

- classify_subscription：clash 参数 → aggregation；普通 URL → airport；overrides 覆盖（含 manual）。
- 聚合订阅导入记历史快照（仅指纹、无密钥明文）；二次刷新记 diff + 第二快照 + 刷新间隔。
- 机场订阅不记历史。
- manual 受保护池在刷新合并后保留（不自动删除）。
- 全部测试 HOME 隔离（fake_home → monkeypatch.setenv("HOME", tmp)）。
"""

from __future__ import annotations

import asyncio
import hashlib
import json
from pathlib import Path
from typing import Any

import pytest

from net import store
from net import subscriptions as subs

AGG_URL = "https://pub.example/sub?target=clash&url=ss%3A%2F%2Fabc"
AGG_URL2 = "https://pub.example/sub?clash=yaml&foo=1"
AIR_URL = "https://airport.example/token"
PROXY_A: dict[str, Any] = {"name": "HK-1", "type": "ss", "server": "1.2.3.4", "port": 8388, "password": "secret-a"}
PROXY_B: dict[str, Any] = {"name": "US-1", "type": "vmess", "server": "5.6.7.8", "port": 443, "uuid": "uuid-b"}
PROXY_A2: dict[str, Any] = {"name": "HK-1", "type": "ss", "server": "1.2.3.4", "port": 8388, "password": "rotated"}
PROXY_C: dict[str, Any] = {"name": "HK-2", "type": "ss", "server": "9.9.9.9", "port": 8388, "password": "c-secret"}


@pytest.fixture()
def fake_home(tmp_path, monkeypatch):
    """把 HOME 指向 tmp，使 store 的 config_path()/state_path() 落在临时目录。"""
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    return home


# --- classify_subscription ---------------------------------------------------

def test_classify_aggregation_by_target_clash():
    assert subs.classify_subscription(AGG_URL) == "aggregation"


def test_classify_aggregation_by_clash_yaml():
    assert subs.classify_subscription(AGG_URL2) == "aggregation"


def test_classify_airport_plain_url():
    assert subs.classify_subscription(AIR_URL) == "airport"


def test_classify_manual_override():
    overrides = {AIR_URL: "manual"}
    assert subs.classify_subscription(AIR_URL, overrides=overrides) == "manual"


def test_classify_override_beats_url_params():
    overrides = {AGG_URL: "airport"}
    assert subs.classify_subscription(AGG_URL, overrides=overrides) == "airport"


def test_classify_invalid_override_ignored():
    overrides = {AIR_URL: "nonsense"}
    assert subs.classify_subscription(AIR_URL, overrides=overrides) == "airport"


# --- 历史：聚合记快照，机场不记 ------------------------------------------------

def test_record_history_snapshot_fingerprint_only(fake_home):
    entry = subs.record_history(AGG_URL, [PROXY_A], now=1000.0)
    assert len(entry["snapshots"]) == 1
    snapshot = entry["snapshots"][0]
    # 快照只含指纹：粗键 → 64 位十六进制 sha256
    assert list(snapshot) == [subs.node_key(PROXY_A)]
    fp = snapshot[subs.node_key(PROXY_A)]
    assert len(fp) == 64 and all(c in "0123456789abcdef" for c in fp)
    # 密钥明文绝不落盘
    raw = store.state_path().read_text(encoding="utf-8")
    assert "secret-a" not in raw
    state = json.loads(raw)
    assert AGG_URL in state["subscription_history"]


def test_second_refresh_records_diff_and_second_snapshot(fake_home):
    subs.record_history(AGG_URL, [PROXY_A, PROXY_B], now=1000.0)
    entry = subs.record_history(AGG_URL, [PROXY_A2], now=1000.0 + 3600)
    assert len(entry["snapshots"]) == 2
    # 参数变化：粗键相同、指纹不同（密码轮换）；B 消失
    assert entry["last_diff"]["param_changed"] == [subs.node_key(PROXY_A)]
    assert entry["last_diff"]["removed"] == [subs.node_key(PROXY_B)]
    assert entry["last_diff"]["added"] == []
    # 刷新间隔被记录（学习调度规律的原材料）
    assert entry["intervals"] == [3600.0]
    assert entry["last_refresh"] == 1000.0 + 3600


def test_history_trims_to_30_snapshots(fake_home):
    for i in range(35):
        subs.record_history(AGG_URL, [PROXY_A], now=float(i))
    state = store.load_state()
    entry = state["subscription_history"][AGG_URL]
    assert len(entry["snapshots"]) == 30
    assert len(entry["intervals"]) == 30
    assert entry["last_refresh"] == 34.0


def test_airport_records_no_history(fake_home):
    config = store.load_config()
    recorded = subs.record_refresh_history(config, {AIR_URL: [PROXY_A]})
    assert recorded == []
    state = store.load_state()
    assert "subscription_history" not in state


def test_record_refresh_history_uses_zone_overrides(fake_home):
    config = store.load_config()
    config["zone"] = {"subscription_overrides": {AIR_URL: "aggregation"}}
    recorded = subs.record_refresh_history(config, {AIR_URL: [PROXY_A]})
    assert recorded == [AIR_URL]
    assert AIR_URL in store.load_state()["subscription_history"]


# --- 自适应调度 ---------------------------------------------------------------

def test_recommended_interval_default_without_data():
    assert subs.recommended_interval_seconds(None) == 12 * 3600
    assert subs.recommended_interval_seconds({}) == 12 * 3600
    assert subs.recommended_interval_seconds({"intervals": []}) == 12 * 3600


def test_recommended_interval_median_clamped():
    # 中位数 4h < 8h 下限 → 夹到 8h（上限 3 次/天）
    assert subs.recommended_interval_seconds({"intervals": [14400, 14400, 14400]}) == 8 * 3600
    # 中位数 48h > 24h 上限 → 夹到 24h（下限 1 次/天）
    assert subs.recommended_interval_seconds({"intervals": [172800]}) == 24 * 3600
    # 中位数 12h 在区间内 → 原样
    assert subs.recommended_interval_seconds({"intervals": [43200, 43200]}) == 43200


# --- 差异合并 -----------------------------------------------------------------

def _entry(proxy: dict[str, Any], source: str) -> dict[str, Any]:
    return {"name": proxy["name"], "source": source, "_mihomo": dict(proxy)}


def test_merge_nodes_preserves_manual_pool_across_refresh():
    existing = [_entry(PROXY_A, "manual"), _entry(PROXY_B, AGG_URL)]
    # 二次刷新该订阅换成 C（A/B 均消失），manual 不受影响
    merged = subs.merge_nodes(existing, {AGG_URL: [PROXY_C]})
    manual = [e for e in merged if e["source"] == "manual"]
    assert len(manual) == 1 and manual[0]["_mihomo"]["password"] == "secret-a"
    by_source = {e["source"] for e in merged}
    assert by_source == {"manual", AGG_URL}
    agg = [e for e in merged if e["source"] == AGG_URL]
    assert len(agg) == 1 and agg[0]["_mihomo"]["password"] == "c-secret"


def test_merge_nodes_keeps_unrefreshed_sources():
    other = _entry(PROXY_B, "https://other.example/sub")
    merged = subs.merge_nodes([other], {AGG_URL: [PROXY_A]})
    assert [e["source"] for e in merged] == ["https://other.example/sub", AGG_URL]


def test_merge_nodes_manual_dedupe_updates_in_place():
    existing = [_entry(PROXY_A, "manual")]
    rotated = dict(PROXY_A, password="new-secret")
    merged = subs.merge_nodes(existing, {"manual": [rotated]})
    assert len(merged) == 1
    assert merged[0]["_mihomo"]["password"] == "new-secret"


def test_merge_nodes_empty_existing_equals_overwrite():
    merged = subs.merge_nodes([], {AGG_URL: [PROXY_A, PROXY_B]})
    assert [e["name"] for e in merged] == ["HK-1", "US-1"]
    assert all(e["source"] == AGG_URL for e in merged)


def test_merge_nodes_global_dedupe_first_wins():
    dup = dict(PROXY_A, name="duplicate-name")
    merged = subs.merge_nodes([], {AGG_URL: [PROXY_A], "https://x.example/s": [dup]})
    assert len(merged) == 1
    assert merged[0]["source"] == AGG_URL


# --- 热刷编排 refresh_subscriptions -------------------------------------------

_CLASH_PROFILE = """\
proxies:
  - name: HK-1
    type: ss
    server: 1.2.3.4
    port: 8388
    password: secret-a
  - name: US-1
    type: vmess
    server: 5.6.7.8
    port: 443
    uuid: uuid-b
"""


def _write_profile(tmp_path, name="sub.yaml", text=_CLASH_PROFILE):
    path = tmp_path / name
    path.write_text(text, encoding="utf-8")
    return path


def _net_config(sources):
    return {"subscription_sources": sources}


def _read_history(path):
    lines = path.read_text(encoding="utf-8").splitlines()
    return [json.loads(line) for line in lines if line.strip()]


async def _ok_validate(tmp_path, config, state, mihomo_bin, timeout):
    from pathlib import Path

    Path(tmp_path).write_text("proxies: ok\n", encoding="utf-8")
    return {"ok": True, "output": ""}


def _run(coro):
    return asyncio.new_event_loop().run_until_complete(coro)


def test_refresh_subscriptions_happy_file_source(tmp_path, fake_home):
    profile = _write_profile(tmp_path)
    history = tmp_path / "history.jsonl"
    mihomo_yaml = tmp_path / "mihomo.yaml"
    reloaded: dict[str, Any] = {}

    async def fake_reload(p, base_url, secret, timeout):
        reloaded["path"] = str(p)
        return {"ok": True}

    result = _run(subs.refresh_subscriptions(
        _net_config([{"id": "flclash", "kind": "file", "path": str(profile), "priority": 1}]),
        state={"secret": "s3cr3t"},
        store_config_path=tmp_path / "config.yaml",
        mihomo_yaml=mihomo_yaml,
        history_path=history,
        base_url="http://127.0.0.1:9090",
        secret="s3cr3t",
        validate=_ok_validate,
        reload=fake_reload,
        now=1000.0,
    ))

    assert result["ok"] is True
    assert result["source"] == "flclash"
    assert result["total"] == 2 and result["alive"] == 2
    assert result["reload"] == "hot"
    # 热载成功 → 临时文件被原子替换为正式配置
    assert mihomo_yaml.exists() and mihomo_yaml.read_text(encoding="utf-8") == "proxies: ok\n"
    assert reloaded["path"] == str(mihomo_yaml) or Path(reloaded["path"]).name.startswith("tmp")
    records = _read_history(history)
    assert len(records) == 1
    rec = records[0]
    assert rec["source"] == "flclash" and rec["total"] == 2 and rec["alive"] == 2
    assert rec["reload"] == "hot" and rec["error"] is None
    assert rec["ts"] == 1000.0


def test_refresh_subscriptions_priority_picks_first_available(tmp_path, fake_home):
    low = _write_profile(tmp_path, name="low.yaml", text="proxies: []\n")  # 空节点，跳过
    high = _write_profile(tmp_path, name="high.yaml")
    history = tmp_path / "history.jsonl"

    result = _run(subs.refresh_subscriptions(
        _net_config([
            {"id": "low-pri", "kind": "file", "path": str(low), "priority": 5},
            {"id": "high-pri", "kind": "file", "path": str(high), "priority": 1},
        ]),
        state={"secret": "s"},
        store_config_path=tmp_path / "config.yaml",
        mihomo_yaml=tmp_path / "mihomo.yaml",
        history_path=history,
        base_url="http://x", secret="s",
        validate=_ok_validate,
        reload=lambda *a, **k: _noop_reload(),
        now=1.0,
    ))
    assert result["source"] == "high-pri"


async def _noop_reload(*a, **k):
    return {"ok": True}


def test_refresh_subscriptions_missing_file_records_error(tmp_path, fake_home):
    # failure 场景：订阅源指向不存在的文件 → 端点/编排返回失败，history 记 error，无正式配置写入
    history = tmp_path / "history.jsonl"
    mihomo_yaml = tmp_path / "mihomo.yaml"
    result = _run(subs.refresh_subscriptions(
        _net_config([{"id": "gone", "kind": "file", "path": str(tmp_path / "nope.yaml"), "priority": 1}]),
        state={"secret": "s"},
        store_config_path=tmp_path / "config.yaml",
        mihomo_yaml=mihomo_yaml,
        history_path=history,
        base_url="http://x", secret="s",
        now=2.0,
    ))
    assert result["ok"] is False
    assert result["error"] == "no available subscription source"
    assert not mihomo_yaml.exists()
    records = _read_history(history)
    assert len(records) == 1 and records[0]["error"] == "no available subscription source"
    assert records[0]["total"] == 0


def test_refresh_subscriptions_empty_sources(tmp_path, fake_home):
    history = tmp_path / "history.jsonl"
    result = _run(subs.refresh_subscriptions(
        _net_config([]),
        state={"secret": "s"},
        store_config_path=tmp_path / "config.yaml",
        mihomo_yaml=tmp_path / "mihomo.yaml",
        history_path=history,
        base_url="http://x", secret="s",
        now=3.0,
    ))
    assert result["ok"] is False and result["total"] == 0
    assert _read_history(history)[0]["error"] == "no available subscription source"


def test_refresh_subscriptions_validation_failure_skips_reload(tmp_path, fake_home):
    profile = _write_profile(tmp_path)
    history = tmp_path / "history.jsonl"
    mihomo_yaml = tmp_path / "mihomo.yaml"
    reload_called: list[Any] = []

    async def bad_validate(tmp_path, config, state, mihomo_bin, timeout):
        return {"ok": False, "output": "mihomo: config broken"}

    async def should_not_reload(*a, **k):
        reload_called.append(True)
        return {"ok": True}

    result = _run(subs.refresh_subscriptions(
        _net_config([{"id": "s", "kind": "file", "path": str(profile), "priority": 1}]),
        state={"secret": "s"},
        store_config_path=tmp_path / "config.yaml",
        mihomo_yaml=mihomo_yaml,
        history_path=history,
        base_url="http://x", secret="s",
        validate=bad_validate,
        reload=should_not_reload,
        now=4.0,
    ))
    assert result["ok"] is False
    assert "校验失败" in result["error"]
    assert reload_called == []  # 校验失败绝不热载
    assert not mihomo_yaml.exists()  # 未原子替换正式配置
    assert _read_history(history)[0]["error"]


def test_refresh_subscriptions_reload_failure_records_error(tmp_path, fake_home):
    profile = _write_profile(tmp_path)
    history = tmp_path / "history.jsonl"

    async def failing_reload(*a, **k):
        raise RuntimeError("connection refused")

    result = _run(subs.refresh_subscriptions(
        _net_config([{"id": "s", "kind": "file", "path": str(profile), "priority": 1}]),
        state={"secret": "s"},
        store_config_path=tmp_path / "config.yaml",
        mihomo_yaml=tmp_path / "mihomo.yaml",
        history_path=history,
        base_url="http://x", secret="s",
        validate=_ok_validate,
        reload=failing_reload,
        now=5.0,
    ))
    assert result["ok"] is False
    assert "热载失败" in result["error"] and "RuntimeError" in result["error"]
    assert result["reload"] is None
    rec = _read_history(history)[0]
    assert rec["reload"] is None and rec["error"] and rec["alive"] == 0


def test_refresh_interval_seconds_matrix():
    assert subs.refresh_interval_seconds({}) == 1800.0
    assert subs.refresh_interval_seconds({"refresh": {"interval_s": 3600}}) == 3600.0
    assert subs.refresh_interval_seconds({"refresh": {"interval_s": "bad"}}) == 1800.0
    assert subs.refresh_interval_seconds({"refresh": {"interval_s": -5}}) == 1800.0
    assert subs.refresh_interval_seconds({}, default=60) == 60.0


# --- url 源安全策略（P0 #1） -------------------------------------------------

def _patch_fetch(monkeypatch, calls):
    def fake_fetch(url, timeout, *, insecure=False):
        calls.append((url, insecure))
        return _CLASH_PROFILE

    monkeypatch.setattr(subs, "_fetch_url_source", fake_fetch)


def test_refresh_url_source_rejects_http_without_insecure(tmp_path, fake_home, monkeypatch):
    calls: list[tuple[str, bool]] = []
    _patch_fetch(monkeypatch, calls)
    history = tmp_path / "history.jsonl"
    result = _run(subs.refresh_subscriptions(
        _net_config([{"id": "plain", "kind": "url",
                      "url": "http://insecure.example/sub.yaml", "priority": 1}]),
        state={"secret": "s"},
        store_config_path=tmp_path / "config.yaml",
        mihomo_yaml=tmp_path / "mihomo.yaml",
        history_path=history,
        base_url="http://x", secret="s",
        validate=_ok_validate,
        reload=lambda *a, **k: _noop_reload(),
        now=10.0,
    ))
    assert result["ok"] is False
    assert result["error"] == "no available subscription source"
    assert calls == []  # 未带 insecure 的明文 HTTP 源被拒，绝不发起抓取
    assert _read_history(history)[0]["error"] == "no available subscription source"


def test_refresh_url_source_allows_http_with_insecure(tmp_path, fake_home, monkeypatch):
    calls: list[tuple[str, bool]] = []
    _patch_fetch(monkeypatch, calls)
    history = tmp_path / "history.jsonl"
    url = "http://insecure.example/sub.yaml"
    result = _run(subs.refresh_subscriptions(
        _net_config([{"id": "plain", "kind": "url", "url": url,
                      "insecure": True, "priority": 1}]),
        state={"secret": "s"},
        store_config_path=tmp_path / "config.yaml",
        mihomo_yaml=tmp_path / "mihomo.yaml",
        history_path=history,
        base_url="http://x", secret="s",
        validate=_ok_validate,
        reload=lambda *a, **k: _noop_reload(),
        now=11.0,
    ))
    assert result["ok"] is True
    assert calls == [(url, True)]
    digest = hashlib.sha256(_CLASH_PROFILE.encode("utf-8")).hexdigest()
    assert result["digest"] == digest
    assert result["record"]["digest"] == digest
    assert _read_history(history)[0]["digest"] == digest


def test_refresh_url_source_allows_https(tmp_path, fake_home, monkeypatch):
    calls: list[tuple[str, bool]] = []
    _patch_fetch(monkeypatch, calls)
    url = "https://secure.example/sub.yaml"
    result = _run(subs.refresh_subscriptions(
        _net_config([{"id": "secure", "kind": "url", "url": url, "priority": 1}]),
        state={"secret": "s"},
        store_config_path=tmp_path / "config.yaml",
        mihomo_yaml=tmp_path / "mihomo.yaml",
        history_path=tmp_path / "history.jsonl",
        base_url="http://x", secret="s",
        validate=_ok_validate,
        reload=lambda *a, **k: _noop_reload(),
        now=12.0,
    ))
    assert result["ok"] is True
    assert result["source"] == "secure"
    assert calls == [(url, False)]
    assert result["digest"] == hashlib.sha256(_CLASH_PROFILE.encode("utf-8")).hexdigest()


def test_fetch_url_source_rejects_http_without_insecure_before_network(monkeypatch):
    monkeypatch.setattr(
        "httpx.get", lambda *a, **k: (_ for _ in ()).throw(AssertionError("不应发起网络请求"))
    )
    with pytest.raises(ValueError):
        subs._fetch_url_source("http://insecure.example/sub.yaml", 5.0)


def test_refresh_validation_failure_keeps_existing_mihomo_yaml(tmp_path, fake_home):
    profile = _write_profile(tmp_path)
    mihomo_yaml = tmp_path / "mihomo.yaml"
    mihomo_yaml.write_text("proxies: old\n", encoding="utf-8")
    reloaded: list[Any] = []

    async def bad_validate(*a, **k):
        return {"ok": False, "output": "mihomo: config broken"}

    async def should_not_reload(*a, **k):
        reloaded.append(True)
        return {"ok": True}

    result = _run(subs.refresh_subscriptions(
        _net_config([{"id": "s", "kind": "file", "path": str(profile), "priority": 1}]),
        state={"secret": "s"},
        store_config_path=tmp_path / "config.yaml",
        mihomo_yaml=mihomo_yaml,
        history_path=tmp_path / "history.jsonl",
        base_url="http://x", secret="s",
        validate=bad_validate,
        reload=should_not_reload,
        now=13.0,
    ))
    assert result["ok"] is False
    assert reloaded == []
    assert mihomo_yaml.read_text(encoding="utf-8") == "proxies: old\n"


def test_refresh_fallback_restart_adopts_new_handle(tmp_path, fake_home, monkeypatch):
    """Round4 P0-1/P1-3：回退重启 → 旧句柄停止、新句柄经 on_restart 上抛（不脱管）。"""
    profile = _write_profile(tmp_path)
    history = tmp_path / "history.jsonl"
    mihomo_yaml = tmp_path / "mihomo.yaml"
    mihomo_yaml.write_text("proxies: old\n", encoding="utf-8")
    events: list[tuple[str, Any]] = []
    adopted: list[Any] = []
    old_handle = object()
    new_handle = object()

    async def bad_validate(*a, **k):
        return {"ok": False, "output": "mihomo: config broken"}

    def fake_stop(handle):
        events.append(("stop", handle))

    def fake_start(*, path=None, mihomo=None):
        events.append(("start", path))
        return new_handle

    monkeypatch.setattr("net.process.stop_mihomo", fake_stop)
    monkeypatch.setattr("net.process.start_mihomo", fake_start)

    result = _run(subs.refresh_subscriptions(
        _net_config([{"id": "s", "kind": "file", "path": str(profile), "priority": 1}]),
        state={"secret": "s"},
        store_config_path=tmp_path / "config.yaml",
        mihomo_yaml=mihomo_yaml,
        history_path=history,
        base_url="http://x", secret="s",
        validate=bad_validate,
        reload=_noop_reload,
        process_handle=old_handle,
        on_restart=adopted.append,
        now=14.0,
    ))
    assert result["ok"] is False
    assert "已回退重启" in result["error"]
    assert result["restarted"] is True
    # 顺序：先停旧句柄，再用旧配置路径重启
    assert events == [("stop", old_handle), ("start", str(mihomo_yaml))]
    assert adopted == [new_handle]
    assert mihomo_yaml.read_text(encoding="utf-8") == "proxies: old\n"


def test_refresh_fallback_runs_in_worker_thread(tmp_path, fake_home, monkeypatch):
    """Round4 P1-3：回退段的 stop_mihomo 必须在 worker 线程（不卡事件循环）。"""
    import threading

    profile = _write_profile(tmp_path)
    threads: list[threading.Thread] = []
    handle = object()

    async def bad_validate(*a, **k):
        return {"ok": False, "output": "broken"}

    def fake_stop(h):
        threads.append(threading.current_thread())

    monkeypatch.setattr("net.process.stop_mihomo", fake_stop)
    monkeypatch.setattr("net.process.start_mihomo", lambda **kw: object())

    async def go():
        loop_thread = threading.current_thread()
        await subs.refresh_subscriptions(
            _net_config([{"id": "s", "kind": "file", "path": str(profile), "priority": 1}]),
            state={"secret": "s"},
            store_config_path=tmp_path / "config.yaml",
            mihomo_yaml=tmp_path / "mihomo.yaml",
            history_path=tmp_path / "history.jsonl",
            base_url="http://x", secret="s",
            validate=bad_validate,
            reload=_noop_reload,
            process_handle=handle,
            now=15.0,
        )
        return loop_thread

    loop_thread = _run(go())
    assert len(threads) == 1 and threads[0] is not loop_thread
