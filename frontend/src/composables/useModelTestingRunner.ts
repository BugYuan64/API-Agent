/** 大模型探测执行与实时流订阅组合式函数：支持持久化后台运行及旧版并发队列回退，卸载仅断开观察器绝不取消后台任务。 */
import { computed, ref, type ComputedRef, type Ref } from 'vue'
import { describeError } from '@/api/client'
import {
  cancelModelTestRun,
  followModelTestRun,
  getModelTestRun,
  probeProviderModels,
  probeProviderModelsStream,
  startModelTestRun,
} from '@/api/endpoints'
import type {
  ModelDiscoverResult,
  ModelProbeStreamFrame,
  ModelProfile,
  ModelProtocol,
  ModelTestLiveFrame,
  ModelTestRunDetail,
  ProbeCheckName,
} from '@/api/types'
import {
  appendUniqueSubCases,
  mergeModelProfiles,
  normalizeOrigin,
  type ModelProbeQueueState,
  type ModelTestingFormState,
  type ModelTestingLiveStage,
} from '@/lib/modelTesting'
import type { useToastStore } from '@/stores/toasts'
import type { useWorkbenchRunsStore } from '@/stores/workbenchRuns'

interface ProbeQueueJob {
  modelId: string
  payload: {
    base_url: string
    api_key?: string
    use_saved_key: boolean
    protocol: ModelProtocol
    checks: ProbeCheckName[]
    timeout_seconds: number
  }
  resolve: () => void
}

/** 仅在旧版测试环境未提供持久化 runs API 时启用的前端回退队列并发上限。 */
const QUEUE_CONCURRENCY = 4

export interface UseModelTestingRunnerOptions {
  form: ModelTestingFormState
  checks: Record<ProbeCheckName, boolean>
  models: Ref<ModelProfile[]>
  selectedIds: Ref<string[]>
  activeModelId: Ref<string | null>
  discoverMeta: Ref<Omit<ModelDiscoverResult, 'models'> | null>
  activeRunId: Ref<string | null>
  activeHistoryId: Ref<string | null>
  currentRun: Ref<ModelTestRunDetail | null>
  effectiveBaseUrl: ComputedRef<string>
  reuseSavedKeyActive: ComputedRef<boolean>
  enabledChecks: ComputedRef<ProbeCheckName[]>
  effectiveTimeoutSeconds: ComputedRef<number>
  effectiveConcurrency: ComputedRef<number>
  effectiveCooldownMs: ComputedRef<number>
  isReadOnlyReplay: ComputedRef<boolean>
  isUnmounted: () => boolean
  initialProgress?: {
    stage?: ModelTestingLiveStage
    currentRound?: number
    totalRounds?: number
    completedRounds?: number
    cooldownMs?: number
    cooldownRemainingMs?: number | null
    completedCases?: number
    totalCases?: number
  }
  workbenchRuns: ReturnType<typeof useWorkbenchRunsStore> | null
  toast: ReturnType<typeof useToastStore>
  onApplyRunDetail: (
    detail: ModelTestRunDetail,
    options?: { preserveDiscoveredList?: boolean; syncConfig?: boolean },
  ) => void
  onLoadHistory: () => Promise<void>
  onExitReadonlyReplay: () => void
  onSyncToStore: () => void
}

/** 编排持久化模型探测运行（start + follow + cancel）与旧版流式/非流式并发回退队列。 */
export function useModelTestingRunner(options: UseModelTestingRunnerOptions) {
  const {
    form,
    checks,
    models,
    selectedIds,
    activeModelId,
    discoverMeta,
    activeRunId,
    activeHistoryId,
    currentRun,
    effectiveBaseUrl,
    reuseSavedKeyActive,
    enabledChecks,
    effectiveTimeoutSeconds,
    effectiveConcurrency,
    effectiveCooldownMs,
    isReadOnlyReplay,
    isUnmounted,
    initialProgress,
    workbenchRuns,
    toast,
    onApplyRunDetail,
    onLoadHistory,
    onExitReadonlyReplay,
    onSyncToStore,
  } = options

  const hasPersistentRunApi =
    typeof startModelTestRun === 'function' && typeof followModelTestRun === 'function'

  const liveRunning = ref(false)
  const liveStage = ref<ModelTestingLiveStage>(initialProgress?.stage ?? 'idle')
  const currentRound = ref(initialProgress?.currentRound ?? 0)
  const totalRounds = ref(initialProgress?.totalRounds ?? 1)
  const completedRounds = ref(initialProgress?.completedRounds ?? 0)
  const cooldownMs = ref(initialProgress?.cooldownMs ?? 500)
  const cooldownRemainingMs = ref<number | null>(initialProgress?.cooldownRemainingMs ?? null)
  const cancellingRun = ref(false)

  /** 模型级排队/探测进度映射（同时服务持久化后台流与旧版兼容回退队列）。 */
  const probingStates = ref<Record<string, ModelProbeQueueState>>({})
  const probingChecks = ref<Record<string, ProbeCheckName[]>>({})
  const probingCompleted = ref(initialProgress?.completedCases ?? 0)
  const probingTotal = ref(initialProgress?.totalCases ?? 0)

  const probing = computed(() => liveRunning.value || Object.keys(probingStates.value).length > 0)
  const activeProbingCount = computed(
    () => Object.values(probingStates.value).filter((state) => state === 'probing').length,
  )
  const queuedProbingCount = computed(
    () => Object.values(probingStates.value).filter((state) => state === 'queued').length,
  )
  const probeProgressPercent = computed(() =>
    probingTotal.value > 0 ? Math.min(100, Math.round((probingCompleted.value / probingTotal.value) * 100)) : 0,
  )
  const selectableProbeIds = computed(() => selectedIds.value.filter((id) => !probingStates.value[id]))

  /** 旧版非持久化探测回退队列状态（仅在单元测试未注入 startModelTestRun 时启用）。 */
  const pendingQueue: ProbeQueueJob[] = []
  const activeControllers = new Map<string, AbortController>()
  let activeWorkerCount = 0
  let stopRequested = false
  let batchAvailableCount = 0
  let batchToolSupportedCount = 0
  let batchErrorCount = 0
  let lastSingleProbeMessage = ''

  /** 本地流观察器句柄：卸载时仅中止本地观察连接，绝不取消后台探测任务。 */
  let observerAbort: AbortController | null = null
  let observingRunId: string | null = null
  let observerGeneration = 0

  function getObservingRunId(): string | null {
    return observingRunId
  }

  function mergeProbeResults(updatedList: ModelProfile[], opts: { appendMissing?: boolean } = {}): void {
    if (!updatedList.length) return
    models.value = mergeModelProfiles(models.value, updatedList, opts)
  }

  function resetLiveViewState(): void {
    liveRunning.value = false
    liveStage.value = 'idle'
    currentRound.value = 0
    totalRounds.value = 1
    completedRounds.value = 0
    cooldownRemainingMs.value = null
    probingStates.value = {}
    probingChecks.value = {}
    probingCompleted.value = 0
    probingTotal.value = 0
  }

  function detachLocalObserver(): void {
    observerGeneration += 1
    if (observerAbort) {
      observerAbort.abort()
      observerAbort = null
    }
    observingRunId = null
    liveRunning.value = false
  }

  function probingStateOf(modelId: string): ModelProbeQueueState | null {
    return probingStates.value[modelId] ?? null
  }

  function isModelWaiting(modelId: string): boolean {
    return probingStateOf(modelId) !== null
  }

  function hasQueuedCheck(modelId: string, check: ProbeCheckName): boolean {
    const list = probingChecks.value[modelId]
    return list ? list.includes(check) : checks[check]
  }

  function waitLabelFor(modelId: string): string {
    return probingStateOf(modelId) === 'queued' ? '排队中' : '探测中'
  }

  function clearModelWaiting(modelId: string): void {
    if (modelId in probingStates.value) {
      const nextStates = { ...probingStates.value }
      delete nextStates[modelId]
      probingStates.value = nextStates
    }
    if (modelId in probingChecks.value) {
      const nextChecks = { ...probingChecks.value }
      delete nextChecks[modelId]
      probingChecks.value = nextChecks
    }
  }

  function updateLiveProbingStates(
    currentModels: string[],
    snapshotModels: ModelProfile[],
    completedCases: number,
    totalCases: number,
    checkList: ProbeCheckName[],
  ): void {
    const nextStates: Record<string, ModelProbeQueueState> = {}
    const nextChecks: Record<string, ProbeCheckName[]> = {}
    const activeSet = new Set(currentModels)
    for (const modelId of currentModels) {
      nextStates[modelId] = 'probing'
      nextChecks[modelId] = checkList
    }
    if (completedCases < totalCases) {
      for (const prof of snapshotModels) {
        if (!activeSet.has(prof.id) && prof.availability.source === 'untested') {
          nextStates[prof.id] = 'queued'
          nextChecks[prof.id] = checkList
        }
      }
    }
    probingStates.value = nextStates
    probingChecks.value = nextChecks
  }

  /** 消费后端 ModelTestManager 推送的 progress / cooling_down / done 实时帧。 */
  function applyLiveFrame(runId: string, frame: ModelTestLiveFrame): void {
    if (frame.type === 'heartbeat' || frame.type === 'error') return
    liveStage.value =
      frame.type === 'cooling_down'
        ? 'cooling_down'
        : frame.type === 'done'
          ? 'finished'
          : frame.stage === 'cooling_down'
            ? 'cooling_down'
            : 'executing'
    currentRound.value = frame.current_round ?? currentRound.value
    totalRounds.value = frame.total_rounds || 1
    completedRounds.value = frame.completed_rounds ?? 0
    cooldownMs.value = frame.cooldown_ms ?? 500
    cooldownRemainingMs.value = frame.cooldown_remaining_ms ?? null
    probingCompleted.value = frame.completed_cases ?? 0
    probingTotal.value = frame.total_cases ?? 0

    if (frame.models_snapshot?.length) {
      if (models.value.length > 0 && currentRun.value?.id === runId) {
        mergeProbeResults(frame.models_snapshot, { appendMissing: true })
      } else if (
        models.value.length > 0
        && normalizeOrigin(frame.base_url) === normalizeOrigin(effectiveBaseUrl.value)
      ) {
        mergeProbeResults(frame.models_snapshot, { appendMissing: true })
      } else {
        models.value = [...frame.models_snapshot]
      }
      if (!activeModelId.value) {
        activeModelId.value = models.value[0]?.id ?? null
      }
    }

    const runChecks = currentRun.value?.checks?.length ? currentRun.value.checks : enabledChecks.value
    if (frame.type === 'done') {
      probingStates.value = {}
      probingChecks.value = {}
      if (frame.run) {
        onApplyRunDetail(frame.run, { preserveDiscoveredList: true })
      } else if (currentRun.value && currentRun.value.id === runId) {
        currentRun.value = {
          ...currentRun.value,
          status: frame.status,
          completed_rounds: frame.completed_rounds,
          summary: frame.summary,
          summary_text: frame.summary_text,
          error_message: frame.error_message,
          models_snapshot: frame.models_snapshot ?? currentRun.value.models_snapshot,
          sub_cases: appendUniqueSubCases(currentRun.value.sub_cases ?? [], frame.new_sub_cases),
        }
      }
    } else {
      updateLiveProbingStates(
        frame.current_models ?? [],
        frame.models_snapshot ?? [],
        frame.completed_cases ?? 0,
        frame.total_cases ?? 0,
        runChecks,
      )
      if (currentRun.value && currentRun.value.id === runId) {
        currentRun.value = {
          ...currentRun.value,
          title: frame.title ?? currentRun.value.title,
          status: frame.status,
          resolved_protocol: frame.resolved_protocol ?? currentRun.value.resolved_protocol,
          total_rounds: frame.total_rounds || currentRun.value.total_rounds,
          completed_rounds: frame.completed_rounds ?? currentRun.value.completed_rounds,
          cooldown_ms: frame.cooldown_ms ?? currentRun.value.cooldown_ms,
          summary: frame.summary ?? currentRun.value.summary,
          summary_text: frame.summary_text ?? currentRun.value.summary_text,
          error_message: frame.error_message ?? currentRun.value.error_message,
          models_snapshot: frame.models_snapshot ?? currentRun.value.models_snapshot,
          sub_cases: appendUniqueSubCases(currentRun.value.sub_cases ?? [], frame.new_sub_cases),
        }
      } else {
        const nowIso = new Date().toISOString()
        currentRun.value = {
          id: runId,
          title: frame.title,
          source: frame.source,
          badge: frame.badge,
          status: frame.status,
          error_message: frame.error_message,
          base_url: frame.base_url,
          protocol: frame.protocol,
          resolved_protocol: frame.resolved_protocol,
          used_saved_key: reuseSavedKeyActive.value,
          has_custom_api_key: Boolean(form.apiKey.trim()),
          timeout_seconds: effectiveTimeoutSeconds.value,
          concurrency: effectiveConcurrency.value,
          checks: [...runChecks],
          target_models: (frame.models_snapshot ?? []).map((item) => item.id),
          cooldown_ms: frame.cooldown_ms ?? 500,
          total_rounds: frame.total_rounds || 1,
          completed_rounds: frame.completed_rounds ?? 0,
          sub_case_count: frame.new_sub_cases?.length ?? 0,
          summary: frame.summary,
          summary_text: frame.summary_text,
          started_at: nowIso,
          finished_at: null,
          created_at: nowIso,
          updated_at: nowIso,
          discover_meta: null,
          models_snapshot: [...(frame.models_snapshot ?? [])],
          rounds: [],
          sub_cases: [...(frame.new_sub_cases ?? [])],
        }
      }
    }
    onSyncToStore()
  }

  /** 订阅后台持久化模型探测流；客户端断开仅关闭观察连接，绝不取消后台任务。 */
  async function attachRunObserver(runId: string, opts: { notifyCompletion?: boolean } = {}): Promise<void> {
    if (isUnmounted() || typeof followModelTestRun !== 'function' || !runId) return
    detachLocalObserver()
    const generation = ++observerGeneration
    const controller = typeof AbortController === 'function' ? new AbortController() : undefined
    observerAbort = controller ?? null
    observingRunId = runId

    liveRunning.value = true
    activeRunId.value = runId
    activeHistoryId.value = runId
    workbenchRuns?.setActiveRun('model_testing', runId)
    workbenchRuns?.setActiveHistory('model_testing', runId)
    onSyncToStore()

    try {
      const doneFrame = await followModelTestRun(runId, controller?.signal, (frame) => {
        if (isUnmounted() || generation !== observerGeneration || controller?.signal.aborted) return
        applyLiveFrame(runId, frame)
      })
      if (isUnmounted() || generation !== observerGeneration || controller?.signal.aborted) return

      liveRunning.value = false
      liveStage.value = 'finished'
      probingStates.value = {}
      probingChecks.value = {}
      if (activeRunId.value === runId) {
        activeRunId.value = null
        workbenchRuns?.setActiveRun('model_testing', null)
      }
      if (doneFrame?.run) {
        onApplyRunDetail(doneFrame.run, { preserveDiscoveredList: true })
      } else if (typeof getModelTestRun === 'function') {
        try {
          const fresh = await getModelTestRun(runId)
          if (!isUnmounted() && generation === observerGeneration) {
            onApplyRunDetail(fresh, { preserveDiscoveredList: true })
          }
        } catch {
          // 保留已收到的最终帧快照。
        }
      }
      await onLoadHistory()
      if (opts.notifyCompletion && !isUnmounted()) {
        const status = doneFrame?.status ?? currentRun.value?.status
        const message = doneFrame?.summary_text ?? currentRun.value?.summary_text ?? ''
        if (status === 'cancelled') {
          toast.push('info', '已停止模型探测', message || undefined)
        } else if (status === 'error') {
          toast.push('danger', '模型探测异常结束', doneFrame?.error_message ?? message)
        } else if (message) {
          toast.push('success', message)
        }
      }
    } catch (error) {
      if (isUnmounted() || generation !== observerGeneration || controller?.signal.aborted) return
      liveRunning.value = false
      probingStates.value = {}
      probingChecks.value = {}
      if (activeRunId.value === runId) {
        activeRunId.value = null
        workbenchRuns?.setActiveRun('model_testing', null)
      }
      toast.push('danger', '模型探测进度流中断', describeError(error))
      await onLoadHistory()
    } finally {
      if (observerAbort === controller) {
        observerAbort = null
        observingRunId = null
      }
      onSyncToStore()
    }
  }

  function finalizeQueueSessionIfDrained(silent = false): void {
    if (activeWorkerCount > 0 || pendingQueue.length > 0) return
    const wasStopped = stopRequested
    const total = probingTotal.value
    const completed = probingCompleted.value
    const available = batchAvailableCount
    const toolSupported = batchToolSupportedCount
    const errors = batchErrorCount
    const singleMessage = lastSingleProbeMessage
    stopRequested = false

    if (silent || total <= 0) return
    if (wasStopped) {
      toast.push('info', '已停止模型探测', `保留已完成 ${completed} / ${total} 个模型的结果`)
      return
    }
    if (completed > 0) {
      if (total === 1 && singleMessage) {
        toast.push('success', singleMessage)
      } else {
        const errorHint = errors > 0 ? `，失败 ${errors} 个` : ''
        toast.push(
          'success',
          `已完成 ${completed} 个模型探测：可用 ${available} 个，支持工具调用 ${toolSupported} 个${errorHint}`,
        )
      }
    }
  }

  /** 显式停止正在进行的模型探测：持久化模式下调用后端 cancelModelTestRun，绝不在切页卸载时隐式调用。 */
  async function stopProbing(silent = false): Promise<void> {
    if (hasPersistentRunApi && activeRunId.value) {
      if (cancellingRun.value) return
      const targetId = activeRunId.value
      cancellingRun.value = true
      try {
        const cancelled = typeof cancelModelTestRun === 'function' ? await cancelModelTestRun(targetId) : null
        detachLocalObserver()
        probingStates.value = {}
        probingChecks.value = {}
        activeRunId.value = null
        liveStage.value = 'finished'
        workbenchRuns?.setActiveRun('model_testing', null)
        if (cancelled) {
          onApplyRunDetail(cancelled, { preserveDiscoveredList: true })
        }
        await onLoadHistory()
        if (!silent) {
          toast.push('info', '已停止模型探测', cancelled?.summary_text ?? undefined)
        }
      } catch (error) {
        if (!silent) {
          toast.push('danger', '停止探测失败', describeError(error))
        }
      } finally {
        cancellingRun.value = false
        onSyncToStore()
      }
      return
    }

    if (!probing.value && !pendingQueue.length && activeWorkerCount === 0) return
    stopRequested = true
    while (pendingQueue.length > 0) {
      const queued = pendingQueue.shift()
      if (!queued) continue
      clearModelWaiting(queued.modelId)
      queued.resolve()
    }
    for (const controller of activeControllers.values()) {
      controller.abort()
    }
    if (activeWorkerCount === 0) {
      probingStates.value = {}
      probingChecks.value = {}
      finalizeQueueSessionIfDrained(silent)
    }
  }

  async function consumeProbeJob(job: ProbeQueueJob): Promise<void> {
    const controller = typeof AbortController === 'function' ? new AbortController() : undefined
    if (controller) {
      activeControllers.set(job.modelId, controller)
    }
    const requestBody = {
      ...job.payload,
      models: [job.modelId],
      concurrency: 1,
    }
    let appliedModel: ModelProfile | null = null
    const applyModelResult = (profile: ModelProfile) => {
      appliedModel = profile
      mergeProbeResults([profile])
      if (!activeModelId.value) {
        activeModelId.value = profile.id
      }
    }
    try {
      const streamProbe = typeof probeProviderModelsStream === 'function' ? probeProviderModelsStream : null
      if (streamProbe) {
        const result = await streamProbe(
          requestBody,
          (frame: ModelProbeStreamFrame) => {
            if (frame.type === 'model_start') {
              if (probingStates.value[frame.model_id]) {
                probingStates.value = { ...probingStates.value, [frame.model_id]: 'probing' }
              }
            } else if (frame.type === 'model_result') {
              applyModelResult(frame.model)
            }
          },
          controller?.signal,
        )
        if (!appliedModel && result.results.length) {
          applyModelResult(result.results[0])
        }
        if (result.message) {
          lastSingleProbeMessage = result.message
        }
      } else {
        const result = await probeProviderModels(requestBody)
        if (result.results.length) {
          applyModelResult(result.results[0])
        }
        if (result.message) {
          lastSingleProbeMessage = result.message
        }
      }
      probingCompleted.value += 1
      if (appliedModel) {
        if ((appliedModel as ModelProfile).availability.status === 'available') {
          batchAvailableCount += 1
        }
        if ((appliedModel as ModelProfile).tool_calling.status === 'supported') {
          batchToolSupportedCount += 1
        }
      }
    } catch (error) {
      if (!controller?.signal.aborted && !stopRequested) {
        batchErrorCount += 1
        toast.push('danger', `模型 ${job.modelId} 探测失败`, describeError(error))
      }
    } finally {
      if (controller && activeControllers.get(job.modelId) === controller) {
        activeControllers.delete(job.modelId)
      }
      clearModelWaiting(job.modelId)
      activeWorkerCount = Math.max(0, activeWorkerCount - 1)
      job.resolve()
      pumpProbeQueue()
      finalizeQueueSessionIfDrained()
    }
  }

  function pumpProbeQueue(): void {
    if (stopRequested) return
    while (activeWorkerCount < QUEUE_CONCURRENCY && pendingQueue.length > 0) {
      const nextJob = pendingQueue.shift()
      if (!nextJob) break
      probingStates.value = { ...probingStates.value, [nextJob.modelId]: 'probing' }
      activeWorkerCount += 1
      void consumeProbeJob(nextJob)
    }
  }

  /** 启动持久化后台模型探测任务（或兼容旧单测环境回退到流式队列）。 */
  async function runProbe(targetIds: string[]): Promise<void> {
    if (isReadOnlyReplay.value) return
    if (!targetIds.length) return
    if (!enabledChecks.value.length) {
      toast.push('warning', '请至少勾选一项探测能力')
      return
    }

    if (hasPersistentRunApi) {
      if (liveRunning.value) {
        toast.push('info', '当前已有探测任务正在后台执行', '可等待完成或点击「停止」后再发起新探测')
        return
      }
      const freshIds = Array.from(new Set(targetIds.map((id) => id.trim()).filter(Boolean))).slice(0, 100)
      if (!freshIds.length) return

      const snapshotChecks = [...enabledChecks.value]
      const profileMap = new Map(models.value.map((item) => [item.id, item]))
      const discoveredProfiles = freshIds
        .map((id) => profileMap.get(id))
        .filter((item): item is ModelProfile => Boolean(item))

      onExitReadonlyReplay()
      const startGen = ++observerGeneration
      liveRunning.value = true
      liveStage.value = 'executing'
      currentRound.value = 1
      totalRounds.value = 1
      completedRounds.value = 0
      cooldownMs.value = effectiveCooldownMs.value
      cooldownRemainingMs.value = null
      probingCompleted.value = 0
      probingTotal.value = freshIds.length
      const initialStates: Record<string, ModelProbeQueueState> = {}
      const initialChecks: Record<string, ProbeCheckName[]> = {}
      for (const id of freshIds) {
        initialStates[id] = 'queued'
        initialChecks[id] = snapshotChecks
      }
      probingStates.value = initialStates
      probingChecks.value = initialChecks

      try {
        const created = await startModelTestRun({
          base_url: effectiveBaseUrl.value || undefined,
          api_key: form.apiKey.trim() || undefined,
          use_saved_key: reuseSavedKeyActive.value,
          protocol: form.protocol,
          models: freshIds,
          checks: snapshotChecks,
          timeout_seconds: Math.min(120, Math.max(3, effectiveTimeoutSeconds.value)),
          concurrency: Math.min(10, Math.max(1, effectiveConcurrency.value)),
          cooldown_ms: effectiveCooldownMs.value,
          rounds: 1,
          discover_meta: discoverMeta.value ? { ...discoverMeta.value } : null,
          discovered_profiles: discoveredProfiles.length ? discoveredProfiles : null,
        })
        if (isUnmounted()) {
          activeRunId.value = created.id
          activeHistoryId.value = created.id
          currentRun.value = created
          workbenchRuns?.setActiveRun('model_testing', created.id)
          workbenchRuns?.setActiveHistory('model_testing', created.id)
          onSyncToStore()
          return
        }
        if (startGen !== observerGeneration) {
          void onLoadHistory()
          return
        }
        activeRunId.value = created.id
        activeHistoryId.value = created.id
        currentRun.value = created
        workbenchRuns?.setActiveRun('model_testing', created.id)
        workbenchRuns?.setActiveHistory('model_testing', created.id)
        onSyncToStore()
        void onLoadHistory()
        await attachRunObserver(created.id, { notifyCompletion: true })
      } catch (error) {
        if (isUnmounted() || startGen !== observerGeneration) return
        liveRunning.value = false
        liveStage.value = 'idle'
        probingStates.value = {}
        probingChecks.value = {}
        toast.push('danger', '启动模型探测失败', describeError(error))
        onSyncToStore()
      }
      return
    }

    const freshIds = Array.from(new Set(targetIds.map((id) => id.trim()).filter(Boolean)))
      .filter((id) => !probingStates.value[id])
      .slice(0, 30)
    if (!freshIds.length) return

    if (activeWorkerCount === 0 && pendingQueue.length === 0) {
      stopRequested = false
      probingCompleted.value = 0
      probingTotal.value = 0
      batchAvailableCount = 0
      batchToolSupportedCount = 0
      batchErrorCount = 0
      lastSingleProbeMessage = ''
    }

    const snapshotChecks = [...enabledChecks.value]
    const payload = {
      base_url: effectiveBaseUrl.value,
      api_key: form.apiKey.trim() || undefined,
      use_saved_key: reuseSavedKeyActive.value,
      protocol: form.protocol,
      checks: snapshotChecks,
      timeout_seconds: form.timeoutSeconds,
    }

    const nextStates = { ...probingStates.value }
    const nextChecks = { ...probingChecks.value }
    const jobPromises: Promise<void>[] = []

    for (const modelId of freshIds) {
      nextStates[modelId] = 'queued'
      nextChecks[modelId] = snapshotChecks
      jobPromises.push(
        new Promise<void>((resolve) => {
          pendingQueue.push({ modelId, payload, resolve })
        }),
      )
    }

    probingStates.value = nextStates
    probingChecks.value = nextChecks
    probingTotal.value += freshIds.length
    pumpProbeQueue()
    await Promise.all(jobPromises)
  }

  /** 切页卸载时仅中止本地流观察器与兼容回退请求，绝不调用 stopProbing 或 cancelModelTestRun。 */
  function abortLocalOnUnmount(): void {
    if (observerAbort) {
      observerAbort.abort()
      observerAbort = null
    }
    observingRunId = null
    for (const controller of activeControllers.values()) {
      controller.abort()
    }
    activeControllers.clear()
  }

  return {
    hasPersistentRunApi,
    liveRunning,
    liveStage,
    currentRound,
    totalRounds,
    completedRounds,
    cooldownMs,
    cooldownRemainingMs,
    cancellingRun,
    probingStates,
    probingChecks,
    probingCompleted,
    probingTotal,
    probing,
    activeProbingCount,
    queuedProbingCount,
    probeProgressPercent,
    selectableProbeIds,
    probingStateOf,
    isModelWaiting,
    hasQueuedCheck,
    waitLabelFor,
    mergeProbeResults,
    resetLiveViewState,
    getObservingRunId,
    detachLocalObserver,
    attachRunObserver,
    runProbe,
    stopProbing,
    abortLocalOnUnmount,
  }
}
