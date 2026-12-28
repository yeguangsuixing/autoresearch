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
export type EnvKind = 'training' | 'test' | 'breeding' | 'general'

export interface TrainingEnv {
  id: number
  name: string
  /** 环境类型：训练 / 测试 / 繁衍 / 通用；历史数据缺省视为 training */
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
