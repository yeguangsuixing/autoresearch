<template>
  <section class="exp-lifecycle" :class="'outcome-' + outcome" data-testid="report-lifecycle" :data-outcome="outcome">
    <div class="lc-head">
      <div class="lc-head-main">
        <b class="lc-title">◈ 实验生命周期</b>
        <small class="lc-summary" data-testid="report-lifecycle-summary">{{ summaryText }}</small>
      </div>
      <div class="lc-legend" aria-label="图例">
        <span class="lc-legend-item"><i class="lc-dot tone-done" />已走过</span>
        <span class="lc-legend-item"><i class="lc-dot tone-current" />进行中</span>
        <span class="lc-legend-item"><i class="lc-dot tone-pending" />未到达</span>
        <span class="lc-legend-item"><i class="lc-dot tone-success" />成功</span>
        <span class="lc-legend-item"><i class="lc-dot tone-failed" />失败</span>
      </div>
    </div>

    <ol class="lc-steps">
      <li
        v-for="(s, i) in steps"
        :key="s.key"
        class="lc-step"
        :class="['tone-' + s.tone, i === steps.length - 1 ? 'is-last' : '']"
        :data-testid="'lifecycle-step-' + s.key"
        :data-tone="s.tone"
      >
        <div class="lc-rail">
          <span class="lc-node" aria-hidden="true">
            <svg v-if="s.tone === 'success'" viewBox="0 0 16 16" width="12" height="12">
              <path fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" d="M3.2 8.4 6.4 11.4 12.8 4.8" />
            </svg>
            <svg v-else-if="s.tone === 'failed'" viewBox="0 0 16 16" width="11" height="11">
              <path fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" d="M4 4l8 8M12 4l-8 8" />
            </svg>
            <span v-else>{{ i + 1 }}</span>
          </span>
          <span v-if="i < steps.length - 1" class="lc-line" :class="'line-' + lineTone(i)" aria-hidden="true" />
        </div>
        <b class="lc-name">{{ s.title }}</b>
        <small class="lc-desc">{{ s.desc }}</small>
      </li>
    </ol>
  </section>
</template>

<script setup lang="ts">
import { computed } from 'vue'

/**
 * 实验报告页的实验生命周期进度图：按当前实验状态高亮已走过 / 当前 / 未到达 / 成功 / 失败。
 * 展示顺序与后端实验周期一致：派发 → 工作区 → Agent 改代码 → 提交训练 → 训练运行 → 指标评测 → 总结沉淀。
 */
type Tone = 'done' | 'current' | 'pending' | 'failed' | 'success'

interface StepDef {
  key: string
  title: string
  desc: string
}

interface LifecycleStep extends StepDef {
  tone: Tone
}

const STEPS: StepDef[] = [
  { key: 'dispatch', title: '派发创建', desc: '协调者 / 平台指派方向并创建实验' },
  { key: 'workspace', title: '准备工作区', desc: '创建独立实验工作目录并写入清单' },
  { key: 'agent', title: 'Agent 改代码', desc: '执行者 Agent 在工作目录落地改动' },
  { key: 'submit', title: '提交训练', desc: '生成任务书并提交训练任务' },
  { key: 'training', title: '训练运行', desc: '远端训练 / 模拟推进' },
  { key: 'metrics', title: '指标评测', desc: '采集指标、测试集评测与最佳判定' },
  { key: 'summary', title: '总结沉淀', desc: '实验回报、知识库与假设判定' },
]

const props = defineProps<{ report: any }>()

const ex = computed<any>(() => props.report?.experiment || {})
const header = computed<any>(() => props.report?.header || {})
const isReal = computed(() => props.report?.mode === 'real' || ex.value.mode === 'real')
const live = computed(() => {
  if (typeof header.value.live === 'boolean') return header.value.live
  return ex.value.state === 'running'
})
const hasMetrics = computed(
  () => Array.isArray(ex.value.metrics) && ex.value.metrics.some((v: any) => v !== null && v !== undefined),
)
const resultText = computed(() => String(ex.value.result || ''))
const badResult = computed(() => /失败|中断/.test(resultText.value))
const finishedOk = computed(() => !live.value && hasMetrics.value && !badResult.value)
const finishedFail = computed(() => !live.value && (!hasMetrics.value || badResult.value))

/** 实验在某一阶段失败/中断时停在哪一步（0 起） */
function failureIndex(): number {
  const e = ex.value
  const note = `${e.note || ''}\n${e.workspace_note || ''}`
  if (header.value.unstarted) return 4
  if (e.launch_state === 'aborted' || /准备阶段/.test(note)) {
    if (!e.workspace || /工作目录创建失败/.test(note)) return 1
    if (/任务书生成失败|提交失败|远端训练提交失败/.test(note)) return 3
    return 2
  }
  if (/缺少指标/.test(note)) return 5
  return 4
}

/** 运行中的实验当前所处步骤（0 起），之前的步骤视为已走过 */
function currentIndex(): number {
  const e = ex.value
  const launch = String(e.launch_state || '')
  if (launch === 'preparing') return e.workspace ? 2 : 1
  // 阶段以服务端 stage 为准（真实实验按远端真实状态：准备 / 训练中 / 进程退出后评估中；
  // 模拟实验才按进度出现评估中 / 总结中），不再用进度百分比猜测评估 / 收口
  const stage = String(e.stage || '')
  if (stage === '总结中') return 6
  if (stage === '评估中') return 5
  return 4
}

const steps = computed<LifecycleStep[]>(() => {
  const list: LifecycleStep[] = STEPS.map((s) => ({
    ...s,
    desc: s.key === 'training' ? (isReal.value ? '远端 SSH 训练运行' : '模拟推进') : s.desc,
    tone: 'pending',
  }))
  if (!props.report) return list
  if (finishedOk.value) {
    for (let i = 0; i < list.length - 1; i++) list[i].tone = 'done'
    list[list.length - 1].tone = 'success'
  } else if (finishedFail.value) {
    const fi = failureIndex()
    for (let i = 0; i < fi; i++) list[i].tone = 'done'
    list[fi].tone = 'failed'
  } else if (live.value) {
    const ci = currentIndex()
    for (let i = 0; i < ci; i++) list[i].tone = 'done'
    list[ci].tone = 'current'
  }
  return list
})

const outcome = computed<'success' | 'failed' | 'running' | 'pending'>(() => {
  if (finishedOk.value) return 'success'
  if (finishedFail.value) return 'failed'
  if (live.value) return 'running'
  return 'pending'
})

const summaryText = computed(() => {
  if (!props.report) return ''
  if (outcome.value === 'success') {
    const benchmark = header.value.benchmark ? ` · ${header.value.benchmark}` : ''
    return `实验完成 · 结果：${resultText.value || '已完成'}${benchmark}`
  }
  if (outcome.value === 'failed') {
    const idx = failureIndex()
    const stopped = steps.value[idx]?.title || ''
    return `实验未完成 · ${resultText.value || '失败'}${stopped ? ` · 停在「${stopped}」` : ''}`
  }
  if (outcome.value === 'running') {
    const cur = steps.value[currentIndex()]?.title || ''
    const progress = Number(ex.value.progress || 0)
    const pct = progress > 0 && progress < 100 ? ` · 进度 ${progress}%` : ''
    return `当前阶段：${cur}${pct} · ${isReal.value ? '真实训练' : '模拟模式'}`
  }
  return ''
})

/** 连接线颜色：指向下一节点的状态（已走过蓝、成功绿、失败红、未到达灰虚线） */
function lineTone(i: number): string {
  const next = steps.value[i + 1]
  if (!next) return 'none'
  if (next.tone === 'done' || next.tone === 'success' || next.tone === 'current') return next.tone === 'success' ? 'success' : 'done'
  if (next.tone === 'failed') return 'failed'
  return 'pending'
}
</script>

<style scoped>
.exp-lifecycle {
  margin: 12px 0 4px;
  padding: 12px 14px 10px;
  border: 1px solid #e2e9f3;
  border-radius: 12px;
  background: #fbfdff;
}
.lc-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px 14px;
  flex-wrap: wrap;
  margin-bottom: 10px;
}
.lc-head-main { display: flex; align-items: baseline; gap: 10px; flex-wrap: wrap; min-width: 0; }
.lc-title { font-size: 13px; color: #1c2b44; }
.lc-summary { font-size: 12px; color: #52657d; }
.outcome-success .lc-summary { color: #0b7a58; font-weight: 600; }
.outcome-failed .lc-summary { color: #b0322c; font-weight: 600; }
.outcome-running .lc-summary { color: #9a5b00; font-weight: 600; }
.lc-legend { display: flex; align-items: center; gap: 4px 12px; flex-wrap: wrap; }
.lc-legend-item { display: inline-flex; align-items: center; gap: 4px; font-size: 11px; color: #667890; white-space: nowrap; }
.lc-dot { display: inline-block; width: 9px; height: 9px; border-radius: 50%; }
.lc-dot.tone-done { background: #2f5adb; }
.lc-dot.tone-current { background: #e08a1e; box-shadow: 0 0 0 2px rgba(224, 138, 30, .22); }
.lc-dot.tone-pending { background: #fff; border: 1.5px dashed #b7c4d6; }
.lc-dot.tone-success { background: #0b8a62; }
.lc-dot.tone-failed { background: #c0392b; }
.lc-steps {
  list-style: none;
  margin: 0;
  padding: 0;
  display: flex;
  align-items: stretch;
  gap: 0;
  overflow-x: auto;
  padding-bottom: 2px;
}
.lc-step {
  flex: 1 1 0;
  min-width: 86px;
  display: flex;
  flex-direction: column;
  gap: 3px;
  padding: 8px 8px 8px;
  border-radius: 10px;
  border: 1px solid #e6edf6;
  background: #fff;
  margin-right: 10px;
  position: relative;
}
.lc-step.is-last { margin-right: 0; }
.lc-rail { display: flex; align-items: center; gap: 0; margin-bottom: 4px; }
.lc-node {
  flex: 0 0 auto;
  width: 22px;
  height: 22px;
  border-radius: 50%;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  font-size: 11px;
  font-weight: 700;
  line-height: 1;
  border: 1.5px solid #c9d4e4;
  background: #fff;
  color: #7b8ca3;
}
.lc-line {
  height: 3px;
  border-radius: 2px;
  background: #dfe6f0;
  position: absolute;
  right: -10px;
  top: 19px;
  width: 10px;
  z-index: 1;
}
.lc-line.line-done { background: #7c9cf2; }
.lc-line.line-success { background: #4cb893; }
.lc-line.line-failed { background: #e08a80; }
.lc-line.line-pending { background: repeating-linear-gradient(90deg, #cbd5e1 0 4px, transparent 4px 8px); }
.lc-name { font-size: 12.5px; color: #1c2b44; line-height: 1.35; }
.lc-desc { font-size: 11px; color: #7e8ea3; line-height: 1.45; }

/* 已走过：蓝色 */
.lc-step.tone-done { border-color: #c9dafa; background: #f3f7ff; }
.lc-step.tone-done .lc-node { background: #2f5adb; border-color: #2f5adb; color: #fff; }
.lc-step.tone-done .lc-name { color: #21418f; }

/* 当前步骤：橙色高亮并带呼吸圈 */
.lc-step.tone-current { border-color: #f0c98b; background: #fff8ec; box-shadow: 0 0 0 2px rgba(224, 138, 30, .12); }
.lc-step.tone-current .lc-node {
  background: #e08a1e;
  border-color: #e08a1e;
  color: #fff;
  box-shadow: 0 0 0 0 rgba(224, 138, 30, .45);
  animation: lc-pulse 1.7s ease-out infinite;
}
.lc-step.tone-current .lc-name { color: #8a5200; }
.lc-step.tone-current .lc-desc { color: #a06a1c; }

/* 成功：绿色 */
.lc-step.tone-success { border-color: #b7e3d1; background: #f0fbf6; }
.lc-step.tone-success .lc-node { background: #0b8a62; border-color: #0b8a62; color: #fff; }
.lc-step.tone-success .lc-name { color: #086b4c; }

/* 失败：红色 */
.lc-step.tone-failed { border-color: #f0c0bb; background: #fff4f3; }
.lc-step.tone-failed .lc-node { background: #c0392b; border-color: #c0392b; color: #fff; }
.lc-step.tone-failed .lc-name { color: #a52a1f; }
.lc-step.tone-failed .lc-desc { color: #a44b43; }

/* 未到达：灰色虚线 */
.lc-step.tone-pending { background: #fafbfd; border-style: dashed; border-color: #dfe6f0; }
.lc-step.tone-pending .lc-name { color: #7b8ca3; }
.lc-step.tone-pending .lc-desc { color: #9aa8ba; }

@keyframes lc-pulse {
  0% { box-shadow: 0 0 0 0 rgba(224, 138, 30, .45); }
  70% { box-shadow: 0 0 0 6px rgba(224, 138, 30, 0); }
  100% { box-shadow: 0 0 0 0 rgba(224, 138, 30, 0); }
}

@media (prefers-reduced-motion: reduce) {
  .lc-step.tone-current .lc-node { animation: none; }
}
@media (max-width: 760px) {
  .lc-steps { flex-direction: column; gap: 6px; overflow-x: visible; }
  .lc-step { flex: 0 0 auto; margin-right: 0; min-width: 0; }
  .lc-line { display: none; }
}
</style>
