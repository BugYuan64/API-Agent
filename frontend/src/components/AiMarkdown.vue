<script setup lang="ts">
/** Render shared AI Markdown as escaped Vue text, including incomplete streamed blocks. */
import { computed } from 'vue'

const props = defineProps<{ text?: string | null }>()
type InlinePart = { kind: 'strong' | 'code' | 'span'; text: string }
type ReportBlock =
  | { kind: 'heading'; text: string }
  | { kind: 'paragraph'; parts: InlinePart[] }
  | { kind: 'list'; items: InlinePart[][] }
  | { kind: 'code'; code: string }

/** Preserve common inline emphasis without injecting model-provided HTML. */
function inline(line: string): InlinePart[] {
  return line.split(/(\*\*[^*]+\*\*|`[^`]+`)/g).filter(Boolean).map(part => {
    if (part.startsWith('**') && part.endsWith('**') && part.length > 4) {
      return { kind: 'strong', text: part.slice(2, -2) }
    }
    if (part.startsWith('`') && part.endsWith('`') && part.length > 2) {
      return { kind: 'code', text: part.slice(1, -1) }
    }
    return { kind: 'span', text: part }
  })
}

const blocks = computed<ReportBlock[]>(() => {
  const rawBlocks: { kind: 'heading' | 'paragraph' | 'list' | 'code'; lines: string[] }[] = []
  let inCode = false
  for (const raw of (props.text ?? '').split(/\r?\n/)) {
    const line = raw.trim()
    if (line.startsWith('```')) {
      inCode = !inCode
      if (inCode) rawBlocks.push({ kind: 'code', lines: [] })
    } else if (inCode) {
      rawBlocks.at(-1)?.lines.push(raw)
    } else if (line.startsWith('# ') || /^#{2,6}\s/.test(line)) {
      rawBlocks.push({ kind: 'heading', lines: [line.replace(/^#+\s+/, '')] })
    } else if (/^(?:[-*+] |\d+\. )/.test(line)) {
      const item = line.replace(/^(?:[-*+] |\d+\. )/, '')
      const previous = rawBlocks.at(-1)
      if (previous?.kind === 'list') previous.lines.push(item)
      else rawBlocks.push({ kind: 'list', lines: [item] })
    } else if (line) {
      rawBlocks.push({ kind: 'paragraph', lines: [line] })
    } else if (rawBlocks.at(-1)?.kind === 'list') {
      rawBlocks.push({ kind: 'paragraph', lines: [] })
    }
  }
  const output: ReportBlock[] = []
  for (const block of rawBlocks) {
    if (!block.lines.length) continue
    if (block.kind === 'heading') {
      output.push({ kind: 'heading', text: block.lines[0] })
    } else if (block.kind === 'code') {
      output.push({ kind: 'code', code: block.lines.join('\n') })
    } else if (block.kind === 'list') {
      output.push({ kind: 'list', items: block.lines.map(inline) })
    } else {
      output.push({ kind: 'paragraph', parts: inline(block.lines[0]) })
    }
  }
  return output
})
</script>

<template>
  <div class="ai-markdown">
    <template v-for="(block, index) in blocks" :key="index">
      <h3 v-if="block.kind === 'heading'">{{ block.text }}</h3>
      <ul v-else-if="block.kind === 'list'">
        <li v-for="(parts, lineIndex) in block.items" :key="lineIndex"><component v-for="(part, partIndex) in parts" :key="partIndex" :is="part.kind">{{ part.text }}</component></li>
      </ul>
      <pre v-else-if="block.kind === 'code'"><code>{{ block.code }}</code></pre>
      <p v-else><component v-for="(part, partIndex) in block.parts" :key="partIndex" :is="part.kind">{{ part.text }}</component></p>
    </template>
  </div>
</template>

<style scoped>
.ai-markdown { line-height: 1.65; overflow-wrap: anywhere; }
.ai-markdown h3 { margin: 12px 0 4px; font-size: 14px; color: var(--accent); }
.ai-markdown p, .ai-markdown ul { margin: 5px 0 8px; }
.ai-markdown ul { padding-inline-start: 22px; }
.ai-markdown code { background: var(--bg-subtle); padding: 1px 4px; border-radius: var(--radius-sm); }
.ai-markdown pre { white-space: pre-wrap; padding: 8px; background: var(--bg-subtle); border-radius: var(--radius-sm); }
</style>
