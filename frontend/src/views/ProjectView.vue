<template>
  <div v-if="project">
    <div class="between">
      <button class="link" @click="router.push('/projects')">← 项目中心</button>
      <div class="row">
        <span v-if="!project.mine" class="tag gray">共享只读</span>
        <template v-if="project.mine">
          <button class="project-edit-btn" data-testid="project-edit-chat" @click="editProject">修改</button>
        </template>
      </div>
    </div>
    <h1 style="margin-top: 12px" data-testid="project-title">{{ project.name }} · v{{ project.version }}</h1>
    <small class="muted">{{ project.owner_name }} · {{ project.share ? '企业共享' : '私有项目' }} · 配置版本 v{{ project.version }} · 当前数据 D{{ project.dataset_version }}</small>

    <section class="panel" style="margin-top: 14px">
      <div class="between">
        <h2 style="margin: 0">训练数据 · D{{ project.dataset.ver }}</h2>
        <button v-if="project.mine" class="small" data-testid="add-dataset-btn" @click="datasetOpen = true">手动添加</button>
      </div>
      <div class="scroll" style="margin-top: 8px">
        <table>
          <thead><tr><th>名称 / 类别</th><th>来源</th><th>目录</th><th>权重</th><th>采样占比</th></tr></thead>
          <tbody>
            <tr v-for="(r, i) in pagedDatasetRows" :key="datasetStart + i">
              <td>{{ r[0] }} / {{ r[1] }}</td>
              <td>{{ ['本地', 'Agent 生成', '公网'][Number(r[4])] }}</td>
              <td><span class="code-inline">{{ r[2] }}</span></td>
              <td>{{ r[3] }}</td>
              <td>{{ ratioOf(project.dataset.rows, r) }}</td>
            </tr>
            <tr v-if="!pagedDatasetRows.length"><td colspan="5" class="empty">尚无训练数据目录。</td></tr>
          </tbody>
        </table>
      </div>
      <div class="review-pager" data-testid="dataset-pager">
        <button class="small" data-testid="dataset-prev" :disabled="datasetPage <= 1" @click="goDatasetPage(-1)">‹ 上一页</button>
        <el-select
          :model-value="datasetPageSize"
          size="small"
          style="width: 124px"
          data-testid="dataset-page-size"
          @change="(v: any) => setDatasetPageSize(Number(v))"
        >
          <el-option v-for="n in PAGE_SIZES" :key="n" :label="`${n} 条 / 页`" :value="n" />
        </el-select>
        <button class="small" data-testid="dataset-next" :disabled="datasetPage >= datasetPages" @click="goDatasetPage(1)">下一页 ›</button>
        <small class="muted" data-testid="dataset-page-info">{{ pagerText(datasetRangeStart, datasetRangeEnd, datasetTotal, datasetPage, datasetPages) }}</small>
      </div>
      <small>按目录相对权重采样，验证与测试集不参与。追加数据会生成新的 D 版本，仅影响之后派发的实验；已派发实验保留启动时的数据快照。</small>
    </section>

    <section class="panel" data-testid="project-breeding-section">
      <div class="between">
        <div class="row" style="gap: 8px">
          <h2 style="margin: 0">数据繁衍</h2>
          <span v-if="breeding && breedingEnvBound" class="tag run" data-testid="breeding-env-badge">
            {{ breedingEnvBadgeLabel }}
          </span>
          <span v-else-if="breeding" class="tag gray" data-testid="breeding-env-badge">未绑定繁衍环境</span>
        </div>
        <div v-if="breeding && breeding.can_manage" class="row" style="gap: 8px">
          <button class="small" data-testid="breeding-open-config-btn" @click="openBreedingConfigDialog">
            繁衍配置
          </button>
          <button
            class="primary small"
            data-testid="breeding-new-task-btn"
            :disabled="!breedingCanCreate"
            :title="breedingCreateDisabledReason"
            @click="openBreedingTaskDialog"
          >
            ＋ 新建繁衍任务
          </button>
        </div>
      </div>
      <small class="muted" style="display: block; margin-top: 4px">
        基于选定的原始语料目录调用项目自己的繁衍命令，输入/输出都是目录；项目级黑名单会随任务传入工具；成功后平台自动把输出目录登记为新的训练数据源并生成新的数据版本 D（无需人工审核）。
      </small>
      <p v-if="breedingError" class="failure-box" role="alert" data-testid="breeding-error">{{ breedingError }}</p>
      <p v-if="breedingLoading && !breeding" class="muted" data-testid="breeding-loading">加载数据繁衍信息中…</p>
      <template v-if="breeding">
        <p v-if="!breedingEnvBound" class="failure-box" role="alert" data-testid="breeding-env-missing">
          需先在项目绑定繁衍环境后才能运行数据繁衍。
        </p>
        <p
          v-else-if="!breeding.config.command.trim() && breeding.can_manage"
          class="muted"
          style="margin: 6px 0 0"
          data-testid="breeding-command-missing"
        >
          请先配置并保存繁衍命令后再新建任务。
        </p>
        <div v-if="breedingEnvs.length" style="margin-top: 8px" data-testid="breeding-env-list">
          <small class="muted">已绑定繁衍环境（新建任务时可多选，多个环境会并行执行并各自输出目录）：</small>
          <div class="row" style="gap: 6px; flex-wrap: wrap; margin-top: 4px">
            <span v-for="e in breedingEnvs" :key="e.id" class="tag run" :data-testid="'breeding-env-item-' + e.id">
              {{ e.name }}（进行中 {{ breedingEnvRunning(e) }}）
            </span>
          </div>
        </div>

        <p
          v-if="breeding.can_manage"
          class="muted breeding-config-summary"
          data-testid="breeding-config-summary"
        >
          繁衍命令：{{ breedingHasCommand ? '已配置' : '未配置' }}
          <span v-if="breedingHasCommand" class="breeding-config-summary-meta">
            · 黑名单 {{ breedingBlacklistCount }} 条 · 隔离保留 {{ breeding.config.quarantine_retention_days }} 天 · 超时 {{ breeding.config.timeout_seconds }} 秒
          </span>
          <span class="breeding-config-summary-hint">（点击右上角「繁衍配置」修改）</span>
        </p>
        <p v-else class="muted" style="margin: 8px 0 0" data-testid="breeding-readonly-note">
          仅项目所有者可配置数据繁衍并新建繁衍任务。
        </p>

        <div style="margin-top: 12px">
          <div class="between">
            <h3 style="margin: 0">繁衍任务</h3>
            <small v-if="breedingHasActive" class="muted">存在进行中的任务，每 3 秒自动刷新</small>
          </div>
          <div data-testid="breeding-tasks" style="margin-top: 8px">
            <div v-if="!breeding.tasks.length" class="empty" data-testid="breeding-empty">尚未运行数据繁衍任务</div>
            <div v-for="t in breeding.tasks" :key="t.id" class="breeding-task" :data-testid="'breeding-task-' + t.id">
              <div class="between">
                <div class="row" style="gap: 6px">
                  <b>{{ t.name }}</b>
                  <span
                    class="tag breeding-status"
                    :class="'is-' + t.status"
                    :data-testid="'breeding-task-status-' + t.id"
                  >{{ breedingStatusLabel(t.status) }}</span>
                  <span v-if="t.is_registered" class="tag run" :data-testid="'breeding-task-version-' + t.id">
                    {{ breedingRegisteredLabel(t) }}
                  </span>
                  <small v-if="t.category" class="muted">{{ t.category }}</small>
                </div>
                <div class="row" style="gap: 6px">
                  <button
                    v-if="breeding.can_manage && breedingTaskActive(t)"
                    class="small danger"
                    data-testid="breeding-cancel-btn"
                    :disabled="breedingCancelId !== null"
                    @click="cancelBreedingTask(t)"
                  >{{ breedingCancelId === t.id ? '取消中…' : '取消' }}</button>
                </div>
              </div>
              <div class="breeding-task-meta">
                <div><span>源目录</span><span class="code-inline">{{ t.source_path }}</span></div>
                <div v-if="breedingTaskEnvLabel(t)" :data-testid="'breeding-task-env-' + t.id">
                  <span>繁衍环境</span><span>{{ breedingTaskEnvLabel(t) }}</span>
                </div>
                <div v-if="breedingSummaryText(t)">
                  <span>样本统计</span><span :data-testid="'breeding-task-summary-' + t.id">{{ breedingSummaryText(t) }}</span>
                </div>
                <div v-if="t.error">
                  <span>失败原因</span><span class="breeding-task-error" :data-testid="'breeding-task-error-' + t.id">{{ t.error }}</span>
                </div>
              </div>
              <div v-if="breedingTaskOutputDirs(t).length" class="breeding-task-outputs" data-testid="breeding-task-outputs">
                <span class="breeding-task-outputs-label">输出目录</span>
                <div v-for="(dir, idx) in breedingTaskOutputDirs(t)" :key="dir + '-' + idx" class="breeding-task-output-row">
                  <span class="code-inline" :data-testid="'breeding-task-output-' + idx">{{ dir }}</span>
                </div>
              </div>
              <div v-if="breedingTaskRuns(t).length" class="breeding-task-runs" data-testid="breeding-task-runs">
                <div v-for="r in breedingTaskRuns(t)" :key="r.id" class="breeding-run" :data-testid="'breeding-task-run-' + r.id">
                  <div class="row" style="gap: 6px; flex-wrap: wrap; align-items: center">
                    <b>{{ breedingRunEnvLabel(t, r) }}</b>
                    <span
                      class="tag breeding-status"
                      :class="'is-' + r.status"
                      :data-testid="'breeding-run-status-' + r.id"
                    >{{ breedingStatusLabel(r.status) }}</span>
                    <span v-if="r.is_registered" class="tag run" :data-testid="'breeding-run-version-' + r.id">
                      {{ breedingRunRegisteredLabel(r) }}
                    </span>
                  </div>
                  <div class="breeding-task-meta">
                    <div v-if="r.status === 'succeeded' && r.output_dir">
                      <span>输出目录</span><span class="code-inline" :data-testid="'breeding-run-output-' + r.id">{{ r.output_dir }}</span>
                    </div>
                    <div v-if="breedingRunSummaryText(r)">
                      <span>样本统计</span><span :data-testid="'breeding-run-summary-' + r.id">{{ breedingRunSummaryText(r) }}</span>
                    </div>
                    <div v-if="r.error">
                      <span>失败原因</span><span class="breeding-task-error" :data-testid="'breeding-run-error-' + r.id">{{ r.error }}</span>
                    </div>
                  </div>
                  <details v-if="r.log_tail" style="margin-top: 4px" :data-testid="'breeding-run-log-' + r.id">
                    <summary>日志末尾</summary>
                    <pre class="plain">{{ r.log_tail }}</pre>
                  </details>
                </div>
              </div>
              <details v-if="t.log_tail" style="margin-top: 4px" :data-testid="'breeding-task-log-' + t.id">
                <summary>日志末尾</summary>
                <pre class="plain">{{ t.log_tail }}</pre>
              </details>
            </div>
          </div>
        </div>
      </template>
    </section>

    <section class="panel">
      <div class="between">
        <div class="row" style="gap: 8px">
          <h2 style="margin: 0">独立测试集</h2>
          <span class="tag gray" data-testid="project-tests-count">共 {{ testsTotal }} 个</span>
        </div>
        <div class="row" style="gap: 8px">
          <small>只追加，不覆盖既有集合、指标或历史实验。</small>
          <button v-if="project.mine" class="small" data-testid="open-append-test" @click="openTestDialog">＋ 追加测试集</button>
        </div>
      </div>
      <div class="scroll" style="margin-top: 8px">
        <table data-testid="project-tests-table">
          <thead><tr><th>名称</th><th>目录</th><th>描述</th><th>操作</th></tr></thead>
          <tbody>
            <tr v-for="(t, i) in pagedTests" :key="testsStart + i">
              <td>
                <b>T{{ testsStart + i + 1 }} · {{ t[0] }}</b>
                <span class="tag" :class="kindTagClass(testKind(t))" :data-testid="'project-test-kind-' + (testsStart + i)">{{ testKindLabel(testKind(t), project.test_kind_options) }}</span>
              </td>
              <td><span class="code-inline">{{ t[1] }}</span></td>
              <td style="white-space: normal; min-width: 120px">
                <span v-if="testDesc(t)" data-testid="project-test-desc">{{ testDesc(t) }}</span>
                <span v-else class="muted">—</span>
              </td>
              <td>
                <div class="row" style="gap: 6px">
                  <select
                    v-if="project.mine && project.task_type === 'wake_word'"
                    :value="testKind(t)"
                    :data-testid="'test-kind-' + (testsStart + i)"
                    :disabled="testKindBusy === testsStart + i"
                    @change="changeTestKind(testsStart + i, ($event.target as HTMLSelectElement).value, $event.target as HTMLSelectElement)"
                  >
                    <option v-for="o in testKindOptions" :key="o.value" :value="o.value">{{ o.label }}</option>
                  </select>
                  <button
                    v-if="project.mine"
                    class="small danger"
                    :data-testid="'project-test-delete-' + (testsStart + i)"
                    :disabled="testDeleting !== null"
                    @click="deleteTest(t, testsStart + i)"
                  >
                    {{ testDeleting === testsStart + i ? '删除中…' : '删除' }}
                  </button>
                </div>
              </td>
            </tr>
            <tr v-if="!pagedTests.length">
              <td colspan="4" class="empty">{{ testsTotal ? '本页暂无数据' : '尚无独立测试集，点击「＋ 追加测试集」添加。' }}</td>
            </tr>
          </tbody>
        </table>
      </div>
      <div class="review-pager" data-testid="tests-pager">
        <button class="small" data-testid="tests-prev" :disabled="testsPage <= 1" @click="goTestsPage(-1)">‹ 上一页</button>
        <el-select
          :model-value="testsPageSize"
          size="small"
          style="width: 124px"
          data-testid="tests-page-size"
          @change="(v: any) => setTestsPageSize(Number(v))"
        >
          <el-option v-for="n in PAGE_SIZES" :key="n" :label="`${n} 条 / 页`" :value="n" />
        </el-select>
        <button class="small" data-testid="tests-next" :disabled="testsPage >= testsPages" @click="goTestsPage(1)">下一页 ›</button>
        <small class="muted" data-testid="tests-page-info">{{ pagerText(testsRangeStart, testsRangeEnd, testsTotal, testsPage, testsPages) }}</small>
      </div>
    </section>

    <section class="panel">
      <div class="between">
        <div class="row" style="gap: 8px">
          <h2 style="margin: 0">项目档案</h2>
          <span class="tag gray" data-testid="project-type-badge">{{ projectTypeLabel }}</span>
          <button
            v-if="project.mine"
            type="button"
            class="small"
            data-testid="project-type-edit"
            @click="openProjectTypeDialog"
          >修改类型</button>
        </div>
        <button v-if="project.mine" class="small" data-testid="project-profile-edit" @click="openProfileEdit">编辑档案</button>
      </div>
      <div class="info-grid" data-testid="project-info-grid">
        <div v-for="(f, i) in fields" :key="f" class="info-row" :data-testid="'project-info-row-' + i">
          <span class="info-label">{{ f }}</span>
          <span class="info-value">{{ project.info[i] || '—' }}</span>
        </div>
      </div>
    </section>

    <section class="panel" data-testid="project-env-section">
      <div class="between">
        <h2 style="margin: 0">训练环境</h2>
        <div class="row" style="gap: 4px; align-items: center">
          <span class="tag" :class="boundEnvId === null ? 'gray' : 'run'" data-testid="project-env-current">{{ boundLabel }}</span>
          <button
            v-if="project.mine"
            type="button"
            class="env-edit-icon"
            data-testid="train-env-edit"
            title="修改训练环境"
            aria-label="修改训练环境"
            @click="openTrainEnvDialog"
          >
            <svg viewBox="0 0 16 16" width="13" height="13" aria-hidden="true">
              <path fill="currentColor" d="M11.7 1.3a1 1 0 0 1 1.4 0l1.6 1.6a1 1 0 0 1 0 1.4l-8.6 8.6-3.6.9a.5.5 0 0 1-.6-.6l.9-3.6 8.9-8.3Zm-.7 2.4-7.6 7.1-.5 2 2-.5 7.1-7.6-1-1Z" />
            </svg>
          </button>
        </div>
      </div>
      <template v-if="project.mine">
        <small class="muted">绑定 SSH 远端训练环境后，本项目进入真实训练模式；解绑后退回模拟模式。训练环境统一在环境管理页维护。测试环境可与训练环境不同；未单独绑定则测试集与测试环境使用训练环境。繁衍环境、通用环境为相互独立的项目可选绑定（见下方对应面板）。</small>
        <div class="row" style="margin-top: 6px">
          <button class="link" data-testid="project-env-manage" @click="router.push('/environments')">管理训练环境 →</button>
        </div>
        <div v-if="boundEnv" class="kv" style="margin-top: 8px" data-testid="project-env-detail">
          <div><span>SSH 主机</span><span>{{ boundEnv.username }}@{{ boundEnv.host }}:{{ boundEnv.port }}</span></div>
          <div><span>远端工作目录</span><span>{{ boundEnv.remote_root }}</span></div>
          <div><span>参考工程目录</span><span>{{ boundEnv.reference_dir }}</span></div>
        </div>
        <p v-else-if="boundEnvId !== null" class="muted" style="margin: 8px 0 0" data-testid="project-env-detail-missing">
          已绑定环境 #{{ boundEnvId }}，主机信息未加载。
        </p>
        <p v-else class="muted" style="margin: 8px 0 0" data-testid="project-env-detail-missing">尚未绑定训练环境，项目处于模拟模式。</p>
      </template>
      <template v-else>
        <p style="margin: 6px 0 0">
          {{ boundEnv ? `当前绑定：${boundEnv.name}（${boundEnv.username}@${boundEnv.host}）` : '当前未绑定训练环境（模拟模式）。' }}
        </p>
      </template>
    </section>

    <section class="panel" data-testid="project-test-env-section">
      <div class="between">
        <h2 style="margin: 0">测试环境</h2>
        <div class="row" style="gap: 4px; align-items: center">
          <span class="tag" :class="boundTestEnvId === null ? 'gray' : 'run'" data-testid="project-test-env-current">{{ testEnvLabel }}</span>
          <button
            v-if="project.mine"
            type="button"
            class="env-edit-icon"
            data-testid="test-env-edit"
            title="修改测试环境"
            aria-label="修改测试环境"
            @click="openTestEnvDialog"
          >
            <svg viewBox="0 0 16 16" width="13" height="13" aria-hidden="true">
              <path fill="currentColor" d="M11.7 1.3a1 1 0 0 1 1.4 0l1.6 1.6a1 1 0 0 1 0 1.4l-8.6 8.6-3.6.9a.5.5 0 0 1-.6-.6l.9-3.6 8.9-8.3Zm-.7 2.4-7.6 7.1-.5 2 2-.5 7.1-7.6-1-1Z" />
            </svg>
          </button>
        </div>
      </div>
      <template v-if="project.mine">
        <small class="muted">独立测试环境用于运行独立测试集；未单独绑定则测试环境与训练环境相同。繁衍环境、通用环境为相互独立的项目可选绑定（见下方对应面板）。</small>
        <div v-if="boundTestEnv" class="kv" style="margin-top: 8px" data-testid="project-test-env-detail">
          <div><span>SSH 主机</span><span>{{ boundTestEnv.username }}@{{ boundTestEnv.host }}:{{ boundTestEnv.port }}</span></div>
          <div><span>远端工作目录</span><span>{{ boundTestEnv.remote_root }}</span></div>
          <div><span>参考工程目录</span><span>{{ boundTestEnv.reference_dir }}</span></div>
        </div>
        <p v-else-if="boundTestEnvId !== null" class="muted" style="margin: 8px 0 0" data-testid="project-test-env-detail-missing">
          已绑定测试环境 #{{ boundTestEnvId }}，主机信息未加载。
        </p>
        <p v-else class="muted" style="margin: 8px 0 0" data-testid="project-test-env-detail-missing">未单独绑定，测试环境与训练环境相同。</p>
      </template>
      <template v-else>
        <p style="margin: 6px 0 0">
          {{ boundTestEnv ? `当前测试环境：${boundTestEnv.name}（${boundTestEnv.username}@${boundTestEnv.host}）` : boundTestEnvId !== null ? `当前测试环境：环境 #${boundTestEnvId}` : '当前测试环境：与训练环境相同' }}
        </p>
      </template>
    </section>

    <section class="panel" data-testid="project-breed-env-section">
      <div class="between">
        <h2 style="margin: 0">繁衍环境</h2>
        <div class="row" style="gap: 4px; align-items: center">
          <span class="tag" :class="breedEnvIds.length ? 'run' : 'gray'" data-testid="project-breed-env-current">{{ breedEnvCurrentLabel }}</span>
          <button
            v-if="project.mine"
            type="button"
            class="env-edit-icon"
            data-testid="breed-env-edit"
            title="修改繁衍环境"
            aria-label="修改繁衍环境"
            @click="openBreedEnvDialog"
          >
            <svg viewBox="0 0 16 16" width="13" height="13" aria-hidden="true">
              <path fill="currentColor" d="M11.7 1.3a1 1 0 0 1 1.4 0l1.6 1.6a1 1 0 0 1 0 1.4l-8.6 8.6-3.6.9a.5.5 0 0 1-.6-.6l.9-3.6 8.9-8.3Zm-.7 2.4-7.6 7.1-.5 2 2-.5 7.1-7.6-1-1Z" />
            </svg>
          </button>
        </div>
      </div>
      <template v-if="project.mine">
        <small class="muted">繁衍环境用于运行数据繁衍任务，与训练环境、测试环境相互独立；可绑定多台并行执行繁衍任务，任务会分配到已绑定的繁衍环境。繁衍环境统一在环境管理页维护。</small>
        <div class="row" style="margin-top: 6px">
          <button class="link" data-testid="project-breed-env-manage" @click="router.push('/environments')">管理运行环境 →</button>
        </div>
        <div v-if="boundBreedEnvs.length" class="kv" style="margin-top: 8px" data-testid="project-breed-env-detail">
          <div v-for="e in boundBreedEnvs" :key="e.id" data-testid="project-breed-env-item">
            <span>{{ e.name }}</span>
            <span>{{ e.username }}@{{ e.host }}{{ e.port ? ':' + e.port : '' }} · {{ e.remote_root }}</span>
          </div>
        </div>
        <p v-else-if="breedEnvIds.length" class="muted" style="margin: 8px 0 0" data-testid="project-breed-env-detail-missing">
          已绑定 {{ breedEnvIds.length }} 台繁衍环境，主机信息未加载。
        </p>
        <p v-else class="muted" style="margin: 8px 0 0" data-testid="project-breed-env-empty">
          尚未绑定繁衍环境，绑定后才能运行数据繁衍任务。
        </p>
      </template>
      <template v-else>
        <p style="margin: 6px 0 0" data-testid="project-breed-env-readonly">
          {{ breedEnvIds.length ? `已绑定 ${breedEnvIds.length} 台繁衍环境` : '未绑定繁衍环境' }}
        </p>
      </template>
    </section>

    <section class="panel" data-testid="project-general-env-section">
      <div class="between">
        <h2 style="margin: 0">通用环境</h2>
        <div class="row" style="gap: 4px; align-items: center">
          <span class="tag" :class="generalEnvIds.length ? 'run' : 'gray'" data-testid="project-general-env-current">{{ generalEnvCurrentLabel }}</span>
          <button
            v-if="project.mine"
            type="button"
            class="env-edit-icon"
            data-testid="general-env-edit"
            title="修改通用环境"
            aria-label="修改通用环境"
            @click="openGeneralEnvDialog"
          >
            <svg viewBox="0 0 16 16" width="13" height="13" aria-hidden="true">
              <path fill="currentColor" d="M11.7 1.3a1 1 0 0 1 1.4 0l1.6 1.6a1 1 0 0 1 0 1.4l-8.6 8.6-3.6.9a.5.5 0 0 1-.6-.6l.9-3.6 8.9-8.3Zm-.7 2.4-7.6 7.1-.5 2 2-.5 7.1-7.6-1-1Z" />
            </svg>
          </button>
        </div>
      </div>
      <template v-if="project.mine">
        <small class="muted">通用环境与训练/测试/繁衍环境相互独立，可绑定多台；协调者可通过 read_project_config 查看已绑定的通用环境，并使用文件工具（list_files / read_file / search_files / write_file / edit_file）和 run_bash 在通用环境上读写已授权目录。</small>
        <div class="row" style="margin-top: 6px">
          <button class="link" data-testid="project-general-env-manage" @click="router.push('/environments')">管理运行环境 →</button>
        </div>
        <div v-if="boundGeneralEnvs.length" class="kv" style="margin-top: 8px" data-testid="project-general-env-detail">
          <div v-for="e in boundGeneralEnvs" :key="e.id" data-testid="project-general-env-item">
            <span>{{ e.name }}</span>
            <span>{{ e.username }}@{{ e.host }}{{ e.port ? ':' + e.port : '' }} · {{ e.remote_root }}</span>
          </div>
        </div>
        <p v-else-if="generalEnvIds.length" class="muted" style="margin: 8px 0 0" data-testid="project-general-env-detail-missing">
          已绑定 {{ generalEnvIds.length }} 台通用环境，主机信息未加载。
        </p>
        <p v-else class="muted" style="margin: 8px 0 0" data-testid="project-general-env-empty">
          尚未绑定通用环境
        </p>
      </template>
      <template v-else>
        <p style="margin: 6px 0 0" data-testid="project-general-env-readonly">
          {{ generalEnvIds.length ? `已绑定 ${generalEnvIds.length} 台通用环境` : '未绑定通用环境' }}
        </p>
      </template>
    </section>

    <section class="panel" data-testid="project-contract-card">
      <div class="between">
        <h2 style="margin: 0">训练契约</h2>
        <div class="row" style="gap: 6px; align-items: center">
          <span
            class="tag"
            :class="projectContract ? (projectContract.ok ? 'run' : 'fail') : 'gray'"
            data-testid="project-contract-status"
          >{{ contractStatusLabel }}</span>
          <button
            v-if="project.mine"
            type="button"
            class="small"
            data-testid="project-contract-validate"
            :disabled="contractChecking"
            @click="checkContract"
          >{{ contractChecking ? '校验中…' : '校验契约' }}</button>
          <button
            v-if="project.mine && project.env_id"
            type="button"
            class="small"
            data-testid="project-contract-fix"
            :disabled="contractFixBusy || contractChecking"
            title="创建契约修复草稿，让项目修改 Agent 检查参考工程的 orbit_metrics.py 等契约脚本，并用 validate_training_contract 自检直至通过"
            @click="fixContractWithAgent"
          >{{ contractFixBusy ? '创建修复任务中…' : '让 Agent 自动修复契约' }}</button>
        </div>
      </div>
      <small class="muted">参考训练工程需提供 orbit_metrics.py、orbit_eval.py，训练入口按项目节奏（epoch 或 step）保存 checkpoint（如 epoch-XXXX.pt / step-XXXXXX.pt）并追加 checkpoints.jsonl；项目创建或修改完成前应通过校验。</small>
      <p v-if="contractError" class="failure-box" role="alert" data-testid="project-contract-error">{{ contractError }}</p>
      <template v-if="projectContract">
        <div class="kv" style="margin-top: 8px">
          <div><span>训练环境</span><span data-testid="project-contract-env">{{ projectContract.env_name || '—' }}</span></div>
          <div v-if="projectContract.test_env_name"><span>测试环境</span><span>{{ projectContract.test_env_name }}</span></div>
          <div><span>最近校验</span><span data-testid="project-contract-checked-at">{{ fmtDateTime(projectContract.checked_at) || '—' }}</span></div>
        </div>
        <p v-if="contractLegacy" class="muted" style="margin: 6px 0 0" data-testid="project-contract-legacy">
          当前契约按旧版规则校验通过，尚未按最新规则（真实执行 orbit_metrics.py 并检查训练期进度字段）校验；建议重新校验或让 Agent 自动修复契约。
        </p>
        <p v-if="projectContract.error" class="failure-box" role="alert" data-testid="project-contract-error-detail">{{ projectContract.error }}</p>
        <ul v-if="projectContract.checks.length" class="contract-checks">
          <li
            v-for="c in projectContract.checks"
            :key="c.name"
            class="contract-check"
            :class="c.ok ? 'ok' : 'fail'"
            data-testid="project-contract-check"
          >
            <span class="contract-check-label">{{ c.label || c.name }}</span>
            <span class="tag" :class="c.ok ? 'run' : 'fail'">{{ c.ok ? '通过' : '未通过' }}</span>
            <small>{{ c.detail }}</small>
          </li>
        </ul>
      </template>
      <p v-else class="muted" style="margin: 8px 0 0" data-testid="project-contract-empty">
        尚未校验。{{ project.mine ? '点击「校验契约」检查参考训练工程。' : '项目属主可执行校验。' }}
      </p>
      <div v-if="project.mine" class="run-command-box" data-testid="project-run-command">
        <div class="row" style="justify-content: space-between; align-items: flex-start; gap: 10px">
          <div style="min-width: 0">
            <span>默认训练启动命令（可选）</span>
            <div class="mono" data-testid="project-run-command-value" style="margin-top: 4px; overflow-wrap: anywhere">
              {{ project.run_command || '未设置（留空使用平台默认）' }}
            </div>
            <small class="muted">支持占位符 {seed} {device} {script} {serial} {config} {gpu_count} {gpu_ids} {devices} {cuda_visible_devices}；已有 run.sh 时优先使用 run.sh。</small>
          </div>
          <button
            type="button"
            class="small"
            data-testid="project-run-command-edit"
            @click="openRunCommandDialog"
          >编辑命令</button>
        </div>
      </div>
    </section>

    <section class="panel">
      <div class="between">
        <h2 style="margin: 0">目标列表</h2>
        <div class="row" style="gap: 6px; margin-left: auto">
          <button class="small" data-testid="goal-filter-active" :class="{ on: goalFilter === 'active' }" @click="goalFilter = 'active'">进行中</button>
          <button class="small" data-testid="goal-filter-archived" :class="{ on: goalFilter === 'archived' }" @click="goalFilter = 'archived'">已归档</button>
          <button class="small" data-testid="goal-filter-all" :class="{ on: goalFilter === 'all' }" @click="goalFilter = 'all'">全部</button>
          <button v-if="project.mine" class="small primary" data-testid="project-new-goal" @click="targetOpen = true">＋ 新建目标</button>
        </div>
      </div>
      <div class="scroll" style="margin-top: 8px">
        <table>
          <thead><tr><th>目标</th><th>要求</th><th>配置</th><th>状态</th><th>运行</th><th>历史</th><th>实验图谱</th></tr></thead>
          <tbody>
            <tr v-for="g in visibleGoals" :key="g.id" class="clickable" :data-testid="'project-goal-row-' + g.id">
              <td>{{ g.name }} <span v-if="g.archived" class="tag gray">已归档</span></td>
              <td class="goal-desc" data-testid="project-goal-desc">{{ g.desc }}</td>
              <td>v{{ g.version }} · D{{ g.tests.length }} 测试集</td>
              <td><span class="em" :class="stateClass(g.state)">{{ g.state }}</span></td>
              <td>{{ g.live_count }}/{{ g.n }}</td>
              <td>{{ g.hist_count }}</td>
              <td><button class="link" :data-testid="'project-goal-graph-' + g.id" @click="router.push(`/goals/${g.id}`)">查看实验图谱 →</button></td>
            </tr>
            <tr v-if="!visibleGoals.length"><td colspan="7" class="empty">尚无研究目标，点击「新建目标」开始。</td></tr>
          </tbody>
        </table>
      </div>
    </section>

    <el-dialog
      v-model="typeDialogOpen"
      title="修改项目类型"
      width="min(480px, 96vw)"
      data-testid="project-type-dialog"
      @closed="typeSaving = false"
    >
      <form @submit.prevent="saveProjectType">
        <p class="muted" style="margin-top: 0">
          修改项目类型将生成新的配置版本；已有目标保持原指标定义，新建目标按新类型配置；切离语音唤醒会清空测试集类型。
        </p>
        <label style="display: block">
          项目类型
          <select v-model="typeDraft" data-testid="project-type-select" :disabled="typeSaving" style="margin-top: 6px; width: 100%">
            <option v-for="o in typeOptions" :key="o.value" :value="o.value">{{ o.label }}</option>
          </select>
        </label>
        <div class="row" style="justify-content: flex-end; margin-top: 12px">
          <button type="button" class="small" data-testid="project-type-cancel" :disabled="typeSaving" @click="typeDialogOpen = false">取消</button>
          <button type="button" class="small primary" data-testid="project-type-save" :disabled="!typeCanSave" @click="saveProjectType">
            {{ typeSaving ? '保存中…' : '保存' }}
          </button>
        </div>
      </form>
    </el-dialog>
    <el-dialog
      v-model="runCommandOpen"
      title="默认训练启动命令"
      width="min(640px, 96vw)"
      data-testid="project-run-command-dialog"
      @closed="runCommandSaving = false"
    >
      <form @submit.prevent="saveRunCommand">
        <p class="muted" style="margin-top: 0">
          可选。留空使用平台默认；例如 torchrun --nproc_per_node={gpu_count} train.py --seed {seed}。
          支持占位符 {seed} {device} {script} {serial} {config} {gpu_count} {gpu_ids} {devices} {cuda_visible_devices}；已有 run.sh 时优先使用 run.sh。
        </p>
        <label style="display: block">
          启动命令
          <input
            v-model="runCommandDraft"
            data-testid="project-run-command-input"
            placeholder="留空使用平台默认"
            maxlength="1000"
            style="margin-top: 6px; width: 100%"
          />
        </label>
        <div class="row" style="justify-content: flex-end; margin-top: 12px">
          <button type="button" class="small" data-testid="project-run-command-cancel" :disabled="runCommandSaving" @click="runCommandOpen = false">取消</button>
          <button
            type="button"
            class="small primary"
            data-testid="project-run-command-save"
            :disabled="runCommandSaving || runCommandDraft.trim() === (project.run_command || '')"
            @click="saveRunCommand"
          >{{ runCommandSaving ? '保存中…' : '保存' }}</button>
        </div>
      </form>
    </el-dialog>
    <el-dialog
      v-model="profileOpen"
      title="编辑项目档案"
      width="min(640px, 96vw)"
      data-testid="project-profile-dialog"
      @closed="profileSaving = false"
    >
      <form @submit.prevent="saveProfile">
        <p class="muted" style="margin-top: 0">
          修改会生成新的配置版本；已有目标继续沿用原配置版本，新目标使用修改后的版本；训练数据、测试集与环境绑定保持不变；研究任务不能跨领域修改。
        </p>
        <template v-for="(f, i) in fields" :key="f">
          <label v-if="i === 0">
            {{ f }}
            <input v-model="profileValues[0]" data-testid="project-profile-field-0" maxlength="80" />
          </label>
          <label v-else>
            {{ f }}
            <textarea v-model="profileValues[i]" :data-testid="'project-profile-field-' + i" rows="2" maxlength="600" />
          </label>
        </template>
        <p v-if="profileError" role="alert" data-testid="project-profile-error" style="color: #b0322c">{{ profileError }}</p>
        <div class="row" style="justify-content: flex-end">
          <button type="button" data-testid="project-profile-cancel" :disabled="profileSaving" @click="profileOpen = false">取消</button>
          <button type="submit" class="primary" data-testid="project-profile-save" :disabled="!profileCanSave || profileSaving">
            {{ profileSaving ? '保存中…' : '保存' }}
          </button>
        </div>
      </form>
    </el-dialog>
    <el-dialog
      v-model="testOpen"
      title="追加独立测试集"
      width="min(560px, 96vw)"
      destroy-on-close
      data-testid="append-test-dialog"
      @closed="resetTestForm"
    >
      <p class="muted" style="margin-top: 0">
        只追加，不覆盖既有集合、指标或历史实验；追加会生成新的配置版本，旧目标与旧实验保留启动时的快照。
      </p>
      <label>
        测试集名称
        <input v-model.trim="newTestName" data-testid="add-test-name" placeholder="例如 噪声场景" maxlength="80" />
      </label>
      <label>
        独立目录
        <input v-model.trim="newTestPath" data-testid="add-test-path" placeholder="例如 /data/test_noise" maxlength="300" />
      </label>
      <label>
        描述（可选）
        <input v-model.trim="newTestDesc" data-testid="add-test-desc" placeholder="例如 噪声场景，仅用于最终验收" maxlength="300" />
      </label>
      <label v-if="project.task_type === 'wake_word'">
        测试集类型
        <select v-model="newTestKind" data-testid="add-test-kind">
          <option v-for="o in testKindOptions" :key="o.value" :value="o.value">{{ o.label }}</option>
        </select>
      </label>
      <template v-if="project.task_type === 'wake_word' || project.task_type === 'asr'">
        <p class="muted" style="margin: 8px 0 0; font-size: 12px">
          测试集统计（可选，用于换算 FA/小时、唤醒率置信区间与按词数加权 WER/CER；填 0 或留空表示未登记）：
        </p>
        <div class="form-grid">
          <label v-if="project.task_type === 'wake_word'">
            唤醒正样本数
            <input v-model.number="newTestMeta.positive_count" data-testid="add-test-positive-count" type="number" min="0" step="1" placeholder="例如 1000" />
          </label>
          <label>
            总时长（小时）
            <input v-model.number="newTestMeta.duration_hours" data-testid="add-test-duration-hours" type="number" min="0" step="0.1" placeholder="例如 24（误唤醒测试集/ASR）" />
          </label>
          <label>
            总词数（WER 权重）
            <input v-model.number="newTestMeta.word_count" data-testid="add-test-word-count" type="number" min="0" step="1" placeholder="ASR 词数" />
          </label>
          <label>
            总字数（CER 权重）
            <input v-model.number="newTestMeta.char_count" data-testid="add-test-char-count" type="number" min="0" step="1" placeholder="ASR 字数" />
          </label>
        </div>
      </template>
      <p v-if="testError" role="alert" data-testid="test-error" style="color: #b0322c; margin: 6px 0 0">{{ testError }}</p>
      <div v-if="testCheck || testCheckError" style="margin-top: 8px; max-height: 240px; overflow: auto" data-testid="test-check-panel">
        <small data-testid="test-check-msg" :class="testCheckError ? '' : 'muted'" :style="testCheckError ? 'color: #b0322c' : ''">{{ testCheckError || testCheckMessage }}</small>
        <div v-if="testCheck && testCheck.items.length" style="margin-top: 6px">
          <div v-for="(it, i) in testCheck.items" :key="i" class="row" data-testid="test-check-item" style="gap: 6px; margin: 4px 0; flex-wrap: wrap">
            <span class="tag" :class="checkTagClass(it)">{{ checkIcon(it) }}</span>
            <b>{{ it.name }}</b>
            <span class="code-inline">{{ it.path }}</span>
            <small v-if="it.description" class="muted">{{ it.description }}</small>
            <small v-if="it.error" style="color: #b0322c">{{ it.error }}</small>
          </div>
        </div>
      </div>
      <div class="row" style="justify-content: flex-end; margin-top: 14px">
        <button data-testid="check-tests-btn" :disabled="testChecking" @click="checkTests">{{ testChecking ? '校验中…' : '校验测试集' }}</button>
        <button data-testid="append-test-cancel" :disabled="testBusy" @click="testOpen = false">取消</button>
        <button class="primary" data-testid="append-test-btn" :disabled="testBusy" @click="appendTest">
          {{ testBusy ? '追加中…' : '追加测试集' }}
        </button>
      </div>
    </el-dialog>
    <!-- 删除独立测试集确认：与「追加独立测试集」同一套页内弹窗视觉，不使用 ElMessageBox -->
    <el-dialog
      v-model="deleteOpen"
      title="删除测试集"
      width="min(460px, 96vw)"
      destroy-on-close
      data-testid="delete-test-dialog"
      :close-on-click-modal="testDeleting === null"
      @closed="resetDeleteDialog"
    >
      <p class="muted" style="margin-top: 0">删除后该测试集不再参与后续实验；已派发实验与旧目标保留启动时的测试集快照。</p>
      <p v-if="deleteTarget" style="margin: 0" data-testid="delete-test-name">
        确认删除测试集「<b>{{ deleteTarget.name }}</b>」？
      </p>
      <div class="between" style="margin-top: 14px">
        <button type="button" data-testid="delete-test-cancel" :disabled="testDeleting !== null" @click="deleteOpen = false">取消</button>
        <button type="button" class="danger" data-testid="delete-test-confirm" :disabled="testDeleting !== null" @click="confirmDeleteTest">
          {{ testDeleting !== null ? '删除中…' : '删除' }}
        </button>
      </div>
    </el-dialog>
    <el-dialog
      v-model="trainEnvOpen"
      title="修改训练环境"
      width="min(560px, 96vw)"
      destroy-on-close
      data-testid="train-env-dialog"
    >
      <p class="muted" style="margin-top: 0">
        选择要绑定的 SSH 训练环境：保存后本项目进入真实训练模式，解绑后退回模拟模式。训练环境在环境管理页维护。
      </p>
      <label>
        训练环境（仅列出「训练环境」类型的机器）
        <select v-model="selectedEnvId" class="project-env-select" data-testid="project-env-select">
          <option value="">未绑定（模拟模式）</option>
          <option v-for="e in trainingEnvChoices" :key="e.id" :value="String(e.id)">
            {{ e.name }} · {{ e.username }}@{{ e.host }}:{{ e.port }}
          </option>
        </select>
      </label>
      <small v-if="envLoadError" style="color: #b0322c; display: block; margin-top: 6px" data-testid="project-env-error">{{ envLoadError }}</small>
      <div class="row" style="justify-content: flex-end; margin-top: 14px; gap: 8px">
        <button data-testid="project-env-unbind" :disabled="envSaving || boundEnvId === null" @click="unbindEnv">解绑</button>
        <button data-testid="train-env-cancel" :disabled="envSaving" @click="trainEnvOpen = false">取消</button>
        <button class="primary" data-testid="project-env-save" :disabled="envSaving" @click="saveEnv">{{ envSaving ? '保存中…' : '保存绑定' }}</button>
      </div>
    </el-dialog>
    <el-dialog
      v-model="testEnvOpen"
      title="修改测试环境"
      width="min(560px, 96vw)"
      destroy-on-close
      data-testid="test-env-dialog"
    >
      <p class="muted" style="margin-top: 0">
        独立测试环境用于运行独立测试集；选择「与训练环境相同」表示不单独绑定。
      </p>
      <label>
        测试环境（仅列出「测试环境」类型的机器）
        <select v-model="selectedTestEnvId" class="project-env-select" data-testid="project-test-env-select">
          <option value="">与训练环境相同</option>
          <option v-for="e in testEnvChoices" :key="e.id" :value="String(e.id)">
            {{ e.name }} · {{ e.username }}@{{ e.host }}:{{ e.port }}
          </option>
        </select>
      </label>
      <small v-if="testEnvError" style="color: #b0322c; display: block; margin-top: 6px" data-testid="project-test-env-error">{{ testEnvError }}</small>
      <div class="row" style="justify-content: flex-end; margin-top: 14px; gap: 8px">
        <button data-testid="project-test-env-unbind" :disabled="testEnvSaving || boundTestEnvId === null" @click="unbindTestEnv">解除（与训练环境相同）</button>
        <button data-testid="test-env-cancel" :disabled="testEnvSaving" @click="testEnvOpen = false">取消</button>
        <button class="primary" data-testid="project-test-env-save" :disabled="testEnvSaving" @click="saveTestEnv">{{ testEnvSaving ? '保存中…' : '保存绑定' }}</button>
      </div>
    </el-dialog>
    <el-dialog
      v-model="breedEnvOpen"
      title="修改繁衍环境"
      width="min(560px, 96vw)"
      destroy-on-close
      data-testid="breed-env-dialog"
      :close-on-click-modal="!breedEnvSaving"
    >
      <p class="muted" style="margin-top: 0">
        可同时勾选多台繁衍环境；数据繁衍任务会分配到这些环境并行执行，未指定环境时自动选择当前进行中任务最少的繁衍环境。繁衍环境在环境管理页维护。
      </p>
      <small v-if="envLoadError" style="color: #b0322c; display: block; margin-bottom: 6px" data-testid="breed-env-load-error">{{ envLoadError }}</small>
      <p v-if="!breedingEnvOptions.length" class="muted" style="margin: 6px 0" data-testid="breed-env-empty-hint">
        暂无「繁衍环境」类型的运行环境，请先前往环境管理页新建繁衍环境。
      </p>
      <div v-else class="breed-env-options" data-testid="breed-env-options">
        <label v-for="e in breedingEnvOptions" :key="e.id" class="breed-env-option" :data-testid="'breed-env-option-' + e.id">
          <input v-model="selectedBreedEnvIds" type="checkbox" :value="e.id" :disabled="breedEnvSaving" />
          <span>
            <b>{{ e.name }}</b>
            <small class="muted">{{ e.username }}@{{ e.host }}{{ e.port ? ':' + e.port : '' }}</small>
          </span>
        </label>
      </div>
      <p v-if="breedEnvError" role="alert" data-testid="project-breed-env-error" style="color: #b0322c; margin: 6px 0 0">
        {{ breedEnvError }}
      </p>
      <div class="row" style="justify-content: flex-end; margin-top: 14px; gap: 8px">
        <button data-testid="breed-env-cancel" :disabled="breedEnvSaving" @click="breedEnvOpen = false">取消</button>
        <button class="primary" data-testid="project-breed-env-save" :disabled="breedEnvSaving || !breedingEnvOptions.length" @click="saveBreedEnvs">
          {{ breedEnvSaving ? '保存中…' : '保存绑定' }}
        </button>
      </div>
    </el-dialog>
    <el-dialog
      v-model="generalEnvOpen"
      title="修改通用环境"
      width="min(560px, 96vw)"
      destroy-on-close
      data-testid="general-env-dialog"
      :close-on-click-modal="!generalEnvSaving"
    >
      <p class="muted" style="margin-top: 0">
        可同时勾选多台通用环境；协调者可通过 read_project_config 查看已绑定的通用环境，并使用文件工具（可读写）与 run_bash 在通用环境上读写已授权目录。通用环境在环境管理页维护。
      </p>
      <small v-if="envLoadError" style="color: #b0322c; display: block; margin-bottom: 6px" data-testid="general-env-load-error">{{ envLoadError }}</small>
      <p v-if="!generalEnvOptions.length" class="muted" style="margin: 6px 0" data-testid="general-env-empty-hint">
        暂无「通用环境」类型的运行环境，请先在环境管理页新建通用环境。
      </p>
      <div v-else class="breed-env-options" data-testid="general-env-options">
        <label v-for="e in generalEnvOptions" :key="e.id" class="breed-env-option" :data-testid="'general-env-option-' + e.id">
          <input v-model="selectedGeneralEnvIds" type="checkbox" :value="e.id" :disabled="generalEnvSaving" />
          <span>
            <b>{{ e.name }}</b>
            <small class="muted">{{ e.username }}@{{ e.host }}{{ e.port ? ':' + e.port : '' }}</small>
          </span>
        </label>
      </div>
      <p v-if="generalEnvError" role="alert" data-testid="project-general-env-error" style="color: #b0322c; margin: 6px 0 0">
        {{ generalEnvError }}
      </p>
      <div class="row" style="justify-content: flex-end; margin-top: 14px; gap: 8px">
        <button data-testid="general-env-cancel" :disabled="generalEnvSaving" @click="generalEnvOpen = false">取消</button>
        <button class="primary" data-testid="general-env-save" :disabled="generalEnvSaving || !generalEnvOptions.length" @click="saveGeneralEnvs">
          {{ generalEnvSaving ? '保存中…' : '保存绑定' }}
        </button>
      </div>
    </el-dialog>
    <el-dialog
      v-model="breedingTaskOpen"
      title="新建数据繁衍任务"
      width="min(640px, 96vw)"
      destroy-on-close
      data-testid="breeding-task-dialog"
      :close-on-click-modal="!breedingCreating"
      @closed="resetBreedingTaskForm"
    >
      <p class="muted" style="margin-top: 0">
        基于选定的原始语料目录运行项目繁衍命令，可在多个繁衍环境上并行执行并各自输出目录；成功后自动登记所有成功输出目录为新的训练数据源并生成新的数据版本 D。
      </p>
      <div class="breeding-env-picker">
        <div class="between" style="gap: 8px">
          <span>繁衍环境（可多选，至少选择一台；每个环境会并行执行并各自输出目录）</span>
          <span class="row" style="gap: 4px">
            <button
              type="button"
              class="link"
              data-testid="breeding-env-select-all"
              :disabled="breedingCreating"
              @click="selectAllBreedingEnvs"
            >全选</button>
            <button
              type="button"
              class="link"
              data-testid="breeding-env-clear-all"
              :disabled="breedingCreating"
              @click="clearBreedingEnvSelection"
            >全不选</button>
          </span>
        </div>
        <div v-if="breedingEnvChoices.length" class="breed-env-options" data-testid="breeding-env-options" style="margin-top: 4px">
          <label v-for="e in breedingEnvChoices" :key="e.id" class="breed-env-option" :data-testid="'breeding-env-option-' + e.id">
            <input
              v-model="breedingEnvIds"
              type="checkbox"
              :value="e.id"
              :disabled="breedingCreating"
              :data-testid="'breeding-env-checkbox-' + e.id"
              @change="breedingCreateError = ''"
            />
            <span>{{ e.name }} · {{ e.host }}（进行中 {{ breedingEnvRunning(e) }}）</span>
          </label>
        </div>
        <p v-else class="muted" style="margin: 4px 0 0" data-testid="breeding-env-options-empty">暂无可选的繁衍环境</p>
      </div>
      <label>
        原始语料目录
        <select v-model="breedingSourcePath" data-testid="breeding-source-select">
          <option value="">请选择训练数据源目录</option>
          <option v-for="o in breedingSourceOptions" :key="o.path" :value="o.path">
            {{ o.name }} / {{ o.category || '未分类' }} · {{ o.path }}
          </option>
        </select>
      </label>
      <label>
        自定义目录（可选，填写后优先于上方选择）
        <input v-model="breedingSourceCustom" data-testid="breeding-source-custom" placeholder="例如 /data/raw_audio" maxlength="500" />
      </label>
      <div class="form-grid">
        <label>
          任务名称（可选）
          <input v-model="breedingTaskName" data-testid="breeding-task-name" placeholder="留空自动命名" maxlength="120" />
        </label>
        <label>
          采样权重
          <input v-model.number="breedingWeight" type="number" min="0" step="any" data-testid="breeding-weight" />
        </label>
      </div>
      <label>
        任务参数 params（可选，JSON 对象；留空为 {}）
        <textarea v-model="breedingTaskParams" rows="3" data-testid="breeding-task-params" placeholder='例如 {"seed": 42}' />
      </label>
      <p v-if="breedingCreateError" role="alert" data-testid="breeding-create-error" style="color: #b0322c; margin: 6px 0 0">
        {{ breedingCreateError }}
      </p>
      <div class="row" style="justify-content: flex-end; margin-top: 14px; gap: 8px">
        <button data-testid="breeding-create-cancel" :disabled="breedingCreating" @click="breedingTaskOpen = false">取消</button>
        <button class="primary" data-testid="breeding-create-task-btn" :disabled="breedingCreating" @click="createBreedingTask">
          {{ breedingCreating ? '创建中…' : '开始繁衍' }}
        </button>
      </div>
    </el-dialog>
    <el-dialog
      v-model="breedingConfigOpen"
      title="数据繁衍配置"
      width="min(640px, 96vw)"
      destroy-on-close
      data-testid="breeding-config-dialog"
      :close-on-click-modal="!breedingSaving"
      @closed="onBreedingConfigClosed"
    >
      <div v-if="breeding && breeding.can_manage" data-testid="breeding-config">
        <small class="muted" style="display: block; margin-bottom: 8px">
          命令模板支持占位符
          <span class="code-inline">{input}</span>
          <span class="code-inline">{output}</span>
          <span class="code-inline">{work_dir}</span>
          <span class="code-inline">{config}</span>
          <span class="code-inline">{blacklist}</span>
          <span class="code-inline">{quarantine}</span>
          ；输入与输出均为目录。新建任务时可勾选一个或多个已绑定的繁衍环境，每个环境并行执行同一命令并各自输出目录；任务完成后所有成功输出目录都会自动登记为新的训练数据源。
        </small>
        <div class="breeding-config-scroll">
          <div class="form-grid" style="margin-top: 6px">
            <label style="grid-column: 1 / -1">
              繁衍命令模板
              <textarea
                v-model="breedingCommand"
                rows="3"
                data-testid="breeding-command"
                placeholder="python /opt/breed/run.py --input {input} --output {output} --blacklist {blacklist}"
              />
            </label>
            <label style="grid-column: 1 / -1">
              命令工作目录（可选，留空使用任务工作目录）
              <input v-model="breedingCommandCwd" data-testid="breeding-command-cwd" placeholder="例如 /opt/breed" maxlength="500" />
            </label>
            <label style="grid-column: 1 / -1">
              项目级黑名单条目（每行一条）
              <textarea
                v-model="breedingBlacklistEntries"
                rows="3"
                data-testid="breeding-blacklist-entries"
                placeholder="每行一条黑名单条目"
              />
            </label>
            <label style="grid-column: 1 / -1">
              黑名单远端路径（每行一个）
              <textarea
                v-model="breedingBlacklistPaths"
                rows="2"
                data-testid="breeding-blacklist-paths"
                placeholder="每行一个远端黑名单路径"
              />
            </label>
            <label>
              隔离样本保留天数（0 表示永久保留）
              <input v-model.number="breedingRetentionDays" type="number" min="0" step="1" data-testid="breeding-retention-days" />
            </label>
            <label>
              超时秒数
              <input v-model.number="breedingTimeout" type="number" min="0" step="1" data-testid="breeding-timeout" />
            </label>
          </div>
        </div>
        <p v-if="breedingConfigError" role="alert" data-testid="breeding-config-error" style="color: #b0322c; margin: 6px 0 0">
          {{ breedingConfigError }}
        </p>
        <div class="row" style="justify-content: flex-end; margin-top: 14px; gap: 8px">
          <button data-testid="breeding-config-cancel" :disabled="breedingSaving" @click="breedingConfigOpen = false">取消</button>
          <button class="primary" data-testid="breeding-save-config-btn" :disabled="breedingSaving" @click="saveBreedingConfig">
            {{ breedingSaving ? '保存中…' : '保存配置' }}
          </button>
        </div>
      </div>
    </el-dialog>
    <DatasetEditorDialog
      v-model="datasetOpen"
      :rows="project.dataset.rows"
      mode="project"
      :target-id="project.id"
      @saved="load"
    />
    <TargetDialog v-model="targetOpen" :project="targetForDialog" @created="(g) => router.push(`/goals/${g.id}`)" />
  </div>
  <div v-else class="empty">{{ loading ? '加载项目档案中…' : '项目不存在或不可见' }}</div>
</template>

<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import type { ComputedRef } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage } from 'element-plus/es/components/message/index'
import {
  api,
  bindProjectBreedEnvs,
  bindProjectEnv,
  bindProjectGeneralEnvs,
  bindProjectTestEnv,
  checkProjectTests,
  deleteProjectTest,
  listTrainingEnvs,
  validateProjectContract,
} from '../api/client'
import type {
  BreedingConfig,
  DataBreedingEnv,
  DataBreedingResponse,
  DataBreedingRun,
  DataBreedingTask,
  DataBreedingTaskSummary,
  Project,
  ProjectContract,
  ProjectTestsCheck,
  ProjectTestsCheckItem,
  TaskTypeOption,
  TestItem,
  TestKindOption,
  TrainingEnv,
  TrainingEnvRef,
} from '../api/types'
import DatasetEditorDialog from '../components/DatasetEditorDialog.vue'
import TargetDialog from '../components/TargetDialog.vue'
import { errText, fmtDateTime, ratioOf, stateClass, testKind, testKindLabel } from '../utils/format'
import { isLegacyContract } from '../utils/contract'
import { usePolling } from '../utils/usePolling'
import { setPageTitle } from '../utils/pageTitle'

const route = useRoute()
const router = useRouter()
const project = ref<Project | null>(null)

// 浏览器标签页标题：项目加载后显示项目名称，未加载/失败时回退到路由默认标题
watch(
  () => project.value?.name,
  (name) => setPageTitle(name || String(route.meta?.title || '项目档案')),
  { immediate: true },
)
const loading = ref(true)
const datasetOpen = ref(false)
const targetOpen = ref(false)
type GoalFilter = 'active' | 'archived' | 'all'
const goalFilter = ref<GoalFilter>('all')
const visibleGoals = computed(() => {
  const goals = (project.value?.goals || []) as any[]
  if (goalFilter.value === 'all') return goals
  return goals.filter((g) => (goalFilter.value === 'archived' ? !!g.archived : !g.archived))
})
const newTestName = ref('')
const newTestPath = ref('')
const newTestDesc = ref('')
const newTestKind = ref('wake')
const newTestMeta = reactive<{ positive_count: number | null; duration_hours: number | null; word_count: number | null; char_count: number | null }>({
  positive_count: null, duration_hours: null, word_count: null, char_count: null,
})
const testOpen = ref(false)
const testDeleting = ref<number | null>(null)
const deleteOpen = ref(false)
const deleteTarget = ref<{ name: string; index: number } | null>(null)
const testKindBusy = ref<number | null>(null)
const testBusy = ref(false)
const testError = ref('')
const testChecking = ref(false)
const testCheck = ref<ProjectTestsCheck | null>(null)
const testCheckError = ref('')
const contractChecking = ref(false)
const contractFixBusy = ref(false)
const contractError = ref('')
const runCommandDraft = ref('')
const runCommandSaving = ref(false)
const runCommandOpen = ref(false)

/** 打开启动命令编辑弹窗：回填当前命令 */
function openRunCommandDialog() {
  runCommandDraft.value = String(project.value?.run_command || '')
  runCommandOpen.value = true
}
watch(
  () => project.value?.run_command,
  (value) => {
    if (runCommandOpen.value) return
    runCommandDraft.value = String(value || '')
  },
  { immediate: true },
)
const projectContract = computed<ProjectContract | null>(() => project.value?.contract ?? null)
const contractStatusLabel = computed(() => {
  const c = projectContract.value
  if (!c) return '未校验'
  return c.ok ? '已通过' : '未通过'
})
/** 旧版规则校验通过的历史契约：仅提示建议重新校验，不阻塞既有项目启动实验（门禁语义不变） */
const contractLegacy = computed(() => {
  const c = projectContract.value
  return !!c && !!c.ok && isLegacyContract(c)
})
const envs = ref<TrainingEnv[]>([])
const selectedEnvId = ref('')
const envSaving = ref(false)
const envLoadError = ref('')
const trainEnvOpen = ref(false)
const selectedTestEnvId = ref('')
const testEnvSaving = ref(false)
const testEnvError = ref('')
const testEnvOpen = ref(false)
const breedEnvOpen = ref(false)
const selectedBreedEnvIds = ref<number[]>([])
const breedEnvSaving = ref(false)
const breedEnvError = ref('')
const generalEnvOpen = ref(false)
const selectedGeneralEnvIds = ref<number[]>([])
const generalEnvSaving = ref(false)
const generalEnvError = ref('')
const profileOpen = ref(false)
const profileValues = ref<string[]>(['', '', '', '', '', ''])
const profileSaving = ref(false)
const profileError = ref('')
const fields = ['项目名称', '研究任务', '训练环境', '数据与划分', '指标', '执行与约束']

/* ---------- 手写分页（不引入 el-pagination，复用全局 .review-pager 样式） ---------- */
const PAGE_SIZES = [5, 10, 20, 50, 100]

function usePager<T>(items: ComputedRef<T[]>, defaultSize = 5) {
  const pageSize = ref(defaultSize)
  const page = ref(1)
  const total = computed(() => items.value.length)
  const pages = computed(() => Math.max(1, Math.ceil(total.value / pageSize.value)))
  const start = computed(() => (page.value - 1) * pageSize.value)
  const rows = computed(() => items.value.slice(start.value, start.value + pageSize.value))
  const rangeStart = computed(() => (total.value ? start.value + 1 : 0))
  const rangeEnd = computed(() => Math.min(total.value, start.value + pageSize.value))
  // 数据变少或每页数量变化后把页码夹回有效范围
  watch([total, pageSize], () => {
    if (page.value > pages.value) page.value = pages.value
    if (page.value < 1) page.value = 1
  })
  function setPageSize(n: number) {
    pageSize.value = PAGE_SIZES.includes(Number(n)) ? Number(n) : defaultSize
    page.value = 1
  }
  function go(delta: number) {
    const next = page.value + delta
    if (next < 1 || next > pages.value) return
    page.value = next
  }
  return { pageSize, page, total, pages, start, rows, rangeStart, rangeEnd, setPageSize, go }
}

const datasetItems = computed<(string | number)[][]>(() => (project.value?.dataset.rows || []) as (string | number)[][])
const {
  page: datasetPage,
  pageSize: datasetPageSize,
  total: datasetTotal,
  pages: datasetPages,
  start: datasetStart,
  rows: pagedDatasetRows,
  rangeStart: datasetRangeStart,
  rangeEnd: datasetRangeEnd,
  setPageSize: setDatasetPageSize,
  go: goDatasetPage,
} = usePager(datasetItems)

const testItems = computed<TestItem[]>(() => (project.value?.tests || []) as TestItem[])
const {
  page: testsPage,
  pageSize: testsPageSize,
  total: testsTotal,
  pages: testsPages,
  start: testsStart,
  rows: pagedTests,
  rangeStart: testsRangeStart,
  rangeEnd: testsRangeEnd,
  setPageSize: setTestsPageSize,
  go: goTestsPage,
} = usePager(testItems)

function pagerText(start: number, end: number, total: number, page: number, pages: number): string {
  const range = total ? `第 ${start}-${end} 条 / 共 ${total} 条` : '共 0 条'
  return `${range} · 第 ${page} / ${pages} 页`
}

function testDesc(t: any): string {
  if (!Array.isArray(t)) return ''
  return String(t[2] ?? '').trim()
}

const PROJECT_TYPE_LABELS: Record<string, string> = {
  vision: '视觉',
  acoustic: '声学',
  generic: '通用',
  wake_word: '语音唤醒',
  asr: '语音识别',
}

const projectTypeLabel = computed(() => {
  const p = project.value
  if (!p) return ''
  if (p.task_type_label) return p.task_type_label
  if (p.task_type) return PROJECT_TYPE_LABELS[p.task_type] || p.task_type
  return '通用'
})

const DEFAULT_TYPE_OPTIONS: TaskTypeOption[] = [
  { value: 'vision', label: '视觉' },
  { value: 'acoustic', label: '声学' },
  { value: 'generic', label: '通用' },
  { value: 'wake_word', label: '语音唤醒' },
  { value: 'asr', label: '语音识别' },
]

const typeDraft = ref('')
const typeSaving = ref(false)
const typeDialogOpen = ref(false)

/** 打开项目类型编辑弹窗：回填当前类型 */
function openProjectTypeDialog() {
  typeDraft.value = String(project.value?.task_type ?? '')
  typeDialogOpen.value = true
}

const typeOptions = computed<TaskTypeOption[]>(() => {
  const p = project.value
  const raw = p?.task_type_options
  const base: TaskTypeOption[] = Array.isArray(raw) && raw.length
    ? raw.map((o) => ({ value: String(o.value ?? ''), label: String(o.label ?? o.value ?? '') }))
    : DEFAULT_TYPE_OPTIONS.map((o) => ({ ...o }))
  const cur = String(p?.task_type ?? '')
  if (cur && !base.some((o) => o.value === cur)) {
    base.push({ value: cur, label: PROJECT_TYPE_LABELS[cur] || p?.task_type_label || cur })
  }
  return base
})

const typeCanSave = computed(() => {
  const p = project.value
  if (!p || !p.mine || typeSaving.value) return false
  return typeDraft.value !== String(p.task_type ?? '')
})

watch(
  () => project.value?.task_type,
  (v) => {
    if (typeDialogOpen.value) return
    typeDraft.value = String(v ?? '')
  },
  { immediate: true },
)

async function saveProjectType() {
  const p = project.value
  if (!p || !typeCanSave.value) return
  const next = typeDraft.value
  typeSaving.value = true
  try {
    const res = await api.put<Project>(`/projects/${p.id}/task-type`, { task_type: next })
    if (res && typeof res === 'object' && (res as any).id != null) {
      project.value = res
      syncSelectedEnv()
      syncSelectedTestEnv()
    } else {
      await load()
    }
    typeDialogOpen.value = false
    ElMessage.success('项目类型已更新')
  } catch (e) {
    typeDraft.value = String(project.value?.task_type ?? p.task_type ?? '')
    ElMessage.error(errText(e))
  } finally {
    typeSaving.value = false
  }
}

const testKindOptions = computed<TestKindOption[]>(() => {
  const opts = project.value?.test_kind_options
  if (Array.isArray(opts) && opts.length) return opts
  return [
    { value: 'wake', label: '唤醒测试集' },
    { value: 'false_wake', label: '误唤醒测试集' },
    { value: '', label: '普通测试集' },
  ]
})

function kindTagClass(kind: string): string {
  if (kind === 'wake') return 'run'
  if (kind === 'false_wake') return 'best'
  return 'gray'
}

async function changeTestKind(i: number, kind: string, el?: HTMLSelectElement | null) {
  const p = project.value
  if (!p || testKindBusy.value !== null) return
  const prevKind = testKind(p.tests[i])
  if (kind === prevKind) return
  testKindBusy.value = i
  try {
    const res = await api.put<Project>(`/projects/${p.id}/tests/${i}/kind`, { kind })
    if (res && Array.isArray((res as any).tests)) {
      project.value = res
    } else if (Array.isArray(p.tests[i])) {
      p.tests[i] = [p.tests[i][0], p.tests[i][1], p.tests[i][2] ?? '', kind]
    }
    ElMessage.success('测试集类型已更新')
  } catch (e) {
    if (el) el.value = prevKind
    ElMessage.error(errText(e))
  } finally {
    testKindBusy.value = null
  }
}

const boundEnvId = computed<number | null>(() => {
  const p = project.value
  if (!p) return null
  if (p.env_id !== undefined && p.env_id !== null) return p.env_id
  if (p.env && p.env.id !== undefined && p.env.id !== null) return p.env.id
  return null
})

const boundEnv = computed<TrainingEnvRef | null>(() => {
  const p = project.value
  if (!p) return null
  const id = boundEnvId.value
  if (id !== null) {
    const found = envs.value.find((e) => e.id === id)
    if (found) return found
  }
  if (p.env && (id === null || p.env.id === id)) return p.env
  return null
})

const boundLabel = computed(() => {
  if (boundEnv.value) return `已绑定 · ${boundEnv.value.name}`
  if (boundEnvId.value !== null) return `已绑定 · 环境 #${boundEnvId.value}`
  return '未绑定（模拟模式）'
})

function syncSelectedEnv() {
  selectedEnvId.value = boundEnvId.value !== null ? String(boundEnvId.value) : ''
}

const boundTestEnvId = computed<number | null>(() => {
  const p = project.value
  if (!p) return null
  if (p.test_env_id !== undefined && p.test_env_id !== null) return p.test_env_id
  if (p.test_env && p.test_env.id !== undefined && p.test_env.id !== null) return p.test_env.id
  return null
})

const boundTestEnv = computed<TrainingEnvRef | null>(() => {
  const p = project.value
  if (!p) return null
  const id = boundTestEnvId.value
  if (id !== null) {
    const found = envs.value.find((e) => e.id === id)
    if (found) return found
  }
  if (p.test_env && (id === null || p.test_env.id === id)) return p.test_env
  return null
})

const testEnvLabel = computed(() => {
  if (boundTestEnv.value) return `已绑定 · ${boundTestEnv.value.name}`
  if (boundTestEnvId.value !== null) return `已绑定 · 环境 #${boundTestEnvId.value}`
  return '与训练环境相同'
})

const testCheckMessage = computed(() => {
  const c = testCheck.value
  if (!c) return ''
  const parts: string[] = []
  if (c.env_name) parts.push(`环境：${c.env_name}${c.is_separate ? '（独立测试环境）' : '（与训练环境相同）'}`)
  if (c.message) parts.push(c.message)
  return parts.join(' · ') || (c.available ? '校验完成' : '未绑定训练环境或测试环境')
})

function checkIcon(it: ProjectTestsCheckItem): string {
  if (it.exists === true) return it.is_dir ? '✓ 存在' : '✓ 存在（非目录）'
  if (it.exists === false) return '✗ 不存在'
  return '? 未检查'
}

function checkTagClass(it: ProjectTestsCheckItem): string {
  if (it.exists === true) return it.is_dir ? 'run' : 'warn'
  if (it.exists === false) return 'fail'
  return 'gray'
}

function syncSelectedTestEnv() {
  selectedTestEnvId.value = boundTestEnvId.value !== null ? String(boundTestEnvId.value) : ''
}

/* ---------- 项目繁衍环境（多选，独立于训练/测试环境） ---------- */
const breedEnvIds = computed<number[]>(() => {
  const p = project.value
  if (!p) return []
  const out: number[] = []
  const push = (v: any) => {
    const n = Number(v)
    if (Number.isInteger(n) && n > 0 && !out.includes(n)) out.push(n)
  }
  if (Array.isArray(p.breed_env_ids)) p.breed_env_ids.forEach(push)
  else if (Array.isArray(p.breed_envs)) p.breed_envs.forEach((e) => e && push(e.id))
  return out
})

const boundBreedEnvs = computed<TrainingEnvRef[]>(() => {
  const p = project.value
  if (!p) return []
  const ids = breedEnvIds.value
  if (!ids.length) return []
  const embedded = Array.isArray(p.breed_envs) ? p.breed_envs : []
  const out: TrainingEnvRef[] = []
  for (const id of ids) {
    const fromProject = embedded.find((e) => e && e.id === id)
    if (fromProject) {
      out.push(fromProject)
      continue
    }
    const fromList = envs.value.find((e) => e.id === id)
    if (fromList) {
      const ref = toEnvRef(fromList)
      if (ref) out.push(ref)
    }
  }
  return out
})

const breedEnvCurrentLabel = computed(() => (breedEnvIds.value.length ? `已绑定 ${breedEnvIds.value.length} 台` : '未绑定'))

function openBreedEnvDialog() {
  if (!project.value || !project.value.mine) return
  breedEnvError.value = ''
  selectedBreedEnvIds.value = [...breedEnvIds.value]
  breedEnvOpen.value = true
}

async function saveBreedEnvs() {
  const p = project.value
  if (!p || breedEnvSaving.value) return
  breedEnvError.value = ''
  const chosen = new Set(selectedBreedEnvIds.value.map((v) => Number(v)).filter((n) => Number.isInteger(n) && n > 0))
  // 保持 envs 顺序（同时去重），不在当前列表中的 id 不提交
  const envIds: number[] = []
  for (const e of envs.value) {
    if (chosen.has(e.id) && !envIds.includes(e.id)) envIds.push(e.id)
  }
  breedEnvSaving.value = true
  try {
    const res = await bindProjectBreedEnvs(p.id, envIds)
    const savedIds = res && Array.isArray(res.breed_env_ids) ? res.breed_env_ids : envIds
    p.breed_env_ids = savedIds
    p.breed_envs = savedIds
      .map((id) => toEnvRef(envs.value.find((e) => e.id === id)))
      .filter((e): e is TrainingEnvRef => !!e)
    breedEnvOpen.value = false
    ElMessage.success('繁衍环境已保存')
    await load()
  } catch (e) {
    breedEnvError.value = errText(e)
  } finally {
    breedEnvSaving.value = false
  }
}

/* ---------- 项目通用环境（多选，独立于训练/测试/繁衍环境） ---------- */
const generalEnvIds = computed<number[]>(() => {
  const p = project.value
  if (!p) return []
  const out: number[] = []
  const push = (v: any) => {
    const n = Number(v)
    if (Number.isInteger(n) && n > 0 && !out.includes(n)) out.push(n)
  }
  if (Array.isArray(p.general_env_ids)) p.general_env_ids.forEach(push)
  else if (Array.isArray(p.general_envs)) p.general_envs.forEach((e) => e && push(e.id))
  return out
})

const boundGeneralEnvs = computed<TrainingEnvRef[]>(() => {
  const p = project.value
  if (!p) return []
  const ids = generalEnvIds.value
  if (!ids.length) return []
  const embedded = Array.isArray(p.general_envs) ? p.general_envs : []
  const out: TrainingEnvRef[] = []
  for (const id of ids) {
    const fromProject = embedded.find((e) => e && e.id === id)
    if (fromProject) {
      out.push(fromProject)
      continue
    }
    const fromList = envs.value.find((e) => e.id === id)
    if (fromList) {
      const ref = toEnvRef(fromList)
      if (ref) out.push(ref)
    }
  }
  return out
})

const generalEnvCurrentLabel = computed(() => (generalEnvIds.value.length ? `已绑定 ${generalEnvIds.value.length} 台` : '未绑定'))

function openGeneralEnvDialog() {
  if (!project.value || !project.value.mine) return
  generalEnvError.value = ''
  selectedGeneralEnvIds.value = [...generalEnvIds.value]
  generalEnvOpen.value = true
}

async function saveGeneralEnvs() {
  const p = project.value
  if (!p || generalEnvSaving.value) return
  generalEnvError.value = ''
  const chosen = new Set(selectedGeneralEnvIds.value.map((v) => Number(v)).filter((n) => Number.isInteger(n) && n > 0))
  // 保持 envs 顺序（同时去重），不在当前列表中的 id 不提交
  const envIds: number[] = []
  for (const e of envs.value) {
    if (chosen.has(e.id) && !envIds.includes(e.id)) envIds.push(e.id)
  }
  generalEnvSaving.value = true
  try {
    const res = await bindProjectGeneralEnvs(p.id, envIds)
    const savedIds = res && Array.isArray(res.general_env_ids) ? res.general_env_ids : envIds
    p.general_env_ids = savedIds
    p.general_envs = savedIds
      .map((id) => toEnvRef(envs.value.find((e) => e.id === id)))
      .filter((e): e is TrainingEnvRef => !!e)
    generalEnvOpen.value = false
    ElMessage.success('通用环境已保存')
    await load()
  } catch (e) {
    generalEnvError.value = errText(e)
  } finally {
    generalEnvSaving.value = false
  }
}

function toEnvRef(e: TrainingEnv | undefined): TrainingEnvRef | null {
  if (!e) return null
  return { id: e.id, name: e.name, host: e.host, port: e.port, username: e.username, remote_root: e.remote_root, reference_dir: e.reference_dir }
}

async function loadEnvs() {
  envLoadError.value = ''
  try {
    const res = await listTrainingEnvs()
    envs.value = Array.isArray(res?.items) ? res.items : []
  } catch (e) {
    envLoadError.value = `加载运行环境列表失败：${errText(e)}`
  }
  syncSelectedEnv()
  syncSelectedTestEnv()
}

const targetForDialog = computed(() => {
  if (!project.value) return null
  const p = project.value
  return {
    id: p.id,
    name: p.name,
    domain: p.domain,
    metric_names: p.metric_names,
    metric_keys: p.metric_keys,
    tests: p.tests,
    task_type: p.task_type,
    task_type_label: p.task_type_label,
    metric_defs: p.metric_defs,
    test_kind_options: p.test_kind_options,
    resource_options: p.resource_options ?? null,
  }
})

/* ---------- 数据繁衍 ---------- */
const BREEDING_POLL_MS = 3000

const breeding = ref<DataBreedingResponse | null>(null)
const breedingLoading = ref(true)
const breedingError = ref('')
const breedingCommand = ref('')
const breedingCommandCwd = ref('')
const breedingBlacklistEntries = ref('')
const breedingBlacklistPaths = ref('')
const breedingRetentionDays = ref<number | string>(7)
const breedingTimeout = ref<number | string>(86400)
const breedingSaving = ref(false)
const breedingConfigError = ref('')
const breedingConfigOpen = ref(false)
const breedingCancelId = ref<number | null>(null)
const breedingTaskOpen = ref(false)
const breedingEnvIds = ref<number[]>([])
const breedingSourcePath = ref('')
const breedingSourceCustom = ref('')
const breedingTaskName = ref('')
const breedingWeight = ref<number | string>(1)
const breedingTaskParams = ref('')
const breedingCreating = ref(false)
const breedingCreateError = ref('')

let breedingFetchInFlight = false
let breedingSeq = 0
let breedingDisposed = false
/** 数据繁衍轮询：存在进行中任务时每 3 秒一次（首次在 3 秒后，由 scheduleBreedingPoll 启动） */
const breedingPoll = usePolling(() => pollBreeding(), {
  interval: BREEDING_POLL_MS,
  immediate: false,
})

function defaultBreedingConfig(): BreedingConfig {
  return {
    command: '',
    command_cwd: '',
    blacklist: { entries: [], paths: [] },
    quarantine_retention_days: 7,
    timeout_seconds: 86400,
  }
}

function normalizeBreedingConfig(raw: any): BreedingConfig {
  const cfg = raw && typeof raw === 'object' ? raw : {}
  const bl = cfg.blacklist && typeof cfg.blacklist === 'object' ? cfg.blacklist : {}
  const strList = (v: any): string[] =>
    Array.isArray(v) ? v.map((x: any) => String(x ?? '').trim()).filter(Boolean) : []
  const intOr = (v: any, fallback: number): number => {
    if (typeof v === 'number' && Number.isFinite(v) && Number.isInteger(v)) return v
    if (typeof v === 'string' && /^-?\d+$/.test(v.trim())) {
      const n = Number(v.trim())
      if (Number.isSafeInteger(n)) return n
    }
    return fallback
  }
  const defaults = defaultBreedingConfig()
  return {
    command: typeof cfg.command === 'string' ? cfg.command : '',
    command_cwd: typeof cfg.command_cwd === 'string' ? cfg.command_cwd : '',
    blacklist: { entries: strList(bl.entries), paths: strList(bl.paths) },
    quarantine_retention_days: intOr(cfg.quarantine_retention_days, defaults.quarantine_retention_days),
    timeout_seconds: intOr(cfg.timeout_seconds, defaults.timeout_seconds),
  }
}

function hasBreedingConfigShape(raw: any): boolean {
  if (!raw || typeof raw !== 'object' || Array.isArray(raw)) return false
  return ['command', 'command_cwd', 'blacklist', 'quarantine_retention_days', 'timeout_seconds'].some((k) => k in raw)
}

function syncBreedingForm(cfg: BreedingConfig) {
  breedingCommand.value = cfg.command
  breedingCommandCwd.value = cfg.command_cwd
  breedingBlacklistEntries.value = (cfg.blacklist.entries || []).join('\n')
  breedingBlacklistPaths.value = (cfg.blacklist.paths || []).join('\n')
  breedingRetentionDays.value = cfg.quarantine_retention_days
  breedingTimeout.value = cfg.timeout_seconds
}

function applyBreedingResponse(res: any, opts: { syncForm?: boolean } = {}) {
  const p = project.value
  const cfg = normalizeBreedingConfig(res?.config)
  const tasks: DataBreedingTask[] = Array.isArray(res?.tasks)
    ? res.tasks.filter((t: any) => t && typeof t === 'object')
    : []
  const wasEmpty = breeding.value === null
  breeding.value = {
    config: cfg,
    tasks,
    can_manage: typeof res?.can_manage === 'boolean' ? res.can_manage : !!p?.mine,
    env_bound: typeof res?.env_bound === 'boolean' ? res.env_bound : Array.isArray(res?.envs) && res.envs.length > 0,
    envs: Array.isArray(res?.envs) ? res.envs.filter((e: any) => e && typeof e === 'object') : [],
    env: res?.env && typeof res.env === 'object' ? res.env : null,
  }
  if (wasEmpty || opts.syncForm) syncBreedingForm(cfg)
}

/** 环境类型（历史数据缺省 training），项目各槽位只能绑定对应类型的环境 */
function envKindOf(e: TrainingEnv): string {
  return String(e.kind || 'training')
}

const trainingEnvChoices = computed(() => envs.value.filter((e) => envKindOf(e) === 'training'))
const testEnvChoices = computed(() => envs.value.filter((e) => envKindOf(e) === 'test'))
const breedingEnvOptions = computed(() => envs.value.filter((e) => envKindOf(e) === 'breeding'))
const generalEnvOptions = computed(() => envs.value.filter((e) => envKindOf(e) === 'general'))

/** 项目已绑定的繁衍环境列表（缺省按 [] 处理；非 owner 后端返回 []） */
const breedingEnvs = computed(() => breeding.value?.envs || [])

/** 新建任务弹窗可选的繁衍环境：优先 envs，旧响应缺省 envs 时回退到 env */
const breedingEnvChoices = computed<DataBreedingEnv[]>(() => {
  if (breedingEnvs.value.length) return breedingEnvs.value
  const e = breeding.value?.env
  return e && typeof e === 'object' ? [e] : []
})

/** 新任务默认勾选全部已绑定繁衍环境 */
function defaultBreedingEnvIds(): number[] {
  const ids: number[] = []
  const seen = new Set<number>()
  for (const e of breedingEnvChoices.value) {
    const id = Number(e?.id)
    if (Number.isInteger(id) && id > 0 && !seen.has(id)) {
      seen.add(id)
      ids.push(id)
    }
  }
  return ids
}

function selectAllBreedingEnvs() {
  breedingEnvIds.value = defaultBreedingEnvIds()
  breedingCreateError.value = ''
}

function clearBreedingEnvSelection() {
  breedingEnvIds.value = []
}

/** 是否已绑定繁衍环境：以 breeding.env_bound 为准（非 owner 不返回 envs 列表但仍返回 env_bound） */
const breedingEnvBound = computed(() => {
  const b = breeding.value
  if (!b) return false
  if (typeof b.env_bound === 'boolean') return b.env_bound
  return (b.envs || []).length > 0
})

function breedingEnvRunning(e: { running?: number }): number {
  const n = Number(e?.running)
  return Number.isFinite(n) && n > 0 ? n : 0
}

const breedingEnvBadgeLabel = computed(() => {
  const envs = breedingEnvs.value
  if (envs.length) return `已绑定 ${envs.length} 台繁衍环境`
  const ids = Array.isArray(project.value?.breed_env_ids) ? project.value!.breed_env_ids! : []
  if (ids.length) return `已绑定 ${ids.length} 台繁衍环境`
  return '已绑定繁衍环境'
})

function breedingEnvNameById(id: number | null | undefined): string {
  if (id === null || id === undefined) return ''
  const found = breedingEnvChoices.value.find((e) => e.id === id)
  if (found?.name) return found.name
  return `环境 #${id}`
}

/** 任务级执行环境展示：env_names > runs 中的 env_name > 旧字段 env_name > env_id 匹配 > 环境 #id */
function breedingTaskEnvLabel(t: DataBreedingTask): string {
  const names = Array.isArray(t?.env_names)
    ? t!.env_names!.map((n) => String(n ?? '').trim()).filter(Boolean)
    : []
  if (names.length) return names.join('、')
  const runs = breedingTaskRuns(t)
  const runNames = runs.map((r) => breedingRunEnvLabel(t, r)).filter(Boolean)
  if (runNames.length) return runNames.join('、')
  const name = String(t?.env_name || '').trim()
  if (name) return name
  const id = t?.env_id
  if (id === null || id === undefined) return ''
  return breedingEnvNameById(id)
}

function breedingTaskRuns(t: DataBreedingTask): DataBreedingRun[] {
  return Array.isArray(t?.runs) ? t.runs.filter((r) => r && typeof r === 'object') : []
}

function breedingRunEnvLabel(t: DataBreedingTask, r: DataBreedingRun): string {
  const name = String(r?.env_name || '').trim()
  if (name) return name
  const id = r?.env_id
  if (id !== null && id !== undefined) return breedingEnvNameById(id)
  return breedingTaskEnvLabel(t) || '未知环境'
}

function breedingRunRegisteredLabel(r: DataBreedingRun): string {
  const v = r.dataset_version
  return v !== null && v !== undefined && String(v) !== '' ? `已登记 D${v}` : '已登记'
}

function breedingTaskOutputDirs(t: DataBreedingTask): string[] {
  const out: string[] = []
  const seen = new Set<string>()
  const push = (v: any) => {
    const s = String(v ?? '').trim()
    if (s && !seen.has(s)) {
      seen.add(s)
      out.push(s)
    }
  }
  if (Array.isArray(t?.output_dirs)) t!.output_dirs!.forEach(push)
  if (!out.length) {
    for (const r of breedingTaskRuns(t)) {
      if (r.status === 'succeeded') push(r.output_dir)
    }
  }
  if (!out.length && (t?.status === 'succeeded' || t?.status === 'partial')) push(t?.output_dir)
  return out
}

const breedingHasActive = computed(() =>
  (breeding.value?.tasks || []).some((t) => t.status === 'pending' || t.status === 'running'),
)

const breedingHasCommand = computed(() => !!String(breeding.value?.config?.command || '').trim())

const breedingBlacklistCount = computed(() => {
  const bl = breeding.value?.config?.blacklist
  return (Array.isArray(bl?.entries) ? bl!.entries.length : 0) + (Array.isArray(bl?.paths) ? bl!.paths.length : 0)
})

const breedingCanCreate = computed(() => {
  const b = breeding.value
  if (!b || !b.can_manage) return false
  if (!breedingEnvBound.value) return false
  if (!String(b.config.command || '').trim()) return false
  return true
})

const breedingCreateDisabledReason = computed(() => {
  const b = breeding.value
  if (!b) return ''
  if (!breedingEnvBound.value) return '需先在项目绑定繁衍环境'
  if (!String(b.config.command || '').trim()) return '请先配置并保存繁衍命令'
  return ''
})

const breedingSourceOptions = computed<{ name: string; category: string; path: string }[]>(() => {
  const rows = project.value?.dataset?.rows
  if (!Array.isArray(rows)) return []
  const out: { name: string; category: string; path: string }[] = []
  const seen = new Set<string>()
  for (const r of rows as any[]) {
    let name = ''
    let category = ''
    let path = ''
    if (Array.isArray(r)) {
      name = String(r[0] ?? '').trim()
      category = String(r[1] ?? '').trim()
      path = String(r[2] ?? '').trim()
    } else if (r && typeof r === 'object') {
      name = String(r.name ?? '').trim()
      category = String(r.category ?? '').trim()
      path = String(r.path ?? '').trim()
    }
    if (!path || seen.has(path)) continue
    seen.add(path)
    out.push({ name: name || path, category, path })
  }
  return out
})

const breedingEffectiveSource = computed(() => breedingSourceCustom.value.trim() || breedingSourcePath.value.trim())

function breedingStatusLabel(status: string): string {
  const labels: Record<string, string> = {
    pending: '排队中',
    running: '运行中',
    succeeded: '已完成',
    partial: '部分成功',
    failed: '失败',
    cancelled: '已取消',
  }
  return labels[status] || status || '未知'
}

function breedingTaskActive(t: DataBreedingTask): boolean {
  return t.status === 'pending' || t.status === 'running'
}

function breedingRegisteredLabel(t: DataBreedingTask): string {
  const v = t.dataset_version
  return v !== null && v !== undefined && String(v) !== '' ? `已登记 D${v}` : '已登记'
}

function breedingSummaryTextFrom(s: DataBreedingTaskSummary | null | undefined): string {
  if (!s || typeof s !== 'object') return ''
  const parts: string[] = []
  if (s.kept !== null && s.kept !== undefined && Number.isFinite(Number(s.kept))) parts.push(`保留 ${Number(s.kept)}`)
  if (s.rejected !== null && s.rejected !== undefined && Number.isFinite(Number(s.rejected))) parts.push(`过滤 ${Number(s.rejected)}`)
  if (s.total !== null && s.total !== undefined && Number.isFinite(Number(s.total))) parts.push(`总计 ${Number(s.total)}`)
  return parts.join(' · ')
}

function breedingSummaryText(t: DataBreedingTask): string {
  const own = breedingSummaryTextFrom(t?.summary)
  if (own) return own
  // 旧/简化响应缺省任务级 summary 时，用各 run 的 summary 聚合
  const runs = breedingTaskRuns(t)
  if (!runs.length) return ''
  let kept = 0
  let rejected = 0
  let total = 0
  let hasKept = false
  let hasRejected = false
  let hasTotal = false
  for (const r of runs) {
    const s = r.summary
    if (!s || typeof s !== 'object') continue
    if (s.kept !== null && s.kept !== undefined && Number.isFinite(Number(s.kept))) {
      kept += Number(s.kept)
      hasKept = true
    }
    if (s.rejected !== null && s.rejected !== undefined && Number.isFinite(Number(s.rejected))) {
      rejected += Number(s.rejected)
      hasRejected = true
    }
    if (s.total !== null && s.total !== undefined && Number.isFinite(Number(s.total))) {
      total += Number(s.total)
      hasTotal = true
    }
  }
  const parts: string[] = []
  if (hasKept) parts.push(`保留 ${kept}`)
  if (hasRejected) parts.push(`过滤 ${rejected}`)
  if (hasTotal) parts.push(`总计 ${total}`)
  return parts.join(' · ')
}

function breedingRunSummaryText(r: DataBreedingRun): string {
  return breedingSummaryTextFrom(r?.summary)
}

function breedingLines(text: string): string[] {
  return String(text ?? '')
    .split(/\r?\n/)
    .map((s) => s.trim())
    .filter(Boolean)
}

function parseBreedingNonNegInt(value: number | string): number | null {
  const text = String(value ?? '').trim()
  if (!/^\d+$/.test(text)) return null
  const n = Number(text)
  return Number.isSafeInteger(n) ? n : null
}

function stopBreedingPoll() {
  breedingPoll.stop()
}

function scheduleBreedingPoll() {
  stopBreedingPoll()
  if (breedingDisposed) return
  if (!breedingHasActive.value) return
  breedingPoll.start()
}

async function pollBreeding() {
  if (breedingDisposed) {
    breedingPoll.stop()
    return
  }
  if (!breedingHasActive.value) {
    breedingPoll.stop()
    return
  }
  if (typeof document !== 'undefined' && document.hidden) return
  if (breedingFetchInFlight) return
  await loadBreeding({ fromPoll: true })
}

async function loadBreeding(opts: { fromPoll?: boolean } = {}) {
  const p = project.value
  if (!p) return
  if (opts.fromPoll) {
    if (breedingFetchInFlight || (typeof document !== 'undefined' && document.hidden)) {
      scheduleBreedingPoll()
      return
    }
  }
  const pid = p.id
  const seq = ++breedingSeq
  breedingFetchInFlight = true
  if (!opts.fromPoll) breedingLoading.value = true
  try {
    const res = await api.get<DataBreedingResponse>(`/projects/${pid}/breeding`)
    if (seq !== breedingSeq || breedingDisposed) return
    if (!project.value || project.value.id !== pid) return
    applyBreedingResponse(res)
    breedingError.value = ''
  } catch (e) {
    if (seq !== breedingSeq || breedingDisposed) return
    if (!opts.fromPoll) breedingError.value = `加载数据繁衍信息失败：${errText(e)}`
  } finally {
    if (seq === breedingSeq) {
      breedingFetchInFlight = false
      if (!opts.fromPoll) breedingLoading.value = false
      scheduleBreedingPoll()
    }
  }
}

async function saveBreedingConfig() {
  const p = project.value
  const b = breeding.value
  if (!p || !b || !b.can_manage || breedingSaving.value) return
  breedingConfigError.value = ''
  const days = parseBreedingNonNegInt(breedingRetentionDays.value)
  if (days === null) {
    breedingConfigError.value = '隔离样本保留天数必须是非负整数'
    return
  }
  const timeout = parseBreedingNonNegInt(breedingTimeout.value)
  if (timeout === null) {
    breedingConfigError.value = '超时秒数必须是非负整数'
    return
  }
  const payload: BreedingConfig = {
    command: breedingCommand.value.trim(),
    command_cwd: breedingCommandCwd.value.trim(),
    blacklist: {
      entries: breedingLines(breedingBlacklistEntries.value),
      paths: breedingLines(breedingBlacklistPaths.value),
    },
    quarantine_retention_days: days,
    timeout_seconds: timeout,
  }
  breedingSaving.value = true
  try {
    const res = await api.put<any>(`/projects/${p.id}/breeding/config`, payload)
    const rawCfg = res && typeof res === 'object' && 'config' in res ? (res as any).config : res
    const nextCfg = hasBreedingConfigShape(rawCfg) ? normalizeBreedingConfig(rawCfg) : payload
    if (breeding.value) breeding.value = { ...breeding.value, config: nextCfg }
    syncBreedingForm(nextCfg)
    breedingConfigOpen.value = false
    breedingConfigError.value = ''
    ElMessage.success('数据繁衍配置已保存')
  } catch (e) {
    breedingConfigError.value = errText(e)
  } finally {
    breedingSaving.value = false
  }
}

function resetBreedingTaskForm() {
  breedingEnvIds.value = []
  breedingSourcePath.value = ''
  breedingSourceCustom.value = ''
  breedingTaskName.value = ''
  breedingWeight.value = 1
  breedingTaskParams.value = ''
  breedingCreateError.value = ''
}

function openBreedingTaskDialog() {
  if (!breedingCanCreate.value) return
  resetBreedingTaskForm()
  // 默认勾选全部已绑定繁衍环境（可取消勾选，至少保留一台）
  breedingEnvIds.value = defaultBreedingEnvIds()
  breedingTaskOpen.value = true
}

function openBreedingConfigDialog() {
  const b = breeding.value
  if (!b || !b.can_manage) return
  breedingConfigError.value = ''
  syncBreedingForm(b.config)
  breedingConfigOpen.value = true
}

function onBreedingConfigClosed() {
  breedingConfigError.value = ''
}

watch(breedingConfigOpen, (open) => {
  if (!open) breedingConfigError.value = ''
})

/** 按 breeding.envs 的稳定顺序返回选中的环境 id */
function selectedBreedingEnvIds(): number[] {
  const chosen = new Set<number>()
  for (const v of breedingEnvIds.value) {
    const n = Number(v)
    if (Number.isInteger(n) && n > 0) chosen.add(n)
  }
  const ordered: number[] = []
  for (const e of breedingEnvChoices.value) {
    const id = Number(e?.id)
    if (chosen.has(id)) {
      chosen.delete(id)
      ordered.push(id)
    }
  }
  // 理论上不会出现不在可选列表里的 id，兜底保持顺序稳定
  for (const v of breedingEnvIds.value) {
    const n = Number(v)
    if (chosen.has(n)) {
      chosen.delete(n)
      ordered.push(n)
    }
  }
  return ordered
}

async function createBreedingTask() {
  if (breedingCreating.value) return
  const p = project.value
  if (!p) return
  breedingCreateError.value = ''
  const envIds = selectedBreedingEnvIds()
  if (!envIds.length) {
    breedingCreateError.value = '请至少选择一个繁衍环境'
    return
  }
  const sourcePath = breedingEffectiveSource.value
  if (!sourcePath) {
    breedingCreateError.value = '请选择或填写原始语料目录'
    return
  }
  const weightText = String(breedingWeight.value ?? '').trim()
  const weight = Number(weightText)
  if (!weightText || !Number.isFinite(weight) || weight < 0) {
    breedingCreateError.value = '采样权重必须是非负数字'
    return
  }
  let params: Record<string, any> = {}
  const rawParams = breedingTaskParams.value.trim()
  if (rawParams) {
    let parsed: any
    try {
      parsed = JSON.parse(rawParams)
    } catch {
      breedingCreateError.value = '任务参数不是合法的 JSON'
      return
    }
    if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) {
      breedingCreateError.value = '任务参数必须是 JSON 对象'
      return
    }
    params = parsed
  }
  const body: {
    source_path: string
    name?: string
    weight: number
    params: Record<string, any>
    env_ids: number[]
  } = {
    source_path: sourcePath,
    weight,
    params,
    env_ids: envIds,
  }
  const name = breedingTaskName.value.trim()
  if (name) body.name = name
  breedingCreating.value = true
  try {
    await api.post<DataBreedingTask>(`/projects/${p.id}/breeding/tasks`, body)
    breedingTaskOpen.value = false
    resetBreedingTaskForm()
    ElMessage.success('已创建数据繁衍任务')
    await loadBreeding()
  } catch (e) {
    breedingCreateError.value = errText(e)
  } finally {
    breedingCreating.value = false
  }
}

async function cancelBreedingTask(t: DataBreedingTask) {
  const p = project.value
  if (!p || breedingCancelId.value !== null) return
  breedingCancelId.value = t.id
  try {
    const res = await api.post<DataBreedingTask>(`/projects/${p.id}/breeding/tasks/${t.id}/cancel`)
    if (res && typeof res === 'object' && res.id === t.id && breeding.value) {
      breeding.value = {
        ...breeding.value,
        tasks: breeding.value.tasks.map((x) => (x.id === t.id ? { ...x, ...res } : x)),
      }
    }
    ElMessage.success('已取消数据繁衍任务')
    await loadBreeding()
  } catch (e) {
    ElMessage.error(errText(e))
  } finally {
    breedingCancelId.value = null
  }
}

async function saveRunCommand() {
  if (!project.value || runCommandSaving.value) return
  runCommandSaving.value = true
  try {
    const res = await api.put<Project>(`/projects/${project.value.id}/run-command`, {
      command: runCommandDraft.value.trim(),
    })
    project.value = res
    runCommandDraft.value = String(res.run_command || '')
    runCommandOpen.value = false
    ElMessage.success('训练启动命令已保存')
  } catch (e) {
    ElMessage.error(errText(e))
  } finally {
    runCommandSaving.value = false
  }
}

async function checkContract() {
  if (!project.value || contractChecking.value) return
  contractChecking.value = true
  contractError.value = ''
  try {
    const result = await validateProjectContract(project.value.id)
    project.value.contract = result
    if (result.ok) ElMessage.success('训练契约已通过')
  } catch (e) {
    contractError.value = errText(e)
    ElMessage.error(contractError.value)
  } finally {
    contractChecking.value = false
  }
}

async function fixContractWithAgent() {
  if (!project.value || contractFixBusy.value || contractChecking.value) return
  contractFixBusy.value = true
  try {
    // 后端创建（或复用未完成的）修改草稿并预置契约修复指令；ChatView 打开后按现有对话流自动发起 Agent 回复
    const d = await api.post(`/projects/${project.value.id}/modify-drafts`, { auto_fix_contract: true })
    await router.push(`/chat/${d.id}`)
  } catch (e) {
    ElMessage.error(errText(e))
  } finally {
    contractFixBusy.value = false
  }
}

async function load() {
  stopBreedingPoll()
  breedingSeq++
  breedingFetchInFlight = false
  breedingLoading.value = true
  loading.value = true
  try {
    const nextProject = await api.get<Project>(`/projects/${route.params.id}`)
    if (project.value && project.value.id !== nextProject.id) {
      breeding.value = null
      breedingError.value = ''
    }
    project.value = nextProject
    syncSelectedEnv()
    syncSelectedTestEnv()
    if (project.value?.mine) await loadEnvs()
    await loadBreeding()
  } catch (e) {
    project.value = null
    breeding.value = null
    ElMessage.error(errText(e))
  } finally {
    loading.value = false
  }
}

function openTrainEnvDialog() {
  envLoadError.value = ''
  syncSelectedEnv()
  trainEnvOpen.value = true
}

async function saveEnv() {
  if (!project.value || envSaving.value) return
  const envId = selectedEnvId.value ? Number(selectedEnvId.value) : null
  if (envId !== null && (!Number.isInteger(envId) || envId <= 0)) {
    envLoadError.value = '请选择有效的训练环境'
    return
  }
  envSaving.value = true
  envLoadError.value = ''
  try {
    const res = await bindProjectEnv(project.value.id, envId)
    const newId = res && res.env_id !== undefined ? res.env_id : envId
    project.value.env_id = newId
    project.value.env = newId === null ? null : toEnvRef(envs.value.find((e) => e.id === newId))
    syncSelectedEnv()
    trainEnvOpen.value = false
    ElMessage.success(newId === null ? '已解绑训练环境，项目回到模拟模式' : '训练环境已绑定，项目进入真实训练模式')
  } catch (e) {
    envLoadError.value = errText(e)
  } finally {
    envSaving.value = false
  }
}

async function unbindEnv() {
  if (!project.value || envSaving.value) return
  envSaving.value = true
  envLoadError.value = ''
  try {
    const res = await bindProjectEnv(project.value.id, null)
    project.value.env_id = res && res.env_id !== undefined ? res.env_id : null
    project.value.env = null
    syncSelectedEnv()
    trainEnvOpen.value = false
    ElMessage.success('已解绑训练环境，项目回到模拟模式')
  } catch (e) {
    envLoadError.value = errText(e)
  } finally {
    envSaving.value = false
  }
}

function openTestEnvDialog() {
  testEnvError.value = ''
  syncSelectedTestEnv()
  testEnvOpen.value = true
}

async function saveTestEnv() {
  if (!project.value || testEnvSaving.value) return
  const envId = selectedTestEnvId.value ? Number(selectedTestEnvId.value) : null
  if (envId !== null && (!Number.isInteger(envId) || envId <= 0)) {
    testEnvError.value = '请选择有效的测试环境'
    return
  }
  testEnvSaving.value = true
  testEnvError.value = ''
  try {
    const res = await bindProjectTestEnv(project.value.id, envId)
    const newId = res && res.test_env_id !== undefined ? res.test_env_id : envId
    project.value.test_env_id = newId
    project.value.test_env = newId === null ? null : toEnvRef(envs.value.find((e) => e.id === newId))
    syncSelectedTestEnv()
    testEnvOpen.value = false
    ElMessage.success(newId === null ? '测试环境已设为与训练环境相同' : '测试环境已绑定')
  } catch (e) {
    testEnvError.value = errText(e)
  } finally {
    testEnvSaving.value = false
  }
}

async function unbindTestEnv() {
  if (!project.value || testEnvSaving.value) return
  testEnvSaving.value = true
  testEnvError.value = ''
  try {
    const res = await bindProjectTestEnv(project.value.id, null)
    project.value.test_env_id = res && res.test_env_id !== undefined ? res.test_env_id : null
    project.value.test_env = null
    syncSelectedTestEnv()
    testEnvOpen.value = false
    ElMessage.success('已解除独立测试环境，测试环境与训练环境相同')
  } catch (e) {
    testEnvError.value = errText(e)
  } finally {
    testEnvSaving.value = false
  }
}

async function checkTests() {
  if (!project.value || testChecking.value) return
  testChecking.value = true
  testCheckError.value = ''
  try {
    testCheck.value = await checkProjectTests(project.value.id)
  } catch (e) {
    testCheck.value = null
    testCheckError.value = errText(e)
  } finally {
    testChecking.value = false
  }
}

function openProfileEdit() {
  if (!project.value) return
  const info = project.value.info || []
  profileValues.value = fields.map((_, i) => String(info[i] ?? ''))
  profileError.value = ''
  profileOpen.value = true
}

const profileCanSave = computed(() => {
  const cur = project.value?.info || []
  if (profileValues.value.length !== 6) return false
  let changed = false
  for (let i = 0; i < 6; i++) {
    const v = String(profileValues.value[i] ?? '').trim()
    if (!v) return false
    if (v !== String(cur[i] ?? '').trim()) changed = true
  }
  return changed
})

async function saveProfile() {
  if (!project.value || !profileCanSave.value || profileSaving.value) return
  profileSaving.value = true
  profileError.value = ''
  try {
    const values = profileValues.value.map((v) => String(v ?? '').trim())
    const res = await api.put<Project>(`/projects/${project.value.id}/profile`, { values })
    project.value = res
    syncSelectedEnv()
    syncSelectedTestEnv()
    profileOpen.value = false
    ElMessage.success('项目档案已更新，已生成配置版本 v' + res.version)
  } catch (e) {
    profileError.value = errText(e)
  } finally {
    profileSaving.value = false
  }
}

async function editProject() {
  if (!project.value) return
  try {
    const d = await api.post(`/projects/${project.value.id}/modify-drafts`, {})
    await router.push(`/chat/${d.id}`)
  } catch (e) {
    ElMessage.error(errText(e))
  }
}

function openTestDialog() {
  testError.value = ''
  testCheck.value = null
  testCheckError.value = ''
  testOpen.value = true
}

function resetTestForm() {
  newTestName.value = ''
  newTestPath.value = ''
  newTestDesc.value = ''
  newTestKind.value = 'wake'
  newTestMeta.positive_count = null
  newTestMeta.duration_hours = null
  newTestMeta.word_count = null
  newTestMeta.char_count = null
  testError.value = ''
  testCheck.value = null
  testCheckError.value = ''
}

async function appendTest() {
  testError.value = ''
  if (!project.value) return
  if (!newTestName.value || !newTestPath.value) {
    testError.value = '请填写测试集名称与独立目录'
    return
  }
  testBusy.value = true
  try {
    const body: any = {
      name: newTestName.value,
      path: newTestPath.value,
      description: newTestDesc.value,
    }
    if (project.value.task_type === 'wake_word') body.kind = newTestKind.value
    const meta: Record<string, number> = {}
    if (Number(newTestMeta.positive_count) > 0) meta.positive_count = Math.round(Number(newTestMeta.positive_count))
    if (Number(newTestMeta.duration_hours) > 0) meta.duration_hours = Number(newTestMeta.duration_hours)
    if (Number(newTestMeta.word_count) > 0) meta.word_count = Math.round(Number(newTestMeta.word_count))
    if (Number(newTestMeta.char_count) > 0) meta.char_count = Math.round(Number(newTestMeta.char_count))
    if (Object.keys(meta).length) body.meta = meta
    project.value = await api.post(`/projects/${project.value.id}/tests`, body)
    testOpen.value = false
    resetTestForm()
    ElMessage.success('已追加独立测试集；旧目标与旧实验不受影响')
    await load()
    // 追加上一条后跳到末页，便于确认新行
    testsPage.value = testsPages.value
  } catch (e) {
    testError.value = errText(e)
  } finally {
    testBusy.value = false
  }
}

function deleteTest(t: TestItem, index: number) {
  if (!project.value || testDeleting.value !== null) return
  const name = String((t && t[0]) ?? '').trim()
  if (!name) return
  deleteTarget.value = { name, index }
  deleteOpen.value = true
}

function resetDeleteDialog() {
  if (testDeleting.value !== null) return
  deleteTarget.value = null
}

async function confirmDeleteTest() {
  const p = project.value
  const target = deleteTarget.value
  if (!p || !target || testDeleting.value !== null) return
  const name = target.name
  testDeleting.value = target.index
  try {
    const res = await deleteProjectTest(p.id, name)
    if (res && Array.isArray((res as any).tests)) {
      // 后端返回更新后的项目 DTO，先就地刷新，再拉一次保证聚合字段（版本、目标等）一致
      project.value = res as Project
      syncSelectedEnv()
      syncSelectedTestEnv()
    }
    ElMessage.success(`已删除测试集「${name}」`)
    await load()
    deleteOpen.value = false
    deleteTarget.value = null
  } catch (e) {
    // 409（目标仍引用）/ 404（已不存在）均展示后端中文 detail
    ElMessage.error(errText(e))
  } finally {
    testDeleting.value = null
  }
}

onMounted(() => {
  breedingDisposed = false
  void load()
})
onBeforeUnmount(() => {
  breedingDisposed = true
  stopBreedingPoll()
  breedingSeq++
  breedingFetchInFlight = false
})
watch(
  () => route.params.id,
  () => load(),
)
</script>

<style scoped>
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
.env-edit-icon {
  padding: 2px 4px;
  border: none;
  background: transparent;
  color: #9aa7b8;
  line-height: 0;
  border-radius: 4px;
  vertical-align: middle;
  cursor: pointer;
}
.env-edit-icon:hover {
  color: #2455cc;
  background: #eef4ff;
}
.breeding-config-summary {
  margin: 8px 0 0;
  line-height: 1.6;
}
.breeding-config-summary-meta {
  color: #6b7a90;
}
.breeding-config-summary-hint {
  margin-left: 4px;
  color: #9aa7b8;
}
.breeding-config-scroll {
  max-height: 56vh;
  overflow-y: auto;
  padding-right: 4px;
}
.breed-env-options {
  display: grid;
  gap: 6px;
  max-height: 320px;
  overflow: auto;
}
.breed-env-option {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 6px 8px;
  border: 1px solid #e8eef6;
  border-radius: 8px;
  cursor: pointer;
}
.breed-env-option span {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  align-items: baseline;
  min-width: 0;
}
.breeding-task {
  border: 1px solid #e8eef6;
  border-radius: 12px;
  padding: 10px 12px;
  margin-top: 8px;
  background: #fbfdff;
  min-width: 0;
}
.breeding-task:first-child {
  margin-top: 0;
}
.breeding-task-meta {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(min(260px, 100%), 1fr));
  gap: 4px 16px;
  margin-top: 6px;
}
.breeding-task-meta > div {
  display: flex;
  gap: 8px;
  align-items: baseline;
  flex-wrap: wrap;
  min-width: 0;
}
.breeding-task-meta > div > span:first-child {
  flex: 0 0 auto;
  color: #6c7c90;
  font-size: 12px;
}
.breeding-task-meta > div > span:last-child {
  min-width: 0;
  overflow-wrap: anywhere;
}
.breeding-task-error {
  color: #b0322c;
  font-size: 12px;
}
.breeding-task details summary {
  cursor: pointer;
  font-size: 12px;
  color: #52657d;
}
.breeding-status.is-pending {
  background: #fff1d2;
  color: #8a5a00;
}
.breeding-status.is-running {
  background: #e6eeff;
  color: #2455cc;
}
.breeding-task-outputs {
  margin-top: 6px;
  display: grid;
  gap: 2px;
}
.breeding-task-outputs-label {
  color: #6c7c90;
  font-size: 12px;
}
.breeding-task-output-row {
  min-width: 0;
  overflow-wrap: anywhere;
}
.breeding-task-runs {
  margin-top: 8px;
  display: grid;
  gap: 6px;
}
.breeding-run {
  border: 1px solid #e8eef6;
  border-radius: 8px;
  padding: 6px 8px;
  background: #fff;
  min-width: 0;
}
.breeding-env-picker {
  margin-bottom: 10px;
}
.breeding-status.is-partial {
  background: #fff0dd;
  color: #b25e00;
}
.breeding-status.is-succeeded {
  background: #e6f7ef;
  color: #0b7a58;
}
.breeding-status.is-failed {
  background: #ffe9e8;
  color: #b0322c;
}
.breeding-status.is-cancelled {
  background: #eef2f8;
  color: #52657d;
}

.project-edit-btn {
  padding: 8px 16px;
  font-size: 14px;
  line-height: 1.5;
  font-weight: 500;
}
.run-command-box { margin-top: 10px; display: flex; flex-direction: column; gap: 6px; }
.run-command-box label { display: flex; flex-direction: column; gap: 4px; font-size: 12.5px; color: #42546c; }
.run-command-box input { width: 100%; padding: 5px 8px; border: 1px solid #d9e2ee; border-radius: 8px; font: 12.5px/1.5 ui-monospace, SFMono-Regular, Menlo, monospace; background: #fff; box-sizing: border-box; }
</style>
