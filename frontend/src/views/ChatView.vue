<template>
  <div v-if="draft">
    <div class="between">
      <h2 style="margin: 0">
        ◈ Orbit　/　{{ draft.kind === 'modify' ? `修改项目 · ${draft.values[0] || '项目'}` : '新建项目 · 筹备对话' }}
      </h2>
      <button data-testid="chat-pause-exit" @click="router.push(draft.kind === 'modify' && draft.project_id ? `/projects/${draft.project_id}` : '/projects')">暂存退出</button>
    </div>

    <div class="chat-layout" style="margin-top: 12px">
      <section class="chat-box">
        <div ref="threadRef" class="thread" data-testid="chat-thread">
          <div v-if="draft.context_summary" class="msg" data-testid="chat-compact-note">
            <div class="who">✂ 上下文压缩</div>
            <div class="bubble">
              <small class="muted">较早的 {{ draft.summary_upto }} 条消息已自动压缩为摘要，原文仍保留在下方记录中：</small>
              <div v-html="renderMd(draft.context_summary)" />
            </div>
          </div>
          <div v-for="(m, i) in draft.messages" :key="i" class="msg" :class="{ me: m.role === 'user' }">
            <div class="who">{{ m.role === 'user' ? '我' : m.agent?.model ? `◉ Orbit · Agent · ${m.agent.model}` : '◉ Orbit · 模拟助手' }}</div>
            <div class="bubble" v-html="renderMd(m.content)" />
          </div>
        </div>
        <div class="composer">
          <div class="row" style="justify-content: space-between">
            <div class="row">
              <button class="small" type="button" @click="insertCode">代码块</button>
              <button class="small" type="button" data-testid="chat-sample" @click="fillSample">示例回答</button>
              <small>Markdown · Enter 发送 / Shift+Enter 换行</small>
            </div>
            <small v-if="draft.index >= 0">当前：{{ fields[draft.index] }}</small>
          </div>
          <textarea
            ref="inputRef"
            v-model="input"
            data-testid="chat-input"
            rows="3"
            placeholder="输入消息，或粘贴配置 / 代码…"
            style="margin-top: 6px"
            @keydown="onKeydown"
          />
          <div class="between" style="margin-top: 6px">
            <small>已配置模型时由真实 Agent 回复（失败或未配置回退内置助手）；Prompt 注入快照可在右侧查看。</small>
            <button class="primary" data-testid="chat-send" :disabled="sending || !input.trim()" @click="send">
              {{ sending ? '发送中…' : '发送 ↑' }}
            </button>
          </div>
        </div>
      </section>

      <section class="chat-side">
        <div class="between">
          <h2 style="margin: 0">项目档案　{{ draft.values.filter(Boolean).length }}/6</h2>
          <span class="tag gray">{{ draft.ready ? '资料完整' : '待补齐' }}</span>
        </div>
        <div class="row" style="margin: 8px 0">
          <button class="small" data-testid="chat-tests-btn" @click="testOpen = true">测试集 · {{ draft.tests.length }} / 追加</button>
          <button class="small" data-testid="chat-rows-btn" @click="rowsOpen = true">训练数据源 · {{ draft.rows.length }} 个目录</button>
        </div>
        <small>需登记至少一个训练数据目录。点击任意资料项，通过对话补充或更正。</small>
        <div v-for="(f, i) in fields" :key="f" class="field">
          <button class="link" style="padding: 0; font-weight: 600" :data-testid="'chat-field-' + i" @click="pickField(i)">{{ f }} ↗</button>
          <div class="field-val" :data-testid="'chat-fieldval-' + i">{{ draft.values[i] || '待补充' }}</div>
        </div>
        <hr />
        <details v-if="lastPrompt" open>
          <summary>本轮 Prompt 注入快照</summary>
          <pre class="plain" data-testid="chat-last-prompt">{{ lastPrompt }}</pre>
        </details>
        <p>
          <button
            class="primary"
            style="width: 100%"
            data-testid="chat-confirm"
            :disabled="!draft.ready || (draft.kind === 'modify' && !draft.changed) || confirming"
            @click="confirm"
          >
            {{ confirming ? '提交中…' : draft.kind === 'modify' ? '确认修改（生成新配置版本）' : '确认创建项目' }}
          </button>
        </p>
        <small v-if="draft.kind === 'modify'">已有目标继续沿用原配置版本；新目标使用修改后的版本。</small>
        <small v-else>默认私有，可在项目中心共享到企业。</small>
        <p v-if="error" class="failure-box" role="alert" data-testid="chat-error">{{ error }}</p>
      </section>
    </div>

    <DatasetEditorDialog v-model="rowsOpen" :rows="draft.rows" mode="draft" :target-id="draft.id" @saved="onRowsSaved" />

    <el-dialog v-model="testOpen" title="追加独立测试集" width="min(460px, 96vw)">
      <div class="row">
        <span v-for="(t, i) in draft.tests" :key="t[0]" class="tag gray">T{{ i + 1 }} · {{ t[0] }}</span>
      </div>
      <label>测试集名称<input v-model.trim="testName" data-testid="chat-test-name" placeholder="例如 噪声场景" /></label>
      <label>独立目录<input v-model.trim="testPath" data-testid="chat-test-path" placeholder="例如 /data/test_noise" /></label>
      <p style="font-size: 12px" class="muted">仅追加；不覆盖既有集合、指标或历史实验。</p>
      <p v-if="testError" class="failure-box" role="alert" data-testid="chat-test-error">{{ testError }}</p>
      <div class="between">
        <small>追加后写入草稿，确认项目后生效。</small>
        <button class="primary" data-testid="chat-test-save" :disabled="testBusy" @click="addTest">追加到草稿</button>
      </div>
    </el-dialog>
  </div>
  <div v-else class="empty">{{ loading ? '加载对话草稿中…' : error || '草稿不存在' }}</div>
</template>

<script setup lang="ts">
import { nextTick, onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage } from 'element-plus/es/components/message/index'
import MarkdownIt from 'markdown-it'
import { api } from '../api/client'
import DatasetEditorDialog from '../components/DatasetEditorDialog.vue'
import { errText } from '../utils/format'

const route = useRoute()
const router = useRouter()
const md = MarkdownIt({ html: false, breaks: true })
const fields = ['项目名称', '研究任务', '运行环境', '数据与划分', '指标', '执行与约束']

const draft = ref<any>(null)
const loading = ref(true)
const error = ref('')
const input = ref('')
const sending = ref(false)
const confirming = ref(false)
const lastPrompt = ref('')
const rowsOpen = ref(false)
const testOpen = ref(false)
const testName = ref('')
const testPath = ref('')
const testError = ref('')
const testBusy = ref(false)
const threadRef = ref<HTMLElement | null>(null)
const inputRef = ref<HTMLTextAreaElement | null>(null)

function renderMd(text: string) {
  return md.render(text || '')
}

async function load() {
  loading.value = true
  error.value = ''
  try {
    draft.value = await api.get(`/projects/chat-drafts/${route.params.draftId}`)
    await scrollBottom()
  } catch (e) {
    error.value = errText(e)
  } finally {
    loading.value = false
  }
}

async function scrollBottom() {
  await nextTick()
  if (threadRef.value) threadRef.value.scrollTop = threadRef.value.scrollHeight
}

function onKeydown(e: KeyboardEvent) {
  if (e.key === 'Enter' && !e.shiftKey && !(e as any).isComposing) {
    e.preventDefault()
    send()
  }
}

async function send() {
  const text = input.value.trim()
  if (!text || sending.value || !draft.value) return
  sending.value = true
  error.value = ''
  try {
    const res = await api.post(`/projects/chat-drafts/${draft.value.id}/messages`, { text })
    lastPrompt.value = res.last_prompt || ''
    delete res.last_prompt
    draft.value = res
    input.value = ''
    await scrollBottom()
    if (draft.value.index >= 0) inputRef.value?.focus()
  } catch (e) {
    error.value = errText(e)
  } finally {
    sending.value = false
  }
}

function pickField(i: number) {
  input.value = `${fields[i]}：`
  inputRef.value?.focus()
}

function fillSample() {
  const i = draft.value?.index ?? 0
  const samples: Record<number, string> = {
    0: '声学实验项目 A',
    1: draft.value?.values?.[1]?.match(/声|音|降噪/) ? '语音降噪' : 'CNN 图像分类',
    2: 'CPU · Python 3.11',
    3: '自动生成，训练/验证/测试 8:1:1',
    4: draft.value?.values?.[1]?.match(/声|音|降噪/) ? 'PESQ、STOI、RTF' : '准确率、F1、延迟',
    5: '仅调整训练代码，不修改测试集',
  }
  const idx = i >= 0 ? i : 0
  input.value = samples[idx] || 'CPU 8 核'
  inputRef.value?.focus()
}

function insertCode() {
  const el = inputRef.value
  if (!el) return
  input.value += '\n```bash\n\n```\n'
  el.focus()
}

function onRowsSaved(res: any) {
  draft.value = res
}

async function addTest() {
  testError.value = ''
  if (!testName.value || !testPath.value) {
    testError.value = '名称和路径不能为空'
    return
  }
  testBusy.value = true
  try {
    draft.value = await api.post(`/projects/chat-drafts/${draft.value.id}/tests`, { name: testName.value, path: testPath.value })
    testName.value = ''
    testPath.value = ''
    testOpen.value = false
    await scrollBottom()
  } catch (e) {
    testError.value = errText(e)
  } finally {
    testBusy.value = false
  }
}

async function confirm() {
  if (!draft.value) return
  confirming.value = true
  error.value = ''
  try {
    const res = await api.post(`/projects/chat-drafts/${draft.value.id}/confirm`, {})
    ElMessage.success(draft.value.kind === 'modify' ? '项目已更新为新配置版本' : '项目创建成功')
    await router.push(`/projects/${res.id}`)
  } catch (e) {
    error.value = errText(e)
  } finally {
    confirming.value = false
  }
}

onMounted(load)
</script>
