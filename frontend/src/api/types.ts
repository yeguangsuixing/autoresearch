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

export interface GoalSummary {
  id: number
  project_id: number
  name: string
  state: string
  target: (number | null)[]
  desc: string
  version: number
  n: number
  slots: string[] | null
  tests: [string, string][]
  live_count: number
  hist_count: number
  best: number[]
  top: number
  held: number[]
  from_goal_id: number | null
  guide: string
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
  base_metrics: number[]
  metric_names: string[]
  dataset: { ver: number; rows: (string | number)[][] }
  dataset_version: number
  tests: [string, string][]
  brief: string
  goals?: GoalSummary[]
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
  state: string
  result: string | null
  live: boolean
  t: number
  length: number
  progress: number
  stage: string | null
  metrics: number[] | null
  prev: number[] | null
  note: string
  warm: boolean
  dataset: { ver: number; rows: (string | number)[][] }
  tests: [string, string][]
  /** 平台为该实验创建的独立工作目录（实验 Agent 只在此目录内改代码/配置） */
  workspace?: string | null
  /** 实验 Agent 在工作目录中的改动记录 / 失败原因 */
  workspace_note?: string | null
  prompt_snapshot: string
}

export interface GoalDetail {
  id: number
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
  slots: string[] | null
  tests: [string, string][]
  dataset: { ver: number; rows: (string | number)[][] }
  dataset_version: number
  best: number[]
  top: number
  top_exp_id: number | null
  serial: number
  guide: string
  held: number[]
  from_goal_id: number | null
  brief: string
  version: number
  config_version: number
  config_version_id: number
  owner_name: string
  mine: boolean
  share: boolean
  live_count: number
  hist_count: number
  refresh_count: number
  max_concurrency: number
  device_usage: { device: string; slots: number; running: number }[]
  live: ExperimentDTO[]
  trend: { serial: number; metrics: number[]; result: string | null }[]
  log: string[]
  can_intervene: boolean
  can_revise: boolean
  prompt_snapshot: string
  project_tests?: [string, string][]
  project_dataset_version?: number
  project_metric_keys?: number[]
  agent_runs?: AgentRun[]
  latest_plan?: AgentRun | null
}

export interface AgentPlanIdea {
  title: string
  direction: string
  kind: number | null
  change: string
  rationale: string
  risk: string
}

export interface AgentPlan {
  summary: string
  hypotheses: string[]
  ideas: AgentPlanIdea[]
  next_steps: string[]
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
  trend: { serial: number; metrics: number[] }[]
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
  experiment: ExperimentDTO
  goal_id: number
  project_id: number
  project_name: string
  goal_name: string
  domain: number
  metric_names: string[]
  target: (number | null)[]
  guide: string
  header: {
    id: number
    serial: number
    title: string
    status: string
    live: boolean
    benchmark: string | null
    time: string
    duration: string
    parent_label: string
    agent_slot: number
    metrics: number[] | null
    prev: number[]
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
