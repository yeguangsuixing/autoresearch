import { beforeEach, describe, expect, it } from 'vitest'
import { createPinia, setActivePinia } from 'pinia'
import { WINDOWS_STORAGE_KEY, clampBounds, useWindowsStore } from '../src/stores/windows'

function setViewport(width: number, height: number) {
  Object.defineProperty(window, 'innerWidth', { configurable: true, writable: true, value: width })
  Object.defineProperty(window, 'innerHeight', { configurable: true, writable: true, value: height })
}

function freshStore() {
  const pinia = createPinia()
  setActivePinia(pinia)
  return useWindowsStore()
}

function persisted(): Record<string, any> {
  return JSON.parse(window.localStorage.getItem(WINDOWS_STORAGE_KEY) || '{}')
}

beforeEach(() => {
  window.localStorage.clear()
  setViewport(1024, 768)
})

describe('windows store', () => {
  it('register 创建默认窗口并持久化 bounds/open/minimized', () => {
    const store = freshStore()
    store.register('chat', { title: '协调者对话', icon: '💬', path: '/goals/7', width: 640, height: 420 })

    const meta = store.items.chat
    expect(meta.title).toBe('协调者对话')
    expect(meta.icon).toBe('💬')
    expect(meta.path).toBe('/goals/7')
    expect(meta.open).toBe(true)
    expect(meta.minimized).toBe(false)
    expect(meta.bounds.width).toBe(640)
    expect(meta.bounds.height).toBe(420)
    expect(meta.z).toBeGreaterThan(0)

    const raw = persisted()
    expect(raw.chat.bounds).toEqual(meta.bounds)
    expect(raw.chat.open).toBe(true)
    expect(raw.chat.minimized).toBe(false)
  })

  it('刷新后从 localStorage 恢复坐标、尺寸与状态', () => {
    const first = freshStore()
    first.register('chat', { title: '协调者对话' })
    first.setBounds('chat', { x: 120, y: 90, width: 600, height: 400 })
    first.minimize('chat')

    const second = freshStore()
    second.register('chat', { title: '协调者对话' })

    expect(second.items.chat.bounds).toEqual({ x: 120, y: 90, width: 600, height: 400 })
    expect(second.items.chat.minimized).toBe(true)
    expect(second.items.chat.open).toBe(true)
  })

  it('视口裁剪：超大尺寸收敛到视口内，负坐标归零、过小尺寸抬到下限', () => {
    const store = freshStore()
    store.register('big', { title: '大窗', width: 5000, height: 5000 })
    expect(store.items.big.bounds.width).toBe(1024 - 16)
    expect(store.items.big.bounds.height).toBe(768 - 16)

    store.setBounds('big', { x: -999, y: -999, width: 100, height: 100 })
    const b = store.items.big.bounds
    expect(b.x).toBe(0)
    expect(b.y).toBe(0)
    expect(b.width).toBe(280)
    expect(b.height).toBe(200)

    store.setBounds('big', { x: 5000, y: 5000, width: 600, height: 400 })
    expect(store.items.big.bounds.x).toBe(1024 - 600)
    expect(store.items.big.bounds.y).toBe(768 - 400)

    expect(clampBounds({ x: -5, y: -5, width: 600, height: 400 }, 600, 400)).toEqual({ x: 0, y: 0, width: 600, height: 400 })
  })

  it('allowOutside：允许坐标移出视口并保留标题栏，刷新后保持', () => {
    const first = freshStore()
    first.register('chat', { title: '协调者对话', allowOutside: true })
    first.setBounds('chat', { x: 2000, y: 2000, width: 600, height: 400 })
    expect(first.items.chat.bounds).toEqual({ x: 936, y: 730, width: 600, height: 400 })
    first.setBounds('chat', { x: -2000, y: -2000, width: 600, height: 400 })
    expect(first.items.chat.bounds).toEqual({ x: -512, y: 0, width: 600, height: 400 })
    expect(persisted().chat.allowOutside).toBe(true)

    const second = freshStore()
    second.register('chat', { title: '协调者对话', allowOutside: true })
    expect(second.items.chat.bounds.x).toBe(-512)
    expect(second.items.chat.allowOutside).toBe(true)
  })

  it('minimize / restore：restoreSeq 递增、恢复为打开并置顶', () => {
    const store = freshStore()
    store.register('a', { title: 'A' })
    store.register('b', { title: 'B' })
    const initialZ = store.items.a.z

    store.minimize('a')
    expect(store.items.a.minimized).toBe(true)
    expect(store.restoreSeq).toBe(0)

    store.restore('a')
    expect(store.items.a.minimized).toBe(false)
    expect(store.items.a.open).toBe(true)
    expect(store.restoreSeq).toBe(1)
    expect(store.items.a.z).toBeGreaterThan(initialZ)
    expect(store.items.a.z).toBeGreaterThan(store.items.b.z)

    store.minimize('a')
    store.restore('a')
    expect(store.restoreSeq).toBe(2)
  })

  it('setOpen 关闭窗口，重新打开时取消最小化', () => {
    const store = freshStore()
    store.register('a', { title: 'A' })
    store.setOpen('a', false)
    expect(store.items.a.open).toBe(false)
    expect(persisted().a.open).toBe(false)

    store.minimize('a')
    store.setOpen('a', true)
    expect(store.items.a.open).toBe(true)
    expect(store.items.a.minimized).toBe(false)
  })

  it('unregister 删除窗口；updateMeta 更新标题/图标/路径', () => {
    const store = freshStore()
    store.register('a', { title: 'A' })
    store.updateMeta('a', { title: '新标题', icon: '★', path: '/goals/3' })
    expect(store.items.a.title).toBe('新标题')
    expect(store.items.a.icon).toBe('★')
    expect(store.items.a.path).toBe('/goals/3')
    expect(persisted().a).toBeTruthy()

    store.unregister('a')
    expect(store.items.a).toBeUndefined()
    expect(persisted().a).toBeUndefined()
  })
})
