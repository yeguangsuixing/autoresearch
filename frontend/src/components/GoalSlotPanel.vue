<script setup lang="ts">
import { computed } from 'vue'
import type { GoalDetail } from '../api/types'

const props = defineProps<{
  goal: Pick<GoalDetail, 'n' | 'slots' | 'held' | 'live'>
  unfreezingSlot?: number | null
  freezingSlot?: number | null
}>()
const emit = defineEmits<{ (e: 'unfreeze', slot: number): void; (e: 'freeze', slot: number): void }>()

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
    <h3>实验槽位 · 共 {{ goal.n }} 个</h3>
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
