import type { TrainingEnvRef } from './platform'

export interface User {
  id: number
  name: string
  email: string
  role: string
  firm_id: number | null
  firm_name: string
  is_admin: boolean
  is_platform_admin: boolean
  /** 首次登录强制改密（管理员创建/重置密码后为 true） */
  must_change_password?: boolean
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
  /** 执行方式：platform=平台托管（默认）；executor=执行者 Agent 监督训练与评估 */
  execution_mode?: 'platform' | 'executor'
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
  /** 校验规则版本（后端 contract.CONTRACT_VERSION；旧契约无此字段） */
  version?: number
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
  /** 绑定的通用环境 id 列表（按绑定顺序；与训练/测试/繁衍环境相互独立） */
  general_env_ids?: number[]
  /** 绑定的通用环境摘要（仅属主返回；非属主为空数组，后端旧响应可能缺省） */
  general_envs?: TrainingEnvRef[]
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
  /** 执行方式：platform=平台托管（默认）；executor=执行者 Agent 监督训练与评估 */
  execution_mode?: 'platform' | 'executor'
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
  /** 目标持续优化：达到预设指标后继续优化（开关） */
  continue_optimizing?: boolean
  /** 持续优化当前是否生效：开关开启且目标状态为「研究中」 */
  continue_optimizing_active?: boolean
  /** 当前最佳是否已满足目标指标与全部测试集条件 */
  target_met?: boolean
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
  /** 计划版本号（仅 kind=plan 且 status=ok 有意义；目标内成功写入的第几版，从 1 递增） */
  plan_version?: number | null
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

/** 目标计划版本历史（GET /goals/{id}/plans）：仅成功写入的版本，最新在前 */
export interface PlanVersionHistory {
  goal_id: number
  owner: boolean
  total: number
  latest_version: number | null
  items: AgentRun[]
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
  /** 顶部结论速览（非编号章节）：假设是否支持、关键指标、是否进入最佳、可信度与下一步 */
  conclusion?: {
    title?: string
    one_line?: string
    cards?: [string, string][]
    adopt?: string
    next_actions?: string[]
    /** 语音唤醒：误唤醒约束优先判定（约束未达标时唤醒率提升不采纳） */
    constraint_first?: { ok?: boolean; summary?: string; verdict?: string } | null
  } | null
  agent_report?: {
    model: string
    report: string
    lesson: string
    next_step: string
    latency_ms: number
    created_at: string
  } | null
  /** 按测试集派生指标：误唤醒/小时、唤醒率 95% Wilson 区间等（不改写原始 test_metrics） */
  derived_test_metrics?: Record<string, { false_wake_per_hour?: number; wake_rate_ci?: [number, number] }> | null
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
