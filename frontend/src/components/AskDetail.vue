<template>
  <div class="ask-detail">
    <div v-if="purpose" class="ask-detail-purpose">目的：{{ purpose }}</div>
    <div v-for="(item, qi) in questions" :key="qi" class="ask-detail-q">
      <div class="ask-detail-text">
        <span v-if="questions.length > 1" class="q-index">{{ qi + 1 }}.</span>{{ item.question }}
      </div>
      <ul v-if="item.options.length" class="ask-detail-options">
        <li v-for="(o, oi) in item.options" :key="oi">
          <b>{{ o.label }}</b>
          <small v-if="o.description">{{ o.description }}</small>
        </li>
      </ul>
    </div>
  </div>
</template>

<script setup lang="ts">
import type { AskQuestion } from '../utils/question'

defineProps<{
  purpose?: string
  questions: AskQuestion[]
}>()
</script>
