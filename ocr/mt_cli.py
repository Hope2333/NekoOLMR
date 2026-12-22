#!/usr/bin/env python3
"""mt_cli.py — multi-tools lane 命令行（图像/视频理解、生成、设置、目录）。

只覆盖 multi-tools lane（look/look-video/nl/ml/img-gen/img-edit/vid-gen/
vid-status/media-models/settings-*）；OCR 批量仍走 `python ocr/ocr.py`。
stdout 只输出 JSON；错误进 stderr 并返回 1；argparse 用法错误返回 2。

用法：
  python ocr/mt_cli.py engines
  python ocr/mt_cli.py look a.png b.png --prompt "描述" --backend oxr
  python ocr/mt_cli.py vid-gen "海边日落" --duration 5 --ratio 16:9
  python ocr/mt_cli.py vid-status <video_id> --wait-s 120 --poll-interval 3
  python ocr/mt_cli.py settings-set vid_process_timeout_s=300 mt_video_mode=auto
"""
from __future__ import annotations

import argparse
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import multi_tools  # noqa: E402


def _resolve(name: str):
    """按名取 multi_tools 的公开函数（调用时取属性，避免导入时依赖并行新增函数）。"""
    fn = getattr(multi_tools, name, None)
    if fn is None:
        raise RuntimeError(f"multi_tools.{name} 未实现（需要同仓并行升级）")
    return fn


def _opt(**kwargs) -> dict:
    """只透传显式给出的参数（None 不传，交给函数默认值）。"""
    return {k: v for k, v in kwargs.items() if v is not None}


def _coerce(text: str):
    """KEY=VALUE 的值：能 json.loads 成 int/float/bool 就用，否则保持原字符串。"""
    try:
        val = json.loads(text)
    except (ValueError, TypeError):
        return text
    if isinstance(val, bool) or isinstance(val, (int, float)):
        return val
    return text


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        prog="multi-tools",
        description="NekoOLMR multi-tools lane CLI（stdout=JSON）",
    )
    sub = ap.add_subparsers(dest="cmd", metavar="<subcommand>")

    sub.add_parser("engines", help="多模态档健康（OXR VLM / 网关 chat / look 模型）")

    p = sub.add_parser("look", help="图像理解：图片+提示词 -> 文本")
    p.add_argument("files", nargs="+", help="1-5 张图片的绝对路径")
    p.add_argument("--prompt", default=None, help="提示词")
    p.add_argument("--model", default=None, help="网关视觉模型（backend=gateway 时）")
    p.add_argument("--backend", default=None, choices=["oxr", "gateway"], help="强制后端")

    p = sub.add_parser("look-video", help="视频理解：抽帧后走 look")
    p.add_argument("files", nargs="+", help="视频文件绝对路径")
    p.add_argument("--prompt", default=None, help="提示词")
    p.add_argument("--model", default=None, help="网关视觉模型")
    p.add_argument("--frames", type=int, default=None, help="抽帧数")
    p.add_argument("--fps", type=float, default=None, help="抽帧帧率")
    p.add_argument("--out-dir", default=None, help="抽帧落盘目录")

    p = sub.add_parser("nl", help="自然语言处理（text -> LLM 文本）")
    p.add_argument("text", help="输入文本")
    p.add_argument("--instruction", default=None, help="系统指令")
    p.add_argument("--model", default=None, help="网关模型")

    p = sub.add_parser("ml", help="机器语言处理（结构化/代码负载）")
    p.add_argument("data", help="JSON 字符串或普通字符串")
    p.add_argument("--task", default=None, help="任务标签（repair/schema-check/...）")
    p.add_argument("--model", default=None, help="模型")

    sub.add_parser("media-models", help="媒体模型目录（图像/视频生成可用模型）")

    p = sub.add_parser("img-gen", help="文生图（网关 /v1/images/generations）")
    p.add_argument("prompt", help="生成提示词")
    p.add_argument("--model", default=None, help="图像模型")
    p.add_argument("--n", type=int, default=None, help="张数")
    p.add_argument("--size", default=None, help="尺寸，如 512x512")
    p.add_argument("--out-dir", default=None, help="落盘目录")

    p = sub.add_parser("img-edit", help="图生图（1-5 张参考图）")
    p.add_argument("images", nargs="+", help="1-5 张参考图绝对路径")
    p.add_argument("--prompt", required=True, help="编辑指令")
    p.add_argument("--model", default=None, help="编辑模型")
    p.add_argument("--size", default=None, help="尺寸提示")
    p.add_argument("--out", default=None, help="结果落盘路径")

    p = sub.add_parser("vid-gen", help="文生视频（可带首帧图 URL）")
    p.add_argument("prompt", help="生成提示词")
    p.add_argument("--model", default=None, help="视频模型")
    p.add_argument("--duration", default=None, help="时长（秒）")
    p.add_argument("--ratio", default=None, help="画幅比，如 16:9")
    p.add_argument("--image-url", default=None, help="首帧图 URL/data-URL")
    p.add_argument("--extra", default=None, help="额外参数 JSON 对象")

    p = sub.add_parser("vid-status", help="查询视频生成任务状态（可轮询等待）")
    p.add_argument("video_id", help="任务 id")
    p.add_argument("--model", default=None, help="视频模型")
    p.add_argument("--wait-s", type=float, default=None,
                   help="最多轮询等待秒数（0=只查一次，默认 0）")
    p.add_argument("--poll-interval", type=float, default=None,
                   help="轮询间隔秒（默认 2.0，最小 0.2）")

    sub.add_parser("settings-get", help="读取 multi-tools 设置（mt_*）")

    p = sub.add_parser("settings-set", help="写入 multi-tools 设置：KEY=VALUE [...]")
    p.add_argument("changes", nargs="+", metavar="KEY=VALUE",
                   help="值能解析成 int/float/bool 就按类型写，否则字符串")

    return ap


def _dispatch(args: argparse.Namespace) -> dict:
    cmd = args.cmd
    if cmd == "engines":
        return _resolve("multi_engines")()
    if cmd == "look":
        return _resolve("look")(args.files, **_opt(prompt=args.prompt, model=args.model,
                                                   backend=args.backend))
    if cmd == "look-video":
        return _resolve("look_video")(args.files, **_opt(
            prompt=args.prompt, model=args.model, frames=args.frames,
            fps=args.fps, out_dir=args.out_dir))
    if cmd == "nl":
        return _resolve("nl_process")(args.text, **_opt(instruction=args.instruction,
                                                        model=args.model))
    if cmd == "ml":
        try:
            data = json.loads(args.data)
        except (ValueError, TypeError):
            data = args.data
        return _resolve("ml_process")(data, **_opt(task=args.task, model=args.model))
    if cmd == "media-models":
        return _resolve("media_models")()
    if cmd == "img-gen":
        return _resolve("img_gen")(args.prompt, **_opt(
            model=args.model, n=args.n, size=args.size, out_dir=args.out_dir))
    if cmd == "img-edit":
        return _resolve("img_edit")(args.images, args.prompt, **_opt(
            model=args.model, size=args.size, out_path=args.out))
    if cmd == "vid-gen":
        extra = None
        if args.extra is not None:
            try:
                extra = json.loads(args.extra)
            except ValueError as exc:
                raise ValueError(f"--extra 不是合法 JSON: {exc}") from exc
        return _resolve("vid_gen")(args.prompt, **_opt(
            model=args.model, duration=args.duration, ratio=args.ratio,
            image_url=args.image_url, extra=extra))
    if cmd == "vid-status":
        return _resolve("vid_status")(args.video_id, **_opt(
            model=args.model, wait_s=args.wait_s, poll_interval=args.poll_interval))
    if cmd == "settings-get":
        return _resolve("settings_get")()
    if cmd == "settings-set":
        changes: dict = {}
        for item in args.changes:
            if "=" not in item:
                raise ValueError(f"settings-set 需要 KEY=VALUE，收到: {item!r}")
            key, _, raw = item.partition("=")
            changes[key.strip()] = _coerce(raw)
        return _resolve("settings_set")(changes)
    raise ValueError(f"未知子命令: {cmd!r}（见 --help）")


def main(argv=None) -> int:
    ap = build_parser()
    args = ap.parse_args(argv)
    if not args.cmd:
        ap.print_help(sys.stderr)
        return 2
    try:
        out = _dispatch(args)
    except Exception as exc:  # 网关/引擎错误统一 → stderr + 退出码 1
        sys.stderr.write(f"error: {exc}\n")
        return 1
    print(json.dumps(out, ensure_ascii=False, indent=2, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
