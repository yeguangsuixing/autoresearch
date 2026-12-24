import { flushPromises, mount } from '@vue/test-utils'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { defineComponent, h } from 'vue'
import { createPinia, setActivePinia } from 'pinia'

vi.mock('../src/api/client', () => ({
  api: { get: vi.fn(), post: vi.fn(), put: vi.fn(), patch: vi.fn(), del: vi.fn() },
  getToken: vi.fn(() => ''),
  setToken: vi.fn(),
}))

vi.mock('element-plus/es/components/message/index', () => ({
  ElMessage: { success: vi.fn(), error: vi.fn(), warning: vi.fn() },
}))

import { api } from '../src/api/client'
import { useAuthStore } from '../src/stores/auth'
import AdminView from '../src/views/AdminView.vue'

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

const USERS = [
  { id: 1, name: '林澈', email: 'admin1@test.local', role: 'firm_admin', firm_id: 1, firm_name: '星河智能', is_active: true, is_admin: true },
  { id: 2, name: '宋宁', email: 'member1@test.local', role: 'member', firm_id: 1, firm_name: '星河智能', is_active: true, is_admin: false },
  { id: 3, name: '沈言', email: 'admin2@test.local', role: 'firm_admin', firm_id: 2, firm_name: '云川声学', is_active: true, is_admin: true },
  { id: 4, name: '平台管理员', email: 'platform@test.local', role: 'platform_admin', firm_id: null, firm_name: '平台', is_active: true, is_admin: false },
]

function setupAuth(role: 'platform_admin' | 'firm_admin') {
  setActivePinia(createPinia())
  const auth = useAuthStore()
  auth.user = role === 'platform_admin'
    ? ({ id: 4, name: '平台管理员', role: 'platform_admin', firm_id: null, is_admin: false, is_platform_admin: true } as any)
    : ({ id: 1, name: '林澈', role: 'firm_admin', firm_id: 1, is_admin: true, is_platform_admin: false } as any)
  return auth
}

async function mountView(role: 'platform_admin' | 'firm_admin') {
  setupAuth(role)
  vi.mocked(api.get).mockImplementation((url: string) => {
    if (url === '/admin/firms') return Promise.resolve({ firms: [{ id: 1, name: '星河智能' }] } as any)
    if (url === '/admin/users') return Promise.resolve({ users: USERS } as any)
    if (url === '/admin/audit') return Promise.resolve({ logs: [] } as any)
    return Promise.reject(new Error('unexpected ' + url))
  })
  const wrapper = mount(AdminView, { global: { stubs: { 'el-dialog': ElDialogStub } } })
  await flushPromises()
  return wrapper
}

beforeEach(() => {
  vi.clearAllMocks()
})

describe('账号管理：重置密码与停用启用', () => {
  it('平台管理员可重置成员密码，生成临时密码并展示', async () => {
    const wrapper = await mountView('platform_admin')
    vi.mocked(api.post).mockResolvedValue({ user_id: 2, password: 'tmp-abc-123', generated: true } as any)

    await wrapper.find('[data-testid="reset-pwd-2"]').trigger('click')
    expect(wrapper.find('.el-dialog').text()).toContain('宋宁')
    await wrapper.find('[data-testid="reset-password-confirm"]').trigger('click')
    await flushPromises()

    expect(api.post).toHaveBeenCalledWith('/admin/users/2/reset-password', {})
    expect(wrapper.find('[data-testid="reset-password-result"]').text()).toContain('tmp-abc-123')
    wrapper.unmount()
  })

  it('停用账号需要二次确认，调用 PATCH 更新状态', async () => {
    const wrapper = await mountView('platform_admin')
    vi.mocked(api.patch).mockResolvedValue({ ok: true } as any)

    await wrapper.find('[data-testid="toggle-user-2"]').trigger('click')
    expect(wrapper.find('[data-testid="toggle-user-name"]').text()).toContain('宋宁')
    await wrapper.find('[data-testid="toggle-user-confirm"]').trigger('click')
    await flushPromises()
    expect(api.patch).toHaveBeenCalledWith('/admin/users/2', { is_active: false })
    wrapper.unmount()
  })

  it('平台管理员可调整成员角色；自己的账号不显示操作', async () => {
    const wrapper = await mountView('platform_admin')
    expect(wrapper.find('[data-testid="user-role-2"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="user-role-4"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="reset-pwd-4"]').exists()).toBe(false)

    vi.mocked(api.patch).mockResolvedValue({ ok: true } as any)
    await wrapper.find('[data-testid="user-role-2"]').setValue('firm_admin')
    await flushPromises()
    expect(api.patch).toHaveBeenCalledWith('/admin/users/2', { role: 'firm_admin' })
    wrapper.unmount()
  })

  it('企业管理员只能管理本企业成员，不能调角色', async () => {
    const wrapper = await mountView('firm_admin')
    expect(wrapper.find('[data-testid="reset-pwd-2"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="reset-pwd-3"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="reset-pwd-1"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="user-role-2"]').exists()).toBe(false)
    wrapper.unmount()
  })
})
