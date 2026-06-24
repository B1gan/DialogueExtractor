#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把结构化提取结果汇总成一份给客服主管直接读的周报。

输入是 extract.py 产出的结构化 JSON（一个数组），输出一份带时间戳的 Markdown。

这份周报的定位：先把全部对话结构化，再**按每个客服**归纳本周的异常对话——
也就是没解决的（问题没闭环）或对话结束时顾客仍情绪不好的。主管看这份就知道
每个客服手上还压着哪些事、哪些顾客没安抚好，而不是看公司整体的情绪百分比。
"""
from collections import defaultdict
from datetime import datetime

STATUS_CN = {
    "resolved": "已解决",
    "partially_resolved": "部分解决",
    "pending": "待跟进",
    "unresolved": "未解决",
    "abandoned": "用户放弃",
    "no_request": "无诉求",
}
SENTIMENT_CN = {
    "positive": "正面",
    "neutral": "中性",
    "negative": "负面",
    "very_negative": "强烈负面",
}

# 算作"没闭环"的处理状态（resolved 和 no_request 不算）
UNRESOLVED_STATUS = {"partially_resolved", "pending", "unresolved", "abandoned"}
# 算作"顾客仍不高兴"的情绪
BAD_SENTIMENT = {"negative", "very_negative"}


def _is_unresolved(r: dict) -> bool:
    return r["overall_resolution_status"] in UNRESOLVED_STATUS


def _is_unhappy(r: dict) -> bool:
    return r["user_sentiment"] in BAD_SENTIMENT


def _is_abnormal(r: dict) -> bool:
    """异常 = 没解决，或对话结束时顾客仍情绪不好。"""
    return _is_unresolved(r) or _is_unhappy(r)


def _reasons(r: dict) -> str:
    """这条为什么算异常，给主管一眼能懂的说明。"""
    tags = []
    if _is_unresolved(r):
        tags.append("问题未闭环（" + STATUS_CN.get(
            r["overall_resolution_status"], r["overall_resolution_status"]) + "）")
    if _is_unhappy(r):
        tags.append("结束时情绪" + SENTIMENT_CN.get(
            r["user_sentiment"], r["user_sentiment"]))
    return "；".join(tags)


def _summary(r: dict) -> str:
    return "；".join(it["summary"] for it in r["intents"])


def _resolution(r: dict) -> str:
    return "；".join(it["resolution"] for it in r["intents"])


def _category(r: dict) -> str:
    return "；".join(it["category"] for it in r["intents"])


def build_report(results: list, source_name: str = "") -> str:
    n = len(results)
    now = datetime.now().strftime("%Y-%m-%d %H:%M")
    lines = []
    w = lines.append

    w("# 客服对话周报")
    w("")
    w(f"- 生成时间：{now}")
    if source_name:
        w(f"- 数据来源：{source_name}")
    w(f"- 对话总数：{n} 条")
    w("")

    if n == 0:
        w("（没有可汇总的对话）")
        return "\n".join(lines)

    # 按客服分组
    by_agent = defaultdict(list)
    for r in results:
        by_agent[r["agent_name"]].append(r)
    agents = sorted(by_agent, key=lambda a: -len(by_agent[a]))

    abnormal_all = [r for r in results if _is_abnormal(r)]

    # ---- 一、各客服概况 ----
    w("## 一、各客服概况")
    w("")
    w("本周对话已全部结构化（逐条明细见最后一节）。下表按客服汇总，"
      "异常 = 问题没闭环，或对话结束时顾客仍情绪不好。")
    w("")
    w("| 客服 | 对话数 | 异常数 | 已解决 | 待跟进/未闭环 | 结束时情绪不好 |")
    w("|------|------|------|------|------|------|")
    for a in agents:
        rs = by_agent[a]
        ab = [r for r in rs if _is_abnormal(r)]
        resolved = sum(1 for r in rs if r["overall_resolution_status"] == "resolved")
        unresolved = sum(1 for r in rs if _is_unresolved(r))
        unhappy = sum(1 for r in rs if _is_unhappy(r))
        w(f"| {a} | {len(rs)} | {len(ab)} | {resolved} | {unresolved} | {unhappy} |")
    w(f"| **合计** | **{n}** | **{len(abnormal_all)}** | "
      f"**{sum(1 for r in results if r['overall_resolution_status'] == 'resolved')}** | "
      f"**{sum(1 for r in results if _is_unresolved(r))}** | "
      f"**{sum(1 for r in results if _is_unhappy(r))}** |")
    w("")

    # ---- 二、按客服的异常归纳（核心） ----
    w("## 二、各客服异常对话归纳")
    w("")
    if not abnormal_all:
        w("本周没有异常对话，所有问题均已闭环且顾客情绪正常。")
        w("")
    else:
        w("以下按客服列出需要关注的对话。每条标明问题、客服怎么处理的、"
          "以及为什么算异常，便于逐人复盘和跟进。")
        w("")
        for a in agents:
            ab = [r for r in by_agent[a] if _is_abnormal(r)]
            if not ab:
                continue
            w(f"### {a}（{len(ab)} 条异常）")
            w("")
            w("| 对话 | 渠道 | 诉求 | 客服处理 | 异常原因 |")
            w("|------|------|------|------|------|")
            for r in ab:
                w(f"| {r['conversation_id']} | {r['channel']} | "
                  f"{_category(r)}：{_summary(r)} | {_resolution(r)} | {_reasons(r)} |")
            w("")

    # ---- 三、待跟进清单（可直接派活） ----
    followups = [r for r in results if r["needs_followup"]]
    w("## 三、待跟进清单")
    w("")
    if followups:
        w("以下事项尚未闭环，需对应客服后续处理。")
        w("")
        w("| 对话 | 客服 | 待办 |")
        w("|------|------|------|")
        for r in followups:
            todos = "；".join(
                it["resolution"] for it in r["intents"]
                if it["resolution_status"] in ("pending", "partially_resolved"))
            todos = todos or _resolution(r)
            w(f"| {r['conversation_id']} | {r['agent_name']} | {todos} |")
    else:
        w("没有待跟进事项。")
    w("")

    # ---- 四、全部对话结构化明细 ----
    w("## 四、全部对话结构化明细")
    w("")
    w("全部对话的结构化结果，异常行已用 ⚠ 标出。")
    w("")
    w("| | 对话 | 渠道 | 客服 | 诉求 | 处理 | 状态 | 结束情绪 |")
    w("|------|------|------|------|------|------|------|------|")
    for r in results:
        flag = "⚠" if _is_abnormal(r) else ""
        w(f"| {flag} | {r['conversation_id']} | {r['channel']} | {r['agent_name']} "
          f"| {_category(r)}：{_summary(r)} | {_resolution(r)} "
          f"| {STATUS_CN.get(r['overall_resolution_status'], r['overall_resolution_status'])} "
          f"| {SENTIMENT_CN.get(r['user_sentiment'], r['user_sentiment'])} |")
    w("")

    return "\n".join(lines)
