"""registry v2：提供者实体与派生模型镜像（t2）。

纯逻辑模块，不 import fastapi/httpx。支持两种文件格式：

- **v1**（无 `providers` 键，现状）：`models` 是 source of truth。
  `save()` 原样写回（绝不创建 providers 键），`models()` 返回活 dict。
- **v2**（有 `providers` 键）：`providers` 是 online 模型的 source of truth，
  `models` 是派生镜像。`save()` 先把镜像的 online 条目 re-split 回 providers
  （旧写路径直接改 `REG["models"]` 也不会丢），再重算镜像并原子写盘。

不变量：任何模式下 `Registry.models()` 派生结果与旧 `models` 逐字段相等
（base_url/key_path/proxy 等上移字段的值不变，只是存放位置变了）。
"""
from __future__ import annotations

import json
import logging
import time
from collections.abc import Iterable
from copy import deepcopy
from pathlib import Path
from typing import Any

#: 可上移到 provider 的自动提升候选（模型子条目只保留与 provider 默认不同的值）。
#: 注意：`model_prefix` **故意不自动提升**——它有 pin 语义（_pinned_model /
#: pick_online_backend 前缀命中），缺键(不 pin) ≠ 空列表(不 pin) 之外还有
#: 「全体继承会改变路由行为」的零回归风险；provider 可显式携带 model_prefix
#: 作为默认字段（save 时随 base 合并进镜像），但 t2 阶段绝不自动合成。
LIFT_CANDIDATES = ("backend", "base_url", "key_path", "proxy",
                   "retry", "limits", "notify", "accounts")

#: 数据面契约版本（REWRITE-STUDY §4 冻结）：save() 写盘前递增 data["version"]；
#: load() 只记录+记日志，不拒绝低版本（为未来「数据面只接受 version>=本地」预留）。
CURRENT_SCHEMA_VERSION = 1
_log = logging.getLogger(__name__)

#: 只能由 provider/全局层决定、模型子条目不可覆盖的字段。
#: 子条目出现这些键 → ValueError（否则一个模型就能改写连接目标，继承语义失效）。
FROZEN_FIELDS = frozenset({"base_url", "key_path", "proxy", "dialect"})

_META_KEYS = ("id", "models", "enabled", "provider_group")


def _provider_enabled(provider: dict[str, Any]) -> bool:
    """provider 是否启用（缺省 true；仅显式 false 才禁用）。"""
    return bool(provider.get("enabled", True))


def _stamp() -> str:
    return time.strftime("%Y%m%d-%H%M%S")


def _host_slug(base_url: str | None) -> str:
    """base_url → 可读 provider id：https://apihub.agnes-ai.com/v1 → apihub-agnes-ai-com"""
    if not base_url:
        return "local"
    host = str(base_url).split("//", 1)[-1].split("/", 1)[0]
    return host.replace(".", "-")


def _base_fields(provider: dict[str, Any]) -> dict[str, Any]:
    """provider 条目去掉 meta 键后的「默认字段」基座（None 值剔除，避免污染镜像）。"""
    return {k: v for k, v in provider.items()
            if k not in _META_KEYS and v is not None}


def _diff(cfg: dict[str, Any], base: dict[str, Any]) -> dict[str, Any]:
    """cfg 相对 base 的差异集（镜像条目 → 模型子条目）。缺失视为 None 比较。"""
    out: dict[str, Any] = {}
    for k, v in cfg.items():
        if k in _META_KEYS or k in FROZEN_FIELDS:
            # FROZEN 字段只能在 provider/全局层设置；镜像里被直改的值不写回子条目，
            # 否则 save→load 会因子条目覆盖不可继承字段而崩溃（直改镜像的防御）。
            continue
        if base.get(k, None) != v:
            out[k] = v
    return out


def _deep_merge(dst: dict[str, Any], src: dict[str, Any]) -> dict[str, Any]:
    """把 src 递归并入 dst（dict 递归合并，其余按 src 覆盖），原地改并返回 dst。"""
    for k, v in src.items():
        if isinstance(v, dict) and isinstance(dst.get(k), dict):
            _deep_merge(dst[k], v)
        else:
            dst[k] = deepcopy(v)
    return dst


class RegistryConflict(Exception):
    """名称已存在（端点映射 409）。"""


class RegistryMissing(Exception):
    """名称不存在（端点映射 404）。"""


class Registry:
    """registry 文档加载器 + 派生视图 + 备份写盘。

    顶层标量/容器访问走 dict 语义（``REG["default"]`` / ``REG.get("port_pool")`` /
    ``REG.setdefault("templates", {})``），与旧 ``json.load`` 结果兼容。
    """

    def __init__(self, path: str | Path, data: dict[str, Any]) -> None:
        self.path = Path(path)
        self.data = data
        self._derived: dict[str, dict] | None = None
        self.last_backup: Path | None = None
        _v = data.get("version", 0)
        self.version: int = _v if isinstance(_v, int) and _v >= 0 else 0
        if self.has_providers:
            self._validate_overrides()

    # ---- 顶层访问（dict 语义，保持 gateway.py 既有读法） -------------------
    def get(self, key: str, default: Any = None) -> Any:
        return self.data.get(key, default)

    def setdefault(self, key: str, default: Any) -> Any:
        return self.data.setdefault(key, default)

    def __getitem__(self, key: str) -> Any:
        return self.data[key]

    def __setitem__(self, key: str, value: Any) -> None:
        self.data[key] = value
        self._derived = None

    def __contains__(self, key: str) -> bool:
        return key in self.data

    @property
    def has_providers(self) -> bool:
        return "providers" in self.data

    # ---- 派生视图 -----------------------------------------------------------
    def models(self) -> dict[str, dict]:
        """flat 模型视图（两种模式都返回 ``data["models"]`` 这个活 dict）。

        v2 下镜像由 providers 派生，但**原地重建**（clear+update），因此调用方
        持有的别名（gateway.MODELS）在 save / 变更后仍然有效。
        """
        if self.has_providers:
            if self._derived is None:
                self._rebuild_mirror()
            self._derived = self.data["models"]
        else:
            self._derived = self.data.setdefault("models", {})
        return self._derived

    def resolved(self, name: str) -> dict:
        """单模型解析结果（深拷贝，改不影响 registry）。"""
        m = self.models()
        if name not in m:
            raise KeyError(name)
        return deepcopy(m[name])

    # ---- 继承解析与覆盖集（t4） ---------------------------------------------
    def _global_layer(self) -> dict[str, Any]:
        """全局默认层（policy_global）。当前不存在时为空层，不发明新键。"""
        layer = self.data.get("policy_global") or {}
        return layer if isinstance(layer, dict) else {}

    def _find_child(self, name: str) -> tuple[dict[str, Any], dict[str, Any]] | None:
        """返回 (provider, 子条目 override)；v1 或非 provider 子模型 → None。"""
        for provider in (self.data.get("providers") or {}).values():
            children = provider.get("models") or {}
            if name in children:
                return provider, (children[name] or {})
        return None

    @staticmethod
    def _check_override(name: str, override: dict[str, Any]) -> None:
        bad = sorted(FROZEN_FIELDS & set(override))
        if bad:
            raise ValueError(
                f"模型 {name} 覆盖了不可继承字段: {', '.join(bad)}"
                f"（仅 provider/全局层可设置）")

    def _validate_overrides(self) -> None:
        for provider in (self.data.get("providers") or {}).values():
            for child, override in (provider.get("models") or {}).items():
                self._check_override(child, override or {})

    def resolve_model(self, name: str) -> dict:
        """按 全局默认 < provider < 模型覆盖 深合并解析（深拷贝）。

        v2 的 provider 子模型走三层；v1/本地模型走 全局层 + 自身 cfg。
        子条目若出现冻结字段 → ValueError（构造后原地改动也会在此拦截）。
        """
        merged: dict[str, Any] = {}
        _deep_merge(merged, self._global_layer())
        found = self._find_child(name) if self.has_providers else None
        if found is not None:
            provider, override = found
            self._check_override(name, override)
            _deep_merge(merged, _base_fields(provider))
            _deep_merge(merged, override)
            return merged
        m = self.models()
        if name not in m:
            raise KeyError(name)
        _deep_merge(merged, m[name])
        return merged

    def overrides(self, name: str) -> set[str]:
        """模型子条目相对 provider 的覆盖字段名集合。v1 / 非子模型 → 空集。"""
        if not self.has_providers:
            return set()
        found = self._find_child(name)
        if found is None:
            return set()
        _, override = found
        return {k for k in override if k not in _META_KEYS}

    def restore_inherit(self, name: str, fields: Iterable[str] | None = None) -> set[str]:
        """删除子条目的覆盖项（fields=None 全删），返回实际删除的字段名。

        v1 无 provider 继承层 → no-op。v2 删后重算镜像，保证随后 save() 的
        re-split 不会从旧镜像把覆盖项又写回去。
        """
        if not self.has_providers:
            return set()
        found = self._find_child(name)
        if found is None:
            raise KeyError(name)
        override = found[1]
        removed = set(override) if fields is None else (set(fields) & set(override))
        for field in removed:
            del override[field]
        self._rebuild_mirror()
        return removed

    def derived_models(self) -> dict[str, dict]:
        return {k: deepcopy(v) for k, v in self.models().items()}

    def _derive_from_providers(self) -> dict[str, dict]:
        out: dict[str, dict] = {}
        for cfg in (self.data.get("models") or {}).values():
            pass  # v2 下镜像可能过期：先收非 online 条目（本地/static/router 不归 provider）
        for name, cfg in (self.data.get("models") or {}).items():
            if str((cfg or {}).get("backend") or "").lower() != "online":
                out[name] = cfg
        for provider in (self.data.get("providers") or {}).values():
            if not _provider_enabled(provider):
                continue
            base = _base_fields(provider)
            for child, override in (provider.get("models") or {}).items():
                merged = dict(base)
                merged.update(override or {})
                out[child] = merged
        return out

    def providers_view(self) -> dict[str, dict]:
        """provider 视图。v1：按 (base_url,key_path,proxy) 三元组即时合成（只读，不落盘）；
        v2：直接返回文档中的 providers。"""
        if self.has_providers:
            return deepcopy(self.data["providers"])
        view: dict[str, dict] = {}
        groups: dict[tuple, list[tuple[str, dict]]] = {}
        for name, cfg in self.models().items():
            if str((cfg or {}).get("backend") or "").lower() != "online":
                continue
            key = (cfg.get("base_url"), cfg.get("key_path"), cfg.get("proxy"))
            groups.setdefault(key, []).append((name, cfg))
        for key, items in groups.items():
            base_url, key_path, proxy = key
            pid = _host_slug(base_url)
            taken = set(view)
            while pid in taken:
                pid += "-2"
            common = {k: items[0][1].get(k) for k in LIFT_CANDIDATES}
            for _, cfg in items[1:]:
                for k in list(common):
                    if cfg.get(k) != common[k]:
                        common[k] = None
            base = {"id": pid, "backend": "online",
                    "base_url": base_url, "key_path": key_path, "proxy": proxy}
            for k, v in common.items():
                if v is None:
                    continue
                if k not in ("base_url", "key_path", "proxy"):
                    base[k] = v
            # 三字段中值为 None 的不入 base（原 cfg 可能根本没有该键）：
            for k in ("base_url", "key_path", "proxy"):
                if base.get(k) is None:
                    base.pop(k, None)
            children = {n: _diff(cfg, base) for n, cfg in items}
            view[pid] = {**base, "models": children}
        return view

    # ---- 写盘 ---------------------------------------------------------------
    def _resplit_v2(self) -> None:
        """把镜像里的 online 条目 re-split 回 providers（含旧写路径的直接改动）。"""
        data = self.data
        providers = data.setdefault("providers", {})
        mirror = data.get("models") or {}
        online = {n: c for n, c in mirror.items()
                  if str((c or {}).get("backend") or "").lower() == "online"}
        # 1) 已归属的子条目：按当前镜像更新 override；镜像中消失的移除
        #    禁用 provider 的子条目不在镜像中 → 原样保留（避免禁用即丢模型定义）
        for pid, p in providers.items():
            if not _provider_enabled(p):
                continue
            base = _base_fields(p)
            kept = {}
            for child in list((p.get("models") or {}).keys()):
                if child in online:
                    kept[child] = _diff(online[child], base)
            p["models"] = kept
        # 2) 未归属的 online 条目：找三元组相同的 provider 挂入，否则新建
        attributed = {n for p in providers.values() for n in (p.get("models") or {})}
        for name, cfg in online.items():
            if name in attributed:
                continue
            owner = None
            for pid, p in providers.items():
                if not _provider_enabled(p):
                    continue
                base = _base_fields(p)
                if all(base.get(k) == cfg.get(k) for k in ("base_url", "key_path", "proxy")) \
                        and name not in (p.get("models") or {}):
                    owner = pid
                    break
            if owner is not None:
                providers[owner]["models"][name] = _diff(cfg, _base_fields(providers[owner]))
                continue
            key = (cfg.get("base_url"), cfg.get("key_path"), cfg.get("proxy"))
            pid = _host_slug(key[0])
            taken = set(providers)
            while pid in taken:
                pid += "-2"
            common = {k: cfg.get(k) for k in LIFT_CANDIDATES
                      if cfg.get(k) is not None}
            base = {"id": pid, "backend": "online"}
            for k, v in (("base_url", key[0]), ("key_path", key[1]), ("proxy", key[2])):
                if v is not None:
                    base[k] = v
            base.update(common)
            providers[pid] = {**base, "models": {name: _diff(cfg, base)}}
        # 3) 无子条目的 provider 移除；重算镜像
        self.data["providers"] = {k: v for k, v in providers.items() if v.get("models")}
        self._rebuild_mirror()

    def _rebuild_mirror(self) -> None:
        out: dict[str, dict] = {}
        for name, cfg in (self.data.get("models") or {}).items():
            if str((cfg or {}).get("backend") or "").lower() != "online":
                out[name] = cfg
        for provider in (self.data.get("providers") or {}).values():
            if not _provider_enabled(provider):
                continue
            base = _base_fields(provider)
            for child, override in (provider.get("models") or {}).items():
                merged = dict(base)
                merged.update(override or {})
                out[child] = merged
        # 原地更新：调用方可能持有 data["models"] 别名（gateway.MODELS）
        mirror = self.data.get("models")
        if mirror is None:
            self.data["models"] = out
        else:
            mirror.clear()
            mirror.update(out)
        self._derived = None

    def _backup_path(self) -> Path:
        stamp = _stamp()
        bak = self.path.with_name(f"{self.path.name}.bak-{stamp}")
        n = 1
        while bak.exists():  # 同一秒多次写盘不得互相覆盖（每个写操作都要留 1 份）
            bak = self.path.with_name(f"{self.path.name}.bak-{stamp}-{n}")
            n += 1
        return bak

    def save(self) -> Path:
        """备份（含旧 version）+ 递增 version +（v2 时 re-split + 镜像重算）+ 原子写盘。"""
        if self.has_providers:
            self._resplit_v2()
        self._derived = None
        self.last_backup = None
        if self.path.exists():
            bak = self._backup_path()
            bak.write_text(self.path.read_text(), encoding="utf-8")
            self.last_backup = bak
        # 契约版本：缺省 0 → 1；每次写盘 +1。备份已先落旧内容（含旧 version）。
        # 原子写失败时回滚内存 version/data，避免内存升版而磁盘仍旧 → 进程半更新态。
        old_version = self.version
        old_data_version_present = "version" in self.data
        old_data_version = self.data.get("version")
        # 高版本文件（来自更新网关）：保持版本号不递增，避免伪装成更高版本破坏前向兼容。
        if self.version > CURRENT_SCHEMA_VERSION:
            _log.warning("save(): registry version=%d > CURRENT=%d，保持版本不递增（避免伪装更高版本）",
                         self.version, CURRENT_SCHEMA_VERSION)
        else:
            self.version = self.version + 1
            self.data["version"] = self.version
        tmp = self.path.with_name(f".{self.path.name}.tmp")
        try:
            text = json.dumps(self.data, ensure_ascii=False, indent=2) + "\n"
            tmp.write_text(text, encoding="utf-8")
            tmp.replace(self.path)
        except Exception:
            # 回滚：json.dumps 之后的内存变更全部撤销（含 v2 re-split 造成的 derived 失效）。
            self.version = old_version
            if old_data_version_present:
                self.data["version"] = old_data_version
            else:
                self.data.pop("version", None)
            self._derived = None
            try:
                tmp.unlink(missing_ok=True)
            except Exception:  # noqa: BLE001
                pass
            raise
        self._prune_backups(keep=10)
        return self.path

    def _prune_backups(self, keep: int = 10) -> None:
        """备份轮转：仅保留最近 keep 份 .bak-*，防止长期运行磁盘无限增长。"""
        try:
            baks = sorted(
                self.path.parent.glob(f"{self.path.name}.bak-*"),
                key=lambda p: p.stat().st_mtime,
                reverse=True,
            )
            for old in baks[keep:]:
                old.unlink(missing_ok=True)
        except OSError:
            pass

    # ---- 变更 API（t5）：v1/v2 双模 -----------------------------------------
    def _ensure_providers(self) -> dict[str, dict]:
        """v1 显式变更 provider 前先把三元组合成视图落为实体（显式升级为 v2）。"""
        if not self.has_providers:
            self.data["providers"] = self.providers_view()
            self._derived = None
        return self.data.setdefault("providers", {})

    def _provider_for_triple(self, cfg: dict[str, Any]) -> str | None:
        for pid, provider in (self.data.get("providers") or {}).items():
            if not _provider_enabled(provider):
                continue
            base = _base_fields(provider)
            if all(base.get(k) == cfg.get(k)
                   for k in ("base_url", "key_path", "proxy")):
                return pid
        return None

    def _next_adhoc(self) -> str:
        providers = self.data.get("providers") or {}
        n = 1
        while f"adhoc-{n}" in providers:
            n += 1
        return f"adhoc-{n}"

    def _prune_providers(self) -> None:
        providers = self.data.get("providers") or {}
        for pid in [p for p, v in providers.items() if not (v.get("models") or {})]:
            del providers[pid]

    def _place_model(self, name: str, cfg: dict[str, Any]) -> None:
        providers = self._ensure_providers()
        for provider in providers.values():
            (provider.get("models") or {}).pop(name, None)
        pid = self._provider_for_triple(cfg)
        if pid is None:
            pid = self._next_adhoc()
            base: dict[str, Any] = {"id": pid, "backend": "online"}
            for k in ("base_url", "key_path", "proxy"):
                if cfg.get(k) is not None:
                    base[k] = cfg[k]
            providers[pid] = {**base, "models": {}}
        provider = providers[pid]
        # FROZEN 字段只能落在 provider 基座（子条目不可覆盖）：子级携带 FROZEN 值
        # 时上移/改写基座。变更合法性由端点层校验（ui_providers_edit update-model
        # 分支比对旧镜像，FROZEN 变更 → 400），Registry 层保持宽容。
        for k in FROZEN_FIELDS & set(cfg):
            if cfg[k] is not None:
                provider[k] = deepcopy(cfg[k])
        provider.setdefault("models", {})[name] = _diff(cfg, _base_fields(provider))
        self._prune_providers()
        self._rebuild_mirror()

    def add_model(self, name: str, cfg: dict[str, Any]) -> None:
        """新增模型：online → 归入三元组匹配的 provider（无匹配建 adhoc-<n>）；
        非 online（本地/static/router）直接入顶层 models（providers 不承载）。"""
        cfg = deepcopy(cfg)
        if name in self.models():
            raise RegistryConflict(name)
        if str(cfg.get("backend") or "").lower() != "online":
            self.data.setdefault("models", {})[name] = cfg
            self._derived = None
            return
        self._place_model(name, cfg)

    def update_model(self, name: str, cfg: dict[str, Any]) -> None:
        """整体替换该模型 cfg 后重新 diff（FROZEN 字段变更 = 改 provider 基座）。"""
        cfg = deepcopy(cfg)
        if name not in self.models():
            raise RegistryMissing(name)
        if str(cfg.get("backend") or "").lower() != "online" or not self.has_providers:
            self.data.setdefault("models", {})[name] = cfg
            self._derived = None
            return
        # 本地/static/router → online：顶层镜像源必须删除旧条目，否则 _rebuild_mirror 原样放回，类型变更失效。
        (self.data.get("models") or {}).pop(name, None)
        self._place_model(name, cfg)

    def remove_model(self, name: str) -> None:
        """删除模型；v2 下顺带剪除空 provider（镜像随后重建）。"""
        if name not in self.models():
            raise RegistryMissing(name)
        if not self.has_providers:
            del self.data.setdefault("models", {})[name]
            self._derived = None
            return
        # v2 镜像由两类来源重建：provider 子条目（online）+ data["models"] 的非 online 条目。
        # 本地/static/router 模型不在任何 provider 里，必须直接从镜像源删除，否则 _rebuild_mirror 会原样放回。
        cfg = (self.data.get("models") or {}).get(name) or {}
        if str(cfg.get("backend") or "").lower() != "online":
            (self.data.get("models") or {}).pop(name, None)
        for provider in (self.data.get("providers") or {}).values():
            (provider.get("models") or {}).pop(name, None)
        self._prune_providers()
        self._rebuild_mirror()

    def _assert_children_unique(self, children: dict[str, Any], exclude_pid: str | None = None) -> None:
        """子模型名在所有 provider 中必须唯一，否则 _find_child（取首个）与
        _rebuild_mirror（后者覆盖）解析分歧。"""
        for child in (children or {}):
            hit = self._find_child(child)
            if hit and hit[0].get("id") != exclude_pid:
                raise RegistryConflict(f"子模型 {child} 已属提供者 {hit[0].get('id')}")

    def add_provider(self, pid: str, cfg: dict[str, Any] | None = None) -> None:
        providers = self._ensure_providers()
        if pid in providers:
            raise RegistryConflict(pid)
        cfg = deepcopy(cfg or {})
        models = cfg.pop("models", {}) if isinstance(cfg, dict) else {}
        self._assert_children_unique(models)
        for child, override in (models or {}).items():
            self._check_override(child, override or {})
        if "provider_group" in cfg:
            cfg["provider_group"] = self._check_provider_group(cfg.get("provider_group"))
        base: dict[str, Any] = {"id": pid}
        base.update({k: v for k, v in cfg.items() if k != "id"})
        base.setdefault("backend", "online")
        providers[pid] = {**base, "models": models or {}}
        self._rebuild_mirror()

    def update_provider(self, pid: str, cfg: dict[str, Any] | None = None) -> None:
        providers = self._ensure_providers()
        if pid not in providers:
            raise RegistryMissing(pid)
        old = providers[pid]
        cfg = deepcopy(cfg or {})
        models = cfg.pop("models", None)
        if "provider_group" in cfg:
            cfg["provider_group"] = self._check_provider_group(cfg.get("provider_group"))
        base: dict[str, Any] = {"id": pid}
        base.update({k: v for k, v in cfg.items() if k != "id"})
        base.setdefault("backend", old.get("backend", "online"))
        new_models = old.get("models") if models is None else models
        self._assert_children_unique(new_models, exclude_pid=pid)
        providers[pid] = {**base, "models": new_models}
        for child, override in (providers[pid]["models"] or {}).items():
            self._check_override(child, override or {})
        self._rebuild_mirror()

    def _check_provider_group(self, group: Any) -> str:
        """校验 provider_group：空串或必须存在于 provider_groups；返回归一化值。"""
        g = str(group or "").strip()
        if not g:
            return ""
        raw = self.data.get("provider_groups")
        ids = {str(x.get("id")) for x in raw if isinstance(x, dict)} if isinstance(raw, list) else set()
        if g not in ids:
            raise ValueError(f"provider_group {g!r} 不存在于 provider_groups")
        return g

    def provider_groups(self) -> list[dict[str, str]]:
        """规范化后的分组列表（缺省/非列表 → []）。"""
        raw = self.data.get("provider_groups")
        if not isinstance(raw, list):
            return []
        out: list[dict[str, str]] = []
        for g in raw:
            if isinstance(g, dict) and g.get("id"):
                out.append({"id": str(g.get("id")), "name": str(g.get("name") or g.get("id"))})
        return out

    def add_provider_group(self, name: str) -> dict[str, str]:
        gname = str(name or "").strip()
        if not gname:
            raise ValueError("name 必填")
        groups = self.data.get("provider_groups")
        if not isinstance(groups, list):
            groups = []
            self.data["provider_groups"] = groups
        taken = {str(g.get("id")) for g in groups if isinstance(g, dict)}
        n = 1
        while f"g-{n}" in taken:
            n += 1
        grp = {"id": f"g-{n}", "name": gname}
        groups.append(grp)
        return dict(grp)

    def rename_provider_group(self, gid: str, name: str) -> dict[str, str]:
        gname = str(name or "").strip()
        if not gname:
            raise ValueError("name 必填")
        groups = self.data.get("provider_groups")
        for g in groups if isinstance(groups, list) else []:
            if isinstance(g, dict) and str(g.get("id")) == str(gid):
                g["name"] = gname
                return {"id": str(g.get("id")), "name": gname}
        raise RegistryMissing(gid)

    def remove_provider_group(self, gid: str) -> None:
        groups = self.data.get("provider_groups")
        if not isinstance(groups, list):
            raise RegistryMissing(gid)
        before = len(groups)
        self.data["provider_groups"] = [
            g for g in groups if not (isinstance(g, dict) and str(g.get("id")) == str(gid))
        ]
        if len(self.data["provider_groups"]) == before:
            raise RegistryMissing(gid)
        for provider in (self.data.get("providers") or {}).values():
            if isinstance(provider, dict) and str(provider.get("provider_group") or "") == str(gid):
                provider["provider_group"] = ""

    def set_provider_group(self, pid: str, group: str | None) -> str:
        providers = self._ensure_providers()
        if pid not in providers:
            raise RegistryMissing(pid)
        g = self._check_provider_group(group)
        providers[pid]["provider_group"] = g
        return g

    def set_provider_enabled(self, pid: str, enabled: bool) -> None:
        providers = self._ensure_providers()
        if pid not in providers:
            raise RegistryMissing(pid)
        providers[pid]["enabled"] = bool(enabled)
        self._rebuild_mirror()

    def set_provider_display_name(self, pid: str, display_name: str | None) -> None:
        providers = self._ensure_providers()
        if pid not in providers:
            raise RegistryMissing(pid)
        name = (display_name or "").strip()
        if name:
            providers[pid]["provider_display_name"] = name
        else:
            providers[pid].pop("provider_display_name", None)
        self._rebuild_mirror()

    def remove_provider(self, pid: str, cascade: bool = False) -> None:
        providers = self._ensure_providers()
        provider = providers.get(pid)
        if provider is None:
            raise RegistryMissing(pid)
        children = list((provider.get("models") or {}).keys())
        if children and not cascade:
            raise RegistryConflict(pid)
        if self.data.get("default") in children:
            raise RegistryConflict(f"默认模型 {self.data.get('default')} 属于该 provider（先 pin-default 换一个）")
        del providers[pid]
        self._rebuild_mirror()


def load(path: str | Path) -> Registry:
    """加载 registry 文档（v1/v2 自动识别）。文件缺失/损坏 → 带上下文的 ValueError。"""
    p = Path(path)
    try:
        raw = p.read_text(encoding="utf-8")
    except OSError as exc:
        raise ValueError(f"registry 不可读 {p}: {exc}") from exc
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ValueError(f"registry JSON 损坏 {p}: {exc}") from exc
    if not isinstance(data, dict):
        raise ValueError(f"registry 顶层必须是对象 {p}")
    reg = Registry(p, data)
    # 契约 v1：只记录+记日志，不拒绝低版本（数据面「只接受 version>=本地」预留）。
    if reg.version < CURRENT_SCHEMA_VERSION:
        _log.warning("registry version=%d < 本地 CURRENT_SCHEMA_VERSION=%d（%s，仅记录不拒绝）",
                     reg.version, CURRENT_SCHEMA_VERSION, p)
    elif reg.version > CURRENT_SCHEMA_VERSION:
        _log.warning("registry version=%d > 本地 CURRENT_SCHEMA_VERSION=%d（%s，可能来自更新版本网关）",
                     reg.version, CURRENT_SCHEMA_VERSION, p)
    return reg
