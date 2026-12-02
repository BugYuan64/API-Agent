<script setup lang="ts">
/**
 * 逐字跳跃入场文字组件（参考 Introduce glyphBounce）：
 * 将文本拆分为独立字形并按序赋予递增延迟，在页面加载或路由切换（playKey 变化）时
 * 呈现轻快的波浪跳跃落位效果；完整保留原文本内容以兼容屏幕阅读器与文本检索。
 */
import { computed } from 'vue'

const props = withDefaults(
  defineProps<{
    text: string
    playKey?: string | number
    baseDelay?: number
    stepMs?: number
  }>(),
  {
    playKey: '',
    baseDelay: 20,
    stepMs: 26,
  },
)

const chars = computed(() => Array.from(props.text))
const renderKey = computed(() => `${props.playKey}::${props.text}`)
</script>

<template>
  <span :key="renderKey" class="bounce-text" :aria-label="text">
    <span
      v-for="(char, index) in chars"
      :key="index"
      class="bounce-glyph"
      :class="{ 'is-space': char === ' ' }"
      aria-hidden="true"
      :style="{
        '--glyph-index': index,
        '--glyph-base-delay': `${baseDelay}ms`,
        '--glyph-step': `${stepMs}ms`,
      }"
    >{{ char }}</span>
  </span>
</template>
