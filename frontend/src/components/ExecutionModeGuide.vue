<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref } from 'vue'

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

type SeqTone = 'platform' | 'agent' | 'remote' | 'prep'

type SeqStep =
  | { kind: 'msg'; from: string; to: string; text: string; dashed?: boolean; tone?: SeqTone }
  | { kind: 'self'; who: string; text: string; tone?: SeqTone }
  | { kind: 'note'; who: string; text: string; tone?: SeqTone }

type Seq = { actors: string[]; steps: SeqStep[] }

const PLATFORM_SEQ: Seq = {
  // 与执行者模式保持相同的 4 列角色，便于左右对照；「执行者」列仅参与准备阶段（提交训练后会话结束）
  actors: ['协调者', '平台', '执行者', '远端训练'],
  steps: [
    { kind: 'msg', from: '协调者', to: '平台', text: '派发实验（快照 execution_mode=platform）', tone: 'platform' },
    { kind: 'msg', from: '平台', to: '执行者', text: '准备阶段：准备/检查运行脚本并提交训练', tone: 'prep' },
    { kind: 'msg', from: '执行者', to: '远端训练', text: '提交训练命令，提交后执行者会话结束', tone: 'prep' },
    { kind: 'note', who: '执行者', text: '提交训练后会话结束，不再参与训练期与收口', tone: 'prep' },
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
    { kind: 'msg', from: '平台', to: '执行者', text: '准备阶段：准备/检查运行脚本并提交训练', tone: 'agent' },
    { kind: 'msg', from: '执行者', to: '远端训练', text: '提交训练命令；执行者会话全程保持在线', tone: 'agent' },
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

/** 平台托管模式下「执行者」列仅参与准备阶段（正常激活的角色列，以 is-prep 标识） */
function isPrepActor(seq: Seq, name: string): boolean {
  return seq === PLATFORM_SEQ && name === '执行者'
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
  void nextTick(() => dialogEl.value?.focus())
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

          <div class="exec-legend" aria-hidden="true">
            <span class="exec-legend-item"><i class="swatch swatch-shared" />共同角色</span>
            <span class="exec-legend-item"><i class="swatch swatch-prep" />执行者仅准备阶段（平台托管）</span>
            <span class="exec-legend-item"><i class="swatch swatch-agent" />执行者全程在线（执行者监督）</span>
            <span class="exec-legend-item"><i class="swatch swatch-remote" />远端训练</span>
          </div>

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
                <span class="exec-card-tag">执行者仅负责准备阶段提交训练，之后由平台自动轮询、评估与收口</span>
              </header>
              <p class="exec-mode-desc" data-testid="platform-mode-desc">
                平台托管：执行者在准备阶段准备/检查运行脚本并提交训练，提交后会话结束；训练/评估阶段无执行者会话，由平台轮询状态/指标/日志，训练结束后自动扫描 checkpoint、评估测试集、写报告与知识条目并收口。
              </p>
              <div class="seq" :style="{ '--cols': PLATFORM_SEQ.actors.length }">
                <div class="seq-head">
                  <span
                    v-for="a in PLATFORM_SEQ.actors"
                    :key="'pa-' + a"
                    class="seq-actor"
                    :class="{ 'is-prep': isPrepActor(PLATFORM_SEQ, a) }"
                    :data-actor="a"
                  >
                    <span>{{ a }}</span>
                    <em v-if="isPrepActor(PLATFORM_SEQ, a)" class="actor-tag">仅准备阶段</em>
                  </span>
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
                      v-else-if="s.kind === 'self'"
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
                    <div
                      v-else
                      class="seq-row seq-note-row"
                      :style="{ gridTemplateColumns: `repeat(${PLATFORM_SEQ.actors.length}, minmax(0, 1fr))` }"
                    >
                      <div
                        class="seq-note"
                        :class="'tone-' + (s.tone || 'prep')"
                        data-testid="platform-executor-prep-note"
                        :style="{ gridColumn: `${actorIndex(PLATFORM_SEQ, s.who) + 1}` }"
                      >
                        <b>{{ s.who }}</b> {{ s.text }}
                      </div>
                    </div>
                  </template>
                </div>
              </div>
              <p class="exec-fit"><b>什么时候用：</b>改动明确、流程可预期，希望无人值守批量跑完并做对比的常规实验。执行者提交训练后即退出，由平台轮询状态/指标/日志，训练结束后自动扫描 checkpoint、评估测试集、写报告与知识条目并收口。</p>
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
                <span class="exec-card-tag">执行者会话全程保持在线，训练/评估由执行者 Agent 接管并决定收口</span>
              </header>
              <p class="exec-mode-desc" data-testid="executor-mode-desc">
                执行者模式：执行者在准备阶段提交训练后会话保持在线；训练期间由执行者查询状态/日志/指标，训练结束后挑选 checkpoint 评估并决定收口。
              </p>
              <div class="seq" :style="{ '--cols': EXECUTOR_SEQ.actors.length }">
                <div class="seq-head">
                  <span
                    v-for="a in EXECUTOR_SEQ.actors"
                    :key="'ea-' + a"
                    class="seq-actor"
                    :class="{ 'is-agent': a === '执行者' }"
                    :data-actor="a"
                  >{{ a }}</span>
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
              <p class="exec-fit"><b>什么时候用：</b>实验需要判断——训练异常/早停、指标波动要取舍、要挑最相关的 checkpoint 评估、需要结合代码与日志定位问题、step 类训练适配等。执行者会话在准备、训练、评估/收口阶段全程保持在线；训练结束后自行评估并决定收口；平台仍持续轮询并保留兜底收口。</p>
            </section>
          </div>

          <footer class="exec-guide-foot" data-testid="execution-mode-guide-advice">
            <p><b>怎么选：</b>拿不准就先用「平台托管」；当实验需要执行者根据训练日志/指标做判断、或要自己挑 checkpoint 与写实施总结时，切到「执行者 Agent 监督」。核心差异：两种模式下执行者都参与准备阶段（准备/检查运行脚本并提交训练）；平台托管在执行者提交训练后会话结束，由平台固定流程自动轮询、评估 checkpoint 并收口；执行者模式在执行者提交训练后会话全程在线，训练/评估/收口阶段由执行者 Agent 根据日志、指标与 checkpoint 做判断。</p>
            <p class="muted">两种模式下平台都持续轮询训练状态、日志与指标；执行者模式下平台在执行者未及时收口时兜底收口。切换后只对之后派发的实验生效。</p>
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
  padding: 28px 16px;
  overflow-y: auto;
  background: rgba(15, 30, 52, .45);
}
.exec-guide-modal {
  width: min(1240px, 100%);
  padding: 18px 22px 16px;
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
.exec-guide-head h3 { margin: 0 0 5px; font-size: 18px; }
.exec-guide-sub { margin: 0; font-size: 13px; color: #5c708a; }
.exec-guide-close {
  flex: none;
  padding: 4px 14px;
  border: 1px solid #d5e0ef;
  border-radius: 7px;
  background: #fff;
  color: #33475f;
  font-size: 13px;
  cursor: pointer;
}
.exec-guide-close:hover { background: #f4f8ff; border-color: #b9cdf0; }

.exec-legend {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px 16px;
  margin: 0 0 10px;
  font-size: 12px;
  color: #5c708a;
}
.exec-legend-item { display: inline-flex; align-items: center; gap: 5px; }
.exec-legend .swatch {
  display: inline-block;
  width: 12px;
  height: 12px;
  border-radius: 3px;
  border: 1px solid #c9dbf7;
  background: #eef4ff;
}
.exec-legend .swatch-agent { border-color: #d6c2f2; background: #f3ecff; }
.exec-legend .swatch-prep { border-color: #e6c48f; background: #fff4e0; }
.exec-legend .swatch-remote { border-color: #b7e0d8; background: #ecf9f6; }

.exec-guide-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(min(100%, 480px), 1fr));
  gap: 14px;
}
.exec-card {
  padding: 12px 14px;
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
.exec-card-title { font-weight: 600; font-size: 14.5px; color: #17304f; }
.exec-badge {
  padding: 0 8px;
  border-radius: 999px;
  background: #2455cc;
  color: #fff;
  font-size: 11.5px;
  line-height: 1.8;
}
.exec-card-tag { width: 100%; font-size: 12px; color: #6b7f97; }
.exec-mode-desc {
  margin: 0 0 8px;
  padding: 5px 8px;
  border-radius: 6px;
  background: #f4f7fb;
  color: #3b506a;
  font-size: 12px;
  line-height: 1.5;
}

.seq { --cols: 4; }
.seq-head {
  display: grid;
  grid-template-columns: repeat(var(--cols), minmax(0, 1fr));
  gap: 4px;
  margin-bottom: 2px;
}
.seq-actor {
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 3px;
  padding: 3px 4px;
  border: 1px solid #c9dbf7;
  border-radius: 6px;
  background: #eef4ff;
  color: #1b3558;
  font-size: 12px;
  font-weight: 600;
  text-align: center;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
.seq-actor.is-agent { background: #f3ecff; border-color: #d6c2f2; color: #4c2b7f; }
.seq-actor.is-prep { background: #fff4e0; border-color: #e6c48f; color: #8a4b00; }
.actor-tag {
  flex: none;
  padding: 0 4px;
  border-radius: 999px;
  background: #fbe3b8;
  color: #8a4b00;
  font-size: 9.5px;
  font-style: normal;
  font-weight: 500;
  line-height: 1.6;
}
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
  margin: 5px 0;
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
  font-size: 11.5px;
  line-height: 1.45;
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
.seq-arrow.tone-prep .seq-arrow-glyph { border-top-color: #b26a00; }
.seq-arrow.tone-prep .seq-arrow-glyph::after {
  border-left-color: #b26a00;
  border-right-color: #b26a00;
}
.seq-arrow.tone-agent .seq-arrow-label { border-color: #e2d3f4; background: #faf6ff; }
.seq-arrow.tone-prep .seq-arrow-label { border-color: #f0d9b0; background: #fff9ef; }
.seq-row.seq-self-row { display: grid; }
.seq-self {
  padding: 3px 6px;
  border: 1px solid #d7e3f4;
  border-radius: 6px;
  background: #fff;
  color: #243a56;
  font-size: 11.5px;
  line-height: 1.5;
  text-align: left;
  overflow-wrap: anywhere;
}
.seq-self b { font-size: 11.5px; color: #2455cc; }
.seq-self.tone-agent { border-color: #e2d3f4; background: #faf6ff; }
.seq-self.tone-agent b { color: #6a3fa3; }
.seq-note-row { margin: 3px 0 8px; }
.seq-note {
  padding: 3px 6px;
  border: 1px dashed #e6c48f;
  border-radius: 6px;
  background: #fffaf2;
  color: #7a4a0a;
  font-size: 11px;
  line-height: 1.45;
  text-align: center;
  overflow-wrap: anywhere;
}
.seq-note b { color: #8a4b00; }

.exec-fit {
  margin: 8px 0 0;
  padding: 7px 9px;
  border-radius: 8px;
  background: #f6f9fd;
  font-size: 12.5px;
  line-height: 1.6;
  color: #33475f;
}
.exec-guide-foot {
  margin-top: 14px;
  padding: 10px 12px;
  border: 1px solid #dfe9f6;
  border-radius: 10px;
  background: #f7fbff;
  font-size: 13px;
  line-height: 1.65;
}
.exec-guide-foot p { margin: 0; }
.exec-guide-foot p + p { margin-top: 4px; }
.exec-guide-foot .muted { color: #66788f; font-size: 12px; }
</style>
