import { flushPromises, mount } from '@vue/test-utils'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { createPinia, setActivePinia } from 'pinia'

vi.mock('../src/api/client', async () => (await import('./helpers/mockApiClient')).apiClientMock())

vi.mock('element-plus/es/components/message/index', async () => (await import('./helpers/elementPlusMessageMock')).elementPlusMessageMock())

vi.mock('vue-router', () => ({
  useRoute: () => ({ params: {}, query: {} }),
  useRouter: () => ({ push: vi.fn() }),
}))

import LoginView from '../src/views/LoginView.vue'
import { useAuthStore } from '../src/stores/auth'
import { api } from '../src/api/client'

function account(id: number) {
  return {
    id, name: '林澈', email: 'lin@xinghe.example', role: 'firm_admin',
    firm_id: 1, firm_name: '星河智能', role_name: '企业管理员',
    demo_password: 'orbit123', is_demo: true,
  } as any
}

beforeEach(() => {
  vi.mocked(api.get).mockResolvedValue([] as any)
  setActivePinia(createPinia())
})

describe('登录页演示身份快捷登录', () => {
  it('有演示账号时渲染按钮，点击直接登录', async () => {
    const pinia = createPinia()
    setActivePinia(pinia)
    const auth = useAuthStore()
    auth.accounts = [account(1)]
    const spy = vi.spyOn(auth, 'loginDemo').mockResolvedValue(undefined as any)
    const wrapper = mount(LoginView, { global: { plugins: [pinia] } })
    expect(wrapper.text()).toContain('演示身份快捷登录')
    const btn = wrapper.find('[data-testid="demo-account-1"]')
    expect(btn.exists()).toBe(true)
    await btn.trigger('click')
    expect(spy).toHaveBeenCalledWith(expect.objectContaining({ email: 'lin@xinghe.example' }), true)
    wrapper.unmount()
  })

  it('没有演示账号时整块隐藏，不显示空标题', () => {
    const pinia = createPinia()
    setActivePinia(pinia)
    const auth = useAuthStore()
    auth.accounts = []
    const wrapper = mount(LoginView, { global: { plugins: [pinia] } })
    expect(wrapper.text()).not.toContain('演示身份快捷登录')
    expect(wrapper.text()).not.toContain('演示账号密码均为 orbit123')
    wrapper.unmount()
  })

  it('「记住登录」默认勾选；取消勾选后登录请求带 remember_me: false，演示快捷登录同受该选项控制', async () => {
    const pinia = createPinia()
    setActivePinia(pinia)
    const auth = useAuthStore()
    vi.mocked(api.get).mockResolvedValue([account(1)] as any)
    await auth.loadAccounts()
    vi.mocked(api.post).mockResolvedValueOnce({
      token: 'tok', user: { id: 1, name: '林澈', email: 'lin@xinghe.example', role: 'firm_admin', firm_id: 1, firm_name: '星河智能', is_admin: true, is_platform_admin: false },
    } as any)
    const wrapper = mount(LoginView, { global: { plugins: [pinia] } })
    await flushPromises()
    const checkbox = wrapper.find('[data-testid="login-remember"]')
    expect(checkbox.exists()).toBe(true)
    expect((checkbox.element as HTMLInputElement).checked).toBe(true)
    // 默认勾选：remember_me true
    await wrapper.find('[data-testid="login-email"]').setValue('lin@xinghe.example')
    await wrapper.find('[data-testid="login-password"]').setValue('orbit123')
    await wrapper.find('form').trigger('submit')
    await flushPromises()
    expect(api.post).toHaveBeenCalledWith('/auth/login', { email: 'lin@xinghe.example', password: 'orbit123', remember_me: true })

    // 取消勾选后演示快捷登录：loginDemo 收到 rememberMe=false
    vi.mocked(api.post).mockResolvedValueOnce({ token: 'tok2', user: { id: 1 } } as any)
    await checkbox.setValue(false)
    const spy = vi.spyOn(auth, 'loginDemo')
    await wrapper.find('[data-testid="demo-account-1"]').trigger('click')
    await flushPromises()
    expect(spy).toHaveBeenCalledWith(expect.objectContaining({ email: 'lin@xinghe.example' }), false)
    wrapper.unmount()
  })
})
