#!/usr/bin/env python3
"""ctx_range 区间语义测试（团队上下文区间：软上界 + 门槛过滤）。"""

from __future__ import annotations

import gateway.teams as teams


class FakeRegistry:
    def __init__(self, models):
        self.data = {"models": models, "providers": {}}

    def resolve_model(self, name):
        return self.data["models"].get(name)


def _team(members, ctx_range=None):
    team = {"kind": "policy", "members": members}
    if ctx_range is not None:
        team["ctx_range"] = ctx_range
    return team


M = {
    "small": {"ctx": 8192},
    "mid": {"ctx": 131072},
    "big": {"ctx": 1048576},
}


def _members(*names):
    return [{"ref": f"model:{n}", "weight": 1.0} for n in names]


def test_ctx_range_of_parses_and_normalizes():
    assert teams.ctx_range_of({"ctx_range": [8192, 131072]}) == (8192, 131072)
    assert teams.ctx_range_of({"ctx_range": [131072, 8192]}) == (8192, 131072)
    assert teams.ctx_range_of({"ctx_range": [0, 0]}) == (0, 0)
    assert teams.ctx_range_of({}) == (0, 0)
    assert teams.ctx_range_of(None) == (0, 0)
    assert teams.ctx_range_of({"ctx_range": [8192]}) == (0, 0)


def test_range_prefers_members_inside_band():
    reg = FakeRegistry(M)
    team = _team(_members("small", "mid", "big"), [16384, 262144])
    member, reason = teams.select_member(team, reg)
    assert reason is None
    assert member["model"] == "mid"  # 唯一落在区间内的成员


def test_range_upper_is_soft_when_nothing_inside():
    reg = FakeRegistry(M)
    team = _team(_members("small", "big"), [16384, 262144])
    member, reason = teams.select_member(team, reg)
    assert reason is None
    assert member["model"] == "big"  # 区间内无成员 → 忽略上界，仍有 lo 过滤


def test_range_lower_is_hard_with_ctx_hint():
    reg = FakeRegistry(M)
    team = _team(_members("small", "mid"), [65536, 0])
    member, _ = teams.select_member(team, reg, ctx_hint=200000)
    assert member is None or member["ctx"] >= 200000


def test_range_absent_behaves_as_before():
    reg = FakeRegistry(M)
    team = _team(_members("mid", "big"))
    member, reason = teams.select_member(team, reg)
    assert reason is None and member["model"] in {"mid", "big"}

def test_range_lower_never_empties_team():
    """下界过严时回退忽略区间：团队仍有可用成员（可用性优先）+ 记 warning。"""
    team = _team(_members("small", "mid"), ctx_range=[1048576, 0])
    member, reason = teams.select_member(team, FakeRegistry(M), ctx_hint=0)
    assert reason is None
    assert member and member["model"] in ("small", "mid")


def test_reason_is_all_filtered_not_all_cooling_when_ctx_hint_excludes_all():
    """ctx_hint 把成员全排除时应报 all_filtered（而不是误报 all_cooling）。"""
    team = _team(_members("small", "mid"))
    member, reason = teams.select_member(team, FakeRegistry(M), ctx_hint=1048576 * 2)
    assert member is None
    assert reason == teams.ALL_FILTERED
