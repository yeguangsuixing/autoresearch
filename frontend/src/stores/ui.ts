import { defineStore } from 'pinia'
import { ref } from 'vue'

export const useUiStore = defineStore('ui', () => {
  const settingsOpen = ref(false)
  const settingsTab = ref<'config' | 'prompts'>('config')
  const sseConnected = ref(false)
  const lastGoalId = ref<number | null>(null)
  const settingsVersion = ref(0)

  function openSettings(tab: 'config' | 'prompts' = 'config') {
    settingsTab.value = tab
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
