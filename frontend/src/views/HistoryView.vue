<script setup lang="ts">
/** 汇总 HTTP 请求、长连接会话、工作台项目列表和大模型测试的持久化结果，选中后按需读取完整证据。 */

import { computed, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ChevronRight, Cpu, ExternalLink, FolderKanban, History, Inbox, Radio, Search, Trash2, X } from 'lucide-vue-next'
import BounceText from '@/components/BounceText.vue'
import CopyButton from '@/components/CopyButton.vue'
import EmptyState from '@/components/EmptyState.vue'
import LazyStatusSvg from '@/components/LazyStatusSvg.vue'
import ResizableSplit from '@/components/ResizableSplit.vue'
import { ApiError, describeError } from '@/api/client'
import {
  clearConsoleHistory,
  clearModelTestRuns,
  deleteConsoleHistory,
  deleteModelTestRun,
  deleteStream,
  getModelTestRun,
  getStreamSubCase,
  listConsoleHistory,
  listModelTestRuns,
  listStreams,
  listStreamSubCases,
  readStream,
} from '@/api/endpoints'
import {
  acceptanceReportUrl,
  deleteAcceptanceRun,
  deleteProject,
  listAcceptanceRuns,
  listProjectOverviews,
  listProjectTargets,
  type AcceptanceRunSummary,
  type ProjectCardOverview,
  type ProjectTargetUrl,
} from '@/api/workbench'
import type {
  ConsoleHistory,
  ModelTestRunDetail,
  ModelTestRunListItem,
  StreamEvent,
  StreamHistory,
  StreamSubCaseSummary,
} from '@/api/types'
import { clearTestChats, removeTestChat } from '@/lib/chatHistory'
import { COPY } from '@/lib/copy'
import {
  describeStopReason,
  formatBytes,
  formatDateTime,
  formatDuration,
  isSseHistory,
  prettyJson,
} from '@/lib/format'
import {
  CATEGORY_LABELS as MODEL_CATEGORY_LABELS,
  PROTOCOL_LABELS,
  capabilityLabel as modelCapabilityLabel,
  capabilityTone as modelCapabilityTone,
  runStatusMeta as modelRunStatusMeta,
  subCaseStatusLabel as modelSubCaseStatusLabel,
} from '@/lib/modelTesting'
import { useOptionalAppResourcesStore } from '@/stores/appResources'
import { useToastStore } from '@/stores/toasts'

const appResources = useOptionalAppResourcesStore()
import { useWorkbenchRunsStore } from '@/stores/workbenchRuns'
import { presentResult, resultCodeLabel } from '@/lib/results'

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

function resolveWorkbenchRuns() {
  if (typeof useWorkbenchRunsStore !== 'function') return null
  try {
    return useWorkbenchRunsStore()
  } catch {
    return null
  }
}

type HistoryTab = 'http' | 'stream' | 'projects' | 'model_testing'
const VALID_HISTORY_TABS: readonly HistoryTab[] = ['http', 'stream', 'projects', 'model_testing']

function parseHistoryTab(raw: unknown): HistoryTab | null {
  const value = Array.isArray(raw) ? raw[0] : raw
  if (typeof value === 'string' && (VALID_HISTORY_TABS as readonly string[]).includes(value)) {
    return value as HistoryTab
  }
  return null
}

const route = resolveRoute()
const router = resolveRouter()
const workbenchRuns = resolveWorkbenchRuns()

const tab = ref<HistoryTab>(parseHistoryTab(route?.query?.tab) ?? 'http')
const searchQuery = ref('')
const statusFilter = ref('all')
const httpItems = ref<ConsoleHistory[]>([])
const streamItems = ref<StreamHistory[]>([])
const projectItems = ref<ProjectCardOverview[]>([])
const modelTestItems = ref<ModelTestRunListItem[]>([])

const STATUS_OPTIONS = {
  http: [
    { value: 'all', label: '全部状态' },
    { value: 'running', label: '运行中' },
    { value: '2xx', label: '2xx 成功' },
    { value: '3xx', label: '3xx 重定向' },
    { value: '4xx', label: '4xx 客户端错误' },
    { value: '5xx', label: '5xx 服务端错误' },
    { value: 'error', label: '传输/超时失败' },
    { value: 'sse', label: 'SSE 流' },
  ],
  stream: [
    { value: 'all', label: '全部状态' },
    { value: 'open', label: '连接中 / 已连接' },
    { value: 'closed', label: '已关闭 / 已完成' },
    { value: 'passed', label: '通过' },
    { value: 'error', label: '失败 / 出错' },
    { value: 'cancelled', label: '已停止 / 已中断' },
  ],
  projects: [
    { value: 'all', label: '全部项目' },
    { value: 'running', label: '运行中' },
    { value: 'passed', label: '验收通过' },
    { value: 'failed', label: '验收未通过' },
    { value: 'insufficient_evidence', label: '证据不足' },
    { value: 'none', label: '尚未测试' },
  ],
  model_testing: [
    { value: 'all', label: '全部状态' },
    { value: 'running', label: '探测中' },
    { value: 'completed', label: '已完成' },
    { value: 'cancelled', label: '已停止' },
    { value: 'error', label: '异常' },
    { value: 'interrupted', label: '已中断' },
  ],
} as const

const MODEL_PROTOCOL_LABELS: Record<string, string> = {
  auto: '自动识别',
  ...PROTOCOL_LABELS,
}

const statusOptions = computed(() => STATUS_OPTIONS[tab.value])
const searchPlaceholder = computed(() =>
  tab.value === 'http' ? '按 URL、方法或状态码筛选…'
    : tab.value === 'stream' ? '按 URL 或结束原因筛选…'
      : tab.value === 'projects' ? '按项目名称或说明筛选…'
        : '按标题、Base URL 或模型 ID 筛选…',
)
const normalizedQuery = computed(() => searchQuery.value.trim().toLowerCase())
const hasActiveFilter = computed(() => Boolean(normalizedQuery.value || statusFilter.value !== 'all'))

/** 切换标签时重置状态筛选，避免跨标签状态值不匹配导致误过滤。 */
watch(tab, () => { statusFilter.value = 'all' })

/** 路由 query.tab 变化时同步切换对应执行结果分类（如从首页「全部」跳至项目列表）。 */
if (route) {
  watch(
    () => route.query?.tab,
    (nextTab) => {
      const parsed = parseHistoryTab(nextTab)
      if (parsed && parsed !== tab.value) {
        tab.value = parsed
      }
    },
  )
}

/** 清空当前关键词与状态筛选。 */
function resetFilters() {
  searchQuery.value = ''
  statusFilter.value = 'all'
}

/** 统一解析跨四个测试页的 AI 测试徽标（显式 badge 优先，其次 source === 'ai' 回退为「AI 测试」）。 */
function resolveAiBadge(record?: { badge?: string | null; source?: string | null } | null): string | null {
  if (!record) return null
  const custom = record.badge?.trim()
  if (custom) return custom
  return record.source === 'ai' ? 'AI 测试' : null
}

/** 判断 HTTP 请求记录是否仍在后台运行中。 */
function isHttpRunning(record: ConsoleHistory): boolean {
  return record.status === 'running' || record.status === 'queued'
}

/** 计算 HTTP 列表与详情的状态文案，确保后台运行中或已停止记录不被误报为失败。 */
function httpStatusLabel(record: ConsoleHistory): string {
  if (isHttpRunning(record)) return '运行中'
  if (record.status === 'cancelled') return '已停止'
  if (record.status === 'interrupted') return '已中断'
  if (record.ok) return String(record.status_code ?? '完成')
  return presentResult(record, record.status_code).title
}

/** 计算 HTTP 列表与详情的状态语义色。 */
function httpStatusTone(record: ConsoleHistory): string {
  if (isHttpRunning(record)) return 'info'
  if (record.status === 'cancelled') return 'neutral'
  if (record.status === 'interrupted') return 'warning'
  return presentResult(record, record.status_code).tone
}

/** 判断长连接会话/套件是否处于后台活跃状态。 */
function isStreamRunning(record: StreamHistory): boolean {
  return (
    record.status === 'open' ||
    record.status === 'connecting' ||
    record.status === 'running' ||
    record.status === 'queued'
  )
}

/** 计算长连接会话的中文状态文案与语义色。 */
function streamStatusMeta(status: string): { label: string; tone: string } {
  switch (status) {
    case 'open':
      return { label: '已连接', tone: 'info' }
    case 'connecting':
      return { label: '握手中', tone: 'info' }
    case 'running':
      return { label: '运行中', tone: 'info' }
    case 'queued':
      return { label: '排队中', tone: 'info' }
    case 'closed':
      return { label: '已关闭', tone: 'success' }
    case 'completed':
      return { label: '已完成', tone: 'success' }
    case 'passed':
      return { label: '通过', tone: 'success' }
    case 'failed':
      return { label: '失败', tone: 'danger' }
    case 'error':
      return { label: '出错', tone: 'danger' }
    case 'cancelled':
      return { label: '已停止', tone: 'warning' }
    case 'interrupted':
      return { label: '已中断', tone: 'warning' }
    default:
      return { label: status, tone: 'neutral' }
  }
}

/** 判断项目验收是否正在后台运行。 */
function isProjectRunning(item: ProjectCardOverview): boolean {
  return item.last_acceptance_verdict === 'running' || item.last_acceptance_status === 'running' || item.last_acceptance_status === 'queued'
}

/** 判断大模型探测任务是否正在后台运行。 */
function isModelTestRunning(item: ModelTestRunListItem): boolean {
  return item.status === 'running' || item.status === 'queued'
}

/** 按 HTTP 状态分组或 SSE 标记过滤单条请求记录。 */
function matchesHttpStatus(record: ConsoleHistory, filter: string): boolean {
  if (filter === 'all') return true
  if (filter === 'running') return isHttpRunning(record)
  if (filter === 'error') return !record.ok && !isHttpRunning(record)
  if (filter === 'sse') return isSseHistory(record)
  if (!record.ok || record.status_code == null) return false
  const band = Math.floor(record.status_code / 100)
  return `${band}xx` === filter
}

const filteredHttpItems = computed(() => {
  const query = normalizedQuery.value
  const status = statusFilter.value
  return httpItems.value.filter(record => {
    if (!matchesHttpStatus(record, status)) return false
    if (!query) return true
    const fields = [
      record.title ?? '',
      record.url,
      record.method,
      String(record.status_code ?? ''),
      record.error_kind ?? '',
      resolveAiBadge(record) ?? '',
      isSseHistory(record) ? 'sse' : '',
    ]
    return fields.some(value => value.toLowerCase().includes(query))
  })
})

const filteredStreamItems = computed(() => {
  const query = normalizedQuery.value
  const status = statusFilter.value
  return streamItems.value.filter(record => {
    if (status !== 'all') {
      if (status === 'open') {
        if (!isStreamRunning(record)) return false
      } else if (status === 'closed') {
        if (record.status !== 'closed' && record.status !== 'completed') return false
      } else if (status === 'error') {
        if (record.status !== 'failed' && record.status !== 'error') return false
      } else if (status === 'cancelled') {
        if (record.status !== 'cancelled' && record.status !== 'interrupted') return false
      } else if (record.status !== status) {
        return false
      }
    }
    if (!query) return true
    const fields = [
      record.title ?? '',
      record.url,
      record.kind,
      record.status,
      record.stop_reason ?? '',
      resolveAiBadge(record) ?? '',
    ]
    return fields.some(value => value.toLowerCase().includes(query))
  })
})

const filteredProjectItems = computed(() => {
  const query = normalizedQuery.value
  const status = statusFilter.value
  return projectItems.value.filter(item => {
    if (status !== 'all') {
      if (status === 'running') {
        if (!isProjectRunning(item)) return false
      } else if (status === 'none') {
        if (item.last_acceptance_verdict !== 'none' && item.last_acceptance_verdict !== 'pending') return false
      } else if (item.last_acceptance_verdict !== status) {
        return false
      }
    }
    if (!query) return true
    const fields = [
      item.name,
      item.description ?? '',
      item.latest_catalog_title ?? '',
      item.last_acceptance_verdict ?? '',
    ]
    return fields.some(value => value.toLowerCase().includes(query))
  })
})

function projectVerdictMeta(verdict: ProjectCardOverview['last_acceptance_verdict'] | string): {
  label: string
  tone: string
} {
  switch (verdict) {
    case 'passed':
      return { label: '通过', tone: 'success' }
    case 'failed':
      return { label: '未通过', tone: 'danger' }
    case 'insufficient_evidence':
      return { label: '证据不足', tone: 'warning' }
    case 'running':
      return { label: '运行中', tone: 'info' }
    default:
      return { label: '未测试', tone: 'neutral' }
  }
}

const filteredModelTestItems = computed(() => {
  const query = normalizedQuery.value
  const status = statusFilter.value
  return modelTestItems.value.filter(item => {
    if (status !== 'all') {
      if (status === 'running') {
        if (item.status !== 'queued' && item.status !== 'running') return false
      } else if (item.status !== status) {
        return false
      }
    }
    if (!query) return true
    const fields = [
      item.title ?? '',
      item.base_url,
      item.protocol,
      item.resolved_protocol ?? '',
      item.status,
      item.summary_text ?? '',
      resolveAiBadge(item) ?? '',
      ...(item.target_models ?? []),
    ]
    return fields.some(value => value.toLowerCase().includes(query))
  })
})

const loading = ref(false)
const selectedHttp = ref<ConsoleHistory | null>(null)
const selectedStream = ref<StreamHistory | null>(null)
const streamEvents = ref<StreamEvent[]>([])
const streamSubCases = ref<Array<{ sub: StreamSubCaseSummary; events: StreamEvent[] }>>([])
const streamLoading = ref(false)
const selectedProject = ref<ProjectCardOverview | null>(null)
const selectedProjectTargets = ref<ProjectTargetUrl[]>([])
const selectedProjectRuns = ref<AcceptanceRunSummary[]>([])
const projectDetailLoading = ref(false)
const selectedModelTestId = ref('')
const selectedModelTest = ref<ModelTestRunDetail | null>(null)
const modelTestLoading = ref(false)
const deletingIds = reactive(new Set<string>())
const selectedHttpPresentation = computed(() =>
  selectedHttp.value ? presentResult(selectedHttp.value, selectedHttp.value.status_code) : null,
)
const selectedHttpBodyPretty = computed(() =>
  selectedHttp.value?.body_preview ? prettyJson(selectedHttp.value.body_preview) : '',
)
const selectedHttpResponsePretty = computed(() =>
  selectedHttp.value?.response_preview ? prettyJson(selectedHttp.value.response_preview) : '',
)
const viewport = window.matchMedia('(max-width: 760px)')
const narrow = ref(viewport.matches)
const listWidth = ref(360)
const listHeight = ref(190)
let projectDetailSeq = 0
let streamRequest: AbortController | undefined
let modelTestRequest: AbortController | undefined
let loadSeq = 0
let unmounted = false
let autoRefreshTimer: ReturnType<typeof setTimeout> | null = null
const AUTO_REFRESH_INTERVAL_MS = 2500

const hasAnyRunning = computed(
  () =>
    httpItems.value.some(isHttpRunning) ||
    streamItems.value.some(isStreamRunning) ||
    projectItems.value.some(isProjectRunning) ||
    modelTestItems.value.some(isModelTestRunning),
)

function clearAutoRefreshTimer() {
  if (autoRefreshTimer !== null) {
    clearTimeout(autoRefreshTimer)
    autoRefreshTimer = null
  }
}

/** 存在后台运行中的测试时静默定时刷新，结束后自动停止，避免无活跃任务时产生额外请求。 */
function scheduleAutoRefreshIfNeeded() {
  clearAutoRefreshTimer()
  if (unmounted || !hasAnyRunning.value) return
  autoRefreshTimer = setTimeout(() => {
    autoRefreshTimer = null
    if (unmounted) return
    void load({ silent: true })
  }, AUTO_REFRESH_INTERVAL_MS)
}

function resizeLayout(event: MediaQueryListEvent) { narrow.value = event.matches }

/** 选中长连接历史时按需加载时间线事件；若为 AI 套件父记录则补拉子用例事件，避免父记录事件为空。 */
async function selectStream(record: StreamHistory, opts: { silent?: boolean } = {}) {
  streamRequest?.abort()
  const request = new AbortController()
  streamRequest = request
  if (selectedStream.value?.id !== record.id) {
    streamEvents.value = []
    streamSubCases.value = []
  }
  selectedStream.value = record
  if (!opts.silent) streamLoading.value = true
  try {
    const page = await readStream(record.id, 0, 0, request.signal)
    if (unmounted || request.signal.aborted) return
    streamEvents.value = page.events
    const shouldLoadSubCases =
      page.events.length === 0 &&
      typeof listStreamSubCases === 'function' &&
      (record.source === 'ai' || (record.sub_case_count ?? 0) > 0 || record.event_count > 0)
    if (shouldLoadSubCases) {
      const subResp = await listStreamSubCases(record.id, request.signal)
      if (unmounted || request.signal.aborted) return
      const subs = (subResp.items ?? []).slice(0, 8)
      const details = await Promise.all(
        subs.map(async (sub) => {
          if (typeof getStreamSubCase !== 'function') return { sub, events: [] as StreamEvent[] }
          try {
            const detail = await getStreamSubCase(record.id, sub.id, request.signal)
            return { sub, events: detail.events ?? [] }
          } catch {
            return { sub, events: [] as StreamEvent[] }
          }
        }),
      )
      if (!unmounted && !request.signal.aborted) {
        streamSubCases.value = details
      }
    } else {
      streamSubCases.value = []
    }
  } catch (error) {
    if (!unmounted && !request.signal.aborted && !opts.silent) {
      useToastStore().push('danger', '读取会话事件失败', describeError(error))
    }
  } finally {
    if (!unmounted && !request.signal.aborted) streamLoading.value = false
  }
}

/** 选中工作台保存的项目时按需加载目标 URL 清单与历史测试记录。 */
async function selectProject(proj: ProjectCardOverview, opts: { silent?: boolean } = {}) {
  const seq = ++projectDetailSeq
  if (selectedProject.value?.id !== proj.id) {
    selectedProjectTargets.value = []
    selectedProjectRuns.value = []
  }
  selectedProject.value = proj
  if (!opts.silent) projectDetailLoading.value = true
  try {
    const [tList, rList] = await Promise.all([
      typeof listProjectTargets === 'function' ? listProjectTargets(proj.id).catch(() => []) : Promise.resolve([]),
      typeof listAcceptanceRuns === 'function' ? listAcceptanceRuns(proj.id).catch(() => []) : Promise.resolve([]),
    ])
    if (!unmounted && seq === projectDetailSeq) {
      selectedProjectTargets.value = Array.isArray(tList) ? tList : []
      selectedProjectRuns.value = Array.isArray(rList) ? rList : []
    }
  } finally {
    if (!unmounted && seq === projectDetailSeq) projectDetailLoading.value = false
  }
}

function openProjectInWorkbench(projectId: string, runId?: string) {
  if (router && typeof router.push === 'function') {
    void router.push({
      path: `/projects/${encodeURIComponent(projectId)}`,
      ...(runId ? { query: { run: runId } } : {}),
    })
  }
}

async function removeProjectRecord(proj: ProjectCardOverview) {
  if (deletingIds.has(proj.id)) return
  if (!window.confirm(`确定删除项目「${proj.name}」及其所有目录与测试记录？`)) return
  deletingIds.add(proj.id)
  try {
    await deleteProject(proj.id)
    if (unmounted) return
    projectItems.value = projectItems.value.filter(item => item.id !== proj.id)
    appResources?.removeProjectOverview(proj.id)
    if (selectedProject.value?.id === proj.id) {
      selectedProject.value = null
      selectedProjectTargets.value = []
      selectedProjectRuns.value = []
    }
    useToastStore().push('success', '项目已删除', proj.name)
  } catch (error) {
    if (!unmounted) useToastStore().push('danger', '删除项目失败', describeError(error))
  } finally {
    deletingIds.delete(proj.id)
  }
}

async function removeProjectRun(run: AcceptanceRunSummary) {
  if (deletingIds.has(run.id)) return
  deletingIds.add(run.id)
  try {
    await deleteAcceptanceRun(run.id)
    if (unmounted) return
    selectedProjectRuns.value = selectedProjectRuns.value.filter(r => r.id !== run.id)
    useToastStore().push('success', '项目测试记录已删除')
  } catch (error) {
    if (!unmounted) useToastStore().push('danger', '删除测试记录失败', describeError(error))
  } finally {
    deletingIds.delete(run.id)
  }
}

/** 选中大模型测试历史时按需加载完整能力矩阵与子用例快照，切换时中止过期请求。 */
async function selectModelTest(id: string, opts: { silent?: boolean } = {}) {
  if (typeof getModelTestRun !== 'function') return
  modelTestRequest?.abort()
  const request = new AbortController()
  modelTestRequest = request
  if (selectedModelTestId.value !== id) selectedModelTest.value = null
  selectedModelTestId.value = id
  if (!opts.silent) modelTestLoading.value = true
  try {
    const detail = await getModelTestRun(id, request.signal)
    if (!unmounted && !request.signal.aborted) selectedModelTest.value = detail
  } catch (error) {
    if (!unmounted && !request.signal.aborted && !opts.silent) {
      useToastStore().push('danger', '读取大模型测试详情失败', describeError(error))
    }
  } finally {
    if (!unmounted && !request.signal.aborted) modelTestLoading.value = false
  }
}

/** 跳转到接口测试页并打开该条 HTTP 请求记录（若仍在运行将自动续接实时流）。 */
function openHttpInTestPage(id: string) {
  workbenchRuns?.exitReadonlyReplay?.('console')
  if (workbenchRuns && typeof workbenchRuns.setActiveHistory === 'function') {
    workbenchRuns.setActiveHistory('console', id)
  }
  if (router && typeof router.push === 'function') {
    void router.push({ path: '/request', query: { historyId: id } })
  }
}

/** 跳转到长连接测试页并打开该条 WebSocket 会话记录（若仍在连接将自动续接实时时间线）。 */
function openStreamInTestPage(id: string) {
  workbenchRuns?.exitReadonlyReplay?.('websocket')
  if (workbenchRuns && typeof workbenchRuns.setActiveHistory === 'function') {
    workbenchRuns.setActiveHistory('websocket', id)
  }
  if (router && typeof router.push === 'function') {
    void router.push({ path: '/long-connection', query: { historyId: id } })
  }
}

/** 跳转到大模型测试页并打开该条探测记录及其持久化 AI 对话线程。 */
function openModelTestInPage(id: string) {
  workbenchRuns?.exitReadonlyReplay?.('model_testing')
  if (workbenchRuns && typeof workbenchRuns.setActiveHistory === 'function') {
    workbenchRuns.setActiveHistory('model_testing', id)
  }
  if (router && typeof router.push === 'function') {
    void router.push({ path: '/model-testing', query: { historyId: id } })
  }
}

/** 根据选中 HTTP 历史的运行状态与状态码计算色调；未选择时使用 neutral。 */
const activeTone = computed(() =>
  selectedHttp.value ? httpStatusTone(selectedHttp.value) : 'neutral',
)

/** 并行读取四类记录（HTTP 请求、长连接会话、工作台项目列表、大模型测试）。 */
async function load(opts: { silent?: boolean; force?: boolean } = {}) {
  const seq = ++loadSeq
  const silent = Boolean(opts.silent)
  const force = Boolean(opts.force)
  if (!silent && !force && appResources?.projectOverviewsLoaded && projectItems.value.length === 0) {
    projectItems.value = [...appResources.projectOverviews]
  }
  if (!silent) loading.value = true
  try {
    const projectsPromise = typeof listProjectOverviews === 'function'
      ? (appResources
          ? appResources.loadProjectOverviews({ force, limit: 100 }).then(items => ({ items }))
          : listProjectOverviews(100, 0))
      : Promise.resolve({ items: [] as ProjectCardOverview[] })
    const modelTestPromise = typeof listModelTestRuns === 'function'
      ? listModelTestRuns(60)
      : Promise.resolve({ items: [] as ModelTestRunListItem[] })
    const [http, streams, projects, modelTests] = await Promise.allSettled([
      listConsoleHistory(60),
      listStreams(60),
      projectsPromise,
      modelTestPromise,
    ])
    if (unmounted || seq !== loadSeq) return
    if (http.status === 'fulfilled') httpItems.value = http.value.items
    if (streams.status === 'fulfilled') streamItems.value = streams.value.items
    if (projects.status === 'fulfilled' && Array.isArray(projects.value?.items)) {
      projectItems.value = projects.value.items
    }
    if (modelTests.status === 'fulfilled') modelTestItems.value = modelTests.value.items
    if (selectedHttp.value && http.status === 'fulfilled') {
      selectedHttp.value = httpItems.value.find(item => item.id === selectedHttp.value?.id) ?? null
    }
    if (selectedStream.value && streams.status === 'fulfilled') {
      const matched = streamItems.value.find(item => item.id === selectedStream.value?.id) ?? null
      if (matched) {
        const shouldRefreshDetail = !silent || isStreamRunning(matched)
        selectedStream.value = matched
        if (tab.value === 'stream' && shouldRefreshDetail) void selectStream(matched, { silent })
      } else {
        streamRequest?.abort()
        selectedStream.value = null
        streamEvents.value = []
        streamSubCases.value = []
        streamLoading.value = false
      }
    }
    if (selectedProject.value && projects.status === 'fulfilled') {
      const matched = projectItems.value.find(item => item.id === selectedProject.value?.id) ?? null
      if (matched) {
        const shouldRefreshDetail = !silent || isProjectRunning(matched)
        selectedProject.value = matched
        if (tab.value === 'projects' && shouldRefreshDetail) void selectProject(matched, { silent })
      } else {
        selectedProject.value = null
        selectedProjectTargets.value = []
        selectedProjectRuns.value = []
      }
    }
    if (selectedModelTestId.value && tab.value === 'model_testing' && modelTests.status === 'fulfilled') {
      const matchedModel = modelTestItems.value.find(item => item.id === selectedModelTestId.value) ?? null
      if (matchedModel) {
        if (!silent || isModelTestRunning(matchedModel)) {
          void selectModelTest(selectedModelTestId.value, { silent })
        }
      } else {
        modelTestRequest?.abort()
        selectedModelTestId.value = ''
        selectedModelTest.value = null
        modelTestLoading.value = false
      }
    }
    if (!silent) {
      const failure = [http, streams, projects, modelTests].find((item) => item.status === 'rejected')
      if (failure && failure.status === 'rejected') {
        useToastStore().push('warning', '部分历史加载失败', describeError(failure.reason))
      }
    }
    scheduleAutoRefreshIfNeeded()
  } finally {
    if (seq === loadSeq && !unmounted) loading.value = false
  }
}

/** 删除指定 HTTP 历史并同步列表、当前选中项及关联对话；防重入，失败提示。 */
async function removeRecord(record: ConsoleHistory) {
  if (deletingIds.has(record.id)) return
  deletingIds.add(record.id)
  try {
    await deleteConsoleHistory(record.id)
    if (unmounted) return
    httpItems.value = httpItems.value.filter((item) => item.id !== record.id)
    removeTestChat('console', record.id)
    if (selectedHttp.value?.id === record.id) selectedHttp.value = null
  } catch (error) {
    if (!unmounted) useToastStore().push('danger', '删除失败', describeError(error))
  } finally {
    deletingIds.delete(record.id)
  }
}

/** 删除指定长连接会话历史并同步列表、事件预览及关联对话；防重入，失败提示。 */
async function removeStreamRecord(record: StreamHistory) {
  if (deletingIds.has(record.id)) return
  deletingIds.add(record.id)
  try {
    await deleteStream(record.id)
    if (unmounted) return
    streamItems.value = streamItems.value.filter((item) => item.id !== record.id)
    removeTestChat('websocket', record.id)
    if (selectedStream.value?.id === record.id) {
      streamRequest?.abort()
      selectedStream.value = null
      streamEvents.value = []
      streamLoading.value = false
    }
    useToastStore().push('success', '会话记录已删除')
  } catch (error) {
    if (!unmounted) useToastStore().push('danger', '删除失败', describeError(error))
  } finally {
    deletingIds.delete(record.id)
  }
}

/** 删除指定大模型测试历史并同步列表、详情及关联对话；防重入，运行中任务由后端 409 拒绝并提示。 */
async function removeModelTestRecord(id: string) {
  if (typeof deleteModelTestRun !== 'function' || deletingIds.has(id)) return
  deletingIds.add(id)
  try {
    await deleteModelTestRun(id)
    if (unmounted) return
    modelTestItems.value = modelTestItems.value.filter((item) => item.id !== id)
    removeTestChat('model_testing', id)
    if (selectedModelTestId.value === id) {
      modelTestRequest?.abort()
      selectedModelTestId.value = ''
      selectedModelTest.value = null
      modelTestLoading.value = false
    }
    useToastStore().push('success', '大模型测试记录已删除')
  } catch (error) {
    if (unmounted) return
    const isActiveConflict =
      typeof ApiError === 'function' && error instanceof ApiError && error.status === 409
    useToastStore().push(
      isActiveConflict ? 'warning' : 'danger',
      isActiveConflict ? '无法删除运行中的任务' : '删除失败',
      isActiveConflict ? '该大模型测试仍在后台运行中，请先在大模型测试页停止后再删除。' : describeError(error),
    )
  } finally {
    deletingIds.delete(id)
  }
}

/** 经用户确认后清空服务端 HTTP 历史，同步清理本页选择及关联对话；失败提示。 */
async function clearAll() {
  if (!window.confirm('确定要清空全部 HTTP 请求历史吗？')) return
  try {
    await clearConsoleHistory()
    if (unmounted) return
    httpItems.value = []
    clearTestChats('console')
    selectedHttp.value = null
    useToastStore().push('success', 'HTTP 历史已清空')
  } catch (error) {
    if (!unmounted) useToastStore().push('danger', '清空失败', describeError(error))
  }
}

/** 经用户确认后清空服务端全部终态大模型测试历史（保留运行中任务及其对话）。 */
async function clearModelTests() {
  if (typeof clearModelTestRuns !== 'function') return
  if (!window.confirm('确定要清空全部已结束的大模型测试历史吗？')) return
  try {
    await clearModelTestRuns()
    if (unmounted) return
    const removedIds = modelTestItems.value
      .filter((item) => item.status !== 'queued' && item.status !== 'running')
      .map((item) => item.id)
    modelTestItems.value = modelTestItems.value.filter(
      (item) => item.status === 'queued' || item.status === 'running',
    )
    for (const id of removedIds) {
      removeTestChat('model_testing', id)
    }
    if (
      selectedModelTest.value
      && !modelTestItems.value.some((item) => item.id === selectedModelTest.value?.id)
    ) {
      modelTestRequest?.abort()
      selectedModelTestId.value = ''
      selectedModelTest.value = null
      modelTestLoading.value = false
    }
    useToastStore().push('success', '大模型测试历史已清空')
  } catch (error) {
    if (!unmounted) useToastStore().push('danger', '清空失败', describeError(error))
  }
}

onMounted(() => { viewport.addEventListener('change', resizeLayout); void load() })
onBeforeUnmount(() => {
  unmounted = true
  clearAutoRefreshTimer()
  viewport.removeEventListener('change', resizeLayout)
  streamRequest?.abort()
  modelTestRequest?.abort()
})
</script>

<template>
  <div class="history-page">
    <div class="page-head">
      <div>
        <h2 class="page-title"><BounceText :text="COPY.navigation.executionResults" :base-delay="90" :step-ms="34" /></h2>
      </div>
      <div class="page-actions">
        <button class="btn btn-sm" :disabled="loading" @click="load({ force: true })">刷新</button>
        <button
          v-if="tab === 'http' && httpItems.length"
          class="btn btn-sm btn-danger"
          @click="clearAll"
        >
          <Trash2 :size="12" />
          清空
        </button>
        <button
          v-else-if="tab === 'model_testing' && modelTestItems.length"
          class="btn btn-sm btn-danger"
          @click="clearModelTests"
        >
          <Trash2 :size="12" />
          清空
        </button>
      </div>
    </div>

    <div class="tabs" role="tablist" aria-label="执行结果分类">
      <button
        v-for="item in [
          { key: 'http', label: `HTTP 请求 ${httpItems.length}` },
          { key: 'stream', label: `长连接会话 ${streamItems.length}` },
          { key: 'projects', label: `项目列表 ${projectItems.length}` },
          { key: 'model_testing', label: `${COPY.navigation.modelTesting} ${modelTestItems.length}` },
        ]"
        :key="item.key"
        type="button"
        role="tab"
        :aria-selected="tab === item.key"
        class="tab"
        :class="{ 'tab-active': tab === item.key }"
        @click="tab = item.key as typeof tab"
      >
        {{ item.label }}
      </button>
    </div>

    <ResizableSplit :key="Number(narrow)" class="results-split" :direction="narrow ? 'vertical' : 'horizontal'"
      :size="narrow ? listHeight : listWidth" :min="narrow ? 110 : 215" :min-other="narrow ? 180 : 300"
      :persist-key="narrow ? 'api-agent.layout.results.height' : 'api-agent.layout.results.width'"
      label="调整记录列表与详情大小" @update:size="narrow ? listHeight = $event : listWidth = $event">
      <template #first>
        <div class="list-pane">
          <div class="filter-bar" role="search" aria-label="筛选历史记录">
            <label class="filter-search">
              <Search :size="13" class="filter-icon" aria-hidden="true" />
              <input
                v-model="searchQuery"
                type="search"
                class="input filter-input"
                :placeholder="searchPlaceholder"
                aria-label="按 URL 或关键词筛选"
                spellcheck="false"
              />
            </label>
            <select v-model="statusFilter" class="select filter-status" aria-label="按状态筛选">
              <option v-for="option in statusOptions" :key="option.value" :value="option.value">
                {{ option.label }}
              </option>
            </select>
            <button
              v-if="hasActiveFilter"
              type="button"
              class="btn btn-ghost btn-sm filter-clear"
              title="清空筛选"
              aria-label="清空筛选"
              @click="resetFilters"
            >
              <X :size="12" aria-hidden="true" />
            </button>
          </div>

          <div v-if="tab === 'http'" class="list scroll-y">
            <button
              v-for="record in filteredHttpItems"
              :key="record.id"
              class="row"
              :class="{ 'row-active': selectedHttp?.id === record.id }"
              @click="selectedHttp = record"
            >
              <div class="row-main">
                <div class="row-top">
                  <span class="method" :class="`method-${record.method.toLowerCase()}`">{{ record.method }}</span>
                  <span v-if="isSseHistory(record)" class="tag tag-accent">SSE</span>
                  <LazyStatusSvg v-if="isHttpRunning(record)" class="running-dot" variant="running" :size="13" />
                  <span class="row-status" :class="`tone-${httpStatusTone(record)}`">
                    {{ httpStatusLabel(record) }}
                  </span>
                  <span v-if="!isHttpRunning(record)" class="row-time">{{ formatDuration(record.elapsed_ms) }}</span>
                  <span class="row-fill" />
                  <span class="row-date">{{ formatDateTime(record.created_at) }}</span>
                </div>
                <div class="row-title-line">
                  <span class="row-url mono truncate" :title="record.title || record.url">{{ record.title || record.url }}</span>
                  <span v-if="resolveAiBadge(record)" class="tag tag-info ai-badge">{{ resolveAiBadge(record) }}</span>
                </div>
              </div>
              <ChevronRight :size="13" class="row-chevron" />
            </button>
            <EmptyState
              v-if="!filteredHttpItems.length && !loading"
              :icon="History"
              :title="hasActiveFilter ? '没有匹配的 HTTP 记录' : '没有 HTTP 请求记录'"
              :description="hasActiveFilter ? '尝试修改 URL 关键词或切换状态筛选。' : '在「接口测试」页发送请求后，这里会保留脱敏后的请求与响应摘要。'"
            />
          </div>

          <div v-else-if="tab === 'stream'" class="list scroll-y">
            <button v-for="record in filteredStreamItems" :key="record.id" class="row"
              :class="{ 'row-active': selectedStream?.id === record.id }" @click="selectStream(record)">
              <div class="row-main">
                <div class="row-top">
                  <span class="tag tag-accent">{{ record.kind === 'sse' ? 'SSE' : 'WS' }}</span>
                  <LazyStatusSvg v-if="isStreamRunning(record)" class="running-dot" variant="running" :size="13" />
                  <span class="row-status" :class="`tone-${streamStatusMeta(record.status).tone}`">
                    {{ streamStatusMeta(record.status).label }}
                  </span>
                  <span class="row-fill" />
                  <span class="row-date">{{ formatDateTime(record.created_at) }}</span>
                </div>
                <div class="row-title-line">
                  <span class="row-url mono truncate" :title="record.title || record.url">{{ record.title || record.url }}</span>
                  <span v-if="resolveAiBadge(record)" class="tag tag-info ai-badge">{{ resolveAiBadge(record) }}</span>
                </div>
              </div>
              <ChevronRight :size="13" class="row-chevron" />
            </button>
            <EmptyState v-if="!filteredStreamItems.length && !loading" :icon="Radio"
              :title="hasActiveFilter ? '没有匹配的长连接会话' : '没有长连接会话'"
              :description="hasActiveFilter ? '尝试修改 URL 关键词或切换状态筛选。' : '在「长连接测试」页建立连接后，这里会显示会话结果。'" />
          </div>

          <div v-else-if="tab === 'projects'" class="list scroll-y" data-testid="history-projects-list">
            <button
              v-for="proj in filteredProjectItems"
              :key="proj.id"
              class="row"
              :class="{ 'row-active': selectedProject?.id === proj.id }"
              @click="selectProject(proj)"
            >
              <div class="row-main">
                <div class="row-top">
                  <LazyStatusSvg v-if="isProjectRunning(proj)" class="running-dot" variant="running" :size="13" />
                  <span class="tag" :class="`tag-${projectVerdictMeta(isProjectRunning(proj) ? 'running' : proj.last_acceptance_verdict).tone}`">
                    {{ projectVerdictMeta(isProjectRunning(proj) ? 'running' : proj.last_acceptance_verdict).label }}
                  </span>
                  <span class="tag">
                    {{ proj.endpoint_count > 0 ? `${proj.endpoint_count} 接口` : '未导入' }}
                  </span>
                  <span class="row-fill" />
                  <span class="row-date">{{ formatDateTime(proj.created_at) }}</span>
                </div>
                <div class="row-title-line">
                  <span class="row-url truncate" :title="proj.name">{{ proj.name }}</span>
                </div>
                <div class="row-origin truncate" :title="proj.description || ''">
                  {{ proj.endpoint_count }} 接口 · {{ proj.target_urls_count ?? proj.environments_count }} 个目标 URL · {{ proj.acceptance_runs_count }} 次测试
                </div>
              </div>
              <ChevronRight :size="13" class="row-chevron" />
            </button>
            <EmptyState
              v-if="!filteredProjectItems.length && !loading"
              :icon="FolderKanban"
              :title="hasActiveFilter ? '没有匹配的项目' : '暂无已保存的项目'"
              :description="hasActiveFilter ? '尝试修改项目名称关键词或切换状态筛选。' : '在「工作台」新建项目或导入接口文档后，所有保存的项目都会显示在这里。'"
            />
          </div>

          <div v-else class="list scroll-y">
            <button
              v-for="item in filteredModelTestItems"
              :key="item.id"
              class="row"
              :class="{ 'row-active': selectedModelTestId === item.id }"
              @click="selectModelTest(item.id)"
            >
              <div class="row-main">
                <div class="row-top">
                  <LazyStatusSvg v-if="isModelTestRunning(item)" class="running-dot" variant="running" :size="13" />
                  <span class="tag" :class="`tag-${modelRunStatusMeta(item.status).tone}`">
                    {{ modelRunStatusMeta(item.status).label }}
                  </span>
                  <span v-if="item.resolved_protocol || item.protocol" class="tag">
                    {{ MODEL_PROTOCOL_LABELS[item.resolved_protocol || item.protocol] || (item.resolved_protocol || item.protocol) }}
                  </span>
                  <span v-if="item.total_rounds > 1" class="tag">{{ item.completed_rounds }}/{{ item.total_rounds }} 轮</span>
                  <span class="row-fill" />
                  <span class="row-date">{{ formatDateTime(item.created_at) }}</span>
                </div>
                <div class="row-title-line">
                  <span class="row-url truncate" :title="item.title || item.base_url">{{ item.title || item.base_url }}</span>
                  <span v-if="resolveAiBadge(item)" class="tag tag-info ai-badge">{{ resolveAiBadge(item) }}</span>
                </div>
                <div class="row-origin mono truncate" :title="item.base_url">
                  {{ item.base_url }} · {{ item.summary?.tested_count ?? item.target_models.length }} 模型
                </div>
              </div>
              <ChevronRight :size="13" class="row-chevron" />
            </button>
            <EmptyState
              v-if="!filteredModelTestItems.length && !loading"
              :icon="Cpu"
              :title="hasActiveFilter ? '没有匹配的大模型测试记录' : '没有大模型测试记录'"
              :description="hasActiveFilter ? '尝试修改关键词或切换状态筛选。' : '在「大模型测试」页执行探测后，这里会保留脱敏的能力矩阵与多轮结果摘要。'"
            />
          </div>
        </div>
      </template>
      <template #second>
      <div v-if="tab === 'http'" class="detail scroll-y">
        <template v-if="selectedHttp">
          <div class="detail-head">
            <div class="detail-title-row">
              <span class="method" :class="`method-${selectedHttp.method.toLowerCase()}`">
                {{ selectedHttp.method }}
              </span>
              <span v-if="isSseHistory(selectedHttp)" class="tag tag-accent">SSE</span>
              <span class="tag" :class="`tag-${activeTone}`">
                <LazyStatusSvg v-if="isHttpRunning(selectedHttp)" class="running-dot" variant="running" :size="13" />
                {{ httpStatusLabel(selectedHttp) }}
              </span>
              <span v-if="resolveAiBadge(selectedHttp)" class="tag tag-info ai-badge">{{ resolveAiBadge(selectedHttp) }}</span>
              <span v-if="!isHttpRunning(selectedHttp)" class="tag">{{ formatDuration(selectedHttp.elapsed_ms) }}</span>
              <span class="tag">{{ formatBytes(selectedHttp.response_bytes) }}</span>
              <div class="row-fill" />
              <button
                type="button"
                class="btn btn-sm btn-accent"
                data-testid="btn-open-http-page"
                @click="openHttpInTestPage(selectedHttp.id)"
              >
                <ExternalLink :size="12" />
                {{ COPY.historyActions.openHttp }}
              </button>
              <CopyButton
                :text="String(selectedHttp.response_preview ?? '')"
                label="复制响应"
              />
              <button class="btn btn-ghost btn-sm" title="删除这条记录" aria-label="删除这条记录" :disabled="deletingIds.has(selectedHttp.id)" @click="removeRecord(selectedHttp)">
                <Trash2 :size="12" />
              </button>
            </div>
            <div v-if="selectedHttp.title" class="detail-title-text">{{ selectedHttp.title }}</div>
            <div class="detail-url mono">{{ selectedHttp.url }}</div>
            <div class="hint">{{ formatDateTime(selectedHttp.created_at) }}</div>
          </div>

          <div v-if="isHttpRunning(selectedHttp)" class="detail-running" role="status">
            <LazyStatusSvg class="running-dot" variant="running" :size="14" />
            <strong>后台测试运行中</strong>
            <span>当前请求仍在后台持续执行，结果会自动刷新；也可点击「{{ COPY.historyActions.openHttp }}」查看实时进度。</span>
          </div>

          <div v-else-if="!selectedHttp.ok && selectedHttpPresentation" class="detail-error">
            <strong>
              {{ selectedHttpPresentation.title }}<template v-if="resultCodeLabel(selectedHttpPresentation.resultStatus)"> · {{ resultCodeLabel(selectedHttpPresentation.resultStatus) }}</template>
              <template v-if="selectedHttp.error_kind"> · <code>{{ selectedHttp.error_kind }}</code></template>
            </strong>
            <span>{{ selectedHttpPresentation.message }}</span>
          </div>

          <div class="detail-section">
            <div class="mini-label">请求头（已脱敏）</div>
            <div v-for="(value, name) in selectedHttp.request_headers" :key="name" class="header-line">
              <span class="header-name mono">{{ name }}</span>
              <span class="header-value mono">{{ value }}</span>
            </div>
            <p v-if="!Object.keys(selectedHttp.request_headers).length" class="hint">未设置自定义头。</p>
          </div>

          <div v-if="selectedHttp.body_preview" class="detail-section">
            <div class="mini-label">请求体预览</div>
            <pre class="code">{{ selectedHttpBodyPretty }}</pre>
          </div>

          <div class="detail-section">
            <div class="mini-label">响应头</div>
            <div v-for="(value, name) in selectedHttp.response_headers" :key="name" class="header-line">
              <span class="header-name mono">{{ name }}</span>
              <span class="header-value mono">{{ Array.isArray(value) ? value.join(', ') : String(value ?? '') }}</span>
            </div>
            <p v-if="!Object.keys(selectedHttp.response_headers).length" class="hint">
              没有记录到响应头（请求未送达）。
            </p>
          </div>

          <div v-if="selectedHttp.response_preview" class="detail-section">
            <div class="mini-label">
              响应体预览
              <span class="hint">（最多保留前 8KiB；完整长度 {{ formatBytes(selectedHttp.response_bytes) }}）</span>
            </div>
            <pre class="code">{{ selectedHttpResponsePretty }}</pre>
          </div>
        </template>
        <EmptyState
          v-else
          :icon="Inbox"
          title="选择左侧一条记录"
          description="这里会显示脱敏后的请求头、请求体预览与响应内容。"
        />
      </div>
      <div v-else-if="tab === 'stream'" class="detail scroll-y">
        <template v-if="selectedStream">
          <div class="detail-head">
            <div class="detail-title-row">
              <span class="tag tag-accent">{{ selectedStream.kind === 'sse' ? 'SSE' : 'WS' }}</span>
              <span class="tag" :class="`tag-${streamStatusMeta(selectedStream.status).tone}`">
                <LazyStatusSvg v-if="isStreamRunning(selectedStream)" class="running-dot" variant="running" :size="13" />
                {{ streamStatusMeta(selectedStream.status).label }}
              </span>
              <span v-if="resolveAiBadge(selectedStream)" class="tag tag-info ai-badge">{{ resolveAiBadge(selectedStream) }}</span>
              <span class="tag">{{ selectedStream.event_count }} 事件</span>
              <span class="tag">{{ formatBytes(selectedStream.byte_count) }}</span>
              <div class="row-fill" />
              <button
                type="button"
                class="btn btn-sm btn-accent"
                data-testid="btn-open-stream-page"
                @click="openStreamInTestPage(selectedStream.id)"
              >
                <ExternalLink :size="12" />
                {{ COPY.historyActions.openStream }}
              </button>
              <button class="btn btn-ghost btn-sm" title="删除这条会话" aria-label="删除这条会话" :disabled="deletingIds.has(selectedStream.id)" @click="removeStreamRecord(selectedStream)">
                <Trash2 :size="12" />
              </button>
            </div>
            <div v-if="selectedStream.title" class="detail-title-text">{{ selectedStream.title }}</div>
            <div class="detail-url mono">{{ selectedStream.url }}</div>
            <div class="hint">{{ formatDateTime(selectedStream.opened_at ?? selectedStream.created_at) }} · {{ describeStopReason(selectedStream.stop_reason) }}</div>
            <p v-if="selectedStream.error_message" class="detail-error">{{ selectedStream.error_message }}</p>
          </div>
          <div class="detail-section">
            <div class="mini-label">
              {{ streamSubCases.length ? `AI 测试子用例事件（${streamSubCases.length} 个子用例）` : '已记录事件（最多前 500 条）' }}
            </div>
            <p v-if="streamLoading" class="hint" role="status">正在读取会话事件…</p>
            <div v-else-if="streamEvents.length" class="stream-events">
              <div v-for="item in streamEvents" :key="item.sequence" class="stream-event-item">
                <div class="row-top">
                  <span class="tag">{{ item.direction === 'out' ? '发送' : item.kind }}</span>
                  <span class="row-time">#{{ item.sequence }} · {{ formatDuration(item.elapsed_ms) }}</span>
                </div>
                <pre v-if="item.data" class="code">{{ item.data }}</pre>
              </div>
            </div>
            <div v-else-if="streamSubCases.length" class="stream-subcase-groups" data-testid="history-stream-subcases">
              <div v-for="group in streamSubCases" :key="group.sub.id" class="stream-subcase-block">
                <div class="row-top">
                  <span class="tag">R{{ group.sub.round_index }}</span>
                  <strong>{{ group.sub.label || group.sub.case_label || group.sub.id }}</strong>
                  <span class="tag" :class="`tag-${streamStatusMeta(group.sub.status).tone}`">
                    {{ streamStatusMeta(group.sub.status).label }}
                  </span>
                  <span class="row-time">{{ group.sub.event_count }} 事件</span>
                </div>
                <div v-if="group.events.length" class="stream-events">
                  <div v-for="ev in group.events" :key="`${group.sub.id}-${ev.sequence}`" class="stream-event-item">
                    <div class="row-top">
                      <span class="tag">{{ ev.direction === 'out' ? '发送' : ev.kind }}</span>
                      <span class="row-time">#{{ ev.sequence }} · {{ formatDuration(ev.elapsed_ms) }}</span>
                    </div>
                    <pre v-if="ev.data" class="code">{{ ev.data }}</pre>
                  </div>
                </div>
                <p v-else class="hint">该子用例无事件正文。</p>
              </div>
            </div>
            <p v-else class="hint">暂无记录事件。</p>
          </div>
        </template>
        <EmptyState v-else :icon="Inbox" title="选择左侧一条会话" />
      </div>
      <div v-else-if="tab === 'projects'" class="detail scroll-y" data-testid="history-project-detail">
        <template v-if="selectedProject">
          <div class="detail-head">
            <div class="detail-title-row">
              <strong class="detail-title-text">{{ selectedProject.name }}</strong>
              <span
                class="tag"
                :class="`tag-${projectVerdictMeta(isProjectRunning(selectedProject) ? 'running' : selectedProject.last_acceptance_verdict).tone}`"
              >
                <LazyStatusSvg v-if="isProjectRunning(selectedProject)" class="running-dot" variant="running" :size="13" />
                {{ projectVerdictMeta(isProjectRunning(selectedProject) ? 'running' : selectedProject.last_acceptance_verdict).label }}
              </span>
              <span class="tag">{{ selectedProject.endpoint_count }} 接口</span>
              <div class="row-fill" />
              <button
                type="button"
                class="btn btn-sm btn-accent"
                data-testid="btn-open-project-workbench"
                @click="openProjectInWorkbench(selectedProject.id)"
              >
                <ExternalLink :size="12" />
                {{ COPY.historyActions.openWorkbench }}
              </button>
              <button
                type="button"
                class="btn btn-ghost btn-sm"
                title="删除该项目"
                aria-label="删除该项目"
                :disabled="deletingIds.has(selectedProject.id)"
                @click="removeProjectRecord(selectedProject)"
              >
                <Trash2 :size="12" />
              </button>
            </div>
            <p v-if="selectedProject.description" class="hint">{{ selectedProject.description }}</p>
            <div class="hint">创建于 {{ formatDateTime(selectedProject.created_at) }}</div>
          </div>

          <div class="detail-section">
            <div class="mini-label">目标 URL（{{ selectedProjectTargets.length }}）</div>
            <p v-if="projectDetailLoading && !selectedProjectTargets.length" class="hint" role="status">正在读取项目配置…</p>
            <p v-else-if="!selectedProjectTargets.length" class="hint">暂未配置目标 URL，可在工作台中导入文档或手动添加。</p>
            <div v-else class="subcase-list">
              <div v-for="t in selectedProjectTargets" :key="t.id" class="subcase-row">
                <span class="tag">{{ t.service_name }}</span>
                <strong>{{ t.label }}</strong>
                <span class="mono subcase-model">{{ t.base_url || '待绑定' }}</span>
                <span class="tag">{{ t.endpoint_count }} 接口</span>
              </div>
            </div>
          </div>

          <div class="detail-section">
            <div class="mini-label">项目测试记录（{{ selectedProjectRuns.length }}）</div>
            <p v-if="projectDetailLoading && !selectedProjectRuns.length" class="hint" role="status">正在读取测试记录…</p>
            <p v-else-if="!selectedProjectRuns.length" class="hint">该项目尚未执行过测试，点击右上角「在工作台打开」即可勾选目标 URL 并启动测试。</p>
            <div v-else class="subcase-list">
              <div v-for="run in selectedProjectRuns" :key="run.id" class="subcase-row">
                <span
                  class="tag"
                  :class="`tag-${projectVerdictMeta(run.status === 'running' || run.status === 'queued' ? 'running' : run.verdict).tone}`"
                >
                  {{ projectVerdictMeta(run.status === 'running' || run.status === 'queued' ? 'running' : run.verdict).label }}
                </span>
                <span class="subcase-model truncate" :title="run.name">{{ run.name }}</span>
                <span class="row-time">{{ formatDateTime(run.created_at) }}</span>
                <button
                  type="button"
                  class="btn btn-sm"
                  @click="openProjectInWorkbench(selectedProject.id, run.id)"
                >
                  查看
                </button>
                <a class="btn btn-sm" :href="acceptanceReportUrl(run.id)" download>导出报告</a>
                <button
                  v-if="run.status !== 'running' && run.status !== 'queued'"
                  type="button"
                  class="btn btn-ghost btn-sm"
                  title="删除这条记录"
                  aria-label="删除这条测试记录"
                  :disabled="deletingIds.has(run.id)"
                  @click="removeProjectRun(run)"
                >
                  <Trash2 :size="12" />
                </button>
              </div>
            </div>
          </div>
        </template>
        <EmptyState
          v-else
          :icon="FolderKanban"
          title="选择左侧一个项目"
          description="这里会显示工作台中保存的项目详情、目标 URL 清单、历次测试记录与报告导出，并支持一键进入工作台。"
        />
      </div>
      <div v-else class="detail scroll-y">
        <template v-if="selectedModelTest">
          <div class="detail-head">
            <div class="detail-title-row">
              <strong class="detail-title-text">{{ selectedModelTest.title || selectedModelTest.base_url }}</strong>
              <span v-if="resolveAiBadge(selectedModelTest)" class="tag tag-info ai-badge">
                {{ resolveAiBadge(selectedModelTest) }}
              </span>
            </div>
            <div class="detail-title-row">
              <span class="tag" :class="`tag-${modelRunStatusMeta(selectedModelTest.status).tone}`">
                {{ modelRunStatusMeta(selectedModelTest.status).label }}
              </span>
              <span class="tag">
                {{ MODEL_PROTOCOL_LABELS[selectedModelTest.resolved_protocol || selectedModelTest.protocol] || (selectedModelTest.resolved_protocol || selectedModelTest.protocol) }}
              </span>
              <span class="tag">{{ selectedModelTest.target_models.length }} 模型</span>
              <span v-if="selectedModelTest.total_rounds > 1" class="tag">
                {{ selectedModelTest.completed_rounds }} / {{ selectedModelTest.total_rounds }} 轮 · 冷却 {{ selectedModelTest.cooldown_ms }}ms
              </span>
              <span v-if="selectedModelTest.summary?.avg_latency_ms != null" class="tag">
                平均 {{ Math.round(selectedModelTest.summary.avg_latency_ms) }}ms
              </span>
              <div class="row-fill" />
              <button
                type="button"
                class="btn btn-sm btn-accent"
                data-testid="btn-open-model-testing-page"
                @click="openModelTestInPage(selectedModelTest.id)"
              >
                <ExternalLink :size="12" />
                {{ COPY.historyActions.openModelTesting }}
              </button>
              <button
                type="button"
                class="btn btn-ghost btn-sm"
                title="删除这条记录"
                aria-label="删除这条记录"
                :disabled="deletingIds.has(selectedModelTest.id)"
                @click="removeModelTestRecord(selectedModelTest.id)"
              >
                <Trash2 :size="12" />
              </button>
            </div>
            <div class="detail-url mono">{{ selectedModelTest.base_url }}</div>
            <div class="hint">
              创建于 {{ formatDateTime(selectedModelTest.created_at) }}
              <template v-if="selectedModelTest.finished_at"> · 结束于 {{ formatDateTime(selectedModelTest.finished_at) }}</template>
            </div>
          </div>

          <p v-if="selectedModelTest.error_message" class="detail-error">{{ selectedModelTest.error_message }}</p>

          <div v-if="selectedModelTest.summary_text || selectedModelTest.summary" class="detail-section">
            <div class="mini-label">探测摘要</div>
            <p v-if="selectedModelTest.summary_text" class="model-summary-text">{{ selectedModelTest.summary_text }}</p>
            <div v-if="selectedModelTest.summary" class="detail-title-row">
              <span class="tag tag-success">可用 {{ selectedModelTest.summary.available_count }}</span>
              <span v-if="selectedModelTest.summary.unavailable_count" class="tag tag-danger">不可用 {{ selectedModelTest.summary.unavailable_count }}</span>
              <span v-if="selectedModelTest.summary.error_count" class="tag tag-danger">异常 {{ selectedModelTest.summary.error_count }}</span>
              <span class="tag tag-info">工具调用 {{ selectedModelTest.summary.tool_supported_count }}</span>
              <span class="tag">流式 {{ selectedModelTest.summary.streaming_supported_count }}</span>
              <span class="tag">结构化 {{ selectedModelTest.summary.structured_output_supported_count }}</span>
              <span v-if="selectedModelTest.summary.avg_ttft_ms != null" class="tag">
                平均 TTFT {{ Math.round(selectedModelTest.summary.avg_ttft_ms) }}ms
              </span>
            </div>
          </div>

          <div class="detail-section">
            <div class="mini-label">模型能力矩阵（{{ selectedModelTest.models_snapshot.length }}）</div>
            <div v-if="selectedModelTest.models_snapshot.length" class="model-table-wrap">
              <table class="history-model-table">
                <thead>
                  <tr>
                    <th>模型 ID</th>
                    <th>类型</th>
                    <th>可用性</th>
                    <th>工具调用</th>
                    <th>流式 SSE</th>
                    <th>结构化输出</th>
                  </tr>
                </thead>
                <tbody>
                  <tr v-for="model in selectedModelTest.models_snapshot" :key="model.id">
                    <td class="mono">{{ model.id }}</td>
                    <td>{{ MODEL_CATEGORY_LABELS[model.model_type] ?? model.model_type }}</td>
                    <td>
                      <span class="tag" :class="`tag-${modelCapabilityTone(model.availability?.status)}`">
                        {{ modelCapabilityLabel(model.availability, 'availability') }}
                      </span>
                    </td>
                    <td>
                      <span class="tag" :class="`tag-${modelCapabilityTone(model.tool_calling?.status)}`">
                        {{ modelCapabilityLabel(model.tool_calling, 'tool') }}
                      </span>
                    </td>
                    <td>
                      <span class="tag" :class="`tag-${modelCapabilityTone(model.streaming?.status)}`">
                        {{ modelCapabilityLabel(model.streaming, 'streaming') }}
                      </span>
                    </td>
                    <td>
                      <span class="tag" :class="`tag-${modelCapabilityTone(model.structured_output?.status)}`">
                        {{ modelCapabilityLabel(model.structured_output, 'structured') }}
                      </span>
                    </td>
                  </tr>
                </tbody>
              </table>
            </div>
            <p v-else class="hint">暂无模型画像快照。</p>
          </div>

          <div v-if="selectedModelTest.sub_cases.length" class="detail-section">
            <div class="mini-label">子用例快照（{{ selectedModelTest.sub_cases.length }}）</div>
            <div class="subcase-list">
              <div v-for="sub in selectedModelTest.sub_cases" :key="sub.case_id" class="subcase-row">
                <span class="tag">R{{ sub.round_index }}</span>
                <span class="mono subcase-model">{{ sub.model_id }}</span>
                <span class="tag" :class="`tag-${modelCapabilityTone(sub.status)}`">{{ modelSubCaseStatusLabel(sub.status) }}</span>
                <span v-if="sub.latency_ms != null" class="row-time">{{ Math.round(sub.latency_ms) }}ms</span>
                <span v-if="sub.ttft_ms != null" class="row-time">TTFT {{ Math.round(sub.ttft_ms) }}ms</span>
              </div>
            </div>
          </div>
        </template>
        <p v-else-if="modelTestLoading" class="hint" role="status">正在读取大模型测试详情…</p>
        <EmptyState
          v-else
          :icon="Inbox"
          title="选择左侧一条大模型测试记录"
          description="这里会显示目标协议、多轮摘要、模型能力矩阵与子用例快照，并支持一键在大模型测试页打开。"
        />
      </div>
      </template>
    </ResizableSplit>
  </div>
</template>

<style scoped>
.history-page {
  display: flex;
  flex-direction: column;
  height: 100%;
  min-height: 0;
}

.page-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 12px;
  padding: 16px 16px 10px;
  flex: none;
}

.page-title {
  margin: 0;
  font-size: 15px;
  font-weight: 650;
  letter-spacing: -0.015em;
}

.page-actions {
  display: flex;
  gap: 7px;
  flex: none;
}

.tabs {
  display: flex;
  gap: 2px;
  padding: 0 16px;
  border-bottom: 1px solid var(--border-subtle);
  flex: none;
  flex-wrap: wrap;
}

.tab {
  height: 33px;
  padding: 0 11px;
  border: 0;
  border-bottom: 2px solid transparent;
  background: transparent;
  color: var(--text-secondary);
  font-size: 12.5px;
}

.tab-active {
  color: var(--accent);
  font-weight: 600;
}

.results-split { flex: 1; }

.list-pane {
  display: flex;
  flex-direction: column;
  height: 100%;
  min-width: 0;
  min-height: 0;
}

.filter-bar {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px;
  padding: 8px 12px;
  border-bottom: 1px solid var(--border-subtle);
  flex: none;
}

.filter-search {
  position: relative;
  display: flex;
  align-items: center;
  flex: 1 1 130px;
  min-width: 0;
}

.filter-icon {
  position: absolute;
  left: 8px;
  color: var(--text-tertiary);
  pointer-events: none;
}

.filter-input {
  width: 100%;
  min-width: 0;
  height: 28px;
  padding: 0 8px 0 26px;
  font-size: 11.5px;
}

.filter-status {
  flex: none;
  width: 112px;
  height: 28px;
  padding: 0 6px;
  font-size: 11.5px;
}

.filter-clear {
  flex: none;
  width: 26px;
  height: 28px;
  padding: 0;
  justify-content: center;
}

.list {
  flex: 1;
  min-height: 0;
  padding: 10px 12px 16px;
}

.row {
  display: flex;
  align-items: center;
  gap: 8px;
  width: 100%;
  padding: 8px 10px;
  border: 1.5px solid transparent;
  border-radius: var(--radius-ink-sm);
  background: transparent;
  text-align: left;
}

.row:hover {
  background: var(--bg-hover);
  border-color: var(--border-subtle);
}

.row-active {
  background: var(--accent-soft);
  border-color: var(--ink-stroke);
}

.row-main {
  flex: 1;
  min-width: 0;
}

.row-top {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 11px;
}

.row-title-line {
  display: flex;
  align-items: center;
  gap: 6px;
  min-width: 0;
  margin-top: 2px;
}

.row-title-line .row-url {
  margin-top: 0;
  flex: 1;
  min-width: 0;
}

.ai-badge {
  flex: none;
  font-size: 10px;
  line-height: 1.2;
}

.row-status {
  font-family: var(--font-mono);
  font-weight: 600;
}

.tone-success { color: var(--success); }
.tone-info { color: var(--info); }
.tone-warning { color: var(--warning); }
.tone-danger { color: var(--danger); }
.tone-neutral { color: var(--text-tertiary); }

.row-time,
.row-date {
  color: var(--text-tertiary);
  font-family: var(--font-mono);
  font-size: 10.5px;
}

.row-fill {
  flex: 1;
}

.row-url {
  margin-top: 2px;
  font-size: 11.5px;
  color: var(--text-secondary);
}

.row-origin {
  margin-top: 1px;
  font-size: 10.5px;
  color: var(--text-tertiary);
}

.row-chevron {
  color: var(--text-tertiary);
  flex: none;
}

.detail {
  flex: 1;
  min-width: 0;
  min-height: 0;
  padding: 12px 16px 20px;
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.detail-head {
  display: flex;
  flex-direction: column;
  gap: 5px;
}

.detail-title-row {
  display: flex;
  align-items: center;
  gap: 7px;
  flex-wrap: wrap;
}

.detail-title-text {
  font-size: 13px;
  font-weight: 600;
  color: var(--text-primary);
  word-break: break-word;
}

.detail-url {
  font-size: 12px;
  color: var(--text-secondary);
  word-break: break-all;
}

.detail-running {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 9px 11px;
  border-radius: var(--radius-md);
  background: var(--info-soft, var(--accent-soft));
  color: var(--info, var(--accent));
  font-size: 11.5px;
}

.running-dot {
  color: var(--info, var(--accent));
  flex: none;
}

@keyframes history-pulse {
  0%, 100% {
    opacity: 1;
    transform: scale(1);
  }
  50% {
    opacity: 0.4;
    transform: scale(0.8);
  }
}

.detail-error {
  display: flex;
  gap: 8px;
  padding: 9px 11px;
  border-radius: var(--radius-md);
  background: var(--danger-soft);
  color: var(--danger);
  font-size: 11.5px;
}

.detail-section {
  border-top: 1px solid var(--border-subtle);
  padding-top: 10px;
}

.mini-label {
  font-size: 10.5px;
  font-weight: 600;
  letter-spacing: 0.06em;
  text-transform: uppercase;
  color: var(--text-tertiary);
  margin-bottom: 6px;
}

.header-line {
  display: flex;
  gap: 10px;
  padding: 4px 0;
  border-bottom: 1px dashed var(--border-subtle);
  font-size: 11px;
}

.header-name {
  flex: none;
  min-width: 130px;
  font-weight: 600;
  color: var(--text-secondary);
}

.header-value {
  color: var(--text-tertiary);
  word-break: break-all;
}

.code {
  margin: 0;
  padding: 10px 12px;
  border-radius: var(--radius-md);
  background: var(--bg-sunken);
  border: 1px solid var(--border-subtle);
  font-size: 11.5px;
  line-height: 1.65;
  white-space: pre-wrap;
  word-break: break-word;
  max-height: 320px;
  overflow: auto;
}

.model-summary-text {
  margin: 0 0 8px;
  font-size: 12px;
  color: var(--text-primary);
  line-height: 1.6;
}

.model-table-wrap {
  overflow-x: auto;
  border: 1px solid var(--border-subtle);
  border-radius: var(--radius-md);
}

.history-model-table {
  width: 100%;
  border-collapse: collapse;
  font-size: 11.5px;
}

.history-model-table th,
.history-model-table td {
  padding: 7px 10px;
  text-align: left;
  border-bottom: 1px solid var(--border-subtle);
  white-space: nowrap;
}

.history-model-table th {
  background: var(--bg-subtle);
  font-size: 11px;
  font-weight: 600;
  color: var(--text-tertiary);
}

.subcase-list {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.subcase-row {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
  padding: 6px 8px;
  border: 1px solid var(--border-subtle);
  border-radius: var(--radius-sm);
  background: var(--bg-subtle);
  font-size: 11.5px;
}

.subcase-model {
  font-weight: 600;
  color: var(--text-primary);
}

.results-split.split-horizontal .list-pane { border-right: 1px solid var(--border-subtle); }
.results-split.split-vertical .list-pane { border-bottom: 1px solid var(--border-subtle); }
.stream-events { display: flex; flex-direction: column; gap: 8px; }
.stream-event-item { display: flex; flex-direction: column; gap: 4px; }
.stream-subcase-groups { display: flex; flex-direction: column; gap: 12px; }
.stream-subcase-block {
  display: flex;
  flex-direction: column;
  gap: 8px;
  padding: 10px 12px;
  border: 1px solid var(--border-subtle);
  border-radius: var(--radius-md);
  background: var(--bg-subtle);
}
</style>
