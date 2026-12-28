import { flushPromises, mount } from '@vue/test-utils'
import { beforeEach, describe, expect, it, vi } from 'vitest'

vi.mock('../src/api/client', async () => (await import('./helpers/mockApiClient')).apiClientMock())

import { api } from '../src/api/client'
import ReviewDialog from '../src/components/ReviewDialog.vue'

function reviewData() {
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
      ...files[0],
      page: 1,
      page_size: 20,
      total_pages: 1,
      hunks: [
        { index: 0, lines: [{ kind: 'add', text: '+lr = 0.0005' }], removed: [], added: ['lr = 0.0005'] },
      ],
    },
    note: '',
  }
}

// jsdom 下 window.innerWidth 默认为 1024：max = min(floor(1024 * 0.55), 1024 - 320) = 563
const JSDOM_MAX = Math.min(Math.floor(1024 * 0.55), 1024 - 320)
const DEFAULT_WIDTH = 300
const MIN_WIDTH = 170

async function mountDialog() {
  const wrapper = mount(ReviewDialog, { props: { modelValue: true, experimentId: 7 }, attachTo: document.body })
  await flushPromises()
  return wrapper
}

function currentWidth(wrapper: any): number {
  const style = wrapper.find('.review-work').attributes('style') || ''
  const m = /--files-width:\s*(\d+)px/.exec(style)
  return m ? Number(m[1]) : NaN
}

function pointer(type: string, clientX: number, extra: Record<string, any> = {}) {
  window.dispatchEvent(new MouseEvent(type, { clientX, bubbles: true, ...extra }))
}

describe('ReviewDialog 左侧文件树宽度拖拽', () => {
  beforeEach(() => {
    vi.mocked(api.get).mockReset()
    vi.mocked(api.get).mockResolvedValue(reviewData() as any)
    document.body.classList.remove('review-resizing')
  })

  it('分隔条存在且带无障碍属性，初始宽度为默认值', async () => {
    const wrapper = await mountDialog()
    const resizer = wrapper.find('[data-testid="review-files-resizer"]')
    expect(resizer.exists()).toBe(true)
    expect(resizer.attributes('role')).toBe('separator')
    expect(resizer.attributes('aria-orientation')).toBe('vertical')
    expect(resizer.attributes('aria-label')).toBe('调整文件树宽度')
    expect(resizer.attributes('tabindex')).toBe('0')
    expect(resizer.attributes('aria-valuenow')).toBe(String(DEFAULT_WIDTH))
    expect(resizer.attributes('aria-valuemin')).toBe(String(MIN_WIDTH))
    expect(resizer.attributes('aria-valuemax')).toBe(String(JSDOM_MAX))
    expect(currentWidth(wrapper)).toBe(DEFAULT_WIDTH)
    // 位于左侧文件树与右侧内容之间
    const work = wrapper.find('.review-work').element
    const children = Array.from(work.children).map((el) => el.className)
    const filesIdx = children.findIndex((c) => c.includes('review-files') && !c.includes('resizer'))
    const resizerIdx = children.findIndex((c) => c.includes('review-files-resizer'))
    const contentIdx = children.findIndex((c) => c.includes('review-content'))
    expect(filesIdx).toBeGreaterThanOrEqual(0)
    expect(resizerIdx).toBe(filesIdx + 1)
    expect(contentIdx).toBe(resizerIdx + 1)
    wrapper.unmount()
  })

  it('拖动按水平位移更新宽度并夹紧，松手后不再跟随移动', async () => {
    const wrapper = await mountDialog()
    const resizer = wrapper.find('[data-testid="review-files-resizer"]')

    await resizer.trigger('pointerdown', { clientX: 400, button: 0 })
    expect(resizer.classes()).toContain('dragging')
    expect(document.body.classList.contains('review-resizing')).toBe(true)

    pointer('pointermove', 500)
    await flushPromises()
    expect(currentWidth(wrapper)).toBe(DEFAULT_WIDTH + 100)
    expect(resizer.attributes('aria-valuenow')).toBe(String(DEFAULT_WIDTH + 100))

    // 向左拖过最小值 → 夹紧到最小
    pointer('pointermove', -200)
    await flushPromises()
    expect(currentWidth(wrapper)).toBe(MIN_WIDTH)

    // 向右拖过最大值 → 夹紧到上限
    pointer('pointermove', 5000)
    await flushPromises()
    expect(currentWidth(wrapper)).toBe(JSDOM_MAX)

    pointer('pointerup', 5000)
    await flushPromises()
    expect(resizer.classes()).not.toContain('dragging')
    expect(document.body.classList.contains('review-resizing')).toBe(false)

    pointer('pointermove', 200)
    await flushPromises()
    expect(currentWidth(wrapper)).toBe(JSDOM_MAX)

    // pointercancel 同样结束拖动
    await resizer.trigger('pointerdown', { clientX: 100, button: 0 })
    pointer('pointermove', 150)
    await flushPromises()
    expect(currentWidth(wrapper)).toBe(JSDOM_MAX)
    pointer('pointercancel', 150)
    await flushPromises()
    expect(resizer.classes()).not.toContain('dragging')
    expect(document.body.classList.contains('review-resizing')).toBe(false)
    wrapper.unmount()
  })

  it('键盘 ← / → 每次调整 16px（Shift 加速）并夹紧', async () => {
    const wrapper = await mountDialog()
    const resizer = wrapper.find('[data-testid="review-files-resizer"]')

    await resizer.trigger('keydown', { key: 'ArrowRight' })
    expect(currentWidth(wrapper)).toBe(DEFAULT_WIDTH + 16)

    await resizer.trigger('keydown', { key: 'ArrowLeft' })
    expect(currentWidth(wrapper)).toBe(DEFAULT_WIDTH)

    await resizer.trigger('keydown', { key: 'ArrowRight', shiftKey: true })
    expect(currentWidth(wrapper)).toBe(DEFAULT_WIDTH + 48)

    // 连续向右超过上限 → 夹紧
    for (let i = 0; i < 30; i++) await resizer.trigger('keydown', { key: 'ArrowRight' })
    expect(currentWidth(wrapper)).toBe(JSDOM_MAX)

    // 连续向左低于下限 → 夹紧
    for (let i = 0; i < 50; i++) await resizer.trigger('keydown', { key: 'ArrowLeft' })
    expect(currentWidth(wrapper)).toBe(MIN_WIDTH)

    // 其他按键不改变宽度
    await resizer.trigger('keydown', { key: 'ArrowUp' })
    expect(currentWidth(wrapper)).toBe(MIN_WIDTH)
    wrapper.unmount()
  })

  it('双击分隔条恢复默认宽度', async () => {
    const wrapper = await mountDialog()
    const resizer = wrapper.find('[data-testid="review-files-resizer"]')

    await resizer.trigger('pointerdown', { clientX: 100, button: 0 })
    pointer('pointermove', 250)
    pointer('pointerup', 250)
    await flushPromises()
    expect(currentWidth(wrapper)).toBe(DEFAULT_WIDTH + 150)

    await resizer.trigger('dblclick')
    expect(currentWidth(wrapper)).toBe(DEFAULT_WIDTH)
    expect(resizer.attributes('aria-valuenow')).toBe(String(DEFAULT_WIDTH))
    wrapper.unmount()
  })

  it('弹窗关闭时清理拖拽状态与全局监听', async () => {
    const wrapper = await mountDialog()
    const resizer = wrapper.find('[data-testid="review-files-resizer"]')
    await resizer.trigger('pointerdown', { clientX: 100, button: 0 })
    expect(document.body.classList.contains('review-resizing')).toBe(true)

    await wrapper.setProps({ modelValue: false })
    await flushPromises()
    expect(document.body.classList.contains('review-resizing')).toBe(false)

    pointer('pointermove', 400)
    await flushPromises()
    await wrapper.setProps({ modelValue: true })
    await flushPromises()
    // 关闭前拖拽未生效，重新打开仍是默认宽度
    expect(currentWidth(wrapper)).toBe(DEFAULT_WIDTH)
    wrapper.unmount()
  })
})
