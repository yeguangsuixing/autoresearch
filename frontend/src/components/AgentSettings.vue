<template>
  <el-dialog v-model="visible" title="个人 Agent 设置" width="min(760px, 96vw)" destroy-on-close>
    <div class="row" style="margin-bottom: 10px">
      <button :class="{ on: tab === 'config' }" data-testid="settings-tab-config" @click="tab = 'config'">Agent 配置</button>
      <button :class="{ on: tab === 'prompts' }" data-testid="settings-tab-prompts" @click="tab = 'prompts'">场景 Prompt</button>
      <small class="muted">仅本次登录账号有效；API Key 加密保存、脱敏返回，不会回显。推荐官方 API 或正规聚合平台（如硅基流动、OpenRouter），不要使用来源不明的转售 Key。</small>
    </div>

    <div v-if="tab === 'config'">
      <div v-if="loading" class="empty">加载中…</div>
      <form v-else autocomplete="off" novalidate @submit.prevent="saveConfig">
        <label>
          服务商预设（OpenAI 兼容）
          <select v-model="presetId" data-testid="provider-preset" @change="applyPreset">
            <option value="custom">自定义 / 其他 OpenAI 兼容服务</option>
            <option v-for="p in presets" :key="p.id" :value="p.id">{{ p.name }}</option>
          </select>
        </label>
        <small v-if="currentPreset" class="muted" data-testid="preset-note">
          {{ currentPreset.note }}<template v-if="currentPreset.models.length"> 模型示例：{{ currentPreset.models.join('、') }}</template>
        </small>
        <label>
          API 端点 · OpenAI 兼容 Base URL
          <input id="endpoint" v-model.trim="form.base_url" type="url" required placeholder="https://api.siliconflow.cn/v1" />
          <small class="muted" data-testid="endpoint-hint">公网服务用 https://；本机或局域网服务可用 http://（如 http://192.168.1.10:11434/v1）。</small>
        </label>
        <label>
          模型名称
          <input id="model" v-model.trim="form.model" required placeholder="deepseek-ai/DeepSeek-V3" list="model-options" />
          <datalist id="model-options">
            <option v-for="m in currentPreset?.models || []" :key="m" :value="m" />
          </datalist>
        </label>
        <label>
          API Key <em v-if="settings.data?.has_api_key" class="tag run">已保存 {{ settings.data?.api_key_masked }}</em>
          <input id="token" v-model="form.api_key" type="password" :placeholder="settings.data?.has_api_key ? '留空表示保持现有密钥' : '首次配置必填，演示可点下方按钮'" autocomplete="new-password" />
        </label>
        <label>
          模型上下文窗口（tokens）<em class="req-dot">必填</em>
          <input
            id="context-tokens"
            v-model.number="form.context_tokens"
            data-testid="context-tokens"
            type="number"
            min="1024"
            step="1"
            required
            placeholder="请按所用模型填写，例如 32000 / 64000 / 128000"
          />
          <small class="muted">用于上下文预算与自动压缩；不会使用隐藏默认值，请按模型的实际上限填写。</small>
        </label>
        <p v-if="settings.data?.configured && settings.data?.context_ready === false" class="warn-box" data-testid="context-missing-note">
          当前配置尚未填写模型上下文窗口，Agent 对话 / 目标 / 协调者派发都会被拒绝（409）。请填写后保存。
        </p>
        <label>
          公共 System Prompt
          <textarea id="instruction" v-model="form.system_prompt" rows="4" required></textarea>
        </label>
        <label>
          训练工程目录（只读参考）
          <input id="workspace-root" v-model.trim="form.workspace_root" data-testid="workspace-root" type="text" placeholder="例如 G:\Astrwork\train 或 /home/user/projects" />
          <small class="muted">Agent 可列出、读取、搜索该目录下的文本文件，但不会修改它；每次派发实验时，平台会在服务器工作区为该实验单独创建工作目录（并复制其中的轻量代码 / 配置），实验 Agent 只在自己的实验工作目录里改代码或配置。留空则仅能访问用户消息中给出的路径</small>
        </label>
        <details class="adv-box" data-testid="advanced-options">
          <summary>高级调用参数（默认值已填好，可按需调整）</summary>
          <div class="form-grid">
            <label>
              温度 temperature
              <input id="opt-temperature" v-model.number="form.temperature" data-testid="opt-temperature" type="number" min="0" max="2" step="0.1" />
            </label>
            <label>
              最大输出 tokens
              <input id="opt-max-output" v-model.number="form.max_output_tokens" data-testid="opt-max-output" type="number" min="128" max="65536" step="128" />
            </label>
            <label>
              单次请求超时（秒）
              <input id="opt-timeout" v-model.number="form.timeout_seconds" data-testid="opt-timeout" type="number" min="5" max="600" step="5" />
            </label>
            <label>
              失败重试次数
              <input id="opt-retries" v-model.number="form.max_retries" data-testid="opt-retries" type="number" min="0" max="5" step="1" />
            </label>
            <label>
              自动压缩触发比例
              <input id="opt-compact-ratio" v-model.number="form.compact_ratio" data-testid="opt-compact-ratio" type="number" min="0.3" max="0.95" step="0.05" />
              <small class="muted">上下文估算用量超过「窗口 × 该比例」时压缩较早对话</small>
            </label>
            <label>
              压缩后保留最近消息条数
              <input id="opt-compact-keep" v-model.number="form.compact_keep_messages" data-testid="opt-compact-keep" type="number" min="2" max="100" step="1" />
              <small class="muted">更早的消息由模型滚动压缩为摘要，原文仍保留在对话记录中</small>
            </label>
            <label>
              工具调用轮次上限
              <input id="opt-tool-rounds" v-model.number="form.max_tool_rounds" data-testid="opt-tool-rounds" type="number" min="0" max="200" step="1" />
              <small class="muted">单次对话 / 实验中 Agent 连续调用工具的最大轮数；0 表示不限制</small>
            </label>
            <label>
              深度思考（enable_thinking）
              <select id="opt-thinking" v-model="form.thinking_mode" data-testid="opt-thinking">
                <option value="default">模型默认</option>
                <option value="off">关闭（更快，推荐用于工具调用与仿真循环）</option>
                <option value="on">开启（更强推理，耗时更长）</option>
              </select>
              <small class="muted">部分模型（如 Qwen3 系列）支持；思考型模型关闭后响应明显更快</small>
            </label>
          </div>
        </details>
        <div class="between">
          <div class="row">
            <button type="button" data-testid="demo-config" @click="fillDemo">使用演示配置</button>
            <button type="button" data-testid="test-agent" :disabled="testing" @click="testConnection">{{ testing ? '测试中…' : '测试连接' }}</button>
            <button type="button" @click="tab = 'prompts'">编辑场景 Prompt</button>
          </div>
          <button type="submit" class="primary" data-testid="save-agent" :disabled="saving">{{ saving ? '保存中…' : '保存配置' }}</button>
        </div>
        <p v-if="testResult" :class="testResult.ok ? 'ok-text' : 'error-text'" role="status" data-testid="test-result">
          {{ testResult.ok ? `连接成功 · ${testResult.model} · ${testResult.latency_ms} ms · 回复「${testResult.reply}」` : `连接失败：${testResult.error}` }}
        </p>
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
        <small>五套模板分别用于：新建项目、修改项目、新建目标、协调者派发实验、协调者对话。</small>
        <button type="button" @click="tab = 'config'">返回 Agent 配置</button>
      </div>
    </div>
  </el-dialog>
</template>

<script setup lang="ts">
import { computed, reactive, ref, watch } from 'vue'
import { ElMessage } from 'element-plus/es/components/message/index'
import type { AgentPreset, AgentTestResult } from '../api/types'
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
const testing = ref(false)
const error = ref('')
const testResult = ref<AgentTestResult | null>(null)
const DEFAULTS = {
  context_tokens: null as number | null,
  temperature: 0.4,
  max_output_tokens: 1600,
  timeout_seconds: 45,
  max_retries: 1,
  compact_ratio: 0.75,
  compact_keep_messages: 8,
  thinking_mode: 'default',
  workspace_root: '',
  max_tool_rounds: 0,
}
const form = reactive({
  base_url: '',
  model: '',
  api_key: '',
  system_prompt: '',
  ...DEFAULTS,
})
const roles = ref<string[]>([])
const templates = ref<string[]>(['', '', '', '', ''])
const defaults = ref<string[]>(['', '', '', '', ''])
const selectedRole = ref(0)
const previewText = ref('')
const notice = ref('')
const presetId = ref('custom')

const presets = computed<AgentPreset[]>(() => settings.presets)
const currentPreset = computed<AgentPreset | null>(() => presets.value.find((p) => p.id === presetId.value) || null)

function detectPreset(url: string) {
  const hit = presets.value.find((p) => p.base_url === (url || '').trim())
  presetId.value = hit ? hit.id : 'custom'
}

function applyPreset() {
  const p = currentPreset.value
  if (!p) return
  form.base_url = p.base_url
  if (p.models.length && !p.models.includes(form.model)) form.model = p.models[0]
  testResult.value = null
}

watch(visible, async (open) => {
  if (!open) return
  tab.value = ui.settingsTab
  error.value = ''
  notice.value = ''
  previewText.value = ''
  testResult.value = null
  loading.value = true
  try {
    await settings.loadPresets().catch(() => [])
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
  form.context_tokens = data.context_tokens ?? null
  form.workspace_root = data.workspace_root || ''
  form.temperature = data.temperature ?? DEFAULTS.temperature
  form.max_output_tokens = data.max_output_tokens ?? DEFAULTS.max_output_tokens
  form.timeout_seconds = data.timeout_seconds ?? DEFAULTS.timeout_seconds
  form.max_retries = data.max_retries ?? DEFAULTS.max_retries
  form.compact_ratio = data.compact_ratio ?? DEFAULTS.compact_ratio
  form.compact_keep_messages = data.compact_keep_messages ?? DEFAULTS.compact_keep_messages
  form.thinking_mode = data.thinking_mode || DEFAULTS.thinking_mode
  form.max_tool_rounds = data.max_tool_rounds ?? DEFAULTS.max_tool_rounds
  roles.value = data.roles || []
  templates.value = [...(data.templates || ['', '', '', '', ''])]
  defaults.value = [...(data.defaults || ['', '', '', '', ''])]
  detectPreset(form.base_url)
}

function fillDemo() {
  presetId.value = 'custom'
  form.base_url = 'https://api.example.invalid/v1'
  form.model = 'orbit-demo'
  form.api_key = 'demo-only'
  form.context_tokens = 32000
  Object.assign(form, { ...DEFAULTS, context_tokens: 32000 })
  if (!form.system_prompt) form.system_prompt = '你是研究助手。记录每次实验的指标与经验，明确区分实测结果和假设。'
  testResult.value = null
}

async function testConnection() {
  error.value = ''
  testResult.value = null
  if (!form.base_url || !form.model) {
    error.value = '请先填写 API 端点与模型名称，再测试连接。'
    return
  }
  testing.value = true
  try {
    testResult.value = await settings.testConfig({
      base_url: form.base_url,
      model: form.model,
      api_key: form.api_key || undefined,
      thinking_mode: form.thinking_mode,
    })
  } catch (e) {
    error.value = errText(e)
  } finally {
    testing.value = false
  }
}

async function saveConfig() {
  error.value = ''
  if (!form.base_url || !form.model || !form.system_prompt) {
    error.value = '请填写 API 端点、模型名称与公共 System Prompt。'
    return
  }
  const ctx = Number(form.context_tokens)
  if (!form.context_tokens || !Number.isFinite(ctx) || ctx < 1024 || ctx > 10000000) {
    error.value = '请填写模型上下文窗口（tokens），需为 1024–10000000 之间的整数，例如 32000 / 64000 / 128000。'
    return
  }
  if (!(Number(form.compact_ratio) >= 0.3 && Number(form.compact_ratio) <= 0.95)) {
    error.value = '自动压缩触发比例需在 0.3–0.95 之间。'
    return
  }
  if (!(Number(form.compact_keep_messages) >= 2 && Number(form.compact_keep_messages) <= 100)) {
    error.value = '压缩后保留最近消息条数需在 2–100 之间。'
    return
  }
  if (!(Number(form.temperature) >= 0 && Number(form.temperature) <= 2)) {
    error.value = '温度需在 0–2 之间。'
    return
  }
  if (!(Number(form.max_output_tokens) >= 128 && Number(form.max_output_tokens) <= 65536)) {
    error.value = '最大输出 tokens 需在 128–65536 之间。'
    return
  }
  if (!(Number(form.timeout_seconds) >= 5 && Number(form.timeout_seconds) <= 600)) {
    error.value = '单次请求超时需在 5–600 秒之间。'
    return
  }
  if (!(Number(form.max_retries) >= 0 && Number(form.max_retries) <= 5)) {
    error.value = '失败重试次数需在 0–5 之间。'
    return
  }
  if (!(Number(form.max_tool_rounds) >= 0 && Number(form.max_tool_rounds) <= 200 && Number.isInteger(Number(form.max_tool_rounds)))) {
    error.value = '工具调用轮次上限需在 0–200 之间的整数（0 表示不限制）。'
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
      context_tokens: Math.round(ctx),
      workspace_root: form.workspace_root,
      temperature: Number(form.temperature),
      max_output_tokens: Math.round(Number(form.max_output_tokens)),
      timeout_seconds: Number(form.timeout_seconds),
      max_retries: Math.round(Number(form.max_retries)),
      compact_ratio: Number(form.compact_ratio),
      compact_keep_messages: Math.round(Number(form.compact_keep_messages)),
      thinking_mode: form.thinking_mode,
      max_tool_rounds: Math.round(Number(form.max_tool_rounds ?? 0)),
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
.ok-text { color: #0b7a58; margin-top: 8px; }
.req-dot { font-style: normal; font-size: 11px; color: #b04a20; background: #fff0e6; border-radius: 8px; padding: 1px 6px; margin-left: 6px; }
.warn-box { background: #fff7e5; border: 1px solid #f5dfb5; color: #8a5a00; border-radius: 9px; padding: 7px 10px; margin: 8px 0; font-size: 12px; }
.adv-box { border: 1px solid #e2e9f4; border-radius: 10px; padding: 8px 12px; margin: 10px 0; background: #f9fbff; }
.adv-box summary { cursor: pointer; font-size: 13px; color: #33475f; font-weight: 600; user-select: none; }
.adv-box[open] summary { margin-bottom: 4px; }
.span-all { grid-column: 1 / -1; }
</style>
