<template>
  <div v-if="modelValue" class="review-overlay" data-testid="review-overlay" @click.self="close">
    <div
      class="review-dialog"
      :class="{ 'is-maximized': maximized, moving: movingWindow, resizing: !!resizingWindow }"
      data-testid="review-dialog"
      :style="dialogStyle"
    >
      <div
        class="between review-dialog-header"
        data-testid="review-dialog-header"
        @pointerdown="onHeaderPointerDown"
      >
        <div>
          <h2 style="margin: 0">变更审阅 <small v-if="data">· EXP-{{ data.experiment.serial }} · {{ data.experiment.kind_name }}</small></h2>
          <small class="muted">审阅 Agent 的代码与配置变更；{{ data?.note || '按片段编号，不代表源码行号' }}</small>
        </div>
        <div class="review-dialog-actions">
          <button
            class="icon-btn review-window-btn"
            data-testid="review-dialog-maximize"
            :title="maximized ? '还原' : '最大化'"
            :aria-label="maximized ? '还原' : '最大化'"
            :aria-pressed="maximized ? 'true' : 'false'"
            @click="toggleMaximize"
          >{{ maximized ? '❐' : '□' }}</button>
          <button class="primary" data-testid="review-back" @click="close">返回报告</button>
        </div>
      </div>

      <div class="row review-tools" style="margin-top: 10px">
        <span class="tag gray" data-testid="review-scope-label">当前实验改动</span>
        <input
          v-model.trim="q"
          class="review-search"
          data-testid="review-search"
          placeholder="搜索文件路径或代码关键词，例如 stage_39"
          @keyup.enter="reloadAll"
        />
        <button class="small" data-testid="review-search-btn" @click="reloadAll">搜索</button>
        <button class="small" :class="{ on: split }" data-testid="review-split-toggle" @click="split = !split">{{ split ? '左右对照' : '统一视图' }}</button>
        <details class="more-menu" data-testid="review-more-actions">
          <summary class="more-trigger" title="更多视图操作" aria-label="更多视图操作">更多 ⋯</summary>
          <div class="more-list" @click="closeMore">
            <button class="small" data-testid="review-fold-all" @click="foldAll">全部折叠</button>
            <button class="small" data-testid="review-expand-all" @click="expandPage">展开本页</button>
            <button class="small" data-testid="review-wrap-toggle" @click="wrap = !wrap">{{ wrap ? '关闭换行' : '自动换行' }}</button>
          </div>
        </details>
      </div>

      <div v-if="isSimulated" class="draft-banner" data-testid="review-simulated-note" style="margin-top: 8px">
        模拟模板/模拟实验改动，非真实工具改动
      </div>

      <div v-if="data" class="review-stats" data-testid="review-stats">
        <span>{{ data.stats.files }} 个匹配文件</span>
        <span style="color: #0b8a62">+{{ data.stats.additions }} 行</span>
        <span style="color: #b0322c">−{{ data.stats.deletions }} 行</span>
        <span>总变更：{{ data.stats.total_files }} 文件 / +{{ data.stats.total_additions }} / −{{ data.stats.total_deletions }}</span>
      </div>

      <div v-if="error" class="failure-box" role="alert">{{ error }}</div>
      <div v-if="loading && !data" class="empty">加载变更中…</div>

      <div v-else-if="data" ref="workEl" class="review-work" :class="{ 'is-loading': loading }" :style="{ '--files-width': filesWidth + 'px' }">
        <div class="review-files" data-testid="review-files">
          <div v-if="data.files.length" class="file-tree" role="tree" aria-label="变更文件树">
            <template v-for="node in visibleTreeNodes" :key="node.key">
              <button
                v-if="node.kind === 'dir'"
                type="button"
                class="tree-row tree-dir"
                :class="{ collapsed: !isDirOpen(node.path) }"
                :style="{ paddingLeft: (8 + node.depth * 14) + 'px' }"
                :data-testid="`review-dir-${node.path}`"
                role="treeitem"
                :aria-expanded="isDirOpen(node.path) ? 'true' : 'false'"
                :title="node.path"
                @click="toggleDir(node.path)"
              >
                <span class="tree-chevron" aria-hidden="true">{{ isDirOpen(node.path) ? '▾' : '▸' }}</span>
                <svg class="tree-icon folder-icon" viewBox="0 0 16 16" aria-hidden="true">
                  <path v-if="isDirOpen(node.path)" d="M1.5 4.2h4.2l1.1 1.2h7.7v7.1h-13z" />
                  <path v-else d="M1.5 4.2h4.2l1.1 1.2h7.7v1.2h-13zM1.5 6.6h13v5.9h-13z" />
                </svg>
                <span class="tree-name ellipsis">{{ node.name }}</span>
              </button>
              <button
                v-else
                type="button"
                class="tree-row tree-file"
                :class="{ on: node.file.index === fileIndex }"
                :style="{ paddingLeft: (8 + node.depth * 14 + 14) + 'px' }"
                :data-testid="'review-file-' + node.file.index"
                role="treeitem"
                :title="node.file.path"
                @click="selectFile(node.file.index)"
              >
                <span class="file-type-icon" :class="'ft-' + fileTypeOf(node.file.path).key" aria-hidden="true">{{ fileTypeOf(node.file.path).badge }}</span>
                <span class="tree-name ellipsis">{{ node.name }}</span>
                <span class="tree-diff" :title="`+${node.file.additions} / −${node.file.deletions} · ${node.file.hunks_total} 个变更块`">
                  <span class="diff-add">+{{ node.file.additions }}</span>
                  <span class="diff-del">−{{ node.file.deletions }}</span>
                </span>
              </button>
            </template>
          </div>
          <div v-if="!data.files.length" class="empty"><small>没有匹配的变更文件</small></div>
        </div>

        <div
          class="review-files-resizer"
          :class="{ dragging: draggingFiles }"
          data-testid="review-files-resizer"
          role="separator"
          aria-orientation="vertical"
          aria-label="调整文件树宽度"
          :aria-valuenow="filesWidth"
          :aria-valuemin="MIN_FILES_WIDTH"
          :aria-valuemax="maxFilesWidth"
          tabindex="0"
          title="拖动调整文件树宽度，双击恢复默认"
          @pointerdown="onResizerPointerDown"
          @keydown="onResizerKeydown"
          @dblclick="resetFilesWidth"
        ></div>

        <div v-if="data.selected" class="review-content" data-testid="review-content">
          <div class="review-file-sticky" data-testid="review-file-sticky">
            <div v-if="loading" class="review-loading" data-testid="review-content-loading">载入中…</div>
            <div class="between review-file-head">
              <div class="review-path-wrap">
                <span class="file-type-icon" :class="'ft-' + fileTypeOf(data.selected.path).key" aria-hidden="true">{{ fileTypeOf(data.selected.path).badge }}</span>
                <b class="ellipsis" data-testid="review-selected-path" :title="data.selected.path">{{ data.selected.path }}</b>
              </div>
              <div class="row review-file-nav">
                <small>+{{ data.selected.additions }} / −{{ data.selected.deletions }} · {{ data.selected.hunks_total }} 个变更块</small>
                <button class="icon-btn" data-testid="review-prev-file" :disabled="data.selected.index <= 0" title="上一个文件" aria-label="上一个文件" @click="selectFile(data.selected.index - 1)">‹</button>
                <button class="icon-btn" data-testid="review-next-file" :disabled="data.selected.index >= data.files.length - 1" title="下一个文件" aria-label="下一个文件" @click="selectFile(data.selected.index + 1)">›</button>
              </div>
            </div>
          </div>

          <div
            v-for="h in data.selected.hunks"
            :key="h.index"
            class="hunk"
            :data-testid="'review-hunk-' + h.index"
          >
            <button class="hunk-summary between" style="width: 100%; border: 0; border-radius: 0; background: #f1f5fb; font-weight: 600; font-size: 12px" @click="toggleHunk(h.index)">
              <span>{{ isOpen(h.index) ? '▾' : '▸' }} 变更块 {{ h.index + 1 }}</span>
              <span><span style="color: #b0322c">−{{ h.removed.length }}</span> <span style="color: #0b8a62">+{{ h.added.length }}</span></span>
            </button>
            <div v-if="isOpen(h.index)" class="hunk-body" :class="{ unified: !split, nowrap: !wrap }">
              <template v-if="split">
                <div class="hunk-col left">
                  <div v-for="(line, li) in h.removed" :key="'r' + li" class="line-del">{{ line }}</div>
                  <div v-if="!h.removed.length" class="muted"><small>（无删除）</small></div>
                </div>
                <div class="hunk-col right">
                  <div v-for="(line, li) in h.added" :key="'a' + li" class="line-add">{{ line }}</div>
                  <div v-if="!h.added.length" class="muted"><small>（无新增）</small></div>
                </div>
              </template>
              <template v-else>
                <div class="hunk-col" style="grid-column: 1 / -1">
                  <div v-for="(line, li) in h.lines" :key="li" :class="line.kind === 'add' ? 'line-add' : line.kind === 'del' ? 'line-del' : ''">{{ line.text }}</div>
                </div>
              </template>
            </div>
          </div>

          <div class="review-pager">
            <button class="small" :disabled="data.selected.page <= 1" data-testid="review-prev" @click="goPage(data.selected.page - 1)">‹ 上一页</button>
            <span>第 {{ data.selected.page }} / {{ data.selected.total_pages }} 页 · 每页 {{ data.selected.page_size }} 个变更块</span>
            <button class="small" :disabled="data.selected.page >= data.selected.total_pages" data-testid="review-next" @click="goPage(data.selected.page + 1)">下一页 ›</button>
          </div>
        </div>
        <div v-else class="empty">选择左侧文件查看变更</div>
      </div>

      <template v-if="!maximized">
        <div
          class="review-dialog-resize review-dialog-resize-r"
          data-testid="review-dialog-resize-r"
          aria-hidden="true"
          title="拖动调整弹窗宽度"
          @pointerdown="onWindowResizePointerDown('r', $event)"
        ></div>
        <div
          class="review-dialog-resize review-dialog-resize-b"
          data-testid="review-dialog-resize-b"
          aria-hidden="true"
          title="拖动调整弹窗高度"
          @pointerdown="onWindowResizePointerDown('b', $event)"
        ></div>
        <div
          class="review-dialog-resize review-dialog-resize-br"
          data-testid="review-dialog-resize-br"
          aria-hidden="true"
          title="拖动调整弹窗宽高"
          @pointerdown="onWindowResizePointerDown('br', $event)"
        ></div>
      </template>
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { api } from '../api/client'
import type { ReviewData } from '../api/types'
import { errText } from '../utils/format'

const props = defineProps<{ modelValue: boolean; experimentId: number }>()
const emit = defineEmits<{ (e: 'update:modelValue', v: boolean): void }>()

const scope = 'actual'
const q = ref('')
const fileIndex = ref(0)
const page = ref(1)
const split = ref(true)
const wrap = ref(true)
const data = ref<ReviewData | null>(null)
const loading = ref(false)
const error = ref('')
const openSet = ref<Set<number>>(new Set())
let loadSeq = 0
/** 接口返回 simulated / mode 标记时提示这是模拟模板/模拟实验改动，而非真实工具改动 */
const isSimulated = computed(() => {
  const d: any = data.value
  return !!d && (d.simulated === true || d.mode === 'sim')
})

/* ---------- 左侧 VS Code 风格文件树 ---------- */

interface TreeFileLeaf { file: any; name: string }
interface TreeBuildDir {
  dirs: Map<string, TreeBuildDir>
  files: TreeFileLeaf[]
  name: string
  path: string
}
interface TreeDirNode {
  kind: 'dir'
  key: string
  name: string
  path: string
  depth: number
  children: TreeEntry[]
}
interface TreeFileNode {
  kind: 'file'
  key: string
  name: string
  depth: number
  file: any
}
type TreeEntry = TreeDirNode | TreeFileNode

function makeTreeDir(name = '', path = ''): TreeBuildDir {
  return { dirs: new Map(), files: [], name, path }
}

function buildFileTree(files: any[]): TreeEntry[] {
  const root = makeTreeDir()
  for (const f of files || []) {
    const full = String(f?.path || '').replace(/\\/g, '/').replace(/^\/+|\/+$/g, '')
    const parts = full.split('/').filter(Boolean)
    if (!parts.length) continue
    let cur = root
    let acc = ''
    for (let i = 0; i < parts.length - 1; i++) {
      const seg = parts[i]
      acc = acc ? `${acc}/${seg}` : seg
      let child = cur.dirs.get(seg)
      if (!child) {
        child = makeTreeDir(seg, acc)
        cur.dirs.set(seg, child)
      }
      cur = child
    }
    cur.files.push({ file: f, name: parts[parts.length - 1] || full })
  }
  const walk = (dir: TreeBuildDir, depth: number): TreeEntry[] => {
    const out: TreeEntry[] = []
    const dirs = Array.from(dir.dirs.values()).sort((a, b) => a.name.localeCompare(b.name))
    for (const d of dirs) {
      out.push({
        kind: 'dir', key: `dir:${d.path}`, name: d.name, path: d.path, depth, children: walk(d, depth + 1),
      })
    }
    const leaves = [...dir.files].sort((a, b) => a.name.localeCompare(b.name))
    for (const leaf of leaves) {
      out.push({ kind: 'file', key: `file:${leaf.file?.index ?? leaf.name}`, name: leaf.name, depth, file: leaf.file })
    }
    return out
  }
  return walk(root, 0)
}

const collapsedDirs = ref<Set<string>>(new Set())
function isDirOpen(path: string): boolean {
  return !collapsedDirs.value.has(path)
}
function toggleDir(path: string) {
  const next = new Set(collapsedDirs.value)
  if (next.has(path)) next.delete(path)
  else next.add(path)
  collapsedDirs.value = next
}
const fileTree = computed<TreeEntry[]>(() => buildFileTree(data.value?.files || []))
const visibleTreeNodes = computed<TreeEntry[]>(() => {
  const out: TreeEntry[] = []
  const walk = (entries: TreeEntry[]) => {
    for (const entry of entries) {
      out.push(entry)
      if (entry.kind === 'dir' && isDirOpen(entry.path)) walk(entry.children)
    }
  }
  walk(fileTree.value)
  return out
})

interface FileTypeIcon { key: string; badge: string }
const FILE_TYPE_BY_EXT: Record<string, FileTypeIcon> = {
  py: { key: 'python', badge: 'PY' },
  pyw: { key: 'python', badge: 'PY' },
  yaml: { key: 'yaml', badge: 'YML' },
  yml: { key: 'yaml', badge: 'YML' },
  json: { key: 'json', badge: '{}' },
  jsonc: { key: 'json', badge: '{}' },
  json5: { key: 'json', badge: '{}' },
  md: { key: 'markdown', badge: 'MD' },
  markdown: { key: 'markdown', badge: 'MD' },
  txt: { key: 'text', badge: 'TXT' },
  rst: { key: 'text', badge: 'TXT' },
  sh: { key: 'shell', badge: 'SH' },
  bash: { key: 'shell', badge: 'SH' },
  zsh: { key: 'shell', badge: 'SH' },
  ps1: { key: 'powershell', badge: 'PS' },
  bat: { key: 'shell', badge: 'BAT' },
  js: { key: 'js', badge: 'JS' },
  mjs: { key: 'js', badge: 'JS' },
  cjs: { key: 'js', badge: 'JS' },
  jsx: { key: 'js', badge: 'JSX' },
  ts: { key: 'ts', badge: 'TS' },
  tsx: { key: 'ts', badge: 'TSX' },
  vue: { key: 'vue', badge: 'V' },
  html: { key: 'html', badge: '<>' },
  htm: { key: 'html', badge: '<>' },
  css: { key: 'css', badge: '#' },
  scss: { key: 'css', badge: '#' },
  less: { key: 'css', badge: '#' },
  toml: { key: 'config', badge: 'CFG' },
  ini: { key: 'config', badge: 'CFG' },
  cfg: { key: 'config', badge: 'CFG' },
  conf: { key: 'config', badge: 'CFG' },
  env: { key: 'config', badge: 'ENV' },
  log: { key: 'log', badge: 'LOG' },
  csv: { key: 'csv', badge: 'CSV' },
  tsv: { key: 'csv', badge: 'CSV' },
  png: { key: 'image', badge: 'IMG' },
  jpg: { key: 'image', badge: 'IMG' },
  jpeg: { key: 'image', badge: 'IMG' },
  gif: { key: 'image', badge: 'IMG' },
  svg: { key: 'image', badge: 'SVG' },
  webp: { key: 'image', badge: 'IMG' },
  ipynb: { key: 'notebook', badge: 'NB' },
  sql: { key: 'sql', badge: 'SQL' },
  go: { key: 'go', badge: 'GO' },
  rs: { key: 'rust', badge: 'RS' },
  c: { key: 'cpp', badge: 'C' },
  h: { key: 'cpp', badge: 'H' },
  cpp: { key: 'cpp', badge: 'C++' },
  hpp: { key: 'cpp', badge: 'C++' },
  java: { key: 'java', badge: 'JV' },
  pdf: { key: 'pdf', badge: 'PDF' },
  zip: { key: 'archive', badge: 'ZIP' },
  tar: { key: 'archive', badge: 'TAR' },
  gz: { key: 'archive', badge: 'GZ' },
  lock: { key: 'lock', badge: 'LCK' },
  dockerfile: { key: 'docker', badge: 'DKR' },
  makefile: { key: 'make', badge: 'MK' },
}
function fileTypeOf(path: string): FileTypeIcon {
  const full = String(path || '').replace(/\\/g, '/')
  const base = (full.split('/').pop() || full).toLowerCase()
  if (FILE_TYPE_BY_EXT[base]) return FILE_TYPE_BY_EXT[base]
  if (base.startsWith('dockerfile')) return { key: 'docker', badge: 'DKR' }
  if (base.startsWith('makefile')) return { key: 'make', badge: 'MK' }
  const dot = base.lastIndexOf('.')
  if (dot >= 0) {
    const ext = base.slice(dot + 1)
    if (FILE_TYPE_BY_EXT[ext]) return FILE_TYPE_BY_EXT[ext]
  }
  return { key: 'file', badge: '·' }
}

async function load() {
  if (!props.experimentId) return
  const seq = ++loadSeq
  loading.value = true
  error.value = ''
  try {
    const params = new URLSearchParams({
      scope,
      q: q.value,
      file: String(fileIndex.value),
      page: String(page.value),
      page_size: '20',
    })
    const res = await api.get<ReviewData>(`/experiments/${props.experimentId}/review?${params.toString()}`)
    // 快速切换文件时丢弃过期响应，避免选中的文件被旧结果覆盖
    if (seq !== loadSeq) return
    data.value = res
    openSet.value = new Set(res.selected ? res.selected.hunks.map((h) => h.index) : [])
  } catch (e) {
    if (seq !== loadSeq) return
    error.value = errText(e)
  } finally {
    if (seq === loadSeq) loading.value = false
  }
}

function reloadAll() {
  fileIndex.value = 0
  page.value = 1
  load()
}

function selectFile(idx: number) {
  if (idx === fileIndex.value && data.value?.selected?.index === idx) return
  fileIndex.value = idx
  page.value = 1
  load()
}

function goPage(p: number) {
  page.value = p
  load()
}

function isOpen(index: number) {
  return openSet.value.has(index)
}

function toggleHunk(index: number) {
  const next = new Set(openSet.value)
  if (next.has(index)) next.delete(index)
  else next.add(index)
  openSet.value = next
}

function foldAll() {
  openSet.value = new Set()
}

function expandPage() {
  openSet.value = new Set(data.value?.selected?.hunks.map((h) => h.index) || [])
}

/** 收进「更多 ⋯」的低频操作点击后自动收起菜单 */
function closeMore(e: MouseEvent) {
  const d = (e.currentTarget as HTMLElement | null)?.closest('details') as HTMLDetailsElement | null
  if (d) d.open = false
}

/* ---------- 左侧文件树宽度拖拽 ---------- */

const DEFAULT_FILES_WIDTH = 300
const MIN_FILES_WIDTH = 170
const MIN_CONTENT_WIDTH = 320
const MAX_FILES_RATIO = 0.55
const RESIZER_STEP = 16
const RESIZER_STEP_FAST = 48

const filesWidth = ref(DEFAULT_FILES_WIDTH)
const draggingFiles = ref(false)
const workEl = ref<HTMLElement | null>(null)
/** 最近一次测得的 .review-work 可用宽度（0 表示尚未测量，退化为 window.innerWidth） */
const layoutWidth = ref(0)
let dragStartX = 0
let dragStartWidth = DEFAULT_FILES_WIDTH

const effectiveLayoutWidth = computed(() => layoutWidth.value > 0 ? layoutWidth.value : (typeof window !== 'undefined' && window.innerWidth ? window.innerWidth : 1200))
const maxFilesWidth = computed(() => Math.max(
  MIN_FILES_WIDTH,
  Math.min(Math.floor(effectiveLayoutWidth.value * MAX_FILES_RATIO), effectiveLayoutWidth.value - MIN_CONTENT_WIDTH),
))

function measureLayout() {
  const w = workEl.value?.getBoundingClientRect().width || 0
  layoutWidth.value = w
}
function clampFilesWidth(v: number): number {
  return Math.min(maxFilesWidth.value, Math.max(MIN_FILES_WIDTH, Math.round(v)))
}
function applyFilesWidth(v: number) {
  filesWidth.value = clampFilesWidth(v)
}
function resetFilesWidth() {
  applyFilesWidth(DEFAULT_FILES_WIDTH)
}

function onResizerPointerMove(e: PointerEvent) {
  if (!draggingFiles.value) return
  applyFilesWidth(dragStartWidth + (e.clientX - dragStartX))
}
function stopResizeDrag() {
  if (typeof window !== 'undefined') {
    window.removeEventListener('pointermove', onResizerPointerMove)
    window.removeEventListener('pointerup', onResizerPointerUp)
    window.removeEventListener('pointercancel', onResizerPointerUp)
  }
  if (typeof document !== 'undefined') document.body.classList.remove('review-resizing')
  draggingFiles.value = false
}
function onResizerPointerUp() {
  stopResizeDrag()
}
function onResizerPointerDown(e: PointerEvent) {
  if (e.button !== undefined && e.button !== 0) return
  measureLayout()
  e.preventDefault()
  draggingFiles.value = true
  dragStartX = e.clientX
  dragStartWidth = filesWidth.value
  if (typeof document !== 'undefined') document.body.classList.add('review-resizing')
  window.addEventListener('pointermove', onResizerPointerMove)
  window.addEventListener('pointerup', onResizerPointerUp)
  window.addEventListener('pointercancel', onResizerPointerUp)
  try {
    ;(e.currentTarget as HTMLElement | null)?.setPointerCapture?.(e.pointerId)
  } catch { /* 忽略不支持 pointer capture 的环境 */ }
}
function onResizerKeydown(e: KeyboardEvent) {
  if (e.key !== 'ArrowLeft' && e.key !== 'ArrowRight') return
  e.preventDefault()
  measureLayout()
  const step = e.shiftKey ? RESIZER_STEP_FAST : RESIZER_STEP
  applyFilesWidth(filesWidth.value + (e.key === 'ArrowRight' ? step : -step))
}
function onWindowResize() {
  measureLayout()
  applyFilesWidth(filesWidth.value)
  syncViewport()
}

/* ---------- 弹窗窗口：拖拽移动 / 调整宽高 / 最大化还原 ---------- */

const MIN_WIN_WIDTH = 480
const MIN_WIN_HEIGHT = 320
const DEFAULT_WIN_RATIO = 0.92
const HEADER_DRAG_IGNORE = 'button,a,input,textarea,select,summary,label,[contenteditable="true"],[data-no-drag]'

type ResizeDir = 'r' | 'b' | 'br'
interface WinGeom { left: number; top: number; width: number; height: number }

const RESIZE_BODY_CLASS: Record<ResizeDir, string> = {
  r: 'review-window-resizing-ew',
  b: 'review-window-resizing-ns',
  br: 'review-window-resizing-nwse',
}

const maximized = ref(false)
const movingWindow = ref(false)
const resizingWindow = ref<'' | ResizeDir>('')
let winDragStart: WinGeom & { x: number; y: number } = { x: 0, y: 0, left: 0, top: 0, width: 0, height: 0 }
let restoreGeom: WinGeom | null = null

function viewportSize(): { w: number; h: number } {
  return {
    w: typeof window !== 'undefined' && window.innerWidth ? window.innerWidth : 1024,
    h: typeof window !== 'undefined' && window.innerHeight ? window.innerHeight : 768,
  }
}
const viewport = ref(viewportSize())

function clampNumber(v: number, min: number, max: number): number {
  return Math.min(max, Math.max(min, v))
}
function defaultGeometry(): WinGeom {
  const { w, h } = viewport.value
  const width = clampNumber(Math.round(w * DEFAULT_WIN_RATIO), Math.min(MIN_WIN_WIDTH, w), w)
  const height = clampNumber(Math.round(h * DEFAULT_WIN_RATIO), Math.min(MIN_WIN_HEIGHT, h), h)
  return { left: Math.round((w - width) / 2), top: Math.round((h - height) / 2), width, height }
}
function clampGeometry(g: WinGeom): WinGeom {
  const { w, h } = viewport.value
  const width = clampNumber(Math.round(g.width), Math.min(MIN_WIN_WIDTH, w), w)
  const height = clampNumber(Math.round(g.height), Math.min(MIN_WIN_HEIGHT, h), h)
  const left = clampNumber(Math.round(g.left), 0, Math.max(0, w - width))
  const top = clampNumber(Math.round(g.top), 0, Math.max(0, h - height))
  return { left, top, width, height }
}
const geom = ref<WinGeom>(defaultGeometry())
function setGeometry(g: WinGeom) {
  geom.value = clampGeometry(g)
}
function resetWindowGeometry() {
  maximized.value = false
  restoreGeom = null
  viewport.value = viewportSize()
  geom.value = defaultGeometry()
}
function syncViewport() {
  viewport.value = viewportSize()
  if (maximized.value) {
    if (restoreGeom) restoreGeom = clampGeometry(restoreGeom)
    return
  }
  geom.value = clampGeometry(geom.value)
}

const dialogStyle = computed(() => {
  if (maximized.value) {
    const { w, h } = viewport.value
    return { left: '0px', top: '0px', width: w + 'px', height: h + 'px' }
  }
  const g = geom.value
  return { left: g.left + 'px', top: g.top + 'px', width: g.width + 'px', height: g.height + 'px' }
})

function stopWindowMove() {
  if (typeof window !== 'undefined') {
    window.removeEventListener('pointermove', onWindowMove)
    window.removeEventListener('pointerup', stopWindowMove)
    window.removeEventListener('pointercancel', stopWindowMove)
  }
  if (typeof document !== 'undefined') document.body.classList.remove('review-window-moving')
  movingWindow.value = false
}
function onHeaderPointerDown(e: PointerEvent) {
  if (e.button !== undefined && e.button !== 0) return
  if (maximized.value) return
  const target = e.target as HTMLElement | null
  if (target?.closest?.(HEADER_DRAG_IGNORE)) return
  e.preventDefault()
  movingWindow.value = true
  winDragStart = { x: e.clientX, y: e.clientY, ...geom.value }
  if (typeof document !== 'undefined') document.body.classList.add('review-window-moving')
  window.addEventListener('pointermove', onWindowMove)
  window.addEventListener('pointerup', stopWindowMove)
  window.addEventListener('pointercancel', stopWindowMove)
  try {
    ;(e.currentTarget as HTMLElement | null)?.setPointerCapture?.(e.pointerId)
  } catch { /* 忽略不支持 pointer capture 的环境 */ }
}
function onWindowMove(e: PointerEvent) {
  if (!movingWindow.value) return
  const dx = e.clientX - winDragStart.x
  const dy = e.clientY - winDragStart.y
  setGeometry({
    left: winDragStart.left + dx,
    top: winDragStart.top + dy,
    width: winDragStart.width,
    height: winDragStart.height,
  })
}

function stopWindowResize() {
  if (typeof window !== 'undefined') {
    window.removeEventListener('pointermove', onWindowResizeMove)
    window.removeEventListener('pointerup', stopWindowResize)
    window.removeEventListener('pointercancel', stopWindowResize)
  }
  if (typeof document !== 'undefined') {
    for (const c of Object.values(RESIZE_BODY_CLASS)) document.body.classList.remove(c)
  }
  resizingWindow.value = ''
}
function onWindowResizePointerDown(dir: ResizeDir, e: PointerEvent) {
  if (e.button !== undefined && e.button !== 0) return
  if (maximized.value) return
  e.preventDefault()
  e.stopPropagation()
  resizingWindow.value = dir
  winDragStart = { x: e.clientX, y: e.clientY, ...geom.value }
  if (typeof document !== 'undefined') document.body.classList.add(RESIZE_BODY_CLASS[dir])
  window.addEventListener('pointermove', onWindowResizeMove)
  window.addEventListener('pointerup', stopWindowResize)
  window.addEventListener('pointercancel', stopWindowResize)
  try {
    ;(e.currentTarget as HTMLElement | null)?.setPointerCapture?.(e.pointerId)
  } catch { /* 忽略不支持 pointer capture 的环境 */ }
}
function onWindowResizeMove(e: PointerEvent) {
  const dir = resizingWindow.value
  if (!dir) return
  const dx = e.clientX - winDragStart.x
  const dy = e.clientY - winDragStart.y
  const { w, h } = viewport.value
  let width = winDragStart.width
  let height = winDragStart.height
  if (dir === 'r' || dir === 'br') width = winDragStart.width + dx
  if (dir === 'b' || dir === 'br') height = winDragStart.height + dy
  const minW = Math.min(MIN_WIN_WIDTH, w)
  const minH = Math.min(MIN_WIN_HEIGHT, h)
  width = clampNumber(Math.round(width), minW, Math.max(minW, w - winDragStart.left))
  height = clampNumber(Math.round(height), minH, Math.max(minH, h - winDragStart.top))
  geom.value = { left: winDragStart.left, top: winDragStart.top, width, height }
}

function toggleMaximize() {
  stopWindowMove()
  stopWindowResize()
  if (!maximized.value) {
    restoreGeom = { ...geom.value }
    maximized.value = true
  } else {
    maximized.value = false
    geom.value = clampGeometry(restoreGeom ? { ...restoreGeom } : defaultGeometry())
    restoreGeom = null
  }
}

function onWindowKeydown(e: KeyboardEvent) {
  if (e.key !== 'Escape' || !props.modelValue) return
  close()
}

watch(
  () => [props.modelValue, data.value],
  ([open, d]) => {
    if (!open) {
      stopResizeDrag()
      stopWindowMove()
      stopWindowResize()
      return
    }
    if (d) nextTick(() => { measureLayout(); applyFilesWidth(filesWidth.value) })
  },
)
onMounted(() => {
  window.addEventListener('resize', onWindowResize)
  window.addEventListener('keydown', onWindowKeydown)
  if (props.modelValue) nextTick(() => { measureLayout(); applyFilesWidth(filesWidth.value) })
})
onBeforeUnmount(() => {
  stopResizeDrag()
  stopWindowMove()
  stopWindowResize()
  window.removeEventListener('resize', onWindowResize)
  window.removeEventListener('keydown', onWindowKeydown)
})

/* 打开时重置状态并加载（放在窗口几何状态声明之后，避免 immediate 监听提前访问未初始化变量） */
watch(
  () => [props.modelValue, props.experimentId],
  ([open]) => {
    if (open && props.experimentId) {
      resetWindowGeometry()
      q.value = ''
      fileIndex.value = 0
      page.value = 1
      split.value = true
      wrap.value = true
      data.value = null
      openSet.value = new Set()
      collapsedDirs.value = new Set()
      load()
    }
  },
  { immediate: true },
)

function close() {
  emit('update:modelValue', false)
}
</script>

<style scoped>
.review-tools { gap: 8px; }
/* 右侧选中文件路径固定在滚动区域顶部 */
.review-content { position: relative; }
.review-file-sticky {
  position: sticky;
  top: 0;
  z-index: 4;
  background: #fff;
  padding: 2px 0 7px;
  margin-bottom: 2px;
  border-bottom: 1px solid #e6edf5;
  box-shadow: 0 4px 8px -8px rgba(23, 43, 77, .25);
}
.review-file-sticky .review-loading { margin-bottom: 4px; }
.review-file-head { align-items: center; gap: 10px; flex-wrap: wrap; min-height: 26px; }
.review-path-wrap { display: flex; align-items: center; gap: 6px; min-width: 0; flex: 1 1 260px; }
.review-path-wrap b { min-width: 0; font-size: 13px; }
.review-file-nav { align-items: center; gap: 6px; flex-wrap: nowrap; }

/* 左侧 VS Code 风格文件树 */
.file-tree { padding: 2px 0 6px; user-select: none; }
.review-files .tree-row {
  display: flex;
  align-items: center;
  gap: 4px;
  width: 100%;
  min-height: 24px;
  margin: 0;
  padding: 2px 6px 2px 8px;
  border: 0;
  border-radius: 4px;
  background: transparent;
  color: #33475f;
  font-size: 12px;
  line-height: 1.4;
  text-align: left;
  overflow-wrap: normal;
  cursor: pointer;
}
.review-files .tree-row:hover { background: #f1f5fb; }
.review-files .tree-row.tree-file.on { background: #e3eefc; color: #17304f; box-shadow: inset 2px 0 0 #2455cc; }
.review-files .tree-row.tree-dir { color: #243a56; font-weight: 500; }
.tree-chevron {
  flex: none;
  width: 12px;
  font-size: 10px;
  line-height: 1;
  color: #7b8da3;
  text-align: center;
}
.tree-icon { flex: none; width: 15px; height: 15px; }
.folder-icon { color: #c8a24a; fill: currentColor; }
.tree-row.tree-dir.collapsed .folder-icon { color: #d4b56d; }
.file-type-icon {
  flex: none;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 16px;
  height: 16px;
  border-radius: 3px;
  background: #8a94a6;
  color: #fff;
  font-size: 7px;
  font-weight: 700;
  letter-spacing: -.2px;
  line-height: 1;
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
  overflow: hidden;
}
.file-type-icon.ft-python { background: #3572a5; }
.file-type-icon.ft-yaml { background: #cb171e; }
.file-type-icon.ft-json { background: #8a7a12; }
.file-type-icon.ft-markdown { background: #519aba; }
.file-type-icon.ft-text { background: #7f8c9f; }
.file-type-icon.ft-shell { background: #4e8a3a; }
.file-type-icon.ft-powershell { background: #2f6fb0; }
.file-type-icon.ft-js { background: #9a8b13; }
.file-type-icon.ft-ts { background: #3178c6; }
.file-type-icon.ft-vue { background: #41b883; }
.file-type-icon.ft-html { background: #d9622b; }
.file-type-icon.ft-css { background: #2b6fb3; }
.file-type-icon.ft-config { background: #6b6f7a; }
.file-type-icon.ft-log { background: #7a6a55; }
.file-type-icon.ft-csv { background: #2c8a62; }
.file-type-icon.ft-image { background: #8a4fb0; }
.file-type-icon.ft-notebook { background: #e16b1f; }
.file-type-icon.ft-sql { background: #b5651d; }
.file-type-icon.ft-go { background: #00a0b0; }
.file-type-icon.ft-rust { background: #a55b2d; }
.file-type-icon.ft-cpp { background: #00599c; }
.file-type-icon.ft-java { background: #b07219; }
.file-type-icon.ft-pdf { background: #b0322c; }
.file-type-icon.ft-archive { background: #8b7b4f; }
.file-type-icon.ft-lock { background: #666f7d; }
.file-type-icon.ft-docker { background: #2496ed; }
.file-type-icon.ft-make { background: #6d5b45; }
.file-type-icon.ft-file { background: #9aa7b8; }
.tree-name { min-width: 0; flex: 1 1 auto; }
.tree-diff { flex: none; display: inline-flex; gap: 4px; font-size: 10px; font-family: ui-monospace, SFMono-Regular, Menlo, monospace; opacity: .9; }
.tree-diff .diff-add { color: #0b8a62; }
.tree-diff .diff-del { color: #b0322c; }
.review-search { flex: 1; min-width: 200px; }
.icon-btn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 24px;
  height: 24px;
  padding: 0;
  border: 1px solid #dce5ef;
  border-radius: 6px;
  background: #fff;
  color: #9aa7b8;
  font-size: 13px;
  line-height: 1;
  cursor: pointer;
}
.icon-btn:hover:not(:disabled) { border-color: #b9cdf0; background: #f7faff; color: #2455cc; }
.icon-btn:disabled { opacity: .5; cursor: default; }
.more-menu { position: relative; }
.more-trigger {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  list-style: none;
  cursor: pointer;
  padding: 3px 8px;
  border: 1px solid #d7e0ec;
  border-radius: 9px;
  font-size: 12px;
  color: #667890;
  background: #fff;
  user-select: none;
}
.more-trigger::-webkit-details-marker { display: none; }
.more-trigger:hover { background: #eef3ff; color: #2455cc; border-color: #c5d6f7; }
.more-menu[open] .more-trigger { background: #eef3ff; color: #2455cc; border-color: #c5d6f7; }
.more-list {
  position: absolute;
  right: 0;
  top: calc(100% + 4px);
  z-index: 5;
  display: flex;
  flex-direction: column;
  align-items: stretch;
  gap: 4px;
  min-width: 140px;
  padding: 6px;
  background: #fff;
  border: 1px solid #dde6f2;
  border-radius: 10px;
  box-shadow: 0 8px 24px -10px rgba(23, 43, 77, .35);
}
.more-list button { text-align: left; white-space: nowrap; }
.review-window-btn { font-size: 14px; color: #52657d; }
.review-window-btn:hover:not(:disabled) { color: #2455cc; }
</style>
