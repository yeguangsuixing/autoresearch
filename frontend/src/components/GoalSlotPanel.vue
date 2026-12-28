<script setup lang="ts">
import { computed } from 'vue'
import ExecutionModeGuide from './ExecutionModeGuide.vue'
import { ElMessage } from 'element-plus/es/components/message/index'
import { ElDropdown, ElDropdownMenu, ElDropdownItem } from 'element-plus/es/components/dropdown/index'
import 'element-plus/theme-chalk/el-dropdown.css'
import 'element-plus/theme-chalk/el-dropdown-menu.css'
import 'element-plus/theme-chalk/el-dropdown-item.css'
import type { GoalDetail } from '../api/types'

type SlotOption = NonNullable<GoalDetail['slot_options']>[number]

const props = withDefaults(
  defineProps<{
    goal: Pick<GoalDetail, 'n' | 'slots' | 'held' | 'live' | 'gpus_per_experiment' | 'effective_concurrency'> & { execution_mode?: 'platform' | 'executor'; state?: string; archived?: boolean }
    unfreezingSlot?: number | null
    freezingSlot?: number | null
    /** 是否展示并发/槽位步进器（所有者且目标处于可调整状态；已结束的历史目标也可增减槽位） */
    canAdjust?: boolean
    /** 并发调整请求进行中：步进器按钮禁用 */
    busy?: boolean
    /** 加槽时可选的设备（CPU 与已探测 GPU 混合；旧数据可能缺省） */
    slotOptions?: SlotOption[]
  }>(),
  { unfreezingSlot: null, freezingSlot: null, canAdjust: false, busy: false, slotOptions: () => [] },
)
const emit = defineEmits<{
  (e: 'unfreeze', slot: number): void
  (e: 'freeze', slot: number): void
  /** 无设备菜单时：{delta:±1}（±1 自动选卡/CPU）；下拉选定设备后：{delta:1, device} */
  (e: 'adjust', delta: number, device?: string): void
  (e: 'change-gpus', value: number): void
  (e: 'change-execution-mode', value: 'platform' | 'executor'): void
}>()

/** 目标是否包含任意 GPU 槽位（混合槽位数组如 ["CPU","GPU 0"] 也算）：有 GPU 即按槽位管理并发 */
const hasGpuSlot = computed(() => (props.goal.slots ?? []).some((s) => String(s).startsWith('GPU')))
const gpusPerExperiment = computed(() => Math.max(1, Math.floor(Number(props.goal.gpus_per_experiment ?? 1) || 1)))
const effectiveConcurrency = computed(() => Math.max(0, Math.floor(Number(props.goal.effective_concurrency ?? props.goal.n) || 0)))
const canEditGpusPer = computed(() => props.canAdjust && hasGpuSlot.value && !props.goal.live.length)
const gpusPerOptions = computed(() => {
  const maxN = Math.max(1, Math.min(16, Math.max(props.goal.n, gpusPerExperiment.value)))
  return Array.from({ length: maxN }, (_, i) => i + 1)
})
function onGpuPerChange(e: Event) {
  const val = Math.floor(Number((e.target as HTMLSelectElement).value) || 1)
  if (val !== gpusPerExperiment.value) emit('change-gpus', val)
}

/** 执行方式：platform=平台托管（默认）/ executor=执行者 Agent 监督训练与评估（对之后派发的实验生效） */
const executionMode = computed<'platform' | 'executor'>(() => (props.goal.execution_mode === 'executor' ? 'executor' : 'platform'))
function onExecutionModeChange(e: Event) {
  const val = (e.target as HTMLSelectElement).value === 'executor' ? 'executor' : 'platform'
  if (val !== executionMode.value) emit('change-execution-mode', val)
}

/** 已结束的历史目标（已终止 / 已达成 / 已修订）：不再派发实验；仅保留增减槽位 / 并发 */
const historical = computed(() => {
  if (props.goal.archived) return true
  const st = props.goal.state
  return st !== undefined && ['已终止', '已达成', '已修订'].includes(st)
})
const canToggleExecutionMode = computed(() => props.canAdjust && !historical.value && !props.goal.live.length)
const canFreezeSlot = computed(() => !historical.value)
const canGpusPer = computed(() => canEditGpusPer.value && !historical.value)

/** 步进器文案：含 GPU 槽位显示「槽位」，纯 CPU 显示「并发」 */
const concurrencyWord = computed(() => (hasGpuSlot.value ? '槽位' : '并发'))

/** 至少保留的槽位数（与后端 _adjust_slots 的 min_slots 对齐：每实验多 GPU 时至少 gpu_per 个槽位） */
const minSlots = computed(() => (gpusPerExperiment.value > 1 ? gpusPerExperiment.value : 1))
/** 全部槽位均被冻结（非历史目标；冻结遗留不阻止历史目标减少） */
const allSlotsFrozen = computed(() => {
  if (historical.value) return false
  const n = Math.max(0, Math.floor(Number(props.goal.n) || 0))
  if (n <= 0) return false
  const held = Array.isArray(props.goal.held) ? props.goal.held : []
  const frozen = new Set(held.filter((s) => typeof s === 'number' && s >= 1 && s <= n))
  return frozen.size >= n
})
const canDecrease = computed(() => !props.busy && props.goal.n > minSlots.value && !allSlotsFrozen.value)

/** 当前不能减少槽位/并发的原因；可减少时为空字符串 */
const decreaseBlockReason = computed(() => {
  if (allSlotsFrozen.value) return '所有槽位均已冻结，请先解冻后再减少'
  if (props.goal.n <= minSlots.value) {
    return gpusPerExperiment.value > 1 ? `至少保留 ${minSlots.value} 个槽位` : '至少保留 1 个槽位'
  }
  return ''
})
const concurrencyDecreaseTitle = computed(() => decreaseBlockReason.value || concurrencyDecreaseTitleBase.value)
const concurrencyDecreaseTitleBase = computed(() =>
  hasGpuSlot.value ? '减少槽位（移除编号最大的未冻结槽位，运行中会被拒绝）' : '减少并发',
)

/** 减号点击：不可减少时不禁用按钮，而是用系统 toast 说明原因（原生 disabled 会吞掉点击） */
function onDecreaseClick() {
  if (props.busy) return
  if (!canDecrease.value) {
    ElMessage.warning(`无法减少${concurrencyWord.value}：${decreaseBlockReason.value}`)
    return
  }
  emit('adjust', -1)
}

/** 后端返回了可选设备（CPU 与 GPU 混合列表）时，加号改为下拉选择具体设备；空数组时退回旧版直接加号 */
const useDevicePicker = computed(() => props.slotOptions.length > 0)

/** 菜单项排序：CPU 在前，GPU 按序号升序 */
const sortedSlotOptions = computed<SlotOption[]>(() => {
  const isCpu = (o: SlotOption) => o.kind === 'cpu' || o.device === 'CPU'
  return [...props.slotOptions].sort((a, b) => {
    const ca = isCpu(a)
    const cb = isCpu(b)
    if (ca !== cb) return ca ? -1 : 1
    if (ca && cb) return 0
    const ia = a.index ?? Number(a.device.replace(/^GPU\s*/i, ''))
    const ib = b.index ?? Number(b.device.replace(/^GPU\s*/i, ''))
    return (Number.isFinite(ia) ? ia : 0) - (Number.isFinite(ib) ? ib : 0)
  })
})

/** 菜单中可选设备的描述：CPU / GPU / GPU / CPU */
const pickerDeviceDesc = computed(() => {
  const hasCpu = props.slotOptions.some((o) => o.kind === 'cpu' || o.device === 'CPU')
  const hasGpu = props.slotOptions.some((o) => o.kind === 'gpu' || String(o.device).startsWith('GPU'))
  if (hasCpu && hasGpu) return 'GPU / CPU'
  return hasCpu ? 'CPU' : 'GPU'
})

const concurrencyIncreaseTitle = computed(() => {
  if (!hasGpuSlot.value) {
    if (!useDevicePicker.value) return '增加并发'
    return pickerDeviceDesc.value === 'CPU' ? '增加并发（选择 CPU）' : `增加并发（选择 ${pickerDeviceDesc.value}）`
  }
  if (!useDevicePicker.value) return '增加槽位（优先使用未占用 GPU）'
  return `增加槽位（选择 ${pickerDeviceDesc.value}）`
})

/** 下拉项的可读 data-testid：优先用 GPU 序号，缺省时（CPU index=null）退回设备名 */
function slotOptionTestId(opt: { device: string; index: number | null }) {
  return 'add-slot-' + (opt.index === null || opt.index === undefined ? opt.device : opt.index)
}

/** 下拉选中具体设备后追加一个槽位 */
function onPickSlot(device: string) {
  if (props.busy) return
  emit('adjust', 1, device)
}

const rows = computed(() => {
  const { n, slots, held, live } = props.goal
  const experiments = new Map<number, any>()
  for (const exp of live) {
    const idxs = Array.isArray((exp as any).slot_indices) && (exp as any).slot_indices.length
      ? (exp as any).slot_indices
      : [exp.slot]
    for (const idx of idxs) experiments.set(Number(idx), exp)
  }
  return Array.from({ length: n }, (_, index) => {
    const slot = index + 1
    const exp = experiments.get(slot)
    return { slot, exp, device: slots?.[index] || exp?.device || 'CPU', frozen: held.includes(slot) }
  })
})
</script>

<template>
  <section aria-label="实验槽位" data-testid="goal-slot-panel">
    <p v-if="historical && canAdjust" class="muted slot-history-hint" data-testid="slot-history-hint" style="margin: 0 0 8px">
      历史目标：增减槽位 / 并发只记录调整结果，不会派发新实验（修订后重新开始或恢复时生效）。
    </p>
    <div class="slot-panel-head">
      <h3>
        实验槽位 · 共 {{ goal.n }} 个
        <template v-if="gpusPerExperiment > 1"> · 每实验 {{ gpusPerExperiment }} GPU · 可并发 {{ effectiveConcurrency }} 组</template>
        <template v-if="executionMode === 'executor'"> · 执行者 Agent 监督</template>
      </h3>
      <div v-if="canAdjust" class="row slot-stepper-bar" data-testid="slot-stepper">
        <label v-if="hasGpuSlot && !historical" class="muted slot-gpu-per" title="修改每实验占用的 GPU 数（存在运行中实验时不可改）">
          每实验
          <select
            :value="gpusPerExperiment"
            :disabled="busy || !canGpusPer"
            data-testid="goal-gpus-per-experiment"
            @change="onGpuPerChange"
          >
            <option v-for="k in gpusPerOptions" :key="'gp-' + k" :value="k">{{ k }} GPU</option>
          </select>
        </label>
        <label v-if="!historical" class="muted slot-exec-mode" title="执行者 Agent 监督：训练期间执行者会话保持，训练结束后由执行者检查状态、评估 checkpoint 并收口；平台保留轮询与兜底收口">
          执行
          <select
            :value="executionMode"
            :disabled="busy || !canToggleExecutionMode"
            data-testid="goal-execution-mode"
            @change="onExecutionModeChange"
          >
            <option value="platform">平台托管</option>
            <option value="executor">执行者监督</option>
          </select>
        </label>
        <ExecutionModeGuide
          v-if="!historical"
          :mode="executionMode"
          trigger-test-id="goal-execution-mode-guide"
          trigger-label="对比图"
        />
        <span class="slot-stepper-group">
          <span class="muted" data-testid="concurrency-label">{{ concurrencyWord }}</span>
          <span class="stepper" role="group" :aria-label="concurrencyWord + '控制'">
            <button
              class="icon-btn"
              :class="{ 'is-disabled': !canDecrease }"
              type="button"
              data-testid="concurrency-minus"
              :disabled="busy"
              :aria-disabled="!canDecrease ? 'true' : undefined"
              :title="concurrencyDecreaseTitle"
              :aria-label="concurrencyDecreaseTitle"
              @click="onDecreaseClick"
            >
              <svg viewBox="0 0 16 16" width="13" height="13" aria-hidden="true"><path fill="currentColor" d="M3 7.25h10v1.5H3z" /></svg>
            </button>
            <b data-testid="concurrency-value">{{ goal.n }}</b>
            <el-dropdown
              v-if="useDevicePicker"
              trigger="click"
              :disabled="busy"
              @command="onPickSlot"
            >
              <button class="icon-btn" type="button" data-testid="concurrency-plus" :disabled="busy" :title="concurrencyIncreaseTitle" :aria-label="concurrencyIncreaseTitle">
                <svg viewBox="0 0 16 16" width="13" height="13" aria-hidden="true"><path fill="currentColor" d="M7.25 3h1.5v4.25H13v1.5H8.75V13h-1.5V8.75H3v-1.5h4.25z" /></svg>
              </button>
              <template #dropdown>
                <el-dropdown-menu data-testid="concurrency-gpu-menu">
                  <el-dropdown-item
                    v-for="opt in sortedSlotOptions"
                    :key="opt.device"
                    :command="opt.device"
                    :data-testid="slotOptionTestId(opt)"
                  >
                    <span class="slot-choice-label">{{ opt.label }}</span>
                    <span class="slot-choice-count">当前 {{ opt.slots }} 槽</span>
                  </el-dropdown-item>
                </el-dropdown-menu>
              </template>
            </el-dropdown>
            <button v-else class="icon-btn" type="button" data-testid="concurrency-plus" :disabled="busy" :title="concurrencyIncreaseTitle" :aria-label="concurrencyIncreaseTitle" @click="emit('adjust', 1)">
              <svg viewBox="0 0 16 16" width="13" height="13" aria-hidden="true"><path fill="currentColor" d="M7.25 3h1.5v4.25H13v1.5H8.75V13h-1.5V8.75H3v-1.5h4.25z" /></svg>
            </button>
          </span>
        </span>
      </div>
    </div>
    <p v-if="goal.held.length && !historical" class="warning" role="status">
      <strong>人工冻结 {{ goal.held.length }} 个槽位</strong>
      · 人工干预停止了对应实验。冻结槽位不会自动派发新实验，需由目标所有者点击「恢复派发」。
    </p>
    <div class="slot-grid">
      <div v-for="row in rows" :key="row.slot" class="slot-card" :class="{ frozen: row.frozen }">
        <div class="slot-head">
          <b>槽 {{ row.slot }} · {{ row.device }}</b>
          <span v-if="row.frozen" class="frozen-badge">人工冻结</span>
          <button
            v-else-if="canFreezeSlot"
            class="small"
            type="button"
            :data-testid="'freeze-slot-' + row.slot"
            :disabled="freezingSlot === row.slot"
            @click="emit('freeze', row.slot)"
          >
            {{ freezingSlot === row.slot ? '冻结中…' : '冻结' }}
          </button>
        </div>
        <template v-if="row.frozen">
          <div class="slot-foot">
            <small class="frozen-note">已停止派发，等待恢复</small>
            <button
              v-if="!historical"
              class="small"
              type="button"
              :data-testid="'unfreeze-slot-' + row.slot"
              :disabled="unfreezingSlot === row.slot"
              @click="emit('unfreeze', row.slot)"
            >
              {{ unfreezingSlot === row.slot ? '解冻中…' : '解冻' }}
            </button>
          </div>
        </template>
        <template v-else-if="row.exp">
          <span>
            EXP-{{ row.exp.serial }} · {{ row.exp.stage || '阶段未上报' }} · {{ row.exp.progress }}%
            <template v-if="(row.exp.slot_indices?.length || 1) > 1"> · 占用 {{ row.exp.slot_indices.join('、') }} 槽</template>
          </span>
          <progress :aria-label="'槽 ' + row.slot + ' 实验进度'" :value="row.exp.progress" max="100" />
        </template>
        <span v-else class="muted">空闲</span>
      </div>
    </div>
  </section>
</template>

<style scoped>
.slot-panel-head {
  display: flex;
  flex-direction: column;
  align-items: stretch;
  gap: 8px;
  margin-bottom: 10px;
}
.slot-panel-head h3 { margin: 0; }
.slot-stepper-bar {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px 14px;
  padding: 6px 10px;
  border: 1px solid #e3ebf5;
  border-radius: 8px;
  background: #f8fbff;
}
.slot-gpu-per,
.slot-exec-mode {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  flex: none;
  font-size: 12px;
  white-space: nowrap;
}
.slot-gpu-per select,
.slot-exec-mode select {
  height: 26px;
  padding: 2px 6px;
  border: 1px solid #dce5ef;
  border-radius: 6px;
  background: #fff;
  font: inherit;
  font-size: 12px;
}
.slot-stepper-bar :deep(.exec-guide-trigger-wrap) { flex: none; }
.slot-stepper-group {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  flex: none;
  white-space: nowrap;
}
.slot-history-hint { font-size: 12px; }
.icon-btn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 24px;
  height: 24px;
  padding: 0;
  border: 1px solid #dce5ef;
  border-radius: 6px;
  background: #fff;
  color: #9aa7b8;
  line-height: 0;
  cursor: pointer;
}
.icon-btn:hover:not(:disabled):not(.is-disabled) {
  border-color: #b9cdf0;
  background: #f7faff;
  color: #2455cc;
}
.icon-btn:disabled { opacity: .5; cursor: default; }
.icon-btn.is-disabled { opacity: .5; color: #b7c2d0; cursor: not-allowed; }
.stepper { display: inline-flex; align-items: center; gap: 4px; }
.stepper b { min-width: 18px; text-align: center; font-size: 13px; }
.slot-choice-label { font-size: 13px; }
.slot-choice-count { margin-left: 12px; color: var(--el-text-color-secondary, #909399); font-size: 12px; }
.slot-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(min(100%, 210px), 1fr));
  gap: 8px;
}
.slot-card, .warning {
  padding: 10px 12px;
  border: 1px solid #dce5ef;
  border-radius: 8px;
  overflow-wrap: anywhere;
}
.slot-card { display: grid; align-content: start; gap: 6px; font-size: 13px; }
.slot-card.frozen {
  border-color: #efd3ac;
  background: #fffdf8;
  box-shadow: inset 3px 0 0 #e7ad55;
}
.slot-head { display: flex; align-items: center; justify-content: space-between; gap: 6px; }
.frozen-badge {
  flex: none;
  padding: 1px 7px;
  border: 1px solid #efd3ac;
  border-radius: 999px;
  background: #fff4df;
  color: #883c08;
  font-size: 11px;
  font-weight: 600;
  white-space: nowrap;
}
.frozen-note { color: #9a6a33; }
.slot-foot { display: flex; align-items: center; justify-content: space-between; gap: 6px; }
.warning { background: #fff5df; color: #883c08; border-color: #e7ad55; }
progress { width: 100%; height: 8px; accent-color: #2473cf; }
</style>