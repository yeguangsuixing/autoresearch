import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { defineComponent, h } from 'vue'

vi.mock('../src/api/client', async () => (await import('./helpers/mockApiClient')).apiClientMock())

import { api } from '../src/api/client'
import ExperimentOpsDialog from '../src/components/ExperimentOpsDialog.vue'

import { ElDialogStub } from './helpers/elDialogStub'

const OPS = {
  experiment: { serial: 811, state: '已完成', progress: 100, device: 'CPU', slot: 1 },
  current_stage: '实验创建',
  derived_from: 'sim',
  stages: [
    {
      key: 'created',
      label: '实验创建',
      status: 'done',
      at: '2026-12-23T17:20:26',
      end_at: '2026-12-23 17:21:07',
      duration_ms: 41000,
      note: '',
    },
  ],
  resources: {
    workspace_bytes: 1024,
    workspace_files: 3,
    workspace_truncated: false,
    checkpoints_bytes: 0,
    checkpoint_count: 0,
    log_bytes: 2048,
    remote_log_bytes: 0,
    disk_free_bytes: 0,
  },
  tools: [
    { name: 'run_bash', purpose: '跑测试', started_at: '2026-12-23T17:20:30', duration_ms: 1200, ok: true },
  ],
  agent: {
    model: 'gpt-test',
    status: 'done',
    events: 4,
    started_at: '2026-12-23 17:20:26',
    finished_at: '2026-12-23T17:21:00',
    context: {},
    summary: '',
    error: '',
  },
}

const wrappers: any[] = []

afterEach(() => {
  wrappers.splice(0).forEach((w) => w.unmount())
})

describe('ExperimentOpsDialog 时间展示', () => {
  it('阶段、工具与 Agent 会话的时间都带日期（T 分隔归一化为空格）', async () => {
    vi.mocked(api.get).mockResolvedValue(OPS as any)
    const wrapper = mount(ExperimentOpsDialog, {
      props: { modelValue: false, experimentId: 2607, serial: 811 },
      global: { stubs: { 'el-dialog': ElDialogStub } },
    })
    wrappers.push(wrapper)
    // 组件在 modelValue 变化时才拉取数据
    await wrapper.setProps({ modelValue: true })
    await flushPromises()

    const text = wrapper.text()
    expect(text).toContain('2026-12-23 17:20:26')
    expect(text).toContain('2026-12-23 17:21:07')
    expect(text).toContain('2026-12-23 17:20:30')
    expect(text).toContain('2026-12-23 17:21:00')
    expect(text).not.toContain('T17:20')
  })
})

describe('ExperimentOpsDialog overlay 占用口径', () => {
  it('overlay 模式只展示可写层占用，并说明 du merged 会包含只读参考工程', async () => {
    vi.mocked(api.get).mockResolvedValue({
      ...OPS,
      workspace: {
        mode: 'overlay',
        requested: 'overlay',
        source: '/data/ref-project',
        copied: 0,
        bytes: 0,
        base_commit: '',
        path: '/data/orbit/p1/g2/exp-000811/merged',
        recorded: true,
      },
      resources: {
        ...OPS.resources,
        workspace_bytes: 3 * 1024 * 1024,
        workspace_scope: 'upper',
        workspace_mode: 'overlay',
      },
    } as any)
    const wrapper = mount(ExperimentOpsDialog, {
      props: { modelValue: false, experimentId: 2607, serial: 811 },
      global: { stubs: { 'el-dialog': ElDialogStub } },
    })
    wrappers.push(wrapper)
    await wrapper.setProps({ modelValue: true })
    await flushPromises()

    const note = wrapper.find('[data-testid="exp-ops-workspace-usage-note"]')
    expect(note.exists()).toBe(true)
    expect(note.text()).toContain('只读参考工程')
    expect(note.text()).toContain('upper/work')
    const resources = wrapper.find('[data-testid="exp-ops-resources"]')
    expect(resources.text()).toContain('仅可写层 upper/work')
    expect(wrapper.text()).toContain('仅 upper/work（不含只读下层参考工程）')
  })
})

describe('ExperimentOpsDialog 停止原因', () => {
  it('Agent 会话有错误时显示停止原因', async () => {
    vi.mocked(api.get).mockResolvedValue({
      ...OPS,
      agent: { ...OPS.agent, error: '服务重启，本次 Agent 执行已中断' },
    } as any)
    const wrapper = mount(ExperimentOpsDialog, {
      props: { modelValue: false, experimentId: 2607, serial: 811 },
      global: { stubs: { 'el-dialog': ElDialogStub } },
    })
    wrappers.push(wrapper)
    await wrapper.setProps({ modelValue: true })
    await flushPromises()
    const box = wrapper.find('[data-testid="exp-ops-agent-error"]')
    expect(box.exists()).toBe(true)
    expect(box.text()).toContain('停止原因')
    expect(box.text()).toContain('服务重启')
  })
})

describe('ExperimentOpsDialog 工作目录模式', () => {
  it('展示实际模式、配置模式、路径与复制统计', async () => {
    vi.mocked(api.get).mockResolvedValue({
      ...OPS,
      workspace: {
        mode: 'copy',
        requested: 'auto',
        source: '/data/ref-project',
        copied: 12,
        bytes: 2048,
        base_commit: '',
        path: '/data/orbit/p1/g2/exp-000811',
        recorded: true,
      },
    } as any)
    const wrapper = mount(ExperimentOpsDialog, {
      props: { modelValue: false, experimentId: 2607, serial: 811 },
      global: { stubs: { 'el-dialog': ElDialogStub } },
    })
    wrappers.push(wrapper)
    await wrapper.setProps({ modelValue: true })
    await flushPromises()
    const box = wrapper.find('[data-testid="exp-ops-workspace"]')
    expect(box.exists()).toBe(true)
    expect(box.text()).toContain('copy（复制）')
    expect(box.text()).toContain('auto')
    expect(box.text()).toContain('/data/orbit/p1/g2/exp-000811')
    expect(box.text()).toContain('12 个文件')
    expect(box.text()).toContain('2.00 KB')
  })

  it('旧实验未记录模式时显示未记录', async () => {
    vi.mocked(api.get).mockResolvedValue(OPS as any)
    const wrapper = mount(ExperimentOpsDialog, {
      props: { modelValue: false, experimentId: 2607, serial: 811 },
      global: { stubs: { 'el-dialog': ElDialogStub } },
    })
    wrappers.push(wrapper)
    await wrapper.setProps({ modelValue: true })
    await flushPromises()
    const box = wrapper.find('[data-testid="exp-ops-workspace"]')
    expect(box.exists()).toBe(true)
    expect(box.text()).toContain('未记录')
    expect(box.text()).toContain('该实验创建较早')
  })
})


describe('ExperimentOpsDialog step checkpoint', () => {
  it('checkpoint 展示 step 进度且表头为通用进度', async () => {
    vi.mocked(api.get).mockResolvedValue({
      ...OPS,
      experiment: {
        ...OPS.experiment,
        progress_unit: 'step',
        progress_label: 'step 500/5000（10%）',
      },
      checkpoints: [
        {
          path: '/r/exp-1/step-000500.pt', name: 'step-000500.pt', size_mb: 1,
          epoch: null, step: 500, loss: 0.5, role: 'other',
          metrics: { '准确率 %': 92.0 }, protected: true, evaluated_at: null,
        },
      ],
    } as any)
    const wrapper = mount(ExperimentOpsDialog, {
      props: { modelValue: false, experimentId: 2607, serial: 811 },
      global: { stubs: { 'el-dialog': ElDialogStub } },
    })
    wrappers.push(wrapper)
    await wrapper.setProps({ modelValue: true })
    await flushPromises()
    const box = wrapper.find('[data-testid="exp-ops-checkpoints"]')
    expect(box.exists()).toBe(true)
    expect(box.text()).toContain('进度')
    expect(box.text()).toContain('step-000500.pt')
    expect(box.text()).toContain('step 500')
    expect(wrapper.text()).toContain('step 500/5000（10%）')
  })
})

describe('ExperimentOpsDialog Esc 关闭', () => {
  it('el-dialog 收到 Escape 后触发 update:modelValue(false)', async () => {
    vi.mocked(api.get).mockResolvedValue(OPS as any)
    const wrapper = mount(ExperimentOpsDialog, {
      props: { modelValue: false, experimentId: 2607, serial: 811 },
      global: { stubs: { 'el-dialog': ElDialogStub } },
    })
    wrappers.push(wrapper)
    await wrapper.setProps({ modelValue: true })
    await flushPromises()
    const dialog = wrapper.find('.el-dialog')
    expect(dialog.exists()).toBe(true)
    await dialog.trigger('keydown', { key: 'Escape' })
    await flushPromises()
    expect(wrapper.emitted('update:modelValue')?.[0]).toEqual([false])
  })
})
