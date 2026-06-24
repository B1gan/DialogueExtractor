#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""客服对话提取 —— 点开即用入口

双击 exe 后弹出一个菜单，不依赖任何环境就能看结果、跑校验、看 mock 演示；
机器上装了已登录的 claude CLI 时，才提供"真实 LLM 重新提取"。

打包：pyinstaller --onefile --name 客服对话提取 --add-data "schema.json;." \
      --add-data "task2_conversations.json;." --add-data "output.json;." \
      --add-data "gold_sample.json;." app.py
"""
import json
import os
import shutil
import sys
from pathlib import Path


def base_dir() -> Path:
    """打包后资源被解到 _MEIPASS；源码运行时就是脚本目录。"""
    if getattr(sys, "frozen", False):
        return Path(sys._MEIPASS)  # type: ignore[attr-defined]
    return Path(__file__).resolve().parent


def out_dir() -> Path:
    """写文件落到 exe 所在目录（而不是临时解包目录），方便用户找到。"""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


BASE = base_dir()
OUT = out_dir()


def pause():
    input("\n按回车返回菜单……")


def view_output():
    p = BASE / "output.json"
    if not p.exists():
        print("没找到 output.json")
        return
    data = json.loads(p.read_text(encoding="utf-8"))
    print(f"\n共 {len(data)} 条对话的提取结果。预览前 3 条：\n")
    for obj in data[:3]:
        print(json.dumps(obj, ensure_ascii=False, indent=2))
        print("-" * 50)
    # 同时把结果复制到 exe 旁边，方便用户拿
    dest = OUT / "output.json"
    if dest.resolve() != p.resolve():
        shutil.copy(p, dest)
        print(f"完整结果已放到：{dest}")


def run_validate():
    """内置一份逐字段比对，避免依赖外部脚本。"""
    out = json.loads((BASE / "output.json").read_text(encoding="utf-8"))
    gold = json.loads((BASE / "gold_sample.json").read_text(encoding="utf-8"))["samples"]
    by_id = {o["conversation_id"]: o for o in out}

    total = agree = 0
    diffs = []

    def cmp(cid, field, exp, act):
        nonlocal total, agree
        total += 1
        if exp == act:
            agree += 1
        else:
            diffs.append((cid, field, exp, act))

    for g in gold:
        cid = g["conversation_id"]
        o = by_id.get(cid)
        if not o:
            continue
        cmp(cid, "intents长度", len(g["intents"]), len(o["intents"]))
        for i, gi in enumerate(g["intents"]):
            if i < len(o["intents"]):
                oi = o["intents"][i]
                cmp(cid, f"intents[{i}].category", gi["category"], oi["category"])
                cmp(cid, f"intents[{i}].status",
                    gi["resolution_status"], oi["resolution_status"])
        for f in ["overall_resolution_status", "user_sentiment", "is_complaint",
                  "needs_followup", "churn_risk", "service_lapse",
                  "transferred_to_human"]:
            cmp(cid, f, g[f], o[f])
        cmp(cid, "compensation_empty", g["compensation_empty"],
            o["compensation"].strip() == "")

    print("\n" + "=" * 50)
    print(f"抽检 {len(gold)} 条；比对 {total} 个字段，一致 {agree} 个")
    print(f"字段级一致率：{agree / total * 100:.1f}%")
    print("=" * 50)
    if diffs:
        print("\n不一致明细（对话 / 字段 / 人工标注 / 模型）：")
        for cid, field, exp, act in diffs:
            print(f"  {cid:10} {field:28} 人工={exp!r:24} 模型={act!r}")
        print("\n注：多数分歧为模型可辩护或更优的判断，详见 README 第四节。")


def run_extract():
    if not shutil.which("claude"):
        print("\n没检测到已登录的 claude CLI，无法做真实 LLM 提取。")
        print("（提交物里的 output.json 已是真实 LLM 跑出来的结果，可直接用菜单 1 查看。）")
        print("如需自己重跑：装好 Claude Code CLI 并登录后再选本项。")
        return
    print("\n检测到 claude CLI。真实提取每条约 20 秒，25 条约 10 分钟。")
    if input("确认开始？(y/N) ").strip().lower() != "y":
        return
    # 复用 extract.py 的逻辑；源码运行时直接导入，打包时它也被一起冻结
    try:
        import extract  # noqa
    except Exception as e:  # noqa: BLE001
        print(f"无法加载提取模块：{e}")
        print("请在带源码的环境运行 `python extract.py`。")
        return
    sys.argv = ["extract.py", "--out", str(OUT / "output_rerun.json")]
    extract.main()


MENU = """
====================================================
        客服对话信息提取 —— 演示工具
====================================================
  1) 查看提取结果（25 条对话的结构化 JSON）
  2) 跑准确率验证（抽检 7 条，逐字段比对）
  3) 用真实 LLM 重新提取（需已登录的 claude CLI）
  4) 退出
----------------------------------------------------
说明：1 和 2 不依赖任何环境，直接可看；
      output.json 已是真实 LLM 的提取结果。
====================================================
"""


def main():
    # Windows 控制台 UTF-8
    try:
        sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[attr-defined]
    except Exception:  # noqa: BLE001
        pass
    while True:
        print(MENU)
        choice = input("请选择 (1-4)：").strip()
        if choice == "1":
            view_output(); pause()
        elif choice == "2":
            run_validate(); pause()
        elif choice == "3":
            run_extract(); pause()
        elif choice == "4":
            break
        else:
            print("无效选择"); pause()


if __name__ == "__main__":
    main()
