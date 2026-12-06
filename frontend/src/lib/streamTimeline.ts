/** WebSocket 时间线、状态标签与历史条目纯函数：集中管理事件展示格式化、单次 JSON 美化缓存与 AI 子用例状态映射。 */

import type { HistoryBadge, HistoryEntry } from '@/components/HistoryList.vue'
import type {
  StreamEvent,
  StreamHistoryItem,
  StreamSession,
  StreamSubCaseSummary,
  StreamSuiteStatus,
} from '@/api/types'
import { describeStopReason, formatRelative } from '@/lib/format'

/** 仍处于后台活跃运行态的长连接/套件状态集合。 */
export const ACTIVE_STREAM_STATUSES = new Set(['queued', 'connecting', 'running', 'open'])

/** 示例连接配置。 */
export interface StreamSample {
  label: string
  url: string
  subprotocols: string
  scheduled: string
  headers?: Record<string, string>
}

/** CRM Java 后端真实 WebSocket 快捷示例（直连 8081，Python RAG 8002 无 WS 端点）。 */
export const STREAM_SAMPLES: readonly StreamSample[] = [
  {
    label: 'CRM Java WS 双向对话',
    url: 'ws://127.0.0.1:8081/api/ws/chat?room=lobby&name=API测试端',
    subprotocols: '',
    scheduled: '{"type":"ping"}\n{"type":"peers"}\n你好，来自 API-Agent WebSocket 客户端',
  },
  {
    label: 'CRM WS 自定义消息测试',
    url: 'ws://127.0.0.1:8081/api/ws/chat?room=qa-room&name=测试节点',
    subprotocols: '',
    scheduled: '{"type":"ping"}\n{"content":"这是一条 CRM WebSocket 实时测试消息"}',
  },
]

export type StreamFilter = 'all' | 'in' | 'out'
export type StreamEventTone = 'in' | 'out' | 'open' | 'close' | 'error' | 'comment'
export type StreamStatusTone = 'info' | 'neutral' | 'danger' | 'success'
export type StreamSubCaseTone = 'success' | 'danger' | 'warning' | 'info' | 'neutral'
export type StreamHistoryRecord = StreamHistoryItem & { finished?: boolean }

const eventBodyCache = new WeakMap<StreamEvent, string>()

/** 把逗号分隔的子协议文本解析成数组，既供握手提交也供折叠标题统计数量。 */
export function parseSubprotocols(text: string): string[] {
  return text
    .split(',')
    .map((item) => item.trim())
    .filter(Boolean)
}

/** 把多行文本框拆成待发消息列表：空行忽略，但保留行内空格。 */
export function parseScheduledMessages(text: string): string[] {
  return text.split(/\r?\n/).filter((line) => line.trim().length > 0)
}

/** 根据当前会话及 finished 生成展示色调；运行中 AI 套件为 info，终止错误为 danger，其余结束状态按终态区分。 */
export function streamStatusTone(session: StreamSession | null, isSuiteRunning: boolean): StreamStatusTone {
  if (isSuiteRunning) return 'info'
  if (!session) return 'neutral'
  if (session.finished) {
    if (session.status === 'error' || session.status === 'failed') return 'danger'
    if (session.status === 'passed') return 'success'
    return 'neutral'
  }
  return 'success'
}

/** 将当前会话状态转换为中文标签；无会话显示未连接，未知状态保留原值。 */
export function streamStatusLabel(
  session: StreamSession | null,
  suiteStatus: StreamSuiteStatus | null,
  isSuiteRunning: boolean,
): string {
  if (isSuiteRunning) {
    if (suiteStatus?.stage === 'cooling_down') return '轮间冷却中'
    return 'AI 测试运行中'
  }
  if (!session) return '未连接'
  const labels: Record<string, string> = {
    queued: '排队中',
    connecting: '握手中',
    running: '运行中',
    open: '已连接',
    closed: '已关闭',
    completed: '已完成',
    passed: '通过',
    failed: '断言失败',
    error: '出错',
    cancelled: '已停止',
    interrupted: '已中断',
  }
  return labels[session.status] ?? session.status
}

/** 将后端子用例状态映射为芯片语义色。 */
export function subCaseTone(item: StreamSubCaseSummary): StreamSubCaseTone {
  if (item.error_kind || item.status === 'error' || item.status === 'failed') return 'danger'
  if (item.status === 'cancelled' || item.status === 'interrupted') return 'warning'
  if (item.status === 'closed' || item.status === 'completed' || item.status === 'passed') return 'success'
  if (ACTIVE_STREAM_STATUSES.has(item.status)) return 'info'
  return 'neutral'
}

/** 将后端子用例状态映射为简洁中文标签。 */
export function subCaseStatusLabel(status: string): string {
  const labels: Record<string, string> = {
    passed: '通过',
    failed: '失败',
    closed: '已关闭',
    completed: '已完成',
    error: '异常',
    cancelled: '已取消',
    interrupted: '已中断',
    running: '运行中',
    connecting: '握手中',
    open: '已连接',
  }
  return labels[status] ?? status
}

/** 按事件方向和种类返回中文标签；发送方向优先，未知事件种类保留原值。 */
export function eventLabel(event: StreamEvent): string {
  if (event.direction === 'out') return '发送'
  const labels: Record<string, string> = {
    open: '已连接',
    close: '已关闭',
    comment: '注释',
    message: event.event_name ? `事件 ${event.event_name}` : '消息',
    text: '文本帧',
    binary: '二进制帧',
    error: '错误',
    raw: '原始行',
  }
  return labels[event.kind] ?? event.kind
}

/** 判断事件是否携带可展开的正文或截断提示（纯生命周期事件如无正文「已连接」不需要展开按钮）。 */
export function isEventExpandable(event: StreamEvent): boolean {
  return Boolean((event.data && event.data.length > 0) || event.truncated)
}

/** 较长或明显多行的帧（如 welcome / peers 大 JSON）默认折叠为紧凑单行摘要，避免刷屏占满时间线。 */
export function shouldAutoCollapseEvent(event: StreamEvent): boolean {
  if (!event.data) return false
  if (event.data.length >= 160) return true
  const newlineCount = (event.data.match(/\n/g) ?? []).length
  return newlineCount >= 4
}

/** 若帧内容是包含字符串 type 字段的 JSON 对象，提取简短类型标签（如 welcome / ping / peers）供标题栏速览。 */
export function eventJsonTypeBadge(event: StreamEvent): string | null {
  const raw = (event.data ?? '').trim()
  if (!raw.startsWith('{') || raw.length > 16384) return null
  try {
    const parsed = JSON.parse(raw) as unknown
    if (parsed && typeof parsed === 'object' && !Array.isArray(parsed)) {
      const t = (parsed as Record<string, unknown>).type
      if (typeof t === 'string' && t.trim() && t.trim().length <= 28) {
        return t.trim()
      }
    }
  } catch {
    // 非标准 JSON 时忽略类型标签
  }
  return null
}

/** 生成事件正文展示：短小 JSON 保持单行紧凑不浪费垂直空间，复杂长 JSON 单次美化并按事件对象缓存。 */
export function eventBody(event: StreamEvent): string {
  const cached = eventBodyCache.get(event)
  if (cached !== undefined) return cached
  const data = event.data ?? ''
  let formatted = data
  if (event.kind === 'binary') {
    formatted = `base64: ${data.slice(0, 600)}`
  } else {
    const trimmed = data.trim()
    if (trimmed.startsWith('{') || trimmed.startsWith('[')) {
      try {
        const parsed = JSON.parse(trimmed)
        const compact = JSON.stringify(parsed)
        formatted = compact.length <= 96 ? compact : JSON.stringify(parsed, null, 2)
      } catch {
        formatted = data
      }
    }
  }
  eventBodyCache.set(event, formatted)
  return formatted
}

/** 折叠态在标题栏展示单行内容摘要，便于快速识别每条收发消息。 */
export function eventPreview(event: StreamEvent): string {
  const raw = (event.data ?? '').replace(/\s+/g, ' ').trim()
  if (!raw) return ''
  const text = event.kind === 'binary' ? `base64: ${raw}` : raw
  return text.length > 120 ? `${text.slice(0, 120)}…` : text
}

/** 按生命周期与收发方向映射色彩语义，突出区分接收、发送、连接、关闭与错误帧。 */
export function eventTone(event: StreamEvent): StreamEventTone {
  if (event.kind === 'error') return 'error'
  if (event.kind === 'open') return 'open'
  if (event.kind === 'close') return 'close'
  if (event.kind === 'comment') return 'comment'
  return event.direction === 'out' ? 'out' : 'in'
}

/** 判断事件是否属于连接生命周期类帧（建连、关闭、错误或注释）。 */
export function isEventLifecycle(event: StreamEvent): boolean {
  return ['open', 'close', 'error', 'comment'].includes(event.kind)
}

/** 将事件列表格式化为纯文本时间线，供工具栏导出复制。 */
export function formatTimelineExport(events: readonly StreamEvent[]): string {
  return events
    .map((event) => `[${event.sequence}] ${event.direction} ${eventLabel(event)}: ${event.data ?? ''}`)
    .join('\n')
}

/** 判断历史记录是否仍处于活跃运行态（同时兼容 finished 布尔字段与后端状态字段）。 */
export function isStreamHistoryRunning(record: StreamHistoryRecord): boolean {
  if (typeof record.finished === 'boolean') return !record.finished
  return ACTIVE_STREAM_STATUSES.has(record.status)
}

/** 将历史条目的运行状态或结束原因转为中文状态文案。 */
export function historyStatusLabel(record: StreamHistoryRecord, running: boolean): string {
  if (running) {
    if (record.status === 'open') return '已连接'
    if (record.status === 'connecting') return '握手中'
    return '运行中'
  }
  if (record.stop_reason) {
    return typeof describeStopReason === 'function' ? describeStopReason(record.stop_reason) : record.stop_reason
  }
  const fallback: Record<string, string> = {
    completed: '已完成',
    closed: '已关闭',
    cancelled: '已停止',
    interrupted: '已中断',
    error: '出错',
  }
  if (record.status && fallback[record.status]) return fallback[record.status]
  return typeof describeStopReason === 'function' ? describeStopReason(record.stop_reason) : '—'
}

/** 把会话记录映射成共享历史列的 WebSocket 条目（含 AI 徽标与后台运行脉冲状态）。 */
export function mapStreamHistoryEntries(records: readonly StreamHistoryRecord[]): HistoryEntry[] {
  return records.map((record) => {
    const running = isStreamHistoryRunning(record)
    const isAi = Boolean(record.badge || record.source === 'ai')
    const badges: HistoryBadge[] | undefined = isAi
      ? [
          { label: record.badge || 'AI 测试', tone: 'info' },
          ...(record.total_rounds && record.total_rounds > 1
            ? [{ label: `${record.total_rounds} 轮`, tone: 'neutral' as const, title: `共 ${record.total_rounds} 轮测试` }]
            : []),
        ]
      : undefined
    const tone = running
      ? 'info'
      : record.status === 'closed' || record.status === 'completed'
        ? 'success'
        : record.status === 'error'
          ? 'danger'
          : record.status === 'cancelled' || record.status === 'interrupted'
            ? 'warning'
            : 'neutral'
    const label = record.title?.trim() ? record.title.trim() : `WS · ${record.url}`
    const metaPrefix =
      record.sub_case_count && record.sub_case_count > 0
        ? `${record.sub_case_count} 用例 · ${record.event_count} 条`
        : `${record.event_count} 条`
    return {
      id: record.id,
      label,
      status: historyStatusLabel(record, running),
      tone,
      meta: `${metaPrefix} · ${formatRelative(record.created_at)}`,
      badges,
      running,
      source: record.source,
      at: record.created_at,
    }
  })
}
