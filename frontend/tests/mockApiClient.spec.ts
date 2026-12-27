import { describe, expect, it, vi } from 'vitest'
import { apiClientMock, MockApiError } from './helpers/mockApiClient'
import * as actualApiClient from '../src/api/client'

/**
 * `src/api/client.ts`（= core + endpoints/*）的全部**运行时**导出名。
 * 接口 / 类型别名在运行时不存在，不在此列。
 * 给 api/client 新增运行时导出时，把它加到本列表并同步 helpers/mockApiClient.ts；
 * 下面第一个用例会双向校验两边都不缺、不多。
 */
const API_CLIENT_RUNTIME_EXPORTS = [
  // core.ts
  'ApiError',
  'api',
  'apiErrorDetail',
  'connectEvents',
  'getApiBase',
  'getToken',
  'request',
  'setToken',
  'streamGet',
  'streamRequest',
  // endpoints/platform.ts
  'bindDraftBreedEnvs',
  'bindProjectBreedEnvs',
  'bindProjectEnv',
  'bindProjectTestEnv',
  'checkEnvOverlay',
  'checkProjectTests',
  'compareExperiments',
  'createBenchmark',
  'createEvalSet',
  'createTrainingEnv',
  'deleteBenchmark',
  'deleteEvalSet',
  'deleteProjectTest',
  'deleteTrainingEnv',
  'getEvalSet',
  'getTrainingEnvGpu',
  'installEnvOverlay',
  'listBenchmarks',
  'listEvalSets',
  'listTrainingEnvs',
  'testTrainingEnv',
  'updateBenchmark',
  'updateEvalSet',
  'updateTrainingEnv',
  'validateDraftContract',
  'validateProjectContract',
  // endpoints/chat.ts
  'cancelCoordinatorQueuedMessage',
  'cancelDirectorQueuedMessage',
  'cancelDraftQueuedMessage',
  'cancelExperimentAgentMessage',
  'compactCoordinator',
  'compactDirector',
  'concludeGoalHypothesis',
  'createCoordinatorSession',
  'deleteCoordinatorSession',
  'exportCoordinatorChat',
  'exportDirectorChat',
  'exportDraftChat',
  'exportExperimentAgent',
  'exportExperimentReport',
  'exportSubagent',
  'getCoordinatorLlmRequests',
  'getCoordinatorSummary',
  'getDirectorLlmRequests',
  'getDirectorSummary',
  'getDraftLlmRequests',
  'getExperimentAgentLlmRequests',
  'getGoalHypotheses',
  'getSubagent',
  'getSubagentEvents',
  'getSubagentLlmRequests',
  'interveneGoal',
  'listCoordinatorSessions',
  'listPendingQuestions',
  'listSubagents',
  'releaseUploadBlobUrl',
  'releaseUploadBlobUrls',
  'renameCoordinatorSession',
  'requestExperimentAgentCompact',
  'resolveUploadBlobUrl',
  'steerCoordinatorMessage',
  'steerExperimentAgentMessage',
  'stopDirectorChat',
  'stopDraftChat',
  'stopExperimentAgent',
  'stopSubagent',
  'updateSubagentSettings',
  'uploadChatFile',
  // endpoints/tools.ts
  'createIntranetSite',
  'createMcpServer',
  'deleteIntranetSite',
  'deleteMcpServer',
  'deleteOpsSearchConfig',
  'getOpsSearchConfig',
  'getWebTools',
  'listIntranetSites',
  'listMcpServers',
  'probeIntranetSite',
  'probeMcpServer',
  'testIntranetSite',
  'testMcpServer',
  'testOpsSearchConfig',
  'updateIntranetSite',
  'updateMcpServer',
  'updateOpsSearchConfig',
  // endpoints/ops.ts
  'getMeUsage',
  'getOpsGpuHours',
  'getOpsGpuLive',
  'getOpsUsage',
  'listOpsIntranetSites',
]

describe('helpers/mockApiClient', () => {
  it('apiClientMock() 的导出集合与 src/api/client 的真实运行时导出一致（不多不少）', () => {
    const actualKeys = Object.keys(actualApiClient).sort()
    const mockKeys = Object.keys(apiClientMock()).sort()
    expect(actualKeys).toEqual([...API_CLIENT_RUNTIME_EXPORTS].sort())
    expect(mockKeys).toEqual(actualKeys)
  })

  it('所有导出函数默认都是可调用的 vi.fn()，api 对象每个方法独立', () => {
    const mock = apiClientMock()
    for (const key of API_CLIENT_RUNTIME_EXPORTS) {
      if (key === 'ApiError' || key === 'api') continue
      expect(typeof mock[key], key).toBe('function')
      expect(vi.isMockFunction(mock[key]), key).toBe(true)
    }
    expect(Object.keys(mock.api).sort()).toEqual(['del', 'get', 'patch', 'post', 'put'])
    for (const m of ['get', 'post', 'put', 'patch', 'del'] as const) {
      expect(vi.isMockFunction(mock.api[m]), m).toBe(true)
    }
    // 不同实例之间不共享 spy
    expect(apiClientMock().api.get).not.toBe(mock.api.get)
  })

  it('默认值：getToken / getApiBase 返回空串，connectEvents 返回可调用的取消函数，ApiError 可用 instanceof', () => {
    const mock = apiClientMock()
    expect(mock.getToken()).toBe('')
    expect(mock.getApiBase()).toBe('')
    const off = mock.connectEvents('tok', vi.fn())
    expect(typeof off).toBe('function')
    expect(() => off()).not.toThrow()

    const err = new mock.ApiError(409, '冲突')
    expect(err).toBeInstanceOf(Error)
    expect(err).toBeInstanceOf(MockApiError)
    expect(err.status).toBe(409)
    expect(err.detail).toBe('冲突')
    expect(err.message).toBe('冲突')
    const objErr = new mock.ApiError(422, { detail: 'x' })
    expect(objErr.message).toBe(JSON.stringify({ detail: 'x' }))
  })

  it('overrides 覆盖指定导出，其余导出仍由工厂补齐', () => {
    const getToken = vi.fn(() => 'tok')
    const getGoalHypotheses = vi.fn().mockResolvedValue({ hypotheses: [], counts: {} })
    const mock = apiClientMock({ getToken, getGoalHypotheses })
    expect(mock.getToken).toBe(getToken)
    expect(mock.getGoalHypotheses).toBe(getGoalHypotheses)
    // 未在 overrides 中列出的导出仍存在且为 vi.fn()
    expect(vi.isMockFunction(mock.listTrainingEnvs)).toBe(true)
    expect(vi.isMockFunction(mock.api.post)).toBe(true)
  })
})
