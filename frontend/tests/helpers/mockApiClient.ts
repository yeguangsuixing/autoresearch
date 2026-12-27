/**
 * 统一的 `../src/api/client` mock 工厂。
 *
 * 用法（在每个 spec 的文件顶层；`vi.mock` 会被 hoist 到文件顶部，工厂内只调用本模块的工厂函数）：
 *
 *   // 无特殊预设
 *   vi.mock('../src/api/client', async () => (await import('./helpers/mockApiClient')).apiClientMock())
 *
 *   // 有特殊预设（预置返回值 / 自定义实现）时用 overrides 覆盖默认值
 *   vi.mock('../src/api/client', async () =>
 *     (await import('./helpers/mockApiClient')).apiClientMock({
 *       getToken: vi.fn(() => 'tok'),
 *     }),
 *   )
 *
 * 为什么需要它：`src/api/client.ts` 只是对 `./core` 与 `./endpoints/*` 的 `export *` 重导出，
 * 原来各 spec 只手写自己用到的几个导出，重构时组件/组合式函数一旦多导入一个导出就会得到
 * `undefined` 并在运行时炸掉。本工厂返回 **与源码导出集合一一对应** 的对象：
 * 每个导出函数都是 `vi.fn()`，`api.get/post/put/patch/del` 每个方法也都是独立的 `vi.fn()`，
 * 因此未在 spec 中显式列出的导出也是可调用的 spy，而不是 `undefined`。
 *
 * 与源码导出的同步由 `tests/mockApiClient.spec.ts` 守护：它对比 `../src/api/client`
 * 的运行时导出与本工厂返回对象的 key 集合，任何一侧多出/缺少导出都会让该 spec 失败。
 * 给 `api/client` 新增导出时，同时在该 spec 的 `API_CLIENT_RUNTIME_EXPORTS` 列表里加上名字
 * （接口等纯类型导出不参与运行时 mock）。
 */
import { vi } from 'vitest'

type ApiClientRuntime = typeof import('../../src/api/client')
type ApiClientOverrides = Partial<Record<keyof ApiClientRuntime, unknown>> & Record<string, unknown>

/** `api` 对象上的请求方法：每个方法都是独立的 `vi.fn()` */
export interface ApiMethodsMock {
  get: ReturnType<typeof vi.fn>
  post: ReturnType<typeof vi.fn>
  put: ReturnType<typeof vi.fn>
  patch: ReturnType<typeof vi.fn>
  del: ReturnType<typeof vi.fn>
}

/** 与 `src/api/core.ts` 中 `ApiError` 同形的类（供 `instanceof` / `status` / `detail` 使用） */
export class MockApiError extends Error {
  status: number
  detail: any
  constructor(status: number, detail: any) {
    super(typeof detail === 'string' ? detail : JSON.stringify(detail))
    this.status = status
    this.detail = detail
  }
}

/**
 * 构造一棵新的 API 客户端 mock 对象（每次调用返回全新实例，不跨 spec 共享状态）。
 *
 * - 所有导出函数 → `vi.fn()`
 * - `api` → `{ get, post, put, patch, del }`，每个都是独立的 `vi.fn()`
 * - `getToken` → 默认 `vi.fn(() => '')`
 * - `getApiBase` → 默认 `vi.fn(() => '')`
 * - `connectEvents` → 默认 `vi.fn(() => () => {})`（返回可安全调用的取消订阅函数）
 * - `ApiError` → `MockApiError`（继承 `Error`，带 `status` / `detail`）
 * - `overrides` 中的条目会覆盖默认值；其余未列出的导出仍由默认值补齐
 */
export function apiClientMock(overrides: ApiClientOverrides = {}): Record<string, any> {
  const api: ApiMethodsMock = {
    get: vi.fn(),
    post: vi.fn(),
    put: vi.fn(),
    patch: vi.fn(),
    del: vi.fn(),
  }

  // 与 src/api/client.ts（= ./core + ./endpoints/* 的 export *）的运行时导出逐一对应。
  // 新增导出请同时更新 tests/mockApiClient.spec.ts 的 API_CLIENT_RUNTIME_EXPORTS。
  const base: Record<string, any> = {
    // ---- core.ts ----
    getApiBase: vi.fn(() => ''),
    getToken: vi.fn(() => ''),
    setToken: vi.fn(),
    ApiError: MockApiError,
    request: vi.fn(),
    api,
    streamRequest: vi.fn(),
    streamGet: vi.fn(),
    apiErrorDetail: vi.fn(),
    connectEvents: vi.fn(() => () => {}),
    // ---- endpoints/platform.ts ----
    listTrainingEnvs: vi.fn(),
    listEvalSets: vi.fn(),
    getEvalSet: vi.fn(),
    createEvalSet: vi.fn(),
    updateEvalSet: vi.fn(),
    deleteEvalSet: vi.fn(),
    listBenchmarks: vi.fn(),
    createBenchmark: vi.fn(),
    updateBenchmark: vi.fn(),
    deleteBenchmark: vi.fn(),
    compareExperiments: vi.fn(),
    getTrainingEnvGpu: vi.fn(),
    createTrainingEnv: vi.fn(),
    updateTrainingEnv: vi.fn(),
    deleteTrainingEnv: vi.fn(),
    testTrainingEnv: vi.fn(),
    checkEnvOverlay: vi.fn(),
    installEnvOverlay: vi.fn(),
    bindProjectEnv: vi.fn(),
    bindProjectTestEnv: vi.fn(),
    bindProjectBreedEnvs: vi.fn(),
    bindDraftBreedEnvs: vi.fn(),
    checkProjectTests: vi.fn(),
    validateProjectContract: vi.fn(),
    validateDraftContract: vi.fn(),
    deleteProjectTest: vi.fn(),
    // ---- endpoints/chat.ts ----
    compactCoordinator: vi.fn(),
    compactDirector: vi.fn(),
    stopDraftChat: vi.fn(),
    stopDirectorChat: vi.fn(),
    stopExperimentAgent: vi.fn(),
    cancelDraftQueuedMessage: vi.fn(),
    cancelDirectorQueuedMessage: vi.fn(),
    cancelCoordinatorQueuedMessage: vi.fn(),
    steerCoordinatorMessage: vi.fn(),
    uploadChatFile: vi.fn(),
    resolveUploadBlobUrl: vi.fn(),
    releaseUploadBlobUrl: vi.fn(),
    releaseUploadBlobUrls: vi.fn(),
    interveneGoal: vi.fn(),
    getGoalHypotheses: vi.fn(),
    concludeGoalHypothesis: vi.fn(),
    listCoordinatorSessions: vi.fn(),
    createCoordinatorSession: vi.fn(),
    renameCoordinatorSession: vi.fn(),
    deleteCoordinatorSession: vi.fn(),
    exportCoordinatorChat: vi.fn(),
    exportDirectorChat: vi.fn(),
    getCoordinatorSummary: vi.fn(),
    getDirectorSummary: vi.fn(),
    getCoordinatorLlmRequests: vi.fn(),
    getDirectorLlmRequests: vi.fn(),
    getExperimentAgentLlmRequests: vi.fn(),
    getDraftLlmRequests: vi.fn(),
    exportExperimentAgent: vi.fn(),
    exportExperimentReport: vi.fn(),
    exportDraftChat: vi.fn(),
    steerExperimentAgentMessage: vi.fn(),
    cancelExperimentAgentMessage: vi.fn(),
    requestExperimentAgentCompact: vi.fn(),
    listPendingQuestions: vi.fn(),
    listSubagents: vi.fn(),
    getSubagent: vi.fn(),
    getSubagentEvents: vi.fn(),
    stopSubagent: vi.fn(),
    exportSubagent: vi.fn(),
    getSubagentLlmRequests: vi.fn(),
    updateSubagentSettings: vi.fn(),
    // ---- endpoints/tools.ts ----
    listMcpServers: vi.fn(),
    createMcpServer: vi.fn(),
    updateMcpServer: vi.fn(),
    deleteMcpServer: vi.fn(),
    testMcpServer: vi.fn(),
    probeMcpServer: vi.fn(),
    listIntranetSites: vi.fn(),
    createIntranetSite: vi.fn(),
    updateIntranetSite: vi.fn(),
    deleteIntranetSite: vi.fn(),
    testIntranetSite: vi.fn(),
    probeIntranetSite: vi.fn(),
    getWebTools: vi.fn(),
    getOpsSearchConfig: vi.fn(),
    updateOpsSearchConfig: vi.fn(),
    deleteOpsSearchConfig: vi.fn(),
    testOpsSearchConfig: vi.fn(),
    // ---- endpoints/ops.ts ----
    getOpsUsage: vi.fn(),
    getOpsGpuLive: vi.fn(),
    getOpsGpuHours: vi.fn(),
    getMeUsage: vi.fn(),
    listOpsIntranetSites: vi.fn(),
  }

  for (const [key, value] of Object.entries(overrides)) {
    if (value !== undefined) base[key] = value
  }
  return base
}

export default apiClientMock
