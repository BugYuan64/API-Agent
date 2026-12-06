/** 接口测试执行组合式函数：管理请求发送、持久化后台运行流订阅、跨页重连、旧接口降级与显式取消。 */
import { ref, type ComputedRef, type Ref } from 'vue'
import { ApiError, describeError } from '@/api/client'
import {
  cancelConsoleRun,
  followConsoleRun,
  getActiveConsoleRuns,
  readConsoleHistory,
  sendConsoleRequest,
  startConsoleRun,
} from '@/api/endpoints'
import type {
  ConsoleHistoryDetail,
  ConsoleRequestInput,
  ConsoleResult,
  ConsoleRunSummary,
  ConsoleSseEvent,
  ConsoleSubCase,
} from '@/api/types'
import {
  buildConsoleRunHint,
  isApiStatus,
  mergeConsoleProgressFrame,
  type ConsoleRequestForm,
} from '@/lib/consoleHelpers'
import { presentManagementError, presentResult, type ResultPresentation } from '@/lib/results'
import { consoleSettings } from '@/lib/testSettings'
import type { ConsoleDetailRequest, ConsoleTab, useConsoleWorkbenchStore } from '@/stores/consoleWorkbench'
import { useToastStore } from '@/stores/toasts'
import type { useWorkbenchRunsStore } from '@/stores/workbenchRuns'

export interface ConsoleExecutionHooks {
  isReadOnlyReplay: () => boolean
  isRestoringHistory: () => boolean
  getActiveHistoryId: () => string | null
  setActiveHistoryId: (id: string | null) => void
  setActiveDetail: (detail: ConsoleHistoryDetail | null) => void
  loadHistory: () => Promise<void>
  applyHistoryDetail: (
    record: ConsoleHistoryDetail,
    options?: { silent?: boolean; preserveForm?: boolean },
  ) => void
  syncStoreState: () => void
}

export interface UseConsoleExecutionOptions {
  form: ConsoleRequestForm
  urlPrefix: Ref<string>
  effectiveUrl: Ref<string>
  activeHeaders: ComputedRef<Record<string, string>>
  tab: Ref<ConsoleTab>
  workbenchRuns: ReturnType<typeof useWorkbenchRunsStore> | null
  consoleStore: ReturnType<typeof useConsoleWorkbenchStore> | null
  hooks: ConsoleExecutionHooks
}

export interface ConsoleExecutionController {
  sending: Ref<boolean>
  cancellingRun: Ref<boolean>
  result: Ref<ConsoleResult | null>
  liveEvents: Ref<ConsoleSseEvent[] | null>
  responseCleared: Ref<boolean>
  detailRequest: Ref<ConsoleDetailRequest | null>
  localFailure: Ref<ResultPresentation | null>
  activeRunId: Ref<string | null>
  activeRunProgress: Ref<ConsoleRunSummary | null>
  liveSubCases: Ref<ConsoleSubCase[]>
  getFollowingRunId: () => string | null
  bumpSendGeneration: () => void
  abortLocalRequest: () => void
  detachBackgroundObserver: () => void
  attachToBackgroundRun: (
    runId: string,
    hint?: Partial<ConsoleRunSummary> | null,
    options?: { isReconnect?: boolean; controller?: AbortController },
  ) => Promise<void>
  send: () => Promise<void>
  stopActiveRun: () => Promise<void>
  reconnectActiveConsoleRun: () => Promise<void>
  clearResponse: () => void
  markUnmounted: () => void
  abortLocalObservers: () => void
}

/** 封装控制台请求发送与后台持久化运行生命周期；卸载时仅中止本地观察器，绝不取消后端运行。 */
export function useConsoleExecution(options: UseConsoleExecutionOptions): ConsoleExecutionController {
  const { form, urlPrefix, effectiveUrl, activeHeaders, tab, workbenchRuns, consoleStore, hooks } = options

  const sending = ref(false)
  const cancellingRun = ref(false)
  const result = ref<ConsoleResult | null>(null)
  const liveEvents = ref<ConsoleSseEvent[] | null>(null)
  const responseCleared = ref(false)
  const detailRequest = ref<ConsoleDetailRequest | null>(null)
  /** 页面管理链路失败仅保留本地提示，不写入目标结果或历史。 */
  const localFailure = ref<ResultPresentation | null>(null)
  const activeRunId = ref<string | null>(null)
  const activeRunProgress = ref<ConsoleRunSummary | null>(null)
  const liveSubCases = ref<ConsoleSubCase[]>([])

  let activeRequest: AbortController | undefined
  let observerAbort: AbortController | null = null
  let reconnectAbort: AbortController | null = null
  let followingRunId: string | null = null
  let sendGeneration = 0
  let unmounted = false

  function hasPersistentConsoleApi(): boolean {
    return typeof startConsoleRun === 'function' && typeof followConsoleRun === 'function'
  }

  function upsertLiveSubCase(subCase: ConsoleSubCase): void {
    const existingIndex = liveSubCases.value.findIndex((item) => item.id === subCase.id)
    if (existingIndex >= 0) {
      const next = liveSubCases.value.slice()
      next[existingIndex] = subCase
      liveSubCases.value = next
    } else {
      liveSubCases.value = [...liveSubCases.value, subCase]
    }
  }

  function getFollowingRunId(): string | null {
    return followingRunId
  }

  function bumpSendGeneration(): void {
    sendGeneration++
    reconnectAbort?.abort()
    reconnectAbort = null
  }

  function abortLocalRequest(): void {
    activeRequest?.abort()
    activeRequest = undefined
  }

  /** 仅中止本地后台运行观察流，绝不取消后端正在执行的任务。 */
  function detachBackgroundObserver(): void {
    if (observerAbort) {
      observerAbort.abort()
      observerAbort = null
    }
    followingRunId = null
    cancellingRun.value = false
    if (sending.value && !activeRequest) {
      sending.value = false
    }
  }

  /** 订阅后台运行的实时进度流（支持手动持久化请求、AI 多轮套件及跨页切回重连）。 */
  async function attachToBackgroundRun(
    runId: string,
    hint?: Partial<ConsoleRunSummary> | null,
    attachOptions: { isReconnect?: boolean; controller?: AbortController } = {},
  ): Promise<void> {
    if (typeof followConsoleRun !== 'function' || !runId || unmounted) return
    if (followingRunId === runId && observerAbort && !observerAbort.signal.aborted) return

    if (observerAbort) observerAbort.abort()
    const controller = attachOptions.controller ?? new AbortController()
    observerAbort = controller
    followingRunId = runId
    activeRunId.value = runId
    sending.value = true
    cancellingRun.value = false
    workbenchRuns?.setActiveRun('console', runId)

    if (hint) {
      activeRunProgress.value = buildConsoleRunHint(
        runId,
        hint,
        { method: form.method, url: form.url, cooldownMs: consoleSettings.cooldownMs },
        activeRunProgress.value,
      )
    }
    consoleStore?.setActiveRun(runId, activeRunProgress.value)

    try {
      const terminal = await followConsoleRun(runId, controller.signal, (frame) => {
        if (controller.signal.aborted || unmounted || observerAbort !== controller) return
        if (frame.type === 'sse_start') {
          if (!responseCleared.value && !hooks.isReadOnlyReplay()) {
            liveEvents.value = []
          }
          return
        }
        if (frame.type === 'sse_event') {
          if (!responseCleared.value && !hooks.isReadOnlyReplay()) {
            const events = (liveEvents.value ??= [])
            events.push(frame.event)
          }
          return
        }
        if (frame.type === 'progress' || frame.type === 'cooling_down' || frame.type === 'case_done') {
          if (frame.type === 'case_done') {
            upsertLiveSubCase(frame.case)
          }
          activeRunProgress.value = mergeConsoleProgressFrame(
            runId,
            frame,
            activeRunProgress.value,
            { method: form.method, url: form.url, cooldownMs: consoleSettings.cooldownMs },
          )
        }
      })

      if (controller.signal.aborted || unmounted || observerAbort !== controller) return

      activeRunId.value = null
      activeRunProgress.value = null
      workbenchRuns?.setActiveRun('console', null)
      consoleStore?.setActiveRun(null)

      if (terminal.type === 'result') {
        const completed = terminal.result
        if (completed.history_id) {
          hooks.setActiveHistoryId(completed.history_id)
          workbenchRuns?.setActiveHistory('console', completed.history_id)
        }
        if (!responseCleared.value && !hooks.isReadOnlyReplay()) {
          result.value = completed
          if (completed.ok) {
            liveEvents.value = null
            if (!completed.response?.sse) tab.value = 'body'
          } else {
            const feedback = presentResult(completed)
            useToastStore().push(feedback.tone === 'warning' ? 'warning' : 'danger', feedback.title, feedback.message)
          }
        }
      } else if (terminal.type === 'done') {
        const detail =
          terminal.record ??
          (typeof readConsoleHistory === 'function'
            ? await readConsoleHistory(runId, controller.signal).catch(() => null)
            : null)
        if (controller.signal.aborted || unmounted || observerAbort !== controller) return
        if (detail) {
          hooks.setActiveDetail(detail)
          if (detail.sub_cases?.length) {
            liveSubCases.value = detail.sub_cases.slice()
          }
          const currentHistoryId = hooks.getActiveHistoryId()
          if (
            !responseCleared.value &&
            !hooks.isReadOnlyReplay() &&
            (!currentHistoryId || currentHistoryId === runId)
          ) {
            hooks.setActiveHistoryId(detail.id)
            workbenchRuns?.setActiveHistory('console', detail.id)
            hooks.applyHistoryDetail(detail, {
              silent: true,
              preserveForm: detail.source !== 'ai' && !attachOptions.isReconnect,
            })
          }
        }
      }

      await hooks.loadHistory()
      hooks.syncStoreState()
    } catch (error) {
      if (controller.signal.aborted || unmounted || observerAbort !== controller) return
      activeRunId.value = null
      activeRunProgress.value = null
      workbenchRuns?.setActiveRun('console', null)
      consoleStore?.setActiveRun(null)
      if (attachOptions.isReconnect && isApiStatus(error, [404])) {
        await hooks.loadHistory()
        return
      }
      if (!responseCleared.value) {
        localFailure.value = presentManagementError(
          error instanceof ApiError ? error.code : '',
          error instanceof ApiError ? error.status : 0,
        )
        useToastStore().push(
          localFailure.value.tone === 'neutral' ? 'info' : localFailure.value.tone,
          localFailure.value.title,
          describeError(error),
        )
      }
    } finally {
      if (observerAbort === controller) {
        observerAbort = null
        followingRunId = null
        sending.value = false
        cancellingRun.value = false
        hooks.syncStoreState()
      }
    }
  }

  /** 兼容旧版或单测桩的即时 NDJSON 发送路径（服务端同样由 ConsoleRunManager 承载）。 */
  async function sendViaLiveRequest(
    payload: ConsoleRequestInput,
    controller: AbortController,
    generation: number,
  ): Promise<void> {
    try {
      const completed = await sendConsoleRequest(
        payload,
        (frame) => {
          if (controller.signal.aborted || activeRequest !== controller || responseCleared.value) return
          const events = (liveEvents.value ??= [])
          if (frame.type === 'sse_event') events.push(frame.event)
        },
        controller.signal,
      )
      if (controller.signal.aborted || generation !== sendGeneration) return
      if (activeRequest === controller && completed.history_id) {
        hooks.setActiveHistoryId(completed.history_id)
        workbenchRuns?.setActiveHistory('console', completed.history_id)
      }
      if (activeRequest === controller && !responseCleared.value) {
        result.value = completed
        if (completed.ok) {
          liveEvents.value = null
          if (!completed.response?.sse) tab.value = 'body'
        } else {
          const feedback = presentResult(completed)
          useToastStore().push(feedback.tone === 'warning' ? 'warning' : 'danger', feedback.title, feedback.message)
        }
      }
      await hooks.loadHistory()
      hooks.syncStoreState()
    } catch (error) {
      if (controller.signal.aborted || activeRequest !== controller || responseCleared.value) return
      localFailure.value = presentManagementError(
        error instanceof ApiError ? error.code : '',
        error instanceof ApiError ? error.status : 0,
      )
      useToastStore().push(
        localFailure.value.tone === 'neutral' ? 'info' : localFailure.value.tone,
        localFailure.value.title,
        describeError(error),
      )
    } finally {
      if (activeRequest === controller) {
        activeRequest = undefined
        sending.value = false
        hooks.syncStoreState()
      }
    }
  }

  /** 用当前全局设置发送表单请求，优先走持久化运行接口，不可用或 404/405 时降级至旧版即时发送。 */
  async function send(): Promise<void> {
    if (hooks.isReadOnlyReplay() || sending.value || hooks.isRestoringHistory()) return
    const url = effectiveUrl.value
    if (!url) {
      useToastStore().push('warning', urlPrefix.value ? '请填写有效的 URL 后缀' : '请先填写请求地址')
      return
    }
    const generation = ++sendGeneration
    sending.value = true
    responseCleared.value = false
    const controller = new AbortController()
    activeRequest = controller
    result.value = null
    liveEvents.value = null
    localFailure.value = null
    hooks.setActiveDetail(null)
    liveSubCases.value = []

    const payload: ConsoleRequestInput = {
      method: form.method,
      url,
      headers: { ...activeHeaders.value },
      body_mode: form.bodyMode,
      body: form.bodyMode === 'none' ? null : form.body,
      timeout_ms: consoleSettings.timeoutMs,
      sse_max_events: consoleSettings.sseMaxEvents,
      sse_duration_ms: consoleSettings.sseDurationMs,
      follow_redirects: consoleSettings.followRedirects,
    }
    detailRequest.value = payload

    if (!hasPersistentConsoleApi()) {
      await sendViaLiveRequest(payload, controller, generation)
      return
    }

    try {
      const summary = await startConsoleRun(payload)
      if (unmounted) {
        // 切页卸载期间启动请求刚好返回：保存后台运行句柄，保障切回或查看历史时可见且可续接。
        if (generation === sendGeneration) {
          workbenchRuns?.setActiveRun('console', summary.id)
          workbenchRuns?.setActiveHistory('console', summary.id)
          consoleStore?.setActiveRun(summary.id, summary)
          consoleStore?.setActiveHistory(summary.id)
        }
        return
      }
      if (controller.signal.aborted || generation !== sendGeneration) {
        if (activeRequest === controller) {
          activeRequest = undefined
          sending.value = false
          hooks.syncStoreState()
        }
        void hooks.loadHistory()
        return
      }
      activeRequest = undefined
      activeRunId.value = summary.id
      activeRunProgress.value = summary
      hooks.setActiveHistoryId(summary.id)
      workbenchRuns?.setActiveRun('console', summary.id)
      workbenchRuns?.setActiveHistory('console', summary.id)
      hooks.syncStoreState()
      void hooks.loadHistory()
      await attachToBackgroundRun(summary.id, summary, { isReconnect: false, controller })
    } catch (error) {
      if (isApiStatus(error, [404, 405])) {
        await sendViaLiveRequest(payload, controller, generation)
        return
      }
      if (activeRequest === controller) {
        activeRequest = undefined
        sending.value = false
        hooks.syncStoreState()
      }
      if (controller.signal.aborted || responseCleared.value || unmounted) return
      localFailure.value = presentManagementError(
        error instanceof ApiError ? error.code : '',
        error instanceof ApiError ? error.status : 0,
      )
      useToastStore().push(
        localFailure.value.tone === 'neutral' ? 'info' : localFailure.value.tone,
        localFailure.value.title,
        describeError(error),
      )
    }
  }

  /** 显式取消当前后台控制台运行，保留已完成子用例并更新历史状态。 */
  async function stopActiveRun(): Promise<void> {
    const runId = activeRunId.value
    if (!runId || cancellingRun.value || typeof cancelConsoleRun !== 'function') return
    cancellingRun.value = true
    try {
      const detail = await cancelConsoleRun(runId)
      if (unmounted) return
      detachBackgroundObserver()
      activeRunId.value = null
      activeRunProgress.value = null
      workbenchRuns?.setActiveRun('console', null)
      consoleStore?.setActiveRun(null)
      if (detail) {
        hooks.setActiveDetail(detail)
        if (detail.sub_cases?.length) liveSubCases.value = detail.sub_cases.slice()
        if (!hooks.isReadOnlyReplay()) {
          hooks.applyHistoryDetail(detail, { silent: true, preserveForm: true })
        }
      }
      await hooks.loadHistory()
      useToastStore().push('info', '已停止后台测试', '已完成的结果已保留到历史记录。')
    } catch (error) {
      useToastStore().push('danger', '停止测试失败', describeError(error))
    } finally {
      cancellingRun.value = false
      hooks.syncStoreState()
    }
  }

  /** 切回本页时查询后台活跃控制台运行并自动续接实时流，若离开期间已结束则回填终态结果。 */
  async function reconnectActiveConsoleRun(): Promise<void> {
    if (unmounted || typeof getActiveConsoleRuns !== 'function') return
    const generation = sendGeneration
    reconnectAbort?.abort()
    const controller = new AbortController()
    reconnectAbort = controller
    const preferredId = workbenchRuns?.activeRunId.console ?? consoleStore?.activeRunId ?? activeRunId.value
    let items: ConsoleRunSummary[] = []
    try {
      const active = await getActiveConsoleRuns()
      items = active.items ?? []
    } catch {
      if (reconnectAbort === controller) reconnectAbort = null
      return
    }
    if (unmounted || controller.signal.aborted || generation !== sendGeneration || sending.value) {
      if (reconnectAbort === controller) reconnectAbort = null
      return
    }

    const matched =
      (preferredId ? items.find((item) => item.id === preferredId) : undefined) ?? items[0]
    if (matched) {
      if (reconnectAbort === controller) reconnectAbort = null
      activeRunId.value = matched.id
      activeRunProgress.value = matched
      const currentHistoryId = hooks.getActiveHistoryId()
      if (!currentHistoryId || currentHistoryId === matched.id) {
        hooks.setActiveHistoryId(matched.id)
        workbenchRuns?.setActiveHistory('console', matched.id)
      }
      if (typeof followConsoleRun === 'function') {
        void attachToBackgroundRun(matched.id, matched, { isReconnect: true })
      }
      return
    }

    if (preferredId) {
      activeRunId.value = null
      activeRunProgress.value = null
      workbenchRuns?.setActiveRun('console', null)
      consoleStore?.setActiveRun(null)
      await hooks.loadHistory()
      if (unmounted || controller.signal.aborted || generation !== sendGeneration) {
        if (reconnectAbort === controller) reconnectAbort = null
        return
      }
      if (!hooks.isReadOnlyReplay() && typeof readConsoleHistory === 'function') {
        try {
          const detail = await readConsoleHistory(preferredId, controller.signal)
          if (!unmounted && !controller.signal.aborted && generation === sendGeneration && !hooks.isReadOnlyReplay()) {
            hooks.applyHistoryDetail(detail, { silent: true, preserveForm: detail.source !== 'ai' })
          }
        } catch {
          // 已完成记录若已被清理则静默跳过。
        }
      }
    }
    if (reconnectAbort === controller) reconnectAbort = null
  }

  /** 清除当前响应显示，同时允许在途请求继续完成并写入历史。 */
  function clearResponse(): void {
    responseCleared.value = true
    detailRequest.value = null
    result.value = null
    liveEvents.value = null
    localFailure.value = null
    consoleStore?.clearResponse()
  }

  function markUnmounted(): void {
    unmounted = true
  }

  /** 仅中止本地请求和后台流观察器，绝不调用 cancelConsoleRun。 */
  function abortLocalObservers(): void {
    activeRequest?.abort()
    activeRequest = undefined
    if (reconnectAbort) {
      reconnectAbort.abort()
      reconnectAbort = null
    }
    if (observerAbort) {
      observerAbort.abort()
      observerAbort = null
    }
    followingRunId = null
  }

  return {
    sending,
    cancellingRun,
    result,
    liveEvents,
    responseCleared,
    detailRequest,
    localFailure,
    activeRunId,
    activeRunProgress,
    liveSubCases,
    getFollowingRunId,
    bumpSendGeneration,
    abortLocalRequest,
    detachBackgroundObserver,
    attachToBackgroundRun,
    send,
    stopActiveRun,
    reconnectActiveConsoleRun,
    clearResponse,
    markUnmounted,
    abortLocalObservers,
  }
}
