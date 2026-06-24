#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""客服对话信息提取工具

读入一份客服对话 JSON，逐条调用 LLM 提取成结构化字段，用 schema.json 做校验，
输出结构化 JSON；可选地同时生成一份给主管直接读的周报（Markdown）。

输入格式：JSON 数组，每个元素形如
  {"id": "...", "channel": "在线", "agent": "小王",
   "turns": [{"role": "user"|"agent", "content": "..."}, ...]}

用法：
  python extract.py 对话.json                       # 提取，结果写到 对话.extracted.json
  python extract.py 对话.json -o out.json           # 指定输出
  python extract.py 对话.json --report 周报.md       # 同时生成周报
  python extract.py 对话.json --backend mock         # 不调模型，用规则桩跑通流程
"""
import argparse
import json
import re
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCHEMA_PATH = HERE / "schema.json"

CATEGORIES = ["退款退货", "物流配送", "优惠券", "账号安全", "商品咨询",
              "换货", "订单修改", "投诉建议", "闲聊无诉求", "其他"]
STATUSES = ["resolved", "partially_resolved", "pending",
            "unresolved", "abandoned", "no_request"]
SENTIMENTS = ["positive", "neutral", "negative", "very_negative"]

SYSTEM_RULES = f"""你是一个客服对话信息提取器。客服主管要用提取结果做周报。
给你一条客服对话，你只输出一个 JSON 对象，不要任何解释、不要 markdown 代码块。

字段定义：
- conversation_id / channel / agent_name：直接透传输入里的 id / channel / agent。
- intents：用户在这通对话里提的诉求列表，是数组。通常只有一个；一通对话提了多件事
  （比如又要退货又问快递）才有多个元素；纯闲聊也至少有一个元素。
  注意：同一类目下的不同物品要分别记成独立元素（如换两件衣服 = 两个换货诉求）。
  客服的内部动作（如"反馈给品控"）不算用户诉求，不要单列。每个元素含：
    - category：诉求类型，取值必须是其中之一：{CATEGORIES}
    - summary：一句话说用户问什么，只说问题本身，不写处理过程，≤30字。
    - resolution：客服为这个诉求做了什么，只写动作不复述问题；办完用"已…"，
      没闭环要后续跟进的用"待…"。
    - resolution_status：取值必须是其中之一：{STATUSES}
- overall_resolution_status：整通对话的状态，由各 intent 汇总。取值同上 6 选 1。
  汇总规则：全 resolved→resolved；有成有不成→partially_resolved；全挂起→pending；
  全没解决→unresolved；用户放弃→abandoned；纯闲聊→no_request。
- user_sentiment：用户在对话"结束时"的情绪（不是开场情绪）。取值：{SENTIMENTS}
- is_complaint：用户是否在投诉或明确不满（提建议不算投诉）。布尔。
- needs_followup：结束时是否还有没闭环、要客服后续跟进的事。布尔。
- churn_risk：用户是否有流失倾向（放弃购买、转去别家买、明说对我们没信心）。布尔。
- service_lapse：是不是我方先出错才导致这次对话（之前消息没人回、智能客服答非所问、
  连续发出问题商品等）。和 is_complaint 独立：这个是客观我方有错。布尔。
- transferred_to_human：对话中是否发生转人工。布尔。
- compensation：本次给用户的补偿，如"20元优惠券"、"免退货运费"；没有就空字符串。

边界处理：
- 多诉求：拆成 intents 多个元素，各自带状态，overall 按汇总规则。
- 转人工：transferred_to_human=true，通常 status=pending，needs_followup=true。
- 先抱怨再问正事：以用户真正想解决的诉求为准，抱怨反映到 sentiment 和 service_lapse。
- 信息缺失（不记得订单号/说不清型号）：照常提取，status 记 pending 或 abandoned，
  在 resolution 里点明缺了什么。
- 纯打招呼没下文：category=闲聊无诉求，status=no_request。
- 用户放弃（说不清就算了、转去别家）：status=abandoned；转去别家的还要 churn_risk=true。
- 情绪反转（暴怒被安抚）：sentiment 取结束时；但该置的 service_lapse 仍要置。
- 部分解决/给替代方案：status=partially_resolved。
- 挂起待跟进（承诺稍后回复、到货通知、重新派送）：status=pending，needs_followup=true。
- 投诉 vs 建议：真投诉 is_complaint=true；善意建议 is_complaint=false。

只输出 JSON 对象。"""

FEWSHOT_INPUT = {
    "id": "demo_multi", "channel": "在线", "agent": "示例",
    "turns": [
        {"role": "user", "content": "我想问下退货，对了我那个快递到了没"},
        {"role": "agent", "content": "两个问题都帮您查，订单号是？"},
        {"role": "user", "content": "退货 A123，快递 B456"},
        {"role": "agent", "content": "A123 退货已审核通过请寄回；B456 配送中预计今天到。"},
    ],
}
FEWSHOT_OUTPUT = {
    "conversation_id": "demo_multi", "channel": "在线", "agent_name": "示例",
    "intents": [
        {"category": "退款退货", "summary": "查退货申请进度",
         "resolution": "已审核通过，告知按地址寄回", "resolution_status": "resolved"},
        {"category": "物流配送", "summary": "询问另一单快递是否送达",
         "resolution": "已查到配送中，预计当天送达", "resolution_status": "resolved"},
    ],
    "overall_resolution_status": "resolved", "user_sentiment": "neutral",
    "is_complaint": False, "needs_followup": False, "churn_risk": False,
    "service_lapse": False, "transferred_to_human": False, "compensation": "",
}


def build_prompt(conv: dict) -> str:
    return "\n".join([
        SYSTEM_RULES,
        "\n多诉求示例（输入 -> 输出），照此格式：",
        "输入：\n" + json.dumps(FEWSHOT_INPUT, ensure_ascii=False, indent=2),
        "输出：\n" + json.dumps(FEWSHOT_OUTPUT, ensure_ascii=False, indent=2),
        "\n现在提取下面这条对话，只输出 JSON 对象：",
        json.dumps(conv, ensure_ascii=False, indent=2),
    ])


def call_cli(prompt: str, timeout: int = 180) -> str:
    proc = subprocess.run(["claude", "-p", prompt],
                          capture_output=True, text=True,
                          encoding="utf-8", timeout=timeout)
    if proc.returncode != 0:
        raise RuntimeError(f"claude CLI 退出码 {proc.returncode}: {proc.stderr[:300]}")
    return proc.stdout


def extract_json(text: str) -> dict:
    text = text.strip()
    fence = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, re.DOTALL)
    if fence:
        return json.loads(fence.group(1))
    start = text.find("{")
    if start == -1:
        raise ValueError("输出里找不到 JSON 对象")
    depth = 0
    for i in range(start, len(text)):
        if text[i] == "{":
            depth += 1
        elif text[i] == "}":
            depth -= 1
            if depth == 0:
                return json.loads(text[start:i + 1])
    raise ValueError("JSON 对象括号不闭合")


def mock_extract(conv: dict) -> dict:
    """规则桩：不调模型，按关键词造一个合法结果。仅用于离线跑通流程，不保证语义准确。"""
    text = " ".join(t["content"] for t in conv["turns"])
    user_txt = "".join(t["content"] for t in conv["turns"] if t["role"] == "user")

    def has(*kw):
        return any(k in text for k in kw)

    if has("换货", "换尺码", "换新", "换成"):
        category = "换货"
    elif has("退款", "退货"):
        category = "退款退货"
    elif has("优惠券", "满200"):
        category = "优惠券"
    elif has("异地登录", "账号", "密码"):
        category = "账号安全"
    elif has("快递", "签收", "派送", "配送", "快递柜", "改址", "补货", "送货"):
        category = "物流配送"
    elif has("取消"):
        category = "订单修改"
    elif has("建议", "投诉", "品控", "假货", "破服务"):
        category = "投诉建议"
    elif has("成分", "带上飞机", "哪个好", "颜色", "库存"):
        category = "商品咨询"
    elif len(user_txt) < 12:
        category = "闲聊无诉求"
    else:
        category = "其他"

    if category == "闲聊无诉求":
        status = "no_request"
    elif has("算了", "别的地方买", "自己在网上查", "不用了"):
        status = "abandoned"
    elif has("24小时", "稍等", "核实", "通知您", "重新派送", "处理中", "转接"):
        status = "pending"
    else:
        status = "resolved"

    sentiment = "negative" if has("没信心", "失望", "破服务", "智障") else "neutral"

    return {
        "conversation_id": conv["id"],
        "channel": conv["channel"],
        "agent_name": conv["agent"],
        "intents": [{
            "category": category,
            "summary": conv["turns"][0]["content"][:28],
            "resolution": "（mock 规则桩，非真实语义）",
            "resolution_status": status,
        }],
        "overall_resolution_status": status,
        "user_sentiment": sentiment,
        "is_complaint": has("投诉", "破服务", "智障", "假货"),
        "needs_followup": status == "pending",
        "churn_risk": has("别的地方买", "没信心"),
        "service_lapse": has("没人回", "没人理", "答非所问", "智障", "又是坏"),
        "transferred_to_human": has("转人工", "转接"),
        "compensation": "20元优惠券" if "20元" in text else ("50元优惠券" if "50元" in text else ""),
    }


def load_validator():
    import jsonschema
    schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    return jsonschema.Draft7Validator(schema)


def run_one(conv: dict, backend: str, validator, retries: int = 2) -> dict:
    if backend == "mock":
        obj = mock_extract(conv)
        errs = [e.message for e in validator.iter_errors(obj)]
        if errs:
            raise RuntimeError(f"mock 输出未过校验：{errs}")
        return obj

    prompt = build_prompt(conv)
    last_err = None
    for _ in range(retries + 1):
        try:
            obj = extract_json(call_cli(prompt))
            obj["conversation_id"] = conv["id"]
            obj["channel"] = conv["channel"]
            obj["agent_name"] = conv["agent"]
            errs = [e.message for e in validator.iter_errors(obj)]
            if errs:
                last_err = f"校验失败：{errs}"
                continue
            return obj
        except Exception as e:  # noqa: BLE001
            last_err = str(e)
            time.sleep(1)
    raise RuntimeError(f"{conv['id']} 重试 {retries} 次仍失败：{last_err}")


def validate_input(conversations):
    if not isinstance(conversations, list):
        sys.exit("输入文件必须是 JSON 数组")
    for i, c in enumerate(conversations):
        for key in ("id", "channel", "agent", "turns"):
            if key not in c:
                sys.exit(f"第 {i+1} 条对话缺少字段 '{key}'")


def main():
    ap = argparse.ArgumentParser(description="客服对话信息提取工具")
    ap.add_argument("input", help="输入对话 JSON 文件")
    ap.add_argument("-o", "--output", help="输出 JSON 路径（默认 <输入名>.extracted.json）")
    ap.add_argument("--report", nargs="?", const="__auto__",
                    help="同时生成周报 Markdown；可跟路径，不跟则用 <输出名>.report.md")
    ap.add_argument("--backend", choices=["cli", "mock"], default="cli",
                    help="cli=真实 LLM（默认），mock=规则桩离线跑通")
    ap.add_argument("--only", nargs="*", help="只跑指定的对话 id")
    args = ap.parse_args()

    in_path = Path(args.input)
    if not in_path.exists():
        sys.exit(f"找不到输入文件：{in_path}")
    conversations = json.loads(in_path.read_text(encoding="utf-8"))
    validate_input(conversations)
    if args.only:
        conversations = [c for c in conversations if c["id"] in set(args.only)]

    out_path = Path(args.output) if args.output else in_path.with_suffix(".extracted.json")
    validator = load_validator()

    results, failures = [], []
    for i, conv in enumerate(conversations, 1):
        print(f"[{i}/{len(conversations)}] {conv['id']} ...", flush=True)
        try:
            results.append(run_one(conv, args.backend, validator))
        except Exception as e:  # noqa: BLE001
            print(f"  ! 失败：{e}", flush=True)
            failures.append({"id": conv["id"], "error": str(e)})

    out_path.write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n结构化结果：{len(results)} 条 -> {out_path}；失败 {len(failures)} 条。")
    if failures:
        print(json.dumps(failures, ensure_ascii=False, indent=2))

    if args.report is not None:
        import report as report_mod
        rep_path = (out_path.with_suffix(".report.md")
                    if args.report == "__auto__" else Path(args.report))
        md = report_mod.build_report(results, source_name=in_path.name)
        rep_path.write_text(md, encoding="utf-8")
        print(f"周报：-> {rep_path}")


if __name__ == "__main__":
    main()
