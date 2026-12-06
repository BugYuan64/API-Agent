<script setup lang="ts">
/**
 * 中央单纵向滚动区（极简清爽版 · URL → 接口 → 用例结果行 + 详情弹窗 + 单独测试跳转）：
 * - 参照首页手绘极简风的留白与呼吸感，去除多层套娃框、重复进度条与冗长刷屏报错；
 * - 每个目标 URL 与接口仅展示核心结果与极简统计，用例自动精简短标题且合并多轮重复行；
 * - 点击用例行直接弹出「详情」弹窗查看完整标题、全部轮次（R0/R1…）与断言明细；
 * - 每个用例行尾提供「单独测试」按钮，确认后跳转对应测试页并自动预填请求数据，直接点击开始测试即可运行。
 */
import { computed, ref, watch } from 'vue'
import {
  Check,
  ChevronDown,
  ChevronRight,
  ChevronsDownUp,
  ChevronsUpDown,
  ExternalLink,
  Eye,
  MessageSquareText,
  Pencil,
  Trash2,
} from 'lucide-vue-next'
import AppModal from '@/components/AppModal.vue'
import LazyStatusSvg from '@/components/LazyStatusSvg.vue'
import { describeError } from '@/api/client'
import type { WorkbenchEndpointProgressPayload } from '@/api/types'
import {
  deleteProjectCase,
  updateProjectCase,
  type AppliedSkillSnapshot,
  type CaseRequestSpec,
  type CatalogEndpoint,
  type ProjectCase,
  type ProjectTargetUrl,
  type TestCategory,
  type UrlRunAssertionItem,
  type UrlRunCaseRound,
  type UrlRunCaseSummary,
  type UrlRunEndpointSummary,
  type UrlRunSummary,
} from '@/api/workbench'
import type { WorkbenchNodeContext } from '@/lib/assistantContext'
import { COPY } from '@/lib/copy'
import { TEST_CATEGORY_LABEL } from '@/lib/testCategories'
import { shortHostLabel } from '@/lib/testAnalytics'
import {
  buildSoloTestConfirmMessage,
  buildSoloTestHandoff,
  type SoloCaseSpecSource,
  type SoloTestHandoffPayload,
} from '@/lib/soloTestHandoff'

const props = defineProps<{
  projectId: string
  projectName: string
  checkedTargets: ProjectTargetUrl[]
  endpoints: CatalogEndpoint[]
  cases: ProjectCase[]
  frozenCases?: SoloCaseSpecSource[]
  urlSummaries: Record<string, UrlRunSummary>
  selectedEndpointsByUrl?: Record<string, string[]>
  endpointProgress?: Record<string, WorkbenchEndpointProgressPayload>
  activeRunId: string | null
  activeRunStatus?: string | null
  appliedSkills: AppliedSkillSnapshot[]
  runInProgress: boolean
  locked?: boolean
}>()

const isLocked = computed(() => Boolean(props.runInProgress || props.locked))

function resolveEndpointProgress(
  targetId: string,
  endpointKey: string,
): WorkbenchEndpointProgressPayload | null {
  if (!props.endpointProgress) return null
  return (
    props.endpointProgress[`${targetId}::${endpointKey}`] ??
    props.endpointProgress[endpointKey] ??
    null
  )
}

const emit = defineEmits<{
  (event: 'explain', payload: { context: WorkbenchNodeContext; prompt: string }): void
  (event: 'toggle-endpoint', payload: { targetUrlId: string; endpointKey: string }): void
  (
    event: 'toggle-url-endpoints',
    payload: { targetUrlId: string; endpointKeys: string[]; selectAll: boolean },
  ): void
  (
    event: 'solo-test',
    payload: {
      target: ProjectTargetUrl
      endpoint: CatalogEndpoint
      caseObj: UrlRunCaseSummary
      handoff: SoloTestHandoffPayload
      hasCaseSpec: boolean
    },
  ): void
  (event: 'case-updated', updated: ProjectCase): void
  (event: 'case-deleted', caseId: string): void
}>()

function isEndpointSelected(targetId: string, endpointKey: string): boolean {
  if (!props.selectedEndpointsByUrl) return true
  const list = props.selectedEndpointsByUrl[targetId]
  if (!list) return true
  return list.includes(endpointKey)
}

function selectedCountForTarget(targetId: string, eps: CatalogEndpoint[]): number {
  if (!eps.length) return 0
  return eps.filter(ep => isEndpointSelected(targetId, ep.key)).length
}

/** 用户手动展开/折叠的 (target_url_id::endpoint_key) 集合，原位刷新不跳动。 */
const expandedEndpointKeys = ref<Record<string, boolean>>({})

function rowKey(targetId: string, endpointKey: string): string {
  return `${targetId}::${endpointKey}`
}

function toggleEndpoint(targetId: string, endpointKey: string): void {
  const key = rowKey(targetId, endpointKey)
  expandedEndpointKeys.value[key] = !isEndpointExpanded(targetId, endpointKey)
}

function isEndpointExpanded(targetId: string, endpointKey: string): boolean {
  const key = rowKey(targetId, endpointKey)
  if (key in expandedEndpointKeys.value) return Boolean(expandedEndpointKeys.value[key])
  const epSummary = findEndpointSummary(targetId, endpointKey)
  if (!epSummary) return false
  return (
    epSummary.status === 'failed' ||
    epSummary.status === 'insufficient_evidence' ||
    epSummary.cases.length > 0
  )
}

function areAllEndpointsExpanded(targetId: string, endpointKeys: string[]): boolean {
  if (endpointKeys.length === 0) return false
  return endpointKeys.every(ek => isEndpointExpanded(targetId, ek))
}

function toggleAllEndpointsForTarget(targetId: string, endpointKeys: string[]): void {
  if (endpointKeys.length === 0) return
  const shouldCollapse = areAllEndpointsExpanded(targetId, endpointKeys)
  const next = { ...expandedEndpointKeys.value }
  for (const ek of endpointKeys) {
    next[rowKey(targetId, ek)] = !shouldCollapse
  }
  expandedEndpointKeys.value = next
}

/** 供父组件在第一步生成测试用例完成后自动展开对应接口，方便用户直接审阅和修改用例。 */
function expandEndpoints(endpointKeys: string[]): void {
  const keySet = new Set(endpointKeys)
  const next = { ...expandedEndpointKeys.value }
  for (const target of props.checkedTargets) {
    for (const ep of matchEndpointsForTarget(target)) {
      if (keySet.size === 0 || keySet.has(ep.key)) {
        next[rowKey(target.id, ep.key)] = true
      }
    }
  }
  expandedEndpointKeys.value = next
}

defineExpose({ expandEndpoints })

function matchEndpointsForTarget(target: ProjectTargetUrl): CatalogEndpoint[] {
  const exact = props.endpoints.filter(
    ep => (ep.service_key || 'default') === target.service_key,
  )
  if (exact.length > 0) return exact
  if (target.service_key === 'default') {
    return [...props.endpoints]
  }
  return []
}

function displayMethodLabel(method: string): string {
  return method === 'WEBSOCKET' ? 'WS' : method
}

function formatNetStatusLabel(method: string, httpStatus: number | null): string {
  if (httpStatus === null) return '无响应'
  if (method === 'WEBSOCKET' && httpStatus === 101) return 'WS 101'
  return `HTTP ${httpStatus}`
}

function findEndpointSummary(
  targetId: string,
  endpointKey: string,
): UrlRunEndpointSummary | undefined {
  const u = props.urlSummaries[targetId]
  return u?.endpoints?.find(e => e.endpoint_key === endpointKey)
}

function fallbackCasesForEndpoint(endpointKey: string): UrlRunCaseSummary[] {
  const matched = props.cases.filter(
    c => c.endpoint_key === endpointKey && c.approval_status !== 'archived',
  )
  return matched.map(c => ({
    case_id: c.id,
    case_name: c.name,
    category: c.category,
    status: 'pending',
    http_status: null,
    latency_ms: null,
    error_kind: null,
    rounds: [],
  }))
}

/** 合并运行结果与当前项目已保存用例：运行中以实时流为准，空闲时同步呈现新生成及已编辑的待审用例。 */
function resolveCasesForEndpoint(
  endpointKey: string,
  epSum: UrlRunEndpointSummary | null,
): UrlRunCaseSummary[] {
  if (props.runInProgress) {
    return epSum && epSum.cases.length > 0 ? epSum.cases : fallbackCasesForEndpoint(endpointKey)
  }
  const saved = props.cases.filter(
    c => c.endpoint_key === endpointKey && c.approval_status !== 'archived',
  )
  if (!epSum || epSum.cases.length === 0) {
    return fallbackCasesForEndpoint(endpointKey)
  }
  if (saved.length === 0) {
    return epSum.cases
  }
  const seenIds = new Set(epSum.cases.map(rc => rc.case_id))
  const merged: UrlRunCaseSummary[] = [...epSum.cases]
  for (const sc of saved) {
    if (!seenIds.has(sc.id)) {
      merged.push({
        case_id: sc.id,
        case_name: sc.name,
        category: sc.category,
        status: 'pending',
        http_status: null,
        latency_ms: null,
        error_kind: null,
        rounds: [],
      })
    }
  }
  return merged
}

interface CleanCaseRow {
  rowId: string
  caseObj: UrlRunCaseSummary
  shortTitle: string
  latestRound: UrlRunCaseRound | null
  roundCount: number
  latestRoundLabel: string
  status: string
  httpStatus: number | null
  latencyMs: number | null
  errorKind: string | null
  assertions: UrlRunAssertionItem[]
}

/** 将冗长的自动生成用例名精简为干净可读的短标题，完整名称保留在详情弹窗与 title 中。 */
function shortenCaseTitle(
  rawName: string,
  endpointPath: string,
  endpointSummary?: string | null,
): string {
  let s = (rawName || '').trim()
  if (!s) return '未命名用例'

  // 去除开头的接口路径、方法+路径或接口摘要前缀（仅剥离真正的接口标识前缀，不误删业务用例标题前段）
  const prefixes = [
    endpointPath,
    endpointSummary?.trim() || '',
  ].filter(Boolean)

  for (const sep of [' · ', '·', ' - ', ' — ']) {
    const idx = s.indexOf(sep)
    if (idx > 0) {
      const head = s.slice(0, idx).trim()
      const tail = s.slice(idx + sep.length).trim()
      const headIsEndpointPrefix =
        head === endpointPath ||
        head === (endpointSummary?.trim() || '') ||
        /^(GET|POST|PUT|PATCH|DELETE|HEAD|OPTIONS|WEBSOCKET|WS)\s+\//i.test(head) ||
        head.startsWith('/') ||
        prefixes.some(p => p && head === p)
      if (headIsEndpointPrefix && tail.length >= 2) {
        s = tail
        break
      }
    }
  }

  // 简化常见固定冗余词组
  s = s
    .replace(/^参数校验[：:\s]*/, '')
    .replace(/^(查询参数|路径参数|请求体字段|请求体|请求头)\s*/, '')
    .replace(/^正常请求功能验证$/, '正常功能')
    .replace(/^异常响应格式与堆栈零泄露检查$/, '异常与零泄露')
    .replace(/（传[^）]{4,}）/g, '')
    .replace(/\s+/g, ' ')
    .trim()

  return s.length > 26 ? `${s.slice(0, 25)}…` : s
}

function shortHostOf(baseUrl: string | null | undefined): string {
  return shortHostLabel(baseUrl ?? '')
}

function buildCleanCaseRows(
  target: ProjectTargetUrl,
  endpoint: CatalogEndpoint,
  cases: UrlRunCaseSummary[],
): CleanCaseRow[] {
  return cases.map(c => {
    const latestRound = c.rounds.length > 0 ? c.rounds[c.rounds.length - 1] : null
    const status = latestRound?.status ?? c.status
    const httpStatus = latestRound?.http_status ?? c.http_status
    const latencyMs = latestRound?.latency_ms ?? c.latency_ms
    const errorKind = latestRound?.error_kind ?? c.error_kind
    const assertions = latestRound?.assertions ?? []
    const latestRoundLabel = latestRound ? `R${latestRound.round_index}` : ''
    return {
      rowId: `${target.id}::${endpoint.key}::${c.case_id}`,
      caseObj: c,
      shortTitle: shortenCaseTitle(c.case_name, endpoint.path, endpoint.summary),
      latestRound,
      roundCount: c.rounds.length,
      latestRoundLabel,
      status,
      httpStatus,
      latencyMs,
      errorKind,
      assertions,
    }
  })
}

interface TargetGroupView {
  target: ProjectTargetUrl
  summary: UrlRunSummary | null
  endpoints: Array<{
    endpoint: CatalogEndpoint
    summary: UrlRunEndpointSummary | null
    liveProgress: WorkbenchEndpointProgressPayload | null
    isGenerating: boolean
    isGeneratingActive: boolean
    isGeneratingQueued: boolean
    isGeneratingReady: boolean
    isTestingLive: boolean
    cases: UrlRunCaseSummary[]
    rows: CleanCaseRow[]
    status: string
    httpStatus: number | null
    totalCases: number
    doneCases: number
    passedCount: number
    failedCount: number
    skippedCount: number
    insufficientCount: number
    avgLatencyMs: number | null
  }>
  progressPercent: number
}

const urlGroups = computed<TargetGroupView[]>(() =>
  props.checkedTargets.map(target => {
    const summary = props.urlSummaries[target.id] ?? null
    const matchedEps = matchEndpointsForTarget(target)
    const epViews = matchedEps.map(ep => {
      const liveProgress = resolveEndpointProgress(target.id, ep.key)
      const isGenerating = liveProgress?.phase === 'generating'
      const isGeneratingActive = isGenerating && liveProgress?.status === 'generating'
      const isGeneratingQueued = isGenerating && liveProgress?.status === 'queued'
      const isGeneratingReady = isGenerating && liveProgress?.status === 'ready'
      const isTestingLive = liveProgress?.phase === 'testing' && liveProgress.status === 'testing'
      const epSum = isGenerating
        ? null
        : (summary?.endpoints?.find(e => e.endpoint_key === ep.key) ?? null)
      const liveReadyCases: UrlRunCaseSummary[] =
        isGeneratingReady && Array.isArray(liveProgress?.cases) && liveProgress.cases.length > 0
          ? liveProgress.cases.map(item => ({
              case_id: item.case_id,
              case_name: item.case_name,
              category: item.category,
              status: 'pending',
              http_status: null,
              latency_ms: null,
              error_kind: null,
              rounds: [],
            }))
          : []
      const caseList = isGenerating
        ? liveReadyCases.length > 0
          ? liveReadyCases
          : fallbackCasesForEndpoint(ep.key)
        : resolveCasesForEndpoint(ep.key, epSum)
      const rows = buildCleanCaseRows(target, ep, caseList)
      const passedCount = isGenerating
        ? 0
        : (epSum?.passed ?? caseList.filter(c => c.status === 'passed').length)
      const failedCount = isGenerating
        ? 0
        : (epSum?.failed ?? caseList.filter(c => c.status === 'failed').length)
      const skippedCount = isGenerating
        ? 0
        : (epSum?.skipped ?? caseList.filter(c => c.status === 'skipped').length)
      const insufficientCount = isGenerating
        ? 0
        : (epSum?.insufficient_evidence ??
          caseList.filter(c => c.status === 'insufficient_evidence').length)
      const doneCases = passedCount + failedCount + skippedCount + insufficientCount
      const liveTotal = liveProgress?.total_cases ?? liveProgress?.target_count ?? liveProgress?.generated_count ?? 0
      const totalCases = Math.max(caseList.length, doneCases, liveTotal)
      const latencies = isGenerating
        ? []
        : rows
            .map(r => r.latencyMs)
            .filter((v): v is number => typeof v === 'number' && Number.isFinite(v) && v >= 0)
      const avgLatencyMs = latencies.length
        ? Math.round(latencies.reduce((a, b) => a + b, 0) / latencies.length)
        : null
      const selected = isEndpointSelected(target.id, ep.key)
      const derivedStatus = isGeneratingActive
        ? 'generating'
        : isGeneratingQueued
          ? 'queued'
          : isGeneratingReady
            ? 'ready'
            : isTestingLive
              ? 'running'
              : (epSum?.status ?? (props.runInProgress && selected ? 'pending' : 'idle'))
      return {
        endpoint: ep,
        summary: epSum,
        liveProgress,
        isGenerating,
        isGeneratingActive,
        isGeneratingQueued,
        isGeneratingReady,
        isTestingLive,
        cases: caseList,
        rows,
        status: derivedStatus,
        httpStatus: epSum?.http_status ?? null,
        totalCases,
        doneCases,
        passedCount,
        failedCount,
        skippedCount,
        insufficientCount,
        avgLatencyMs,
      }
    })
    const doneCount = summary
      ? summary.passed + summary.failed + summary.skipped + summary.insufficient_evidence
      : 0
    const totalCount = Math.max(
      summary?.total_cases ?? 0,
      epViews.reduce((s, e) => s + Math.max(e.cases.length, 1), 0),
    )
    const progressPercent =
      totalCount > 0 ? Math.min(100, Math.round((doneCount / totalCount) * 100)) : 0
    return {
      target,
      summary,
      endpoints: epViews,
      progressPercent,
    }
  }),
)

/** 切换项目时重置展开记忆，避免跨项目残留状态。 */
watch(
  () => props.projectId,
  () => {
    expandedEndpointKeys.value = {}
  },
)

/** 若新失败出现，温和地仅展开失败项，不重置用户已手动折叠/展开的其他项。 */
const failedEndpointKeys = computed(() => {
  const keys: string[] = []
  for (const u of Object.values(props.urlSummaries)) {
    for (const ep of u.endpoints ?? []) {
      if (ep.status === 'failed') {
        keys.push(rowKey(u.target_url_id, ep.endpoint_key))
      }
    }
  }
  return keys
})

watch(failedEndpointKeys, keys => {
  for (const key of keys) {
    if (!(key in expandedEndpointKeys.value)) {
      expandedEndpointKeys.value[key] = true
    }
  }
})

function statusText(status: string): string {
  switch (status) {
    case 'passed':
      return '通过'
    case 'failed':
      return '失败'
    case 'skipped':
      return '跳过'
    case 'insufficient_evidence':
      return '待证'
    case 'running':
      return '运行中'
    case 'pending':
      return '待测'
    default:
      return '就绪'
  }
}

/** 从统一 10 类测试元数据读取中文类别名称。 */
function categoryText(cat: string): string {
  return (TEST_CATEGORY_LABEL as Record<string, string>)[cat] || cat || '通用'
}

function formatErrorKindHint(errorKind: string | null | undefined, baseUrl?: string | null): string {
  if (!errorKind) return ''
  const target = baseUrl ? ` ${baseUrl}` : ''
  switch (errorKind) {
    case 'request_failed':
      return `连接失败：无法连接目标服务${target}（端口未监听或服务未启动）`
    case 'timeout':
      return `请求超时：目标服务${target} 未在限定时间内响应`
    case 'target_rejected':
      return `地址受限：目标服务${target} 未通过安全白名单校验`
    case 'write_not_allowed':
      return '未开启写操作权限，已安全跳过'
    case 'invalid_url':
      return `地址无效：请检查并重新绑定目标 URL${target}`
    default:
      return `传输异常：${errorKind}`
  }
}

function formatVal(value: unknown): string {
  if (value === undefined) return '—'
  if (value === null) return 'null'
  if (Array.isArray(value)) {
    if (value.length === 0) return '无'
    if (value.length <= 4 && value.every(v => typeof v === 'string' || typeof v === 'number')) {
      return value.map(v => String(v)).join('、')
    }
  }
  if (typeof value === 'string') return value.length > 88 ? `${value.slice(0, 88)}…` : value
  const text = JSON.stringify(value)
  return text.length > 100 ? `${text.slice(0, 100)}…` : text
}

function assertionKindLabel(kind: string): string {
  switch (kind) {
    case 'status':
      return '状态码'
    case 'content_type':
      return '响应类型'
    case 'json_equals':
      return '字段值匹配'
    case 'json_exists':
      return '字段存在性'
    case 'response_time':
      return '响应耗时'
    case 'no_stacktrace_leak':
      return '内部错误零泄露'
    case 'sensitive_field_redaction':
      return '敏感字段脱敏'
    case 'transport':
      return '网络与传输'
    case 'ws_handshake':
    case 'handshake_status':
      return 'WS 握手状态'
    default:
      return kind || '断言检查'
  }
}

interface PlannedAssertionView {
  label: string
  kind: string
  pointer: string
  expectedText: string
}

function formatPlannedAssertions(assertions: unknown[]): PlannedAssertionView[] {
  const out: PlannedAssertionView[] = []
  for (const item of assertions) {
    if (!item || typeof item !== 'object') continue
    const rec = item as Record<string, unknown>
    const kind = String(rec.kind || 'check')
    const pointer = String(rec.pointer || '')
    const hasExp = rec.expected !== undefined && rec.expected !== null && rec.expected !== ''
    out.push({
      label: assertionKindLabel(kind),
      kind,
      pointer,
      expectedText: hasExp ? formatVal(rec.expected) : '',
    })
  }
  return out
}

// ---------- Case / Endpoint Detail Modal ----------
interface DetailModalTarget {
  target: ProjectTargetUrl
  endpoint: CatalogEndpoint
  epSummary: UrlRunEndpointSummary | null
  caseObj: UrlRunCaseSummary | null
  cases: UrlRunCaseSummary[]
}

const detailTarget = ref<DetailModalTarget | null>(null)
const detailModalOpen = computed({
  get: () => detailTarget.value !== null,
  set: (v: boolean) => {
    if (!v) {
      detailTarget.value = null
      resetCaseEditState()
    }
  },
})

// ---------- Inline Case Review / Edit / Delete inside Detail Modal ----------
const CASE_CATEGORY_OPTIONS: Array<{ value: TestCategory; label: string }> = [
  { value: 'functional', label: '正向功能' },
  { value: 'validation', label: '参数校验' },
  { value: 'exception', label: '异常安全' },
  { value: 'auth', label: '鉴权边界' },
  { value: 'security', label: '安全防护' },
  { value: 'idempotency', label: '幂等一致' },
  { value: 'workflow', label: '业务链路' },
  { value: 'performance', label: '性能基准' },
  { value: 'dependency_fault', label: '依赖容错' },
  { value: 'compatibility', label: '协议兼容' },
]

const editingCaseId = ref<string | null>(null)
const savingCaseEdit = ref(false)
const deletingCaseId = ref<string | null>(null)
const confirmDeleteCaseId = ref<string | null>(null)
const caseEditError = ref('')

const editForm = ref({
  name: '',
  category: 'functional' as TestCategory,
  path: '',
  queryJson: '{}',
  headersJson: '{}',
  bodyText: '',
  messagesText: '',
  wsExpectStatus: '',
  assertionsJson: '[]',
  rationale: '',
  isWebSocket: false,
})

function resetCaseEditState(): void {
  editingCaseId.value = null
  savingCaseEdit.value = false
  deletingCaseId.value = null
  confirmDeleteCaseId.value = null
  caseEditError.value = ''
}

function findEditableProjectCase(caseId: string): ProjectCase | null {
  return props.cases.find(c => c.id === caseId) ?? null
}

function isCaseWebSocket(
  spec: Partial<CaseRequestSpec> | null | undefined,
  method?: string,
): boolean {
  return (
    spec?.method === 'WEBSOCKET' ||
    spec?.protocol === 'websocket' ||
    method === 'WEBSOCKET'
  )
}

interface CaseSpecPreview {
  method: string
  path: string
  query: Record<string, string>
  headers: Record<string, string>
  body: unknown
  messages: string[]
  assertions: unknown[]
  isWebSocket: boolean
  rationale: string
}

function getCaseSpecPreview(caseId: string, fallbackMethod: string, fallbackPath: string): CaseSpecPreview | null {
  const src = findCaseSpecSource(caseId)
  const spec = src?.request_spec
  if (!spec) return null
  const method = String(spec.method || fallbackMethod || 'GET')
  const path = String(spec.path || fallbackPath || '')
  return {
    method,
    path,
    query: (spec.query as Record<string, string> | undefined) ?? {},
    headers: (spec.headers as Record<string, string> | undefined) ?? {},
    body: spec.body,
    messages: Array.isArray(spec.messages) ? spec.messages : [],
    assertions: Array.isArray(spec.assertions) ? spec.assertions : [],
    isWebSocket: isCaseWebSocket(spec, method),
    rationale: findEditableProjectCase(caseId)?.rationale || '',
  }
}

function startEditingCase(caseId: string): void {
  const projCase = findEditableProjectCase(caseId)
  if (!projCase || isLocked.value) return
  const spec = projCase.request_spec
  const isWs = isCaseWebSocket(spec)
  editForm.value = {
    name: projCase.name || '',
    category: projCase.category || 'functional',
    path: spec?.path || '',
    queryJson: JSON.stringify(spec?.query ?? {}, null, 2),
    headersJson: JSON.stringify(spec?.headers ?? {}, null, 2),
    bodyText:
      spec?.body === undefined || spec?.body === null
        ? ''
        : typeof spec.body === 'string'
          ? spec.body
          : JSON.stringify(spec.body, null, 2),
    messagesText: Array.isArray(spec?.messages) ? spec.messages.join('\n') : '',
    wsExpectStatus:
      spec?.expect_handshake_status !== undefined && spec?.expect_handshake_status !== null
        ? String(spec.expect_handshake_status)
        : '101',
    assertionsJson: JSON.stringify(spec?.assertions ?? [], null, 2),
    rationale: projCase.rationale || '',
    isWebSocket: isWs,
  }
  caseEditError.value = ''
  confirmDeleteCaseId.value = null
  editingCaseId.value = caseId
}

function cancelEditingCase(): void {
  editingCaseId.value = null
  caseEditError.value = ''
}

function parseStringRecordJson(raw: string, label: string): Record<string, string> {
  const trimmed = raw.trim()
  if (!trimmed) return {}
  let parsed: unknown
  try {
    parsed = JSON.parse(trimmed)
  } catch {
    throw new Error(`${label} 不是合法的 JSON 格式`)
  }
  if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) {
    throw new Error(`${label} 必须是 JSON 对象（例如 {"key": "value"}）`)
  }
  const out: Record<string, string> = {}
  for (const [k, v] of Object.entries(parsed as Record<string, unknown>)) {
    out[k] = v === null || v === undefined ? '' : String(v)
  }
  return out
}

async function saveCaseEdit(caseId: string): Promise<void> {
  const projCase = findEditableProjectCase(caseId)
  if (!projCase) return
  caseEditError.value = ''

  const cleanName = editForm.value.name.trim()
  if (!cleanName) {
    caseEditError.value = '用例名称不能为空'
    return
  }
  const cleanPath = editForm.value.path.trim()
  if (!cleanPath.startsWith('/')) {
    caseEditError.value = '请求路径必须以 / 开头'
    return
  }

  let parsedQuery: Record<string, string>
  let parsedHeaders: Record<string, string>
  let parsedAssertions: CaseRequestSpec['assertions']
  let parsedBody: unknown = null
  try {
    parsedQuery = parseStringRecordJson(editForm.value.queryJson, 'Query 参数')
    parsedHeaders = parseStringRecordJson(editForm.value.headersJson, 'Headers 请求头')
    const rawAssert = editForm.value.assertionsJson.trim()
    const maybeAssert = rawAssert ? JSON.parse(rawAssert) : []
    if (!Array.isArray(maybeAssert)) {
      throw new Error('断言规则必须是 JSON 数组')
    }
    parsedAssertions = maybeAssert as CaseRequestSpec['assertions']
  } catch (err) {
    caseEditError.value = err instanceof Error ? err.message : 'JSON 参数解析失败'
    return
  }

  const nextSpec: CaseRequestSpec = {
    ...projCase.request_spec,
    path: cleanPath,
    query: parsedQuery,
    headers: parsedHeaders,
    assertions: parsedAssertions,
  }

  if (editForm.value.isWebSocket) {
    nextSpec.messages = editForm.value.messagesText
      .split(/\r?\n/)
      .map(line => line.trim())
      .filter(Boolean)
    const statusRaw = editForm.value.wsExpectStatus.trim()
    if (statusRaw) {
      const code = Number(statusRaw)
      if (!Number.isInteger(code) || code < 100 || code > 599) {
        caseEditError.value = '预期握手状态码必须是 100-599 的整数'
        return
      }
      nextSpec.expect_handshake_status = code
    }
  } else {
    const rawBody = editForm.value.bodyText.trim()
    if (!rawBody) {
      parsedBody = null
    } else {
      try {
        parsedBody = JSON.parse(rawBody)
      } catch {
        parsedBody = rawBody
      }
    }
    nextSpec.body = parsedBody
  }

  savingCaseEdit.value = true
  try {
    const updated = await updateProjectCase(props.projectId, caseId, {
      name: cleanName,
      category: editForm.value.category,
      rationale: editForm.value.rationale.trim(),
      request_spec: nextSpec,
    })
    if (detailTarget.value) {
      const patchCaseSummary = (item: UrlRunCaseSummary): UrlRunCaseSummary =>
        item.case_id === updated.id
          ? { ...item, case_name: updated.name, category: updated.category }
          : item
      detailTarget.value = {
        ...detailTarget.value,
        caseObj: detailTarget.value.caseObj
          ? patchCaseSummary(detailTarget.value.caseObj)
          : null,
        cases: detailTarget.value.cases.map(patchCaseSummary),
      }
    }
    emit('case-updated', updated)
    editingCaseId.value = null
  } catch (err) {
    caseEditError.value = describeError(err)
  } finally {
    savingCaseEdit.value = false
  }
}

async function confirmDeleteCase(caseId: string): Promise<void> {
  if (isLocked.value || deletingCaseId.value) return
  deletingCaseId.value = caseId
  caseEditError.value = ''
  try {
    await deleteProjectCase(props.projectId, caseId)
    emit('case-deleted', caseId)
    if (editingCaseId.value === caseId) {
      editingCaseId.value = null
    }
    confirmDeleteCaseId.value = null
    if (detailTarget.value) {
      const remaining = detailTarget.value.cases.filter(c => c.case_id !== caseId)
      if (remaining.length === 0) {
        detailTarget.value = null
      } else {
        detailTarget.value = {
          ...detailTarget.value,
          caseObj:
            detailTarget.value.caseObj?.case_id === caseId
              ? remaining[0]
              : detailTarget.value.caseObj,
          cases: remaining,
        }
      }
    }
  } catch (err) {
    caseEditError.value = describeError(err)
  } finally {
    deletingCaseId.value = null
  }
}

function formatSpecJsonInline(val: unknown): string {
  if (val === undefined || val === null) return ''
  if (typeof val === 'string') return val.length > 180 ? `${val.slice(0, 180)}…` : val
  const text = JSON.stringify(val)
  return text.length > 180 ? `${text.slice(0, 180)}…` : text
}

function openCaseDetail(
  target: ProjectTargetUrl,
  endpoint: CatalogEndpoint,
  epSummary: UrlRunEndpointSummary | null,
  caseObj: UrlRunCaseSummary,
): void {
  resetCaseEditState()
  detailTarget.value = {
    target,
    endpoint,
    epSummary,
    caseObj,
    cases: [caseObj],
  }
}

function openCaseEditor(
  target: ProjectTargetUrl,
  endpoint: CatalogEndpoint,
  epSummary: UrlRunEndpointSummary | null,
  caseObj: UrlRunCaseSummary,
): void {
  openCaseDetail(target, endpoint, epSummary, caseObj)
  startEditingCase(caseObj.case_id)
}

function openEndpointDetail(
  target: ProjectTargetUrl,
  endpoint: CatalogEndpoint,
  epSummary: UrlRunEndpointSummary | null,
  cases: UrlRunCaseSummary[],
): void {
  resetCaseEditState()
  detailTarget.value = {
    target,
    endpoint,
    epSummary,
    caseObj: null,
    cases,
  }
}

const detailModalTitle = computed(() => {
  const d = detailTarget.value
  if (!d) return '测试详情'
  if (d.caseObj) return d.caseObj.case_name
  return `${d.endpoint.method} ${d.endpoint.path}`
})

const detailModalSubtitle = computed(() => {
  const d = detailTarget.value
  if (!d) return ''
  const host = d.target.base_url || ''
  return `${d.target.service_name} · ${d.target.label}${host ? ` (${host})` : ''}`
})

function buildPeerNodes(endpointKey: string, excludeTargetId: string) {
  const peers: NonNullable<WorkbenchNodeContext['peer_nodes']> = []
  for (const target of props.checkedTargets) {
    if (target.id === excludeTargetId) continue
    const epSum = findEndpointSummary(target.id, endpointKey)
    if (!epSum) continue
    peers.push({
      label: `${target.service_name} · ${target.label}`,
      base_url: target.base_url || '',
      verdict: epSum.status,
      http_status: epSum.http_status,
    })
  }
  return peers
}

function askXiaoyForEndpoint(
  target: ProjectTargetUrl,
  ep: CatalogEndpoint,
  epSum: UrlRunEndpointSummary | null,
  specificCase?: UrlRunCaseSummary,
  specificRound?: UrlRunCaseRound,
): void {
  const chosenCase =
    specificCase ??
    epSum?.cases.find(c => c.status === 'failed') ??
    epSum?.cases[0]
  const chosenRound =
    specificRound ?? chosenCase?.rounds[chosenCase.rounds.length - 1]
  const roundIdx = chosenRound?.round_index ?? null
  const httpStatus =
    chosenRound?.http_status ?? chosenCase?.http_status ?? epSum?.http_status ?? null
  const latencyMs = chosenRound?.latency_ms ?? chosenCase?.latency_ms ?? null
  const errorKind = chosenRound?.error_kind ?? chosenCase?.error_kind ?? null
  const assertions = chosenRound?.assertions ?? []
  const verdict = chosenRound?.status ?? chosenCase?.status ?? epSum?.status ?? 'pending'
  const endpointText = `${ep.method} ${ep.path}`
  const targetUrl = target.base_url || ''

  const context: WorkbenchNodeContext = {
    page: 'workbench',
    has_result: Boolean(chosenRound || epSum),
    project_id: props.projectId,
    project_name: props.projectName,
    run_id: props.activeRunId,
    service_key: target.service_key,
    service_name: target.service_name,
    target_url_id: target.id,
    target_label: target.label,
    target_url: targetUrl,
    endpoint: endpointText,
    endpoint_key: ep.key,
    case_id: chosenCase?.case_id ?? null,
    case_name: chosenCase?.case_name,
    round_index: roundIdx,
    status: verdict,
    verdict,
    http_status: httpStatus,
    latency_ms: latencyMs,
    error_kind: errorKind,
    assertions,
    peer_nodes: buildPeerNodes(ep.key, target.id),
    applied_skills: props.appliedSkills.map(s => ({ id: s.id, scope: s.scope, name: s.name })),
  }

  const roundLabel = roundIdx !== null ? `第 ${roundIdx} 轮（Round ${roundIdx}）` : '当前'
  const statusHint = httpStatus !== null ? `（HTTP ${httpStatus}）` : ''
  const prompt =
    `请解释【${target.service_name} · ${target.label}】（${targetUrl}）上接口 ` +
    `${endpointText}${chosenCase ? ` 用例「${chosenCase.case_name}」` : ''} 在${roundLabel}` +
    `的测试结果${statusHint}及断言证据，并与同接口其他已勾选节点对比可能原因。`

  emit('explain', { context, prompt })
}

function askXiaoyFromModal(): void {
  const d = detailTarget.value
  if (!d) return
  const chosenCase = d.caseObj ?? undefined
  const chosenRound = chosenCase?.rounds[chosenCase.rounds.length - 1]
  askXiaoyForEndpoint(d.target, d.endpoint, d.epSummary, chosenCase, chosenRound)
  detailTarget.value = null
}

// ---------- Solo Test Confirmation Modal ----------
interface PendingSoloTestTarget {
  target: ProjectTargetUrl
  endpoint: CatalogEndpoint
  caseObj: UrlRunCaseSummary
  handoff: SoloTestHandoffPayload
  hasCaseSpec: boolean
}

const pendingSoloTest = ref<PendingSoloTestTarget | null>(null)
const soloConfirmModalOpen = computed({
  get: () => pendingSoloTest.value !== null,
  set: (v: boolean) => {
    if (!v) pendingSoloTest.value = null
  },
})

const soloConfirmMessage = computed(() =>
  pendingSoloTest.value ? buildSoloTestConfirmMessage(pendingSoloTest.value.handoff.pageName) : '',
)

/** 查找用例对应的请求规格（先查当前项目用例，再查当前运行冻结快照），用于单独测试自动预填。 */
function findCaseSpecSource(caseId: string): ProjectCase | SoloCaseSpecSource | null {
  const fromProject = props.cases.find(c => c.id === caseId)
  if (fromProject) return fromProject
  const fromFrozen = props.frozenCases?.find(c => c.id === caseId)
  if (fromFrozen) return fromFrozen
  return null
}

/** 点击用例行尾「单独测试」时弹出二次确认框，展示目标测试页名称与预填摘要。 */
function requestSoloTest(
  target: ProjectTargetUrl,
  endpoint: CatalogEndpoint,
  caseObj: UrlRunCaseSummary,
): void {
  const matchedSpec = findCaseSpecSource(caseObj.case_id)
  const handoff = buildSoloTestHandoff({
    target,
    endpoint,
    caseSummary: caseObj,
    projectCase: matchedSpec,
  })
  pendingSoloTest.value = {
    target,
    endpoint,
    caseObj,
    handoff,
    hasCaseSpec: Boolean(matchedSpec?.request_spec),
  }
}

/** 从用例详情弹窗底部触发单独测试，关闭详情后弹出跳转确认框。 */
function requestSoloTestFromModal(): void {
  const d = detailTarget.value
  if (!d?.caseObj) return
  const { target, endpoint, caseObj } = d
  detailTarget.value = null
  requestSoloTest(target, endpoint, caseObj)
}

/** 确认跳转到对应测试页并交由工作台写入一次性预填数据后导航。 */
function confirmSoloTest(): void {
  const pending = pendingSoloTest.value
  if (!pending) return
  pendingSoloTest.value = null
  emit('solo-test', pending)
}
</script>

<template>
  <div class="multi-url-feed" data-testid="multi-url-feed">
    <div v-if="urlGroups.length === 0" class="feed-empty-card">
      <svg class="empty-sketch" width="56" height="38" viewBox="0 0 64 44" fill="none" aria-hidden="true">
        <path
          d="M6 12 C18 9, 44 10, 58 12 M6 22 C20 20, 46 21, 58 22 M6 32 C18 30, 40 31, 50 32"
          stroke="currentColor"
          stroke-width="2"
          stroke-linecap="round"
        />
        <circle cx="55" cy="32" r="4" stroke="var(--accent)" stroke-width="2" />
      </svg>
      <h3>尚未勾选目标 URL</h3>
      <p>请在上方勾选至少一个目标地址，展开查看对应接口与测试结果。</p>
    </div>

    <article
      v-for="group in urlGroups"
      :key="group.target.id"
      class="url-group-section"
      :data-target-url-id="group.target.id"
      :data-base-url="group.target.base_url || ''"
      data-testid="url-group-card"
    >
      <!-- Level 1: Minimalist URL Group Header -->
      <header class="url-head">
        <div class="url-head-left">
          <h3 class="url-node-name" :title="`${group.target.service_name} · ${group.target.label}`">
            {{ group.target.label }}
          </h3>
          <code class="url-host mono" :title="group.target.base_url || ''">
            {{ shortHostOf(group.target.base_url) }}
          </code>
          <button
            v-if="group.endpoints.length > 0"
            type="button"
            class="url-expand-toggle-btn"
            data-testid="btn-url-toggle-expand-all"
            :aria-expanded="
              areAllEndpointsExpanded(
                group.target.id,
                group.endpoints.map(e => e.endpoint.key),
              )
            "
            :title="
              areAllEndpointsExpanded(
                group.target.id,
                group.endpoints.map(e => e.endpoint.key),
              )
                ? '一键收起该服务下全部接口测试用例'
                : '一键展开该服务下全部接口测试用例'
            "
            @click="
              toggleAllEndpointsForTarget(
                group.target.id,
                group.endpoints.map(e => e.endpoint.key),
              )
            "
          >
            <ChevronsDownUp
              v-if="
                areAllEndpointsExpanded(
                  group.target.id,
                  group.endpoints.map(e => e.endpoint.key),
                )
              "
              :size="12"
            />
            <ChevronsUpDown v-else :size="12" />
            <span>
              {{
                areAllEndpointsExpanded(
                  group.target.id,
                  group.endpoints.map(e => e.endpoint.key),
                )
                  ? '一键收起'
                  : '一键展开'
              }}
            </span>
          </button>
        </div>

        <div class="url-head-right">
          <span
            v-if="group.summary"
            class="url-outcome-brief mono"
            data-testid="url-outcome-brief"
          >
            <span v-if="group.summary.passed > 0" class="u-pass">{{ group.summary.passed }} 通过</span>
            <span v-if="group.summary.failed > 0" class="u-fail">{{ group.summary.failed }} 失败</span>
            <span v-if="group.summary.skipped > 0" class="u-skip">{{ group.summary.skipped }} 跳过</span>
            <span
              v-if="
                group.summary.passed === 0 &&
                group.summary.failed === 0 &&
                group.summary.skipped === 0
              "
              class="u-skip"
            >
              {{ statusText(group.summary.verdict) }}
            </span>
          </span>

          <div v-if="group.endpoints.length > 0" class="url-sel-tools">
            <span class="sel-count mono" data-testid="url-ep-sel-count">
              {{ selectedCountForTarget(group.target.id, group.endpoints.map(e => e.endpoint)) }}/{{
                group.endpoints.length
              }}
            </span>
            <button
              type="button"
              class="quiet-link"
              :disabled="isLocked"
              data-testid="btn-url-select-all-eps"
              @click="
                emit('toggle-url-endpoints', {
                  targetUrlId: group.target.id,
                  endpointKeys: group.endpoints.map(e => e.endpoint.key),
                  selectAll: true,
                })
              "
            >
              全选
            </button>
            <button
              type="button"
              class="quiet-link"
              :disabled="isLocked"
              data-testid="btn-url-clear-eps"
              @click="
                emit('toggle-url-endpoints', {
                  targetUrlId: group.target.id,
                  endpointKeys: [],
                  selectAll: false,
                })
              "
            >
              清空
            </button>
          </div>
        </div>
      </header>

      <!-- Subtle running progress hairline (only visible while running) -->
      <div v-if="runInProgress" class="running-hairline" aria-hidden="true">
        <div class="running-hairline-fill" :style="{ width: `${group.progressPercent}%` }" />
      </div>

      <!-- Level 2: Clean Endpoint List -->
      <div v-if="group.endpoints.length === 0" class="url-empty-note">
        暂未匹配到接口
      </div>

      <div v-else class="ep-list">
        <section
          v-for="item in group.endpoints"
          :key="rowKey(group.target.id, item.endpoint.key)"
          class="ep-block"
          :class="{ 'is-unchecked': !isEndpointSelected(group.target.id, item.endpoint.key) }"
          :data-endpoint-key="item.endpoint.key"
          :data-status="item.status"
        >
          <div
            class="ep-row"
            :class="{ 'is-live-active': item.isGeneratingActive || item.isTestingLive }"
            :data-live-active="String(item.isGeneratingActive || item.isTestingLive)"
            role="button"
            tabindex="0"
            :aria-expanded="isEndpointExpanded(group.target.id, item.endpoint.key)"
            @click="toggleEndpoint(group.target.id, item.endpoint.key)"
            @keydown.enter.prevent="toggleEndpoint(group.target.id, item.endpoint.key)"
            @keydown.space.prevent="toggleEndpoint(group.target.id, item.endpoint.key)"
          >
            <label class="ep-chk-wrap" @click.stop>
              <input
                type="checkbox"
                class="ep-chk"
                :checked="isEndpointSelected(group.target.id, item.endpoint.key)"
                :disabled="isLocked"
                :aria-label="`勾选接口 ${item.endpoint.method} ${item.endpoint.path}`"
                data-testid="endpoint-checkbox"
                @change="
                  emit('toggle-endpoint', {
                    targetUrlId: group.target.id,
                    endpointKey: item.endpoint.key,
                  })
                "
              />
            </label>

            <span class="ep-chev" aria-hidden="true">
              <ChevronDown v-if="isEndpointExpanded(group.target.id, item.endpoint.key)" :size="14" />
              <ChevronRight v-else :size="14" />
            </span>

            <span
              class="ep-method mono"
              :data-method="item.endpoint.method"
              :title="item.endpoint.method === 'WEBSOCKET' ? 'WEBSOCKET 长连接' : item.endpoint.method"
            >
              {{ displayMethodLabel(item.endpoint.method) }}
            </span>

            <code class="ep-path mono" :title="item.endpoint.summary || item.endpoint.path">
              {{ item.endpoint.path }}
            </code>

            <div class="ep-right">
              <span
                v-if="!item.isGenerating && item.avgLatencyMs !== null"
                class="ep-lat mono"
              >
                {{ item.avgLatencyMs }}ms
              </span>

              <span
                v-if="item.isGenerating || item.isTestingLive || item.totalCases > 0 || item.status !== 'idle'"
                class="ep-result-pill mono"
                :class="{ 'is-shimmer': item.isGeneratingActive || item.isTestingLive }"
                :data-status="item.status"
                data-testid="ep-case-progress"
              >
                <template v-if="item.isGeneratingActive">
                  <LazyStatusSvg variant="generating" :size="14" />
                  <span>生成中…</span>
                </template>
                <template v-else-if="item.isGeneratingQueued">
                  <span>待生成</span>
                </template>
                <template v-else-if="item.isGeneratingReady">
                  <span>已生成 {{ item.liveProgress?.generated_count || item.liveProgress?.target_count || item.totalCases }} 用例</span>
                </template>
                <template v-else-if="item.isTestingLive || item.status === 'running'">
                  <LazyStatusSvg variant="testing" :size="14" />
                  <template v-if="(item.liveProgress?.total_cases ?? 0) > 0 || item.totalCases > 0">
                    <span>测试中 {{ item.liveProgress?.done_cases ?? item.doneCases }}/{{ item.liveProgress?.total_cases || item.totalCases }}</span>
                  </template>
                  <template v-else>
                    <span>测试中…</span>
                  </template>
                </template>
                <template v-else-if="item.doneCases > 0">
                  通过 {{ item.passedCount }}/{{ item.totalCases }}
                </template>
                <template v-else-if="item.totalCases > 0">
                  {{ item.totalCases }} 用例
                </template>
                <template v-else>
                  {{ statusText(item.status) }}
                </template>
              </span>

              <!-- Subtle hidden-until-hover action buttons -->
              <div class="ep-hover-actions" @click.stop>
                <button
                  v-if="item.cases.length > 0"
                  type="button"
                  class="icon-text-btn"
                  title="查看该接口全部用例与断言详情"
                  data-testid="btn-endpoint-detail"
                  @click="openEndpointDetail(group.target, item.endpoint, item.summary, item.cases)"
                >
                  <Eye :size="12" />
                  <span>详情</span>
                </button>
                <button
                  type="button"
                  class="icon-text-btn"
                  title="让 Agent 结合当前节点证据解释"
                  data-testid="btn-ask-xiaoy"
                  @click="askXiaoyForEndpoint(group.target, item.endpoint, item.summary)"
                >
                  <MessageSquareText :size="12" />
                  <span>Agent</span>
                </button>
              </div>
            </div>
          </div>

          <!-- Level 3: Minimalist Result Rows (Short Title + Outcome + Detail Modal Trigger) -->
          <div
            v-if="isEndpointExpanded(group.target.id, item.endpoint.key)"
            class="cases-panel"
          >
            <div v-if="item.rows.length === 0" class="cases-empty">暂无用例</div>
            <ul v-else class="case-list" data-testid="endpoint-cases-list">
              <li
                v-for="row in item.rows"
                :key="row.rowId"
                class="case-row"
                :data-status="row.status"
                data-testid="endpoint-case-row"
                @click="openCaseDetail(group.target, item.endpoint, item.summary, row.caseObj)"
              >
                <span class="case-dot" :data-status="row.status" aria-hidden="true" />
                <span class="case-short-name" :title="row.caseObj.case_name">
                  {{ row.shortTitle }}
                </span>
                <span
                  v-if="row.roundCount > 1"
                  class="case-rounds-hint mono"
                  :title="`共执行 ${row.roundCount} 轮，点击详情查看各轮记录`"
                >
                  {{ row.roundCount }}轮
                </span>

                <span class="case-spacer" />

                <span class="case-net mono">
                  <template v-if="row.httpStatus !== null">{{ formatNetStatusLabel(item.endpoint.method, row.httpStatus) }}</template>
                  <template v-else-if="row.status === 'skipped'">跳过</template>
                  <template v-else-if="row.status === 'pending'">—</template>
                  <template v-else>无响应</template>
                  <template v-if="row.latencyMs !== null"> · {{ Math.round(row.latencyMs) }}ms</template>
                </span>

                <span class="case-verdict" :data-status="row.status">
                  {{ statusText(row.status) }}
                </span>

                <button
                  v-if="!isLocked && findEditableProjectCase(row.caseObj.case_id)"
                  type="button"
                  class="case-detail-btn case-edit-btn"
                  data-testid="btn-case-edit"
                  title="审核并修改该测试用例的参数、请求体或断言"
                  @click.stop="openCaseEditor(group.target, item.endpoint, item.summary, row.caseObj)"
                >
                  编辑
                </button>

                <button
                  type="button"
                  class="case-detail-btn case-solo-btn"
                  data-testid="btn-case-solo-test"
                  title="跳转到对应测试页进行单独测试"
                  @click.stop="requestSoloTest(group.target, item.endpoint, row.caseObj)"
                >
                  {{ COPY.soloTest.buttonLabel }}
                </button>
              </li>
            </ul>
          </div>
        </section>
      </div>
    </article>

    <!-- Case / Endpoint Detail Modal -->
    <AppModal
      :open="detailModalOpen"
      :title="detailModalTitle"
      :subtitle="detailModalSubtitle"
      width="680px"
      @update:open="detailModalOpen = $event"
    >
      <div v-if="detailTarget" class="case-modal-body" data-testid="case-detail-modal">
        <div class="modal-ep-bar">
          <span class="ep-method mono" :data-method="detailTarget.endpoint.method">
            {{ displayMethodLabel(detailTarget.endpoint.method) }}
          </span>
          <code class="mono">{{ detailTarget.endpoint.path }}</code>
          <span v-if="detailTarget.endpoint.summary" class="modal-ep-sum">
            {{ detailTarget.endpoint.summary }}
          </span>
        </div>

        <div
          v-for="c in detailTarget.cases"
          :key="c.case_id"
          class="modal-case-card"
        >
          <div class="modal-case-head">
            <div class="modal-case-title-wrap">
              <span class="case-dot" :data-status="c.status" />
              <strong class="modal-case-name">{{ c.case_name }}</strong>
            </div>
            <div class="modal-case-tags">
              <span class="modal-chip">{{ categoryText(c.category) }}</span>
              <span class="case-verdict" :data-status="c.status">{{ statusText(c.status) }}</span>
              <template v-if="!isLocked && findEditableProjectCase(c.case_id)">
                <button
                  v-if="editingCaseId !== c.case_id"
                  type="button"
                  class="modal-inline-action"
                  data-testid="btn-modal-edit-case"
                  title="修改用例名称、参数、请求体或断言"
                  @click="startEditingCase(c.case_id)"
                >
                  <Pencil :size="11" />
                  <span>编辑</span>
                </button>
                <template v-if="confirmDeleteCaseId === c.case_id">
                  <button
                    type="button"
                    class="modal-inline-action is-danger"
                    data-testid="btn-modal-confirm-delete-case"
                    :disabled="deletingCaseId === c.case_id"
                    @click="confirmDeleteCase(c.case_id)"
                  >
                    <LazyStatusSvg v-if="deletingCaseId === c.case_id" variant="running" :size="11" />
                    <span>确认删除</span>
                  </button>
                  <button
                    type="button"
                    class="modal-inline-action"
                    @click="confirmDeleteCaseId = null"
                  >
                    取消
                  </button>
                </template>
                <button
                  v-else
                  type="button"
                  class="modal-inline-action is-danger-ghost"
                  data-testid="btn-modal-delete-case"
                  title="删除该测试用例"
                  @click="confirmDeleteCaseId = c.case_id"
                >
                  <Trash2 :size="11" />
                  <span>删除</span>
                </button>
              </template>
            </div>
          </div>

          <!-- Inline Case Editor (Review & Modify before Step 2) -->
          <div
            v-if="editingCaseId === c.case_id"
            class="case-edit-form"
            data-testid="case-edit-form"
          >
            <div class="case-edit-grid">
              <label class="case-edit-field">
                <span>用例名称</span>
                <input
                  v-model="editForm.name"
                  type="text"
                  class="input"
                  maxlength="160"
                  data-testid="case-edit-name"
                />
              </label>
              <label class="case-edit-field">
                <span>测试类别</span>
                <select
                  v-model="editForm.category"
                  class="select"
                  data-testid="case-edit-category"
                >
                  <option
                    v-for="opt in CASE_CATEGORY_OPTIONS"
                    :key="opt.value"
                    :value="opt.value"
                  >
                    {{ opt.label }}
                  </option>
                </select>
              </label>
            </div>

            <label class="case-edit-field">
              <span>请求路径</span>
              <input
                v-model="editForm.path"
                type="text"
                class="input mono"
                data-testid="case-edit-path"
              />
            </label>

            <div class="case-edit-grid">
              <label class="case-edit-field">
                <span>Query 参数 (JSON)</span>
                <textarea
                  v-model="editForm.queryJson"
                  class="textarea mono"
                  rows="3"
                  data-testid="case-edit-query"
                />
              </label>
              <label class="case-edit-field">
                <span>Headers 请求头 (JSON)</span>
                <textarea
                  v-model="editForm.headersJson"
                  class="textarea mono"
                  rows="3"
                  data-testid="case-edit-headers"
                />
              </label>
            </div>

            <template v-if="editForm.isWebSocket">
              <div class="case-edit-grid">
                <label class="case-edit-field">
                  <span>发送消息（每行一条）</span>
                  <textarea
                    v-model="editForm.messagesText"
                    class="textarea mono"
                    rows="3"
                    data-testid="case-edit-messages"
                  />
                </label>
                <label class="case-edit-field">
                  <span>预期握手状态码</span>
                  <input
                    v-model="editForm.wsExpectStatus"
                    type="text"
                    class="input mono"
                    placeholder="101"
                    data-testid="case-edit-ws-status"
                  />
                </label>
              </div>
            </template>
            <label v-else class="case-edit-field">
              <span>请求体 Body (JSON 或纯文本，留空为无请求体)</span>
              <textarea
                v-model="editForm.bodyText"
                class="textarea mono"
                rows="3"
                data-testid="case-edit-body"
              />
            </label>

            <label class="case-edit-field">
              <span>断言规则 (JSON 数组)</span>
              <textarea
                v-model="editForm.assertionsJson"
                class="textarea mono"
                rows="4"
                data-testid="case-edit-assertions"
              />
            </label>

            <label class="case-edit-field">
              <span>设计说明</span>
              <input
                v-model="editForm.rationale"
                type="text"
                class="input"
                maxlength="500"
                data-testid="case-edit-rationale"
              />
            </label>

            <p v-if="caseEditError" class="case-edit-error" role="alert">
              {{ caseEditError }}
            </p>

            <div class="case-edit-actions">
              <button
                type="button"
                class="btn btn-primary btn-sm"
                :disabled="savingCaseEdit"
                data-testid="btn-save-case-edit"
                @click="saveCaseEdit(c.case_id)"
              >
                <LazyStatusSvg v-if="savingCaseEdit" variant="running" :size="12" />
                <Check v-else :size="12" />
                <span>保存修改</span>
              </button>
              <button
                type="button"
                class="btn btn-ghost btn-sm"
                :disabled="savingCaseEdit"
                data-testid="btn-cancel-case-edit"
                @click="cancelEditingCase"
              >
                取消
              </button>
            </div>
          </div>

          <!-- Request Spec Preview (always visible when not editing so user can review before execution) -->
          <template v-else>
            <div
              v-for="specView in [getCaseSpecPreview(c.case_id, detailTarget.endpoint.method, detailTarget.endpoint.path)].filter((x): x is CaseSpecPreview => x !== null)"
              :key="`spec-${c.case_id}`"
              class="modal-spec-preview"
              data-testid="case-spec-preview"
            >
              <div class="spec-row">
                <span class="spec-k">请求</span>
                <code class="spec-v mono">
                  {{ displayMethodLabel(specView.method) }}
                  {{ specView.path }}
                </code>
              </div>
              <div v-if="Object.keys(specView.query).length > 0" class="spec-row">
                <span class="spec-k">Query</span>
                <code class="spec-v mono">
                  {{ formatSpecJsonInline(specView.query) }}
                </code>
              </div>
              <div v-if="Object.keys(specView.headers).length > 0" class="spec-row">
                <span class="spec-k">Headers</span>
                <code class="spec-v mono">
                  {{ formatSpecJsonInline(specView.headers) }}
                </code>
              </div>
              <div v-if="specView.isWebSocket && specView.messages.length > 0" class="spec-row">
                <span class="spec-k">WS 消息</span>
                <code class="spec-v mono">
                  {{ formatSpecJsonInline(specView.messages) }}
                </code>
              </div>
              <div
                v-else-if="specView.body !== null && specView.body !== undefined"
                class="spec-row"
              >
                <span class="spec-k">Body</span>
                <code class="spec-v mono">
                  {{ formatSpecJsonInline(specView.body) }}
                </code>
              </div>
              <div v-if="specView.assertions.length > 0" class="spec-row">
                <span class="spec-k">预期断言</span>
                <div class="spec-assert-chips">
                  <span
                    v-for="(pa, paIdx) in formatPlannedAssertions(specView.assertions)"
                    :key="paIdx"
                    class="spec-assert-chip"
                  >
                    <span class="spec-assert-label">{{ pa.label }}</span>
                    <code v-if="pa.pointer" class="spec-assert-ptr mono">{{ pa.pointer }}</code>
                    <template v-if="pa.expectedText">
                      <span class="spec-assert-arrow" aria-hidden="true">→</span>
                      <code class="spec-assert-exp mono">{{ pa.expectedText }}</code>
                    </template>
                  </span>
                </div>
              </div>
              <div v-if="specView.rationale" class="spec-row">
                <span class="spec-k">说明</span>
                <span class="spec-v">{{ specView.rationale }}</span>
              </div>
            </div>
          </template>

          <!-- No rounds yet -->
          <div v-if="c.rounds.length === 0" class="modal-round-empty">
            {{
              formatErrorKindHint(c.error_kind, detailTarget.target.base_url) ||
              '尚未执行，可点击上方「编辑」修改参数或断言，并在右侧 Agent 发起测试。'
            }}
          </div>

          <!-- All Rounds Detail -->
          <div v-else class="modal-rounds">
            <div
              v-for="rd in c.rounds"
              :key="rd.round_index"
              class="modal-round-item"
            >
              <div class="modal-round-head mono">
                <span class="rd-tag">Round {{ rd.round_index }}</span>
                <span>
                  {{ formatNetStatusLabel(detailTarget.endpoint.method, rd.http_status) }}
                </span>
                <span v-if="rd.latency_ms !== null">{{ Math.round(rd.latency_ms) }}ms</span>
                <span class="case-verdict" :data-status="rd.status">{{ statusText(rd.status) }}</span>
              </div>

              <div
                v-if="rd.http_status === null && rd.error_kind"
                class="modal-transport-err"
              >
                {{ formatErrorKindHint(rd.error_kind, detailTarget.target.base_url) }}
              </div>

              <ul v-if="rd.assertions.length > 0" class="modal-assert-list" data-testid="modal-assert-list">
                <li
                  v-for="(a, aIdx) in rd.assertions"
                  :key="aIdx"
                  class="modal-assert-card"
                  :data-pass="String(a.passed)"
                  data-testid="modal-assert-row"
                >
                  <div class="a-card-head">
                    <span class="a-status-pill" :data-pass="String(a.passed)">
                      {{ a.passed === true ? '✓ 通过' : a.passed === false ? '✕ 失败' : '? 待确认' }}
                    </span>
                    <span class="a-label">{{ assertionKindLabel(a.kind) }}</span>
                    <code class="a-kind-tag mono">
                      {{ a.kind }}<template v-if="a.pointer"> · {{ a.pointer }}</template>
                    </code>
                  </div>

                  <div
                    v-if="(a.expected !== undefined && a.expected !== null && a.expected !== '') || a.actual !== undefined"
                    class="a-compare-row mono"
                  >
                    <div
                      v-if="a.expected !== undefined && a.expected !== null && a.expected !== ''"
                      class="a-val-box is-expected"
                    >
                      <span class="a-val-badge">期望</span>
                      <span class="a-val-text">{{ formatVal(a.expected) }}</span>
                    </div>
                    <span
                      v-if="a.expected !== undefined && a.expected !== null && a.expected !== '' && a.actual !== undefined"
                      class="a-arrow-sep"
                      :data-pass="String(a.passed)"
                      aria-hidden="true"
                    >
                      →
                    </span>
                    <div
                      v-if="a.actual !== undefined"
                      class="a-val-box is-actual"
                      :data-pass="String(a.passed)"
                    >
                      <span class="a-val-badge">实际</span>
                      <span class="a-val-text">{{ formatVal(a.actual) }}</span>
                    </div>
                  </div>

                  <div
                    v-if="a.message && a.message !== 'Response could not be evaluated'"
                    class="a-msg"
                  >
                    {{ a.message }}
                  </div>
                </li>
              </ul>
            </div>
          </div>
        </div>
      </div>

      <template #footer>
        <button
          v-if="detailTarget?.caseObj"
          type="button"
          class="btn btn-accent btn-sm"
          data-testid="btn-modal-solo-test"
          @click="requestSoloTestFromModal"
        >
          <ExternalLink :size="13" />
          <span>{{ COPY.soloTest.buttonLabel }}</span>
        </button>
        <button
          type="button"
          class="btn btn-sm"
          data-testid="btn-modal-ask-xiaoy"
          @click="askXiaoyFromModal"
        >
          <MessageSquareText :size="13" />
          <span>让 Agent 解释</span>
        </button>
        <button type="button" class="btn btn-ghost btn-sm" @click="detailModalOpen = false">
          关闭
        </button>
      </template>
    </AppModal>

    <!-- Solo Test Redirect Confirmation Modal -->
    <AppModal
      :open="soloConfirmModalOpen"
      :title="COPY.soloTest.modalTitle"
      width="460px"
      @update:open="soloConfirmModalOpen = $event"
    >
      <div v-if="pendingSoloTest" class="solo-confirm-body" data-testid="solo-test-confirm-modal">
        <p class="solo-confirm-question">{{ soloConfirmMessage }}</p>
        <div class="solo-confirm-preview">
          <div class="solo-preview-name">{{ pendingSoloTest.handoff.caseName }}</div>
          <div class="solo-preview-target mono">
            <span
              v-if="pendingSoloTest.handoff.scope === 'console'"
              class="ep-method"
              :data-method="pendingSoloTest.handoff.method"
            >
              {{ pendingSoloTest.handoff.method }}
            </span>
            <span v-else-if="pendingSoloTest.handoff.scope === 'websocket'" class="ep-method">
              WS
            </span>
            <span class="solo-preview-url">
              {{
                pendingSoloTest.handoff.scope === 'model_testing'
                  ? pendingSoloTest.handoff.baseUrl
                  : pendingSoloTest.handoff.url
              }}
            </span>
          </div>
        </div>
        <p class="solo-confirm-hint">
          确定后将自动填好本次用例数据，在{{ pendingSoloTest.handoff.pageName }}直接点击「{{
            pendingSoloTest.handoff.actionLabel
          }}」即可开始测试。
        </p>
      </div>
      <template #footer>
        <button
          type="button"
          class="btn btn-ghost btn-sm"
          data-testid="btn-cancel-solo-test"
          @click="soloConfirmModalOpen = false"
        >
          {{ COPY.soloTest.cancelText }}
        </button>
        <button
          type="button"
          class="btn btn-accent btn-sm"
          data-testid="btn-confirm-solo-test"
          @click="confirmSoloTest"
        >
          <ExternalLink :size="13" />
          <span>{{ COPY.soloTest.confirmText }}</span>
        </button>
      </template>
    </AppModal>
  </div>
</template>

<style scoped>
.multi-url-feed {
  display: flex;
  flex-direction: column;
  gap: 20px;
  padding: 16px 20px 12px;
}

.feed-empty-card {
  display: flex;
  flex-direction: column;
  align-items: center;
  text-align: center;
  gap: 8px;
  padding: 40px 20px;
  border: 1px dashed var(--border-default);
  border-radius: 12px;
  color: var(--text-secondary);
}

.feed-empty-card h3 {
  margin: 0;
  font-size: 14px;
  color: var(--text-primary);
}

.feed-empty-card p {
  margin: 0;
  font-size: 12.5px;
  color: var(--text-tertiary);
}

/* Level 1: Minimalist URL Section (Editorial, zero heavy boxes) */
.url-group-section {
  display: flex;
  flex-direction: column;
}

.url-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
  padding: 0 2px 8px;
  border-bottom: 1px solid var(--border-subtle);
}

.url-head-left {
  display: flex;
  align-items: center;
  gap: 8px;
  min-width: 0;
  flex-wrap: wrap;
}

.url-node-name {
  margin: 0;
  font-size: 13.5px;
  font-weight: 700;
  color: var(--text-primary);
}

.url-host {
  font-size: 11.5px;
  color: var(--text-tertiary);
}

.url-expand-toggle-btn {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  height: 22px;
  padding: 0 8px;
  border: 1px solid var(--border-subtle);
  border-radius: 999px;
  background: var(--bg-surface);
  color: var(--text-secondary);
  font-size: 11px;
  font-weight: 500;
  line-height: 1;
  white-space: nowrap;
  cursor: pointer;
  transition: border-color 120ms ease, color 120ms ease, background 120ms ease;
}

.url-expand-toggle-btn:hover {
  border-color: var(--accent);
  color: var(--accent);
  background: var(--accent-soft);
}

.url-head-right {
  display: flex;
  align-items: center;
  gap: 12px;
  font-size: 11.5px;
}

.url-outcome-brief {
  display: inline-flex;
  align-items: center;
  gap: 8px;
}

.u-pass {
  color: var(--success);
  font-weight: 600;
}

.u-fail {
  color: var(--danger);
  font-weight: 600;
}

.u-skip {
  color: var(--text-tertiary);
}

.url-sel-tools {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  color: var(--text-tertiary);
}

.sel-count {
  font-size: 11px;
}

.quiet-link {
  border: 0;
  background: transparent;
  padding: 0 2px;
  font-size: 11.5px;
  color: var(--text-tertiary);
  cursor: pointer;
}

.quiet-link:hover:not(:disabled) {
  color: var(--accent);
}

.quiet-link:disabled {
  opacity: 0.45;
  cursor: not-allowed;
}

.running-hairline {
  height: 2px;
  width: 100%;
  background: var(--bg-subtle);
  overflow: hidden;
}

.running-hairline-fill {
  height: 100%;
  background: var(--accent);
  transition: width 220ms ease;
}

.url-empty-note {
  padding: 12px 4px;
  font-size: 12px;
  color: var(--text-tertiary);
}

/* Level 2: Clean Endpoint Rows */
.ep-list {
  display: flex;
  flex-direction: column;
}

.ep-block {
  border-bottom: 1px solid var(--border-subtle);
}

.ep-block.is-unchecked {
  opacity: 0.45;
}

.ep-row {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 9px 4px;
  cursor: pointer;
  user-select: none;
  transition: background 120ms ease;
}

.ep-row.is-live-active {
  background: color-mix(in srgb, var(--accent) 6%, transparent);
  box-shadow: inset 2.5px 0 0 var(--accent);
}

.ep-row:hover {
  background: var(--bg-subtle);
}

.ep-chk-wrap {
  display: inline-flex;
  align-items: center;
  cursor: pointer;
}

.ep-chk {
  margin: 0;
  width: 13.5px;
  height: 13.5px;
  accent-color: var(--accent);
  cursor: pointer;
}

.ep-chk:disabled {
  cursor: not-allowed;
  opacity: 0.5;
}

.ep-chev {
  color: var(--text-tertiary);
  display: inline-flex;
  align-items: center;
}

.ep-method {
  font-size: 11px;
  font-weight: 700;
  min-width: 36px;
  color: var(--accent);
}

.ep-method[data-method='GET'] {
  color: var(--success);
}

.ep-method[data-method='POST'] {
  color: var(--accent);
}

.ep-method[data-method='PUT'],
.ep-method[data-method='PATCH'] {
  color: var(--warning);
}

.ep-method[data-method='DELETE'] {
  color: var(--danger);
}

.ep-method[data-method='WEBSOCKET'] {
  color: var(--info, var(--accent));
}

.ep-path {
  font-size: 12.5px;
  font-weight: 500;
  color: var(--text-primary);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  flex: 1;
  min-width: 0;
}

.ep-right {
  display: inline-flex;
  align-items: center;
  gap: 10px;
  flex: none;
}

.ep-lat {
  font-size: 11px;
  color: var(--text-tertiary);
}

.ep-result-pill {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  font-size: 11px;
  font-weight: 600;
  padding: 1px 8px;
  border-radius: 999px;
  background: var(--bg-subtle);
  color: var(--text-secondary);
}

.ep-result-pill[data-status='passed'] {
  background: var(--success-soft);
  color: var(--success);
}

.ep-result-pill[data-status='failed'] {
  background: var(--danger-soft);
  color: var(--danger);
}

.ep-result-pill[data-status='running'],
.ep-result-pill[data-status='generating'] {
  position: relative;
  overflow: hidden;
  background: var(--accent-soft);
  color: var(--accent);
  border: 1px solid color-mix(in srgb, var(--accent) 32%, transparent);
}

.ep-result-pill.is-shimmer::after {
  content: '';
  position: absolute;
  inset: 0;
  background: linear-gradient(
    110deg,
    transparent 20%,
    color-mix(in srgb, var(--accent) 20%, transparent) 50%,
    transparent 80%
  );
  transform: translateX(-100%);
  animation: ep-pill-shimmer 1.6s ease-in-out infinite;
  pointer-events: none;
}

@keyframes ep-pill-shimmer {
  0% {
    transform: translateX(-100%);
  }
  100% {
    transform: translateX(100%);
  }
}

.ep-result-pill[data-status='queued'] {
  background: var(--bg-subtle);
  color: var(--text-tertiary);
}

.ep-result-pill[data-status='ready'] {
  background: var(--success-soft);
  color: var(--success);
}

@media (prefers-reduced-motion: reduce) {
  .ep-result-pill.is-shimmer::after {
    animation-duration: 1.6s !important;
    animation-iteration-count: infinite !important;
  }
}

:global(:root[data-motion='reduced']) .ep-result-pill.is-shimmer::after {
  animation: none !important;
}

/* Subtle hover-revealed controls */
.ep-hover-actions {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  opacity: 0.45;
  transition: opacity 140ms ease;
}

.ep-row:hover .ep-hover-actions,
.ep-hover-actions:focus-within {
  opacity: 1;
}

.icon-text-btn {
  display: inline-flex;
  align-items: center;
  gap: 3px;
  height: 22px;
  padding: 0 7px;
  border: 1px solid transparent;
  border-radius: 6px;
  background: transparent;
  color: var(--text-secondary);
  font-size: 11px;
  cursor: pointer;
}

.icon-text-btn:hover {
  border-color: var(--border-subtle);
  background: var(--bg-surface);
  color: var(--accent);
}

/* Level 3: Ultra-Clean Case Rows */
.cases-panel {
  padding: 2px 4px 10px 30px;
}

.cases-empty {
  padding: 6px 0;
  font-size: 11.5px;
  color: var(--text-tertiary);
}

.case-list {
  list-style: none;
  margin: 0;
  padding: 0;
  display: flex;
  flex-direction: column;
}

.case-row {
  display: flex;
  align-items: center;
  gap: 9px;
  padding: 5px 8px;
  border-radius: 7px;
  font-size: 12px;
  cursor: pointer;
  transition: background 120ms ease;
}

.case-row:hover {
  background: var(--bg-subtle);
}

.case-dot {
  width: 6.5px;
  height: 6.5px;
  border-radius: 999px;
  background: var(--border-default);
  flex: none;
}

.case-dot[data-status='passed'] {
  background: var(--success);
}

.case-dot[data-status='failed'] {
  background: var(--danger);
}

.case-dot[data-status='skipped'] {
  background: var(--text-tertiary);
}

.case-dot[data-status='insufficient_evidence'] {
  background: var(--warning);
}

.case-short-name {
  color: var(--text-primary);
  font-weight: 500;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.case-rounds-hint {
  font-size: 10px;
  color: var(--text-tertiary);
  padding: 0 5px;
  border-radius: 999px;
  background: var(--bg-subtle);
  flex: none;
}

.case-spacer {
  flex: 1;
  min-width: 8px;
}

.case-net {
  font-size: 11px;
  color: var(--text-tertiary);
  white-space: nowrap;
  flex: none;
}

.case-verdict {
  font-size: 11px;
  font-weight: 600;
  min-width: 28px;
  text-align: right;
  color: var(--text-tertiary);
  flex: none;
}

.case-verdict[data-status='passed'] {
  color: var(--success);
}

.case-verdict[data-status='failed'] {
  color: var(--danger);
}

.case-verdict[data-status='insufficient_evidence'] {
  color: var(--warning);
}

.case-detail-btn {
  border: 1px solid transparent;
  background: transparent;
  color: var(--text-tertiary);
  font-size: 11px;
  padding: 1px 7px;
  border-radius: 5px;
  cursor: pointer;
  opacity: 0.45;
  transition: opacity 120ms ease, border-color 120ms ease, color 120ms ease;
  flex: none;
}

.case-row:hover .case-detail-btn,
.case-detail-btn:focus-visible {
  opacity: 1;
  border-color: var(--border-subtle);
  background: var(--bg-surface);
  color: var(--accent);
}

.case-solo-btn {
  opacity: 0.72;
}

.solo-confirm-body {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.solo-confirm-question {
  margin: 0;
  font-size: 14px;
  font-weight: 600;
  color: var(--text-primary);
  line-height: 1.5;
}

.solo-confirm-preview {
  display: flex;
  flex-direction: column;
  gap: 5px;
  padding: 9px 11px;
  border: 1px solid var(--border-subtle);
  border-radius: 8px;
  background: var(--bg-subtle);
}

.solo-preview-name {
  font-size: 12.5px;
  font-weight: 600;
  color: var(--text-primary);
}

.solo-preview-target {
  display: flex;
  align-items: baseline;
  gap: 6px;
  font-size: 11.5px;
  color: var(--text-secondary);
  word-break: break-all;
}

.solo-preview-url {
  min-width: 0;
  overflow-wrap: anywhere;
}

.solo-confirm-hint {
  margin: 0;
  font-size: 12px;
  color: var(--text-secondary);
  line-height: 1.55;
}

/* Detail Modal */
.case-modal-body {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.modal-ep-bar {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
  padding: 8px 10px;
  border-radius: 8px;
  background: var(--bg-subtle);
  font-size: 12px;
}

.modal-ep-sum {
  color: var(--text-secondary);
}

.modal-case-card {
  border: 1px solid var(--border-subtle);
  border-radius: 8px;
  padding: 10px 12px;
  display: flex;
  flex-direction: column;
  gap: 8px;
  background: var(--bg-canvas);
}

.modal-case-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 10px;
}

.modal-case-title-wrap {
  display: inline-flex;
  align-items: center;
  gap: 7px;
  min-width: 0;
}

.modal-case-name {
  font-size: 12.5px;
  color: var(--text-primary);
  line-height: 1.4;
}

.modal-case-tags {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  flex: none;
}

.modal-chip {
  font-size: 10.5px;
  padding: 1px 7px;
  border-radius: 999px;
  background: var(--bg-subtle);
  color: var(--text-secondary);
}

.modal-round-empty {
  font-size: 12px;
  color: var(--text-secondary);
}

.modal-rounds {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.modal-round-item {
  border-top: 1px dashed var(--border-subtle);
  padding-top: 8px;
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.modal-round-head {
  display: flex;
  align-items: center;
  gap: 10px;
  font-size: 11.5px;
  color: var(--text-secondary);
}

.rd-tag {
  font-weight: 700;
  color: var(--text-primary);
}

.modal-transport-err {
  font-size: 12px;
  padding: 6px 9px;
  border-radius: 6px;
  background: var(--danger-soft);
  color: var(--danger);
}

.modal-assert-list {
  list-style: none;
  margin: 0;
  padding: 0;
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.modal-assert-card {
  display: flex;
  flex-direction: column;
  gap: 7px;
  padding: 9px 11px;
  border-radius: 8px;
  border: 1px solid var(--border-subtle);
  border-left: 3px solid var(--border-default);
  background: var(--bg-surface);
}

.modal-assert-card[data-pass='true'] {
  border-left-color: var(--success);
  background: color-mix(in srgb, var(--success) 4%, var(--bg-surface));
}

.modal-assert-card[data-pass='false'] {
  border-color: var(--danger-border);
  border-left-color: var(--danger);
  background: color-mix(in srgb, var(--danger) 6%, var(--bg-surface));
}

.a-card-head {
  display: flex;
  align-items: center;
  gap: 7px;
  flex-wrap: wrap;
}

.a-status-pill {
  display: inline-flex;
  align-items: center;
  padding: 1px 7px;
  border-radius: 999px;
  font-size: 10.5px;
  font-weight: 700;
  background: var(--bg-subtle);
  color: var(--text-secondary);
  flex: none;
}

.a-status-pill[data-pass='true'] {
  background: var(--success-soft);
  color: var(--success);
}

.a-status-pill[data-pass='false'] {
  background: var(--danger-soft);
  color: var(--danger);
}

.a-label {
  font-size: 12px;
  font-weight: 700;
  color: var(--text-primary);
}

.a-kind-tag {
  font-size: 10.5px;
  padding: 1px 6px;
  border-radius: 5px;
  background: var(--bg-subtle);
  color: var(--text-tertiary);
}

.a-compare-row {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.a-val-box {
  display: inline-flex;
  align-items: baseline;
  gap: 6px;
  padding: 4px 9px;
  border-radius: 7px;
  border: 1px solid var(--border-subtle);
  background: var(--bg-canvas);
  font-size: 11.5px;
  max-width: 100%;
}

.a-val-box.is-expected {
  color: var(--text-secondary);
}

.a-val-box.is-actual[data-pass='true'] {
  border-color: color-mix(in srgb, var(--success) 38%, transparent);
  background: var(--success-soft);
  color: var(--success);
}

.a-val-box.is-actual[data-pass='false'] {
  border-color: var(--danger-border);
  background: var(--danger-soft);
  color: var(--danger);
}

.a-val-badge {
  font-size: 10px;
  font-weight: 700;
  letter-spacing: 0.02em;
  opacity: 0.78;
  flex: none;
}

.a-val-text {
  font-weight: 600;
  word-break: break-word;
}

.a-arrow-sep {
  font-size: 13px;
  font-weight: 800;
  color: var(--text-tertiary);
  flex: none;
}

.a-arrow-sep[data-pass='true'] {
  color: var(--success);
}

.a-arrow-sep[data-pass='false'] {
  color: var(--danger);
}

.a-msg {
  font-size: 11.5px;
  line-height: 1.5;
  color: var(--text-secondary);
  padding-top: 2px;
  border-top: 1px dashed var(--border-subtle);
  word-break: break-word;
}

.modal-assert-card[data-pass='false'] .a-msg {
  color: var(--danger);
}

.spec-assert-chips {
  display: flex;
  flex-wrap: wrap;
  gap: 5px;
  min-width: 0;
}

.spec-assert-chip {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  padding: 2px 7px;
  border-radius: 6px;
  border: 1px solid var(--border-subtle);
  background: var(--bg-canvas);
  font-size: 11px;
  color: var(--text-primary);
}

.spec-assert-label {
  font-weight: 600;
  color: var(--text-secondary);
}

.spec-assert-ptr {
  color: var(--text-tertiary);
  font-size: 10.5px;
}

.spec-assert-arrow {
  color: var(--accent);
  font-weight: 700;
}

.spec-assert-exp {
  color: var(--text-primary);
  font-weight: 600;
}

.mono {
  font-family: var(--font-mono);
}

.case-review-banner {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
  padding: 9px 12px;
  border: 1.5px solid var(--accent);
  border-radius: var(--radius-ink-md);
  background: var(--accent-soft);
  font-size: 12px;
  color: var(--text-primary);
}

.review-step-badge {
  flex: none;
  font-size: 11px;
  font-weight: 700;
  padding: 2px 8px;
  border-radius: 999px;
  background: var(--action-fill);
  color: var(--text-on-accent);
}

.review-step-text {
  color: var(--text-secondary);
  line-height: 1.45;
}

.case-edit-btn {
  margin-right: 2px;
}

.modal-inline-action {
  display: inline-flex;
  align-items: center;
  gap: 3px;
  padding: 2px 7px;
  border-radius: 999px;
  border: 1px solid var(--border-default);
  background: var(--bg-surface);
  color: var(--text-secondary);
  font-size: 11px;
  font-weight: 600;
  cursor: pointer;
  transition: border-color 120ms ease, color 120ms ease, background 120ms ease;
}

.modal-inline-action:hover:not(:disabled) {
  border-color: var(--accent);
  color: var(--accent);
  background: var(--accent-soft);
}

.modal-inline-action.is-danger-ghost:hover:not(:disabled) {
  border-color: var(--danger);
  color: var(--danger);
  background: var(--danger-soft);
}

.modal-inline-action.is-danger {
  border-color: var(--danger);
  background: var(--danger);
  color: var(--text-inverse);
}

.modal-inline-action:disabled {
  opacity: 0.5;
  cursor: not-allowed;
}

.modal-spec-preview {
  display: flex;
  flex-direction: column;
  gap: 4px;
  padding: 7px 9px;
  border-radius: 6px;
  background: var(--bg-subtle);
  font-size: 11.5px;
}

.spec-row {
  display: flex;
  align-items: baseline;
  gap: 8px;
  min-width: 0;
}

.spec-k {
  flex: none;
  width: 52px;
  font-size: 11px;
  font-weight: 600;
  color: var(--text-tertiary);
}

.spec-v {
  min-width: 0;
  color: var(--text-primary);
  word-break: break-all;
  line-height: 1.45;
}

.case-edit-form {
  display: flex;
  flex-direction: column;
  gap: 10px;
  padding: 10px;
  border: 1px solid var(--border-default);
  border-radius: 8px;
  background: var(--bg-surface);
}

.case-edit-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 10px;
}

.case-edit-field {
  display: flex;
  flex-direction: column;
  gap: 4px;
  font-size: 11.5px;
  font-weight: 600;
  color: var(--text-secondary);
}

.case-edit-field .input,
.case-edit-field .select,
.case-edit-field .textarea {
  font-size: 12px;
  font-weight: 400;
}

.case-edit-error {
  margin: 0;
  padding: 6px 8px;
  border-radius: 6px;
  background: var(--danger-soft);
  color: var(--danger);
  font-size: 12px;
}

.case-edit-actions {
  display: flex;
  align-items: center;
  gap: 8px;
}

@media (max-width: 640px) {
  .case-edit-grid {
    grid-template-columns: 1fr;
  }
}
</style>
