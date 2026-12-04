"""账号入池自动同步：上游模型并入（幂等、只收文本输出）"""
from gateway import gateway as gw
from gateway.registry import Registry


def _reg(tmp_path, monkeypatch):
    reg = Registry(tmp_path / "registry.json", {"version": 1, "models": {}, "default": "x"})
    monkeypatch.setattr(gw, "REG", reg)
    monkeypatch.setattr(gw, "_registry_save", lambda: None)
    return reg


def test_merge_upstream_adds_only_new_text_models(tmp_path, monkeypatch):
    reg = _reg(tmp_path, monkeypatch)
    items = [
        {"id": "m-new", "output_modalities": ["text"], "context_length": 200000},
        {"id": "m-img", "output_modalities": ["image"], "context_length": 1},
        {"id": "m-new", "output_modalities": ["text"]},  # 重复项
    ]
    added = gw._merge_upstream_models("p1", items)
    assert added == ["m-new"]
    cfg = reg.models()["m-new"]
    assert cfg["upstream_model"] == "m-new" and cfg["ctx"] == 200000
    assert "m-img" not in reg.models()
    # 幂等：第二次不再新增
    assert gw._merge_upstream_models("p1", items) == []


def test_merge_upstream_defaults_ctx(tmp_path, monkeypatch):
    reg = _reg(tmp_path, monkeypatch)
    gw._merge_upstream_models("p1", [{"id": "m2", "output_modalities": ["text"]}])
    assert reg.models()["m2"]["ctx"] == 131072
