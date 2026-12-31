<template>
  <section v-if="goal.mine" class="panel goal-selfcheck-panel" data-testid="goal-selfcheck-panel" style="margin-top: 14px">
    <div class="row" style="justify-content: space-between; align-items: center; gap: 12px">
      <div>
        <strong>◈ 协调者自动自检</strong>
        <div class="muted" style="margin-top: 4px">协调者对话空闲超过 30 分钟时，平台自动发送一条自检消息，让协调者检查实验是否正常、是否需要停止或新派实验。</div>
      </div>
      <button
        type="button"
        class="small"
        :class="{ on: selfcheckOn }"
        data-testid="goal-selfcheck-toggle"
        :disabled="selfcheckSaving"
        :aria-pressed="selfcheckOn"
        @click="toggleSelfcheck"
      >{{ selfcheckOn ? '已开启' : '已关闭' }}</button>
    </div>
    <p v-if="selfcheckError" class="failure-box" role="alert" data-testid="goal-selfcheck-error" style="margin-top: 8px">{{ selfcheckError }}</p>
  </section>

  <section v-if="goal.mine" class="panel goal-continue-opt-panel" data-testid="goal-continue-opt-panel" style="margin-top: 14px">
    <div class="row" style="justify-content: space-between; align-items: center; gap: 12px; flex-wrap: wrap">
      <div>
        <strong>◈ 目标持续优化</strong>
        <div class="muted" style="margin-top: 4px">
          仅「研究中」的目标生效：开启后，即使已达到预设指标与目标条件也不结束研究，继续派发实验追求更好的结果，直到手动终止或关闭此选项；关闭后（或目标不在研究中）达到预设指标会按原规则进入达标收尾并结束。
          <template v-if="continueOptimizingOn && goal.state !== '研究中'">当前状态「{{ goal.state }}」，持续优化暂不生效。</template>
          <template v-if="goal.target_met">当前最佳<b data-testid="goal-continue-opt-target-met">已达标</b>。</template>
        </div>
      </div>
      <button
        type="button"
        class="small"
        :class="{ on: continueOptimizingOn }"
        data-testid="goal-continue-opt-toggle"
        :disabled="continueOptimizingSaving || !continueOptimizingEditable"
        :aria-pressed="continueOptimizingOn"
        @click="toggleContinueOptimizing"
      >{{ continueOptimizingOn ? '已开启' : '已关闭' }}</button>
    </div>
    <p v-if="!continueOptimizingEditable" class="muted" data-testid="goal-continue-opt-readonly" style="margin-top: 6px">目标当前状态不可修改该选项（仅待开始 / 研究中 / 已暂停可切换）。</p>
    <p v-else-if="continueOptimizingOn && !continueOptimizingActive" class="muted" data-testid="goal-continue-opt-inactive" style="margin-top: 6px">持续优化仅在目标状态为「研究中」时生效，当前状态「{{ goal.state }}」下不会持续优化。</p>
    <p v-if="continueOptimizingError" class="failure-box" role="alert" data-testid="goal-continue-opt-error" style="margin-top: 8px">{{ continueOptimizingError }}</p>
  </section>

  <section v-if="goal.mine" class="panel goal-ask-timeout-panel" data-testid="goal-ask-timeout-panel" style="margin-top: 14px">
    <div class="row" style="justify-content: space-between; align-items: center; gap: 12px; flex-wrap: wrap">
      <div>
        <strong>◈ 提问超时自动继续</strong>
        <div class="muted" style="margin-top: 4px">
          协调者通过提问工具提问后，超过设定时间无人回答，平台会告知协调者「提问超时」并让它按自己的思路自助继续，避免阻塞实验；设为 0 表示关闭（一直等待人工回答）。当前生效：<b data-testid="goal-ask-timeout-effective">{{ askTimeoutText }}</b>
        </div>
      </div>
      <button
        type="button"
        class="small"
        data-testid="goal-ask-timeout-edit"
        @click="openAskTimeoutDialog"
      >编辑</button>
    </div>
  </section>

  <section v-if="goal.mine" class="panel goal-subagent-limit-panel" data-testid="goal-subagent-limit-panel" style="margin-top: 14px">
    <div class="row" style="justify-content: space-between; align-items: center; gap: 12px; flex-wrap: wrap">
      <div>
        <strong>◈ 子 Agent 并发上限</strong>
        <div class="muted" style="margin-top: 4px">
          协调者可同时运行的子 Agent 数量上限（1–10，默认 {{ SUBAGENT_LIMIT_DEFAULT }}）。当前生效：<b data-testid="goal-subagent-limit-effective">{{ subagentLimitEffective }}</b><template v-if="subagentRunningText"> · {{ subagentRunningText }}</template>
        </div>
      </div>
      <button
        type="button"
        class="small"
        data-testid="goal-subagent-limit-edit"
        @click="openSubagentLimitDialog"
      >编辑</button>
    </div>
  </section>

  <el-dialog
    v-model="askTimeoutOpen"
    title="提问超时自动继续"
    width="min(520px, 96vw)"
    data-testid="goal-ask-timeout-dialog"
    @closed="askTimeoutError = ''"
  >
    <form @submit.prevent="saveAskTimeout">
      <p class="muted" style="margin-top: 0">
        协调者通过提问工具提问后，超过设定时间无人回答，平台会告知协调者「提问超时」并让它按自己的思路自助继续，避免阻塞实验；设为 0 表示关闭（一直等待人工回答）。
      </p>
      <label style="display: block">
        超时时间（分钟，0 表示关闭，最多 {{ ASK_TIMEOUT_MAX }} 分钟）
        <div class="row" style="gap: 8px; align-items: center; margin-top: 6px">
          <input
            v-model="askTimeoutInput"
            type="number"
            min="0"
            :max="ASK_TIMEOUT_MAX"
            step="1"
            inputmode="numeric"
            style="width: 120px"
            data-testid="goal-ask-timeout-input"
            :disabled="askTimeoutSaving"
            @change="loadAskTimeoutPreview"
          />
          <small class="muted">分钟</small>
        </div>
      </label>
      <p v-if="askTimeoutError" class="failure-box" role="alert" data-testid="goal-ask-timeout-error" style="margin-top: 8px">{{ askTimeoutError }}</p>
      <details class="ask-timeout-preview" data-testid="goal-ask-timeout-preview" style="margin-top: 10px">
        <summary>超时后发给 Agent 的 Prompt 预览</summary>
        <small class="muted">示例问题「是否继续派发第 10 个实验？」，实际会替换为协调者当时提出的问题与已等待分钟数。</small>
        <p v-if="askTimeoutPreviewLoading && !askTimeoutPreviewText" class="muted">加载预览中…</p>
        <pre v-else-if="askTimeoutPreviewEnabled" data-testid="goal-ask-timeout-preview-text">{{ askTimeoutPreviewText }}</pre>
        <p v-else class="muted" data-testid="goal-ask-timeout-preview-disabled">已关闭（0 分钟）：超时后不会发送任何消息，协调者会一直等待人工回答。</p>
      </details>
      <div class="row" style="justify-content: flex-end; margin-top: 12px">
        <button type="button" class="small" data-testid="goal-ask-timeout-cancel" :disabled="askTimeoutSaving" @click="askTimeoutOpen = false">取消</button>
        <button type="button" class="small primary" data-testid="goal-ask-timeout-save" :disabled="askTimeoutSaving" @click="saveAskTimeout">{{ askTimeoutSaving ? '保存中…' : '保存' }}</button>
      </div>
    </form>
  </el-dialog>

  <el-dialog
    v-model="subagentLimitOpen"
    title="子 Agent 并发上限"
    width="min(440px, 96vw)"
    data-testid="goal-subagent-limit-dialog"
    @closed="subagentLimitError = ''"
  >
    <form @submit.prevent="saveSubagentLimit">
      <p class="muted" style="margin-top: 0">
        协调者可同时运行的子 Agent 数量上限（{{ SUBAGENT_LIMIT_MIN }}–{{ SUBAGENT_LIMIT_MAX }}，默认 {{ SUBAGENT_LIMIT_DEFAULT }}）。
        <template v-if="subagentRunningText">当前{{ subagentRunningText }}。</template>
      </p>
      <label style="display: block">
        并发上限
        <div class="row" style="gap: 8px; align-items: center; margin-top: 6px">
          <input
            v-model="subagentLimitInput"
            type="number"
            :min="SUBAGENT_LIMIT_MIN"
            :max="SUBAGENT_LIMIT_MAX"
            step="1"
            inputmode="numeric"
            style="width: 100px"
            data-testid="goal-subagent-limit-input"
            :disabled="subagentLimitSaving"
          />
          <small class="muted">个</small>
        </div>
      </label>
      <p v-if="subagentLimitError" class="failure-box" role="alert" data-testid="goal-subagent-limit-error" style="margin-top: 8px">{{ subagentLimitError }}</p>
      <div class="row" style="justify-content: flex-end; margin-top: 12px">
        <button type="button" class="small" data-testid="goal-subagent-limit-cancel" :disabled="subagentLimitSaving" @click="subagentLimitOpen = false">取消</button>
        <button type="button" class="small primary" data-testid="goal-subagent-limit-save" :disabled="subagentLimitSaving" @click="saveSubagentLimit">{{ subagentLimitSaving ? '保存中…' : '保存' }}</button>
      </div>
    </form>
  </el-dialog>

  <section v-if="goal.mine" class="panel goal-subagents-panel" data-testid="goal-subagents-panel" style="margin-top: 14px">
    <div class="row" style="justify-content: space-between; align-items: center; gap: 12px; flex-wrap: wrap">
      <div>
        <strong>◈ 子 Agent</strong>
        <div class="muted" style="margin-top: 4px" data-testid="goal-subagents-summary">{{ subagentListSummary }}</div>
      </div>
      <button
        type="button"
        class="small"
        data-testid="goal-subagents-refresh"
        :disabled="subagentListLoading"
        @click="loadSubagentList()"
      >{{ subagentListLoading ? '刷新中…' : '刷新' }}</button>
    </div>

    <div v-if="subagentListError" class="failure-box subagent-list-alert" role="alert" data-testid="goal-subagents-error" style="margin-top: 8px">
      <span>加载失败：{{ subagentListError }}</span>
      <button type="button" class="small" data-testid="goal-subagents-reload" :disabled="subagentListLoading" @click="loadSubagentList()">
        {{ subagentListLoading ? '加载中…' : '重试' }}
      </button>
    </div>

    <div v-if="subagentListLoading && !subagentList.length" class="empty" data-testid="goal-subagents-loading" style="margin-top: 8px">加载子 Agent 中…</div>
    <div v-else-if="!subagentListError && !subagentList.length" class="empty" data-testid="goal-subagents-empty" style="margin-top: 8px">还没有子 Agent</div>
    <div v-else-if="subagentList.length" class="subagent-list" data-testid="goal-subagents-list" style="margin-top: 8px">
      <div
        v-for="s in subagentList"
        :key="s.id"
        class="subagent-list-item"
        :class="{ active: isSubagentActive(s) }"
        data-testid="goal-subagent-item"
        :data-id="s.id"
        :data-status="s.status"
      >
        <button type="button" class="subagent-list-open" data-testid="goal-subagent-open" @click="emit('open-subagent', s.id)">
          <span class="subagent-list-head">
            <b class="subagent-list-id">#{{ s.id }}</b>
            <span class="subagent-list-title" data-testid="goal-subagent-title">{{ subagentDisplayTitle(s) }}</span>
            <span v-if="subagentModeLabel(s.mode)" class="subagent-list-tag subagent-list-mode" data-testid="goal-subagent-mode">{{ subagentModeLabel(s.mode) }}</span>
            <span class="subagent-list-tag" :class="subagentPermissionClass(s.writable)" data-testid="goal-subagent-permission">{{ subagentPermissionLabel(s.writable) }}</span>
            <span class="subagent-list-tag" :class="subagentStatusClass(s.status)" data-testid="goal-subagent-status">{{ subagentStatusLabel(s.status) }}</span>
          </span>
          <span class="subagent-list-meta">
            <small v-if="subagentListTime(s)" class="muted" data-testid="goal-subagent-time">{{ subagentListTime(s) }}</small>
            <small v-if="isSubagentActive(s) && s.events_count !== undefined && s.events_count !== null" class="muted" data-testid="goal-subagent-events">{{ s.events_count }} 条事件</small>
          </span>
        </button>
      </div>
    </div>
  </section>

  <template v-if="goal.mine && (goal.state === '待开始' || canArchive)">
    <hr style="border: 0; border-top: 1px solid #e6edf7; margin: 24px 0 10px" />
    <div class="row goal-danger-actions" data-testid="goal-danger-actions">
      <small class="muted">危险操作：删除或归档目标不可撤销</small>
      <button v-if="goal.state === '待开始'" class="danger" data-testid="btn-delete-goal" :disabled="busy" @click="emit('delete')">删除目标</button>
      <button v-if="canArchive" class="small" data-testid="btn-archive-goal" :disabled="busy" @click="emit('archive')">归档目标</button>
    </div>
  </template>
</template>

<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import { ElMessage } from 'element-plus/es/components/message/index'
import { api } from '../api/client'
import type { GoalDetail, Subagent, SubagentListResult } from '../api/types'
import { errText, fmtDateTime } from '../utils/format'
import { useLatestRequest } from '../utils/useLatestRequest'
import { usePolling } from '../utils/usePolling'
import {
  isSubagentActive,
  sortSubagents,
  subagentDisplayTitle,
  subagentModeLabel,
  subagentPermissionClass,
  subagentPermissionLabel,
  subagentStatusClass,
  subagentStatusLabel,
} from '../utils/subagent'

const props = defineProps<{
  /** 当前目标详情（属主判断、自检/超时/并发上限/列表配置；内部直接写入字段，保持原有响应式语义） */
  goal: GoalDetail
  /** 父页面忙碌态（危险操作按钮禁用） */
  busy?: boolean
}>()

const emit = defineEmits<{
  /** 点击子 Agent 列表条目：打开子 Agent 详情弹窗 */
  (e: 'open-subagent', id: number): void
  /** 点击「删除目标」 */
  (e: 'delete'): void
  /** 点击「归档目标」 */
  (e: 'archive'): void
}>()

const route = useRoute()

/* ---------- 协调者自动自检开关 ---------- */

const selfcheckSaving = ref(false)
const selfcheckError = ref('')
const selfcheckOn = computed(() => props.goal?.selfcheck_enabled !== false)

async function toggleSelfcheck() {
  const g = props.goal
  if (!g || selfcheckSaving.value) return
  const prev = g.selfcheck_enabled
  const next = !selfcheckOn.value
  selfcheckError.value = ''
  selfcheckSaving.value = true
  g.selfcheck_enabled = next
  try {
    const res = await api.put<GoalDetail>(`/goals/${g.id}/selfcheck`, { enabled: next })
    const saved = res && typeof res === 'object' && 'selfcheck_enabled' in res ? res.selfcheck_enabled !== false : next
    if (props.goal?.id === g.id) g.selfcheck_enabled = saved
  } catch (e) {
    g.selfcheck_enabled = prev
    selfcheckError.value = errText(e)
  } finally {
    selfcheckSaving.value = false
  }
}

/* ---------- 目标持续优化开关 ---------- */

const CONTINUE_OPT_EDITABLE_STATES = ['待开始', '研究中', '已暂停']
const continueOptimizingSaving = ref(false)
const continueOptimizingError = ref('')
const continueOptimizingOn = computed(() => props.goal?.continue_optimizing === true)
/** 持续优化仅在「研究中」生效：非研究中的目标即使开关为开启也不执行持续优化 */
const continueOptimizingActive = computed(() => continueOptimizingOn.value && props.goal?.state === '研究中')
const continueOptimizingEditable = computed(() => {
  const g = props.goal
  return !!g && !g.archived && CONTINUE_OPT_EDITABLE_STATES.includes(g.state)
})

async function toggleContinueOptimizing() {
  const g = props.goal
  if (!g || continueOptimizingSaving.value || !continueOptimizingEditable.value) return
  const prev = g.continue_optimizing
  const next = !continueOptimizingOn.value
  continueOptimizingError.value = ''
  continueOptimizingSaving.value = true
  g.continue_optimizing = next
  try {
    const res = await api.put<GoalDetail>(`/goals/${g.id}/continue-optimizing`, { enabled: next })
    const saved = res && typeof res === 'object' && 'continue_optimizing' in res ? res.continue_optimizing === true : next
    if (props.goal?.id === g.id) g.continue_optimizing = saved
  } catch (e) {
    g.continue_optimizing = prev
    continueOptimizingError.value = errText(e)
  } finally {
    continueOptimizingSaving.value = false
  }
}

/* ---------- 提问超时自动继续 ---------- */

const ASK_TIMEOUT_DEFAULT = 10
const ASK_TIMEOUT_MAX = 1440
const askTimeoutInput = ref(String(ASK_TIMEOUT_DEFAULT))
const askTimeoutSaving = ref(false)
const askTimeoutError = ref('')
const askTimeoutOpen = ref(false)

/** 打开弹窗：以当前生效值回填输入框并拉取对应预览 */
function openAskTimeoutDialog() {
  askTimeoutError.value = ''
  askTimeoutInput.value = String(askTimeoutEffective.value)
  askTimeoutOpen.value = true
  void loadAskTimeoutPreview()
}

function normalizeAskTimeout(value: any): number {
  const n = Number(value)
  if (!Number.isFinite(n)) return ASK_TIMEOUT_DEFAULT
  const i = Math.trunc(n)
  return i >= 0 && i <= ASK_TIMEOUT_MAX ? i : ASK_TIMEOUT_DEFAULT
}

const askTimeoutEffective = computed(() => normalizeAskTimeout(props.goal?.ask_timeout_minutes))
const askTimeoutText = computed(() => (askTimeoutEffective.value > 0 ? `${askTimeoutEffective.value} 分钟` : '已关闭'))

const askTimeoutPreviewText = ref('')
const askTimeoutPreviewEnabled = ref(true)
const askTimeoutPreviewLoading = ref(false)
let askTimeoutPreviewSeq = 0

async function loadAskTimeoutPreview() {
  const g = props.goal
  if (!g) return
  const raw = String(askTimeoutInput.value ?? '').trim()
  const n = Number(raw)
  const minutes = raw && Number.isFinite(n) && Number.isInteger(n) && n >= 0 && n <= ASK_TIMEOUT_MAX ? n : askTimeoutEffective.value
  const seq = ++askTimeoutPreviewSeq
  if (minutes <= 0) {
    askTimeoutPreviewEnabled.value = false
    askTimeoutPreviewText.value = ''
    return
  }
  askTimeoutPreviewLoading.value = true
  try {
    const res = await api.get<{ minutes: number; enabled: boolean; text: string }>(`/goals/${g.id}/ask-timeout/preview?minutes=${minutes}`)
    if (seq !== askTimeoutPreviewSeq) return
    askTimeoutPreviewEnabled.value = res?.enabled !== false
    askTimeoutPreviewText.value = String(res?.text || '')
  } catch {
    if (seq !== askTimeoutPreviewSeq) return
    // 预览失败不影响配置保存，保留已有文本
  } finally {
    if (seq === askTimeoutPreviewSeq) askTimeoutPreviewLoading.value = false
  }
}

watch(
  () => props.goal?.ask_timeout_minutes,
  (val) => {
    // 弹窗打开时不回填，避免周期刷新覆盖用户正在编辑的输入
    if (askTimeoutOpen.value) return
    askTimeoutInput.value = String(normalizeAskTimeout(val))
  },
  { immediate: true },
)
watch(
  () => props.goal?.id,
  (id, prev) => {
    if (id === prev) return
    askTimeoutError.value = ''
    askTimeoutOpen.value = false
    askTimeoutInput.value = String(normalizeAskTimeout(props.goal?.ask_timeout_minutes))
  },
)

async function saveAskTimeout() {
  const g = props.goal
  if (!g || askTimeoutSaving.value) return
  const raw = String(askTimeoutInput.value ?? '').trim()
  const n = Number(raw)
  if (!raw || !Number.isFinite(n) || !Number.isInteger(n) || n < 0 || n > ASK_TIMEOUT_MAX) {
    askTimeoutError.value = `超时时间需为 0–${ASK_TIMEOUT_MAX} 之间的整数分钟（0 表示关闭）`
    return
  }
  askTimeoutError.value = ''
  askTimeoutSaving.value = true
  try {
    const res = await api.put<GoalDetail>(`/goals/${g.id}/ask-timeout`, { minutes: n })
    const saved = normalizeAskTimeout(res && typeof res === 'object' && 'ask_timeout_minutes' in res ? res.ask_timeout_minutes : n)
    askTimeoutInput.value = String(saved)
    if (props.goal?.id === g.id) props.goal.ask_timeout_minutes = saved
    askTimeoutOpen.value = false
    ElMessage.success(saved > 0 ? `提问超时已设为 ${saved} 分钟` : '提问超时已关闭')
  } catch (e) {
    askTimeoutError.value = errText(e)
  } finally {
    askTimeoutSaving.value = false
  }
}

/* ---------- 子 Agent 并发上限配置 ---------- */

const SUBAGENT_LIMIT_DEFAULT = 3
const SUBAGENT_LIMIT_MIN = 1
const SUBAGENT_LIMIT_MAX = 10
const subagentLimitInput = ref(String(SUBAGENT_LIMIT_DEFAULT))
const subagentLimitSaving = ref(false)
const subagentLimitError = ref('')
const subagentLimitOpen = ref(false)

/** 打开弹窗：以当前生效值回填输入框 */
function openSubagentLimitDialog() {
  subagentLimitError.value = ''
  subagentLimitInput.value = String(subagentLimitEffective.value)
  subagentLimitOpen.value = true
}

function normalizeSubagentLimit(value: any): number {
  const n = Number(value)
  if (!Number.isFinite(n)) return SUBAGENT_LIMIT_DEFAULT
  const i = Math.trunc(n)
  return i >= SUBAGENT_LIMIT_MIN && i <= SUBAGENT_LIMIT_MAX ? i : SUBAGENT_LIMIT_DEFAULT
}

/** 当前生效的子 Agent 并发上限（后端未返回时按默认 3 展示） */
const subagentLimitEffective = computed(() => normalizeSubagentLimit(props.goal?.subagent_max_parallel))

const subagentRunningText = computed(() => {
  const raw = props.goal?.subagent_running
  if (raw === null || raw === undefined) return ''
  const n = Number(raw)
  return Number.isFinite(n) && n >= 0 ? `运行中 ${n} 个` : ''
})

// 目标刷新时同步后端返回的生效值；弹窗打开时不回填，避免周期刷新覆盖用户正在编辑的输入
watch(
  () => props.goal?.subagent_max_parallel,
  (val) => {
    if (subagentLimitOpen.value) return
    subagentLimitInput.value = String(normalizeSubagentLimit(val))
  },
  { immediate: true },
)
watch(
  () => props.goal?.id,
  (id, prev) => {
    if (id === prev) return
    subagentLimitError.value = ''
    subagentLimitOpen.value = false
    subagentLimitInput.value = String(normalizeSubagentLimit(props.goal?.subagent_max_parallel))
  },
)

async function saveSubagentLimit() {
  const g = props.goal
  if (!g || subagentLimitSaving.value) return
  const raw = String(subagentLimitInput.value ?? '').trim()
  const n = Number(raw)
  if (!raw || !Number.isFinite(n) || !Number.isInteger(n) || n < SUBAGENT_LIMIT_MIN || n > SUBAGENT_LIMIT_MAX) {
    subagentLimitError.value = `子 Agent 并发上限需为 ${SUBAGENT_LIMIT_MIN}–${SUBAGENT_LIMIT_MAX} 之间的整数`
    return
  }
  subagentLimitError.value = ''
  subagentLimitSaving.value = true
  try {
    const res = await api.put<{ max_parallel: number }>(`/goals/${g.id}/subagent-settings`, { max_parallel: n })
    const savedRaw = Number(res?.max_parallel)
    const saved = Number.isFinite(savedRaw) && savedRaw >= SUBAGENT_LIMIT_MIN && savedRaw <= SUBAGENT_LIMIT_MAX ? savedRaw : n
    subagentLimitInput.value = String(saved)
    if (props.goal?.id === g.id) props.goal.subagent_max_parallel = saved
    subagentLimitOpen.value = false
    ElMessage.success('子 Agent 并发上限已保存')
  } catch (e) {
    subagentLimitError.value = errText(e)
  } finally {
    subagentLimitSaving.value = false
  }
}

/* ---------- 目标详情页：子 Agent 列表面板 ---------- */

const SUBAGENT_LIST_LIMIT = 20
const SUBAGENT_LIST_POLL_MS = 5000
const subagentList = ref<Subagent[]>([])
const subagentListLoading = ref(false)
const subagentListError = ref('')
/** 子 Agent 列表请求：同目标在飞时跳过；切换目标/卸载时取消并丢弃过期响应 */
const subagentListReq = useLatestRequest<{ res: SubagentListResult }>({
  inFlightKey: () => {
    const g = props.goal
    return g && g.mine ? String(g.id) : null
  },
})
/** 存在运行中子 Agent 时每 5 秒轮询（immediate=false：加载完成后由 sync 启动，首次触发在 5 秒后） */
const subagentListPoll = usePolling(() => loadSubagentList(true), {
  interval: SUBAGENT_LIST_POLL_MS,
  immediate: false,
})

const subagentListRunningCount = computed(() => subagentList.value.filter((s) => String(s.status || '').trim() === 'running').length)
const subagentListSummary = computed(() => `运行中 ${subagentListRunningCount.value} · 最近 ${subagentList.value.length} 个`)

function subagentListTime(s: Subagent): string {
  const t = fmtDateTime(s.last_event_at || s.updated_at || s.created_at)
  return t ? `最近 ${t}` : ''
}

/** 按当前列表同步轮询状态：有活跃项则重新按 5 秒计时，否则停止 */
function syncSubagentListPoll() {
  const g = props.goal
  if (!g || !g.mine || !subagentList.value.some((s) => isSubagentActive(s))) {
    subagentListPoll.stop()
    return
  }
  subagentListPoll.restart()
}

function resetSubagentListState() {
  subagentListPoll.stop()
  subagentListReq.cancel()
  subagentList.value = []
  subagentListLoading.value = false
  subagentListError.value = ''
}

async function loadSubagentList(silent = false) {
  const g = props.goal
  if (!g || !g.mine || !g.id) return
  const gid = g.id
  if (Number(route.params.id) !== gid) return
  const showLoading = !silent || !subagentList.value.length
  try {
    const out = await subagentListReq.run(async () => {
      if (showLoading) subagentListLoading.value = true
      const res = await api.get<SubagentListResult>(`/goals/${gid}/subagents?limit=${SUBAGENT_LIST_LIMIT}`)
      return { res }
    })
    // null = 同目标已有请求在飞被跳过 / 已被取消或被新请求取代：不触碰状态，交由在飞请求或 reset 收尾
    if (!out) return
    if (props.goal?.id !== gid || !props.goal.mine) {
      subagentListLoading.value = false
      return
    }
    const raw = Array.isArray(out.res?.items) ? out.res.items : []
    subagentList.value = sortSubagents(raw as Subagent[])
    subagentListError.value = ''
    subagentListLoading.value = false
    syncSubagentListPoll()
  } catch (e) {
    if (props.goal?.id !== gid) {
      subagentListLoading.value = false
      return
    }
    // 保留上次已有列表，仅展示错误条
    subagentListError.value = errText(e)
    subagentListLoading.value = false
    syncSubagentListPoll()
  }
}

const canArchive = computed(() => {
  const g = props.goal
  return !!g && !g.archived && ['已终止', '已达成', '受阻'].includes(g.state)
})

// 首次挂载（含切换目标后重新挂载）由面板自行拉取当前目标的子 Agent 列表
// 卸载时 usePolling / useLatestRequest 随组件作用域自动 stop / cancel
onMounted(() => {
  if (props.goal?.mine) void loadSubagentList()
})

defineExpose({
  /** 切换目标 / 重新初始化：清空子 Agent 列表并清理旧定时器 */
  resetSubagentList: () => resetSubagentListState(),
  /** 拉取子 Agent 列表（silent=true 为后台静默刷新） */
  loadSubagentList: (silent = false) => loadSubagentList(silent),
})
</script>

<style scoped>
.goal-ask-timeout-panel .ask-timeout-preview summary { cursor: pointer; color: #32588c; font-size: 12.5px; }
.goal-ask-timeout-panel .ask-timeout-preview pre { margin: 6px 0 0; padding: 8px 10px; background: #f7faff; border: 1px solid #e2e9f4; border-radius: 8px; white-space: pre-wrap; word-break: break-word; font-size: 12px; line-height: 1.6; max-height: 260px; overflow: auto; }
.goal-danger-actions { margin-top: 0; }
</style>
