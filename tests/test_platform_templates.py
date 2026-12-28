"""service 模板与部署模板静态校验（P0.3 T4）。

只读文件、不安装不启用任何服务：
- deploy/launchd/*.plist 可被 plistlib 解析且含 Label/ProgramArguments/RunAtLoad/KeepAlive
- deploy/systemd/llm-gateway.service 含 ExecStart= 与 KillMode=mixed
- deploy/windows/olmr-gateway.xml 为合法 XML 且含 Command/Arguments
"""
import plistlib
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LAUNCHD_DIR = ROOT / "deploy" / "launchd"
SYSTEMD_UNIT = ROOT / "deploy" / "systemd" / "llm-gateway.service"
WINDOWS_XML = ROOT / "deploy" / "windows" / "olmr-gateway.xml"


def test_launchd_plists_parse_and_have_required_keys():
    plists = sorted(LAUNCHD_DIR.glob("*.plist"))
    names = {p.name for p in plists}
    assert {"olmr-gateway.plist", "olmr-mihomo.plist"} <= names
    for path in plists:
        data = plistlib.loads(path.read_bytes())
        assert isinstance(data, dict), path.name
        for key in ("Label", "ProgramArguments", "RunAtLoad", "KeepAlive"):
            assert key in data, f"{path.name} missing {key}"
        assert isinstance(data["ProgramArguments"], list) and data["ProgramArguments"], path.name
        assert data["Label"], path.name


def test_systemd_unit_has_execstart_and_killmode_mixed():
    text = SYSTEMD_UNIT.read_text(encoding="utf-8")
    assert "ExecStart=" in text
    assert "KillMode=mixed" in text


def test_windows_task_xml_is_valid_and_has_command_arguments():
    tree = ET.parse(WINDOWS_XML)
    root = tree.getroot()
    tags = {elem.tag.split("}", 1)[-1] for elem in root.iter()}
    assert "Task" in tags
    assert "Command" in tags
    assert "Arguments" in tags
    command = next(elem for elem in root.iter() if elem.tag.endswith("Command"))
    arguments = next(elem for elem in root.iter() if elem.tag.endswith("Arguments"))
    assert (command.text or "").strip()
    assert (arguments.text or "").strip()
