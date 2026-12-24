import { flushPromises, mount } from '@vue/test-utils'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { defineComponent, h } from 'vue'

vi.mock('../src/api/client', () => ({
  createTrainingEnv: vi.fn(),
  updateTrainingEnv: vi.fn(),
  testTrainingEnv: vi.fn(),
}))

import { createTrainingEnv, updateTrainingEnv } from '../src/api/client'
import type { TrainingEnv } from '../src/api/types'
import EnvFormDialog from '../src/components/EnvFormDialog.vue'

const ElDialogStub = defineComponent({
  name: 'ElDialog',
  props: { modelValue: Boolean, title: String },
  emits: ['update:modelValue'],
  setup(props, { slots }) {
    return () =>
      props.modelValue
        ? h('div', { class: 'el-dialog' }, [h('h3', props.title || ''), slots.default ? slots.default() : null])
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
  manifest_timeout_seconds: 15,
  note: null,
  last_status: null,
  last_error: null,
  last_check_at: null,
  last_probe: null,
  created_at: '2026-01-01T00:00:00Z',
  updated_at: '2026-01-01T00:00:00Z',
}

function mountDialog(env: TrainingEnv | null = ENV) {
  return mount(EnvFormDialog, {
    props: { modelValue: true, env },
    global: { stubs: { 'el-dialog': ElDialogStub } },
  })
}

describe('EnvFormDialog 数据目录校验超时', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    vi.mocked(updateTrainingEnv).mockImplementation(
      async (_id, payload) => ({ ...ENV, ...payload }) as TrainingEnv,
    )
    vi.mocked(createTrainingEnv).mockResolvedValue({ ...ENV, id: 8 })
  })

  it('编辑已有环境时回填 manifest_timeout_seconds', async () => {
    const wrapper = mountDialog()
    await flushPromises()
    const input = wrapper.find('[data-testid="env-manifest-timeout-input"]')
    expect(input.exists()).toBe(true)
    expect((input.element as HTMLInputElement).value).toBe('15')
  })

  it('未设置时输入框留空', async () => {
    const wrapper = mountDialog({ ...ENV, manifest_timeout_seconds: null })
    await flushPromises()
    const input = wrapper.find('[data-testid="env-manifest-timeout-input"]')
    expect((input.element as HTMLInputElement).value).toBe('')
  })

  it('保存时提交数值', async () => {
    const wrapper = mountDialog()
    await flushPromises()
    await wrapper.find('[data-testid="env-manifest-timeout-input"]').setValue('30')
    await wrapper.find('form').trigger('submit')
    await flushPromises()

    expect(updateTrainingEnv).toHaveBeenCalledTimes(1)
    expect(vi.mocked(updateTrainingEnv).mock.calls[0][1]).toMatchObject({
      manifest_timeout_seconds: 30,
    })
  })

  it('留空提交 null', async () => {
    const wrapper = mountDialog()
    await flushPromises()
    await wrapper.find('[data-testid="env-manifest-timeout-input"]').setValue('')
    await wrapper.find('form').trigger('submit')
    await flushPromises()

    expect(updateTrainingEnv).toHaveBeenCalledTimes(1)
    const payload = vi.mocked(updateTrainingEnv).mock.calls[0][1]
    expect(payload.manifest_timeout_seconds).toBeNull()
  })

  it.each(['0', '121'])('非法值 %s 显示表单错误且不调用接口', async (bad) => {
    const wrapper = mountDialog()
    await flushPromises()
    await wrapper.find('[data-testid="env-manifest-timeout-input"]').setValue(bad)
    await wrapper.find('form').trigger('submit')
    await flushPromises()

    expect(wrapper.find('[data-testid="env-form-error"]').text()).toBe('数据目录校验超时需在 1–120 秒之间')
    expect(updateTrainingEnv).not.toHaveBeenCalled()
    expect(createTrainingEnv).not.toHaveBeenCalled()
  })
})
