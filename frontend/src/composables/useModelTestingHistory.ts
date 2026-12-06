/** 大模型测试历史加载、回放切换、子用例只读锁定及挂载期跨页重连组合式函数。 */
import { computed, watch, type ComputedRef, type Ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import type { HistoryBadge, HistoryEntry } from '@/components/HistoryList.vue'
import { ApiError, describeError } from '@/api/client'
import {
  deleteModelTestRun,
  getActiveModelTestRuns,
  getModelTestRun,
  getModelTestSubCase,
  listModelTestRuns,
} from '@/api/endpoints'
import type {
  AssistantRunBoundPayload,
  CaseLinkBlock,
  ModelDiscoverResult,
  ModelProfile,
  ModelProtocol,
  ModelTestActiveRunItem,
  ModelTestRunDetail,
  ModelTestRunListItem,
  ModelTestSubCaseSnapshot,
  ProbeCheckName,
} from '@/api/types'
import { removeTestChat } from '@/lib/chatHistory'
import { formatRelative } from '@/lib/format'
import type { ModelTestingSoloPrefill } from '@/lib/soloTestHandoff'
import {
  applyChecksToMap,
  runStatusMeta,
  VALID_PROTOCOLS,
  type ModelProbeQueueState,
  type ModelTestingFormState,
  type ModelTestingLiveStage,
} from '@/lib/modelTesting'
import type {
  ModelTestingReadonlyReplay,
  useModelTestingWorkbenchStore,
} from '@/stores/modelTestingWorkbench'
import type { useToastStore } from '@/stores/toasts'
import type { useWorkbenchRunsStore } from '@/stores/workbenchRuns'

function resolveRoute() {
  if (typeof useRoute !== 'function') return null
  try {
    return useRoute()
  } catch {
    return null
  }
}

function resolveRouter() {
  if (typeof useRouter !== 'function') return null
  try {
    return useRouter()
  } catch {
    return null
  }
}

export interface UseModelTestingHistoryOptions {
  form: ModelTestingFormState
  urlPrefix: Ref<string>
  checks: Record<ProbeCheckName, boolean>
  discoverMeta: Ref<Omit<ModelDiscoverResult, 'models'> | null>
  models: Ref<ModelProfile[]>
  selectedIds: Ref<string[]>
  activeModelId: Ref<string | null>
  history: Ref<ModelTestRunListItem[]>
  activeRunId: Ref<string | null>
  activeHistoryId: Ref<string | null>
  currentRun: Ref<ModelTestRunDetail | null>
  readonlyReplay: Ref<ModelTestingReadonlyReplay | null>
  isReadOnlyReplay: ComputedRef<boolean>
  draftVersion: Ref<number>
  liveRunning: Ref<boolean>
  liveStage: Ref<ModelTestingLiveStage>
  currentRound: Ref<number>
  totalRounds: Ref<number>
  completedRounds: Ref<number>
  cooldownMs: Ref<number>
  cooldownRemainingMs: Ref<number | null>
  probingCompleted: Ref<number>
  probingTotal: Ref<number>
  probingStates: Ref<Record<string, ModelProbeQueueState>>
  probingChecks: Ref<Record<string, ProbeCheckName[]>>
  isUnmounted: () => boolean
  workbenchRuns: ReturnType<typeof useWorkbenchRunsStore> | null
  workbenchStore: ReturnType<typeof useModelTestingWorkbenchStore> | null
  toast: ReturnType<typeof useToastStore>
  mergeProbeResults: (updatedList: ModelProfile[], options?: { appendMissing?: boolean }) => void
  getObservingRunId?: () => string | null
  attachRunObserver: (runId: string, options?: { notifyCompletion?: boolean }) => Promise<void>
  detachLocalObserver: () => void
  resetFilters: () => void
  syncToStore: () => void
}

/** 管理模型探测历史列表、运行详情回放、AI 助手运行绑定/子用例只读回放与挂载自动重连。 */
export function useModelTestingHistory(options: UseModelTestingHistoryOptions) {
  const {
    form,
    urlPrefix,
    checks,
    discoverMeta,
    models,
    selectedIds,
    activeModelId,
    history,
    activeRunId,
    activeHistoryId,
    currentRun,
    readonlyReplay,
    isReadOnlyReplay,
    draftVersion,
    liveRunning,
    liveStage,
    currentRound,
    totalRounds,
    completedRounds,
    cooldownMs,
    cooldownRemainingMs,
    probingCompleted,
    probingTotal,
    probingStates,
    probingChecks,
    isUnmounted,
    workbenchRuns,
    workbenchStore,
    toast,
    mergeProbeResults,
    getObservingRunId,
    attachRunObserver,
    detachLocalObserver,
    resetFilters,
    syncToStore,
  } = options

  const route = resolveRoute()
  const router = resolveRouter()

  let historyReadAbort: AbortController | null = null
  let historyReadGeneration = 0
  let caseSelectGeneration = 0
  let detachedPollTimer: ReturnType<typeof setTimeout> | null = null
  const DETACHED_POLL_INTERVAL_MS = 2500

  function clearDetachedPollTimer(): void {
    if (detachedPollTimer !== null) {
      clearTimeout(detachedPollTimer)
      detachedPollTimer = null
    }
  }

  /** 当探测历史存在未处于当前流订阅中的后台运行任务时，低频刷新直到终态可见。 */
  function scheduleDetachedPollIfNeeded(): void {
    clearDetachedPollTimer()
    if (isUnmounted()) return
    const observing = getObservingRunId?.() ?? null
    const hasDetachedRunning = history.value.some(
      (item) => (item.status === 'queued' || item.status === 'running') && item.id !== observing,
    )
    if (!hasDetachedRunning) return
    detachedPollTimer = setTimeout(() => {
      detachedPollTimer = null
      if (isUnmounted()) return
      void loadHistory()
    }, DETACHED_POLL_INTERVAL_MS)
  }

  /** 映射持久化探测历史到共享 HistoryList 条目（含 AI 徽标与后台运行脉动指示）。 */
  const historyEntries = computed<HistoryEntry[]>(() =>
    history.value.map((item) => {
      const status = runStatusMeta(item.status)
      const badges: HistoryBadge[] = []
      if (item.badge || item.source === 'ai') {
        badges.push({
          label: item.badge || 'AI 测试',
          tone: 'info',
          title: '由 Agent 编排执行',
        })
      }
      if (item.total_rounds > 1) {
        badges.push({
          label: `${item.total_rounds} 轮`,
          tone: 'neutral',
          title: `共 ${item.total_rounds} 轮探测`,
        })
      }
      const modelCount = item.summary?.tested_count ?? item.target_models.length
      return {
        id: item.id,
        label: item.title || item.base_url,
        tone: status.tone,
        status: status.label,
        meta: `${formatRelative(item.created_at)} · ${modelCount} 模型`,
        badges: badges.length ? badges : undefined,
        running:
          item.status === 'queued'
          || item.status === 'running'
          || (item.id === activeRunId.value && liveRunning.value),
        raw: item,
        at: item.created_at,
        source: item.source,
      }
    }),
  )

  function exitReadonlyReplayState(): void {
    readonlyReplay.value = null
    workbenchStore?.exitReadonlyReplay()
    workbenchRuns?.exitReadonlyReplay('model_testing')
  }

  async function loadHistory(): Promise<void> {
    if (typeof listModelTestRuns !== 'function') return
    try {
      const page = await listModelTestRuns(50)
      if (!isUnmounted()) {
        history.value = page.items ?? []
        syncToStore()
        scheduleDetachedPollIfNeeded()
      }
    } catch {
      // 历史加载失败不阻断当前配置与探测交互。
    }
  }

  function applyRunDetail(
    detail: ModelTestRunDetail,
    opts: { preserveDiscoveredList?: boolean; syncConfig?: boolean } = {},
  ): void {
    currentRun.value = detail
    activeHistoryId.value = detail.id
    workbenchRuns?.setActiveHistory('model_testing', detail.id)
    if (opts.syncConfig) {
      urlPrefix.value = ''
      form.baseUrl = detail.base_url
      form.protocol = VALID_PROTOCOLS.has(detail.protocol) ? detail.protocol : 'auto'
      form.useSavedKey = Boolean(detail.used_saved_key)
      applyChecksToMap(checks, detail.checks)
      selectedIds.value = [...(detail.target_models ?? [])]
    }
    if (detail.discover_meta && typeof detail.discover_meta === 'object') {
      const rawMeta = detail.discover_meta as Partial<Omit<ModelDiscoverResult, 'models'>>
      if (typeof rawMeta.ok === 'boolean' && typeof rawMeta.message === 'string') {
        discoverMeta.value = {
          ok: rawMeta.ok,
          protocol: rawMeta.protocol,
          base_url: rawMeta.base_url ?? detail.base_url,
          http_status: rawMeta.http_status ?? null,
          latency_ms: rawMeta.latency_ms ?? 0,
          count: rawMeta.count ?? detail.models_snapshot.length,
          message: rawMeta.message,
        }
      }
    }
    if (opts.preserveDiscoveredList && models.value.length > 0) {
      mergeProbeResults(detail.models_snapshot ?? [], { appendMissing: true })
    } else {
      models.value = [...(detail.models_snapshot ?? [])]
    }
    if (!activeModelId.value || !models.value.some((m) => m.id === activeModelId.value)) {
      activeModelId.value = models.value[0]?.id ?? null
    }
    totalRounds.value = detail.total_rounds || 1
    completedRounds.value = detail.completed_rounds || 0
    cooldownMs.value = detail.cooldown_ms ?? 500
    if (detail.summary) {
      probingCompleted.value = detail.summary.completed_cases
      probingTotal.value = detail.summary.total_cases
    }
    syncToStore()
  }

  /** 选中左侧历史记录，加载完整能力矩阵并在任务仍运行时自动续接实时流。 */
  async function selectHistory(id: string, opts: { preserveReplay?: boolean } = {}): Promise<void> {
    if (typeof getModelTestRun !== 'function' || !id) return
    caseSelectGeneration += 1
    historyReadAbort?.abort()
    const controller = typeof AbortController === 'function' ? new AbortController() : undefined
    historyReadAbort = controller ?? null
    const generation = ++historyReadGeneration

    if (!opts.preserveReplay) {
      exitReadonlyReplayState()
    }
    try {
      const detail = await getModelTestRun(id, controller?.signal)
      if (isUnmounted() || generation !== historyReadGeneration || controller?.signal.aborted) return
      if (activeRunId.value && activeRunId.value !== detail.id) {
        detachLocalObserver()
      }
      applyRunDetail(detail, { preserveDiscoveredList: false, syncConfig: true })
      if (detail.status === 'queued' || detail.status === 'running') {
        void attachRunObserver(detail.id, { notifyCompletion: false })
      } else {
        liveRunning.value = false
        liveStage.value = 'finished'
        probingStates.value = {}
        probingChecks.value = {}
        scheduleDetachedPollIfNeeded()
      }
    } catch (error) {
      if (!controller?.signal.aborted && !isUnmounted()) {
        toast.push('danger', '读取探测历史失败', describeError(error))
      }
    } finally {
      if (historyReadAbort === controller) {
        historyReadAbort = null
      }
    }
  }

  /** 删除单条终态探测历史；运行中记录由后端 409 拒绝并优雅提示。 */
  async function handleDeleteHistory(id: string): Promise<void> {
    if (typeof deleteModelTestRun !== 'function') return
    try {
      await deleteModelTestRun(id)
      history.value = history.value.filter((item) => item.id !== id)
      if (typeof removeTestChat === 'function') {
        removeTestChat('model_testing', id)
      }
      if (activeHistoryId.value === id) {
        exitReadonlyReplayState()
        activeHistoryId.value = null
        currentRun.value = null
        workbenchRuns?.setActiveHistory('model_testing', null)
        draftVersion.value += 1
      }
      syncToStore()
      toast.push('success', '探测历史已删除')
    } catch (error) {
      const isActiveConflict =
        typeof ApiError === 'function' && error instanceof ApiError && error.status === 409
      toast.push(
        isActiveConflict ? 'warning' : 'danger',
        isActiveConflict ? '无法删除运行中的任务' : '删除失败',
        isActiveConflict ? '该探测任务仍在后台运行中，请先停止后再删除。' : describeError(error),
      )
    }
  }

  /** 处理智能助手 Agent 创建/分叉新测试历史事件：立即刷新历史并订阅多轮实时探测流。 */
  async function handleRunBound(payload: AssistantRunBoundPayload): Promise<void> {
    const historyId =
      payload.history_id
      ?? (payload as unknown as { historyId?: string }).historyId
      ?? null
    if (!historyId) return
    exitReadonlyReplayState()
    activeHistoryId.value = historyId
    activeRunId.value = historyId
    workbenchRuns?.setActiveHistory('model_testing', historyId)
    workbenchRuns?.setActiveRun('model_testing', historyId)
    syncToStore()
    void loadHistory()
    void attachRunObserver(historyId, { notifyCompletion: false })
  }

  /** 处理 AI 助手运行结束事件：刷新历史并加载完整能力矩阵与摘要。 */
  async function handleRunCompleted(payload: { scope: string; historyId: string | null }): Promise<void> {
    const historyId =
      payload.historyId
      ?? (payload as unknown as { history_id?: string | null }).history_id
      ?? activeHistoryId.value
    await loadHistory()
    if (historyId && typeof getModelTestRun === 'function' && !isReadOnlyReplay.value) {
      try {
        const detail = await getModelTestRun(historyId)
        if (!isUnmounted() && (!activeHistoryId.value || activeHistoryId.value === historyId)) {
          applyRunDetail(detail, { preserveDiscoveredList: true })
          if (!['queued', 'running'].includes(detail.status)) {
            liveRunning.value = false
            liveStage.value = 'finished'
            activeRunId.value = null
            workbenchRuns?.setActiveRun('model_testing', null)
            probingStates.value = {}
            probingChecks.value = {}
          }
        }
      } catch {
        // 忽略瞬态读取失败，保持已渲染快照。
      }
    }
  }

  /** 展示单个子用例的只读回放快照，锁定全部输入与触发控件直至显式点击「再次测试」。 */
  function enterSubCaseReadonlyReplay(
    historyId: string,
    subCase: ModelTestSubCaseSnapshot,
    fallbackLabel?: string,
  ): void {
    const reqSnapshot = subCase.request_snapshot ?? {}
    if (typeof reqSnapshot.base_url === 'string' && reqSnapshot.base_url.trim()) {
      urlPrefix.value = ''
      form.baseUrl = reqSnapshot.base_url
    } else if (currentRun.value?.base_url) {
      urlPrefix.value = ''
      form.baseUrl = currentRun.value.base_url
    }
    if (typeof reqSnapshot.protocol === 'string' && VALID_PROTOCOLS.has(reqSnapshot.protocol)) {
      form.protocol = reqSnapshot.protocol as ModelProtocol
    }
    if (typeof reqSnapshot.timeout_seconds === 'number' && Number.isFinite(reqSnapshot.timeout_seconds)) {
      form.timeoutSeconds = reqSnapshot.timeout_seconds
    }
    if (subCase.checks?.length) {
      applyChecksToMap(checks, subCase.checks)
    }

    activeHistoryId.value = historyId
    workbenchRuns?.setActiveHistory('model_testing', historyId)
    models.value = [subCase.profile]
    selectedIds.value = [subCase.model_id]
    activeModelId.value = subCase.model_id
    resetFilters()

    const replay: ModelTestingReadonlyReplay = {
      historyId,
      caseId: subCase.case_id,
      round: subCase.round_index || 1,
      label: subCase.label || fallbackLabel || subCase.model_id,
      modelId: subCase.model_id,
      status: subCase.status,
      subCase,
    }
    readonlyReplay.value = replay
    workbenchStore?.enterReadonlyReplay(replay)
    workbenchRuns?.enterReadonlyReplay('model_testing', {
      historyId,
      caseId: replay.caseId,
      round: replay.round,
      label: replay.label,
    })
    syncToStore()
  }

  /** 处理 AI 回复中子用例回放链接点击事件（@select-case）。 */
  async function handleSelectCase(block: CaseLinkBlock): Promise<void> {
    const historyId = block.history_id
    const caseId = block.case_id
    if (!historyId || !caseId) return
    const generation = ++caseSelectGeneration

    let matched: ModelTestSubCaseSnapshot | null = null
    if (currentRun.value?.id === historyId) {
      matched = currentRun.value.sub_cases?.find((item) => item.case_id === caseId) ?? null
    }
    if (!matched && typeof getModelTestSubCase === 'function') {
      try {
        matched = await getModelTestSubCase(historyId, caseId)
      } catch (error) {
        if (generation !== caseSelectGeneration || isUnmounted()) return
        toast.push('danger', '读取子用例快照失败', describeError(error))
        return
      }
    }
    if (generation !== caseSelectGeneration || isUnmounted()) return
    if (currentRun.value?.id !== historyId && typeof getModelTestRun === 'function') {
      try {
        const parentRun = await getModelTestRun(historyId)
        if (generation !== caseSelectGeneration || isUnmounted()) return
        currentRun.value = parentRun
        if (!matched) {
          matched = parentRun.sub_cases?.find((item) => item.case_id === caseId) ?? null
        }
      } catch {
        // 子用例本身已取回时仍可独立进入只读回放。
      }
    }
    if (!matched || generation !== caseSelectGeneration || isUnmounted()) return
    enterSubCaseReadonlyReplay(historyId, matched, block.label)
  }

  /** 应用从项目工作台「单独测试」带入的模型服务配置，准备就绪后可直接拉取模型并探测。 */
  function applySoloPrefill(prefill: ModelTestingSoloPrefill): void {
    invalidatePendingReads()
    detachLocalObserver()
    exitReadonlyReplayState()
    activeRunId.value = null
    activeHistoryId.value = null
    currentRun.value = null
    workbenchRuns?.setActiveHistory('model_testing', null)
    liveRunning.value = false
    liveStage.value = 'idle'
    currentRound.value = 1
    totalRounds.value = 1
    completedRounds.value = 0
    cooldownRemainingMs.value = null
    probingCompleted.value = 0
    probingTotal.value = 0
    probingStates.value = {}
    probingChecks.value = {}
    discoverMeta.value = null
    models.value = []
    selectedIds.value = []
    activeModelId.value = null
    resetFilters()
    urlPrefix.value = ''
    form.baseUrl = prefill.baseUrl
    form.protocol = VALID_PROTOCOLS.has(prefill.protocol) ? prefill.protocol : 'auto'
    draftVersion.value += 1
    syncToStore()
    scheduleDetachedPollIfNeeded()
    toast.push(
      'success',
      '已自动填入单独测试数据',
      `用例「${prefill.caseName}」，点击「拉取模型列表」即可开始测试`,
    )
  }

  if (route) {
    watch(
      () => route.query?.historyId,
      (next) => {
        const id =
          typeof next === 'string' && next.trim()
            ? next.trim()
            : Array.isArray(next) && typeof next[0] === 'string' && next[0].trim()
              ? next[0].trim()
              : null
        if (id && id !== activeHistoryId.value) {
          void selectHistory(id, { preserveReplay: false }).then(() => {
            if (router && typeof router.replace === 'function') {
              void router.replace({ path: '/model-testing', query: {} }).catch(() => {})
            }
          })
        }
      },
    )
  }

  /** 切回本页或从「执行结果」跳转打开时，自动恢复历史上下文并重连后台在跑任务。 */
  async function restoreAndReconnectOnMount(onLoadSavedDefaults: () => Promise<void>): Promise<void> {
    void onLoadSavedDefaults()
    await loadHistory()
    if (isUnmounted()) return

    const soloPrefill = workbenchRuns?.consumeSoloPrefill('model_testing') ?? null
    if (soloPrefill && soloPrefill.scope === 'model_testing') {
      applySoloPrefill(soloPrefill)
      return
    }

    const rawQueryId = route?.query?.historyId
    const queryHistoryId =
      typeof rawQueryId === 'string' && rawQueryId.trim()
        ? rawQueryId.trim()
        : Array.isArray(rawQueryId) && typeof rawQueryId[0] === 'string' && rawQueryId[0].trim()
          ? rawQueryId[0].trim()
          : null

    const storeRequestedHistoryId = workbenchRuns?.activeHistoryId.model_testing ?? null
    const pendingReplay = workbenchRuns?.readonlyReplay.model_testing ?? null

    if (queryHistoryId) {
      await selectHistory(queryHistoryId, { preserveReplay: false })
      if (router && typeof router.replace === 'function') {
        void router.replace({ path: '/model-testing', query: {} }).catch(() => {})
      }
      // 显式按 historyId 打开时不让其他后台在跑任务抢占当前查看记录；若本记录正在运行，selectHistory 已自动接管观察流。
      return
    } else if (
      storeRequestedHistoryId
      && storeRequestedHistoryId !== currentRun.value?.id
      && !readonlyReplay.value
    ) {
      await selectHistory(storeRequestedHistoryId, { preserveReplay: Boolean(pendingReplay) })
    }

    if (typeof getActiveModelTestRuns === 'function') {
      const reconnectGen = historyReadGeneration
      try {
        const response = await getActiveModelTestRuns()
        if (isUnmounted() || reconnectGen !== historyReadGeneration) return
        const activeItems: ModelTestActiveRunItem[] = response.items ?? []
        const preferredRunId =
          activeRunId.value
          ?? workbenchRuns?.activeRunId.model_testing
          ?? activeHistoryId.value
        const matched = preferredRunId
          ? activeItems.find((item) => item.id === preferredRunId)
          : activeItems[0]

        if (matched) {
          liveStage.value = matched.stage === 'cooling_down' ? 'cooling_down' : 'executing'
          currentRound.value = matched.current_round
          totalRounds.value = matched.total_rounds || 1
          completedRounds.value = matched.completed_rounds
          cooldownMs.value = matched.cooldown_ms
          cooldownRemainingMs.value = matched.cooldown_remaining_ms
          probingCompleted.value = matched.completed_cases
          probingTotal.value = matched.total_cases
          if (getObservingRunId?.() !== matched.id) {
            void attachRunObserver(matched.id, { notifyCompletion: false })
          }
          return
        }

        // 若此前记录的后台任务在离页期间已结束，清除运行句柄并拉取终态快照。
        const staleRunId = activeRunId.value ?? workbenchRuns?.activeRunId.model_testing ?? null
        if (staleRunId) {
          activeRunId.value = null
          liveRunning.value = false
          workbenchRuns?.setActiveRun('model_testing', null)
          if (
            typeof getModelTestRun === 'function'
            && (!activeHistoryId.value || activeHistoryId.value === staleRunId)
          ) {
            try {
              const finishedDetail = await getModelTestRun(staleRunId)
              if (!isUnmounted() && reconnectGen === historyReadGeneration && !isReadOnlyReplay.value) {
                applyRunDetail(finishedDetail, { preserveDiscoveredList: true })
              }
            } catch {
              // 忽略已被删除的任务。
            }
          }
        }
      } catch {
        // 活跃探测查询失败不影响页面正常操作。
      }
    }

    if (!readonlyReplay.value && pendingReplay) {
      await handleSelectCase({
        type: 'case_link',
        scope: 'model_testing',
        history_id: pendingReplay.historyId,
        case_id: pendingReplay.caseId,
        round: pendingReplay.round ?? 1,
        label: pendingReplay.label ?? pendingReplay.caseId,
        status: 'completed',
        tone: 'neutral',
      })
    }
  }

  /** 使进行中的历史/子用例读取失效（用于再次测试或新建测试）。 */
  function invalidatePendingReads(): void {
    caseSelectGeneration += 1
    historyReadAbort?.abort()
    historyReadAbort = null
  }

  /** 卸载时中止本地历史读取并失效挂起的子用例选择。 */
  function abortHistoryOnUnmount(): void {
    clearDetachedPollTimer()
    caseSelectGeneration += 1
    if (historyReadAbort) {
      historyReadAbort.abort()
      historyReadAbort = null
    }
  }

  return {
    historyEntries,
    exitReadonlyReplayState,
    loadHistory,
    applyRunDetail,
    selectHistory,
    applySoloPrefill,
    scheduleDetachedPollIfNeeded,
    handleDeleteHistory,
    handleRunBound,
    handleRunCompleted,
    enterSubCaseReadonlyReplay,
    handleSelectCase,
    restoreAndReconnectOnMount,
    invalidatePendingReads,
    abortHistoryOnUnmount,
  }
}
