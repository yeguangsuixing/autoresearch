import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { defineComponent, h } from 'vue'

vi.mock('../src/api/client', () => ({
  api: { get: vi.fn(), post: vi.fn(), put: vi.fn(), patch: vi.fn(), del: vi.fn() },
  bindProjectEnv: vi.fn(),
  bindProjectTestEnv: vi.fn(),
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

function breedingPayload(overrides: Record<string, any> = {}): any {
  return {
    config: breedingConfig(),
    tasks: [task()],
    can_manage: true,
    env_bound: true,
    env: { id: 1, name: '训练机', host: '10.0.0.5', remote_root: '/tmp/orbit' },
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
  it('加载后展示繁衍配置与任务列表', async () => {
    const wrapper = mountProject(project(), breedingPayload())
    await flushPromises()

    expect(api.get).toHaveBeenCalledWith('/projects/1/breeding')
    expect(wrapper.find('[data-testid="project-breeding-section"]').text()).toContain('项目级黑名单会随任务传入工具')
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
    expect(wrapper.find('[data-testid="breeding-env-badge"]').text()).toContain('训练机')

    const tasksText = wrapper.find('[data-testid="breeding-tasks"]').text()
    expect(tasksText).toContain('繁衍-train')
    expect(tasksText).toContain('已完成')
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
    expect(wrapper.find('[data-testid="breeding-new-task-btn"]').attributes('disabled')).toBeUndefined()
  })

  it('保存配置校验非负整数；后端失败展示错误', async () => {
    const wrapper = mountProject(project(), breedingPayload())
    await flushPromises()

    await wrapper.find('[data-testid="breeding-retention-days"]').setValue('-1')
    await wrapper.find('[data-testid="breeding-save-config-btn"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="breeding-config-error"]').text()).toContain('非负整数')
    expect(api.put).not.toHaveBeenCalled()

    await wrapper.find('[data-testid="breeding-retention-days"]').setValue('7')
    vi.mocked(api.put).mockRejectedValue(new Error('黑名单路径不能超过 600 个字符'))
    await wrapper.find('[data-testid="breeding-save-config-btn"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="breeding-config-error"]').text()).toContain('黑名单路径不能超过 600 个字符')
    expect(ElMessage.success).not.toHaveBeenCalled()
    expect(wrapper.find('[data-testid="breeding-save-config-btn"]').attributes('disabled')).toBeUndefined()
  })

  it('未绑定环境时显示提示且新建任务按钮禁用', async () => {
    const wrapper = mountProject(project({ env_id: null }), breedingPayload({ env_bound: false, env: null }))
    await flushPromises()

    const missing = wrapper.find('[data-testid="breeding-env-missing"]')
    expect(missing.exists()).toBe(true)
    expect(missing.text()).toContain('需先在项目绑定训练环境（真实训练模式）后才能运行数据繁衍')
    expect(wrapper.find('[data-testid="breeding-new-task-btn"]').attributes('disabled')).toBeDefined()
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
    })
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

    expect(wrapper.find('[data-testid="breeding-command"]').exists()).toBe(false)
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
