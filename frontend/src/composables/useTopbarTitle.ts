import { readonly, ref } from 'vue'

/**
 * 顶部导航栏「滚动后置顶标题」共享状态。
 * 视图（如目标详情页）在页内标题滚出视口后写入标题文本，滚回顶部或离开页面时清空；
 * App.vue 的 .topbar 读取并展示（空字符串表示恢复显示路由默认标题）。
 */
const stickyTitle = ref('')

export function setTopbarStickyTitle(text: string | null | undefined): void {
  const next = String(text ?? '').trim()
  if (stickyTitle.value !== next) stickyTitle.value = next
}

export function clearTopbarStickyTitle(): void {
  if (stickyTitle.value) stickyTitle.value = ''
}

export function useTopbarTitle() {
  return {
    stickyTitle: readonly(stickyTitle),
    setTopbarStickyTitle,
    clearTopbarStickyTitle,
  }
}
