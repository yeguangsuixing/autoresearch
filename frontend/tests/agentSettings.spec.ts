import { flushPromises, mount } from '@vue/test-utils'
import { createPinia } from 'pinia'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { defineComponent, h } from 'vue'

vi.mock('../src/api/client', () => ({
  api: { get: vi.fn(), post: vi.fn(), put: vi.fn(), patch: vi.fn(), del: vi.fn() },
}))
vi.mock('element-plus/es/components/message/index', () => ({
  ElMessage: { success: vi.fn(), error: vi.fn(), warning: vi.fn() },
}))
vi.mock('element-plus/es/components/message-box/index', () => ({
  ElMessageBox: { confirm: vi.fn() },
}))

import { api } from '../src/api/client'
import AgentSettings from '../src/components/AgentSettings.vue'

const ElDialogStub = defineComponent({
  name: 'ElDialog',
  props: { modelValue: Boolean, title: String },
  setup(props, { slots }) {
    return () =>
      props.modelValue ? h('div', { class: 'el-dialog' }, slots.default ? slots.default() : []) : null
  },
})

function state(overrides: Record<string, any> = {}) {
  return {
    configured: true,
    base_url: 'https://api.example.invalid/v1',
    model: 'orbit-demo',
    has_api_key: true,
    api_key_masked: '****1234',
    system_prompt: '规则',
    roles: [],
    templates: ['', '', '', '', ''],
    defaults: ['', '', '', '', ''],
    shared_rule: '规则',
    context_tokens: 32000,
    context_ready: true,
    usage_ready: true,
    temperature: 0.4,
    max_output_tokens: 1600,
    timeout_seconds: 180,
    sim_timeout_seconds: 120,
    max_retries: 1,
    compact_ratio: 0.75,
    compact_keep_messages: 8,
    thinking_mode: 'default',
    max_tool_rounds: 0,
    ...overrides,
  }
}

async function mountReady(config = state()) {
  vi.mocked(api.get).mockImplementation((async (url: string) => {
    if (url === '/me/agent-presets') return { presets: [] }
    return config
  }) as any)
  const wrapper = mount(AgentSettings, {
    props: { modelValue: false },
    global: { plugins: [createPinia()], stubs: { 'el-dialog': ElDialogStub } },
  })
  await wrapper.setProps({ modelValue: true })
  await flushPromises()
  return wrapper
}

beforeEach(() => {
  vi.clearAllMocks()
  vi.mocked(api.put).mockResolvedValue(state({ sim_timeout_seconds: 90 }) as any)
})

describe('AgentSettings 后台调度超时', () => {
  it('回填后端返回的 sim_timeout_seconds', async () => {
    const wrapper = await mountReady()
    const input = wrapper.find('[data-testid="opt-sim-timeout"]')
    expect(input.exists()).toBe(true)
    expect((input.element as HTMLInputElement).value).toBe('120')
    expect(input.attributes('min')).toBe('5')
    expect(input.attributes('max')).toBe('600')
  })

  it('未配置时回填平台默认 20 秒', async () => {
    const wrapper = await mountReady(state({ sim_timeout_seconds: undefined }))
    const input = wrapper.find('[data-testid="opt-sim-timeout"]')
    expect((input.element as HTMLInputElement).value).toBe('20')
  })

  it('保存时把 sim_timeout_seconds 写入 payload', async () => {
    const wrapper = await mountReady()
    await wrapper.find('[data-testid="opt-sim-timeout"]').setValue('90')
    await wrapper.find('form').trigger('submit')
    await flushPromises()
    expect(api.put).toHaveBeenCalledWith('/me/agent-config', expect.objectContaining({ sim_timeout_seconds: 90 }))
    expect(wrapper.emitted('saved')).toBeTruthy()
  })

  it('超出 5–600 时阻止保存并提示', async () => {
    const wrapper = await mountReady()
    await wrapper.find('[data-testid="opt-sim-timeout"]').setValue('700')
    await wrapper.find('form').trigger('submit')
    await flushPromises()
    expect(api.put).not.toHaveBeenCalled()
    expect(wrapper.find('[data-testid="settings-error"]').text()).toContain('后台调度超时需在 5–600 秒之间')
  })
})