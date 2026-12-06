/** 接口测试工作台纯函数与常量：封装方法/正文归一化、响应转换、子用例徽标与历史条目映射，不持有页面响应式状态。 */
import { ApiError } from '@/api/client'
import type {
  BodyMode,
  ConsoleHistory,
  ConsoleHistoryDetail,
  ConsoleResponse,
  ConsoleResult,
  ConsoleRunLiveFrame,
  ConsoleRunSummary,
  ConsoleSubCase,
  HttpMethod,
} from '@/api/types'
import type { HistoryBadge, HistoryEntry } from '@/components/HistoryList.vue'
import type { HeaderRow } from '@/composables/useHeaderRows'
import { formatDuration, formatRelative, statusTone } from '@/lib/format'
import { presentResult } from '@/lib/results'

export interface ConsoleRequestForm {
  method: HttpMethod
  url: string
  bodyMode: BodyMode
  body: string
}

export interface ConsoleSample {
  label: string
  method: HttpMethod
  url: string
  body: string
  headers?: Record<string, string>
}

export interface ConsoleBadgeMeta {
  label: string
  tone: string
}

export interface BlockedRedirectInfo {
  status: number
  reason: string | null
  location: string | null
}

export const CONSOLE_METHODS: readonly HttpMethod[] = [
  'GET',
  'POST',
  'PUT',
  'PATCH',
  'DELETE',
  'HEAD',
  'OPTIONS',
]

export const CONSOLE_BODY_MODES: readonly { value: BodyMode; label: string }[] = [
  { value: 'none', label: 'none' },
  { value: 'json', label: 'JSON' },
  { value: 'text', label: 'Text' },
  { value: 'form', label: 'x-www-form-urlencoded' },
]

/** CRM 双后端（Java 8081 + Python RAG 8002）HTTP/SSE 快捷示例，贴合接口测试页单接口调试与 SSE 场景。 */
export const CONSOLE_SAMPLES: readonly ConsoleSample[] = [
  {
    label: 'Java 登录',
    method: 'POST',
    url: 'http://127.0.0.1:8081/api/user/login',
    body: '{\n  "email": "demo@example.com",\n  "password": "DEMO_PASSWORD_123"\n}',
  },
  {
    label: '客户列表',
    method: 'GET',
    url: 'http://127.0.0.1:8081/api/customer/list?pageNum=1&pageSize=10',
    body: '',
    headers: { token: 'REPLACE_WITH_TOKEN' },
  },
  {
    label: '客户详情',
    method: 'GET',
    url: 'http://127.0.0.1:8081/api/customer/1',
    body: '',
    headers: { token: 'REPLACE_WITH_TOKEN' },
  },
  {
    label: 'RAG 健康',
    method: 'GET',
    url: 'http://127.0.0.1:8002/health',
    body: '',
  },
  {
    label: 'RAG 问答',
    method: 'POST',
    url: 'http://127.0.0.1:8002/ask',
    body: '{\n  "question": "CRM系统有哪些核心功能模块？"\n}',
  },
  {
    label: 'RAG 流式 SSE',
    method: 'POST',
    url: 'http://127.0.0.1:8002/ask/stream',
    body: '{\n  "question": "简述CRM核心模块"\n}',
  },
]

const BODYLESS_METHODS: readonly HttpMethod[] = ['GET', 'HEAD', 'OPTIONS']

/** 判断给定 HTTP 方法是否允许发送请求体（GET、HEAD、OPTIONS 不允许携带正文）。 */
export function methodAllowsBody(method: HttpMethod): boolean {
  return !BODYLESS_METHODS.includes(method)
}

/** 将历史或外部字符串规范化为控制台支持的 HTTP 方法，非法值回退为 GET。 */
export function normalizeHttpMethod(raw: string | null | undefined): HttpMethod {
  const upper = String(raw ?? 'GET').trim().toUpperCase()
  return (CONSOLE_METHODS as readonly string[]).includes(upper) ? (upper as HttpMethod) : 'GET'
}

/** 结合 HTTP 方法规范化请求体编码类型；不允许正文的请求强制收敛为 none。 */
export function normalizeBodyMode(raw: string | null | undefined, method: HttpMethod): BodyMode {
  if (!methodAllowsBody(method)) return 'none'
  const candidate = String(raw ?? 'none').trim().toLowerCase()
  if (candidate === 'json' || candidate === 'text' || candidate === 'form' || candidate === 'none') {
    return candidate
  }
  return 'none'
}

/** 将历史或子用例的响应头字典统一归一化为 string[] 值列表。 */
export function normalizeResponseHeaders(
  headers: Record<string, unknown> | null | undefined,
): Record<string, string[]> {
  const out: Record<string, string[]> = {}
  if (!headers || typeof headers !== 'object') return out
  for (const [key, value] of Object.entries(headers)) {
    if (Array.isArray(value)) {
      out[key] = value.map((item) => String(item))
    } else if (value != null) {
      out[key] = [String(value)]
    }
  }
  return out
}

/** 将未知值字典扁平化为字符串键值对，供详情面板展示请求头。 */
export function toStringRecord(headers: Record<string, unknown> | null | undefined): Record<string, string> {
  const out: Record<string, string> = {}
  if (!headers || typeof headers !== 'object') return out
  for (const [key, value] of Object.entries(headers)) {
    out[key] = typeof value === 'string' ? value : JSON.stringify(value)
  }
  return out
}

/** 将请求头对象转换为可编辑行列表；空对象补一条空白占位行。 */
export function toHeaderRows(headers: Record<string, unknown> | null | undefined): HeaderRow[] {
  const entries = Object.entries(headers ?? {}).map(([name, value]) => ({
    name,
    value: typeof value === 'string' ? value : JSON.stringify(value),
  }))
  return entries.length ? entries : [{ name: '', value: '' }]
}

/** 判断异常是否为指定 HTTP 状态码集合内的 ApiError（兼容跨模块桩对象）。 */
export function isApiStatus(failure: unknown, statuses: number[]): boolean {
  if (!failure || typeof failure !== 'object') return false
  if (failure instanceof ApiError) return statuses.includes(failure.status)
  const candidate = failure as { name?: unknown; status?: unknown }
  return (
    candidate.name === 'ApiError' &&
    typeof candidate.status === 'number' &&
    statuses.includes(candidate.status)
  )
}

/** 生成单条 AI 子用例的状态标签与语义色调。 */
export function subCaseBadgeMeta(subCase: ConsoleSubCase): ConsoleBadgeMeta {
  if (!subCase.ok) {
    return { label: subCase.error_kind || '传输失败', tone: 'danger' }
  }
  if (subCase.assertion_summary) {
    return subCase.assertion_summary.passed
      ? { label: subCase.status_code ? `HTTP ${subCase.status_code} · 通过` : '通过', tone: 'success' }
      : { label: subCase.status_code ? `HTTP ${subCase.status_code} · 断言未通过` : '断言未通过', tone: 'danger' }
  }
  if (subCase.status_code != null) {
    const tone =
      subCase.status_code >= 500
        ? 'danger'
        : subCase.status_code >= 400
          ? 'warning'
          : subCase.status_code >= 300
            ? 'info'
            : subCase.status_code >= 200
              ? 'success'
              : 'neutral'
    return { label: `HTTP ${subCase.status_code}`, tone }
  }
  return { label: '完成', tone: 'neutral' }
}

/** 计算只读回放横幅右侧的状态徽标。 */
export function buildReadonlyStatusBadge(
  activeSubCase: ConsoleSubCase | null,
  result: ConsoleResult | null,
): ConsoleBadgeMeta | null {
  if (activeSubCase) return subCaseBadgeMeta(activeSubCase)
  if (result?.response) {
    return { label: `HTTP ${result.response.status}`, tone: statusTone(result.response.status) }
  }
  if (result) {
    const info = presentResult(result, result.response?.status)
    return { label: info.title, tone: info.tone }
  }
  return null
}

/** 将 AI 子用例快照转换为控制台统一的 ConsoleResult 展示结构。 */
export function subCaseToConsoleResult(subCase: ConsoleSubCase): ConsoleResult {
  const hasHttpResponse = subCase.ok || subCase.status_code != null
  return hasHttpResponse
    ? {
        ok: subCase.ok,
        history_id: subCase.parent_id,
        request: { method: subCase.method, url: subCase.url },
        response: {
          status: subCase.status_code ?? 0,
          reason: subCase.response_reason ?? null,
          http_version: subCase.http_version ?? null,
          headers: normalizeResponseHeaders(subCase.response_headers),
          body: subCase.response_preview,
          body_bytes: subCase.response_bytes ?? 0,
          body_truncated: (subCase.response_preview?.length ?? 0) >= 8192,
          body_encoding: null,
          elapsed_ms: subCase.elapsed_ms ?? 0,
          redirects: Array.isArray(subCase.redirects) ? subCase.redirects : [],
          sse: subCase.sse ?? null,
        },
        error_kind: subCase.error_kind,
        error_message: subCase.error_message,
        elapsed_ms: subCase.elapsed_ms ?? 0,
        result_code: subCase.result_code,
        result_status: subCase.result_status,
      }
    : {
        ok: false,
        history_id: subCase.parent_id,
        request: { method: subCase.method, url: subCase.url },
        response: null,
        error_kind: subCase.error_kind,
        error_message: subCase.error_message,
        elapsed_ms: subCase.elapsed_ms ?? 0,
        result_code: subCase.result_code,
        result_status: subCase.result_status,
      }
}

/** 将控制台历史详情记录转换为 ConsoleResult 展示结构。 */
export function historyDetailToConsoleResult(record: ConsoleHistoryDetail): ConsoleResult {
  const res: ConsoleResult = record.ok
    ? {
        ok: true,
        history_id: record.id,
        request: { method: record.method, url: record.url },
        response: {
          status: record.status_code ?? 0,
          reason: record.response_reason ?? null,
          http_version: record.http_version ?? null,
          headers: normalizeResponseHeaders(record.response_headers),
          body: record.response_preview,
          body_bytes: record.response_bytes,
          body_truncated: (record.response_preview?.length ?? 0) >= 8192,
          body_encoding: null,
          elapsed_ms: record.elapsed_ms,
          redirects: Array.isArray(record.redirects) ? record.redirects : [],
          sse: record.sse ?? null,
        },
        error_kind: null,
        error_message: null,
        elapsed_ms: record.elapsed_ms,
      }
    : {
        ok: false,
        history_id: record.id,
        request: { method: record.method, url: record.url },
        response: null,
        error_kind: record.error_kind,
        error_message: record.error_message,
        elapsed_ms: record.elapsed_ms,
      }
  res.result_code = record.result_code
  res.result_status = record.result_status
  return res
}

/** 响应体展示：单次 JSON 解析并美化，其它类型原样展示。 */
export function formatResponseBody(body: string | null | undefined): string {
  if (body == null) return ''
  const trimmed = body.trim()
  if (!trimmed.startsWith('{') && !trimmed.startsWith('[')) return body
  try {
    return JSON.stringify(JSON.parse(trimmed), null, 2)
  } catch {
    return body
  }
}

/**
 * 目标返回 3xx 且没有跟随时，提取它的 Location 供界面提示。
 * 只在响应状态是 3xx 且 redirects 为空（即未跟随）时返回；否则为 null。
 */
export function extractBlockedRedirect(response: ConsoleResponse | null | undefined): BlockedRedirectInfo | null {
  if (!response || response.status < 300 || response.status >= 400) return null
  if (response.redirects.length) return null
  const location = response.headers['location']?.[0] ?? null
  return { status: response.status, reason: response.reason, location }
}

/** 将请求历史记录映射成共享历史列的条目（含 AI 标注徽标与后台运行脉冲态）。 */
export function mapConsoleHistoryToEntry(
  record: ConsoleHistory,
  activeRunId: string | null,
  activeRunProgress: ConsoleRunSummary | null,
): HistoryEntry {
  const running =
    record.status === 'running' ||
    record.status === 'queued' ||
    record.id === activeRunId
  const aiBadgeLabel = record.badge?.trim() || (record.source === 'ai' ? 'AI 测试' : '')
  const badges: HistoryBadge[] = []
  if (aiBadgeLabel) {
    badges.push({ label: aiBadgeLabel, tone: 'info' })
  }
  if ((record.total_rounds ?? 1) > 1) {
    badges.push({ label: `${record.total_rounds} 轮`, tone: 'neutral' })
  }

  let statusText: string
  let tone: string
  if (running) {
    const cooling =
      activeRunProgress?.id === record.id && activeRunProgress.stage === 'cooling_down'
    statusText = cooling ? '冷却中' : '运行中'
    tone = 'info'
  } else if (record.status === 'cancelled') {
    statusText = '已取消'
    tone = 'neutral'
  } else if (record.status === 'interrupted') {
    statusText = '已中断'
    tone = 'warning'
  } else if (record.source === 'ai' && (record.sub_case_count ?? 0) > 0) {
    if (record.ok) {
      statusText = `通过 · ${record.sub_case_count} 条`
      tone = 'success'
    } else if (record.error_kind) {
      const info = presentResult(record)
      statusText = info.title
      tone = info.tone
    } else {
      statusText = `异常 · ${record.sub_case_count} 条`
      tone = 'warning'
    }
  } else {
    statusText = record.ok ? String(record.status_code ?? '完成') : presentResult(record).title
    tone = record.ok ? statusTone(record.status_code) : presentResult(record).tone
  }

  return {
    id: record.id,
    label: record.title?.trim() || `${record.method} ${record.url}`,
    status: statusText,
    tone,
    meta: running
      ? formatRelative(record.created_at)
      : `${formatRelative(record.created_at)} · ${formatDuration(record.elapsed_ms)}`,
    ...(badges.length ? { badges } : {}),
    running,
    source: record.source,
    raw: record,
    at: record.created_at,
  }
}

/** 构造订阅后台运行时的初始运行进度摘要。 */
export function buildConsoleRunHint(
  runId: string,
  hint: Partial<ConsoleRunSummary>,
  defaults: { method: HttpMethod; url: string; cooldownMs: number },
  previous: ConsoleRunSummary | null,
): ConsoleRunSummary {
  return {
    id: runId,
    source: hint.source ?? previous?.source ?? 'manual',
    title: hint.title ?? previous?.title ?? null,
    badge: hint.badge ?? previous?.badge ?? null,
    status: hint.status ?? 'running',
    stage: hint.stage ?? 'executing',
    method: hint.method ?? defaults.method,
    url: hint.url ?? defaults.url,
    ok: hint.ok ?? false,
    status_code: hint.status_code ?? null,
    elapsed_ms: hint.elapsed_ms ?? 0,
    error_kind: hint.error_kind ?? null,
    error_message: hint.error_message ?? null,
    total_rounds: hint.total_rounds ?? 1,
    current_round: hint.current_round ?? 0,
    total_cases: hint.total_cases ?? 1,
    completed_cases: hint.completed_cases ?? 0,
    cooldown_ms: hint.cooldown_ms ?? defaults.cooldownMs,
    cooldown_remaining_ms: hint.cooldown_remaining_ms ?? null,
    summary: hint.summary ?? null,
    created_at: hint.created_at ?? null,
  }
}

/** 将实时 NDJSON 进度帧（progress / cooling_down / case_done）合并为最新的运行摘要。 */
export function mergeConsoleProgressFrame(
  runId: string,
  frame: Extract<ConsoleRunLiveFrame, { type: 'progress' | 'cooling_down' | 'case_done' }>,
  previous: ConsoleRunSummary | null,
  defaults: { method: HttpMethod; url: string; cooldownMs: number },
): ConsoleRunSummary {
  if (frame.type === 'progress') {
    return {
      id: frame.id,
      source: frame.source,
      title: frame.title,
      badge: frame.badge,
      status: frame.status,
      stage: frame.stage,
      method: frame.method,
      url: frame.url,
      ok: frame.ok,
      status_code: frame.status_code,
      elapsed_ms: frame.elapsed_ms,
      error_kind: frame.error_kind,
      error_message: frame.error_message,
      total_rounds: frame.total_rounds,
      current_round: frame.current_round,
      total_cases: frame.total_cases,
      completed_cases: frame.completed_cases,
      cooldown_ms: frame.cooldown_ms,
      cooldown_remaining_ms: frame.cooldown_remaining_ms,
      summary: frame.summary,
      created_at: frame.created_at,
    }
  }
  if (frame.type === 'cooling_down') {
    return {
      ...(previous ?? {
        id: runId,
        source: 'ai',
        title: null,
        badge: 'AI 测试',
        status: 'running',
        stage: 'cooling_down',
        method: defaults.method,
        url: defaults.url,
        ok: false,
        status_code: null,
        elapsed_ms: 0,
        error_kind: null,
        error_message: null,
        total_rounds: frame.round,
        current_round: frame.round,
        total_cases: 1,
        completed_cases: 0,
        cooldown_ms: frame.cooldown_ms,
        cooldown_remaining_ms: frame.cooldown_remaining_ms,
        summary: null,
        created_at: null,
      }),
      stage: 'cooling_down',
      current_round: frame.round,
      cooldown_ms: frame.cooldown_ms,
      cooldown_remaining_ms: frame.cooldown_remaining_ms,
    }
  }
  return {
    ...(previous ?? {
      id: runId,
      source: 'ai',
      title: null,
      badge: 'AI 测试',
      status: 'running',
      stage: 'executing',
      method: frame.case.method,
      url: frame.case.url,
      ok: frame.case.ok,
      status_code: frame.case.status_code,
      elapsed_ms: frame.case.elapsed_ms ?? 0,
      error_kind: frame.case.error_kind,
      error_message: frame.case.error_message,
      total_rounds: frame.round,
      current_round: frame.round,
      total_cases: frame.total_cases,
      completed_cases: frame.completed_cases,
      cooldown_ms: defaults.cooldownMs,
      cooldown_remaining_ms: null,
      summary: null,
      created_at: null,
    }),
    stage: 'executing',
    current_round: frame.round,
    completed_cases: frame.completed_cases,
    total_cases: frame.total_cases,
    cooldown_remaining_ms: null,
  }
}
