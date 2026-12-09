# 厂商前端化重构计划

| 项 | 内容 |
| --- | --- |
| 状态 | 第 1–5 批（含第 4 批的两家）已完成，随 v0.3.1 提交、推送并在 GitHub 发布；第 6、7 批见 0.1。详见第 0 节（实施交接） |
| 适用范围 | `lithe` 内核包（`transports`、`bundles/providers.py`、`runtime/config.py`），以及 `lithe-cli` 的少量配套改动 |
| 基线版本 | `lithe 0.2.3`、`lithe-cli 0.4.3` |
| 一句话 | 把厂商差异从通用传输层的条件分支里搬出来，改成"每个厂商一个自成一体、直接走 httpx 的前端"，结构类比 GCC：前端按语言各写各的，中间表示和中端共用 |

本计划给实施对话使用。请按第 6 节的批次顺序做，每批满足验收标准后再进入下一批。第 5 节列出的公开面必须保持不变。第 9 节是需要真实密钥才能确认的事项，没有验证过的内容不得写进厂商文件并发版。

---

## 0. 实施交接（2026-12-09）

本节记录截至 2026-12-09 的实施状态，给下一次实施对话接手用。第 1–13 节和附录保持原样，与本节冲突时以本节为准。引言里的"第 6 节的批次顺序"指第 9 节，"第 9 节是需要真实密钥才能确认的事项"指第 11 节。

12-09 晚些时候的增补也记在本节里，凡带"DeepSeek"字样的条目都是：第二家厂商前端 DeepSeek 官方端点入库。凡带"百炼"或 `dashscope_beijing` 字样的条目来自同一天并行的另一个对话：第三家厂商前端，阿里云百炼在北京地域的 OpenAI 兼容端点。两个对话在同一个工作区里各写各的，合在一起的检查结果见 0.1。

### 0.0 一分钟交接

- **代码在哪**：第 1–3 批在提交 `1277ec4`；第 5 批、本文档和其余改动在紧随其后的提交里；第 4 批的两家（DeepSeek 官方端点、百炼北京地域，都是 12-09）随 v0.3.1 提交、推送并在 GitHub 发布，版本号 0.3.1。
- **做完了什么**：传输层拆成"编解码器 + 前端 + 线路"三层，现有宿主线上的请求与 0.2.3 逐字节相同；前三家厂商前端入库，发版门槛都已过：OpenCode Go；DeepSeek 官方端点（文档写明"带 `tools` 必须回传推理链"，第一家规则落在请求体里的厂商）；百炼北京地域（要不要回传推理链由模型决定：Kimi K3 读，Qwen 不读）。
- **下一步从哪开始**：0.7 节。第 4 批的两家都做完了，接下来是 0.6 节里等维护者决定的事项，以及第 6 批。
- **入口**：在线核对、发版门槛、重录样本都在 `examples/verify_vendors.py`；离线一致性测试在 `tests/_conformance.py`；加下一家厂商照 0.9 节做。

### 0.1 状态一览

| 批次 | 状态 | 依据 |
| --- | --- | --- |
| 第 1 批：拆出编解码器 | 完成，已提交 | 四条检查通过；原有 852 个用例一个未改，加 2 条守护测试 |
| 第 2 批：推理项来源标记 | 完成，已提交 | 新增 4 个用例（四种来源、流式占位标记、存储往返） |
| 第 3 批：`session_id` | 完成，已提交 | 新增 21 个用例；三种内置协议的请求（方法、地址、请求头、请求体）与 0.2.3 的录制完全一致。2026-12-09 从 v0.2.3 的标签重新导出录了一遍，仍逐字节一致 |
| 第 5 批：`opencode_go.py` | **完成，已提交**，发版门槛已过 | 0.4 节的七项都已关闭；一致性测试 63 条、前端单元测试 39 条全过；在线核对 57 项全过，见 0.5 |
| 第 4 批：`deepseek.py` | **完成，随 v0.3.1 发布**，发版门槛已过 | 在线核对先于代码：V1–V3 有了答案，见 0.5；一致性测试为它新增 11 条、前端单元测试 64 条全过；在线核对 80 项全过（两个模型），见 0.5 |
| 第 4 批：`dashscope.py` | **完成，随 v0.3.1 发布**，发版门槛已过。实际的名字是 `dashscope_beijing`，见 0.2 | 在线核对先于代码：V4、V5 有了答案，见 0.5；一致性测试为它新增 20 条（两条规则各一个样本包）、前端单元测试 105 条全过；在线核对 125 项全过，另有 5 项只记录不判定，见 0.5 |
| 第 6、7 批 | 未开始 | 第 6 批依赖第 4 批；第 7 批依赖第 6 批 |

第 5 批先于第 4 批做，是因为实施中只拿到了 OpenCode 的密钥。第 4 批的 DeepSeek 部分在 12-09 做，密钥由维护者在对话里提供（当时要求先不提交，后随 v0.3.1 一起发布）。

| 提交 | 内容 | 单独跑四条检查 |
| --- | --- | --- |
| `1277ec4` | 第 1–3 批：编解码器、注册表、来源标记、`session_id`、线上指纹 | 通过。`pytest` 877 通过、0 失败、2 跳过 |
| 其后一次提交（本文档所在） | 第 5 批：OpenCode Go 前端、一致性测试、核对脚本、本文档 | 通过。`pytest` 980 通过、0 失败、2 跳过 |
| v0.3.1 的提交（12-09） | 第 4 批：DeepSeek 官方端点、百炼北京地域两个前端，版本号 0.3.1 | 通过。`pytest` 1180 通过、0 失败、2 跳过 |

两次提交都单独导出跑过 `ruff check .`、`mypy`、`python -m pytest -q`、`python examples/minimal_host.py`。对照基线：干净的 0.2.3 是 850 通过、2 跳过。第 1–3 批之间在同一批文件里交织，实施时没有按批留存快照，所以合为一次提交。

**DeepSeek 部分（当时未提交）的四条检查**，12-09 在工作区里跑：`ruff check .`、`mypy`、`python examples/minimal_host.py` 通过；`pytest` 是 1054 通过、1 失败、2 跳过。那 1 条失败是 `test_every_registered_frontend_has_a_pack`，原因在并行对话：它把 `dashscope_beijing` 注册进了 `FRONTENDS`，样本包还没接进 `tests/_conformance.py`。只算 DeepSeek 的改动，是 980 → 1055 通过（单元测试 64 条，一致性测试 12 条）。两个对话的改动合在一起之后，这个数要重新量。

**两个对话的改动合在一起的四条检查**（12-09，百炼那边在最后量的）：`ruff check .`、`mypy`、`python examples/minimal_host.py` 通过；`pytest` 是 1180 通过、0 失败、2 跳过。980 → 1055 是 DeepSeek，1055 → 1180 是百炼（单元测试 105 条，一致性测试 20 条）。上面那 1 条失败在百炼的样本包接进 `tests/_conformance.py` 之后消失。

### 0.2 实施中做出的决定

以下是偏离或细化原计划的地方。前几条的缘由也写在了 `CHANGELOG.md` 的 0.3.1 一节里。

| 决定 | 原因 |
| --- | --- |
| 回传策略不进编解码器。`include_reasoning` / `reasoning_scope` 留在前端，由新增的 `base.replaying_turns` 解析成"要回传的消息下标"，编解码器只接收 `replay=` 这个集合。`_messages_to_anthropic` / `_messages_to_input` 保留原签名，作为包装 | 6.2 节的硬规则与第 8 节"整体搬走"冲突，按硬规则办；行为和测试不变 |
| `wire.py` 的一句用户可见文案改了：400 时提示 `extra_body` 的那句话，原文点名某一家官方端点，改为"部分官方端点即如此" | 守护测试要求 `wire.py` 不出现厂商名 |
| 流式路径里"只有加密推理"的占位标记，`source` 标为 `reasoning_details`，而不是它所在的字段 `reasoning_content` | 它不是可回传的链 |
| `SubagentEngine.run` 里也应用了 `extra["session_id"]`（经 `host.llm_config_for_run`） | `_llm_for` 只继承配置字段；不加这一处，6.5 节说的"子代理自动继承"对上下文这条路径不成立 |
| `make_transport` 的兼容垫片：显式列出参数的旧传输层被包一层，丢掉 `session_id`；带 `**kwargs` 的原样返回 | 7.4 节。类型层面要注意：宿主自己跑 mypy 时，旧传输层要补上 `session_id` 或 `**kwargs` 才满足协议 |
| 新增两条守护测试和一个"线上指纹"测试（`tests/test_wire_fingerprint.py`，录制在 `tests/wire_fingerprint.json`，取自 0.2.3） | 守住"现有宿主线上不变"；第 4–6 批继续受它约束 |
| OpenCode Go 前端**组合**三个协议前端：调用它们，不自带 HTTP，不继承。自己只管地址、认证、会话头和模型走哪条路径 | 在线核对没有发现任何请求体或消息编码上的差异，差异只在端点层面 |
| OpenCode Go 的模型表只写 `claude-*` → Messages、`gpt-*` → Responses，其余走 chat。`base_url` 以某个协议的根结尾时，钉住该协议 | 目录的 `recommended_api` 在两个根地址之间对 qwen、minimax 不一致，写不成稳定的表；chat 是文档保证的通用路径 |
| 录制样本里，Responses 的工具调用轮是两段真实录制的拼接，非流式和流式各一份 | 模型在工具调用前不产生推理项，没有自然的样本 |
| 凡是指这个端点及其证据的名字都带 `go`：前端文件 `opencode_go.py`、类 `OpenCodeGoTransport`、注册表键和 `transport` 取值 `opencode_go`、预设 `opencode_go`、样本文件 `tests/samples_opencode_go.json`、测试包 `opencode_go:<protocol>`。预设的默认根地址随之改为 Go | 实测的是 OpenCode Go 的根地址，按量根地址只核对到一个 402，名称不超出证据（维护者 12-09 定的口径）。原计划第 5 批写的是 `opencode.py`，以本行为准。前端按 `base_url` 仍可指向别的根地址；按量根地址验证之后，再用它自己的名字注册 |
| 守护测试"共享层不出现厂商名"多了一条规则：厂商名带下划线时，下划线前的词干也算厂商名 | 注册表键从 `opencode` 变成 `opencode_go` 之后，只按整个词扫描会漏掉共享层里光写 `opencode` 的情况 |
| 流式样本的调用 id 从 SSE 样本里取，不拿非流式样本的 | 两者是两次不同的生成，id 不同 |
| 回传核对用真带推理链的轮次 | 12-08 的探测里，chat 和 Haiku 的工具调用轮不带推理，"回传"与"不回传"发的是同一个请求体 |
| `examples/verify_vendors.py` 带 `--record` | 样本的 `_about` 写明是用它录的；一致性测试守住两处一致：探针请求集，以及拼接样本能从单条样本逐字节重建 |
| **DeepSeek**：前端不组合 `ChatCompletionsTransport`，自己拼请求体、自己做出站消息，调用协议模块的客户端函数（`chat_completion`、`iter_chat_completion`）和编解码器的 `parse_completion` | 这家厂商唯一的差异在出站消息上，而通用 chat 前端对"不管谁应答"都把推理链剥掉，从外面改不了。客户端函数在调用时按模块名查找，测试打桩照旧有效（有一条测试守着）。第 5 批的组合方式不变：OpenCode 的差异都在请求的外围 |
| DeepSeek 回传的范围：带 `tools` 的请求里，`replaying_turns` 给出的每个助手轮都带 `reasoning_content`，没有链的轮补空串；不带 `tools` 时集合为空 | 实测的范围正是"最后一条用户消息之后"，与 `reasoning_scope="loop"` 的默认值重合；空串从不被拒；不带 `tools` 时发了也不进上下文。"是否带 `tools`"看的是最终请求体，宿主经 `extra_body` 塞的 `tools` 也算 |
| DeepSeek：`include_reasoning=False`（`LLMConfig.reasoning_replay=False`）照办，什么都不回传 | 宿主的话优先。端点对缺链的轮自己补回，或者返回 400，都是它自己的回答；前端不替宿主改主意 |
| DeepSeek：只有带 `source: "reasoning_content"` 的推理项算这家端点的链；直接写在消息上的 `reasoning_content` 字段不算，照旧剥掉 | 内核的链只走推理项。`<think>` 块、`reasoning` 字段、加密明细、没有标签的旧数据都不是这家端点写的链，回传空串 |
| DeepSeek 的名字就用 `deepseek` | 名字说的是核对过的端点：官方根地址的 chat-completions 路径，目录里的两个模型都问过。端点另外提供的 Responses、Anthropic 两种协议没有核对，前端不往那里路由 |
| `deepseek` 预设的 `transport` 仍是 `chat`，只改了 `notes` | 已有预设改指向前端名是第 6 批的事（0.9 节第 4 步）。原来的 notes 写着"不回传、无需配置"，实测不成立，改成了事实和用法。要不要现在就把预设指向前端，列在 0.6 |
| `openai_chat.py` 里三处点名 DeepSeek 的说明文字改了，行为一行没动 | 原文说"chat 协议从不回传，DeepSeek 的 `reasoning_content` 是每轮状态"，与实测和新前端相反。线上指纹测试守住行为 |
| DeepSeek 样本：`text` 用端点的默认强度，`step1`、`step2` 用 `reasoning_effort: "low"`；每对回复最多问三次，取第一对都带链的；`step2` 不要求链 | 默认强度下模型在工具调用轮不给链（三次里三次为空），low 下几乎每次都给（二十多次里一次为空）。一致性测试只从前两个回复里读链。样本的 `_about` 里写明了 |
| DeepSeek 的发版门槛用 `LLMConfig(reasoning_effort="low")` 跑，按摘要比对第二个请求带的链和第一个回复给的链；回复没给链的那次重问一次 | 默认强度下链条可能为空，门槛就成了空转。摘要比对不记录正文。这也顺带走通了 `reasoning_effort` 经前端原样上线路 |
| `examples/verify_vendors.py` 加了 `--model`，按厂商分开校验 `--skip`、`--only` 的名字，并多一项兜底前端的对照检查（`fallback`） | 开发时只在 flash 上跑，省额度；默认两个模型都问。OpenCode 那一段的检查名和行为没变。对照检查把"`transport="chat"` 的工具循环在这个端点上跑得通"从推断变成实测，第一次跑就抓到了探针里的一个 `KeyError`，见 0.10 |
| **百炼**的名字是 `dashscope_beijing`，不是计划里的 `dashscope` | 0.9 节的口径：名字说的是核对过的那个端点，不更宽。密钥按地域绑定：北京的密钥在新加坡地域的根地址上是 401；弗吉尼亚、东京没有核对，北京地域的业务空间专属域名（`{WorkspaceId}.cn-beijing.maas.aliyuncs.com`）也没有核对。模块、类名、注册表键、预设、样本文件、测试 id 都带 `beijing`。预设是新增的 `dashscope_beijing`；已有的 `qwen` 预设没动，改指向前端名是第 6 批的事 |
| **百炼**前端只有一条按模型定的规则：模型 id 以 `kimi-k3` 开头（`kimi-k3`、`kimi-k3.1-pro`）时，把 `replaying_turns` 给出的助手轮的链作为 `reasoning_content` 发回去；其余模型什么都不发 | 实测没有任何模型要求回传，也没有模型拒绝回传；读不读因模型而异：Kimi K3 把发回去的链计入输入 token，`qwen-plus` 丢弃它。百炼文档对 Qwen 的多轮对话写明只保留 `content`、不要带 `reasoning_content`，对百炼部署的 Kimi K3 建议完整回传。表外模型不编规则，沿用协议的保守做法。`kimi/kimi-k3`（月之暗面经百炼部署）在这个账号上没有开通，核对不了，所以表按前缀 `kimi-k3` 匹配，`kimi/` 开头的 id 不匹配 |
| **百炼**回传的链只取 `source` 为 `reasoning_content` 的推理项；没有链的轮不补空串，照常不带字段 | 只回传这家端点自己发出来的东西：`<think>` 块、加密明细的占位标记、没有标签的旧数据都不是。这一点与 DeepSeek 前端不同：那边端点要求字段必须在，所以补空串；这边没有要求，补了就是凭空造东西 |
| **百炼**回传与否不看请求里有没有 `tools`，只看内核的回传策略 | 实测端点在带工具的循环、不带工具的追问、新用户消息之前的轮里都接受回传的链。范围完全由 `LLMConfig.reasoning_replay` / `reasoning_scope` 决定：默认 `loop` 只回传当前循环，百炼文档建议的"多轮对话完整回传"对应 `conversation`，写进了预设的 notes |
| **百炼**前端不翻译 `reasoning_effort`，原样发送，也不替宿主加 `enable_thinking` | 实测读取这个字段的模型在 400 里各自列出取值（`qwen3.8-flash`、`kimi-k3` 是 `none` 到 `max`；`qwen4-max` 多一个 `off`；`deepseek-v4.1-flash` 多一个 `ultra`；`qwen3.5-27b` 没有 `max`；`glm-5.3` 只有 `low`、`high`、`max`），`qwen-plus`、`qwen-flash` 根本不读，什么值都是 200。内核对这个字段的约定就是原样透传，不认识的值由端点自己报。附录 A 里"推理强度写法是 `enable_thinking`"没有做成映射：哪些模型默认关、又不读这个字段，是一张会过期的表，而预设的约定是模型级开关留在 notes 里 |
| **百炼**前端自己拼请求体、自己做出站消息（从 `openai_chat._chat_outbound` 起步再往上加），不组合 `ChatCompletionsTransport`，也没有它的两次 400 试探 | 与 DeepSeek 同理：差异在出站消息里。`max_tokens` 和 `stream_options` 在这个端点上的回答都已知：前者是正确写法（`max_completion_tokens` 也是 200，却让开源模型的推理链混进了 `content`），后者只在流式请求上发。表外模型的请求与兜底前端的请求逐字节相同，有一条测试守着 |
| **百炼**样本包按规则录：一个 Qwen 模型（`strip`）加一个 Kimi K3（`replay`），各六条回复，请求上什么都不设 | 同一套一致性测试在一个包上断言"提取但不回传"，在另一个包上断言"提取并回传"。录制时要求每一对回复都带链：剥掉链的那条规则要有东西可剥。样本里没有拼接 |
| **百炼**的发版门槛：每条规则一个模型（`qwen3.8-flash`、`kimi-k3`），流式与非流式各一次，按摘要比对第二个请求带的链 | Kimi K3 的链与第一个回复给的一致，Qwen 的不带。样本和门槛都用模型自己的默认设置（都开着思考），不设 `reasoning_effort` |

### 0.3 改动清单

| 文件 | 内容 |
| --- | --- |
| `lithe/transports/codecs/` | 新增。`chat_completions.py`、`responses.py`、`messages.py`，纯函数；chat 的流式组装是 `ChatStreamAssembler` |
| `lithe/transports/vendors/__init__.py` | 新增。注册表 `FRONTENDS`，目前只有 `opencode_go` |
| `lithe/transports/vendors/opencode_go.py` | 新增。`OpenCodeGoTransport`；文件头写了每条规则的依据。常量只有 `BASE_URL`（Go 根地址） |
| `lithe/transports/openai_chat.py`、`openai_responses.py`、`anthropic.py` | 纯函数移出，历史名字保留为别名或包装 |
| `lithe/transports/base.py` | `replaying_turns`；协议的 `complete` 增加 `session_id` |
| `lithe/transports/__init__.py` | 模块说明重写；`make_transport` 查注册表、加兼容垫片（`_LegacyTransport`） |
| `lithe/wire.py` | 去掉厂商名 |
| `lithe/runtime/config.py`、`loop.py` | `LLMConfig.session_id`；运行时用 `run_id` 兜底并传给前端 |
| `lithe/bundles/host.py` | `llm_config_for_run`；`AgentHost.run` 使用它 |
| `lithe/bundles/subagents.py` | 子代理运行时应用上下文里的会话标识 |
| `lithe/bundles/providers.py` | 新增 `opencode_go` 预设，默认是 Go 根地址 |
| `lithe/__init__.py`、`README.md`、`CHANGELOG.md` | 布局说明、架构表、Unreleased 一节（写到第 5 批） |
| `examples/verify_vendors.py` | 新增。10.4 节的在线核对脚本，含发版门槛和 `--record`；密钥取自 `OPENCODE_API_KEY`，根地址取自 `OPENCODE_ROOT`（默认 Go） |
| `tests/test_transport_structure.py` | 两条守护测试 |
| `tests/test_wire_fingerprint.py`、`tests/_wire_fingerprint.py`、`tests/wire_fingerprint.json` | 线上指纹 |
| `tests/test_session_id.py` | `session_id` 的三种来源、旧传输层的兼容 |
| `tests/test_chat_reasoning.py`、`tests/test_host_store.py` | 各加了几条用例 |
| `tests/_conformance.py`、`tests/test_frontends_conformance.py` | 10.3 节的一致性测试集，63 条 |
| `tests/samples_opencode_go.json` | 一致性测试的录制样本，只录了 Go 根地址。原名 `samples_opencode.json` |
| `tests/test_frontends_opencode_go.py` | 新增。前端自己的规则：路由表、钉住协议、请求头优先级、组合、预设，39 条 |
| `tests/test_providers_bundle.py` | 加一条：每条预设的 `transport` 都能经 `make_transport` 解析 |
| `lithe/transports/vendors/deepseek.py` | 新增（12-09）。`DeepSeekTransport`、`chain_of`、`outbound`；文件头写了每条规则的依据和没有核对的事项。常量只有 `BASE_URL` |
| `lithe/transports/vendors/__init__.py` | `FRONTENDS` 加 `deepseek`（12-09） |
| `lithe/transports/openai_chat.py` | 只改说明文字（12-09）：`_chat_outbound`、`ChatCompletionsTransport` 的类说明和 `complete` 里的一句注释，不再把 DeepSeek 当作"chat 协议从不回传"的理由 |
| `lithe/runtime/config.py` | `reasoning_replay` 的说明补一句（12-09）：会读回推理链的厂商前端也受它管 |
| `lithe/context.py` | 只改说明（12-09）：`run_id`、`user_id`、`subagent` 与线路上的会话标识、客户端 `User-Agent` 各是什么、去哪；字段和存储键不变 |
| `lithe/bundles/providers.py` | `deepseek` 预设的 `notes` 改成事实和用法（12-09）；`transport` 不变 |
| `examples/verify_vendors.py` | DeepSeek 一段（12-09）：前端地址一项，加十组检查（`thinking`、`replay`、`tool-choice`、`stream`、`auth`、`catalog`、`request`、`cache`、`gate`、`fallback`）；`--record` 录 `tests/samples_deepseek.json`；`--model` 限定模型；`PENDING` 里去掉 deepseek |
| `tests/samples_deepseek.json` | 新增（12-09）。`deepseek-flash` 的六条真实回复，只有响应体 |
| `tests/_conformance.py` | `PACKS` 加 `deepseek:chat`（12-09） |
| `tests/test_frontends_conformance.py` | 加一条（12-09）：DeepSeek 的样本包和录制脚本对得上 |
| `tests/test_frontends_deepseek.py` | 新增（12-09）。前端自己的规则，64 条 |
| `tests/test_chat_reasoning.py` | 只改模块说明（12-09）：不再说"deepseek 预设承诺不回传" |
| `CHANGELOG.md`、`README.md` | 12-09：Unreleased 加三条，架构表的 `vendors` 一行补 DeepSeek |
| `lithe/transports/vendors/dashscope_beijing.py` | 新增（12-09，百炼）。`DashScopeBeijingTransport`、`replays`、`chain_of`、`outbound`；文件头写了每条规则的依据和没有核对的事项。常量只有 `BASE_URL` 和 `REPLAYING_PREFIXES` |
| `lithe/transports/vendors/__init__.py` | `FRONTENDS` 加 `dashscope_beijing`（12-09，百炼） |
| `lithe/bundles/providers.py` | 新增 `dashscope_beijing` 预设，指向前端（12-09，百炼）；`qwen` 预设没动 |
| `examples/verify_vendors.py` | 百炼一段（12-09）：前端地址与模型表一项，加十二组检查（`region`、`auth`、`shape`、`thinking`、`effort`、`tool-choice`、`replay`、`token-limit`、`request`、`usage`、`cache`、`gate`）；`--record` 录 `tests/samples_dashscope_beijing.json`；`PENDING` 里去掉 dashscope |
| `tests/samples_dashscope_beijing.json` | 新增（12-09，百炼）。两条规则各六条真实回复，只有响应体 |
| `tests/_conformance.py` | `PACKS` 加 `dashscope_beijing:strip`、`dashscope_beijing:replay`（12-09，百炼） |
| `tests/test_frontends_dashscope_beijing.py` | 新增（12-09，百炼）。前端自己的规则，以及样本包与录制脚本的对应，105 条 |
| `CHANGELOG.md`、`README.md` | 12-09（百炼）：Unreleased 加两条，测试总数改成两个对话合计的数；架构表的 `vendors`、`providers` 两行补百炼 |

### 0.4 第 5 批的收尾记录（2026-12-09）

12-08 列出的七项都已关闭：

1. `mypy` 的那一处已改：先赋给标注了 `TransportResult` 的变量再返回。
2. 一致性测试的 7 个失败已修，都在测试侧。`wire_tool_result` 改用 `i.get("type")`；流式运行从 SSE 样本里取调用 id（`_conformance.call_of_stream`）；样本里补了 `step1_with_reasoning_sse`，是 `text_sse` 的推理项事件拼在 `step1_sse` 的函数调用事件之前。
3. `examples/verify_vendors.py` 已写。
4. 发版门槛已跑，见 0.5。
5. `OpenCodeGoTransport` 的单元测试已写。
6. `README.md`、`CHANGELOG.md` 已同步。
7. 等 0.6 节的决定，现在是四项。

另外做了两件 12-08 没有列的事：从 v0.2.3 的标签重新导出，对比线上指纹；用 `--record` 重录了一份样本，拿它跑一致性测试，全过。仓库里的样本没有替换。

### 0.5 在线核对记录

**OpenCode**，2026-12-08，Go 根地址 `https://opencode.ai/inference/go`，模型 `deepseek-v4.1-flash`、`qwen3.8-flash`、`minimax-m3`、`claude-haiku-5-5`、`gpt-6-luna`。

| 事项 | 结果 |
| --- | --- |
| 会话头 | 三条路径缺会话头都是 400 `MissingSessionID`；裸 UUID、任意字符串都可以，不需要 `ses_` 前缀。"空值等同缺失"12-08 没有实测（探测脚本把空值当作不带，发出去的请求里没有这个头），12-09 实测成立，见下 |
| V8 | 成立。33.8k token 的同一前缀，同一会话第二次读缓存 33792；换新会话回到 0，且耗时 8 秒。耗时不是可靠信号（同一次探测里，命中的第三次调用用了 5.57 秒），判定看的是 `cached_tokens` |
| 认证（V7） | chat 和 Responses 用 Bearer。Messages 用 Bearer 或 `x-api-key` 都行，两个同时带也行。Bearer 先校验：Bearer 错而 `x-api-key` 对，结果是 401。`anthropic-version` 可有可无 |
| 路径 | `/openai/v1/chat/completions`、`/openai/v1/responses`、`/anthropic/v1/messages` 都返回协议自己的形状，流式与非流式都是 |
| V6 | chat 路径接受顶层 `reasoning_effort`（`low`、`max`，连目录没列的 `medium` 也收）。关闭思考用 `thinking: {"type": "disabled"}` |
| 推理回传 | 三条路径都是回传与不回传都接受。chat：不回传、回传、回传空串都 200。Messages（qwen，以及自适应思考下的 Haiku）：回传与不回传都 200。Responses：推理项放进 `input` 是 200，去掉 `encrypted_content` 也是 200。注意：12-08 的 chat 与 Haiku 的工具调用轮不带推理，"回传"与"不回传"是同一个请求体；真带推理链的核对是 12-09 做的，见下 |
| Messages 细节 | `cache_control` 有效：qwen 写 1098 读 1098，Haiku 写 1832 读 1844。`tool_result.is_error` 被接受。`claude-haiku-5-5` 拒绝手动思考预算（400，要求 `thinking.type.adaptive` 加 `output_config.effort`），现有降级阶梯能恢复。自适应思考下带 `temperature` 也是 400，原因相同 |
| 流式 | chat 是标准 chunk，末块不带 `stream_options` 也带 usage；`minimax-m3` 的流没有 `[DONE]`，但有 `finish_reason`。Messages 是标准事件，含 `ping` 和 `thinking_delta`。Responses 是标准事件 |
| 原生是 Messages 的模型走 chat | `qwen3.8-flash`、`minimax-m3` 的普通调用、带工具、流式都是 200 |
| 模型目录 | `GET {根地址}/v1/models` 不需要认证，每个条目带 `recommended_api`。按量 111 个模型，Go 36 个 |
| 账号状态引起的错误 | 按量根地址加 Go 密钥是 402，正文说明应走 Go；免费模型是 429 `FreeUsageLimitError`，因为该账号的免费额度已用完，文档说的 403 没有出现。12-08 留存的日志里没有这一条的记录；12-09 的实测结果不同，见下 |
| 费用 | Go 下 `usage.cost` 为 0，另有 `usage.opencode` 下的 `billing_source`、`list_cost`、`allowance`、`tokens` |

没验证的：按量根地址除 402 之外的行为，因为没有余额可花；上表以外的模型；Anthropic 官方端点。

**OpenCode Go**，2026-12-09，同一根地址、同一批模型，用 `examples/verify_vendors.py opencode_go` 整体重跑：57 项全过，另有 2 项只记录不判定。和 12-08 不一样的地方：

| 事项 | 结果 |
| --- | --- |
| 会话头为空值 | 实发空请求头，三条路径都是 400 `MissingSessionID` |
| chat 和 Responses 不带认证 | 都是 401，正文是 `OpenCode Go requires an API key`。12-08 只核对过 Messages |
| 推理回传，真带推理链 | chat 用 `qwen3.8-flash`：不回传、回传、回传空串都 200。Messages 用 `qwen3.8-flash`（手动预算）：不回传、回传、回传且 `tool_result.is_error` 都 200。Responses：追问里不回传、回传、回传但去掉 `encrypted_content` 都 200；工具结果轮里把推理项拼在调用之前回传也是 200（一致性测试用的拼接样本就是这个形状） |
| Messages 的 `cache_control` 缓存 | 不分会话：同一块内容在新会话里也读到。chat 路径的隐式缓存按会话分（V8 同日复测：33831 的前缀，同会话读 33792，新会话读 0）。前端的文件说明和预设说明已据此收窄到 chat 路径 |
| 账号 | 按量根地址加 Go 密钥是 402，正文说该模型从余额计费。Go 根地址的免费模型 `iceman-contributor-free` 是 400，正文说该模型的每个服务方都会用请求数据训练，要先在账号的隐私设置里允许。不是 12-08 记的 429 |
| 模型目录 | 按量 115 个（12-08 记的是 111），Go 36 个。两个根地址上 `claude-*` 都是 messages，文本类 `gpt-*` 都是 responses |
| 发版门槛 | `transport="opencode_go"` 经 `AgentRuntime` 跑真实的多轮工具循环，三条路径、流式与非流式各一次，六次都是 `done`：一次工具调用，两个请求，会话头是运行标识。改名之后用新名字重跑过 |
| 重录样本 | `--record` 重录了一份，结构与仓库里的样本一致；拿它跑离线一致性测试，全过。仓库里的样本没有替换 |

跑一次的全部请求约 70 个，24 秒。

**DeepSeek 官方**，2026-12-09，根地址 `https://api.deepseek.com`，路径 `/chat/completions`，模型 `deepseek-flash`、`deepseek-v4-pro`。先用临时脚本探了五轮（约 230 个请求），把结论写成 `examples/verify_vendors.py deepseek` 的检查之后再跑：只在 flash 上跑过几遍，两个模型完整地跑了三遍。最后完整的一遍是 80 项全过，另有 2 项只记录不判定；一次完整运行约 82 个请求。整件事在这个账号上花了 CNY 0.35（余额 1.90 → 1.55）。

| 事项 | 结果 |
| --- | --- |
| V3 思考开关 | 默认开启：回复的消息里带 `reasoning_content`（字符串，可能为空），`usage` 里带 `reasoning_tokens`。关闭用 `reasoning_effort: "none"` 或 `thinking: {"type": "disabled"}`；两者都给时以 `thinking` 为准。`reasoning_effort` 取值 `none`、`minimal`、`low`、`medium`、`high`、`xhigh`、`ultra`、`max`，除 `none` 外都开着思考；别的值是 **422**（不是 400），正文列出这八个值 |
| V1 不回传是否 400 | **分情况，和文档不一样**。端点自己生成过的轮，链丢了会被补回：200，而且 `prompt_tokens` 和回传时相同（flash 382/382、pro 376/376；flash 上换了工具结果、在前面加 system 消息或更早的对话、改助手轮的正文，也都补得回）。所以 `transport="chat"` 的工具循环在这个端点上跑得通，实测过：第二个请求不带链，循环照样 `done`。补不回才 400，正文是 `The reasoning_content in the thinking mode must be passed back to the API.`：端点没生成过的调用轮、循环里没带字段的最终回答、非思考模式下生成的历史拿到思考模式下发。流式路径上一样 |
| V2 没有链的轮 | 要带字段，空串就行：当前循环里的调用轮、一轮里的第二个调用轮、同一轮的两个调用、最终回答，带 `reasoning_content: ""` 都是 200。不带或为 `null`，补得回就 200，补不回就 400。空串从不被拒 |
| 范围 | 只管最后一条用户消息之后的助手轮；之前的轮不带也 200，伪造的调用轮也 200。请求不带 `tools` 时不要求，发了也不进上下文（flash 111/111、pro 91/91 个 prompt token）。思考模式关闭时同样不要求、不进上下文 |
| 触发条件 | 看请求里有没有 `tools`：`tool_choice: "none"` 也算有 |
| 链的正文 | 不校验：随意改写的链也是 200 |
| `tool_choice` | 文档说思考模式下 `required` 和指定工具会 400。实测两个模型上 `required`、指定工具、`none` 都是 200，带着思考。内核只发 `auto` |
| `temperature`、`top_p` | 思考模式下带了是 200。文档说思考模式下 `temperature` 无效，没有量 |
| 流式 | 标准 chunk，以 `[DONE]` 结束，usage 在末块上；不带 `stream_options` 末块也带 usage；`stream_options` 不和 `stream: true` 一起发是 400 |
| 请求字段 | 未知顶层字段被忽略（200）；`max_completion_tokens` 被忽略（设成 5，回答仍有 229 字符）；`max_tokens` 超出 `[1, 393216]` 是 400 并说明范围 |
| 认证 | Bearer；`x-api-key` 也收。不带是 401；错的密钥是 401 `Authentication Fails` |
| 地址 | `/chat/completions` 和 `/v1/chat/completions` 是同一个端点 |
| 缓存 | 不需要会话头：1150 token 的提示发两遍，第二遍读到 896 个命中 token，请求上只有 Bearer |
| 模型目录 | `GET /models` 要带密钥（不带是 401）。两个模型：上下文 1048576，最大输出 393216，强度 `low`、`high`、`max`，默认 `high` |
| 别名 | `deepseek-chat`、`deepseek-reasoner`、`deepseek-v4-flash` 都能调，回复的 `model` 是 `deepseek-flash` |
| 链的有无 | 默认强度（`high`）下，工具调用轮三次里三次没有链；`low` 下二十来次里见到一次为空。链为空时前端照规则发空串，门槛里那一次重问 |
| 发版门槛 | `transport="deepseek"` 经 `AgentRuntime` 跑真实的多轮工具循环，两个模型、流式与非流式各一次。最后完整的一遍里四次都是 `done`：一次工具调用，两个请求，第二个请求带的链与第一个回复给的链摘要一致（47–72 字符）。连同之前的几遍，十八次都完成 |
| 兜底前端的对照 | 同一个循环换 `transport="chat"`（默认强度）：也是 `done`，第二个请求的助手轮不带链。端点自己补回了。这一项要是变成 400，说明端点开始照文档做了 |

没验证的：端点对丢了链的轮记多久；端点另外提供的 Responses、Anthropic 两种协议；图像和文件输入、联网工具、JSON 输出、strict 模式；上下文超限时的报错。

**百炼（DashScope），北京地域**，2026-12-09，根地址 `https://dashscope.aliyuncs.com/compatible-mode/v1`，路径 `/chat/completions`。先用临时脚本探了九轮，把结论写成 `examples/verify_vendors.py dashscope_beijing` 的检查之后再跑：完整地跑了三遍。第一遍 89 项过、8 项失败，失败都在检查代码里（见本表之后）；第二遍 105 项全过；第三遍把检查补全之后是 125 项全过，另有 5 项只记录不判定。

| 事项 | 结果 |
| --- | --- |
| 地域与密钥 | 密钥按地域绑定：这把北京密钥在新加坡根地址 `https://dashscope-intl.aliyuncs.com/compatible-mode/v1` 上是 401 `invalid_api_key`。所以前端叫 `dashscope_beijing`（0.2 节）。`GET /models` 要带密钥，列出 196 个 id（只有 `id`、`object`、`created`、`owned_by`，没有能力信息） |
| V4 回传边界 | **没有模型要求回传，也没有模型拒绝回传**。工具调用之后的那一轮，不带链、带原链、带空串、带伪造的链，都是 200：`qwen3.8-flash`、`qwen4-max`、`qwen3.5-27b`、`qwen-plus`、`kimi-k3`、`kimi-k3.1-pro`、`deepseek-v4.1-flash`、`deepseek-v4-pro`。读不读看 `prompt_tokens`：发回去的链计入输入——`kimi-k3` 271 → 312、`kimi-k3.1-pro` 271 → 304、`qwen3.8-flash` 387 → 402、`qwen4-max` 233 → 244、`qwen3.5-27b` 340 → 398、`deepseek-v4-pro` 359 → 371（伪造的链是 +11 到 +12）；`qwen-plus` 不计（207 / 207）。`preserve_thinking` 设不设，token 数都一样。`kimi-k3` 在追问（不带工具）、一轮里两次调用、新用户消息之前的轮、关着思考时也都接受回传 |
| V5 `enable_thinking` 与 `tool_choice` | 开着思考时，`qwen-plus`（加 `enable_thinking: true`）的 `required` 和指定函数是 400，`qwen3.5-27b` 的 `required` 是 400，正文是 `The tool_choice parameter does not support being set to required or object in thinking mode`；`qwen3.8-flash`、`qwen4-max`、`kimi-k3`、`deepseek-v4.1-flash` 都收。`auto`、`none` 处处是 200。内核只发 `auto` 和 `none`，碰不到这条限制 |
| 思考开关 | `enable_thinking` 是开关：`qwen3.8-flash`、`qwen3.5-27b`、`kimi-k3`、`deepseek-v4.1-flash` 不设就带链，设 `false` 就不带；`qwen-plus` 反过来，设 `true` 才带。`thinking: {"type": "enabled"}` 在 `qwen-plus` 上不起作用。`thinking_budget: 50` 在 `qwen-plus`、`qwen3.5-27b` 上正好是 50 个推理 token；`kimi-k3` 是 400 `Parameter thinking_budget is not supported.` |
| `reasoning_effort` | 取值因模型而异，400 里逐个列出（清单见 0.2 节）。`none` 关闭思考，在把它列为取值的模型上；`deepseek-v4-pro`、`glm-5.3` 没有这个取值，给了就是 400。`qwen-plus`、`qwen-flash` 不读这个字段，乱填也是 200。另外见到 `minimal` 在 `qwen3.5-27b`、`qwen3.7-plus`、`qwen3.6-plus` 上没有链，在 `qwen3.8`、`qwen4`、Kimi 上有；这一条没有写成判定 |
| 非流式与思考 | 文档说 `qwen3.5-27b` 这类开源版只支持流式思考，非流式会报错。实测非流式照样带链，没有见到那个报错 |
| 流式 | 标准 chunk：`delta.reasoning_content` 在前，然后是 `content` 或工具调用碎片；末尾是带 `finish_reason` 的 chunk、一个 `choices` 为空的 usage chunk，再是 `data: [DONE]`。不带 `stream_options`，usage chunk 照样来。`stream: false` 配 `stream_options` 是 400 |
| 用量 | `prompt_tokens`、`completion_tokens`、`total_tokens`，加 `prompt_tokens_details.cached_tokens`、`completion_tokens_details.reasoning_tokens`（部分模型另有 `text_tokens`、`image_tokens`）。内核的 `norm_usage` 直接读得出来 |
| 隐式缓存 | `cached_tokens` 里能看到命中（256、127、384、512），也能看到同一个 700 token 的请求隔几秒重发三次都是 0。没有找到请求里能当键的东西，前端不发会话头。只记录，不判定 |
| 请求字段 | `max_tokens` 是正确写法。`max_completion_tokens` 也是 200，但在 `qwen3.5-27b` 上每次都让推理链混进了 `content`、`reasoning_content` 为空（问到五次，五次如此）；兜底前端靠 400 才能发现该换写法，这里发现不了。未知顶层字段、消息里的未知字段、工具结果上的 `is_error` 都被忽略。`X-DashScope-Custom-Data`（审计日志用的标识头）被接受，前端不发它，宿主要用经 `default_headers`。不存在的模型是 404 `model_not_found` |
| 认证 | 只认 Bearer。不带是 401（`You didn't provide an API key`）；`x-api-key` 算作没带；错的密钥是 401 `invalid_api_key`。长得不像密钥的 Bearer 也算作没带 |
| 这个账号上调不了的模型 | `kimi/kimi-k3`（月之暗面经百炼部署）、`MiniMax/MiniMax-M3.1-Flash` 是 400 `The product is not activated`；`qwen-turbo` 是 429 `limit_requests` |
| 发版门槛 | `transport="dashscope_beijing"` 经 `AgentRuntime` 跑真实的多轮工具循环，`qwen3.8-flash` 与 `kimi-k3`、流式与非流式各一次，最后三遍里（一遍只跑门槛）十二次都是 `done`：一次工具调用，两个请求，都带 Bearer、不带会话头。`kimi-k3` 第二个请求带的链与第一个回复给的链摘要一致；`qwen3.8-flash` 第二个请求的助手轮不带 `reasoning_content` |
| 重录样本 | `--record` 录了一份两条规则的样本，拿它跑离线一致性测试，20 条全过 |

第一遍里那 8 项失败都在检查代码里，不在前端里：门槛的探针写的是 `m["reasoning_content"]`，Qwen 模型的请求不带这个字段（那个对话后来也把它改成了 `.get`）；请求路径少算了根地址自带的 `/compatible-mode/v1`；把 400 里的取值表当成了对所有模型一样，实际 `qwen3.5-27b` 没有 `max`；把一个不像密钥的 Bearer 当成了"错的密钥"。其中取值表那一条是实测得到的新事实，前端的文件说明和预设 notes 按它改了。

没验证的：新加坡、弗吉尼亚、东京地域；北京地域的业务空间专属域名；百炼另外提供的 Responses 兼容接口和 DashScope 原生接口；图像和文档输入；表里没有的模型；月之暗面部署的 Kimi。

**第 11 节的状态**：V1–V3（DeepSeek）、V4、V5（百炼）和 V6–V8（OpenCode）已核对。V9、V10 没有密钥、未核对；0.6 节有它们在 LiteLLM 里的做法，可以当作待核对的假设。

### 0.6 关于 LiteLLM

实施中被问到"这些改动是否相当于 LiteLLM，是否直接用它更好，能否只参考它的一部分"。结论如下。**尚未决定是否写进计划。**

- **许可**：`litellm/enterprise/` 之外是 MIT，可以读、抄、改、随包发布，保留声明即可。
- **功能重叠**：LiteLLM 从 v1.109.0（2026-11-11）起有 `opencode_go/` provider，功能和第 5 批一致；第 4、6 批的目标它都现成，共 219 家 provider。第 1–3 批与它不重叠。
- **实测成本**（1.113.0，本机 Python 3.10）：354 MB、66 个发行包、22 个原生扩展；`import litellm` 9.6 秒，对比 `import lithe` 0.50 秒；单次调用开销 15.9 毫秒，对比 4.9 毫秒。
- **行为差异**：chat 输入经它转成 Messages 时丢掉 `is_error` 和推理，不带 `cache_control`；出错时抛 `litellm.BadRequestError: Opencode_goException - {…}`，内核依赖网关原话的诊断要重新对接；没给会话标识时它不代为生成。用 OpenCode 密钥实测，它的 `opencode_go/` 在三种格式、流式和工具循环上都能跑通。
- **它没解决的问题**：推理回传这一类 bug 在它那里反复出现（#26395、#37636、#37270、#41392、#53133）。
- **按代码抽不出来**：各家聊天转译一共只有几千行，但它们的静态依赖闭包是整个包的 87%。

建议：不作为内核依赖；按三种方式参考。读它的 `litellm/llms/<厂商>/chat/transformation.py`，当作厂商规则的记录；截取它的模型目录，当作模型级数据；用本地回显服务器把它当作离线参照物。每加一家厂商的顺序改成：读规则，差分对比，再只对分歧点和第 11 节做在线核对。

参照物一次运行得到的各家做法如下。**这些是假设，不是结论**；百炼那一条就是它自己没关的 #53133。

| 厂商 | LiteLLM 1.113.0 的做法 | 对应第 11 节 |
| --- | --- | --- |
| DeepSeek 官方 | `reasoning_effort` 同时发顶层字段和 `thinking: {"type":"enabled"}`；历史缺推理时自动补一个 | V2、V3 |
| 百炼 | 只透传顶层 `reasoning_effort`，不映射 `enable_thinking`，传 `thinking` 报不支持 | V4、V5 |
| 智谱 | `reasoning_content` 与 `thinking` 原样透传，不补 | V9 |
| Moonshot | 缺推理时补；悄悄丢掉 `temperature` | — |
| OpenRouter | `reasoning` 与 `reasoning_details` 原样回传；加 `http-referer`、`x-title` 头 | V10 |

其中 DeepSeek 一行已于 12-09 核对，结果见 0.5：这家端点对"历史缺推理"分两种情形，它自己生成过的轮自己补回，补不回才 400；前端在没有链的轮上补空串就够。LiteLLM 补的是什么，没有核对。

百炼一行也于 12-09 核对（百炼），结果见 0.5：`reasoning_effort` 确实是原样透传，前端也这么做，不映射 `enable_thinking`；但"传 `thinking` 报不支持"不成立，`qwen-plus` 收下 `thinking: {"type": "enabled"}` 之后照样不思考，是忽略，不是报错。V4 的答案是：没有模型要求回传，Kimi K3 读得到发回去的链，`qwen-plus` 丢弃它。LiteLLM 那个没关的 #53133 是不是因此就不成立，没有核对。

**等维护者决定**：

1. 是否采纳上面的参考方式，并据此缩减第 4、6 批的范围，只为实际会配置的厂商做。
2. Go 订阅下的费用口径。网关的 `usage.cost` 是 0，所以内核现在对 Go 调用记账为 0，`max_cost` 不起作用。候选是网关的 `opencode.allowance`（实际从套餐扣的数），或 `list_cost`（价目表估算，LiteLLM 用的）。
3. 是否修 `anthropic.py` 的 `_finalize`，让自适应思考下也丢掉 `temperature`。在线核对到了 400，现有降级阶梯能恢复，但会多付一次 400。现有测试没有相反的断言。
4. OpenCode 上原生是 Messages 的模型（qwen、minimax）默认走 chat 由网关转换，还是另外提供指定原生路径的办法。现在可以用 `base_url` 钉住协议。
5. `deepseek` 预设的 `transport` 要不要现在就指向前端 `deepseek`。按 0.9 节第 4 步，已有预设改指向前端名是第 6 批的事，所以预设默认仍走 `chat` 兜底前端，`notes` 里写了工具循环要显式设 `transport="deepseek"`。提前改只是一行，代价是已有配置的线上请求会变：带 `tools` 时多出 `reasoning_content`。
6. DeepSeek 的模型目录（两个模型都是 1M 上下文、384K 最大输出）要不要进预设的 `context_window_by_model`。没有它，内核的中途裁剪仍按字符估计。本批没有加。
7. 内核字段要不要按 OpenCode 的说法改名。OpenCode Go 对客户端只要求两样：用**自己的 user agent** 标识自己（如 `my-coding-agent/1.0`），每个会话带一个稳定的 **session ID**（`x-opencode-session`）。内核里 `session_id`（`LLMConfig.session_id`；一次运行没给时用 `run_id` 兜底）已经是会话标识，也已经进了 OpenCode 的请求头；客户端身份由 OpenCode 前端自动发 `User-Agent: lithe/<版本>`（宿主可用 `default_headers` 覆盖）；`user_id` 只做存储的租户隔离，从不上线路。`run_id` 与 `session_id` 是两个层次（一次运行 / 一段会话），`user_id` 和"agent"无关。改名要动存储键、CLI 和宿主，建议保留现在的名字；这层对应 12-09 已写进 `AgentContext` 的说明。
7. 百炼的名字 `dashscope_beijing` 是否合适（百炼）。计划里写的是 `dashscope`；按 0.9 节的口径和 OpenCode Go 的先例，名字只说核对过的端点，所以带了 `beijing`。要是维护者要 `dashscope`，改名涉及模块、类名、注册表键、预设、样本文件名、测试 id 和核对脚本的厂商参数，都是机械替换，改完要用新名字把在线核对再跑一遍。
8. `qwen` 预设要不要现在就指向 `dashscope_beijing`，或者干脆删掉、只留 `dashscope_beijing`（百炼）。两个预设的默认地址相同，`qwen` 仍走 `chat` 兜底前端。对 Qwen 模型，两个前端发出的请求逐字节相同（有测试守着），所以改指向只影响在百炼上用 Kimi K3 的配置：工具循环里会多出 `reasoning_content`。
9. 宿主要不要能经 `extra_body` 的 `preserve_thinking` 让 Qwen 也回传推理链（百炼）。实测发回去的链在 `qwen3.8-flash`、`qwen4-max`、`qwen3.5-27b` 上本来就读得到，`preserve_thinking` 设不设 token 数都一样；百炼文档对 Qwen 的建议是不要带。前端现在对 Qwen 一律不回传，宿主没有办法越过它。本批没有做。
10. 百炼的模型要不要进预设的 `context_window_by_model`，同第 6 项（百炼）。没有核对各模型的窗口，本批没有加。

（原第 5 项"名字是否也带 Go、预设默认根地址是否改为 Go"已于 12-09 定下并实施，见 0.2 节。）

### 0.7 接手顺序

1. **可以马上做的**：0.6 节的决定，现在是十项，第 7–10 项是百炼那边加的。其中第 2 项（Go 的费用口径）会改到 `opencode_go.py` 的用量取法，最好在第 5 批发版前定；第 5 项（`deepseek` 预设指向谁）和第 8 项（`qwen` 预设指向谁）各只有一行。
2. **有密钥才能做的**：第 4 批的两家都做完了。还要密钥才能做的只剩百炼的其余部分（百炼）：别的地域、北京地域的业务空间专属域名、月之暗面部署的 Kimi（要先在控制台开通）。做法照 0.9 节。
3. **不必做的**：不必为每一家厂商都取密钥。只为实际会配置的厂商做；缺密钥的那家先不做，它的端点继续走 `transport="chat"` 的兜底前端。一家的密钥不能代替别家的密钥：OpenCode 的密钥核对的是网关的行为，不是各家官方端点的。
4. **第 6、7 批**按原计划，分别依赖第 4 批和第 6 批。第 6 批的"预设改指向前端名"多了一个对象：`deepseek` 预设现在仍指向 `chat`。
5. **发版**：维护者定了 0.3.1（0.3.0 这个号以前可能有过、已被删掉）。第 4 批的两家随它提交、推送并在 GitHub 发布；发版前记得重装 lithe-cli 虚拟环境里的内核副本。

### 0.8 环境与注意事项

- 仓库里的 `.venv` 是 Linux 布局，在这台 Windows 机器上不可用，用的是系统 Python 3.10.8。
- site-packages 里装着 lithe 的非可编辑副本（0.2.3）。测试必须在仓库根目录用 `python -m pytest` 跑，才能测到工作区的代码。
- 密钥只经进程环境变量注入，没有写进任何文件；`tests/samples_opencode_go.json` 只含响应体。12-08 和 12-09 提供密钥的对话记录里都留着 key，建议更换。
- 核对期间 Go 的三项额度始终显示 0%。
- 临时目录 `%TEMP%\kilo` 下有：12-08 的探测脚本和日志（`opencode-recon\`，已固化进 `examples/verify_vendors.py`，可以删）；装了 litellm 的虚拟环境（`litellm-venv\`，354 MB）；12-09 改动前的工作区备份（`lithe-backup-20261209\`）和 v0.2.3 的导出（`lithe-023-export\`）。它们都不持久，也不在仓库里；事实已记录在 0.5 和 0.6。
- PowerShell 5.1 的 `>` 重定向写出的是 UTF-16，重录指纹或样本时让 Python 自己写文件。
- 在线核对脚本的用法：`python examples/verify_vendors.py opencode_go` 跑全部；`--only gate` 只跑发版门槛；`--skip cache` 跳过 33.8k token 的缓存探测；`--record tests/samples_opencode_go.json` 重录样本。密钥取自 `OPENCODE_API_KEY`，根地址取自 `OPENCODE_ROOT`（默认 Go）。
- 做第 7 批之前记得：lithe-cli 的虚拟环境里装的是内核的副本，改完内核要重装。
- DeepSeek 的密钥（12-09）同样只经进程环境变量注入，没有写进任何文件；`tests/samples_deepseek.json` 只有响应体，录完之后查过不含密钥。提供密钥的那条消息里留着 key，建议更换。
- DeepSeek 这个账号的余额开始是 CNY 1.90，全部做完是 CNY 1.55，一共花了 CNY 0.35。探测五轮约 230 个请求，CNY 0.07；完整跑一遍核对（80 项，约 82 个请求）大约 CNY 0.05，pro 占大头。余额接口有延迟，单次的花费只能估。开发时用 `--model deepseek-flash` 只在 flash 上跑。计价分时段：工作日北京时间 9–12 点、14–18 点是高峰，价格加倍；12-09 的核对都在高峰里。
- 核对脚本的 DeepSeek 用法：`python examples/verify_vendors.py deepseek` 全跑；`--only gate` 只跑发版门槛；`--only replay --model deepseek-flash` 只在一个模型上核对回传规则；`--record tests/samples_deepseek.json` 重录样本；`--skip cache` 跳过 1150 token 的缓存探测。密钥取自 `DEEPSEEK_API_KEY`，根地址取自 `DEEPSEEK_ROOT`（默认官方根地址）。
- **12-09 有两个对话在同一个工作区里并行**：这个做 DeepSeek，另一个做百炼（`dashscope_beijing.py`）。两边都改了 `vendors/__init__.py`、`examples/verify_vendors.py`、`bundles/providers.py`，各自都用定点替换，到这个记录写下时为止没有互相覆盖。两边合在一起之后的四条检查见 0.1（1180 通过）；v0.3.1 提交前又跑过一遍。
- 临时目录 `%TEMP%\kilo\deepseek-recon\` 下有：五轮探测的脚本和日志（`common.py`、`recon1.py`–`recon5.py`，各自的 `.log`）、最后一次完整核对的输出（`verify-final.log`）、HEAD 的导出（`head-export\`，用来数测试条数）。它们都不持久，也不在仓库里；事实已记录在 0.5。
- 百炼的密钥（12-09）同样只经进程环境变量注入，没有写进任何文件；`tests/samples_dashscope_beijing.json` 只有响应体，录完之后查过不含密钥。提供密钥的那条消息里留着 key，建议更换。
- 百炼账号的余额和花费没有量。探测九轮约 390 个请求，核对三遍；用的大多是 flash 档的模型，`qwen4-max`、`deepseek-v4-pro`、`kimi-k3.1-pro` 各只有十来个小请求。
- 核对脚本的百炼用法：`python examples/verify_vendors.py dashscope_beijing` 全跑；`--only gate` 只跑发版门槛；`--skip cache` 跳过隐式缓存的探测（同一个请求发三次，每次隔 8 秒）；`--record tests/samples_dashscope_beijing.json` 重录样本。密钥取自 `DASHSCOPE_API_KEY`，根地址取自 `DASHSCOPE_ROOT`（默认北京地域的共享域名）。
- 并行这件事，百炼那边的记录（12-09）：两边合在一起之后四条检查跑过，结果在 0.1。两边都改到的文件是 `vendors/__init__.py`、`examples/verify_vendors.py`、`bundles/providers.py`、`tests/_conformance.py`、`README.md`、`CHANGELOG.md` 和本文档，各自都用定点替换，没有互相覆盖。核对脚本里百炼一段的常量和函数用 `DASH_`、`dash_` 前缀，DeepSeek 一段用 `DS_`、`ds_`；百炼一段不调用 DeepSeek 一段的任何名字。
- 临时目录 `%TEMP%\kilo\dashscope-recon\` 下有：九轮探测的脚本（`dsprobe.py`、`probe0.py`–`probe7.py`，另有读文档用的 `docgrep.py`）和三遍核对的输出（`run1.log`、`run3.log`）。它们都不持久，也不在仓库里；事实已记录在 0.5。

### 0.9 加下一家厂商的步骤

照 OpenCode Go 这一轮的做法：

1. 在 `examples/verify_vendors.py` 里给这家厂商写检查，先跑通，再把结论写进前端文件。没有验证过的内容不写（引言的硬规定）。脚本按厂商分段，OpenCode Go 的一段可以当模板；还没写的厂商列在脚本的 `PENDING` 里，带着它需要的密钥名和要核对的事项。
2. 写 `lithe/transports/vendors/<名字>.py`：调用编解码器和三个协议前端，组合而不继承，不 import 其他厂商文件。文件头写清每条规则的依据。
3. 在 `lithe/transports/vendors/__init__.py` 的 `FRONTENDS` 里加一行。
4. 在 `lithe/bundles/providers.py` 里加预设。已有预设改指向前端名是第 6 批的事。
5. 录样本包：`python examples/verify_vendors.py <名字> --record tests/samples_<名字>.json`。
6. 在 `tests/_conformance.py` 的 `PACKS` 里加这个包。`tests/test_frontends_conformance.py` 的六条行为测试会自动跑到它；注册了却没有包的厂商会被最后一条测试拦住。
7. 写这个前端自己的单元测试，照 `tests/test_frontends_opencode_go.py`。
8. 跑四条检查，再用真实密钥过一次发版门槛（带工具的多轮循环）。
9. 同步 `README.md` 的架构表和 `CHANGELOG.md` 的 Unreleased。

名字的口径：名字说的是核对过的那个端点，不更宽。一家有多个端点而只核对了一个（比如 OpenCode 的 Go 和按量），名字要能区分。

### 0.10 这一轮的教训

- 探测脚本要把想核对的东西真的发出去。12-08 的"空会话头"探测把空值当作不带，请求里根本没有这个头。
- "回传"要真的有东西可回传。模型在工具调用前不一定给推理，要换一个会给的模型，或者从另一轮里取。
- 流式和非流式是两次生成，id 不同，断言要各用各的样本。
- 耗时不是证据。缓存命中看 `cached_tokens`，不看秒数。
- 同一个网关上不同路径的缓存规则可以不同：chat 的隐式缓存按会话分，Messages 的 `cache_control` 缓存不分。结论要写清楚是哪条路径。
- 样本里拼接出来的东西要在文件里说明（`_spliced`），并由测试守住它能从单条样本逐字节重建。
- 厂商名里带限定词时（`opencode_go`），"共享层不出现厂商名"的守护要把词干也算进去，否则会漏掉光写 `opencode` 的情况。
- 文档写的坏结果，不一定在最简单的情形下出现。DeepSeek 文档说带 `tools` 不回传推理链就 400，实测端点会把它自己生成过的轮的链补回来；要构造一个端点补不回的轮（伪造的调用轮），才看得到 400。探测要先问"文档说的结果真的发生吗"，再问"什么时候发生"。计划里"从第二步起就会 400"的推断因此不成立，`CHANGELOG` 和预设 `notes` 都按实测写了。
- 推理链有没有，取决于强度和提示。默认强度下 DeepSeek 在工具调用轮上不给链（三次里三次为空），`low` 下几乎每次都给。"有东西可回传"不能靠运气：录制和核对都要按强度选，并且重试。
- 一条结论里的几件事要分开写。"兜底前端在这个端点上跑得通"是实测，"跑得通是因为端点自己补回"也是实测（prompt token 数相同），"端点记多久"没有测。混成一句就成了没有验证过的内容。
- 记录线上请求的探针要按"字段可能不在"来写。DeepSeek 那一段的 `_ReplayTap` 起初写的是 `m["reasoning_content"]`，前端每次都带这个字段，所以一直没暴露；对照检查一跑兜底前端就 `KeyError`。现在是 `m.get(...)`。
- 一条规则可能落在比计划更低的一层（百炼）。计划把百炼的回传当成端点级规则——"Qwen 不回传，Kimi K3 回传"；实测没有任何模型要求回传或拒绝回传，差别只在读不读。前端的表因此是"谁读得到"，不是"谁要求"，而且只写了核对过的两个模型。要先问"文档说的那个结果真的分模型吗"，再决定表长什么样。
- 端点自己的报错就是文档（百炼）。`reasoning_effort` 的取值表每个模型都不一样，400 的正文里逐个列着。第一遍核对把它当成了端点级的事实，8 项失败里有 3 项是这个原因。写判定之前先把每个模型的报错原文读一遍。
- 200 不等于没问题（百炼）。`max_completion_tokens` 是 200，却让开源模型的推理链混进了 `content`；兜底前端靠 400 才知道该换写法，这种情形发现不了。所以前端的文件说明要写明"哪个写法是对的"，不能只写"哪个会被拒"。
- 文档会落后于端点（百炼）。文档说 `qwen3.5-27b` 非流式思考会报错，实测不会；文档说 `preserve_thinking` 控制模型读不读历史推理，实测设不设 token 数都一样。写进前端的每一条都要有实测的依据，文档只用来知道该问什么。
- 密钥的形状本身就是线索（百炼）。这把密钥以 `sk-ws-` 开头、只在北京的根地址上有效，所以前端叫 `dashscope_beijing`。到另一个地域的根地址上试一次（一个 401）就把地域钉死了，比读文档便宜。
- "回传被读到"要看 `prompt_tokens` 的差，不看回答像不像记得（百炼）。同一段历史，带链和不带链各发一次，输入 token 多出来的那部分就是链；四个 Qwen、两个 Kimi、两个 DeepSeek 模型都是这样比的，伪造的链也照数不误。

---

## 1. 背景

### 1.1 现状

Lithe 是一个存储无关的 ReAct 内核。与模型端点通信的部分有三层：

| 层 | 位置 | 职责 |
| --- | --- | --- |
| 线路层 | `lithe/wire.py` | 重试、退避、`Retry-After`、请求头拼装、SSE 分帧、400 诊断 |
| 协议层 | `lithe/transports/{openai_chat,openai_responses,anthropic}.py` | 三种协议各一个传输层，把内核的统一消息变成请求，把响应变回统一结果 |
| 预设层 | `lithe/bundles/providers.py` | 厂商预设表 `PRESETS`，经 `apply_preset` 摊平成 `LLMConfig` 字段 |

`LLMConfig`（`lithe/runtime/config.py:19`）是宿主声明端点的唯一位置，与厂商相关的字段只有四个：`transport`、`base_url`、`extra_body`、`default_headers`。

### 1.2 触发这次重构的三个问题

**问题一：OpenCode 需要会话头，内核发不出来。**
OpenCode 的网关要求每个会话带一个稳定的 `x-opencode-session` 请求头，Go 订阅是硬性要求，按量付费也建议带。内核目前没有任何会话标识上线的途径：`default_headers` 是静态的，每次请求原样发送（`runtime/loop.py:683`、`:727`），三个传输层发出的请求里没有任何会话字段。另外它的 Messages 端点用 Bearer 认证，而内核对 Messages 协议固定发 `x-api-key`（`transports/anthropic.py:159`）。

**问题二：DeepSeek 的推理回传规则与内核现状冲突。**
DeepSeek 官方文档规定：请求带 `tools` 时，历史所有轮的 `reasoning_content` 必须回传，否则返回 400；`deepseek-flash` 和 `deepseek-v4-pro` 默认开启思考。内核的 chat 传输层在出站时无条件删掉 `reasoning_content`（`transports/openai_chat.py:385` 的 `_chat_outbound`），`deepseek` 预设的说明文字还写着"不回传，无需配置"（`bundles/providers.py:151`）。按文档推断，用默认开启思考的模型跑工具循环，从第二步起就会 400。这一条没有用真实端点复现过，属于高可信的推断。

**问题三：自定义路由转发了某一家，方言没变但地址变了。**
一个路由把百炼转发一遍，线上仍然是百炼的方言，`base_url` 换成了路由的地址。现有机制要求借用厂商名 `provider: "qwen"` 来表达"用百炼的方言"，语义不清；一个路由下挂多种上游时，一个档案只能选一个 `provider`；不写 `provider` 的自定义端点则完全没有方言信息。

### 1.3 同一家内部的规则也不一致

"要不要回传推理"不只是一个厂商一个规则，同一个端点上不同模型规则不同：

| 端点和模型 | 规则 | 出处 |
| --- | --- | --- |
| DeepSeek 官方，请求带 `tools` | 必须回传，否则 400 | DeepSeek 文档 Thinking Mode |
| DeepSeek 官方，请求不带 `tools` | 不需要回传，传了也被忽略 | 同上 |
| 百炼上的 Qwen | 只保留 `content`，明确不要带 `reasoning_content` | 百炼文档"通义千问模型的多轮对话" |
| 百炼上的 Kimi K3 系列，以及开启 `preserve_thinking` 的 Qwen3.6 以上 | 需要回传 | 百炼文档"深度思考模型的用法" |

这说明厂商差异至少有两个层级：端点级和模型级。任何只有一层的方案都不够。

---

## 2. 原因分析

### 2.1 决策散落在三处

同一个"这次请求长什么样"的决策，现在要经过三处才能定下来：

1. `apply_preset`（`bundles/providers.py:206`）把预设摊平进 `LLMConfig`。
2. 每个传输层的 `_merge_extra`（`transports/base.py:82`）再把宿主的 `extra_body` 和内核字段合并一次。
3. Anthropic 的 `_Degradation.__init__`（`transports/anthropic.py:526`）在发请求前再判断一次用哪种思考模式、要不要采样参数、要不要缓存标记。

差异每多一种，这三处都要各改一次。这是"修补感"的来源，不是差异本身的数量问题。

### 2.2 预设表是空壳

`PRESETS` 的七个厂商条目只有 `base_url`、`transport`、`document_format` 和一段说明文字，**没有任何一条定义了 `extra_body` 或 `default_headers`**。推荐写什么只出现在 `notes` 里，是给人看的，不会进入配置。

结果是"厂商差异靠预设"在代码里并不成立：实际差异全靠使用者在各自的档案或代码里手写。同一个厂商的字段，lithe-cli 的档案里写一遍，CPSS 这类宿主的代码里再写一遍，没有统一来源。

模块文档自己也规定了预设只放"对该端点下每一个模型都安全"的字段（`providers.py:26`），模型相关的开关留在 notes 里。这条规则本身是对的，但它意味着预设这个形态装不下模型级差异。

### 2.3 通用传输层里堆了条件分支和试探阶梯

- chat 传输层有两个"吃一次 400 再改写法"的试探：`max_tokens` 改名为 `max_completion_tokens`，流式请求去掉 `stream_options`（`openai_chat.py:408`、`:646`）。
- Anthropic 传输层有一套五步的降级阶梯（`anthropic.py:549` 起），外加五个进程级的记忆集合（`anthropic.py:99` 至 `:107`）。
- `apply_preset` 里有一个变通写法：Anthropic 预设往 `extra_body["thinking"]` 里塞一个对象来告诉传输层用自适应思考（`providers.py:248`）。

试探降级对"不知道是什么的自定义端点"是有价值的，是内核"诚实失败"风格的一部分。问题在于它被所有端点共享，连已知厂商也要走。

### 2.4 消息级差异被无条件处理

`_chat_outbound` 不分端点地删除推理字段和 `is_error` 字段。这类差异藏在消息编码里，不报错在当轮，排查困难。LangChain 在同一个问题上反复了三次（见第 3 节），说明这不是个别疏忽，而是把厂商知识放进通用路径后的必然结果。

### 2.5 为什么"跨厂商的兼容键"也不采用

在确定本方案之前，曾考虑过一条中间路线：保留通用传输层，增加一个类型化的兼容记录（认证方式、推理强度写法、回传策略等键），由预设表填值。放弃它的原因：

- **键之间会互相依赖。** 一旦出现"回传策略取决于是否开启思考，开启方式又取决于推理强度写法"，嵌套就回来了。
- **合并层级只增不减。** 为了表达模型级差异至少要三层合并（方言默认、模型规则、宿主覆盖），pi 的同类设计已经有约 40 个键和四层合并。
- **词汇表是提前设计的。** 还没遇到差异就先定义键名，多半定义错。

LangChain 维护者的结论与此一致：让通用类去处理每个第三方对标准做的扩展是不现实的。他们最终的做法是每个方言一份代码。

---

## 3. 外部调研结论

| 项目 | 方言差异写在哪 | 实例（地址、密钥） | 模型级数据 | 对我们的启示 |
| --- | --- | --- | --- | --- |
| Kilo `packages/llm` | 每个厂商一个文件，把协议、端点、认证、成帧拼成一条"路由" | 构造参数 | models.dev 目录 | 厂商文件可以很薄；README 明确反对预先加宽公共接口 |
| pi `packages/ai` | 模型上的 `compat` 标志（约 40 个）加中性请求选项 `sessionId` | 工厂参数 | 自动生成的目录，按 URL 猜 | 键要扁平、互不依赖；按 URL 猜方言对路由场景失效 |
| LangChain | 每个厂商一个适配包，差异是类里的代码 | 构造参数 `base_url` 等 | `model.profile`，来自 models.dev | 不靠地址识别方言；代价是包多、依赖厂商 SDK |
| Lithe 现状 | 通用传输层里的条件分支和试探 | `LLMConfig` | 仅 Anthropic 的三张手写表 | 决策散落，预设是空壳 |

**关于 GCC 的类比。** GCC 不是每种语言从头写到尾，而是三段：前端按语言各写各的、互不引用；中端在中间表示上做优化，只写一次；后端按目标芯片写，所有语言共用。它做到的隔离是没有任何一个前端包含另一种语言的规则，所以 C 升级不影响 Fortran；但优化没有每种语言各写一遍。

映射到 Lithe：

| GCC | Lithe | 现状 |
| --- | --- | --- |
| 语言 | 厂商 | 没有这一层 |
| 中间表示 | 内核的统一消息、工具调用、用量、推理项 | 已有 |
| 中端 | ReAct 循环、上下文压缩、预算、记账 | 已有，与厂商无关 |
| 后端 | HTTP、SSE 分帧、重试 | 已有，在 `wire.py` |

要补的只是前端这一层，并把散落在别处的厂商知识搬进去。

---

## 4. 目标与非目标

### 4.1 目标

1. 每个厂商的差异写在一个自成一体的文件里，从上到下读完就是这个厂商的全部差异。
2. 厂商文件之间互不引用；一个厂商的变更不影响其他厂商。
3. 共享层（编解码器、线路层）里不出现任何厂商名。
4. 不引入任何厂商 SDK，运行时依赖仍然只有 `httpx`。
5. 现有宿主不改代码、不改配置，行为逐字节不变。
6. 不写路由也能用一个厂商名接上各家端点；自定义路由可以指定方言、自填地址。
7. 会话标识可以随请求发出，值由宿主给、位置由厂商前端决定。

### 4.2 非目标

- 不支持 DashScope 原生接口、Gemini 原生接口、Bedrock 等不属于现有三种协议的接口。这些以后作为新的编解码器加前端来做，不在本计划内。
- 不做 OAuth、订阅制登录、会过期的 token。这是独立的认证模块。
- 不追求不同厂商之间的"共同点"抽象。两家有相同的怪癖时，各自写一遍或下沉纯机械的辅助函数，语义归各自的前端。
- 不按地址自动识别厂商。只能作为以后的可选便利，不作为机制。
- 不改动 ReAct 循环、工具系统、撤销、存储。

---

## 5. 必须保持不变的公开面

实施前先读这一节。以下各项都有现存的依赖方，破坏任何一项都会波及宿主或测试。

| 公开面 | 依赖方 | 备注 |
| --- | --- | --- |
| `lithe.transports.make_transport("chat" / "responses" / "messages")` | 运行时（`runtime/loop.py:210`）、CLI | 旧名字必须继续可用 |
| `lithe.transports.ChatCompletionsTransport` / `ResponsesTransport` / `MessagesTransport` | `lithe/__init__.py:48`、`bundles/images.py:45`、`bundles/documents.py:57`、测试 | |
| `lithe.transports.LLMTransport` 协议 | `runtime/config.py:15`、自定义传输层的宿主 | 签名变更见 7.4 节的兼容垫片 |
| `lithe.transports.norm_usage` / `norm_finish_reason` | `runtime/loop.py:50`、测试 | |
| 模块 `lithe.transports.openai_chat` 及其 `chat_completion`、`first_content`、`iter_chat_completion`、`strip_think`、`_chat_outbound` | `lithe/__init__.py:51`、`bundles/images.py:46`、`bundles/documents.py:58`、测试 | 测试里有 `monkeypatch.setattr("lithe.transports.openai_chat.chat_completion", ...)`，传输层必须在调用时通过本模块的全局名查找它，否则打桩失效 |
| 模块 `lithe.transports.anthropic` 及其 `_parse_anthropic` | 测试 | `transports/__init__.py` 还重新导出了一批私有名（`_messages_to_anthropic`、`_tools_to_anthropic` 等），都要保留 |
| `lithe.transports.__init__` 里的全部重新导出 | 外部未知 | 该模块文档写明 0.1.9 之前的所有名字至今可导入 |
| `lithe.wire.bearer_headers` | `lithe/__init__.py:54` | |
| `lithe.bundles.providers` 的 `PRESETS`、`apply_preset`、`get_preset`、`known_providers` | lithe-cli 共 9 处导入 | 函数签名不变 |
| `AgentContext.extra["conversation_id"]` | `bundles/host.py:364` | 新增的 `session_id` 沿用同一惯例 |

---

## 6. 设计

### 6.1 三层结构

```
lithe/transports/
├── base.py                 LLMTransport 协议、TransportResult、norm_usage、_merge_extra（不变）
├── __init__.py             兼容面 + make_transport 注册表（扩展，不删）
├── openai_chat.py          HTTP 客户端函数（留在原处，见第 5 节）+ 通用兜底前端
├── openai_responses.py     OpenAI 官方前端
├── anthropic.py            Anthropic 官方前端
├── codecs/                 新增：纯函数，按协议官方规格写，不含厂商知识
│   ├── chat_completions.py
│   ├── responses.py
│   └── messages.py
└── vendors/                新增：每个厂商一个文件，自成一体
    ├── __init__.py         注册表：厂商名 → 前端类
    ├── deepseek.py
    ├── dashscope.py
    ├── zai.py
    ├── openrouter.py
    ├── opencode.py
    └── ...
```

为什么前端文件不全部搬进 `vendors/`：现有的三个模块路径有外部依赖和测试打桩（第 5 节），第一批不做物理搬迁，只做逻辑拆分。它们本身就是三个前端：`openai_chat.py` 是通用兜底前端，`openai_responses.py` 是 OpenAI 官方前端，`anthropic.py` 是 Anthropic 官方前端。新增的厂商才放进 `vendors/`。

### 6.2 职责边界怎么划

判断标准是**规则的出处**：

- 规则来自**协议官方规格**的，放共享编解码器。例如 SSE 分帧、工具调用碎片按 `index` 拼接、`prompt_tokens` 等用量字段名、Messages 协议的内容块结构。
- 规则来自**某一家厂商文档**的，放该厂商文件。例如 DeepSeek 的推理回传、百炼的 `enable_thinking`、OpenAI 的 `max_completion_tokens`。

编解码器有一条硬规则：**只接收数据，不接收策略**。函数签名里不允许出现"是否回传""用哪种写法"这类开关。一旦发现需要加开关，说明那是厂商知识，应当搬进厂商文件。编解码器的函数都是纯函数：字典进、字典出，不做 I/O，不读配置。

厂商文件可以调用编解码函数和 `wire` 里的辅助函数，但这是普通的函数调用，不是继承。不允许"继承通用传输层再覆盖某个方法"的写法，因为基类一变，子类就受影响，LangChain 的五千行基类就是这么来的。

### 6.3 厂商前端长什么样

每个前端实现现有的 `LLMTransport` 协议（`complete` 和可选的 `complete_stream`），内部按五件事组织：

| 职责 | 说明 |
| --- | --- |
| 端点与认证 | 地址怎么拼，用哪个认证头，固定请求头 |
| 请求体 | 调用编解码器得到标准请求体，再叠上本厂商的字段 |
| 出站消息编码 | 本厂商对助手消息、工具结果的特殊要求 |
| 响应解码 | 调用编解码器，再补本厂商的推理字段 |
| 自家模型规则 | 本厂商的模型级差异，写在文件内的小表里 |

下面是结构示意，用来说明意图，不是最终代码：

```python
# lithe/transports/vendors/deepseek.py （示意）
"""DeepSeek 官方端点前端。差异全部在本文件内，不 import 其他厂商文件。"""

class DeepSeekTransport:
    def __init__(self) -> None: ...

    def _headers(self, api_key, extra, session_id): ...

    def _body(self, model, messages, tools, tool_choice, max_tokens,
              temperature, reasoning_effort, extra_body): ...

    def _outbound(self, messages) -> list[dict]:
        # 回传历史 reasoning_content；缺的补空串
        ...

    async def complete(self, client, *, base_url, api_key, model, messages, ...): ...
    async def complete_stream(self, client, *, ...): ...
```

### 6.4 中间表示：给推理项加来源标记

这是唯一需要动中间表示的地方。

现在内核把所有推理都存成同一种 `{"type": "reasoning", "thinking": 文本}` 项。chat 传输层的 `_chat_reasoning_items`（`openai_chat.py:337`）从四个来源生成它：`reasoning_content` 字段、`reasoning` 字段、正文里剥出来的 `<think>` 块、`reasoning_details`（只有一段占位提示）。前端要决定能不能回传，必须知道来源。

改动：chat 形状的推理项增加一个 `source` 键，取值 `reasoning_content`、`reasoning`、`think_tag`、`reasoning_details`。没有 `source` 键的旧数据一律视为仅用于显示，不能回传。这样已存储的历史记录不需要迁移。

Responses 协议的推理项是原样的 `type: "reasoning"` 项（带 `id` 和 `encrypted_content`），Messages 协议是 `thinking` 块（带 `signature`），两者本身就能按形状区分，不需要标记。

一条相关原则：**看不懂的字段原样保留**。例如 OpenRouter 的 `reasoning_details` 现在只留了一段占位文字，原始结构被丢掉了。以后写 `openrouter.py` 时应把原始结构留在推理项里，供回传使用。

### 6.5 会话标识

- `LLMConfig` 新增 `session_id: str | None`，默认 `None`。它是一个中性的值，内核不知道它会被放到哪里。
- `AgentRuntime.run` 开始时，若 `cfg.session_id` 为 `None`，用 `ctx.run_id` 填充。这样单次运行的宿主不做任何适配也有稳定值；一次运行内的多步工具调用共用同一个值。
- 宿主要用跨运行的稳定标识时，把它放进 `AgentContext.extra["session_id"]`；`AgentHost.run` 在构造运行时（`bundles/host.py:404`）用它生成一份本次运行生效的配置。这和现有的 `extra["conversation_id"]` 是同一个惯例。
- 子代理通过 `_llm_for` 的 `dataclasses.replace`（`bundles/subagents.py:240`）自动继承。
- 只有前端决定了请求头名；没有会话要求的厂商什么都不发。
- 标识建议用随机 UUID，不要用业务 ID（整数 ID 跨机器会重复，而且没必要把论文 ID 告诉第三方端点）。

### 6.6 预设表

预设变薄，每条只剩"默认地址 + 前端名 + 文档方言"。例如 `deepseek` 指向前端 `deepseek`，`qwen` 指向 `dashscope`。`apply_preset` 里往 `extra_body["thinking"]` 塞对象的做法随之删除，Anthropic 的模型规则迁入 `anthropic.py` 自己的表。`apply_preset`、`get_preset`、`known_providers` 的签名不变。

自定义路由的用法：`LLMConfig(transport="dashscope", base_url=路由地址, api_key=路由密钥, model=...)`。一个路由挂多种上游时，建多个配置，地址相同、前端不同。

### 6.7 试探降级的归属

只保留在两个地方：

- `openai_chat.py` 的通用兜底前端，服务于不写厂商名的自定义端点。
- `anthropic.py`，因为 Anthropic 协议经常经过 Bedrock、Vertex 这类中转。

其他厂商文件没有任何试探：差异是照文档写明的，不需要先吃一个 400 再猜。

### 6.8 防止交叉影响的两条规则

1. **厂商文件之间永不互相 import。** 建议加一条单元测试扫描 `vendors/` 下的 import，违反即失败。
2. **共享层永不出现厂商名。** `codecs/` 和 `wire.py` 里出现任何一家厂商的名字就是放错了地方，同样可以用测试守住。

---

## 7. 接口变更

### 7.1 `LLMConfig`

| 字段 | 变更 | 默认行为 |
| --- | --- | --- |
| `session_id` | 新增 | `None`，运行时用 `run_id` 填充 |
| `transport` | 取值扩展 | 原来的三个值不变，新增各厂商名 |

### 7.2 `make_transport`

注册表在现有三项之上增加厂商名。未知名称仍然抛 `ValueError` 并列出可选项。

### 7.3 自定义端点的选择方式

| 场景 | 写法 |
| --- | --- |
| 直连某厂商 | `apply_preset("deepseek", model=..., api_key=...)` |
| 路由转发某一家 | `LLMConfig(transport="dashscope", base_url=..., api_key=..., model=...)` |
| 完全未知的端点 | `transport="chat"`，走兜底前端和试探 |

### 7.4 `LLMTransport` 协议与兼容垫片

前端需要拿到 `session_id`，所以协议的 `complete` 和 `complete_stream` 增加一个可选关键字参数 `session_id: str | None = None`。

这会影响自己实现了协议的宿主：运行时传入新参数时，旧实现会报 `TypeError`。处理办法是在 `make_transport` 里加一层垫片：当传入的是自定义传输层实例时，检查它的签名，不接受该参数就在调用时去掉。这样旧宿主不用改代码。

### 7.5 内核版本

建议这批工作落在 `0.3.0`：有新功能（厂商前端、会话标识），有接口扩展（协议新参数），没有破坏性变更。

---

## 8. 现有模块的拆分映射

供第一批重构使用。"前端"一列指留在原模块里的部分。

### 8.1 `transports/openai_chat.py`（611 行）

| 函数或类 | 行 | 去向 |
| --- | --- | --- |
| `chat_completion`、`iter_chat_completion` | 62、150 | **留在原模块**，是 HTTP 客户端函数且有外部打桩 |
| `iter_chat_completion` 里的流式组装（工具碎片拼接、推理片段累计、`[DONE]` 判定） | 213 至 318 | 抽成纯函数放进 `codecs/chat_completions.py`，由 `iter_chat_completion` 调用 |
| `strip_think` | 53 | 定义移到编解码器，原模块重新导出 |
| `_chat_reasoning_items` | 337 | 移到编解码器，并加上 `source` 标记；原模块保留同名别名 |
| `_chat_outbound` | 385 | 留在兜底前端。它代表的是"未知端点的保守做法" |
| `_names_max_completion_tokens`、`_rename_max_tokens` | 408、418 | 留在兜底前端（试探逻辑） |
| `ChatCompletionsTransport._payload_extra`、`_to_result` | 444、466 | `_to_result` 的主体移到编解码器；`_payload_extra` 留在前端 |
| `ChatCompletionsTransport.complete` / `complete_stream` | 489、559 | 留在原模块，它就是兜底前端 |

### 8.2 `transports/openai_responses.py`（750 行）

| 函数或类 | 行 | 去向 |
| --- | --- | --- |
| `_content_blocks`、`_messages_to_input`、`_convert_tools`、`_convert_tool_choice`、`_parse_output` | 44、94、217、239、254 | 移到 `codecs/responses.py`，原模块重新导出 |
| `_post_responses` | 316 | 留在前端 |
| `ResponsesTransport`（含 `include` 处理和降级） | 373 | 留在前端 |

### 8.3 `transports/anthropic.py`（1087 行）

| 函数或类 | 行 | 去向 |
| --- | --- | --- |
| `_image_source`、`_user_blocks`、`_tool_input`、`_messages_to_anthropic`、`_tools_to_anthropic`、`_tool_choice_to_anthropic`、`_blocks_to_result`、`_parse_anthropic` | 169 至 454 | 移到 `codecs/messages.py`，原模块重新导出 |
| `anthropic_headers` | 152 | 留在前端 |
| `_post_messages` | 462 | 留在前端 |
| `_Degradation`、五个记忆集合、`_DOWNGRADE_LABEL` | 99 至 120、516 | 留在前端 |
| `MessagesTransport`（思考预算、自适应模式、缓存断点、采样参数处理） | 549 | 留在前端 |

第一批只做"抽纯函数、原处重新导出"，不改任何行为。

---

## 9. 分批计划

每批独立可发版。每批开始前跑一遍完整检查，建立基线。

内核的检查命令（与 CI 一致，见 `.github/workflows/ci.yml`）：

```
ruff check .
mypy
python -m pytest -q
python examples/minimal_host.py
```

### 第 1 批：拆出编解码器（纯重构）

**内容**：按第 8 节把纯函数抽到 `codecs/`，原模块重新导出。新建 `vendors/` 包和注册表，暂不放入厂商。建立第 10.2 节的两条守护测试。

**验收**：以上四条命令全部通过；测试数量与拆分前相同；`lithe/README.md` 的架构表补充 `codecs` 和 `vendors` 两行。

**风险**：低。最需要小心的是测试打桩路径（第 5 节）。

### 第 2 批：推理项的来源标记

**内容**：`_chat_reasoning_items` 生成的项带上 `source`。`_chat_outbound` 的行为不变。

**验收**：新增单测覆盖四种来源；`tests/test_chat_reasoning.py` 全部通过；存储往返测试确认 `source` 键能持久化并读回。

**实施前先确认**：`memory.py` 里的 `_parse_reasoning` 是否保留项上的额外键。如果它会过滤未知键，需要一并修改。

### 第 3 批：`session_id` 与协议参数

**内容**：`LLMConfig.session_id`；`AgentRuntime.run` 用 `run_id` 兜底；`AgentHost.run` 读取 `extra["session_id"]`；协议新增 `session_id` 参数；`make_transport` 的兼容垫片。此时还没有前端使用它，线上的请求不变。

**验收**：新增单测覆盖三种取值来源（宿主给出、`run_id` 兜底、自定义传输层不接受该参数时不报错）；线上的请求体和请求头与第 1 批基线逐字节相同。

### 第 4 批：`deepseek.py` 和 `dashscope.py`

**内容**：两个真实差异最大的前端。先完成第 11 节的在线核对，再写代码。

**验收**：每个前端有用录制样本写的行为测试；一致性测试集（第 10.3 节）对两者都通过；在线核对脚本的输出记录在案。

**发版门槛**：必须用真实密钥各跑一次带工具的多轮循环。

### 第 5 批：`opencode.py`

**内容**：会话头 `x-opencode-session`；按协议选择端点路径；认证方式。

**验收**：在线核对两个协议路径各一次；一致性测试通过。

**发版门槛**：需要 OpenCode 密钥。

### 第 6 批：其余厂商与预设收口

**内容**：`zai.py`、`openrouter.py`、`moonshot.py` 作为薄前端；预设表改为指向前端名；删除 `apply_preset` 里的 `thinking` 变通写法；Anthropic 的三张表迁入 `anthropic.py`。

**验收**：`tests/test_providers_bundle.py` 全部通过；`PRESETS` 的每个条目都能通过 `make_transport` 解析。

### 第 7 批：lithe-cli 配套

**内容**：新建会话时在 `meta` 里存一个随机 UUID，运行时放进 `extra["session_id"]`；`build_llm` 透传；确认档案里的 `transport` 字段接受厂商名；`models_request`（`lithe_cli/profiles.py:547`）按前端的认证方式取模型列表。

**验收**：lithe-cli 现有测试全部通过；旧配置文件不改也能正常工作。

**注意**：lithe-cli 的虚拟环境里装的是内核的副本（`.venv/Lib/site-packages/lithe`），内核改动后要重新安装，否则 CLI 测试跑的还是旧内核。

---

## 10. 测试策略

### 10.1 现有测试

内核共 41 个测试文件，与本次直接相关的：

| 文件 | 行数 | 覆盖 |
| --- | --- | --- |
| `tests/test_transports_chat.py` | 563 | chat 传输层，含 SSE 流式 |
| `tests/test_transports_responses.py` | 795 | Responses 传输层 |
| `tests/test_transports_anthropic.py` | 888 | Anthropic 传输层，含降级阶梯 |
| `tests/test_transports_base.py` | 177 | 统一结果形状、用量归一 |
| `tests/test_chat_reasoning.py` | 165 | chat 的推理项 |
| `tests/test_providers_bundle.py` | 123 | 预设表 |

这些是第 1 批重构的保护网，不得为了让重构通过而修改断言。

### 10.2 结构守护测试

两条，放在一个新文件里：

- 扫描 `lithe/transports/vendors/` 下每个文件的 import，禁止引用同目录的其他厂商文件。
- 扫描 `lithe/transports/codecs/` 和 `lithe/wire.py` 的源码，禁止出现任何厂商名。厂商名清单从预设表和前端注册表读取，新增厂商时不用改测试。

### 10.3 一致性测试集

这是这个结构最大的好处，类比 GCC 用同一套测试集检验所有语言的前端。做法：写一组参数化的行为测试，对注册表里的每个前端各跑一遍，覆盖：

1. 一次不带工具的调用，内容正确返回。
2. 一轮带工具的循环，请求里的消息序列形状正确。
3. 流式调用，增量文本和最终结果一致。
4. 用量归一后的字段齐全。
5. 推理项被正确提取，并按该前端的规则回传。
6. 中途取消时关闭流。

每个前端提供自己的录制样本（请求体、响应体、SSE 片段），用 `httpx.MockTransport` 注入，全程离线。新增一个厂商就是新增一个文件加一组样本。

### 10.4 在线核对脚本

放在 `examples/` 下，从环境变量读密钥，对真实端点逐条核对第 11 节的事项。只手动运行，不进 CI。现有的 `examples/live_host.py` 是同类先例（没有默认端点，不会意外花费）。

---

## 11. 需要在线核对的事项

以下内容来自文档或他人报告，**没有用真实端点验证过**。写进厂商文件并发版之前必须逐条核对。

| 编号 | 事项 | 核对方法 |
| --- | --- | --- |
| V1 | DeepSeek 官方：带 `tools` 时不回传 `reasoning_content` 是否确实 400 | 用 `deepseek-flash` 跑一次两步工具循环，先故意不回传 |
| V2 | DeepSeek 官方：模型偶尔返回没有推理的工具调用轮，此时是否需要补空串 | 长会话抓包统计；或构造一条缺推理的助手消息直接请求 |
| V3 | DeepSeek 官方：开启思考的写法是否为 `thinking.type` 加顶层 `reasoning_effort` | 各发一次请求 |
| V4 | 百炼：Qwen 不回传、Kimi 要回传的实际边界 | 两个模型各跑一次工具循环 |
| V5 | 百炼：`enable_thinking` 与 `tool_choice` 的限制 | 开启思考时发 `tool_choice: "required"` 看是否报错 |
| V6 | OpenCode：chat 路径是否接受顶层 `reasoning_effort` | 发一次请求 |
| V7 | OpenCode：Messages 路径是否也接受 `x-api-key`，还是只接受 Bearer | 各发一次 |
| V8 | OpenCode：不带会话头与带会话头的缓存命中差异 | 对比两种情况的 `usage` |
| V9 | 智谱：GLM 思考模型是否要求回传推理 | 跑一次工具循环 |
| V10 | OpenRouter：`reasoning_details` 是否需要原样回传 | 用 Claude 模型跑一次工具循环 |

---

## 12. 风险与对策

| 风险 | 影响 | 对策 |
| --- | --- | --- |
| 第 1 批重构触碰了测试打桩路径 | 测试失效，或更糟：打桩没生效但测试仍通过 | 重构前先确认 `test_transports_chat.py` 里打桩的用例在故意改坏实现时会失败 |
| 厂商文件的取值是会过期的知识 | 某次发版后某厂商 400 | 沿用"预设是默认值而非事实"的定位，宿主随时可以用 `transport="chat"` 退回兜底前端 |
| 协议级变更影响所有使用该编解码器的厂商 | 多个前端同时受影响 | 这与 GCC 中端改动的性质相同，无法避免；靠一致性测试集尽早发现 |
| 厂商文件数量持续增长 | 维护成本上升 | 这是主动选择的取舍；薄前端只有几十行 |
| 协议新增参数影响自定义传输层 | 旧宿主报 `TypeError` | `make_transport` 的兼容垫片（7.4 节），并用单测守住 |
| 感知调用（图像、文档）直接使用 `ChatCompletionsTransport` | 不经过运行时，拿不到 `run_id` 兜底 | 这两类是一次性调用，没有缓存收益，可接受；文档里写明 |
| 在线核对缺少密钥 | 对应厂商只能标"待验证" | 第 4、5 批的发版门槛；没有密钥就推迟对应批次 |

---

## 13. 实施注意事项

1. **先建基线。** 第 1 批开始前，在干净的检出上跑一遍四条检查命令，记下通过的测试数。之后每批对照。
2. **不要修改现有断言来让重构通过。** 第 1 批和第 2 批的行为应当完全不变，测试失败说明重构错了。
3. **`chat_completion` 必须留在 `lithe.transports.openai_chat` 模块里**，并且传输层要通过本模块的全局名调用它。
4. **mypy 只检查 `lithe` 包**（`pyproject.toml` 的 `files = ["lithe"]`），新文件自动纳入；测试目录不做类型检查。
5. **ruff 规则集**是 `E4, E7, E9, F, B, UP, ASYNC`，目标版本 `py310`，不要用 3.11 以后的语法。
6. **文档要同步改**：`lithe/README.md` 的架构表和传输层段落、`lithe/__init__.py` 的布局说明、`lithe/transports/__init__.py` 的模块说明、`CHANGELOG.md`。项目的 CHANGELOG 记录的是设计层面的变更及其原因，不是提交清单。
7. **lithe-cli 的虚拟环境**装的是内核副本，改完内核要重新安装。
8. **只提交、不发布**，除非明确要求。版本号和发版由维护者决定。

---

## 附录 A：各厂商已知差异

"依据"一列：文档表示来自官方文档；待验证表示只有间接信息。

| 厂商 | 协议 | 认证 | 会话头 | 推理强度写法 | 推理回传 | 依据 |
| --- | --- | --- | --- | --- | --- | --- |
| OpenAI 官方 | chat / responses | Bearer | 无 | 顶层 `reasoning_effort` | chat 不回传；responses 回传加密推理项 | 现有实现 |
| Anthropic 官方 | messages | `x-api-key` | 无 | 思考预算或自适应模式 | 回传 `thinking` 块及签名 | 现有实现 |
| DeepSeek 官方 | chat | Bearer | 无 | 顶层字段加 `thinking.type` | 带 `tools` 时必须回传 | 文档，写法待验证 |
| 百炼 | chat | Bearer | 无 | `enable_thinking` | Qwen 不回传，Kimi K3 回传 | 文档 |
| 智谱 | chat | Bearer | 无 | `thinking.type` | 未知 | 文档，回传待验证 |
| OpenRouter | chat | Bearer | 无 | `reasoning.effort` | `reasoning_details` 待验证 | 文档 |
| OpenCode | chat / responses / messages | Bearer | `x-opencode-session` | 待验证 | 未知 | 文档 |
| Moonshot | chat | Bearer | 无 | 未知 | 未知 | — |

另外两条与上表不同维度的差异：

- **免费模型的访问限制**：OpenCode 的免费模型只对 OpenCode 本身开放，其他客户端一律 403。
- **地址**：OpenCode 的按量付费根地址是 `https://opencode.ai/inference/openai/v1`，Go 订阅是 `https://opencode.ai/inference/go/openai/v1`。旧文章里的 `opencode.ai/zen/v1` 已过时。

## 附录 B：参考资料

**OpenCode**

- Console models 文档：https://opencode.ai/docs/console/models/
- Inference API（认证、端点、费用字段）：https://opencode.ai/docs/console/api/inference
- Harnesses（`x-opencode-session` 的要求）：https://opencode.ai/docs/console/harnesses
- Go（客户端应当如何标识自己）：https://opencode.ai/docs/console/go
- 模型目录接口：https://opencode.ai/inference/v1/models

**DeepSeek**

- Thinking Mode：https://api-docs.deepseek.com/guides/thinking_mode/
- 关于零推理工具调用轮的报告：https://github.com/deepseek-ai/deepseek-harness/discussions/7050

**百炼**

- 深度思考模型的用法：https://help.aliyun.com/zh/model-studio/deep-thinking
- 通义千问模型的多轮对话：https://help.aliyun.com/zh/model-studio/multi-round-conversation

**LangChain**

- `ChatOpenAI` 的适用范围声明：https://github.com/langchain-ai/langchain/blob/master/libs/partners/openai/langchain_openai/chat_models/base.py
- 跟踪 issue（"让通用类处理每个第三方的扩展不现实"）：https://github.com/langchain-ai/langchain/issues/34328
- 推理回传的修复 PR：https://github.com/langchain-ai/langchain/pull/37065
- 模型目录：https://github.com/langchain-ai/langchain/tree/master/libs/model-profiles

**pi**

- 兼容标志的定义：https://github.com/badlogic/pi-mono/blob/master/packages/ai/src/providers/compat-schema.ts
- 请求选项（含 `sessionId`）：https://github.com/badlogic/pi-mono/blob/master/packages/ai/src/types.ts

**Kilo**

- 传输层包说明：https://github.com/Kilo-Org/kilocode/blob/master/packages/llm/README.md
- 厂商文件目录：https://github.com/Kilo-Org/kilocode/tree/master/packages/llm/src/providers
