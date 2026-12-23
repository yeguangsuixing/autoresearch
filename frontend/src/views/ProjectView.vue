<template>
  <div v-if="project">
    <div class="between">
      <button class="link" @click="router.push('/projects')">← 项目中心</button>
      <div class="row">
        <span v-if="!project.mine" class="tag gray">共享只读</span>
        <template v-if="project.mine">
          <button class="small" data-testid="project-edit-chat" @click="editProject">与 Agent 对话修改</button>
          <button class="primary" data-testid="project-new-goal" @click="targetOpen = true">新建目标</button>
        </template>
      </div>
    </div>
    <h1 style="margin-top: 12px" data-testid="project-title">{{ project.name }} · v{{ project.version }}</h1>
    <small class="muted">{{ project.owner_name }} · {{ project.share ? '企业共享' : '私有项目' }} · 配置版本 v{{ project.version }} · 当前数据 D{{ project.dataset_version }}</small>

    <section class="panel" style="margin-top: 14px">
      <div class="between">
        <h2 style="margin: 0">训练数据 · D{{ project.dataset.ver }}</h2>
        <button v-if="project.mine" class="small" data-testid="add-dataset-btn" @click="datasetOpen = true">通过对话增补数据</button>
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
          <template v-if="project.mine">
            <select v-model="typeDraft" data-testid="project-type-select" :disabled="typeSaving">
              <option v-for="o in typeOptions" :key="o.value" :value="o.value">{{ o.label }}</option>
            </select>
            <button class="small" data-testid="project-type-save" :disabled="!typeCanSave" @click="saveProjectType">
              {{ typeSaving ? '保存中…' : '修改类型' }}
            </button>
          </template>
        </div>
        <button v-if="project.mine" class="small" data-testid="project-profile-edit" @click="openProfileEdit">编辑档案</button>
      </div>
      <div class="info-grid" data-testid="project-info-grid">
        <div v-for="(f, i) in fields" :key="f" class="info-row" :data-testid="'project-info-row-' + i">
          <span class="info-label">{{ f }}</span>
          <span class="info-value">{{ project.info[i] || '—' }}</span>
        </div>
      </div>
      <details v-if="project.brief && project.mine" style="margin-top: 6px">
        <summary>项目初始注入 Prompt 快照</summary>
        <pre class="plain">{{ project.brief }}</pre>
      </details>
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
        <small class="muted">绑定 SSH 远端训练环境后，本项目进入真实训练模式；解绑后退回模拟模式。训练环境统一在环境管理页维护。测试环境可与训练环境不同；未单独绑定则测试集与测试环境使用训练环境。</small>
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
        <small class="muted">独立测试环境用于运行独立测试集；未单独绑定则测试环境与训练环境相同。</small>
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

    <section class="panel">
      <div class="between">
        <h2 style="margin: 0">目标列表</h2>
        <div class="row" style="gap: 6px; margin-left: auto">
          <button class="small" data-testid="goal-filter-active" :class="{ on: goalFilter === 'active' }" @click="goalFilter = 'active'">进行中</button>
          <button class="small" data-testid="goal-filter-archived" :class="{ on: goalFilter === 'archived' }" @click="goalFilter = 'archived'">已归档</button>
          <button class="small" data-testid="goal-filter-all" :class="{ on: goalFilter === 'all' }" @click="goalFilter = 'all'">全部</button>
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
        训练环境
        <select v-model="selectedEnvId" class="project-env-select" data-testid="project-env-select">
          <option value="">未绑定（模拟模式）</option>
          <option v-for="e in envs" :key="e.id" :value="String(e.id)">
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
        测试环境
        <select v-model="selectedTestEnvId" class="project-env-select" data-testid="project-test-env-select">
          <option value="">与训练环境相同</option>
          <option v-for="e in envs" :key="e.id" :value="String(e.id)">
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
import { computed, onMounted, ref, watch } from 'vue'
import type { ComputedRef } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage } from 'element-plus/es/components/message/index'
import { ElMessageBox } from 'element-plus/es/components/message-box/index'
import { api, bindProjectEnv, bindProjectTestEnv, checkProjectTests, deleteProjectTest, listTrainingEnvs } from '../api/client'
import type { Project, ProjectTestsCheck, ProjectTestsCheckItem, TaskTypeOption, TestItem, TestKindOption, TrainingEnv, TrainingEnvRef } from '../api/types'
import DatasetEditorDialog from '../components/DatasetEditorDialog.vue'
import TargetDialog from '../components/TargetDialog.vue'
import { errText, ratioOf, stateClass, testKind, testKindLabel } from '../utils/format'

const route = useRoute()
const router = useRouter()
const project = ref<Project | null>(null)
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
const envs = ref<TrainingEnv[]>([])
const selectedEnvId = ref('')
const envSaving = ref(false)
const envLoadError = ref('')
const trainEnvOpen = ref(false)
const selectedTestEnvId = ref('')
const testEnvSaving = ref(false)
const testEnvError = ref('')
const testEnvOpen = ref(false)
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
    typeDraft.value = String(v ?? '')
  },
  { immediate: true },
)

async function saveProjectType() {
  const p = project.value
  if (!p || !typeCanSave.value) return
  const next = typeDraft.value
  try {
    await ElMessageBox.confirm(
      '修改项目类型将生成新的配置版本；已有目标保持原指标定义，新建目标按新类型配置；切离语音唤醒会清空测试集类型。',
      '修改项目类型',
      { type: 'warning', confirmButtonText: '确认修改', cancelButtonText: '取消' },
    )
  } catch {
    return
  }
  if (!project.value || project.value.id !== p.id) return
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
    envLoadError.value = `加载训练环境列表失败：${errText(e)}`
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

async function load() {
  loading.value = true
  try {
    project.value = await api.get<Project>(`/projects/${route.params.id}`)
    syncSelectedEnv()
    syncSelectedTestEnv()
    if (project.value?.mine) await loadEnvs()
  } catch (e) {
    project.value = null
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

onMounted(load)
watch(
  () => route.params.id,
  () => load(),
)
</script>

<style scoped>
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
</style>
