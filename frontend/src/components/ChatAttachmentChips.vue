<template>
  <div v-if="visible.length" class="chat-attachments" data-testid="chat-attachments">
    <span
      v-for="att in visible"
      :key="attKey(att)"
      class="chat-att-chip"
      :class="isImage(att) ? 'is-image' : 'is-text'"
      :data-testid="chipTestId"
      :data-attachment-id="att.id"
      :title="att.filename"
    >
      <template v-if="isImage(att)">
        <button
          type="button"
          class="chat-att-thumb-btn"
          :aria-label="`查看图片 ${att.filename}`"
          :disabled="!imageUrl(att)"
          @click="openPreview(att)"
        >
          <img
            v-if="imageUrl(att)"
            class="chat-att-thumb"
            :src="imageUrl(att)"
            :alt="att.filename"
            data-testid="chat-attachment-image"
          />
          <span v-else class="chat-att-thumb-fallback" data-testid="chat-attachment-image-pending">🖼</span>
        </button>
        <span class="chat-att-name">{{ att.filename }}</span>
      </template>
      <template v-else>
        <span class="chat-att-ico" aria-hidden="true">📄</span>
        <span class="chat-att-name">{{ att.filename }}</span>
      </template>
      <button
        v-if="removable"
        type="button"
        class="chat-att-remove"
        data-testid="chat-attachment-remove"
        :aria-label="`移除附件 ${att.filename}`"
        title="移除附件"
        @click="emit('remove', att.id)"
      >
        ×
      </button>
    </span>
    <div
      v-if="previewUrl"
      class="chat-att-preview"
      role="dialog"
      aria-label="附件大图预览"
      data-testid="chat-attachment-preview"
      @click="closePreview"
    >
      <img :src="previewUrl" :alt="previewName" />
      <button type="button" class="chat-att-preview-close" aria-label="关闭预览" @click.stop="closePreview">×</button>
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { releaseUploadBlobUrl, resolveUploadBlobUrl } from '../api/client'
import type { ChatAttachment } from '../api/types'

/**
 * 对话附件 chips / 图片缩略图（历史消息、排队气泡、待发送列表共用）。
 *
 * 鉴权取图：后端 GET /api/v1/uploads/{id} 只认 Authorization: Bearer 头（不支持 ?token=），
 * 所以图片必须带鉴权 fetch 成 blob 再 URL.createObjectURL；本组件按 url 引用计数缓存，
 * 卸载 / 附件变化时释放自己持有的引用，归零后由 client 统一 revokeObjectURL。
 */
const props = withDefaults(
  defineProps<{
    attachments?: ChatAttachment[] | null
    removable?: boolean
    chipTestId?: string
  }>(),
  { attachments: () => [], removable: false, chipTestId: 'chat-attachment-chip' },
)

const emit = defineEmits<{ (e: 'remove', id: number): void }>()

const visible = computed<ChatAttachment[]>(() =>
  Array.isArray(props.attachments) ? props.attachments.filter((a) => a && typeof a === 'object') : [],
)

function isImage(att: ChatAttachment): boolean {
  return att.kind === 'image' || String(att.mime || '').toLowerCase().startsWith('image/')
}

function attKey(att: ChatAttachment): string {
  return `${att.id}|${att.url || ''}`
}

const urls = ref<Record<string, string>>({})
const failed = ref<Record<string, true>>({})
const previewUrl = ref('')
const previewName = ref('')
// 持有引用：key -> 附件描述（用于卸载时释放引用）
const held = new Map<string, ChatAttachment>()
const inFlight = new Set<string>()

function imageUrl(att: ChatAttachment): string {
  return urls.value[attKey(att)] || ''
}

function syncAttachments() {
  const list = visible.value
  const keep = new Set<string>()
  for (const att of list) {
    if (!isImage(att)) continue
    const key = attKey(att)
    keep.add(key)
    if (held.has(key) || inFlight.has(key)) continue
    held.set(key, att)
    inFlight.add(key)
    resolveUploadBlobUrl(att)
      .then((u) => {
        if (!held.has(key)) return
        if (u) urls.value = { ...urls.value, [key]: u }
        else failed.value = { ...failed.value, [key]: true }
      })
      .catch(() => {
        if (!held.has(key)) return
        failed.value = { ...failed.value, [key]: true }
        // 取图失败：释放本次引用，避免引用计数泄漏
        held.delete(key)
        releaseUploadBlobUrl(att)
      })
      .finally(() => {
        inFlight.delete(key)
      })
  }
  for (const key of Array.from(held.keys())) {
    if (keep.has(key)) continue
    const att = held.get(key)
    held.delete(key)
    if (att) releaseUploadBlobUrl(att)
    if (key in urls.value) {
      const next = { ...urls.value }
      delete next[key]
      urls.value = next
    }
    if (key in failed.value) {
      const next = { ...failed.value }
      delete next[key]
      failed.value = next
    }
  }
}

watch(
  () => visible.value.map(attKey).join(','),
  () => syncAttachments(),
  { immediate: true },
)

function openPreview(att: ChatAttachment) {
  const u = imageUrl(att)
  if (!u) return
  previewUrl.value = u
  previewName.value = att.filename || '图片预览'
}

function closePreview() {
  previewUrl.value = ''
  previewName.value = ''
}

onBeforeUnmount(() => {
  for (const att of held.values()) releaseUploadBlobUrl(att)
  held.clear()
  inFlight.clear()
  closePreview()
})
</script>

<style scoped>
.chat-attachments { display: flex; flex-wrap: wrap; align-items: center; gap: 6px; margin-top: 4px; position: relative; }
.chat-att-chip { display: inline-flex; align-items: center; gap: 5px; max-width: 240px; padding: 2px 6px 2px 4px; border: 1px solid #d9e2ee; border-radius: 8px; background: #f7faff; color: #33475f; font-size: 12px; line-height: 1.5; }
.chat-att-chip.is-image { background: #f3f7ff; }
.chat-att-thumb-btn { display: inline-flex; align-items: center; justify-content: center; padding: 0; border: 0; background: transparent; cursor: zoom-in; }
.chat-att-thumb-btn:disabled { cursor: default; }
.chat-att-thumb { display: block; width: 40px; height: 40px; object-fit: cover; border-radius: 6px; border: 1px solid #c9dcff; }
.chat-att-thumb-fallback { display: inline-flex; align-items: center; justify-content: center; width: 40px; height: 40px; border-radius: 6px; background: #eef4ff; font-size: 18px; }
.chat-att-ico { flex: none; font-size: 13px; }
.chat-att-name { min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.chat-att-remove { flex: none; display: inline-flex; align-items: center; justify-content: center; width: 18px; height: 18px; padding: 0; border: 0; border-radius: 50%; background: #e8eef8; color: #52657d; font-size: 13px; line-height: 1; cursor: pointer; }
.chat-att-remove:hover { background: #d7e3f7; color: #2455cc; }
.chat-att-preview { position: fixed; inset: 0; z-index: 3000; display: flex; align-items: center; justify-content: center; padding: 24px; background: rgba(12, 22, 38, 0.72); cursor: zoom-out; }
.chat-att-preview img { max-width: min(92vw, 1100px); max-height: 88vh; border-radius: 8px; background: #fff; box-shadow: 0 12px 40px rgba(0, 0, 0, 0.35); }
.chat-att-preview-close { position: absolute; top: 16px; right: 20px; width: 32px; height: 32px; border: 0; border-radius: 50%; background: rgba(255, 255, 255, 0.9); color: #1c2f4a; font-size: 20px; line-height: 1; cursor: pointer; }
</style>
