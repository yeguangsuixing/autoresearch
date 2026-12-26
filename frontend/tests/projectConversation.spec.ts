import { flushPromises, mount } from '@vue/test-utils'
import { beforeEach, describe, expect, it, vi } from 'vitest'

vi.mock('../src/api/client', () => ({
  api: { get: vi.fn(), post: vi.fn(), put: vi.fn(), patch: vi.fn(), del: vi.fn() },
  bindProjectEnv: vi.fn(),
  bindProjectTestEnv: vi.fn(),
  bindProjectBreedEnvs: vi.fn(),
  checkProjectTests: vi.fn(),
  deleteProjectTest: vi.fn(),
  listTrainingEnvs: vi.fn(),
  validateProjectContract: vi.fn(),
}))

vi.mock('element-plus/es/components/message/index', () => ({
  ElMessage: { success: vi.fn(), error: vi.fn() },
}))
vi.mock('element-plus/es/components/message-box/index', () => ({
  ElMessageBox: { confirm: vi.fn() },
}))

const routerPush = vi.hoisted(() => vi.fn())
vi.mock('vue-router', () => ({
  useRoute: () => ({ params: { id: '1' } }),
  useRouter: () => ({ push: routerPush }),
}))

import { api, listTrainingEnvs } from '../src/api/client'
import ProjectView from '../src/views/ProjectView.vue'

function projectWithMessages(overrides: Record<string, any> = {}): any {
  return {
    id: 1,
    firm_id: 1,
    owner_id: 1,
    owner_name: '林澈',
    name: '对话保留项目',
    domain: 2,
    share: false,
    mine: true,
    version: 1,
    info: ['对话保留项目', 'CNN 图像分类', 'CPU', '8:1:1', '准确率', '不修改测试集'],
    metric_keys: [0],
    base_metrics: [null],
    metric_names: ['准确率'],
    dataset: { ver: 1, rows: [['主训练集', '图形', '/data/train', 1, 0, '']] },
    dataset_version: 1,
    tests: [['基准测试集', '/data/test', '']],
    brief: '',
    goals: [],
    env_id: null,
    test_env_id: null,
    breed_env_ids: [],
    breed_envs: [],
    task_type: 'vision',
    task_type_label: '视觉',
    task_type_options: [{ value: 'vision', label: '视觉' }],
    test_kind_options: [{ value: '', label: '普通测试集' }],
    metric_defs: [],
    resource_options: null,
    messages: [
      { id: 1, role: 'assistant', content: '你好，我是 Orbit', created_at: '2026-12-26 10:00:00' },
      { id: 2, role: 'user', content: '名称：对话保留项目', created_at: '2026-12-26 10:01:00' },
      { id: 3, role: 'assistant', content: '资料已保存', created_at: '2026-12-26 10:02:00' },
    ],
    ...overrides,
  }
}

async function mountView(project: any) {
  vi.mocked(api.get).mockImplementation(async (url: string) => {
    if (url === '/projects/1') return project
    throw new Error('unexpected ' + url)
  })
  vi.mocked(listTrainingEnvs).mockResolvedValue({ items: [] } as any)
  const wrapper = mount(ProjectView, {
    global: {
      renderStubDefaultSlot: true,
      stubs: { DatasetEditorDialog: true, TargetDialog: true, 'el-dialog': true },
    },
  })
  await flushPromises()
  return wrapper
}

beforeEach(() => {
  vi.clearAllMocks()
})

describe('ProjectView 项目对话记录', () => {
  it('展示项目对话记录，并可打开完整对话记录弹窗', async () => {
    const wrapper = await mountView(projectWithMessages())
    expect(wrapper.find('[data-testid="project-conversations-section"]').exists()).toBe(true)
    const text = wrapper.find('[data-testid="project-messages"]').text()
    expect(text).toContain('你好，我是 Orbit')
    expect(text).toContain('名称：对话保留项目')
    expect(text).toContain('资料已保存')
    expect(wrapper.find('[data-testid="project-open-conversations"]').text()).toContain('对话记录')
  })

  it('没有对话记录时展示空态', async () => {
    const wrapper = await mountView(projectWithMessages({ messages: [] }))
    expect(wrapper.find('[data-testid="project-conversations-empty"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="project-messages"]').exists()).toBe(false)
  })

  it('超过 8 条时默认只展示最近 8 条，可展开全部', async () => {
    const messages = Array.from({ length: 12 }, (_, i) => ({
      id: i + 1,
      role: i % 2 === 0 ? 'assistant' : 'user',
      content: `消息内容-${i + 1}`,
      created_at: '2026-12-26 10:00:00',
    }))
    const wrapper = await mountView(projectWithMessages({ messages }))
    const text = wrapper.find('[data-testid="project-messages"]').text()
    expect(text).not.toContain('消息内容-1\n')
    expect(text).toContain('消息内容-5')
    expect(text).not.toContain('消息内容-4')
    expect(text).toContain('消息内容-12')
    await wrapper.find('[data-testid="project-messages-toggle"]').trigger('click')
    expect(wrapper.find('[data-testid="project-messages"]').text()).toContain('消息内容-1\n')
  })
})
