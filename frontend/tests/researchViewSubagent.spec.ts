import { flushPromises, mount } from '@vue/test-utils'
import { openCoordinatorWindow } from './coordinatorWindow'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createPinia, setActivePinia } from 'pinia'
import { defineComponent, h, reactive } from 'vue'

vi.mock('../src/api/client', async () =>
  (await import('./helpers/mockApiClient')).apiClientMock({
    getGoalHypotheses: vi.fn().mockResolvedValue({ hypotheses: [], counts: { total: 0, open: 0, testing: 0, supported: 0, refuted: 0, inconclusive: 0, dropped: 0 } }),
  }),
)

vi.mock('element-plus/es/components/message/index', async () => (await import('./helpers/elementPlusMessageMock')).elementPlusMessageMock())
vi.mock('element-plus/es/components/message-box/index', () => ({
  ElMessageBox: { confirm: vi.fn() },
}))

const route = reactive({ params: { id: '4' } })
vi.mock('vue-router', () => ({
  useRoute: () => route,
  useRouter: () => ({ push: vi.fn() }),
}))

import { api } from '../src/api/client'
import { ElMessage } from 'element-plus/es/components/message/index'
import ResearchView from '../src/views/ResearchView.vue'

const stubs = {
  GraphView: true,
  ReportDrawer: true,
  ReviewDialog: true,
  TargetDialog: true,
  GoalSlotPanel: true,
  SlotTimeline: true,
  TrendChart: true,
  GoalEditDialog: true,
  DatasetEditorDialog: true,
  ExperimentAgentDialog: true,
  DirectorChatPanel: true,
  teleport: true,
  'el-dialog': defineComponent({
    name: 'ElDialog',
    props: { modelValue: Boolean, title: String },
    setup(props, { slots }) {
      return () => (props.modelValue ? h('div', { class: 'dialog-stub' }, [h('h3', props.title || ''), slots.default?.()]) : null)
    },
  }),
  'el-dropdown': true,
  'el-dropdown-menu': true,
  'el-dropdown-item': true,
}

function goalDetail(overrides: Record<string, any> = {}): any {
  return {
    id: 4, project_id: 7, project_name: '测试项目', name: '测试目标', domain: 0,
    metric_names: ['准确率 %'], labels: [], target: [90], desc: '', state: '研究中',
    n: 2, slots: null, tests: [['测试集A', '/data/a', '', '']], dataset: { ver: 1, rows: [] },
    dataset_version: 1, best: [80], top: 1, top_exp_id: null, serial: 1, guide: '',
    held: [], from_goal_id: null, brief: '', version: 1, config_version: 1, config_version_id: 1,
    owner_name: '测试用户', mine: true, share: false, live_count: 0, hist_count: 0, refresh_count: 0,
    max_concurrency: 2, device_usage: [{ device: 'GPU-1', running: 0, slots: 2 }],
    live: [], trend: [], log: [], can_revise: false, prompt_snapshot: '',
    metric_defs: [], conditions: [], base_metrics: [null],
    ...overrides,
  }
}

function subagentDetail(overrides: Record<string, any> = {}): any {
  return {
    id: 9, goal_id: 4, title: '调研数据', objective: '检查异常样本', mode: 'background',
    status: 'done', summary: '已完成', error: '', created_at: '2026-12-24 10:00:00',
    started_at: '2026-12-24 10:00:01', finished_at: '2026-12-24 10:05:00',
    updated_at: '2026-12-24 10:05:00', events_count: 1, last_event_at: null,
    ...overrides,
  }
}

let currentGoal: any = goalDetail()
let history: any = { messages: [], notices: [], agent_ready: true }
let subagents: Record<string, any> = {}
let eventsBySubagent: Record<string, any> = {}

function resetMocks() {
  currentGoal = goalDetail()
  history = { messages: [], notices: [], agent_ready: true }
  subagents = {}
  eventsBySubagent = {}
  vi.mocked(api.get).mockImplementation((url: string) => {
    if (url === '/goals/4') return Promise.resolve(currentGoal)
    if (url.startsWith('/goals/4/graph')) {
      return Promise.resolve({ goal_id: 4, mode: 'focus', nodes: [], edges: [], node_count: 0, hidden_count: 0, hist_count: 0, live_count: 0, ghost_count: 0 })
    }
    if (url === '/goals/4/coordinator/messages') return Promise.resolve(history)
    if (url.startsWith('/goals/4/audit')) return Promise.resolve({ items: [], total: 0, limit: 20, offset: 0 })
    if (url === '/projects/7') return Promise.resolve({ id: 7, base_metrics: [] })
    const detailMatch = /^\/goals\/4\/subagents\/(\d+)$/.exec(url)
    if (detailMatch) {
      const id = detailMatch[1]
      if (subagents[id]) return Promise.resolve(subagents[id])
      return Promise.reject(new Error('subagent not found ' + id))
    }
    const eventsMatch = /^\/goals\/4\/subagents\/(\d+)\/events\?after_seq=0$/.exec(url)
    if (eventsMatch) {
      const id = eventsMatch[1]
      if (eventsBySubagent[id]) return Promise.resolve(eventsBySubagent[id])
      return Promise.reject(new Error('subagent events not found ' + id))
    }
    return Promise.reject(new Error('unexpected ' + url))
  })
}

function deferred<T>() {
  let resolve!: (v: T) => void
  let reject!: (e: any) => void
  const promise = new Promise<T>((res, rej) => {
    resolve = res
    reject = rej
  })
  return { promise, resolve, reject }
}

let wrappers: any[] = []

async function mountView() {
  const wrapper = mount(ResearchView, { global: { stubs } })
  wrappers.push(wrapper)
  await flushPromises()
  await openCoordinatorWindow(wrapper)
  return wrapper
}

beforeEach(() => {
  vi.clearAllMocks()
  route.params.id = '4'
  setActivePinia(createPinia())
  vi.useFakeTimers({ toFake: ['setInterval', 'clearInterval'] })
  ;(Element.prototype as any).scrollIntoView = vi.fn()
  resetMocks()
})

afterEach(() => {
  wrappers.forEach((w) => {
    try {
      w.unmount()
    } catch {
      /* already unmounted */
    }
  })
  wrappers = []
  vi.useRealTimers()
})

describe('ResearchView 子 Agent 并发上限配置', () => {
  it('非属主不显示子 Agent 并发上限配置区块', async () => {
    currentGoal = goalDetail({ mine: false })
    const wrapper = await mountView()
    await flushPromises()
    expect(wrapper.find('[data-testid="goal-subagent-limit-panel"]').exists()).toBe(false)
  })

  it('字段缺省时显示默认生效值 3；后端返回后同步展示生效值与运行中数量；页面只展示不直接放输入框', async () => {
    const wrapper = await mountView()
    await flushPromises()
    const panel = wrapper.find('[data-testid="goal-subagent-limit-panel"]')
    expect(panel.exists()).toBe(true)
    expect(panel.text()).toContain('子 Agent 并发上限')
    expect(panel.text()).toContain('1–10')
    expect(panel.find('input').exists()).toBe(false)
    expect(panel.find('[data-testid="goal-subagent-limit-edit"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="goal-subagent-limit-effective"]').text()).toBe('3')
    wrapper.unmount()

    currentGoal = goalDetail({ subagent_max_parallel: 6, subagent_running: 2 })
    const wrapper2 = await mountView()
    await flushPromises()
    expect(wrapper2.find('[data-testid="goal-subagent-limit-effective"]').text()).toBe('6')
    expect(wrapper2.find('[data-testid="goal-subagent-limit-panel"]').text()).toContain('运行中 2 个')
    // 打开编辑弹窗时回填当前生效值
    await wrapper2.find('[data-testid="goal-subagent-limit-edit"]').trigger('click')
    await flushPromises()
    const dialog2 = wrapper2.find('[data-testid="goal-subagent-limit-dialog"]')
    expect(dialog2.exists()).toBe(true)
    expect((dialog2.find('[data-testid="goal-subagent-limit-input"]').element as HTMLInputElement).value).toBe('6')
  })

  it('目标轮询刷新时同步显示后端返回的 subagent_max_parallel', async () => {
    currentGoal = goalDetail({ subagent_max_parallel: 3 })
    const wrapper = await mountView()
    await flushPromises()
    expect(wrapper.find('[data-testid="goal-subagent-limit-effective"]').text()).toBe('3')

    currentGoal = goalDetail({ subagent_max_parallel: 7 })
    await vi.advanceTimersByTimeAsync(2200)
    await flushPromises()
    expect(wrapper.find('[data-testid="goal-subagent-limit-effective"]').text()).toBe('7')
  })

  it('越界或非整数输入在发送前提示，不调用保存接口', async () => {
    const wrapper = await mountView()
    await flushPromises()
    await wrapper.find('[data-testid="goal-subagent-limit-edit"]').trigger('click')
    await flushPromises()
    const dialog = wrapper.find('[data-testid="goal-subagent-limit-dialog"]')
    const input = dialog.find('[data-testid="goal-subagent-limit-input"]')
    const save = dialog.find('[data-testid="goal-subagent-limit-save"]')

    for (const bad of ['0', '11', '2.5', '-1', 'abc', '']) {
      await input.setValue(bad)
      await save.trigger('click')
      await flushPromises()
      const err = dialog.find('[data-testid="goal-subagent-limit-error"]')
      expect(err.exists()).toBe(true)
      expect(err.text()).toContain('1–10')
    }
    expect(api.put).not.toHaveBeenCalled()
    // 校验失败弹窗保持打开
    expect(wrapper.find('[data-testid="goal-subagent-limit-dialog"]').exists()).toBe(true)
  })

  it('弹窗内保存调用 PUT subagent-settings，成功提示、关闭弹窗并更新生效值', async () => {
    vi.mocked(api.put).mockResolvedValue({ max_parallel: 5 } as any)
    const wrapper = await mountView()
    await flushPromises()

    await wrapper.find('[data-testid="goal-subagent-limit-edit"]').trigger('click')
    await flushPromises()
    const dialog = wrapper.find('[data-testid="goal-subagent-limit-dialog"]')
    await dialog.find('[data-testid="goal-subagent-limit-input"]').setValue('5')
    await dialog.find('[data-testid="goal-subagent-limit-save"]').trigger('click')
    await flushPromises()

    expect(api.put).toHaveBeenCalledWith('/goals/4/subagent-settings', { max_parallel: 5 })
    expect(wrapper.find('[data-testid="goal-subagent-limit-effective"]').text()).toBe('5')
    expect(wrapper.find('[data-testid="goal-subagent-limit-dialog"]').exists()).toBe(false)
    expect(ElMessage.success).toHaveBeenCalledWith('子 Agent 并发上限已保存')
  })

  it('保存失败展示后端错误信息，弹窗不关闭且生效值保持不变', async () => {
    vi.mocked(api.put).mockRejectedValue(new Error('只有目标所有者可以修改'))
    const wrapper = await mountView()
    await flushPromises()

    await wrapper.find('[data-testid="goal-subagent-limit-edit"]').trigger('click')
    await flushPromises()
    const dialog = wrapper.find('[data-testid="goal-subagent-limit-dialog"]')
    await dialog.find('[data-testid="goal-subagent-limit-input"]').setValue('8')
    await dialog.find('[data-testid="goal-subagent-limit-save"]').trigger('click')
    await flushPromises()

    const err = dialog.find('[data-testid="goal-subagent-limit-error"]')
    expect(err.exists()).toBe(true)
    expect(err.text()).toContain('只有目标所有者可以修改')
    expect(wrapper.find('[data-testid="goal-subagent-limit-effective"]').text()).toBe('3')
    expect(wrapper.find('[data-testid="goal-subagent-limit-dialog"]').exists()).toBe(true)
  })

  it('保存中禁用输入与按钮，完成后恢复', async () => {
    const putD = deferred<{ max_parallel: number }>()
    vi.mocked(api.put).mockReturnValue(putD.promise as any)
    const wrapper = await mountView()
    await flushPromises()

    await wrapper.find('[data-testid="goal-subagent-limit-edit"]').trigger('click')
    await flushPromises()
    const dialog = wrapper.find('[data-testid="goal-subagent-limit-dialog"]')
    const input = dialog.find('[data-testid="goal-subagent-limit-input"]')
    const save = dialog.find('[data-testid="goal-subagent-limit-save"]')
    await input.setValue('4')
    await save.trigger('click')
    expect(api.put).toHaveBeenCalledWith('/goals/4/subagent-settings', { max_parallel: 4 })
    expect(save.attributes('disabled')).toBeDefined()
    expect(save.text()).toBe('保存中…')
    expect(input.attributes('disabled')).toBeDefined()

    putD.resolve({ max_parallel: 4 })
    await flushPromises()
    expect(wrapper.find('[data-testid="goal-subagent-limit-effective"]').text()).toBe('4')
    expect(wrapper.find('[data-testid="goal-subagent-limit-dialog"]').exists()).toBe(false)
  })
})

describe('ResearchView 协调者工具卡片打开子 Agent 弹窗', () => {
  function toolMessage(name: string, extra: Record<string, any> = {}, useSegments = true) {
    const tool = {
      type: 'tool',
      id: 't1',
      name,
      ok: true,
      summary: '',
      args: {},
      output: '',
      argsText: '',
      created_at: '2026-12-24 10:00:00',
      ...extra,
    }
    if (useSegments) {
      return {
        id: 1,
        role: 'assistant',
        content: '',
        created_at: '2026-12-24 10:00:00',
        tools: [],
        segments: [tool],
      }
    }
    const { type, id, ...legacy } = tool as any
    return {
      id: 1,
      role: 'assistant',
      content: '',
      created_at: '2026-12-24 10:00:00',
      tools: [legacy],
    }
  }

  it('spawn_subagent 工具结果含 subagent_id 时显示「查看子 Agent」，点击打开弹窗', async () => {
    history = {
      messages: [
        toolMessage('spawn_subagent', {
          args: { title: '调研数据', objective: '检查异常样本' },
          output: '{"subagent_id": 9, "status": "running", "title": "调研数据"}',
        }),
      ],
      notices: [],
      agent_ready: true,
    }
    subagents['9'] = subagentDetail({ id: 9 })
    eventsBySubagent['9'] = { items: [{ seq: 1, type: 'text', data: { text: '子任务输出' }, created_at: '2026-12-24 10:00:01' }], status: 'done', summary: '已完成' }

    const wrapper = await mountView()
    await flushPromises()

    const openBtn = wrapper.find('[data-testid="goal-chat-subagent-open"]')
    expect(openBtn.exists()).toBe(true)
    expect(openBtn.text()).toContain('查看子 Agent')
    expect(openBtn.text()).toContain('#9')
    expect(wrapper.find('[data-testid="subagent-dialog"]').exists()).toBe(false)

    await openBtn.trigger('click')
    await flushPromises()

    expect(api.get).toHaveBeenCalledWith('/goals/4/subagents/9')
    expect(api.get).toHaveBeenCalledWith('/goals/4/subagents/9/events?after_seq=0')
    const dialog = wrapper.find('[data-testid="subagent-dialog"]')
    expect(dialog.exists()).toBe(true)
    expect(dialog.text()).toContain('调研数据')
    expect(dialog.find('[data-testid="subagent-objective"]').text()).toContain('检查异常样本')
    const timeline = dialog.find('[data-testid="subagent-timeline"]')
    expect(timeline.text()).toContain('子任务输出')
  })

  it('get_subagent 从参数解析 subagent_id；解析不到 id 的工具卡片不显示入口', async () => {
    history = {
      messages: [
        toolMessage('get_subagent', { args: { subagent_id: 11 }, output: '{}' }),
        toolMessage('spawn_subagent', { args: { title: '无结果任务' }, output: '任务已创建，稍后查看' }),
        toolMessage('run_bash', { args: { command: 'ls' }, output: '{"subagent_id": 99}' }),
      ],
      notices: [],
      agent_ready: true,
    }
    const wrapper = await mountView()
    await flushPromises()

    const buttons = wrapper.findAll('[data-testid="goal-chat-subagent-open"]')
    expect(buttons.length).toBe(1)
    expect(buttons[0].text()).toContain('#11')
  })

  it('工具结果以文本形式出现 "subagent_id": N / "id": N 时也能解析，旧版 tools 字段同样生效', async () => {
    history = {
      messages: [
        toolMessage('spawn_subagent', { args: { title: 'A' }, output: '已创建子任务，{"subagent_id": 14}' }, false),
        toolMessage('get_subagent', { args: {}, output: '结果：{"id": 15, "title": "B"}' }, false),
      ],
      notices: [],
      agent_ready: true,
    }
    const wrapper = await mountView()
    await flushPromises()
    const buttons = wrapper.findAll('[data-testid="goal-chat-subagent-open"]')
    expect(buttons.length).toBe(2)
    expect(buttons[0].text()).toContain('#14')
    expect(buttons[1].text()).toContain('#15')
  })

  it('list_subagents 结果中的 items 渲染可点击入口，点击打开对应子 Agent', async () => {
    history = {
      messages: [
        toolMessage('list_subagents', {
          args: {},
          output: JSON.stringify({
            items: [
              { id: 21, title: '子任务A', status: 'running' },
              { id: 22, title: '子任务B', status: 'done' },
            ],
          }),
        }),
      ],
      notices: [],
      agent_ready: true,
    }
    subagents['21'] = subagentDetail({ id: 21, title: '子任务A', status: 'running', summary: '' })
    eventsBySubagent['21'] = { items: [], status: 'running', summary: '' }

    const wrapper = await mountView()
    await flushPromises()

    const list = wrapper.find('[data-testid="goal-chat-subagent-list"]')
    expect(list.exists()).toBe(true)
    const links = wrapper.findAll('[data-testid="goal-chat-subagent-link"]')
    expect(links.length).toBe(2)
    expect(links[0].text()).toContain('#21')
    expect(links[0].text()).toContain('子任务A')
    expect(list.text()).toContain('运行中')
    expect(links[1].text()).toContain('#22')
    expect(links[1].text()).toContain('子任务B')
    expect(list.text()).toContain('已完成')

    await links[0].trigger('click')
    await flushPromises()
    expect(api.get).toHaveBeenCalledWith('/goals/4/subagents/21')
    const dialog = wrapper.find('[data-testid="subagent-dialog"]')
    expect(dialog.exists()).toBe(true)
    expect(dialog.text()).toContain('子任务A')
    expect(dialog.find('[data-testid="subagent-status"]').text()).toBe('运行中')
  })
})
