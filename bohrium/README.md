# 会话汇总 · 玻尔科学空间版 0.15.0

会话汇总是玻尔·科学空间里的对话记忆插件。换了会话或 AI 助手，之前定过的参数、否决过的方案常常找不回来。它在本机为旧会话建索引，输入当时说过的一句话或关键词，就能找到那次讨论并点回原话。点「接着聊」，它把当前要求、已改掉的旧要求和没定的事分开列出，每条附原话，由你勾选后放进聊天输入框，不会自动发送。默认只读取玻尔里已授权的会话，可在设置中加入 Codex、Claude Code、DeepSeek Harness 等来源。索引只存在本机，交给 AI 的内容会遮住能识别的密钥。

**下载**：[scix-agent-session-memory-0.15.0-win-x64.zip](https://github.com/hangphuong3076-sudo/dsh-agent-session-memory/releases/download/v0.15.0/scix-agent-session-memory-0.15.0-win-x64.zip)

这个文件夹只放玻尔专用的部分：入口、授权、面板外壳和打包脚本。检索、比较和交接的代码与 DeepSeek Harness 版共用，在仓库根目录。

## 首次使用

1. 在插件管理里添加 `scix-agent-session-memory-0.15.0-win-x64.zip`。
2. 打开一个**本地项目会话**，在会话标题栏点「会话汇总」。
3. 打开就能看到最近的会话；搜索框输入当时说过的话，或点「接着聊」把要点放进聊天输入框，由你检查后发送。
没有明确要求或结论的会话，可以点「让 AI 直接读这个会话」。

## 能做什么

面板默认列出最近的会话，也可按关键词找回原话、查看全文、比较两次讨论的变化并生成聊天草稿。玻尔版与 DeepSeek Harness 版使用同一套 `ui/panel.js` 面板、`host-core.js` 进程调度、`memory.py` 检索/比较/交接代码和同一个词典；`bohrium/` 只提供宿主入口、授权范围读取、运行时环境和打包。

## 安装与宿主说明

目标环境为 Windows x64、玻尔·科学空间 0.11.13（实测 Brain 为 Node 24.22.1）及其托管 CPython 3.12。

若宿主提示需要重启，请重启玻尔。不要把 ZIP 当成技能文件导入，也不要改动宿主 Python 环境。面板固定属于打开它的会话和项目；切换会话、切换项目或关闭页签会丢弃旧结果和未完成的请求。没有项目目录的会话不打开面板。也可以让当前会话的 Agent 使用六个同名工具：`memory_find_sessions`、`memory_continue_session`、`memory_compare_sessions`、`memory_read_quote`、`memory_search_daily_reports`、`memory_daily_evidence`。

面板只调用一个 exact 路由：`/api/session-memory.overview`（GET 读取当前会话的项目信息，无 `sessionId` 时为健康检查；POST 为 `{op, …, sessionId}`）。SciX 0.11.13 的普通扩展路由不允许点号，因此不能使用 `/agent-session-memory/api/session-memory.overview`；`/api/…` 下允许该操作名。

## 只读取当前授权范围

- 启动、定时任务、手动刷新和第一次打开面板都由 `bohrium/host.js` 的 `beforeSync` 先向宿主读取目录，再调用 `brainSessionAccess(..., filter)`。只把授权通过的根会话交给 `ingest`，子任务、维护会话和未授权会话不会进入索引；每次请求、每次工具调用前后还比较授权范围与身份 generation，变化时丢弃本次结果。
- `bohrium` 来源**不会**通过 `native_sources.bohrium()` 扫描本地 `brain.db`。`AGENT_MEMORY_HOST=bohrium` 时 `sync_native` 跳过本地玻尔库，只接收 `ingest` 的授权快照；不依赖数据库文件路径，也不会因为缺库、锁库或一条坏事件而绕过授权。坏会话保留上次内容并标为部分失败，其余会话照常更新。
- 默认只启用 `bohrium` 来源；`dsh`、`zcode` 以及其他本机来源在关闭时不会被后台读取。用户可在面板的「来源」里显式开启其他本地来源；其余来源仍需用户主动授权。关闭 `bohrium` 来源会清空玻尔索引并停止 ingest。
- 历史文本只作为引用展示和生成交接材料，不被执行。面板和工具只接受当前会话标识由宿主路由解析；模型不能传入 `chat`、`host` 或请求序号来冒充别的会话。

## 数据位置与隔离

玻尔版有自己的目录，不复用 DeepSeek Harness 的 `%LOCALAPPDATA%\AgentSessionMemory`：

- 默认：`<DSH_HOME>\agent-session-memory-bohrium`。在玻尔中 `DSH_HOME` 是宿主插件家目录 `<BRAIN_DATA_DIR>\plugins\home`，升级和卸载后仍保留，插件包目录不是数据目录。
- 若宿主没有提供 `DSH_HOME`：`%LOCALAPPDATA%\BohriumAgentSessionMemory`。
- 可用环境变量 `AGENT_MEMORY_BOHRIUM_DIR` 明确指定其他目录；不要指向 DSH 的索引目录。

目录内的 `store\history-v1.sqlite` 保存索引、日报、来源状态、会话级候选和比较，`models\` 为玻尔版保留的模型位置（当前包不带模型），`host-home\` 是缺少宿主 `DSH_HOME` 时子进程的隔离家目录。玻尔版 DSH 来源忽略注入的私有 `DSH_HOME`，固定读取 Python 进程家目录的 `~/.dsh/sessions`，且默认关闭；用户显式启用后才读取。配置/日报/选择状态都在这个独立目录，不写用户真实 DSH 目录，也不向任何网络地址上传内容。

## 运行时与检索能力

- `bohrium/runtime.js` 只通过 `ctx.get('brainPython').resolve({ signal })` 取得托管 Python，并给它 `-s -B`。Python 子进程沿用该工具给出的白名单环境，并只从宿主进程补入代理变量；`BRAIN_AUTH_TOKEN`、`SCIX` 令牌、`BRAIN_KEEP_*` 等不会传入。点击下载时会在插件私有目录创建 venv 并运行 `pip` 安装 CPU 推理依赖；不会修改玻尔托管 Python，也不会运行 `npm install`。
- 托管 Python 已有 NumPy；ZIP 另外带有 `vendor/` 中的 zstandard、markdown-it-py、mdurl 和 msgpack，因此关键词检索、压缩会话读取和 Markdown 排版无需另装基础依赖。没有 `onnxruntime` 或 `tokenizers` 时，语义检索会降级为关键词并显示原因；模型不是回读原话的前提。可选 CPU 语义依赖固定在 `requirements-optional.txt`（`onnxruntime==1.23.2`、`tokenizers==0.22.1`）。`requirements-dev.txt` 只用于仓库开发测试，不打进 ZIP。
- **模型按需下载**：DSH auto 模式首次加载会自动下载模型并在插件私有 venv 安装 CPU 运行时（`AGENT_MEMORY_AUTO_MODEL=0` 或“仅关键词”模式可关闭；切回自动向量无需重启）。玻尔不会自动下载；在「设置」中点「下载语义模型」后会显示状态、进度和失败原因，可重试。模型权重保存在插件私有目录；也可自行准备 `model_quantized.onnx` 与 `tokenizer.json`，或设置 `AGENT_MEMORY_MODEL_DIR`。
- ZIP 带共享 `ui/panel.js`、`host-core.js`、`model-auto.js`（DSH 与玻尔共用的本地模型安装器）、`tool-render.js`、`search-worker.js`、`night-schedule.js`、独立无头的 `headless.js`、`requirements-optional.txt`、全部运行所需 Python 模块、`vendor/`、`dictionary.sqlite`、`DICTIONARY-LICENSE.txt` 和两处 README；不带测试、基准、缓存、私库或构建目录。

## 无头入口

ZIP 也包含独立命令行入口 `headless.js`（只 import Node 内置模块与共享 `host-core.js`、`tool-render.js`，不 import DSH 工具包或玻尔入口）。解压后在该目录安装命令：

```powershell
npm install --global --legacy-peer-deps .
asm
asm recent --text
asm search 关键词 --text
asm show <会话ID> --page 2 --text
asm status --text
```

默认终端输出文字，管道与 Agent 调用输出 JSON；可用 `--text`、`--json` 或 `--pretty` 明确指定格式。

`--home` 的 `store/`、`models/` 与玻尔专用存储互不复用；独立 `asm` 只在 `$DSH_HOME/sessions` 存在时使用它，否则读 `~/.dsh/sessions`，不会在 `--home` 下创建或写入 DSH 会话目录。此回退规则不适用于玻尔插件本身。完整命令、退出码和隔离说明见根 `README.md` 的「无头模式」。

## 面板的草稿与复制

「复制」始终可用。玻尔宿主在右栏会话座位提供了文档化的 `inputActions.captureInsertion()` + `insertText()`，因此面板在运行时存在这两个方法时显示「放进聊天输入框」：只把文本放进当前输入框，**不会调用发送、不会自动提交**。方法缺失时保留复制。接着聊内容中的旧要求和冲突仍按规则与用户勾选生成，助手建议不会被当成用户决定。

## 已验证与未验证

本仓库的验证使用真实 SciX 0.11.13 Brain 进程加模拟桌面外壳，只使用临时目录里的合成会话：安装 ZIP、激活、返回 `./client`、面板路由、工具、授权切换、停止后无残留进程。**没有**在真实玻尔桌面 UI 中目视验证右栏页签的布局、侧栏菜单或聊天草稿插入；也没有验证真实账号/`brainSessionAccess` 的 `legacySessionIds` 行为、真实签名、商店安装或云端模型。模拟通过不等于真机 UI 验收。

复现：

```powershell
python -B -X utf8 scripts/build_client.py --check
python -B -X utf8 bohrium/build.py --compact
python -B -X utf8 scripts/isolated.py -- python -B -X utf8 bohrium/verify_harness.py --zip ..\artifacts\bohrium-compact\scix-agent-session-memory-0.15.0-win-x64.zip
```

`bohrium/build.py` 使用 --compact 时生成本轮候选包，输出到 artifacts\bohrium-compact\。不带该选项时输出到仓库旁的 `artifacts\bohrium\`，使用固定 ZIP 时间（2026-01-01 00:00:00）、固定压缩级别和排序后的文件清单；同一源码重复构建应得到同一 SHA-256。

## 版本记录

### 0.15.0

按评审意见修改：

- **检索时自动读新会话。** 第一次检索会自动建库；之后检索时会顺带读取新会话，读到了就重新查一遍再回答。面板不等待，先显示已有结果，读完自动刷新。AI 工具最多等 1.5 秒，命令行最多等 4 秒；没有找到时最多等 20 秒。30 秒内读过、而且已经找到结果时，不重复读。直接运行 `memory.py` 检索也会先读取。
- **没有网页连接也能注册工具。** `index.js` 不再强制依赖 `connection`：无头会话只注册六个检索工具，有网页连接时再挂面板。`package.json` 已声明 `@deepseek-ai/dsh-tools`。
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

### 0.14.8

- “接着聊”可区分修改导出份数与另外追加一份，跟踪同一会话里撤回的字体和图例设置。请用“看原话”核对旧要求与替代依据。
- 草稿主题可同时包含图宽和 PDF。前一条用户提问中有明确选项时，可以识别字体选择和宽高分别确认。无法唯一对应的取值提示“待确认”，默认不勾选。
- 增加常用横纵轴范围、温度区间、角度范围内精修和图例位置的识别。其他表达仍可能漏记，请检查“没有归类”再交接。

### 0.14.2

- 玻尔面板将已收录的当前会话单列，检索也包含它。AI 工具默认仍排除当前会话。项目、账号和来源授权仍然有效。
- 单独检索小数或常见英文文件名时，按完整值定位原文，避免只匹配小数尾数或扩展名。
- 用户明确选择前文宽度等尺寸时，草稿保留对象、数值和两条原始依据。识别出尺寸选择但无法唯一对应时，请检查“没有归类”。原因说明随原话保留，不单列为操作要求。交接前仍须核对遗漏。

### 0.14.1

“接着聊”按分句整理多条要求。其他会话后来追加的要求、未归类的原话，以及要求推翻规则或外传凭据的指令，可在草稿页逐项检查。默认不把这些内容带入草稿。

六个 `memory_*` 工具和 `asm` 命令的输出、交接草稿、面板的「复制原话」和「放进聊天输入框」会遮住能识别的密钥、令牌和口令。本地会话、索引、面板搜索摘录和「看原话」仍可能显示原值。手动选择后按 Ctrl+C 也可能复制原值。特殊写法可能漏检，发送前请核对。

### 0.14.0

打开面板先看到最近的会话；默认找会话，搜索和接着聊更容易找到。首次读取时边扫描边显示结果。“接着聊”默认整理所选会话。
