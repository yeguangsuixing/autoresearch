<template>
  <ul class="tool-list" :class="{ scrollable: scroll }" :data-testid="listTestid || undefined">
    <li
      v-for="(tool, idx) in tools"
      :key="tool.name + '-' + idx"
      class="tool-item"
      :data-testid="itemTestid || undefined"
    >
      <span class="tool-ico" aria-hidden="true">{{ toolIcon(tool.name) }}</span>
      <div class="tool-body">
        <div class="tool-head">
          <b class="tool-title">{{ toolLabel(tool.name) }}</b>
          <code class="tool-id" :data-testid="nameTestid || undefined">{{ tool.name }}</code>
        </div>
        <p v-if="tool.description" class="tool-desc">{{ tool.description }}</p>
        <details v-if="showParams && hasParams(tool)" class="tool-params" :data-testid="paramsTestid || undefined">
          <summary>参数</summary>
          <pre>{{ prettyJson(tool.parameters) }}</pre>
        </details>
      </div>
    </li>
  </ul>
</template>

<script setup lang="ts">
import { toolIcon, toolLabel } from '../utils/toolLabels'

export interface ToolEntry {
  name: string
  description?: string | null
  parameters?: any
}

withDefaults(defineProps<{
  tools: ToolEntry[]
  /** 列表是否需要内部滚动（嵌在对话信息区时开启） */
  scroll?: boolean
  /** 是否展示参数详情（执行者 Agent 的运行信息面板需要） */
  showParams?: boolean
  listTestid?: string
  itemTestid?: string
  nameTestid?: string
  paramsTestid?: string
}>(), {
  scroll: true,
  showParams: false,
  listTestid: '',
  itemTestid: '',
  nameTestid: '',
  paramsTestid: '',
})

function hasParams(tool: ToolEntry): boolean {
  const p = tool.parameters
  return !!p && typeof p === 'object' && Object.keys(p).length > 0
}

function prettyJson(value: any): string {
  try {
    return JSON.stringify(value, null, 2)
  } catch {
    return ''
  }
}
</script>

<style scoped>
.tool-list {
  list-style: none;
  margin: 6px 0;
  padding: 2px 2px 4px;
  display: grid;
  gap: 8px;
}
.tool-list.scrollable { max-height: 30vh; overflow: auto; }
.tool-item {
  display: flex;
  gap: 10px;
  padding: 9px 11px;
  border: 1px solid #e2ebf6;
  border-radius: 10px;
  background: #fff;
  transition: border-color .15s, box-shadow .15s;
}
.tool-item:hover { border-color: #c4d9f6; box-shadow: 0 2px 10px -8px rgba(20, 60, 120, .5); }
.tool-ico {
  flex: 0 0 auto;
  width: 24px;
  height: 24px;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  border-radius: 7px;
  background: #eaf2ff;
  color: #1d6ff2;
  font-size: 13px;
  line-height: 1;
}
.tool-body { min-width: 0; display: flex; flex-direction: column; gap: 3px; }
.tool-head { display: flex; align-items: baseline; gap: 8px; flex-wrap: wrap; }
.tool-title { font-size: 13px; color: #1c2f4a; }
.tool-id {
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
  font-size: 11px;
  color: #7b8ca6;
  background: #f4f7fc;
  border: 1px solid #e6edf7;
  border-radius: 5px;
  padding: 0 5px;
}
.tool-desc { margin: 0; color: #5c6f8a; font-size: 12px; line-height: 1.6; }
.tool-params { margin-top: 2px; }
.tool-params summary { cursor: pointer; color: #32588c; font-size: 12px; }
.tool-params pre {
  margin: 4px 0 0;
  max-height: 24vh;
  overflow: auto;
  white-space: pre-wrap;
  font: 12px/1.55 ui-monospace, SFMono-Regular, Menlo, monospace;
  background: #f7fafd;
  border: 1px solid #e6edf7;
  border-radius: 8px;
  padding: 8px 10px;
}
</style>
