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
          <span class="muted" data-testid="concurrency-label">{{ concurrencyWord }}</span>
          <span class="stepper" role="group" :aria-label="concurrencyWord + '控制'">
            <button class="icon-btn" data-testid="concurrency-minus" :disabled="busy || goal.n <= 1" :title="concurrencyDecreaseTitle" :aria-label="concurrencyDecreaseTitle" @click="changeConcurrency(-1)">
              <svg viewBox="0 0 16 16" width="13" height="13" aria-hidden="true"><path fill="currentColor" d="M3 7.25h10v1.5H3z" /></svg>
            </button>
            <b data-testid="concurrency-value">{{ goal.n }}</b>
            <el-dropdown
              v-if="useGpuPicker"
              trigger="click"
              :disabled="busy"
              @command="onPickSlot"
            >
              <button class="icon-btn" data-testid="concurrency-plus" :disabled="busy" :title="concurrencyIncreaseTitle" :aria-label="concurrencyIncreaseTitle">
                <svg viewBox="0 0 16 16" width="13" height="13" aria-hidden="true"><path fill="currentColor" d="M7.25 3h1.5v4.25H13v1.5H8.75V13h-1.5V8.75H3v-1.5h4.25z" /></svg>
              </button>
              <template #dropdown>
                <el-dropdown-menu data-testid="concurrency-gpu-menu">
                  <el-dropdown-item
                    v-for="opt in slotOptions"
                    :key="opt.device"
                    :command="opt.device"
                    :data-testid="slotOptionTestId(opt)"
                  >
                    <span class="slot-choice-label">{{ opt.label }}</span>
                    <span class="slot-choice-count">当前 {{ opt.slots }} 槽</span>
                  </el-dropdown-item>
                </el-dropdown-menu>
              </template>
            </el-dropdown>
            <button v-else class="icon-btn" data-testid="concurrency-plus" :disabled="busy" :title="concurrencyIncreaseTitle" :aria-label="concurrencyIncreaseTitle" @click="changeConcurrency(1)">
              <svg viewBox="0 0 16 16" width="13" height="13" aria-hidden="true"><path fill="currentColor" d="M7.25 3h1.5v4.25H13v1.5H8.75V13h-1.5V8.75H3v-1.5h4.25z" /></svg>
            </button>
          </span>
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
      <div class="guide-md-body" data-testid="goal-guide-body" v-html="renderMarkdown(goal.guide)" />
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

    <section id="goal-workbench" class="panel workbench" data-testid="goal-workbench">
      <div class="goal-chat-entry" data-testid="goal-chat-entry">
        <div class="goal-chat-entry-text">
          <b>◉ 与协调者对话</b>
          <small class="muted">在浮动窗口中询问进展、反馈实验结果或调整下一步方向；窗口可拖动、缩放，最小化后从顶栏恢复。</small>
        </div>
        <button type="button" class="small primary" data-testid="goal-chat-open-window" @click="openChatWindow">与协调者对话</button>
      </div>
      <FloatingWindow
        id="goal-coordinator"
        title="与协调者对话"
        icon="◉"
        :min-width="520"
        :min-height="420"
      >
        <template #header-actions>
          <div class="chat-header-actions">
            <button
              type="button"
              class="small chat-header-btn"
              data-testid="goal-chat-summary-btn"
              :aria-expanded="chatSummaryOpen"
              :title="chatSummaryOpen ? '收起当前滚动摘要' : '查看当前滚动压缩摘要'"
              @click="toggleChatSummary"
            >{{ chatSummaryOpen ? '收起摘要' : '查看摘要' }}</button>
            <button
              type="button"
              class="small chat-header-btn"
              data-testid="goal-chat-search-toggle"
              :aria-expanded="chatSearchOpen"
              :title="chatSearchOpen ? '收起对话搜索' : '搜索对话内容'"
              @click="toggleChatPanel('search')"
            >搜索</button>
            <button
              type="button"
              class="small chat-header-btn"
              data-testid="goal-chat-tools-toggle"
              :aria-expanded="chatToolsOpen"
              :disabled="!chatTools.length"
              :title="chatTools.length ? (chatToolsOpen ? '收起工具清单' : '查看可用工具清单') : '暂无可用工具'"
              @click="toggleChatPanel('tools')"
            >工具</button>
            <button
              type="button"
              class="small chat-header-btn"
              data-testid="goal-chat-prompt-toggle"
              :aria-expanded="chatPromptOpen"
              :disabled="!chatPrompt.trim()"
              :title="chatPrompt.trim() ? (chatPromptOpen ? '收起系统提示词' : '查看系统提示词') : '暂无系统提示词'"
              @click="toggleChatPanel('prompt')"
            >提示词</button>
            <button
              type="button"
              class="small chat-header-btn"
              data-testid="goal-chat-compression-toggle"
              :aria-expanded="chatCompressionOpen"
              :disabled="!chatCompression && !chatContext"
              :title="!chatCompression && !chatContext ? '暂无压缩信息' : (chatCompressionOpen ? '收起压缩情况' : '查看压缩情况')"
              @click="toggleChatPanel('compression')"
            >压缩</button>
            <button
              type="button"
              class="small chat-header-btn"
              data-testid="goal-chat-export"
              :disabled="!canExportChat"
              :title="chatExportTitle"
              @click="exportChat"
            >{{ chatExporting ? '导出中…' : '导出对话' }}</button>
          </div>
        </template>
        <div id="goal-conversation" class="conversation" data-testid="goal-chat-tab">
          <div
            v-if="chatSummaryOpen"
            class="chat-summary-panel"
            data-testid="goal-chat-summary-panel"
            style="margin-top: 8px; border: 1px solid #e2e9f4; border-radius: 10px; padding: 8px 10px; background: #f8fafd"
          >
            <div v-if="chatSummaryLoading" class="muted" data-testid="goal-chat-summary-loading">加载摘要中…</div>
            <div v-else-if="chatSummaryError" class="failure-box" role="alert" data-testid="goal-chat-summary-error">
              <span>摘要加载失败：{{ chatSummaryError }}</span>
              <button class="small" type="button" data-testid="goal-chat-summary-retry" :disabled="chatSummaryLoading" @click="retryChatSummary">重试</button>
            </div>
            <template v-else-if="chatSummary">
              <div v-if="!chatSummary.has_summary" class="muted" data-testid="goal-chat-summary-empty">暂无压缩摘要（对话尚未压缩）</div>
              <template v-else>
                <pre
                  class="chat-summary-text"
                  data-testid="goal-chat-summary-text"
                  style="margin: 0 0 6px; white-space: pre-wrap; word-break: break-word; max-height: 260px; overflow: auto"
                >{{ chatSummary.summary }}</pre>
                <small class="muted chat-summary-meta" data-testid="goal-chat-summary-meta">{{ chatSummaryMeta }}</small>
              </template>
            </template>
          </div>
          <div v-if="chatMessages.length && chatSearchOpen" class="chat-search" data-testid="goal-chat-search">
            <div class="chat-search-bar">
              <input
                v-model="chatSearchInput"
                class="chat-search-input"
                type="text"
                data-testid="goal-chat-search-input"
                placeholder="搜索对话内容"
                aria-label="搜索对话内容"
                @keydown.enter.prevent="applyChatSearch(true)"
              />
              <span v-if="chatSearchQuery" class="chat-search-count" data-testid="goal-chat-search-count">{{ chatSearchCountText }}</span>
              <button v-if="chatSearchQuery" type="button" class="small" data-testid="goal-chat-search-prev" :disabled="!chatSearchMatches.length" @click="stepChatSearch(-1)">↑ 上一条</button>
              <button v-if="chatSearchQuery" type="button" class="small" data-testid="goal-chat-search-next" :disabled="!chatSearchMatches.length" @click="stepChatSearch(1)">↓ 下一条</button>
              <button v-if="chatSearchInput || chatSearchQuery" type="button" class="small" data-testid="goal-chat-search-clear" @click="clearChatSearch">清除</button>
            </div>
            <ul v-if="chatSearchQuery && chatSearchMatches.length" class="chat-search-results" data-testid="goal-chat-search-results">
              <li v-for="(m, mi) in chatSearchMatches" :key="m.index" :class="{ active: mi === chatSearchCurrentIndex }">
                <button type="button" class="chat-search-result" :data-testid="'goal-chat-search-result-' + mi" @click="jumpChatSearch(mi)">
                  <span class="chat-search-result-meta">{{ chatWho(chatMessages[m.index]) }} · 第 {{ m.index + 1 }} 条</span>
                  <span class="chat-search-snippet"><template v-for="(part, pi) in splitHighlight(m.snippet, chatSearchQuery)" :key="pi"><mark v-if="part.hit" class="chat-search-mark">{{ part.text }}</mark><template v-else>{{ part.text }}</template></template></span>
                </button>
              </li>
            </ul>
          </div>
          <div v-if="chatToolsOpen && chatTools.length" class="chat-info chat-info-panel" data-testid="goal-chat-tools">
            <div class="chat-info-head">
              <span>可用工具（{{ chatTools.length }}） · 工具清单</span>
              <button type="button" class="small" title="收起工具清单" @click="toggleChatPanel('tools')">收起</button>
            </div>
            <ToolList :tools="chatTools" />
          </div>
          <div v-if="chatPromptOpen && chatPrompt.trim()" :key="goal?.id" class="chat-info chat-info-panel" data-testid="goal-chat-system-prompt">
            <div class="chat-info-head">
              <span>系统提示词</span>
              <button type="button" class="small" title="收起系统提示词" @click="toggleChatPanel('prompt')">收起</button>
            </div>
            <pre>{{ chatPrompt }}</pre>
          </div>
          <div v-if="chatCompressionOpen && (chatCompression || chatContext)" class="coord-compression chat-info-panel" data-testid="goal-chat-compression">
            <div class="coord-compression-head">
              <b>压缩情况</b>
              <span
                v-if="chatCompression"
                class="coord-compression-status"
                :class="[
                  { compacted: chatCompression.compacted },
                  'context-level-' + chatContextWarning.level,
                ]"
                :title="chatContextWarning.text || undefined"
                data-testid="goal-chat-compression-status"
              >{{ chatCompressionText }}</span>
              <span v-else class="muted" data-testid="goal-chat-compression-status">暂无压缩信息</span>
              <button
                type="button"
                class="small"
                data-testid="goal-chat-compact-btn"
                :disabled="chatCompacting || !chatContext"
                title="把较早的消息压缩为摘要，保留最近若干条原文"
                @click="confirmCompactCoordinatorContext"
              >{{ chatCompacting ? '压缩中…' : '立即压缩' }}</button>
            </div>
            <details
              v-if="chatCompression && (chatCompression.compacted || chatCompressionSummary)"
              class="coord-compression-details"
              data-testid="goal-chat-compression-summary"
            >
              <summary>查看压缩摘要</summary>
              <pre v-if="chatCompressionSummary" data-testid="goal-chat-compression-summary-text">{{ chatCompressionSummary }}</pre>
              <small v-else class="muted" data-testid="goal-chat-compression-summary-empty">暂无压缩摘要正文</small>
            </details>
          </div>
          <div ref="chatThreadRef" @scroll="trackChatScroll" class="thread goal-chat-thread" data-testid="goal-chat-thread">
            <div v-if="chatHiddenCount" class="chat-load-earlier">
              <button type="button" class="small" data-testid="goal-chat-load-earlier" @click="loadEarlierChat">加载更早 {{ chatLoadEarlierStep }} 条</button>
            </div>
            <div
              v-if="chatLoading && !chatMessages.length && !chatNotices.length && !chatSending"
              class="empty"
              data-testid="goal-chat-loading"
            >
              加载中…
            </div>
            <div
              v-else-if="chatLoadError && !chatMessages.length && !chatNotices.length && !chatSending"
              class="empty chat-load-error"
              role="alert"
              data-testid="goal-chat-load-error"
            >
              <span>加载失败：{{ chatLoadError }}</span>
              <button class="small" data-testid="goal-chat-reload" :disabled="chatLoading" @click="reloadChat">
                {{ chatLoading ? '加载中…' : '重新加载' }}
              </button>
            </div>
            <div
              v-else-if="!chatLoading && !chatLoadError && !chatMessages.length && !chatNotices.length && !chatSending"
              class="empty"
              data-testid="goal-chat-empty"
            >
              还没有对话。可以问：「现在进展如何？」「下一步准备做什么？」「为什么选择这个方向？」
            </div>
            <div v-if="chatAgentReady === false" class="agent-missing" data-testid="goal-chat-agent-missing">
              {{ chatAgentMissingText }}
            </div>
            <template v-for="item in chatTimelineVisible" :key="item.key">
              <div
                v-if="item.kind === 'msg' && item.msg"
                class="msg chat-cv"
                :class="{
                  me: item.msg.role === 'user',
                  'chat-search-hit': chatSearchMatchedIndexes.has(item.index),
                  'chat-search-current': chatSearchCurrentMessageIndex === item.index,
                }"
                :data-chat-index="item.index"
                data-testid="goal-chat-msg"
              >
                <div class="who">{{ chatWho(item.msg) }}{{ msgQueued(item.msg) ? ' · 排队中' : msgPending(item.msg) ? ' · 保存中' : '' }}<span v-if="msgQueued(item.msg)" class="queued-chip" data-testid="goal-chat-queued">{{ chatCompacting ? '压缩完成后发送' : '下一次模型请求前发送' }}</span>
                  <time :datetime="item.msg.created_at || undefined" data-testid="goal-chat-msg-time">{{ fmtDateTime(item.msg.created_at) || '时间未知' }}</time>
                </div>
                <template v-if="item.msg.role === 'assistant' && item.msg.segments && item.msg.segments.length">
                  <template v-for="(seg, si) in item.msg.segments" :key="'seg-' + si">
                    <ReasoningBlock v-if="seg.type === 'reasoning' && seg.text" :text="seg.text" :time="seg.created_at || item.msg.created_at" />
                    <div v-else-if="seg.type === 'text' && seg.text" class="bubble-wrap">
                      <time class="seg-time" :datetime="seg.created_at || item.msg.created_at || undefined" data-testid="goal-chat-content-time">{{ fmtDateTime(seg.created_at || item.msg.created_at) || '时间未知' }}</time>
                      <div class="bubble" v-html="renderMd(seg.text)" />
                    </div>
                    <div v-else-if="seg.type === 'tool'" class="tool-row">
                      <div class="tool-card" :class="{ warn: seg.ok === false }" data-testid="goal-chat-tool">
                        <span class="tool-ico">⚙</span>
                        <b>{{ chatToolName(seg.name || '') }}</b>
                        <time class="seg-time" :datetime="seg.created_at || item.msg.created_at || undefined" data-testid="goal-chat-tool-time">{{ fmtDateTime(seg.created_at || item.msg.created_at) || '时间未知' }}</time>
                        <span v-if="seg.purpose" class="tool-purpose" data-testid="goal-chat-tool-purpose">{{ seg.purpose }}</span>
                        <span class="tool-summary">{{ seg.summary }}</span>
                        <ul v-if="seg.name === 'ask_user' && askQuestions(seg).length" class="chat-ask-questions" data-testid="goal-chat-ask-questions">
                          <li v-for="(q, qi) in askQuestions(seg)" :key="qi">
                            <b>{{ q.question }}</b>
                            <span v-if="q.options && q.options.length" class="muted">
                              （可选：{{ q.options.map((o: any) => typeof o === 'string' ? o : o.label).join(' / ') }}）
                            </span>
                          </li>
                        </ul>
                        <button
                          v-if="toolSubagentId(seg) !== null"
                          type="button"
                          class="small subagent-open-btn"
                          data-testid="goal-chat-subagent-open"
                          @click="openSubagent(toolSubagentId(seg))"
                        >查看子 Agent #{{ toolSubagentId(seg) }}</button>
                        <ul v-if="subagentItemsOfTool(seg).length" class="subagent-tool-list" data-testid="goal-chat-subagent-list">
                          <li v-for="s in subagentItemsOfTool(seg)" :key="s.id">
                            <button type="button" class="link small" data-testid="goal-chat-subagent-link" @click="openSubagent(s.id)">#{{ s.id }} {{ s.title || '子 Agent' }}</button>
                            <span v-if="s.status" class="muted">（{{ subagentStatusText(s.status) }}）</span>
                          </li>
                        </ul>
                        <details v-if="toolArgsJson(seg) || seg.output" class="tool-details" data-testid="goal-chat-tool-details">
                          <summary>参数与输出</summary>
                          <div v-if="toolArgsJson(seg)" class="tool-detail-block">
                            <small>参数</small>
                            <pre>{{ toolArgsJson(seg) }}</pre>
                          </div>
                          <div v-if="seg.output" class="tool-detail-block">
                            <small>输出</small>
                            <pre>{{ seg.output }}</pre>
                          </div>
                        </details>
                      </div>
                    </div>
                  </template>
                </template>
                <template v-else>
                  <ReasoningBlock v-if="item.msg.role === 'assistant' && item.msg.reasoning" :text="item.msg.reasoning" :time="item.msg.created_at" />
                  <div v-for="(t, ti) in item.msg.tools || []" :key="ti" class="tool-row">
                    <div class="tool-card" :class="{ warn: t.ok === false }" data-testid="goal-chat-tool">
                      <span class="tool-ico">⚙</span>
                      <b>{{ chatToolName(t.name) }}</b>
                      <time class="seg-time" :datetime="t.created_at || item.msg.created_at || undefined" data-testid="goal-chat-tool-time">{{ fmtDateTime(t.created_at || item.msg.created_at) || '时间未知' }}</time>
                      <span v-if="t.purpose" class="tool-purpose" data-testid="goal-chat-tool-purpose">{{ t.purpose }}</span>
                      <span class="tool-summary">{{ t.summary }}</span>
                      <ul v-if="t.name === 'ask_user' && askQuestions(t).length" class="chat-ask-questions" data-testid="goal-chat-ask-questions">
                        <li v-for="(q, qi) in askQuestions(t)" :key="qi">
                          <b>{{ q.question }}</b>
                          <span v-if="q.options && q.options.length" class="muted">
                            （可选：{{ q.options.map((o: any) => typeof o === 'string' ? o : o.label).join(' / ') }}）
                          </span>
                        </li>
                      </ul>
                      <button
                        v-if="toolSubagentId(t) !== null"
                        type="button"
                        class="small subagent-open-btn"
                        data-testid="goal-chat-subagent-open"
                        @click="openSubagent(toolSubagentId(t))"
                      >查看子 Agent #{{ toolSubagentId(t) }}</button>
                      <ul v-if="subagentItemsOfTool(t).length" class="subagent-tool-list" data-testid="goal-chat-subagent-list">
                        <li v-for="s in subagentItemsOfTool(t)" :key="s.id">
                          <button type="button" class="link small" data-testid="goal-chat-subagent-link" @click="openSubagent(s.id)">#{{ s.id }} {{ s.title || '子 Agent' }}</button>
                          <span v-if="s.status" class="muted">（{{ subagentStatusText(s.status) }}）</span>
                        </li>
                      </ul>
                      <details v-if="toolArgsJson(t) || t.output" class="tool-details" data-testid="goal-chat-tool-details">
                        <summary>参数与输出</summary>
                        <div v-if="toolArgsJson(t)" class="tool-detail-block">
                          <small>参数</small>
                          <pre>{{ toolArgsJson(t) }}</pre>
                        </div>
                        <div v-if="t.output" class="tool-detail-block">
                          <small>输出</small>
                          <pre>{{ t.output }}</pre>
                        </div>
                      </details>
                    </div>
                  </div>
                  <div v-if="item.msg.role === 'assistant' && item.msg.content" class="bubble-wrap">
                    <time class="seg-time" :datetime="item.msg.created_at || undefined" data-testid="goal-chat-content-time">{{ fmtDateTime(item.msg.created_at) || '时间未知' }}</time>
                    <div class="bubble" v-html="renderMd(item.msg.content)" />
                  </div>
                  <template v-else-if="item.msg.role !== 'assistant'">
                    <div v-if="isEditingMessage(item.msg)" class="msg-edit">
                      <textarea
                        v-model="editText"
                        class="msg-edit-input"
                        data-testid="goal-chat-edit-input"
                        rows="3"
                        placeholder="修改后保存并重新发送…"
                        :disabled="editSaving"
                        aria-label="编辑消息内容"
                      />
                      <p v-if="editError" class="failure-box msg-edit-error" role="alert" data-testid="goal-chat-edit-error">{{ editError }}</p>
                      <div class="msg-edit-actions">
                        <button
                          type="button"
                          class="small primary"
                          data-testid="goal-chat-edit-save"
                          :disabled="!editText.trim() || editSaving"
                          @click="saveEditMessage"
                        >{{ editSaving ? '发送中…' : '保存并重新发送' }}</button>
                        <button
                          type="button"
                          class="small"
                          data-testid="goal-chat-edit-cancel"
                          :disabled="editSaving"
                          @click="cancelEditMessage"
                        >取消</button>
                      </div>
                    </div>
                    <div v-else-if="item.msg.content" class="bubble" v-html="renderMd(item.msg.content)" />
                  </template>
                </template>
                <div class="msg-actions">
                  <button
                    type="button"
                    class="msg-action-btn"
                    data-testid="goal-chat-llm-info"
                    aria-label="查看 LLM 请求"
                    title="查看这条消息对应的 LLM 请求"
                    @click="openMessageLlmRequests(item.msg)"
                  >ℹ</button>
                  <button
                    v-if="canEditMessage(item.msg)"
                    type="button"
                    class="msg-action-btn msg-edit-btn"
                    data-testid="goal-chat-edit"
                    aria-label="编辑并重新发送"
                    title="编辑这条消息并重新发送"
                    @click="startEditMessage(item.msg)"
                  >✎</button>
                </div>
              </div>
              <div v-else-if="item.kind === 'event' && item.event" class="chat-event chat-cv" :class="noticeStateClass(item.event.state)" data-testid="goal-chat-event">
                <div class="chat-event-head">
                  <span class="chat-event-tag">平台事件</span>
                  <span class="chat-event-status" data-testid="goal-chat-event-status">{{ item.event.state || '未知' }}</span>
                  <time v-if="item.event.created_at" :datetime="item.event.created_at">{{ fmtDateTime(item.event.created_at) }}</time>
                </div>
                <div class="chat-event-text">{{ item.event.text }}</div>
              </div>
            </template>
            <div v-for="(note, i) in chatNotes" :key="'note-' + i" class="chat-note muted" data-testid="goal-chat-note">
              <time :datetime="note.created_at || undefined" data-testid="goal-chat-note-time">{{ fmtDateTime(note.created_at) || '时间未知' }}</time>
              <span class="chat-note-text">{{ note.text }}</span>
            </div>
            <div v-if="chatCompactStreamText || chatCompacting" class="turn-stream" data-testid="goal-compact-stream">
              <div class="who">✂ 上下文压缩中…</div>
              <div class="bubble streaming" v-html="renderMd(chatCompactStreamText || '正在整理较早的对话…')" />
            </div>
            <div v-if="chatSending && !chatCompacting" class="turn-stream" data-testid="goal-chat-streaming">
              <div class="who">◉ 协调者 · 实时生成中…<time v-if="chatStreamStartedAt" :datetime="chatStreamStartedAt" data-testid="goal-chat-streaming-time">{{ fmtDateTime(chatStreamStartedAt) }}</time>
                <button
                  type="button"
                  class="msg-action-btn streaming-llm-info"
                  data-testid="goal-chat-streaming-llm-info"
                  aria-label="查看本次请求的 LLM 请求"
                  title="查看本次请求的 LLM 请求"
                  @click="openStreamingLlmRequests"
                >ℹ 查看本次请求</button>
              </div>
              <template v-for="(seg, si) in chatStreamSegments" :key="streamSegKey(seg, si)">
                <ReasoningBlock v-if="seg.type === 'reasoning'" :text="seg.text || ''" :time="seg.created_at" streaming />
                <div v-else-if="seg.type === 'text'" class="bubble-wrap">
                  <time class="seg-time" :datetime="seg.created_at || undefined" data-testid="goal-chat-stream-content-time">{{ fmtDateTime(seg.created_at) || '时间未知' }}</time>
                  <div class="bubble streaming" data-testid="goal-chat-stream-text" v-html="renderMd(seg.text || '')" />
                </div>
                <div v-else-if="seg.type === 'tool'" class="tool-row">
                  <div class="tool-card" :class="{ warn: seg.status === 'warn' }" data-testid="goal-chat-stream-tool">
                    <span class="tool-ico">⚙</span>
                    <b>{{ chatToolName(seg.name || '') }}</b>
                    <time class="seg-time" :datetime="seg.created_at || undefined" data-testid="goal-chat-stream-tool-time">{{ fmtDateTime(seg.created_at) || '时间未知' }}</time>
                    <span v-if="seg.purpose" class="tool-purpose" data-testid="goal-chat-stream-tool-purpose">{{ seg.purpose }}</span>
                    <span class="tool-summary">{{ seg.summary || seg.argsText || '调用中…' }}</span>
                    <button
                      v-if="toolSubagentId(seg) !== null"
                      type="button"
                      class="small subagent-open-btn"
                      data-testid="goal-chat-subagent-open"
                      @click="openSubagent(toolSubagentId(seg))"
                    >查看子 Agent #{{ toolSubagentId(seg) }}</button>
                    <ul v-if="subagentItemsOfTool(seg).length" class="subagent-tool-list" data-testid="goal-chat-subagent-list">
                      <li v-for="s in subagentItemsOfTool(seg)" :key="s.id">
                        <button type="button" class="link small" data-testid="goal-chat-subagent-link" @click="openSubagent(s.id)">#{{ s.id }} {{ s.title || '子 Agent' }}</button>
                        <span v-if="s.status" class="muted">（{{ subagentStatusText(s.status) }}）</span>
                      </li>
                    </ul>
                    <details v-if="toolArgsJson(seg) || seg.output" class="tool-details" data-testid="goal-chat-tool-details">
                      <summary>参数与输出</summary>
                      <div v-if="toolArgsJson(seg)" class="tool-detail-block">
                        <small>参数</small>
                        <pre>{{ toolArgsJson(seg) }}</pre>
                      </div>
                      <div v-if="seg.output" class="tool-detail-block">
                        <small>输出</small>
                        <pre>{{ seg.output }}</pre>
                      </div>
                    </details>
                  </div>
                </div>
              </template>
              <div v-if="!chatStreamSegments.length" class="bubble streaming thinking"><span class="dot-pulse" />正在思考…</div>
            </div>
            <!-- 排队中的用户消息：始终位于所有历史消息与流式块之后，紧贴输入框上方的对话最底部 -->
            <div v-if="chatQueuedMessages.length" class="goal-chat-queued-list" data-testid="goal-chat-queued-list">
              <div
                v-for="item in chatQueuedMessages"
                :key="item.key"
                class="turn-queued"
                :class="{
                  'chat-search-hit': chatSearchMatchedIndexes.has(item.index),
                  'chat-search-current': chatSearchCurrentMessageIndex === item.index,
                }"
                :data-chat-index="item.index"
                data-testid="goal-chat-msg"
              >
                <div class="who">{{ chatWho(item.msg) }} · 排队中<span class="queued-chip" data-testid="goal-chat-queued">{{ chatCompacting ? '压缩完成后发送' : '下一次模型请求前发送' }}</span>
                  <time :datetime="item.msg.created_at || undefined" data-testid="goal-chat-msg-time">{{ fmtDateTime(item.msg.created_at) || '时间未知' }}</time>
                </div>
                <div v-if="item.msg.content" class="bubble" v-html="renderMd(item.msg.content)" />
              </div>
            </div>
          </div>
          <button v-if="!followChat" class="small chat-back-latest" data-testid="goal-chat-back-latest" @click="followToLatestChat">回到最新 ↓</button>
          <div
            v-if="chatLoadError && (chatMessages.length || chatNotices.length) && !chatSending"
            class="failure-box chat-refresh-error"
            role="alert"
            data-testid="goal-chat-refresh-error"
            style="margin-top: 8px"
          >
            <span>对话刷新失败：{{ chatLoadError }}</span>
            <button class="small" data-testid="goal-chat-refresh-reload" :disabled="chatLoading" @click="reloadChat">
              {{ chatLoading ? '加载中…' : '重新加载' }}
            </button>
          </div>
          <div v-if="chatError" class="failure-box" role="alert" data-testid="goal-chat-error" style="margin-top: 8px">{{ chatError }}</div>
          <div v-if="editError && editSaving === false && editingMsgId === null" class="failure-box" role="alert" data-testid="goal-chat-edit-error" style="margin-top: 8px">{{ editError }}</div>
          <div v-if="chatCompactError" class="failure-box" role="alert" data-testid="goal-compact-error" style="margin-top: 8px">{{ chatCompactError }}</div>
          <div v-if="chatExportError" class="failure-box" role="alert" data-testid="goal-chat-export-error" style="margin-top: 8px">{{ chatExportError }}</div>
          <div v-if="chatContext" class="coord-metrics" data-testid="goal-chat-metrics">
            <ContextMeter
              :usage="chatContext"
              :collapsed="!chatContextOpen"
              :compacting="chatCompacting"
              confirm-compact
              compact-test-id="context-compact-btn"
              @compact="compactCoordinatorContext"
              @toggle="chatContextOpen = !chatContextOpen"
            />
          </div>
          <div v-if="goal.mine && chatQuestion && !chatQuestionOpen" class="pending-q-banner" data-testid="goal-chat-pending-question">
            <span v-if="chatQuestion.questions.length > 1">❝ 协调者有 {{ chatQuestion.questions.length }} 个待回答的问题：{{ chatQuestion.questions[0].question }} 等</span>
            <span v-else>❝ 协调者有一个待回答的问题：{{ chatQuestion.questions[0].question }}</span>
            <button class="small" data-testid="goal-chat-question-reopen" @click="chatQuestionOpen = true">回答</button>
          </div>
          <div v-if="goal.mine" class="composer" style="margin-top: 10px; border: 1px solid #e2e9f4; border-radius: 12px">
            <textarea
              v-model="chatInput"
              data-testid="goal-chat-input"
              rows="2"
              placeholder="向协调者询问最新进展，例如：现在进展如何？（生成中可继续发送，消息会在下一次模型请求前带上；Enter 发送 / Shift+Enter 换行）"
              @keydown="onChatKeydown"
            />
            <div class="between" style="margin-top: 6px">
              <small class="muted">每轮都会读取目标最新状态；对话记录按目标保存。</small>
              <button v-if="chatSending" class="danger small" data-testid="goal-chat-stop" :disabled="chatStopping" @click="openStopDialog">
                {{ chatStopping ? '停止中…' : '停止' }}
              </button>
              <button class="small" data-testid="goal-chat-send" :disabled="!chatInput.trim()" @click="sendChat">
                {{ chatSending || chatCompacting ? '排队发送 ↑' : '发送 ↑' }}
              </button>
            </div>
          </div>
          <p v-else class="muted" style="margin-top: 8px">仅项目创建者可以与协调者对话。</p>
        </div>
      </FloatingWindow>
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
      <GoalSlotPanel :goal="goal" :unfreezing-slot="unfreezingSlot" :freezing-slot="freezingSlot" @unfreeze="onUnfreezeSlot" @freeze="onFreezeSlot" />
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

    <!-- Question Tool 弹窗：协调者调用 ask_user 时结束本轮并等待用户回答 -->
    <el-dialog
      v-model="chatQuestionOpen"
      title="协调者提问（Question Tool）"
      class="q-dialog"
      width="min(480px, 94vw)"
      :close-on-click-modal="false"
      :show-close="false"
      data-testid="goal-chat-question-dialog"
    >
      <template v-if="chatQuestion">
        <p v-if="chatQuestion.purpose" class="q-purpose" data-testid="goal-chat-question-purpose">提问目的：{{ chatQuestion.purpose }}</p>
        <div v-for="(item, qi) in chatQuestion.questions" :key="qi" class="q-item" :data-testid="'goal-chat-question-item-' + qi">
          <p class="q-text" :data-testid="qi === 0 ? 'goal-chat-question-text' : 'goal-chat-question-text-' + qi">
            <span v-if="chatQuestion.questions.length > 1" class="q-index">{{ qi + 1 }}.</span>{{ item.question }}
          </p>
          <div v-if="item.options.length" class="q-options">
            <button
              v-for="(o, oi) in item.options"
              :key="oi"
              type="button"
              class="q-option"
              :class="{ selected: chatQuestionAnswers[qi] === o.label }"
              :data-testid="`goal-chat-question-option-${qi}-${oi}`"
              :disabled="chatQuestionSubmitting"
              @click="pickChatQuestionOption(qi, o.label)"
            >
              <b>{{ o.label }}</b>
              <small v-if="o.description">{{ o.description }}</small>
            </button>
          </div>
          <label style="margin-top: 6px">
            {{ item.options.length ? '或者直接输入回答' : '你的回答' }}
            <textarea
              v-model="chatQuestionAnswers[qi]"
              rows="2"
              :data-testid="qi === 0 ? 'goal-chat-question-answer' : `goal-chat-question-answer-${qi}`"
              placeholder="输入你的回答…（Ctrl+Enter 提交）"
              :disabled="chatQuestionSubmitting"
              @keydown.ctrl.enter.prevent="submitChatQuestion()"
            />
          </label>
        </div>
        <small v-if="chatQuestion.questions.length > 1" class="muted" data-testid="goal-chat-question-hint">共 {{ chatQuestion.questions.length }} 个问题，全部回答后一起提交给协调者。</small>
        <div class="between">
          <button type="button" class="small" data-testid="goal-chat-question-later" @click="chatQuestionOpen = false">稍后回答</button>
          <button type="button" class="small" data-testid="goal-chat-question-submit" :disabled="chatQuestionSubmitting || !chatQuestionAllAnswered" @click="submitChatQuestion()">提交回答</button>
        </div>
      </template>
    </el-dialog>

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

    <LlmRequestDialog
      v-model="llmDialogOpen"
      :title="llmDialogTitle"
      :loading="llmDialogLoading"
      :error="llmDialogError"
      :requests="llmDialogRequests"
      :live="llmDialogLive"
      :empty-text="llmDialogEmptyText"
    />

    <el-dialog v-model="stopOpen" title="停止协调者本轮执行" width="min(520px, 96vw)">
    <p class="muted">
      停止后本轮不再继续调用模型或工具；原因会记录下来，协调者下一轮回复时会据此判断是否需要重新派活。
    </p>
    <label>
      停止原因
      <select v-model="stopCode" data-testid="stop-reason-select">
        <option v-for="r in STOP_REASONS" :key="r.code" :value="r.code">{{ r.label }}</option>
      </select>
    </label>
    <label style="margin-top: 8px">
      {{ stopCode === 'other' ? '请填写停止原因（必填）' : '补充说明（选填）' }}
      <textarea v-model="stopNote" rows="3" data-testid="stop-reason-note" placeholder="例如：先停一下，我要核对训练数据" />
    </label>
    <p v-if="stopError" class="failure-box" role="alert" data-testid="stop-error">{{ stopError }}</p>
    <div class="row" style="justify-content: flex-end">
      <button type="button" class="small" data-testid="stop-cancel" @click="stopOpen = false">取消</button>
      <button type="button" class="danger" data-testid="stop-confirm" :disabled="stopBusy" @click="confirmStop">确认停止</button>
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
  </div>
  <div v-else class="empty">{{ loading ? '加载研究中…' : error || '目标不存在或不可见' }}</div>
</template>

<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { renderMarkdown } from '../utils/markdown'
import { useRoute, useRouter } from 'vue-router'
import { ElDropdown, ElDropdownMenu, ElDropdownItem } from 'element-plus/es/components/dropdown/index'
import 'element-plus/theme-chalk/el-dropdown.css'
import 'element-plus/theme-chalk/el-dropdown-menu.css'
import 'element-plus/theme-chalk/el-dropdown-item.css'
import { ElMessage } from 'element-plus/es/components/message/index'
import { ElMessageBox } from 'element-plus/es/components/message-box/index'
import MarkdownIt from 'markdown-it'
import { api, exportCoordinatorChat, getCoordinatorLlmRequests, getCoordinatorSummary, interveneGoal, streamGet, streamRequest } from '../api/client'
import type { AgentPlan, ChatCompression, ChatMessage, ChatSegment, ChatSummaryInfo, ContextUsage, CoordinatorHistory, CoordinatorNotice, GoalDetail, GraphData, GraphNode, LlmRequestLog, Project, ProjectStrategy, ProjectStrategyOverview, StrategyGoal, StrategyJobStatus, StrategyStagnation, Subagent, SubagentListResult } from '../api/types'
import DatasetEditorDialog from '../components/DatasetEditorDialog.vue'
import ExperimentAgentDialog from '../components/ExperimentAgentDialog.vue'
import FloatingWindow from '../components/FloatingWindow.vue'
import SubagentDialog from '../components/SubagentDialog.vue'
import GoalEditDialog from '../components/GoalEditDialog.vue'
import GraphView from '../components/GraphView.vue'
import DirectorChatPanel from '../components/DirectorChatPanel.vue'
import LlmRequestDialog from '../components/LlmRequestDialog.vue'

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
import { allMetricsBlank, errText, fmtDateTime, remoteStatusLabel, stateClass, summaryMetaText } from '../utils/format'
import { toolLabel } from '../utils/toolLabels'
import { parseAskPayload, parseAskQuestions } from '../utils/question'
import { resolveContextWarning } from '../utils/contextWarning'
import { splitHighlight } from '../utils/chatSearch'
import { useChatSearch } from '../utils/useChatSearch'
import { downloadTextFile } from '../utils/download'
import {
  isSubagentActive,
  sortSubagents,
  subagentDisplayTitle,
  subagentModeLabel,
  subagentStatusClass,
  subagentStatusLabel,
} from '../utils/subagent'
import ContextMeter from '../components/ContextMeter.vue'
import ReasoningBlock from '../components/ReasoningBlock.vue'
import ToolList from '../components/ToolList.vue'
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

function subagentStatusText(status?: string | null): string {
  return subagentStatusLabel(status, '')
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

function posIntId(value: any): number | null {
  const n = Number(value)
  return Number.isInteger(n) && n > 0 ? n : null
}

function tryParseJsonText(text: string): any {
  const s = String(text || '').trim()
  if (!s) return null
  try {
    return JSON.parse(s)
  } catch {
    /* 尝试截取其中一段 JSON 对象 */
  }
  const start = s.indexOf('{')
  const end = s.lastIndexOf('}')
  if (start >= 0 && end > start) {
    try {
      return JSON.parse(s.slice(start, end + 1))
    } catch {
      return null
    }
  }
  return null
}

function extractSubagentId(obj: any): number | null {
  if (!obj || typeof obj !== 'object' || Array.isArray(obj)) return null
  const direct = [
    obj.subagent_id,
    obj.subagentId,
    obj?.subagent?.id,
    obj?.result?.subagent_id,
    obj?.result?.id,
    obj?.data?.subagent_id,
    obj?.data?.id,
  ]
  for (const v of direct) {
    const n = posIntId(v)
    if (n !== null) return n
  }
  // 形如 { id, title, status } 的子 Agent 对象
  if (obj.id !== undefined && ('title' in obj || 'objective' in obj || 'mode' in obj || 'status' in obj)) {
    const n = posIntId(obj.id)
    if (n !== null) return n
  }
  return null
}

/** 从工具结果文本 / JSON 中解析 subagent_id（兼容 "subagent_id": N 与 "id": N） */
function parseSubagentIdFromText(text: any): number | null {
  if (text === null || text === undefined) return null
  const s = typeof text === 'string' ? text : (() => {
    try {
      return JSON.stringify(text)
    } catch {
      return String(text)
    }
  })()
  if (!s || !s.trim()) return null
  const parsed = tryParseJsonText(s)
  const fromObj = extractSubagentId(parsed)
  if (fromObj !== null) return fromObj
  const m1 = s.match(/"subagent_id"\s*:\s*"?(\d+)"?/i)
  if (m1) return posIntId(m1[1])
  const m2 = s.match(/(?:^|[\s,{])"id"\s*:\s*"?(\d+)"?/)
  if (m2) return posIntId(m2[1])
  const m3 = s.match(/subagent[_\s-]*id\s*[:=#]\s*(\d+)/i)
  if (m3) return posIntId(m3[1])
  return null
}

function parseSubagentIdFromArgs(tool: any): number | null {
  const args = tool?.args
  if (args && typeof args === 'object') {
    for (const v of [args.subagent_id, args.subagentId, args.id]) {
      const n = posIntId(v)
      if (n !== null) return n
    }
  }
  if (typeof tool?.argsText === 'string' && tool.argsText.trim()) {
    const parsed = tryParseJsonText(tool.argsText)
    if (parsed && typeof parsed === 'object') {
      for (const v of [parsed.subagent_id, parsed.subagentId, parsed.id]) {
        const n = posIntId(v)
        if (n !== null) return n
      }
    }
    return parseSubagentIdFromText(tool.argsText)
  }
  return null
}

/** spawn_subagent / get_subagent 工具卡片对应的子 Agent id；解析不到返回 null（不显示入口） */
function toolSubagentId(tool: any): number | null {
  const name = String(tool?.name || '')
  if (name !== 'spawn_subagent' && name !== 'get_subagent') return null
  return (
    parseSubagentIdFromText(tool?.output) ??
    parseSubagentIdFromText(tool?.summary) ??
    parseSubagentIdFromArgs(tool)
  )
}

interface SubagentLinkItem {
  id: number
  title: string
  status: string
}

/** list_subagents 工具结果中的子 Agent 列表（结果 JSON 含 items 时渲染可点击入口） */
function subagentItemsOfTool(tool: any): SubagentLinkItem[] {
  if (String(tool?.name || '') !== 'list_subagents') return []
  const raw = tool?.output ?? tool?.summary ?? ''
  const parsed = typeof raw === 'string' ? tryParseJsonText(raw) : raw
  const list = Array.isArray(parsed?.items) ? parsed.items : Array.isArray(parsed) ? parsed : []
  const out: SubagentLinkItem[] = []
  for (const it of list) {
    if (!it || typeof it !== 'object') continue
    const id = posIntId(it.id ?? it.subagent_id)
    if (id === null) continue
    out.push({ id, title: String(it.title || ''), status: String(it.status || '') })
  }
  return out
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
const mode = ref<'focus' | 'best' | 'recent'>('focus')
const tab = ref<'graph' | 'chat' | 'experience' | 'report'>('graph')
const tabs = [
  { key: 'graph', label: '实验图谱' },

  { key: 'experience', label: '项目经验' },
  { key: 'report', label: '研究报告' },
]

interface ChatTool {
  id: string
  name: string
  argsText: string
  status: 'running' | 'ok' | 'warn'
  summary: string
  purpose?: string
  args?: any
  output?: string
  created_at?: string | null
}

interface StreamChatSegment extends ChatSegment {
  argsText?: string
  status?: 'running' | 'ok' | 'warn'
}
const md = MarkdownIt({ html: false, breaks: true })
const chatPrompt = ref('')
const chatTools = ref<NonNullable<CoordinatorHistory['available_tools']>>([])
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
const chatContext = ref<ContextUsage | null>(null)
const chatCompression = ref<ChatCompression | null>(null)
const chatCompressionSummary = computed(() => String(chatCompression.value?.summary || '').trim())
const chatCompressionText = computed(() => {
  const c = chatCompression.value
  if (!c) return ''
  const kept = Number(c.kept_messages || 0)
  const total = Number(c.total_messages || 0)
  if (c.compacted) {
    const dropped = Number(c.dropped_messages || 0)
    const summaryTokens = Number(c.summary_tokens || 0)
    return `已压缩：精简 ${dropped} 条，保留 ${kept} 条，摘要 ${summaryTokens} tokens（共 ${total} 条）`
  }
  return `未压缩：保留全部 ${kept} 条消息（共 ${total} 条）`
})
// 与 ContextMeter 同源：接近/达到阈值时给「压缩情况」状态同样风格的配色，不重复堆叠提示文案
const chatContextWarning = computed(() => resolveContextWarning(chatContext.value))
const chatMessages = ref<ChatMessage[]>([])
/** 协调者对话中展示的平台事件、排队/处理中计数与 Agent 可用状态（由 coordinator/messages 返回） */
const chatNotices = ref<CoordinatorNotice[]>([])
const chatNoticePending = ref(0)
const chatNoticeProcessing = ref(0)
const chatAgentReady = ref<boolean | null>(null)

/** 将后端时间字符串解析为毫秒时间戳；无法解析时返回 Infinity（排序时放到末尾） */
function chatTimeMs(value?: string | null): number {
  const text = String(value ?? '').trim()
  if (!text) return Number.POSITIVE_INFINITY
  const m = /^(\d{4})-(\d{2})-(\d{2})[T ](\d{2}):(\d{2})(?::(\d{2})(?:\.(\d+))?)?$/.exec(text)
  let t = Number.NaN
  if (m) {
    const ms = Number(((m[7] || '').padEnd(3, '0').slice(0, 3)) || 0)
    t = new Date(Number(m[1]), Number(m[2]) - 1, Number(m[3]), Number(m[4]), Number(m[5]), Number(m[6] ?? 0), ms).getTime()
  } else {
    t = Date.parse(text)
  }
  return Number.isNaN(t) ? Number.POSITIVE_INFINITY : t
}

type ChatTimelineEntry =
  | { kind: 'msg'; key: string; ts: number; msg: ChatMessage; index: number }
  | { kind: 'event'; key: string; ts: number; event: CoordinatorNotice }

/** 对话消息与平台事件按时间升序合并展示；无法解析时间的条目排在末尾，同时间保持原有相对顺序。排队中的用户消息不进入时间线，统一放在底部排队区 */
const chatTimeline = computed<ChatTimelineEntry[]>(() => {
  const items: { entry: ChatTimelineEntry; idx: number }[] = []
  chatMessages.value.forEach((m, i) => {
    // 尚未发送的排队消息固定显示在对话框最底部（流式块之后），不参与历史时间排序
    if (msgQueued(m)) return
    items.push({
      entry: { kind: 'msg', key: 'msg-' + (m.id ?? 'local-' + i), ts: chatTimeMs(m.created_at), msg: m, index: i },
      idx: items.length,
    })
  })
  chatNotices.value.forEach((e, i) => {
    items.push({
      entry: { kind: 'event', key: 'event-' + (e.id ?? 'local-' + i), ts: chatTimeMs(e.created_at), event: e },
      idx: items.length,
    })
  })
  items.sort((a, b) => {
    if (a.entry.ts === b.entry.ts) return a.idx - b.idx
    if (a.entry.ts === Number.POSITIVE_INFINITY) return 1
    if (b.entry.ts === Number.POSITIVE_INFINITY) return -1
    return a.entry.ts - b.entry.ts
  })
  return items.map((x) => x.entry)
})

type ChatMsgTimelineEntry = Extract<ChatTimelineEntry, { kind: 'msg' }>

/** 排队中的用户消息：统一显示在对话最底部（所有历史消息与流式块之后），多条按创建时间升序 */
const chatQueuedMessages = computed<ChatMsgTimelineEntry[]>(() => {
  const items: { entry: ChatMsgTimelineEntry; idx: number }[] = []
  chatMessages.value.forEach((m, i) => {
    if (!msgQueued(m)) return
    items.push({
      entry: { kind: 'msg', key: 'queued-' + (m.id ?? 'local-' + i), ts: chatTimeMs(m.created_at), msg: m, index: i },
      idx: i,
    })
  })
  items.sort((a, b) => {
    if (a.entry.ts === b.entry.ts) return a.idx - b.idx
    if (a.entry.ts === Number.POSITIVE_INFINITY) return 1
    if (b.entry.ts === Number.POSITIVE_INFINITY) return -1
    return a.entry.ts - b.entry.ts
  })
  return items.map((x) => x.entry)
})

/** 协调者对话消息的角色标签；平台定时自检以 user 角色落库，单独显示为「平台自检」 */
function chatWho(msg: ChatMessage): string {
  if (msg.role === 'user') {
    return String(msg.content || '').includes('【平台自检】') ? '平台自检' : '我'
  }
  if (msg.role === 'compaction') return '上下文压缩'
  if (msg.role === 'feedback') return '实验反馈'
  return '◉ 协调者'
}

/** 平台事件状态对应的样式类（排队中/处理中/已回复/已合并/仅记录/未完成用颜色区分） */
function noticeStateClass(state?: string | null): string {
  const s = String(state || '')
  if (s === '排队中') return 'event-queued'
  if (s === '处理中') return 'event-processing'
  if (s === '已回复') return 'event-replied'
  if (s === '已合并') return 'event-merged'
  if (s === '仅记录') return 'event-recorded'
  if (s === '未完成') return 'event-unfinished'
  return 'event-other'
}

const chatAgentMissingText = computed(() =>
  chatNoticePending.value > 0
    ? `当前账号未配置 Agent 模型，平台事件已排队（${chatNoticePending.value} 条），协调者暂无法处理。`
    : '当前账号未配置 Agent 模型，协调者暂无法回复。',
)

const chatInput = ref('')
const chatSending = ref(false)
// 桌面端：协调者对话生成中向主进程上报（阻止系统睡眠 / 托盘显示生成状态）
const runningKey = computed(() => `goal:${String(route.params.id || 'current')}`)
watch(chatSending, (v) => ui.setRunningChat(runningKey.value, v), { immediate: true })
const chatStopping = ref(false)
const stopOpen = ref(false)
const stopCode = ref('direction')
const stopNote = ref('')
const stopError = ref('')
const stopBusy = ref(false)
const STOP_REASONS = [
  { code: 'direction', label: '方向需要调整，先停下来' },
  { code: 'offtrack', label: '当前思路跑偏了' },
  { code: 'manual', label: '我要先自己检查代码 / 数据' },
  { code: 'resource', label: '训练机或 GPU 资源冲突' },
  { code: 'config', label: '正在改配置或数据，先别继续' },
  { code: 'just_ask', label: '只是提问，不需要派发实验' },
  { code: 'other', label: '其他原因（自定义）' },
]
const chatStreamSegments = ref<StreamChatSegment[]>([])
const chatStreamStartedAt = ref('')
const chatError = ref('')
/** 手动压缩协调者上下文的状态与错误提示 */
const chatCompacting = ref(false)
const chatCompactError = ref('')
/** 手动压缩的流式摘要（打字机输出） */
const chatCompactStreamText = ref('')
/** 对话导出 Markdown 状态：导出中禁用按钮防重复点击，失败显示错误条且不影响消息 */
const chatExporting = ref(false)
const chatExportError = ref('')
const canExportChat = computed(
  () => !!goal.value?.id && chatMessages.value.length > 0 && !chatLoading.value && !chatSending.value && !chatExporting.value,
)
const chatExportTitle = computed(() => {
  if (chatExporting.value) return '正在导出对话…'
  if (!chatMessages.value.length) return '暂无可导出的对话'
  if (chatSending.value) return '生成中暂不能导出，请稍后再试'
  if (chatLoading.value) return '对话加载中…'
  return '导出对话为 Markdown 文件'
})
/** 当前滚动压缩摘要的查看状态：每次打开重新拉取，失败可重试，切换目标时重置 */
const chatSummaryOpen = ref(false)
const chatSummaryLoading = ref(false)
const chatSummaryError = ref('')
const chatSummary = ref<ChatSummaryInfo | null>(null)
const chatSummaryMeta = computed(() => summaryMetaText(chatSummary.value))
let chatSummarySeq = 0

/** 拉取当前目标的协调者滚动摘要；seq/目标校验确保过期响应被忽略 */
async function loadChatSummary() {
  const gid = goal.value?.id
  const seq = ++chatSummarySeq
  if (!gid) {
    chatSummaryLoading.value = false
    chatSummaryError.value = ''
    chatSummary.value = null
    return
  }
  chatSummaryLoading.value = true
  chatSummaryError.value = ''
  try {
    const res = await getCoordinatorSummary(gid)
    if (seq !== chatSummarySeq || goal.value?.id !== gid) return
    chatSummary.value = res && typeof res === 'object' ? res : null
  } catch (e) {
    if (seq !== chatSummarySeq || goal.value?.id !== gid) return
    chatSummaryError.value = errText(e)
  } finally {
    if (seq === chatSummarySeq) chatSummaryLoading.value = false
  }
}

/** 打开时拉取摘要；收起时使在飞请求失效，下次打开重新拉取 */
function toggleChatSummary() {
  if (chatSummaryOpen.value) {
    chatSummaryOpen.value = false
    chatSummarySeq += 1
    chatSummaryLoading.value = false
    chatSummaryError.value = ''
    return
  }
  chatSummaryOpen.value = true
  chatSummary.value = null
  chatSummaryError.value = ''
  void loadChatSummary()
}

function retryChatSummary() {
  void loadChatSummary()
}

/* ---------- 消息 / 流式气泡对应的 LLM 请求记录弹窗 ---------- */

interface LlmRequestsQuery {
  messageId?: number
  latest?: boolean
  kind?: string
}

const llmDialogOpen = ref(false)
const llmDialogTitle = ref('LLM 请求')
const llmDialogLoading = ref(false)
const llmDialogError = ref('')
const llmDialogRequests = ref<LlmRequestLog[]>([])
const llmDialogLive = ref(false)
const llmDialogEmptyText = ref('')
let llmPollTimer: number | undefined
let llmDialogToken = 0
let llmDialogQuery: LlmRequestsQuery | null = null
let llmDialogGid: number | null = null

function clearLlmPollTimer() {
  if (llmPollTimer !== undefined) {
    window.clearTimeout(llmPollTimer)
    llmPollTimer = undefined
  }
}

function llmRequestsRunning(list: LlmRequestLog[]): boolean {
  return list.some((r) => !!r && String(r.status || '') === 'running')
}

/** 打开弹窗并加载指定查询的请求记录；query 为 null 时直接显示空态 */
function openLlmDialog(title: string, gid: number, query: LlmRequestsQuery | null, emptyText = '') {
  clearLlmPollTimer()
  llmDialogToken += 1
  const token = llmDialogToken
  llmDialogOpen.value = true
  llmDialogTitle.value = title
  llmDialogError.value = ''
  llmDialogRequests.value = []
  llmDialogEmptyText.value = emptyText
  llmDialogQuery = query
  llmDialogGid = query ? gid : null
  if (!query) {
    llmDialogLoading.value = false
    llmDialogLive.value = false
    return
  }
  llmDialogLoading.value = true
  llmDialogLive.value = !query.kind && (!!query.latest && chatSending.value)
  void fetchLlmRequests(token, false)
}

function llmDialogShouldBeLive(query: LlmRequestsQuery, resActive: boolean, running: boolean): boolean {
  // 按 kind 筛选的查询不做实时提示
  if (query.kind) return false
  return resActive || running || chatSending.value
}

/** 仍在生成/有请求进行中时安排下一次轮询；返回后不再刷新时停止并熄灭实时提示 */
function scheduleLlmPoll(token: number, resActive: boolean, running: boolean) {
  clearLlmPollTimer()
  const query = llmDialogQuery
  if (!llmDialogOpen.value || token !== llmDialogToken || !query) return
  const sendingDrives = !query.kind && chatSending.value
  if (!(resActive || running || sendingDrives)) {
    llmDialogLive.value = false
    return
  }
  llmPollTimer = window.setTimeout(() => {
    llmPollTimer = undefined
    if (token !== llmDialogToken || !llmDialogOpen.value) return
    void fetchLlmRequests(token, true)
  }, 1500)
}

async function fetchLlmRequests(token: number, isPoll: boolean) {
  const query = llmDialogQuery
  const gid = llmDialogGid
  if (!query || !gid) return
  if (!isPoll) {
    llmDialogLoading.value = true
    llmDialogError.value = ''
  }
  try {
    const res = await getCoordinatorLlmRequests(gid, query)
    if (token !== llmDialogToken || !llmDialogOpen.value || goal.value?.id !== gid) return
    const list = Array.isArray(res?.requests) ? res.requests : []
    llmDialogRequests.value = list
    llmDialogError.value = ''
    llmDialogLoading.value = false
    const running = llmRequestsRunning(list)
    const resActive = !!res?.active
    llmDialogLive.value = llmDialogShouldBeLive(query, resActive, running)
    scheduleLlmPoll(token, resActive, running)
  } catch (e) {
    if (token !== llmDialogToken || !llmDialogOpen.value) return
    if (!isPoll) {
      llmDialogError.value = errText(e)
      llmDialogLoading.value = false
      llmDialogLive.value = false
      return
    }
    // 轮询失败：保留已有记录；仍在生成中则继续重试，否则停止
    if (llmDialogLive.value && (chatSending.value || llmRequestsRunning(llmDialogRequests.value))) {
      scheduleLlmPoll(token, false, true)
    } else {
      llmDialogLive.value = false
    }
  }
}

function openMessageLlmRequests(msg: ChatMessage) {
  const gid = goal.value?.id
  if (!gid) return
  const title = `消息 LLM 请求 · ${chatWho(msg)}`
  if (msg.id === null || msg.id === undefined) {
    // 乐观/待保存消息：生成中查最近一轮，否则直接空态
    if (chatSending.value) openLlmDialog(title, gid, { latest: true })
    else openLlmDialog(title, gid, null, '这条消息尚未保存，暂无对应的 LLM 请求记录')
    return
  }
  openLlmDialog(title, gid, { messageId: msg.id })
}

function openStreamingLlmRequests() {
  const gid = goal.value?.id
  if (!gid) return
  openLlmDialog('本轮 LLM 请求', gid, { latest: true })
}

// 关闭弹窗：清除轮询与在飞响应令牌，停止实时更新
watch(llmDialogOpen, (open) => {
  if (open) return
  clearLlmPollTimer()
  llmDialogToken += 1
  llmDialogLive.value = false
  llmDialogLoading.value = false
  llmDialogQuery = null
  llmDialogGid = null
})

/* ---------- 最后一条用户消息的原地编辑与重新发送 ---------- */

const editingMsgId = ref<number | null>(null)
const editText = ref('')
const editError = ref('')
const editSaving = ref(false)

/** 当前对话中最后一条已落库用户消息的 id（仅最后一条可编辑） */
const lastUserMessageId = computed<number | null>(() => {
  const list = chatMessages.value
  for (let i = list.length - 1; i >= 0; i--) {
    const m = list[i]
    if (m && m.role === 'user' && m.id !== null && m.id !== undefined) return m.id
  }
  return null
})

function isEditingMessage(m: ChatMessage): boolean {
  return editingMsgId.value !== null && m.id !== null && m.id !== undefined && m.role === 'user' && m.id === editingMsgId.value
}

function canEditMessage(m: ChatMessage): boolean {
  return (
    m.role === 'user' &&
    m.id !== null &&
    m.id !== undefined &&
    m.id === lastUserMessageId.value &&
    !chatSending.value &&
    !msgQueued(m) &&
    !msgPending(m) &&
    !editSaving.value &&
    editingMsgId.value === null
  )
}

function startEditMessage(m: ChatMessage) {
  if (!canEditMessage(m)) return
  editingMsgId.value = m.id
  editText.value = String(m.content || '')
  editError.value = ''
}

function cancelEditMessage() {
  if (editSaving.value) return
  editingMsgId.value = null
  editText.value = ''
  editError.value = ''
}

/** 协调者对话首次加载/重新加载状态：加载中且尚无数据时显示加载提示，而不是空态 */
const chatLoading = ref(true)
/** 协调者对话加载失败信息（空串表示无错误）；有旧数据时仅作非阻塞提示，不覆盖已有消息 */
const chatLoadError = ref('')
const chatThreadRef = ref<HTMLElement | null>(null)

/** 滚动到对话内搜索的当前匹配消息（测试环境可能没有 scrollIntoView） */
function scrollToChatSearchMatch(index: number) {
  const root = chatThreadRef.value
  if (!root) return
  let el: Element | null = null
  try {
    el = root.querySelector(`[data-chat-index="${Number(index)}"]`)
  } catch {
    el = null
  }
  if (!el) return
  const target = el as HTMLElement
  if (typeof target.scrollIntoView === 'function') {
    try {
      target.scrollIntoView({ block: 'center' })
    } catch {
      /* 忽略滚动异常 */
    }
  }
}

const {
  input: chatSearchInput,
  query: chatSearchQuery,
  matches: chatSearchMatches,
  currentIndex: chatSearchCurrentIndex,
  currentMessageIndex: chatSearchCurrentMessageIndex,
  matchedIndexes: chatSearchMatchedIndexes,
  countText: chatSearchCountText,
  apply: applyChatSearch,
  step: stepChatSearch,
  jump: jumpChatSearch,
  clear: clearChatSearch,
} = useChatSearch(chatMessages, scrollToChatSearchMatch)

/** 顶部按钮收纳的对话面板：默认全部收起，把空间留给对话内容 */
const chatSearchOpen = ref(false)
const chatToolsOpen = ref(false)
const chatPromptOpen = ref(false)
const chatCompressionOpen = ref(false)
/** 底部上下文默认只显示颜色条，点击后展开完整明细 */
const chatContextOpen = ref(false)

type ChatPanelKey = 'search' | 'tools' | 'prompt' | 'compression'

/** 顶部面板互斥展开：打开一个时收起其他，避免面板叠加侵占对话空间 */
function toggleChatPanel(key: ChatPanelKey) {
  const panels = {
    search: chatSearchOpen,
    tools: chatToolsOpen,
    prompt: chatPromptOpen,
    compression: chatCompressionOpen,
  }
  const target = panels[key]
  const next = !target.value
  for (const panel of Object.values(panels)) panel.value = false
  if (key === 'search') chatSearchQuery.value = ''
  target.value = next
  // 收起搜索时保留输入，重新打开后按原输入恢复匹配结果
  if (key === 'search' && next && chatSearchInput.value.trim()) applyChatSearch()
}

/** 协调者通过 ask_user 提出的待回答问题（弹窗 / 横幅共用） */
interface ChatQuestionOption { label: string; description: string }
interface ChatQuestionItem { question: string; options: ChatQuestionOption[] }
interface ChatQuestionState { questions: ChatQuestionItem[]; purpose: string }

const chatQuestion = ref<ChatQuestionState | null>(null)
const chatQuestionAnswers = ref<string[]>([])
const chatQuestionOpen = ref(false)
const chatQuestionSubmitting = ref(false)
const chatQuestionAllAnswered = computed(
  () => !!chatQuestion.value && chatQuestion.value.questions.every((_, i) => !!(chatQuestionAnswers.value[i] || '').trim()),
)

/** 从 pending_question（或历史里最后一条 assistant 的 ask_user 工具调用）解析出待回答问题 */
function normalizeChatQuestion(pending: any): ChatQuestionState | null {
  if (!pending || typeof pending !== 'object') return null
  const questions = parseAskQuestions(pending)
  if (!questions.length) return null
  return { questions, purpose: parseAskPayload(pending).purpose }
}

function clearChatQuestion() {
  chatQuestion.value = null
  chatQuestionAnswers.value = []
  chatQuestionOpen.value = false
}

/** 设置待回答问题：问题内容变化时重置答案并自动弹窗；同一组问题刷新时保持用户当前选择与开合状态 */
function setChatQuestion(pending: any, opts: { open?: boolean } = {}) {
  const q = normalizeChatQuestion(pending)
  if (!q) {
    clearChatQuestion()
    return
  }
  let sig = ''
  try {
    sig = JSON.stringify(q.questions)
  } catch {
    sig = ''
  }
  const changed = sig !== (chatQuestion.value ? JSON.stringify(chatQuestion.value.questions) : '')
  const empty = !chatQuestion.value
  chatQuestion.value = q
  if (changed || empty) {
    chatQuestionAnswers.value = q.questions.map(() => '')
    // 只有目标所有者能回答：共享查看者不自动弹窗，工具卡片里仍能看到问题
    if (opts.open !== false && goal.value?.mine) chatQuestionOpen.value = true
  }
}

/** 兼容旧数据/刷新恢复：历史最后一条 assistant 的 ask_user 工具调用视为待回答 */
function pendingQuestionFromHistory(messages: ChatMessage[]): any | null {
  const last = messages[messages.length - 1]
  if (!last || last.role !== 'assistant') return null
  for (const t of (last.tools || []) as any[]) {
    if (!t || t.name !== 'ask_user') continue
    const questions = askQuestions(t)
    if (questions.length) return { questions, purpose: String(t.purpose || '').trim() }
  }
  return null
}

function pickChatQuestionOption(qi: number, label: string) {
  if (chatQuestionSubmitting.value) return
  chatQuestionAnswers.value = chatQuestionAnswers.value.map((v, i) => (i === qi ? label : v))
}

function chatQuestionAnswerText(): string {
  const q = chatQuestion.value
  if (!q) return ''
  return q.questions
    .map((item, i) => ({ question: item.question, answer: (chatQuestionAnswers.value[i] || '').trim() }))
    .filter((x) => !!x.answer)
    .map((x, i) => `问题${i + 1}：${x.question}\n回答：${x.answer}`)
    .join('\n')
}

async function submitChatQuestion() {
  if (!goal.value?.mine || chatQuestionSubmitting.value) return
  const text = chatQuestionAnswerText()
  if (!text) return
  chatQuestionSubmitting.value = true
  clearChatQuestion()
  try {
    if (chatSending.value) await queueChatMessage(text)
    else await submitChat(text)
  } finally {
    chatQuestionSubmitting.value = false
  }
}

let chatTimer: number | undefined
/** 平台事件/聊天记录的周期刷新：5 秒一次，请求在飞时跳过，避免慢响应堆叠 */
const CHAT_REFRESH_MS = 5000
let chatRefreshTimer: number | undefined
let chatReqSeq = 0
let chatReqInFlight = false
let chatRunSeq = 0
let chatActiveRun = 0
let chatStreamActive = false
let chatReconnectAbort: AbortController | null = null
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

/** 目标是否按 GPU 槽位管理并发：slots 非空即视为槽位模式 */
const hasSlotMode = computed(() => (goal.value?.slots?.length ?? 0) > 0)

/** 顶部步进器文案：槽位模式显示「槽位」，CPU 目标显示「并发」 */
const concurrencyWord = computed(() => (hasSlotMode.value ? '槽位' : '并发'))

const concurrencyDecreaseTitle = computed(() =>
  hasSlotMode.value ? '减少槽位（仅移除末尾空闲槽位，运行中会被拒绝）' : '减少并发',
)

/** 加槽时可选的 GPU 设备；CPU 目标为空数组，旧数据可能缺省 */
const slotOptions = computed(() => goal.value?.slot_options ?? [])

/** GPU 目标且后端返回了可选设备时，加号改为下拉选择具体 GPU */
const useGpuPicker = computed(() => hasSlotMode.value && slotOptions.value.length > 0)

const concurrencyIncreaseTitle = computed(() => {
  if (!hasSlotMode.value) return '增加并发'
  return useGpuPicker.value ? '增加槽位（选择 GPU）' : '增加槽位（优先使用未占用 GPU）'
})

/** 下拉项的可读 data-testid：优先用 GPU 序号，缺省时退回设备名 */
function slotOptionTestId(opt: { device: string; index: number | null }) {
  return 'add-slot-' + (opt.index === null || opt.index === undefined ? opt.device : opt.index)
}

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

function renderMd(text: string) {
  return md.render(text || '')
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

function toolArgsJson(t: { args?: any; argsText?: string }): string {
  if (t.args && typeof t.args === 'object' && Object.keys(t.args).length) {
    try {
      return JSON.stringify(t.args, null, 2).slice(0, 4000)
    } catch {
      return ''
    }
  }
  return String(t.argsText || '').slice(0, 4000)
}

function chatToolName(name: string) {
  return toolLabel(name)
}

/** ask_user 工具调用里的问题列表（用于在工具卡片里直接展示问题与选项） */
function askQuestions(t: any): { question: string; options: any[] }[] {
  let raw = t?.args?.questions
  if (!Array.isArray(raw)) {
    try {
      const parsed = JSON.parse(String(t?.argsText || '{}'))
      raw = parsed?.questions
    } catch {
      raw = null
    }
  }
  if (!Array.isArray(raw)) return []
  return raw
    .filter((q: any) => q && typeof q === 'object' && String(q.question || '').trim())
    .map((q: any) => ({
      question: String(q.question),
      options: Array.isArray(q.options) ? q.options : [],
    }))
}

function describeChatToolArgs(ev: any): string {
  const args = ev.arguments || {}
  if (ev.name === 'list_files') return args.path || '.'
  if (ev.name === 'read_file') return args.path || ''
  if (ev.name === 'search_files') return `「${args.query || ''}」${args.path ? ' · ' + args.path : ''}`
  if (ev.name === 'run_bash') {
    const cmd = String(args.command || '')
    return cmd.length > 120 ? cmd.slice(0, 120) + '…' : cmd
  }
  if (ev.name === 'spawn_subagent') {
    const t = String(args.title || args.objective || '')
    return t.length > 120 ? t.slice(0, 120) + '…' : t
  }
  if (ev.name === 'get_subagent' || ev.name === 'stop_subagent') {
    const id = args.subagent_id ?? args.id
    return id !== undefined && id !== null && id !== '' ? `#${id}` : ''
  }
  return ''
}

/* ---------- 协调者对话浮动窗口 ---------- */

/** 目标详情页协调者对话在 windows store 中的窗口 id，App 顶栏据此显示最小化图标 */
const GOAL_CHAT_WINDOW_ID = 'goal-coordinator'

function goalChatWindowTitle(): string {
  const name = String(goal.value?.name || '').trim()
  return name ? `与协调者对话 · ${name}` : '与协调者对话'
}

function goalChatWindowPath(): string | undefined {
  const id = goal.value?.id
  return id ? `/goals/${id}` : undefined
}

/** 注册（或更新）当前目标的对话窗口：默认打开，bounds 由 FloatingWindow 自己维护 */
function syncGoalChatWindow() {
  windows.register(GOAL_CHAT_WINDOW_ID, {
    title: goalChatWindowTitle(),
    icon: '◉',
    path: goalChatWindowPath(),
    width: 760,
    height: 640,
  })
  windows.setOpen(GOAL_CHAT_WINDOW_ID, true)
}

/** 入口按钮 / 顶栏图标：打开或从最小化恢复，并置于最前 */
function openChatWindow() {
  const item = windows.items[GOAL_CHAT_WINDOW_ID]
  if (item?.minimized) windows.restore(GOAL_CHAT_WINDOW_ID)
  else windows.setOpen(GOAL_CHAT_WINDOW_ID, true)
  windows.bringToFront(GOAL_CHAT_WINDOW_ID)
}

/** 对话是否至少成功加载过一次：最小化/关闭会卸载内容，恢复时按需补拉 */
const chatLoadedOnce = ref(false)

// 顶栏最小化图标点击（restoreSeq 自增）：窗口展开后若内容尚未加载过则补一次拉取
watch(
  () => windows.restoreSeq,
  () => {
    const item = windows.items[GOAL_CHAT_WINDOW_ID]
    if (!item || !item.open || item.minimized) return
    // 顶栏图标可能属于别的目标页，只处理当前目标的窗口
    if (item.path && item.path !== goalChatWindowPath()) return
    if (!chatLoadedOnce.value && !chatLoading.value) void loadChat({ force: true })
    else scrollChat()
  },
)

// 标题随目标名称变化；刻意不监听 bounds —— 拖拽/缩放不触发消息重新计算
watch(
  () => [goal.value?.id, goal.value?.name] as const,
  () => {
    if (!goal.value) return
    windows.updateMeta(GOAL_CHAT_WINDOW_ID, { title: goalChatWindowTitle(), path: goalChatWindowPath() })
  },
)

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

/* ---------- 长对话渲染窗口：默认只渲染最近 60 条，每次向前补 40 条 ---------- */

const CHAT_INITIAL_VISIBLE = 60
const CHAT_LOAD_STEP = 40
/** 已渲染的时间线条数（从最新往前数）；窗口下的计算只依赖它，与窗口 bounds 无关 */
const chatVisibleCount = ref(CHAT_INITIAL_VISIBLE)
/** 搜索时直接渲染全部消息，避免只搜到已渲染的部分 */
const chatTimelineVisible = computed<ChatTimelineEntry[]>(() => {
  const list = chatTimeline.value
  if (chatSearchQuery.value) return list
  const n = chatVisibleCount.value
  if (!Number.isFinite(n) || n >= list.length) return list
  return list.slice(list.length - n)
})
const chatHiddenCount = computed(() => Math.max(0, chatTimeline.value.length - chatTimelineVisible.value.length))
const chatLoadEarlierStep = computed(() => Math.min(CHAT_LOAD_STEP, chatHiddenCount.value))

/** 向前补渲染更早的消息，并保持当前阅读位置不跳动 */
function loadEarlierChat() {
  if (!chatHiddenCount.value) return
  const el = chatThreadRef.value
  const prevHeight = el ? el.scrollHeight : 0
  const prevTop = el ? el.scrollTop : 0
  chatVisibleCount.value = Math.min(chatTimeline.value.length, chatVisibleCount.value + CHAT_LOAD_STEP)
  nextTick(() => {
    const node = chatThreadRef.value
    if (!node) return
    node.scrollTop = node.scrollHeight - prevHeight + prevTop
  })
}

const followChat = ref(true)
interface ChatNote { text: string; created_at: string }
const chatNotes = ref<ChatNote[]>([])
function trackChatScroll() {
  const el = chatThreadRef.value
  // 距底 < 80px 视为仍在跟随最新消息，否则放开跟随并显示「回到最新」
  if (el) followChat.value = el.scrollHeight - el.scrollTop - el.clientHeight < 80
}

function scrollChat() {
  if (!followChat.value) return
  nextTick(() => {
    if (chatThreadRef.value) chatThreadRef.value.scrollTop = chatThreadRef.value.scrollHeight
  })
}

/** 从"回到最新"按钮恢复跟随：滚到底部后继续自动跟随新消息 */
function followToLatestChat() {
  followChat.value = true
  scrollChat()
}

function localChatTime() {
  const now = new Date()
  return new Date(now.getTime() - now.getTimezoneOffset() * 60000).toISOString().slice(0, 19).replace('T', ' ')
}

function streamSegKey(seg: StreamChatSegment, i: number) {
  return `${seg.type}-${seg.id || i}-${i}`
}

/** 流式片段按真实事件顺序追加：同类型追加文本，切换类型必须新起一段 */
function appendChatStreamDelta(type: 'reasoning' | 'text', delta: string, createdAt?: string) {
  if (!delta) return
  const list = chatStreamSegments.value
  const last = list[list.length - 1]
  if (last && last.type === type) {
    last.text = String(last.text || '') + delta
    if (!last.created_at) last.created_at = createdAt || localChatTime()
  } else {
    list.push({ type, text: delta, created_at: createdAt || localChatTime() })
  }
}

async function loadChat(opts: { force?: boolean; skipReattach?: boolean; silent?: boolean; allowWhileSending?: boolean } = {}) {
  if (!goal.value) {
    // 目标尚未加载（或加载失败）：对话没有可请求的对象，结束加载态避免一直显示“加载中”
    chatLoading.value = false
    return
  }
  if (chatSending.value && !opts.force) return
  // 周期刷新等非强制请求：已有请求在飞时直接跳过；强制刷新（发送结束/切换目标）允许立即发出并由序号丢弃旧响应
  if (!opts.force && chatReqInFlight) return
  const gid = goal.value.id
  const seq = ++chatReqSeq
  chatReqInFlight = true
  // 非静默加载（首次进入/切换目标/用户重试）：进入加载态并清除旧错误；静默轮询不打断当前显示
  if (!opts.silent) {
    chatLoading.value = true
    chatLoadError.value = ''
  }
  try {
    const res = await api.get<CoordinatorHistory>(`/goals/${gid}/coordinator/messages`)
    if (seq !== chatReqSeq) return
    if (goal.value?.id !== gid) return
    if (chatSending.value && !opts.allowWhileSending) return
    chatLoadError.value = ''
    chatLoadedOnce.value = true
    chatMessages.value = res.messages || []
    chatNotices.value = Array.isArray(res.notices) ? res.notices : []
    chatAgentReady.value = typeof res.agent_ready === 'boolean' ? res.agent_ready : null
    chatNoticePending.value = Math.max(0, Number(res.notice_pending) || 0)
    chatNoticeProcessing.value = Math.max(0, Number(res.notice_processing) || 0)
    chatPrompt.value = res.system_prompt ?? ''
    chatTools.value = res.available_tools ?? []
    chatContext.value = res.context ?? null
    chatCompression.value = res.compression ?? null
    // 待回答问题：优先取后端 pending_question，刷新后仍能恢复弹窗/横幅；旧数据回退到历史工具调用
    setChatQuestion(res.pending_question ?? pendingQuestionFromHistory(chatMessages.value))
    scrollChat()
    if (res.generating && !opts.skipReattach && !chatStreamActive) {
      // 页面刷新/重新打开时后台仍在响应：接入重连流显示实时进度
      void attachChatStream(gid)
    }
  } catch (e) {
    if (seq !== chatReqSeq) return
    if (goal.value?.id !== gid) return
    const msg = errText(e)
    // 失败记录为加载错误，不能当成“没有对话”；静默轮询失败也记录，便于恢复后清除
    chatLoadError.value = msg
    if (!opts.silent) chatError.value = msg
  } finally {
    if (seq === chatReqSeq) {
      chatReqInFlight = false
      chatLoading.value = false
    }
  }
}

/** 手动压缩协调者对话的较早上下文（流式）：摘要打字机输出；压缩期间新消息排队，完成后自动请求模型 */
async function compactCoordinatorContext() {
  const gid = goal.value?.id
  if (!gid || chatCompacting.value || chatSending.value) return
  chatRunSeq += 1
  const run = chatRunSeq
  chatActiveRun = run
  chatReconnectAbort?.abort()
  chatReconnectAbort = null
  chatStreamActive = false
  chatCompacting.value = true
  chatCompactError.value = ''
  chatCompactStreamText.value = ''
  chatError.value = ''
  let compacted = false
  let skipped = false
  let continued = false
  try {
    await streamRequest(`/goals/${gid}/coordinator/compact/stream`, {}, (ev: any) => {
      if (chatActiveRun !== run) return
      if (goal.value?.id !== gid) return
      if (ev.type === 'compaction_delta') {
        chatCompactStreamText.value += String(ev.delta || '')
        scrollChat()
        return
      }
      if (ev.type === 'compaction') {
        if (ev.compacted === false) {
          skipped = true
          chatCompactStreamText.value = ''
        } else {
          compacted = true
          // 最终摘要（模板重试后的结果 + 平台确定性追加的实时状态块）覆盖打字机草稿
          chatCompactStreamText.value = String(ev.summary || chatCompactStreamText.value || '')
        }
        scrollChat()
        return
      }
      if (ev.type === 'compaction_done') {
        chatCompactStreamText.value = ''
        chatCompacting.value = false
        if (ev.continuing) {
          continued = true
          chatSending.value = true
          chatStopping.value = false
          chatStreamSegments.value = []
          chatStreamStartedAt.value = localChatTime()
          scrollChat()
        }
        return
      }
      if (ev.type === 'error') {
        if (continued || chatSending.value) {
          const r = handleChatStreamEvent(ev, gid)
          if (r.error) chatError.value = r.error
        } else {
          chatCompactError.value = String(ev.error || '上下文压缩失败')
        }
        return
      }
      if (ev.type === 'done' && !continued) return
      handleChatStreamEvent(ev, gid)
    })
  } catch (e) {
    if (chatActiveRun === run) chatCompactError.value = errText(e)
  } finally {
    if (chatActiveRun === run) {
      chatActiveRun = 0
      chatCompacting.value = false
      chatSending.value = false
      chatStreamSegments.value = []
      chatStreamStartedAt.value = ''
      chatCompactStreamText.value = ''
      await loadChat({ force: true, silent: true, skipReattach: true, allowWhileSending: true })
      // 压缩成功后摘要已变化：摘要面板打开时顺带刷新，避免展示旧摘要
      if (chatSummaryOpen.value && goal.value?.id === gid) void loadChatSummary()
      if (!chatCompactError.value && !chatError.value) {
        if (skipped) ElMessage.info('没有可压缩的较早对话')
        else if (compacted) ElMessage.success('已压缩较早的上下文')
      }
    }
  }
}

/** 顶部压缩面板的「立即压缩」：与 ContextMeter 一样先确认，再复用同一压缩流程 */
async function confirmCompactCoordinatorContext() {
  if (chatCompacting.value || !chatContext.value) return
  try {
    await ElMessageBox.confirm(
      '将把较早对话压缩为摘要，原文仍保留在历史记录中。',
      '立即压缩',
      { confirmButtonText: '立即压缩', cancelButtonText: '取消', type: 'info' },
    )
  } catch {
    // 用户取消确认
    return
  }
  await compactCoordinatorContext()
}

/** 导出协调者对话为 Markdown：下载文件并提示，不修改消息/搜索/流式状态 */
async function exportChat() {
  const gid = goal.value?.id
  if (!gid || chatExporting.value || !canExportChat.value) return
  chatExporting.value = true
  chatExportError.value = ''
  try {
    const res = await exportCoordinatorChat(gid)
    if (goal.value?.id !== gid) return
    if (!res || typeof res.content !== 'string') throw new Error('导出结果为空')
    downloadTextFile(res.filename || `goal-${gid}-coordinator-chat.md`, res.content)
    ElMessage.success('已导出对话')
  } catch (e) {
    if (goal.value?.id === gid) chatExportError.value = errText(e)
  } finally {
    chatExporting.value = false
  }
}

/** 对话加载失败后的“重新加载”：强制发起请求，绕过节流/在飞跳过 */
function reloadChat() {
  void loadChat({ force: true })
}

/** 周期刷新对话与平台事件：文档隐藏或正在发送/已有请求在飞时跳过，失败不打断当前对话 */
function refreshChatSilently() {
  if (!goal.value || document.hidden || chatSending.value) return
  void loadChat({ silent: true })
}

function onChatKeydown(e: KeyboardEvent) {
  if (e.key === 'Enter' && !e.shiftKey && !e.isComposing) {
    e.preventDefault()
    sendChat()
  }
}

function clearChatQueuedFlags() {
  chatMessages.value = chatMessages.value.map((m) =>
    m.queued || m.pending || m.status === 'queued' || m.status === 'running'
      ? { ...m, pending: false, queued: false, status: m.status === 'queued' || m.status === 'running' ? 'sent' : m.status }
      : m,
  )
}

/** 历史 DTO 的 status：兼容 queued/running，同时避免与 queued/pending 标记重复显示 */
function msgQueued(m: ChatMessage): boolean {
  return !!m.queued || String(m.status || '') === 'queued'
}

function msgPending(m: ChatMessage): boolean {
  return !!m.pending || String(m.status || '') === 'running'
}

function markChatUserDelivered(content: string) {
  const idx = chatMessages.value.findIndex((m) => m.role === 'user' && m.queued && m.content === content)
  if (idx >= 0) {
    const item = chatMessages.value[idx]
    chatMessages.value.splice(idx, 1, { ...item, pending: false, queued: false, status: 'sent' })
    return
  }
  if (content) chatMessages.value = [...chatMessages.value, { id: null, created_at: localChatTime(), role: 'user', content, tools: [] }]
}

/** 追加带日期的对话提示（重启续跑 / 中断 / 压缩 / 反馈共用） */
function appendChatNote(text: string, createdAt?: string) {
  chatNotes.value = [...chatNotes.value.slice(-9), { text, created_at: createdAt || localChatTime() }]
  scrollChat()
}

/** 服务重启中断：先刷新已落库历史，再清空流式状态，避免停在半截或永久生成中 */
async function finishChatInterrupted(gid: number, content: string, createdAt?: string) {
  if (goal.value?.id !== gid) return
  appendChatNote(content, createdAt)
  // 本轮流作废：后续事件与发送收尾不再重复处理
  chatActiveRun = 0
  await loadChat({ force: true, skipReattach: true, silent: true, allowWhileSending: true })
  if (goal.value?.id !== gid) return
  chatStreamSegments.value = []
  chatStreamStartedAt.value = ''
  chatSending.value = false
  chatStopping.value = false
  scrollChat()
}

// POST 流与刷新后的重连 GET 流共用同一套事件处理逻辑
function handleChatStreamEvent(ev: any, gid: number): { done?: boolean; doneMsg?: any; error?: string; idle?: boolean; interrupted?: boolean } {
  if (goal.value?.id !== gid) return {}
  const evTime = typeof ev.created_at === 'string' && ev.created_at ? ev.created_at : undefined
  if (ev.type === 'reasoning') {
    appendChatStreamDelta('reasoning', String(ev.delta ?? ev.text ?? ''), evTime)
    scrollChat()
  } else if (ev.type === 'text') {
    appendChatStreamDelta('text', String(ev.text ?? ev.delta ?? ''), evTime)
    scrollChat()
  } else if (ev.type === 'tool_call') {
    const id = String(ev.id ?? `tool-${chatStreamSegments.value.length}`)
    chatStreamSegments.value.push({
      type: 'tool', id, name: String(ev.name || 'tool'), argsText: describeChatToolArgs(ev), status: 'running', summary: '',
      purpose: String(ev.purpose || ev.arguments?.purpose || '').trim(),
      args: ev.arguments && typeof ev.arguments === 'object' ? ev.arguments : undefined,
      created_at: evTime || localChatTime(),
    })
    scrollChat()
  } else if (ev.type === 'tool_result') {
    const id = String(ev.id ?? '')
    const t = [...chatStreamSegments.value].reverse().find((x) => x.type === 'tool' && String(x.id || '') === id)
    if (t) {
      t.status = ev.ok === false ? 'warn' : 'ok'
      t.ok = ev.ok !== false
      t.summary = ev.summary || ''
      if (ev.args && typeof ev.args === 'object') t.args = ev.args
      if (typeof ev.output === 'string') t.output = ev.output
      if (!t.purpose) t.purpose = String(ev.purpose || '').trim()
    }
  } else if (ev.type === 'compaction_delta') {
    chatCompacting.value = true
    chatCompactStreamText.value += String(ev.delta || '')
    scrollChat()
  } else if (ev.type === 'compaction' && ev.manual) {
    if (ev.compacted === false) {
      chatCompactStreamText.value = ''
    } else {
      chatCompacting.value = true
      chatCompactStreamText.value = String(ev.summary || chatCompactStreamText.value || '')
    }
    scrollChat()
  } else if (ev.type === 'compaction_done') {
    chatCompactStreamText.value = ''
    chatCompacting.value = false
    if (ev.continuing) {
      chatSending.value = true
      chatStopping.value = false
      chatStreamSegments.value = []
      chatStreamStartedAt.value = localChatTime()
      scrollChat()
    }
  } else if (ev.type === 'compaction' || ev.type === 'feedback') {
    const label = ev.type === 'compaction' ? '上下文压缩' : '实验反馈'
    chatNotes.value = [...chatNotes.value.slice(-9), { text: label + ' · ' + (ev.text || ev.content || ev.summary || '已收到'), created_at: evTime || localChatTime() }]
    scrollChat()
  } else if (ev.type === 'user_message') {
    markChatUserDelivered(String(ev.content || ''))
    scrollChat()
  } else if (ev.type === 'stopped') {
    chatStopping.value = false
    scrollChat()
  } else if (ev.type === 'question') {
    // 协调者调用 ask_user：本轮已结束，等待用户回答
    setChatQuestion(ev)
    scrollChat()
  } else if (ev.type === 'done') {
    chatStopping.value = false
    clearChatQueuedFlags()
    if (ev.pending_question) setChatQuestion(ev.pending_question)
    return { done: true, doneMsg: ev.message }
  } else if (ev.type === 'error') {
    chatStopping.value = false
    return { error: ev.error || '对话失败' }
  } else if (ev.type === 'resumed') {
    // 服务重启后已自动续跑：显示提示并保持生成态，继续接收后续 text / tool_* 事件
    appendChatNote(String(ev.text || '服务重启，正在继续上一轮'), evTime)
    if (!chatSending.value) {
      chatSending.value = true
      chatStreamStartedAt.value = chatStreamStartedAt.value || localChatTime()
    }
  } else if (ev.type === 'interrupted') {
    // 服务重启导致本轮中断：刷新已落库内容后再结束生成态
    void finishChatInterrupted(gid, String(ev.text || '服务重启，本轮已中断'), evTime)
    return { interrupted: true }
  } else if (ev.type === 'idle') {
    return { idle: true }
  }
  return {}
}

function openStopDialog() {
  stopCode.value = 'direction'
  stopNote.value = ''
  stopError.value = ''
  stopBusy.value = false
  stopOpen.value = true
}

async function confirmStop() {
  if (!goal.value) return
  const gid = goal.value.id
  const note = stopNote.value.trim()
  if (stopCode.value === 'other' && !note) {
    stopError.value = '请填写停止原因'
    return
  }
  const label = STOP_REASONS.find((r) => r.code === stopCode.value)?.label || '用户主动停止'
  stopBusy.value = true
  stopError.value = ''
  try {
    const res = await api.post<{ ok: boolean; active: boolean }>(`/goals/${gid}/coordinator/stop`, {
      reason_code: stopCode.value,
      reason_label: label,
      note,
    })
    if (goal.value?.id !== gid) return
    stopOpen.value = false
    if (res?.active) {
      chatStopping.value = true
      ElMessage.success('已请求停止，本轮会在当前步骤结束后停止')
    } else {
      ElMessage.info('本轮已经结束，无需停止')
    }
  } catch (e) {
    stopError.value = errText(e)
  } finally {
    stopBusy.value = false
  }
}

async function sendChat() {
  if (!goal.value) return
  const text = chatInput.value.trim()
  if (!text) return
  // 直接作答/发新消息都视为已回应提问：本地先清空，后端在新一轮入口也会清空
  if (chatQuestion.value) clearChatQuestion()
  if (chatSending.value || chatCompacting.value) {
    await queueChatMessage(text)
    return
  }
  await submitChat(text)
}

async function queueChatMessage(text: string) {
  if (!goal.value) return
  const gid = goal.value.id
  chatError.value = ''
  try {
    const res = await api.post<{ ok: boolean; active: boolean; queued: number }>(
      `/goals/${gid}/coordinator/messages/queue`,
      { text },
    )
    if (goal.value?.id !== gid) return
    if (res?.active) {
      chatInput.value = ''
      chatMessages.value = [...chatMessages.value, { id: null, created_at: localChatTime(), role: 'user', content: text, tools: [], pending: true, queued: true }]
      scrollChat()
      return
    }
    // 当前没有进行中的轮次：回退为普通流式发送
    chatInput.value = ''
    await submitChat(text)
  } catch (e) {
    const msg = errText(e)
    chatError.value = msg
    if (msg.includes('AGENT_NOT_CONFIGURED')) {
      ElMessage.warning('请先完成个人 Agent 配置，再与协调者对话')
      ui.openSettings('config')
    }
  }
}

interface ChatStreamOutcome {
  failed: string
  doneMsg: any
  interrupted: boolean
  eofNoDone: boolean
}

/**
 * 协调者对话的 POST SSE 流共享执行器（发送新消息 / 编辑最后一条用户消息后重发）：
 * 统一处理流式事件、生成态、错误回填与结束后刷新历史。
 */
async function runChatStream(
  gid: number,
  path: string,
  body: any,
  opts: { prepare?: () => void; appendUserText?: string; onTransportError?: () => void } = {},
): Promise<ChatStreamOutcome | null> {
  if (!goal.value) return null
  chatRunSeq += 1
  const run = chatRunSeq
  chatActiveRun = run
  chatReconnectAbort?.abort()
  chatReconnectAbort = null
  chatStreamActive = false
  chatSending.value = true
  chatStopping.value = false
  chatError.value = ''
  chatStreamSegments.value = []
  chatStreamStartedAt.value = localChatTime()
  opts.prepare?.()
  if (opts.appendUserText !== undefined) {
    chatMessages.value = [...chatMessages.value, { id: null, created_at: localChatTime(), role: 'user', content: opts.appendUserText, tools: [] }]
  }
  scrollChat()
  let failed = ''
  let doneMsg: any = null
  let interrupted = false
  try {
    await streamRequest(path, body, (ev) => {
      if (chatActiveRun !== run) return
      const r = handleChatStreamEvent(ev, gid)
      if (r.done) doneMsg = r.doneMsg
      if (r.error) failed = r.error
      if (r.interrupted) interrupted = true
    })
  } catch (e) {
    if (chatActiveRun !== run) return null
    failed = errText(e)
    opts.onTransportError?.()
    if (failed.includes('AGENT_NOT_CONFIGURED')) {
      ElMessage.warning('请先完成个人 Agent 配置，再与协调者对话')
      ui.openSettings('config')
    }
  }
  if (chatActiveRun !== run) return null
  chatActiveRun = 0
  const eofNoDone = !failed && !doneMsg && !interrupted
  if (goal.value?.id === gid) {
    chatSending.value = false
    chatStreamSegments.value = []
    chatStreamStartedAt.value = ''
    if (failed) {
      chatError.value = failed
      clearChatQueuedFlags()
    }
    await loadChat({ force: true, skipReattach: true })
    if (!failed && !chatMessages.value.some((m) => m.role === 'assistant' && m.content === (doneMsg?.content || ''))) {
      // 后台保存尚未反映到列表时，先保留本地助手回复
      const content = doneMsg?.content || ''
      if (content) {
        chatMessages.value = [...chatMessages.value, {
          id: null,
          created_at: doneMsg?.created_at || localChatTime(),
          role: 'assistant',
          content,
          reasoning: doneMsg?.reasoning || '',
          tools: doneMsg?.tools || [],
          segments: Array.isArray(doneMsg?.segments) ? doneMsg.segments : undefined,
          pending: true,
        }]
      }
    }
    // SSE 在服务重启时可能直接 EOF（无 done）：历史已刷新，明确提示避免静默
    if (eofNoDone) appendChatNote('连接中断，已刷新历史', localChatTime())
  } else {
    chatSending.value = false
    chatStreamStartedAt.value = ''
  }
  return { failed, doneMsg, interrupted, eofNoDone }
}

async function submitChat(text: string) {
  if (!goal.value) return
  const gid = goal.value.id
  chatInput.value = ''
  await runChatStream(gid, `/goals/${gid}/coordinator/messages/stream`, { text }, {
    appendUserText: text,
    onTransportError: () => {
      chatInput.value = text
    },
  })
}

/** 保存最后一条用户消息的编辑并重新发送：乐观替换正文、移除旧回复，再走同一套 SSE 流 */
async function saveEditMessage() {
  if (!goal.value || editSaving.value) return
  const text = editText.value.trim()
  const targetId = editingMsgId.value
  if (!text || targetId === null) return
  if (chatSending.value) return
  const gid = goal.value.id
  const idx = chatMessages.value.findIndex((m) => m.id === targetId)
  if (idx < 0 || chatMessages.value[idx].role !== 'user') {
    editError.value = '找不到要编辑的用户消息'
    return
  }
  editSaving.value = true
  editError.value = ''
  // 乐观更新：替换该消息正文，并移除其后旧的助手/系统/反馈回复
  const next: ChatMessage[] = []
  chatMessages.value.forEach((m, i) => {
    if (i < idx) next.push(m)
    else if (i === idx) next.push({ ...m, content: text })
    else if (!['assistant', 'system', 'feedback'].includes(String(m.role || ''))) next.push(m)
  })
  chatMessages.value = next
  editingMsgId.value = null
  editText.value = ''
  scrollChat()
  const outcome = await runChatStream(gid, `/goals/${gid}/coordinator/messages/${targetId}/edit-resend`, { text })
  editSaving.value = false
  if (!outcome || !outcome.failed) return
  if (goal.value?.id !== gid) return
  editError.value = outcome.failed
  // 失败时恢复编辑态并保留用户输入，便于修改/重试（消息仍在时显示在气泡位置）
  if (chatMessages.value.some((m) => m.id === targetId && m.role === 'user')) {
    editingMsgId.value = targetId
    editText.value = text
  }
}

// 页面刷新后后台仍在生成：GET 重连流会从头重放事件并继续实时推送，直到 done
async function attachChatStream(gid: number) {
  if (!goal.value || goal.value.id !== gid || chatStreamActive || chatSending.value) return
  chatRunSeq += 1
  const run = chatRunSeq
  chatActiveRun = run
  chatStreamActive = true
  chatSending.value = true
  chatStopping.value = false
  chatStreamSegments.value = []
  chatStreamStartedAt.value = localChatTime()
  const ctrl = new AbortController()
  chatReconnectAbort = ctrl
  let failed = ''
  let doneMsg: any = null
  // 若排队消息已被后台持久化在最后一条助手消息之后，重放 user_message 时不再重复追加
  const baseMessages = chatMessages.value.slice()
  const claimedTail = new Set<number>()
  const existingTailUser = (content: string) => {
    if (!content) return false
    let lastAssistant = -1
    for (let i = baseMessages.length - 1; i >= 0; i--) {
      if (baseMessages[i]?.role === 'assistant') {
        lastAssistant = i
        break
      }
    }
    for (let i = baseMessages.length - 1; i > lastAssistant; i--) {
      const m = baseMessages[i]
      if (!claimedTail.has(i) && m?.role === 'user' && String(m.content || '') === content) {
        claimedTail.add(i)
        return true
      }
    }
    return false
  }
  try {
    await streamGet(
      `/goals/${gid}/coordinator/stream`,
      (ev: any) => {
        if (chatActiveRun !== run) return
        if (goal.value?.id !== gid) return
        if (ev.type === 'user_message' && existingTailUser(String(ev.content || ''))) {
          scrollChat()
          return
        }
        const r = handleChatStreamEvent(ev, gid)
        if (r.done) doneMsg = r.doneMsg
        if (r.error) failed = r.error
      },
      { signal: ctrl.signal },
    )
  } catch (e) {
    if (chatActiveRun === run && !ctrl.signal.aborted) failed = errText(e)
  }
  if (chatReconnectAbort === ctrl) chatReconnectAbort = null
  if (chatActiveRun !== run) return
  chatActiveRun = 0
  chatStreamActive = false
  if (ctrl.signal.aborted) return
  if (goal.value?.id !== gid) {
    chatSending.value = false
    chatStreamSegments.value = []
    chatStreamStartedAt.value = ''
    return
  }
  chatSending.value = false
  chatStreamSegments.value = []
  chatStreamStartedAt.value = ''
  if (failed) {
    chatError.value = failed
    clearChatQueuedFlags()
  }
  await loadChat({ force: true, skipReattach: true })
  if (goal.value?.mine) void loadSubagentList(true)
  if (!failed) {
    const content = doneMsg?.content || ''
    if (content && !chatMessages.value.some((m) => m.role === 'assistant' && m.content === content)) {
      chatMessages.value = [...chatMessages.value, { id: null, created_at: localChatTime(), role: 'assistant', content, reasoning: doneMsg?.reasoning || '', tools: doneMsg?.tools || [], pending: true }]
    }
  }
}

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
  chatReconnectAbort?.abort()
  chatReconnectAbort = null
  chatRunSeq += 1
  chatActiveRun = 0
  chatStreamActive = false
  chatSending.value = false
  chatMessages.value = []
  clearChatSearch()
  chatNotices.value = []
  chatNoticePending.value = 0
  chatNoticeProcessing.value = 0
  chatAgentReady.value = null
  chatPrompt.value = ''
  chatTools.value = []
  chatContext.value = null
  chatCompression.value = null
  auditEvents.value = []
  auditTotal.value = 0
  auditOffset.value = 0
  auditStatus.value = ''
  auditQuery.value = ''
  auditError.value = ''
  auditSeq += 1
  goalEventsView.value = 'timeline'
  auditLoaded = false
  chatError.value = ''
  chatCompacting.value = false
  chatCompactError.value = ''
  chatCompactStreamText.value = ''
  chatExporting.value = false
  chatExportError.value = ''
  chatSummaryOpen.value = false
  chatSearchOpen.value = false
  chatToolsOpen.value = false
  chatPromptOpen.value = false
  chatCompressionOpen.value = false
  chatContextOpen.value = false
  chatSummaryLoading.value = false
  chatSummaryError.value = ''
  chatSummary.value = null
  chatSummarySeq += 1
  clearLlmPollTimer()
  llmDialogOpen.value = false
  llmDialogToken += 1
  llmDialogQuery = null
  llmDialogGid = null
  llmDialogLoading.value = false
  llmDialogError.value = ''
  llmDialogRequests.value = []
  llmDialogLive.value = false
  llmDialogEmptyText.value = ''
  editingMsgId.value = null
  editText.value = ''
  editError.value = ''
  editSaving.value = false
  chatLoading.value = true
  chatLoadError.value = ''
  chatInput.value = ''
  chatStreamSegments.value = []
  chatStreamStartedAt.value = ''
  clearChatQuestion()
  chatQuestionSubmitting.value = false
  agentOpen.value = false
  agentExp.value = null
  agentSerial.value = null
  followChat.value = true
  chatVisibleCount.value = CHAT_INITIAL_VISIBLE
  chatLoadedOnce.value = false
  chatNotes.value = []
  tab.value = 'graph'
  mode.value = 'focus'
  resetSubagentListState()
  subagentOpen.value = false
  subagentId.value = null
  await loadGoal(true)
  if (goal.value) syncGoalChatWindow()
  if (goal.value) syncDirectorWindow()
  if (goal.value?.mine) {
    void loadSubagentList()
  }
  void loadStrategy()
  void loadChat({ force: true })
  await loadGraph()
  void loadProjectMode()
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

/** 下拉选择具体 GPU 后加一个槽位 */
function onPickSlot(device: string) {
  void changeConcurrency(1, device)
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
  if (detail?.type === 'goal.chat') loadChat()
}

onMounted(() => {
  init()
  timer = window.setInterval(() => {
    if (!document.hidden && !reportOpen.value && !agentOpen.value && !subagentOpen.value && !reviewOpen.value && !reviseOpen.value && !datasetOpen.value && !editOpen.value && !guideOpen.value) {
      loadGoal()
      loadGraph()
    }
  }, 2200)
  chatTimer = window.setInterval(() => {
    if (!document.hidden && !chatSending.value && chatMessages.value.some((m) => m.pending)) loadChat()
  }, 1500)
  chatRefreshTimer = window.setInterval(() => {
    refreshChatSilently()
  }, CHAT_REFRESH_MS)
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
  ui.setRunningChat(runningKey.value, false)
  subagentListUnmounted = true
  stopSubagentListTimer()
  subagentListSeq += 1
  stopStrategyPolling()
  clearLlmPollTimer()
  llmDialogToken += 1
  llmDialogOpen.value = false
  if (timer) window.clearInterval(timer)
  if (chatTimer) window.clearInterval(chatTimer)
  if (chatRefreshTimer) window.clearInterval(chatRefreshTimer)
  chatRunSeq += 1
  chatActiveRun = 0
  chatReconnectAbort?.abort()
  chatReconnectAbort = null
  window.removeEventListener('orbit:event', onEvent)
  windows.unregister(GOAL_CHAT_WINDOW_ID)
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
.chat-header-actions { display: flex; align-items: center; gap: 4px; flex: 0 1 auto; min-width: 0; max-width: 62vw; overflow-x: auto; padding-bottom: 1px; scrollbar-width: thin; }
.chat-header-actions::-webkit-scrollbar { height: 4px; }
.chat-header-btn { flex: 0 0 auto; white-space: nowrap; padding: 1px 6px; font-size: 11.5px; line-height: 1.6; }
.chat-info { margin-top: 10px; padding: 6px 12px; background: #f5f8fd; border-radius: 10px; font-size: 13px; overflow-wrap: anywhere; }
.chat-info-panel { margin-top: 8px; }
.chat-info-head { display: flex; align-items: center; justify-content: space-between; gap: 8px; color: #32588c; }
.chat-info-head .small { flex: 0 0 auto; }
.chat-info summary { cursor: pointer; color: #32588c; padding: 5px 0; }
.chat-info pre { max-height: 30vh; overflow: auto; margin: 6px 0; line-height: 1.65; }
.coord-metrics { margin-top: 10px; min-width: 0; }
.chat-ask-questions { margin: 6px 0 0; padding-left: 18px; font-size: 12.5px; color: #1c2f4a; }
.chat-ask-questions li { margin: 2px 0; }
.chat-ask-questions b { font-weight: 600; }
.coord-compression { margin-top: 6px; padding: 7px 10px; border: 1px solid #e2e9f4; border-radius: 10px; background: #fbfdff; font-size: 12px; color: #42546c; }
.coord-compression-head { display: flex; flex-wrap: wrap; align-items: center; gap: 6px 10px; }
.coord-compression-head b { font-size: 12px; color: #1c2f4a; }
.coord-compression-status { color: #52657d; overflow-wrap: anywhere; }
.coord-compression-status.compacted { color: #8a5a00; background: #fff6e0; border: 1px solid #f0d49a; border-radius: 999px; padding: 1px 8px; font-size: 11.5px; line-height: 1.6; }
.coord-compression-status.context-level-warn { color: #92400e; }
.coord-compression-status.context-level-critical { color: #b91c1c; }
.coord-compression-details { margin-top: 5px; }
.coord-compression-details summary { cursor: pointer; color: #32588c; font-size: 12px; }
.coord-compression-details pre { margin: 5px 0 0; max-height: 200px; overflow: auto; background: #f7faff; border: 1px solid #e2e9f4; border-radius: 8px; padding: 8px; font-size: 11.5px; line-height: 1.55; white-space: pre-wrap; word-break: break-word; }
.chat-info pre { white-space: pre-wrap; font: inherit; }
.who time { margin-inline-start: 8px; font-weight: 400; font-size: 12px; white-space: nowrap; }
.bubble-wrap { display: flex; flex-direction: column; gap: 3px; }
.seg-time { align-self: flex-start; font-size: 11.5px; color: #7e8ea3; white-space: nowrap; }
.tool-card .seg-time { margin-inline-start: auto; flex: none; }
.chat-note { display: flex; align-items: baseline; gap: 8px; margin: 0 0 8px; font-size: 12.5px; line-height: 1.6; }
.chat-note time { flex: none; font-size: 11.5px; color: #7e8ea3; white-space: nowrap; }
.chat-note-text { min-width: 0; overflow-wrap: anywhere; }
.conversation { display: flex; flex-direction: column; height: 100%; min-height: 0; }
.conversation .composer { flex: none; }
.goal-chat-thread { flex: 1; min-height: 0; margin-top: 10px; overflow-y: auto; border: 1px solid #e2e9f4; border-radius: 12px; }
/* 离屏消息跳过布局与绘制：长对话只为可见区域付渲染成本 */
.goal-chat-thread .msg.chat-cv,
.goal-chat-thread .chat-event.chat-cv { content-visibility: auto; contain-intrinsic-size: auto 80px; }
.chat-load-earlier { display: flex; justify-content: center; margin: 0 0 10px; }
.chat-back-latest { flex: none; margin-top: 6px; }
.goal-chat-entry { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 8px 16px; margin-bottom: 12px; padding: 11px 14px; border: 1px solid #e2e9f4; border-radius: 12px; background: #fbfdff; }
.goal-chat-entry-text { display: flex; flex-direction: column; gap: 2px; min-width: 0; }
.goal-chat-entry-text b { color: #1c2f4a; }
@media (max-width: 767px) { .goal-chat-entry { align-items: flex-start; } }
.chat-search { margin-top: 8px; }
.chat-search-bar { display: flex; flex-wrap: wrap; align-items: center; gap: 6px; }
.chat-search-input { flex: 1 1 180px; min-width: 0; max-width: 320px; padding: 4px 9px; border: 1px solid #d9e2ee; border-radius: 8px; font: inherit; font-size: 12.5px; background: #fff; }
.chat-search-input:focus { outline: none; border-color: #8fb0e6; box-shadow: 0 0 0 2px rgba(61, 107, 234, 0.12); }
.chat-search-count { font-size: 12px; color: #52657d; white-space: nowrap; }
.chat-search-results { list-style: none; margin: 6px 0 0; padding: 0; max-height: 150px; overflow-y: auto; border: 1px solid #e2e9f4; border-radius: 10px; background: #fbfdff; }
.chat-search-results li + li { border-top: 1px solid #eef3f9; }
.chat-search-results li.active { background: #f1f6ff; }
.chat-search-result { display: flex; flex-wrap: wrap; align-items: baseline; gap: 4px 8px; width: 100%; padding: 5px 9px; border: 0; background: transparent; text-align: left; cursor: pointer; font: inherit; font-size: 12px; color: #33475f; }
.chat-search-result-meta { flex: none; color: #6b7c93; font-size: 11.5px; }
.chat-search-snippet { min-width: 0; overflow-wrap: anywhere; }
.chat-search-mark { background: #ffe58f; color: inherit; padding: 0 1px; border-radius: 2px; }
.msg.chat-search-hit, .chat-event.chat-search-hit { box-shadow: inset 3px 0 0 #f0c040; }
.msg.chat-search-current { box-shadow: inset 3px 0 0 #3d6bea; background: #f5f9ff; border-radius: 8px; }
.agent-missing { margin: 8px 2px 12px; padding: 8px 12px; border: 1px solid #f0d49a; border-radius: 10px; background: #fff8e8; color: #8a5a00; font-size: 12.5px; line-height: 1.6; }
.chat-event { margin: 0 0 12px; padding: 7px 11px; border: 1px dashed #d5dff0; border-left: 3px solid #8a9bb5; border-radius: 10px; background: #f7f9fc; color: #33475f; font-size: 12.5px; }
.chat-event-head { display: flex; align-items: center; flex-wrap: wrap; gap: 6px; margin-bottom: 4px; }
.chat-event-tag { font-size: 11px; font-weight: 600; color: #52657d; letter-spacing: .3px; }
.chat-event-status { display: inline-flex; align-items: center; padding: 0 7px; border-radius: 999px; border: 1px solid #d9e2ee; background: #eef2f8; color: #52657d; font-size: 11px; line-height: 1.7; }
.chat-event-head time { margin-left: auto; font-size: 11px; color: #7e8ea3; white-space: nowrap; }
.chat-event-text { white-space: pre-wrap; overflow-wrap: anywhere; line-height: 1.6; }
.chat-event.event-queued { border-left-color: #d99a1f; background: #fffaf0; }
.chat-event.event-queued .chat-event-status { border-color: #f0d49a; background: #fff3d6; color: #8a5a00; }
.chat-event.event-processing { border-left-color: #3d6bea; background: #f3f7ff; }
.chat-event.event-processing .chat-event-status { border-color: #c9dcff; background: #e3edff; color: #2455cc; }
.chat-event.event-replied { border-left-color: #1f9d6b; background: #f1fbf6; }
.chat-event.event-replied .chat-event-status { border-color: #bfe8d8; background: #e3f6ec; color: #0b7a58; }
.chat-event.event-merged { border-left-color: #7a5bd6; background: #f7f4ff; }
.chat-event.event-merged .chat-event-status { border-color: #d6c9fb; background: #eee8ff; color: #5738b8; }
.chat-event.event-recorded { border-left-color: #93a3b8; background: #f7f9fc; }
.chat-event.event-recorded .chat-event-status { border-color: #d9e2ee; background: #eef2f8; color: #52657d; }
.chat-event.event-unfinished { border-left-color: #b0322c; background: #fff5f4; }
.chat-event.event-unfinished .chat-event-status { border-color: #f3c9c4; background: #ffe9e7; color: #b0322c; }
.tool-card .subagent-open-btn { flex: none; }
.subagent-tool-list { flex-basis: 100%; width: 100%; margin: 4px 0 0; padding: 0 0 0 4px; list-style: none; display: flex; flex-direction: column; gap: 3px; }
.subagent-tool-list li { display: flex; align-items: center; flex-wrap: wrap; gap: 4px; font-size: 12px; }
.goal-subagents-panel .subagent-list-alert { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.subagent-list { display: flex; flex-direction: column; gap: 6px; }
.subagent-list-item { border: 1px solid #e2e9f4; border-radius: 10px; background: #fbfdff; }
.subagent-list-item.active { border-color: #c9dcff; background: #f4f8ff; }
.subagent-list-open { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 4px 10px; width: 100%; padding: 7px 10px; border: 0; background: transparent; text-align: left; cursor: pointer; font: inherit; color: #33475f; }
.subagent-list-open:hover { background: #eef4ff; border-radius: 10px; }
.subagent-list-head { display: flex; flex-wrap: wrap; align-items: center; gap: 6px; min-width: 0; }
.subagent-list-id { color: #52657d; font-size: 12px; }
.subagent-list-title { color: #1c2f4a; font-size: 13px; overflow-wrap: anywhere; }
.subagent-list-tag { display: inline-flex; align-items: center; padding: 0 8px; border-radius: 999px; border: 1px solid #d9e2ee; background: #eef2f8; color: #52657d; font-size: 11px; line-height: 1.7; white-space: nowrap; }
.subagent-list-mode { border-color: #d6c9fb; background: #f1ecff; color: #5738b8; }
.subagent-list-tag.subagent-status-running { border-color: #c9dcff; background: #e3edff; color: #2455cc; }
.subagent-list-tag.subagent-status-interrupted { border-color: #f0d49a; background: #fff3d6; color: #8a5a00; }
.subagent-list-tag.subagent-status-done { border-color: #bfe8d8; background: #e3f6ec; color: #0b7a58; }
.subagent-list-tag.subagent-status-failed { border-color: #f3c9c4; background: #ffe9e7; color: #b0322c; }
.subagent-list-tag.subagent-status-stopped { border-color: #d9e2ee; background: #eef2f8; color: #52657d; }
.subagent-list-meta { display: flex; flex-wrap: wrap; align-items: center; gap: 4px 10px; }
.tool-card .tool-details { flex-basis: 100%; width: 100%; border-top: 1px dashed #d8e4fb; padding-top: 6px; margin-top: 2px; }
.tool-card .tool-details summary { cursor: pointer; color: #32588c; font-size: 11px; }
.tool-detail-block { margin-top: 6px; }
.tool-detail-block small { display: block; color: #6b7c93; margin-bottom: 2px; }
.tool-detail-block pre { margin: 0; max-height: 220px; overflow: auto; background: #f7faff; border: 1px solid #e2e9f4; border-radius: 8px; padding: 8px; font-size: 11px; line-height: 1.55; white-space: pre-wrap; word-break: break-word; }
.workbench {
  display: block;
}
.workbench > div { min-width: 0; overflow-wrap: anywhere; }
.conversation .between { flex-wrap: wrap; gap: 6px; }
.conversation .thread { overscroll-behavior: contain; }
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
.stepper { display: inline-flex; align-items: center; gap: 4px; }
.slot-choice-label { font-size: 13px; }
.slot-choice-count { margin-left: 12px; color: var(--el-text-color-secondary, #909399); font-size: 12px; }
.stepper b { min-width: 18px; text-align: center; font-size: 13px; }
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
