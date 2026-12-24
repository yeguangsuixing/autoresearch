import { flushPromises, mount } from '@vue/test-utils'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { defineComponent, h } from 'vue'
import EnvironmentsView from '../src/views/EnvironmentsView.vue'
import type { TrainingEnv, TrainingEnvOverlay } from '../src/api/types'

vi.mock('../src/api/client', () => ({
  listTrainingEnvs: vi.fn(),
  createTrainingEnv: vi.fn(),
  updateTrainingEnv: vi.fn(),
  deleteTrainingEnv: vi.fn(),
  testTrainingEnv: vi.fn(),
  checkEnvOverlay: vi.fn(),
  installEnvOverlay: vi.fn(),
}))

vi.mock('element-plus/es/components/message/index', () => ({
  ElMessage: { success: vi.fn(), error: vi.fn() },
}))

import { checkEnvOverlay, installEnvOverlay, listTrainingEnvs } from '../src/api/client'
import { ElMessage } from 'element-plus/es/components/message/index'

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

function overlay(status: TrainingEnvOverlay['status'], detail = ''): TrainingEnvOverlay {
  return {
    status,
    detail,
    fuse_installed: status === 'ready',
    fuse_path: status === 'ready' ? '/usr/bin/fuse-overlayfs' : '',
    fusermount3: status === 'ready',
    is_root: false,
    sudo: true,
    sudo_nopass: status === 'missing',
    package_manager: 'apt-get',
    mount_ok: status === 'ready',
    fallback_mount: '',
    checked_at: '2026-01-01 00:00:00',
  }
}

function env(overrides: Partial<TrainingEnv> = {}): TrainingEnv {
  return {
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
    workspace_mode: 'auto',
    note: null,
    last_status: null,
    last_error: null,
    last_check_at: null,
    last_probe: null,
    overlay: overlay('unknown'),
    created_at: '2026-01-01T00:00:00Z',
    updated_at: '2026-01-01T00:00:00Z',
    ...overrides,
  }
}

function mountView() {
  return mount(EnvironmentsView, { global: { stubs: { 'el-dialog': ElDialogStub } } })
}

describe('环境卡片 overlay 依赖', () => {
  beforeEach(() => {
    vi.clearAllMocks()
  })

  it('ready 时点击只重新检测并刷新状态', async () => {
    vi.mocked(listTrainingEnvs).mockResolvedValue({ items: [env({ overlay: overlay('ready', '已就绪') })] })
    vi.mocked(checkEnvOverlay).mockResolvedValue({ ok: true, overlay: overlay('ready', '重新检测通过') })

    const wrapper = mountView()
    await flushPromises()

    const card = wrapper.find('[data-testid="env-card"]')
    expect(card.find('[data-testid="env-overlay-status"]').text()).toBe('已就绪')
    const btn = card.find('[data-testid="env-overlay-install"]')
    expect(btn.text()).toBe('重新检测')

    await btn.trigger('click')
    await flushPromises()

    expect(checkEnvOverlay).toHaveBeenCalledWith(7)
    expect(installEnvOverlay).not.toHaveBeenCalled()
    expect(wrapper.find('[data-testid="env-overlay-detail"]').text()).toContain('重新检测通过')
    wrapper.unmount()
  })

  it('需要 sudo 时弹窗输入密码，need_sudo_password 时保持打开', async () => {
    vi.mocked(listTrainingEnvs).mockResolvedValue({ items: [env({ overlay: overlay('need_sudo', '需要 sudo 密码') })] })
    vi.mocked(installEnvOverlay).mockResolvedValue({
      ok: false,
      installed: false,
      need_sudo_password: true,
      message: '安装 fuse-overlayfs 需要 sudo 密码',
      overlay: overlay('need_sudo'),
    })

    const wrapper = mountView()
    await flushPromises()

    await wrapper.find('[data-testid="env-overlay-install"]').trigger('click')
    const dialog = wrapper.find('.el-dialog')
    expect(dialog.exists()).toBe(true)
    expect(dialog.find('[data-testid="env-overlay-sudo-password"]').attributes('type')).toBe('password')

    await dialog.find('[data-testid="env-overlay-sudo-password"]').setValue('pw-123')
    await dialog.find('[data-testid="env-overlay-install-confirm"]').trigger('click')
    await flushPromises()

    expect(installEnvOverlay).toHaveBeenCalledWith(7, 'pw-123')
    expect(wrapper.find('.el-dialog').exists()).toBe(true)
    expect(wrapper.find('[data-testid="env-overlay-sudo-required"]').text()).toContain('需要 sudo 密码')
    wrapper.unmount()
  })

  it('安装成功后提示、关闭弹窗并刷新列表', async () => {
    vi.mocked(listTrainingEnvs).mockResolvedValue({ items: [env({ overlay: overlay('missing', '未安装') })] })
    vi.mocked(installEnvOverlay).mockResolvedValue({
      ok: true,
      installed: true,
      need_sudo_password: false,
      message: 'fuse-overlayfs 安装完成',
      overlay: overlay('ready', '已就绪'),
    })

    const wrapper = mountView()
    await flushPromises()
    expect(vi.mocked(listTrainingEnvs)).toHaveBeenCalledTimes(1)

    await wrapper.find('[data-testid="env-overlay-install"]').trigger('click')
    await wrapper.find('[data-testid="env-overlay-install-confirm"]').trigger('click')
    await flushPromises()

    expect(ElMessage.success).toHaveBeenCalledWith('fuse-overlayfs 安装完成')
    expect(wrapper.find('.el-dialog').exists()).toBe(false)
    expect(vi.mocked(listTrainingEnvs)).toHaveBeenCalledTimes(2)
    wrapper.unmount()
  })

  it('copy 模式提示可安装后切换 overlay', async () => {
    vi.mocked(listTrainingEnvs).mockResolvedValue({
      items: [env({ workspace_mode: 'copy', overlay: overlay('unknown') })],
    })

    const wrapper = mountView()
    await flushPromises()

    expect(wrapper.find('[data-testid="env-overlay"]').text()).toContain('当前为 copy，可安装后切换 overlay')
    expect(wrapper.find('[data-testid="env-overlay-status"]').text()).toBe('未检测')
    wrapper.unmount()
  })
})
