<template>
  <div v-if="goal">
    <div class="between">
      <button class="link" data-testid="goal-back" @click="router.push(`/projects/${goal.project_id}`)">← 项目目标列表</button>
      <div class="row">
        <button v-if="goal.from_goal_id" class="link" @click="router.push(`/goals/${goal.from_goal_id}`)">查看原目标</button>

      </div>
    </div>

    <div class="between" style="margin-top: 12px; align-items: flex-start">
      <div>
        <h1 style="margin: 0 0 4px" data-testid="goal-title">
          {{ goal.project_name }} / {{ goal.name }}
          <span class="em" :class="stateClass(goal.state)">{{ goal.state }}</span>
          <button
            v-if="canEditGoal"
            type="button"
            class="goal-edit-icon"
            data-testid="btn-edit-goal"
            title="编辑目标"
            aria-label="编辑目标"
            @click="editOpen = true"
          >
            <svg viewBox="0 0 16 16" width="13" height="13" aria-hidden="true">
              <path
                fill="currentColor"
                d="M11.7 1.3a1 1 0 0 1 1.4 0l1.6 1.6a1 1 0 0 1 0 1.4l-8.6 8.6-3.6.9a.5.5 0 0 1-.6-.6l.9-3.6 8.9-8.3Zm-.7 2.4-7.6 7.1-.5 2 2-.5 7.1-7.6-1-1Z"
              />
            </svg>
          </button>
        </h1>
        <div v-if="goal.archived" class="side-warn" style="margin: 4px 0" data-testid="goal-archived">该目标已归档：实验、报告与知识库只读保留</div>
        <small class="muted">{{ goal.desc }}　·　{{ bestSummary }}　·　测试集锁定：{{ goal.tests.map((t) => t[0]).join('、') }}　·　数据快照 D{{ goal.dataset_version }}</small>
      </div>
      <div v-if="goal.mine" class="row">
        <template v-if="!goal.archived && !goal.held.length && ['待开始', '研究中', '已暂停'].includes(goal.state)">
          <button
            v-if="goal.state === '待开始'"
            class="primary"
            data-testid="btn-start"
            :disabled="busy"
            @click="startResearch"
          >
            开始研究
          </button>
          <button
            v-if="goal.state === '研究中'"
            class="primary"
            data-testid="btn-pause"
            :disabled="busy"
            @click="runAction('pause')"
          >
            暂停
          </button>
          <button
            v-if="goal.state === '已暂停'"
            class="primary"
            data-testid="btn-resume"
            :disabled="busy"
            @click="runAction('resume')"
          >
            恢复
          </button>
          <button v-if="!goal.guide" class="small" data-testid="goal-guide-open" title="设置约束限制（可留空）" @click="openGuideDialog">约束限制</button>
          <button class="danger small" data-testid="btn-terminate" :disabled="busy" @click="confirmTerminate">终止</button>
        </template>
        <template v-else-if="goal.held.length && !['暂停中', '恢复中', '终止中'].includes(goal.state)">
          <span class="side-warn" data-testid="held-warning">冻结 {{ goal.held.length }} 槽 · 当前 D{{ goal.project_dataset_version ?? goal.dataset_version }}</span>
          <button class="primary" data-testid="btn-resume-held" :disabled="busy" @click="resumeHeld">恢复派发</button>
          <el-dropdown trigger="click">
            <button class="icon-btn" data-testid="held-more-actions" title="更多冻结操作" aria-label="更多冻结操作">
              <svg viewBox="0 0 16 16" width="13" height="13" aria-hidden="true"><circle cx="3" cy="8" r="1.2" fill="currentColor" /><circle cx="8" cy="8" r="1.2" fill="currentColor" /><circle cx="13" cy="8" r="1.2" fill="currentColor" /></svg>
            </button>
            <template #dropdown>
              <el-dropdown-menu>
                <el-dropdown-item @click="datasetOpen = true"><span data-testid="btn-add-data">增补数据</span></el-dropdown-item>
                <el-dropdown-item @click="editProject"><span data-testid="btn-edit-project">修改项目</span></el-dropdown-item>
                <el-dropdown-item v-if="goal.can_revise" @click="reviseOpen = true"><span data-testid="btn-revise">修订目标</span></el-dropdown-item>
              </el-dropdown-menu>
            </template>
          </el-dropdown>
        </template>
      </div>
    </div>

    <nav class="goal-nav" data-testid="goal-nav" aria-label="页内导航">
      <button
        v-for="n in GOAL_NAV"
        :key="n.id"
        type="button"
        :data-testid="'goal-nav-' + n.id"
        @click="jumpTo(n.id)"
      >{{ n.label }}</button>
    </nav>

    <details v-if="goal.guide" class="draft-banner guide-md goal-guide" data-testid="goal-guide">
      <summary class="goal-guide-summary">
        <b>约束限制</b>
        <span class="goal-guide-preview" data-testid="goal-guide-preview">{{ guidePreview }}</span>
        <span class="goal-guide-more"><span class="when-closed">展开全文 ▾</span><span class="when-open">收起 ▴</span></span>
        <button
          v-if="goal.mine"
          type="button"
          class="small goal-guide-edit"
          data-testid="goal-guide-edit"
          @click.prevent.stop="openGuideDialog"
        >编辑</button>
      </summary>
      <div class="goal-guide-hint" data-testid="goal-guide-hint">约束限制是硬性要求：会直接进入协调者与实验 Agent 的 system prompt；与它冲突的实验方向不会派发，实验 Agent 也必须遵守。</div>
      <div class="guide-md-body" data-testid="goal-guide-body" @click="copyCodeFromClick" v-html="renderMarkdown(goal.guide)" />
    </details>
    <div v-if="error" class="failure-box" role="alert" data-testid="goal-error" style="margin-top: 10px">{{ error }}</div>

    <div id="goal-overview" class="cond-overview goal-cond-overview" data-testid="goal-cond-overview">
      <div class="row cond-overview-head">
        <b>◈ 目标条件达成概览</b>
        <small class="muted" data-testid="goal-cond-overview-summary">{{ condOverviewSummary }}</small>
      </div>
      <div v-if="conditionRows.length" class="cond-overview-list">
        <div
          v-for="(r, i) in conditionRows"
          :key="r.id || i"
          class="cond-chip"
          :class="conditionChipClass(r)"
          :data-testid="`goal-cond-chip-${i}`"
          :title="condText(r)"
        >
          <b>{{ condText(r) }}</b>
          <span class="cond-actual">当前最佳 {{ formatConditionActualValue(r, metricDefs) }}</span>
          <span v-if="r.best_serial" class="muted">EXP-{{ r.best_serial }}</span>
          <span class="cond-state" :class="conditionStateClass(r)">{{ conditionIcon(r) }}</span>
        </div>
      </div>
      <small v-else class="muted" data-testid="goal-cond-overview-empty">本目标未设置按测试集条件</small>
    </div>

    <section class="panel goal-plan-panel" data-testid="goal-plan-card">
      <div class="row" style="justify-content: space-between; align-items: baseline; gap: 8px">
        <b>◈ 协调者计划</b>
        <small v-if="latestPlan" class="muted" data-testid="goal-plan-meta">{{ planMeta }}</small>
      </div>
      <template v-if="latestPlan">
        <p class="goal-plan-summary" data-testid="goal-plan-summary">{{ planSummary || '（协调者未填写计划摘要）' }}</p>
        <details v-if="planIdeas.length" class="goal-plan-ideas" data-testid="goal-plan-ideas">
          <summary>候选方向（{{ planIdeas.length }}）</summary>
          <ul>
            <li v-for="(idea, i) in planIdeas" :key="i" data-testid="goal-plan-idea">
              <b>{{ idea.title }}</b><span v-if="idea.change && idea.change !== idea.title">：{{ idea.change }}</span>
            </li>
          </ul>
        </details>
        <div v-if="planNextSteps.length" class="goal-plan-next" data-testid="goal-plan-next">
          <small class="muted">下一步</small>
          <ol><li v-for="(step, i) in planNextSteps" :key="i">{{ step }}</li></ol>
        </div>
      </template>
      <p v-else class="muted" data-testid="goal-plan-empty">协调者尚未写入计划</p>
    </section>

    <details class="panel goal-plan-panel goal-hypotheses-panel" data-testid="goal-hypotheses-card" open>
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
                @click="openReportBySerial(ex.serial)"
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
        <p v-else class="muted" data-testid="goal-hypotheses-empty">{{ hypothesesLoading ? '加载中…' : '尚无假设' }}</p>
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

    <details class="panel goal-plan-panel" data-testid="goal-todo-card" open>
      <summary class="goal-todo-summary" data-testid="goal-todo-summary">
        <b>◈ 协调者待办</b>
        <small class="muted" data-testid="goal-todo-progress">{{ todoProgressText }}</small>
      </summary>
      <ul v-if="coordinatorTodos.length" class="goal-todo-list" data-testid="goal-todo-list">
        <li v-for="t in coordinatorTodos" :key="t.id" :data-testid="'goal-todo-item-' + t.id" class="goal-todo-item" :class="'is-' + t.status">
          <span class="goal-todo-mark" aria-hidden="true">{{ t.status === 'done' ? '[✓]' : t.status === 'cancelled' ? '[×]' : '[ ]' }}</span>
          <span class="goal-todo-content">{{ t.content }}</span>
          <time class="goal-todo-time muted">{{ t.updated_at }}</time>
        </li>
      </ul>
      <p v-else class="muted" data-testid="goal-todo-empty">协调者暂无待办事项</p>
    </details>

    <section id="goal-workbench" class="panel workbench" data-testid="goal-workbench">
      <div class="goal-chat-entry" data-testid="goal-chat-entry">
        <div class="goal-chat-entry-text">
          <b>◉ 与协调者对话</b>
          <small class="muted">在浮动窗口中询问进展、反馈实验结果或调整下一步方向；每次会话独立成窗，可拖动、缩放，最小化后从顶栏恢复。</small>
        </div>
        <div class="goal-chat-entry-actions">
          <button type="button" class="small primary" data-testid="goal-chat-open-window" @click="openChatWindow()">与协调者对话</button>
          <button
            type="button"
            class="small"
            data-testid="goal-chat-new-session"
            :disabled="chatNewSessionBusy"
            @click="createChatSession()"
          >{{ chatNewSessionBusy ? '新建中…' : '新建会话' }}</button>
        </div>
      </div>
      <div v-if="chatSessionsError && chatSessionsLoaded" class="failure-box" role="alert" data-testid="goal-chat-sessions-error" style="margin-bottom: 10px">
        <span>会话列表加载失败：{{ chatSessionsError }}</span>
        <button type="button" class="small" data-testid="goal-chat-sessions-reload" :disabled="chatSessionsLoading" @click="loadChatSessions({ force: true })">
          {{ chatSessionsLoading ? '加载中…' : '重新加载' }}
        </button>
      </div>
      <div v-if="chatSessions.length" class="goal-session-list" data-testid="goal-chat-sessions" role="list" aria-label="协调者对话会话">
        <div
          v-for="s in chatSessions"
          :key="s.id"
          class="goal-session-item"
          :class="{ active: chatOpenWindowIds.includes(chatWindowId(s)) }"
          role="listitem"
          data-testid="goal-chat-session"
          :data-session-id="s.id"
          :data-default="isDefaultSession(s) ? '1' : '0'"
        >
          <template v-if="chatRenamingSessionId === s.id">
            <div class="goal-session-rename">
              <input
                v-model="chatRenameDraft"
                class="goal-session-rename-input"
                type="text"
                data-testid="goal-chat-session-title-input"
                :maxlength="SESSION_TITLE_MAX"
                placeholder="输入会话标题（最多 120 字）"
                aria-label="会话标题"
                :disabled="chatRenameSaving"
                @keydown.enter.prevent="saveRenameSession(s)"
                @keydown.esc.prevent="cancelRenameSession"
              />
              <small class="muted" data-testid="goal-chat-session-title-count">{{ chatRenameDraft.trim().length }}/120</small>
              <button type="button" class="small primary" data-testid="goal-chat-session-title-save" :disabled="chatRenameSaving || !chatRenameDraft.trim() || chatRenameDraft.trim().length > SESSION_TITLE_MAX" @click="saveRenameSession(s)">
                {{ chatRenameSaving ? '保存中…' : '保存' }}
              </button>
              <button type="button" class="small" data-testid="goal-chat-session-title-cancel" :disabled="chatRenameSaving" @click="cancelRenameSession">取消</button>
              <span v-if="chatRenameError" class="failure-box goal-session-rename-error" role="alert" data-testid="goal-chat-session-rename-error">{{ chatRenameError }}</span>
            </div>
          </template>
          <template v-else>
            <button
              type="button"
              class="goal-session-main"
              data-testid="goal-chat-session-open"
              :title="'打开会话：' + sessionDisplayTitle(s)"
              @click="openChatWindow(s)"
              @dblclick="startRenameSession(s)"
            >
              <span class="goal-session-head">
                <span class="goal-session-title" data-testid="goal-chat-session-title" @dblclick.stop="startRenameSession(s)">{{ sessionDisplayTitle(s) }}</span>
                <span v-if="isDefaultSession(s)" class="goal-session-tag" data-testid="goal-chat-session-default">主会话</span>
                <span v-if="sessionGenerating(s)" class="goal-session-tag goal-session-generating" data-testid="goal-chat-session-generating">生成中</span>
              </span>
              <span class="goal-session-meta">
                <small class="muted" data-testid="goal-chat-session-count">{{ sessionMessageCount(s) }} 条消息</small>
                <small v-if="sessionLastTime(s)" class="muted" data-testid="goal-chat-session-time">{{ sessionLastTime(s) }}</small>
              </span>
              <span v-if="sessionPreview(s)" class="goal-session-preview" data-testid="goal-chat-session-preview">{{ sessionPreview(s) }}</span>
            </button>
            <div class="goal-session-actions">
              <button
                type="button"
                class="small"
                data-testid="goal-chat-rename-session"
                :title="'重命名会话'"
                @click="startRenameSession(s)"
              >改名</button>
              <button
                v-if="!isDefaultSession(s)"
                type="button"
                class="small danger"
                data-testid="goal-chat-delete-session"
                :title="'删除会话'"
                :disabled="chatDeletingSessionIds.includes(s.id)"
                @click="deleteChatSession(s)"
              >删除</button>
            </div>
          </template>
        </div>
      </div>
      <template v-for="w in chatWindows" :key="w.key">
        <FloatingWindow
          :id="w.id"
          :title="w.title"
          icon="◉"
          :min-width="520"
          :min-height="420"
        >
          <template #header-actions>
            <div class="chat-header-actions">
              <button
                v-if="!w.isDefault"
                type="button"
                class="small chat-header-btn"
                data-testid="goal-chat-header-rename"
                title="重命名当前会话"
                @click="startRenameSession(w.session)"
              >改名</button>
              <button
                v-if="!w.isDefault"
                type="button"
                class="small chat-header-btn chat-header-danger"
                data-testid="goal-chat-header-delete"
                :disabled="chatDeletingSessionIds.includes(w.session.id)"
                title="删除当前会话"
                @click="deleteChatSession(w.session)"
              >删除</button>
              <div :id="chatHeaderTargetId(w.id)" class="goal-chat-header-slot" />
            </div>
          </template>
          <CoordinatorChatPanel
            v-if="chatPanelKey(w.id)"
            :key="w.key"
            :ref="(el) => setChatPanelRef(w.id, el)"
            :data-session-id="w.session.id"
            :goal-id="goal.id"
            :session-id="w.isDefault ? 0 : w.session.id"
            :project-id="goal.project_id"
            :session-title="w.title"
            :is-default="w.isDefault"
            :goal-mine="goal.mine"
            :mention-experiments="goalMentionExperiments"
            :header-target-id="chatHeaderTargetId(w.id)"
            :win-key="w.id + '@' + goal.id"
            :restore-seq="chatRestoreSeq(w.id)"
            :refresh-seq="chatRefreshSeq(w.id)"
            @open-subagent="openSubagent"
            @refresh-subagents="onChatRefreshSubagents"
            @question-open="onChatQuestionOpen(w.id)"
            @activity="onChatActivity"
            @generating="(gen) => onChatGenerating(w.id, gen)"
          />
        </FloatingWindow>
      </template>
      <div class="research-content">
      <div class="row tabs">
        <button
          v-for="t in tabs"
          :key="t.key"
          :class="{ on: tab === t.key }"
          :data-testid="'tab-' + t.key"
          @click="switchTab(t.key)"
        >
          {{ t.label }}
        </button>
      </div>
      <hr />
      <div v-if="tab === 'graph'">
        <div class="graph-layout">
          <div class="graph-main">
            <div class="graph-toolbar">
              <b>◈ 训练图谱</b>
              <select v-model="mode" data-testid="graph-mode" @change="loadGraph">
                <option value="focus">聚焦：近期完成 + 最佳 + 运行中</option>
                <option value="best">最佳演化路径（最近 16 次刷新）</option>
                <option value="recent">最近 70 个实验 + 运行中</option>
              </select>
              <span class="zoom-group" role="group" aria-label="图谱缩放">
                <button class="icon-btn" data-testid="graph-zoom-out" title="缩小" aria-label="缩小" @click="graphRef?.zoomOut()">
                  <svg viewBox="0 0 16 16" width="13" height="13" aria-hidden="true"><path fill="currentColor" d="M3 7.25h10v1.5H3z" /></svg>
                </button>
                <button class="icon-btn" data-testid="graph-zoom-in" title="放大" aria-label="放大" @click="graphRef?.zoomIn()">
                  <svg viewBox="0 0 16 16" width="13" height="13" aria-hidden="true"><path fill="currentColor" d="M7.25 3h1.5v4.25H13v1.5H8.75V13h-1.5V8.75H3v-1.5h4.25z" /></svg>
                </button>
                <el-dropdown trigger="click">
                  <button class="icon-btn" data-testid="graph-more-actions" title="更多视图操作" aria-label="更多视图操作">
                    <svg viewBox="0 0 16 16" width="13" height="13" aria-hidden="true"><circle cx="3" cy="8" r="1.2" fill="currentColor" /><circle cx="8" cy="8" r="1.2" fill="currentColor" /><circle cx="13" cy="8" r="1.2" fill="currentColor" /></svg>
                  </button>
                  <template #dropdown>
                    <el-dropdown-menu>
                      <el-dropdown-item @click="graphRef?.reset100()"><span data-testid="graph-reset">实际大小 100%</span></el-dropdown-item>
                      <el-dropdown-item @click="graphRef?.fit()"><span data-testid="graph-fit">适配画布</span></el-dropdown-item>
                    </el-dropdown-menu>
                  </template>
                </el-dropdown>
              </span>
              <span class="legend">
                <span><i class="best" />刷新最佳</span>
                <span><i class="top" />当前最佳</span>
                <span><i class="same" />未超越</span>
                <span><i class="fail" />失败</span>
                <span><i class="run" />运行中</span>
                <span><i class="ghost" />历史来源</span>
                <span><i style="background: #0b7a58" />条件 k/n</span>
              </span>
            </div>
            <div class="row graph-stats-row" style="margin: -2px 0 8px">
              <small v-if="graph" data-testid="graph-stats">
                当前视图 {{ graph.node_count }} 个节点（含 {{ graph.ghost_count }} 个窗口外来源）· 历史累计 {{ graph.hist_count }} 个实验 ·
                实线＝直接继承，紫色虚线＝借鉴成果 · 节点右上角 k/n 表示目标条件满足数 · 可拖拽平移（支持拖出画布）与滚轮缩放 · 点击节点查看实验报告
              </small>
            </div>
            <div v-if="graphLoading && !graph" class="empty">加载关系图谱…</div>
            <GraphView
              v-else-if="graph"
              :key="`${goal.id}-${mode}`"
              ref="graphRef"
              :data="graph"
              @select="onSelect"
            />
          </div>
          <aside class="graph-side">
            <div class="cond-overview" data-testid="graph-condition-overview">
              <div class="row cond-overview-head">
                <b>◈ 目标条件达成概览</b>
                <small class="muted">节点右上角 k/n 表示目标条件满足数</small>
              </div>
              <div v-if="graphConditionRows.length" class="cond-overview-list">
                <div
                  v-for="(r, i) in graphConditionRows"
                  :key="r.id || i"
                  class="cond-chip"
                  :class="conditionChipClass(r)"
                  :data-testid="`graph-condition-chip-${i}`"
                  :title="condText(r)"
                >
                  <b>{{ condText(r) }}</b>
                  <span class="cond-actual">当前最佳 {{ formatConditionActualValue(r, metricDefs) }}</span>
                  <span v-if="r.best_serial" class="muted">EXP-{{ r.best_serial }}</span>
                  <span class="cond-state" :class="conditionStateClass(r)">{{ conditionIcon(r) }}</span>
                </div>
              </div>
              <small v-else class="muted">本目标未设置按测试集条件</small>
            </div>
            <div v-if="goal.live.length" class="livechips graph-side-live">
              <div v-for="x in goal.live" :key="x.id" class="chip" :data-testid="'live-chip-' + x.id" @click="openReport(x.id)">
                <b>EXP-{{ x.serial }} · Agent {{ x.slot }}</b> {{ x.kind_name }}
                <span v-if="x.mode === 'real'" class="tag real report-mode-badge" data-testid="live-real-badge">真实训练{{ remoteStatusSuffix(x.remote_status, x.remote_exit) }}</span>
                <span v-else-if="x.mode === 'sim'" class="tag gray report-mode-badge" data-testid="live-sim-badge">模拟</span>
                <span v-if="liveCond(x)" class="tag" :class="liveCond(x)!.all ? 'best' : 'gray'" data-testid="live-cond-badge">条件 {{ liveCond(x)!.passed }}/{{ liveCond(x)!.total }}</span>
                <div>
                  {{ x.stage }} · {{ x.progress }}%
                  <span class="bar"><span :style="{ width: x.progress + '%' }" /></span>
                </div>
                <small>{{ x.device }} · 槽 {{ x.slot }}{{ x.warm ? ' · 复用 Checkpoint' : '' }}</small>
                <small v-if="x.workspace" class="ws-line" :title="x.workspace">工作目录：{{ x.workspace }}</small>
                <small v-if="x.workspace_note" class="ws-line" :title="x.workspace_note">改动：{{ x.workspace_note }}</small>
                <div class="chip-actions">
                  <button class="link" :data-testid="'live-agent-' + x.id" @click.stop="openAgentTrace(x.id, x.serial)">Agent 过程</button>
                </div>
              </div>
            </div>
          </aside>
        </div>
        <!-- 条件核对面板需要整行宽度（min-width:1000px）：不再放在窄右栏内，作为图谱标签页的直接子节点 -->
        <div v-if="showConditionDetail" class="cond-detail-panel" data-testid="condition-detail-panel">
          <h3>目标条件核对（{{ hasBest ? '当前最佳实验 EXP-' + goal.top : '尚无基线实验' }}）</h3>
          <div v-if="conditionRows.length" class="cond-table-wrap">
            <table class="cond-table" data-testid="condition-results-table">
              <thead><tr><th>条件</th><th>要求</th><th>最佳实测</th><th>结果</th></tr></thead>
              <tbody>
                <tr v-for="(r, i) in conditionRows" :key="r.id || i" :data-testid="`condition-result-row-${i}`">
                  <td>{{ conditionName(r, metricDefs) }}</td>
                  <td>{{ conditionRequirement(r, metricDefs) }}</td>
                  <td>{{ formatConditionActualValue(r, metricDefs) }}</td>
                  <td><span class="cond-state" :class="conditionStateClass(r)">{{ conditionIcon(r) }} {{ conditionStateText(r) }}</span></td>
                </tr>
              </tbody>
            </table>
          </div>
          <small v-else class="muted">本目标未设置按测试集条件。</small>

          <div v-if="selectedNodeConditions.length" class="selected-node-block" data-testid="selected-node-conditions">
            <h4>已选节点 EXP-{{ selectedNode?.serial }} 条件核对</h4>
            <div class="cond-table-wrap">
              <table class="cond-table">
                <thead><tr><th>条件</th><th>实测</th><th>要求</th><th>结果</th></tr></thead>
                <tbody>
                  <tr v-for="(c, i) in selectedNodeConditions" :key="i">
                    <td>{{ c.text || conditionSummary(c) }}</td>
                    <td>{{ c.missing || c.actual === null || c.actual === undefined ? '—' : `${c.actual}${c.unit || ''}` }}</td>
                    <td>{{ c.op }} {{ c.value }}{{ c.unit || '' }}</td>
                    <td><span class="cond-state" :class="conditionStateClass(c)">{{ conditionIcon(c) }}</span></td>
                  </tr>
                </tbody>
              </table>
            </div>
          </div>

          <h4 class="test-metrics-title">最佳实验各测试集指标</h4>
          <div class="scroll">
            <table data-testid="test-metrics-table">
              <thead>
                <tr>
                  <th>测试集</th>
                  <th v-for="c in testMetricColumns" :key="c.key">{{ c.label || c.name || c.key }}</th>
                </tr>
              </thead>
              <tbody>
                <tr v-if="!testMetricRows.length">
                  <td :colspan="testMetricColumns.length + 1" class="empty">暂无测试集指标</td>
                </tr>
                <tr v-for="row in testMetricRows" :key="row.test" :data-testid="`test-metrics-row-${row.test}`">
                  <td>{{ row.test }}</td>
                  <td v-for="c in testMetricColumns" :key="c.key">{{ formatMetricValue(c, row.values[c.key]) }}</td>
                </tr>
              </tbody>
            </table>
          </div>
        </div>
      </div>

      <div v-else-if="tab === 'experience'">
        <div v-if="!experience" class="empty">加载项目经验中…</div>
        <template v-else>
          <h3>Checkpoint 引用保护</h3>
          <div class="scroll">
            <table>
              <thead><tr><th>来源权重</th><th>加载次数</th><th>保护</th><th>加载实验</th></tr></thead>
              <tbody>
                <tr v-for="p in experience.checkpoint_reuse" :key="p.parent_serial">
                  <td><button class="link" @click="openReport(p.parent_id)">EXP-{{ p.parent_serial }} / best.pt</button></td>
                  <td>{{ p.used_count }}</td>
                  <td><span class="tag best">已保护 · 不参与自动回收</span></td>
                  <td>
                    <button v-for="u in p.users" :key="u.id" class="small" style="margin-right: 4px" @click="openReport(u.id)">EXP-{{ u.serial }} · {{ u.kind_name }}</button>
                  </td>
                </tr>
                <tr v-if="!experience.checkpoint_reuse.length"><td colspan="4" class="empty">暂无 Checkpoint 复用记录</td></tr>
              </tbody>
            </table>
          </div>
          <h3 style="margin-top: 16px">Recipe 与经验 · 按研究方向</h3>
          <details v-for="d in experience.directions" :key="d.kind" style="margin: 8px 0" :open="d.kind === 0">
            <summary><b>{{ d.name }}</b> · {{ d.total }} 条经验　刷新最佳 {{ d.refresh }}　失败 {{ d.failed }}</summary>
            <div v-if="d.items.length" class="scroll">
              <table>
                <thead><tr><th>编号</th><th>实验</th><th>经验类型</th><th>经验内容</th></tr></thead>
                <tbody>
                  <tr v-for="it in d.items" :key="it.id">
                    <td>{{ it.code }}</td>
                    <td><button class="link" @click="openReport(it.exp_id)">EXP-{{ it.serial }} · {{ it.result }}</button></td>
                    <td>{{ it.kind }}</td>
                    <td style="white-space: normal; min-width: 280px">{{ it.content }}</td>
                  </tr>
                </tbody>
              </table>
            </div>
            <small v-else>暂无该方向经验。</small>
          </details>
        </template>
      </div>

      <div v-else-if="tab === 'report'" data-testid="goal-report-tab">
        <h3>{{ goal.state }} · <span data-testid="goal-hist-count">{{ goal.hist_count }}</span> 份实验总结</h3>
        <p v-if="!hasBaseline" class="muted" data-testid="report-no-baseline">尚无基线实验</p>
        <div class="scroll">
          <table>
            <thead><tr><th>项目指标</th><th>基准</th><th>最佳方案</th><th>目标要求</th></tr></thead>
            <tbody>
              <tr v-for="(n, i) in goal.metric_names" :key="i">
                <td>{{ n }}</td>
                <td>{{ metricValue(i, baseMetric(i)) }}</td>
                <td>{{ metricValue(i, goal.best[i]) }}</td>
                <td>{{ targetText(i) }}</td>
              </tr>
            </tbody>
          </table>
        </div>
        <template v-if="conditionRows.length">
          <h3 style="margin-top: 14px">目标条件要求与核对</h3>
          <div class="scroll">
            <table data-testid="report-conditions-table">
              <thead><tr><th>条件</th><th>要求</th><th>最佳实测</th><th>是否满足</th></tr></thead>
              <tbody>
                <tr v-for="(r, i) in conditionRows" :key="r.id || i">
                  <td>{{ conditionName(r, metricDefs) }}</td>
                  <td>{{ conditionRequirement(r, metricDefs) }}</td>
                  <td>{{ formatConditionActualValue(r, metricDefs) }}</td>
                  <td><span class="cond-state" :class="conditionStateClass(r)">{{ conditionIcon(r) }} {{ conditionStateText(r) }}</span></td>
                </tr>
              </tbody>
            </table>
          </div>
        </template>
        <template v-if="testMetricRows.length">
          <h3 style="margin-top: 14px">按测试集指标（最佳实验）</h3>
          <div class="scroll">
            <table data-testid="report-test-metrics-table">
              <thead>
                <tr>
                  <th>测试集</th>
                  <th v-for="c in testMetricColumns" :key="c.key">{{ c.label || c.name || c.key }}</th>
                </tr>
              </thead>
              <tbody>
                <tr v-for="row in testMetricRows" :key="row.test">
                  <td>{{ row.test }}</td>
                  <td v-for="c in testMetricColumns" :key="c.key">{{ formatMetricValue(c, row.values[c.key]) }}</td>
                </tr>
              </tbody>
            </table>
          </div>
        </template>
        <p class="muted" data-testid="goal-mode-note">同一方案满足全部指标才算达成。{{ goalModeNote }}</p>
      </div>
      </div>
    </section>

    <div class="pair">
      <section>
        <TrendChart :trend="goal.trend" :target="goal.target" :domain="goal.domain" :metric-names="goal.metric_names" :metric-defs="metricDefs" />
      </section>
      <section>
        <h3 style="margin-bottom: 6px">◈ 协调者 · <span data-testid="goal-live-count">{{ goal.live_count }}/{{ goal.n }}</span> 并发</h3>
        <p class="muted" style="margin: 2px 0 4px; font-size: 12px">最近一次派发决定</p>
        <p style="margin: 4px 0" data-testid="coordinator-latest-log">{{ goal.log[0] || '尚未派发任务' }}</p>
        <small class="muted" style="display: block; margin-top: 6px">每次实验结束立即总结、写入知识库并补位派发；点击图谱节点查看完整实验报告。</small>
      </section>
    </div>

    <section id="goal-strategy" class="panel goal-strategy-panel" data-testid="goal-strategy-panel" style="margin-top: 14px">
      <div class="between" style="align-items: baseline; gap: 10px; flex-wrap: wrap">
        <h3 style="margin: 0">◈ 研究战略</h3>
        <div class="row" style="gap: 8px; align-items: center; flex-wrap: wrap">
          <small class="muted">模型训练专家结合本目标历史实验与方向台账生成；后续派发会参考其中的方向与避免事项。</small>
          <button class="small" data-testid="goal-director-open" @click="openDirectorWindow">与模型训练专家对话</button>
        </div>
      </div>
        <div v-if="goal.mine" class="row" style="margin: 8px 0">
          <button class="small" data-testid="btn-research-strategy" :disabled="strategyGenerating || !goal.project_id" @click="runStrategy">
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
          <div v-if="strategy.hypotheses?.length" data-testid="strategy-hypotheses">
            <small class="muted">研究假设</small>
            <ul style="margin: 2px 0 6px 18px; padding: 0">
              <li v-for="(h, i) in strategy.hypotheses" :key="i">{{ h }}</li>
            </ul>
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
        <ol v-if="eventGroups.length" data-testid="event-list">
          <li v-for="g in eventGroups" :key="g.key" class="event-item">
            <details v-if="g.serial != null && g.events.length > 1" class="event-group" open :data-testid="'event-group-' + g.serial">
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

    <FloatingWindow
      id="goal-director"
      title="与模型训练专家对话"
      icon="◈"
      :min-width="520"
      :min-height="420"
    >
      <DirectorChatPanel
        v-if="directorWindowVisible && goal.project_id"
        :key="directorPanelKey"
        :project-id="goal.project_id"
        :goal-id="goal.id"
        @vue:mounted="onDirectorPanelMounted"
        @vue:unmounted="onDirectorPanelUnmounted"
      />
    </FloatingWindow>

    <section id="goal-slots" class="panel goal-slots-panel" data-testid="goal-slots-panel" style="margin-top: 14px">
      <GoalSlotPanel
        :goal="goal"
        :unfreezing-slot="unfreezingSlot"
        :freezing-slot="freezingSlot"
        :can-adjust="canAdjustSlots"
        :busy="busy"
        :slot-options="goal.slot_options ?? []"
        @unfreeze="onUnfreezeSlot"
        @freeze="onFreezeSlot"
        @adjust="changeConcurrency"
      />
      <SlotTimeline :key="goal.id" :goal="goal" @open="openReport" />
    </section>

    <section v-if="goal.mine" class="panel goal-selfcheck-panel" data-testid="goal-selfcheck-panel" style="margin-top: 14px">
      <div class="row" style="justify-content: space-between; align-items: center; gap: 12px">
        <div>
          <strong>◈ 协调者自动自检</strong>
          <div class="muted" style="margin-top: 4px">协调者对话空闲超过 30 分钟时，平台自动发送一条自检消息，让协调者检查实验是否正常、是否需要停止或新派实验。</div>
        </div>
        <button
          type="button"
          class="small"
          :class="{ on: selfcheckOn }"
          data-testid="goal-selfcheck-toggle"
          :disabled="selfcheckSaving"
          :aria-pressed="selfcheckOn"
          @click="toggleSelfcheck"
        >{{ selfcheckOn ? '已开启' : '已关闭' }}</button>
      </div>
      <p v-if="selfcheckError" class="failure-box" role="alert" data-testid="goal-selfcheck-error" style="margin-top: 8px">{{ selfcheckError }}</p>
    </section>

    <section v-if="goal.mine" class="panel goal-ask-timeout-panel" data-testid="goal-ask-timeout-panel" style="margin-top: 14px">
      <div class="row" style="justify-content: space-between; align-items: center; gap: 12px; flex-wrap: wrap">
        <div>
          <strong>◈ 提问超时自动继续</strong>
          <div class="muted" style="margin-top: 4px">
            协调者通过提问工具提问后，超过设定时间无人回答，平台会告知协调者「提问超时」并让它按自己的思路自助继续，避免阻塞实验；设为 0 表示关闭（一直等待人工回答）。当前生效：<b data-testid="goal-ask-timeout-effective">{{ askTimeoutText }}</b>
          </div>
        </div>
        <div class="row" style="gap: 8px; align-items: center">
          <input
            v-model="askTimeoutInput"
            type="number"
            min="0"
            max="1440"
            step="1"
            inputmode="numeric"
            style="width: 96px"
            data-testid="goal-ask-timeout-input"
            :disabled="askTimeoutSaving"
            @change="loadAskTimeoutPreview"
            @keyup.enter="saveAskTimeout"
          />
          <small class="muted">分钟</small>
          <button
            type="button"
            class="small primary"
            data-testid="goal-ask-timeout-save"
            :disabled="askTimeoutSaving"
            @click="saveAskTimeout"
          >{{ askTimeoutSaving ? '保存中…' : '保存' }}</button>
        </div>
      </div>
      <p v-if="askTimeoutError" class="failure-box" role="alert" data-testid="goal-ask-timeout-error" style="margin-top: 8px">{{ askTimeoutError }}</p>
      <details class="ask-timeout-preview" data-testid="goal-ask-timeout-preview" style="margin-top: 8px">
        <summary>超时后发给 Agent 的 Prompt 预览</summary>
        <small class="muted">示例问题「是否继续派发第 10 个实验？」，实际会替换为协调者当时提出的问题与已等待分钟数。</small>
        <p v-if="askTimeoutPreviewLoading && !askTimeoutPreviewText" class="muted">加载预览中…</p>
        <pre v-else-if="askTimeoutPreviewEnabled" data-testid="goal-ask-timeout-preview-text">{{ askTimeoutPreviewText }}</pre>
        <p v-else class="muted" data-testid="goal-ask-timeout-preview-disabled">已关闭（0 分钟）：超时后不会发送任何消息，协调者会一直等待人工回答。</p>
      </details>
    </section>

    <section v-if="goal.mine" class="panel goal-subagent-limit-panel" data-testid="goal-subagent-limit-panel" style="margin-top: 14px">
      <div class="row" style="justify-content: space-between; align-items: center; gap: 12px; flex-wrap: wrap">
        <div>
          <strong>◈ 子 Agent 并发上限</strong>
          <div class="muted" style="margin-top: 4px">
            协调者可同时运行的子 Agent 数量上限（1–10，默认 {{ SUBAGENT_LIMIT_DEFAULT }}）。当前生效：<b data-testid="goal-subagent-limit-effective">{{ subagentLimitEffective }}</b><template v-if="subagentRunningText"> · {{ subagentRunningText }}</template>
          </div>
        </div>
        <div class="row" style="gap: 8px; align-items: center">
          <input
            v-model="subagentLimitInput"
            type="number"
            min="1"
            max="10"
            step="1"
            inputmode="numeric"
            style="width: 84px"
            data-testid="goal-subagent-limit-input"
            :disabled="subagentLimitSaving"
            @keyup.enter="saveSubagentLimit"
          />
          <button
            type="button"
            class="small primary"
            data-testid="goal-subagent-limit-save"
            :disabled="subagentLimitSaving"
            @click="saveSubagentLimit"
          >{{ subagentLimitSaving ? '保存中…' : '保存' }}</button>
        </div>
      </div>
      <p v-if="subagentLimitError" class="failure-box" role="alert" data-testid="goal-subagent-limit-error" style="margin-top: 8px">{{ subagentLimitError }}</p>
    </section>

    <section v-if="goal.mine" class="panel goal-subagents-panel" data-testid="goal-subagents-panel" style="margin-top: 14px">
      <div class="row" style="justify-content: space-between; align-items: center; gap: 12px; flex-wrap: wrap">
        <div>
          <strong>◈ 子 Agent</strong>
          <div class="muted" style="margin-top: 4px" data-testid="goal-subagents-summary">{{ subagentListSummary }}</div>
        </div>
        <button
          type="button"
          class="small"
          data-testid="goal-subagents-refresh"
          :disabled="subagentListLoading"
          @click="loadSubagentList()"
        >{{ subagentListLoading ? '刷新中…' : '刷新' }}</button>
      </div>

      <div v-if="subagentListError" class="failure-box subagent-list-alert" role="alert" data-testid="goal-subagents-error" style="margin-top: 8px">
        <span>加载失败：{{ subagentListError }}</span>
        <button type="button" class="small" data-testid="goal-subagents-reload" :disabled="subagentListLoading" @click="loadSubagentList()">
          {{ subagentListLoading ? '加载中…' : '重试' }}
        </button>
      </div>

      <div v-if="subagentListLoading && !subagentList.length" class="empty" data-testid="goal-subagents-loading" style="margin-top: 8px">加载子 Agent 中…</div>
      <div v-else-if="!subagentListError && !subagentList.length" class="empty" data-testid="goal-subagents-empty" style="margin-top: 8px">还没有子 Agent</div>
      <div v-else-if="subagentList.length" class="subagent-list" data-testid="goal-subagents-list" style="margin-top: 8px">
        <div
          v-for="s in subagentList"
          :key="s.id"
          class="subagent-list-item"
          :class="{ active: isSubagentActive(s) }"
          data-testid="goal-subagent-item"
          :data-id="s.id"
          :data-status="s.status"
        >
          <button type="button" class="subagent-list-open" data-testid="goal-subagent-open" @click="openSubagent(s.id)">
            <span class="subagent-list-head">
              <b class="subagent-list-id">#{{ s.id }}</b>
              <span class="subagent-list-title" data-testid="goal-subagent-title">{{ subagentDisplayTitle(s) }}</span>
              <span v-if="subagentModeLabel(s.mode)" class="subagent-list-tag subagent-list-mode" data-testid="goal-subagent-mode">{{ subagentModeLabel(s.mode) }}</span>
              <span class="subagent-list-tag" :class="subagentStatusClass(s.status)" data-testid="goal-subagent-status">{{ subagentStatusLabel(s.status) }}</span>
            </span>
            <span class="subagent-list-meta">
              <small v-if="subagentListTime(s)" class="muted" data-testid="goal-subagent-time">{{ subagentListTime(s) }}</small>
              <small v-if="isSubagentActive(s) && s.events_count !== undefined && s.events_count !== null" class="muted" data-testid="goal-subagent-events">{{ s.events_count }} 条事件</small>
            </span>
          </button>
        </div>
      </div>
    </section>

    <template v-if="goal.mine && (goal.state === '待开始' || canArchive)">
      <hr style="border: 0; border-top: 1px solid #e6edf7; margin: 24px 0 10px" />
      <div class="row goal-danger-actions" data-testid="goal-danger-actions">
        <small class="muted">危险操作：删除或归档目标不可撤销</small>
        <button v-if="goal.state === '待开始'" class="danger" data-testid="btn-delete-goal" :disabled="busy" @click="deleteGoal">删除目标</button>
        <button v-if="canArchive" class="small" data-testid="btn-archive-goal" :disabled="busy" @click="archiveGoal">归档目标</button>
      </div>
    </template>

    <ReportDrawer v-model="reportOpen" :experiment-id="reportExp" :metric-defs="metricDefs" @open-review="openReview" @redispatch="onRedispatch" />
    <ExperimentAgentDialog v-model="agentOpen" :experiment-id="agentExp" :serial="agentSerial" />
    <SubagentDialog v-model="subagentOpen" :goal-id="goal.id" :subagent-id="subagentId" />
    <ReviewDialog v-model="reviewOpen" :experiment-id="reviewExp" />

    <DatasetEditorDialog
      v-model="datasetOpen"
      :rows="goal.dataset.rows"
      mode="project"
      :target-id="goal.project_id"
      title="增补训练数据（生成新 D 版本）"
      @saved="onDatasetSaved"
    />
    <TargetDialog v-model="reviseOpen" :project="reviseProject" :previous-goal="revisePrevious" @created="onRevised" />
    <GoalEditDialog v-model="editOpen" :goal="goal" @saved="onGoalSaved" />

    <el-dialog v-model="guideOpen" title="编辑约束限制" width="min(560px, 96vw)" data-testid="goal-guide-dialog">
      <p class="muted" style="margin-top: 0">
        约束限制是硬性要求，会直接进入协调者与实验 Agent 的 system prompt；与它冲突的实验方向不会派发，实验 Agent 也必须遵守。留空保存即清除约束限制（表示不设置）。
      </p>
      <label>
        约束限制（0–2000 字，留空表示不设置）
        <textarea
          v-model="guideDraft"
          rows="8"
          maxlength="2000"
          data-testid="goal-guide-input"
          placeholder="可留空（留空保存即清除约束限制）；例如：优先验证数据增强；不要修改测试集；学习率不超过 1e-3。"
        />
      </label>
      <div class="row" style="justify-content: space-between; align-items: center">
        <small class="muted" data-testid="goal-guide-count">{{ guideDraft.trim().length }}/2000</small>
        <small v-if="!goalGuideValid" class="muted">约束限制不能超过 2000 字</small>
      </div>
      <p v-if="guideError" class="failure-box" role="alert" data-testid="goal-guide-error">{{ guideError }}</p>
      <div class="row" style="justify-content: flex-end">
        <button type="button" class="small" data-testid="goal-guide-cancel" @click="guideOpen = false">取消</button>
        <button type="button" class="primary" data-testid="goal-guide-save" :disabled="guideSaving || !goalGuideValid" @click="saveGuide">
          {{ guideSaving ? '保存中…' : '保存' }}
        </button>
      </div>
    </el-dialog>

  <el-dialog v-model="baselineOpen" :title="'项目基线 · ' + goal.project_name" width="min(520px, 96vw)">
    <p class="report-lead">项目基线是实验关系图谱的根节点，代表尚未做任何优化时的初始方案。</p>
    <p v-if="!hasBaseline" class="muted" data-testid="goal-no-baseline">尚无基线实验</p>
    <table v-else>
      <thead><tr><th>指标</th><th>基线值</th><th>目标要求</th></tr></thead>
      <tbody>
        <tr v-for="(n, i) in goal.metric_names" :key="i">
          <td>{{ n }}</td>
          <td>{{ metricValue(i, baseMetric(i)) }}</td>
          <td>{{ targetText(i) }}</td>
        </tr>
      </tbody>
    </table>
  </el-dialog>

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
  </div>
  <div v-else class="empty">{{ loading ? '加载研究中…' : error || '目标不存在或不可见' }}</div>
</template>

<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { renderMarkdown } from '../utils/markdown'
import { copyCodeFromClick } from '../utils/clipboard'
import { useRoute, useRouter } from 'vue-router'
import { ElDropdown, ElDropdownMenu, ElDropdownItem } from 'element-plus/es/components/dropdown/index'
import 'element-plus/theme-chalk/el-dropdown.css'
import 'element-plus/theme-chalk/el-dropdown-menu.css'
import 'element-plus/theme-chalk/el-dropdown-item.css'
import { ElMessage } from 'element-plus/es/components/message/index'
import { ElMessageBox } from 'element-plus/es/components/message-box/index'
import { api, concludeGoalHypothesis, getGoalHypotheses, interveneGoal } from '../api/client'
import type { AgentPlan, ChatMessage, GoalDetail, GoalHypothesis, GoalHypothesesResponse, GraphData, GraphNode, HypothesisCounts, HypothesisEvidenceRecommendation, HypothesisStatus, HypothesisVerdict, Project, ProjectStrategy, ProjectStrategyOverview, StrategyGoal, StrategyJobStatus, StrategyStagnation, Subagent, CoordinatorSession, CoordinatorSessionsResult, SubagentListResult } from '../api/types'
import DatasetEditorDialog from '../components/DatasetEditorDialog.vue'
import ExperimentAgentDialog from '../components/ExperimentAgentDialog.vue'
import FloatingWindow from '../components/FloatingWindow.vue'
import SubagentDialog from '../components/SubagentDialog.vue'
import GoalEditDialog from '../components/GoalEditDialog.vue'
import GraphView from '../components/GraphView.vue'
import DirectorChatPanel from '../components/DirectorChatPanel.vue'

import ReportDrawer from '../components/ReportDrawer.vue'
import ReviewDialog from '../components/ReviewDialog.vue'
import TargetDialog from '../components/TargetDialog.vue'
import GoalSlotPanel from '../components/GoalSlotPanel.vue'
import SlotTimeline from '../components/SlotTimeline.vue'
import TrendChart from '../components/TrendChart.vue'
import { useAuthStore } from '../stores/auth'
import { useWindowsStore } from '../stores/windows'
import { useUiStore } from '../stores/ui'
import { buildRevisePrevious, buildReviseProject } from '../utils/targetRevision'
import { goalModeNote as goalModeText, resolveRunMode } from '../utils/mode'
import { allMetricsBlank, errText, fmtDateTime, remoteStatusLabel, stateClass } from '../utils/format'
import {
  isSubagentActive,
  sortSubagents,
  subagentDisplayTitle,
  subagentModeLabel,
  subagentStatusClass,
  subagentStatusLabel,
} from '../utils/subagent'
import ToolList from '../components/ToolList.vue'
import CoordinatorChatPanel from '../components/CoordinatorChatPanel.vue'
import {
  conditionActualFromMetrics,
  conditionChipClass,
  conditionIcon,
  conditionName,
  conditionRequirement,
  conditionStateClass,
  conditionStateText,
  conditionSummary,
  evaluateCondition,
  formatConditionActualValue,
  formatMetricText,
  formatMetricValue,
  metricDefByKey,
  metricOp,
} from '../utils/metricFormat'

const route = useRoute()
const router = useRouter()
const ui = useUiStore()
const auth = useAuthStore()
const windows = useWindowsStore()

const goal = ref<GoalDetail | null>(null)

const selfcheckSaving = ref(false)
const selfcheckError = ref('')
const selfcheckOn = computed(() => goal.value?.selfcheck_enabled !== false)

async function toggleSelfcheck() {
  const g = goal.value
  if (!g || selfcheckSaving.value) return
  const prev = g.selfcheck_enabled
  const next = !selfcheckOn.value
  selfcheckError.value = ''
  selfcheckSaving.value = true
  g.selfcheck_enabled = next
  try {
    const res = await api.put<GoalDetail>(`/goals/${g.id}/selfcheck`, { enabled: next })
    const saved = res && typeof res === 'object' && 'selfcheck_enabled' in res ? res.selfcheck_enabled !== false : next
    if (goal.value?.id === g.id) g.selfcheck_enabled = saved
  } catch (e) {
    g.selfcheck_enabled = prev
    selfcheckError.value = errText(e)
  } finally {
    selfcheckSaving.value = false
  }
}

/* ---------- 提问超时自动继续 ---------- */

const ASK_TIMEOUT_DEFAULT = 10
const ASK_TIMEOUT_MAX = 1440
const askTimeoutInput = ref(String(ASK_TIMEOUT_DEFAULT))
const askTimeoutSaving = ref(false)
const askTimeoutError = ref('')

function normalizeAskTimeout(value: any): number {
  const n = Number(value)
  if (!Number.isFinite(n)) return ASK_TIMEOUT_DEFAULT
  const i = Math.trunc(n)
  return i >= 0 && i <= ASK_TIMEOUT_MAX ? i : ASK_TIMEOUT_DEFAULT
}

const askTimeoutEffective = computed(() => normalizeAskTimeout(goal.value?.ask_timeout_minutes))
const askTimeoutText = computed(() => (askTimeoutEffective.value > 0 ? `${askTimeoutEffective.value} 分钟` : '已关闭'))

const askTimeoutPreviewText = ref('')
const askTimeoutPreviewEnabled = ref(true)
const askTimeoutPreviewLoading = ref(false)
let askTimeoutPreviewSeq = 0

async function loadAskTimeoutPreview() {
  const g = goal.value
  if (!g) return
  const raw = String(askTimeoutInput.value ?? '').trim()
  const n = Number(raw)
  const minutes = raw && Number.isFinite(n) && Number.isInteger(n) && n >= 0 && n <= ASK_TIMEOUT_MAX ? n : askTimeoutEffective.value
  const seq = ++askTimeoutPreviewSeq
  if (minutes <= 0) {
    askTimeoutPreviewEnabled.value = false
    askTimeoutPreviewText.value = ''
    return
  }
  askTimeoutPreviewLoading.value = true
  try {
    const res = await api.get<{ minutes: number; enabled: boolean; text: string }>(`/goals/${g.id}/ask-timeout/preview?minutes=${minutes}`)
    if (seq !== askTimeoutPreviewSeq) return
    askTimeoutPreviewEnabled.value = res?.enabled !== false
    askTimeoutPreviewText.value = String(res?.text || '')
  } catch {
    if (seq !== askTimeoutPreviewSeq) return
    // 预览失败不影响配置保存，保留已有文本
  } finally {
    if (seq === askTimeoutPreviewSeq) askTimeoutPreviewLoading.value = false
  }
}

watch(
  () => goal.value?.ask_timeout_minutes,
  (val) => {
    askTimeoutInput.value = String(normalizeAskTimeout(val))
    void loadAskTimeoutPreview()
  },
  { immediate: true },
)
watch(
  () => goal.value?.id,
  (id, prev) => {
    if (id === prev) return
    askTimeoutError.value = ''
    askTimeoutInput.value = String(normalizeAskTimeout(goal.value?.ask_timeout_minutes))
    void loadAskTimeoutPreview()
  },
)

async function saveAskTimeout() {
  const g = goal.value
  if (!g || askTimeoutSaving.value) return
  const raw = String(askTimeoutInput.value ?? '').trim()
  const n = Number(raw)
  if (!raw || !Number.isFinite(n) || !Number.isInteger(n) || n < 0 || n > ASK_TIMEOUT_MAX) {
    askTimeoutError.value = `超时时间需为 0–${ASK_TIMEOUT_MAX} 之间的整数分钟（0 表示关闭）`
    return
  }
  askTimeoutError.value = ''
  askTimeoutSaving.value = true
  try {
    const res = await api.put<GoalDetail>(`/goals/${g.id}/ask-timeout`, { minutes: n })
    const saved = normalizeAskTimeout(res && typeof res === 'object' && 'ask_timeout_minutes' in res ? res.ask_timeout_minutes : n)
    askTimeoutInput.value = String(saved)
    if (goal.value?.id === g.id) goal.value.ask_timeout_minutes = saved
    void loadAskTimeoutPreview()
    ElMessage.success(saved > 0 ? `提问超时已设为 ${saved} 分钟` : '提问超时已关闭')
  } catch (e) {
    askTimeoutError.value = errText(e)
  } finally {
    askTimeoutSaving.value = false
  }
}

/* ---------- 子 Agent 并发上限配置 ---------- */

const SUBAGENT_LIMIT_DEFAULT = 3
const SUBAGENT_LIMIT_MIN = 1
const SUBAGENT_LIMIT_MAX = 10
const subagentLimitInput = ref(String(SUBAGENT_LIMIT_DEFAULT))
const subagentLimitSaving = ref(false)
const subagentLimitError = ref('')

function normalizeSubagentLimit(value: any): number {
  const n = Number(value)
  if (!Number.isFinite(n)) return SUBAGENT_LIMIT_DEFAULT
  const i = Math.trunc(n)
  return i >= SUBAGENT_LIMIT_MIN && i <= SUBAGENT_LIMIT_MAX ? i : SUBAGENT_LIMIT_DEFAULT
}

/** 当前生效的子 Agent 并发上限（后端未返回时按默认 3 展示） */
const subagentLimitEffective = computed(() => normalizeSubagentLimit(goal.value?.subagent_max_parallel))

const subagentRunningText = computed(() => {
  const raw = goal.value?.subagent_running
  if (raw === null || raw === undefined) return ''
  const n = Number(raw)
  return Number.isFinite(n) && n >= 0 ? `运行中 ${n} 个` : ''
})

// 目标刷新时同步后端返回的生效值；仅在值变化时回填输入框，避免周期刷新覆盖用户正在编辑的内容
watch(
  () => goal.value?.subagent_max_parallel,
  (val) => {
    subagentLimitInput.value = String(normalizeSubagentLimit(val))
  },
  { immediate: true },
)
watch(
  () => goal.value?.id,
  (id, prev) => {
    if (id === prev) return
    subagentLimitError.value = ''
    subagentLimitInput.value = String(normalizeSubagentLimit(goal.value?.subagent_max_parallel))
  },
)

async function saveSubagentLimit() {
  const g = goal.value
  if (!g || subagentLimitSaving.value) return
  const raw = String(subagentLimitInput.value ?? '').trim()
  const n = Number(raw)
  if (!raw || !Number.isFinite(n) || !Number.isInteger(n) || n < SUBAGENT_LIMIT_MIN || n > SUBAGENT_LIMIT_MAX) {
    subagentLimitError.value = `子 Agent 并发上限需为 ${SUBAGENT_LIMIT_MIN}–${SUBAGENT_LIMIT_MAX} 之间的整数`
    return
  }
  subagentLimitError.value = ''
  subagentLimitSaving.value = true
  try {
    const res = await api.put<{ max_parallel: number }>(`/goals/${g.id}/subagent-settings`, { max_parallel: n })
    const savedRaw = Number(res?.max_parallel)
    const saved = Number.isFinite(savedRaw) && savedRaw >= SUBAGENT_LIMIT_MIN && savedRaw <= SUBAGENT_LIMIT_MAX ? savedRaw : n
    subagentLimitInput.value = String(saved)
    if (goal.value?.id === g.id) goal.value.subagent_max_parallel = saved
    ElMessage.success('子 Agent 并发上限已保存')
  } catch (e) {
    subagentLimitError.value = errText(e)
  } finally {
    subagentLimitSaving.value = false
  }
}

/* ---------- 协调者工具卡片：子 Agent 入口 ---------- */

const subagentOpen = ref(false)
const subagentId = ref<number | null>(null)

function openSubagent(id: number | null | undefined) {
  const n = Number(id)
  if (!Number.isInteger(n) || n <= 0) return
  subagentId.value = n
  subagentOpen.value = true
}

/* ---------- 目标详情页：子 Agent 列表面板 ---------- */

const SUBAGENT_LIST_LIMIT = 20
const SUBAGENT_LIST_POLL_MS = 5000
const subagentList = ref<Subagent[]>([])
const subagentListLoading = ref(false)
const subagentListError = ref('')
let subagentListTimer: number | undefined
let subagentListSeq = 0
let subagentListInFlightGid = 0
let subagentListUnmounted = false

const subagentListRunningCount = computed(() => subagentList.value.filter((s) => String(s.status || '').trim() === 'running').length)
const subagentListSummary = computed(() => `运行中 ${subagentListRunningCount.value} · 最近 ${subagentList.value.length} 个`)

function subagentListTime(s: Subagent): string {
  const t = fmtDateTime(s.last_event_at || s.updated_at || s.created_at)
  return t ? `最近 ${t}` : ''
}

function stopSubagentListTimer() {
  if (subagentListTimer !== undefined) {
    window.clearTimeout(subagentListTimer)
    subagentListTimer = undefined
  }
}

function resetSubagentListState() {
  stopSubagentListTimer()
  subagentListSeq += 1
  subagentListInFlightGid = 0
  subagentList.value = []
  subagentListLoading.value = false
  subagentListError.value = ''
}

function scheduleSubagentListPoll() {
  stopSubagentListTimer()
  if (subagentListUnmounted) return
  const g = goal.value
  if (!g || !g.mine) return
  if (!subagentList.value.some((s) => isSubagentActive(s))) return
  const gid = g.id
  subagentListTimer = window.setTimeout(() => {
    subagentListTimer = undefined
    if (subagentListUnmounted || goal.value?.id !== gid || !goal.value.mine) return
    void loadSubagentList(true)
  }, SUBAGENT_LIST_POLL_MS)
}

async function loadSubagentList(silent = false) {
  const g = goal.value
  if (!g || !g.mine || !g.id) return
  const gid = g.id
  if (Number(route.params.id) !== gid) return
  if (subagentListInFlightGid === gid) return
  const seq = ++subagentListSeq
  subagentListInFlightGid = gid
  if (!silent || !subagentList.value.length) subagentListLoading.value = true
  try {
    const res = await api.get<SubagentListResult>(`/goals/${gid}/subagents?limit=${SUBAGENT_LIST_LIMIT}`)
    if (seq !== subagentListSeq || goal.value?.id !== gid || !goal.value.mine) return
    const raw = Array.isArray(res?.items) ? res.items : []
    subagentList.value = sortSubagents(raw as Subagent[])
    subagentListError.value = ''
  } catch (e) {
    if (seq !== subagentListSeq || goal.value?.id !== gid) return
    // 保留上次已有列表，仅展示错误条
    subagentListError.value = errText(e)
  } finally {
    if (subagentListInFlightGid === gid) subagentListInFlightGid = 0
    if (seq === subagentListSeq) {
      subagentListLoading.value = false
      if (goal.value?.id === gid && goal.value.mine) scheduleSubagentListPoll()
    }
  }
}

const canArchive = computed(() => {
  const g = goal.value
  return !!g && !g.archived && ['已终止', '已达成', '受阻'].includes(g.state)
})

/** 编辑目标：属主、未归档、且处于可编辑状态（待开始/研究中/已暂停）；测试集在弹窗内只读 */
const canEditGoal = computed(() => {
  const g = goal.value
  return !!g && g.mine && !g.archived && ['待开始', '研究中', '已暂停'].includes(g.state)
})

async function deleteGoal() {
  if (!goal.value) return
  const id = goal.value.id
  const pid = goal.value.project_id
  try {
    await ElMessageBox.confirm('删除后无法恢复；只有尚未开始研究的目标可以删除。', '删除目标', { type: 'warning', confirmButtonText: '删除', cancelButtonText: '取消' })
  } catch {
    return
  }
  busy.value = true
  try {
    await api.del(`/goals/${id}`)
    ElMessage.success('目标已删除')
    router.push(`/projects/${pid}`)
  } catch (e) {
    ElMessage.error(errText(e))
  } finally {
    busy.value = false
  }
}

async function archiveGoal() {
  if (!goal.value) return
  try {
    await ElMessageBox.confirm('归档后实验、报告与知识库只读保留，可在项目目标列表的「已归档」中查看。', '归档目标', { type: 'info', confirmButtonText: '归档', cancelButtonText: '取消' })
  } catch {
    return
  }
  busy.value = true
  try {
    goal.value = await api.post<GoalDetail>(`/goals/${goal.value.id}/archive`, {})
    ElMessage.success('目标已归档')
  } catch (e) {
    ElMessage.error(errText(e))
  } finally {
    busy.value = false
  }
}
const graph = ref<GraphData | null>(null)
/** 协调者对话 `@` 提及候选：当前目标图谱中的实验（serial + 标题/类型/状态）；无数据时不提供 */
const goalMentionExperiments = computed(() => {
  const out: { serial: number; title?: string; kind_name?: string; status?: string; metrics?: (number | null)[] | null }[] = []
  const seen = new Set<number>()
  const g: any = graph.value
  const nodes: any[] = Array.isArray(g?.nodes) ? g.nodes : []
  for (const n of nodes) {
    if (!n || n.type !== 'exp') continue
    const serial = Number(n.serial)
    if (!Number.isInteger(serial) || serial <= 0 || seen.has(serial)) continue
    seen.add(serial)
    out.push({
      serial,
      title: String(n.title || n.label || ''),
      kind_name: String(n.kind_name || ''),
      status: String(n.status_text || ''),
    })
  }
  const live: any[] = Array.isArray((goal.value as any)?.live) ? (goal.value as any).live : []
  for (const x of live) {
    const serial = Number(x?.serial)
    if (!Number.isInteger(serial) || serial <= 0 || seen.has(serial)) continue
    seen.add(serial)
    out.push({
      serial,
      title: String(x.title || x.kind_name || ''),
      kind_name: String(x.kind_name || ''),
      status: String(x.status || ''),
      metrics: Array.isArray(x.metrics) ? x.metrics : null,
    })
  }
  out.sort((a, b) => a.serial - b.serial)
  return out
})
const mode = ref<'focus' | 'best' | 'recent'>('focus')
const tab = ref<'graph' | 'chat' | 'experience' | 'report'>('graph')
const tabs = [
  { key: 'graph', label: '实验图谱' },

  { key: 'experience', label: '项目经验' },
  { key: 'report', label: '研究报告' },
]

const AUDIT_PAGE = 20
const auditEvents = ref<any[]>([])
const auditTotal = ref(0)
const auditOffset = ref(0)
const auditStatus = ref('')
const auditQuery = ref('')
const auditLoading = ref(false)
const auditError = ref('')
let auditSeq = 0
type GoalEventsView = 'timeline' | 'audit'
const goalEventsView = ref<GoalEventsView>('timeline')
let auditLoaded = false

function showGoalEventsView(view: GoalEventsView) {
  if (view === 'audit' && !goal.value?.mine) return
  goalEventsView.value = view
  // 审计视图按需加载：只有第一次切入时才请求
  if (view === 'audit' && !auditLoaded) {
    auditLoaded = true
    void loadAudit(true)
  }
}

function setAuditStatus(status: string) {
  auditStatus.value = status
  void loadAudit(true)
}

function auditDetailText(a: any): string {
  const detail = a?.detail
  if (!detail || (typeof detail === 'object' && !Object.keys(detail).length)) return ''
  try {
    return JSON.stringify(detail, null, 2).slice(0, 2000)
  } catch {
    return String(detail)
  }
}

async function loadAudit(reset = false, delta = 0) {
  if (!goal.value?.mine) return
  const seq = ++auditSeq
  if (reset) auditOffset.value = 0
  else auditOffset.value = Math.max(0, auditOffset.value + delta)
  auditLoading.value = true
  auditError.value = ''
  try {
    const params = new URLSearchParams({ limit: String(AUDIT_PAGE), offset: String(auditOffset.value) })
    if (auditStatus.value) params.set('status', auditStatus.value)
    if (auditQuery.value.trim()) params.set('q', auditQuery.value.trim())
    const res = await api.get(`/goals/${goal.value.id}/audit?${params.toString()}`)
    if (seq !== auditSeq) return
    auditEvents.value = Array.isArray(res?.items) ? res.items : []
    auditTotal.value = Number(res?.total) || 0
    auditOffset.value = Number(res?.offset) || 0
  } catch (e) {
    if (seq !== auditSeq) return
    auditError.value = errText(e)
  } finally {
    if (seq === auditSeq) auditLoading.value = false
  }
}
const loading = ref(true)
const graphLoading = ref(false)
const busy = ref(false)
const error = ref('')
const strategyOverview = ref<ProjectStrategyOverview | null>(null)
const strategyGenerating = ref(false)
const strategyElapsed = ref(0)
let strategyTimer: number | undefined
const strategyError = ref('')
/** 战略 overview 请求序号与在飞目标键（project:goal）：切换目标后丢弃过期响应，避免并发堆叠 */
let strategyReqSeq = 0
let strategyReqInFlightKey = ''
/** 战略任务状态轮询在飞保护：慢响应时跳过下一次定时查询 */
let strategyPollInFlight = false
const experience = ref<any | null>(null)
const graphRef = ref<InstanceType<typeof GraphView> | null>(null)
const selectedNode = ref<GraphNode | null>(null)
const reportOpen = ref(false)
const reportExp = ref<number | null>(null)
const agentOpen = ref(false)
const agentExp = ref<number | null>(null)
const agentSerial = ref<number | null>(null)
const reviewOpen = ref(false)
const reviewExp = ref(0)

const unfreezingSlot = ref<number | null>(null)
const freezingSlot = ref<number | null>(null)
const datasetOpen = ref(false)
const reviseOpen = ref(false)
const editOpen = ref(false)
const baselineOpen = ref(false)

/* ---------- 约束限制编辑（仅目标属主；可留空，留空保存即清除） ---------- */
const guideOpen = ref(false)
const guideDraft = ref('')
const guideSaving = ref(false)
const guideError = ref('')
const goalGuideValid = computed(() => {
  const n = guideDraft.value.trim().length
  return n <= 2000
})

function openGuideDialog() {
  guideDraft.value = String(goal.value?.guide || '')
  guideError.value = ''
  guideOpen.value = true
}

async function saveGuide() {
  if (!goal.value || guideSaving.value) return
  const text = guideDraft.value.trim()
  if (text.length > 2000) {
    guideError.value = '约束限制不能超过 2000 字'
    return
  }
  guideSaving.value = true
  guideError.value = ''
  try {
    const res = await interveneGoal(goal.value.id, { action: 'guidance', guide: text })
    if (goal.value?.id === res.id) goal.value = res
    guideOpen.value = false
    ElMessage.success(text ? '约束限制已更新，将作为硬约束生效' : '已清除约束限制')
  } catch (e) {
    guideError.value = errText(e)
    ElMessage.error(guideError.value)
  } finally {
    guideSaving.value = false
  }
}

/** 项目详情（用于目标修订回填真实字段：resource_options / metric_defs / task_type 等） */
const projectDetail = ref<Project | null>(null)
let timer: number | undefined
/** 目标详情/图谱请求的在飞保护：同一目标同一时刻只允许一个请求在飞，避免慢响应时定时器持续堆叠；序号用于丢弃被强制刷新取代的过期响应 */
let goalReqSeq = 0
let goalReqInFlightSeq = 0
let goalReqInFlightGid = 0
let graphReqSeq = 0
let graphReqInFlightSeq = 0
let graphReqInFlightGid = 0

/**
 * 当前目标结果的实际运行模式，只依据实验/趋势项自带的 mode 判定：
 * real / sim / mixed；缺失或加载失败时返回 unknown（界面用中性文案，不武断写成“模拟结果”）。
 */
const goalMode = computed(() => {
  const g: any = goal.value
  if (!g) return 'unknown' as const
  return resolveRunMode([...(Array.isArray(g.live) ? g.live : []), ...(Array.isArray(g.trend) ? g.trend : [])])
})
const goalModeNote = computed(() => goalModeText(goalMode.value))

/** 项目基线指标：优先使用目标/项目响应里的 base_metrics；都没有时按「未测量」处理 */
const projectBaseMetrics = ref<(number | null)[] | null>(null)
const baseline = computed<(number | null)[]>(() => {
  const g: any = goal.value
  if (Array.isArray(g?.base_metrics)) return g.base_metrics
  if (projectBaseMetrics.value) return projectBaseMetrics.value
  return []
})

/** 基线是否已有任何实测值（全 null 表示尚无基线实验） */
const hasBaseline = computed(() => !allMetricsBlank(baseline.value))

/** 当前最佳是否已有任何实测值（全 null 表示尚无基线实验） */
const hasBest = computed(() => !allMetricsBlank(goal.value?.best))

/** 顶部副标题：没有任何最佳值时不再显示「基线」模板文案 */
const bestSummary = computed(() => {
  if (!hasBest.value) return '尚无基线实验'
  return goal.value?.top ? '最佳方案 EXP-' + goal.value.top : '基线'
})

/** 目标所有者且目标处于可调整状态时，槽位面板才展示并发/槽位步进器 */
const canAdjustSlots = computed(() => {
  const g = goal.value
  if (!g) return false
  return g.mine && !g.archived && !g.held.length && ['待开始', '研究中', '已暂停'].includes(g.state)
})

function remoteStatusSuffix(status?: string | null, exitCode?: number | null) {
  const label = remoteStatusLabel(status, exitCode)
  return label ? ` · ${label}` : ''
}

async function loadProjectMode() {
  const pid = goal.value?.project_id
  if (!pid) return
  try {
    const p = await api.get<Project>(`/projects/${pid}`)
    if (goal.value?.project_id !== pid) return
    projectDetail.value = p || null
    if (p && Array.isArray(p.base_metrics)) projectBaseMetrics.value = p.base_metrics
  } catch {
    /* 项目档案读取失败不影响研究页主流程；修订弹窗仍会用目标详情中的字段兜底 */
  }
}

const strategy = computed<ProjectStrategy | null>(() => strategyOverview.value?.latest || null)
const strategyGoal = computed<StrategyGoal | null>(() => {
  const g = goal.value
  const s = strategy.value
  if (!g || !s) return null
  const list = Array.isArray(s.goals) ? s.goals : []
  return list.find((x) => Number(x.goal_id) === Number(g.id)) || null
})
const strategyStagnation = computed<StrategyStagnation | null>(() => {
  const g = goal.value
  const map = strategyOverview.value?.stagnation
  if (!g || !map) return null
  return map[String(g.id)] || null
})
const strategyLastError = computed(() => {
  if (strategy.value) return ''
  const run = strategyOverview.value?.last_run
  return run && run.status === 'error' ? run.error || '生成失败' : ''
})

/** 目标修订传给 TargetDialog 的项目对象：合并项目详情（resource_options/metric_defs/...）与目标详情兜底字段，不使用写死下标 */
const reviseProject = computed(() => buildReviseProject(goal.value, projectDetail.value))
const revisePrevious = computed(() => buildRevisePrevious(goal.value))

function baseMetric(i: number): number | null {
  const v = baseline.value[i]
  return v === null || v === undefined ? null : v
}

/* ---------- 新任务类型指标定义 / 目标条件（legacy 项目缺省时回退旧逻辑） ---------- */

const metricDefs = computed<any[]>(() => {
  const g: any = goal.value
  return Array.isArray(g?.metric_defs) ? g.metric_defs : []
})

const bestTestMetrics = computed<Record<string, Record<string, number>>>(() => {
  const g: any = goal.value
  const tm = g?.best_test_metrics
  return tm && typeof tm === 'object' && !Array.isArray(tm) ? tm : {}
})

function defAt(i: number): any | undefined {
  return metricDefs.value[i]
}

function metricValue(i: number, v: any): string {
  return formatMetricText(defAt(i), v, { domain: goal.value?.domain, index: i })
}

function targetText(i: number): string {
  const t = goal.value?.target?.[i]
  if (t === null || t === undefined) return '—'
  return `${metricOp(defAt(i), { domain: goal.value?.domain, index: i })} ${formatMetricValue(defAt(i), t, { domain: goal.value?.domain, index: i })}`
}

/** 最佳实验逐条条件核对：优先使用后端 condition_results；缺省时按 conditions + best_test_metrics 本地推导 */
const conditionRows = computed<any[]>(() => {
  const g: any = goal.value
  if (!g) return []
  const results: any[] = Array.isArray(g.condition_results) ? g.condition_results : []
  if (results.length) return results
  const conds: any[] = Array.isArray(g.conditions) ? g.conditions : []
  if (!conds.length) return []
  const tm = bestTestMetrics.value
  return conds.map((c: any) => {
    const actual = conditionActualFromMetrics(c, tm)
    const missing = actual === null || actual === undefined
    return {
      ...c,
      text: conditionSummary(c),
      actual,
      missing,
      satisfied: !missing && evaluateCondition(c, actual),
    }
  })
})

function condText(c: any): string {
  if (!c) return ''
  if (c.text) return String(c.text)
  const def = metricDefByKey(metricDefs.value, c.metric)
  return conditionSummary({ ...c, metric_label: c.metric_label || def?.label || def?.name || c.metric })
}

/** 顶部「目标条件达成概览」右侧汇总：已满足条件数 + 基线实验 */
const satisfiedConditionCount = computed(() => conditionRows.value.filter((r: any) => conditionStateClass(r) === 'cond-ok').length)
const condOverviewSummary = computed(() => {
  const rows = conditionRows.value
  const baseline = hasBest.value ? `当前最佳实验 EXP-${goal.value?.top}` : '尚无基线实验'
  if (!rows.length) return baseline
  return `已满足 ${satisfiedConditionCount.value}/${rows.length} 条件 · ${baseline}`
})

/** 图谱 tab 的目标条件概览：优先使用图谱接口的 condition_overview，缺省时回退目标条件核对结果 */
const graphConditionRows = computed<any[]>(() => {
  const g: any = graph.value
  const overview: any[] = Array.isArray(g?.condition_overview) ? g.condition_overview : []
  if (overview.length) {
    return overview.map((c: any) => {
      const raw = c.best_actual
      const actual = raw === null || raw === undefined || Number.isNaN(Number(raw)) ? null : Number(raw)
      const missing = actual === null
      return {
        ...c,
        text: c.text || '',
        actual,
        missing,
        satisfied: !missing && !!c.satisfied,
        best_serial: c.best_serial ?? null,
      }
    })
  }
  return conditionRows.value
})

const testMetricRows = computed(() =>
  Object.entries(bestTestMetrics.value).map(([test, values]) => ({ test, values: values || {} })),
)

const testMetricColumns = computed<any[]>(() => {
  const defs = metricDefs.value
  const withTm = defs.filter((d: any) => d && d.test_metric)
  const cols: any[] = withTm.length ? withTm.slice() : defs.slice()
  const covered = new Set(cols.map((d: any) => d.key))
  const keys = new Set<string>()
  for (const row of testMetricRows.value) Object.keys(row.values || {}).forEach((k) => keys.add(k))
  for (const k of keys) {
    if (covered.has(k)) continue
    const existing = defs.find((d: any) => d && d.key === k)
    cols.push(existing || { key: k, label: k, name: k, format: 'number', decimals: 2 })
    covered.add(k)
  }
  return cols
})

const selectedNodeConditions = computed<any[]>(() => {
  const x: any = selectedNode.value
  return Array.isArray(x?.conditions) ? x.conditions : []
})

const showConditionDetail = computed(
  () => conditionRows.value.length > 0 || testMetricRows.value.length > 0 || graphConditionRows.value.length > 0,
)

function liveCond(x: any): { passed: number; total: number; all: boolean } | null {
  const total = Number(x?.conditions_total || 0)
  if (!(total > 0)) return null
  const passed = Number(x?.conditions_passed || 0)
  return { passed, total, all: passed >= total }
}

/* ---------- 页内导航 ---------- */
const GOAL_NAV = [
  { id: 'goal-overview', label: '概览' },
  { id: 'goal-workbench', label: '图谱与趋势' },
  { id: 'goal-conversation', label: '协调对话' },
  { id: 'goal-director', label: '专家对话' },
  { id: 'goal-events', label: '事件' },
  { id: 'goal-audit', label: '审计' },
  { id: 'goal-slots', label: '槽位与时间线' },
]

function jumpTo(id: string) {
  if (id === 'goal-director') {
    openDirectorWindow()
    return
  }
  if (id === 'goal-audit') showGoalEventsView('audit')
  else if (id === 'goal-events') showGoalEventsView('timeline')
  const anchorId = id === 'goal-audit' || id === 'goal-events' ? 'goal-events' : id
  const el = document.getElementById(anchorId)
  if (el && typeof el.scrollIntoView === 'function') {
    el.scrollIntoView({ behavior: 'smooth', block: 'start' })
  }
}

/* ---------- 方向指导摘要 ---------- */
const guidePreview = computed(() => {
  const raw = String(goal.value?.guide || '')
  const text = raw
    .replace(/```[\s\S]*?```/g, ' ')
    .replace(/!\[[^\]]*\]\([^)]*\)/g, ' ')
    .replace(/\[([^\]]*)\]\([^)]*\)/g, '$1')
    .replace(/[#>*_`]/g, '')
    .replace(/\s+/g, ' ')
    .trim()
  return text.length > 80 ? text.slice(0, 80) + '…' : text
})

/* ---------- 协调者计划（只读；write_plan 通过 goal.plan 事件触发刷新） ---------- */
const latestPlan = computed(() => goal.value?.latest_plan || null)
const planResult = computed(() => (latestPlan.value?.result || {}) as Partial<AgentPlan>)
const planSummary = computed(() => String(planResult.value.summary || ''))
const planIdeas = computed(() => (Array.isArray(planResult.value.ideas) ? planResult.value.ideas : []))
const planNextSteps = computed(() => (Array.isArray(planResult.value.next_steps) ? planResult.value.next_steps : []))
const planMeta = computed(() => {
  const p = latestPlan.value
  if (!p) return ''
  const at = p.created_at ? fmtDateTime(p.created_at) : ''
  return [at ? `更新于 ${at}` : '', p.model ? `模型 ${p.model}` : ''].filter(Boolean).join(' · ')
})

/* ---------- 协调者待办（只读小面板；数据来自 /goals/{id}/coordinator/todos） ---------- */
interface CoordinatorTodoItem {
  id: number
  content: string
  status: string
  created_at: string
  updated_at: string
}
const coordinatorTodos = ref<CoordinatorTodoItem[]>([])
let todoReqInFlight = false

/** opencode 风格进度摘要：待办 N · 完成 K/M */
const todoProgressText = computed(() => {
  const total = coordinatorTodos.value.length
  const done = coordinatorTodos.value.filter((t) => t.status === 'done').length
  const pending = coordinatorTodos.value.filter((t) => t.status === 'pending').length
  if (!total) return '暂无待办'
  return `待办 ${pending} · 完成 ${done}/${total}`
})

async function loadCoordinatorTodos() {
  const gid = goal.value?.id
  if (!gid || todoReqInFlight) return
  todoReqInFlight = true
  try {
    const res = await api.get<{ todos: CoordinatorTodoItem[]; pending_count: number; done_count: number }>(
      `/goals/${gid}/coordinator/todos?status=all`,
    )
    if (goal.value?.id !== gid) return
    coordinatorTodos.value = [...(res?.todos || [])].sort((a, b) =>
      a.status === b.status ? 0 : a.status === 'pending' ? -1 : b.status === 'pending' ? 1 : 0,
    )
  } catch {
    /* 加载失败不打断主流程，面板保持空态 */
  } finally {
    todoReqInFlight = false
  }
}

/* ---------- 研究假设账本（只读卡片 + owner 人工裁断；数据来自 /goals/{id}/hypotheses） ---------- */

interface HypothesisStatusMeta {
  label: string
  cls: string
}

const HYPOTHESIS_STATUS_META: Record<HypothesisStatus, HypothesisStatusMeta> = {
  open: { label: '待验证', cls: 'hypo-badge-muted' },
  testing: { label: '验证中', cls: 'hypo-badge-blue' },
  supported: { label: '已证实', cls: 'hypo-badge-ok' },
  refuted: { label: '已证伪', cls: 'hypo-badge-fail' },
  inconclusive: { label: '暂不确定', cls: 'hypo-badge-warn' },
  dropped: { label: '已放弃', cls: 'hypo-badge-dropped' },
}

const CONCLUDE_STATUS_OPTIONS: { value: HypothesisStatus; label: string }[] = [
  { value: 'supported', label: '已证实' },
  { value: 'refuted', label: '已证伪' },
  { value: 'inconclusive', label: '暂不确定' },
  { value: 'dropped', label: '已放弃' },
]

const HYPOTHESIS_CONCLUSION_MAX = 500
const HYPOTHESIS_COLLAPSED_CONCLUDED = 3

const hypotheses = ref<GoalHypothesis[]>([])
const hypothesisCounts = ref<HypothesisCounts>(emptyHypothesisCounts())
const hypothesesLoading = ref(false)
const hypothesesError = ref('')
const hypothesesExpanded = ref(false)
let hypothesisReqSeq = 0
let hypothesisReqInFlightGid = 0

function emptyHypothesisCounts(): HypothesisCounts {
  return { total: 0, open: 0, testing: 0, supported: 0, refuted: 0, inconclusive: 0, dropped: 0 }
}

function computeHypothesisCounts(list: GoalHypothesis[]): HypothesisCounts {
  const c = emptyHypothesisCounts()
  for (const h of list || []) {
    if (!h) continue
    c.total += 1
    const s = h.status
    if (s === 'open' || s === 'testing' || s === 'supported' || s === 'refuted' || s === 'inconclusive' || s === 'dropped') {
      c[s] += 1
    }
  }
  return c
}

/** 后端 counts 优先；缺失或与列表明显不一致（total=0 但列表非空）时按列表重算 */
function normalizeHypothesisCounts(raw: any, list: GoalHypothesis[]): HypothesisCounts {
  const c = computeHypothesisCounts(list)
  if (!raw || typeof raw !== 'object') return c
  const rawTotal = Number(raw.total)
  if (Number.isFinite(rawTotal) && rawTotal >= 0 && !(rawTotal === 0 && c.total > 0)) c.total = rawTotal
  for (const k of ['open', 'testing', 'supported', 'refuted', 'inconclusive', 'dropped'] as const) {
    const n = Number(raw[k])
    if (Number.isFinite(n) && n >= 0) c[k] = n
  }
  return c
}

function isHypothesisActive(status: string | null | undefined): boolean {
  return status === 'open' || status === 'testing'
}

function hypothesisStatusLabel(status: string): string {
  return HYPOTHESIS_STATUS_META[status as HypothesisStatus]?.label || status || '未知'
}

function hypothesisStatusClass(status: string): string {
  return HYPOTHESIS_STATUS_META[status as HypothesisStatus]?.cls || 'hypo-badge-muted'
}

function hypothesisCodeNum(h: GoalHypothesis): number {
  const m = /(\d+)/.exec(String(h?.code || ''))
  return m ? Number(m[1]) : Number.MAX_SAFE_INTEGER
}

function hypothesisTimeValue(h: GoalHypothesis): number {
  const raw = h?.concluded_at || h?.updated_at || h?.created_at || ''
  const t = Date.parse(String(raw))
  return Number.isFinite(t) ? t : 0
}

/** 列表排序：按 H 编号自然序；无编号的排在最后并按 id 兜底 */
const sortedHypotheses = computed(() =>
  [...hypotheses.value].sort((a, b) => {
    const na = hypothesisCodeNum(a)
    const nb = hypothesisCodeNum(b)
    if (na !== nb) return na - nb
    return Number(a.id) - Number(b.id)
  }),
)

const concludedHypotheses = computed(() => sortedHypotheses.value.filter((h) => !isHypothesisActive(h.status)))

/** 默认显示 open/testing + 最近 3 条已结论；展开后显示全部 */
const visibleHypotheses = computed(() => {
  if (hypothesesExpanded.value) return sortedHypotheses.value
  const recent = [...concludedHypotheses.value]
    .sort((a, b) => hypothesisTimeValue(b) - hypothesisTimeValue(a))
    .slice(0, HYPOTHESIS_COLLAPSED_CONCLUDED)
  const recentIds = new Set(recent.map((h) => h.id))
  return sortedHypotheses.value.filter((h) => isHypothesisActive(h.status) || recentIds.has(h.id))
})

/** 头部统计：验证中 · 已证实 · 已证伪 · 待验证等非零项 + 总数；空账本显示「尚无假设」 */
const hypothesisCountsText = computed(() => {
  const c = hypothesisCounts.value || emptyHypothesisCounts()
  const total = Math.max(Number(c.total) || 0, hypotheses.value.length)
  if (!total) return '尚无假设'
  const parts: string[] = []
  const add = (n: any, label: string) => {
    const v = Number(n) || 0
    if (v > 0) parts.push(`${label} ${v}`)
  }
  add(c.testing, '验证中')
  add(c.supported, '已证实')
  add(c.refuted, '已证伪')
  add(c.inconclusive, '暂不确定')
  add(c.dropped, '已放弃')
  add(c.open, '待验证')
  parts.push(`共 ${total} 条`)
  return parts.join(' · ')
})

/** 预测条件展示：预测：指标 op 阈值 @测试集 */
function hypothesisPredictedText(h: GoalHypothesis): string {
  const p = h?.predicted
  if (!p) return ''
  const def = metricDefByKey(metricDefs.value, p.metric)
  const metric = String(def?.label || def?.name || p.metric || '').trim()
  const rawOp = String(p.op ?? '').trim()
  const opMap: Record<string, string> = { ge: '≥', gte: '≥', '>=': '≥', le: '≤', lte: '≤', '<=': '≤', gt: '>', lt: '<', eq: '=', '==': '=' }
  const op = opMap[rawOp.toLowerCase()] || rawOp
  let target = ''
  if (p.target !== null && p.target !== undefined && String(p.target) !== '') {
    target = def ? formatMetricValue(def, Number(p.target)) : String(p.target)
  }
  const testSet = String(p.test_set ?? '').trim()
  const head = [metric, op, target].filter((x) => String(x).length > 0).join(' ')
  return `预测：${head}${testSet ? ' @' + testSet : ''}`.trim()
}

/* ---------- 假设账本二期：自动判定与证据展示 ---------- */

/** 条目级「判定」徽标：需补证据（橙）/ 建议证实（绿）/ 建议证伪（红）/ 证据不足（灰） */
const HYPOTHESIS_RECOMMENDED_META: Record<HypothesisEvidenceRecommendation, HypothesisStatusMeta> = {
  needs_more_data: { label: '需补证据', cls: 'hypo-badge-warn' },
  supported: { label: '建议证实', cls: 'hypo-badge-ok' },
  refuted: { label: '建议证伪', cls: 'hypo-badge-fail' },
  inconclusive: { label: '证据不足', cls: 'hypo-badge-muted' },
}

type ExperimentVerdictKey = 'met' | 'not_met' | 'inconclusive'

/** 实验级自动判定标记：✓ 达标 / ✗ 未达 / ? 无法判定 */
const EXPERIMENT_VERDICT_META: Record<ExperimentVerdictKey, HypothesisStatusMeta> = {
  met: { label: '✓ 达标', cls: 'exp-verdict-met' },
  not_met: { label: '✗ 未达', cls: 'exp-verdict-not-met' },
  inconclusive: { label: '? 无法判定', cls: 'exp-verdict-inconclusive' },
}

function experimentVerdictKey(verdict: HypothesisVerdict | null | undefined): ExperimentVerdictKey | '' {
  if (verdict === 'predicted_met') return 'met'
  if (verdict === 'predicted_not_met') return 'not_met'
  if (verdict === 'inconclusive') return 'inconclusive'
  return ''
}

function experimentVerdictLabel(verdict: HypothesisVerdict | null | undefined): string {
  const k = experimentVerdictKey(verdict)
  return k ? EXPERIMENT_VERDICT_META[k].label : ''
}

function experimentVerdictClass(verdict: HypothesisVerdict | null | undefined): string {
  const k = experimentVerdictKey(verdict)
  return k ? EXPERIMENT_VERDICT_META[k].cls : ''
}

function experimentChipTitle(ex: { serial?: number; verdict?: HypothesisVerdict | null; verdict_note?: string } | null | undefined): string {
  const note = String(ex?.verdict_note ?? '').trim()
  if (note) return note
  const label = experimentVerdictLabel(ex?.verdict)
  return label ? `自动判定：${label}` : `查看 EXP-${ex?.serial} 实验报告`
}

/** 推荐结论：优先取 evidence.recommended；旧数据缺 evidence 时按实验 verdict 兜底推导 */
function hypothesisRecommended(h: GoalHypothesis | null | undefined): HypothesisEvidenceRecommendation | '' {
  const raw = h?.evidence?.recommended
  if (raw && HYPOTHESIS_RECOMMENDED_META[raw as HypothesisEvidenceRecommendation]) {
    return raw as HypothesisEvidenceRecommendation
  }
  let met = 0
  let notMet = 0
  for (const ex of h?.experiments || []) {
    if (!ex) continue
    if (ex.verdict === 'predicted_met') met += 1
    else if (ex.verdict === 'predicted_not_met') notMet += 1
  }
  if (!met && !notMet) return ''
  if (met > notMet) return 'supported'
  if (notMet > met) return 'refuted'
  return 'inconclusive'
}

/** 条目已有自动判定信号：至少一条实验 verdict 或 evidence 字段存在 */
function hasHypothesisVerdictSignal(h: GoalHypothesis | null | undefined): boolean {
  if (!h) return false
  if (h.evidence && typeof h.evidence === 'object') return true
  return Array.isArray(h.experiments) && h.experiments.some((ex) => !!ex && experimentVerdictKey(ex.verdict) !== '')
}

/** 推荐结论文案（未知值返回空串） */
function hypothesisRecommendedLabel(h: GoalHypothesis | null | undefined): string {
  const r = hypothesisRecommended(h)
  return (r && HYPOTHESIS_RECOMMENDED_META[r]?.label) || ''
}

function hypothesisRecommendedClass(h: GoalHypothesis | null | undefined): string {
  const r = hypothesisRecommended(h)
  return (r && HYPOTHESIS_RECOMMENDED_META[r]?.cls) || 'hypo-badge-muted'
}

/** 是否展示条目级「判定」徽标：有 verdict/evidence 信号且 status 仍为进行中（open/testing）；
 *  status 已结论（supported/refuted/inconclusive/dropped）时优先显示状态本身，不重复显示 recommended */
function showHypothesisVerdictBadge(h: GoalHypothesis | null | undefined): boolean {
  if (!h) return false
  if (HYPOTHESIS_STATUS_META[h.status as HypothesisStatus] && !isHypothesisActive(h.status)) return false
  if (!hasHypothesisVerdictSignal(h)) return false
  return !!hypothesisRecommended(h)
}

function hypothesisNeedsMoreData(h: GoalHypothesis | null | undefined): boolean {
  return hypothesisRecommended(h) === 'needs_more_data'
}

function hypothesisEvidenceWarning(h: GoalHypothesis | null | undefined): string {
  return String(h?.evidence_warning ?? '').trim()
}

/** 证据行文案：验证 N 次 · 有/无对照 */
function hypothesisEvidenceText(h: GoalHypothesis): string {
  const ev = h?.evidence
  if (!ev) return ''
  const n = Number.isFinite(Number(ev.repeats)) ? Math.max(0, Number(ev.repeats)) : 0
  return `验证 ${n} 次 · ${ev.has_control ? '有对照' : '无对照'}`
}

/** 人工裁断证据不足的提醒（不阻止保存）：仅当用户选择已证实/已证伪且自动证据不足以支撑 */
const concludeEvidenceWarning = computed(() => {
  const h = concludeTarget.value
  if (!h) return ''
  const s = concludeStatus.value
  if (s !== 'supported' && s !== 'refuted') return ''
  const ev = h.evidence
  if (!ev) return ''
  const repeats = Number.isFinite(Number(ev.repeats)) ? Math.max(0, Number(ev.repeats)) : 0
  const hasControl = !!ev.has_control
  const lacks = ev.recommended === 'needs_more_data' || repeats < 2 || !hasControl
  if (!lacks) return ''
  const reasons: string[] = []
  if (repeats < 2) reasons.push(`仅 ${repeats} 个验证实验`)
  if (!hasControl) reasons.push('缺对照')
  return `证据不足（${reasons.join(' / ') || '自动证据不足'}），人工裁断将以你的判断为准`
})

/** 裁断弹窗自动证据小结：推荐结论 + 验证 N 次 · 有无对照 · 达标 x / 未达 y */
const concludeEvidenceText = computed(() => {
  const h = concludeTarget.value
  const ev = h?.evidence
  if (!ev) return ''
  const n = Number.isFinite(Number(ev.repeats)) ? Math.max(0, Number(ev.repeats)) : 0
  const met = Number.isFinite(Number(ev.met_count)) ? Math.max(0, Number(ev.met_count)) : 0
  const notMet = Number.isFinite(Number(ev.not_met_count)) ? Math.max(0, Number(ev.not_met_count)) : 0
  const rec = hypothesisRecommendedLabel(h)
  const parts = [
    `验证 ${n} 次`,
    ev.has_control ? '有对照' : '无对照',
    `达标 ${met} / 未达 ${notMet}`,
  ]
  return `${rec ? rec + ' · ' : ''}${parts.join(' · ')}`
})

/* ---------- 实验关联 chip：按 serial 找到实验 id 后打开报告；当前视图未包含时补查一次图谱 ---------- */
function findExperimentIdBySerial(serial: number): number | null {
  const live = Array.isArray(goal.value?.live) ? goal.value!.live : []
  for (const x of live as any[]) {
    if (x && Number(x.serial) === serial && Number(x.id) > 0) return Number(x.id)
  }
  const nodes = Array.isArray(graph.value?.nodes) ? graph.value!.nodes : []
  for (const n of nodes as any[]) {
    if (n && Number(n.serial) === serial && Number(n.exp_id) > 0) return Number(n.exp_id)
  }
  const expEvents = Array.isArray(goal.value?.coordinator_events) ? goal.value!.coordinator_events : []
  for (const ev of expEvents as any[]) {
    if (ev && Number(ev.serial) === serial && Number(ev.exp_id) > 0) return Number(ev.exp_id)
  }
  return null
}

async function openReportBySerial(serial: number | null | undefined) {
  const s = Number(serial)
  if (!Number.isInteger(s) || s <= 0) return
  const gid = goal.value?.id
  if (!gid) return
  const id = findExperimentIdBySerial(s)
  if (id) {
    openReport(id)
    return
  }
  try {
    const res = await api.get<GraphData>(`/goals/${gid}/graph?mode=recent`)
    if (goal.value?.id !== gid) return
    const node = (res?.nodes || []).find((n: any) => n && Number(n.serial) === s && Number(n.exp_id) > 0)
    if (node && node.exp_id) {
      openReport(Number(node.exp_id))
      return
    }
  } catch {
    /* 补查失败按未找到处理 */
  }
  ElMessage.error(`未找到 EXP-${s} 对应的实验报告`)
}

async function loadGoalHypotheses(force = false) {
  const gid = Number(route.params.id)
  if (!gid) return
  // 同一目标的请求已有在飞时跳过（轮询场景不堆积）；force（初始化/切换目标/重试）允许强制刷新
  if (!force && hypothesisReqInFlightGid === gid) return
  const seq = ++hypothesisReqSeq
  hypothesisReqInFlightGid = gid
  hypothesesLoading.value = true
  try {
    const res = (await getGoalHypotheses(gid)) as GoalHypothesesResponse | null | undefined
    if (seq !== hypothesisReqSeq) return
    if (Number(route.params.id) !== gid) return
    if (goal.value && goal.value.id !== gid) return
    const list: GoalHypothesis[] = Array.isArray(res?.hypotheses) ? (res!.hypotheses as GoalHypothesis[]) : []
    hypotheses.value = list
    hypothesisCounts.value = normalizeHypothesisCounts(res?.counts, list)
    hypothesesError.value = ''
  } catch (e) {
    if (seq !== hypothesisReqSeq) return
    if (Number(route.params.id) !== gid) return
    // 假设账本失败不阻断目标详情，仅在卡片内提示重试
    hypothesesError.value = errText(e)
  } finally {
    if (seq === hypothesisReqSeq) {
      hypothesisReqInFlightGid = 0
      hypothesesLoading.value = false
    }
  }
}

function resetGoalHypothesesState() {
  hypothesisReqSeq += 1
  hypothesisReqInFlightGid = 0
  hypotheses.value = []
  hypothesisCounts.value = emptyHypothesisCounts()
  hypothesesLoading.value = false
  hypothesesError.value = ''
  hypothesesExpanded.value = false
  concludeOpen.value = false
  concludeTarget.value = null
  concludeStatus.value = ''
  concludeConclusion.value = ''
  concludeSaving.value = false
  concludeError.value = ''
}

/** 裁断成功后用返回 DTO 更新对应条目并重算 counts */
function applyHypothesisUpdate(updated: GoalHypothesis | null | undefined, target: GoalHypothesis) {
  const next = hypotheses.value.slice()
  const idx = next.findIndex((x) => x && x.id === target.id)
  const merged: GoalHypothesis = updated && typeof updated === 'object' ? { ...target, ...updated } : target
  // 裁断响应未携带 evidence_warning（旧后端/明确为空）时清掉旧提示，避免残留
  if (updated && typeof updated === 'object' && !String(updated.evidence_warning ?? '').trim()) {
    delete (merged as any).evidence_warning
  }
  if (idx >= 0) next[idx] = merged
  else next.push(merged)
  hypotheses.value = next
  hypothesisCounts.value = computeHypothesisCounts(next)
}

const concludeOpen = ref(false)
const concludeTarget = ref<GoalHypothesis | null>(null)
const concludeStatus = ref<HypothesisStatus | ''>('')
const concludeConclusion = ref('')
const concludeSaving = ref(false)
const concludeError = ref('')

const canSaveConclude = computed(
  () =>
    !concludeSaving.value &&
    !!concludeStatus.value &&
    concludeConclusion.value.trim().length > 0 &&
    concludeConclusion.value.trim().length <= HYPOTHESIS_CONCLUSION_MAX,
)

function openConcludeDialog(h: GoalHypothesis) {
  if (!goal.value?.mine) return
  concludeTarget.value = h
  concludeStatus.value = ''
  concludeConclusion.value = ''
  concludeError.value = ''
  concludeSaving.value = false
  concludeOpen.value = true
}

function resetConcludeForm() {
  if (concludeSaving.value) return
  concludeTarget.value = null
  concludeStatus.value = ''
  concludeConclusion.value = ''
  concludeError.value = ''
}

async function saveConclude() {
  const g = goal.value
  const h = concludeTarget.value
  if (!g || !h || !canSaveConclude.value) return
  const gid = g.id
  const status = concludeStatus.value as HypothesisStatus
  const conclusion = concludeConclusion.value.trim()
  concludeSaving.value = true
  concludeError.value = ''
  try {
    const updated = await concludeGoalHypothesis(gid, h.id, { status, conclusion })
    if (goal.value?.id !== gid) return
    applyHypothesisUpdate(updated, h)
    concludeOpen.value = false
    ElMessage.success('已记录假设裁断')
  } catch (e) {
    concludeError.value = errText(e)
  } finally {
    concludeSaving.value = false
  }
}

/* ---------- 协调事件：筛选与按实验分组 ---------- */
type EventItem = NonNullable<GoalDetail['coordinator_events']>[number]
type EventKind = 'all' | 'experiment' | 'platform' | 'tool' | 'log' | 'warn'

const EVENT_FILTERS: { key: EventKind; label: string }[] = [
  { key: 'all', label: '全部' },
  { key: 'experiment', label: '实验' },
  { key: 'tool', label: '派发' },
  { key: 'platform', label: '平台' },
  { key: 'log', label: '协调动作' },
  { key: 'warn', label: '仅异常' },
]
const eventFilter = ref<EventKind>('all')

function eventKindOf(e: EventItem): Exclude<EventKind, 'all'> {
  if (String(e.id || '').startsWith('log-')) return 'log'
  const text = String(e.text || '')
  if (/失败|错误|异常|中断|超时|拦截|error|failed/i.test(text)) return 'warn'
  if (/派发给|工具|调用/.test(text)) return 'tool'
  if (e.serial != null) return 'experiment'
  return 'platform'
}

const allEvents = computed<EventItem[]>(() => {
  const base = goal.value?.coordinator_events || []
  const logs = (goal.value?.log || []).map((text, i) => {
    const m = /#(\d+)/.exec(String(text || ''))
    return {
      id: 'log-' + i,
      text: String(text || ''),
      serial: m ? Number(m[1]) : null,
      created_at: '',
    } as EventItem
  })
  return [...base, ...logs]
})

/** 事件正文：去掉「通知协调者 · 状态 · 」前缀，保留可读内容 */
function eventText(e: EventItem): string {
  return String(e.text || '').replace(/^通知协调者 · [^·]+ · /, '')
}

const eventCounts = computed<Record<string, number>>(() => {
  const counts: Record<string, number> = { all: allEvents.value.length, experiment: 0, platform: 0, tool: 0, log: 0, warn: 0 }
  for (const e of allEvents.value) counts[eventKindOf(e)] += 1
  return counts
})

const filteredEvents = computed<EventItem[]>(() => {
  if (eventFilter.value === 'all') return allEvents.value
  return allEvents.value.filter((e) => eventKindOf(e) === eventFilter.value)
})

const eventGroups = computed<{ key: string; serial: number | null; events: EventItem[] }[]>(() => {
  const out: { key: string; serial: number | null; events: EventItem[] }[] = []
  for (const e of filteredEvents.value) {
    const serial = e.serial ?? null
    const last = out[out.length - 1]
    if (serial != null && last && last.serial === serial) last.events.push(e)
    else out.push({ key: String(e.id), serial, events: [e] })
  }
  return out
})


/* ---------- 协调者对话：多会话窗口 ---------- */

/** 默认会话窗口在 windows store 中的 id（保留旧行为与顶部最小化图标）；其他会话为 goal-coordinator-<sessionId> */
const GOAL_CHAT_WINDOW_ID = 'goal-coordinator'
const CHAT_WINDOW_PREFIX = 'goal-coordinator-'
const CHAT_WINDOW_ICON = '◉'
const CHAT_WINDOW_WIDTH = 760
const CHAT_WINDOW_HEIGHT = 640
const SESSION_TITLE_MAX = 120
/** 会话列表（标题 / 生成中 / 最近消息）的周期刷新：10 秒一次，只更新列表数据、不触发消息重算 */
const CHAT_SESSIONS_POLL_MS = 10000
const DEFAULT_CHAT_SESSION_TITLE = '与协调者对话'

/** 会话 id 对应的窗口 id：默认会话沿用 goal-coordinator，其余按会话 id 区分 */
function chatWindowId(session: Pick<CoordinatorSession, 'id' | 'is_default'>): string {
  return isDefaultSession(session) ? GOAL_CHAT_WINDOW_ID : `${CHAT_WINDOW_PREFIX}${session.id}`
}

const chatSessions = ref<CoordinatorSession[]>([])
const chatSessionsActive = ref<Record<string, boolean>>({})
const chatSessionsLoading = ref(false)
const chatSessionsLoaded = ref(false)
const chatSessionsError = ref('')
const chatNewSessionBusy = ref(false)
const chatDeletingSessionIds = ref<number[]>([])
/** 已打开（且未最小化）的会话窗口 id：会话列表的选中态、逐窗口刷新/恢复通知共用 */
const chatOpenWindowIds = ref<string[]>([])
/** 各对话面板上报的「生成中」状态，键为 `目标:窗口id` */
const chatGeneratingMap = ref<Record<string, boolean>>({})
/** 面板实例引用（按 `目标:窗口id` 记录），切换目标时用于清理在飞请求 */
const chatPanelRefs = new Map<string, { resetChatState?: () => void; bindContext?: () => void }>()
/** 会话列表请求序号与在飞键：切换目标 / 卸载后丢弃过期响应 */
let chatSessionsSeq = 0
let chatSessionsInFlightKey = ''
let chatSessionsTimer: number | undefined
/** 当前会话窗口归属的目标 id（用于隔离不同目标的窗口 key 与在飞状态） */
let chatWindowTargetId: number | null = null
// 窗口恢复 / 页面级刷新（orbit:event goal.chat）的序号：按窗口 id 分别递增，只通知对应窗口的对话面板
const chatRestoreSeqs = ref<Record<string, number>>({})
const chatRefreshTick = ref(0)
const chatRefreshSeqs = ref<Record<string, number>>({})
/** 会话重命名内联编辑状态 */
const chatRenamingSessionId = ref<number | null>(null)
const chatRenameDraft = ref('')
const chatRenameSaving = ref(false)
const chatRenameError = ref('')

/** 窗口标题栏中放置对话工具按钮（摘要/搜索/工具/提示词/压缩/导出）的容器 id */
function chatHeaderTargetId(winId: string): string {
  return `goal-chat-header-${winId}`
}

function chatSessionKeyPrefix(): string {
  return `${chatWindowTargetId ?? ''}:`
}

function chatWindowKey(winId: string): string {
  return chatSessionKeyPrefix() + winId
}

/** 当前目标下各会话对应的窗口（默认会话在前）：注册过的会话窗口才渲染，关闭/最小化时面板卸载，恢复时重新挂载 */
const chatWindows = computed(() => {
  const out: { id: string; key: string; title: string; isDefault: boolean; session: CoordinatorSession }[] = []
  for (const s of chatSessions.value) {
    const id = chatWindowId(s)
    if (!windows.items[id]) continue
    out.push({
      id,
      key: `${id}:${s.id}:${goal.value?.id ?? ''}`,
      title: sessionWindowTitle(s),
      isDefault: isDefaultSession(s),
      session: s,
    })
  }
  out.sort((a, b) => (a.isDefault !== b.isDefault ? (a.isDefault ? -1 : 1) : a.session.id - b.session.id))
  return out
})

watch(chatRefreshTick, () => {
  const next: Record<string, number> = { ...chatRefreshSeqs.value }
  for (const id of chatOpenWindowIds.value) next[chatWindowKey(id)] = (next[chatWindowKey(id)] || 0) + 1
  chatRefreshSeqs.value = next
})

/** 当前目标下已打开且未最小化的窗口才渲染对话面板 */
function chatPanelKey(winId: string): boolean {
  const item = windows.items[winId]
  return Boolean(item && item.open && !item.minimized)
}

function chatRestoreSeq(winId: string): number {
  return chatRestoreSeqs.value[chatWindowKey(winId)] || 0
}

function chatRefreshSeq(winId: string): number {
  return chatRefreshSeqs.value[chatWindowKey(winId)] || 0
}

/** 面板模板 ref 回调：记录 / 清理面板实例引用 */
function setChatPanelRef(winId: string, el: any) {
  const key = chatWindowKey(winId)
  if (el) chatPanelRefs.set(key, el)
  else chatPanelRefs.delete(key)
}

/** 是否默认会话（主会话） */
function isDefaultSession(s: Pick<CoordinatorSession, 'is_default'>): boolean {
  return !!s.is_default
}

/** 会话在入口列表中的展示标题：默认会话「与协调者对话」或后端标题，其他为会话标题或「与协调者对话 · 会话 N」 */
function sessionDisplayTitle(s: CoordinatorSession): string {
  const title = String(s.title || '').trim()
  if (isDefaultSession(s)) return title || DEFAULT_CHAT_SESSION_TITLE
  if (title) return title
  const idx = chatSessions.value.findIndex((x) => x.id === s.id)
  return `${DEFAULT_CHAT_SESSION_TITLE} · 会话 ${idx >= 0 ? idx + 1 : s.id}`
}

/** 窗口标题：默认会话「与协调者对话」；其他会话为会话名（无标题时「与协调者对话 · 会话 N」） */
function sessionWindowTitle(s: CoordinatorSession): string {
  if (isDefaultSession(s)) return goalChatWindowTitle()
  const title = String(s.title || '').trim()
  if (title) return title
  const idx = chatSessions.value.findIndex((x) => x.id === s.id)
  return `${DEFAULT_CHAT_SESSION_TITLE} · 会话 ${idx >= 0 ? idx + 1 : s.id}`
}

/** 接口错误文案：优先取 ApiError / { detail } 里的可读说明 */
function chatSessionErrorText(e: any): string {
  if (e && typeof e === 'object') {
    const d = e.detail
    if (typeof d === 'string' && d.trim()) return d
    if (d && typeof d === 'object') {
      if (typeof d.message === 'string' && d.message.trim()) return d.message
      if (typeof d.detail === 'string' && d.detail.trim()) return d.detail
    }
  }
  return errText(e)
}

/** 会话列表刷新后同步已注册窗口的标题，并关闭服务端已删除会话对应的窗口 */
function reconcileChatWindows(list: CoordinatorSession[], previous: CoordinatorSession[]) {
  const gid = goal.value?.id
  for (const s of list) {
    const winId = chatWindowId(s)
    if (windows.items[winId]) windows.updateMeta(winId, { title: sessionWindowTitle(s), path: goalChatWindowPath() })
  }
  for (const s of previous) {
    if (s.is_default || list.some((x) => x.id === s.id)) continue
    const winId = chatWindowId(s)
    if (!windows.items[winId]) continue
    const key = chatWindowKey(winId)
    chatPanelRefs.get(key)?.resetChatState?.()
    chatPanelRefs.delete(key)
    windows.unregister(winId)
    if (chatGeneratingMap.value[key]) {
      const next = { ...chatGeneratingMap.value }
      delete next[key]
      chatGeneratingMap.value = next
    }
  }
  void gid
}

function sessionGenerating(s: Pick<CoordinatorSession, 'id' | 'is_default' | 'generating'>): boolean {
  const key = chatWindowKey(chatWindowId(s))
  if (chatGeneratingMap.value[key]) return true
  return !!s.generating || !!chatSessionsActive.value[String(s.id)]
}

function sessionMessageCount(s: CoordinatorSession): number {
  return Math.max(0, Number(s.message_count) || 0)
}

function sessionLastTime(s: CoordinatorSession): string {
  return fmtDateTime(s.last_message_at || '') || ''
}

function sessionPreview(s: CoordinatorSession): string {
  const text = String(s.last_message_preview || '').trim()
  return text.length > 80 ? text.slice(0, 80) + '…' : text
}

/** 注册（或更新）会话窗口：默认隐藏（进入页面不自动弹窗），由入口按钮 / 会话列表 / 新建会话显式打开；bounds 由 FloatingWindow 自己维护 */
function registerChatWindow(s: CoordinatorSession, open = true) {
  const gid = goal.value?.id
  if (!gid) return
  const winId = chatWindowId(s)
  windows.register(winId, {
    title: sessionWindowTitle(s),
    icon: CHAT_WINDOW_ICON,
    path: `/goals/${gid}`,
    width: CHAT_WINDOW_WIDTH,
    height: CHAT_WINDOW_HEIGHT,
  })
  windows.setOpen(winId, open)
}

/** 入口按钮 / 会话列表 / 顶栏图标：打开或从最小化恢复，并置于最前 */
function openChatWindow(session?: CoordinatorSession) {
  const target = session || chatSessions.value.find(isDefaultSession) || chatSessions.value[0]
  if (!target || !goal.value) return
  registerChatWindow(target, true)
  const winId = chatWindowId(target)
  const item = windows.items[winId]
  if (item?.minimized) windows.restore(winId)
  else if (item) windows.setOpen(winId, true)
  windows.bringToFront(winId)
}

/** 注销全部协调者对话窗口（切换目标 / 离开页面）：先让面板作废在飞请求，再从 store 注销 */
function unregisterGoalChatWindows() {
  for (const panel of chatPanelRefs.values()) panel.resetChatState?.()
  chatPanelRefs.clear()
  for (const id of Object.keys(windows.items)) {
    if (id === GOAL_CHAT_WINDOW_ID || id.startsWith(CHAT_WINDOW_PREFIX)) windows.unregister(id)
  }
  chatOpenWindowIds.value = []
  chatGeneratingMap.value = {}
  chatRestoreSeqs.value = {}
  chatRefreshSeqs.value = {}
}

/** 切换目标 / 离开页面：注销旧目标的窗口、清理会话状态 */
function teardownGoalChatWindows() {
  chatSessionsSeq += 1
  chatSessionsInFlightKey = ''
  stopChatSessionsPolling()
  unregisterGoalChatWindows()
  chatWindowTargetId = null
  chatSessions.value = []
  chatSessionsActive.value = {}
  chatSessionsLoaded.value = false
  chatSessionsError.value = ''
  chatSessionsLoading.value = false
  chatNewSessionBusy.value = false
  chatDeletingSessionIds.value = []
  chatRenamingSessionId.value = null
  chatRenameDraft.value = ''
  chatRenameSaving.value = false
  chatRenameError.value = ''
}

function stopChatSessionsPolling() {
  if (chatSessionsTimer !== undefined) {
    window.clearInterval(chatSessionsTimer)
    chatSessionsTimer = undefined
  }
}

function startChatSessionsPolling() {
  stopChatSessionsPolling()
  chatSessionsTimer = window.setInterval(() => {
    if (document.hidden) return
    void loadChatSessions({ silent: true })
  }, CHAT_SESSIONS_POLL_MS)
}

function fallbackDefaultSession(): CoordinatorSession {
  return {
    id: 0,
    title: DEFAULT_CHAT_SESSION_TITLE,
    is_default: true,
    created_at: '',
    updated_at: '',
    message_count: 0,
    last_message_at: null,
    last_message_preview: '',
    generating: false,
  }
}

/**
 * 拉取目标协调者会话列表：只更新会话列表数据（标题 / 生成中 / 最近消息），不触碰任何对话面板的消息。
 * force=true 用于首次加载、新建/改名/删除后的强制刷新（允许覆盖在飞请求）；silent=true 为周期刷新（已有请求在飞时跳过）。
 */
async function loadChatSessions(opts: { force?: boolean; silent?: boolean } = {}): Promise<CoordinatorSession[] | null> {
  const gid = goal.value?.id
  if (!gid) return null
  const key = `${gid}:${chatWindowTargetId ?? ''}`
  if (!opts.force && chatSessionsInFlightKey === key) return null
  const seq = ++chatSessionsSeq
  chatSessionsInFlightKey = key
  if (!opts.silent || !chatSessions.value.length) chatSessionsLoading.value = true
  try {
    const res = await api.get<CoordinatorSessionsResult>(`/goals/${gid}/coordinator/sessions`)
    if (seq !== chatSessionsSeq || goal.value?.id !== gid) return null
    const list = Array.isArray(res?.sessions) ? res.sessions.slice() : []
    if (!list.some(isDefaultSession)) {
      // 默认会话始终存在：旧响应未返回默认会话时补一个占位默认会话，保证入口与默认窗口可用
      list.unshift(fallbackDefaultSession())
    }
    const previous = chatSessions.value
    chatSessions.value = list
    chatSessionsActive.value = res?.active && typeof res.active === 'object' ? { ...res.active } : {}
    reconcileChatWindows(list, previous)
    chatSessionsLoaded.value = true
    chatSessionsError.value = ''
    return list
  } catch (e) {
    if (seq !== chatSessionsSeq || goal.value?.id !== gid) return null
    if (!opts.silent) chatSessionsError.value = errText(e)
    // 会话接口不可用（旧后端 / 网络错误）：仍保证默认会话可用，避免入口与默认窗口消失
    if (!chatSessions.value.length) chatSessions.value = [fallbackDefaultSession()]
    return null
  } finally {
    if (seq === chatSessionsSeq) {
      chatSessionsInFlightKey = ''
      chatSessionsLoading.value = false
    }
  }
}

/** 初始化当前目标的协调者会话：先 GET sessions，再注册默认会话窗口但保持隐藏（点击入口/会话才打开） */
async function setupGoalChatSessions(gid: number) {
  teardownGoalChatWindows()
  chatWindowTargetId = gid
  const list = await loadChatSessions({ force: true })
  if (goal.value?.id !== gid || chatWindowTargetId !== gid) return
  const all = list || chatSessions.value
  const def = all.find(isDefaultSession) || all[0]
  if (def) registerChatWindow(def, false)
  startChatSessionsPolling()
}

/** 新建会话：POST 创建（不传标题由服务端自动命名）后打开该会话窗口 */
async function createChatSession() {
  const gid = goal.value?.id
  if (!gid || chatNewSessionBusy.value) return
  chatNewSessionBusy.value = true
  try {
    const res = await api.post<{ session: CoordinatorSession }>(`/goals/${gid}/coordinator/sessions`, {})
    if (goal.value?.id !== gid) return
    const created = res?.session
    if (!created || !created.id) return
    const session: CoordinatorSession = { ...created, is_default: !!created.is_default }
    chatSessions.value = [...chatSessions.value.filter((s) => s.id !== session.id), session]
    registerChatWindow(session, true)
    windows.bringToFront(chatWindowId(session))
    chatSessionsLoaded.value = true
    void loadChatSessions({ force: true, silent: true })
  } catch (e) {
    ElMessage.error(chatSessionErrorText(e))
  } finally {
    if (goal.value?.id === gid) chatNewSessionBusy.value = false
  }
}

/** 进入改名编辑态（会话列表项上的「改名」按钮 / 双击 / 窗口标题栏按钮共用） */
function startRenameSession(s: CoordinatorSession) {
  chatRenamingSessionId.value = s.id
  chatRenameDraft.value = sessionDisplayTitle(s)
  chatRenameError.value = ''
  const el = typeof document !== 'undefined' ? document.querySelector('[data-testid="goal-chat-sessions"]') : null
  if (el && typeof (el as HTMLElement).scrollIntoView === 'function') {
    try {
      ;(el as HTMLElement).scrollIntoView({ block: 'nearest' })
    } catch {
      /* ignore */
    }
  }
}

function cancelRenameSession() {
  if (chatRenameSaving.value) return
  chatRenamingSessionId.value = null
  chatRenameDraft.value = ''
  chatRenameError.value = ''
}

/** 保存改名：PATCH 会话标题（1–120 字），成功后更新列表与已注册窗口的标题 */
async function saveRenameSession(s: CoordinatorSession) {
  const gid = goal.value?.id
  if (!gid || chatRenameSaving.value) return
  const text = String(chatRenameDraft.value || '').trim()
  if (!text) {
    chatRenameError.value = '会话标题不能为空'
    return
  }
  if (text.length > SESSION_TITLE_MAX) {
    chatRenameError.value = `会话标题不能超过 ${SESSION_TITLE_MAX} 字`
    return
  }
  chatRenameSaving.value = true
  chatRenameError.value = ''
  try {
    const res = await api.patch<{ session: CoordinatorSession }>(`/goals/${gid}/coordinator/sessions/${s.id}`, { title: text })
    if (goal.value?.id !== gid) return
    const updated: CoordinatorSession = res?.session ? { ...s, ...res.session, is_default: s.is_default } : { ...s, title: text }
    chatSessions.value = chatSessions.value.map((x) => (x.id === updated.id ? updated : x))
    const winId = chatWindowId(updated)
    if (windows.items[winId]) windows.updateMeta(winId, { title: sessionWindowTitle(updated) })
    chatRenamingSessionId.value = null
    chatRenameDraft.value = ''
    ElMessage.success('会话已重命名')
  } catch (e) {
    if (goal.value?.id === gid) chatRenameError.value = chatSessionErrorText(e)
  } finally {
    chatRenameSaving.value = false
  }
}

/** 删除会话：默认会话不提供删除入口；运行中 / 默认会话返回 409 时提示；成功后注销窗口并刷新列表 */
async function deleteChatSession(s: CoordinatorSession) {
  const gid = goal.value?.id
  if (!gid || isDefaultSession(s)) return
  if (chatDeletingSessionIds.value.includes(s.id)) return
  try {
    await ElMessageBox.confirm(`确定删除会话「${sessionDisplayTitle(s)}」？删除后不可恢复。`, '删除会话', {
      confirmButtonText: '删除',
      cancelButtonText: '取消',
      type: 'warning',
      confirmButtonClass: 'el-button--danger',
    })
  } catch {
    return
  }
  chatDeletingSessionIds.value = [...chatDeletingSessionIds.value, s.id]
  try {
    await api.del<{ ok: boolean }>(`/goals/${gid}/coordinator/sessions/${s.id}`)
    if (goal.value?.id !== gid) return
    const winId = chatWindowId(s)
    const key = chatWindowKey(winId)
    chatPanelRefs.get(key)?.resetChatState?.()
    chatPanelRefs.delete(key)
    const nextGen = { ...chatGeneratingMap.value }
    delete nextGen[key]
    chatGeneratingMap.value = nextGen
    windows.unregister(winId)
    chatSessions.value = chatSessions.value.filter((x) => x.id !== s.id)
    if (chatRenamingSessionId.value === s.id) cancelRenameSession()
    ElMessage.success('会话已删除')
    void loadChatSessions({ force: true, silent: true })
  } catch (e: any) {
    if (goal.value?.id === gid) {
      const msg = chatSessionErrorText(e)
      if (Number(e?.status) === 409) {
        ElMessage.warning(msg || '会话正在生成中或为默认会话，暂不能删除')
        // 同步列表中的生成中标记
        void loadChatSessions({ force: true, silent: true })
      } else {
        ElMessage.error(msg)
      }
    }
  } finally {
    chatDeletingSessionIds.value = chatDeletingSessionIds.value.filter((x) => x !== s.id)
  }
}

function onChatRefreshSubagents() {
  if (goal.value?.mine) void loadSubagentList(true)
}

function onChatQuestionOpen(winId: string) {
  const item = windows.items[winId]
  if (item && item.open && !item.minimized) windows.bringToFront(winId)
}

/** 用户在本会话有新动作（发送 / 排队）：尽早刷新会话列表里的预览与更新时间 */
function onChatActivity() {
  if (chatSessionsLoaded.value && !chatSessionsInFlightKey) void loadChatSessions({ silent: true })
}

function onChatGenerating(winId: string, gen: boolean) {
  const key = chatWindowKey(winId)
  if (gen) chatGeneratingMap.value = { ...chatGeneratingMap.value, [key]: true }
  else if (chatGeneratingMap.value[key]) {
    const next = { ...chatGeneratingMap.value }
    delete next[key]
    chatGeneratingMap.value = next
  }
}

/** 窗口打开/最小化状态变化 → 同步「已打开窗口」集合（会话列表选中态、按窗口刷新/恢复通知） */
watch(
  () => Object.values(windows.items).map((x) => `${x.id}:${x.open ? 1 : 0}:${x.minimized ? 1 : 0}`).join('|'),
  () => {
    const open: string[] = []
    for (const id of Object.keys(windows.items)) {
      if (id !== GOAL_CHAT_WINDOW_ID && !id.startsWith(CHAT_WINDOW_PREFIX)) continue
      const item = windows.items[id]
      if (item.open && !item.minimized) open.push(id)
    }
    const same = open.length === chatOpenWindowIds.value.length && open.every((id, i) => id === chatOpenWindowIds.value[i])
    if (!same) chatOpenWindowIds.value = open
  },
  { immediate: true },
)

// 顶栏最小化图标点击（restoreSeq 自增）：只通知当前目标里已展开窗口的对话面板
watch(
  () => windows.restoreSeq,
  () => {
    for (const id of chatOpenWindowIds.value) {
      const item = windows.items[id]
      if (!item || !item.open || item.minimized) continue
      // 顶栏图标可能属于别的目标页，只处理当前目标的窗口
      if (item.path && item.path !== goalChatWindowPath()) continue
      const key = chatWindowKey(id)
      chatRestoreSeqs.value = { ...chatRestoreSeqs.value, [key]: (chatRestoreSeqs.value[key] || 0) + 1 }
    }
  },
)

// 目标切换 / 目标名称变化：同步已注册窗口的标题与 path（不监听 bounds —— 拖拽/缩放不触发消息重新计算）
watch(
  () => [goal.value?.id, goal.value?.name] as const,
  () => {
    const g = goal.value
    if (!g) return
    for (const s of chatSessions.value) {
      const winId = chatWindowId(s)
      if (windows.items[winId]) windows.updateMeta(winId, { title: sessionWindowTitle(s), path: goalChatWindowPath() })
    }
  },
)

/** 默认会话窗口标题：恒为「与协调者对话」（缺省 session_id 即默认会话） */
function goalChatWindowTitle(): string {
  return DEFAULT_CHAT_SESSION_TITLE
}

function goalChatWindowPath(): string | undefined {
  const id = goal.value?.id
  return id ? `/goals/${id}` : undefined
}

/* ---------- 模型训练专家对话浮动窗口 ---------- */

const GOAL_DIRECTOR_WINDOW_ID = 'goal-director'

function goalDirectorWindowTitle(): string {
  const name = String(goal.value?.name || '').trim()
  return name ? `与模型训练专家对话 · ${name}` : '与模型训练专家对话'
}

function goalDirectorWindowPath(): string | undefined {
  const id = goal.value?.id
  return id ? `/goals/${id}` : undefined
}

/** 窗口仅在打开且未最小化时渲染；关闭/最小化会卸载面板，节省资源 */
const directorWindowVisible = computed(() => {
  const item = windows.items[GOAL_DIRECTOR_WINDOW_ID]
  return Boolean(item && item.open && !item.minimized)
})

/** 面板是否已挂载：顶栏恢复时若尚未挂载，重新挂载（挂载即拉取历史） */
const directorPanelMounted = ref(false)
const directorPanelKey = ref(0)
/** 首次注册时强制默认关闭；之后切换目标/刷新不再改变打开状态 */
let directorWindowInitialized = false

/** 注册（或更新）当前目标的专家窗口：默认关闭，点击入口才打开 */
function syncDirectorWindow() {
  if (!goal.value) return
  windows.register(GOAL_DIRECTOR_WINDOW_ID, {
    title: goalDirectorWindowTitle(),
    icon: '◈',
    path: goalDirectorWindowPath(),
    width: 820,
    height: 680,
  })
  if (!directorWindowInitialized) {
    windows.setOpen(GOAL_DIRECTOR_WINDOW_ID, false)
    directorWindowInitialized = true
  }
}

/** 入口按钮 / 页内导航：打开或从最小化恢复，并置于最前 */
function openDirectorWindow() {
  const item = windows.items[GOAL_DIRECTOR_WINDOW_ID]
  if (!item) return
  if (item.minimized) windows.restore(GOAL_DIRECTOR_WINDOW_ID)
  else windows.setOpen(GOAL_DIRECTOR_WINDOW_ID, true)
  windows.bringToFront(GOAL_DIRECTOR_WINDOW_ID)
}

function onDirectorPanelMounted() {
  directorPanelMounted.value = true
}

function onDirectorPanelUnmounted() {
  directorPanelMounted.value = false
}

// 顶栏最小化图标点击（restoreSeq 自增）：窗口展开后若面板尚未挂载则重新挂载
watch(
  () => windows.restoreSeq,
  () => {
    const item = windows.items[GOAL_DIRECTOR_WINDOW_ID]
    if (!item || !item.open || item.minimized) return
    // 顶栏图标可能属于别的目标页，只处理当前目标的窗口
    if (item.path && item.path !== goalDirectorWindowPath()) return
    if (directorPanelMounted.value) return
    directorPanelKey.value += 1
  },
)

// 标题随目标变化；刻意不监听 bounds —— 拖拽/缩放不触发消息重新计算
watch(
  () => [goal.value?.id, goal.value?.name] as const,
  (next, prev) => {
    if (!goal.value) return
    const targetChanged = Boolean(next[0] && prev && next[0] !== prev[0])
    windows.updateMeta(GOAL_DIRECTOR_WINDOW_ID, { title: goalDirectorWindowTitle(), path: goalDirectorWindowPath() })
    // 切换到另一个目标时默认收起，避免误以为窗口属于新目标
    if (targetChanged) windows.setOpen(GOAL_DIRECTOR_WINDOW_ID, false)
  },
)

function notifyStateChange(prev: string, next: string) {
  if (prev === next) return
  if (prev === '暂停中' && next === '已暂停') ElMessage.success('已暂停派发新实验（在途实验继续完成）')
  else if (prev === '恢复中' && next === '研究中') ElMessage.success('已恢复研究，协调者正在派发实验')
  else if (prev === '终止中' && next === '已终止') ElMessage.success('目标已终止，中断记录已保存')
}

async function loadGoal(initial = false) {
  const gid = Number(route.params.id)
  // 普通刷新/轮询：同一目标已有请求在飞时直接跳过（不排队），避免慢响应导致请求堆积；
  // initial（初始化/切换目标）允许强制刷新，由序号保证旧请求响应被丢弃。
  if (!initial && goalReqInFlightSeq && goalReqInFlightGid === gid) return
  const seq = ++goalReqSeq
  goalReqInFlightSeq = seq
  goalReqInFlightGid = gid
  // 与目标详情并行拉取假设账本；其失败独立处理（卡片内重试），不阻断目标详情
  void loadGoalHypotheses(initial)
  try {
    const res = await api.get<GoalDetail>(`/goals/${gid}`)
    if (seq !== goalReqSeq) return
    if (Number(route.params.id) !== gid) return
    const prevState = goal.value?.id === res.id ? goal.value.state : ''
    goal.value = res
    ui.lastGoalId = res.id
    error.value = ''
    if (!initial) notifyStateChange(prevState, res.state)
    if (initial) loading.value = false
  } catch (e) {
    if (seq !== goalReqSeq) return
    if (Number(route.params.id) !== gid) return
    error.value = errText(e)
    if (initial) loading.value = false
  } finally {
    if (goalReqInFlightSeq === seq) {
      goalReqInFlightSeq = 0
      goalReqInFlightGid = 0
    }
  }
}

async function loadGraph() {
  if (!goal.value) return
  const gid = goal.value.id
  // 同一目标的图谱请求已有在飞时直接跳过；切换目标后（gid 不同）允许立即发出新请求并丢弃旧响应
  if (graphReqInFlightSeq && graphReqInFlightGid === gid) return
  const seq = ++graphReqSeq
  graphReqInFlightSeq = seq
  graphReqInFlightGid = gid
  graphLoading.value = true
  try {
    const res = await api.get<GraphData>(`/goals/${gid}/graph?mode=${mode.value}`)
    if (seq !== graphReqSeq) return
    if (Number(route.params.id) === gid && goal.value?.id === gid) graph.value = res
  } catch (e) {
    if (seq !== graphReqSeq) return
    if (Number(route.params.id) === gid) ElMessage.error(errText(e))
  } finally {
    if (graphReqInFlightSeq === seq) {
      graphReqInFlightSeq = 0
      graphReqInFlightGid = 0
      graphLoading.value = false
    }
  }
}

async function loadExperience() {
  if (!goal.value) return
  try {
    experience.value = await api.get(`/goals/${goal.value.id}/experience`)
  } catch (e) {
    ElMessage.error(errText(e))
  }
}

async function init() {
  const rid = Number(route.params.id)
  if (goal.value && goal.value.id !== rid) goal.value = null
  loading.value = true
  graph.value = null
  selectedNode.value = null
  experience.value = null
  strategyOverview.value = null
  strategyError.value = ''
  strategyGenerating.value = false
  strategyElapsed.value = 0
  strategyPollInFlight = false
  strategyReqSeq += 1
  strategyReqInFlightKey = ''
  stopStrategyPolling()
  projectDetail.value = null
  projectBaseMetrics.value = null
  // 切换目标 / 重新初始化：注销旧目标的协调者会话窗口并清理在飞请求（随后由 setupGoalChatSessions 重建）
  teardownGoalChatWindows()
  auditEvents.value = []
  auditTotal.value = 0
  auditOffset.value = 0
  auditStatus.value = ''
  auditQuery.value = ''
  auditError.value = ''
  auditSeq += 1
  goalEventsView.value = 'timeline'
  auditLoaded = false
  agentOpen.value = false
  agentExp.value = null
  agentSerial.value = null
  tab.value = 'graph'
  mode.value = 'focus'
  resetSubagentListState()
  subagentOpen.value = false
  subagentId.value = null
  // 切换目标：清空旧目标的假设账本，避免串目标
  resetGoalHypothesesState()
  await loadGoal(true)
  if (goal.value) void setupGoalChatSessions(goal.value.id)
  if (goal.value) syncDirectorWindow()
  if (goal.value?.mine) {
    void loadSubagentList()
  }
  void loadStrategy()
  await loadGraph()
  void loadProjectMode()
  void loadCoordinatorTodos()
  if (ui.lastGoalId === null && goal.value) ui.lastGoalId = goal.value.id
}

async function switchTab(key: string) {
  tab.value = key as any
  if (key === 'experience' && !experience.value) await loadExperience()
}

async function runAction(action: 'pause' | 'resume' | 'terminate') {
  if (!goal.value) return
  busy.value = true
  error.value = ''
  try {
    const res = await api.post<GoalDetail>(`/goals/${goal.value.id}/${action}`, {})
    const prevState = goal.value.state
    goal.value = res
    notifyStateChange(prevState, res.state)
    await loadGraph()
    if (tab.value === 'experience') await loadExperience()
    if (res.state === '暂停中' || res.state === '恢复中' || res.state === '终止中') {
      ElMessage.info(res.state === '暂停中' ? '正在暂停派发…' : res.state === '恢复中' ? '正在恢复研究…' : '正在终止研究…')
    }
  } catch (e) {
    error.value = errText(e)
  } finally {
    busy.value = false
  }
}

async function startResearch() {
  if (!goal.value) return
  busy.value = true
  error.value = ''
  try {
    const res = await api.post<GoalDetail>(`/goals/${goal.value.id}/start`, {})
    goal.value = res
    await loadGraph()
    ElMessage.success('研究已开始，协调者正在派发实验')
  } catch (e) {
    const msg = errText(e)
    if (msg.includes('AGENT_NOT_CONFIGURED')) {
      ElMessage.warning('请先完成个人 Agent 配置，再点击开始研究')
      ui.openSettings('config')
    } else {
      error.value = msg
    }
  } finally {
    busy.value = false
  }
}

async function changeConcurrency(delta: number, device?: string) {
  if (!goal.value || busy.value) return
  busy.value = true
  try {
    const payload: { delta: number; device?: string } = { delta }
    if (device) payload.device = device
    goal.value = await api.patch<GoalDetail>(`/goals/${goal.value.id}/concurrency`, payload)
    await loadGraph()
  } catch (e) {
    error.value = errText(e)
  } finally {
    busy.value = false
  }
}

function stopStrategyPolling() {
  if (strategyTimer) {
    window.clearTimeout(strategyTimer)
    strategyTimer = undefined
  }
}

function scheduleStrategyPoll(delay = 1000) {
  stopStrategyPolling()
  strategyTimer = window.setTimeout(() => void pollStrategyStatus(), delay)
}

async function loadStrategy(force = false): Promise<ProjectStrategyOverview | null> {
  const pid = goal.value?.project_id
  const gid = goal.value ? Number(goal.value.id) : 0
  if (!pid || !gid) return null
  const key = `${pid}:${gid}`
  // 同一目标的战略已有在飞请求且非强制刷新时跳过，避免事件/切换造成并发堆叠
  if (!force && strategyReqInFlightKey === key) return null
  const seq = ++strategyReqSeq
  strategyReqInFlightKey = key
  try {
    const res = await api.get<ProjectStrategyOverview>(`/projects/${pid}/strategy?goal_id=${gid}`)
    if (seq !== strategyReqSeq) return null
    if (goal.value?.project_id !== pid || Number(goal.value?.id) !== gid) return null
    strategyOverview.value = res || null
    const job = res?.job
    if (job?.running && !strategyGenerating.value) {
      strategyGenerating.value = true
      strategyElapsed.value = job.elapsed_seconds || 0
      scheduleStrategyPoll(1000)
    }
    return res || null
  } catch {
    /* 加载战略失败不打断研究页主流程；生成相关错误由 strategyError 在区块内展示 */
    return null
  } finally {
    if (seq === strategyReqSeq) strategyReqInFlightKey = ''
  }
}

async function pollStrategyStatus() {
  if (!goal.value || strategyPollInFlight) return
  const pid = goal.value.project_id
  const gid = Number(goal.value.id)
  if (!pid || !gid) return
  stopStrategyPolling()
  strategyPollInFlight = true
  try {
    const st = await api.get<StrategyJobStatus>(`/projects/${pid}/strategy/status?goal_id=${gid}`)
    if (goal.value?.project_id !== pid || Number(goal.value?.id) !== gid) return
    strategyElapsed.value = st.elapsed_seconds ?? strategyElapsed.value
    if (st.running) {
      scheduleStrategyPoll(1000)
      return
    }
    strategyGenerating.value = false
    if (st.error) {
      strategyError.value = st.error
      ElMessage.error(st.error)
      await loadStrategy(true)
      return
    }
    await loadStrategy(true)
    const count = strategyGoal.value?.ideas?.length ?? 0
    ElMessage.success(count ? `研究战略已生成（本目标 ${count} 个候选方向）` : '研究战略已生成')
  } catch (e) {
    if (goal.value?.project_id !== pid || Number(goal.value?.id) !== gid) return
    strategyGenerating.value = false
    strategyError.value = errText(e)
  } finally {
    strategyPollInFlight = false
  }
}

function isStrategyConfigError(e: any): boolean {
  if (!e) return false
  if (Number(e.status) === 409) return true
  return errText(e).includes('AGENT_NOT_CONFIGURED')
}

async function runStrategy() {
  if (!goal.value || strategyGenerating.value) return
  const pid = goal.value.project_id
  const gid = Number(goal.value.id)
  if (!pid || !gid) return
  strategyGenerating.value = true
  strategyError.value = ''
  strategyElapsed.value = 0
  stopStrategyPolling()
  try {
    const st = await api.post<StrategyJobStatus>(`/projects/${pid}/strategy/generate`, { goal_id: gid })
    if (goal.value?.project_id !== pid || Number(goal.value?.id) !== gid) return
    if (st) {
      strategyElapsed.value = st.elapsed_seconds ?? 0
      if (st.error) {
        strategyGenerating.value = false
        strategyError.value = st.error
        ElMessage.error(st.error)
        return
      }
      if (st.running || st.already) {
        scheduleStrategyPoll(1000)
        return
      }
    }
    // 后端直接完成（finished）时立即刷新 overview 并提示
    strategyGenerating.value = false
    await loadStrategy(true)
    const count = strategyGoal.value?.ideas?.length ?? 0
    ElMessage.success(count ? `研究战略已生成（本目标 ${count} 个候选方向）` : '研究战略已生成')
  } catch (e) {
    if (goal.value?.project_id !== pid || Number(goal.value?.id) !== gid) return
    strategyGenerating.value = false
    const msg = errText(e)
    if (isStrategyConfigError(e)) {
      strategyError.value = msg
      const hint = msg.includes('AGENT_NOT_CONFIGURED') ? '请先完成个人 Agent 配置，再生成研究战略' : msg || '请先完成模型配置，再生成研究战略'
      ElMessage.warning(hint)
      if (msg.includes('AGENT_NOT_CONFIGURED')) ui.openSettings('config')
    } else {
      strategyError.value = msg
      ElMessage.error(msg)
    }
  }
}

async function resumeHeld() {
  if (!goal.value) return
  busy.value = true
  error.value = ''
  try {
    const res = await api.post<GoalDetail>(`/goals/${goal.value.id}/interventions`, { action: 'resume' })
    const prevState = goal.value.state
    goal.value = res
    notifyStateChange(prevState, res.state)
    await loadGraph()
    if (tab.value === 'experience') await loadExperience()
    if (res.state === '恢复中') ElMessage.info('正在按最新数据与指导恢复派发…')
  } catch (e) {
    error.value = errText(e)
  } finally {
    busy.value = false
  }
}

async function editProject() {
  if (!goal.value) return
  try {
    const d = await api.post(`/projects/${goal.value.project_id}/modify-drafts`, {})
    await router.push(`/chat/${d.id}`)
  } catch (e) {
    ElMessage.error(errText(e))
  }
}

async function onFreezeSlot(slot: number) {
  if (!goal.value) return
  const gid = goal.value.id
  freezingSlot.value = slot
  try {
    const res = await api.post<GoalDetail>(`/goals/${gid}/slots/${slot}/freeze`, { reason: '界面手动冻结' })
    if (goal.value?.id !== gid) return
    goal.value = res
    ElMessage.success(`已冻结槽位 ${slot}，不再自动派发`)
  } catch (e) {
    ElMessage.error(errText(e))
  } finally {
    freezingSlot.value = null
  }
}

async function onUnfreezeSlot(slot: number) {
  if (!goal.value) return
  const gid = goal.value.id
  unfreezingSlot.value = slot
  try {
    const res = await api.post<GoalDetail>(`/goals/${gid}/slots/${slot}/unfreeze`, {})
    if (goal.value?.id !== gid) return
    goal.value = res
    ElMessage.success(`已解冻槽位 ${slot}`)
  } catch (e) {
    ElMessage.error(errText(e))
  } finally {
    unfreezingSlot.value = null
  }
}

function onInterventionDone(res: GoalDetail) {
  goal.value = res
  loadGraph()
  if (tab.value === 'experience') loadExperience()
}

function onDatasetSaved() {
  loadGoal()
}

function onRevised(newGoal: GoalDetail) {
  ElMessage.success('已创建修订目标，原目标保留历史记录')
  router.push(`/goals/${newGoal.id}`)
}

/** 编辑目标保存成功：用 PATCH 返回的目标详情替换当前目标，页面立即反映新名称与目标值 */
function onGoalSaved(updated: GoalDetail) {
  goal.value = updated
  ElMessage.success('目标已更新')
}

function onSelect(n: GraphNode) {
  selectedNode.value = n
  if (n.type === 'base') {
    baselineOpen.value = true
    return
  }
  if (n.exp_id) openReport(n.exp_id)
}

function openReport(expId: number | null | undefined) {
  if (!expId) return
  reportExp.value = expId
  reportOpen.value = true
}

function openAgentTrace(expId: number | null | undefined, serial?: number | null) {
  if (!expId) return
  agentExp.value = expId
  agentSerial.value = serial ?? null
  agentOpen.value = true
}

function openReview(expId: number) {
  reviewExp.value = expId
  reviewOpen.value = true
}

async function onRedispatch() {
  await loadGoal()
  await loadGraph()
}

function onEvent(ev: Event) {
  const detail = (ev as CustomEvent).detail
  if (!goal.value) return
  if (detail?.type === 'project.strategy' && detail?.project_id === goal.value.project_id) {
    // 仅刷新当前目标的战略；未携带 goal_id 的事件也视为相关
    const evGid = detail?.goal_id
    if (evGid !== undefined && evGid !== null && Number(evGid) !== Number(goal.value.id)) return
    void loadStrategy(true)
    return
  }
  if (detail?.goal_id !== goal.value.id) return
  if (detail?.type === 'goal.error') {
    const msg = detail.detail || '操作失败'
    error.value = msg
    ElMessage.error(msg)
    loadGoal()
    return
  }
  loadGoal()
  loadGraph()
  if (detail?.type === 'goal.chat') chatRefreshTick.value += 1
  if (detail?.type === 'goal.plan' || detail?.type === 'goal.chat') void loadCoordinatorTodos()
}

onMounted(() => {
  init()
  timer = window.setInterval(() => {
    if (!document.hidden && !reportOpen.value && !agentOpen.value && !subagentOpen.value && !reviewOpen.value && !reviseOpen.value && !datasetOpen.value && !editOpen.value && !guideOpen.value) {
      loadGoal()
      loadGraph()
    }
  }, 2200)
  window.addEventListener('orbit:event', onEvent)
})

watch(
  () => route.params.id,
  () => init(),
)
watch(
  () => auth.user?.id,
  () => {
    if (auth.user) init()
  },
)

watch(
  () => subagentOpen.value,
  (open, prev) => {
    // 子 Agent 弹窗关闭后刷新一次列表（可能刚停止/完成）
    if (prev && !open && goal.value?.mine) void loadSubagentList(true)
  },
)

onBeforeUnmount(() => {
  subagentListUnmounted = true
  stopSubagentListTimer()
  subagentListSeq += 1
  hypothesisReqSeq += 1
  hypothesisReqInFlightGid = 0
  stopStrategyPolling()
  if (timer) window.clearInterval(timer)
  window.removeEventListener('orbit:event', onEvent)
  teardownGoalChatWindows()
  windows.unregister(GOAL_DIRECTOR_WINDOW_ID)
})
async function confirmTerminate() {
  try {
    await ElMessageBox.confirm('终止后不再派发新实验，进行中的实验会停止。确定终止？', '终止研究', {
      type: 'warning',
      confirmButtonText: '终止',
      cancelButtonText: '取消',
      confirmButtonClass: 'el-button--danger',
    })
  } catch {
    return
  }
  await runAction('terminate')
}
</script>

<style scoped>
.goal-chat-entry-actions { display: flex; flex-wrap: wrap; align-items: center; gap: 6px; }
.goal-session-list { display: flex; flex-direction: column; gap: 6px; margin-bottom: 12px; }
.goal-session-item { display: flex; align-items: center; gap: 8px; padding: 6px 8px 6px 10px; border: 1px solid #e2e9f4; border-radius: 10px; background: #fbfdff; }
.goal-session-item.active { border-color: #c9dcff; background: #f4f8ff; }
.goal-session-main { flex: 1 1 auto; min-width: 0; display: flex; flex-direction: column; gap: 2px; padding: 2px 4px; border: 0; background: transparent; text-align: left; cursor: pointer; font: inherit; color: #33475f; }
.goal-session-head { display: flex; flex-wrap: wrap; align-items: center; gap: 6px; min-width: 0; }
.goal-session-title { color: #1c2f4a; font-size: 13px; font-weight: 600; overflow-wrap: anywhere; }
.goal-session-tag { display: inline-flex; align-items: center; padding: 0 7px; border-radius: 999px; border: 1px solid #d9e2ee; background: #eef2f8; color: #52657d; font-size: 11px; line-height: 1.7; white-space: nowrap; }
.goal-session-generating { border-color: #c9dcff; background: #e3edff; color: #2455cc; }
.goal-session-meta { display: flex; flex-wrap: wrap; align-items: center; gap: 2px 10px; }
.goal-session-preview { font-size: 12px; color: #6b7c93; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; max-width: 100%; }
.goal-session-actions { flex: 0 0 auto; display: flex; align-items: center; gap: 4px; }
.goal-session-rename { flex: 1 1 auto; min-width: 0; display: flex; flex-wrap: wrap; align-items: center; gap: 6px; }
.goal-session-rename-input { flex: 1 1 160px; min-width: 0; padding: 4px 9px; border: 1px solid #d9e2ee; border-radius: 8px; font: inherit; font-size: 13px; }
.goal-session-rename-error { margin: 0; flex-basis: 100%; }
.goal-chat-header-slot { display: contents; }
.goal-chat-entry { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 8px 16px; margin-bottom: 12px; padding: 11px 14px; border: 1px solid #e2e9f4; border-radius: 12px; background: #fbfdff; }
.goal-chat-entry-text { display: flex; flex-direction: column; gap: 2px; min-width: 0; }
.goal-chat-entry-text b { color: #1c2f4a; }
@media (max-width: 767px) { .goal-chat-entry { align-items: flex-start; } }
.chat-header-actions { display: flex; align-items: center; gap: 4px; flex: 0 1 auto; min-width: 0; max-width: 62vw; overflow-x: auto; padding-bottom: 1px; scrollbar-width: thin; }
.chat-header-actions::-webkit-scrollbar { height: 4px; }
.chat-header-btn { flex: 0 0 auto; white-space: nowrap; padding: 1px 6px; font-size: 11.5px; line-height: 1.6; }
.chat-header-danger { color: #b0322c; }
.workbench {
  display: block;
}
.workbench > div { min-width: 0; overflow-wrap: anywhere; }
.research-content { overflow-x: auto; }
.graph-toolbar select { min-width: 0; max-width: 100%; }
/* 训练图谱：左侧限宽图谱 + 右侧条件信息栏 */
.graph-layout {
  display: flex;
  flex-wrap: wrap;
  gap: 14px;
  align-items: flex-start;
}
.graph-main {
  flex: 0 0 auto;
  width: 100%;
  max-width: 1000px;
  min-width: 0;
}
.graph-side {
  flex: 1 1 320px;
  min-width: 280px;
  max-width: 520px;
  display: flex;
  flex-direction: column;
  gap: 10px;
}
.graph-side .cond-overview { margin: 0; }
.graph-side .cond-overview-head {
  justify-content: space-between;
  align-items: baseline;
  flex-wrap: wrap;
  gap: 2px 10px;
}
.graph-side .cond-overview-list {
  flex-direction: column;
  gap: 4px;
}
.graph-side .cond-chip {
  display: flex;
  width: 100%;
  flex-wrap: wrap;
  align-items: baseline;
  gap: 2px 8px;
  padding: 5px 9px;
  font-size: 11.5px;
}
.graph-side .cond-chip b { flex: 1 1 auto; min-width: 0; }
.graph-side .cond-chip .cond-state { margin-left: auto; }
.graph-side .graph-side-live {
  flex-direction: column;
  margin: 0;
}
.graph-side .graph-side-live .chip { width: 100%; }
@media (max-width: 1100px) {
  .graph-layout { flex-direction: column; align-items: stretch; }
  .graph-side {
    flex: 1 1 auto;
    width: 100%;
    max-width: 100%;
    min-width: 0;
  }
}
/* 页内导航 */
.goal-nav {
  position: sticky;
  /* 贴在顶栏下方，避免置顶时盖住顶栏与通知；顶栏高度由 App.vue 写入 --topbar-h */
  top: var(--topbar-h, 56px);
  z-index: 14;
  display: flex;
  gap: 6px;
  flex-wrap: wrap;
  margin: 10px 0 2px;
  padding: 7px 2px;
  background: rgba(247, 249, 253, .94);
  backdrop-filter: blur(6px);
  border-bottom: 1px solid #e6edf7;
}
.goal-nav button {
  border: 1px solid #dfe8f4;
  background: #fff;
  color: #42546c;
  border-radius: 999px;
  padding: 3px 11px;
  font-size: 12.5px;
  cursor: pointer;
  transition: border-color .15s, color .15s, background .15s;
}
.goal-nav button:hover { border-color: #b9d2f5; color: #1d4f9e; background: #f6faff; }
.goal-events-views { display: flex; gap: 6px; margin-top: 8px; }
.goal-events-view.on { background: #e8f1ff; border-color: #bcd6ff; color: #1d4f9e; font-weight: 600; }
/* 锚点跳转时给顶栏与页内导航留出空间 */
#goal-overview, #goal-workbench, #goal-events, #goal-audit, #goal-slots {
  scroll-margin-top: calc(var(--topbar-h, 56px) + 52px);
}
.goal-strategy-panel .strategy-board { margin-top: 10px; }
.goal-events-panel ol { max-height: 320px; overflow: auto; padding-left: 20px; color: #395576; margin: 6px 0 0; }
.goal-ask-timeout-panel .ask-timeout-preview summary { cursor: pointer; color: #32588c; font-size: 12.5px; }
.goal-ask-timeout-panel .ask-timeout-preview pre { margin: 6px 0 0; padding: 8px 10px; background: #f7faff; border: 1px solid #e2e9f4; border-radius: 8px; white-space: pre-wrap; word-break: break-word; font-size: 12px; line-height: 1.6; max-height: 260px; overflow: auto; }
.goal-audit-panel .audit-nowrap { white-space: nowrap; }
.goal-audit-panel .audit-summary { min-width: 220px; }
.goal-audit-panel .audit-detail { margin-top: 4px; }
.goal-audit-panel .audit-detail summary { cursor: pointer; color: #32588c; font-size: 12px; }
.goal-audit-panel .audit-detail pre { margin: 4px 0 0; max-height: 180px; overflow: auto; white-space: pre-wrap; font-size: 11.5px; background: #f7faff; border: 1px solid #e2e9f4; border-radius: 8px; padding: 8px; }
.goal-audit-panel button.on { background: #e8f1ff; border-color: #bcd6ff; color: #1d4f9e; font-weight: 600; }
.goal-events-panel .event-group ul { max-height: none; overflow: visible; }
.director-entry b { font-size: 14px; }
[id^="goal-"] { scroll-margin-top: 70px; }

/* 方向指导折叠与编辑 */
.goal-guide-edit { flex: 0 0 auto; }
.goal-plan-panel { margin-top: 10px; }
.goal-plan-summary { margin: 8px 0 6px; color: #2c4a70; white-space: pre-wrap; }
.goal-plan-ideas > summary { cursor: pointer; color: #32588c; font-size: 12.5px; }
.goal-plan-ideas ul, .goal-plan-next ol { margin: 6px 0 0; padding-left: 20px; color: #395576; }
.goal-plan-ideas li, .goal-plan-next li { margin: 3px 0; }
.goal-plan-next { margin-top: 8px; }

.goal-guide { display: block; padding: 9px 13px; }
.goal-guide-hint { margin: 5px 0 7px; font-size: 12px; color: #6b7c93; line-height: 1.55; }
.goal-guide > summary {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
  cursor: pointer;
  list-style: none;
}
.goal-guide > summary::-webkit-details-marker { display: none; }
.goal-guide-preview {
  flex: 1 1 auto;
  min-width: 0;
  color: #8a6a2a;
  font-size: 12.5px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.goal-guide-more { flex: 0 0 auto; color: #a37a2c; font-size: 12px; }
.goal-guide .when-open { display: none; }
.goal-guide[open] .when-closed { display: none; }
.goal-guide[open] .when-open { display: inline; }
.goal-guide[open] .goal-guide-preview { display: none; }
.goal-guide[open] > summary { margin-bottom: 6px; }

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
.event-group ul { list-style: none; margin: 4px 0 0; padding: 0 0 0 8px; border-left: 2px solid #e8eef8; }
.event-group li { padding: 2px 0; }

.events { margin-top: 14px; font-size: 13px; }
.events summary { cursor: pointer; font-weight: 600; }
.events ol { max-height: 190px; overflow: auto; padding-left: 20px; color: #395576; margin: 6px 0 0; }
.events li { padding: 4px 0; white-space: pre-wrap; }
.conversation:not(.chat-expanded) .events { flex: none; }
.conversation:not(.chat-expanded) .events[open] > ol,
.conversation:not(.chat-expanded) .events[open] > small {
  max-height: 220px;
  overflow: auto;
}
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
@media (max-width: 1080px) {
  .conversation:not(.chat-expanded) .events[open] > ol,
  .conversation:not(.chat-expanded) .events[open] > small { max-height: 50vh; }
}
.goal-edit-icon {
  margin-left: 6px;
  padding: 2px 4px;
  border: none;
  background: transparent;
  color: #9aa7b8;
  line-height: 0;
  border-radius: 4px;
  vertical-align: middle;
  cursor: pointer;
}
.goal-edit-icon:hover {
  color: #2455cc;
  background: #eef4ff;
}

.cond-overview {
  margin: 6px 0 8px;
  padding: 8px 10px;
  border: 1px solid #d9e5f4;
  background: #fafcff;
  border-radius: 10px;
}
.cond-overview-list {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  margin-top: 6px;
}
.cond-chip {
  display: inline-flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px;
  font-size: 12px;
  padding: 4px 9px;
  border-radius: 9px;
  border: 1px solid #d9e5f4;
  background: #fff;
  max-width: 100%;
}
.cond-chip b {
  font-weight: 600;
  color: #1c2b44;
}
.cond-chip .cond-actual {
  color: #42546c;
}
.cond-chip-ok {
  border-color: #bfe8d8;
  background: #f0fbf6;
}
.cond-chip-fail {
  border-color: #f3c9c4;
  background: #fff4f3;
}
.cond-chip-missing {
  border-color: #dde5ef;
  background: #f6f8fb;
  color: #7a8aa0;
}
/* 目标详情页顶部区块：比图谱侧栏需要更大留白、全宽展示，chips 允许换行不产生横向溢出 */
.goal-cond-overview {
  margin: 10px 0 12px;
  padding: 10px 12px;
  min-width: 0;
  max-width: 100%;
}
.goal-cond-overview .cond-overview-head {
  justify-content: space-between;
  align-items: baseline;
  flex-wrap: wrap;
  gap: 2px 10px;
}
.goal-cond-overview .cond-overview-head small {
  min-width: 0;
  overflow-wrap: anywhere;
}
.goal-cond-overview .cond-overview-list {
  gap: 8px;
}
.goal-cond-overview .cond-chip {
  max-width: 100%;
  overflow-wrap: anywhere;
}
@media (max-width: 720px) {
  .goal-cond-overview .cond-chip {
    width: 100%;
  }
}
.cond-state {
  font-weight: 700;
}
.cond-ok {
  color: #0b7a58;
}
.cond-fail {
  color: #b0322c;
}
.cond-missing {
  color: #7a8aa0;
}
.cond-detail-panel {
  margin-top: 12px;
  padding: 12px 14px;
  border: 1px solid #e0e7f1;
  border-radius: 12px;
  background: #fff;
  box-sizing: border-box;
  width: 100%;
  min-width: 1000px;
}
/* 窄屏兜底（与 .graph-layout 的 1100px 断点对齐）：取消 1000px 最小宽度，避免横向滚动条 */
@media (max-width: 1100px) {
  .cond-detail-panel {
    min-width: 0;
  }
}
/* 目标条件核对表 / 已选节点条件核对表：铺满宽度并换行，不出现横向滚动条 */
.cond-table-wrap {
  width: 100%;
  min-width: 0;
  overflow-x: visible;
}
.cond-table {
  width: 100%;
  max-width: 100%;
  table-layout: fixed;
  white-space: normal;
  font-size: 12.5px;
}
.cond-table th,
.cond-table td {
  padding: 7px 8px;
  white-space: normal;
  word-break: break-word;
  overflow-wrap: anywhere;
  vertical-align: top;
}
.goal-danger-actions {
  margin-top: 0;
}
@media (max-width: 480px) {
  .cond-table th,
  .cond-table td {
    padding: 6px 6px;
    font-size: 12px;
  }
}
.chip-actions {
  margin-top: 4px;
}

/* 协调者对话：消息操作（查看 LLM 请求 / 编辑重发） */
.msg-actions {
  display: flex;
  align-items: center;
  gap: 4px;
  margin-top: 3px;
  min-height: 20px;
}
.msg.me .msg-actions {
  justify-content: flex-end;
}
.msg-action-btn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 3px;
  padding: 1px 5px;
  border: none;
  border-radius: 6px;
  background: transparent;
  color: #9aa7b8;
  font-size: 12px;
  line-height: 1.6;
  cursor: pointer;
  transition: color .15s, background .15s;
}
.msg-action-btn:hover:not(:disabled) {
  color: #2455cc;
  background: #eef4ff;
}
.msg-action-btn:disabled {
  opacity: .5;
  cursor: default;
}
.streaming-llm-info {
  margin-inline-start: 8px;
  font-size: 11.5px;
  color: #32588c;
  background: #f3f7ff;
}
.msg-edit {
  display: flex;
  flex-direction: column;
  gap: 6px;
  max-width: 100%;
}
.msg-edit-input {
  width: 100%;
  min-height: 64px;
  resize: vertical;
  padding: 6px 9px;
  border: 1px solid #b9cdf0;
  border-radius: 9px;
  font: inherit;
  font-size: 13px;
  line-height: 1.55;
  color: #1c2f4a;
  background: #fff;
  box-sizing: border-box;
}
.msg-edit-input:focus {
  outline: none;
  border-color: #8fb0e6;
  box-shadow: 0 0 0 2px rgba(61, 107, 234, 0.12);
}
.msg-edit-error {
  margin: 0;
  white-space: pre-wrap;
  overflow-wrap: anywhere;
}
.msg-edit-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  justify-content: flex-end;
}
</style>

<style scoped>
/* 协调者待办面板：opencode 风格 [✓]/[•]/[ ] 行式清单 */
.goal-todo-summary {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 8px;
  cursor: pointer;
  list-style: none;
}
.goal-todo-summary::-webkit-details-marker { display: none; }
.goal-todo-list {
  list-style: none;
  margin: 8px 0 0;
  padding: 0;
  display: flex;
  flex-direction: column;
  gap: 6px;
}
.goal-todo-item {
  display: flex;
  align-items: baseline;
  gap: 6px;
  font-size: 13px;
  line-height: 1.55;
  min-width: 0;
}
.goal-todo-mark { flex: none; font-family: ui-monospace, SFMono-Regular, Menlo, monospace; }
.goal-todo-item.is-pending .goal-todo-mark,
.goal-todo-item.is-pending .goal-todo-content { color: #33475f; }
.goal-todo-item.is-done .goal-todo-mark { color: #0b7a58; }
.goal-todo-item.is-done .goal-todo-content { color: #8a97a8; text-decoration: line-through; }
.goal-todo-item.is-cancelled .goal-todo-mark { color: #d89a96; }
.goal-todo-item.is-cancelled .goal-todo-content { color: #8a97a8; }
.goal-todo-content { min-width: 0; overflow-wrap: anywhere; flex: 1 1 auto; }
.goal-todo-time { flex: none; margin-inline-start: auto; font-size: 11.5px; }

/* 假设账本面板：与待办面板一致的浅色卡片；条目默认折叠已结论项 */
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
  border-radius: 8px;
  background: #fbfdff;
  padding: 7px 10px;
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

<style scoped>
.icon-btn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 24px;
  height: 24px;
  padding: 0;
  border: 1px solid #dce5ef;
  border-radius: 6px;
  background: #fff;
  color: #9aa7b8;
  line-height: 0;
  cursor: pointer;
}
.icon-btn:hover:not(:disabled) {
  border-color: #b9cdf0;
  background: #f7faff;
  color: #2455cc;
}
.icon-btn:disabled { opacity: .5; cursor: default; }
.zoom-group { display: inline-flex; align-items: center; gap: 4px; }
</style>

<style scoped>
.guide-md-body {
  margin-top: 4px;
  font-size: 13px;
  line-height: 1.65;
}
.guide-md-body :deep(p) {
  margin: 3px 0;
}
.guide-md-body :deep(ul),
.guide-md-body :deep(ol) {
  padding-left: 20px;
  margin: 3px 0;
}
.guide-md-body :deep(code) {
  background: #eef2f8;
  border-radius: 4px;
  padding: 1px 4px;
}
.guide-md-body :deep(blockquote) {
  margin: 4px 0;
  padding: 2px 10px;
  border-left: 3px solid #cdddf6;
  color: #51627c;
}
</style>

