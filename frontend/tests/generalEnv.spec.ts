import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { defineComponent, h } from 'vue'

vi.mock('../src/api/client', async () => (await import('./helpers/mockApiClient')).apiClientMock())

vi.mock('element-plus/es/components/message/index', async () => (await import('./helpers/elementPlusMessageMock')).elementPlusMessageMock())

vi.mock('element-plus/es/components/message-box/index', () => ({
  ElMessageBox: { confirm: vi.fn() },
}))

const pushSpy = vi.hoisted(() => vi.fn())
vi.mock('vue-router', () => ({
  useRoute: () => ({ params: { id: '1', draftId: '1' } }),
  useRouter: () => ({ push: pushSpy }),
}))

import { api, bindDraftGeneralEnvs, bindProjectGeneralEnvs, listTrainingEnvs, updateTrainingEnv } from '../src/api/client'
import { ElMessage } from 'element-plus/es/components/message/index'
import type { TrainingEnv } from '../src/api/types'
import EnvFormDialog from '../src/components/EnvFormDialog.vue'
import ProjectView from '../src/views/ProjectView.vue'
import ChatView from '../src/views/ChatView.vue'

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

type Kind = 'training' | 'test' | 'breeding' | 'general'

function makeEnv(id: number, name: string, host: string, kind: Kind = 'general', username = 'worker'): TrainingEnv {
  return {
    id,
    kind,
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

/* ---------- EnvFormDialog ---------- */

describe('EnvFormDialog 通用环境类型', () => {
  beforeEach(() => {
    vi.clearAllMocks()
  })

  it('环境类型下拉包含通用环境选项', async () => {
    const wrapper = mount(EnvFormDialog, {
      props: { modelValue: true, env: null },
      global: { stubs: { 'el-dialog': ElDialogStub } },
    })
    await flushPromises()
    const select = wrapper.find('[data-testid="env-kind-select"]')
    expect(select.exists()).toBe(true)
    const values = select.findAll('option').map((o) => (o.element as HTMLOptionElement).value)
    expect(values).toEqual(['training', 'test', 'breeding', 'general'])
    expect(select.text()).toContain('通用环境（项目可多选绑定，协调者可通过它读写文件 / 执行命令）')
  })

  it('编辑通用环境时回填 kind=general 并随保存提交', async () => {
    const env = { ...makeEnv(7, '通用机A', '10.0.0.5', 'general', 'general'), kind_label: '通用环境' }
    vi.mocked(updateTrainingEnv).mockImplementation(async (_id, payload) => ({ ...env, ...payload }) as TrainingEnv)
    const wrapper = mount(EnvFormDialog, {
      props: { modelValue: true, env },
      global: { stubs: { 'el-dialog': ElDialogStub } },
    })
    await flushPromises()
    expect((wrapper.find('[data-testid="env-kind-select"]').element as HTMLSelectElement).value).toBe('general')

    await wrapper.find('form').trigger('submit')
    await flushPromises()
    expect(updateTrainingEnv).toHaveBeenCalledTimes(1)
    expect(vi.mocked(updateTrainingEnv).mock.calls[0][1]).toMatchObject({ kind: 'general' })
  })
})

/* ---------- ProjectView 通用环境 ---------- */

function projectDto(overrides: Record<string, any> = {}): any {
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
    env_id: null,
    test_env_id: null,
    breed_env_ids: [],
    breed_envs: [],
    general_env_ids: [],
    general_envs: [],
    task_type: 'acoustic',
    task_type_label: '声学',
    ...overrides,
  }
}

function breedingPayload(envs: any[] = [], overrides: Record<string, any> = {}): any {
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

interface ProjectState {
  project: any
  breeding: any
  envs: TrainingEnv[]
}

const projectWrappers: any[] = []

function mountProject(state: ProjectState) {
  vi.mocked(api.get).mockImplementation((url: string) => {
    if (url === `/projects/${state.project.id}`) return Promise.resolve(JSON.parse(JSON.stringify(state.project)))
    if (url === `/projects/${state.project.id}/breeding`) return Promise.resolve(JSON.parse(JSON.stringify(state.breeding)))
    return Promise.reject(new Error('unexpected GET ' + url))
  })
  vi.mocked(listTrainingEnvs).mockImplementation(async () => ({ items: state.envs.map((e) => ({ ...e })) }))
  const wrapper = mount(ProjectView, {
    global: {
      renderStubDefaultSlot: true,
      stubs: { DatasetEditorDialog: true, TargetDialog: true, 'el-dialog': ElDialogStub },
    },
  })
  projectWrappers.push(wrapper)
  return wrapper
}

function applyGeneralSaved(state: ProjectState, ids: number[]) {
  state.project.general_env_ids = ids
  state.project.general_envs = ids
    .map((id) => state.envs.find((e) => e.id === id))
    .filter(Boolean)
    .map((e) => envRef(e as TrainingEnv))
}
describe('ProjectView 项目通用环境', () => {
  beforeEach(() => {
    vi.clearAllMocks()
  })

  afterEach(() => {
    for (const w of projectWrappers.splice(0)) w.unmount()
  })

  it('加载后展示已绑定通用环境（名称、username@host:port、remote_root）与说明', async () => {
    const envs = [makeEnv(1, '通用机A', '10.0.0.1'), makeEnv(2, '通用机B', '10.0.0.2')]
    const state: ProjectState = {
      envs,
      project: projectDto({ general_env_ids: [1, 2], general_envs: envs.map(envRef) }),
      breeding: breedingPayload(),
    }
    const wrapper = mountProject(state)
    await flushPromises()

    const section = wrapper.find('[data-testid="project-general-env-section"]')
    expect(section.exists()).toBe(true)
    expect(section.find('h2').text()).toBe('通用环境')
    expect(section.text()).toContain('通用环境与训练/测试/繁衍环境相互独立，可绑定多台')
    expect(section.text()).toContain('read_project_config')
    expect(section.text()).toContain('list_files / read_file / search_files / write_file / edit_file')
    expect(section.text()).toContain('run_bash')
    expect(wrapper.find('[data-testid="project-general-env-current"]').text()).toBe('已绑定 2 台')
    const items = wrapper.findAll('[data-testid="project-general-env-item"]')
    expect(items).toHaveLength(2)
    expect(items[0].text()).toContain('通用机A')
    expect(items[0].text()).toContain('worker@10.0.0.1:22')
    expect(items[0].text()).toContain('/tmp/orbit/1')
    expect(items[1].text()).toContain('通用机B')
    expect(wrapper.find('[data-testid="general-env-edit"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="project-general-env-empty"]').exists()).toBe(false)
    // 未绑定通用环境时不影响繁衍等其它面板
    expect(wrapper.find('[data-testid="breeding-env-badge"]').text()).toBe('未绑定繁衍环境')
  })

  it('project.general_envs 缺省时按 general_env_ids 从 envs 列表匹配展示', async () => {
    const envs = [makeEnv(1, '通用机A', '10.0.0.1'), makeEnv(2, '通用机B', '10.0.0.2')]
    const state: ProjectState = {
      envs,
      project: projectDto({ general_env_ids: [2], general_envs: undefined }),
      breeding: breedingPayload(),
    }
    const wrapper = mountProject(state)
    await flushPromises()

    expect(wrapper.find('[data-testid="project-general-env-current"]').text()).toBe('已绑定 1 台')
    const detail = wrapper.find('[data-testid="project-general-env-detail"]')
    expect(detail.text()).toContain('通用机B')
    expect(detail.text()).toContain('worker@10.0.0.2:22')
    expect(detail.text()).toContain('/tmp/orbit/2')
  })

  it('未绑定时显示尚未绑定通用环境', async () => {
    const state: ProjectState = {
      envs: [makeEnv(1, '通用机A', '10.0.0.1')],
      project: projectDto(),
      breeding: breedingPayload(),
    }
    const wrapper = mountProject(state)
    await flushPromises()

    expect(wrapper.find('[data-testid="project-general-env-current"]').text()).toBe('未绑定')
    expect(wrapper.find('[data-testid="project-general-env-empty"]').text()).toContain('尚未绑定通用环境')
    expect(wrapper.find('[data-testid="project-general-env-detail"]').exists()).toBe(false)
  })

  it('弹窗只列出通用环境类型；多选保存调用 bindProjectGeneralEnvs 并按 envs 顺序提交', async () => {
    const envs = [
      makeEnv(1, '通用机A', '10.0.0.1', 'general'),
      makeEnv(2, '繁衍机B', '10.0.0.2', 'breeding'),
      makeEnv(3, '通用机C', '10.0.0.3', 'general'),
      makeEnv(4, '训练机D', '10.0.0.4', 'training'),
    ]
    const state: ProjectState = {
      envs,
      project: projectDto({ general_env_ids: [1], general_envs: [envRef(envs[0])] }),
      breeding: breedingPayload(),
    }
    vi.mocked(bindProjectGeneralEnvs).mockImplementation(async (_pid: number, ids: number[]) => {
      applyGeneralSaved(state, ids)
      return { ok: true, general_env_ids: ids }
    })
    const wrapper = mountProject(state)
    await flushPromises()

    await wrapper.find('[data-testid="general-env-edit"]').trigger('click')
    expect(wrapper.find('[data-testid="general-env-dialog"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="general-env-options"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="general-env-option-1"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="general-env-option-3"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="general-env-option-2"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="general-env-option-4"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="general-env-option-1"]').text()).toContain('通用机A')
    expect(wrapper.find('[data-testid="general-env-option-1"]').text()).toContain('worker@10.0.0.1')

    const cb = (id: number) => wrapper.find(`[data-testid="general-env-option-${id}"] input`)
    expect((cb(1).element as HTMLInputElement).checked).toBe(true)
    expect((cb(3).element as HTMLInputElement).checked).toBe(false)

    await cb(3).setValue(true)
    await wrapper.find('[data-testid="general-env-save"]').trigger('click')
    await flushPromises()

    expect(bindProjectGeneralEnvs).toHaveBeenCalledTimes(1)
    expect(bindProjectGeneralEnvs).toHaveBeenCalledWith(1, [1, 3])
    expect(ElMessage.success).toHaveBeenCalledWith('通用环境已保存')
    expect(wrapper.find('[data-testid="general-env-dialog"]').exists()).toBe(false)
    // 刷新后展示最新绑定
    expect(wrapper.find('[data-testid="project-general-env-current"]').text()).toBe('已绑定 2 台')
    const itemsText = wrapper.findAll('[data-testid="project-general-env-item"]').map((x) => x.text()).join('|')
    expect(itemsText).toContain('通用机A')
    expect(itemsText).toContain('通用机C')
    expect(itemsText).not.toContain('繁衍机B')
  })

  it('取消勾选全部后保存空数组并回到未绑定状态', async () => {
    const envs = [makeEnv(1, '通用机A', '10.0.0.1'), makeEnv(2, '通用机B', '10.0.0.2')]
    const state: ProjectState = {
      envs,
      project: projectDto({ general_env_ids: [1, 2], general_envs: envs.map(envRef) }),
      breeding: breedingPayload(),
    }
    vi.mocked(bindProjectGeneralEnvs).mockImplementation(async (_pid: number, ids: number[]) => {
      applyGeneralSaved(state, ids)
      return { ok: true, general_env_ids: ids }
    })
    const wrapper = mountProject(state)
    await flushPromises()

    await wrapper.find('[data-testid="general-env-edit"]').trigger('click')
    await wrapper.find('[data-testid="general-env-option-1"] input').setValue(false)
    await wrapper.find('[data-testid="general-env-option-2"] input').setValue(false)
    await wrapper.find('[data-testid="general-env-save"]').trigger('click')
    await flushPromises()

    expect(bindProjectGeneralEnvs).toHaveBeenCalledWith(1, [])
    expect(wrapper.find('[data-testid="general-env-dialog"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="project-general-env-current"]').text()).toBe('未绑定')
    expect(wrapper.find('[data-testid="project-general-env-empty"]').text()).toContain('尚未绑定通用环境')
  })

  it('保存失败时在弹窗内展示错误并保持弹窗打开', async () => {
    const envs = [makeEnv(1, '通用机A', '10.0.0.1')]
    const state: ProjectState = {
      envs,
      project: projectDto({ general_env_ids: [1], general_envs: [envRef(envs[0])] }),
      breeding: breedingPayload(),
    }
    vi.mocked(bindProjectGeneralEnvs).mockRejectedValue(new Error('环境不属于当前用户'))
    const wrapper = mountProject(state)
    await flushPromises()

    await wrapper.find('[data-testid="general-env-edit"]').trigger('click')
    await wrapper.find('[data-testid="general-env-save"]').trigger('click')
    await flushPromises()

    expect(wrapper.find('[data-testid="general-env-dialog"]').exists()).toBe(true)
    const err = wrapper.find('[data-testid="project-general-env-error"]')
    expect(err.exists()).toBe(true)
    expect(err.attributes('role')).toBe('alert')
    expect(err.text()).toContain('环境不属于当前用户')
    expect(ElMessage.success).not.toHaveBeenCalled()
    expect(wrapper.find('[data-testid="project-general-env-current"]').text()).toBe('已绑定 1 台')
  })

  it('保存中禁用保存/取消与复选框，防止重复提交', async () => {
    const envs = [makeEnv(1, '通用机A', '10.0.0.1')]
    const state: ProjectState = {
      envs,
      project: projectDto(),
      breeding: breedingPayload(),
    }
    let resolveSave: (v: any) => void = () => {}
    const pending = new Promise<any>((resolve) => {
      resolveSave = resolve
    })
    vi.mocked(bindProjectGeneralEnvs).mockReturnValue(pending)
    const wrapper = mountProject(state)
    await flushPromises()

    await wrapper.find('[data-testid="general-env-edit"]').trigger('click')
    await wrapper.find('[data-testid="general-env-option-1"] input').setValue(true)
    await wrapper.find('[data-testid="general-env-save"]').trigger('click')
    await flushPromises()

    expect(bindProjectGeneralEnvs).toHaveBeenCalledTimes(1)
    expect(wrapper.find('[data-testid="general-env-save"]').attributes('disabled')).toBeDefined()
    expect(wrapper.find('[data-testid="general-env-cancel"]').attributes('disabled')).toBeDefined()
    expect(wrapper.find('[data-testid="general-env-option-1"] input').attributes('disabled')).toBeDefined()

    await wrapper.find('[data-testid="general-env-save"]').trigger('click')
    await flushPromises()
    expect(bindProjectGeneralEnvs).toHaveBeenCalledTimes(1)

    resolveSave({ ok: true, general_env_ids: [1] })
    await flushPromises()
  })

  it('非 owner 不显示编辑按钮，只展示只读绑定数量且不泄露主机或路径', async () => {
    const envs = [makeEnv(1, '通用机A', '10.0.0.1'), makeEnv(2, '通用机B', '10.0.0.2')]
    const state: ProjectState = {
      envs,
      project: projectDto({ mine: false, owner_id: 9, general_env_ids: [1, 2], general_envs: [] }),
      breeding: breedingPayload([], { can_manage: false, env_bound: false, envs: [] }),
    }
    const wrapper = mountProject(state)
    await flushPromises()

    const section = wrapper.find('[data-testid="project-general-env-section"]')
    expect(section.exists()).toBe(true)
    expect(wrapper.find('[data-testid="general-env-edit"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="project-general-env-manage"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="project-general-env-current"]').text()).toBe('已绑定 2 台')
    expect(wrapper.find('[data-testid="project-general-env-readonly"]').text()).toContain('已绑定 2 台通用环境')
    const text = section.text()
    expect(text).not.toContain('10.0.0.1')
    expect(text).not.toContain('10.0.0.2')
    expect(text).not.toContain('worker@')
    expect(text).not.toContain('/tmp/orbit')
    expect(wrapper.find('[data-testid="general-env-dialog"]').exists()).toBe(false)
  })

  it('非 owner 未绑定时只显示未绑定通用环境', async () => {
    const state: ProjectState = {
      envs: [],
      project: projectDto({ mine: false, owner_id: 9 }),
      breeding: breedingPayload([], { can_manage: false, env_bound: false, envs: [] }),
    }
    const wrapper = mountProject(state)
    await flushPromises()

    expect(wrapper.find('[data-testid="project-general-env-current"]').text()).toBe('未绑定')
    expect(wrapper.find('[data-testid="project-general-env-readonly"]').text()).toContain('未绑定通用环境')
    expect(wrapper.find('[data-testid="general-env-edit"]').exists()).toBe(false)
  })

  it('没有通用环境时弹窗提示先去环境管理页新建，且无复选框可保存', async () => {
    const envs = [makeEnv(2, '繁衍机B', '10.0.0.2', 'breeding'), makeEnv(4, '训练机D', '10.0.0.4', 'training')]
    const state: ProjectState = {
      envs,
      project: projectDto(),
      breeding: breedingPayload(),
    }
    const wrapper = mountProject(state)
    await flushPromises()

    await wrapper.find('[data-testid="general-env-edit"]').trigger('click')
    expect(wrapper.find('[data-testid="general-env-dialog"]').exists()).toBe(true)
    const hint = wrapper.find('[data-testid="general-env-empty-hint"]')
    expect(hint.exists()).toBe(true)
    expect(hint.text()).toContain('暂无「通用环境」类型的运行环境，请先在环境管理页新建通用环境。')
    expect(wrapper.find('[data-testid="general-env-options"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="general-env-save"]').attributes('disabled')).toBeDefined()
  })

  it('点击「管理运行环境 →」跳转环境管理页', async () => {
    const state: ProjectState = {
      envs: [],
      project: projectDto(),
      breeding: breedingPayload(),
    }
    const wrapper = mountProject(state)
    await flushPromises()

    const link = wrapper.find('[data-testid="project-general-env-manage"]')
    expect(link.exists()).toBe(true)
    expect(link.text()).toContain('管理运行环境')
    await link.trigger('click')
    expect(pushSpy).toHaveBeenCalledWith('/environments')
  })

  it('取消按钮关闭弹窗且不调用接口', async () => {
    const envs = [makeEnv(1, '通用机A', '10.0.0.1')]
    const state: ProjectState = {
      envs,
      project: projectDto(),
      breeding: breedingPayload(),
    }
    const wrapper = mountProject(state)
    await flushPromises()

    await wrapper.find('[data-testid="general-env-edit"]').trigger('click')
    await wrapper.find('[data-testid="general-env-option-1"] input').setValue(true)
    await wrapper.find('[data-testid="general-env-cancel"]').trigger('click')
    expect(wrapper.find('[data-testid="general-env-dialog"]').exists()).toBe(false)
    expect(bindProjectGeneralEnvs).not.toHaveBeenCalled()
  })
})

/* ---------- ChatView 通用环境 ---------- */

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
    general_env_ids: [],
    general_envs: [],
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

interface ChatState {
  draft: any
  envs: TrainingEnv[]
}

const chatWrappers: any[] = []

async function mountChat(state: ChatState) {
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
  chatWrappers.push(wrapper)
  await flushPromises()
  return wrapper
}

async function openGeneralDialog(wrapper: any) {
  await wrapper.find('[data-testid="chat-general-env-edit"]').trigger('click')
  await flushPromises()
  return wrapper.find('[data-testid="chat-env-multi-dialog"]')
}

function chatBindResponder(state: ChatState) {
  vi.mocked(bindDraftGeneralEnvs).mockImplementation(async (_draftId: number, ids: number[]) => {
    const next = draftDto({
      general_env_ids: ids,
      general_envs: ids
        .map((id) => state.envs.find((e) => e.id === id))
        .filter(Boolean)
        .map((e) => envRef(e as TrainingEnv)),
    })
    state.draft = next
    return next
  })
}

describe('ChatView 通用环境（草稿多选）', () => {
  beforeEach(() => {
    vi.clearAllMocks()
  })

  afterEach(() => {
    for (const w of chatWrappers.splice(0)) w.unmount()
  })

  it('只展示通用环境类型的选项，并回显 draft.general_env_ids 与已绑定名称', async () => {
    const state: ChatState = {
      draft: draftDto({ general_env_ids: [1, 3] }),
      envs: [
        makeEnv(1, '通用机A', '10.0.0.1', 'general'),
        makeEnv(2, '繁衍机B', '10.0.0.2', 'breeding'),
        makeEnv(3, '通用机C', '10.0.0.3', 'general'),
        makeEnv(4, '训练机D', '10.0.0.4', 'training'),
      ],
    }
    const wrapper = await mountChat(state)

    const line = wrapper.find('[data-testid="chat-general-env-line"]')
    expect(line.exists()).toBe(true)
    expect(line.text()).toContain('通用环境')
    expect(line.text()).toContain('可绑定多台通用环境；协调者可通过 read_project_config 查看，并在通用环境上使用文件工具（可读写）与 run_bash。')
    expect(wrapper.find('[data-testid="chat-general-env-count"]').text()).toBe('已选 2 台')
    const names = wrapper.find('[data-testid="chat-general-env-names"]').text()
    expect(names).toContain('通用机A')
    expect(names).toContain('通用机C')

    // 页面只展示，不直接放复选框
    expect(wrapper.find('[data-testid="chat-general-env-option-1"]').exists()).toBe(false)
    const dialog = await openGeneralDialog(wrapper)
    expect(dialog.find('[data-testid="chat-general-env-option-1"]').exists()).toBe(true)
    expect(dialog.find('[data-testid="chat-general-env-option-3"]').exists()).toBe(true)
    expect(dialog.find('[data-testid="chat-general-env-option-2"]').exists()).toBe(false)
    expect(dialog.find('[data-testid="chat-general-env-option-4"]').exists()).toBe(false)
    expect(dialog.find('[data-testid="chat-general-env-option-1"]').text()).toContain('通用机A')
    expect(dialog.find('[data-testid="chat-general-env-option-1"]').text()).toContain('worker@10.0.0.1')

    const cb = (id: number) => dialog.find(`[data-testid="chat-general-env-option-${id}"] input`).element as HTMLInputElement
    expect(cb(1).checked).toBe(true)
    expect(cb(3).checked).toBe(true)
    expect(api.put).not.toHaveBeenCalled()
    // 繁衍环境编辑按钮存在，弹窗内只列繁衍环境
    expect(wrapper.find('[data-testid="chat-breed-env-edit"]').exists()).toBe(true)
  })

  it('未绑定时显示未绑定且不显示名称', async () => {
    const state: ChatState = {
      draft: draftDto(),
      envs: [makeEnv(1, '通用机A', '10.0.0.1', 'general')],
    }
    const wrapper = await mountChat(state)

    expect(wrapper.find('[data-testid="chat-general-env-count"]').text()).toBe('未绑定')
    expect(wrapper.find('[data-testid="chat-general-env-names"]').exists()).toBe(false)
    const dialog = await openGeneralDialog(wrapper)
    expect((dialog.find('[data-testid="chat-general-env-option-1"] input').element as HTMLInputElement).checked).toBe(false)
    expect(api.put).not.toHaveBeenCalled()
  })

  it('勾选调用 bindDraftGeneralEnvs，按 envs 顺序去重并更新已选状态', async () => {
    const state: ChatState = {
      draft: draftDto({ general_env_ids: [2] }),
      envs: [
        makeEnv(1, '通用机A', '10.0.0.1', 'general'),
        makeEnv(2, '通用机B', '10.0.0.2', 'general'),
        makeEnv(3, '通用机C', '10.0.0.3', 'general'),
      ],
    }
    chatBindResponder(state)
    const wrapper = await mountChat(state)
    const dialog = await openGeneralDialog(wrapper)

    await dialog.find('[data-testid="chat-general-env-option-3"] input').setValue(true)
    await flushPromises()
    expect(bindDraftGeneralEnvs).toHaveBeenCalledTimes(1)
    expect(bindDraftGeneralEnvs).toHaveBeenLastCalledWith(1, [2, 3])

    await dialog.find('[data-testid="chat-general-env-option-1"] input').setValue(true)
    await flushPromises()
    expect(bindDraftGeneralEnvs).toHaveBeenCalledTimes(2)
    expect(bindDraftGeneralEnvs).toHaveBeenLastCalledWith(1, [1, 2, 3])
    expect(ElMessage.success).toHaveBeenCalledWith('通用环境已更新')
    expect(wrapper.find('[data-testid="chat-general-env-count"]').text()).toBe('已选 3 台')
    const names = wrapper.find('[data-testid="chat-general-env-names"]').text()
    expect(names).toContain('通用机A')
    expect(names).toContain('通用机B')
    expect(names).toContain('通用机C')
  })

  it('取消勾选后提交剩余 env_ids；全部取消提交空数组', async () => {
    const state: ChatState = {
      draft: draftDto({ general_env_ids: [1, 2] }),
      envs: [
        makeEnv(1, '通用机A', '10.0.0.1', 'general'),
        makeEnv(2, '通用机B', '10.0.0.2', 'general'),
        makeEnv(3, '通用机C', '10.0.0.3', 'general'),
      ],
    }
    chatBindResponder(state)
    const wrapper = await mountChat(state)
    const dialog = await openGeneralDialog(wrapper)

    await dialog.find('[data-testid="chat-general-env-option-2"] input').setValue(false)
    await flushPromises()
    expect(bindDraftGeneralEnvs).toHaveBeenLastCalledWith(1, [1])
    expect(wrapper.find('[data-testid="chat-general-env-count"]').text()).toBe('已选 1 台')

    await dialog.find('[data-testid="chat-general-env-option-1"] input').setValue(false)
    await flushPromises()
    expect(bindDraftGeneralEnvs).toHaveBeenLastCalledWith(1, [])
    expect(ElMessage.success).toHaveBeenCalledWith('已解绑全部通用环境')
    expect(wrapper.find('[data-testid="chat-general-env-count"]').text()).toBe('未绑定')
    expect(wrapper.find('[data-testid="chat-general-env-names"]').exists()).toBe(false)
  })

  it('保存失败时回滚勾选并提示错误', async () => {
    const state: ChatState = {
      draft: draftDto({ general_env_ids: [1] }),
      envs: [makeEnv(1, '通用机A', '10.0.0.1', 'general'), makeEnv(2, '通用机B', '10.0.0.2', 'general')],
    }
    vi.mocked(bindDraftGeneralEnvs).mockRejectedValue(new Error('环境不存在'))
    const wrapper = await mountChat(state)
    const dialog = await openGeneralDialog(wrapper)

    const cb2 = dialog.find('[data-testid="chat-general-env-option-2"] input')
    await cb2.setValue(true)
    await flushPromises()

    expect(bindDraftGeneralEnvs).toHaveBeenCalledWith(1, [1, 2])
    expect((cb2.element as HTMLInputElement).checked).toBe(false)
    expect(wrapper.find('[data-testid="chat-general-env-count"]').text()).toBe('已选 1 台')
    expect(wrapper.find('[data-testid="chat-general-env-names"]').text()).toContain('通用机A')
    expect(wrapper.find('[data-testid="chat-general-env-names"]').text()).not.toContain('通用机B')
    const errors = vi.mocked(ElMessage.error).mock.calls.map((c) => String(c[0]))
    expect(errors.some((m) => m.includes('环境不存在'))).toBe(true)
    expect(ElMessage.success).not.toHaveBeenCalled()
  })

  it('保存中禁用复选框并防止并发重复提交', async () => {
    const state: ChatState = {
      draft: draftDto({ general_env_ids: [] }),
      envs: [makeEnv(1, '通用机A', '10.0.0.1', 'general'), makeEnv(2, '通用机B', '10.0.0.2', 'general')],
    }
    let resolveSave: (v: any) => void = () => {}
    const pending = new Promise<any>((resolve) => {
      resolveSave = resolve
    })
    vi.mocked(bindDraftGeneralEnvs).mockReturnValue(pending)
    const wrapper = await mountChat(state)
    const dialog = await openGeneralDialog(wrapper)

    const cb1 = dialog.find('[data-testid="chat-general-env-option-1"] input')
    const cb2 = dialog.find('[data-testid="chat-general-env-option-2"] input')
    await cb1.setValue(true)
    await flushPromises()

    expect(bindDraftGeneralEnvs).toHaveBeenCalledTimes(1)
    expect(bindDraftGeneralEnvs).toHaveBeenCalledWith(1, [1])
    expect(dialog.text()).toContain('保存中…')
    expect(cb1.attributes('disabled')).toBeDefined()
    expect(cb2.attributes('disabled')).toBeDefined()

    await cb2.trigger('change')
    await flushPromises()
    expect(bindDraftGeneralEnvs).toHaveBeenCalledTimes(1)

    resolveSave(draftDto({ general_env_ids: [1] }))
    await flushPromises()
    expect(dialog.text()).not.toContain('保存中…')
    expect(cb2.attributes('disabled')).toBeUndefined()
    expect(wrapper.find('[data-testid="chat-general-env-count"]').text()).toBe('已选 1 台')
  })

  it('没有通用环境时给出简短提示', async () => {
    const state: ChatState = {
      draft: draftDto(),
      envs: [makeEnv(2, '繁衍机B', '10.0.0.2', 'breeding'), makeEnv(4, '训练机D', '10.0.0.4', 'training')],
    }
    const wrapper = await mountChat(state)

    const empty = wrapper.find('[data-testid="chat-general-env-empty"]')
    expect(empty.exists()).toBe(true)
    expect(empty.text()).toContain('暂无「通用环境」类型的运行环境')
    expect(wrapper.find('[data-testid="chat-general-env-edit"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="chat-general-env-options"]').exists()).toBe(false)
  })
})