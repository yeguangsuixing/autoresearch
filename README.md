# Orbit · 自主研究平台（全栈重构版）

将原单文件原型 `reference/Orbit-Control.html` 重构为 **Python FastAPI + SQLAlchemy 后端** 与 **Vue 3 + Vite + TypeScript 前端** 的可运行全栈应用。项目、目标、实验、知识库、存储、租户与 Prompt 配置均由数据库持久化；实验推进与 Agent 行为由后端确定性模拟引擎驱动（真实 LLM / SSH / GPU 执行通过 Provider 层预留，不在本轮范围）。

## 目录结构

```text
autoresearch/
├── reference/Orbit-Control.html   # 原静态原型（保留对照）
├── backend/                       # FastAPI + SQLAlchemy 2.0
│   ├── app/
│   │   ├── main.py                # 应用工厂、lifespan 调度器、静态前端托管
│   │   ├── core/                  # 配置、JWT/加密、依赖、SSE 事件总线
│   │   ├── db/                    # Base/Session/种子数据
│   │   ├── models/                # 全部 ORM 表
│   │   ├── api/v1/routes.py       # REST + SSE 接口
│   │   └── services/              # sim / projects / goals / reports / storage / prompts / locks
│   └── tests/                     # pytest：认证、项目对话、调度、干预、报告、图谱、审阅、存储、管理
├── frontend/                      # Vue 3 + Vite + TS
│   ├── src/api/                   # fetch 客户端、SSE、类型
│   ├── src/stores/                # Pinia：auth / settings / ui
│   ├── src/components/            # GraphView(d3-zoom)、ReportDrawer、ReviewDialog、TargetDialog 等
│   ├── src/views/                 # 登录、总览、项目、档案、对话、研究、存储、账号
│   └── tests/                     # Vitest 单元测试
├── tools/pack_zip.py              # 打包脚本：生成可分发的 autoresearch.zip
└── e2e/                           # Playwright 端到端测试（本机 Chrome）
```

## 快速开始

要求：Python 3.11+、Node 20+、本机 Chrome/Chromium（E2E 使用）。

```powershell
# 后端
cd backend
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"

# 前端构建（由后端托管 dist）
cd ..\frontend
npm install
npm run build

# 启动（在 backend 目录）
cd ..\backend
.\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

> 部署更新：`frontend/dist` 已随仓库提交，Linux 上 `git pull` 后重启后端即可生效；若改动了 `frontend/src`，请先 `npm run build` 再提交。浏览器若仍显示旧界面，按 `Ctrl+F5` 强制刷新一次。

打开 http://127.0.0.1:8000 。演示账号密码均为 `orbit123`：

| 企业 | 用户 | 角色 |
|---|---|---|
| 星河智能 | 林澈 `lin@xinghe.example` | 企业管理员（拥有 CNN、实时语音降噪） |
| 星河智能 | 宋宁 `song@xinghe.example` | 成员（拥有远场语音增强，可见共享项目） |
| 云川声学 | 沈言 `shen@yunchuan.example` | 企业管理员（车内降噪，跨企业不可见） |
| 平台 | 平台管理员 `admin@orbit.example` | 平台管理员（企业与成员管理） |

常用环境变量（前缀 `ORBIT_`）：`DATABASE_URL`（默认 `sqlite:///./orbit.db`）、`SIM_TICK_SECONDS`（默认 1.0）、`SIM_AUTOSTART`、`SEED_DEMO`、`JWT_SECRET`、`FERNET_SECRET`、`FRONTEND_DIST`、`WORKSPACE_DIR`（每个实验独立工作目录的存放根目录，默认 `./workspaces`，相对后端启动目录）、`LLM_TIMEOUT_SECONDS`（配置未填写超时时的默认值，默认 45）、`LLM_MAX_RETRIES`（配置未填写重试次数时的默认值，默认 1）、`LLM_RETRY_BACKOFF_SECONDS`（默认 0.5）、`LLM_AGENTS_ENABLED`（默认 true；设为 false 时五处 Agent 角色只走内置规则/模板，供离线演示与 E2E 使用）、`LLM_SIM_TIMEOUT_SECONDS`（派发/实验回报在模拟线程内的超时上限，默认 20）。模型上下文窗口、压缩触发比例、压缩后保留条数、工具调用轮次上限等均在各用户的「个人 Agent 设置」里配置，没有隐藏默认值。

## 真实 Agent 接入（OpenAI 兼容 API）

平台通过统一的 **OpenAI 兼容 Chat Completions** 接口（`POST {base_url}/chat/completions`）调用真实模型，任何兼容该协议的服务都能直接接入。在「个人 Agent 设置」里选择服务商预设或手填 Base URL / 模型 / API Key / 模型上下文窗口，点「测试连接」验证后保存即可。

| 服务商 | Base URL | 说明 |
|---|---|---|
| 硅基流动 SiliconFlow（推荐，国内直连） | `https://api.siliconflow.cn/v1` | 国内可直连、人民币充值、需实名；DeepSeek / Qwen 等开源模型 |
| OpenRouter | `https://openrouter.ai/api/v1` | 一个 Key 调多家模型；国内访问可能需要代理 |
| DeepSeek 官方 | `https://api.deepseek.com/v1` | `deepseek-chat` / `deepseek-reasoner` |
| 阿里云百炼（兼容模式） | `https://dashscope.aliyuncs.com/compatible-mode/v1` | `qwen-plus` 等 |
| 火山方舟 Ark | `https://ark.cn-beijing.volces.com/api/v3` | 模型名填推理接入点 ID（`ep-...`） |
| 智谱 BigModel | `https://open.bigmodel.cn/api/paas/v4` | `glm-4-flash` 等 |
| Moonshot Kimi | `https://api.moonshot.cn/v1` | `moonshot-v1-8k` 等 |
| 本地或局域网 Ollama | `http://127.0.0.1:11434/v1` | 本机模型，Key 填任意值；换台机器时改成 `http://<模型所在机器IP>:11434/v1` |

> 地址规则：公网服务必须用 `https://`；`http://` 仅允许本机或局域网/内网地址（`127.0.0.1`、`localhost`、`10.x.x.x`、`172.16–31.x.x`、`192.168.x.x`、单标签主机名如 `ollama`、`host.docker.internal`，以及 `.local` / `.lan` / `.internal` 等内网后缀）。端点不能包含用户名密码、`?` 参数或 `#` 片段。后端与模型不在同一台机器时，把端点写成 `http://<模型所在机器IP>:11434/v1`；Ollama 需以 `OLLAMA_HOST=0.0.0.0` 启动并放行端口，后端机器若设置了 `HTTP_PROXY`，请把该地址加入 `NO_PROXY`。

> 安全提示：不建议使用非官方「中转站」转售的 Key——转售通常违反模型厂商条款，且 Key 与请求内容会经过第三方，存在泄露和随时失效的风险。优先使用官方 API 或上述正规聚合平台。API Key 只保存在本地数据库并用 Fernet 加密，接口返回脱敏值。

使用方式：

1. 「Agent 设置」→ 选预设 → 填 Key → 填写**模型上下文窗口（tokens，必填，按所用模型填写）**→（可选）填写「训练工程目录（只读参考）」（Agent 只读探索你现有的训练工程；每个实验的改动由平台在 `workspaces/` 下单独创建的工作目录完成，不会修改该目录；留空时仍可读取用户消息中给出的本地路径）→（可选）展开「高级调用参数」调整温度、最大输出 tokens（128–65536）、单次请求超时、失败重试次数、自动压缩触发比例、压缩后保留最近消息条数、工具调用轮次上限（0–200，默认 0 表示不限制）、深度思考（enable_thinking，默认/开启/关闭）→ 「测试连接」→ 保存。思考型模型（如 Qwen3 系列）关闭深度思考后响应明显更快，更适合工具调用与仿真循环。
2. 配置好之后，五处角色会真实调用模型；开启角色时若远端调用失败，界面 / 接口直接给出具体错误（HTTP 状态 + 上游错误消息），不再降级为规则或模板：
   - **新建 / 修改项目对话（流式 + 工具调用）**：界面逐段实时显示模型回复；模型可调用工具 `update_profile`（写回档案字段；研究任务不再限定图像 / 声学，任意任务描述都可写入，后端自动匹配指标模板；并支持结构化写入独立测试集 `测试集: [{名称, 路径}]`（按名称/路径追加或更新，不删除已有测试集）与训练数据源 `训练集: [{名称, 类别, 路径, 权重, 来源, 说明}]`（整体替换列表）或 `追加训练集`（只追加/更新指定项，未提及的已有数据源保持不变）；后端校验训练目录与测试集目录独立、名称/路径唯一、权重总和大于 0、来源与说明合规，失败原因通过工具结果回传并展示在工具卡片上；草稿上下文完整展示当前「训练数据」「测试集」供模型修改）、`read_profile`（只读读取当前草稿档案、训练数据源与独立测试集，供模型在修改或回答前核对现状）、`ask_user`（Question Tool：暂停本轮并在界面弹出问题与选项，**一次可提 1–6 个问题**，多问题会逐题展示并在全部回答后合并提交，用户点选或输入回答后继续对话）、只读文件工具 `list_files` / `read_file` / `search_files`（读取范围限定在「训练工程目录」及用户消息中明确给出的本地路径内，可用于分析训练工程脚本与配置）以及 `run_bash`（在平台后端主机执行 shell 命令：Windows 用 PowerShell，Linux/macOS 用 bash；默认工作目录为训练工程目录，可传 `cwd` 与 `timeout_seconds`，默认 30 秒、最大 120 秒，输出合并 stdout/stderr 并截断到 16000 字符；用途限制只写在 Prompt 里：只做只读探查与临时计算，不改用户训练工程目录）。对话记录保存在草稿消息中（含工具调用与结果），模型回复气泡标注「Agent · 模型名」。**工具调用目的**：每个工具 schema 都带有必填的 `purpose` 参数，Prompt 要求模型用一句简短中文说明本次调用目的（如「查看训练脚本入口」）；草稿对话与协调者对话的 `tool_call` / `tool_result` / `question` 事件、草稿工具消息 `ui.purpose` 与协调者消息 `tools[].purpose` 都会带上它，页面上的工具卡片与提问弹窗以「目的」标签展示（旧数据或未填时自动回退到 `description` / `reason`）。上游失败时流式返回 error 事件并显示具体错误，不回退内置规则助手。单次对话中连续调用工具的轮数由「工具调用轮次上限」控制，达到上限会提示去设置里调整（设为 0 即不限制）。**生成中可继续发送消息**：消息进入排队，在下一次模型请求前作为用户消息带上（接口 `POST /api/v1/projects/chat-drafts/{id}/messages/queue`，返回 `{ok, active, queued}`，SSE 新增 `user_message` 事件；正在等待提问回答时改发消息按「未回答直接发新消息」继续）；生成在后台线程执行，刷新或关闭页面不中断并继续落库，重新打开后 `GET /api/v1/projects/chat-drafts/{id}` 返回 `generating`，可通过 `GET /api/v1/projects/chat-drafts/{id}/stream` 重连（从头回放事件并继续推送实时进度，空闲时返回单个 `idle` 事件）；回合进行中再次 POST 流式接口带文本同样排队，回答提问则返回 409「正在生成中，请稍候再回答」。
   - **新建目标**：用「新建目标」模板 + 项目指标/阈值/测试集/资源上下文调用模型生成目标简报（`goal.brief`）；上游失败时创建接口返回 502 + 具体错误，不创建目标、不回退模板文本。
   - **训练中协调者派发**：每次派发新实验都由协调者模型给出唯一实验改动与假设（`agent_runs.kind = dispatch`），写入任务书与目标日志「协调者指派『…』」；上游失败时：开始 / 调整并发 / 人工干预等请求接口直接返回 502 + 具体错误（不提交本次变更），后台 tick 写入「协调者派发失败 #N（模型）· 原因」并跳过本轮派发（5 秒内不重复请求），不再回退「Agent 规划」或内置轮换。派发调用超时上限由 `LLM_SIM_TIMEOUT_SECONDS` 控制、不重试，避免拖住调度。
   - **实验 Agent 回报**：实验结束后由模型写回报正文、一句话经验与下一步建议（`agent_runs.kind = experiment`），经验写入知识库，报告抽屉末尾出现「实验 Agent 回报（模型生成）」章节；上游失败时日志与知识库条目如实记录「实验 Agent 回报失败（模型）：原因」，报告不含模型章节，不回退确定性模板经验。
   - **实验工作目录（每个实验独立）**：每次派发实验时，平台在 `WORKSPACE_DIR`（默认 `backend/workspaces/`）下创建该实验自己的工作目录 `<workspace_dir>/p<项目>/g<目标>/exp-<序号>/`，把「训练工程目录」里的轻量文本 / 代码 / 配置复制进去（跳过 `.git`、`node_modules`、`.venv`、`data`、`datasets`、`checkpoints`、`runs`、`logs`、`models`、`workspaces` 等目录，跳过权重 / 图片 / 音频 / 压缩包等二进制后缀与隐藏文件；上限 300 个文件、单文件 128 KB、总计 6 MB），并写入 `EXPERIMENT.md` 实验清单（项目、目标、方向、唯一改动、假设、风险、指标、来源目录、复制统计）。随后实验 Agent 在该工作目录中按协调者指派的「唯一改动」调用 `write_file` / `edit_file` 修改代码或配置（可继续用 `list_files` / `read_file` / `search_files` 查看工作目录与只读参考的训练工程目录，也可用 `run_bash` 在实验工作目录中运行测试、查看环境、安装依赖或批量处理文件；`run_bash` 的默认工作目录就是实验工作目录，Prompt 规定只允许修改实验工作目录，不改训练工程目录或系统其他文件）；写入范围严格限定在实验工作目录内，写训练工程目录会被拒绝并提示「训练工程目录是只读参考」。改动摘要写入实验的 `workspace_note` 并在报告「实验方案与具体改动」中展示（`实验工作目录` 行、复现命令的 `cd` 路径、`实验 Agent 在工作目录中的改动记录`）；上游失败时如实记录「实验工作目录改动失败（模型）：原因」。所有实验工作目录都在后端机器上，训练工程目录不会被修改。
   - **协调者对话（目标页「协调者对话」标签）**：目标启动后，项目创建者可随时在目标页与协调者对话询问最新进展（每轮都重新读取目标实时状态：在途实验与进度、最近完成与指标、知识库、最新规划、日志、人工指导、训练工程目录与各实验工作目录），再带最近 20 条对话历史调用模型；协调者可用只读文件工具与 `run_bash` 核实细节，但 Prompt 规定不得修改文件或干预调度。接口为 `GET /api/v1/goals/{id}/coordinator/messages` 与 `POST /api/v1/goals/{id}/coordinator/messages/stream`（SSE：`text` / `tool_call` / `tool_result` / `done` / `error`，记录在 `goal_chat_messages` 表，模型调用记为 `agent_runs.kind = chat`）；共享项目的其他成员可查看对话，仅创建者可发送。关闭真实 Agent 角色时返回平台根据实时状态生成的确定性进展摘要（离线演示 / E2E）；开启角色但未配置完整时返回 409 `AGENT_NOT_CONFIGURED`；模型调用失败返回 error 事件（用户消息仍保存），不降级为模板。消息在后台线程保存（SQLite 写锁被 tick 占用时自动重试），保存前以待写状态立即可见，保存成功后通过 SSE `goal.chat` 事件通知前端刷新。**生成中可继续发送消息**：`POST /api/v1/goals/{id}/coordinator/messages/queue` 排队（在下一次模型请求前作为用户消息带上，SSE `user_message` 事件，用户消息按顺序持久化）；生成在后台线程执行，刷新或关闭页面不中断，`GET /api/v1/goals/{id}/coordinator/messages` 返回 `generating` 与排队中的消息，可通过 `GET /api/v1/goals/{id}/coordinator/stream` 重连（从头回放并继续推送实时进度，空闲返回单个 `idle` 事件；仅项目创建者可用）。
3. 协调者面板的「Agent 规划」按钮仍会一次性生成方向判断、假设、候选方向 ideas 与后续动作（`agent_runs.kind = plan`）；失败返回 502 + 具体错误。
4. 相关接口：`GET /api/v1/me/agent-presets`、`POST /api/v1/me/agent-config/test`、`POST /api/v1/goals/{id}/agent-plan`、`GET /api/v1/goals/{id}/agent-runs`、`GET /api/v1/goals/{id}/coordinator/messages`、`POST /api/v1/goals/{id}/coordinator/messages/stream`、`POST /api/v1/goals/{id}/coordinator/messages/queue`、`GET /api/v1/goals/{id}/coordinator/stream`、`GET /api/v1/experiments/{id}/report`（含 `agent_report`）、`POST /api/v1/projects/chat-drafts/{id}/messages/stream`（SSE 流式对话）、`POST /api/v1/projects/chat-drafts/{id}/messages/queue`、`GET /api/v1/projects/chat-drafts/{id}/stream`（重连进行中的后台回合）、`DELETE /api/v1/projects/chat-drafts/{id}`（删除未完成草稿）。

**上下文超限与自动压缩**：上下文窗口、触发比例与保留条数来自用户 Agent 配置（旧配置缺少上下文窗口时相关入口返回 409 并提示在设置中补全，不使用隐藏默认值）。提示按配置窗口估算预算（中文按约 1 字 1 token、其余按约 3.6 字符 1 token 保守估算）。项目对话的较早消息在估算输入超过「预算 × 触发比例」时自动压缩——用同一模型把「已有摘要 + 本轮移出的较早消息」滚动压成一段摘要存到草稿（`context_summary` / `summary_upto`），之后只发送摘要 + 最近保留条数的原文，页面保留完整历史并在顶部显示压缩提示；摘要模型调用失败时直接报错，不再退化为确定性拼接。各类上下文负载（实验列表、经验、任务书等）超过预算时优先裁剪最大的列表；若上游仍返回「上下文超长」类错误（400/413，含中英文常见提示），自动把预算减半重建提示后重试一次，再失败直接报错。已有数据库启动时会自动补上新增的可空列，无需手工迁移。

**项目领域与指标（不再强制选图像 / 声学）**：新建项目时研究任务是自由文本，后端按任务描述自动匹配模板——含「声 / 音 / 降噪」归为**声学**（默认指标 PESQ / STOI / RTF），含「图 / 视觉 / CNN / vision / image / 检测 / 分割」归为**视觉**（默认指标 准确率 % / F1 % / 延迟 ms），其余归为**通用**（默认指标 主指标 / 次指标 / 耗时 ms，分别按 0–1 小数与毫秒显示）。领域只决定内置的模拟模板（默认指标名、基线值、候选方向与报告示例块），不影响 Agent 调用或调度逻辑；已有项目修改时仍不能跨领域更换任务类型（如视觉改声学），需要新建项目。用户在「指标」里写出的指标名会按 `、，,;；/|` 或换行拆成最多 3 个**自定义指标名**（`Project.metric_names`），前两个按越高越好、第 3 个按越低越好；视觉 / 声学项目如果指标文本命中默认指标关键词则沿用默认名，否则同样采用自定义名。目标、任务书、日志、趋势图与报告统一使用这些指标名。

请求经 httpx 发出，默认读取 `HTTP_PROXY` / `HTTPS_PROXY` 环境变量；超时与重试取自用户 Agent 配置（未填写时使用环境变量默认值）。失败信息（HTTP 状态、上游错误消息、超时、非 JSON 回复）直接返回给界面并记录在目标日志和 `agent_runs` 中。

## 测试

```powershell
# 后端（含覆盖率；并发加速用 pytest-xdist，-n auto 按 CPU 核数自动分配）
cd backend
.\.venv\Scripts\python.exe -m pytest --cov=app --cov-report=term-missing
.\.venv\Scripts\python.exe -m pytest -q -n 4
.\.venv\Scripts\ruff.exe check app tests

# 前端
cd ..\frontend
npm run typecheck
npm run test:unit
npm run build

# 端到端（自动启动后端并托管 dist，使用本机 Chrome；每个 worker 独立数据库与临时端口）
cd ..\e2e
..\backend\.venv\Scripts\python.exe -m pytest -q test_fullstack.py
..\backend\.venv\Scripts\python.exe -m pytest -q -n 4 test_fullstack.py
```

可通过 `PLAYWRIGHT_CHROMIUM_EXECUTABLE` 指定浏览器路径。E2E 截图输出到 `e2e/test-results/`（并发时按 worker 分子目录）。

测试提速要点：后端测试在 `tests/conftest.py` 导入 `app.main` 前把默认环境重定向到临时目录（不触碰 `backend/orbit.db`），各用例用独立的 `tmp_path` SQLite，可安全并行（`-n 4` 约 10 秒）；E2E 在等待实验推进的循环里显式调用 `POST /api/v1/sim/tick` 推进模拟（无需等真实 tick），用条件等待替代固定睡眠、复用 keep-alive 连接并缓存登录 token，且断言改为相对基线与 seed 子集以支持 `-n 4` 任意顺序并行（顺序约 47 秒，`-n 4` 约 17 秒）。

## 打包分发

`tools/pack_zip.py` 把仓库当前提交打成可分发的 zip（跨平台，只依赖 Python 3 与 git）：

```powershell
python tools\pack_zip.py                                # 输出到仓库同级的 autoresearch.zip
python tools\pack_zip.py --out D:\dist\autoresearch.zip
python tools\pack_zip.py --allow-dirty                  # 工作区有未提交改动时仍只打包 HEAD
```

包内包含：HEAD 的受控源码（LF 换行）、`.git`（解压后可直接 `git log` / `git status`）、已构建的 `frontend/dist`、`e2e/visual`；不包含 `node_modules`、`.venv`、数据库、缓存与日志。zip 内路径使用正斜杠，解压后 `git status` 干净。工作区有未提交改动时脚本会拒绝打包；`frontend/src` 比 `frontend/dist` 新时会提示先 `npm run build`。

## 已实现功能

- **多租户与认证**：JWT 登录、企业/成员/平台管理员角色、跨企业 404 隔离、企业共享项目只读、审计日志。
- **个人 Agent 配置**：Base URL / 模型 / API Key（Fernet 加密存储、脱敏返回）/ 公共 System Prompt / 模型上下文窗口（必填）；高级调用参数（温度、最大输出 tokens、超时、失败重试次数、自动压缩触发比例、压缩后保留消息条数、工具调用轮次上限（0=不限制）、深度思考开关）开放给用户调整并带默认值；内置 SiliconFlow、OpenRouter、DeepSeek、百炼、方舟、智谱、Moonshot、Ollama 预设与「测试连接」；五套场景 Prompt（新建项目、修改项目、新建目标、协调者派发、协调者对话）支持编辑、重置、拼装预览。
- **真实 Agent 规划与角色接入**：OpenAI 兼容 Chat Completions 调用（流式 SSE + function calling、超时、重试、`response_format` 回退、JSON 提取、按用户配置的上下文预算与自动压缩）；「Agent 规划」生成方向/假设/候选方案并落库；新建/修改项目对话（流式文本、工具调用 `update_profile` / `read_profile`（只读读取草稿档案、训练数据源与独立测试集）、Question Tool `ask_user` 多问题弹窗问答、只读文件工具 `list_files` / `read_file` / `search_files`、shell 工具 `run_bash`）、新建目标简报、协调者每次派发的任务方向、实验 Agent 在工作目录中按改动写代码 / 配置（`write_file` / `edit_file` / `run_bash`，只限实验工作目录）、实验结束后的 Agent 回报与经验、目标协调者对话（随时询问最新进展，`list_files` / `read_file` / `search_files` / `run_bash`）均真实调用模型并落库 `agent_runs`；远端调用失败直接展示具体错误，不再降级为规则或模板。
- **每实验独立工作目录**：派发时平台自动创建 `workspaces/p<项目>/g<目标>/exp-<序号>/`，从用户「训练工程目录」复制轻量代码 / 配置并写入 `EXPERIMENT.md`；训练工程目录只读，实验 Agent 只改实验工作目录；改动记录与路径显示在目标页运行卡片与实验报告中。
- **项目与对话**：新建/修改项目草稿、多轮消息、多目录训练数据源（名称/类别/目录/权重/来源）、独立测试集追加、配置版本与 D 版本快照（只影响后续派发的实验）、共享；未完成的项目筹备草稿可在项目中心或对话页删除。
- **目标与资源**：指标阈值、测试集锁定、CPU 并发或 GPU 每卡槽位（如 GPU 0×2 + GPU 2×3）、开始/暂停/恢复/终止、并发调整。暂停 / 恢复 / 终止（含干预后的恢复派发）由后端异步执行：接口只做只读校验并登记待执行动作后立即返回，界面先显示过渡状态「暂停中 / 恢复中 / 终止中」（`goal_detail`、项目目标列表与总览接口一致返回），后台线程池排队等待全局目标锁后写库；恢复失败会回退原状态、写目标日志并通过 SSE `goal.error` 推送具体错误。过渡期间按钮隐藏、重复操作返回 409，后台 tick 会跳过有待执行动作的目标且不再派发新实验。
- **模拟调度引擎**：异步补位、按槽位/设备派发、每 1 秒 tick 推进、完成即总结写入知识库、Checkpoint 保护、任务书 Prompt 快照。
- **人工干预**：方向指导、停止选中实验并冻结槽位（其余继续补位）、全部停止并锁定、增补数据后恢复派发（新实验使用最新 D 版本）、修订目标（关联新目标，原目标保留）。
- **实验图谱**：聚焦/最佳路径/最近模式、窗口外历史来源、运行中进度环、d3-zoom 自由拖拽（可拖出画布）与滚轮缩放、适配找回、点击节点打开报告。
- **实验报告**：协调者 + 实验 Agent 七章节结构化报告（背景、借鉴成果、目标假设、方案改动与 diff、运行信息与数据快照、训练曲线与结果、复核结论与经验）、来源/下游跳转、声学波形与试听；展示实验工作目录路径与实验 Agent 改动记录（`prompt` 块以折叠面板展示）。
- **变更审阅**：按文件/变更块查看、左右对照与统一视图、折叠、换行、搜索、分页、40 文件 / 9,600 行大型样例。
- **存储与管理**：磁盘水位、Checkpoint 引用保护、锁定与自动清理模拟、企业/成员管理。

## 说明

- 训练指标、路径、日志、Checkpoint、资源消耗、实验图谱与报告的确定性章节仍由后端模拟引擎生成；真实模型参与「Agent 规划」以及新建/修改项目对话、新建目标简报、派发任务方向、实验 Agent 在工作目录中改代码 / 配置、实验 Agent 回报、协调者对话，但不改变打分、指标与推进逻辑。`run_bash` 与文件工具的限制按需求只写在 Prompt 中（后端只限制默认工作目录、超时与输出长度），请只在可信环境使用。
- 后端测试用 `httpx.MockTransport` 模拟 OpenAI 兼容上游（含 SSE 流式分片与工具调用），不访问外网（`tests/conftest.py` 默认 `llm_agents_enabled=False`，`test_agent_llm.py` 中的角色用例单独打开）；E2E 关闭真实 Agent 角色以验证离线模板路径，并通过 `api.example.invalid` 验证「测试连接 / Agent 规划」的失败提示路径。
- 单进程内使用全局写锁串行化目标变更与后台 tick，避免“全部停止”与自动补位交错；SQLite 开发/测试，模型保持 PostgreSQL 兼容；新增 `agent_runs`、`goal_chat_messages` 表由 `create_all` 自动创建，已有数据库启动时自动补齐新增的可空列（对话草稿的 `context_summary` / `summary_upto` / `pending_question`，Agent 配置的上下文窗口与调用参数等），无需手工迁移。待执行的暂停 / 恢复 / 终止动作保存在进程内存中，服务重启即清空（不会留下半完成状态）。
