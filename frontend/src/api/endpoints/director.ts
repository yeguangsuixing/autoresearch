import type {
  DirectorReviewListResult,
  DirectorReviewSettings,
  DirectorReviewSettingsSaveResult,
  DirectorReviewTriggerPayload,
  DirectorReviewTriggerResult,
} from '../types'
import { api } from '../core'

/* ---------- 模型训练专家复盘 API ---------- */

/**
 * 触发一次模型训练专家复盘（后台线程执行，立即返回 status="running" 的 review 行）。
 * 未配置模型 / 没有可复盘目标时返回 4xx（detail 为中文错误信息）。
 */
export function triggerDirectorReview(
  projectId: number,
  payload: DirectorReviewTriggerPayload = {},
): Promise<DirectorReviewTriggerResult> {
  const body: DirectorReviewTriggerPayload = {}
  if (payload.goal_id !== undefined) body.goal_id = payload.goal_id
  if (payload.force !== undefined) body.force = payload.force
  return api.post<DirectorReviewTriggerResult>(`/projects/${projectId}/director/review`, body)
}

/** 查询项目的模型训练专家复盘记录（按 id 倒序，最新在前） */
export function listDirectorReviews(
  projectId: number,
  params: { goalId?: number | null; limit?: number } = {},
): Promise<DirectorReviewListResult> {
  const qs = new URLSearchParams()
  if (params.goalId !== undefined && params.goalId !== null && Number.isFinite(Number(params.goalId)) && Number(params.goalId) > 0) {
    qs.set('goal_id', String(Math.trunc(Number(params.goalId))))
  }
  if (params.limit !== undefined && params.limit !== null && Number.isFinite(Number(params.limit)) && Number(params.limit) > 0) {
    qs.set('limit', String(Math.trunc(Number(params.limit))))
  }
  const query = qs.toString()
  return api.get<DirectorReviewListResult>(`/projects/${projectId}/director/reviews${query ? '?' + query : ''}`)
}
/* ---------- 模型训练专家定时复盘设置 ---------- */

/** 查询项目的定时复盘设置（{interval_minutes: N}；0 表示关闭定时复盘） */
export function getDirectorReviewSettings(projectId: number): Promise<DirectorReviewSettings> {
  return api.get<DirectorReviewSettings>(`/projects/${projectId}/director/review-settings`)
}

/** 保存项目的定时复盘设置（interval_minutes=0 表示关闭定时复盘） */
export function saveDirectorReviewSettings(
  projectId: number,
  intervalMinutes: number,
): Promise<DirectorReviewSettingsSaveResult> {
  return api.put<DirectorReviewSettingsSaveResult>(`/projects/${projectId}/director/review-settings`, {
    interval_minutes: intervalMinutes,
  })
}