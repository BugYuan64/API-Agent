<script setup lang="ts">
/** Render shared AI Markdown safely as escaped Vue nodes: headings, paragraphs, lists, quotes, tables, code, and inline-SVG charts. */
import { computed } from 'vue'
import MarkdownChartBlock from './MarkdownChartBlock.vue'
import { parseMarkdownChart, type ParsedMarkdownChart } from '@/lib/markdownCharts'

const props = defineProps<{ text?: string | null }>()
type InlinePart = { kind: 'strong' | 'code' | 'span'; text: string }
type ReportBlock =
  | { kind: 'heading'; parts: InlinePart[] }
  | { kind: 'paragraph'; parts: InlinePart[] }
  | { kind: 'quote'; parts: InlinePart[] }
  | { kind: 'list'; items: InlinePart[][] }
  | { kind: 'table'; headers: InlinePart[][]; rows: InlinePart[][][] }
  | { kind: 'chart'; chart: ParsedMarkdownChart; raw: string; lang: string }
  | { kind: 'code'; code: string; lang: string }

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

function splitTableCells(line: string): string[] {
  let trimmed = line.trim()
  if (trimmed.startsWith('|')) trimmed = trimmed.slice(1)
  if (trimmed.endsWith('|')) trimmed = trimmed.slice(0, -1)
  return trimmed.split('|').map(cell => cell.trim())
}

function isTableSeparator(line: string): boolean {
  const cells = splitTableCells(line)
  return cells.length >= 2 && cells.every(c => /^:?-{2,}:?$/.test(c))
}

function looksLikeTableRow(line: string): boolean {
  return line.includes('|') && splitTableCells(line).length >= 2
}

const blocks = computed<ReportBlock[]>(() => {
  const lines = (props.text ?? '').split(/\r?\n/)
  const output: ReportBlock[] = []
  let i = 0

  while (i < lines.length) {
    const raw = lines[i]
    const line = raw.trim()

    // Fenced code / chart block
    if (line.startsWith('```')) {
      const lang = line.slice(3).trim().toLowerCase()
      const codeLines: string[] = []
      i++
      while (i < lines.length && !lines[i].trim().startsWith('```')) {
        codeLines.push(lines[i])
        i++
      }
      if (i < lines.length && lines[i].trim().startsWith('```')) i++
      const code = codeLines.join('\n')
      if (code.trim()) {
        const parsedChart = parseMarkdownChart(lang, code)
        if (parsedChart) {
          output.push({ kind: 'chart', chart: parsedChart, raw: code, lang })
        } else {
          output.push({ kind: 'code', code, lang })
        }
      }
      continue
    }

    // Markdown table (header + separator + >=1 row)
    if (
      looksLikeTableRow(line) &&
      i + 1 < lines.length &&
      isTableSeparator(lines[i + 1].trim())
    ) {
      const headerCells = splitTableCells(line).map(inline)
      i += 2
      const bodyRows: InlinePart[][][] = []
      while (i < lines.length && looksLikeTableRow(lines[i].trim())) {
        const rowCells = splitTableCells(lines[i].trim())
        while (rowCells.length < headerCells.length) rowCells.push('')
        bodyRows.push(rowCells.slice(0, headerCells.length).map(inline))
        i++
      }
      output.push({ kind: 'table', headers: headerCells, rows: bodyRows })
      continue
    }

    // Heading
    if (line.startsWith('# ') || /^#{2,6}\s/.test(line)) {
      output.push({ kind: 'heading', parts: inline(line.replace(/^#+\s+/, '')) })
      i++
      continue
    }

    // Blockquote
    if (line.startsWith('> ')) {
      const qLines: string[] = []
      while (i < lines.length && lines[i].trim().startsWith('>')) {
        qLines.push(lines[i].trim().replace(/^>\s?/, ''))
        i++
      }
      const joined = qLines.join(' ').trim()
      if (joined) output.push({ kind: 'quote', parts: inline(joined) })
      continue
    }

    // List
    if (/^(?:[-*+] |\d+\. )/.test(line)) {
      const items: InlinePart[][] = []
      while (i < lines.length && /^(?:[-*+] |\d+\. )/.test(lines[i].trim())) {
        items.push(inline(lines[i].trim().replace(/^(?:[-*+] |\d+\. )/, '')))
        i++
      }
      if (items.length) output.push({ kind: 'list', items })
      continue
    }

    // Paragraph
    if (line) {
      output.push({ kind: 'paragraph', parts: inline(line) })
    }
    i++
  }

  return output
})
</script>

<template>
  <div class="ai-markdown">
    <template v-for="(block, index) in blocks" :key="index">
      <h3 v-if="block.kind === 'heading'">
        <component v-for="(part, partIndex) in block.parts" :key="partIndex" :is="part.kind">{{ part.text }}</component>
      </h3>
      <ul v-else-if="block.kind === 'list'">
        <li v-for="(parts, lineIndex) in block.items" :key="lineIndex">
          <component v-for="(part, partIndex) in parts" :key="partIndex" :is="part.kind">{{ part.text }}</component>
        </li>
      </ul>
      <blockquote v-else-if="block.kind === 'quote'" class="md-quote">
        <component v-for="(part, partIndex) in block.parts" :key="partIndex" :is="part.kind">{{ part.text }}</component>
      </blockquote>
      <div v-else-if="block.kind === 'table'" class="md-table-wrap" data-testid="md-table-wrap">
        <table class="md-table" data-testid="md-table">
          <thead>
            <tr>
              <th v-for="(hParts, hIdx) in block.headers" :key="hIdx">
                <component v-for="(part, partIndex) in hParts" :key="partIndex" :is="part.kind">{{ part.text }}</component>
              </th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="(row, rIdx) in block.rows" :key="rIdx">
              <td v-for="(cParts, cIdx) in row" :key="cIdx">
                <component v-for="(part, partIndex) in cParts" :key="partIndex" :is="part.kind">{{ part.text }}</component>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
      <MarkdownChartBlock
        v-else-if="block.kind === 'chart'"
        :chart="block.chart"
        :raw="block.raw"
      />
      <pre v-else-if="block.kind === 'code'"><code>{{ block.code }}</code></pre>
      <p v-else>
        <component v-for="(part, partIndex) in block.parts" :key="partIndex" :is="part.kind">{{ part.text }}</component>
      </p>
    </template>
  </div>
</template>

<style scoped>
.ai-markdown { line-height: 1.65; overflow-wrap: anywhere; }
.ai-markdown h3 { margin: 10px 0 4px; font-size: 13.5px; color: var(--accent); }
.ai-markdown h3:first-child { margin-top: 0; }
.ai-markdown p, .ai-markdown ul { margin: 4px 0 7px; }
.ai-markdown p:last-child, .ai-markdown ul:last-child { margin-bottom: 0; }
.ai-markdown ul { padding-inline-start: 20px; }
.ai-markdown code { background: var(--bg-subtle); padding: 1px 4px; border-radius: var(--radius-sm); font-family: var(--font-mono); font-size: 0.92em; }
.ai-markdown pre { white-space: pre-wrap; padding: 8px; background: var(--bg-subtle); border-radius: var(--radius-sm); overflow-x: auto; }
.md-quote {
  margin: 6px 0;
  padding: 5px 10px;
  border-left: 3px solid var(--accent);
  background: var(--bg-canvas);
  color: var(--text-tertiary);
  font-size: 12.5px;
  border-radius: 0 6px 6px 0;
}
.md-table-wrap {
  margin: 8px 0;
  overflow-x: auto;
  border: 1.3px solid var(--border-default);
  border-radius: 8px;
  background: var(--bg-canvas);
}
.md-table {
  width: 100%;
  border-collapse: collapse;
  font-size: 12px;
  line-height: 1.45;
}
.md-table th,
.md-table td {
  padding: 5px 8px;
  border-bottom: 1px solid var(--border-subtle);
  text-align: left;
  vertical-align: top;
}
.md-table th {
  font-weight: 700;
  background: var(--bg-surface);
  color: var(--text-primary);
  white-space: nowrap;
}
.md-table tbody tr:last-child td {
  border-bottom: none;
}
</style>
