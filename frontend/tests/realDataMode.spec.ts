import { flushPromises, mount } from '@vue/test-utils'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { createPinia, setActivePinia } from 'pinia'
import { defineComponent, h } from 'vue'

vi.mock('../src/api/client', async () => (await import('./helpers/mockApiClient')).apiClientMock())

vi.mock('element-plus/es/components/message/index', async () => (await import('./helpers/elementPlusMessageMock')).elementPlusMessageMock())

vi.mock('element-plus/es/components/message-box/index', () => ({
  ElMessageBox: { confirm: vi.fn() },
}))

vi.mock('vue-router', () => ({
  useRoute: () => ({ params: { draftId: '1', id: '1' } }),
  useRouter: () => ({ push: vi.fn() }),
}))

import { api, listTrainingEnvs } from '../src/api/client'
import { ElMessage } from 'element-plus/es/components/message/index'
import { goalModeNote, resolveRunMode } from '../src/utils/mode'
import { buildRevisePrevious, buildReviseProject } from '../src/utils/targetRevision'
import ReportDrawer from '../src/components/ReportDrawer.vue'
import ReviewDialog from '../src/components/ReviewDialog.vue'
import StorageView from '../src/views/StorageView.vue'
import ProjectsView from '../src/views/ProjectsView.vue'
import ChatView from '../src/views/ChatView.vue'
import OverviewView from '../src/views/OverviewView.vue'

const TeleportStub = defineComponent({
  name: 'teleport',
  setup(_, { slots }) {
    return () => h('div', { class: 'teleport-stub' }, slots.default ? slots.default() : [])
  },
})

const ElDialogStub = defineComponent({
  name: 'ElDialog',
  props: { modelValue: Boolean, title: String },
  setup(props, { slots }) {
    return () =>
      props.modelValue ? h('div', { class: 'el-dialog dialog-stub' }, [h('h3', props.title || ''), slots.default ? slots.default() : []]) : null
  },
})

beforeEach(() => {
  vi.clearAllMocks()
  setActivePinia(createPinia())
  ;(HTMLCanvasElement.prototype as any).getContext = vi.fn(() => null)
})

/* ---------- 模式判定工具 ---------- */

describe('运行模式判定工具', () => {
  it('仅依据实际实验/趋势项的 mode 字段判定，缺失时为 unknown（不武断认为模拟）', () => {
    expect(resolveRunMode([])).toBe('unknown')
    expect(resolveRunMode([{ mode: undefined }, {}])).toBe('unknown')
    expect(resolveRunMode([{ mode: 'sim' }])).toBe('sim')
    expect(resolveRunMode([{ mode: 'real' }])).toBe('real')
    expect(resolveRunMode([{ mode: 'real' }, { mode: 'sim' }])).toBe('mixed')
    expect(goalModeNote('real')).toContain('远端真实训练')
    expect(goalModeNote('sim')).toContain('后端模拟结果')
    expect(goalModeNote('unknown')).not.toContain('模拟结果')
    expect(goalModeNote('mixed')).toContain('真实训练与模拟实验')
  })

  it('目标修订回填项目完整真实字段与目标 conditions/concurrency，不再写死 metric_keys=[0,1,2]', () => {
    const detail = {
      id: 7,
      name: '真实项目',
      domain: 0,
      metric_names: ['唤醒率 %', '误唤醒次数'],
      metric_keys: [0, 1],
      metric_defs: [{ key: 'wake_rate', name: '唤醒率', label: '唤醒率 %', unit: '%', direction: 'ge', decimals: 2, format: 'percent' }],
      tests: [['测试集A', '/a', '', 'wake']],
      task_type: 'wake_word',
      task_type_label: '语音唤醒',
      test_kind_options: [{ value: 'wake', label: '唤醒测试集' }],
      resource_options: { mode: 'ssh', env_id: 3, env_name: 'A100', probed: true, gpus: [{ index: 0, name: 'RTX', label: 'GPU 0' }], has_gpu: true, cpu_max: 4, slot_max: 2 },
      env_id: 3,
    }
    const goal: any = {
      id: 9,
      project_id: 7,
      project_name: '目标里的项目名',
      name: '原目标',
      domain: 0,
      metric_names: ['唤醒率 %', '误唤醒次数'],
      target: [95, 5],
      tests: [['测试集A', '/a', '', 'wake']],
      slots: null,
      n: 3,
      conditions: [{ metric: 'wake_rate', scope: 'single', tests: ['测试集A'], op: 'ge', value: 95 }],
    }
    const p = buildReviseProject(goal, detail)
    expect(p.metric_keys).toEqual([0, 1])
    expect(p.metric_defs).toEqual(detail.metric_defs)
    expect(p.test_kind_options).toEqual(detail.test_kind_options)
    expect(p.task_type).toBe('wake_word')
    expect(p.resource_options.mode).toBe('ssh')
    expect(p.tests).toEqual(detail.tests)

    // 项目详情缺失时 metric_keys 为空数组而不是写死 [0,1,2]
    const fallback = buildReviseProject({ ...goal, project_metric_keys: undefined }, null)
    expect(fallback.metric_keys).toEqual([])
    expect(fallback.resource_options).toBeNull()

    const prev = buildRevisePrevious(goal)
    expect(prev.conditions).toEqual(goal.conditions)
    expect(prev.concurrency).toBe(3)
  })
})

/* ---------- ReportDrawer ---------- */

function reportPayload(mode?: 'sim' | 'real') {
  return {
    mode,
    experiment: { id: 5, kind_name: '几何增强', progress: 100, stage: '完成', warm: false, mode },
    goal_id: 1,
    project_id: 1,
    project_name: '项目',
    goal_name: '目标',
    domain: 0,
    metric_names: ['准确率 %'],
    target: [90],
    guide: '',
    header: {
      id: 5, serial: 5, title: 'EXP-5', status: '刷新最佳', live: false, benchmark: null,
      time: '2026-01-01 10:00', duration: '10 分钟', parent_label: '基线', agent_slot: 1,
      metrics: [92], prev: [90],
    },
    sections: [
      {
        key: 'main', title: '结果', author: null,
        blocks: [
          { type: 'domain', domain: 0 },
          { type: 'domain', domain: 1 },
          { type: 'curve', metric: '准确率', points: [{ val: 80, train: 70 }, { val: 90, train: 85 }], target: 90 },
        ],
      },
    ],
  }
}

async function mountReport(mode?: 'sim' | 'real') {
  vi.mocked(api.get).mockResolvedValue(reportPayload(mode))
  const wrapper = mount(ReportDrawer, {
    props: { modelValue: true, experimentId: 5 },
    global: {
      stubs: { teleport: TeleportStub, ExperimentAgentDialog: true, ExperimentOpsDialog: true },
    },
  })
  await flushPromises()
  return wrapper
}

describe('ReportDrawer step 进度展示', () => {
  it('step 型真实曲线横轴显示 step 刻度，进度块显示单位', async () => {
    const payload: any = reportPayload('real')
    payload.sections = [
      {
        key: 'result',
        title: '结果',
        author: null,
        blocks: [
          { type: 'curve', metric: '准确率 %', x_unit: 'step', points: [{ epoch: 500, val: 80 }, { epoch: 1000, val: 90 }], target: 90 },
          { type: 'progress', value: 50, stage: '训练中', note: 'step 500/1000' },
        ],
      },
    ]
    vi.mocked(api.get).mockResolvedValue(payload)
    const wrapper = mount(ReportDrawer, {
      props: { modelValue: true, experimentId: 5 },
      global: {
        stubs: { teleport: TeleportStub, ExperimentAgentDialog: true, ExperimentOpsDialog: true },
      },
    })
    await flushPromises()
    const text = wrapper.text()
    expect(text).toContain('step 500')
    expect(text).toContain('step 1000')
    expect(text).toContain('训练中 · 50% · step 500/1000')
    wrapper.unmount()
  })
})

describe('ReportDrawer 运行模式展示', () => {
  it('真实模式隐藏合成音频与几何样本示意，不自动播放合成音频，曲线不补造训练集曲线', async () => {
    const wrapper = await mountReport('real')
    expect(wrapper.find('[data-testid="report-mode-badge"]').text()).toContain('真实训练')
    expect(wrapper.find('[data-testid="report-sim-badge"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="audio-play-noisy"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="audio-play-output"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="domain-synthetic-hidden"]').exists()).toBe(true)
    // 只渲染真实指标折线，不渲染模拟训练集虚线
    expect(wrapper.findAll('polyline').length).toBe(1)
    expect(wrapper.text()).not.toContain('模拟合成示意')
    wrapper.unmount()
  })

  it('模拟模式保留合成示意并明确标注“模拟合成示意，非真实模型输出”', async () => {
    const wrapper = await mountReport('sim')
    expect(wrapper.find('[data-testid="report-sim-badge"]').text()).toBe('模拟模式')
    expect(wrapper.find('[data-testid="report-mode-badge"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="audio-play-noisy"]').exists()).toBe(true)
    expect(wrapper.text()).toContain('模拟合成示意，非真实模型输出')
    expect(wrapper.findAll('polyline').length).toBe(2)
    wrapper.unmount()
  })

  it('模式字段缺省时按未知处理：不显示模拟断言，也不展示合成示意', async () => {
    const wrapper = await mountReport(undefined)
    expect(wrapper.find('[data-testid="report-mode-badge"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="report-sim-badge"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="audio-play-noisy"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="domain-synthetic-hidden"]').exists()).toBe(true)
    expect(wrapper.findAll('polyline').length).toBe(1)
    expect(wrapper.text()).not.toContain('后端确定性模拟数据')
    wrapper.unmount()
  })
})

/* ---------- ReviewDialog ---------- */

function reviewPayload(extra: Record<string, any> = {}) {
  return {
    scope: 'actual',
    query: '',
    experiment: { id: 5, serial: 5, kind_name: '几何增强' },
    stats: { files: 1, additions: 2, deletions: 1, total_files: 1, total_additions: 2, total_deletions: 1 },
    files: [{ index: 0, path: 'train.py', additions: 2, deletions: 1, hunks_total: 1 }],
    selected: null,
    note: '',
    ...extra,
  }
}

describe('ReviewDialog 审阅范围与模拟标记', () => {
  it('不再提供大型变更样例 demo 选项，实际只请求 actual 范围', async () => {
    vi.mocked(api.get).mockResolvedValue(reviewPayload())
    const wrapper = mount(ReviewDialog, { props: { modelValue: true, experimentId: 5 } })
    await flushPromises()
    expect(wrapper.find('[data-testid="review-scope"]').exists()).toBe(false)
    expect(wrapper.text()).not.toContain('大型变更样例')
    expect(wrapper.text()).not.toContain('9,600')
    const url = String(vi.mocked(api.get).mock.calls[0][0])
    expect(url).toContain('scope=actual')
    expect(wrapper.find('[data-testid="review-simulated-note"]').exists()).toBe(false)
    wrapper.unmount()
  })

  it('接口返回 simulated / mode=sim 时提示“模拟模板/模拟实验改动，非真实工具改动”', async () => {
    vi.mocked(api.get).mockResolvedValue(reviewPayload({ simulated: true }))
    const simulated = mount(ReviewDialog, { props: { modelValue: true, experimentId: 5 } })
    await flushPromises()
    expect(simulated.find('[data-testid="review-simulated-note"]').text()).toBe('模拟模板/模拟实验改动，非真实工具改动')
    simulated.unmount()

    vi.mocked(api.get).mockResolvedValue(reviewPayload({ mode: 'sim' }))
    const simMode = mount(ReviewDialog, { props: { modelValue: true, experimentId: 5 } })
    await flushPromises()
    expect(simMode.find('[data-testid="review-simulated-note"]').exists()).toBe(true)
    simMode.unmount()
  })
})

/* ---------- StorageView ---------- */

function storagePayload(extra: Record<string, any> = {}) {
  return {
    firm_id: 1,
    capacity_gb: 1000,
    used_gb: 500,
    reclaimable_gb: 50,
    protected_gb: 450,
    auto: false,
    locked: false,
    events: [],
    can_manage: true,
    protected_checkpoints: 2,
    protected_sources: 1,
    reuse_count: 0,
    protection: [],
    ...extra,
  }
}

describe('StorageView 真实磁盘展示', () => {
  it('标题为“企业磁盘”，未标记 simulated 时不显示模拟容量；未声明 available_actions 时 grow/cleanup 禁用并给出原因', async () => {
    vi.mocked(api.get).mockResolvedValue(storagePayload({ simulated: false }))
    const wrapper = mount(StorageView)
    await flushPromises()
    expect(wrapper.text()).toContain('企业磁盘')
    expect(wrapper.find('[data-testid="storage-simulated"]').exists()).toBe(false)
    expect(wrapper.text()).not.toContain('模拟新增 80 GB')
    const grow = wrapper.find('[data-testid="storage-grow"]')
    expect(grow.attributes('disabled')).toBeDefined()
    expect(wrapper.find('[data-testid="storage-grow-note"]').text()).toContain('扩容')
    expect(wrapper.find('[data-testid="storage-cleanup"]').attributes('disabled')).toBeDefined()
    expect(wrapper.find('[data-testid="storage-cleanup-note"]').text()).toContain('可回收')
    expect(wrapper.find('[data-testid="storage-lock"]').attributes('disabled')).toBeUndefined()
    expect(wrapper.find('[data-testid="storage-auto"]').attributes('disabled')).toBeUndefined()
    wrapper.unmount()
  })

  it('capacity/used 为 null 时显示未接入真实磁盘采集与 note，不做 null 计算/阈值判断；reclaimable 显示 —', async () => {
    vi.mocked(api.get).mockResolvedValue(
      storagePayload({
        simulated: false,
        capacity_gb: null,
        used_gb: null,
        reclaimable_gb: null,
        protected_gb: null,
        note: '尚未接入真实磁盘采集，以下为占位信息',
      }),
    )
    const wrapper = mount(StorageView)
    await flushPromises()
    expect(wrapper.find('[data-testid="storage-used"]').text()).toBe('未接入真实磁盘采集')
    expect(wrapper.text()).not.toContain('null')
    expect(wrapper.find('[data-testid="storage-note"]').text()).toBe('尚未接入真实磁盘采集，以下为占位信息')
    const bar = wrapper.find('.bar > span')
    expect(bar.attributes('style')).toContain('width: 0%')
    expect(wrapper.text()).not.toContain('存储水位达到 85% 预警阈值')
    const rows = wrapper.find('[data-testid="storage-assets"]').findAll('tbody tr')
    expect(rows[0].text()).toContain('—')
    expect(rows[1].text()).toContain('—')
    expect(wrapper.find('[data-testid="storage-lock"]').attributes('disabled')).toBeUndefined()
    expect(wrapper.find('[data-testid="storage-auto"]').attributes('disabled')).toBeUndefined()
    expect(wrapper.find('[data-testid="storage-grow"]').attributes('disabled')).toBeDefined()
    expect(wrapper.find('[data-testid="storage-cleanup"]').attributes('disabled')).toBeDefined()
    wrapper.unmount()
  })

  it('后端 available_actions 声明 grow 时启用按钮，不写死 80 GB；无返回消息时不虚构成功文案', async () => {
    vi.mocked(api.get).mockResolvedValue(storagePayload({ simulated: true, can_manage: true, available_actions: ['grow', 'toggle_lock', 'toggle_auto'] }))
    vi.mocked(api.post).mockResolvedValue(storagePayload({ simulated: true }))
    const wrapper = mount(StorageView)
    await flushPromises()
    expect(wrapper.find('[data-testid="storage-simulated"]').text()).toBe('模拟容量')
    const grow = wrapper.find('[data-testid="storage-grow"]')
    expect(grow.attributes('disabled')).toBeUndefined()
    expect(grow.text()).not.toContain('80')
    await grow.trigger('click')
    await flushPromises()
    expect(api.post).toHaveBeenCalledWith('/storage/actions', { action: 'grow' })
    expect(ElMessage.success).toHaveBeenCalledWith('模拟操作已执行（未变更真实磁盘）')
    expect(ElMessage.success).not.toHaveBeenCalledWith('存储操作已生效')
    wrapper.unmount()
  })

  it('后端返回 available_actions 不含 grow/cleanup 时禁用并说明；返回 message 时按其文案提示', async () => {
    vi.mocked(api.get).mockResolvedValue(storagePayload({ available_actions: ['toggle_lock'] }))
    const disabled = mount(StorageView)
    await flushPromises()
    expect(disabled.find('[data-testid="storage-grow"]').attributes('disabled')).toBeDefined()
    expect(disabled.find('[data-testid="storage-grow-note"]').text()).toContain('扩容')
    expect(disabled.find('[data-testid="storage-cleanup"]').attributes('disabled')).toBeDefined()
    expect(disabled.find('[data-testid="storage-lock"]').attributes('disabled')).toBeUndefined()
    disabled.unmount()

    vi.mocked(api.get).mockResolvedValue(storagePayload({ available_actions: ['toggle_lock'], locked: false }))
    vi.mocked(api.post).mockResolvedValue({ capacity_gb: 1000, used_gb: 500, locked: true, message: '已锁定中间文件' })
    const ok = mount(StorageView)
    await flushPromises()
    await ok.find('[data-testid="storage-lock"]').trigger('click')
    await flushPromises()
    expect(ElMessage.success).toHaveBeenCalledWith('已锁定中间文件')
    ok.unmount()
  })
})


describe('StorageView 加载失败与空数据', () => {
  it('加载失败弹错误提示，不渲染存储面板；无重试按钮时切换路由重挂载可恢复', async () => {
    // 第一次失败，第二次成功：模拟路由重进页面后的重新加载
    vi.mocked(api.get).mockRejectedValueOnce(new Error('存储服务不可用'))
    const failed = mount(StorageView)
    await flushPromises()
    // 失败：data 为 null，只显示加载占位文案，不渲染企业磁盘面板
    expect(failed.text()).toContain('加载存储信息中')
    expect(failed.text()).not.toContain('企业磁盘')
    // 错误通过 ElMessage.error 提示（页面本身无内联错误框）
    expect(ElMessage.error).toHaveBeenCalledWith('存储服务不可用')
    failed.unmount()

    // 重新挂载（等价于重进页面）：请求成功后渲染数据
    vi.mocked(api.get).mockResolvedValue(storagePayload({ simulated: false }))
    const ok = mount(StorageView)
    await flushPromises()
    expect(ok.find('[data-testid="storage-used"]').text()).toBe('500 / 1000 GB')
    expect(ok.text()).toContain('企业磁盘')
    ok.unmount()
  })

  it('无运行环境与清理记录时显示空态文案而不是空表异常', async () => {
    vi.mocked(api.get).mockImplementation((url: string) => {
      if (url.startsWith('/storage/history')) return Promise.resolve({ points: [] })
      return Promise.resolve(storagePayload({ environments: [], events: [] }))
    })
    const wrapper = mount(StorageView)
    await flushPromises()
    // 环境表显示空态行
    const envRows = wrapper.find('[data-testid="storage-envs"]').findAll('tbody tr')
    expect(envRows.some((r) => r.text().includes('尚未配置运行环境'))).toBe(true)
    // 清理记录空态
    expect(wrapper.find('[data-testid="storage-events"]').exists()).toBe(false)
    expect(wrapper.text()).toContain('暂无清理记录')
    // 保护表空态
    expect(wrapper.text()).toContain('暂无受保护的复用权重')
    // 历史无采样时显示提示（jsdom 无 canvas，图表降级不渲染）
    expect(wrapper.find('[data-testid="storage-history-empty"]').text()).toContain('暂无采样数据')
    wrapper.unmount()
  })
})

/* ---------- ProjectsView ---------- */

const TargetStub = defineComponent({
  name: 'TargetDialog',
  props: { modelValue: Boolean, project: Object, previousGoal: Object },
  setup() {
    return () => h('div', { class: 'target-stub' })
  },
})

function projectPayload(overrides: Record<string, any> = {}): any {
  return {
    id: 7,
    firm_id: 1,
    owner_id: 1,
    owner_name: '林星河',
    name: '语音降噪项目',
    domain: 0,
    share: false,
    mine: true,
    version: 2,
    info: [],
    metric_keys: [0],
    base_metrics: [null],
    metric_names: ['PESQ'],
    metric_defs: [{ key: 'pesq', name: 'PESQ', label: 'PESQ', unit: '', direction: 'ge', decimals: 3, format: 'number' }],
    dataset: { ver: 1, rows: [] },
    dataset_version: 1,
    tests: [],
    brief: '',
    goals: [],
    task_type: 'acoustic',
    task_type_label: '声学',
    env_id: 3,
    env: { id: 3, name: 'A100 训练机', host: 'h', port: 22, username: 'u', remote_root: '/r', reference_dir: '/ref' },
    resource_options: {
      mode: 'ssh', env_id: 3, env_name: 'A100 训练机', probed: true, gpus: [{ index: 0, name: 'RTX 4090', label: 'GPU 0' }],
      has_gpu: true, cpu_max: 4, slot_max: 2,
    },
    ...overrides,
  }
}

describe('ProjectsView 项目卡片与新建目标', () => {
  it('不再写死“CPU 基线”，展示真实任务类型/环境与 GPU；sim 项目仅按显式 mode=sim 标注模拟模式', async () => {
    vi.mocked(api.get).mockResolvedValue({
      projects: [
        projectPayload(),
        projectPayload({
          id: 8,
          name: '模拟项目',
          env_id: null,
          env: null,
          resource_options: { mode: 'sim', probed: false, gpus: [], has_gpu: false, cpu_max: 50, slot_max: 50 },
        }),
        projectPayload({ id: 9, name: '未知项目', env_id: null, env: null, resource_options: undefined }),
      ],
      drafts: [],
    })
    const wrapper = mount(ProjectsView, {
      global: { stubs: { TargetDialog: TargetStub, 'el-dialog': true } },
    })
    await flushPromises()
    expect(wrapper.text()).not.toContain('CPU 基线')
    expect(wrapper.find('[data-testid="project-card-7"]').text()).toContain('声学')
    expect(wrapper.find('[data-testid="project-card-7"]').text()).toContain('A100 训练机')
    expect(wrapper.find('[data-testid="project-card-7"]').text()).toContain('GPU')
    expect(wrapper.find('[data-testid="project-card-7"]').find('[data-testid="project-sim-tag"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="project-card-8"]').find('[data-testid="project-sim-tag"]').text()).toBe('模拟模式')
    expect(wrapper.find('[data-testid="project-card-9"]').find('[data-testid="project-sim-tag"]').exists()).toBe(false)
    wrapper.unmount()
  })

  it('新建目标前获取项目详情并把含 resource_options 的完整项目传给 TargetDialog', async () => {
    const listProject = projectPayload({ resource_options: undefined, env: undefined })
    vi.mocked(api.get).mockImplementation((url: string) => {
      if (url.startsWith('/projects?')) return Promise.resolve({ projects: [listProject], drafts: [] })
      if (url === '/projects/7') return Promise.resolve(projectPayload())
      return Promise.reject(new Error('unexpected ' + url))
    })
    const wrapper = mount(ProjectsView, {
      global: { stubs: { TargetDialog: TargetStub, 'el-dialog': true } },
    })
    await flushPromises()
    await wrapper.find('[data-testid="new-goal-7"]').trigger('click')
    await flushPromises()
    const target = wrapper.findComponent(TargetStub)
    expect(target.props('modelValue')).toBe(true)
    expect((target.props('project') as any).resource_options.mode).toBe('ssh')
    expect((target.props('project') as any).metric_defs).toBeDefined()
    wrapper.unmount()
  })
})

/* ---------- ChatView ---------- */

function chatDraft(overrides: Record<string, any> = {}): any {
  return {
    id: 1,
    kind: 'new',
    project_id: null,
    env_id: 3,
    env: null,
    test_env_id: null,
    test_env: null,
    values: ['声学项目', '语音降噪', '运行环境', '数据', '指标', '约束'],
    rows: [
      ['目录A', '', '/data/a', '1', undefined, ''],
      ['目录B', '', '/data/b', '1', 9, ''],
      ['目录C', '', '/data/c', '1', 2, ''],
    ],
    tests: [],
    messages: [{ role: 'assistant', content: '你好' }],
    index: -1,
    ready: false,
    test_kind_options: [],
    task_type: 'generic',
    context: null,
    ...overrides,
  }
}

describe('ChatView 真实数据与去模拟化', () => {
  async function mountChat(overrides: Record<string, any> = {}) {
    vi.mocked(api.get).mockImplementation((url: string) => {
      if (url.startsWith('/projects/chat-drafts/')) return Promise.resolve(chatDraft(overrides))
      if (url === '/training-envs') return Promise.resolve({ items: [] })
      return Promise.reject(new Error('unexpected ' + url))
    })
    vi.mocked(listTrainingEnvs).mockResolvedValue({ items: [] } as any)
    const wrapper = mount(ChatView, {
      global: {
        stubs: {
          ContextMeter: true,
          DatasetEditorDialog: true,
          AskDetail: true,
          'el-dialog': true,
        },
      },
    })
    await flushPromises()
    return wrapper
  }

  it('assistant 缺 model 时显示“◉ Orbit · Agent”而非“模拟助手”；移除示例回答按钮', async () => {
    const wrapper = await mountChat()
    expect(wrapper.text()).toContain('◉ Orbit · Agent')
    expect(wrapper.text()).not.toContain('模拟助手')
    expect(wrapper.find('[data-testid="chat-sample"]').exists()).toBe(false)
    expect(wrapper.text()).not.toContain('示例回答')
    wrapper.unmount()
  })

  it('草稿仅返回 env_id 而无 env 摘要时仍标为真实训练；数据行来源缺失/越界显示未登记', async () => {
    const wrapper = await mountChat()
    expect(wrapper.find('[data-testid="chat-env-mode-tag"]').text()).toBe('真实训练')
    expect(wrapper.find('[data-testid="chat-env-id-only"]').text()).toContain('#3')
    const items = wrapper.findAll('[data-testid="chat-row-item"]')
    expect(items.length).toBe(3)
    expect(items[0].text()).toContain('未登记')
    expect(items[0].text()).not.toContain('本地目录')
    expect(items[1].text()).toContain('未登记')
    expect(items[2].text()).toContain('公网下载')
    wrapper.unmount()
  })

  it('无 env 与 env_id 的草稿才显示模拟模式', async () => {
    const wrapper = await mountChat({ env_id: null, env: null })
    expect(wrapper.find('[data-testid="chat-env-mode-tag"]').text()).toBe('模拟模式')
    wrapper.unmount()
  })
})

/* ---------- OverviewView ---------- */

describe('OverviewView 项目基线', () => {
  it('base_metrics 缺失时不回退到 best：基线值显示未测量', async () => {
    const goal: any = {
      id: 21,
      project_id: 7,
      project_name: '项目甲',
      name: '目标甲',
      desc: '',
      state: '研究中',
      live_count: 0,
      hist_count: 1,
      mine: true,
      share: false,
      held: [],
      guide: '',
      metric_names: ['准确率 %'],
      metric_defs: [{ key: 'acc', name: '准确率', label: '准确率 %', unit: '%', direction: 'ge', decimals: 2, format: 'percent' }],
      best: [88.5],
      target: [90],
      live: [],
      trend: [],
      domain: 0,
    }
    vi.mocked(api.get).mockImplementation((url: string) => {
      if (url.startsWith('/overview')) {
        return Promise.resolve({
          stats: { live_experiments: 0, goals: 1, hist_experiments: 1, achieved: 0 },
          goals: [goal],
        })
      }
      if (url.includes('/graph')) {
        return Promise.resolve({
          goal_id: 21, mode: 'focus', hist_count: 1, live_count: 0, ghost_count: 0, node_count: 1, hidden_count: 0,
          nodes: [{ key: 'base', type: 'base', serial: 0, label: '基线', status: 'base', status_text: '基线', kind_name: '基线', primary_value: '', title: 'base' }],
          edges: [],
        })
      }
      return Promise.reject(new Error('unexpected ' + url))
    })
    const GraphStub = defineComponent({
      name: 'GraphView',
      props: { data: Object, mini: Boolean },
      emits: ['select'],
      setup(_, { emit }) {
        return () => h('button', { class: 'graph-base-emit', onClick: () => emit('select', { type: 'base' }) }, '基线')
      },
    })
    const wrapper = mount(OverviewView, {
      global: {
        plugins: [createPinia()],
        stubs: {
          GraphView: GraphStub,
          ReportDrawer: true,
          ReviewDialog: true,
          'el-dialog': ElDialogStub,
        },
      },
    })
    await flushPromises()
    expect(wrapper.text()).toContain('当前最佳：准确率 % 88.50%')
    await wrapper.find('.graph-base-emit').trigger('click')
    await flushPromises()
    const dialog = wrapper.find('.dialog-stub')
    expect(dialog.exists()).toBe(true)
    expect(dialog.text()).toContain('项目基线值')
    expect(dialog.find('[data-testid="overview-no-baseline"]').exists()).toBe(true)
    expect(dialog.text()).toContain('未测量')
    expect(dialog.text()).not.toContain('88.50%')
    wrapper.unmount()
  })
})
