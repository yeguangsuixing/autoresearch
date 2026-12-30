import { flushPromises, mount } from '@vue/test-utils'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { defineComponent, h } from 'vue'

vi.mock('../src/api/client', async () => (await import('./helpers/mockApiClient')).apiClientMock())

vi.mock('element-plus/es/components/message/index', async () => (await import('./helpers/elementPlusMessageMock')).elementPlusMessageMock())

import { api } from '../src/api/client'
import { createPinia, setActivePinia } from 'pinia'
import { useAuthStore } from '../src/stores/auth'
import ChangePasswordDialog from '../src/components/ChangePasswordDialog.vue'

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

function mountDialog() {
  return mount(ChangePasswordDialog, {
    props: { modelValue: true },
    global: { stubs: { 'el-dialog': ElDialogStub } },
  })
}

async function fill(wrapper: any, oldPwd: string, next: string, confirm: string) {
  await wrapper.find('[data-testid="pwd-old"]').setValue(oldPwd)
  await wrapper.find('[data-testid="pwd-new"]').setValue(next)
  await wrapper.find('[data-testid="pwd-confirm"]').setValue(confirm)
}

beforeEach(() => {
  vi.clearAllMocks()
  setActivePinia(createPinia())
  vi.mocked(api.put).mockResolvedValue({ ok: true } as any)
})

describe('修改密码对话框', () => {
  it('校验原密码、长度与两次输入一致后提交', async () => {
    const wrapper = mountDialog()

    await wrapper.find('form').trigger('submit')
    expect(wrapper.find('[data-testid="pwd-error"]').text()).toContain('请输入原密码')

    await fill(wrapper, 'orbit123', '123', '123')
    await wrapper.find('form').trigger('submit')
    expect(wrapper.find('[data-testid="pwd-error"]').text()).toContain('至少 6 位')

    await fill(wrapper, 'orbit123', 'newpass1', 'newpass2')
    await wrapper.find('form').trigger('submit')
    expect(wrapper.find('[data-testid="pwd-error"]').text()).toContain('不一致')
    expect(api.put).not.toHaveBeenCalled()

    await fill(wrapper, 'orbit123', 'newpass1', 'newpass1')
    await wrapper.find('form').trigger('submit')
    await flushPromises()
    expect(api.put).toHaveBeenCalledWith('/auth/password', { old_password: 'orbit123', new_password: 'newpass1' })
    expect(wrapper.emitted('update:modelValue')?.[0]).toEqual([false])
    wrapper.unmount()
  })

  it('修改成功后使用接口返回的新令牌，其他设备旧令牌立即失效', async () => {
    const auth = useAuthStore()
    auth.token = 'old-token'
    auth.user = { id: 1, name: '测试', email: 'a@test.local', role: 'member', firm_id: 1, firm_name: '测试企业', is_admin: false, is_platform_admin: false } as any
    vi.mocked(api.put).mockResolvedValueOnce({ ok: true, token: 'new-token' } as any)
    const wrapper = mountDialog()
    await fill(wrapper, 'orbit123', 'newpass1', 'newpass1')
    await wrapper.find('form').trigger('submit')
    await flushPromises()
    expect(api.put).toHaveBeenCalledWith('/auth/password', { old_password: 'orbit123', new_password: 'newpass1' })
    expect(auth.token).toBe('new-token')
    expect(wrapper.emitted('update:modelValue')?.[0]).toEqual([false])
    wrapper.unmount()
  })

  it('服务端拒绝时展示具体原因且不关闭', async () => {
    vi.mocked(api.put).mockRejectedValue(new Error('原密码不正确'))
    const wrapper = mountDialog()
    await fill(wrapper, 'wrong', 'newpass1', 'newpass1')
    await wrapper.find('form').trigger('submit')
    await flushPromises()
    expect(wrapper.find('[data-testid="pwd-error"]').text()).toContain('原密码不正确')
    expect(wrapper.emitted('update:modelValue')).toBeUndefined()
    wrapper.unmount()
  })
})
