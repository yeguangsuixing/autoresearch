import { flushPromises, mount } from '@vue/test-utils'
import { defineComponent, h } from 'vue'
import { beforeEach, describe, expect, it, vi } from 'vitest'

vi.mock('../src/api/client', () => ({
  api: { get: vi.fn(), post: vi.fn(), put: vi.fn(), patch: vi.fn(), del: vi.fn() },
  exportExperimentAgent: vi.fn(),
  exportExperimentReport: vi.fn(),
  cancelExperimentAgentMessage: vi.fn(),
  requestExperimentAgentCompact: vi.fn(),
}))

vi.mock('element-plus/es/components/message/index', () => ({
  ElMessage: { success: vi.fn(), error: vi.fn() },
}))

vi.mock('element-plus/es/components/message-box/index', () => ({
  ElMessageBox: { confirm: vi.fn() },
}))

import { ElMessageBox } from 'element-plus/es/components/message-box/index'
import { api } from '../src/api/client'
import ReportDrawer from '../src/components/ReportDrawer.vue'

function reportData(unstarted = false) {
  return {
    mode: 'sim',
    experiment: { id: 5, progress: 100, stage: '训练', kind_name: '参数调整', warm: false, mode: 'sim' },
    goal_id: 1,
    project_id: 2,
    project_name: '唤醒项目',
    goal_name: '提升唤醒率',
    domain: 0,
    metric_names: [],
    target: [],
    guide: '',
    header: {
      id: 5,
      serial: 12,
      title: '参数调整',
      status: '失败',
      live: false,
      unstarted,
      benchmark: null,
      time: '2026-01-01 10:00',
      duration: '12 分钟',
      parent_label: '基线',
      agent_slot: 1,
      metrics: null,
      prev: [],
    },
    sections: [
      {
        key: 'plan',
        title: '四、实验方案与具体改动',
        author: 'executor',
        blocks: [
          { type: 'p', text: '调整学习率与批次大小。' },
          { type: 'diff', lines: ['-lr = 0.001', '+lr = 0.0005'] },
        ],
      },
    ],
  }
}

const ElDialogStub = defineComponent({
  name: 'ElDialog',
  props: { modelValue: Boolean, title: String },
  emits: ['update:modelValue'],
  setup(props, { slots }) {
    return () =>
      props.modelValue
        ? h('div', { class: 'el-dialog-stub' }, [
            h('h3', props.title || ''),
            slots.default ? slots.default() : null,
            slots.footer ? slots.footer() : null,
          ])
        : null
  },
})

const OpsStub = {
  name: 'ExperimentOpsDialog',
  props: { modelValue: Boolean, experimentId: [Number, String], serial: Number },
  template: '<div class="ops-stub" :data-open="String(modelValue)"></div>',
}

const AgentStub = {
  name: 'ExperimentAgentDialog',
  props: { modelValue: Boolean, experimentId: [Number, String], serial: Number },
  template: '<div class="agent-stub" :data-open="String(modelValue)"></div>',
}

function mountDrawer(unstarted = false) {
  vi.mocked(api.get).mockResolvedValue(reportData(unstarted) as any)
  return mount(ReportDrawer, {
    props: { modelValue: true, experimentId: 5 },
    global: {
      stubs: {
        teleport: true,
        ElDialog: ElDialogStub,
        ExperimentOpsDialog: OpsStub,
        ExperimentAgentDialog: AgentStub,
      },
    },
  })
}

describe('ReportDrawer 顶部按钮层级', () => {
  beforeEach(() => {
    vi.mocked(api.get).mockReset()
    vi.mocked(api.post).mockReset()
    vi.mocked(ElMessageBox.confirm).mockReset()
  })

  it('顶部只留高频动作 + 「更多 ⋯」，低频操作收进菜单且 testid 保留', async () => {
    const wrapper = mountDrawer()
    await flushPromises()

    const topBar = wrapper.find('.report-actions')
    expect(topBar.exists()).toBe(true)
    expect(topBar.find('[data-testid="open-exp-agent"]').exists()).toBe(true)
    const more = topBar.find('[data-testid="report-more-actions"]')
    expect(more.exists()).toBe(true)
    expect(more.find('[data-testid="open-exp-ops"]').exists()).toBe(true)
    // 未启动实验才有重派，且收在「更多」里
    expect(more.find('[data-testid="redispatch-exp"]').exists()).toBe(false)

    // 顶部动作行最多 3 个可见按钮（Agent 过程 + 更多）
    const directButtons = Array.from(topBar.element.children).filter((el) => el.tagName === 'BUTTON')
    expect(directButtons.length).toBeLessThanOrEqual(3)
  })

  it('抽屉唯一 primary 是「展开变更审阅」，关闭按钮降为 small', async () => {
    const wrapper = mountDrawer()
    await flushPromises()
    const primaries = wrapper.findAll('button.primary')
    expect(primaries).toHaveLength(1)
    expect(primaries[0].attributes('data-testid')).toBe('open-review')
    expect(wrapper.find('[data-testid="report-close"]').classes()).toContain('small')
    expect(wrapper.find('[data-testid="report-close-bottom"]').classes()).toContain('small')

    await wrapper.find('[data-testid="open-review"]').trigger('click')
    expect(wrapper.emitted('open-review')?.[0]).toEqual([5])
  })

  it('第四部分只给改动概况，明细通过「展开变更审阅」打开', async () => {
    const data: any = reportData()
    data.sections[0].blocks = [
      { type: 'p', text: '改动 12 个文件；3 项失败；执行 4 条命令。具体改动与 diff 不在此展开，点击「展开变更审阅」查看逐文件内容。' },
      { type: 'review', text: '逐文件改动、diff 与审阅入口' },
    ]
    vi.mocked(api.get).mockResolvedValue(data)
    const wrapper = mount(ReportDrawer, {
      props: { modelValue: true, experimentId: 5 },
      global: {
        stubs: { teleport: true, ElDialog: ElDialogStub, ExperimentOpsDialog: OpsStub, ExperimentAgentDialog: AgentStub },
      },
    })
    await flushPromises()

    const hint = wrapper.find('[data-testid="report-review-hint"]')
    expect(hint.exists()).toBe(true)
    expect(hint.text()).toContain('逐文件改动')
    expect(wrapper.text()).toContain('具体改动与 diff 不在此展开')
    expect(wrapper.find('pre.diff').exists()).toBe(false)
    expect(wrapper.findAll('[data-testid="open-review"]')).toHaveLength(1)
    await wrapper.find('[data-testid="open-review"]').trigger('click')
    expect(wrapper.emitted('open-review')?.[0]).toEqual([5])
    wrapper.unmount()
  })

  it('「Agent 过程」「运维」仍能打开对应对话框，点击后菜单收起', async () => {
    const wrapper = mountDrawer()
    await flushPromises()
    const details = wrapper.find('[data-testid="report-more-actions"]').element as HTMLDetailsElement
    details.open = true
    await wrapper.find('[data-testid="open-exp-ops"]').trigger('click')
    expect(details.open).toBe(false)
    expect(wrapper.find('.ops-stub').attributes('data-open')).toBe('true')

    await wrapper.find('[data-testid="open-exp-agent"]').trigger('click')
    expect(wrapper.find('.agent-stub').attributes('data-open')).toBe('true')
  })

  it('重派为 danger 且先弹出系统风格确认弹窗；取消则不调用接口', async () => {
    const wrapper = mountDrawer(true)
    await flushPromises()

    const btn = wrapper.find('[data-testid="redispatch-exp"]')
    expect(btn.exists()).toBe(true)
    expect(btn.classes()).toEqual(expect.arrayContaining(['danger', 'small']))

    await btn.trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="redispatch-dialog"]').exists()).toBe(true)
    expect(api.post).not.toHaveBeenCalled()

    await wrapper.find('[data-testid="redispatch-cancel"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="redispatch-dialog"]').exists()).toBe(false)
    expect(api.post).not.toHaveBeenCalled()
    expect(wrapper.emitted('redispatch')).toBeUndefined()
  })

  it('弹窗内确认重派后才调用接口并通知外层刷新', async () => {
    const wrapper = mountDrawer(true)
    await flushPromises()

    await wrapper.find('[data-testid="redispatch-exp"]').trigger('click')
    await flushPromises()
    await wrapper.find('[data-testid="redispatch-confirm"]').trigger('click')
    await flushPromises()
    expect(api.post).toHaveBeenCalledWith('/experiments/5/redispatch', {})
    expect(wrapper.emitted('redispatch')?.[0]).toEqual([5])
    expect(wrapper.emitted('update:modelValue')?.[0]).toEqual([false])
  })

  it('关闭按钮（顶部 / 底部）都能关闭抽屉', async () => {
    const wrapper = mountDrawer()
    await flushPromises()
    await wrapper.find('[data-testid="report-close"]').trigger('click')
    await wrapper.find('[data-testid="report-close-bottom"]').trigger('click')
    expect(wrapper.emitted('update:modelValue')).toEqual([[false], [false]])
  })
})

describe('ReportDrawer 章节 Markdown 与右侧目录', () => {
  function richReport() {
    const base: any = reportData()
    base.sections = [
      { key: 'background', title: '一、研究背景', author: 'coordinator', blocks: [{ type: 'p', text: '背景说明' }] },
      {
        key: 'hypothesis',
        title: '三、实验目标与假设',
        author: 'coordinator',
        blocks: [
          { type: 'md', title: '人工指导', text: '**优先**保证误唤醒不超标，参考 `config.yaml`' },
          { type: 'md', title: '目标说明（brief）', text: '- 目标一\n- 目标二' },
        ],
      },
      { key: 'plan', title: '四、实验方案与具体改动', author: 'executor', blocks: [{ type: 'p', text: '方案' }] },
    ]
    return base
  }

  function mountRich() {
    vi.mocked(api.get).mockResolvedValue(richReport() as any)
    return mount(ReportDrawer, {
      props: { modelValue: true, experimentId: 5 },
      global: {
        stubs: { teleport: true, ExperimentOpsDialog: OpsStub, ExperimentAgentDialog: AgentStub },
      },
    })
  }

  beforeEach(() => {
    vi.mocked(api.get).mockReset()
    vi.mocked(api.post).mockReset()
    vi.mocked(api.put).mockReset()
    vi.mocked(api.patch).mockReset()
    vi.mocked(api.del).mockReset()
  })

  it('人工指导与 brief 按 Markdown 渲染', async () => {
    const wrapper = mountRich()
    await flushPromises()
    const html = wrapper.html()
    expect(html).toContain('<strong>优先</strong>')
    expect(html).toContain('<code>config.yaml</code>')
    expect(html).toContain('<li>目标一</li>')
    expect(wrapper.text()).not.toContain('**优先**')
  })

  it('右侧目录列出章节，点击后滚动到对应章节', async () => {
    const scrollSpy = vi.fn()
    const original = Element.prototype.scrollIntoView
    Element.prototype.scrollIntoView = scrollSpy as any
    try {
      const wrapper = mountRich()
      await flushPromises()
      const toc = wrapper.find('[data-testid="report-toc"]')
      expect(toc.exists()).toBe(true)
      expect(toc.findAll('a')).toHaveLength(3)
      expect(toc.text()).toContain('三、实验目标与假设')
      await wrapper.find('[data-testid="toc-hypothesis"]').trigger('click')
      expect(scrollSpy).toHaveBeenCalledTimes(1)
    } finally {
      Element.prototype.scrollIntoView = original
    }
  })
})
