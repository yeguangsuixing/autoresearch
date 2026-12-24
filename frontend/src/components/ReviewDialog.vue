<template>
  <div v-if="modelValue" class="review-overlay" data-testid="review-overlay" @click.self="close">
    <div class="review-dialog">
      <div class="between">
        <div>
          <h2 style="margin: 0">变更审阅 <small v-if="data">· EXP-{{ data.experiment.serial }} · {{ data.experiment.kind_name }}</small></h2>
          <small class="muted">审阅 Agent 的代码与配置变更；{{ data?.note || '按片段编号，不代表源码行号' }}</small>
        </div>
        <button class="primary" data-testid="review-back" @click="close">返回报告</button>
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

      <div v-else-if="data" class="review-work" :class="{ 'is-loading': loading }">
        <div class="review-files" data-testid="review-files">
          <button
            v-for="f in data.files"
            :key="f.index"
            :class="{ on: f.index === fileIndex }"
            :data-testid="'review-file-' + f.index"
            @click="selectFile(f.index)"
          >
            <div class="ellipsis" :title="f.path">{{ f.path }}</div>
            <small>+{{ f.additions }} / −{{ f.deletions }} · {{ f.hunks_total }} 块</small>
          </button>
          <div v-if="!data.files.length" class="empty"><small>没有匹配的变更文件</small></div>
        </div>

        <div v-if="data.selected" class="review-content">
          <div v-if="loading" class="review-loading" data-testid="review-content-loading">载入中…</div>
          <div class="between">
            <b data-testid="review-selected-path">{{ data.selected.path }}</b>
            <div class="row">
              <small>+{{ data.selected.additions }} / −{{ data.selected.deletions }} · {{ data.selected.hunks_total }} 个变更块</small>
              <button class="icon-btn" data-testid="review-prev-file" :disabled="data.selected.index <= 0" title="上一个文件" aria-label="上一个文件" @click="selectFile(data.selected.index - 1)">‹</button>
              <button class="icon-btn" data-testid="review-next-file" :disabled="data.selected.index >= data.files.length - 1" title="下一个文件" aria-label="下一个文件" @click="selectFile(data.selected.index + 1)">›</button>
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
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed, ref, watch } from 'vue'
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

watch(
  () => [props.modelValue, props.experimentId],
  ([open]) => {
    if (open && props.experimentId) {
      q.value = ''
      fileIndex.value = 0
      page.value = 1
      split.value = true
      wrap.value = true
      data.value = null
      openSet.value = new Set()
      load()
    }
  },
  { immediate: true },
)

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

function close() {
  emit('update:modelValue', false)
}
</script>

<style scoped>
.review-tools { gap: 8px; }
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
</style>
