<script setup lang="ts">
/**
 * 工作台最终测试结果统计看板（极简清爽版 · 四类差异化内联 SVG 图表 + 细节按需弹窗）：
 * - 严格对齐全站 tokens.css 语义配色，单层极细边框、充裕留白、零冗余重复；
 * - 顶部一行轻量化总览条（通过率 / 核心计数 / 断言 / P50 + 详情弹窗入口 + 报告导出）；
 * - 主体 2×2 四宫格分别以四种不同形态图表呈现四大正交维度：
 *   1) 环形图（用例分布）
 *   2) 竖向柱状图（HTTP 状态码分布）
 *   3) 棒棒糖标尺图（接口响应耗时 + P95 虚线）
 *   4) 雷达图 / 分组对比柱图（测试维度覆盖 ↔ 多节点对比一键切换）；
 * - 节点健康矩阵、去重后的失败根因与多 Agent 流水线明细收入弹窗，保持主屏干净通透。
 */
import { computed, ref, watch } from 'vue'
import {
  Activity,
  AlertTriangle,
  Bot,
  Download,
  SlidersHorizontal,
  Sparkles,
} from 'lucide-vue-next'
import AppModal from '@/components/AppModal.vue'
import {
  acceptanceReportUrl,
  type AcceptanceRunDetail,
  type UrlRunSummary,
} from '@/api/workbench'
import {
  buildWorkbenchAnalytics,
  type HttpStatusBucket,
} from '@/lib/testAnalytics'
import { TEST_CATEGORY_SHORT_LABEL } from '@/lib/testCategories'

const props = defineProps<{
  run: AcceptanceRunDetail | null
  urlSummaries: UrlRunSummary[]
  runInProgress?: boolean
}>()

const model = computed(() => buildWorkbenchAnalytics(props.run, props.urlSummaries))

const hasChartData = computed(
  () => model.value.overall.total_cases > 0 || model.value.perUrl.length > 0,
)

const verdictText = computed(() => {
  if (props.runInProgress) return '执行中'
  const v = props.run?.verdict ?? model.value.highlights?.verdict ?? ''
  if (v === 'passed') return '通过'
  if (v === 'failed') return '存在失败'
  if (v === 'insufficient_evidence') return '证据不足'
  return '已完成'
})

// Detail modal for matrix, deduplicated failure causes & execution metadata
const detailModalOpen = ref(false)
const detailBadgeCount = computed(() => {
  const failCount = model.value.failureCauses.reduce((s, g) => s + g.count, 0)
  return failCount > 0 ? failCount : model.value.meta.divergenceCount
})
const hasDetailContent = computed(
  () =>
    model.value.matrixRows.length > 0 ||
    model.value.failureCauses.length > 0 ||
    Boolean(model.value.subagent),
)

// Interactive hover states (zero external deps, crisp inline readouts)
const hoveredDonutKey = ref<string | null>(null)
const hoveredHttpKey = ref<HttpStatusBucket['key'] | null>(null)
const hoveredLatencyKey = ref<string | null>(null)
const hoveredRadarIdx = ref<number | null>(null)
const hoveredNodeId = ref<string | null>(null)

// Chart 4 view mode: 'radar' (categories) vs 'nodes' (multi-URL grouped bars)
const fourthChartMode = ref<'radar' | 'nodes'>('radar')

watch(
  () => [model.value.categories.length, model.value.perUrl.length] as const,
  ([catLen, urlLen]) => {
    if (catLen >= 3) {
      fourthChartMode.value = 'radar'
    } else if (urlLen > 1 || (catLen === 0 && urlLen > 0)) {
      fourthChartMode.value = 'nodes'
    } else {
      fourthChartMode.value = 'radar'
    }
  },
  { immediate: true },
)

// ---------- Chart 1: Thin Donut Chart ----------
const DONUT_R = 40
const DONUT_C = 2 * Math.PI * DONUT_R

interface DonutSegment {
  key: string
  label: string
  count: number
  pct: number
  color: string
  dasharray: string
  dashoffset: string
}

const donutSegments = computed<DonutSegment[]>(() => {
  const s = model.value.overall
  const total = s.total_cases
  if (total <= 0) return []
  const raw = [
    { key: 'passed', label: '通过', count: s.passed, color: 'var(--success)' },
    { key: 'failed', label: '失败', count: s.failed, color: 'var(--danger)' },
    { key: 'skipped', label: '跳过', count: s.skipped, color: 'var(--text-tertiary)' },
    {
      key: 'insufficient',
      label: '证据不足',
      count: s.insufficient_evidence,
      color: 'var(--warning)',
    },
  ].filter(item => item.count > 0)

  const gap = raw.length > 1 ? 2.6 : 0
  let offset = 0
  return raw.map(item => {
    const rawLen = (item.count / total) * DONUT_C
    const drawLen = Math.max(2, rawLen - gap)
    const seg: DonutSegment = {
      ...item,
      pct: Math.round((item.count / total) * 1000) / 10,
      dasharray: `${drawLen.toFixed(2)} ${(DONUT_C - drawLen).toFixed(2)}`,
      dashoffset: (-offset).toFixed(2),
    }
    offset += rawLen
    return seg
  })
})

const donutCenterReadout = computed(() => {
  const active = hoveredDonutKey.value
    ? donutSegments.value.find(s => s.key === hoveredDonutKey.value)
    : null
  if (active) {
    return {
      value: `${active.pct}%`,
      caption: `${active.label} ${active.count}`,
    }
  }
  return {
    value: `${model.value.overall.pass_rate_pct}%`,
    caption: '通过率',
  }
})

// ---------- Chart 2: Slender HTTP Status Column Chart ----------
const HTTP_W = 280
const HTTP_H = 136
const HTTP_TOP = 18
const HTTP_BOTTOM = 110
const HTTP_PLOT_H = HTTP_BOTTOM - HTTP_TOP

const httpMaxCount = computed(() => Math.max(1, ...model.value.httpBuckets.map(b => b.count)))

const httpBarPoints = computed(() => {
  const buckets = model.value.httpBuckets
  const colW = HTTP_W / buckets.length
  const barW = 20
  return buckets.map((b, idx) => {
    const cx = colW * idx + colW / 2
    const h = b.count > 0 ? Math.max(6, (b.count / httpMaxCount.value) * HTTP_PLOT_H) : 2
    const fill =
      b.tone === 'pass'
        ? 'var(--success)'
        : b.tone === 'accent'
          ? 'var(--accent)'
          : b.tone === 'info'
            ? 'var(--info, var(--accent))'
            : b.tone === 'fail'
              ? 'var(--danger)'
              : 'var(--warning)'
    return {
      ...b,
      cx,
      x: cx - barW / 2,
      y: HTTP_BOTTOM - h,
      w: barW,
      h,
      fill,
    }
  })
})

const hoveredHttpSummary = computed(() => {
  if (!hoveredHttpKey.value) {
    const total = model.value.httpBuckets.reduce((s, b) => s + b.count, 0)
    return `${total} 次发包`
  }
  const b = model.value.httpBuckets.find(item => item.key === hoveredHttpKey.value)
  if (!b) return ''
  if (!b.codes.length) return `${b.shortLabel} · ${b.count} 次`
  return b.codes.map(c => `${c.code}×${c.count}`).join(' / ')
})

// ---------- Chart 3: Lollipop Latency Chart with P95 Dashed Line ----------
const visibleLatencies = computed(() => model.value.endpointLatencies.slice(0, 6))

const LOLLIPOP_W = 340
const LOLLIPOP_LABEL_X = 128
const LOLLIPOP_VAL_W = 50
const LOLLIPOP_PLOT_X1 = LOLLIPOP_LABEL_X + 6
const LOLLIPOP_PLOT_X2 = LOLLIPOP_W - LOLLIPOP_VAL_W
const LOLLIPOP_PLOT_W = LOLLIPOP_PLOT_X2 - LOLLIPOP_PLOT_X1
const LOLLIPOP_ROW_H = 22
const LOLLIPOP_TOP = 16

const lollipopSvgH = computed(
  () => LOLLIPOP_TOP + Math.max(1, visibleLatencies.value.length) * LOLLIPOP_ROW_H + 22,
)

const p95LineX = computed(() => {
  const p95 = model.value.latency.p95_ms
  const axisMax = model.value.latencyAxisMax
  if (!p95 || !axisMax) return null
  const ratio = Math.min(1, Math.max(0.04, p95 / axisMax))
  return LOLLIPOP_PLOT_X1 + ratio * LOLLIPOP_PLOT_W
})

const lollipopRows = computed(() => {
  const axisMax = Math.max(1, model.value.latencyAxisMax)
  return visibleLatencies.value.map((item, idx) => {
    const ratio = Math.min(1, Math.max(0.03, item.avg_latency_ms / axisMax))
    const dotX = LOLLIPOP_PLOT_X1 + ratio * LOLLIPOP_PLOT_W
    const y = LOLLIPOP_TOP + idx * LOLLIPOP_ROW_H + LOLLIPOP_ROW_H / 2
    const shortPath =
      item.path.length > 18 ? `${item.path.slice(0, 17)}…` : item.path
    const color =
      item.status === 'passed'
        ? 'var(--success)'
        : item.status === 'failed'
          ? 'var(--danger)'
          : 'var(--accent)'
    return {
      ...item,
      y,
      dotX,
      shortPath,
      color,
    }
  })
})

const hoveredLatencySummary = computed(() => {
  if (!hoveredLatencyKey.value) {
    return model.value.latency.count > 0
      ? `P95 ${model.value.latency.p95_ms} ms`
      : '平均耗时'
  }
  const hit = visibleLatencies.value.find(item => item.key === hoveredLatencyKey.value)
  if (!hit) return ''
  const codeText = hit.http_status !== null ? `HTTP ${hit.http_status}` : '无响应'
  return `${shortNodeTag(hit.target_label)} · ${codeText} · ${hit.avg_latency_ms}ms`
})

/** 精简节点名称以适配紧凑延迟柱状图与雷达图标签。 */
function shortNodeTag(label: string): string {
  const cleaned = label.replace(/（.*?）|\(.*?\)/g, '').trim()
  return cleaned.length > 8 ? `${cleaned.slice(0, 7)}…` : cleaned || '节点'
}

/** 从统一 10 类测试元数据读取短标签，供雷达图与柱状图坐标轴复用。 */
function shortCategoryName(cat: string, fallback: string): string {
  return (
    (TEST_CATEGORY_SHORT_LABEL as Record<string, string>)[cat] ??
    (fallback.length > 5 ? fallback.slice(0, 5) : fallback)
  )
}

// ---------- Chart 4A: Radar Chart (Test Dimensions) ----------
const RADAR_W = 280
const RADAR_H = 148
const RADAR_CX = 140
const RADAR_CY = 76
const RADAR_R = 46

const radarAxes = computed(() => {
  const cats = model.value.categories.slice(0, 6)
  if (cats.length < 3) return []
  const n = cats.length
  return cats.map((cat, i) => {
    const angle = -Math.PI / 2 + (i * 2 * Math.PI) / n
    const cos = Math.cos(angle)
    const sin = Math.sin(angle)
    const ratio = Math.max(0.06, Math.min(1, cat.passRatePct / 100))
    const vx = RADAR_CX + cos * RADAR_R * ratio
    const vy = RADAR_CY + sin * RADAR_R * ratio
    const ax = RADAR_CX + cos * RADAR_R
    const ay = RADAR_CY + sin * RADAR_R
    const lx = RADAR_CX + cos * (RADAR_R + 18)
    const ly = RADAR_CY + sin * (RADAR_R + 15)
    const anchor = Math.abs(cos) < 0.2 ? 'middle' : cos > 0 ? 'start' : 'end'
    return {
      ...cat,
      shortName: shortCategoryName(cat.category, cat.label),
      vx,
      vy,
      ax,
      ay,
      lx,
      ly,
      anchor,
    }
  })
})

function radarRingPoints(scale: number): string {
  const n = radarAxes.value.length
  if (n < 3) return ''
  return radarAxes.value
    .map((_, i) => {
      const angle = -Math.PI / 2 + (i * 2 * Math.PI) / n
      const x = RADAR_CX + Math.cos(angle) * RADAR_R * scale
      const y = RADAR_CY + Math.sin(angle) * RADAR_R * scale
      return `${x.toFixed(1)},${y.toFixed(1)}`
    })
    .join(' ')
}

const radarDataPolygon = computed(() =>
  radarAxes.value.map(a => `${a.vx.toFixed(1)},${a.vy.toFixed(1)}`).join(' '),
)

// ---------- Chart 4B: Grouped Column Chart (Per-URL Comparison) ----------
const NODE_W = 280
const NODE_H = 140
const NODE_TOP = 20
const NODE_BOTTOM = 112
const NODE_PLOT_H = NODE_BOTTOM - NODE_TOP

const nodeMaxCount = computed(() =>
  Math.max(1, ...model.value.perUrl.flatMap(u => [u.passed, u.failed, u.skipped])),
)

const nodeGroups = computed(() => {
  const urls = model.value.perUrl.slice(0, 5)
  if (!urls.length) return []
  const groupW = NODE_W / urls.length
  const barW = Math.min(14, Math.max(8, (groupW - 22) / 3))
  const gap = 3
  return urls.map((u, idx) => {
    const cx = groupW * idx + groupW / 2
    const items = [
      { key: 'passed', count: u.passed, fill: 'var(--success)' },
      { key: 'failed', count: u.failed, fill: 'var(--danger)' },
      { key: 'skipped', count: u.skipped, fill: 'var(--text-tertiary)' },
    ]
    const totalBarsW = items.length * barW + (items.length - 1) * gap
    const startX = cx - totalBarsW / 2
    const bars = items.map((it, bIdx) => {
      const h = it.count > 0 ? Math.max(5, (it.count / nodeMaxCount.value) * NODE_PLOT_H) : 2
      return {
        ...it,
        x: startX + bIdx * (barW + gap),
        y: NODE_BOTTOM - h,
        w: barW,
        h,
      }
    })
    return {
      ...u,
      cx,
      shortName: shortNodeTag(u.label),
      bars,
    }
  })
})

const fourthChartBadge = computed(() => {
  if (fourthChartMode.value === 'nodes') {
    if (hoveredNodeId.value) {
      const u = model.value.perUrl.find(item => item.target_url_id === hoveredNodeId.value)
      if (u) {
        return `${u.passRatePct}% · ${u.passed}✓ ${u.failed}✕${u.avgLatencyMs !== null ? ` · ${u.avgLatencyMs}ms` : ''}`
      }
    }
    return `${model.value.perUrl.length} 个节点`
  }
  if (hoveredRadarIdx.value !== null && radarAxes.value[hoveredRadarIdx.value]) {
    const a = radarAxes.value[hoveredRadarIdx.value]
    return `${a.shortName} ${a.passRatePct}%（${a.passed}✓ ${a.failed}✕）`
  }
  return `${model.value.categories.length} 个维度`
})

function matrixCellTone(status: string): string {
  if (status === 'passed') return 'pass'
  if (status === 'failed') return 'fail'
  if (status === 'skipped') return 'skip'
  return 'warn'
}
</script>

<template>
  <section
    v-if="hasChartData"
    class="charts-clean-shell"
    data-testid="test-result-charts"
    aria-label="最终测试结果统计图表"
  >
    <!-- Single-row Minimal Summary Header -->
    <header class="charts-topbar">
      <div class="charts-topbar-left">
        <Activity :size="15" class="topbar-ico" />
        <h3 class="topbar-title">统计概览</h3>
        <span
          class="verdict-tag"
          :data-verdict="runInProgress ? 'running' : (run?.verdict ?? model.highlights?.verdict ?? 'idle')"
        >
          {{ verdictText }}
        </span>
        <div class="inline-metrics" data-testid="charts-summary-strip">
          <span
            class="metric-item is-accent"
            :title="
              model.overall.skipped > 0
                ? `扣除跳过后可执行通过率 ${model.overall.executable_pass_rate_pct}%`
                : undefined
            "
          >
            通过率 <strong class="mono">{{ model.overall.pass_rate_pct }}%</strong>
          </span>
          <span class="metric-sep" aria-hidden="true">·</span>
          <span class="metric-item mono">
            {{ model.overall.passed }}/{{ model.overall.total_cases }} 通过
          </span>
          <template v-if="model.overall.failed > 0">
            <span class="metric-sep" aria-hidden="true">·</span>
            <span class="metric-item is-danger mono">{{ model.overall.failed }} 失败</span>
          </template>
          <template v-if="model.assertions.total > 0">
            <span class="metric-sep" aria-hidden="true">·</span>
            <span class="metric-item mono">断言 {{ model.assertions.pass_rate_pct }}%</span>
          </template>
          <template v-if="model.latency.count > 0">
            <span class="metric-sep" aria-hidden="true">·</span>
            <span class="metric-item mono">P50 {{ model.latency.p50_ms }}ms</span>
          </template>
        </div>
      </div>

      <div class="charts-topbar-actions">
        <button
          v-if="hasDetailContent"
          type="button"
          class="quiet-action-btn"
          :class="{ 'has-alert': detailBadgeCount > 0 }"
          data-testid="btn-charts-details"
          @click="detailModalOpen = true"
        >
          <SlidersHorizontal :size="12" />
          <span>{{ detailBadgeCount > 0 ? `异常与矩阵 (${detailBadgeCount})` : '矩阵与详情' }}</span>
        </button>

        <a
          v-if="run?.id && !runInProgress"
          :href="acceptanceReportUrl(run.id)"
          download
          class="quiet-action-btn"
          title="导出完整 Markdown 测试报告"
        >
          <Download :size="12" />
          <span>导出报告</span>
        </a>
      </div>
    </header>

    <!-- 2x2 Airy Grid: 4 Distinct Chart Visualizations -->
    <div class="charts-grid-2x2">
      <!-- Chart 1: Donut Chart (Outcomes) -->
      <article class="chart-tile" data-testid="chart-donut">
        <div class="tile-head">
          <h4>用例分布</h4>
          <span class="tile-meta mono">{{ model.overall.total_cases }} 条</span>
        </div>
        <div class="donut-stage">
          <svg
            class="donut-svg"
            viewBox="0 0 104 104"
            role="img"
            aria-label="用例结果环形图"
            @mouseleave="hoveredDonutKey = null"
          >
            <circle
              cx="52"
              cy="52"
              :r="DONUT_R"
              fill="none"
              stroke="var(--border-subtle)"
              stroke-width="9"
            />
            <circle
              v-for="seg in donutSegments"
              :key="seg.key"
              cx="52"
              cy="52"
              :r="DONUT_R"
              fill="none"
              :stroke="seg.color"
              :stroke-width="hoveredDonutKey === seg.key ? 11 : 9"
              :stroke-dasharray="seg.dasharray"
              :stroke-dashoffset="seg.dashoffset"
              stroke-linecap="butt"
              transform="rotate(-90 52 52)"
              class="donut-arc"
              :opacity="hoveredDonutKey && hoveredDonutKey !== seg.key ? 0.35 : 1"
              @mouseenter="hoveredDonutKey = seg.key"
            />
            <text x="52" y="49" text-anchor="middle" class="donut-val">
              {{ donutCenterReadout.value }}
            </text>
            <text x="52" y="64" text-anchor="middle" class="donut-cap">
              {{ donutCenterReadout.caption }}
            </text>
          </svg>

          <ul class="donut-legend" @mouseleave="hoveredDonutKey = null">
            <li
              v-for="row in [
                { key: 'passed', label: '通过', count: model.overall.passed, color: 'var(--success)' },
                { key: 'failed', label: '失败', count: model.overall.failed, color: 'var(--danger)' },
                { key: 'skipped', label: '跳过', count: model.overall.skipped, color: 'var(--text-tertiary)' },
                {
                  key: 'insufficient',
                  label: '证据不足',
                  count: model.overall.insufficient_evidence,
                  color: 'var(--warning)',
                },
              ]"
              :key="row.key"
              class="leg-item"
              :class="{ 'is-active': hoveredDonutKey === row.key, 'is-zero': row.count === 0 }"
              @mouseenter="row.count > 0 ? (hoveredDonutKey = row.key) : null"
            >
              <span class="leg-dot" :style="{ background: row.color }" />
              <span class="leg-lbl">{{ row.label }}</span>
              <strong class="leg-cnt mono">{{ row.count }}</strong>
            </li>
          </ul>
        </div>
      </article>

      <!-- Chart 2: Vertical Column Chart (HTTP Status Codes) -->
      <article class="chart-tile" data-testid="chart-http-status">
        <div class="tile-head">
          <h4>状态码分布</h4>
          <span class="tile-meta mono">{{ hoveredHttpSummary }}</span>
        </div>
        <svg
          class="col-svg"
          :viewBox="`0 0 ${HTTP_W} ${HTTP_H}`"
          role="img"
          aria-label="HTTP 状态码分布柱状图"
          @mouseleave="hoveredHttpKey = null"
        >
          <line
            v-for="ratio in [0, 0.5, 1]"
            :key="ratio"
            x1="10"
            :x2="HTTP_W - 10"
            :y1="HTTP_BOTTOM - HTTP_PLOT_H * ratio"
            :y2="HTTP_BOTTOM - HTTP_PLOT_H * ratio"
            stroke="var(--border-subtle)"
            :stroke-dasharray="ratio === 0 ? undefined : '2 3'"
            stroke-width="1"
          />
          <g
            v-for="bar in httpBarPoints"
            :key="bar.key"
            class="col-group"
            @mouseenter="hoveredHttpKey = bar.key"
          >
            <rect
              :x="bar.x - 10"
              :y="HTTP_TOP"
              :width="bar.w + 20"
              :height="HTTP_PLOT_H"
              fill="transparent"
            />
            <rect
              :x="bar.x"
              :y="bar.y"
              :width="bar.w"
              :height="bar.h"
              rx="4"
              :fill="bar.count > 0 ? bar.fill : 'var(--border-subtle)'"
              :opacity="hoveredHttpKey && hoveredHttpKey !== bar.key ? 0.35 : 0.9"
            />
            <text
              v-if="bar.count > 0"
              :x="bar.cx"
              :y="Math.max(12, bar.y - 5)"
              text-anchor="middle"
              class="svg-num"
            >
              {{ bar.count }}
            </text>
            <text :x="bar.cx" :y="HTTP_BOTTOM + 16" text-anchor="middle" class="svg-axis">
              {{ bar.shortLabel }}
            </text>
          </g>
        </svg>
      </article>

      <!-- Chart 3: Lollipop Scale Chart (Endpoint Latency + P95 Line) -->
      <article class="chart-tile" data-testid="chart-latency">
        <div class="tile-head">
          <h4>响应耗时</h4>
          <span class="tile-meta mono">{{ hoveredLatencySummary }}</span>
        </div>

        <div v-if="lollipopRows.length === 0" class="tile-empty">暂无耗时采样</div>
        <svg
          v-else
          class="lollipop-svg"
          :viewBox="`0 0 ${LOLLIPOP_W} ${lollipopSvgH}`"
          role="img"
          aria-label="接口响应耗时棒棒糖图"
          @mouseleave="hoveredLatencyKey = null"
        >
          <!-- Baseline axis -->
          <line
            :x1="LOLLIPOP_PLOT_X1"
            :x2="LOLLIPOP_PLOT_X1"
            :y1="LOLLIPOP_TOP - 2"
            :y2="lollipopSvgH - 20"
            stroke="var(--border-subtle)"
            stroke-width="1"
          />
          <!-- Mid guide -->
          <line
            :x1="LOLLIPOP_PLOT_X1 + LOLLIPOP_PLOT_W * 0.5"
            :x2="LOLLIPOP_PLOT_X1 + LOLLIPOP_PLOT_W * 0.5"
            :y1="LOLLIPOP_TOP - 2"
            :y2="lollipopSvgH - 20"
            stroke="var(--border-subtle)"
            stroke-dasharray="2 3"
            stroke-width="1"
          />
          <!-- P95 reference dashed line -->
          <g v-if="p95LineX !== null">
            <line
              :x1="p95LineX"
              :x2="p95LineX"
              :y1="LOLLIPOP_TOP - 4"
              :y2="lollipopSvgH - 20"
              stroke="var(--warning)"
              stroke-dasharray="3 2"
              stroke-width="1.2"
            />
            <text :x="p95LineX" :y="LOLLIPOP_TOP - 6" text-anchor="middle" class="svg-p95">
              P95
            </text>
          </g>

          <!-- Lollipop rows -->
          <g
            v-for="row in lollipopRows"
            :key="row.key"
            class="lollipop-row"
            :opacity="hoveredLatencyKey && hoveredLatencyKey !== row.key ? 0.38 : 1"
            @mouseenter="hoveredLatencyKey = row.key"
          >
            <rect
              x="0"
              :y="row.y - LOLLIPOP_ROW_H / 2"
              :width="LOLLIPOP_W"
              :height="LOLLIPOP_ROW_H"
              fill="transparent"
            />
            <text
              :x="LOLLIPOP_LABEL_X"
              :y="row.y + 3.5"
              text-anchor="end"
              class="svg-ep-lbl"
            >
              <title>{{ `${row.target_label} · ${row.method} ${row.path} (${row.avg_latency_ms}ms)` }}</title>
              {{ row.shortPath }}
            </text>
            <line
              :x1="LOLLIPOP_PLOT_X1"
              :x2="row.dotX"
              :y1="row.y"
              :y2="row.y"
              :stroke="row.color"
              stroke-width="2"
              stroke-linecap="round"
              opacity="0.7"
            />
            <circle
              :cx="row.dotX"
              :cy="row.y"
              :r="hoveredLatencyKey === row.key ? 5.2 : 4"
              :fill="row.color"
            />
            <text
              :x="LOLLIPOP_W - 2"
              :y="row.y + 3.5"
              text-anchor="end"
              class="svg-ms-lbl"
            >
              {{ Math.round(row.avg_latency_ms) }}ms
            </text>
          </g>

          <!-- Bottom axis ticks -->
          <text :x="LOLLIPOP_PLOT_X1" :y="lollipopSvgH - 5" text-anchor="start" class="svg-tick">
            0
          </text>
          <text
            :x="LOLLIPOP_PLOT_X1 + LOLLIPOP_PLOT_W * 0.5"
            :y="lollipopSvgH - 5"
            text-anchor="middle"
            class="svg-tick"
          >
            {{ Math.round(model.latencyAxisMax * 0.5) }}ms
          </text>
          <text :x="LOLLIPOP_PLOT_X2" :y="lollipopSvgH - 5" text-anchor="end" class="svg-tick">
            {{ model.latencyAxisMax }}ms
          </text>
        </svg>
      </article>

      <!-- Chart 4: Radar Chart (Test Dimensions) <-> Grouped Node Column Chart -->
      <article class="chart-tile" data-testid="chart-dimension">
        <div class="tile-head">
          <div class="tile-head-switch">
            <h4>{{ fourthChartMode === 'nodes' ? '节点对比' : '维度覆盖' }}</h4>
            <div
              v-if="model.perUrl.length > 0 && model.categories.length > 0"
              class="mode-pills"
              role="tablist"
              aria-label="切换图表视角"
            >
              <button
                type="button"
                role="tab"
                class="mode-pill"
                :class="{ 'is-on': fourthChartMode === 'radar' }"
                :aria-selected="fourthChartMode === 'radar'"
                data-testid="tab-chart-radar"
                @click="fourthChartMode = 'radar'"
              >
                维度
              </button>
              <button
                type="button"
                role="tab"
                class="mode-pill"
                :class="{ 'is-on': fourthChartMode === 'nodes' }"
                :aria-selected="fourthChartMode === 'nodes'"
                data-testid="tab-chart-nodes"
                @click="fourthChartMode = 'nodes'"
              >
                节点
              </button>
            </div>
          </div>
          <span class="tile-meta mono">{{ fourthChartBadge }}</span>
        </div>

        <!-- 4A: Radar SVG (when >= 3 categories) -->
        <svg
          v-if="fourthChartMode === 'radar' && radarAxes.length >= 3"
          class="radar-svg"
          :viewBox="`0 0 ${RADAR_W} ${RADAR_H}`"
          role="img"
          aria-label="测试维度覆盖雷达图"
          data-testid="chart-radar-svg"
          @mouseleave="hoveredRadarIdx = null"
        >
          <!-- Concentric subtle rings -->
          <polygon
            v-for="scale in [0.33, 0.66, 1]"
            :key="scale"
            :points="radarRingPoints(scale)"
            fill="none"
            stroke="var(--border-subtle)"
            stroke-width="1"
          />
          <!-- Axis spokes -->
          <line
            v-for="ax in radarAxes"
            :key="`spoke-${ax.category}`"
            :x1="RADAR_CX"
            :y1="RADAR_CY"
            :x2="ax.ax"
            :y2="ax.ay"
            stroke="var(--border-subtle)"
            stroke-width="1"
          />
          <!-- Filled data polygon -->
          <polygon
            :points="radarDataPolygon"
            fill="var(--accent)"
            fill-opacity="0.16"
            stroke="var(--accent)"
            stroke-width="1.8"
            stroke-linejoin="round"
          />
          <!-- Vertex dots & labels -->
          <g
            v-for="(ax, idx) in radarAxes"
            :key="`pt-${ax.category}`"
            class="radar-vertex"
            @mouseenter="hoveredRadarIdx = idx"
          >
            <circle
              :cx="ax.vx"
              :cy="ax.vy"
              :r="hoveredRadarIdx === idx ? 4.8 : 3.4"
              :fill="ax.failed > 0 ? 'var(--danger)' : 'var(--accent)'"
            />
            <text :x="ax.lx" :y="ax.ly + 3" :text-anchor="ax.anchor" class="svg-axis">
              {{ ax.shortName }} {{ ax.passRatePct }}%
            </text>
          </g>
        </svg>

        <!-- 4A fallback (when < 3 categories): ultra-clean slim progress lines -->
        <div
          v-else-if="fourthChartMode === 'radar'"
          class="slim-cat-list"
          data-testid="chart-categories-slim"
        >
          <div v-if="model.categories.length === 0" class="tile-empty">暂无分类数据</div>
          <div v-for="cat in model.categories" :key="cat.category" class="slim-cat-row">
            <span class="slim-cat-name">{{ shortCategoryName(cat.category, cat.label) }}</span>
            <div class="slim-cat-track">
              <span
                class="slim-cat-fill"
                :class="{ 'is-fail': cat.failed > 0 && cat.passRatePct < 100 }"
                :style="{ width: `${cat.passRatePct}%` }"
              />
            </div>
            <span class="slim-cat-val mono">{{ cat.passRatePct }}%</span>
          </div>
        </div>

        <!-- 4B: Grouped Column Chart (Per-URL comparison) -->
        <svg
          v-else
          class="col-svg"
          :viewBox="`0 0 ${NODE_W} ${NODE_H}`"
          role="img"
          aria-label="多目标 URL 分组对比柱状图"
          data-testid="chart-nodes-svg"
          @mouseleave="hoveredNodeId = null"
        >
          <line
            v-for="ratio in [0, 0.5, 1]"
            :key="ratio"
            x1="10"
            :x2="NODE_W - 10"
            :y1="NODE_BOTTOM - NODE_PLOT_H * ratio"
            :y2="NODE_BOTTOM - NODE_PLOT_H * ratio"
            stroke="var(--border-subtle)"
            :stroke-dasharray="ratio === 0 ? undefined : '2 3'"
            stroke-width="1"
          />
          <g
            v-for="g in nodeGroups"
            :key="g.target_url_id"
            class="col-group"
            :opacity="hoveredNodeId && hoveredNodeId !== g.target_url_id ? 0.38 : 1"
            @mouseenter="hoveredNodeId = g.target_url_id"
          >
            <rect
              v-for="b in g.bars"
              :key="b.key"
              :x="b.x"
              :y="b.y"
              :width="b.w"
              :height="b.h"
              rx="3"
              :fill="b.count > 0 ? b.fill : 'var(--border-subtle)'"
            />
            <text :x="g.cx" :y="NODE_TOP - 6" text-anchor="middle" class="svg-num">
              {{ g.passRatePct }}%
            </text>
            <text :x="g.cx" :y="NODE_BOTTOM + 16" text-anchor="middle" class="svg-axis">
              <title>{{ `${g.service_name} · ${g.label} (${g.base_url})` }}</title>
              {{ g.shortName }}
            </text>
          </g>
        </svg>
      </article>
    </div>

    <!-- On-Demand Detail Modal: Matrix + Deduplicated Failure Causes + Execution Meta -->
    <AppModal
      :open="detailModalOpen"
      title="测试统计详情"
      subtitle="节点健康矩阵、去重后的失败归因与执行元数据"
      width="760px"
      @update:open="detailModalOpen = $event"
    >
      <div class="detail-modal-body" data-testid="charts-detail-modal">
        <!-- Execution Meta Pills -->
        <div class="modal-meta-row">
          <span v-if="model.meta.durationText !== '-'" class="meta-pill mono">
            总耗时 {{ model.meta.durationText }}
          </span>
          <span v-if="model.meta.roundsExecuted !== null" class="meta-pill mono">
            执行 {{ model.meta.roundsExecuted }} 轮
          </span>
          <span v-if="model.meta.requestsUsed !== null" class="meta-pill mono">
            请求 {{ model.meta.requestsUsed
            }}<template v-if="model.meta.maxRequests">/{{ model.meta.maxRequests }}</template>
          </span>
          <span v-if="model.meta.activeSkillName" class="meta-pill">
            Skill：{{ model.meta.activeSkillName }}
          </span>
          <span v-if="model.latency.count > 0" class="meta-pill mono">
            耗时 Min {{ model.latency.min_ms }} / P50 {{ model.latency.p50_ms }} / P95
            {{ model.latency.p95_ms }} / Max {{ model.latency.max_ms }}ms
          </span>
        </div>

        <!-- Multi-Agent Pipeline (only inside modal when present) -->
        <div
          v-if="model.subagent"
          class="modal-pipeline"
          data-testid="multi-agent-pipeline"
        >
          <span class="pipe-tag">
            <Sparkles :size="12" />
            子 Agent 生成 {{ model.subagent.total_cases_ready }} 条用例（新增
            {{ model.subagent.generated_case_count }} / 复用 {{ model.subagent.reused_case_count }}）
          </span>
          <span class="pipe-arrow">→</span>
          <span class="pipe-tag is-main">
            <Bot :size="12" />
            Agent 执行 {{ model.overall.url_count }} 节点 · {{ model.overall.total_cases }} 条用例
          </span>
        </div>

        <!-- Endpoint x URL Health Matrix -->
        <section
          v-if="model.matrixRows.length > 0 && model.matrixColumns.length > 0"
          class="modal-sec"
          data-testid="chart-matrix"
        >
          <div class="modal-sec-head">
            <h5>接口 × 目标 URL 健康矩阵</h5>
            <span class="sec-count mono">
              {{ model.matrixRows.length }} 接口 × {{ model.matrixColumns.length }} 节点
            </span>
          </div>
          <div class="matrix-scroll">
            <table class="matrix-tbl">
              <thead>
                <tr>
                  <th>接口</th>
                  <th v-for="col in model.matrixColumns" :key="col.targetUrlId">
                    <div>{{ col.label }}</div>
                    <div class="th-host mono">{{ col.shortHost }}</div>
                  </th>
                </tr>
              </thead>
              <tbody>
                <tr
                  v-for="row in model.matrixRows"
                  :key="row.endpointKey"
                  :class="{ 'is-div': row.hasDivergence }"
                >
                  <td>
                    <span
                      class="m-method mono"
                      :data-method="row.method"
                      :title="row.method === 'WEBSOCKET' ? 'WEBSOCKET 长连接' : row.method"
                    >
                      {{ row.method === 'WEBSOCKET' ? 'WS' : row.method }}
                    </span>
                    <code class="m-path">{{ row.path }}</code>
                    <span v-if="row.hasDivergence" class="div-tag">节点差异</span>
                  </td>
                  <td v-for="cell in row.cells" :key="cell.targetUrlId">
                    <span v-if="!cell.applicable" class="m-na">—</span>
                    <span v-else class="m-badge mono" :data-tone="matrixCellTone(cell.status)">
                      {{
                        cell.httpStatus !== null
                          ? row.method === 'WEBSOCKET' && cell.httpStatus === 101
                            ? 'WS 101'
                            : `HTTP ${cell.httpStatus}`
                          : cell.status === 'skipped'
                            ? '跳过'
                            : '无响应'
                      }}
                      · {{ cell.passed }}/{{ cell.total }}
                      <template v-if="cell.avgLatencyMs !== null">
                        · {{ Math.round(cell.avgLatencyMs) }}ms
                      </template>
                    </span>
                  </td>
                </tr>
              </tbody>
            </table>
          </div>
        </section>

        <!-- Deduplicated Failure Root-Cause Taxonomy -->
        <section
          v-if="model.failureCauses.length > 0"
          class="modal-sec"
          data-testid="chart-failure-causes"
        >
          <div class="modal-sec-head">
            <h5>失败根因归类（已去重）</h5>
            <span class="sec-count mono">
              共 {{ model.failureCauses.reduce((s, g) => s + g.count, 0) }} 次异常
            </span>
          </div>
          <div class="cause-cards">
            <div v-for="group in model.failureCauses" :key="group.key" class="cause-card">
              <div class="cause-top">
                <span class="cause-name">
                  <AlertTriangle :size="13" />
                  <strong>{{ group.label }}</strong>
                </span>
                <span class="cause-stat mono">{{ group.count }} 次（{{ group.pct }}%）</span>
              </div>
              <ul class="cause-list">
                <li v-for="(s, idx) in group.samples" :key="idx" class="cause-row">
                  <div class="cause-row-meta">
                    <code class="c-ep">{{ s.endpointKey }}</code>
                    <span class="c-node">{{ s.targetLabel }}</span>
                    <span v-if="s.httpStatus !== null" class="c-http mono">
                      HTTP {{ s.httpStatus }}
                    </span>
                    <span v-if="s.occurrences > 1" class="c-dup mono">×{{ s.occurrences }}</span>
                  </div>
                  <div class="c-detail">{{ s.detail }}</div>
                </li>
              </ul>
            </div>
          </div>
        </section>
      </div>
      <template #footer>
        <button type="button" class="btn btn-ghost btn-sm" @click="detailModalOpen = false">
          关闭
        </button>
      </template>
    </AppModal>
  </section>
</template>

<style scoped>
.charts-clean-shell {
  container-type: inline-size;
  margin: 12px 16px 24px;
  padding: 14px 16px 16px;
  background: var(--bg-surface);
  border: 1px solid var(--border-subtle);
  border-radius: 12px;
  display: flex;
  flex-direction: column;
  gap: 12px;
  color: var(--text-primary);
}

/* Single-line minimalist header */
.charts-topbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  flex-wrap: wrap;
  padding-bottom: 10px;
  border-bottom: 1px solid var(--border-subtle);
}

.charts-topbar-left {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
  min-width: 0;
}

.topbar-ico {
  color: var(--accent);
  flex: none;
}

.topbar-title {
  margin: 0;
  font-size: 13.5px;
  font-weight: 700;
  color: var(--text-primary);
}

.verdict-tag {
  font-size: 11px;
  font-weight: 600;
  padding: 1px 8px;
  border-radius: 999px;
  background: var(--bg-subtle);
  color: var(--text-secondary);
}

.verdict-tag[data-verdict='passed'] {
  background: var(--success-soft);
  color: var(--success);
}

.verdict-tag[data-verdict='failed'] {
  background: var(--danger-soft);
  color: var(--danger);
}

.verdict-tag[data-verdict='insufficient_evidence'] {
  background: var(--warning-soft);
  color: var(--warning);
}

.verdict-tag[data-verdict='running'] {
  background: var(--accent-soft);
  color: var(--accent);
}

.inline-metrics {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
  margin-left: 4px;
  font-size: 12px;
  color: var(--text-secondary);
}

.metric-item.is-accent strong {
  color: var(--accent);
}

.metric-item.is-danger {
  color: var(--danger);
  font-weight: 600;
}

.metric-sep {
  color: var(--border-default);
}

.charts-topbar-actions {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  flex: none;
}

.quiet-action-btn {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  height: 26px;
  padding: 0 10px;
  border: 1px solid var(--border-subtle);
  border-radius: 999px;
  background: transparent;
  color: var(--text-secondary);
  font-size: 11.5px;
  font-weight: 500;
  text-decoration: none;
  cursor: pointer;
  transition: border-color 140ms ease, color 140ms ease, background 140ms ease;
}

.quiet-action-btn:hover {
  border-color: var(--border-default);
  background: var(--bg-subtle);
  color: var(--text-primary);
}

.quiet-action-btn.has-alert {
  border-color: var(--danger-border, var(--danger));
  color: var(--danger);
  background: var(--danger-soft);
}

/* 2x2 Airy Chart Grid (container-aware so narrow split panes stack cleanly without clipping) */
.charts-grid-2x2 {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 12px;
}

@container (max-width: 480px) {
  .charts-grid-2x2 {
    grid-template-columns: 1fr;
  }
}

.chart-tile {
  padding: 13px 16px 14px;
  border: 1px solid var(--border-subtle);
  border-radius: 10px;
  background: var(--bg-canvas);
  display: flex;
  flex-direction: column;
  gap: 10px;
  min-width: 0;
  overflow: hidden;
}

.tile-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.tile-head h4 {
  margin: 0;
  font-size: 12.5px;
  font-weight: 650;
  color: var(--text-primary);
  white-space: nowrap;
  flex: none;
}

.tile-head-switch {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  flex: none;
}

.tile-meta {
  font-size: 11px;
  color: var(--text-tertiary);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
  min-width: 0;
}

.mode-pills {
  display: inline-flex;
  align-items: center;
  padding: 2px;
  border-radius: 999px;
  background: var(--bg-subtle);
  gap: 2px;
  flex: none;
}

.mode-pill {
  border: 0;
  background: transparent;
  color: var(--text-tertiary);
  font-size: 10.5px;
  font-weight: 600;
  padding: 1px 7px;
  border-radius: 999px;
  cursor: pointer;
  white-space: nowrap;
}

.mode-pill.is-on {
  background: var(--bg-surface);
  color: var(--text-primary);
}

.tile-empty {
  min-height: 112px;
  display: grid;
  place-items: center;
  font-size: 12px;
  color: var(--text-tertiary);
}

/* Chart 1: Donut */
.donut-stage {
  display: flex;
  align-items: center;
  justify-content: space-around;
  gap: 16px;
  min-height: 130px;
}

.donut-svg {
  width: 104px;
  height: 104px;
  flex: none;
}

.donut-arc {
  cursor: pointer;
  transition: opacity 150ms ease, stroke-width 150ms ease;
}

.donut-val {
  font-size: 15px;
  font-weight: 800;
  fill: var(--text-primary);
  font-family: var(--font-mono);
}

.donut-cap {
  font-size: 9.5px;
  fill: var(--text-tertiary);
}

.donut-legend {
  list-style: none;
  margin: 0;
  padding: 0;
  display: flex;
  flex-direction: column;
  gap: 6px;
  min-width: 112px;
}

.leg-item {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 12px;
  padding: 2px 6px;
  border-radius: 6px;
  cursor: pointer;
}

.leg-item.is-active {
  background: var(--bg-subtle);
}

.leg-item.is-zero {
  opacity: 0.48;
  cursor: default;
}

.leg-dot {
  width: 7px;
  height: 7px;
  border-radius: 999px;
  flex: none;
}

.leg-lbl {
  color: var(--text-secondary);
  white-space: nowrap;
  flex: 1;
}

.leg-cnt {
  color: var(--text-primary);
  font-size: 12px;
}

/* Chart 2 & 4B: Column / Grouped SVG */
.col-svg,
.radar-svg,
.lollipop-svg {
  width: 100%;
  height: auto;
  display: block;
}

.col-group {
  cursor: pointer;
  transition: opacity 140ms ease;
}

.svg-num {
  font-size: 10.5px;
  font-weight: 700;
  fill: var(--text-secondary);
  font-family: var(--font-mono);
}

.svg-axis {
  font-size: 10px;
  fill: var(--text-tertiary);
}

/* Chart 3: Lollipop */
.lollipop-row {
  cursor: pointer;
  transition: opacity 140ms ease;
}

.svg-ep-lbl {
  font-size: 10px;
  fill: var(--text-secondary);
  font-family: var(--font-mono);
}

.svg-ms-lbl {
  font-size: 10px;
  font-weight: 600;
  fill: var(--text-primary);
  font-family: var(--font-mono);
}

.svg-p95 {
  font-size: 9px;
  font-weight: 700;
  fill: var(--warning);
  font-family: var(--font-mono);
}

.svg-tick {
  font-size: 9px;
  fill: var(--text-tertiary);
  font-family: var(--font-mono);
}

/* Chart 4A: Radar & slim fallback */
.radar-vertex {
  cursor: pointer;
}

.slim-cat-list {
  display: flex;
  flex-direction: column;
  justify-content: center;
  gap: 10px;
  min-height: 124px;
}

.slim-cat-row {
  display: grid;
  grid-template-columns: 64px 1fr 42px;
  align-items: center;
  gap: 10px;
  font-size: 12px;
}

.slim-cat-name {
  color: var(--text-secondary);
  white-space: nowrap;
}

.slim-cat-track {
  height: 5px;
  border-radius: 999px;
  background: var(--bg-subtle);
  overflow: hidden;
}

.slim-cat-fill {
  display: block;
  height: 100%;
  border-radius: 999px;
  background: var(--accent);
}

.slim-cat-fill.is-fail {
  background: var(--danger);
}

.slim-cat-val {
  text-align: right;
  font-size: 11.5px;
  color: var(--text-primary);
}

/* Detail Modal */
.detail-modal-body {
  display: flex;
  flex-direction: column;
  gap: 16px;
}

.modal-meta-row {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}

.meta-pill {
  font-size: 11.5px;
  padding: 3px 9px;
  border-radius: 999px;
  background: var(--bg-subtle);
  color: var(--text-secondary);
}

.modal-pipeline {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
  padding: 8px 10px;
  border-radius: 8px;
  background: var(--bg-subtle);
  font-size: 12px;
}

.pipe-tag {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  color: var(--text-primary);
  font-weight: 500;
}

.pipe-tag.is-main {
  color: var(--accent);
}

.pipe-arrow {
  color: var(--text-tertiary);
}

.modal-sec {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.modal-sec-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.modal-sec-head h5 {
  margin: 0;
  font-size: 13px;
  font-weight: 650;
  color: var(--text-primary);
}

.sec-count {
  font-size: 11px;
  color: var(--text-tertiary);
}

.matrix-scroll {
  overflow-x: auto;
  border: 1px solid var(--border-subtle);
  border-radius: 8px;
}

.matrix-tbl {
  width: 100%;
  border-collapse: collapse;
  font-size: 12px;
}

.matrix-tbl th,
.matrix-tbl td {
  padding: 8px 10px;
  text-align: left;
  border-bottom: 1px solid var(--border-subtle);
}

.matrix-tbl th {
  font-size: 11px;
  font-weight: 600;
  color: var(--text-secondary);
  background: var(--bg-subtle);
}

.th-host {
  font-size: 10px;
  font-weight: 400;
  color: var(--text-tertiary);
}

.matrix-tbl tbody tr:last-child td {
  border-bottom: 0;
}

.matrix-tbl tbody tr.is-div {
  background: var(--warning-soft);
}

.m-method {
  font-size: 10.5px;
  font-weight: 700;
  margin-right: 6px;
  color: var(--accent);
}

.m-method[data-method='WEBSOCKET'] {
  color: var(--info, var(--accent));
}

.m-path {
  font-size: 12px;
  color: var(--text-primary);
}

.div-tag {
  margin-left: 6px;
  font-size: 10px;
  font-weight: 600;
  padding: 1px 6px;
  border-radius: 999px;
  background: var(--warning-soft);
  color: var(--warning);
  border: 1px solid var(--warning);
}

.m-na {
  color: var(--text-tertiary);
}

.m-badge {
  display: inline-block;
  font-size: 11px;
  padding: 2px 7px;
  border-radius: 6px;
  background: var(--bg-subtle);
  color: var(--text-secondary);
}

.m-badge[data-tone='pass'] {
  background: var(--success-soft);
  color: var(--success);
}

.m-badge[data-tone='fail'] {
  background: var(--danger-soft);
  color: var(--danger);
}

.cause-cards {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.cause-card {
  padding: 10px 12px;
  border: 1px solid var(--border-subtle);
  border-radius: 8px;
  background: var(--bg-canvas);
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.cause-top {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.cause-name {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  font-size: 12.5px;
  color: var(--danger);
}

.cause-stat {
  font-size: 11.5px;
  color: var(--text-secondary);
}

.cause-list {
  list-style: none;
  margin: 0;
  padding: 0;
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.cause-row {
  padding-top: 6px;
  border-top: 1px dashed var(--border-subtle);
  display: flex;
  flex-direction: column;
  gap: 3px;
}

.cause-row-meta {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
  font-size: 11.5px;
}

.c-ep {
  font-weight: 600;
  color: var(--text-primary);
}

.c-node {
  color: var(--text-secondary);
}

.c-http,
.c-dup {
  font-size: 10.5px;
  padding: 0 6px;
  border-radius: 999px;
  background: var(--bg-subtle);
  color: var(--text-secondary);
}

.c-dup {
  background: var(--danger-soft);
  color: var(--danger);
  font-weight: 600;
}

.c-detail {
  font-size: 11.5px;
  color: var(--danger);
  line-height: 1.45;
  word-break: break-word;
}

.mono {
  font-family: var(--font-mono);
}
</style>
