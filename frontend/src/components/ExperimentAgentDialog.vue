<template>
  <el-dialog
    v-model="visible"
    :title="title"
    width="min(820px, 96vw)"
    class="exp-agent-dialog-wrap"
    destroy-on-close
  >
    <div class="exp-agent" data-testid="exp-agent-dialog">
      <div class="exp-agent-head">
        <div class="row exp-agent-meta">
          <span :class="statusTagClass" data-testid="exp-agent-status">{{ statusLabel }}</span>
          <span v-if="superviseRunning && superviseWaiting" class="tag run" data-testid="exp-agent-supervise-wait">等待训练进展</span>
          <span v-if="trace?.model" class="exp-agent-model" data-testid="exp-agent-model">模型 {{ trace.model }}</span>
          <small v-if="startedText" class="muted">开始 {{ startedText }}</small>
          <small v-if="finishedText" class="muted">结束 {{ finishedText }}</small>
          <button
            v-if="props.experimentId"
            type="button"
            class="exp-agent-export exp-agent-progress-link"
            data-testid="exp-agent-open-progress"
            title="打开该实验的进度详情图"
            @click="progressOpen = true"
          >进度详情图</button>
          <button
            v-if="trace"
            type="button"
            class="exp-agent-info-toggle"
            data-testid="exp-agent-info-toggle"
            :aria-expanded="infoOpen"
            @click="infoOpen = !infoOpen"
          >
            运行信息 <span class="exp-agent-caret" aria-hidden="true">{{ infoOpen ? '▴' : '▾' }}</span>
          </button>
          <button
            v-if="trace"
            type="button"
            class="exp-agent-export"
            data-testid="exp-agent-export"
            :disabled="exporting"
            :title="exportTitle"
            @click="exportAgent"
          >{{ exporting ? '导出中…' : '导出 Markdown' }}</button>
          <button
            v-if="canCompact"
            type="button"
            class="exp-agent-compact-btn"
            data-testid="exp-agent-compact-btn"
            :disabled="compacting"
            :title="compactTitle"
            @click="compactAgent"
          >{{ compacting ? '请求中…' : '压缩上下文' }}</button>
        </div>
        <div class="exp-agent-context" :class="contextWarningClass" data-testid="exp-agent-context">
          <template v-if="contextTotal > 0">
            <span class="exp-agent-context-text">
              已用 {{ contextUsed }}/{{ contextTotal }} tokens（{{ contextPercentText }}%）<template v-if="thinkingTokens > 0"> · 上次思考 {{ thinkingTokens }} tokens（输出）</template> · 触发阈值 {{ compactTrigger }} · 已压缩 {{ compactions }} 次
            </span>
            <div class="exp-agent-context-bar" :class="contextWarningClass" role="img" :aria-label="contextAria">
              <template v-if="contextParts.length">
                <span
                  v-for="seg in contextParts"
                  :key="seg.key"
                  class="exp-agent-context-seg"
                  :class="{ over: contextOver }"
                  :data-testid="'exp-agent-context-seg-' + seg.key"
                  :style="{ width: seg.width + '%', background: seg.color }"
                  :title="seg.title"
                />
                <span
                  v-if="contextFreeWidth > 0"
                  class="exp-agent-context-seg exp-agent-context-seg-free"
                  data-testid="exp-agent-context-seg-free"
                  :style="{ width: contextFreeWidth + '%', background: '#e5e7eb' }"
                  :title="contextFreeTitle"
                />
              </template>
              <span v-else :class="{ over: contextOver }" :style="{ width: contextBarWidth + '%' }" />
            </div>
            <div
              v-if="contextParts.length"
              class="exp-agent-context-legend"
              data-testid="exp-agent-context-legend"
            >
              <span
                v-for="seg in contextParts"
                :key="seg.key"
                class="exp-agent-context-legend-item"
                :data-testid="'exp-agent-context-legend-' + seg.key"
              >
                <i :style="{ background: seg.color }" />{{ seg.label }} {{ seg.percent }}%
              </span>
              <span class="exp-agent-context-legend-item" data-testid="exp-agent-context-legend-free">
                <i style="background: #e5e7eb" />剩余 {{ contextFreePercent }}%
              </span>
            </div>
            <div
              v-if="contextWarning.warning"
              class="context-meter-warning"
              :class="contextWarning.level"
              data-testid="exp-agent-context-warning"
              :data-level="contextWarning.level"
              role="status"
            >{{ contextWarning.text }}</div>
            <span
              v-if="contextCalcText"
              class="exp-agent-context-calc"
              data-testid="exp-agent-context-calc"
              :title="contextCalcText"
            >{{ contextCalcText }}</span>
          </template>
          <template v-else>未配置上下文窗口</template>
        </div>

        <div v-if="infoOpen && trace" class="exp-agent-info" data-testid="exp-agent-info">
          <section v-if="runtimeRows.length" class="exp-agent-info-sec" data-testid="exp-agent-info-runtime">
            <h4 class="exp-agent-info-title">运行环境</h4>
            <dl class="exp-agent-kv">
              <template v-for="row in runtimeRows" :key="row.label">
                <dt>{{ row.label }}</dt>
                <dd>{{ row.value }}</dd>
              </template>
            </dl>
          </section>

          <section v-if="paramRows.length" class="exp-agent-info-sec" data-testid="exp-agent-info-params">
            <h4 class="exp-agent-info-title">运行参数</h4>
            <dl class="exp-agent-kv">
              <template v-for="row in paramRows" :key="row.label">
                <dt>{{ row.label }}</dt>
                <dd>{{ row.value }}</dd>
              </template>
            </dl>
          </section>

          <section v-if="roundRows.length" class="exp-agent-info-sec" data-testid="exp-agent-info-rounds">
            <h4 class="exp-agent-info-title">轮次统计</h4>
            <dl class="exp-agent-kv">
              <template v-for="row in roundRows" :key="row.label">
                <dt>{{ row.label }}</dt>
                <dd>{{ row.value }}</dd>
              </template>
            </dl>
          </section>

          <section v-if="toolUsage.length" class="exp-agent-info-sec" data-testid="exp-agent-info-tool-usage">
            <h4 class="exp-agent-info-title">
              工具调用（{{ toolCallTotal }}）
              <button
                type="button"
                class="exp-agent-tools-toggle"
                data-testid="exp-agent-tool-usage-toggle"
                :aria-expanded="toolUsageOpen"
                @click="toolUsageOpen = !toolUsageOpen"
              >
                {{ toolUsageOpen ? '收起调用明细 ▴' : '查看调用明细 ▾' }}
              </button>
            </h4>
            <small class="exp-agent-tools-preview" data-testid="exp-agent-tool-usage-preview">
              {{ toolUsagePreview }}<span v-if="toolCallTotal > toolCallCount"> · 事件仅保留最近 {{ toolCallCount }} 次调用</span>
            </small>
            <ul v-if="toolUsageOpen" class="exp-agent-tools" data-testid="exp-agent-tool-usage-list">
              <li
                v-for="u in toolUsage"
                :key="u.name"
                class="exp-agent-tool-item"
                data-testid="exp-agent-tool-usage-item"
              >
                <div class="exp-agent-tool-item-head">
                  <code class="exp-agent-tool-name">{{ u.name }}</code>
                  <span class="exp-agent-tool-count">× {{ u.count }}</span>
                  <span v-if="u.failed" class="tag fail">{{ u.failed }} 次失败</span>
                </div>
              </li>
            </ul>
          </section>

          <section v-if="promptSections.length" class="exp-agent-info-sec" data-testid="exp-agent-info-prompt-snapshot">
            <h4 class="exp-agent-info-title">任务书 Prompt 快照</h4>
            <small class="exp-agent-prompt-hint">派发时固化；以下按任务书结构分段标注</small>
            <div
              v-for="sec in promptSections"
              :key="sec.key"
              class="exp-agent-prompt-sec"
              :data-testid="`exp-agent-prompt-sec-${sec.key}`"
            >
              <div class="exp-agent-prompt-sec-head">
                <strong>{{ sec.label }}</strong>
                <button
                  type="button"
                  class="exp-agent-copy"
                  :data-testid="`exp-agent-copy-${sec.key}`"
                  @click="copyPromptSection(sec)"
                >{{ copiedPromptKey === sec.key ? '已复制' : '复制' }}</button>
              </div>
              <small class="exp-agent-prompt-note">{{ sec.note }}</small>
              <pre class="exp-agent-prompt" :data-testid="`exp-agent-prompt-${sec.key}`">{{ sec.text }}</pre>
              <template v-if="sec.key === 'context' && sec.context">
                <dl class="exp-agent-prompt-fields" data-testid="exp-agent-prompt-context-fields">
                  <template v-for="row in contextFieldRows(sec.context)" :key="row.key">
                    <dt>
                      {{ row.label }}
                      <small class="exp-agent-prompt-field-note">{{ row.note }}</small>
                    </dt>
                    <dd>
                      <span>{{ row.summary }}</span>
                      <details v-if="row.full !== row.summary" class="exp-agent-prompt-field-details">
                        <summary>展开原文</summary>
                        <pre class="exp-agent-prompt">{{ row.full }}</pre>
                      </details>
                    </dd>
                  </template>
                </dl>
                <details class="exp-agent-prompt-json" data-testid="exp-agent-prompt-context-json">
                  <summary>查看原始 JSON</summary>
                  <pre class="exp-agent-prompt">{{ sec.text }}</pre>
                </details>
              </template>
            </div>
          </section>

          <section v-if="systemPrompt" class="exp-agent-info-sec" data-testid="exp-agent-info-system-prompt">
            <h4 class="exp-agent-info-title">
              System Prompt
              <small class="exp-agent-prompt-inline-note">本次实验实际使用的 system 规则</small>
              <button type="button" class="exp-agent-copy" data-testid="exp-agent-copy-prompt" @click="copySystemPrompt">
                {{ promptCopied ? '已复制' : '复制' }}
              </button>
            </h4>
            <pre class="exp-agent-prompt" data-testid="exp-agent-system-prompt">{{ systemPrompt }}</pre>
          </section>

          <section v-if="userPrompt" class="exp-agent-info-sec" data-testid="exp-agent-info-user-prompt">
            <h4 class="exp-agent-info-title">首轮 User Prompt</h4>
            <small class="exp-agent-prompt-hint">首轮 user 消息（上下文 + 任务尾部），不等于完整任务书</small>
            <pre class="exp-agent-prompt" data-testid="exp-agent-user-prompt">{{ userPrompt }}</pre>
          </section>

          <section v-if="tools.length" class="exp-agent-info-sec" data-testid="exp-agent-info-tools">
            <h4 class="exp-agent-info-title">
              可用工具（{{ tools.length }}） · 工具清单
              <button
                type="button"
                class="exp-agent-tools-toggle"
                data-testid="exp-agent-tools-toggle"
                :aria-expanded="toolsOpen"
                @click="toolsOpen = !toolsOpen"
              >
                {{ toolsOpen ? '收起工具清单 ▴' : '查看工具清单 ▾' }}
              </button>
            </h4>
            <small v-if="!toolsOpen" class="exp-agent-tools-preview" data-testid="exp-agent-tools-preview">
              {{ toolNames }}
            </small>
            <small v-if="toolsSource === 'current'" class="exp-agent-tools-source" data-testid="exp-agent-tools-source">
              该实验未记录会话工具清单，以下为当前执行者 Agent 可调用的工具
            </small>
            <ToolList
              v-if="toolsOpen"
              :tools="tools"
              :scroll="false"
              show-params
              list-testid="exp-agent-tools-list"
              item-testid="exp-agent-tool-item"
              name-testid="exp-agent-tool-name"
              params-testid="exp-agent-tool-params"
            />
          </section>

          <div v-if="!hasInfoBlocks" class="exp-agent-info-empty" data-testid="exp-agent-info-empty">
            该实验暂无可展示的运行信息
          </div>
        </div>
      </div>

      <div class="exp-agent-body">
        <div v-if="loadError" class="failure-box exp-agent-alert" role="alert" data-testid="exp-agent-load-error">{{ loadError }}</div>
        <div v-if="trace?.error" class="failure-box exp-agent-alert" role="alert" data-testid="exp-agent-trace-error">停止原因：{{ trace.error }}</div>
        <div v-if="exportError" class="failure-box exp-agent-alert" role="alert" data-testid="exp-agent-export-error">{{ exportError }}</div>
        <div v-if="compactHint" class="exp-agent-compact-hint" role="status" data-testid="exp-agent-compact-hint">{{ compactHint }}</div>
        <div v-if="compactError" class="failure-box exp-agent-alert" role="alert" data-testid="exp-agent-compact-error">{{ compactError }}</div>

        <div v-if="timeline.length" class="exp-agent-search chat-search" data-testid="exp-agent-search">
          <div class="chat-search-bar">
            <input
              v-model="searchInput"
              class="chat-search-input"
              type="text"
              data-testid="exp-agent-search-input"
              placeholder="搜索执行记录"
              aria-label="搜索执行记录"
              @keydown.enter.prevent="applySearch(true)"
            />
            <span v-if="searchQuery" class="chat-search-count" data-testid="exp-agent-search-count">{{ searchCountText }}</span>
            <button v-if="searchQuery" type="button" class="small" data-testid="exp-agent-search-prev" :disabled="!searchMatches.length" @click="stepSearch(-1)">↑ 上一条</button>
            <button v-if="searchQuery" type="button" class="small" data-testid="exp-agent-search-next" :disabled="!searchMatches.length" @click="stepSearch(1)">↓ 下一条</button>
            <button v-if="searchInput || searchQuery" type="button" class="small" data-testid="exp-agent-search-clear" @click="clearSearch">清除</button>
          </div>
          <ul v-if="searchQuery && searchMatches.length" class="chat-search-results" data-testid="exp-agent-search-results">
            <li v-for="(m, mi) in searchMatches" :key="m.index" :class="{ active: mi === searchCurrentIndex }">
              <button type="button" class="chat-search-result" :data-testid="'exp-agent-search-result-' + mi" @click="jumpSearch(mi)">
                <span class="chat-search-result-meta">{{ searchKindLabel(timeline[m.index]) }} · 第 {{ m.index + 1 }} 条</span>
                <span class="chat-search-snippet"><template v-for="(part, pi) in splitHighlight(m.snippet, searchQuery)" :key="pi"><mark v-if="part.hit" class="chat-search-mark">{{ part.text }}</mark><template v-else>{{ part.text }}</template></template></span>
              </button>
            </li>
          </ul>
        </div>

        <div v-if="loading && !trace" class="empty">加载执行记录中…</div>
        <div v-else-if="!loadError && !timeline.length" class="empty" data-testid="exp-agent-empty">该实验暂无 Agent 执行记录</div>
        <div v-else-if="timeline.length" ref="threadRef" class="exp-agent-thread" data-testid="exp-agent-thread" @click="copyCodeFromClick">
          <div v-if="timelineHiddenCount" class="chat-load-earlier">
            <button type="button" class="small" data-testid="exp-agent-load-earlier" @click="loadEarlierTimeline">
              加载更早 {{ timelineLoadEarlierStep }} 条
            </button>
          </div>
          <div
            v-for="(item, i) in visibleTimeline"
            :key="item.key"
            class="exp-agent-event"
            :class="{
              'exp-search-hit': searchMatchedIndexes.has(timelineIndex(i)),
              'exp-search-current': searchCurrentMessageIndex === timelineIndex(i),
            }"
            :data-exp-index="timelineIndex(i)"
            data-testid="exp-agent-event"
            :data-type="item.kind"
            :data-sender="eventSender(item)"
          >
            <template v-if="item.kind === 'user'">
              <div class="msg" :class="{ me: !isCoordinatorEvent(item.ev), 'msg-coordinator': isCoordinatorEvent(item.ev) }">
                <div class="who">
                  {{ isCoordinatorEvent(item.ev) ? '◈ 协调者' : '我' }}
                  <template v-if="item.ev.status === 'queued'">
                    <span v-if="isCoordinatorEvent(item.ev)" class="queued-chip coordinator" data-testid="exp-agent-coordinator-queued">协调者消息 · 待送达</span>
                    <span v-else class="queued-chip" data-testid="exp-agent-queued">已插队 · 即将发送</span>
                    <button
                      type="button"
                      class="exp-agent-cancel-queued"
                      data-testid="exp-agent-cancel-queued"
                      :disabled="isCancelling(item.ev.seq)"
                      @click="cancelQueued(item.ev)"
                    >{{ isCancelling(item.ev.seq) ? '撤回中…' : '撤回' }}</button>
                  </template>
                  <template v-else-if="isCoordinatorEvent(item.ev)">
                    <span v-if="['delivered', 'sent'].includes(String(item.ev.status || ''))" class="queued-chip coordinator delivered" data-testid="exp-agent-coordinator-delivered">协调者消息 · 已送达</span>
                    <span v-else-if="item.ev.status === 'acknowledged'" class="queued-chip coordinator acknowledged" data-testid="exp-agent-coordinator-acknowledged">协调者消息 · 已确认</span>
                    <span v-else-if="item.ev.status === 'expired'" class="queued-chip cancelled" data-testid="exp-agent-coordinator-expired">协调者消息 · 已过期</span>
                    <span v-else-if="item.ev.status === 'cancelled'" class="queued-chip cancelled" data-testid="exp-agent-cancelled">协调者消息已撤回</span>
                  </template>
                  <span v-else-if="item.ev.status === 'cancelled'" class="queued-chip cancelled" data-testid="exp-agent-cancelled">已撤回</span>
                  <small v-if="eventClock(item.ev)" class="exp-agent-time" data-testid="exp-agent-event-time">{{ eventClock(item.ev) }}</small>
                </div>
                <div
                  v-if="cancelErrorFor(item.ev.seq)"
                  class="failure-box exp-agent-alert exp-agent-cancel-error"
                  role="alert"
                  data-testid="exp-agent-cancel-error"
                >{{ cancelErrorFor(item.ev.seq) }}</div>
                <div v-if="isEditingUser(item.ev)" class="msg-edit" data-testid="exp-agent-edit-editor">
                  <textarea
                    v-model="editText"
                    class="msg-edit-input"
                    data-testid="exp-agent-edit-input"
                    rows="3"
                    placeholder="修改后保存并重新发送…"
                    :disabled="editSaving"
                    aria-label="编辑消息内容"
                  />
                  <p v-if="editError" class="failure-box msg-edit-error" role="alert" data-testid="exp-agent-edit-error">{{ editError }}</p>
                  <div class="msg-edit-actions">
                    <button
                      type="button"
                      class="small primary"
                      data-testid="exp-agent-edit-save"
                      :disabled="!editText.trim() || editSaving"
                      @click="saveEditUser"
                    >{{ editSaving ? '发送中…' : '保存并重新发送' }}</button>
                    <button
                      type="button"
                      class="small"
                      data-testid="exp-agent-edit-cancel"
                      :disabled="editSaving"
                      @click="cancelEditUser"
                    >取消</button>
                  </div>
                </div>
                <div v-else class="bubble" v-html="renderMd(item.ev.content || '')" />
                <ChatAttachmentChips v-if="item.ev.attachments && item.ev.attachments.length" :attachments="item.ev.attachments" chip-test-id="chat-attachment-chip" />
                <div class="msg-actions">
                  <button
                    v-if="item.ev.content && String(item.ev.content).trim()"
                    type="button"
                    class="msg-action-btn msg-copy-btn"
                    data-testid="exp-agent-copy"
                    aria-label="复制"
                    title="复制"
                    @click="copyMessage(item.key, String(item.ev.content || ''))"
                  >{{ copyLabel(item.key) }}</button>
                  <button
                    type="button"
                    class="msg-action-btn"
                    data-testid="exp-agent-llm-info"
                    aria-label="查看 LLM 请求"
                    title="查看这条消息对应的 LLM 请求"
                    @click="openMessageLlmRequests(item.ev)"
                  >ℹ</button>
                  <button
                    v-if="canEditUser(item.ev)"
                    type="button"
                    class="msg-action-btn msg-edit-btn"
                    data-testid="exp-agent-edit"
                    aria-label="编辑并重新发送"
                    title="编辑这条消息并重新发送"
                    @click="startEditUser(item.ev)"
                  >✎</button>
                </div>
              </div>
            </template>

            <template v-else-if="item.kind === 'assistant'">
              <div class="msg">
                <div class="who">
                  ◉ 执行者 Agent
                  <small
                    v-if="isInterruptedAssistant(item.ev)"
                    class="exp-agent-interrupted"
                    data-testid="exp-agent-assistant-interrupted"
                  >已中止（插队）</small>
                  <small v-if="eventClock(item.ev)" class="exp-agent-time" data-testid="exp-agent-event-time">{{ eventClock(item.ev) }}</small>
                </div>
                <MessageBubble :html="renderMd(item.ev.content || '')" />
                <div class="msg-actions">
                  <button
                    v-if="item.ev.content && String(item.ev.content).trim()"
                    type="button"
                    class="msg-action-btn msg-copy-btn"
                    data-testid="exp-agent-copy"
                    aria-label="复制"
                    title="复制"
                    @click="copyMessage(item.key, String(item.ev.content || ''))"
                  >{{ copyLabel(item.key) }}</button>
                  <button
                    type="button"
                    class="msg-action-btn"
                    data-testid="exp-agent-llm-info"
                    aria-label="查看 LLM 请求"
                    title="查看这条消息对应的 LLM 请求"
                    @click="openMessageLlmRequests(item.ev)"
                  >ℹ</button>
                </div>
              </div>
            </template>

            <template v-else-if="item.kind === 'reasoning'">
              <div class="exp-agent-reasoning" data-testid="exp-agent-reasoning">
                <ReasoningBlock :text="item.ev.content || ''" :time="eventTs(item.ev)" />
                <small v-if="eventClock(item.ev)" class="exp-agent-time" data-testid="exp-agent-event-time">{{ eventClock(item.ev) }}</small>
              </div>
            </template>

            <template v-else-if="item.kind === 'tool'">
              <div class="exp-agent-tool" :class="{ warn: toolFailed(item) }" data-testid="exp-agent-tool">
                <div class="exp-agent-tool-head">
                  <span class="tool-ico">⚙</span>
                  <b>{{ toolLabel(item.name) }}</b>
                  <code v-if="toolSummary(item.name, item.args)" class="exp-agent-tool-arg">{{ toolSummary(item.name, item.args) }}</code>
                  <span v-if="!item.result" class="tag run">执行中…</span>
                  <span v-else-if="toolFailed(item)" class="tag fail">失败</span>
                  <span v-else class="tag best">成功</span>
                  <small v-if="eventClock(item)" class="exp-agent-time" data-testid="exp-agent-event-time">{{ eventClock(item) }}</small>
                  <small v-if="toolDurationText(item)" class="exp-agent-time" data-testid="exp-agent-tool-duration">
                    耗时 {{ toolDurationText(item) }}
                  </small>
                </div>
                <details
                  v-if="item.result"
                  class="exp-agent-tool-details"
                  :open="toolFailed(item)"
                  data-testid="exp-agent-tool-output"
                >
                  <summary>输出{{ outputSizeText(item.result) }}</summary>
                  <pre class="exp-agent-tool-pre">{{ toolOutput(item.result) || '（无输出）' }}</pre>
                </details>
              </div>
            </template>

            <template v-else-if="item.kind === 'compaction'">
              <div class="exp-agent-compaction" data-testid="exp-agent-compaction">
                <small v-if="eventClock(item.ev)" class="exp-agent-time" data-testid="exp-agent-event-time">{{ eventClock(item.ev) }}</small>
                <span>✂ 上下文已自动压缩：{{ item.ev.content || '较早过程已压缩为摘要' }}</span>
                <small v-if="compactionDetail(item.ev)">{{ compactionDetail(item.ev) }}</small>
                <details
                  v-if="compactionSummary(item.ev)"
                  class="exp-agent-compaction-details"
                  data-testid="exp-agent-compaction-summary-details"
                >
                  <summary>查看压缩摘要</summary>
                  <pre class="exp-agent-compaction-pre" data-testid="exp-agent-compaction-summary">{{ compactionSummary(item.ev) }}</pre>
                </details>
              </div>
            </template>

            <template v-else-if="item.kind === 'error'">
              <div class="exp-agent-line">
                <small v-if="eventClock(item.ev)" class="exp-agent-time" data-testid="exp-agent-event-time">{{ eventClock(item.ev) }}</small>
                <div class="failure-box exp-agent-alert" role="alert" data-testid="exp-agent-error">{{ item.ev.content || '执行失败' }}</div>
                <div v-if="hasSeq(item.ev)" class="msg-actions exp-agent-line-actions">
                  <button
                    type="button"
                    class="msg-action-btn"
                    data-testid="exp-agent-llm-info"
                    aria-label="查看 LLM 请求"
                    title="查看这条消息对应的 LLM 请求"
                    @click="openMessageLlmRequests(item.ev)"
                  >ℹ</button>
                </div>
              </div>
            </template>

            <template v-else-if="item.kind === 'status'">
              <div class="exp-agent-line">
                <small v-if="eventClock(item.ev)" class="exp-agent-time" data-testid="exp-agent-event-time">{{ eventClock(item.ev) }}</small>
                <div
                  v-if="isSteeredStatus(item.ev)"
                  class="exp-agent-status-line exp-agent-steered-line"
                  data-testid="exp-agent-steered"
                >已中断当前生成（插队）</div>
                <div v-else class="exp-agent-status-line" data-testid="exp-agent-status-event">{{ item.ev.content }}</div>
              </div>
            </template>
          </div>
        </div>
        <div v-if="agentRunning" class="turn-stream exp-agent-running" data-testid="exp-agent-running">
          <div class="who">
            ◉ 执行者 Agent · 运行中…
            <button
              type="button"
              class="msg-action-btn streaming-llm-info"
              data-testid="exp-agent-running-llm-info"
              aria-label="查看本次请求的 LLM 请求"
              title="查看本次请求的 LLM 请求"
              @click="openLatestLlmRequests"
            >ℹ 查看本次请求</button>
          </div>
        </div>
      </div>

      <div class="exp-agent-composer">
        <small class="exp-agent-hint" :class="{ off: !canSend }" data-testid="exp-agent-send-hint">{{ sendHint }}</small>
        <ChatInputOverlays
          :mention-open="expMentionOpen"
          :mention-items="expMentionItems"
          :mention-index="expMentionIndex"
          :command-open="expCommandOpen"
          :command-items="expCommandItems"
          :command-index="expCommandIndex"
          :help-open="expHelpOpen"
          :help-commands="expHelpCommands"
          @select-mention="selectExpMention"
          @hover-mention="setExpMentionIndex"
          @select-command="selectExpCommand"
          @hover-command="setExpCommandIndex"
          @close-help="closeExpHelp"
        />
        <div
          class="composer-attach-zone"
          :class="{ dragging: attachDragging }"
          data-testid="exp-agent-attach-dropzone"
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
          <small v-if="attachUploading" class="attach-uploading" data-testid="exp-agent-attachment-uploading">附件上传中…</small>
        </div>
        <div class="exp-agent-input-row">
          <label
            class="attach-btn exp-agent-attach-btn"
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
              data-testid="exp-agent-attach-input"
              :accept="attachAccept"
              :disabled="!canSend"
              @change="onAttachFileChange"
            />
          </label>
          <textarea
            ref="inputRef"
            v-model="inputText"
            data-testid="exp-agent-input"
            rows="2"
            :disabled="!canSend"
            :placeholder="inputPlaceholder"
            @keydown="onInputKeydown"
            @paste="onExpPaste"
          />
        </div>
        <div class="between exp-agent-composer-actions">
          <small class="muted">Enter 发送 / Shift+Enter 换行</small>
          <div class="exp-agent-action-row">
            <button
              v-if="agentRunning"
              type="button"
              class="danger"
              data-testid="btn-stop-exp-agent"
              aria-label="停止执行者 Agent"
              :disabled="stoppingAgent"
              @click="stopAgent"
            >
              {{ stoppingAgent ? '停止中…' : '停止' }}
            </button>
            <button
              class="primary"
              data-testid="exp-agent-send"
              :disabled="!canSend || sending || (!inputText.trim() && !pendingAttachmentIds.length) || attachUploading"
              @click="send"
            >
              {{ sending ? (agentRunning ? '插队中…' : '发送中…') : '发送' }}
            </button>
          </div>
        </div>
        <p v-if="sendError" class="exp-agent-send-error" role="alert" data-testid="exp-agent-send-error">{{ sendError }}</p>
      </div>
    </div>

    <LlmRequestDialog
      v-model:modelValue="llmDialogVisible"
      :title="llmDialogTitle"
      :loading="llmDialogLoading"
      :error="llmDialogError"
      :requests="llmDialogRequests"
      :live="llmDialogLive"
      :empty-text="llmDialogEmptyText"
    />
  </el-dialog>
  <ExperimentProgressModal
    v-model="progressOpen"
    :experiment-id="props.experimentId"
    :serial="props.serial ?? null"
  />
</template>

<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, ref, toRaw, watch } from 'vue'
import {
  api,
  cancelExperimentAgentMessage,
  exportExperimentAgent,
  getExperimentAgentLlmRequests,
  requestExperimentAgentCompact,
  steerExperimentAgentMessage,
  stopExperimentAgent,
} from '../api/client'
import type {
  ChatAttachment,
  ExperimentAgentContext,
  ExperimentAgentEvent,
  ExperimentAgentMessageResult,
  ExperimentAgentPromptSection,
  ExperimentAgentTool,
  ExperimentAgentTrace,
} from '../api/types'
import { errText, fmtDateTime } from '../utils/format'
import { toolLabel as sharedToolLabel } from '../utils/toolLabels'
import { resolveContextWarning } from '../utils/contextWarning'
import { splitHighlight } from '../utils/chatSearch'
import { useChatSearch } from '../utils/useChatSearch'
import { useMessageWindow } from '../utils/useMessageWindow'
import { useChatInput, type ChatCommand } from '../utils/useChatInput'
import { CHAT_ATTACHMENT_ACCEPT, useChatAttachments } from '../utils/useChatAttachments'
import ChatAttachmentChips from './ChatAttachmentChips.vue'
import ChatInputOverlays from './ChatInputOverlays.vue'
import { downloadTextFile } from '../utils/download'
import { copyCodeFromClick } from '../utils/clipboard'
import { renderMarkdown } from '../utils/markdown'
import { useMessageCopy } from '../utils/useMessageCopy'
import { useLatestRequest } from '../utils/useLatestRequest'
import { usePolling } from '../utils/usePolling'
import ToolList from './ToolList.vue'
import ReasoningBlock from './ReasoningBlock.vue'
import LlmRequestDialog from './LlmRequestDialog.vue'
import { useLlmRequestDialog } from '../composables/useLlmRequestDialog'
import MessageBubble from './MessageBubble.vue'
import ExperimentProgressModal from './ExperimentProgressModal.vue'

const props = defineProps<{
  modelValue: boolean
  experimentId: number | null
  serial?: number | null
}>()

const emit = defineEmits<{ (e: 'update:modelValue', v: boolean): void }>()
const progressOpen = ref(false)

const visible = computed({
  get: () => props.modelValue,
  set: (v: boolean) => emit('update:modelValue', v),
})

const POLL_MS = 1000
const { copyMessage, copyLabel } = useMessageCopy()

const trace = ref<ExperimentAgentTrace | null>(null)
const loading = ref(false)
const loadError = ref('')
const sendError = ref('')
const inputText = ref('')
const sending = ref(false)
const threadRef = ref<HTMLElement | null>(null)
const infoOpen = ref(false)
// 工具清单默认收起：标题只显示数量，按钮展开后才列出全部工具
const toolsOpen = ref(false)
const promptCopied = ref(false)
const copiedPromptKey = ref('')
/** 导出 Markdown 状态：导出中禁用按钮防重复点击，失败显示错误条且不影响时间线 */
const exporting = ref(false)
const exportError = ref('')
/** 手动压缩上下文：请求中禁用按钮防重复点击，成功显示提示，失败显示错误条 */
const compacting = ref(false)
const compactError = ref('')
const compactHint = ref('')
/** 撤回排队消息：按事件 seq 记录进行中状态与错误信息 */
const cancelling = ref<Record<number, boolean>>({})
const cancelErrors = ref<Record<number, string>>({})
/** 最后一条用户消息的原地编辑与重新发送 */
const editingSeq = ref<number | null>(null)
const editText = ref('')
const editError = ref('')
const editSaving = ref(false)

let copyTimer: number | undefined
let sectionCopyTimer: number | undefined
/** agent-trace 加载（含轮询）的请求序号：切换实验 / 卸载后丢弃过期响应 */
const traceReq = useLatestRequest<ExperimentAgentTrace>()
let sendSeq = 0
/** 重置/切换实验时递增，用于忽略过期的撤回结果 */
let cancelEpoch = 0
/** 重置/切换实验时递增，用于忽略过期的手动压缩结果 */
let compactEpoch = 0
/** 重置/切换实验时递增，用于忽略过期的编辑重发结果 */
let editEpoch = 0

const title = computed(() =>
  props.serial !== null && props.serial !== undefined ? `执行者 Agent · EXP-${props.serial}` : '执行者 Agent',
)

/* ---------- 状态 / 上下文 ---------- */

const superviseRunning = computed(() => {
  const t = trace.value
  return !!t && t.status === 'running' && (t.runtime as any)?.phase === 'supervise'
})
const superviseWaiting = computed(() => !!(trace.value?.runtime as any)?.supervise_wait)

const statusLabel = computed(() => {
  const s = trace.value?.status || 'none'
  if (s === 'running') return superviseRunning.value ? '执行者监督中' : '运行中'
  if (s === 'done') return '已完成'
  if (s === 'error') return '失败'
  if (s === 'none') return '无记录'
  return s
})

const statusTagClass = computed(() => {
  const s = trace.value?.status || 'none'
  if (s === 'running') return 'tag run'
  if (s === 'done') return 'tag best'
  if (s === 'error') return 'tag fail'
  return 'tag gray'
})

/** Agent 是否在运行（trace.active 或 status=running）：驱动运行中提示、编辑按钮显隐与 LLM 弹窗实时轮询 */
const agentRunning = computed(() => {
  const t = trace.value
  return !!t && (!!t.active || t.status === 'running')
})

const context = computed<ExperimentAgentContext | null>(() => trace.value?.context || null)
const contextTotal = computed(() => Math.max(0, Number(context.value?.total) || 0))
const contextUsed = computed(() => Math.max(0, Number(context.value?.used) || 0))
// 最近一轮思考的 token（输出侧，不计入 used / 百分比）
const thinkingTokens = computed(() => {
  const n = Number(context.value?.thinking_tokens)
  return Number.isFinite(n) && n > 0 ? Math.round(n) : 0
})

// 计算方式说明：窗口 − 协议开销 − 输出预留 = 输入预算；后端未给出 calc 时隐藏
const contextCalcText = computed(() => {
  const raw = context.value?.calc
  if (!raw || typeof raw !== 'object') return ''
  const window = Number(raw.window)
  const budget = Number(raw.input_budget)
  if (!Number.isFinite(window) || window <= 0) return ''
  if (!Number.isFinite(budget) || budget <= 0) return ''
  return `窗口 ${window} − 协议 ${Number(raw.protocol) || 0} − 输出预留 max(${Number(raw.max_output) || 0}, ${Number(raw.thinking) || 0}) = 输入预算 ${budget}；压缩触发 = 输入预算 × ${Number(raw.compact_ratio) || 0}`
})

const contextPercent = computed(() => {
  const c = context.value
  if (!c || contextTotal.value <= 0) return 0
  const p = Number(c.percent)
  if (Number.isFinite(p)) return p
  return Math.round((contextUsed.value / contextTotal.value) * 1000) / 10
})

const contextPercentText = computed(() => {
  const p = contextPercent.value
  return Number.isInteger(p) ? String(p) : String(Math.round(p * 10) / 10)
})

const compactTrigger = computed(() => {
  const c = context.value
  if (!c) return 0
  const t = Number(c.compact_trigger)
  if (Number.isFinite(t) && t > 0) return t
  const ratio = Number(c.compact_ratio)
  if (contextTotal.value > 0 && Number.isFinite(ratio) && ratio > 0) return Math.round(contextTotal.value * ratio)
  return 0
})

const compactions = computed(() => Math.max(0, Number(context.value?.compactions) || 0))
const contextBarWidth = computed(() => Math.min(100, Math.max(0, contextPercent.value)))
/** 上下文分段颜色：与 ContextMeter（草稿 / 协调者 / 模型训练专家）保持同一套配色 */
const CONTEXT_PART_COLORS: Record<string, string> = {
  system: '#6c5ce7',
  tools: '#f59e0b',
  context: '#10b981',
  summary: '#e17055',
  messages: '#0984e3',
}
const contextParts = computed<any[]>(() => {
  const rawParts = Array.isArray((context.value as any)?.parts) ? (context.value as any).parts : []
  const denom = Math.max(contextTotal.value, contextUsed.value)
  return rawParts.map((p: any) => {
    const key = String(p?.key ?? '')
    const label = String(p?.label ?? key)
    const tokens = Math.max(0, Number(p?.tokens || 0))
    const pct = Number(p?.percent)
    const percent = Number.isFinite(pct)
      ? pct
      : contextTotal.value > 0
        ? Math.round((tokens / contextTotal.value) * 1000) / 10
        : 0
    const width = denom > 0 ? Math.min(100, Math.max(0, (tokens / denom) * 100)) : 0
    return {
      key,
      label,
      tokens,
      percent,
      color: CONTEXT_PART_COLORS[key] || '#94a3b8',
      width: Math.round(width * 1000) / 1000,
      title: `${label}: ${tokens} tokens (${percent}%)`,
    }
  })
})
const contextFreeWidth = computed(() => {
  if (!contextParts.value.length || contextTotal.value <= 0) return 0
  if (contextUsed.value >= contextTotal.value) return 0
  return Math.round(((contextTotal.value - contextUsed.value) / contextTotal.value) * 100000) / 1000
})
const contextFreePercent = computed(() => {
  if (contextTotal.value <= 0) return 0
  return Math.round(Math.max(0, 100 - contextPercent.value) * 10) / 10
})
const contextFreeTitle = computed(() => {
  if (contextTotal.value <= 0) return '未配置上下文窗口'
  return `剩余: ${Math.max(0, contextTotal.value - contextUsed.value)} tokens (${contextFreePercent.value}%)`
})
const contextOver = computed(() => compactTrigger.value > 0 && contextUsed.value >= compactTrigger.value)
const contextAria = computed(() => `上下文已用 ${contextUsed.value}/${contextTotal.value} tokens（${contextPercentText.value}%）`)

// 上下文预警：trace.context 不包含 configured，这里按 total 推导；后端 warning 字段优先，旧响应按 percent 推断
const contextWarning = computed(() => {
  const c = context.value
  if (contextTotal.value <= 0) return resolveContextWarning({ configured: false })
  return resolveContextWarning({
    configured: true,
    percent: contextPercent.value,
    compact_ratio: c?.compact_ratio,
    warning: (c as any)?.warning,
    warning_level: (c as any)?.warning_level,
    warning_threshold: (c as any)?.warning_threshold,
  })
})
const contextWarningClass = computed(() =>
  contextTotal.value > 0 && contextWarning.value.warning ? `context-meter-${contextWarning.value.level}` : '',
)

/* ---------- 时间 / 格式化（无时区后缀按 UTC 解析，展示为本地时区） ---------- */

const ISO_NO_TZ_RE = /^\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?$/
const ISO_TZ_RE = /^\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?(?:Z|[+-]\d{2}:?\d{2})$/i

function parseTs(ts?: string | null): Date | null {
  if (typeof ts !== 'string') return null
  const text = ts.trim()
  if (!text) return null
  if (ISO_NO_TZ_RE.test(text)) {
    // 后端 DTO 已统一输出东八区时间（无时区后缀）：按字面量解析，展示时不再二次换算
    const m = text.match(/^(\d{4})-(\d{2})-(\d{2})[ T](\d{2}):(\d{2}):(\d{2})(?:\.(\d+))?/)
    if (!m) return null
    const ms = m[7] ? Number(`0.${m[7]}`) * 1000 : 0
    const d = new Date(
      Number(m[1]), Number(m[2]) - 1, Number(m[3]),
      Number(m[4]), Number(m[5]), Number(m[6]), ms,
    )
    return Number.isNaN(d.getTime()) ? null : d
  }
  const d = new Date(ISO_TZ_RE.test(text) ? text.replace(' ', 'T') : text)
  return Number.isNaN(d.getTime()) ? null : d
}

function pad2(n: number): string {
  return n < 10 ? `0${n}` : String(n)
}

/** 本地时区 HH:mm:ss */
function formatClock(ts?: string | null): string {
  const d = parseTs(ts)
  if (!d) return ''
  return `${pad2(d.getHours())}:${pad2(d.getMinutes())}:${pad2(d.getSeconds())}`
}

/** 本地时区 yyyy-MM-dd HH:mm:ss */
function formatDateTime(ts?: string | null): string {
  const d = parseTs(ts)
  if (!d) return ''
  return `${d.getFullYear()}-${pad2(d.getMonth() + 1)}-${pad2(d.getDate())} ${pad2(d.getHours())}:${pad2(d.getMinutes())}:${pad2(d.getSeconds())}`
}

/** 事件原始时间戳：有 ts 且可解析时用它；缺失 ts 时回退到本次执行开始时间；非法 ts 不展示 */
function eventTs(ev?: { ts?: string } | null): string | null {
  const raw = ev?.ts
  if (raw) return parseTs(raw) ? raw : null
  const fallback = trace.value?.started_at
  return fallback && parseTs(fallback) ? fallback : null
}

function eventClock(ev?: { ts?: string } | null): string {
  const raw = eventTs(ev)
  return raw ? fmtDateTime(raw) : ''
}

/** 毫秒 → 易读耗时；无效或负数返回空串 */
function formatDuration(ms: number): string {
  if (!Number.isFinite(ms) || ms < 0) return ''
  if (ms < 1000) return `${Math.round(ms)} ms`
  if (ms < 60000) {
    const sec = Math.round(ms / 100) / 10
    return `${Number.isInteger(sec) ? sec : sec.toFixed(1)} 秒`
  }
  const totalSec = Math.round(ms / 1000)
  const m = Math.floor(totalSec / 60)
  const sec = totalSec % 60
  if (m < 60) return sec ? `${m} 分 ${sec} 秒` : `${m} 分`
  const h = Math.floor(m / 60)
  const rm = m % 60
  return rm ? `${h} 小时 ${rm} 分` : `${h} 小时`
}

function toolDurationMs(item: { ts?: string; result?: ExperimentAgentEvent }): number | null {
  const metaMs = item.result?.meta?.duration_ms
  if (metaMs !== null && metaMs !== undefined && metaMs !== '') {
    const n = Number(metaMs)
    if (Number.isFinite(n) && n >= 0) return n
  }
  const callAt = parseTs(item.ts)
  const resultAt = parseTs(item.result?.ts)
  if (callAt && resultAt) {
    const diff = resultAt.getTime() - callAt.getTime()
    if (diff >= 0) return diff
  }
  return null
}

function toolDurationText(item: { ts?: string; result?: ExperimentAgentEvent }): string {
  const ms = toolDurationMs(item)
  return ms === null ? '' : formatDuration(ms)
}

function prettyJson(value: any): string {
  try {
    return JSON.stringify(value, null, 2)
  } catch {
    return ''
  }
}

/* ---------- 运行信息面板 ---------- */

const startedText = computed(() => formatDateTime(trace.value?.started_at))
const finishedText = computed(() => formatDateTime(trace.value?.finished_at))

const systemPrompt = computed(() => {
  const v = trace.value?.system_prompt
  return typeof v === 'string' && v.trim() ? v : ''
})

const userPrompt = computed(() => {
  const v = trace.value?.user_prompt
  return typeof v === 'string' && v.trim() ? v : ''
})

/** 任务书分段：优先后端分段；旧后端只给原文时回退为一段 raw；都为空则不展示 */
const promptSections = computed<ExperimentAgentPromptSection[]>(() => {
  const list = trace.value?.prompt_sections
  if (Array.isArray(list) && list.length) {
    return list
      .filter((sec: any) => sec && typeof sec === 'object' && typeof sec.text === 'string')
      .map((sec: any) => ({
        key: String(sec.key || ''),
        label: String(sec.label || ''),
        note: typeof sec.note === 'string' ? sec.note : '',
        text: sec.text,
        context: sec.context && typeof sec.context === 'object' ? sec.context : undefined,
      }))
  }
  const snapshot = typeof trace.value?.prompt_snapshot === 'string' ? trace.value.prompt_snapshot : ''
  if (snapshot.trim()) {
    return [{ key: 'raw', label: '任务书原文', note: '未能按任务书结构分段，以下为原始内容', text: snapshot }]
  }
  return []
})

/** 任务书上下文 key 的中文说明：后端只保证 context 是 dict，逐项含义由前端维护 */
const CONTEXT_FIELD_NOTES: Record<string, string> = {
  项目: '研究项目名称',
  目标: '本次研究目标名称',
  指标: '目标指标与判定阈值',
  指标名称: '参与评估的指标名称',
  指标定义: '指标口径与计算方式',
  项目类型: '项目任务类型（视觉 / 声学 / 文本等）',
  目标条件: '目标必须同时满足的条件',
  测试集类型: '测试集及其评估类型',
  人工指导: '研究者补充的人工指导',
  报告快照: '派发时的项目与目标报告配置快照',
  实验: '实验序号',
  执行者: '分配的执行槽位（并发位）',
  方向: '本次实验尝试的改动方向',
  设备: '本次实验使用的设备',
  训练配方: '训练配置（数据、超参与采样权重等）',
  测试集: '用于评估的测试集列表',
  来源: '继承的基线 / 父实验序号',
  继承: '复用 Recipe 还是同时加载 Checkpoint',
  经验: '最近一次实验留下的经验',
  最近动态: '目标最近一条动态',
  全部历史实验总结: '派发前汇总的全部历史实验结论（截断注入）',
  优化策略: '协调者给出的优化策略提示',
  实验工作目录: '本次实验的工作目录路径',
  'Agent 规划': '协调者下发的实验规划（方向 / 改动 / 假设）',
  任务类型: '本实验的任务类型',
  训练工程目录: '训练工程目录（只读参考）',
  工作目录初始内容: '工作目录初始化时复制的文件清单',
  测试环境: '测试集评估使用的远端环境',
  title: '方向标题',
  change: '方向的唯一实验改动',
  hypothesis: '可检验假设',
  rationale: '选择该方向的理由',
  risk: '风险与回退方式',
  标题: '方向标题',
  改动: '方向的唯一实验改动',
  假设: '可检验假设',
  理由: '选择该方向的理由',
  风险: '风险与回退方式',
}
const UNKNOWN_FIELD_NOTE = '任务书上下文中的其他冻结字段'
const FIELD_SUMMARY_LIMIT = 240

function fieldValueText(value: any): string {
  if (value === null || value === undefined) return ''
  if (typeof value === 'string') return value
  return prettyJson(value) || String(value)
}

/** 字段值摘要：压缩空白并按字数截断，完整原文放在 details 中 */
function summarizeFieldValue(value: any): string {
  const text = fieldValueText(value).replace(/\s+/g, ' ').trim()
  if (!text) return '（空）'
  return text.length > FIELD_SUMMARY_LIMIT ? `${text.slice(0, FIELD_SUMMARY_LIMIT)}…` : text
}

/** 已知 key 按固定顺序在前，未知 key 用兜底说明追加在后，保证不隐藏任何字段 */
function contextFieldRows(ctx: Record<string, any> | undefined) {
  if (!ctx) return []
  const rows: { key: string; label: string; note: string; summary: string; full: string }[] = []
  const seen = new Set<string>()
  const push = (key: string) => {
    if (seen.has(key) || !(key in ctx)) return
    seen.add(key)
    const full = fieldValueText(ctx[key]).trim() || '（空）'
    rows.push({
      key,
      label: key,
      note: CONTEXT_FIELD_NOTES[key] || UNKNOWN_FIELD_NOTE,
      summary: summarizeFieldValue(ctx[key]),
      full,
    })
  }
  for (const key of Object.keys(CONTEXT_FIELD_NOTES)) push(key)
  for (const key of Object.keys(ctx)) push(key)
  return rows
}

const tools = computed<ExperimentAgentTool[]>(() => {
  const list = trace.value?.tools
  if (!Array.isArray(list)) return []
  return list
    .filter((t: any) => t && typeof t === 'object' && typeof t.name === 'string' && t.name.trim())
    .map((t: any) => ({
      name: String(t.name),
      description: typeof t.description === 'string' ? t.description : '',
      parameters: t.parameters && typeof t.parameters === 'object' ? (t.parameters as Record<string, any>) : undefined,
    }))
})

const toolNames = computed(() => tools.value.map((tool) => tool.name).filter(Boolean).join(' · '))

/** 工具清单来源：session（该会话记录）/ current（回退到当前可用工具） */
const toolsSource = computed(() => String(trace.value?.tools_source || ''))

function numText(value: any): string {
  if (value === null || value === undefined || value === '') return ''
  const n = Number(value)
  return Number.isFinite(n) ? String(n) : ''
}

/** 总耗时：优先 runtime.duration_ms，其次开始/结束时间差 */
const traceDurationMs = computed<number | null>(() => {
  const runtime = trace.value?.runtime
  const raw = runtime?.duration_ms
  if (raw !== null && raw !== undefined) {
    const n = Number(raw)
    if (Number.isFinite(n) && n >= 0) return n
  }
  const start = parseTs(trace.value?.started_at)
  const end = parseTs(trace.value?.finished_at)
  if (start && end) {
    const diff = end.getTime() - start.getTime()
    if (diff >= 0) return diff
  }
  return null
})

const runtimeRows = computed<{ label: string; value: string }[]>(() => {
  const rows: { label: string; value: string }[] = []
  const t = trace.value
  const runtime = t?.runtime || {}
  const mode = typeof runtime.mode === 'string' ? runtime.mode.trim() : ''
  if (mode) {
    rows.push({
      label: '运行环境',
      value: mode === 'remote' ? '远端' : mode === 'unbound' ? '未绑定运行环境' : mode === 'local' ? '本地' : mode,
    })
  }
  if (runtime.env) rows.push({ label: '环境', value: String(runtime.env) })
  if (runtime.workspace) rows.push({ label: '工作区', value: String(runtime.workspace) })
  if (runtime.source) rows.push({ label: '来源', value: String(runtime.source) })
  if (runtime.test_env) rows.push({ label: '测试环境', value: String(runtime.test_env) })
  if (t?.model) rows.push({ label: '模型', value: String(t.model) })
  if (startedText.value) rows.push({ label: '开始时间', value: startedText.value })
  if (finishedText.value) rows.push({ label: '结束时间', value: finishedText.value })
  const duration = traceDurationMs.value
  if (duration !== null) rows.push({ label: '总耗时', value: formatDuration(duration) })
  return rows
})

const paramRows = computed<{ label: string; value: string }[]>(() => {
  const rows: { label: string; value: string }[] = []
  const p = trace.value?.params || {}
  const add = (label: string, value: any) => {
    const text = numText(value)
    if (text) rows.push({ label, value: text })
  }
  add('temperature', p.temperature)
  add('max_output_tokens', p.max_output_tokens)
  add('max_tool_rounds', p.max_tool_rounds)
  add('context_tokens', p.context_tokens)
  add('compact_ratio', p.compact_ratio)
  return rows
})

const toolCallCount = computed(() => (trace.value?.events || []).filter((ev) => ev.type === 'tool_call').length)

const roundRows = computed<{ label: string; value: string }[]>(() => {
  const rows: { label: string; value: string }[] = []
  const runtime = trace.value?.runtime
  const rounds = numText(runtime?.rounds)
  if (rounds) rows.push({ label: 'rounds', value: rounds })
  const toolCalls = numText(runtime?.tool_calls)
  if (toolCalls) rows.push({ label: 'tool_calls', value: toolCalls })
  else if (toolCallCount.value > 0) rows.push({ label: 'tool_calls', value: String(toolCallCount.value) })
  return rows
})

const toolUsageOpen = ref(false)

const toolCallTotal = computed(() => {
  const n = Number(trace.value?.runtime?.tool_calls)
  return Number.isFinite(n) && n > 0 ? n : toolCallCount.value
})

const toolUsage = computed(() => {
  const events = trace.value?.events || []
  const okByCall = new Map<string, boolean>()
  for (const ev of events) {
    if (ev.type === 'tool_result' && ev.call_id) okByCall.set(ev.call_id, ev.ok !== false)
  }
  const map = new Map<string, { name: string; count: number; failed: number }>()
  for (const ev of events) {
    if (ev.type !== 'tool_call') continue
    const name = String(ev.name || '').trim() || '未命名工具'
    const row = map.get(name) || { name, count: 0, failed: 0 }
    row.count += 1
    if (ev.call_id && okByCall.get(ev.call_id) === false) row.failed += 1
    map.set(name, row)
  }
  return [...map.values()].sort((a, b) => b.count - a.count || a.name.localeCompare(b.name))
})

const toolUsagePreview = computed(() => {
  const list = toolUsage.value
  if (!list.length) return ''
  const head = list.slice(0, 5).map((u) => `${u.name} × ${u.count}`)
  return head.join(' · ') + (list.length > 5 ? ` · 等 ${list.length} 种` : '')
})

const hasInfoBlocks = computed(
  () =>
    promptSections.value.length > 0 ||
    runtimeRows.value.length > 0 ||
    paramRows.value.length > 0 ||
    roundRows.value.length > 0 ||
    toolUsage.value.length > 0 ||
    !!systemPrompt.value ||
    !!userPrompt.value ||
    tools.value.length > 0,
)

function legacyCopy(text: string): boolean {
  try {
    const ta = document.createElement('textarea')
    ta.value = text
    ta.setAttribute('readonly', '')
    ta.style.position = 'fixed'
    ta.style.opacity = '0'
    document.body.appendChild(ta)
    ta.select()
    const ok = typeof document.execCommand === 'function' ? document.execCommand('copy') : false
    document.body.removeChild(ta)
    return ok
  } catch {
    return false
  }
}

async function copySystemPrompt() {
  const text = systemPrompt.value
  if (!text) return
  try {
    if (navigator.clipboard && typeof navigator.clipboard.writeText === 'function') {
      await navigator.clipboard.writeText(text)
    } else if (!legacyCopy(text)) {
      return
    }
    promptCopied.value = true
    if (copyTimer !== undefined) window.clearTimeout(copyTimer)
    copyTimer = window.setTimeout(() => {
      promptCopied.value = false
      copyTimer = undefined
    }, 1600)
  } catch {
    /* 复制失败时保留 prompt 原文，用户可手动选择复制 */
  }
}

/** 复制单个任务书分段：与 System Prompt 复制共用降级方案，清空定时器互不影响 */
async function copyPromptSection(sec: ExperimentAgentPromptSection) {
  const text = sec.text
  if (!text) return
  try {
    if (navigator.clipboard && typeof navigator.clipboard.writeText === 'function') {
      await navigator.clipboard.writeText(text)
    } else if (!legacyCopy(text)) {
      return
    }
    copiedPromptKey.value = sec.key
    if (sectionCopyTimer !== undefined) window.clearTimeout(sectionCopyTimer)
    sectionCopyTimer = window.setTimeout(() => {
      copiedPromptKey.value = ''
      sectionCopyTimer = undefined
    }, 1600)
  } catch {
    /* 复制失败时保留原文，用户可手动选择复制 */
  }
}

/* ---------- 导出 Markdown ---------- */

const exportTitle = computed(() => (exporting.value ? '正在导出执行者 Agent 记录…' : '导出执行者 Agent 记录为 Markdown'))

/** 导出执行者 Agent 执行记录为 Markdown：下载文件并提示，不修改时间线/输入/运行信息状态 */
async function exportAgent() {
  const id = props.experimentId
  if (!id || exporting.value) return
  exporting.value = true
  exportError.value = ''
  try {
    const res = await exportExperimentAgent(id)
    if (props.experimentId !== id) return
    if (!res || typeof res.content !== 'string') throw new Error('导出结果为空')
    downloadTextFile(res.filename || `experiment-${id}-agent-export.md`, res.content)
    const { ElMessage } = await import('element-plus/es/components/message/index')
    ElMessage.success('已导出对话')
  } catch (e) {
    if (props.experimentId === id) exportError.value = errText(e)
  } finally {
    exporting.value = false
  }
}

/* ---------- 手动压缩上下文 ---------- */

const canCompact = computed(() => !!trace.value && !!trace.value.active)
const compactTitle = computed(() => (compacting.value ? '正在请求压缩上下文…' : '请求在下一次模型请求前压缩上下文'))

function compactErrText(e: any): string {
  const detail = e && typeof e === 'object' ? e.detail : null
  if (typeof detail === 'string' && detail.trim()) return detail.trim()
  const text = errText(e)
  return text && text !== '[object Object]' ? text : '请求压缩失败，请稍后重试'
}

/** 请求手动压缩运行中执行者 Agent 的上下文：成功后显示提示，可再次请求 */
async function compactAgent() {
  const id = props.experimentId
  if (!id || compacting.value) return
  const epoch = compactEpoch
  compacting.value = true
  compactError.value = ''
  compactHint.value = ''
  try {
    const res = await requestExperimentAgentCompact(id)
    if (epoch !== compactEpoch) return
    if (!props.modelValue || props.experimentId !== id) return
    if (res && res.ok === false) throw new Error('请求压缩失败，请稍后重试')
    compactHint.value = '已请求压缩上下文，将在下一轮模型请求前执行'
  } catch (e) {
    if (epoch !== compactEpoch) return
    if (!props.modelValue || props.experimentId !== id) return
    compactError.value = compactErrText(e)
  } finally {
    if (epoch === compactEpoch) compacting.value = false
  }
}

/* ---------- 撤回排队中的消息 ---------- */

function isCancelling(seq: number): boolean {
  return !!cancelling.value[seq]
}

function cancelErrorFor(seq: number): string {
  return cancelErrors.value[seq] || ''
}

function cancelErrText(e: any): string {
  const detail = e && typeof e === 'object' ? e.detail : null
  if (typeof detail === 'string' && detail.trim()) return detail.trim()
  const text = errText(e)
  return text && text !== '[object Object]' ? text : '撤回失败，请稍后重试'
}

/** 撤回仍处于 queued 的补充用户消息：成功后就地把事件状态改为 cancelled */
async function cancelQueued(ev: ExperimentAgentEvent) {
  const id = props.experimentId
  const seq = Number(ev?.seq)
  if (!id || !Number.isFinite(seq) || isCancelling(seq)) return
  const epoch = cancelEpoch
  cancelling.value = { ...cancelling.value, [seq]: true }
  const nextErrors = { ...cancelErrors.value }
  delete nextErrors[seq]
  cancelErrors.value = nextErrors
  try {
    const res = await cancelExperimentAgentMessage(id, seq)
    if (epoch !== cancelEpoch) return
    if (!props.modelValue || props.experimentId !== id) return
    if (!res || res.ok === false) throw new Error('撤回失败，请稍后重试')
    const target = (trace.value?.events || []).find((e) => Number(e.seq) === seq && e.type === 'user')
    if (target) target.status = 'cancelled'
  } catch (e) {
    if (epoch !== cancelEpoch) return
    if (!props.modelValue || props.experimentId !== id) return
    cancelErrors.value = { ...cancelErrors.value, [seq]: cancelErrText(e) }
  } finally {
    if (epoch === cancelEpoch) {
      const next = { ...cancelling.value }
      delete next[seq]
      cancelling.value = next
    }
  }
}

/* ---------- 停止运行中的执行者 Agent（协作式取消） ---------- */

/** 停止调用失败 / 返回 active=false 时的错误提示（不污染发送错误区） */
function stopErrText(e: any): string {
  const detail = e && typeof e === 'object' ? e.detail : null
  if (typeof detail === 'string' && detail.trim()) return detail.trim()
  const text = errText(e)
  return text && text !== '[object Object]' ? text : '停止失败，请稍后重试'
}

async function stopAgent() {
  const id = props.experimentId
  if (!props.modelValue || !id || !agentRunning.value || stoppingAgent.value) return
  const { ElMessage } = await import('element-plus/es/components/message/index')
  stoppingAgent.value = true
  try {
    const res = await stopExperimentAgent(id, { reason_code: 'other', reason_label: '用户主动停止', note: '' })
    if (!props.modelValue || props.experimentId !== id) return
    if (res && res.active === false) {
      stoppingAgent.value = false
      ElMessage.info('当前没有进行中的回合')
      return
    }
    // 停止已受理：保持「停止中…」，等轮询到会话 status=stopped 后再恢复
    ElMessage.success('已请求停止，当前步骤结束后生效')
    schedulePoll()
  } catch (e) {
    if (!props.modelValue || props.experimentId !== id) return
    stoppingAgent.value = false
    ElMessage.error(stopErrText(e))
  }
}

/* ---------- 消息对应的 LLM 请求弹窗（实时轮询） ---------- */
// 弹窗状态、首次拉取、1.5s 轮询、令牌防过期、关闭/卸载清理统一由 useLlmRequestDialog 负责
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
  reset: resetLlmDialog,
} = useLlmRequestDialog({
  fetcher: null,
  // 打开时绑定 experimentId：切换实验后忽略在飞响应、不再轮询，弹窗仍打开时自动重置
  context: computed<number | null>(() => props.experimentId ?? null),
  isLive: () => agentRunning.value,
})

function hasSeq(ev?: ExperimentAgentEvent | null): boolean {
  if (!ev) return false
  const seq = Number(ev.seq)
  return Number.isFinite(seq) && seq > 0
}

/** 打开某条消息对应的 LLM 请求：已落库按 seq 查询；未落库时运行中查最近一轮，否则空态 */
function openMessageLlmRequests(ev: ExperimentAgentEvent) {
  const id = props.experimentId
  if (!id) return
  const base = { context: id }
  if (!hasSeq(ev)) {
    const title = '执行者 Agent · 当前请求的 LLM 请求'
    if (agentRunning.value) {
      openLlmDialog({ ...base, title, query: { latest: true }, fetcher: () => getExperimentAgentLlmRequests(id, { latest: true }) })
    } else {
      openLlmDialog({ ...base, title, query: null, emptyText: '这条消息尚未保存，暂无对应的 LLM 请求记录' })
    }
    return
  }
  const seq = Number(ev.seq)
  openLlmDialog({
    ...base,
    title: `执行者 Agent · 第 ${seq} 条消息的 LLM 请求`,
    query: { messageId: seq },
    fetcher: () => getExperimentAgentLlmRequests(id, { messageId: seq }),
  })
}

/** 运行中提示条上的“查看本次请求”：查询最近一轮 / 运行中的请求 */
function openLatestLlmRequests() {
  const id = props.experimentId
  if (!id) return
  openLlmDialog({
    title: '执行者 Agent · 本轮 LLM 请求',
    context: id,
    query: { latest: true },
    fetcher: () => getExperimentAgentLlmRequests(id, { latest: true }),
  })
}
/* ---------- 最后一条用户消息的原地编辑与重新发送 ---------- */

/** 对话中最后一条已落库用户消息的 seq（仅最后一条可编辑） */
const lastUserSeq = computed<number | null>(() => {
  let max: number | null = null
  for (const ev of trace.value?.events || []) {
    if (ev.type !== 'user') continue
    const seq = Number(ev.seq)
    if (!Number.isFinite(seq)) continue
    if (max === null || seq > max) max = seq
  }
  return max
})

/** 是否有排队中的用户消息（尚未注入）：存在时不允许编辑重发 */
const hasQueuedUser = computed(() =>
  (trace.value?.events || []).some((ev) => ev.type === 'user' && ev.status === 'queued'),
)

function isCoordinatorEvent(ev?: ExperimentAgentEvent | null): boolean {
  return !!ev && ev.sender === 'coordinator'
}

function eventSender(item: any): string {
  return item && item.kind === 'user' && item.ev ? String(item.ev.sender || 'user') : ''
}

function isEditingUser(ev?: ExperimentAgentEvent | null): boolean {
  return editingSeq.value !== null && !!ev && ev.type === 'user' && !isCoordinatorEvent(ev) && Number(ev.seq) === editingSeq.value
}

function canEditUser(ev?: ExperimentAgentEvent | null): boolean {
  if (!ev || ev.type !== 'user') return false
  if (isCoordinatorEvent(ev)) return false
  if (!hasSeq(ev)) return false
  if (ev.status === 'queued') return false
  if (Number(ev.seq) !== lastUserSeq.value) return false
  if (agentRunning.value || sending.value) return false
  if (hasQueuedUser.value) return false
  if (editSaving.value || editingSeq.value !== null) return false
  return true
}

function startEditUser(ev: ExperimentAgentEvent) {
  if (!canEditUser(ev)) return
  editingSeq.value = Number(ev.seq)
  editText.value = String(ev.content || '')
  editError.value = ''
}

function cancelEditUser() {
  if (editSaving.value) return
  editingSeq.value = null
  editText.value = ''
  editError.value = ''
}

function editErrText(e: any): string {
  const detail = e && typeof e === 'object' ? e.detail : null
  if (typeof detail === 'string' && detail.trim()) return detail.trim()
  const text = errText(e)
  return text && text !== '[object Object]' ? text : '保存失败，请稍后重试'
}

async function saveEditUser() {
  const id = props.experimentId
  const seq = editingSeq.value
  const text = editText.value.trim()
  if (!id || seq === null || !text || editSaving.value) return
  if (agentRunning.value) return
  const epoch = editEpoch
  editSaving.value = true
  editError.value = ''
  try {
    const editBody: { text: string; attachments?: number[] } = { text }
    if (pendingAttachmentIds.value.length) editBody.attachments = pendingAttachmentIds.value.slice()
    await api.post<ExperimentAgentMessageResult>(`/experiments/${id}/agent-messages/${seq}/edit-resend`, editBody)
    if (epoch !== editEpoch) return
    if (!props.modelValue || props.experimentId !== id) return
    // 乐观更新：替换该用户消息正文并丢弃其后的旧事件，再把会话标记为运行中以立即恢复轮询
    const cur = trace.value
    if (cur) {
      const events = (cur.events || [])
        .filter((ev) => Number(ev.seq) <= seq)
        .map((ev) => (Number(ev.seq) === seq ? { ...ev, content: text, status: 'sent' } : ev))
      trace.value = { ...cur, active: true, status: 'running', error: '', events }
    }
    editingSeq.value = null
    editText.value = ''
    editError.value = ''
    if (pendingAttachmentIds.value.length) clearPendingAttachments()
    schedulePoll()
    void load()
  } catch (e) {
    if (epoch !== editEpoch) return
    if (!props.modelValue || props.experimentId !== id) return
    editError.value = editErrText(e)
  } finally {
    if (epoch === editEpoch) editSaving.value = false
  }
}

/* ---------- 时间线（tool_call + tool_result 按 call_id 合并） ---------- */

type TimelineItem =
  | { kind: 'user' | 'assistant' | 'compaction' | 'error' | 'status' | 'reasoning'; key: string; ev: ExperimentAgentEvent }
  | {
      kind: 'tool'
      key: string
      name: string
      args: Record<string, any>
      /** tool_call 的时间戳，用于与 tool_result 求耗时 */
      ts?: string
      result?: ExperimentAgentEvent
    }

const timeline = computed<TimelineItem[]>(() => {
  const events = trace.value?.events || []
  // 旧会话的收尾 status 事件曾直接写入整段 summary（与最终 assistant 回复重复），此处过滤掉该重复项
  const summaryText = (trace.value?.summary || '').trim()
  const hasAssistant = events.some((ev) => ev.type === 'assistant')
  const resultByCall = new Map<string, ExperimentAgentEvent>()
  const callIds = new Set<string>()
  for (const ev of events) {
    if (ev.type === 'tool_call' && ev.call_id) callIds.add(ev.call_id)
    if (ev.type === 'tool_result' && ev.call_id && !resultByCall.has(ev.call_id)) resultByCall.set(ev.call_id, ev)
  }
  const out: TimelineItem[] = []
  events.forEach((ev, i) => {
    const baseKey = `${ev.seq ?? i}-${i}`
    if (
      ev.type === 'status' &&
      hasAssistant &&
      summaryText &&
      String(ev.content || '').trim() === summaryText
    ) {
      return
    }
    if (ev.type === 'tool_call') {
      out.push({
        kind: 'tool',
        key: `tool-${ev.call_id || baseKey}-${i}`,
        name: ev.name || '',
        args: ev.args && typeof ev.args === 'object' ? ev.args : {},
        ts: ev.ts,
        result: ev.call_id ? resultByCall.get(ev.call_id) : undefined,
      })
    } else if (ev.type === 'tool_result') {
      // 已合并到对应 tool_call 卡片；没有对应调用时单独渲染一张结果卡
      if (ev.call_id && callIds.has(ev.call_id)) return
      out.push({
        kind: 'tool',
        key: `tool-result-${ev.call_id || baseKey}-${i}`,
        name: ev.name || '',
        args: {},
        ts: ev.ts,
        result: ev,
      })
    } else if (ev.type === 'reasoning') {
      if (!String(ev.content || '').trim()) return
      out.push({ kind: 'reasoning', key: `ev-${baseKey}`, ev })
    } else if (
      ev.type === 'user' ||
      ev.type === 'assistant' ||
      ev.type === 'compaction' ||
      ev.type === 'error' ||
      ev.type === 'status'
    ) {
      out.push({ kind: ev.type, key: `ev-${baseKey}`, ev })
    }
  })
  // 尚未发送的排队用户消息固定排在时间线末尾（对话最底部），避免被后续 status/工具事件挤到中间
  const queuedUsers = out.filter((item) => item.kind === 'user' && item.ev.status === 'queued')
  if (queuedUsers.length) {
    const rest = out.filter((item) => !(item.kind === 'user' && item.ev.status === 'queued'))
    return [...rest, ...queuedUsers]
  }
  return out
})

function toolLabel(name: string): string {
  return sharedToolLabel(name)
}

function clip(text: any, max = 160): string {
  const s = String(text ?? '')
  return s.length > max ? s.slice(0, max) + '…' : s
}

function toolSummary(name: string, args: Record<string, any> | undefined): string {
  const a = args || {}
  if (name === 'run_bash') return clip(a.command ?? a.cmd ?? '')
  if (name === 'list_files') return clip(a.path || '.')
  if (name === 'read_file' || name === 'write_file' || name === 'edit_file') return clip(a.path ?? a.file ?? '')
  if (name === 'search_files') {
    const q = clip(a.query ?? a.pattern ?? '')
    return a.path ? `${q} · ${clip(a.path, 80)}` : q
  }
  if (a.path) return clip(a.path)
  if (a.command) return clip(a.command)
  const keys = Object.keys(a)
  if (!keys.length) return ''
  try {
    return clip(JSON.stringify(a))
  } catch {
    return ''
  }
}

function toolFailed(item: { result?: ExperimentAgentEvent }): boolean {
  return !!item.result && item.result.ok === false
}

function toolOutput(ev: ExperimentAgentEvent | undefined): string {
  if (!ev) return ''
  const out: any = ev.output
  if (out === null || out === undefined) return ''
  if (typeof out === 'string') return out
  try {
    return JSON.stringify(out, null, 2)
  } catch {
    return String(out)
  }
}

function outputSizeText(ev: ExperimentAgentEvent): string {
  const text = toolOutput(ev)
  if (!text) return ''
  const lines = text.split(/\r?\n/).length
  return `（${lines} 行 · ${text.length} 字符）`
}

function compactionDetail(ev: ExperimentAgentEvent): string {
  const m = ev.meta || {}
  const parts: string[] = []
  if (m.before_tokens !== undefined && m.before_tokens !== null && m.after_tokens !== undefined && m.after_tokens !== null) {
    parts.push(`${m.before_tokens} → ${m.after_tokens} tokens`)
  }
  if (m.kept !== undefined && m.kept !== null) parts.push(`保留 ${m.kept} 条`)
  if (m.folded !== undefined && m.folded !== null) parts.push(`折叠 ${m.folded} 条`)
  return parts.join(' · ')
}

/** status 事件是否为插队打断标记（后端 meta.kind === 'steered'） */
function isSteeredStatus(ev: ExperimentAgentEvent): boolean {
  return ev.type === 'status' && (ev.meta?.kind === 'steered' || ev.meta?.steered === true)
}

/** 被插队打断的那一轮 assistant 部分正文（partial=true 或 meta.steered=true）：展示「已中止」而不视为仍在生成 */
function isInterruptedAssistant(ev: ExperimentAgentEvent): boolean {
  return ev.type === 'assistant' && (ev.partial === true || ev.meta?.steered === true)
}

function compactionSummary(ev: ExperimentAgentEvent): string {
  const raw = ev.meta?.summary
  if (typeof raw !== 'string') return ''
  return raw.trim() ? raw : ''
}

function renderMd(text: string): string {
  return renderMarkdown(text || '')
}

/* ---------- 时间线内搜索 ---------- */

type TimelineSearchMessage = { content?: string; title?: string; tools?: any[] }

/** 每个时间线条目转成一条可搜索的合成“消息”，保证匹配下标等于时间线下标 */
function timelineSearchItem(item: TimelineItem): TimelineSearchMessage {
  if (item.kind === 'tool') {
    const result = item.result
    const rawOutput = result ? (result.output ?? (result as any).content) : undefined
    let output: any = rawOutput
    if (output !== null && output !== undefined && typeof output === 'object') {
      try {
        output = JSON.stringify(output, null, 2)
      } catch {
        output = String(output)
      }
    }
    const failed = !!result && result.ok === false
    return {
      content: failed ? '执行失败 失败' : '',
      title: item.name,
      tools: [{ name: item.name, label: item.name ? toolLabel(item.name) : '', args: item.args, output }],
    }
  }
  if (item.kind === 'compaction') {
    return { content: [item.ev.content, compactionSummary(item.ev)].filter(Boolean).join('\n') }
  }
  return { content: item.ev.content || '' }
}

const searchItems = computed<TimelineSearchMessage[]>(() => timeline.value.map(timelineSearchItem))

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

/* ---------- 长时间线渲染窗口：默认只渲染最近 60 条，每次「加载更早」向前补 40 条；搜索时渲染全部 ---------- */

const timelineWindow = useMessageWindow<TimelineItem>(() => timeline.value, {
  forceAll: () => Boolean(searchQuery.value),
})
const visibleTimeline = timelineWindow.visible
const timelineHiddenCount = timelineWindow.hiddenCount
const timelineLoadEarlierStep = timelineWindow.loadEarlierStep
/** 当前可见窗口在完整 timeline 中的起始下标：模板里的窗口内下标加它才是真实下标 */
const timelineOffset = computed(() => Math.max(0, timeline.value.length - visibleTimeline.value.length))

/** 窗口内下标 → timeline 真实下标（搜索命中 / 定位 data-exp-index 都按真实下标） */
function timelineIndex(winIndex: number): number {
  return timelineOffset.value + winIndex
}

/** 向前补渲染更早的事件，并保持当前阅读位置不跳动 */
function loadEarlierTimeline() {
  if (!timelineWindow.hasHidden.value) return
  const el = threadRef.value
  const prevHeight = el ? el.scrollHeight : 0
  const prevTop = el ? el.scrollTop : 0
  timelineWindow.loadEarlier()
  nextTick(() => {
    const node = threadRef.value
    if (!node) return
    node.scrollTop = node.scrollHeight - prevHeight + prevTop
  })
}

/** 搜索跳转到「已被窗口隐藏」的条目时，先扩窗渲染出来，等 DOM 就绪后再定位 */
const pendingSearchScrollTarget = ref<number | null>(null)
watch(visibleTimeline, (list) => {
  const target = pendingSearchScrollTarget.value
  if (target === null) return
  const start = timelineOffset.value
  if (target >= start && target < start + list.length) {
    pendingSearchScrollTarget.value = null
    void nextTick(() => scrollToTimelineMatch(target))
  }
})

function scrollToSearchMatch(index: number) {
  const targetIndex = Number(index)
  if (!Number.isFinite(targetIndex)) return
  const start = timelineOffset.value
  if (timelineHiddenCount.value > 0 && targetIndex < start) {
    pendingSearchScrollTarget.value = targetIndex
    while (timelineWindow.loadEarlier()) {
      const nextStart = Math.max(0, timeline.value.length - timelineWindow.visible.value.length)
      if (nextStart <= targetIndex) break
    }
    return
  }
  scrollToTimelineMatch(targetIndex)
}

function scrollToTimelineMatch(index: number) {
  const root = threadRef.value
  if (!root) return
  let el: Element | null = null
  try {
    el = root.querySelector(`[data-exp-index="${Number(index)}"]`)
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
  const details = target.querySelector('details.exp-agent-tool-details') as HTMLDetailsElement | null
  if (details && !details.open) details.open = true
}

function searchKindLabel(item: TimelineItem | undefined): string {
  if (!item) return ''
  switch (item.kind) {
    case 'user':
      return '我'
    case 'assistant':
      return '执行者 Agent'
    case 'reasoning':
      return '思考'
    case 'tool':
      return `工具·${item.name || '未命名工具'}`
    case 'compaction':
      return '压缩'
    case 'error':
      return '错误'
    case 'status':
      return '状态'
    default:
      return ''
  }
}

/* ---------- 输入区 ---------- */

const canSend = computed(() => !!trace.value?.active)
const sendHint = computed(() =>
  canSend.value
    ? 'Agent 运行中发送会立即插队：中止当前生成并马上带上你的新消息开始下一轮'
    : 'Agent 未在运行，无法发送消息',
)
const inputPlaceholder = computed(() =>
  canSend.value
    ? '输入消息（运行中发送会插队，中止当前生成并开始新一轮）'
    : 'Agent 未在运行，无法发送消息',
)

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
function onExpPaste(e: ClipboardEvent) {
  if (onAttachPaste(e)) e.preventDefault()
}

/** 已请求停止执行者 Agent（协作式取消）：按钮显示「停止中…」，轮询到 status=stopped 且非运行后恢复 */
const stoppingAgent = ref(false)
/* ---------- 输入框体验原语：草稿 / 历史 / @ 引用 / / 命令（执行者 Agent 无后端停止接口） ---------- */

/** 可 `@` 引用的对象：仅有当前实验自身（EXP-<serial>），不伪造其它数据源 */
const expMentions = computed(() => {
  const serial = Number(props.serial ?? trace.value?.serial)
  if (!Number.isInteger(serial) || serial <= 0) return []
  return [
    {
      key: `exp-${serial}`,
      title: `EXP-${serial}`,
      detail: '当前实验',
      insert: `@EXP-${serial}`,
      keywords: `exp-${serial}`,
    },
  ]
})

const expChatCommands: ChatCommand[] = [
  { name: 'compact', description: '请求在下一轮模型请求前压缩当前执行者 Agent 上下文', run: () => compactAgent() },
  { name: 'export', description: '导出执行者 Agent 执行记录为 Markdown', run: () => exportAgent() },
]

const {
  mentionOpen: expMentionOpen,
  mentionItems: expMentionItems,
  mentionIndex: expMentionIndex,
  selectMention: selectExpMention,
  setMentionIndex: setExpMentionIndex,
  commandOpen: expCommandOpen,
  commandItems: expCommandItems,
  commandIndex: expCommandIndex,
  selectCommand: selectExpCommand,
  setCommandIndex: setExpCommandIndex,
  helpOpen: expHelpOpen,
  helpCommands: expHelpCommands,
  closeHelp: closeExpHelp,
  recordHistory: recordExpHistory,
  clearDraft: clearExpInputDraft,
  onKeydown: onExpInputKeydown,
} = useChatInput({
  kind: 'experiment',
  id: () => props.experimentId,
  input: inputText,
  textarea: inputRef,
  mentions: () => expMentions.value,
  commands: expChatCommands,
  send: () => send(),
})

function onInputKeydown(e: KeyboardEvent) {
  // 统一交给 useChatInput：弹层拦截 → ↑↓ 历史 → Enter 发送（Shift+Enter 换行、isComposing 保护）
  onExpInputKeydown(e)
}

async function send() {
  const id = props.experimentId
  const text = inputText.value.trim()
  const attachments = pendingAttachmentIds.value.slice()
  if (!id || !canSend.value || sending.value || (!text && !attachments.length)) return
  if (attachUploading.value) {
    const { ElMessage } = await import('element-plus/es/components/message/index')
    ElMessage.info('附件上传中，请稍候')
    return
  }
  if (text) recordExpHistory(text)
  const token = ++sendSeq
  sending.value = true
  sendError.value = ''
  try {
    const body: { text: string; attachments?: number[] } = { text }
    if (attachments.length) body.attachments = attachments
    if (agentRunning.value) {
      // 运行中：发送即插队 — 打断 Agent 当前生成并马上带着这条消息开始新一轮，不再排队到下一次模型请求前
      await steerExperimentAgentMessage(id, body)
    } else {
      // 非运行中：沿用普通排队接口（agent-stopped 等情况由后端返回 409）
      await api.post<ExperimentAgentMessageResult>(`/experiments/${id}/agent-messages`, body)
    }
    if (token !== sendSeq) return
    if (!props.modelValue || props.experimentId !== id) return
    inputText.value = ''
    clearExpInputDraft()
    if (attachments.length) clearPendingAttachments()
    // 立即刷新 trace（不等下一个轮询间隔）：新消息会以 queued 状态出现在时间线末尾并很快变为已发送
    await load()
  } catch (e) {
    if (token !== sendSeq) return
    if (!props.modelValue || props.experimentId !== id) return
    sendError.value = errText(e)
  } finally {
    if (token === sendSeq) sending.value = false
  }
}

/* ---------- 加载 / 轮询 / 竞态保护 ---------- */

function normalizeTrace(raw: any, id: number): ExperimentAgentTrace {
  const r = raw || {}
  const events: ExperimentAgentEvent[] = Array.isArray(r.events)
    ? r.events
        .slice()
        .sort((a: ExperimentAgentEvent, b: ExperimentAgentEvent) => Number(a?.seq ?? 0) - Number(b?.seq ?? 0))
    : []
  return {
    experiment_id: Number(r.experiment_id ?? id),
    serial: Number(r.serial ?? props.serial ?? 0),
    status: r.status || 'none',
    active: !!r.active,
    model: r.model || '',
    started_at: r.started_at ?? null,
    finished_at: r.finished_at ?? null,
    summary: r.summary || '',
    error: r.error || '',
    system_prompt: typeof r.system_prompt === 'string' ? r.system_prompt : '',
    user_prompt: typeof r.user_prompt === 'string' ? r.user_prompt : '',
    prompt_snapshot: typeof r.prompt_snapshot === 'string' ? r.prompt_snapshot : '',
    prompt_sections: Array.isArray(r.prompt_sections)
      ? r.prompt_sections.filter((sec: any) => sec && typeof sec === 'object')
      : [],
    tools: Array.isArray(r.tools) ? r.tools.filter((t: any) => t && typeof t === 'object') : [],
    tools_source: typeof r.tools_source === 'string' ? r.tools_source : '',
    params: r.params && typeof r.params === 'object' ? r.params : null,
    runtime: r.runtime && typeof r.runtime === 'object' ? r.runtime : null,
    context: r.context && typeof r.context === 'object' ? r.context : null,
    events,
  }
}

/** 运行中每 1 秒拉取 agent-trace（immediate=false：首次加载 / 插队 / 停止受理后由 startPoll() 启动，首次触发在 1 秒后；卸载时自动停止） */
const tracePoll = usePolling(
  () => {
    // 返回 load() 的 Promise：慢请求时等本次结束再排下一次，不堆叠请求
    if (props.modelValue && props.experimentId) return load()
  },
  { interval: POLL_MS, immediate: false },
)

function stopPolling() {
  tracePoll.stop()
}

function schedulePoll() {
  stopPolling()
  const t = trace.value
  if (!props.modelValue || !t) return
  if (!(t.active || t.status === 'running')) return
  tracePoll.start()
}

function resetState() {
  stopPolling()
  traceReq.cancel()
  sendSeq += 1
  trace.value = null
  loading.value = false
  loadError.value = ''
  sendError.value = ''
  // 关闭 / 切换实验时不清空输入框：草稿按实验写入 localStorage，由 useChatInput 在 key 变化时恢复
  sending.value = false
  stoppingAgent.value = false
  clearPendingAttachments()
  infoOpen.value = false
  toolsOpen.value = false
  promptCopied.value = false
  copiedPromptKey.value = ''
  exporting.value = false
  exportError.value = ''
  compactEpoch += 1
  compacting.value = false
  compactError.value = ''
  compactHint.value = ''
  cancelEpoch += 1
  cancelling.value = {}
  cancelErrors.value = {}
  // 关闭 / 切换实验时关闭 LLM 请求弹窗并重置编辑态
  resetLlmDialog()
  editEpoch += 1
  editingSeq.value = null
  editText.value = ''
  editError.value = ''
  editSaving.value = false
  // 关闭 / 切换实验：时间线渲染窗口回到初始最近 60 条
  timelineWindow.reset()
  pendingSearchScrollTarget.value = null
  // 关闭 / 切换实验时清空搜索，避免旧查询带到新实验
  clearSearch()
  if (copyTimer !== undefined) {
    window.clearTimeout(copyTimer)
    copyTimer = undefined
  }
  if (sectionCopyTimer !== undefined) {
    window.clearTimeout(sectionCopyTimer)
    sectionCopyTimer = undefined
  }
}

async function load() {
  const id = props.experimentId
  if (!props.modelValue || !id) return
  const el = threadRef.value
  const stick = !el || el.scrollHeight - el.scrollTop - el.clientHeight < 120
  if (!trace.value || trace.value.experiment_id !== id) loading.value = true
  const result = await traceReq.runDetailed(() =>
    api.get<ExperimentAgentTrace>(`/experiments/${id}/agent-trace`),
  )
  // stale（被切换实验/卸载 cancel 或被更新的加载取代）：不触碰状态也不排下一轮
  if (result.status !== 'ok' && result.status !== 'error') return
  loading.value = false
  if (!props.modelValue || props.experimentId !== id) return
  if (result.status === 'ok') {
    trace.value = normalizeTrace(result.value, id)
    loadError.value = ''
    if (stick) {
      nextTick(() => {
        const box = threadRef.value
        if (!box) return
        // 请求期间用户可能已向上滚离底部：尊重用户的阅读位置，不再强行拽回底部
        if (box.scrollHeight - box.scrollTop - box.clientHeight < 120) box.scrollTop = box.scrollHeight
      })
    }
    schedulePoll()
    return
  }
  loadError.value = errText(result.error)
  stopPolling()
}

// 轮询到会话已停止（status=stopped 且非运行）或重新进入运行态时，恢复停止按钮
watch(
  () => [agentRunning.value, trace.value?.status || ''] as const,
  ([running, status]) => {
    if (!running || status === 'stopped') stoppingAgent.value = false
  },
)

watch(
  () => [props.modelValue, props.experimentId] as const,
  ([open, id]) => {
    if (!open || !id) {
      resetState()
      return
    }
    resetState()
    void load()
  },
  { immediate: true },
)

onBeforeUnmount(() => {
  // tracePoll 随组件作用域自动停止；这里作废在飞的 trace 请求
  traceReq.cancel()
  if (copyTimer !== undefined) window.clearTimeout(copyTimer)
  if (sectionCopyTimer !== undefined) window.clearTimeout(sectionCopyTimer)
  sendSeq += 1
  cancelEpoch += 1
  compactEpoch += 1
  editEpoch += 1
  clearPendingAttachments()
})
</script>

<style scoped>
/*
 * 弹窗整体固定为窗口高度的 90%，并用 flex 纵向分配内部空间，
 * 保证只有消息区滚动，页面与 el-dialog__body 都不产生滚动条。
 * el-dialog 会把 class 落在 .el-dialog 根节点上，内部结构需用 :global 穿透。
 */
:global(.exp-agent-dialog-wrap) {
  height: 90vh;
  max-height: 90vh;
  margin-top: 5vh !important;
  margin-bottom: 0 !important;
  display: flex;
  flex-direction: column;
  overflow: hidden;
}
:global(.exp-agent-dialog-wrap .el-dialog__header) {
  flex: 0 0 auto;
}
:global(.exp-agent-dialog-wrap .el-dialog__body) {
  flex: 1 1 auto;
  min-height: 0;
  padding: 0;
  overflow: hidden;
  display: flex;
  flex-direction: column;
  box-sizing: border-box;
}
.exp-agent {
  display: flex;
  flex-direction: column;
  flex: 1 1 auto;
  height: 100%;
  min-height: 0;
}
.exp-agent-head {
  flex: 0 0 auto;
  min-height: 0;
  margin-bottom: 8px;
}
.exp-agent-body {
  flex: 1 1 auto;
  min-height: 0;
  display: flex;
  flex-direction: column;
}
.exp-agent-meta {
  gap: 6px 10px;
}
.exp-agent-model {
  font-size: 12px;
  color: #33475f;
  background: #f1f5fb;
  border: 1px solid #e2e9f4;
  border-radius: 999px;
  padding: 1px 8px;
  overflow-wrap: anywhere;
}
.exp-agent-context {
  margin-top: 6px;
  padding: 6px 9px;
  border: 1px solid #e2e9f4;
  border-radius: 9px;
  background: #fbfdff;
  font-size: 12px;
  color: #42546c;
  min-width: 0;
}
.exp-agent-context-text {
  display: block;
  overflow-wrap: anywhere;
}
.exp-agent-context-calc {
  display: block;
  margin-top: 4px;
  font-size: 11.5px;
  color: #7a8aa0;
  overflow-wrap: anywhere;
}
.exp-agent-context-bar {
  display: flex;
  align-items: stretch;
  height: 8px;
  margin-top: 5px;
  border-radius: 999px;
  background: #e5e7eb;
  overflow: hidden;
}
.exp-agent-context-bar > span {
  display: block;
  height: 100%;
  background: #3d6bea;
  transition: width 0.25s ease;
}
.exp-agent-context-seg {
  flex: 0 0 auto;
  min-width: 0;
}
.exp-agent-context-seg + .exp-agent-context-seg {
  border-left: 1px solid rgba(255, 255, 255, 0.55);
}
.exp-agent-context-legend {
  display: flex;
  flex-wrap: wrap;
  gap: 3px 10px;
  margin-top: 5px;
  font-size: 11.5px;
  color: #52657d;
  min-width: 0;
}
.exp-agent-context-legend-item {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  white-space: nowrap;
  max-width: 100%;
  overflow-wrap: anywhere;
}
.exp-agent-context-legend-item i {
  display: inline-block;
  width: 9px;
  height: 9px;
  border-radius: 3px;
  flex: 0 0 9px;
}
@media (max-width: 520px) {
  .exp-agent-context-legend-item {
    white-space: normal;
  }
}
.exp-agent-context-bar > span.over {
  background: #d9822b;
}
.exp-agent-context.context-meter-warn {
  border-color: #f5d78e;
  background: #fffdf6;
}
.exp-agent-context.context-meter-critical {
  border-color: #f3b4b4;
  background: #fffafa;
}
.context-meter-warning {
  margin-top: 5px;
  padding: 4px 8px;
  border-radius: 7px;
  font-size: 12px;
  line-height: 1.55;
  overflow-wrap: anywhere;
}
.context-meter-warning.warn {
  color: #92400e;
  background: #fffbeb;
  border: 1px solid #fde68a;
}
.context-meter-warning.critical {
  color: #b91c1c;
  background: #fef2f2;
  border: 1px solid #fecaca;
}
/* ---------- 时间线内搜索 ---------- */
.exp-agent-search {
  flex: 0 0 auto;
  margin-bottom: 6px;
}
.chat-search-bar {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px;
}
.chat-search-input {
  flex: 1 1 180px;
  min-width: 0;
  max-width: 320px;
  padding: 4px 9px;
  border: 1px solid #d9e2ee;
  border-radius: 8px;
  font: inherit;
  font-size: 12.5px;
  background: #fff;
}
.chat-search-input:focus {
  outline: none;
  border-color: #8fb0e6;
  box-shadow: 0 0 0 2px rgba(61, 107, 234, 0.12);
}
.chat-search-count {
  font-size: 12px;
  color: #52657d;
  white-space: nowrap;
}
.chat-search-results {
  list-style: none;
  margin: 6px 0 0;
  padding: 0;
  max-height: 150px;
  overflow-y: auto;
  border: 1px solid #e2e9f4;
  border-radius: 10px;
  background: #fbfdff;
}
.chat-search-results li + li {
  border-top: 1px solid #eef3f9;
}
.chat-search-results li.active {
  background: #f1f6ff;
}
.chat-search-result {
  display: flex;
  flex-wrap: wrap;
  align-items: baseline;
  gap: 4px 8px;
  width: 100%;
  padding: 5px 9px;
  border: 0;
  background: transparent;
  text-align: left;
  cursor: pointer;
  font: inherit;
  font-size: 12px;
  color: #33475f;
}
.chat-search-result-meta {
  flex: none;
  color: #6b7c93;
  font-size: 11.5px;
}
.chat-search-snippet {
  min-width: 0;
  overflow-wrap: anywhere;
}
.chat-search-mark {
  background: #ffe58f;
  color: inherit;
  padding: 0 1px;
  border-radius: 2px;
}
.exp-agent-event.exp-search-hit {
  box-shadow: inset 3px 0 0 #f0c040;
  border-radius: 8px;
}
.exp-agent-event.exp-search-current {
  box-shadow: inset 3px 0 0 #3d6bea;
  background: #f5f9ff;
  border-radius: 8px;
}
.exp-agent-alert {
  white-space: pre-wrap;
  overflow-wrap: anywhere;
  word-break: break-word;
}
.exp-agent-cancel-queued {
  border: 1px solid #e3c98f;
  background: #fffaf0;
  color: #8a5a00;
  border-radius: 999px;
  padding: 1px 8px;
  font-size: 10.5px;
  line-height: 1.6;
  cursor: pointer;
  white-space: nowrap;
}
.exp-agent-cancel-queued:hover:not(:disabled) {
  background: #fff1d6;
}
.exp-agent-cancel-queued:disabled {
  opacity: 0.6;
  cursor: default;
}
.queued-chip.cancelled {
  background: #f1f3f6;
  border-color: #d9dfe8;
  color: #6b7c93;
}
.exp-agent-cancel-error {
  margin: 4px 0 0;
  font-size: 12px;
  color: #b0322c;
}
.exp-agent-interrupted {
  color: #a15c00;
  background: #fff4dc;
  border: 1px solid #f0d49a;
  border-radius: 999px;
  padding: 0 7px;
  font-size: 10.5px;
  line-height: 1.6;
  white-space: nowrap;
}
.exp-agent-steered-line {
  color: #a15c00;
  font-style: italic;
}
.exp-agent-thread {
  flex: 1 1 auto;
  min-height: 0;
  height: auto;
  max-height: none;
  overflow-y: auto;
  overscroll-behavior: contain;
  padding: 12px 12px 4px;
  border: 1px solid #e2e9f4;
  border-radius: 12px;
  background: linear-gradient(180deg, #f8faff, #f5f8fd);
  box-sizing: border-box;
}
.exp-agent-thread .chat-load-earlier { display: flex; justify-content: center; margin: 0 0 10px; }
.exp-agent-thread .exp-agent-event { content-visibility: auto; contain-intrinsic-size: auto 80px; }
.exp-agent-tool {
  border: 1px solid #d8e4fb;
  background: #f3f7ff;
  border-radius: 10px;
  padding: 8px 11px;
  margin: 2px 0 12px;
  font-size: 12px;
  color: #2c4670;
  max-width: 100%;
  box-sizing: border-box;
}
.exp-agent-tool.warn {
  background: #fff7e8;
  border-color: #f3dcb4;
  color: #8a5a00;
}
.exp-agent-tool-head {
  display: flex;
  align-items: center;
  gap: 7px;
  flex-wrap: wrap;
}
.exp-agent-tool-head .tool-ico {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 20px;
  height: 20px;
  border-radius: 6px;
  background: #dbe7ff;
  color: #2455cc;
  font-size: 11px;
  flex: 0 0 20px;
}
.exp-agent-tool.warn .tool-ico {
  background: #ffe9c2;
  color: #a06400;
}
.exp-agent-tool-arg {
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
  font-size: 11.5px;
  background: rgba(255, 255, 255, 0.72);
  border: 1px solid #d8e4fb;
  border-radius: 6px;
  padding: 1px 6px;
  max-width: 100%;
  white-space: pre-wrap;
  overflow-wrap: anywhere;
  word-break: break-word;
}
.exp-agent-tool-details {
  margin-top: 6px;
}
.exp-agent-tool-details summary {
  cursor: pointer;
  font-size: 12px;
  color: #4b6384;
  user-select: none;
}
.exp-agent-tool.warn .exp-agent-tool-details summary {
  color: #8a5a00;
}
.exp-agent-tool-pre {
  margin: 6px 0 0;
  padding: 8px 10px;
  max-height: 240px;
  overflow: auto;
  background: #fff;
  border: 1px solid #e2e9f4;
  border-radius: 8px;
  font-size: 12px;
  line-height: 1.5;
  white-space: pre-wrap;
  overflow-wrap: anywhere;
  word-break: break-word;
}
.exp-agent-compaction {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 2px;
  margin: 10px 0 14px;
  padding: 5px 10px;
  border-top: 1px solid #e6edf5;
  border-bottom: 1px solid #e6edf5;
  color: #7e8ea3;
  font-size: 12px;
  text-align: center;
  overflow-wrap: anywhere;
}
.exp-agent-compaction small {
  color: #93a3b8;
  font-size: 11.5px;
}
.exp-agent-compaction-details {
  margin-top: 4px;
  max-width: 100%;
}
.exp-agent-compaction-details summary {
  cursor: pointer;
  font-size: 12px;
  color: #4b6384;
  user-select: none;
}
.exp-agent-compaction-pre {
  margin: 6px 0 0;
  padding: 8px 10px;
  max-height: 240px;
  overflow: auto;
  background: #fff;
  border: 1px solid #e2e9f4;
  border-radius: 8px;
  font-size: 12px;
  line-height: 1.5;
  white-space: pre-wrap;
  overflow-wrap: anywhere;
  word-break: break-word;
  text-align: left;
}
.exp-agent-status-line {
  margin: 8px 0 14px;
  padding: 6px 10px;
  text-align: center;
  color: #52657d;
  font-size: 12.5px;
  background: #f4f7fb;
  border-radius: 8px;
  white-space: pre-wrap;
  overflow-wrap: anywhere;
}
.exp-agent-composer {
  flex: 0 0 auto;
  margin-top: 10px;
  padding: 10px 12px;
  border: 1px solid #e2e9f4;
  border-radius: 12px;
  background: #fff;
}
.exp-agent-hint {
  display: block;
  font-size: 12px;
  color: #2f5adb;
}
.exp-agent-hint.off {
  color: #8a5a00;
}
.exp-agent-composer textarea {
  width: 100%;
  box-sizing: border-box;
  margin-top: 6px;
  border: 1px solid #cfdaea;
  border-radius: 10px;
  padding: 8px 10px;
  resize: vertical;
  min-height: 60px;
  background: #fbfdff;
}
.exp-agent-composer textarea:disabled {
  background: #f3f5f9;
  color: #8a99ad;
}
.exp-agent-composer-actions {
  margin-top: 6px;
}
.exp-agent-input-row { display: flex; align-items: flex-start; gap: 6px; }
.exp-agent-input-row textarea { flex: 1 1 auto; min-width: 0; }
.exp-agent-action-row { display: inline-flex; align-items: center; gap: 6px; }
.exp-agent-attach-btn { margin-top: 6px; }
.composer-attach-zone { border-radius: 10px; transition: background .15s, outline-color .15s; }
.composer-attach-zone.dragging { background: #eef4ff; outline: 2px dashed #8fb0e6; outline-offset: 2px; }
.composer-attachments { margin: 6px 0 0; }
.attach-uploading { display: inline-block; margin: 6px 0 0; color: #52657d; font-size: 12px; }
.attach-btn { flex: none; display: inline-flex; align-items: center; justify-content: center; width: 32px; height: 32px; border: 1px solid #d9e2ee; border-radius: 8px; background: #fff; color: #32588c; font-size: 16px; cursor: pointer; position: relative; }
.attach-btn:hover { background: #eef4ff; border-color: #b9cdf0; }
.attach-btn:focus-within { outline: 2px solid #8fb0e6; outline-offset: 1px; }
.attach-input { position: absolute; width: 1px; height: 1px; padding: 0; margin: -1px; overflow: hidden; clip: rect(0 0 0 0); border: 0; opacity: 0; }.exp-agent-send-error {
  margin: 6px 0 0;
  color: #b0322c;
  font-size: 12px;
  overflow-wrap: anywhere;
}

/* ---------- 运行信息面板 ---------- */

.exp-agent-info-toggle {
  margin-left: auto;
  border: 1px solid #d5e0f0;
  background: #f5f8fd;
  color: #33475f;
  border-radius: 8px;
  padding: 2px 9px;
  font-size: 12px;
  cursor: pointer;
}
.exp-agent-info-toggle:hover {
  background: #eaf1fc;
}
.exp-agent-caret {
  color: #7e8ea3;
}
.exp-agent-info {
  margin-top: 8px;
  padding: 10px 12px;
  padding-right: 4px;
  border: 1px solid #e2e9f4;
  border-radius: 10px;
  background: #fbfdff;
  max-height: 40vh;
  overflow-y: auto;
  overscroll-behavior: contain;
}
.exp-agent-info-sec + .exp-agent-info-sec {
  margin-top: 10px;
  padding-top: 10px;
  border-top: 1px dashed #e2e9f4;
}
.exp-agent-info-title {
  display: flex;
  align-items: center;
  gap: 8px;
  margin: 0 0 6px;
  font-size: 12.5px;
  font-weight: 600;
  color: #33475f;
}
.exp-agent-kv {
  display: grid;
  grid-template-columns: max-content minmax(0, 1fr);
  gap: 3px 12px;
  margin: 0;
  font-size: 12px;
}
.exp-agent-kv dt {
  color: #7e8ea3;
}
.exp-agent-kv dd {
  margin: 0;
  color: #33475f;
  overflow-wrap: anywhere;
  word-break: break-word;
}
.exp-agent-prompt {
  margin: 6px 0 0;
  max-height: 260px;
  overflow: auto;
  padding: 8px 10px;
  background: #fff;
  border: 1px solid #e2e9f4;
  border-radius: 8px;
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
  font-size: 12px;
  line-height: 1.5;
  color: #2c3e55;
  white-space: pre-wrap;
  overflow-wrap: anywhere;
  word-break: break-word;
}
.exp-agent-prompt-hint {
  display: block;
  margin: -2px 0 6px;
  font-size: 11.5px;
  color: #7e8ea3;
}
.exp-agent-prompt-sec {
  margin-top: 8px;
  padding: 8px 10px;
  border: 1px solid #e2e9f4;
  border-radius: 8px;
  background: #fff;
}
.exp-agent-prompt-sec-head {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 12.5px;
  color: #33475f;
}
.exp-agent-prompt-note {
  display: block;
  margin-top: 2px;
  font-size: 11.5px;
  color: #7e8ea3;
}
.exp-agent-prompt-inline-note {
  font-size: 11.5px;
  font-weight: 400;
  color: #7e8ea3;
}
.exp-agent-prompt-fields {
  display: grid;
  grid-template-columns: minmax(110px, max-content) minmax(0, 1fr);
  gap: 4px 12px;
  margin: 8px 0 0;
  font-size: 12px;
}
.exp-agent-prompt-fields dt {
  color: #33475f;
  font-weight: 600;
}
.exp-agent-prompt-field-note {
  display: block;
  font-weight: 400;
  font-size: 11px;
  color: #8a97a8;
}
.exp-agent-prompt-fields dd {
  margin: 0;
  color: #44576e;
  overflow-wrap: anywhere;
  word-break: break-word;
}
.exp-agent-prompt-field-details {
  margin-top: 4px;
}
.exp-agent-prompt-field-details summary,
.exp-agent-prompt-json summary {
  cursor: pointer;
  font-size: 11.5px;
  color: #2f5adb;
}
.exp-agent-prompt-json {
  margin-top: 8px;
}
.exp-agent-copy {
  margin-left: auto;
  border: 1px solid #d5e0f0;
  background: #f5f8fd;
  color: #2f5adb;
  border-radius: 7px;
  padding: 1px 8px;
  font-size: 11px;
  cursor: pointer;
}
.exp-agent-copy:hover {
  background: #eaf1fc;
}
.exp-agent-tools-toggle {
  margin-left: auto;
  border: 1px solid #e2e9f4;
  background: #f7faff;
  color: #2455cc;
  border-radius: 6px;
  padding: 1px 8px;
  font-size: 12px;
  cursor: pointer;
}
.exp-agent-tools-toggle:hover {
  background: #eef4ff;
}
.exp-agent-tools-source {
  display: block;
  margin-top: 4px;
  font-size: 11.5px;
  color: #8a6415;
}
.exp-agent-tools-preview {
  display: block;
  margin-top: 4px;
  color: #5a6b86;
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
  font-size: 12px;
  word-break: break-all;
}
.exp-agent-tools {
  list-style: none;
  margin: 0;
  padding: 0;
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.exp-agent-tool-item {
  border: 1px solid #e2e9f4;
  border-radius: 8px;
  background: #fff;
  padding: 7px 9px;
}
.exp-agent-tool-item-head {
  display: flex;
  align-items: baseline;
  gap: 8px;
  flex-wrap: wrap;
}
.exp-agent-tool-count { margin-left: 6px; color: #5b6b80; font-size: 12px; white-space: nowrap; }
.exp-agent-tool-name {
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
  font-size: 12px;
  color: #2455cc;
  background: #eef4ff;
  border-radius: 6px;
  padding: 1px 6px;
}
.exp-agent-tool-desc {
  font-size: 12px;
  color: #52657d;
  overflow-wrap: anywhere;
}
.exp-agent-tool-params {
  margin-top: 5px;
}
.exp-agent-tool-params summary {
  cursor: pointer;
  font-size: 11.5px;
  color: #4b6384;
  user-select: none;
}
.exp-agent-tool-params pre {
  margin: 5px 0 0;
  max-height: 200px;
  overflow: auto;
  padding: 7px 9px;
  background: #f8faff;
  border: 1px solid #e2e9f4;
  border-radius: 7px;
  font-size: 11.5px;
  line-height: 1.45;
  white-space: pre-wrap;
  overflow-wrap: anywhere;
  word-break: break-word;
}
.exp-agent-info-empty {
  font-size: 12px;
  color: #8a99ad;
}
.exp-agent-time {
  font-size: 11px;
  font-weight: 400;
  color: #93a3b8;
  white-space: nowrap;
}
.exp-agent-line {
  display: flex;
  align-items: flex-start;
  gap: 8px;
}
.exp-agent-line > .exp-agent-time {
  padding-top: 8px;
  flex: 0 0 auto;
}

/* ---------- 消息操作（查看 LLM 请求 / 编辑重发） ---------- */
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
.exp-agent-line-actions {
  flex: 0 0 auto;
  margin-top: 0;
  min-height: 0;
}
.streaming-llm-info {
  margin-inline-start: 8px;
  font-size: 11.5px;
  color: #32588c;
  background: #f3f7ff;
}
.exp-agent-running {
  flex: 0 0 auto;
  margin: 6px 0 0;
  padding: 4px 10px;
  border: 1px solid #d8e4fb;
  border-radius: 10px;
  background: #f3f7ff;
  font-size: 12px;
  color: #2c4670;
}
.exp-agent-running .who {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 4px;
  font-size: 12px;
  color: #2c4670;
}
.msg-edit {
  display: flex;
  flex-direction: column;
  gap: 6px;
  max-width: 100%;
  width: min(560px, 100%);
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
.msg.msg-coordinator {
  align-items: flex-start;
}
.msg.msg-coordinator .bubble {
  background: linear-gradient(180deg, #f3efff, #ece7ff);
  border-color: #d6ccf7;
  border-radius: 4px 16px 16px 16px;
}
.msg.msg-coordinator .who {
  color: #5b4bb7;
}
.msg.msg-coordinator .msg-actions {
  justify-content: flex-start;
}
.queued-chip.coordinator {
  background: #eef0ff;
  border-color: #cfd6ff;
  color: #3f4db3;
}
.queued-chip.coordinator.delivered {
  background: #edf4ff;
  border-color: #c8dafa;
  color: #2859b6;
}
.queued-chip.coordinator.acknowledged {
  background: #eaf8ef;
  border-color: #c5e8d2;
  color: #227a4a;
}
</style>
