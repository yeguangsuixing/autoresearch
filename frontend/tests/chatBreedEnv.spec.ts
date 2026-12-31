import { flushPromises, mount } from '@vue/test-utils'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { defineComponent, h } from 'vue'

vi.mock('../src/api/client', async () => (await import('./helpers/mockApiClient')).apiClientMock())

vi.mock('element-plus/es/components/message/index', async () => (await import('./helpers/elementPlusMessageMock')).elementPlusMessageMock())

vi.mock('vue-router', () => ({
  useRoute: () => ({ params: { draftId: '1' } }),
  useRouter: () => ({ push: vi.fn() }),
}))

import { api, bindDraftBreedEnvs, listTrainingEnvs } from '../src/api/client'
import { ElMessage } from 'element-plus/es/components/message/index'
import type { TrainingEnv } from '../src/api/types'
import ChatView from '../src/views/ChatView.vue'

const ElDialogStub = defineComponent({
  name: 'ElDialog',
  props: { modelValue: Boolean, title: String },
  emits: ['update:modelValue'],
  setup(props, { slots }) {
    return () =>
      props.modelValue
        ? h('div', { class: 'el-dialog dialog-stub' }, [h('h3', props.title || ''), slots.default ? slots.default() : []])
        : null
  },
})

function makeEnv(id: number, name: string, host: string, kind: 'training' | 'test' | 'breeding' = 'breeding'): TrainingEnv {
  return {
    id,
    name,
    kind,
    host,
    port: 22,
    username: 'trainer',
    auth_type: 'password',
    has_password: true,
    has_private_key: false,
    host_key_fp: null,
    remote_root: `/tmp/orbit/${id}`,
    reference_dir: '/data/ref',
    activate_cmd: null,
    max_parallel: null,
    note: null,
    last_status: null,
    last_error: null,
    last_check_at: null,
    last_probe: null,
    created_at: '2026-01-01T00:00:00Z',
    updated_at: '2026-01-01T00:00:00Z',
  }
}

function draftDto(overrides: Record<string, any> = {}): any {
  return {
    id: 1,
    kind: 'new',
    project_id: null,
    env_id: null,
    env: null,
    test_env_id: null,
    test_env: null,
    breed_env_ids: [],
    breed_envs: [],
    values: ['声学项目', '语音降噪', '运行环境', '数据', '指标', '约束'],
    rows: [],
    tests: [],
    messages: [{ role: 'assistant', content: '你好' }],
    index: -1,
    ready: false,
    test_kind_options: [],
    task_type: 'generic',
    context: null,
    ...overrides,
  }
}

interface MountState {
  draft: any
  envs: TrainingEnv[]
}

async function mountChat(state: MountState) {
  vi.mocked(api.get).mockImplementation((url: string) => {
    if (url === '/projects/chat-drafts/1') return Promise.resolve(JSON.parse(JSON.stringify(state.draft)))
    return Promise.reject(new Error('unexpected get ' + url))
  })
  vi.mocked(listTrainingEnvs).mockImplementation(async () => ({ items: state.envs.map((e) => ({ ...e })) }))
  const wrapper = mount(ChatView, {
    global: {
      stubs: {
        ContextMeter: true,
        DatasetEditorDialog: true,
        AskDetail: true,
        'el-dialog': ElDialogStub,
      },
    },
  })
  await flushPromises()
  return wrapper
}

async function openBreedDialog(wrapper: any) {
  await wrapper.find('[data-testid="chat-breed-env-edit"]').trigger('click')
  await flushPromises()
  return wrapper.find('[data-testid="chat-env-multi-dialog"]')
}

function bindResponder(state: MountState) {
  vi.mocked(bindDraftBreedEnvs).mockImplementation(async (_draftId: number, ids: number[]) => {
    const next = draftDto({
      breed_env_ids: ids,
      breed_envs: ids
        .map((id) => state.envs.find((e) => e.id === id))
        .filter(Boolean)
        .map((e) => ({ id: (e as TrainingEnv).id, name: (e as TrainingEnv).name, host: (e as TrainingEnv).host, port: 22, username: 'trainer', remote_root: `/tmp/orbit/${(e as TrainingEnv).id}`, reference_dir: '/data/ref' })),
    })
    state.draft = next
    return next
  })
}

describe('ChatView 繁衍环境（草稿多选）', () => {
  beforeEach(() => {
    vi.clearAllMocks()
  })

  it('回显 draft.breed_env_ids 并显示已选数量与已绑定名称；页面只展示，弹窗内回显勾选', async () => {
    const state: MountState = {
      draft: draftDto({ breed_env_ids: [1, 3] }),
      envs: [makeEnv(1, '繁衍机A', '10.0.0.1'), makeEnv(2, '繁衍机B', '10.0.0.2'), makeEnv(3, '繁衍机C', '10.0.0.3')],
    }
    const wrapper = await mountChat(state)

    const line = wrapper.find('[data-testid="chat-breed-env-line"]')
    expect(line.exists()).toBe(true)
    expect(line.text()).toContain('可绑定多台繁衍环境并行执行数据繁衍任务，不绑定不影响训练与测试环境。')
    expect(wrapper.find('[data-testid="chat-breed-env-count"]').text()).toBe('已选 2 台')
    expect(wrapper.find('[data-testid="chat-breed-env-names"]').text()).toContain('繁衍机A')
    expect(wrapper.find('[data-testid="chat-breed-env-names"]').text()).toContain('繁衍机C')
    // 页面内不再直接放复选框
    expect(wrapper.find('[data-testid="chat-breed-env-option-1"]').exists()).toBe(false)

    const dialog = await openBreedDialog(wrapper)
    expect(dialog.exists()).toBe(true)
    const cb = (id: number) => dialog.find(`[data-testid="chat-breed-env-option-${id}"] input`).element as HTMLInputElement
    expect(cb(1).checked).toBe(true)
    expect(cb(2).checked).toBe(false)
    expect(cb(3).checked).toBe(true)
    expect(api.put).not.toHaveBeenCalled()
  })

  it('未绑定时显示未绑定；打开弹窗可见候选环境', async () => {
    const state: MountState = {
      draft: draftDto(),
      envs: [makeEnv(1, '繁衍机A', '10.0.0.1')],
    }
    const wrapper = await mountChat(state)

    expect(wrapper.find('[data-testid="chat-breed-env-count"]').text()).toBe('未绑定')
    expect(wrapper.find('[data-testid="chat-breed-env-names"]').exists()).toBe(false)
    const dialog = await openBreedDialog(wrapper)
    expect(dialog.find('[data-testid="chat-breed-env-option-1"]').text()).toContain('繁衍机A')
    expect(dialog.find('[data-testid="chat-breed-env-option-1"]').text()).toContain('trainer@10.0.0.1')
    expect(api.put).not.toHaveBeenCalled()
  })

  it('勾选多台调用 PUT，body.env_ids 按 envs 顺序去重并更新已选状态', async () => {
    const state: MountState = {
      draft: draftDto({ breed_env_ids: [2] }),
      envs: [makeEnv(1, '繁衍机A', '10.0.0.1'), makeEnv(2, '繁衍机B', '10.0.0.2'), makeEnv(3, '繁衍机C', '10.0.0.3')],
    }
    bindResponder(state)
    const wrapper = await mountChat(state)
    const dialog = await openBreedDialog(wrapper)

    await dialog.find('[data-testid="chat-breed-env-option-3"] input').setValue(true)
    await flushPromises()
    expect(bindDraftBreedEnvs).toHaveBeenCalledTimes(1)
    expect(bindDraftBreedEnvs).toHaveBeenLastCalledWith(1, [2, 3])

    await dialog.find('[data-testid="chat-breed-env-option-1"] input').setValue(true)
    await flushPromises()
    expect(bindDraftBreedEnvs).toHaveBeenCalledTimes(2)
    // 按 envs 顺序（1,2,3）提交
    expect(bindDraftBreedEnvs).toHaveBeenLastCalledWith(1, [1, 2, 3])
    expect(ElMessage.success).toHaveBeenCalledWith('繁衍环境已更新')
    expect(wrapper.find('[data-testid="chat-breed-env-count"]').text()).toBe('已选 3 台')
    const names = wrapper.find('[data-testid="chat-breed-env-names"]').text()
    expect(names).toContain('繁衍机A')
    expect(names).toContain('繁衍机B')
    expect(names).toContain('繁衍机C')
  })

  it('取消勾选后提交剩余 env_ids；全部取消提交空数组', async () => {
    const state: MountState = {
      draft: draftDto({ breed_env_ids: [1, 2] }),
      envs: [makeEnv(1, '繁衍机A', '10.0.0.1'), makeEnv(2, '繁衍机B', '10.0.0.2'), makeEnv(3, '繁衍机C', '10.0.0.3')],
    }
    bindResponder(state)
    const wrapper = await mountChat(state)
    const dialog = await openBreedDialog(wrapper)

    await dialog.find('[data-testid="chat-breed-env-option-2"] input').setValue(false)
    await flushPromises()
    expect(bindDraftBreedEnvs).toHaveBeenLastCalledWith(1, [1])
    expect(wrapper.find('[data-testid="chat-breed-env-count"]').text()).toBe('已选 1 台')

    await dialog.find('[data-testid="chat-breed-env-option-1"] input').setValue(false)
    await flushPromises()
    expect(bindDraftBreedEnvs).toHaveBeenLastCalledWith(1, [])
    expect(ElMessage.success).toHaveBeenCalledWith('已解绑全部繁衍环境')
    expect(wrapper.find('[data-testid="chat-breed-env-count"]').text()).toBe('未绑定')
    expect(wrapper.find('[data-testid="chat-breed-env-names"]').exists()).toBe(false)
  })

  it('保存失败时回滚勾选并提示错误', async () => {
    const state: MountState = {
      draft: draftDto({ breed_env_ids: [1] }),
      envs: [makeEnv(1, '繁衍机A', '10.0.0.1'), makeEnv(2, '繁衍机B', '10.0.0.2')],
    }
    vi.mocked(bindDraftBreedEnvs).mockRejectedValue(new Error('环境不存在'))
    const wrapper = await mountChat(state)
    const dialog = await openBreedDialog(wrapper)

    const cb2 = dialog.find('[data-testid="chat-breed-env-option-2"] input')
    await cb2.setValue(true)
    await flushPromises()

    expect(bindDraftBreedEnvs).toHaveBeenCalledWith(1, [1, 2])
    expect((cb2.element as HTMLInputElement).checked).toBe(false)
    expect(wrapper.find('[data-testid="chat-breed-env-count"]').text()).toBe('已选 1 台')
    expect(wrapper.find('[data-testid="chat-breed-env-names"]').text()).toContain('繁衍机A')
    expect(wrapper.find('[data-testid="chat-breed-env-names"]').text()).not.toContain('繁衍机B')
    const errors = vi.mocked(ElMessage.error).mock.calls.map((c) => String(c[0]))
    expect(errors.some((m) => m.includes('环境不存在'))).toBe(true)
    expect(ElMessage.success).not.toHaveBeenCalled()
  })

  it('保存中禁用复选框并防止并发重复提交', async () => {
    const state: MountState = {
      draft: draftDto({ breed_env_ids: [] }),
      envs: [makeEnv(1, '繁衍机A', '10.0.0.1'), makeEnv(2, '繁衍机B', '10.0.0.2')],
    }
    let resolveSave: (v: any) => void = () => {}
    const pending = new Promise<any>((resolve) => {
      resolveSave = resolve
    })
    vi.mocked(bindDraftBreedEnvs).mockReturnValue(pending)
    const wrapper = await mountChat(state)
    const dialog = await openBreedDialog(wrapper)

    const cb1 = dialog.find('[data-testid="chat-breed-env-option-1"] input')
    const cb2 = dialog.find('[data-testid="chat-breed-env-option-2"] input')
    await cb1.setValue(true)
    await flushPromises()

    expect(bindDraftBreedEnvs).toHaveBeenCalledTimes(1)
    expect(bindDraftBreedEnvs).toHaveBeenCalledWith(1, [1])
    expect(dialog.text()).toContain('保存中…')
    expect(cb1.attributes('disabled')).toBeDefined()
    expect(cb2.attributes('disabled')).toBeDefined()

    // 保存中再次触发 change 不会发起第二次请求
    await cb2.trigger('change')
    await flushPromises()
    expect(bindDraftBreedEnvs).toHaveBeenCalledTimes(1)

    resolveSave(draftDto({ breed_env_ids: [1] }))
    await flushPromises()
    expect(dialog.text()).not.toContain('保存中…')
    expect(cb2.attributes('disabled')).toBeUndefined()
    expect(wrapper.find('[data-testid="chat-breed-env-count"]').text()).toBe('已选 1 台')
  })

  it('envs 为空时给出简短提示', async () => {
    const state: MountState = {
      draft: draftDto(),
      envs: [],
    }
    const wrapper = await mountChat(state)

    const empty = wrapper.find('[data-testid="chat-breed-env-empty"]')
    expect(empty.exists()).toBe(true)
    expect(empty.text()).toContain('暂无「繁衍环境」类型的运行环境')
    expect(wrapper.find('[data-testid="chat-breed-env-edit"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="chat-breed-env-options"]').exists()).toBe(false)
  })

  it('刷新草稿（如切换运行环境返回新草稿）后 breed_env_ids 勾选状态同步', async () => {
    const state: MountState = {
      draft: draftDto({ breed_env_ids: [1] }),
      envs: [
        makeEnv(1, '繁衍机A', '10.0.0.1'),
        makeEnv(2, '训练机B', '10.0.0.2', 'training'),
        makeEnv(3, '繁衍机C', '10.0.0.3'),
      ],
    }
    const wrapper = await mountChat(state)
    expect(wrapper.find('[data-testid="chat-breed-env-count"]').text()).toBe('已选 1 台')

    vi.mocked(api.put).mockResolvedValue(
      draftDto({ env_id: 2, env: { id: 2, name: '训练机B', host: '10.0.0.2', port: 22, username: 'trainer', remote_root: '/tmp/orbit/2', reference_dir: '/data/ref' }, breed_env_ids: [3] }),
    )
    // 通过弹窗切换运行环境
    await wrapper.find('[data-testid="chat-env-edit"]').trigger('click')
    await flushPromises()
    const selDialog = wrapper.find('[data-testid="chat-env-select-dialog"]')
    await selDialog.find('[data-testid="chat-env-select"]').setValue('2')
    await selDialog.find('[data-testid="chat-env-select-save"]').trigger('click')
    await flushPromises()

    expect(api.put).toHaveBeenCalledWith('/projects/chat-drafts/1/training-env', { env_id: 2 })
    expect(wrapper.find('[data-testid="chat-breed-env-count"]').text()).toBe('已选 1 台')
    const dialog = await openBreedDialog(wrapper)
    expect((dialog.find('[data-testid="chat-breed-env-option-3"] input').element as HTMLInputElement).checked).toBe(true)
    expect((dialog.find('[data-testid="chat-breed-env-option-1"] input').element as HTMLInputElement).checked).toBe(false)
    expect(wrapper.find('[data-testid="chat-breed-env-names"]').text()).toContain('繁衍机C')
  })
})
