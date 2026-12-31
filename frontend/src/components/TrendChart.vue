<template>
  <div>
    <div class="row" style="justify-content: space-between; margin-bottom: 4px">
      <small>{{ activeLabel }} · 按完成顺序　<strong>━ 历史最优</strong>　┄ 目标 {{ targetLabel }}</small>
      <div class="row" style="gap: 6px">
        <select v-model.number="metricIndex" data-testid="trend-metric" style="padding: 3px 6px; font-size: 12px">
          <option v-for="(n, i) in metricNames" :key="i" :value="i">{{ n }}</option>
        </select>
        <select v-if="testOptions.length" v-model="testKey" data-testid="trend-test" style="padding: 3px 6px; font-size: 12px">
          <option value="">整体指标</option>
          <option v-for="t in testOptions" :key="t.key" :value="t.key">{{ t.label }}</option>
        </select>
      </div>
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
  trend: { serial: number; metrics: (number | null)[]; result?: string | null; test_metrics?: Record<string, Record<string, number>> | null }[]
  target: (number | null)[]
  domain: number
  metricNames: string[]
  /** 新任务类型的指标定义（可选）；缺省时按 domain 走旧格式 */
  metricDefs?: any[]
  /** 测试集条目（可选）：用于按测试集切换趋势并标注测试集类型 */
  tests?: any[]
}>()

const metricIndex = ref(Math.max(0, props.target.findIndex((t) => t !== null)))
const testKey = ref('')

// 测试集下拉：按 trend 中出现过的测试集 × 指标键生成（如「唤醒测试集A（唤醒测试集）· 唤醒率」）
const testOptions = computed<{ key: string; label: string; test: string; metric: string; def?: any }[]>(() => {
  const tests: any[] = Array.isArray(props.tests) ? props.tests : []
  const kindByName = new Map<string, string>()
  for (const t of tests) {
    if (Array.isArray(t) && t[0]) kindByName.set(String(t[0]), String(t[3] ?? ''))
  }
  const kindLabels: Record<string, string> = { wake: '唤醒测试集', false_wake: '误唤醒测试集' }
  const seen = new Set<string>()
  const out: { key: string; label: string; test: string; metric: string; def?: any }[] = []
  for (const p of props.trend) {
    const tm = p.test_metrics
    if (!tm || typeof tm !== 'object') continue
    for (const [test, values] of Object.entries(tm)) {
      if (!values || typeof values !== 'object') continue
      for (const metric of Object.keys(values)) {
        const key = `${test}||${metric}`
        if (seen.has(key)) continue
        seen.add(key)
        const def = (props.metricDefs || []).find((d: any) => d && (d.key === metric || d.test_metric === metric))
        const kind = kindByName.get(test) || ''
        const kindText = kind ? `（${kindLabels[kind] || kind}）` : ''
        out.push({
          key,
          label: `${test}${kindText} · ${def?.label || def?.name || metric}`,
          test, metric, def,
        })
      }
    }
  }
  return out
})

const activeTestOption = computed(() => testOptions.value.find((o) => o.key === testKey.value) || null)

const activeLabel = computed(() => {
  const opt = activeTestOption.value
  if (opt) return opt.label
  return (Array.isArray(props.metricNames) ? props.metricNames[metricIndex.value] : '') || ''
})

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
  const opt = activeTestOption.value
  const idx = metricIndex.value
  const tgt = props.target[idx]
  if (opt) {
    const def = opt.def
    return tgt === null || tgt === undefined ? '—' : (def ? formatMetricValue(def, tgt, { domain: props.domain, index: idx }) : String(tgt))
  }
  if (tgt === null || tgt === undefined) return '—'
  const def = defAt(idx)
  if (!def) return String(tgt)
  return formatMetricValue(def, tgt, { domain: props.domain, index: idx })
})

const series = computed(() => {
  const idx = metricIndex.value
  const opt = activeTestOption.value
  const le = opt ? opt.def?.direction === 'le' : lowerIsBetter(idx)
  const valueOf = (p: any): number | null => {
    if (opt) {
      const raw = p.test_metrics?.[opt.test]?.[opt.metric]
      return typeof raw === 'number' && Number.isFinite(raw) ? raw : null
    }
    const raw = p.metrics?.[idx]
    return raw !== null && raw !== undefined && Number.isFinite(Number(raw)) ? Number(raw) : null
  }
  // 未测量（null / undefined / NaN）的点直接跳过，不能把 null 当成 0 渲染
  const pts = props.trend.filter((p) => valueOf(p) !== null)
  const scatter = pts.map((p) => [p.serial, valueOf(p)])
  let best: number | null = null
  const bestLine: [number, number][] = []
  for (const p of pts) {
    const v = Number(valueOf(p))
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
  const opt = activeTestOption.value
  const def = opt ? opt.def : defAt(idx)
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

watch(() => [props.trend, props.target, metricIndex.value, props.domain, props.metricDefs, testKey.value, props.tests], render, { deep: true })

onBeforeUnmount(() => {
  resizeObserver?.disconnect()
  chart?.dispose()
  chart = null
})
</script>

<style scoped>
.trend-chart { width: 100%; height: 170px; }
</style>
