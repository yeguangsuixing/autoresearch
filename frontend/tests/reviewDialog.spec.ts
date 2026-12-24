import { flushPromises, mount } from '@vue/test-utils'
import { beforeEach, describe, expect, it, vi } from 'vitest'

vi.mock('../src/api/client', () => ({
  api: { get: vi.fn(), post: vi.fn(), put: vi.fn(), patch: vi.fn(), del: vi.fn() },
}))

import { api } from '../src/api/client'
import ReviewDialog from '../src/components/ReviewDialog.vue'

function reviewData(selectedIndex = 0) {
  const files = [
    { index: 0, path: 'src/train.py', additions: 12, deletions: 4, hunks_total: 1 },
    { index: 1, path: 'config/stage_39.yaml', additions: 3, deletions: 0, hunks_total: 1 },
  ]
  return {
    scope: 'actual',
    mode: 'real',
    query: '',
    experiment: { id: 7, serial: 35, kind_name: '参数调整' },
    stats: { files: 2, additions: 15, deletions: 4, total_files: 2, total_additions: 15, total_deletions: 4 },
    files,
    selected: {
      ...files[selectedIndex],
      page: 1,
      page_size: 20,
      total_pages: 2,
      hunks: [
        {
          index: 0,
          lines: [
            { kind: 'del', text: '-lr = 0.001' },
            { kind: 'add', text: '+lr = 0.0005' },
          ],
          removed: ['lr = 0.001'],
          added: ['lr = 0.0005'],
        },
      ],
    },
    note: '',
  }
}

function mountDialog() {
  return mount(ReviewDialog, { props: { modelValue: true, experimentId: 7 } })
}

describe('ReviewDialog 按钮层级', () => {
  beforeEach(() => {
    vi.mocked(api.get).mockReset()
    vi.mocked(api.get).mockResolvedValue(reviewData() as any)
  })

  it('整窗只有 1 个 primary（返回报告），其余为 small 或图标按钮', async () => {
    const wrapper = mountDialog()
    await flushPromises()
    const primaries = wrapper.findAll('button.primary')
    expect(primaries).toHaveLength(1)
    expect(primaries[0].attributes('data-testid')).toBe('review-back')

    expect(wrapper.find('[data-testid="review-search-btn"]').classes()).toContain('small')
    expect(wrapper.find('[data-testid="review-split-toggle"]').classes()).toContain('small')
    expect(wrapper.find('[data-testid="review-prev-file"]').classes()).toContain('icon-btn')
    expect(wrapper.find('[data-testid="review-next-file"]').classes()).toContain('icon-btn')
    expect(wrapper.find('[data-testid="review-prev"]').classes()).toContain('small')
  })

  it('视图切换：选中态用 .on，不出现第二个 primary', async () => {
    const wrapper = mountDialog()
    await flushPromises()
    const split = wrapper.find('[data-testid="review-split-toggle"]')
    expect(split.classes()).toContain('on')
    expect(split.text()).toBe('左右对照')
    await split.trigger('click')
    expect(wrapper.find('[data-testid="review-split-toggle"]').classes()).not.toContain('on')
    expect(wrapper.find('[data-testid="review-split-toggle"]').text()).toBe('统一视图')
    expect(wrapper.findAll('button.primary')).toHaveLength(1)
  })

  it('低频视图操作收进「更多 ⋯」，功能与 testid 不变', async () => {
    const wrapper = mountDialog()
    await flushPromises()
    const more = wrapper.find('[data-testid="review-more-actions"]')
    expect(more.exists()).toBe(true)
    expect(more.findAll('[data-testid="review-fold-all"]')).toHaveLength(1)
    expect(more.findAll('[data-testid="review-expand-all"]')).toHaveLength(1)
    expect(more.findAll('[data-testid="review-wrap-toggle"]')).toHaveLength(1)

    expect(wrapper.findAll('.hunk-body')).toHaveLength(1)
    await wrapper.find('[data-testid="review-fold-all"]').trigger('click')
    expect(wrapper.findAll('.hunk-body')).toHaveLength(0)
    await wrapper.find('[data-testid="review-expand-all"]').trigger('click')
    expect(wrapper.findAll('.hunk-body')).toHaveLength(1)

    expect(wrapper.find('.hunk-body').classes()).not.toContain('nowrap')
    await wrapper.find('[data-testid="review-wrap-toggle"]').trigger('click')
    expect(wrapper.find('.hunk-body').classes()).toContain('nowrap')
  })

  it('点击菜单项后自动收起「更多 ⋯」', async () => {
    const wrapper = mountDialog()
    await flushPromises()
    const details = wrapper.find('[data-testid="review-more-actions"]').element as HTMLDetailsElement
    details.open = true
    await wrapper.find('[data-testid="review-fold-all"]').trigger('click')
    expect(details.open).toBe(false)
  })

  it('文件选择与翻页仍按原接口参数加载', async () => {
    const wrapper = mountDialog()
    await flushPromises()
    vi.mocked(api.get).mockResolvedValue(reviewData(1) as any)
    await wrapper.find('[data-testid="review-file-1"]').trigger('click')
    await flushPromises()
    const calls = vi.mocked(api.get).mock.calls
    const url = calls[calls.length - 1][0] as string
    expect(url).toContain('/experiments/7/review')
    expect(url).toContain('file=1')
    expect(wrapper.find('[data-testid="review-selected-path"]').text()).toBe('config/stage_39.yaml')

    await wrapper.find('[data-testid="review-next"]').trigger('click')
    await flushPromises()
    const after = vi.mocked(api.get).mock.calls
    expect(after[after.length - 1][0]).toContain('page=2')
  })

  it('切换文件时左侧文件列表保持可见，只在内容区提示载入中', async () => {
    const wrapper = mountDialog()
    await flushPromises()
    expect(wrapper.find('[data-testid="review-files"]').exists()).toBe(true)

    // 让第二个文件的请求悬挂，观察加载中的中间态
    let resolveSecond!: (v: any) => void
    vi.mocked(api.get).mockImplementationOnce(
      () => new Promise((resolve) => { resolveSecond = resolve }) as any,
    )
    await wrapper.find('[data-testid="review-file-1"]').trigger('click')

    // 列表仍在、点击的文件立即高亮，内容区给出载入提示
    expect(wrapper.find('[data-testid="review-files"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="review-file-1"]').classes()).toContain('on')
    expect(wrapper.find('[data-testid="review-content-loading"]').exists()).toBe(true)
    expect(wrapper.text()).not.toContain('加载变更中…')

    resolveSecond(reviewData(1))
    await flushPromises()
    expect(wrapper.find('[data-testid="review-content-loading"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="review-selected-path"]').text()).toBe('config/stage_39.yaml')
    wrapper.unmount()
  })

  it('返回报告关闭弹窗', async () => {
    const wrapper = mountDialog()
    await flushPromises()
    await wrapper.find('[data-testid="review-back"]').trigger('click')
    expect(wrapper.emitted('update:modelValue')?.[0]).toEqual([false])
  })
})
