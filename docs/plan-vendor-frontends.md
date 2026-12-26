# 厂商前端化重构计划

| 项 | 内容 |
| --- | --- |
| 状态 | 第 1–5 批（含第 4 批的两家）随 v0.3.1 发布（`edb0025`）；第四家厂商前端 Moonshot 中国大陆（`moonshot_cn`）、12-10 的预设改向（模型条目、`LLMConfig.protocol`、感知调用改走平台前端）、Go 的 26 个条目、百炼的 86 个条目，以及 DeepSeek 与 Kimi 的 7 个条目（输入模态读官方文档），一并随 v0.4.0 提交、推送并在 GitHub 发布（标签 `v0.4.0`），由 GitHub Actions 发布到 PyPI；发版后 DeepSeek 与 Kimi 两组条目检查对着真端点跑过，全过，由此的一小批改动已提交（`f8a2493`，0.5 末尾）；lithe-cli 的配套改动已提交（`2f79137`）；内核的这些提交和 12-13 的 v0.4.1（提交 `e7b3cbf`，标签 `v0.4.1`，已推送，PyPI 上 2026-12-13 10:46 UTC 发布）一起推送了；lithe-cli 的 `2f79137` 连同第 7 批（`0dd4eaf`）随 lithe-cli v0.4.4（`128a9fa`，标签 `v0.4.4`，PyPI 上 2026-12-13 11:56 UTC 发布）一起推送、发布；v0.4.1 的两件事：内核发给模型端点的每个请求都带自己的 `User-Agent: lithe/<版本>`，第五家厂商前端 Kimi Code（`kimi_code_cn`，会员订阅的编程 API，读官方文档写成，没有向端点问过）；第 6 批的其余部分见 0.1，第 7 批 12-13 做完并随 lithe-cli v0.4.4 发布。详见第 0 节（实施交接）；12-14 的 v0.4.2（提交 `5014c6a`，标签 `v0.4.2`，PyPI 上 2026-12-14 13:56 UTC 发布；它的 CI 在 Linux 上红，是测试辅助函数的错，见 0.1 末尾）和只改测试的 v0.4.3（提交 `fda841f`，标签 `v0.4.3`，PyPI 上 2026-12-14 14:27 UTC 发布；CI 在 main 与标签上都过）：沙箱包按 paper 宿主的运行记录改的四处——`run_code` 的内联代码按脚本运行（traceback 带源码行）、`run_file` 带 `argv`、超时反馈（`long_runs=`）、两个工具的描述写明时限和工作目录；见 0.1 末尾、0.2 末尾、0.7 第 9 项 |
| 适用范围 | `lithe` 内核包（`transports`、`bundles/providers.py`、`runtime/config.py`），以及 `lithe-cli` 的少量配套改动 |
| 基线版本 | `lithe 0.2.3`、`lithe-cli 0.4.3` |
| 当前版本 | `lithe 0.4.9`（12-26：NanoGPT 的预设 `nanogpt`——条目读自公开目录和官方文档，同日用维护者的密钥经内核在线核对；以及两个过长的文件按接缝拆开，`lithe/bundles/providers.py` 改成包、`examples/verify_vendors.py` 改成入口脚本加 `examples/vendor_checks/`，只挪位置不改逻辑；上一版 0.4.8，`kimi_code_cn` 补上 K3.2 Flash 的条目；上一版 0.4.7，三轮合一；再往前 0.4.4，effort 表改成单层；0.4.3，只改了 0.4.2 里的两条测试）。`lithe-cli 0.4.4`（2026-12-13，与内核 0.4.1 配对：12-10 的配套改动和 12-13 的第 7 批都在里面；上一版 0.4.3），它的虚拟环境里 12-13 起装的是 PyPI 上的内核 0.4.1，见 0.8 |
| 一句话 | 把厂商差异从通用传输层的条件分支里搬出来，改成"每个厂商一个自成一体、直接走 httpx 的前端"，结构类比 GCC：前端按语言各写各的，中间表示和中端共用 |

本计划给实施对话使用。请按第 6 节的批次顺序做，每批满足验收标准后再进入下一批。第 5 节列出的公开面必须保持不变。第 9 节是需要真实密钥才能确认的事项，没有验证过的内容不得写进厂商文件并发版。

---

## 0. 实施交接（2026-12-09）

本节记录截至 2026-12-09 的实施状态，给下一次实施对话接手用。第 1–13 节和附录保持原样，与本节冲突时以本节为准。引言里的"第 6 节的批次顺序"指第 9 节，"第 9 节是需要真实密钥才能确认的事项"指第 11 节。

12-09 晚些时候的增补也记在本节里，凡带"DeepSeek"字样的条目都是：第二家厂商前端 DeepSeek 官方端点入库。凡带"百炼"或 `dashscope_beijing` 字样的条目来自同一天并行的另一个对话：第三家厂商前端，阿里云百炼在北京地域的 OpenAI 兼容端点。两个对话在同一个工作区里各写各的，合在一起的检查结果见 0.1。

12-09 下午的第三轮也记在本节里，凡带"Moonshot"或 `moonshot_cn` 字样的条目都是：第四家厂商前端，Moonshot 的 Kimi 开放平台在中国大陆的端点（`api.moonshot.cn`）。它原属第 6 批的三个薄前端之一（计划里写作 `moonshot.py`），因为先拿到了密钥而提前做。同一时段另有一个对话在发版后修订了本文档的第 0 节（那次修订也不在 v0.3.1 的提交里）；本轮的增补建立在它之上，两份改动都在工作区里。

12-10 的增补也记在本节里，凡带"预设改向"或 12-10 日期的条目都是：维护者定了预设的新方向——一个模型一条，聚合平台（OpenCode Go、OpenRouter、百炼）的模型也各写各的，custom 端点选中转平台或原生平台的预设。它与 6.6 节"预设变薄、Anthropic 的表迁走"相反，以本节为准（0.2 末尾有决定）。内核的改动在 `I:\Lithe\lithe` 的工作区里，lithe-cli 的配套改动在 `I:\Lithe\lithe-cli` 的工作区里，都未提交。上午没有做在线核对；下午维护者提供了 OpenCode 的密钥，在 Go 上逐个模型核对了一遍，条目按核对结果重写，见 0.5 末尾。中午过后又拿到百炼的密钥，百炼也逐个模型核对并写成了条目。

### 0.0 一分钟交接

- **代码在哪**：都已提交并推送。第 1–3 批在 `1277ec4`，第 5 批在 `055d927`；第 4 批的两家（DeepSeek 官方端点、百炼北京地域，都是 12-09 做的）连同版本号在 `edb0025`，也就是 v0.3.1：标签 `v0.3.1`，GitHub 发布页是 2026-12-09 11:17（+0800）。第四家（Moonshot 中国大陆，`moonshot_cn`，12-09 下午）连同 12-10 的预设改向（内核和 lithe-cli 两边）、四家预设的模型条目，12-10 晚随 v0.4.0 提交、推送并发布（标签 `v0.4.0`，PyPI 由 `publish.yml` 发布）；lithe-cli 的配套改动已提交（`2f79137`，合成一个提交；当时未推送、未发版，12-13 随 v0.4.4 推送、发布）。v0.4.0 的提交是 `3eaa734`，标签 `v0.4.0`，GitHub 发布页是 https://github.com/lzrhzhu/Lithe/releases/tag/v0.4.0 ，PyPI 上 2026-12-10 08:40 UTC 发布。发版后（12-10）DeepSeek、Kimi 两组条目检查对着真端点跑过（9 项、13 项全过），由此改了核对脚本的一处判定、两个预设的 notes 和对应测试，连同 `CHANGELOG` 的 Unreleased、本文档和交接文档，提交为 `f8a2493`。12-13 的 v0.4.1 是 `e7b3cbf`（标签 `v0.4.1`，已推送，`publish.yml` 发布到 PyPI 成功：2026-12-13 10:46 UTC，GitHub 发布页 https://github.com/lzrhzhu/Lithe/releases/tag/v0.4.1 ），连同它之前的提交一起推送了。12-13 发版后：lithe-cli 的第 7 批提交为 `0dd4eaf`，连同 `2f79137` 和发版提交 `128a9fa`（v0.4.4）一起推送、发布，见 0.1 的那一行和 0.7 第 6 项；内核的工作区里是记下它的文档改动（未提交）。12-14 的 v0.4.2 是 `5014c6a`（标签 `v0.4.2`，已推送，`publish.yml` 发布到 PyPI 成功：2026-12-14 13:56 UTC，GitHub 发布页 https://github.com/lzrhzhu/Lithe/releases/tag/v0.4.2 ；CI 在 Linux 上红，是测试的错），沙箱包的四处改动见 0.1 末尾的行、0.2 末尾、0.3 末尾；v0.4.3 只改测试，是 `fda841f`（标签 `v0.4.3`，已推送，`publish.yml` 发布到 PyPI 成功：2026-12-14 14:27 UTC，GitHub 发布页 https://github.com/lzrhzhu/Lithe/releases/tag/v0.4.3 ；CI 在 main 与标签上都过）。
- **做完了什么**：传输层拆成"编解码器 + 前端 + 线路"三层，现有宿主线上的请求与 0.2.3 逐字节相同；前三家厂商前端入库，发版门槛都已过：OpenCode Go；DeepSeek 官方端点（文档写明"带 `tools` 必须回传推理链"，第一家规则落在请求体里的厂商）；百炼北京地域（要不要回传推理链由模型决定：Kimi K3 读，Qwen 不读）。第四家 Moonshot 中国大陆（`moonshot_cn`）在 12-09 下午做完，在工作区里，发版门槛已过：回传的推理链每个模型都读、没有模型要求，所以前端只有一条端点级的规则，没有模型表。
- **下一步从哪开始**：0.7 节。第 1–5 批已经发布，接下来是第 6 批，其中 0.6 节的两项决定（`deepseek`、`qwen` 两个预设指向谁）各只有一行；第 6 批的另外两家薄前端（`zai`、`openrouter`）要先有密钥核对，`moonshot` 的已经在工作区里做完；工作区里这一轮（Moonshot 前端和本文档的修订）还没提交，提交与否等维护者定。做第 7 批之前，先把 lithe-cli 虚拟环境里的内核副本重装成 0.3.1。12-10 另有一轮预设改向（内核和 lithe-cli 两边）也在工作区里、未提交，接手时先看 0.2 末尾的决定和 0.7 第 6 项。12-10 晚另写了一份简短交接 `docs/handoff-2026-12-10.md`，接手先读它；其中记着一件没完成的事：维护者问 DeepSeek、Kimi 要不要做"如下的修改"，清单没有贴进来，要先向维护者要。（**12-10 晚已办**：维护者说不用找清单，照 OpenCode、百炼的做法直接做，图像和文档输入查官方文档就行；条目、检查、测试都写完了，见 0.1、0.2 末尾和 0.5 末尾。）（**12-10 深夜**：预设改向、Moonshot 前端和四家的条目随 v0.4.0 发布；lithe-cli 的配套改动仍在它自己的工作区里、未提交。下一步回到第 6 批的其余部分，见 0.7。）（**12-10，发版后**：DeepSeek、Kimi 的条目已在线核对，全过，见 0.5 末尾；这一小批改动已提交（`f8a2493`），lithe-cli 的配套改动也已提交（`2f79137`），都没有推送。）（**12-13**：两件新事随 v0.4.1：每个请求带 `User-Agent: lithe/<版本>`；第五家厂商前端 Kimi Code，读文档写成，没有向端点问过。提交 `e7b3cbf`，标签 `v0.4.1`，已推送、已发布。见 0.1、0.2 末尾、0.5 末尾、0.7 第 8 项。）（**12-13，发版后**：lithe-cli 配合内核 0.4.1 的事做完了——虚拟环境里的内核换成 0.4.1，第 7 批的两项，加 CLI 自己请求的名字；提交 `0dd4eaf`，连同 `2f79137` 随 lithe-cli v0.4.4（`128a9fa`）推送、发布。见 0.7 第 5、6 项。）（**12-14**：沙箱包的四处改动随 v0.4.2——`run_code` 的内联代码按脚本运行，traceback 带源码行；`run_file` 带 `argv`；超时的结果说明时限和下一步；两个工具的描述写明时限和工作目录。依据是 paper 宿主的运行记录。见 0.1 末尾、0.2 末尾、0.7 第 9 项；paper 自己还要改的几处记在 `docs/handoff-2026-12-10.md` 第 4 节。）
- **入口**：在线核对、发版门槛、重录样本都在 `examples/verify_vendors.py`；读 Go 的目录、看目录和预设的表差在哪在 `examples/opencode_catalog.py`；离线一致性测试在 `tests/_conformance.py`；加下一家厂商照 0.9 节做。

### 0.1 状态一览

| 批次 | 状态 | 依据 |
| --- | --- | --- |
| 第 1 批：拆出编解码器 | 完成，已提交 | 四条检查通过；原有 852 个用例一个未改，加 2 条守护测试 |
| 第 2 批：推理项来源标记 | 完成，已提交 | 新增 4 个用例（四种来源、流式占位标记、存储往返） |
| 第 3 批：`session_id` | 完成，已提交 | 新增 21 个用例；三种内置协议的请求（方法、地址、请求头、请求体）与 0.2.3 的录制完全一致。2026-12-09 从 v0.2.3 的标签重新导出录了一遍，仍逐字节一致 |
| 第 5 批：`opencode_go.py` | **完成，已提交**，发版门槛已过 | 0.4 节的七项都已关闭；一致性测试 63 条、前端单元测试 39 条全过；在线核对 57 项全过，见 0.5 |
| 第 4 批：`deepseek.py` | **完成，随 v0.3.1 发布**，发版门槛已过 | 在线核对先于代码：V1–V3 有了答案，见 0.5；一致性测试为它新增 11 条、前端单元测试 64 条全过；在线核对 80 项全过（两个模型），见 0.5 |
| 第 4 批：`dashscope.py` | **完成，随 v0.3.1 发布**，发版门槛已过。实际的名字是 `dashscope_beijing`，见 0.2 | 在线核对先于代码：V4、V5 有了答案，见 0.5；一致性测试为它新增 20 条（两条规则各一个样本包）、前端单元测试 105 条全过；在线核对 125 项全过，另有 5 项只记录不判定，见 0.5 |
| 第 6 批的一部分：`moonshot_cn.py` | **完成，随 v0.4.0 发布**，发版门槛已过 | 这一家原在计划的第 6 批（写作 `moonshot.py`），因为先拿到密钥而提前做。在线核对先于代码：没有模型要求回传、也没有模型拒绝回传，目录里的五个模型都计入输入 token，所以规则是端点级的，没有模型表。一致性测试为它新增 10 条（第十个包）、前端单元测试 94 条；在线核对 156 项（第一遍 149 项全过、7 项失败都在检查代码和限速处理里，改完之后的完整一遍见 0.5） |
| 预设的模型条目、`LLMConfig.protocol`、感知调用改走平台前端（12-10） | **完成，随 v0.4.0 发布**。下午在 Go 上逐个模型在线核对过 | 四条检查通过：`ruff check .`、`mypy`（49 个源文件）、`python examples/minimal_host.py`，`pytest` 1326 通过、0 失败、2 跳过（基线 1284，加 42 条）。线上指纹测试照过：三种内置协议的请求与录制一致。在线核对：`examples/verify_vendors.py opencode_go` 原有 57 项照过，新增 6 组检查 108 项全过，见 0.5 末尾。lithe-cli 的配套改动也过了它的检查，见 0.2 |
| 百炼的模型条目（12-10） | **完成，随 v0.4.0 发布**。账号目录里能应答 chat 的模型逐个在线核对过，条目 86 个 | 四条检查通过：`ruff check .`、`mypy`、`python examples/minimal_host.py`，`pytest` 1326 通过、0 失败、2 跳过。在线核对：`verify_vendors.py dashscope_beijing --only presets` 经内核逐条问过，168 项全过（第一遍 166 过、11 败，败的都在数据里，改完重跑）；原有检查抽跑了 12 项，全过。见 0.5 末尾 |
| DeepSeek、Kimi 的模型条目（12-10 晚） | **完成，随 v0.4.0 发布**。数值用 12-09 的实测，输入模态读官方文档；写的时候没有在线核对，发版后核对过，见下一行 | 四条检查通过：`ruff check .`、`mypy`（49 个源文件）、`python examples/minimal_host.py`，`pytest` 1332 通过、0 失败、2 跳过（加 6 条）。lithe-cli 对工作区内核 355 通过、1 跳过，`ruff`、`mypy` 也过。核对脚本的两组新检查（`deepseek`、`moonshot_cn` 各一组 `presets`）用替身端点离线干跑过五个场景；发版后对着真端点跑过，见下一行。见 0.2 末尾和 0.5 末尾 |
| DeepSeek、Kimi 条目的在线核对（12-10，发版后） | **完成，已提交（`f8a2493`，未推送）** | `verify_vendors.py deepseek --only presets --only catalog` 9 项全过；`moonshot_cn` 同一条 13 项全过（第一遍 12 过、1 败：`kimi-k2.6` 的 `off` 行，端点对空链计 1 个推理 token，改的是检查的判定，不是条目）。四条检查通过：`ruff check .`、`mypy`（49 个源文件）、`python examples/minimal_host.py`，`pytest` 1332 通过、0 失败、2 跳过；lithe-cli 提交前重跑，对工作区内核 355 通过、1 跳过，对它自带的 0.2.3 副本 353 通过、3 跳过，`ruff`、`mypy` 也过（`2f79137`）。见 0.2 末尾和 0.5 末尾 |
| User-Agent：内核发给模型端点的每个请求都带 `lithe/<版本>`（12-13） | **完成，随 v0.4.1 发布** | 此前只有 OpenCode Go 的前端带，其余请求发的是 httpx 自带的 `python-httpx/<版本>`（本地起服务器抓包确认过）。规则放在 `wire.name_request`，两个请求头构造函数都调它，所以三个协议前端（流式和非流式）、其余厂商前端、图像和文档的模型调用、`/files` 上传都带；OpenCode Go 不再自己加。宿主的话优先：`default_headers` 里有 `User-Agent`（大小写不限）就不动、不重复；宿主自己配过 `User-Agent` 的客户端也不动。线上指纹不受影响（它从来不含这个头）。维护者说这个头只是标识、不必在线核对：DeepSeek 的 `presets` 和 `gate` 9 项跑过全过，Moonshot 的 `presets` 8 项跑过全过，`gate` 没有跑完，没有再跑。`tests/test_user_agent.py` 和一致性测试的第 7 条守住它。见 0.2 末尾 |
| 第五家厂商前端：`kimi_code_cn.py`（12-13） | **完成，随 v0.4.1 发布；读官方文档写成，没有向端点问过任何一件事** | Kimi Code（会员订阅的编程 API，即 Coding Plan）在中国大陆的根地址 `https://api.kimi.com/coding/v1`，chat-completions。文档写明：开着思考时，工具循环里调用过工具的助手轮必须带 `reasoning_content`，否则 400——通用的 chat 兜底前端会剥掉推理链，跑不了工具循环，所以要有前端：回传内核回传范围内每个助手轮的链，没有链的轮补空串，请求带不带 `tools` 都回传。预设 `kimi_code_cn` 四个条目（12-24 起五个，加了 `k3.2-flash`，见 0.2 的 12-24 一行；`k3.1-pro`、`k3.1-pro-highspeed`、`kimi-for-coding`、`kimi-for-coding-highspeed`；`k3`、`k3-256k` 12-18 下线）。当时没有 Kimi Code 密钥，订阅的社区倡议也不允许脚本化的非交互调用，所以没有在线核对，核对脚本把它列在 `UNASKED` 下；第一次实际跑工具循环就是核对。四条检查通过：`ruff check .`、`mypy`（50 个源文件）、`python examples/minimal_host.py`，`pytest` 1525 通过、0 失败、2 跳过。见 0.2 末尾和 0.5 末尾 |
| 第 6 批的其余部分 | 未开始 | 第 6 批剩两家的薄前端（`zai`、`openrouter`，还要各自的密钥）和预设收口；`moonshot` 的部分已经以 `moonshot_cn` 的名字随 v0.4.0 发布。从哪开始见 0.7 |
| 第 7 批：lithe-cli 配套（12-13，发版后） | **完成，随 lithe-cli v0.4.4 发布**（`0dd4eaf`；发版提交 `128a9fa`，标签 `v0.4.4`，PyPI 上 2026-12-13 11:56 UTC 发布，GitHub 发布页 https://github.com/lzrhzhu/Lithe-cli/releases/tag/v0.4.4 ）。它并不依赖第 6 批剩下的两家，所以先做了 | 它虚拟环境里的内核换成 PyPI 上的 0.4.1；会话标识（`WorkbenchCore.wire_session_id`，经 `extra["session_id"]` 交给内核）；`models_request` 按实际前端认证、给只写 provider 的档案补地址，当前端点的列表请求带上 `default_headers`；CLI 自己的请求带 `User-Agent: lithe-cli/<版本>`；向导打印预设的 notes。对 0.4.1 是 366 通过、1 跳过，对 0.2.3 是 361 通过、6 跳过，`ruff`、`mypy`、`check_release.py --smoke-install` 都过；CI 在 main 与标签上各一遍都过；从 PyPI 干净装一遍是 `lithe-cli 0.4.4 (lithe 0.4.1)`。细节在 `docs/handoff-2026-12-10.md` 第 4 节 |
| 沙箱包：`run_code` 按脚本运行、`run_file` 带 `argv`、超时反馈、描述写明时限和工作目录（12-14） | **完成，随 v0.4.2 发布**。依据是 paper 宿主的运行记录：`run_code` 678 次、失败 69 次——超时 23；47 条失败的内联 traceback 里 34 条没有源码行；`run_file` 没有参数可传，同一个 IndexError 连续 7 次；34 次 `run_code` 里改用 `subprocess` 起脚本或命令。SyntaxError 和参数解析不了的都是 0 | 四条检查通过：`ruff check .`、`mypy`（50 个源文件）、`python examples/minimal_host.py`，`pytest` 1536 通过、0 失败、2 跳过（加 11 条）；本地 `scripts/check_release.py` 校验过 wheel 和 sdist。paper 的整套测试对工作区内核 786 通过，它的 `SandboxRunner` 在生产容器的 bwrap 里实测过（普通和内存上限 prelude 两条路径）。见 0.2 末尾和交接文档第 4 节 |
| 测试辅助函数 `_bind_of` 按绑定的目标找绑定（12-14，随 v0.4.3） | **完成，随 v0.4.3 发布**。v0.4.2 的 CI 在 main 与标签上都红，就是它：Linux 上宿主机的临时目录也是 `/tmp`，脚本的两个路径是同一个字符串，`argv.index` 先碰到绑定的源；代码无误，0.4.2 不撤回 | 四条检查通过，`pytest` 1536 通过、0 失败、2 跳过；在一台 Linux 上用 Python 3.12.3 跑过整套，同样 1536 通过 |
| traceback 的插入符断言同时认 3.11、3.13 的 `~~^^^`（12-14，随 v0.4.3） | **完成，随 v0.4.3 发布**。`6f343f6`（只带上一行的修正）的 CI 在 Linux 的 3.13 上红在这一条，没有打标签 | 同上；本机另在 3.10、3.11、3.13 上各跑过整套，都是 1536 通过 |
| effort 表改成单层：四档写全、每个条目一个 knob、off 三态（12-15） | **完成，随 v0.4.4 发布**。维护者定的方向（"不做多层的表，只做单层的表"） | 四条检查通过：`ruff check .`、`mypy`（50 个源文件）、`python examples/minimal_host.py`，`pytest` 1539 通过、0 失败、2 跳过（加 3 条）；lithe-cli 对工作区内核 366 通过、1 跳过，它的 `/reasoning off` 逻辑不用改。没有在线核对：`low/medium/high` 多数仍是内核的词原样发，核对脚本现在会把它们逐个问一遍。见 0.2 末尾 |
| 私有中转的预设（12-15） | **发过，已撤回**：随 v0.4.5 发到了 PyPI，v0.4.6 从内核里拿掉。维护者 12-16 指出：lithe 是公开发布的包，不该针对某个私有的路由端，也不该出现它的名字 | 先问后写，对着真中转逐项问过（约 150 个小请求），预设和为它写的核对在真端点上跑通（30 过、1 败，败的是上游额度）。但预设表只该收录公开的厂商，私有端点的名字、地址和模型表写进内核这一步本身就错了。见 0.2 末尾 |
| 撤回私有中转的预设，加 `register_preset`（12-16） | **完成，随 v0.4.6 发布**。维护者 12-16 让发 | 四条检查通过：`ruff check .`、`mypy`（50 个源文件）、`python examples/minimal_host.py`，`pytest` 1549 通过、0 失败、2 跳过（删 14 条、加 10 条）；`git grep -i` 在工作区里查不到那个名字。核对脚本的 `host_preset` 一节对着替身端点离线干跑过（30 个请求）。见 0.2 末尾和交接文档第 4 节 |
| effort 表补齐：按各平台文档把没表的模型补上（12-16） | **完成，未提交**。维护者 12-16 问档位表是不是只覆盖了实测过的那几个模型——是——并定为按官方文档补、不必有密钥 | 四条检查通过：`ruff check .`、`mypy`（50 个源文件）、`python examples/minimal_host.py`，`pytest` 1553 通过、0 失败、2 跳过（加 4 条）；lithe-cli 对工作区内核 393 通过、1 跳过（两条测试的夹具跟着数据改了，它的代码没动）。没有在线核对。见 0.2 末尾 |
| NanoGPT 的预设 `nanogpt`：Gemini 4 与 GPT-6（12-26） | **随 v0.4.9 发布**（12-26）。维护者 12-26 让加一个 NanoGPT 的 provider，收 Gemini 4 和 GPT-6 的模型，随后给了一把密钥让核对 | 没有厂商前端，走通用 chat 前端，传输层一行没动。条目读自 2026-12-26 的公开目录（`GET https://api.nano-gpt.com/api/v1/models?detailed=true`，不要密钥，596 个条目）和官方文档（docs.nano-gpt.com），同日用维护者的密钥经内核在线核对：20 个条目各一次 plain 请求都应答；Luna 的六档、Helium 的五档逐档应答，Luna 的 `none` 不带回推理，Helium 问 `none` 是 400 并列出支持的档位；Luna、Carbon 各跑通工具循环（非流式、流式）；流式不要 `Accept` 头，以 `[DONE]` 结束；`max_tokens` 128000 在 Luna 上被接受，Helium 上 32768 和 65536 都是 200；不带前缀的 ID 也应答。输出上限仍不写进条目。`examples/verify_vendors.py` 加了 `nanogpt` 一节（`catalog`、`facts`、`entries`、`rows`、`gate`），先用替身端点离线干跑过。四条检查通过：`ruff check .`、`mypy`（53 个源文件）、`python examples/minimal_host.py`，`pytest` 1808 通过、0 失败、2 跳过（加 3 条）；lithe-cli 对工作区内核 405 通过、1 跳过。密钥只经环境变量注入，没有写进任何文件；带密钥的请求共 57 次（50 次应答，6 次 402，1 次 400），估算合计约 0.05 美元。见 0.2 的 12-26 几行和交接文档 |
| 两个过长的文件按接缝拆开（12-26 晚） | **随 v0.4.9 发布**（12-26）。维护者 12-26 说经过这一轮修改有些文件太长，让重新拆 | 只拆了这一轮变长的两个，只挪位置、不改逻辑。`lithe/bundles/providers.py`（1749 行）改成包 `lithe/bundles/providers/`：`__init__.py` 519 行，`_effort.py`、`_tables.py`，每个平台一个模块（39–323 行）；`PRESETS` 的条目和顺序不变，原来能导入的名字都还能从包上导入。`examples/verify_vendors.py`（4675 行）改成 151 行的入口脚本，检查放进 `examples/vendor_checks/`（`common`、四家厂商各一个、`recorders`、`presets`、`cli`，最大的是 `moonshot_cn.py` 1140 行）；命令不变，测试照旧把入口脚本当模块加载。核对：与拆分前的副本比，`PRESETS` 相等、`apply_preset` 两边各问 2592 次答案相同、脚本上 168 个函数字节码相同；四条检查通过（`mypy` 65 个源文件），lithe-cli 对工作区内核 405 通过、1 跳过。见交接文档 12-26 更新（二） |

第 5 批先于第 4 批做，是因为实施中只拿到了 OpenCode 的密钥。第 4 批的 DeepSeek 部分在 12-09 做，密钥由维护者在对话里提供（当时要求先不提交，后随 v0.3.1 一起发布）；百炼的部分同一天由并行的另一个对话做，密钥同样由维护者提供。

| 提交 | 内容 | 单独跑四条检查 |
| --- | --- | --- |
| `1277ec4` | 第 1–3 批：编解码器、注册表、来源标记、`session_id`、线上指纹 | 通过。`pytest` 877 通过、0 失败、2 跳过 |
| `055d927` | 第 5 批：OpenCode Go 前端、一致性测试、核对脚本、本文档（第 0 节从这次提交起） | 通过。`pytest` 980 通过、0 失败、2 跳过 |
| `edb0025`（v0.3.1，12-09） | 第 4 批：DeepSeek 官方端点、百炼北京地域两个前端；版本号 0.3.1；`AgentContext` 的字段说明 | 通过。`pytest` 1180 通过、0 失败、2 跳过 |
| v0.4.0（12-10 晚，提交 `3eaa734`，标签 `v0.4.0`） | 预设改向（模型条目、`apply_preset` 四层合并、`effort_levels`）、`LLMConfig.protocol`、感知调用改走平台前端、文档块在三种协议上的翻译、第四家厂商前端 `moonshot_cn`、四家预设的条目（Go 26、百炼 86、DeepSeek 2、Kimi 5）、核对脚本的条目检查、README 的 Quickstart、`CHANGELOG` 与本文档；版本号 0.4.0 | 通过。`pytest` 1332 通过、0 失败、2 跳过；CI（3 种系统 × 4 个 Python 版本）在 main 和标签上各跑一遍都过；`publish.yml` 发布到 PyPI 成功（2026-12-10 08:40 UTC，wheel 296.0 KB、sdist 456.9 KB，带数字证明）；GitHub 发布页 https://github.com/lzrhzhu/Lithe/releases/tag/v0.4.0 |
| v0.4.1（12-13，提交 `e7b3cbf`，标签 `v0.4.1`） | 内核的名字上线路（`wire.name_request`）、第五家厂商前端 `kimi_code_cn` 与预设、一致性测试的第 7 条、`CHANGELOG` 与本文档；版本号 0.4.1。连同它之前的 `f8a2493`、`6e96cb0` 一起推送 | 通过。`pytest` 1525 通过、0 失败、2 跳过；本地 `scripts/check_release.py` 校验过 wheel 和 sdist；CI（3 种系统 × 4 个 Python 版本）在 main 和标签上各跑一遍都过；`publish.yml` 发布到 PyPI 成功（2026-12-13 10:46 UTC，wheel 311.9 KB、sdist 479.6 KB）；GitHub 发布页 https://github.com/lzrhzhu/Lithe/releases/tag/v0.4.1 |
| v0.4.2（12-14，提交 `5014c6a`，标签 `v0.4.2`） | 沙箱包的四处改动（`lithe/bundles/sandbox.py`）、`tests/test_sandbox_bundle.py`、README 的 `sandbox` 一行、`CHANGELOG` 与本文档；版本号 0.4.2 | 通过。`pytest` 1536 通过、0 失败、2 跳过；本地 `scripts/check_release.py` 校验过 wheel 和 sdist；`publish.yml` 发布到 PyPI 成功（2026-12-14 13:56 UTC，wheel 307.7 KB、sdist 475.6 KB）；**CI 在 main 与标签上都失败**——Linux 上三条新测试（`_bind_of` 在宿主机的临时目录也是 `/tmp` 时认错了绑定；代码无误）；GitHub 发布页 https://github.com/lzrhzhu/Lithe/releases/tag/v0.4.2 |
| v0.4.3（12-14，提交 `fda841f`，标签 `v0.4.3`） | 只改 `tests/test_sandbox_bundle.py` 的两条测试（`_bind_of` 按绑定的目标找绑定；插入符的断言认波浪线），`CHANGELOG` 新增 0.4.3 一节、版本号 0.4.3 与本文档；代码没有动。第一个这样的提交是 `6f343f6`（只带前一处），CI 在 Linux 的 3.13 上红在后一处，没有打标签 | 通过。`pytest` 1536 通过、0 失败、2 跳过（Windows 的 3.10、3.11、3.13 和 Linux 的 3.12 各一遍；标签等 main 上的 CI 全绿之后才推）；本地 `scripts/check_release.py` 校验过 wheel 和 sdist；CI（2 种系统 × 4 个 Python 版本）在 main 和标签上各跑一遍都过；`publish.yml` 发布到 PyPI 成功（2026-12-14 14:27 UTC，wheel 307.7 KB、sdist 475.9 KB）；GitHub 发布页 https://github.com/lzrhzhu/Lithe/releases/tag/v0.4.3 |
| v0.4.4（12-15，提交 `74f4410`，标签 `v0.4.4`） | effort 表改成单层（`lithe/bundles/providers.py`、`tests/test_providers_bundle.py` 与两个前端测试、`examples/verify_vendors.py`、`lithe/bundles/__init__.py`）、README 的 `providers` 一行与 Quickstart、`CHANGELOG` 的 0.4.4 一节、版本号 0.4.4、本文档与交接文档（连同 12-13 起未提交的 lithe-cli 第 7 批、v0.4.4 的记录） | 通过。`pytest` 1539 通过、0 失败、2 跳过；本地 `scripts/check_release.py` 校验过 wheel 和 sdist；CI（2 种系统 × 4 个 Python 版本）在 main 和标签上各跑一遍都过，标签等 main 上的 CI 全绿之后才推；`publish.yml` 发布到 PyPI 成功（2026-12-15 15:35 UTC，wheel 317.9 KB、sdist 492.7 KB）；GitHub 发布页 https://github.com/lzrhzhu/Lithe/releases/tag/v0.4.4 |
| v0.4.5（12-16，提交 `05d82bb`，标签 `v0.4.5`） | **已撤回（v0.4.6）**：一个私有中转的预设——它的地址和模型表进了公开的包——连同核对脚本里为它写的一节、为它写的测试、README 的 `providers` 一行、`CHANGELOG` 的一节、版本号 0.4.5 | 通过。`pytest` 1553 通过、0 失败、2 跳过；CI（2 种系统 × 4 个 Python 版本）在 main 和标签上各跑一遍都过；`publish.yml` 发布到 PyPI 成功（2026-12-16 00:38 UTC，wheel 320.5 KB、sdist 508.7 KB）；GitHub 发布页 https://github.com/lzrhzhu/Lithe/releases/tag/v0.4.5 。**这一版不该用**：PyPI 上的文件撤不回来，要维护者 yank 或删除 |
| v0.4.6（12-16，提交 `e8351db`，标签 `v0.4.6`） | 撤回私有中转的预设：内核、核对脚本、测试和文档里的全部字样拿掉，加通用的 `register_preset` 与核对脚本的 `host_preset` 一节，加一条守住内置表只指向公开厂商域名的测试；README 的 Quickstart 与 `providers` 一行、`CHANGELOG` 的 0.4.6 一节（0.4.5 一节改成撤回说明）、版本号 0.4.6、本文档与交接文档 | 通过。`pytest` 1549 通过、0 失败、2 跳过；本地 `scripts/check_release.py` 校验过 wheel 和 sdist；CI（2 种系统 × 4 个 Python 版本）在 main 和标签上各跑一遍都过，标签等 main 上的 CI 全绿之后才推；`publish.yml` 发布到 PyPI 成功（2026-12-16 01:17 UTC，wheel 318.9 KB、sdist 507.0 KB）；GitHub 发布页 https://github.com/lzrhzhu/Lithe/releases/tag/v0.4.6 ；从 PyPI 干净装一遍并扫过 wheel 与 sdist，没有文件提到那个私有端点 |
| v0.4.7（12-22，发版提交 `cd4fb70`，标签 `v0.4.7` 打在其上的 `a67d1dd`） | 三轮合一：档位表补齐；刹车与上下文（`max_steps=None`、`max_duration`、`RunStats.budget`、压缩发事件与 `summarizer`、嵌套参数校验）；内核其余的待办（调用后的中间件、模型调用前后的钩子、后台作业包、MCP 的 resources / prompts / OAuth、`ask_structured`、回退链、`SqliteRunStore`、带类型并带版本号的事件、回放评测）；许可证的 SPDX 写法。发版提交之上两个提交：`154be35` 修了创建子进程的途中被取消时 Python 3.11 起会永远卡住的问题（所有创建进程的地方改走 `command._spawn`），`a67d1dd` 把 `CHANGELOG` 的日期写成 12-22。README 的各行、`CHANGELOG` 的 0.4.7 一节、本文档与交接文档 | 通过。`pytest` 1805 通过、0 失败、2 跳过（推标签之前在 `a67d1dd` 的干净克隆上、原来那台机器的 Python 3.10 上重跑；另一台机器上 3.10、3.11、3.12、3.14 各一遍）；`ruff check .`、`mypy`（53 个源文件）、`python examples/minimal_host.py`；本地 `scripts/check_release.py` 校验过 wheel 和 sdist；CI（2 种系统 × 4 个 Python 版本）在 main（`a67d1dd`）和标签上各跑一遍都过，标签等 main 全绿之后才推；`publish.yml` 发布到 PyPI 成功（2026-12-22 07:49 UTC，wheel 388.7 KB、sdist 629.8 KB，`License-Expression: MIT`，元数据 2.4）；GitHub 发布页 https://github.com/lzrhzhu/Lithe/releases/tag/v0.4.7 （标题 `lithe 0.4.7`，正文是 CHANGELOG 的这一节）；从 PyPI 干净装到临时环境冒烟（运行时一次工具往返、`JsonlRunStore`、`SqliteRunStore`）；lithe-cli 对 PyPI 的 0.4.7 是 396 通过、1 跳过 |
| v0.4.8（12-24，发版提交 `a962c94`，标签 `v0.4.8` 打在其上） | `kimi_code_cn` 补上 `k3.2-flash` 的条目（`lithe/bundles/providers.py` 的两张表和预设的 notes、`lithe/transports/vendors/kimi_code_cn.py` 的文件说明、`tests/test_frontends_kimi_code_cn.py` 的条目测试和上线测试，没有新增测试）、README 的 `providers` 一行、`CHANGELOG` 的 0.4.8 一节、版本号 0.4.8、本文档与交接文档 | 通过。`pytest` 1805 通过、0 失败、2 跳过（推标签之前在 `a962c94` 的干净本地克隆上、这台机器的 Python 3.10 上重跑；同一份源码在 3.11.9 上也是 1805 通过、2 跳过）；`ruff check .`、`mypy`（53 个源文件）、`python examples/minimal_host.py`；本地 `scripts/check_release.py` 校验过 wheel 和 sdist；CI（2 种系统 × 4 个 Python 版本）在 main（`a962c94`）和标签上各跑一遍都过，标签等 main 全绿之后才推；`publish.yml` 发布到 PyPI 成功（2026-12-24 03:48 UTC，wheel 389.1 KB、sdist 631.4 KB，`License-Expression: MIT`，元数据 2.4）；GitHub 发布页 https://github.com/lzrhzhu/Lithe/releases/tag/v0.4.8 （标题 `lithe 0.4.8`，正文是 CHANGELOG 的这一节）；从 PyPI 干净装到临时环境冒烟（`lithe 0.4.8`，`k3.2-flash` 条目的上下文、档位和 `off` 的报错都对）；lithe-cli 对这份源码 396 通过、1 跳过，对 PyPI 的 0.4.8 没有跑 |
| v0.4.9（12-26，发版提交 `de4e282`，标签 `v0.4.9` 打在其上） | NanoGPT 的预设 `nanogpt`（`lithe/bundles/providers/` 包里的 `_nanogpt.py`）、核对脚本的 `nanogpt` 一节（`examples/vendor_checks/presets.py`、`cli.py`）、两个过长的文件拆开（`lithe/bundles/providers.py` 改成包，`examples/verify_vendors.py` 改成入口脚本加 `examples/vendor_checks/`）、`tests/test_providers_bundle.py` 和 `tests/test_register_preset.py` 各加测试、README 的 Quickstart 和 `providers` 一行、`CHANGELOG` 的 0.4.9 一节、版本号 0.4.9、本文档与交接文档 | 通过。提交之前工作区里 3.10.8 和 3.11.9 各一遍：`ruff check .`、`mypy`（65 个源文件）、`python examples/minimal_host.py`，`pytest` 两边都是 1808 通过、0 失败、2 跳过（加 3 条）；推标签之前在 `de4e282` 的干净本地克隆上（这台机器的 Python 3.10）重跑四条检查，另跑 `scripts/check_release.py` 校验过 wheel 和 sdist；CI（2 种系统 × 4 个 Python 版本）在 main（`de4e282`，03:57–06:50 UTC）和标签上（08:02–10:51 UTC）各跑一遍都过，标签等 main 全绿之后才推；`publish.yml` 发布到 PyPI 成功（2026-12-26 15:08:36 UTC，wheel 404.7 KB；15:08:38 UTC，sdist 638.5 KB；`License-Expression: MIT`，元数据 2.4，带发布证明）；GitHub 发布页 https://github.com/lzrhzhu/Lithe/releases/tag/v0.4.9 （标题 `lithe 0.4.9`，正文是 CHANGELOG 的这一节）；发版后从 PyPI 干净装到临时环境冒烟（`lithe 0.4.9`，`httpx 0.29.0`：`nanogpt` 的条目、`off` 的报错、包的布局、两个 store、`minimal_host.py` 都对）；lithe-cli 对这份源码 405 通过、1 跳过，对 PyPI 的 0.4.9 没有跑 |

前两次提交都单独导出跑过 `ruff check .`、`mypy`、`python -m pytest -q`、`python examples/minimal_host.py`。v0.3.1 的提交没有单独导出：发版之后（12-09 下午）在 `edb0025` 的干净检出上又跑了一遍，四条全过，`pytest` 是 1180 通过、0 失败、2 跳过。对照基线：干净的 0.2.3 是 850 通过、2 跳过。第 1–3 批之间在同一批文件里交织，实施时没有按批留存快照，所以合为一次提交。

**DeepSeek 部分（发版前在工作区里）的四条检查**，12-09：`ruff check .`、`mypy`、`python examples/minimal_host.py` 通过；`pytest` 是 1054 通过、1 失败、2 跳过。那 1 条失败是 `test_every_registered_frontend_has_a_pack`，原因在并行对话：它把 `dashscope_beijing` 注册进了 `FRONTENDS`，样本包还没接进 `tests/_conformance.py`。只算 DeepSeek 的改动，是 980 → 1055 通过（单元测试 64 条，一致性测试 12 条）。合在一起的数见下一段。

**两个对话的改动合在一起的四条检查**（12-09，百炼那边在最后量的）：`ruff check .`、`mypy`、`python examples/minimal_host.py` 通过；`pytest` 是 1180 通过、0 失败、2 跳过。980 → 1055 是 DeepSeek，1055 → 1180 是百炼（单元测试 105 条，一致性测试 20 条）。上面那 1 条失败在百炼的样本包接进 `tests/_conformance.py` 之后消失。

**Moonshot 部分（未提交）的四条检查**，12-09 下午在工作区里跑：`ruff check .`、`mypy`（48 个源文件）、`python examples/minimal_host.py` 通过；`pytest` 是 1284 通过、0 失败、2 跳过。基线是 v0.3.1 的 1180：Moonshot 加了 94 条（`tests/test_frontends_moonshot_cn.py`）和 10 条一致性测试（第十个包 `moonshot_cn:chat`），合起来 1284。这一遍的工作区里还有另一个对话对本文档的修订，那个修订只动文档，不影响测试数。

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
| **百炼**的名字是 `dashscope_beijing`，不是计划里的 `dashscope` | 0.9 节的口径：名字说的是核对过的那个端点，不更宽。密钥按地域绑定：北京的密钥在新加坡地域的根地址上是 401；弗吉尼亚、东京没有核对，北京地域的业务空间专属域名（`{WorkspaceId}.cn-beijing.maas.aliyuncs.com`）也没有核对。模块、类名、注册表键、预设、样本文件、测试 id 都带 `beijing`。预设是新增的 `dashscope_beijing`；已有的 `qwen` 预设没动，改指向前端名是第 6 批的事。v0.3.1 就是以这个名字发布的，提交说明里写的也是 DashScope's Beijing region |
| **百炼**前端只有一条按模型定的规则：模型 id 以 `kimi-k3` 开头（`kimi-k3`、`kimi-k3.1-pro`）时，把 `replaying_turns` 给出的助手轮的链作为 `reasoning_content` 发回去；其余模型什么都不发 | 实测没有任何模型要求回传，也没有模型拒绝回传；读不读因模型而异：Kimi K3 把发回去的链计入输入 token，`qwen-plus` 丢弃它。百炼文档对 Qwen 的多轮对话写明只保留 `content`、不要带 `reasoning_content`，对百炼部署的 Kimi K3 建议完整回传。表外模型不编规则，沿用协议的保守做法。`kimi/kimi-k3`（月之暗面经百炼部署）在这个账号上没有开通，核对不了，所以表按前缀 `kimi-k3` 匹配，`kimi/` 开头的 id 不匹配 |
| **百炼**回传的链只取 `source` 为 `reasoning_content` 的推理项；没有链的轮不补空串，照常不带字段 | 只回传这家端点自己发出来的东西：`<think>` 块、加密明细的占位标记、没有标签的旧数据都不是。这一点与 DeepSeek 前端不同：那边端点要求字段必须在，所以补空串；这边没有要求，补了就是凭空造东西 |
| **百炼**回传与否不看请求里有没有 `tools`，只看内核的回传策略 | 实测端点在带工具的循环、不带工具的追问、新用户消息之前的轮里都接受回传的链。范围完全由 `LLMConfig.reasoning_replay` / `reasoning_scope` 决定：默认 `loop` 只回传当前循环，百炼文档建议的"多轮对话完整回传"对应 `conversation`，写进了预设的 notes |
| **百炼**前端不翻译 `reasoning_effort`，原样发送，也不替宿主加 `enable_thinking` | 实测读取这个字段的模型在 400 里各自列出取值（`qwen3.8-flash`、`kimi-k3` 是 `none` 到 `max`；`qwen4-max` 多一个 `off`；`deepseek-v4.1-flash` 多一个 `ultra`；`qwen3.5-27b` 没有 `max`；`glm-5.3` 只有 `low`、`high`、`max`），`qwen-plus`、`qwen-flash` 根本不读，什么值都是 200。内核对这个字段的约定就是原样透传，不认识的值由端点自己报。附录 A 里"推理强度写法是 `enable_thinking`"没有做成映射：哪些模型默认关、又不读这个字段，是一张会过期的表，而预设的约定是模型级开关留在 notes 里 |
| **百炼**前端自己拼请求体、自己做出站消息（从 `openai_chat._chat_outbound` 起步再往上加），不组合 `ChatCompletionsTransport`，也没有它的两次 400 试探 | 与 DeepSeek 同理：差异在出站消息里。`max_tokens` 和 `stream_options` 在这个端点上的回答都已知：前者是正确写法（`max_completion_tokens` 也是 200，却让开源模型的推理链混进了 `content`），后者只在流式请求上发。表外模型的请求与兜底前端的请求逐字节相同，有一条测试守着 |
| **百炼**样本包按规则录：一个 Qwen 模型（`strip`）加一个 Kimi K3（`replay`），各六条回复，请求上什么都不设 | 同一套一致性测试在一个包上断言"提取但不回传"，在另一个包上断言"提取并回传"。录制时要求每一对回复都带链：剥掉链的那条规则要有东西可剥。样本里没有拼接 |
| **百炼**的发版门槛：每条规则一个模型（`qwen3.8-flash`、`kimi-k3`），流式与非流式各一次，按摘要比对第二个请求带的链 | Kimi K3 的链与第一个回复给的一致，Qwen 的不带。样本和门槛都用模型自己的默认设置（都开着思考），不设 `reasoning_effort` |
| **Moonshot**的名字是 `moonshot_cn`，不是计划里的 `moonshot` | 0.9 节的口径。密钥按平台发放：这把中国大陆平台的密钥（`sk-ms-` 开头）在国际平台的根地址 `api.moonshot.ai` 上是 401 `invalid_authentication_error`。模块、类名、注册表键、预设、样本文件、测试 id 都带 `cn`。预设是新增的 `moonshot_cn`；已有的 `moonshot` 预设没动（仍是 `chat`），改指向前端名是第 6 批的事 |
| **Moonshot**前端只有一条规则，而且是端点级的，没有模型表：把 `replaying_turns` 给出的助手轮的链作为 `reasoning_content` 发回去；没有链的轮不补字段 | 实测目录里的五个模型（`kimi-k3`、`kimi-k3.1-pro`、`kimi-k2.6`、`kimi-k2.7-code`、`kimi-k2.7-code-highspeed`）完全一致：没有模型要求回传，也没有模型拒绝回传，发回去的链都计入输入 token。与百炼不同：那边模型之间不一致，所以写成表。不补空串与百炼同理：端点没有要求，补了就是凭空造东西；这一点与 DeepSeek 不同 |
| **Moonshot**回传与否不看请求里有没有 `tools` | 实测不带 `tools` 的追问里，发回去的链同样计入输入。范围完全由 `LLMConfig.reasoning_replay` / `reasoning_scope` 决定；官方的保留式思考（Preserved Thinking）要求多轮对话也原样回传，对应 `conversation`，写进了预设 notes。思考关闭时发回去的链不进上下文（prompt token 数相同），前端不为此做特例 |
| **Moonshot**回传的链只取 `source` 为 `reasoning_content` 的推理项 | 与 DeepSeek、百炼两个前端相同；厂商文件之间不互相 import，所以这段是各写各的 |
| **Moonshot**的输出上限写作 `max_completion_tokens`，不是内核惯用的 `max_tokens` | 端点文档把 `max_tokens` 标成弃用、指向 `max_completion_tokens`。两种写法实测都被遵守（设成 1 都是 `finish_reason=length`、正文为空），所以前端发文档现行的那一个。要改回去只是一行加测试 |
| **Moonshot**的 `temperature` 原样转发，不替宿主丢掉 | 实测 `temperature` 只接受 1.0（`kimi-k2.6` 关闭思考时是 0.6），`top_p` 只接受 0.95，`n` 只接受 1，两个 penalty 只接受 0，别的值是 400 `invalid temperature: only 1 is allowed for this model`。内核只在宿主设了 `temperature` 时才发它；宿主的话优先，端点的 400 原样到达（LiteLLM 的做法是悄悄丢掉，见 0.6）。写进了预设 notes：不要设置 |
| **Moonshot**前端不翻译 `reasoning_effort`，也不加 `thinking` | 实测 `low`、`high`、`max` 被接受；目录没列的取值（`minimal`、`medium`、乱填）也是 200 且照常思考，所以拼错的强度在哪儿都不会暴露。文档说 K3 系列不支持 `thinking` 参数，实测 `{"type": "disabled"}` 关闭思考、`{"type": "enabled"}` 开启。关闭思考的两个写法都写进了预设 notes |
| **Moonshot**前端不发 `session_id` | 提示缓存自动生效、按前缀分块（256 token 一块）；命中时有时无（见 0.5），但在命中过的那些次里，同一前缀换一个 `prompt_cache_key`、或者不带，都照样命中，所以这个字段分不开缓存，前端什么都不发。`prompt_cache_key` 和 `prompt_cache_options`（`ttl` 取 `5m`、`1h`）留给宿主经 `extra_body` 设 |
| **Moonshot**的检查按模型限速 | 这个账号每个模型每分钟只许 3 个请求（429 `rate_limit_reached_error`，带 `Retry-After`）。核对脚本里 Moonshot 一段的每个请求按模型排队，遇到点名限速的 429（或 `engine_overloaded_error`）等 30 秒再发；`MOONSHOT_RPM` 可以调高。完整跑一遍 150 多条检查、半小时上下 |
| **Moonshot**的检查把账号标识也划掉 | 限速的 429 正文里有组织、项目和密钥的名字。Moonshot 一段的 `red()` 把 `org-`、`proj-`、`ak-` 开头的标识都划掉；样本包里只有 200 的回复体，录完之后查过不含这些标识 |
| **Moonshot**的 K2 模型只问规则说到的事，而且只在目录还列着它们时问 | 文档说 K2 系列在 2026 年 12 月底下线。核对脚本先看目录，列了才问：回传的链是否计入；`kimi-k2.6` 的两个关闭思考的写法和关闭思考后的 `temperature`；`kimi-k2.7-code` 两个变体不接受任何一个关闭写法（400 `invalid thinking: only type=enabled is allowed for this model`）；三个模型的 `required` 和指定工具都是 400 |
| **Moonshot**的样本包和发版门槛都用模型的默认设置，不设 `reasoning_effort` | 与 DeepSeek 不同：默认强度（`max`）下，两个 K3 模型在工具调用轮上都带链（各问过四次以上），录制和门槛都不需要换强度 |
| **Moonshot**的检查把"端点自己才有的"事实分给两个模型问 | 地址与认证、目录、缓存、兜底对照问 `models[0]`；请求字段、输出上限的写法、用量问 `models[-1]`。两个通道的请求数接近，谁都不成为整轮的长板；用 `--model` 只指定一个模型时全都问它 |
| **预设改向（12-10）**：一个平台一条预设不变，但预设可以带一张 `models` 表，按模型 id 精确匹配，一个模型一条；聚合平台的模型各写各的，同一个模型在不同平台上不共用条目 | 维护者定的方向。原本"一个平台一种方言"，在聚合平台上不成立：同一条地址、一把密钥后面，模型在协议路径、上限、思考开关的写法上各不相同。实测 `apply_preset("opencode_go", model=…)` 对八个模型族返回的字段完全相同。与 6.6 节"预设变薄"相反，以本行为准：**发什么字段是数据，放在预设层；怎么编码对话是代码，留在前端**。同一个模型在不同平台上取值和 id 都不同（`qwen3.8-flash` 在 Go 上接受 low/medium/xhigh，在百炼上是 none 到 max；`claude-haiku-5-5` 对 `anthropic/claude-haiku-5.5`），所以条目不能跨平台复用 |
| 条目能写什么：`protocol`、`context_window`、`max_tokens`、`document_format`、`reasoning_replay`、`reasoning_scope`、`extra_body`，外加 `thinking`（写法表：内核的中性档位 → 这个模型在这一平台上的字段，`None` 表示不发）和 `input`（输入模态，只供宿主判断，不上线路）。表外的键在导入时就报错 | 词表只用 `LLMConfig` 现有的字段，不加新词。2.5 节否定"带开关的方言记录"的理由是键互相依赖、合并层数会涨；这里每个档位的字段是核对时一次写全的，内核发请求时不再判断。拼错的键不能让某个模型悄悄少一个默认值 |
| `apply_preset` 四层：平台 → 模型条目 → 宿主要的那一档的写法 → 宿主的值；字典逐层按键合并。写法行里点名了 `reasoning_effort` 时以行为准（改写，或用 `None` 去掉）；没点名时宿主的值照发；表里没有的档位原样透传。新增 `effort_levels(provider, model)`，返回写法表的键 | 宿主的话优先，端点的 400 仍然是一手诊断。结果不与预设、也不与调用方的参数共用任何字典。现有预设都没有带字典的字段，所以合并从一层改成逐层不影响已有配置。`effort_levels` 给选择器用，也给宿主判断该不该发自己起的档位名（CLI 的 `off`） |
| **effort 表改成单层（12-15）**：条目的 `thinking`（每个档位一行字段字典，只写问过端点的档位）换成 `effort`——一个 `knob`（这个平台上模型思考开关所在的字段）加四档各一格（`off`/`low`/`medium`/`high`，平台另有 `minimal`/`xhigh`/`max` 的也写），格子里是模型自己的值；`apply_preset` 按 knob 把格子渲染成原有的 `LLMConfig` 字段，传输层没动。`off` 一格三种状态：值；`None`（不发明文，默认不思考）；`OFF_NEVER`（关不了，宿主要 off 时 `apply_preset` 报错并点名模型）。`effort_levels` 返回宿主可要的档位 | 维护者定的方向。原先的问题（12-15 对着代码实测的）：`effort_levels` 只给写了写法的档位，123 个条目里 60 个只有 `off`、47 个没有，选择器做不了（交接文档第 4 节记过）；写法行按（平台, 模型）写、不按路由，宿主改 `transport` 后要么带多余字段，要么 `off` 表达不出来；没定义的档位原样透传且不告警。与 2.5 节否定"带开关的方言记录"不冲突：只有一个键（`knob`），取值是端点已经应答过的写法，没有新增合并层，词表不是提前设计的。**一条路由一个条目**：换路由是表里的另一个条目（比如中转自己的模型 id），同一条目不分层。knob 现有五种：`reasoning_effort`、`reasoning`（OpenRouter 文档的写法，本模块还没向端点问过）、`adaptive`、`thinking`（关是 `thinking.type`，档位是 `reasoning_effort` 词）、`enable_thinking`。预算类写法（Claude 的 `budget_tokens`、Qwen 的 `thinking_budget`）没有加：没有条目要用，两家拼写不同，等核对过再照同样的办法加。折叠只写平台自己说过的：Moonshot 的 K3 目录给 low/high/max、没有 medium，medium 要的是 high；百炼的 glm-5.3 在 400 里点名同样三个；Kimi Code 的文档给 minimal→low、xhigh→max。关不了的模型从"不写"改成写 `OFF_NEVER`：Go 上 5 个、百炼 8 个、Moonshot 的 kimi-k2.7-code 两个、Kimi Code 的 K3.1 Pro 两个。这是行为变化：0.4.3 把宿主的 off 原样发给端点、由它的 400 解释，现在在配置期报错 |
| **宿主自己的端点不进公开的表（12-16）**：`PRESETS` 只收录公开的厂商（名单冻结为 `_BUILT_IN`）。宿主自己的端点——自建的中转、代理——由宿主自己写预设，经 `register_preset(name, preset)` 注册：内核按核对内置表的同一套检查收下（拼错的键、写不全的档位表在注册时就拒绝），存一份副本，之后 `apply_preset` / `effort_levels` / `known_providers` 照读；宿主自己的名字重复注册是替换，内置的名字不能替换。核对脚本加通用的 `host_preset`（`--preset-module` 导入即注册的文件、`--provider`、`--key-env`、`--root`、`--model`：条目、各档位、工具循环）。`tests/test_register_preset.py` 用一个虚构的中转；另有一条守住内置表的每个地址都在厂商自己的域名下 | 维护者 12-16 定的：lithe 是公开发布的包，不该针对某个私有的路由端，也不该出现它的名字。起因是 12-15 我把维护者自建中转的预设（名字、地址、模型表）直接写进了内核并随 v0.4.5 发到了 PyPI——发版前提过地址会公开，但写进内核本身就是错的。那一版在 PyPI 上撤不回来，要维护者 yank 或删除；标签指向的提交和 git 历史里仍有那些字样，改不改写历史由维护者定。那张表对着真中转逐项问过、也跑通过，问出来的东西对以后写宿主预设仍然有用，但只留在宿主一侧，不进本仓库：(a) 先问后写，每个入口分别问——一个多协议的中转上，三个入口里只有一个把思考开关（`reasoning.effort`）送到上游，另外两个入口上开关无效或分不出档位，所以预设只走那一个入口，换入口是另一张表；(b) 中转的 `/models` 不给出上限时，上限取上游平台自己的那一行，并写明没有向中转验证；(c) 上游没有额度时，条目只写目录里有的，不写 effort 表；(d) 核对脚本的新一节先对着替身端点离线干跑再上线——12-15 那一节前两次上线都在第一个请求之前就崩了 |
| **effort 表补齐（12-16）**：`PRESETS` 里每个模型都有档位表了，只除百炼的六个。预设新增两个可以带的键：`effort_by_family`（`(family, table)` 对，最长的族名先配，取代 `adaptive_thinking`）和 `effort`（平台级的表，给 OpenRouter 这种把各家的写法归一成一个词表的网关）；`_effort_table` 的顺序是条目 → 族 → 平台 → 无。读文档补的表（2026-12-16，没有向端点问过，每张表旁边都写明）：百炼 25 个（另把端点 12-10 在 400 里列过的值补进十个条目：minimal/xhigh/max）、智谱 18 个、OpenAI 12 个、Anthropic 的族表、OpenRouter 的平台表；`qwen`、`moonshot` 两个旧预设与 `dashscope_beijing`、`moonshot_cn` 是同一个端点，带上同一份表 | 维护者 12-16 定的。核对的结果：11 个预设里 5 个没有模型表，百炼 86 个条目里 31 个没有表，anthropic 的 opus-5 与 haiku-5 不在族规则里。文档纠正了两处此前的假设：Anthropic 没有 "Haiku 5"，只有 Haiku 5.5，而且 Claude 5 及之后默认就在思考、只走 adaptive 模式——原来的族规则给 5 系的 `off` 是什么都不发，思考照旧开着；现在 opus-5、sonnet-5、haiku-5-5 的 `off` 发 `thinking.type: disabled`，fable/mythos 5 系、opus-5-5、sonnet-5-5、mythos-preview 关不掉，写 `OFF_NEVER`。BigModel 的 `reasoning_effort` 只有 GLM-5.2 及以上才读。百炼三个 qwen-plus 快照文档说是混合思考、端点 12-10 实测不思考，以实测为准。DeepSeek 的 `medium` 改为发 `high`（API 参考的枚举是 none/low/high/max，其余是兼容旧软件的别名）。预算类 knob 仍没有加：文档里的数值写法（Qwen 的 `thinking_budget`、Claude 的 `budget_tokens`）要么是另一个上限、要么已在传输层，没有条目要一格数字。没有加条目的：Go 上这个账号调不了的 5 个、DeepSeek 的别名、Moonshot 的 kimi-k3.1-pro-highspeed——它们不在账号的目录里，核对脚本的条目检查会报错。lithe-cli 的两条测试夹具跟着数据改（zai 的 notes 变长了、glm-4.6 有了表）；它的选择器读得到族表和平台表给出的档位，读不到表里的词，是它那边的事 |
| Anthropic 往 `extra_body["thinking"]` 塞 adaptive 对象的变通写法删掉了，由同一套写法表取代：族名名单读成"每档一行"。三张族名表**不迁入 `anthropic.py`**，留作中转装饰过的 id（Bedrock、Vertex）的后备 | 第 9 节第 6 批里"删掉变通写法"的目标由此达成；"三张表迁走"与预设改向相反，不做。已有的族名测试一条没改 |
| 新增 `LLMConfig.protocol`：多协议网关上这个模型走哪条路径（`chat` / `responses` / `messages`），构造时校验。运行时把它和 `session_id` 一起传给前端；每个前端都接受，只有端点服务多种协议的前端读它。OpenCode Go 取路径的顺序：地址本身以某个协议的路径结尾（宿主写下的字面路径）> 点名的协议（条目或宿主的话）> 模型表。协议在前端里用掉，不传给协议前端；网关不服务的协议按名字拒绝。`make_transport` 的兼容垫片对它与对 `session_id` 一样 | 维护者 12-10 定的（"需要加字段"）。0.6 节第 4 项由此有了答案：指定原生路径的办法就是它。这是整个改向里唯一动内核公开面的地方 |
| 感知调用（图像、文档）改走配置所指的前端，带这次运行的会话标识（取法与运行时相同：上下文里的跨运行值、配置里的、运行的 id）和模型的协议。消息仍是内核的 chat 形状，由应答的那个协议前端翻译；翻译不了的块报错（`analyze_document` 两种文档块都是 chat-completions 的形状，走 Messages 时如实报告失败） | 维护者 12-10 定的（"改前端"）。原来写死用 chat 协议前端直接发 `{base_url}/chat/completions`：按已核对的事实推断，在 Go 上既没有协议的路径，也没有网关必需的会话头。第 12 节风险表里"感知调用直接使用 ChatCompletionsTransport、可接受"一条作废。走兜底 chat 前端的配置发出的请求与原来相同。没有在线核对过 Go 上的图像、文档输入 |
| 首批条目只有 OpenCode Go 上核对脚本用到的五个模型（`claude-haiku-5-5`、`gpt-6-luna`、`deepseek-v4.1-flash`、`qwen3.8-flash`、`minimax-m3`）。协议路径是前端已经验证过的走法；上下文窗口和输入模态取自网关自己的目录（12-10 读取，不需要认证）；写法只写了两处核对过形状的（`deepseek-v4.1-flash` 的 `off`，`claude-haiku-5-5` 的 `low`）。`max_tokens` 一个都没写。**12-10 下午已被取代**：条目写成 26 个，`max_tokens` 都写了，见本表末尾 | 目录数值与本项目自己的在线核对记录对得上（`deepseek-flash` 的 1048576/393216、`kimi-k3` 的 low/high/max、`glm-5.3` 的 low/high/max），按"预设是默认值"的定位采用。Go 认不认目录里的输出上限没有问过，所以不往线路上发：Go 上的 Claude 模型仍在 Messages 协议的 4096 下限上 |
| 目录本身是一张模型预设表：Go 的 `GET {根地址}/v1/models` 不需要认证，12-10 列 37 个模型（12-09 记的是 36），每个带上下文、输出上限、价格、接受的强度、是否接受采样参数、推荐协议、推理链所在的字段；models.dev 收 329 家、10056 个模型，但它的 Go 条目比线上多 18 个、少 6 个 | 所以条目不必手写，可以从各平台自己的目录生成，人工只写核对过的写法行。要过滤掉不是对话的模型（Go 上 37 个里有 3 个 embedding、3 个 decision）。百炼北京自己的目录只有 id（196 个），没有能力信息，要靠 models.dev 或文档 |
| lithe-cli（12-10；12-10 发版后提交为 `2f79137`，未推送、未发版）：`/reasoning off` 是一个档位而不是"清除"，存进档案；`build_llm` 在模型有条目时把 `off` 交给内核，否则照旧不发。档案新增 `transport` 字段、`--transport` 和 `LITHE_TRANSPORT`，盖过预设的前端；`Config.transport` 的默认值从 `"chat"` 改成 `None`（"没选"） | 只讲 chat 的中转站前面挂着多协议平台时，原来强制不了 chat。宿主注入的传输层实例照旧原样传入，切档案也不会替换它。依赖下限仍是 `lithe>=0.2.2`：对着它虚拟环境里装的 0.2.3 副本，353 通过、3 跳过（两条依赖模型条目的测试跳过）；对着工作区的内核，355 通过、1 跳过。`ruff`、`mypy` 两边都过。虚拟环境没有动，见 0.8。（**12-13，发版后**：虚拟环境里的内核换成 PyPI 上的 0.4.1，第 7 批做完，见 0.1 的那一行。当时查清两件事：`effort_levels` 给的是"条目里写了写法的档位"，不是"模型接受的档位"（0.4.1 的 123 个条目里 60 个只有 `off` 一行、47 个一行没有），推理档位选择器照它列会把多数模型列成只剩 `off`，所以没有改选择器；向导打印预设 `notes` 的那一行从 0.1.12 起就没生效过，读的是剥掉 `notes` 的 `get_preset`，已修。） |
| **Go 的条目按在线核对重写：26 个模型，两张表读在一起（12-10 下午）**。`_GO_CATALOG` 是 Go 目录里每个文本模型的一行（原生路径、上下文、输出上限、输入模态），`_GO_CHECKED` 是逐个问过端点的写法行和文档方言，`_entries()` 把两张读成条目 | 目录只管目录的事，写法行只写核对过的，所以目录那张表可以随时重新生成而不碰另一张。`examples/opencode_catalog.py` 读目录、打印一行行的字面量，`--check` 报告目录和表的差异（只报告，不改：被拒的模型没有行、端点读不出的模态不声明，都是表比目录说得少的地方）。12-10 读到 37 个条目：chat 17、responses 7、messages 6、interactions 1、systemone 3、embeddings 3 |
| 条目的 `protocol` 取 Go 目录给这个模型的原生接口，不再一律走前端的 `claude-*` → Messages、`gpt-*` → Responses、其余 chat | 七个模型的路径因此变了：`qwen3.8-flash`、`qwen3.8-max`、`qwen3.7-plus`、`qwen4-max`、`minimax-m3` 从 chat 改走 Messages，`grok-4.7`、`subq-savant-1.4-free` 从 chat 改走 Responses。改之前每个都在新路径上过了发版门槛：经 `AgentRuntime` 的真实多轮工具循环，流式与非流式各一次，14 次都是 `done`。原生路径上思考开关是模型自己的说法（Qwen 的 `thinking.type: disabled` 和 `output_config.effort`），`max_tokens` 也被遵守（chat 路径上 `qwen3.8-max` 不理会它）。前端的模型表只管没有条目的模型；`gemini-4-argon` 在目录里的原生接口是 interactions，不在这三种里，实测能走 chat，条目写 chat |
| 条目的 `max_tokens` 写目录的输出上限，26 个都写 | 26 个模型在各自路径上把上限当作 `max_tokens` 发过，都是 200；超出一倍时拒绝的是上游：`claude-haiku-5-5` 是 400，正文说 `max_tokens: 256007 > 128000, which is the maximum allowed number of output tokens`。Go 上的 Claude 模型由此离开 4096 的下限。上限不被遵守的模型照写（发出去无害）：`grok-4.7`、`qwen3.7-plus` 两条路径都不理会 |
| 写法表：`off` 一档只写在"默认思考、且实测关掉了"的模型上，两种写法——多数是 `{"reasoning_effort": "none"}`（把 off 说成模型自己的 none），Messages 路径和 `deepseek-v4.1-flash`、`longcat-2.5` 是去掉 `reasoning_effort`、发 `thinking.type: disabled`；Messages 路径上的档位（low、medium、high、xhigh、max）都是 adaptive 模式，等级经 `output_config.effort` 传 | 关不了的五个不写：`glm-5.4`（上游的 400 说 `Model does not support disabling thinking`）、`minimax-m3.1-flash`、`minimax-m4`、`grok-4.7`、`subq-savant-1.4-free`（试过的写法都照常思考）。默认不思考的两个不写：`mimo-v2.6-flash`、`minimax-m3`。chat 和 Responses 路径上的档位由内核原样发，不用写。Go 的 Messages 路径上 Claude 默认就在思考（adaptive，回的是空的 thinking 块加签名），所以它的 `off` 必须显式关。核对脚本对每一行 `off` 看两样：网关自己的推理 token 计数是 0，回复里也没有思考块——计数看不见 Qwen 在 Messages 路径上的思考，所以两样都要看 |
| 文档块在三种协议上各译成各的：`codecs/responses.py` 把内联 `file` 块译成 `input_file`（`file_data` 加文件名，或 `file_id`），`codecs/messages.py` 译成 `document`（base64 来源，标题是文件名）；`file_id` 在 Messages 协议里没有对应物，照旧报错。`document_format: "inline-file"` 只写在实测读过一页 PDF 的四个条目上：`claude-haiku-5-5`、`gpt-5.6-luna`、`gpt-6-luna`、`gemini-4-argon` | 一页 PDF 在三种路径上都被读出（回执号和金额都对）：Messages 的 `document` 块、Responses 的 `input_file`、chat 的内联 `file` 块。Go 没有 `/files` 上传（404），`file_id` 被拒（`uploaded files aren't available through OpenCode`），files-api 在 Go 上用不了；不是每个模型都收文档块（`kimi-k3` 是 400 `file content parts are not supported here`），所以平台默认仍是 `none`。`qwen3.8-flash` 在 Messages 上也读出了 PDF，但目录没说它收 PDF，条目里不写。这几种块形状都是协议自己的，编解码器里没有厂商知识 |
| `longcat-2.5` 的条目不声明图像输入 | 目录说它收图像，实测四张纯色图（红、蓝、黑、白）全认错（blue、gray、pink、Yellow）；其余模型都读出过一张纯色图。`hy4` 读对了黑、白、蓝、绿，把红说成 Blue 一次，声明保留，只记录 |
| 这个账号调不了的模型没有条目：`muse-spark-1.2-contributor`、`muse-spark-1.3-contributor`、`muse-ember-1.1-free`、`beam-contributor`（403 `RegionError: This model is not available in your country`）、`iceman-contributor-free`（400，要先在隐私设置里允许会拿请求数据训练的端点） | 拒绝取决于账号（地区、隐私设置），不是模型的性质；没被应答过就不写。核对脚本里这一组只报告不判定 |
| `examples/verify_vendors.py` 的 OpenCode Go 部分新增 6 组检查：`presets`（每个条目经运行时被应答，每一行写法被应答，`off` 行不留推理）、`preset-gate`（路径与前端的表不同的条目，逐个过发版门槛）、`documents`、`images`、`output-limit`、`refused` | 12-10 下午用 `--only` 跑：108 项全过、0 失败；原有的 13 组 57 项照过。`presets` 每次问 26 个模型共 76 次运行，结尾用 info 报这一组花了多少额度（`usage.opencode.allowance` 的累计） |
| **百炼也按模型写条目，按百炼自己的模型 id（12-10）** | 维护者提出百炼也有许多模型，千问自己的和第三方的都有。机制不用改：`dashscope_beijing` 也带一张 `models` 表，两张表读在一起，同 Go。文档说同一个模型换一个部署思考模式就不同（百炼部署的 `kimi-k3` 可开关，月之暗面部署的 `kimi/kimi-k3` 关不了）——带厂商前缀的第三方 id 这个账号都没有开通（40 个都是 400 `The product is not activated`），核对不了，所以表里只有百炼自己部署的 id；那些等开通后再补 |
| 百炼的条目写了 86 个：输出上限取端点自己说的范围；`off` 一档按"模型自己的 `none`、然后 `thinking.type: disabled`"的顺序取第一个关得掉的；`qwen-plus` 一族、`qwen-flash`、`tongyi-xiaomi-analysis-pro` 的每个档位译成 `enable_thinking: true`；上下文长度只在 models.dev 有这个模型时写（46 个）；图像只在模型读出一张纯色图时声明（47 个） | 输出上限：端点拒绝一个超限的 `max_tokens` 时会说 `Range of max_tokens should be [1, N]`，N 就是上限，比任何目录都准。上下文长度没有便宜的问法，文档站又有反爬，取 models.dev（它抄的是平台文档，能对上的都对上了）；带日期的快照 models.dev 没有，就不写。默认思考又关不掉的不写 `off`：glm-5.3、glm-5.3-prime、glm-5.4、kimi-k2.7-code 三种写法都照常思考，qwen3.8-2.4t-a95b、qwen3.7-max-preview 及 2026-05-17 快照、MiniMax-M2.5 直接拒绝（都是只能思考的模型）。`qwen-deep-research-2025-12-15`、`qwen-deep-search-planning` 应答 chat 但回的东西内核读不了，没有条目 |
| 百炼的数据来源：id 取账号自己的 `GET /models`（197 个，只有 id）；输出上限问端点；上下文长度取 models.dev；要发出去的字段逐个问端点 | models.dev 的 `alibaba-cn` 收了 72 个模型，数值有错的地方（`deepseek-v4.1-flash` 的最大输出写 384000，端点自己说的是 393216）都被端点的说法盖掉了。文档站有反爬：连着抓几十页就返回 JS 挑战页，隔一小时退回每 5 秒一页也在第 49 页被挡，所以没有做抓文档的脚本 |
| `examples/verify_vendors.py` 的条目检查（`check_preset_entries`、`check_preset_rows`）改成对任何带 `models` 表的预设都能用，百炼那一段加了 `presets` 入口 | 会话头的断言只在 Go 上做（它的前端发会话头，百炼的不发）；推理 token 先读网关自己的计数，没有再读协议自己的字段；额度只有网关报了才打印。在 Go 上用两个便宜模型重跑过（4 项全过），百炼那一段先用替身端点离线干跑过（15 项），12-10 下午真的在百炼上跑了：168 项全过，而且正是它找出了 11 处要改的数据 |
| **DeepSeek、Kimi 的条目（12-10 晚）**：`deepseek`、`moonshot_cn` 两个预设各带一张 `models` 表，两张表读在一起，同 Go。DeepSeek 两条（`deepseek-flash`、`deepseek-v4-pro`）：上下文 1048576、输出上限 393216（目录说的，端点拒绝超限值时说的也是这个数），`off` 是 `reasoning_effort: none`。Kimi 五条（12-09 目录里的五个）：上下文取目录（K3 两个 1048576、K2 三个 262144），输出上限不写，`off` 写在 K3 两个和 `kimi-k2.6` 上，`kimi-k2.7-code` 两个没有 | 维护者 12-10 晚定：不用找那份清单，照 OpenCode、百炼的做法直接做。数值和开关都是 12-09 在线核对过的。Kimi 的输出上限不写，沿用 12-09 的决定：端点自己不说上限（默认 131072、不校验，设小了会被思考用完）。文档说 K3 系列的 `max_completion_tokens` 最大可设 1048576、输入加输出超过窗口时 API 自动调低——这个值没有向端点问过，记在 notes 里没有写成条目；要写的话把 `_MOONSHOT_CN_CATALOG` 里 K3 两行的输出上限从 `None` 改成 1048576 |
| 条目的输入模态读官方文档（2026-12-10 读），没有向端点问过，表前的注释和预设的 notes 都写明来源 | 维护者定的："查官网文档不可以吗？看看它给出的示例就行"，不为这件事花密钥。DeepSeek 的 `GET /models` 示例自己带 `input_modalities`（`deepseek-flash` 是 `["text", "image"]`，`deepseek-v4-pro` 是 `["text"]`），和图像理解指南（flash 支持、v4-pro 不支持）一致。Moonshot 的视觉指南说 `kimi-k3.1-pro` 和 `kimi-k3` 收文本、图片、视频，总览说 K3、K2.7 Code、K2.6 都收这三样，目录接口的每个模型带 `supports_image_in` / `supports_video_in`。两家的目录都陈述模态，所以 `catalog` 检查各多了一条：有条目的模型，条目的 `input` 要和目录说的一致；目录没有这些字段时只报告不判定——发版后（12-10）对着两家的在线目录核过，都与条目一致，见 0.5 末尾 |
| 两个预设都不声明文档方言，`input` 里也不写 `pdf`；文档输入的办法写进 notes | 文档给的文档输入都不是内核现有方言的形状。DeepSeek：文件上传到 Files API（`purpose` 取 `text_recognition` 或 `rich_layout_recognition`，每 1,000 页 1.5 元），对话里在 user 消息用 `{"type": "file", "file_id": ...}` 引用，只有 `deepseek-flash` 支持，"不支持在请求中直接传入文件内容"；内核的 `files-api` 方言上传用 `purpose=user_data`（文档说这样传 PDF 是 400），块是嵌套的 `file.file_id`。Moonshot：上传（`purpose=file-extract`）抽取成文本放进提示词，"请将文件内容放置在 prompt 中，而不是文件的 `file_id`"，对话里没有文档块（内联 `file` 块 12-09 实测是 400）。条目只写内核真能发出去的东西 |
| DeepSeek 的条目带上 `max_tokens: 393216`；`deepseek` 预设的 `transport` 仍是 `chat` | 前者是两家先例的做法（条目写输出上限）；文档说不设时端点默认 8K、思考模式 64K（`reasoning_effort` 为 `max` 时 128K）。交接里说这一条要先问维护者，维护者的答复是照先例做；不想要就把 `_DEEPSEEK_CATALOG` 里的输出上限改成 `None`。后者是 0.6 第 5 项，另议，和条目无关 |
| 文档和 12-09 实测不一致的地方，条目和 notes 以实测为准，并把文档的说法记下来 | Kimi：文档说 K3 系列"不支持 `thinking`"、K3.1 Pro 的思维链"关不了"，实测 `thinking.type: disabled` 和 `reasoning_effort: none` 都关得掉；文档说 `kimi-k2.6`"不支持 `reasoning_effort`"、关闭用 `thinking.type: disabled`，实测两种写法都关得掉，条目沿用百炼那轮的顺序写模型自己的 `none`。DeepSeek：`reasoning_effort` 端点的 422 列八个原值，文档列四个加映射（minimal→low、medium 和 xhigh→high、ultra→max），两边相容，映射写进了 notes。旧名：文档说 `deepseek-v4-flash`、`deepseek-v4-flash-vision-exp` 仍路由到 `deepseek-flash`，`deepseek-chat`、`deepseek-reasoner` 2026-07-24 起停用（12-09 实测仍能调）。别名都没有条目 |
| Moonshot 的条目仍是 12-09 目录里的五个，文档模型列表里的 `kimi-k3.1-pro-highspeed` 没有条目 | 文档有它，12-09 这个账号的目录没有，一次也没被问过。`presets` 检查先把目录和表对照（`_preset_against_catalog`，DeepSeek 那一段同样有）：目录列了而没有条目的模型、有条目而目录不再列的模型都会报出来。K2 三个文档说 2026 年 12 月底全面下线，目录不再列它们的那天这条检查会失败，届时删掉三行 |
| 核对脚本：`check_preset_entries` / `check_preset_rows` 多两个参数——`run`（怎么问一次运行；默认是共用的 `_preset_run`，Moonshot 一段给的是按限速排队的 `_ms_preset_run`）和 `models`（只问这些条目）；根地址不带路径时（`https://api.deepseek.com`）路径的判断改对了 | 两个共用的检查原来写死了自己建 tap、自己占 `e.slots`，而 Moonshot 的内核自己建的客户端不经过 `_MsEndpoint` 的排队。`_ms_preset_run` 把模型握在飞行锁里、占一个名额、`attempts=1`，一次运行就是一个请求，遇到 429 整轮再问（最多四轮、间隔 45 秒），和发版门槛一个办法。原来 `httpx.URL(e.root).path` 在没有路径的根地址下是 `/`，拼出来是 `//chat/completions`，对不上；百炼和 Go 的根地址带路径，所以之前没暴露。Go、百炼两段的调用方式没变 |
| **`off` 行的判定给空链留出端点自己的数（12-10，发版后）**：`check_preset_rows` 多一个 `empty` 参数——空链在端点上计几个推理 token，默认 0，Go、百炼、DeepSeek 三段的判定不变；Moonshot 一段传 `MS_EMPTY_CHAIN = 1`，证据行里写明是它让这一行通过的 | 第一遍在线核对里 `kimi-k2.6` 的 `off` 行失败：链是空的，端点计 1 个推理 token。单独问端点：`reasoning_effort: none` 四次、`thinking: {"type": "disabled"}` 三次，都是空链、1 个；默认开启时 121–187 个；K3 两个关掉后既没有链、也没有计数。条目没有改（两种写法关得掉是事实，行照旧写成模型自己的 `none`），改的是判定：这 1 个是这个端点给空链的计数，不是思考 |
| **内核的名字是客户端的，不是某一家网关的（12-13）**：`lithe.wire.name_request` 在没有别人给请求命名时加上 `User-Agent: lithe/<版本>`；`bearer_headers` / `anthropic_headers` 多一个 `client` 参数并调它；OpenCode Go 的前端去掉自己那一段 | 维护者要其它请求也发这个头。本地抓包：Go 三条路径都是 `lithe/0.4.0`，其余六个前端是 `python-httpx/0.28.1`。宿主的话优先：`default_headers` 里的 `User-Agent` 不动（不分大小写、不重复）；宿主自己配过 `User-Agent` 的客户端也不动（只有 httpx 自带的那一个名字会被替换），所以已有配置的线路只在原本发 httpx 自带名字的地方变。`lithe.user_agent()` 跟着 `bearer_headers` 从顶层导出，宿主可以在自己名字的旁边带上内核的名字。Kimi Code 的文档要求工具保持真实的客户端标识、篡改 User-Agent 违规——发内核自己的名字正是如实自报 |
| **第五家前端读文档入库，是"核对过才入库"的一次例外（12-13）**：`kimi_code_cn.py` 的每条规则都读自 Kimi Code 的官方文档，没有向端点问过；文件头、注册表、预设的 notes、核对脚本（`UNASKED`）都写明 | 当时没有 Kimi Code 密钥；订阅的社区倡议写明只供交互式使用、不允许脚本化的非交互调用，所以也没有写脚本化的核对。文档写明工具循环里调用过工具的助手轮必须带 `reasoning_content`（否则 400），通用 chat 前端跑不了工具循环，所以不能只加预设。三处是协议自己的读法、不是端点的回答：拼写（`max_tokens`、`stream_options.include_usage`）、没有链的轮补空串（文档只说字段缺失会被拒；DeepSeek 的端点要同一个字段、接受空串）、请求不带 `tools` 时也回传（文档的规则说的是消息，内核的收尾调用不带 tools）。第一次实际跑工具循环就是核对，结果记回前端的文件说明 |
| **Kimi Code 的条目（12-13）**：四个不在一周内下线的模型 ID；上下文长度取能调用该模型的档位都有的那一个（K3.1 Pro 两个 262144，Pro 及以上档位的宿主自己改成 1048576；`kimi-for-coding` 1048576；`kimi-for-coding-highspeed` 262144）；不写输出上限；`minimal` 说成模型自己的 `low`；`off` 只写在文档说了去向的两个模型上；`kimi-for-coding-highspeed` 除 `off` 外没有写法行 | 读自模型配置页。端点取 `low/high/max`，`minimal` 不在它的映射表里、是未知值（400）；`medium→high`、`xhigh/ultra→max` 端点自己映射，原样发。K3.1 Pro 关不掉思考（400），不写 `off`；`kimi-for-coding` 和 `kimi-for-coding-highspeed` 关掉后由无思考的 K2.8 Preview 应答。K3.1 Pro 的 1M 只有 Pro 及以上档位有，别的档位超过 256K 是 403，所以默认取 262144（预设是默认值：宁可早裁剪，不可超限）。模型 ID 写错会悄悄兜底到无思考的 K2.8 Preview，notes 里写了 |
| **Kimi Code 的条目补上 K3.2 Flash（12-24）**：`k3.2-flash` 一条——上下文 1048576、不写输出上限、收文本、图像和视频；思考程度表与 K3.1 Pro 两个相同（`low`/`high`/`max`，默认 `high`；`minimal` 说成 `low`；关不掉思考，`off` 写 `OFF_NEVER`）。预设从此五个条目 | 读自 2026-12-24 的模型配置页（中文、英文各读一遍）和最新动态、会员权益两页，没有向端点问过。K3.2 Flash 12-21 上线，是套餐里的第一个 Flash 模型；新套餐 Plus 及以上、老套餐 Andante 及以上可用，也就是能跑 Kimi Code 的最低档。模型表里它没有 K3.1 Pro 那样的"1M：Pro 及以上"一行，会员权益页的 1M 门槛一行也只说 K3.1 Pro 与 K3，所以上下文取 1048576（同 `kimi-for-coding`）。映射表那天读到的是：`low`/`minimum`/`light`→low、`high`/`medium`→high、`ultra`/`max`/`xhigh`→max，`minimal` 仍不在表里（未知值，400），条目照旧把它说成 `low`。`k3`、`k3-256k` 页面还列着，标"即将下线"、没有给日期（12-13 读到的是 12-18 下线），仍不写条目。这一轮在 C: 上的一份临时副本里做和检查，没有写 U 盘上的工作区；改动随后合进了 `G:\Lithe\lithe`（这台机器上从 GitHub 新克隆的工作区），见 `docs/handoff-2026-12-21.md` 开头的 12-24 更新 |
| **内联代码按脚本运行，不用 `python -c`（12-14）**：`run_code` 把代码写进工作区之外的临时文件再运行；`-c` 给的 cwd 和 `sys.path` 靠 `PYTHONPATH` 补回 | `-c` 的 traceback 只有 `File "<string>", line N`，没有源码行（paper 的 47 条失败里 34 条如此）。也看过两种别的写法：`python -c "exec(compile(open(f).read(), f, 'exec'))"`——不用绑定、不用 `PYTHONPATH`，但 traceback 底下多一帧、`__file__` 还得另设；临时文件放进工作区根目录（脚本目录就是 `sys.path[0]`）——会出现在宿主的文件列表里，后端被杀时留下垃圾。宿主机临时目录里的文件、bwrap 下只读绑进沙箱的 `/tmp`，最干净 |
| **bwrap 的绑定放在基类 `_full_argv` 里，紧挨命令之前；在飞的脚本经 ContextVar 传（12-14）** | 宿主的覆盖（paper 的 `SandboxRunner._full_argv`）按 `len(argv) - len(wrapped)` 从返回的 argv 末尾切出命令，再把自己的挂载插在命令之前；绑定放在 `_execute` 里（`_full_argv` 返回之后）在它包过 tail 时会切进命令中间。一个 runner 服务一次运行里所有并发的调用，在飞的脚本放实例属性会串；`_full_argv` 的签名不能改（宿主的覆盖只收两个参数）。ContextVar：`run_code` 设、`_full_argv` 读，同一个任务里 |
| **命令行保持 paper 的 `_wrap` 认得的形状（12-14）**：`python -u <脚本>`，不用 `-P` | paper 的内存上限 prelude 认 `[python, -u, -c, code]` 和 `[python, -u, path, *argv]` 两种 tail，`-P` 会被它当成脚本路径。维护者这次只让改内核一侧，宿主不动也要能用；`sys.path[0]` 不再是 cwd 这一点由 `PYTHONPATH` 补 |
| **超时提示里"更长的计算用什么"由宿主给（`long_runs=`），内核不猜工具名（12-14）** | 内核不知道宿主有没有后台作业工具；不给就是通用的"缩小单次规模、分批运行，或把代码存成文件用 run_file"。paper 要指向 `start_job`，在自己调用 `register_code_tools` 时加这个参数——那是宿主的事，记在交接文档第 4 节 |
| **`CodeRunner` 的接口只加不改（12-14）**：`run_file` 多一个关键字参数 `argv`，返回的字典多一个键 `timeout` | paper 的 `SandboxRunner`、`runner.run_code` / `run_file`、`domain_mcp._run_code` 和 thesis 宿主的 `_run_code` 都是位置参数调用，不用改。它的 Dockerfile 钉的是 `>=0.4.1,<0.5`，重建就会拿到 0.4.2，所以宿主不改也得能用——生产容器里实测过 |
| **NanoGPT（12-26）：只加预设，不写厂商前端** | 通用 chat 前端在它上面跑得通工具循环（Luna、Carbon，非流式和流式）：流式以 `[DONE]` 结束、不要额外的头，工具循环不回传推理链也应答，没有需要前端来写的差异。Responses、Messages 两个端点文档列了，没有核对 |
| **NanoGPT 的名字是 `nanogpt`，根地址用 `api.nano-gpt.com`** | 名字跟 `openrouter` 的先例写成一个词。文档给 OpenAI 兼容客户端的根地址是 `https://api.nano-gpt.com/api/v1`（只有 IPv4）；网站的 `https://nano-gpt.com/api/v1` 仍可用，请求体上限小（约 4.5 MB，api 主机 32 MiB） |
| **NanoGPT 的条目照目录写：带厂商前缀的 ID，输出上限不写** | 目录说 `GET /api/v1/models` 是可调用 ID 的权威来源；不带前缀的 ID 实测也应答，条目仍照目录写。输出上限：Luna 上 `max_tokens` 128000 被接受、Helium 上 32768 和 65536 都是 200，但 GPT-6 系的 `supported_parameters` 里没有 `max_tokens`，Helium、Neon 声明的上限（32768、8192）低于目录的 `max_output_tokens`，超出声明上限的值是否被悄悄调小没有测，所以不写；要设由宿主设 |
| **NanoGPT 的 `off` 写 `OFF_NEVER` 的依据是端点自己的 400** | Helium 问 `reasoning_effort: none` 是 400 `Invalid value for reasoning_effort on model … Supported values are: minimal, low, medium, high, xhigh`，与目录的 `supported_efforts` 一致；Luna 问 `none` 回 0 个推理 token、不带链。表里只写目录列出的档位 |
| **NanoGPT 的条目先读目录和文档写，再用密钥核对（12-26）** | 先照 12-16 的先例读公开目录（不要密钥）和文档写成条目、过四条检查，维护者随后给了密钥，再用 `examples/verify_vendors.py nanogpt` 核对，把实测写回条目的说明和 `CHANGELOG`。核对时余额小的账户并发请求会撞 402（在途请求按预计花费预占余额），逐个发即可。密钥只经环境变量注入，没有写进文件；对话记录里留着它，建议用完后更换 |
| **拆分只用生成脚本做，核对靠"和拆分前比"（12-26 晚）** | 两个文件都按顶层语句机械切开（语句连同上面的注释原样搬走，import 按每个模块读了哪些名字算出），不手改搬走的代码。核对不靠读：拿拆分前的副本和拆分后的比数据（`PRESETS`）、比纯函数的答案（`apply_preset` 两边各问 2592 次）、比函数的字节码。核对脚本留在入口脚本里当门面（把各模块的名字都导进来），因为四个测试文件按路径把它当模块加载、从它身上读名字；`providers` 做成包，`import lithe.bundles.providers` 和所有导入名不变 |
| **这一轮不拆 `runtime/loop.py` 和 `bundles/mcp.py`（12-26 晚）** | 它们比 `providers` 的 `__init__` 长，但不是这一轮变长的；`loop.py` 是一个类的方法，拆它要改结构（把方法挪成自由函数或混入），不是挪位置，行为风险和这一轮的机械拆分不是一回事，等维护者另起一轮再做 |

### 0.3 改动清单

| 文件 | 内容 |
| --- | --- |
| `lithe/transports/codecs/` | 新增。`chat_completions.py`、`responses.py`、`messages.py`，纯函数；chat 的流式组装是 `ChatStreamAssembler` |
| `lithe/transports/vendors/__init__.py` | 新增。注册表 `FRONTENDS`，第 5 批时只有 `opencode_go`；第 4 批加的两行见本表后面 |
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
| `lithe/__init__.py`、`CHANGELOG.md` | 发版 v0.3.1（12-09）：`__version__` 从 0.2.3 改成 0.3.1（`pyproject.toml` 从它读版本号）；上面几条里说的 Unreleased 一节成了 0.3.1 一节（2026-12-09），以后再有改动另起 Unreleased |
| `docs/plan-vendor-frontends.md` | 本文档。第 0 节是交接；发版后按 v0.3.1 的状态修订过一遍（状态、决定清单的编号与现状、lithe-cli 的内核副本），这次修订不在 v0.3.1 的提交里 |
| `lithe/transports/vendors/moonshot_cn.py` | 新增（12-09 下午，Moonshot）。`MoonshotCnTransport`、`chain_of`、`outbound`；文件头写了每条规则的依据和没有核对的事项。常量只有 `BASE_URL`（中国大陆根地址） |
| `lithe/transports/vendors/__init__.py` | `FRONTENDS` 加 `moonshot_cn`（12-09 下午，Moonshot）；模块说明从"三家"改成"四家" |
| `lithe/bundles/providers.py` | 新增 `moonshot_cn` 预设，指向前端（12-09 下午，Moonshot）；`moonshot` 预设没动。模块说明里"自带前端的预设"一句补齐三个名字。工作区里这个文件原是混合换行，这一轮统一成了 LF（仓库里本来就是 LF，`git diff` 看不出换行的差别） |
| `examples/verify_vendors.py` | Moonshot 一段（12-09 下午）：前端地址一项，加十四组检查（`auth`、`catalog`、`shape`、`thinking`、`tool-choice`、`replay`、`k2`、`token-limit`、`request`、`stream`、`usage`、`cache`、`gate`、`fallback`）；`--record` 录 `tests/samples_moonshot_cn.json`；`--model` 限定模型；按模型限速的 `_MsEndpoint`。模块说明、用法和参数帮助同步 |
| `tests/samples_moonshot_cn.json` | 新增（12-09 下午，Moonshot）。`kimi-k3` 的六条真实回复，只有响应体 |
| `tests/_conformance.py` | `PACKS` 加 `moonshot_cn:chat`（12-09 下午，Moonshot） |
| `tests/test_frontends_moonshot_cn.py` | 新增（12-09 下午，Moonshot）。前端自己的规则，以及样本包与录制脚本的对应，94 条 |
| `tests/test_frontends_conformance.py` | 只改模块说明（12-09 下午，Moonshot）：补上百炼和 Moonshot 两个包 |
| `CHANGELOG.md`、`README.md` | 12-09 下午（Moonshot）：另起 Unreleased 一节；架构表的 `vendors`、`providers` 两行补 Moonshot |
| `docs/plan-vendor-frontends.md` | 本文档（12-09 下午，Moonshot）：第 0 节补第四家的记录 |
| `lithe/bundles/providers.py` | 预设改向（12-10）：模块说明重写；每条预设可以带 `models` 表；`apply_preset` 改成四层合并，写法表取代 adaptive 的变通写法；`_merge` / `_entry` / `_effort_table`；`_table_problems` / `_check_tables` 在导入时核对键；新增 `effort_levels`；`opencode_go` 预设首批五个条目 |
| `lithe/runtime/config.py` | `LLMConfig.protocol`（12-10）：字段、说明、构造时的校验 |
| `lithe/runtime/loop.py` | 两处调用把 `protocol=cfg.protocol` 传给前端（12-10） |
| `lithe/transports/base.py` | `LLMTransport.complete` 增加 `protocol`（12-10） |
| `lithe/transports/__init__.py` | `_GROWN_KEYWORDS` 加 `protocol`：兼容垫片对它和对 `session_id` 一样（12-10）；模块说明跟上 |
| `lithe/transports/openai_chat.py`、`openai_responses.py`、`anthropic.py` | `complete` / `complete_stream` 接受 `protocol`，不使用（12-10） |
| `lithe/transports/vendors/deepseek.py`、`dashscope_beijing.py`、`moonshot_cn.py` | 同上（12-10） |
| `lithe/transports/vendors/opencode_go.py` | `route(base_url, model, protocol)`：地址钉住 > 点名的协议 > 模型表（12-10） |
| `lithe/bundles/_perception.py` | 新增（12-10）。感知调用的一次模型调用：走配置所指的前端，带会话标识和协议 |
| `lithe/bundles/images.py`、`documents.py` | 改用 `_perception`（12-10），不再各带一个 `ChatCompletionsTransport` |
| `lithe/bundles/__init__.py` | 重新导出 `effort_levels`（12-10） |
| `tests/test_providers_bundle.py` | 模型条目、写法表、四层合并、结果的纯度、键的核对、`effort_levels`（12-10） |
| `tests/test_frontends_opencode_go.py` | `protocol` 的取舍顺序、协议在前端里用掉、经运行时和预设到达线路、条目与前端模型表一致（12-10） |
| `tests/test_session_id.py` | 写在两个关键字之间的传输层、当前传输层收到 `protocol`（12-10） |
| `tests/test_images_bundle.py`、`tests/test_documents_bundle.py` | 感知调用走平台前端的路径和会话头、协议路径与块的翻译、宿主自己的传输层、翻译不了的块（12-10） |
| `lithe/bundles/providers.py` | effort 表改成单层（12-15）：`EFFORT_TIERS` / `EFFORT_EXTRA_TIERS` / `EFFORT_KNOBS` / `OFF_NEVER`；`_effort_fields`（knob + 档位 + 值 → `LLMConfig` 字段），`_cell_problem` / `_effort_problems`（导入时核对四档写全、格子的类型）；五张表的 `thinking` 行改成 `effort` 平表，共用的平表是 `_EFFORT_NONE`、`_EFFORT_DEFAULT_OFF`、`_EFFORT_NEVER`、`_THINKING_OFF`、`_ADAPTIVE`、`_ENABLE_THINKING`、`_LOW_HIGH_MAX`、`_OFF_ALONE`；`apply_preset` 第三层按 knob 渲染，`effort_levels` 返回可要的档位；各预设的 notes 同步 |
| `lithe/bundles/__init__.py` | 重新导出 `EFFORT_KNOBS`、`EFFORT_TIERS`、`OFF_NEVER`（12-15） |
| `examples/verify_vendors.py` | `check_preset_rows` 改问 `effort_levels` 给出的每个档位（12-15） |
| `tests/test_providers_bundle.py`、`tests/test_frontends_kimi_code_cn.py`、`tests/test_frontends_moonshot_cn.py` | 写法行的断言改成平表的（12-15）：四档写全、knob 的渲染、off 三态、折叠、`OFF_NEVER` 报错；净增 3 条 |
| `CHANGELOG.md`、`README.md`、本文档、`docs/handoff-2026-12-10.md` | 12-15 |
| `lithe/bundles/providers.py` | effort 表补齐（12-16）：`effort_by_family` / `effort` 两个键；共用的平表 `_EFFORT_FULL`、`_EFFORT_XHIGH`、`_EFFORT_ASKED_FULL`、`_NO_THINKING`、`_THINKING_ONLY`、`_SWITCH_ALONE`、`_OPENAI_NONE_MAX`、`_OPENAI_NONE_XHIGH`；`_ANTHROPIC_EFFORT_BY_FAMILY`、`_DASHSCOPE_BEIJING_READ` / `_ROWS`、`_OPENAI_EFFORT`、`_ZAI_EFFORT`、`_OPENROUTER_EFFORT`；`_effort_table` 条目 → 族 → 平台；`_family_problems`；DeepSeek 的表换成 `_LOW_HIGH_MAX` |
| `tests/test_providers_bundle.py` | 档位表补齐的断言（12-16）：族表、平台表、读文档来的表、只剩六个没有表；加 4 条 |
| `lithe/bundles/providers.py` | 撤回私有中转的预设（12-16）：删掉那张表、那个预设和只它用的常量；新增 `register_preset` 和 `_BUILT_IN`，模块说明补"宿主自己的端点"一段和用法，`__all__` 加 `register_preset` |
| `lithe/bundles/__init__.py` | 重新导出 `register_preset`（12-16） |
| `examples/verify_vendors.py` | 共用的 `_preset_path` 多一个 `provider` 参数、`_preset_config` 给 `responses` 预设补上被问的根地址（12-15，通用）；私有中转那一节换成通用的 `host_preset`（12-16）：`load_preset_module`、`host_root`、`_host_loop`、`host_check_gate`、`verify_host_preset`，`main` 的四个选项和分支 |
| `tests/test_register_preset.py` | 新增（12-16），10 条：注册后的读取、注册时的核对、存副本、内置名字不能替换、重复注册、内置表只指向公开厂商的域名、核对脚本的 `host_preset`、经运行时到达线路（非流式、流式）；为那个私有预设写的 14 条测试删除 |
| `tests/_fakes.py` | `mock_async_clients`：给自建 `httpx.AsyncClient` 的代码用的离线 HTTP（12-10） |
| `README.md`、`CHANGELOG.md` | 12-10：`providers`、`transports`、`vendors`、`images`、`documents` 五行跟上；Unreleased 另起一段 |
| `docs/plan-vendor-frontends.md` | 本文档（12-10）：第 0 节补预设改向的记录 |
| `lithe-cli`（另一个仓库） | 12-10：`config.py`、`profiles.py`、`agent.py`、`workbench/core.py`、`workbench/endpoints.py`、`workbench/settings.py`、`cli_parser.py`、`main.py`、`ttui_render.py`、`ttui/pickers.py`，加测试、README、CHANGELOG |
| `lithe/bundles/providers.py` | 12-10 下午：`_GO_CATALOG`、`_GO_CHECKED`、`_entries()`、`_ADAPTIVE_ROWS`、`_THINKING_OFF`、`_EFFORT_NONE`；Go 的条目由 5 个变成 26 个；模块说明和 Go 预设的 notes 跟上 |
| `lithe/transports/codecs/responses.py` | 12-10 下午：`input_file()`，内联 `file` 块译成 `input_file` |
| `lithe/transports/codecs/messages.py` | 12-10 下午：`document_block()`、`_data_url()`，内联 `file` 块译成 `document` |
| `lithe/bundles/documents.py` | 12-10 下午：模块说明（三种协议各自的文档块） |
| `lithe/transports/vendors/opencode_go.py` | 12-10 下午：文件说明补 12-10 的核对（逐个模型），路径一节指向预设的条目；代码没有改 |
| `examples/verify_vendors.py` | 12-10 下午：6 组新检查；`_runtime_loop` / `_gate_on` 可以按预设的配置、对指定模型跑门槛；顶部的说明跟上 |
| `examples/opencode_catalog.py` | 新增（12-10 下午）：读 Go 目录，打印表的行，`--check` 报告差异 |
| `tests/test_providers_bundle.py`、`tests/test_frontends_opencode_go.py`、`tests/test_documents_bundle.py`、`tests/test_transports_responses.py`、`tests/test_transports_anthropic.py` | 12-10 下午：条目与行、文档块的翻译、目录读取。新增 14 条，取代了 3 条旧测试（按旧数据写死的断言），净增 13 条；另改写了 2 条 |
| `CHANGELOG.md`、`README.md`、本文档 | 12-10 下午 |
| `lithe/bundles/providers.py`、`lithe/transports/vendors/dashscope_beijing.py`、`examples/verify_vendors.py`、`tests/test_providers_bundle.py`、`README.md`、`CHANGELOG.md`、本文档 | 12-10 下午（百炼）：两张表 `_DASHSCOPE_BEIJING_CATALOG` / `_DASHSCOPE_BEIJING_CHECKED`，86 个条目；`_entries()` 兼容不写协议的三元组；条目检查通用到任何预设，百炼一段加 `presets`；前端的文件说明补一句 |
| `README.md` | 12-10 晚：Quickstart 重写成"怎么用，加一个用 Preset 跑 Agent 的完整程序"；例子对 OpenCode Go 和百炼各实际跑过一遍 |
| `docs/handoff-2026-12-10.md` | 新增（12-10 晚）：给下一次对话的简短交接 |
| `lithe/bundles/providers.py` | 12-10 晚：`_DEEPSEEK_CATALOG` / `_DEEPSEEK_CHECKED`、`_MOONSHOT_CN_CATALOG` / `_MOONSHOT_CN_CHECKED`，7 个条目；两个预设的 notes 补上条目、输入模态、文档输入、别名和文档给的映射；模块说明补一段（这两家的第一张表是什么、模态读自哪里） |
| `examples/verify_vendors.py` | 12-10 晚：DeepSeek、Moonshot 两段各加一组 `presets` 检查（`ds_check_presets`、`ms_check_presets`、`_ms_preset_run`、`_ds_listed`）；共用的两个条目检查多两个参数（`run`、`models`），根地址不带路径时的路径判断改对；新增 `_preset_against_catalog`（表和目录对照）；两段的 `catalog` 检查各多两条（条目的上限或上下文长度、输入模态，对照目录）；模块说明和 `main` 的提示跟上 |
| `tests/test_providers_bundle.py`、`tests/test_frontends_deepseek.py`、`tests/test_frontends_moonshot_cn.py` | 12-10 晚：两张表读成的条目、写法行、条目经预设到达线路（上限、`off` 说成 `none`、Kimi 不发上限）。新增 6 条，1326 → 1332 |
| `README.md`、`CHANGELOG.md`、本文档、`docs/handoff-2026-12-10.md` | 12-10 晚 |
| `examples/verify_vendors.py` | 12-10（发版后）：`check_preset_rows` 的 `empty` 参数，Moonshot 一段的 `MS_EMPTY_CHAIN`；模块说明补一句两组检查已在真端点上跑过 |
| `lithe/bundles/providers.py`、`tests/test_providers_bundle.py`、`CHANGELOG.md`、本文档、`docs/handoff-2026-12-10.md` | 12-10（发版后）：两张表前的注释和两个预设的 notes 写上在线核对的结果（模态与在线目录一致、`max_tokens: 393216` 被两个模型接受、关掉思考后回复的样子），测试里钉住的 notes 字样跟上；`CHANGELOG` 另起 Unreleased；0.1 状态表里四行过时的"未提交"改成已发布 |
| `lithe/wire.py` | 12-13：`user_agent()`、`name_request()`；`bearer_headers` 多一个 `client` 参数，在没有别人命名请求时加上 `User-Agent: lithe/<版本>` |
| `lithe/transports/anthropic.py`、`openai_chat.py`、`openai_responses.py` | 12-13：`anthropic_headers` 多一个 `client` 参数；六个调用点把 `client` 传给请求头构造函数 |
| `lithe/transports/vendors/opencode_go.py` | 12-13：去掉自己加 `User-Agent` 的那段（名字现在是所有前端共用的），模块说明跟上 |
| `lithe/bundles/documents.py` | 12-13：`/files` 上传也带内核的名字（`name_request`） |
| `lithe/__init__.py`、`lithe/context.py`、`lithe/runtime/config.py` | 12-13：顶层导出 `user_agent`；`AgentContext` 的说明改成"每个前端都发"；`default_headers` 的说明写上它会盖过内核的 `User-Agent`；版本号 0.4.0 → 0.4.1 |
| `lithe/transports/vendors/kimi_code_cn.py` | 新增（12-13）：`KimiCodeCnTransport`、`chain_of`、`outbound`；文件头写明每条规则读自文档、没有向端点问过。12-24：文件说明写上 K3.2 Flash 也关不掉思考，和 12-24 重读的三页；代码没有动 |
| `lithe/transports/vendors/__init__.py` | `FRONTENDS` 加 `kimi_code_cn`（12-13）；模块说明从"四家"改成"五家"，写明这一家是读文档入库的例外 |
| `lithe/bundles/providers.py` | 12-13：`_KIMI_CODE_CN_CATALOG` / `_KIMI_CODE_CN_ROWS`、`_EFFORT_LOW`；`kimi_code_cn` 预设；模块说明补一句。12-24：两张表各加 `k3.2-flash` 一行（排在最前，照页面的顺序），表前的注释和预设的 notes 跟着改 |
| `examples/verify_vendors.py` | 12-13：`UNASKED`（读文档入库、没有脚本化核对的前端），`kimi_code_cn` 列在其下 |
| `tests/test_user_agent.py`、`tests/_conformance.py`、`tests/test_frontends_conformance.py`、`tests/test_frontends_opencode_go.py`、`tests/test_frontends_kimi_code_cn.py`、`tests/test_providers_bundle.py` | 12-13：名字上线路的规则（宿主的头、宿主命名的客户端、感知调用、上传）；一致性测试多记 `user_agent`、多第 7 条行为、多一个合成样本包；Kimi Code 前端的单元测试；预设清单加上 `kimi_code_cn`。1332 → 1525。12-24：`test_frontends_kimi_code_cn.py` 的条目测试和上线测试带上 `k3.2-flash`，没有新增测试，1805 → 1805 |
| `README.md`、`CHANGELOG.md`、本文档、`docs/handoff-2026-12-10.md` | 12-13：`wire`、`transports`、`vendors`、`providers` 四行跟上；Unreleased 成为 0.4.1 一节 |
| `lithe/bundles/sandbox.py` | 12-14：`_timeout_mark` / `_TIMEOUT_MARK`；`_PENDING_INLINE`（ContextVar）、`_InlineScript`、`_write_inline` / `_drop_inline`、`_with_pythonpath`；`CodeRunner.run_code` 按脚本运行，`run_file` 多 `argv`，`_full_argv` 绑定内联脚本并设 `PYTHONPATH`，`_execute` 给直通后端设 `PYTHONPATH`、返回多 `timeout`；`register_code_tools` 多 `long_runs=`，超时的结果和两个工具的描述重写 |
| `tests/test_sandbox_bundle.py` | 12-14：traceback 带源码行；临时文件在工作区之外、运行后删除；cwd 仍可 import；`__file__` 与 stdin；`run_file` 的 `argv`（runner 和工具）；超时的结果；描述里的时限和工作目录；bwrap 命令行里的绑定（普通、宿主包过 tail 的、并发两个调用）。1525 → 1536 |
| `README.md`、`CHANGELOG.md`、`lithe/__init__.py`、本文档、`docs/handoff-2026-12-10.md` | 12-14：`sandbox` 一行跟上；`CHANGELOG` 新增 0.4.2 一节；版本号 0.4.1 → 0.4.2 |

### 0.4 第 5 批的收尾记录（2026-12-09）

12-08 列出的七项都已关闭：

1. `mypy` 的那一处已改：先赋给标注了 `TransportResult` 的变量再返回。
2. 一致性测试的 7 个失败已修，都在测试侧。`wire_tool_result` 改用 `i.get("type")`；流式运行从 SSE 样本里取调用 id（`_conformance.call_of_stream`）；样本里补了 `step1_with_reasoning_sse`，是 `text_sse` 的推理项事件拼在 `step1_sse` 的函数调用事件之前。
3. `examples/verify_vendors.py` 已写。
4. 发版门槛已跑，见 0.5。
5. `OpenCodeGoTransport` 的单元测试已写。
6. `README.md`、`CHANGELOG.md` 已同步。
7. 等 0.6 节的决定：当时是四项，现在是 0.6 节末尾那张清单（十五项：Moonshot 那一轮在下午加了四项）。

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

**Moonshot（Kimi 开放平台），中国大陆**，2026-12-09 下午，根地址 `https://api.moonshot.cn/v1`，路径 `/chat/completions`，模型 `kimi-k3`、`kimi-k3.1-pro`（目录里另有 `kimi-k2.6`、`kimi-k2.7-code`、`kimi-k2.7-code-highspeed`，只在回传规则和 K2 自己的开关上问过）。先用临时脚本探测九轮（`recon0` 到 `recon7`，外加一轮 `recon2b`），把结论写成 `examples/verify_vendors.py moonshot_cn` 的检查之后再跑：第一遍 149 项过、7 项失败，失败都在检查代码和限速处理里（见本表之后）；改完之后的完整一遍（12-09 晚，31 分钟）是 **151 项全过、0 失败，另有 7 项只记录不判定**；那一遍里也遇到了 `engine_overloaded_error`，门槛的重试把它等过去了（见 0.10）。一个完整运行 150 多条检查，实测 23–31 分钟（按每分钟 3 个请求、每个模型并发 1 的步调；遇到引擎过载会更久）。

| 事项 | 结果 |
| --- | --- |
| 平台 | 密钥属于中国大陆平台：同一个 key 在国际平台根地址 `https://api.moonshot.ai/v1` 上是 401 `invalid_authentication_error`；`api.kimi.com`、`api.kimi.ai` 上没有这个 API（404 nginx）。`/chat/completions` 不带 `/v1` 是 404 `url.not_found` |
| 认证 | Bearer；`x-api-key` 也收；不带是 401 `incorrect_api_key_error`（`Incorrect API key provided`）；错的 key 是 401 `invalid_authentication_error`（`Invalid Authentication`） |
| 模型目录 | `GET /v1/models` 要带密钥（不带 401）；这个账号列五个：`kimi-k3`、`kimi-k3.1-pro`、`kimi-k2.6`、`kimi-k2.7-code`、`kimi-k2.7-code-highspeed`。K3 系列每条 `context_length` 1048576、`reasoning_efforts.valid_efforts` 是 low/high/max、`default_effort` 是 max；K2 系列 262144，没有 effort 字段 |
| 思考 | 五个模型默认都思考（回复带 `reasoning_content`）。K3 系列：`reasoning_effort` 取 low/high/max（默认 max）；目录没列的取值（minimal、medium、乱填、空串）也是 200 且照常思考；关闭思考用 `reasoning_effort: "none"` 或 `thinking: {"type": "disabled"}`（文档说 K3 不支持 `thinking`，实测就是开关）；`low` 配 `disabled` 六次都是关；`enabled` 配 `none` 六次里五次开、一次关（只记录）。`kimi-k2.6`：两种关闭写法都行（200，无链）；`kimi-k2.7-code` 两个变体：两种都 400 `invalid thinking: only type=enabled is allowed for this model` |
| 回传边界 | **没有模型要求回传，也没有模型拒绝回传**。工具调用之后那一轮：不带链、带原链、带空串、带 `null`、带伪造的链、带端点没生成过的轮，都是 200；`reasoning_content` 是列表（不是字符串）是 400。读不读看 `prompt_tokens`：发回去的链计入输入——`kimi-k3` 285 → 324、`kimi-k3.1-pro` 272 → 304、`kimi-k2.6` 111 → 158、`kimi-k2.7-code` 112 → 153、`kimi-k2.7-code-highspeed` 112 → 144；空串和 `null` 不计入（272 / 272）。不带 `tools` 的追问里同样计入；一轮两次调用同样；`thinking.keep`（k2.6）设不设 token 数一样；关闭思考时发回去的链不进上下文（198 / 198） |
| `tool_choice` | 内核发 auto / none，都是 200；K3 上 required 也是 200 并调用；K2 三个模型 required 是 400 `tool_choice 'required' is incompatible with thinking enabled`；指定工具在五个模型上都是 400 `tool_choice 'specified' is incompatible with thinking enabled` |
| 固定采样参数 | `temperature` 只接受 1.0（`kimi-k2.6` 关闭思考时 0.6）、`top_p` 只接受 0.95、`n` 只接受 1、`presence_penalty` / `frequency_penalty` 只接受 0；别的值是 400，如 `invalid temperature: only 1 is allowed for this model` |
| 输出上限 | `max_tokens`（文档标为弃用）和 `max_completion_tokens` 都被遵守：设成 1 都是 200、`finish_reason=length`、正文为空；`max_tokens: 0` 当作不设；2,000,000 不被拒。上限包含推理 token：默认强度下设 8 / 24 / 48，两个 K3 模型都是 `length`、正文为空、没有工具调用 |
| 流式 | 标准 chunk：`reasoning_content` 的 delta 在 `content` 之前（内容之后还有一个空字符串的 reasoning delta）；finish chunk 的 `usage` 在 choice 里；带 `stream_options.include_usage` 时末尾另有一个 `choices: []`、顶层 `usage` 的 chunk，不带时没有；`[DONE]` 结束。工具调用是标准碎片（index、id、function.name/arguments）。`stream_options` 配 `stream: false` 是 200（被忽略） |
| 用量 | `prompt_tokens`、`completion_tokens`、`total_tokens`、`completion_tokens_details.reasoning_tokens`、`prompt_tokens_details.cached_tokens` / `cache_write_tokens`（命中时另有顶层 `cached_tokens`） |
| 提示缓存 | 隐式、按前缀、256 token 一块：一个 919–938 token 的提示读到过 768。命中时有时无，和百炼一样：写后 20 秒、40 秒各见过一次读到 0，更晚的读又命中，所以命中只记录、不判定。换一个 `prompt_cache_key`、或者不带，在命中过的那些次里都照样命中，所以这个字段分不开缓存。`prompt_cache_options.ttl` 取 5m / 1h，别的值是 400 `must be 5m or 1h`（这一条判定） |
| 请求字段 | 未知顶层字段、消息里的未知字段被忽略；空 `messages` 是 400 `must not be empty`；不存在的模型是 404 `resource_not_found_error`；内联 `file` 块是 400 `invalid part type: file` |
| 限速 | 这个账号每个模型每分钟 3 个请求（429 `rate_limit_reached_error`，带 `Retry-After: 26`–`29`）、并发 1（429 `… Concurrency rate limit, limit: 1`，带 `Retry-After: 3`）；另有 `engine_overloaded_error` 429。限速的正文里有组织、项目、密钥的名字 |
| 发版门槛 | `transport="moonshot_cn"` 经 `AgentRuntime` 跑真实的多轮工具循环，`kimi-k3` 与 `kimi-k3.1-pro`、流式与非流式各一次，都是 `done`：一次工具调用，两个请求（遇到 429 重试时是最后一个请求），Bearer，工具结果之后那一个请求带的链与第一个回复给的链摘要一致。兜底前端的对照：同一个循环换 `transport="chat"` 也是 `done`，第二个请求的助手轮不带链——端点不要求 |
| 重录样本 | `--record` 录了一份六个回复的样本，拿它跑离线一致性测试，全过 |

第一遍里那 7 项失败：4 项在检查代码里——指定工具的 `tool_choice` 和 `none` 的检查忘了把 `tool_choice` 放进请求体（探测时问过、得到过 400，写成检查时漏了）；3 项在限速处理上——发版门槛的 runtime 循环发请求时，同一模型的另一个检查还在飞行中，撞上并发限制（`Concurrency rate limit, limit: 1`），内核自己重试时又撞上 RPM。改法是给 Moonshot 一段加按模型的飞行锁（每个请求整段持有；门槛循环也持有，并按两个请求加一次 429 重试预留三个名额），门槛遇到 429（含 `engine_overloaded_error`）整轮再问，最多四轮、每轮间隔 45 秒；缓存检查里跳过一格（写入要时间才可读）。

没验证的：国际平台；这个平台另外提供的 Responses 兼容接口和 Anthropic Messages 兼容接口（前端只讲 chat-completions）；图像、视频、文件输入；JSON 模式和结构化输出；上下文超限的报错；目录里那天的五个模型以外的模型。

**OpenCode Go**，2026-12-10 下午，同一根地址。上午只用密钥读了目录，没有调用；下午维护者提供了 Go 的密钥。做法照先例：先用临时脚本探了两轮，把结论写进预设的条目和 `examples/verify_vendors.py` 的新检查，再跑：新检查 **108 项全过、0 失败**，原有的 13 组 **57 项照过**。两轮探测约 600 个请求：第一轮把 30 个文本模型各放在它原生的路径上（原生路径不是 chat 的另在 chat 上问一遍），逐项问默认行为、输出上限、取值、各档、关闭思考和图像，540 个请求、289 秒，没有遇到 429；第二轮补 Claude 的图像（第一轮探测脚本的 `media_type` 拼错，400 是脚本的问题，不是网关的）、`hy4` 和 `longcat-2.5` 的颜色、三种路径上的文档。

| 事项 | 结果 |
| --- | --- |
| 模型 | Go 目录 37 个：chat 17、responses 7、messages 6、interactions 1、systemone 3、embeddings 3；按量根地址 116 个（12-09 是 115）。这个账号调不了 5 个：`muse-spark-1.2-contributor`、`muse-spark-1.3-contributor`、`muse-ember-1.1-free`、`beam-contributor` 都是 403 `RegionError: This model is not available in your country`，`iceman-contributor-free` 是 400（每个服务方都会拿请求数据训练，要先在隐私设置里允许）。`gemini-4-argon` 的原生接口是 interactions，chat 路径上能调 |
| 默认思考 | 不带任何参数时，26 个里多数带推理。默认不思考的只有 `mimo-v2.6-flash` 和 Messages 路径上的 `minimax-m3`（同一个 `minimax-m3` 在 chat 路径上默认思考，链以 `<think>` 内联在 `content` 里）。`claude-haiku-5-5` 默认是 adaptive：简单问题 0 个思考 token，要算的题 138–157 个，回复里是一个空的 thinking 块加签名 |
| 输出上限 | 26 个模型在各自路径上把目录的输出上限当作 `max_tokens` 发过，都是 200。超出一倍：`claude-haiku-5-5` 400 `max_tokens: 256007 > 128000, which is the maximum allowed number of output tokens for claude-haiku-5-5`；`minimax-m3.1-flash` 400（`does not support max tokens > 524288`）、`minimax-m4` 400（`> 262144`）、`mimo-v2.6-pro` 400（`at most 131072`）、`glm-5.4` 400（`Allowed values: [1,131072]`）、`qwen3.7-plus` 400（`Range of max_tokens should be [1, 131072]`，目录写的是 65536）、`longcat-2.5` 400（`not less or equal to 262144`）、`glm-5.3` 400（正文只说 `the request is invalid`）；其余 200，网关自己不校验 |
| 上限是否被执行 | 把 `max_tokens` 设成 5 或 16。**不理会**的：`grok-4.7`（两条路径）、`qwen3.8-max`（chat）、`qwen3.7-plus`（两条路径），照常答完。**只截正文、不截思考**的：`qwen3.8-flash`（chat）以 `length` 结束，275 个输出 token 里 269 个是思考；`deepseek-v4-pro` 没被截断（162 个 token 里 158 个是思考，正文在 5 个以内），多半也是这一类。其余都以 `length` / `max_tokens` / `incomplete` 截断：chat 上 deepseek-v4.1-flash、glm-5.3、glm-5.3-flash、glm-5.4、kimi 两个、minimax-m3、minimax-m3.1-flash、minimax-m4、mimo 两个、hy4 两个、step-5、longcat-2.5、qwen4-max、gemini-4-argon、subq-savant；Responses 上 gpt 两个、subq-savant；Messages 上 claude、qwen3.8-flash、qwen3.8-max、qwen4-max。Messages 上的 `minimax-m3` 答案只有 4 个 token，判断不了 |
| 取值（乱填一个值时端点自己的话） | 原生不是 chat 的模型走 chat 时由网关校验：`reasoning_effort: expected none, minimal, low, medium, high, xhigh or max`（grok、subq-savant、gemini）；这些模型上 `reasoning` 对象、`thinking`、`enable_thinking` 是 400 `cannot be represented by openai-responses; use scoped provider_options when the destination has an equivalent option`（gemini 是 `…by google`）。其余由上游说：Qwen（chat）`'none', 'minimal', 'low', 'medium', 'high', 'xhigh', 'max'`（qwen3.7-plus 到 xhigh，qwen4-max 多一个 `'off'`）；Qwen、minimax 在 Messages 上 `output_config.effort` 是 `low, medium, high, xhigh, max`（目录只给 Qwen 列了 low/medium/xhigh，给 qwen4-max 列了 low/high/xhigh）；claude 是 `'low', 'medium', 'high', 'xhigh' or 'max'`；gpt 两个是 `'none', 'minimal', … 'max'`，但 `minimal` 在它们自己是 400 `unsupported_value`；mimo-v2.6-pro 是 `'none', 'low', 'medium' or 'high'`；glm-5.4 的 400 直接说 `Model does not support disabling thinking. Please use low, high, or max.`。乱填也 200（不校验、照常思考）：chat 上的 `reasoning_effort` 对 deepseek-v4.1-flash、kimi-k3、kimi-k3.1-pro、step-5、longcat-2.5 |
| 关闭思考 | `reasoning_effort: "none"` 关掉的：deepseek 两个、glm-5.3、glm-5.3-flash、kimi 两个、mimo-v2.6-pro、hy4 两个、step-5、qwen 四个（chat）、gpt 两个、gemini-4-argon。`none` 关不掉的：`minimax-m3`（chat）、`minimax-m3.1-flash`、`minimax-m4`、`longcat-2.5`、`glm-5.4`、`grok-4.7`（none、minimal 都照常思考）、`subq-savant-1.4-free`（400 `Thinking cannot be disabled for this model.`）。`thinking: {"type": "disabled"}` 关掉的：deepseek 两个、glm-5.3、glm-5.3-flash、kimi 两个、mimo 两个、hy4 两个、step-5、longcat-2.5、qwen 四个（两条路径都是）、minimax-m3（chat）和 claude（Messages）；对 minimax-m3.1-flash、minimax-m4、glm-5.4 无效；对 `minimax-m3` 在 Messages 上是多余的（默认就关）。`enable_thinking: false` 只对 Qwen、glm-5.3-flash、mimo-v2.6-flash 有效。`hy4`、`hy4-flash` 还接受字面的 `off` |
| Messages 路径的细节 | claude：手动预算 400（要求 `thinking.type.adaptive` 加 `output_config.effort`，12-08 已知）；adaptive 加 `output_config.effort` 的五档都 200；`thinking.type: disabled` 200 且不思考。Qwen：默认思考，链以 thinking 块回来；手动预算、adaptive 加档位都 200；`thinking.type: disabled` 和 `output_config.effort: none` 都关掉。`minimax-m3`：默认不思考，`output_config.effort` 单发无效，adaptive 加档位和手动预算都开 |
| 各档的差别 | 同一道题上推理 token 的数量随档位有涨有落，噪声大，只记录不判定。涨势看得出的大致有：gpt-5.6-luna（low 63、medium 59、high 83、xhigh 125、max 110）、deepseek-v4.1-flash（low 94、high 127、max 282）、gemini-4-argon（low 114、medium 140、high 826、xhigh 701、max 1323） |
| 图像 | 一张 64×64 的纯色 PNG，按内核自己的块形状发（chat 的 `image_url`、Responses 的 `input_image`、Messages 的 base64 `source`）。目录说收图像的模型都答出 Red：claude（Messages）、gpt 两个、grok（两条路径）、kimi 两个、qwen 四个、minimax 三个、deepseek-v4.1-flash、glm-5.3-flash、glm-5.4、mimo 两个、hy4-flash、step-5、subq-savant、gemini。`longcat-2.5` 四张全错（红→blue、蓝→gray、黑→pink、白→Yellow）；`hy4` 七张对五张（红说成 Blue 一次，红蓝上下图没答出来）。经内核的图像工具（`analyze_image`）在三条路径上各试一次，都是 Red |
| 文档 | 一页手写的 PDF（618 字节，一行 Helvetica：`Receipt 7315: workshop fee. Total 420 yuan.`）。Messages 的 `document` 块：claude、gpt-6-luna、qwen3.8-flash 都读出；Responses 的 `input_file` 加 `file_data`：gpt-6-luna、gpt-5.6-luna、claude 都读出；chat 的内联 `file` 块：claude、gpt-6-luna、qwen3.8-flash、gemini-4-argon 读出，`kimi-k3` 是 400 `file content parts are not supported here; send the image as an image_url part`；chat 的 `image_url` 里放 PDF 的 data URL，claude 也读出。`file_id` 引用：Responses 是 400 `uploaded files aren't available through OpenCode; send the file's data or URL instead`，chat 是 400 `expected an object`。`POST /openai/v1/files` 是 404。经内核的文档工具（`analyze_document`）在 Messages、Responses、chat 上各读过一次，答案都对 |
| 用量 | 三条路径的 `usage.opencode.tokens.reasoning` 都在；它在 Messages 路径上看不见 Qwen 的思考（思考块回来了，计数是 0），所以判断"关没关"要同时看回复体。Messages 上 claude 的 `output_tokens_details.thinking_tokens` 有值，Qwen 的没有。额度：探测两轮合计约 1.3（`usage.opencode.allowance` 的累计），粗探一轮里 gemini-4-argon 和 grok-4.7 两个模型占一半以上；之后新检查那一遍和重跑原有检查没有单独记账，估计 0.6 左右；全天合计约 1.9。读不到余额，这个数占套餐的多大一部分没有核对 |
| 网关对非原生字段的话 | 一个原生是 Responses 的模型走 chat 时，`reasoning: {"effort": …}`、`thinking`、`enable_thinking` 都被拒，正文教人用 scoped provider_options；原生是 chat 的模型走 chat 时，这三个字段被转给上游 |

没验证的：这个账号被拒的 5 个模型；音频、视频输入；条目里没写文档方言的模型读不读文档；按量根地址除 402 之外的行为；Anthropic 官方端点。

**百炼（DashScope），北京地域**，2026-12-10。上午只读了公开的文档和 models.dev；下午维护者提供了北京地域的密钥，做法照 Go：先列目录、分出对话模型，再用临时脚本逐个问（88 个模型、1558 个请求、1040 秒，并发 4，没有遇到 429），把结论写进条目和 `presets` 检查之后经内核跑：**168 项全过、0 失败**（第一遍 166 过、11 败，见下表）。文档的说法记在前面的表里，端点的答案记在后面。

| 事项 | 文档怎么说 |
| --- | --- |
| 模型分类 | "选择模型"一页分：文本生成、视觉理解、决策模型、图像与视频生成、3D 模型生成、世界模型、语音（识别、合成、理解、打标、生成、语音转语音）、向量与重排序、全模态。文本生成里推荐的除千问外还有 DeepSeek（`deepseek-v4-pro-0813`、`deepseek-v4.1-flash-1017`）、Kimi（`kimi-k3.1-pro`、`kimi/kimi-k3.1-pro`）、GLM（`glm-5.4`、`ZHIPU/GLM-5.4`）、MiniMax（`MiniMax/MiniMax-M4`、`MiniMax-M3.1-Flash`）、`mimo-v2.6-pro-ultraspeed`、`stepfun/step-5`、`antdigital/Ling-3.1-flash`、`Xing/Xing4.1-Preview` |
| 每个模型一页 | 有"推理服务供应商"（`deepseek-v4.1-flash` 是阿里云百炼）、分地域的"模型能力"表（北京地域：输入 Text、Image，输出 Text，Function Calling 支持）、"上下文限制"表（最大输入 1000000、最大输出 393216、上下文长度 1000000、思考模式下的两个相同、最大思维链长度 393216）、限流（北京是动态限流，按月消费分档），快照版本各有一份 |
| 思考模式 | "深度思考"一页按模型列了三种：混合思考（`enable_thinking` 按请求开关）、仅思考（关不了）、以及默认开还是关。千问 3.5–3.8 的商业版和开源版、qwen4 两个都是混合思考、默认开启；`qwen3.8-2.4t-a95b`、`qwen3.7-max-preview`、`qwen3.7-max-2026-05-17` 仅思考；`qwen-plus`、`qwen-flash` 及快照默认关闭。Kimi：百炼部署的 `kimi-k3`、`kimi-k3.1-pro` 混合、默认开启，`kimi-k2.6`、`kimi-k2.5` 默认关闭，`kimi-k2.7-code` 仅思考；月之暗面部署的 `kimi/kimi-k3`、`kimi/kimi-k3.1-pro`（含 highspeed）、`kimi/kimi-k2.7-code`（含 highspeed）**都是仅思考**。DeepSeek：百炼部署的 `deepseek-v4.1-flash`、`deepseek-v4-pro` 混合、默认开启，蒸馏的 r1 仅思考；硅基流动和快手万擎（`vanchin/`）部署的默认关闭，r1 仅思考。GLM：`glm-5.3` 仅思考，`glm-5.2`、`glm-5.1`、`glm-5` 混合、默认开启。MiniMax：`MiniMax/MiniMax-M4`、`MiniMax-M3.1-Flash` 仅思考，可用 `reasoning_effort` 调 low / medium / high / xhigh / max；`MiniMax/MiniMax-M3` 用 `thinking` 参数（adaptive 或 disabled）。Stepfun 三个仅思考；Ling、Xing 混合、默认开启 |
| 和 12-09 实测对得上的 | `qwen3.8-flash`、`qwen3.5-27b`、`kimi-k3`、`deepseek-v4.1-flash` 默认开启、可关；`qwen-plus` 默认关闭。对不上或文档没说的：`glm-5.3` 文档说仅思考，实测的取值表是 low / high / max，关没关没有问过（下午问了：关不掉） |

端点在 2026-12-10 下午是怎么答的：

| 事项 | 结果 |
| --- | --- |
| 目录 | `GET /compatible-mode/v1/models` 要带密钥，197 个条目，只有 `id`、`object`、`created`、`owned_by`（都是 `system`）。逐个发一句"Reply with exactly: hi"：**88 个应答 chat**；40 个第三方 id（`MiniMax/`、`ZHIPU/`、`kimi/`、`stepfun/`、`vanchin/`、`Xing/`、`antdigital/`、`xiaomi/`、`unisound/`）是 400 `The product is not activated`；实时语音、生图、向量、重排、翻译和早已下线的 qwen1.5 系列各有各的拒绝（400、403、404、500）；`qwen-max-1201` 是 429 |
| 输出上限 | 拒绝超限值时端点自己说范围：`Range of max_tokens should be [1, 131072]`（qwen3.8-flash）、`[1, 32768]`（qwen-plus）、`[1, 1048576]`（kimi-k3）。八个模型什么都不校验，一千万和零都收：kimi-k3.1-pro、deepseek-v4-pro、deepseek-v4-flash-0731、qwen4-max、qwen4-35b-a3b、glm-5、glm-5.1。`deepseek-v4.1-flash`（含 `-1017`）和 `deepseek-v4-pro-0813` 只在零上被拒，说的是 `[1, 393216]`，与文档一致。`kimi-k3.1-pro` 在零上说的是 `[1, 2000]`，不是上限，取 models.dev 的 1048576。三个角色模型一千万时说 `[1, 131072]`，真发这个值却被拒：`qwen-flash-character` 是 `[1, 4096]`，另两个是 `[1, 32768]`——经内核跑第一遍时才发现 |
| 取值（乱填时端点的话） | Qwen 3.5–3.8、Kimi K2.5、K2.6、K3、qwen3-vl-plus：`none` 到 `max`；`deepseek-v4.1-flash` 多一个 `ultra`；`deepseek-v4-pro`、`deepseek-v4-flash-0731`、`glm-5.3`、`glm-5.3-prime`、`glm-5.4` 没有 `none`；qwen4 两个多一个 `off`，而且 `off` 关得掉。qwen-plus 一族、qwen-flash 一族、qwen-mt、qwen-long、qwen-max、qwen3-coder-flash、gui-plus、qwen3.5 的 omni 不读这个字段 |
| 关闭思考 | `reasoning_effort: none` 关得掉的是取值表里有 `none`、又默认思考的那 38 个。`thinking: {"type": "disabled"}` 和 `enable_thinking: false` 在 Qwen、DeepSeek、Kimi 上都关得掉，包括没有 `none` 的 `deepseek-v4-pro`、`deepseek-v4-flash-0731`；读 `thinking` 对象的模型乱填 type 得到 `'type' must be in ["enabled", "disabled", "auto"]`。只能思考的模型：glm-5.3、glm-5.3-prime、glm-5.4、kimi-k2.7-code 三种写法都照常思考；qwen3.8-2.4t-a95b、qwen3.7-max-preview、qwen3.7-max-2026-05-17、MiniMax-M2.5 是 400 `The value of the enable_thinking parameter is restricted to True.` |
| 默认不思考的 | qwen-plus 一族（`qwen-plus-2025-01-25`、`-2025-04-28`、`-2025-11-05` 连 `enable_thinking: true` 也不思考）、qwen-flash 一族、kimi-k2.5、kimi-k2.6、gui-plus、qwen-mt、qwen-long、qwen-max、qwen3-coder-flash、qwen3.5 的 omni、角色和 OCR 模型、tongyi 三个。其中读 `reasoning_effort` 的只有 kimi-k2.5、kimi-k2.6、qwen3-vl-plus 和几个 OCR、GUI 模型，档位原样发就思考 |
| `thinking_budget: 50` | 多数思考模型正好不超过 50 个推理 token（Qwen、Kimi K2、GLM、deepseek-v4-pro）；kimi-k3、kimi-k3.1-pro 是 400 `Parameter thinking_budget is not supported.`；`gui-plus-2026-02-26` 乱填档位得到 `The thinking_budget parameter must be a positive integer and not greater than 0` |
| 图像 | 一张 64×64 的纯色 PNG，47 个答出 Red（Qwen 3.5–3.8 的多数、qwen4 两个、Kimi、DeepSeek V4.1 Flash 两个、qwen-vl-ocr、gui-plus、omni）。文本模型（deepseek-v4-pro 一族、MiniMax-M2.5、qwen3.8-2.4t-a95b、qwen-plus、qwen-flash、qwen3-coder-flash）是 200 但没有答出颜色；GLM 5.1–5.4、qwen3.7-max 一族、qwen-mt、qwen-long、角色模型是 400。没有答出颜色的都不声明图像 |
| 经内核 | `presets` 检查：86 个条目各经 `AgentRuntime` 问一次，82 行写法各问一次。第一遍 166 过、11 败：三个角色模型的 `max_tokens` 被拒（见上），`qwen-deep-research-2025-12-15` 回复里没有 `choices`，`qwen-deep-search-planning` 回空，`tongyi-xiaomi-analysis-flash` 开思考后回空。改完重跑 168 项全过 |
| 花费 | 百炼按量计费。这一轮约 1900 个请求，每个提示和输出都很小；没有查余额，实际花了多少没有量 |

**DeepSeek 官方、Moonshot（Kimi）的条目**，2026-12-10 晚。这一轮**没有在线核对**：维护者说图像、文档输入这类问题查官网文档就行，不为它花密钥。条目里的数值和开关都是 12-09 的实测（见上面两张表）；输入模态读的是文档，读到的页面记在下表里，端点没有被问到。经内核的 `presets` 检查已经写好，用替身端点离线干跑了五个场景，写的时候对着真端点还没有跑过（发版后跑过，见下面的记录）。

| 事项 | 文档怎么说（2026-12-10 读） |
| --- | --- |
| DeepSeek 的页面 | `api-docs.deepseek.com` 的模型与价格（`/zh-cn/quick_start/pricing`）、Chat Completions API（`/zh-cn/api/create-chat-completion`）、获取模型列表（`/zh-cn/api/list-models`）、图像理解、文件解析、Files API、思考模式（`/zh-cn/guides/` 下的 `vision`、`document_parsing`、`files_api`、`thinking_mode`）、更新日志（`/zh-cn/updates`）。每个页面地址后加 `.md` 可以直接取 Markdown |
| DeepSeek 的模型 | `deepseek-flash` 是 DeepSeek-V4.1-Flash-1017，`deepseek-v4-pro` 是 DeepSeek-V4-Pro-0813；上下文 1M，最大输出 384K；图像理解一栏：flash 支持，v4-pro 不支持。`GET /models` 的示例每个模型带 `input_modalities`（flash `["text", "image"]`，v4-pro `["text"]`） |
| DeepSeek 的 `max_tokens` | 取值 1 到 384K（393216）；不设时非思考模式默认 8K，思考模式默认 64K（`reasoning_effort` 为 `max` 时 128K）；输入加输出的总长受上下文长度限制 |
| DeepSeek 的 `reasoning_effort` | `none` / `low` / `high` / `max`；为兼容旧软件，minimal 映射为 low，medium、xhigh 映射为 high，ultra 映射为 max；默认 high。端点 12-09 的 422 列的是八个原值，两边相容 |
| DeepSeek 的图像 | `image_url` 块，`url` 是 http(s) 网址（最多 8192 字符）或 base64 data URL；JPEG、PNG、GIF、WebP，按文件内容判断格式；可选 `detail`（low 把图缩到 512×512，high、original、auto 保留原图）；每张图最多 1024 个 token。图片可以出现在 user、system、tool 消息里，assistant 消息里是 400 |
| DeepSeek 的文档 | 两步：上传到 Files API（`POST /files`，`purpose` 取 `text_recognition` 只取文字，或 `rich_layout_recognition` 连图一起给模型；每 1,000 页 1.5 元；纯文本、表格、电子书用 `user_data`，不计费），再在对话的 user 消息里用 `{"type": "file", "file_id": "file-api-..."}` 引用。只有 `deepseek-flash`。"需要解析的文档只能通过 `file_id` 引用，不支持在请求中直接传入文件内容或文件的 URL"；以 `user_data` 上传 PDF、Word、PowerPoint 是 400 |
| DeepSeek 的旧名 | 更新日志：`deepseek-v4-flash`、`deepseek-v4-flash-vision-exp` 仍可调用，请求路由到 V4.1 Flash；`deepseek-chat`、`deepseek-reasoner` 说好 2026-07-24 停用（12-09 实测仍能调，由 `deepseek-flash` 应答） |
| Moonshot 的页面 | `platform.kimi.com/docs`（`platform.moonshot.cn/docs` 是同一套）：模型列表、模型参数参考、Chat Completions API、列出模型、配置 Kimi 视觉模型、思考模型、Kimi K3 与 K3.1 Pro 的快速开始、文件问答、上传文件。`llms.txt` 是全部页面的索引，地址后加 `.md` 取 Markdown |
| Moonshot 的模型 | 多模态模型：`kimi-k3.1-pro`、`kimi-k3.1-pro-highspeed`、`kimi-k3`。`kimi-k2.7-code`、`kimi-k2.7-code-highspeed`、`kimi-k2.6`：已停止向新注册用户提供，11 月 1 日前注册的用户仍可继续使用，预计 2026 年 12 月底全面下线 |
| Moonshot 的输入模态 | 视觉指南：`kimi-k3.1-pro` 和 `kimi-k3` 支持文本、图片与视频输入。总览：K3、K2.7 Code 和 K2.6 均支持文本、图片与视频输入。`GET /v1/models` 的每个模型带 `context_length`、`supports_image_in`、`supports_video_in`、`supports_reasoning` |
| Moonshot 的图像 | `image_url` 块，`url` 是 base64 data URL 或 `ms://<file-id>`（上传时 `purpose="image"`），"不支持公网图片 URL"；jpeg、png、gif、webp、bmp、heic、heif，SVG 不支持；`content` 必须是对象数组，不能是序列化成字符串的数组 |
| Moonshot 的视频 | `video_url` 块，`ms://<file-id>`（上传时 `purpose="video"`）或 base64 data URL；mp4、mpeg、mov、avi、flv、mpg、webm、wmv、3gpp |
| Moonshot 的输出上限 | K3 系列（含 `kimi-k3.1-pro-highspeed`）`max_completion_tokens` 默认 131072、最大可设 1048576；输入 token 与它之和超过上下文窗口时，API 按剩余空间自动调低本次的生成上限并继续处理。多步工具调用建议 `max_tokens >= 16000`。K2 两个模型的默认值和上限没有写 |
| Moonshot 的参数（模型参数参考） | K3 系列：上下文 1M，`thinking` 不支持，`reasoning_effort` 取 low、high、max（默认 max）。`kimi-k2.7-code`（含高速版）：256K，`thinking.type` 只接受 `enabled`，`reasoning_effort` 不支持。`kimi-k2.6`：256K，默认开启思考，`thinking.type: disabled` 关闭，`reasoning_effort` 不支持。`kimi-k2.7-code` 和 `kimi-k2.6` 传 `required` 会报错。三类的 `temperature`、`top_p`、`n` 和两个 penalty 都是固定值 |
| Moonshot 的文档问答 | 上传（`purpose="file-extract"`，支持 pdf、doc、txt 等）→ 取抽取成的 Markdown 文本 → 以 system 消息放进请求。"请将文件内容放置在 prompt 中，而不是文件的 `file_id`"；图片不再支持内容抽取 |

和 12-09 实测对不上的地方，条目和 notes 都以实测为准，文档的说法记在条目前的注释里：Kimi 的 K3 系列文档说"不支持 `thinking`"、K3.1 Pro 的思维链"关不了"，实测 `thinking.type: disabled` 与 `reasoning_effort: none` 都关得掉；`kimi-k2.6` 文档说"不支持 `reasoning_effort`"，实测 `reasoning_effort: none` 关得掉。K3 系列 `tool_choice: required` 文档列为可用，与实测一致。

没验证的：两个端点上的图像输入（条目的模态来自文档和目录的示例）；DeepSeek 的 `max_tokens: 393216` 这个值本身没有被发过（端点只在拒绝超限值时说过范围，文档给的是同一个范围）；Moonshot 的 `supports_image_in` / `supports_video_in` 在 12-09 那个账号目录里的取值（接口文档列了这两个字段，当时的记录没有抄它们）；经内核的 `presets` 检查在两家端点上的实际运行——有密钥时跑 `python examples/verify_vendors.py deepseek --only presets --only catalog`，`moonshot_cn` 同一条命令。

**DeepSeek 官方、Moonshot（Kimi）的条目，在线核对**，2026-12-10，发版之后（维护者提供了两家的密钥）。跑的就是交接里那两行：`python examples/verify_vendors.py deepseek --only presets --only catalog`，`moonshot_cn` 同一条。

| 事项 | 结果 |
| --- | --- |
| DeepSeek | **9 项全过、0 失败**（跑了两遍，第二遍在改了共用的判定之后）。目录仍是两个模型：上下文 1048576、最大输出 393216、强度 low/high/max、默认 high；条目的上限和上下文与目录一致。`input_modalities` 目录对两个模型都陈述：`deepseek-flash` 文本加图像、`deepseek-v4-pro` 只有文本，与条目一致。经内核：两个条目各带着 `max_tokens: 393216` 被应答，都是 `done`——这个值此前没有被发过。`off` 行：两个模型都是 `done`，回复里没有链，`completion_tokens_details.reasoning_tokens` 也不出现（默认开启时是 19 个，链 57–66 字符） |
| Moonshot | **13 项全过、0 失败**（第一遍 12 过、1 败，见下）。目录仍是 12-09 那五个模型，没有 `kimi-k3.1-pro-highspeed`，K2 三个还列着。上下文长度与条目一致。`supports_image_in` / `supports_video_in` 目录对五个模型都陈述、都是真，与条目（文本、图像、视频）一致。经内核：五个条目各被应答，默认都带链（15–141 个推理 token）；`kimi-k3`、`kimi-k3.1-pro` 的 `off` 行是 `done`、没有链、没有计数 |
| `kimi-k2.6` 的 `off` 行 | 第一遍失败：`reasoning still came back: [1], chains [0]`——链是空的，端点计 1 个推理 token。单独问端点（`%TEMP%\kilo\probe_presets\k26_off.py`，同一句提示）：`reasoning_effort: none` 四次、`thinking: {"type": "disabled"}` 三次，七次都是 `reasoning_content: ""`、`completion_tokens_details.reasoning_tokens: 1`、`completion_tokens` 4；不带参数的两次是 187 和 121 个推理 token、链 512 和 358 字符。对照：`kimi-k3`、`kimi-k3.1-pro` 各问两次 `none`，没有 `reasoning_content`，`usage` 里没有 `completion_tokens_details`，`completion_tokens` 8 |
| 改法 | 条目不动。`check_preset_rows` 多一个 `empty` 参数（空链计几个推理 token，默认 0），Moonshot 一段传 `MS_EMPTY_CHAIN = 1`。改后 Moonshot 重跑 13 项全过，证据行里写明 `an empty chain counts 1 on this endpoint`；Go、百炼、DeepSeek 三段的判定没有变，DeepSeek 重跑 9 项照过。Go、百炼两段没有重跑：它们的代码没有动 |
| 改动之后 | 内核四条检查：`ruff check .`、`mypy`（49 个源文件）、`python examples/minimal_host.py` 通过，`pytest` 1332 通过、0 失败、2 跳过；lithe-cli 提交前重跑，对工作区内核 355 通过、1 跳过，对它自带的 0.2.3 副本 353 通过、3 跳过，它的 `ruff`、`mypy` 也过 |
| 提交 | 内核 `f8a2493`（这一小批），lithe-cli `2f79137`（配套改动合成一个提交：`off` 成为档位、档案可显式指定 transport）；写下时都没有推送。lithe-cli 当时没有发版，版本仍是 0.4.3，`CHANGELOG` 里是 Unreleased。（12-13：`2f79137` 连同第 7 批的 `0dd4eaf` 随 lithe-cli v0.4.4 推送、发布。） |
| 花费 | 两家都没有查余额。请求很少：DeepSeek 两遍共 8 次运行、6 次 `GET /models`；Moonshot 两遍共 16 次运行、4 次 `GET /models`；探测 13 次 |

仍然没验证的：两个端点上的图像输入——没有给模型发过图像（维护者 12-10 晚定的是读文档；要问是 6 个小请求）；Moonshot K3 系列的输出上限 1048576 仍没有向端点问过。

**Kimi Code（会员订阅的编程 API，即 Coding Plan），读文档，没有在线核对**，2026-12-13。页面是 `https://www.kimi.com/code/docs/` 下的产品概览、模型配置、错误参考、社区倡议（英文版和中文版各读过）。没有 Kimi Code 密钥，订阅也只供交互式使用（社区倡议：不允许脚本化的非交互自动化），所以一个请求也没有发。

| 事项 | 文档怎么说（2026-12-13 读） |
| --- | --- |
| 地址 | OpenAI 兼容（Chat Completions 和 Responses）：国内 `https://api.kimi.com/coding/v1`，海外 `https://api.kimi.ai/coding/v1`；Anthropic 兼容：国内 `https://api.kimi.com/coding/`，海外 `https://api.kimi.ai/coding/`（端点是 `/coding/v1/messages`） |
| 密钥与计费 | 在 Kimi Code 控制台创建（最多 5 把）。和开放平台是两套系统，密钥和地址不能混用，拿错是 401 `Invalid Authentication`。按会员额度计费：所有设备和密钥共用，滚动 5 小时窗口加月度总量（老套餐另有每周额度）；额度用完是 429，可以另买 Extra Usage |
| 模型 ID（6 个） | `k3.1-pro`、`k3.1-pro-highspeed`、`k3`、`k3-256k`、`kimi-for-coding`（K2.8 Preview）、`kimi-for-coding-highspeed`（K2.7 Code Highspeed）。`k3`、`k3-256k` 2026-12-18 20:00（UTC+8）下线。ID 写错不报错，兜底到 K2.8 Preview 的无思考版 |
| 上下文 | K3.1 Pro 两个和 `k3`：最高 1048576（高档位会员；Plus/Moderato 只有 256K，超过是 403 或 400）；`k3-256k`、`kimi-for-coding-highspeed`：262144；`kimi-for-coding`：1048576 |
| 思考程度 | `reasoning_effort` 取 low/high/max；默认 K3.1 Pro 和 K3 系列是 high，K2.8 Preview 是 max。映射：`ultra/max/xhigh→max`，`high/medium→high`，`low/minimum/light→low`，其他未知取值 400（内核的 `minimal` 在此列）。K3.1 Pro 只支持思考模式，关闭是 400 `K3.1 Pro does not support disabled thinking mode`；K3 系列、K2.8 Preview、K2.7 Code Highspeed 关闭后由 K2.8 Preview 的无思考版处理；K2.7 Code Highspeed 不支持调整思考程度 |
| 回传推理链 | 400 `thinking is enabled but reasoning_content is missing in assistant tool call message at index 2`：开着思考时，调用过工具的助手消息必须带 `reasoning_content` |
| 输入 | 图片、视频（`k3-256k` 仅图片）。图片要 base64 data URL 或可访问的网址，本地路径不支持 |
| 大小限制 | 一次请求的 messages 总大小上限 2097152 字节（2 MB），文档说是最常见的 400 |
| 缓存 | 隐式；同一会话里换模型或换思考程度会让它失效 |
| 错误 | 403：套餐不含该模型或 1M 上下文；429：5 小时、每周（老套餐）、月度额度用完，并发上限（风控），引擎过载；500、502 多为瞬时 |
| User-Agent | 请保持工具的真实身份标识，篡改客户端标识（User-Agent）视为违规，可能暂停会员权益；社区倡议：不要伪造或篡改客户端身份信息 |
| 使用范围 | 订阅供交互式使用，兼容主流编程工具和 agent 框架；不允许转售，不允许拿它做非交互自动化（脚本化的批量执行、数据标注流水线）；企业集成走开放平台 |

没有验证的：全部——地址和认证、每个模型是否应答、图像和视频输入、Responses 和 Anthropic 兼容两种协议、额度用完和上下文被拒时的回答。第一次拿密钥实际跑一个工具循环（工具调用被应答，带上链的第二个请求也被应答）就是核对，结果记回 `kimi_code_cn.py` 的文件说明。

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
| Moonshot | 缺推理时补；悄悄丢掉 `temperature` | 没有编号；12-09 已核对，见 0.5 |
| OpenRouter | `reasoning` 与 `reasoning_details` 原样回传；加 `http-referer`、`x-title` 头 | V10 |

其中 DeepSeek 一行已于 12-09 核对，结果见 0.5：这家端点对"历史缺推理"分两种情形，它自己生成过的轮自己补回，补不回才 400；前端在没有链的轮上补空串就够。LiteLLM 补的是什么，没有核对。

百炼一行也于 12-09 核对（百炼），结果见 0.5：`reasoning_effort` 确实是原样透传，前端也这么做，不映射 `enable_thinking`；但"传 `thinking` 报不支持"不成立，`qwen-plus` 收下 `thinking: {"type": "enabled"}` 之后照样不思考，是忽略，不是报错。V4 的答案是：没有模型要求回传，Kimi K3 读得到发回去的链，`qwen-plus` 丢弃它。LiteLLM 那个没关的 #53133 是不是因此就不成立，没有核对。

Moonshot 一行（前端 `moonshot_cn`）也于 12-09 核对，结果见 0.5。"悄悄丢掉 `temperature`"背后的事实成立：端点只接受 1.0（`kimi-k2.6` 关闭思考时 0.6），别的值是 400；前端没有照 LiteLLM 的做法丢掉它，而是原样转发，让端点的 400 到达宿主（见 0.2 和下面第 14 项）。"缺推理时补"在这里用不上：没有任何模型要求回传，前端只发内核自己的链，不编造。LiteLLM 补的是什么，没有核对。

**等维护者决定**（v0.3.1 发版后核对过一遍：下面每一项都还没有定，除了第 8 项已经按现状发出去；第 12–15 项是 Moonshot 那一轮加的。12-10：第 4 项已定并实施，第 6、11、15 项有了地方放但数值未核对，见各条末尾）：

1. 是否采纳上面的参考方式，并据此缩减第 6 批的范围（第 4 批已经做完），只为实际会配置的厂商做。
2. Go 订阅下的费用口径。网关的 `usage.cost` 是 0，所以内核现在对 Go 调用记账为 0，`max_cost` 不起作用。候选是网关的 `opencode.allowance`（实际从套餐扣的数），或 `list_cost`（价目表估算，LiteLLM 用的）。v0.3.1 是带着现状发布的；下一次动 `opencode_go.py` 之前定。
3. 是否修 `anthropic.py` 的 `_finalize`，让自适应思考下也丢掉 `temperature`。在线核对到了 400，现有降级阶梯能恢复，但会多付一次 400。现有测试没有相反的断言。
4. OpenCode 上原生是 Messages 的模型（qwen、minimax）默认走 chat 由网关转换，还是另外提供指定原生路径的办法。现在可以用 `base_url` 钉住协议。（**12-10 已定并实施**：加了 `LLMConfig.protocol`，预设条目或宿主都可以按模型点名，见 0.2"预设改向"。五个条目写的仍是前端原来验证过的走法；qwen、minimax 要不要改走原生路径，没有核对。12-10 下午核对过并改走了原生路径，见 0.2 末尾。）
5. `deepseek` 预设的 `transport` 要不要现在就指向前端 `deepseek`。按 0.9 节第 4 步，已有预设改指向前端名是第 6 批的事，所以预设默认仍走 `chat` 兜底前端，`notes` 里写了工具循环要显式设 `transport="deepseek"`。提前改只是一行，代价是已有配置的线上请求会变：带 `tools` 时多出 `reasoning_content`。v0.3.1 里它仍指向 `chat`。
6. DeepSeek 的模型目录（两个模型都是 1M 上下文、384K 最大输出）要不要进预设的 `context_window_by_model`。没有它，内核的中途裁剪仍按字符估计。本批没有加。（12-10：模型条目现在能放 `context_window`，但这两个模型的条目没有写，数值也没有核对。12-10 晚：写进条目了——上下文 1048576、输出上限 393216，都是 12-09 实测的目录值，端点拒绝超限值时说的也是这个数；`deepseek` 预设下这两个模型由此按 token 裁剪，每个请求带 `max_tokens: 393216`，见 0.2 末尾。）
7. 内核字段要不要按 OpenCode 的说法改名。OpenCode Go 对客户端只要求两样：用**自己的 user agent** 标识自己（如 `my-coding-agent/1.0`），每个会话带一个稳定的 **session ID**（`x-opencode-session`）。内核里 `session_id`（`LLMConfig.session_id`；一次运行没给时用 `run_id` 兜底）已经是会话标识，也已经进了 OpenCode 的请求头；客户端身份由 OpenCode 前端自动发 `User-Agent: lithe/<版本>`（宿主可用 `default_headers` 覆盖）；`user_id` 只做存储的租户隔离，从不上线路。`run_id` 与 `session_id` 是两个层次（一次运行 / 一段会话），`user_id` 和"agent"无关。改名要动存储键、CLI 和宿主，建议保留现在的名字；这层对应 12-09 已写进 `AgentContext` 的说明。
8. 百炼的名字 `dashscope_beijing`（百炼）。计划里写的是 `dashscope`；按 0.9 节的口径和 OpenCode Go 的先例，名字只说核对过的端点，所以带了 `beijing`。**v0.3.1 已经以这个名字发布**，提交说明里写的也是 DashScope's Beijing region，所以现在的问题是"保留，还是改名"。保留就什么都不用做。要改回 `dashscope` 的话：改名涉及模块、类名、注册表键、预设、样本文件名、测试 id 和核对脚本的厂商参数，都是机械替换；但 `transport="dashscope_beijing"` 已经随 0.3.1 发出去了，已经写了它的配置会失效，旧名字得在注册表里留一个别名；改完要用新名字把在线核对再跑一遍。
9. `qwen` 预设要不要现在就指向 `dashscope_beijing`，或者干脆删掉、只留 `dashscope_beijing`（百炼）。两个预设的默认地址相同，`qwen` 仍走 `chat` 兜底前端，v0.3.1 里也是这样。对 Qwen 模型，两个前端发出的请求逐字节相同（有测试守着），所以改指向只影响在百炼上用 Kimi K3 的配置：工具循环里会多出 `reasoning_content`。
10. 宿主要不要能经 `extra_body` 的 `preserve_thinking` 让 Qwen 也回传推理链（百炼）。实测发回去的链在 `qwen3.8-flash`、`qwen4-max`、`qwen3.5-27b` 上本来就读得到，`preserve_thinking` 设不设 token 数都一样；百炼文档对 Qwen 的建议是不要带。前端现在对 Qwen 一律不回传，宿主没有办法越过它。本批没有做。
11. 百炼的模型要不要进预设的 `context_window_by_model`，同第 6 项（百炼）。（12-10 下午做完了：条目按模型写，46 个有上下文长度，来源是 models.dev，见 0.2 和 0.5。剩下的是带日期的快照——models.dev 没有它们，文档的每个模型页里有，文档站有反爬，要补只能人工对着文档抄。）
12. `moonshot` 预设要不要现在就指向 `moonshot_cn`，或者删掉、只留 `moonshot_cn`（Moonshot）。两个预设的默认地址相同，`moonshot` 仍走 `chat` 兜底前端。改指向只影响线上请求里多出的 `reasoning_content`（计入输入 token）；端点不要求也不拒绝。
13. Moonshot 的回传规则要不要从端点级改成模型表（Moonshot）。现在是端点级：目录里五个模型实测一致，所以没有表，以后新增的模型也会被回传。要按百炼的先例只写核对过的模型，就是加一张前缀表（`kimi-k3`、`kimi-k2.7-code`、`kimi-k2.6`），表外模型不回传。
14. `temperature` 这类被端点写死的采样参数，前端要不要替宿主丢掉（Moonshot）。现在是原样转发：宿主设了 `temperature` 就会收到端点的 400。LiteLLM 是悄悄丢掉。要丢的话是一行加一条测试，代价是宿主不知道自己的设置没有生效。
15. Moonshot 的模型要不要进预设的 `context_window_by_model`，同第 6 项（Moonshot）。目录里有：K3 系列 1048576，K2 系列 262144。本批没有加。（12-10：同第 6 项，条目能放，没有写。12-10 晚：上下文长度写进了五个条目；输出上限没有写，原因和改法见 0.2 末尾。）
16. 预设改向之后的事（12-10）。（a）Go 上目录里的输出上限认不认——**12-10 下午已核对**：26 个模型都接受，条目都写了，Go 上的 Claude 模型离开了 4096 的下限。（b）逐模型的写法表——**Go 上能调用的模型都已核对并写进条目**。（c）条目从各平台的目录生成——表已分成目录那张和核对过的那张，`examples/opencode_catalog.py` 能读目录、打印行、报告差异；**快照多久刷新一次仍没有定**。另外两件也要维护者定：（d）其它平台（DeepSeek、百炼、Moonshot，即第 6、11、15 项）的条目要不要照 Go 的做法逐个核对后写入（百炼已于 12-10 下午做完；DeepSeek、Moonshot 于 12-10 晚写完，数值用 12-09 的实测、输入模态读官方文档，没有再向端点问；发版后两组条目检查对着真端点跑过，全过。都见 0.2 末尾和 0.5 末尾）；（e）lithe-cli 的推理档位选择器现在固定是 off / minimal / low / medium / high，要不要改成读内核的 `effort_levels`（Go 上 qwen3.8-flash 的档位是 low / medium / high / xhigh / max，claude 多一档 off）。（**12-15：内核的条目有了这个字段**，`effort_levels` 给的是宿主可要的档位，见 0.2 末尾；选择器本身还没有改。）（**12-16：档位表按文档补齐到每个模型**，见 0.2 末尾；有密钥时百炼那一段用 `--only presets` 核对补的 25 个条目。）

（原第 5 项"名字是否也带 Go、预设默认根地址是否改为 Go"已于 12-09 定下并实施，见 0.2 节。）

### 0.7 接手顺序

1. **可以马上做的**：0.6 节的决定，现在是十六项（第 16 项是 12-10 加的，第 4 项已于 12-10 定下），第 12–15 项是 Moonshot 那一轮加的。第 7 项是 v0.3.1 的提交里新加的（内核字段要不要改名），第 8–11 项是百炼的，其中第 8 项已经按现状发布。第 2 项（Go 的费用口径）会改到 `opencode_go.py` 的用量取法，v0.3.1 已带着现状发布，下一次动那个文件之前定；第 5 项（`deepseek` 预设指向谁）和第 9 项（`qwen` 预设指向谁）各只有一行，定了就可以并进第 6 批。
2. **有密钥才能做的**：第 6 批的另外两家薄前端，`zai.py`、`openrouter.py`（V9、V10），要先有各家的密钥核对才能入库；`moonshot` 的已经以 `moonshot_cn` 的名字做完（只核对了中国大陆平台，国际平台 `api.moonshot.ai` 没有核对）；百炼的其余部分（百炼）也一样：别的地域、北京地域的业务空间专属域名、月之暗面部署的 Kimi（要先在控制台开通）。做法照 0.9 节。
3. **不必做的**：不必为每一家厂商都取密钥。只为实际会配置的厂商做；缺密钥的那家先不做，它的端点继续走 `transport="chat"` 的兜底前端。一家的密钥不能代替别家的密钥：OpenCode 的密钥核对的是网关的行为，不是各家官方端点的。
4. **第 6、7 批**按原计划，第 6 批依赖的第 4 批已经做完。第 6 批里"预设改指向前端名"现在有三个现成的对象：`deepseek`、`qwen` 和 `moonshot` 三个预设仍指向 `chat`，而它们的前端已经在注册表里（等 0.6 节第 5、9、12 项）；`zai`、`openrouter` 的薄前端要先核对才能入库，`moonshot` 的已经做完。其余内容照第 9 节：删掉 `apply_preset` 里往 `extra_body["thinking"]` 塞对象的变通写法，Anthropic 的三张表迁入 `anthropic.py`。第 7 批依赖第 6 批。（12-10：变通写法已删，由写法表取代；三张表不迁，6.6 节"预设变薄"作废，见 0.2"预设改向"。）
5. **发版**：v0.3.1 已经发了（提交 `edb0025`，标签 `v0.3.1`，GitHub 发布页是 2026-12-09 11:17 +0800）。维护者定的是 0.3.1，不是 7.5 节建议的 0.3.0：0.3.0 这个号以前可能有过、已被删掉。**还没做的一件事**：lithe-cli 虚拟环境里装的内核副本仍是 0.2.3（12-09 下午查的），系统 site-packages 里的也是 0.2.3。做第 7 批之前要重装成 0.3.1，否则 CLI 的测试跑的还是旧内核；第 6 批发版之后同样要再重装一次。（12-10：没有重装，虚拟环境里仍是 0.2.3 副本；那一轮 CLI 的测试是用 `PYTHONPATH` 指向工作区内核跑的，见 0.8。）（12-10 晚：v0.4.0 已发，提交 `3eaa734`，标签 `v0.4.0`，触发 `publish.yml` 发布到 PyPI（2026-12-10 08:40 UTC），发布前 `scripts/check_release.py` 在两个 job 里各校验一次 wheel 和 sdist 的元数据。lithe-cli 的虚拟环境和系统 site-packages 仍是 0.2.3，做第 7 批之前重装成 0.4.0。）（12-13：v0.4.1 已发，提交 `e7b3cbf`，标签 `v0.4.1`，同样触发了 `publish.yml`，GitHub 发布页另起（正文是 `CHANGELOG.md` 的这一节）；重装的目标改成 0.4.1。）（**12-13，发版后：已重装**，`pip install --upgrade lithe==0.4.1`，只动 `lithe` 一个包，装的是 PyPI 上的那一份；系统 site-packages 里的仍是 0.2.3，留着给"旧内核"那一遍对照用。）
6. **预设改向之后（12-10）**，按先后：(a) 有密钥时在 Go 上问三件事——**已做（12-10 下午）**：输出上限、各模型的思考开关和档位、图像和文档都核对过了，条目写成 26 个，见 0.5 末尾；再动 Go 的条目之前，先用 `examples/verify_vendors.py opencode_go` 跑一遍 `presets` 那一组。(b) 生成脚本有了雏形：`examples/opencode_catalog.py` 读目录、打印表的行、报告差异；快照多久刷新一次要维护者定。(c) 百炼已经照 Go 的做法做完（12-10 下午，见第 7 项）；DeepSeek、Moonshot（Kimi）的条目**没做**。建议做，而且不需要新的密钥：要写的内容 12-09 都核对过——DeepSeek 两个条目：上下文 1048576、输出上限 393216、`off` 是 `reasoning_effort: none`；Kimi 五个条目：K3 两个上下文 1048576、K2 三个 262144，K3 两个和 `kimi-k2.6` 的 `off` 是 `reasoning_effort: none`，`kimi-k2.7-code` 两个关不掉，输出上限不写。动手之前先看维护者 12-10 晚的那条消息：问的是"对于 DeepSeek、kimi 我们是否需要进行如下的修改"，清单没有贴进来，要先要来逐条对照。另外 DeepSeek 的条目会让每个请求带上 `max_tokens: 393216`，先问维护者要不要。简短交接在 `docs/handoff-2026-12-10.md`（0.6 第 16 项 d）。**12-10 晚已做**：维护者说不用找清单、照先例做，图像和文档输入查官方文档；条目、检查、测试都写完了（见 0.2 末尾和 0.5 末尾）。再动这两张表之前，有密钥时先跑 `python examples/verify_vendors.py deepseek --only presets --only catalog`，`moonshot_cn` 是同一条命令（Moonshot 的 `--model` 只认 K3 两个，给了就只问它们的条目；K2 的条目只在目录还列着时才问）。12-10 发版后跑过，全过，见 0.5 末尾。 (d) lithe-cli：**推理档位选择器读 `effort_levels` 这一件，12-13 查过，按现在的表走不通，没有做**——`effort_levels` 只给写了写法的档位：0.4.1 的 123 个条目里 60 个只有 `off`、47 个一行没有，`low/medium/high` 多数是原样透传；要列"模型接受的档位"，得条目先有这样一个字段（0.6 第 16 项 e）。（**12-15：内核一侧已解决**，见 0.2 末尾。）F7 表单里还没有 transport 这一项，现在只能手写档案或用 `--transport`（没有做，仍等维护者定）。(e) 第 7 批的其余内容**12-13 做完**：会话标识存进会话的 meta、`models_request` 按前端的认证方式取模型列表，另有 CLI 自己请求的 `User-Agent`、向导的 notes；提交 `0dd4eaf`，随 lithe-cli v0.4.4 发布（`128a9fa`，标签 `v0.4.4`，PyPI 上 2026-12-13 11:56 UTC 发布），见 0.1。
7. **百炼的条目已做完（12-10 下午）**。再动百炼的条目之前先跑 `python examples/verify_vendors.py dashscope_beijing --only presets`（168 项，几分钟，按量计费）。还剩三件：(a) 带厂商前缀的第三方 id（`kimi/`、`vanchin/`、`MiniMax/`、`ZHIPU/`、`stepfun/` 等 40 个）这个账号没有开通，开通之后照 0.9 的办法逐个问，再写条目；(b) 带日期的快照没有上下文长度，要补就对着我读不了的文档页人工抄；(c) 一批模型的输出上限端点不校验，条目取的是 models.dev，文档改了要跟着改。
8. **Kimi Code（12-13）**。前端和预设读文档写成，没有向端点问过（0.5 末尾）。有 Kimi Code 密钥时，交互式地跑一个工具循环就是核对，不要写脚本（订阅不允许）：结果记回 `kimi_code_cn.py` 的文件说明。三处是协议自己的读法，最该先看：没有链的轮补空串端点收不收；请求不带 `tools` 时回传链会不会被拒；`max_tokens` 和 `stream_options` 的拼写。lithe-cli 12-13 起能在它的虚拟环境里用这个预设（内核已装到 0.4.1，第 5 项；配置路径离线走查过）。同日只向这个端点发过一个不带密钥的请求：`GET https://api.kimi.com/coding/v1/models` 回 401 `invalid_authentication_error`，路由在；模型调用仍然一次都没有发过。
9. **沙箱包之后（12-14）**。内核这一侧随 v0.4.2 做完了；剩下的是 paper 宿主自己的事，清单在 `docs/handoff-2026-12-10.md` 第 4 节"留给 paper 的"：数值子代理的工具表和提示词、`data/` 的写保护、注册 `apply_patch`、手册里提 `run_file`、重建镜像拿 0.4.2 并给 `register_code_tools` 传 `long_runs=`。动宿主之前照这一轮的做法先数它的运行记录，改完再数一遍看失败率。（发版上的一课：v0.4.2 推标签后 `publish.yml` 先于 CI 跑完，带着 Linux 上的三条红测试发了出去；以后本地只有 Windows 时，推标签之前先在一台 Linux 上跑一遍整套，或者等 CI 绿了再推标签。）带版本号的断言也是一样：插入符的形状 3.10 没有、3.12 是纯的、3.11 和 3.13 带波浪线，要在每个版本上看过实际输出再写。

### 0.8 环境与注意事项

- 仓库里的 `.venv` 是 Linux 布局，在这台 Windows 机器上不可用，用的是系统 Python 3.10.8。
- site-packages 里装着 lithe 的非可编辑副本（0.2.3；v0.3.1、v0.4.0 发版后都没有重装）。测试必须在仓库根目录用 `python -m pytest` 跑，才能测到工作区的代码。
- 密钥只经进程环境变量注入，没有写进任何文件；`tests/samples_opencode_go.json` 只含响应体。12-08 和 12-09 提供密钥的对话记录里都留着 key，建议更换。
- 核对期间 Go 的三项额度始终显示 0%。
- 临时目录 `%TEMP%\kilo` 下有：12-08 的探测脚本和日志（`opencode-recon\`，已固化进 `examples/verify_vendors.py`，可以删）；装了 litellm 的虚拟环境（`litellm-venv\`，354 MB）；12-09 改动前的工作区备份（`lithe-backup-20261209\`）和 v0.2.3 的导出（`lithe-023-export\`）。它们都不持久，也不在仓库里；事实已记录在 0.5 和 0.6。
- PowerShell 5.1 的 `>` 重定向写出的是 UTF-16，重录指纹或样本时让 Python 自己写文件。
- 在线核对脚本的用法：`python examples/verify_vendors.py opencode_go` 跑全部；`--only gate` 只跑发版门槛；`--skip cache` 跳过 33.8k token 的缓存探测；`--record tests/samples_opencode_go.json` 重录样本。密钥取自 `OPENCODE_API_KEY`，根地址取自 `OPENCODE_ROOT`（默认 Go）。
- 做第 7 批之前记得：lithe-cli 的虚拟环境里装的是内核的副本，改完内核要重装。12-09 下午查过：那里仍是 0.2.3（`lithe-cli` 自己是 0.4.3），要重装成 0.4.0（v0.4.0 发版后仍未重装）。（12-13 发版后已重装成 PyPI 上的 0.4.1。）
- 发版之后（12-09 下午）在 `edb0025` 的干净检出上把四条检查又跑了一遍：`ruff check .`、`mypy`、`python examples/minimal_host.py` 通过，`pytest` 是 1180 通过、0 失败、2 跳过。在线核对没有重跑：百炼的前端在最后一次在线核对之后没有再改过；各家最后一次在线核对的结果在 0.5。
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
- Moonshot 的密钥（12-09 下午）同样只经进程环境变量注入，没有写进任何文件；`tests/samples_moonshot_cn.json` 只有响应体，录完之后查过不含密钥，也不含组织、项目、密钥的名字。提供密钥的那条消息里留着 key，建议更换。
- Moonshot 账号的余额开始是 CNY 12.68606（全是代金券，现金 0），本轮做完时是 CNY 6.38424，一共花了 CNY 6.30。探测九轮约 300 个请求；核对和门槛一共跑了六遍（三遍完整、两遍只跑门槛、一遍只跑缓存）。余额接口有延迟，单轮的花费只能估；按默认强度跑 `kimi-k3.1-pro` 的流式工具循环是最大的一笔。

- 核对脚本的 Moonshot 用法：`python examples/verify_vendors.py moonshot_cn` 全跑（按每分钟 3 个请求的步调，约半小时）；`--model kimi-k3` 只问一个模型；`--only gate` 只跑发版门槛；`--record tests/samples_moonshot_cn.json` 重录样本；环境变量 `MOONSHOT_RPM` 调高步调（账号档位高的时候）。密钥取自 `MOONSHOT_API_KEY`，根地址取自 `MOONSHOT_ROOT`（默认中国大陆的根地址）。
- 这一轮也是并行的（Moonshot）：本轮开始后，另一个对话在 14:56 修订了本文档的第 0 节，此后没有再动别的文件。本轮对本文档的增补建立在那次修订之上，都用定点替换；`providers.py`、`vendors/__init__.py`、`examples/verify_vendors.py`、`tests/_conformance.py`、`README.md`、`CHANGELOG.md` 本轮都改了，另一个对话没有碰。
- 临时目录 `%TEMP%\kilo\kimi-recon\` 下有：九轮探测的脚本和日志（`recon0.py`–`recon7.py`、`recon2b.py`、`recon*.log`）、核对脚本的运行器 `run_verify.py`（让 Python 自己写 UTF-8 的日志）和各遍核对的输出（`verify-run*.log`）。它们都不持久，也不在仓库里；事实已记录在 0.5。
- 12-10 读目录用的脚本在 `%TEMP%\kilo\probe_presets\`（`probe.py`、`catalogs.py`、`catalogs2.py`、`catalogs3.py`）：只读 OpenCode 的公开模型目录（`https://opencode.ai/inference/go/v1/models` 和按量根地址的同一个接口）和 models.dev（`https://models.dev/api.json`），不需要密钥，没有发起推理。它们不持久，也不在仓库里；数字记在 0.2。
- 12-10 跑 lithe-cli 的测试没有重装内核：在 PowerShell 里先设 `$env:PYTHONPATH = "I:\Lithe\lithe"`，再调用它虚拟环境里的 python，内核就解析到工作区的那一份（`mypy` 同理设 `MYPYPATH`）；去掉这两个变量，用的就是它自己装的 0.2.3 副本。两遍都跑了，结果见 0.2 末尾。内核发版之后仍要按 0.7 第 5 项重装。（12-13 发版后重装了：虚拟环境里是 0.4.1，不用再设这两个变量；对旧内核的那一遍改用系统 Python 在 lithe-cli 目录下跑，它的 site-packages 里仍是 0.2.3。）
- 12-10 下午的探测脚本仍在 `%TEMP%\kilo\probe_presets\`：`go.py` 是公共函数，`go0*.py` 读目录，`go1.py` 试探，`go2.py` 是 540 个请求的粗探（结果在 `stage2.json` 和 `stage2.txt`），`go3*.py` 补问图像和文档，`go6.py` 是新检查的干跑。密钥只经环境变量 `OPENCODE_API_KEY` 传入，输出里用正则打了码，没有写进任何文件。这些脚本不持久、不在仓库里；结论都写进了 0.5 和预设的条目。
- OpenCode Go 的在线核对可以只跑一组：`python examples/verify_vendors.py opencode_go --only presets`（名字见 `--help`）。`presets` 那一组每次问 26 个模型共 76 次运行，`preset-gate` 另有 14 次工具循环，花额度比原有 13 组多得多，按需跑。
- OpenCode 的密钥是维护者在对话里给的，因此也出现在这次对话的命令行里。要不要换一把，由维护者定。
- 12-10 中午读百炼文档用的脚本在同一个目录：`modelsdev_dashscope.py` 读 models.dev（快照在 `models_dev.json`），`dashdocs*.py` 读文档页，`dash0.py` 是百炼条目检查的离线干跑（替身端点）。文档站有反爬：连续抓了几十页之后，先前一页正常的地址也返回 JS 挑战页，这次就这样被挡住过，之后没有再抓。
- 百炼在线核对读的环境变量是 `DASHSCOPE_API_KEY`，根地址默认北京地域（`DASHSCOPE_ROOT` 可改）。密钥按地域绑定：核对 `dashscope_beijing` 要北京地域的。
- 百炼的探测脚本在同一个目录：`dash.py` 是公共函数，`dash1.py` 列目录并分出对话模型，`dash2.py` 试探，`dash3.py` 是 88 个模型的粗探（结果在 `dash_matrix.json`），`emit_dashscope.py` 把结果读成两张表，`splice_dashscope.py`、`fix_tuple.py`、`fix_rows.py`、`correct_dashscope.py` 把表写进 `providers.py`。models.dev 的快照在 `models_dev_alibaba-cn.json`。密钥只经环境变量传入，输出里打了码，没有写进任何文件。
- 12-10 晚的 DeepSeek、Kimi 条目没有用密钥。两家的官方文档都能直接取 Markdown：DeepSeek 每个页面地址后加 `.md`（如 `https://api-docs.deepseek.com/zh-cn/quick_start/pricing.md`），Moonshot 的 `https://platform.kimi.com/docs/llms.txt` 列出全部页面、同样加 `.md`（`platform.moonshot.cn/docs/...` 是同一套）。读到的页面和事实记在 0.5 末尾。
- DeepSeek、Kimi 条目检查的离线干跑在同一个目录：`ds_ms0.py`，用替身端点把核对脚本的 `presets`、`catalog` 两组过了五个场景（目录照旧、目录多出模型且上限和模态变了、K2 下线加 `--model kimi-k3`、引擎过载回一次 429、目录里没有模态字段）。它不改任何仓库里的文件，不持久。
- 12-10 发版后的在线核对：DeepSeek、Moonshot 的密钥由维护者在对话里提供，同样只经环境变量 `DEEPSEEK_API_KEY` / `MOONSHOT_API_KEY` 传入，没有写进任何文件，脚本输出里没有密钥。两把密钥出现在那个对话的命令行里，要不要换由维护者定。探测脚本 `k26_off.py` 在同一个目录（`kimi-k2.6` 的两种关闭写法，加 K3 两个的对照），不改任何仓库里的文件，不持久。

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

一次例外（12-13）：订阅类端点不允许脚本调用时，前端可以读官方文档入库，条件是文件头、注册表、预设的 notes 和核对脚本（`UNASKED`）都写明"没有向端点问过"，把协议自己的读法和文档的事实分开写，并把第一次实际使用当作核对。`kimi_code_cn` 是这样入库的。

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
- 限速本身就是第一个发现（Moonshot）。第二轮探测才发了几组请求就全是 429：这个账号每个模型每分钟只许 3 个请求，429 带 `Retry-After`。探测脚本和核对脚本都得按模型排队；换一个档位更高的账号只是快，排队的代码不会错。
- 检查代码也会漏发字段（Moonshot）。第一遍核对里"指定工具的 `tool_choice`"在两个 K3 模型上都是 200，原因在检查：请求体里根本没有放 `tool_choice`。探测时问过、得到过 400，写成检查时却漏了；重跑那一组才对上。写检查时对照探测脚本的请求体逐字段看一遍。
- 200 不等于没问题，这一回是 `reasoning_effort`（Moonshot）。目录写的是 `low`、`high`、`max`，别的取值不报错，照常思考。拼错的强度不会在任何地方暴露；能关掉思考的 `none` 反而是目录没列的。
- 文档说不支持的参数，可能只是不打算让你用（Moonshot）。K3 系列的文档写"不支持 `thinking`"，实测它就是开关：`disabled` 关、`enabled` 开。
- 两个开关给得互相矛盾时，不要急着写规则（Moonshot）。`thinking: disabled` 配 `reasoning_effort: low`，六次都是关；`thinking: enabled` 配 `reasoning_effort: none`，六次里五次是开、一次是关。前者写成了判定，后者只记录。
- 输出上限包含推理 token（Moonshot）。默认强度下把上限设成 8、24、48，两个 K3 模型的回复全是 `finish_reason=length`、正文为空、没有工具调用。写进了预设 notes：设 `max_tokens` 之前先给思考留地方。
- 一条规则落在哪一层，看模型之间是否一致（Moonshot）。百炼的模型之间不一致，所以是模型表；Moonshot 目录里的五个模型完全一致，所以是端点级的规则。先问"分模型吗"，再决定表的形状。
- 429 的正文可能带着账号（Moonshot）。限速的报错里有组织、项目、密钥的名字。核对脚本的 `red()` 要把这些也划掉，正则要照顾 JSON 转义（密钥名字外面是 `\u003c`、`\u003e`，不是尖括号）。
- 余额接口有延迟（Moonshot）。两轮之间没有任何请求，余额却少了 0.24；一轮跑完前后余额可以一样。单轮的花费只能估。
- 文档能回答的先问文档（DeepSeek、Kimi 的条目）。要发到线路上的字段，仍然只写端点应答过的形状；"模型收不收图像"这种不上线路的事实，目录接口自己的字段（DeepSeek 的 `input_modalities`、Moonshot 的 `supports_image_in` / `supports_video_in`）和平台指南就是平台自己的说法，读到了就可以写，来源写明，再让 `catalog` 检查在有密钥时对着端点核一遍。先例里为这件事给每个模型发一张纯色图，花的是密钥和几十个请求。
- 端点对空链的计数不一定是 0（Moonshot 的 `kimi-k2.6`，12-10 发版后）。关掉思考后链是空的，`completion_tokens_details.reasoning_tokens` 却是 1，两种关闭写法都一样；K3 两个关掉后没有链也没有计数。"计数为 0"是从 Go 和 K3 上量出来的，写判定时当成了通例。同一次运行里两个证据（计数、回复体）不一致时，先单独问端点，分清是条目错了还是判定过严；判定要改，也只改量到的那一段（`empty` 默认 0），证据行里写明是哪条允许让它通过的。
- 订阅类端点不让脚本调用时（Kimi Code，12-13），"核对过才入库"做不到：读文档入库，每个文件都写明没有问过，把协议自己的读法（拼写、空链、不带 `tools` 的回传）和文档的事实分开写，第一次实际使用就是核对。另外，纯标识的改动（User-Agent）维护者明说不必在线核对——先问清一件事值不值得花密钥，再动手核对。
- 文档给的输入形状要和内核的方言对得上才能声明（DeepSeek、Kimi 的条目）。两家都能"上传文件再问答"，但都不是内核现有的方言：DeepSeek 的 `file` 块是平的 `file_id`，PDF 要用 `text_recognition` 上传（`user_data` 是 400），内核的 `files-api` 发的是嵌套的 `file.file_id`、`purpose=user_data`；Moonshot 是把抽取出的文本放进提示词，对话里没有文档块。条目只写内核真能发出去的东西，其余写进 notes。
- 文档和端点各说各的，要分开记（DeepSeek、Kimi 的条目）。这一轮里两边不一致的地方有四处：K3 系列的 `thinking`（文档说不支持，实测是开关）、`kimi-k2.6` 的 `reasoning_effort`（文档说不支持，实测 `none` 关得掉）、`deepseek-chat` 和 `deepseek-reasoner`（文档说已停用，实测仍能调）、DeepSeek 的 `reasoning_effort` 取值（端点列八个原值，文档列四个加映射）。写进条目的是实测，文档的说法记在旁边——哪天端点照文档收紧了，查得到是哪一条。
- 先数再改（沙箱包，12-14）。"AI 老写错代码"是印象；把宿主 8 月到 12 月的运行记录按工具调用数一遍，才知道该改哪一层：数出来的是超时 23 次、traceback 没有源码行 34 条、`run_file` 没有参数可传（同一个 IndexError 连续 7 次），而 SyntaxError 是 0、参数解析不了的是 0——内联这条线路没有把代码传坏；"换成写好的文件"本身也不是答案（`run_file` 的失败率更高，41% 对 10%）。
- 改一个宿主会继承的类，先看宿主怎么改写它（沙箱包，12-14）。paper 的 `SandboxRunner` 按"返回的 argv 末尾是它传进去的 tail"切命令，所以内核里每个调用的临时信息只能放基类 `_full_argv` 里、经 ContextVar 传；命令行的形状也要是宿主认得的那一种。发版前在宿主的真沙箱里、用它自己的子类实测，比在内核的测试里模拟宿主更可靠。
- 工具没告诉模型的事，模型只能猜（沙箱包，12-14）。没说时限，它给 30 秒的工具排模拟；没说 cwd，它写别的平台的路径；`run_file` 没有参数，它把参数写进 `stdin`。这几样不是模型的错，是工具的描述缺了——描述和超时的结果要写明时限、工作目录、参数各是什么。
- 发布工作流不跑测试（沙箱包，12-14）。`publish.yml` 只校验、构建、上传；CI 是另一个工作流，推标签的同时才开跑。本地只有 Windows 时，Linux 上才会出现的失败（临时目录就是 `/tmp`，两个路径成了同一个字符串）要先在一台 Linux 上跑一遍整套再推标签——0.4.2 带着红 CI 发了出去，0.4.3 才补上。
- 带版本号的断言要在每个版本上看过输出（沙箱包，12-14）。traceback 的插入符是 3.11 才有的，3.12 在那一处是纯的，3.11 和 3.13 在旁边画波浪线；只在一个版本上对了就写死，下一个版本就红。发布前本机没有的版本，用 python.org 的 embeddable 包解到临时目录补跑（删掉它的 `._pth`，否则不认 `PYTHONPATH`）。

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

**状态（12-13）**：完成，随 lithe-cli v0.4.4 发布（提交 `0dd4eaf`；发版提交 `128a9fa`，标签 `v0.4.4`）。"会话标识"落在 `WorkbenchCore.wire_session_id`（新建会话时存进 `meta["session_id"]`，每轮经 `execute` 的 `session_id` 参数放进 `extra["session_id"]`，旧会话在下一轮补），不是原计划的"运行时放进 `extra`、`build_llm` 透传"——内核后来的做法是 `AgentHost.run` 从上下文上取（`bundles/host.py` 的 `llm_config_for_run`），`build_llm` 不用动。"`models_request` 按前端的认证方式"落在 `profiles.models_request`：前端名取档案的 `transport`（内核认得的话）否则预设的，`messages` 用 `x-api-key`，厂商前端一律 Bearer；地址档案没写就按预设的补。另外做了原计划没有的三件：当前端点的列表请求带上 `default_headers` 和前端名；CLI 自己的请求带 `User-Agent: lithe-cli/<版本>`；向导打印预设的 `notes`。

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
