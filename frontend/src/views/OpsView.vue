<template>
  <div class="ops-view">
    <h1>运维平台</h1>
    <p class="muted ops-subtitle">审计平台后台自动执行的操作：战略生成、实验调度、评估与数据繁衍等，仅管理员可见。</p>

    <div class="row tabs ops-tabs">
      <button
        v-for="t in tabs"
        :key="t.key"
        :class="{ on: tab === t.key }"
        :data-testid="'ops-tab-' + t.key"
        @click="switchTab(t.key)"
      >
        {{ t.label }}
      </button>
    </div>
    <hr />

    <!-- 后台活动审计 -->
    <template v-if="tab === 'background'">
      <section class="panel">
        <div class="between">
          <h2 style="margin: 0">后台活动审计</h2>
          <span class="tag gray">每页 {{ PAGE_SIZE }} 条</span>
        </div>

        <div class="form-grid ops-filters">
          <label>
            类别
            <select v-model="filters.category" data-testid="ops-filter-category" @change="applyFilters">
              <option value="">全部类别</option>
              <option v-for="c in categories" :key="c.key" :value="c.key">{{ c.label }}</option>
            </select>
          </label>
          <label>
            状态
            <select v-model="filters.status" data-testid="ops-filter-status" @change="applyFilters">
              <option value="">全部状态</option>
              <option v-for="s in statuses" :key="s.key" :value="s.key">{{ s.label }}</option>
            </select>
          </label>
          <label>
            项目 ID
            <input v-model="filters.projectId" type="number" min="1" placeholder="如 2" data-testid="ops-filter-project" @keyup.enter="applyFilters" />
          </label>
          <label>
            目标 ID
            <input v-model="filters.goalId" type="number" min="1" placeholder="如 3" data-testid="ops-filter-goal" @keyup.enter="applyFilters" />
          </label>
          <label>
            关键词
            <input v-model="filters.q" type="text" placeholder="搜索摘要或动作" data-testid="ops-filter-q" @keyup.enter="applyFilters" />
          </label>
        </div>

        <div class="row ops-actions">
          <button class="primary" data-testid="ops-search" :disabled="loading" @click="applyFilters">查询</button>
          <button data-testid="ops-reset" :disabled="loading" @click="resetFilters">重置</button>
          <button data-testid="ops-refresh" :disabled="loading" @click="loadEvents">刷新</button>
          <label class="ops-check">
            <input v-model="autoRefresh" type="checkbox" data-testid="ops-auto-refresh" />
            自动刷新（15 秒）
          </label>
        </div>

        <p v-if="error" class="failure-box" role="alert" data-testid="ops-error">{{ error }}</p>

        <div class="between ops-pager">
          <span class="muted" data-testid="ops-total">{{ totalText }}</span>
          <div class="row">
            <button class="small" data-testid="ops-prev" :disabled="offset <= 0 || loading" @click="prevPage">上一页</button>
            <span class="small muted" data-testid="ops-page">{{ pageText }}</span>
            <button class="small" data-testid="ops-next" :disabled="!hasNext || loading" @click="nextPage">下一页</button>
          </div>
        </div>

        <p v-if="loading && !events.length" class="empty" data-testid="ops-loading">加载中…</p>
        <p v-else-if="!events.length && !error" class="empty" data-testid="ops-empty">暂无符合条件的后台活动记录</p>
        <div v-else class="scroll" style="margin-top: 8px">
          <table data-testid="ops-events-table">
            <thead>
              <tr>
                <th>时间</th><th>类别</th><th>动作</th><th>摘要</th><th>状态</th><th>来源</th><th>关联</th><th>详情</th>
              </tr>
            </thead>
            <tbody>
              <template v-for="ev in events" :key="ev.id">
                <tr class="ops-event-row" data-testid="ops-event-row">
                  <td class="ops-nowrap">{{ ev.created_at }}</td>
                  <td><span class="tag gray">{{ categoryLabel(ev) }}</span></td>
                  <td><code class="code-inline">{{ ev.action || '—' }}</code></td>
                  <td class="ops-summary">{{ ev.summary || '—' }}</td>
                  <td>
                    <span class="tag" :class="statusTagClass(ev.status)" :data-testid="'ops-event-status-' + ev.id">{{ ev.status_label || statusLabel(ev.status) }}</span>
                  </td>
                  <td>{{ ev.actor_label || ev.actor || '—' }}</td>
                  <td class="ops-related">{{ relatedText(ev) }}</td>
                  <td>
                    <button
                      v-if="hasDetail(ev.detail)"
                      class="small"
                      :data-testid="'ops-event-toggle-' + ev.id"
                      @click="toggleDetail(ev.id)"
                    >
                      {{ expanded.has(ev.id) ? '收起' : '展开' }}
                    </button>
                    <span v-else class="muted">—</span>
                  </td>
                </tr>
                <tr v-if="hasDetail(ev.detail) && expanded.has(ev.id)" class="ops-detail-row">
                  <td colspan="8">
                    <pre class="plain" data-testid="ops-event-detail">{{ prettyDetail(ev.detail) }}</pre>
                  </td>
                </tr>
              </template>
            </tbody>
          </table>
        </div>
      </section>
    </template>

    <!-- 运维概览 -->
    <template v-if="tab === 'overview'">
      <div class="between">
        <p class="muted" style="margin: 0">平台运行状态与最近 24 小时后台活动汇总。</p>
        <button class="small" data-testid="ops-overview-refresh" :disabled="overviewLoading" @click="loadOverview">刷新</button>
      </div>
      <p v-if="overviewError" class="failure-box" role="alert" data-testid="ops-overview-error">{{ overviewError }}</p>
      <p v-if="overviewLoading && !overview" class="empty" data-testid="ops-overview-loading">加载中…</p>

      <template v-if="overview">
        <div class="stats ops-stats">
          <div>
            <small class="muted">运行中实验</small>
            <b data-testid="ops-count-running-experiments">{{ overview.counts.running_experiments }}</b>
          </div>
          <div>
            <small class="muted">活跃目标</small>
            <b data-testid="ops-count-active-goals">{{ overview.counts.active_goals }}</b>
          </div>
          <div>
            <small class="muted">运行中繁衍任务</small>
            <b data-testid="ops-count-running-breeding">{{ overview.counts.running_breeding }}</b>
          </div>
          <div>
            <small class="muted">24 小时事件</small>
            <b data-testid="ops-count-events-24h">{{ overview.counts.events_24h }}</b>
          </div>
          <div>
            <small class="muted">24 小时失败</small>
            <b data-testid="ops-count-errors-24h" :class="{ 'ops-count-bad': overview.counts.errors_24h > 0 }">{{ overview.counts.errors_24h }}</b>
          </div>
        </div>

        <section class="panel">
          <div class="between">
            <h2 style="margin: 0">服务信息</h2>
            <span class="tag" :class="overview.server.sim_autostart ? 'run' : 'gray'">
              模拟自动启动：{{ overview.server.sim_autostart ? '开启' : '关闭' }}
            </span>
          </div>
          <div class="kv" data-testid="ops-server-info" style="margin-top: 8px">
            <div><span>启动时间</span><span>{{ overview.server.started_at || '—' }}</span></div>
            <div><span>已运行</span><span data-testid="ops-server-uptime">{{ fmtUptime(overview.server.uptime_seconds) }}</span></div>
            <div><span>生成时间</span><span>{{ overview.server.generated_at || '—' }}</span></div>
            <div><span>调度间隔</span><span>{{ overview.server.tick_seconds }} 秒</span></div>
            <div><span>自动启动</span><span>{{ overview.server.sim_autostart ? '开启' : '关闭' }}</span></div>
          </div>
        </section>

        <section class="panel">
          <h2 style="margin-top: 0">类别分布 <small class="muted ops-h2-sub">最近 24 小时</small></h2>
          <div class="scroll">
            <table data-testid="ops-category-counts">
              <thead><tr><th>类别</th><th>事件数</th><th>失败数</th></tr></thead>
              <tbody>
                <tr v-for="c in overview.categories" :key="c.key" :data-testid="'ops-category-row-' + c.key">
                  <td>{{ c.label || c.key }}</td>
                  <td>{{ c.count_24h }}</td>
                  <td><span class="tag" :class="c.error_count_24h > 0 ? 'fail' : 'gray'">{{ c.error_count_24h }}</span></td>
                </tr>
                <tr v-if="!overview.categories.length"><td colspan="3" class="muted">暂无类别统计</td></tr>
              </tbody>
            </table>
          </div>
        </section>

        <section class="panel" data-testid="ops-background-jobs">
          <div class="between">
            <h2 style="margin: 0">正在运行的后台任务</h2>
            <span class="tag gray">{{ overview.background_jobs.length }} 个</span>
          </div>
          <div v-if="overview.background_jobs.length" class="scroll" style="margin-top: 8px">
            <table data-testid="ops-background-jobs-table">
              <thead><tr><th>类型</th><th>项目</th><th>目标</th><th>状态</th><th>已运行</th></tr></thead>
              <tbody>
                <tr v-for="(j, idx) in overview.background_jobs" :key="j.kind + '-' + (j.project_id ?? '') + '-' + (j.goal_id ?? '') + '-' + idx">
                  <td>{{ jobKindLabel(j.kind) }}</td>
                  <td>{{ j.project_id ?? '—' }}</td>
                  <td>{{ j.goal_id ?? '—' }}</td>
                  <td><span class="tag" :class="j.running === false ? 'gray' : 'run'">{{ j.running === false ? '等待中' : '运行中' }}</span></td>
                  <td>{{ fmtUptime(j.elapsed_seconds || 0) }}</td>
                </tr>
              </tbody>
            </table>
          </div>
          <p v-else class="empty" style="padding: 12px">当前没有正在运行的后台任务</p>
        </section>

        <section class="panel">
          <div class="between">
            <h2 style="margin: 0">最近失败</h2>
            <span class="tag gray">{{ overview.recent_errors.length }} 条</span>
          </div>
          <div class="scroll" data-testid="ops-recent-errors" style="margin-top: 8px">
            <table v-if="overview.recent_errors.length">
              <thead><tr><th>时间</th><th>类别</th><th>动作</th><th>摘要</th><th>状态</th><th>来源</th><th>关联</th></tr></thead>
              <tbody>
                <tr v-for="ev in overview.recent_errors" :key="'err-' + ev.id" data-testid="ops-recent-error-row">
                  <td class="ops-nowrap">{{ ev.created_at }}</td>
                  <td><span class="tag gray">{{ categoryLabel(ev) }}</span></td>
                  <td><code class="code-inline">{{ ev.action || '—' }}</code></td>
                  <td class="ops-summary">{{ ev.summary || '—' }}</td>
                  <td><span class="tag" :class="statusTagClass(ev.status)">{{ ev.status_label || statusLabel(ev.status) }}</span></td>
                  <td>{{ ev.actor_label || ev.actor || '—' }}</td>
                  <td class="ops-related">{{ relatedText(ev) }}</td>
                </tr>
              </tbody>
            </table>
            <p v-else class="empty" style="padding: 12px">最近 24 小时没有失败记录</p>
          </div>
        </section>

        <section class="panel">
          <div class="between">
            <h2 style="margin: 0">最近后台活动</h2>
            <span class="tag gray">{{ overview.recent_events.length }} 条</span>
          </div>
          <div class="scroll" data-testid="ops-recent-events" style="margin-top: 8px">
            <table v-if="overview.recent_events.length">
              <thead><tr><th>时间</th><th>类别</th><th>动作</th><th>摘要</th><th>状态</th><th>来源</th></tr></thead>
              <tbody>
                <tr v-for="ev in overview.recent_events" :key="'ev-' + ev.id">
                  <td class="ops-nowrap">{{ ev.created_at }}</td>
                  <td><span class="tag gray">{{ categoryLabel(ev) }}</span></td>
                  <td><code class="code-inline">{{ ev.action || '—' }}</code></td>
                  <td class="ops-summary">{{ ev.summary || '—' }}</td>
                  <td><span class="tag" :class="statusTagClass(ev.status)">{{ ev.status_label || statusLabel(ev.status) }}</span></td>
                  <td>{{ ev.actor_label || ev.actor || '—' }}</td>
                </tr>
              </tbody>
            </table>
            <p v-else class="empty" style="padding: 12px">暂无最近活动</p>
          </div>
        </section>
      </template>
    </template>

    <!-- 操作审计 -->
    <template v-if="tab === 'audit'">
      <section class="panel">
        <div class="between">
          <h2 style="margin: 0">操作审计</h2>
          <span class="tag gray" data-testid="ops-audit-count">共 {{ filteredAudit.length }} 条 · 最近 100 条</span>
        </div>
        <div class="row" style="margin-top: 10px">
          <input
            v-model="auditQuery"
            type="text"
            placeholder="搜索动作、详情或时间"
            data-testid="ops-audit-search"
            style="flex: 1; min-width: 220px"
          />
          <button data-testid="ops-audit-refresh" :disabled="auditLoading" @click="loadAudit">刷新</button>
        </div>
        <p v-if="auditError" class="failure-box" role="alert" data-testid="ops-audit-error">{{ auditError }}</p>
        <p v-if="auditLoading && !auditLogs.length" class="empty" data-testid="ops-audit-loading">加载中…</p>
        <p v-else-if="!filteredAudit.length" class="empty" data-testid="ops-audit-empty">
          {{ auditQuery.trim() ? '没有匹配的操作记录' : '暂无操作审计记录' }}
        </p>
        <div v-else class="scroll" style="margin-top: 8px">
          <table data-testid="ops-audit-table">
            <thead><tr><th>时间</th><th>动作</th><th>详情</th></tr></thead>
            <tbody>
              <tr v-for="a in filteredAudit" :key="a.id" data-testid="ops-audit-row">
                <td class="ops-nowrap">{{ a.created_at }}</td>
                <td>{{ a.action }}</td>
                <td class="ops-detail">{{ auditDetailText(a.detail) }}</td>
              </tr>
            </tbody>
          </table>
        </div>
      </section>
    </template>

    <!-- 网络搜索（系统级配置，管理员） -->
    <template v-if="tab === 'search'">
      <section class="panel">
        <div class="between">
          <h2 style="margin: 0">网络搜索</h2>
          <button class="small" data-testid="ops-search-refresh" :disabled="searchLoading" @click="reloadSearchTab">刷新</button>
        </div>
        <p class="muted ops-search-note" data-testid="ops-search-note">
          系统级搜索配置保存后立即生效、优先于环境变量；个人账号 / 内网 Wiki 凭据在「Agent 设置 → 内网站点」由每个用户自行配置。
        </p>

        <p v-if="searchError" class="failure-box" role="alert" data-testid="ops-search-error">{{ searchError }}</p>
        <p v-if="searchLoading && !searchConfig" class="empty" data-testid="ops-search-loading">加载中…</p>

        <div v-if="searchConfig" class="kv ops-search-status" data-testid="ops-search-status">
          <div>
            <span>当前状态</span>
            <span><span :class="['tag', searchConfig.enabled ? 'run' : 'gray']" data-testid="ops-search-state">{{ searchConfig.enabled ? '已启用' : '未启用' }}</span></span>
          </div>
          <div><span>生效 provider</span><span data-testid="ops-search-effective-provider">{{ searchEffectiveProvider }}</span></div>
          <div><span>配置来源</span><span data-testid="ops-search-source">{{ searchSourceText }}</span></div>
          <div><span>已注入工具</span><span data-testid="ops-search-tools">{{ searchToolsText }}</span></div>
          <div><span>已配置内网站点</span><span data-testid="ops-search-intranet-count">{{ searchConfig.intranet_sites_count }}</span></div>
          <div><span>API Key</span><span data-testid="ops-search-key-state">{{ searchConfig.api_key_set ? '已配置' : '未配置' }}</span></div>
        </div>
        <p v-if="searchConfig?.message" class="muted" data-testid="ops-search-message">{{ searchConfig.message }}</p>

        <div class="row" style="margin-top: 12px">
          <button type="button" class="primary" data-testid="ops-search-config-edit" @click="openSearchConfigDialog">配置网络搜索</button>
        </div>
      </section>


      <section class="panel" data-testid="ops-intranet-sites">
        <div class="between">
          <h2 style="margin: 0">内网站点（只读）</h2>
          <button class="small" data-testid="ops-intranet-refresh" :disabled="opsSitesLoading" @click="loadOpsIntranetSites">刷新</button>
        </div>
        <p class="muted" data-testid="ops-intranet-note">
          内网站点与鉴权由每个用户在个人 Agent 设置中自行配置，运维仅查看；此处不显示任何凭据。
        </p>
        <p v-if="opsSitesError" class="failure-box" role="alert" data-testid="ops-intranet-error">{{ opsSitesError }}</p>
        <p v-if="opsSitesLoading && !opsSites.length" class="empty" data-testid="ops-intranet-loading">加载中…</p>
        <p v-else-if="!opsSitesError && !opsSites.length" class="empty" data-testid="ops-intranet-empty">暂无用户配置的内网站点</p>
        <div v-else-if="opsSites.length" class="scroll" style="margin-top: 8px">
          <table data-testid="ops-intranet-table">
            <thead>
              <tr><th>名称</th><th>Base URL</th><th>类型</th><th>鉴权方式</th><th>所属用户</th><th>状态</th><th>创建时间</th></tr>
            </thead>
            <tbody>
              <tr v-for="s in opsSites" :key="s.id" data-testid="ops-intranet-row">
                <td :data-testid="'ops-intranet-name-' + s.id">{{ s.name }}</td>
                <td class="ops-nowrap" :data-testid="'ops-intranet-url-' + s.id">{{ s.base_url }}</td>
                <td><span class="tag" :data-testid="'ops-intranet-kind-' + s.id">{{ opsSiteKindLabel(s.kind) }}</span></td>
                <td :data-testid="'ops-intranet-auth-' + s.id">{{ opsSiteAuthSummary(s) }}</td>
                <td :data-testid="'ops-intranet-owner-' + s.id">{{ opsSiteOwner(s) }}</td>
                <td><span class="tag" :class="s.enabled === false ? 'gray' : 'run'" :data-testid="'ops-intranet-status-' + s.id">{{ s.enabled === false ? '停用' : '启用' }}</span></td>
                <td class="ops-nowrap">{{ s.created_at || '—' }}</td>
              </tr>
            </tbody>
          </table>
        </div>
      </section>
    </template>

    <el-dialog
      v-model="searchConfigOpen"
      title="配置网络搜索"
      width="min(680px, 96vw)"
      data-testid="ops-search-config-dialog"
    >
      <p class="muted" style="margin-top: 0">
        系统级搜索配置保存后立即生效、优先于环境变量；个人账号 / 内网 Wiki 凭据在「Agent 设置 → 内网站点」由每个用户自行配置。
      </p>
        <form autocomplete="off" novalidate data-testid="ops-search-form" @submit.prevent="saveSearchConfig">
          <div class="form-grid">
            <label>
              搜索引擎 Provider
              <select v-model="searchForm.provider" data-testid="ops-search-provider">
                <option value="">不启用</option>
                <option value="searxng">SearXNG</option>
                <option value="tavily">Tavily</option>
                <option value="brave">Brave</option>
              </select>
              <small class="muted">选择「不启用」并保存将关闭网络搜索；Tavily / Brave 使用云端 API，需要 API Key。</small>
            </label>
            <label v-if="searchForm.provider === 'searxng'">
              SearXNG Base URL
              <input v-model.trim="searchForm.base_url" type="url" data-testid="ops-search-base-url" placeholder="https://searx.example.com" />
              <small class="muted">自建 SearXNG 实例地址，需以 http:// 或 https:// 开头。</small>
            </label>
            <label>
              API Key
              <span v-if="searchConfig?.api_key_set" class="tag run ops-key-badge" data-testid="ops-search-key-badge">已配置 Key</span>
              <input
                v-model="searchForm.api_key"
                type="password"
                autocomplete="new-password"
                data-testid="ops-search-api-key"
                :placeholder="searchConfig?.api_key_set ? '留空表示不修改已保存的 Key' : '填写 API Key（SearXNG 通常无需填写）'"
              />
              <small class="muted">留空表示不修改已保存的 Key；Key 只保存不显示。</small>
            </label>
            <label>
              超时（秒）
              <input v-model.number="searchForm.timeout_seconds" type="number" min="1" max="120" step="1" data-testid="ops-search-timeout" />
              <small class="muted">单次搜索请求超时，1–120 秒。</small>
            </label>
          </div>
          <div class="row ops-search-options">
            <label class="ops-check">
              <input v-model="searchForm.allow_private" type="checkbox" data-testid="ops-search-allow-private" />
              允许抓取内网 / 回环地址
            </label>
            <small class="muted" data-testid="ops-search-allow-private-hint">开启后可访问内网与 127.0.0.1 等服务，存在 SSRF 风险，请确认内网可信并谨慎开启。</small>
          </div>
          <div v-if="searchConfig?.api_key_set" class="row ops-search-options">
            <label class="ops-check">
              <input v-model="searchForm.clear_api_key" type="checkbox" data-testid="ops-search-clear-key" />
              清除已保存的 Key（回退到环境变量）
            </label>
            <small class="muted">勾选后保存会删除系统设置中已保存的 API Key。</small>
          </div>
          <div class="row ops-actions">
            <button type="submit" class="primary" data-testid="ops-search-save" :disabled="searchSaving">{{ searchSaving ? '保存中…' : '保存配置' }}</button>
            <button type="button" class="danger" data-testid="ops-search-reset" :disabled="searchResetting || searchSaving" @click="resetSearchConfig">{{ searchResetting ? '清除中…' : '清除系统配置（回退环境变量）' }}</button>
            <button type="button" data-testid="ops-search-test" :disabled="searchTesting" @click="runSearchTest">{{ searchTesting ? '测试中…' : '测试搜索' }}</button>
            <input
              v-model.trim="searchForm.test_query"
              type="text"
              data-testid="ops-search-query"
              class="ops-search-query"
              placeholder="测试搜索词（可选）"
              aria-label="测试搜索词"
            />
          </div>
          <p v-if="searchFormError" class="failure-box" role="alert" data-testid="ops-search-form-error">{{ searchFormError }}</p>
          <div v-if="searchTestResult" class="ops-search-result" role="status" data-testid="ops-search-test-result">
            <p :class="searchTestResult.ok ? 'ok-text' : 'error-text'" style="margin: 0">
              {{ searchTestResult.ok ? '测试成功' : '测试失败' }}：{{ searchTestResult.message || (searchTestResult.ok ? '搜索可用' : '搜索不可用') }}
            </p>
            <ol v-if="searchTestResult.sample?.length" class="ops-search-samples" data-testid="ops-search-test-samples">
              <li v-for="(s, i) in searchTestResult.sample.slice(0, 3)" :key="i">
                <strong data-testid="ops-search-sample-title">{{ s.title || '（无标题）' }}</strong>
                <span class="muted ops-sample-url" data-testid="ops-search-sample-url">{{ s.url }}</span>
              </li>
            </ol>
          </div>
        </form>
    </el-dialog>

    <!-- 用量与成本 -->
    <template v-if="tab === 'usage'">
      <div class="between">
        <p class="muted" style="margin: 0">LLM token 用量与成本（按请求日志账本聚合，价格为牌价近似值，单位 USD）。</p>
        <button class="small" data-testid="ops-usage-refresh" :disabled="usageLoading" @click="loadUsage">刷新</button>
      </div>
      <div class="form-grid ops-filters">
        <label>
          时间范围
          <select v-model="usageForm.range" data-testid="ops-usage-range" @change="loadUsage">
            <option value="24h">最近 24 小时</option>
            <option value="7d">最近 7 天</option>
            <option value="30d">最近 30 天</option>
            <option value="all">全部</option>
          </select>
        </label>
        <label>
          模型
          <input v-model.trim="usageForm.model" type="text" placeholder="如 deepseek-chat（可选）" data-testid="ops-usage-model" @keyup.enter="loadUsage" />
        </label>
        <label>
          链路
          <select v-model="usageForm.scope_type" data-testid="ops-usage-scope" @change="loadUsage">
            <option value="">全部链路</option>
            <option value="coordinator">协调者</option>
            <option value="director">模型训练专家</option>
            <option value="draft">项目对话</option>
            <option value="experiment_agent">执行者</option>
            <option value="subagent">子 Agent</option>
            <option value="compaction">上下文压缩</option>
          </select>
        </label>
        <label>
          用途
          <select v-model="usageForm.kind" data-testid="ops-usage-kind" @change="loadUsage">
            <option value="">全部用途</option>
            <option value="chat">对话</option>
            <option value="compaction">压缩</option>
            <option value="plan">规划</option>
            <option value="dispatch">派发</option>
            <option value="report">回报</option>
          </select>
        </label>
        <label>
          分组维度
          <select v-model="usageForm.group_by" data-testid="ops-usage-group" @change="loadUsage">
            <option value="model">按模型</option>
            <option value="scope_type">按链路</option>
            <option value="kind">按用途</option>
            <option value="user_id">按用户</option>
            <option value="tool_name">按工具</option>
            <option value="">不分组</option>
          </select>
        </label>
      </div>
      <div class="row ops-actions">
        <button class="primary" data-testid="ops-usage-query" :disabled="usageLoading" @click="loadUsage">查询</button>
        <button data-testid="ops-usage-reset" :disabled="usageLoading" @click="resetUsageFilters">重置</button>
      </div>
      <p v-if="usageError" class="failure-box" role="alert" data-testid="ops-usage-error">{{ usageError }}</p>
      <p v-if="usageLoading && !usage" class="empty" data-testid="ops-usage-loading">加载中…</p>
      <template v-if="usage">
        <div class="stats ops-stats" data-testid="ops-usage-totals">
          <div>
            <small class="muted">请求数</small>
            <b data-testid="ops-usage-requests">{{ usage.totals.requests }}</b>
          </div>
          <div>
            <small class="muted">总 tokens</small>
            <b data-testid="ops-usage-tokens">{{ usage.totals.total_tokens }}</b>
          </div>
          <div>
            <small class="muted">输入 / 输出 tokens</small>
            <b data-testid="ops-usage-io">{{ usage.totals.prompt_tokens }} / {{ usage.totals.completion_tokens }}</b>
          </div>
          <div>
            <small class="muted">估算请求数</small>
            <b data-testid="ops-usage-estimated">{{ usage.totals.estimated_requests }}</b>
          </div>
          <div>
            <small class="muted">总成本（USD）</small>
            <b data-testid="ops-usage-cost">${{ fmtUsageCost(usage.totals.total_cost) }}</b>
          </div>
        </div>
        <section class="panel">
          <div class="between">
            <h2 style="margin: 0">分组明细</h2>
            <span class="tag gray" data-testid="ops-usage-pricing">定价版本 {{ usage.pricing_version }}</span>
          </div>
          <div class="scroll" style="margin-top: 8px">
            <table data-testid="ops-usage-table">
              <thead>
                <tr>
                  <th>{{ usageGroupLabel(usageForm.group_by) }}</th>
                  <th>请求数</th>
                  <th>输入 tokens</th>
                  <th>输出 tokens</th>
                  <th>总 tokens</th>
                  <th>成本（USD）</th>
                </tr>
              </thead>
              <tbody>
                <tr v-for="(g, idx) in usage.groups" :key="idx" data-testid="ops-usage-row">
                  <td>{{ usageGroupValue(g, usageForm.group_by) }}</td>
                  <td>{{ g.requests }}</td>
                  <td>{{ g.prompt_tokens }}</td>
                  <td>{{ g.completion_tokens }}</td>
                  <td>{{ g.total_tokens }}</td>
                  <td>{{ fmtUsageCost(g.total_cost) }}</td>
                </tr>
                <tr v-if="!usage.groups.length"><td colspan="6" class="muted">暂无用量数据</td></tr>
              </tbody>
            </table>
          </div>
        </section>
      </template>
    </template>

    <!-- GPU 统计 -->
    <template v-if="tab === 'gpu'">
      <div class="between">
        <p class="muted" style="margin: 0">实时 GPU 利用率来自各训练环境的 nvidia-smi；GPU·小时按实验占用 GPU 数与运行时长统计。</p>
        <button class="small" data-testid="ops-gpu-refresh" :disabled="gpuLiveLoading || gpuHoursLoading" @click="loadGpuTab">刷新</button>
      </div>
      <p v-if="gpuLiveError" class="failure-box" role="alert" data-testid="ops-gpu-live-error">{{ gpuLiveError }}</p>
      <p v-if="gpuLiveLoading && !gpuLive.length" class="empty" data-testid="ops-gpu-live-loading">加载中…</p>
      <section v-if="gpuLive.length" class="panel" data-testid="ops-gpu-live">
        <h2 style="margin: 0 0 8px">实时 GPU 利用率</h2>
        <div v-for="env in gpuLive" :key="env.env_id ?? env.env_name" class="ops-gpu-env" data-testid="ops-gpu-env">
          <div class="between">
            <b>{{ env.env_name || `环境 #${env.env_id}` }}</b>
            <span class="tag" :class="env.ok ? 'run' : 'fail'" data-testid="ops-gpu-env-status">
              {{ env.ok ? `${env.summary.count} 张 GPU` : '查询失败' }}
            </span>
          </div>
          <p v-if="!env.ok" class="muted" data-testid="ops-gpu-env-error">{{ env.error || '无法获取 GPU 信息' }}</p>
          <template v-else>
            <div v-for="g in env.gpus" :key="g.index" class="ops-gpu-row" data-testid="ops-gpu-row">
              <span class="ops-gpu-name">GPU {{ g.index }} · {{ g.name }}</span>
              <span class="ops-gpu-bar"><i :style="{ width: `${g.utilization_gpu ?? 0}%` }" /></span>
              <span class="ops-gpu-val">{{ g.utilization_gpu ?? '—' }}%</span>
              <span class="ops-gpu-mem">{{ gpuFmtMb(g.memory_used_mb) }} / {{ gpuFmtMb(g.memory_total_mb) }}</span>
            </div>
            <small class="muted">平均利用率 {{ env.summary.avg_utilization ?? '—' }}% · 更新于 {{ env.checked_at }}</small>
          </template>
        </div>
      </section>
      <p v-else-if="!gpuLiveLoading && !gpuLiveError" class="empty" data-testid="ops-gpu-live-empty">暂无训练环境</p>

      <div class="form-grid ops-filters">
        <label>
          时间范围
          <select v-model="gpuForm.range" data-testid="ops-gpu-range" @change="loadGpuHours">
            <option value="24h">最近 24 小时</option>
            <option value="7d">最近 7 天</option>
            <option value="30d">最近 30 天</option>
            <option value="all">全部</option>
          </select>
        </label>
        <label>
          分组维度
          <select v-model="gpuForm.group_by" data-testid="ops-gpu-group" @change="loadGpuHours">
            <option value="day">按天</option>
            <option value="project">按项目</option>
            <option value="goal">按目标</option>
            <option value="env">按环境</option>
          </select>
        </label>
      </div>
      <p v-if="gpuHoursError" class="failure-box" role="alert" data-testid="ops-gpu-hours-error">{{ gpuHoursError }}</p>
      <p v-if="gpuHoursLoading && !gpuHours" class="empty" data-testid="ops-gpu-hours-loading">加载中…</p>
      <template v-if="gpuHours">
        <div class="stats ops-stats" data-testid="ops-gpu-hours-totals">
          <div>
            <small class="muted">GPU·小时</small>
            <b data-testid="ops-gpu-hours-value">{{ gpuHours.totals.gpu_hours }}</b>
          </div>
          <div>
            <small class="muted">实验数</small>
            <b data-testid="ops-gpu-hours-experiments">{{ gpuHours.totals.experiments }}</b>
          </div>
          <div>
            <small class="muted">累计占用 GPU</small>
            <b>{{ gpuHours.totals.gpus }}</b>
          </div>
          <div>
            <small class="muted">运行中实验 / GPU</small>
            <b data-testid="ops-gpu-hours-running">{{ gpuHours.totals.running_experiments }} / {{ gpuHours.totals.running_gpus }}</b>
          </div>
        </div>
        <section class="panel">
          <div class="scroll">
            <table data-testid="ops-gpu-hours-table">
              <thead>
                <tr>
                  <th>{{ gpuGroupLabel(gpuForm.group_by) }}</th>
                  <th>GPU·小时</th>
                  <th>实验数</th>
                  <th>GPU 数</th>
                </tr>
              </thead>
              <tbody>
                <tr v-for="(g, idx) in gpuHours.groups" :key="idx" data-testid="ops-gpu-hours-row">
                  <td>{{ g.label }}</td>
                  <td>{{ g.gpu_hours }}</td>
                  <td>{{ g.experiments }}</td>
                  <td>{{ g.gpus }}</td>
                </tr>
                <tr v-if="!gpuHours.groups.length"><td colspan="4" class="muted">暂无 GPU 实验数据</td></tr>
              </tbody>
            </table>
          </div>
        </section>
      </template>
    </template>

    <!-- 数据库管理 -->
    <template v-if="tab === 'database'">
        <p v-if="dbError" class="failure-box" role="alert" data-testid="db-error">{{ dbError }}</p>

        <!-- 概览卡片 -->
        <section class="panel">
          <div class="between">
            <h2 style="margin: 0">数据库空间概览</h2>
            <div class="row" style="gap: 8px">
              <button class="small" data-testid="db-refresh" :disabled="dbLoading" @click="loadDbTab">刷新</button>
            </div>
          </div>
          <div class="ops-stats db-cards" style="margin-top: 10px">
            <div class="card stat-card" data-testid="db-size-card">
              <b class="db-stat-num">{{ dbStats?.file_size_mb ?? '—' }}</b>
              <small class="muted">库文件大小（MB）</small>
            </div>
            <div class="card stat-card">
              <b class="db-stat-num">{{ dbStats?.table_count ?? '—' }}</b>
              <small class="muted">表数量</small>
            </div>
            <div class="card stat-card">
              <b class="db-stat-num">{{ mb(dbStats?.index_bytes) }}</b>
              <small class="muted">索引占用（MB）</small>
            </div>
            <div class="card stat-card">
              <b class="db-stat-num">{{ mb(freeBytes) }}</b>
              <small class="muted">空闲页/碎片（MB）</small>
            </div>
            <div class="card stat-card">
              <b class="db-stat-num">{{ dbStats?.database || '—' }}</b>
              <small class="muted">{{ dbStats?.dialect }} 数据库</small>
            </div>
          </div>
        </section>

        <!-- 饼图（业务域占比） + 柱状图（Top 表占用） -->
        <section class="panel" style="margin-top: 12px">
          <div class="db-chart-row">
            <div class="db-chart">
              <h3 class="ops-h3" style="margin-top: 0">空间占比（按业务域）</h3>
              <div ref="dbPieEl" class="db-chart-box" data-testid="db-pie"></div>
            </div>
            <div class="db-chart">
              <h3 class="ops-h3" style="margin-top: 0">Top 表占用（MB）</h3>
              <div ref="dbBarEl" class="db-chart-box" data-testid="db-bar"></div>
            </div>
          </div>
        </section>

        <!-- 表明细 -->
        <section class="panel" style="margin-top: 12px">
          <div class="between">
            <h3 class="ops-h3" style="margin: 0">表明细（Top 30，按占用排序）</h3>
            <span class="tag gray">共 {{ dbStats?.table_count ?? 0 }} 张表</span>
          </div>
          <div class="scroll" style="margin-top: 8px">
            <table data-testid="db-tables">
              <thead><tr><th>表名</th><th>业务域</th><th>行数</th><th>占用</th><th>占比</th></tr></thead>
              <tbody>
                <tr v-for="t in dbStats?.tables || []" :key="t.table" :data-testid="'db-table-' + t.table">
                  <td><code class="code-inline">{{ t.table }}</code></td>
                  <td><span class="tag gray">{{ t.group }}</span></td>
                  <td>{{ t.rows.toLocaleString() }}</td>
                  <td>{{ mb(t.bytes) }} MB</td>
                  <td>{{ pctOf(t.bytes) }}</td>
                </tr>
                <tr v-if="!dbStats?.tables?.length"><td colspan="5" class="muted">暂无数据</td></tr>
              </tbody>
            </table>
          </div>
        </section>

        <!-- 增长趋势 -->
        <section class="panel" style="margin-top: 12px">
          <div class="between">
            <h3 class="ops-h3" style="margin: 0">增长趋势（核心大表按天新增行数）</h3>
            <div class="row" style="gap: 6px">
              <select v-model.number="dbTrendDays" data-testid="db-trend-days" style="padding: 3px 6px" @change="loadDbGrowth">
                <option :value="7">近 7 天</option>
                <option :value="14">近 14 天</option>
                <option :value="30">近 30 天</option>
              </select>
              <span class="tag gray">{{ growthTotalText }}</span>
            </div>
          </div>
          <div ref="dbTrendEl" class="db-chart-box" style="margin-top: 8px" data-testid="db-trend"></div>
        </section>

        <!-- 清理与回收 -->
        <section class="panel" style="margin-top: 12px">
          <div class="between">
            <h3 class="ops-h3" style="margin: 0">历史数据清理与空间回收</h3>
            <span class="tag gray">仅平台管理员</span>
          </div>
          <p class="muted" style="margin: 8px 0">
            清理规则：仅删除「终态且早于保留窗口」的数据（已完成实验明细及其知识条目 / 检查点记录、已读旧通知、
            旧运维事件与存储采样）；保留每个目标的当前最佳实验与父本引用。清理后执行 VACUUM 才能实际回收磁盘空间。
          </p>
          <div class="row ops-actions" style="gap: 8px">
            <label>保留天数
              <input v-model.number="dbKeepDays" type="number" min="1" max="3650" data-testid="db-keep-days" style="width: 90px" />
            </label>
            <button class="small" data-testid="db-cleanup-dry" :disabled="dbCleaning" @click="cleanupDb(true)">预演（只统计）</button>
            <button class="danger small" data-testid="db-cleanup-run" :disabled="dbCleaning" @click="cleanupDb(false)">执行清理</button>
            <span style="width: 12px"></span>
            <button class="small" data-testid="db-vacuum" :disabled="dbVacuuming" @click="vacuumDb">VACUUM 回收空间</button>
          </div>

          <p v-if="dbCleanupResult" class="db-result" data-testid="db-cleanup-result">
            <b>{{ dbCleanupResult.dry_run ? '预演结果（未实际删除）' : '清理完成' }}</b>
            <template v-for="(cnt, table) in dbCleanupResult.results" :key="table">
              · {{ table }} 删 {{ (cnt as number).toLocaleString() }} 行
            </template>
          </p>
          <p v-if="dbVacuumResult" class="db-result" data-testid="db-vacuum-result">
            <b>VACUUM 完成</b>：{{ dbVacuumResult.before_mb }} MB → {{ dbVacuumResult.after_mb }} MB，
            回收 {{ dbVacuumResult.freed_mb }} MB
          </p>
        </section>
    </template>
  </div>
</template>

<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import { ElMessage } from 'element-plus/es/components/message/index'
import { ElMessageBox } from 'element-plus/es/components/message-box/index'
import {
  api,
  deleteOpsSearchConfig,
  getOpsGpuHours,
  getOpsGpuLive,
  getOpsUsage,
  getOpsSearchConfig,
  listOpsIntranetSites,
  testOpsSearchConfig,
  updateOpsSearchConfig,
  type SearchConfigPayload,
  type SearchConfigTestPayload,
} from '../api/client'
import type {
  AdminAuditLog,
  DbCleanupResult,
  DbGrowth,
  DbStats,
  DbVacuumResult,
  EnvGpuUsage,
  GpuHoursResult,
  OpsCategory,
  OpsEventItem,
  OpsEventList,
  OpsIntranetSite,
  OpsOverview,
  OpsStatus,
  SearchConfig,
  SearchConfigTestResult,
  UsageAggregate,
} from '../api/types'
import { errText } from '../utils/format'
import { usePolling } from '../utils/usePolling'
import * as echarts from 'echarts/core'
import { BarChart } from 'echarts/charts'
import { PieChart } from 'echarts/charts'
import { GridComponent } from 'echarts/components'
import { TooltipComponent, LegendComponent } from 'echarts/components'
import { CanvasRenderer } from 'echarts/renderers'

echarts.use([BarChart, PieChart, GridComponent, TooltipComponent, LegendComponent, CanvasRenderer])

type OpsTab = 'background' | 'overview' | 'audit' | 'search' | 'usage' | 'gpu' | 'database'

const PAGE_SIZE = 50
const AUTO_REFRESH_MS = 15000

const tabs: Array<{ key: OpsTab; label: string }> = [
  { key: 'background', label: '后台活动审计' },
  { key: 'overview', label: '运维概览' },
  { key: 'audit', label: '操作审计' },
  { key: 'search', label: '网络搜索' },
  { key: 'usage', label: '用量与成本' },
  { key: 'gpu', label: 'GPU 统计' },
  { key: 'database', label: '数据库' },
]

const tab = ref<OpsTab>('background')

function switchTab(key: OpsTab) {
  if (tab.value === key) {
    reloadActive()
    return
  }
  tab.value = key
}

function reloadActive() {
  if (tab.value === 'background') void loadEvents()
  else if (tab.value === 'overview') void loadOverview()
  else if (tab.value === 'audit') void loadAudit()
  else if (tab.value === 'usage') void loadUsage()
  else if (tab.value === 'gpu') void loadGpuTab()
  else if (tab.value === 'database') void loadDbTab()
  else loadSearchTab()
}

watch(tab, reloadActive)

function friendlyError(e: any): string {
  const msg = errText(e)
  if (e?.status === 403 || msg.includes('需要管理员权限') || msg.includes('403')) {
    return '需要管理员权限：仅企业管理员或平台管理员可访问运维平台'
  }
  return msg || '加载失败'
}

/* ---------- 后台活动审计 ---------- */

const DEFAULT_STATUSES: OpsStatus[] = [
  { key: 'ok', label: '成功' },
  { key: 'error', label: '失败' },
  { key: 'info', label: '信息' },
]

const filters = reactive<{
  category: string
  status: string
  projectId: number | ''
  goalId: number | ''
  q: string
}>({
  category: '',
  status: '',
  projectId: '',
  goalId: '',
  q: '',
})

const events = ref<OpsEventItem[]>([])
const categories = ref<OpsCategory[]>([])
const statuses = ref<OpsStatus[]>(DEFAULT_STATUSES)
const total = ref(0)
const offset = ref(0)
const loading = ref(false)
const error = ref('')
const expanded = ref<Set<number>>(new Set())
const autoRefresh = ref(false)

let eventsSeq = 0
/** 后台活动自动刷新：开启且停留在后台活动页时每 15 秒刷新一次（首次在 15 秒后） */
const autoPoll = usePolling(
  () => {
    void loadEvents()
  },
  { interval: AUTO_REFRESH_MS, immediate: false },
)

function idText(v: number | string | '' | null | undefined): string {
  const s = String(v ?? '').trim()
  if (!/^\d+$/.test(s)) return ''
  const n = Number(s)
  return Number.isInteger(n) && n > 0 ? String(n) : ''
}

function buildEventsPath(): string {
  const params = new URLSearchParams()
  if (filters.category) params.set('category', filters.category)
  if (filters.status) params.set('status', filters.status)
  const pid = idText(filters.projectId)
  if (pid) params.set('project_id', pid)
  const gid = idText(filters.goalId)
  if (gid) params.set('goal_id', gid)
  const q = filters.q.trim()
  if (q) params.set('q', q)
  params.set('limit', String(PAGE_SIZE))
  params.set('offset', String(offset.value))
  return `/ops/events?${params.toString()}`
}

async function loadEvents() {
  const seq = ++eventsSeq
  loading.value = true
  error.value = ''
  try {
    const res = await api.get<OpsEventList>(buildEventsPath())
    if (seq !== eventsSeq) return
    events.value = Array.isArray(res?.items) ? res.items : []
    total.value = Number(res?.total) || 0
    if (Array.isArray(res?.categories) && res.categories.length) categories.value = res.categories
    if (Array.isArray(res?.statuses) && res.statuses.length) statuses.value = res.statuses
  } catch (e) {
    if (seq !== eventsSeq) return
    error.value = friendlyError(e)
  } finally {
    if (seq === eventsSeq) loading.value = false
  }
}

function applyFilters() {
  offset.value = 0
  expanded.value = new Set()
  void loadEvents()
}

function resetFilters() {
  filters.category = ''
  filters.status = ''
  filters.projectId = ''
  filters.goalId = ''
  filters.q = ''
  offset.value = 0
  expanded.value = new Set()
  void loadEvents()
}

const hasNext = computed(() => offset.value + PAGE_SIZE < total.value)
const totalPages = computed(() => Math.max(1, Math.ceil(total.value / PAGE_SIZE)))
const currentPage = computed(() => Math.floor(offset.value / PAGE_SIZE) + 1)
const totalText = computed(() => {
  const t = total.value
  const from = t > 0 ? Math.min(offset.value + 1, t) : 0
  const to = t > 0 ? Math.min(offset.value + PAGE_SIZE, t) : 0
  return `共 ${t} 条 · 第 ${from}-${to} 条`
})
const pageText = computed(() => `第 ${currentPage.value} / ${totalPages.value} 页`)

function prevPage() {
  if (offset.value <= 0) return
  offset.value = Math.max(0, offset.value - PAGE_SIZE)
  expanded.value = new Set()
  void loadEvents()
}

function nextPage() {
  if (!hasNext.value) return
  offset.value += PAGE_SIZE
  expanded.value = new Set()
  void loadEvents()
}

function toggleDetail(id: number) {
  const next = new Set(expanded.value)
  if (next.has(id)) next.delete(id)
  else next.add(id)
  expanded.value = next
}

function hasDetail(detail: any): boolean {
  if (detail === null || detail === undefined) return false
  if (typeof detail === 'string') return detail.trim() !== ''
  if (typeof detail === 'object') return Object.keys(detail).length > 0
  return true
}

function prettyDetail(detail: any): string {
  if (typeof detail === 'string') return detail
  try {
    return JSON.stringify(detail, null, 2)
  } catch {
    return String(detail)
  }
}

function categoryLabel(ev: OpsEventItem): string {
  if (ev.category_label) return ev.category_label
  return categories.value.find((c) => c.key === ev.category)?.label || ev.category || '—'
}

function statusLabel(key: string): string {
  return statuses.value.find((s) => s.key === key)?.label || key || '—'
}

function statusTagClass(status: string): string {
  if (status === 'ok') return 'run'
  if (status === 'error') return 'fail'
  return 'gray'
}

function relatedText(ev: OpsEventItem): string {
  const parts: string[] = []
  if (ev.project_name || ev.project_id) parts.push(`项目：${ev.project_name || '#' + ev.project_id}`)
  if (ev.goal_name || ev.goal_id) parts.push(`目标：${ev.goal_name || '#' + ev.goal_id}`)
  return parts.length ? parts.join(' / ') : '—'
}

function syncAutoTimer() {
  autoPoll.stop()
  if (!autoRefresh.value || tab.value !== 'background') return
  autoPoll.start()
}

watch([autoRefresh, tab], syncAutoTimer)

/* ---------- 用量与成本 ---------- */

const usage = ref<UsageAggregate | null>(null)
const usageLoading = ref(false)
const usageError = ref('')
const usageForm = reactive({
  range: '7d',
  model: '',
  scope_type: '',
  kind: '',
  group_by: 'model',
})
let usageSeq = 0

function fmtUsageCost(v: number | null | undefined): string {
  const n = Number(v || 0)
  if (!Number.isFinite(n)) return '0.00'
  return n >= 100 ? n.toFixed(2) : n >= 1 ? n.toFixed(2) : n.toFixed(4)
}

function usageGroupLabel(dim: string): string {
  if (dim === 'model') return '模型'
  if (dim === 'scope_type') return '链路'
  if (dim === 'kind') return '用途'
  if (dim === 'user_id') return '用户 ID'
  if (dim === 'tool_name') return '工具'
  return '分组'
}

function usageGroupValue(g: any, dim: string): string {
  if (dim === 'scope_type') {
    const labels: Record<string, string> = {
      coordinator: '协调者', director: '模型训练专家', draft: '项目对话',
      experiment_agent: '执行者', subagent: '子 Agent', compaction: '上下文压缩',
    }
    const k = String(g.scope_type ?? '')
    return labels[k] || k || '—'
  }
  if (dim === 'kind') {
    const labels: Record<string, string> = { chat: '对话', compaction: '压缩', plan: '规划', dispatch: '派发', report: '回报' }
    const k = String(g.kind ?? '')
    return labels[k] || k || '—'
  }
  const v = g[dim]
  return v === null || v === undefined || v === '' ? '（空）' : String(v)
}

function usageRangeSince(): string {
  const now = Date.now()
  if (usageForm.range === '24h') return new Date(now - 24 * 3600 * 1000).toISOString()
  if (usageForm.range === '7d') return new Date(now - 7 * 24 * 3600 * 1000).toISOString()
  if (usageForm.range === '30d') return new Date(now - 30 * 24 * 3600 * 1000).toISOString()
  return ''
}

async function loadUsage() {
  const seq = ++usageSeq
  usageLoading.value = true
  usageError.value = ''
  try {
    const since = usageRangeSince()
    const res = await getOpsUsage({
      since: since || undefined,
      model: usageForm.model || undefined,
      scope_type: usageForm.scope_type || undefined,
      kind: usageForm.kind || undefined,
      group_by: usageForm.group_by || undefined,
    })
    if (seq !== usageSeq) return
    usage.value = res
  } catch (e) {
    if (seq !== usageSeq) return
    usageError.value = friendlyError(e)
  } finally {
    if (seq === usageSeq) usageLoading.value = false
  }
}

function resetUsageFilters() {
  usageForm.range = '7d'
  usageForm.model = ''
  usageForm.scope_type = ''
  usageForm.kind = ''
  usageForm.group_by = 'model'
  void loadUsage()
}

/* ---------- GPU 统计 ---------- */

const gpuLive = ref<EnvGpuUsage[]>([])
const gpuLiveLoading = ref(false)
const gpuLiveError = ref('')
const gpuHours = ref<GpuHoursResult | null>(null)
const gpuHoursLoading = ref(false)
const gpuHoursError = ref('')
const gpuForm = reactive({ range: '7d', group_by: 'day' })
let gpuLiveSeq = 0
let gpuHoursSeq = 0

function gpuFmtMb(v: number | null | undefined): string {
  if (v === null || v === undefined) return '—'
  if (v >= 1024) return `${(v / 1024).toFixed(1)} GB`
  return `${Math.round(v)} MB`
}

function gpuGroupLabel(dim: string): string {
  if (dim === 'day') return '日期'
  if (dim === 'project') return '项目'
  if (dim === 'goal') return '目标'
  if (dim === 'env') return '运行环境'
  return '分组'
}

function gpuRangeSince(): string {
  const now = Date.now()
  if (gpuForm.range === '24h') return new Date(now - 24 * 3600 * 1000).toISOString()
  if (gpuForm.range === '7d') return new Date(now - 7 * 24 * 3600 * 1000).toISOString()
  if (gpuForm.range === '30d') return new Date(now - 30 * 24 * 3600 * 1000).toISOString()
  return ''
}

async function loadGpuLive() {
  const seq = ++gpuLiveSeq
  gpuLiveLoading.value = true
  gpuLiveError.value = ''
  try {
    const res = await getOpsGpuLive()
    if (seq !== gpuLiveSeq) return
    gpuLive.value = Array.isArray(res?.envs) ? res.envs : []
  } catch (e) {
    if (seq !== gpuLiveSeq) return
    gpuLiveError.value = friendlyError(e)
  } finally {
    if (seq === gpuLiveSeq) gpuLiveLoading.value = false
  }
}

async function loadGpuHours() {
  const seq = ++gpuHoursSeq
  gpuHoursLoading.value = true
  gpuHoursError.value = ''
  try {
    const since = gpuRangeSince()
    const res = await getOpsGpuHours({ since: since || undefined, group_by: gpuForm.group_by })
    if (seq !== gpuHoursSeq) return
    gpuHours.value = res
  } catch (e) {
    if (seq !== gpuHoursSeq) return
    gpuHoursError.value = friendlyError(e)
  } finally {
    if (seq === gpuHoursSeq) gpuHoursLoading.value = false
  }
}

function loadGpuTab() {
  void loadGpuLive()
  void loadGpuHours()
}

/* ---------- 运维概览 ---------- */

const overview = ref<OpsOverview | null>(null)
const overviewLoading = ref(false)
const overviewError = ref('')
let overviewSeq = 0

async function loadOverview() {
  const seq = ++overviewSeq
  overviewLoading.value = true
  overviewError.value = ''
  try {
    const res = await api.get<OpsOverview>('/ops/overview')
    if (seq !== overviewSeq) return
    overview.value = res
  } catch (e) {
    if (seq !== overviewSeq) return
    overviewError.value = friendlyError(e)
  } finally {
    if (seq === overviewSeq) overviewLoading.value = false
  }
}

function fmtUptime(seconds: number | null | undefined): string {
  const raw = Number(seconds)
  if (!Number.isFinite(raw) || raw < 0) return '—'
  const s = Math.floor(raw)
  const d = Math.floor(s / 86400)
  const h = Math.floor((s % 86400) / 3600)
  const m = Math.floor((s % 3600) / 60)
  const sec = s % 60
  if (d > 0) return `${d} 天 ${h} 小时 ${m} 分`
  if (h > 0) return `${h} 小时 ${m} 分`
  if (m > 0) return `${m} 分 ${sec} 秒`
  return `${sec} 秒`
}

const JOB_KIND_LABELS: Record<string, string> = {
  strategy: '战略生成',
  dispatch: '实验调度',
  experiment: '实验执行',
  evaluation: '评估',
  breeding: '数据繁衍',
  chat: '对话',
  system: '系统任务',
}

function jobKindLabel(kind: string): string {
  return JOB_KIND_LABELS[kind] || kind || '—'
}

/* ---------- 操作审计 ---------- */

const auditLogs = ref<AdminAuditLog[]>([])
const auditQuery = ref('')
const auditLoading = ref(false)
const auditError = ref('')
let auditSeq = 0

function auditDetailText(detail: any): string {
  if (detail === null || detail === undefined || detail === '') return '—'
  if (typeof detail === 'string') return detail
  try {
    return JSON.stringify(detail)
  } catch {
    return String(detail)
  }
}

const filteredAudit = computed(() => {
  const q = auditQuery.value.trim().toLowerCase()
  if (!q) return auditLogs.value
  return auditLogs.value.filter((a) => {
    const hay = `${a.action ?? ''}\n${auditDetailText(a.detail)}\n${a.created_at ?? ''}`.toLowerCase()
    return hay.includes(q)
  })
})

async function loadAudit() {
  const seq = ++auditSeq
  auditLoading.value = true
  auditError.value = ''
  try {
    const res = await api.get<{ logs: AdminAuditLog[] }>('/admin/audit')
    if (seq !== auditSeq) return
    auditLogs.value = Array.isArray(res?.logs) ? res.logs : []
  } catch (e) {
    if (seq !== auditSeq) return
    auditError.value = friendlyError(e)
  } finally {
    if (seq === auditSeq) auditLoading.value = false
  }
}


/* ---------- 网络搜索（系统级配置，管理员） ---------- */

const SEARCH_PROVIDER_LABELS: Record<string, string> = { searxng: 'SearXNG', tavily: 'Tavily', brave: 'Brave' }
const SEARCH_SOURCE_LABELS: Record<string, string> = { system: '系统设置', env: '环境变量', none: '未配置' }
const SEARCH_DEFAULT_TIMEOUT = 15

const searchConfig = ref<SearchConfig | null>(null)
const searchLoading = ref(false)
const searchError = ref('')
const searchSaving = ref(false)
const searchResetting = ref(false)
const searchTesting = ref(false)
const searchFormError = ref('')
const searchTestResult = ref<SearchConfigTestResult | null>(null)
const searchConfigOpen = ref(false)

/** 打开网络搜索配置弹窗：以当前生效配置回填表单 */
function openSearchConfigDialog() {
  const cfg = searchConfig.value
  if (cfg) applySearchForm(cfg)
  searchFormError.value = ''
  searchTestResult.value = null
  searchConfigOpen.value = true
}
const searchForm = reactive({
  provider: '',
  base_url: '',
  api_key: '',
  clear_api_key: false,
  timeout_seconds: SEARCH_DEFAULT_TIMEOUT,
  allow_private: false,
  test_query: '',
})
let searchSeq = 0

const opsSites = ref<OpsIntranetSite[]>([])
const opsSitesLoading = ref(false)
const opsSitesError = ref('')
let opsSitesSeq = 0

function searchProviderLabel(provider: any): string {
  const key = String(provider ?? '').trim().toLowerCase()
  return SEARCH_PROVIDER_LABELS[key] || ''
}

function searchSourceLabel(src: any): string {
  const key = String(src ?? '').trim().toLowerCase()
  return SEARCH_SOURCE_LABELS[key] || '未配置'
}

function normalizeSearchConfig(raw: any): SearchConfig | null {
  if (!raw || typeof raw !== 'object') return null
  const src = raw.source && typeof raw.source === 'object' ? raw.source : {}
  const providerKey = String(raw.provider ?? '').trim().toLowerCase()
  const timeout = Number(raw.timeout_seconds)
  return {
    provider: SEARCH_PROVIDER_LABELS[providerKey] ? providerKey : '',
    base_url: String(raw.base_url ?? ''),
    timeout_seconds: Number.isFinite(timeout) && timeout > 0 ? timeout : SEARCH_DEFAULT_TIMEOUT,
    allow_private: !!raw.allow_private,
    api_key_set: !!raw.api_key_set,
    enabled: !!raw.enabled,
    tools: Array.isArray(raw.tools) ? raw.tools.map((t: any) => String(t ?? '').trim()).filter(Boolean) : [],
    source: {
      provider: String(src.provider ?? 'none'),
      base_url: String(src.base_url ?? 'none'),
      api_key: String(src.api_key ?? 'none'),
      allow_private: String(src.allow_private ?? 'none'),
    },
    intranet_sites_count: Number(raw.intranet_sites_count) || 0,
    message: raw.message == null ? '' : String(raw.message),
  }
}

/** 用后端返回的配置回填表单（API Key 永不回显，每次清空输入） */
function applySearchForm(cfg: SearchConfig) {
  searchForm.provider = cfg.provider
  searchForm.base_url = cfg.base_url
  searchForm.api_key = ''
  searchForm.clear_api_key = false
  searchForm.timeout_seconds = cfg.timeout_seconds
  searchForm.allow_private = cfg.allow_private
}

const searchEffectiveProvider = computed(() => {
  const cfg = searchConfig.value
  if (!cfg || !cfg.provider) return '未配置'
  return searchProviderLabel(cfg.provider) || String(cfg.provider)
})

const searchSourceText = computed(() => {
  const cfg = searchConfig.value
  if (!cfg) return '未配置'
  const entries: Array<[string, string]> = [
    ['provider', cfg.source.provider],
    ['base_url', cfg.source.base_url],
    ['api_key', cfg.source.api_key],
    ['allow_private', cfg.source.allow_private],
  ]
  const labels = entries.map(([, v]) => searchSourceLabel(v))
  if (labels.every((l) => l === '未配置')) return '未配置'
  if (new Set(labels).size === 1) return labels[0]
  return entries.map(([k, v]) => k + '：' + searchSourceLabel(v)).join(' · ')
})

const searchToolsText = computed(() => {
  const tools = searchConfig.value?.tools || []
  return tools.length ? tools.join('、') : '—'
})

async function loadSearchConfig() {
  const seq = ++searchSeq
  searchLoading.value = true
  searchError.value = ''
  try {
    const res = await getOpsSearchConfig()
    if (seq !== searchSeq) return
    const cfg = normalizeSearchConfig(res)
    searchConfig.value = cfg
    if (cfg && !searchConfigOpen.value) applySearchForm(cfg)
  } catch (e) {
    if (seq !== searchSeq) return
    searchError.value = friendlyError(e)
  } finally {
    if (seq === searchSeq) searchLoading.value = false
  }
}

async function loadOpsIntranetSites() {
  const seq = ++opsSitesSeq
  opsSitesLoading.value = true
  opsSitesError.value = ''
  try {
    const list = await listOpsIntranetSites()
    if (seq !== opsSitesSeq) return
    opsSites.value = Array.isArray(list) ? list : []
  } catch (e) {
    if (seq !== opsSitesSeq) return
    opsSitesError.value = friendlyError(e)
  } finally {
    if (seq === opsSitesSeq) opsSitesLoading.value = false
  }
}

function loadSearchTab() {
  void loadSearchConfig()
  void loadOpsIntranetSites()
}

function reloadSearchTab() {
  searchFormError.value = ''
  loadSearchTab()
}

function validateSearchForm(): string {
  if (searchForm.provider === 'searxng') {
    const url = searchForm.base_url.trim()
    if (!url) return '使用 SearXNG 时需要填写 Base URL。'
    if (!/^https?:\/\//i.test(url)) return 'Base URL 需以 http:// 或 https:// 开头。'
  }
  if (searchForm.api_key && searchForm.clear_api_key) {
    return '不能同时填写新的 API Key 并勾选「清除已保存的 Key」。'
  }
  const timeout = Number(searchForm.timeout_seconds)
  if (!Number.isFinite(timeout) || timeout < 1 || timeout > 120 || !Number.isInteger(timeout)) {
    return '超时时间需为 1–120 之间的整数（秒）。'
  }
  return ''
}

/**
 * 保存请求体：
 * - provider 始终发送（'' 表示不启用）；
 * - base_url 始终发送：SearXNG 为填写的地址，其余 provider 发送空串以清掉旧的 SearXNG 地址；
 * - api_key 仅在填写时发送；留空且勾选 clear_api_key 时发送 clear_api_key: true；均无则不改动已保存的 Key。
 */
function buildSearchPayload(): SearchConfigPayload {
  const provider = searchForm.provider
  const payload: SearchConfigPayload = {
    provider,
    base_url: provider === 'searxng' ? searchForm.base_url.trim() : '',
    timeout_seconds: Math.round(Number(searchForm.timeout_seconds)),
    allow_private: !!searchForm.allow_private,
  }
  if (searchForm.api_key) payload.api_key = searchForm.api_key
  else if (searchForm.clear_api_key) payload.clear_api_key = true
  return payload
}

async function saveSearchConfig() {
  searchFormError.value = ''
  searchTestResult.value = null
  const msg = validateSearchForm()
  if (msg) {
    searchFormError.value = msg
    return
  }
  const payload = buildSearchPayload()
  searchSaving.value = true
  try {
    const res = await updateOpsSearchConfig(payload)
    const cfg = normalizeSearchConfig(res)
    if (cfg) {
      searchConfig.value = cfg
      applySearchForm(cfg)
    }
    searchConfigOpen.value = false
    ElMessage.success('网络搜索配置已保存')
    // 保存后刷新状态与内网站点列表
    await Promise.all([loadSearchConfig(), loadOpsIntranetSites()])
  } catch (e) {
    searchFormError.value = friendlyError(e)
  } finally {
    searchSaving.value = false
  }
}
async function resetSearchConfig() {
  searchFormError.value = ''
  searchTestResult.value = null
  try {
    await ElMessageBox.confirm('确定清除运维平台保存的系统级网络搜索配置？清除后将回退到环境变量（如有）。', '清除系统配置', {
      type: 'warning',
      confirmButtonText: '清除',
      cancelButtonText: '取消',
    })
  } catch {
    return
  }
  searchResetting.value = true
  try {
    const res = await deleteOpsSearchConfig()
    const cfg = normalizeSearchConfig(res)
    if (cfg) {
      searchConfig.value = cfg
      applySearchForm(cfg)
    }
    ElMessage.success('已清除系统配置，回退到环境变量')
    await Promise.all([loadSearchConfig(), loadOpsIntranetSites()])
  } catch (e) {
    searchFormError.value = friendlyError(e)
  } finally {
    searchResetting.value = false
  }
}

/**
 * 测试搜索：传递当前表单值（未保存），空值不发送以回退到后端当前生效配置。
 * 返回 ok / message 与搜索样例（页面最多展示前 3 条标题与 URL）。
 */
async function runSearchTest() {
  searchFormError.value = ''
  searchTestResult.value = null
  if (searchForm.provider === 'searxng') {
    const url = searchForm.base_url.trim()
    if (!url) {
      searchFormError.value = '请先填写 SearXNG Base URL 再测试搜索。'
      return
    }
    if (!/^https?:\/\//i.test(url)) {
      searchFormError.value = 'Base URL 需以 http:// 或 https:// 开头。'
      return
    }
  }
  const payload: SearchConfigTestPayload = {}
  if (searchForm.provider) payload.provider = searchForm.provider
  if (searchForm.provider === 'searxng') payload.base_url = searchForm.base_url.trim()
  if (searchForm.api_key) payload.api_key = searchForm.api_key
  const q = searchForm.test_query.trim()
  if (q) payload.query = q
  searchTesting.value = true
  try {
    searchTestResult.value = await testOpsSearchConfig(payload)
  } catch (e) {
    searchFormError.value = friendlyError(e)
  } finally {
    searchTesting.value = false
  }
}

function opsSiteKindLabel(kind: any): string {
  return String(kind ?? '').trim().toLowerCase() === 'web' ? '网页' : 'MediaWiki'
}

function opsSiteAuthSummary(site: OpsIntranetSite): string {
  const summary = String(site.auth_summary ?? '').trim()
  if (summary) return summary
  const t = String(site.auth_type ?? '').trim().toLowerCase()
  if (t === 'header') return 'Header'
  if (t === 'cookie') return 'Cookie'
  if (t === 'basic') return '账号密码'
  return '无需鉴权'
}

function opsSiteOwner(site: OpsIntranetSite): string {
  const parts = [String(site.owner_name ?? '').trim(), String(site.owner_email ?? '').trim()].filter(Boolean)
  return parts.length ? parts.join(' / ') : '—'
}

/* ---------- 数据库运维 ---------- */

const dbStats = ref<DbStats | null>(null)
const dbGrowth = ref<DbGrowth | null>(null)
const dbTrendDays = ref(14)
const dbError = ref('')
const dbLoading = ref(false)
const dbCleaning = ref(false)
const dbVacuuming = ref(false)
const dbKeepDays = ref(30)
const dbCleanupResult = ref<DbCleanupResult | null>(null)
const dbVacuumResult = ref<DbVacuumResult | null>(null)

const dbPieEl = ref<HTMLElement | null>(null)
const dbBarEl = ref<HTMLElement | null>(null)
const dbTrendEl = ref<HTMLElement | null>(null)
let dbPieChart: echarts.ECharts | null = null
let dbBarChart: echarts.ECharts | null = null
let dbTrendChart: echarts.ECharts | null = null

const freeBytes = computed(() => {
  const s = dbStats.value
  if (!s || s.file_size == null) return 0
  return Math.max(0, s.file_size - s.total_table_bytes - (s.index_bytes || 0))
})

function mb(bytes: number | null | undefined): string {
  if (bytes === null || bytes === undefined) return '—'
  return (bytes / 1024 / 1024).toFixed(2)
}

function pctOf(bytes: number): string {
  const total = dbStats.value?.file_size || dbStats.value?.total_table_bytes || 0
  if (!total) return '—'
  return `${((bytes / total) * 100).toFixed(1)}%`
}

const growthTotalText = computed(() => {
  const s = dbGrowth.value?.series
  if (!s) return ''
  const sum = (m?: Record<string, number>) => Object.values(m || {}).reduce((a, b) => a + b, 0)
  return `新增：实验 ${sum(s.experiments).toLocaleString()} · 运维事件 ${sum(s.ops_events).toLocaleString()} · 通知 ${sum(s.user_notifications).toLocaleString()}`
})

async function loadDbTab() {
  dbError.value = ''
  dbLoading.value = true
  try {
    const [stats, growth] = await Promise.all([
      api.get<DbStats>('/ops/database/stats'),
      api.get<DbGrowth>(`/ops/database/growth?days=${dbTrendDays.value}`),
    ])
    dbStats.value = stats
    dbGrowth.value = growth
    await nextTick()
    renderDbCharts()
  } catch (e) {
    dbError.value = friendlyError(e)
  } finally {
    dbLoading.value = false
  }
}

async function loadDbGrowth() {
  try {
    dbGrowth.value = await api.get<DbGrowth>(`/ops/database/growth?days=${dbTrendDays.value}`)
    await nextTick()
    renderDbTrend()
  } catch (e) {
    dbError.value = friendlyError(e)
  }
}

function renderDbCharts() {
  if (!dbStats.value) return
  // 饼图：按业务域
  if (dbPieEl.value) {
    if (!dbPieChart) dbPieChart = echarts.init(dbPieEl.value)
    const data = (dbStats.value.groups || [])
      .filter((g) => g.bytes > 0)
      .map((g) => ({ name: g.group, value: +(g.bytes / 1024 / 1024).toFixed(2) }))
    dbPieChart.setOption(
      {
        tooltip: { trigger: 'item', formatter: (p: any) => `${p.name}<br/>${p.value} MB (${p.percent}%)` },
        legend: { orient: 'vertical', right: 0, top: 'middle', textStyle: { fontSize: 11 } },
        series: [{
          type: 'pie', radius: ['42%', '70%'], center: ['38%', '50%'],
          avoidLabelOverlap: true, label: { show: false },
          data,
        }],
      },
      true,
    )
  }
  // 柱状图：Top 表占用
  if (dbBarEl.value) {
    if (!dbBarChart) dbBarChart = echarts.init(dbBarEl.value)
    const top = (dbStats.value.tables || []).slice(0, 10)
    dbBarChart.setOption(
      {
        tooltip: { trigger: 'axis', formatter: (ps: any) => `${ps[0].name}<br/>${ps[0].value} MB` },
        grid: { left: 90, right: 16, top: 10, bottom: 10 },
        xAxis: { type: 'value', axisLabel: { fontSize: 10 } },
        yAxis: {
          type: 'category', inverse: true,
          data: top.map((t) => t.table),
          axisLabel: { fontSize: 10, width: 84, overflow: 'truncate' },
        },
        series: [{
          type: 'bar',
          data: top.map((t) => +(t.bytes / 1024 / 1024).toFixed(2)),
          itemStyle: { color: '#3b82f6' },
          barMaxWidth: 18,
        }],
      },
      true,
    )
  }
  renderDbTrend()
}

function renderDbTrend() {
  if (!dbTrendEl.value || !dbGrowth.value) return
  if (!dbTrendChart) dbTrendChart = echarts.init(dbTrendEl.value)
  const s = dbGrowth.value.series || {}
  const labels = Array.from(new Set([
    ...Object.keys(s.experiments || {}),
    ...Object.keys(s.ops_events || {}),
    ...Object.keys(s.user_notifications || {}),
  ])).sort()
  const series = [
    { name: '实验完成', data: labels.map((d) => (s.experiments || {})[d] || 0), type: 'bar' },
    { name: '运维事件', data: labels.map((d) => (s.ops_events || {})[d] || 0), type: 'bar' },
    { name: '站内通知', data: labels.map((d) => (s.user_notifications || {})[d] || 0), type: 'bar' },
  ]
  dbTrendChart.setOption(
    {
      tooltip: { trigger: 'axis' },
      legend: { top: 0, textStyle: { fontSize: 11 } },
      grid: { left: 54, right: 16, top: 28, bottom: 24 },
      xAxis: { type: 'category', data: labels, axisLabel: { fontSize: 10 } },
      yAxis: { type: 'value', axisLabel: { fontSize: 10 } },
      series: series.map((x, i) => ({ ...x, itemStyle: { color: ['#3b82f6', '#f59e0b', '#10b981'][i] }, barMaxWidth: 16 })),
    },
    true,
  )
}

async function cleanupDb(dryRun: boolean) {
  if (dbCleaning.value) return
  if (!dryRun) {
    const ok = await ElMessageBox.confirm(
      `将按「保留 ${dbKeepDays.value} 天」删除已完成的实验明细、已读通知、旧运维事件等历史数据（保留当前最佳与父本引用），是否继续？`,
      '确认清理数据库',
      { type: 'warning', confirmButtonText: '执行清理', cancelButtonText: '取消' },
    ).catch(() => null)
    if (!ok) return
  }
  dbCleaning.value = true
  dbError.value = ''
  try {
    dbCleanupResult.value = await api.post<DbCleanupResult>('/ops/database/cleanup', {
      days: dbKeepDays.value, dry_run: dryRun,
    })
    ElMessage.success(dryRun ? '预演完成' : '清理完成，建议执行 VACUUM 回收空间')
    if (!dryRun) await loadDbTab()
  } catch (e) {
    dbError.value = friendlyError(e)
  } finally {
    dbCleaning.value = false
  }
}

async function vacuumDb() {
  if (dbVacuuming.value) return
  const ok = await ElMessageBox.confirm(
    'VACUUM 会重建数据库文件并独占写入，期间其他操作会短暂阻塞。确定执行吗？',
    '确认 VACUUM',
    { type: 'warning', confirmButtonText: '执行 VACUUM', cancelButtonText: '取消' },
  ).catch(() => null)
  if (!ok) return
  dbVacuuming.value = true
  dbError.value = ''
  try {
    dbVacuumResult.value = await api.post<DbVacuumResult>('/ops/database/vacuum', {})
    ElMessage.success(`VACUUM 完成，回收 ${dbVacuumResult.value.freed_mb ?? 0} MB`)
    await loadDbTab()
  } catch (e) {
    dbError.value = friendlyError(e)
  } finally {
    dbVacuuming.value = false
  }
}

onMounted(() => {
  void loadEvents()
})

onBeforeUnmount(() => {
  autoPoll.stop()
  dbPieChart?.dispose(); dbPieChart = null
  dbBarChart?.dispose(); dbBarChart = null
  dbTrendChart?.dispose(); dbTrendChart = null
})
</script>

<style scoped>
.ops-subtitle {
  margin: 2px 0 12px;
}
.ops-tabs {
  margin-bottom: 4px;
}
.ops-filters {
  margin-top: 10px;
}
.ops-actions {
  margin-top: 10px;
}
.ops-check {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  margin: 0;
  cursor: pointer;
}
.ops-pager {
  margin-top: 12px;
}
.ops-nowrap {
  white-space: nowrap;
}
.ops-summary,
.ops-related,
.ops-detail {
  white-space: normal;
  overflow-wrap: anywhere;
  word-break: break-word;
  line-height: 1.6;
}
.ops-summary {
  min-width: 220px;
  max-width: 460px;
}
.ops-related {
  min-width: 140px;
  max-width: 280px;
}
.ops-detail {
  min-width: 220px;
  max-width: 560px;
}
.ops-event-row td {
  vertical-align: top;
}
.ops-detail-row > td {
  background: #f7faff;
}
.ops-detail-row pre.plain {
  margin: 0;
  max-height: 420px;
  white-space: pre-wrap;
  word-break: break-word;
}
.ops-gpu-env {
  padding: 8px 0;
  border-top: 1px dashed #e4ebf5;
}
.ops-gpu-env:first-of-type {
  border-top: none;
}
.ops-gpu-row {
  display: grid;
  grid-template-columns: 1fr 120px 48px auto;
  align-items: center;
  gap: 8px;
  margin-top: 6px;
  font-size: 12px;
}
.ops-gpu-name {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.ops-gpu-bar {
  display: block;
  height: 6px;
  border-radius: 3px;
  background: #e8eef7;
  overflow: hidden;
}
.ops-gpu-bar i {
  display: block;
  height: 100%;
  background: #3b82f6;
}
.ops-gpu-val {
  text-align: right;
  font-variant-numeric: tabular-nums;
}
.ops-gpu-mem {
  color: #6b7a90;
  font-variant-numeric: tabular-nums;
}
.ops-stats {
  grid-template-columns: repeat(auto-fit, minmax(min(170px, 100%), 1fr));
}
.ops-h2-sub {
  font-weight: 400;
  font-size: 12px;
}
.ops-count-bad {
  color: #b0322c;
}
.ops-search-note {
  margin: 8px 0 10px;
  line-height: 1.6;
}
.ops-h3 {
  margin: 16px 0 6px;
  font-size: 14px;
  color: #22344e;
}
.ops-search-options {
  margin-top: 8px;
}
.ops-search-options .muted {
  line-height: 1.5;
}
.ops-key-badge {
  margin-left: 6px;
}
.ops-search-query {
  flex: 1 1 200px;
  min-width: 0;
}
.ops-search-result {
  margin-top: 8px;
  border: 1px solid #e2e9f4;
  border-radius: 10px;
  padding: 8px 12px;
  background: #f9fbff;
}
.ok-text {
  color: #0b7a58;
}
.error-text {
  color: #b0322c;
}
.ops-search-samples {
  margin: 6px 0 0;
  padding-left: 20px;
  font-size: 12px;
  color: #33475f;
}
.ops-search-samples li {
  margin: 4px 0;
  word-break: break-word;
}
.ops-sample-url {
  margin-left: 6px;
  word-break: break-all;
}
</style>
