<template>
  <teleport to="body">
    <div v-if="modelValue" class="report-overlay-wrap" data-testid="report-drawer">
      <div class="report-backdrop" @click="close" />
      <aside ref="panelRef" class="report-panel" @click="copyCodeFromClick">
        <div class="between" style="padding: 12px 20px; border-bottom: 1px solid #e6edf5; position: sticky; top: 0; background: #fff; z-index: 4">
          <div class="row">
            <small class="muted">实验研究报告 · 协调者 + 执行者 Agent 联合生成</small>
            <span v-if="report" class="tag gray">EXP-{{ report.header.serial }}</span>
          </div>
          <button class="small" data-testid="report-close" @click="close">关闭报告 ×</button>
        </div>

        <div v-if="loading" class="empty">加载实验报告中…</div>
        <div v-else-if="error" class="report-body">
          <div class="failure-box" role="alert">{{ error }}</div>
        </div>

        <div v-else-if="report" class="report-body">
          <div class="report-content">
          <div class="report-head">
            <div class="row">
              <span class="tag gray">EXP-{{ report.header.serial }}</span>
              <span :class="report.header.live ? 'tag run' : statusClass(report.header.status)">{{ report.header.live ? '运行中' : report.header.status }}</span>
              <span v-if="isReal" class="tag real report-mode-badge" data-testid="report-mode-badge">真实训练{{ remoteStatusSuffix }}</span>
              <span v-else-if="isSim" class="tag gray report-mode-badge" data-testid="report-sim-badge">模拟模式</span>
              <span class="tag gray">{{ report.experiment.kind_name }}</span>
              <span v-if="report.header.benchmark" class="tag best">{{ report.header.benchmark }}</span>
              <span v-if="report.experiment.warm" class="tag best">Recipe + Checkpoint</span>
            </div>
            <div class="report-actions">
              <button class="small" data-testid="open-progress-diagram" @click="progressOpen = true">进度详情图</button>
              <button class="small" data-testid="open-exp-agent" @click="agentOpen = true">Agent 过程</button>
              <button
                class="small"
                data-testid="report-export"
                :disabled="exporting || !report"
                :title="exporting ? '正在导出报告' : '导出报告为 Markdown'"
                @click="exportReport"
              >
                {{ exporting ? '导出中…' : '导出报告' }}
              </button>
              <details class="more-menu" data-testid="report-more-actions">
                <summary class="more-trigger" title="更多报告操作" aria-label="更多报告操作">更多 ⋯</summary>
                <div class="more-list" @click="closeMore">
                  <button class="small" data-testid="open-exp-ops" @click="opsOpen = true">运维</button>
                  <button
                    v-if="report.header.unstarted"
                    class="danger small"
                    data-testid="redispatch-exp"
                    :disabled="redispatching"
                    @click="openRedispatch"
                  >
                    {{ redispatching ? '重派中…' : '重派实验' }}
                  </button>
                </div>
              </details>
            </div>
            <h2>{{ report.project_name }} / {{ report.goal_name }}</h2>
            <small v-if="isReal">
              实验报告 · 开始时间 {{ report.header.time }} · {{ report.header.live ? '已运行 ' : '训练耗时 ' }}{{ report.header.duration }} · 来源 {{ report.header.parent_label }}
            </small>
            <small v-else-if="isSim">
              实验报告 · {{ report.header.time }}（模拟时间） · {{ report.header.live ? '预计耗时 ' : '模拟耗时 ' }}{{ report.header.duration }} · 来源 {{ report.header.parent_label }}
            </small>
            <small v-else>
              实验报告 · {{ report.header.time }} · {{ report.header.live ? '已运行 ' : '耗时 ' }}{{ report.header.duration }} · 来源 {{ report.header.parent_label }}
            </small>
          </div>

          <div v-if="exportError" class="failure-box" role="alert" data-testid="report-export-error" style="margin-top: 8px">
            {{ exportError }}
          </div>

          <div v-if="report.header.unstarted" class="failure-box" role="alert" data-testid="report-unstarted-note" style="margin-top: 8px">
            本次实验未启动（服务重启时尚未提交训练），没有训练过程与指标；可以重派一个实验继续研究。
          </div>
          <p style="margin: 10px 0 6px">
            <span class="author co">◈ 协调者 Agent</span> 任务书签发与复核　
            <span class="author ex">⚙ 执行者 Agent-{{ report.header.agent_slot }}</span> 执行与回报
          </p>
          <div class="report-lead">
            本报告由研究协调者与执行本次实验的执行者 Agent 共同生成：协调者负责背景、假设、目标、借鉴来源与复核结论；执行者 Agent 负责改动、运行信息、训练过程和实际效果。{{ isReal ? '所有数值与日志均来自远端真实训练。' : isSim ? '所有数值与路径均为后端确定性模拟数据。' : '报告内容以后端返回为准。' }}
          </div>

          <section v-if="report.conclusion" class="report-conclusion" data-testid="report-conclusion">
            <div class="report-conclusion-head">
              <h3>{{ report.conclusion.title || '结论速览' }}</h3>
              <small class="muted">一页看懂：假设是否被支持、是否采纳、可信度与下一步</small>
            </div>
            <p class="report-conclusion-line" data-testid="report-conclusion-line">{{ report.conclusion.one_line }}</p>
            <div class="report-conclusion-cards">
              <div
                v-for="(card, ci) in report.conclusion.cards || []"
                :key="ci"
                class="report-conclusion-card"
                :data-testid="'report-conclusion-card-' + ci"
              >
                <small>{{ card[0] }}</small>
                <b>{{ card[1] }}</b>
              </div>
            </div>
            <p v-if="report.conclusion.adopt" class="muted report-conclusion-adopt" data-testid="report-conclusion-adopt">
              <b>采纳结论：</b>{{ report.conclusion.adopt }}
            </p>
            <p
              v-if="report.conclusion.constraint_first"
              class="report-conclusion-constraint"
              :class="report.conclusion.constraint_first.ok ? 'ok-text' : 'error-text'"
              data-testid="report-conclusion-constraint"
            >
              <b>约束优先判定：</b>{{ report.conclusion.constraint_first.verdict }}（{{ report.conclusion.constraint_first.summary }}）
            </p>
          </section>

          <div class="metricrow">
            <template v-if="report.header.live">
              <div>
                <small>执行进度</small>
                <b>{{ report.experiment.progress }}%</b>
                <small>{{ report.experiment.stage }} · Agent-{{ report.header.agent_slot }}</small>
              </div>
            </template>
            <template v-else-if="report.header.metrics">
              <div v-for="(m, i) in report.metric_names" :key="i">
                <small>{{ m.split(' ')[0] }}</small>
                <b>{{ headerMetricValue(i) }}</b>
                <span :class="headerDeltaClass(i)">
                  {{ headerMetricDelta(i) }}
                </span>
                <small>相对来源</small>
              </div>
            </template>
            <template v-else>
              <div>
                <small>执行结果</small>
                <b>失败</b>
                <small>未产生有效指标</small>
              </div>
            </template>
          </div>

          <section v-if="reportConditions.length" data-testid="report-condition-section">
            <h3>目标条件核对</h3>
            <div class="scroll">
              <table data-testid="report-condition-table">
                <thead><tr><th>条件</th><th>要求</th><th>最佳实测</th><th>结果</th></tr></thead>
                <tbody>
                  <tr v-for="(r, i) in reportConditions" :key="r.id || i">
                    <td>{{ conditionName(r, metricDefs) }}</td>
                    <td>{{ conditionRequirement(r, metricDefs) }}</td>
                    <td>{{ formatConditionActualValue(r, metricDefs) }}</td>
                    <td><span :class="conditionStateClass(r)">{{ conditionIcon(r) }} {{ conditionStateText(r) }}</span></td>
                  </tr>
                </tbody>
              </table>
            </div>
          </section>

          <section v-if="reportTestRows.length" data-testid="report-test-metrics-section">
            <h3>按测试集指标</h3>
            <div class="scroll">
              <table data-testid="report-test-metrics-table">
                <thead>
                  <tr>
                    <th>测试集</th>
                    <th v-for="c in reportTestColumns" :key="c.key">{{ c.label || c.name || c.key }}</th>
                  </tr>
                </thead>
                <tbody>
                  <tr v-for="row in reportTestRows" :key="row.test">
                    <td>
                      {{ row.test }}
                      <span v-if="row.kind_label" class="tag gray" :data-testid="'report-test-kind-' + row.test">{{ row.kind_label }}</span>
                      <small v-if="derivedText(row.test)" class="muted derived-note" :data-testid="'report-test-derived-' + row.test">{{ derivedText(row.test) }}</small>
                    </td>
                    <td v-for="c in reportTestColumns" :key="c.key">{{ formatMetricValue(c, row.values[c.key]) }}</td>
                  </tr>
                </tbody>
              </table>
            </div>
          </section>

          <section v-for="sec in report.sections" :key="sec.key" :data-section="sec.key">
            <h3>
              {{ sec.title }}
              <span v-if="sec.author" class="author" :class="authorClass(sec.author)">{{ authorLabel(sec.author) }}</span>
            </h3>

            <template v-for="(b, bi) in sec.blocks" :key="bi">
              <p v-if="b.type === 'p'" :class="{ muted: b.muted }">{{ b.text }}</p>

              <ul v-else-if="b.type === 'list'">
                <li v-for="(it, ii) in b.items" :key="ii">{{ it }}</li>
              </ul>

              <div v-else-if="b.type === 'refs'">
                <div v-for="(r, ri) in b.items" :key="ri" class="refcard">
                  <div>
                    <b>{{ r.name }}</b>
                    <span :class="r.status === '基线' ? 'tag gray' : statusClass(r.status)">{{ r.status }}</span>
                    <span v-if="r.kind" class="tag gray">{{ r.kind }}</span>
                    <span v-if="r.is_parent && r.serial" class="tag best">主继承</span>
                  </div>
                  <div style="margin: 5px 0">{{ r.metrics_text }}</div>
                  <div><b>{{ r.is_parent ? '直接继承' : '借鉴成果' }}：</b>{{ r.borrow }}</div>
                  <div v-if="r.exp_id" style="margin-top: 4px">
                    <button class="small" :data-testid="'ref-exp-' + r.exp_id" @click="jumpTo(r.exp_id)">查看 {{ r.name }} 报告 →</button>
                  </div>
                </div>
              </div>

              <template v-else-if="b.type === 'diff'">
                <pre class="diff"><code><template v-for="(ln, li) in b.lines" :key="li"><span :class="ln.startsWith('+') ? 'add' : ln.startsWith('-') ? 'del' : ''">{{ ln + '\n' }}</span></template></code></pre>
                <div style="margin: -2px 0 8px">
                  <button class="primary small" data-testid="open-review" @click="emit('open-review', Number(currentId))">展开变更审阅 ↗</button>
                </div>
              </template>

              <div v-else-if="b.type === 'review'" class="review-block" data-testid="report-review-hint">
                <p v-if="b.text" style="margin: 0 0 6px">{{ b.text }}</p>
                <button class="primary small" data-testid="open-review" @click="emit('open-review', Number(currentId))">展开变更审阅 ↗</button>
              </div>

              <div v-else-if="b.type === 'md'" class="md-block" :data-testid="'report-md-' + bi">
                <h4 v-if="b.title">{{ b.title }}</h4>
                <div class="md-body" v-html="renderMd(b.text || '')"></div>
              </div>

              <div v-else-if="b.type === 'kv'">
                <details v-if="b.collapsible" class="report-detail" :data-testid="'report-detail-' + bi">
                  <summary>{{ b.title || b.collapse_note || '展开明细' }}（{{ (b.rows || []).length }} 项）</summary>
                  <div class="kv">
                    <div v-for="(row, rj) in b.rows" :key="rj">
                      <span>{{ row[0] }}</span><span>{{ row[1] }}</span>
                    </div>
                  </div>
                </details>
                <template v-else>
                  <h4 v-if="b.title">{{ b.title }}</h4>
                  <div class="kv">
                    <div v-for="(row, rj) in b.rows" :key="rj">
                      <span>{{ row[0] }}</span><span>{{ row[1] }}</span>
                    </div>
                  </div>
                </template>
              </div>

              <div v-else-if="b.type === 'table'">
                <details v-if="b.collapsible" class="report-detail" :data-testid="'report-detail-' + bi">
                  <summary>{{ b.title || b.collapse_note || '展开表格' }}（{{ (b.rows || []).length }} 行）</summary>
                  <div class="scroll">
                    <table>
                      <thead><tr><th v-for="(h, hi) in b.headers" :key="hi">{{ h }}</th></tr></thead>
                      <tbody>
                        <tr v-for="(row, rj) in b.rows" :key="rj">
                          <td v-for="(cell, ci) in row" :key="ci">{{ cell }}</td>
                        </tr>
                      </tbody>
                    </table>
                  </div>
                </details>
                <template v-else>
                  <h4 v-if="b.title">{{ b.title }}</h4>
                  <div class="scroll">
                    <table>
                      <thead><tr><th v-for="(h, hi) in b.headers" :key="hi">{{ h }}</th></tr></thead>
                      <tbody>
                        <tr v-for="(row, rj) in b.rows" :key="rj">
                          <td v-for="(cell, ci) in row" :key="ci">{{ cell }}</td>
                        </tr>
                      </tbody>
                    </table>
                  </div>
                </template>
              </div>

              <div v-else-if="b.type === 'code'">
                <h4 v-if="b.title">{{ b.title }}</h4>
                <pre class="diff"><code>{{ b.text }}</code></pre>
              </div>

              <div v-else-if="b.type === 'metrics_table'">
                <div class="scroll">
                  <table>
                    <thead><tr><th v-for="(h, hi) in b.headers" :key="hi">{{ h }}</th></tr></thead>
                    <tbody>
                      <tr v-for="(row, rj) in b.rows" :key="rj">
                        <td v-for="(cell, ci) in row.slice(0, 6)" :key="ci">
                          <span v-if="ci === 3" :class="row[6] ? 'delta up' : 'delta down'">{{ cell }}</span>
                          <span v-else-if="ci === 5 && cell !== '—'" :class="cell === '达标' ? 'tag best' : 'tag gray'">{{ cell }}</span>
                          <b v-else-if="ci === 2">{{ cell }}</b>
                          <template v-else>{{ cell }}</template>
                        </td>
                      </tr>
                    </tbody>
                  </table>
                </div>
              </div>

              <div v-else-if="b.type === 'curve'">
                <small>{{ b.metric }} · {{ isReal ? '训练曲线（真实指标）' : isSim ? '训练曲线（模拟）' : '训练曲线' }}</small>
                <svg :viewBox="`0 0 ${CURVE_W} ${CURVE_H}`" style="width: 100%; max-height: 180px; display: block; margin-top: 4px">
                  <line :x1="PAD_L" :y1="PAD_T" :x2="PAD_L" :y2="CURVE_H - PAD_B" stroke="#d8e2ee" />
                  <line :x1="PAD_L" :y1="CURVE_H - PAD_B" :x2="CURVE_W - PAD_R" :y2="CURVE_H - PAD_B" stroke="#d8e2ee" />
                  <text x="4" :y="PAD_T + 8" font-size="10" fill="#7a8aa0">{{ curveInfo(b).hi }}</text>
                  <text x="4" :y="CURVE_H - PAD_B" font-size="10" fill="#7a8aa0">{{ curveInfo(b).lo }}</text>
                  <text :x="PAD_L" :y="CURVE_H - 6" font-size="10" fill="#7a8aa0">{{ curveAxisLabel(b, false) }}</text>
                  <text :x="CURVE_W - PAD_R" :y="CURVE_H - 6" font-size="10" fill="#7a8aa0" text-anchor="end">{{ curveAxisLabel(b, true) }}</text>
                  <line v-if="curveInfo(b).targetY !== null" :x1="PAD_L" :x2="CURVE_W - PAD_R" :y1="curveInfo(b).targetY ?? 0" :y2="curveInfo(b).targetY ?? 0" stroke="#00a57d" stroke-dasharray="5 4" />
                  <text v-if="curveInfo(b).targetY !== null" :x="CURVE_W - PAD_R" :y="(curveInfo(b).targetY ?? 0) - 4" text-anchor="end" font-size="10" fill="#008568">目标 {{ b.target }}</text>
                  <polyline v-if="isSim" fill="none" stroke="#a9c0ea" stroke-width="1.6" stroke-dasharray="4 3" :points="curveInfo(b).trainPts" />
                  <polyline fill="none" stroke="#315ee7" stroke-width="2.2" :points="curveInfo(b).valPts" />
                </svg>
                <small v-if="isReal"><span style="color: #315ee7">━ 真实指标</span>　由 orbit_metrics.py 从训练输出中采集</small>
                <small v-else-if="isSim"><span style="color: #315ee7">━ 验证集</span>　<span style="color: #a9c0ea">┄ 训练集</span>　（确定性模拟曲线，仅示意收敛趋势）</small>
                <small v-else><span style="color: #315ee7">━ 指标曲线</span>　（报告未标注运行模式）</small>
              </div>

              <div v-else-if="b.type === 'progress'" class="progress-line">
                <span class="bar"><span :style="{ width: b.value + '%' }" /></span>
                <small>{{ b.stage }} · {{ b.value }}%<template v-if="b.note"> · {{ b.note }}</template></small>
              </div>

              <div v-else-if="b.type === 'failure'" class="failure-box">
                <b>{{ b.title }}</b> · 失败阶段：{{ b.stage }}
                <pre class="diff" style="margin-top: 8px"><code>{{ b.text }}</code></pre>
              </div>

              <div v-else-if="b.type === 'log'">
                <details v-if="b.collapsible" class="report-detail" :data-testid="'report-detail-' + bi">
                  <summary>{{ b.title || '训练日志' }}（{{ (b.lines || []).length }} 行）</summary>
                  <pre class="diff"><code>{{ b.lines.join('\n') }}</code></pre>
                </details>
                <template v-else>
                  <h4>{{ b.title }}</h4>
                  <pre class="diff"><code>{{ b.lines.join('\n') }}</code></pre>
                </template>
              </div>

              <div v-else-if="b.type === 'downstream'">
                <div v-if="b.items.length" class="row">
                  <button v-for="d in b.items" :key="d.exp_id" class="small" :data-testid="'downstream-exp-' + d.exp_id" @click="jumpTo(d.exp_id)">
                    EXP-{{ d.serial }} · {{ d.kind }}{{ d.live ? '（运行中）' : '' }}
                  </button>
                </div>
                <small v-if="b.total">共 {{ b.total }} 个后续实验直接继承或引用了本实验。</small>
                <small v-else>暂无后续实验引用本实验（实验刚完成或结果未被采纳）。</small>
              </div>

              <div v-else-if="b.type === 'agent_report'" class="agent-report" data-testid="agent-report-block">
                <h4 v-if="b.title">{{ b.title }}</h4>
                <small class="muted">模型 {{ b.model }} · {{ b.latency_ms }} ms · {{ b.created_at }}（真实模型生成{{ isSim ? '，与上方确定性模拟内容分开标注' : '' }}）</small>
                <p style="white-space: pre-wrap">{{ b.text }}</p>
                <p v-if="b.lesson"><b>写入知识库的经验：</b>{{ b.lesson }}</p>
                <p v-if="b.next_step" class="muted"><b>下一步建议：</b>{{ b.next_step }}</p>
              </div>

              <details v-else-if="b.type === 'prompt'" class="prompt-block" :data-testid="'report-prompt-' + bi">
                <summary>{{ b.title || 'Prompt 快照' }}</summary>
                <pre class="plain">{{ b.text }}</pre>
              </details>

              <div v-else-if="b.type === 'domain'" class="domain-block">
                <!-- 合成音频/几何样本仅在明确的模拟模式下展示；真实或模式未知时不展示合成示意 -->
                <template v-if="isSim">
                  <template v-if="b.domain === 1">
                    <h4>音频试听与对比（模拟合成示意，非真实模型输出）</h4>
                    <div class="domain-wave">
                      <canvas ref="waveCanvas" width="480" height="110" />
                    </div>
                    <div class="row">
                      <button class="small" data-testid="audio-play-noisy" @click="sound(true, true)">播放含噪样本（模拟合成）</button>
                      <button class="small" data-testid="audio-play-output" @click="sound(false, true)">播放本次输出（模拟合成）</button>
                      <small>波形为合成信号，仅用于演示声学实验的试听交互，非真实模型输出。</small>
                    </div>
                  </template>
                  <template v-else-if="b.domain === 0">
                    <h4>几何样本预览（模拟合成示意，非真实模型输出）</h4>
                    <svg viewBox="0 0 400 90" style="background: #102038; fill: white; max-width: 420px; width: 100%">
                      <circle cx="50" cy="45" r="28" />
                      <path d="M120 73L150 15L180 73Z M220 15h60v60h-60Z M322 35h19v-19h18v19h19v19h-19v19h-18v-19h-19Z" />
                    </svg>
                  </template>
                  <template v-else>
                    <h4>通用领域</h4>
                    <small class="muted">当前任务不属于内置的视觉 / 声学模板，数据、指标与日志按项目自定义信息展示，无专用样本预览。</small>
                  </template>
                </template>
                <template v-else>
                  <template v-if="b.domain === 1 || b.domain === 0">
                    <small class="muted" data-testid="domain-synthetic-hidden">报告未处于模拟模式，不展示合成音频 / 几何样本示意。</small>
                  </template>
                  <template v-else>
                    <h4>通用领域</h4>
                    <small class="muted">当前任务不属于内置的视觉 / 声学模板，数据、指标与日志按项目自定义信息展示，无专用样本预览。</small>
                  </template>
                </template>
              </div>
            </template>
          </section>

          <div class="between" style="margin-top: 14px">
            <small>报告快照 · EXP-{{ report.header.serial }} · 可点击文中的来源 / 后续实验链接继续追溯关系图谱</small>
            <button class="small" data-testid="report-close-bottom" @click="close">关闭报告</button>
          </div>
          </div>
          <nav v-if="tocItems.length" class="report-toc" data-testid="report-toc" aria-label="报告目录">
            <small class="muted">目录</small>
            <a
              v-for="it in tocItems"
              :key="it.key"
              :data-testid="'toc-' + it.key"
              role="button"
              tabindex="0"
              @click="jumpSection(it.key)"
              @keydown.enter.prevent="jumpSection(it.key)"
            >{{ it.title }}</a>
          </nav>
        </div>
      </aside>
    </div>
    <el-dialog
      v-model="redispatchOpen"
      title="重派实验"
      width="440px"
      append-to-body
      destroy-on-close
    >
      <div class="redispatch-body" data-testid="redispatch-dialog">
        <p>将重新派发本次实验（原实验未启动，不会丢失训练结果）。</p>
        <p class="muted">重派会占用一个空闲槽位，并立即开始新一轮实验。</p>
      </div>
      <template #footer>
        <div class="dialog-actions">
          <button class="small" data-testid="redispatch-cancel" :disabled="redispatching" @click="redispatchOpen = false">取消</button>
          <button class="danger" data-testid="redispatch-confirm" :disabled="redispatching" @click="confirmRedispatch">
            {{ redispatching ? '重派中…' : '重派实验' }}
          </button>
        </div>
      </template>
    </el-dialog>

    <ExperimentOpsDialog v-model="opsOpen" :experiment-id="currentId" :serial="report?.header?.serial ?? null" />
    <ExperimentAgentDialog
      v-model="agentOpen"
      :experiment-id="currentId"
      :serial="report?.header?.serial ?? null"
    />
    <ExperimentProgressModal
      v-model="progressOpen"
      :experiment-id="currentId"
      :serial="report?.header?.serial ?? null"
    />
  </teleport>
</template>

<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, ref, watch } from 'vue'
import { ElMessage } from 'element-plus/es/components/message/index'
import { api, exportExperimentReport } from '../api/client'
import { usePolling, type PollingController } from '../utils/usePolling'
import { downloadTextFile } from '../utils/download'
import { copyCodeFromClick } from '../utils/clipboard'
import type { ReportBlock, ReportData } from '../api/types'
import ExperimentAgentDialog from './ExperimentAgentDialog.vue'
import ExperimentOpsDialog from './ExperimentOpsDialog.vue'
import ExperimentProgressModal from './ExperimentProgressModal.vue'
import { errText, remoteStatusLabel, statusClass, testKind, testKindLabel } from '../utils/format'
import { renderMarkdown } from '../utils/markdown'
import {
  conditionIcon,
  conditionName,
  conditionRequirement,
  conditionStateClass,
  conditionStateText,
  formatConditionActualValue,
  formatMetricDelta,
  formatMetricText,
  formatMetricValue,
  metricDeltaClass,
} from '../utils/metricFormat'

const props = defineProps<{ modelValue: boolean; experimentId: number | null; metricDefs?: any[] }>()
const emit = defineEmits<{
  (e: 'update:modelValue', v: boolean): void
  (e: 'open-review', expId: number): void
  (e: 'redispatch', expId: number): void
}>()
const redispatching = ref(false)

const report = ref<ReportData | null>(null)
const loading = ref(false)
const exporting = ref(false)
const exportError = ref('')
let exportSeq = 0
/** 报告加载请求序号：主动打开 / 轮询静默刷新共用，旧响应返回时不再覆盖（防跨实验竞态） */
let loadSeq = 0
/** live 报告轮询控制器与间隔：与项目里其他实时面板（usePolling 默认值）对齐，5 秒 */
let livePoller: PollingController | null = null
const REPORT_LIVE_POLL_INTERVAL = 5000

// 指标定义：优先使用外部传入（目标/项目），其次报告 DTO 自带；都没有时按 legacy 格式显示
const metricDefs = computed<any[]>(() => {
  if (Array.isArray(props.metricDefs) && props.metricDefs.length) return props.metricDefs
  const r: any = report.value
  if (Array.isArray(r?.metric_defs) && r.metric_defs.length) return r.metric_defs
  return []
})

function defAt(i: number): any | undefined {
  return metricDefs.value[i]
}

function headerMetricValue(i: number): string {
  return formatMetricText(defAt(i), report.value?.header.metrics?.[i], { domain: report.value?.domain ?? 0, index: i })
}

/** 实验值与来源值任一未测量时返回 null，变化量显示「—」而不是按 0 计算 */
function headerDeltaValue(i: number): number | null {
  const cur = report.value?.header.metrics?.[i]
  const prev = report.value?.header.prev?.[i]
  if (cur === null || cur === undefined || prev === null || prev === undefined) return null
  const c = Number(cur)
  const p = Number(prev)
  if (!Number.isFinite(c) || !Number.isFinite(p)) return null
  return c - p
}

function headerMetricDelta(i: number): string {
  const delta = headerDeltaValue(i)
  if (delta === null) return '—'
  return formatMetricDelta(defAt(i), delta, { domain: report.value?.domain ?? 0, index: i })
}

function headerDeltaClass(i: number): string {
  const delta = headerDeltaValue(i)
  if (delta === null) return 'delta'
  return metricDeltaClass(defAt(i), delta, { domain: report.value?.domain ?? 0, index: i })
}

const reportAny = computed<any>(() => (report.value as any) || {})

// 报告 DTO 中若带目标条件核对结果 / 按测试集指标则展示；legacy 报告无这些字段时不渲染
const reportConditions = computed<any[]>(() => {
  const r = reportAny.value
  const cr = r.condition_results ?? r.experiment?.condition_results ?? r.header?.condition_results
  return Array.isArray(cr) ? cr : []
})

const reportTestMetrics = computed<Record<string, Record<string, number>>>(() => {
  const r = reportAny.value
  const tm = r.test_metrics ?? r.best_test_metrics ?? r.experiment?.test_metrics ?? r.header?.test_metrics
  return tm && typeof tm === 'object' && !Array.isArray(tm) ? tm : {}
})

const reportDerived = computed<Record<string, any>>(() => {
  const raw = (reportAny.value as any)?.derived_test_metrics
  return raw && typeof raw === 'object' && !Array.isArray(raw) ? raw : {}
})

function derivedText(testName: string): string {
  const d = reportDerived.value[testName]
  if (!d || typeof d !== 'object') return ''
  const parts: string[] = []
  if (typeof d.false_wake_per_hour === 'number') parts.push(`FA ${Number(d.false_wake_per_hour).toFixed(2)} 次/小时`)
  if (Array.isArray(d.wake_rate_ci) && d.wake_rate_ci.length === 2) {
    parts.push(`95% CI [${Number(d.wake_rate_ci[0]).toFixed(2)}%, ${Number(d.wake_rate_ci[1]).toFixed(2)}%]`)
  }
  return parts.join(' · ')
}

const reportTestRows = computed(() =>
  Object.entries(reportTestMetrics.value).map(([test, values]) => {
    const tests: any[] = Array.isArray((reportAny.value as any)?.tests) ? (reportAny.value as any).tests : []
    const item = tests.find((t: any) => Array.isArray(t) && String(t[0]) === test)
    const kind = item ? testKind(item) : ''
    return {
      test,
      kind,
      kind_label: kind ? testKindLabel(kind) : '',
      values: values || {},
    }
  }),
)

const reportTestColumns = computed<any[]>(() => {
  const defs = metricDefs.value
  const withTm = defs.filter((d: any) => d && d.test_metric)
  const cols: any[] = withTm.length ? withTm.slice() : defs.slice()
  const covered = new Set(cols.map((d: any) => d.key))
  const keys = new Set<string>()
  for (const row of reportTestRows.value) Object.keys(row.values || {}).forEach((k) => keys.add(k))
  for (const k of keys) {
    if (covered.has(k)) continue
    const existing = defs.find((d: any) => d && d.key === k)
    cols.push(existing || { key: k, label: k, name: k, format: 'number', decimals: 2 })
    covered.add(k)
  }
  return cols
})

// 运行模式：顶层 mode 优先，缺省时兼容 experiment.mode；只有明确 mode=sim 才按模拟展示，缺失按未知处理
const isReal = computed(() => report.value?.mode === 'real' || report.value?.experiment?.mode === 'real')
const isSim = computed(() => !isReal.value && (report.value?.mode === 'sim' || report.value?.experiment?.mode === 'sim'))
const remoteStatusSuffix = computed(() => {
  if (!isReal.value) return ''
  const label = remoteStatusLabel(report.value?.experiment?.remote_status, report.value?.experiment?.remote_exit)
  return label ? ` · ${label}` : ''
})
const error = ref('')
const currentId = ref<number | null>(props.experimentId)
const agentOpen = ref(false)
const opsOpen = ref(false)
const progressOpen = ref(false)
const panelRef = ref<HTMLElement | null>(null)
const redispatchOpen = ref(false)

function renderMd(text: string): string {
  return renderMarkdown(text)
}

const tocItems = computed(() => {
  const data: any = report.value
  const sections = Array.isArray(data?.sections) ? data.sections : []
  return sections
    .filter((s: any) => s && s.key && s.title)
    .map((s: any) => ({ key: String(s.key), title: String(s.title) }))
})

function jumpSection(key: string) {
  const host = panelRef.value
  if (!host) return
  const el = host.querySelector(`[data-section="${key}"]`) as HTMLElement | null
  el?.scrollIntoView({ behavior: 'smooth', block: 'start' })
}
const waveCanvas = ref<HTMLCanvasElement | null>(null)
const CURVE_W = 560
const CURVE_H = 140
const PAD_L = 46
const PAD_R = 12
const PAD_T = 12
const PAD_B = 22
let audioCtx: AudioContext | null = null

watch(
  () => [props.modelValue, props.experimentId],
  ([open, id]) => {
    if (open && id) {
      currentId.value = Number(id)
      stopLivePolling()
      load()
    }
  },
  { immediate: true },
)

// 报告抽屉关闭时一并关闭执行者 Agent 过程对话框，避免残留弹窗
watch(
  () => props.modelValue,
  (open) => {
    if (!open) {
      agentOpen.value = false
      invalidateExport()
      stopLivePolling()
    }
  },
)

// 运行中（live）报告：抽屉打开期间轮询静默刷新，实验结束后切换为终态报告并停止轮询
function stopLivePolling() {
  livePoller?.stop()
  livePoller = null
}

function syncLivePolling() {
  const live = report.value?.header?.live === true
  if (!props.modelValue || !currentId.value || !live) {
    stopLivePolling()
    return
  }
  if (livePoller?.isRunning()) return
  livePoller = usePolling(
    async () => {
      if (!props.modelValue || document.hidden) return
      await load({ silent: true })
    },
    { interval: REPORT_LIVE_POLL_INTERVAL, immediate: false },
  )
  livePoller.start()
}

async function load(opts: { silent?: boolean } = {}) {
  if (!currentId.value) return
  const silent = opts.silent === true
  // 静默刷新与主动加载共用同一请求序号：旧响应返回时不覆盖后续加载/新实验
  const seq = ++loadSeq
  const id = Number(currentId.value)
  if (!silent) {
    invalidateExport()
    loading.value = true
    error.value = ''
  }
  try {
    const data = await api.get<ReportData>(`/experiments/${id}/report`)
    if (seq !== loadSeq || !props.modelValue || Number(currentId.value) !== id) return
    report.value = data
    if (!silent) {
      if (panelRef.value) panelRef.value.scrollTop = 0
      await nextTick()
      const hasAudio = (report.value?.sections || []).some((s) => (s.blocks || []).some((b) => b.type === 'domain' && b.domain === 1))
      // 仅模拟模式绘制合成波形（不播放音频）；真实/未知模式不触碰合成音频
      if (hasAudio && isSim.value) sound(true, false)
    } else {
      await nextTick()
    }
    // live 报告继续轮询；终态报告刷新后即停止（每轮 tick 结束后由 usePolling 决定是否排下一次）
    if (report.value?.header?.live !== true) stopLivePolling()
    else syncLivePolling()
  } catch (e) {
    if (seq !== loadSeq || !props.modelValue || Number(currentId.value) !== id) return
    if (!silent) error.value = errText(e)
  } finally {
    if (!silent) loading.value = false
  }
}

/** 作废进行中的导出请求，并清空导出错误（切换实验 / 重新加载 / 关闭抽屉时调用） */
function invalidateExport() {
  exportSeq++
  exporting.value = false
  exportError.value = ''
}

async function exportReport() {
  if (exporting.value) return
  const id = Number(currentId.value)
  if (!report.value || !Number.isFinite(id) || id <= 0) return
  const seq = ++exportSeq
  exporting.value = true
  exportError.value = ''
  try {
    const res = await exportExperimentReport(id)
    if (seq !== exportSeq || !props.modelValue || Number(currentId.value) !== id) return
    const content = res?.content
    if (typeof content !== 'string' || !content.trim()) {
      exportError.value = '导出结果为空'
      return
    }
    downloadTextFile(res.filename || 'experiment-report.md', content)
    ElMessage.success('已导出报告')
  } catch (e) {
    if (seq !== exportSeq || !props.modelValue || Number(currentId.value) !== id) return
    exportError.value = errText(e)
  } finally {
    if (seq === exportSeq) exporting.value = false
  }
}

async function redispatch() {
  if (!props.experimentId) return
  redispatching.value = true
  try {
    await api.post(`/experiments/${props.experimentId}/redispatch`, {})
    ElMessage.success('已重派实验，新实验已开始')
    emit('update:modelValue', false)
    emit('redispatch', Number(props.experimentId))
  } catch (e) {
    ElMessage.error(errText(e))
  } finally {
    redispatching.value = false
  }
}

/** 重派：打开与系统风格一致的确认弹窗 */
function openRedispatch() {
  redispatchOpen.value = true
}

/** 弹窗确认后才调用接口 */
async function confirmRedispatch() {
  redispatchOpen.value = false
  await redispatch()
}

/** 收进「更多 ⋯」的低频操作点击后自动收起菜单 */
function closeMore(e: MouseEvent) {
  const d = (e.currentTarget as HTMLElement | null)?.closest('details') as HTMLDetailsElement | null
  if (d) d.open = false
}

function close() {
  invalidateExport()
  emit('update:modelValue', false)
}

function jumpTo(expId: number | null | undefined) {
  if (!expId) return
  currentId.value = expId
  load()
}

// 组件卸载时停止 live 轮询（usePolling 自带 onScopeDispose，这里兜底置空引用）
onBeforeUnmount(() => {
  stopLivePolling()
})

function authorClass(author: string) {
  return author === 'coordinator' ? 'co' : author === 'executor' ? 'ex' : 'ver'
}

function authorLabel(author: string) {
  return author === 'coordinator' ? '◈ 协调者 Agent' : author === 'executor' ? '⚙ 执行者 Agent' : '◈ 协调者复核'
}

function curveAxisLabel(b: ReportBlock, end: boolean): string {
  const unit = String(b?.x_unit || 'epoch')
  const pts: any[] = Array.isArray(b?.points) ? b.points : []
  if (!pts.length) return `${unit} ${end ? 0 : 1}`
  const p = end ? pts[pts.length - 1] : pts[0]
  const raw = p && typeof p === 'object' ? (p.x ?? p.epoch) : undefined
  const n = Number(raw)
  const value = Number.isFinite(n) ? Math.round(n * 100) / 100 : (end ? pts.length : 1)
  return `${unit} ${value}`
}

function curveInfo(b: ReportBlock) {
  const pts: { val: number; train?: number | null }[] = b.points || []
  // 真实模式只使用真实指标值，不用 p.train ?? p.val 补出训练集曲线；模拟模式才按旧逻辑绘制双曲线
  const useTrain = isSim.value
  const values = pts.flatMap((p) => (useTrain && p.train !== null && p.train !== undefined ? [p.val, Number(p.train)] : [p.val]))
  if (b.target !== null && b.target !== undefined) values.push(Number(b.target))
  const hi = Math.max(...values) * 1.012
  const lo = Math.min(...values) * 0.985
  const x = (i: number) => PAD_L + ((CURVE_W - PAD_L - PAD_R) * i) / Math.max(1, pts.length - 1)
  const y = (v: number) => CURVE_H - PAD_B - ((CURVE_H - PAD_T - PAD_B) * (v - lo)) / (hi - lo || 1)
  const valPts = pts.map((p, i) => `${x(i).toFixed(1)},${y(p.val).toFixed(1)}`).join(' ')
  const trainPts = useTrain
    ? pts.map((p, i) => `${x(i).toFixed(1)},${y(p.train ?? p.val).toFixed(1)}`).join(' ')
    : ''
  const targetVal = b.target
  const targetY = targetVal !== null && targetVal !== undefined && Number(targetVal) <= hi && Number(targetVal) >= lo ? y(Number(targetVal)) : null
  return { hi: hi.toFixed(1), lo: lo.toFixed(1), valPts, trainPts, targetY }
}

function sound(noise: boolean, play = true) {
  const raw: any = waveCanvas.value
  const c: HTMLCanvasElement | null = Array.isArray(raw) ? raw[raw.length - 1] : raw
  const el = c || document.querySelector<HTMLCanvasElement>('.report-overlay-wrap .domain-wave canvas')
  if (!el) return
  const ctx = el.getContext('2d')
  if (!ctx) return
  ctx.clearRect(0, 0, 480, 110)
  const data = new Float32Array(32000)
  for (let j = 0; j < data.length; j++) {
    data[j] = Math.sin(j * 0.12) * Math.sin(j * 0.0004) * 0.48 + (noise ? Math.sin(j * 12.9898) * 0.5 * 0.35 : 0)
  }
  ctx.fillStyle = '#4266da'
  for (let j = 0; j < 480; j++) {
    const a = Math.abs(data[j * 65]) * 78
    ctx.fillRect(j, 55 - a, 1, a * 2)
  }
  if (play) {
    try {
      audioCtx?.close()
      audioCtx = new AudioContext()
      const buffer = audioCtx.createBuffer(1, data.length, 16000)
      buffer.copyToChannel(data, 0)
      const src = audioCtx.createBufferSource()
      src.buffer = buffer
      src.connect(audioCtx.destination)
      src.start()
    } catch {
      /* audio optional in headless environments */
    }
  }
}
</script>

<style scoped>
.report-conclusion {
  margin: 10px 0 12px;
  padding: 10px 12px;
  border: 1px solid #c9dbf5;
  border-radius: 10px;
  background: linear-gradient(180deg, #f7faff, #eef4ff);
}
.report-conclusion-head { display: flex; align-items: baseline; justify-content: space-between; gap: 10px; flex-wrap: wrap; }
.report-conclusion-head h3 { margin: 0; font-size: 14px; color: #17304f; }
.report-conclusion-line { margin: 6px 0 8px; font-size: 13px; line-height: 1.55; color: #243a56; font-weight: 500; }
.report-conclusion-cards { display: grid; grid-template-columns: repeat(auto-fit, minmax(190px, 1fr)); gap: 6px; }
.report-conclusion-card { display: flex; flex-direction: column; gap: 2px; padding: 6px 8px; border: 1px solid #dce7f6; border-radius: 7px; background: #fff; min-width: 0; }
.report-conclusion-card small { color: #6b7f97; font-size: 11px; }
.report-conclusion-card b { font-size: 12px; color: #1f334d; overflow-wrap: anywhere; }
.report-conclusion-adopt { margin: 8px 0 0; font-size: 12px; }
.report-detail { margin: 6px 0; border: 1px solid #e3eaf4; border-radius: 8px; padding: 4px 8px; background: #fbfdff; }
.report-detail > summary { cursor: pointer; font-size: 12.5px; font-weight: 600; color: #33475f; padding: 3px 0; user-select: none; }
.report-detail[open] > summary { margin-bottom: 4px; }
.report-detail .kv { margin-top: 2px; }
.redispatch-body p {
  margin: 4px 0;
  font-size: 13.5px;
  line-height: 1.6;
}
.dialog-actions {
  display: flex;
  justify-content: flex-end;
  gap: 8px;
}
.report-body {
  display: flex;
  gap: 16px;
  align-items: flex-start;
}
.report-content {
  flex: 1;
  min-width: 0;
}
.report-toc {
  position: sticky;
  top: 56px;
  align-self: flex-start;
  flex: none;
  width: 200px;
  max-height: calc(100vh - 90px);
  overflow: auto;
  display: flex;
  flex-direction: column;
  gap: 4px;
  padding: 10px 10px;
  border: 1px solid #e3eaf4;
  border-radius: 10px;
  background: #fbfcff;
}
.report-toc small {
  margin-bottom: 2px;
}
.report-toc a {
  color: #295ac9;
  font-size: 12.5px;
  line-height: 1.5;
  cursor: pointer;
  padding: 2px 0;
  border-radius: 4px;
  white-space: normal;
  overflow-wrap: anywhere;
  word-break: break-word;
}
.report-toc a:hover {
  color: #1d47a8;
  background: #eef4ff;
}
@media (max-width: 720px) {
  .report-toc {
    width: 132px;
    padding: 8px 6px;
  }
}
.review-block { margin: 8px 0 10px; }
.md-block h4 {
  margin: 8px 0 4px;
  font-size: 13.5px;
}
.md-body {
  font-size: 13.5px;
  line-height: 1.7;
  word-break: break-word;
}
.md-body :deep(p) {
  margin: 4px 0;
}
.md-body :deep(ul),
.md-body :deep(ol) {
  padding-left: 20px;
  margin: 4px 0;
}
.md-body :deep(code) {
  background: #f2f6fc;
  border-radius: 4px;
  padding: 1px 4px;
  font-size: 12.5px;
}
.md-body :deep(pre) {
  background: #f6f9fd;
  border: 1px solid #e3eaf4;
  border-radius: 8px;
  padding: 8px 10px;
  overflow: auto;
}
.md-body :deep(blockquote) {
  margin: 6px 0;
  padding: 2px 10px;
  border-left: 3px solid #cdddf6;
  color: #51627c;
}
.more-menu { position: relative; }
.more-trigger {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  list-style: none;
  cursor: pointer;
  padding: 3px 8px;
  border: 1px solid #d7e0ec;
  border-radius: 9px;
  font-size: 12px;
  color: #667890;
  background: #fff;
  user-select: none;
}
.more-trigger::-webkit-details-marker { display: none; }
.more-trigger:hover { background: #eef3ff; color: #2455cc; border-color: #c5d6f7; }
.more-menu[open] .more-trigger { background: #eef3ff; color: #2455cc; border-color: #c5d6f7; }
.more-list {
  position: absolute;
  right: 0;
  top: calc(100% + 4px);
  z-index: 6;
  display: flex;
  flex-direction: column;
  align-items: stretch;
  gap: 4px;
  min-width: 140px;
  padding: 6px;
  background: #fff;
  border: 1px solid #dde6f2;
  border-radius: 10px;
  box-shadow: 0 8px 24px -10px rgba(23, 43, 77, .35);
}
.more-list button { text-align: left; white-space: nowrap; }
</style>
