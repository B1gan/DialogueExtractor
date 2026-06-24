#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""客服对话信息提取工具

读入 task2_conversations.json，逐条调 LLM 把对话提取成结构化字段，
用 schema.json 做 JSON Schema 校验，输出 output.json（一个数组，每条对话一个对象）。

两种后端：
  --backend cli   用本机已登录的 `claude` CLI 作为真实 LLM（默认）
  --backend mock  不调模型，用基于规则的桩返回，便于离线跑通流程 / 联调

用法：
  python extract.py                          # 用 claude CLI 跑全部 25 条
  python extract.py --backend mock           # mock 模式
  python extract.py --only conv_06 conv_18   # 只跑指定几条
"""
import argparse
import json
import re
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
CONV_PATH_CANDIDATES = [
    HERE / "task2_conversations.json",
    Path.home() / "Downloads" / "task2_conversations.json",
]
SCHEMA_PATH = HERE / "schema.json"
OUTPUT_PATH = HERE / "output.json"

# ---------- 枚举与规则，喂给模型 ----------
CATEGORIES = [
    "退款退货", "物流配送", "优惠券", "账号安全", "商品咨询",
    "换货", "订单修改", "投诉建议", "闲聊无诉求", "其他",
]
STATUSES = [
    "resolved", "partially_resolved", "pending",
    "unresolved", "abandoned", "no_request",
]
SENTIMENTS = ["positive", "neutral", "negative", "very_negative"]

SYSTEM_RULES = f"""你是一个客服对话信息提取器。客服主管要用提取结果做周报。
给你一条客服对话，你只输出一个 JSON 对象，不要任何解释、不要 markdown 代码块。

字段定义：
- conversation_id / channel / agent_name：直接透传输入里的 id / channel / agent。
- intents：用户在这通对话里提的诉求列表，是数组。通常只有一个；一通对话提了多件事
  （比如又要退货又问快递）才有多个元素；纯闲聊也至少有一个元素。每个元素含：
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
- 挂起待跟进（承诺稍后回复、到货通知、重新派送）：status=pending，needs_followup=true，
  跟进内容写进 resolution 的"待…"。
- 投诉 vs 建议：真投诉 is_complaint=true；善意建议 is_complaint=false。

只输出 JSON 对象。"""

# few-shot：用 conv_06 演示多诉求拆分（直接取自附件）
FEWSHOT_INPUT = {
    "id": "conv_06", "channel": "在线", "agent": "小王",
    "turns": [
        {"role": "user", "content": "我想问一下这个退货的事情，对了我那个快递到了没"},
        {"role": "agent", "content": "好的，两个问题我都帮您查。请问您的订单号是？"},
        {"role": "user", "content": "退货的是 DD20240301-5523，快递的是 DD20240305-8812"},
        {"role": "agent", "content": "DD20240301-5523 的退货申请已审核通过，请您按照退货地址寄回商品。DD20240305-8812 目前显示在配送中，预计今天下午送达。"},
    ],
}
FEWSHOT_OUTPUT = {
    "conversation_id": "conv_06", "channel": "在线", "agent_name": "小王",
    "intents": [
        {"category": "退款退货", "summary": "查退货申请进度",
         "resolution": "已审核通过，告知按退货地址寄回", "resolution_status": "resolved"},
        {"category": "物流配送", "summary": "询问另一单快递是否送达",
         "resolution": "已查到配送中，预计当天下午送达", "resolution_status": "resolved"},
    ],
    "overall_resolution_status": "resolved", "user_sentiment": "neutral",
    "is_complaint": False, "needs_followup": False, "churn_risk": False,
    "service_lapse": False, "transferred_to_human": False, "compensation": "",
}


def build_prompt(conv: dict) -> str:
    parts = [
        SYSTEM_RULES,
        "\n下面是一个多诉求的示例（输入 -> 输出），照这个格式：",
        "输入：\n" + json.dumps(FEWSHOT_INPUT, ensure_ascii=False, indent=2),
        "输出：\n" + json.dumps(FEWSHOT_OUTPUT, ensure_ascii=False, indent=2),
        "\n现在提取下面这条对话，只输出 JSON 对象：",
        json.dumps(conv, ensure_ascii=False, indent=2),
    ]
    return "\n".join(parts)


# ---------- 真实 LLM 后端：本机已登录的 claude CLI ----------
def call_cli(prompt: str, timeout: int = 180) -> str:
    proc = subprocess.run(
        ["claude", "-p", prompt],
        capture_output=True, text=True, encoding="utf-8", timeout=timeout,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"claude CLI 退出码 {proc.returncode}: {proc.stderr[:300]}")
    return proc.stdout


def extract_json(text: str) -> dict:
    """从模型输出里抠出第一个 JSON 对象。"""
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
                return json.loads(text[start : i + 1])
    raise ValueError("JSON 对象括号不闭合")


# ---------- mock 后端：基于规则的桩，便于离线跑通流程 ----------
def mock_extract(conv: dict) -> dict:
    """不调模型，按内容用简单规则造一个合法结果。仅用于流程联调，不保证语义准确。"""
    text = " ".join(t["content"] for t in conv["turns"])

    def has(*kw):
        return any(k in text for k in kw)

    if has("换货", "换尺码", "换新", "换成"):
        category = "换货"
    elif has("退款", "退货", "退"):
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
    elif has("成分", "带上飞机", "哪个好", "颜色", "库存", "能不能"):
        category = "商品咨询"
    elif len("".join(t["content"] for t in conv["turns"] if t["role"] == "user")) < 12:
        category = "闲聊无诉求"
    else:
        category = "其他"

    status = "resolved"
    if has("想想", "你好") and category == "闲聊无诉求":
        status = "no_request"
    elif has("算了", "别的地方买", "自己在网上查", "不用了"):
        status = "abandoned"
    elif has("24小时", "稍等", "核实", "通知您", "重新派送", "处理中", "转接"):
        status = "pending"

    sentiment = "neutral"
    last_user = [t["content"] for t in conv["turns"] if t["role"] == "user"][-1]
    if any(k in last_user for k in ("谢谢", "好的", "可以")):
        sentiment = "neutral"
    if has("没信心", "失望"):
        sentiment = "negative"

    return {
        "conversation_id": conv["id"],
        "channel": conv["channel"],
        "agent_name": conv["agent"],
        "intents": [{
            "category": category,
            "summary": "（mock）" + conv["turns"][0]["content"][:24],
            "resolution": "（mock）规则桩生成，非真实语义",
            "resolution_status": status,
        }],
        "overall_resolution_status": status,
        "user_sentiment": sentiment,
        "is_complaint": has("投诉", "破服务", "智障", "假货"),
        "needs_followup": status == "pending",
        "churn_risk": has("别的地方买", "没信心"),
        "service_lapse": has("没人回", "没人理", "答非所问", "智障", "又是坏"),
        "transferred_to_human": has("转人工", "转接"),
        "compensation": "20元优惠券" if "20元" in text else ("50元" if "50元" in text else ""),
    }


# ---------- 校验 ----------
def load_validator():
    import jsonschema
    schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    return jsonschema.Draft7Validator(schema)


def validate(obj: dict, validator) -> list:
    return [e.message for e in validator.iter_errors(obj)]


# ---------- 主流程 ----------
def find_conv_file() -> Path:
    for p in CONV_PATH_CANDIDATES:
        if p.exists():
            return p
    sys.exit("找不到 task2_conversations.json，请放到脚本同目录或 ~/Downloads")


def run_one(conv: dict, backend: str, validator, retries: int = 2) -> dict:
    if backend == "mock":
        obj = mock_extract(conv)
        errs = validate(obj, validator)
        if errs:
            raise RuntimeError(f"mock 输出未过校验：{errs}")
        return obj

    prompt = build_prompt(conv)
    last_err = None
    for attempt in range(retries + 1):
        try:
            raw = call_cli(prompt)
            obj = extract_json(raw)
            # 强制透传身份字段，避免模型改写
            obj["conversation_id"] = conv["id"]
            obj["channel"] = conv["channel"]
            obj["agent_name"] = conv["agent"]
            errs = validate(obj, validator)
            if errs:
                last_err = f"校验失败：{errs}"
                continue
            return obj
        except Exception as e:  # noqa: BLE001
            last_err = str(e)
            time.sleep(1)
    raise RuntimeError(f"{conv['id']} 重试 {retries} 次仍失败：{last_err}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--backend", choices=["cli", "mock"], default="cli")
    ap.add_argument("--only", nargs="*", help="只跑指定 conversation id")
    ap.add_argument("--out", default=str(OUTPUT_PATH))
    args = ap.parse_args()

    conv_file = find_conv_file()
    conversations = json.loads(conv_file.read_text(encoding="utf-8"))
    if args.only:
        conversations = [c for c in conversations if c["id"] in set(args.only)]

    validator = load_validator()
    results, failures = [], []
    for i, conv in enumerate(conversations, 1):
        print(f"[{i}/{len(conversations)}] {conv['id']} ...", flush=True)
        try:
            results.append(run_one(conv, args.backend, validator))
        except Exception as e:  # noqa: BLE001
            print(f"  ! 失败：{e}", flush=True)
            failures.append({"id": conv["id"], "error": str(e)})

    Path(args.out).write_text(
        json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(f"\n完成：{len(results)} 条写入 {args.out}；失败 {len(failures)} 条。")
    if failures:
        print(json.dumps(failures, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
