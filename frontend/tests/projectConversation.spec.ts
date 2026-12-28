import { flushPromises, mount } from '@vue/test-utils'
import { beforeEach, describe, expect, it, vi } from 'vitest'

vi.mock('../src/api/client', async () => (await import('./helpers/mockApiClient')).apiClientMock())

vi.mock('element-plus/es/components/message/index', async () => (await import('./helpers/elementPlusMessageMock')).elementPlusMessageMock())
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

describe('ProjectView 对话记录入口清理', () => {
  it('项目详情页不再展示对话记录按钮与平铺的项目对话记录卡片', async () => {
    const wrapper = await mountView(projectWithMessages())
    expect(wrapper.find('[data-testid="project-open-conversations"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="project-conversations-section"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="project-conversations-dialog"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="project-messages"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="project-messages-toggle"]').exists()).toBe(false)
    expect(wrapper.text()).not.toContain('项目对话记录')
  })

  it('「修改」按钮保留并放大，点击后打开修改草稿对话查看对话记录', async () => {
    vi.mocked(api.post).mockResolvedValue({ id: 77 })
    const wrapper = await mountView(projectWithMessages())
    const btn = wrapper.find('[data-testid="project-edit-chat"]')
    expect(btn.exists()).toBe(true)
    expect(btn.text()).toBe('修改')
    expect(btn.classes()).toContain('project-edit-btn')
    expect(btn.classes()).not.toContain('small')
    await btn.trigger('click')
    await flushPromises()
    expect(api.post).toHaveBeenCalledWith('/projects/1/modify-drafts', {})
    expect(routerPush).toHaveBeenCalledWith('/chat/77')
  })

  it('项目初始注入 Prompt 快照不再展示在项目详情页', async () => {
    const wrapper = await mountView(projectWithMessages({ brief: '初始注入 prompt 内容' }))
    expect(wrapper.text()).not.toContain('项目初始注入 Prompt 快照')
    expect(wrapper.text()).not.toContain('初始注入 prompt 内容')
  })
})
