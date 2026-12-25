import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { defineComponent, h } from 'vue'

vi.mock('../src/api/client', () => ({
  api: { get: vi.fn(), post: vi.fn(), put: vi.fn(), patch: vi.fn(), del: vi.fn() },
  exportExperimentAgent: vi.fn(),
  exportExperimentReport: vi.fn(),
  cancelExperimentAgentMessage: vi.fn(),
  requestExperimentAgentCompact: vi.fn(),
  ApiError: class ApiError extends Error {
    status: number
    detail: any
    constructor(status: number, detail: any) {
      super(typeof detail === 'string' ? detail : JSON.stringify(detail))
      this.status = status
      this.detail = detail
    }
  },
}))

vi.mock('element-plus/es/components/message/index', () => ({
  ElMessage: { success: vi.fn(), error: vi.fn(), warning: vi.fn(), info: vi.fn() },
}))

vi.mock('element-plus/es/components/message-box/index', () => ({
  ElMessageBox: { confirm: vi.fn() },
}))

import { ElMessage } from 'element-plus/es/components/message/index'
import { ApiError, api, exportExperimentReport } from '../src/api/client'
import ReportDrawer from '../src/components/ReportDrawer.vue'

function reportData(expId = 5, serial = 12) {
  return {
    mode: 'sim',
    experiment: { id: expId, progress: 100, stage: '训练', kind_name: '参数调整', warm: false, mode: 'sim' },
    goal_id: 1,
    project_id: 2,
    project_name: '唤醒项目',
    goal_name: '提升唤醒率',
    domain: 0,
    metric_names: [],
    target: [],
    guide: '',
    header: {
      id: expId,
      serial,
      title: '参数调整',
      status: '失败',
      live: false,
      unstarted: false,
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
        blocks: [{ type: 'p', text: '调整学习率与批次大小。' }],
      },
    ],
  }
}

function exportResult(overrides: Record<string, any> = {}): any {
  return {
    filename: 'experiment-5-report.md',
    content: '# 实验研究报告\n\n- 章节 1',
    format: 'markdown',
    section_count: 4,
    ...overrides,
  }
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

function readBlob(blob: Blob): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader()
    reader.onload = () => resolve(String(reader.result ?? ''))
    reader.onerror = () => reject(reader.error)
    reader.readAsText(blob)
  })
}
let createObjectURLSpy: ReturnType<typeof vi.fn>
let revokeObjectURLSpy: ReturnType<typeof vi.fn>
let clickSpy: ReturnType<typeof vi.spyOn>
let clickedDownload: string[] = []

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

function mountDrawer(expId = 5, serial = 12) {
  vi.mocked(api.get).mockResolvedValue(reportData(expId, serial) as any)
  return mount(ReportDrawer, {
    props: { modelValue: true, experimentId: expId },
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

beforeEach(() => {
  vi.clearAllMocks()
  vi.mocked(api.get).mockReset()
  vi.mocked(exportExperimentReport).mockReset()
  clickedDownload = []
  createObjectURLSpy = vi.fn(() => 'blob:report-export-1')
  revokeObjectURLSpy = vi.fn()
  Object.defineProperty(URL, 'createObjectURL', { configurable: true, writable: true, value: createObjectURLSpy })
  Object.defineProperty(URL, 'revokeObjectURL', { configurable: true, writable: true, value: revokeObjectURLSpy })
  clickSpy = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(function (this: HTMLAnchorElement) {
    clickedDownload.push(this.download)
  })
})

afterEach(() => {
  clickSpy.mockRestore()
})

describe('ReportDrawer 导出报告', () => {
  it('报告加载后显示导出报告按钮；未加载完成前不显示', async () => {
    const pending = deferred<any>()
    vi.mocked(api.get).mockReturnValue(pending.promise)
    const wrapper = mount(ReportDrawer, {
      props: { modelValue: true, experimentId: 5 },
      global: { stubs: { teleport: true, ElDialog: ElDialogStub, ExperimentOpsDialog: OpsStub, ExperimentAgentDialog: AgentStub } },
    })
    await flushPromises()
    expect(wrapper.find('[data-testid="report-export"]').exists()).toBe(false)

    pending.resolve(reportData())
    await flushPromises()
    const btn = wrapper.find('[data-testid="report-export"]')
    expect(btn.exists()).toBe(true)
    expect(btn.text()).toBe('导出报告')
    expect(btn.attributes('disabled')).toBeUndefined()
    wrapper.unmount()
  })

  it('点击以当前实验 id 调用 exportExperimentReport，下载内容并提示成功', async () => {
    vi.mocked(exportExperimentReport).mockResolvedValue(exportResult())
    const wrapper = mountDrawer(5)
    await flushPromises()

    await wrapper.find('[data-testid="report-export"]').trigger('click')
    await flushPromises()

    expect(exportExperimentReport).toHaveBeenCalledTimes(1)
    expect(exportExperimentReport).toHaveBeenCalledWith(5)
    expect(clickedDownload).toEqual(['experiment-5-report.md'])
    const blob = createObjectURLSpy.mock.calls[0][0] as Blob
    expect(blob.type).toBe('text/markdown;charset=utf-8')
    expect(await readBlob(blob)).toBe('# 实验研究报告\n\n- 章节 1')
    expect(revokeObjectURLSpy).toHaveBeenCalledWith('blob:report-export-1')
    expect(ElMessage.success).toHaveBeenCalledWith('已导出报告')
    expect(wrapper.find('[data-testid="report-export-error"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="report-export"]').attributes('disabled')).toBeUndefined()
    expect(wrapper.text()).toContain('调整学习率与批次大小。')
    wrapper.unmount()
  })

  it('后端未返回文件名时使用 experiment-report.md', async () => {
    vi.mocked(exportExperimentReport).mockResolvedValue(exportResult({ filename: '' }))
    const wrapper = mountDrawer(5)
    await flushPromises()
    await wrapper.find('[data-testid="report-export"]').trigger('click')
    await flushPromises()
    expect(clickedDownload).toEqual(['experiment-report.md'])
    wrapper.unmount()
  })

  it('导出中禁用按钮并显示「导出中…」，重复点击不重复请求', async () => {
    const pending = deferred<any>()
    vi.mocked(exportExperimentReport).mockReturnValue(pending.promise)
    const wrapper = mountDrawer(5)
    await flushPromises()

    const getBtn = () => wrapper.find('[data-testid="report-export"]')
    await getBtn().trigger('click')
    await flushPromises()
    expect(exportExperimentReport).toHaveBeenCalledTimes(1)
    expect(getBtn().attributes('disabled')).toBeDefined()
    expect(getBtn().text()).toBe('导出中…')

    await getBtn().trigger('click')
    await flushPromises()
    expect(exportExperimentReport).toHaveBeenCalledTimes(1)

    pending.resolve(exportResult())
    await flushPromises()
    expect(getBtn().attributes('disabled')).toBeUndefined()
    expect(getBtn().text()).toBe('导出报告')
    expect(clickedDownload).toEqual(['experiment-5-report.md'])
    wrapper.unmount()
  })
  it('接口失败显示 report-export-error，不下载不提示成功，按钮恢复可用', async () => {
    vi.mocked(exportExperimentReport).mockRejectedValueOnce(new ApiError(403, '仅实验所属目标创建者可导出报告'))
    const wrapper = mountDrawer(5)
    await flushPromises()

    await wrapper.find('[data-testid="report-export"]').trigger('click')
    await flushPromises()

    const err = wrapper.find('[data-testid="report-export-error"]')
    expect(err.exists()).toBe(true)
    expect(err.attributes('role')).toBe('alert')
    expect(err.text()).toContain('仅实验所属目标创建者可导出报告')
    expect(clickedDownload).toEqual([])
    expect(ElMessage.success).not.toHaveBeenCalled()
    const btn = wrapper.find('[data-testid="report-export"]')
    expect(btn.attributes('disabled')).toBeUndefined()
    expect(btn.text()).toBe('导出报告')
    expect(wrapper.text()).toContain('调整学习率与批次大小。')

    vi.mocked(exportExperimentReport).mockRejectedValueOnce(new Error('网络错误'))
    await wrapper.find('[data-testid="report-export"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="report-export-error"]').text()).toContain('网络错误')
    expect(wrapper.find('[data-testid="report-export"]').attributes('disabled')).toBeUndefined()
    wrapper.unmount()
  })

  it('返回内容为空或缺失时显示「导出结果为空」且不下载', async () => {
    vi.mocked(exportExperimentReport).mockResolvedValueOnce(exportResult({ content: '' }))
    const wrapper = mountDrawer(5)
    await flushPromises()

    await wrapper.find('[data-testid="report-export"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="report-export-error"]').text()).toBe('导出结果为空')
    expect(clickedDownload).toEqual([])
    expect(ElMessage.success).not.toHaveBeenCalled()
    expect(wrapper.find('[data-testid="report-export"]').attributes('disabled')).toBeUndefined()

    vi.mocked(exportExperimentReport).mockResolvedValueOnce({ filename: 'x.md', content: undefined } as any)
    await wrapper.find('[data-testid="report-export"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="report-export-error"]').text()).toBe('导出结果为空')
    expect(clickedDownload).toEqual([])
    wrapper.unmount()
  })

  it('失败后再次导出成功会清除错误条', async () => {
    vi.mocked(exportExperimentReport).mockRejectedValueOnce(new ApiError(500, '服务器错误'))
    const wrapper = mountDrawer(5)
    await flushPromises()

    await wrapper.find('[data-testid="report-export"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="report-export-error"]').text()).toContain('服务器错误')

    vi.mocked(exportExperimentReport).mockResolvedValueOnce(exportResult())
    await wrapper.find('[data-testid="report-export"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="report-export-error"]').exists()).toBe(false)
    expect(clickedDownload).toEqual(['experiment-5-report.md'])
    wrapper.unmount()
  })

  it('导出请求返回前关闭抽屉时忽略旧结果，不下载', async () => {
    const pending = deferred<any>()
    vi.mocked(exportExperimentReport).mockReturnValue(pending.promise)
    const wrapper = mountDrawer(5)
    await flushPromises()

    await wrapper.find('[data-testid="report-export"]').trigger('click')
    await flushPromises()
    expect(exportExperimentReport).toHaveBeenCalledWith(5)

    await wrapper.find('[data-testid="report-close"]').trigger('click')
    await wrapper.setProps({ modelValue: false })
    await flushPromises()

    pending.resolve(exportResult())
    await flushPromises()
    expect(clickedDownload).toEqual([])
    expect(ElMessage.success).not.toHaveBeenCalled()
    expect(wrapper.find('[data-testid="report-export-error"]').exists()).toBe(false)
    wrapper.unmount()
  })
  it('导出请求返回前切换实验时忽略旧结果，不下载且不报错', async () => {
    const pending = deferred<any>()
    vi.mocked(exportExperimentReport).mockReturnValue(pending.promise)
    const wrapper = mountDrawer(5)
    await flushPromises()

    await wrapper.find('[data-testid="report-export"]').trigger('click')
    await flushPromises()
    expect(exportExperimentReport).toHaveBeenCalledWith(5)

    vi.mocked(api.get).mockResolvedValue(reportData(6, 13) as any)
    await wrapper.setProps({ experimentId: 6 })
    await flushPromises()

    pending.resolve(exportResult())
    await flushPromises()
    expect(clickedDownload).toEqual([])
    expect(ElMessage.success).not.toHaveBeenCalled()
    expect(wrapper.find('[data-testid="report-export-error"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="report-export"]').attributes('disabled')).toBeUndefined()

    vi.mocked(exportExperimentReport).mockResolvedValueOnce(exportResult({ filename: 'experiment-6-report.md' }))
    await wrapper.find('[data-testid="report-export"]').trigger('click')
    await flushPromises()
    expect(exportExperimentReport).toHaveBeenLastCalledWith(6)
    expect(clickedDownload).toEqual(['experiment-6-report.md'])
    wrapper.unmount()
  })

  it('重新加载报告时清空导出错误', async () => {
    vi.mocked(exportExperimentReport).mockRejectedValueOnce(new ApiError(500, '服务器错误'))
    const wrapper = mountDrawer(5)
    await flushPromises()
    await wrapper.find('[data-testid="report-export"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="report-export-error"]').exists()).toBe(true)

    vi.mocked(api.get).mockResolvedValue(reportData(6, 13) as any)
    await wrapper.setProps({ experimentId: 6 })
    await flushPromises()
    expect(wrapper.find('[data-testid="report-export-error"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="report-export"]').attributes('disabled')).toBeUndefined()
    wrapper.unmount()
  })
})