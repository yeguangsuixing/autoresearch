<template>
  <el-dialog v-model="visible" title="个人 Agent 设置" width="min(760px, 96vw)" destroy-on-close>
    <div class="row" style="margin-bottom: 10px">
      <button :class="{ on: tab === 'config' }" data-testid="settings-tab-config" @click="tab = 'config'">Agent 配置</button>
      <button :class="{ on: tab === 'prompts' }" data-testid="settings-tab-prompts" @click="tab = 'prompts'">场景 Prompt</button>
      <small class="muted">仅本次登录账号有效；API Key 加密保存、脱敏返回，离线演示请勿填真实凭据。</small>
    </div>

    <div v-if="tab === 'config'">
      <div v-if="loading" class="empty">加载中…</div>
      <form v-else autocomplete="off" @submit.prevent="saveConfig">
        <label>
          API 端点 · OpenAI 兼容 Base URL
          <input id="endpoint" v-model.trim="form.base_url" type="url" required placeholder="https://api.example.invalid/v1" />
        </label>
        <label>
          模型名称
          <input id="model" v-model.trim="form.model" required placeholder="orbit-demo" />
        </label>
        <label>
          API Key <em v-if="settings.data?.has_api_key" class="tag run">已保存 {{ settings.data?.api_key_masked }}</em>
          <input id="token" v-model="form.api_key" type="password" :placeholder="settings.data?.has_api_key ? '留空表示保持现有密钥' : '首次配置必填，演示可点下方按钮'" autocomplete="new-password" />
        </label>
        <label>
          公共 System Prompt
          <textarea id="instruction" v-model="form.system_prompt" rows="4" required></textarea>
        </label>
        <div class="between">
          <div class="row">
            <button type="button" data-testid="demo-config" @click="fillDemo">使用演示配置</button>
            <button type="button" @click="tab = 'prompts'">编辑场景 Prompt</button>
          </div>
          <button type="submit" class="primary" data-testid="save-agent" :disabled="saving">{{ saving ? '保存中…' : '保存配置' }}</button>
        </div>
        <p v-if="error" class="error-text" role="alert" data-testid="settings-error">{{ error }}</p>
      </form>
    </div>

    <div v-else>
      <section class="card" style="background: #f4f7ff">
        <h3>场景 Prompt</h3>
        <small class="muted">公共规则 + 当前场景 + 任务上下文。保存场景模板无需先配置 API。</small>
        <div class="row" style="margin: 10px 0">
          <select v-model.number="selectedRole" data-testid="role-select" style="flex: 1; min-width: 200px">
            <option v-for="(r, i) in roles" :key="i" :value="i">{{ r }}</option>
          </select>
        </div>
        <textarea v-model="templates[selectedRole]" rows="7" data-testid="role-template" @input="notice = '有未保存的修改'"></textarea>
        <div class="between" style="margin-top: 8px">
          <div class="row">
            <button type="button" data-testid="reset-role" @click="resetRole">恢复当前默认</button>
            <button type="button" data-testid="preview-role" @click="doPreview">预览拼装</button>
          </div>
          <button type="button" class="primary" data-testid="save-role" @click="saveTemplate">保存场景模板</button>
        </div>
        <small data-testid="role-notice">{{ notice }}</small>
        <details v-if="previewText" open style="margin-top: 10px">
          <summary>查看拼装预览</summary>
          <pre class="plain" data-testid="role-preview">{{ previewText }}</pre>
        </details>
      </section>
      <div class="between">
        <small>四套模板分别用于：新建项目、修改项目、新建目标、协调者派发实验。</small>
        <button type="button" @click="tab = 'config'">返回 Agent 配置</button>
      </div>
    </div>
  </el-dialog>
</template>

<script setup lang="ts">
import { reactive, ref, watch } from 'vue'
import { ElMessage } from 'element-plus/es/components/message/index'
import { useSettingsStore } from '../stores/settings'
import { useUiStore } from '../stores/ui'
import { errText } from '../utils/format'

const visible = defineModel<boolean>({ default: false })
const emit = defineEmits<{ (e: 'saved'): void }>()
const settings = useSettingsStore()
const ui = useUiStore()

const tab = ref<'config' | 'prompts'>('config')
const loading = ref(false)
const saving = ref(false)
const error = ref('')
const form = reactive({ base_url: '', model: '', api_key: '', system_prompt: '' })
const roles = ref<string[]>([])
const templates = ref<string[]>(['', '', '', ''])
const defaults = ref<string[]>(['', '', '', ''])
const selectedRole = ref(0)
const previewText = ref('')
const notice = ref('')

watch(visible, async (open) => {
  if (!open) return
  tab.value = ui.settingsTab
  error.value = ''
  notice.value = ''
  previewText.value = ''
  loading.value = true
  try {
    const data = await settings.load(true)
    if (data) apply(data)
  } catch (e) {
    error.value = errText(e)
  } finally {
    loading.value = false
  }
})

function apply(data: any) {
  form.base_url = data.base_url || ''
  form.model = data.model || ''
  form.api_key = ''
  form.system_prompt = data.system_prompt || data.shared_rule || ''
  roles.value = data.roles || []
  templates.value = [...(data.templates || ['', '', '', ''])]
  defaults.value = [...(data.defaults || ['', '', '', ''])]
}

function fillDemo() {
  form.base_url = 'https://api.example.invalid/v1'
  form.model = 'orbit-demo'
  form.api_key = 'demo-only'
  if (!form.system_prompt) form.system_prompt = '你是研究助手。记录每次实验的指标与经验，明确区分实测结果和假设。'
}

async function saveConfig() {
  error.value = ''
  if (!form.base_url || !form.model || !form.system_prompt) {
    error.value = '请填写 API 端点、模型名称与公共 System Prompt。'
    return
  }
  if (!settings.data?.has_api_key && !form.api_key) {
    error.value = '首次配置需要填写 API Key（可点击“使用演示配置”）。'
    return
  }
  saving.value = true
  try {
    await settings.saveConfig({
      base_url: form.base_url,
      model: form.model,
      api_key: form.api_key || undefined,
      system_prompt: form.system_prompt,
    })
    ui.markSettingsSaved()
    ElMessage.success('Agent 配置已保存')
    emit('saved')
    visible.value = false
  } catch (e) {
    error.value = errText(e)
  } finally {
    saving.value = false
  }
}

async function saveTemplate() {
  if (!templates.value[selectedRole.value]?.trim()) {
    notice.value = '场景模板不能为空'
    return
  }
  try {
    const res = await settings.saveTemplate(selectedRole.value, templates.value[selectedRole.value])
    templates.value = [...res.templates]
    notice.value = '已保存当前场景模板'
    ElMessage.success('场景模板已保存')
  } catch (e) {
    notice.value = errText(e)
  }
}

async function resetRole() {
  try {
    const res = await settings.resetRole(selectedRole.value)
    templates.value = [...res.templates]
    defaults.value = [...res.defaults]
    notice.value = '已恢复当前场景默认模板'
  } catch (e) {
    notice.value = errText(e)
  }
}

async function doPreview() {
  try {
    const res = await settings.preview(selectedRole.value, templates.value[selectedRole.value], form.system_prompt)
    previewText.value = res.preview
  } catch (e) {
    notice.value = errText(e)
  }
}
</script>

<style scoped>
.error-text { color: #b0322c; margin-top: 8px; }
</style>
