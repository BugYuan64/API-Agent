/**
 * 工作台测试结果多维统计与归因分析纯函数模块：
 * 从 AcceptanceRunDetail 与 UrlRunSummary[] 确定性派生 KPI、耗时分位、HTTP 状态码分布、
 * 测试类别覆盖、逐 URL 表现、接口耗时排行（带节点标识）、URL×接口健康矩阵及失败根因分类。
 */
import type {
  AcceptanceRunDetail,
  ResultHighlights,
  SubAgentBatchReport,
  UrlRunAssertionItem,
  UrlRunCaseSummary,
  UrlRunSummary,
} from '@/api/workbench'
import { TEST_CATEGORY_LABEL } from '@/lib/testCategories'

export interface OverallStats {
  total_cases: number
  passed: number
  failed: number
  skipped: number
  insufficient_evidence: number
  executable_cases: number
  pass_rate_pct: number
  executable_pass_rate_pct: number
  url_count: number
  endpoint_count: number
}

export interface AssertionStats {
  total: number
  passed: number
  failed: number
  unknown: number
  pass_rate_pct: number
}

export interface LatencyDistribution {
  count: number
  min_ms: number
  p50_ms: number
  avg_ms: number
  p95_ms: number
  max_ms: number
}

export interface HttpStatusBucket {
  key: '1xx' | '2xx' | '3xx' | '4xx' | '5xx' | 'none'
  label: string
  shortLabel: string
  count: number
  pct: number
  tone: 'pass' | 'info' | 'accent' | 'fail' | 'warn'
  codes: Array<{ code: string; count: number }>
}

export interface CategoryBreakdownItem {
  category: string
  label: string
  total: number
  passed: number
  failed: number
  skipped: number
  insufficient: number
  passPct: number
  failPct: number
  otherPct: number
  passRatePct: number
}

export interface PerUrlMetric {
  target_url_id: string
  service_name: string
  label: string
  base_url: string
  shortHost: string
  verdict: string
  endpointCount: number
  total: number
  passed: number
  failed: number
  skipped: number
  insufficient_evidence: number
  passPct: number
  failPct: number
  otherPct: number
  passRatePct: number
  avgLatencyMs: number | null
}

export interface EndpointLatencyItem {
  key: string
  target_url_id: string
  target_label: string
  service_name: string
  base_url: string
  endpoint_key: string
  method: string
  path: string
  status: string
  http_status: number | null
  avg_latency_ms: number
  min_latency_ms: number
  max_latency_ms: number
  widthPct: number
  exceedsP95: boolean
}

export interface MatrixCell {
  targetUrlId: string
  applicable: boolean
  status: string
  httpStatus: number | null
  passed: number
  failed: number
  skipped: number
  insufficient: number
  total: number
  avgLatencyMs: number | null
  failureHint: string
}

export interface MatrixRow {
  endpointKey: string
  method: string
  path: string
  summary: string
  hasDivergence: boolean
  cells: MatrixCell[]
}

export interface FailureCauseGroup {
  key: string
  label: string
  count: number
  pct: number
  tone: 'danger' | 'warn' | 'accent'
  samples: Array<{
    targetLabel: string
    endpointKey: string
    caseName: string
    roundIndex: number
    httpStatus: number | null
    detail: string
    occurrences: number
  }>
}

export interface RunExecutionMeta {
  durationText: string
  roundsExecuted: number | null
  requestsUsed: number | null
  maxRequests: number | null
  activeSkillName: string | null
  divergenceCount: number
}

export interface WorkbenchAnalyticsModel {
  highlights: ResultHighlights | null
  subagent: SubAgentBatchReport | null
  overall: OverallStats
  assertions: AssertionStats
  latency: LatencyDistribution
  httpBuckets: HttpStatusBucket[]
  categories: CategoryBreakdownItem[]
  perUrl: PerUrlMetric[]
  endpointLatencies: EndpointLatencyItem[]
  latencyAxisMax: number
  matrixColumns: Array<{
    targetUrlId: string
    serviceName: string
    label: string
    shortHost: string
    baseUrl: string
  }>
  matrixRows: MatrixRow[]
  failureCauses: FailureCauseGroup[]
  meta: RunExecutionMeta
}

/** 将 10 类测试标识映射为统一中文名称（与 `TEST_CATEGORIES` 同源）。 */
export function categoryLabel(category: string): string {
  return (TEST_CATEGORY_LABEL as Record<string, string>)[category] || category || '其他类别'
}

/** 提取目标基址的主机与端口短标签，供图表坐标轴与对比表复用。 */
export function shortHostLabel(baseUrl: string): string {
  if (!baseUrl) return '-'
  try {
    const parsed = new URL(baseUrl)
    return parsed.host || baseUrl
  } catch {
    return baseUrl.replace(/^https?:\/\//i, '').slice(0, 28)
  }
}

function round1(value: number): number {
  return Math.round(value * 10) / 10
}

function percentile(sorted: number[], p: number): number {
  if (!sorted.length) return 0
  const idx = Math.max(0, Math.min(sorted.length - 1, Math.ceil(sorted.length * p) - 1))
  return round1(sorted[idx])
}

function classifyFailureCause(
  kind: string,
  errorKind: string | null | undefined,
  message: string,
): { key: string; label: string; tone: 'danger' | 'warn' | 'accent' } {
  const k = (kind || '').toLowerCase()
  const ek = (errorKind || '').toLowerCase()
  const msg = message || ''
  if (
    k === 'transport' ||
    ek === 'request_failed' ||
    ek === 'timeout' ||
    ek === 'target_rejected' ||
    ek === 'plan_rejected' ||
    msg.includes('无法连接') ||
    msg.includes('超时')
  ) {
    return { key: 'transport', label: '连接 / 传输失败', tone: 'warn' }
  }
  if (
    k === 'no_stacktrace_leak' ||
    msg.includes('泄露') ||
    msg.includes('java_internal_type_leak') ||
    msg.includes('sql_exception')
  ) {
    return { key: 'leak', label: '内部错误 / 堆栈泄露', tone: 'danger' }
  }
  if (k === 'status') {
    return { key: 'status', label: 'HTTP 状态码不符', tone: 'danger' }
  }
  if (k.startsWith('json') || k === 'contains') {
    return { key: 'body', label: '响应体 / JSON 断言失败', tone: 'accent' }
  }
  if (k === 'content_type') {
    return { key: 'content_type', label: 'Content-Type 不符', tone: 'warn' }
  }
  return { key: 'other', label: '其他断言失败', tone: 'danger' }
}

function latestRoundOf(c: UrlRunCaseSummary) {
  if (!c.rounds || c.rounds.length === 0) return null
  return c.rounds[c.rounds.length - 1]
}

function formatDurationMs(ms: number | null | undefined): string {
  if (typeof ms !== 'number' || !Number.isFinite(ms) || ms <= 0) return '-'
  if (ms < 1000) return `${Math.round(ms)} ms`
  return `${(ms / 1000).toFixed(ms >= 10_000 ? 1 : 2)} s`
}

function pickNiceAxisMax(maxValue: number): number {
  if (maxValue <= 0) return 100
  const magnitude = Math.pow(10, Math.floor(Math.log10(maxValue)))
  const norm = maxValue / magnitude
  const step = norm <= 1.2 ? 1.2 : norm <= 2 ? 2 : norm <= 2.5 ? 2.5 : norm <= 5 ? 5 : 10
  return Math.ceil(step * magnitude)
}

/** 汇总单次验收运行与多 URL 实时结果，确定性构建前端统计看板所需的完整可视化模型。 */
export function buildWorkbenchAnalytics(
  run: AcceptanceRunDetail | null,
  urlSummaries: UrlRunSummary[],
): WorkbenchAnalyticsModel {
  const rawHi = run?.summary_metrics?.result_highlights
  const highlights =
    rawHi && typeof rawHi === 'object' && 'overall' in rawHi ? (rawHi as ResultHighlights) : null

  const subagent: SubAgentBatchReport | null =
    (highlights?.subagent && typeof highlights.subagent === 'object'
      ? highlights.subagent
      : null) ??
    (run?.summary_metrics?.subagent && typeof run.summary_metrics.subagent === 'object'
      ? (run.summary_metrics.subagent as SubAgentBatchReport)
      : null) ??
    (run?.frozen_config?.subagent_report && typeof run.frozen_config.subagent_report === 'object'
      ? (run.frozen_config.subagent_report as SubAgentBatchReport)
      : null)

  // 1. Overall case counts
  const passed = highlights?.overall
    ? highlights.overall.passed
    : urlSummaries.reduce((s, u) => s + (u.passed || 0), 0)
  const failed = highlights?.overall
    ? highlights.overall.failed
    : urlSummaries.reduce((s, u) => s + (u.failed || 0), 0)
  const skipped = highlights?.overall
    ? highlights.overall.skipped
    : urlSummaries.reduce((s, u) => s + (u.skipped || 0), 0)
  const insufficient = highlights?.overall
    ? highlights.overall.insufficient_evidence
    : urlSummaries.reduce((s, u) => s + (u.insufficient_evidence || 0), 0)
  const totalCases = passed + failed + skipped + insufficient
  const executableCases = passed + failed + insufficient
  const passRatePct = totalCases > 0 ? round1((passed / totalCases) * 100) : 0
  const executablePassRatePct = executableCases > 0 ? round1((passed / executableCases) * 100) : 0

  const distinctEndpointKeys = new Set<string>()
  for (const u of urlSummaries) {
    for (const ep of u.endpoints ?? []) distinctEndpointKeys.add(ep.endpoint_key)
  }

  const overall: OverallStats = {
    total_cases: totalCases,
    passed,
    failed,
    skipped,
    insufficient_evidence: insufficient,
    executable_cases: executableCases,
    pass_rate_pct: highlights?.overall?.pass_rate_pct ?? passRatePct,
    executable_pass_rate_pct: executablePassRatePct,
    url_count: highlights?.overall?.url_count ?? urlSummaries.length,
    endpoint_count: distinctEndpointKeys.size,
  }

  // 2. Scan all cases/rounds for latencies, HTTP status buckets, categories, assertions & failure causes
  const allLatencies: number[] = []
  const statusBucketsMap: Record<HttpStatusBucket['key'], Map<string, number>> = {
    '1xx': new Map(),
    '2xx': new Map(),
    '3xx': new Map(),
    '4xx': new Map(),
    '5xx': new Map(),
    none: new Map(),
  }
  const catMap = new Map<
    string,
    { passed: number; failed: number; skipped: number; insufficient: number }
  >()

  let assertTotal = 0
  let assertPassed = 0
  let assertFailed = 0
  let assertUnknown = 0

  const failureGroupMap = new Map<string, FailureCauseGroup>()
  const endpointLatencyList: EndpointLatencyItem[] = []
  const matrixEndpointMeta = new Map<
    string,
    { method: string; path: string; summary: string }
  >()
  const matrixCellLookup = new Map<string, MatrixCell>()

  function humanizeErrorDetail(raw: string): string {
    const t = raw.trim()
    if (!t || t === 'request_failed') return '无法连接目标服务（端口未监听或服务未启动）'
    if (t === 'timeout') return '目标服务请求超时'
    if (t === 'target_rejected') return '目标地址未通过安全白名单校验'
    if (t === 'invalid_url') return '目标 URL 格式无效'
    return t
  }

  function recordFailureSample(
    cause: { key: string; label: string; tone: 'danger' | 'warn' | 'accent' },
    sample: Omit<FailureCauseGroup['samples'][number], 'occurrences'>,
  ) {
    let group = failureGroupMap.get(cause.key)
    if (!group) {
      group = {
        key: cause.key,
        label: cause.label,
        count: 0,
        pct: 0,
        tone: cause.tone,
        samples: [],
      }
      failureGroupMap.set(cause.key, group)
    }
    group.count += 1
    const cleanDetail = humanizeErrorDetail(sample.detail)
    const existing = group.samples.find(
      s =>
        s.targetLabel === sample.targetLabel &&
        s.endpointKey === sample.endpointKey &&
        s.detail === cleanDetail,
    )
    if (existing) {
      existing.occurrences += 1
      return
    }
    if (group.samples.length < 6) {
      group.samples.push({ ...sample, detail: cleanDetail, occurrences: 1 })
    }
  }

  for (const u of urlSummaries) {
    for (const ep of u.endpoints ?? []) {
      if (!matrixEndpointMeta.has(ep.endpoint_key)) {
        matrixEndpointMeta.set(ep.endpoint_key, {
          method: ep.method,
          path: ep.path,
          summary: ep.summary || '',
        })
      }
      const epLats: number[] = []
      let epFailureHint = ''

      for (const c of ep.cases ?? []) {
        const cat = c.category || 'functional'
        const catStats = catMap.get(cat) ?? {
          passed: 0,
          failed: 0,
          skipped: 0,
          insufficient: 0,
        }
        if (c.status === 'passed') catStats.passed += 1
        else if (c.status === 'failed') catStats.failed += 1
        else if (c.status === 'skipped') catStats.skipped += 1
        else catStats.insufficient += 1
        catMap.set(cat, catStats)

        const latestRd = latestRoundOf(c)
        const lat = latestRd?.latency_ms ?? c.latency_ms
        if (typeof lat === 'number' && Number.isFinite(lat) && lat >= 0) {
          allLatencies.push(lat)
          epLats.push(lat)
        }

        // HTTP status bucket (ignore skipped cases that were never sent)
        if (c.status !== 'skipped') {
          const code = latestRd?.http_status ?? c.http_status
          if (typeof code === 'number' && Number.isFinite(code)) {
            const bucketKey: HttpStatusBucket['key'] =
              code >= 100 && code < 200
                ? '1xx'
                : code >= 200 && code < 300
                  ? '2xx'
                  : code >= 300 && code < 400
                    ? '3xx'
                    : code >= 400 && code < 500
                      ? '4xx'
                      : code >= 500
                        ? '5xx'
                        : 'none'
            const m = statusBucketsMap[bucketKey]
            const keyStr = String(code)
            m.set(keyStr, (m.get(keyStr) ?? 0) + 1)
          } else {
            const ek = latestRd?.error_kind || c.error_kind || '无响应'
            const m = statusBucketsMap.none
            m.set(ek, (m.get(ek) ?? 0) + 1)
          }
        }

        // Assertions & failure causes from latest round
        const rdAssertions: UrlRunAssertionItem[] = latestRd?.assertions ?? []
        let recordedCaseFailure = false
        for (const a of rdAssertions) {
          assertTotal += 1
          if (a.passed === true) assertPassed += 1
          else if (a.passed === false) {
            assertFailed += 1
            if (c.status === 'failed') {
              recordedCaseFailure = true
              const cause = classifyFailureCause(
                a.kind,
                latestRd?.error_kind ?? c.error_kind,
                a.message || '',
              )
              const detailText =
                a.message ||
                `${a.kind}${a.pointer ? ` ${a.pointer}` : ''} 期望 ${JSON.stringify(a.expected)} / 实际 ${JSON.stringify(a.actual)}`
              if (!epFailureHint) epFailureHint = cause.label
              recordFailureSample(cause, {
                targetLabel: `${u.service_name} · ${u.label}`,
                endpointKey: ep.endpoint_key,
                caseName: c.case_name,
                roundIndex: latestRd?.round_index ?? 0,
                httpStatus: latestRd?.http_status ?? c.http_status,
                detail: detailText,
              })
            }
          } else {
            assertUnknown += 1
          }
        }
        if (c.status === 'failed' && !recordedCaseFailure) {
          const cause = classifyFailureCause(
            '',
            latestRd?.error_kind ?? c.error_kind,
            latestRd?.error_kind || '执行失败',
          )
          if (!epFailureHint) epFailureHint = cause.label
          recordFailureSample(cause, {
            targetLabel: `${u.service_name} · ${u.label}`,
            endpointKey: ep.endpoint_key,
            caseName: c.case_name,
            roundIndex: latestRd?.round_index ?? 0,
            httpStatus: latestRd?.http_status ?? c.http_status,
            detail: latestRd?.error_kind || c.error_kind || '断言未通过',
          })
        }
      }

      const epAvg = epLats.length
        ? round1(epLats.reduce((a, b) => a + b, 0) / epLats.length)
        : null
      const epHttpStatus =
        ep.http_status ??
        (ep.cases ?? [])
          .map(c => latestRoundOf(c)?.http_status ?? c.http_status)
          .find((s): s is number => typeof s === 'number' && Number.isFinite(s)) ??
        null
      if (epAvg !== null) {
        endpointLatencyList.push({
          key: `${u.target_url_id}::${ep.endpoint_key}`,
          target_url_id: u.target_url_id,
          target_label: u.label || u.service_name || '节点',
          service_name: u.service_name || '',
          base_url: u.base_url || '',
          endpoint_key: ep.endpoint_key,
          method: ep.method,
          path: ep.path,
          status: ep.status,
          http_status: epHttpStatus,
          avg_latency_ms: epAvg,
          min_latency_ms: round1(Math.min(...epLats)),
          max_latency_ms: round1(Math.max(...epLats)),
          widthPct: 0,
          exceedsP95: false,
        })
      }

      const cellTotal = ep.passed + ep.failed + ep.skipped + ep.insufficient_evidence
      matrixCellLookup.set(`${u.target_url_id}::${ep.endpoint_key}`, {
        targetUrlId: u.target_url_id,
        applicable: true,
        status: ep.status,
        httpStatus: epHttpStatus,
        passed: ep.passed,
        failed: ep.failed,
        skipped: ep.skipped,
        insufficient: ep.insufficient_evidence,
        total: cellTotal,
        avgLatencyMs: epAvg,
        failureHint: epFailureHint,
      })
    }
  }

  // Fallback assertion counts from run.summary_metrics if urlSummaries has no inline assertions
  if (assertTotal === 0 && run?.summary_metrics) {
    const sm = run.summary_metrics
    assertPassed = Number(sm.passed_assertions || 0)
    assertFailed = Number(sm.failed_assertions || 0)
    assertUnknown = Number(sm.unknown_assertions || 0)
    assertTotal = assertPassed + assertFailed + assertUnknown
  }

  // Fallback failure causes from highlights.top_failures when urlSummaries had no assertion details
  if (failureGroupMap.size === 0 && highlights?.top_failures?.length) {
    for (const f of highlights.top_failures) {
      const fKind = String(f.kind ?? '')
      const fMsg = String(f.message ?? '')
      const fHttp = typeof f.http_status === 'number' ? f.http_status : null
      const fRound = typeof f.round_index === 'number' ? f.round_index : 0
      const cause = classifyFailureCause(fKind, null, fMsg)
      recordFailureSample(cause, {
        targetLabel: String(f.target_label ?? '节点'),
        endpointKey: String(f.endpoint_key ?? ''),
        caseName: String(f.case_name ?? ''),
        roundIndex: fRound,
        httpStatus: fHttp,
        detail:
          fMsg ||
          `${fKind} 期望 ${JSON.stringify(f.expected)} / 实际 ${JSON.stringify(f.actual)}`,
      })
    }
  }

  const assertions: AssertionStats = {
    total: assertTotal,
    passed: assertPassed,
    failed: assertFailed,
    unknown: assertUnknown,
    pass_rate_pct: assertTotal > 0 ? round1((assertPassed / assertTotal) * 100) : 0,
  }

  // 3. Latency distribution (Min / P50 / Avg / P95 / Max)
  allLatencies.sort((a, b) => a - b)
  const hiLat = highlights?.latency_stats
  const latency: LatencyDistribution =
    allLatencies.length > 0
      ? {
          count: allLatencies.length,
          min_ms: round1(allLatencies[0]),
          p50_ms: percentile(allLatencies, 0.5),
          avg_ms: round1(allLatencies.reduce((a, b) => a + b, 0) / allLatencies.length),
          p95_ms: percentile(allLatencies, 0.95),
          max_ms: round1(allLatencies[allLatencies.length - 1]),
        }
      : hiLat && hiLat.count > 0
        ? {
            count: hiLat.count,
            min_ms: round1(hiLat.avg_ms),
            p50_ms: round1(hiLat.avg_ms),
            avg_ms: round1(hiLat.avg_ms),
            p95_ms: round1(hiLat.p95_ms),
            max_ms: round1(hiLat.max_ms),
          }
        : { count: 0, min_ms: 0, p50_ms: 0, avg_ms: 0, p95_ms: 0, max_ms: 0 }

  // Fallback endpoint latencies from highlights if urlSummaries had no nested cases
  if (endpointLatencyList.length === 0 && highlights?.endpoint_latencies?.length) {
    for (const item of highlights.endpoint_latencies) {
      if (item.avg_latency_ms === null) continue
      endpointLatencyList.push({
        key: `${item.target_url_id}::${item.endpoint_key}`,
        target_url_id: item.target_url_id,
        target_label: item.target_label,
        service_name: '',
        base_url: item.base_url,
        endpoint_key: item.endpoint_key,
        method: item.method,
        path: item.path,
        status: item.status,
        http_status: item.http_status,
        avg_latency_ms: round1(item.avg_latency_ms),
        min_latency_ms: round1(item.avg_latency_ms),
        max_latency_ms: round1(item.avg_latency_ms),
        widthPct: 0,
        exceedsP95: false,
      })
    }
  }

  endpointLatencyList.sort((a, b) => b.avg_latency_ms - a.avg_latency_ms)
  const topLatencyRows = endpointLatencyList.slice(0, 10)
  const rawMaxLat = Math.max(latency.p95_ms, ...topLatencyRows.map(r => r.avg_latency_ms), 1)
  const latencyAxisMax = pickNiceAxisMax(rawMaxLat)
  for (const row of topLatencyRows) {
    row.widthPct = Math.max(3, Math.min(100, round1((row.avg_latency_ms / latencyAxisMax) * 100)))
    row.exceedsP95 = latency.p95_ms > 0 && row.avg_latency_ms >= latency.p95_ms && topLatencyRows.length > 2
  }

  // 4. HTTP Status Code Buckets
  const bucketDefs: Array<{
    key: HttpStatusBucket['key']
    label: string
    shortLabel: string
    tone: HttpStatusBucket['tone']
  }> = [
    ...(statusBucketsMap['1xx'].size > 0
      ? [{ key: '1xx' as const, label: '1xx 协议升级', shortLabel: '1xx', tone: 'info' as const }]
      : []),
    { key: '2xx', label: '2xx 成功', shortLabel: '2xx', tone: 'pass' },
    { key: '3xx', label: '3xx 重定向', shortLabel: '3xx', tone: 'info' },
    { key: '4xx', label: '4xx 校验/拒绝', shortLabel: '4xx', tone: 'accent' },
    { key: '5xx', label: '5xx 服务异常', shortLabel: '5xx', tone: 'fail' },
    { key: 'none', label: '无响应 / 阻断', shortLabel: '无响应', tone: 'warn' },
  ]
  const totalHttpSamples = Object.values(statusBucketsMap).reduce(
    (sum, m) => sum + Array.from(m.values()).reduce((a, b) => a + b, 0),
    0,
  )
  const httpBuckets: HttpStatusBucket[] = bucketDefs.map(def => {
    const m = statusBucketsMap[def.key]
    const codes = Array.from(m.entries())
      .map(([code, count]) => ({ code, count }))
      .sort((a, b) => b.count - a.count)
    const count = codes.reduce((s, item) => s + item.count, 0)
    return {
      ...def,
      count,
      pct: totalHttpSamples > 0 ? round1((count / totalHttpSamples) * 100) : 0,
      codes,
    }
  })

  // 5. Category Breakdown
  const categories: CategoryBreakdownItem[] = Array.from(catMap.entries())
    .map(([category, st]) => {
      const total = st.passed + st.failed + st.skipped + st.insufficient
      const denom = Math.max(1, total)
      const execDenom = st.passed + st.failed + st.insufficient
      return {
        category,
        label: categoryLabel(category),
        total,
        passed: st.passed,
        failed: st.failed,
        skipped: st.skipped,
        insufficient: st.insufficient,
        passPct: round1((st.passed / denom) * 100),
        failPct: round1((st.failed / denom) * 100),
        otherPct: round1(((st.skipped + st.insufficient) / denom) * 100),
        passRatePct: execDenom > 0 ? round1((st.passed / execDenom) * 100) : 0,
      }
    })
    .sort((a, b) => b.failed - a.failed || b.total - a.total)

  // 6. Per-URL Comparison
  const hiPerUrlMap = new Map(
    (highlights?.per_url_highlights ?? []).map(item => [item.target_url_id, item]),
  )
  const perUrlSource =
    urlSummaries.length > 0
      ? urlSummaries.map(u => {
          const hiItem = hiPerUrlMap.get(u.target_url_id)
          const uLats = (u.endpoints ?? []).flatMap(ep =>
            (ep.cases ?? [])
              .map(c => latestRoundOf(c)?.latency_ms ?? c.latency_ms)
              .filter((v): v is number => typeof v === 'number' && Number.isFinite(v) && v >= 0),
          )
          const avgLat = uLats.length
            ? round1(uLats.reduce((a, b) => a + b, 0) / uLats.length)
            : (hiItem?.avg_latency_ms ?? null)
          return {
            target_url_id: u.target_url_id,
            service_name: u.service_name,
            label: u.label,
            base_url: u.base_url,
            verdict: u.verdict,
            endpointCount: u.endpoint_count || u.endpoints?.length || 0,
            passed: u.passed,
            failed: u.failed,
            skipped: u.skipped,
            insufficient_evidence: u.insufficient_evidence,
            avgLatencyMs: avgLat,
          }
        })
      : (highlights?.per_url_highlights ?? []).map(item => ({
          target_url_id: item.target_url_id,
          service_name: item.service_name,
          label: item.label,
          base_url: item.base_url,
          verdict: item.verdict,
          endpointCount: 0,
          passed: item.passed,
          failed: item.failed,
          skipped: item.skipped,
          insufficient_evidence: item.insufficient_evidence,
          avgLatencyMs: item.avg_latency_ms,
        }))

  const perUrl: PerUrlMetric[] = perUrlSource.map(item => {
    const total = item.passed + item.failed + item.skipped + item.insufficient_evidence
    const denom = Math.max(1, total)
    const execDenom = item.passed + item.failed + item.insufficient_evidence
    return {
      ...item,
      shortHost: shortHostLabel(item.base_url),
      total,
      passPct: round1((item.passed / denom) * 100),
      failPct: round1((item.failed / denom) * 100),
      otherPct: round1(((item.skipped + item.insufficient_evidence) / denom) * 100),
      passRatePct: execDenom > 0 ? round1((item.passed / execDenom) * 100) : 0,
    }
  })

  // 7. Endpoint x Target URL Health Matrix
  const matrixColumns = perUrl.map(u => ({
    targetUrlId: u.target_url_id,
    serviceName: u.service_name,
    label: u.label,
    shortHost: u.shortHost,
    baseUrl: u.base_url,
  }))
  const matrixRows: MatrixRow[] = Array.from(matrixEndpointMeta.entries()).map(
    ([epKey, metaInfo]) => {
      const cells: MatrixCell[] = matrixColumns.map(col => {
        const found = matrixCellLookup.get(`${col.targetUrlId}::${epKey}`)
        if (found) return found
        return {
          targetUrlId: col.targetUrlId,
          applicable: false,
          status: 'na',
          httpStatus: null,
          passed: 0,
          failed: 0,
          skipped: 0,
          insufficient: 0,
          total: 0,
          avgLatencyMs: null,
          failureHint: '',
        }
      })
      const activeCells = cells.filter(c => c.applicable)
      const sigs = new Set(activeCells.map(c => `${c.status}:${c.httpStatus ?? 'null'}`))
      return {
        endpointKey: epKey,
        method: metaInfo.method,
        path: metaInfo.path,
        summary: metaInfo.summary,
        hasDivergence: activeCells.length >= 2 && sigs.size > 1,
        cells,
      }
    },
  )

  // 8. Failure Cause Groups sorted by count
  const totalFailureEvents = Array.from(failureGroupMap.values()).reduce((s, g) => s + g.count, 0)
  const failureCauses = Array.from(failureGroupMap.values())
    .map(g => ({
      ...g,
      pct: totalFailureEvents > 0 ? round1((g.count / totalFailureEvents) * 100) : 0,
    }))
    .sort((a, b) => b.count - a.count)

  // 9. Run Meta
  const budget = run?.budget_usage ?? {}
  const activeSkillName =
    run?.applied_skills && run.applied_skills.length > 0 ? run.applied_skills[0].name : null
  const divergenceCount =
    highlights?.cross_node_divergences?.length ??
    matrixRows.filter(r => r.hasDivergence).length

  const meta: RunExecutionMeta = {
    durationText: formatDurationMs(run?.duration_ms),
    roundsExecuted:
      typeof budget.rounds_executed === 'number' ? budget.rounds_executed : null,
    requestsUsed:
      typeof budget.target_requests_used === 'number' ? budget.target_requests_used : null,
    maxRequests:
      typeof budget.max_target_requests === 'number' ? budget.max_target_requests : null,
    activeSkillName,
    divergenceCount,
  }

  return {
    highlights,
    subagent,
    overall,
    assertions,
    latency,
    httpBuckets,
    categories,
    perUrl,
    endpointLatencies: topLatencyRows,
    latencyAxisMax,
    matrixColumns,
    matrixRows,
    failureCauses,
    meta,
  }
}
