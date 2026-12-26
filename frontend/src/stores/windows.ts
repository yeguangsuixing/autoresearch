import { defineStore } from 'pinia'
import { ref } from 'vue'

export interface FloatingBounds {
  x: number
  y: number
  width: number
  height: number
}

export interface FloatingMeta {
  id: string
  title: string
  icon?: string
  path?: string
  bounds: FloatingBounds
  open: boolean
  minimized: boolean
  z: number
  /** 是否允许拖出视口边界（保留一小段标题栏可见以便拖回） */
  allowOutside?: boolean
}

interface PersistedWindow {
  bounds: FloatingBounds
  open: boolean
  minimized: boolean
  allowOutside?: boolean
}

export const WINDOWS_STORAGE_KEY = 'orbit.windows'

const EDGE = 8
const MIN_WIDTH = 280
const MIN_HEIGHT = 200
/** allowOutside 时最少保留在视口内的标题栏宽度 / 高度 */
const OUTSIDE_KEEP_X = 88
const OUTSIDE_KEEP_Y = 38

function viewport(): { width: number; height: number } {
  if (typeof window === 'undefined') return { width: 1280, height: 800 }
  return {
    width: Math.max(320, Math.floor(window.innerWidth || 0)),
    height: Math.max(240, Math.floor(window.innerHeight || 0)),
  }
}

function finite(value: unknown, fallback: number): number {
  const n = Number(value)
  return Number.isFinite(n) ? n : fallback
}

/** 把窗口坐标与尺寸限制在当前视口内，保证标题栏始终可见；allowOutside 时允许拖出视口边界（保留少量可见区域）。 */
export function clampBounds(
  bounds?: Partial<FloatingBounds> | null,
  fallbackWidth = 720,
  fallbackHeight = 520,
  allowOutside = false,
): FloatingBounds {
  const vp = viewport()
  const maxWidth = Math.max(MIN_WIDTH, vp.width - EDGE * 2)
  const maxHeight = Math.max(MIN_HEIGHT, vp.height - EDGE * 2)
  const width = Math.min(Math.max(finite(bounds?.width, fallbackWidth), MIN_WIDTH), maxWidth)
  const height = Math.min(Math.max(finite(bounds?.height, fallbackHeight), MIN_HEIGHT), maxHeight)
  const defaultX = Math.max(EDGE, Math.round((vp.width - width) / 2))
  const defaultY = Math.max(EDGE, Math.round((vp.height - height) / 3))
  if (allowOutside) {
    const keepX = Math.min(OUTSIDE_KEEP_X, width)
    const keepY = Math.min(OUTSIDE_KEEP_Y, height)
    const xMin = -(width - keepX)
    const xMax = Math.max(0, vp.width - keepX)
    const yMin = 0
    const yMax = Math.max(0, vp.height - keepY)
    const x = Math.min(Math.max(finite(bounds?.x, defaultX), xMin), xMax)
    const y = Math.min(Math.max(finite(bounds?.y, defaultY), yMin), yMax)
    return { x: Math.round(x), y: Math.round(y), width: Math.round(width), height: Math.round(height) }
  }
  const x = Math.min(Math.max(finite(bounds?.x, defaultX), 0), Math.max(0, vp.width - width))
  const y = Math.min(Math.max(finite(bounds?.y, defaultY), 0), Math.max(0, vp.height - height))
  return { x: Math.round(x), y: Math.round(y), width: Math.round(width), height: Math.round(height) }
}

function readStorage(): Record<string, PersistedWindow> {
  if (typeof window === 'undefined') return {}
  try {
    const raw = window.localStorage.getItem(WINDOWS_STORAGE_KEY)
    if (!raw) return {}
    const data = JSON.parse(raw)
    if (!data || typeof data !== 'object') return {}
    const out: Record<string, PersistedWindow> = {}
    for (const [id, value] of Object.entries<any>(data)) {
      if (!value || typeof value !== 'object' || !value.bounds) continue
      const allowOutside = value.allowOutside === true
      out[id] = {
        bounds: clampBounds(value.bounds, undefined, undefined, allowOutside),
        open: value.open !== false,
        minimized: value.minimized === true,
        allowOutside,
      }
    }
    return out
  } catch {
    return {}
  }
}

function persist(items: Record<string, FloatingMeta>) {
  if (typeof window === 'undefined') return
  try {
    const data: Record<string, PersistedWindow> = {}
    for (const [id, meta] of Object.entries(items)) {
      data[id] = {
        bounds: { ...meta.bounds },
        open: meta.open,
        minimized: meta.minimized,
        allowOutside: meta.allowOutside === true,
      }
    }
    window.localStorage.setItem(WINDOWS_STORAGE_KEY, JSON.stringify(data))
  } catch {
    /* 隐私模式等场景下忽略持久化失败 */
  }
}

export interface RegisterWindowOptions {
  title: string
  icon?: string
  path?: string
  width?: number
  height?: number
  allowOutside?: boolean
}

export const useWindowsStore = defineStore('windows', () => {
  const items = ref<Record<string, FloatingMeta>>({})
  const restoreSeq = ref(0)
  // 每个 store 实例创建时读取一次本地快照，register 时按 id 恢复。
  const persisted = readStorage()
  let zTop = 10

  function nextZ(): number {
    zTop += 1
    return zTop
  }

  function touch(id: string): FloatingMeta | null {
    const meta = items.value[id]
    return meta ?? null
  }

  function register(id: string, opts: RegisterWindowOptions) {
    if (!id) return
    const stored = persisted[id]
    const existing = items.value[id]
    if (existing) {
      existing.title = opts.title
      if (opts.icon !== undefined) existing.icon = opts.icon
      if (opts.path !== undefined) existing.path = opts.path
      if (opts.allowOutside !== undefined) existing.allowOutside = opts.allowOutside
      persist(items.value)
      return
    }
    const width = finite(opts.width, 720)
    const height = finite(opts.height, 520)
    const allowOutside = opts.allowOutside === true
    const bounds = stored
      ? clampBounds(stored.bounds, width, height, allowOutside || stored.allowOutside === true)
      : clampBounds({ width, height }, width, height, allowOutside)
    items.value[id] = {
      id,
      title: opts.title,
      icon: opts.icon,
      path: opts.path,
      bounds,
      open: stored ? stored.open : true,
      minimized: stored ? stored.minimized : false,
      z: nextZ(),
      allowOutside,
    }
    persist(items.value)
  }

  function unregister(id: string) {
    if (!items.value[id]) return
    delete items.value[id]
    persist(items.value)
  }

  function setBounds(id: string, bounds: FloatingBounds) {
    const meta = touch(id)
    if (!meta) return
    meta.bounds = clampBounds(bounds, meta.bounds.width, meta.bounds.height, meta.allowOutside === true)
    persist(items.value)
  }

  function setOpen(id: string, open: boolean) {
    const meta = touch(id)
    if (!meta) return
    meta.open = open
    if (open) meta.minimized = false
    persist(items.value)
  }

  function minimize(id: string) {
    const meta = touch(id)
    if (!meta) return
    meta.minimized = true
    persist(items.value)
  }

  function bringToFront(id: string) {
    const meta = touch(id)
    if (!meta) return
    meta.z = nextZ()
  }

  function restore(id: string) {
    const meta = touch(id)
    if (!meta) return
    meta.minimized = false
    meta.open = true
    bringToFront(id)
    restoreSeq.value += 1
    persist(items.value)
  }

  function updateMeta(id: string, patch: Partial<Pick<FloatingMeta, 'title' | 'icon' | 'path'>>) {
    const meta = touch(id)
    if (!meta) return
    if (patch.title !== undefined) meta.title = patch.title
    if (patch.icon !== undefined) meta.icon = patch.icon
    if (patch.path !== undefined) meta.path = patch.path
    persist(items.value)
  }

  return {
    items,
    restoreSeq,
    register,
    unregister,
    setBounds,
    setOpen,
    minimize,
    restore,
    bringToFront,
    updateMeta,
  }
})
