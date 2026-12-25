import { defineStore } from 'pinia'
import { ref } from 'vue'

export const useUiStore = defineStore('ui', () => {
  const settingsOpen = ref(false)
  // 持久化当前设置页签（'config' | 'prompts' | 'mcp'），刷新后恢复
  const settingsTab = ref<'config' | 'prompts' | 'mcp'>(
    typeof localStorage !== 'undefined' && localStorage.getItem('orbit_settings_tab') === 'mcp' ? 'mcp' : 'config',
  )
  const sseConnected = ref(false)
  const lastGoalId = ref<number | null>(null)
  const settingsVersion = ref(0)

  function openSettings(tab: 'config' | 'prompts' | 'mcp' = 'config') {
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

  return { settingsOpen, settingsTab, sseConnected, lastGoalId, settingsVersion, openSettings, closeSettings, markSettingsSaved }
})
