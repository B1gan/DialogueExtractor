#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""客服对话信息提取 —— 交互入口（打包成 exe 后双击即用）。

让不熟悉命令行的人也能用：
  1. 选一份对话 JSON 文件
  2. 选后端（真实 LLM / 离线 mock）
  3. 自动产出两份东西：结构化 JSON + 给主管直接读的周报 Markdown

核心逻辑全部复用 extract.py / report.py，本文件只负责交互。
"""
import json
import sys
from pathlib import Path

import extract
import report as report_mod

# 打包后资源解包到 _MEIPASS（临时目录）；产物则要落到 exe 旁边，用户才找得到
HERE = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
OUT_DIR = (Path(sys.executable).resolve().parent
           if getattr(sys, "frozen", False)
           else Path(__file__).resolve().parent)


def ask(prompt, default=None):
    s = input(prompt).strip()
    return s or default


def pick_input_file():
    """让用户给出输入文件路径；直接回车则用随附的示例数据（若存在）。"""
    sample = HERE / "task2_conversations.json"
    while True:
        hint = "（直接回车用随附示例 task2_conversations.json）" if sample.exists() else ""
        raw = ask(f"\n请输入对话 JSON 文件路径{hint}：\n> ")
        if not raw and sample.exists():
            return sample
        if not raw:
            print("  ! 没有随附示例，必须提供一个文件路径。")
            continue
        p = Path(raw.strip('"').strip("'"))
        if p.exists():
            return p
        print(f"  ! 找不到文件：{p}")


def pick_backend():
    print("\n选择提取后端：")
    print("  1) 真实 LLM（需本机已登录 claude CLI，逐条调用，较慢）")
    print("  2) 离线 mock（不调模型，用规则桩，秒出，仅用于演示流程）")
    choice = ask("请选择 (1/2，默认 2)：", "2")
    return "cli" if choice == "1" else "mock"


def run():
    print("=" * 56)
    print("        客服对话信息提取工具")
    print("=" * 56)
    print("把一份客服对话 JSON 提取成结构化数据，并生成一份给主管读的周报。")

    in_path = pick_input_file()
    backend = pick_backend()

    try:
        conversations = json.loads(in_path.read_text(encoding="utf-8"))
        extract.validate_input(conversations)
    except SystemExit as e:
        print(f"\n输入文件有问题：{e}")
        return
    except Exception as e:  # noqa: BLE001
        print(f"\n读取失败：{e}")
        return

    n = len(conversations)
    # 产物落到 exe 旁边（而非临时解包目录），文件名带上输入名，避免互相覆盖
    out_path = OUT_DIR / (in_path.stem + ".extracted.json")
    rep_path = OUT_DIR / (in_path.stem + ".report.md")

    print(f"\n共 {n} 条对话，后端={backend}。开始提取……")
    if backend == "cli":
        print("（真实 LLM 逐条调用，约每条十几秒，请耐心等待）")

    validator = extract.load_validator()
    results, failures = [], []
    for i, conv in enumerate(conversations, 1):
        print(f"[{i}/{n}] {conv.get('id', '?')} ...", flush=True)
        try:
            results.append(extract.run_one(conv, backend, validator))
        except Exception as e:  # noqa: BLE001
            print(f"  ! 失败：{e}")
            failures.append({"id": conv.get("id"), "error": str(e)})

    out_path.write_text(json.dumps(results, ensure_ascii=False, indent=2),
                        encoding="utf-8")
    md = report_mod.build_report(results, source_name=in_path.name)
    rep_path.write_text(md, encoding="utf-8")

    print("\n" + "=" * 56)
    print(f"完成：成功 {len(results)} 条，失败 {len(failures)} 条。")
    print(f"  结构化结果（给系统/分析用）：{out_path}")
    print(f"  周报（给主管直接读）        ：{rep_path}")
    print("=" * 56)


def main():
    try:
        run()
    except (KeyboardInterrupt, EOFError):
        print("\n已取消。")
    input("\n按回车键退出……")


if __name__ == "__main__":
    main()
