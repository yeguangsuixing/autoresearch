import { getCurrentScope, onScopeDispose } from 'vue'

/** App.vue 广播平台事件的全局事件名（`window` 上的 CustomEvent，detail 为事件对象） */
export const ORBIT_EVENT_NAME = 'orbit:event'

export type OrbitEventHandler = (detail: any, event: Event) => void

/**
 * 订阅 window 上的全局 `orbit:event` 事件。
 * 在组件 / effectScope 内调用时，作用域销毁（组件卸载）会自动 removeEventListener；
 * 返回值可手动取消订阅（重复调用安全）。
 */
export function useOrbitEvent(handler: OrbitEventHandler): () => void {
  if (typeof window === 'undefined') return () => {}
  const listener = (event: Event) => {
    handler((event as CustomEvent).detail, event)
  }
  window.addEventListener(ORBIT_EVENT_NAME, listener)
  let off = false
  const unsubscribe = () => {
    if (off) return
    off = true
    window.removeEventListener(ORBIT_EVENT_NAME, listener)
  }
  if (getCurrentScope()) onScopeDispose(unsubscribe)
  return unsubscribe
}
