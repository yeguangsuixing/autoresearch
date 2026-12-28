import type {
  DirectorReviewListResult,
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
