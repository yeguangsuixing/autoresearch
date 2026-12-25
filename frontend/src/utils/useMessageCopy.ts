import { onBeforeUnmount, ref } from 'vue'
import { COPY_FEEDBACK_MS, copyText } from './clipboard'

/**
 * 整条消息复制的共享状态：「已复制 / 复制失败」短暂展示后恢复，
 * 定时器在组件卸载时清理，避免更新已卸载组件。
 */
export function useMessageCopy(resetMs = COPY_FEEDBACK_MS) {
  const copiedKey = ref('')
  const failedKey = ref('')
  let timer: number | undefined

  function clearTimer() {
    if (timer !== undefined) {
      window.clearTimeout(timer)
      timer = undefined
    }
  }

  async function copyMessage(key: string, text: string): Promise<boolean> {
    const value = String(text ?? '')
    if (!value.trim()) return false
    const ok = await copyText(value)
    clearTimer()
    copiedKey.value = ok ? key : ''
    failedKey.value = ok ? '' : key
    timer = window.setTimeout(() => {
      copiedKey.value = ''
      failedKey.value = ''
      timer = undefined
    }, resetMs)
    return ok
  }

  function copyLabel(key: string, idleText = '复制'): string {
    if (copiedKey.value === key) return '已复制'
    if (failedKey.value === key) return '复制失败'
    return idleText
  }

  onBeforeUnmount(clearTimer)

  return { copiedKey, failedKey, copyMessage, copyLabel }
}
