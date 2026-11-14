"""net 层集中默认常量。

把 mihomo 相关的默认地址、端口、二进制路径与状态目录集中到一处，
便于后续 gateway 装配（todo 4+）时统一引用，避免散落的魔法值。
"""

from __future__ import annotations

import os
from pathlib import Path

__all__ = [
    "MIXED_PORT",
    "EC_URL",
    "LISTENER_BASE_PORT",
    "STATE_DIR",
    "MIHOMO_BIN",
]

MIXED_PORT = 7890
EC_URL = "http://127.0.0.1:9090"
LISTENER_BASE_PORT = 7891
STATE_DIR = Path.home() / ".local/share/neko-olmr/net"
MIHOMO_BIN = os.environ.get("NEKO_MIHOMO_BIN", "/usr/bin/mihomo")
