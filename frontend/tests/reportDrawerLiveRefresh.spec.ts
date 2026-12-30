import { flushPromises, mount } from '@vue/test-utils'
import { defineComponent, h } from 'vue'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

vi.mock('../src/api/client', async () => (await import('./helpers/mockApiClient')).apiClientMock())

vi.mock('element-plus/es/components/message/index', async () => (await import('./helpers/elementPlusMessageMock')).elementPlusMessageMock())

vi.mock('element-plus/es/components/message-box/index', () => ({
  ElMessageBox: { confirm: vi.fn() },
}))

import { api } from '../src/api/client'
import ReportDrawer from '../src/components/ReportDrawer.vue'

/** 构造报告数据：live=true 为运行中实时分支，live=false 为终态快照分支 */
function liveReport(live: boolean, overrides: Partial<{ progress: number; stage: string; status: string; serial: number }> = {}) {
  const progress = overrides.progress ?? (live ? 42 : 100)
  const stage = overrides.stage ?? (live ? '训练中' : '已完成')
  const status = overrides.status ?? (live ? '运行中' : '成功')
  const serial = overrides.serial ?? 12
  return {
    mode: 'sim',
    experiment: { id: 5, progress, stage, kind_name: '参数调整', warm: false, mode: 'sim' },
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
      serial,
      title: '参数调整',
      status,
      live,
      unstarted: false,
      benchmark: null,
      time: '2026-01-01 10:00',
      duration: live ? '3 分钟' : '12 分钟',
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
        blocks: [{ type: 'p', text: live ? '运行中进度' : '终态报告正文' }],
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

function mountDrawer() {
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

describe('ReportDrawer live 报告自动切换终态', () => {
  beforeEach(() => {
    vi.mocked(api.get).mockReset()
    vi.mocked(api.post).mockReset()
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] })
  })

  afterEach(() => {
    vi.useRealTimers()
    vi.restoreAllMocks()
  })

  it('live=true 打开后按 5 秒间隔轮询，拿到 live=false 后停止轮询并显示终态报告，不重置滚动位置、不闪烁 loading', async () => {
    vi.mocked(api.get)
      .mockResolvedValueOnce(liveReport(true) as any)
      .mockResolvedValueOnce(liveReport(false) as any)

    const wrapper = mountDrawer()
    await flushPromises()
    expect(vi.mocked(api.get)).toHaveBeenCalledTimes(1)
    const panel = wrapper.find('.report-panel')
    // 首次加载后滚动位置归零；用户滚动到某处
    ;(panel.element as HTMLElement).scrollTop = 240
    expect(wrapper.text()).toContain('运行中')
    expect(wrapper.text()).toContain('运行中进度')

    // 未到 5 秒不刷新
    vi.advanceTimersByTime(4999)
    await flushPromises()
    expect(vi.mocked(api.get)).toHaveBeenCalledTimes(1)

    // 5 秒后静默刷新，返回终态报告
    vi.advanceTimersByTime(1)
    await flushPromises()
    expect(vi.mocked(api.get)).toHaveBeenCalledTimes(2)
    expect(wrapper.text()).toContain('终态报告正文')
    expect(wrapper.text()).not.toContain('运行中进度')
    // 不切加载态、不重置滚动位置
    expect(wrapper.text()).not.toContain('加载实验报告中')
    expect((panel.element as HTMLElement).scrollTop).toBe(240)

    // 终态后不再轮询
    vi.advanceTimersByTime(20000)
    await flushPromises()
    expect(vi.mocked(api.get)).toHaveBeenCalledTimes(2)
    wrapper.unmount()
  })

  it('非 live 报告打开后不启动轮询', async () => {
    vi.mocked(api.get).mockResolvedValueOnce(liveReport(false) as any)
    const wrapper = mountDrawer()
    await flushPromises()
    expect(vi.mocked(api.get)).toHaveBeenCalledTimes(1)

    vi.advanceTimersByTime(60000)
    await flushPromises()
    expect(vi.mocked(api.get)).toHaveBeenCalledTimes(1)
    wrapper.unmount()
  })

  it('每次轮询都返回 live=true 时持续轮询，进度内容更新但不重置滚动位置', async () => {
    vi.mocked(api.get)
      .mockResolvedValueOnce(liveReport(true, { progress: 42 }) as any)
      .mockResolvedValueOnce(liveReport(true, { progress: 60 }) as any)
      .mockResolvedValueOnce(liveReport(true, { progress: 80 }) as any)

    const wrapper = mountDrawer()
    await flushPromises()
    const panel = wrapper.find('.report-panel')
    ;(panel.element as HTMLElement).scrollTop = 180
    expect(wrapper.text()).toContain('42%')

    vi.advanceTimersByTime(5000)
    await flushPromises()
    expect(vi.mocked(api.get)).toHaveBeenCalledTimes(2)
    expect(wrapper.text()).toContain('60%')
    expect((panel.element as HTMLElement).scrollTop).toBe(180)

    vi.advanceTimersByTime(5000)
    await flushPromises()
    expect(vi.mocked(api.get)).toHaveBeenCalledTimes(3)
    expect(wrapper.text()).toContain('80%')
    expect((panel.element as HTMLElement).scrollTop).toBe(180)
    wrapper.unmount()
  })

  it('页面隐藏时跳过本次轮询，恢复可见后按周期继续', async () => {
    vi.mocked(api.get)
      .mockResolvedValueOnce(liveReport(true, { progress: 42 }) as any)
      .mockResolvedValueOnce(liveReport(false) as any)

    const wrapper = mountDrawer()
    await flushPromises()

    const hiddenSpy = vi.spyOn(document, 'hidden', 'get').mockReturnValue(true)
    vi.advanceTimersByTime(5000)
    await flushPromises()
    expect(vi.mocked(api.get)).toHaveBeenCalledTimes(1)
    hiddenSpy.mockRestore()

    vi.advanceTimersByTime(5000)
    await flushPromises()
    expect(vi.mocked(api.get)).toHaveBeenCalledTimes(2)
    expect(wrapper.text()).toContain('终态报告正文')
    wrapper.unmount()
  })

  it('关闭抽屉后停止轮询', async () => {
    vi.mocked(api.get).mockResolvedValueOnce(liveReport(true) as any)
    const wrapper = mountDrawer()
    await flushPromises()
    expect(vi.mocked(api.get)).toHaveBeenCalledTimes(1)

    await wrapper.setProps({ modelValue: false })
    await flushPromises()
    vi.advanceTimersByTime(30000)
    await flushPromises()
    expect(vi.mocked(api.get)).toHaveBeenCalledTimes(1)
    wrapper.unmount()
  })

  it('切换实验后旧轮询停止；旧请求晚到的响应不覆盖新实验报告', async () => {
    let resolveOldPoll: (v: any) => void = () => {}
    vi.mocked(api.get).mockImplementation((url: string) => {
      if (url === '/experiments/5/report') return Promise.resolve(liveReport(true, { serial: 12 }) as any)
      if (url === '/experiments/6/report') return Promise.resolve(liveReport(false, { serial: 34 }) as any)
      return Promise.resolve(null as any)
    })
    const wrapper = mountDrawer()
    await flushPromises()
    expect(wrapper.text()).toContain('EXP-12')

    // 第一次 live 轮询请求尚未返回时切换实验
    vi.mocked(api.get).mockImplementationOnce(() => new Promise((resolve) => (resolveOldPoll = resolve)))
    vi.advanceTimersByTime(5000)
    await Promise.resolve()
    expect(vi.mocked(api.get)).toHaveBeenCalledTimes(2)
    expect(vi.mocked(api.get).mock.calls[1][0]).toBe('/experiments/5/report')

    await wrapper.setProps({ experimentId: 6 })
    await flushPromises()
    expect(vi.mocked(api.get).mock.calls[2][0]).toBe('/experiments/6/report')
    expect(wrapper.text()).toContain('EXP-34')

    // 旧实验轮询响应晚到，不应覆盖新实验
    resolveOldPoll(liveReport(true, { serial: 12, progress: 99 }))
    await flushPromises()
    expect(wrapper.text()).toContain('EXP-34')
    expect(wrapper.text()).not.toContain('EXP-12')

    // 新实验为非 live：不再有轮询请求
    vi.advanceTimersByTime(15000)
    await flushPromises()
    expect(vi.mocked(api.get)).toHaveBeenCalledTimes(3)
    wrapper.unmount()
  })
})
