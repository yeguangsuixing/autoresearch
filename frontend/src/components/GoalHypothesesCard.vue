<template>
  <details class="card goal-plan-panel goal-hypotheses-panel" data-testid="goal-hypotheses-card" open>
    <summary class="goal-hypo-summary" data-testid="goal-hypotheses-summary">
      <b>◈ 假设账本</b>
      <small class="muted" data-testid="goal-hypotheses-counts">{{ hypothesisCountsText }}</small>
    </summary>
    <button
      v-if="hypothesesError"
      type="button"
      class="link goal-hypo-retry"
      data-testid="goal-hypotheses-retry"
      :title="hypothesesError"
      @click="loadGoalHypotheses(true)"
    >假设账本加载失败 · 重试</button>
    <template v-else>
      <ul v-if="visibleHypotheses.length" class="goal-hypo-list" data-testid="goal-hypotheses-list">
        <li
          v-for="h in visibleHypotheses"
          :key="h.id"
          :data-testid="'goal-hypothesis-item-' + h.id"
          class="goal-hypo-item"
          :class="'is-' + h.status"
        >
          <div class="goal-hypo-head">
            <span class="goal-hypo-code" :data-testid="'goal-hypothesis-code-' + h.id">{{ h.code }}</span>
            <span
              class="hypo-badge"
              :class="hypothesisStatusClass(h.status)"
              :data-testid="'goal-hypothesis-status-' + h.id"
            >{{ hypothesisStatusLabel(h.status) }}</span>
            <span
              v-if="showHypothesisVerdictBadge(h)"
              class="hypo-badge goal-hypo-verdict"
              :class="hypothesisRecommendedClass(h)"
              :data-testid="'goal-hypothesis-verdict-' + h.id"
              title="自动判定"
            >{{ hypothesisRecommendedLabel(h) }}</span>
            <span class="goal-hypo-statement" :data-testid="'goal-hypothesis-statement-' + h.id">{{ h.statement }}</span>
            <button
              v-if="goal.mine && isHypothesisActive(h.status)"
              type="button"
              class="small goal-hypo-conclude-btn"
              :data-testid="'goal-hypothesis-conclude-' + h.id"
              :aria-label="'裁断假设 ' + h.code"
              @click="openConcludeDialog(h)"
            >裁断</button>
          </div>
          <p
            v-if="hypothesisPredictedText(h)"
            class="goal-hypo-predicted"
            :data-testid="'goal-hypothesis-predicted-' + h.id"
          >{{ hypothesisPredictedText(h) }}</p>
          <div v-if="h.evidence" class="goal-hypo-evidence-row">
            <span
              class="goal-hypo-evidence"
              :data-testid="'goal-hypothesis-evidence-' + h.id"
            >{{ hypothesisEvidenceText(h) }}</span>
            <span
              v-if="hypothesisNeedsMoreData(h)"
              class="goal-hypo-need-more"
            >需补证据：再跑同方向重复或补对照组</span>
          </div>
          <p
            v-if="hypothesisEvidenceWarning(h)"
            class="goal-hypo-evidence-warning"
            :data-testid="'goal-hypothesis-evidence-warning-' + h.id"
          >{{ hypothesisEvidenceWarning(h) }}</p>
          <div v-if="h.experiments && h.experiments.length" class="goal-hypo-experiments">
            <button
              v-for="ex in h.experiments"
              :key="ex.serial + '-' + ex.relation"
              type="button"
              class="goal-hypo-exp-chip"
              :data-testid="`goal-hypothesis-exp-${h.id}-${ex.serial}-${ex.relation}`"
              :title="experimentChipTitle(ex)"
              @click="emit('open-report', ex.serial)"
            >EXP-{{ ex.serial }} ×{{ ex.relation }}<span
              v-if="experimentVerdictKey(ex.verdict)"
              class="goal-hypo-exp-verdict"
              :class="experimentVerdictClass(ex.verdict)"
              :data-testid="`goal-hypothesis-exp-verdict-${h.id}-${ex.serial}`"
            >{{ experimentVerdictLabel(ex.verdict) }}</span></button>
          </div>
          <p
            v-if="h.conclusion"
            class="goal-hypo-conclusion"
            :data-testid="'goal-hypothesis-conclusion-' + h.id"
          >
            结论：{{ h.conclusion }}
            <time v-if="h.concluded_at" class="muted" :data-testid="'goal-hypothesis-concluded-at-' + h.id">{{ fmtDateTime(h.concluded_at) }}</time>
          </p>
        </li>
      </ul>
      <p v-else class="muted" data-testid="goal-hypotheses-empty">{{ hypothesesLoading && !hypothesesLoaded ? '加载中…' : '尚无假设' }}</p>
      <button
        v-if="concludedHypotheses.length"
        type="button"
        class="link goal-hypo-toggle"
        data-testid="goal-hypotheses-toggle"
        :aria-expanded="hypothesesExpanded ? 'true' : 'false'"
        @click="hypothesesExpanded = !hypothesesExpanded"
      >{{ hypothesesExpanded ? '收起已结论' : `展开全部（${concludedHypotheses.length} 条已结论）` }}</button>
    </template>
  </details>

  <el-dialog
    v-model="concludeOpen"
    :title="concludeTarget ? `裁断假设 ${concludeTarget.code}` : '裁断假设'"
    width="min(520px, 96vw)"
    data-testid="hypothesis-conclude-dialog"
    @closed="resetConcludeForm"
  >
    <div v-if="concludeTarget" class="goal-hypo-conclude-body">
      <p class="goal-hypo-conclude-statement" data-testid="hypothesis-conclude-statement">{{ concludeTarget.statement }}</p>
      <p
        v-if="concludeEvidenceText"
        class="goal-hypo-conclude-evidence"
        data-testid="hypothesis-conclude-evidence"
      ><b>自动证据：</b>{{ concludeEvidenceText }}</p>
      <fieldset class="goal-hypo-conclude-status" data-testid="hypothesis-conclude-status">
        <legend>裁断状态</legend>
        <label v-for="opt in CONCLUDE_STATUS_OPTIONS" :key="opt.value">
          <input
            v-model="concludeStatus"
            type="radio"
            name="hypothesis-conclude-status"
            :value="opt.value"
            :data-testid="'hypothesis-conclude-status-' + opt.value"
            :disabled="concludeSaving"
          />
          <span>{{ opt.label }}</span>
        </label>
      </fieldset>
      <label class="goal-hypo-conclude-reason">
        <span>结论依据（必填，最多 {{ HYPOTHESIS_CONCLUSION_MAX }} 字）</span>
        <textarea
          v-model="concludeConclusion"
          rows="4"
          :maxlength="HYPOTHESIS_CONCLUSION_MAX"
          data-testid="hypothesis-conclude-input"
          :disabled="concludeSaving"
          placeholder="说明支持或否定该假设的实验证据与理由"
        />
      </label>
      <div class="row" style="justify-content: flex-end">
        <small class="muted" data-testid="hypothesis-conclude-count">{{ concludeConclusion.trim().length }}/{{ HYPOTHESIS_CONCLUSION_MAX }}</small>
      </div>
      <p
        v-if="concludeEvidenceWarning"
        class="goal-hypo-conclude-warning"
        data-testid="hypothesis-conclude-warning"
      >{{ concludeEvidenceWarning }}</p>
      <p v-if="concludeError" class="failure-box" role="alert" data-testid="hypothesis-conclude-error">{{ concludeError }}</p>
      <div class="row" style="justify-content: flex-end">
        <button type="button" class="small" data-testid="hypothesis-conclude-cancel" :disabled="concludeSaving" @click="concludeOpen = false">
          取消
        </button>
        <button
          type="button"
          class="primary"
          data-testid="hypothesis-conclude-save"
          :disabled="!canSaveConclude"
          @click="saveConclude"
        >{{ concludeSaving ? '保存中…' : '保存' }}</button>
      </div>
    </div>
  </el-dialog>
</template>

<script setup lang="ts">
import { computed, onMounted } from 'vue'
import type { GoalDetail } from '../api/types'
import { useGoalHypotheses } from '../composables/useGoalHypotheses'
import { fmtDateTime } from '../utils/format'
import {
  CONCLUDE_STATUS_OPTIONS,
  HYPOTHESIS_CONCLUSION_MAX,
  experimentChipTitle,
  experimentVerdictClass,
  experimentVerdictKey,
  experimentVerdictLabel,
  hypothesisEvidenceText,
  hypothesisEvidenceWarning,
  hypothesisNeedsMoreData,
  hypothesisRecommendedClass,
  hypothesisRecommendedLabel,
  hypothesisStatusClass,
  hypothesisStatusLabel,
  isHypothesisActive,
  showHypothesisVerdictBadge,
} from '../utils/hypothesisView'

const props = defineProps<{
  /** 当前目标详情（父页面响应式对象；内部直接写入，保持原有响应式语义） */
  goal: GoalDetail
  /** 指标定义（用于把假设预测里的 metric key 映射为展示文案） */
  metricDefs: any[]
}>()

const emit = defineEmits<{
  /** 点击实验关联 chip：按 serial 打开对应实验报告 */
  (e: 'open-report', serial: number): void
}>()

const {
  hypothesesLoading,
  hypothesesLoaded,
  hypothesesError,
  hypothesesExpanded,
  concludedHypotheses,
  visibleHypotheses,
  hypothesisCountsText,
  hypothesisPredictedText,
  concludeOpen,
  concludeTarget,
  concludeStatus,
  concludeConclusion,
  concludeSaving,
  concludeError,
  concludeEvidenceWarning,
  concludeEvidenceText,
  canSaveConclude,
  loadGoalHypotheses,
  resetGoalHypothesesState,
  openConcludeDialog,
  resetConcludeForm,
  saveConclude,
} = useGoalHypotheses({
  goal: computed<GoalDetail | null>(() => props.goal),
  metricDefs: computed(() => props.metricDefs),
})

// 首次挂载（含切换目标后重新挂载）由卡片自行拉取当前目标的假设账本
onMounted(() => {
  void loadGoalHypotheses(true)
})

defineExpose({
  /** 重新拉取假设账本（force=true 时即使有在飞请求也强制刷新，用于初始化/切换目标/重试） */
  refresh: (force = false) => loadGoalHypotheses(force),
  /** 切换目标时清空旧目标的假设与裁断弹窗状态 */
  reset: () => resetGoalHypothesesState(),
})
</script>

<style scoped>
/* 假设账本卡片：独立的 .card（白底 16px 圆角描边阴影，与其它页面卡片一致）；条目默认折叠已结论项 */
.goal-hypotheses-panel {
  border-left: 3px solid #5b8def;
}
.goal-hypo-summary {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 8px;
  flex-wrap: wrap;
  cursor: pointer;
  list-style: none;
}
.goal-hypo-summary::-webkit-details-marker { display: none; }
.goal-hypo-retry { margin-top: 6px; font-size: 12px; color: #b64a4a; }
.goal-hypo-list {
  list-style: none;
  margin: 8px 0 0;
  padding: 0;
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.goal-hypo-item {
  border: 1px solid #e6edf7;
  border-radius: 10px;
  background: #fbfdff;
  padding: 8px 11px;
  min-width: 0;
}
.goal-hypo-head {
  display: flex;
  align-items: baseline;
  gap: 6px;
  flex-wrap: wrap;
  min-width: 0;
}
.goal-hypo-code {
  flex: none;
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
  font-weight: 700;
  font-size: 12.5px;
  color: #24456f;
}
.goal-hypo-statement {
  flex: 1 1 200px;
  min-width: 0;
  font-size: 13px;
  line-height: 1.55;
  color: #2b3d56;
  overflow-wrap: anywhere;
}
.goal-hypo-conclude-btn { flex: none; margin-inline-start: auto; }
.goal-hypo-predicted {
  margin: 4px 0 0;
  font-size: 12px;
  color: #506684;
  overflow-wrap: anywhere;
}
.goal-hypo-experiments {
  display: flex;
  flex-wrap: wrap;
  gap: 4px;
  margin-top: 5px;
}
.goal-hypo-exp-chip {
  border: 1px solid #dbe6f7;
  background: #f3f7fe;
  color: #2e5a9e;
  border-radius: 999px;
  padding: 1px 8px;
  font-size: 11.5px;
  line-height: 1.6;
  cursor: pointer;
}
.goal-hypo-exp-chip:hover { border-color: #b9d2f5; background: #e8f1ff; }
.goal-hypo-exp-verdict {
  display: inline-block;
  margin-left: 4px;
  padding: 0 5px;
  border-radius: 999px;
  border: 1px solid transparent;
  font-size: 11px;
  line-height: 1.5;
  white-space: nowrap;
}
.exp-verdict-met { background: #e6f6ee; color: #0b7a58; border-color: #b5e2cd; }
.exp-verdict-not-met { background: #fdecec; color: #b42323; border-color: #f3c2c2; }
.exp-verdict-inconclusive { background: #eef2f7; color: #5b6b80; border-color: #dfe6ef; }
.goal-hypo-evidence-row {
  display: flex;
  flex-wrap: wrap;
  align-items: baseline;
  gap: 2px 8px;
  margin-top: 4px;
  min-width: 0;
}
.goal-hypo-evidence {
  font-size: 11.5px;
  color: #506684;
  overflow-wrap: anywhere;
}
.goal-hypo-need-more {
  font-size: 11.5px;
  color: #b45309;
  overflow-wrap: anywhere;
}
.goal-hypo-evidence-warning {
  margin: 4px 0 0;
  font-size: 11.5px;
  color: #b45309;
  overflow-wrap: anywhere;
}
.goal-hypo-conclusion {
  margin: 5px 0 0;
  font-size: 12.5px;
  color: #3d4f66;
  overflow-wrap: anywhere;
}
.goal-hypo-conclusion time { margin-left: 6px; font-size: 11.5px; }
.goal-hypo-toggle { margin-top: 6px; font-size: 12px; }

.hypo-badge {
  flex: none;
  display: inline-block;
  border-radius: 999px;
  padding: 0 7px;
  font-size: 11.5px;
  line-height: 1.7;
  border: 1px solid transparent;
  white-space: nowrap;
}
.hypo-badge-muted { background: #eef2f7; color: #5b6b80; border-color: #dfe6ef; }
.hypo-badge-blue { background: #e8f1ff; color: #1d4f9e; border-color: #bcd6ff; }
.hypo-badge-ok { background: #e6f6ee; color: #0b7a58; border-color: #b5e2cd; }
.hypo-badge-fail { background: #fdecec; color: #b42323; border-color: #f3c2c2; }
.hypo-badge-warn { background: #fff4dd; color: #9a5b06; border-color: #f0c27a; }
.hypo-badge-dropped { background: #eef2f7; color: #8a97a8; border-color: #dfe6ef; text-decoration: line-through; }

.goal-hypo-conclude-body { display: flex; flex-direction: column; gap: 8px; }
.goal-hypo-conclude-statement { margin: 0; font-size: 13px; color: #2b3d56; line-height: 1.55; }
.goal-hypo-conclude-status {
  display: flex;
  flex-wrap: wrap;
  gap: 6px 14px;
  margin: 0;
  padding: 6px 10px 8px;
  border: 1px solid #e2e9f4;
  border-radius: 8px;
}
.goal-hypo-conclude-status legend { font-size: 12px; color: #6b7c93; padding: 0 4px; }
.goal-hypo-conclude-status label { display: inline-flex; align-items: center; gap: 4px; font-size: 13px; cursor: pointer; }
.goal-hypo-conclude-reason { display: flex; flex-direction: column; gap: 4px; font-size: 12.5px; color: #506684; }
.goal-hypo-conclude-reason textarea {
  width: 100%;
  box-sizing: border-box;
  resize: vertical;
  font: inherit;
  font-size: 13px;
  padding: 6px 8px;
  border: 1px solid #d5dfee;
  border-radius: 6px;
}
.goal-hypo-conclude-evidence {
  margin: 0;
  padding: 6px 10px;
  border: 1px solid #e2e9f4;
  border-radius: 8px;
  background: #f8fafd;
  font-size: 12.5px;
  line-height: 1.55;
  color: #3d4f66;
  overflow-wrap: anywhere;
}
.goal-hypo-conclude-warning {
  margin: 0;
  padding: 6px 10px;
  border: 1px solid #f0c27a;
  border-radius: 8px;
  background: #fff4dd;
  font-size: 12.5px;
  line-height: 1.55;
  color: #9a5b06;
  overflow-wrap: anywhere;
}
@media (max-width: 640px) {
  .goal-hypo-summary { flex-direction: column; align-items: flex-start; gap: 2px; }
  .goal-hypo-statement { flex-basis: 100%; }
  .goal-hypo-conclude-btn { margin-inline-start: 0; }
}
</style>
