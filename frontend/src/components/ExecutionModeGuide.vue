<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'

/**
 * 执行方式（platform / executor）对比时序图与使用建议。
 * 紧贴执行方式下拉框放置触发按钮，点击后弹出对比图：
 * 左「平台托管」、右「执行者 Agent 监督」，用带箭头的时序图展示同一实验从派发到收口的角色分工，
 * 下方给出何时用哪种的指导意见，并高亮当前选择的模式。
 */
const props = withDefaults(
  defineProps<{
    /** 当前选择的执行方式：platform=平台托管；executor=执行者 Agent 监督 */
    mode: 'platform' | 'executor'
    triggerLabel?: string
    triggerTestId?: string
  }>(),
  { triggerLabel: '对比图与建议', triggerTestId: 'execution-mode-guide-btn' },
)

type SeqStep =
  | { kind: 'msg'; from: string; to: string; text: string; dashed?: boolean; tone?: 'platform' | 'agent' | 'remote' }
  | { kind: 'self'; who: string; text: string; tone?: 'platform' | 'agent' | 'remote' }

type Seq = { actors: string[]; steps: SeqStep[] }

const PLATFORM_SEQ: Seq = {
  actors: ['协调者', '平台', '远端训练'],
  steps: [
    { kind: 'msg', from: '协调者', to: '平台', text: '派发实验（快照 execution_mode=platform）', tone: 'platform' },
    { kind: 'msg', from: '平台', to: '远端训练', text: '提交训练命令，开始轮询状态/指标/日志', tone: 'platform' },
    { kind: 'msg', from: '远端训练', to: '平台', text: '训练结束，checkpoint 就绪', dashed: true, tone: 'remote' },
    { kind: 'self', who: '平台', text: '自动扫描 checkpoint 并评估测试集', tone: 'platform' },
    { kind: 'self', who: '平台', text: '写实验报告与知识条目，收口', tone: 'platform' },
    { kind: 'msg', from: '平台', to: '协调者', text: '返回结果，补位派发下一实验', dashed: true, tone: 'platform' },
  ],
}

const EXECUTOR_SEQ: Seq = {
  actors: ['协调者', '平台', '执行者', '远端训练'],
  steps: [
    { kind: 'msg', from: '协调者', to: '平台', text: '派发实验（快照 execution_mode=executor）', tone: 'platform' },
    { kind: 'msg', from: '平台', to: '执行者', text: '训练提交后立即唤醒并保持会话', tone: 'platform' },
    { kind: 'msg', from: '执行者', to: '远端训练', text: 'get_training_status：查状态/日志/指标', tone: 'agent' },
    { kind: 'msg', from: '远端训练', to: '执行者', text: '训练结束，checkpoint 就绪', dashed: true, tone: 'remote' },
    { kind: 'self', who: '执行者', text: 'list_checkpoints / run_eval 挑 checkpoint 评估，决定收口', tone: 'agent' },
    { kind: 'msg', from: '执行者', to: '平台', text: 'finish_experiment 收口（或 abort_experiment 终止）', tone: 'agent' },
    { kind: 'msg', from: '平台', to: '协调者', text: '返回实验报告/教训/下一步，补位派发（平台保留轮询兜底）', dashed: true, tone: 'platform' },
  ],
}

function actorIndex(seq: Seq, name: string): number {
  const i = seq.actors.indexOf(name)
  return i < 0 ? 0 : i
}

function spanCols(seq: Seq, from: string, to: string): { lo: number; hi: number; reverse: boolean } {
  const fi = actorIndex(seq, from)
  const ti = actorIndex(seq, to)
  return { lo: Math.min(fi, ti), hi: Math.max(fi, ti), reverse: fi > ti }
}

/**
 * 箭头线条的左右内缩量：让线条精确从起点角色中心画到终点角色中心。
 * 角色列间 gap=4px，箭头容器左右 padding=4px；跨 k 列时，线条内缩 = 列宽一半 - padding。
 * 用相对箭头容器内容宽度的 calc 表达（100% / (2k) - (6 - 6/k)px），与容器实际宽度无关。
 */
function arrowInset(seq: Seq, from: string, to: string): string {
  const { lo, hi } = spanCols(seq, from, to)
  const k = Math.max(1, hi - lo + 1)
  return `calc(100% / ${2 * k} - ${(6 - 6 / k).toFixed(4)}px)`
}

/** 生命线水平位置：与角色列中心严格一致（列间 gap=4px） */
function lifelineLeft(seq: Seq, index: number): string {
  const n = Math.max(1, seq.actors.length)
  return `calc((100% - ${(n - 1) * 4}px) / ${n} * ${index + 0.5} + ${index * 4}px)`
}

const open = ref(false)
const dialogEl = ref<HTMLElement | null>(null)

function show() {
  open.value = true
}
function close() {
  open.value = false
}
function onKeydown(e: KeyboardEvent) {
  if (e.key === 'Escape' && open.value) close()
}
onMounted(() => document.addEventListener('keydown', onKeydown))
onBeforeUnmount(() => document.removeEventListener('keydown', onKeydown))

const activeLabel = computed(() => (props.mode === 'executor' ? '执行者 Agent 监督' : '平台托管'))
</script>

<template>
  <span class="exec-guide-trigger-wrap">
    <button
      type="button"
      class="exec-guide-trigger"
      :data-testid="triggerTestId"
      :aria-expanded="open ? 'true' : 'false'"
      title="查看两种执行方式的时序图对比与选择建议"
      @click="show"
    >
      📊 {{ triggerLabel }}
    </button>

    <Teleport to="body">
      <div
        v-if="open"
        class="exec-guide-backdrop"
        data-testid="execution-mode-guide"
        @click.self="close"
      >
        <div
          ref="dialogEl"
          class="exec-guide-modal"
          role="dialog"
          aria-modal="true"
          aria-labelledby="exec-guide-title"
          tabindex="-1"
        >
          <header class="exec-guide-head">
            <div>
              <h3 id="exec-guide-title">两种执行方式对比 · 什么时候用哪种</h3>
              <p class="exec-guide-sub">
                当前所选：<b>{{ activeLabel }}</b>。执行方式在目标上设置，只对之后派发的实验生效；已派发的实验保留当时的快照。
              </p>
            </div>
            <button
              type="button"
              class="exec-guide-close"
              data-testid="execution-mode-guide-close"
              aria-label="关闭对比图"
              @click="close"
            >
              关闭
            </button>
          </header>

          <div class="exec-guide-grid">
            <!-- 平台托管 -->
            <section
              class="exec-card"
              :class="{ active: mode === 'platform' }"
              data-testid="execution-mode-card-platform"
            >
              <header class="exec-card-head">
                <span class="exec-card-title">平台托管（默认）</span>
                <span v-if="mode === 'platform'" class="exec-badge">当前选择</span>
                <span class="exec-card-tag">训练结束后由平台自动评估并收口</span>
              </header>
              <div class="seq" :style="{ '--cols': PLATFORM_SEQ.actors.length }">
                <div class="seq-head">
                  <span v-for="a in PLATFORM_SEQ.actors" :key="'pa-' + a" class="seq-actor">{{ a }}</span>
                </div>
                <div class="seq-canvas">
                  <i
                    v-for="(a, i) in PLATFORM_SEQ.actors"
                    :key="'pl-' + a"
                    class="seq-lifeline"
                    :style="{ left: lifelineLeft(PLATFORM_SEQ, i) }"
                    aria-hidden="true"
                  />
                  <template v-for="(s, i) in PLATFORM_SEQ.steps" :key="'ps-' + i">
                    <div
                      v-if="s.kind === 'msg'"
                      class="seq-row seq-arrow-row"
                      :style="{ gridTemplateColumns: `repeat(${PLATFORM_SEQ.actors.length}, minmax(0, 1fr))` }"
                    >
                      <div
                        class="seq-arrow"
                        :class="['tone-' + (s.tone || 'platform'), { dashed: s.dashed, reverse: spanCols(PLATFORM_SEQ, s.from, s.to).reverse }]"
                        :style="{
                          gridColumn: `${spanCols(PLATFORM_SEQ, s.from, s.to).lo + 1} / ${spanCols(PLATFORM_SEQ, s.from, s.to).hi + 2}`,
                          '--line-inset': arrowInset(PLATFORM_SEQ, s.from, s.to),
                        }"
                      >
                        <span class="seq-arrow-label">{{ s.text }}</span>
                        <span class="seq-arrow-glyph" aria-hidden="true" />
                      </div>
                    </div>
                    <div
                      v-else
                      class="seq-row seq-self-row"
                      :style="{ gridTemplateColumns: `repeat(${PLATFORM_SEQ.actors.length}, minmax(0, 1fr))` }"
                    >
                      <div
                        class="seq-self"
                        :class="'tone-' + (s.tone || 'platform')"
                        :style="{ gridColumn: `${actorIndex(PLATFORM_SEQ, s.who) + 1}` }"
                      >
                        <b>{{ s.who }}</b> {{ s.text }}
                      </div>
                    </div>
                  </template>
                </div>
              </div>
              <p class="exec-fit"><b>什么时候用：</b>改动明确、流程可预期，希望无人值守批量跑完并做对比的常规实验。平台轮询状态/指标/日志，训练结束后自动扫描 checkpoint、评估测试集、写报告与知识条目并收口。</p>
            </section>

            <!-- 执行者监督 -->
            <section
              class="exec-card"
              :class="{ active: mode === 'executor' }"
              data-testid="execution-mode-card-executor"
            >
              <header class="exec-card-head">
                <span class="exec-card-title">执行者 Agent 监督</span>
                <span v-if="mode === 'executor'" class="exec-badge">当前选择</span>
                <span class="exec-card-tag">训练/评估由执行者 Agent 接管并决定收口</span>
              </header>
              <div class="seq" :style="{ '--cols': EXECUTOR_SEQ.actors.length }">
                <div class="seq-head">
                  <span v-for="a in EXECUTOR_SEQ.actors" :key="'ea-' + a" class="seq-actor" :class="{ 'is-agent': a === '执行者' }">{{ a }}</span>
                </div>
                <div class="seq-canvas">
                  <i
                    v-for="(a, i) in EXECUTOR_SEQ.actors"
                    :key="'el-' + a"
                    class="seq-lifeline"
                    :style="{ left: lifelineLeft(EXECUTOR_SEQ, i) }"
                    aria-hidden="true"
                  />
                  <template v-for="(s, i) in EXECUTOR_SEQ.steps" :key="'es-' + i">
                    <div
                      v-if="s.kind === 'msg'"
                      class="seq-row seq-arrow-row"
                      :style="{ gridTemplateColumns: `repeat(${EXECUTOR_SEQ.actors.length}, minmax(0, 1fr))` }"
                    >
                      <div
                        class="seq-arrow"
                        :class="['tone-' + (s.tone || 'agent'), { dashed: s.dashed, reverse: spanCols(EXECUTOR_SEQ, s.from, s.to).reverse }]"
                        :style="{
                          gridColumn: `${spanCols(EXECUTOR_SEQ, s.from, s.to).lo + 1} / ${spanCols(EXECUTOR_SEQ, s.from, s.to).hi + 2}`,
                          '--line-inset': arrowInset(EXECUTOR_SEQ, s.from, s.to),
                        }"
                      >
                        <span class="seq-arrow-label">{{ s.text }}</span>
                        <span class="seq-arrow-glyph" aria-hidden="true" />
                      </div>
                    </div>
                    <div
                      v-else
                      class="seq-row seq-self-row"
                      :style="{ gridTemplateColumns: `repeat(${EXECUTOR_SEQ.actors.length}, minmax(0, 1fr))` }"
                    >
                      <div
                        class="seq-self"
                        :class="'tone-' + (s.tone || 'agent')"
                        :style="{ gridColumn: `${actorIndex(EXECUTOR_SEQ, s.who) + 1}` }"
                      >
                        <b>{{ s.who }}</b> {{ s.text }}
                      </div>
                    </div>
                  </template>
                </div>
              </div>
              <p class="exec-fit"><b>什么时候用：</b>实验需要判断——训练异常/早停、指标波动要取舍、要挑最相关的 checkpoint 评估、需要结合代码与日志定位问题、step 类训练适配等。执行者在训练期间保持会话，训练结束后自行评估并决定收口；平台仍持续轮询并保留兜底收口。</p>
            </section>
          </div>

          <footer class="exec-guide-foot" data-testid="execution-mode-guide-advice">
            <p><b>怎么选：</b>拿不准就先用「平台托管」；当实验需要执行者根据训练日志/指标做判断、或要自己挑 checkpoint 与写实施总结时，切到「执行者 Agent 监督」。</p>
            <p class="muted">两种模式下平台都持续轮询训练状态、日志与指标，并在执行者未及时收口时兜底收口；切换后只对之后派发的实验生效。</p>
          </footer>
        </div>
      </div>
    </Teleport>
  </span>
</template>

<style scoped>
.exec-guide-trigger-wrap { display: inline-flex; align-items: center; }
.exec-guide-trigger {
  padding: 1px 8px;
  border: 1px solid #c9dbf5;
  border-radius: 6px;
  background: #f4f8ff;
  color: #2455cc;
  font-size: 11.5px;
  line-height: 1.7;
  cursor: pointer;
  white-space: nowrap;
}
.exec-guide-trigger:hover {
  border-color: #8fb0e6;
  background: #e9f1ff;
}

.exec-guide-backdrop {
  position: fixed;
  inset: 0;
  z-index: 3000;
  display: flex;
  align-items: flex-start;
  justify-content: center;
  padding: 36px 16px;
  overflow-y: auto;
  background: rgba(15, 30, 52, .45);
}
.exec-guide-modal {
  width: min(1080px, 100%);
  padding: 16px 18px 14px;
  border-radius: 14px;
  background: #fff;
  box-shadow: 0 24px 64px rgba(15, 35, 70, .28);
  color: #1f334d;
  outline: none;
}
.exec-guide-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 12px;
  margin-bottom: 10px;
}
.exec-guide-head h3 { margin: 0 0 4px; font-size: 16px; }
.exec-guide-sub { margin: 0; font-size: 12px; color: #5c708a; }
.exec-guide-close {
  flex: none;
  padding: 3px 12px;
  border: 1px solid #d5e0ef;
  border-radius: 7px;
  background: #fff;
  color: #33475f;
  font-size: 12px;
  cursor: pointer;
}
.exec-guide-close:hover { background: #f4f8ff; border-color: #b9cdf0; }

.exec-guide-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(min(100%, 420px), 1fr));
  gap: 12px;
}
.exec-card {
  padding: 10px 12px;
  border: 1px solid #e0e8f3;
  border-radius: 10px;
  background: #fff;
}
.exec-card.active {
  border-color: #6f93e8;
  background: #f8fbff;
  box-shadow: 0 0 0 2px rgba(36, 85, 204, .14);
}
.exec-card-head {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
  margin-bottom: 8px;
}
.exec-card-title { font-weight: 600; font-size: 13px; color: #17304f; }
.exec-badge {
  padding: 0 7px;
  border-radius: 999px;
  background: #2455cc;
  color: #fff;
  font-size: 10.5px;
  line-height: 1.8;
}
.exec-card-tag { width: 100%; font-size: 11px; color: #6b7f97; }

.seq { --cols: 3; }
.seq-head {
  display: grid;
  grid-template-columns: repeat(var(--cols), minmax(0, 1fr));
  gap: 4px;
  margin-bottom: 2px;
}
.seq-actor {
  padding: 3px 4px;
  border: 1px solid #c9dbf7;
  border-radius: 6px;
  background: #eef4ff;
  color: #1b3558;
  font-size: 11px;
  font-weight: 600;
  text-align: center;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
.seq-actor.is-agent { background: #f3ecff; border-color: #d6c2f2; color: #4c2b7f; }
.seq-canvas { position: relative; padding: 4px 0 2px; }
.seq-lifeline {
  position: absolute;
  top: 0;
  bottom: 0;
  width: 0;
  border-left: 1px dashed #cbd8ea;
}
.seq-row {
  position: relative;
  display: grid;
  gap: 4px;
  align-items: start;
  margin: 4px 0;
}
.seq-arrow {
  display: flex;
  flex-direction: column;
  align-items: stretch;
  gap: 2px;
  padding: 0 4px;
  min-width: 0;
}
.seq-arrow-label {
  padding: 2px 5px;
  border-radius: 5px;
  background: #fff;
  border: 1px solid #dfe7f2;
  color: #243a56;
  font-size: 10.5px;
  line-height: 1.4;
  text-align: center;
  overflow-wrap: anywhere;
}
.seq-arrow-glyph {
  position: relative;
  display: block;
  height: 8px;
  /* 左右内缩到起止角色列中心，箭头尖端正好落在角色按钮/生命线中心 */
  margin-inline: var(--line-inset, 0);
  border-top: 1.5px solid #3d6bea;
}
.seq-arrow-glyph::after {
  content: '';
  position: absolute;
  top: -5px;
  right: -1px;
  width: 0;
  height: 0;
  border-top: 4px solid transparent;
  border-bottom: 4px solid transparent;
  border-left: 7px solid #3d6bea;
}
.seq-arrow.dashed .seq-arrow-glyph { border-top-style: dashed; }
.seq-arrow.reverse .seq-arrow-glyph::after {
  right: auto;
  left: -1px;
  border-left: none;
  border-right: 7px solid #3d6bea;
}
.seq-arrow.tone-agent .seq-arrow-glyph { border-top-color: #7a4bb3; }
.seq-arrow.tone-agent .seq-arrow-glyph::after {
  border-left-color: #7a4bb3;
  border-right-color: #7a4bb3;
}
.seq-arrow.tone-remote .seq-arrow-glyph { border-top-color: #1c8a7a; }
.seq-arrow.tone-remote .seq-arrow-glyph::after {
  border-left-color: #1c8a7a;
  border-right-color: #1c8a7a;
}
.seq-arrow.tone-agent .seq-arrow-label { border-color: #e2d3f4; background: #faf6ff; }
.seq-row.seq-self-row { display: grid; }
.seq-self {
  padding: 3px 6px;
  border: 1px solid #d7e3f4;
  border-radius: 6px;
  background: #fff;
  color: #243a56;
  font-size: 10.5px;
  line-height: 1.45;
  text-align: left;
  overflow-wrap: anywhere;
}
.seq-self b { font-size: 10.5px; color: #2455cc; }
.seq-self.tone-agent { border-color: #e2d3f4; background: #faf6ff; }
.seq-self.tone-agent b { color: #6a3fa3; }

.exec-fit {
  margin: 8px 0 0;
  padding: 7px 9px;
  border-radius: 8px;
  background: #f6f9fd;
  font-size: 11.5px;
  line-height: 1.55;
  color: #33475f;
}
.exec-guide-foot {
  margin-top: 12px;
  padding: 9px 11px;
  border: 1px solid #dfe9f6;
  border-radius: 10px;
  background: #f7fbff;
  font-size: 12px;
  line-height: 1.6;
}
.exec-guide-foot p { margin: 0; }
.exec-guide-foot p + p { margin-top: 4px; }
.exec-guide-foot .muted { color: #66788f; font-size: 11px; }
</style>
