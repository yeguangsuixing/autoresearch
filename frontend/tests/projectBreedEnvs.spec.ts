import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { defineComponent, h } from 'vue'

vi.mock('../src/api/client', () => ({
  api: { get: vi.fn(), post: vi.fn(), put: vi.fn(), patch: vi.fn(), del: vi.fn() },
  bindProjectEnv: vi.fn(),
  bindProjectTestEnv: vi.fn(),
  bindProjectBreedEnvs: vi.fn(),
  bindDraftBreedEnvs: vi.fn(),
  checkProjectTests: vi.fn(),
  deleteProjectTest: vi.fn(),
  listTrainingEnvs: vi.fn(),
}))

vi.mock('element-plus/es/components/message/index', () => ({
  ElMessage: { success: vi.fn(), error: vi.fn(), warning: vi.fn() },
}))

vi.mock('element-plus/es/components/message-box/index', () => ({
  ElMessageBox: { confirm: vi.fn() },
}))

const pushSpy = vi.hoisted(() => vi.fn())
vi.mock('vue-router', () => ({
  useRoute: () => ({ params: { id: '1' } }),
  useRouter: () => ({ push: pushSpy }),
}))

import { api, bindProjectBreedEnvs, listTrainingEnvs } from '../src/api/client'
import { ElMessage } from 'element-plus/es/components/message/index'
import type { TrainingEnv } from '../src/api/types'
import ProjectView from '../src/views/ProjectView.vue'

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

const stubs = {
  DatasetEditorDialog: true,
  TargetDialog: true,
  'el-dialog': ElDialogStub,
}

function makeEnv(id: number, name: string, host: string, username = 'worker'): TrainingEnv {
  return {
    id,
    kind: 'breeding',
    name,
    host,
    port: 22,
    username,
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

function envRef(e: TrainingEnv) {
  return {
    id: e.id,
    name: e.name,
    host: e.host,
    port: e.port,
    username: e.username,
    remote_root: e.remote_root,
    reference_dir: e.reference_dir,
  }
}

function breedEnv(id: number, name: string, host: string, running = 0) {
  return { id, name, host, username: 'worker', port: 22, remote_root: `/tmp/orbit/${id}`, running, kind: 'breeding' }
}

function project(overrides: Record<string, any> = {}): any {
  return {
    id: 1,
    firm_id: 1,
    owner_id: 1,
    owner_name: '林星河',
    name: '语音降噪项目',
    domain: 0,
    share: false,
    mine: true,
    version: 3,
    info: ['语音降噪项目', '语音降噪', 'CPU', '8:1:1', 'PESQ', '仅调整训练代码'],
    metric_keys: [0],
    base_metrics: [],
    metric_names: ['PESQ'],
    dataset: { ver: 2, rows: [['train', '音频', '/data/train', 1, 0, '']] },
    dataset_version: 2,
    tests: [],
    brief: '',
    goals: [],
    env_id: 1,
    test_env_id: null,
    breed_env_ids: [],
    breed_envs: [],
    task_type: 'acoustic',
    task_type_label: '声学',
    ...overrides,
  }
}

function breedingPayload(envs: any[], overrides: Record<string, any> = {}): any {
  return {
    config: {
      command: 'python /opt/breed/run.py --input {input} --output {output}',
      command_cwd: '',
      blacklist: { entries: [], paths: [] },
      quarantine_retention_days: 7,
      timeout_seconds: 86400,
    },
    tasks: [],
    can_manage: true,
    env_bound: envs.length > 0,
    envs,
    env: envs[0] || null,
    ...overrides,
  }
}

interface State {
  project: any
  breeding: any
  envs: TrainingEnv[]
}

const wrappers: any[] = []

function mountProject(state: State) {
  vi.mocked(api.get).mockImplementation((url: string) => {
    if (url === `/projects/${state.project.id}`) return Promise.resolve(JSON.parse(JSON.stringify(state.project)))
    if (url === `/projects/${state.project.id}/breeding`) return Promise.resolve(JSON.parse(JSON.stringify(state.breeding)))
    return Promise.reject(new Error('unexpected GET ' + url))
  })
  vi.mocked(listTrainingEnvs).mockImplementation(async () => ({ items: state.envs.map((e) => ({ ...e })) }))
  const wrapper = mount(ProjectView, { global: { renderStubDefaultSlot: true, stubs } })
  wrappers.push(wrapper)
  return wrapper
}

function applySaved(state: State, ids: number[]) {
  state.project.breed_env_ids = ids
  state.project.breed_envs = ids
    .map((id) => state.envs.find((e) => e.id === id))
    .filter(Boolean)
    .map((e) => envRef(e as TrainingEnv))
  const envs = ids
    .map((id) => state.envs.find((e) => e.id === id))
    .filter(Boolean)
    .map((e) => breedEnv((e as TrainingEnv).id, (e as TrainingEnv).name, (e as TrainingEnv).host))
  state.breeding = breedingPayload(envs)
}

beforeEach(() => {
  vi.clearAllMocks()
})

afterEach(() => {
  for (const w of wrappers.splice(0)) w.unmount()
})

describe('ProjectView 项目繁衍环境', () => {
  it('加载后展示已绑定的繁衍环境（名称、username@host、remote_root）', async () => {
    const envs = [makeEnv(1, '繁衍机A', '10.0.0.1'), makeEnv(2, '繁衍机B', '10.0.0.2')]
    const state: State = {
      envs,
      project: project({ breed_env_ids: [1, 2], breed_envs: envs.map(envRef) }),
      breeding: breedingPayload([breedEnv(1, '繁衍机A', '10.0.0.1', 1), breedEnv(2, '繁衍机B', '10.0.0.2', 0)]),
    }
    const wrapper = mountProject(state)
    await flushPromises()

    const section = wrapper.find('[data-testid="project-breed-env-section"]')
    expect(section.exists()).toBe(true)
    expect(wrapper.find('[data-testid="project-breed-env-current"]').text()).toBe('已绑定 2 台')
    const items = wrapper.findAll('[data-testid="project-breed-env-item"]')
    expect(items).toHaveLength(2)
    expect(items[0].text()).toContain('繁衍机A')
    expect(items[0].text()).toContain('worker@10.0.0.1')
    expect(items[0].text()).toContain('/tmp/orbit/1')
    expect(items[1].text()).toContain('繁衍机B')
    expect(wrapper.find('[data-testid="breed-env-edit"]').exists()).toBe(true)

    // 数据繁衍面板同步显示多台繁衍环境
    expect(wrapper.find('[data-testid="breeding-env-badge"]').text()).toBe('已绑定 2 台繁衍环境')
    expect(wrapper.find('[data-testid="breeding-env-missing"]').exists()).toBe(false)
  })

  it('project.breed_envs 缺省时按 breed_env_ids 从 envs 列表匹配展示', async () => {
    const envs = [makeEnv(1, '繁衍机A', '10.0.0.1'), makeEnv(2, '繁衍机B', '10.0.0.2')]
    const state: State = {
      envs,
      project: project({ breed_env_ids: [2], breed_envs: undefined }),
      breeding: breedingPayload([breedEnv(2, '繁衍机B', '10.0.0.2')]),
    }
    const wrapper = mountProject(state)
    await flushPromises()

    expect(wrapper.find('[data-testid="project-breed-env-current"]').text()).toBe('已绑定 1 台')
    const detail = wrapper.find('[data-testid="project-breed-env-detail"]')
    expect(detail.text()).toContain('繁衍机B')
    expect(detail.text()).toContain('worker@10.0.0.2')
    expect(detail.text()).toContain('/tmp/orbit/2')
  })

  it('打开弹窗多选并保存：PUT body env_ids 正确，成功后关闭弹窗、刷新项目与繁衍面板', async () => {
    const envs = [makeEnv(1, '繁衍机A', '10.0.0.1'), makeEnv(2, '繁衍机B', '10.0.0.2'), makeEnv(3, '繁衍机C', '10.0.0.3')]
    const state: State = {
      envs,
      project: project({ breed_env_ids: [1, 2], breed_envs: envs.slice(0, 2).map(envRef) }),
      breeding: breedingPayload([breedEnv(1, '繁衍机A', '10.0.0.1'), breedEnv(2, '繁衍机B', '10.0.0.2')]),
    }
    vi.mocked(bindProjectBreedEnvs).mockImplementation(async (_pid: number, ids: number[]) => {
      applySaved(state, ids)
      return { ok: true, breed_env_ids: ids }
    })
    const wrapper = mountProject(state)
    await flushPromises()

    await wrapper.find('[data-testid="breed-env-edit"]').trigger('click')
    expect(wrapper.find('[data-testid="breed-env-dialog"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="breed-env-dialog"]').text()).toContain('修改繁衍环境')

    const cb = (id: number) => wrapper.find(`[data-testid="breed-env-option-${id}"] input`)
    expect((cb(1).element as HTMLInputElement).checked).toBe(true)
    expect((cb(2).element as HTMLInputElement).checked).toBe(true)
    expect((cb(3).element as HTMLInputElement).checked).toBe(false)
    expect(wrapper.find('[data-testid="breed-env-option-1"]').text()).toContain('worker@10.0.0.1')
    expect(wrapper.find('[data-testid="breed-env-option-1"]').text()).toContain('繁衍机A')

    await cb(2).setValue(false)
    await cb(3).setValue(true)
    await wrapper.find('[data-testid="project-breed-env-save"]').trigger('click')
    await flushPromises()

    expect(bindProjectBreedEnvs).toHaveBeenCalledTimes(1)
    expect(bindProjectBreedEnvs).toHaveBeenCalledWith(1, [1, 3])
    expect(ElMessage.success).toHaveBeenCalledWith('繁衍环境已保存')
    expect(wrapper.find('[data-testid="breed-env-dialog"]').exists()).toBe(false)
    // 刷新后项目面板与数据繁衍面板同步
    expect(wrapper.find('[data-testid="project-breed-env-current"]').text()).toBe('已绑定 2 台')
    const itemsText = wrapper.findAll('[data-testid="project-breed-env-item"]').map((x) => x.text()).join('|')
    expect(itemsText).toContain('繁衍机C')
    expect(itemsText).not.toContain('繁衍机B')
    expect(wrapper.find('[data-testid="breeding-env-badge"]').text()).toBe('已绑定 2 台繁衍环境')
    expect(wrapper.find('[data-testid="breeding-env-item-3"]').exists()).toBe(true)
  })

  it('保存时按 envs 顺序提交并去重', async () => {
    const envs = [makeEnv(3, '繁衍机C', '10.0.0.3'), makeEnv(1, '繁衍机A', '10.0.0.1'), makeEnv(2, '繁衍机B', '10.0.0.2')]
    const state: State = {
      envs,
      project: project({ breed_env_ids: [2], breed_envs: [envRef(envs[2])] }),
      breeding: breedingPayload([breedEnv(2, '繁衍机B', '10.0.0.2')]),
    }
    vi.mocked(bindProjectBreedEnvs).mockImplementation(async (_pid: number, ids: number[]) => {
      applySaved(state, ids)
      return { ok: true, breed_env_ids: ids }
    })
    const wrapper = mountProject(state)
    await flushPromises()

    await wrapper.find('[data-testid="breed-env-edit"]').trigger('click')
    await wrapper.find('[data-testid="breed-env-option-1"] input').setValue(true)
    await wrapper.find('[data-testid="breed-env-option-3"] input').setValue(true)
    await wrapper.find('[data-testid="project-breed-env-save"]').trigger('click')
    await flushPromises()

    expect(bindProjectBreedEnvs).toHaveBeenCalledWith(1, [3, 1, 2])
  })

  it('保存失败时在弹窗内展示错误并保持弹窗打开', async () => {
    const envs = [makeEnv(1, '繁衍机A', '10.0.0.1')]
    const state: State = {
      envs,
      project: project({ breed_env_ids: [1], breed_envs: [envRef(envs[0])] }),
      breeding: breedingPayload([breedEnv(1, '繁衍机A', '10.0.0.1')]),
    }
    vi.mocked(bindProjectBreedEnvs).mockRejectedValue(new Error('环境不属于当前用户'))
    const wrapper = mountProject(state)
    await flushPromises()

    await wrapper.find('[data-testid="breed-env-edit"]').trigger('click')
    await wrapper.find('[data-testid="project-breed-env-save"]').trigger('click')
    await flushPromises()

    expect(wrapper.find('[data-testid="breed-env-dialog"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="project-breed-env-error"]').text()).toContain('环境不属于当前用户')
    expect(wrapper.find('[data-testid="project-breed-env-save"]').attributes('disabled')).toBeUndefined()
    expect(ElMessage.success).not.toHaveBeenCalled()
    // 未刷新项目，绑定保持不变
    expect(wrapper.find('[data-testid="project-breed-env-current"]').text()).toBe('已绑定 1 台')
  })

  it('解绑全部后保存空数组', async () => {
    const envs = [makeEnv(1, '繁衍机A', '10.0.0.1'), makeEnv(2, '繁衍机B', '10.0.0.2')]
    const state: State = {
      envs,
      project: project({ breed_env_ids: [1, 2], breed_envs: envs.map(envRef) }),
      breeding: breedingPayload([breedEnv(1, '繁衍机A', '10.0.0.1'), breedEnv(2, '繁衍机B', '10.0.0.2')]),
    }
    vi.mocked(bindProjectBreedEnvs).mockImplementation(async (_pid: number, ids: number[]) => {
      applySaved(state, ids)
      return { ok: true, breed_env_ids: ids }
    })
    const wrapper = mountProject(state)
    await flushPromises()

    await wrapper.find('[data-testid="breed-env-edit"]').trigger('click')
    await wrapper.find('[data-testid="breed-env-option-1"] input').setValue(false)
    await wrapper.find('[data-testid="breed-env-option-2"] input').setValue(false)
    await wrapper.find('[data-testid="project-breed-env-save"]').trigger('click')
    await flushPromises()

    expect(bindProjectBreedEnvs).toHaveBeenCalledWith(1, [])
    expect(wrapper.find('[data-testid="breed-env-dialog"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="project-breed-env-current"]').text()).toBe('未绑定')
    expect(wrapper.find('[data-testid="project-breed-env-empty"]').text()).toContain(
      '尚未绑定繁衍环境，绑定后才能运行数据繁衍任务。',
    )
    expect(wrapper.find('[data-testid="breeding-env-missing"]').text()).toContain('需先在项目绑定繁衍环境后才能运行数据繁衍。')
  })

  it('保存中禁用保存/取消与复选框，防止重复提交', async () => {
    const envs = [makeEnv(1, '繁衍机A', '10.0.0.1')]
    const state: State = {
      envs,
      project: project({ breed_env_ids: [], breed_envs: [] }),
      breeding: breedingPayload([]),
    }
    let resolveSave: (v: any) => void = () => {}
    const pending = new Promise<any>((resolve) => {
      resolveSave = resolve
    })
    vi.mocked(bindProjectBreedEnvs).mockReturnValue(pending)
    const wrapper = mountProject(state)
    await flushPromises()

    await wrapper.find('[data-testid="breed-env-edit"]').trigger('click')
    await wrapper.find('[data-testid="breed-env-option-1"] input').setValue(true)
    await wrapper.find('[data-testid="project-breed-env-save"]').trigger('click')
    await flushPromises()

    expect(bindProjectBreedEnvs).toHaveBeenCalledTimes(1)
    expect(wrapper.find('[data-testid="project-breed-env-save"]').attributes('disabled')).toBeDefined()
    expect(wrapper.find('[data-testid="breed-env-cancel"]').attributes('disabled')).toBeDefined()
    expect(wrapper.find('[data-testid="breed-env-option-1"] input').attributes('disabled')).toBeDefined()

    await wrapper.find('[data-testid="project-breed-env-save"]').trigger('click')
    await flushPromises()
    expect(bindProjectBreedEnvs).toHaveBeenCalledTimes(1)

    resolveSave({ ok: true, breed_env_ids: [1] })
    await flushPromises()
  })

  it('非 owner 不显示编辑按钮，且不泄露主机或路径', async () => {
    const envs = [makeEnv(1, '繁衍机A', '10.0.0.1'), makeEnv(2, '繁衍机B', '10.0.0.2')]
    const state: State = {
      envs,
      project: project({ mine: false, owner_id: 9, breed_env_ids: [1, 2], breed_envs: [] }),
      breeding: breedingPayload([], { can_manage: false, env_bound: true, envs: [] }),
    }
    const wrapper = mountProject(state)
    await flushPromises()

    const section = wrapper.find('[data-testid="project-breed-env-section"]')
    expect(section.exists()).toBe(true)
    expect(wrapper.find('[data-testid="breed-env-edit"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="project-breed-env-manage"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="project-breed-env-current"]').text()).toBe('已绑定 2 台')
    const text = section.text()
    expect(text).toContain('已绑定 2 台繁衍环境')
    expect(text).not.toContain('10.0.0.1')
    expect(text).not.toContain('10.0.0.2')
    expect(text).not.toContain('worker@')
    expect(text).not.toContain('/tmp/orbit')
    expect(wrapper.find('[data-testid="breed-env-dialog"]').exists()).toBe(false)
    // 数据繁衍面板仍能识别已绑定（env_bound=true，envs 为空）
    expect(wrapper.find('[data-testid="breeding-env-missing"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="breeding-env-badge"]').text()).toBe('已绑定 2 台繁衍环境')
  })

  it('非 owner 未绑定时仅显示未绑定', async () => {
    const state: State = {
      envs: [],
      project: project({ mine: false, owner_id: 9, breed_env_ids: [], breed_envs: [] }),
      breeding: breedingPayload([], { can_manage: false, env_bound: false, envs: [] }),
    }
    const wrapper = mountProject(state)
    await flushPromises()

    expect(wrapper.find('[data-testid="project-breed-env-current"]').text()).toBe('未绑定')
    expect(wrapper.find('[data-testid="project-breed-env-readonly"]').text()).toContain('未绑定繁衍环境')
    expect(wrapper.find('[data-testid="breed-env-edit"]').exists()).toBe(false)
  })

  it('envs 为空时弹窗提示先去环境管理页新建，且无复选框可保存', async () => {
    const state: State = {
      envs: [],
      project: project({ breed_env_ids: [], breed_envs: [] }),
      breeding: breedingPayload([]),
    }
    const wrapper = mountProject(state)
    await flushPromises()

    await wrapper.find('[data-testid="breed-env-edit"]').trigger('click')
    expect(wrapper.find('[data-testid="breed-env-dialog"]').exists()).toBe(true)
    const hint = wrapper.find('[data-testid="breed-env-empty-hint"]')
    expect(hint.exists()).toBe(true)
    expect(hint.text()).toContain('暂无「繁衍环境」类型的运行环境')
    expect(hint.text()).toContain('环境管理页')
    expect(wrapper.find('[data-testid="breed-env-options"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="project-breed-env-save"]').attributes('disabled')).toBeDefined()
  })

  it('点击「管理运行环境 →」跳转环境管理页', async () => {
    const state: State = {
      envs: [],
      project: project({ breed_env_ids: [], breed_envs: [] }),
      breeding: breedingPayload([]),
    }
    const wrapper = mountProject(state)
    await flushPromises()

    const link = wrapper.find('[data-testid="project-breed-env-manage"]')
    expect(link.exists()).toBe(true)
    expect(link.text()).toContain('管理运行环境')
    await link.trigger('click')
    expect(pushSpy).toHaveBeenCalledWith('/environments')
  })
})
