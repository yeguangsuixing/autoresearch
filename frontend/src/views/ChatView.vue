<template>
  <div v-if="draft">
    <div class="between">
      <h2 style="margin: 0">
        ◈ Orbit　/　{{ draft.kind === 'modify' ? `修改项目 · ${draft.values[0] || '项目'}` : '新建项目 · 筹备对话' }}
        <span v-if="contractFixDraft" class="tag run" data-testid="chat-contract-fix-badge">契约修复</span>
      </h2>
      <div class="row">
        <button
          class="small"
          data-testid="chat-export"
          :disabled="exporting || !draft"
          :title="exporting ? '正在导出草稿对话…' : '导出草稿对话为 Markdown'"
          @click="exportDraft"
        >
          {{ exporting ? '导出中…' : '导出 Markdown' }}
        </button>
        <button class="small danger" data-testid="chat-delete" :disabled="deleting || pageLocked" @click="deleteOpen = true">删除草稿</button>
        <button class="link" data-testid="chat-pause-exit" @click="isConfirmed ? openProject() : router.push(draft.kind === 'modify' && draft.project_id ? `/projects/${draft.project_id}` : '/projects')">{{ isConfirmed ? '进入项目 →' : '暂存退出' }}</button>
      </div>
    </div>

    <p v-if="exportError" class="failure-box" role="alert" data-testid="chat-export-error" style="margin-top: 8px">{{ exportError }}</p>
    <p v-if="contractFixDraft" class="profile-note" data-testid="chat-contract-fix-note" style="margin-top: 8px">
      契约修复：本对话由项目页「让 Agent 自动修复契约」发起，Agent 会检查并修复参考工程的契约脚本，并调用 validate_training_contract 自检；修复通过后请在右侧点击「确认修改」把校验结果写回项目契约。
    </p>

    <div v-if="isConfirmed" class="confirm-success-banner" role="status" data-testid="chat-confirmed-banner">
      <span>{{ draft.kind === 'modify' ? '项目已更新为新配置版本。' : '项目创建成功。' }}对话记录已保留，可继续查看。</span>
      <button type="button" class="small primary" data-testid="chat-enter-project" @click="openProject">进入项目 →</button>
    </div>

    <div class="chat-layout" style="margin-top: 12px">
      <section class="chat-box">
        <div class="chat-header-actions chat-box-actions" data-testid="chat-draft-header-actions">
          <button
            type="button"
            class="small chat-header-btn"
            data-testid="chat-search-toggle"
            :aria-expanded="draftSearchOpen"
            :disabled="!draft.messages || !draft.messages.length"
            :title="draft.messages && draft.messages.length ? (draftSearchOpen ? '收起对话搜索' : '搜索对话内容') : '暂无消息可搜索'"
            @click="toggleDraftPanel('search')"
          >搜索</button>
          <button
            type="button"
            class="small chat-header-btn"
            data-testid="chat-tools-toggle"
            :aria-expanded="draftToolsOpen"
            :disabled="!draftTools.length"
            :title="draftTools.length ? (draftToolsOpen ? '收起工具清单' : '查看可用工具清单') : '暂无可用工具'"
            @click="toggleDraftPanel('tools')"
          >工具</button>
          <button
            type="button"
            class="small chat-header-btn"
            data-testid="chat-prompt-toggle"
            :aria-expanded="draftPromptOpen"
            :disabled="!draftSystemPrompt.trim()"
            :title="draftSystemPrompt.trim() ? (draftPromptOpen ? '收起系统提示词' : '查看系统提示词') : '暂无系统提示词'"
            @click="toggleDraftPanel('prompt')"
          >提示词</button>
          <button
            type="button"
            class="small chat-header-btn"
            data-testid="chat-compression-toggle"
            :aria-expanded="draftCompressionOpen"
            :disabled="!draftCompression && !draft.context"
            :title="!draftCompression && !draft.context ? '暂无压缩信息' : (draftCompressionOpen ? '收起压缩情况' : '查看压缩情况')"
            @click="toggleDraftPanel('compression')"
          >压缩</button>
        </div>
        <div v-if="draft.messages && draft.messages.length && draftSearchOpen" class="chat-search" data-testid="chat-search">
          <div class="chat-search-bar">
            <input
              v-model="searchInput"
              class="chat-search-input"
              type="text"
              data-testid="chat-search-input"
              placeholder="搜索对话记录"
              aria-label="搜索对话记录"
              @keydown.enter.prevent="applySearch(true)"
            />
            <span v-if="searchQuery" class="chat-search-count" data-testid="chat-search-count">{{ searchCountText }}</span>
            <button v-if="searchQuery" type="button" class="small" data-testid="chat-search-prev" :disabled="!searchMatches.length" @click="stepSearch(-1)">↑ 上一条</button>
            <button v-if="searchQuery" type="button" class="small" data-testid="chat-search-next" :disabled="!searchMatches.length" @click="stepSearch(1)">↓ 下一条</button>
            <button v-if="searchInput || searchQuery" type="button" class="small" data-testid="chat-search-clear" @click="clearSearch">清除</button>
          </div>
          <ul v-if="searchQuery && searchMatches.length" class="chat-search-results" data-testid="chat-search-results">
            <li v-for="(m, mi) in searchMatches" :key="m.index" :class="{ active: mi === searchCurrentIndex }">
              <button type="button" class="chat-search-result" :data-testid="'chat-search-result-' + mi" @click="jumpSearch(mi)">
                <span class="chat-search-result-meta">{{ searchKindLabel(draft.messages[m.index]) }} · 第 {{ m.index + 1 }} 条</span>
                <span class="chat-search-snippet"><template v-for="(part, pi) in splitHighlight(m.snippet, searchQuery)" :key="pi"><mark v-if="part.hit" class="chat-search-mark">{{ part.text }}</mark><template v-else>{{ part.text }}</template></template></span>
              </button>
            </li>
          </ul>
        </div>

        <div ref="threadRef" class="thread" data-testid="chat-thread" @click="copyCodeFromClick" @scroll.passive="trackChatScroll" @wheel.passive="releaseFollowOnUserWheel">
          <div v-if="draftToolsOpen && draftTools.length" class="chat-info chat-info-panel" data-testid="chat-agent-tools">
          <div class="chat-info-head">
            <span>可用工具（{{ draftTools.length }}） · 工具清单</span>
            <button type="button" class="small" title="收起工具清单" @click="toggleDraftPanel('tools')">收起</button>
          </div>
          <ToolList :tools="draftTools" />
        </div>
        <div v-if="draftPromptOpen && draftSystemPrompt.trim()" class="chat-info chat-info-panel" data-testid="chat-agent-system-prompt">
          <div class="chat-info-head">
            <span>系统提示词</span>
            <button type="button" class="small" title="收起系统提示词" @click="toggleDraftPanel('prompt')">收起</button>
          </div>
          <pre data-testid="chat-agent-system-prompt-text">{{ draftSystemPrompt }}</pre>
        </div>
        <div v-if="draftCompressionOpen && (draftCompression || draft.context)" class="chat-compression" data-testid="chat-compression">
          <div class="chat-compression-head">
            <b>压缩情况</b>
            <span
              v-if="draftCompression"
              class="chat-compression-status"
              :class="[
                { compacted: draftCompression.compacted },
                'context-level-' + draftContextWarning.level,
              ]"
              :title="draftContextWarning.text || undefined"
              data-testid="chat-compression-status"
            >{{ draftCompressionText }}</span>
            <span v-else class="muted" data-testid="chat-compression-status">暂无压缩信息</span>
            <button
              type="button"
              class="small"
              data-testid="chat-compact-btn"
              :disabled="compacting || !draft.context"
              title="把较早的消息压缩为摘要，保留最近若干条原文"
              @click="confirmCompactDraftContext"
            >{{ compacting ? '压缩中…' : '立即压缩' }}</button>
          </div>
          <details
            v-if="draftCompression && (draftCompression.compacted || draftCompressionSummary)"
            class="chat-compression-details"
            data-testid="chat-compression-summary"
          >
            <summary>查看压缩摘要</summary>
            <pre v-if="draftCompressionSummary" data-testid="chat-compression-summary-text">{{ draftCompressionSummary }}</pre>
            <small v-else class="muted" data-testid="chat-compression-summary-empty">暂无压缩摘要正文</small>
          </details>
        </div>
        <div v-if="draft.context_summary" class="msg" data-testid="chat-compact-note">
            <div class="who">✂ 上下文压缩</div>
            <div class="bubble">
              <small class="muted">较早的 {{ draft.summary_upto }} 条消息已自动压缩为摘要，原文仍保留在下方记录中：</small>
              <div v-html="renderMd(draft.context_summary)" />
            </div>
          </div>

          <div v-if="draftMsgHiddenCount" class="chat-load-earlier">
            <button type="button" class="small" data-testid="draft-chat-load-earlier" @click="loadEarlierChat">
              加载更早 {{ draftMsgLoadEarlierStep }} 条
            </button>
          </div>

          <template v-for="(m, i) in draftVisibleMessages" :key="'msg-' + chatMsgIndex(i)">
            <div
              v-if="m.role === 'user'"
              class="msg me"
              :class="{
                'chat-search-hit': searchMatchedIndexes.has(chatMsgIndex(i)),
                'chat-search-current': searchCurrentMessageIndex === chatMsgIndex(i),
              }"
              :data-chat-index="chatMsgIndex(i)"
            >
              <div class="who">我<span v-if="chatStatusLabel(m)" class="queued-chip" data-testid="chat-status-chip">{{ chatStatusLabel(m) }}</span><button
                v-if="m.status === 'queued' && !isEditingMessage(chatMsgIndex(i))"
                type="button"
                class="small msg-action-btn btn-cancel-queued"
                data-testid="btn-cancel-queued"
                aria-label="撤回排队消息"
                title="撤回这条还没发送的排队消息"
                :disabled="cancelQueuedBusyId === -(chatMsgIndex(i) + 1)"
                @click="cancelQueuedMessage({ id: -(chatMsgIndex(i) + 1), index: chatMsgIndex(i), content: String(m.content || '') })"
              >{{ cancelQueuedBusyId === -(chatMsgIndex(i) + 1) ? '撤回中…' : '撤回' }}</button><time :datetime="m.created_at || undefined" data-testid="chat-msg-time">{{ fmtDateTime(m.created_at) || '时间未知' }}</time></div>
              <div v-if="isEditingMessage(chatMsgIndex(i))" class="msg-edit">
                <textarea
                  v-model="editText"
                  class="msg-edit-input"
                  data-testid="draft-chat-edit-input"
                  rows="3"
                  placeholder="修改后保存并重新发送…"
                  :disabled="editSaving"
                  aria-label="编辑消息内容"
                />
                <p v-if="editError" class="failure-box msg-edit-error" role="alert" data-testid="draft-chat-edit-error">{{ editError }}</p>
                <div class="msg-edit-actions">
                  <button
                    type="button"
                    class="small primary"
                    data-testid="draft-chat-edit-save"
                    :disabled="!editText.trim() || editSaving"
                    @click="saveEditMessage"
                  >{{ editSaving ? '发送中…' : '保存并重新发送' }}</button>
                  <button
                    type="button"
                    class="small"
                    data-testid="draft-chat-edit-cancel"
                    :disabled="editSaving"
                    @click="cancelEditMessage"
                  >取消</button>
                </div>
              </div>
              <div v-else class="bubble" v-html="renderMd(m.content)" />
              <ChatAttachmentChips
                v-if="m.attachments && m.attachments.length"
                :attachments="m.attachments"
                chip-test-id="chat-attachment-chip"
              />
              <div class="msg-actions">
                <button
                  v-if="messageCopyText(m)"
                  type="button"
                  class="msg-action-btn msg-copy-btn"
                  data-testid="draft-chat-copy"
                  aria-label="复制"
                  title="复制"
                  @click="copyMessage('msg-' + chatMsgIndex(i), messageCopyText(m))"
                >{{ copyLabel('msg-' + chatMsgIndex(i)) }}</button>
                <button
                  type="button"
                  class="msg-action-btn"
                  data-testid="draft-chat-llm-info"
                  aria-label="查看 LLM 请求"
                  title="查看这条消息对应的 LLM 请求"
                  @click="openMessageLlmRequests(m, chatMsgIndex(i))"
                >ℹ</button>
                <button
                  v-if="canEditMessage(m, chatMsgIndex(i))"
                  type="button"
                  class="msg-action-btn msg-edit-btn"
                  data-testid="draft-chat-edit"
                  aria-label="编辑并重新发送"
                  title="编辑这条消息并重新发送"
                  @click="startEditMessage(m, chatMsgIndex(i))"
                >✎</button>
              </div>
            </div>
            <div
              v-else-if="m.role === 'system' || m.role === 'feedback'"
              class="chat-system-note"
              :class="{
                pending: m.pending,
                'chat-search-hit': searchMatchedIndexes.has(chatMsgIndex(i)),
                'chat-search-current': searchCurrentMessageIndex === chatMsgIndex(i),
              }"
              :data-chat-index="chatMsgIndex(i)"
              data-testid="chat-system-note"
            >
              <time :datetime="m.created_at || undefined" data-testid="chat-system-note-time">{{ fmtDateTime(m.created_at) || '时间未知' }}</time>
              <span class="chat-system-note-text">{{ m.content }}</span>
            </div>
            <div
              v-else-if="m.role === 'tool'"
              class="tool-row"
              :class="{
                'chat-search-hit': searchMatchedIndexes.has(chatMsgIndex(i)),
                'chat-search-current': searchCurrentMessageIndex === chatMsgIndex(i),
              }"
              :data-chat-index="chatMsgIndex(i)"
            >
              <div class="ask-block">
                <div class="tool-card" :class="{ warn: m.ui?.ok === false }" data-testid="chat-tool-card">
                  <span class="tool-ico">{{ m.name === 'ask_user' ? '❝' : '⚙' }}</span>
                  <b>{{ m.ui?.label || toolName(m.name) }}</b>
                  <time class="seg-time" :datetime="m.created_at || undefined" data-testid="chat-tool-time">{{ fmtDateTime(m.created_at) || '时间未知' }}</time>
                  <span v-if="m.ui?.purpose" class="tool-purpose" data-testid="chat-tool-purpose">{{ m.ui.purpose }}</span>
                  <span class="tool-summary">{{ m.ui?.summary || m.content }}</span>
                  <button
                    v-if="toolAskDetail(chatMsgIndex(i))?.questions.length"
                    type="button"
                    class="small ask-toggle"
                    :data-testid="toolAskToggleTestId(chatMsgIndex(i))"
                    :aria-expanded="isAskExpanded(toolAskKey(m, chatMsgIndex(i)))"
                    @click="toggleAsk(toolAskKey(m, chatMsgIndex(i)))"
                  >{{ isAskExpanded(toolAskKey(m, chatMsgIndex(i))) ? '收起' : '展开问题' }}</button>
                </div>
                <AskDetail
                  v-if="toolAskDetail(chatMsgIndex(i))?.questions.length && isAskExpanded(toolAskKey(m, chatMsgIndex(i)))"
                  :purpose="toolAskDetail(chatMsgIndex(i))?.purpose || ''"
                  :questions="toolAskDetail(chatMsgIndex(i))?.questions || []"
                  data-testid="chat-tool-ask-detail"
                />
              </div>
            </div>
            <div
              v-else-if="m.role === 'assistant' && (m.content || m.tool_calls?.length || m.reasoning || m.segments?.length)"
              class="msg"
              :class="{
                'chat-search-hit': searchMatchedIndexes.has(chatMsgIndex(i)),
                'chat-search-current': searchCurrentMessageIndex === chatMsgIndex(i),
              }"
              :data-chat-index="chatMsgIndex(i)"
            >
              <div class="who">{{ m.agent?.model ? `◉ Orbit · Agent · ${m.agent.model}` : '◉ Orbit · Agent' }}<time :datetime="m.created_at || undefined" data-testid="chat-msg-time">{{ fmtDateTime(m.created_at) || '时间未知' }}</time></div>
              <template v-if="m.segments && m.segments.length">
                <template v-for="(seg, si) in m.segments" :key="'seg-' + si">
                  <ReasoningBlock v-if="seg.type === 'reasoning' && seg.text" :text="seg.text" :time="seg.created_at || m.created_at" />
                  <div v-else-if="seg.type === 'text' && seg.text" class="bubble-wrap">
                    <time class="seg-time" :datetime="seg.created_at || m.created_at || undefined" data-testid="chat-content-time">{{ fmtDateTime(seg.created_at || m.created_at) || '时间未知' }}</time>
                    <MessageBubble :html="renderMd(seg.text)" />
                  </div>
                  <div v-else-if="seg.type === 'tool'" class="tool-row">
                    <div class="ask-block">
                      <div class="tool-card" :class="{ warn: seg.ok === false }" data-testid="chat-tool-card">
                        <span class="tool-ico">{{ seg.name === 'ask_user' ? '❝' : '⚙' }}</span>
                        <b>{{ toolName(seg.name || '', seg.args) }}</b>
                        <time class="seg-time" :datetime="seg.created_at || m.created_at || undefined" data-testid="chat-tool-time">{{ fmtDateTime(seg.created_at || m.created_at) || '时间未知' }}</time>
                        <span v-if="seg.purpose" class="tool-purpose" data-testid="chat-tool-purpose">{{ seg.purpose }}</span>
                        <span class="tool-summary">{{ seg.summary || seg.argsText || '' }}</span>
                        <details v-if="segArgsJson(seg) || seg.output" class="tool-details">
                          <summary>参数与输出</summary>
                          <div v-if="segArgsJson(seg)" class="tool-detail-block">
                            <small>参数</small>
                            <pre>{{ segArgsJson(seg) }}</pre>
                          </div>
                          <div v-if="seg.output" class="tool-detail-block">
                            <small>输出</small>
                            <pre>{{ seg.output }}</pre>
                          </div>
                        </details>
                      </div>
                    </div>
                  </div>
                </template>
              </template>
              <template v-else>
                <ReasoningBlock v-if="m.reasoning" :text="m.reasoning" :time="m.created_at" />
                <div v-for="(tc, ti) in askCalls(m)" :key="tc.id || ti" class="tool-row">
                  <div class="ask-block">
                    <div class="tool-card" data-testid="chat-tool-card">
                      <span class="tool-ico">❝</span>
                      <b>提问用户（Question Tool）</b>
                      <time class="seg-time" :datetime="m.created_at || undefined" data-testid="chat-tool-time">{{ fmtDateTime(m.created_at) || '时间未知' }}</time>
                      <span v-if="callPurpose(tc)" class="tool-purpose" data-testid="chat-tool-purpose">{{ callPurpose(tc) }}</span>
                      <span class="tool-summary">{{ toolArgsSummary(tc) }}</span>
                      <button
                        v-if="askEntry(chatMsgIndex(i), tc, ti).questions.length"
                        type="button"
                        class="small ask-toggle"
                        :data-testid="askEntry(chatMsgIndex(i), tc, ti).toggleTestId"
                        :aria-expanded="isAskExpanded(askCallKey(chatMsgIndex(i), tc, ti))"
                        @click="toggleAsk(askCallKey(chatMsgIndex(i), tc, ti))"
                      >{{ isAskExpanded(askCallKey(chatMsgIndex(i), tc, ti)) ? '收起' : '展开详情' }}</button>
                    </div>
                    <AskDetail
                      v-if="askEntry(chatMsgIndex(i), tc, ti).questions.length && isAskExpanded(askCallKey(chatMsgIndex(i), tc, ti))"
                      :purpose="askEntry(chatMsgIndex(i), tc, ti).purpose"
                      :questions="askEntry(chatMsgIndex(i), tc, ti).questions"
                      data-testid="chat-ask-detail"
                    />
                  </div>
                </div>
                <div v-if="m.content" class="bubble-wrap">
                  <time class="seg-time" :datetime="m.created_at || undefined" data-testid="chat-content-time">{{ fmtDateTime(m.created_at) || '时间未知' }}</time>
                  <MessageBubble :html="renderMd(m.content)" />
                </div>
              </template>
              <div class="msg-actions">
                <button
                  v-if="messageCopyText(m)"
                  type="button"
                  class="msg-action-btn msg-copy-btn"
                  data-testid="draft-chat-copy"
                  aria-label="复制"
                  title="复制"
                  @click="copyMessage('msg-' + chatMsgIndex(i), messageCopyText(m))"
                >{{ copyLabel('msg-' + chatMsgIndex(i)) }}</button>
                <button
                  type="button"
                  class="msg-action-btn"
                  data-testid="draft-chat-llm-info"
                  aria-label="查看 LLM 请求"
                  title="查看这条消息对应的 LLM 请求"
                  @click="openMessageLlmRequests(m, chatMsgIndex(i))"
                >ℹ</button>
              </div>
            </div>
          </template>

          <!-- 本轮实时流式输出：独立 class，不改变「已完成消息」的 .msg 计数 -->
          <div v-if="pendingUser" class="turn-pending" data-testid="chat-pending-user">
            <div class="who">我</div>
            <div class="bubble" v-html="renderMd(pendingUser)" />
            <ChatAttachmentChips v-if="pendingUserAttachments.length" :attachments="pendingUserAttachments" chip-test-id="chat-attachment-chip" />
          </div>
          <div v-if="sending" class="turn-stream" data-testid="chat-streaming">
            <div class="who">◉ Orbit · Agent · 实时生成中…<time v-if="streamStartedAt" :datetime="streamStartedAt" data-testid="chat-streaming-time">{{ fmtDateTime(streamStartedAt) }}</time>
              <button
                type="button"
                class="msg-action-btn streaming-llm-info"
                data-testid="draft-chat-streaming-llm-info"
                aria-label="查看本次请求的 LLM 请求"
                title="查看本次请求的 LLM 请求"
                @click="openStreamingLlmRequests"
              >ℹ 查看本次请求</button>
            </div>
            <template v-for="(seg, si) in streamSegments" :key="streamSegKey(seg, si)">
              <ReasoningBlock v-if="seg.type === 'reasoning'" :text="seg.text || ''" :time="seg.created_at" streaming />
              <div v-else-if="seg.type === 'text'" class="bubble-wrap">
                <time class="seg-time" :datetime="seg.created_at || undefined" data-testid="chat-stream-content-time">{{ fmtDateTime(seg.created_at) || '时间未知' }}</time>
                <div class="bubble streaming" v-html="mdHtml(seg, seg.text || '', true)" />
              </div>
              <div v-else-if="seg.type === 'tool'" class="tool-row">
                <div class="tool-card" :class="{ warn: seg.status === 'warn' }" data-testid="chat-stream-tool">
                  <span class="tool-ico">{{ seg.name === 'ask_user' ? '❝' : '⚙' }}</span>
                  <b>{{ seg.label || toolName(seg.name || '', seg.args) }}</b>
                  <time class="seg-time" :datetime="seg.created_at || undefined" data-testid="chat-stream-tool-time">{{ fmtDateTime(seg.created_at) || '时间未知' }}</time>
                  <span v-if="seg.purpose" class="tool-purpose" data-testid="chat-stream-tool-purpose">{{ seg.purpose }}</span>
                  <span class="tool-summary">{{ seg.summary || seg.argsText || '调用中…' }}</span>
                </div>
              </div>
            </template>
            <div v-for="u in streamUsers" :key="'su-' + u.id" class="turn-user" data-testid="chat-stream-user">
              <div class="who">我 <span class="queued-chip delivered">排队消息 · 已送入本轮</span></div>
              <div class="bubble" v-html="renderMd(u.content)" />
            </div>
            <div v-if="!streamSegments.length && !streamUsers.length" class="bubble streaming thinking"><span class="dot-pulse" />正在思考…<span v-if="thinkingSeconds >= 2" class="thinking-elapsed">已等待 {{ thinkingSeconds }}s</span></div>
          </div>
          <div
            v-for="q in queuedUsers"
            :key="'q-' + q.id"
            class="turn-queued"
            data-testid="chat-queued-user"
            :data-chat-index="q.index !== undefined ? q.index : undefined"
          >
            <div class="who">
              我 <span class="queued-chip">排队中 · 下一次模型请求前发送</span>
              <button
                type="button"
                class="small msg-action-btn btn-cancel-queued"
                data-testid="btn-cancel-queued"
                aria-label="撤回排队消息"
                title="撤回这条还没发送的排队消息"
                :disabled="cancelQueuedBusyId === q.id"
                @click="cancelQueuedMessage(q)"
              >{{ cancelQueuedBusyId === q.id ? '撤回中…' : '撤回' }}</button>
            </div>
            <div class="bubble" v-html="renderMd(q.content)" />
            <ChatAttachmentChips v-if="q.attachments && q.attachments.length" :attachments="q.attachments" chip-test-id="chat-attachment-chip" />
          </div>
          <p v-if="cancelQueuedNotice" class="failure-box" role="alert" data-testid="chat-queued-cancel-error" style="margin-top: 6px">{{ cancelQueuedNotice }}</p>

          <div v-if="pendingNotice && !questionOpen" class="pending-q-banner" data-testid="chat-pending-question">
            <span v-if="pendingNotice.questions && pendingNotice.questions.length > 1">❝ Agent 有 {{ pendingNotice.questions.length }} 个待回答的问题：{{ pendingNotice.questions[0].question }} 等</span>
            <span v-else>❝ Agent 有一个待回答的问题：{{ pendingNotice.question }}</span>
            <button class="small" data-testid="chat-reopen-question" @click="reopenQuestion">回答</button>
          </div>
        </div>

        <div v-if="!followChat" class="chat-back-latest-row" data-testid="chat-back-latest-row">
          <button type="button" class="small chat-back-latest" data-testid="chat-back-latest" @click="followToLatest">回到最新 ↓</button>
        </div>
        <p v-if="editError && !editSaving && editingMsgIndex === null" class="failure-box msg-edit-error" role="alert" data-testid="draft-chat-edit-error" style="margin-top: 8px">{{ editError }}</p>

        <div class="composer">
          <p v-if="compactError" class="failure-box" role="alert" data-testid="chat-compact-error">{{ compactError }}</p>
          <ContextMeter
            v-if="draft.context"
            :usage="draft.context"
            :collapsed="!draftContextOpen"
            :compacting="compacting"
            :disabled="sending || pageLocked"
            confirm-compact
            compact-test-id="chat-compact-btn"
            @compact="compactContext"
            @toggle="draftContextOpen = !draftContextOpen"
          />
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
          <div
            class="composer-attach-zone"
            :class="{ dragging: attachDragging }"
            data-testid="chat-attach-dropzone"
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
            <small v-if="attachUploading" class="attach-uploading" data-testid="chat-attachment-uploading">附件上传中…</small>
          </div>
          <div class="composer-input-row">
            <label class="attach-btn" data-testid="btn-chat-attach" aria-label="添加附件" title="添加附件（图片 / 文本 / 代码，≤10MB）">
              <span aria-hidden="true">📎</span>
              <input
                ref="attachInputRef"
                type="file"
                multiple
                class="attach-input"
                data-testid="chat-attach-input"
                :accept="attachAccept"
                :disabled="pageLocked"
                @change="onAttachFileChange"
              />
            </label>
            <textarea
              ref="inputRef"
              v-model="input"
              data-testid="chat-input"
              rows="3"
              placeholder="输入消息，或粘贴配置 / 代码…（Markdown · Enter 发送 / Shift+Enter 换行；生成中可继续发送，消息会在下一次模型请求前带上；回复由真实 Agent 流式生成，支持工具调用与提问）"
              style="margin-top: 6px"
              :disabled="pageLocked"
              @keydown="onKeydown"
              @paste="onKeydownPaste"
            />
          </div>
          <div class="composer-action-row-right" style="margin-top: 6px">
            <div class="composer-action-row">
              <button class="small" type="button" data-testid="chat-code-btn" :disabled="pageLocked" @click="insertCode">代码块</button>
              <button
                v-if="sending || draft.generating"
                type="button"
                class="danger"
                data-testid="btn-stop-chat"
                aria-label="停止生成"
                :disabled="stopDraftBusy || stoppingDraft"
                @click="stopDraftFromInput()"
              >
                {{ stopDraftBusy || stoppingDraft ? '停止中…' : '停止' }}
              </button>
              <button
                class="primary"
                data-testid="chat-send"
                :disabled="pageLocked || !input.trim() || attachUploading"
                @click="send"
              >
                {{ sending ? '排队发送 ↑' : '发送 ↑' }}
              </button>
            </div>
          </div>
        </div>
      </section>

      <section class="chat-side">
        <div class="between">
          <h2 style="margin: 0">项目档案　{{ draft.values.filter(Boolean).length }}/6</h2>
          <span class="tag gray">{{ draft.ready ? '资料完整' : '待补齐' }}</span>
        </div>
        <div class="profile-stack">
          <div class="profile-sec" data-testid="chat-env-line">
            <div class="profile-sec-head">
              <b>运行环境</b>
              <span class="row" style="gap: 6px; align-items: center">
                <span class="profile-tag" data-testid="chat-env-mode-tag">{{ draftHasEnv ? '真实训练' : '模拟模式' }}</span>
                <button
                  type="button"
                  class="small"
                  data-testid="chat-env-new-btn"
                  :disabled="envBindPending || pageLocked"
                  @click="openEnvCreate('training')"
                >＋ 新建运行环境</button>
              </span>
            </div>
            <div class="row" style="margin-top: 6px">
              <button
                type="button"
                class="small"
                data-testid="chat-env-edit"
                :disabled="pageLocked"
                @click="openEnvSelectDialog('training')"
              >切换运行环境</button>
              <small v-if="envsError" class="env-picker-error" data-testid="chat-env-load-error">{{ envsError }}</small>
            </div>
            <template v-if="draftHasEnv">
              <template v-if="draft.env">
                <div class="profile-item-title">
                  <b>{{ draft.env.name }}</b>
                  <span class="profile-source">{{ draft.env.username }}@{{ draft.env.host }}{{ draft.env.port ? ':' + draft.env.port : '' }}</span>
                </div>
                <div v-if="draft.env.remote_root" class="profile-path">{{ draft.env.remote_root }}</div>
                <div v-if="draft.env.reference_dir" class="profile-note">参考工程：{{ draft.env.reference_dir }}</div>
              </template>
              <template v-else>
                <div class="profile-note" data-testid="chat-env-id-only">已绑定运行环境 #{{ draft.env_id }}（环境详情未返回）</div>
              </template>
            </template>
            <template v-else>
              <div class="profile-note" data-testid="chat-env-unbound">未绑定运行环境（模拟模式）</div>
              <div class="profile-note">可在对话中让 Agent 配置 SSH 运行环境</div>
            </template>
          </div>
          <div class="profile-sec" data-testid="chat-test-env-line">
            <div class="profile-sec-head">
              <b>测试环境</b>
              <span class="row" style="gap: 6px; align-items: center">
                <span v-if="draft.test_env" class="profile-tag">独立测试环境</span>
                <button
                  type="button"
                  class="small"
                  data-testid="chat-test-env-new-btn"
                  :disabled="envBindPending || pageLocked"
                  @click="openEnvCreate('test')"
                >＋ 新建</button>
              </span>
            </div>
            <div class="row" style="margin-top: 6px">
              <button
                type="button"
                class="small"
                data-testid="chat-test-env-edit"
                :disabled="pageLocked"
                @click="openEnvSelectDialog('test')"
              >切换测试环境</button>
            </div>
            <template v-if="draft.test_env">
              <div class="profile-item-title">
                <b>{{ draft.test_env.name }}</b>
                <span class="profile-source">{{ draft.test_env.username }}@{{ draft.test_env.host }}{{ draft.test_env.port ? ':' + draft.test_env.port : '' }}</span>
              </div>
              <div v-if="draft.test_env.remote_root" class="profile-path">{{ draft.test_env.remote_root }}</div>
              <div v-if="draft.test_env.reference_dir" class="profile-note">参考工程：{{ draft.test_env.reference_dir }}</div>
            </template>
            <div v-else class="profile-note">
              {{ draftHasEnv ? '测试环境：与运行环境相同' : '测试环境：未单独配置（与运行环境相同）' }}
            </div>
          </div>
          <div class="profile-sec" data-testid="chat-contract-line">
            <div class="profile-sec-head">
              <b>训练契约</b>
              <span class="row" style="gap: 6px; align-items: center">
                <span class="profile-tag" :class="draftContractTagClass" data-testid="chat-contract-status">{{ draftContractStatus }}</span>
                <button
                  type="button"
                  class="small"
                  data-testid="chat-contract-validate"
                  :disabled="!draftHasEnv || contractChecking || pageLocked"
                  @click="checkDraftContract"
                >{{ contractChecking ? '校验中…' : '校验契约' }}</button>
              </span>
            </div>
            <p v-if="contractError" class="failure-box" role="alert" data-testid="chat-contract-error">{{ contractError }}</p>
            <template v-if="!draftHasEnv">
              <div class="profile-note" data-testid="chat-contract-sim">模拟模式（未绑定训练环境），暂不可校验。</div>
            </template>
            <template v-else>
              <div v-if="draftContract" class="profile-note" data-testid="chat-contract-checked-at">
                最近校验：{{ fmtDateTime(draftContract.checked_at) || '—' }}
              </div>
              <div v-if="contractLegacy" class="profile-note" data-testid="chat-contract-legacy">
                当前契约按旧版规则校验通过，建议重新校验或让 Agent 修复契约。
              </div>
              <p v-if="draftContract?.error" class="failure-box" role="alert" data-testid="chat-contract-error-detail">{{ draftContract.error }}</p>
              <ul v-if="draftContract?.checks?.length" class="contract-checks" data-testid="chat-contract-checks">
                <li
                  v-for="c in draftContract.checks"
                  :key="c.name"
                  class="contract-check"
                  :class="c.ok ? 'ok' : 'fail'"
                  data-testid="chat-contract-check"
                >
                  <span class="contract-check-label">{{ c.label || c.name }}</span>
                  <span class="tag" :class="c.ok ? 'run' : 'fail'">{{ c.ok ? '通过' : '未通过' }}</span>
                  <small>{{ c.detail }}</small>
                </li>
              </ul>
              <div v-else-if="!draftContract" class="profile-note" data-testid="chat-contract-empty">
                尚未校验。可点击「校验契约」，或让 Agent 生成 orbit_metrics.py / orbit_eval.py 后自检。
              </div>
            </template>
          </div>
          <div class="profile-sec" data-testid="chat-breed-env-line">
            <div class="profile-sec-head">
              <b>繁衍环境</b>
              <span class="row" style="gap: 6px; align-items: center">
                <span class="profile-tag" data-testid="chat-breed-env-count">{{ draftBreedEnvIds.length ? `已选 ${draftBreedEnvIds.length} 台` : '未绑定' }}</span>
                <small v-if="breedEnvSaving" class="env-picker-hint" data-testid="chat-breed-env-saving">保存中…</small>
              </span>
            </div>
            <small class="profile-note" style="display: block">可绑定多台繁衍环境并行执行数据繁衍任务，不绑定不影响训练与测试环境。</small>
            <div v-if="!breedingEnvOptions.length && !envsError" class="profile-note" data-testid="chat-breed-env-empty">暂无「繁衍环境」类型的运行环境，请先在环境管理页新建繁衍环境。</div>
            <div v-if="draftBreedEnvIds.length" class="profile-note" data-testid="chat-breed-env-names">
              已绑定：{{ draftBreedEnvNames.join('、') }}
            </div>
            <div v-if="breedingEnvOptions.length" class="row" style="margin-top: 6px">
              <button type="button" class="small" data-testid="chat-breed-env-edit" :disabled="pageLocked" @click="openEnvMultiDialog('breeding')">编辑繁衍环境</button>
            </div>
          </div>
          <div class="profile-sec" data-testid="chat-general-env-line">
            <div class="profile-sec-head">
              <b>通用环境</b>
              <span class="row" style="gap: 6px; align-items: center">
                <span class="profile-tag" data-testid="chat-general-env-count">{{ draftGeneralEnvIds.length ? `已选 ${draftGeneralEnvIds.length} 台` : '未绑定' }}</span>
                <small v-if="generalEnvSaving" class="env-picker-hint" data-testid="chat-general-env-saving">保存中…</small>
              </span>
            </div>
            <small class="profile-note" style="display: block">可绑定多台通用环境；协调者可通过 read_project_config 查看，并在通用环境上使用文件工具（可读写）与 run_bash。</small>
            <div v-if="!generalEnvOptions.length && !envsError" class="profile-note" data-testid="chat-general-env-empty">暂无「通用环境」类型的运行环境，请先在环境管理页新建通用环境。</div>
            <div v-if="draftGeneralEnvIds.length" class="profile-note" data-testid="chat-general-env-names">
              已绑定：{{ draftGeneralEnvNames.join('、') }}
            </div>
            <div v-if="generalEnvOptions.length" class="row" style="margin-top: 6px">
              <button type="button" class="small" data-testid="chat-general-env-edit" :disabled="pageLocked" @click="openEnvMultiDialog('general')">编辑通用环境</button>
            </div>
          </div>
          <div class="profile-sec" data-testid="chat-tests-section">
            <div class="profile-sec-head">
              <b>独立测试集（{{ draft.tests.length }}）</b>
              <button class="small" data-testid="chat-tests-btn" :disabled="pageLocked" @click="testOpen = true">追加</button>
            </div>
            <div v-if="draft.tests.length" class="profile-list">
              <div v-for="(t, i) in draft.tests" :key="i" class="profile-item" data-testid="chat-test-item">
                <div class="profile-item-title">
                  <span class="profile-badge" :data-testid="'chat-test-item-' + i">T{{ i + 1 }}</span>
                  <b>{{ t[0] }}</b>
                  <span class="profile-tag" :data-testid="'chat-test-kind-' + i">{{ testKindLabel(testKind(t), draft.test_kind_options) }}</span>
                </div>
                <div class="profile-path">{{ t[1] }}</div>
                <span v-if="testDesc(t)" class="profile-note" data-testid="chat-test-desc">描述：{{ testDesc(t) }}</span>
              </div>
            </div>
            <div v-else class="profile-empty">尚未登记独立测试集</div>
          </div>
          <div class="profile-sec" data-testid="chat-rows-section">
            <div class="profile-sec-head">
              <b>训练数据源（{{ draft.rows.length }} 个目录）</b>
              <button class="small" data-testid="chat-rows-btn" :disabled="pageLocked" @click="rowsOpen = true">编辑</button>
            </div>
            <div v-if="draft.rows.length" class="profile-list">
              <div v-for="(r, i) in draft.rows" :key="i" class="profile-item" data-testid="chat-row-item">
                <div class="profile-item-title">
                  <b>{{ r[0] }}</b>
                  <span v-if="r[1]" class="profile-tag">{{ r[1] }}</span>
                  <span class="profile-source">{{ sourceLabel(r[4]) }}</span>
                </div>
                <div class="profile-path">{{ r[2] }}</div>
                <div class="profile-meta">
                  <span>权重 {{ r[3] }}</span>
                  <span>采样占比 {{ ratioOf(draft.rows, r) }}</span>
                </div>
                <div v-if="r[5]" class="profile-note">说明：{{ r[5] }}</div>
              </div>
            </div>
            <div v-else class="profile-empty">尚未登记训练数据目录</div>
          </div>
        </div>
        <small>上方已平铺展示独立测试集与训练数据源；需登记至少一个训练数据目录。点击下方任意资料项，通过对话补充或更正。</small>
        <div v-for="(f, i) in fields" :key="f" class="field">
          <button class="link" style="padding: 0; font-weight: 600" :data-testid="'chat-field-' + i" :disabled="pageLocked" @click="pickField(i)">{{ f }} ↗</button>
          <div class="field-val" :data-testid="'chat-fieldval-' + i">{{ draft.values[i] || '待补充' }}</div>
        </div>
        <hr />
        <details v-if="draftProjectBrief" style="margin-top: 6px">
          <summary>项目初始注入 Prompt 快照</summary>
          <pre class="plain" data-testid="chat-project-brief">{{ draftProjectBrief }}</pre>
        </details>
        <details v-if="lastPrompt" open>
          <summary>本轮 Prompt 注入快照</summary>
          <pre class="plain" data-testid="chat-last-prompt">{{ lastPrompt }}</pre>
        </details>
        <p v-if="pageLocked && !isConfirmed" class="confirm-locked-hint" role="status" data-testid="chat-confirm-locked-hint">
          提交中：正在生成项目指纹并{{ draft.kind === 'modify' ? '更新项目配置版本' : '创建项目' }}，请稍候…提交期间页面已锁定，禁止对话与修改任何内容。
        </p>
        <p>
          <button
            class="small chat-confirm-btn"
            data-testid="chat-confirm"
            :disabled="!draft.ready || (draft.kind === 'modify' && !draft.changed) || pageLocked"
            @click="confirm"
          >
            {{ isConfirmed ? '已确认' : pageLocked ? '提交中…' : draft.kind === 'modify' ? '确认修改（生成新配置版本）' : '确认创建项目' }}
          </button>
        </p>
        <p v-if="contractWarning" class="contract-warning" data-testid="chat-contract-warning">{{ contractWarning }}</p>
        <small v-if="draft.kind === 'modify'">已有目标继续沿用原配置版本；新目标使用修改后的版本。</small>
        <small v-else>默认私有，可在项目中心共享到企业。</small>
        <p v-if="error" class="failure-box" role="alert" data-testid="chat-error">{{ error }}</p>
      </section>
    </div>

    <!-- Question Tool 弹窗：Agent 调用 ask_user 时暂停并让用户回答 -->
    <el-dialog
      :model-value="questionOpen"
      title="Agent 提问（Question Tool）"
      class="q-dialog"
      width="min(480px, 94vw)"
      :close-on-click-modal="false"
      :show-close="false"
      data-testid="chat-question-dialog"
    >
      <template v-if="question">
        <p v-if="question.purpose" class="q-purpose" data-testid="chat-question-purpose">提问目的：{{ question.purpose }}</p>
        <div v-for="(item, qi) in question.questions" :key="qi" class="q-item" :data-testid="'chat-question-item-' + qi">
          <p class="q-text" :data-testid="qi === 0 ? 'chat-question-text' : 'chat-question-text-' + qi">
            <span v-if="question.questions.length > 1" class="q-index">{{ qi + 1 }}.</span>{{ item.question }}
          </p>
          <div v-if="item.options.length" class="q-options">
            <button
              v-for="(o, i) in item.options"
              :key="i"
              type="button"
              class="q-option"
              :class="{ selected: answers[qi] === o.label }"
              :data-testid="(qi === 0 ? 'chat-question-option-' : `chat-question-option-${qi}-`) + i"
              :disabled="sending || pageLocked"
              @click="pickOption(qi, o.label)"
            >
              <b>{{ o.label }}</b>
              <small v-if="o.description">{{ o.description }}</small>
            </button>
          </div>
          <label v-if="!item.options.length || question.questions.length === 1" style="margin-top: 6px">
            {{ item.options.length ? '或者直接输入回答' : '你的回答' }}
            <textarea
              v-model="answers[qi]"
              rows="2"
              :data-testid="qi === 0 ? 'chat-question-input' : `chat-question-input-${qi}`"
              placeholder="输入你的回答…（Ctrl+Enter 提交）"
              :disabled="pageLocked"
              @keydown.ctrl.enter.prevent="answerQuestion()"
            />
          </label>
        </div>
        <small v-if="question.questions.length > 1" class="muted" data-testid="chat-question-hint">共 {{ question.questions.length }} 个问题，全部回答后一起提交给 Agent。</small>
        <div class="between">
          <button type="button" class="small" data-testid="chat-question-later" @click="question = null">稍后回答</button>
          <button type="button" class="small" data-testid="chat-question-submit" :disabled="sending || !allAnswered || pageLocked" @click="answerQuestion()">提交回答</button>
        </div>
      </template>
    </el-dialog>

    <!-- 切换运行环境 / 测试环境 -->
    <el-dialog
      v-model="envSelectOpen"
      :title="envSelectKind === 'test' ? '选择测试环境' : '选择运行环境'"
      width="min(520px, 96vw)"
      data-testid="chat-env-select-dialog"
    >
      <form @submit.prevent="submitEnvSelectDialog">
        <label style="display: block">
          {{ envSelectKind === 'test' ? '测试环境' : '运行环境' }}
          <select v-model="envSelectDraft" class="env-select-dialog-select" data-testid="chat-env-select" style="margin-top: 6px; width: 100%">
            <option value="">{{ envSelectKind === 'test' ? '与运行环境相同' : '模拟模式（不绑定运行环境）' }}</option>
            <option v-for="e in envSelectOptions" :key="e.id" :value="String(e.id)">{{ envOptionLabel(e) }}</option>
          </select>
        </label>
        <p class="muted" style="margin: 8px 0 0">
          {{ envSelectKind === 'test' ? '不选则测试环境与运行环境相同。' : '不选则使用模拟模式（不绑定运行环境）。' }}
        </p>
        <div class="row" style="justify-content: flex-end; margin-top: 12px">
          <button type="button" class="small" data-testid="chat-env-select-cancel" :disabled="envSaving || testEnvSaving" @click="envSelectOpen = false">取消</button>
          <button
            type="button"
            class="small primary"
            data-testid="chat-env-select-save"
            :disabled="envSaving || testEnvSaving || envSelectDraft === envSelectCurrentValue"
            @click="submitEnvSelectDialog"
          >{{ (envSelectKind === 'test' ? testEnvSaving : envSaving) ? '保存中…' : '保存' }}</button>
        </div>
      </form>
    </el-dialog>

    <!-- 多选繁衍 / 通用环境 -->
    <el-dialog
      v-model="envMultiOpen"
      :title="envMultiKind === 'general' ? '编辑通用环境' : '编辑繁衍环境'"
      width="min(520px, 96vw)"
      data-testid="chat-env-multi-dialog"
    >
      <p class="muted" style="margin-top: 0">{{ envMultiKind === 'general' ? '可绑定多台通用环境；协调者可通过 read_project_config 查看，并在通用环境上使用文件工具（可读写）与 run_bash。' : '可绑定多台繁衍环境并行执行数据繁衍任务，不绑定不影响训练与测试环境。' }}</p>
      <div v-if="envMultiOptions.length" class="breed-env-options" :data-testid="envMultiKind === 'general' ? 'chat-general-env-options' : 'chat-breed-env-options'">
        <label v-for="e in envMultiOptions" :key="e.id" class="breed-env-option" :data-testid="(envMultiKind === 'general' ? 'chat-general-env-option-' : 'chat-breed-env-option-') + e.id">
          <input
            type="checkbox"
            :checked="envMultiDraft.includes(e.id)"
            :disabled="envMultiSaving || pageLocked"
            @change="onEnvMultiToggle(e.id, $event)"
          />
          <span>
            <b>{{ e.name }}</b>
            <small class="muted">{{ e.username }}@{{ e.host }}</small>
          </span>
        </label>
      </div>
      <p v-else class="muted">{{ envMultiKind === 'general' ? '暂无「通用环境」类型的运行环境，请先在环境管理页新建通用环境。' : '暂无「繁衍环境」类型的运行环境，请先在环境管理页新建繁衍环境。' }}</p>
      <p v-if="envMultiSaving" class="muted" style="margin-top: 8px">保存中…</p>
      <div class="row" style="justify-content: flex-end; margin-top: 12px">
        <button type="button" class="small" data-testid="chat-env-multi-close" :disabled="envMultiSaving" @click="envMultiOpen = false">完成</button>
      </div>
    </el-dialog>

    <!-- 删除草稿确认 -->
    <el-dialog v-model="deleteOpen" title="删除草稿" width="min(420px, 96vw)">
      <p>确定删除这个未完成的项目筹备草稿吗？删除后无法恢复。</p>
      <div class="between">
        <button type="button" class="small" @click="deleteOpen = false">取消</button>
        <button type="button" class="small danger" data-testid="chat-delete-confirm" :disabled="deleting || pageLocked" @click="removeDraft">{{ deleting ? '删除中…' : '确认删除' }}</button>
      </div>
    </el-dialog>

    <LlmRequestDialog
      v-model:modelValue="llmDialogVisible"
      :title="llmDialogTitle"
      :loading="llmDialogLoading"
      :error="llmDialogError"
      :requests="llmDialogRequests"
      :live="llmDialogLive"
      :empty-text="llmDialogEmptyText"
    />

    <DatasetEditorDialog v-model="rowsOpen" :rows="draft.rows" mode="draft" :target-id="draft.id" @saved="onRowsSaved" />

    <!-- 新建运行环境（新建后自动绑定到当前草稿） -->
    <EnvFormDialog
      :model-value="envDialogOpen"
      :env="null"
      :default-kind="envDialogRole === 'test' ? 'test' : 'training'"
      @update:model-value="envDialogOpen = $event"
      @saved="onEnvCreated"
    />

    <el-dialog v-model="testOpen" title="追加独立测试集" width="min(460px, 96vw)" destroy-on-close>
      <div class="row">
        <span v-for="(t, i) in draft.tests" :key="i" class="tag gray">T{{ i + 1 }} · {{ t[0] }}</span>
      </div>
      <label>测试集名称<input v-model.trim="testName" data-testid="chat-test-name" placeholder="例如 噪声场景" :disabled="pageLocked" /></label>
      <label>独立目录<input v-model.trim="testPath" data-testid="chat-test-path" placeholder="例如 /data/test_noise" :disabled="pageLocked" /></label>
      <label>描述（可选）<input v-model.trim="testDescription" data-testid="chat-test-desc" maxlength="300" placeholder="例如 噪声场景，仅用于最终验收" :disabled="pageLocked" /></label>
      <label v-if="draft.task_type === 'wake_word'">测试集类型
        <select v-model="testKindValue" data-testid="chat-test-kind" :disabled="pageLocked">
          <option v-for="o in chatTestKindOptions" :key="o.value" :value="o.value">{{ o.label }}</option>
        </select>
      </label>
      <p style="font-size: 12px" class="muted">仅追加；不覆盖既有集合、指标或历史实验。</p>
      <p v-if="testError" class="failure-box" role="alert" data-testid="chat-test-error">{{ testError }}</p>
      <div class="between">
        <small>追加后写入草稿，确认项目后生效。</small>
        <button class="small" data-testid="chat-test-save" :disabled="testBusy || pageLocked" @click="addTest">追加到草稿</button>
      </div>
    </el-dialog>
  </div>
  <div v-else class="empty">{{ loading ? '加载对话草稿中…' : error || '草稿不存在' }}</div>
</template>

<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, toRaw, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage } from 'element-plus/es/components/message/index'
import MarkdownIt from 'markdown-it'
import { getActivePinia } from 'pinia'
import { useUiStore } from '../stores/ui'
import { ElMessageBox } from 'element-plus/es/components/message-box/index'
import { api, bindDraftBreedEnvs, bindDraftGeneralEnvs, exportDraftChat, getDraftLlmRequests, listTrainingEnvs, streamGet, streamRequest, validateDraftContract } from '../api/client'
import type { ChatAttachment, ChatSegment, LlmRequestLog, ProjectContract, TrainingEnv } from '../api/types'
import AskDetail from '../components/AskDetail.vue'
import LlmRequestDialog from '../components/LlmRequestDialog.vue'
import { useLlmRequestDialog } from '../composables/useLlmRequestDialog'
import ContextMeter from '../components/ContextMeter.vue'
import ToolList from '../components/ToolList.vue'
import ReasoningBlock from '../components/ReasoningBlock.vue'
import MessageBubble from '../components/MessageBubble.vue'
import DatasetEditorDialog from '../components/DatasetEditorDialog.vue'
import EnvFormDialog from '../components/EnvFormDialog.vue'
import { envOptionLabel, envSelectValue, parseEnvSelectValue } from '../utils/env'
import { errText, fmtDateTime, ratioOf, testKind, testKindLabel } from '../utils/format'
import { isLegacyContract } from '../utils/contract'
import { localChatTime, messageCopyText, streamSegKey, toolArgsJson as segArgsJson, appendStreamDelta } from '../utils/chatHelpers'
import { useFollowScroll } from '../composables/useFollowScroll'
import { usePolling } from '../utils/usePolling'
import { downloadTextFile } from '../utils/download'
import { copyCodeFromClick } from '../utils/clipboard'
import { renderMarkdown } from '../utils/markdown'
import { useMessageCopy } from '../utils/useMessageCopy'
import { parseAskPayload, type AskQuestion } from '../utils/question'
import { resolveContextWarning } from '../utils/contextWarning'
import { splitHighlight } from '../utils/chatSearch'
import { useChatSearch } from '../utils/useChatSearch'
import { useMessageWindow } from '../utils/useMessageWindow'
import { useStreamMarkdown } from '../utils/useStreamMarkdown'
import { useChatInput, type ChatCommand } from '../utils/useChatInput'
import { CHAT_ATTACHMENT_ACCEPT, useChatAttachments } from '../utils/useChatAttachments'
import ChatAttachmentChips from '../components/ChatAttachmentChips.vue'
import ChatInputOverlays from '../components/ChatInputOverlays.vue'
import { joinTitleParts, setPageTitle } from '../utils/pageTitle'

const route = useRoute()
const router = useRouter()
const ui = getActivePinia() ? useUiStore() : null
const md = MarkdownIt({ html: false, breaks: true })
const fields = ['项目名称', '研究任务', '运行环境', '数据与划分', '指标', '执行与约束']
const ROW_SOURCES = ['本地目录', 'Agent 生成', '公网下载']

/** 数据行来源：缺失/越界显示「未登记」，不再默认成「本地目录」 */
function sourceLabel(v: any) {
  if (v === null || v === undefined || v === '') return '未登记'
  const n = Number(v)
  if (!Number.isInteger(n) || n < 0 || n >= ROW_SOURCES.length) return '未登记'
  return ROW_SOURCES[n]
}

interface QuestionItem {
  question: string
  options: { label: string; description?: string }[]
}
interface QuestionState {
  question_id: string
  questions: QuestionItem[]
  purpose: string
}
interface StreamSegment extends ChatSegment {
  label?: string
  argsText?: string
  status?: 'running' | 'ok' | 'warn'
}
interface QueuedUser {
  id: number
  content: string
  /** 已落库的排队占位在 draft.messages 中的 0 基下标（用于 DELETE .../messages/{index}/queue）；本地未落库时缺省 */
  index?: number
  attachments?: ChatAttachment[]
}
interface AskDetailData {
  purpose: string
  questions: AskQuestion[]
}
interface AskCallEntry extends AskDetailData {
  toggleTestId: string
}

const draft = ref<any>(null)

// 浏览器标签页标题：修改项目草稿加载后显示「项目名称 - 项目工作区」，其余回退到路由默认标题
const chatPageTitle = computed(() => {
  const d = draft.value
  if (d && d.kind === 'modify') return joinTitleParts(Array.isArray(d.values) ? d.values[0] : '', '项目工作区')
  return ''
})
watch(
  chatPageTitle,
  (title) => setPageTitle(title || String(route.meta?.title || '项目工作区')),
  { immediate: true },
)
/** 草稿是否已绑定运行环境：同时看 env 摘要与 env_id，避免 env 摘要缺失时把真实草稿误标成模拟 */
const draftHasEnv = computed(() => {
  const d = draft.value
  if (!d) return false
  if (d.env) return true
  return d.env_id !== null && d.env_id !== undefined && d.env_id !== ''
})
const draftContract = computed<ProjectContract | null>(() => draft.value?.contract ?? null)
const draftContractStatus = computed(() => {
  if (!draftHasEnv.value) return '模拟模式'
  const c = draftContract.value
  if (!c) return '未校验'
  return c.ok ? '通过' : '未通过'
})
const draftContractTagClass = computed(() => {
  if (!draftHasEnv.value) return 'contract-sim'
  const c = draftContract.value
  if (!c) return 'contract-unchecked'
  return c.ok ? 'contract-pass' : 'contract-fail'
})
const contractWarning = computed(() => {
  if (!draftHasEnv.value) return ''
  const c = draftContract.value
  if (c?.ok) return ''
  return '训练契约尚未通过；可先校验，或让 Agent 生成脚本后自检。'
})
/** 契约修复草稿（由项目页「让 Agent 自动修复契约」创建）：标题与顶部提示「契约修复」 */
const contractFixDraft = computed(() => Boolean(draft.value?.contract_fix))
/** 旧版规则校验通过的历史契约：仅提示建议重新校验，不阻塞项目 */
const contractLegacy = computed(() => !!draftHasEnv.value && !!draftContract.value?.ok && isLegacyContract(draftContract.value))
const contractChecking = ref(false)
const contractError = ref('')
const loading = ref(true)
const error = ref('')
const input = ref('')
const sending = ref(false)
const confirming = ref(false)
const confirmedProjectId = ref<number | null>(null)
/** 草稿已确认完成：只读保留对话，可进入项目页 */
const isConfirmed = computed(() => draft.value?.status === 'confirmed')
/** 提交中或已确认锁定整个草稿页：本地确认/轮询中、后端 confirming，或已确认 */
const pageLocked = computed(() => confirming.value || isConfirmed.value || draft.value?.status === 'confirming' || draft.value?.confirming === true)
// 桌面端：生成中向主进程上报，用于阻止系统睡眠/托盘显示生成状态
const runningKey = computed(() => `draft:${String(route.params.draftId || 'current')}`)
watch(sending, (v) => ui?.setRunningChat(runningKey.value, v), { immediate: true })
// 确认提交为后端异步执行：轮询草稿状态直到 confirmed / 失败 / 超时
const CONFIRM_POLL_INTERVAL_MS = 1000
const CONFIRM_POLL_TIMEOUT_MS = 5 * 60 * 1000
const CONFIRM_POLL_MAX_FAILURES = 5
/** 当前确认轮询目标（每次 startConfirmPolling 重置；null 表示无轮询目标） */
interface ConfirmPollTarget {
  draftId: number
  kind: string
  seq: number
  startedAt: number
  failures: number
}
let confirmPollTarget: ConfirmPollTarget | null = null
let confirmPollSeq = 0
/** 确认状态轮询器：immediate=false 保持既有「启动 1 秒后首次查询」的节奏，由 usePolling 负责定时器链 */
const confirmPoller = usePolling(runConfirmTick, { interval: CONFIRM_POLL_INTERVAL_MS, immediate: false })
const compacting = ref(false)
const compactError = ref('')
const draftTools = computed<any[]>(() => (Array.isArray(draft.value?.available_tools) ? draft.value.available_tools : []))
const draftSystemPrompt = computed(() => String(draft.value?.system_prompt || ''))
/**
 * 项目初始注入 Prompt 快照（原项目详情页展示的 project.brief）：
 * 修改草稿所属项目当前版本的初始注入 Prompt，只读展示，不进对话输入。
 */
const draftProjectBrief = ref('')
const draftProjectBriefProjectId = computed(() => {
  const d = draft.value
  if (!d || d.kind !== 'modify') return 0
  const pid = Number(d.project_id || 0)
  return pid > 0 ? pid : 0
})
async function loadDraftProjectBrief() {
  const pid = draftProjectBriefProjectId.value
  draftProjectBrief.value = ''
  if (!pid) return
  try {
    const p = await api.get<any>(`/projects/${pid}`)
    if (draftProjectBriefProjectId.value === pid) draftProjectBrief.value = String(p?.brief || '')
  } catch {
    // 初始注入 Prompt 快照只是辅助信息，读取失败不影响对话
  }
}
const draftCompression = computed<any>(() => draft.value?.compression || null)
const draftCompressionSummary = computed(() => String(draftCompression.value?.summary || '').trim())
const draftCompressionText = computed(() => {
  const c = draftCompression.value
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
const draftContextWarning = computed(() => resolveContextWarning(draft.value?.context))

/* ---------- 顶部按钮收纳的对话面板（参考协调者对话框：默认全部收起） ---------- */
const draftToolsOpen = ref(false)
const draftPromptOpen = ref(false)
const draftCompressionOpen = ref(false)
const draftSearchOpen = ref(false)
/** 底部上下文默认只显示颜色条，点击后展开完整明细 */
const draftContextOpen = ref(false)

type DraftPanelKey = 'tools' | 'prompt' | 'compression' | 'search'

/** 顶部面板互斥展开：打开一个时收起其他，避免面板叠加侵占对话空间 */
function toggleDraftPanel(key: DraftPanelKey) {
  const panels = {
    tools: draftToolsOpen,
    prompt: draftPromptOpen,
    compression: draftCompressionOpen,
    search: draftSearchOpen,
  }
  const target = panels[key]
  const next = !target.value
  for (const panel of Object.values(panels)) panel.value = false
  if (key === 'search') searchQuery.value = ''
  target.value = next
  // 收起搜索时保留输入，重新打开后按原输入恢复匹配结果
  if (key === 'search' && next && searchInput.value.trim()) applySearch()
}

/** 顶部压缩面板的「立即压缩」：先确认，再复用 compactContext */
async function confirmCompactDraftContext() {
  if (compacting.value || sending.value || !draft.value || pageLocked.value) return
  try {
    await ElMessageBox.confirm(
      '将把较早对话压缩为摘要，原文仍保留在历史记录中。',
      '立即压缩',
      { confirmButtonText: '立即压缩', cancelButtonText: '取消', type: 'info' },
    )
  } catch {
    return
  }
  await compactContext()
}
const lastPrompt = ref('')
const rowsOpen = ref(false)
const testOpen = ref(false)
const testName = ref('')
const testPath = ref('')
const testDescription = ref('')
const testKindValue = ref('')
const chatTestKindOptions = computed(() => {
  const opts = draft.value?.test_kind_options
  if (Array.isArray(opts) && opts.length) return opts
  return [
    { value: 'wake', label: '唤醒测试集' },
    { value: 'false_wake', label: '误唤醒测试集' },
    { value: '', label: '普通测试集' },
  ]
})
const testError = ref('')
const testBusy = ref(false)
const deleting = ref(false)
const deleteOpen = ref(false)
const exporting = ref(false)
const exportError = ref('')
let exportSeq = 0
const threadRef = ref<HTMLElement | null>(null)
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
/** 待发送附件（模板 v-for 用）；ChatAttachmentChips 组件内过滤空值 */
const pendingAttachList = computed<ChatAttachment[]>(() => pendingAttachments.value)
/** 本轮已发送、正在流式中的 user 消息附件（pendingUser 气泡渲染；与待发送列表分离） */
const pendingUserAttachments = ref<ChatAttachment[]>([])

function hasAttachments(list: any): boolean {
  // 模板里的 list 可能来自 draft（reactive Proxy），Array.isArray(Proxy) 为 false，需先 toRaw
  const raw = toRaw(list)
  return Array.isArray(raw) && raw.length > 0
}

/** textarea paste：剪贴板里有图片 / 文件时上传（纯文本粘贴不拦截） */
function onKeydownPaste(e: ClipboardEvent) {
  if (onAttachPaste(e)) e.preventDefault()
}
/* ---------- 输入框体验原语：草稿 / 历史 / @ 提及 / / 命令 / Esc 停止 ---------- */

const stopDraftBusy = ref(false)
/** 停止请求已受理（接口返回 active/stopping），等待 SSE stopped / done 后恢复 */
const stoppingDraft = ref(false)

/** 排队消息撤回：正在撤回的排队气泡 id（有值时禁用对应撤回按钮） */
const cancelQueuedBusyId = ref<number | null>(null)
/** 撤回失败（409 已进入本轮 / 404 已失效 / 其他错误）的可见错误提示 */
const cancelQueuedNotice = ref('')

/** 取草稿里排队的用户占位下标（status=queued，按内容匹配，从尾部找未占用的） */
function queuedIndexInDraft(messages: any[], content: string, claimed: Set<number>): number | null {
  for (let i = messages.length - 1; i >= 0; i--) {
    const m = messages[i]
    if (
      m &&
      m.role === 'user' &&
      String(m.status || '') === 'queued' &&
      String(m.content || '') === String(content || '') &&
      !claimed.has(i)
    ) {
      return i
    }
  }
  return null
}

/**
 * 撤回仍在排队中的草稿消息（messageId 为 draft.messages 的 0 基下标）。
 * 刚提交的排队气泡还没有下标（服务端占位尚未刷新到本地）：先拉一次草稿拿到真实下标再撤回。
 */
async function cancelQueuedMessage(q: QueuedUser) {
  const d = draft.value
  if (!d || cancelQueuedBusyId.value !== null) return
  const draftId = d.id
  const key = q.id
  cancelQueuedBusyId.value = key
  cancelQueuedNotice.value = ''
  try {
    let index = q.index
    if (index === undefined) {
      const fresh = await api.get(`/projects/chat-drafts/${draftId}`)
      if (!draft.value || draft.value.id !== draftId) return
      const claimed = new Set<number>()
      for (const other of queuedUsers.value) if (other.id !== key && other.index !== undefined) claimed.add(other.index)
      const msgs = Array.isArray(fresh?.messages) ? fresh.messages : []
      const found = queuedIndexInDraft(msgs, q.content, claimed)
      if (found === null) {
        const msg = '无法定位排队消息，请刷新后重试'
        cancelQueuedNotice.value = msg
        ElMessage.error(msg)
        return
      }
      index = found
      // 回填下标（刷新后的占位顺序与下一致）
      q.index = found
    }
    await api.del(`/projects/chat-drafts/${draftId}/messages/${index}/queue`)
    if (!draft.value || draft.value.id !== draftId) return
    // 移除本地排队气泡 + 重新拉取草稿（服务端已移除占位，后续消息下标会前移）
    removeQueuedFromLocal(q)
    ElMessage.success('已撤回排队消息')
    void refreshDraftAfterQueueChange(draftId)
  } catch (e) {
    const status = Number((e as any)?.status)
    if (status === 409) {
      // 消息已进入本轮请求：从排队区移除并刷新（此时已作为本轮 user 消息落库）
      if (draft.value && draft.value.id === draftId) {
        removeQueuedFromLocal(q)
        void refreshDraftAfterQueueChange(draftId)
      }
      cancelQueuedNotice.value = '消息已进入本轮请求，无法撤回'
      ElMessage.error('消息已进入本轮请求，无法撤回')
    } else if (status === 404) {
      if (draft.value && draft.value.id === draftId) {
        removeQueuedFromLocal(q)
        void refreshDraftAfterQueueChange(draftId)
      }
      cancelQueuedNotice.value = '消息不存在或已失效'
      ElMessage.warning('消息不存在或已失效')
    } else {
      cancelQueuedNotice.value = errText(e)
      ElMessage.error(errText(e))
    }
  } finally {
    if (cancelQueuedBusyId.value === key) cancelQueuedBusyId.value = null
  }
}

function removeQueuedFromLocal(q: QueuedUser) {
  if (q.index !== undefined) {
    const i = queuedUsers.value.findIndex((x) => x.index === q.index)
    if (i >= 0) queuedUsers.value.splice(i, 1)
  } else {
    const i = queuedUsers.value.findIndex((x) => x.id === q.id)
    if (i >= 0) queuedUsers.value.splice(i, 1)
  }
}

async function refreshDraftAfterQueueChange(draftId: number) {
  try {
    const fresh = await api.get(`/projects/chat-drafts/${draftId}`)
    if (!draft.value || draft.value.id !== draftId) return
    const merged = mergeDraftSystemNotes(draft.value, fresh)
    draft.value = merged
    syncQueuedFromDraft(draftId, Array.isArray(merged?.messages) ? merged.messages : [])
  } catch {
    /* 刷新失败时保留本地移除后的状态 */
  }
}

/**
 * 刷新草稿后，服务端 draft.messages 已带排队占位（role=user & status=queued，主列表渲染并带撤回按钮）：
 * 把已在主列表出现的本地排队气泡移除，避免重复；尚未落库的本地排队气泡保留。
 */
function syncQueuedFromDraft(draftId: number, messages: any[]) {
  if (!draft.value || draft.value.id !== draftId) return
  if (!queuedUsers.value.length) return
  const claimed = new Set<number>()
  const remaining: QueuedUser[] = []
  for (const q of queuedUsers.value) {
    const found = queuedIndexInDraft(messages, q.content, claimed)
    if (found !== null) {
      claimed.add(found)
      continue
    }
    remaining.push(q)
  }
  queuedUsers.value = remaining
}
/** 草稿对话停止当前回合（预留接口 POST /projects/chat-drafts/{id}/stop；后端未实现时 404/405 优雅降级） */
async function stopDraftFromInput() {
  const d = draft.value
  if (!d || pageLocked.value || stopDraftBusy.value) return
  if (!sending.value && !d.generating) {
    ElMessage.info('当前没有进行中的回合')
    return
  }
  const draftId = d.id
  stopDraftBusy.value = true
  try {
    const res = await api.post<{ ok?: boolean; active?: boolean; stopping?: boolean }>(`/projects/chat-drafts/${draftId}/stop`, {
      reason_code: 'other',
      reason_label: '用户主动停止',
      note: '',
    })
    if (!draft.value || draft.value.id !== draftId) return
    if (res && res.active === false) {
      // 无进行中的回合：不改动生成态（可能有流收尾竞态），仅提示
      ElMessage.info('当前没有进行中的回合')
    } else {
      // 停止已受理：按钮进入「停止中…」，等 SSE stopped / done 后由 resetStreamState 恢复
      stoppingDraft.value = true
      ElMessage.success('已请求停止')
    }
  } catch (e) {
    const status = Number((e as any)?.status)
    if (status === 404 || status === 405) {
      // 后端尚未实现停止接口：不改动现有生成态，仅提示
      ElMessage.warning('当前对话暂不支持停止')
    } else {
      ElMessage.error(errText(e))
    }
  } finally {
    stopDraftBusy.value = false
  }
}

const draftChatCommands: ChatCommand[] = [
  { name: 'compact', description: '压缩较早的对话上下文（调用手动压缩接口）', run: () => compactContext() },
  { name: 'export', description: '导出当前对话为 Markdown', run: () => exportDraft() },
  { name: 'stop', description: '停止当前回合生成', run: () => stopDraftFromInput() },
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
  recordHistory: recordInputHistory,
  clearDraft: clearChatInputDraft,
  onKeydown: onChatInputKeydown,
} = useChatInput({
  kind: 'draft',
  id: () => draft.value?.id,
  input,
  textarea: inputRef,
  // 草稿对话暂无可靠的提及数据源：输入 @ 不弹面板（不伪造数据）
  mentions: () => [],
  commands: draftChatCommands,
  locked: () => pageLocked.value,
  send: () => send(),
  stop: () => stopDraftFromInput(),
})

// 运行环境列表与草稿环境绑定保存状态
const envs = ref<TrainingEnv[]>([])
function envKindOf(e: TrainingEnv): string {
  return String(e.kind || 'training')
}
// 项目槽位只能绑定同类型环境：训练环境 / 测试环境 / 繁衍环境 / 通用环境
const trainingEnvOptions = computed(() => envs.value.filter((e) => envKindOf(e) === 'training'))
const testEnvOptions = computed(() => envs.value.filter((e) => envKindOf(e) === 'test'))
const breedingEnvOptions = computed(() => envs.value.filter((e) => envKindOf(e) === 'breeding'))
const generalEnvOptions = computed(() => envs.value.filter((e) => envKindOf(e) === 'general'))
const envsError = ref('')
const envSaving = ref(false)
const testEnvSaving = ref(false)
// 新建运行环境弹窗：来源区域决定创建成功后绑定到 training-env 还是 test-env
const envDialogOpen = ref(false)
const envDialogRole = ref<'training' | 'test'>('training')
const envBindPending = ref(false)
/** 切换运行环境 / 测试环境弹窗 */
const envSelectOpen = ref(false)
const envSelectKind = ref<'training' | 'test'>('training')
const envSelectDraft = ref('')
const envSelectOptions = computed(() => (envSelectKind.value === 'test' ? testEnvOptions.value : trainingEnvOptions.value))
const envSelectCurrentValue = computed(() => envSelectValue(envSelectKind.value === 'test' ? draft.value?.test_env_id : draft.value?.env_id))

function openEnvSelectDialog(kind: 'training' | 'test') {
  if (pageLocked.value) return
  envSelectKind.value = kind
  const cur = kind === 'test' ? draft.value?.test_env_id : draft.value?.env_id
  envSelectDraft.value = envSelectValue(cur)
  envSelectOpen.value = true
}

async function submitEnvSelectDialog() {
  const kind = envSelectKind.value
  const next = envSelectDraft.value
  const prev = envSelectCurrentValue.value
  if (next === prev) return
  const current = draft.value
  if (!current) return
  const savingRef = kind === 'training' ? envSaving : testEnvSaving
  if (savingRef.value) return
  const draftId = current.id
  const prevId = (kind === 'training' ? current.env_id : current.test_env_id) ?? null
  savingRef.value = true
  try {
    const path = kind === 'training' ? 'training-env' : 'test-env'
    const res = await api.put(`/projects/chat-drafts/${draftId}/${path}`, { env_id: parseEnvSelectValue(next) })
    if (!draft.value || draft.value.id !== draftId) return
    if (
      res &&
      typeof res === 'object' &&
      res.id === draftId &&
      Array.isArray(res.messages) &&
      Array.isArray(res.values) &&
      'env_id' in res
    ) {
      const prevContext = draft.value.context
      draft.value = res
      if (!draft.value.context && prevContext) draft.value.context = prevContext
    } else {
      await load()
    }
    envSelectOpen.value = false
    if (kind === 'training') {
      ElMessage.success(parseEnvSelectValue(next) === null ? '已解绑运行环境，回到模拟模式' : '运行环境已更新')
    } else {
      ElMessage.success(parseEnvSelectValue(next) === null ? '测试环境已改为与运行环境相同' : '测试环境已更新')
    }
  } catch (e) {
    ElMessage.error(errText(e))
  } finally {
    savingRef.value = false
  }
}

/** 多选繁衍环境 / 通用环境弹窗 */
const envMultiOpen = ref(false)
const envMultiKind = ref<'breeding' | 'general'>('breeding')
const envMultiOptions = computed(() => (envMultiKind.value === 'general' ? generalEnvOptions.value : breedingEnvOptions.value))
const envMultiDraft = computed<number[]>(() => (envMultiKind.value === 'general' ? draftGeneralEnvIds.value : draftBreedEnvIds.value))
const envMultiSaving = computed(() => (envMultiKind.value === 'general' ? generalEnvSaving.value : breedEnvSaving.value))

function openEnvMultiDialog(kind: 'breeding' | 'general') {
  if (pageLocked.value) return
  envMultiKind.value = kind
  envMultiOpen.value = true
}

/** 弹窗内勾选：复用原有乐观更新 + 回滚逻辑（事件来自复选框） */
function onEnvMultiToggle(id: number, event: Event) {
  if (envMultiKind.value === 'general') void onGeneralEnvToggle(id, event)
  else void onBreedEnvToggle(id, event)
}
// 进入提交中状态时收起所有可修改草稿的弹窗，避免弹窗内控件仍可操作
watch(pageLocked, (locked) => {
  if (!locked) return
  testOpen.value = false
  rowsOpen.value = false
  deleteOpen.value = false
  envDialogOpen.value = false
})
// 繁衍环境（草稿阶段多选）：以 draft.breed_env_ids 为准
const breedEnvSaving = ref(false)
const draftBreedEnvIds = computed<number[]>(() => {
  const raw = draft.value?.breed_env_ids
  if (!Array.isArray(raw)) return []
  const out: number[] = []
  for (const v of raw) {
    const n = Number(v)
    if (Number.isInteger(n) && n > 0 && !out.includes(n)) out.push(n)
  }
  return out
})
const draftBreedEnvNames = computed<string[]>(() => {
  const d = draft.value
  if (!d) return []
  const names = new Map<number, string>()
  if (Array.isArray(d.breed_envs)) {
    for (const e of d.breed_envs) {
      const id = Number(e?.id)
      if (Number.isInteger(id) && id > 0 && e?.name) names.set(id, String(e.name))
    }
  }
  for (const e of envs.value) {
    if (e && e.id && e.name) names.set(e.id, e.name)
  }
  return draftBreedEnvIds.value.map((id) => names.get(id) || `环境 #${id}`)
})

function orderBreedEnvIds(ids: number[]): number[] {
  const set = new Set(ids)
  const out: number[] = []
  for (const e of envs.value) {
    if (set.has(e.id)) {
      out.push(e.id)
      set.delete(e.id)
    }
  }
  for (const id of ids) {
    if (set.has(id)) {
      out.push(id)
      set.delete(id)
    }
  }
  return out
}

async function onBreedEnvToggle(id: number, event: Event) {
  const el = event.target as HTMLInputElement | null
  const current = draft.value
  if (!current) return
  const prev = draftBreedEnvIds.value
  if (pageLocked.value) {
    if (el) el.checked = prev.includes(id)
    return
  }
  if (breedEnvSaving.value) {
    if (el) el.checked = prev.includes(id)
    return
  }
  const has = prev.includes(id)
  const checked = el ? !!el.checked : !has
  if (checked === has) return
  const next = orderBreedEnvIds(checked ? [...prev, id] : prev.filter((x) => x !== id))
  const draftId = current.id
  breedEnvSaving.value = true
  // 乐观更新勾选状态；失败时回滚
  current.breed_env_ids = next
  try {
    const res = await bindDraftBreedEnvs(draftId, next)
    if (!draft.value || draft.value.id !== draftId) return
    if (
      res &&
      typeof res === 'object' &&
      res.id === draftId &&
      Array.isArray(res.messages) &&
      Array.isArray(res.values) &&
      'breed_env_ids' in res
    ) {
      const prevContext = draft.value.context
      draft.value = res
      if (!draft.value.context && prevContext) draft.value.context = prevContext
    } else if (res && typeof res === 'object' && Array.isArray((res as any).breed_env_ids)) {
      draft.value = { ...draft.value, breed_env_ids: (res as any).breed_env_ids }
    }
    ElMessage.success(next.length ? '繁衍环境已更新' : '已解绑全部繁衍环境')
  } catch (e) {
    if (draft.value && draft.value.id === draftId) {
      draft.value = { ...draft.value, breed_env_ids: prev }
    }
    if (el) el.checked = prev.includes(id)
    ElMessage.error(errText(e))
  } finally {
    breedEnvSaving.value = false
  }
}

// 通用环境（草稿阶段多选）：以 draft.general_env_ids 为准
const generalEnvSaving = ref(false)
const draftGeneralEnvIds = computed<number[]>(() => {
  const raw = draft.value?.general_env_ids
  if (!Array.isArray(raw)) return []
  const out: number[] = []
  for (const v of raw) {
    const n = Number(v)
    if (Number.isInteger(n) && n > 0 && !out.includes(n)) out.push(n)
  }
  return out
})
const draftGeneralEnvNames = computed<string[]>(() => {
  const d = draft.value
  if (!d) return []
  const names = new Map<number, string>()
  if (Array.isArray(d.general_envs)) {
    for (const e of d.general_envs) {
      const id = Number(e?.id)
      if (Number.isInteger(id) && id > 0 && e?.name) names.set(id, String(e.name))
    }
  }
  for (const e of envs.value) {
    if (e && e.id && e.name) names.set(e.id, e.name)
  }
  return draftGeneralEnvIds.value.map((id) => names.get(id) || `环境 #${id}`)
})

function orderGeneralEnvIds(ids: number[]): number[] {
  const set = new Set(ids)
  const out: number[] = []
  for (const e of envs.value) {
    if (set.has(e.id)) {
      out.push(e.id)
      set.delete(e.id)
    }
  }
  for (const id of ids) {
    if (set.has(id)) {
      out.push(id)
      set.delete(id)
    }
  }
  return out
}

async function onGeneralEnvToggle(id: number, event: Event) {
  const el = event.target as HTMLInputElement | null
  const current = draft.value
  if (!current) return
  const prev = draftGeneralEnvIds.value
  if (pageLocked.value) {
    if (el) el.checked = prev.includes(id)
    return
  }
  if (generalEnvSaving.value) {
    if (el) el.checked = prev.includes(id)
    return
  }
  const has = prev.includes(id)
  const checked = el ? !!el.checked : !has
  if (checked === has) return
  const next = orderGeneralEnvIds(checked ? [...prev, id] : prev.filter((x) => x !== id))
  const draftId = current.id
  generalEnvSaving.value = true
  // 乐观更新勾选状态；失败时回滚
  current.general_env_ids = next
  try {
    const res = await bindDraftGeneralEnvs(draftId, next)
    if (!draft.value || draft.value.id !== draftId) return
    if (
      res &&
      typeof res === 'object' &&
      res.id === draftId &&
      Array.isArray(res.messages) &&
      Array.isArray(res.values) &&
      'general_env_ids' in res
    ) {
      const prevContext = draft.value.context
      draft.value = res
      if (!draft.value.context && prevContext) draft.value.context = prevContext
    } else if (res && typeof res === 'object' && Array.isArray((res as any).general_env_ids)) {
      draft.value = { ...draft.value, general_env_ids: (res as any).general_env_ids }
    }
    ElMessage.success(next.length ? '通用环境已更新' : '已解绑全部通用环境')
  } catch (e) {
    if (draft.value && draft.value.id === draftId) {
      draft.value = { ...draft.value, general_env_ids: prev }
    }
    if (el) el.checked = prev.includes(id)
    ElMessage.error(errText(e))
  } finally {
    generalEnvSaving.value = false
  }
}

// 历史提问卡片展开状态（key：assistant tool_call id / tool 消息 tool_call_id 或消息索引）
const expandedAsks = ref<Record<string, boolean>>({})

// 流式状态
const pendingUser = ref('')
const streamSegments = ref<StreamSegment[]>([])
const streamStartedAt = ref('')
// 生成中排队发送的用户消息 / 已送入当前轮次的排队消息
const queuedUsers = ref<QueuedUser[]>([])
const streamUsers = ref<QueuedUser[]>([])
const thinkingSeconds = ref(0)
let thinkingTimer: number | undefined
let queuedSeq = 0
let streamRunSeq = 0
let activeStreamRun = 0
let reconnectAbort: AbortController | null = null
// Question Tool 状态（一次可提多个问题，answers 与 questions 一一对应）
const question = ref<QuestionState | null>(null)
const answers = ref<string[]>([])

const questionOpen = computed(() => !!question.value)
const allAnswered = computed(() => {
  const q = question.value
  if (!q || !q.questions.length) return false
  return q.questions.every((_, i) => !!(answers.value[i] || '').trim())
})
const pendingNotice = computed(() => (sending.value || question.value ? null : draft.value?.pending_question || null))

function renderMd(text: string) {
  return renderMarkdown(text || '')
}
/** 流式气泡的节流 Markdown 渲染：高频 delta 合并为每个窗口最多一次 md.render（历史消息仍走缓存的 renderMd） */
const { mdHtml, dropStreamMarkdown } = useStreamMarkdown()
const { copyMessage, copyLabel } = useMessageCopy()


/** 历史消息 DTO 的 status：仅在排队/发送中显示现有中文标签，避免与本地排队气泡重复 */
function chatStatusLabel(m: any): string {
  const s = String(m?.status || '')
  if (s === 'queued') return '排队中'
  if (s === 'running') return '保存中'
  return ''
}

/** 在草稿对话流里插入带日期的本地系统提示（不落库，刷新后由调用方补回） */
function appendChatSystemNote(content: string, createdAt?: string) {
  if (!draft.value || !content) return
  const at = createdAt || localChatTime()
  const msgs = Array.isArray(draft.value.messages) ? draft.value.messages : []
  if (msgs.some((m: any) => m?.role === 'system' && String(m.content || '') === content && String(m.created_at || '') === at)) return
  draft.value = {
    ...draft.value,
    messages: [...msgs, { role: 'system', content, created_at: at, pending: true }],
  }
}

/** 用服务端快照替换草稿，同时保留本地系统提示（重启续跑 / 中断不会因 done 快照消失） */
function mergeDraftSystemNotes(prev: any, next: any) {
  const notes = (Array.isArray(prev?.messages) ? prev.messages : []).filter(
    (m: any) => m?.role === 'system' || m?.role === 'feedback',
  )
  if (!notes.length || !next) return next
  const msgs = Array.isArray(next.messages) ? next.messages : []
  const extra = notes.filter(
    (n: any) =>
      !msgs.some(
        (m: any) =>
          m?.role === n.role &&
          String(m.content || '') === String(n.content || '') &&
          String(m.created_at || '') === String(n.created_at || ''),
      ),
  )
  return extra.length ? { ...next, messages: [...msgs, ...extra] } : next
}

/** 服务重启中断：先刷新已落库历史，再结束生成态，避免界面停在半截 */
async function finishChatInterrupted(draftId: number, content: string, createdAt?: string) {
  if (!draft.value || draft.value.id !== draftId) return
  appendChatSystemNote(content, createdAt)
  // 本轮流作废：后续事件（含外层 finally）不再重复收尾
  activeStreamRun = 0
  try {
    const fresh = await api.get(`/projects/chat-drafts/${draftId}`)
    if (draft.value?.id === draftId) draft.value = mergeDraftSystemNotes(draft.value, fresh)
  } catch {
    /* 刷新失败时保留当前内容，至少显示中断提示 */
  }
  appendChatSystemNote(content, createdAt)
  resetStreamState()
  sending.value = false
  await scrollBottom()
}


function toolName(name: string, args?: any) {
  if (name === 'update_profile') return '更新项目档案'
  if (name === 'read_profile') return '读取项目档案'
  if (name === 'ask_user') return '提问用户（Question Tool）'
  if (name === 'list_files') return '列出文件'
  if (name === 'read_file') return '读取文件'
  if (name === 'search_files') return '搜索文件'
  if (name === 'write_file') return '写入文件'
  if (name === 'edit_file') return '修改文件'
  if (name === 'run_bash') return '执行命令'
  if (name === 'configure_training_env') return String(args?.role || '').trim().toLowerCase() === 'test' ? '配置测试环境' : '配置运行环境'
  if (name === 'read_training_env') return '读取运行环境'
  return name
}

function testDesc(t: any): string {
  if (!Array.isArray(t)) return ''
  return String(t[2] ?? '').trim()
}

function askCalls(m: any) {
  return (m.tool_calls || []).filter((tc: any) => tc.name === 'ask_user')
}

function askCallKey(i: number, tc: any, ti: number): string {
  const id = tc?.id ? String(tc.id) : ''
  return id ? `call:${id}` : `call:${i}:${ti}`
}

function toolAskKey(m: any, i: number): string {
  return m?.tool_call_id ? `tool:${m.tool_call_id}` : `tool:msg:${i}`
}

// role=tool 的 ask_user 消息（跳过/回答后）：仅当 ui.questions 非空时支持展开
const toolAskDetails = computed<Record<number, AskDetailData>>(() => {
  const out: Record<number, AskDetailData> = {}
  const msgs = Array.isArray(draft.value?.messages) ? draft.value.messages : []
  msgs.forEach((m: any, i: number) => {
    if (m?.role !== 'tool' || m?.name !== 'ask_user') return
    if (!Array.isArray(m?.ui?.questions) || !m.ui.questions.length) return
    out[i] = parseAskPayload(m.ui)
  })
  return out
})

const toolAskToggleTestIds = computed<Record<number, string>>(() => {
  const out: Record<number, string> = {}
  let n = 0
  for (const key of Object.keys(toolAskDetails.value)) {
    const i = Number(key)
    if (!toolAskDetails.value[i]?.questions.length) continue
    out[i] = n === 0 ? 'chat-tool-ask-toggle' : `chat-tool-ask-toggle-${n}`
    n += 1
  }
  return out
})

const toolAskById = computed<Record<string, AskDetailData>>(() => {
  const out: Record<string, AskDetailData> = {}
  const msgs = Array.isArray(draft.value?.messages) ? draft.value.messages : []
  for (const m of msgs) {
    if (m?.role !== 'tool' || m?.name !== 'ask_user' || !m?.tool_call_id) continue
    if (!Array.isArray(m?.ui?.questions) || !m.ui.questions.length) continue
    out[String(m.tool_call_id)] = parseAskPayload(m.ui)
  }
  return out
})

// assistant 历史 ask_user 工具卡片：优先解析 arguments，解析不到时回退到同 tool_call_id 的 tool 消息 ui.questions
const askCallEntries = computed<Record<string, AskCallEntry>>(() => {
  const out: Record<string, AskCallEntry> = {}
  const msgs = Array.isArray(draft.value?.messages) ? draft.value.messages : []
  let n = 0
  msgs.forEach((m: any, i: number) => {
    if (m?.role !== 'assistant') return
    askCalls(m).forEach((tc: any, ti: number) => {
      const key = askCallKey(i, tc, ti)
      const parsed = parseAskPayload(tc?.arguments)
      let questions = parsed.questions
      let purpose = parsed.purpose || callPurpose(tc)
      if (!questions.length && tc?.id) {
        const fb = toolAskById.value[String(tc.id)]
        if (fb) {
          questions = fb.questions
          if (!purpose) purpose = fb.purpose
        }
      }
      const toggleTestId = questions.length ? (n === 0 ? 'chat-ask-toggle' : `chat-ask-toggle-${n}`) : ''
      if (questions.length) n += 1
      out[key] = { purpose, questions, toggleTestId }
    })
  })
  return out
})

function askEntry(i: number, tc: any, ti: number): AskCallEntry {
  return askCallEntries.value[askCallKey(i, tc, ti)] || { purpose: '', questions: [], toggleTestId: '' }
}

function toolAskDetail(i: number): AskDetailData | undefined {
  return toolAskDetails.value[i]
}

function toolAskToggleTestId(i: number): string {
  return toolAskToggleTestIds.value[i] || 'chat-tool-ask-toggle'
}

function isAskExpanded(key: string): boolean {
  return !!expandedAsks.value[key]
}

function toggleAsk(key: string) {
  expandedAsks.value = { ...expandedAsks.value, [key]: !expandedAsks.value[key] }
}

function questionsSummary(args: any): string {
  const list = Array.isArray(args?.questions) ? args.questions : []
  const names = list.map((x: any) => (typeof x === 'string' ? x : x?.question || '')).filter(Boolean)
  if (names.length > 1) return `共 ${names.length} 个问题：${names[0]} …`
  if (names.length === 1) return names[0]
  return args?.question || ''
}

function evPurpose(ev: any): string {
  const raw = ev?.purpose || ev?.arguments?.purpose || ''
  return String(raw || '').trim()
}

function callPurpose(tc: any): string {
  try {
    return evPurpose({ arguments: JSON.parse(tc.arguments || '{}') })
  } catch {
    return ''
  }
}

function toolArgsSummary(tc: any) {
  try {
    const args = JSON.parse(tc.arguments || '{}')
    return questionsSummary(args) || tc.arguments || ''
  } catch {
    return tc.arguments || ''
  }
}

/* ---------- 对话内搜索 ---------- */

type ChatSearchItem = {
  content?: string
  reasoning?: string
  title?: string
  segments?: unknown
  tools?: any[]
}

/** 把 assistant 的 tool_call 转成可搜索的工具条目：名称、参数与提问内容，解析失败静默降级 */
function toolCallSearchItem(tc: any): Record<string, any> {
  const name = typeof tc?.name === 'string' ? tc.name : ''
  let args: any
  if (tc?.arguments && typeof tc.arguments === 'object' && !Array.isArray(tc.arguments)) {
    args = tc.arguments
  } else if (typeof tc?.arguments === 'string' && tc.arguments.trim()) {
    try {
      args = JSON.parse(tc.arguments)
    } catch {
      args = undefined
    }
  }
  let questions: any[] = []
  try {
    const parsed = parseAskPayload(args ?? tc?.arguments)
    questions = Array.isArray(parsed.questions) ? parsed.questions : []
  } catch {
    questions = []
  }
  const out: Record<string, any> = {}
  if (name) {
    out.name = name
    try {
      out.label = toolName(name, args)
    } catch {
      /* 忽略标签映射异常 */
    }
  }
  if (args !== undefined && args !== null) out.args = args
  if (tc?.arguments !== undefined && tc?.arguments !== null) out.arguments = tc.arguments
  if (questions.length) out.questions = questions
  return out
}

/** 每条草稿消息转成一条可搜索的合成「消息」，保证匹配下标等于消息下标 */
function messageSearchItem(m: any): ChatSearchItem {
  if (!m || typeof m !== 'object') return { content: '' }
  const role = String(m.role || '')
  if (role === 'tool') {
    return {
      content: typeof m.content === 'string' ? m.content : '',
      title: m.ui?.label,
      tools: [
        {
          name: m.name,
          label: m.ui?.label,
          purpose: m.ui?.purpose,
          summary: m.ui?.summary,
        },
      ],
    }
  }
  if (role === 'assistant') {
    const calls = Array.isArray(m.tool_calls) ? m.tool_calls : []
    return {
      content: typeof m.content === 'string' ? m.content : '',
      reasoning: typeof m.reasoning === 'string' ? m.reasoning : '',
      segments: m.segments,
      tools: calls.map(toolCallSearchItem),
    }
  }
  return { content: typeof m.content === 'string' ? m.content : '' }
}

const searchItems = computed<ChatSearchItem[]>(() => {
  const msgs = Array.isArray(draft.value?.messages) ? draft.value.messages : []
  return msgs.map(messageSearchItem)
})

/** 滚动到当前匹配消息；若消息内有折叠的 <details>（例如工具参数与输出），顺带展开 */
function scrollToSearchMatch(index: number) {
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
      target.scrollIntoView({ block: 'center', behavior: 'smooth' })
    } catch {
      /* 忽略滚动异常 */
    }
  }
  try {
    const detailsList = Array.from(target.querySelectorAll('details.tool-details')) as HTMLDetailsElement[]
    for (const details of detailsList) {
      if (!details.open) details.open = true
    }
  } catch {
    /* 忽略展开异常 */
  }
}

const {
  input: searchInput,
  query: searchQuery,
  matches: searchMatches,
  currentIndex: searchCurrentIndex,
  currentMessageIndex: searchCurrentMessageIndex,
  matchedIndexes: searchMatchedIndexes,
  countText: searchCountText,
  apply: applySearch,
  step: stepSearch,
  jump: jumpSearch,
  clear: clearSearch,
} = useChatSearch(searchItems, scrollToSearchMatch)

/* ---------- 长对话渲染窗口：默认只渲染最近 60 条，每次「加载更早」向前补 40 条；搜索时渲染全部 ---------- */

const draftMsgWindow = useMessageWindow<any>(() => draft.value?.messages, {
  forceAll: () => Boolean(searchQuery.value),
})
const draftVisibleMessages = draftMsgWindow.visible
const draftMsgHiddenCount = draftMsgWindow.hiddenCount
const draftMsgLoadEarlierStep = draftMsgWindow.loadEarlierStep
/** 当前可见窗口在 draft.messages 中的起始下标：模板中的窗口内下标加它才是消息在完整列表里的真实下标 */
const draftMsgOffset = computed(() =>
  Math.max(0, (Array.isArray(draft.value?.messages) ? draft.value.messages.length : 0) - draftVisibleMessages.value.length),
)

/** 窗口内下标 → draft.messages 真实下标（后端 message_id / 搜索命中 / 编辑状态都基于真实下标） */
function chatMsgIndex(winIndex: number): number {
  return draftMsgOffset.value + winIndex
}

/** 向前补渲染更早的消息，并保持当前阅读位置不跳动 */
function loadEarlierChat() {
  if (!draftMsgWindow.hasHidden.value) return
  const el = threadRef.value
  const prevHeight = el ? el.scrollHeight : 0
  const prevTop = el ? el.scrollTop : 0
  draftMsgWindow.loadEarlier()
  nextTick(() => {
    const node = threadRef.value
    if (!node) return
    node.scrollTop = node.scrollHeight - prevHeight + prevTop
  })
}

function searchKindLabel(m: any): string {
  if (!m || typeof m !== 'object') return '消息'
  const role = String(m.role || '')
  if (role === 'user') return '我'
  if (role === 'assistant') return 'Agent'
  if (role === 'system' || role === 'feedback') return '系统'
  if (role === 'tool') return `工具·${m.name || '未命名工具'}`
  return '消息'
}

function describeToolArgs(ev: any): string {
  if (ev.name === 'ask_user') return questionsSummary(ev.arguments)
  if (ev.name === 'update_profile') {
    const keys = Object.keys(ev.arguments || {})
    return keys.length ? '记录：' + keys.join('、') : ''
  }
  if (ev.name === 'list_files') return ev.arguments?.path || '.'
  if (ev.name === 'read_file') return ev.arguments?.path || ''
  if (ev.name === 'search_files') return `「${ev.arguments?.query || ''}」${ev.arguments?.path ? ' · ' + ev.arguments.path : ''}`
  if (ev.name === 'write_file') return ev.arguments?.path || ''
  if (ev.name === 'edit_file') return ev.arguments?.path || ''
  if (ev.name === 'run_bash') {
    const cmd = String(ev.arguments?.command || '')
    return cmd.length > 120 ? cmd.slice(0, 120) + '…' : cmd
  }
  if (ev.name === 'configure_training_env') {
    const a = ev.arguments || {}
    const isTest = String(a.role || '').trim().toLowerCase() === 'test'
    const name = String(a.name || '').trim()
    const host = String(a.host || '').trim()
    const id = a.env_id ?? a.id
    if (isTest && id !== undefined && id !== null && id !== '') return `测试环境 #${id}`
    if (name && host) return isTest ? `测试环境 · ${name} · ${host}` : `${name} · ${host}`
    if (name) return isTest ? `测试环境 · ${name}` : name
    if (host) return isTest ? `测试环境 · ${host}` : host
    return isTest ? '配置测试环境' : '配置远端运行环境'
  }
  if (ev.name === 'read_training_env') {
    const a = ev.arguments || {}
    if (a.name) return String(a.name)
    if (a.env_id !== undefined && a.env_id !== null && a.env_id !== '') return `#${a.env_id}`
    return '当前运行环境'
  }
  return ''
}

function normalizeQuestion(p: any): QuestionState | null {
  if (!p) return null
  let items: QuestionItem[] = []
  if (Array.isArray(p.questions)) {
    items = p.questions
      .map((x: any) => (typeof x === 'string' ? { question: x, options: [] } : { question: x?.question || '', options: x?.options || [] }))
      .filter((x: QuestionItem) => !!x.question)
  }
  if (!items.length && p.question) items = [{ question: p.question, options: p.options || [] }]
  if (!items.length || !(p.id || p.question_id)) return null
  // purpose 可能在事件顶层，也可能在 tool_call 的 arguments 里；兼容旧数据（description）
  const args = p.arguments && typeof p.arguments === 'object' ? p.arguments : {}
  const purpose = String(p.purpose || args.purpose || args.description || '').trim()
  return { question_id: p.id || p.question_id, questions: items, purpose }
}

function setQuestion(p: any) {
  question.value = normalizeQuestion(p)
  answers.value = question.value ? question.value.questions.map(() => '') : []
}

function openQuestionFromPending() {
  setQuestion(draft.value?.pending_question)
}

function reopenQuestion() {
  openQuestionFromPending()
}

// 跟随到底部的滚动状态机（滚动监听 / 滚轮放开跟随 / 滚到底部）统一由 useFollowScroll 提供
const {
  follow: followChat,
  trackScroll: trackChatScroll,
  onUserWheel: releaseFollowOnUserWheel,
  scrollToBottom: scrollBottom,
  followToLatest,
  resetScrollTracking: resetChatScrollTracking,
} = useFollowScroll(threadRef, { threshold: 120 })
async function loadEnvs() {
  envsError.value = ''
  try {
    const res = await listTrainingEnvs()
    envs.value = Array.isArray(res?.items) ? res.items : []
  } catch (e) {
    envsError.value = `加载运行环境列表失败：${errText(e)}`
  }
}

function openEnvCreate(kind: 'training' | 'test') {
  if (envBindPending.value || pageLocked.value) return
  envDialogRole.value = kind
  envDialogOpen.value = true
}

/** 创建成功后：刷新环境列表 → 按来源区域绑定到当前草稿 → 刷新草稿，失败时保留列表供手动选择 */
async function onEnvCreated(env: TrainingEnv) {
  const kind = envDialogRole.value
  const label = kind === 'training' ? '运行环境' : '测试环境'
  if (!env || env.id === undefined || env.id === null) return
  if (envBindPending.value) return
  if (pageLocked.value) {
    // 提交中不允许修改草稿：仅刷新环境列表，不自动绑定
    void loadEnvs()
    return
  }
  if (!draft.value) {
    ElMessage.error(`${label}「${env.name}」已创建，但当前草稿不可用，未能自动绑定`)
    void loadEnvs()
    return
  }
  const draftId = draft.value.id
  envBindPending.value = true
  try {
    await loadEnvs()
    try {
      const path = kind === 'training' ? 'training-env' : 'test-env'
      const res = await api.put(`/projects/chat-drafts/${draftId}/${path}`, { env_id: env.id })
      if (draft.value && draft.value.id === draftId) {
        if (
          res &&
          typeof res === 'object' &&
          res.id === draftId &&
          Array.isArray(res.messages) &&
          Array.isArray(res.values) &&
          'env_id' in res
        ) {
          const prevContext = draft.value.context
          draft.value = res
          if (!draft.value.context && prevContext) draft.value.context = prevContext
        } else {
          draft.value = await api.get(`/projects/chat-drafts/${draftId}`)
        }
      }
      ElMessage.success(`${label}「${env.name}」已创建并绑定`)
    } catch (e) {
      ElMessage.error(`${label}「${env.name}」已创建成功，但自动绑定失败：${errText(e)}，请在列表中选择`)
      // 刷新环境列表与草稿，确保用户可在下拉中手动选择
      await loadEnvs()
      if (draft.value && draft.value.id === draftId) {
        try {
          draft.value = await api.get(`/projects/chat-drafts/${draftId}`)
        } catch {
          /* keep current state */
        }
      }
    }
  } finally {
    envBindPending.value = false
  }
}

function onEnvSelectChange(kind: 'training' | 'test', event: Event) {
  const el = event.target as HTMLSelectElement | null
  void changeDraftEnv(kind, el?.value ?? '', el)
}

async function changeDraftEnv(kind: 'training' | 'test', rawValue: string, el?: HTMLSelectElement | null) {
  const current = draft.value
  if (!current) return
  const savingRef = kind === 'training' ? envSaving : testEnvSaving
  const prevId = (kind === 'training' ? current.env_id : current.test_env_id) ?? null
  if (pageLocked.value) {
    if (el) el.value = envSelectValue(prevId)
    return
  }
  if (savingRef.value) {
    if (el) el.value = envSelectValue(prevId)
    return
  }
  const nextId = parseEnvSelectValue(rawValue)
  if (nextId === prevId) return
  const draftId = current.id
  savingRef.value = true
  try {
    const path = kind === 'training' ? 'training-env' : 'test-env'
    const res = await api.put(`/projects/chat-drafts/${draftId}/${path}`, { env_id: nextId })
    if (!draft.value || draft.value.id !== draftId) return
    if (
      res &&
      typeof res === 'object' &&
      res.id === draftId &&
      Array.isArray(res.messages) &&
      Array.isArray(res.values) &&
      'env_id' in res
    ) {
      // 返回完整草稿 DTO（含 env / test_env / env_id / test_env_id）
      const prevContext = draft.value.context
      draft.value = res
      if (!draft.value.context && prevContext) draft.value.context = prevContext
    } else {
      await load()
    }
    if (kind === 'training') {
      ElMessage.success(nextId === null ? '已解绑运行环境，回到模拟模式' : '运行环境已更新')
    } else {
      ElMessage.success(nextId === null ? '测试环境已改为与运行环境相同' : '测试环境已更新')
    }
  } catch (e) {
    if (el) el.value = envSelectValue(prevId)
    ElMessage.error(errText(e))
  } finally {
    savingRef.value = false
  }
}

async function load() {
  loading.value = true
  error.value = ''
  const requestedDraftId = Number(route.params.draftId)
  if (!Number.isFinite(requestedDraftId) || !draft.value || draft.value.id !== requestedDraftId) {
    followChat.value = true
    resetChatScrollTracking()
    draftMsgWindow.reset()
  }
  try {
    draft.value = mergeDraftSystemNotes(draft.value, await api.get(`/projects/chat-drafts/${route.params.draftId}`))
    openQuestionFromPending()
    await scrollBottom()
    // 后端异步确认：刷新/重开页面时若草稿仍在确认中，恢复锁定并自动轮询
    if (draft.value?.status === 'confirming' || draft.value?.confirming === true) {
      confirming.value = true
      confirmedProjectId.value = null
      startConfirmPolling(draft.value.id, draft.value.kind)
    } else {
      // 停止可能残留的轮询（例如切换草稿路由）
      stopConfirmPolling()
      confirming.value = false
      if (isConfirmed.value) {
        const pid = Number(draft.value?.confirm_project_id ?? draft.value?.project_id ?? 0)
        confirmedProjectId.value = pid > 0 ? pid : null
      } else {
        confirmedProjectId.value = null
        if (draft.value?.confirm_error) error.value = String(draft.value.confirm_error)
      }
    }
    if (draft.value?.generating && !sending.value) {
      // 刷新/重开页面时后台仍在生成：重新接入 SSE 流以继续显示实时进度
      void attachStream(draft.value.id)
    } else if (draft.value?.status === 'draft' && draft.value?.contract_fix_pending && !sending.value) {
      // 项目页「让 Agent 自动修复契约」创建/复用的草稿：自动按现有对话流发起首轮 Agent 回复
      void startPendingInitialTurn(draft.value)
    }
  } catch (e) {
    error.value = errText(e)
  } finally {
    loading.value = false
  }
}

function onKeydown(e: KeyboardEvent) {
  // 统一交给 useChatInput：弹层拦截 → Esc 退出历史/停止 → ↑↓ 历史 → Enter 发送（Shift+Enter 换行、isComposing 保护）
  onChatInputKeydown(e)
}

function stopThinkingTimer() {
  if (thinkingTimer !== undefined) {
    window.clearInterval(thinkingTimer)
    thinkingTimer = undefined
  }
  thinkingSeconds.value = 0
}

function startThinkingTimer() {
  stopThinkingTimer()
  thinkingTimer = window.setInterval(() => {
    thinkingSeconds.value += 1
  }, 1000)
}

function resetStreamState() {
  stopThinkingTimer()
  pendingUser.value = ''
  pendingUserAttachments.value = []
  for (const seg of streamSegments.value) dropStreamMarkdown(seg)
  streamSegments.value = []
  streamStartedAt.value = ''
  queuedUsers.value = []
  streamUsers.value = []
  // SSE 收到 stopped / done 或流结束：恢复停止按钮
  stoppingDraft.value = false
}

function markUserDelivered(content: string, attachments?: ChatAttachment[]) {
  const idx = queuedUsers.value.findIndex((q) => q.content === content)
  if (idx >= 0) {
    const [item] = queuedUsers.value.splice(idx, 1)
    if (hasAttachments(attachments)) item.attachments = attachments
    streamUsers.value.push(item)
    return
  }
  if (content) {
    const item: QueuedUser = { id: ++queuedSeq, content }
    if (hasAttachments(attachments)) item.attachments = attachments
    streamUsers.value.push(item)
  }
}

// POST 流与刷新后的重连 GET 流共用同一套事件处理逻辑；onError 用于编辑重发时把错误交给内联编辑器
function handleStreamEvent(ev: any, onError?: (msg: string) => void): { interrupted?: boolean } {
  if (!draft.value) return {}
  const evTime = typeof ev.created_at === 'string' && ev.created_at ? ev.created_at : undefined
  if (ev.type === 'reasoning') {
    appendStreamDelta(streamSegments.value, 'reasoning', String(ev.delta ?? ev.text ?? ''), evTime)
    scrollBottom()
  } else if (ev.type === 'text') {
    appendStreamDelta(streamSegments.value, 'text', String(ev.delta ?? ev.text ?? ''), evTime)
    scrollBottom()
  } else if (ev.type === 'user_message') {
    markUserDelivered(String(ev.content || ''), Array.isArray(ev.attachments) ? ev.attachments : undefined)
    scrollBottom()
  } else if (ev.type === 'stopped') {
    // 用户主动停止：本轮已收尾（随后仍可能有 done 快照），立即恢复停止按钮并刷新草稿
    stoppingDraft.value = false
    onStreamStoppedEvent(ev)
  } else if (ev.type === 'tool_call') {
    const id = String(ev.id || `tool-${streamSegments.value.length}`)
    streamSegments.value.push({
      type: 'tool',
      id,
      name: String(ev.name || 'tool'),
      label: toolName(ev.name, ev.arguments),
      argsText: describeToolArgs(ev),
      status: 'running',
      summary: '',
      purpose: evPurpose(ev),
      args: ev.arguments && typeof ev.arguments === 'object' ? ev.arguments : undefined,
      created_at: evTime || localChatTime(),
    })
    scrollBottom()
  } else if (ev.type === 'tool_result') {
    const id = String(ev.id ?? '')
    const t = [...streamSegments.value].reverse().find((x) => x.type === 'tool' && String(x.id || '') === id)
    if (t) {
      t.status = ev.ok ? 'ok' : 'warn'
      t.ok = !!ev.ok
      t.summary = ev.summary || ''
      if (!t.purpose) t.purpose = evPurpose(ev)
      if (ev.args && typeof ev.args === 'object') t.args = ev.args
      if (typeof ev.output === 'string') t.output = ev.output
    }
    scrollBottom()
  } else if (ev.type === 'context') {
    // 草稿工具循环实时推送的上下文占用（含本轮工具调用与工具结果）
    if (draft.value && ev.context && typeof ev.context === 'object') draft.value.context = ev.context
  } else if (ev.type === 'compaction') {
    if (draft.value) {
      draft.value.context_summary = ev.summary || ''
      draft.value.summary_upto = ev.summary_upto || 0
      lastPrompt.value = lastPrompt.value || ''
    }
  } else if (ev.type === 'question') {
    setQuestion(ev)
  } else if (ev.type === 'done') {
    stoppingDraft.value = false
    lastPrompt.value = ev.last_prompt || ''
    if (ev.draft) {
      const prevContext = draft.value?.context
      draft.value = mergeDraftSystemNotes(draft.value, ev.draft)
      // 兼容旧响应：done 快照未带 context 时保留原有占用信息
      if (!draft.value.context && prevContext) draft.value.context = prevContext
    }
    // done 草稿已包含全部排队消息（按顺序），清空本地排队/已送达气泡避免重复
    pendingUser.value = ''
    queuedUsers.value = []
    streamUsers.value = []
    if (ev.pending_question && !question.value) {
      setQuestion(ev.pending_question)
    }
  } else if (ev.type === 'error') {
    const msg = ev.error || 'Agent 调用失败'
    if (onError) onError(msg)
    else error.value = msg
  } else if (ev.type === 'resumed') {
    // 服务重启后已自动续跑：保留并继续显示流式片段，生成态不变
    appendChatSystemNote(String(ev.text || '服务重启，正在继续上一轮'), evTime)
    if (!sending.value) {
      sending.value = true
      streamStartedAt.value = streamStartedAt.value || localChatTime()
      startThinkingTimer()
    }
    scrollBottom()
  } else if (ev.type === 'interrupted') {
    // 服务重启导致本轮中断：先刷新已落库内容再结束生成态
    const draftId = draft.value.id
    void finishChatInterrupted(draftId, String(ev.text || '服务重启，本轮已中断'), evTime)
    return { interrupted: true }
  }
  return {}
}

interface TurnStreamOptions {
  /** 编辑重发：错误交给内联编辑器而非页面错误框；结束后总是重新拉取草稿 */
  editMode?: boolean
}

/**
 * 发送 / 编辑重发共用的 SSE 回合执行器：维护 sending / 流式气泡 / 排队消息，
 * 事件统一交给 handleStreamEvent。返回是否失败与错误文案。
 */
async function runTurnStream(
  draftId: number,
  path: string,
  payload: Record<string, any>,
  echo: string,
  opts: TurnStreamOptions = {},
): Promise<{ failed: boolean; errorMessage: string }> {
  streamRunSeq += 1
  const run = streamRunSeq
  activeStreamRun = run
  reconnectAbort?.abort()
  reconnectAbort = null
  sending.value = true
  error.value = ''
  streamSegments.value = []
  streamStartedAt.value = localChatTime()
  streamUsers.value = []
  pendingUser.value = echo
  // 用户主动发送/编辑重发：恢复自动跟随
  followChat.value = true
  startThinkingTimer()
  scrollBottom()
  let gotEvent = false
  let sawDone = false
  let interrupted = false
  let errorMessage = ''
  try {
    await streamRequest(path, payload, (ev: any) => {
      gotEvent = true
      if (activeStreamRun !== run) return
      if (!draft.value || draft.value.id !== draftId) return
      if (ev.type === 'done') sawDone = true
      const r = handleStreamEvent(ev, (msg) => {
        errorMessage = msg
        if (!opts.editMode) error.value = msg
      })
      if (r.interrupted) interrupted = true
    })
  } catch (e) {
    if (activeStreamRun === run) {
      errorMessage = errText(e)
      if (!opts.editMode) error.value = errorMessage
    }
  } finally {
    if (activeStreamRun !== run) return { failed: false, errorMessage: '' }
    activeStreamRun = 0
    const failed = !!errorMessage
    // SSE 在服务重启时可能直接 EOF：没有 done 且仍在生成态视为连接中断
    const eofNoDone = !failed && !sawDone && !interrupted
    const undelivered = queuedUsers.value.map((q) => q.content)
    resetStreamState()
    sending.value = false
    if (failed && undelivered.length && !input.value.trim()) {
      // 未送达的排队消息放回输入框，避免丢失
      input.value = undelivered[undelivered.length - 1]
    }
    if (opts.editMode || failed || !gotEvent || eofNoDone) {
      // 刷新草稿：保留服务端已记录的消息，同时清掉失败的流式气泡
      try {
        const fresh = await api.get(`/projects/chat-drafts/${draftId}`)
        if (draft.value?.id === draftId) draft.value = mergeDraftSystemNotes(draft.value, fresh)
      } catch {
        /* keep current state */
      }
    }
    if (eofNoDone && !opts.editMode) appendChatSystemNote('连接中断，已刷新历史', localChatTime())
    await scrollBottom()
    return { failed, errorMessage }
  }
}

async function submitTurn(
  payload: { text?: string; answer?: string; question_id?: string; attachments?: number[] },
  echo = '',
  echoAttachments: ChatAttachment[] = [],
) {
  if (sending.value || !draft.value || pageLocked.value) return
  const draftId = draft.value.id
  // 本轮 user 气泡的附件缩略图（pendingUser 渲染）
  pendingUserAttachments.value = echoAttachments.slice()
  await runTurnStream(draftId, `/projects/chat-drafts/${draftId}/messages/stream`, payload, echo)
}

/**
 * 契约修复 / 初始指令草稿：后端已在 draft.messages 中预置用户指令，打开草稿后按现有对话流自动发起首轮 Agent 回复。
 * 后端首轮对话只消费一次该指令（消费后 contract_fix_pending=false），刷新不会重复触发。
 */
async function startPendingInitialTurn(d: any) {
  if (!d || d.status !== 'draft' || !d.contract_fix_pending || d.generating || sending.value || pageLocked.value) return
  const draftId = Number(d.id)
  if (!Number.isFinite(draftId) || draftId <= 0) return
  // 兜底：后端仅在首轮对话中消费一次初始指令；若 409/422（例如未配置个人模型），显示错误后刷新草稿
  const res = await runTurnStream(draftId, `/projects/chat-drafts/${draftId}/messages/stream`, {}, '')
  if (res.failed && res.errorMessage) ElMessage.error(res.errorMessage)
}

// 页面刷新后后台仍在生成：GET 重连流会从头重放事件并继续实时推送，直到 done
async function attachStream(draftId: number) {
  if (!draft.value || draft.value.id !== draftId || sending.value) return
  streamRunSeq += 1
  const run = streamRunSeq
  activeStreamRun = run
  sending.value = true
  error.value = ''
  pendingUser.value = ''
  streamSegments.value = []
  streamStartedAt.value = localChatTime()
  streamUsers.value = []
  queuedUsers.value = []
  stoppingDraft.value = false
  startThinkingTimer()
  scrollBottom()
  const ctrl = new AbortController()
  reconnectAbort = ctrl
  // 若当前轮次的排队消息已被后台在 GET 时持久化（位于最后一条助手消息之后），
  // 重放 user_message 时不再重复追加气泡。
  const baseMessages = Array.isArray(draft.value.messages) ? draft.value.messages.slice() : []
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
      `/projects/chat-drafts/${draftId}/stream`,
      (ev: any) => {
        if (activeStreamRun !== run) return
        if (!draft.value || draft.value.id !== draftId) return
        if (ev.type === 'idle') return
        if (ev.type === 'user_message' && existingTailUser(String(ev.content || ''))) return
        handleStreamEvent(ev)
      },
      { signal: ctrl.signal },
    )
  } catch (e) {
    if (activeStreamRun === run && !ctrl.signal.aborted) error.value = errText(e)
  } finally {
    if (reconnectAbort === ctrl) reconnectAbort = null
    if (activeStreamRun !== run) return
    activeStreamRun = 0
    if (ctrl.signal.aborted) return
    const failed = !!error.value
    const undelivered = queuedUsers.value.map((q) => q.content)
    resetStreamState()
    sending.value = false
    if (failed && undelivered.length && !input.value.trim()) {
      input.value = undelivered[undelivered.length - 1]
    }
    // 无论 done / idle / error，都重新拉取草稿获取最终状态
    if (draft.value?.id === draftId) {
      try {
        draft.value = await api.get(`/projects/chat-drafts/${draftId}`)
        syncQueuedFromDraft(draftId, Array.isArray(draft.value?.messages) ? draft.value.messages : [])
      } catch {
        /* keep current state */
      }
    }
    await scrollBottom()
  }
}

/** SSE 收到 stopped 事件：清掉「停止中」并刷新草稿（拿到最终消息与排队占位） */
function onStreamStoppedEvent(ev: any) {
  const draftId = draft.value?.id
  if (!draftId) return
  void refreshDraftAfterQueueChange(draftId)
}

async function fallbackSend(draftId: number, text: string, attachments: number[] = [], echoAttachments: ChatAttachment[] = []) {
  if (!draft.value || draft.value.id !== draftId) return
  // 后端表示当前没有进行中的轮次：结束本地重连/流式状态后走普通发送流程
  reconnectAbort?.abort()
  reconnectAbort = null
  streamRunSeq += 1
  activeStreamRun = 0
  resetStreamState()
  sending.value = false
  if (question.value) {
    question.value = null
    answers.value = []
  }
  input.value = ''
  const payload: { text?: string; attachments?: number[] } = { text }
  if (attachments.length) payload.attachments = attachments
  await submitTurn(payload, text, echoAttachments)
  inputRef.value?.focus()
}

async function queueMessage(text: string, attachments: number[] = [], echoAttachments: ChatAttachment[] = []) {
  if (!draft.value || pageLocked.value) return
  const draftId = draft.value.id
  error.value = ''
  try {
    const body: { text: string; attachments?: number[] } = { text }
    if (attachments.length) body.attachments = attachments
    const res = await api.post<{ ok: boolean; active: boolean; queued: number }>(
      `/projects/chat-drafts/${draftId}/messages/queue`,
      body,
    )
    if (!draft.value || draft.value.id !== draftId) return
    if (res?.active) {
      input.value = ''
      clearPendingAttachments()
      queuedUsers.value.push({
        id: ++queuedSeq,
        content: text,
        attachments: echoAttachments.length ? echoAttachments : undefined,
      })
      await scrollBottom()
      inputRef.value?.focus()
      return
    }
    await fallbackSend(draftId, text, attachments, echoAttachments)
  } catch (e) {
    const msg = errText(e)
    error.value = msg
    ElMessage.error(msg)
  }
}

async function send() {
  const text = input.value.trim()
  const attachIds = pendingAttachmentIds.value.slice()
  const attachEcho = pendingAttachments.value.slice()
  if ((!text && !attachIds.length) || !draft.value || pageLocked.value) return
  if (attachUploading.value) {
    ElMessage.info('附件上传中，请稍候')
    return
  }
  recordInputHistory(text)
  if (sending.value) {
    if (!text) return
    await queueMessage(text, attachIds, attachEcho)
    return
  }
  if (question.value) {
    question.value = null
    answers.value = []
  }
  input.value = ''
  clearChatInputDraft()
  const payload: { text?: string; attachments?: number[] } = { text }
  if (attachIds.length) payload.attachments = attachIds
  if (attachIds.length) clearPendingAttachments()
  await submitTurn(payload, text, attachEcho)
  inputRef.value?.focus()
}

function pickOption(qi: number, label: string) {
  const q = question.value
  if (!q || sending.value || pageLocked.value) return
  if (q.questions.length === 1 && q.questions[0].options.length) {
    // 单问题：点击选项直接提交（保持原有交互）
    answerQuestion(label)
    return
  }
  answers.value[qi] = label
}

async function answerQuestion(choice?: string) {
  const q = question.value
  if (!q || sending.value || pageLocked.value) return
  let text = ''
  if (choice !== undefined) {
    text = choice.trim()
  } else if (q.questions.length === 1) {
    text = (answers.value[0] || '').trim()
  } else {
    text = q.questions
      .map((item, i) => `${i + 1}. ${item.question}：${(answers.value[i] || '').trim()}`)
      .join('\n')
  }
  if (!text) return
  question.value = null
  answers.value = []
  await submitTurn({ answer: text, question_id: q.question_id }, text)
  // 服务端已清掉该问题（例如会话被重置）时，退化为普通消息再发一次，避免弹窗卡死
  if (error.value && error.value.includes('已失效')) {
    error.value = ''
    await submitTurn({ text }, text)
  }
  inputRef.value?.focus()
}

async function compactContext() {
  if (sending.value || compacting.value || !draft.value || pageLocked.value) return
  const draftId = draft.value.id
  compacting.value = true
  compactError.value = ''
  try {
    const res = await api.post(`/projects/chat-drafts/${draftId}/compact`, {})
    if (!draft.value || draft.value.id !== draftId) return
    // 返回对象与 GET 草稿同构（附带 compacted: true），直接替换即可看到摘要与占比变化
    draft.value = res
    ElMessage.success('已压缩较早的上下文')
  } catch (e) {
    compactError.value = errText(e)
  } finally {
    compacting.value = false
  }
}

async function removeDraft() {
  if (!draft.value || deleting.value || pageLocked.value) return
  deleting.value = true
  error.value = ''
  try {
    await api.del(`/projects/chat-drafts/${draft.value.id}`)
    deleteOpen.value = false
    ElMessage.success('草稿已删除')
    await router.push('/projects')
  } catch (e) {
    error.value = errText(e)
    deleteOpen.value = false
  } finally {
    deleting.value = false
  }
}

/** 作废进行中的导出请求，并清空导出错误（离开页面时调用） */
function invalidateExport() {
  exportSeq += 1
  exporting.value = false
  exportError.value = ''
}

/** 导出草稿对话为 Markdown：只读操作，不受提交中锁定影响，不修改草稿内容 */
async function exportDraft() {
  if (exporting.value || !draft.value) return
  const draftId = draft.value.id
  if (draftId === null || draftId === undefined) return
  const seq = ++exportSeq
  exporting.value = true
  exportError.value = ''
  try {
    const res = await exportDraftChat(draftId)
    if (seq !== exportSeq || !draft.value || draft.value.id !== draftId) return
    if (!res || typeof res.content !== 'string') {
      exportError.value = '导出结果为空'
      return
    }
    downloadTextFile(res.filename || 'draft-chat.md', res.content)
    ElMessage.success('已导出对话')
  } catch (e) {
    if (seq !== exportSeq || !draft.value || draft.value.id !== draftId) return
    exportError.value = errText(e)
  } finally {
    if (seq === exportSeq) exporting.value = false
  }
}

function pickField(i: number) {
  if (pageLocked.value) return
  input.value = `${fields[i]}：`
  inputRef.value?.focus()
}

function insertCode() {
  if (pageLocked.value) return
  const el = inputRef.value
  if (!el) return
  input.value += '\n```bash\n\n```\n'
  el.focus()
}

function onRowsSaved(res: any) {
  if (pageLocked.value) return
  draft.value = res
}

async function addTest() {
  if (pageLocked.value) return
  testError.value = ''
  if (!testName.value || !testPath.value) {
    testError.value = '名称和路径不能为空'
    return
  }
  testBusy.value = true
  try {
    const body: any = {
      name: testName.value,
      path: testPath.value,
      description: testDescription.value,
    }
    if (draft.value?.task_type === 'wake_word') body.kind = testKindValue.value
    draft.value = await api.post(`/projects/chat-drafts/${draft.value.id}/tests`, body)
    testName.value = ''
    testPath.value = ''
    testDescription.value = ''
    testKindValue.value = ''
    testOpen.value = false
    await scrollBottom()
  } catch (e) {
    testError.value = errText(e)
  } finally {
    testBusy.value = false
  }
}

async function checkDraftContract() {
  if (!draft.value || contractChecking.value || !draftHasEnv.value || pageLocked.value) return
  const draftId = draft.value.id
  contractChecking.value = true
  contractError.value = ''
  try {
    const res = await validateDraftContract(draftId)
    if (draft.value && draft.value.id === draftId) draft.value.contract = res
    if (res.ok) ElMessage.success('训练契约已通过')
    else ElMessage.error('训练契约未通过，请查看逐项检查')
  } catch (e) {
    contractError.value = errText(e)
    ElMessage.error(contractError.value)
  } finally {
    contractChecking.value = false
  }
}

function stopConfirmPolling() {
  confirmPollSeq += 1
  confirmPollTarget = null
  confirmPoller.stop()
}

function successText(kind: string): string {
  return kind === 'modify' ? '项目已更新为新配置版本' : '项目创建成功'
}

/** 确认成功：停止轮询，留在当前对话页并展示已确认状态（对话记录保留） */
function finishConfirmSuccess(projectId: number, kind: string) {
  stopConfirmPolling()
  confirming.value = false
  confirmedProjectId.value = projectId > 0 ? projectId : null
  if (draft.value && projectId > 0) {
    draft.value = { ...draft.value, status: 'confirmed', confirming: false, confirm_project_id: projectId }
  }
  ElMessage.success(successText(kind))
}

function openProject() {
  const pid = confirmedProjectId.value ?? Number(draft.value?.confirm_project_id ?? draft.value?.project_id ?? 0)
  void router.push(pid > 0 ? `/projects/${pid}` : '/projects')
}

/** 确认失败 / 超时 / 查询失败：解锁界面、展示错误并停止轮询 */
function finishConfirmFailure(message: string, notify = true) {
  stopConfirmPolling()
  confirming.value = false
  error.value = message
  if (notify) ElMessage.error(message)
}

function applyDraftSnapshot(d: any) {
  if (!draft.value || !d || typeof d !== 'object') return
  const prevContext = draft.value.context
  draft.value = d
  if (!draft.value.context && prevContext) draft.value.context = prevContext
}

/** 一次确认状态轮询：由 usePolling 按间隔链式调度，返回后自动排下一次 */
async function runConfirmTick(): Promise<void> {
  const target = confirmPollTarget
  if (!target) return
  const { draftId, seq } = target
  if (seq !== confirmPollSeq) return
  if (!draft.value || draft.value.id !== draftId) {
    // 草稿已切换/关闭：与旧实现一致，不再继续轮询
    confirmPoller.stop()
    return
  }
  let d: any
  try {
    d = await api.get(`/projects/chat-drafts/${draftId}`)
  } catch {
    if (seq !== confirmPollSeq) return
    target.failures += 1
    if (target.failures >= CONFIRM_POLL_MAX_FAILURES || Date.now() - target.startedAt >= CONFIRM_POLL_TIMEOUT_MS) {
      finishConfirmFailure('提交状态查询失败，请刷新页面确认')
    }
    return
  }
  if (seq !== confirmPollSeq) return
  target.failures = 0
  applyDraftSnapshot(d)
  const status = d?.status
  const isConfirming = status === 'confirming' || d?.confirming === true
  const projectId = d?.confirm_project_id
  const confirmErr = String(d?.confirm_error || '').trim()
  if (status === 'confirmed' || (!isConfirming && projectId !== null && projectId !== undefined && !confirmErr)) {
    finishConfirmSuccess(Number(projectId), target.kind || String(d?.kind || draft.value?.kind || 'new'))
    return
  }
  if (!isConfirming) {
    if (confirmErr) {
      finishConfirmFailure(confirmErr)
    } else {
      finishConfirmFailure('提交状态异常，请刷新页面确认')
    }
    return
  }
  if (Date.now() - target.startedAt >= CONFIRM_POLL_TIMEOUT_MS) {
    finishConfirmFailure('提交状态查询失败，请刷新页面确认')
  }
}

/**
 * 后端异步确认期间轮询 GET 草稿（由 usePolling 调度，首次查询在 1 秒后）：
 * - status=confirmed / confirming=false 且带 confirm_project_id：成功
 * - confirming=false 且 confirm_error 非空：失败并解锁
 * - 网络错误可容忍若干次；连续失败或超时 5 分钟后解锁并提示刷新
 */
function startConfirmPolling(draftId: number, kind?: string) {
  stopConfirmPolling()
  confirmPollTarget = {
    draftId,
    kind: kind || '',
    seq: confirmPollSeq,
    startedAt: Date.now(),
    failures: 0,
  }
  confirmPoller.start()
}

async function confirm() {
  if (!draft.value || pageLocked.value) return
  const draftId = draft.value.id
  const kind = String(draft.value.kind || 'new')
  const seq = confirmPollSeq
  confirming.value = true
  error.value = ''
  try {
    const res = await api.post(`/projects/chat-drafts/${draftId}/confirm`, {})
    // 组件已卸载或已开始新的轮询：放弃本次响应
    if (seq !== confirmPollSeq || !draft.value || draft.value.id !== draftId) return
    // 兼容旧同步响应（直接返回项目 DTO，无 status 字段）：按原逻辑直接成功跳转
    if (res && typeof res === 'object' && !('status' in res) && res.id !== undefined && res.id !== null) {
      finishConfirmSuccess(Number(res.id), kind)
      return
    }
    // 兼容后端同步完成（直接返回 confirmed）的响应
    if (res && typeof res === 'object' && res.status === 'confirmed' && res.confirm_project_id !== undefined && res.confirm_project_id !== null) {
      finishConfirmSuccess(Number(res.confirm_project_id), kind)
      return
    }
    if (res && typeof res === 'object' && res.status === 'confirmed') {
      // confirmed 但未带项目 id：继续轮询一次草稿以获取 confirm_project_id
      startConfirmPolling(draftId, kind)
      return
    }
    // 后端异步确认：{ status: 'confirming', draft_id }；开始轮询草稿
    startConfirmPolling(draftId, kind)
  } catch (e) {
    if (seq !== confirmPollSeq) return
    stopConfirmPolling()
    confirming.value = false
    error.value = errText(e)
  }
}

/* ---------- 草稿消息 / 流式气泡对应的 LLM 请求记录弹窗 ---------- */
// 弹窗状态、首次拉取、1.5s 轮询、令牌防过期、关闭/卸载清理统一由 useLlmRequestDialog 负责
interface LlmRequestsQuery {
  messageId?: number
  latest?: boolean
  kind?: string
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
  // 打开时绑定 draftId：草稿被切换/删除后忽略在飞响应、不再轮询，弹窗仍打开时自动重置
  context: computed(() => draft.value?.id ?? null),
  isLive: () => sending.value,
  // 按 kind 筛选的查询不做实时提示；只有 latest 查询在发送中时打开才立即点亮
  initialLive: (q: LlmRequestsQuery | null) => !q?.kind && !!q?.latest && sending.value,
  resultsShouldBeLive: (res, running, q: LlmRequestsQuery | null) =>
    q?.kind ? false : !!res.active || running || sending.value,
  // 轮询判定不看 kind：active 或 running 仍驱动轮询
  shouldPoll: (res, running) => !!res.active || running || sending.value,
})

/**
 * 打开某条消息对应的 LLM 请求。
 * 草稿消息没有数据库 id，message_id 即 draft.messages 的 0 基下标（与后端持久化数组一致）。
 */
function openMessageLlmRequests(m: any, idx: number) {
  const draftId = draft.value?.id
  if (!draftId) return
  const title = '草稿对话 · 查看 LLM 请求'
  const base = { title, context: draftId }
  if (!m || m.pending || m.local) {
    // 本地未持久化消息：生成中查最近一轮，否则直接空态
    if (sending.value) {
      openLlmDialog({ ...base, query: { latest: true }, fetcher: () => getDraftLlmRequests(draftId, { latest: true }) })
    } else {
      openLlmDialog({ ...base, query: null, emptyText: '这条消息尚未保存，暂无对应的 LLM 请求记录' })
    }
    return
  }
  openLlmDialog({ ...base, query: { messageId: idx }, fetcher: () => getDraftLlmRequests(draftId, { messageId: idx }) })
}

function openStreamingLlmRequests() {
  const draftId = draft.value?.id
  if (!draftId) return
  openLlmDialog({
    title: '草稿对话 · 本轮 LLM 请求',
    context: draftId,
    query: { latest: true },
    fetcher: () => getDraftLlmRequests(draftId, { latest: true }),
  })
}
/* ---------- 最后一条用户消息的原地编辑与重新发送 ---------- */

const editingMsgIndex = ref<number | null>(null)
const editText = ref('')
const editError = ref('')
const editSaving = ref(false)

/** 当前对话中最后一条用户消息在 draft.messages 中的下标（仅最后一条可编辑） */
const lastUserMessageIndex = computed<number | null>(() => {
  const list = Array.isArray(draft.value?.messages) ? draft.value.messages : []
  for (let i = list.length - 1; i >= 0; i--) {
    const m = list[i]
    if (m && m.role === 'user') return i
  }
  return null
})

function isEditingMessage(idx: number): boolean {
  return editingMsgIndex.value !== null && editingMsgIndex.value === idx
}

function canEditMessage(m: any, idx: number): boolean {
  if (!m || m.role !== 'user') return false
  if (idx !== lastUserMessageIndex.value) return false
  if (sending.value || editSaving.value) return false
  if (editingMsgIndex.value !== null) return false
  if (pageLocked.value) return false
  return draft.value?.status === 'draft'
}

function startEditMessage(m: any, idx: number) {
  if (!canEditMessage(m, idx)) return
  editingMsgIndex.value = idx
  editText.value = String(m.content || '')
  editError.value = ''
}

function cancelEditMessage() {
  if (editSaving.value) return
  editingMsgIndex.value = null
  editText.value = ''
  editError.value = ''
}

async function saveEditMessage() {
  const idx = editingMsgIndex.value
  const text = editText.value.trim()
  const d = draft.value
  if (idx === null || !text || editSaving.value || sending.value || !d || pageLocked.value) return
  const msgs = Array.isArray(d.messages) ? d.messages : []
  if (idx < 0 || idx >= msgs.length || msgs[idx]?.role !== 'user' || idx !== lastUserMessageIndex.value) return
  if (d.status !== 'draft') return
  const draftId = d.id
  editSaving.value = true
  editError.value = ''
  editingMsgIndex.value = null
  // 乐观更新：替换该用户消息正文并丢弃其后的旧助手 / 工具消息（下标保持不变）
  const edited: any = { ...msgs[idx], content: text }
  delete edited.status
  draft.value = {
    ...d,
    messages: [...msgs.slice(0, idx), edited],
    pending_question: null,
  }
  await scrollBottom()
  let res: { failed: boolean; errorMessage: string }
  try {
    res = await runTurnStream(
      draftId,
      `/projects/chat-drafts/${draftId}/messages/${idx}/edit-resend`,
      { text },
      '',
      { editMode: true },
    )
  } finally {
    editSaving.value = false
  }
  if (!draft.value || draft.value.id !== draftId) return
  if (res.failed) {
    editError.value = res.errorMessage || '保存失败，请稍后重试'
    const now = Array.isArray(draft.value.messages) ? draft.value.messages : []
    if (now[idx]?.role === 'user') {
      editingMsgIndex.value = idx
      editText.value = text
    } else {
      editingMsgIndex.value = null
      editText.value = ''
    }
  } else {
    editText.value = ''
  }
}

watch(
  draftProjectBriefProjectId,
  (pid) => {
    if (pid) void loadDraftProjectBrief()
    else draftProjectBrief.value = ''
  },
  { immediate: true },
)

onMounted(() => {
  void load()
  void loadEnvs()
})
onBeforeUnmount(() => {
  invalidateExport()
  ui?.setRunningChat(runningKey.value, false)
  stopConfirmPolling()
  stopThinkingTimer()
  streamRunSeq += 1
  activeStreamRun = 0
  reconnectAbort?.abort()
  reconnectAbort = null
  closeLlmDialog()
  clearPendingAttachments()
})
</script>

<style scoped>
/* 长对话：默认只渲染最近 60 条时，顶部「加载更早」按钮 */
.chat-load-earlier { display: flex; justify-content: center; margin: 0 0 10px; }
/* 草稿对话：顶部按钮行 + 收纳面板（与协调者对话框一致） */
.chat-box-actions { margin-bottom: 8px; }
.chat-header-actions { display: flex; align-items: center; gap: 4px; flex: 0 1 auto; min-width: 0; max-width: 62vw; overflow-x: auto; padding-bottom: 1px; scrollbar-width: thin; }
.chat-header-actions::-webkit-scrollbar { height: 4px; }
.chat-header-btn { flex: 0 0 auto; white-space: nowrap; padding: 1px 6px; font-size: 11.5px; line-height: 1.6; }
.chat-info-panel { margin: 0 0 8px; padding: 6px 12px; background: #f5f8fd; border-radius: 10px; font-size: 13px; overflow-wrap: anywhere; }
.chat-info-head { display: flex; align-items: center; justify-content: space-between; gap: 8px; color: #32588c; }
.chat-info-head .small { flex: 0 0 auto; }
.chat-info-panel pre { max-height: 30vh; overflow: auto; margin: 6px 0; line-height: 1.65; white-space: pre-wrap; font: 12px/1.65 ui-monospace, SFMono-Regular, Menlo, monospace; }
.chat-compression.chat-info-panel { padding: 7px 12px; background: #fbfdff; border: 1px solid #e2e9f4; border-radius: 10px; font-size: 12px; color: #42546c; }
.composer-action-row-right { display: flex; justify-content: flex-end; }

/* ---------- 对话内搜索 ---------- */
.chat-search { margin-bottom: 6px; flex: 0 0 auto; }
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
.msg.chat-search-hit, .chat-system-note.chat-search-hit, .tool-row.chat-search-hit { box-shadow: inset 3px 0 0 #f0c040; border-radius: 8px; }
.msg.chat-search-current, .chat-system-note.chat-search-current, .tool-row.chat-search-current { box-shadow: inset 3px 0 0 #3d6bea; background: #f5f9ff; border-radius: 8px; }

.chat-system-note {
  display: flex;
  align-items: baseline;
  gap: 8px;
  margin: 0 0 8px;
  padding: 4px 8px;
  border-radius: 8px;
  background: #f4f6f9;
  color: #52657d;
  font-size: 12.5px;
  line-height: 1.6;
}
.chat-system-note.pending { background: #fff8e8; border: 1px solid #f0d49a; color: #8a5a00; }
.chat-system-note time { flex: none; font-size: 11.5px; color: #7e8ea3; white-space: nowrap; }
.chat-system-note-text { min-width: 0; overflow-wrap: anywhere; }
.chat-confirm-btn {
  width: 100%;
}
.chat-back-latest-row { display: flex; justify-content: center; align-items: center; margin-top: 6px; }
.chat-back-latest { flex: none; }
.confirm-success-banner {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  flex-wrap: wrap;
  margin-top: 10px;
  padding: 9px 12px;
  border: 1px solid #b7e0c0;
  border-radius: 10px;
  background: #f0faf2;
  color: #1f6b38;
  font-size: 13px;
}
.confirm-locked-hint {
  margin: 6px 0 8px;
  padding: 7px 9px;
  border: 1px solid #f0d49a;
  border-radius: 8px;
  background: #fff8e6;
  color: #8a6316;
  font-size: 12px;
  line-height: 1.55;
}
.composer .between,
.chat-agent-info { margin: 6px 0; padding: 5px 10px; background: #f5f8fd; border-radius: 10px; font-size: 12.5px; }
.chat-agent-info summary { cursor: pointer; color: #32588c; padding: 4px 0; }
.chat-agent-info pre { max-height: 26vh; overflow: auto; white-space: pre-wrap; font: 12px/1.6 ui-monospace, SFMono-Regular, Menlo, monospace; margin: 6px 0; }
.chat-compression { margin: 6px 0; padding: 7px 10px; border: 1px solid #e2e9f4; border-radius: 10px; background: #fbfdff; font-size: 12px; color: #42546c; }
.chat-compression-head { display: flex; flex-wrap: wrap; align-items: center; gap: 6px 10px; }
.chat-compression-head b { font-size: 12px; color: #1c2f4a; }
.chat-compression-status { color: #52657d; overflow-wrap: anywhere; }
.chat-compression-status.compacted { color: #8a5a00; background: #fff6e0; border: 1px solid #f0d49a; border-radius: 999px; padding: 1px 8px; font-size: 11.5px; line-height: 1.6; }
.chat-compression-status.context-level-warn { color: #92400e; }
.chat-compression-status.context-level-critical { color: #b91c1c; }
.chat-compression-details { margin-top: 5px; }
.chat-compression-details summary { cursor: pointer; color: #32588c; font-size: 12px; }
.chat-compression-details pre { margin: 5px 0 0; max-height: 200px; overflow: auto; background: #f7faff; border: 1px solid #e2e9f4; border-radius: 8px; padding: 8px; font-size: 11.5px; line-height: 1.55; white-space: pre-wrap; word-break: break-word; }

.chat-side > .between {
  gap: 8px;
  align-items: center;
}
.profile-sec-head button {
  margin-left: 8px;
}
.breed-env-options {
  display: grid;
  gap: 4px;
  margin-top: 6px;
}
.breed-env-option {
  display: flex;
  align-items: center;
  gap: 6px;
  padding: 4px 6px;
  border: 1px solid #e8eef6;
  border-radius: 8px;
  cursor: pointer;
  font-size: 12px;
  min-width: 0;
}
.breed-env-option span {
  display: flex;
  flex-wrap: wrap;
  gap: 4px;
  align-items: baseline;
  min-width: 0;
}
.contract-checks {
  list-style: none;
  margin: 8px 0 0;
  padding: 0;
  display: flex;
  flex-direction: column;
  gap: 6px;
}
.contract-check {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px 10px;
  border: 1px solid #e8eef6;
  border-radius: 10px;
  padding: 8px 10px;
  background: #fbfdff;
}
.contract-check.fail {
  border-color: #f0cfcd;
  background: #fff8f7;
}
.contract-check-label {
  font-weight: 600;
  color: #26364a;
}
.contract-check small {
  flex: 1 1 100%;
  color: #6c7c90;
  overflow-wrap: anywhere;
}
.profile-tag.contract-pass {
  color: #1c7c54;
  background: #e8f7ef;
  border-color: #bfe6d1;
}
.profile-tag.contract-fail {
  color: #b23b32;
  background: #fff1ef;
  border-color: #f0cfcd;
}
.profile-tag.contract-unchecked,
.profile-tag.contract-sim {
  color: #6c7c90;
  background: #f4f6f9;
  border-color: #dde5ee;
}
.contract-warning {
  margin: 6px 0 0;
  color: #8a6316;
  background: #fff8e6;
  border: 1px solid #f2dfb2;
  border-radius: 8px;
  padding: 6px 8px;
  font-size: 12px;
}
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
/* ---------- 对话附件 / 停止按钮 / 排队撤回 ---------- */
.composer-attach-zone { border-radius: 10px; transition: background .15s, outline-color .15s; }
.composer-attach-zone.dragging { background: #eef4ff; outline: 2px dashed #8fb0e6; outline-offset: 2px; }
.composer-attachments { margin: 0 0 4px; }
.attach-uploading { display: inline-block; margin: 2px 0 4px; color: #52657d; font-size: 12px; }
.composer-input-row { display: flex; align-items: flex-start; gap: 6px; }
.attach-btn { flex: none; display: inline-flex; align-items: center; justify-content: center; width: 34px; height: 34px; margin-top: 6px; border: 1px solid #d9e2ee; border-radius: 8px; background: #fff; color: #32588c; font-size: 16px; cursor: pointer; position: relative; }
.attach-btn:hover { background: #eef4ff; border-color: #b9cdf0; }
.attach-btn:focus-within { outline: 2px solid #8fb0e6; outline-offset: 1px; }
.attach-input { position: absolute; width: 1px; height: 1px; padding: 0; margin: -1px; overflow: hidden; clip: rect(0 0 0 0); border: 0; opacity: 0; }
.composer-input-row textarea { flex: 1 1 auto; min-width: 0; }
.composer-action-row { display: inline-flex; align-items: center; gap: 6px; }
.btn-cancel-queued { padding: 1px 8px; font-size: 11.5px; color: #b23b32; background: #fff1ef; border: 1px solid #f0cfcd; border-radius: 999px; }
.btn-cancel-queued:hover:not(:disabled) { color: #fff; background: #c9443a; border-color: #c9443a; }
.btn-cancel-queued:disabled { opacity: .55; cursor: default; }
</style>