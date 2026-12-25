import { mount } from '@vue/test-utils'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { createPinia, setActivePinia } from 'pinia'

vi.mock('../src/api/client', () => ({
  api: { get: vi.fn(), post: vi.fn(), put: vi.fn(), patch: vi.fn(), del: vi.fn() },
  getToken: vi.fn(() => ''),
  setToken: vi.fn(),
}))

vi.mock('element-plus/es/components/message/index', () => ({
  ElMessage: { success: vi.fn(), error: vi.fn(), warning: vi.fn(), info: vi.fn() },
}))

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
    expect(spy).toHaveBeenCalledWith(expect.objectContaining({ email: 'lin@xinghe.example' }))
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
})
