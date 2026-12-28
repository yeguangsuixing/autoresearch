import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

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
      hunks: [{ index: 0, lines: [{ kind: 'add', text: '+lr = 0.0005' }], removed: [], added: ['lr = 0.0005'] }],
    },
    note: '',
  }
}

const ORIG_VW = window.innerWidth
const ORIG_VH = window.innerHeight
const MIN_W = 480
const MIN_H = 320

function setViewport(w: number, h: number) {
  Object.defineProperty(window, 'innerWidth', { configurable: true, writable: true, value: w })
  Object.defineProperty(window, 'innerHeight', { configurable: true, writable: true, value: h })
}

function dialogEl(wrapper: any): HTMLElement {
  return wrapper.find('[data-testid="review-dialog"]').element as HTMLElement
}

function geom(wrapper: any) {
  const el = dialogEl(wrapper)
  return {
    left: parseFloat(el.style.left),
    top: parseFloat(el.style.top),
    width: parseFloat(el.style.width),
    height: parseFloat(el.style.height),
  }
}

/** jsdom 中 getBoundingClientRect 默认全 0：按内联几何样式补齐弹窗与工作区的真实矩形 */
function patchRects(wrapper: any) {
  const el = dialogEl(wrapper)
  el.getBoundingClientRect = () => {
    const g = geom(wrapper)
    return {
      left: g.left, top: g.top, width: g.width, height: g.height,
      right: g.left + g.width, bottom: g.top + g.height, x: g.left, y: g.top, toJSON() {},
    } as DOMRect
  }
  const work = wrapper.find('.review-work').element as HTMLElement
  work.getBoundingClientRect = () => ({
    left: 0, top: 0, width: 800, height: 600, right: 800, bottom: 600, x: 0, y: 0, toJSON() {},
  } as DOMRect)
}

function winPointer(type: string, clientX: number, clientY = 0) {
  window.dispatchEvent(new MouseEvent(type, { clientX, clientY, bubbles: true }))
}

function filesWidth(wrapper: any): number {
  const style = wrapper.find('.review-work').attributes('style') || ''
  const m = /--files-width:\s*(\d+)px/.exec(style)
  return m ? Number(m[1]) : NaN
}

async function mountDialog() {
  const wrapper = mount(ReviewDialog, { props: { modelValue: true, experimentId: 7 }, attachTo: document.body })
  await flushPromises()
  patchRects(wrapper)
  return wrapper
}

function clearBodyClasses() {
  document.body.className = ''
}

describe('ReviewDialog 弹窗窗口：拖拽移动 / 调整宽高 / 最大化还原', () => {
  beforeEach(() => {
    vi.mocked(api.get).mockReset()
    vi.mocked(api.get).mockResolvedValue(reviewData() as any)
    setViewport(1024, 768)
    clearBodyClasses()
  })
  afterEach(() => {
    setViewport(ORIG_VW, ORIG_VH)
    clearBodyClasses()
  })

  it('打开时按视口 92% 居中，标题栏含最大化按钮，右/下/右下提供 resize 手柄', async () => {
    const wrapper = await mountDialog()
    const g = geom(wrapper)
    expect(g.width).toBe(Math.round(1024 * 0.92))
    expect(g.height).toBe(Math.round(768 * 0.92))
    expect(g.left).toBe(Math.round((1024 - g.width) / 2))
    expect(g.top).toBe(Math.round((768 - g.height) / 2))

    const header = wrapper.find('[data-testid="review-dialog-header"]')
    expect(header.exists()).toBe(true)
    expect(header.classes()).toContain('between')
    const maxBtn = wrapper.find('[data-testid="review-dialog-maximize"]')
    expect(maxBtn.exists()).toBe(true)
    expect(maxBtn.attributes('title')).toBe('最大化')
    expect(maxBtn.attributes('aria-label')).toBe('最大化')
    expect(header.find('[data-testid="review-dialog-maximize"]').exists()).toBe(true)
    expect(header.find('[data-testid="review-back"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="review-dialog-resize-r"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="review-dialog-resize-b"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="review-dialog-resize-br"]').exists()).toBe(true)
    wrapper.unmount()
  })

  it('按住标题栏拖动改变位置，限制在视口内，松手后不再跟随', async () => {
    const wrapper = await mountDialog()
    const header = wrapper.find('[data-testid="review-dialog-header"]')
    const start = geom(wrapper)

    await header.trigger('pointerdown', { clientX: 200, clientY: 100, button: 0 })
    expect(document.body.classList.contains('review-window-moving')).toBe(true)

    winPointer('pointermove', 220, 110)
    await flushPromises()
    expect(geom(wrapper)).toEqual({ ...start, left: start.left + 20, top: start.top + 10 })

    // 向左上拖出视口 → 夹紧到 0
    winPointer('pointermove', -5000, -5000)
    await flushPromises()
    expect(geom(wrapper).left).toBe(0)
    expect(geom(wrapper).top).toBe(0)

    // 向右下拖出视口 → 右/下边界不超过视口
    winPointer('pointermove', 9000, 9000)
    await flushPromises()
    const g = geom(wrapper)
    expect(g.left).toBe(1024 - g.width)
    expect(g.top).toBe(768 - g.height)
    expect(g.width).toBe(start.width)
    expect(g.height).toBe(start.height)

    winPointer('pointerup', 9000, 9000)
    await flushPromises()
    expect(document.body.classList.contains('review-window-moving')).toBe(false)
    const after = geom(wrapper)
    winPointer('pointermove', 100, 100)
    await flushPromises()
    expect(geom(wrapper)).toEqual(after)

    // pointercancel 同样结束拖动
    await header.trigger('pointerdown', { clientX: 100, clientY: 100, button: 0 })
    winPointer('pointercancel', 100, 100)
    await flushPromises()
    expect(document.body.classList.contains('review-window-moving')).toBe(false)
    wrapper.unmount()
  })

  it('标题栏按钮上按下不触发拖动，点击最大化按钮只切换最大化', async () => {
    const wrapper = await mountDialog()
    const before = geom(wrapper)
    const maxBtn = wrapper.find('[data-testid="review-dialog-maximize"]')

    await maxBtn.trigger('pointerdown', { clientX: 10, clientY: 10, button: 0 })
    expect(document.body.classList.contains('review-window-moving')).toBe(false)
    winPointer('pointermove', 200, 200)
    await flushPromises()
    expect(geom(wrapper)).toEqual(before)

    await wrapper.find('[data-testid="review-back"]').trigger('pointerdown', { clientX: 10, clientY: 10, button: 0 })
    expect(document.body.classList.contains('review-window-moving')).toBe(false)
    winPointer('pointermove', 300, 300)
    await flushPromises()
    expect(geom(wrapper)).toEqual(before)

    await maxBtn.trigger('click')
    expect(dialogEl(wrapper).classList.contains('is-maximized')).toBe(true)
    wrapper.unmount()
  })

  it('右/下/右下 resize 改变宽高并受最小与视口约束', async () => {
    const wrapper = await mountDialog()
    const start = geom(wrapper)

    // 右边缘
    const r = wrapper.find('[data-testid="review-dialog-resize-r"]')
    await r.trigger('pointerdown', { clientX: 900, clientY: 300, button: 0 })
    expect(document.body.classList.contains('review-window-resizing-ew')).toBe(true)
    winPointer('pointermove', 950, 300)
    await flushPromises()
    // 初始宽度已接近视口（92%），向右只能扩到视口右边界
    expect(geom(wrapper).width).toBe(Math.min(1024 - start.left, start.width + 50))
    expect(geom(wrapper).height).toBe(start.height)
    expect(geom(wrapper).left).toBe(start.left)

    // 拖过最小宽度 → 夹紧到最小
    winPointer('pointermove', -5000, 300)
    await flushPromises()
    expect(geom(wrapper).width).toBe(MIN_W)

    // 拖过视口右边界 → 夹紧到视口
    winPointer('pointermove', 5000, 300)
    await flushPromises()
    expect(geom(wrapper).left + geom(wrapper).width).toBe(1024)
    winPointer('pointerup', 5000, 300)
    await flushPromises()
    expect(document.body.classList.contains('review-window-resizing-ew')).toBe(false)

    // 下边缘
    const b = wrapper.find('[data-testid="review-dialog-resize-b"]')
    await b.trigger('pointerdown', { clientX: 300, clientY: 700, button: 0 })
    expect(document.body.classList.contains('review-window-resizing-ns')).toBe(true)
    winPointer('pointermove', 300, 760)
    await flushPromises()
    expect(geom(wrapper).height).toBe(768 - start.top)
    winPointer('pointermove', 300, -5000)
    await flushPromises()
    expect(geom(wrapper).height).toBe(MIN_H)
    winPointer('pointerup', 300, 0)
    await flushPromises()
    expect(document.body.classList.contains('review-window-resizing-ns')).toBe(false)

    // 右下角同时改变宽高
    const br = wrapper.find('[data-testid="review-dialog-resize-br"]')
    const beforeCorner = geom(wrapper)
    await br.trigger('pointerdown', { clientX: 500, clientY: 500, button: 0 })
    expect(document.body.classList.contains('review-window-resizing-nwse')).toBe(true)
    winPointer('pointermove', 560, 540)
    await flushPromises()
    expect(geom(wrapper).width).toBe(Math.min(1024 - beforeCorner.left, beforeCorner.width + 60))
    expect(geom(wrapper).height).toBe(Math.min(768 - beforeCorner.top, beforeCorner.height + 40))
    winPointer('pointercancel', 560, 540)
    await flushPromises()
    expect(document.body.classList.contains('review-window-resizing-nwse')).toBe(false)
    wrapper.unmount()
  })

  it('最大化充满视口并隐藏手柄，还原后恢复最大化之前的尺寸与位置', async () => {
    const wrapper = await mountDialog()
    const header = wrapper.find('[data-testid="review-dialog-header"]')

    // 先拖动并调整尺寸得到自定义几何
    await header.trigger('pointerdown', { clientX: 100, clientY: 100, button: 0 })
    winPointer('pointermove', 130, 120)
    winPointer('pointerup', 130, 120)
    await flushPromises()
    const br = wrapper.find('[data-testid="review-dialog-resize-br"]')
    await br.trigger('pointerdown', { clientX: 500, clientY: 500, button: 0 })
    winPointer('pointermove', 470, 480)
    winPointer('pointerup', 470, 480)
    await flushPromises()
    const custom = geom(wrapper)
    expect(custom.left).not.toBe(Math.round((1024 - custom.width) / 2))

    const maxBtn = wrapper.find('[data-testid="review-dialog-maximize"]')
    await maxBtn.trigger('click')
    expect(dialogEl(wrapper).classList.contains('is-maximized')).toBe(true)
    expect(geom(wrapper)).toEqual({ left: 0, top: 0, width: 1024, height: 768 })
    expect(wrapper.find('[data-testid="review-dialog-maximize"]').attributes('title')).toBe('还原')
    expect(wrapper.find('[data-testid="review-dialog-maximize"]').attributes('aria-label')).toBe('还原')
    expect(wrapper.find('[data-testid="review-dialog-resize-r"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="review-dialog-resize-b"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="review-dialog-resize-br"]').exists()).toBe(false)

    // 最大化时标题栏不可拖动
    await header.trigger('pointerdown', { clientX: 100, clientY: 100, button: 0 })
    expect(document.body.classList.contains('review-window-moving')).toBe(false)
    winPointer('pointermove', 300, 300)
    await flushPromises()
    expect(geom(wrapper)).toEqual({ left: 0, top: 0, width: 1024, height: 768 })

    // 还原
    await wrapper.find('[data-testid="review-dialog-maximize"]').trigger('click')
    expect(dialogEl(wrapper).classList.contains('is-maximized')).toBe(false)
    expect(geom(wrapper)).toEqual(custom)
    expect(wrapper.find('[data-testid="review-dialog-maximize"]').attributes('title')).toBe('最大化')
    expect(wrapper.find('[data-testid="review-dialog-resize-br"]').exists()).toBe(true)

    // 还原后再拖动/调整，再次最大化后应还原到最新几何
    await header.trigger('pointerdown', { clientX: 200, clientY: 100, button: 0 })
    winPointer('pointermove', 230, 120)
    winPointer('pointerup', 230, 120)
    await flushPromises()
    const moved = geom(wrapper)
    await wrapper.find('[data-testid="review-dialog-maximize"]').trigger('click')
    await wrapper.find('[data-testid="review-dialog-maximize"]').trigger('click')
    expect(geom(wrapper)).toEqual(moved)
    wrapper.unmount()
  })

  it('窗口 resize 时将弹窗收束回视口内，最大化状态跟随新视口', async () => {
    const wrapper = await mountDialog()

    // 先放大到接近视口右下角
    const br = wrapper.find('[data-testid="review-dialog-resize-br"]')
    await br.trigger('pointerdown', { clientX: 500, clientY: 500, button: 0 })
    winPointer('pointermove', 5000, 5000)
    winPointer('pointerup', 5000, 5000)
    await flushPromises()
    expect(geom(wrapper).left + geom(wrapper).width).toBe(1024)

    setViewport(700, 500)
    window.dispatchEvent(new Event('resize'))
    await flushPromises()
    let g = geom(wrapper)
    expect(g.width).toBeLessThanOrEqual(700)
    expect(g.height).toBeLessThanOrEqual(500)
    expect(g.left).toBeGreaterThanOrEqual(0)
    expect(g.top).toBeGreaterThanOrEqual(0)
    expect(g.left + g.width).toBeLessThanOrEqual(700)
    expect(g.top + g.height).toBeLessThanOrEqual(500)
    expect(g.width).toBeGreaterThanOrEqual(Math.min(MIN_W, 700))
    expect(g.height).toBeGreaterThanOrEqual(Math.min(MIN_H, 500))

    // 最大化后缩小视口 → 充满新视口
    await wrapper.find('[data-testid="review-dialog-maximize"]').trigger('click')
    expect(geom(wrapper)).toEqual({ left: 0, top: 0, width: 700, height: 500 })
    setViewport(600, 450)
    window.dispatchEvent(new Event('resize'))
    await flushPromises()
    expect(geom(wrapper)).toEqual({ left: 0, top: 0, width: 600, height: 450 })

    // 还原后几何也收束在新视口内
    await wrapper.find('[data-testid="review-dialog-maximize"]').trigger('click')
    g = geom(wrapper)
    expect(g.width).toBeLessThanOrEqual(600)
    expect(g.height).toBeLessThanOrEqual(450)
    expect(g.left + g.width).toBeLessThanOrEqual(600)
    expect(g.top + g.height).toBeLessThanOrEqual(450)
    wrapper.unmount()
  })

  it('弹窗移动/缩放不影响左侧文件树 resizer 拖拽', async () => {
    const wrapper = await mountDialog()
    const before = geom(wrapper)
    const resizer = wrapper.find('[data-testid="review-files-resizer"]')
    expect(filesWidth(wrapper)).toBe(300)

    await resizer.trigger('pointerdown', { clientX: 400, button: 0 })
    expect(document.body.classList.contains('review-window-moving')).toBe(false)
    winPointer('pointermove', 450, 0)
    await flushPromises()
    expect(filesWidth(wrapper)).toBe(350)
    expect(geom(wrapper)).toEqual(before)
    winPointer('pointerup', 450, 0)
    await flushPromises()

    // 拖标题栏时文件树宽度保持不变
    await wrapper.find('[data-testid="review-dialog-header"]').trigger('pointerdown', { clientX: 100, clientY: 100, button: 0 })
    winPointer('pointermove', 120, 110)
    winPointer('pointerup', 120, 110)
    await flushPromises()
    expect(filesWidth(wrapper)).toBe(350)
    expect(geom(wrapper).left).toBe(before.left + 20)
    wrapper.unmount()
  })

  it('Esc 关闭弹窗，关闭时清理拖拽状态，重新打开恢复默认几何', async () => {
    const wrapper = await mountDialog()
    const header = wrapper.find('[data-testid="review-dialog-header"]')
    await header.trigger('pointerdown', { clientX: 100, clientY: 100, button: 0 })
    winPointer('pointermove', 300, 300)
    await flushPromises()
    expect(document.body.classList.contains('review-window-moving')).toBe(true)

    window.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }))
    await flushPromises()
    expect(wrapper.emitted('update:modelValue')?.[0]).toEqual([false])

    await wrapper.setProps({ modelValue: false })
    await flushPromises()
    expect(document.body.classList.contains('review-window-moving')).toBe(false)
    // 关闭后移动事件不再生效
    winPointer('pointermove', 600, 600)
    await flushPromises()
    await wrapper.setProps({ modelValue: true })
    await flushPromises()
    const reopened = geom(wrapper)
    expect(reopened).toEqual({
      left: Math.round((1024 - Math.round(1024 * 0.92)) / 2),
      top: Math.round((768 - Math.round(768 * 0.92)) / 2),
      width: Math.round(1024 * 0.92),
      height: Math.round(768 * 0.92),
    })
    expect(dialogEl(wrapper).classList.contains('is-maximized')).toBe(false)
    wrapper.unmount()
  })
})
