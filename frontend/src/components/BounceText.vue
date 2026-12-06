<script setup lang="ts">
/**
 * 逐字跳跃入场文字组件（参考 Introduce glyphBounce）：
 * 将文本拆分为独立字形并按序赋予递增延迟，在页面加载、路由切换（playKey 变化）
 * 或滚入视口（scrollTrigger）时呈现从下方向上轻快波浪跳跃落位效果；
 * 支持多行自然换行（wrap）并完整保留原文本内容与 aria-label。
 */
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { findScrollParent, prefersReducedMotion } from '@/directives/scrollReveal'

interface GlyphToken {
  char: string
  index: number
}

interface TextSegment {
  kind: 'word' | 'glyph'
  glyphs: GlyphToken[]
}

const props = withDefaults(
  defineProps<{
    text: string
    playKey?: string | number
    baseDelay?: number
    stepMs?: number
    /** 允许较长标题自然换行，同时保持连续英文/数字单词不从中间折断。 */
    wrap?: boolean
    /** 设为 true 时在滚入视口后再触发从下往上逐字跳跃入场。 */
    scrollTrigger?: boolean
  }>(),
  {
    playKey: '',
    baseDelay: 20,
    stepMs: 26,
    wrap: false,
    scrollTrigger: false,
  },
)

const hostRef = ref<HTMLElement | null>(null)
const revealed = ref(!props.scrollTrigger)
let observer: IntersectionObserver | null = null

const chars = computed(() => Array.from(props.text))
const renderKey = computed(() => `${props.playKey}::${props.text}`)

/** 多行换行模式下按连续 ASCII 词块分组，避免英文/数字词在行尾从中间断开。 */
const segments = computed<TextSegment[]>(() => {
  const result: TextSegment[] = []
  const list = chars.value
  let i = 0
  while (i < list.length) {
    if (/[A-Za-z0-9._/-]/.test(list[i])) {
      const glyphs: GlyphToken[] = []
      while (i < list.length && /[A-Za-z0-9._/-]/.test(list[i])) {
        glyphs.push({ char: list[i], index: i })
        i += 1
      }
      result.push({ kind: 'word', glyphs })
    } else {
      result.push({ kind: 'glyph', glyphs: [{ char: list[i], index: i }] })
      i += 1
    }
  }
  return result
})

onMounted(() => {
  if (!props.scrollTrigger) return
  if (prefersReducedMotion() || typeof IntersectionObserver === 'undefined' || !hostRef.value) {
    revealed.value = true
    return
  }
  const scrollRoot = findScrollParent(hostRef.value)
  observer = new IntersectionObserver(
    (entries) => {
      for (const entry of entries) {
        if (entry.isIntersecting || entry.intersectionRatio > 0) {
          revealed.value = true
          observer?.disconnect()
          observer = null
          break
        }
      }
    },
    {
      root: scrollRoot,
      rootMargin: '0px 0px -12px 0px',
      threshold: 0.02,
    },
  )
  observer.observe(hostRef.value)
})

onBeforeUnmount(() => {
  observer?.disconnect()
  observer = null
})
</script>

<template>
  <span
    ref="hostRef"
    :key="renderKey"
    class="bounce-text"
    :class="{ 'is-wrap': wrap, 'is-waiting': scrollTrigger && !revealed }"
    :aria-label="text"
  ><template v-if="wrap"><template v-for="(seg, sIdx) in segments" :key="sIdx"><span
        v-if="seg.kind === 'word'"
        class="bounce-word"
        aria-hidden="true"
      ><span
          v-for="item in seg.glyphs"
          :key="item.index"
          class="bounce-glyph"
          :style="{
            '--glyph-index': item.index,
            '--glyph-base-delay': `${baseDelay}ms`,
            '--glyph-step': `${stepMs}ms`,
          }"
        >{{ item.char }}</span></span><span
        v-else
        class="bounce-glyph"
        :class="{ 'is-space': seg.glyphs[0].char === ' ' }"
        aria-hidden="true"
        :style="{
          '--glyph-index': seg.glyphs[0].index,
          '--glyph-base-delay': `${baseDelay}ms`,
          '--glyph-step': `${stepMs}ms`,
        }"
      >{{ seg.glyphs[0].char }}</span></template></template><template v-else><span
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
      >{{ char }}</span></template></span>
</template>
