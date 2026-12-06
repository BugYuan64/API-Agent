/** WebSocket 历史列表、AI 子用例快照与只读回放组合式函数：负责历史回填、删除、单条子用例只读锁定及详情加载。 */

import { computed, ref, type ComputedRef, type Ref } from 'vue'
import { describeError } from '@/api/client'
import {
  deleteStream,
  getStreamSubCase,
  listStreams,
  listStreamSubCases,
  readStream,
  readStreamInputs,
} from '@/api/endpoints'
import type {
  CaseLinkBlock,
  StreamEvent,
  StreamSession,
  StreamSubCaseSummary,
  StreamSuiteStatus,
} from '@/api/types'
import type { HistoryEntry } from '@/components/HistoryList.vue'
import type { HeaderRow } from '@/composables/useHeaderRows'
import { removeTestChat } from '@/lib/chatHistory'
import {
  isStreamHistoryRunning,
  mapStreamHistoryEntries,
  shouldAutoCollapseEvent,
  type StreamHistoryRecord,
} from '@/lib/streamTimeline'
import type { StreamReadonlyReplayMeta } from '@/stores/streamWorkbench'
import { useToastStore } from '@/stores/toasts'
import type { useWorkbenchRunsStore } from '@/stores/workbenchRuns'

export interface StreamFormState {
  url: string
  subprotocols: string
  scheduled: string
}

export interface StreamReplayInputPayload {
  url: string
  request_headers: Record<string, unknown>
  subprotocols: string[]
  scheduled_messages: string[] | null
}

export interface StreamSubCaseMeta {
  round?: number
  label?: string
  status?: string
  tone?: string
}

/** 会话层向历史/回放组合式函数暴露的最小协作接口。 */
export interface StreamSessionBridge {
  connecting: Ref<boolean>
  session: Ref<StreamSession | null>
  events: Ref<StreamEvent[]>
  cursor: Ref<number>
  outgoing: Ref<string>
  activeSessionId: Ref<string | null>
  activeSuiteId: Ref<string | null>
  suiteStatus: Ref<StreamSuiteStatus | null>
  collapsedSequences: Ref<number[]>
  isUnmounted: () => boolean
  startPolling: (sessionId: string) => void
  stopPolling: () => void
  startSuiteObserver: (suiteId: string) => void
  stopSuiteObserver: () => void
}

export interface UseStreamHistoryReplayOptions {
  form: StreamFormState
  urlPrefix: Ref<string>
  headerRows: Ref<HeaderRow[]>
  workbenchRuns: ReturnType<typeof useWorkbenchRunsStore> | null
  syncToStore: () => void
  getSession: () => StreamSessionBridge
}

export interface UseStreamHistoryReplayReturn {
  history: Ref<StreamHistoryRecord[]>
  historyEntries: ComputedRef<HistoryEntry[]>
  activeHistoryId: Ref<string | null>
  restoringHistory: Ref<boolean>
  subCases: Ref<StreamSubCaseSummary[]>
  subCasesHistoryId: Ref<string | null>
  readonlyReplay: Ref<StreamReadonlyReplayMeta | null>
  isReadOnlyReplay: ComputedRef<boolean>
  bumpReplayGeneration: () => number
  exitReadonlyReplay: () => void
  applyReplayInputs: (inputs: StreamReplayInputPayload) => void
  loadHistory: () => Promise<void>
  loadSubCases: (sessionId: string) => Promise<void>
  replay: (record: StreamHistoryRecord, options?: { silent?: boolean }) => Promise<void>
  replayById: (id: string) => void
  openById: (id: string, options?: { silent?: boolean }) => Promise<void>
  scheduleDetachedPollIfNeeded: () => void
  clearDetachedPollTimer: () => void
  inspectSubCase: (historyId: string, caseId: string, meta?: StreamSubCaseMeta) => Promise<void>
  handleSelectCase: (block: CaseLinkBlock) => Promise<void>
  removeHistory: (record: StreamHistoryRecord) => Promise<void>
  removeHistoryById: (id: string) => void
  loadResponseDetails: (signal: AbortSignal) => Promise<{ request: unknown; response: unknown }>
}

/** 管理长连接历史回放、AI 分组子用例加载、只读回放锁定与原始详情读取。 */
export function useStreamHistoryReplay(
  options: UseStreamHistoryReplayOptions,
): UseStreamHistoryReplayReturn {
  const { form, urlPrefix, headerRows, workbenchRuns, syncToStore, getSession } = options

  const history = ref<StreamHistoryRecord[]>([])
  const activeHistoryId = ref<string | null>(null)
  const restoringHistory = ref(false)
  const subCases = ref<StreamSubCaseSummary[]>([])
  const subCasesHistoryId = ref<string | null>(null)
  const readonlyReplay = ref<StreamReadonlyReplayMeta | null>(null)

  let replayGeneration = 0
  let subCaseLoadGeneration = 0
  let historyLoadSeq = 0
  let replayAbort: AbortController | null = null
  let subCaseAbort: AbortController | null = null
  let detachedPollTimer: ReturnType<typeof setTimeout> | null = null
  const DETACHED_POLL_INTERVAL_MS = 2500

  function clearDetachedPollTimer(): void {
    if (detachedPollTimer !== null) {
      clearTimeout(detachedPollTimer)
      detachedPollTimer = null
    }
  }

  /** 当最近会话列表存在未处于当前轮询/套件观察中的后台运行会话时，低频刷新直到终态可见。 */
  function scheduleDetachedPollIfNeeded(): void {
    clearDetachedPollTimer()
    const bridge = getSession()
    if (bridge.isUnmounted()) return
    const hasDetachedRunning = history.value.some(
      (item) =>
        isStreamHistoryRunning(item) &&
        item.id !== bridge.activeSessionId.value &&
        item.id !== bridge.activeSuiteId.value,
    )
    if (!hasDetachedRunning) return
    detachedPollTimer = setTimeout(() => {
      detachedPollTimer = null
      if (getSession().isUnmounted()) return
      void loadHistory()
    }, DETACHED_POLL_INTERVAL_MS)
  }

  /** 当前是否处于单条 AI 子用例只读回放锁定态。 */
  const isReadOnlyReplay = computed(() => readonlyReplay.value !== null)

  /** 把会话记录映射成共享历史列的 WebSocket 条目（含 AI 徽标与后台运行脉冲状态）。 */
  const historyEntries = computed<HistoryEntry[]>(() => mapStreamHistoryEntries(history.value))

  /** 推进回放世代并中止在途的历史/子用例读取，防止过期响应落地。 */
  function bumpReplayGeneration(): number {
    replayGeneration += 1
    if (replayAbort) {
      replayAbort.abort()
      replayAbort = null
    }
    if (subCaseAbort) {
      subCaseAbort.abort()
      subCaseAbort = null
    }
    return replayGeneration
  }

  /** 退出只读回放锁定态并同步清理跨页回放句柄。 */
  function exitReadonlyReplay(): void {
    readonlyReplay.value = null
    workbenchRuns?.exitReadonlyReplay('websocket')
  }

  /** 回填保存的连接输入参数至表单。 */
  function applyReplayInputs(inputs: StreamReplayInputPayload): void {
    urlPrefix.value = ''
    form.url = inputs.url
    form.subprotocols = (inputs.subprotocols ?? []).join(', ')
    form.scheduled = inputs.scheduled_messages?.join('\n') ?? ''
    const rows = Object.entries(inputs.request_headers ?? {}).map(([name, value]) => ({
      name,
      value: String(value ?? ''),
    }))
    headerRows.value = rows.length ? rows : [{ name: '', value: '' }]
  }

  /** 读取最近长连接会话供回放；按请求序号丢弃过期响应，失败时保留现有列表避免误清空。 */
  async function loadHistory(): Promise<void> {
    const seq = ++historyLoadSeq
    const bridge = getSession()
    try {
      const page = await listStreams(20)
      if (bridge.isUnmounted() || seq !== historyLoadSeq) return
      history.value = page.items.filter((item) => item.kind === 'websocket')
      scheduleDetachedPollIfNeeded()
    } catch {
      // 历史加载失败不影响当前连接，保留已有列表。
    }
  }

  /** 读取分组 AI WebSocket 历史下的全部子用例摘要列表。 */
  async function loadSubCases(sessionId: string): Promise<void> {
    if (typeof listStreamSubCases !== 'function') return
    const generation = ++subCaseLoadGeneration
    const bridge = getSession()
    subCaseAbort?.abort()
    const controller = typeof AbortController === 'function' ? new AbortController() : null
    subCaseAbort = controller
    try {
      const response = await listStreamSubCases(sessionId, controller?.signal)
      if (bridge.isUnmounted() || controller?.signal.aborted || generation !== subCaseLoadGeneration) return
      if (
        activeHistoryId.value === sessionId ||
        bridge.activeSuiteId.value === sessionId ||
        readonlyReplay.value?.historyId === sessionId
      ) {
        subCases.value = response.items ?? []
        subCasesHistoryId.value = sessionId
        syncToStore()
      }
    } catch {
      // 子用例列表查询失败时不清空已有时间线或状态。
    } finally {
      if (subCaseAbort === controller) {
        subCaseAbort = null
      }
    }
  }

  /** 回放指定历史的事件并更新会话摘要；AI 分组记录自动加载子用例并按运行状态续接套件观察流。 */
  async function replay(
    record: StreamHistoryRecord,
    replayOptions: { silent?: boolean } = {},
  ): Promise<void> {
    const bridge = getSession()
    if (bridge.connecting.value) return
    bridge.stopPolling()
    bridge.stopSuiteObserver()
    exitReadonlyReplay()
    const generation = bumpReplayGeneration()
    const controller = typeof AbortController === 'function' ? new AbortController() : null
    replayAbort = controller
    activeHistoryId.value = record.id
    bridge.activeSessionId.value = null
    bridge.activeSuiteId.value = null
    bridge.suiteStatus.value = null
    subCases.value = []
    subCasesHistoryId.value = null
    bridge.events.value = []
    bridge.collapsedSequences.value = []
    bridge.cursor.value = 0
    restoringHistory.value = true
    workbenchRuns?.setActiveHistory('websocket', record.id)
    const isAiRecord = record.source === 'ai' || (record.sub_case_count ?? 0) > 0
    try {
      const inputs = await readStreamInputs(record.id, controller?.signal)
      if (generation !== replayGeneration || controller?.signal.aborted || bridge.isUnmounted()) return
      applyReplayInputs(inputs)
      let hasMore = true
      let guard = 0
      while (hasMore && guard < 40) {
        const page = await readStream(record.id, bridge.cursor.value, 0, controller?.signal)
        if (generation !== replayGeneration || controller?.signal.aborted || bridge.isUnmounted()) return
        bridge.session.value = page.session
        if (page.events.length) {
          bridge.events.value.push(...page.events)
          const verboseSeqs = page.events.filter(shouldAutoCollapseEvent).map((item) => item.sequence)
          if (verboseSeqs.length) {
            bridge.collapsedSequences.value = Array.from(
              new Set([...bridge.collapsedSequences.value, ...verboseSeqs]),
            )
          }
          bridge.cursor.value = page.next_cursor
        }
        hasMore = page.has_more
        guard += 1
        if (!page.events.length) break
      }
      const isAiSuite =
        isAiRecord || bridge.session.value?.source === 'ai' || (bridge.session.value?.sub_case_count ?? 0) > 0
      if (isAiSuite) {
        await loadSubCases(record.id)
        if (generation !== replayGeneration || controller?.signal.aborted || bridge.isUnmounted()) return
        if (bridge.session.value && !bridge.session.value.finished) {
          bridge.startSuiteObserver(record.id)
        }
        syncToStore()
        scheduleDetachedPollIfNeeded()
        if (!replayOptions.silent) {
          useToastStore().push('info', '已加载 AI 测试记录', '点击下方子用例或助手中的用例链接可进入只读回放。')
        }
        return
      }
      if (bridge.session.value && !bridge.session.value.finished) {
        bridge.activeSessionId.value = record.id
        workbenchRuns?.setActiveRun('websocket', record.id)
        bridge.startPolling(record.id)
      }
      syncToStore()
      scheduleDetachedPollIfNeeded()
      if (!replayOptions.silent) {
        useToastStore().push(
          'info',
          '已回填历史连接',
          inputs.scheduled_messages === null
            ? '这条旧记录未保存自动发送的消息，可手动补填后重新连接。'
            : '请确认参数后重新连接，已脱敏的凭据需重新填写。',
        )
      }
    } catch (error) {
      if (generation === replayGeneration && !controller?.signal.aborted && !bridge.isUnmounted()) {
        useToastStore().push('danger', '回放失败', describeError(error))
      }
    } finally {
      if (replayAbort === controller) replayAbort = null
      if (generation === replayGeneration) restoringHistory.value = false
    }
  }

  /** 共享历史列只回传 id。 */
  function replayById(id: string): void {
    const target = history.value.find((item) => item.id === id)
    if (target) void replay(target)
  }

  /** 按 ID 打开任意长连接会话（支持从「执行结果」跳转打开超过最近 20 条的历史记录）。 */
  async function openById(id: string, replayOptions: { silent?: boolean } = {}): Promise<void> {
    const target = history.value.find((item) => item.id === id)
    const fallback: StreamHistoryRecord = target ?? {
      id,
      kind: 'websocket',
      url: '',
      request_headers: {},
      status: 'closed',
      stop_reason: null,
      error_kind: null,
      error_message: null,
      http_status: null,
      content_type: null,
      subprotocol: null,
      close_code: null,
      close_reason: null,
      event_count: 0,
      byte_count: 0,
      sent_count: 0,
      truncated_count: 0,
      settings: {},
      opened_at: null,
      closed_at: null,
      created_at: '',
    }
    await replay(fallback, replayOptions)
  }

  /** 读取单条 WebSocket AI 子用例完整快照，回填表单与事件时间线并进入只读回放锁定态。 */
  async function inspectSubCase(
    historyId: string,
    caseId: string,
    meta?: StreamSubCaseMeta,
  ): Promise<void> {
    if (typeof getStreamSubCase !== 'function') return
    const bridge = getSession()
    bridge.stopPolling()
    const generation = bumpReplayGeneration()
    const controller = typeof AbortController === 'function' ? new AbortController() : null
    replayAbort = controller
    restoringHistory.value = true
    try {
      const detail = await getStreamSubCase(historyId, caseId, controller?.signal)
      if (generation !== replayGeneration || controller?.signal.aborted || bridge.isUnmounted()) return
      applyReplayInputs(detail.inputs)
      bridge.outgoing.value = ''
      bridge.session.value = detail.session
      bridge.events.value = detail.events.slice()
      bridge.cursor.value = detail.events.length ? detail.events[detail.events.length - 1].sequence : 0
      bridge.collapsedSequences.value = detail.events
        .filter(shouldAutoCollapseEvent)
        .map((item) => item.sequence)
      activeHistoryId.value = historyId
      bridge.activeSessionId.value = null
      const replayMeta: StreamReadonlyReplayMeta = {
        historyId,
        caseId: detail.case_id || caseId,
        round: detail.round_index ?? meta?.round ?? 1,
        caseIndex: detail.case_index,
        label: detail.label || meta?.label || caseId,
        status: detail.session.status || meta?.status || 'closed',
        tone: meta?.tone,
        notes: detail.notes ?? [],
      }
      readonlyReplay.value = replayMeta
      workbenchRuns?.setActiveHistory('websocket', historyId)
      workbenchRuns?.enterReadonlyReplay('websocket', {
        historyId: replayMeta.historyId,
        caseId: replayMeta.caseId,
        round: replayMeta.round,
        label: replayMeta.label,
      })
      syncToStore()
      if (subCasesHistoryId.value !== historyId) {
        void loadSubCases(historyId)
      }
    } catch (error) {
      if (generation === replayGeneration && !controller?.signal.aborted && !bridge.isUnmounted()) {
        useToastStore().push('danger', '加载子用例失败', describeError(error))
      }
    } finally {
      if (replayAbort === controller) replayAbort = null
      if (generation === replayGeneration) {
        restoringHistory.value = false
      }
    }
  }

  /** 响应 AI 助手中可点击子用例超链接：加载子用例快照并锁定全部请求输入。 */
  async function handleSelectCase(block: CaseLinkBlock): Promise<void> {
    if (!block || !block.history_id || !block.case_id) return
    await inspectSubCase(block.history_id, block.case_id, {
      round: block.round,
      label: block.label,
      status: block.status,
      tone: block.tone,
    })
  }

  /** 删除一条会话记录；若删的是当前选中项或运行项，同时停轮询/观察流并复位展示。 */
  async function removeHistory(record: StreamHistoryRecord): Promise<void> {
    const bridge = getSession()
    try {
      await deleteStream(record.id)
      history.value = history.value.filter((item) => item.id !== record.id)
      removeTestChat('websocket', record.id)
      if (
        activeHistoryId.value === record.id ||
        bridge.session.value?.id === record.id ||
        bridge.activeSuiteId.value === record.id ||
        readonlyReplay.value?.historyId === record.id
      ) {
        bridge.stopPolling()
        bridge.stopSuiteObserver()
        exitReadonlyReplay()
        activeHistoryId.value = null
        bridge.activeSessionId.value = null
        bridge.activeSuiteId.value = null
        bridge.suiteStatus.value = null
        subCases.value = []
        subCasesHistoryId.value = null
        bridge.session.value = null
        bridge.events.value = []
        bridge.collapsedSequences.value = []
        bridge.cursor.value = 0
        workbenchRuns?.setActiveHistory('websocket', null)
        if (workbenchRuns?.activeRunId.websocket === record.id) {
          workbenchRuns.setActiveRun('websocket', null)
        }
        syncToStore()
      }
      useToastStore().push('success', '会话记录已删除')
    } catch (error) {
      useToastStore().push('danger', '删除失败', describeError(error))
    }
  }

  /** 按共享历史列表提供的 ID 发起删除；记录未加载时忽略。 */
  function removeHistoryById(id: string): void {
    const target = history.value.find((item) => item.id === id)
    if (target) void removeHistory(target)
  }

  /** 读取当前会话或只读回放子用例的完整请求与响应详情，独立于时间线方向筛选。 */
  async function loadResponseDetails(signal: AbortSignal): Promise<{ request: unknown; response: unknown }> {
    if (readonlyReplay.value && typeof getStreamSubCase === 'function') {
      const detail = await getStreamSubCase(readonlyReplay.value.historyId, readonlyReplay.value.caseId, signal)
      return {
        request: detail.inputs,
        response: { session: detail.session, events: detail.events },
      }
    }
    const id = getSession().session.value?.id
    if (!id) throw new Error('当前没有连接记录。')
    const inputs = await readStreamInputs(id, signal)
    const recordedEvents: StreamEvent[] = []
    let page = await readStream(id, 0, 0, signal)
    recordedEvents.push(...page.events)
    while (page.has_more) {
      if (!page.events.length) throw new Error('连接详情的事件分页未能读完。')
      page = await readStream(id, page.next_cursor, 0, signal)
      recordedEvents.push(...page.events)
    }
    return {
      request: inputs,
      response: { session: page.session, events: recordedEvents },
    }
  }

  return {
    history,
    historyEntries,
    activeHistoryId,
    restoringHistory,
    subCases,
    subCasesHistoryId,
    readonlyReplay,
    isReadOnlyReplay,
    bumpReplayGeneration,
    exitReadonlyReplay,
    applyReplayInputs,
    loadHistory,
    loadSubCases,
    replay,
    replayById,
    openById,
    scheduleDetachedPollIfNeeded,
    clearDetachedPollTimer,
    inspectSubCase,
    handleSelectCase,
    removeHistory,
    removeHistoryById,
    loadResponseDetails,
  }
}
