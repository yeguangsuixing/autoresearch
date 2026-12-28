import { defineStore } from 'pinia'
import { computed, ref } from 'vue'

export const useUiStore = defineStore('ui', () => {
  const settingsOpen = ref(false)
  // 持久化当前设置页签（'config' | 'purposes' | 'routing' | 'prompts' | 'mcp' | 'usage'），刷新后恢复
  type SettingsTab = 'config' | 'purposes' | 'routing' | 'prompts' | 'mcp' | 'usage'
  const savedTab = typeof localStorage !== 'undefined' ? localStorage.getItem('orbit_settings_tab') : null
  const settingsTab = ref<SettingsTab>(
    savedTab === 'mcp' || savedTab === 'prompts' || savedTab === 'purposes' || savedTab === 'routing' || savedTab === 'usage'
      ? savedTab
      : 'config',
  )
  const sseConnected = ref(false)
  const lastGoalId = ref<number | null>(null)
  const settingsVersion = ref(0)
  /** 各对话路由正在生成中的数量：key → 0/1（如 draft:3、goal:7、director:2、chat:3）；桌面端据此阻止系统睡眠并显示托盘状态 */
  const runningChats = ref<Record<string, number>>({})
  const runningTotal = computed(() => Object.values(runningChats.value).reduce((sum, n) => sum + (n > 0 ? 1 : 0), 0))

  function openSettings(tab: SettingsTab = 'config') {
    settingsTab.value = tab
    try { localStorage.setItem('orbit_settings_tab', tab) } catch { /* ignore */ }
    settingsOpen.value = true
  }
  function closeSettings() {
    settingsOpen.value = false
  }
  function markSettingsSaved() {
    settingsVersion.value++
  }
  function setRunningChat(key: string, running: boolean) {
    if (!key) return
    const next = { ...runningChats.value }
    if (running) next[key] = 1
    else delete next[key]
    runningChats.value = next
  }

  return {
    settingsOpen, settingsTab, sseConnected, lastGoalId, settingsVersion, runningChats, runningTotal,
    openSettings, closeSettings, markSettingsSaved, setRunningChat,
  }
})
