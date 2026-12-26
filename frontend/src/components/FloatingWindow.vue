<template>
  <div
    v-if="visible"
    ref="rootEl"
    class="floating-window"
    :class="{ 'is-fullscreen': isCompact }"
    data-testid="floating-window"
    :data-window-id="id"
    :style="rootStyle"
    @pointerdown.capture="onRootPointerDown"
  >
    <header
      class="fw-header"
      data-testid="floating-window-header"
      @pointerdown="onHeaderPointerDown"
    >
      <span v-if="displayIcon" class="fw-icon" aria-hidden="true">{{ displayIcon }}</span>
      <b class="fw-title" data-testid="floating-window-title">{{ displayTitle }}</b>
      <div class="fw-actions">
        <slot name="header-actions" />
        <button
          type="button"
          class="fw-btn fw-minimize"
          data-testid="floating-window-minimize"
          :aria-label="`最小化 ${displayTitle}`"
          title="最小化到顶栏"
          @click="onMinimize"
        >—</button>
        <button
          type="button"
          class="fw-btn fw-close"
          data-testid="floating-window-close"
          :aria-label="`关闭 ${displayTitle}`"
          title="关闭"
          @click="onClose"
        >×</button>
      </div>
    </header>
    <div class="fw-body" data-testid="floating-window-body">
      <slot />
    </div>
    <template v-if="resizable && !isCompact">
      <div
        v-for="dir in RESIZE_DIRS"
        :key="dir"
        :class="['fw-resize', `fw-resize-${dir}`]"
        :data-testid="`floating-window-resize-${dir}`"
        @pointerdown="onResizePointerDown($event, dir)"
      />
    </template>
  </div>
</template>

<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import type { CSSProperties } from 'vue'
import { useWindowsStore } from '../stores/windows'
import type { FloatingBounds } from '../stores/windows'

const props = withDefaults(
  defineProps<{
    id: string
    title: string
    icon?: string
    minWidth?: number
    minHeight?: number
    resizable?: boolean
    draggable?: boolean
    closeOnEsc?: boolean
    allowOutside?: boolean
  }>(),
  {
    icon: '',
    minWidth: 420,
    minHeight: 320,
    resizable: true,
    draggable: true,
    closeOnEsc: false,
    allowOutside: false,
  },
)

const emit = defineEmits<{ close: []; minimize: [] }>()

const RESIZE_DIRS = ['n', 's', 'e', 'w', 'ne', 'nw', 'se', 'sw'] as const
/** allowOutside 时最少保留在视口内的标题栏宽度 / 高度 */
const OUTSIDE_KEEP_X = 88
const OUTSIDE_KEEP_Y = 38
type ResizeDir = (typeof RESIZE_DIRS)[number]

const store = useWindowsStore()
const rootEl = ref<HTMLElement | null>(null)
const viewportWidth = ref(typeof window === 'undefined' ? 1280 : window.innerWidth)
const viewportHeight = ref(typeof window === 'undefined' ? 800 : window.innerHeight)

const meta = computed(() => store.items[props.id])
const visible = computed(() => Boolean(meta.value && meta.value.open && !meta.value.minimized))
const isCompact = computed(() => viewportWidth.value < 768)
const displayTitle = computed(() => meta.value?.title || props.title)
const displayIcon = computed(() => meta.value?.icon ?? props.icon)

function fitBounds(bounds: FloatingBounds): FloatingBounds {
  const vw = viewportWidth.value
  const vh = viewportHeight.value
  let width = Math.min(Math.max(bounds.width, props.minWidth), Math.max(props.minWidth, vw))
  let height = Math.min(Math.max(bounds.height, props.minHeight), Math.max(props.minHeight, vh))
  if (props.allowOutside) {
    // 允许拖出视口边界：横向保留一小段标题栏，纵向保留整个标题栏，便于拖回
    const keepX = Math.min(OUTSIDE_KEEP_X, width)
    const keepY = Math.min(OUTSIDE_KEEP_Y, height)
    let x = Math.min(Math.max(bounds.x, -(width - keepX)), Math.max(0, vw - keepX))
    let y = Math.min(Math.max(bounds.y, 0), Math.max(0, vh - keepY))
    return { x: Math.round(x), y: Math.round(y), width: Math.round(width), height: Math.round(height) }
  }
  let x = Math.min(Math.max(bounds.x, 0), Math.max(0, vw - width))
  let y = Math.min(Math.max(bounds.y, 0), Math.max(0, vh - height))
  return { x: Math.round(x), y: Math.round(y), width: Math.round(width), height: Math.round(height) }
}

const displayBounds = computed<FloatingBounds>(() => {
  if (isCompact.value) return { x: 0, y: 0, width: viewportWidth.value, height: viewportHeight.value }
  const base = meta.value?.bounds
  if (!base) return fitBounds({ x: 0, y: 0, width: props.minWidth, height: props.minHeight })
  return fitBounds(base)
})

/** 浮动窗口基准层级：高于顶栏(15)、页面标签栏(14)与侧边栏(20)，低于报告/评审等模态(2000+)。 */
const WINDOW_Z_BASE = 800

const rootStyle = computed<CSSProperties>(() => {
  if (isCompact.value) {
    return {
      left: '0px',
      top: '0px',
      width: '100vw',
      height: '100vh',
      zIndex: WINDOW_Z_BASE + (meta.value?.z ?? 1),
    }
  }
  const b = displayBounds.value
  return {
    left: `${b.x}px`,
    top: `${b.y}px`,
    width: `${b.width}px`,
    height: `${b.height}px`,
    zIndex: WINDOW_Z_BASE + (meta.value?.z ?? 1),
  }
})

/* ---------- 拖拽：只在 rAF 中改 transform，pointerup 一次性提交 ---------- */

interface DragState {
  pointerId?: number
  startX: number
  startY: number
  lastX: number
  lastY: number
  origin: FloatingBounds
  frame: number
  final: FloatingBounds
}

let drag: DragState | null = null
let bodyUserSelect = ''
let bodySelectLocked = false

function lockBodySelection() {
  if (bodySelectLocked || typeof document === 'undefined') return
  bodySelectLocked = true
  bodyUserSelect = document.body.style.userSelect
  document.body.style.userSelect = 'none'
  document.body.classList.add('orbit-window-interacting')
}

function unlockBodySelection() {
  if (!bodySelectLocked || typeof document === 'undefined') return
  bodySelectLocked = false
  document.body.style.userSelect = bodyUserSelect
  document.body.classList.remove('orbit-window-interacting')
}

function canStartDrag(ev: PointerEvent): boolean {
  if (!props.draggable || isCompact.value || !meta.value) return false
  if (ev.button != null && ev.button !== 0) return false
  const target = ev.target as HTMLElement | null
  if (target && typeof target.closest === 'function' && target.closest('button, a, input, select, textarea, [data-no-drag]')) {
    return false
  }
  return true
}

function onRootPointerDown() {
  if (meta.value) store.bringToFront(props.id)
}

function onHeaderPointerDown(ev: PointerEvent) {
  if (!canStartDrag(ev)) return
  ev.preventDefault()
  const bounds = displayBounds.value
  drag = {
    pointerId: ev.pointerId,
    startX: ev.clientX,
    startY: ev.clientY,
    lastX: ev.clientX,
    lastY: ev.clientY,
    origin: { ...bounds },
    frame: 0,
    final: { ...bounds },
  }
  try {
    ;(ev.currentTarget as HTMLElement | null)?.setPointerCapture?.(ev.pointerId)
  } catch {
    /* 部分环境不支持 pointer capture */
  }
  lockBodySelection()
  window.addEventListener('pointermove', onDragMove)
  window.addEventListener('pointerup', onDragUp)
  window.addEventListener('pointercancel', onDragUp)
}

function dragTarget(dx: number, dy: number): FloatingBounds {
  if (!drag) return { x: 0, y: 0, width: 0, height: 0 }
  return fitBounds({ ...drag.origin, x: drag.origin.x + dx, y: drag.origin.y + dy })
}

function applyDrag() {
  if (!drag) return
  drag.frame = 0
  const target = dragTarget(drag.lastX - drag.startX, drag.lastY - drag.startY)
  drag.final = target
  const el = rootEl.value
  if (!el) return
  el.style.transform = `translate(${target.x - drag.origin.x}px, ${target.y - drag.origin.y}px)`
}

function onDragMove(ev: PointerEvent) {
  if (!drag) return
  if (drag.pointerId != null && ev.pointerId != null && ev.pointerId !== drag.pointerId) return
  drag.lastX = ev.clientX
  drag.lastY = ev.clientY
  if (!drag.frame) drag.frame = requestAnimationFrame(applyDrag)
}

function finishDrag(ev?: PointerEvent) {
  if (!drag) return
  const state = drag
  if (state.frame) cancelAnimationFrame(state.frame)
  if (ev && ev.clientX != null && ev.clientY != null) {
    state.final = dragTarget(ev.clientX - state.startX, ev.clientY - state.startY)
  }
  drag = null
  const el = rootEl.value
  if (el) el.style.transform = ''
  window.removeEventListener('pointermove', onDragMove)
  window.removeEventListener('pointerup', onDragUp)
  window.removeEventListener('pointercancel', onDragUp)
  unlockBodySelection()
  const next = state.final
  if (next.x !== state.origin.x || next.y !== state.origin.y) {
    store.setBounds(props.id, next)
  }
}

function onDragUp(ev: PointerEvent) {
  finishDrag(ev)
}

/* ---------- 缩放：8 个手柄，同样 rAF 中更新尺寸，结束时提交 ---------- */

interface ResizeState {
  pointerId?: number
  dir: ResizeDir
  startX: number
  startY: number
  lastX: number
  lastY: number
  origin: FloatingBounds
  frame: number
  final: FloatingBounds
}

let resize: ResizeState | null = null

function composeResize(state: ResizeState, dx: number, dy: number): FloatingBounds {
  const origin = state.origin
  let x = origin.x
  let y = origin.y
  let width = origin.width
  let height = origin.height
  if (state.dir.includes('e')) width = origin.width + dx
  if (state.dir.includes('w')) {
    width = origin.width - dx
    x = origin.x + dx
  }
  if (state.dir.includes('s')) height = origin.height + dy
  if (state.dir.includes('n')) {
    height = origin.height - dy
    y = origin.y + dy
  }
  if (width < props.minWidth) {
    if (state.dir.includes('w')) x = origin.x + origin.width - props.minWidth
    width = props.minWidth
  }
  if (height < props.minHeight) {
    if (state.dir.includes('n')) y = origin.y + origin.height - props.minHeight
    height = props.minHeight
  }
  if (props.allowOutside) {
    // 允许窗口部分移出视口，但仍保留最少可见标题栏
    return fitBounds({ x, y, width, height })
  }
  // 保持整个窗口落在视口内；标题栏始终可见。
  if (x < 0) {
    width += x
    x = 0
  }
  if (y < 0) {
    height += y
    y = 0
  }
  if (x + width > viewportWidth.value) width = viewportWidth.value - x
  if (y + height > viewportHeight.value) height = viewportHeight.value - y
  width = Math.max(width, Math.min(props.minWidth, viewportWidth.value))
  height = Math.max(height, Math.min(props.minHeight, viewportHeight.value))
  return { x: Math.round(x), y: Math.round(y), width: Math.round(width), height: Math.round(height) }
}

function applyResize() {
  if (!resize) return
  resize.frame = 0
  const target = composeResize(resize, resize.lastX - resize.startX, resize.lastY - resize.startY)
  resize.final = target
  const el = rootEl.value
  if (!el) return
  el.style.left = `${target.x}px`
  el.style.top = `${target.y}px`
  el.style.width = `${target.width}px`
  el.style.height = `${target.height}px`
}

function onResizeMove(ev: PointerEvent) {
  if (!resize) return
  if (resize.pointerId != null && ev.pointerId != null && ev.pointerId !== resize.pointerId) return
  resize.lastX = ev.clientX
  resize.lastY = ev.clientY
  if (!resize.frame) resize.frame = requestAnimationFrame(applyResize)
}

function finishResize(ev?: PointerEvent) {
  if (!resize) return
  const state = resize
  if (state.frame) cancelAnimationFrame(state.frame)
  if (ev && ev.clientX != null && ev.clientY != null) {
    state.final = composeResize(state, ev.clientX - state.startX, ev.clientY - state.startY)
  }
  resize = null
  window.removeEventListener('pointermove', onResizeMove)
  window.removeEventListener('pointerup', onResizeUp)
  window.removeEventListener('pointercancel', onResizeUp)
  unlockBodySelection()
  store.setBounds(props.id, state.final)
}

function onResizeUp(ev: PointerEvent) {
  finishResize(ev)
}

function onResizePointerDown(ev: PointerEvent, dir: ResizeDir) {
  if (!props.resizable || isCompact.value || !meta.value) return
  if (ev.button != null && ev.button !== 0) return
  ev.preventDefault()
  ev.stopPropagation()
  store.bringToFront(props.id)
  const bounds = displayBounds.value
  resize = {
    pointerId: ev.pointerId,
    dir,
    startX: ev.clientX,
    startY: ev.clientY,
    lastX: ev.clientX,
    lastY: ev.clientY,
    origin: { ...bounds },
    frame: 0,
    final: { ...bounds },
  }
  try {
    ;(ev.currentTarget as HTMLElement | null)?.setPointerCapture?.(ev.pointerId)
  } catch {
    /* ignore */
  }
  lockBodySelection()
  window.addEventListener('pointermove', onResizeMove)
  window.addEventListener('pointerup', onResizeUp)
  window.addEventListener('pointercancel', onResizeUp)
}

/* ---------- 关闭 / 最小化 / 键盘 / 视口 ---------- */

function onClose() {
  store.setOpen(props.id, false)
  emit('close')
}

function onMinimize() {
  store.minimize(props.id)
  emit('minimize')
}

function onKeydown(ev: KeyboardEvent) {
  if (ev.key !== 'Escape' || !props.closeOnEsc) return
  if (!visible.value) return
  store.setOpen(props.id, false)
  emit('close')
}

function onViewportResize() {
  viewportWidth.value = window.innerWidth
  viewportHeight.value = window.innerHeight
}

onMounted(() => {
  // 独立使用时兜底注册，父组件也可以提前 register。
  if (!store.items[props.id]) {
    store.register(props.id, { title: props.title, icon: props.icon || undefined, allowOutside: props.allowOutside })
  }
  window.addEventListener('keydown', onKeydown)
  window.addEventListener('resize', onViewportResize)
})

onBeforeUnmount(() => {
  window.removeEventListener('keydown', onKeydown)
  window.removeEventListener('resize', onViewportResize)
  if (drag) finishDrag()
  if (resize) finishResize()
  unlockBodySelection()
})
</script>

<style scoped>
.floating-window {
  position: fixed;
  display: flex;
  flex-direction: column;
  min-width: 0;
  min-height: 0;
  background: #fff;
  border: 1px solid #cfd9e6;
  border-radius: 12px;
  box-shadow: 0 20px 48px -18px rgba(15, 35, 70, 0.45), 0 2px 8px rgba(15, 35, 70, 0.08);
  overflow: hidden;
  contain: layout paint;
  will-change: transform;
}
.floating-window.is-fullscreen {
  border: 0;
  border-radius: 0;
}
.fw-header {
  display: flex;
  align-items: center;
  gap: 8px;
  flex: 0 0 auto;
  height: 38px;
  padding: 0 8px 0 12px;
  background: linear-gradient(180deg, #f8fafd, #eef3fa);
  border-bottom: 1px solid #e0e7f0;
  cursor: move;
  user-select: none;
  touch-action: none;
}
.is-fullscreen .fw-header {
  cursor: default;
}
.fw-icon {
  flex: 0 0 auto;
  font-size: 14px;
  line-height: 1;
}
.fw-title {
  flex: 1;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-size: 13px;
  color: #1d2c44;
}
.fw-actions {
  display: flex;
  align-items: center;
  gap: 4px;
  flex: 0 0 auto;
}
.fw-btn {
  width: 26px;
  height: 24px;
  padding: 0;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  border: 0;
  border-radius: 6px;
  background: transparent;
  color: #5b6b80;
  font-size: 14px;
  line-height: 1;
  cursor: pointer;
}
.fw-btn:hover {
  background: #e6edf8;
  color: #2455cc;
}
.fw-close:hover {
  background: #ffeded;
  color: #b0322c;
}
.fw-body {
  flex: 1;
  min-height: 0;
  overflow: auto;
  contain: content;
  /* 内容与窗口边框留出呼吸空间；聊天区内层滚动不受影响 */
  padding: 12px 16px 14px;
  box-sizing: border-box;
}
.fw-resize {
  position: absolute;
  z-index: 2;
  touch-action: none;
}
.fw-resize-n {
  top: -3px;
  left: 10px;
  right: 10px;
  height: 6px;
  cursor: ns-resize;
}
.fw-resize-s {
  bottom: -3px;
  left: 10px;
  right: 10px;
  height: 6px;
  cursor: ns-resize;
}
.fw-resize-e {
  top: 10px;
  right: -3px;
  bottom: 10px;
  width: 6px;
  cursor: ew-resize;
}
.fw-resize-w {
  top: 10px;
  left: -3px;
  bottom: 10px;
  width: 6px;
  cursor: ew-resize;
}
.fw-resize-ne {
  top: -4px;
  right: -4px;
  width: 14px;
  height: 14px;
  cursor: nesw-resize;
}
.fw-resize-nw {
  top: -4px;
  left: -4px;
  width: 14px;
  height: 14px;
  cursor: nwse-resize;
}
.fw-resize-se {
  right: -4px;
  bottom: -4px;
  width: 16px;
  height: 16px;
  cursor: nwse-resize;
}
.fw-resize-sw {
  left: -4px;
  bottom: -4px;
  width: 14px;
  height: 14px;
  cursor: nesw-resize;
}
</style>
