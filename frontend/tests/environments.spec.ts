import { flushPromises, mount } from '@vue/test-utils'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { defineComponent, h } from 'vue'
import EnvironmentsView from '../src/views/EnvironmentsView.vue'
import type { TrainingEnv } from '../src/api/types'

vi.mock('../src/api/client', () => ({
  listTrainingEnvs: vi.fn(),
  createTrainingEnv: vi.fn(),
  updateTrainingEnv: vi.fn(),
  deleteTrainingEnv: vi.fn(),
  testTrainingEnv: vi.fn(),
}))

vi.mock('element-plus/es/components/message/index', () => ({
  ElMessage: { success: vi.fn(), error: vi.fn() },
}))

import {
  createTrainingEnv,
  deleteTrainingEnv,
  listTrainingEnvs,
  testTrainingEnv,
  updateTrainingEnv,
} from '../src/api/client'

const ElDialogStub = defineComponent({
  name: 'ElDialog',
  props: { modelValue: Boolean, title: String },
  emits: ['update:modelValue'],
  setup(props, { slots }) {
    return () =>
      props.modelValue
        ? h('div', { class: 'el-dialog' }, [
            h('h3', props.title || ''),
            slots.default ? slots.default() : null,
          ])
        : null
  },
})

const ENV: TrainingEnv = {
  id: 7,
  name: 'A100 训练机',
  host: '10.0.0.5',
  port: 22,
  username: 'trainer',
  auth_type: 'password',
  has_password: true,
  has_private_key: false,
  host_key_fp: null,
  remote_root: '/data/orbit',
  reference_dir: '/data/ref',
  activate_cmd: null,
  max_parallel: 1,
  note: null,
  last_status: null,
  last_error: null,
  last_check_at: null,
  last_probe: null,
  created_at: '2026-01-01T00:00:00Z',
  updated_at: '2026-01-01T00:00:00Z',
}

function mountView() {
  return mount(EnvironmentsView, {
    global: { stubs: { 'el-dialog': ElDialogStub } },
  })
}

describe('EnvironmentsView 测试连接入口', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    vi.mocked(listTrainingEnvs).mockResolvedValue({ items: [ENV] })
    vi.mocked(updateTrainingEnv).mockImplementation(async (_id, payload) => ({
      ...ENV,
      ...payload,
      port: Number(payload.port ?? ENV.port),
      activate_cmd: payload.activate_cmd ?? null,
      max_parallel: payload.max_parallel ?? null,
      note: payload.note ?? null,
    }) as TrainingEnv)
    vi.mocked(testTrainingEnv).mockResolvedValue({
      ok: false,
      message: 'SSH 连接被拒绝',
      env: { ...ENV, last_status: 'error', last_error: 'SSH 连接被拒绝' },
    })
  })

  it('环境卡片不再显示测试连接按钮，编辑弹窗内提供测试连接', async () => {
    const wrapper = mountView()
    await flushPromises()

    const card = wrapper.find('[data-testid="env-card"]')
    expect(card.exists()).toBe(true)
    expect(card.find('[data-testid="env-test-btn"]').exists()).toBe(false)
    expect(card.find('[data-testid="env-edit-btn"]').exists()).toBe(true)
    expect(card.find('[data-testid="env-delete-btn"]').exists()).toBe(true)

    await wrapper.find('[data-testid="env-edit-btn"]').trigger('click')
    const dialog = wrapper.find('.el-dialog')
    expect(dialog.exists()).toBe(true)
    const testBtn = dialog.find('[data-testid="env-test-btn"]')
    expect(testBtn.exists()).toBe(true)
    expect(testBtn.attributes('disabled')).toBeUndefined()
  })

  it('新建保存成功后关闭弹窗、提示已创建并刷新列表', async () => {
    vi.mocked(createTrainingEnv).mockResolvedValue({ ...ENV, id: 8, name: '新机器' })
    const wrapper = mountView()
    await flushPromises()

    await wrapper.find('[data-testid="env-new-btn"]').trigger('click')
    await wrapper.find('[data-testid="env-name-input"]').setValue('新机器')
    await wrapper.find('[data-testid="env-host-input"]').setValue('10.0.0.8')
    await wrapper.find('[data-testid="env-username-input"]').setValue('trainer')
    await wrapper.find('[data-testid="env-password-input"]').setValue('secret')
    await wrapper.find('[data-testid="env-reference-dir-input"]').setValue('/data/ref')
    await wrapper.find('form').trigger('submit')
    await flushPromises()

    expect(createTrainingEnv).toHaveBeenCalledTimes(1)
    expect(vi.mocked(createTrainingEnv).mock.calls[0][0]).toMatchObject({
      name: '新机器',
      host: '10.0.0.8',
      username: 'trainer',
      password: 'secret',
      remote_root: '/tmp/orbit',
      reference_dir: '/data/ref',
    })
    expect(listTrainingEnvs).toHaveBeenCalledTimes(2)
    expect(wrapper.find('[data-testid="env-name-input"]').exists()).toBe(false)
    wrapper.unmount()
  })

  it('新建失败时展示错误并保持弹窗打开', async () => {
    vi.mocked(createTrainingEnv).mockRejectedValue(new Error('创建失败'))
    const wrapper = mountView()
    await flushPromises()

    await wrapper.find('[data-testid="env-new-btn"]').trigger('click')
    await wrapper.find('[data-testid="env-name-input"]').setValue('新机器')
    await wrapper.find('[data-testid="env-host-input"]').setValue('10.0.0.8')
    await wrapper.find('[data-testid="env-username-input"]').setValue('trainer')
    await wrapper.find('[data-testid="env-password-input"]').setValue('secret')
    await wrapper.find('[data-testid="env-reference-dir-input"]').setValue('/data/ref')
    await wrapper.find('form').trigger('submit')
    await flushPromises()

    expect(wrapper.find('[data-testid="env-form-error"]').text()).toContain('创建失败')
    expect(wrapper.find('[data-testid="env-name-input"]').exists()).toBe(true)
    wrapper.unmount()
  })

  it('新建未保存时禁用测试连接并提示保存后可测试连接', async () => {
    const wrapper = mountView()
    await flushPromises()

    await wrapper.find('[data-testid="env-new-btn"]').trigger('click')
    const dialog = wrapper.find('.el-dialog')
    expect(dialog.exists()).toBe(true)
    const testBtn = dialog.find('[data-testid="env-test-btn"]')
    expect(testBtn.exists()).toBe(true)
    expect(testBtn.attributes('disabled')).toBeDefined()
    expect(dialog.find('[data-testid="env-test-hint"]').text()).toContain('保存后可测试连接')

    await wrapper.find('[data-testid="env-cancel-btn"]').trigger('click')
    expect(createTrainingEnv).not.toHaveBeenCalled()
  })

  it('编辑弹窗点击测试连接先保存当前表单配置再探测，并显示结果', async () => {
    const wrapper = mountView()
    await flushPromises()

    await wrapper.find('[data-testid="env-edit-btn"]').trigger('click')
    await wrapper.find('[data-testid="env-name-input"]').setValue('改名机器')
    await wrapper.find('[data-testid="env-test-btn"]').trigger('click')
    await flushPromises()

    expect(updateTrainingEnv).toHaveBeenCalledTimes(1)
    const [savedId, savedPayload] = vi.mocked(updateTrainingEnv).mock.calls[0]
    expect(savedId).toBe(ENV.id)
    expect(savedPayload.name).toBe('改名机器')
    expect(testTrainingEnv).toHaveBeenCalledWith(ENV.id)
    expect(vi.mocked(updateTrainingEnv).mock.invocationCallOrder[0]).toBeLessThan(
      vi.mocked(testTrainingEnv).mock.invocationCallOrder[0],
    )

    // 编辑弹窗保持打开，结果在结果弹窗中可见
    expect(wrapper.find('[data-testid="env-name-input"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="env-test-result-status"]').text()).toContain('连接失败')
    expect(wrapper.find('[data-testid="env-test-result-message"]').text()).toContain('SSH 连接被拒绝')
    expect(deleteTrainingEnv).not.toHaveBeenCalled()
  })
})
