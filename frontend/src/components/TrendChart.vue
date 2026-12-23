<template>
  <div>
    <div class="row" style="justify-content: space-between; margin-bottom: 4px">
      <small>{{ metricNames[metricIndex] }} · 按完成顺序　<strong>━ 历史最优</strong>　┄ 目标 {{ targetLabel }}</small>
      <select v-model.number="metricIndex" data-testid="trend-metric" style="padding: 3px 6px; font-size: 12px">
        <option v-for="(n, i) in metricNames" :key="i" :value="i">{{ n }}</option>
      </select>
    </div>
    <div ref="chartEl" class="trend-chart" data-testid="trend-chart"></div>
  </div>
</template>

<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import * as echarts from 'echarts/core'
import { LineChart, ScatterChart } from 'echarts/charts'
import { GridComponent, MarkLineComponent, TooltipComponent } from 'echarts/components'
import { CanvasRenderer } from 'echarts/renderers'
import { formatMetricValue } from '../utils/metricFormat'

echarts.use([LineChart, ScatterChart, GridComponent, TooltipComponent, MarkLineComponent, CanvasRenderer])

const props = defineProps<{
  trend: { serial: number; metrics: (number | null)[]; result?: string | null }[]
  target: (number | null)[]
  domain: number
  metricNames: string[]
  /** 新任务类型的指标定义（可选）；缺省时按 domain 走旧格式 */
  metricDefs?: any[]
}>()

const metricIndex = ref(Math.max(0, props.target.findIndex((t) => t !== null)))
const chartEl = ref<HTMLDivElement | null>(null)
let chart: any = null
let resizeObserver: ResizeObserver | null = null

function defAt(idx: number): any | undefined {
  return Array.isArray(props.metricDefs) ? props.metricDefs[idx] : undefined
}

/** 是否按低者更优计算历史最优（新指标看 direction，legacy 看第 3 个指标） */
function lowerIsBetter(idx: number): boolean {
  const def = defAt(idx)
  return def && def.direction ? def.direction === 'le' : idx === 2
}

const targetLabel = computed(() => {
  const idx = metricIndex.value
  const tgt = props.target[idx]
  if (tgt === null || tgt === undefined) return '—'
  const def = defAt(idx)
  if (!def) return String(tgt)
  return formatMetricValue(def, tgt, { domain: props.domain, index: idx })
})

const series = computed(() => {
  const idx = metricIndex.value
  // 未测量（null / undefined / NaN）的点直接跳过，不能把 null 当成 0 渲染
  const pts = props.trend.filter((p) => {
    const v = p.metrics?.[idx]
    return v !== null && v !== undefined && Number.isFinite(Number(v))
  })
  const scatter = pts.map((p) => [p.serial, Number(p.metrics[idx])])
  let best: number | null = null
  const bestLine: [number, number][] = []
  const le = lowerIsBetter(idx)
  for (const p of pts) {
    const v = Number(p.metrics[idx])
    if (best === null || (le ? v < best : v > best)) best = v
    bestLine.push([p.serial, best])
  }
  return { scatter, bestLine, pts }
})

function render() {
  if (!chart) return
  const idx = metricIndex.value
  const tgt = props.target[idx]
  const s = series.value
  const def = defAt(idx)
  const fmt = (v: number) => formatMetricValue(def, v, { domain: props.domain, index: idx })
  chart.setOption(
    {
      animation: false,
      grid: { left: 46, right: 14, top: 16, bottom: 24 },
      tooltip: def ? { trigger: 'axis', valueFormatter: (v: any) => fmt(Number(v)) } : { trigger: 'axis' },
      xAxis: { type: 'value', name: '完成序号', axisLabel: { fontSize: 10 }, splitLine: { show: false } },
      yAxis: {
        type: 'value',
        scale: true,
        axisLabel: {
          fontSize: 10,
          formatter: (v: number) =>
            def ? fmt(v) : props.domain === 1 ? v.toFixed(3) : props.domain === 2 ? v.toFixed(2) : v.toFixed(1),
        },
        splitLine: { lineStyle: { color: '#eef2f8' } },
      },
      series: [
        {
          type: 'scatter',
          name: '单次实验',
          data: s.scatter,
          symbolSize: 5,
          itemStyle: { color: '#9fc0f2' },
        },
        {
          type: 'line',
          name: '历史最优',
          data: s.bestLine,
          step: 'end',
          showSymbol: false,
          lineStyle: { color: '#315ee7', width: 2.4 },
          markLine:
            tgt !== null && tgt !== undefined
              ? {
                  silent: true,
                  symbol: 'none',
                  label: { formatter: '目标 ' + (def ? fmt(Number(tgt)) : tgt), fontSize: 10, color: '#008568' },
                  lineStyle: { color: '#00a57d', type: 'dashed' },
                  data: [{ yAxis: Number(tgt) }],
                }
              : undefined,
        },
      ],
    },
    true,
  )
}

onMounted(() => {
  if (!chartEl.value) return
  chart = echarts.init(chartEl.value)
  render()
  resizeObserver = new ResizeObserver(() => chart?.resize())
  resizeObserver.observe(chartEl.value)
})

watch(() => [props.trend, props.target, metricIndex.value, props.domain, props.metricDefs], render, { deep: true })

onBeforeUnmount(() => {
  resizeObserver?.disconnect()
  chart?.dispose()
  chart = null
})
</script>

<style scoped>
.trend-chart { width: 100%; height: 170px; }
</style>
