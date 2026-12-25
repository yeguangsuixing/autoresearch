<template>
  <div class="doc-code">
    <div class="doc-code-bar">
      <span class="doc-code-label">{{ label || '代码' }}</span>
      <button type="button" class="small doc-copy" data-testid="doc-copy" @click="copy">
        {{ copied ? '已复制' : '复制' }}
      </button>
    </div>
    <pre class="doc-pre"><code>{{ code }}</code></pre>
  </div>
</template>

<script setup lang="ts">
import { ref } from 'vue'

const props = defineProps<{ code: string; label?: string }>()

const copied = ref(false)
let resetTimer: number | undefined

async function copy() {
  try {
    if (navigator.clipboard?.writeText) {
      await navigator.clipboard.writeText(props.code)
    } else {
      const el = document.createElement('textarea')
      el.value = props.code
      el.setAttribute('readonly', '')
      el.style.position = 'fixed'
      el.style.opacity = '0'
      document.body.appendChild(el)
      el.select()
      document.execCommand('copy')
      document.body.removeChild(el)
    }
    copied.value = true
    if (resetTimer) window.clearTimeout(resetTimer)
    resetTimer = window.setTimeout(() => {
      copied.value = false
    }, 1500)
  } catch {
    copied.value = false
  }
}
</script>

<style scoped>
.doc-code {
  margin: 10px 0;
  border: 1px solid #dbe4f2;
  border-radius: 12px;
  overflow: hidden;
  background: #0f1f36;
}
.doc-code-bar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding: 5px 10px;
  background: #172a44;
  border-bottom: 1px solid #243b5c;
}
.doc-code-label {
  font-size: 11.5px;
  color: #a9bed8;
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
}
.doc-copy {
  padding: 2px 8px;
  font-size: 11.5px;
  line-height: 1.5;
  color: #cfe0f7;
  background: #1e3555;
  border-color: #33517a;
}
.doc-copy:hover {
  color: #fff;
  background: #27466f;
  border-color: #4b6f9f;
}
.doc-pre {
  margin: 0;
  padding: 11px 14px;
  overflow: auto;
  color: #dbe8f8;
  background: #0f1f36;
  font: 12px/1.7 ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
  white-space: pre;
  tab-size: 2;
}
</style>
