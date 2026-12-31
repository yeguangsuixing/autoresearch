<template>
  <div class="director-chat" data-testid="director-chat" :data-project-id="projectId">
    <div class="director-head">
      <b data-testid="director-chat-title">◈ 与模型训练专家对话</b>
      <small class="muted">项目级战略对话 · 可讨论研究方向、假设、停滞与下一步思路</small>
      <button
        type="button"
        class="small"
        data-testid="director-chat-summary-btn"
        :disabled="!projectId"
        :aria-expanded="summaryOpen"
        :title="summaryOpen ? '收起当前滚动摘要' : '查看当前滚动压缩摘要'"
        @click="toggleSummary"
      >{{ summaryOpen ? '收起摘要' : '查看摘要' }}</button>
      <button
        type="button"
        class="small"
        data-testid="director-chat-export"
        :disabled="!canExportDirector"
        :title="directorExportTitle"
        @click="exportChat"
      >{{ exporting ? '导出中…' : '导出对话' }}</button>
      <span class="director-review-interval" data-testid="director-review-interval-setting">
        <span class="director-review-interval-label">定时复盘</span>
        <span class="director-review-interval-value" data-testid="director-review-interval-value">{{ reviewIntervalDisplay }}</span>
        <button
          type="button"
          class="small"
          data-testid="director-review-interval-edit"
          :disabled="!projectId"
          title="设置定时复盘间隔（分钟）"
          @click="openReviewIntervalDialog"
        >编辑</button>
      </span>
      <span v-if="reviewIntervalError" class="failure-box director-review-interval-error" role="alert" data-testid="director-review-interval-error">{{ reviewIntervalError }}</span>
      <button
        type="button"
        class="small director-review-btn"
        data-testid="director-review-btn"
        :disabled="!projectId || reviewStarting || reviewRunning"
        :title="reviewBtnTitle"
        @click="triggerReview"
      >{{ reviewBtnText }}</button>
      <button
        type="button"
        class="small director-generate-strategy-btn"
        data-testid="btn-research-strategy"
        :disabled="!projectId || !goalId || strategyGenerating"
        :title="strategyBtnTitle"
        @click="generateStrategy"
      >{{ strategyBtnText }}</button>
    </div>

    <div v-if="strategyGenerating || strategyStatus || strategyError" class="director-strategy-bar" data-testid="director-strategy-bar">
      <span v-if="strategyGenerating" class="muted" data-testid="director-strategy-status">生成中…</span>
      <span v-else-if="strategyStatus" class="muted" data-testid="director-strategy-status">{{ strategyStatus }}</span>
      <span v-if="strategyError" class="failure-box" role="alert" data-testid="director-strategy-error">{{ strategyError }}</span>
    </div>

    <div
      v-if="reviewLoading || reviewRecords.length || reviewError"
      class="director-review-panel"
      data-testid="director-review-panel"
    >
      <div class="director-review-head">
        <b>模型训练专家复盘</b>
        <button
          type="button"
          class="small"
          data-testid="director-review-toggle"
          :aria-expanded="reviewOpen"
          @click="reviewOpen = !reviewOpen"
        >{{ reviewOpen ? '收起' : '展开' }}</button>
      </div>
      <div v-if="reviewError" class="failure-box" role="alert" data-testid="director-review-error">{{ reviewError }}</div>
      <div v-if="reviewLoading && !reviewRecords.length" class="muted" data-testid="director-review-loading">正在加载复盘记录…</div>
      <template v-if="reviewOpen && latestReview">
        <div class="director-review-meta" data-testid="director-review-status">
          <span class="director-review-tag" :class="'trigger-' + String(latestReview.trigger || '')">{{ reviewTriggerText(latestReview.trigger) }}</span>
          <span class="director-review-tag" :class="'status-' + String(latestReview.status || '')">{{ reviewStatusText(latestReview.status) }}</span>
          <time :datetime="latestReview.created_at || undefined">{{ fmtDateTime(latestReview.created_at) || '时间未知' }}</time>
          <span v-if="latestReview.model" class="muted">模型：{{ latestReview.model }}</span>
        </div>
        <div v-if="latestReview.status === 'running'" class="muted director-review-running" data-testid="director-review-running">复盘进行中，正在分析协调者近期行为与实验…</div>
        <div v-if="latestReview.status === 'failed'" class="failure-box" role="alert" data-testid="director-review-failed">复盘失败：{{ latestReview.error || '未知错误' }}</div>
        <div v-if="reviewSummary" class="director-review-summary" data-testid="director-review-summary">{{ reviewSummary }}</div>
        <div v-if="reviewFindings.length" class="director-review-section" data-testid="director-review-findings">
          <b>发现（{{ reviewFindings.length }}）</b>
          <ul>
            <li v-for="(f, fi) in reviewFindings" :key="'review-f-' + fi">
              <span class="director-review-severity" :class="severityClass(f.severity)">{{ severityText(f.severity) }}</span>
              <span v-if="f.title" class="director-review-item-title">{{ f.title }}</span>
              <span v-if="f.evidence" class="director-review-item-body">{{ f.evidence }}</span>
            </li>
          </ul>
        </div>
        <div v-if="reviewSuggestions.length" class="director-review-section" data-testid="director-review-suggestions">
          <b>建议（{{ reviewSuggestions.length }}）</b>
          <ol>
            <li v-for="(s, si) in reviewSuggestions" :key="'review-s-' + si">
              <span v-if="s.priority != null" class="director-review-priority">P{{ s.priority }}</span>
              <span v-if="s.title" class="director-review-item-title">{{ s.title }}</span>
              <span v-if="s.action" class="director-review-item-body"><em>行动：</em>{{ s.action }}</span>
              <span v-if="s.rationale" class="director-review-item-body"><em>依据：</em>{{ s.rationale }}</span>
              <span v-if="s.expected_effect" class="director-review-item-body"><em>预期效果：</em>{{ s.expected_effect }}</span>
            </li>
          </ol>
        </div>
        <div class="director-review-message" data-testid="director-review-message">
          <template v-if="latestReview.sent && reviewMessage">
            <b>已发送给协调者的消息</b>
            <pre>{{ reviewMessage }}</pre>
          </template>
          <span v-else class="muted">本次复盘未向协调者发送消息</span>
        </div>
        <details v-if="historyReviews.length" class="director-review-history" data-testid="director-review-history">
          <summary>历史复盘（{{ historyReviews.length }}）</summary>
          <ul>
            <li v-for="r in historyReviews" :key="'review-h-' + r.id">
              <span class="director-review-tag" :class="'status-' + String(r.status || '')">{{ reviewStatusText(r.status) }}</span>
              <span class="muted">{{ fmtDateTime(r.created_at) || '时间未知' }}</span>
              <span>{{ reviewTriggerText(r.trigger) }}</span>
              <span class="director-review-history-summary">{{ reviewRecordSummary(r) }}</span>
            </li>
          </ul>
        </details>
      </template>
    </div>

    <div v-if="messages.length" class="chat-search" data-testid="director-chat-search">
      <div class="chat-search-bar">
        <input
          v-model="directorSearchInput"
          class="chat-search-input"
          type="text"
          data-testid="director-chat-search-input"
          placeholder="搜索对话内容"
          aria-label="搜索对话内容"
          @keydown.enter.prevent="applyDirectorSearch(true)"
        />
        <span v-if="directorSearchQuery" class="chat-search-count" data-testid="director-chat-search-count">{{ directorSearchCountText }}</span>
        <button v-if="directorSearchQuery" type="button" class="small" data-testid="director-chat-search-prev" :disabled="!directorSearchMatches.length" @click="stepDirectorSearch(-1)">↑ 上一条</button>
        <button v-if="directorSearchQuery" type="button" class="small" data-testid="director-chat-search-next" :disabled="!directorSearchMatches.length" @click="stepDirectorSearch(1)">↓ 下一条</button>
        <button v-if="directorSearchInput || directorSearchQuery" type="button" class="small" data-testid="director-chat-search-clear" @click="clearDirectorSearch">清除</button>
      </div>
      <ul v-if="directorSearchQuery && directorSearchMatches.length" class="chat-search-results" data-testid="director-chat-search-results">
        <li v-for="(m, mi) in directorSearchMatches" :key="m.index" :class="{ active: mi === directorSearchCurrentIndex }">
          <button type="button" class="chat-search-result" :data-testid="'director-chat-search-result-' + mi" @click="jumpDirectorSearch(mi)">
            <span class="chat-search-result-meta">{{ directorMsgLabel(messages[m.index]) }} · 第 {{ m.index + 1 }} 条</span>
            <span class="chat-search-snippet"><template v-for="(part, pi) in splitHighlight(m.snippet, directorSearchQuery)" :key="pi"><mark v-if="part.hit" class="chat-search-mark">{{ part.text }}</mark><template v-else>{{ part.text }}</template></template></span>
          </button>
        </li>
      </ul>
    </div>

    <div v-if="tools.length || systemPrompt.trim()" class="chat-info director-info">
      <details v-if="tools.length" data-testid="director-chat-tools">
        <summary>可用工具（{{ tools.length }}） · 工具清单</summary>
        <ToolList :tools="tools" />
      </details>
      <details v-if="systemPrompt.trim()" data-testid="director-chat-system-prompt">
        <summary>系统提示词</summary>
        <pre>{{ systemPrompt }}</pre>
      </details>
    </div>

    <div v-if="agentReady === false" class="agent-missing director-agent-missing" data-testid="director-chat-agent-missing">
      <span>当前账号未配置 Agent 模型，模型训练专家暂无法回复。请前往 Agent 设置配置模型。</span>
      <button class="small" type="button" data-testid="director-chat-open-settings" @click="openAgentSettings">去 Agent 设置</button>
    </div>

    <div ref="threadRef" class="thread director-thread" data-testid="director-chat-thread" @wheel.passive="onUserWheel" @scroll="trackScroll" @click="copyCodeFromClick">
      <div v-if="loading && !messages.length && !streaming" class="empty" data-testid="director-chat-loading">正在加载对话…</div>
      <div v-else-if="!messages.length && !streaming" class="empty" data-testid="director-chat-empty">
        还没有对话。可以问：这个项目为什么连续多次没有提升？下一步研究策略应该怎么调整？
      </div>

      <div v-if="hiddenMessageCount" class="chat-load-earlier">
        <button type="button" class="small" data-testid="director-chat-load-earlier" @click="loadEarlierMessages">加载更早 {{ loadEarlierStep }} 条</button>
      </div>

      <template v-for="(msg, i) in visibleMessages" :key="'msg-' + (msg.id ?? 'local-' + i)">
        <div
          v-if="msg.role === 'system' || msg.role === 'feedback'"
          class="director-system-note chat-cv"
          :class="{
            pending: msg.pending,
            'chat-search-hit': directorSearchMatchedIndexes.has(i),
            'chat-search-current': directorSearchCurrentMessageIndex === i,
          }"
          :data-chat-index="i"
          data-testid="director-chat-system-note"
        >
          <time :datetime="msg.created_at || undefined" data-testid="director-chat-system-note-time">{{ fmtDateTime(msg.created_at) || '时间未知' }}</time>
          <span class="director-system-note-text">{{ msg.content }}</span>
        </div>
        <div
          v-else-if="!msgQueued(msg)"
          class="msg chat-cv"
          :class="{
            me: msg.role === 'user' && !isPlatformDirectorEvent(msg),
            'platform-event': isPlatformDirectorEvent(msg),
            'chat-search-hit': directorSearchMatchedIndexes.has(i),
            'chat-search-current': directorSearchCurrentMessageIndex === i,
          }"
          :data-chat-index="i"
          :data-platform-event="isPlatformDirectorEvent(msg) ? '1' : undefined"
          data-testid="director-chat-msg"
        >
          <div class="who">
            {{ msg.role === 'user' ? (isPlatformDirectorEvent(msg) ? '平台事件' : '我') : '◈ 模型训练专家' }}
            <span v-if="msgQueued(msg)" class="queued-chip" data-testid="director-chat-queued">排队中</span>
            <span v-else-if="msgPending(msg)" class="pending-chip" data-testid="director-chat-pending">保存中…</span>
            <time :datetime="msg.created_at || undefined" data-testid="director-chat-msg-time">{{ fmtDateTime(msg.created_at) || '时间未知' }}</time>
          </div>
          <template v-if="msg.role === 'assistant'">
            <template v-if="msg.segments && msg.segments.length">
              <template v-for="(seg, si) in msg.segments" :key="'seg-' + si">
                <ReasoningBlock v-if="seg.type === 'reasoning' && seg.text" :text="seg.text" :time="seg.created_at || msg.created_at" />
                <div v-else-if="seg.type === 'text' && seg.text" class="bubble-wrap">
                  <time class="seg-time" :datetime="seg.created_at || msg.created_at || undefined" data-testid="director-chat-content-time">{{ fmtDateTime(seg.created_at || msg.created_at) || '时间未知' }}</time>
                  <MessageBubble :html="renderMd(seg.text)" data-testid="director-chat-bubble" />
                </div>
                <div v-else-if="seg.type === 'tool'" class="tool-row">
                  <div class="tool-card" :class="{ warn: seg.ok === false }" data-testid="director-chat-tool">
                    <span class="tool-ico">⚙</span>
                    <b>{{ toolName(seg.name || '') }}</b>
                    <time class="seg-time" :datetime="seg.created_at || msg.created_at || undefined" data-testid="director-chat-tool-time">{{ fmtDateTime(seg.created_at || msg.created_at) || '时间未知' }}</time>
                    <span v-if="seg.purpose" class="tool-purpose" data-testid="director-chat-tool-purpose">{{ seg.purpose }}</span>
                    <span class="tool-summary">{{ seg.summary }}</span>
                    <details v-if="toolArgsJson(seg) || seg.output" class="tool-details" data-testid="director-chat-tool-details">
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
              <ReasoningBlock v-if="msg.reasoning" :text="msg.reasoning" :time="msg.created_at" />
              <div v-for="(t, ti) in msg.tools || []" :key="ti" class="tool-row">
                <div class="tool-card" :class="{ warn: t.ok === false }" data-testid="director-chat-tool">
                  <span class="tool-ico">⚙</span>
                  <b>{{ toolName(t.name) }}</b>
                  <time class="seg-time" :datetime="t.created_at || msg.created_at || undefined" data-testid="director-chat-tool-time">{{ fmtDateTime(t.created_at || msg.created_at) || '时间未知' }}</time>
                  <span v-if="t.purpose" class="tool-purpose" data-testid="director-chat-tool-purpose">{{ t.purpose }}</span>
                  <span class="tool-summary">{{ t.summary }}</span>
                  <details v-if="toolArgsJson(t) || t.output" class="tool-details" data-testid="director-chat-tool-details">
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
              <div v-if="msg.content" class="bubble-wrap">
                <time class="seg-time" :datetime="msg.created_at || undefined" data-testid="director-chat-content-time">{{ fmtDateTime(msg.created_at) || '时间未知' }}</time>
                <MessageBubble :html="renderMd(msg.content)" data-testid="director-chat-bubble" />
              </div>
            </template>
          </template>
          <template v-else>
            <div v-if="isEditingDirectorMsg(msg)" class="msg-edit" data-testid="director-chat-edit-editor">
              <textarea
                v-model="editText"
                class="msg-edit-input"
                data-testid="director-chat-edit-input"
                rows="3"
                placeholder="修改后保存并重新发送…"
                :disabled="editSaving"
                aria-label="编辑消息内容"
              />
              <p v-if="editError" class="failure-box msg-edit-error" role="alert" data-testid="director-chat-edit-error">{{ editError }}</p>
              <div class="msg-edit-actions">
                <button
                  type="button"
                  class="small primary"
                  data-testid="director-chat-edit-save"
                  :disabled="!editText.trim() || editSaving"
                  @click="saveEditDirector"
                >{{ editSaving ? '发送中…' : '保存并重新发送' }}</button>
                <button
                  type="button"
                  class="small"
                  data-testid="director-chat-edit-cancel"
                  :disabled="editSaving"
                  @click="cancelEditDirector"
                >取消</button>
              </div>
            </div>
            <div v-else-if="msg.content" class="bubble" data-testid="director-chat-bubble" v-html="renderMd(msg.content)" />
            <ChatAttachmentChips v-if="msg.role === 'user' && msg.attachments && msg.attachments.length" :attachments="msg.attachments" chip-test-id="chat-attachment-chip" />
          </template>
          <div class="msg-actions">
            <button
              v-if="messageCopyText(msg)"
              type="button"
              class="msg-action-btn msg-copy-btn"
              data-testid="director-chat-copy"
              aria-label="复制"
              title="复制"
              @click="copyMessage(messageCopyKey(msg, i), messageCopyText(msg))"
            >{{ copyLabel(messageCopyKey(msg, i)) }}</button>
            <button
              type="button"
              class="msg-action-btn"
              data-testid="director-chat-llm-info"
              aria-label="查看 LLM 请求"
              title="查看这条消息对应的 LLM 请求"
              @click="openMessageLlmRequests(msg)"
            >ℹ</button>
            <button
              v-if="canEditDirectorMsg(msg)"
              type="button"
              class="msg-action-btn msg-edit-btn"
              data-testid="director-chat-edit"
              aria-label="编辑并重新发送"
              title="编辑这条消息并重新发送"
              @click="startEditDirectorMsg(msg)"
            >✎</button>
          </div>
        </div>
      </template>

      <div v-if="streaming" class="turn-stream" data-testid="director-chat-streaming">
        <div class="who">◈ 模型训练专家 · {{ streamMode === 'reconnect' ? '重连中' : '实时生成中' }}…<time v-if="streamStartedAt" :datetime="streamStartedAt" data-testid="director-chat-streaming-time">{{ fmtDateTime(streamStartedAt) }}</time>
          <button
            type="button"
            class="msg-action-btn streaming-llm-info"
            data-testid="director-chat-streaming-llm-info"
            aria-label="查看本次请求的 LLM 请求"
            title="查看本次请求的 LLM 请求"
            @click="openStreamingLlmRequests"
          >ℹ 查看本次请求</button>
        </div>
        <template v-for="(seg, si) in streamSegments" :key="streamSegKey(seg, si)">
          <ReasoningBlock v-if="seg.type === 'reasoning'" :text="seg.text || ''" :time="seg.created_at" streaming />
          <div v-else-if="seg.type === 'text'" class="bubble-wrap">
            <time class="seg-time" :datetime="seg.created_at || undefined" data-testid="director-chat-stream-content-time">{{ fmtDateTime(seg.created_at) || '时间未知' }}</time>
            <div class="bubble streaming" data-testid="director-chat-stream-text" v-html="mdHtml(seg, seg.text || '', true)" />
          </div>
          <div v-else-if="seg.type === 'tool'" class="tool-row">
            <div class="tool-card" :class="{ warn: seg.status === 'warn' }" data-testid="director-chat-stream-tool">
              <span class="tool-ico">⚙</span>
              <b>{{ toolName(seg.name || '') }}</b>
              <time class="seg-time" :datetime="seg.created_at || undefined" data-testid="director-chat-stream-tool-time">{{ fmtDateTime(seg.created_at) || '时间未知' }}</time>
              <span v-if="seg.purpose" class="tool-purpose" data-testid="director-chat-stream-tool-purpose">{{ seg.purpose }}</span>
              <span class="tool-summary">{{ seg.summary || seg.argsText || '调用中…' }}</span>
              <details v-if="toolArgsJson(seg) || seg.output" class="tool-details" data-testid="director-chat-stream-tool-details">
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
        <div v-if="!streamSegments.length" class="bubble streaming thinking"><span class="dot-pulse" />正在思考…</div>
      </div>
      <!-- 排队中的用户消息：位于所有历史消息与流式块之后，紧贴输入框上方 -->
      <div v-if="queuedMessages.length" class="director-chat-queued-list" data-testid="director-chat-queued-list">
        <div
          v-for="item in queuedMessages"
          :key="'queued-' + (item.msg.id ?? 'local-' + item.index)"
          class="turn-queued chat-cv"
          :class="{
            'chat-search-hit': directorSearchMatchedIndexes.has(item.index),
            'chat-search-current': directorSearchCurrentMessageIndex === item.index,
          }"
          :data-chat-index="item.index"
          data-testid="director-chat-msg"
        >
          <div class="who">
            {{ isPlatformDirectorEvent(item.msg) ? '平台事件' : '我' }}
            <span class="queued-chip" data-testid="director-chat-queued">排队中</span>
            <time :datetime="item.msg.created_at || undefined" data-testid="director-chat-msg-time">{{ fmtDateTime(item.msg.created_at) || '时间未知' }}</time>
          </div>
          <div v-if="item.msg.content" class="bubble" data-testid="director-chat-bubble" v-html="renderMd(item.msg.content)" />
          <ChatAttachmentChips v-if="item.msg.attachments && item.msg.attachments.length" :attachments="item.msg.attachments" chip-test-id="chat-attachment-chip" />
          <div class="msg-actions">
            <button
              type="button"
              class="small btn-cancel-queued"
              data-testid="btn-cancel-queued"
              aria-label="撤回排队消息"
              title="撤回这条还没发送的排队消息"
              :disabled="cancelQueuedBusyKey === queuedDirectorKey(item)"
              @click="cancelQueuedDirector(item)"
            >{{ cancelQueuedBusyKey === queuedDirectorKey(item) ? '撤回中…' : '撤回' }}</button>
          </div>
        </div>
      </div>
      <div v-if="cancelQueuedError" class="failure-box" role="alert" data-testid="director-chat-queue-cancel-error">{{ cancelQueuedError }}</div>
    </div>

    <div v-if="!follow" class="chat-back-latest-row" data-testid="director-chat-back-latest-row">
      <button type="button" class="small chat-back-latest" data-testid="director-chat-back-latest" @click="followToLatest">回到最新 ↓</button>
    </div>

    <div v-if="context || compression" class="director-metrics" data-testid="director-metrics">
      <ContextMeter
        v-if="context"
        :usage="context"
        :show-compact="canSend"
        :compacting="compacting"
        confirm-compact
        compact-test-id="context-compact-btn"
        @compact="compactContext"
      />
      <div v-if="compression" class="director-compression" data-testid="director-compression">
        <div class="director-compression-head">
          <b>压缩情况</b>
          <span
            class="director-compression-status"
            :class="[
              { compacted: compression.compacted },
              'context-level-' + contextWarning.level,
            ]"
            :title="contextWarning.text || undefined"
            data-testid="director-compression-status"
          >{{ compressionStatusText }}</span>
        </div>
        <details
          v-if="compression.compacted || compressionSummary"
          class="director-compression-details"
          data-testid="director-compression-summary"
        >
          <summary>查看压缩摘要</summary>
          <pre v-if="compressionSummary" data-testid="director-compression-summary-text">{{ compressionSummary }}</pre>
          <small v-else class="muted" data-testid="director-compression-summary-empty">暂无压缩摘要正文</small>
        </details>
      </div>
    </div>

    <div v-if="error" class="failure-box" role="alert" data-testid="director-chat-error">{{ error }}</div>
    <div v-if="compactError" class="failure-box" role="alert" data-testid="director-compact-error">{{ compactError }}</div>
    <div v-if="exportError" class="failure-box" role="alert" data-testid="director-chat-export-error">{{ exportError }}</div>
    <div v-if="editError && !editSaving && editingMsgId === null" class="failure-box" role="alert" data-testid="director-chat-edit-error">{{ editError }}</div>

    <div
      v-if="summaryOpen"
      class="chat-summary-panel"
      data-testid="director-chat-summary-panel"
      style="margin-top: 8px; border: 1px solid #e2e9f4; border-radius: 10px; padding: 8px 10px; background: #f8fafd"
    >
      <div v-if="summaryLoading" class="muted" data-testid="director-chat-summary-loading">加载摘要中…</div>
      <div v-else-if="summaryError" class="failure-box" role="alert" data-testid="director-chat-summary-error">
        <span>摘要加载失败：{{ summaryError }}</span>
        <button class="small" type="button" data-testid="director-chat-summary-retry" :disabled="summaryLoading" @click="retrySummary">重试</button>
      </div>
      <template v-else-if="summary">
        <div v-if="!summary.has_summary" class="muted" data-testid="director-chat-summary-empty">暂无压缩摘要（对话尚未压缩）</div>
        <template v-else>
          <pre
            class="chat-summary-text"
            data-testid="director-chat-summary-text"
            style="margin: 0 0 6px; white-space: pre-wrap; word-break: break-word; max-height: 260px; overflow: auto"
          >{{ summary.summary }}</pre>
          <small class="muted chat-summary-meta" data-testid="director-chat-summary-meta">{{ summaryMeta }}</small>
        </template>
      </template>
    </div>

    <div class="composer director-composer composer-with-send">
      <small v-if="streaming" class="queue-hint" data-testid="director-chat-queue-hint">生成中可继续发送，消息会在下一次模型请求前带上</small>
      <div
        class="composer-attach-zone"
        :class="{ dragging: attachDragging }"
        data-testid="director-chat-attach-dropzone"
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
        <small v-if="attachUploading" class="attach-uploading" data-testid="director-chat-attachment-uploading">附件上传中…</small>
      </div>
      <ChatInputOverlays
        :mention-open="directorMentionOpen"
        :mention-items="directorMentionItems"
        :mention-index="directorMentionIndex"
        :command-open="directorCommandOpen"
        :command-items="directorCommandItems"
        :command-index="directorCommandIndex"
        :help-open="directorHelpOpen"
        :help-commands="directorHelpCommands"
        @select-mention="selectDirectorMention"
        @hover-mention="setDirectorMentionIndex"
        @select-command="selectDirectorCommand"
        @hover-command="setDirectorCommandIndex"
        @close-help="closeDirectorHelp"
      />
      <div class="composer-input-row">
        <label
          class="attach-btn director-attach-btn"
          data-testid="btn-chat-attach"
          aria-label="添加附件"
          title="添加附件（图片 / 文本 / 代码，≤10MB）"
        >
          <span aria-hidden="true">📎</span>
          <input
            ref="attachInputRef"
            type="file"
            multiple
            class="attach-input"
            data-testid="director-chat-attach-input"
            :accept="attachAccept"
            :disabled="!canSend"
            @change="onAttachFileChange"
          />
        </label>
        <div class="composer-input-wrap">
          <textarea
            ref="inputRef"
            v-model="input"
            data-testid="director-chat-input"
            rows="2"
            class="director-textarea-with-attach"
            :disabled="!canSend"
            placeholder="向模型训练专家提问，例如：这个项目为什么连续多次没有提升？下一步研究策略应该怎么调整？（每个项目共享一份模型训练专家对话记录；生成中可继续发送；Markdown · Enter 发送 / Shift+Enter 换行）"
            @keydown="onKeydown"
            @paste="onDirectorPaste"
          />
          <button
            v-if="streaming || generating"
            type="button"
            class="small danger composer-stop-btn"
            data-testid="btn-stop-director"
            aria-label="停止生成"
            :disabled="stoppingDirector"
            @click="stopDirectorFromInput()"
          >
            {{ stoppingDirector ? '停止中…' : '停止' }}
          </button>
          <button
            class="small composer-send-btn"
            data-testid="director-chat-send"
            :disabled="!canSend || !input.trim() || queueBusy || attachUploading"
            @click="send"
          >
            {{ streaming ? '排队发送 →' : '发送 →' }}
          </button>
        </div>
      </div>
    </div>
    <p v-if="!canSend" class="muted director-readonly" data-testid="director-chat-readonly">
      仅项目创建者可以与模型训练专家对话，当前为只读共享视图。
    </p>

    <LlmRequestDialog
      v-model:modelValue="llmDialogVisible"
      :title="llmDialogTitle"
      :loading="llmDialogLoading"
      :error="llmDialogError"
      :requests="llmDialogRequests"
      :live="llmDialogLive"
      :empty-text="llmDialogEmptyText"
    />

  <el-dialog
    v-model="reviewIntervalOpen"
    title="定时复盘设置"
    width="min(440px, 96vw)"
    data-testid="director-review-interval-dialog"
    @closed="reviewIntervalError = ''"
  >
    <p class="muted" style="margin-top: 0">
      设置模型训练专家自动复盘项目的间隔（分钟），0 表示不开启复盘；保存后立即生效。
    </p>
    <label style="display: block">
      定时复盘间隔
      <div class="row" style="gap: 8px; align-items: center; margin-top: 6px">
        <input
          id="director-review-interval-input"
          v-model.number="reviewIntervalInput"
          class="director-review-interval-input"
          type="number"
          min="0"
          step="1"
          data-testid="director-review-interval-input"
          placeholder="每 N 分钟"
          :disabled="!projectId || reviewIntervalSaving"
          aria-label="定时复盘间隔（分钟），0 表示不开启复盘"
        />
        <span class="director-review-interval-unit">分钟</span>
      </div>
    </label>
    <p v-if="reviewIntervalIsZero" class="muted director-review-interval-off" data-testid="director-review-interval-off" style="margin: 6px 0 0">0 表示不开启复盘</p>
    <p v-if="reviewIntervalError" class="failure-box director-review-interval-error" role="alert" data-testid="director-review-interval-error" style="margin: 8px 0 0">{{ reviewIntervalError }}</p>
    <div class="row" style="justify-content: flex-end; margin-top: 12px">
      <button type="button" class="small" data-testid="director-review-interval-cancel" :disabled="reviewIntervalSaving" @click="reviewIntervalOpen = false">取消</button>
      <button
        type="button"
        class="small primary director-review-interval-save"
        data-testid="director-review-interval-save"
        :disabled="!projectId || reviewIntervalSaving || !reviewIntervalValid"
        :title="reviewIntervalTitle"
        @click="saveReviewInterval"
      >{{ reviewIntervalSaving ? '保存中…' : '保存' }}</button>
    </div>
  </el-dialog>
  </div>
</template>

<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, ref, toRaw, watch } from 'vue'
import { api, compactDirector, exportDirectorChat, getDirectorLlmRequests, getDirectorReviewSettings, getDirectorSummary, listDirectorReviews, saveDirectorReviewSettings, streamGet, streamRequest, triggerDirectorReview } from '../api/client'
import type { ChatAttachment, ChatSegment, ChatSummaryInfo, ContextUsage, DirectorReview, DirectorReviewFinding, DirectorReviewSuggestion, LlmRequestLog, StrategyJobStatus } from '../api/types'
import { usePolling } from '../utils/usePolling'
import ContextMeter from './ContextMeter.vue'
import LlmRequestDialog from './LlmRequestDialog.vue'
import { useLlmRequestDialog } from '../composables/useLlmRequestDialog'
import { useUiStore } from '../stores/ui'
import { errText, fmtDateTime, summaryMetaText } from '../utils/format'
import { localChatTime, messageCopyText, streamSegKey, toolArgsJson, appendStreamDelta as appendStreamDeltaTo } from '../utils/chatHelpers'
import { useFollowScroll } from '../composables/useFollowScroll'
import { toolLabel } from '../utils/toolLabels'
import { resolveContextWarning } from '../utils/contextWarning'
import ToolList from './ToolList.vue'
import ReasoningBlock from './ReasoningBlock.vue'
import MessageBubble from './MessageBubble.vue'
import { copyCodeFromClick } from '../utils/clipboard'
import { renderMarkdown } from '../utils/markdown'
import { useMessageCopy } from '../utils/useMessageCopy'
import { splitHighlight } from '../utils/chatSearch'
import { useChatSearch } from '../utils/useChatSearch'
import { useStreamMarkdown } from '../utils/useStreamMarkdown'
import { useChatInput, type ChatCommand } from '../utils/useChatInput'
import ChatInputOverlays from './ChatInputOverlays.vue'
import { downloadTextFile } from '../utils/download'
import { CHAT_ATTACHMENT_ACCEPT, useChatAttachments } from '../utils/useChatAttachments'
import ChatAttachmentChips from './ChatAttachmentChips.vue'

interface DirectorTool {
  name: string
  ok?: boolean
  summary?: string
  purpose?: string
  args?: any
  output?: string
  created_at?: string | null
}

interface DirectorMessage {
  id: number | null
  role: string
  content: string
  reasoning?: string
  tools?: DirectorTool[]
  segments?: ChatSegment[] | null
  created_at?: string | null
  pending?: boolean
  queued?: boolean
  status?: string
  optimistic?: boolean
  /** 消息发起人；平台复盘事件为 null */
  user_id?: number | null
  /** 平台推送的复盘事件（role=user 但非用户本人发言） */
  is_platform?: boolean
  /** 用户消息的附件描述列表 */
  attachments?: ChatAttachment[] | null
}

interface DirectorCompression {
  compacted: boolean
  dropped_messages: number
  kept_messages: number
  summary_tokens: number
  total_messages: number
  summary?: string | null
}

interface DirectorHistory {
  messages?: DirectorMessage[] | null
  generating?: boolean
  system_prompt?: string | null
  available_tools?: { name: string; description?: string | null }[] | null
  agent_ready?: boolean
  can_send?: boolean
  context?: ContextUsage | null
  compression?: DirectorCompression | null
}

interface StreamSegment extends ChatSegment {
  argsText?: string
  status?: 'running' | 'ok' | 'warn'
}

const props = defineProps<{
  projectId: number
  goalId?: number
}>()

/** 模型训练专家生成战略完成（父组件可据此刷新战略面板） */
const emit = defineEmits<{ (e: 'strategy-generated', goalId: number | null): void }>()

const messages = ref<DirectorMessage[]>([])
const tools = ref<{ name: string; description?: string | null }[]>([])
const systemPrompt = ref('')
const context = ref<ContextUsage | null>(null)
const compression = ref<DirectorCompression | null>(null)
const agentReady = ref<boolean | null>(null)
const canSend = ref(false)
const generating = ref(false)
// 桌面端：模型训练专家对话生成中向主进程上报（阻止系统睡眠 / 托盘显示生成状态）
const runningKey = `director:${props.projectId}`
watch(generating, (v) => {
  try {
    useUiStore().setRunningChat(runningKey, v)
  } catch {
    /* 未安装 Pinia 的单测环境忽略 */
  }
}, { immediate: true })
const loading = ref(false)
const streaming = ref(false)
const streamMode = ref<'post' | 'reconnect' | ''>('')
const streamSegments = ref<StreamSegment[]>([])
const streamStartedAt = ref('')
const input = ref('')
const inputRef = ref<HTMLTextAreaElement | null>(null)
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
} = useChatAttachments()
/** 待发送附件（模板 v-for 用） */
const pendingAttachList = computed<ChatAttachment[]>(() => pendingAttachments.value)

function hasAttachments(list: any): boolean {
  // 模板里的 list 可能来自 draft（reactive Proxy），Array.isArray(Proxy) 为 false，需先 toRaw
  const raw = toRaw(list)
  return Array.isArray(raw) && raw.length > 0
}

/** textarea paste：剪贴板里有图片 / 文件时上传（纯文本粘贴不拦截） */
function onDirectorPaste(e: ClipboardEvent) {
  if (onAttachPaste(e)) e.preventDefault()
}

/** 停止请求已受理：按钮显示「停止中…」，SSE stopped / done 或流结束后恢复 */
const stoppingDirector = ref(false)

/** 排队消息撤回：正在撤回的排队项 key 与错误提示 */
const cancelQueuedBusyKey = ref<string | null>(null)
const cancelQueuedError = ref('')

function queuedDirectorKey(item: { msg: DirectorMessage; index: number }): string {
  return item.msg.id !== null && item.msg.id !== undefined ? `id:${item.msg.id}` : `local:${item.index}:${item.msg.content}`
}

/**
 * 排队消息刚提交时本地只有乐观项（id=null）；撤回前按「内容 + status=queued」回查历史拿到真实 id
 * （ProjectDirectorMessage.id，用于 DELETE /director/messages/{id}/queue）。
 */
async function resolveDirectorQueuedId(
  pid: number,
  msg: DirectorMessage,
  all: { msg: DirectorMessage; index: number }[],
): Promise<number | null> {
  if (msg.id !== null && msg.id !== undefined) return msg.id
  try {
    const goalId = currentGoalId()
    const url = `/projects/${pid}/director/messages${goalId != null ? `?goal_id=${goalId}` : ''}`
    const res = await api.get<DirectorHistory>(url)
    const list = Array.isArray(res?.messages) ? res.messages : []
    const claimed = new Set<number>()
    for (const it of all) {
      if (it.msg.id !== null && it.msg.id !== undefined) claimed.add(it.msg.id)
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

/** 撤回仍在排队中的模型训练专家消息（messageId 为 ProjectDirectorMessage.id） */
async function cancelQueuedDirector(item: { msg: DirectorMessage; index: number }) {
  const pid = props.projectId
  const key = queuedDirectorKey(item)
  if (!pid || cancelQueuedBusyKey.value !== null) return
  const { ElMessage } = await import('element-plus/es/components/message/index')
  cancelQueuedBusyKey.value = key
  cancelQueuedError.value = ''
  const id = await resolveDirectorQueuedId(pid, item.msg, queuedMessages.value)
  if (props.projectId !== pid) return
  if (id === null) {
    const msg = '无法定位排队消息，请刷新后重试'
    cancelQueuedError.value = msg
    ElMessage.error(msg)
    cancelQueuedBusyKey.value = null
    return
  }
  try {
    await api.del(`/projects/${pid}/director/messages/${id}/queue`)
    if (props.projectId !== pid) return
    messages.value = messages.value.filter((m) => m.id !== id && !(m.id === null && m.content === item.msg.content && msgQueued(m)))
    ElMessage.success('已撤回排队消息')
  } catch (e) {
    if (props.projectId !== pid) return
    const status = Number((e as any)?.status)
    const msg =
      status === 409 ? '消息已进入本轮请求，无法撤回' : status === 404 ? '消息不存在或已失效' : errText(e)
    cancelQueuedError.value = msg
    ElMessage.error(msg)
    if (status === 409 || status === 404) {
      // 已进入本轮 / 已失效：从排队区移除；409 时刷新历史（该消息会作为本轮 user 消息出现）
      messages.value = messages.value.filter(
        (m) => !((m.id === id || (m.id === null && m.content === item.msg.content)) && msgQueued(m)),
      )
      if (status === 409) void loadMessages({ force: true, silent: true, skipReattach: true })
    }
  } finally {
    if (cancelQueuedBusyKey.value === key) cancelQueuedBusyKey.value = null
  }
}
/* ---------- 输入框体验原语：草稿 / 历史 / / 命令 / Esc 停止（无实验提及数据源，@ 不弹面板） ---------- */

/** 模型训练专家对话停止当前回合（预留接口 POST /projects/{id}/director-chat/stop；404/405 优雅降级） */
async function stopDirectorFromInput() {
  const pid = props.projectId
  if (!pid) return
  const { ElMessage } = await import('element-plus/es/components/message/index')
  if (!streaming.value && !generating.value) {
    ElMessage.info('当前没有进行中的回合')
    return
  }
  try {
    const res = await api.post<{ ok?: boolean; active?: boolean; stopping?: boolean }>(`/projects/${pid}/director-chat/stop`, {
      reason_code: 'other',
      reason_label: '用户主动停止',
      note: '',
    })
    if (props.projectId !== pid) return
    if (res && res.active === false) {
      ElMessage.info('当前没有进行中的回合')
    } else {
      // 停止已受理：按钮进入「停止中…」，等 SSE stopped / done 或流结束恢复
      stoppingDirector.value = true
      ElMessage.success('已请求停止')
    }
  } catch (e) {
    if (props.projectId !== pid) return
    const msg = errText(e)
    error.value = msg
    ElMessage.error(msg)
  }
}

const directorChatCommands: ChatCommand[] = [
  { name: 'compact', description: '压缩较早的模型训练专家对话上下文', run: () => compactContext() },
  { name: 'export', description: '导出对话为 Markdown', run: () => exportChat() },
  { name: 'stop', description: '停止当前回合生成', run: () => stopDirectorFromInput() },
]

const {
  mentionOpen: directorMentionOpen,
  mentionItems: directorMentionItems,
  mentionIndex: directorMentionIndex,
  selectMention: selectDirectorMention,
  setMentionIndex: setDirectorMentionIndex,
  commandOpen: directorCommandOpen,
  commandItems: directorCommandItems,
  commandIndex: directorCommandIndex,
  selectCommand: selectDirectorCommand,
  setCommandIndex: setDirectorCommandIndex,
  helpOpen: directorHelpOpen,
  helpCommands: directorHelpCommands,
  closeHelp: closeDirectorHelp,
  recordHistory: recordDirectorHistory,
  clearDraft: clearDirectorInputDraft,
  onKeydown: onDirectorInputKeydown,
} = useChatInput({
  kind: 'director',
  id: () => props.projectId,
  input,
  textarea: inputRef,
  // 模型训练专家面板暂无可靠的提及数据源：输入 @ 不弹面板
  mentions: () => [],
  commands: directorChatCommands,
  send: () => send(),
  stop: () => stopDirectorFromInput(),
})

const error = ref('')
const compacting = ref(false)
const compactError = ref('')
/** 对话导出 Markdown 状态：导出中禁用按钮防重复点击，失败显示错误条且不影响消息 */
const exporting = ref(false)
const exportError = ref('')
const canExportDirector = computed(
  () => !!props.projectId && canSend.value && messages.value.length > 0 && !loading.value && !exporting.value,
)
const directorExportTitle = computed(() => {
  if (exporting.value) return '正在导出对话…'
  if (!props.projectId) return '未选择项目'
  if (!canSend.value) return '仅项目创建者可导出对话'
  if (!messages.value.length) return '暂无可导出的对话'
  if (loading.value) return '对话加载中…'
  return '导出对话为 Markdown 文件'
})
/** 当前滚动压缩摘要的查看状态：每次打开重新拉取，失败可重试，切换项目时重置 */
const summaryOpen = ref(false)
const summaryLoading = ref(false)
const summaryError = ref('')
const summary = ref<ChatSummaryInfo | null>(null)
const summaryMeta = computed(() => summaryMetaText(summary.value))
let summarySeq = 0

/** 拉取当前项目的模型训练专家滚动摘要；seq/项目校验确保过期响应被忽略 */
async function loadSummary() {
  const pid = props.projectId
  const seq = ++summarySeq
  if (!pid) {
    summaryLoading.value = false
    summaryError.value = ''
    summary.value = null
    return
  }
  summaryLoading.value = true
  summaryError.value = ''
  try {
    const res = await getDirectorSummary(pid)
    if (seq !== summarySeq || props.projectId !== pid) return
    summary.value = res && typeof res === 'object' ? res : null
  } catch (e) {
    if (seq !== summarySeq || props.projectId !== pid) return
    summaryError.value = errText(e)
  } finally {
    if (seq === summarySeq) summaryLoading.value = false
  }
}

/** 打开时拉取摘要；收起时使在飞请求失效，下次打开重新拉取 */
function toggleSummary() {
  if (!props.projectId) return
  if (summaryOpen.value) {
    summaryOpen.value = false
    summarySeq += 1
    summaryLoading.value = false
    summaryError.value = ''
    return
  }
  summaryOpen.value = true
  summary.value = null
  summaryError.value = ''
  void loadSummary()
}

function retrySummary() {
  void loadSummary()
}

/* ---------- 模型训练专家复盘：触发 / 最近记录 / 运行中轮询 ---------- */

const REVIEW_POLL_INTERVAL = 2500
const REVIEW_LIST_LIMIT = 5
const reviewRecords = ref<DirectorReview[]>([])
const reviewLoading = ref(false)
const reviewStarting = ref(false)
const reviewError = ref('')
const reviewOpen = ref(true)
let reviewSeq = 0

const latestReview = computed<DirectorReview | null>(() => (reviewRecords.value.length ? reviewRecords.value[0] : null))
const historyReviews = computed<DirectorReview[]>(() => reviewRecords.value.slice(1))
const reviewRunning = computed(() => reviewRecords.value.some((r) => r && r.status === 'running'))
const reviewBtnText = computed(() => (reviewStarting.value ? '触发中…' : reviewRunning.value ? '复盘中…' : '复盘'))
const reviewBtnTitle = computed(() => {
  if (!props.projectId) return '未选择项目'
  if (reviewStarting.value) return '正在触发复盘…'
  if (reviewRunning.value) return '复盘进行中…'
  return '让模型训练专家复盘协调者近期行为与实验，并给出建议'
})

function reviewDetails(r: DirectorReview | null): Record<string, any> {
  const d = r?.details
  return d && typeof d === 'object' ? (d as Record<string, any>) : {}
}

function reviewRecordSummary(r: DirectorReview | null): string {
  if (!r) return ''
  const details = reviewDetails(r)
  const text = String(r.summary || details.summary || '').trim()
  if (text) return text.length > 160 ? text.slice(0, 160) + '…' : text
  if (r.status === 'failed') return String(r.error || '复盘失败')
  if (r.status === 'running') return '复盘进行中…'
  return '（无摘要）'
}

const reviewSummary = computed(() => reviewRecordSummary(latestReview.value))
const reviewFindings = computed<DirectorReviewFinding[]>(() => {
  const list = reviewDetails(latestReview.value).findings
  return Array.isArray(list) ? list.filter((f) => f && typeof f === 'object') : []
})
const reviewSuggestions = computed<DirectorReviewSuggestion[]>(() => {
  const list = reviewDetails(latestReview.value).suggestions
  return Array.isArray(list) ? list.filter((s) => s && typeof s === 'object') : []
})
const reviewMessage = computed(() => {
  const r = latestReview.value
  if (!r) return ''
  return String(r.coordinator_message || reviewDetails(r).coordinator_message || '').trim()
})

function reviewStatusText(status: unknown): string {
  const s = String(status || '')
  if (s === 'running') return '进行中'
  if (s === 'done') return '已完成'
  if (s === 'failed') return '失败'
  return s || '未知状态'
}

function reviewTriggerText(trigger: unknown): string {
  const t = String(trigger || '')
  if (t === 'scheduled') return '定时复盘'
  if (t === 'manual') return '手动复盘'
  return t || '复盘'
}

function severityText(severity: unknown): string {
  const s = String(severity || '').trim().toLowerCase()
  if (!s) return '提示'
  if (s === 'high' || s === 'critical' || s === '严重' || s === '高') return '高'
  if (s === 'medium' || s === 'warning' || s === '中') return '中'
  if (s === 'low' || s === 'info' || s === '低') return '低'
  return String(severity)
}

function severityClass(severity: unknown): string {
  const s = String(severity || '').trim().toLowerCase()
  if (s === 'high' || s === 'critical' || s === '严重' || s === '高') return 'sev-high'
  if (s === 'medium' || s === 'warning' || s === '中') return 'sev-medium'
  if (s === 'low' || s === 'info' || s === '低') return 'sev-low'
  return 'sev-default'
}

function normalizeReviews(res: any): DirectorReview[] {
  const list = res && Array.isArray(res.reviews) ? res.reviews : []
  return list.filter((r: any) => r && typeof r === 'object').slice() as DirectorReview[]
}

/** 拉取最近复盘记录；仅在最新记录仍为 running 时启动轮询 */
async function fetchReviews(pid: number, goalId: number | null, opts: { silent?: boolean } = {}): Promise<DirectorReview[] | null> {
  const seq = ++reviewSeq
  if (!opts.silent) reviewLoading.value = true
  try {
    const res = await listDirectorReviews(pid, { goalId, limit: REVIEW_LIST_LIMIT })
    if (seq !== reviewSeq || props.projectId !== pid || currentGoalId() !== goalId) return null
    const list = normalizeReviews(res)
    reviewRecords.value = list
    if (!list.some((r) => r.status === 'running')) reviewPoll.stop()
    return list
  } catch (e) {
    if (seq !== reviewSeq || props.projectId !== pid || currentGoalId() !== goalId) return null
    reviewError.value = errText(e)
    reviewPoll.stop()
    return null
  } finally {
    if (seq === reviewSeq) reviewLoading.value = false
  }
}

async function pollReviews(): Promise<void> {
  const pid = props.projectId
  if (!pid) {
    reviewPoll.stop()
    return
  }
  const goalId = currentGoalId()
  const list = await fetchReviews(pid, goalId, { silent: true })
  if (list && !list.some((r) => r.status === 'running')) reviewPoll.stop()
}

const reviewPoll = usePolling(pollReviews, { interval: REVIEW_POLL_INTERVAL, immediate: true })

async function loadReviews() {
  const pid = props.projectId
  reviewSeq += 1
  reviewRecords.value = []
  reviewError.value = ''
  reviewPoll.stop()
  if (!pid) {
    reviewLoading.value = false
    return
  }
  const list = await fetchReviews(pid, currentGoalId())
  if (list && list.some((r) => r.status === 'running') && !reviewPoll.isRunning()) reviewPoll.start()
}

async function triggerReview() {
  const pid = props.projectId
  if (!pid || reviewStarting.value || reviewRunning.value) return
  const goalId = currentGoalId()
  reviewStarting.value = true
  reviewError.value = ''
  reviewOpen.value = true
  try {
    const res = await triggerDirectorReview(pid, { goal_id: goalId ?? null })
    if (props.projectId !== pid) return
    if (res && res.started === false) {
      reviewError.value = String(res.reason || '复盘未能启动')
      reviewPoll.stop()
      return
    }
    const created = res && res.review && typeof res.review === 'object' ? (res.review as DirectorReview) : null
    if (created) {
      reviewRecords.value = [created, ...reviewRecords.value.filter((r) => r.id !== created.id)]
    } else {
      await fetchReviews(pid, currentGoalId(), { silent: true })
    }
    if (reviewRunning.value) {
      if (!reviewPoll.isRunning()) reviewPoll.start()
    } else {
      // 触发成功但后端已直接返回终态（少见）：再拉一次最新列表
      await fetchReviews(pid, currentGoalId(), { silent: true })
      if (reviewRunning.value && !reviewPoll.isRunning()) reviewPoll.start()
    }
  } catch (e) {
    if (props.projectId === pid) {
      reviewError.value = errText(e)
      reviewPoll.stop()
    }
  } finally {
    reviewStarting.value = false
  }
}

/* ---------- 定时复盘设置（GET/PUT /projects/{pid}/director/review-settings；0 表示不开启复盘） ---------- */

const reviewIntervalInput = ref<number | string>(0)
/** 当前已保存生效的复盘间隔（页面展示用；编辑中的输入不影响它） */
const reviewIntervalSaved = ref<number | string>(0)
const reviewIntervalSaving = ref(false)
const reviewIntervalError = ref('')
const reviewIntervalOpen = ref(false)
let reviewIntervalSeq = 0

/** 页面展示的当前生效复盘间隔 */
const reviewIntervalDisplay = computed(() => {
  const n = Number(reviewIntervalSaved.value)
  return Number.isFinite(n) && n >= 0 ? `${Math.trunc(n)} 分钟` : '—'
})

/** 打开编辑弹窗：以当前生效值回填输入框 */
function openReviewIntervalDialog() {
  if (!props.projectId) return
  reviewIntervalError.value = ''
  reviewIntervalInput.value = reviewIntervalSaved.value
  reviewIntervalOpen.value = true
}

const reviewIntervalValid = computed(() => {
  const raw = reviewIntervalInput.value
  if (raw === '' || raw === null || raw === undefined) return false
  const n = Number(raw)
  return Number.isFinite(n) && Number.isInteger(n) && n >= 0 && n <= 10080
})
const reviewIntervalIsZero = computed(() => reviewIntervalValid.value && Number(reviewIntervalInput.value) === 0)
const reviewIntervalTitle = computed(() => {
  if (!props.projectId) return '未选择项目'
  if (!reviewIntervalValid.value) return '请输入非负整数分钟数（0 表示不开启复盘）'
  return reviewIntervalIsZero.value
    ? '保存：0 表示不开启定时复盘'
    : `保存：每 ${Number(reviewIntervalInput.value)} 分钟由模型训练专家自动复盘一次`
})

async function loadReviewInterval() {
  const pid = props.projectId
  const seq = ++reviewIntervalSeq
  reviewIntervalError.value = ''
  if (!pid) return
  try {
    const res = await getDirectorReviewSettings(pid)
    if (seq !== reviewIntervalSeq || props.projectId !== pid) return
    const n = Number(res && (res as any).interval_minutes)
    const saved = Number.isFinite(n) && n >= 0 ? Math.trunc(n) : 0
    reviewIntervalSaved.value = saved
    reviewIntervalInput.value = saved
  } catch (e) {
    if (seq !== reviewIntervalSeq || props.projectId !== pid) return
    reviewIntervalError.value = errText(e)
  }
}

async function saveReviewInterval() {
  const pid = props.projectId
  if (!pid || reviewIntervalSaving.value) return
  if (!reviewIntervalValid.value) {
    reviewIntervalError.value = '请输入非负整数分钟数（0 表示不开启复盘）'
    return
  }
  const minutes = Math.trunc(Number(reviewIntervalInput.value))
  reviewIntervalSaving.value = true
  reviewIntervalError.value = ''
  try {
    const res = await saveDirectorReviewSettings(pid, minutes)
    if (props.projectId !== pid) return
    const saved = Number(res && (res as any).interval_minutes)
    const finalMinutes = Number.isFinite(saved) && saved >= 0 ? Math.trunc(saved) : minutes
    reviewIntervalSaved.value = finalMinutes
    reviewIntervalInput.value = finalMinutes
    reviewIntervalOpen.value = false
    const { ElMessage } = await import('element-plus/es/components/message/index')
    ElMessage.success('定时复盘设置已保存')
  } catch (e) {
    if (props.projectId === pid) reviewIntervalError.value = errText(e)
  } finally {
    reviewIntervalSaving.value = false
  }
}

function resetReviewIntervalState() {
  reviewIntervalSeq += 1
  reviewIntervalSaving.value = false
  reviewIntervalError.value = ''
  reviewIntervalInput.value = 0
  reviewIntervalSaved.value = 0
  reviewIntervalOpen.value = false
}

/* ---------- 模型训练专家生成战略（POST /projects/{pid}/strategy/generate，后台任务轮询状态） ---------- */

const strategyGenerating = ref(false)
const strategyStatus = ref('')
const strategyError = ref('')
let strategyPollTimer: number | undefined
let strategyPollSeq = 0

const strategyBtnText = computed(() => (strategyGenerating.value ? '生成中…' : '模型训练专家生成战略'))
const strategyBtnTitle = computed(() => {
  if (!props.projectId) return '未选择项目'
  if (!props.goalId) return '请先在目标详情页查看一个目标后再生成战略'
  if (strategyGenerating.value) return '正在生成战略，请稍候…'
  return '让模型训练专家基于对话上下文为该目标生成研究战略'
})

function stopStrategyPoll() {
  strategyPollSeq += 1
  if (strategyPollTimer !== undefined) {
    window.clearTimeout(strategyPollTimer)
    strategyPollTimer = undefined
  }
}

function scheduleStrategyPoll(delay = 1000) {
  if (strategyPollTimer !== undefined) window.clearTimeout(strategyPollTimer)
  strategyPollTimer = window.setTimeout(() => {
    strategyPollTimer = undefined
    void pollStrategy()
  }, delay)
}

function resetStrategyState() {
  stopStrategyPoll()
  strategyGenerating.value = false
  strategyStatus.value = ''
  strategyError.value = ''
}

async function generateStrategy() {
  const pid = props.projectId
  const rawGoal = props.goalId
  const gid = rawGoal !== undefined && rawGoal !== null && Number.isFinite(Number(rawGoal)) && Number(rawGoal) > 0
    ? Math.trunc(Number(rawGoal))
    : null
  if (!pid || !gid || strategyGenerating.value) return
  stopStrategyPoll()
  const seq = strategyPollSeq
  strategyGenerating.value = true
  strategyStatus.value = ''
  strategyError.value = ''
  try {
    const st = await api.post<StrategyJobStatus>(`/projects/${pid}/strategy/generate`, { goal_id: gid })
    if (seq !== strategyPollSeq || props.projectId !== pid || currentGoalId() !== gid) return
    if (st && st.error) {
      strategyGenerating.value = false
      strategyError.value = st.error
      const { ElMessage } = await import('element-plus/es/components/message/index')
      ElMessage.error(st.error)
      return
    }
    if (st && (st.running || st.already)) {
      strategyStatus.value = '战略生成中…'
      scheduleStrategyPoll(1000)
      return
    }
    strategyGenerating.value = false
    strategyStatus.value = '战略已生成'
    emit('strategy-generated', gid)
    const { ElMessage } = await import('element-plus/es/components/message/index')
    ElMessage.success('战略已生成')
  } catch (e) {
    if (seq !== strategyPollSeq || props.projectId !== pid || currentGoalId() !== gid) return
    strategyGenerating.value = false
    const msg = errText(e)
    strategyError.value = msg
    const { ElMessage } = await import('element-plus/es/components/message/index')
    if (Number((e as any)?.status) === 409 || msg.includes('AGENT_NOT_CONFIGURED')) {
      ElMessage.warning(msg.includes('AGENT_NOT_CONFIGURED') ? '请先完成个人 Agent 配置，再生成研究战略' : msg || '请先完成模型配置，再生成研究战略')
    } else {
      ElMessage.error(msg)
    }
  }
}

async function pollStrategy() {
  const pid = props.projectId
  const gid = currentGoalId()
  if (!pid || !gid || !strategyGenerating.value) return
  const seq = strategyPollSeq
  try {
    const st = await api.get<StrategyJobStatus>(`/projects/${pid}/strategy/status?goal_id=${gid}`)
    if (seq !== strategyPollSeq || props.projectId !== pid || currentGoalId() !== gid) return
    if (st && st.running) {
      scheduleStrategyPoll(1000)
      return
    }
    strategyGenerating.value = false
    strategyStatus.value = ''
    if (st && st.error) {
      strategyError.value = st.error
      const { ElMessage } = await import('element-plus/es/components/message/index')
      ElMessage.error(st.error)
      return
    }
    strategyStatus.value = '战略已生成'
    emit('strategy-generated', gid)
    const { ElMessage } = await import('element-plus/es/components/message/index')
    ElMessage.success('战略已生成')
  } catch (e) {
    if (seq !== strategyPollSeq || props.projectId !== pid || currentGoalId() !== gid) return
    strategyGenerating.value = false
    strategyError.value = errText(e)
  }
}
function resetReviewState() {
  reviewSeq += 1
  reviewPoll.stop()
  reviewRecords.value = []
  reviewLoading.value = false
  reviewStarting.value = false
  reviewError.value = ''
  reviewOpen.value = true
}

/* ---------- 消息对应的 LLM 请求弹窗（实时轮询） ---------- */
// 弹窗状态、首次拉取、1.5s 轮询、令牌防过期、关闭/卸载清理统一由 useLlmRequestDialog 负责
interface DirectorLlmQuery {
  messageId?: number
  latest?: boolean
}

/** 当前是否处于生成中（流式气泡或后台仍在生成） */
function directorTurnActive(): boolean {
  return streaming.value || generating.value
}

const {
  dialogOpen: llmDialogOpen,
  dialogVisible: llmDialogVisible,
  title: llmDialogTitle,
  loading: llmDialogLoading,
  error: llmDialogError,
  requests: llmDialogRequests,
  live: llmDialogLive,
  emptyText: llmDialogEmptyText,
  open: openLlmDialog,
  close: closeLlmDialog,
  reset: resetLlmDialog,
} = useLlmRequestDialog({
  fetcher: null,
  // 打开时绑定 pid/projectId：切换项目后忽略在飞响应、不再轮询，弹窗仍打开时自动重置
  context: computed<number | null>(() => props.projectId ?? null),
  isLive: directorTurnActive,
  initialLive: (q: DirectorLlmQuery | null) => !!q?.latest && directorTurnActive(),
})

/** 打开某条消息对应的 LLM 请求：已落库按 messageId 查询；未落库时生成中查最近一轮，否则空态 */
function openMessageLlmRequests(msg: DirectorMessage) {
  const pid = props.projectId
  if (!pid) return
  const base = { context: pid as number | null }
  if (msg.id === null || msg.id === undefined) {
    if (directorTurnActive()) {
      openLlmDialog({ ...base, title: '本轮 LLM 请求', query: { latest: true }, fetcher: () => getDirectorLlmRequests(pid, { latest: true }) })
    } else {
      openLlmDialog({
        ...base,
        title: '模型训练专家 · 查看 LLM 请求',
        query: null,
        emptyText: '这条消息尚未保存，暂无对应的 LLM 请求记录',
      })
    }
    return
  }
  const messageId = msg.id
  openLlmDialog({
    ...base,
    title: '模型训练专家 · 查看 LLM 请求',
    query: { messageId },
    fetcher: () => getDirectorLlmRequests(pid, { messageId }),
  })
}

/** 流式气泡上的“查看本次请求”：查询最近一轮 / 进行中的请求 */
function openStreamingLlmRequests() {
  const pid = props.projectId
  if (!pid) return
  openLlmDialog({ title: '本轮 LLM 请求', context: pid, query: { latest: true }, fetcher: () => getDirectorLlmRequests(pid, { latest: true }) })
}
/* ---------- 最后一条用户消息的原地编辑与重新发送 ---------- */

const editingMsgId = ref<number | null>(null)
const editText = ref('')
const editError = ref('')
const editSaving = ref(false)

/** 当前对话中最后一条已落库用户消息的 id（仅最后一条可编辑） */
const lastUserMessageId = computed<number | null>(() => {
  const list = messages.value
  for (let i = list.length - 1; i >= 0; i--) {
    const m = list[i]
    if (m && m.role === 'user' && !isPlatformDirectorEvent(m) && m.id !== null && m.id !== undefined) return m.id
  }
  return null
})

/** 是否存在排队中/待保存的用户消息（存在时不允许编辑重发） */
const hasQueuedDirectorUser = computed(() =>
  messages.value.some((m) => m.role === 'user' && !isPlatformDirectorEvent(m) && (msgQueued(m) || msgPending(m))),
)

function isEditingDirectorMsg(m: DirectorMessage): boolean {
  return editingMsgId.value !== null && m.id !== null && m.id !== undefined && m.role === 'user' && m.id === editingMsgId.value
}

function canEditDirectorMsg(m: DirectorMessage): boolean {
  return (
    m.role === 'user' &&
    !isPlatformDirectorEvent(m) &&
    m.id !== null &&
    m.id !== undefined &&
    m.id === lastUserMessageId.value &&
    canSend.value &&
    !directorTurnActive() &&
    !msgQueued(m) &&
    !msgPending(m) &&
    !hasQueuedDirectorUser.value &&
    !editSaving.value &&
    editingMsgId.value === null
  )
}

function startEditDirectorMsg(m: DirectorMessage) {
  if (!canEditDirectorMsg(m)) return
  editingMsgId.value = m.id
  editText.value = String(m.content || '')
  editError.value = ''
}

function cancelEditDirector() {
  if (editSaving.value) return
  editingMsgId.value = null
  editText.value = ''
  editError.value = ''
}

const queueBusy = ref(false)
const threadRef = ref<HTMLElement | null>(null)
// 跟随到底部的滚动状态机（滚动监听 / 滚轮放开跟随 / 滚到底部）统一由 useFollowScroll 提供
const { follow, trackScroll, onUserWheel, scrollToBottom, followToLatest, resetScrollTracking } = useFollowScroll(
  threadRef,
  { threshold: 80 },
)

/** 滚动到对话内搜索的当前匹配消息（测试环境可能没有 scrollIntoView） */
function scrollToDirectorSearchMatch(index: number) {
  const root = threadRef.value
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
  input: directorSearchInput,
  query: directorSearchQuery,
  matches: directorSearchMatches,
  currentIndex: directorSearchCurrentIndex,
  currentMessageIndex: directorSearchCurrentMessageIndex,
  matchedIndexes: directorSearchMatchedIndexes,
  countText: directorSearchCountText,
  apply: applyDirectorSearch,
  step: stepDirectorSearch,
  jump: jumpDirectorSearch,
  clear: clearDirectorSearch,
} = useChatSearch(messages, scrollToDirectorSearchMatch)

/* ---------- 长对话渲染：默认只渲染最近 60 条，每次向前补 40 条 ---------- */

const CHAT_INITIAL_VISIBLE = 60
const CHAT_LOAD_STEP = 40
/** 已渲染的时间线条数（从最新往前数）；窗口拖动/缩放不参与计算 */
const chatVisibleCount = ref(CHAT_INITIAL_VISIBLE)
/** 搜索时直接渲染全部消息，避免只匹配到已渲染的部分 */
const visibleMessages = computed<DirectorMessage[]>(() => {
  const list = messages.value
  if (directorSearchQuery.value) return list
  const n = chatVisibleCount.value
  if (!Number.isFinite(n) || n >= list.length) return list
  return list.slice(list.length - n)
})
const hiddenMessageCount = computed(() => Math.max(0, messages.value.length - visibleMessages.value.length))
const loadEarlierStep = computed(() => Math.min(CHAT_LOAD_STEP, hiddenMessageCount.value))

/** 向前补渲染更早的消息，并保持当前阅读位置不跳动 */
function loadEarlierMessages() {
  if (!hiddenMessageCount.value) return
  const el = threadRef.value
  const prevHeight = el ? el.scrollHeight : 0
  const prevTop = el ? el.scrollTop : 0
  chatVisibleCount.value = Math.min(messages.value.length, chatVisibleCount.value + CHAT_LOAD_STEP)
  nextTick(() => {
    const node = threadRef.value
    if (!node) return
    node.scrollTop = node.scrollHeight - prevHeight + prevTop
  })
}

function directorMsgLabel(m: DirectorMessage | undefined): string {
  if (!m) return '消息'
  if (m.role === 'user') return isPlatformDirectorEvent(m) ? '平台事件' : '我'
  if (m.role === 'assistant') return '模型训练专家'
  if (m.role === 'system') return '系统提示'
  if (m.role === 'feedback') return '反馈'
  return String(m.role || '消息')
}

const compressionSummary = computed(() => String(compression.value?.summary || '').trim())
const compressionStatusText = computed(() => {
  const c = compression.value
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
const contextWarning = computed(() => resolveContextWarning(context.value))
let loadSeq = 0
let runSeq = 0
let activeRun = 0
let postAbort: AbortController | null = null
let reconnectAbort: AbortController | null = null
let pendingQueued = ''
/** 本地流收尾期间暂存的排队附件（流结束后随 pendingQueued 自动发送） */
let pendingQueuedAttachments: { ids: number[]; echo: ChatAttachment[] } = { ids: [], echo: [] }

function renderMd(text: string) {
  return renderMarkdown(text || '')
}
/** 流式气泡的节流 Markdown 渲染（历史消息仍走缓存的 renderMd） */
const { mdHtml } = useStreamMarkdown()
const { copyMessage, copyLabel } = useMessageCopy()



function messageCopyKey(msg: DirectorMessage, index: number): string {
  return 'dmsg-' + (msg.id ?? 'local-' + index)
}


function toolName(name: string) {
  return toolLabel(name)
}

function describeToolArgs(ev: any): string {
  const args = ev?.arguments || {}
  if (ev?.name === 'list_files') return args.path || '.'
  if (ev?.name === 'read_file') return args.path || ''
  if (ev?.name === 'search_files') return `「${args.query || ''}」${args.path ? ' · ' + args.path : ''}`
  if (ev?.name === 'run_bash') {
    const cmd = String(args.command || '')
    return cmd.length > 120 ? cmd.slice(0, 120) + '…' : cmd
  }
  if (args && typeof args === 'object') {
    const keys = Object.keys(args)
    if (keys.length) {
      try {
        const s = JSON.stringify(args)
        return s.length > 160 ? s.slice(0, 160) + '…' : s
      } catch {
        return ''
      }
    }
  }
  return ''
}


function streamTextContent(): string {
  return streamSegments.value.filter((s) => s.type === 'text').map((s) => s.text || '').join('')
}

function openAgentSettings() {
  // 延迟读取 store：组件在未安装 Pinia 的环境（如部分视图单测）中也能安全挂载
  try {
    useUiStore().openSettings('config')
  } catch {
    /* 忽略无 Pinia 的场景 */
  }
}

function clearQueuedFlags() {
  messages.value = messages.value.map((m) =>
    m.queued || m.pending || m.status === 'queued' || m.status === 'running'
      ? { ...m, pending: false, queued: false, status: m.status === 'queued' || m.status === 'running' ? 'sent' : m.status }
      : m,
  )
}

/** 历史 DTO 的 status：兼容 queued/running，同时避免与 queued/pending 标记重复显示 */
function msgQueued(m: DirectorMessage): boolean {
  return !!m.queued || String(m.status || '') === 'queued'
}

function msgPending(m: DirectorMessage): boolean {
  return !!m.pending || String(m.status || '') === 'running'
}

/** 将后端时间字符串解析为毫秒时间戳；无法解析时返回 Infinity（排序时放到末尾） */
function directorTimeMs(value?: string | null): number {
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

/** 排队中的用户消息：统一显示在流式块之后（对话最底部），多条按创建时间升序 */
const queuedMessages = computed<{ msg: DirectorMessage; index: number }[]>(() => {
  // 平台复盘事件（排队进入专家对话）不允许用户撤回，单独展示
  const items = messages.value
    .map((msg, index) => ({ msg, index }))
    .filter((item) => msgQueued(item.msg) && !isPlatformDirectorEvent(item.msg))
  items.sort((a, b) => {
    const ta = directorTimeMs(a.msg.created_at)
    const tb = directorTimeMs(b.msg.created_at)
    if (ta === tb) return a.index - b.index
    if (ta === Number.POSITIVE_INFINITY) return 1
    if (tb === Number.POSITIVE_INFINITY) return -1
    return ta - tb
  })
  return items
})

/** 在专家对话流里插入带日期的本地系统提示（不落库，刷新后由调用方补回） */
function appendSystemNote(content: string, createdAt?: string) {
  if (!content) return
  const at = createdAt || localChatTime()
  if (messages.value.some((m) => m.role === 'system' && String(m.content || '') === content && String(m.created_at || '') === at)) return
  messages.value = [...messages.value, { id: null, role: 'system', content, tools: [], created_at: at, pending: true }]
}

/** 服务重启中断：先刷新已落库历史，再结束生成态，避免界面停在半截 */
async function handleInterrupted(pid: number, content: string, createdAt?: string) {
  if (props.projectId !== pid) return
  appendSystemNote(content, createdAt)
  // 本轮流作废：后续事件与发送收尾不再重复处理
  activeRun = 0
  await loadMessages({ force: true, skipReattach: true, silent: true })
  if (props.projectId !== pid) return
  appendSystemNote(content, createdAt)
  streaming.value = false
  streamMode.value = ''
  generating.value = false
  streamSegments.value = []
  streamStartedAt.value = ''
  stoppingDirector.value = false
  error.value = ''
  scrollToBottom()
}

function markUserDelivered(content: string, createdAt?: string) {
  const idx = messages.value.findIndex(
    (m) => m.role === 'user' && m.content === content && (m.queued || m.optimistic),
  )
  if (idx >= 0) {
    const item = messages.value[idx]
    messages.value.splice(idx, 1, {
      ...item,
      pending: false,
      queued: false,
      status: 'sent',
      optimistic: false,
      created_at: createdAt || item.created_at,
    })
    return
  }
  if (content) {
    messages.value = [...messages.value, { id: null, created_at: createdAt || localChatTime(), role: 'user', content, tools: [], pending: false }]
  }
}

function handleStreamEvent(ev: any, pid: number, skipDoneUser = false): { done?: boolean; doneMsg?: any; doneContext?: any; doneCompression?: any; error?: string; idle?: boolean; interrupted?: boolean } {
  if (props.projectId !== pid || !ev || typeof ev !== 'object') return {}
  const evTime = typeof ev.created_at === 'string' && ev.created_at ? ev.created_at : undefined
  if (ev.type === 'reasoning') {
    appendStreamDeltaTo(streamSegments.value, 'reasoning', String(ev.delta ?? ev.text ?? ''), evTime)
    scrollToBottom()
  } else if (ev.type === 'text') {
    appendStreamDeltaTo(streamSegments.value, 'text', String(ev.text ?? ev.delta ?? ''), evTime)
    scrollToBottom()
  } else if (ev.type === 'tool_call') {
    const id = String(ev.id ?? `tool-${streamSegments.value.length}`)
    streamSegments.value.push({
      type: 'tool',
      id,
      name: String(ev.name || 'tool'),
      argsText: describeToolArgs(ev),
      status: 'running',
      summary: '',
      purpose: String(ev.purpose || ev.arguments?.purpose || '').trim(),
      args: ev.arguments && typeof ev.arguments === 'object' ? ev.arguments : undefined,
      created_at: evTime || localChatTime(),
    })
    scrollToBottom()
  } else if (ev.type === 'tool_result') {
    const id = String(ev.id ?? '')
    let t = [...streamSegments.value].reverse().find((x) => x.type === 'tool' && String(x.id || '') === id)
    if (!t) {
      t = {
        type: 'tool',
        id: id || `tool-${streamSegments.value.length}`,
        name: String(ev.name || 'tool'),
        argsText: '',
        status: 'running',
        summary: '',
        args: ev.args && typeof ev.args === 'object' ? ev.args : undefined,
        created_at: evTime || localChatTime(),
      }
      streamSegments.value.push(t)
    }
    t.status = ev.ok === false ? 'warn' : 'ok'
    t.ok = ev.ok !== false
    t.summary = String(ev.summary || '')
    if (ev.name) t.name = String(ev.name)
    if (ev.args && typeof ev.args === 'object') {
      t.args = ev.args
      if (!t.argsText) t.argsText = describeToolArgs({ name: t.name, arguments: ev.args })
    }
    if (typeof ev.output === 'string') t.output = ev.output
    if (!t.purpose) t.purpose = String(ev.purpose || '').trim()
    scrollToBottom()
  } else if (ev.type === 'context') {
    // 工具循环实时推送的上下文占用（含本轮工具调用与工具结果），不必等 done 刷新
    if (ev.context && typeof ev.context === 'object') context.value = ev.context as ContextUsage
  } else if (ev.type === 'user_message') {
    markUserDelivered(String(ev.content || ''), typeof ev.created_at === 'string' ? ev.created_at : undefined)
    scrollToBottom()
  } else if (ev.type === 'stopped') {
    // 用户主动停止：本轮已收尾（随后仍可能有 done 快照），恢复停止按钮
    stoppingDirector.value = false
    appendSystemNote(String(ev.text || '已停止当前回合'), evTime)
    scrollToBottom()
  } else if (ev.type === 'done') {
    stoppingDirector.value = false
    if (ev.user_message && !skipDoneUser) {
      markUserDelivered(String(ev.user_message.content || ''), typeof ev.user_message.created_at === 'string' ? ev.user_message.created_at : undefined)
    }
    const doneContext = ev.context && typeof ev.context === 'object' ? ev.context : null
    const doneCompression = ev.compression && typeof ev.compression === 'object' ? ev.compression : null
    if (doneContext) context.value = doneContext
    if (doneCompression) compression.value = doneCompression
    clearQueuedFlags()
    return { done: true, doneMsg: ev.message, doneContext, doneCompression }
  } else if (ev.type === 'error') {
    stoppingDirector.value = false
    const raw = ev.message ?? ev.detail ?? ev.error ?? '对话失败'
    return { error: typeof raw === 'string' ? raw : JSON.stringify(raw) }
  } else if (ev.type === 'resumed') {
    // 服务重启后已自动续跑：保留已显示内容并保持生成态，继续接收后续事件
    appendSystemNote(String(ev.text || '服务重启，正在继续上一轮'), evTime)
    streaming.value = true
    generating.value = true
    streamStartedAt.value = streamStartedAt.value || localChatTime()
    scrollToBottom()
  } else if (ev.type === 'interrupted') {
    // 服务重启导致本轮中断：刷新已落库内容后再结束生成态
    void handleInterrupted(pid, String(ev.text || '服务重启，本轮已中断'), evTime)
    return { interrupted: true }
  } else if (ev.type === 'idle') {
    return { idle: true }
  }
  return {}
}

function currentGoalId(): number | null {
  const id = props.goalId
  return typeof id === 'number' && Number.isFinite(id) && id > 0 ? id : null
}

async function loadMessages(opts: { force?: boolean; skipReattach?: boolean; silent?: boolean; preserveError?: boolean } = {}) {
  const pid = props.projectId
  if (!pid) return
  if (streaming.value && !opts.force) return
  const seq = ++loadSeq
  if (!opts.silent) loading.value = true
  const goalId = currentGoalId()
  const url = `/projects/${pid}/director/messages${goalId != null ? `?goal_id=${goalId}` : ''}`
  try {
    const res = await api.get<DirectorHistory>(url)
    if (seq !== loadSeq || props.projectId !== pid) return
    if (streaming.value && !opts.force) return
    const localNotes = messages.value.filter((m) => m.role === 'system' || m.role === 'feedback')
    // 平台复盘事件（user_id 为空）统一带 is_platform，前端据此显示为“平台事件”而非“我”
    messages.value = (Array.isArray(res?.messages) ? res.messages : []).map((m) =>
      m && m.role === 'user' && m.is_platform === undefined && m.user_id === null ? { ...m, is_platform: true } : m,
    )
    if (localNotes.length) {
      // 本地重启提示不落库：刷新历史时补回，避免 done 后提示消失
      const extra = localNotes.filter(
        (n) =>
          !messages.value.some(
            (m) => m.role === n.role && String(m.content || '') === String(n.content || '') && String(m.created_at || '') === String(n.created_at || ''),
          ),
      )
      if (extra.length) messages.value = [...messages.value, ...extra]
    }
    tools.value = Array.isArray(res?.available_tools) ? res.available_tools.filter((t) => t && t.name) : []
    systemPrompt.value = res?.system_prompt ?? ''
    context.value = res?.context && typeof res.context === 'object' ? res.context : null
    compression.value = res?.compression && typeof res.compression === 'object' ? res.compression : null
    agentReady.value = typeof res?.agent_ready === 'boolean' ? res.agent_ready : null
    canSend.value = res?.can_send === true
    generating.value = !!res?.generating
    if (!opts.preserveError) error.value = ''
    resetScrollTracking()
    scrollToBottom()
    if (res?.generating && !opts.skipReattach && !streaming.value) {
      void attachStream(pid)
    }
  } catch (e) {
    if (seq !== loadSeq || props.projectId !== pid) return
    if (!opts.silent) error.value = errText(e)
  } finally {
    if (seq === loadSeq) loading.value = false
  }
}

/** 手动压缩模型训练专家对话的较早上下文：成功后刷新上下文用量（保留对话消息） */
async function compactContext() {
  const pid = props.projectId
  if (!pid || !canSend.value || compacting.value) return
  compacting.value = true
  compactError.value = ''
  try {
    const res = await compactDirector(pid)
    if (props.projectId !== pid) return
    const { ElMessage } = await import('element-plus/es/components/message/index')
    if (res?.compression && res.compression.compacted === false) {
      ElMessage.info('没有可压缩的较早对话')
    } else {
      ElMessage.success('已压缩较早的上下文')
    }
    if (!streaming.value) {
      await loadMessages({ force: true, silent: true, skipReattach: true, preserveError: true })
    }
    // 压缩成功后摘要已变化：摘要面板打开时顺带刷新，避免展示旧摘要
    if (summaryOpen.value && props.projectId === pid) void loadSummary()
  } catch (e) {
    if (props.projectId === pid) compactError.value = errText(e)
  } finally {
    compacting.value = false
  }
}

/** 导出模型训练专家对话为 Markdown：需项目权限，下载文件并提示，不修改消息/搜索/流式状态 */
async function exportChat() {
  const pid = props.projectId
  if (!pid || exporting.value || !canExportDirector.value) return
  exporting.value = true
  exportError.value = ''
  try {
    const res = await exportDirectorChat(pid)
    if (props.projectId !== pid) return
    if (!res || typeof res.content !== 'string') throw new Error('导出结果为空')
    downloadTextFile(res.filename || `project-${pid}-director-chat.md`, res.content)
    const { ElMessage } = await import('element-plus/es/components/message/index')
    ElMessage.success('已导出对话')
  } catch (e) {
    if (props.projectId === pid) exportError.value = errText(e)
  } finally {
    exporting.value = false
  }
}

function resetState() {
  loadSeq += 1
  runSeq += 1
  activeRun = 0
  postAbort?.abort()
  postAbort = null
  reconnectAbort?.abort()
  reconnectAbort = null
  messages.value = []
  clearDirectorSearch()
  tools.value = []
  systemPrompt.value = ''
  context.value = null
  compression.value = null
  agentReady.value = null
  canSend.value = false
  generating.value = false
  loading.value = false
  streaming.value = false
  streamMode.value = ''
  streamSegments.value = []
  streamStartedAt.value = ''
  // 切换项目时不清空输入框：草稿按项目写入 localStorage，由 useChatInput 在 key 变化时恢复（清空即删 key）
  error.value = ''
  compacting.value = false
  compactError.value = ''
  exporting.value = false
  exportError.value = ''
  summaryOpen.value = false
  summaryLoading.value = false
  summaryError.value = ''
  summary.value = null
  summarySeq += 1
  editingMsgId.value = null
  editText.value = ''
  editError.value = ''
  editSaving.value = false
  resetLlmDialog()
  queueBusy.value = false
  pendingQueued = ''
  pendingQueuedAttachments = { ids: [], echo: [] }
  stoppingDirector.value = false
  cancelQueuedBusyKey.value = null
  cancelQueuedError.value = ''
  resetReviewState()
  resetReviewIntervalState()
  resetStrategyState()
  clearPendingAttachments()
  follow.value = true
  resetScrollTracking()
  chatVisibleCount.value = CHAT_INITIAL_VISIBLE
}

watch(
  () => props.projectId,
  (pid, old) => {
    if (pid === old) return
    resetState()
    if (pid) {
      void loadMessages({ force: true })
      void loadReviews()
      void loadReviewInterval()
    }
  },
  { immediate: true },
)

watch(
  () => props.goalId,
  (id, old) => {
    if (id === old) return
    resetStrategyState()
    if (props.projectId && !streaming.value) void loadMessages({ force: true })
    if (props.projectId) void loadReviews()
  },
)

function onKeydown(e: KeyboardEvent) {
  // 统一交给 useChatInput：弹层拦截 → Esc 退出历史/停止 → ↑↓ 历史 → Enter 发送（Shift+Enter 换行、isComposing 保护）
  onDirectorInputKeydown(e)
}

async function send() {
  const text = input.value.trim()
  const pid = props.projectId
  if (!pid || !text || !canSend.value) return
  if (attachUploading.value) {
    const { ElMessage } = await import('element-plus/es/components/message/index')
    ElMessage.info('附件上传中，请稍候')
    return
  }
  const attachments = pendingAttachmentIds.value.slice()
  const echoAttachments = pendingAttachments.value.slice()
  recordDirectorHistory(text)
  if (streaming.value) {
    await queueMessage(text, attachments, echoAttachments)
    return
  }
  if (queueBusy.value) return
  await submitStream(text, attachments, echoAttachments)
}

async function queueMessage(text: string, attachments: number[] = [], echoAttachments: ChatAttachment[] = []) {
  const pid = props.projectId
  if (!pid || queueBusy.value) return
  queueBusy.value = true
  error.value = ''
  const goalId = currentGoalId()
  try {
    const body: { text: string; goal_id?: number; attachments?: number[] } = goalId != null ? { text, goal_id: goalId } : { text }
    if (attachments.length) body.attachments = attachments
    const res = await api.post<{ ok?: boolean; active?: boolean; queued?: number }>(
      `/projects/${pid}/director/messages/queue`,
      body,
    )
    if (props.projectId !== pid) return
    if (res?.active) {
      input.value = ''
      clearDirectorInputDraft()
      if (attachments.length) clearPendingAttachments()
      messages.value = [
        ...messages.value,
        {
          id: null,
          created_at: localChatTime(),
          role: 'user',
          content: text,
          tools: [],
          pending: true,
          queued: true,
          optimistic: true,
          attachments: echoAttachments.length ? echoAttachments : undefined,
        },
      ]
      scrollToBottom()
      return
    }
    if (streaming.value) {
      // 后端已完成当前回合但本地流仍在收尾：等流结束后再自动发送
      pendingQueued = text
      pendingQueuedAttachments = { ids: attachments, echo: echoAttachments }
      input.value = ''
      clearDirectorInputDraft()
      if (attachments.length) clearPendingAttachments()
      return
    }
    input.value = ''
    clearDirectorInputDraft()
    if (attachments.length) clearPendingAttachments()
    await submitStream(text, attachments, echoAttachments)
  } catch (e) {
    if (props.projectId === pid) error.value = errText(e)
  } finally {
    queueBusy.value = false
  }
}

function preserveAssistantReply(failed: string, doneMsg: any, fallbackText: string) {
  if (failed) return
  const fromDone = doneMsg && String(doneMsg.content || '').trim() ? String(doneMsg.content) : ''
  const content = fromDone || String(fallbackText || '')
  if (!content.trim()) return
  const exists = messages.value.some((m) => m.role === 'assistant' && m.content === content)
  if (exists) return
  messages.value = [
    ...messages.value,
    {
      id: doneMsg?.id ?? null,
      created_at: doneMsg?.created_at || localChatTime(),
      role: 'assistant',
      content,
      reasoning: typeof doneMsg?.reasoning === 'string' ? doneMsg.reasoning : '',
      tools: Array.isArray(doneMsg?.tools) ? doneMsg.tools : [],
      segments: Array.isArray(doneMsg?.segments) ? doneMsg.segments : undefined,
      pending: doneMsg?.id == null,
    },
  ]
}

async function finishTurn(pid: number, failed: string, doneMsg: any, doneContext: any = null, doneCompression: any = null, fallbackText = '') {
  // 拉取历史前先本地保留本轮助手回复，避免流结束到 GET 返回之间界面空白
  preserveAssistantReply(failed, doneMsg, fallbackText)
  await loadMessages({ force: true, skipReattach: true, silent: !!failed, preserveError: !!failed })
  if (props.projectId !== pid) return
  if (!failed) {
    // 以 done 事件携带的快照为准，避免后台保存尚未落库时被 GET 的旧快照覆盖
    if (doneContext) context.value = doneContext
    if (doneCompression) compression.value = doneCompression
  }
  // GET 可能返回旧快照、缺少本轮助手消息或失败，再次本地补回
  preserveAssistantReply(failed, doneMsg, fallbackText)
  scrollToBottom()
  if (failed) {
    pendingQueued = ''
    pendingQueuedAttachments = { ids: [], echo: [] }
  } else if (pendingQueued && canSend.value && props.projectId === pid && !streaming.value) {
    const next = pendingQueued
    const nextAtt = pendingQueuedAttachments
    pendingQueued = ''
    pendingQueuedAttachments = { ids: [], echo: [] }
    void submitStream(next, nextAtt.ids, nextAtt.echo)
  }
}

interface DirectorStreamOutcome {
  failed: string
  doneMsg: any
  interrupted: boolean
  eofNoDone: boolean
}

/**
 * 模型训练专家对话的 POST SSE 流共享执行器（发送新消息 / 编辑最后一条用户消息后重发）：
 * 统一处理流式事件、生成态、错误回填与结束后刷新历史。
 */
async function runDirectorStream(
  pid: number,
  path: string,
  body: any,
  opts: { prepare?: () => void; appendUserText?: string; appendUserAttachments?: ChatAttachment[]; onTransportError?: () => void } = {},
): Promise<DirectorStreamOutcome | null> {
  if (!pid || streaming.value) return null
  const run = ++runSeq
  activeRun = run
  reconnectAbort?.abort()
  reconnectAbort = null
  const ctrl = new AbortController()
  postAbort = ctrl
  streaming.value = true
  streamMode.value = 'post'
  generating.value = true
  error.value = ''
  streamSegments.value = []
  streamStartedAt.value = localChatTime()
  // 用户主动发送/编辑重发：恢复自动跟随
  follow.value = true
  opts.prepare?.()
  if (opts.appendUserText !== undefined) {
    messages.value = [
      ...messages.value,
      {
        id: null,
        created_at: localChatTime(),
        role: 'user',
        content: opts.appendUserText,
        tools: [],
        optimistic: true,
        attachments: hasAttachments(opts.appendUserAttachments) ? opts.appendUserAttachments : undefined,
      },
    ]
  }
  scrollToBottom()
  let failed = ''
  let doneMsg: any = null
  let doneContext: any = null
  let doneCompression: any = null
  let interrupted = false
  try {
    await streamRequest(
      path,
      body,
      (ev: any) => {
        if (activeRun !== run || props.projectId !== pid) return
        const r = handleStreamEvent(ev, pid)
        if (r.done) {
          doneMsg = r.doneMsg
          doneContext = r.doneContext
          doneCompression = r.doneCompression
        }
        if (r.error) failed = r.error
        if (r.interrupted) interrupted = true
      },
      { signal: ctrl.signal },
    )
  } catch (e) {
    if (activeRun === run && !ctrl.signal.aborted) {
      failed = errText(e)
      opts.onTransportError?.()
    }
  }
  if (postAbort === ctrl) postAbort = null
  if (activeRun !== run) return null
  activeRun = 0
  streaming.value = false
  streamMode.value = ''
  generating.value = false
  stoppingDirector.value = false
  if (props.projectId !== pid) return null
  // SSE 在服务重启时可能直接 EOF：没有 done 且仍在生成态视为连接中断
  const eofNoDone = !failed && !doneMsg && !interrupted
  const fallbackText = streamTextContent()
  streamSegments.value = []
  streamStartedAt.value = ''
  if (ctrl.signal.aborted) return null
  if (failed) {
    error.value = failed
    clearQueuedFlags()
  }
  await finishTurn(pid, failed, doneMsg, doneContext, doneCompression, fallbackText)
  if (eofNoDone && props.projectId === pid) appendSystemNote('连接中断，已刷新历史', localChatTime())
  return { failed, doneMsg, interrupted, eofNoDone }
}

async function submitStream(text: string, attachments: number[] = [], echoAttachments: ChatAttachment[] = []) {
  const pid = props.projectId
  if (!pid || streaming.value) return
  const goalId = currentGoalId()
  const body: { text: string; goal_id?: number; attachments?: number[] } = goalId != null ? { text, goal_id: goalId } : { text }
  if (attachments.length) body.attachments = attachments
  await runDirectorStream(
    pid,
    `/projects/${pid}/director/messages/stream`,
    body,
    {
      prepare: () => {
        input.value = ''
        clearDirectorInputDraft()
        if (attachments.length) clearPendingAttachments()
      },
      appendUserText: text,
      appendUserAttachments: echoAttachments,
      onTransportError: () => {
        input.value = text
        if (echoAttachments.length && !pendingAttachments.value.length) pendingAttachments.value = echoAttachments.slice()
      },
    },
  )
}

/** 保存最后一条用户消息的编辑并重新发送：乐观替换正文、移除旧回复，再走同一套 SSE 流 */
async function saveEditDirector() {
  const pid = props.projectId
  const targetId = editingMsgId.value
  const text = editText.value.trim()
  if (!pid || targetId === null || !text || editSaving.value) return
  if (streaming.value || !canSend.value) return
  const idx = messages.value.findIndex((m) => m.id === targetId && m.role === 'user')
  if (idx < 0) {
    editError.value = '找不到要编辑的用户消息'
    return
  }
  editSaving.value = true
  editError.value = ''
  // 乐观更新：替换该消息正文，并移除其后旧的助手/系统/反馈回复
  const next: DirectorMessage[] = []
  messages.value.forEach((m, i) => {
    if (i < idx) next.push(m)
    else if (i === idx) next.push({ ...m, content: text })
    else if (!['assistant', 'system', 'feedback'].includes(String(m.role || ''))) next.push(m)
  })
  messages.value = next
  editingMsgId.value = null
  editText.value = ''
  scrollToBottom()
  const goalId = currentGoalId()
  const body = goalId != null ? { text, goal_id: goalId } : { text }
  const outcome = await runDirectorStream(pid, `/projects/${pid}/director/messages/${targetId}/edit-resend`, body)
  editSaving.value = false
  if (!outcome || !outcome.failed) return
  if (props.projectId !== pid) return
  editError.value = outcome.failed
  // 失败时恢复编辑态并保留用户输入，便于修改/重试（消息仍在时显示在气泡位置）
  if (messages.value.some((m) => m.id === targetId && m.role === 'user')) {
    editingMsgId.value = targetId
    editText.value = text
  }
}

function isPlatformDirectorEvent(m: DirectorMessage): boolean {
  if (!m || m.role !== 'user') return false
  if (m.is_platform === true || m.user_id === null) return true
  if (m.optimistic || m.pending) return false
  const text = String(m.content || '')
  return text.startsWith('【手动复盘事件】') || text.startsWith('【定时复盘事件】')
}

function tailUserIndex(base: DirectorMessage[], content: string, claimed?: Set<number>) {
  if (!content) return -1
  let lastAssistant = -1
  for (let i = base.length - 1; i >= 0; i--) {
    if (base[i]?.role === 'assistant') {
      lastAssistant = i
      break
    }
  }
  for (let i = base.length - 1; i > lastAssistant; i--) {
    const m = base[i]
    if ((!claimed || !claimed.has(i)) && m?.role === 'user' && String(m.content || '') === content) {
      return i
    }
  }
  return -1
}

function existingTailUser(base: DirectorMessage[], claimed: Set<number>, content: string) {
  const idx = tailUserIndex(base, content, claimed)
  if (idx < 0) return false
  claimed.add(idx)
  return true
}

function tailHasUser(base: DirectorMessage[], content: string) {
  return tailUserIndex(base, content) >= 0
}

async function attachStream(pid: number) {
  if (!pid || props.projectId !== pid || streaming.value) return
  const run = ++runSeq
  activeRun = run
  streaming.value = true
  streamMode.value = 'reconnect'
  generating.value = true
  error.value = ''
  streamSegments.value = []
  streamStartedAt.value = localChatTime()
  const ctrl = new AbortController()
  reconnectAbort = ctrl
  const base = messages.value.slice()
  const claimed = new Set<number>()
  let failed = ''
  let doneMsg: any = null
  let doneContext: any = null
  let doneCompression: any = null
  try {
    await streamGet(
      `/projects/${pid}/director/stream`,
      (ev: any) => {
        if (activeRun !== run || props.projectId !== pid) return
        if (ev?.type === 'user_message' && existingTailUser(base, claimed, String(ev.content || ''))) {
          scrollToBottom()
          return
        }
        const skipDoneUser =
          ev?.type === 'done' &&
          !!ev.user_message &&
          tailHasUser(base, String(ev.user_message.content || ''))
        const r = handleStreamEvent(ev, pid, skipDoneUser)
        if (r.done) {
          doneMsg = r.doneMsg
          doneContext = r.doneContext
          doneCompression = r.doneCompression
        }
        if (r.error) failed = r.error
      },
      { signal: ctrl.signal },
    )
  } catch (e) {
    if (activeRun === run && !ctrl.signal.aborted) failed = errText(e)
  }
  if (reconnectAbort === ctrl) reconnectAbort = null
  if (activeRun !== run) return
  activeRun = 0
  streaming.value = false
  streamMode.value = ''
  generating.value = false
  stoppingDirector.value = false
  if (props.projectId !== pid) return
  const fallbackText = streamTextContent()
  streamSegments.value = []
  streamStartedAt.value = ''
  if (ctrl.signal.aborted) return
  if (failed) {
    error.value = failed
    clearQueuedFlags()
  }
  await finishTurn(pid, failed, doneMsg, doneContext, doneCompression, fallbackText)
}

onBeforeUnmount(() => {
  try {
    useUiStore().setRunningChat(runningKey, false)
  } catch {
    /* 未安装 Pinia 时忽略 */
  }
  loadSeq += 1
  runSeq += 1
  activeRun = 0
  postAbort?.abort()
  postAbort = null
  reconnectAbort?.abort()
  reconnectAbort = null
  stopStrategyPoll()
  closeLlmDialog()
})
</script>

<style scoped>
.director-chat { min-width: 0; }
.director-head { display: flex; align-items: baseline; justify-content: space-between; gap: 8px; flex-wrap: wrap; }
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
.msg.chat-search-hit, .director-system-note.chat-search-hit { box-shadow: inset 3px 0 0 #f0c040; }
.msg.chat-search-current, .director-system-note.chat-search-current { box-shadow: inset 3px 0 0 #3d6bea; background: #f5f9ff; border-radius: 8px; }
.chat-info { margin-top: 10px; padding: 6px 12px; background: #f5f8fd; border-radius: 10px; font-size: 13px; overflow-wrap: anywhere; }
.chat-info summary { cursor: pointer; color: #32588c; padding: 5px 0; }
.chat-info pre { max-height: 30vh; overflow: auto; margin: 6px 0; line-height: 1.65; white-space: pre-wrap; font: inherit; }
.director-thread { margin-top: 10px; height: clamp(260px, 42vh, 520px); overflow-y: auto; border: 1px solid #e2e9f4; border-radius: 12px; overscroll-behavior: contain; }
.msg.chat-cv, .director-system-note.chat-cv, .turn-queued.chat-cv { content-visibility: auto; contain-intrinsic-size: auto 80px; }
.chat-load-earlier { display: flex; justify-content: center; margin: 0 0 10px; }
.chat-back-latest-row { display: flex; justify-content: center; align-items: center; margin-top: 6px; }
.chat-back-latest { flex: none; }
.agent-missing { margin: 8px 2px 4px; padding: 8px 12px; border: 1px solid #f0d49a; border-radius: 10px; background: #fff8e8; color: #8a5a00; font-size: 12.5px; line-height: 1.6; display: flex; align-items: center; justify-content: space-between; gap: 8px; flex-wrap: wrap; }
.pending-chip { display: inline-flex; align-items: center; background: #eef2f8; border: 1px solid #d9e2ee; color: #52657d; border-radius: 999px; padding: 1px 8px; font-size: 10.5px; line-height: 1.6; white-space: nowrap; }
.director-system-note { display: flex; align-items: baseline; gap: 8px; margin: 0 0 8px; padding: 4px 8px; border-radius: 8px; background: #f4f6f9; color: #52657d; font-size: 12.5px; line-height: 1.6; }
.director-system-note.pending { background: #fff8e8; border: 1px solid #f0d49a; color: #8a5a00; }
.director-system-note time { flex: none; font-size: 11.5px; color: #7e8ea3; white-space: nowrap; }
.director-system-note-text { min-width: 0; overflow-wrap: anywhere; }
.msg-actions { display: flex; align-items: center; gap: 4px; margin-top: 3px; min-height: 20px; }
.msg.me .msg-actions { justify-content: flex-end; }
.msg.platform-event .who { color: #4a5b8c; font-weight: 600; }
.msg.platform-event .bubble { background: #eef3ff; border-color: #ccd9fb; }
.msg-action-btn { display: inline-flex; align-items: center; justify-content: center; gap: 3px; padding: 1px 5px; border: none; border-radius: 6px; background: transparent; color: #9aa7b8; font-size: 12px; line-height: 1.6; cursor: pointer; transition: color .15s, background .15s; }
.msg-action-btn:hover:not(:disabled) { color: #2455cc; background: #eef4ff; }
.msg-action-btn:disabled { opacity: .5; cursor: default; }
.streaming-llm-info { margin-inline-start: 8px; font-size: 11.5px; color: #32588c; background: #f3f7ff; }
.msg-edit { display: flex; flex-direction: column; gap: 6px; max-width: 100%; }
.msg-edit-input { width: 100%; min-height: 64px; resize: vertical; padding: 6px 9px; border: 1px solid #b9cdf0; border-radius: 9px; font: inherit; font-size: 13px; line-height: 1.55; color: #1c2f4a; background: #fff; box-sizing: border-box; }
.msg-edit-input:focus { outline: none; border-color: #8fb0e6; box-shadow: 0 0 0 2px rgba(61, 107, 234, 0.12); }
.msg-edit-error { margin: 0; white-space: pre-wrap; overflow-wrap: anywhere; }
.msg-edit-actions { display: flex; flex-wrap: wrap; gap: 6px; justify-content: flex-end; }
.who { display: inline-flex; align-items: center; flex-wrap: wrap; gap: 6px; }
.who time { font-weight: 400; font-size: 12px; white-space: nowrap; }
.bubble-wrap { display: flex; flex-direction: column; gap: 3px; }
.seg-time { align-self: flex-start; font-size: 11.5px; color: #7e8ea3; white-space: nowrap; }
.tool-card .seg-time { margin-inline-start: auto; flex: none; }
.tool-card .tool-details { flex-basis: 100%; width: 100%; border-top: 1px dashed #d8e4fb; padding-top: 6px; margin-top: 2px; }
.tool-card .tool-details summary { cursor: pointer; color: #32588c; font-size: 11px; }
.tool-detail-block { margin-top: 6px; }
.tool-detail-block small { display: block; color: #6b7c93; margin-bottom: 2px; }
.tool-detail-block pre { margin: 0; max-height: 220px; overflow: auto; background: #f7faff; border: 1px solid #e2e9f4; border-radius: 8px; padding: 8px; font-size: 11px; line-height: 1.55; white-space: pre-wrap; word-break: break-word; }
.director-composer { margin-top: 10px; border: 1px solid #e2e9f4; border-radius: 12px; }
.director-composer .composer-input-row { display: flex; align-items: flex-start; gap: 6px; }
.director-composer .composer-input-wrap { flex: 1 1 auto; min-width: 0; position: relative; }
.director-composer .composer-input-wrap textarea { display: block; width: 100%; padding-right: 176px; box-sizing: border-box; }
.director-composer .composer-send-btn { position: absolute; right: 8px; bottom: 8px; }
.director-composer .composer-stop-btn { position: absolute; right: 86px; bottom: 8px; }
.director-composer .director-attach-btn { margin-top: 0; }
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
.director-composer textarea:disabled { background: #f1f4f9; color: #8a97a8; cursor: not-allowed; }
.director-composer button:disabled { opacity: .55; cursor: not-allowed; }
.director-readonly { margin: 8px 2px 0; }
.director-metrics { margin-top: 10px; min-width: 0; }
.director-compression { margin-top: 6px; padding: 7px 10px; border: 1px solid #e2e9f4; border-radius: 10px; background: #fbfdff; font-size: 12px; color: #42546c; }
.director-compression-head { display: flex; flex-wrap: wrap; align-items: center; gap: 6px 10px; }
.director-compression-head b { font-size: 12px; color: #1c2f4a; }
.director-compression-status { color: #52657d; overflow-wrap: anywhere; }
.director-compression-status.compacted { color: #8a5a00; background: #fff6e0; border: 1px solid #f0d49a; border-radius: 999px; padding: 1px 8px; font-size: 11.5px; line-height: 1.6; }
.director-compression-status.context-level-warn { color: #92400e; }
.director-compression-status.context-level-critical { color: #b91c1c; }
.director-compression-details { margin-top: 5px; }
.director-compression-details summary { cursor: pointer; color: #32588c; font-size: 12px; }
.director-compression-details pre { margin: 5px 0 0; max-height: 200px; overflow: auto; background: #f7faff; border: 1px solid #e2e9f4; border-radius: 8px; padding: 8px; font-size: 11.5px; line-height: 1.55; white-space: pre-wrap; word-break: break-word; }
.director-review-btn:disabled { opacity: .55; cursor: default; }
.director-review-panel { margin-top: 8px; padding: 8px 10px; border: 1px solid #e2e9f4; border-radius: 10px; background: #f8fafd; font-size: 12.5px; color: #33475f; overflow-wrap: anywhere; }
.director-review-head { display: flex; align-items: center; justify-content: space-between; gap: 8px; margin-bottom: 4px; }
.director-review-meta { display: flex; flex-wrap: wrap; align-items: center; gap: 6px; font-size: 11.5px; color: #52657d; }
.director-review-tag { display: inline-block; padding: 0 7px; border-radius: 999px; font-size: 11px; line-height: 1.7; border: 1px solid #d9e2ee; background: #eef2f8; color: #52657d; }
.director-review-tag.status-running { background: #eef4ff; border-color: #b9cdf0; color: #2455cc; }
.director-review-tag.status-done { background: #eaf7ee; border-color: #b7e0c3; color: #1f6b3a; }
.director-review-tag.status-failed { background: #fff1ef; border-color: #f0cfcd; color: #b23b32; }
.director-review-summary { margin-top: 6px; white-space: pre-wrap; line-height: 1.6; }
.director-review-section { margin-top: 8px; }
.director-review-section ul, .director-review-section ol { margin: 4px 0 0; padding-left: 18px; }
.director-review-section li { margin-bottom: 4px; line-height: 1.55; }
.director-review-severity { display: inline-block; margin-right: 4px; padding: 0 6px; border-radius: 999px; font-size: 11px; border: 1px solid #d9e2ee; }
.director-review-severity.sev-high { background: #fff1ef; border-color: #f0cfcd; color: #b23b32; }
.director-review-severity.sev-medium { background: #fff6e0; border-color: #f0d49a; color: #8a5a00; }
.director-review-severity.sev-low { background: #eef4ff; border-color: #b9cdf0; color: #2455cc; }
.director-review-severity.sev-default { background: #eef2f8; color: #52657d; }
.director-review-priority { display: inline-block; margin-right: 4px; padding: 0 6px; border-radius: 6px; font-size: 11px; background: #eef4ff; color: #2455cc; }
.director-review-item-title { font-weight: 600; color: #1c2f4a; }
.director-review-item-body { display: block; color: #42546c; }
.director-review-item-body em { font-style: normal; color: #6b7c93; }
.director-review-message { margin-top: 8px; padding-top: 6px; border-top: 1px dashed #d8e4fb; }
.director-review-message pre { margin: 4px 0 0; max-height: 220px; overflow: auto; background: #fff; border: 1px solid #e2e9f4; border-radius: 8px; padding: 8px; font-size: 11.5px; line-height: 1.55; white-space: pre-wrap; word-break: break-word; }
.director-review-history { margin-top: 8px; }
.director-review-history summary { cursor: pointer; color: #32588c; font-size: 12px; }
.director-review-history ul { list-style: none; margin: 4px 0 0; padding: 0; }
.director-review-history li { display: flex; flex-wrap: wrap; align-items: baseline; gap: 4px 8px; padding: 3px 0; border-top: 1px solid #eef3f9; font-size: 11.5px; }
.director-review-history-summary { min-width: 0; overflow-wrap: anywhere; }

.director-generate-strategy-btn:disabled { opacity: .55; cursor: default; }
.director-review-interval { display: inline-flex; align-items: center; gap: 4px; font-size: 12px; color: #52657d; flex-wrap: nowrap; }
.director-review-interval-label { color: #42546c; }
.director-review-interval-input { width: 76px; padding: 2px 6px; border: 1px solid #d9e2ee; border-radius: 6px; font: inherit; font-size: 12px; background: #fff; box-sizing: border-box; }
.director-review-interval-input:focus { outline: none; border-color: #8fb0e6; box-shadow: 0 0 0 2px rgba(61, 107, 234, 0.12); }
.director-review-interval-input:disabled { background: #f1f4f9; color: #8a97a8; }
.director-review-interval-value { font-weight: 600; color: #243a56; }
.director-review-interval-off { font-size: 11.5px; color: #a15c00; }
.director-review-interval-error { margin: 0; font-size: 12px; }
.director-strategy-bar { display: flex; flex-wrap: wrap; align-items: center; gap: 6px; margin-top: 6px; font-size: 12px; }</style>
