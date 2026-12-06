/** 接口测试历史与回放组合式函数：管理历史加载/回填/删除、AI 子用例只读回放锁定、跨页状态快照同步以及再次/新建测试重置。 */
import { computed, ref, type ComputedRef, type Ref } from 'vue'
import { describeError } from '@/api/client'
import {
  deleteConsoleHistory,
  followConsoleRun,
  getConsoleSubCase,
  listConsoleHistory,
  readConsoleHistory,
} from '@/api/endpoints'
import type {
  AssistantRunBoundPayload,
  CaseLinkBlock,
  ConsoleHistory,
  ConsoleHistoryDetail,
  ConsoleSubCase,
  PageScope,
} from '@/api/types'
import type { HistoryEntry } from '@/components/HistoryList.vue'
import type { HeaderRow } from '@/composables/useHeaderRows'
import type { ConsoleExecutionController } from '@/composables/useConsoleExecution'
import { removeTestChat } from '@/lib/chatHistory'
import type { ConsoleSoloPrefill } from '@/lib/soloTestHandoff'
import {
  buildReadonlyStatusBadge,
  historyDetailToConsoleResult,
  mapConsoleHistoryToEntry,
  normalizeBodyMode,
  normalizeHttpMethod,
  subCaseToConsoleResult,
  toHeaderRows,
  toStringRecord,
  type ConsoleBadgeMeta,
  type ConsoleRequestForm,
} from '@/lib/consoleHelpers'
import { consoleSettings } from '@/lib/testSettings'
import type { ConsoleTab, useConsoleWorkbenchStore } from '@/stores/consoleWorkbench'
import { useToastStore } from '@/stores/toasts'
import type { ReadonlyReplayState, useWorkbenchRunsStore } from '@/stores/workbenchRuns'

export interface UseConsoleHistoryReplayOptions {
  form: ConsoleRequestForm
  urlPrefix: Ref<string>
  headerRows: Ref<HeaderRow[]>
  tab: Ref<ConsoleTab>
  workbenchRuns: ReturnType<typeof useWorkbenchRunsStore> | null
  consoleStore: ReturnType<typeof useConsoleWorkbenchStore> | null
  execution: ConsoleExecutionController
}

export interface ConsoleHistoryReplayController {
  history: Ref<ConsoleHistory[]>
  historyLoading: Ref<boolean>
  restoringHistory: Ref<boolean>
  activeHistoryId: Ref<string | null>
  activeDetail: Ref<ConsoleHistoryDetail | null>
  readonlyReplay: Ref<ReadonlyReplayState | null>
  activeSubCase: Ref<ConsoleSubCase | null>
  draftVersion: Ref<number>
  isReadOnlyReplay: ComputedRef<boolean>
  readonlyStatusBadge: ComputedRef<ConsoleBadgeMeta | null>
  suiteCases: ComputedRef<ConsoleSubCase[]>
  historyEntries: ComputedRef<HistoryEntry[]>
  syncStoreState: () => void
  restoreFromStore: () => boolean
  restoreOnMount: () => void
  loadHistory: () => Promise<void>
  applyHistoryDetail: (
    record: ConsoleHistoryDetail,
    options?: { silent?: boolean; preserveForm?: boolean },
  ) => void
  restoreById: (id: string, options?: { silent?: boolean }) => Promise<void>
  applySoloPrefill: (prefill: ConsoleSoloPrefill) => void
  removeHistoryById: (id: string) => void
  selectSubCase: (subCase: ConsoleSubCase) => void
  exitReadonlyReplay: () => void
  handleSelectCase: (block: CaseLinkBlock) => Promise<void>
  handleRunBound: (payload: AssistantRunBoundPayload & { historyId?: string | null }) => Promise<void>
  handleRunCompleted: (payload: { scope: PageScope; historyId: string | null }) => Promise<void>
  retestCurrent: () => void
  newTest: () => void
  markUnmounted: () => void
  abortHistoryReads: () => void
}

/** 编排控制台历史记录读写、AI 套件子用例只读回放、跨页 Pinia 快照恢复与重置动作。 */
export function useConsoleHistoryReplay(
  options: UseConsoleHistoryReplayOptions,
): ConsoleHistoryReplayController {
  const { form, urlPrefix, headerRows, tab, workbenchRuns, consoleStore, execution } = options

  const history = ref<ConsoleHistory[]>([])
  const historyLoading = ref(false)
  const restoringHistory = ref(false)
  const activeHistoryId = ref<string | null>(null)
  const activeDetail = ref<ConsoleHistoryDetail | null>(null)
  const readonlyReplay = ref<ReadonlyReplayState | null>(null)
  const activeSubCase = ref<ConsoleSubCase | null>(null)
  const draftVersion = ref(0)

  let historyRead: AbortController | undefined
  let subCaseRead: AbortController | undefined
  let historyLoadSeq = 0
  let storeRestored = false
  let unmounted = false
  let detachedPollTimer: ReturnType<typeof setTimeout> | null = null
  const DETACHED_POLL_INTERVAL_MS = 2500

  function clearDetachedPollTimer(): void {
    if (detachedPollTimer !== null) {
      clearTimeout(detachedPollTimer)
      detachedPollTimer = null
    }
  }

  /** 当历史列表存在未处于当前流订阅中的后台运行任务时，低频轮询刷新直到终态可见。 */
  function scheduleDetachedPollIfNeeded(): void {
    clearDetachedPollTimer()
    if (unmounted) return
    const following = execution.getFollowingRunId()
    const hasDetachedRunning = history.value.some(
      (item) => (item.status === 'running' || item.status === 'queued') && item.id !== following,
    )
    if (!hasDetachedRunning) return
    detachedPollTimer = setTimeout(() => {
      detachedPollTimer = null
      if (unmounted) return
      void loadHistory()
    }, DETACHED_POLL_INTERVAL_MS)
  }

  const isReadOnlyReplay = computed(() => Boolean(readonlyReplay.value))

  const readonlyStatusBadge = computed(() =>
    buildReadonlyStatusBadge(activeSubCase.value, execution.result.value),
  )

  /** 当前 AI 多轮套件的子用例集合（优先展示运行中实时合并列表，回退已落库详情）。 */
  const suiteCases = computed<ConsoleSubCase[]>(() => {
    if (execution.liveSubCases.value.length > 0) return execution.liveSubCases.value
    return activeDetail.value?.sub_cases ?? []
  })

  /** 把请求记录映射成共享历史列的条目（含 AI 标注徽标与后台运行脉冲态）。 */
  const historyEntries = computed<HistoryEntry[]>(() =>
    history.value.map((record) =>
      mapConsoleHistoryToEntry(record, execution.activeRunId.value, execution.activeRunProgress.value),
    ),
  )

  /** 将工作台草稿、运行句柄、响应和回放状态同步到 Pinia 内存仓库，确保切页返回不丢失。 */
  function syncStoreState(): void {
    if (!consoleStore) return
    consoleStore.saveSnapshot({
      method: form.method,
      url: form.url,
      prefix: urlPrefix.value,
      bodyMode: form.bodyMode,
      body: form.body,
      headers: headerRows.value.map((row) => ({ name: row.name, value: row.value })),
      tab: tab.value,
      activeHistoryId: activeHistoryId.value,
      activeRunId: execution.activeRunId.value,
      activeRunProgress: execution.activeRunProgress.value,
      result: execution.result.value,
      liveEvents: execution.liveEvents.value,
      localFailure: execution.localFailure.value,
      responseCleared: execution.responseCleared.value,
      detailRequest: execution.detailRequest.value,
      activeDetail: activeDetail.value,
      liveSubCases: execution.liveSubCases.value,
      readonlyReplay: readonlyReplay.value,
      activeSubCase: activeSubCase.value,
      draftVersion: draftVersion.value,
    })
  }

  /** 从 Pinia 内存仓库恢复上次离开本页时的表单、响应与只读回放上下文。 */
  function restoreFromStore(): boolean {
    if (!consoleStore?.hydrated) return false
    storeRestored = true
    form.method = consoleStore.form.method
    urlPrefix.value = consoleStore.form.prefix
    form.url = consoleStore.form.url
    form.bodyMode = consoleStore.form.bodyMode
    form.body = consoleStore.form.body
    headerRows.value = consoleStore.headers.length
      ? consoleStore.headers.map((row) => ({ name: row.name, value: row.value }))
      : [{ name: '', value: '' }]
    tab.value = consoleStore.tab
    activeHistoryId.value = consoleStore.activeHistoryId ?? workbenchRuns?.activeHistoryId.console ?? null
    execution.activeRunId.value = consoleStore.activeRunId ?? workbenchRuns?.activeRunId.console ?? null
    execution.activeRunProgress.value = consoleStore.activeRunProgress
      ? { ...consoleStore.activeRunProgress }
      : null
    execution.result.value = consoleStore.result
    execution.liveEvents.value = consoleStore.liveEvents
      ? consoleStore.liveEvents.map((evt) => ({ ...evt }))
      : null
    execution.localFailure.value = consoleStore.localFailure ? { ...consoleStore.localFailure } : null
    execution.responseCleared.value = consoleStore.responseCleared
    execution.detailRequest.value = consoleStore.detailRequest ? { ...consoleStore.detailRequest } : null
    activeDetail.value = consoleStore.activeDetail
    execution.liveSubCases.value = consoleStore.liveSubCases.slice()
    readonlyReplay.value = consoleStore.readonlyReplay
      ? { ...consoleStore.readonlyReplay }
      : workbenchRuns?.readonlyReplay.console
        ? { ...workbenchRuns.readonlyReplay.console }
        : null
    activeSubCase.value = consoleStore.activeSubCase
    draftVersion.value = consoleStore.draftVersion
    return true
  }

  /** 清除只读回放锁定状态并同步共享工作台状态。 */
  function exitReadonlyReplayState(): void {
    readonlyReplay.value = null
    activeSubCase.value = null
    workbenchRuns?.exitReadonlyReplay('console')
    consoleStore?.exitReadonlyReplay()
  }

  /** 用户点击「退出只读」：解除请求输入锁定并保留当前回填的参数供查看或修改。 */
  function exitReadonlyReplay(): void {
    exitReadonlyReplayState()
    syncStoreState()
  }

  /** 回填一条子用例快照并进入只读回放锁定模式，禁止误改 AI 用例参数。 */
  function applySubCaseSnapshot(
    subCase: ConsoleSubCase,
    fallbackHistoryId?: string,
    fallbackLabel?: string,
  ): void {
    const historyId = subCase.parent_id || fallbackHistoryId || activeHistoryId.value || ''
    activeHistoryId.value = historyId || null
    if (historyId) {
      workbenchRuns?.setActiveHistory('console', historyId)
    }

    const nextMethod = normalizeHttpMethod(subCase.method)
    const nextBodyMode = normalizeBodyMode(subCase.body_mode, nextMethod)
    form.method = nextMethod
    urlPrefix.value = ''
    form.url = subCase.url
    form.bodyMode = nextBodyMode
    form.body = subCase.request_body ?? ''
    headerRows.value = toHeaderRows(subCase.request_headers)

    execution.responseCleared.value = false
    execution.localFailure.value = null
    execution.liveEvents.value = null
    execution.detailRequest.value = {
      method: nextMethod,
      url: subCase.url,
      headers: toStringRecord(subCase.request_headers),
      body_mode: nextBodyMode,
      body: subCase.request_body,
    }
    execution.result.value = subCaseToConsoleResult(subCase)

    const replay: ReadonlyReplayState = {
      historyId,
      caseId: subCase.id,
      round: subCase.round_index ?? 1,
      label: subCase.label || fallbackLabel || `${subCase.method} ${subCase.url}`,
    }
    readonlyReplay.value = replay
    activeSubCase.value = subCase
    workbenchRuns?.enterReadonlyReplay('console', replay)
    consoleStore?.enterReadonlyReplay(replay, subCase)
    syncStoreState()
  }

  /** 从 AI 多轮测试概览面板点击一条子用例，立即进入只读回放锁定视图。 */
  function selectSubCase(subCase: ConsoleSubCase): void {
    applySubCaseSnapshot(subCase, activeHistoryId.value ?? undefined)
  }

  /** 读取最近 HTTP 历史并更新加载态；按请求序号丢弃过期响应，失败时保留现有列表避免误清空。 */
  async function loadHistory(): Promise<void> {
    if (typeof listConsoleHistory !== 'function') return
    const seq = ++historyLoadSeq
    historyLoading.value = true
    try {
      const page = await listConsoleHistory(30)
      if (unmounted || seq !== historyLoadSeq) return
      history.value = page.items
      scheduleDetachedPollIfNeeded()
    } catch {
      // 历史加载失败不影响主流程，保留现有已展示列表。
    } finally {
      if (seq === historyLoadSeq && !unmounted) {
        historyLoading.value = false
      }
    }
  }

  /** 回填历史详情的请求参数、响应证据与子用例列表；silent=true 时不弹出回填提示。 */
  function applyHistoryDetail(
    record: ConsoleHistoryDetail,
    applyOptions: { silent?: boolean; preserveForm?: boolean } = {},
  ): void {
    execution.bumpSendGeneration()
    execution.abortLocalRequest()
    const currentFollowing = execution.getFollowingRunId()
    if (currentFollowing && currentFollowing !== record.id) {
      execution.detachBackgroundObserver()
    }
    if (record.status !== 'running' && record.status !== 'queued') {
      execution.sending.value = false
      if (execution.activeRunId.value && execution.activeRunId.value !== record.id) {
        execution.activeRunId.value = null
        execution.activeRunProgress.value = null
      }
    }
    exitReadonlyReplayState()
    execution.responseCleared.value = false
    execution.liveEvents.value = null
    execution.localFailure.value = null
    activeHistoryId.value = record.id
    workbenchRuns?.setActiveHistory('console', record.id)
    activeDetail.value = record
    execution.liveSubCases.value = Array.isArray(record.sub_cases) ? record.sub_cases.slice() : []

    const nextMethod = normalizeHttpMethod(record.method)
    const nextBodyMode = normalizeBodyMode(record.body_mode, nextMethod)
    if (!applyOptions.preserveForm) {
      form.method = nextMethod
      urlPrefix.value = ''
      form.url = record.url
      form.bodyMode = nextBodyMode
      form.body = record.request_body ?? record.body_preview ?? ''
      headerRows.value = toHeaderRows(record.request_headers)
    }

    execution.detailRequest.value = {
      method: nextMethod,
      url: record.url,
      headers: toStringRecord(record.request_headers),
      body_mode: nextBodyMode,
      body: record.request_body ?? record.body_preview,
    }

    if (record.status === 'running' || record.status === 'queued') {
      execution.result.value = null
      if (typeof followConsoleRun === 'function') {
        void execution.attachToBackgroundRun(
          record.id,
          {
            id: record.id,
            source: record.source ?? 'manual',
            title: record.title ?? null,
            badge: record.badge ?? null,
            status: record.status,
            method: record.method,
            url: record.url,
            total_rounds: record.total_rounds ?? 1,
            cooldown_ms: record.cooldown_ms ?? consoleSettings.cooldownMs,
          },
          { isReconnect: true },
        )
      }
      syncStoreState()
      return
    }

    execution.result.value = historyDetailToConsoleResult(record)
    syncStoreState()
    scheduleDetachedPollIfNeeded()

    if (!applyOptions.silent) {
      const legacyBody =
        record.body_mode !== 'none' &&
        record.request_body == null &&
        (record.body_preview?.length ?? 0) >= 8192
      useToastStore().push(
        legacyBody ? 'warning' : 'info',
        '已回填历史请求',
        legacyBody
          ? '这条旧记录只有请求体预览，请补全正文后再发送。'
          : '请确认参数后发送，已脱敏的凭据需重新填写。',
      )
    }
  }

  /** 拉取单条完整历史并回填，晚到的详情响应不会覆盖更新的选择。 */
  async function restoreById(id: string, restoreOptions: { silent?: boolean } = {}): Promise<void> {
    if (execution.sending.value && !execution.activeRunId.value) {
      useToastStore().push('info', '请等待当前请求结束后再切换历史')
      return
    }
    historyRead?.abort()
    const controller = new AbortController()
    historyRead = controller
    restoringHistory.value = true
    try {
      const record = await readConsoleHistory(id, controller.signal)
      if (!controller.signal.aborted) {
        applyHistoryDetail(record, { silent: Boolean(restoreOptions.silent) })
      }
    } catch (error) {
      if (!controller.signal.aborted) useToastStore().push('danger', '读取历史失败', describeError(error))
    } finally {
      if (historyRead === controller) {
        historyRead = undefined
        restoringHistory.value = false
      }
    }
  }

  /** 删除指定 HTTP 历史，成功后移除本地条目并清理关联选中项；失败提示并保留列表。 */
  async function removeHistory(record: ConsoleHistory): Promise<void> {
    try {
      await deleteConsoleHistory(record.id)
      history.value = history.value.filter((item) => item.id !== record.id)
      removeTestChat('console', record.id)
      if (activeHistoryId.value === record.id) {
        activeHistoryId.value = null
        activeDetail.value = null
        execution.liveSubCases.value = []
        workbenchRuns?.setActiveHistory('console', null)
      }
      if (readonlyReplay.value?.historyId === record.id) {
        exitReadonlyReplayState()
      }
      syncStoreState()
    } catch (error) {
      useToastStore().push('danger', '删除失败', describeError(error))
    }
  }

  /** 按共享历史列表提供的 ID 发起删除；记录未加载时忽略。 */
  function removeHistoryById(id: string): void {
    const target = history.value.find((item) => item.id === id)
    if (target) void removeHistory(target)
  }

  /** 点击 AI 回复中的子用例链接块：拉取该条子用例快照并进入只读回放锁定模式。 */
  async function handleSelectCase(block: CaseLinkBlock): Promise<void> {
    subCaseRead?.abort()
    const controller = new AbortController()
    subCaseRead = controller

    const findLocalCase = (): ConsoleSubCase | undefined =>
      execution.liveSubCases.value.find(
        (item) => item.id === block.case_id && (!item.parent_id || item.parent_id === block.history_id),
      ) ?? activeDetail.value?.sub_cases?.find((item) => item.id === block.case_id)

    try {
      let subCase: ConsoleSubCase | null = null
      if (typeof getConsoleSubCase === 'function') {
        try {
          subCase = await getConsoleSubCase(block.history_id, block.case_id, controller.signal)
        } catch (error) {
          if (controller.signal.aborted) return
          subCase = findLocalCase() ?? null
          if (!subCase) throw error
        }
      } else {
        subCase = findLocalCase() ?? null
      }

      if (controller.signal.aborted || unmounted) return
      if (!subCase) {
        useToastStore().push('warning', '未找到子用例快照', '该测试记录可能已被删除。')
        return
      }

      applySubCaseSnapshot(subCase, block.history_id, block.label)

      // 后台补齐所属父历史详情（用于展示完整子用例列表），绝不覆盖已锁定的子用例回放。
      if (activeDetail.value?.id !== block.history_id && typeof readConsoleHistory === 'function') {
        void readConsoleHistory(block.history_id, controller.signal)
          .then((detail) => {
            if (!unmounted && !controller.signal.aborted && activeHistoryId.value === block.history_id) {
              activeDetail.value = detail
              if (detail.sub_cases?.length) execution.liveSubCases.value = detail.sub_cases.slice()
              syncStoreState()
            }
          })
          .catch(() => {})
      }
    } catch (error) {
      if (!controller.signal.aborted) {
        useToastStore().push('danger', '读取子用例失败', describeError(error))
      }
    } finally {
      if (subCaseRead === controller) {
        subCaseRead = undefined
      }
    }
  }

  /** AI 助手触发新的接口测试套件时立即绑定历史 ID、刷新列表并订阅实时进度流。 */
  async function handleRunBound(
    payload: AssistantRunBoundPayload & { historyId?: string | null },
  ): Promise<void> {
    const historyId = payload.history_id || payload.historyId || null
    if (!historyId) return
    exitReadonlyReplayState()
    activeHistoryId.value = historyId
    execution.activeRunId.value = historyId
    activeDetail.value = null
    execution.liveSubCases.value = []
    workbenchRuns?.setActiveHistory('console', historyId)
    workbenchRuns?.setActiveRun('console', historyId)
    syncStoreState()
    void loadHistory()
    if (typeof followConsoleRun === 'function') {
      void execution.attachToBackgroundRun(
        historyId,
        {
          id: historyId,
          source: 'ai',
          title: payload.title ?? null,
          badge: payload.badge ?? 'AI 测试',
          status: 'running',
          stage: 'executing',
        },
        { isReconnect: false },
      )
    }
  }

  /** AI 助手运行完成后刷新历史列表，并在当前选中该记录且未处于只读子用例回放时更新详情。 */
  async function handleRunCompleted(payload: { scope: PageScope; historyId: string | null }): Promise<void> {
    await loadHistory()
    const targetId = payload.historyId ?? activeHistoryId.value
    if (!targetId || activeHistoryId.value !== targetId || typeof readConsoleHistory !== 'function') return
    try {
      const detail = await readConsoleHistory(targetId)
      if (unmounted || activeHistoryId.value !== targetId) return
      activeDetail.value = detail
      if (detail.sub_cases?.length) execution.liveSubCases.value = detail.sub_cases.slice()
      if (!isReadOnlyReplay.value) {
        applyHistoryDetail(detail, { silent: true, preserveForm: detail.source !== 'ai' })
      } else {
        syncStoreState()
      }
    } catch {
      // 列表已刷新，忽略瞬时详情拉取失败。
    }
  }

  function resetCommonWorkspaceState(): boolean {
    const hadActiveRun = Boolean(execution.activeRunId.value || execution.getFollowingRunId())
    execution.bumpSendGeneration()
    execution.detachBackgroundObserver()
    execution.abortLocalRequest()
    execution.sending.value = false
    historyRead?.abort()
    historyRead = undefined
    subCaseRead?.abort()
    subCaseRead = undefined
    restoringHistory.value = false
    exitReadonlyReplayState()
    activeDetail.value = null
    execution.liveSubCases.value = []
    execution.activeRunId.value = null
    execution.activeRunProgress.value = null
    workbenchRuns?.setActiveRun('console', null)
    workbenchRuns?.setActiveHistory('console', null)
    execution.clearResponse()
    activeHistoryId.value = null
    draftVersion.value++
    return hadActiveRun
  }

  /** 再次测试：解除只读锁定、清除历史与响应绑定并自增 draftVersion 开启全新空白 AI 对话，保留当前可编辑请求参数。 */
  function retestCurrent(): void {
    const hadActiveRun = resetCommonWorkspaceState()
    execution.responseCleared.value = false
    consoleStore?.resetForRetest(draftVersion.value)
    syncStoreState()
    if (hadActiveRun) void loadHistory()
    else scheduleDetachedPollIfNeeded()
  }

  /** 新建空白测试：彻底清空表单、历史绑定与响应，同时允许此前已发出的请求继续在后台执行并落库。 */
  function newTest(): void {
    const hadActiveRun = resetCommonWorkspaceState()
    form.method = 'GET'
    form.url = ''
    form.bodyMode = 'none'
    form.body = ''
    headerRows.value = [{ name: '', value: '' }]
    urlPrefix.value = ''
    tab.value = 'body'
    consoleStore?.resetForNewTest(draftVersion.value)
    if (hadActiveRun) void loadHistory()
    else scheduleDetachedPollIfNeeded()
  }

  /** 应用从项目工作台「单独测试」带入的用例数据，准备就绪后可直接点击发送开始测试。 */
  function applySoloPrefill(prefill: ConsoleSoloPrefill): void {
    const hadActiveRun = resetCommonWorkspaceState()
    execution.responseCleared.value = false
    const nextMethod = normalizeHttpMethod(prefill.method)
    const nextBodyMode = normalizeBodyMode(prefill.bodyMode, nextMethod)
    form.method = nextMethod
    urlPrefix.value = ''
    form.url = prefill.url
    form.bodyMode = nextBodyMode
    form.body = nextBodyMode === 'none' ? '' : prefill.body
    const rows = Object.entries(prefill.headers ?? {})
      .filter(([name]) => name.trim().length > 0)
      .map(([name, value]) => ({ name, value: String(value ?? '') }))
    headerRows.value = rows.length > 0 ? [...rows, { name: '', value: '' }] : [{ name: '', value: '' }]
    tab.value = nextBodyMode !== 'none' ? 'body' : rows.length > 0 ? 'headers' : 'body'
    consoleStore?.resetForRetest(draftVersion.value)
    syncStoreState()
    if (hadActiveRun) void loadHistory()
    else scheduleDetachedPollIfNeeded()
    useToastStore().push(
      'success',
      '已自动填入单独测试数据',
      `用例「${prefill.caseName}」，直接点击「发送」即可开始测试`,
    )
  }

  /** 挂载时补全跨页恢复与冷启动只读子用例拉取。 */
  function restoreOnMount(): void {
    if (!storeRestored) restoreFromStore()
    if (!readonlyReplay.value && workbenchRuns?.readonlyReplay.console) {
      readonlyReplay.value = { ...workbenchRuns.readonlyReplay.console }
    }
    if (readonlyReplay.value && !activeSubCase.value && typeof getConsoleSubCase === 'function') {
      const replay = readonlyReplay.value
      void handleSelectCase({
        type: 'case_link',
        scope: 'console',
        history_id: replay.historyId,
        case_id: replay.caseId,
        round: replay.round ?? 1,
        label: replay.label ?? replay.caseId,
        status: 'completed',
        tone: 'info',
      })
    }
  }

  function markUnmounted(): void {
    unmounted = true
    clearDetachedPollTimer()
  }

  function abortHistoryReads(): void {
    clearDetachedPollTimer()
    historyRead?.abort()
    historyRead = undefined
    subCaseRead?.abort()
    subCaseRead = undefined
  }

  return {
    history,
    historyLoading,
    restoringHistory,
    activeHistoryId,
    activeDetail,
    readonlyReplay,
    activeSubCase,
    draftVersion,
    isReadOnlyReplay,
    readonlyStatusBadge,
    suiteCases,
    historyEntries,
    syncStoreState,
    restoreFromStore,
    restoreOnMount,
    loadHistory,
    applyHistoryDetail,
    restoreById,
    applySoloPrefill,
    removeHistoryById,
    selectSubCase,
    exitReadonlyReplay,
    handleSelectCase,
    handleRunBound,
    handleRunCompleted,
    retestCurrent,
    newTest,
    markUnmounted,
    abortHistoryReads,
  }
}
