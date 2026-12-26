import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { mount } from '@vue/test-utils'
import { nextTick } from 'vue'
import { createPinia, setActivePinia } from 'pinia'
import FloatingWindow from '../src/components/FloatingWindow.vue'
import { useWindowsStore } from '../src/stores/windows'

function setViewport(width: number, height: number) {
  Object.defineProperty(window, 'innerWidth', { configurable: true, writable: true, value: width })
  Object.defineProperty(window, 'innerHeight', { configurable: true, writable: true, value: height })
}

function pointer(type: string, opts: MouseEventInit = {}): MouseEvent {
  return new MouseEvent(type, { bubbles: true, cancelable: true, ...opts })
}

const mounted: Array<{ unmount: () => void }> = []

function mountWindow(opts: { id?: string; width?: number; height?: number; bounds?: any; props?: any; slots?: any } = {}) {
  const pinia = createPinia()
  setActivePinia(pinia)
  const store = useWindowsStore()
  const id = opts.id || 'w1'
  store.register(id, {
    title: '协调者对话',
    icon: '💬',
    width: opts.width ?? 600,
    height: opts.height ?? 400,
    allowOutside: opts.props?.allowOutside === true,
  })
  if (opts.bounds) store.setBounds(id, opts.bounds)
  const wrapper = mount(FloatingWindow, {
    props: { id, title: '协调者对话', ...opts.props },
    slots: opts.slots ?? { default: '<p data-testid="slot-body">窗口内容</p>' },
    global: { plugins: [pinia] },
  })
  mounted.push(wrapper)
  return { wrapper, store, id }
}

function header(wrapper: any): HTMLElement {
  return wrapper.find('[data-testid="floating-window-header"]').element as HTMLElement
}

function drag(wrapper: any, from: [number, number], to: [number, number]) {
  header(wrapper).dispatchEvent(pointer('pointerdown', { clientX: from[0], clientY: from[1], button: 0 }))
  window.dispatchEvent(pointer('pointermove', { clientX: to[0], clientY: to[1] }))
  window.dispatchEvent(pointer('pointerup', { clientX: to[0], clientY: to[1] }))
}

function resizeWith(wrapper: any, dir: string, from: [number, number], to: [number, number]) {
  const handle = wrapper.find(`[data-testid="floating-window-resize-${dir}"]`).element as HTMLElement
  handle.dispatchEvent(pointer('pointerdown', { clientX: from[0], clientY: from[1], button: 0 }))
  window.dispatchEvent(pointer('pointermove', { clientX: to[0], clientY: to[1] }))
  window.dispatchEvent(pointer('pointerup', { clientX: to[0], clientY: to[1] }))
}

beforeEach(() => {
  window.localStorage.clear()
  setViewport(1024, 768)
  // 让拖拽/缩放的 rAF 同步执行，断言更直接。
  vi.stubGlobal('requestAnimationFrame', (cb: FrameRequestCallback) => {
    cb(0)
    return 0
  })
  vi.stubGlobal('cancelAnimationFrame', () => {})
})

afterEach(() => {
  while (mounted.length) {
    const wrapper = mounted.pop()
    try {
      wrapper?.unmount()
    } catch {
      /* 已卸载 */
    }
  }
  vi.unstubAllGlobals()
})

describe('FloatingWindow', () => {
  it('渲染标题、图标、插槽与操作按钮', () => {
    const { wrapper } = mountWindow()
    const root = wrapper.find('[data-testid="floating-window"]')
    expect(root.exists()).toBe(true)
    expect(wrapper.find('[data-testid="floating-window-title"]').text()).toBe('协调者对话')
    expect(wrapper.find('[data-testid="slot-body"]').text()).toBe('窗口内容')
    expect(wrapper.find('[data-testid="floating-window-minimize"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="floating-window-close"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="floating-window-resize-se"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="floating-window-resize-w"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="floating-window-resize-n"]').exists()).toBe(true)
  })

  it('关闭按钮写回 setOpen(false)，窗口不再渲染', async () => {
    const { wrapper, store, id } = mountWindow()
    await wrapper.find('[data-testid="floating-window-close"]').trigger('click')
    expect(store.items[id].open).toBe(false)
    expect(wrapper.find('[data-testid="floating-window"]').exists()).toBe(false)
  })

  it('最小化后不渲染；restore 后重新出现', async () => {
    const { wrapper, store, id } = mountWindow()
    await wrapper.find('[data-testid="floating-window-minimize"]').trigger('click')
    expect(store.items[id].minimized).toBe(true)
    expect(wrapper.find('[data-testid="floating-window"]').exists()).toBe(false)

    store.restore(id)
    await nextTick()
    expect(wrapper.find('[data-testid="floating-window"]').exists()).toBe(true)
  })

  it('拖拽标题栏后一次性提交 bounds，并清理 transform / body 选择锁', async () => {
    const { wrapper, store, id } = mountWindow({ bounds: { x: 100, y: 100, width: 600, height: 400 } })
    expect(store.items[id].bounds).toEqual({ x: 100, y: 100, width: 600, height: 400 })

    drag(wrapper, [200, 150], [260, 190])
    await nextTick()

    expect(store.items[id].bounds.x).toBe(160)
    expect(store.items[id].bounds.y).toBe(140)
    const el = wrapper.find('[data-testid="floating-window"]').element as HTMLElement
    expect(el.style.transform).toBe('')
    expect(document.body.style.userSelect).toBe('')
  })

  it('拖拽过程中只改 transform，不写 bounds（不是每个 pointermove 都提交）', () => {
    const { wrapper, store, id } = mountWindow({ bounds: { x: 100, y: 100, width: 600, height: 400 } })
    const el = wrapper.find('[data-testid="floating-window"]').element as HTMLElement
    header(wrapper).dispatchEvent(pointer('pointerdown', { clientX: 200, clientY: 150, button: 0 }))
    window.dispatchEvent(pointer('pointermove', { clientX: 240, clientY: 170 }))
    window.dispatchEvent(pointer('pointermove', { clientX: 300, clientY: 220 }))

    expect(store.items[id].bounds).toEqual({ x: 100, y: 100, width: 600, height: 400 })
    expect(el.style.transform).toBe('translate(100px, 70px)')

    window.dispatchEvent(pointer('pointerup', { clientX: 300, clientY: 220 }))
    expect(store.items[id].bounds.x).toBe(200)
    expect(store.items[id].bounds.y).toBe(170)
  })

  it('拖拽时窗口被裁剪在视口内', () => {
    const { wrapper, store, id } = mountWindow({ bounds: { x: 100, y: 100, width: 600, height: 400 } })
    drag(wrapper, [200, 150], [5000, 5000])
    expect(store.items[id].bounds).toEqual({ x: 424, y: 368, width: 600, height: 400 })
  })

  it('allowOutside 时可拖出视口边界，同时保留最少可见标题栏', () => {
    const { wrapper, store, id } = mountWindow({ props: { allowOutside: true }, bounds: { x: 100, y: 100, width: 600, height: 400 } })
    drag(wrapper, [200, 150], [5000, 5000])
    // 1024x768 视口：右侧仅保留 88px、底部保留 38px 标题栏
    expect(store.items[id].bounds).toEqual({ x: 936, y: 730, width: 600, height: 400 })
    expect(store.items[id].bounds.x + 600).toBeGreaterThan(1024)

    drag(wrapper, [200, 150], [-5000, -5000])
    // 左侧可移出视口，仍保留 88px 可见；顶部不低于 0 保证标题栏可拖回
    expect(store.items[id].bounds).toEqual({ x: -512, y: 0, width: 600, height: 400 })
    expect(store.items[id].bounds.x).toBeLessThan(0)
  })

  it('右下角缩放手柄改变宽高，并遵守 minWidth / minHeight', async () => {
    const { wrapper, store, id } = mountWindow({ bounds: { x: 100, y: 100, width: 600, height: 400 } })
    resizeWith(wrapper, 'se', [500, 400], [600, 450])
    await nextTick()
    expect(store.items[id].bounds.width).toBe(700)
    expect(store.items[id].bounds.height).toBe(450)

    resizeWith(wrapper, 'se', [500, 400], [0, 0])
    await nextTick()
    expect(store.items[id].bounds.width).toBe(420)
    expect(store.items[id].bounds.height).toBe(320)
  })

  it('左/上边缘缩放手柄保持另一侧固定', async () => {
    const { wrapper, store, id } = mountWindow({ bounds: { x: 200, y: 150, width: 600, height: 400 } })

    resizeWith(wrapper, 'w', [300, 300], [350, 300])
    await nextTick()
    expect(store.items[id].bounds).toMatchObject({ x: 250, width: 550 })

    resizeWith(wrapper, 'n', [300, 200], [300, 250])
    await nextTick()
    expect(store.items[id].bounds).toMatchObject({ y: 200, height: 350 })
  })

  it('窗口宽度 < 768px 时自动全屏，拖拽/缩放被禁用', async () => {
    const { wrapper, store, id } = mountWindow({ bounds: { x: 100, y: 100, width: 600, height: 400 } })
    setViewport(375, 667)
    window.dispatchEvent(new Event('resize'))
    await nextTick()

    const root = wrapper.find('[data-testid="floating-window"]')
    expect(root.classes()).toContain('is-fullscreen')
    expect((root.element as HTMLElement).style.left).toBe('0px')
    expect((root.element as HTMLElement).style.width).toBe('100vw')
    expect(wrapper.find('[data-testid="floating-window-resize-se"]').exists()).toBe(false)

    drag(wrapper, [100, 100], [300, 300])
    expect(store.items[id].bounds).toEqual({ x: 100, y: 100, width: 600, height: 400 })
  })

  it('点击窗口任意位置置顶，层级来自 store', async () => {
    const pinia = createPinia()
    setActivePinia(pinia)
    const store = useWindowsStore()
    store.register('a', { title: 'A' })
    store.register('b', { title: 'B' })
    const wrapper = mount(FloatingWindow, {
      props: { id: 'a', title: 'A' },
      global: { plugins: [pinia] },
    })
    mounted.push(wrapper)
    const before = store.items.a.z
    await wrapper.find('[data-testid="floating-window"]').trigger('pointerdown')
    expect(store.items.a.z).toBeGreaterThan(before)
    expect(store.items.a.z).toBeGreaterThan(store.items.b.z)
    // 组件在 store 序号上叠加固定基准层级（800），保证高于页面标签栏/顶栏
    expect((wrapper.find('[data-testid="floating-window"]').element as HTMLElement).style.zIndex).toBe(String(800 + store.items.a.z))
  })

  it('closeOnEsc 时按 Esc 关闭', async () => {
    const { wrapper, store, id } = mountWindow({ props: { closeOnEsc: true } })
    window.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' }))
    await nextTick()
    expect(store.items[id].open).toBe(false)
    expect(wrapper.find('[data-testid="floating-window"]').exists()).toBe(false)
  })
})

describe('FloatingWindow 层级', () => {
  it('窗口 z-index 带固定基准，保持在页面标签栏与顶栏之上', async () => {
    const { wrapper, store } = mountWindow()
    await nextTick()
    const el = wrapper.find('[data-testid="floating-window"]').element as HTMLElement
    const z = Number(el.style.zIndex)
    expect(Number.isFinite(z)).toBe(true)
    // 页面标签栏 z-index 14、顶栏 15、侧边栏 20；窗口必须高于它们
    expect(z).toBeGreaterThan(20)
    expect(z).toBeGreaterThanOrEqual(800)
    // 置顶后仍然高于页面元素
    store.bringToFront('w1')
    await nextTick()
    expect(Number((wrapper.find('[data-testid="floating-window"]').element as HTMLElement).style.zIndex)).toBeGreaterThanOrEqual(800)
  })
})
