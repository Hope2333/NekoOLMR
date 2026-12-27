"""遥测块存储（原始调用 / 分钟聚合）。

设计要点：
- 每个数据块固定大小（默认 1 MiB），写满即滚动到新块，文件名带起始时间与 pid；
- 时间分割（split_s > 0）：文件每经过 split_s 秒滚动一次（如按天切分），
  利于按段归档与压制；
- 保留期（keep_s）与总容量（max_bytes）分别可配，裁剪按块整体删除；
  keep_s <= 0 表示永久保存（不做任何自动删除）；
- 压制（xz_after_s > 0）：封存（非当前写入）且起始时间早于 now - xz_after_s
  的块逐个用 `xz -9` 压制为 <name>.jsonl.xz（无 xz 命令时回退 stdlib lzma preset 9），
  读侧透明支持 .jsonl 与 .jsonl.xz；
- 纯 stdlib、零第三方依赖，任何 IO 失败都静默（遥测不得影响请求路径）；
- 读侧按时间范围流式遍历，供 WebUI 的日历/时钟历史查询使用。

本模块不 import gateway，可被独立测试。
"""

from __future__ import annotations

import json
import lzma
import os
import shutil
import subprocess
import time

MIB = 1024 * 1024

DEFAULTS: dict[str, float] = {
    "raw_keep_s": 7 * 86400,        # 原始调用保留 7 天
    "raw_max_mib": 256,             # 原始调用最多 256 MiB
    "rollup_keep_s": 30 * 86400,    # 分钟聚合保留 30 天（0 = 永久保存）
    "rollup_max_mib": 64,           # 分钟聚合最多 64 MiB（永久保存时不裁剪）
    "telemetry_block_mib": 1,       # 每块 1 MiB
    "rollup_split_s": 86400.0,      # 聚合文件按 1 天滚动切分（0 = 仅按容量分块）
    "rollup_xz_after_s": 3600.0,    # 封存 1 小时后逐个 xz -9 压制（0 = 关闭）
}


class BlockStore:
    """按固定块大小滚动的 JSONL 追加存储。"""

    def __init__(self, root: str, prefix: str, *, block_bytes: int = MIB,
                 keep_s: float = 7 * 86400, max_bytes: int = 256 * MIB,
                 split_s: float = 0.0, xz_after_s: float = 0.0) -> None:
        self.root = root
        self.prefix = prefix
        self.block_bytes = max(1024, int(block_bytes))
        self.keep_s = float(keep_s)
        self.max_bytes = max(self.block_bytes, int(max_bytes))
        self.split_s = float(split_s)
        self.xz_after_s = float(xz_after_s)
        self._fh = None
        self._path: str | None = None
        self._size = 0
        self._seq = 0
        self._opened_at: float | None = None

    # ---------------- 写 ----------------
    def _open(self, now: float) -> None:
        os.makedirs(self.root, exist_ok=True)
        self._seq += 1
        self._path = os.path.join(
            self.root, f"{self.prefix}-{int(now)}-{self._seq}-{os.getpid()}.jsonl"
        )
        self._opened_at = now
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
            timed_out = (self.split_s > 0 and self._opened_at is not None
                         and now - self._opened_at >= self.split_s)
            if (self._fh is None or timed_out
                    or (self._size > 0 and self._size + need > self.block_bytes)):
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
        self._opened_at = None

    # ---------------- 读 ----------------
    def blocks(self) -> list[tuple[float, str, int]]:
        """返回 [(起始时间, 路径, 大小)]，按时间升序（含 .jsonl.xz 压制块）。"""
        out: list[tuple[float, str, int]] = []
        try:
            names = os.listdir(self.root)
        except OSError:
            return out
        for name in names:
            if not name.startswith(self.prefix + "-"):
                continue
            if name.endswith(".jsonl"):
                stem = name[:-6]
            elif name.endswith(".jsonl.xz"):
                stem = name[:-9]
            else:
                continue
            path = os.path.join(self.root, name)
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
                opener = lzma.open if path.endswith(".xz") else open
                with opener(path, "rt", encoding="utf-8") as fh:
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
            except Exception:
                continue

    # ---------------- 维护 ----------------
    def prune(self, now: float | None = None) -> dict:
        now = time.time() if now is None else now
        blocks = self.blocks()
        if self.keep_s <= 0:
            # 永久保存：不做任何自动删除（含容量上限）
            return {"removed": 0, "bytes": sum(s for _, _, s in blocks),
                    "blocks": len(blocks), "permanent": True}
        cutoff = now - self.keep_s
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

    def compress(self, now: float | None = None, max_files: int = 0) -> dict:
        """把封存（非当前写入）且 start <= now - xz_after_s 的块逐个用 xz -9 压制。
        xz_after_s <= 0 表示关闭压制；max_files > 0 时最多处理该数量（分批压制）。"""
        now = time.time() if now is None else now
        res: dict = {"compressed": 0, "bytes_before": 0,
                               "bytes_after": 0, "files": []}
        if self.xz_after_s <= 0:
            return res
        cutoff = now - self.xz_after_s
        try:
            cands = [(s, p, sz) for s, p, sz in self.blocks()
                     if not p.endswith(".xz") and not self._is_current(p)
                     and s <= cutoff]
        except Exception:
            return res
        if max_files and max_files > 0:
            cands = cands[:max_files]
        xz_bin = shutil.which("xz")
        for _, path, size in cands:
            target = path + ".xz"
            ok = False
            try:
                if xz_bin:
                    subprocess.run([xz_bin, "-9", "-f", path], check=False,
                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                   timeout=120)
                    ok = os.path.exists(target) and not os.path.exists(path)
                if not ok:
                    # 回退：stdlib lzma preset 9（缺 xz 命令或调用失败）
                    if os.path.exists(path):
                        with open(path, "rb") as fi, lzma.open(target, "wb", preset=9) as fo:
                            shutil.copyfileobj(fi, fo)
                        try:
                            os.remove(path)
                        except OSError:
                            pass
                    ok = os.path.exists(target) and not os.path.exists(path)
            except Exception:
                ok = os.path.exists(target) and not os.path.exists(path)
            if ok:
                try:
                    new_size = os.path.getsize(target)
                except OSError:
                    new_size = 0
                res["compressed"] += 1
                res["bytes_before"] += size
                res["bytes_after"] += new_size
                res["files"].append(os.path.basename(target))
        return res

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
            "split_s": self.split_s,
            "xz_after_s": self.xz_after_s,
            "compressed": sum(1 for _, p, _ in blocks if p.endswith(".xz")),
        }
