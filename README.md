# 客服对话信息提取

把客服对话批量提取成结构化数据，并自动生成一份**按客服归纳异常对话**的周报，供客服主管复盘。

主管每周要掌握所有客服的对话情况，但逐条读不现实。这个工具做两件事：

1. 把每条对话提取成统一的结构化字段（JSON），供检索和统计；
2. 在此基础上自动汇总成一份周报（Markdown），**逐个客服**列出本周需要关注的对话——没解决的、或对话结束时顾客仍不满意的。

> 周报的关注对象是**每个客服**，不是公司整体的服务指标。主管看完就知道每个人手上还压着哪些事、哪些顾客没安抚好。

## 快速开始

**方式一：双击 `客服对话提取.exe`**（Windows，无需装环境）

双击后会自动在浏览器打开一个本地页面（只监听 `127.0.0.1`，不对外开放）。把对话 JSON 文件拖进去，选择提取后端，页面会实时显示逐条解析进度；完成后直接在页面里看按客服归纳的异常对话和全部明细，并一键下载结构化 JSON 和周报 Markdown。关闭弹出的黑窗即可停止服务。

![上传文件并显示解析进度](images/运行解析.png)

解析完成后，页面顶部是统计概览和下载按钮，下面按客服列出需要关注的异常对话：

![解析完成后的结果页](images/解析完成1.png)

**方式二：命令行**

```bash
pip install jsonschema

# 提取并同时生成周报
python extract.py 你的对话.json --report

# 仅提取，指定输出路径
python extract.py 你的对话.json -o result.json

# 不调用模型，用规则桩快速跑通流程（离线演示）
python extract.py 你的对话.json --report --backend mock
```

提取后端默认走本机已登录的 [Claude Code](https://claude.com/claude-code) CLI（`--backend cli`），无需单独配置 API Key；没有 CLI 时可用 `--backend mock` 离线跑通流程。

## 输入格式

JSON 数组，每个元素是一条对话：

```json
[
  {
    "id": "conv_01",
    "channel": "在线",
    "agent": "小王",
    "turns": [
      {"role": "user",  "content": "蓝牙耳机左耳没声音，能退款吗？"},
      {"role": "agent", "content": "可以，质保期内帮您发起退款……"}
    ]
  }
]
```

## 输出

### 1. 结构化 JSON（`*.extracted.json`）

每条对话对应一个对象。完整定义见 [`schema.json`](schema.json)，核心字段：

| 字段 | 类型 | 说明 |
|------|------|------|
| `conversation_id` / `channel` / `agent_name` | string | 身份信息，透传 |
| `intents` | array | 用户诉求列表。一通对话提几件事就有几个元素，每个含 `category`（10 类）、`summary`（问题）、`resolution`（客服处理动作）、`resolution_status`（处理状态） |
| `overall_resolution_status` | enum | 整通对话的处理状态，由各诉求汇总 |
| `user_sentiment` | enum | 用户**结束时**的情绪 |
| `is_complaint` / `needs_followup` / `churn_risk` / `service_lapse` / `transferred_to_human` | bool | 异常信号位：投诉、待跟进、流失风险、我方失误、转人工 |
| `compensation` | string | 给出的补偿内容，没有则为空 |

枚举取值：

- **category**：退款退货、物流配送、优惠券、账号安全、商品咨询、换货、订单修改、投诉建议、闲聊无诉求、其他
- **resolution_status**：`resolved` 已解决、`partially_resolved` 部分解决、`pending` 待跟进、`unresolved` 未解决、`abandoned` 用户放弃、`no_request` 无诉求
- **user_sentiment**：`positive` / `neutral` / `negative` / `very_negative`

### 2. 周报（`*.report.md`）

给主管直接读的汇总，见示例 [`周报示例.md`](周报示例.md)。结构：

- **各客服概况** — 每个客服的对话数、异常数、已解决、未闭环、情绪不好各多少
- **各客服异常对话归纳** — 逐个客服列出异常对话，标明问题、处理动作、异常原因
- **待跟进清单** — 所有未闭环事项，可直接派活
- **全部对话结构化明细** — 25 条全列，异常行用 ⚠ 标出

异常的定义：**问题没闭环**（状态为部分解决/待跟进/未解决/用户放弃）**或对话结束时顾客仍情绪负面**。

网页版会把全部对话的结构化结果列成明细表，异常行用 ⚠ 标出，方便逐条核对：

![全部对话结构化明细](images/解析完成2.png)

## Schema 设计说明

字段的取舍只服务于一个目标：让主管能先按客服筛出异常对话，再点开少数几条看细节。

- **`intents` 用数组**：一通对话可能不止一件事（又退货又问快递、换两件不同尺码的衣服），数组才能让每个诉求的类型和处理状态一一对应。
- **`resolution` 用"已…/待…"区分时态**：办完的写"已…"，没闭环的写"待…"，一个字段同时承载了处理内容和是否待办，周报的待跟进清单直接取"待…"的部分。
- **`user_sentiment` 取结束时**：主管关心的是问题处理完之后顾客还满不满意，而不是中途吵得多凶。情绪反转（暴怒开场被安抚）的对话，结束情绪记为中性，但若我方确有失误，`service_lapse` 仍会置位，不会漏掉。
- **`service_lapse` 与 `is_complaint` 分开**：前者是客观上我方先出了错（消息没人回、智能客服答非所问、连续发坏货），后者是用户主观在投诉。两者独立，才能分别统计。

## 边界情况处理

| 情况 | 处理方式 |
|------|------|
| 多诉求（又退货又查快递） | 拆成 `intents` 多个元素，各自带状态 |
| 同类多项（换两件衣服） | 拆成多个同类诉求，而非合并 |
| 转人工 | `transferred_to_human=true`，状态记 `pending`，`needs_followup=true` |
| 先抱怨再问正事 | 以真正的诉求为准，抱怨反映到情绪和 `service_lapse` |
| 信息缺失（不记得订单号） | 照常提取，状态记 `pending`/`abandoned`，在 `resolution` 里点明 |
| 纯打招呼没下文 | `category=闲聊无诉求`，状态 `no_request` |
| 用户放弃 / 转去别家买 | 状态 `abandoned`，转去别家的置 `churn_risk` |
| 客服内部动作（反馈品控） | 不计入 `intents`，只反映到情绪和信号位 |

## 准确率验证

人工标注 7 条有代表性的对话作为基准（[`gold_sample.json`](gold_sample.json)），覆盖多诉求、转人工、情绪反转、闲聊、用户放弃等难点，逐字段与模型输出比对：

```bash
python validate_accuracy.py
```

字段级一致率 **90.1%**（81 个字段中一致 73 个）。比对只覆盖有客观对错的枚举/布尔/数组结构字段，`summary`/`resolution` 是自由文本不参与自动比对。少数不一致均为边界判断分歧，例如换货已受理但需用户寄回时记 `pending` 还是 `resolved`、用户中途骂"等半天"是否算我方失误，运行 `validate_accuracy.py` 可看到逐条说明。

## 项目结构

```
extract.py            提取工具（CLI / mock 双后端，含校验和重试）
report.py             周报生成
server.py             本地网页版入口（拖拽上传 + 进度展示），打包成 exe
schema.json           结构化字段定义（JSON Schema Draft-07）
validate_accuracy.py  准确率验证
gold_sample.json      人工标注基准（7 条）
task2_conversations.json  示例输入（25 条对话）
output.json           示例输入的提取结果
周报示例.md            示例输入生成的周报
客服对话提取.exe       打包好的 Windows 程序
```

## 工作流程

```
对话 JSON ──> extract.py（逐条调 LLM + Schema 校验）──> 结构化 JSON ──> report.py ──> 周报 Markdown
```

每条提取结果都用 `schema.json` 做校验，枚举非法、字段缺失、类型错误的会拦下重试（最多 2 次），不让脏数据进入结果。

## 开发说明

提取后端调用本机已登录的 Claude Code CLI，无需配置 API Key。Schema 设计、工具开发与打包均借助 Claude Code 完成。

![Claude Code CLI](images/开发工具（CLAUDE%20CODE%20CLI）.png)
