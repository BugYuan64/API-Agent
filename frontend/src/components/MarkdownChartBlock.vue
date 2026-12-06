<script setup lang="ts">
/**
 * 将 AiMarkdown 解析出的 Mermaid / JSON 图表渲染为手绘墨线极简风内联 SVG，并支持一键切换查看源码。
 */
import { computed, ref, useId } from 'vue'
import type { ParsedMarkdownChart } from '@/lib/markdownCharts'

const props = defineProps<{
  chart: ParsedMarkdownChart
  raw: string
}>()

const showSource = ref(false)
const uid = useId()
const flowArrowId = `md-ink-arrow-${uid}`
const seqArrowId = `md-seq-arrow-${uid}`

const PIE_PALETTE = [
  'var(--success)',
  'var(--danger)',
  'var(--accent)',
  'var(--warning)',
  'var(--text-tertiary)',
  'var(--ink-stroke)',
]

function pieColorFor(label: string, idx: number): string {
  const low = label.toLowerCase()
  if (low.includes('通过') || low.includes('pass') || low.includes('成功') || low.includes('200')) {
    return 'var(--success)'
  }
  if (low.includes('失败') || low.includes('fail') || low.includes('错误') || low.includes('500')) {
    return 'var(--danger)'
  }
  if (low.includes('跳过') || low.includes('skip')) {
    return 'var(--text-tertiary)'
  }
  if (low.includes('不足') || low.includes('warn') || low.includes('待')) {
    return 'var(--warning)'
  }
  return PIE_PALETTE[idx % PIE_PALETTE.length]
}

// --- Pie geometry ---
const PIE_R = 40
const PIE_C = 2 * Math.PI * PIE_R

const pieData = computed(() => {
  if (props.chart.kind !== 'pie') return null
  const total = props.chart.items.reduce((sum, item) => sum + item.value, 0)
  if (total <= 0) return null
  let offset = 0
  const segments = props.chart.items.map((item, idx) => {
    const len = (item.value / total) * PIE_C
    const pct = Math.round((item.value / total) * 1000) / 10
    const seg = {
      ...item,
      pct,
      color: pieColorFor(item.label, idx),
      dasharray: `${len.toFixed(2)} ${(PIE_C - len).toFixed(2)}`,
      dashoffset: (-offset).toFixed(2),
    }
    offset += len
    return seg
  })
  return { total, segments }
})

// --- XY (Bar / Line) geometry ---
const xyData = computed(() => {
  if (props.chart.kind !== 'xy') return null
  const xy = props.chart
  const count = xy.xAxis.length
  const allVals = [...xy.bars, ...xy.line]
  const maxVal = Math.max(1, ...allVals)
  const padL = 34
  const padR = 14
  const padT = 18
  const padB = 34
  const slotW = Math.max(46, Math.min(74, Math.floor(300 / Math.max(1, count))))
  const plotW = Math.max(180, count * slotW)
  const plotH = 112
  const width = padL + plotW + padR
  const height = padT + plotH + padB

  const bars = xy.bars.map((val, idx) => {
    const barW = Math.min(30, slotW * 0.56)
    const x = padL + idx * slotW + (slotW - barW) / 2
    const h = Math.max(2, (val / maxVal) * plotH)
    const y = padT + plotH - h
    return {
      x,
      y,
      w: barW,
      h,
      val,
      cx: x + barW / 2,
      label: xy.xAxis[idx] ?? `#${idx + 1}`,
      color: pieColorFor(xy.xAxis[idx] ?? '', idx === 0 ? 2 : idx),
    }
  })

  const linePts = xy.line.map((val, idx) => {
    const cx = padL + idx * slotW + slotW / 2
    const cy = padT + plotH - (val / maxVal) * plotH
    return { cx, cy, val, label: xy.xAxis[idx] ?? `#${idx + 1}` }
  })

  const xLabels = xy.xAxis.map((label, idx) => ({
    label: label.length > 10 ? `${label.slice(0, 9)}…` : label,
    full: label,
    cx: padL + idx * slotW + slotW / 2,
  }))

  return {
    width,
    height,
    padL,
    padT,
    plotW,
    plotH,
    maxVal,
    bars,
    linePts,
    polyline: linePts.map(p => `${p.cx.toFixed(1)},${p.cy.toFixed(1)}`).join(' '),
    xLabels,
  }
})

// --- Flowchart layout ---
const flowLayout = computed(() => {
  if (props.chart.kind !== 'flow') return null
  const { direction, nodes, edges } = props.chart
  const inDegree = new Map<string, number>()
  const adj = new Map<string, string[]>()
  for (const n of nodes) {
    inDegree.set(n.id, 0)
    adj.set(n.id, [])
  }
  for (const e of edges) {
    if (adj.has(e.from) && inDegree.has(e.to)) {
      adj.get(e.from)!.push(e.to)
      inDegree.set(e.to, (inDegree.get(e.to) ?? 0) + 1)
    }
  }

  // Assign layers via BFS
  const layerOf = new Map<string, number>()
  const queue = nodes.filter(n => (inDegree.get(n.id) ?? 0) === 0).map(n => n.id)
  if (queue.length === 0 && nodes.length > 0) queue.push(nodes[0].id)
  for (const id of queue) layerOf.set(id, 0)

  let head = 0
  while (head < queue.length) {
    const cur = queue[head++]
    const curLayer = layerOf.get(cur) ?? 0
    for (const nxt of adj.get(cur) ?? []) {
      if (!layerOf.has(nxt)) {
        layerOf.set(nxt, curLayer + 1)
        queue.push(nxt)
      }
    }
  }
  for (const n of nodes) {
    if (!layerOf.has(n.id)) layerOf.set(n.id, 0)
  }

  const layers = new Map<number, typeof nodes>()
  for (const n of nodes) {
    const l = layerOf.get(n.id) ?? 0
    if (!layers.has(l)) layers.set(l, [])
    layers.get(l)!.push(n)
  }

  const nodeW = 116
  const nodeH = 34
  const gapMain = 46
  const gapCross = 22
  const pad = 18
  const layerKeys = Array.from(layers.keys()).sort((a, b) => a - b)
  const maxPerLayer = Math.max(1, ...layerKeys.map(k => layers.get(k)!.length))

  const posMap = new Map<string, { x: number; y: number; cx: number; cy: number; node: (typeof nodes)[number] }>()
  for (const lIdx of layerKeys) {
    const group = layers.get(lIdx)!
    group.forEach((node, gIdx) => {
      const offsetCross = ((maxPerLayer - group.length) * ((direction === 'LR' ? nodeH : nodeW) + gapCross)) / 2
      const x =
        direction === 'LR'
          ? pad + lIdx * (nodeW + gapMain)
          : pad + offsetCross + gIdx * (nodeW + gapCross)
      const y =
        direction === 'LR'
          ? pad + offsetCross + gIdx * (nodeH + gapCross)
          : pad + lIdx * (nodeH + gapMain)
      posMap.set(node.id, { x, y, cx: x + nodeW / 2, cy: y + nodeH / 2, node })
    })
  }

  const width =
    direction === 'LR'
      ? pad * 2 + layerKeys.length * nodeW + Math.max(0, layerKeys.length - 1) * gapMain
      : pad * 2 + maxPerLayer * nodeW + Math.max(0, maxPerLayer - 1) * gapCross
  const height =
    direction === 'LR'
      ? pad * 2 + maxPerLayer * nodeH + Math.max(0, maxPerLayer - 1) * gapCross
      : pad * 2 + layerKeys.length * nodeH + Math.max(0, layerKeys.length - 1) * gapMain

  const laidEdges = edges
    .map(e => {
      const src = posMap.get(e.from)
      const dst = posMap.get(e.to)
      if (!src || !dst) return null
      const x1 = direction === 'LR' ? src.x + nodeW : src.cx
      const y1 = direction === 'LR' ? src.cy : src.y + nodeH
      const x2 = direction === 'LR' ? dst.x : dst.cx
      const y2 = direction === 'LR' ? dst.cy : dst.y
      return {
        ...e,
        x1,
        y1,
        x2,
        y2,
        mx: (x1 + x2) / 2,
        my: (y1 + y2) / 2,
      }
    })
    .filter((x): x is NonNullable<typeof x> => x !== null)

  return {
    width: Math.max(220, width),
    height: Math.max(88, height),
    nodeW,
    nodeH,
    nodes: Array.from(posMap.values()),
    edges: laidEdges,
  }
})

// --- Sequence diagram layout ---
const seqLayout = computed(() => {
  if (props.chart.kind !== 'sequence') return null
  const { participants, messages } = props.chart
  const colW = 112
  const padX = 16
  const topY = 14
  const boxH = 26
  const stepY = 34
  const width = Math.max(240, padX * 2 + participants.length * colW)
  const height = topY + boxH + 18 + messages.length * stepY + 14

  const colX = new Map<string, number>()
  const pNodes = participants.map((p, idx) => {
    const cx = padX + idx * colW + colW / 2
    colX.set(p.id, cx)
    return { ...p, cx, x: cx - 44, w: 88 }
  })

  const mLines = messages
    .map((m, idx) => {
      const x1 = colX.get(m.from)
      const x2 = colX.get(m.to)
      if (x1 === undefined || x2 === undefined) return null
      const y = topY + boxH + 24 + idx * stepY
      return { ...m, x1, x2, y, mx: (x1 + x2) / 2 }
    })
    .filter((x): x is NonNullable<typeof x> => x !== null)

  return { width, height, topY, boxH, participants: pNodes, messages: mLines }
})

const chartTitle = computed(() => {
  if (props.chart.kind === 'pie' || props.chart.kind === 'xy') return props.chart.title
  if (props.chart.kind === 'flow') return '流程图'
  return '时序图'
})
</script>

<template>
  <figure class="md-chart-card" :data-chart-kind="chart.kind" data-testid="md-chart-card">
    <figcaption class="md-chart-head">
      <span class="md-chart-title">{{ chartTitle }}</span>
      <button
        type="button"
        class="md-chart-toggle"
        @click="showSource = !showSource"
      >
        {{ showSource ? '查看图表' : '源码' }}
      </button>
    </figcaption>

    <pre v-if="showSource" class="md-chart-src"><code>{{ raw }}</code></pre>

    <!-- Pie / Donut -->
    <div v-else-if="chart.kind === 'pie' && pieData" class="md-pie-wrap">
      <svg
        class="md-pie-svg"
        viewBox="0 0 110 110"
        width="106"
        height="106"
        role="img"
        :aria-label="chartTitle"
        data-testid="md-chart-svg"
      >
        <circle cx="55" cy="55" :r="PIE_R" fill="none" stroke="var(--border-subtle)" stroke-width="14" />
        <circle
          v-for="seg in pieData.segments"
          :key="seg.label"
          cx="55"
          cy="55"
          :r="PIE_R"
          fill="none"
          :stroke="seg.color"
          stroke-width="14"
          :stroke-dasharray="seg.dasharray"
          :stroke-dashoffset="seg.dashoffset"
          transform="rotate(-90 55 55)"
        />
        <text x="55" y="53" text-anchor="middle" class="svg-center-num">{{ pieData.total }}</text>
        <text x="55" y="66" text-anchor="middle" class="svg-center-sub">总计</text>
      </svg>
      <ul class="md-pie-legend">
        <li v-for="seg in pieData.segments" :key="seg.label">
          <span class="md-leg-dot" :style="{ background: seg.color }" />
          <span class="md-leg-label">{{ seg.label }}</span>
          <strong>{{ seg.value }} ({{ seg.pct }}%)</strong>
        </li>
      </ul>
    </div>

    <!-- XY Bar / Line -->
    <div v-else-if="chart.kind === 'xy' && xyData" class="md-svg-scroll">
      <svg
        :viewBox="`0 0 ${xyData.width} ${xyData.height}`"
        :width="xyData.width"
        :height="xyData.height"
        class="md-xy-svg"
        role="img"
        :aria-label="chartTitle"
        data-testid="md-chart-svg"
      >
        <line
          :x1="xyData.padL"
          :y1="xyData.padT + xyData.plotH"
          :x2="xyData.padL + xyData.plotW"
          :y2="xyData.padT + xyData.plotH"
          stroke="var(--ink-stroke)"
          stroke-width="1.3"
        />
        <line
          :x1="xyData.padL"
          :y1="xyData.padT"
          :x2="xyData.padL"
          :y2="xyData.padT + xyData.plotH"
          stroke="var(--ink-stroke)"
          stroke-width="1.3"
        />
        <text :x="xyData.padL - 5" :y="xyData.padT + 4" text-anchor="end" class="svg-axis-lbl">
          {{ xyData.maxVal }}
        </text>
        <text :x="xyData.padL - 5" :y="xyData.padT + xyData.plotH" text-anchor="end" class="svg-axis-lbl">
          0
        </text>

        <g v-for="b in xyData.bars" :key="`bar-${b.label}-${b.x}`">
          <rect :x="b.x" :y="b.y" :width="b.w" :height="b.h" rx="3" :fill="b.color" />
          <text :x="b.cx" :y="b.y - 4" text-anchor="middle" class="svg-val-lbl">{{ b.val }}</text>
        </g>

        <polyline
          v-if="xyData.linePts.length > 1"
          :points="xyData.polyline"
          fill="none"
          stroke="var(--accent)"
          stroke-width="2"
        />
        <g v-for="pt in xyData.linePts" :key="`pt-${pt.cx}`">
          <circle :cx="pt.cx" :cy="pt.cy" r="3.5" fill="var(--bg-canvas)" stroke="var(--accent)" stroke-width="2" />
          <text :x="pt.cx" :y="pt.cy - 6" text-anchor="middle" class="svg-val-lbl">{{ pt.val }}</text>
        </g>

        <text
          v-for="xl in xyData.xLabels"
          :key="`xl-${xl.cx}`"
          :x="xl.cx"
          :y="xyData.padT + xyData.plotH + 16"
          text-anchor="middle"
          class="svg-axis-lbl"
        >
          {{ xl.label }}
        </text>
      </svg>
    </div>

    <!-- Flowchart / Graph -->
    <div v-else-if="chart.kind === 'flow' && flowLayout" class="md-svg-scroll">
      <svg
        :viewBox="`0 0 ${flowLayout.width} ${flowLayout.height}`"
        :width="flowLayout.width"
        :height="flowLayout.height"
        class="md-flow-svg"
        role="img"
        aria-label="流程图"
        data-testid="md-chart-svg"
      >
        <defs>
          <marker :id="flowArrowId" markerWidth="8" markerHeight="8" refX="7" refY="3.5" orient="auto">
            <path d="M0,0 L7,3.5 L0,7 Z" fill="var(--ink-stroke)" />
          </marker>
        </defs>

        <g v-for="(e, idx) in flowLayout.edges" :key="`e-${idx}`">
          <line
            :x1="e.x1"
            :y1="e.y1"
            :x2="e.x2"
            :y2="e.y2"
            stroke="var(--ink-stroke)"
            stroke-width="1.4"
            :stroke-dasharray="e.dashed ? '4 3' : undefined"
            :marker-end="`url(#${flowArrowId})`"
          />
          <text v-if="e.label" :x="e.mx" :y="e.my - 4" text-anchor="middle" class="svg-edge-lbl">
            {{ e.label }}
          </text>
        </g>

        <g v-for="item in flowLayout.nodes" :key="item.node.id">
          <rect
            :x="item.x"
            :y="item.y"
            :width="flowLayout.nodeW"
            :height="flowLayout.nodeH"
            :rx="item.node.shape === 'round' || item.node.shape === 'circle' ? 17 : 6"
            fill="var(--bg-canvas)"
            stroke="var(--ink-stroke)"
            stroke-width="1.5"
          />
          <text :x="item.cx" :y="item.cy + 4" text-anchor="middle" class="svg-node-lbl">
            {{ item.node.label.length > 13 ? `${item.node.label.slice(0, 12)}…` : item.node.label }}
          </text>
        </g>
      </svg>
    </div>

    <!-- Sequence Diagram -->
    <div v-else-if="chart.kind === 'sequence' && seqLayout" class="md-svg-scroll">
      <svg
        :viewBox="`0 0 ${seqLayout.width} ${seqLayout.height}`"
        :width="seqLayout.width"
        :height="seqLayout.height"
        class="md-seq-svg"
        role="img"
        aria-label="时序图"
        data-testid="md-chart-svg"
      >
        <defs>
          <marker :id="seqArrowId" markerWidth="8" markerHeight="8" refX="7" refY="3.5" orient="auto">
            <path d="M0,0 L7,3.5 L0,7 Z" fill="var(--accent)" />
          </marker>
        </defs>

        <g v-for="p in seqLayout.participants" :key="p.id">
          <line
            :x1="p.cx"
            :y1="seqLayout.topY + seqLayout.boxH"
            :x2="p.cx"
            :y2="seqLayout.height - 8"
            stroke="var(--border-subtle)"
            stroke-width="1.1"
            stroke-dasharray="4 3"
          />
          <rect
            :x="p.x"
            :y="seqLayout.topY"
            :width="p.w"
            :height="seqLayout.boxH"
            rx="6"
            fill="var(--bg-canvas)"
            stroke="var(--ink-stroke)"
            stroke-width="1.5"
          />
          <text :x="p.cx" :y="seqLayout.topY + 17" text-anchor="middle" class="svg-node-lbl">
            {{ p.label.length > 10 ? `${p.label.slice(0, 9)}…` : p.label }}
          </text>
        </g>

        <g v-for="(m, idx) in seqLayout.messages" :key="`m-${idx}`">
          <line
            :x1="m.x1"
            :y1="m.y"
            :x2="m.x2"
            :y2="m.y"
            stroke="var(--accent)"
            stroke-width="1.5"
            :stroke-dasharray="m.dashed ? '4 3' : undefined"
            :marker-end="`url(#${seqArrowId})`"
          />
          <text :x="m.mx" :y="m.y - 5" text-anchor="middle" class="svg-edge-lbl">
            {{ m.label.length > 22 ? `${m.label.slice(0, 21)}…` : m.label }}
          </text>
        </g>
      </svg>
    </div>
  </figure>
</template>

<style scoped>
.md-chart-card {
  margin: 8px 0;
  padding: 9px 11px;
  border: 1.4px solid var(--ink-stroke);
  border-radius: var(--radius-ink-sm);
  background: var(--bg-canvas);
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.md-chart-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.md-chart-title {
  font-size: 12px;
  font-weight: 700;
  color: var(--text-primary);
}

.md-chart-toggle {
  border: 1px solid var(--border-subtle);
  border-radius: 999px;
  background: transparent;
  color: var(--text-tertiary);
  font-size: 10.5px;
  padding: 1px 7px;
  cursor: pointer;
}

.md-chart-toggle:hover {
  border-color: var(--accent);
  color: var(--accent);
}

.md-chart-src {
  margin: 0;
  padding: 7px;
  background: var(--bg-subtle);
  border-radius: 6px;
  font-size: 11.5px;
  white-space: pre-wrap;
}

.md-pie-wrap {
  display: flex;
  align-items: center;
  gap: 14px;
  flex-wrap: wrap;
}

.md-pie-svg {
  flex-shrink: 0;
}

.svg-center-num {
  font-size: 15px;
  font-weight: 800;
  fill: var(--text-primary);
  font-family: var(--font-mono);
}

.svg-center-sub {
  font-size: 9.5px;
  fill: var(--text-tertiary);
}

.md-pie-legend {
  list-style: none;
  margin: 0;
  padding: 0;
  display: flex;
  flex-direction: column;
  gap: 4px;
  font-size: 11.5px;
  flex: 1;
  min-width: 110px;
}

.md-pie-legend li {
  display: flex;
  align-items: center;
  gap: 6px;
}

.md-leg-dot {
  width: 8px;
  height: 8px;
  border-radius: 50%;
  flex-shrink: 0;
}

.md-leg-label {
  color: var(--text-tertiary);
}

.md-pie-legend strong {
  margin-left: auto;
  font-family: var(--font-mono);
  color: var(--text-primary);
}

.md-svg-scroll {
  overflow-x: auto;
  overflow-y: hidden;
  scrollbar-width: thin;
}

.svg-axis-lbl {
  font-size: 10px;
  fill: var(--text-tertiary);
  font-family: var(--font-mono);
}

.svg-val-lbl {
  font-size: 10px;
  font-weight: 700;
  fill: var(--text-primary);
  font-family: var(--font-mono);
}

.svg-node-lbl {
  font-size: 11px;
  font-weight: 600;
  fill: var(--text-primary);
}

.svg-edge-lbl {
  font-size: 10px;
  fill: var(--text-tertiary);
}
</style>
