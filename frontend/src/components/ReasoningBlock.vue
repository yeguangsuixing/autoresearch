<template>
  <details v-if="hasText" class="reasoning-block" :class="{ streaming }" data-testid="reasoning-block">
    <summary class="reasoning-summary" data-testid="reasoning-summary">
      <span class="reasoning-title" data-testid="reasoning-title">{{ streaming ? '思考中…' : '思考过程' }}</span>
      <span class="reasoning-meta" data-testid="reasoning-meta">{{ metaText }}</span>
      <time v-if="time" class="reasoning-time" :datetime="time" data-testid="reasoning-time">{{ fmtDateTime(time) }}</time>
    </summary>
    <pre class="reasoning-text" data-testid="reasoning-text">{{ text }}</pre>
  </details>
</template>

<script setup lang="ts">
import { computed } from 'vue'
import { fmtDateTime } from '../utils/format'

const props = withDefaults(defineProps<{ text: string; streaming?: boolean; time?: string | null }>(), {
  streaming: false,
  time: null,
})

const hasText = computed(() => String(props.text || '').trim().length > 0)

const metaText = computed(() => {
  const raw = String(props.text || '')
  const chars = raw.trim().length
  const lines = raw.split(/\r?\n/).filter((l) => l.trim().length > 0).length || 1
  return `${chars} 字 · ${lines} 行`
})
</script>

<style scoped>
.reasoning-block {
  align-self: flex-start;
  max-width: 94%;
  margin: 2px 0 6px;
  background: #f7f9fd;
  border: 1px solid #e2e9f4;
  border-radius: 10px;
  font-size: 12px;
  color: #4b6384;
}
.reasoning-block.streaming {
  border-color: #c9dcff;
  background: #f4f8ff;
}
.reasoning-summary {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 6px 11px;
  cursor: pointer;
  user-select: none;
  list-style: none;
}
.reasoning-summary::-webkit-details-marker {
  display: none;
}
.reasoning-summary::before {
  content: '▸';
  font-size: 10px;
  color: #7d8ea6;
  transition: transform 0.15s ease;
}
.reasoning-block[open] > .reasoning-summary::before {
  transform: rotate(90deg);
}
.reasoning-title {
  font-weight: 600;
  color: #33475f;
}
.reasoning-meta {
  color: #7d8ea6;
  font-size: 11px;
}
.reasoning-time {
  margin-inline-start: auto;
  color: #7d8ea6;
  font-size: 11px;
  white-space: nowrap;
}
.reasoning-text {
  margin: 0;
  padding: 8px 11px 10px;
  border-top: 1px dashed #e2e9f4;
  white-space: pre-wrap;
  overflow-wrap: anywhere;
  font-family: inherit;
  font-size: 12px;
  line-height: 1.6;
  color: #4b6384;
  max-height: 320px;
  overflow: auto;
}
</style>