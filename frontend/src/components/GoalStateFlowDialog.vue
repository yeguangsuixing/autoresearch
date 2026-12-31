<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { stateClass } from '../utils/format'

/**
 * 目标状态转换图弹窗：点击目标详情页标题旁的状态胶囊打开。
 * 展示目标各状态与转换条件（与后端 goals.py / sim.py / controls.py 的实际流转一致）：
 * 主流程（待开始 → 研究中 → 达标收尾 → 已达成）、可恢复分支（已暂停 / 干预中）、终态出口（已终止 / 已修订），
 * 并高亮当前状态、列出从当前状态可执行的转换。
 */
const props = withDefaults(defineProps<{ currentState?: string }>(), { currentState: '' })

type Tone = 'idle' | 'run' | 'warn' | 'done' | 'stop'

interface StateNode { key: string; desc: string; tone: Tone }

const STATE_META: Record<string, StateNode> = {
  待开始: { key: '待开始', tone: 'idle', desc: '目标已创建，尚未开始研究；可编辑目标、删除目标。' },
  研究中: { key: '研究中', tone: 'run', desc: '调度器持续派发实验；只有该状态才生效「目标持续优化」。' },
  已暂停: { key: '已暂停', tone: 'warn', desc: '用户暂停派发，在途实验继续完成；可恢复研究。' },
  干预中: { key: '干预中', tone: 'warn', desc: '全部槽位被冻结或人工停止全部实验；需释放冻结槽位才能恢复。' },
  达标收尾: { key: '达标收尾', tone: 'run', desc: '达到预设指标且未持续优化：停止派发，等待在途实验结束。' },
  已达成: { key: '已达成', tone: 'done', desc: '达标收尾完成（无在途实验）后的终态。' },
  已终止: { key: '已终止', tone: 'stop', desc: '用户终止研究并中断在途实验，保留中断记录。' },
  已修订: { key: '已修订', tone: 'stop', desc: '基于该目标创建修订目标后，原目标进入的终态。' },
}

const TRANSITION_STATES = ['暂停中', '恢复中', '终止中']
const TRANSITION_BASE: Record<string, string> = { 暂停中: '研究中', 恢复中: '已暂停', 终止中: '研究中' }

interface Edge { to: string; label: string; note?: string }

/** 从某状态出发可执行的转换（与后端状态机一致） */
const OUTGOING: Record<string, Edge[]> = {
  待开始: [
    { to: '研究中', label: '开始研究（需已配置 Agent 且训练契约通过）' },
    { to: '已终止', label: '终止', note: '短暂显示「终止中」' },
  ],
  研究中: [
    { to: '已暂停', label: '暂停', note: '短暂显示「暂停中」' },
    { to: '干预中', label: '冻结全部槽位 / 人工停止全部实验' },
    { to: '达标收尾', label: '达到预设指标（未开启持续优化或持续优化未生效）' },
    { to: '已终止', label: '终止', note: '短暂显示「终止中」' },
  ],
  已暂停: [
    { to: '研究中', label: '恢复研究', note: '短暂显示「恢复中」' },
    { to: '已终止', label: '终止', note: '短暂显示「终止中」' },
  ],
  干预中: [
    { to: '研究中', label: '释放全部冻结槽位（人工恢复 / 协调者解冻）' },
    { to: '已修订', label: '创建修订目标' },
    { to: '已终止', label: '终止', note: '短暂显示「终止中」' },
  ],
  达标收尾: [
    { to: '已达成', label: '在途实验全部结束' },
    { to: '已终止', label: '终止', note: '短暂显示「终止中」' },
  ],
  已达成: [],
  已终止: [],
  已修订: [],
}

const baseState = computed(() => TRANSITION_BASE[props.currentState] || props.currentState)
const isTransitional = computed(() => TRANSITION_STATES.includes(props.currentState))
const currentNode = computed<StateNode | null>(() => STATE_META[baseState.value] || null)
const outgoing = computed(() => OUTGOING[baseState.value] || [])

function toneOf(key: string): Tone {
  return STATE_META[key]?.tone || 'idle'
}

const open = ref(false)
const dialogEl = ref<HTMLElement | null>(null)

function show() {
  open.value = true
  setTimeout(() => dialogEl.value?.focus(), 0)
}
function close() {
  open.value = false
}
function onKeydown(e: KeyboardEvent) {
  if (e.key === 'Escape' && open.value) close()
}
onMounted(() => document.addEventListener('keydown', onKeydown))
onBeforeUnmount(() => document.removeEventListener('keydown', onKeydown))

defineExpose({ show, close })
</script>

<template>
  <button
    type="button"
    class="em gsf-trigger"
    :class="stateClass(currentState)"
    data-testid="goal-state-trigger"
    aria-haspopup="dialog"
    :aria-expanded="open ? 'true' : 'false'"
    :title="`当前状态「${currentState}」，点击查看目标状态转换图`"
    @click="show"
  >
    {{ currentState }}<span class="gsf-trigger-icon" aria-hidden="true">?</span>
  </button>

  <Teleport to="body">
    <div
      v-if="open"
      class="gsf-backdrop"
      data-testid="goal-state-flow-dialog"
      @click.self="close"
    >
      <div
        ref="dialogEl"
        class="gsf-modal"
        role="dialog"
        aria-modal="true"
        aria-labelledby="gsf-title"
        tabindex="-1"
      >
        <header class="gsf-head">
          <div>
            <h3 id="gsf-title">目标状态转换图</h3>
            <p class="gsf-sub">
              当前状态：<b class="gsf-current-name" :class="'tone-' + toneOf(baseState)">{{ currentState }}</b>
              <template v-if="isTransitional">（过渡态，后台操作完成后转入「{{ baseState }}」）</template>
              <template v-else-if="currentNode"> · {{ currentNode.desc }}</template>
            </p>
          </div>
          <button type="button" class="gsf-close" data-testid="goal-state-flow-close" aria-label="关闭状态转换图" @click="close">关闭</button>
        </header>

        <div class="gsf-legend" aria-label="图例">
          <span class="gsf-legend-item"><i class="gsf-swatch tone-idle" />待开始</span>
          <span class="gsf-legend-item"><i class="gsf-swatch tone-run" />研究中 / 达标收尾</span>
          <span class="gsf-legend-item"><i class="gsf-swatch tone-warn" />已暂停 / 干预中</span>
          <span class="gsf-legend-item"><i class="gsf-swatch tone-done" />已达成</span>
          <span class="gsf-legend-item"><i class="gsf-swatch tone-stop" />已终止 / 已修订</span>
          <span class="gsf-legend-item"><i class="gsf-arrow-sample" />状态转换 →</span>
        </div>

        <section class="gsf-section" aria-label="主流程">
          <div class="gsf-section-title">主流程</div>
          <div class="gsf-flow-main" data-testid="gsf-main-flow">
            <div class="gsf-step">
              <div class="gsf-node" :class="['tone-' + toneOf('待开始'), { 'is-current': baseState === '待开始' }]" data-testid="gsf-node-待开始">
                <span class="gsf-node-dot" aria-hidden="true" />
                <b>待开始</b>
                <small>{{ STATE_META['待开始'].desc }}</small>
                <span v-if="baseState === '待开始'" class="gsf-current-tag">当前</span>
              </div>
            </div>
            <div class="gsf-arrow" data-testid="gsf-edge-待开始-研究中">
              <span class="gsf-arrow-label">开始研究</span>
              <span class="gsf-arrow-line" />
            </div>
            <div class="gsf-step">
              <div class="gsf-node" :class="['tone-' + toneOf('研究中'), { 'is-current': baseState === '研究中' }]" data-testid="gsf-node-研究中">
                <span class="gsf-node-dot" aria-hidden="true" />
                <b>研究中</b>
                <small>{{ STATE_META['研究中'].desc }}</small>
                <span v-if="baseState === '研究中'" class="gsf-current-tag">当前</span>
              </div>
              <div class="gsf-loop-hint" data-testid="gsf-continue-hint">开启「目标持续优化」且处于研究中：达标后不进入达标收尾，继续优化</div>
            </div>
            <div class="gsf-arrow" data-testid="gsf-edge-研究中-达标收尾">
              <span class="gsf-arrow-label">达到预设指标<br />（未持续优化）</span>
              <span class="gsf-arrow-line" />
            </div>
            <div class="gsf-step">
              <div class="gsf-node" :class="['tone-' + toneOf('达标收尾'), { 'is-current': baseState === '达标收尾' }]" data-testid="gsf-node-达标收尾">
                <span class="gsf-node-dot" aria-hidden="true" />
                <b>达标收尾</b>
                <small>{{ STATE_META['达标收尾'].desc }}</small>
                <span v-if="baseState === '达标收尾'" class="gsf-current-tag">当前</span>
              </div>
            </div>
            <div class="gsf-arrow" data-testid="gsf-edge-达标收尾-已达成">
              <span class="gsf-arrow-label">在途实验<br />全部结束</span>
              <span class="gsf-arrow-line" />
            </div>
            <div class="gsf-step">
              <div class="gsf-node" :class="['tone-' + toneOf('已达成'), { 'is-current': baseState === '已达成' }]" data-testid="gsf-node-已达成">
                <span class="gsf-node-dot" aria-hidden="true" />
                <b>已达成</b>
                <small>{{ STATE_META['已达成'].desc }}</small>
                <span v-if="baseState === '已达成'" class="gsf-current-tag">当前</span>
              </div>
            </div>
          </div>
        </section>

        <section class="gsf-section" aria-label="可恢复分支">
          <div class="gsf-section-title">可恢复分支（均可回到「研究中」）</div>
          <div class="gsf-branches">
            <div class="gsf-branch">
              <div class="gsf-branch-head">暂停 / 恢复</div>
              <div class="gsf-branch-row">
                <span class="gsf-pill tone-run">研究中</span>
                <span class="gsf-mini-arrow"><span class="gsf-mini-arrow-label">暂停</span><span class="gsf-arrow-line" /></span>
                <div class="gsf-node gsf-node-sm" :class="['tone-' + toneOf('已暂停'), { 'is-current': baseState === '已暂停' }]" data-testid="gsf-node-已暂停">
                  <span class="gsf-node-dot" aria-hidden="true" />
                  <b>已暂停</b>
                  <span v-if="baseState === '已暂停'" class="gsf-current-tag">当前</span>
                </div>
              </div>
              <div class="gsf-branch-row">
                <div class="gsf-node gsf-node-sm" :class="['tone-' + toneOf('已暂停'), { 'is-current': baseState === '已暂停' }]">
                  <span class="gsf-node-dot" aria-hidden="true" />
                  <b>已暂停</b>
                </div>
                <span class="gsf-mini-arrow"><span class="gsf-mini-arrow-label">恢复</span><span class="gsf-arrow-line" /></span>
                <span class="gsf-pill tone-run">研究中</span>
              </div>
              <small class="gsf-branch-desc">{{ STATE_META['已暂停'].desc }}</small>
            </div>

            <div class="gsf-branch">
              <div class="gsf-branch-head">人工干预</div>
              <div class="gsf-branch-row">
                <span class="gsf-pill tone-run">研究中</span>
                <span class="gsf-mini-arrow"><span class="gsf-mini-arrow-label">冻结全部槽位 / 人工停止全部</span><span class="gsf-arrow-line" /></span>
                <div class="gsf-node gsf-node-sm" :class="['tone-' + toneOf('干预中'), { 'is-current': baseState === '干预中' }]" data-testid="gsf-node-干预中">
                  <span class="gsf-node-dot" aria-hidden="true" />
                  <b>干预中</b>
                  <span v-if="baseState === '干预中'" class="gsf-current-tag">当前</span>
                </div>
              </div>
              <div class="gsf-branch-row">
                <div class="gsf-node gsf-node-sm" :class="['tone-' + toneOf('干预中'), { 'is-current': baseState === '干预中' }]">
                  <span class="gsf-node-dot" aria-hidden="true" />
                  <b>干预中</b>
                </div>
                <span class="gsf-mini-arrow"><span class="gsf-mini-arrow-label">释放全部冻结槽位</span><span class="gsf-arrow-line" /></span>
                <span class="gsf-pill tone-run">研究中</span>
              </div>
              <small class="gsf-branch-desc">{{ STATE_META['干预中'].desc }}</small>
            </div>
          </div>
        </section>

        <section class="gsf-section" aria-label="终态出口">
          <div class="gsf-section-title">终态出口（只读，可归档）</div>
          <div class="gsf-exits">
            <div class="gsf-exit">
              <div class="gsf-exit-sources">
                <span class="gsf-pill tone-idle">待开始</span>
                <span class="gsf-pill tone-run">研究中</span>
                <span class="gsf-pill tone-warn">已暂停</span>
                <span class="gsf-pill tone-warn">干预中</span>
                <span class="gsf-pill tone-run">达标收尾</span>
              </div>
              <div class="gsf-exit-arrow"><span class="gsf-exit-label">终止（短暂显示「终止中」）</span><span class="gsf-arrow-line tone-stop" /></div>
              <div class="gsf-node gsf-node-sm" :class="['tone-' + toneOf('已终止'), { 'is-current': baseState === '已终止' }]" data-testid="gsf-node-已终止">
                <span class="gsf-node-dot" aria-hidden="true" />
                <b>已终止</b>
                <span v-if="baseState === '已终止'" class="gsf-current-tag">当前</span>
              </div>
            </div>
            <div class="gsf-exit">
              <div class="gsf-exit-sources">
                <span class="gsf-pill tone-warn">干预中</span>
              </div>
              <div class="gsf-exit-arrow"><span class="gsf-exit-label">创建修订目标</span><span class="gsf-arrow-line tone-stop" /></div>
              <div class="gsf-node gsf-node-sm" :class="['tone-' + toneOf('已修订'), { 'is-current': baseState === '已修订' }]" data-testid="gsf-node-已修订">
                <span class="gsf-node-dot" aria-hidden="true" />
                <b>已修订</b>
                <span v-if="baseState === '已修订'" class="gsf-current-tag">当前</span>
              </div>
            </div>
          </div>
          <p class="gsf-foot muted">
            已终止 / 已达成 / 已修订为终态（只读），可归档；「暂停中 / 恢复中 / 终止中」是后台操作执行期间的过渡展示状态。
          </p>
        </section>

        <section class="gsf-notes" data-testid="gsf-outgoing">
          <p class="gsf-note-title">从「{{ currentState }}」出发可执行：</p>
          <ul v-if="outgoing.length" class="gsf-out-list">
            <li v-for="e in outgoing" :key="e.to + e.label">
              <span class="gsf-out-arrow" aria-hidden="true">→</span>
              <b :class="'tone-text-' + toneOf(e.to)">{{ e.to }}</b>
              <span>{{ e.label }}</span>
              <small v-if="e.note" class="muted">{{ e.note }}</small>
            </li>
          </ul>
          <p v-else class="muted" data-testid="gsf-outgoing-empty">终态，无后续状态转换。</p>
        </section>
      </div>
    </div>
  </Teleport>
</template>

<style scoped>
.gsf-trigger {
  cursor: pointer;
  display: inline-flex;
  align-items: center;
  gap: 4px;
  border: 1px solid transparent;
  line-height: 1.5;
}
.gsf-trigger:hover { border-color: #b9cdf0; filter: brightness(0.97); }
.gsf-trigger-icon {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 13px;
  height: 13px;
  border-radius: 50%;
  border: 1px solid currentColor;
  font-size: 9px;
  line-height: 1;
  opacity: .72;
}

.gsf-backdrop {
  position: fixed;
  inset: 0;
  z-index: 3000;
  display: flex;
  align-items: flex-start;
  justify-content: center;
  padding: 28px 16px;
  overflow-y: auto;
  background: rgba(15, 30, 52, .45);
}
.gsf-modal {
  width: min(1120px, 100%);
  padding: 18px 22px 16px;
  border-radius: 14px;
  background: #fff;
  box-shadow: 0 24px 64px rgba(15, 35, 70, .28);
  color: #1f334d;
  outline: none;
}
.gsf-head { display: flex; align-items: flex-start; justify-content: space-between; gap: 12px; margin-bottom: 10px; }
.gsf-head h3 { margin: 0 0 5px; font-size: 18px; }
.gsf-sub { margin: 0; font-size: 13px; color: #5c708a; line-height: 1.6; }
.gsf-current-name { padding: 1px 8px; border-radius: 999px; font-size: 12px; }
.gsf-current-name.tone-run { background: #e0f7f0; color: #0b7a58; }
.gsf-current-name.tone-warn { background: #fff3de; color: #ab6110; }
.gsf-current-name.tone-done { background: #e6eeff; color: #2455cc; }
.gsf-current-name.tone-stop { background: #ffe9e8; color: #b0322c; }
.gsf-current-name.tone-idle { background: #eef2f8; color: #52657d; }
.gsf-close {
  flex: none;
  padding: 4px 14px;
  border: 1px solid #d5e0ef;
  border-radius: 7px;
  background: #fff;
  color: #33475f;
  font-size: 13px;
  cursor: pointer;
}
.gsf-close:hover { background: #f4f8ff; border-color: #b9cdf0; }

.gsf-legend {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px 16px;
  margin: 0 0 10px;
  font-size: 12px;
  color: #5c708a;
}
.gsf-legend-item { display: inline-flex; align-items: center; gap: 5px; }
.gsf-swatch { display: inline-block; width: 12px; height: 12px; border-radius: 4px; border: 1px solid #c9dbf7; }
.gsf-swatch.tone-run { background: #e0f7f0; border-color: #9ed8c4; }
.gsf-swatch.tone-warn { background: #fff3de; border-color: #ecc88c; }
.gsf-swatch.tone-done { background: #e6eeff; border-color: #a9c1f2; }
.gsf-swatch.tone-stop { background: #ffe9e8; border-color: #eab2ad; }
.gsf-swatch.tone-idle { background: #eef2f8; border-color: #c9d3e1; }
.gsf-arrow-sample { position: relative; display: inline-block; width: 26px; height: 2px; background: #3d6bea; }
.gsf-arrow-sample::after {
  content: '';
  position: absolute;
  right: -1px;
  top: -3px;
  border-top: 4px solid transparent;
  border-bottom: 4px solid transparent;
  border-left: 7px solid #3d6bea;
}

.gsf-section {
  margin-bottom: 12px;
  padding: 10px 12px 12px;
  border: 1px solid #e0e8f3;
  border-radius: 10px;
  background: #f8fafd;
}
.gsf-section-title { font-size: 12px; font-weight: 600; color: #5c708a; margin-bottom: 8px; }

.gsf-flow-main {
  display: grid;
  grid-template-columns: minmax(0, 1.15fr) 96px minmax(0, 1.15fr) 96px minmax(0, 1fr) 78px minmax(0, 1fr);
  align-items: center;
  gap: 4px;
}
.gsf-step { display: flex; flex-direction: column; gap: 4px; min-width: 0; }

.gsf-node {
  position: relative;
  padding: 9px 10px;
  border: 1px solid #d6e0ee;
  border-radius: 10px;
  background: #fff;
  display: flex;
  flex-direction: column;
  gap: 2px;
  min-width: 0;
}
.gsf-node b { font-size: 13.5px; color: #17304f; }
.gsf-node small { font-size: 11.5px; line-height: 1.45; color: #6b7f97; }
.gsf-node-dot { position: absolute; top: 12px; right: 9px; width: 8px; height: 8px; border-radius: 50%; background: #c9d3e1; }
.gsf-node.tone-run { border-color: #9ed8c4; background: #f0fbf7; }
.gsf-node.tone-run .gsf-node-dot { background: #0b7a58; }
.gsf-node.tone-warn { border-color: #ecc88c; background: #fffaf0; }
.gsf-node.tone-warn .gsf-node-dot { background: #ab6110; }
.gsf-node.tone-done { border-color: #a9c1f2; background: #f4f8ff; }
.gsf-node.tone-done .gsf-node-dot { background: #2455cc; }
.gsf-node.tone-stop { border-color: #eab2ad; background: #fff5f4; }
.gsf-node.tone-stop .gsf-node-dot { background: #b0322c; }
.gsf-node.tone-idle { border-color: #c9d3e1; background: #f6f8fc; }
.gsf-node.tone-idle .gsf-node-dot { background: #52657d; }
.gsf-node.is-current {
  box-shadow: 0 0 0 2px rgba(36, 85, 204, .22), 0 2px 10px -6px rgba(29, 111, 242, .55);
  border-color: #6f93e8;
}
.gsf-current-tag {
  position: absolute;
  top: -9px;
  left: 8px;
  padding: 0 7px;
  border-radius: 999px;
  background: #2455cc;
  color: #fff;
  font-size: 10.5px;
  line-height: 1.7;
  white-space: nowrap;
}
.gsf-node-sm { padding: 6px 9px; }
.gsf-node-sm b { font-size: 12.5px; }

.gsf-arrow { display: flex; flex-direction: column; align-items: center; gap: 4px; padding: 0 2px; }
.gsf-arrow-label { font-size: 11px; color: #42597a; text-align: center; line-height: 1.35; }
.gsf-arrow-line {
  position: relative;
  display: block;
  width: 100%;
  height: 2px;
  background: #3d6bea;
  border-radius: 2px;
}
.gsf-arrow-line::after {
  content: '';
  position: absolute;
  right: -2px;
  top: -4px;
  border-top: 5px solid transparent;
  border-bottom: 5px solid transparent;
  border-left: 8px solid #3d6bea;
}
.gsf-arrow-line.tone-stop { background: #b0322c; }
.gsf-arrow-line.tone-stop::after { border-left-color: #b0322c; }

.gsf-loop-hint {
  padding: 4px 7px;
  border: 1px dashed #9ed8c4;
  border-radius: 7px;
  background: #f0fbf7;
  color: #0b5d46;
  font-size: 11px;
  line-height: 1.45;
}

.gsf-branches { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(100%, 420px), 1fr)); gap: 12px; }
.gsf-branch { padding: 9px 10px; border: 1px solid #e0e8f3; border-radius: 9px; background: #fff; }
.gsf-branch-head { font-size: 12.5px; font-weight: 600; color: #33475f; margin-bottom: 6px; }
.gsf-branch-row { display: flex; align-items: center; gap: 8px; margin: 5px 0; }
.gsf-pill {
  display: inline-block;
  padding: 3px 9px;
  border-radius: 999px;
  font-size: 12px;
  font-weight: 600;
  border: 1px solid transparent;
  white-space: nowrap;
}
.gsf-pill.tone-run { background: #e0f7f0; color: #0b7a58; border-color: #9ed8c4; }
.gsf-pill.tone-warn { background: #fff3de; color: #ab6110; border-color: #ecc88c; }
.gsf-pill.tone-idle { background: #eef2f8; color: #52657d; border-color: #c9d3e1; }
.gsf-mini-arrow { flex: 1 1 auto; display: flex; flex-direction: column; align-items: center; gap: 2px; min-width: 70px; }
.gsf-mini-arrow-label { font-size: 10.5px; color: #42597a; text-align: center; line-height: 1.3; }
.gsf-branch-desc { display: block; margin-top: 4px; font-size: 11.5px; color: #6b7f97; line-height: 1.45; }

.gsf-exits { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(100%, 460px), 1fr)); gap: 12px; }
.gsf-exit { display: flex; align-items: center; gap: 10px; padding: 9px 10px; border: 1px solid #e0e8f3; border-radius: 9px; background: #fff; }
.gsf-exit-sources { display: flex; flex-wrap: wrap; gap: 4px; flex: 0 1 46%; min-width: 0; }
.gsf-exit-arrow { flex: 1 1 auto; display: flex; flex-direction: column; align-items: center; gap: 3px; min-width: 88px; }
.gsf-exit-label { font-size: 10.5px; color: #42597a; text-align: center; line-height: 1.3; }
.gsf-foot { margin: 8px 0 0; font-size: 12px; }

.gsf-notes { margin-top: 4px; padding: 10px 12px; border: 1px solid #dfe9f6; border-radius: 10px; background: #f7fbff; font-size: 13px; line-height: 1.65; }
.gsf-note-title { margin: 0 0 4px; font-weight: 600; }
.gsf-out-list { margin: 0; padding-left: 4px; list-style: none; }
.gsf-out-list li { margin: 3px 0; }
.gsf-out-arrow { color: #3d6bea; margin-right: 5px; font-weight: 600; }
.gsf-out-list li b { margin-right: 6px; }
.gsf-out-list li small { margin-left: 6px; }
.tone-text-run { color: #0b7a58; }
.tone-text-warn { color: #ab6110; }
.tone-text-done { color: #2455cc; }
.tone-text-stop { color: #b0322c; }
.tone-text-idle { color: #52657d; }
</style>
