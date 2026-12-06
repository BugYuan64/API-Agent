/** WebSocket 实时会话、长轮询与 AI 套件观察流组合式函数：管理连接启停、消息发送、时间线折叠、跨页续接与重置。 */

import { computed, ref, type ComputedRef, type Ref, type WritableComputedRef } from 'vue'
import { describeError } from '@/api/client'
import {
  cancelStreamSuite,
  followStreamSuite,
  getActiveStreams,
  readStream,
  readStreamInputs,
  sendStreamMessage,
  startStream,
  stopStream,
} from '@/api/endpoints'
import type {
  ActiveStreamItem,
  AssistantRunBoundPayload,
  StreamEvent,
  StreamSession,
  StreamSuiteLiveFrame,
  StreamSuiteStatus,
} from '@/api/types'
import type { HeaderRow } from '@/composables/useHeaderRows'
import { usePolling } from '@/composables/usePolling'
import type {
  StreamFormState,
  StreamSessionBridge,
  UseStreamHistoryReplayReturn,
} from '@/composables/useStreamHistoryReplay'
import { describeStopReason } from '@/lib/format'
import type { WebSocketSoloPrefill } from '@/lib/soloTestHandoff'
import {
  ACTIVE_STREAM_STATUSES,
  formatTimelineExport,
  isEventExpandable,
  shouldAutoCollapseEvent,
  streamStatusLabel,
  streamStatusTone,
  type StreamFilter,
  type StreamStatusTone,
} from '@/lib/streamTimeline'
import { webSocketSettings } from '@/lib/testSettings'
import { useToastStore } from '@/stores/toasts'
import type { useWorkbenchRunsStore } from '@/stores/workbenchRuns'

export interface UseStreamSessionOptions {
  form: StreamFormState
  urlPrefix: Ref<string>
  effectiveUrl: Ref<string>
  headerRows: Ref<HeaderRow[]>
  activeHeaders: ComputedRef<Record<string, string>>
  subprotocolList: ComputedRef<string[]>
  scheduledMessages: ComputedRef<string[]>
  workbenchRuns: ReturnType<typeof useWorkbenchRunsStore> | null
  historyReplay: UseStreamHistoryReplayReturn
  syncToStore: () => void
}

export interface UseStreamSessionReturn extends StreamSessionBridge {
  stopping: Ref<boolean>
  cancellingSuite: Ref<boolean>
  sendingMessage: Ref<boolean>
  filter: Ref<StreamFilter>
  autoScroll: Ref<boolean>
  draftVersion: Ref<number>
  isSuiteRunning: ComputedRef<boolean>
  isLive: ComputedRef<boolean>
  canRetest: ComputedRef<boolean>
  messageDraft: WritableComputedRef<string>
  filteredEvents: ComputedRef<StreamEvent[]>
  collapsedSet: ComputedRef<Set<number>>
  allFilteredCollapsed: ComputedRef<boolean>
  timelineExportText: () => string
  statusTone: ComputedRef<StreamStatusTone>
  statusLabel: ComputedRef<string>
  showSuitePanel: ComputedRef<boolean>
  suiteSummaryText: ComputedRef<string | null>
  isEventCollapsed: (sequence: number) => boolean
  toggleEvent: (sequence: number) => void
  toggleAllEvents: () => void
  cancelActiveSuite: () => Promise<void>
  start: () => Promise<void>
  stop: () => Promise<void>
  sendMessage: () => Promise<void>
  clearTimeline: () => void
  handleRunBound: (payload: AssistantRunBoundPayload) => void
  handleRunCompleted: (payload: { scope: string; historyId: string | null }) => Promise<void>
  retest: () => void
  newTest: () => void
  applySoloPrefill: (prefill: WebSocketSoloPrefill) => void
  reconnectActiveStreams: () => Promise<void>
  markUnmounted: () => void
  bumpWorkspaceGeneration: () => number
}

/** 管理 WebSocket 手动连接、AI 多轮套件进度流、事件时间线交互与跨页无感重连。 */
export function useStreamSession(options: UseStreamSessionOptions): UseStreamSessionReturn {
  const {
    form,
    urlPrefix,
    effectiveUrl,
    headerRows,
    activeHeaders,
    subprotocolList,
    scheduledMessages,
    workbenchRuns,
    historyReplay,
    syncToStore,
  } = options

  const session = ref<StreamSession | null>(null)
  const events = ref<StreamEvent[]>([])
  const cursor = ref(0)
  const connecting = ref(false)
  const stopping = ref(false)
  const cancellingSuite = ref(false)
  const outgoing = ref('')
  const sendingMessage = ref(false)
  const activeSessionId = ref<string | null>(null)
  const activeSuiteId = ref<string | null>(null)
  const suiteStatus = ref<StreamSuiteStatus | null>(null)
  const filter = ref<StreamFilter>('all')
  const autoScroll = ref(true)
  const collapsedSequences = ref<number[]>([])
  const draftVersion = ref(0)

  // 可取消的长轮询与 AI 套件观察流控制器：卸载页面仅停本地读取，绝不终止后台会话/套件。
  let pollingSessionId: string | null = null
  let suiteObserverAbort: AbortController | null = null
  let workspaceGeneration = 0
  let unmounted = false

  /** 当前是否正在跟踪一个后台运行的 WebSocket AI 多轮测试套件。 */
  const isSuiteRunning = computed(() => Boolean(activeSuiteId.value))

  /** 按会话是否存在、未结束且非只读回放/AI 套件判断仍可实时双向收发的手动会话；不以事件数量推断连接状态。 */
  const isLive = computed(
    () =>
      !historyReplay.isReadOnlyReplay.value &&
      !isSuiteRunning.value &&
      !!session.value &&
      !session.value.finished &&
      session.value.source !== 'ai',
  )

  /** 是否应展示「再次测试」入口（只读回放态，或查看已结束历史记录时）。 */
  const canRetest = computed(
    () =>
      historyReplay.isReadOnlyReplay.value ||
      Boolean(historyReplay.activeHistoryId.value && !isLive.value && !isSuiteRunning.value),
  )

  /** 统一消息输入绑定：未连接时编辑连接后自动发送内容，已连接时直接作为实时发送消息实现双向互通。 */
  const messageDraft = computed({
    get: () => (isLive.value ? outgoing.value : form.scheduled),
    set: (value: string) => {
      if (historyReplay.isReadOnlyReplay.value) return
      if (isLive.value) {
        outgoing.value = value
      } else {
        form.scheduled = value
      }
    },
  })

  /** 按收发方向过滤当前事件用于展示；全部模式返回完整列表，不移动服务端游标。 */
  const filteredEvents = computed(() =>
    filter.value === 'all' ? events.value : events.value.filter((item) => item.direction === filter.value),
  )

  /** O(1) 折叠序号集合查询。 */
  const collapsedSet = computed(() => new Set(collapsedSequences.value))

  /** 判断指定序号的事件条目是否处于折叠态。 */
  function isEventCollapsed(sequence: number): boolean {
    return collapsedSet.value.has(sequence)
  }

  /** 切换单条收/发事件的展开与折叠状态。 */
  function toggleEvent(sequence: number): void {
    if (isEventCollapsed(sequence)) {
      collapsedSequences.value = collapsedSequences.value.filter((item) => item !== sequence)
    } else {
      collapsedSequences.value = [...collapsedSequences.value, sequence]
    }
    syncToStore()
  }

  /** 当前筛选结果中可展开的条目是否全部处于折叠态，用于切换“全部折叠/全部展开”按钮。 */
  const expandableFilteredEvents = computed(() =>
    filteredEvents.value.filter((item) => isEventExpandable(item)),
  )

  const allFilteredCollapsed = computed(
    () =>
      expandableFilteredEvents.value.length > 0 &&
      expandableFilteredEvents.value.every((item) => isEventCollapsed(item.sequence)),
  )

  /** 仅在点击「导出时间线」时按需拼接导出文本，避免高频事件帧期间重复 O(N) 字符串拼接。 */
  function timelineExportText(): string {
    return formatTimelineExport(events.value)
  }

  /** 批量折叠或展开当前筛选结果中的所有可展开收发条目。 */
  function toggleAllEvents(): void {
    const visible = expandableFilteredEvents.value.map((item) => item.sequence)
    if (!visible.length) return
    if (allFilteredCollapsed.value) {
      const visibleSet = new Set(visible)
      collapsedSequences.value = collapsedSequences.value.filter((seq) => !visibleSet.has(seq))
    } else {
      collapsedSequences.value = Array.from(new Set([...collapsedSequences.value, ...visible]))
    }
    syncToStore()
  }

  /** 对新到达的长报文自动归入初始折叠集合，保持时间线紧凑清晰。 */
  function autoCollapseVerboseEvents(incoming: readonly StreamEvent[]): void {
    const toCollapse = incoming.filter(shouldAutoCollapseEvent).map((item) => item.sequence)
    if (toCollapse.length > 0) {
      collapsedSequences.value = Array.from(new Set([...collapsedSequences.value, ...toCollapse]))
    }
  }

  /** 根据当前会话及 finished 生成展示色调。 */
  const statusTone = computed(() => streamStatusTone(session.value, isSuiteRunning.value))

  /** 将当前会话状态转换为中文标签。 */
  const statusLabel = computed(() =>
    streamStatusLabel(session.value, suiteStatus.value, isSuiteRunning.value),
  )

  /** 当前视图是否展示分组 AI 套件面板（运行中的套件、或已加载子用例/AI 来源历史）。 */
  const showSuitePanel = computed(() =>
    Boolean(
      suiteStatus.value ||
        historyReplay.subCases.value.length > 0 ||
        session.value?.source === 'ai' ||
        (session.value?.sub_case_count ?? 0) > 0,
    ),
  )

  /** 当前 AI 套件的汇总文本（优先实时快照，其次持久化会话摘要）。 */
  const suiteSummaryText = computed(
    () => suiteStatus.value?.summary || session.value?.summary || null,
  )

  /** 基于 usePolling 封装单飞长轮询：仅负责前端观测，卸载或切换时不结束服务端会话。 */
  const streamPolling = usePolling({
    fetch: (signal) => {
      const targetId = pollingSessionId
      if (!targetId) {
        return Promise.reject(new DOMException('No active stream session', 'AbortError'))
      }
      return readStream(targetId, cursor.value, 1200, signal)
    },
    onResult: (page) => {
      const targetId = pollingSessionId
      if (!targetId || !session.value || session.value.id !== targetId) return
      const prevStatus = session.value.status
      const prevEventCount = session.value.event_count
      session.value = page.session
      if (page.events.length) {
        events.value.push(...page.events)
        autoCollapseVerboseEvents(page.events)
        cursor.value = page.next_cursor
      }
      if (page.finished) {
        if (activeSessionId.value === targetId) activeSessionId.value = null
        if (workbenchRuns?.activeRunId.websocket === targetId) {
          workbenchRuns.setActiveRun('websocket', null)
        }
        syncToStore()
        void historyReplay.loadHistory()
      } else if (
        page.events.length > 0 ||
        prevStatus !== page.session.status ||
        prevEventCount !== page.session.event_count
      ) {
        syncToStore()
      }
    },
    onError: (error) => {
      stopPolling()
      useToastStore().push('warning', '读取会话失败', describeError(error))
    },
    isTerminal: (page) =>
      Boolean(page.finished || !session.value || session.value.id !== pollingSessionId || session.value.finished),
    intervalMs: 60,
    stopOnUnmount: false,
  })

  /** 轮询循环：用 wait_ms 长轮询，服务端有事件就立刻返回。 */
  function startPolling(sessionId: string): void {
    if (!session.value || session.value.id !== sessionId || session.value.finished) return
    pollingSessionId = sessionId
    streamPolling.start()
  }

  /** 中止当前读取并清理下次调度；只停止浏览器观测，不结束后端会话。 */
  function stopPolling(): void {
    pollingSessionId = null
    streamPolling.stop()
  }

  /** 仅中止本地 AI 套件 NDJSON 观察流，绝不取消后台运行中的多轮测试套件。 */
  function stopSuiteObserver(): void {
    if (suiteObserverAbort) {
      suiteObserverAbort.abort()
      suiteObserverAbort = null
    }
  }

  /** 订阅后台多轮 WebSocket AI 测试套件进度流；断线与切页仅中止本地读取，不取消后台套件。 */
  function startSuiteObserver(suiteId: string): void {
    if (typeof followStreamSuite !== 'function') return
    stopSuiteObserver()
    const controller = new AbortController()
    suiteObserverAbort = controller
    activeSuiteId.value = suiteId
    workbenchRuns?.setActiveRun('websocket', suiteId)
    syncToStore()

    const applyFrame = (frame: StreamSuiteLiveFrame) => {
      if (controller.signal.aborted || unmounted) return
      if (frame.type === 'heartbeat') return
      if (frame.type === 'progress') {
        const existingLinks = suiteStatus.value?.case_links
        suiteStatus.value = {
          ...frame,
          ...(existingLinks ? { case_links: existingLinks } : {}),
        }
        if (!historyReplay.isReadOnlyReplay.value && historyReplay.activeHistoryId.value === suiteId) {
          session.value = {
            ...(session.value ?? {
              id: suiteId,
              kind: 'websocket',
              url: frame.url,
              status: 'running',
              finished: false,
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
              opened_at: null,
              closed_at: null,
            }),
            id: suiteId,
            url: frame.url,
            status: frame.status as StreamSession['status'],
            finished: !ACTIVE_STREAM_STATUSES.has(frame.status) && frame.stage === 'finished',
            source: frame.source || 'ai',
            title: frame.title,
            badge: frame.badge,
            total_rounds: frame.total_rounds,
            cooldown_ms: frame.cooldown_ms,
            summary: frame.summary,
            sub_case_count: frame.completed_cases,
            error_kind: frame.error_kind,
            error_message: frame.error_message,
          }
        }
        syncToStore()
        return
      }
      if (frame.type === 'cooling_down') {
        if (suiteStatus.value) {
          suiteStatus.value = {
            ...suiteStatus.value,
            stage: 'cooling_down',
            current_round: frame.current_round,
            total_rounds: frame.total_rounds,
            cooldown_ms: frame.cooldown_ms,
            cooldown_remaining_ms: frame.cooldown_remaining_ms,
          }
        }
        syncToStore()
        return
      }
      if (frame.type === 'case_done') {
        if (suiteStatus.value) {
          const existing = suiteStatus.value.case_links ?? []
          const filtered = existing.filter((item) => item.case_id !== frame.case_link.case_id)
          suiteStatus.value = {
            ...suiteStatus.value,
            case_links: [...filtered, frame.case_link],
          }
        }
        void historyReplay.loadSubCases(suiteId)
        syncToStore()
        return
      }
      if (frame.type === 'done') {
        suiteStatus.value = { ...frame }
        if (activeSuiteId.value === suiteId) activeSuiteId.value = null
        if (workbenchRuns?.activeRunId.websocket === suiteId) {
          workbenchRuns.setActiveRun('websocket', null)
        }
        syncToStore()
        void historyReplay.loadHistory()
        void historyReplay.loadSubCases(suiteId)
        if (!historyReplay.isReadOnlyReplay.value && historyReplay.activeHistoryId.value === suiteId) {
          void readStream(suiteId, 0, 0)
            .then((page) => {
              if (!unmounted && historyReplay.activeHistoryId.value === suiteId && !historyReplay.isReadOnlyReplay.value) {
                session.value = page.session
                syncToStore()
              }
            })
            .catch(() => {})
        }
      }
    }

    void followStreamSuite(suiteId, controller.signal, applyFrame)
      .catch((error) => {
        if (controller.signal.aborted || unmounted) return
        if (activeSuiteId.value === suiteId) activeSuiteId.value = null
        if (workbenchRuns?.activeRunId.websocket === suiteId) {
          workbenchRuns.setActiveRun('websocket', null)
        }
        syncToStore()
        useToastStore().push('warning', 'AI 套件进度连接中断', describeError(error))
        void historyReplay.loadHistory()
      })
      .finally(() => {
        if (suiteObserverAbort === controller) {
          suiteObserverAbort = null
        }
      })
  }

  /** 显式取消正在后台运行的 WebSocket AI 多轮测试套件。 */
  async function cancelActiveSuite(): Promise<void> {
    const suiteId = activeSuiteId.value
    if (!suiteId || cancellingSuite.value || typeof cancelStreamSuite !== 'function') return
    const generation = workspaceGeneration
    cancellingSuite.value = true
    try {
      const cancelled = await cancelStreamSuite(suiteId)
      if (generation === workspaceGeneration) {
        stopSuiteObserver()
        suiteStatus.value = cancelled
        activeSuiteId.value = null
        if (workbenchRuns?.activeRunId.websocket === suiteId) {
          workbenchRuns.setActiveRun('websocket', null)
        }
        syncToStore()
      }
      await historyReplay.loadHistory()
      await historyReplay.loadSubCases(suiteId)
      if (generation === workspaceGeneration) {
        useToastStore().push('info', '已停止 AI 测试套件', cancelled.summary ?? undefined)
      }
    } catch (error) {
      if (generation === workspaceGeneration) {
        useToastStore().push('danger', '停止 AI 套件失败', describeError(error))
      }
    } finally {
      if (generation === workspaceGeneration) {
        cancellingSuite.value = false
      }
    }
  }

  /** 重置事件游标并用当前全局设置启动新会话，成功后开始长轮询并刷新历史。 */
  async function start(): Promise<void> {
    if (historyReplay.isReadOnlyReplay.value || connecting.value || historyReplay.restoringHistory.value || isLive.value) {
      return
    }
    const url = effectiveUrl.value
    if (!url) {
      useToastStore().push('warning', urlPrefix.value ? '请填写有效的 URL 后缀' : '请先填写长连接地址')
      return
    }
    stopPolling()
    stopSuiteObserver()
    historyReplay.bumpReplayGeneration()
    connecting.value = true
    activeSuiteId.value = null
    suiteStatus.value = null
    historyReplay.subCases.value = []
    historyReplay.subCasesHistoryId.value = null
    events.value = []
    collapsedSequences.value = []
    cursor.value = 0
    const generation = workspaceGeneration
    try {
      const created = await startStream({
        kind: 'websocket',
        url,
        headers: activeHeaders.value,
        subprotocols: subprotocolList.value,
        max_events: webSocketSettings.maxEvents,
        max_duration_ms: webSocketSettings.maxDurationMs,
        connect_timeout_ms: webSocketSettings.connectTimeoutMs,
        ping_interval_ms: webSocketSettings.pingIntervalMs,
        send: scheduledMessages.value,
        send_interval_ms: webSocketSettings.sendIntervalMs,
        project_id: null,
      })
      if (unmounted) {
        // 切页卸载期间连接请求刚好返回：保存后台会话句柄，保障切回或查看历史时可见且可续接。
        if (!created.finished) {
          workbenchRuns?.setActiveRun('websocket', created.id)
          workbenchRuns?.setActiveHistory('websocket', created.id)
        }
        return
      }
      if (generation === workspaceGeneration) {
        session.value = created
        historyReplay.activeHistoryId.value = created.id
        activeSessionId.value = created.finished ? null : created.id
        workbenchRuns?.setActiveHistory('websocket', created.id)
        workbenchRuns?.setActiveRun('websocket', created.finished ? null : created.id)
        syncToStore()
        if (!created.finished) {
          startPolling(created.id)
        }
      }
      await historyReplay.loadHistory()
    } catch (error) {
      if (generation === workspaceGeneration) useToastStore().push('danger', '长连接未启动', describeError(error))
    } finally {
      if (generation === workspaceGeneration) connecting.value = false
    }
  }

  /** 请求服务端结束当前会话，成功后停轮询、刷新历史并展示结束原因；失败提示并始终解除 stopping。 */
  async function stop(): Promise<void> {
    if (!session.value) return
    const id = session.value.id
    const generation = workspaceGeneration
    stopping.value = true
    try {
      const stopped = await stopStream(id)
      if (generation === workspaceGeneration && session.value?.id === id) {
        session.value = stopped
        stopPolling()
        if (activeSessionId.value === id) activeSessionId.value = null
        if (workbenchRuns?.activeRunId.websocket === id) {
          workbenchRuns.setActiveRun('websocket', null)
        }
        syncToStore()
      }
      await historyReplay.loadHistory()
      if (generation !== workspaceGeneration) return
      useToastStore().push('info', '已停止会话', `结束原因：${describeStopReason(stopped.stop_reason)}`)
    } catch (error) {
      if (generation === workspaceGeneration) useToastStore().push('danger', '停止失败', describeError(error))
    } finally {
      if (generation === workspaceGeneration) stopping.value = false
    }
  }

  /** 将非空输入作为消息发送到当前会话并更新摘要；成功后清空输入，失败保留输入并提示，始终解除发送态。 */
  async function sendMessage(): Promise<void> {
    if (historyReplay.isReadOnlyReplay.value || !session.value || !outgoing.value.trim()) return
    const id = session.value.id
    const generation = workspaceGeneration
    sendingMessage.value = true
    try {
      const updated = await sendStreamMessage(id, outgoing.value)
      if (generation === workspaceGeneration && session.value?.id === id) {
        session.value = updated
        outgoing.value = ''
        syncToStore()
      }
    } catch (error) {
      if (generation === workspaceGeneration) useToastStore().push('danger', '发送失败', describeError(error))
    } finally {
      if (generation === workspaceGeneration) sendingMessage.value = false
    }
  }

  /** 清空当前本地展示事件，保留活跃游标以便继续接收后续帧。 */
  function clearTimeline(): void {
    historyReplay.bumpReplayGeneration()
    historyReplay.restoringHistory.value = false
    events.value = []
    collapsedSequences.value = []
    if (session.value?.finished) session.value = null
    syncToStore()
  }

  /** 响应 AI 助手创建/分叉新 WebSocket 测试历史：刷新历史、绑定选中项、解除过期只读锁并订阅套件进度流。 */
  function handleRunBound(payload: AssistantRunBoundPayload): void {
    const historyId = payload.history_id || (payload as unknown as { historyId?: string }).historyId
    if (!historyId) return
    stopPolling()
    stopSuiteObserver()
    historyReplay.exitReadonlyReplay()
    activeSessionId.value = null
    historyReplay.activeHistoryId.value = historyId
    activeSuiteId.value = historyId
    historyReplay.subCases.value = []
    historyReplay.subCasesHistoryId.value = historyId
    events.value = []
    collapsedSequences.value = []
    cursor.value = 0
    suiteStatus.value = {
      id: historyId,
      status: 'running',
      stage: 'executing',
      source: 'ai',
      title: payload.title ?? null,
      badge: payload.badge ?? 'AI 测试',
      url: effectiveUrl.value || form.url,
      current_round: 1,
      total_rounds: 1,
      completed_cases: 0,
      total_cases: 0,
      cooldown_ms: webSocketSettings.cooldownMs,
      cooldown_remaining_ms: null,
      summary: null,
      error_kind: null,
      error_message: null,
    }
    workbenchRuns?.setActiveHistory('websocket', historyId)
    workbenchRuns?.setActiveRun('websocket', historyId)
    syncToStore()
    void historyReplay.loadHistory()
    startSuiteObserver(historyId)
  }

  /** 响应 AI 助手执行完成事件：刷新历史列表并在当前选中该套件时重载子用例摘要。 */
  async function handleRunCompleted(payload: { scope: string; historyId: string | null }): Promise<void> {
    const targetId = payload.historyId ?? historyReplay.activeHistoryId.value
    await historyReplay.loadHistory()
    if (
      targetId &&
      (historyReplay.activeHistoryId.value === targetId || historyReplay.subCasesHistoryId.value === targetId)
    ) {
      await historyReplay.loadSubCases(targetId)
      if (!historyReplay.isReadOnlyReplay.value && historyReplay.activeHistoryId.value === targetId) {
        try {
          const page = await readStream(targetId, 0, 0)
          if (!unmounted && historyReplay.activeHistoryId.value === targetId && !historyReplay.isReadOnlyReplay.value) {
            session.value = page.session
            syncToStore()
          }
        } catch {
          // 忽略已完成套件的补充刷新异常。
        }
      }
    }
  }

  /** 再次测试：解除只读回放锁、清空历史绑定与会话展示、开启全新空白 AI 对话，保留已解锁的表单参数供继续编辑连接。 */
  function retest(): void {
    const hadActive = Boolean(activeSessionId.value || activeSuiteId.value || (session.value && !session.value.finished))
    workspaceGeneration += 1
    historyReplay.bumpReplayGeneration()
    stopPolling()
    stopSuiteObserver()
    historyReplay.exitReadonlyReplay()
    historyReplay.activeHistoryId.value = null
    activeSessionId.value = null
    activeSuiteId.value = null
    suiteStatus.value = null
    historyReplay.subCases.value = []
    historyReplay.subCasesHistoryId.value = null
    session.value = null
    events.value = []
    collapsedSequences.value = []
    cursor.value = 0
    connecting.value = false
    historyReplay.restoringHistory.value = false
    stopping.value = false
    cancellingSuite.value = false
    sendingMessage.value = false
    outgoing.value = ''
    draftVersion.value += 1
    workbenchRuns?.setActiveHistory('websocket', null)
    syncToStore()
    if (hadActive) void historyReplay.loadHistory()
    else historyReplay.scheduleDetachedPollIfNeeded()
  }

  /** 新建测试：清空编辑器与当前展示并解除旧时间线关联（历史记录及后台活跃会话保持继续运行）。 */
  function newTest(): void {
    const hadActive = Boolean(activeSessionId.value || activeSuiteId.value || (session.value && !session.value.finished))
    workspaceGeneration += 1
    stopPolling()
    stopSuiteObserver()
    historyReplay.exitReadonlyReplay()
    clearTimeline()
    historyReplay.activeHistoryId.value = null
    activeSessionId.value = null
    activeSuiteId.value = null
    suiteStatus.value = null
    historyReplay.subCases.value = []
    historyReplay.subCasesHistoryId.value = null
    draftVersion.value += 1
    session.value = null
    cursor.value = 0
    connecting.value = false
    stopping.value = false
    cancellingSuite.value = false
    sendingMessage.value = false
    outgoing.value = ''
    filter.value = 'all'
    autoScroll.value = true
    urlPrefix.value = ''
    Object.assign(form, { url: '', subprotocols: '', scheduled: '' })
    headerRows.value = [{ name: '', value: '' }]
    workbenchRuns?.setActiveHistory('websocket', null)
    syncToStore()
    if (hadActive) void historyReplay.loadHistory()
    else historyReplay.scheduleDetachedPollIfNeeded()
  }

  /** 应用从项目工作台「单独测试」带入的长连接参数，准备就绪后可直接点击开始连接。 */
  function applySoloPrefill(prefill: WebSocketSoloPrefill): void {
    const hadActive = Boolean(activeSessionId.value || activeSuiteId.value || (session.value && !session.value.finished))
    workspaceGeneration += 1
    historyReplay.bumpReplayGeneration()
    stopPolling()
    stopSuiteObserver()
    historyReplay.exitReadonlyReplay()
    historyReplay.activeHistoryId.value = null
    activeSessionId.value = null
    activeSuiteId.value = null
    suiteStatus.value = null
    historyReplay.subCases.value = []
    historyReplay.subCasesHistoryId.value = null
    session.value = null
    events.value = []
    collapsedSequences.value = []
    cursor.value = 0
    connecting.value = false
    historyReplay.restoringHistory.value = false
    stopping.value = false
    cancellingSuite.value = false
    sendingMessage.value = false
    outgoing.value = ''
    draftVersion.value += 1
    workbenchRuns?.setActiveHistory('websocket', null)
    urlPrefix.value = ''
    form.url = prefill.url
    form.subprotocols = prefill.subprotocols
    form.scheduled = prefill.scheduled
    const rows = Object.entries(prefill.headers ?? {})
      .filter(([name]) => name.trim().length > 0)
      .map(([name, value]) => ({ name, value: String(value ?? '') }))
    headerRows.value = rows.length > 0 ? [...rows, { name: '', value: '' }] : [{ name: '', value: '' }]
    syncToStore()
    if (hadActive) void historyReplay.loadHistory()
    else historyReplay.scheduleDetachedPollIfNeeded()
    useToastStore().push(
      'success',
      '已自动填入单独测试数据',
      `用例「${prefill.caseName}」，直接点击「开始连接」即可开始测试`,
    )
  }

  /** 重新挂载到正在后台运行的手动 WebSocket 会话，恢复参数、补齐事件并续接长轮询。 */
  async function reattachManualSession(target: ActiveStreamItem, generation: number): Promise<void> {
    if (historyReplay.isReadOnlyReplay.value) {
      activeSessionId.value = target.id
      workbenchRuns?.setActiveRun('websocket', target.id)
      syncToStore()
      return
    }
    const sameSession = session.value?.id === target.id
    activeSessionId.value = target.id
    activeSuiteId.value = null
    suiteStatus.value = null
    historyReplay.activeHistoryId.value = target.id
    workbenchRuns?.setActiveRun('websocket', target.id)
    workbenchRuns?.setActiveHistory('websocket', target.id)

    if (!sameSession) {
      events.value = []
      collapsedSequences.value = []
      cursor.value = 0
      try {
        const inputs = await readStreamInputs(target.id)
        if (unmounted || generation !== workspaceGeneration || historyReplay.isReadOnlyReplay.value) return
        historyReplay.applyReplayInputs(inputs)
      } catch {
        // 无法读取保存输入时保留地址并继续重连实时事件流。
        if (!form.url) form.url = target.url
      }
    }

    try {
      let hasMore = true
      let guard = 0
      while (hasMore && guard < 20) {
        const page = await readStream(target.id, cursor.value, 0)
        if (unmounted || generation !== workspaceGeneration || historyReplay.isReadOnlyReplay.value) return
        session.value = page.session
        if (page.events.length) {
          events.value.push(...page.events)
          autoCollapseVerboseEvents(page.events)
          cursor.value = page.next_cursor
        }
        hasMore = page.has_more
        guard += 1
        if (!page.events.length) break
      }
    } catch {
      if (unmounted || generation !== workspaceGeneration || historyReplay.isReadOnlyReplay.value) return
    }

    if (session.value && !session.value.finished) {
      syncToStore()
      startPolling(target.id)
    } else {
      activeSessionId.value = null
      if (workbenchRuns?.activeRunId.websocket === target.id) {
        workbenchRuns.setActiveRun('websocket', null)
      }
      syncToStore()
      void historyReplay.loadHistory()
    }
  }

  /** 重新挂载到正在后台运行的 WebSocket AI 多轮测试套件。 */
  function reattachAiSuite(target: ActiveStreamItem): void {
    activeSuiteId.value = target.id
    activeSessionId.value = null
    if (!historyReplay.isReadOnlyReplay.value) {
      historyReplay.activeHistoryId.value = target.id
      workbenchRuns?.setActiveHistory('websocket', target.id)
    }
    workbenchRuns?.setActiveRun('websocket', target.id)
    if (!suiteStatus.value || suiteStatus.value.id !== target.id) {
      suiteStatus.value = {
        id: target.id,
        status: target.status,
        stage: target.stage || 'executing',
        source: target.source || 'ai',
        title: target.title,
        badge: target.badge || 'AI 测试',
        url: target.url,
        current_round: target.current_round,
        total_rounds: target.total_rounds,
        completed_cases: target.completed_cases,
        total_cases: target.total_cases,
        cooldown_ms: target.cooldown_ms,
        cooldown_remaining_ms: target.cooldown_remaining_ms,
        summary: null,
        error_kind: null,
        error_message: null,
      }
    }
    syncToStore()
    void historyReplay.loadSubCases(target.id)
    startSuiteObserver(target.id)
  }

  /** 切页返回或刷新时探测后台活跃手动会话与 AI 套件，自动无感续接而不中断执行。 */
  async function reconnectActiveStreams(): Promise<void> {
    const generation = workspaceGeneration
    if (typeof getActiveStreams !== 'function') {
      if (activeSuiteId.value) {
        startSuiteObserver(activeSuiteId.value)
      } else if (session.value && !session.value.finished && session.value.source !== 'ai') {
        startPolling(session.value.id)
      }
      return
    }

    let activeManuals: ActiveStreamItem[] = []
    let activeSuites: ActiveStreamItem[] = []
    try {
      const response = await getActiveStreams()
      if (unmounted || generation !== workspaceGeneration) return
      const items = response.items ?? []
      activeManuals = response.manual_sessions ?? items.filter((item) => item.kind === 'manual')
      activeSuites = response.ai_suites ?? items.filter((item) => item.kind === 'ai_suite')
    } catch {
      if (unmounted || generation !== workspaceGeneration) return
      if (activeSuiteId.value) {
        startSuiteObserver(activeSuiteId.value)
      } else if (session.value && !session.value.finished && session.value.source !== 'ai') {
        startPolling(session.value.id)
      }
      return
    }

    const preferredId =
      workbenchRuns?.activeRunId.websocket ??
      activeSuiteId.value ??
      activeSessionId.value ??
      historyReplay.activeHistoryId.value

    const matchedManual = preferredId
      ? activeManuals.find((item) => item.id === preferredId) ?? null
      : null
    const matchedSuite = preferredId
      ? activeSuites.find((item) => item.id === preferredId) ?? null
      : null

    if (matchedSuite) {
      reattachAiSuite(matchedSuite)
      return
    }
    if (matchedManual) {
      await reattachManualSession(matchedManual, generation)
      return
    }
    if (activeSuites.length > 0) {
      reattachAiSuite(activeSuites[0])
      return
    }
    if (activeManuals.length > 0) {
      await reattachManualSession(activeManuals[0], generation)
      return
    }

    // 切页离开期间若后台会话或套件已自然结束，同步补拉终态并清理运行句柄。
    const previousSessionId = activeSessionId.value
    const previousSuiteId = activeSuiteId.value
    if (previousSessionId) {
      activeSessionId.value = null
      if (workbenchRuns?.activeRunId.websocket === previousSessionId) {
        workbenchRuns.setActiveRun('websocket', null)
      }
      try {
        const page = await readStream(previousSessionId, cursor.value, 0)
        if (!unmounted && generation === workspaceGeneration && (!session.value || session.value.id === previousSessionId)) {
          session.value = page.session
          if (page.events.length) {
            events.value.push(...page.events)
            autoCollapseVerboseEvents(page.events)
            cursor.value = page.next_cursor
          }
        }
      } catch {
        // 忽略补拉失败。
      }
      syncToStore()
      void historyReplay.loadHistory()
    }
    if (previousSuiteId) {
      activeSuiteId.value = null
      if (workbenchRuns?.activeRunId.websocket === previousSuiteId) {
        workbenchRuns.setActiveRun('websocket', null)
      }
      syncToStore()
      void historyReplay.loadHistory()
      void historyReplay.loadSubCases(previousSuiteId)
    }
  }

  /** 判断当前工作台视图是否已经卸载。 */
  function isUnmounted(): boolean {
    return unmounted
  }

  /** 标记工作台视图卸载，阻断迟到的异步回调写回状态。 */
  function markUnmounted(): void {
    unmounted = true
  }

  /** 推进工作台世代以丢弃过期请求结果。 */
  function bumpWorkspaceGeneration(): number {
    workspaceGeneration += 1
    return workspaceGeneration
  }

  return {
    session,
    events,
    cursor,
    connecting,
    stopping,
    cancellingSuite,
    outgoing,
    sendingMessage,
    activeSessionId,
    activeSuiteId,
    suiteStatus,
    filter,
    autoScroll,
    collapsedSequences,
    draftVersion,
    isSuiteRunning,
    isLive,
    canRetest,
    messageDraft,
    filteredEvents,
    collapsedSet,
    allFilteredCollapsed,
    timelineExportText,
    statusTone,
    statusLabel,
    showSuitePanel,
    suiteSummaryText,
    isEventCollapsed,
    toggleEvent,
    toggleAllEvents,
    startPolling,
    stopPolling,
    startSuiteObserver,
    stopSuiteObserver,
    cancelActiveSuite,
    start,
    stop,
    sendMessage,
    clearTimeline,
    handleRunBound,
    handleRunCompleted,
    retest,
    newTest,
    applySoloPrefill,
    reconnectActiveStreams,
    isUnmounted,
    markUnmounted,
    bumpWorkspaceGeneration,
  }
}
