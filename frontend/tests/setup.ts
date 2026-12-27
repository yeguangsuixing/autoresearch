/**
 * Vitest 全局 setup（在 `vitest.config.ts` 的 `setupFiles` 中注册）。
 *
 * 只做 jsdom 缺失能力的兜底：
 * - `Element.prototype.scrollIntoView`：jsdom 未实现，多个 spec 的 beforeEach 里各自手工赋值；
 *   这里只在它不存在时补一个空的 `vi.fn()`，**不覆盖**测试自己设置的实现（例如需要记录滚动目标/参数的 spy）。
 * - `ResizeObserver`：jsdom 未实现，依赖图表/自适应布局的组件初始化时可能用到；同样只在缺失时补。
 *
 * 刻意不在这里 mock `element-plus` 的 ElMessage / ElMessageBox 或 `vue-router`：
 * 它们需要按 spec 自定义返回并在 spec 中断言调用参数，统一 mock 会破坏这些断言；
 * 这些 mock 由各 spec 自行声明（ElMessage 的重复 mock 已收敛到 `tests/helpers/elementPlusMessageMock.ts`）。
 */
import { vi } from 'vitest'

if (typeof Element !== 'undefined' && typeof Element.prototype.scrollIntoView !== 'function') {
  ;(Element.prototype as any).scrollIntoView = vi.fn()
}

if (typeof globalThis.ResizeObserver === 'undefined') {
  class ResizeObserverStub implements ResizeObserver {
    observe() {}
    unobserve() {}
    disconnect() {}
  }
  ;(globalThis as any).ResizeObserver = ResizeObserverStub
}
