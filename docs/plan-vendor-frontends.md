# 厂商前端化重构计划

| 项 | 内容 |
| --- | --- |
| 状态 | 第 1–3、5 批已完成并提交，未发版、未推送；第 4、6、7 批未开始。详见第 0 节（实施交接） |
| 适用范围 | `lithe` 内核包（`transports`、`bundles/providers.py`、`runtime/config.py`），以及 `lithe-cli` 的少量配套改动 |
| 基线版本 | `lithe 0.2.3`、`lithe-cli 0.4.3` |
| 一句话 | 把厂商差异从通用传输层的条件分支里搬出来，改成"每个厂商一个自成一体、直接走 httpx 的前端"，结构类比 GCC：前端按语言各写各的，中间表示和中端共用 |

本计划给实施对话使用。请按第 6 节的批次顺序做，每批满足验收标准后再进入下一批。第 5 节列出的公开面必须保持不变。第 9 节是需要真实密钥才能确认的事项，没有验证过的内容不得写进厂商文件并发版。

---

## 0. 实施交接（2026-12-09）

本节记录截至 2026-12-09 的实施状态，给下一次实施对话接手用。第 1–13 节和附录保持原样，与本节冲突时以本节为准。引言里的"第 6 节的批次顺序"指第 9 节，"第 9 节是需要真实密钥才能确认的事项"指第 11 节。

### 0.0 一分钟交接

- **代码在哪**：第 1–3 批在提交 `1277ec4`；第 5 批、本文档和其余改动在紧随其后的提交里。版本号仍是 0.2.3，没有发版，也没有推送到远端。
- **做完了什么**：传输层拆成"编解码器 + 前端 + 线路"三层，现有宿主线上的请求与 0.2.3 逐字节相同；第一家厂商前端 OpenCode Go 入库，发版门槛已过。
- **下一步从哪开始**：0.7 节。不等维护者的决定也能推进的只有第 4 批，前提是拿到 DeepSeek 官方或百炼的密钥。
- **入口**：在线核对、发版门槛、重录样本都在 `examples/verify_vendors.py`；离线一致性测试在 `tests/_conformance.py`；加下一家厂商照 0.9 节做。

### 0.1 状态一览

| 批次 | 状态 | 依据 |
| --- | --- | --- |
| 第 1 批：拆出编解码器 | 完成，已提交 | 四条检查通过；原有 852 个用例一个未改，加 2 条守护测试 |
| 第 2 批：推理项来源标记 | 完成，已提交 | 新增 4 个用例（四种来源、流式占位标记、存储往返） |
| 第 3 批：`session_id` | 完成，已提交 | 新增 21 个用例；三种内置协议的请求（方法、地址、请求头、请求体）与 0.2.3 的录制完全一致。2026-12-09 从 v0.2.3 的标签重新导出录了一遍，仍逐字节一致 |
| 第 5 批：`opencode_go.py` | **完成，已提交**，发版门槛已过 | 0.4 节的七项都已关闭；一致性测试 63 条、前端单元测试 39 条全过；在线核对 57 项全过，见 0.5 |
| 第 4、6、7 批 | 未开始 | 第 4 批缺 DeepSeek 官方和百炼的密钥；第 6 批依赖第 4 批；第 7 批依赖第 6 批 |

第 5 批先于第 4 批做，是因为实施中只拿到了 OpenCode 的密钥。

| 提交 | 内容 | 单独跑四条检查 |
| --- | --- | --- |
| `1277ec4` | 第 1–3 批：编解码器、注册表、来源标记、`session_id`、线上指纹 | 通过。`pytest` 877 通过、0 失败、2 跳过 |
| 其后一次提交（本文档所在） | 第 5 批：OpenCode Go 前端、一致性测试、核对脚本、本文档 | 通过。`pytest` 980 通过、0 失败、2 跳过 |

两次提交都单独导出跑过 `ruff check .`、`mypy`、`python -m pytest -q`、`python examples/minimal_host.py`。对照基线：干净的 0.2.3 是 850 通过、2 跳过。第 1–3 批之间在同一批文件里交织，实施时没有按批留存快照，所以合为一次提交。

### 0.2 实施中做出的决定

以下是偏离或细化原计划的地方。前几条的缘由也写在了 `CHANGELOG.md` 的 Unreleased 一节里。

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

**第 11 节的状态**：V6、V7、V8 已核对。V1–V5、V9、V10 没有密钥，未核对；0.6 节有它们在 LiteLLM 里的做法，可以当作待核对的假设。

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

**等维护者决定**：

1. 是否采纳上面的参考方式，并据此缩减第 4、6 批的范围，只为实际会配置的厂商做。
2. Go 订阅下的费用口径。网关的 `usage.cost` 是 0，所以内核现在对 Go 调用记账为 0，`max_cost` 不起作用。候选是网关的 `opencode.allowance`（实际从套餐扣的数），或 `list_cost`（价目表估算，LiteLLM 用的）。
3. 是否修 `anthropic.py` 的 `_finalize`，让自适应思考下也丢掉 `temperature`。在线核对到了 400，现有降级阶梯能恢复，但会多付一次 400。现有测试没有相反的断言。
4. OpenCode 上原生是 Messages 的模型（qwen、minimax）默认走 chat 由网关转换，还是另外提供指定原生路径的办法。现在可以用 `base_url` 钉住协议。

（原第 5 项"名字是否也带 Go、预设默认根地址是否改为 Go"已于 12-09 定下并实施，见 0.2 节。）

### 0.7 接手顺序

1. **可以马上做的**：0.6 节的四项决定。其中第 2 项（Go 的费用口径）会改到 `opencode_go.py` 的用量取法，最好在第 5 批发版前定。
2. **有密钥才能做的**：第 4 批，需要 `DEEPSEEK_API_KEY` 或 `DASHSCOPE_API_KEY`。两家各自独立，有一家的密钥就先做那一家，做法照 0.9 节。
3. **不必做的**：不必为每一家厂商都取密钥。只为实际会配置的厂商做；缺密钥的那家先不做，它的端点继续走 `transport="chat"` 的兜底前端。OpenCode 的密钥不能代替别家的密钥，它核对的是网关的行为，不是各家官方端点。
4. **第 6、7 批**按原计划，分别依赖第 4 批和第 6 批。
5. **发版**由维护者决定。按 7.5 节，这批工作落在 0.3.0。发版前记得重装 lithe-cli 虚拟环境里的内核副本。

### 0.8 环境与注意事项

- 仓库里的 `.venv` 是 Linux 布局，在这台 Windows 机器上不可用，用的是系统 Python 3.10.8。
- site-packages 里装着 lithe 的非可编辑副本（0.2.3）。测试必须在仓库根目录用 `python -m pytest` 跑，才能测到工作区的代码。
- 密钥只经进程环境变量注入，没有写进任何文件；`tests/samples_opencode_go.json` 只含响应体。12-08 和 12-09 提供密钥的对话记录里都留着 key，建议更换。
- 核对期间 Go 的三项额度始终显示 0%。
- 临时目录 `%TEMP%\kilo` 下有：12-08 的探测脚本和日志（`opencode-recon\`，已固化进 `examples/verify_vendors.py`，可以删）；装了 litellm 的虚拟环境（`litellm-venv\`，354 MB）；12-09 改动前的工作区备份（`lithe-backup-20261209\`）和 v0.2.3 的导出（`lithe-023-export\`）。它们都不持久，也不在仓库里；事实已记录在 0.5 和 0.6。
- PowerShell 5.1 的 `>` 重定向写出的是 UTF-16，重录指纹或样本时让 Python 自己写文件。
- 在线核对脚本的用法：`python examples/verify_vendors.py opencode_go` 跑全部；`--only gate` 只跑发版门槛；`--skip cache` 跳过 33.8k token 的缓存探测；`--record tests/samples_opencode_go.json` 重录样本。密钥取自 `OPENCODE_API_KEY`，根地址取自 `OPENCODE_ROOT`（默认 Go）。
- 做第 7 批之前记得：lithe-cli 的虚拟环境里装的是内核的副本，改完内核要重装。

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
