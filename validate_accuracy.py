#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""准确率验证：拿人工标注的 gold_sample.json 和模型 output.json 逐字段比对。

只比对枚举/布尔/数组结构这类有客观对错的字段；summary/resolution 是自由文本，
表述方式多样，不做自动字符串比对（会在报告里单独提示需人工读）。

比对的字段（每条对话）：
  会话级：overall_resolution_status, user_sentiment, is_complaint,
          needs_followup, churn_risk, service_lapse, transferred_to_human,
          compensation(只比对"有/无")
  诉求级：intents 数组长度；逐个元素的 category 和 resolution_status

用法：python validate_accuracy.py
"""
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
GOLD = HERE / "gold_sample.json"
OUT = HERE / "output.json"

SESSION_BOOL = ["is_complaint", "needs_followup", "churn_risk",
                "service_lapse", "transferred_to_human"]
SESSION_ENUM = ["overall_resolution_status", "user_sentiment"]


def main():
    gold = json.loads(GOLD.read_text(encoding="utf-8"))["samples"]
    out = {o["conversation_id"]: o for o in json.loads(OUT.read_text(encoding="utf-8"))}

    total = 0
    correct = 0
    mismatches = []  # (conv_id, field, expected, got)

    for g in gold:
        cid = g["conversation_id"]
        o = out.get(cid)
        if o is None:
            print(f"!! {cid} 不在 output.json 里，跳过")
            continue

        # 会话级枚举
        for f in SESSION_ENUM:
            total += 1
            if o.get(f) == g[f]:
                correct += 1
            else:
                mismatches.append((cid, f, g[f], o.get(f)))

        # 会话级布尔
        for f in SESSION_BOOL:
            total += 1
            if bool(o.get(f)) == g[f]:
                correct += 1
            else:
                mismatches.append((cid, f, g[f], o.get(f)))

        # compensation 只比对有/无
        total += 1
        got_has = bool((o.get("compensation") or "").strip())
        exp_has = not g["compensation_empty"]
        if got_has == (not g["compensation_empty"]):
            correct += 1
        else:
            mismatches.append((cid, "compensation(有/无)", exp_has, got_has))

        # intents 数组长度
        total += 1
        g_intents = g["intents"]
        o_intents = o.get("intents", [])
        if len(o_intents) == len(g_intents):
            correct += 1
        else:
            mismatches.append((cid, "intents数组长度", len(g_intents), len(o_intents)))

        # 逐个 intent 的 category 和 resolution_status（按位置对齐，长度不一致就比对到短的为止）
        for idx in range(min(len(g_intents), len(o_intents))):
            for f in ("category", "resolution_status"):
                total += 1
                if o_intents[idx].get(f) == g_intents[idx][f]:
                    correct += 1
                else:
                    mismatches.append(
                        (cid, f"intents[{idx}].{f}", g_intents[idx][f], o_intents[idx].get(f))
                    )

    print("=" * 60)
    print(f"抽检对话：{len(gold)} 条")
    print(f"比对字段总数：{total}")
    print(f"一致：{correct}")
    print(f"字段级准确率：{correct/total*100:.1f}%")
    print("=" * 60)
    if mismatches:
        print("\n不一致明细（对话 / 字段 / 人工标注 / 模型输出）：")
        for cid, f, exp, got in mismatches:
            print(f"  {cid:10s} {f:28s} 期望={exp!r:20} 模型={got!r}")
    else:
        print("\n全部字段一致。")
    print("\n注：summary / resolution 为自由文本，未参与自动比对，需人工通读确认语义无误。")


if __name__ == "__main__":
    main()
