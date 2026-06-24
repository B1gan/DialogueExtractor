# 客服对话信息提取

把客服对话自动提取成结构化数据，给客服主管做周报用。主管每天面对大量对话，没法逐条读，这个工具把每条对话压成一组字段，让他先看聚合数字，再只点开异常的几条细看。

输入是 25 条客服对话（`task2_conversations.json`），输出是一个 JSON 数组，每条对话对应一个对象。完整字段定义见 `schema.json`。

## 一、Schema 设计思路

设计的出发点是主管做周报实际会用到什么。主管的动作分两步：先看聚合——今天多少量、各类型占比、解决率、负面情绪率、几条要跟进；再只点开异常的那几条看细节。所以每个字段都有明确归属，要么喂聚合（枚举、布尔，用来算占比和筛选），要么是异常条目被点开时才读的细节（文本，大多数时候为空）。

字段分三层。

**身份**：`conversation_id`、`channel`、`agent_name`。原始数据透传，让周报能按渠道、按客服拆分。

**诉求层**（`intents` 数组）：一通对话可能不止一件事，比如又要退货又问快递。做成数组，每个诉求带自己的类型、问题摘要、处理动作、处理状态，类型和处理方式才能对得上。

| 字段 | 说明 |
|------|------|
| `category` | 诉求类型，10 类枚举 |
| `summary` | 一句话描述用户问什么，只说问题，≤30 字 |
| `resolution` | 客服为这个诉求做了什么。只写动作，办完的用"已…"，待跟进的用"待…" |
| `resolution_status` | 这个诉求的处理状态，6 值枚举 |

其中 `resolution` 是周报里信息量最大的一块——主管想看的就是"这事到底怎么办的"。

**会话级汇总和信号位**：

| 字段 | 说明 |
|------|------|
| `overall_resolution_status` | 各诉求状态汇总成一个，按对话算解决率 |
| `user_sentiment` | 用户在对话**结束时**的情绪。主管要确认的是问题处理完之后用户还愤不愤怒，而不是中途有多激动 |
| `is_complaint` | 是否在投诉，算投诉率 |
| `needs_followup` | 是否还有没闭环、要跟进的事 |
| `churn_risk` | 是否有流失倾向（放弃购买、转去别家） |
| `service_lapse` | 是不是我方先出错才导致这次对话。和 `is_complaint` 独立：前者客观有错，后者用户主观在闹 |
| `transferred_to_human` | 是否转人工 |
| `compensation` | 这次给的补偿，用文本记（主管要看送了什么），没有就留空 |

### 枚举取值

- **category**：退款退货、物流配送、优惠券、账号安全、商品咨询、换货、订单修改、投诉建议、闲聊无诉求、其他
- **resolution_status / overall_resolution_status**：resolved（已解决）、partially_resolved（部分解决）、pending（挂起待跟进）、unresolved（未解决）、abandoned（用户放弃）、no_request（无诉求）
- **user_sentiment**：positive、neutral、negative、very_negative

`overall_resolution_status` 的汇总规则：所有诉求都 resolved 则 resolved；有的成有的没成则 partially_resolved；都挂起则 pending；都没解决则 unresolved；用户放弃则 abandoned；纯闲聊则 no_request。

## 二、任务拆解方式

1. **定 schema**：决定提取哪些字段、每个字段的取值范围。
2. **写提取工具**：读入对话，逐条调 LLM，输出结构化 JSON 数组。
3. **处理边界**：对多诉求、转人工、话题切换、信息缺失等情况，提取逻辑要兜得住。
4. **验证**：人工抽至少 5 条逐字段比对，报告准确率。

## 三、边界处理策略

附件对话包含多种复杂情况，处理方式如下：

- **多诉求**（如又退货又查快递）：拆成 `intents` 数组的多个元素，各自带状态，`overall` 按汇总规则取。
- **转人工**：`transferred_to_human` 置 true，状态记 pending，`needs_followup` 置 true。
- **话题切换、先抱怨再问正事**：以用户真正想解决的诉求为准，抱怨反映到 `user_sentiment` 和 `service_lapse`。
- **信息缺失**（不记得订单号、说不清型号）：照常提取，状态记 pending 或 abandoned，在 `resolution` 里点明缺了什么。
- **无实质内容**（纯打招呼）：`category` 记闲聊无诉求，状态 no_request。
- **用户放弃**（说不清就算了、转去别家买）：状态记 abandoned，转去别家的还要置 `churn_risk`。
- **情绪反转**（暴怒开场被安抚）：`user_sentiment` 取结束时状态，但该置的 `service_lapse` 还要置，主管靠它仍能看到这条。
- **部分解决、给了替代方案**：状态记 partially_resolved。
- **挂起待跟进**（承诺稍后回复、到货通知、重新派送）：状态记 pending，`needs_followup` 置 true，跟进内容写进 `resolution`。
- **投诉与建议分开**：真投诉置 `is_complaint`，善意建议不置。

## 四、准确率

人工抽 **7 条**（超过要求的 5 条），逐字段和模型输出比对——不是整条判对错，因为一条对话十几个字段，错一个不代表全错，字段级准确率才说明问题。抽样刻意覆盖难点：多诉求（conv_06、conv_18）、转人工（conv_16）、情绪反转+我方失误（conv_09）、闲聊（conv_10）、连续坏货投诉（conv_20）、用户放弃流失（conv_25）。

比对方式：人工标注存在 `gold_sample.json`，`validate_accuracy.py` 拿它和 `output.json` 逐字段比对。只比对有客观对错的字段（枚举、布尔、intents 数组结构），`summary` / `resolution` 是自由文本、表述方式多样，不做自动字符串比对，单独人工通读。

**结果：比对 79 个字段，一致 71 个，原始字段级一致率 89.9%。**

8 处不一致逐条核对原文后，多数是模型可辩护甚至更优的判断，而非硬错误：

| 对话 | 字段 | 人工标注 | 模型 | 判定 |
|------|------|------|------|------|
| conv_16 | is_complaint | false | true | **模型更对**。用户"你说了半天也没解决""终于"明显在表达不满，算投诉合理。 |
| conv_18 | intents 长度 | 2 | 1 | **分歧**。换两件衣服，模型并成一个"换货"诉求，人工设计是拆两个。同类同处理，并一个可辩护，但按本设计应拆开——这是模型在"同类多项"上的拆分粒度偏粗，是最接近真实问题的一处。 |
| conv_20 | intents 长度 | 1 | 2 | **模型更细**。模型把"品控反馈"单拆成一个 `投诉建议`/pending 诉求。 |
| conv_20 | overall_status | resolved | partially_resolved | 上一条的连带结果：多出一个 pending 诉求，汇总自然变 partially。副作用是会拉低解决率，需斟酌"内部动作算不算用户诉求"。 |
| conv_20 | needs_followup | false | true | 同上连带：品控待跟进。模型这判断本身没错。 |
| conv_20 | user_sentiment | negative | neutral | **边界**。结尾"那行吧 先退了再说"前有"对你们没信心"，判 negative 略好，但 neutral 可辩护。 |
| conv_25 | service_lapse | false | true | **边界**。用户"等了半天"才被搭理，算我方响应慢的失误也说得通。 |
| conv_25 | category | 商品咨询 | 其他 | **模型可辩护**。用户没说出问题就走了，归"其他"比臆测"商品咨询"更稳。 |

把"模型更对/可辩护"的算作可接受，真正算得上模型瑕疵的主要是 conv_18 的同类多项拆分粒度，以及 conv_20 把内部动作（品控反馈）拆成用户诉求带来的解决率口径问题。两点都不影响主管筛异常（该亮的信号位都亮了），但提示两个可优化方向：

1. prompt 里对"同一类目下的多个物品"补一句拆分约定，消除 conv_18 这类粒度摇摆；
2. 明确"内部跟进动作"是否计入 `intents`，统一 conv_20 这类的解决率口径。

抽样里所有的硬结构都对了：转人工识别、闲聊 no_request、多诉求 conv_06 的双诉求拆分、用户放弃 abandoned、流失 churn_risk、补偿文本抽取，全部命中。

## 五、AI 工具使用情况

- **提取后端**：工具用真实 LLM，通过本机已登录的 `claude` CLI（print 模式，模型为 Claude）逐条调用，不需要单独配 API Key；也支持 `--backend mock` 用规则桩离线跑通流程、联调 schema。
- **Prompt**：每条对话拼一段提示，带上完整字段定义、三个枚举的合法取值、第三节的边界规则，并用 conv_06 做多诉求 few-shot 示例，要求模型只输出一个 JSON 对象。
- **身份字段透传**：`conversation_id` / `channel` / `agent_name` 不信模型，提取后用原始数据强制覆盖，杜绝改写。
- **校验与重试**：每条返回都用 `schema.json` 做 JSON Schema 校验（Draft-07），枚举非法、intents 为空、类型不对的拦下来，最多重试 2 次仍不过就单独标出，不让脏数据进结果。本次 25 条全部一次通过校验，0 失败。
- **分工**：schema 设计与边界策略由人确定，提取这一步由 LLM 自动完成，验证环节的 gold 标注由人工做。

## 六、怎么运行

**最省事：双击 `客服对话提取.exe`**。会弹出菜单，不依赖任何环境就能查看 25 条提取结果、跑准确率验证；装了已登录的 `claude` CLI 时还能用真实 LLM 重新提取。

命令行方式：

```bash
# 真实 LLM 提取全部 25 条（约 10 分钟，逐条调用）
python extract.py                      # 默认 --backend cli，输出 output.json

# 离线跑通流程（不调模型，规则桩）
python extract.py --backend mock --out output_mock.json

# 只跑指定几条
python extract.py --only conv_06 conv_18

# 验证准确率
python validate_accuracy.py
```

依赖：Python 3.11、`jsonschema`、本机已登录的 `claude` CLI（mock 模式与 exe 的查看/验证功能均无需 CLI）。

## 文件说明

- `客服对话提取.exe` —— 点开即用的演示程序，内置了结果、校验和提取逻辑。
- `schema.json` —— 机器可读的 JSON Schema（Draft-07），提取工具加载它做校验。
- `extract.py` —— 提取工具，支持 cli / mock 两种后端，带校验和重试。
- `app.py` —— exe 的入口（交互菜单），用 PyInstaller 打包成上面的 exe。
- `validate_accuracy.py` —— 准确率验证脚本，逐字段比对。
- `gold_sample.json` —— 7 条人工标注基准。
- `task2_conversations.json` —— 输入：25 条原始对话。
- `output.json` —— 输出：25 条对话的提取结果。
- `README.md` —— 本文件，交付总览。
