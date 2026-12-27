<template>
  <section id="goal-strategy" class="panel goal-strategy-panel" data-testid="goal-strategy-panel" style="margin-top: 14px">
    <div class="between" style="align-items: baseline; gap: 10px; flex-wrap: wrap">
      <h3 style="margin: 0">◈ 研究战略</h3>
      <div class="row" style="gap: 8px; align-items: center; flex-wrap: wrap">
        <small class="muted">模型训练专家结合本目标历史实验与方向台账生成；后续派发会参考其中的方向与避免事项。</small>
        <button class="small" data-testid="goal-director-open" @click="emit('open-director')">与模型训练专家对话</button>
      </div>
    </div>
      <div v-if="goal.mine" class="row" style="margin: 8px 0">
        <button class="small" data-testid="btn-research-strategy" :disabled="strategyGenerating || !goal.project_id" @click="emit('generate')">
          {{ strategyGenerating ? `模型训练专家生成中… ${strategyElapsed}s` : '模型训练专家生成战略' }}
        </button>
        <small class="muted">结合本目标的历史实验总结、方向台账与停滞情况，生成本目标下一阶段研究战略，后续派发会参考其中的方向与避免事项。</small>
      </div>
      <p v-if="strategyError" class="error-text" role="alert" data-testid="strategy-error" style="margin: 4px 0; color: #b0322c">{{ strategyError }}</p>
      <div v-if="strategyStagnation?.stagnant" class="strategy-stagnant" data-testid="strategy-stagnant" role="status">
        已连续 {{ strategyStagnation.streak }} 次实验未刷新最佳（阈值 {{ strategyStagnation.threshold }}），建议让模型训练专家复盘。
      </div>
      <div v-if="strategy" class="strategy-board" data-testid="research-strategy">
        <div class="strategy-head">
          <b>本目标研究战略</b>
          <span class="tag run">v{{ strategy.version }}</span>
          <span v-if="strategy.model" class="tag run">{{ strategy.model }}</span>
          <small class="muted">{{ strategy.latency_ms }} ms · {{ strategy.created_at }}</small>
        </div>
        <p style="margin: 6px 0" data-testid="strategy-summary">{{ strategy.summary }}</p>
        <div v-if="strategy.diagnosis" class="strategy-diagnosis" data-testid="strategy-diagnosis">
          <small class="muted">诊断</small>
          <p style="margin: 2px 0">{{ strategy.diagnosis }}</p>
        </div>
        <template v-if="strategyGoal">
          <div class="strategy-goal-head">
            <b>目标评估与思路 · {{ goal.name }}</b>
          </div>
          <p v-if="strategyGoal.assessment" style="margin: 4px 0" data-testid="strategy-assessment">
            <small class="muted">评估：</small>{{ strategyGoal.assessment }}
          </p>
          <p v-if="strategyGoal.focus" style="margin: 4px 0" data-testid="strategy-focus">
            <small class="muted">重点：</small>{{ strategyGoal.focus }}
          </p>
          <div v-if="strategyGoal.ideas?.length" class="strategy-board-grid" data-testid="strategy-ideas">
            <div v-for="(idea, i) in strategyGoal.ideas" :key="i" class="strategy-idea" data-testid="strategy-idea">
              <b>{{ i + 1 }}. {{ idea.title }}</b>
              <span v-if="idea.direction" class="tag best">{{ idea.direction }}</span>
              <div style="font-size: 12px; color: #42546c">{{ idea.change }}</div>
              <small v-if="idea.hypothesis" class="muted">假设：{{ idea.hypothesis }}</small>
              <small v-if="idea.rationale" class="muted">依据：{{ idea.rationale }}</small>
              <small v-if="idea.risk" class="muted"> · 风险：{{ idea.risk }}</small>
            </div>
          </div>
          <div v-if="strategyGoal.avoid?.length" class="strategy-avoid" data-testid="strategy-avoid">
            <small class="muted">应避免</small>
            <ul style="margin: 2px 0 4px 18px; padding: 0">
              <li v-for="(a, i) in strategyGoal.avoid" :key="i">{{ a }}</li>
            </ul>
          </div>
          <small v-if="strategyGoal.next_steps?.length" class="muted" data-testid="strategy-goal-next-steps">本目标后续动作：{{ strategyGoal.next_steps.join('；') }}</small>
        </template>
        <small v-if="strategy.next_steps?.length" class="muted" data-testid="strategy-next-steps" style="display: block; margin-top: 4px">后续动作：{{ strategy.next_steps.join('；') }}</small>
      </div>
      <div v-else-if="strategyLastError" class="strategy-last-error" data-testid="strategy-last-error" role="alert">
        上次生成失败：{{ strategyLastError }}
      </div>
      <p v-else class="muted" data-testid="strategy-empty" style="margin: 6px 0">
        尚未生成本目标研究战略。模型训练专家会结合本目标的历史实验总结与方向台账生成下一阶段战略，后续派发会参考其中的方向与避免事项
      </p>
  </section>
</template>

<script setup lang="ts">
import type {
  GoalDetail,
  ProjectStrategy,
  StrategyGoal,
  StrategyStagnation,
} from '../api/types'

defineProps<{
  /** 当前目标详情（用于属主判断、项目 id 与目标名称） */
  goal: GoalDetail
  /** 最新研究战略（无则为 null） */
  strategy: ProjectStrategy | null
  /** 当前目标专属的战略评估与思路 */
  strategyGoal: StrategyGoal | null
  /** 当前目标的停滞状态（用于醒目提示） */
  strategyStagnation: StrategyStagnation | null
  /** 上次生成失败原因（仅无 latest 时展示） */
  strategyLastError: string
  /** 是否正在生成战略 */
  strategyGenerating: boolean
  /** 生成已耗时秒数 */
  strategyElapsed: number
  /** 生成/加载错误文案 */
  strategyError: string
}>()

const emit = defineEmits<{
  /** 点击「模型训练专家生成战略」 */
  (e: 'generate'): void
  /** 点击「与模型训练专家对话」/ 页内导航打开专家窗口 */
  (e: 'open-director'): void
}>()
</script>

<style scoped>
.goal-strategy-panel .strategy-board { margin-top: 10px; }
.strategy-board { margin-top: 8px; padding: 10px 12px; border: 1px solid #dbe6f6; border-radius: 10px; background: #fafcff; }
.strategy-head { display: flex; flex-wrap: wrap; align-items: center; gap: 6px; margin-bottom: 4px; }
.strategy-goal-head { margin-top: 8px; padding-top: 6px; border-top: 1px dashed #d8e4fb; color: #1c2b44; }
.strategy-board-grid { display: grid; gap: 8px; grid-template-columns: repeat(auto-fit, minmax(min(210px, 100%), 1fr)); }
.strategy-idea { margin: 6px 0; padding: 6px 8px; border: 1px solid #e3eaf4; border-radius: 8px; background: #fff; }
.strategy-idea small { display: block; }
.strategy-diagnosis { margin: 6px 0; padding: 6px 8px; border-left: 3px solid #9db7e6; background: #f4f8ff; border-radius: 6px; }
.strategy-avoid { margin: 6px 0; padding: 6px 8px; border-left: 3px solid #e0b36a; background: #fffaf0; border-radius: 6px; }
.strategy-stagnant { margin: 6px 0; padding: 6px 10px; border: 1px solid #f0c27a; border-radius: 9px; background: #fff5e0; color: #8a4b00; font-size: 12.5px; }
.strategy-last-error { margin: 6px 0; padding: 6px 10px; border: 1px solid #f3c9c4; border-radius: 9px; background: #fff4f3; color: #b0322c; font-size: 12.5px; }
</style>
