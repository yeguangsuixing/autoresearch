/**
 * 统一的 `element-plus/es/components/message/index` mock 工厂。
 *
 * 用法（spec 顶层；`vi.mock` 会被 hoist）：
 *
 *   vi.mock('element-plus/es/components/message/index', async () =>
 *     (await import('./helpers/elementPlusMessageMock')).elementPlusMessageMock(),
 *   )
 *
 * 返回与真实模块同形的 `ElMessage`（可调用，且带 success / error / warning / info / close / closeAll
 * 六个 `vi.fn()`）与 `default` 别名。每个 spec 的 mock 模块实例各自持有独立 spy，
 * 需要断言调用参数时直接 `vi.mocked(ElMessage.error)`（spec 从同一模块路径导入的 ElMessage 即该实例）。
 */
import { vi } from 'vitest'

export function elementPlusMessageMock() {
  const ElMessage = Object.assign(vi.fn(), {
    success: vi.fn(),
    error: vi.fn(),
    warning: vi.fn(),
    info: vi.fn(),
    close: vi.fn(),
    closeAll: vi.fn(),
  })
  return { ElMessage, default: ElMessage }
}

export default elementPlusMessageMock
