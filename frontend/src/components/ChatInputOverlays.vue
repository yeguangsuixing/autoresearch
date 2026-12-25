<template>
  <div v-if="mentionOpen || commandOpen || helpOpen" class="chat-input-overlays" data-testid="chat-input-overlays">
    <!-- @ 提及候选 -->
    <div v-if="mentionOpen" class="chat-input-popover" data-testid="chat-mention-panel" role="listbox" aria-label="提及对象">
      <div class="chat-input-popover-title">提及实验（↑↓ 选择 · Enter 插入 · Esc 关闭）</div>
      <div v-if="!mentionItems.length" class="chat-input-popover-empty" data-testid="chat-mention-empty">无匹配的提及对象</div>
      <button
        v-for="(it, i) in mentionItems"
        :key="it.key || it.insert || i"
        type="button"
        class="chat-input-option"
        :class="{ active: i === mentionIndex }"
        data-testid="chat-mention-item"
        role="option"
        :aria-selected="i === mentionIndex"
        @mouseenter="emit('hover-mention', i)"
        @mousedown.prevent
        @click="emit('select-mention', it)"
      >
        <b class="chat-input-option-title">{{ it.title || it.label }}</b>
        <small v-if="it.detail" class="chat-input-option-detail">{{ it.detail }}</small>
      </button>
    </div>

    <!-- / 本地命令面板 -->
    <div v-if="commandOpen" class="chat-input-popover" data-testid="chat-command-panel" role="listbox" aria-label="可用命令">
      <div class="chat-input-popover-title">本地命令（↑↓ 选择 · Enter 执行 · Esc 关闭）</div>
      <div v-if="!commandItems.length" class="chat-input-popover-empty" data-testid="chat-command-empty">无匹配命令</div>
      <button
        v-for="(c, i) in commandItems"
        :key="c.name"
        type="button"
        class="chat-input-option"
        :class="{ active: i === commandIndex }"
        data-testid="chat-command-item"
        :data-command="c.name"
        role="option"
        :aria-selected="i === commandIndex"
        @mouseenter="emit('hover-command', i)"
        @mousedown.prevent
        @click="emit('select-command', c)"
      >
        <b class="chat-input-option-title">/{{ c.name }}</b>
        <small class="chat-input-option-detail">{{ c.description }}</small>
      </button>
    </div>

    <!-- /help 命令说明 -->
    <div v-if="helpOpen" class="chat-input-popover" data-testid="chat-help-panel" role="dialog" aria-label="命令说明">
      <div class="chat-input-help-head">
        <div class="chat-input-popover-title">可用命令说明（Esc 关闭）</div>
        <button type="button" class="small" data-testid="chat-help-close" @click="emit('close-help')">关闭</button>
      </div>
      <ul class="chat-input-help-list">
        <li v-for="c in helpCommands" :key="c.name" :data-testid="'chat-help-item-' + c.name">
          <b>/{{ c.name }}</b>
          <span>{{ c.description }}</span>
        </li>
      </ul>
      <small class="chat-input-help-tip">输入 @ 可提及当前目标实验；↑ / ↓ 可召回输入历史。</small>
    </div>
  </div>
</template>

<script setup lang="ts">
import type { ChatCommand, ChatMention } from '../utils/useChatInput'

withDefaults(
  defineProps<{
    mentionOpen?: boolean
    mentionItems?: ChatMention[]
    mentionIndex?: number
    commandOpen?: boolean
    commandItems?: ChatCommand[]
    commandIndex?: number
    helpOpen?: boolean
    helpCommands?: ChatCommand[]
  }>(),
  {
    mentionOpen: false,
    mentionItems: () => [],
    mentionIndex: 0,
    commandOpen: false,
    commandItems: () => [],
    commandIndex: 0,
    helpOpen: false,
    helpCommands: () => [],
  },
)

const emit = defineEmits<{
  (e: 'select-mention', item: ChatMention): void
  (e: 'hover-mention', index: number): void
  (e: 'select-command', cmd: ChatCommand): void
  (e: 'hover-command', index: number): void
  (e: 'close-help'): void
}>()
</script>

<style scoped>
.chat-input-overlays {
  display: block;
  margin-bottom: 6px;
}
.chat-input-popover {
  border: 1px solid #cfdaea;
  border-radius: 10px;
  background: #fff;
  box-shadow: 0 6px 18px rgba(31, 56, 88, 0.12);
  padding: 6px;
  max-height: 260px;
  overflow: auto;
}
.chat-input-popover + .chat-input-popover {
  margin-top: 6px;
}
.chat-input-popover-title {
  font-size: 12px;
  color: #64748b;
  padding: 2px 6px 4px;
}
.chat-input-popover-empty {
  font-size: 12px;
  color: #94a3b8;
  padding: 6px;
}
.chat-input-option {
  display: flex;
  align-items: baseline;
  gap: 8px;
  width: 100%;
  text-align: left;
  border: 0;
  background: transparent;
  border-radius: 6px;
  padding: 5px 8px;
  cursor: pointer;
  font: inherit;
  color: inherit;
}
.chat-input-option.active,
.chat-input-option:hover {
  background: #eef4ff;
}
.chat-input-option-title {
  font-size: 13px;
  white-space: nowrap;
}
.chat-input-option-detail {
  font-size: 12px;
  color: #64748b;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.chat-input-help-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}
.chat-input-help-list {
  margin: 4px 0 4px;
  padding: 0 6px;
  list-style: none;
}
.chat-input-help-list li {
  display: flex;
  gap: 8px;
  padding: 3px 0;
  font-size: 13px;
}
.chat-input-help-list li b {
  white-space: nowrap;
}
.chat-input-help-list li span {
  color: #475569;
}
.chat-input-help-tip {
  display: block;
  padding: 0 6px 2px;
  color: #94a3b8;
  font-size: 12px;
}
</style>
