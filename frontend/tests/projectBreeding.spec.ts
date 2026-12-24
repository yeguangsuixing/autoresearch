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
  validateProjectContract: vi.fn(),
}))

vi.mock('element-plus/es/components/message/index', () => ({
  ElMessage: { success: vi.fn(), error: vi.fn(), warning: vi.fn() },
}))

vi.mock('element-plus/es/components/message-box/index', () => ({
  ElMessageBox: { confirm: vi.fn() },
}))

vi.mock('vue-router', () => ({
  useRoute: () => ({ params: { id: '1' } }),
  useRouter: () => ({ push: vi.fn() }),
}))

import { api, listTrainingEnvs } from '../src/api/client'
import { ElMessage } from 'element-plus/es/components/message/index'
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

const COMMAND =
  'python /opt/breed/run.py --input {input} --output {output} --blacklist {blacklist} --config {config}'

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
    dataset: {
      ver: 2,
      rows: [
        ['train', '音频', '/data/train', 1, 0, ''],
        ['val', '音频', '/data/val', 1, 0, ''],
      ],
    },
    dataset_version: 2,
    tests: [],
    brief: '',
    goals: [],
    env_id: 1,
    test_env_id: null,
    breed_env_ids: [1],
    breed_envs: [
      { id: 1, name: '训练机', host: '10.0.0.5', port: 22, username: 'trainer', remote_root: '/tmp/orbit', reference_dir: '/data/ref' },
    ],
    task_type: 'acoustic',
    task_type_label: '声学',
    ...overrides,
  }
}

function breedingConfig(overrides: Record<string, any> = {}): any {
  return {
    command: COMMAND,
    command_cwd: '',
    blacklist: { entries: ['噪声样本A', '噪声样本B'], paths: ['/remote/blacklist'] },
    quarantine_retention_days: 7,
    timeout_seconds: 86400,
    ...overrides,
  }
}

function task(overrides: Record<string, any> = {}): any {
  return {
    id: 1,
    project_id: 1,
    name: '繁衍-train',
    status: 'succeeded',
    source_path: '/data/train',
    output_dir: '/tmp/orbit/p1/breed/1/output',
    work_dir: '/tmp/orbit/p1/breed/1',
    env_id: 1,
    env_name: '训练机',
    category: '音频',
    weight: 1,
    params: {},
    is_registered: true,
    dataset_version: 3,
    summary: { kept: 100, rejected: 10, total: 110, stats: { a: 1 } },
    error: '',
    log_tail: 'breed done',
    exit_code: 0,
    created_at: '2026-12-24T00:00:00',
    started_at: '2026-12-24T00:00:01',
    finished_at: '2026-12-24T00:05:00',
    ...overrides,
  }
}

function breedRun(overrides: Record<string, any> = {}): any {
  return {
    id: 101,
    task_id: 1,
    env_id: 1,
    env_name: '训练机',
    status: 'succeeded',
    work_dir: '/tmp/orbit/p1/breed/1/env1',
    output_dir: '/tmp/orbit/p1/breed/1/env1/output',
    quarantine_dir: '/tmp/orbit/p1/breed/1/env1/quarantine',
    remote_pid: 1234,
    exit_code: 0,
    summary: { kept: 100, rejected: 10, total: 110 },
    error: '',
    log_tail: 'breed done',
    is_registered: true,
    dataset_version: 3,
    created_at: '2026-12-24T00:00:00',
    started_at: '2026-12-24T00:00:01',
    finished_at: '2026-12-24T00:05:00',
    ...overrides,
  }
}

function breedingEnv(overrides: Record<string, any> = {}): any {
  return {
    id: 1,
    name: '训练机',
    host: '10.0.0.5',
    username: 'trainer',
    port: 22,
    remote_root: '/tmp/orbit',
    running: 0,
    ...overrides,
  }
}

function breedingPayload(overrides: Record<string, any> = {}): any {
  return {
    config: breedingConfig(),
    tasks: [task()],
    can_manage: true,
    env_bound: true,
    envs: [breedingEnv()],
    env: breedingEnv(),
    ...overrides,
  }
}

const wrappers: any[] = []

function mountProject(projectData: any, breedingData: any | (() => any)) {
  vi.mocked(api.get).mockImplementation((url: string) => {
    if (url === `/projects/${projectData.id}`) return Promise.resolve(projectData)
    if (url === `/projects/${projectData.id}/breeding`) {
      const value = typeof breedingData === 'function' ? breedingData() : breedingData
      return Promise.resolve(value)
    }
    return Promise.reject(new Error('unexpected GET ' + url))
  })
  vi.mocked(listTrainingEnvs).mockResolvedValue({ items: [] } as any)
  const wrapper = mount(ProjectView, {
    global: {
      renderStubDefaultSlot: true,
      stubs,
    },
  })
  wrappers.push(wrapper)
  return wrapper
}

async function settleMicrotasks(times = 10) {
  for (let i = 0; i < times; i++) await Promise.resolve()
}

beforeEach(() => {
  vi.clearAllMocks()
})

afterEach(() => {
  for (const w of wrappers.splice(0)) w.unmount()
  vi.useRealTimers()
})

describe('ProjectView 数据繁衍', () => {
  it('加载后展示繁衍配置摘要与任务列表；点击繁衍配置按钮在弹窗中带出当前配置', async () => {
    const wrapper = mountProject(project(), breedingPayload())
    await flushPromises()

    expect(api.get).toHaveBeenCalledWith('/projects/1/breeding')
    expect(wrapper.find('[data-testid="project-breeding-section"]').text()).toContain('项目级黑名单会随任务传入工具')

    // 未打开弹窗前，配置表单不直接平铺在卡片里
    expect(wrapper.find('[data-testid="breeding-config-dialog"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="breeding-config"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="breeding-command"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="breeding-command-cwd"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="breeding-blacklist-entries"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="breeding-blacklist-paths"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="breeding-retention-days"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="breeding-timeout"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="breeding-save-config-btn"]').exists()).toBe(false)
    const openConfigBtn = wrapper.find('[data-testid="breeding-open-config-btn"]')
    expect(openConfigBtn.exists()).toBe(true)
    expect(openConfigBtn.text()).toContain('繁衍配置')
    expect(wrapper.find('[data-testid="breeding-config-summary"]').text()).toContain('繁衍命令：已配置')

    await openConfigBtn.trigger('click')
    expect(wrapper.find('[data-testid="breeding-config-dialog"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="breeding-config-dialog"]').text()).toContain('数据繁衍配置')
    expect((wrapper.find('[data-testid="breeding-command"]').element as HTMLTextAreaElement).value).toBe(COMMAND)
    expect((wrapper.find('[data-testid="breeding-command-cwd"]').element as HTMLInputElement).value).toBe('')
    expect((wrapper.find('[data-testid="breeding-blacklist-entries"]').element as HTMLTextAreaElement).value).toBe(
      '噪声样本A\n噪声样本B',
    )
    expect((wrapper.find('[data-testid="breeding-blacklist-paths"]').element as HTMLTextAreaElement).value).toBe(
      '/remote/blacklist',
    )
    expect((wrapper.find('[data-testid="breeding-retention-days"]').element as HTMLInputElement).value).toBe('7')
    expect((wrapper.find('[data-testid="breeding-timeout"]').element as HTMLInputElement).value).toBe('86400')
    expect(wrapper.find('[data-testid="breeding-env-badge"]').text()).toBe('已绑定 1 台繁衍环境')
    expect(wrapper.find('[data-testid="breeding-env-item-1"]').text()).toContain('训练机（进行中 0）')
    expect(wrapper.find('[data-testid="project-breed-env-section"]').exists()).toBe(true)

    const tasksText = wrapper.find('[data-testid="breeding-tasks"]').text()
    expect(tasksText).toContain('繁衍-train')
    expect(tasksText).toContain('已完成')
    expect(wrapper.find('[data-testid="breeding-task-env-1"]').text()).toContain('训练机')
    expect(tasksText).toContain('/data/train')
    expect(tasksText).toContain('/tmp/orbit/p1/breed/1/output')
    expect(wrapper.find('[data-testid="breeding-task-summary-1"]').text()).toBe('保留 100 · 过滤 10 · 总计 110')
    expect(wrapper.find('[data-testid="breeding-task-version-1"]').text()).toBe('已登记 D3')
    expect(wrapper.find('[data-testid="breeding-task-log-1"]').exists()).toBe(true)
  })

  it('保存配置调用 PUT 并转换为正确的 blacklist entries/paths；保存后启用新建任务', async () => {
    const initial = breedingPayload({
      config: breedingConfig({ command: '', blacklist: { entries: [], paths: [] }, quarantine_retention_days: 7, timeout_seconds: 86400 }),
    })
    const savedCfg = breedingConfig({
      command: 'python /opt/run.py --input {input} --output {output}',
      command_cwd: '/opt/breed',
      blacklist: { entries: ['噪声A', '噪声B'], paths: ['/remote/a', '/remote/b'] },
      quarantine_retention_days: 14,
      timeout_seconds: 3600,
    })
    vi.mocked(api.put).mockResolvedValue({ config: savedCfg })
    const wrapper = mountProject(project(), initial)
    await flushPromises()

    expect(wrapper.find('[data-testid="breeding-new-task-btn"]').attributes('disabled')).toBeDefined()
    expect(wrapper.find('[data-testid="breeding-command-missing"]').exists()).toBe(true)

    await wrapper.find('[data-testid="breeding-open-config-btn"]').trigger('click')
    await wrapper.find('[data-testid="breeding-command"]').setValue('  python /opt/run.py --input {input} --output {output}  ')
    await wrapper.find('[data-testid="breeding-command-cwd"]').setValue(' /opt/breed ')
    await wrapper
      .find('[data-testid="breeding-blacklist-entries"]')
      .setValue('  噪声A  \n\n 噪声B\n')
    await wrapper.find('[data-testid="breeding-blacklist-paths"]').setValue(' /remote/a \n\n/remote/b  ')
    await wrapper.find('[data-testid="breeding-retention-days"]').setValue('14')
    await wrapper.find('[data-testid="breeding-timeout"]').setValue('3600')
    await wrapper.find('[data-testid="breeding-save-config-btn"]').trigger('click')
    await flushPromises()

    expect(api.put).toHaveBeenCalledTimes(1)
    expect(api.put).toHaveBeenCalledWith('/projects/1/breeding/config', {
      command: 'python /opt/run.py --input {input} --output {output}',
      command_cwd: '/opt/breed',
      blacklist: { entries: ['噪声A', '噪声B'], paths: ['/remote/a', '/remote/b'] },
      quarantine_retention_days: 14,
      timeout_seconds: 3600,
    })
    expect(ElMessage.success).toHaveBeenCalledWith('数据繁衍配置已保存')
    expect(wrapper.find('[data-testid="breeding-config-error"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="breeding-config-dialog"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="breeding-command"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="breeding-config-summary"]').text()).toContain('繁衍命令：已配置')
    expect(wrapper.find('[data-testid="breeding-new-task-btn"]').attributes('disabled')).toBeUndefined()

    // 保存后再次打开弹窗，应带出刚保存的配置（而非旧草稿）
    await wrapper.find('[data-testid="breeding-open-config-btn"]').trigger('click')
    expect(wrapper.find('[data-testid="breeding-config-dialog"]').exists()).toBe(true)
    expect((wrapper.find('[data-testid="breeding-command"]').element as HTMLTextAreaElement).value).toBe(
      'python /opt/run.py --input {input} --output {output}',
    )
    expect((wrapper.find('[data-testid="breeding-command-cwd"]').element as HTMLInputElement).value).toBe('/opt/breed')
    expect((wrapper.find('[data-testid="breeding-retention-days"]').element as HTMLInputElement).value).toBe('14')
  })

  it('保存配置校验非负整数；后端失败展示错误并保持弹窗打开', async () => {
    const wrapper = mountProject(project(), breedingPayload())
    await flushPromises()

    await wrapper.find('[data-testid="breeding-open-config-btn"]').trigger('click')
    await wrapper.find('[data-testid="breeding-retention-days"]').setValue('-1')
    await wrapper.find('[data-testid="breeding-save-config-btn"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="breeding-config-error"]').text()).toContain('非负整数')
    expect(api.put).not.toHaveBeenCalled()
    expect(wrapper.find('[data-testid="breeding-config-dialog"]').exists()).toBe(true)

    await wrapper.find('[data-testid="breeding-retention-days"]').setValue('7')
    vi.mocked(api.put).mockRejectedValue(new Error('黑名单路径不能超过 600 个字符'))
    await wrapper.find('[data-testid="breeding-save-config-btn"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="breeding-config-error"]').text()).toContain('黑名单路径不能超过 600 个字符')
    expect(ElMessage.success).not.toHaveBeenCalled()
    expect(wrapper.find('[data-testid="breeding-save-config-btn"]').attributes('disabled')).toBeUndefined()
    expect(wrapper.find('[data-testid="breeding-config-dialog"]').exists()).toBe(true)

    // 关闭弹窗后错误清空，再次打开不残留旧错误
    await wrapper.find('[data-testid="breeding-config-cancel"]').trigger('click')
    expect(wrapper.find('[data-testid="breeding-config-dialog"]').exists()).toBe(false)
    await wrapper.find('[data-testid="breeding-open-config-btn"]').trigger('click')
    expect(wrapper.find('[data-testid="breeding-config-error"]').exists()).toBe(false)
  })

  it('未绑定繁衍环境时显示提示且新建任务按钮禁用；已绑定训练环境不等于已绑定繁衍环境', async () => {
    const wrapper = mountProject(
      project({ env_id: 1, breed_env_ids: [], breed_envs: [] }),
      breedingPayload({ env_bound: false, envs: [], env: null }),
    )
    await flushPromises()

    const missing = wrapper.find('[data-testid="breeding-env-missing"]')
    expect(missing.exists()).toBe(true)
    expect(missing.text()).toContain('需先在项目绑定繁衍环境后才能运行数据繁衍。')
    expect(wrapper.find('[data-testid="breeding-env-badge"]').text()).toBe('未绑定繁衍环境')
    expect(wrapper.find('[data-testid="breeding-new-task-btn"]').attributes('disabled')).toBeDefined()
    // 数据繁衍面板不再出现“训练环境”字样
    expect(wrapper.find('[data-testid="project-breeding-section"]').text()).not.toContain('训练环境')
  })

  it('多台繁衍环境时新建任务弹窗默认全选复选框，取消勾选后 env_ids 正确', async () => {
    vi.mocked(api.post).mockResolvedValue(
      task({ id: 11, name: '繁衍-指定环境', status: 'running', env_id: 2, env_name: '繁衍机B' }),
    )
    const envs = [
      breedingEnv({ id: 1, name: '繁衍机A', host: '10.0.0.5', running: 2 }),
      breedingEnv({ id: 2, name: '繁衍机B', host: '10.0.0.6', running: 0 }),
    ]
    const wrapper = mountProject(
      project({ breed_env_ids: [1, 2], breed_envs: envs.map((e) => ({ id: e.id, name: e.name, host: e.host, port: e.port, username: e.username, remote_root: e.remote_root, reference_dir: '/data/ref' })) }),
      breedingPayload({ envs, env: envs[0] }),
    )
    await flushPromises()

    expect(wrapper.find('[data-testid="breeding-env-badge"]').text()).toBe('已绑定 2 台繁衍环境')
    expect(wrapper.find('[data-testid="breeding-env-item-1"]').text()).toContain('繁衍机A（进行中 2）')
    expect(wrapper.find('[data-testid="breeding-env-item-2"]').text()).toContain('繁衍机B（进行中 0）')

    await wrapper.find('[data-testid="breeding-new-task-btn"]').trigger('click')
    const options = wrapper.find('[data-testid="breeding-env-options"]')
    expect(options.exists()).toBe(true)
    expect(wrapper.find('[data-testid="breeding-env-select"]').exists()).toBe(false)
    const cb1 = wrapper.find('[data-testid="breeding-env-checkbox-1"]')
    const cb2 = wrapper.find('[data-testid="breeding-env-checkbox-2"]')
    expect((cb1.element as HTMLInputElement).checked).toBe(true)
    expect((cb2.element as HTMLInputElement).checked).toBe(true)
    const optionTexts = options.findAll('label').map((l) => l.text())
    expect(optionTexts.some((t) => t.includes('繁衍机A') && t.includes('10.0.0.5') && t.includes('2'))).toBe(true)
    expect(optionTexts.some((t) => t.includes('繁衍机B') && t.includes('10.0.0.6') && t.includes('0'))).toBe(true)

    // 取消勾选繁衍机A，只保留繁衍机B
    await cb1.setValue(false)
    await wrapper.find('[data-testid="breeding-source-select"]').setValue('/data/train')
    await wrapper.find('[data-testid="breeding-task-name"]').setValue('繁衍-指定环境')
    await wrapper.find('[data-testid="breeding-create-task-btn"]').trigger('click')
    await flushPromises()

    expect(api.post).toHaveBeenCalledWith('/projects/1/breeding/tasks', {
      source_path: '/data/train',
      name: '繁衍-指定环境',
      weight: 1,
      params: {},
      env_ids: [2],
    })
    const body = vi.mocked(api.post).mock.calls[0][1] as any
    expect(Array.isArray(body.env_ids)).toBe(true)
    expect(body).not.toHaveProperty('env_id')
  })

  it('新建任务弹窗默认勾选全部繁衍环境；取消中间一台后 env_ids 按环境绑定顺序提交', async () => {
    vi.mocked(api.post).mockResolvedValue(task({ id: 12, name: '繁衍-多环境', status: 'running' }))
    const envs = [
      breedingEnv({ id: 1, name: '繁衍机A', host: '10.0.0.5' }),
      breedingEnv({ id: 2, name: '繁衍机B', host: '10.0.0.6' }),
      breedingEnv({ id: 3, name: '繁衍机C', host: '10.0.0.7' }),
    ]
    const wrapper = mountProject(
      project({ breed_env_ids: [1, 2, 3] }),
      breedingPayload({ envs, env: envs[0] }),
    )
    await flushPromises()

    await wrapper.find('[data-testid="breeding-new-task-btn"]').trigger('click')
    for (const id of [1, 2, 3]) {
      expect((wrapper.find(`[data-testid="breeding-env-checkbox-${id}"]`).element as HTMLInputElement).checked).toBe(true)
    }
    // 取消繁衍机B，再重新勾选繁衍机B；顺序仍按 breeding.envs 稳定输出
    await wrapper.find('[data-testid="breeding-env-checkbox-2"]').setValue(false)
    await wrapper.find('[data-testid="breeding-env-checkbox-2"]').setValue(true)
    await wrapper.find('[data-testid="breeding-source-select"]').setValue('/data/train')
    await wrapper.find('[data-testid="breeding-create-task-btn"]').trigger('click')
    await flushPromises()

    expect(api.post).toHaveBeenCalledWith('/projects/1/breeding/tasks', {
      source_path: '/data/train',
      weight: 1,
      params: {},
      env_ids: [1, 2, 3],
    })
  })

  it('全部取消勾选繁衍环境时禁止提交并提示至少选择一个繁衍环境', async () => {
    const envs = [
      breedingEnv({ id: 1, name: '繁衍机A', host: '10.0.0.5' }),
      breedingEnv({ id: 2, name: '繁衍机B', host: '10.0.0.6' }),
    ]
    const wrapper = mountProject(project({ breed_env_ids: [1, 2] }), breedingPayload({ envs, env: envs[0] }))
    await flushPromises()

    await wrapper.find('[data-testid="breeding-new-task-btn"]').trigger('click')
    await wrapper.find('[data-testid="breeding-env-clear-all"]').trigger('click')
    expect((wrapper.find('[data-testid="breeding-env-checkbox-1"]').element as HTMLInputElement).checked).toBe(false)
    expect((wrapper.find('[data-testid="breeding-env-checkbox-2"]').element as HTMLInputElement).checked).toBe(false)

    await wrapper.find('[data-testid="breeding-source-select"]').setValue('/data/train')
    await wrapper.find('[data-testid="breeding-create-task-btn"]').trigger('click')
    await flushPromises()

    expect(api.post).not.toHaveBeenCalled()
    expect(wrapper.find('[data-testid="breeding-create-error"]').text()).toContain('请至少选择一个繁衍环境')
    expect(wrapper.find('[data-testid="breeding-create-task-btn"]').exists()).toBe(true)

    // 点击“全选”恢复全部勾选
    await wrapper.find('[data-testid="breeding-env-select-all"]').trigger('click')
    expect((wrapper.find('[data-testid="breeding-env-checkbox-1"]').element as HTMLInputElement).checked).toBe(true)
    expect((wrapper.find('[data-testid="breeding-env-checkbox-2"]').element as HTMLInputElement).checked).toBe(true)
  })

  it('打开新建任务弹窗，选择源/填写名称/权重/params 后 POST body 正确', async () => {
    let current = breedingPayload()
    vi.mocked(api.post).mockImplementation(async (_url: string, body: any) => {
      const created = task({
        id: 8,
        name: body.name,
        status: 'running',
        source_path: body.source_path,
        output_dir: '',
        is_registered: false,
        dataset_version: null,
        summary: null,
        exit_code: null,
        params: body.params,
        weight: body.weight,
      })
      current = breedingPayload({ tasks: [created, task()] })
      return created
    })
    const wrapper = mountProject(project(), () => current)
    await flushPromises()

    await wrapper.find('[data-testid="breeding-new-task-btn"]').trigger('click')
    expect(wrapper.find('[data-testid="breeding-create-task-btn"]').exists()).toBe(true)
    const options = wrapper
      .find('[data-testid="breeding-source-select"]')
      .findAll('option')
      .map((o) => o.text())
    expect(options.some((t) => t.includes('train') && t.includes('音频') && t.includes('/data/train'))).toBe(true)

    await wrapper.find('[data-testid="breeding-source-select"]').setValue('/data/train')
    await wrapper.find('[data-testid="breeding-task-name"]').setValue('繁衍-音频')
    await wrapper.find('[data-testid="breeding-weight"]').setValue('2.5')
    await wrapper.find('[data-testid="breeding-task-params"]').setValue('{"seed": 7, "lang": "zh"}')
    await wrapper.find('[data-testid="breeding-create-task-btn"]').trigger('click')
    await flushPromises()

    expect(api.post).toHaveBeenCalledTimes(1)
    expect(api.post).toHaveBeenCalledWith('/projects/1/breeding/tasks', {
      source_path: '/data/train',
      name: '繁衍-音频',
      weight: 2.5,
      params: { seed: 7, lang: 'zh' },
      env_ids: [1],
    })
    expect(vi.mocked(api.post).mock.calls[0][1] as any).not.toHaveProperty('env_id')
    expect(ElMessage.success).toHaveBeenCalledWith('已创建数据繁衍任务')
    expect(wrapper.find('[data-testid="breeding-create-task-btn"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="breeding-tasks"]').text()).toContain('繁衍-音频')
  })

  it('支持自定义目录（优先于下拉）且留空 params 为 {}、名称留空不传', async () => {
    vi.mocked(api.post).mockResolvedValue(task({ id: 9, name: '繁衍-custom', status: 'running', is_registered: false, dataset_version: null, summary: null }))
    const wrapper = mountProject(project(), breedingPayload())
    await flushPromises()

    await wrapper.find('[data-testid="breeding-new-task-btn"]').trigger('click')
    await wrapper.find('[data-testid="breeding-source-select"]').setValue('/data/train')
    await wrapper.find('[data-testid="breeding-source-custom"]').setValue('  /data/custom  ')
    await wrapper.find('[data-testid="breeding-create-task-btn"]').trigger('click')
    await flushPromises()

    expect(api.post).toHaveBeenCalledWith('/projects/1/breeding/tasks', {
      source_path: '/data/custom',
      weight: 1,
      params: {},
      env_ids: [1],
    })
    const body = vi.mocked(api.post).mock.calls[0][1] as any
    expect(body).not.toHaveProperty('name')
  })

  it('兼容对象形式的 dataset.rows 数据源', async () => {
    const p = project({
      dataset: {
        ver: 2,
        rows: [
          { name: '对象行', category: '音频', path: '/data/obj', weight: 1, source: 0, note: '' },
          ['数组行', '音频', '/data/arr', 1, 0, ''],
        ],
      },
    })
    const wrapper = mountProject(p, breedingPayload())
    await flushPromises()
    await wrapper.find('[data-testid="breeding-new-task-btn"]').trigger('click')
    const options = wrapper.find('[data-testid="breeding-source-select"]').findAll('option')
    const texts = options.map((o) => o.text())
    expect(texts.some((t) => t.includes('对象行') && t.includes('/data/obj'))).toBe(true)
    expect(texts.some((t) => t.includes('数组行') && t.includes('/data/arr'))).toBe(true)
  })

  it('创建失败时弹窗保持打开并显示错误', async () => {
    vi.mocked(api.post).mockRejectedValue(new Error('项目未绑定训练环境，请先绑定运行环境后再启动数据繁衍'))
    const wrapper = mountProject(project(), breedingPayload())
    await flushPromises()

    await wrapper.find('[data-testid="breeding-new-task-btn"]').trigger('click')
    await wrapper.find('[data-testid="breeding-source-select"]').setValue('/data/train')
    await wrapper.find('[data-testid="breeding-task-name"]').setValue('繁衍-失败')
    await wrapper.find('[data-testid="breeding-create-task-btn"]').trigger('click')
    await flushPromises()

    expect(wrapper.find('[data-testid="breeding-create-error"]').text()).toContain('项目未绑定训练环境')
    expect(wrapper.find('[data-testid="breeding-create-task-btn"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="breeding-create-task-btn"]').attributes('disabled')).toBeUndefined()
    expect(ElMessage.success).not.toHaveBeenCalled()
  })

  it('运行中任务每 3 秒自动轮询，成功后展示已登记 D 版本并停止轮询', async () => {
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] })
    let breedingCalls = 0
    vi.mocked(api.get).mockImplementation((url: string) => {
      if (url === '/projects/1') return Promise.resolve(project())
      if (url === '/projects/1/breeding') {
        breedingCalls += 1
        if (breedingCalls === 1) {
          return Promise.resolve(
            breedingPayload({
              tasks: [
                task({
                  status: 'running',
                  output_dir: '',
                  is_registered: false,
                  dataset_version: null,
                  summary: null,
                  exit_code: null,
                }),
              ],
            }),
          )
        }
        return Promise.resolve(breedingPayload())
      }
      return Promise.reject(new Error('unexpected GET ' + url))
    })
    vi.mocked(listTrainingEnvs).mockResolvedValue({ items: [] } as any)
    const wrapper = mount(ProjectView, { global: { renderStubDefaultSlot: true, stubs } })
    wrappers.push(wrapper)

    await vi.advanceTimersByTimeAsync(0)
    await settleMicrotasks()
    expect(breedingCalls).toBe(1)
    expect(wrapper.find('[data-testid="breeding-tasks"]').text()).toContain('运行中')
    expect(wrapper.find('[data-testid="breeding-task-version-1"]').exists()).toBe(false)

    await vi.advanceTimersByTimeAsync(3000)
    await settleMicrotasks()
    expect(breedingCalls).toBe(2)
    expect(wrapper.find('[data-testid="breeding-tasks"]').text()).toContain('已完成')
    expect(wrapper.find('[data-testid="breeding-task-version-1"]').text()).toBe('已登记 D3')

    await vi.advanceTimersByTimeAsync(9000)
    await settleMicrotasks()
    expect(breedingCalls).toBe(2)
  })

  it('轮询请求未结束时跳过不并发，组件卸载后清理定时器', async () => {
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] })
    let breedingCalls = 0
    let resolvePending: (v: any) => void = () => {}
    const pending = new Promise<any>((resolve) => {
      resolvePending = resolve
    })
    const runningPayload = () =>
      breedingPayload({
        tasks: [
          task({
            status: 'running',
            output_dir: '',
            is_registered: false,
            dataset_version: null,
            summary: null,
            exit_code: null,
          }),
        ],
      })
    vi.mocked(api.get).mockImplementation((url: string) => {
      if (url === '/projects/1') return Promise.resolve(project())
      if (url === '/projects/1/breeding') {
        breedingCalls += 1
        if (breedingCalls === 1) return Promise.resolve(runningPayload())
        if (breedingCalls === 2) return pending
        return Promise.resolve(runningPayload())
      }
      return Promise.reject(new Error('unexpected GET ' + url))
    })
    vi.mocked(listTrainingEnvs).mockResolvedValue({ items: [] } as any)
    const wrapper = mount(ProjectView, { global: { renderStubDefaultSlot: true, stubs } })
    wrappers.push(wrapper)

    await vi.advanceTimersByTimeAsync(0)
    await settleMicrotasks()
    expect(breedingCalls).toBe(1)

    await vi.advanceTimersByTimeAsync(3000)
    await settleMicrotasks()
    expect(breedingCalls).toBe(2)

    await vi.advanceTimersByTimeAsync(3000)
    await settleMicrotasks()
    expect(breedingCalls).toBe(2)

    resolvePending(runningPayload())
    await settleMicrotasks()
    expect(wrapper.find('[data-testid="breeding-tasks"]').text()).toContain('运行中')

    wrapper.unmount()
    const idx = wrappers.indexOf(wrapper)
    if (idx >= 0) wrappers.splice(idx, 1)
    await vi.advanceTimersByTimeAsync(9000)
    await settleMicrotasks()
    expect(breedingCalls).toBe(2)
  })

  it('取消运行中任务调用 cancel 接口并刷新列表', async () => {
    let current = breedingPayload({
      tasks: [
        task({
          id: 5,
          name: '繁衍-运行中',
          status: 'running',
          output_dir: '',
          is_registered: false,
          dataset_version: null,
          summary: null,
          exit_code: null,
        }),
      ],
    })
    vi.mocked(api.post).mockImplementation(async (url: string) => {
      const cancelled = task({
        id: 5,
        name: '繁衍-运行中',
        status: 'cancelled',
        output_dir: '',
        is_registered: false,
        dataset_version: null,
        summary: null,
        exit_code: null,
      })
      if (url === '/projects/1/breeding/tasks/5/cancel') {
        current = breedingPayload({ tasks: [cancelled] })
      }
      return cancelled
    })
    const wrapper = mountProject(project(), () => current)
    await flushPromises()

    expect(wrapper.find('[data-testid="breeding-tasks"]').text()).toContain('运行中')
    const cancelBtn = wrapper.find('[data-testid="breeding-cancel-btn"]')
    expect(cancelBtn.exists()).toBe(true)
    await cancelBtn.trigger('click')
    await flushPromises()

    expect(api.post).toHaveBeenCalledWith('/projects/1/breeding/tasks/5/cancel')
    expect(ElMessage.success).toHaveBeenCalledWith('已取消数据繁衍任务')
    expect(wrapper.find('[data-testid="breeding-tasks"]').text()).toContain('已取消')
    expect(wrapper.find('[data-testid="breeding-cancel-btn"]').exists()).toBe(false)
  })

  it('任务列表显示执行环境：优先 env_name，其次按 env_id 匹配繁衍环境，最后回退环境 #id', async () => {
    const envs = [breedingEnv({ id: 2, name: '繁衍机B' })]
    const wrapper = mountProject(
      project({ breed_env_ids: [2] }),
      breedingPayload({
        envs,
        tasks: [
          task({ id: 21, name: '有 env_name', env_id: 2, env_name: '后端返回名' }),
          task({ id: 22, name: '无 env_name', env_id: 2, env_name: '' }),
          task({ id: 23, name: '未知环境', env_id: 99, env_name: '' }),
        ],
      }),
    )
    await flushPromises()

    expect(wrapper.find('[data-testid="breeding-task-env-21"]').text()).toContain('后端返回名')
    expect(wrapper.find('[data-testid="breeding-task-env-22"]').text()).toContain('繁衍机B')
    expect(wrapper.find('[data-testid="breeding-task-env-23"]').text()).toContain('环境 #99')
  })

  it('多环境任务展示 partial 状态、各 run 明细与多个输出目录', async () => {
    const multi = task({
      id: 31,
      name: '繁衍-多环境',
      status: 'partial',
      env_id: 1,
      env_name: '繁衍机A',
      env_ids: [1, 2],
      env_names: ['繁衍机A', '繁衍机B'],
      output_dirs: ['/tmp/orbit/p1/breed/31/a/output', '/tmp/orbit/p1/breed/31/b/output'],
      runs: [
        breedRun({
          id: 311,
          task_id: 31,
          env_id: 1,
          env_name: '繁衍机A',
          status: 'succeeded',
          output_dir: '/tmp/orbit/p1/breed/31/a/output',
          summary: { kept: 80, rejected: 5, total: 85 },
          log_tail: 'env A done',
          is_registered: true,
          dataset_version: 4,
        }),
        breedRun({
          id: 312,
          task_id: 31,
          env_id: 2,
          env_name: '繁衍机B',
          status: 'failed',
          output_dir: '',
          summary: { kept: 0, rejected: 3, total: 3 },
          error: '命令退出码 1',
          log_tail: 'env B boom',
          is_registered: false,
          dataset_version: null,
          exit_code: 1,
        }),
      ],
      summary: { kept: 80, rejected: 8, total: 88 },
      is_registered: true,
      dataset_version: 4,
      error: '1 个繁衍环境执行失败',
    })
    const envs = [
      breedingEnv({ id: 1, name: '繁衍机A', host: '10.0.0.5' }),
      breedingEnv({ id: 2, name: '繁衍机B', host: '10.0.0.6' }),
    ]
    const wrapper = mountProject(project({ breed_env_ids: [1, 2] }), breedingPayload({ envs, env: envs[0], tasks: [multi] }))
    await flushPromises()

    const status = wrapper.find('[data-testid="breeding-task-status-31"]')
    expect(status.text()).toBe('部分成功')
    expect(status.classes()).toContain('is-partial')
    expect(wrapper.find('[data-testid="breeding-task-env-31"]').text()).toContain('繁衍机A、繁衍机B')
    expect(wrapper.find('[data-testid="breeding-task-version-31"]').text()).toBe('已登记 D4')
    expect(wrapper.find('[data-testid="breeding-task-summary-31"]').text()).toBe('保留 80 · 过滤 8 · 总计 88')
    expect(wrapper.find('[data-testid="breeding-task-error-31"]').text()).toContain('1 个繁衍环境执行失败')

    const runs = wrapper.find('[data-testid="breeding-task-runs"]')
    expect(runs.exists()).toBe(true)
    expect(wrapper.find('[data-testid="breeding-task-run-311"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="breeding-task-run-312"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="breeding-task-run-311"]').text()).toContain('繁衍机A')
    expect(wrapper.find('[data-testid="breeding-run-status-311"]').text()).toBe('已完成')
    expect(wrapper.find('[data-testid="breeding-run-output-311"]').text()).toBe('/tmp/orbit/p1/breed/31/a/output')
    expect(wrapper.find('[data-testid="breeding-run-summary-311"]').text()).toBe('保留 80 · 过滤 5 · 总计 85')
    expect(wrapper.find('[data-testid="breeding-run-log-311"]').text()).toContain('env A done')
    expect(wrapper.find('[data-testid="breeding-run-version-311"]').text()).toBe('已登记 D4')

    expect(wrapper.find('[data-testid="breeding-task-run-312"]').text()).toContain('繁衍机B')
    expect(wrapper.find('[data-testid="breeding-run-status-312"]').text()).toBe('失败')
    expect(wrapper.find('[data-testid="breeding-run-output-312"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="breeding-run-summary-312"]').text()).toBe('保留 0 · 过滤 3 · 总计 3')
    expect(wrapper.find('[data-testid="breeding-run-error-312"]').text()).toBe('命令退出码 1')
    expect(wrapper.find('[data-testid="breeding-run-log-312"]').text()).toContain('env B boom')
    expect(wrapper.find('[data-testid="breeding-run-version-312"]').exists()).toBe(false)

    const outputs = wrapper.find('[data-testid="breeding-task-outputs"]')
    expect(outputs.exists()).toBe(true)
    expect(outputs.text()).toContain('/tmp/orbit/p1/breed/31/a/output')
    expect(outputs.text()).toContain('/tmp/orbit/p1/breed/31/b/output')
  })

  it('多环境任务轮询：部分 run 先成功另一 run 仍运行，最终 partial 停止轮询', async () => {
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] })
    let breedingCalls = 0
    const envs = [
      breedingEnv({ id: 1, name: '繁衍机A', host: '10.0.0.5' }),
      breedingEnv({ id: 2, name: '繁衍机B', host: '10.0.0.6' }),
    ]
    const payloadFor = (stage: number) =>
      breedingPayload({
        envs,
        env: envs[0],
        tasks: [
          task({
            id: 41,
            name: '繁衍-轮询多环境',
            status: stage === 1 ? 'running' : 'partial',
            env_id: 1,
            env_name: '繁衍机A',
            env_ids: [1, 2],
            env_names: ['繁衍机A', '繁衍机B'],
            output_dir: '/out/a',
            output_dirs: stage === 1 ? ['/out/a'] : ['/out/a', '/out/b'],
            runs: [
              breedRun({
                id: 411,
                task_id: 41,
                env_id: 1,
                env_name: '繁衍机A',
                status: 'succeeded',
                output_dir: '/out/a',
                summary: { kept: 50, rejected: 2, total: 52 },
              }),
              breedRun({
                id: 412,
                task_id: 41,
                env_id: 2,
                env_name: '繁衍机B',
                status: stage === 1 ? 'running' : 'succeeded',
                output_dir: stage === 1 ? '' : '/out/b',
                summary: stage === 1 ? null : { kept: 40, rejected: 1, total: 41 },
                error: stage === 1 ? '' : '',
                log_tail: stage === 1 ? 'running...' : 'done',
                is_registered: stage !== 1,
                dataset_version: stage === 1 ? null : 5,
                exit_code: stage === 1 ? null : 0,
              }),
            ],
            summary: stage === 1 ? { kept: 50, rejected: 2, total: 52 } : { kept: 90, rejected: 3, total: 93 },
            is_registered: stage !== 1,
            dataset_version: stage === 1 ? null : 5,
            error: stage === 1 ? '' : '1 个繁衍环境未产生输出',
            exit_code: stage === 1 ? null : 1,
          }),
        ],
      })
    vi.mocked(api.get).mockImplementation((url: string) => {
      if (url === '/projects/1') return Promise.resolve(project({ breed_env_ids: [1, 2] }))
      if (url === '/projects/1/breeding') {
        breedingCalls += 1
        return Promise.resolve(payloadFor(breedingCalls))
      }
      return Promise.reject(new Error('unexpected GET ' + url))
    })
    vi.mocked(listTrainingEnvs).mockResolvedValue({ items: [] } as any)
    const wrapper = mount(ProjectView, { global: { renderStubDefaultSlot: true, stubs } })
    wrappers.push(wrapper)

    await vi.advanceTimersByTimeAsync(0)
    await settleMicrotasks()
    expect(breedingCalls).toBe(1)
    expect(wrapper.find('[data-testid="breeding-task-status-41"]').text()).toBe('运行中')
    expect(wrapper.find('[data-testid="breeding-run-status-411"]').text()).toBe('已完成')
    expect(wrapper.find('[data-testid="breeding-run-status-412"]').text()).toBe('运行中')
    expect(wrapper.find('[data-testid="breeding-run-output-412"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="breeding-task-version-41"]').exists()).toBe(false)
    // 仍处于 running，取消按钮可见
    expect(wrapper.find('[data-testid="breeding-cancel-btn"]').exists()).toBe(true)

    await vi.advanceTimersByTimeAsync(3000)
    await settleMicrotasks()
    expect(breedingCalls).toBe(2)
    expect(wrapper.find('[data-testid="breeding-task-status-41"]').text()).toBe('部分成功')
    expect(wrapper.find('[data-testid="breeding-run-status-412"]').text()).toBe('已完成')
    expect(wrapper.find('[data-testid="breeding-run-output-412"]').text()).toBe('/out/b')
    const outputs = wrapper.find('[data-testid="breeding-task-outputs"]')
    expect(outputs.text()).toContain('/out/a')
    expect(outputs.text()).toContain('/out/b')
    expect(wrapper.find('[data-testid="breeding-task-version-41"]').text()).toBe('已登记 D5')
    expect(wrapper.find('[data-testid="breeding-cancel-btn"]').exists()).toBe(false)

    await vi.advanceTimersByTimeAsync(9000)
    await settleMicrotasks()
    expect(breedingCalls).toBe(2)
  })

  it('兼容旧响应：任务缺少 runs/env_ids/output_dirs 时按单环境视图展示不报错', async () => {
    const legacy = task({
      id: 51,
      name: '繁衍-旧响应',
      status: 'succeeded',
      env_id: 1,
      env_name: '训练机',
      output_dir: '/legacy/out',
    })
    delete legacy.runs
    delete legacy.env_ids
    delete legacy.env_names
    delete legacy.output_dirs
    const wrapper = mountProject(project(), breedingPayload({ tasks: [legacy] }))
    await flushPromises()

    expect(wrapper.find('[data-testid="breeding-task-51"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="breeding-task-status-51"]').text()).toBe('已完成')
    expect(wrapper.find('[data-testid="breeding-task-env-51"]').text()).toContain('训练机')
    expect(wrapper.find('[data-testid="breeding-task-runs"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="breeding-task-outputs"]').text()).toContain('/legacy/out')
    expect(wrapper.find('[data-testid="breeding-task-summary-51"]').text()).toBe('保留 100 · 过滤 10 · 总计 110')
  })

  it('取消多环境运行中任务调用 cancel 接口并刷新各 run 状态', async () => {
    const running = task({
      id: 61,
      name: '繁衍-多环境运行中',
      status: 'running',
      env_id: 1,
      env_name: '繁衍机A',
      env_ids: [1, 2],
      env_names: ['繁衍机A', '繁衍机B'],
      output_dir: '',
      output_dirs: [],
      runs: [
        breedRun({ id: 611, task_id: 61, env_id: 1, env_name: '繁衍机A', status: 'running', output_dir: '', is_registered: false, dataset_version: null }),
        breedRun({ id: 612, task_id: 61, env_id: 2, env_name: '繁衍机B', status: 'pending', output_dir: '', is_registered: false, dataset_version: null }),
      ],
      summary: null,
      is_registered: false,
      dataset_version: null,
      exit_code: null,
    })
    const cancelled = task({
      ...running,
      status: 'cancelled',
      runs: [
        breedRun({ id: 611, task_id: 61, env_id: 1, env_name: '繁衍机A', status: 'cancelled', output_dir: '', is_registered: false, dataset_version: null }),
        breedRun({ id: 612, task_id: 61, env_id: 2, env_name: '繁衍机B', status: 'cancelled', output_dir: '', is_registered: false, dataset_version: null }),
      ],
    })
    let current = breedingPayload({
      envs: [breedingEnv({ id: 1, name: '繁衍机A' }), breedingEnv({ id: 2, name: '繁衍机B' })],
      tasks: [running],
    })
    vi.mocked(api.post).mockImplementation(async (url: string) => {
      if (url === '/projects/1/breeding/tasks/61/cancel') {
        current = breedingPayload({ envs: [breedingEnv({ id: 1, name: '繁衍机A' }), breedingEnv({ id: 2, name: '繁衍机B' })], tasks: [cancelled] })
      }
      return cancelled
    })
    const wrapper = mountProject(project({ breed_env_ids: [1, 2] }), () => current)
    await flushPromises()

    expect(wrapper.find('[data-testid="breeding-task-status-61"]').text()).toBe('运行中')
    expect(wrapper.find('[data-testid="breeding-run-status-611"]').text()).toBe('运行中')
    expect(wrapper.find('[data-testid="breeding-run-status-612"]').text()).toBe('排队中')
    const cancelBtn = wrapper.find('[data-testid="breeding-cancel-btn"]')
    expect(cancelBtn.exists()).toBe(true)
    await cancelBtn.trigger('click')
    await flushPromises()

    expect(api.post).toHaveBeenCalledWith('/projects/1/breeding/tasks/61/cancel')
    expect(ElMessage.success).toHaveBeenCalledWith('已取消数据繁衍任务')
    expect(wrapper.find('[data-testid="breeding-task-status-61"]').text()).toBe('已取消')
    expect(wrapper.find('[data-testid="breeding-run-status-611"]').text()).toBe('已取消')
    expect(wrapper.find('[data-testid="breeding-run-status-612"]').text()).toBe('已取消')
    expect(wrapper.find('[data-testid="breeding-cancel-btn"]').exists()).toBe(false)
  })

  it('can_manage=false 时不显示可编辑配置、新建按钮与取消按钮，仅保留任务列表', async () => {
    const wrapper = mountProject(
      project({ mine: false }),
      breedingPayload({
        can_manage: false,
        config: breedingConfig({ command: '' }),
        tasks: [task()],
      }),
    )
    await flushPromises()

    expect(wrapper.find('[data-testid="breeding-open-config-btn"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="breeding-config-dialog"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="breeding-config"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="breeding-config-summary"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="breeding-command"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="breeding-command-cwd"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="breeding-blacklist-entries"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="breeding-save-config-btn"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="breeding-new-task-btn"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="breeding-cancel-btn"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="breeding-readonly-note"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="breeding-tasks"]').text()).toContain('繁衍-train')
  })

  it('加载数据繁衍信息失败时显示错误提示', async () => {
    vi.mocked(api.get).mockImplementation((url: string) => {
      if (url === '/projects/1') return Promise.resolve(project())
      if (url === '/projects/1/breeding') return Promise.reject(new Error('数据繁衍接口不可用'))
      return Promise.reject(new Error('unexpected GET ' + url))
    })
    vi.mocked(listTrainingEnvs).mockResolvedValue({ items: [] } as any)
    const wrapper = mount(ProjectView, { global: { renderStubDefaultSlot: true, stubs } })
    wrappers.push(wrapper)
    await flushPromises()

    const err = wrapper.find('[data-testid="breeding-error"]')
    expect(err.exists()).toBe(true)
    expect(err.text()).toContain('数据繁衍接口不可用')
  })
})
