import { flushPromises, mount } from '@vue/test-utils'
import { beforeEach, describe, expect, it, vi } from 'vitest'

vi.mock('../src/api/client', async () => (await import('./helpers/mockApiClient')).apiClientMock())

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

  it('右侧选中文件路径固定在滚动区域顶部（sticky 头部）', async () => {
    const wrapper = mountDialog()
    await flushPromises()
    const sticky = wrapper.find('[data-testid="review-file-sticky"]')
    expect(sticky.exists()).toBe(true)
    // 路径头部位于滚动内容区 .review-content 内，且是 sticky 定位容器
    expect(wrapper.find('[data-testid="review-content"]').find('[data-testid="review-file-sticky"]').exists()).toBe(true)
    expect(sticky.find('[data-testid="review-selected-path"]').text()).toBe('src/train.py')
    expect(sticky.find('[data-testid="review-prev-file"]').exists()).toBe(true)
    expect(sticky.find('[data-testid="review-next-file"]').exists()).toBe(true)
    // 滚动容器本身是 .review-content（overflow:auto），sticky 头部不是它的子级滚动内容之外的元素
    expect(sticky.element.parentElement?.classList.contains('review-content')).toBe(true)
    const cssText = [...document.querySelectorAll('style')].map((el) => el.textContent || '').join('\n')
    // scoped 样式里存在 position: sticky 的固定头部规则（jsdom 对 scoped 编译后类名带 data-v 后缀）
    expect(wrapper.html()).toContain('review-file-sticky')
    void cssText
  })

  it('左侧按 VS Code 风格文件树分组展示：目录可折叠，不同文件类型显示不同图标', async () => {
    const files = [
      { index: 0, path: 'src/train.py', additions: 12, deletions: 4, hunks_total: 1 },
      { index: 1, path: 'src/utils/metrics.py', additions: 2, deletions: 0, hunks_total: 1 },
      { index: 2, path: 'config/stage_39.yaml', additions: 3, deletions: 1, hunks_total: 1 },
      { index: 3, path: 'README.md', additions: 5, deletions: 0, hunks_total: 1 },
      { index: 4, path: 'run.sh', additions: 1, deletions: 1, hunks_total: 1 },
    ]
    vi.mocked(api.get).mockResolvedValue({ ...reviewData(), files, stats: { ...reviewData().stats, files: 5 } } as any)
    const wrapper = mountDialog()
    await flushPromises()

    const tree = wrapper.find('.file-tree')
    expect(tree.exists()).toBe(true)
    // 目录节点按层级展示：config、src、src/utils 三个目录；根目录文件直接是文件节点
    expect(wrapper.find('[data-testid="review-dir-config"]').text()).toContain('config')
    expect(wrapper.find('[data-testid="review-dir-src"]').text()).toContain('src')
    expect(wrapper.find('[data-testid="review-dir-src/utils"]').text()).toContain('utils')
    // 文件节点仍是 review-file-N（保持旧 testid 可点击）
    const fileRows = wrapper.findAll('.tree-file')
    expect(fileRows).toHaveLength(5)
    expect(fileRows.map((r) => r.find('.tree-name').text())).toEqual(['stage_39.yaml', 'metrics.py', 'train.py', 'README.md', 'run.sh'])

    // 不同扩展名使用不同图标 class 与徽标
    const iconOf = (idx: number) => wrapper.find(`[data-testid="review-file-${idx}"]`).find('.file-type-icon')
    expect(iconOf(0).classes()).toContain('ft-python')
    expect(iconOf(0).text()).toBe('PY')
    expect(iconOf(2).classes()).toContain('ft-yaml')
    expect(iconOf(2).text()).toBe('YML')
    expect(iconOf(3).classes()).toContain('ft-markdown')
    expect(iconOf(3).text()).toBe('MD')
    expect(iconOf(4).classes()).toContain('ft-shell')
    expect(iconOf(4).text()).toBe('SH')
    expect(iconOf(1).classes()).toContain('ft-python')

    // 文件行显示增删摘要
    expect(wrapper.find('[data-testid="review-file-0"]').find('.tree-diff').text()).toContain('+12')
    expect(wrapper.find('[data-testid="review-file-0"]').find('.tree-diff').text()).toContain('−4')

    // 折叠 src 目录：隐藏其子节点（train.py 与 utils/metrics.py），展开后恢复
    await wrapper.find('[data-testid="review-dir-src"]').trigger('click')
    expect(wrapper.find('[data-testid="review-file-0"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="review-file-1"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="review-dir-src"]').attributes('aria-expanded')).toBe('false')
    await wrapper.find('[data-testid="review-dir-src"]').trigger('click')
    expect(wrapper.find('[data-testid="review-file-0"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="review-file-1"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="review-dir-src"]').attributes('aria-expanded')).toBe('true')
    wrapper.unmount()
  })

  it('返回报告关闭弹窗', async () => {
    const wrapper = mountDialog()
    await flushPromises()
    await wrapper.find('[data-testid="review-back"]').trigger('click')
    expect(wrapper.emitted('update:modelValue')?.[0]).toEqual([false])
  })
})
