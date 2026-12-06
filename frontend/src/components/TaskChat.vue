<script setup lang="ts">
/** Independent assistant transcript and bottom composer with server-backed threads, background reconnect, atomic fork, and clickable case links. */
import { computed, nextTick, onBeforeUnmount, onMounted, ref, useId, watch } from 'vue'
import { ArrowUp, BookmarkPlus, Check, ChevronDown, Copy, ExternalLink, RefreshCw, Square } from 'lucide-vue-next'
import AiMarkdown from './AiMarkdown.vue'
import AssistantAvatar from './AssistantAvatar.vue'
import LazyStatusSvg from './LazyStatusSvg.vue'
import { copyTextToClipboard } from '@/lib/clipboard'
import { COPY } from '@/lib/copy'
import {
  CONTEXT_KEEP_PRIOR_ROUNDS,
  CONTEXT_TRIGGER_ROUNDS,
  chatTranscriptKey,
  dedupeCaseLinkBlocks,
  dedupeMemoryRefBlocks,
  normalizeCaseLinkBlock,
  normalizeCaseLinkBlocks,
  normalizeMemoryRefBlock,
  normalizeMemoryRefBlocks,
  pruneContextForNewMessage,
  splitConversationRounds,
} from '@/lib/chatHistory'
import type { AnyAssistantTestContext } from '@/lib/assistantContext'
import { ApiError, describeError } from '@/api/client'
import {
  cancelAssistantRun,
  followAssistantRun,
  getActiveAssistantRuns,
  getAssistantThread,
  getLLMConfig,
  getLLMModels,
  migrateAssistantThread,
  selectLLMModel,
  startAssistantRun,
} from '@/api/endpoints'
import {
  chatWithAssistant,
  type AssistantCurrentTestContext,
  type AssistantStatusPhase,
  type Catalog,
  type TaskChatMessage,
} from '@/api/tasks'
import type {
  AssistantRunBoundPayload,
  CaseLinkBlock,
  MemoryRefBlock,
  PageScope,
  WorkbenchEndpointProgressPayload,
} from '@/api/types'
import { useToastStore } from '@/stores/toasts'
import { useOptionalWorkbenchRunsStore } from '@/stores/workbenchRuns'
import { useOptionalAppResourcesStore } from '@/stores/appResources'

const VALID_PAGE_SCOPES: readonly PageScope[] = [
  'console',
  'websocket',
  'tasks',
  'model_testing',
  'workbench',
]

function normalizePageScope(raw: string): PageScope {
  return (VALID_PAGE_SCOPES as readonly string[]).includes(raw) ? (raw as PageScope) : 'console'
}

export interface ChatQuickPrompt {
  id: string
  label: string
  prompt: string
  primary?: boolean
  autoSend?: boolean
  disabled?: boolean
  title?: string
}

const props = defineProps<{
  taskId?: string
  scope: PageScope | string
  executionId?: string | null
  draftVersion?: number
  currentTest?:
    | AnyAssistantTestContext
    | AssistantCurrentTestContext
    | (() => AnyAssistantTestContext | AssistantCurrentTestContext | null)
    | null
  settings?: Record<string, unknown> | null
  baseCatalog?: Catalog | null
  ephemeralApiKey?: string | null
  activeCaseId?: string | null
  quickPrompts?: ChatQuickPrompt[]
  allowRemember?: boolean
}>()

function resolveCurrentTest(): AnyAssistantTestContext | AssistantCurrentTestContext | null {
  return typeof props.currentTest === 'function' ? props.currentTest() : (props.currentTest ?? null)
}

const emit = defineEmits<{
  busy: [value: boolean]
  'select-case': [block: CaseLinkBlock]
  'select-memory-ref': [block: MemoryRefBlock]
  'remember-turn': [
    payload: {
      turn: TaskChatMessage
      index: number
      previousUserTurn: TaskChatMessage | null
    },
  ]
  'run-bound': [payload: AssistantRunBoundPayload]
  'run-completed': [payload: { scope: PageScope; historyId: string | null }]
  'apply-form-patch': [patch: Record<string, unknown>]
  'endpoint-progress': [progress: WorkbenchEndpointProgressPayload]
  'workbench-case-result': [frame: Record<string, unknown>]
}>()

const normalizedScope = computed<PageScope>(() => normalizePageScope(props.scope))

const resolveWorkbenchRuns = useOptionalWorkbenchRunsStore

function resolveToastStore() {
  if (typeof useToastStore !== 'function') return null
  try {
    return useToastStore()
  } catch {
    return null
  }
}

/** 将一条用户消息安全追加到列表末尾（若末尾已是完全相同的用户消息则去重）。 */
function appendUserMessageIfMissing(
  list: TaskChatMessage[],
  content: string,
): TaskChatMessage[] {
  const cleaned = content.trim()
  if (!cleaned) return list
  const last = list[list.length - 1]
  if (last && last.role === 'user' && last.content.trim() === cleaned) {
    return list
  }
  return [...list.slice(-39), { role: 'user', content }]
}

/** 去除末尾重复的同内容用户消息，避免重连收尾时把同一条提问重复拼两次。 */
function stripTrailingDuplicateUser(
  list: TaskChatMessage[],
  userContent: string,
): TaskChatMessage[] {
  const cleaned = userContent.trim()
  if (!cleaned || !list.length) return list
  const last = list[list.length - 1]
  if (last && last.role === 'user' && last.content.trim() === cleaned) {
    return list.slice(0, -1)
  }
  return list
}

const workbenchRuns = resolveWorkbenchRuns()
const hasServerAssistantApi =
  typeof startAssistantRun === 'function' && typeof followAssistantRun === 'function'

const input = ref('')
const turns = ref<TaskChatMessage[]>([])
const liveBlocks = ref<CaseLinkBlock[]>([])
const liveMemoryRefs = ref<MemoryRefBlock[]>([])
const partial = ref('')
const error = ref('')
const sending = ref(false)
const cancelling = ref(false)
const currentRunId = ref<string | null>(null)
const statusPhase = ref<AssistantStatusPhase | null>(null)
const statusMessage = ref('')
const dotCount = ref(1)
const BOTTOM_THRESHOLD = 24
const menuId = useId()
const output = ref<HTMLElement | null>(null)
const textareaEl = ref<HTMLTextAreaElement | null>(null)
const pinnedToBottom = ref(true)
const modelMenu = ref<HTMLDivElement | null>(null)
const trigger = ref<HTMLButtonElement | null>(null)
const loadingModels = ref(false)
const model = ref('')
const customModel = ref('')
const models = ref<string[]>([])
const modelOptions = computed(() => [...new Set([model.value, ...models.value].filter(Boolean))])
const savingModel = ref(false)
const modelDisabled = computed(() => sending.value || savingModel.value)
const avatarState = computed<'idle' | 'thinking' | 'reading'>(() => {
  if (!sending.value || partial.value) return 'idle'
  if (statusPhase.value === 'reading_data' || statusPhase.value === 'testing') return 'reading'
  return 'thinking'
})
const statusLabel = computed(() => {
  if (statusMessage.value.trim()) return statusMessage.value.trim()
  switch (statusPhase.value) {
    case 'reading_data':
      return '读取数据中'
    case 'testing':
      return '正在执行 AI 测试'
    case 'cooling_down':
      return '轮间冷却中'
    default:
      return '努力思考中'
  }
})
const statusDots = computed(() => '.'.repeat(dotCount.value))

let activeExecutionId = props.executionId ?? null
let activeDraftVersion = props.draftVersion
let pendingModel: Promise<boolean> | undefined
let modelRevision = 0
let lastScrollTop = 0
let dotTimer: number | undefined
let observerAbort: AbortController | null = null
let legacyAbort: AbortController | null = null
let threadLoadAbort: AbortController | null = null
let threadLoadGeneration = 0
let sessionGeneration = 0
let unmounted = false

function hasMultipleRounds(blocks: CaseLinkBlock[] | undefined): boolean {
  return Boolean(blocks && blocks.some(block => block.round > 1))
}

const displayTurns = computed(() =>
  turns.value.map(turn => ({
    turn,
    multiRound: hasMultipleRounds(turn.blocks),
  })),
)
const liveHasMultipleRounds = computed(() => hasMultipleRounds(liveBlocks.value))

/** 启动「. → .. → ...」循环动画计时器，仅在等待回复或执行测试/冷却阶段运行。 */
function startDotAnimation() {
  stopDotAnimation()
  dotCount.value = 1
  if (typeof window === 'undefined' || typeof window.setInterval !== 'function') return
  dotTimer = window.setInterval(() => {
    dotCount.value = (dotCount.value % 3) + 1
  }, 360)
}

function stopDotAnimation() {
  if (dotTimer !== undefined) {
    if (typeof window !== 'undefined' && typeof window.clearInterval === 'function') {
      window.clearInterval(dotTimer)
    }
    dotTimer = undefined
  }
  dotCount.value = 1
}

/** 判断对话输出区当前是否显示到最新输出的最后一行（或尚无溢出输出）。 */
function isAtBottom(element: HTMLElement | null = output.value): boolean {
  if (!element) return true
  return element.scrollHeight - element.scrollTop - element.clientHeight <= BOTTOM_THRESHOLD
}

const copiedTurnKey = ref<string | null>(null)
let copiedTurnTimer: number | undefined

/** 复制单条 AI 回复正文到剪贴板（通过共享剪贴板工具），并在该按钮上短暂反馈「已复制」。 */
async function copyAssistantTurn(turn: TaskChatMessage, index: number): Promise<void> {
  const value = turn.content ?? ''
  if (!value.trim()) return
  await copyTextToClipboard(value)
  copiedTurnKey.value = turn.id || `idx:${index}`
  if (typeof window !== 'undefined') {
    window.clearTimeout(copiedTurnTimer)
    copiedTurnTimer = window.setTimeout(() => {
      copiedTurnKey.value = null
    }, 1600)
  }
}

/** 仅在锚定底部（或显式强制滚动）时跟进到最新输出行，未锚定时保持用户当前阅读位置。 */
function scrollToBottom(force = false) {
  if ((!force && !pinnedToBottom.value) || !output.value) return
  output.value.scrollTop = output.value.scrollHeight
  lastScrollTop = output.value.scrollTop
}

/** 立即锚定并弹到对话框最底部（涵盖 DOM 更新及下一动画帧布局扩展）。 */
function snapToBottom() {
  pinnedToBottom.value = true
  void nextTick(() => {
    scrollToBottom(true)
    if (typeof window !== 'undefined' && typeof window.requestAnimationFrame === 'function') {
      window.requestAnimationFrame(() => scrollToBottom())
    }
  })
}

/** 监听手动滚动：向上离开末行时解除锚点，滚回末行时恢复锚点。 */
function onOutputScroll() {
  const element = output.value
  if (!element) return
  const currentTop = element.scrollTop
  if (isAtBottom(element)) {
    pinnedToBottom.value = true
  } else if (currentTop < lastScrollTop) {
    pinnedToBottom.value = false
  }
  lastScrollTop = currentTop
}

/** 从浏览器本地存储读取并校验旧版对话记录（仅用作回退与一次性迁移源）。 */
function readLocalTurns(scope: string, executionId: string | null): TaskChatMessage[] {
  if (!executionId) return []
  try {
    const stored = window.localStorage.getItem(chatTranscriptKey(scope, executionId))
    const parsed: unknown = stored ? JSON.parse(stored) : []
    if (!Array.isArray(parsed)) return []
    const valid: TaskChatMessage[] = []
    for (const item of parsed) {
      if (!item || typeof item !== 'object') continue
      const candidate = item as Record<string, unknown>
      if (candidate.role !== 'user' && candidate.role !== 'assistant') continue
      if (typeof candidate.content !== 'string' || candidate.content.length > 16_000) continue
      const blocks = dedupeCaseLinkBlocks(normalizeCaseLinkBlocks(candidate.blocks))
      const memoryRefs = dedupeMemoryRefBlocks([
        ...normalizeMemoryRefBlocks(candidate.blocks),
        ...normalizeMemoryRefBlocks(candidate.memoryRefs),
      ])
      valid.push({
        ...(typeof candidate.id === 'string' ? { id: candidate.id } : {}),
        role: candidate.role,
        content: candidate.content,
        ...(blocks.length ? { blocks } : {}),
        ...(memoryRefs.length ? { memoryRefs } : {}),
        ...(typeof candidate.run_id === 'string' ? { run_id: candidate.run_id } : {}),
      })
    }
    return valid.slice(-40)
  } catch {
    return []
  }
}

/** 将服务端线程消息规范化为前端渲染使用的 TaskChatMessage 列表。 */
function normalizeServerMessages(
  messages: Array<{
    id?: string
    role: 'user' | 'assistant'
    content: string
    blocks?: unknown
    run_id?: string | null
  }>,
): TaskChatMessage[] {
  const normalized: TaskChatMessage[] = []
  for (const item of messages) {
    if (item.role !== 'user' && item.role !== 'assistant') continue
    if (typeof item.content !== 'string') continue
    const blocks = dedupeCaseLinkBlocks(normalizeCaseLinkBlocks(item.blocks))
    const memoryRefs = dedupeMemoryRefBlocks(normalizeMemoryRefBlocks(item.blocks))
    normalized.push({
      ...(item.id ? { id: item.id } : {}),
      role: item.role,
      content: item.content,
      ...(blocks.length ? { blocks } : {}),
      ...(memoryRefs.length ? { memoryRefs } : {}),
      ...(item.run_id ? { run_id: item.run_id } : {}),
    })
  }
  return normalized.slice(-40)
}

/** Skip drafts, and never recreate a transcript deleted while a reply was in flight. */
function persistConversation(key: string | undefined, messages: TaskChatMessage[], existingOnly = false) {
  if (!key) return
  try {
    if (!existingOnly || window.localStorage.getItem(key) !== null) {
      window.localStorage.setItem(key, JSON.stringify(messages.slice(-40)))
    }
  } catch {
    // Conversation display remains usable when browser storage is unavailable.
  }
}

/** 拉取服务端持久化线程；为空时保留并异步迁移旧版 localStorage 记录，若存在活跃运行则自动续接。 */
async function loadServerThread(executionId: string, localFallback: TaskChatMessage[], generation: number) {
  if (typeof getAssistantThread !== 'function') return
  const scope = normalizedScope.value
  threadLoadAbort?.abort()
  const controller = typeof AbortController === 'function' ? new AbortController() : null
  threadLoadAbort = controller
  try {
    const thread = await getAssistantThread(scope, executionId, controller?.signal)
    if (unmounted || controller?.signal.aborted || generation !== threadLoadGeneration || activeExecutionId !== executionId) return
    const serverMessages = normalizeServerMessages(thread.messages ?? [])
    const pendingUser =
      typeof thread.pending_user_message === 'string' && thread.pending_user_message.trim()
        ? thread.pending_user_message
        : ''
    const mergedMessages = pendingUser
      ? appendUserMessageIfMissing(serverMessages, pendingUser)
      : serverMessages
    if (mergedMessages.length > 0) {
      turns.value = mergedMessages
      snapToBottom()
      if (serverMessages.length > 0) {
        persistConversation(chatTranscriptKey(props.scope, executionId), serverMessages)
      }
    } else if (localFallback.length > 0 && typeof migrateAssistantThread === 'function') {
      void migrateAssistantThread(scope, executionId, {
        messages: localFallback.map(turn => ({
          role: turn.role,
          content: turn.content,
          ...(turn.blocks?.length ? { blocks: turn.blocks } : {}),
        })),
      }).catch(() => {})
    }
    if (thread.active_run_id && currentRunId.value !== thread.active_run_id && !sending.value) {
      void attachToRun(thread.active_run_id, executionId)
    }
  } catch {
    // 服务端暂不可用或旧后端未提供线程路由时，保留本地只读回放。
  } finally {
    if (threadLoadAbort === controller) {
      threadLoadAbort = null
    }
  }
}

/** Restore only validated user/assistant turns when the selected test changes. */
function restoreConversation(executionId: string | null) {
  threadLoadGeneration++
  const generation = threadLoadGeneration
  const localTurns = readLocalTurns(props.scope, executionId)
  turns.value = localTurns
  liveBlocks.value = []
  liveMemoryRefs.value = []
  partial.value = ''
  error.value = ''
  snapToBottom()
  if (executionId && typeof getAssistantThread === 'function') {
    void loadServerThread(executionId, localTurns, generation)
  }
}

function isApiStatus(failure: unknown, statuses: number[]): boolean {
  if (!failure || typeof failure !== 'object') return false
  if (failure instanceof ApiError) return statuses.includes(failure.status)
  const candidate = failure as { name?: unknown; status?: unknown }
  return candidate.name === 'ApiError' && typeof candidate.status === 'number' && statuses.includes(candidate.status)
}

/** 仅中止当前本地流观察器并复位本组件流状态，绝不取消后台任务或清除跨页运行句柄。 */
function detachLocalObserver() {
  sessionGeneration++
  if (observerAbort) {
    observerAbort.abort()
    observerAbort = null
  }
  if (legacyAbort) {
    legacyAbort.abort()
    legacyAbort = null
  }
  currentRunId.value = null
  cancelling.value = false
  stopDotAnimation()
  statusPhase.value = null
  statusMessage.value = ''
  partial.value = ''
  liveBlocks.value = []
  liveMemoryRefs.value = []
  if (sending.value) {
    sending.value = false
    emit('busy', false)
  }
}

/** Finish the current reply before changing threads; never copy it to a different history entry. */
function syncConversation() {
  const nextExecutionId = props.executionId ?? null
  const draftChanged = activeDraftVersion !== props.draftVersion
  if (draftChanged && nextExecutionId === null) {
    detachLocalObserver()
    workbenchRuns?.setActiveAssistantRun(normalizedScope.value, null)
    activeExecutionId = null
    activeDraftVersion = props.draftVersion
    input.value = ''
    restoreConversation(null)
    return
  }
  if (activeExecutionId === nextExecutionId && !draftChanged) return
  if (sending.value) {
    // 后台运行模式下允许用户切看其他历史（仅脱离本地观察流，后台继续执行；切回时由 active_run_id 自动重连）。
    if (hasServerAssistantApi && observerAbort) {
      detachLocalObserver()
    } else {
      return
    }
  } else {
    sessionGeneration++
  }
  activeExecutionId = nextExecutionId
  activeDraftVersion = props.draftVersion
  input.value = ''
  restoreConversation(activeExecutionId)
}
watch(() => [props.executionId, props.draftVersion], syncConversation)
restoreConversation(activeExecutionId)

const appResources = useOptionalAppResourcesStore()

/** Read the effective setting from shared global cache (with direct fallback when Pinia is absent). */
async function readModel(force = false) {
  const revision = modelRevision
  if (!force && appResources?.llmConfigLoaded && appResources.llmConfig && !savingModel.value) {
    model.value = appResources.llmConfig.model
    return
  }
  try {
    const config = appResources
      ? await appResources.loadLLMConfig({ force })
      : await getLLMConfig()
    if (!unmounted && revision === modelRevision && !savingModel.value && config) {
      model.value = config.model
    }
  } catch {
    // The server still resolves the effective model when sending.
  }
}

/** 跨页切回或刷新后自动重连后台仍在运行的 AI 助手任务，不打断后端执行。 */
async function reconnectActiveRun() {
  if (!hasServerAssistantApi || sending.value || unmounted) return
  const generation = sessionGeneration
  const scope = normalizedScope.value
  const storedRunId = workbenchRuns?.activeAssistantRunId[scope] ?? null
  let activeItems: Array<{ run_id: string; history_id: string | null }> = []
  if (typeof getActiveAssistantRuns === 'function') {
    try {
      const response = await getActiveAssistantRuns(scope)
      activeItems = response.items ?? []
    } catch {
      activeItems = []
    }
  }
  if (unmounted || sending.value || generation !== sessionGeneration) return

  if (storedRunId) {
    const matched = activeItems.find(item => item.run_id === storedRunId)
    if (matched) {
      const targetHistory = matched.history_id ?? activeExecutionId
      if (targetHistory && targetHistory !== activeExecutionId) {
        activeExecutionId = targetHistory
        if (typeof getAssistantThread === 'function') {
          await loadServerThread(targetHistory, readLocalTurns(props.scope, targetHistory), ++threadLoadGeneration)
        }
      }
      if (!sending.value && !unmounted && generation === sessionGeneration) {
        void attachToRun(matched.run_id, targetHistory)
      }
      return
    }
    if (typeof getActiveAssistantRuns === 'function') {
      // 离开期间后台任务已结束：清理运行句柄并刷新持久化线程以展示最终回复。
      workbenchRuns?.setActiveAssistantRun(scope, null)
      if (activeExecutionId && typeof getAssistantThread === 'function') {
        void loadServerThread(
          activeExecutionId,
          readLocalTurns(props.scope, activeExecutionId),
          ++threadLoadGeneration,
        )
      }
    } else {
      void attachToRun(storedRunId, activeExecutionId)
      return
    }
  }

  const candidate = activeExecutionId
    ? activeItems.find(item => item.history_id === activeExecutionId)
    : activeItems[0]
  if (candidate) {
    const targetHistory = candidate.history_id ?? activeExecutionId
    if (targetHistory && targetHistory !== activeExecutionId) {
      activeExecutionId = targetHistory
      if (typeof getAssistantThread === 'function') {
        await loadServerThread(targetHistory, readLocalTurns(props.scope, targetHistory), ++threadLoadGeneration)
      }
    }
    if (!sending.value && !unmounted && generation === sessionGeneration) {
      void attachToRun(candidate.run_id, targetHistory)
    }
  }
}

onMounted(() => {
  void readModel()
  void reconnectActiveRun()
  if (turns.value.length > 0) {
    snapToBottom()
  }
})

/** 切页卸载时仅中止本地流观察器，绝不取消后台正在执行的 AI 助手任务。 */
onBeforeUnmount(() => {
  unmounted = true
  sessionGeneration++
  if (typeof window !== 'undefined') {
    window.clearTimeout(copiedTurnTimer)
  }
  stopDotAnimation()
  if (threadLoadAbort) {
    threadLoadAbort.abort()
    threadLoadAbort = null
  }
  if (observerAbort) {
    observerAbort.abort()
    observerAbort = null
  }
  if (legacyAbort) {
    legacyAbort.abort()
    legacyAbort = null
  }
})

/** Custom names remain available even when the provider does not list models. */
async function loadModels(force = false) {
  if (modelDisabled.value || loadingModels.value) return
  customModel.value = ''
  if (!force && appResources?.llmModelsLoaded) {
    models.value = appResources.llmModels
    if (appResources.llmConfig?.model && !savingModel.value) {
      model.value = appResources.llmConfig.model
    }
    return
  }
  loadingModels.value = true
  try {
    if (appResources) {
      const [, list] = await Promise.allSettled([
        readModel(force),
        appResources.loadLLMModels({ force, silent: true }),
      ])
      if (unmounted) return
      models.value = list.status === 'fulfilled' ? list.value : []
    } else {
      const [, list] = await Promise.allSettled([readModel(), getLLMModels()])
      if (unmounted) return
      models.value = list.status === 'fulfilled' && list.value.ok
        ? list.value.models.filter(name => name.length > 0 && name.length <= 120) : []
    }
  } finally {
    if (!unmounted) loadingModels.value = false
  }
}

/** Commit the shared setting before presenting a new model as active. */
async function selectModel(value: string) {
  const name = value.trim()
  if (modelDisabled.value || !name) return
  if (name === model.value) {
    modelMenu.value?.hidePopover?.()
    trigger.value?.focus()
    return
  }
  modelRevision++
  savingModel.value = true
  error.value = ''
  pendingModel = selectLLMModel(name).then(config => {
    appResources?.patchLLMModel(config.model)
    if (!unmounted) {
      model.value = config.model
      modelMenu.value?.hidePopover?.()
    }
    return true
  }).catch(failure => {
    if (!unmounted) error.value = `模型切换失败：${describeError(failure)}`
    return false
  })
  try {
    if (await pendingModel && !unmounted && !sending.value) trigger.value?.focus()
  } finally {
    pendingModel = undefined
    if (!unmounted) savingModel.value = false
  }
}

/** 订阅后台 AI 助手运行流（支持新建发送与跨页重连），处理状态阶段、原子分叉与子用例回放链接。 */
async function observeAssistantRun(
  runId: string,
  options: {
    scope: PageScope
    initialHistoryId: string | null
    triggeringUserMessage: TaskChatMessage | null
    baseTurns: TaskChatMessage[]
    isReconnect: boolean
    alreadyCompressedOnSend?: boolean
  },
) {
  if (unmounted) return
  if (observerAbort) observerAbort.abort()
  const controller = new AbortController()
  observerAbort = controller
  currentRunId.value = runId
  cancelling.value = false
  sending.value = true
  statusPhase.value = statusPhase.value ?? 'thinking'
  liveBlocks.value = []
  liveMemoryRefs.value = []
  partial.value = ''
  error.value = ''
  startDotAnimation()
  emit('busy', true)
  workbenchRuns?.setActiveAssistantRun(options.scope, runId)

  let boundHistoryId = options.initialHistoryId
  let baseTurns = options.baseTurns.slice()
  let didFork = false
  let didCompress = Boolean(options.alreadyCompressedOnSend)
  let compressToastShown = Boolean(options.alreadyCompressedOnSend)
  let triggeringUserMessage: TaskChatMessage | null = options.triggeringUserMessage

  function notifyCompressed(detail?: string) {
    if (compressToastShown) return
    compressToastShown = true
    resolveToastStore()?.push(
      'info',
      '已压缩当前对话记录',
      detail || `上下文对话已达 ${CONTEXT_TRIGGER_ROUNDS} 轮，已清空旧缓存并仅保留上一轮对话。`,
    )
  }

  function keepLatestPriorRound(source: TaskChatMessage[]): TaskChatMessage[] {
    const cleaned = triggeringUserMessage
      ? stripTrailingDuplicateUser(source, triggeringUserMessage.content)
      : source.slice()
    const priorRounds = splitConversationRounds(cleaned)
    return priorRounds.slice(-CONTEXT_KEEP_PRIOR_ROUNDS).flat()
  }

  try {
    const doneFrame = await followAssistantRun(runId, controller.signal, frame => {
      if (controller.signal.aborted || unmounted) return
      if (frame.type === 'user_message' && typeof frame.text === 'string' && frame.text.trim()) {
        triggeringUserMessage = { role: 'user', content: frame.text }
        baseTurns = stripTrailingDuplicateUser(baseTurns, frame.text)
        turns.value = appendUserMessageIfMissing(turns.value, frame.text)
        return
      }
      if (frame.type === 'status') {
        statusPhase.value = frame.phase
        statusMessage.value = typeof frame.message === 'string' ? frame.message : ''
        if (!partial.value && dotTimer === undefined) startDotAnimation()
        return
      }
      if (frame.type === 'run_bound') {
        const previousId = frame.previous_history_id ?? boundHistoryId
        const forked = Boolean(
          frame.forked || (previousId !== null && previousId !== frame.history_id),
        )
        boundHistoryId = frame.history_id
        activeExecutionId = frame.history_id
        workbenchRuns?.setActiveHistory(frame.scope, frame.history_id)
        if (forked) {
          didFork = true
          baseTurns = []
          turns.value = triggeringUserMessage ? [triggeringUserMessage] : []
        }
        if (boundHistoryId && turns.value.length > 0) {
          persistConversation(chatTranscriptKey(props.scope, boundHistoryId), turns.value)
        }
        const boundPayload: AssistantRunBoundPayload = {
          scope: frame.scope,
          history_id: frame.history_id,
          previous_history_id: frame.previous_history_id ?? null,
          badge: frame.badge ?? null,
          title: frame.title ?? null,
          forked: Boolean(frame.forked),
          run_id: frame.run_id ?? runId,
        }
        emit('run-bound', boundPayload)
        return
      }
      if (frame.type === 'endpoint_progress' && typeof frame.endpoint_key === 'string') {
        const { type: _omit, ...progress } = frame
        emit('endpoint-progress', progress)
        return
      }
      if (frame.type === 'workbench_case_result') {
        const { type: _omit, ...caseFrame } = frame
        emit('workbench-case-result', caseFrame)
        return
      }
      if (frame.type === 'context_compressed') {
        didCompress = true
        const detail =
          typeof frame.archived_rounds === 'number' && frame.archived_rounds > 0
            ? `上下文对话已达 ${CONTEXT_TRIGGER_ROUNDS} 轮，已清空 ${frame.archived_rounds} 轮旧缓存并仅保留上一轮对话。`
            : undefined
        notifyCompressed(detail)
        // 立刻同步前端显示：仅保留发送新消息的前 1 轮对话 + 当前发送中的用户消息
        if (!options.alreadyCompressedOnSend) {
          baseTurns = keepLatestPriorRound(baseTurns)
          turns.value = triggeringUserMessage
            ? [...baseTurns, triggeringUserMessage]
            : baseTurns.slice()
          if (boundHistoryId) {
            persistConversation(chatTranscriptKey(props.scope, boundHistoryId), turns.value)
          }
        }
        return
      }
      if (frame.type === 'case_link') {
        const block = normalizeCaseLinkBlock(frame.block)
        if (block) {
          liveBlocks.value = dedupeCaseLinkBlocks([...liveBlocks.value, block])
        }
        return
      }
      if (frame.type === 'memory_ref') {
        const refBlock = normalizeMemoryRefBlock(frame.block)
        if (refBlock) {
          liveMemoryRefs.value = dedupeMemoryRefBlocks([...liveMemoryRefs.value, refBlock])
        }
        return
      }
      if (frame.type === 'form_patch' && frame.patch && typeof frame.patch === 'object') {
        emit('apply-form-patch', frame.patch)
        return
      }
      if (frame.type === 'text') {
        if (frame.text) stopDotAnimation()
        partial.value = frame.text ?? ''
      }
    })

    if (controller.signal.aborted || unmounted) return

    const finalHistoryId = doneFrame.history_id ?? boundHistoryId
    if (finalHistoryId && finalHistoryId !== activeExecutionId) {
      activeExecutionId = finalHistoryId
      workbenchRuns?.setActiveHistory(options.scope, finalHistoryId)
    }
    const mergedBlocks = dedupeCaseLinkBlocks([
      ...liveBlocks.value,
      ...normalizeCaseLinkBlocks(doneFrame.blocks),
    ])
    const mergedMemoryRefs = dedupeMemoryRefBlocks([
      ...liveMemoryRefs.value,
      ...normalizeMemoryRefBlocks(doneFrame.blocks),
    ])
    const assistantTurn: TaskChatMessage = {
      role: 'assistant',
      content: doneFrame.text ?? partial.value,
      ...(mergedBlocks.length ? { blocks: mergedBlocks } : {}),
      ...(mergedMemoryRefs.length ? { memoryRefs: mergedMemoryRefs } : {}),
      run_id: runId,
    }

    const compressedNow = didCompress || Boolean(doneFrame.compressed)
    if (compressedNow) {
      notifyCompressed()
      if (triggeringUserMessage) {
        const keptPrior = keepLatestPriorRound(baseTurns)
        turns.value = [...keptPrior, triggeringUserMessage, assistantTurn]
      } else if (finalHistoryId && typeof getAssistantThread === 'function') {
        try {
          const refreshed = await getAssistantThread(options.scope, finalHistoryId, controller.signal)
          if (!controller.signal.aborted && !unmounted && activeExecutionId === finalHistoryId) {
            const serverMessages = normalizeServerMessages(refreshed.messages ?? [])
            turns.value =
              serverMessages.length > 0 ? serverMessages : [...turns.value.slice(-3), assistantTurn]
          }
        } catch {
          if (!controller.signal.aborted && !unmounted && activeExecutionId === finalHistoryId) {
            turns.value = [...turns.value.slice(-3), assistantTurn]
          }
        }
      } else {
        const keptPrior = keepLatestPriorRound(baseTurns)
        turns.value = [...keptPrior, assistantTurn]
      }
    } else if (triggeringUserMessage) {
      const cleanedBase = stripTrailingDuplicateUser(baseTurns, triggeringUserMessage.content)
      turns.value = [...cleanedBase.slice(-38), triggeringUserMessage, assistantTurn]
    } else if (finalHistoryId && typeof getAssistantThread === 'function') {
      try {
        const refreshed = await getAssistantThread(options.scope, finalHistoryId, controller.signal)
        if (!controller.signal.aborted && !unmounted && activeExecutionId === finalHistoryId) {
          const serverMessages = normalizeServerMessages(refreshed.messages ?? [])
          turns.value = serverMessages.length > 0 ? serverMessages : [...turns.value.slice(-39), assistantTurn]
        }
      } catch {
        if (!controller.signal.aborted && !unmounted && activeExecutionId === finalHistoryId) {
          turns.value = [...turns.value.slice(-39), assistantTurn]
        }
      }
    } else {
      turns.value = [...turns.value.slice(-39), assistantTurn]
    }

    if (finalHistoryId) {
      persistConversation(chatTranscriptKey(props.scope, finalHistoryId), turns.value)
    }

    workbenchRuns?.setActiveAssistantRun(options.scope, null)
    emit('run-completed', { scope: options.scope, historyId: finalHistoryId })
  } catch (failure) {
    if (controller.signal.aborted || unmounted) return
    workbenchRuns?.setActiveAssistantRun(options.scope, null)
    if (
      options.isReconnect &&
      isApiStatus(failure, [404]) &&
      boundHistoryId &&
      typeof getAssistantThread === 'function'
    ) {
      void loadServerThread(
        boundHistoryId,
        readLocalTurns(props.scope, boundHistoryId),
        ++threadLoadGeneration,
      )
      return
    }
    error.value = describeError(failure)
  } finally {
    if (observerAbort === controller) {
      observerAbort = null
      currentRunId.value = null
      cancelling.value = false
      stopDotAnimation()
      statusPhase.value = null
      statusMessage.value = ''
      partial.value = ''
      liveBlocks.value = []
      liveMemoryRefs.value = []
      sending.value = false
      emit('busy', false)
      // 原子分叉后若父页面尚未回传新 executionId，保持在已绑定的新历史对话上不回滚旧历史。
      const waitingParentForFork =
        didFork && (props.executionId ?? null) === options.initialHistoryId
      if (!unmounted && !waitingParentForFork) {
        syncConversation()
      }
    }
  }
}

/** 重连到指定后台 AI 助手运行 ID（若已在观察同一运行则幂等跳过）。 */
async function attachToRun(runId: string, historyId: string | null) {
  if (!hasServerAssistantApi || !runId || currentRunId.value === runId) return
  await observeAssistantRun(runId, {
    scope: normalizedScope.value,
    initialHistoryId: historyId,
    triggeringUserMessage: null,
    baseTurns: turns.value.slice(),
    isReconnect: true,
  })
}

/** 显式停止当前正在后台运行的 AI 助手任务，保留已完成子用例与终态摘要。 */
async function cancelRun() {
  const runId = currentRunId.value
  if (!runId || cancelling.value || typeof cancelAssistantRun !== 'function') return
  cancelling.value = true
  try {
    await cancelAssistantRun(runId)
  } catch (failure) {
    if (!unmounted) {
      error.value = `停止失败：${describeError(failure)}`
      cancelling.value = false
    }
  }
}

/** 兼容旧版 /api/tasks/chat 的流式回退路径（旧后端返回 404/405 或测试环境仅桩旧接口时启用）。 */
async function runLegacyChat(params: {
  executionId: string | null
  taskId: string | undefined
  previous: TaskChatMessage[]
  message: TaskChatMessage
  context: TaskChatMessage[]
  generation: number
}) {
  const key = params.executionId ? chatTranscriptKey(props.scope, params.executionId) : undefined
  const updated = [...params.previous.slice(-39), params.message]
  persistConversation(key, updated)
  legacyAbort?.abort()
  const controller = typeof AbortController === 'function' ? new AbortController() : null
  legacyAbort = controller
  try {
    const response = await chatWithAssistant(
      params.taskId,
      params.context,
      text => {
        if (unmounted || controller?.signal.aborted || params.generation !== sessionGeneration) return
        if (text) stopDotAnimation()
        partial.value = text
      },
      {
        currentTest: resolveCurrentTest(),
        signal: controller?.signal,
        onStatus: status => {
          if (unmounted || controller?.signal.aborted || params.generation !== sessionGeneration) return
          statusPhase.value = status.phase
          if (!partial.value && dotTimer === undefined) startDotAnimation()
        },
      },
    )
    const completed: TaskChatMessage[] = [
      ...params.previous.slice(-38),
      params.message,
      { role: 'assistant', content: response },
    ]
    persistConversation(key, completed, true)
    if (unmounted || controller?.signal.aborted || params.generation !== sessionGeneration) return
    turns.value = completed
  } catch (failure) {
    if (!unmounted && !controller?.signal.aborted && params.generation === sessionGeneration) {
      error.value = describeError(failure)
    }
  } finally {
    if (legacyAbort === controller) {
      legacyAbort = null
      if (params.generation === sessionGeneration) {
        stopDotAnimation()
        statusPhase.value = null
        partial.value = ''
        liveBlocks.value = []
        sending.value = false
        emit('busy', false)
        if (!unmounted) syncConversation()
      }
    }
  }
}

/** Prevent duplicate sends without blocking testing or the summary stream. */
async function send() {
  const question = input.value.trim()
  if (!question || sending.value) return
  const generation = sessionGeneration
  // 用户发出新对话后无条件重新锚定并自动弹回最底部，确保立即看到刚发出的消息与 AI 回复
  pinnedToBottom.value = true
  lastScrollTop = output.value?.scrollTop ?? 0
  const executionId = activeExecutionId
  const taskId = props.taskId === executionId ? props.taskId : undefined
  const previous = turns.value.slice()
  const message: TaskChatMessage = { role: 'user', content: question }
  // 按对话轮数判断：发送新消息后上下文对话 >= 5 轮即立刻清空旧缓存，仅保留发送新消息的前 1 轮对话
  const pruned = pruneContextForNewMessage(previous, message)
  const effectiveBaseTurns = pruned.baseTurns
  turns.value = pruned.displayTurns
  if (pruned.compressed) {
    if (executionId) {
      persistConversation(chatTranscriptKey(props.scope, executionId), pruned.displayTurns)
    }
    resolveToastStore()?.push(
      'info',
      '已压缩当前对话记录',
      `上下文对话已达 ${CONTEXT_TRIGGER_ROUNDS} 轮，已清空 ${pruned.archivedRounds} 轮旧缓存并仅保留上一轮对话。`,
    )
  }
  input.value = ''

  const context: TaskChatMessage[] = [
    ...effectiveBaseTurns.map(turn => ({
      role: turn.role,
      content: turn.content.slice(0, 16000),
    })),
    { role: message.role, content: message.content.slice(0, 16000) },
  ]
  // 仅防极端超长报文越过后端 200k 安全上限（不按短字符数提前截断正常 1~7 轮对话）
  let totalContextChars = context.reduce((sum, turn) => sum + turn.content.length, 0)
  while (totalContextChars > 195_000 && context.length > 3) {
    const removed = context.shift()
    totalContextChars -= removed?.content.length ?? 0
  }

  sending.value = true
  statusPhase.value = 'thinking'
  liveBlocks.value = []
  liveMemoryRefs.value = []
  startDotAnimation()
  emit('busy', true)
  modelMenu.value?.hidePopover?.()
  partial.value = ''
  error.value = ''
  snapToBottom()

  if (pendingModel && !(await pendingModel)) {
    if (generation === sessionGeneration) {
      stopDotAnimation()
      statusPhase.value = null
      sending.value = false
      emit('busy', false)
    }
    return
  }
  if (unmounted || generation !== sessionGeneration) return

  if (!hasServerAssistantApi) {
    await runLegacyChat({
      executionId,
      taskId,
      previous: effectiveBaseTurns,
      message,
      context,
      generation,
    })
    return
  }

  const scope = normalizedScope.value
  try {
    const started = await startAssistantRun({
      scope,
      history_id: executionId,
      task_id: taskId ?? null,
      messages: context.map(item => ({ role: item.role, content: item.content })),
      current_test: (resolveCurrentTest() as Record<string, unknown> | null) ?? null,
      settings: props.settings ?? null,
      model: model.value || null,
      base_catalog: props.baseCatalog ?? null,
      ephemeral_api_key: props.ephemeralApiKey ?? null,
    })
    if (unmounted) {
      // 页面在启动响应返回前已卸载：记录运行句柄供切回后自动续接，绝不启动孤立观察流。
      workbenchRuns?.setActiveAssistantRun(scope, started.run_id)
      return
    }
    if (generation !== sessionGeneration) {
      // 发送期间用户已切换历史或重置草稿：不污染当前新线程，后台运行仍由服务端持久化。
      return
    }
    await observeAssistantRun(started.run_id, {
      scope,
      initialHistoryId: started.history_id ?? executionId,
      triggeringUserMessage: message,
      baseTurns: effectiveBaseTurns,
      isReconnect: false,
      alreadyCompressedOnSend: pruned.compressed,
    })
  } catch (failure) {
    if (unmounted || generation !== sessionGeneration) return
    if (isApiStatus(failure, [404, 405])) {
      await runLegacyChat({
        executionId,
        taskId,
        previous: effectiveBaseTurns,
        message,
        context,
        generation,
      })
      return
    }
    error.value = describeError(failure)
    stopDotAnimation()
    statusPhase.value = null
    partial.value = ''
    liveBlocks.value = []
    sending.value = false
    emit('busy', false)
    syncConversation()
  }
}

watch([turns, partial, liveBlocks, sending, statusPhase, error], () => scrollToBottom(), { flush: 'post' })

/** Send on plain Enter while preserving Shift+Enter newlines and IME composition. */
function onInputKeydown(event: KeyboardEvent) {
  if (event.key !== 'Enter' || event.shiftKey || event.isComposing || event.keyCode === 229) return
  event.preventDefault()
  void send()
}
/** 点击快捷选项时将对应提示词写入输入框并聚焦，供用户完善后手动发送（绝不自动提交）。 */
function fillPrompt(promptText: string): void {
  const cleaned = promptText.trim()
  if (!cleaned) return
  input.value = cleaned
  requestAnimationFrame(() => {
    const el = textareaEl.value
    if (!el) return
    el.focus()
    const end = el.value.length
    el.setSelectionRange?.(end, end)
  })
}

/** 点击快捷选项：支持直接触发（如工作台两步测试按钮）或写入输入框供用户补充后再发送。 */
function handleQuickPromptClick(item: ChatQuickPrompt): void {
  if (item.disabled || sending.value) return
  if (item.autoSend) {
    const base = item.prompt.trim()
    if (!base) return
    const userDraft = input.value.trim()
    let combined = base
    if (userDraft && userDraft !== base) {
      combined = /补充要求[：:]$/.test(base) ? `${base}${userDraft}` : `${base}\n补充要求：${userDraft}`
    } else if (/补充要求[：:]$/.test(base)) {
      combined = base.replace(/\s*补充要求[：:]$/, '').trim()
    }
    askPrompt(combined)
    return
  }
  fillPrompt(item.prompt)
}

/** 供宿主工作台一键带入节点级证据并自动发起提问（如「让 Agent 解释」）。 */
function askPrompt(question: string): void {
  const cleaned = question.trim()
  if (!cleaned) return
  if (sending.value) {
    input.value = cleaned
    return
  }
  input.value = cleaned
  void send()
}

function emitRememberTurn(turn: TaskChatMessage, index: number): void {
  let previousUserTurn: TaskChatMessage | null = null
  for (let i = index - 1; i >= 0; i--) {
    if (turns.value[i]?.role === 'user') {
      previousUserTurn = turns.value[i]
      break
    }
  }
  emit('remember-turn', { turn, index, previousUserTurn })
}

defineExpose({ askPrompt, fillPrompt })
</script>

<template>
  <section
    class="task-chat"
    :class="{ 'is-empty': !displayTurns.length && !sending && !error }"
    aria-labelledby="task-ai-heading"
  >
    <div class="ai-top-bar">
      <header class="ai-heading">
        <h2 id="task-ai-heading">
          <AssistantAvatar :size="30" :state="avatarState" />
          <span>{{ COPY.assistant.heading }}</span>
        </h2>
      </header>
      <slot name="context-banner" />
    </div>
    <div ref="output" class="ai-output scroll-y" role="region" aria-label="AI 对话输出" tabindex="0" @scroll="onOutputScroll">
      <div class="chat-transcript">
        <article
          v-for="({ turn, multiRound }, index) in displayTurns"
          :key="turn.id || index"
          class="chat-turn"
          :data-role="turn.role"
          :aria-label="turn.role === 'user' ? '我的提问' : 'AI 回复'"
        >
          <AiMarkdown v-if="turn.role === 'assistant'" :text="turn.content" />
          <p v-else>{{ turn.content }}</p>
          <div v-if="turn.role === 'assistant' && turn.blocks?.length" class="case-link-list" role="list" aria-label="子用例回放链接">
            <button
              v-for="block in turn.blocks"
              :key="`${block.scope}:${block.history_id}:${block.round}:${block.case_id}`"
              type="button"
              class="case-link-chip"
              :data-tone="block.tone"
              :data-case-id="block.case_id"
              :aria-current="activeCaseId === block.case_id ? 'true' : undefined"
              :title="`查看用例回放：${block.label}`"
              @click="emit('select-case', block)"
            >
              <span v-if="block.round > 1 || multiRound" class="case-link-round">R{{ block.round }}</span>
              <span class="case-link-label truncate">{{ block.label }}</span>
              <span class="case-link-status">{{ block.status }}</span>
            </button>
          </div>
          <div v-if="turn.role === 'assistant' && turn.memoryRefs?.length" class="memory-ref-list" role="list" aria-label="引用的历史验收发现证据">
            <button
              v-for="refBlock in turn.memoryRefs"
              :key="`${refBlock.memory_id}:${refBlock.run_id}`"
              type="button"
              class="memory-ref-chip"
              :class="{ 'is-historical': refBlock.is_historical_observation }"
              data-testid="memory-ref-chip"
              :data-run-id="refBlock.run_id"
              :data-memory-id="refBlock.memory_id"
              :title="refBlock.scope_note || `${COPY.projectMemory.viewSourceEvidence}：${refBlock.label}`"
              @click="emit('select-memory-ref', refBlock)"
            >
              <ExternalLink :size="11" aria-hidden="true" />
              <span v-if="refBlock.prompt_tag" class="memory-ref-tag mono">[{{ refBlock.prompt_tag }}]</span>
              <span class="memory-ref-label truncate">{{ refBlock.label }}</span>
              <span v-if="refBlock.catalog_version != null" class="memory-ref-meta mono">v{{ refBlock.catalog_version }}</span>
              <span v-if="refBlock.is_historical_observation" class="memory-ref-badge">{{ COPY.projectMemory.historicalBadge }}</span>
            </button>
          </div>
          <div
            v-if="(turn.role === 'assistant' || allowRemember) && turn.content.trim()"
            class="turn-actions"
            :class="{ 'is-assistant': turn.role === 'assistant' }"
          >
            <button
              v-if="turn.role === 'assistant'"
              type="button"
              class="turn-copy-btn"
              :class="{ 'is-copied': copiedTurnKey === (turn.id || `idx:${index}`) }"
              data-testid="btn-copy-turn"
              :aria-label="copiedTurnKey === (turn.id || `idx:${index}`) ? '已复制该条回复' : '复制该条回复'"
              :title="copiedTurnKey === (turn.id || `idx:${index}`) ? '已复制' : '复制该条消息'"
              @click="copyAssistantTurn(turn, index)"
            >
              <Check v-if="copiedTurnKey === (turn.id || `idx:${index}`)" :size="11" aria-hidden="true" />
              <Copy v-else :size="11" aria-hidden="true" />
              <span>{{ copiedTurnKey === (turn.id || `idx:${index}`) ? '已复制' : '复制' }}</span>
            </button>
            <button
              v-if="allowRemember"
              type="button"
              class="turn-remember-btn"
              data-testid="btn-remember-turn"
              :title="COPY.projectMemory.rememberTurn"
              @click="emitRememberTurn(turn, index)"
            >
              <BookmarkPlus :size="12" aria-hidden="true" />
              <span>{{ COPY.projectMemory.rememberTurn }}</span>
            </button>
          </div>
        </article>
        <article
          v-if="sending"
          class="chat-turn"
          data-role="assistant"
          role="status"
          aria-label="AI 正在回复"
        >
          <AiMarkdown v-if="partial" :text="partial" />
          <p v-else class="chat-status-line" :data-phase="statusPhase || 'thinking'">
            <LazyStatusSvg
              :variant="statusPhase === 'testing' ? 'testing' : 'thinking'"
              :size="15"
            />
            <span class="chat-status-label">{{ statusLabel }}</span><span class="chat-status-dots" aria-hidden="true">{{ statusDots }}</span>
          </p>
          <div v-if="liveBlocks.length" class="case-link-list" role="list" aria-label="实时子用例回放链接">
            <button
              v-for="block in liveBlocks"
              :key="`${block.scope}:${block.history_id}:${block.round}:${block.case_id}`"
              type="button"
              class="case-link-chip"
              :data-tone="block.tone"
              :data-case-id="block.case_id"
              :aria-current="activeCaseId === block.case_id ? 'true' : undefined"
              :title="`查看用例回放：${block.label}`"
              @click="emit('select-case', block)"
            >
              <span v-if="block.round > 1 || liveHasMultipleRounds" class="case-link-round">R{{ block.round }}</span>
              <span class="case-link-label truncate">{{ block.label }}</span>
              <span class="case-link-status">{{ block.status }}</span>
            </button>
          </div>
          <div v-if="liveMemoryRefs.length" class="memory-ref-list" role="list" aria-label="实时引用的历史发现证据">
            <button
              v-for="refBlock in liveMemoryRefs"
              :key="`${refBlock.memory_id}:${refBlock.run_id}`"
              type="button"
              class="memory-ref-chip"
              :class="{ 'is-historical': refBlock.is_historical_observation }"
              data-testid="memory-ref-chip"
              @click="emit('select-memory-ref', refBlock)"
            >
              <ExternalLink :size="11" aria-hidden="true" />
              <span v-if="refBlock.prompt_tag" class="memory-ref-tag mono">[{{ refBlock.prompt_tag }}]</span>
              <span class="memory-ref-label truncate">{{ refBlock.label }}</span>
            </button>
          </div>
        </article>
        <p v-if="error" class="chat-error" role="alert">{{ error }}</p>
      </div>
    </div>
    <div class="composer-dock">
      <div
        v-if="quickPrompts && quickPrompts.length > 0"
        class="quick-prompts-bar"
        role="group"
        aria-label="快捷提问选项"
        data-testid="quick-prompts-bar"
      >
        <button
          v-for="item in quickPrompts"
          :key="item.id"
          type="button"
          class="quick-prompt-chip"
          :class="{ 'is-primary': item.primary }"
          :disabled="sending || Boolean(item.disabled)"
          :data-prompt-id="item.id"
          data-testid="quick-prompt-chip"
          :title="item.title || item.prompt"
          @click="handleQuickPromptClick(item)"
        >
          {{ item.label }}
        </button>
      </div>
      <form class="composer" aria-label="AI 对话" @submit.prevent="send">
        <textarea
          ref="textareaEl"
          v-model="input"
          class="textarea"
          rows="1"
          maxlength="4000"
          :placeholder="COPY.assistant.inputPlaceholder"
          :aria-label="COPY.assistant.inputPlaceholder"
          data-testid="chat-input"
          @keydown="onInputKeydown"
        />
        <div class="chat-actions">
          <button ref="trigger" class="btn btn-ghost btn-sm model-choice" type="button" :popovertarget="menuId"
            :aria-label="`对话模型：${model || '默认模型'}`" :disabled="modelDisabled" @click="loadModels(false)">
            <span class="truncate">{{ model || '默认模型' }}</span><ChevronDown :size="13" aria-hidden="true" />
          </button>
          <div :id="menuId" ref="modelMenu" class="model-menu" popover="auto" role="group" aria-label="切换对话模型">
            <button v-for="item in modelOptions" :key="item" class="model-option" type="button" :aria-pressed="model === item"
              :disabled="modelDisabled" :title="item" @click="selectModel(item)">
              <span class="truncate">{{ item }}</span><Check v-if="model === item" :size="14" aria-hidden="true" />
            </button>
            <p v-if="loadingModels" class="hint model-loading" role="status">正在加载模型…</p>
            <div class="custom-model">
              <input v-model.trim="customModel" class="input" maxlength="120" aria-label="模型名称" placeholder="模型名称"
                :disabled="modelDisabled" @keydown.enter.prevent="selectModel(customModel)" />
              <button class="btn btn-sm btn-icon" type="button" aria-label="刷新模型列表" title="重新拉取模型列表"
                :disabled="modelDisabled || loadingModels" @click="loadModels(true)"><RefreshCw :size="13" :class="{ spinning: loadingModels }" aria-hidden="true" /></button>
              <button class="btn btn-sm btn-icon" type="button" aria-label="应用模型" title="应用模型"
                :disabled="modelDisabled || !customModel" @click="selectModel(customModel)"><Check :size="14" aria-hidden="true" /></button>
            </div>
          </div>
          <button
            v-if="sending && currentRunId"
            class="btn btn-ghost btn-icon chat-cancel"
            type="button"
            aria-label="停止"
            title="停止当前 AI 运行"
            :disabled="cancelling"
            @click="cancelRun"
          ><Square :size="13" aria-hidden="true" /></button>
          <button
            v-else
            class="btn btn-primary btn-icon chat-send"
            type="submit"
            aria-label="发送"
            title="发送"
            data-testid="chat-send-btn"
            :disabled="sending || !input.trim()"
          ><ArrowUp :size="17" aria-hidden="true" /></button>
        </div>
      </form>
    </div>
  </section>
</template>

<style scoped>
.task-chat {
  display: grid;
  grid-template-rows: auto minmax(0, 1fr) auto;
  flex: 1;
  height: 100%;
  min-width: 0;
  min-height: 0;
  padding: 9px 18px 10px;
  background: var(--bg-surface);
  container-type: size;
}
.task-chat.is-empty .ai-output {
  padding: 0;
  overflow: hidden;
}
.ai-top-bar { display: flex; flex-direction: column; min-width: 0; }
.ai-heading { display: flex; align-items: center; gap: 8px; min-height: 32px; }
.ai-heading h2 { display: inline-flex; align-items: center; gap: 8px; font-size: 15px; margin: 0; }
.ai-output { min-width: 0; padding: 6px clamp(12px, 5cqw, 48px) 10px; overscroll-behavior: contain; scrollbar-gutter: stable both-edges; }
.ai-output:focus-visible { outline: 1px solid var(--accent); outline-offset: -1px; }
.chat-transcript { width: min(100%, 850px); margin-inline: auto; display: flex; flex-direction: column; gap: 8px; }
.chat-turn {
  padding: 9px 12px;
  border: 1px solid var(--border-subtle);
  border-radius: 11px 7px 12px 8px / 8px 12px 7px 11px;
}
.chat-turn[data-role='user'] {
  background: color-mix(in srgb, var(--accent) 6%, var(--bg-canvas));
  border-color: color-mix(in srgb, var(--accent) 20%, var(--border-subtle));
}
.chat-turn[data-role='assistant'] {
  background: color-mix(in srgb, var(--text-primary) 3%, var(--bg-canvas));
  border-color: var(--border-subtle);
}
.chat-turn > p { margin: 0; white-space: pre-wrap; overflow-wrap: anywhere; }
.case-link-list {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  margin-top: 8px;
}
.case-link-chip {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  max-width: 100%;
  min-height: 26px;
  padding: 3px 9px;
  border: 1px solid var(--border-default);
  border-radius: 999px;
  background: var(--bg-subtle);
  color: var(--text-primary);
  font-size: 12px;
  line-height: 1.3;
  transition: border-color var(--motion-fast, 140ms) ease, background var(--motion-fast, 140ms) ease;
}
.case-link-chip:hover {
  background: var(--bg-hover);
  border-color: var(--border-strong);
}
.case-link-chip[aria-current='true'] {
  border-color: var(--ink-blue);
  background: var(--accent-soft);
  box-shadow: none;
}
.case-link-chip[data-tone='success'] {
  border-color: var(--success-border);
  background: var(--success-soft);
}
.case-link-chip[data-tone='danger'] {
  border-color: var(--danger-border);
  background: var(--danger-soft);
}
.case-link-chip[data-tone='warning'] {
  border-color: var(--warning-border);
  background: var(--warning-soft);
}
.case-link-chip[data-tone='info'] {
  border-color: var(--info-border);
  background: var(--info-soft);
}
.case-link-round {
  flex: none;
  padding: 0 5px;
  border-radius: 999px;
  background: var(--bg-surface);
  color: var(--text-secondary);
  font-family: var(--font-mono);
  font-size: 10.5px;
}
.case-link-label {
  min-width: 0;
  max-width: 260px;
}
.case-link-status {
  flex: none;
  font-family: var(--font-mono);
  font-size: 11px;
  color: var(--text-secondary);
}
.case-link-chip[data-tone='success'] .case-link-status { color: var(--success); }
.case-link-chip[data-tone='danger'] .case-link-status { color: var(--danger); }
.case-link-chip[data-tone='warning'] .case-link-status { color: var(--warning); }
.case-link-chip[data-tone='info'] .case-link-status { color: var(--info); }
.memory-ref-list {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  margin-top: 8px;
}
.memory-ref-chip {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  max-width: 100%;
  min-height: 25px;
  padding: 2px 9px;
  border: 1.2px solid var(--info-border);
  border-radius: 999px;
  background: var(--info-soft);
  color: var(--text-primary);
  font-size: 11.5px;
  cursor: pointer;
}
.memory-ref-chip:hover {
  border-color: var(--accent);
  color: var(--accent);
}
.memory-ref-chip.is-historical {
  border-color: var(--warning-border);
  background: var(--warning-soft);
}
.memory-ref-tag,
.memory-ref-meta {
  font-size: 10.5px;
  color: var(--text-secondary);
}
.memory-ref-label {
  min-width: 0;
  max-width: 240px;
}
.memory-ref-badge {
  font-size: 10px;
  padding: 0 5px;
  border-radius: 999px;
  background: var(--bg-surface);
  color: var(--warning);
  font-weight: 600;
}
.turn-actions {
  display: flex;
  align-items: center;
  justify-content: flex-end;
  gap: 6px;
  margin-top: 6px;
  opacity: 0.72;
  transition: opacity var(--motion-fast, 140ms) ease;
}
.turn-actions.is-assistant {
  justify-content: flex-start;
}
.chat-turn:hover .turn-actions,
.chat-turn:focus-within .turn-actions {
  opacity: 1;
}
.turn-copy-btn {
  display: inline-flex;
  align-items: center;
  gap: 3px;
  height: 21px;
  padding: 0 7px;
  border: 1px solid transparent;
  border-radius: 999px;
  background: transparent;
  color: var(--text-tertiary);
  font-size: 10.5px;
  line-height: 1;
  cursor: pointer;
  transition: color var(--motion-fast, 140ms) ease, background var(--motion-fast, 140ms) ease, border-color var(--motion-fast, 140ms) ease;
}
.turn-copy-btn:hover {
  border-color: var(--border-subtle);
  background: var(--bg-surface);
  color: var(--text-primary);
}
.turn-copy-btn.is-copied {
  border-color: var(--success-border);
  background: var(--success-soft);
  color: var(--success);
}
.turn-remember-btn {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  padding: 2px 8px;
  border: 1px solid var(--border-subtle);
  border-radius: 999px;
  background: var(--bg-surface);
  color: var(--text-secondary);
  font-size: 11px;
  cursor: pointer;
}
.turn-remember-btn:hover {
  border-color: var(--accent);
  color: var(--accent);
  background: var(--accent-soft);
}
.chat-status-line {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  color: var(--text-secondary);
  font-size: 12.5px;
}
.chat-status-line[data-phase='reading_data'],
.chat-status-line[data-phase='testing'] {
  color: var(--assistant-color, var(--accent));
}
.chat-status-line[data-phase='cooling_down'] {
  color: var(--warning);
}
.chat-status-dots {
  display: inline-block;
  min-width: 1.5em;
  text-align: left;
  font-family: var(--font-mono);
}
.chat-error { color: var(--danger); }
.composer-dock {
  justify-self: center;
  align-self: end;
  width: min(100%, 850px);
  display: flex;
  flex-direction: column;
  gap: 6px;
  margin-top: 6px;
}
.quick-prompts-bar {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 5px;
}
.quick-prompt-chip {
  border: 1.3px solid var(--ink-stroke);
  border-radius: 999px;
  background: var(--bg-canvas);
  color: var(--text-primary);
  font-size: 11.5px;
  font-weight: 600;
  padding: 3px 10px;
  cursor: pointer;
  line-height: 1.35;
  transition: border-color var(--motion-fast, 140ms) ease, background var(--motion-fast, 140ms) ease, color var(--motion-fast, 140ms) ease;
}
.quick-prompt-chip:hover:not(:disabled) {
  border-color: var(--accent);
  color: var(--accent);
  background: var(--accent-soft);
}
.quick-prompt-chip.is-primary {
  border-color: var(--accent);
  background: var(--accent-soft);
  color: var(--accent);
}
.quick-prompt-chip.is-primary:hover:not(:disabled) {
  background: var(--action-fill);
  border-color: var(--ink-stroke);
  color: var(--text-on-accent);
}
.quick-prompt-chip:disabled {
  opacity: 0.5;
  cursor: not-allowed;
}
.composer {
  width: 100%;
  padding: 4px 7px 6px;
  border-style: solid;
  border-width: var(--ink-border-thin);
  border-color: var(--ink-stroke);
  border-radius: var(--radius-ink-lg);
  background: var(--bg-surface);
}
.composer:focus-within { border-color: var(--ink-blue); }
.composer textarea {
  display: block;
  min-height: 28px;
  max-height: clamp(28px, calc(100cqh - 95px), 92px);
  field-sizing: content;
  overflow-y: auto;
  padding: 4px;
  border: 0;
  background: transparent;
  resize: none;
}
.composer textarea:focus { box-shadow: none; }
.chat-actions { display: flex; align-items: center; justify-content: flex-end; gap: 6px; min-width: 0; }
.model-choice { min-width: 0; max-width: min(240px, calc(100% - 34px)); }
.model-choice svg, .model-option svg { flex: none; }
.chat-send,
.chat-cancel { flex: none; width: 28px; height: 28px; border-radius: 50%; }
.chat-cancel {
  border: 1px solid var(--danger-border);
  background: var(--danger-soft);
  color: var(--danger);
}
.chat-cancel:hover:not(:disabled) {
  border-color: var(--danger);
}
.model-menu {
  position: fixed;
  inset: auto;
  position-area: top span-left;
  position-try-fallbacks: flip-inline;
  justify-self: end;
  align-self: end;
  width: min(260px, calc(100vw - 24px));
  max-height: min(260px, 50dvh);
  margin: 0 0 6px;
  padding: 4px;
  overflow: auto;
  border-style: solid;
  border-width: var(--ink-border-width);
  border-color: var(--ink-stroke);
  border-radius: var(--radius-ink-md);
  background: var(--bg-surface);
  color: var(--text-primary);
  box-shadow: none;
}
.model-option { display: flex; align-items: center; justify-content: space-between; gap: 8px; width: 100%; min-height: 30px; padding: 4px 8px; border: 0; border-radius: var(--radius-sm); background: transparent; color: inherit; text-align: left; }
.model-option:hover:not(:disabled) { background: var(--bg-hover); }
.model-option[aria-pressed='true'] { color: var(--accent); }
.custom-model { display: flex; align-items: center; gap: 4px; padding: 4px; }
.custom-model .input { min-width: 0; }
.custom-model .btn { flex: none; }
.model-loading { margin: 4px 8px; }
</style>
