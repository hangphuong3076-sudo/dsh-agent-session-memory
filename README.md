# 会话汇总 · Agent Session Memory 0.17.0

在 DeepSeek Harness 或玻尔·科学空间里，按关键词找回其他 Agent 里讨论过的方案，点回当时的原话，比较两次需求的变化，再生成一份只带确认内容、由你决定是否发送的交接 Markdown。

## 下载

| 用在哪里 | 下载 | 怎么装 |
|---|---|---|
| DeepSeek Harness | [dsh-agent-session-memory-0.17.0.tgz](https://github.com/hangphuong3076-sudo/dsh-agent-session-memory/releases/download/v0.17.0/dsh-agent-session-memory-0.17.0.tgz) | 和 [install-dsh.cmd](https://github.com/hangphuong3076-sudo/dsh-agent-session-memory/releases/download/v0.17.0/install-dsh.cmd) 放在同一文件夹，双击 `install-dsh.cmd`；macOS / Linux 用 [install-dsh.sh](https://github.com/hangphuong3076-sudo/dsh-agent-session-memory/releases/download/v0.17.0/install-dsh.sh) |
| 玻尔·科学空间 | [scix-agent-session-memory-0.17.0-win-x64.zip](https://github.com/hangphuong3076-sudo/dsh-agent-session-memory/releases/download/v0.17.0/scix-agent-session-memory-0.17.0-win-x64.zip) | 在玻尔的插件管理里添加。介绍和源码在 [`bohrium/`](https://github.com/hangphuong3076-sudo/dsh-agent-session-memory/tree/main/bohrium) |

[查看 0.17.0 发布说明](https://github.com/hangphuong3076-sudo/dsh-agent-session-memory/releases/tag/v0.17.0) · [SHA256SUMS.txt](https://github.com/hangphuong3076-sudo/dsh-agent-session-memory/releases/download/v0.17.0/SHA256SUMS.txt)

评审意见逐条改了什么、怎么验证的，见[修改说明](https://github.com/hangphuong3076-sudo/dsh-agent-session-memory/blob/main/docs/review-fixes.md)。

## 0.17.0 使用提示

- 「项目」里勾选来源即读取一次。暂停只停止自动更新，手动刷新不会解除暂停。「找会话」和「项目」顶部可直接恢复。暂时无法读取的客户端列在单独的折叠栏，可关联 Markdown 导出目录。
- 从「更多」、阅读页或「接着聊」选「让 AI 总结」，一次最多五个会话。检查草稿后发送。模型可调用 `memory_read_session` 分页读取选中的已授权会话，按随包的「会话小结」技能整理要求、变更、依据和下一步。发送后，模型提供方可能收到工具返回的历史内容。
- Windows x64 的玻尔及 DSH 桌面版使用宿主 Python 和 NumPy。插件已内置 ONNX Runtime CPU 1.23.2 与 Tokenizers 0.22.1。首次只下载 MiniLM 权重及分词词表，合计约 135 MB。安装后自动用短文本验证编码，不运行 pip，不再创建或调用旧版私有推理环境。已校验的权重可以复用。没有模型也可正常全文检索。
- 其他平台保留原有安装方式。以下旧版更新记录中的私有环境步骤仅适用于未使用内置运行库的平台。

## 首次使用

1. DeepSeek Harness：把安装包和 `install-dsh.cmd` 放在同一文件夹，双击 `install-dsh.cmd`；玻尔：在插件管理里添加 ZIP。
2. DSH 打开后点左侧「会话汇总」；玻尔打开本地项目会话，在会话标题栏点「会话汇总」。
3. 打开就能看到最近的会话；在搜索框输入当时说过的话，或点「接着聊」把要点带进聊天输入框，由你检查后发送。
没有明确要求或结论的会话，可以点「让 AI 直接读这个会话」。

## 能做什么

- **空索引、更新中、部分失败、确实没有结果分开显示。** 尚无索引或刚登记目录时先给出状态和刷新入口；后台建库完成后，当前仍有效的查询自动重试。没有 MiniLM、没有联网时仍可关键词检索和回读原话。
- **来源、项目、时间、当前会话先限定，再排序。** 向量候选和全文候选都只从允许范围内取；同名但路径不同的项目不会混在一起，跨项目错误引用显著减少。
- **删除、掉线和重叠目录有据可查。** 只有完整成功扫描确认文件消失，才清理该目录独有的数据；断网、无权限、文件正在写入时保留上次可用内容并提示。关键词、向量、日报、旧候选和引用会同步失效。
- **多窗口与迟到答案互不覆盖。** 每个宿主、接收会话、来源会话有独立身份；比较结果按窗口保存，旧搜索结果晚到不会替换新列表。
- **生成交接草稿。** 从比较结果或检索结果直接进入，按规则区分用户原话、用户确认、助手建议、工具记录和导出原文；无法证明完成的事项不会写成已完成。当前要求、已被替代的旧要求、待确认事项和冲突分别列出，每条依据都能点回原话。
- **更稳的引用定位。** 标题或目录命中打开会话总览并标出命中字段；正文命中精确跳到原位置，覆盖长消息、中文、emoji、重复短语、跨页选段和内容已变更；带脱敏内容的引文也可点回原来的消息位置。
- **哪些地方会遮住密钥？** 工具操作摘要在保存前检查。七个 `memory_*` 工具返回给 AI 的内容、`asm` 命令结果、交接草稿，以及面板「复制原话」「复制」「放进聊天输入框」「让 AI 直接读这个会话」会用 `‹已脱敏›` 遮住能识别的密钥、口令和令牌。引用编号和位置仍可用于核对。
- **哪些地方仍能看到原文？** 本机原始会话和索引保留原文。面板中的搜索摘录和「看原话」可能显示原值，直接选中文字按 Ctrl+C、截图和屏幕共享也会带出原文。规则可能漏掉特殊写法，请在粘贴或发送前再次检查。
- **增量索引和启动性能。** 手动刷新和夜间任务不重复写库；无变更且索引完整时不重复编码。模型缺失、损坏或超时按规则降级为关键词检索。
- **首次授权自动建库，关键词先生效。** 启动后在后台自动扫描并先开放关键词检索；模型、分词器和 CPU 推理可用时自动分批建立个人向量索引，无需先点手动刷新。模型后装、修复或网络恢复后由后台检测并自动补建，无需重启；重启不重复编码。用户可暂停、继续或切到“仅关键词”；仅关键词模式不自动下载模型，切回自动向量后无需重启即会开始检查/安装。
- **只属于自己的个人词表。** 从已授权会话的标题和用户原话自动提取项目名、缩写、术语和文件名，独立存放在 `personal_vocab_*` 表，不改写手动词表 `aliases.json`。明确的全称-缩写定义只生成**待确认**建议，确认后才在所属项目内做别名扩展；拒绝、改名、删除、暂停和清空都保留明确选择，来源关闭或账号切换会立即撤销无关贡献。
- **拒答低置信候选。** 真实模型在只有弱语义证据时返回无匹配；词法证据充分时仍按原文命中，不因拒答门控误杀原有有效召回。结果用 `confidence`、`abstained`、`confidence_signals` 说明原因。
- **高级索引管理。** 「设置」里的「高级：索引、词表与修复」显示来源扫描、关键词索引、语义向量索引和个人词表状态，以及会话数、片段数、模型、磁盘占用、最近成功和失败原因；提供暂停/继续、重试/增量检查、重建向量/全部索引、清除个人索引（二次确认，不删原始聊天、手动词表或来源设置）和仅关键词模式。
- **按需扩展索引范围（0.12.0）。** 新安装默认只读最近 30 天尚未索引的会话；「设置」里的「收录范围」可切换 30 天、90 天或全部。缩小范围不会删除已索引内容，扩大范围会增量补扫。来源状态显示范围外数量；“重建全部索引”也按当前范围读取。可用 `AGENT_MEMORY_INDEX_DAYS` 设置初始范围（`0`/`all`/`off` 表示全部），面板或 CLI 保存的设置优先。
- **玻尔模型下载可见、可重试（0.12.0）。** 点击“下载语义模型”后面板显示下载进度或失败原因；失败后可直接重试。运行时安装在插件私有目录，不修改玻尔托管 Python。DSH auto 模式仍会首次自动下载，玻尔不会自动下载。
- **词表热点路径与存储优化（0.10.2）。** 停止短语改为预编译正则、中文 n-gram 归一化走快速路径并缓存、证据写入批量执行；每个词条每个会话保留 1 条可回读 mention 证据（定义关系证据保留），删除冗余 `personal_vocab_contrib_norm` 索引（schema v2，旧库原地升级、原表保留）。0.10.2 实测 240 会话冷扫描约 1.35 s（0.10.1 3.16 s）、10,000 会话全量扫描约 57.5–65.5 s（0.10.1 117.9 s）、10k 磁盘约 288 MiB / 302 MB（0.10.1 410 MiB / 430 MB）。
- **词表延后到首扫末尾批量补齐（0.10.3）。** 扫描持锁期间 `store_external` 不再逐会话抽取词表（关键词索引立即写入）；同一轮 `refresh` 末尾用批量事务 + 每条 SAVEPOINT 补齐变更词表，按每 200 条提交；最大中文词剪枝改为只检查已保留集合（与旧 top20 结果等价）。最终 5 轮基准（A=0.10.0，B=0.10.3）：keyword240 `scan_s` 1.456 s（0.10.2 上一轮 1.711 s，−14.9%）、`full_build_s` 2.205 s（2.534 s，−13.0%）、`newest_searchable_s` **0.631 s**（0.10.2 1.422 s，−55.6%；0.10.0 0.672 s）；1000 会话 cProfile 8.55→7.00 s；10,000 会话 `scan_s` 59.63 s（0.10.2 65.47 s，−8.9%），独立实测 50.43 s（0.10.2 57.46 s），home 约 300.7–301.4 MB。**词表仍需在首扫同轮末尾同步补齐，不是跨请求后台任务；10k 总时长仍是 0.10.0（23.9 s 基准）的约 2.5 倍。**
- **检索入口冷启动自动建库（0.10.4）。** DSH 加载后立即 `host.sync('startup')`（不再等 5 s 的 nightly 首 tick；同日重启也扫新会话）；`host-core` 对 `search`/`pair_search`/`vectors` 的冷库检索（`not_built` 且无扫描）或启动扫描进行中的首查，会等待 `sync('startup')` 后自动重查一次。manual/nightly/register 扫描进行中不阻塞检索；扫描失败保留可读结果并标注 `startup_error`；取消/停用仍抛出。每日报告 `vectors` 也带 `status`/`index` 状态。
- **无头模式与依赖声明（0.10.4）。** 新增 `headless.js`：只 import Node 内置与本地共享模块，不 import `@deepseek-ai/dsh-tools`/`index.js`/`bohrium/`，不启动 Harness 或玻尔也能检索/建库；`package.json` 增加 `peerDependencies: {"@deepseek-ai/dsh-tools":"*"}`（与玻尔 manifest 一致）；`requirements-optional.txt` 声明 `onnxruntime==1.23.2`/`tokenizers==0.22.1`，`requirements-dev.txt` 声明 `playwright>=1.40,<2`；另提供跨平台的 `install-minilm.py`。
- **跨平台与日志格式（0.10.4）。** Windows/POSIX 路径分组用同一套 `path_key`（Windows 盘符/UNC 路径在任意宿主按 ntpath 规范化）；文件锁沿用 `msvcrt`/`fcntl` 双分支并有跨进程锁测试；`log-format.js` 统一 `asm.log.v1` JSONL（UTF-8/LF、ISO UTC `ts`、`level/source/event/message`），DSH/玻尔/无头都接入；`scripts/logs.py` 把 PowerShell 5 `Tee-Object` 的 UTF-16 日志归一为 UTF-8/LF 并可校验 JSONL；`.github/workflows/ci.yml` 覆盖 Ubuntu/Windows/macOS × Python 3.11–3.13 + Node 24。
- **DSH 自动下载并安装本地模型（0.10.5）。** DSH 插件加载后，若 `model.ready===false`，后台运行 `install-minilm.py`：从固定公开 Hugging Face/ModelScope 源下载并校验 `model_quantized.onnx`（118,308,126 B）与 `tokenizer.json`（17,082,913 B），在插件私有 venv 按 `requirements-optional.txt` 安装 `onnxruntime==1.23.2`/`tokenizers==0.22.1`，通过 import 校验后写 `install-state.json`，随后自动补建语义索引。面板在下载/安装期间显示“正在自动下载并安装本地模型”，失败显示原因；DSH 重启会重试。`AGENT_MEMORY_AUTO_MODEL=0`（也接受 `false/off/no/disabled`）关闭自动网络安装；也可手动运行 `install-minilm.py`/`install-minilm.ps1`。玻尔/无头不自动下载。
- **ChatGPT 导出与索引进度（0.10.5）。** `chatgpt` 自动发现除下载/文档/桌面目录及 `ChatGPT` 子目录外，还会看一层 `chatgpt`/`export` 子目录（Windows 解压常见位置），并接受 `conversations (1).json` 等浏览器重名文件；unrelated 子目录不会被误导入。Codex/Claude/Kimi/ChatGPT 等原生来源逐个文件上报 `phase=scan,source,done,total`，面板顶部显示“正在更新 · ChatGPT 2/5”这样的真实进度，而不是只有不定进度条；ChatGPT 解析失败的份数写入来源备注。
- **ChatGPT ZIP/日期目录/逐会话进度与安装器互斥（0.10.7）。** `chatgpt` 在 Downloads/Documents/Desktop、`ChatGPT/` 及其 2 层子目录、以及一层 `chatgpt|export` 目录中，直接读取名称匹配 `chatgpt|export|conversations` 的 ZIP 里的 `conversations*.json` 成员（不写盘、不解压到文件系统；ZIP 内多份 `conversations (1).json` 也支持；空 ZIP/损坏 ZIP 只记失败），并兼容 `Downloads/ChatGPT/2025-12/` 这类日期子目录。单个导出文件（JSON 或仅含一份 JSON 的 ZIP）解析时按**会话**上报 `unit=conversation`，面板显示“正在更新 · ChatGPT 2/5 个会话”；多文件仍按文件上报；无 ZIP 可读时来源备注说明“发现 N 份 ZIP 但未找到可读取的 conversations JSON”。安装互斥：`install-minilm.py` 手动运行会获取与 DSH 控制器相同的 `.auto-install.lock`，第二个安装器直接拒绝（不覆盖正在安装的 state、不下载）；DSH 启动的子进程以 `AGENT_MEMORY_INSTALLER_LOCK_HELD=1` 跳过重复加锁/释放；`install-minilm.ps1` 改为委托 `install-minilm.py`，因此手动 PowerShell 也有进度、同一把锁和互斥。自动控制器的 timer/done 回调带 generation，effect 重跑不会再被旧回调改写。
- **模型恢复与安装状态收口（0.10.6）。** `host-core.reloadModel()` 现在通过 `tools.reset()` 重新计算 `separate` 并清零 mute 计数：模型解释器曾因崩溃/无响应被 `giveUp` 后，安装完成、修复或第二窗口签名变化触发 reload 时会再次尝试私有 venv，不再永久退回 base Python 直到重启。`install-state.json` 若处于 active 但 `.auto-install.lock` 的 PID 已不存在，`index_admin.install_state` 报告“自动安装已中断”（手动的 `install-minilm.py` 无锁仍按 active 处理）；`model.ready=true` 时残留 active/failed marker 在 `model_info` 与 UI 中都归为完成，不再长期轮询或附“安装失败”备注。安装期间 `index_manage:status` 返回 `vectors.state=building`、`vectors.error=''`，面板不再同时列出“失败原因：未部署本地模型”；空库时安装状态优先于“空库”。`markInterrupted` 与失败/完成状态写入都移到释放锁之前，避免旧窗口覆盖新窗口的 `starting`。仅关键词模式不自动下载；自动检查失败、安装失败（退避最长 300 s）或另一窗口持锁时会在本会话重试；切回自动向量后 ≤15 s 内开始检查。自动安装仍仅 DSH 桌面版，玻尔/无头需手动安装或宿主已有环境。
- **暂时离线保留已授权快照（0.10.2）。** 玻尔来源暂时不可读（带 `offline:true` 的 503 或网络失败）时，当前窗口保留上次已授权内容并显示“来源暂时不可用，以下为上次授权内容，可能过期；自动重试中”；期间不发送任何读/写请求；恢复后重新挂载取新结果。401/403、撤权或身份退休立即清空并显示 gate；显式关闭来源时后端立即清空派生数据，前端触发清空并重取（已加载旧卡片在重取完成前可能短暂保留）。普通业务校验 503 不当作离线，不冻结面板、不重挂载。冷启动离线没有缓存时仍只显示不可用提示。
- **dry-run 导出不再算完成（0.10.2）。** Bash `convert --dry-run` 等 dry-run/simulate 命令不再作为导出完成证据；真正的 `convert`、`git push`、`npm publish` 等仍可证明完成。
- **可回退的索引升级。** 旧版 `history-v1.sqlite` 原地升级，不要求删除数据库；DB 结构只做向后兼容的增补。0.9.0 仍能打开 0.10.0 写出的库，但不会显示 0.10.0 的新功能。

## DeepSeek Harness 安装细节

适用环境为 Windows 版 DeepSeek Harness 桌面版。安装脚本和对应版本的 `.tgz` 文件需要放在同一文件夹。

首次打开会读取已授权的会话。关键词检索可先使用，语义索引在后台补建。插件优先使用你指定的 Python，再查找 DSH 提供的运行环境，最后尝试系统中的 Python。找不到解释器时，请先修复 DSH 运行环境，或按下文指定自己的 Python 后重启。若安装脚本找不到安装位置，按提示把 `DeepSeek Harness.exe` 拖进窗口。

### macOS / Linux

把 `scripts/install-dsh.sh` 和 `.tgz` 放在同一文件夹，运行：

```sh
sh install-dsh.sh
```

脚本会在 PATH 和常见安装位置里找 `dsh`；找不到时用 `ASM_INSTALL_DSH=/路径/dsh` 指定。随包的 `zstandard`、`msgpack` 只有 Windows 版，其他系统请按脚本提示用 pip 安装。

### 其他安装方式

也可以在 PowerShell 中手动安装本地包：

```powershell
dsh plugin --profile desktop add --offline .\dsh-agent-session-memory-0.17.0.tgz
```

如需指定自备 Python，可设置 `AGENT_MEMORY_PYTHON`，然后安装基础依赖：

```powershell
$env:AGENT_MEMORY_PYTHON = 'C:\path\to\python.exe'
& $env:AGENT_MEMORY_PYTHON -m pip install -r .\requirements.txt
```

**语义检索与本地模型**：DSH 桌面版首次加载后会在后台下载公开的 MiniLM 模型并检查 CPU 推理组件（约 135 MB；不上传会话，不需要 API Key 或显卡），完成后自动补建语义索引。`AGENT_MEMORY_AUTO_MODEL=0` 或切到“仅关键词”可关闭自动下载；切回自动向量后无需重启。模型安装失败会退避重试。没有模型时，关键词、词典、原话回读、比较和接着聊仍可使用；玻尔版从面板的「设置」下载语义模型，无头模式可运行 `install-minilm.py` 或使用已有环境。

### 个人词表

`<store>\aliases.json` 仅在本地读取，默认位置为 `%LOCALAPPDATA%\AgentSessionMemory\aliases.json`；设置 `AGENT_MEMORY_DIR` 后位于该目录。支持 `groups`、`one_way` 和 `stopwords`，结构见 `aliases.example.json`。个人词表不会上传，也不包含在插件包内。

本轮另新增一份**自动积累的个人专业词表**，独立存储在主库 `history-v1.sqlite` 的 `personal_vocab_*` 表，**从不改写 `aliases.json`**；手动词表的 `groups`、`one_way`、`stopwords` 始终优先。

- **自动积累。** 只从当前已授权的 catalog（`sources`/`messages`，按来源启用与项目范围过滤）提取。`memory.store_external` 写入会话时增量更新，`refresh` 结束时同步，任何 `vocab` 调用也会做一次增量 sync；重复扫描同一会话不会增加频次，会话修改或删除会先撤销旧贡献。停止自动积累用 `vocab_pause`，清空用 `vocab_clear`，按当前授权范围全量重扫用 `vocab_rebuild`（保留确认/拒绝/改名等明确选择）。
- **提取内容与依据。** 标题与用户原话优先，助手/工具文本只帮助计数、不生成定义依据；候选包括缩写、术语、项目名和文件名；大小写与全半角归一但保留原写法。识别出的令牌、密钥、邮箱、手机号和敏感路径会从词表候选中排除，跨会话模板与重复粘贴不会成为词条。只有用户原话或标题里的**明确全称-缩写定义句**（如 `AP 指年度计划`、`AP 是…`、`…（AP）`、`简称 AP`、`AP：…`）才生成**待确认**建议；仅共现、拼写相近、助手推断或一次偶然使用不会建立同义关系。每条词条/关系带可回读的 `session`、`reference`、`offset`、`quote`（以及 `field`、`role`、`kind`、`time`）。
- **表。** `personal_vocab_state`（开关/状态）、`personal_vocab_files`（每会话扫描指纹）、`personal_vocab_contrib`（每会话每词的计数贡献）、`personal_vocab_evidence`（引用依据）、`personal_vocab_relations`（按项目保存的待确认/已确认关系）、`personal_vocab_choices`（确认/拒绝/改名/删除等用户选择）。
- **管理操作（`memory.dispatch`，均在授权栅栏内）。**

  | op | 主要参数 | 说明 |
  |---|---|---|
  | `vocab` | `status=all\|candidate\|pending\|confirmed\|rejected`、`kind=both\|terms\|relations`、`category`、`term`、`relation`、`limit`、`offset`、`scope` | 增量 sync 后列出词条/关系、状态、频次、项目分布与依据；`scope` 与检索使用同一套范围字段。返回 `settings`、`stats`、`terms`、`relations`、`counts`、`more`。 |
  | `vocab_decide` | `kind=term\|relation`、`id`、`action=confirm\|reject\|rename\|delete\|reset`；关系确认可带 `direction=short_to_long\|long_to_short\|both`（默认 `both`）；改名用 `surface`（词条）或 `short`/`long`（关系） | 确认、拒绝、纠正/改名、删除条目或关系，或清除选择重新待确认。拒绝的关系在重建后仍保持拒绝；删除关系会同时移除其定义依据。 |
  | `vocab_pause` | `paused=true\|false` | 暂停/继续自动积累；不影响已确认别名的检索增强。 |
  | `vocab_settings` | `accumulate`、`enhance`（布尔） | 持久化设置；`enhance` 默认开启，关闭后检索复现原始查询。 |
  | `vocab_clear` | — | 清空自动词条、频次、依据与关系，保留明确选择、设置和扫描指纹（未变更的会话不会立刻重新灌满）。 |
  | `vocab_rebuild` | — | 清空自动数据后按当前授权 catalog 全量重扫，并保留确认/拒绝/改名选择。 |

- **个性化检索。** 已确认的个人别名在范围/授权筛选**之后**注入 `session_search`：只作用于关系所属项目内可见的会话，时间范围也需覆盖其定义依据；同一缩写在没有选定项目时若对应多个不同含义，不扩展、不擅自选唯一含义。手动词表拥有同名来源词，停用词既不会扩展也不会被推荐。结果新增 `personalization={enabled, aliases:[{from,to,relation,direction,groups}]}`（只列本次查询实际注入的别名），每个候选新增 `reasons`（`original` 原文命中、`alias` 确认别名扩展、`semantic` 语义相似）与 `aliases`；原有 `matched`、`hit`、`semantic` 等字段不变。开关可用 `vocab_settings {enhance:false}` 持久关闭，或在单次 `pair_search`/`search` 传 `enhance:false`；关闭后结果与原始查询一致。
- **撤权与切换。** `set_source`、`authorize`（账号/scope 切换）、`ingest`、`refresh`、删除会话都会同步撤销对应词条、频次、依据与别名；`vocab` 列表与检索只使用当前授权范围内的内容。`vocab_decide`、`vocab_clear`、`vocab_rebuild` 等写操作同样受宿主 authority 栅栏保护。

### 索引管理与后台任务

面板“索引管理”调用 `memory.dispatch` 的 `index_manage`（也在 `host-core.js` 的面板允许参数内）：

| action | 附加参数 | 说明 |
|---|---|---|
| `status` | — | 返回 `model`（文件校验/依赖/原因）、`model_mode`、`paused`、`index`、`keyword`、`vectors`、`vocab`、`disk`、`last_success`、`running`、`failed`。 |
| `pause` / `resume` | — | 暂停或恢复后台扫描/编码。暂停时 `sync`/`minilm_index` 明确返回 `paused`/`skipped`，不开启新的编码；已完成的批次保留。 |
| `set_model_mode` | `mode=auto\|keyword` | 仅关键词模式会跳过向量建库并让检索强制走关键词，且不自动下载模型；恢复 auto 后后台检查（≤15 s）会自动检查安装/补建。 |
| `rebuild` | `mode=vectors\|all`, `confirm=true` | 重建向量保留关键词索引；重建全部会清空派生索引并从原始会话重新读取。 |
| `clear` | `confirm=true` | 清除派生索引（来源、会话索引、向量、日报缓存、个人词表统计/选择）；不删除原始聊天、已关联目录、来源策略和手动词表 `aliases.json`。 |

模型后装：`index.js` / `bohrium/host.js` 启动模型监视器（`model-wake.js`），检测到 `model_quantized.onnx` 与 `tokenizer.json` 的签名变化且上次索引因缺模型/校验失败/暂停而需要重试时，自动触发一次增量扫描和向量补建；DSH 内部实现与真实模型 E2E 见交付报告。`memory_*` 工具之外的管理操作仅由本地面板/运维脚本使用，不新增云端工具。

## 安装：玻尔科学空间

玻尔版使用与 DSH 版同一套共享核心（`memory.py`、`index_store.py`、`session_search.py`、`handoff.py`、`statements.py`、`settings.py`、`ui/panel.js`）、同一词典和同一交接规则；`bohrium/` 只包含宿主入口、授权范围适配、运行时和打包，没有第二套检索算法。

- 目标环境为 Windows x64、玻尔·科学空间 0.11.15 及其托管 CPython 3.12，至少自带 NumPy。
- 在玻尔「插件管理」中添加本地插件 `scix-agent-session-memory-0.17.0-win-x64.zip`；若提示需要重启，请重启玻尔。不要把它当技能文件导入，也不要手动改动宿主 Python 环境。
- 打开一个**本地项目会话**，在会话标题栏点「会话汇总」。面板固定属于打开它的会话和项目；切换会话、项目或关闭页签后不会保留上一个项目的旧结果。
- 七个 `memory_*` 工具在当前项目会话中同样可用。玻尔版默认只读取宿主当前授权给账户的根会话（经 `brainSessionAccess` 过滤后再 `ingest`），不通过全量扫描 `brain.db` 绕过授权；默认只启用 `bohrium` 来源，其余本地来源需在面板「来源」中显式开启。
- 详情和数据位置见包内 bohrium/README.md。0.11.15 的真实 CLI 与合成会话隔离联测通过，未在个人账号的真实桌面中验收。

## 数据在哪里

| 宿主 | 默认位置 | 可覆盖 |
|---|---|---|
| DeepSeek Harness | `%LOCALAPPDATA%\AgentSessionMemory\history-v1.sqlite` | `AGENT_MEMORY_DIR` |
| 玻尔科学空间 | `<DSH_HOME>\agent-session-memory-bohrium\store\history-v1.sqlite`（回退 `%LOCALAPPDATA%\BohriumAgentSessionMemory`） | `AGENT_MEMORY_BOHRIUM_DIR` |
| MiniLM 模型（DSH 可选） | `%USERPROFILE%\.dsh\storages\agent-session-memory\models\minilm-l12-q8` | `AGENT_MEMORY_MODEL_DIR` |

索引、日报、选择状态、个人词表都只在本机。测试和仓库不包含真实私人会话、索引、密钥或日志；发布包不包含 `store/`、测试、基准或构建缓存。

## 无头模式（不启动 Harness / 玻尔）

`asm` 是一次性命令行入口（实现位于 `headless.js`）：只 import Node 内置模块与共享 `host-core.js`、`tool-render.js`，不 import `@deepseek-ai/dsh-tools`、`index.js` 或 `bohrium/`。没有 DeepSeek Harness、玻尔或对应 npm 包也能运行；它复用共享 `host-core.js`、`tool-render.js`、`search-worker.js` 与 `memory.py`，不复制检索算法，也不启动夜间定时器。每个命令结束都会 `await host.stop()` 关闭 Python 子进程。

安装本地打出的 npm 包后可直接使用 `asm`：

```powershell
npm install --global --legacy-peer-deps .\dsh-agent-session-memory-0.17.0.tgz
asm recent
asm search "最近的方案" --text
asm show <会话ID> --page 2 --text
asm status --text
asm --home .\.headless refresh --days 90
asm --home .\.headless refresh --days all
```

直接运行 `asm` 显示简短用法，`asm help` 显示完整帮助。默认终端输出文字，管道与 Agent 调用输出 JSON；可用 `--text`、`--json` 或 `--pretty` 明确指定格式。

- `--home <dir>`：无头模式的数据目录，默认 `AGENT_MEMORY_HEADLESS_HOME` 或 `~/.agent-session-memory-headless`，包含 `store/` 与 `models/`。无头 `asm` 的 DSH 来源只在 `$DSH_HOME/sessions` 存在时使用它，否则读 `~/.dsh/sessions`；不会在 `--home` 下创建 DSH `home/`，也不写真实 DSH 会话目录。插件宿主路径不同：DSH 宿主设置 `DSH_HOME` 后固定用该目录，不因缺少 `sessions/` 回退；未设置才用 `~/.dsh`。玻尔插件忽略注入的私有 `DSH_HOME`，固定用 Python 进程家目录的 `~/.dsh`，且 DSH 来源默认关闭，用户开启后才读。其他本地来源仍按共享核心的默认来源策略从当前用户目录读取；测试或隔离运行请同时重定向 `HOME`/`USERPROFILE`/`AGENT_MEMORY_USER_DIR`/`AGENT_MEMORY_ZCODE_DB`/`AGENT_MEMORY_CHATGPT_EXPORTS` 等路径。
- `--python`：基础 Python 优先级为此参数、`AGENT_MEMORY_PYTHON`、PATH 中非空的 `python`/`python3`、DSH 主运行时、系统默认名；`--model-python` 可单独指定语义环境。可选语义依赖见 `requirements-optional.txt`，不会自动下载模型。
- `recent [--limit N] [--project <cwd>]` 浏览最近会话；`search <query>` 支持 `--sort relevance|newest|oldest`、`--limit N`、`--project <cwd>`、`--keyword`；`show <session> [--page N]` 查看每页 20 条的全文。`refresh --days <N|all>` 保存索引范围并读取会话，`add-archive <name> <folder>` 登记并读取目录，`status` 查看收录情况，`call <op> --args '<json>'` 可执行其余操作。
- `--json` 和 `--pretty` 保持 JSON 输出；`--text` 使用面向人的文字。未指定格式时，终端输出文字，管道输出两空格缩进的 JSON。成功退出 0；`recent` 或 `search` 无结果退出 1；参数错误退出 2。文字模式的进度和错误以普通文字写入 stderr；JSON 模式的错误仍是单行 `asm.log.v1` 日志，不混入 stdout。
- 与 DSH/Bohrium 的关系：三者共用同一套 `host-core.js`、`memory.py` 和 `history-v1.sqlite` 结构；DSH 的 `index.js` 与玻尔的 `bohrium/host.js` 只是各自宿主适配，`headless.js` 是独立的第三种入口。玻尔 ZIP 也包含 `headless.js`、`requirements-optional.txt` 和共享核心，解压后可以直接用 Node 跑无头命令。

## 怎么用

1. **找会话。** 默认页显示最近的会话；也可输入当时说过的话、文件名或关键词，按来源、项目、时间筛选并排序。候选先按来源/项目/时间/当前会话限制再排序；标题或目录命中会明确标注，正文命中可点回原句。
2. **按段浏览。** 在会话卡片的「更多」里点「按段浏览」查看上下文；可以跨页勾选，复制带会话、消息引用和字符偏移的 Markdown。对话内容只是引用，不会被执行。
3. **比较。** 在「比较」页选两个会话，按用户要求、助手建议和依据对照，并显示由确定性规则给出的需求变化账本。条件是否改变由规则提示，最终以点击双方原话后的判断为准。
4. **接着聊。** 从检索结果或比较页打开接续页。默认简版只列当前要求、已完成及依据、待确认事项、下一步；展开后可看已替代的旧要求、冲突双方、来源和字符数。可以勾选、移除、预览并检查内容；有可用的插入接口时点「放进聊天输入框」，否则复制。任何宿主都不会自动发送。
5. **每日汇总。** 打开「每日汇总」页签，切换日期、按项目筛选、查看当天高频词。日报中的引用和原话回读同样带存在性检查。

### 交接的判定规则

- 只有用户原话、用户明确确认，或用户自己作出的选择能进入「当前要求」；助手的建议、计划、问句和反事实默认只进入「待确认」或仅作参考。
- “改为/换成/取消/不要/不希望/不接受/不考虑/除了…”等常见中文和英文变更说法按固定句法规则解析；“希望/建议/如果/是否/据说”等语气不会绕过规则。
- 没有充分依据时保留双方原话，让用户选择；时间缺失或先后不可比较时不会擅自把后出现的当成最新决定。
- 「已完成」必须有用户确认或成功的工具记录；仅凭助手声称完成不会写成已完成。
- 每条草稿依据在返回前重新校验当前消息；已删除或已改写的引用会明确标为失效，不写进正文。

## 状态与故障排查

- **未建立索引 / 正在更新 / 部分来源没有读到 / 确实没有结果** 是不同状态。没有模型时显示“现在按关键词找”；模型不可用或超时时显示原因并自动改用关键词。「设置」里的「刷新」可重试当前来源；已登记目录会在首次读取后自动可搜。
- **部分来源没有读到：** 通常是来源目录不存在、无权限、文件正在写入或数据库被锁定。此前读到的内容会保留并标记为上次可用内容；恢复后再次刷新即可，不需要删库。
- **来源开关：** 关闭来源会立即移除该来源在索引中的可见内容，并在后台刷新时继续跳过它；重新开启后会在下一次刷新重新读取。来源状态、最近成功时间和 `documents` 只统计当前启用的来源。
- **升级后不显示新功能或想回退：** 先完全退出宿主，备份索引目录中的 `history-v1.sqlite`（如有 `-wal`/`-shm` 一并备份）。0.10.4 不改变 schema（仍是 v2）；可以直接安装 0.10.3、0.10.2、0.10.1 或 0.10.0 包回到旧版，旧数据库仍可打开；0.9.0 也能读取 0.10.0 的旧库。回退前若新版本正在运行，请先退出宿主，避免两个版本同时写入。
- **没有面板或没有进程：** 没有面板启动时索引仍可由宿主定时任务完成；停用插件或退出宿主后不应留下 Python 子进程。若看到残留，请先完全结束宿主后再重试，并记录宿主日志。

## 开发与验证

仓库中的测试全部使用合成会话和临时目录，不读取真实私人会话。隔离运行器会把 `HOME`、`APPDATA`、`DSH_HOME`、`AGENT_MEMORY_*` 等用户目录重定向到一次性临时目录：

```powershell
python -B -X utf8 scripts/isolated.py -- python -B -X utf8 -m unittest discover -s . -p "test_*.py"
node --test host-core.test.mjs night-schedule.test.mjs tool-render.test.mjs ui.test.mjs
node --test headless.test.mjs
python -B -X utf8 scripts/build_client.py --check
```

在 Windows x64 直接使用宿主 Python 及内置推理组件。其他平台的真实 MiniLM 测试另用装有 `onnxruntime`/`tokenizers` 的 Python 并通过 `--model` 指定公开模型目录；真实玻尔适配用 `bohrium/verify_harness.py` 在模拟桌面外壳下验证。性能对照、修改前后报告、安装包 SHA-256 与未验证项由本轮交付目录中的报告提供。

### 依赖声明

- **基础 Python**：DSH 桌面版的 CPython 3.12 自带 NumPy；玻尔托管 CPython 3.12 也提供 NumPy。两个插件包用 `vendor/` 补齐 zstandard、markdown-it-py、mdurl 和 msgpack。自备其他版本的 Python 时，`requirements.txt` 可安装这些基础组件。`peerDependencies` 只声明 DSH 宿主提供的 `@deepseek-ai/dsh-tools`（与玻尔 manifest 一致），没有额外的 npm 运行时 `dependencies`；无头 CLI 不使用该 peer。
- **其他平台的可选语义检索依赖**：`requirements-optional.txt` 固定为 `onnxruntime==1.23.2`、`tokenizers==0.22.1`，与 `install-minilm.ps1` 及 DSH 自动安装器的版本一致：

  ```powershell
  python -m pip install -r .\requirements-optional.txt
  ```

- **开发/UI 测试**：`requirements-dev.txt` 声明 `playwright>=1.40,<2`。浏览器测试还需要 Chrome/Chromium 和 React UMD；用 `ASM_CHROME`、`ASM_REACT_UMD` 指向它们；如果 Playwright 装在非默认 site-packages，可用 `ASM_PLAYWRIGHT` 指定：

  ```powershell
  python -m pip install -r .\requirements-dev.txt
  $env:ASM_CHROME = 'C:\Program Files\Google\Chrome\Application\chrome.exe'
  $env:ASM_REACT_UMD = 'D:\vendor\react-umd'
  ```

### 跨平台与日志格式

- **路径**：`index_store.path_key/path_name/is_absolute_path` 对 Windows 盘符/UNC/`\\?\` 路径在 Windows 与 POSIX 上用同一 ntpath 规则规范化，原生 POSIX 路径用 `os.path`；项目分组、scope 匹配、目录分类和日报分组共用该规则。真实本机路径读写仍由各平台自身 `pathlib`/`os.path` 完成；`test_round5_platform_log.py` 的跨进程锁用例在 Windows（msvcrt）与 Linux（fcntl）均通过。
- **自动安装与回退**：DSH 桌面版首次加载（仅 auto 模式）会自动调用 `install-minilm.py`（模型目录默认 `~/.dsh/storages/agent-session-memory/models/minilm-l12-q8`，其他平台的 venv 默认 `~/.dsh/storages/agent-session-memory/minilm-runtime`，均尊重 `AGENT_MEMORY_MODEL_DIR`/既定路径），状态写在模型目录的 `install-state.json`，可从 `index_manage:status` 的 `model.install` 读取。active marker 若带着已死 PID 的 `.auto-install.lock` 会被报告为“自动安装已中断”；模型已 ready 且三个运行时真实 import 成功时残留 active/failed marker 归为 done。`AGENT_MEMORY_AUTO_MODEL=0` 或仅关键词模式可关闭自动下载；失败/首次检查失败按退避在本会话重试（30 s 起、最长 300 s）；`install-minilm.py` 为跨平台实现（创建插件私有 venv、按 `requirements-optional.txt` 安装并校验 import），手动运行会获取与 DSH 控制器相同的 `.auto-install.lock` 并写 `install-state.json`，已有活锁时直接以退出码 2 拒绝且不改动正在安装的 state；DSH 控制器启动的子进程以 `AGENT_MEMORY_INSTALLER_LOCK_HELD=1` 复用控制器已持有的锁。`install-minilm.ps1` 现委托 `install-minilm.py`，因此 Windows PowerShell 手动安装也具备同样的锁、进度与失败状态。玻尔/无头不触发自动下载。
- **CI**：`.github/workflows/ci.yml` 的矩阵是 `ubuntu-latest`、`windows-latest`、`macos-latest` × Python 3.11/3.12/3.13 + Node 24；真实模型、Playwright/Chrome/React 未安装时测试明确 skip，不伪造结果。
- **日志**：`log-format.js` 导出 `formatLog/logRecord/parseLog/logWriter`，固定 `schema=asm.log.v1`、UTC ISO `ts`、`level`、`source`、`event`、`message`，其余字段按名称排序；一条记录一行，换行由 JSON 转义。DSH 用 `dsh`、玻尔用 `bohrium`、无头 JSON 模式用 `headless`；无头 `--text` 的进度和错误使用普通文字。日志只记错误摘要，不写会话正文。`scripts/logs.py normalize <in> [out] [--jsonl]` 把旧 PowerShell `Tee-Object` UTF-16、UTF-8 BOM、CRLF 归一成 UTF-8/LF 并校验 JSONL；`scripts/isolated.py` 的测试日志本来就是 UTF-8/LF。

## 引用与致敬

| 作者与项目 | 具体贡献和本项目的使用方式 |
|---|---|
| [HarryHeYu · sessionFlow](https://github.com/HarryHeYu/sessionFlow) 与 [dsh-sessionflow](https://github.com/HarryHeYu/dsh-sessionflow) | 跨 Agent 查找历史、按当前问题组织交接背景，以及在 Harness 中接续工作的设计启发。 |
| [yckbz · zotero-vectorize](https://github.com/yckbz/zotero-vectorize) | 借鉴条目级与正文分段检索、增量索引、从命中位置回到原文的思路。在这里，对应的是「会话 → 消息片段 → 发言位置」。 |
| [Sentence Transformers · 多语言 MiniLM](https://huggingface.co/sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2) 与 [Xenova · ONNX 版本](https://huggingface.co/Xenova/paraphrase-multilingual-MiniLM-L12-v2) | 直接使用上游预训练模型、量化权重及分词器进行本地推理。权重按需从上游下载。 |
| [Paul Andrew Denisowski、CC-CEDICT 社区与 MDBG](https://www.mdbg.net/chinese/dictionary?page=cedict) | 随包词典源于 CC-CEDICT。转换脚本筛选短释义、统一大小写并生成双向索引，改编词典沿用 CC BY-SA 4.0。[词典许可及改动](DICTIONARY-LICENSE.txt) |
| [mblode · agent-skills](https://github.com/mblode/agent-skills) 与 [thedotmack · claude-mem](https://github.com/thedotmack/claude-mem) | 分别用于可重复的工具对照和功能比较。上游 SKILL 与脚本保留在原项目。 |
| [tt-a1i · Archify](https://github.com/tt-a1i/archify) | 用于绘制 README 的本地检索流程图。 |

本项目独立实现桌面来源适配、项目归类、晚间日报、原话引用、会话级结果聚合、两段方案对比、需求变更账本、交接草稿与跨页选段。sessionFlow 和 zotero-vectorize 对这里的影响是产品与检索设计；运行插件无需安装这两个项目。

## 版本记录

### 0.15.0

按评审意见修改：

- **检索时自动读新会话。** 第一次检索会自动建库；之后检索时会顺带读取新会话，读到了就重新查一遍再回答。面板不等待，先显示已有结果，读完自动刷新。AI 工具最多等 1.5 秒，命令行最多等 4 秒；没有找到时最多等 20 秒。30 秒内读过、而且已经找到结果时，不重复读。直接运行 `memory.py` 检索也会先读取。
- **没有网页连接也能注册工具。** `index.js` 不再强制依赖 `connection`：无头会话注册七个检索工具，有网页连接时再挂面板。`package.json` 已声明 `@deepseek-ai/dsh-tools`。
- **Codex 日志的另一种写法。** 有些日志只在 `response_item` 里保存对话，以前读不到，现在能读；Codex 自动插入的环境说明不算你说的话。升级后会把以前读空的日志自动重读一次。
- **macOS / Linux。** 新增 `scripts/install-dsh.sh`，系统解释器优先找 `python3`。这两个平台没有真机可测，只验证了脚本逻辑。
- **许可。** 代码使用 MIT 许可，见 `LICENSE`；词典沿用 CC BY-SA 4.0。

交接草稿：

- 改口、作废、取消、恢复和重申，都按“说的是哪一条”处理。旧值移到“已被替代的旧要求”，“前面那个作废”这类话不再当成任务，重申不再重复列。
- 只回答一个数时，从你的提问或助手给的选项里补上对象和单位。补不出来就列在“没有归类”等你核对，不猜。
- “先停下”“暂时别改了”列为待确认，不再当成要交付的任务。你没有回应的助手建议仍能找到，默认不勾选；采纳后保留它说的是哪张图。
- “导师说：”“审稿意见如下：”后面的几行按转述处理，默认不勾选。你接着说“按这个改”，才算你的要求。
- 旁注（“旧宽度作废”“其他不变”）附在它所属的要求下面。草稿开头会写明还有几句没有归类、没有写进来。
- 在草稿里逐条勾选时，不再每次重读整段对话，长会话里明显更快。
- 认得更多日常说法：“上限说错了，应该是 4.38”“超时改成 40 秒”“恢复到右上、1.38 pt 那版”“重试次数：3；命名：fig_01”。只是在讲背景、结果或别人意见的话，不再列为要求。

**仍会出错的地方**：很省略的回答（“4.2，前面那个选项”）、一句里用顿号连着列很多项、用别的词指同一件事（“开头不讲题了”指前面的“先复习”），可能漏掉或留下旧值。写进草稿前请核对“当前要求”和“没有归类”。

### 0.14.14

- 重申相同数值时，保留前一句明确指定的对象和单位。多个对象都可能对应这个数值时，保留原要求，短答留给用户核对。

### 0.14.13

- 同一会话已经选好主图格式时，助手另提的附图导出建议只保留在待确认。勾选建议后才会在下一步提醒核对。

### 0.14.12

- 图宽、图高和字号可按对象分别保留、改口或取消。短答只有在上文能唯一确定字段和单位时才补全。未分配给宽高的数值默认不勾选，保留原话供核对。
- 未决定的格式选择在待确认和下一步各列一次。保留用户问题和助手建议，不能用一个确认按钮同时采纳多个互斥选项。

### 0.14.11

- 确认主图格式后，单独导出图例等建议仍可核对。报告里已有的批次号、样品编号等背景说明保留在未归类区，默认不勾选。

### 0.14.10

- 同时回答尺寸和格式时，“按”“选”等简短答法也能匹配上一条用户提问中的明确选项。只在提问、取值和格式可以对应时拆分。

### 0.14.9

- “接着聊”能把图宽和文件格式的明确答复分别列出。对于同一轮已答的格式选项，不再重复提示相关建议。其他对象仍需分别核对。
- 增加口语化尺寸设置、字号更正和撤回旧值的识别。当助手只给出两个没有指明对象的数值，用户说“先记下”时，会显示助手原话供核实，默认不勾选。
- 仍有未归类的句子时，标题会说明默认不带入草稿。请展开核对。查看文件、核对数据的下一步沿用原话。

- DSH 停止模型安装时，如果系统拒绝终止进程，会继续阻止第二次安装，等待安装器关闭后再释放锁。停止请求返回不代表已经退出。

### 0.14.8

- “接着聊”可区分修改导出份数与另外追加一份，跟踪同一会话里撤回的字体和图例设置。请用“看原话”核对旧要求与替代依据。
- 草稿主题可同时包含图宽和 PDF。前一条用户提问中有明确选项时，可以识别字体选择和宽高分别确认。无法唯一对应的取值提示“待确认”，默认不勾选。
- 增加常用横纵轴范围、温度区间、角度范围内精修和图例位置的识别。其他表达仍可能漏记，请检查“没有归类”再交接。

### 0.14.2

- 玻尔面板将已收录的当前会话单列，检索也包含它。AI 工具默认仍排除当前会话。项目、账号和来源授权仍然有效。
- 单独检索小数或常见英文文件名时，按完整值定位原文，避免只匹配小数尾数或扩展名。
- 用户明确选择前文宽度等尺寸时，草稿保留对象、数值和两条原始依据。识别出尺寸选择但无法唯一对应时，请检查“没有归类”。原因说明随原话保留，不单列为操作要求。交接前仍须核对遗漏。

### 0.14.1

“接着聊”按分句整理多条要求。其他会话后来追加的要求、未归类的原话，以及要求推翻规则或外传凭据的指令，可在草稿页逐项检查。默认不把这些内容带入草稿。 DSH 安装包已去掉固定的 Python 命令。

### 0.14.0

打开面板先看到最近的会话。首次读取时边扫描边显示结果。“接着聊”默认只整理你选的会话。该版安装包的默认设置会跳过 DeepSeek Harness 自带的 Python。

### 0.13.0

你写过的一句话现在能直接搜回原会话：含有整句原话的会话排在最前，自己说过的又排在助手复述之前。索引更小、检索更快，大量会话时语义检索也留在内存里完成，除上面这条排序规则外，结果与之前一致。`asm` 命令不再多等 1 秒。升级后第一次打开会整理一次旧索引，会话很多时需要几秒。

### 0.12.0

默认只为尚未索引的会话读取最近 30 天，面板可切换 30 天、90 天或全部；已索引内容不会因缩小范围删除，范围外数量会显示并可补扫。玻尔新增语义模型下载状态、进度与失败重试；无头 `asm` 增加 `recent`、`refresh --days` 和长任务进度。DSH 仍只在 auto 模式首次加载后自动安装；玻尔需用户点击模型按钮。

### 0.10.7

保留 0.10.6 的日报、项目分类、比较、导入、跨页选段和六个 `memory_*` 工具，以及自动 Embedding、模型后装、个人专业词表、低置信拒答与索引管理面板；所有检索、比较、交接和日报都可在本机完成，不依赖云端模型或 API Key。0.10.5 起 **DSH 桌面版首次加载时自动在后台下载公开 MiniLM 模型并安装 CPU 推理依赖**，面板显示自动安装状态并在就绪后自动补建语义索引（不把 135 MB 权重打进包；可用环境变量关闭）； ChatGPT 导出自动发现、Codex/Claude/Kimi/ChatGPT 等来源的逐文件进度在 0.10.5 加入。0.10.6 修复了 `giveUp` 后 `reloadModel` 无法恢复、强杀/`ready` 状态收口、安装中同时显示失败原因、仅关键词模式仍下载、手动/自动并发、ready 不检查 numpy 等问题。0.10.7 继续解决：**ChatGPT 导出 ZIP 可直接读取（无需解压）、`ChatGPT/` 下的日期子目录也扫描、单个大 JSON 按会话上报进度**；`install-minilm.py`/`.ps1` 都持有同一 `.auto-install.lock` 并写 `install-state.json`（无需再担心手动/自动互相踩）；自动控制器在 effect 重跑时用 generation 隔离旧 timer/done 回调。
