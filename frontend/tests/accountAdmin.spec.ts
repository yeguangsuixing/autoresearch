import { flushPromises, mount } from '@vue/test-utils'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { defineComponent, h } from 'vue'
import { createPinia, setActivePinia } from 'pinia'

vi.mock('../src/api/client', async () => (await import('./helpers/mockApiClient')).apiClientMock())

vi.mock('element-plus/es/components/message/index', async () => (await import('./helpers/elementPlusMessageMock')).elementPlusMessageMock())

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

  it('平台管理员可调整成员角色：表格只读展示角色，点击「改角色」在弹窗内选择并保存；自己的账号不显示操作', async () => {
    const wrapper = await mountView('platform_admin')
    // 表格里只读展示角色，不直接放下拉框
    expect(wrapper.find('[data-testid="user-role-text-2"]').text()).toBe('成员')
    expect(wrapper.find('[data-testid="user-role-2"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="user-role-edit-2"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="user-role-edit-4"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="reset-pwd-4"]').exists()).toBe(false)

    await wrapper.find('[data-testid="user-role-edit-2"]').trigger('click')
    await flushPromises()
    const dialog = wrapper.find('[data-testid="role-edit-dialog"]')
    expect(dialog.exists()).toBe(true)
    vi.mocked(api.patch).mockResolvedValue({ ok: true } as any)
    await dialog.find('[data-testid="role-edit-select"]').setValue('firm_admin')
    await dialog.find('[data-testid="role-edit-save"]').trigger('click')
    await flushPromises()
    expect(api.patch).toHaveBeenCalledWith('/admin/users/2', { role: 'firm_admin' })
    expect(wrapper.find('[data-testid="role-edit-dialog"]').exists()).toBe(false)
    wrapper.unmount()
  })

  it('角色修改失败时弹窗内展示错误且不关闭', async () => {
    const wrapper = await mountView('platform_admin')
    vi.mocked(api.patch).mockRejectedValue(new Error('权限不足'))
    await wrapper.find('[data-testid="user-role-edit-2"]').trigger('click')
    await flushPromises()
    const dialog = wrapper.find('[data-testid="role-edit-dialog"]')
    await dialog.find('[data-testid="role-edit-select"]').setValue('firm_admin')
    await dialog.find('[data-testid="role-edit-save"]').trigger('click')
    await flushPromises()
    expect(dialog.find('[data-testid="role-edit-error"]').text()).toContain('权限不足')
    expect(wrapper.find('[data-testid="role-edit-dialog"]').exists()).toBe(true)
    wrapper.unmount()
  })

  it('企业管理员只能管理本企业成员，不能调角色', async () => {
    const wrapper = await mountView('firm_admin')
    expect(wrapper.find('[data-testid="reset-pwd-2"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="reset-pwd-3"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="reset-pwd-1"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="user-role-edit-2"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="user-role-2"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="user-role-text-2"]').text()).toBe('成员')
    wrapper.unmount()
  })

  it('新建企业与新建用户表单位于弹窗内：页面显示打开按钮，弹窗内填写并提交', async () => {
    const wrapper = await mountView('platform_admin')
    // 页面不再内联渲染表单
    expect(wrapper.find('[data-testid="firm-name"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="user-name"]').exists()).toBe(false)

    await wrapper.find('[data-testid="open-create-user"]').trigger('click')
    await flushPromises()
    const userDialog = wrapper.find('[data-testid="user-create-dialog"]')
    expect(userDialog.exists()).toBe(true)
    vi.mocked(api.post).mockResolvedValue({ ok: true } as any)
    await userDialog.find('[data-testid="user-name"]').setValue('新成员')
    await userDialog.find('[data-testid="user-email"]').setValue('new@test.local')
    await userDialog.find('[data-testid="user-firm"]').setValue(1)
    await userDialog.find('form').trigger('submit')
    await flushPromises()
    expect(api.post).toHaveBeenCalledWith('/admin/users', expect.objectContaining({ name: '新成员', email: 'new@test.local', firm_id: 1, role: 'member' }))

    await wrapper.find('[data-testid="open-create-firm"]').trigger('click')
    await flushPromises()
    const firmDialog = wrapper.find('[data-testid="firm-create-dialog"]')
    expect(firmDialog.exists()).toBe(true)
    await firmDialog.find('[data-testid="firm-name"]').setValue('新企业')
    await firmDialog.find('[data-testid="firm-admin-name"]').setValue('管理员')
    await firmDialog.find('[data-testid="firm-admin-email"]').setValue('boss@test.local')
    await firmDialog.find('form').trigger('submit')
    await flushPromises()
    expect(api.post).toHaveBeenCalledWith('/admin/firms', expect.objectContaining({ name: '新企业', admin_name: '管理员', admin_email: 'boss@test.local' }))
    wrapper.unmount()
  })
})
