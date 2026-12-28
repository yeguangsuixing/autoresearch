/* ---------- 模型训练专家复盘（POST /projects/{id}/director/review、GET /projects/{id}/director/reviews） ---------- */

/** 复盘发现（问题 / 观察） */
export interface DirectorReviewFinding {
  title?: string | null
  evidence?: string | null
  severity?: string | null
}

/** 复盘建议 */
export interface DirectorReviewSuggestion {
  priority?: number | null
  title?: string | null
  action?: string | null
  rationale?: string | null
  expected_effect?: string | null
}

/** 复盘结构化详情（后端 JSON 字段，可能缺省任意子字段） */
export interface DirectorReviewDetails {
  summary?: string | null
  findings?: DirectorReviewFinding[] | null
  suggestions?: DirectorReviewSuggestion[] | null
  coordinator_message?: string | null
  [key: string]: any
}

/** 一次模型训练专家复盘记录 */
export interface DirectorReview {
  id: number
  project_id: number
  goal_id?: number | null
  trigger?: 'scheduled' | 'manual' | string
  status?: 'running' | 'done' | 'failed' | string
  window_minutes?: number | null
  summary?: string | null
  details?: DirectorReviewDetails | null
  coordinator_message?: string | null
  sent?: boolean
  notice_id?: number | null
  model?: string | null
  error?: string | null
  created_at?: string | null
  finished_at?: string | null
}

/** 触发复盘请求体 */
export interface DirectorReviewTriggerPayload {
  goal_id?: number | null
  force?: boolean
}

/** 触发复盘响应：后台线程启动后立即返回（review 通常为 status="running" 的行） */
export interface DirectorReviewTriggerResult {
  started: boolean
  reason?: string
  review?: DirectorReview | null
}

/** 复盘列表响应（按 id 倒序，最新在前） */
export interface DirectorReviewListResult {
  reviews?: DirectorReview[] | null
}

/* ---------- 模型训练专家定时复盘设置（GET/PUT /projects/{project_id}/director/review-settings） ---------- */

/** 定时复盘设置：interval_minutes=0 表示关闭定时复盘 */
export interface DirectorReviewSettings {
  interval_minutes: number
}

/** 保存定时复盘设置响应：ok=true 表示已保存 */
export interface DirectorReviewSettingsSaveResult {
  ok: boolean
  interval_minutes: number
}