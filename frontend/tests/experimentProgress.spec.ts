import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { defineComponent, h, reactive } from 'vue'

vi.mock('../src/api/client', () => ({
  api: { get: vi.fn(), post: vi.fn(), put: vi.fn(), patch: vi.fn(), del: vi.fn() },
}))

vi.mock('element-plus/es/components/message/index', () => ({
  ElMessage: { success: vi.fn(), error: vi.fn(), warning: vi.fn(), info: vi.fn() },
}))

const route = reactive({
  path: '/experiments/11/progress',
  params: { id: '11' } as Record<string, string>,
  query: {} as Record<string, any>,
})
const pushMock = vi.fn()

vi.mock('vue-router', () => ({
  useRoute: () => route,
  useRouter: () => ({ push: pushMock }),
}))

import { api } from '../src/api/client'
import ExperimentProgressView from '../src/views/ExperimentProgressView.vue'
import ExperimentProgressModal from '../src/components/ExperimentProgressModal.vue'

const ElDialogStub = defineComponent({
  name: 'ElDialog',
  props: { modelValue: Boolean, title: String },
  emits: ['update:modelValue'],
  setup(props, { slots }) {
    return () =>
      props.modelValue ? h('div', { class: 'el-dialog' }, [slots.default ? slots.default() : null]) : null
  },
})

function dto(overrides: Record<string, any> = {}): any {
  const live = overrides.live ?? true
  return {
    experiment: {
      id: 11, serial: 3, goal_id: 5, goal_name: '提升准确率', project_name: '演示项目',
      title: 'EXP-3', kind_name: '剪枝', state: live ? 'running' : 'completed', result: live ? '' : '刷新最佳',
      mode: 'real', execution_mode: 'executor', launch_state: 'submitted', remote_status: 'running',
      remote_exit: null, device_text: 'GPU 0', created_at: '2026-12-27 10:00:00',
      finished_at: live ? '' : '2026-12-27 10:30:00', remote_started_at: '2026-12-27 10:05:00',
      live, unstarted: false, progress: { label: 'epoch 3/10（30%）', percent: 30 }, percent: 30,
      elapsed_label: '25 分 00 秒', metrics: null, metric_names: ['准确率 %'], test_metrics: null,
      best_checkpoint: live ? '' : 'epoch-2.pt',
      agent_session: { status: 'running', phase: 'supervise', supervise_wait: true, rounds: 2, tool_calls: 3 },
      ...(overrides.experiment || {}),
    },
    lanes: [
      { key: 'user', label: '用户 / 所有者' },
      { key: 'coordinator', label: '协调者 Agent' },
      { key: 'platform', label: '平台调度与服务' },
      { key: 'executor', label: '执行者 Agent' },
      { key: 'remote', label: '远端训练环境 / 模拟引擎' },
      { key: 'test', label: '独立测试环境' },
    ],
    stages: [
      { key: 'dispatch', title: '派发创建', actor: 'coordinator', status: 'done', status_label: '已完成', summary: '实验 #3 已创建', time: '', note: '',
        items: [{ lane: 'user', title: '发起研究', text: '目标「提升准确率」', time: '', tone: 'done', badge: '' }] },
      { key: 'workspace', title: '准备工作区', actor: 'platform', status: 'done', status_label: '已完成', summary: '/remote/exp-3', time: '', note: '', items: [
        { lane: 'platform', title: '创建实验工作目录', text: '/remote/exp-3', time: '', tone: 'done', badge: '' },
      ] },
      { key: 'agent', title: '执行者准备改动', actor: 'executor', status: 'done', status_label: '已完成', summary: 'mock · 2 轮', time: '', note: '', items: [] },
      { key: 'submit', title: '提交训练', actor: 'platform', status: 'done', status_label: '已完成', summary: '已提交远端训练', time: '', note: '', items: [] },
      { key: 'training', title: '训练运行', actor: 'remote', status: live ? 'current' : 'done', status_label: live ? '进行中' : '已完成',
        summary: '远端训练运行中 · 进度 epoch 3/10（30%）', time: '', note: '',
        items: [
          { lane: 'remote', title: '远端训练进程', text: '状态 running · 进度 epoch 3/10（30%）', time: '', tone: live ? 'current' : 'done', badge: '' },
          { lane: 'executor', title: '执行者 Agent 监督训练', text: '等待训练进展 / 新消息（监督会话在线）', time: '', tone: 'current', badge: '' },
        ] },
      { key: 'metrics', title: '指标评测', actor: 'test', status: live ? 'pending' : 'done', status_label: live ? '未到达' : '已完成',
        summary: live ? '等待训练结束' : '已评估 2 个 checkpoint', time: '', note: '', items: [] },
      { key: 'summary', title: '总结沉淀', actor: 'platform', status: live ? 'pending' : 'done', status_label: live ? '未到达' : '已完成',
        summary: live ? '等待实验收口' : '结果：刷新最佳', time: '', note: '', items: [] },
    ],
    current_stage: {
      key: live ? 'training' : 'summary',
      index: live ? 4 : 6,
      title: live ? '训练运行' : '总结沉淀',
      status: live ? 'current' : 'done',
      status_label: live ? '进行中' : '已完成',
      summary: '',
      label: live ? '训练运行（进行中）' : '已完成 · 总结沉淀',
    },
    outcome: live ? 'running' : 'success',
    outcome_label: live ? '训练运行（进行中）' : '已完成 · 总结沉淀',
    server_time: '2026-12-27 10:20:00',
    poll_hint_ms: 2000,
    ...overrides,
  }
}

let wrappers: any[] = []
let intervals: number[] = []
const realSetInterval = window.setInterval

beforeEach(() => {
  vi.clearAllMocks()
  route.params = { id: '11' }
  route.query = {}
  wrappers = []
  intervals = []
  vi.spyOn(window, 'setInterval').mockImplementation(((fn: any, ms?: number) => {
    const id = realSetInterval(() => {}, 1_000_000)
    intervals.push(ms || 0)
    ;(window as any).__testTick = (window as any).__testTick || []
    ;(window as any).__testTick.push(fn)
    return id as any
  }) as any)
})

afterEach(() => {
  wrappers.splice(0).forEach((w) => w.unmount())
  vi.restoreAllMocks()
})

describe('ExperimentProgressView 实验进度详情图独立页面', () => {
  it('实时展示当前阶段标注、阶段状态与角色泳道消息，并按运行态短周期轮询', async () => {
    vi.mocked(api.get).mockResolvedValue(dto() as any)
    const wrapper = mount(ExperimentProgressView)
    wrappers.push(wrapper)
    await flushPromises()
    expect(api.get).toHaveBeenCalledWith('/experiments/11/progress-diagram')
    expect(wrapper.find('[data-testid="exp-progress-page"]').exists()).toBe(true)
    expect(wrapper.get('[data-testid="ep-title"]').text()).toBe('EXP-3')
    expect(wrapper.get('[data-testid="ep-exec-mode"]').text()).toContain('执行者 Agent 监督')
    // 当前阶段标注
    const cur = wrapper.get('[data-testid="ep-current-stage"]')
    expect(cur.attributes('data-stage')).toBe('training')
    expect(wrapper.get('[data-testid="ep-current-title"]').text()).toBe('训练运行')
    expect(wrapper.get('[data-testid="ep-current-status"]').text()).toBe('进行中')
    expect(wrapper.get('[data-testid="ep-current-label"]').text()).toBe('训练运行（进行中）')
    // 各阶段状态
    expect(wrapper.get('[data-testid="ep-stage-dispatch"]').attributes('data-status')).toBe('done')
    expect(wrapper.get('[data-testid="ep-stage-training"]').attributes('data-status')).toBe('current')
    expect(wrapper.get('[data-testid="ep-stage-metrics"]').attributes('data-status')).toBe('pending')
    // 角色泳道消息
    const trainingGroup = wrapper.get('[data-testid="ep-group-training"]')
    expect(trainingGroup.text()).toContain('执行者 Agent 监督训练')
    expect(trainingGroup.text()).toContain('远端训练进程')
    expect(trainingGroup.findAll('.ep-item').map((n) => n.attributes('data-lane'))).toEqual(['remote', 'executor'])
    // 运行态轮询间隔 2s
    expect(intervals).toContain(2000)
    expect(wrapper.get('[data-testid="ep-updated"]').text()).toContain('2026-12-27 10:20:00')
  })

  it('平台事件与轮询触发实时刷新，当前阶段随之变化；完成后降低刷新频率', async () => {
    vi.mocked(api.get).mockResolvedValueOnce(dto() as any)
    const wrapper = mount(ExperimentProgressView)
    wrappers.push(wrapper)
    await flushPromises()
    expect(wrapper.get('[data-testid="ep-current-title"]').text()).toBe('训练运行')

    // 平台事件（goal.updated）触发立即刷新；第二次返回已完成阶段
    vi.mocked(api.get).mockResolvedValueOnce(dto({ live: false }) as any)
    window.dispatchEvent(new CustomEvent('orbit:event', { detail: { type: 'goal.updated', goal_id: 5 } }))
    await flushPromises()
    expect(api.get).toHaveBeenCalledTimes(2)
    expect(wrapper.get('[data-testid="ep-current-title"]').text()).toBe('总结沉淀')
    expect(wrapper.get('[data-testid="ep-current-status"]').text()).toBe('已完成')
    expect(wrapper.get('[data-testid="ep-current-label"]').text()).toBe('已完成 · 总结沉淀')
    expect(wrapper.get('[data-testid="ep-stage-summary"]').attributes('data-status')).toBe('done')
    // 已完成：兜底刷新改为 15s
    expect(intervals[intervals.length - 1]).toBe(15000)
    // 其他目标的事件不触发刷新
    window.dispatchEvent(new CustomEvent('orbit:event', { detail: { type: 'goal.updated', goal_id: 99 } }))
    await flushPromises()
    expect(api.get).toHaveBeenCalledTimes(2)
  })

  it('支持路径 /goals/:goalId/experiments/:expId/progress 与手动刷新、关闭自动刷新', async () => {
    route.params = { goalId: '5', expId: '22' } as any
    vi.mocked(api.get).mockResolvedValue(dto({ experiment: { id: 22, serial: 4, goal_id: 5 } }) as any)
    const wrapper = mount(ExperimentProgressView)
    wrappers.push(wrapper)
    await flushPromises()
    expect(api.get).toHaveBeenCalledWith('/experiments/22/progress-diagram')
    await wrapper.get('[data-testid="ep-refresh"]').trigger('click')
    await flushPromises()
    expect(api.get).toHaveBeenCalledTimes(2)
    await wrapper.get('[data-testid="ep-auto-toggle"]').trigger('click')
    await wrapper.get('[data-testid="ep-refresh"]').trigger('click')
    await flushPromises()
    expect(api.get).toHaveBeenCalledTimes(3)
    // 返回目标按钮跳转到目标研究页
    await wrapper.get('[data-testid="ep-back-goal"]').trigger('click')
    expect(pushMock).toHaveBeenCalledWith('/goals/5')
  })
})

describe('ExperimentProgressModal 弹窗入口', () => {
  it('打开后拉取进度详情图并展示阶段与泳道，刷新更新数据', async () => {
    vi.mocked(api.get).mockResolvedValue(dto() as any)
    const wrapper = mount(ExperimentProgressModal, {
      props: { modelValue: false, experimentId: 11, serial: 3 },
      global: { stubs: { 'el-dialog': ElDialogStub } },
    })
    wrappers.push(wrapper)
    await wrapper.setProps({ modelValue: true })
    await flushPromises()
    expect(api.get).toHaveBeenCalledWith('/experiments/11/progress-diagram')
    expect(wrapper.get('[data-testid="epm-current-title"]').text()).toBe('训练运行')
    expect(wrapper.get('[data-testid="epm-current-label"]').text()).toBe('训练运行（进行中）')
    expect(wrapper.get('[data-testid="epm-stage-training"]').attributes('data-status')).toBe('current')
    expect(wrapper.get('[data-testid="epm-group-training"]').text()).toContain('执行者 Agent 监督训练')

    vi.mocked(api.get).mockResolvedValueOnce(dto({ live: false }) as any)
    await wrapper.get('[data-testid="epm-refresh"]').trigger('click')
    await flushPromises()
    expect(wrapper.get('[data-testid="epm-current-title"]').text()).toBe('总结沉淀')
    expect(wrapper.get('[data-testid="epm-current-status"]').text()).toBe('已完成')

    const openSpy = vi.spyOn(window, 'open').mockImplementation(() => null)
    await wrapper.get('[data-testid="epm-open-page"]').trigger('click')
    expect(openSpy).toHaveBeenCalledWith('/experiments/11/progress', '_blank', 'noopener')
    expect(wrapper.emitted('update:modelValue')?.at(-1)).toEqual([false])
  })
})
