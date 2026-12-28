import type { Benchmark, BenchmarkInput, EnvGpuUsage, EvalSet, EvalSetInput, ExperimentDTO, Project, ProjectContract, ProjectTestsCheck, TrainingEnv, TrainingEnvInput, TrainingEnvOverlayInstallResult, TrainingEnvOverlayResult, TrainingEnvTestResult } from '../types'
import { api, request } from '../core'

/* ---------- SSH 远端训练环境 API ---------- */

export function listTrainingEnvs(): Promise<{ items: TrainingEnv[] }> {
  return api.get<{ items: TrainingEnv[] }>('/training-envs')
}

/* ---------- 评测集与基准 ---------- */

export function listEvalSets(query: { q?: string } = {}): Promise<{ items: EvalSet[] }> {
  const qs = new URLSearchParams()
  if (query.q) qs.set('q', query.q)
  const q = qs.toString()
  return api.get<{ items: EvalSet[] }>(`/eval-sets${q ? '?' + q : ''}`)
}

export function getEvalSet(id: number): Promise<EvalSet> {
  return api.get<EvalSet>(`/eval-sets/${id}`)
}

export function createEvalSet(payload: EvalSetInput): Promise<EvalSet> {
  return api.post<EvalSet>('/eval-sets', payload)
}

export function updateEvalSet(id: number, payload: Partial<EvalSetInput>): Promise<EvalSet> {
  return api.put<EvalSet>(`/eval-sets/${id}`, payload)
}

export function deleteEvalSet(id: number): Promise<{ ok: boolean; id: number }> {
  return api.del<{ ok: boolean; id: number }>(`/eval-sets/${id}`)
}

export function listBenchmarks(evalSetId?: number): Promise<{ items: Benchmark[] }> {
  const qs = new URLSearchParams()
  if (evalSetId !== undefined) qs.set('eval_set_id', String(evalSetId))
  const q = qs.toString()
  return api.get<{ items: Benchmark[] }>(`/benchmarks${q ? '?' + q : ''}`)
}

export function createBenchmark(payload: BenchmarkInput): Promise<Benchmark> {
  return api.post<Benchmark>('/benchmarks', payload)
}

export function updateBenchmark(id: number, payload: Partial<BenchmarkInput>): Promise<Benchmark> {
  return api.put<Benchmark>(`/benchmarks/${id}`, payload)
}

export function deleteBenchmark(id: number): Promise<{ ok: boolean; id: number }> {
  return api.del<{ ok: boolean; id: number }>(`/benchmarks/${id}`)
}

/** 并排对比多个实验（顺序与 ids 一致，最多 8 个） */
export function compareExperiments(ids: number[]): Promise<{ items: ExperimentDTO[] }> {
  const q = new URLSearchParams()
  q.set('ids', ids.join(','))
  return api.get<{ items: ExperimentDTO[] }>(`/experiments/compare?${q.toString()}`)
}

/** 实时 GPU 利用率与显存占用（单个训练环境，后端缓存 10 秒） */
export function getTrainingEnvGpu(envId: number): Promise<EnvGpuUsage> {
  return api.get<EnvGpuUsage>(`/training-envs/${envId}/gpu`)
}

export function createTrainingEnv(payload: TrainingEnvInput): Promise<TrainingEnv> {
  return api.post<TrainingEnv>('/training-envs', payload)
}

export function updateTrainingEnv(id: number, payload: TrainingEnvInput): Promise<TrainingEnv> {
  return api.put<TrainingEnv>(`/training-envs/${id}`, payload)
}

export function deleteTrainingEnv(id: number): Promise<{ ok: boolean }> {
  return api.del<{ ok: boolean }>(`/training-envs/${id}`)
}

export function testTrainingEnv(id: number): Promise<TrainingEnvTestResult> {
  return api.post<TrainingEnvTestResult>(`/training-envs/${id}/test`, {})
}

export function checkEnvOverlay(id: number): Promise<TrainingEnvOverlayResult> {
  return api.post<TrainingEnvOverlayResult>(`/training-envs/${id}/overlay/check`, {})
}

/** sudo 密码只在本次请求内使用，后端不保存；root / 免密 sudo 时可省略 */
export function installEnvOverlay(id: number, password?: string): Promise<TrainingEnvOverlayInstallResult> {
  return api.post<TrainingEnvOverlayInstallResult>(`/training-envs/${id}/overlay/install`, {
    sudo_password: password || null,
  })
}

export function bindProjectEnv(projectId: number, envId: number | null): Promise<{ ok: boolean; env_id: number | null }> {
  return api.put<{ ok: boolean; env_id: number | null }>(`/projects/${projectId}/training-env`, { env_id: envId })
}

/** 绑定 / 解除项目独立测试环境；envId 为 null 表示与训练环境相同 */
export function bindProjectTestEnv(projectId: number, envId: number | null): Promise<{ ok: boolean; test_env_id: number | null }> {
  return api.put<{ ok: boolean; test_env_id: number | null }>(`/projects/${projectId}/test-env`, { env_id: envId })
}

/** 绑定 / 解绑项目繁衍环境（可多选；envIds 为空表示解绑全部） */
export function bindProjectBreedEnvs(projectId: number, envIds: number[]): Promise<{ ok: boolean; breed_env_ids: number[] }> {
  return api.put<{ ok: boolean; breed_env_ids: number[] }>(`/projects/${projectId}/breeding-envs`, { env_ids: envIds })
}

/** 草稿阶段绑定 / 解绑繁衍环境（可多选）；返回与 GET 草稿一致的完整 DTO */
export function bindDraftBreedEnvs(draftId: number, envIds: number[]): Promise<Record<string, any>> {
  return api.put<Record<string, any>>(`/projects/chat-drafts/${draftId}/breeding-envs`, { env_ids: envIds })
}

/** 绑定 / 解绑项目通用环境（可多选；envIds 为空表示解绑全部） */
export function bindProjectGeneralEnvs(projectId: number, envIds: number[]): Promise<{ ok: boolean; general_env_ids: number[] }> {
  return api.put<{ ok: boolean; general_env_ids: number[] }>(`/projects/${projectId}/general-envs`, { env_ids: envIds })
}

/** 草稿阶段绑定 / 解绑通用环境（可多选）；返回与 GET 草稿一致的完整 DTO */
export function bindDraftGeneralEnvs(draftId: number, envIds: number[]): Promise<Record<string, any>> {
  return api.put<Record<string, any>>(`/projects/chat-drafts/${draftId}/general-envs`, { env_ids: envIds })
}

/** 校验项目当前配置版本的独立测试集路径在测试环境（或回退的训练环境）中是否存在 */
export function checkProjectTests(projectId: number): Promise<ProjectTestsCheck> {
  return api.post<ProjectTestsCheck>(`/projects/${projectId}/tests/check`, {})
}

/** 校验项目训练契约（参考工程脚本与逐 epoch checkpoint），返回逐项结果并落库（仅项目属主） */
export function validateProjectContract(projectId: number): Promise<ProjectContract> {
  return api.post<ProjectContract>(`/projects/${projectId}/contract/validate`, {})
}

/** 校验草稿（项目创建 / 编辑页）训练契约，返回逐项结果并落库到草稿 */
export function validateDraftContract(draftId: number): Promise<ProjectContract> {
  return api.post<ProjectContract>(`/projects/chat-drafts/${draftId}/contract/validate`, {})
}

/**
 * 删除项目的独立测试集（按名称匹配）。
 * 成功返回更新后的项目 DTO；目标仍引用该测试集时后端返回 409（detail 为中文说明），不存在返回 404。
 */
export function deleteProjectTest(projectId: number, name: string): Promise<Project> {
  return request<Project>('DELETE', `/projects/${projectId}/tests`, { name })
}
