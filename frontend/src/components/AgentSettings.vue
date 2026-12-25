<template>
  <el-dialog v-model="visible" title="个人 Agent 设置" width="min(760px, 96vw)" destroy-on-close>
    <div class="row" style="margin-bottom: 10px">
      <button :class="{ on: tab === 'config' }" data-testid="settings-tab-config" @click="tab = 'config'">Agent 配置</button>
      <button :class="{ on: tab === 'prompts' }" data-testid="settings-tab-prompts" @click="tab = 'prompts'">场景 Prompt</button>
      <button :class="{ on: tab === 'mcp' }" data-testid="settings-tab-mcp" @click="switchTab('mcp')">MCP 接入</button>
      <small class="muted">仅本次登录账号有效；API Key 加密保存、脱敏返回，不会回显。推荐官方 API 或正规聚合平台（如硅基流动、OpenRouter），不要使用来源不明的转售 Key。</small>
    </div>

    <div v-if="tab === 'config'">
      <div v-if="loading" class="empty">加载中…</div>
      <form v-else autocomplete="off" novalidate @submit.prevent="saveConfig">
        <h4 class="group-title">连接与模型</h4>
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
          摘要模型（可选）
          <input
            id="opt-compact-model"
            v-model="form.compact_model"
            data-testid="opt-compact-model"
            type="text"
            maxlength="200"
            placeholder="留空沿用主模型"
          />
          <small class="muted">用于上下文压缩与历史摘要，留空则沿用主模型</small>
        </label>
        <label>
          API Key <em v-if="settings.data?.has_api_key" class="tag run">已保存 {{ settings.data?.api_key_masked }}</em>
          <input id="token" v-model="form.api_key" type="password" :placeholder="settings.data?.has_api_key ? '留空表示保持现有密钥' : '首次配置必填，可在「更多」中使用演示配置'" autocomplete="new-password" />
        </label>
        <div class="field-action">
          <small class="muted">保存前可先验证端点、模型与密钥是否可用。</small>
          <button type="button" class="small" data-testid="test-agent" :disabled="testing" @click="testConnection">{{ testing ? '测试中…' : '测试连接' }}</button>
        </div>
        <p v-if="testResult" :class="testResult.ok ? 'ok-text' : 'error-text'" role="status" data-testid="test-result">
          {{ testResult.ok ? `连接成功 · ${testResult.model} · ${testResult.latency_ms} ms · 回复「${testResult.reply}」` : `连接失败：${testResult.error}` }}
        </p>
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
        <h4 class="group-title">系统提示词</h4>
        <label>
          公共 System Prompt
          <textarea id="instruction" v-model="form.system_prompt" rows="4" required></textarea>
        </label>
        <details class="adv-box" data-testid="advanced-options">
          <summary>高级调用参数（温度 / 输出 / 压缩 / 工具轮次）</summary>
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
              后台调度超时（秒）
              <input id="opt-sim-timeout" v-model.number="form.sim_timeout_seconds" data-testid="opt-sim-timeout" type="number" min="5" max="600" step="5" />
              <small class="muted">派发任务书、实验回报等后台模型调用取 min(单次请求超时, 本值)；本地慢模型可调大</small>
            </label>
            <label>
              失败重试次数
              <input id="opt-retries" v-model.number="form.max_retries" data-testid="opt-retries" type="number" min="0" max="5" step="1" />
            </label>
            <label>
              自动压缩触发比例
              <input id="opt-compact-ratio" v-model.number="form.compact_ratio" data-testid="opt-compact-ratio" type="number" min="0.3" max="0.95" step="0.05" />
              <small class="muted">上下文估算用量超过「窗口 × 该比例」时压缩较早对话/实验过程</small>
            </label>
            <label>
              压缩后保留最近消息条数
              <input id="opt-compact-keep" v-model.number="form.compact_keep_messages" data-testid="opt-compact-keep" type="number" min="2" max="100" step="1" />
              <small class="muted">更早的消息/实验过程由模型滚动压缩为摘要，原文仍保留在对话/执行记录中</small>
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
        <div class="dialog-actions">
          <details class="more-menu" data-testid="settings-more-actions">
            <summary class="more-trigger" title="更多配置操作" aria-label="更多配置操作">更多 ⋯</summary>
            <div class="more-list">
              <button type="button" class="small" data-testid="demo-config" @click="fillDemo">使用演示配置</button>
              <button type="button" class="small" @click="tab = 'prompts'">编辑场景 Prompt</button>
            </div>
          </details>
          <div class="actions-right">
            <button type="button" class="small" data-testid="settings-cancel" @click="close">取消</button>
            <button type="submit" class="primary" data-testid="save-agent" :disabled="saving">{{ saving ? '保存中…' : '保存配置' }}</button>
          </div>
        </div>
        <p v-if="error" class="error-text" role="alert" data-testid="settings-error">{{ error }}</p>
      </form>
      <section v-if="webTools" class="web-search-card" data-testid="web-search-status">
        <div class="web-search-head">
          <h4 class="group-title">网络搜索</h4>
          <span :class="['tag', webTools.enabled ? 'run' : 'idle']" data-testid="web-search-badge">{{ webToolsBadge }}</span>
        </div>
        <p v-if="webTools.enabled" class="web-search-desc" data-testid="web-search-desc">
          {{ webToolsToolsText }} 已注入项目草稿对话、协调者对话、研究总监对话、实验工作区 Agent；搜索结果属于外部数据。
        </p>
        <p v-else class="web-search-desc" data-testid="web-search-desc">{{ webToolsMessage }}</p>
        <small class="muted">由部署环境变量统一配置，此处只读。</small>
      </section>
    </div>

    <div v-else-if="tab === 'prompts'">
      <section class="card" style="background: #f4f7ff">
        <h3>场景 Prompt</h3>
        <small class="muted">公共规则 + 当前场景 + 任务上下文。保存场景模板无需先配置 API。</small>
        <div class="row" style="margin: 10px 0">
          <select v-model.number="selectedRole" data-testid="role-select" style="flex: 1; min-width: 200px">
            <option v-for="(r, i) in roles" :key="i" :value="i">{{ r }}</option>
          </select>
        </div>
        <textarea v-model="templates[selectedRole]" rows="7" data-testid="role-template" @input="notice = '有未保存的修改'"></textarea>
        <div class="dialog-actions">
          <details class="more-menu" data-testid="prompt-more-actions">
            <summary class="more-trigger" title="更多模板操作" aria-label="更多模板操作">更多 ⋯</summary>
            <div class="more-list">
              <button type="button" class="small danger" data-testid="reset-role" @click="confirmResetRole">恢复当前默认</button>
              <button type="button" class="small" data-testid="preview-role" @click="doPreview">预览拼装</button>
            </div>
          </details>
          <div class="actions-right">
            <button type="button" class="small" data-testid="settings-cancel-prompts" @click="close">取消</button>
            <button type="button" class="primary" data-testid="save-role" @click="saveTemplate">保存场景模板</button>
          </div>
        </div>
        <small data-testid="role-notice">{{ notice }}</small>
        <details v-if="previewText" open style="margin-top: 10px">
          <summary>查看拼装预览</summary>
          <pre class="plain" data-testid="role-preview">{{ previewText }}</pre>
        </details>
      </section>
      <div class="between prompt-footnote">
        <small>五套模板分别用于：新建项目、修改项目、新建目标、协调者派发实验、协调者对话。</small>
        <button type="button" class="link small" @click="tab = 'config'">← 返回 Agent 配置</button>
      </div>
    </div>
    <div v-else data-testid="mcp-panel">
      <section class="card" style="background: #f4f7ff">
        <div class="between" style="gap: 8px; flex-wrap: wrap">
          <h3 style="margin: 0">MCP 服务器</h3>
          <button type="button" class="small primary" data-testid="mcp-add" @click="openMcpDialog(null)">添加 MCP 服务器</button>
        </div>
        <small class="muted" data-testid="mcp-intro">
          MCP 工具会自动注入项目草稿对话、协调者对话、研究总监对话、实验工作区 Agent；工具输出视为外部数据；凭据只保存不显示。
        </small>
      </section>
      <div v-if="mcpLoading" class="empty" data-testid="mcp-loading">加载中…</div>
      <div v-else-if="!mcpServers.length" class="empty" data-testid="mcp-empty">尚未配置 MCP 服务器</div>
      <div v-else>
        <div v-for="srv in mcpServers" :key="srv.id" class="mcp-row" :data-testid="'mcp-row-' + srv.id">
          <div class="mcp-row-head">
            <strong :data-testid="'mcp-name-' + srv.id">{{ srv.name }}</strong>
            <span class="tag mcp-transport-badge" :data-testid="'mcp-transport-badge-' + srv.id">{{ mcpTransportLabel(srv.transport) }}</span>
            <span :class="['tag', srv.enabled ? 'run' : 'idle']" :data-testid="'mcp-status-' + srv.id">{{ srv.enabled ? '启用' : '停用' }}</span>
            <label class="mcp-toggle">
              <input
                type="checkbox"
                :checked="srv.enabled"
                :disabled="mcpBusyId === srv.id"
                :data-testid="'mcp-toggle-' + srv.id"
                :aria-label="(srv.enabled ? '停用 ' : '启用 ') + srv.name"
                @change="toggleMcp(srv, ($event.target as HTMLInputElement).checked)"
              />
              {{ srv.enabled ? '启用' : '停用' }}
            </label>
            <div class="mcp-row-actions actions-right">
              <button type="button" class="small" :disabled="mcpTestingId === srv.id" :data-testid="'mcp-test-' + srv.id" @click="testMcpRow(srv)">{{ mcpTestingId === srv.id ? '测试中…' : '测试连接' }}</button>
              <button type="button" class="small" :data-testid="'mcp-edit-' + srv.id" @click="openMcpDialog(srv)">编辑</button>
              <button type="button" class="small danger" :disabled="mcpBusyId === srv.id" :data-testid="'mcp-delete-' + srv.id" @click="confirmDeleteMcp(srv)">删除</button>
            </div>
          </div>
          <div class="mcp-meta">
            <span v-if="isMcpStdio(srv)" class="mcp-url" :data-testid="'mcp-command-summary-' + srv.id">{{ mcpCommandSummary(srv) }}</span>
            <span v-else class="mcp-url">{{ srv.url }}</span>
            <span>超时 {{ srv.timeout_seconds ?? 30 }} 秒</span>
            <span v-if="isMcpStdio(srv)" :data-testid="'mcp-env-' + srv.id">
              {{ srv.env_names?.length ? '环境变量：' + srv.env_names.join('、') + '（值已加密保存，不显示）' : '未配置环境变量' }}
            </span>
            <span v-else :data-testid="'mcp-headers-' + srv.id">
              {{ srv.header_names?.length ? '请求头：' + srv.header_names.join('、') + '（值已加密保存，不显示）' : '未配置请求头' }}
            </span>
          </div>
          <div v-if="mcpRowResults[srv.id]" :class="mcpRowResults[srv.id].ok ? 'ok-text' : 'error-text'" role="status" :data-testid="'mcp-result-' + srv.id">
            <template v-if="mcpRowResults[srv.id].ok">连接成功：发现 {{ mcpRowResults[srv.id].tools?.length || 0 }} 个工具<template v-if="mcpRowResults[srv.id].message"> · {{ mcpRowResults[srv.id].message }}</template></template>
            <template v-else>连接失败：{{ mcpRowResults[srv.id].message || '无法连接该 MCP 服务器' }}</template>
            <ul v-if="mcpRowResults[srv.id].ok && mcpRowResults[srv.id].tools?.length" class="mcp-tools" :data-testid="'mcp-result-tools-' + srv.id">
              <li v-for="(t, i) in mcpRowResults[srv.id].tools.slice(0, 20)" :key="i">
                <code>{{ t.name }}</code><span v-if="t.description"> — {{ truncate(t.description, 80) }}</span>
              </li>
            </ul>
          </div>
        </div>
      </div>
      <div class="between prompt-footnote">
        <small>MCP 工具会在对话与实验 Agent 运行时按服务器启用状态加载。凭据只保存不显示。</small>
        <button type="button" class="link small" @click="switchTab('config')">← 返回 Agent 配置</button>
      </div>

      <el-dialog v-model="mcpDialogOpen" :title="mcpEditingId === null ? '添加 MCP 服务器' : '编辑 MCP 服务器'" width="min(620px, 94vw)" append-to-body>
        <form autocomplete="off" novalidate data-testid="mcp-form" @submit.prevent="saveMcp">
          <label>
            名称
            <input v-model.trim="mcpForm.name" data-testid="mcp-name" type="text" required maxlength="100" placeholder="例如：知识库检索" />
          </label>
          <label>
            传输方式
            <select v-model="mcpForm.transport" data-testid="mcp-transport">
              <option value="http">Streamable HTTP</option>
              <option value="sse">旧版 SSE</option>
              <option value="stdio">本地命令 stdio</option>
            </select>
          </label>
          <template v-if="mcpForm.transport === 'stdio'">
            <div class="warn-box" data-testid="mcp-stdio-warning">
              stdio 命令会在 Orbit 后端所在主机上作为子进程运行，请只配置可信命令
            </div>
            <label>
              命令
              <input v-model.trim="mcpForm.command" data-testid="mcp-command" type="text" placeholder="npx / python / uvx" />
            </label>
            <label>
              参数 Args（每行一个，空行忽略）
              <textarea
                v-model="mcpForm.argsText"
                data-testid="mcp-args"
                class="mcp-args-edit"
                rows="4"
                placeholder="每行一个参数，例如 -y"
              ></textarea>
            </label>
            <div data-testid="mcp-env">
              <h4 class="group-title">环境变量 Env</h4>
              <div v-for="(e, i) in mcpForm.env" :key="e.uid" class="mcp-header-edit">
                <input v-model.trim="e.name" :data-testid="'mcp-env-name-' + i" type="text" placeholder="环境变量名称，如 API_KEY" />
                <input
                  v-model="e.value"
                  :data-testid="'mcp-env-value-' + i"
                  type="password"
                  autocomplete="new-password"
                  :placeholder="e.existing ? '留空表示不修改' : '环境变量值'"
                />
                <button type="button" class="small danger" :data-testid="'mcp-env-remove-' + i" @click="removeMcpEnv(i)">移除</button>
              </div>
              <div class="field-action">
                <small v-if="mcpEditingId !== null" class="muted" data-testid="mcp-env-hint">已有环境变量只显示名称；值留空表示保持原值不变，填写则覆盖。凭据只保存不显示。</small>
                <small v-else class="muted">环境变量值加密保存，只保存不显示。</small>
                <button type="button" class="small" data-testid="mcp-env-add" @click="addMcpEnv()">添加环境变量</button>
              </div>
            </div>
          </template>
          <template v-else>
            <label>
              {{ mcpForm.transport === 'sse' ? '旧版 SSE 端点' : 'Streamable HTTP 端点' }}
              <input
                v-model.trim="mcpForm.url"
                data-testid="mcp-url"
                type="url"
                required
                :placeholder="mcpForm.transport === 'sse' ? 'https://example.com/sse' : 'https://example.com/mcp'"
              />
            </label>
            <h4 class="group-title">请求头 Headers</h4>
            <div v-for="(h, i) in mcpForm.headers" :key="h.uid" class="mcp-header-edit">
              <input v-model.trim="h.name" :data-testid="'mcp-header-name-' + i" type="text" placeholder="Header 名称，如 Authorization" />
              <input
                v-model="h.value"
                :data-testid="'mcp-header-value-' + i"
                type="password"
                autocomplete="new-password"
                :placeholder="h.existing ? '留空表示不修改' : 'Header 值'"
              />
              <button type="button" class="small danger" :data-testid="'mcp-header-remove-' + i" @click="removeMcpHeader(i)">移除</button>
            </div>
            <div class="field-action">
              <small v-if="mcpEditingId !== null" class="muted" data-testid="mcp-header-hint">已有 header 只显示名称；值留空表示保持原值不变，填写则覆盖。凭据只保存不显示。</small>
              <small v-else class="muted">凭据只保存不显示；Header 值加密保存。</small>
              <button type="button" class="small" data-testid="mcp-header-add" @click="addMcpHeader()">添加 Header</button>
            </div>
          </template>
          <div class="form-grid">
            <label>
              启用
              <span class="mcp-enabled-edit">
                <input v-model="mcpForm.enabled" data-testid="mcp-enabled" type="checkbox" />
                {{ mcpForm.enabled ? '启用（保存后注入 Agent）' : '停用（暂不注入）' }}
              </span>
            </label>
            <label>
              超时（秒）
              <input v-model.number="mcpForm.timeout_seconds" data-testid="mcp-timeout" type="number" min="5" max="120" step="1" />
              <small class="muted">单次 MCP 请求超时，5–120 秒，默认 30 秒</small>
            </label>
          </div>
          <div class="dialog-actions">
            <button type="button" class="small" data-testid="mcp-probe" :disabled="mcpProbing || mcpSaving" @click="probeMcp">{{ mcpProbing ? '测试中…' : '测试连接' }}</button>
            <div class="actions-right">
              <button type="button" class="small" data-testid="mcp-dialog-cancel" :disabled="mcpSaving" @click="mcpDialogOpen = false">取消</button>
              <button type="submit" class="primary" data-testid="mcp-save" :disabled="mcpSaving || mcpProbing">{{ mcpSaving ? '保存中…' : '保存' }}</button>
            </div>
          </div>
          <p v-if="mcpDialogError" class="error-text" role="alert" data-testid="mcp-dialog-error">{{ mcpDialogError }}</p>
          <div v-if="mcpDialogResult" :class="mcpDialogResult.ok ? 'ok-text' : 'error-text'" role="status" data-testid="mcp-dialog-result">
            <template v-if="mcpDialogResult.ok">连接成功：发现 {{ mcpDialogResult.tools?.length || 0 }} 个工具<template v-if="mcpDialogResult.message"> · {{ mcpDialogResult.message }}</template></template>
            <template v-else>连接失败：{{ mcpDialogResult.message || '无法连接该 MCP 服务器' }}</template>
            <ul v-if="mcpDialogResult.ok && mcpDialogResult.tools?.length" class="mcp-tools" data-testid="mcp-dialog-tools">
              <li v-for="(t, i) in mcpDialogResult.tools.slice(0, 20)" :key="i">
                <code>{{ t.name }}</code><span v-if="t.description"> — {{ truncate(t.description, 80) }}</span>
              </li>
            </ul>
            <small v-if="mcpDialogResult.ok && (mcpDialogResult.tools?.length || 0) > 20" class="muted">仅展示前 20 个工具</small>
          </div>
        </form>
      </el-dialog>
    </div>
  </el-dialog>
</template>

<script setup lang="ts">
import { computed, reactive, ref, watch } from 'vue'
import { ElMessage } from 'element-plus/es/components/message/index'
import { ElMessageBox } from 'element-plus/es/components/message-box/index'
import { createMcpServer, deleteMcpServer, getWebTools, listMcpServers, probeMcpServer, testMcpServer, updateMcpServer, type MCPServerPayload } from '../api/client'
import type { AgentPreset, AgentTestResult, MCPServer, MCPTestResult, MCPTransport, WebToolsStatus } from '../api/types'
import { useSettingsStore } from '../stores/settings'
import { useUiStore } from '../stores/ui'
import { errText } from '../utils/format'

const visible = defineModel<boolean>({ default: false })
const emit = defineEmits<{ (e: 'saved'): void }>()
const settings = useSettingsStore()
const ui = useUiStore()

const tab = ref<'config' | 'prompts' | 'mcp'>('config')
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
  sim_timeout_seconds: 20,
  max_retries: 1,
  compact_ratio: 0.75,
  compact_keep_messages: 8,
  thinking_mode: 'default',
  max_tool_rounds: 0,
  compact_model: '',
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
  if (tab.value === 'mcp' && !mcpLoaded.value) void loadMcpServers()
  void loadWebTools()
  error.value = ''
  notice.value = ''
  previewText.value = ''
  testResult.value = null
  mcpDialogOpen.value = false
  mcpLoaded.value = false
  Object.keys(mcpRowResults).forEach((k) => delete mcpRowResults[k])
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
  form.compact_model = data.compact_model || ''
  form.api_key = ''
  form.system_prompt = data.system_prompt || data.shared_rule || ''
  form.context_tokens = data.context_tokens ?? null
  form.temperature = data.temperature ?? DEFAULTS.temperature
  form.max_output_tokens = data.max_output_tokens ?? DEFAULTS.max_output_tokens
  form.timeout_seconds = data.timeout_seconds ?? DEFAULTS.timeout_seconds
  form.sim_timeout_seconds = data.sim_timeout_seconds ?? DEFAULTS.sim_timeout_seconds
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
  if (!(Number(form.sim_timeout_seconds) >= 5 && Number(form.sim_timeout_seconds) <= 600)) {
    error.value = '后台调度超时需在 5–600 秒之间。'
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
  const compactModel = String(form.compact_model ?? '').trim()
  if (compactModel.length > 200) {
    error.value = '摘要模型名称不能超过 200 个字符。'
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
      temperature: Number(form.temperature),
      max_output_tokens: Math.round(Number(form.max_output_tokens)),
      timeout_seconds: Number(form.timeout_seconds),
      sim_timeout_seconds: Number(form.sim_timeout_seconds),
      max_retries: Math.round(Number(form.max_retries)),
      compact_ratio: Number(form.compact_ratio),
      compact_keep_messages: Math.round(Number(form.compact_keep_messages)),
      thinking_mode: form.thinking_mode,
      max_tool_rounds: Math.round(Number(form.max_tool_rounds ?? 0)),
      compact_model: compactModel ? compactModel : null,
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

function close() {
  visible.value = false
}

async function confirmResetRole() {
  try {
    await ElMessageBox.confirm('恢复当前场景的默认模板会覆盖尚未保存的修改，确定继续？', '恢复默认模板', {
      type: 'warning',
      confirmButtonText: '恢复',
      cancelButtonText: '取消',
    })
  } catch {
    return
  }
  await resetRole()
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

/* ---------- 网络搜索工具状态（只读） ---------- */
const webTools = ref<WebToolsStatus | null>(null)
const WEB_TOOLS_DEFAULT_TOOLS = ['web_search', 'web_fetch']
const WEB_TOOLS_MESSAGE = '未配置搜索引擎：请设置环境变量 ORBIT_SEARCH_PROVIDER（searxng / tavily / brave）、ORBIT_SEARCH_API_KEY，SearXNG 还需 ORBIT_SEARCH_BASE_URL 后重启服务'
const WEB_TOOLS_PROVIDER_LABELS: Record<string, string> = { searxng: 'SearXNG', tavily: 'Tavily', brave: 'Brave' }

function webToolsProviderLabel(provider: string): string {
  const key = String(provider ?? '').trim().toLowerCase()
  if (!key) return ''
  return WEB_TOOLS_PROVIDER_LABELS[key] || String(provider).trim()
}

function normalizeWebTools(raw: any): WebToolsStatus | null {
  if (!raw || typeof raw !== 'object' || typeof raw.enabled !== 'boolean') return null
  const tools = Array.isArray(raw.tools) ? raw.tools.map((t: any) => String(t ?? '').trim()).filter(Boolean) : []
  return {
    enabled: raw.enabled,
    provider: String(raw.provider ?? '').trim(),
    tools,
    message: raw.message == null ? '' : String(raw.message),
  }
}

const webToolsBadge = computed(() => {
  const w = webTools.value
  if (!w) return ''
  if (!w.enabled) return '未启用'
  const label = webToolsProviderLabel(w.provider)
  if (!label) return '已启用'
  return '已启用 · ' + label
})

const webToolsToolsText = computed(() => {
  const tools = webTools.value?.tools?.length ? webTools.value.tools : WEB_TOOLS_DEFAULT_TOOLS
  return tools.map((t) => '`' + t + '`').join('、')
})

const webToolsMessage = computed(() => {
  const msg = (webTools.value?.message || '').trim()
  return msg || WEB_TOOLS_MESSAGE
})

/** 加载网络搜索状态；旧后端无 /me/web-tools 接口或请求失败时静默隐藏该区块 */
async function loadWebTools() {
  try {
    const res = await getWebTools()
    // 请求期间弹窗已关闭 / 重开时丢弃过期结果
    if (!visible.value) return
    webTools.value = normalizeWebTools(res)
  } catch {
    webTools.value = null
  }
}

/* ---------- MCP 服务器管理 ---------- */
const mcpServers = ref<MCPServer[]>([])
const mcpLoading = ref(false)
const mcpLoaded = ref(false)
const mcpBusyId = ref<number | string | null>(null)
const mcpTestingId = ref<number | string | null>(null)
const mcpRowResults = reactive<Record<string, MCPTestResult>>({})
const mcpDialogOpen = ref(false)
const mcpEditingId = ref<number | string | null>(null)
const mcpProbing = ref(false)
const mcpSaving = ref(false)
const mcpDialogError = ref('')
const mcpDialogResult = ref<MCPTestResult | null>(null)
let mcpPairUid = 0
interface McpPairEdit { uid: number; name: string; value: string; existing: boolean }
const mcpForm = reactive({
  name: '',
  transport: 'http' as MCPTransport,
  url: '',
  command: '',
  argsText: '',
  headers: [] as McpPairEdit[],
  env: [] as McpPairEdit[],
  enabled: true,
  timeout_seconds: 30,
})

function normalizeMcpTransport(value: any): MCPTransport {
  return value === 'sse' || value === 'stdio' ? value : 'http'
}

function mcpTransportLabel(transport: any): string {
  const t = normalizeMcpTransport(transport)
  return t === 'stdio' ? 'stdio' : t === 'sse' ? 'SSE' : 'HTTP'
}

function isMcpStdio(srv: MCPServer): boolean {
  return normalizeMcpTransport(srv.transport) === 'stdio'
}

/** stdio 列表摘要：命令 + 参数 */
function mcpCommandSummary(srv: MCPServer): string {
  const command = String(srv.command ?? '').trim()
  const args = (srv.args || []).map((a) => String(a ?? '')).filter((a) => a.length > 0)
  return [command, ...args].join(' ').trim()
}

function switchTab(next: 'config' | 'prompts' | 'mcp') {
  tab.value = next
  if (next === 'mcp') {
    ui.settingsTab = next
    if (!mcpLoaded.value) void loadMcpServers()
  }
}
function normalizeMcpServers(res: any): MCPServer[] {
  const list = Array.isArray(res) ? res : Array.isArray(res?.servers) ? res.servers : []
  return list.map((s: any) => ({
    id: s.id,
    name: String(s.name ?? ''),
    transport: normalizeMcpTransport(s.transport),
    url: String(s.url ?? ''),
    command: s.command == null ? null : String(s.command),
    args: Array.isArray(s.args) ? s.args.map(String) : null,
    enabled: s.enabled !== false,
    timeout_seconds: Number(s.timeout_seconds ?? 30),
    header_names: Array.isArray(s.header_names) ? s.header_names.map(String) : [],
    env_names: Array.isArray(s.env_names) ? s.env_names.map(String) : [],
    created_at: s.created_at ?? null,
  }))
}

async function loadMcpServers() {
  mcpLoading.value = true
  try {
    mcpServers.value = normalizeMcpServers(await listMcpServers())
    mcpLoaded.value = true
  } catch (e) {
    ElMessage.error(`加载 MCP 服务器失败：${errText(e)}`)
  } finally {
    mcpLoading.value = false
  }
}

function truncate(text: string, max = 80) {
  const t = String(text ?? '').replace(/\s+/g, ' ').trim()
  return t.length > max ? t.slice(0, max - 1) + '…' : t
}

function addMcpHeader() {
  mcpForm.headers.push({ uid: ++mcpPairUid, name: '', value: '', existing: false })
}

function removeMcpHeader(index: number) {
  mcpForm.headers.splice(index, 1)
}

function addMcpEnv() {
  mcpForm.env.push({ uid: ++mcpPairUid, name: '', value: '', existing: false })
}

function removeMcpEnv(index: number) {
  mcpForm.env.splice(index, 1)
}

function openMcpDialog(srv: MCPServer | null) {
  mcpDialogError.value = ''
  mcpDialogResult.value = null
  mcpProbing.value = false
  mcpSaving.value = false
  mcpForm.headers = []
  mcpForm.env = []
  if (srv) {
    mcpEditingId.value = srv.id
    mcpForm.transport = normalizeMcpTransport(srv.transport)
    mcpForm.name = srv.name
    mcpForm.url = srv.url || ''
    mcpForm.command = String(srv.command ?? '')
    mcpForm.argsText = (srv.args || []).join('\n')
    mcpForm.enabled = srv.enabled !== false
    mcpForm.timeout_seconds = Number(srv.timeout_seconds ?? 30)
    for (const hn of srv.header_names || []) {
      mcpForm.headers.push({ uid: ++mcpPairUid, name: hn, value: '', existing: true })
    }
    for (const en of srv.env_names || []) {
      mcpForm.env.push({ uid: ++mcpPairUid, name: en, value: '', existing: true })
    }
  } else {
    mcpEditingId.value = null
    mcpForm.transport = 'http'
    mcpForm.name = ''
    mcpForm.url = ''
    mcpForm.command = ''
    mcpForm.argsText = ''
    mcpForm.enabled = true
    mcpForm.timeout_seconds = 30
  }
  mcpDialogOpen.value = true
}

function validateMcpForm(): string {
  if (!mcpForm.name.trim()) return '请填写 MCP 服务器名称。'
  if (mcpForm.transport === 'stdio') {
    if (!mcpForm.command.trim()) return '请填写 stdio 命令（可执行文件名或路径）。'
  } else {
    const url = mcpForm.url.trim()
    if (!url) return '请填写 MCP 服务器 URL。'
    if (!/^https?:\/\//i.test(url)) return 'MCP 服务器 URL 需以 http:// 或 https:// 开头。'
  }
  const timeout = Number(mcpForm.timeout_seconds)
  if (!Number.isFinite(timeout) || timeout < 5 || timeout > 120) return '超时时间需在 5–120 秒之间。'
  return ''
}
/** 参数 textarea：一行一个参数，忽略空行 */
function parseMcpArgs(text: string): string[] {
  return String(text ?? '')
    .split(/\r?\n/)
    .map((s) => s.trim())
    .filter((s) => s.length > 0)
}

interface McpSecretPairMessages {
  existingName: string
  newName: string
  newValue: (name: string) => string
  renamed: string
}

function mcpSecretPairMessages(label: 'Header' | '环境变量'): McpSecretPairMessages {
  if (label === 'Header') {
    return {
      existingName: '已有 Header 名称不能为空；如需删除请点击「移除」。',
      newName: '存在未填写名称的 Header，请补全名称或移除该行。',
      newValue: (name) => `Header「${name}」缺少值。`,
      renamed: 'Header 名称已修改，请填写对应的新值。',
    }
  }
  return {
    existingName: '已有环境变量名称不能为空；如需删除请点击「移除」。',
    newName: '存在未填写名称的环境变量，请补全名称或移除该行。',
    newValue: (name) => `环境变量「${name}」缺少值。`,
    renamed: '环境变量名称已修改，请填写对应的新值。',
  }
}

interface McpSecretPairsResult {
  /** 需要发送的数组；undefined 表示省略该字段以保留后端原值 */
  rows?: { name: string; value: string }[]
  error?: string
}

/**
 * 组装 headers / env 名值对（两者规则一致）。
 * - 新增：始终发送完整数组（可为空）。
 * - 编辑：已有项只显示名称，值留空且名称未变视作「不修改」；若全部原有项均未修改且无新增，
 *   则省略该字段（后端保留原值）；有新增/覆盖/移除/改名时发送完整数组
 *   （未填值的保留项发送空串，由后端视作保留原值）；全部移除且无新增时发送 [] 清空。
 */
function buildMcpSecretPairs(
  rows: McpPairEdit[],
  original: string[],
  isEdit: boolean,
  label: 'Header' | '环境变量',
): McpSecretPairsResult {
  const msgs = mcpSecretPairMessages(label)
  const list: { name: string; value: string }[] = []
  let changed = false
  for (const row of rows) {
    const name = row.name.trim()
    const value = row.value
    if (row.existing) {
      if (!name) return { error: msgs.existingName }
      if (value) {
        list.push({ name, value })
        changed = true
      } else {
        list.push({ name, value: '' })
      }
    } else {
      if (!name && !value) continue
      if (!name) return { error: msgs.newName }
      if (!value) return { error: msgs.newValue(name) }
      list.push({ name, value })
      changed = true
    }
  }
  const existingList = rows.filter((h) => h.existing)
  const renamed = existingList.some((h) => !original.includes(h.name.trim()))
  if (renamed) {
    if (existingList.some((h) => !h.value)) return { error: msgs.renamed }
    changed = true
  }
  const presentNames = new Set(existingList.map((h) => h.name.trim()))
  const removed = original.some((n) => !presentNames.has(n))
  if (!isEdit || changed || removed) return { rows: list }
  return {}
}

/**
 * 按当前传输方式组装请求体：
 * - http / sse：带 url（+ headers），不带 command / args / env。
 * - stdio：带 command / args（+ env），不带 url / headers。
 */
function buildMcpPayload(): { payload?: MCPServerPayload; error?: string } {
  const transport = normalizeMcpTransport(mcpForm.transport)
  const isEdit = mcpEditingId.value !== null
  const editingSrv = mcpServers.value.find((s) => s.id === mcpEditingId.value)
  const payload: MCPServerPayload = {
    name: mcpForm.name.trim(),
    transport,
    enabled: !!mcpForm.enabled,
    timeout_seconds: Math.round(Number(mcpForm.timeout_seconds)),
  }
  if (transport === 'stdio') {
    payload.command = mcpForm.command.trim()
    payload.args = parseMcpArgs(mcpForm.argsText)
    const envResult = buildMcpSecretPairs(mcpForm.env, editingSrv?.env_names || [], isEdit, '环境变量')
    if (envResult.error) return { error: envResult.error }
    if (envResult.rows) payload.env = envResult.rows
  } else {
    payload.url = mcpForm.url.trim()
    const headersResult = buildMcpSecretPairs(mcpForm.headers, editingSrv?.header_names || [], isEdit, 'Header')
    if (headersResult.error) return { error: headersResult.error }
    if (headersResult.rows) payload.headers = headersResult.rows
  }
  return { payload }
}

function mcpPayloadErrorFallback(): string {
  return mcpForm.transport === 'stdio' ? '请检查环境变量配置。' : '请检查 Header 配置。'
}

async function probeMcp() {
  mcpDialogError.value = ''
  mcpDialogResult.value = null
  const msg = validateMcpForm()
  if (msg) {
    mcpDialogError.value = msg
    return
  }
  const { payload, error: perr } = buildMcpPayload()
  if (!payload) {
    mcpDialogError.value = perr || mcpPayloadErrorFallback()
    return
  }
  mcpProbing.value = true
  try {
    mcpDialogResult.value = await probeMcpServer(payload)
  } catch (e) {
    mcpDialogError.value = errText(e)
  } finally {
    mcpProbing.value = false
  }
}

async function saveMcp() {
  mcpDialogError.value = ''
  const msg = validateMcpForm()
  if (msg) {
    mcpDialogError.value = msg
    return
  }
  const { payload, error: perr } = buildMcpPayload()
  if (!payload) {
    mcpDialogError.value = perr || mcpPayloadErrorFallback()
    return
  }
  mcpSaving.value = true
  try {
    if (mcpEditingId.value === null) {
      await createMcpServer(payload)
      ElMessage.success('MCP 服务器已添加')
    } else {
      await updateMcpServer(mcpEditingId.value, payload)
      ElMessage.success('MCP 服务器已更新')
    }
    mcpDialogOpen.value = false
    await loadMcpServers()
  } catch (e) {
    mcpDialogError.value = errText(e)
  } finally {
    mcpSaving.value = false
  }
}

async function testMcpRow(srv: MCPServer) {
  mcpTestingId.value = srv.id
  delete mcpRowResults[srv.id]
  try {
    mcpRowResults[srv.id] = await testMcpServer(srv.id)
  } catch (e) {
    mcpRowResults[srv.id] = { ok: false, message: errText(e), tools: [] }
  } finally {
    mcpTestingId.value = null
  }
}

function buildMcpTogglePayload(srv: MCPServer, enabled: boolean): MCPServerPayload {
  const transport = normalizeMcpTransport(srv.transport)
  if (transport === 'stdio') {
    return {
      name: srv.name,
      transport,
      command: String(srv.command ?? ''),
      args: Array.isArray(srv.args) ? srv.args.map(String) : [],
      enabled,
      timeout_seconds: srv.timeout_seconds,
    }
  }
  return {
    name: srv.name,
    url: srv.url,
    transport,
    enabled,
    timeout_seconds: srv.timeout_seconds,
  }
}

async function toggleMcp(srv: MCPServer, enabled: boolean) {
  const prev = srv.enabled
  mcpBusyId.value = srv.id
  srv.enabled = enabled
  try {
    await updateMcpServer(srv.id, buildMcpTogglePayload(srv, enabled))
    ElMessage.success(enabled ? 'MCP 服务器已启用' : 'MCP 服务器已停用')
    await loadMcpServers()
  } catch (e) {
    srv.enabled = prev
    ElMessage.error(`切换启用状态失败：${errText(e)}`)
  } finally {
    mcpBusyId.value = null
  }
}

async function confirmDeleteMcp(srv: MCPServer) {
  try {
    await ElMessageBox.confirm(`确定删除 MCP 服务器「${srv.name}」？其已保存的凭据（请求头/环境变量）也会一并删除，且无法恢复。`, '删除 MCP 服务器', {
      type: 'warning',
      confirmButtonText: '删除',
      cancelButtonText: '取消',
    })
  } catch {
    return
  }
  mcpBusyId.value = srv.id
  try {
    await deleteMcpServer(srv.id)
    delete mcpRowResults[srv.id]
    ElMessage.success('MCP 服务器已删除')
    await loadMcpServers()
  } catch (e) {
    ElMessage.error(`删除失败：${errText(e)}`)
  } finally {
    mcpBusyId.value = null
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
.group-title { margin: 16px 0 6px; font-size: 13px; color: #33475f; letter-spacing: .2px; }
.group-title:first-of-type { margin-top: 2px; }
.field-action { display: flex; align-items: center; justify-content: space-between; gap: 8px; margin: -2px 0 8px; flex-wrap: wrap; }
.dialog-actions { display: flex; align-items: center; justify-content: space-between; gap: 8px; margin-top: 12px; flex-wrap: wrap; }
.actions-right { display: flex; align-items: center; gap: 8px; margin-left: auto; }
.more-menu { position: relative; }
.more-trigger { display: inline-flex; align-items: center; gap: 4px; list-style: none; cursor: pointer; padding: 3px 8px; border: 1px solid #d7e0ec; border-radius: 9px; font-size: 12px; color: #667890; background: #fff; user-select: none; }
.more-trigger::-webkit-details-marker { display: none; }
.more-trigger:hover { background: #eef3ff; color: #2455cc; border-color: #c5d6f7; }
.more-menu[open] .more-trigger { background: #eef3ff; color: #2455cc; border-color: #c5d6f7; }
.more-list { position: absolute; right: 0; bottom: calc(100% + 4px); z-index: 5; display: flex; flex-direction: column; align-items: stretch; gap: 4px; min-width: 150px; padding: 6px; background: #fff; border: 1px solid #dde6f2; border-radius: 10px; box-shadow: 0 8px 24px -10px rgba(23, 43, 77, .35); }
.more-list button { text-align: left; white-space: nowrap; }
.prompt-footnote { margin-top: 10px; }
.mcp-row { border: 1px solid #e2e9f4; border-radius: 10px; padding: 8px 12px; margin-top: 8px; background: #fff; }
.mcp-row-head { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.mcp-row-actions { gap: 6px; }
.mcp-meta { display: flex; gap: 12px; flex-wrap: wrap; margin-top: 4px; font-size: 12px; color: #667890; }
.mcp-url { word-break: break-all; }
.mcp-toggle { display: inline-flex; align-items: center; gap: 4px; font-size: 12px; color: #667890; }
.mcp-tools { margin: 6px 0 0; padding-left: 18px; font-size: 12px; color: #33475f; }
.mcp-tools li { margin: 2px 0; word-break: break-word; }
.mcp-header-edit { display: flex; align-items: center; gap: 6px; margin-bottom: 6px; }
.mcp-header-edit input { flex: 1; min-width: 0; }
.mcp-enabled-edit { display: inline-flex; align-items: center; gap: 6px; font-size: 13px; color: #33475f; margin-top: 4px; }
.mcp-transport-badge { font-weight: 600; }
.mcp-args-edit { min-height: 84px; resize: vertical; font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; line-height: 1.45; }
.web-search-card { border: 1px solid #e2e9f4; border-radius: 10px; padding: 8px 12px; margin-top: 12px; background: #f9fbff; }
.web-search-head { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.web-search-head .group-title { margin: 4px 0; }
.web-search-desc { margin: 4px 0 2px; font-size: 13px; color: #33475f; line-height: 1.5; word-break: break-word; }
</style>
