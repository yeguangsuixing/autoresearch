import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { defineComponent, h, reactive } from 'vue'

vi.mock('../src/api/client', async () => (await import('./helpers/mockApiClient')).apiClientMock())

vi.mock('element-plus/es/components/message/index', async () => (await import('./helpers/elementPlusMessageMock')).elementPlusMessageMock())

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
import ExperimentSequenceDiagram from '../src/components/ExperimentSequenceDiagram.vue'

const ElDialogStub = defineComponent({
  name: 'ElDialog',
  props: { modelValue: Boolean, title: String },
  emits: ['update:modelValue'],
  setup(props, { slots }) {
    return () =>
      props.modelValue ? h('div', { class: 'el-dialog' }, [slots.default ? slots.default() : null]) : null
  },
})

const ACTORS = [
  { key: 'user', label: '用户', full: '用户 / 所有者' },
  { key: 'coordinator', label: '协调者', full: '协调者 Agent' },
  { key: 'platform', label: '平台', full: '平台调度与服务' },
  { key: 'executor', label: '执行者', full: '执行者 Agent' },
  { key: 'remote', label: '远端', full: '远端训练环境 / 模拟引擎' },
  { key: 'test', label: '测试环境', full: '独立测试环境' },
]

function seqEvents(live: boolean) {
  const events: any[] = [
    { id: 'seq-1', from: 'user', to: 'platform', msg: '启动目标「提升准确率」（开始研究）', ts: '2026-12-27 10:00:00', kind: 'request', stage: 'dispatch', live: false },
    { id: 'seq-2', from: 'coordinator', to: 'platform', msg: 'start_experiment 派发：方向「剪枝」 · 唯一改动：剪掉 20% 通道', ts: '2026-12-27 10:00:00', kind: 'request', stage: 'dispatch', live: false },
    { id: 'seq-3', from: 'platform', to: 'platform', msg: '创建实验 EXP-3（真实训练 · 执行者监督 · 槽位 GPU 0）', ts: '2026-12-27 10:00:00', kind: 'internal', stage: 'dispatch', live: false },
    { id: 'seq-4', from: 'platform', to: 'remote', msg: '创建实验工作目录 /remote/exp-3', ts: '2026-12-27 10:00:02', kind: 'request', stage: 'workspace', live: false },
    { id: 'seq-5', from: 'platform', to: 'executor', msg: '执行者 Agent 准备改动（2 轮 · 3 次工具调用 · 上下文 20%）', ts: '2026-12-27 10:00:05', kind: 'request', stage: 'agent', live: false },
    { id: 'seq-6', from: 'coordinator', to: 'executor', msg: 'send_experiment_message（delivered）：请先检查学习率', ts: '2026-12-27 10:02:00', kind: 'message', stage: 'agent', live: false },
    { id: 'seq-7', from: 'executor', to: 'platform', msg: 'submit_training：确认工作区可训练', ts: '2026-12-27 10:04:00', kind: 'decision', stage: 'agent', live: false },
    { id: 'seq-8', from: 'platform', to: 'remote', msg: '提交远端训练：写 run.sh 并 setsid nohup 启动', ts: '2026-12-27 10:05:00', kind: 'request', stage: 'submit', live: false },
    { id: 'seq-9', from: 'remote', to: 'platform', msg: '训练已启动（状态 submitted）', ts: '2026-12-27 10:05:01', kind: 'reply', stage: 'submit', live: false },
    { id: 'seq-10', from: 'platform', to: 'coordinator', msg: '平台事件【准备完成】实验 #3 已提交远端训练', ts: '2026-12-27 10:05:01', kind: 'notice', stage: 'submit', live: false },
    { id: 'seq-11', from: 'platform', to: 'remote', msg: '轮询训练状态（running · 进度 epoch 3/10（30%））', ts: '2026-12-27 10:15:00', kind: 'reply', stage: 'training', live: false },
    { id: 'seq-12', from: 'remote', to: 'platform', msg: 'orbit_metrics.py 返回最新指标：准确率 % 93.5', ts: '2026-12-27 10:15:00', kind: 'reply', stage: 'training', live: false },
    { id: 'seq-13', from: 'platform', to: 'executor', msg: '执行者监督会话保持在线（等待训练进展）', ts: '2026-12-27 10:15:02', kind: 'request', stage: 'training', live: false },
  ]
  if (live) {
    events.push({ id: 'seq-14', from: 'executor', to: 'platform', msg: '监督会话等待训练进展 / 新消息（实时）', ts: '', kind: 'live', stage: 'training', live: true })
  } else {
    events.push(
      { id: 'seq-14', from: 'remote', to: 'platform', msg: '训练进程结束（退出码 0，状态 exited）', ts: '2026-12-27 10:30:00', kind: 'reply', stage: 'training', live: false },
      { id: 'seq-15', from: 'executor', to: 'test', msg: 'run_eval 评估 checkpoint：epoch-2.pt', ts: '2026-12-27 10:31:00', kind: 'request', stage: 'metrics', live: false },
      { id: 'seq-16', from: 'test', to: 'executor', msg: '返回 dev 指标：epoch-2.pt 准确率 % 94.25', ts: '2026-12-27 10:31:30', kind: 'reply', stage: 'metrics', live: false },
      { id: 'seq-17', from: 'executor', to: 'platform', msg: 'finish_experiment：假设成立，指标 94.25', ts: '2026-12-27 10:32:00', kind: 'decision', stage: 'summary', live: false },
      { id: 'seq-18', from: 'platform', to: 'coordinator', msg: '平台事件：实验 #3 · completed · 远端状态 exited → 协调者总结并决定下一步', ts: '2026-12-27 10:32:00', kind: 'notice', stage: 'summary', live: false },
      { id: 'seq-19', from: 'platform', to: 'user', msg: '用户通知：experiment_best + experiment_done（刷新最佳）', ts: '2026-12-27 10:32:00', kind: 'notice', stage: 'summary', live: false },
    )
  }
  return { actors: ACTORS, events, count: events.length, live_count: live ? 1 : 0 }
}

function dto(overrides: Record<string, any> = {}): any {
  const live = overrides.live ?? true
  const stageStatus: Record<string, [string, string]> = live
    ? {
        dispatch: ['done', '已完成'], workspace: ['done', '已完成'], agent: ['done', '已完成'],
        submit: ['done', '已完成'], training: ['current', '进行中'], metrics: ['pending', '未到达'], summary: ['pending', '未到达'],
      }
    : {
        dispatch: ['done', '已完成'], workspace: ['done', '已完成'], agent: ['done', '已完成'],
        submit: ['done', '已完成'], training: ['done', '已完成'], metrics: ['done', '已完成'], summary: ['done', '已完成'],
      }
  const staging = [
    ['dispatch', '派发创建', '实验 #3 已创建并锁定槽位', '2026-12-27 10:00:00'],
    ['workspace', '准备工作区', '/remote/exp-3', ''],
    ['agent', '执行者准备改动', 'mock · 2 轮', ''],
    ['submit', '提交训练', '已提交远端训练', '2026-12-27 10:05:00'],
    ['training', '训练运行', live ? '远端训练运行中 · 进度 epoch 3/10（30%）' : '已评估 2 个 checkpoint', '2026-12-27 10:05:00'],
    ['metrics', '指标评测', live ? '等待训练结束' : '已评估 2 个 checkpoint', '2026-12-27 10:30:00'],
    ['summary', '总结沉淀', live ? '等待实验收口' : '结果：刷新最佳', '2026-12-27 10:32:00'],
  ] as const
  return {
    experiment: {
      id: 11, serial: 3, goal_id: 5, goal_name: '提升准确率', project_name: '演示项目',
      title: 'EXP-3', kind_name: '剪枝', state: live ? 'running' : 'completed', result: live ? '' : '刷新最佳',
      mode: 'real', execution_mode: 'executor', launch_state: 'submitted', remote_status: live ? 'running' : 'exited',
      remote_exit: live ? null : 0, device_text: 'GPU 0', created_at: '2026-12-27 10:00:00',
      finished_at: live ? '' : '2026-12-27 10:32:00', remote_started_at: '2026-12-27 10:05:00',
      live, unstarted: false, progress: { label: 'epoch 3/10（30%）', percent: 30 },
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
    stages: staging.map(([key, title, summary, time]) => ({
      key, title, actor: 'platform', status: stageStatus[key][0], status_label: stageStatus[key][1],
      summary, time, note: '',
    })),
    current_stage: {
      key: live ? 'training' : 'summary',
      index: live ? 4 : 6,
      title: live ? '训练运行' : '总结沉淀',
      status: live ? 'current' : 'done',
      status_label: live ? '进行中' : '已完成',
      summary: '',
      label: live ? '训练运行（进行中）' : '已完成 · 总结沉淀',
    },
    sequence: overrides.sequence || seqEvents(live),
    outcome: live ? 'running' : 'success',
    outcome_label: live ? '训练运行（进行中）' : '已完成 · 总结沉淀',
    server_time: '2026-12-27 10:20:00',
    poll_hint_ms: 2000,
    ...Object.fromEntries(Object.entries(overrides).filter(([k]) => k !== 'live' && k !== 'experiment' && k !== 'sequence')),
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

describe('ExperimentProgressView 实验进度详情图（时序图）', () => {
  it('展示顶部角色列、带箭头的时序交互、自身动作与实时箭头，并标注当前阶段', async () => {
    vi.mocked(api.get).mockResolvedValue(dto() as any)
    const wrapper = mount(ExperimentProgressView)
    wrappers.push(wrapper)
    await flushPromises()
    expect(api.get).toHaveBeenCalledWith('/experiments/11/progress-diagram')
    expect(wrapper.get('[data-testid="ep-title"]').text()).toBe('EXP-3')
    expect(wrapper.get('[data-testid="ep-exec-mode"]').text()).toContain('执行者 Agent 监督')
    // 当前阶段标注
    const cur = wrapper.get('[data-testid="ep-current-stage"]')
    expect(cur.attributes('data-stage')).toBe('training')
    expect(wrapper.get('[data-testid="ep-current-title"]').text()).toBe('训练运行')
    expect(wrapper.get('[data-testid="ep-current-status"]').text()).toBe('进行中')
    expect(wrapper.get('[data-testid="ep-current-label"]').text()).toBe('训练运行（进行中）')
    // 各阶段状态
    expect(wrapper.get('[data-testid="ep-stage-training"]').attributes('data-status')).toBe('current')
    expect(wrapper.get('[data-testid="ep-stage-metrics"]').attributes('data-status')).toBe('pending')
    // 顶部角色列（时序图）
    const diagram = wrapper.get('[data-testid="experiment-sequence-diagram"]')
    for (const key of ['user', 'coordinator', 'platform', 'executor', 'remote', 'test']) {
      expect(diagram.find(`[data-testid="seq-actor-${key}"]`).exists()).toBe(true)
    }
    // 阶段分隔行 + 事件箭头（from → to）
    expect(diagram.get('[data-testid="seq-stage-training"]').attributes('data-status')).toBe('current')
    expect(diagram.get('[data-testid="seq-event-seq-2"]').attributes('data-from')).toBe('coordinator')
    expect(diagram.get('[data-testid="seq-event-seq-2"]').attributes('data-to')).toBe('platform')
    const msgArrow = diagram.get('[data-testid="seq-arrow-seq-6"]')
    expect(msgArrow.text()).toContain('协调者 → 执行者')
    expect(msgArrow.text()).toContain('请先检查学习率')
    expect(msgArrow.find('.seq-line').classes()).not.toContain('dashed')
    // 返回结果箭头为虚线
    expect(diagram.get('[data-testid="seq-arrow-seq-12"]').find('.seq-line').classes()).toContain('dashed')
    // 角色自身动作卡片
    expect(diagram.get('[data-testid="seq-self-seq-3"]').text()).toContain('创建实验 EXP-3')
    // 实时箭头
    const liveEvent = diagram.get('[data-testid="seq-event-seq-14"]')
    expect(liveEvent.attributes('data-live')).toBe('1')
    expect(diagram.get('[data-testid="seq-arrow-seq-14"]').find('.seq-line').classes()).toContain('live')
    expect(diagram.get('[data-testid="seq-arrow-seq-14"]').text()).toContain('实时')
    // 未到达阶段显示占位
    expect(diagram.get('[data-testid="seq-placeholder-metrics"]').text()).toContain('尚未到达')
    // 运行态轮询间隔 2s
    expect(intervals).toContain(2000)
    expect(wrapper.get('[data-testid="ep-updated"]').text()).toContain('2026-12-27 10:20:00')
  })

  it('平台事件触发立即刷新，完成后实时箭头消失、当前阶段变为已完成；兜底刷新降到 15s', async () => {
    vi.mocked(api.get).mockResolvedValueOnce(dto() as any)
    const wrapper = mount(ExperimentProgressView)
    wrappers.push(wrapper)
    await flushPromises()
    expect(wrapper.get('[data-testid="ep-current-title"]').text()).toBe('训练运行')

    vi.mocked(api.get).mockResolvedValueOnce(dto({ live: false }) as any)
    window.dispatchEvent(new CustomEvent('orbit:event', { detail: { type: 'goal.updated', goal_id: 5 } }))
    await flushPromises()
    expect(api.get).toHaveBeenCalledTimes(2)
    expect(wrapper.get('[data-testid="ep-current-title"]').text()).toBe('总结沉淀')
    expect(wrapper.get('[data-testid="ep-current-status"]').text()).toBe('已完成')
    expect(wrapper.get('[data-testid="ep-current-label"]').text()).toBe('已完成 · 总结沉淀')
    expect(wrapper.get('[data-testid="ep-stage-summary"]').attributes('data-status')).toBe('done')
    // 完成后无实时箭头；出现指标评测/总结沉淀的交互箭头
    const diagram = wrapper.get('[data-testid="experiment-sequence-diagram"]')
    expect(diagram.findAll('[data-live="1"]')).toHaveLength(0)
    expect(diagram.find('[data-testid="seq-event-seq-15"]').attributes('data-to')).toBe('test')
    expect(diagram.find('[data-testid="seq-event-seq-19"]').attributes('data-to')).toBe('user')
    // 已完成：兜底刷新改为 15s
    expect(intervals[intervals.length - 1]).toBe(15000)
    // 其他目标事件不触发刷新
    window.dispatchEvent(new CustomEvent('orbit:event', { detail: { type: 'goal.updated', goal_id: 99 } }))
    await flushPromises()
    expect(api.get).toHaveBeenCalledTimes(2)
  })

  it('支持路径 /goals/:goalId/experiments/:expId/progress、手动刷新与暂停自动刷新', async () => {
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
    await wrapper.get('[data-testid="ep-back-goal"]').trigger('click')
    expect(pushMock).toHaveBeenCalledWith('/goals/5')
  })

  it('刷新失败时显示错误，下次刷新成功后清除错误', async () => {
    vi.mocked(api.get).mockRejectedValueOnce(new Error('网络中断'))
    const wrapper = mount(ExperimentProgressView)
    wrappers.push(wrapper)
    await flushPromises()
    expect(wrapper.get('[data-testid="ep-error"]').text()).toBe('网络中断')
    expect(wrapper.find('[data-testid="ep-current-stage"]').exists()).toBe(false)

    vi.mocked(api.get).mockResolvedValueOnce(dto() as any)
    await wrapper.get('[data-testid="ep-refresh"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="ep-error"]').exists()).toBe(false)
    expect(wrapper.get('[data-testid="ep-current-title"]').text()).toBe('训练运行')
  })

  it('document.hidden 为 true 时定时器不发起请求', async () => {
    vi.mocked(api.get).mockResolvedValue(dto() as any)
    Object.defineProperty(document, 'hidden', { configurable: true, get: () => true })
    const wrapper = mount(ExperimentProgressView)
    wrappers.push(wrapper)
    await flushPromises()
    expect(api.get).toHaveBeenCalledTimes(1)
    for (const fn of (window as any).__testTick || []) await fn()
    await flushPromises()
    // 隐藏状态下定时器触发但不请求
    expect(api.get).toHaveBeenCalledTimes(1)
    // 变为可见后，visibilitychange 触发补一次刷新
    Object.defineProperty(document, 'hidden', { configurable: true, get: () => false })
    document.dispatchEvent(new Event('visibilitychange'))
    await flushPromises()
    expect(api.get).toHaveBeenCalledTimes(2)
    wrapper.unmount()
  })

  it('组件卸载后清除 interval 与 orbit:event / visibilitychange 监听', async () => {
    vi.mocked(api.get).mockResolvedValue(dto() as any)
    const clearSpy = vi.spyOn(window, 'clearInterval')
    const wrapper = mount(ExperimentProgressView)
    wrappers.push(wrapper)
    await flushPromises()
    expect(api.get).toHaveBeenCalledTimes(1)
    wrapper.unmount()
    // 卸载时清除了定时器
    expect(clearSpy).toHaveBeenCalled()
    // 卸载后 orbit:event 不再触发刷新
    window.dispatchEvent(new CustomEvent('orbit:event', { detail: { type: 'goal.updated', goal_id: 5 } }))
    await flushPromises()
    expect(api.get).toHaveBeenCalledTimes(1)
    // 卸载后 visibilitychange 不再触发刷新
    Object.defineProperty(document, 'hidden', { configurable: true, get: () => false })
    document.dispatchEvent(new Event('visibilitychange'))
    await flushPromises()
    expect(api.get).toHaveBeenCalledTimes(1)
  })

  it('路由参数 expId 变化时重置数据并重新拉取', async () => {
    route.params = { goalId: '5', expId: '11' } as any
    vi.mocked(api.get).mockResolvedValue(dto() as any)
    const wrapper = mount(ExperimentProgressView)
    wrappers.push(wrapper)
    await flushPromises()
    expect(api.get).toHaveBeenCalledWith('/experiments/11/progress-diagram')
    expect(wrapper.get('[data-testid="ep-title"]').text()).toBe('EXP-3')

    // 切换到另一个实验：清空旧数据、按新 expId 拉取
    vi.mocked(api.get).mockResolvedValueOnce(dto({ experiment: { id: 22, serial: 4, goal_id: 5 } }) as any)
    route.params = { goalId: '5', expId: '22' } as any
    await flushPromises()
    expect(api.get).toHaveBeenLastCalledWith('/experiments/22/progress-diagram')
    expect(wrapper.get('[data-testid="ep-title"]').text()).toBe('EXP-4')
  })
})

describe('ExperimentProgressModal 弹窗入口', () => {
  it('打开后拉取进度详情图并展示时序图，刷新更新数据，可单独打开页面', async () => {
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
    expect(wrapper.find('[data-testid="experiment-sequence-diagram"]').exists()).toBe(true)
    expect(wrapper.get('[data-testid="seq-actor-coordinator"]').text()).toContain('协调者')
    expect(wrapper.get('[data-testid="seq-event-seq-6"]').attributes('data-from')).toBe('coordinator')
    expect(wrapper.get('[data-testid="seq-event-seq-6"]').attributes('data-to')).toBe('executor')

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

describe('ExperimentSequenceDiagram 箭头方向与角色列', () => {
  it('反向箭头（右侧角色 → 左侧角色）渲染 reverse，卡片与占位按阶段显示', async () => {
    const data: any = {
      stages: [
        { key: 'dispatch', title: '派发创建', status: 'done', status_label: '已完成', summary: 'ok', time: '' },
        { key: 'training', title: '训练运行', status: 'current', status_label: '进行中', summary: '运行中', time: '' },
        { key: 'summary', title: '总结沉淀', status: 'pending', status_label: '未到达', summary: '', time: '' },
      ],
      current_stage: { key: 'training' },
      sequence: {
        actors: ACTORS,
        count: 3,
        live_count: 0,
        events: [
          { id: 'e1', from: 'executor', to: 'coordinator', msg: '执行者向协调者回执', ts: '2026-12-27 10:01:00', kind: 'report', stage: 'dispatch', live: false },
          { id: 'e2', from: 'remote', to: 'platform', msg: '远端返回训练日志', ts: '2026-12-27 10:02:00', kind: 'reply', stage: 'training', live: false },
          { id: 'e3', from: 'platform', to: 'platform', msg: '平台轮询自身动作', ts: '2026-12-27 10:02:01', kind: 'internal', stage: 'training', live: false },
        ],
      },
    }
    const w = mount(ExperimentSequenceDiagram, { props: { data } })
    wrappers.push(w)
    expect(w.findAll('.seq-actor')).toHaveLength(6)
    const rev = w.get('[data-testid="seq-arrow-e1"]')
    expect(rev.classes()).toContain('reverse')
    expect(rev.find('.seq-line').classes()).toContain('reverse')
    expect(rev.text()).toContain('执行者 → 协调者')
    const reply = w.get('[data-testid="seq-arrow-e2"]')
    expect(reply.find('.seq-line').classes()).toContain('dashed')
    expect(w.get('[data-testid="seq-self-e3"]').text()).toContain('平台 · 自身动作')
    expect(w.get('[data-testid="seq-placeholder-summary"]').text()).toContain('尚未到达')
    expect(w.get('[data-testid="seq-stage-training"]').classes()).toContain('is-current')
  })
})

describe('ExperimentSequenceDiagram 协调者子代理角色', () => {
  it('子代理作为独立角色列展示：派生在协调者之后，含派发、返回摘要与实时箭头', async () => {
    const actors = [
      ACTORS[0],
      ACTORS[1],
      { key: 'subagent-7', label: '子代理#7', full: '协调者子 Agent #7', kind: 'subagent' },
      ACTORS[2],
      ACTORS[3],
      ACTORS[4],
      ACTORS[5],
    ]
    const data: any = {
      stages: [
        { key: 'dispatch', title: '派发创建', status: 'done', status_label: '已完成', summary: 'ok', time: '' },
        { key: 'summary', title: '总结沉淀', status: 'current', status_label: '进行中', summary: '收尾', time: '' },
      ],
      current_stage: { key: 'summary' },
      sequence: {
        actors,
        count: 4,
        live_count: 1,
        events: [
          { id: 'e1', from: 'coordinator', to: 'subagent-7', msg: 'spawn_subagent #7「调研基线」', ts: '2026-12-27 10:00:01', kind: 'request', stage: 'dispatch', live: false },
          { id: 'e2', from: 'subagent-7', to: 'subagent-7', msg: '子 Agent #7「调研基线」调研中', ts: '2026-12-27 10:00:01', kind: 'internal', stage: 'dispatch', live: false },
          { id: 'e3', from: 'subagent-7', to: 'coordinator', msg: '子 Agent #7「调研基线」返回调研摘要：准确率提升', ts: '2026-12-27 10:00:09', kind: 'reply', stage: 'summary', live: false },
          { id: 'e4', from: 'subagent-7', to: 'coordinator', msg: '子代理运行中（实时）', ts: '', kind: 'live', stage: 'summary', live: true },
        ],
      },
    }
    const w = mount(ExperimentSequenceDiagram, { props: { data } })
    wrappers.push(w)
    expect(w.findAll('.seq-actor')).toHaveLength(7)
    const head = w.get('[data-testid="seq-actor-subagent-7"]')
    expect(head.text()).toContain('子代理#7')
    expect(head.text()).toContain('🧑‍🔬')
    expect(head.classes()).toContain('actor-kind-subagent')
    const arrow = w.get('[data-testid="seq-arrow-e1"]')
    expect(arrow.text()).toContain('协调者 → 子代理#7')
    expect(arrow.text()).toContain('spawn_subagent #7')
    expect(w.get('[data-testid="seq-self-e2"]').text()).toContain('子代理#7 · 自身动作')
    expect(w.get('[data-testid="seq-self-e2"]').classes()).toContain('actor-kind-subagent')
    const back = w.get('[data-testid="seq-arrow-e3"]')
    expect(back.text()).toContain('子代理#7 → 协调者')
    expect(back.find('.seq-line').classes()).toContain('dashed')
    const live = w.get('[data-testid="seq-arrow-e4"]')
    expect(live.find('.seq-line').classes()).toContain('live')
    expect(live.text()).toContain('实时')
  })
})

describe('ExperimentSequenceDiagram 多子代理横向滚动', () => {
  it('2 个子代理时角色列增至 8 列，显示横滑提示与加宽容器', () => {
    const actors = [
      ACTORS[0],
      ACTORS[1],
      { key: 'subagent-1', label: '子代理#1', full: '协调者子 Agent #1', kind: 'subagent' },
      { key: 'subagent-2', label: '子代理#2', full: '协调者子 Agent #2', kind: 'subagent' },
      ACTORS[2],
      ACTORS[3],
      ACTORS[4],
      ACTORS[5],
    ]
    const data: any = {
      stages: [
        { key: 'dispatch', title: '派发创建', status: 'done', status_label: '已完成', summary: 'ok', time: '' },
      ],
      current_stage: { key: 'dispatch' },
      sequence: {
        actors,
        count: 2,
        live_count: 0,
        events: [
          { id: 'e1', from: 'coordinator', to: 'subagent-1', msg: 'spawn_subagent #1', ts: '2026-12-27 10:00:01', kind: 'request', stage: 'dispatch', live: false },
          { id: 'e2', from: 'subagent-2', to: 'coordinator', msg: '返回摘要', ts: '2026-12-27 10:00:09', kind: 'reply', stage: 'dispatch', live: false },
        ],
      },
    }
    const w = mount(ExperimentSequenceDiagram, { props: { data } })
    wrappers.push(w)
    expect(w.findAll('.seq-actor')).toHaveLength(8)
    expect(w.get('[data-testid="seq-scroll-hint"]').text()).toContain('共 8 个角色（含 2 个子代理）')
    expect(w.find('[data-testid="seq-scroll-left"]').exists()).toBe(true)
    expect(w.find('[data-testid="seq-scroll-right"]').exists()).toBe(true)
    expect(w.get('.seq-inner').attributes('style')).toContain('min-width: 1272px')
    const back = w.get('[data-testid="seq-arrow-e2"]')
    expect(back.text()).toContain('子代理#2 → 协调者')
    expect(back.classes()).toContain('reverse')
  })

  it('左移 / 右移按钮调用 scrollBy：右移为正值、左移为负值、behavior=smooth，幅度为 max(240, clientWidth*0.7)', async () => {
    const actors = [
      ACTORS[0],
      ACTORS[1],
      { key: 'subagent-1', label: '子代理#1', full: '协调者子 Agent #1', kind: 'subagent' },
      { key: 'subagent-2', label: '子代理#2', full: '协调者子 Agent #2', kind: 'subagent' },
      ACTORS[2],
      ACTORS[3],
      ACTORS[4],
      ACTORS[5],
    ]
    const data: any = {
      stages: [
        { key: 'dispatch', title: '派发创建', status: 'done', status_label: '已完成', summary: 'ok', time: '' },
      ],
      current_stage: { key: 'dispatch' },
      sequence: { actors, count: 2, live_count: 0, events: [] },
    }
    const w = mount(ExperimentSequenceDiagram, { props: { data } })
    wrappers.push(w)

    const scroller = w.get('.seq-scroll').element as HTMLElement
    Object.defineProperty(scroller, 'clientWidth', { configurable: true, value: 800 })
    const scrollByMock = vi.fn()
    Object.defineProperty(HTMLElement.prototype, 'scrollBy', {
      configurable: true,
      writable: true,
      value: scrollByMock,
    })
    try {
      await w.get('[data-testid="seq-scroll-right"]').trigger('click')
      expect(scrollByMock).toHaveBeenCalledTimes(1)
      expect(scrollByMock).toHaveBeenLastCalledWith({ left: 560, behavior: 'smooth' })

      await w.get('[data-testid="seq-scroll-left"]').trigger('click')
      expect(scrollByMock).toHaveBeenCalledTimes(2)
      expect(scrollByMock).toHaveBeenLastCalledWith({ left: -560, behavior: 'smooth' })

      // 容器很窄时，最小幅度兜底为 240
      Object.defineProperty(scroller, 'clientWidth', { configurable: true, value: 100 })
      await w.get('[data-testid="seq-scroll-right"]').trigger('click')
      expect(scrollByMock).toHaveBeenLastCalledWith({ left: 240, behavior: 'smooth' })
      await w.get('[data-testid="seq-scroll-left"]').trigger('click')
      expect(scrollByMock).toHaveBeenLastCalledWith({ left: -240, behavior: 'smooth' })
    } finally {
      delete (HTMLElement.prototype as any).scrollBy
    }
  })

  it('scrollBy 不存在时回退为直接修改 scrollLeft', async () => {
    const actors = [
      ACTORS[0],
      ACTORS[1],
      { key: 'subagent-1', label: '子代理#1', full: '协调者子 Agent #1', kind: 'subagent' },
      { key: 'subagent-2', label: '子代理#2', full: '协调者子 Agent #2', kind: 'subagent' },
      ACTORS[2],
      ACTORS[3],
      ACTORS[4],
      ACTORS[5],
    ]
    const data: any = {
      stages: [
        { key: 'dispatch', title: '派发创建', status: 'done', status_label: '已完成', summary: 'ok', time: '' },
      ],
      current_stage: { key: 'dispatch' },
      sequence: { actors, count: 2, live_count: 0, events: [] },
    }
    const w = mount(ExperimentSequenceDiagram, { props: { data } })
    wrappers.push(w)

    const scroller = w.get('.seq-scroll').element as HTMLElement
    Object.defineProperty(scroller, 'clientWidth', { configurable: true, value: 500 })
    const proto = HTMLElement.prototype as any
    const savedScrollBy = proto.scrollBy
    delete proto.scrollBy
    try {
      expect(typeof (scroller as any).scrollBy).toBe('undefined')
      await w.get('[data-testid="seq-scroll-right"]').trigger('click')
      expect(scroller.scrollLeft).toBe(350)
      await w.get('[data-testid="seq-scroll-left"]').trigger('click')
      expect(scroller.scrollLeft).toBe(0)
    } finally {
      if (savedScrollBy !== undefined) {
        Object.defineProperty(HTMLElement.prototype, 'scrollBy', {
          configurable: true,
          writable: true,
          value: savedScrollBy,
        })
      }
    }
  })
})

