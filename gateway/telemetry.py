"""遥测块存储（原始调用 / 分钟聚合）。

设计要点：
- 每个数据块固定大小（默认 1 MiB），写满即滚动到新块，文件名带起始时间与 pid；
- 保留期（keep_s）与总容量（max_bytes）分别可配，裁剪按块整体删除；
- 纯 stdlib、零第三方依赖，任何 IO 失败都静默（遥测不得影响请求路径）；
- 读侧按时间范围流式遍历，供 WebUI 的日历/时钟历史查询使用。

本模块不 import gateway，可被独立测试。
"""

from __future__ import annotations

import json
import os
import time

MIB = 1024 * 1024

DEFAULTS: dict[str, float] = {
    "raw_keep_s": 7 * 86400,        # 原始调用保留 7 天
    "raw_max_mib": 256,             # 原始调用最多 256 MiB
    "rollup_keep_s": 30 * 86400,    # 分钟聚合保留 30 天
    "rollup_max_mib": 64,           # 分钟聚合最多 64 MiB
    "telemetry_block_mib": 1,       # 每块 1 MiB
}


class BlockStore:
    """按固定块大小滚动的 JSONL 追加存储。"""

    def __init__(self, root: str, prefix: str, *, block_bytes: int = MIB,
                 keep_s: float = 7 * 86400, max_bytes: int = 256 * MIB) -> None:
        self.root = root
        self.prefix = prefix
        self.block_bytes = max(1024, int(block_bytes))
        self.keep_s = float(keep_s)
        self.max_bytes = max(self.block_bytes, int(max_bytes))
        self._fh = None
        self._path: str | None = None
        self._size = 0
        self._seq = 0

    # ---------------- 写 ----------------
    def _open(self, now: float) -> None:
        os.makedirs(self.root, exist_ok=True)
        self._seq += 1
        self._path = os.path.join(
            self.root, f"{self.prefix}-{int(now)}-{self._seq}-{os.getpid()}.jsonl"
        )
        self._fh = open(self._path, "a", encoding="utf-8")
        try:
            self._size = os.path.getsize(self._path)
        except OSError:
            self._size = 0

    def append(self, row: dict, now: float | None = None) -> None:
        now = time.time() if now is None else now
        line = json.dumps(row, ensure_ascii=False, separators=(",", ":")) + "\n"
        need = len(line.encode("utf-8"))
        try:
            if self._fh is None or (self._size > 0 and self._size + need > self.block_bytes):
                self.close()
                self._open(now)
            self._fh.write(line)  # type: ignore[union-attr]
            self._size += need
        except Exception:
            self.close()

    def flush(self) -> None:
        try:
            if self._fh is not None:
                self._fh.flush()
        except Exception:
            pass

    def close(self) -> None:
        try:
            if self._fh is not None:
                self._fh.close()
        except Exception:
            pass
        self._fh = None
        self._path = None
        self._size = 0

    # ---------------- 读 ----------------
    def blocks(self) -> list[tuple[float, str, int]]:
        """返回 [(起始时间, 路径, 大小)]，按时间升序。"""
        out: list[tuple[float, str, int]] = []
        try:
            names = os.listdir(self.root)
        except OSError:
            return out
        for name in names:
            if not name.startswith(self.prefix + "-") or not name.endswith(".jsonl"):
                continue
            path = os.path.join(self.root, name)
            stem = name[:-6]
            parts = stem.split("-")
            try:
                start = float(parts[1])
            except (IndexError, ValueError):
                try:
                    start = os.path.getmtime(path)
                except OSError:
                    continue
            try:
                size = os.path.getsize(path)
            except OSError:
                size = 0
            out.append((start, path, size))
        out.sort()
        return out

    def iter_rows(self, since: float = 0.0, until: float = float("inf")):
        for start, path, _ in self.blocks():
            if start > until:
                continue
            try:
                with open(path, encoding="utf-8") as fh:
                    for line in fh:
                        line = line.strip()
                        if not line:
                            continue
                        try:
                            row = json.loads(line)
                        except Exception:
                            continue
                        if not isinstance(row, dict):
                            continue
                        ts = float(row.get("ts") or 0)
                        if ts < since or ts > until:
                            continue
                        yield row
            except OSError:
                continue

    # ---------------- 维护 ----------------
    def prune(self, now: float | None = None) -> dict:
        now = time.time() if now is None else now
        cutoff = now - self.keep_s
        blocks = self.blocks()
        removed = 0
        keep: list[tuple[float, str, int]] = []
        for start, path, size in blocks:
            if start < cutoff and not self._is_current(path):
                try:
                    os.remove(path)
                    removed += 1
                except OSError:
                    pass
            else:
                keep.append((start, path, size))
        total = sum(s for _, _, s in keep)
        for start, path, size in keep:
            if total <= self.max_bytes:
                break
            if self._is_current(path):
                continue
            try:
                os.remove(path)
                removed += 1
                total -= size
            except OSError:
                pass
        return {"removed": removed, "bytes": total, "blocks": len(keep)}

    def _is_current(self, path: str) -> bool:
        return self._path is not None and os.path.abspath(path) == os.path.abspath(self._path)

    def stats(self) -> dict:
        blocks = self.blocks()
        return {
            "blocks": len(blocks),
            "bytes": sum(s for _, _, s in blocks),
            "oldest": blocks[0][0] if blocks else None,
            "newest": blocks[-1][0] if blocks else None,
            "block_bytes": self.block_bytes,
            "keep_s": self.keep_s,
            "max_bytes": self.max_bytes,
        }
