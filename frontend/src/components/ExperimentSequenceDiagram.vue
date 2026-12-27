<template>
  <section class="seq-diagram" data-testid="experiment-sequence-diagram">
    <div class="seq-head-bar">
      <div class="seq-head-title">
        <b>实验进度详情图 · 角色时序</b>
        <small class="muted">
          自上而下按时间顺序展示：每个时间点哪个角色在做什么、向其他角色发出什么消息/调用；实线=消息或调用，虚线=返回/结果，卡片=角色自身动作
        </small>
      </div>
      <div v-if="actors.length > 7" class="seq-scroll-hint-wrap" data-testid="seq-scroll-hint">
        <small class="seq-scroll-hint">共 {{ actors.length }} 个角色（含 {{ actors.length - 6 }} 个子代理），表格可左右滑动查看全部角色与箭头</small>
        <button type="button" class="small seq-scroll-btn" data-testid="seq-scroll-left" title="向左滚动" @click="scrollSeq(-1)">◀ 左移</button>
        <button type="button" class="small seq-scroll-btn" data-testid="seq-scroll-right" title="向右滚动" @click="scrollSeq(1)">右移 ▶</button>
      </div>
      <div class="seq-legend" aria-label="图例">
        <span class="seq-legend-item"><i class="seq-legend-line solid" />消息 / 调用</span>
        <span class="seq-legend-item"><i class="seq-legend-line dashed" />返回 / 结果</span>
        <span class="seq-legend-item"><i class="seq-legend-box" />自身动作</span>
        <span class="seq-legend-item"><i class="seq-legend-dot" />实时进行中</span>
      </div>
    </div>

    <div ref="scrollEl" class="seq-scroll">
      <div class="seq-inner" :style="{ minWidth: minWidth + 'px' }">
        <div class="seq-head" :style="gridStyle">
          <div class="seq-corner">时间</div>
          <div
            v-for="a in actors" :key="a.key" class="seq-actor"
            :class="['actor-' + a.key, a.kind ? 'actor-kind-' + a.kind : '']"
            :data-testid="'seq-actor-' + a.key" :title="a.full"
          >
            <span class="seq-actor-icon" aria-hidden="true">{{ actorIcon(a) }}</span>
            <b>{{ a.label }}</b>
            <small>{{ a.full }}</small>
          </div>
        </div>

        <div class="seq-body">
          <div class="seq-lifelines" aria-hidden="true">
            <i
              v-for="(a, i) in actors" :key="'life-' + a.key" class="seq-lifeline"
              :class="['actor-' + a.key, a.kind ? 'actor-kind-' + a.kind : '']" :style="lifelineStyle(i)"
            />
          </div>

          <template v-for="stage in stages" :key="'stage-' + stage.key">
            <div
              class="seq-stage-row" :class="['status-' + stage.status, { 'is-current': stage.key === currentKey }]"
              :data-testid="'seq-stage-' + stage.key" :data-status="stage.status"
            >
              <span class="seq-stage-num">{{ stageIndex(stage.key) }}</span>
              <b class="seq-stage-title">{{ stage.title }}</b>
              <span class="seq-stage-state">{{ stage.status_label }}</span>
              <small class="seq-stage-summary">{{ stage.summary }}</small>
              <small v-if="stage.time" class="seq-stage-time">{{ stage.time }}</small>
            </div>

            <template v-if="eventsFor(stage.key).length">
              <div
                v-for="ev in eventsFor(stage.key)" :key="ev.id"
                class="seq-row" :class="rowClass(ev, stage)" :style="gridStyle"
                :data-testid="'seq-event-' + ev.id" :data-from="ev.from" :data-to="ev.to"
                :data-kind="ev.kind" :data-live="ev.live ? '1' : '0'"
              >
                <div class="seq-time" :title="ev.ts || ''">
                  <span v-if="clockOf(ev)">{{ clockOf(ev) }}</span>
                  <span v-else>—</span>
                </div>

                <template v-if="isSelf(ev)">
                  <div
                    class="seq-self" :class="['actor-' + ev.from, actorKindClass(ev.from), { 'is-live': ev.live }]" :style="selfStyle(ev)"
                    :data-testid="'seq-self-' + ev.id"
                  >
                    <span class="seq-self-tag">
                      {{ actorLabel(ev.from) }} · 自身动作<i v-if="ev.live" class="seq-live-dot" />
                    </span>
                    <b>{{ ev.msg }}</b>
                  </div>
                </template>
                <template v-else>
                  <div
                    class="seq-arrow-area" :class="[arrowKindClass(ev), { reverse: isReverse(ev), 'is-live': ev.live }]"
                    :style="arrowAreaStyle(ev)" :data-testid="'seq-arrow-' + ev.id"
                  >
                    <div class="seq-arrow-label" :class="{ live: ev.live }">
                      <span class="seq-dir">
                        {{ actorLabel(ev.from) }} <span class="seq-arrow-glyph">→</span> {{ actorLabel(ev.to) }}
                        <span v-if="ev.live" class="seq-live-tag">实时</span>
                      </span>
                      <b>{{ ev.msg }}</b>
                    </div>
                    <div class="seq-line" :class="{ dashed: isDashed(ev), reverse: isReverse(ev), live: ev.live }">
                      <span class="seq-line-arrow" aria-hidden="true" />
                    </div>
                  </div>
                </template>
              </div>
            </template>

            <div
              v-else class="seq-row seq-empty-row" :style="gridStyle"
              :data-testid="'seq-placeholder-' + stage.key" :data-status="stage.status"
            >
              <div class="seq-time">—</div>
              <div
                class="seq-placeholder" :class="['status-' + stage.status, { 'is-current': stage.key === currentKey }]"
                :style="{ gridColumn: '2 / -1' }"
              >
                {{ placeholderText(stage) }}
              </div>
            </div>
          </template>
        </div>
      </div>
    </div>
  </section>
</template>

<script setup lang="ts">
import { computed, ref } from 'vue'

interface SeqActor {
  key: string
  label: string
  full: string
  kind?: string
}
interface SeqEvent {
  id: string
  from: string
  to: string
  msg: string
  ts: string
  kind: string
  seq?: number
  order?: number
  stage?: string
  live?: boolean
}
interface SeqStage {
  key: string
  title: string
  status: string
  status_label: string
  summary: string
  time: string
}
interface ProgressDto {
  stages: SeqStage[]
  current_stage: { key: string }
  sequence?: { actors: SeqActor[]; events: SeqEvent[]; count: number; live_count: number }
}

const props = defineProps<{ data: ProgressDto }>()

const FALLBACK_ACTORS: SeqActor[] = [
  { key: 'user', label: '用户', full: '用户 / 所有者' },
  { key: 'coordinator', label: '协调者', full: '协调者 Agent' },
  { key: 'platform', label: '平台', full: '平台调度与服务' },
  { key: 'executor', label: '执行者', full: '执行者 Agent' },
  { key: 'remote', label: '远端', full: '远端训练环境 / 模拟引擎' },
  { key: 'test', label: '测试环境', full: '独立测试环境' },
]
const ACTOR_ICONS: Record<string, string> = {
  user: '👤',
  coordinator: '🧭',
  platform: '⚙',
  executor: '🤖',
  remote: '🖥',
  test: '🧪',
}

const actors = computed<SeqActor[]>(() => {
  const list = props.data?.sequence?.actors
  return Array.isArray(list) && list.length ? list : FALLBACK_ACTORS
})
const stages = computed<SeqStage[]>(() => props.data?.stages || [])
const currentKey = computed(() => String(props.data?.current_stage?.key || ''))
const gridStyle = computed(() => ({
  gridTemplateColumns: `72px repeat(${actors.value.length}, minmax(150px, 1fr))`,
}))
const minWidth = computed(() => Math.max(980, 72 + actors.value.length * 150))

const events = computed<SeqEvent[]>(() => {
  const list = props.data?.sequence?.events
  return Array.isArray(list) ? list : []
})
const eventsByStage = computed<Record<string, SeqEvent[]>>(() => {
  const out: Record<string, SeqEvent[]> = {}
  for (const ev of events.value) {
    const key = String(ev.stage || '')
    if (!key) continue
    ;(out[key] ||= []).push(ev)
  }
  return out
})

const scrollEl = ref<HTMLElement | null>(null)
function scrollSeq(direction: number): void {
  const el = scrollEl.value
  if (!el) return
  const delta = Math.max(240, Math.round(el.clientWidth * 0.7)) * (direction < 0 ? -1 : 1)
  if (typeof el.scrollBy === 'function') el.scrollBy({ left: delta, behavior: 'smooth' })
  else el.scrollLeft += delta
}
function eventsFor(stageKey: string): SeqEvent[] {
  return eventsByStage.value[stageKey] || []
}
function stageIndex(key: string): number {
  return Math.max(0, stages.value.findIndex((s) => s.key === key)) + 1
}
function actorIndex(key: string): number {
  const i = actors.value.findIndex((a) => a.key === key)
  return i >= 0 ? i : 0
}
function actorLabel(key: string): string {
  return actors.value.find((a) => a.key === key)?.label || key
}
function actorIcon(a: SeqActor): string {
  if (a.kind === 'subagent') return '🧑‍🔬'
  return ACTOR_ICONS[a.key] || '●'
}
function actorKindClass(key: string): string {
  const a = actors.value.find((x) => x.key === key)
  return a?.kind ? 'actor-kind-' + a.kind : ''
}
function lifelineStyle(i: number): Record<string, string> {
  const n = Math.max(1, actors.value.length)
  return { left: `calc(72px + (100% - 72px) * ${((i + 0.5) / n).toFixed(4)})` }
}
function isSelf(ev: SeqEvent): boolean {
  return ev.from === ev.to || ev.kind === 'internal'
}
function isReverse(ev: SeqEvent): boolean {
  return actorIndex(ev.from) > actorIndex(ev.to)
}
function isDashed(ev: SeqEvent): boolean {
  return ev.kind === 'reply' || ev.kind === 'return' || ev.kind === 'live'
}
function arrowKindClass(ev: SeqEvent): string {
  return `arrow-kind-${ev.kind || 'message'}`
}
function selfStyle(ev: SeqEvent): Record<string, string> {
  return { gridColumn: `${actorIndex(ev.from) + 2}` }
}
function arrowAreaStyle(ev: SeqEvent): Record<string, string> {
  const from = actorIndex(ev.from)
  const to = actorIndex(ev.to)
  const lo = Math.min(from, to)
  const hi = Math.max(from, to)
  const span = hi - lo + 1
  const fromPct = ((from - lo + 0.5) / span) * 100
  const toPct = ((to - lo + 0.5) / span) * 100
  return {
    gridColumn: `${lo + 2} / ${hi + 3}`,
    '--line-left': `${Math.min(fromPct, toPct).toFixed(2)}%`,
    '--line-width': `${Math.abs(toPct - fromPct).toFixed(2)}%`,
  }
}
function rowClass(ev: SeqEvent, stage: SeqStage): any[] {
  const tone = ev.live
    ? 'tone-live'
    : stage.status === 'failed'
      ? 'tone-failed'
      : stage.key === currentKey.value
        ? 'tone-current'
        : 'tone-done'
  return [tone, { 'stage-current': stage.key === currentKey.value, 'is-live-row': !!ev.live }]
}
function clockOf(ev: SeqEvent): string {
  const text = String(ev.ts || '')
  const m = text.match(/\d{2}:\d{2}(?::\d{2})?/)
  return m ? m[0] : ''
}
function placeholderText(stage: SeqStage): string {
  if (stage.status === 'pending') return '尚未到达 · 等待前置阶段完成'
  if (stage.status === 'skipped') return '已跳过 · 未进入该阶段'
  if (stage.status === 'current') return '进行中 · 等待事件…'
  if (stage.status === 'failed') return stage.summary || '失败'
  return stage.summary || '已完成 · 无额外消息'
}
</script>

<style scoped>
.seq-diagram {
  border: 1px solid #e2e9f3;
  border-radius: 12px;
  padding: 12px 14px 10px;
  background: #fbfdff;
}
.seq-head-bar {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 8px 14px;
  flex-wrap: wrap;
  margin-bottom: 8px;
}
.seq-head-title { display: flex; flex-direction: column; gap: 3px; min-width: 0; }
.seq-head-title b { font-size: 13px; color: #1c2b44; }
.seq-head-title small { font-size: 11px; line-height: 1.4; }
.seq-legend { display: flex; align-items: center; gap: 4px 12px; flex-wrap: wrap; }
.seq-legend-item { display: inline-flex; align-items: center; gap: 5px; font-size: 11px; color: #667890; white-space: nowrap; }
.seq-legend-line { display: inline-block; width: 22px; height: 0; border-top: 2px solid #476a9e; position: relative; }
.seq-legend-line::after {
  content: ''; position: absolute; right: -1px; top: -4px;
  border-left: 6px solid #476a9e; border-top: 4px solid transparent; border-bottom: 4px solid transparent;
}
.seq-legend-line.dashed { border-top-style: dashed; border-top-color: #7c93b3; }
.seq-legend-line.dashed::after { border-left-color: #7c93b3; }
.seq-legend-box { display: inline-block; width: 14px; height: 9px; border: 1.5px solid #7b5cd6; border-radius: 3px; background: #f5f2ff; }
.seq-legend-dot { display: inline-block; width: 8px; height: 8px; border-radius: 50%; background: #e08a1e; box-shadow: 0 0 0 2px rgba(224, 138, 30, .22); }

.seq-scroll-hint-wrap { display: inline-flex; align-items: center; gap: 6px; flex-wrap: wrap; }
.seq-scroll-btn { padding: 1px 8px; font-size: 11px; line-height: 1.6; }
.seq-scroll-hint { font-size: 11px; color: #9a5b00; background: #fff6e5; border: 1px solid #f0c98e; border-radius: 6px; padding: 2px 8px; white-space: nowrap; }
.seq-scroll {
  overflow-x: auto; padding-bottom: 6px;
  scrollbar-width: thin; scrollbar-color: #9fb3cc #eef3fa;
}
.seq-scroll::-webkit-scrollbar { height: 10px; }
.seq-scroll::-webkit-scrollbar-track { background: #eef3fa; border-radius: 6px; }
.seq-scroll::-webkit-scrollbar-thumb { background: #9fb3cc; border-radius: 6px; }
.seq-scroll::-webkit-scrollbar-thumb:hover { background: #7f97b5; }
.seq-inner { width: 100%; }

.seq-head,
.seq-row { display: grid; column-gap: 0; align-items: stretch; }
.seq-head { position: sticky; top: 0; z-index: 3; background: #fbfdff; border-bottom: 1px solid #e2e9f3; }
.seq-corner {
  display: flex; align-items: flex-end; justify-content: center;
  font-size: 11px; color: #8899ad; padding-bottom: 6px;
}
.seq-actor {
  display: flex; flex-direction: column; align-items: center; justify-content: flex-end; gap: 2px;
  padding: 6px 4px 8px; text-align: center; position: relative; min-width: 0;
  border-bottom: 3px solid transparent;
}
.seq-actor b { font-size: 12px; color: #1c2b44; white-space: nowrap; }
.seq-actor small { font-size: 10px; color: #7b8da3; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; max-width: 100%; }
.seq-actor-icon { font-size: 15px; line-height: 1; }
.seq-actor.actor-user { border-bottom-color: #2f8f6b; }
.seq-actor.actor-coordinator { border-bottom-color: #7b5cd6; }
.seq-actor.actor-platform { border-bottom-color: #2f5adb; }
.seq-actor.actor-executor { border-bottom-color: #d98a1c; }
.seq-actor.actor-remote { border-bottom-color: #0e8a9c; }
.seq-actor.actor-test { border-bottom-color: #c0563b; }
.seq-actor.actor-kind-subagent { border-bottom-color: #b0569a; }

.seq-body { position: relative; }
.seq-lifelines { position: absolute; inset: 0; pointer-events: none; z-index: 0; }
.seq-lifeline {
  position: absolute; top: 0; bottom: 0; width: 0;
  border-left: 1px dashed #d5dfec;
}
.seq-lifeline.actor-user { border-left-color: rgba(47, 143, 107, .35); }
.seq-lifeline.actor-coordinator { border-left-color: rgba(123, 92, 214, .35); }
.seq-lifeline.actor-platform { border-left-color: rgba(47, 90, 219, .35); }
.seq-lifeline.actor-executor { border-left-color: rgba(217, 138, 28, .4); }
.seq-lifeline.actor-remote { border-left-color: rgba(14, 138, 156, .35); }
.seq-lifeline.actor-test { border-left-color: rgba(192, 86, 59, .35); }
.seq-lifeline.actor-kind-subagent { border-left-color: rgba(176, 86, 154, .38); }

.seq-stage-row {
  position: relative; z-index: 1;
  display: flex; align-items: center; gap: 8px; flex-wrap: wrap;
  margin: 10px 0 6px; padding: 5px 10px;
  border-radius: 8px; border: 1px solid #e2e9f3; background: #f2f6fc;
  font-size: 12px; color: #3d4f68;
}
.seq-stage-row.status-done { background: #f2f7ff; border-color: #d3e2fa; }
.seq-stage-row.status-current { background: #fff6e5; border-color: #e8b262; box-shadow: 0 0 0 2px rgba(224, 138, 30, .15); }
.seq-stage-row.status-failed { background: #fff3f2; border-color: #e3a39d; }
.seq-stage-row.status-skipped,
.seq-stage-row.status-pending { background: #f7f9fc; border-style: dashed; color: #7b8da3; }
.seq-stage-num {
  display: inline-flex; align-items: center; justify-content: center;
  width: 18px; height: 18px; border-radius: 50%;
  background: #e3ecfa; color: #2f5adb; font-size: 11px; font-weight: 700;
}
.seq-stage-row.status-current .seq-stage-num { background: #e08a1e; color: #fff; }
.seq-stage-row.status-failed .seq-stage-num { background: #c0392b; color: #fff; }
.seq-stage-title { color: #1c2b44; }
.seq-stage-state { font-size: 11px; color: #52657d; }
.seq-stage-row.status-current .seq-stage-state { color: #9a5b00; font-weight: 700; }
.seq-stage-row.status-failed .seq-stage-state { color: #b0322c; font-weight: 700; }
.seq-stage-summary { color: #52657d; font-size: 11px; flex: 1 1 200px; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.seq-stage-time { color: #8899ad; font-size: 11px; white-space: nowrap; }

.seq-row { position: relative; z-index: 1; min-height: 34px; align-items: stretch; }
.seq-time {
  display: flex; align-items: center; justify-content: flex-end;
  padding: 4px 8px 4px 0; font-size: 11px; color: #8899ad; font-variant-numeric: tabular-nums;
  white-space: nowrap;
}
.seq-row.tone-live .seq-time { color: #b06a00; font-weight: 600; }

.seq-arrow-area {
  position: relative; display: flex; flex-direction: column; align-items: center;
  padding: 3px 6px 20px; min-width: 0; color: #476a9e;
}
.seq-arrow-label {
  position: relative; z-index: 1; max-width: 100%;
  display: flex; flex-direction: column; align-items: center; gap: 1px;
  padding: 4px 8px; border-radius: 8px;
  background: #fff; border: 1px solid #dbe6f5;
  box-shadow: 0 1px 2px rgba(28, 43, 68, .04);
  text-align: center; word-break: break-word;
}
.seq-arrow-label b { font-size: 12px; font-weight: 600; color: #1c2b44; line-height: 1.35; }
.seq-dir { font-size: 10px; color: #6b7f99; white-space: nowrap; }
.seq-arrow-glyph { color: #476a9e; font-weight: 700; }
.seq-live-tag {
  display: inline-block; margin-left: 4px; padding: 0 5px; border-radius: 999px;
  background: #fff1d9; color: #9a5b00; font-size: 10px; font-weight: 700;
}
.seq-arrow-label.live { border-color: #e8b262; background: #fffaf0; }

.seq-line {
  position: absolute; bottom: 7px; left: var(--line-left); width: var(--line-width);
  border-top: 2px solid currentColor; height: 0;
}
.seq-line.dashed { border-top-style: dashed; }
.seq-line-arrow {
  position: absolute; right: -1px; top: -5px; width: 0; height: 0;
  border-left: 8px solid currentColor;
  border-top: 5px solid transparent; border-bottom: 5px solid transparent;
}
.seq-line.reverse .seq-line-arrow {
  right: auto; left: -1px;
  border-left: 0; border-right: 8px solid currentColor;
}
.seq-line.live { border-top-width: 2px; }

.arrow-kind-reply,
.arrow-kind-return { color: #7c93b3; }
.arrow-kind-notice { color: #7b5cd6; }
.arrow-kind-request { color: #476a9e; }
.arrow-kind-decision { color: #2f8f6b; }
.arrow-kind-abort { color: #c0392b; }
.arrow-kind-question { color: #b06a00; }
.arrow-kind-live { color: #d98a1c; }

.seq-row.tone-failed .seq-arrow-label { border-color: #efc1bc; background: #fff7f6; }
.seq-row.tone-current .seq-arrow-label { border-color: #f0c98e; background: #fffbf3; }
.seq-row.stage-current .seq-time { color: #9a5b00; }
.seq-row.is-live-row .seq-arrow-label { box-shadow: 0 0 0 2px rgba(224, 138, 30, .12); }

.seq-self {
  margin: 3px 6px; padding: 4px 8px; border-radius: 8px;
  border: 1.5px solid #7b5cd6; background: #f8f5ff;
  display: flex; flex-direction: column; gap: 2px; align-self: center; min-width: 0;
  word-break: break-word;
}
.seq-self b { font-size: 12px; font-weight: 600; color: #1c2b44; line-height: 1.35; }
.seq-self-tag { font-size: 10px; color: #6b5aa8; display: inline-flex; align-items: center; gap: 4px; }
.seq-self.actor-user { border-color: #2f8f6b; background: #f3fbf7; }
.seq-self.actor-user .seq-self-tag { color: #2a7a5b; }
.seq-self.actor-coordinator { border-color: #7b5cd6; background: #f8f5ff; }
.seq-self.actor-platform { border-color: #2f5adb; background: #f3f7ff; }
.seq-self.actor-platform .seq-self-tag { color: #2f5adb; }
.seq-self.actor-executor { border-color: #d98a1c; background: #fff8ec; }
.seq-self.actor-executor .seq-self-tag { color: #9a5b00; }
.seq-self.actor-remote { border-color: #0e8a9c; background: #f0fbfd; }
.seq-self.actor-remote .seq-self-tag { color: #0b6d7c; }
.seq-self.actor-test { border-color: #c0563b; background: #fff5f1; }
.seq-self.actor-kind-subagent { border-color: #b0569a; background: #fdf4fb; }
.seq-self.actor-kind-subagent .seq-self-tag { color: #8a3f78; }
.seq-self.is-live { box-shadow: 0 0 0 2px rgba(224, 138, 30, .16); }

.seq-live-dot {
  display: inline-block; width: 6px; height: 6px; margin-left: 3px; border-radius: 50%;
  background: #e08a1e; box-shadow: 0 0 0 2px rgba(224, 138, 30, .22);
  animation: seq-live-pulse 1.4s ease-in-out infinite;
}
@keyframes seq-live-pulse {
  0%, 100% { transform: scale(1); opacity: 1; }
  50% { transform: scale(1.35); opacity: .65; }
}

.seq-placeholder {
  margin: 3px 8px 3px 4px; padding: 5px 10px; border-radius: 8px;
  border: 1px dashed #cfdaea; background: #f8fafd; color: #7b8da3; font-size: 11px;
}
.seq-placeholder.status-failed { border-color: #e3a39d; background: #fff7f6; color: #b0322c; }
.seq-placeholder.status-current { border-color: #e8b262; background: #fffaf0; color: #9a5b00; }
.seq-placeholder.status-done { border-style: solid; border-color: #d3e2fa; background: #f7faff; color: #52657d; }
</style>
