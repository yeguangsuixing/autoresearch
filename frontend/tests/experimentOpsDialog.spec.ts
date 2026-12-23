import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { defineComponent, h } from 'vue'

vi.mock('../src/api/client', () => ({
  api: { get: vi.fn(), post: vi.fn(), put: vi.fn(), patch: vi.fn(), del: vi.fn() },
}))

import { api } from '../src/api/client'
import ExperimentOpsDialog from '../src/components/ExperimentOpsDialog.vue'

const ElDialogStub = defineComponent({
  name: 'ElDialog',
  props: { modelValue: Boolean, title: String },
  emits: ['update:modelValue'],
  setup(props, { slots }) {
    return () =>
      props.modelValue ? h('div', { class: 'el-dialog' }, [slots.default ? slots.default() : null]) : null
  },
})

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
