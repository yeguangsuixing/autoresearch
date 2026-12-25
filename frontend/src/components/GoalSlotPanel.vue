<script setup lang="ts">
import { computed } from 'vue'
import { ElDropdown, ElDropdownMenu, ElDropdownItem } from 'element-plus/es/components/dropdown/index'
import 'element-plus/theme-chalk/el-dropdown.css'
import 'element-plus/theme-chalk/el-dropdown-menu.css'
import 'element-plus/theme-chalk/el-dropdown-item.css'
import type { GoalDetail } from '../api/types'

type SlotOption = NonNullable<GoalDetail['slot_options']>[number]

const props = withDefaults(
  defineProps<{
    goal: Pick<GoalDetail, 'n' | 'slots' | 'held' | 'live'>
    unfreezingSlot?: number | null
    freezingSlot?: number | null
    /** 是否展示并发/槽位步进器（仅所有者且目标处于可调整状态时为 true） */
    canAdjust?: boolean
    /** 并发调整请求进行中：步进器按钮禁用 */
    busy?: boolean
    /** 加槽时可选的 GPU 设备；CPU 目标为空数组，旧数据可能缺省 */
    slotOptions?: SlotOption[]
  }>(),
  { unfreezingSlot: null, freezingSlot: null, canAdjust: false, busy: false, slotOptions: () => [] },
)
const emit = defineEmits<{
  (e: 'unfreeze', slot: number): void
  (e: 'freeze', slot: number): void
  /** CPU：并发 −/+ 直接发 changeConcurrency(±1)；GPU：＋直接 {delta:1} 或下拉选卡后 {delta:1, device} */
  (e: 'adjust', delta: number, device?: string): void
}>()

/** 目标是否按 GPU 槽位管理并发：slots 非空即视为槽位模式 */
const hasSlotMode = computed(() => (props.goal.slots?.length ?? 0) > 0)

/** 步进器文案：槽位模式显示「槽位」，CPU 目标显示「并发」 */
const concurrencyWord = computed(() => (hasSlotMode.value ? '槽位' : '并发'))

const concurrencyDecreaseTitle = computed(() =>
  hasSlotMode.value ? '减少槽位（仅移除末尾空闲槽位，运行中会被拒绝）' : '减少并发',
)

/** GPU 目标且后端返回了可选设备时，加号改为下拉选择具体 GPU */
const useGpuPicker = computed(() => hasSlotMode.value && props.slotOptions.length > 0)

const concurrencyIncreaseTitle = computed(() => {
  if (!hasSlotMode.value) return '增加并发'
  return useGpuPicker.value ? '增加槽位（选择 GPU）' : '增加槽位（优先使用未占用 GPU）'
})

/** 下拉项的可读 data-testid：优先用 GPU 序号，缺省时退回设备名 */
function slotOptionTestId(opt: { device: string; index: number | null }) {
  return 'add-slot-' + (opt.index === null || opt.index === undefined ? opt.device : opt.index)
}

/** 下拉选中具体 GPU 后加一个槽位 */
function onPickSlot(device: string) {
  if (props.busy) return
  emit('adjust', 1, device)
}

const rows = computed(() => {
  const { n, slots, held, live } = props.goal
  const experiments = new Map(live.map(exp => [exp.slot, exp]))
  return Array.from({ length: n }, (_, index) => {
    const slot = index + 1
    const exp = experiments.get(slot)
    return { slot, exp, device: exp?.device || slots?.[index] || 'CPU', frozen: held.includes(slot) }
  })
})
</script>

<template>
  <section aria-label="实验槽位" data-testid="goal-slot-panel">
    <div class="slot-panel-head">
      <h3>实验槽位 · 共 {{ goal.n }} 个</h3>
      <div v-if="canAdjust" class="row slot-stepper-bar" data-testid="slot-stepper">
        <span class="muted" data-testid="concurrency-label">{{ concurrencyWord }}</span>
        <span class="stepper" role="group" :aria-label="concurrencyWord + '控制'">
          <button
            class="icon-btn"
            type="button"
            data-testid="concurrency-minus"
            :disabled="busy || goal.n <= 1"
            :title="concurrencyDecreaseTitle"
            :aria-label="concurrencyDecreaseTitle"
            @click="emit('adjust', -1)"
          >
            <svg viewBox="0 0 16 16" width="13" height="13" aria-hidden="true"><path fill="currentColor" d="M3 7.25h10v1.5H3z" /></svg>
          </button>
          <b data-testid="concurrency-value">{{ goal.n }}</b>
          <el-dropdown
            v-if="useGpuPicker"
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
                  v-for="opt in slotOptions"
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
      </div>
    </div>
    <p v-if="goal.held.length" class="warning" role="status">
      <strong>人工冻结 {{ goal.held.length }} 个槽位</strong>
      · 人工干预停止了对应实验。冻结槽位不会自动派发新实验，需由目标所有者点击「恢复派发」。
    </p>
    <div class="slot-grid">
      <div v-for="row in rows" :key="row.slot" class="slot-card" :class="{ frozen: row.frozen }">
        <div class="slot-head">
          <b>槽 {{ row.slot }} · {{ row.device }}</b>
          <span v-if="row.frozen" class="frozen-badge">人工冻结</span>
          <button
            v-else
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
          <span>EXP-{{ row.exp.serial }} · {{ row.exp.stage || '阶段未上报' }} · {{ row.exp.progress }}%</span>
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
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 8px 12px;
  margin-bottom: 10px;
}
.slot-panel-head h3 { margin: 0; }
.slot-stepper-bar { gap: 6px; }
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
.icon-btn:hover:not(:disabled) {
  border-color: #b9cdf0;
  background: #f7faff;
  color: #2455cc;
}
.icon-btn:disabled { opacity: .5; cursor: default; }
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