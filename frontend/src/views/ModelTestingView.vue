<script setup lang="ts">
/**
 * 大模型测试工作台（scope="model_testing"）：
 * 1) 接入共享 TestWorkspace（results-max=1400），提供左侧持久化探测历史、中间输入配置、右侧能力矩阵与底部智能助手 Agent；
 * 2) 探测由后端 ModelTestManager 持久化后台执行，切页仅断开本地观察流、绝不取消在跑任务；
 * 3) 临时 API Key 仅驻留前端内存与 Pinia 工作台仓库，绝不写入 localStorage 或后端数据库；
 * 4) 支持 AI 助手多轮编排进度同步、子用例链接只读回放锁定及显式「再次测试」重置为全新空白对话。
 */

import { computed, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import AppModal from '@/components/AppModal.vue'
import HistoryList from '@/components/HistoryList.vue'
import TaskChat, { type ChatQuickPrompt } from '@/components/TaskChat.vue'
import TestWorkspace from '@/components/TestWorkspace.vue'
import ModelCapabilityTable from '@/components/model-testing/ModelCapabilityTable.vue'
import ModelDetailPanel from '@/components/model-testing/ModelDetailPanel.vue'
import ModelTestingInputPane from '@/components/model-testing/ModelTestingInputPane.vue'
import ModelTestingStatusBanners from '@/components/model-testing/ModelTestingStatusBanners.vue'
import '@/components/model-testing/modelTestingShared.css'
import { useModelTestingFilters } from '@/composables/useModelTestingFilters'
import { useModelTestingHistory } from '@/composables/useModelTestingHistory'
import { useModelTestingRunner } from '@/composables/useModelTestingRunner'
import { useUrlPrefix } from '@/composables/useUrlPrefix'
import { describeError } from '@/api/client'
import { discoverProviderModels, getLLMConfig } from '@/api/endpoints'
import type {
  LLMConfig,
  ModelDiscoverResult,
  ModelProfile,
  ModelProtocol,
  ModelTestRunDetail,
  ModelTestRunListItem,
  ProbeCheckName,
} from '@/api/types'
import { buildModelTestingContext } from '@/lib/assistantContext'
import {
  ALL_CHECK_NAMES,
  createDefaultChecks,
  normalizeOrigin,
  type ModelTestingFormState,
} from '@/lib/modelTesting'
import { modelTestingSettings } from '@/lib/testSettings'
import { urlSuffix } from '@/lib/urlPrefixes'
import {
  type ModelTestingReadonlyReplay,
  useModelTestingWorkbenchStore,
} from '@/stores/modelTestingWorkbench'
import { useOptionalAppResourcesStore } from '@/stores/appResources'
import { useToastStore } from '@/stores/toasts'
import { useOptionalWorkbenchRunsStore } from '@/stores/workbenchRuns'

const resolveWorkbenchRuns = useOptionalWorkbenchRunsStore

function resolveWorkbenchStore() {
  if (typeof useModelTestingWorkbenchStore !== 'function') return null
  try {
    return useModelTestingWorkbenchStore()
  } catch {
    return null
  }
}

const workbenchRuns = resolveWorkbenchRuns()
const workbenchStore = resolveWorkbenchStore()
const toast = useToastStore()
const taskChatRef = ref<{ askPrompt: (q: string) => void } | null>(null)

/** 接入表单状态：API Key 仅保留在内存与 Pinia 仓库中，绝不写入 localStorage。 */
const form = reactive<ModelTestingFormState>({
  baseUrl: workbenchStore?.baseUrl ?? '',
  apiKey: workbenchStore?.apiKey ?? '',
  useSavedKey: workbenchStore?.useSavedKey ?? false,
  protocol: (workbenchStore?.protocol ?? 'auto') as ModelProtocol,
  timeoutSeconds: workbenchStore?.timeoutSeconds ?? 25,
})

const showKey = ref(false)
const savedConfig = ref<LLMConfig | null>(null)
const discovering = ref(false)
const clearConfirmOpen = ref(false)
const chatBusy = ref(false)

/** 后台持久化探测与历史状态。 */
const history = ref<ModelTestRunListItem[]>(workbenchStore ? [...workbenchStore.history] : [])
const activeRunId = ref<string | null>(workbenchStore?.activeRunId ?? null)
const activeHistoryId = ref<string | null>(workbenchStore?.activeHistoryId ?? null)
const currentRun = ref<ModelTestRunDetail | null>(workbenchStore?.currentRun ?? null)
const draftVersion = ref(workbenchStore?.draftVersion ?? 0)
const readonlyReplay = ref<ModelTestingReadonlyReplay | null>(
  workbenchStore?.readonlyReplay ? { ...workbenchStore.readonlyReplay } : null,
)
const isReadOnlyReplay = computed(() => readonlyReplay.value !== null)

const discoverMeta = ref<Omit<ModelDiscoverResult, 'models'> | null>(
  workbenchStore?.discoverMeta ? { ...workbenchStore.discoverMeta } : null,
)
const models = ref<ModelProfile[]>(workbenchStore ? [...workbenchStore.models] : [])
const selectedIds = ref<string[]>(workbenchStore ? [...workbenchStore.selectedIds] : [])
const activeModelId = ref<string | null>(workbenchStore?.activeModelId ?? null)

/** 可勾选的探测能力模块，后续扩展新探测项时只需在 modelTesting.ts 追加。 */
const checks = reactive<Record<ProbeCheckName, boolean>>(
  workbenchStore
    ? {
        availability: workbenchStore.checks.availability,
        tool_calling: workbenchStore.checks.tool_calling,
        input_modalities: workbenchStore.checks.input_modalities,
        output_modalities: workbenchStore.checks.output_modalities,
        streaming: workbenchStore.checks.streaming,
        structured_output: workbenchStore.checks.structured_output,
      }
    : createDefaultChecks(),
)

let unmounted = false
let discoverAbort: AbortController | null = null
let discoverGeneration = 0

const effectiveTimeoutSeconds = computed(() => {
  const configured =
    typeof modelTestingSettings === 'object' && modelTestingSettings
      ? modelTestingSettings.timeoutSeconds
      : undefined
  return typeof configured === 'number' && Number.isFinite(configured) ? configured : form.timeoutSeconds
})

const effectiveConcurrency = computed(() => {
  const configured =
    typeof modelTestingSettings === 'object' && modelTestingSettings
      ? modelTestingSettings.concurrency
      : undefined
  return typeof configured === 'number' && Number.isFinite(configured) ? configured : 4
})

const effectiveCooldownMs = computed(() => {
  const configured =
    typeof modelTestingSettings === 'object' && modelTestingSettings
      ? modelTestingSettings.cooldownMs
      : undefined
  return typeof configured === 'number' && Number.isFinite(configured) ? configured : 500
})

if (typeof modelTestingSettings === 'object' && modelTestingSettings) {
  watch(
    () => modelTestingSettings.timeoutSeconds,
    (value) => {
      if (typeof value === 'number' && Number.isFinite(value)) {
        form.timeoutSeconds = value
      }
    },
  )
}

const {
  urlPrefix,
  effectiveUrl: effectiveBaseUrl,
  selectUrlPrefix,
} = useUrlPrefix(
  {
    get: () => form.baseUrl,
    set: (value) => {
      form.baseUrl = value
    },
  },
  {
    initialPrefix: workbenchStore?.urlPrefix ?? '',
    isLocked: () => isReadOnlyReplay.value,
  },
)

/** 仅当填写地址与系统设置同源且系统已保存密钥时，才允许复用同源密钥。 */
const canReuseSavedKey = computed(() => {
  if (!savedConfig.value?.has_api_key || !savedConfig.value.base_url) return false
  if (!effectiveBaseUrl.value) return true
  return normalizeOrigin(effectiveBaseUrl.value) === normalizeOrigin(savedConfig.value.base_url)
})

const reuseSavedKeyActive = computed(
  () => form.useSavedKey && canReuseSavedKey.value && !form.apiKey.trim(),
)

const enabledChecks = computed<ProbeCheckName[]>(() =>
  (Object.keys(checks) as ProbeCheckName[]).filter((key) => checks[key]),
)

const filters = useModelTestingFilters({
  models,
  selectedIds,
  isReadOnlyReplay,
  initial: workbenchStore
    ? {
        searchQuery: workbenchStore.searchQuery,
        categoryFilter: workbenchStore.categoryFilter,
        availabilityFilter: workbenchStore.availabilityFilter,
        toolFilter: workbenchStore.toolFilter,
        inputModalityFilter: workbenchStore.inputModalityFilter,
        outputModalityFilter: workbenchStore.outputModalityFilter,
      }
    : undefined,
})

let historyCtrl!: ReturnType<typeof useModelTestingHistory>

/** 将当前页面状态同步到内存 Pinia 仓库，保障路由切换后状态完整无损且绝不触碰 localStorage。 */
function syncToStore() {
  if (!workbenchStore) return
  workbenchStore.baseUrl = form.baseUrl
  workbenchStore.urlPrefix = urlPrefix.value
  workbenchStore.apiKey = form.apiKey
  workbenchStore.useSavedKey = form.useSavedKey
  workbenchStore.protocol = form.protocol
  workbenchStore.timeoutSeconds = form.timeoutSeconds
  for (const key of ALL_CHECK_NAMES) {
    workbenchStore.checks[key] = checks[key]
  }
  workbenchStore.discoverMeta = discoverMeta.value ? { ...discoverMeta.value } : null
  workbenchStore.models = [...models.value]
  workbenchStore.selectedIds = [...selectedIds.value]
  workbenchStore.activeModelId = activeModelId.value
  workbenchStore.searchQuery = filters.searchQuery.value
  workbenchStore.categoryFilter = filters.categoryFilter.value
  workbenchStore.availabilityFilter = filters.availabilityFilter.value
  workbenchStore.toolFilter = filters.toolFilter.value
  workbenchStore.inputModalityFilter = filters.inputModalityFilter.value
  workbenchStore.outputModalityFilter = filters.outputModalityFilter.value
  workbenchStore.history = [...history.value]
  workbenchStore.activeRunId = activeRunId.value
  workbenchStore.activeHistoryId = activeHistoryId.value
  workbenchStore.currentRun = currentRun.value
  workbenchStore.readonlyReplay = readonlyReplay.value ? { ...readonlyReplay.value } : null
  workbenchStore.draftVersion = draftVersion.value
  workbenchStore.liveProgress.stage = runner.liveStage.value
  workbenchStore.liveProgress.currentRound = runner.currentRound.value
  workbenchStore.liveProgress.totalRounds = runner.totalRounds.value
  workbenchStore.liveProgress.completedRounds = runner.completedRounds.value
  workbenchStore.liveProgress.cooldownMs = runner.cooldownMs.value
  workbenchStore.liveProgress.cooldownRemainingMs = runner.cooldownRemainingMs.value
  workbenchStore.liveProgress.completedCases = runner.probingCompleted.value
  workbenchStore.liveProgress.totalCases = runner.probingTotal.value
}

const runner = useModelTestingRunner({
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
  isUnmounted: () => unmounted,
  initialProgress: workbenchStore?.liveProgress,
  workbenchRuns,
  toast,
  onApplyRunDetail: (detail, opts) => historyCtrl.applyRunDetail(detail, opts),
  onLoadHistory: () => historyCtrl.loadHistory(),
  onExitReadonlyReplay: () => historyCtrl.exitReadonlyReplayState(),
  onSyncToStore: syncToStore,
})

historyCtrl = useModelTestingHistory({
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
  liveRunning: runner.liveRunning,
  liveStage: runner.liveStage,
  currentRound: runner.currentRound,
  totalRounds: runner.totalRounds,
  completedRounds: runner.completedRounds,
  cooldownMs: runner.cooldownMs,
  cooldownRemainingMs: runner.cooldownRemainingMs,
  probingCompleted: runner.probingCompleted,
  probingTotal: runner.probingTotal,
  probingStates: runner.probingStates,
  probingChecks: runner.probingChecks,
  isUnmounted: () => unmounted,
  workbenchRuns,
  workbenchStore,
  toast,
  mergeProbeResults: runner.mergeProbeResults,
  getObservingRunId: runner.getObservingRunId,
  attachRunObserver: runner.attachRunObserver,
  detachLocalObserver: runner.detachLocalObserver,
  resetFilters: filters.resetFilters,
  syncToStore,
})

const activeModel = computed(() => {
  if (readonlyReplay.value?.subCase?.profile) {
    return readonlyReplay.value.subCase.profile
  }
  return models.value.find((item) => item.id === activeModelId.value) ?? null
})

/** 供底部智能助手 Agent 使用的实时脱敏上下文（绝不包含明文 apiKey）。 */
const assistantContext = computed(() =>
  buildModelTestingContext({
    baseUrl: effectiveBaseUrl.value || form.baseUrl,
    protocol: form.protocol,
    useSavedKey: reuseSavedKeyActive.value,
    apiKey: form.apiKey,
    timeoutSeconds: effectiveTimeoutSeconds.value,
    checks,
    cooldownMs: effectiveCooldownMs.value,
    models: models.value,
    activeModelId: activeModelId.value,
    activeModel: activeModel.value,
    hasResult: models.value.length > 0 || currentRun.value !== null,
  }),
)

/** 供底部智能助手 Agent 工具读取的当前页面配置（不含任何明文密钥）。 */
const assistantSettings = computed(() => ({
  base_url: effectiveBaseUrl.value || form.baseUrl || undefined,
  protocol: form.protocol,
  use_saved_key: reuseSavedKeyActive.value,
  has_custom_api_key: Boolean(form.apiKey.trim()),
  timeout_seconds: Math.min(120, Math.max(3, effectiveTimeoutSeconds.value)),
  concurrency: Math.min(10, Math.max(1, effectiveConcurrency.value)),
  cooldown_ms: effectiveCooldownMs.value,
  checks: [...enabledChecks.value],
  selected_models: [...selectedIds.value],
}))

/** 仅当未启用系统同源密钥复用且存在临时输入密钥时，向 Agent 透传仅内存使用的 ephemeralApiKey。 */
const ephemeralApiKeyForAssistant = computed<string | null>(() => {
  const raw = form.apiKey.trim()
  if (!raw) return null
  if (reuseSavedKeyActive.value) return null
  return raw
})

const appResources = useOptionalAppResourcesStore()

async function loadSavedDefaults() {
  if (appResources?.llmConfigLoaded && appResources.llmConfig) {
    savedConfig.value = appResources.llmConfig
    return
  }
  try {
    savedConfig.value = appResources ? await appResources.loadLLMConfig() : await getLLMConfig()
  } catch {
    savedConfig.value = null
  }
}

/** 一键填入系统设置中的 Base URL 与超时时间（密钥不回显，同源自动启用密钥复用）。 */
function fillFromSystemSettings() {
  if (isReadOnlyReplay.value) return
  if (!savedConfig.value?.base_url) {
    toast.push('warning', '系统设置尚未配置 Base URL')
    return
  }
  urlPrefix.value = ''
  form.baseUrl = savedConfig.value.base_url
  form.apiKey = ''
  form.useSavedKey = savedConfig.value.has_api_key
  if (typeof savedConfig.value.timeout_seconds === 'number' && Number.isFinite(savedConfig.value.timeout_seconds)) {
    const clamped = Math.min(120, Math.max(3, Math.round(savedConfig.value.timeout_seconds)))
    form.timeoutSeconds = clamped
    if (typeof modelTestingSettings === 'object' && modelTestingSettings) {
      modelTestingSettings.timeoutSeconds = clamped
    }
  }
  const hints: string[] = []
  if (savedConfig.value.has_api_key) hints.push('已开启同源复用系统密钥')
  hints.push(`超时已同步为 ${form.timeoutSeconds}s`)
  toast.push('info', '已填入系统设置地址', hints.join('，'))
}

/** 切换同源复用系统设置密钥状态，供与「填入系统设置地址」紧挨的快捷按钮调用。 */
function toggleUseSavedKey() {
  if (isReadOnlyReplay.value) return
  if (!canReuseSavedKey.value || form.apiKey.trim()) return
  form.useSavedKey = !form.useSavedKey
}

function resetChecksToDefaults() {
  Object.assign(checks, createDefaultChecks())
}

function applyModelSample(preset: 'crm_rag_llm' | 'crm_full_probe') {
  if (isReadOnlyReplay.value) return
  if (savedConfig.value?.base_url) {
    urlPrefix.value = ''
    form.baseUrl = savedConfig.value.base_url
    form.apiKey = ''
    form.useSavedKey = savedConfig.value.has_api_key
  } else if (!form.baseUrl.trim()) {
    urlPrefix.value = ''
    form.baseUrl = 'https://api.openai.com/v1'
  }
  form.protocol = 'auto'
  if (preset === 'crm_rag_llm') {
    checks.availability = true
    checks.tool_calling = true
    checks.input_modalities = true
    checks.streaming = true
    checks.output_modalities = false
    checks.structured_output = false
    toast.push('info', '已载入 CRM RAG 模型探测预设', '点击「拉取模型列表」即可查看并探测模型')
  } else {
    for (const key of ALL_CHECK_NAMES) checks[key] = true
    toast.push('info', '已载入全维能力探测预设', '已勾选全部 6 项探测能力')
  }
  syncToStore()
}

const modelQuickPrompts = computed<ChatQuickPrompt[]>(() => [
  {
    id: 'fill-mt-crm',
    label: '帮我填好探测参数',
    prompt:
      '请帮我把系统设置里的大模型服务地址填入当前表单，勾选可用性、工具调用与流式 SSE 探测项，先不要自动探测，我自己点拉取模型。',
    primary: true,
  },
  {
    id: 'discover-and-probe',
    label: '拉取并测首个模型',
    prompt: '请拉取当前大模型服务的可用模型列表，并选取第一个可用对话模型执行一轮可用性与工具调用探测。',
  },
  {
    id: 'explain-models',
    label: '解释当前模型结果',
    prompt: '请读取当前大模型探测结果，对比可用性、延迟、TTFT、工具调用与多模态能力并给出选型建议。',
  },
  {
    id: 'crm-rag-recommend',
    label: 'CRM RAG 模型选型',
    prompt: '请结合当前探测结果，分析哪款模型最适合用于 CRM RAG 问答与 Agent 工具调用。',
  },
])

function handleExplainModel(model: ModelProfile) {
  activeModelId.value = model.id
  const prompt =
    `请读取并解释模型「${model.id}」的探测结果（可用性：${model.availability.status}，工具调用：${model.tool_calling.status}，流式：${model.streaming?.status ?? '未测'}），评估其延迟、多模态支持及是否适合接入 CRM RAG。`
  taskChatRef.value?.askPrompt(prompt)
}

function handleApplyFormPatch(patch: Record<string, unknown>) {
  if (isReadOnlyReplay.value) {
    historyCtrl.exitReadonlyReplayState()
  }
  if (patch.use_system_base_url && !patch.base_url && savedConfig.value?.base_url) {
    urlPrefix.value = ''
    form.baseUrl = savedConfig.value.base_url
    form.apiKey = ''
    form.useSavedKey = savedConfig.value.has_api_key
  } else if (typeof patch.base_url === 'string' && patch.base_url.trim()) {
    urlPrefix.value = ''
    form.baseUrl = patch.base_url.trim()
  }
  if (typeof patch.protocol === 'string' && ['auto', 'openai', 'anthropic', 'gemini'].includes(patch.protocol)) {
    form.protocol = patch.protocol as ModelProtocol
  }
  if (typeof patch.use_saved_key === 'boolean' && canReuseSavedKey.value && !form.apiKey.trim()) {
    form.useSavedKey = patch.use_saved_key
  }
  if (Array.isArray(patch.checks) && patch.checks.length > 0) {
    const enabled = new Set(patch.checks.map(c => String(c)))
    for (const key of ALL_CHECK_NAMES) {
      checks[key] = enabled.has(key)
    }
  }
  if (typeof patch.timeout_seconds === 'number' && Number.isFinite(patch.timeout_seconds)) {
    form.timeoutSeconds = Math.min(120, Math.max(3, Math.round(patch.timeout_seconds)))
  }
  syncToStore()
  toast.push(
    'success',
    'Agent 已填入模型测试参数',
    typeof patch.summary === 'string' && patch.summary ? patch.summary : '核对后点击「拉取模型列表」即可开始测试',
  )
}

/** 打开清空二次确认弹窗，未确认前不改动任何输入或输出。 */
function requestClearAll() {
  if (discovering.value || runner.probing.value || isReadOnlyReplay.value) return
  clearConfirmOpen.value = true
}

function cancelClearAll() {
  clearConfirmOpen.value = false
}

/** 确认清空当前页面的全部测试输入、筛选条件与响应结果，不影响系统设置或后台运行中的任务。 */
function confirmClearAll() {
  const hadActiveRun = Boolean(activeRunId.value || runner.liveRunning.value)
  clearConfirmOpen.value = false
  discoverGeneration += 1
  discoverAbort?.abort()
  discoverAbort = null
  discovering.value = false
  historyCtrl.exitReadonlyReplayState()
  runner.detachLocalObserver()
  activeRunId.value = null
  activeHistoryId.value = null
  currentRun.value = null
  workbenchRuns?.setActiveRun('model_testing', null)
  workbenchRuns?.setActiveHistory('model_testing', null)
  runner.resetLiveViewState()
  urlPrefix.value = ''
  form.baseUrl = ''
  form.apiKey = ''
  form.useSavedKey = false
  form.protocol = 'auto'
  form.timeoutSeconds = 25
  showKey.value = false
  resetChecksToDefaults()
  discoverMeta.value = null
  models.value = []
  selectedIds.value = []
  activeModelId.value = null
  filters.resetFilters()
  draftVersion.value += 1
  syncToStore()
  if (hadActiveRun) void historyCtrl.loadHistory()
  else historyCtrl.scheduleDetachedPollIfNeeded()
  toast.push('info', '已清空全部输入与测试结果')
}

/**
 * 显式「再次测试」统一语义：
 * 退出只读回放锁、清空历史/运行绑定与展示结果、递增 draftVersion 开启全新空白 AI 对话，
 * 并保留当前 Base URL/协议/探测项/仅内存密钥供用户直接修改后重新探测。
 */
function retestCurrent() {
  const hadActiveRun = Boolean(activeRunId.value || runner.liveRunning.value)
  discoverGeneration += 1
  discoverAbort?.abort()
  discoverAbort = null
  discovering.value = false
  historyCtrl.invalidatePendingReads()
  runner.detachLocalObserver()
  historyCtrl.exitReadonlyReplayState()
  activeRunId.value = null
  activeHistoryId.value = null
  currentRun.value = null
  workbenchRuns?.setActiveRun('model_testing', null)
  workbenchRuns?.setActiveHistory('model_testing', null)
  runner.resetLiveViewState()
  discoverMeta.value = null
  models.value = []
  selectedIds.value = []
  activeModelId.value = null
  filters.resetFilters()
  draftVersion.value += 1
  syncToStore()
  if (hadActiveRun) void historyCtrl.loadHistory()
  else historyCtrl.scheduleDetachedPollIfNeeded()
}

/** 左侧历史栏「新建测试」：重置输入与结果并开启全新空白 AI 对话。 */
function newTest() {
  retestCurrent()
  urlPrefix.value = ''
  form.baseUrl = ''
  form.apiKey = ''
  form.useSavedKey = false
  form.protocol = 'auto'
  form.timeoutSeconds = 25
  showKey.value = false
  resetChecksToDefaults()
  syncToStore()
}

async function discover() {
  if (discovering.value || isReadOnlyReplay.value) return
  if (!effectiveBaseUrl.value) {
    toast.push('warning', '请先填写 Base URL')
    return
  }
  const generation = ++discoverGeneration
  discoverAbort?.abort()
  const controller = typeof AbortController === 'function' ? new AbortController() : null
  discoverAbort = controller
  discovering.value = true
  try {
    const result = await discoverProviderModels(
      {
        base_url: effectiveBaseUrl.value,
        api_key: form.apiKey.trim() || undefined,
        use_saved_key: reuseSavedKeyActive.value,
        protocol: form.protocol,
        timeout_seconds: effectiveTimeoutSeconds.value,
      },
      controller?.signal,
    )
    if (unmounted || generation !== discoverGeneration || controller?.signal.aborted || isReadOnlyReplay.value) {
      return
    }
    const { models: list, ...meta } = result
    if (!runner.hasPersistentRunApi) {
      void runner.stopProbing(true)
    }
    discoverMeta.value = meta
    models.value = list
    selectedIds.value = []
    filters.resetFilters()
    activeModelId.value = list[0]?.id ?? null
    if (result.ok) {
      if (result.base_url && result.base_url !== effectiveBaseUrl.value) {
        form.baseUrl = urlPrefix.value ? urlSuffix(result.base_url, urlPrefix.value) : result.base_url
      }
      toast.push('success', result.message)
    } else {
      toast.push('danger', '拉取模型失败', result.message)
    }
    syncToStore()
  } catch (error) {
    if (unmounted || generation !== discoverGeneration || controller?.signal.aborted) return
    toast.push('danger', '模型拉取请求失败', describeError(error))
  } finally {
    if (discoverAbort === controller) {
      discoverAbort = null
      if (!unmounted && generation === discoverGeneration) {
        discovering.value = false
      }
    }
  }
}

onMounted(() => {
  void historyCtrl.restoreAndReconnectOnMount(loadSavedDefaults)
})

/** 切页卸载时仅中止本地流观察器并保存内存态，绝不取消后台正在执行的模型探测任务。 */
onBeforeUnmount(() => {
  unmounted = true
  discoverGeneration += 1
  discoverAbort?.abort()
  discoverAbort = null
  historyCtrl.abortHistoryOnUnmount()
  runner.abortLocalOnUnmount()
  syncToStore()
})
</script>

<template>
  <div class="model-testing">
    <TestWorkspace
      class="testing-workspace"
      history-key="api-agent.layout.model-testing.history"
      editor-key="api-agent.layout.model-testing.config"
      assistant-key="api-agent.layout.model-testing.chat"
      :editor-width="320"
      :results-max="1400"
      hide-history-on-narrow
    >
      <!-- 历史栏：持久化大模型探测记录 -->
      <template #history>
        <HistoryList
          title="探测历史"
          :items="historyCtrl.historyEntries.value"
          :active-id="activeHistoryId"
          empty-text="还没有探测记录。选择模型并开始探测后，这里会保留脱敏的能力画像摘要。"
          :on-delete="historyCtrl.handleDeleteHistory"
          :on-new-test="newTest"
          @select="historyCtrl.selectHistory"
        />
      </template>

      <!-- 左栏：测试输入模块 -->
      <template #editor>
        <ModelTestingInputPane
          :form="form"
          :url-prefix="urlPrefix"
          :effective-base-url="effectiveBaseUrl"
          :show-key="showKey"
          :saved-config="savedConfig"
          :can-reuse-saved-key="canReuseSavedKey"
          :reuse-saved-key-active="reuseSavedKeyActive"
          :checks="checks"
          :enabled-checks-count="enabledChecks.length"
          :selected-count="selectedIds.length"
          :selectable-probe-ids="runner.selectableProbeIds.value"
          :discovering="discovering"
          :probing="runner.probing.value"
          :has-persistent-run-api="runner.hasPersistentRunApi"
          :live-running="runner.liveRunning.value"
          :live-stage="runner.liveStage.value"
          :current-round="runner.currentRound.value"
          :total-rounds="runner.totalRounds.value"
          :probing-completed="runner.probingCompleted.value"
          :probing-total="runner.probingTotal.value"
          :cancelling-run="runner.cancellingRun.value"
          :is-read-only-replay="isReadOnlyReplay"
          @update:base-url="form.baseUrl = $event"
          @update:url-prefix="selectUrlPrefix"
          @update:api-key="form.apiKey = $event"
          @update:show-key="showKey = $event"
          @update:protocol="form.protocol = $event"
          @toggle-check="(key, checked) => { checks[key] = checked }"
          @fill-system-settings="fillFromSystemSettings"
          @toggle-use-saved-key="toggleUseSavedKey"
          @apply-sample="applyModelSample"
          @request-clear-all="requestClearAll"
          @discover="discover"
          @run-probe="runner.runProbe"
          @stop-probing="runner.stopProbing()"
        />
      </template>

      <!-- 右栏：响应结果模块 -->
      <template #results>
        <section class="result-pane scroll-y">
          <ModelTestingStatusBanners
            :is-read-only-replay="isReadOnlyReplay"
            :readonly-replay="readonlyReplay"
            :current-run="currentRun"
            :live-running="runner.liveRunning.value"
            :discover-meta="discoverMeta"
            :stats="filters.stats.value"
            @retest="retestCurrent"
          />

          <ModelCapabilityTable
            :models-count="models.length"
            :filtered-models="filters.filteredModels.value"
            :category-tabs="filters.categoryTabs.value"
            :category-filter="filters.categoryFilter.value"
            :search-query="filters.searchQuery.value"
            :availability-filter="filters.availabilityFilter.value"
            :tool-filter="filters.toolFilter.value"
            :input-modality-filter="filters.inputModalityFilter.value"
            :output-modality-filter="filters.outputModalityFilter.value"
            :has-active-filters="filters.hasActiveFilters.value"
            :selected-id-set="filters.selectedIdSet.value"
            :all-filtered-selected="filters.allFilteredSelected.value"
            :active-model-id="activeModelId"
            :is-read-only-replay="isReadOnlyReplay"
            :enabled-checks-count="enabledChecks.length"
            :has-persistent-run-api="runner.hasPersistentRunApi"
            :live-running="runner.liveRunning.value"
            :probing="runner.probing.value"
            :live-stage="runner.liveStage.value"
            :current-round="runner.currentRound.value"
            :total-rounds="runner.totalRounds.value"
            :cooldown-ms="runner.cooldownMs.value"
            :cooldown-remaining-ms="runner.cooldownRemainingMs.value"
            :probing-completed="runner.probingCompleted.value"
            :probing-total="runner.probingTotal.value"
            :active-probing-count="runner.activeProbingCount.value"
            :queued-probing-count="runner.queuedProbingCount.value"
            :probe-progress-percent="runner.probeProgressPercent.value"
            :cancelling-run="runner.cancellingRun.value"
            :probing-state-of="runner.probingStateOf"
            :is-model-waiting="runner.isModelWaiting"
            :has-queued-check="runner.hasQueuedCheck"
            :wait-label-for="runner.waitLabelFor"
            @update:category-filter="filters.categoryFilter.value = $event"
            @update:search-query="filters.searchQuery.value = $event"
            @update:availability-filter="filters.availabilityFilter.value = $event"
            @update:tool-filter="filters.toolFilter.value = $event"
            @update:input-modality-filter="filters.inputModalityFilter.value = $event"
            @update:output-modality-filter="filters.outputModalityFilter.value = $event"
            @update:active-model-id="activeModelId = $event"
            @reset-filters="filters.resetFilters"
            @toggle-selection="filters.toggleSelection"
            @toggle-select-all="filters.toggleSelectAllFiltered"
            @probe-model="runner.runProbe([$event])"
            @explain-model="handleExplainModel"
            @stop-probing="runner.stopProbing()"
          />

          <ModelDetailPanel
            :is-read-only-replay="isReadOnlyReplay"
            :readonly-replay="readonlyReplay"
            :active-model="activeModel"
            :current-run="currentRun"
            :probing-state-of="runner.probingStateOf"
            :is-model-waiting="runner.isModelWaiting"
            @select-subcase="historyCtrl.enterSubCaseReadonlyReplay"
            @explain-model="handleExplainModel"
          />
        </section>
      </template>

      <!-- 底部栏：智能助手 Agent（作用域 model_testing） -->
      <template #assistant>
        <TaskChat
          ref="taskChatRef"
          scope="model_testing"
          :execution-id="activeHistoryId"
          :draft-version="draftVersion"
          :current-test="assistantContext"
          :settings="assistantSettings"
          :ephemeral-api-key="ephemeralApiKeyForAssistant"
          :active-case-id="readonlyReplay?.caseId ?? null"
          :quick-prompts="modelQuickPrompts"
          @busy="chatBusy = $event"
          @select-case="historyCtrl.handleSelectCase"
          @run-bound="historyCtrl.handleRunBound"
          @run-completed="historyCtrl.handleRunCompleted"
          @apply-form-patch="handleApplyFormPatch"
        />
      </template>
    </TestWorkspace>

    <!-- 清空确认弹窗 -->
    <AppModal
      :open="clearConfirmOpen"
      title="确认清空全部内容"
      subtitle="此操作仅重置当前页面的测试输入与响应结果，不会影响「系统设置」中保存的配置。"
      width="430px"
      @update:open="clearConfirmOpen = $event"
      @cancel="cancelClearAll"
    >
      <p class="confirm-text">
        确定要清空当前全部内容吗？将同时清空 Base URL 与前缀、临时 API Key、超时与探测项、筛选条件、模型列表及全部探测结果。
      </p>
      <template #footer>
        <button type="button" class="btn btn-ghost" @click="cancelClearAll">取消</button>
        <button type="button" class="btn btn-danger" @click="confirmClearAll">确认清空</button>
      </template>
    </AppModal>
  </div>
</template>

<style scoped>
.model-testing {
  height: 100%;
  min-height: 0;
  display: flex;
  flex-direction: column;
  overflow: hidden;
}

.testing-workspace {
  flex: 1;
  min-height: 0;
}

/* ---------- 右栏：响应结果 ---------- */
.result-pane {
  height: 100%;
  min-height: 0;
  padding: 12px 16px 20px;
  display: flex;
  flex-direction: column;
  gap: 10px;
  box-sizing: border-box;
}

.confirm-text {
  margin: 0;
  font-size: 13px;
  line-height: 1.65;
  color: var(--text-secondary);
}
</style>
