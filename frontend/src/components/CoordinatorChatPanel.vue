<template>
  <div :id="isDefault ? 'goal-conversation' : undefined" class="conversation" data-testid="goal-chat-tab" :data-session-id="sessionId ?? undefined">
    <div v-if="!headerTargetEl" class="chat-header-actions-gate" :data-goal="goalId" @click.capture="onHeaderActionClick">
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
                      data-testid="goal-chat-todos-toggle"
                      :aria-expanded="chatTodosOpen"
                      :title="chatTodosOpen ? '收起协调者待办' : '查看协调者待办'"
                      @click="toggleChatPanel('todos')"
                    >待办</button>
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
    </div>
    <Teleport v-if="headerTargetEl" :to="headerTargetEl">
      <div class="chat-header-actions-gate" :data-goal="goalId" @click.capture="onHeaderActionClick">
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
                        data-testid="goal-chat-todos-toggle"
                        :aria-expanded="chatTodosOpen"
                        :title="chatTodosOpen ? '收起协调者待办' : '查看协调者待办'"
                        @click="toggleChatPanel('todos')"
                      >待办</button>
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
      </div>
    </Teleport>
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
      <div v-if="chatTodosOpen" class="chat-info chat-info-panel" data-testid="goal-chat-todos">
        <div class="chat-info-head">
          <span>协调者待办 · <span data-testid="goal-chat-todos-progress">{{ chatTodosProgressText }}</span></span>
          <button type="button" class="small" title="收起协调者待办" @click="toggleChatPanel('todos')">收起</button>
        </div>
        <div v-if="chatTodosLoading && !chatTodos.length" class="muted" data-testid="goal-chat-todos-loading">加载中…</div>
        <div
          v-else-if="chatTodosError && !chatTodos.length"
          class="failure-box"
          role="alert"
          data-testid="goal-chat-todos-error"
        >
          <span>待办加载失败：{{ chatTodosError }}</span>
          <button type="button" class="small" data-testid="goal-chat-todos-retry" :disabled="chatTodosLoading" @click="loadChatTodos()">重试</button>
        </div>
        <ul v-else-if="chatTodos.length" class="chat-todo-list" data-testid="goal-chat-todo-list">
          <li
            v-for="t in chatTodos"
            :key="t.id"
            class="chat-todo-item"
            :class="'is-' + t.status"
            :data-testid="'goal-chat-todo-item-' + t.id"
          >
            <span class="chat-todo-mark" aria-hidden="true">{{ t.status === 'done' ? '[✓]' : t.status === 'cancelled' ? '[×]' : '[ ]' }}</span>
            <span class="chat-todo-content">{{ t.content }}</span>
            <time class="chat-todo-time muted">{{ t.updated_at }}</time>
          </li>
        </ul>
        <p v-else class="muted" data-testid="goal-chat-todos-empty">协调者暂无待办事项</p>
        <small v-if="chatTodosError && chatTodos.length" class="muted" data-testid="goal-chat-todos-stale">
          刷新失败：{{ chatTodosError }}
        </small>
      </div>
      <div v-if="chatPromptOpen && chatPrompt.trim()" :key="goalId" class="chat-info chat-info-panel" data-testid="goal-chat-system-prompt">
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
      <div ref="chatThreadRef" @scroll="trackChatScroll" @click="copyCodeFromClick" class="thread goal-chat-thread" data-testid="goal-chat-thread" @wheel.passive="onUserWheel">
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
            <div class="who">{{ chatWho(item.msg) }}{{ msgQueued(item.msg) ? ' · 已插队' : msgPending(item.msg) ? ' · 保存中' : '' }}<span v-if="msgQueued(item.msg)" class="queued-chip" data-testid="goal-chat-queued">已插队 · 即将发送</span>
              <time :datetime="item.msg.created_at || undefined" data-testid="goal-chat-msg-time">{{ fmtDateTime(item.msg.created_at) || '时间未知' }}</time>
            </div>
            <div v-if="isInterruptedAssistant(item.msg)" class="msg-interrupted" data-testid="goal-chat-assistant-interrupted">已中止（插队）</div>
            <template v-if="item.msg.role === 'assistant' && item.msg.segments && item.msg.segments.length">
              <template v-for="(seg, si) in item.msg.segments" :key="'seg-' + si">
                <ReasoningBlock v-if="seg.type === 'reasoning' && seg.text" :text="seg.text" :time="seg.created_at || item.msg.created_at" />
                <div v-else-if="seg.type === 'text' && seg.text" class="bubble-wrap">
                  <time class="seg-time" :datetime="seg.created_at || item.msg.created_at || undefined" data-testid="goal-chat-content-time">{{ fmtDateTime(seg.created_at || item.msg.created_at) || '时间未知' }}</time>
                  <MessageBubble :html="renderMd(seg.text)" />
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
                <MessageBubble :html="renderMd(item.msg.content)" />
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
                <ChatAttachmentChips v-if="item.msg.role === 'user' && item.msg.attachments && item.msg.attachments.length" :attachments="item.msg.attachments" chip-test-id="chat-attachment-chip" />
              </template>
            </template>
            <div class="msg-actions">
              <button
                v-if="messageCopyText(item.msg)"
                type="button"
                class="msg-action-btn msg-copy-btn"
                data-testid="goal-chat-copy"
                aria-label="复制"
                title="复制"
                @click="copyMessage(item.key, messageCopyText(item.msg))"
              >{{ copyLabel(item.key) }}</button>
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
              <button
                v-if="item.msg.id !== null && item.msg.id !== undefined && !msgPending(item.msg)"
                type="button"
                class="msg-action-btn msg-bypass-btn"
                data-testid="goal-chat-bypass-ask"
                aria-label="在此提问"
                title="基于截至这条消息的主对话上下文旁路提问（不写入主对话）"
                @click="openBypassQuestion(item.msg, item.index)"
              >在此提问</button>
            </div>
            <!-- 提问已过期：在历史里最后一条带 ask_user 的消息下方提示一行过期原因 -->
            <div
              v-if="lastExpiredQuestion && item.index === lastAskUserMessageIndex"
              class="question-expired"
              role="status"
              data-testid="goal-chat-question-expired"
            >该问题已过期：{{ questionExpiredReasonText(lastExpiredQuestion.reason) }}</div>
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
        <div
          v-if="lastExpiredQuestion && !expiredQuestionShownInline"
          class="question-expired question-expired-fallback"
          role="status"
          data-testid="goal-chat-question-expired"
        >该问题已过期：{{ questionExpiredReasonText(lastExpiredQuestion.reason) }}</div>
        <div
          v-for="(note, i) in chatNotes"
          :key="'note-' + i"
          class="chat-note"
          :class="note.kind === 'steered' ? 'chat-note-steered' : 'muted'"
          :data-testid="note.kind === 'steered' ? 'goal-chat-steered' : 'goal-chat-note'"
        >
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
            <div class="who">{{ chatWho(item.msg) }} · 已插队<span class="queued-chip" data-testid="goal-chat-queued">已插队 · 即将发送</span>
              <time :datetime="item.msg.created_at || undefined" data-testid="goal-chat-msg-time">{{ fmtDateTime(item.msg.created_at) || '时间未知' }}</time>
            </div>
            <div v-if="item.msg.content" class="bubble" v-html="renderMd(item.msg.content)" />
            <ChatAttachmentChips v-if="item.msg.attachments && item.msg.attachments.length" :attachments="item.msg.attachments" chip-test-id="chat-attachment-chip" />
            <div class="msg-actions">
              <button
                type="button"
                class="small btn-cancel-queued"
                data-testid="btn-cancel-queued"
                aria-label="撤回排队消息"
                title="撤回这条已插队、还没开始发送的消息"
                :disabled="cancelQueuedBusyKey === item.key"
                @click="cancelQueuedChat(item)"
              >{{ cancelQueuedBusyKey === item.key ? '撤回中…' : '撤回' }}</button>
            </div>
          </div>
        </div>
        <div v-if="cancelQueuedError" class="failure-box" role="alert" data-testid="goal-chat-queue-cancel-error">{{ cancelQueuedError }}</div>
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
      <div v-if="goalMine && chatQuestion && !chatQuestionOpen" class="pending-q-banner" data-testid="goal-chat-pending-question">
        <span v-if="chatQuestion.questions.length > 1">❝ 协调者有 {{ chatQuestion.questions.length }} 个待回答的问题：{{ chatQuestion.questions[0].question }} 等</span>
        <span v-else>❝ 协调者有一个待回答的问题：{{ chatQuestion.questions[0].question }}</span>
        <button class="small" data-testid="goal-chat-question-reopen" @click="chatQuestionOpen = true">回答</button>
      </div>
      <ChatInputOverlays
        :mention-open="chatMentionOpen"
        :mention-items="chatMentionItems"
        :mention-index="chatMentionIndex"
        :command-open="chatCommandOpen"
        :command-items="chatCommandItems"
        :command-index="chatCommandIndex"
        :help-open="chatHelpOpen"
        :help-commands="chatHelpCommands"
        @select-mention="selectChatMention"
        @hover-mention="setChatMentionIndex"
        @select-command="selectChatCommand"
        @hover-command="setChatCommandIndex"
        @close-help="closeChatHelp"
      />
      <div v-if="goalMine" class="composer composer-with-send" style="margin-top: 10px; border: 1px solid #e2e9f4; border-radius: 12px">
        <div
          class="composer-attach-zone"
          :class="{ dragging: attachDragging }"
          data-testid="goal-chat-attach-dropzone"
          @dragover.prevent="onAttachDragOver"
          @dragleave.prevent="onAttachDragLeave"
          @drop.prevent="onAttachDrop"
        >
          <ChatAttachmentChips
            v-if="attachUploading || pendingAttachList.length"
            class="composer-attachments"
            :attachments="pendingAttachList"
            removable
            chip-test-id="chat-attachment-chip"
            @remove="removePendingAttachment"
          />
          <small v-if="attachUploading" class="attach-uploading" data-testid="goal-chat-attachment-uploading">附件上传中…</small>
        </div>
        <div class="composer-input-row">
          <label class="attach-btn" data-testid="btn-chat-attach" aria-label="添加附件" title="添加附件（图片 / 文本 / 代码，≤10MB）">
            <span aria-hidden="true">📎</span>
            <input
              ref="attachInputRef"
              type="file"
              multiple
              class="attach-input"
              data-testid="goal-chat-attach-input"
              :accept="attachAccept"
              @change="onAttachFileChange"
            />
          </label>
          <div class="composer-input-wrap">
            <textarea
              ref="chatInputRef"
              v-model="chatInput"
              data-testid="goal-chat-input"
              rows="2"
              placeholder="向协调者询问最新进展，例如：现在进展如何？（每轮都会读取目标最新状态；生成中发送会立即插队：中止当前生成并马上带上你的新消息开始新一轮；Enter 发送 / Shift+Enter 换行）"
              @keydown="onChatKeydown"
              @paste="onChatPaste"
            />
            <div class="composer-actions">
              <button v-if="chatSending" class="danger small" data-testid="goal-chat-stop" :disabled="chatStopping" @click="openStopDialog">
                {{ chatStopping ? '停止中…' : '停止' }}
              </button>
              <button
                class="small"
                data-testid="goal-chat-send"
                :disabled="(!chatInput.trim() && !pendingAttachList.length) || chatSteering"
                @click="sendChat"
              >
                {{ chatSteering ? '插队中…' : chatSending ? '插队发送 ↑' : chatCompacting ? '排队发送 ↑' : '发送 ↑' }}
              </button>
            </div>
          </div>
        </div>
      </div>
      <p v-else class="muted" style="margin-top: 8px">仅项目创建者可以与协调者对话。</p>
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

    <CoordinatorBypassSidebar
      v-if="bypassAnchor"
      :goal-id="goalId"
      :session-id="props.sessionId"
      :anchor="bypassAnchor"
      @close="bypassAnchor = null"
    />
  </div>
</template>

<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, onUpdated, ref, toRaw, watch } from 'vue'
import { ElMessage } from 'element-plus/es/components/message/index'
import { ElMessageBox } from 'element-plus/es/components/message-box/index'
import { api, compactCoordinator, exportCoordinatorChat, getCoordinatorLlmRequests, getCoordinatorSummary, steerCoordinatorMessage, streamGet, streamRequest } from '../api/client'
import type { ChatAttachment, ChatCompression, ChatMessage, ChatSegment, ChatSummaryInfo, ContextUsage, CoordinatorHistory, CoordinatorNotice, LlmRequestLog } from '../api/types'
import ContextMeter from './ContextMeter.vue'
import LlmRequestDialog from './LlmRequestDialog.vue'
import ReasoningBlock from './ReasoningBlock.vue'
import MessageBubble from './MessageBubble.vue'
import CoordinatorBypassSidebar from './CoordinatorBypassSidebar.vue'
import ToolList from './ToolList.vue'
import { copyCodeFromClick } from '../utils/clipboard'
import { renderMarkdown } from '../utils/markdown'
import { useMessageCopy } from '../utils/useMessageCopy'
import { resolveContextWarning } from '../utils/contextWarning'
import { downloadTextFile } from '../utils/download'
import { errText, fmtDateTime, summaryMetaText } from '../utils/format'
import { parseAskPayload, parseAskQuestions } from '../utils/question'
import { splitHighlight } from '../utils/chatSearch'
import { useChatSearch } from '../utils/useChatSearch'
import { useChatInput, type ChatCommand, type ChatMention } from '../utils/useChatInput'
import { CHAT_ATTACHMENT_ACCEPT, chatAttachmentDraftKey, useChatAttachments } from '../utils/useChatAttachments'
import ChatAttachmentChips from './ChatAttachmentChips.vue'
import ChatInputOverlays from './ChatInputOverlays.vue'
import { subagentStatusLabel } from '../utils/subagent'
import { toolLabel } from '../utils/toolLabels'
import { useUiStore } from '../stores/ui'

const props = withDefaults(
  defineProps<{
    goalId: number
    sessionId?: number | null
    projectId?: number | null
    sessionTitle?: string
    isDefault?: boolean
    /** 当前目标是否属于当前用户（mine）：只有属主能回答提问、触发子 Agent 列表刷新 */
    goalMine?: boolean
    restoreSeq?: number
    refreshSeq?: number
    winKey?: string
    /** 工具栏（摘要/搜索/工具/提示词/压缩/导出）要 Teleport 到的窗口标题栏容器 id */
    headerTargetId?: string
    /** 可被 `@` 提及的实验（由宿主页面按当前目标提供；缺省不弹提及面板） */
    mentionExperiments?: { serial?: number | null; title?: string; kind_name?: string; status?: string; metrics?: (number | null)[] | null }[]
  }>(),
  {
    mentionExperiments: () => [],
    sessionId: null,
    projectId: null,
    sessionTitle: '',
    isDefault: false,
    goalMine: false,
    restoreSeq: 0,
    refreshSeq: 0,
    winKey: '',
    headerTargetId: '',
  },
)

const emit = defineEmits<{
  (e: 'open-subagent', id: number): void
  (e: 'refresh-subagents'): void
  (e: 'question-open'): void
  (e: 'activity'): void
  (e: 'generating', value: boolean): void
}>()

const ui = useUiStore()

/** 把正数 sessionId 归一化为可透传的参数；默认会话缺失 id（0）时不带 session_id（后端按默认会话处理） */
function sessionArg(sid?: number | null): number | undefined {
  const n = Number(sid)
  return sid !== undefined && sid !== null && Number.isFinite(n) && n > 0 ? n : undefined
}

/** 协调者对话/流式接口 URL：带 session_id 查询参数（默认会话无已知 id 时省略） */
function coordinatorUrl(gid: number, sid: number | null | undefined, path: string): string {
  const sidArg = sessionArg(sid)
  return `/goals/${gid}${path}${sidArg !== undefined ? `?session_id=${encodeURIComponent(String(sidArg))}` : ''}`
}

const chatLoadedOnce = ref(false)

/** 旁路提问锚点：侧边栏内独立多轮对话，不插入主消息流也不写入主对话 */
type BypassAnchor = { id: number; role: string; content: string; created_at?: string; index?: number }
const bypassAnchor = ref<BypassAnchor | null>(null)
function openBypassQuestion(msg: ChatMessage, index: number) {
  if (msg.id === null || msg.id === undefined || msgPending(msg)) return
  bypassAnchor.value = {
    id: Number(msg.id),
    role: String(msg.role || ''),
    content: messageCopyText(msg),
    created_at: msg.created_at || undefined,
    index,
  }
}
watch(() => props.sessionId, () => { bypassAnchor.value = null })
/** 标题栏工具栏的 Teleport 目标（挂载后解析；测试环境/无目标时回退为内联渲染） */
const headerTargetEl = ref<HTMLElement | null>(null)
/** 跨 Teleport 后 Vue patch 不落在原节点上：每次渲染后把 aria-expanded / disabled / 文案同步到工具栏按钮上 */
const headerAriaSpec: { testid: string; key: string; attr: string }[] = [
  { testid: 'goal-chat-summary-btn', key: 'chatSummaryOpen', attr: 'aria-expanded' },
  { testid: 'goal-chat-search-toggle', key: 'chatSearchOpen', attr: 'aria-expanded' },
  { testid: 'goal-chat-tools-toggle', key: 'chatToolsOpen', attr: 'aria-expanded' },
  { testid: 'goal-chat-todos-toggle', key: 'chatTodosOpen', attr: 'aria-expanded' },
  { testid: 'goal-chat-prompt-toggle', key: 'chatPromptOpen', attr: 'aria-expanded' },
  { testid: 'goal-chat-compression-toggle', key: 'chatCompressionOpen', attr: 'aria-expanded' },
]

function headerPanelState(key: string): boolean {
  if (key === 'chatSummaryOpen') return chatSummaryOpen.value
  if (key === 'chatSearchOpen') return chatSearchOpen.value
  if (key === 'chatToolsOpen') return chatToolsOpen.value
  if (key === 'chatTodosOpen') return chatTodosOpen.value
  if (key === 'chatPromptOpen') return chatPromptOpen.value
  if (key === 'chatCompressionOpen') return chatCompressionOpen.value
  return false
}

function syncHeaderAria() {
  const root = headerTargetEl.value
  if (!root) return
  for (const spec of headerAriaSpec) {
    const btn = root.querySelector(`[data-testid="${spec.testid}"]`) as HTMLElement | null
    if (!btn) continue
    btn.setAttribute(spec.attr, String(headerPanelState(spec.key)))
  }
  const btnText: Record<string, string> = {
    'goal-chat-summary-btn': chatSummaryOpen.value ? '收起摘要' : '查看摘要',
    'goal-chat-export': chatExporting.value ? '导出中…' : '导出对话',
  }
  for (const [testid, text] of Object.entries(btnText)) {
    const btn = root.querySelector(`[data-testid="${testid}"]`) as HTMLElement | null
    if (btn && btn.textContent !== text) btn.textContent = text
  }
  const btnTitles: Record<string, string> = {
    'goal-chat-summary-btn': chatSummaryOpen.value ? '收起当前滚动摘要' : '查看当前滚动压缩摘要',
    'goal-chat-search-toggle': chatSearchOpen.value ? '收起对话搜索' : '搜索对话内容',
    'goal-chat-tools-toggle': chatToolsOpen.value ? '收起工具清单' : '查看可用工具清单',
    'goal-chat-todos-toggle': chatTodosOpen.value ? '收起协调者待办' : '查看协调者待办',
    'goal-chat-prompt-toggle': chatPromptOpen.value ? '收起系统提示词' : '查看系统提示词',
    'goal-chat-compression-toggle': chatCompressionOpen.value ? '收起压缩情况' : '查看压缩情况',
    'goal-chat-export': chatExportTitle.value,
  }
  for (const [testid, title] of Object.entries(btnTitles)) {
    const btn = root.querySelector(`[data-testid="${testid}"]`) as HTMLElement | null
    if (btn) btn.setAttribute('title', title)
  }
  const btnDisabled: Record<string, boolean> = {
    'goal-chat-tools-toggle': !chatTools.value.length,
    'goal-chat-prompt-toggle': !chatPrompt.value.trim(),
    'goal-chat-compression-toggle': !chatCompression.value && !chatContext.value,
    'goal-chat-export': !canExportChat.value,
  }
  for (const [testid, disabled] of Object.entries(btnDisabled)) {
    const btn = root.querySelector(`[data-testid="${testid}"]`) as HTMLButtonElement | null
    if (btn) btn.disabled = disabled
  }
}

function onHeaderActionClick(ev: Event) {
  const el = ev.target as HTMLElement | null
  if (el && typeof el.setAttribute === 'function') {
    const toggle = el.closest ? (el.closest('[aria-expanded]') as HTMLElement | null) : null
    if (toggle) {
      toggle.setAttribute('aria-expanded', toggle.getAttribute('aria-expanded') === 'true' ? 'false' : 'true')
    }
  }
  nextTick(syncHeaderAria)
}

onUpdated(() => {
  syncHeaderAria()
})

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

/** 协调者对话消息的 Markdown 渲染（原始 HTML 不执行，单换行视为换行；围栏代码块带高亮与复制） */
function renderMd(text: string) {
  return renderMarkdown(text || '')
}
const { copyMessage, copyLabel } = useMessageCopy()

/** 整条消息复制的纯文本正文：仅取正文文本段，不包含推理与工具调用 */
function messageCopyText(msg: ChatMessage | null | undefined): string {
  if (!msg) return ''
  if (msg.role === 'assistant' && Array.isArray(msg.segments) && msg.segments.length) {
    return msg.segments
      .filter((seg) => seg && seg.type === 'text' && String(seg.text || '').trim())
      .map((seg) => String(seg.text || ''))
      .join('\n\n')
  }
  return String(msg.content || '')
}
const chatPrompt = ref('')
const chatTools = ref<NonNullable<CoordinatorHistory['available_tools']>>([])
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
  for (let i = 0; i < chatMessages.value.length; i++) {
    const m = chatMessages.value[i]
    // 尚未发送的排队消息固定显示在对话框最底部（流式块之后），不参与历史时间排序
    if (msgQueued(m)) continue
    items.push({
      entry: { kind: 'msg', key: 'msg-' + (m.id ?? 'local-' + i), ts: chatTimeMs(m.created_at), msg: m, index: i },
      idx: items.length,
    })
  }
  for (let i = 0; i < chatNotices.value.length; i++) {
    const e = chatNotices.value[i]
    items.push({
      entry: { kind: 'event', key: 'event-' + (e.id ?? 'local-' + i), ts: chatTimeMs(e.created_at), event: e },
      idx: items.length,
    })
  }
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
  for (let i = 0; i < chatMessages.value.length; i++) {
    const m = chatMessages.value[i]
    if (!msgQueued(m)) continue
    items.push({
      entry: { kind: 'msg', key: 'queued-' + (m.id ?? 'local-' + i), ts: chatTimeMs(m.created_at), msg: m, index: i },
      idx: i,
    })
  }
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
const chatInputRef = ref<HTMLTextAreaElement | null>(null)
const attachInputRef = ref<HTMLInputElement | null>(null)

/* ---------- 对话附件：选择 / 粘贴 / 拖拽 → POST /api/v1/uploads → 待发送 chips ---------- */

const attachAccept = CHAT_ATTACHMENT_ACCEPT
const {
  pending: pendingAttachments,
  uploading: attachUploading,
  dragging: attachDragging,
  attachmentIds: pendingAttachmentIds,
  removeAttachment: removePendingAttachment,
  clear: clearPendingAttachments,
  onFileChange: onAttachFileChange,
  onPaste: onAttachPaste,
  onDragOver: onAttachDragOver,
  onDragLeave: onAttachDragLeave,
  onDrop: onAttachDrop,
} = useChatAttachments({
  // 最小化/关闭窗口会卸载面板：待发送附件按「目标 + 会话」本地保留，重新打开时恢复
  persistKey: () => {
    const gid = Number(props.goalId)
    if (!Number.isInteger(gid) || gid <= 0) return ''
    const sid = sessionArg(props.sessionId)
    return chatAttachmentDraftKey('coordinator', sid !== undefined ? `${gid}.${sid}` : String(gid))
  },
})
/** 待发送附件（模板 v-for 用） */
const pendingAttachList = computed<ChatAttachment[]>(() => pendingAttachments.value)

function hasAttachments(list: any): boolean {
  // 模板里的 list 可能来自 draft（reactive Proxy），Array.isArray(Proxy) 为 false，需先 toRaw
  const raw = toRaw(list)
  return Array.isArray(raw) && raw.length > 0
}

/** textarea paste：剪贴板里有图片 / 文件时上传（纯文本粘贴不拦截） */
function onChatPaste(e: ClipboardEvent) {
  if (onAttachPaste(e)) e.preventDefault()
}

/** 排队消息撤回：正在撤回的排队项 key / 错误提示 */
const cancelQueuedBusyKey = ref<string | null>(null)
const cancelQueuedError = ref('')

/**
 * 排队消息刚提交时本地只有乐观项（id=null）；撤回前按「内容 + status=queued」回查历史拿到真实 id
 * （GoalChatMessage.id，用于 DELETE /coordinator/messages/{id}/queue?session_id=）。
 */
async function resolveCoordinatorQueuedId(gid: number, msg: ChatMessage): Promise<number | null> {
  if (msg.id !== null && msg.id !== undefined) return msg.id
  try {
    const res = await api.get<CoordinatorHistory>(coordinatorUrl(gid, props.sessionId, '/coordinator/messages'))
    const list = Array.isArray(res?.messages) ? res.messages : []
    const claimed = new Set<number>()
    for (const m of chatMessages.value) {
      if (m.id !== null && m.id !== undefined) claimed.add(m.id)
    }
    for (let i = list.length - 1; i >= 0; i--) {
      const m = list[i]
      if (
        m &&
        m.role === 'user' &&
        String(m.content || '') === String(msg.content || '') &&
        String(m.status || '') === 'queued' &&
        m.id !== null &&
        m.id !== undefined &&
        !claimed.has(m.id)
      ) {
        return m.id
      }
    }
  } catch {
    /* 回查失败：按无法定位处理 */
  }
  return null
}

/** 撤回仍在排队中的协调者消息（按会话；messageId 为 GoalChatMessage.id） */
async function cancelQueuedChat(item: ChatMsgTimelineEntry) {
  const gid = runGid
  const key = item.key
  if (!gid || cancelQueuedBusyKey.value !== null) return
  cancelQueuedBusyKey.value = key
  cancelQueuedError.value = ''
  const id = await resolveCoordinatorQueuedId(gid, item.msg)
  if (!stillCurrent(gid)) return
  if (id === null) {
    const msg = '无法定位排队消息，请刷新后重试'
    cancelQueuedError.value = msg
    ElMessage.error(msg)
    cancelQueuedBusyKey.value = null
    return
  }
  try {
    await api.del(coordinatorUrl(gid, props.sessionId, `/coordinator/messages/${id}/queue`))
    if (!stillCurrent(gid)) return
    chatMessages.value = chatMessages.value.filter(
      (m) => m.id !== id && !(m.id === null && m.content === item.msg.content && msgQueued(m)),
    )
    ElMessage.success('已撤回排队消息')
  } catch (e) {
    if (!stillCurrent(gid)) return
    const status = Number((e as any)?.status)
    const msg = status === 409 ? '消息已进入本轮请求，无法撤回' : status === 404 ? '消息不存在或已失效' : errText(e)
    cancelQueuedError.value = msg
    ElMessage.error(msg)
    if (status === 409 || status === 404) {
      // 已进入本轮 / 已失效：从排队区移除；409 时刷新历史（该消息会作为本轮 user 消息出现）
      chatMessages.value = chatMessages.value.filter(
        (m) => !((m.id === id || (m.id === null && m.content === item.msg.content)) && msgQueued(m)),
      )
      if (status === 409) void loadChat({ force: true, silent: true, skipReattach: true, allowWhileSending: true })
    }
  } finally {
    if (cancelQueuedBusyKey.value === key) cancelQueuedBusyKey.value = null
  }
}
/* ---------- 输入框体验原语：草稿 / 历史 / @ 提及 / / 命令 / Esc 停止 ---------- */

/** 当前目标实验作为 `@` 提及候选：只读宿主传入的数据，无数据时不弹面板 */
const chatMentions = computed<ChatMention[]>(() => {
  const list = Array.isArray(props.mentionExperiments) ? props.mentionExperiments : []
  const out: ChatMention[] = []
  for (const e of list) {
    const serial = Number(e?.serial)
    if (!Number.isInteger(serial) || serial <= 0) continue
    const parts: string[] = []
    if (e.title) parts.push(String(e.title))
    if (e.kind_name) parts.push(String(e.kind_name))
    if (e.status) parts.push(String(e.status))
    out.push({
      key: `exp-${serial}`,
      title: `EXP-${serial}`,
      detail: parts.join(' · '),
      insert: `@EXP-${serial}`,
      keywords: `exp-${serial} exp${serial} ${serial}`,
    })
  }
  return out
})

/** 协调者对话 Esc 停止：快捷停止当前会话回合并弹出停止原因框（复用 confirmStop / 停止原因记录） */
async function stopCoordinatorFromInput() {
  const gid = runGid
  if (!gid) return
  // 协调者已有停止原因弹窗：直接打开，由用户确认原因后走现有 coordinator/stop 接口
  if (stopOpen.value) return
  openStopDialog()
}

const coordinatorChatCommands: ChatCommand[] = [
  { name: 'compact', description: '压缩当前会话较早的对话上下文', run: () => compactCoordinatorContext() },
  { name: 'export', description: '导出当前会话对话为 Markdown', run: () => exportChat() },
  { name: 'stop', description: '停止当前回合（弹出停止原因确认）', run: () => stopCoordinatorFromInput() },
]

const {
  mentionOpen: chatMentionOpen,
  mentionItems: chatMentionItems,
  mentionIndex: chatMentionIndex,
  selectMention: selectChatMention,
  setMentionIndex: setChatMentionIndex,
  commandOpen: chatCommandOpen,
  commandItems: chatCommandItems,
  commandIndex: chatCommandIndex,
  selectCommand: selectChatCommand,
  setCommandIndex: setChatCommandIndex,
  helpOpen: chatHelpOpen,
  helpCommands: chatHelpCommands,
  closeHelp: closeChatHelp,
  recordHistory: recordChatHistory,
  clearDraft: clearChatInputDraft,
  onKeydown: onChatInputKeydown,
} = useChatInput({
  kind: 'coordinator',
  // 协调者按「目标 + 会话」分草稿/历史；默认会话无 id（0）时退化为仅目标
  id: () => {
    const gid = Number(props.goalId)
    if (!Number.isInteger(gid) || gid <= 0) return ''
    const sid = sessionArg(props.sessionId)
    return sid !== undefined ? `${gid}.${sid}` : String(gid)
  },
  input: chatInput,
  textarea: chatInputRef,
  mentions: () => chatMentions.value,
  commands: coordinatorChatCommands,
  send: () => sendChat(),
  stop: () => stopCoordinatorFromInput(),
})
const chatSending = ref(false)
// 桌面端：协调者对话生成中向主进程上报（阻止系统睡眠 / 托盘显示生成状态）
const runningKey = computed(() => `goal:${String(props.goalId || 0)}:${String(props.sessionId ?? 0)}`)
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
  () => !!props.goalId && chatMessages.value.length > 0 && !chatLoading.value && !chatSending.value && !chatExporting.value,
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

/** 拉取当前目标（当前会话）的协调者滚动摘要；seq/目标校验确保过期响应被忽略 */
async function loadChatSummary() {
  const gid = props.goalId
  const sid = props.sessionId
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
    const res = await requestSummary(gid, sid)
    if (seq !== chatSummarySeq || props.goalId !== gid || props.sessionId !== sid) return
    chatSummary.value = res && typeof res === 'object' ? res : null
  } catch (e) {
    if (seq !== chatSummarySeq || props.goalId !== gid || props.sessionId !== sid) return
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
let llmDialogSid: number | null | undefined
/** 弹窗关闭时的回调（组件卸载时清掉在飞轮询与令牌） */
let llmDialogClosedHook: (() => void) | null = null

function clearLlmPollTimer() {
  if (llmPollTimer !== undefined) {
    window.clearTimeout(llmPollTimer)
    llmPollTimer = undefined
  }
}

/** 关闭弹窗：清除轮询与在飞响应令牌，停止实时更新 */
function closeLlmDialog() {
  llmDialogOpen.value = false
  clearLlmPollTimer()
  llmDialogToken += 1
  llmDialogLive.value = false
  llmDialogLoading.value = false
  llmDialogQuery = null
  llmDialogGid = null
  llmDialogSid = undefined
  llmDialogClosedHook?.()
}

function llmRequestsRunning(list: LlmRequestLog[]): boolean {
  return list.some((r) => !!r && String(r.status || '') === 'running')
}

/** 打开弹窗并加载指定查询的请求记录；query 为 null 时直接显示空态 */
function openLlmDialog(title: string, gid: number, query: LlmRequestsQuery | null | undefined, emptyText = '') {
  clearLlmPollTimer()
  llmDialogToken += 1
  const token = llmDialogToken
  llmDialogOpen.value = true
  llmDialogTitle.value = title
  llmDialogError.value = ''
  llmDialogRequests.value = []
  llmDialogEmptyText.value = emptyText
  llmDialogQuery = query || null
  llmDialogGid = query ? gid : null
  llmDialogSid = props.sessionId
  if (!query) {
    llmDialogLoading.value = false
    llmDialogLive.value = false
    return
  }
  llmDialogLoading.value = true
  llmDialogLive.value = !query.kind && !!query.latest && chatSending.value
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
  const sid = llmDialogSid
  if (!query || !gid) return
  if (!isPoll) {
    llmDialogLoading.value = true
    llmDialogError.value = ''
  }
  try {
    const res = await requestLlmRequests(gid, query, sid)
    if (token !== llmDialogToken || !llmDialogOpen.value || props.goalId !== gid || props.sessionId !== sid) return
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

function requestSummary(gid: number, sid: number | null | undefined): Promise<ChatSummaryInfo> {
  const sidArg = sessionArg(sid)
  return sidArg !== undefined ? getCoordinatorSummary(gid, sidArg) : getCoordinatorSummary(gid)
}

function requestLlmRequests(gid: number, query: LlmRequestsQuery, sid: number | null | undefined) {
  const sidArg = sessionArg(sid)
  return sidArg !== undefined ? getCoordinatorLlmRequests(gid, query, sidArg) : getCoordinatorLlmRequests(gid, query)
}

function requestCompact(gid: number, sid: number | null | undefined) {
  const sidArg = sessionArg(sid)
  return sidArg !== undefined ? compactCoordinator(gid, sidArg) : compactCoordinator(gid)
}

function requestExport(gid: number, sid: number | null | undefined) {
  const sidArg = sessionArg(sid)
  return sidArg !== undefined ? exportCoordinatorChat(gid, sidArg) : exportCoordinatorChat(gid)
}

function openMessageLlmRequests(msg: ChatMessage) {
  const gid = props.goalId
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
  const gid = props.goalId
  if (!gid) return
  openLlmDialog('本轮 LLM 请求', gid, { latest: true })
}

// 弹窗被关闭（点关闭 / 遮罩 / Esc）：清除轮询与在飞响应令牌，停止实时更新
watch(llmDialogOpen, (open) => {
  if (open) return
  clearLlmPollTimer()
  llmDialogToken += 1
  llmDialogLive.value = false
  llmDialogLoading.value = false
  llmDialogQuery = null
  llmDialogGid = null
  llmDialogSid = undefined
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
/* ---------- 协调者待办（目标级清单，展示在会话窗口内；数据来自 /goals/{id}/coordinator/todos） ---------- */
interface CoordinatorTodoItem {
  id: number
  content: string
  status: string
  created_at: string
  updated_at: string
}
const chatTodosOpen = ref(false)
const chatTodos = ref<CoordinatorTodoItem[]>([])
const chatTodosLoading = ref(false)
const chatTodosError = ref('')
let chatTodosSeq = 0

/** opencode 风格进度摘要：待办 N · 完成 K/M */
const chatTodosProgressText = computed(() => {
  const total = chatTodos.value.length
  const done = chatTodos.value.filter((t) => t.status === 'done').length
  const pending = chatTodos.value.filter((t) => t.status === 'pending').length
  if (!total) return '暂无待办'
  return `待办 ${pending} · 完成 ${done}/${total}`
})

/** 待办按 pending 优先排序，其余保持后端加入顺序 */
function sortChatTodos(list: CoordinatorTodoItem[]): CoordinatorTodoItem[] {
  return [...list].sort((a, b) =>
    a.status === b.status ? 0 : a.status === 'pending' ? -1 : b.status === 'pending' ? 1 : 0,
  )
}

/** 拉取目标待办清单（status=all 含已完成/已取消）；silent 用于后台刷新，不打断当前展示 */
async function loadChatTodos(opts: { silent?: boolean } = {}) {
  const gid = props.goalId
  const seq = ++chatTodosSeq
  if (!gid) {
    chatTodosLoading.value = false
    chatTodosError.value = ''
    chatTodos.value = []
    return
  }
  if (!opts.silent) {
    chatTodosLoading.value = true
    chatTodosError.value = ''
  }
  try {
    const res = await api.get<{ todos: CoordinatorTodoItem[]; pending_count: number; done_count: number }>(
      `/goals/${gid}/coordinator/todos?status=all`,
    )
    if (seq !== chatTodosSeq || props.goalId !== gid) return
    chatTodosError.value = ''
    chatTodos.value = sortChatTodos(res?.todos || [])
  } catch (e) {
    if (seq !== chatTodosSeq || props.goalId !== gid) return
    chatTodosError.value = errText(e)
  } finally {
    if (seq === chatTodosSeq) chatTodosLoading.value = false
  }
}

const chatToolsOpen = ref(false)
const chatPromptOpen = ref(false)
const chatCompressionOpen = ref(false)
/** 底部上下文默认只显示颜色条，点击后展开完整明细 */
const chatContextOpen = ref(false)

type ChatPanelKey = 'search' | 'tools' | 'todos' | 'prompt' | 'compression'

/** 顶部面板互斥展开：打开一个时收起其他，避免面板叠加侵占对话空间 */
function toggleChatPanel(key: ChatPanelKey) {
  const panels = {
    search: chatSearchOpen,
    tools: chatToolsOpen,
    todos: chatTodosOpen,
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
  // 打开待办面板时立即拉取最新清单
  if (key === 'todos' && next) void loadChatTodos()
}

/** 协调者通过 ask_user 提出的待回答问题（弹窗 / 横幅共用） */
interface ChatQuestionOption { label: string; description: string }
interface ChatQuestionItem { question: string; options: ChatQuestionOption[] }
interface ChatQuestionState { id?: string; questions: ChatQuestionItem[]; purpose: string }
/** 已过期提问（GET coordinator/messages 的 question_state.last_expired），仅用于历史下方的一行过期提示 */
interface ChatQuestionExpiredState {
  id: string
  questions: ChatQuestionItem[]
  purpose: string
  expired_at: string
  reason: string
}

/** 过期原因（question_state.last_expired.reason）→ 中文文案；未知原因回退为「已失效」 */
const QUESTION_EXPIRED_REASON_TEXT: Record<string, string> = {
  answered: '已回答',
  new_event: '期间有新事件，协调者已继续推进',
  user_message: '你已发送新消息',
  replaced: '已被新问题替代',
  terminal: '目标已结束',
  timeout: '等待超时',
}
function questionExpiredReasonText(reason?: string | null): string {
  const key = String(reason || '').trim()
  return QUESTION_EXPIRED_REASON_TEXT[key] || '已失效'
}

const chatQuestion = ref<ChatQuestionState | null>(null)
const lastExpiredQuestion = ref<ChatQuestionExpiredState | null>(null)
const chatQuestionAnswers = ref<string[]>([])
const chatQuestionOpen = ref(false)
const chatQuestionSubmitting = ref(false)
const chatQuestionAllAnswered = computed(
  () => !!chatQuestion.value && chatQuestion.value.questions.every((_, i) => !!(chatQuestionAnswers.value[i] || '').trim()),
)

/** 从 pending_question（或历史里最后一条 assistant 的 ask_user 工具调用）解析出待回答问题；保留后端问题 id */
function normalizeChatQuestion(pending: any): ChatQuestionState | null {
  if (!pending || typeof pending !== 'object') return null
  const questions = parseAskQuestions(pending)
  if (!questions.length) return null
  const idVal = pending.id
  const id = typeof idVal === 'string' ? idVal.trim() : ''
  return { ...(id ? { id } : {}), questions, purpose: parseAskPayload(pending).purpose }
}

function normalizeExpiredQuestion(raw: any): ChatQuestionExpiredState | null {
  if (!raw || typeof raw !== 'object') return null
  const questions = parseAskQuestions(raw)
  if (!questions.length) return null
  const idVal = raw.id
  return {
    id: typeof idVal === 'string' ? idVal.trim() : '',
    questions,
    purpose: parseAskPayload(raw).purpose,
    expired_at: String(raw.expired_at || ''),
    reason: String(raw.reason || '').trim(),
  }
}

/** 历史里最后一条带 ask_user 工具调用的助手消息下标（过期提示挂在它下方；找不到返回 -1） */
const lastAskUserMessageIndex = computed(() => {
  const list = chatMessages.value
  for (let i = list.length - 1; i >= 0; i--) {
    const m = list[i]
    if (!m || m.role !== 'assistant') continue
    const tools = Array.isArray(m.tools) ? (m.tools as any[]) : []
    const segs = Array.isArray(m.segments) ? m.segments : []
    if (tools.some((t) => t && t.name === 'ask_user') || segs.some((s) => s && s.type === 'tool' && s.name === 'ask_user')) {
      return i
    }
  }
  return -1
})
/** 过期提示是否已挂在历史消息下方（否则落到时间线末尾的兜底行） */
const expiredQuestionShownInline = computed(
  () => lastAskUserMessageIndex.value >= 0 && lastAskUserMessageIndex.value < chatMessages.value.length,
)

function clearChatQuestion() {
  chatQuestion.value = null
  chatQuestionAnswers.value = []
  chatQuestionOpen.value = false
}

/** 设置待回答问题：问题内容变化（或问题 id 变化）时重置答案并自动弹窗；同一组问题刷新时保持用户当前选择与开合状态 */
function setChatQuestion(pending: any, opts: { open?: boolean } = {}) {
  const q = normalizeChatQuestion(pending)
  if (!q) {
    clearChatQuestion()
    return
  }
  // 出现新的待回答问题后，旧的「已过期」提示不再展示
  lastExpiredQuestion.value = null
  let sig = ''
  try {
    sig = JSON.stringify(q.questions)
  } catch {
    sig = ''
  }
  const prev = chatQuestion.value
  const changed = sig !== (prev ? JSON.stringify(prev.questions) : '') || String(q.id || '') !== String(prev?.id || '')
  const empty = !prev
  chatQuestion.value = q
  if (changed || empty) {
    chatQuestionAnswers.value = q.questions.map(() => '')
    // 只有目标所有者能回答：共享查看者不自动弹窗，工具卡片里仍能看到问题
    if (opts.open !== false && props.goalMine) {
      chatQuestionOpen.value = true
      emit('question-open')
    }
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
  if (!props.goalMine || chatQuestionSubmitting.value) return
  const text = chatQuestionAnswerText()
  if (!text) return
  // 本次作答对应的后端问题 id：随 stream/queue/steer 请求体回传，供后端精确匹配 pending（过期时返回 409）
  const questionId = chatQuestion.value?.id || undefined
  chatQuestionSubmitting.value = true
  clearChatQuestion()
  try {
    if (chatSending.value) await queueChatMessage(text, [], [], questionId)
    else await submitChat(text, [], [], questionId)
  } finally {
    if (!unmounted) chatQuestionSubmitting.value = false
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
const chatStreamActiveFlag = ref(false)
let chatReconnectAbort: AbortController | null = null
/** 组件是否已卸载：卸载后丢弃所有网络响应，避免改动已销毁实例的状态 */
let unmounted = false
/** 当前渲染/请求对应的目标与窗口（切换目标/会话后旧实例的响应一律丢弃） */
let runGid = props.goalId || 0
let winKey = props.winKey || ''

/** 当前会话是否处于生成中（用于入口会话列表的「生成中」标记） */
const chatGeneratingNow = computed(() => chatSending.value || chatStreamActiveFlag.value)

/** 插队请求进行中（生成中发送 → POST /coordinator/messages/steer）：期间禁用发送按钮并显示「插队中…」 */
const chatSteering = ref(false)
let chatSteerSeq = 0
/** 协调者被打断的轮次已进入下一轮：旧 POST SSE 流随之结束，不应触发收尾（刷新/清生成态/误报连接中断） */
let chatSteerHandoff = false

/** 组件是否仍挂载在当前目标与窗口上 */
function stillCurrent(gid: number): boolean {
  if (unmounted) return false
  if (runGid !== gid) return false
  if (props.goalId && props.goalId !== runGid) return false
  if (props.winKey && winKey !== props.winKey) return false
  return true
}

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
interface ChatNote { text: string; created_at: string; kind?: 'steered' }
const chatNotes = ref<ChatNote[]>([])
let lastChatScrollTop = 0
function trackChatScroll() {
  const el = chatThreadRef.value
  if (!el) return
  const top = el.scrollTop
  const distance = el.scrollHeight - top - el.clientHeight
  // 向上滚动（含拖动滚动条、键盘 PageUp）立即放开跟随；距底 < 80px 视为恢复跟随
  if (top < lastChatScrollTop - 1) followChat.value = false
  else followChat.value = distance < 80
  lastChatScrollTop = top
}

/** 用户滚轮 / 触摸上滑：只要离开底部附近就立即放开自动跟随（避免流式 chunk 抢回滚动位置） */
function releaseFollowOnUserScroll() {
  if (!followChat.value) return
  followChat.value = false
}
function onUserWheel(e: WheelEvent) {
  if (e.deltaY < 0) releaseFollowOnUserScroll()
}

function scrollChat() {
  if (!followChat.value) return
  nextTick(() => {
    // 异步更新期间用户可能已经向上滚动离开底部：此时不要强行拽回底部
    if (!followChat.value) return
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

async function loadChat(opts: { force?: boolean; skipReattach?: boolean; silent?: boolean; allowWhileSending?: boolean; allowWhileDetached?: boolean } = {}) {
  const gid = runGid
  if (!gid || !props.goalId) {
    // 目标尚未加载（或加载失败）：对话没有可请求的对象，结束加载态避免一直显示“加载中”
    chatLoading.value = false
    return
  }
  if (chatSending.value && !opts.force) return
  // 周期刷新等非强制请求：已有请求在飞时直接跳过；强制刷新（发送结束/切换目标）允许立即发出并由序号丢弃旧响应
  if (!opts.force && chatReqInFlight) return
  const seq = ++chatReqSeq
  chatReqInFlight = true
  // 非静默加载（首次进入/切换目标/用户重试）：进入加载态并清除旧错误；静默轮询不打断当前显示
  if (!opts.silent) {
    chatLoading.value = true
    chatLoadError.value = ''
  }
  try {
    const res = await api.get<CoordinatorHistory>(coordinatorUrl(gid, props.sessionId, '/coordinator/messages'))
    if (seq !== chatReqSeq) return
    if (!stillCurrent(gid)) return
    // 生成中默认不刷新（避免半截流覆盖当前显示）；插队交接（旧流结束、新一轮仍在后台生成）时允许刷新历史
    if (chatSending.value && !opts.allowWhileSending && !opts.allowWhileDetached) return
    chatLoadError.value = ''
    chatLoadedOnce.value = true
    chatMessages.value = res.messages || []
    chatNotices.value = Array.isArray(res.notices) ? res.notices : []
    chatAgentReady.value = typeof res.agent_ready === 'boolean' ? res.agent_ready : null
    chatNoticePending.value = Math.max(0, Number(res.notice_pending) || 0)
    chatNoticeProcessing.value = Math.max(0, Number(res.notice_processing) || 0)
    chatPrompt.value = res.system_prompt ?? ''
    chatTools.value = res.available_tools ?? []
    if (chatTodosOpen.value) void loadChatTodos({ silent: true })
    chatContext.value = res.context ?? null
    chatCompression.value = res.compression ?? null
    // 待回答问题：优先取后端 pending_question（带问题 id），刷新后仍能恢复弹窗/横幅
    if (res.pending_question) {
      setChatQuestion(res.pending_question)
    } else if (res.question_state?.last_expired) {
      // 问题已过期：关闭弹窗/横幅，不再回退历史工具调用（避免过期问题复活）；只记录过期信息用于提示一行原因
      clearChatQuestion()
      lastExpiredQuestion.value = normalizeExpiredQuestion(res.question_state.last_expired)
    } else if ('question_state' in res && res.question_state) {
      // 新后端明确返回 question_state 但既无 pending 也无 last_expired（已答复且记录已清理）：以服务端为准
      clearChatQuestion()
      lastExpiredQuestion.value = null
    } else {
      // 旧响应（无 question_state 字段）：保留历史工具调用兜底，向后兼容
      lastExpiredQuestion.value = null
      setChatQuestion(pendingQuestionFromHistory(chatMessages.value))
    }
    lastChatScrollTop = 0
    scrollChat()
    if (res.generating && !opts.skipReattach && !chatStreamActive) {
      // 页面刷新/重新打开时后台仍在响应：接入重连流显示实时进度
      void attachChatStream(gid)
    }
  } catch (e) {
    if (seq !== chatReqSeq) return
    if (!stillCurrent(gid)) return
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

/** 手动压缩当前会话较早的上下文（流式）：摘要打字机输出；压缩期间新消息排队，完成后自动请求模型 */
async function compactCoordinatorContext() {
  const gid = runGid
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
  let emittedError = false
  try {
    await streamRequest(coordinatorUrl(gid, props.sessionId, '/coordinator/compact/stream'), {}, (ev: any) => {
      if (chatActiveRun !== run) return
      if (!stillCurrent(gid)) return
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
          emittedError = true
          chatCompactError.value = String(ev.error || '上下文压缩失败')
        }
        return
      }
      if (ev.type === 'done' && !continued) return
      handleChatStreamEvent(ev, gid)
    })
  } catch (e) {
    if (chatActiveRun === run && !emittedError) chatCompactError.value = errText(e)
  } finally {
    if (chatActiveRun === run) {
      chatActiveRun = 0
      chatCompacting.value = false
      chatCompactStreamText.value = ''
      chatSending.value = false
      chatStreamSegments.value = []
      chatStreamStartedAt.value = ''
      await loadChat({ force: true, silent: true, skipReattach: true, allowWhileSending: true })
      if (unmounted) return
      // 压缩成功后摘要已变化：摘要面板打开时顺带刷新，避免展示旧摘要
      if (chatSummaryOpen.value && stillCurrent(gid)) void loadChatSummary()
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

/** 导出当前会话对话为 Markdown：下载文件并提示，不修改消息/搜索/流式状态 */
async function exportChat() {
  const gid = runGid
  if (!gid || chatExporting.value || !canExportChat.value) return
  chatExporting.value = true
  chatExportError.value = ''
  try {
    const res = await requestExport(gid, props.sessionId)
    if (!stillCurrent(gid)) return
    if (!res || typeof res.content !== 'string') throw new Error('导出结果为空')
    downloadTextFile(res.filename || `goal-${gid}-coordinator-chat.md`, res.content)
    ElMessage.success('已导出对话')
  } catch (e) {
    if (stillCurrent(gid)) chatExportError.value = errText(e)
  } finally {
    if (!unmounted) chatExporting.value = false
  }
}

/** 对话加载失败后的“重新加载”：强制发起请求，绕过节流/在飞跳过 */
function reloadChat() {
  void loadChat({ force: true })
}

/** 周期刷新对话与平台事件：文档隐藏或正在发送/已有请求在飞时跳过，失败不打断当前对话 */
function refreshChatSilently() {
  if (!props.goalId || document.hidden || chatSending.value) return
  void loadChat({ silent: true })
}

function onChatKeydown(e: KeyboardEvent) {
  // 统一交给 useChatInput：弹层拦截 → Esc 退出历史/停止 → ↑↓ 历史 → Enter 发送（Shift+Enter 换行、isComposing 保护）
  onChatInputKeydown(e)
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

function markChatUserDelivered(content: string, attachments?: ChatAttachment[], id?: number | null) {
  const idVal = typeof id === 'number' && Number.isFinite(id) ? id : null
  let idx = -1
  if (idVal !== null) {
    // 按真实消息 id 去重：历史刷新已带入（已发送）或本地乐观气泡（已插队）都命中
    idx = chatMessages.value.findIndex((m) => m.role === 'user' && m.id === idVal)
    if (idx >= 0 && !msgQueued(chatMessages.value[idx]) && !msgPending(chatMessages.value[idx])) return
  }
  if (idx < 0) idx = chatMessages.value.findIndex((m) => m.role === 'user' && m.queued && m.content === content)
  if (idx >= 0) {
    const item = chatMessages.value[idx]
    const next: ChatMessage = { ...item, pending: false, queued: false, status: 'sent' }
    if (hasAttachments(attachments)) next.attachments = attachments
    chatMessages.value.splice(idx, 1, next)
    return
  }
  if (content) {
    const next: ChatMessage = { id: idVal, created_at: localChatTime(), role: 'user', content, tools: [] }
    if (hasAttachments(attachments)) next.attachments = attachments
    chatMessages.value = [...chatMessages.value, next]
  }
}

/** 追加带日期的对话提示（重启续跑 / 中断 / 压缩 / 反馈 / 插队共用）；kind='steered' 单独渲染为插队提示行 */
function appendChatNote(text: string, createdAt?: string, kind?: 'steered') {
  const note: ChatNote = { text, created_at: createdAt || localChatTime() }
  if (kind) note.kind = kind
  chatNotes.value = [...chatNotes.value.slice(-9), note]
  scrollChat()
}

/** 历史助手消息被插队打断（partial 正文保留）：展示「已中止（插队）」，不视为仍在生成 */
function isInterruptedAssistant(m: ChatMessage): boolean {
  if (!m || m.role !== 'assistant') return false
  return m.steered === true || m.meta?.steered === true || m.partial === true
}

/** 服务重启中断：先刷新已落库历史，再清空流式状态，避免停在半截或永久生成中 */
async function finishChatInterrupted(gid: number, content: string, createdAt?: string) {
  if (!stillCurrent(gid)) return
  appendChatNote(content, createdAt)
  // 本轮流作废：后续事件与发送收尾不再重复处理
  chatActiveRun = 0
  await loadChat({ force: true, skipReattach: true, silent: true, allowWhileSending: true })
  if (!stillCurrent(gid)) return
  chatStreamSegments.value = []
  chatStreamStartedAt.value = ''
  chatSending.value = false
  chatStopping.value = false
  scrollChat()
}

// POST 流与刷新后的重连 GET 流共用同一套事件处理逻辑
function handleChatStreamEvent(ev: any, gid: number): { done?: boolean; doneMsg?: any; error?: string; idle?: boolean; interrupted?: boolean } {
  if (!stillCurrent(gid)) return {}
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
    if (['add_todo', 'list_todos', 'update_todo'].includes(String(ev.name || '')) && chatTodosOpen.value) {
      void loadChatTodos({ silent: true })
    }
  } else if (ev.type === 'context') {
    // 流式工具循环实时推送的本轮上下文占用（含工具调用与工具结果），不必等整轮结束刷新
    if (ev.context && typeof ev.context === 'object') chatContext.value = ev.context as ContextUsage
  } else if (ev.type === 'compaction' || ev.type === 'feedback') {
    const label = ev.type === 'compaction' ? '上下文压缩' : '实验反馈'
    chatNotes.value = [...chatNotes.value.slice(-9), { text: label + ' · ' + (ev.text || ev.content || ev.summary || '已收到'), created_at: evTime || localChatTime() }]
    scrollChat()
  } else if (ev.type === 'user_message') {
    // 插队后的新消息：消息已在队列区（历史刷新带回）时由 markChatUserDelivered 转为已发送，不重复追加气泡；
    // 尚未落入队列区时由 markChatUserDelivered 追加，随后立即刷新一次历史拿到真实 id（生成中允许刷新）
    markChatUserDelivered(
      String(ev.content || ''),
      Array.isArray(ev.attachments) ? ev.attachments : undefined,
      ev.id ?? ev.message_id,
    )
    // 插队新消息以 user_message 事件带来：随后立即刷新一次历史拿到真实 id/附件描述并去重
    if (chatSending.value) {
      chatSteerHandoff = true
      void loadChat({ force: true, silent: true, skipReattach: true, allowWhileSending: true, allowWhileDetached: true })
    }
    scrollChat()
  } else if (ev.type === 'steered') {
    // 用户新消息插队打断当前生成：后端继续新一轮（本轮不发 done）。
    // 只追加一行插队提示；不当作 error/done，也不结束「生成中」状态。
    chatStopping.value = false
    chatSteering.value = false
    // 已进入下一轮：旧 POST SSE 流若随之结束，不再把它当作回合结束收尾
    chatSteerHandoff = true
    const text = String(ev.content || '').trim() || '已中断当前生成（插队）'
    appendChatNote(text, evTime, 'steered')
    // 被中止那一轮的流式片段属于旧回合：清空后新一轮从空白开始实时展示（旧 partial 正文随历史刷新带回）
    chatStreamSegments.value = []
    chatStreamStartedAt.value = localChatTime()
    scrollChat()
    // 立即刷新一次历史：带回被中止轮的 partial 正文与已写入的 queued 新消息（生成中仍允许刷新）
    void loadChat({ force: true, silent: true, skipReattach: true, allowWhileSending: true, allowWhileDetached: true })
    return {}
  } else if (ev.type === 'stopped') {
    chatStopping.value = false
    appendChatNote(String(ev.text || '已停止当前回合'), evTime)
    scrollChat()
  } else if (ev.type === 'question') {
    // 协调者调用 ask_user：本轮已结束，等待用户回答
    setChatQuestion(ev)
    scrollChat()
  } else if (ev.type === 'done') {
    chatStopping.value = false
    clearChatQueuedFlags()
    if (ev.pending_question) setChatQuestion(ev.pending_question)
    // 本轮没有新问题（done.pending_question 为空）：本地仍开着的旧问题已失效，关闭弹窗/横幅
    else if (ev.pending_question == null && chatQuestion.value) clearChatQuestion()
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
  const gid = runGid
  if (!gid) return
  const note = stopNote.value.trim()
  if (stopCode.value === 'other' && !note) {
    stopError.value = '请填写停止原因'
    return
  }
  const label = STOP_REASONS.find((r) => r.code === stopCode.value)?.label || '用户主动停止'
  stopBusy.value = true
  stopError.value = ''
  try {
    const res = await api.post<{ ok: boolean; active: boolean }>(coordinatorUrl(gid, props.sessionId, '/coordinator/stop'), {
      reason_code: stopCode.value,
      reason_label: label,
      note,
    })
    if (!stillCurrent(gid)) return
    stopOpen.value = false
    if (res?.active) {
      chatStopping.value = true
      ElMessage.success('已请求停止，本轮会在当前步骤结束后停止')
    } else {
      ElMessage.info('本轮已经结束，无需停止')
    }
  } catch (e) {
    if (!unmounted) stopError.value = errText(e)
  } finally {
    if (!unmounted) stopBusy.value = false
  }
}

async function sendChat() {
  const gid = runGid
  if (!gid) return
  const text = chatInput.value.trim()
  const attachments = pendingAttachmentIds.value.slice()
  const echoAttachments = pendingAttachments.value.slice()
  if (!text && !attachments.length) return
  if (attachUploading.value) {
    ElMessage.info('附件上传中，请稍候')
    return
  }
  // 插队请求进行中：忽略重复发送（按钮同时禁用）
  if (chatSteering.value) return
  if (text) recordChatHistory(text)
  // 直接作答/发新消息都视为已回应提问：本地先清空，后端在新一轮入口也会清空
  if (chatQuestion.value) clearChatQuestion()
  emit('activity')
  // 用户主动发送新消息：恢复自动跟随并滚到最新
  followChat.value = true
  if (chatSending.value) {
    // 协调者生成中：发送即插队 — 中止当前生成并马上带着这条消息开始新一轮，不再排队到下一次模型请求前
    await steerChatMessage(text, attachments, echoAttachments)
    return
  }
  if (chatCompacting.value) {
    // 手动压缩中（无流式回合可打断）：沿用普通排队，压缩完成后自动带上
    if (!text) return
    await queueChatMessage(text, attachments, echoAttachments)
    return
  }
  await submitChat(text, attachments, echoAttachments)
}

/** 错误文案是否表示「提问已过期或已被新问题替代」（后端 409 detail）：此时关闭提问态并刷新历史，不把答案当普通消息重发 */
function isQuestionExpiredError(msg: string): boolean {
  const text = String(msg || '')
  return text.includes('该问题已过期') || text.includes('已被新问题替代') || text.includes('请刷新后重新作答')
}

/** 作答请求体带 question_id 且被后端 409 拒绝（详情文案不符时也按提问过期处理） */
function isQuestionExpiredBodyReject(body: any, e: any): boolean {
  return !!body && typeof body === 'object' && !!body.question_id && Number(e?.status) === 409
}

/** 提问已过期（409）：关闭弹窗、在错误区提示原因并立即刷新历史（带回 last_expired 与过期提示） */
function handleExpiredQuestionError(gid: number, msg: string) {
  chatError.value = msg
  clearChatQuestion()
  void loadChat({ force: true, allowWhileSending: true })
}

/** 生成中发送：插队接口（中止协调者当前生成并立即开始新一轮）；成功后清空输入/草稿/附件并立即刷新历史 */
async function steerChatMessage(
  text: string,
  attachments: number[] = [],
  echoAttachments: ChatAttachment[] = [],
  questionId?: string,
) {
  const gid = runGid
  if (!gid || chatSteering.value) return
  const seq = ++chatSteerSeq
  chatSteering.value = true
  chatError.value = ''
  try {
    const body: { text: string; attachments?: number[]; question_id?: string } = { text }
    if (attachments.length) body.attachments = attachments
    if (questionId) body.question_id = questionId
    const res = await steerCoordinatorMessage(gid, props.sessionId, body)
    if (seq !== chatSteerSeq) return
    if (!stillCurrent(gid)) return
    // 成功后清空输入 / 草稿 / 待发送附件（失败时保留，便于重试）
    chatInput.value = ''
    clearChatInputDraft()
    if (attachments.length) clearPendingAttachments()
    // 后端已把新消息以 queued 状态写入：先用返回的 message_id 补一条本地乐观气泡（很快由 SSE user_message 或刷新转为已发送），
    // 随后的历史刷新与 user_message 按 id 去重，不会重复出现
    const msgId = typeof res?.message_id === 'number' && Number.isFinite(res.message_id) && res.message_id > 0 ? res.message_id : null
    const known = msgId !== null && chatMessages.value.some((m) => m.id === msgId)
    if (!known && (text || echoAttachments.length)) {
      chatMessages.value = [
        ...chatMessages.value,
        {
          id: msgId,
          created_at: localChatTime(),
          role: 'user',
          content: text,
          tools: [],
          pending: true,
          queued: true,
          attachments: echoAttachments.length ? echoAttachments : undefined,
        },
      ]
    }
    // 立即刷新一次历史（生成中仍允许）：带回被中止轮的 partial 正文与已写入的新消息
    void loadChat({ force: true, silent: true, skipReattach: true, allowWhileSending: true, allowWhileDetached: true })
    scrollChat()
  } catch (e) {
    if (seq !== chatSteerSeq || unmounted) return
    const msg = errText(e)
    if (questionId && isQuestionExpiredError(msg)) {
      handleExpiredQuestionError(gid, msg)
      return
    }
    chatError.value = msg
    if (msg.includes('AGENT_NOT_CONFIGURED')) {
      ElMessage.warning('请先完成个人 Agent 配置，再与协调者对话')
      ui.openSettings('config')
    }
  } finally {
    if (seq === chatSteerSeq && !unmounted) chatSteering.value = false
  }
}

async function queueChatMessage(
  text: string,
  attachments: number[] = [],
  echoAttachments: ChatAttachment[] = [],
  questionId?: string,
) {
  const gid = runGid
  if (!gid) return
  chatError.value = ''
  try {
    const body: { text: string; attachments?: number[]; question_id?: string } = { text }
    if (attachments.length) body.attachments = attachments
    if (questionId) body.question_id = questionId
    const res = await api.post<{ ok: boolean; active: boolean; queued: number }>(
      coordinatorUrl(gid, props.sessionId, '/coordinator/messages/queue'),
      body,
    )
    if (!stillCurrent(gid)) return
    if (res?.active) {
      chatInput.value = ''
      clearChatInputDraft()
      if (attachments.length) clearPendingAttachments()
      chatMessages.value = [
        ...chatMessages.value,
        {
          id: null,
          created_at: localChatTime(),
          role: 'user',
          content: text,
          tools: [],
          pending: true,
          queued: true,
          attachments: echoAttachments.length ? echoAttachments : undefined,
        },
      ]
      scrollChat()
      return
    }
    // 当前没有进行中的轮次：回退为普通流式发送（作答场景继续携带 question_id）
    chatInput.value = ''
    clearChatInputDraft()
    if (attachments.length) clearPendingAttachments()
    await submitChat(text, attachments, echoAttachments, questionId)
  } catch (e) {
    if (unmounted) return
    const msg = errText(e)
    if (questionId && isQuestionExpiredError(msg)) {
      handleExpiredQuestionError(gid, msg)
      return
    }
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
  opts: { prepare?: () => void; appendUserText?: string; appendUserAttachments?: ChatAttachment[]; onTransportError?: () => void } = {},
): Promise<ChatStreamOutcome | null> {
  if (!stillCurrent(gid)) return null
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
    chatMessages.value = [
      ...chatMessages.value,
      {
        id: null,
        created_at: localChatTime(),
        role: 'user',
        content: opts.appendUserText,
        tools: [],
        attachments: hasAttachments(opts.appendUserAttachments) ? opts.appendUserAttachments : undefined,
      },
    ]
  }
  scrollChat()
  let failed = ''
  /** 传输错误的 HTTP 状态码（0 表示流内 error 事件或无状态）；用于识别作答被拒的 409 */
  let failureStatus = 0
  let doneMsg: any = null
  let interrupted = false
  // 本轮是否发生过插队交接（steered / 插队后的 user_message）：旧流随后结束属于正常流程，不是连接中断
  chatSteerHandoff = false
  try {
    await streamRequest(coordinatorUrl(gid, props.sessionId, path), body, (ev) => {
      if (chatActiveRun !== run) return
      const r = handleChatStreamEvent(ev, gid)
      if (r.done) doneMsg = r.doneMsg
      if (r.error) failed = r.error
      if (r.interrupted) interrupted = true
    })
  } catch (e) {
    // 已插队交接（进入新一轮）后的旧流断开：不是失败，也不清生成态（新一轮仍在后台生成）
    if (chatActiveRun !== run || unmounted || (chatSteerHandoff && chatSending.value)) return null
    failed = errText(e)
    failureStatus = Number((e as any)?.status) || 0
    // 作答被拒（提问过期/被替代，后端 409）：不把答案回填到输入框重试，交给收尾分支关弹窗并刷新历史
    const expiredReject = isQuestionExpiredError(failed) || isQuestionExpiredBodyReject(body, e)
    if (!expiredReject) opts.onTransportError?.()
    if (failed.includes('AGENT_NOT_CONFIGURED')) {
      ElMessage.warning('请先完成个人 Agent 配置，再与协调者对话')
      ui.openSettings('config')
    }
  }
  if (chatActiveRun !== run || unmounted) return null
  chatActiveRun = 0
  const handoff = chatSteerHandoff
  chatSteerHandoff = false
  if (handoff && chatSending.value && !failed && !doneMsg && !interrupted) {
    // 已被新消息插队：旧流结束不代表回合结束，不按失败/连接中断收尾；先退出旧生成态并刷新历史，
    // 后端仍在生成新一轮时 loadChat 会按 generating 自动重连新一轮流，否则平稳落到空闲
    chatSending.value = false
    chatStreamSegments.value = []
    chatStreamStartedAt.value = ''
    await loadChat({ force: true, skipReattach: false, silent: true })
    return { failed, doneMsg, interrupted, eofNoDone: false }
  }
  const eofNoDone = !failed && !doneMsg && !interrupted
  if (stillCurrent(gid)) {
    chatSending.value = false
    chatStreamSegments.value = []
    chatStreamStartedAt.value = ''
    if (failed) {
      chatError.value = failed
      clearChatQueuedFlags()
      // 作答被拒（提问已过期/被替代）：关闭仍打开的提问弹窗，随后刷新历史获取 last_expired 与过期提示
      if (isQuestionExpiredError(failed) || isQuestionExpiredBodyReject(body, { status: failureStatus })) {
        clearChatQuestion()
      }
    }
    await loadChat({ force: true, skipReattach: true })
    if (!unmounted && !failed && !chatMessages.value.some((m) => m.role === 'assistant' && m.content === (doneMsg?.content || ''))) {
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
    if (eofNoDone && !unmounted) appendChatNote('连接中断，已刷新历史', localChatTime())
  } else if (!unmounted) {
    chatSending.value = false
    chatStreamStartedAt.value = ''
  }
  return { failed, doneMsg, interrupted, eofNoDone }
}

async function submitChat(
  text: string,
  attachments: number[] = [],
  echoAttachments: ChatAttachment[] = [],
  questionId?: string,
) {
  const gid = runGid
  if (!gid) return
  chatInput.value = ''
  clearChatInputDraft()
  if (attachments.length) clearPendingAttachments()
  const body: { text: string; attachments?: number[]; question_id?: string } = { text }
  if (attachments.length) body.attachments = attachments
  if (questionId) body.question_id = questionId
  await runChatStream(gid, `/coordinator/messages/stream`, body, {
    appendUserText: text,
    appendUserAttachments: echoAttachments,
    onTransportError: () => {
      if (!unmounted) {
        chatInput.value = text
        if (echoAttachments.length && !pendingAttachments.value.length) pendingAttachments.value = echoAttachments.slice()
      }
    },
  })
}

/** 保存最后一条用户消息的编辑并重新发送：乐观替换正文、移除旧回复，再走同一套 SSE 流 */
async function saveEditMessage() {
  const gid = runGid
  if (!gid || editSaving.value) return
  const text = editText.value.trim()
  const targetId = editingMsgId.value
  if (!text || targetId === null) return
  if (chatSending.value) return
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
  const outcome = await runChatStream(gid, `/coordinator/messages/${targetId}/edit-resend`, { text })
  if (unmounted) return
  editSaving.value = false
  if (!outcome || !outcome.failed) return
  if (!stillCurrent(gid)) return
  editError.value = outcome.failed
  // 失败时恢复编辑态并保留用户输入，便于修改/重试（消息仍在时显示在气泡位置）
  if (chatMessages.value.some((m) => m.id === targetId && m.role === 'user')) {
    editingMsgId.value = targetId
    editText.value = text
  }
}

// 页面刷新后后台仍在生成：GET 重连流会从头重放事件并继续实时推送，直到 done
async function attachChatStream(gid: number) {
  if (!stillCurrent(gid) || chatStreamActive || chatSending.value) return
  chatRunSeq += 1
  const run = chatRunSeq
  chatActiveRun = run
  chatStreamActive = true
  chatStreamActiveFlag.value = true
  chatSending.value = true
  chatStopping.value = false
  chatStreamSegments.value = []
  chatStreamStartedAt.value = localChatTime()
  const ctrl = new AbortController()
  chatReconnectAbort = ctrl
  let failed = ''
  let doneMsg: any = null
  chatSteerHandoff = false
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
      coordinatorUrl(gid, props.sessionId, '/coordinator/stream'),
      (ev: any) => {
        if (chatActiveRun !== run) return
        if (!stillCurrent(gid)) return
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
  if (chatActiveRun !== run || unmounted) return
  chatActiveRun = 0
  chatStreamActive = false
  chatStreamActiveFlag.value = false
  if (ctrl.signal.aborted) return
  if (!stillCurrent(gid)) {
    chatSteerHandoff = false
    chatSending.value = false
    chatStreamSegments.value = []
    chatStreamStartedAt.value = ''
    return
  }
  const handoff = chatSteerHandoff
  chatSteerHandoff = false
  if (handoff && chatSending.value && !failed && !doneMsg) {
    // 重连流里发生插队：旧流结束不代表回合结束；回到「未连接」后按历史 generating 重新接入新一轮流
    chatSending.value = false
    chatStreamSegments.value = []
    chatStreamStartedAt.value = ''
    await loadChat({ force: true, skipReattach: false, silent: true })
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
  if (unmounted) return
  if (props.goalMine) emit('refresh-subagents')
  if (!failed) {
    const content = doneMsg?.content || ''
    if (content && !chatMessages.value.some((m) => m.role === 'assistant' && m.content === content)) {
      chatMessages.value = [...chatMessages.value, { id: null, created_at: localChatTime(), role: 'assistant', content, reasoning: doneMsg?.reasoning || '', tools: doneMsg?.tools || [], pending: true }]
    }
  }
}

/** 窗口挂载 / 切换目标或会话时绑定上下文（不重复请求：首次加载由父级 loadChat 触发） */
function bindContext() {
  runGid = props.goalId || 0
  winKey = props.winKey || ''
}

/** 清理全部会话相关状态与在飞请求（切换目标/切换会话时调用） */
function resetChatState() {
  chatReconnectAbort?.abort()
  chatReconnectAbort = null
  chatRunSeq += 1
  chatActiveRun = 0
  chatStreamActive = false
  chatStreamActiveFlag.value = false
  chatReqSeq += 1
  chatReqInFlight = false
  chatSending.value = false
  chatStopping.value = false
  stopOpen.value = false
  stopBusy.value = false
  stopError.value = ''
  chatMessages.value = []
  cancelQueuedBusyKey.value = null
  cancelQueuedError.value = ''
  chatSteering.value = false
  chatSteerSeq += 1
  chatSteerHandoff = false
  clearPendingAttachments()
  clearChatSearch()
  chatNotices.value = []
  chatNoticePending.value = 0
  chatNoticeProcessing.value = 0
  chatAgentReady.value = null
  chatPrompt.value = ''
  chatTools.value = []
  chatContext.value = null
  chatCompression.value = null
  chatError.value = ''
  chatCompacting.value = false
  chatCompactError.value = ''
  chatCompactStreamText.value = ''
  chatExporting.value = false
  chatExportError.value = ''
  chatSummaryOpen.value = false
  chatSearchOpen.value = false
  chatToolsOpen.value = false
  chatTodosOpen.value = false
  chatTodos.value = []
  chatTodosLoading.value = false
  chatTodosError.value = ''
  chatTodosSeq += 1
  chatPromptOpen.value = false
  chatCompressionOpen.value = false
  chatContextOpen.value = false
  chatSummaryLoading.value = false
  chatSummaryError.value = ''
  chatSummary.value = null
  chatSummarySeq += 1
  closeLlmDialog()
  llmDialogError.value = ''
  llmDialogRequests.value = []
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
  lastExpiredQuestion.value = null
  chatQuestionSubmitting.value = false
  followChat.value = true
  lastChatScrollTop = 0
  chatVisibleCount.value = CHAT_INITIAL_VISIBLE
  chatLoadedOnce.value = false
  chatNotes.value = []
}

/** 会话条目上的「生成中」标记：本面板是否正在生成 */
watch(chatGeneratingNow, (gen) => emit('generating', gen))

/* ---------- 窗口恢复 / 事件驱动刷新 ---------- */

// 顶栏最小化图标点击（restoreSeq 自增）：窗口展开后若内容尚未加载过则补一次拉取，否则滚到底
watch(
  () => props.restoreSeq,
  () => {
    if (!runGid) return
    if (!chatLoadedOnce.value && !chatLoading.value) void loadChat({ force: true })
    else scrollChat()
  },
)

// 页面级 orbit:event（goal.chat 等）：外部刷新请求时按需补拉历史
watch(
  () => props.refreshSeq,
  () => {
    if (!runGid) return
    void loadChat()
    if (chatTodosOpen.value) void loadChatTodos({ silent: true })
  },
)

onMounted(() => {
  bindContext()
  const target = props.headerTargetId && typeof document !== 'undefined'
    ? document.getElementById(props.headerTargetId)
    : null
  // 仅当标题栏容器真实存在且不在 Teleport stub 下（`<teleport>` 被 stub 为可见元素）时启用传送
  if (target && !target.closest('teleport-stub')) headerTargetEl.value = target
  void nextTick(syncHeaderAria)
  // 窗口打开/恢复即挂载面板：立即拉取当前会话历史（关闭/最小化会卸载，重新打开时按需补拉）
  void loadChat({ force: true })
  chatTimer = window.setInterval(() => {
    if (!document.hidden && !chatSending.value && chatMessages.value.some((m) => m.pending)) loadChat()
  }, 1500)
  chatRefreshTimer = window.setInterval(() => {
    refreshChatSilently()
  }, CHAT_REFRESH_MS)
})

onBeforeUnmount(() => {
  unmounted = true
  if (chatTimer) window.clearInterval(chatTimer)
  if (chatRefreshTimer) window.clearInterval(chatRefreshTimer)
  chatReqSeq += 1
  chatReqInFlight = false
  chatRunSeq += 1
  chatActiveRun = 0
  chatStreamActive = false
  chatReconnectAbort?.abort()
  chatReconnectAbort = null
  closeLlmDialog()
  cancelQueuedBusyKey.value = null
  cancelQueuedError.value = ''
  // 不在这里 clearPendingAttachments：窗口最小化/关闭会卸载面板，待发送附件已按会话持久化，
  // 重新打开时由 useChatAttachments 恢复；发送成功或用户手动移除时才清空存储。
  ui.setRunningChat(runningKey.value, false)
  emit('generating', false)
})

defineExpose({
  loadChat,
  scrollChat,
  reloadChat,
  refreshChatSilently,
  clearChatQuestion,
  resetChatState,
  bindContext,
})

/* ---------- 工具卡片中的子 Agent 链接（从工具输出/参数里解析子 Agent id） ---------- */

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

function subagentStatusText(status?: string | null): string {
  return subagentStatusLabel(status, '')
}

function openSubagent(id: number | null | undefined) {
  const n = Number(id)
  if (!Number.isInteger(n) || n <= 0) return
  emit('open-subagent', n)
}

</script>

<style scoped>
.chat-header-actions-gate { display: contents; }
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
/* 协调者待办面板：opencode 风格 [✓]/[×]/[ ] 行式清单（与工具面板同宽） */
.chat-todo-list { list-style: none; margin: 6px 0 2px; padding: 0; display: flex; flex-direction: column; gap: 5px; max-height: 30vh; overflow: auto; }
.chat-todo-item { display: flex; align-items: baseline; gap: 6px; font-size: 13px; line-height: 1.55; min-width: 0; }
.chat-todo-mark { flex: none; font-family: ui-monospace, SFMono-Regular, Menlo, monospace; }
.chat-todo-item.is-pending .chat-todo-mark,
.chat-todo-item.is-pending .chat-todo-content { color: #33475f; }
.chat-todo-item.is-done .chat-todo-mark { color: #0b7a58; }
.chat-todo-item.is-done .chat-todo-content { color: #8a97a8; text-decoration: line-through; }
.chat-todo-item.is-cancelled .chat-todo-mark { color: #d89a96; }
.chat-todo-item.is-cancelled .chat-todo-content { color: #8a97a8; }
.chat-todo-content { min-width: 0; overflow-wrap: anywhere; flex: 1 1 auto; }
.chat-todo-time { flex: none; margin-inline-start: auto; font-size: 11.5px; }
.who time { margin-inline-start: 8px; font-weight: 400; font-size: 12px; white-space: nowrap; }
.bubble-wrap { display: flex; flex-direction: column; gap: 3px; }
.seg-time { align-self: flex-start; font-size: 11.5px; color: #7e8ea3; white-space: nowrap; }
.tool-card .seg-time { margin-inline-start: auto; flex: none; }
.chat-note { display: flex; align-items: baseline; gap: 8px; margin: 0 0 8px; font-size: 12.5px; line-height: 1.6; }
.chat-note time { flex: none; font-size: 11.5px; color: #7e8ea3; white-space: nowrap; }
.chat-note-text { min-width: 0; overflow-wrap: anywhere; }
/* 插队打断提示（SSE steered）：小字、橙色斜体，区别于普通系统提示与错误 */
.chat-note-steered { color: #a15c00; font-style: italic; }
.chat-note-steered time { color: #c08a3e; }
/* 被插队中止的历史助手消息：部分正文保留，标注已中止（与执行者对话框一致） */
.msg-interrupted { display: inline-block; margin: 0 0 4px; padding: 0 7px; color: #a15c00; background: #fff4dc; border: 1px solid #f0d49a; border-radius: 999px; font-size: 10.5px; line-height: 1.7; white-space: nowrap; }
.conversation { position: relative; display: flex; flex-direction: column; height: 100%; min-height: 0; }
.conversation .composer { flex: none; }
.composer-input-wrap { position: relative; }
.composer-input-wrap textarea { display: block; width: 100%; padding-right: 152px; box-sizing: border-box; }
.composer-actions { position: absolute; right: 8px; bottom: 8px; display: flex; align-items: center; gap: 6px; }
.composer-input-row { display: flex; align-items: flex-start; gap: 6px; }
.composer-input-row .composer-input-wrap { flex: 1 1 auto; min-width: 0; }
.composer-attach-zone { border-radius: 10px; transition: background .15s, outline-color .15s; }
.composer-attach-zone.dragging { background: #eef4ff; outline: 2px dashed #8fb0e6; outline-offset: 2px; }
.composer-attachments { margin: 0 0 4px; }
.attach-uploading { display: inline-block; margin: 2px 0 4px; color: #52657d; font-size: 12px; }
.attach-btn { flex: none; display: inline-flex; align-items: center; justify-content: center; width: 30px; height: 30px; border: 1px solid #d9e2ee; border-radius: 8px; background: #fff; color: #32588c; font-size: 16px; cursor: pointer; position: relative; }
.attach-btn:hover { background: #eef4ff; border-color: #b9cdf0; }
.attach-btn:focus-within { outline: 2px solid #8fb0e6; outline-offset: 1px; }
.attach-input { position: absolute; width: 1px; height: 1px; padding: 0; margin: -1px; overflow: hidden; clip: rect(0 0 0 0); border: 0; opacity: 0; }
.btn-cancel-queued { padding: 1px 8px; font-size: 11.5px; color: #b23b32; background: #fff1ef; border: 1px solid #f0cfcd; border-radius: 999px; }
.btn-cancel-queued:hover:not(:disabled) { color: #fff; background: #c9443a; border-color: #c9443a; }
.btn-cancel-queued:disabled { opacity: .55; cursor: default; }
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
.subagent-list-tag.subagent-perm-readonly { border-color: #d9e2ee; background: #eef2f8; color: #52657d; }
.subagent-list-tag.subagent-perm-writable { border-color: #f0c98a; background: #fff3d6; color: #8a5a00; }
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
