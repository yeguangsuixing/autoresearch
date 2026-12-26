<script setup lang="ts">
import { computed, onUnmounted, ref } from 'vue'
import type { GoalDetail } from '../api/types'

const props = defineProps<{ goal: GoalDetail }>()
defineEmits<{ open: [id: number] }>()
const hours = ref(24)
const now = ref(Date.now())
const timer = setInterval(() => { now.value = Date.now() }, 1000)
onUnmounted(() => clearInterval(timer))
const time = (ms: number) => new Date(ms).toLocaleString('zh-CN', {
  timeZone: 'Asia/Shanghai', month:'2-digit', day:'2-digit', hour:'2-digit', minute:'2-digit', second:'2-digit', hour12:false
})
function duration(ms: number) {
  const s = Math.floor(ms / 1000)
  return (s >= 3600 ? Math.floor(s/3600)+'时' : '') + (s >= 60 ? Math.floor(s/60)%60+'分' : '') + s%60+'秒'
}
const spans = computed(() => (props.goal.slot_history ?? []).flatMap(x => {
  const a = Date.parse(x.start || '')
  const live = x.state === 'running'
  const b = live ? now.value : Date.parse(x.end || '')
  if (!Number.isFinite(a) || !Number.isFinite(b) || b < a) return []
  const idxs = Array.isArray(x.slot_indices) && x.slot_indices.length ? x.slot_indices : [x.slot]
  const slotList = idxs.filter((n: number) => n > 0)
  return slotList.map((slot: number) => ({ ...x, slot, slotList, a, b, live }))
}))
const legendMulti = computed(() => (props.goal.slot_history ?? []).some(x => (x.slot_indices?.length ?? 0) > 1))
const bounds = computed(() => {
  const end = spans.value.reduce((m,x) => Math.max(m,x.b), 0) || now.value
  const start = hours.value ? end - hours.value * 3600000 : Math.min(end-1000, spans.value.reduce((m,x)=>Math.min(m,x.a),end))
  return {start,end}
})
const cursor = ref<number | null>(null)
const axis = computed(() => {
  const range = bounds.value
  if (!hours.value || cursor.value === null) return range
  const end = Math.min(range.end, cursor.value)
  return { start: end - hours.value * 3600000, end }
})
let drag: { id:number; x:number; end:number; width:number; moved:boolean } | null = null
let suppress = false
const presets = [1, 6, 24, 168, 0]
function zoomTime(e: WheelEvent) {
  if (drag || !e.deltaY || e.ctrlKey || e.metaKey || !spans.value.length) return
  const track = (e.currentTarget as HTMLElement).querySelector('.track')?.getBoundingClientRect()
  if (!track?.width || e.clientX < track.left || e.clientX > track.right) return
  const {start, end} = axis.value
  const latest = bounds.value.end
  const first = spans.value.reduce((min, item) => Math.min(min, item.a), latest)
  const maxSpan = Math.max(168 * 3600000, latest - first, end - start)
  const pixels = e.deltaY * (e.deltaMode === 1 ? 16 : e.deltaMode === 2 ? 600 : 1)
  const factor = Math.exp(Math.max(-0.7, Math.min(0.7, pixels * 0.002)))
  const span = Math.min(maxSpan, Math.max(Math.min(10000, latest-first || 10000), Math.round((end-start)*factor)))
  if (span === end-start) return
  e.preventDefault()
  const fraction = (e.clientX-track.left)/track.width
  const anchoredEnd = end + (span - (end-start)) * (1-fraction)
  const next = Math.min(latest, Math.max(first+span, anchoredEnd))
  hours.value = span / 3600000
  cursor.value = next >= latest ? null : next
}
function startPan(e: PointerEvent) {
  if (e.button !== 0 || drag) return
  suppress = false
  const width = (e.currentTarget as HTMLElement).querySelector('.track')?.clientWidth
  if (width && hours.value) drag = {id:e.pointerId,x:e.clientX,end:axis.value.end,width,moved:false}
}
function movePan(e: PointerEvent) {
  if (!drag || drag.id !== e.pointerId) return
  const dx = e.clientX - drag.x
  if (!drag.moved && Math.abs(dx) < 5) return
  if (!drag.moved) (e.currentTarget as HTMLElement).setPointerCapture(e.pointerId)
  drag.moved = suppress = true
  const span = hours.value * 3600000
  const earliest = spans.value.reduce((m,x)=>Math.min(m,x.a),bounds.value.end)
  const next = Math.max(earliest + span, drag.end - dx * span / drag.width)
  cursor.value = next >= bounds.value.end ? null : next
}
function stopPan(e: PointerEvent) {
  if (drag?.id === e.pointerId) drag = null
}
function guard(e:MouseEvent) {
  if (suppress && e.detail) { e.stopPropagation(); e.preventDefault() }
  suppress = false
}
const rows = computed(() => {
  const {start,end} = axis.value
  const items = spans.value.filter(x=>x.b>=start && x.a<=end)
  const ids = new Set([...Array.from({length:props.goal.n},(_,i)=>i+1), ...items.map(x=>x.slot), ...props.goal.held])
  return [...ids].sort((a,b)=>a-b).map(slot => {
    const bars = items.filter(x=>x.slot===slot).map(x=>{
      const left = Math.max(0,(x.a-start)/(end-start)*100)
      const width = (x.b-start)/(end-start)*100-left
      const state = x.live ? '运行中' : x.state==='interrupted' ? '中断' : x.result || x.state
      const label = 'EXP-'+x.serial+' · '+(x.device || '设备未记录')+(x.slotList.length > 1 ? ' · 占槽 '+x.slotList.join('、') : '')+' · '+state+' · '+duration(x.b-x.a)
      return {...x, label, left, width, tone:x.live?'active':/中断|失败|error|fail/.test(state)?'stop':'done',
        title:label+'\n'+time(x.a)+' → '+(x.live?'现在':time(x.b))}
    })
    return {slot,bars}
  })
})
</script>
<template>
  <details open class="panel timeline">
    <summary>槽位占用时间图</summary>
    <div class="legend">
      <select v-model="hours" @change="cursor=null" aria-label="槽位时间范围">
        <option v-if="!presets.includes(hours)" :value="hours">自定义 · {{ duration(Math.round(hours * 3600000)) }}</option>
        <option v-for="h in presets" :key="h" :value="h">{{ h ? h+' 小时' : '全部历史' }}</option>
      </select>
      <button v-if="cursor!==null" type="button" @click="cursor=null">回到最新</button>
      <small>滚轮缩放 · 左右拖动查看历史</small>
      <span>🟢 运行中　🔵 已结束　🟠 失败或中断</span>
      <small>按派发至结束计时 · 截至最近活动 · 东八区<template v-if="legendMulti"> · 多 GPU 实验在所占槽位各绘制一段</template></small>
    </div>
    <div v-if="spans.length" class="chart" :class="{pannable:hours}" @wheel="zoomTime" @pointerdown="startPan" @pointermove="movePan" @pointerup="stopPan" @pointercancel="stopPan" @lostpointercapture.self="stopPan" @click.capture="guard">
      <div class="line axis"><span>槽号</span><div class="ticks"><span v-for="n in [0,1,2]" :key="n">{{ time(axis.start+(axis.end-axis.start)*n/2) }}</span></div></div>
      <div v-for="r in rows" :key="r.slot" class="line">
        <b :class="{held:goal.held.includes(r.slot)}">#{{ r.slot }} {{ goal.held.includes(r.slot)?'冻结':'' }}</b>
        <div class="track">
          <button v-for="x in r.bars" :key="x.id" :title="x.title" :aria-label="x.title" :class="x.tone"
            :style="{left:x.left+'%',width:x.width+'%'}" @click="$emit('open',x.id)">{{ x.label }}</button>
        </div>
      </div>
    </div>
    <p v-else>暂无可用的槽位时间记录</p>
    <small>悬停查看完整起止时间和持有时长，点击查看报告。冻结仅标当前状态。{{ (goal.slot_history?.length ?? 0)-spans.length }} 条时间或槽号不完整，未绘制。</small>
  </details>
</template>
<style scoped>
.timeline{margin:12px 0;min-width:0}
summary{cursor:pointer;font-weight:600}
.legend,.ticks{display:flex;align-items:center;justify-content:space-between;gap:8px}
.legend{flex-wrap:wrap;font-size:12px;margin:8px 0}
.chart{max-height:320px;overflow:auto}
.line{display:grid;grid-template-columns:70px 1fr;align-items:center;min-width:550px;font-size:12px;margin:4px 0}
.axis{position:sticky;top:0;background:var(--panel,#fff);z-index:2;padding:4px 0;color:#617187}
.track{height:26px;position:relative;overflow:hidden;background:repeating-linear-gradient(90deg,#d6dfed 0 1px,#edf2f8 1px 25%);border-radius:4px}
.track button{position:absolute;height:100%;min-width:3px;white-space:nowrap;text-overflow:ellipsis;overflow:hidden;text-align:left;padding:0;border:1px solid white;border-radius:4px;font:inherit;color:white;background:#315eb6}
.track .active{background:#087b62}.track .stop{background:#b94e16}
.track button:hover,.track button:focus-visible{z-index:1;outline:2px solid #172641;outline-offset:-2px}
.held{color:#ae520b}
.pannable{touch-action:pan-y;user-select:none;cursor:grab}
.pannable:active,.pannable:active button{cursor:grabbing}
</style>
