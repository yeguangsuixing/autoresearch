<template>
  <section id="goal-events" class="panel goal-events-panel" data-testid="goal-events-panel" style="margin-top: 14px">
    <div class="between" style="align-items: baseline; gap: 10px; flex-wrap: wrap">
      <h3 style="margin: 0" data-testid="coordinator-events">◈ 协调时间线与活动审计 · {{ goalEventsView === 'audit' ? auditTotal : (goal.coordinator_events?.length || 0) }}</h3>
      <small class="muted">时间线看研究过程，审计看后台动作与错误</small>
    </div>
    <div class="goal-events-views" role="tablist" aria-label="时间线与运维审计" data-testid="goal-events-views">
      <button
        type="button"
        class="small goal-events-view"
        role="tab"
        :aria-selected="goalEventsView === 'timeline'"
        :class="{ on: goalEventsView === 'timeline' }"
        data-testid="goal-events-view-timeline"
        @click="showGoalEventsView('timeline')"
      >时间线</button>
      <button
        v-if="goal.mine"
        type="button"
        class="small goal-events-view"
        role="tab"
        :aria-selected="goalEventsView === 'audit'"
        :class="{ on: goalEventsView === 'audit' }"
        data-testid="goal-events-view-audit"
        @click="showGoalEventsView('audit')"
      >运维审计</button>
    </div>
    <div v-show="goalEventsView === 'timeline'" class="goal-events-timeline" role="tabpanel" data-testid="goal-events-timeline">
      <small class="muted" style="display: block; margin-top: 8px">实验生命周期、平台通知与协调动作</small>
      <div v-if="goal.coordinator_events?.length" class="event-filters" data-testid="event-filters">
        <button
          v-for="f in EVENT_FILTERS"
          :key="f.key"
          type="button"
          class="event-filter"
          :class="{ on: eventFilter === f.key }"
          :data-testid="'event-filter-' + f.key"
          @click="eventFilter = f.key"
        >{{ f.label }}<span v-if="eventCounts[f.key] != null" class="event-filter-count">{{ eventCounts[f.key] }}</span></button>
      </div>
      <ol v-if="eventWindowGroups.length" data-testid="event-list">
        <li v-for="g in eventWindowGroups" :key="g.key" class="event-item">
          <details
            v-if="g.serial != null && g.events.length > 1"
            class="event-group"
            :open="!isGroupCollapsed(g)"
            :data-testid="'event-group-' + g.serial"
            @toggle="onEventGroupToggle(g, $event)"
          >
            <summary>
              <b>实验 #{{ g.serial }}</b> · {{ g.events.length }} 条
              <small v-if="g.events[g.events.length - 1].created_at" class="muted">{{ g.events[g.events.length - 1].created_at }}</small>
            </summary>
            <ul>
              <li v-for="event in g.events" :key="event.id">
                <small v-if="event.created_at" class="muted">{{ event.created_at }}</small>
                <div>{{ eventText(event) }}</div>
              </li>
            </ul>
          </details>
          <template v-else-if="g.events[0]">
            <small v-if="g.events[0].created_at || g.events[0].serial != null" class="muted">
              <template v-if="g.events[0].created_at">{{ g.events[0].created_at }}</template>
              <b v-if="g.events[0].serial != null">· 实验 #{{ g.events[0].serial }}</b>
            </small>
            <div>{{ eventText(g.events[0]) }}</div>
          </template>
        </li>
      </ol>
      <small v-else class="muted">{{ goal.coordinator_events?.length ? '当前筛选下没有事件' : '暂无协调事件' }}</small>
      <div v-if="eventWindowHidden" class="goal-events-load-earlier">
        <button type="button" class="small" data-testid="goal-events-load-earlier" @click="loadEarlierEventWindow">
          加载更早 {{ eventWindowLoadEarlierStep }} 条（剩余 {{ eventWindowHidden }} 条）
        </button>
      </div>
    </div>
    <div
      v-if="goal.mine"
      v-show="goalEventsView === 'audit'"
      id="goal-audit"
      class="goal-audit-panel"
      role="tabpanel"
      data-testid="goal-audit-panel"
    >
      <div class="between" style="align-items: baseline; gap: 10px; flex-wrap: wrap; margin-top: 8px">
        <h3 style="margin: 0" data-testid="goal-audit-title">◈ 后台动作与错误 · {{ auditTotal }} 条</h3>
        <small class="muted">含状态、耗时与错误详情，可搜索</small>
      </div>
      <div class="row" style="margin-top: 10px; gap: 8px; flex-wrap: wrap">
        <input
          v-model="auditQuery"
          type="text"
          placeholder="搜索动作或摘要"
          data-testid="goal-audit-search"
          style="flex: 1; min-width: 200px"
          @keyup.enter="loadAudit(true)"
        />
        <button class="small" :class="{ on: auditStatus === '' }" data-testid="goal-audit-status-all" @click="setAuditStatus('')">全部</button>
        <button class="small" :class="{ on: auditStatus === 'ok' }" data-testid="goal-audit-status-ok" @click="setAuditStatus('ok')">成功</button>
        <button class="small" :class="{ on: auditStatus === 'error' }" data-testid="goal-audit-status-error" @click="setAuditStatus('error')">失败</button>
        <button class="small" :class="{ on: auditStatus === 'info' }" data-testid="goal-audit-status-info" @click="setAuditStatus('info')">信息</button>
        <button class="small" data-testid="goal-audit-refresh" :disabled="auditLoading" @click="loadAudit(true)">
          {{ auditLoading ? '加载中…' : '刷新' }}
        </button>
      </div>
      <p v-if="auditError" class="failure-box" role="alert" data-testid="goal-audit-error">{{ auditError }}</p>
      <p v-else-if="auditLoading && !auditEvents.length" class="empty" data-testid="goal-audit-loading">加载中…</p>
      <p v-else-if="!auditEvents.length" class="empty" data-testid="goal-audit-empty">
        {{ auditQuery.trim() || auditStatus ? '没有匹配的后台活动' : '该目标暂无后台活动记录' }}
      </p>
      <div v-else class="scroll" style="margin-top: 8px; max-height: 360px">
        <table data-testid="goal-audit-table">
          <thead><tr><th>时间</th><th>类别</th><th>动作</th><th>状态</th><th>摘要</th></tr></thead>
          <tbody>
            <tr v-for="a in auditEvents" :key="a.id" :data-testid="'goal-audit-row-' + a.id">
              <td class="audit-nowrap">{{ a.created_at }}</td>
              <td class="audit-nowrap">{{ a.category_label || a.category }}</td>
              <td class="audit-nowrap">{{ a.action }}</td>
              <td><span class="tag" :class="a.status === 'error' ? 'fail' : a.status === 'ok' ? 'run' : 'gray'">{{ a.status_label || a.status }}</span></td>
              <td class="audit-summary">
                <div>{{ a.summary }}</div>
                <details v-if="auditDetailText(a)" class="audit-detail">
                  <summary>详情</summary>
                  <pre>{{ auditDetailText(a) }}</pre>
                </details>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
      <div v-if="auditTotal > AUDIT_PAGE" class="row" style="margin-top: 8px; gap: 8px; justify-content: flex-end">
        <button class="small" data-testid="goal-audit-prev" :disabled="auditOffset <= 0 || auditLoading" @click="loadAudit(false, -AUDIT_PAGE)">‹ 上一页</button>
        <small class="muted">第 {{ Math.floor(auditOffset / AUDIT_PAGE) + 1 }} / {{ Math.ceil(auditTotal / AUDIT_PAGE) }} 页</small>
        <button class="small" data-testid="goal-audit-next" :disabled="auditOffset + AUDIT_PAGE >= auditTotal || auditLoading" @click="loadAudit(false, AUDIT_PAGE)">下一页 ›</button>
      </div>
    </div>
  </section>
</template>

<script setup lang="ts">
import { computed } from 'vue'
import type { GoalDetail } from '../api/types'
import { useGoalEvents, type GoalEventsView } from '../composables/useGoalEvents'
import { eventText } from '../utils/researchEvents'

const props = defineProps<{
  /** 当前目标详情（时间线事件、日志与属主判断） */
  goal: GoalDetail
}>()

const {
  AUDIT_PAGE,
  auditEvents,
  auditTotal,
  auditOffset,
  auditStatus,
  auditQuery,
  auditLoading,
  auditError,
  goalEventsView,
  showGoalEventsView,
  setAuditStatus,
  auditDetailText,
  loadAudit,
  resetGoalEventsState,
  EVENT_FILTERS,
  eventFilter,
  eventCounts,
  eventWindowGroups,
  eventWindowHidden,
  eventWindowLoadEarlierStep,
  loadEarlierEvents,
  isGroupCollapsed,
  onEventGroupToggle,
} = useGoalEvents(computed(() => props.goal))

/** 事件列表「加载更早」：再向前补渲染 GOAL_EVENTS_WINDOW_STEP 条 */
function loadEarlierEventWindow(): void {
  loadEarlierEvents()
}

defineExpose({
  /** 页内导航切换时间线 / 运维审计视图（'audit' 仅属主可用） */
  showView: (view: GoalEventsView) => showGoalEventsView(view),
  /** 切换目标 / 重新初始化：清空审计状态并回到时间线 */
  reset: () => resetGoalEventsState(),
})
</script>

<style scoped>
.goal-events-views { display: flex; gap: 6px; margin-top: 8px; }
.goal-events-view.on { background: #e8f1ff; border-color: #bcd6ff; color: #1d4f9e; font-weight: 600; }
/* 审计锚点与父页面其它锚点一致的滚动留白（子组件内部元素不带父级 scoped 属性，需在此声明） */
#goal-audit { scroll-margin-top: calc(var(--topbar-h, 56px) + 52px); }
.goal-events-panel ol { max-height: 320px; overflow: auto; padding-left: 20px; color: #395576; margin: 6px 0 0; }
.goal-events-panel .event-group ul { max-height: none; overflow: visible; }
.goal-audit-panel .audit-nowrap { white-space: nowrap; }
.goal-audit-panel .audit-summary { min-width: 220px; }
.goal-audit-panel .audit-detail { margin-top: 4px; }
.goal-audit-panel .audit-detail summary { cursor: pointer; color: #32588c; font-size: 12px; }
.goal-audit-panel .audit-detail pre { margin: 4px 0 0; max-height: 180px; overflow: auto; white-space: pre-wrap; font-size: 11.5px; background: #f7faff; border: 1px solid #e2e9f4; border-radius: 8px; padding: 8px; }
.goal-audit-panel button.on { background: #e8f1ff; border-color: #bcd6ff; color: #1d4f9e; font-weight: 600; }

/* 协调事件筛选与分组 */
.event-filters { display: flex; gap: 6px; flex-wrap: wrap; margin: 6px 0 2px; }
.event-filter {
  border: 1px solid #dfe8f4;
  background: #fff;
  color: #4a5f7d;
  border-radius: 999px;
  padding: 1px 9px;
  font-size: 12px;
  cursor: pointer;
}
.event-filter.on { background: #e8f1ff; border-color: #bcd6ff; color: #1d4f9e; font-weight: 600; }
.event-filter-count { margin-left: 4px; font-size: 11px; opacity: .72; }
.event-group {
  border: 1px solid #e6edf7;
  border-radius: 8px;
  background: #fbfdff;
  padding: 5px 8px;
  margin: 3px 0;
}
.event-group > summary { cursor: pointer; color: #3a5e8c; font-size: 12.5px; }
.goal-events-load-earlier { display: flex; justify-content: center; margin: 6px 0 2px; }
.event-group ul { list-style: none; margin: 4px 0 0; padding: 0 0 0 8px; border-left: 2px solid #e8eef8; }
.event-group li { padding: 2px 0; }
</style>
