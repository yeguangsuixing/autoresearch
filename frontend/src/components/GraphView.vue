<template>
  <div ref="containerRef" class="graph-wrap" :class="mini ? 'mini' : layout.nodes.length ? 'tall' : 'compact'">
    <svg
      ref="svgRef"
      :data-testid="mini ? 'mini-graph-svg' : 'graph-svg'"
      role="img"
      aria-label="实验关系图谱"
      @click.stop
    >
      <g ref="rootRef" :transform="transformAttr">
        <text x="12" y="18" font-size="10" fill="#8a9ab0">继承代际 →</text>
        <path
          v-for="(e, i) in layout.edges"
          :key="i"
          class="gedge"
          :class="{ best: e.best, ref: e.type === 'ref' }"
          :d="e.path"
        />
        <g
          v-for="n in layout.nodes"
          :key="n.key"
          class="gnode"
          :class="'st-' + n.status"
          :transform="`translate(${layout.positions[n.key].x},${layout.positions[n.key].y})`"
          :data-testid="`graph-node-${n.key}`"
          :data-node-status="n.status"
          @click.stop="onNodeClick(n)"
        >
          <title>{{ nodeTitle(n) }}</title>
          <circle v-if="n.status === 'top'" class="ring" r="24" />
          <circle class="node" :r="radius(n)" />
          <circle
            v-if="n.status === 'live'"
            class="prog"
            r="24"
            :stroke-dasharray="150.8"
            :stroke-dashoffset="150.8 * (1 - (n.progress || 0) / 100)"
            transform="rotate(-90)"
          />
          <text
            class="nid"
            y="4"
            :style="{ fontSize: n.type === 'base' ? '10px' : n.type === 'ghost' ? '9.5px' : n.serial > 999 ? '9.5px' : '10.5px', fill: n.type === 'ghost' ? '#33475f' : '#fff' }"
          >
            {{ n.type === 'base' ? '基线' : n.label }}
          </text>
          <text class="nval" :y="n.type === 'ghost' ? 31 : 36">{{ n.primary_value }}</text>
          <text
            v-if="isSimNode(n)"
            class="nmode"
            :data-testid="`graph-node-sim-${n.key}`"
            y="47"
            text-anchor="middle"
            font-size="8.5"
            fill="#8a9ab0"
          >模拟</text>
          <g
            v-if="condSummary(n)"
            class="ncond"
            :class="'ncond-' + condSummary(n)!.cls"
            :data-testid="`graph-node-cond-${n.key}`"
            transform="translate(15,-15)"
          >
            <rect class="ncond-bg" x="-10" y="-7" width="20" height="13" rx="6.5" />
            <text class="ncond-text" y="2.4" text-anchor="middle">{{ condSummary(n)!.passed }}/{{ condSummary(n)!.total }}</text>
          </g>
          <g v-if="condDots(n).length" class="ncond-dots" :data-testid="`graph-node-cond-dots-${n.key}`">
            <circle
              v-for="(c, ci) in condDots(n)"
              :key="ci"
              class="cond-dot"
              :class="c.cls"
              :cx="(ci - (condDots(n).length - 1) / 2) * 7"
              :cy="n.type === 'ghost' ? 30 : 45"
              r="2.4"
            >
              <title>{{ c.title }}</title>
            </circle>
          </g>
        </g>
      </g>
    </svg>
    <div v-if="!layout.nodes.length" class="graph-empty">
      <small>尚无实验记录。点击「开始研究」后，协调者派发的实验与继承关系会在这里生成图谱。</small>
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { select } from 'd3-selection'
import { zoom, zoomIdentity, type ZoomBehavior, type ZoomTransform } from 'd3-zoom'
import type { GraphData, GraphNode } from '../api/types'
import { layoutGraph } from '../utils/graphLayout'

const props = defineProps<{ data: GraphData; mini?: boolean }>()
const emit = defineEmits<{ (e: 'select', node: GraphNode): void }>()

const containerRef = ref<HTMLDivElement | null>(null)
const svgRef = ref<SVGSVGElement | null>(null)
const rootRef = ref<SVGGElement | null>(null)
const transform = ref({ k: 1, x: 0, y: 0 })
const layout = computed(() => layoutGraph(props.data))
const transformAttr = computed(() => `translate(${transform.value.x},${transform.value.y}) scale(${transform.value.k})`)

let zoomBehavior: ZoomBehavior<SVGSVGElement, unknown> | null = null
let lastDragAt = 0
let fittedOnce = false
let resizeObserver: ResizeObserver | null = null

function radius(n: GraphNode): number {
  return n.type === 'ghost' ? 16 : n.type === 'base' ? 20 : 19
}

/** 模拟实验节点标注（仅在节点明确带 mode=sim 时显示） */
function isSimNode(n: GraphNode): boolean {
  return (n as any).mode === 'sim'
}

interface CondSummary {
  passed: number
  total: number
  cls: 'ok' | 'warn' | 'fail'
}

/** 实验节点的目标条件满足徽标（k/n）；base/ghost 或未设置条件时返回 null */
function condSummary(n: GraphNode): CondSummary | null {
  const x = n as any
  const total = Number(x.condition_total || 0)
  if (!(total > 0)) return null
  const passed = Math.max(0, Math.min(total, Number(x.condition_passed || 0)))
  const cls = passed >= total ? 'ok' : passed <= 0 ? 'fail' : 'warn'
  return { passed, total, cls }
}

function condDots(n: GraphNode): { cls: string; title: string }[] {
  const conds = (n as any).conditions
  if (!Array.isArray(conds) || !conds.length) return []
  return conds.map((c: any) => {
    const missing = !!c.missing || c.actual === null || c.actual === undefined
    const cls = missing ? 'missing' : c.satisfied ? 'satisfied' : 'unsatisfied'
    const actual = missing ? '无数据' : `${c.actual}${c.unit || ''}`
    const req = `${c.op || ''} ${c.value}${c.unit || ''}`.trim()
    const mark = missing ? '—' : c.satisfied ? '✓' : '✗'
    return { cls, title: `${c.text || ''}：${actual} / 要求 ${req} ${mark}` }
  })
}

/** 节点悬停提示：原 title + 各条件实测/要求 + 测试集指标明细（若后端提供） */
function nodeTitle(n: GraphNode): string {
  const x = n as any
  const lines: string[] = []
  if (n.title) lines.push(String(n.title))
  const conds = Array.isArray(x.conditions) ? x.conditions : []
  for (const c of conds) {
    const missing = !!c.missing || c.actual === null || c.actual === undefined
    const actual = missing ? '无数据' : `${c.actual}${c.unit || ''}`
    const req = `${c.op || ''} ${c.value}${c.unit || ''}`.trim()
    const mark = missing ? '—' : c.satisfied ? '✓' : '✗'
    lines.push(`${c.text || ''}：${actual} / 要求 ${req} ${mark}`)
  }
  const tm = x.test_metrics
  if (tm && typeof tm === 'object' && !Array.isArray(tm)) {
    const parts = Object.entries(tm).map(([test, vals]: [string, any]) => {
      const inner = vals && typeof vals === 'object'
        ? Object.entries(vals).map(([k, v]) => `${k}=${v}`).join(' ')
        : String(vals)
      return `${test}: ${inner}`
    })
    if (parts.length) lines.push('测试集指标 ' + parts.join('；'))
  }
  return lines.join('\n')
}

function onNodeClick(n: GraphNode) {
  if (Date.now() - lastDragAt < 250) return
  emit('select', n)
}

function applyTransform(t: ZoomTransform) {
  transform.value = { k: t.k, x: t.x, y: t.y }
}

function fit() {
  const svg = svgRef.value
  const wrap = containerRef.value
  if (!svg || !wrap || !zoomBehavior) return
  const cw = wrap.clientWidth || 700
  const ch = wrap.clientHeight || 320
  const { width, height } = layout.value
  // 适配要保证整张图都进画布：行数多时允许缩到 d3-zoom 的下限，而不是卡在 0.55 导致最佳节点落在画布外
  const minK = 0.05
  const k = Math.max(minK, Math.min((cw - 24) / width, (ch - 24) / height, 2))
  const tx = width * k <= cw ? (cw - width * k) / 2 : 16
  const ty = height * k <= ch ? (ch - height * k) / 2 : 16
  select(svg).call(zoomBehavior.transform, zoomIdentity.translate(tx, ty).scale(k))
}

function zoomIn() {
  if (!svgRef.value || !zoomBehavior) return
  select(svgRef.value).call(zoomBehavior.scaleBy, 1.2)
}

function zoomOut() {
  if (!svgRef.value || !zoomBehavior) return
  select(svgRef.value).call(zoomBehavior.scaleBy, 1 / 1.2)
}

function reset100() {
  const svg = svgRef.value
  const wrap = containerRef.value
  if (!svg || !wrap || !zoomBehavior) return
  const cw = wrap.clientWidth || 700
  const ch = wrap.clientHeight || 320
  const { width, height } = layout.value
  const tx = width <= cw ? (cw - width) / 2 : 12
  const ty = height <= ch ? (ch - height) / 2 : 12
  select(svg).call(zoomBehavior.transform, zoomIdentity.translate(tx, ty).scale(1))
}

defineExpose({ fit, zoomIn, zoomOut, reset100 })

onMounted(() => {
  const svg = svgRef.value
  if (!svg) return
  zoomBehavior = zoom<SVGSVGElement, unknown>()
    .scaleExtent([0.05, 5])
    .extent(() => {
      const w = containerRef.value
      return [[0, 0], [w?.clientWidth || 700, w?.clientHeight || 320]]
    })
    .on('zoom', (event) => {
      applyTransform(event.transform)
      if (event.sourceEvent) {
        const t = String(event.sourceEvent.type)
        if (t === 'mousemove' || t === 'touchmove' || t === 'pointermove') lastDragAt = Date.now()
      }
    })
  select(svg).call(zoomBehavior)
  select(svg).on('dblclick.zoom', null)
  nextTick(() => {
    if (!fittedOnce && layout.value.nodes.length) {
      fittedOnce = true
      fit()
    }
  })
  resizeObserver = new ResizeObserver(() => {
    if (!fittedOnce && layout.value.nodes.length) {
      fittedOnce = true
      fit()
    }
  })
  resizeObserver.observe(containerRef.value!)
})

watch(
  () => props.data.nodes.length,
  (len) => {
    if (len > 0 && !fittedOnce) {
      nextTick(() => {
        fittedOnce = true
        fit()
      })
    }
    if (len === 0) fittedOnce = false
  },
)

onBeforeUnmount(() => {
  resizeObserver?.disconnect()
  if (svgRef.value) select(svgRef.value).on('.zoom', null)
})
</script>

<style scoped>
.graph-empty {
  position: absolute;
  inset: 0;
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 24px;
  text-align: center;
  pointer-events: none;
}
.ncond-bg {
  fill: #0b7a58;
  stroke: #fff;
  stroke-width: 1.2;
}
.ncond-ok .ncond-bg {
  fill: #0b7a58;
}
.ncond-warn .ncond-bg {
  fill: #c67c10;
}
.ncond-fail .ncond-bg {
  fill: #c74a3a;
}
.ncond-text {
  font-size: 8.5px;
  fill: #fff;
  font-weight: 700;
  text-anchor: middle;
  pointer-events: none;
  font-family: system-ui, sans-serif;
}
.cond-dot.satisfied {
  fill: #19a974;
  stroke: #fff;
  stroke-width: 0.8;
}
.cond-dot.unsatisfied {
  fill: #d9534f;
  stroke: #fff;
  stroke-width: 0.8;
}
.cond-dot.missing {
  fill: #b8c4d4;
  stroke: #fff;
  stroke-width: 0.8;
}
</style>
