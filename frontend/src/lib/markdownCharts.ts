/**
 * 纯前端零依赖 Markdown 图表解析器（支持 Mermaid pie / xychart-beta / flowchart / sequenceDiagram 与 JSON chart/echarts）。
 * 设计目标：
 * - 零外部 CDN、零 v-html 注入、对流式未闭合代码块安全降级（返回 null）；
 * - 供 MarkdownChartBlock.vue 渲染为手绘墨线极简风内联 SVG。
 */

export interface ParsedPieChart {
  kind: 'pie'
  title: string
  items: Array<{ label: string; value: number }>
}

export interface ParsedXyChart {
  kind: 'xy'
  title: string
  xAxis: string[]
  bars: number[]
  line: number[]
  yLabel: string
}

export interface ParsedFlowNode {
  id: string
  label: string
  shape: 'rect' | 'round' | 'diamond' | 'circle'
}

export interface ParsedFlowEdge {
  from: string
  to: string
  label: string
  dashed: boolean
}

export interface ParsedFlowChart {
  kind: 'flow'
  direction: 'TD' | 'LR'
  nodes: ParsedFlowNode[]
  edges: ParsedFlowEdge[]
}

export interface ParsedSequenceChart {
  kind: 'sequence'
  participants: Array<{ id: string; label: string }>
  messages: Array<{ from: string; to: string; label: string; dashed: boolean }>
}

export type ParsedMarkdownChart =
  | ParsedPieChart
  | ParsedXyChart
  | ParsedFlowChart
  | ParsedSequenceChart

const CHART_LANGS = new Set([
  'mermaid',
  'chart',
  'echarts',
  'bar',
  'pie',
  'line',
  'graph',
  'flowchart',
  'sequence',
])

function parseNumberList(raw: string): number[] {
  const inner = raw.replace(/^\[/, '').replace(/\]$/, '')
  return inner
    .split(',')
    .map(part => Number(part.trim()))
    .filter(n => Number.isFinite(n))
}

function parseLabelList(raw: string): string[] {
  const inner = raw.replace(/^\[/, '').replace(/\]$/, '')
  const results: string[] = []
  let current = ''
  let quote: string | null = null
  for (let i = 0; i < inner.length; i++) {
    const ch = inner[i]
    if (quote) {
      if (ch === quote) quote = null
      else current += ch
    } else if (ch === '"' || ch === "'") {
      quote = ch
    } else if (ch === ',') {
      if (current.trim()) results.push(current.trim())
      current = ''
    } else {
      current += ch
    }
  }
  if (current.trim()) results.push(current.trim())
  return results
}

function parseMermaidPie(lines: string[]): ParsedPieChart | null {
  let title = ''
  const first = lines[0] ?? ''
  const inlineTitle = first.match(/^pie(?:\s+showData)?\s+title\s+(.+)$/i)
  if (inlineTitle) title = inlineTitle[1].trim().replace(/^["']|["']$/g, '')

  const items: Array<{ label: string; value: number }> = []
  for (const raw of lines.slice(1)) {
    const line = raw.trim()
    if (!line || line.startsWith('%%')) continue
    const tMatch = line.match(/^title\s+(.+)$/i)
    if (tMatch) {
      title = tMatch[1].trim().replace(/^["']|["']$/g, '')
      continue
    }
    const itemMatch = line.match(/^["']?([^"':]+?)["']?\s*:\s*(-?\d+(?:\.\d+)?)\s*$/)
    if (itemMatch) {
      const val = Number(itemMatch[2])
      if (Number.isFinite(val) && val > 0) {
        items.push({ label: itemMatch[1].trim(), value: val })
      }
    }
  }
  if (items.length === 0) return null
  return { kind: 'pie', title: title || '分布统计', items }
}

function parseMermaidXy(lines: string[]): ParsedXyChart | null {
  let title = ''
  let yLabel = ''
  let xAxis: string[] = []
  let bars: number[] = []
  let lineVals: number[] = []

  for (const raw of lines.slice(1)) {
    const line = raw.trim()
    if (!line || line.startsWith('%%')) continue
    const tMatch = line.match(/^title\s+(.+)$/i)
    if (tMatch) {
      title = tMatch[1].trim().replace(/^["']|["']$/g, '')
      continue
    }
    const xMatch = line.match(/^x-axis\s+(\[.+\])$/i)
    if (xMatch) {
      xAxis = parseLabelList(xMatch[1])
      continue
    }
    const yMatch = line.match(/^y-axis\s+"?([^"\d\[]+)"?/i)
    if (yMatch) {
      yLabel = yMatch[1].trim()
      continue
    }
    const barMatch = line.match(/^bar\s+(\[.+\])$/i)
    if (barMatch) {
      bars = parseNumberList(barMatch[1])
      continue
    }
    const lnMatch = line.match(/^line\s+(\[.+\])$/i)
    if (lnMatch) {
      lineVals = parseNumberList(lnMatch[1])
    }
  }

  const count = Math.max(bars.length, lineVals.length)
  if (count === 0) return null
  if (xAxis.length < count) {
    for (let i = xAxis.length; i < count; i++) xAxis.push(`#${i + 1}`)
  }
  return {
    kind: 'xy',
    title: title || '指标统计图',
    xAxis: xAxis.slice(0, count),
    bars,
    line: lineVals,
    yLabel,
  }
}

function parseNodeToken(token: string): ParsedFlowNode | null {
  const clean = token.trim()
  if (!clean) return null
  // A((Circle)) | A([Round]) | A(Round) | A{Diamond} | A[Rect] | A
  const patterns: Array<[RegExp, ParsedFlowNode['shape']]> = [
    [/^([A-Za-z0-9_\u4e00-\u9fff-]+)\s*\(\((.+)\)\)$/, 'circle'],
    [/^([A-Za-z0-9_\u4e00-\u9fff-]+)\s*\(\[(.+)\]\)$/, 'round'],
    [/^([A-Za-z0-9_\u4e00-\u9fff-]+)\s*\((.+)\)$/, 'round'],
    [/^([A-Za-z0-9_\u4e00-\u9fff-]+)\s*\{(.+)\}$/, 'diamond'],
    [/^([A-Za-z0-9_\u4e00-\u9fff-]+)\s*\[(.+)\]$/, 'rect'],
  ]
  for (const [re, shape] of patterns) {
    const m = clean.match(re)
    if (m) {
      const label = m[2].trim().replace(/^["']|["']$/g, '')
      return { id: m[1].trim(), label: label || m[1].trim(), shape }
    }
  }
  const bare = clean.match(/^([A-Za-z0-9_\u4e00-\u9fff-]+)$/)
  if (bare) return { id: bare[1], label: bare[1], shape: 'rect' }
  return null
}

function parseMermaidFlow(lines: string[]): ParsedFlowChart | null {
  const head = (lines[0] ?? '').trim()
  const dirMatch = head.match(/^(?:flowchart|graph)\s+(TD|TB|LR|RL|BT)/i)
  const rawDir = (dirMatch?.[1] ?? 'TD').toUpperCase()
  const direction: 'TD' | 'LR' = rawDir === 'LR' || rawDir === 'RL' ? 'LR' : 'TD'

  const nodeMap = new Map<string, ParsedFlowNode>()
  const edges: ParsedFlowEdge[] = []

  const registerNode = (node: ParsedFlowNode) => {
    const prev = nodeMap.get(node.id)
    if (!prev || (prev.label === prev.id && node.label !== node.id)) {
      nodeMap.set(node.id, node)
    }
  }

  for (const raw of lines.slice(1)) {
    const line = raw.trim().replace(/;$/, '')
    if (!line || line.startsWith('%%') || /^(?:subgraph|end|style|classDef|class|linkStyle)\b/i.test(line)) {
      continue
    }
    // Split chained edges A --> B --> C
    const edgeRe = /\s*(-->|-.->|==>|--\s*([^->]+?)\s*-->)\s*(?:\|([^|]+)\|\s*)?/g
    let lastIdx = 0
    let prevNode: ParsedFlowNode | null = null
    let pendingEdge: { label: string; dashed: boolean } | null = null

    for (const match of line.matchAll(edgeRe)) {
      const matchStart = match.index ?? 0
      const seg = line.slice(lastIdx, matchStart).trim()
      const parsed = parseNodeToken(seg)
      if (parsed) {
        registerNode(parsed)
        if (prevNode && pendingEdge) {
          edges.push({
            from: prevNode.id,
            to: parsed.id,
            label: pendingEdge.label,
            dashed: pendingEdge.dashed,
          })
        }
        prevNode = parsed
      }
      const op = match[1] ?? '-->'
      const inlineLbl = (match[2] ?? match[3] ?? '').trim().replace(/^["']|["']$/g, '')
      pendingEdge = { label: inlineLbl, dashed: op.includes('-.') }
      lastIdx = matchStart + match[0].length
    }

    if (lastIdx > 0) {
      const tailSeg = line.slice(lastIdx).trim()
      const tailNode = parseNodeToken(tailSeg)
      if (tailNode) {
        registerNode(tailNode)
        if (prevNode && pendingEdge) {
          edges.push({
            from: prevNode.id,
            to: tailNode.id,
            label: pendingEdge.label,
            dashed: pendingEdge.dashed,
          })
        }
      }
    } else {
      const solo = parseNodeToken(line)
      if (solo) registerNode(solo)
    }
  }

  const nodes = Array.from(nodeMap.values())
  if (nodes.length === 0) return null
  return { kind: 'flow', direction, nodes: nodes.slice(0, 20), edges: edges.slice(0, 30) }
}

function parseMermaidSequence(lines: string[]): ParsedSequenceChart | null {
  const partMap = new Map<string, string>()
  const messages: Array<{ from: string; to: string; label: string; dashed: boolean }> = []

  const ensurePart = (id: string, label?: string) => {
    if (!partMap.has(id) || label) {
      partMap.set(id, (label || partMap.get(id) || id).trim())
    }
  }

  for (const raw of lines.slice(1)) {
    const line = raw.trim()
    if (!line || line.startsWith('%%')) continue
    const pMatch = line.match(/^(?:participant|actor)\s+([^\s]+)(?:\s+as\s+(.+))?$/i)
    if (pMatch) {
      ensurePart(pMatch[1].trim(), pMatch[2]?.trim())
      continue
    }
    const mMatch = line.match(/^([^\s:-]+)\s*(-->>|->>|-->|->)\s*([^\s:]+)\s*:\s*(.*)$/)
    if (mMatch) {
      const from = mMatch[1].trim()
      const arrow = mMatch[2]
      const to = mMatch[3].trim()
      const label = mMatch[4].trim()
      ensurePart(from)
      ensurePart(to)
      messages.push({ from, to, label, dashed: arrow.startsWith('--') })
    }
  }

  if (messages.length === 0) return null
  return {
    kind: 'sequence',
    participants: Array.from(partMap.entries()).map(([id, label]) => ({ id, label })).slice(0, 8),
    messages: messages.slice(0, 18),
  }
}

function parseJsonChart(code: string, langHint: string): ParsedMarkdownChart | null {
  let obj: unknown
  try {
    obj = JSON.parse(code)
  } catch {
    return null
  }
  if (!obj || typeof obj !== 'object' || Array.isArray(obj)) return null
  const rec = obj as Record<string, unknown>

  const title =
    typeof rec.title === 'string'
      ? rec.title
      : rec.title && typeof rec.title === 'object' && typeof (rec.title as Record<string, unknown>).text === 'string'
        ? String((rec.title as Record<string, unknown>).text)
        : ''

  // ECharts-like shape
  if (Array.isArray(rec.series) && rec.series.length > 0) {
    const firstSeries = rec.series[0] as Record<string, unknown>
    const sType = String(firstSeries?.type || langHint || 'bar').toLowerCase()
    const rawData = Array.isArray(firstSeries?.data) ? firstSeries.data : []
    if (sType === 'pie') {
      const items = rawData
        .map(d => {
          if (d && typeof d === 'object') {
            const o = d as Record<string, unknown>
            return { label: String(o.name ?? o.label ?? ''), value: Number(o.value) }
          }
          return null
        })
        .filter((x): x is { label: string; value: number } => Boolean(x && x.label && Number.isFinite(x.value) && x.value > 0))
      if (items.length > 0) return { kind: 'pie', title: title || '分布图', items }
    }
    const xRaw = rec.xAxis && typeof rec.xAxis === 'object' ? (rec.xAxis as Record<string, unknown>).data : null
    const xAxis = Array.isArray(xRaw) ? xRaw.map(String) : rawData.map((_, i) => `#${i + 1}`)
    const nums = rawData.map(v => (typeof v === 'object' && v !== null ? Number((v as Record<string, unknown>).value) : Number(v))).filter(Number.isFinite)
    if (nums.length > 0) {
      return {
        kind: 'xy',
        title: title || '统计图',
        xAxis: xAxis.slice(0, nums.length),
        bars: sType === 'line' ? [] : nums,
        line: sType === 'line' ? nums : [],
        yLabel: '',
      }
    }
  }

  // Simple chart JSON shape: { type, title, labels, values } or { type, data: [{ label, value }] }
  const chartType = String(rec.type || langHint || 'bar').toLowerCase()
  if (Array.isArray(rec.data)) {
    const pairs = rec.data
      .map(d => {
        if (!d || typeof d !== 'object') return null
        const o = d as Record<string, unknown>
        const label = String(o.label ?? o.name ?? o.x ?? '').trim()
        const value = Number(o.value ?? o.y ?? o.count)
        if (!label || !Number.isFinite(value)) return null
        return { label, value }
      })
      .filter((x): x is { label: string; value: number } => x !== null)
    if (pairs.length > 0) {
      if (chartType === 'pie' || chartType === 'donut') {
        const pos = pairs.filter(p => p.value > 0)
        if (pos.length > 0) return { kind: 'pie', title: title || '分布图', items: pos }
      }
      return {
        kind: 'xy',
        title: title || '统计图',
        xAxis: pairs.map(p => p.label),
        bars: chartType === 'line' ? [] : pairs.map(p => p.value),
        line: chartType === 'line' ? pairs.map(p => p.value) : [],
        yLabel: typeof rec.yLabel === 'string' ? rec.yLabel : '',
      }
    }
  }

  if (Array.isArray(rec.labels) && Array.isArray(rec.values)) {
    const labels = rec.labels.map(String)
    const values = rec.values.map(Number).filter(Number.isFinite)
    const n = Math.min(labels.length, values.length)
    if (n > 0) {
      if (chartType === 'pie' || chartType === 'donut') {
        const items = labels.slice(0, n).map((label, i) => ({ label, value: values[i] })).filter(x => x.value > 0)
        if (items.length > 0) return { kind: 'pie', title: title || '分布图', items }
      }
      return {
        kind: 'xy',
        title: title || '统计图',
        xAxis: labels.slice(0, n),
        bars: chartType === 'line' ? [] : values.slice(0, n),
        line: chartType === 'line' ? values.slice(0, n) : [],
        yLabel: typeof rec.yLabel === 'string' ? rec.yLabel : '',
      }
    }
  }

  return null
}

/** 解析 Markdown 围栏代码块中的 Mermaid / JSON 图表定义；不合法或流式未完成时返回 null。 */
export function parseMarkdownChart(lang: string, code: string): ParsedMarkdownChart | null {
  const cleanLang = (lang || '').trim().toLowerCase()
  const trimmed = (code || '').trim()
  if (!trimmed) return null

  const lines = trimmed.split(/\r?\n/).filter(l => l.trim().length > 0)
  if (lines.length === 0) return null
  const head = lines[0].trim()

  const looksLikeMermaid =
    cleanLang === 'mermaid' ||
    cleanLang === 'graph' ||
    cleanLang === 'flowchart' ||
    cleanLang === 'sequence' ||
    /^pie(?:\s|$)/i.test(head) ||
    /^xychart-beta\b/i.test(head) ||
    /^(?:flowchart|graph)\s+(?:TD|TB|LR|RL|BT)\b/i.test(head) ||
    /^sequenceDiagram\b/i.test(head)

  if (looksLikeMermaid) {
    if (/^pie(?:\s|$)/i.test(head)) return parseMermaidPie(lines)
    if (/^xychart-beta\b/i.test(head)) return parseMermaidXy(lines)
    if (/^(?:flowchart|graph)\b/i.test(head)) return parseMermaidFlow(lines)
    if (/^sequenceDiagram\b/i.test(head)) return parseMermaidSequence(lines)
  }

  if (CHART_LANGS.has(cleanLang) || (trimmed.startsWith('{') && cleanLang === 'json')) {
    return parseJsonChart(trimmed, cleanLang)
  }

  return null
}
