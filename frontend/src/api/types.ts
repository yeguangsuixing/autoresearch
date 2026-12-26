export interface User {
  id: number
  name: string
  email: string
  role: string
  firm_id: number | null
  firm_name: string
  is_admin: boolean
  is_platform_admin: boolean
}

export interface DemoAccount {
  id: number
  name: string
  email: string
  role: string
  firm_id: number | null
  firm_name: string
  role_name: string
  demo_password: string
}

/** 独立测试集类型：唤醒测试集 / 误唤醒测试集 / 普通测试集 */
export type TestKind = '' | 'wake' | 'false_wake'

/** 独立测试集条目：存储格式 [name, path, description, kind]，兼容旧数据 [name, path] / [name, path, description] */
export type TestItem = [string, string, string?, string?]

export interface TestKindOption {
  value: TestKind
  label: string
}

/** 项目类型下拉选项（视觉/声学/通用/语音唤醒/语音识别） */
export interface TaskTypeOption {
  value: string
  label: string
}

/** 项目指标定义（后端按项目类型返回；legacy 项目也会返回 3 项） */
export interface MetricDef {
  key: string
  name: string
  label: string
  unit: string
  direction: 'ge' | 'le'
  decimals: number
  format: 'percent' | 'integer' | 'ms' | 'number' | string
  test_metric?: string
  test_kind?: TestKind | string
  aggregate?: 'avg' | 'sum' | string
  summable?: boolean
}

export interface ResourceGpu {
  index: number
  name: string
  label: string
}

/** 目标弹窗可用的计算资源信息（仅项目属主返回） */
export interface ResourceOptions {
  mode: 'ssh' | 'sim'
  env_id?: number | null
  env_name?: string
  max_parallel?: number | null
  probed: boolean
  cpu_count?: number | null
  gpus: ResourceGpu[]
  has_gpu: boolean
  cpu_max: number
  slot_max: number
  /** 模拟模式可保留的模拟 GPU 数量（缺省 4） */
  legacy_gpu_count?: number
}

/** 目标条件（全部满足） */
export interface GoalCondition {
  id?: string
  metric: string
  metric_label?: string
  scope: 'single' | 'avg' | 'sum'
  tests: string[]
  op: 'ge' | 'le'
  value: number
  unit?: string
}

/** 目标条件评估结果（按最佳实验评估） */
export interface ConditionResult extends GoalCondition {
  actual: number | null
  satisfied: boolean
  missing: boolean
  text: string
}

export interface GoalSummary {
  id: number
  project_id: number
  name: string
  state: string
  target: (number | null)[]
  desc: string
  version: number
  n: number
  /** 混合槽位数组：每个元素是一个槽位，取值 "CPU" 或 "GPU <n>"，可重复（如 ["CPU","CPU","GPU 0","GPU 0"]）；null 表示旧数据（goal.n 个纯 CPU 槽位）。goal.n 始终等于槽位数 */
  slots: string[] | null
  /** 每实验占用 GPU 数（默认 1） */
  gpus_per_experiment?: number
  /** 可同时运行的实验组数（K>1 时按槽位 // K） */
  effective_concurrency?: number
  tests: TestItem[]
  live_count: number
  hist_count: number
  /** 当前最佳指标；新建目标在首个实验完成前为全 null（页面显示「未测量」） */
  best: (number | null)[]
  top: number
  held: number[]
  from_goal_id: number | null
  guide: string
  /** 项目基线指标（部分响应附带）；新建项目在首个实验完成前为全 null */
  base_metrics?: (number | null)[] | null
  /** 项目类型与指标定义（后端新字段，旧响应可缺省） */
  task_type?: string
  task_type_label?: string
  metric_defs?: MetricDef[]
  conditions?: GoalCondition[]
}

export interface ProjectContractCheck {
  /** 检查项稳定键，例如 orbit_metrics / train_entry */
  name: string
  /** 展示名称（后端返回；缺省回退 name） */
  label?: string
  ok: boolean
  detail: string
}

export interface ProjectContract {
  ok: boolean
  /** 最近校验时间（东八区） */
  checked_at: string
  env_id?: number | null
  env_name?: string
  test_env_id?: number | null
  test_env_name?: string
  checks: ProjectContractCheck[]
  /** 远端连接等整体错误（逐项检查仍会返回） */
  error?: string
}

export interface Project {
  id: number
  firm_id: number
  owner_id: number
  owner_name: string
  name: string
  domain: number
  share: boolean
  mine: boolean
  version: number
  info: string[]
  metric_keys: number[]
  /** 项目基线指标；新建项目在首个实验完成前为全 null */
  base_metrics: (number | null)[]
  metric_names: string[]
  dataset: { ver: number; rows: (string | number)[][] }
  dataset_version: number
  tests: TestItem[]
  brief: string
  goals?: GoalSummary[]
  /** 绑定的训练环境 id；null 表示未绑定（模拟模式）。后端后续补充，前端做兼容读取 */
  env_id?: number | null
  /** 绑定的训练环境摘要（兼容后端直接内嵌 env 的情况） */
  env?: TrainingEnvRef | null
  /** 独立测试环境 id；null 表示未单独绑定（测试环境与训练环境相同） */
  test_env_id?: number | null
  /** 独立测试环境摘要（仅属主返回；null 表示与训练环境相同或未配置） */
  test_env?: TrainingEnvRef | null
  /** 绑定的繁衍环境 id 列表（按绑定顺序；与训练/测试环境相互独立） */
  breed_env_ids?: number[]
  /** 绑定的繁衍环境摘要（仅属主返回；非属主为空数组，后端旧响应可能缺省） */
  breed_envs?: TrainingEnvRef[]
  /** 最近一次训练契约校验结果；null / 缺省表示尚未校验 */
  contract?: ProjectContract | null
  /** 项目级默认训练启动命令模板（可选，支持 GPU 占位符） */
  run_command?: string
  /** 项目类型：vision / acoustic / generic / wake_word / asr */
  task_type?: string
  /** 项目类型中文标签（视觉/声学/通用/语音唤醒/语音识别） */
  task_type_label?: string
  /** 项目类型可修改选项（仅属主返回；缺省时前端回退内置列表） */
  task_type_options?: TaskTypeOption[]
  /** 指标定义（含格式、方向、条件指标映射等） */
  metric_defs?: MetricDef[]
  /** 测试集类型下拉选项 */
  test_kind_options?: TestKindOption[]
  /** 目标弹窗可用的计算资源信息（仅属主返回；缺省或 mode=sim 表示模拟模式） */
  resource_options?: ResourceOptions | null
  /** 目标条件列表（部分响应附带） */
  conditions?: GoalCondition[]
}

export interface ExperimentDTO {
  id: number
  goal_id?: number
  serial: number
  kind: number
  kind_name: string
  parent: number
  parent_id?: number | null
  refs: number[]
  slot: number
  device: string
  /** 多 GPU 实验占用的槽位组（缺省按 [slot]） */
  slot_indices?: number[]
  /** 多 GPU 实验占用的设备组（缺省按 [device]） */
  devices?: string[]
  gpu_count?: number
  state: string
  result: string | null
  live: boolean
  t: number
  length: number
  progress: number
  stage: string | null
  /** 实验指标；未测量项为 null */
  metrics: (number | null)[] | null
  /** 来源实验的同序指标；未测量项为 null */
  prev: (number | null)[] | null
  note: string
  warm: boolean
  dataset: { ver: number; rows: (string | number)[][] }
  tests: TestItem[]
  /** 平台为该实验创建的独立工作目录（执行者 Agent 只在此目录内改代码/配置） */
  workspace?: string | null
  /** 执行者 Agent 在工作目录中的改动记录 / 失败原因 */
  workspace_note?: string | null
  /** 运行模式：real = SSH 远端真实训练，sim = 模拟模式（缺省按 sim 处理） */
  mode?: 'sim' | 'real'
  /** 派发中间态：preparing=Agent 正在准备工作区 | submitted=远端已提交 | sim=模拟已开始推进 | aborted=准备失败 */
  launch_state?: string | null
  /** 远端训练状态：submitted / running / vanished / exited / error / cancelled */
  remote_status?: string | null
  /** 远端训练退出码 */
  remote_exit?: number | null
  /** 远端实验目录（真实模式为远端路径） */
  remote_dir?: string | null
  /** 远端训练命令（报告 experiment 区块可能返回） */
  remote_command?: string | null
  /** 远端训练开始 / 结束时间（报告 experiment 区块可能返回） */
  remote_started_at?: string | null
  remote_finished_at?: string | null
  /** 按测试集的实测指标：{测试集名: {指标键: 数值}} */
  test_metrics?: Record<string, Record<string, number>> | null
  /** 目标条件核对结果（evaluate_conditions 输出） */
  condition_results?: any[]
  conditions_passed?: number
  conditions_total?: number
  created_at?: string | null
  finished_at?: string | null
  prompt_snapshot: string
}

export interface GoalDetail {
  /** 加槽时可选的设备列表：CPU 目标也包含 CPU 项，另含已探测 GPU 全量及现有槽位去重设备；旧数据可能缺省 */
  slot_options?: { device: string; index: number | null; name: string; label: string; slots: number; kind?: 'cpu' | 'gpu' }[]
  slot_history?: { id: number; serial: number; slot: number; device: string | null; slot_indices?: number[]; devices?: string[]; start: string | null; end: string | null; state: string; result: string | null }[]
  coordinator_events?: { id: number | string; text: string; created_at: string; serial: number | null }[]
  id: number
  archived?: boolean
  archived_at?: string | null
  name: string
  project_id: number
  project_name: string
  domain: number
  metric_names: string[]
  labels: string[]
  target: (number | null)[]
  desc: string
  state: string
  n: number
  /** 混合槽位数组：每个元素是一个槽位，取值 "CPU" 或 "GPU <n>"，可重复（如 ["CPU","CPU","GPU 0","GPU 0"]）；null 表示旧数据（goal.n 个纯 CPU 槽位）。goal.n 始终等于槽位数 */
  slots: string[] | null
  /** 每实验占用 GPU 数（默认 1） */
  gpus_per_experiment?: number
  /** 可同时运行的实验组数 */
  effective_concurrency?: number
  tests: TestItem[]
  dataset: { ver: number; rows: (string | number)[][] }
  dataset_version: number
  /** 当前最佳指标；首个实验完成前为全 null */
  best: (number | null)[]
  top: number
  top_exp_id: number | null
  serial: number
  guide: string
  held: number[]
  from_goal_id: number | null
  version: number
  config_version: number
  config_version_id: number
  owner_name: string
  mine: boolean
  share: boolean
  /** 协调者 30 分钟自动自检开关（缺省视为开启） */
  selfcheck_enabled?: boolean
  /** 协调者提问（ask_user）超时自动继续的分钟数；0 表示关闭，缺省按 10 处理 */
  ask_timeout_minutes?: number
  /** 子 Agent 并发上限生效值（缺省按默认 3 处理） */
  subagent_max_parallel?: number
  /** 当前运行中的子 Agent 数量（可能缺省） */
  subagent_running?: number
  live_count: number
  hist_count: number
  refresh_count: number
  max_concurrency: number
  device_usage: { device: string; slots: number; running: number }[]
  live: ExperimentDTO[]
  /** 趋势点指标；未测量项为 null（趋势图跳过这些点）；mode 由后端补充（缺省未知） */
  trend: { serial: number; metrics: (number | null)[]; result: string | null; mode?: 'sim' | 'real' }[]
  log: string[]

  can_revise: boolean
  project_tests?: TestItem[]
  project_dataset_version?: number
  project_metric_keys?: number[]
  /** 目标创建时配置版本启用的指标下标（编辑目标只展示/提交这些指标） */
  goal_metric_keys?: number[]
  /** 项目基线指标（部分响应附带）；首个实验完成前为全 null */
  base_metrics?: (number | null)[] | null
  agent_runs?: AgentRun[]
  latest_plan?: AgentRun | null
  /** 项目类型与指标定义 */
  task_type?: string
  task_type_label?: string
  metric_defs?: MetricDef[]
  test_kind_options?: TestKindOption[]
  /** 目标条件与按最佳实验评估的结果 */
  conditions?: GoalCondition[]
  condition_results?: ConditionResult[]
  best_test_metrics?: Record<string, Record<string, number>>
}

export interface AgentPlanIdea {
  title: string
  direction: string
  kind: number | null
  change: string
  /** 可选：引用的假设账本 code（如 H2），留空表示新想法；假设内容以假设账本为准 */
  hypothesis?: string
  rationale: string
  risk: string
}

export interface AgentPlan {
  summary: string
  /** 假设不在计划里保存（单一事实源 = 假设账本），旧数据的 hypotheses 字段会被忽略 */
  ideas: AgentPlanIdea[]
  next_steps: string[]
  warnings?: string[]
}

export interface AgentRun {
  id: number
  goal_id: number
  kind: string
  status: string
  provider: string
  base_url: string
  model: string
  result: Partial<AgentPlan> & Record<string, any>
  error: string
  latency_ms: number
  created_at: string
  prompt: string
  response: string
}

export interface AgentPreset {
  id: string
  name: string
  base_url: string
  models: string[]
  key_hint: string
  note: string
}

export interface AgentTestResult {
  ok: boolean
  latency_ms: number
  model: string
  reply: string
  error: string
}

export interface OverviewGoal extends GoalSummary {
  project_name: string
  domain: number
  metric_names: string[]
  desc: string
  owner_name: string
  mine: boolean
  share: boolean
  live: ExperimentDTO[]
  trend: { serial: number; metrics: (number | null)[]; mode?: 'sim' | 'real' }[]
}

export interface GraphNode {
  key: string
  type: 'base' | 'ghost' | 'exp'
  serial: number
  label: string
  exp_id?: number
  status: string
  status_text: string
  kind_name: string
  primary_value: string
  progress?: number
  parent_serial?: number
  warm?: boolean
  /** 实验运行模式（后端补充，缺省未知） */
  mode?: 'sim' | 'real'
  title: string
}

export interface GraphEdge {
  source: string
  target: string
  type: 'inherit' | 'ref'
  best: boolean
}

export interface GraphData {
  goal_id: number
  mode: string
  nodes: GraphNode[]
  edges: GraphEdge[]
  hist_count: number
  live_count: number
  ghost_count: number
  node_count: number
  hidden_count: number
}

export interface ReportBlock {
  type: string
  [key: string]: any
}

export interface ReportSection {
  key: string
  title: string
  author: string | null
  blocks: ReportBlock[]
}

export interface ReportData {
  /** 报告模式：real = 远端真实训练，缺省或 sim = 模拟模式 */
  mode?: 'sim' | 'real'
  experiment: ExperimentDTO
  goal_id: number
  project_id: number
  project_name: string
  goal_name: string
  domain?: number
  metric_names: string[]
  target: (number | null)[]
  guide: string
  header: {
    id: number
    serial: number
    title: string
    status: string
    live: boolean
    unstarted?: boolean
    benchmark: string | null
    time: string
    duration: string
    parent_label: string
    agent_slot: number
    metrics: (number | null)[] | null
    prev: (number | null)[]
  }
  sections: ReportSection[]
  agent_report?: {
    model: string
    report: string
    lesson: string
    next_step: string
    latency_ms: number
    created_at: string
  } | null
}

export interface ReviewData {
  scope: string
  /** 后端新增：是否为模拟模板/模拟实验改动 */
  simulated?: boolean
  mode?: 'sim' | 'real' | string
  query: string
  experiment: { id: number; serial: number; kind_name: string }
  stats: { files: number; additions: number; deletions: number; total_files: number; total_additions: number; total_deletions: number }
  files: { index: number; path: string; additions: number; deletions: number; hunks_total: number }[]
  selected: null | {
    index: number
    path: string
    additions: number
    deletions: number
    hunks_total: number
    page: number
    page_size: number
    total_pages: number
    hunks: { index: number; lines: { kind: string; text: string }[]; removed: string[]; added: string[] }[]
  }
  note: string
}

/* ---------- SSH 远端训练环境 ---------- */

export type TrainingEnvAuthType = 'password' | 'key'

/** 远端探测结果（test 接口返回的 probe） */
export interface TrainingEnvProbe {
  fingerprint?: string | null
  hostname?: string
  os?: string
  python?: string
  gpus?: string[]
  disk_free?: string
  remote_root_writable?: boolean
  reference_dir_exists?: boolean
  activate_ok?: boolean
  activate_error?: string
}


export type TrainingEnvOverlayStatus = 'unknown' | 'ready' | 'missing' | 'need_sudo' | 'unsupported' | 'error'

/** 环境卡片上的 overlay 依赖探测结果（POST /training-envs/{id}/overlay/check） */
export interface TrainingEnvOverlay {
  status: TrainingEnvOverlayStatus
  detail: string
  fuse_installed: boolean
  fuse_path: string
  fusermount3: boolean
  is_root: boolean
  sudo: boolean
  sudo_nopass: boolean
  package_manager: string
  mount_ok: boolean
  fallback_mount: string
  checked_at: string
}

export interface TrainingEnvOverlayResult {
  ok: boolean
  overlay: TrainingEnvOverlay
}

/** 安装结果：need_sudo_password=true 时需在弹窗中输入 sudo 密码后重试 */
export interface TrainingEnvOverlayInstallResult extends TrainingEnvOverlayResult {
  installed: boolean
  need_sudo_password: boolean
  message: string
  output_tail?: string
}

/** 训练环境 DTO（不含任何明文凭据） */
export type EnvKind = 'training' | 'test' | 'breeding'

export interface TrainingEnv {
  id: number
  name: string
  /** 环境类型：训练 / 测试 / 繁衍；历史数据缺省视为 training */
  kind?: EnvKind
  kind_label?: string
  host: string
  port: number
  username: string
  auth_type: TrainingEnvAuthType
  has_password: boolean
  has_private_key: boolean
  host_key_fp: string | null
  remote_root: string
  reference_dir: string
  activate_cmd: string | null
  max_parallel: number | null
  /** 训练数据目录指纹校验时每个目录的超时秒数；为空时后端回退默认 3 秒 */
  manifest_timeout_seconds?: number | null
  workspace_mode?: TrainingEnvWorkspaceMode
  seed_allowlist?: string[]
  note: string | null
  last_status: 'ok' | 'error' | null
  last_error: string | null
  last_check_at: string | null
  last_probe: TrainingEnvProbe | null
  /** 最近一次 overlay 依赖探测结果（缺省视为未检测） */
  overlay?: TrainingEnvOverlay
  created_at: string
  updated_at: string
}

/** 新建 / 更新训练环境的请求体；编辑时 password / private_key 留空表示保持原值 */
export type TrainingEnvWorkspaceMode = "auto" | "overlay" | "worktree" | "copy"

export interface TrainingEnvInput {
  name: string
  kind?: EnvKind
  host: string
  port?: number
  username: string
  auth_type: TrainingEnvAuthType
  password?: string
  private_key?: string
  passphrase?: string
  remote_root?: string
  reference_dir?: string
  activate_cmd?: string | null
  max_parallel?: number | null
  manifest_timeout_seconds?: number | null
  workspace_mode?: TrainingEnvWorkspaceMode
  seed_allowlist?: string[]
  note?: string | null
}

export interface TrainingEnvTestResult {
  ok: boolean
  message: string
  fingerprint?: string
  probe?: TrainingEnvProbe
  env?: TrainingEnv
}

/** 草稿 / 项目 DTO 中内嵌的训练环境摘要 */
export interface TrainingEnvRef {
  id: number
  name: string
  host: string
  port: number
  username: string
  remote_root: string
  reference_dir: string
}

/** 项目独立测试集校验结果（POST /projects/{id}/tests/check） */
export interface ProjectTestsCheckItem {
  name: string
  path: string
  description: string
  /** true 存在 / false 不存在 / null 未检查（无可用环境或单项异常） */
  exists: boolean | null
  is_dir: boolean
  error: string
}

/** 对话上下文占用：某一组成部分的 token 估算（key 顺序：system/tools/context/summary/messages） */
export interface ContextPart {
  key: string
  label: string
  tokens: number
  /** 相对上下文窗口的百分比（1 位小数；未配置窗口时为 0） */
  percent: number
}

/** 上下文预算的计算方式（窗口 − 协议开销 − 输出预留 = 输入预算），用于界面说明 */
export interface ContextCalc {
  window: number
  protocol: number
  max_output: number
  thinking: number
  output_reserve: number
  input_budget: number
  compact_ratio: number
}

/** 草稿对话上下文占用信息（GET 草稿 / SSE done 快照 / 手动压缩响应中的 context 字段） */
export interface ContextUsage {
  configured: boolean
  total: number
  used: number
  percent: number
  free: number
  over: boolean
  budget: number
  compact_ratio: number
  compact_trigger: number
  /** 是否达到上下文预警阈值（percent >= warning_threshold，默认 70）；旧响应可能缺省 */
  warning?: boolean
  /** 预警级别：ok / warn（>=70%）/ critical（达到压缩阈值或 90%）；旧响应可能缺省，前端按 percent 推断 */
  warning_level?: 'ok' | 'warn' | 'critical' | string
  /** 预警百分比阈值（默认 70） */
  warning_threshold?: number
  /** 最近一条带思考过程的助手消息的思考 token（输出侧展示，不计入 used / parts） */
  thinking_tokens?: number
  /** 计算方式说明；配置过小时后端不给，前端隐藏 */
  calc?: ContextCalc | null
  /** 配置过小导致预算不可用时的可读提示（空串表示正常） */
  error?: string
  parts: ContextPart[]
}

/** 草稿确认状态：draft 草稿 / confirming 后台确认中 / confirmed 已确认 */
export type ChatDraftStatus = 'draft' | 'confirming' | 'confirmed'

/** 项目筹备草稿（GET /projects/chat-drafts/{id}）的异步确认状态字段 */
export interface ChatDraftConfirmFields {
  /** 草稿状态；确认成功后为 confirmed */
  status: ChatDraftStatus | string
  /** 等价于 status === 'confirming' */
  confirming: boolean
  /** 后台确认失败时非空，同时 status 回到 draft、confirming=false */
  confirm_error: string
  /** 确认成功后新建/修改后的项目 id */
  confirm_project_id: number | null
}

/** POST /projects/chat-drafts/{id}/confirm 响应（异步确认立即返回 confirming） */
export interface ChatDraftConfirmResponse {
  status: ChatDraftStatus | string
  draft_id?: number
  confirm_project_id?: number | null
  /** 兼容旧同步响应：直接返回项目 id（无 status 字段） */
  id?: number
}

export interface ProjectTestsCheck {
  env_id: number | null
  effective_env_id: number | null
  env_name: string
  is_separate: boolean
  available: boolean
  message: string
  items: ProjectTestsCheckItem[]
}

/* ---------- 对话附件（POST /api/v1/uploads） ---------- */

/** 对话附件描述（服务端返回：url 为 `/api/v1/uploads/{id}`，下载 / 预览需登录鉴权） */
export interface ChatAttachment {
  id: number
  filename: string
  mime: string
  size: number
  url: string
  /** image（图片缩略图）/ text（文本 / 代码文件名 chip） */
  kind: 'image' | 'text' | string
}

/** 单条消息最多附件数 / 单个附件上限（与后端 MAX_ATTACHMENTS_PER_MESSAGE / upload_max_bytes 一致） */
export const MAX_CHAT_ATTACHMENTS = 8
export const MAX_CHAT_ATTACHMENT_BYTES = 10 * 1024 * 1024

/* ---------- 执行者 Agent 执行过程（GET /experiments/{id}/agent-trace） ---------- */

/** 执行者 Agent 执行事件类型 */
export type ExperimentAgentEventType =
  | 'user'
  | 'assistant'
  | 'reasoning'
  | 'tool_call'
  | 'tool_result'
  | 'compaction'
  | 'error'
  | 'status'
  | string

/** 执行者 Agent 执行过程单条事件 */
export interface ExperimentAgentEvent {
  seq: number
  type: ExperimentAgentEventType
  ts?: string
  /** user / assistant / reasoning / compaction / error / status 事件的文本内容 */
  content?: string
  /** tool_call / tool_result 的调用 id，用于成对合并 */
  call_id?: string
  /** 工具名：run_bash / list_files / read_file / search_files / write_file / edit_file 等 */
  name?: string
  args?: Record<string, any>
  /** tool_result 是否成功 */
  ok?: boolean
  /** tool_result 输出（可能较长） */
  output?: string
  /** user 事件："queued"（排队中，尚未注入）、"sent"（已发送）或 "cancelled"（排队期间已撤回） */
  status?: string
  /** user 事件的附件描述列表（旧数据缺省） */
  attachments?: ChatAttachment[] | null
  /** user 事件发送者：coordinator=协调者平台纠偏消息；旧数据或普通用户消息缺省为 user */
  sender?: string
  /** assistant 事件：插队打断后保留的部分正文标记为 true（被中止的那一轮） */
  partial?: boolean
  meta?: Record<string, any>
}

/** 执行者 Agent 上下文占用信息 */
export interface ExperimentAgentContext {
  total: number
  used: number
  percent: number
  /** 最近一轮思考的 token（输出侧展示，不计入 used / percent） */
  thinking_tokens?: number
  /** 输入预算（窗口 − 协议开销 − 输出预留） */
  budget?: number
  /** 计算方式说明；配置过小时后端不给，前端隐藏 */
  calc?: ContextCalc | null
  /** 配置过小导致预算不可用时的可读提示（空串表示正常） */
  error?: string
  compact_ratio?: number
  compact_trigger?: number
  compactions?: number
  /** 上下文预警（后端提供时优先使用；旧响应缺失时前端按 percent 推断） */
  warning?: boolean
  warning_level?: 'ok' | 'warn' | 'critical'
  warning_threshold?: number
  /** 上下文字段的分段占比（system / tools / context / summary / messages）；旧会话可能缺失 */
  parts?: ContextPart[]
}

/** 执行者 Agent 可用工具（GET /experiments/{id}/agent-trace 的 tools 项） */
export interface ExperimentAgentTool {
  name: string
  description?: string
  /** 工具参数 JSON Schema；后端可能缺省 */
  parameters?: Record<string, any>
}

/** 执行者 Agent 运行参数（字段都可能缺省） */
export interface ExperimentAgentParams {
  temperature?: number
  max_output_tokens?: number
  max_tool_rounds?: number
  context_tokens?: number
  compact_ratio?: number
}

/** 执行者 Agent 运行环境与轮次统计（字段都可能缺省） */
export interface ExperimentAgentRuntime {
  mode?: 'remote' | 'unbound' | 'local' | string
  env?: string
  workspace?: string
  source?: string
  test_env?: string
  rounds?: number
  tool_calls?: number
  duration_ms?: number
}

/** 执行者 Agent 任务书快照分段（后端 parse_prompt_snapshot 输出） */
export interface ExperimentAgentPromptSection {
  /** system / role / context；无法分段时为 raw */
  key: string
  label: string
  note: string
  text: string
  /** 仅 context 段：JSON 解析成功时后端附带的冻结上下文 */
  context?: Record<string, any> | null
}

/** 执行者 Agent 执行过程 trace */
export interface ExperimentAgentTrace {
  experiment_id: number
  serial: number
  status: 'none' | 'running' | 'done' | 'error' | string
  /** true 表示 Agent 正在运行、可接收消息 */
  active: boolean
  model?: string
  started_at?: string | null
  finished_at?: string | null
  summary?: string
  error?: string
  /** 完整 system prompt 原文（后端新增，可能缺省） */
  system_prompt?: string
  /** 首轮 user 消息原文（后端新增，可能缺省） */
  user_prompt?: string
  /** 派发时固化的任务书 Prompt 快照原文（旧实验为空串） */
  prompt_snapshot?: string
  /** 任务书按结构分段后的内容（旧实验为空数组） */
  prompt_sections?: ExperimentAgentPromptSection[]
  /** 可用工具清单（后端新增，可能缺省） */
  tools?: ExperimentAgentTool[]
  /** 工具清单来源：session=该实验会话记录；current=会话未记录时回退到当前可用工具 */
  tools_source?: 'session' | 'current' | string
  /** 运行参数（后端新增，可能为 null） */
  params?: ExperimentAgentParams | null
  /** 运行环境与轮次统计（后端新增，可能为 null） */
  runtime?: ExperimentAgentRuntime | null
  context?: ExperimentAgentContext | null
  events: ExperimentAgentEvent[]
}

/** POST /experiments/{id}/agent-messages 响应 */
export interface ExperimentAgentMessageResult {
  ok: boolean
  queued?: boolean
  seq?: number
}

/** POST /experiments/{id}/agent-messages/steer 响应（运行中插队：中止当前生成并立即开始新一轮） */
export interface ExperimentAgentSteerResult {
  ok: boolean
  steered: boolean
  seq: number
  queued?: boolean
}

/** POST /experiments/{id}/agent-messages/{seq}/cancel 响应 */
export interface ExperimentAgentCancelResult {
  ok: boolean
  seq: number
  status: string
}

/** POST /experiments/{id}/agent-compact 响应 */
export interface ExperimentAgentCompactResult {
  ok: boolean
  queued: boolean
  seq: number
}

/* ---------- 目标协调者对话（GET /goals/{id}/coordinator/messages） ---------- */

/** 协调者对话中的单条平台事件（该目标最近的平台事件记录） */
export interface CoordinatorNotice {
  id: number
  text: string
  /** 排队中 / 处理中 / 已回复 / 已合并 / 仅记录 / 未完成 */
  state: string
  created_at: string
}

/** 助手消息按真实发生顺序排列的片段（思考 / 正文 / 工具调用） */
export interface ChatSegment {
  type: 'reasoning' | 'text' | 'tool'
  text?: string
  created_at?: string | null
  /** type === 'tool' 时： */
  id?: string
  name?: string
  ok?: boolean
  summary?: string
  purpose?: string
  args?: any
  output?: string
}

export interface ChatMessage {
  created_at?: string | null
  id: number | null
  role: string
  content: string
  reasoning?: string
  tools: { name: string; ok: boolean; summary: string; purpose?: string; args?: any; output?: string; created_at?: string | null }[]
  /** 历史助手消息的有序片段；有值时按片段顺序渲染 */
  segments?: ChatSegment[] | null
  pending?: boolean
  queued?: boolean
  /** 后端落库状态：queued / running / sent（缺省时沿用 queued/pending） */
  status?: string | null
  /** 用户消息的附件描述列表（图片缩略图 / 文本文件名 chip） */
  attachments?: ChatAttachment[] | null
  /** 助手消息被插队打断（后续轮次的 assistant 消息标记，旧数据缺省） */
  steered?: boolean
  /** 助手消息未输出完整即结束（被插队打断：partial 正文保留） */
  partial?: boolean
  /** 后端附加元信息（如 meta.steered = true 标记被插队打断的轮次） */
  meta?: Record<string, any> | null
}

/** POST /goals/{id}/coordinator/messages/steer 响应（运行中插队：中止当前生成并立即开始新一轮） */
export interface CoordinatorSteerResult {
  ok: boolean
  steered: boolean
  active: boolean
  /** 新写入（queued 状态）的用户消息 id */
  message_id: number
  session_id: number
  queued?: boolean
}

/** 项目筹备草稿中的单条对话消息（GET /projects/chat-drafts/{id}） */
export interface ChatDraftMessage {
  role: string
  content?: string
  reasoning?: string
  created_at?: string | null
  tool_calls?: any[]
  segments?: ChatSegment[] | null
  ui?: any
  name?: string
  /** 后端落库状态：queued / running / sent（缺省时沿用 queued/pending） */
  status?: string | null
  /** 用户消息的附件描述列表（图片缩略图 / 文本文件名 chip） */
  attachments?: ChatAttachment[] | null
  [key: string]: any
}

/** GET /goals/{id}/coordinator/messages 响应 */
/** 协调者对话的压缩情况（与模型实际收到的历史同口径） */
export interface ChatCompression {
  compacted: boolean
  dropped_messages: number
  kept_messages: number
  summary_tokens: number
  total_messages: number
  summary?: string | null
  /** 后端补充的压缩模式与摘要来源（旧响应可能缺省） */
  mode?: string | null
  summary_source?: string | null
  [key: string]: any
}

/** POST /goals/{id}/coordinator/compact 与 /projects/{id}/director-chat/compact 响应 */
export interface CompactResult {
  compression: ChatCompression
}

/** GET /goals/{id}/coordinator/export 与 /projects/{id}/director-chat/export 响应 */
export interface ChatExportResult {
  filename: string
  content: string
  format?: string
  message_count?: number
}

/** GET /experiments/{exp_id}/report/export 响应 */
export interface ReportExportResult {
  filename: string
  content: string
  format: string
  section_count: number
}

/** GET /projects/chat-drafts/{draft_id}/export 响应 */
export interface DraftChatExportResult {
  filename: string
  content: string
  format: string
  message_count: number
}

/** GET /goals/{id}/coordinator/summary 与 /projects/{id}/director-chat/summary 响应（当前滚动压缩摘要） */
export interface ChatSummaryInfo {
  has_summary: boolean
  summary: string
  covered_id: number | null
  model: string
  updated_at: string | null
  summary_tokens: number
}

export interface CoordinatorHistory {
  messages?: ChatMessage[] | null
  generating?: boolean
  system_prompt?: string | null
  available_tools?: { name: string; description?: string | null }[] | null
  /** 该目标最近平台事件（旧响应可能缺省） */
  notices?: CoordinatorNotice[] | null
  /** 排队中的平台事件数 */
  notice_pending?: number
  /** 处理中的平台事件数 */
  notice_processing?: number
  /** 目标所有者是否配置了可用 Agent 模型（缺省视为未知，不显示缺配置提示） */
  agent_ready?: boolean
  /** 上下文占用（仅属主且 Agent 可用时返回） */
  context?: ContextUsage | null
  /** 压缩情况（仅属主且 Agent 可用时返回） */
  compression?: ChatCompression | null
  /** 协调者调用 ask_user 后的待回答问题（{id, questions, purpose, created_at, status}）；刷新后据此恢复弹窗 */
  pending_question?: CoordinatorPendingQuestion | null
  /** 提问状态（新后端）：pending 为当前待答，last_expired 为最近一次过期（pending 为空时才用于提示） */
  question_state?: CoordinatorQuestionState | null
}

/** 协调者提问中单个问题 */
export interface CoordinatorQuestionItem {
  id?: string
  question: string
  options?: { label: string; description?: string }[]
}

/** 待回答问题（pending_question / question_state.pending，SSE question 事件与 done.pending_question 同构） */
export interface CoordinatorPendingQuestion {
  id?: string
  questions: CoordinatorQuestionItem[]
  purpose?: string
  created_at?: string
  status?: string
}

/** 已过期提问（question_state.last_expired）：reason 为 answered/new_event/user_message/replaced/terminal/timeout */
export interface CoordinatorExpiredQuestion {
  id?: string
  questions: CoordinatorQuestionItem[]
  purpose?: string
  expired_at?: string
  reason?: string
  status?: string
}

/** GET /goals/{id}/coordinator/messages 的 question_state */
export interface CoordinatorQuestionState {
  pending?: CoordinatorPendingQuestion | null
  last_expired?: CoordinatorExpiredQuestion | null
  answered?: boolean
}

/** 协调者对话的单个会话（GET /goals/{id}/coordinator/sessions） */
export interface CoordinatorSession {
  id: number
  title: string
  is_default: boolean
  created_at: string
  updated_at: string
  message_count: number
  last_message_at: string | null
  last_message_preview: string
  generating: boolean
}

/** GET /goals/{id}/coordinator/sessions 响应 */
export interface CoordinatorSessionsResult {
  sessions: CoordinatorSession[]
  /** 各会话是否有正在进行的生成（键为会话 id 字符串） */
  active?: Record<string, boolean>
}

/* ---------- 模型训练专家战略（按目标，GET /projects/{project_id}/strategy?goal_id=） ---------- */

export interface StrategyIdea {
  title: string
  direction: string
  kind?: number | null
  change: string
  hypothesis?: string
  rationale?: string
  risk?: string
}

export interface StrategyGoal {
  goal_id: number
  assessment: string
  focus: string
  ideas: StrategyIdea[]
  avoid: string[]
  next_steps: string[]
}

export interface ProjectStrategy {
  id: number
  project_id: number
  goal_id?: number | null
  version: number
  status: string
  provider: string
  model: string
  summary: string
  diagnosis: string
  /** @deprecated 历史兼容：旧版本战略可能仍带 hypotheses 自由文本；新版本不再写入，假设以假设账本为准 */
  hypotheses?: string[]
  goals: StrategyGoal[]
  next_steps: string[]
  error: string
  latency_ms: number
  created_at: string
}

export interface StrategyJobStatus {
  running: boolean
  already?: boolean
  started_at?: number | null
  elapsed_seconds: number
  error: string
  finished?: boolean
}

export interface StrategyStagnation {
  streak: number
  threshold: number
  stagnant: boolean
}

export interface ProjectStrategyOverview {
  goal_id?: number | null
  latest: ProjectStrategy | null
  last_run: ProjectStrategy | null
  history: ProjectStrategy[]
  job: StrategyJobStatus
  stagnation?: Record<string, StrategyStagnation>
}

/* ---------- 数据繁衍（GET /projects/{id}/breeding） ---------- */

export interface BreedingBlacklist {
  entries: string[]
  paths: string[]
}

export interface BreedingConfig {
  /** 繁衍命令模板，可用占位符 {input} {output} {work_dir} {config} {blacklist} {quarantine} */
  command: string
  command_cwd: string
  blacklist: BreedingBlacklist
  /** 隔离样本保留天数；0 表示永久保留 */
  quarantine_retention_days: number
  timeout_seconds: number
}

export interface DataBreedingTaskSummary {
  kept?: number
  rejected?: number
  total?: number
  stats?: Record<string, any>
  output_files?: string[]
  [key: string]: any
}

export type DataBreedingTaskStatus = 'pending' | 'running' | 'succeeded' | 'partial' | 'failed' | 'cancelled' | string

/** 单个繁衍环境上的一次执行（多环境任务每个环境一个 run） */
export interface DataBreedingRun {
  id: number
  task_id: number
  env_id: number | null
  /** 执行该 run 的繁衍环境名称（后端返回，可为空） */
  env_name?: string
  status: DataBreedingTaskStatus
  work_dir: string
  output_dir: string
  quarantine_dir?: string
  remote_pid?: number | null
  exit_code: number | null
  summary: DataBreedingTaskSummary | null
  error: string
  log_tail: string
  is_registered: boolean
  dataset_version: number | null
  created_at: string | null
  started_at: string | null
  finished_at: string | null
}

export interface DataBreedingTask {
  id: number
  project_id: number
  name: string
  status: DataBreedingTaskStatus
  source_path: string
  output_dir: string
  work_dir: string
  env_id: number | null
  /** 执行该任务的繁衍环境名称（前端补充显示用，可为空） */
  env_name?: string
  /** 任务选择的繁衍环境 id 列表（旧响应缺省按 [] 处理） */
  env_ids?: number[]
  /** 任务选择的繁衍环境名称列表（旧响应缺省按 [] 处理） */
  env_names?: string[]
  /** 每个环境的执行明细（旧响应缺省按 [] 处理） */
  runs?: DataBreedingRun[]
  /** 成功 run 的输出目录列表（旧响应缺省按 [] 处理） */
  output_dirs?: string[]
  category: string
  weight: number
  params: Record<string, any>
  is_registered: boolean
  dataset_version: number | null
  summary: DataBreedingTaskSummary | null
  error: string
  log_tail: string
  exit_code: number | null
  created_at: string | null
  started_at: string | null
  finished_at: string | null
}

export interface DataBreedingEnv {
  id: number
  name: string
  host: string
  remote_root: string
  username?: string
  port?: number
  /** 该环境上进行中的繁衍任务数（owner 响应附带） */
  running?: number
}

export interface DataBreedingResponse {
  config: BreedingConfig
  tasks: DataBreedingTask[]
  can_manage: boolean
  env_bound: boolean
  /** 已绑定的有效繁衍环境列表（仅属主返回；非属主为 []，旧响应可能缺省） */
  envs?: DataBreedingEnv[]
  /** 兼容旧字段：首个繁衍环境或 null；前端改用 envs */
  env: DataBreedingEnv | null
}

/* ---------- 运维平台（后台活动审计 / 运维概览 / 操作审计） ---------- */

export interface OpsCategory {
  key: string
  label: string
}

export interface OpsStatus {
  key: string
  label: string
}

export interface OpsEventItem {
  id: number
  firm_id: number
  project_id: number | null
  goal_id: number | null
  project_name: string
  goal_name: string
  category: string
  category_label: string
  action: string
  actor: string
  actor_label: string
  status: string
  status_label: string
  summary: string
  detail: Record<string, any> | any
  created_at: string
}

export interface OpsEventList {
  items: OpsEventItem[]
  total: number
  limit: number
  offset: number
  categories: OpsCategory[]
  statuses: OpsStatus[]
}

export interface OpsCategoryCount extends OpsCategory {
  count_24h: number
  error_count_24h: number
}

export interface OpsBackgroundJob {
  kind: string
  project_id?: number | null
  goal_id?: number | null
  running?: boolean
  elapsed_seconds?: number
  [key: string]: any
}

export interface OpsServerInfo {
  started_at: string
  uptime_seconds: number
  generated_at: string
  tick_seconds: number
  sim_autostart: boolean
}

export interface OpsOverviewCounts {
  running_experiments: number
  active_goals: number
  running_breeding: number
  events_24h: number
  errors_24h: number
  ok_24h: number
  info_24h: number
}

export interface OpsOverview {
  counts: OpsOverviewCounts
  categories: OpsCategoryCount[]
  recent_errors: OpsEventItem[]
  recent_events: OpsEventItem[]
  server: OpsServerInfo
  background_jobs: OpsBackgroundJob[]
  statuses: OpsStatus[]
  actors: Record<string, string>
}

export interface AdminAuditLog {
  id: number
  action: string
  detail: any
  created_at: string
}

/* ---------- 运维平台：网络搜索系统配置（/ops/search-config，管理员） ---------- */

/** 配置来源：system = 运维平台系统设置；env = 环境变量；none = 未配置 */
export type SearchConfigSource = 'system' | 'env' | 'none'

/** 各配置项的实际来源（系统设置优先于环境变量） */
export interface SearchConfigSourceMap {
  provider: SearchConfigSource | string
  base_url: SearchConfigSource | string
  api_key: SearchConfigSource | string
  allow_private: SearchConfigSource | string
}

/** GET / PUT / DELETE /ops/search-config 响应（不含 api_key 明文） */
export interface SearchConfig {
  /** 搜索引擎：''（不启用）/ searxng / tavily / brave */
  provider: '' | 'searxng' | 'tavily' | 'brave' | string
  base_url: string
  timeout_seconds: number
  allow_private: boolean
  /** 系统设置（或环境变量）中是否已保存 API Key；明文永不返回 */
  api_key_set: boolean
  enabled: boolean
  /** 当前生效并会注入 Agent 的工具名，如 web_search / web_fetch / intranet_search */
  tools: string[]
  source: SearchConfigSourceMap
  /** 各用户已配置的内网站点数量 */
  intranet_sites_count: number
  message?: string
}

/** 测试搜索返回的样例条目（最多展示前 3 条） */
export interface SearchConfigTestSample {
  title: string
  url: string
}

/** POST /ops/search-config/test 响应 */
export interface SearchConfigTestResult {
  ok: boolean
  message: string
  sample?: SearchConfigTestSample[]
}

/** GET /ops/search-config/intranet-sites 条目（只读，运维查看，不含任何凭据） */
export interface OpsIntranetSite {
  id: number | string
  name: string
  base_url: string
  kind: 'mediawiki' | 'web' | string
  auth_type: 'none' | 'header' | 'cookie' | 'basic' | string
  /** 后端给出的鉴权摘要（只含类型与凭据名称，不含值） */
  auth_summary: string
  enabled: boolean
  owner_name: string
  owner_email: string
  created_at?: string | null
}

/** GET /ops/search-config/intranet-sites 响应 */
export interface OpsIntranetSiteListResult {
  sites: OpsIntranetSite[]
}

/* ---------- LLM token 用量与成本（GET /ops/usage、GET /me/usage） ---------- */

export interface UsageTotals {
  requests: number
  prompt_tokens: number
  completion_tokens: number
  reasoning_tokens: number
  total_tokens: number
  input_cost: number
  output_cost: number
  total_cost: number
  estimated_requests: number
}

export interface UsageGroup extends UsageTotals {
  time_bucket?: string
  model?: string
  provider?: string
  user_id?: number | null
  scope_type?: string | null
  scope_id?: number | null
  kind?: string | null
  tool_name?: string | null
  goal_id?: number | null
  project_id?: number | null
  status?: string | null
  [key: string]: any
}

export interface UsageAggregate {
  pricing_version: string
  totals: UsageTotals
  groups: UsageGroup[]
}

/* ---------- 协调者子 Agent（GET /goals/{goal_id}/subagents） ---------- */

/** 子 Agent 运行模式：wait=等待结果返回；background=后台运行 */
export type SubagentMode = 'wait' | 'background'

/** 子 Agent 状态：运行中 / 已中断 / 已完成 / 失败 / 已停止 */
export type SubagentStatus = 'running' | 'interrupted' | 'done' | 'failed' | 'stopped'

export interface Subagent {
  id: number
  goal_id: number
  title: string
  objective: string
  mode: SubagentMode | string
  /** 是否由协调者授权写权限（true=可写，false=只读研究助手） */
  writable?: boolean
  status: SubagentStatus | string
  summary: string
  error: string
  created_at: string
  started_at?: string | null
  finished_at?: string | null
  updated_at?: string | null
  events_count?: number
  last_event_at?: string | null
}

/** 子 Agent 事件类型（data 为对应 JSON，解析时兼容常见键名） */
export type SubagentEventType = 'user' | 'reasoning' | 'text' | 'tool_call' | 'tool_result' | 'status' | 'error'

export interface SubagentEvent {
  seq: number
  type: SubagentEventType | string
  data: Record<string, any> | any
  created_at?: string | null
}

/** GET /goals/{goal_id}/subagents 响应（按创建倒序） */
export interface SubagentListResult {
  items: Subagent[]
}

/** GET /goals/{goal_id}/subagents/{subagent_id}/events 响应 */
export interface SubagentEventsResult {
  items: SubagentEvent[]
  status: SubagentStatus | string
  summary: string
}

/** PUT /goals/{goal_id}/subagent-settings 请求 / 响应 */
export interface SubagentSettings {
  max_parallel: number | null
}

export interface SubagentSettingsResult {
  max_parallel: number
}

/* ---------- 待回答问题全局提醒（GET /pending-questions） ---------- */

/** 待回答的单个问题（来自 Question Tool 等） */
export interface PendingQuestion {
  text: string
  options?: string[]
  purpose?: string | null
}

/** 待回答问题条目：草稿或目标 */
export interface PendingQuestionItem {
  kind: 'draft' | 'goal'
  target_id: number
  title: string
  questions: PendingQuestion[]
  /** 草稿 ask_user 的 question_id（回答时回传，目标协调者为空串） */
  question_id?: string
  purpose?: string | null
  created_at: string | null
  status_label?: string
}

/** GET /pending-questions 响应（items 可能被截断，total 为真实总数） */
export interface PendingQuestionsResult {
  items: PendingQuestionItem[]
  total: number
}

/* ---------- 顶栏通知中心（GET /notifications） ---------- */

/** 通知严重度：info 蓝 / warning 橙 / critical 红 */
export type NotificationSeverity = 'info' | 'warning' | 'critical'

/** 通知目标类型；link_path 缺失时用于推导站内跳转路径 */
export type NotificationTargetType = 'project' | 'goal' | 'experiment' | 'chat' | 'system'

export type NotificationState = 'unread' | 'read' | 'dismissed'

/** 当前用户的一条站内通知 */
export interface UserNotification {
  id: number
  /** dispatch_failed / experiment_failed / question / restart_resumed ... */
  kind: string
  severity: NotificationSeverity
  title: string
  body: string
  target_type: NotificationTargetType
  target_id: number | null
  /** 站内路径，可直接 router.push */
  link_path: string
  state: NotificationState
  /** 'YYYY-MM-DD HH:mm:ss' */
  created_at: string
  read_at?: string | null
}

/** GET /notifications 响应；unread 为当前用户未读总数 */
export interface NotificationListResult {
  items: UserNotification[]
  unread: number
}

/** GET /notifications/unread-count 响应 */
export interface NotificationUnreadResult {
  unread: number
}

/** POST /notifications/read 响应 */
export interface NotificationReadResult {
  updated: number
}

/** POST /notifications/{id}/dismiss 响应 */
export interface NotificationDismissResult {
  ok: boolean
}

/* ---------- Webhook status & test (GET/POST /notify-webhook/*) ---------- */

/** GET /notify-webhook/status */
export interface NotifyWebhookStatus {
  enabled: boolean
  /** info / warning / critical */
  min_severity: NotificationSeverity | string
  /** host of the configured URL (no path or query) */
  url_host: string
  /** http / https */
  transport: string
  /** 'YYYY-MM-DD HH:mm:ss'; null when nothing has been sent successfully */
  last_sent_at: string | null
}

/** POST /notify-webhook/test */
export interface NotifyWebhookTestResult {
  ok: boolean
  enabled: boolean
  sent: number
  error: string
}

/* ---------- Database status (GET /system/database) ---------- */

/** GET /system/database；需登录 */
export interface SystemDatabaseInfo {
  /** postgresql / sqlite */
  dialect: string
  /** SQLAlchemy 驱动名，如 psycopg、sqlite3 */
  driver: string
  /** 如 'PostgreSQL 18.0'；服务端读取失败时为 null */
  version: string | null
  /** 当前连接的库名，如 orbit */
  database: string
}

/* ---------- 协调者 LLM 请求记录（GET /goals/{id}/coordinator/llm-requests） ---------- */

/** Prompt 分段来源：system_prompt / context / tools / history / user / compaction */
export interface LlmPromptSegment {
  key: string
  label: string
  source?: string
  message_index?: number | null
  text: string
  empty: boolean
  note?: string
}

/** 单次 LLM 请求记录（含请求头/请求体/Prompt 分段/响应/错误与重试序号） */
export interface LlmRequestLog {
  id: number
  kind: string
  message_id: number | null
  turn_id: number | null
  round_no: number
  attempt_no: number
  status: 'running' | 'success' | 'error' | string
  model: string
  provider: string
  base_url: string
  request_url: string
  request_headers: Record<string, string> | null
  request_body: any
  prompt_segments: LlmPromptSegment[] | null
  response_body: any
  error: string
  duration_ms: number
  created_at: string
}

/** GET /goals/{id}/coordinator/llm-requests 响应 */
export interface LlmRequestsResult {
  requests: LlmRequestLog[]
  turn_id?: number | null
  message_id?: number | null
  active?: boolean
}

/** MCP 传输方式：http = Streamable HTTP，sse = 旧版 SSE，stdio = 本地命令子进程 */
export type MCPTransport = 'http' | 'sse' | 'stdio'

/**
 * 个人 MCP 服务器（凭据只保存不返回）。
 * http / sse 使用 url + header_names；stdio 使用 command + args + env_names。
 * 旧数据可能缺少 args / env_names / command，均为可空。
 */
export interface MCPServer {
  id: number | string
  name: string
  transport: MCPTransport
  /** http / sse 端点；stdio 为空串 */
  url: string
  /** stdio 可执行文件名或路径；http / sse 为空 */
  command?: string | null
  /** stdio 启动参数；http / sse 为空或 null */
  args?: string[] | null
  enabled: boolean
  timeout_seconds: number
  /** 已保存的请求头名称（不含值），仅 http / sse */
  header_names: string[]
  /** 已保存的环境变量名称（不含值），仅 stdio；旧数据可能缺失 */
  env_names?: string[]
  created_at?: string | null
}

/** MCP 工具预览（测试连接返回） */
export interface MCPToolPreview {
  name: string
  description?: string | null
}

/** MCP 测试连接 / 保存前探测结果 */
export interface MCPTestResult {
  ok: boolean
  message: string
  tools: MCPToolPreview[]
}

/** GET /me/mcp-servers 响应（兼容直接返回数组） */
export type MCPServerListResult = { servers?: MCPServer[] } | MCPServer[]

/** 内网站点类型：mediawiki = MediaWiki API；web = 普通网页搜索页 */
export type IntranetSiteKind = 'mediawiki' | 'web'

/** 内网站点鉴权类型：none = 无需鉴权 / header = Header Token / cookie = Cookie / basic = 账号密码 */
export type IntranetSiteAuthType = 'none' | 'header' | 'cookie' | 'basic'

/**
 * 个人内网站点（内网 Wiki / 网页搜索源；凭据只保存不返回）。
 * header_names 仅包含已保存的凭据名称（不含值），具体名称由 auth_type 决定：
 * header -> Authorization；cookie -> Cookie；basic -> user / password；none -> 空数组。
 */
export interface IntranetSite {
  id: number | string
  name: string
  base_url: string
  kind: IntranetSiteKind
  auth_type: IntranetSiteAuthType
  /** 已保存的凭据名称（不含值） */
  header_names: string[]
  enabled?: boolean
  created_at?: string | null
}

/** GET /me/web-tools 返回的内网站点摘要 */
export interface IntranetSiteSummary {
  id: number | string
  name: string
  base_url: string
  kind?: IntranetSiteKind | string
  auth_type?: IntranetSiteAuthType | string
}

/** GET /me/intranet-sites 响应（兼容直接返回数组） */
export type IntranetSiteListResult = { sites?: IntranetSite[] } | IntranetSite[]

/** 内网站点测试连接 / 保存前探测结果 */
export interface IntranetSiteTestResult {
  ok: boolean
  message: string
}

/** 网络搜索工具状态（GET /me/web-tools，由部署环境变量配置，前端只读） */
export interface WebToolsStatus {
  enabled: boolean
  /** 搜索引擎：searxng / tavily / brave；未配置时为空串 */
  provider: string
  /** 已注入 Agent 的工具名，如 web_search / web_fetch（配置内网站点后可能出现 intranet_search） */
  tools: string[]
  /** 未启用时的说明文案 */
  message?: string
  /** 当前账号已配置的内网站点摘要（旧后端无此字段） */
  intranet_sites?: IntranetSiteSummary[]
}

/** 研究假设状态：待验证 / 验证中 / 已证实 / 已证伪 / 暂不确定 / 已放弃 */
export type HypothesisStatus = 'open' | 'testing' | 'supported' | 'refuted' | 'inconclusive' | 'dropped'

/** 假设的预测条件：指标 op 阈值 @ 测试集 */
export interface HypothesisPrediction {
  metric: string
  op: string
  target: number | string
  test_set: string
}

/** 实验自动判定结果：达标（符合预测）/ 未达预测 / 无法判定 */
export type HypothesisVerdict = 'predicted_met' | 'predicted_not_met' | 'inconclusive'

/** 实验自动判定的指标明细（二期字段，旧数据可能缺失） */
export interface HypothesisVerdictMetrics {
  predicted_metric?: string | null
  predicted_op?: string | null
  predicted_target?: number | string | null
  test_set?: string | null
  actual?: number | null
  control_actual?: number | null
  delta?: number | null
  repeats?: number | null
  verdict?: HypothesisVerdict | null
}

/** 假设关联实验的引用（serial 为实验序号，relation 为关联方式） */
export interface HypothesisExperimentRef {
  serial: number
  relation: 'tests' | 'control' | 'ablation'
  /** 二期：该实验的自动判定结果；旧数据可能缺失或为 null */
  verdict?: HypothesisVerdict | null
  /** 二期：自动判定依据说明 */
  verdict_note?: string
  /** 二期：自动判定指标明细 */
  verdict_metrics?: HypothesisVerdictMetrics | null
}

/** 自动证据推荐的结论枚举 */
export type HypothesisEvidenceRecommendation = 'supported' | 'refuted' | 'inconclusive' | 'needs_more_data'

/** 假设自动证据汇总（二期字段，旧数据可能缺失） */
export interface HypothesisEvidence {
  repeats: number
  has_control: boolean
  met_count: number
  not_met_count: number
  recommended: HypothesisEvidenceRecommendation
}

/** 研究假设账本条目 DTO */
export interface GoalHypothesis {
  id: number
  code: string
  statement: string
  rationale: string
  predicted: HypothesisPrediction | null
  status: HypothesisStatus
  conclusion: string
  concluded_by: string
  concluded_at: string
  experiments: HypothesisExperimentRef[]
  /** 二期：自动证据汇总；旧数据/一期后端可能缺失 */
  evidence?: HypothesisEvidence
  /** 二期：人工裁断证据不足时的提示（可能为空） */
  evidence_warning?: string
  created_at: string
  updated_at: string
}

/** GET /goals/{goal_id}/hypotheses 的按状态计数汇总 */
export interface HypothesisCounts {
  total: number
  open: number
  testing: number
  supported: number
  refuted: number
  inconclusive: number
  dropped: number
}

/** GET /goals/{goal_id}/hypotheses 响应 */
export interface GoalHypothesesResponse {
  hypotheses: GoalHypothesis[]
  counts: HypothesisCounts
}

// ---------- GPU 实时利用率与 GPU·小时统计 ----------
export interface EnvGpuInfo {
  index: number
  name: string
  utilization_gpu: number | null
  memory_used_mb: number | null
  memory_total_mb: number | null
  memory_used_pct: number | null
}

export interface EnvGpuSummary {
  count: number
  avg_utilization: number | null
  max_utilization: number | null
  memory_used_mb: number | null
  memory_total_mb: number | null
  memory_used_pct: number | null
}

export interface EnvGpuUsage {
  env_id: number | null
  env_name: string
  ok: boolean
  error: string
  checked_at: string
  gpus: EnvGpuInfo[]
  summary: EnvGpuSummary
  owner_id?: number
}

export interface GpuHoursGroup {
  bucket: string
  label: string
  gpu_hours: number
  experiments: number
  gpus: number
}

export interface GpuHoursTotals {
  gpu_hours: number
  experiments: number
  gpus: number
  running_experiments: number
  running_gpus: number
}

export interface GpuHoursResult {
  group_by: string
  since: string | null
  until: string | null
  totals: GpuHoursTotals
  groups: GpuHoursGroup[]
}

// ---------- 评测集与基准 ----------
export interface EvalSetItem {
  input: string
  expected?: string
  note?: string
}

export interface Benchmark {
  id: number
  eval_set_id: number
  name: string
  description: string
  metric: string
  baseline_value: number | null
  target_value: number | null
  higher_is_better: boolean
  notes: string
  created_at: string
  updated_at: string
}

export interface BenchmarkInput {
  eval_set_id?: number
  name: string
  description?: string
  metric?: string
  baseline_value?: number | null
  target_value?: number | null
  higher_is_better?: boolean
  notes?: string
}

export interface EvalSet {
  id: number
  name: string
  description: string
  kind: string
  kind_label?: string
  tags: string[]
  item_count: number
  benchmark_count: number
  created_at: string
  updated_at: string
  items?: EvalSetItem[]
  benchmarks?: Benchmark[]
}

export interface EvalSetInput {
  name: string
  description?: string
  kind?: string
  tags?: string | string[]
  items?: string | EvalSetItem[]
}
