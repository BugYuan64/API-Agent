<script setup lang="ts">
/**
 * API-Agent 多 URL 项目测试工作台（/workbench 与 /projects/:projectId）：
 * - 零门槛进入：没有项目时也可以直接进入工作台，默认即为空项目状态；工作台顶栏支持随时「新建项目」与统一「导入」；
 * - 默认且唯一视图为多 URL 实时测试：顶部固定单行操作栏 + 多选「目标 URL」栏（同服务多节点 + 跨服务 + 待绑定内联绑定）；
 * - 中央单一纵向滚动区按所选 URL 自上而下展示「URL → 接口 → Agent 用例与实时断言」，完成后下方衔接逐 URL 验收汇总与报告导出；
 * - 右侧常驻 Agent 对话区，点击任一节点「让 Agent 解释」精准带入该节点 URL、接口与对应轮次证据；工作台本身不设右侧历史栏，已保存项目统一归入侧栏「执行结果 → 项目列表」。
 */
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import {
  BookOpenCheck,
  FileCode2,
  FolderPlus,
  Sliders,
  Square,
  Upload,
  X,
} from 'lucide-vue-next'
import AppModal from '@/components/AppModal.vue'
import LazyStatusSvg from '@/components/LazyStatusSvg.vue'
import ResizableSplit from '@/components/ResizableSplit.vue'
import TaskChat, { type ChatQuickPrompt } from '@/components/TaskChat.vue'
import ProjectImportModal from '@/components/projects/ProjectImportModal.vue'
import EnvironmentProfileModal from '@/components/workbench/EnvironmentProfileModal.vue'
import MemoryEvidenceModal, {
  type MemoryEvidenceFilter,
} from '@/components/workbench/MemoryEvidenceModal.vue'
import MultiUrlResultsFeed from '@/components/workbench/MultiUrlResultsFeed.vue'
import ProjectSkillModal from '@/components/workbench/ProjectSkillModal.vue'
import TargetUrlBar from '@/components/workbench/TargetUrlBar.vue'
import TestResultCharts from '@/components/workbench/TestResultCharts.vue'
import { describeError, request } from '@/api/client'
import { createProject, listEnvironments } from '@/api/endpoints'
import {
  cancelAcceptanceRun,
  deleteProjectCasesBatch,
  deleteProjectCatalog,
  deleteProjectTarget,
  followAcceptanceRun,
  getAcceptanceRun,
  getProjectCatalog,
  getProjectConfig,
  getProjectSkills,
  listAcceptanceRuns,
  listProjectCases,
  listProjectCatalogs,
  listProjectOverviews,
  listProjectTargets,
  resolveProjectSoloTestAuth,
  updateProjectConfig,
  updateProjectTarget,
  updateProjectTargetSelection,
  type AcceptanceLiveFrame,
  type AcceptanceRunDetail,
  type AcceptanceRunSummary,
  type CatalogEndpoint,
  type CatalogVersionDetail,
  type CatalogVersionSummary,
  type ProjectCardOverview,
  type ProjectCase,
  type ProjectConfigResponse,
  type ProjectSkillsOverview,
  type ProjectTargetUrl,
  type UrlRunCaseSummary,
  type UrlRunSummary,
} from '@/api/workbench'
import type {
  AssistantRunBoundPayload,
  Environment,
  MemoryRefBlock,
  Project,
  WorkbenchEndpointProgressPayload,
} from '@/api/types'
import { workbenchSettings } from '@/lib/testSettings'
import type { WorkbenchNodeContext } from '@/lib/assistantContext'
import {
  buildSoloTestHandoff,
  type SoloCaseSpecSource,
  type SoloTestHandoffPayload,
} from '@/lib/soloTestHandoff'
import { useOptionalAppResourcesStore } from '@/stores/appResources'
import { useToastStore } from '@/stores/toasts'
import { useOptionalWorkbenchRunsStore } from '@/stores/workbenchRuns'

const appResources = useOptionalAppResourcesStore()

const LAST_PROJECT_STORAGE_KEY = 'api-agent.workbench.lastProjectId'

function selectionCacheKey(pid: string): string {
  return `api-agent.workbench.selection.${pid}`
}

function readCachedUncheckedSelection(pid: string): Record<string, string[]> {
  if (!pid || typeof window === 'undefined') return {}
  try {
    const raw = window.localStorage.getItem(selectionCacheKey(pid))
    const parsed: unknown = raw ? JSON.parse(raw) : null
    if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) return {}
    const out: Record<string, string[]> = {}
    for (const [key, val] of Object.entries(parsed as Record<string, unknown>)) {
      if (Array.isArray(val)) {
        out[key] = val.map(v => String(v || '').trim()).filter(Boolean)
      }
    }
    return out
  } catch {
    return {}
  }
}

function writeCachedUncheckedSelection(pid: string, map: Record<string, string[]>): void {
  if (!pid || typeof window === 'undefined') return
  try {
    window.localStorage.setItem(selectionCacheKey(pid), JSON.stringify(map))
  } catch {
    // ignore storage quota errors
  }
}

const route = useRoute()
const router = useRouter()
const toasts = useToastStore()
const workbenchRuns = useOptionalWorkbenchRunsStore()

const routeProjectId = computed(() => String(route.params.projectId || '').trim())
const loading = ref(true)
const loadError = ref('')

// All saved projects
const allProjects = ref<ProjectCardOverview[]>([])

// Active project core state (null represents empty unsaved project mode)
const project = ref<Project | null>(null)
const environments = ref<Environment[]>([])
const activeEnvId = ref('')
const catalogs = ref<CatalogVersionSummary[]>([])
const activeCatalog = ref<CatalogVersionDetail | null>(null)
const targets = ref<ProjectTargetUrl[]>([])
const selectedTargetIds = ref<string[]>([])
const uncheckedEndpointsByUrl = ref<Record<string, string[]>>({})
const skillsOverview = ref<ProjectSkillsOverview | null>(null)
const cases = ref<ProjectCase[]>([])
const projectRuns = ref<AcceptanceRunSummary[]>([])
const activeRun = ref<AcceptanceRunDetail | null>(null)
const liveUrlSummaries = ref<Record<string, UrlRunSummary>>({})
const endpointLiveProgress = ref<Record<string, WorkbenchEndpointProgressPayload>>({})
const clearedRunId = ref<string | null>(null)
const hasLiveEndpointProgress = computed(() => Object.keys(endpointLiveProgress.value).length > 0)

// Split layout: Infinity keeps central multi-URL scroll pane wide while Agent stays comfortable at ~360px
const centerSplitSize = ref(Infinity)

// Agent pinned node context & ref
const taskChatRef = ref<{ askPrompt: (q: string) => void } | null>(null)
const resultsFeedRef = ref<{ expandEndpoints: (endpointKeys: string[]) => void } | null>(null)
const pinnedContext = ref<WorkbenchNodeContext | null>(null)
const agentBusy = ref(false)

// Action states
const cancellingRun = ref(false)
const mutatingTarget = ref(false)
const creatingProject = ref(false)
const allowWrites = ref(false)

// Modals
const newProjectModalOpen = ref(false)
const newProjectName = ref('')
const newProjectDesc = ref('')
const importModalOpen = ref(false)
const skillModalOpen = ref(false)
const envModalOpen = ref(false)
const evidenceModalOpen = ref(false)
const evidenceModalLoading = ref(false)
const evidenceModalError = ref('')
const evidenceModalRun = ref<AcceptanceRunDetail | null>(null)
const evidenceModalFilter = ref<MemoryEvidenceFilter | null>(null)

let liveAbort: AbortController | null = null

const projectId = computed(() => project.value?.id || routeProjectId.value)
const activeEnvironment = computed(
  () => environments.value.find(e => e.id === activeEnvId.value) ?? environments.value[0] ?? null,
)
const endpoints = computed(() => activeCatalog.value?.endpoints ?? [])
const activeSkills = computed(() => (skillsOverview.value?.active_skills ?? []).slice(0, 1))

/** 当前验收运行冻结快照中的用例规格列表，供单独测试跳转精准回填请求参数。 */
const frozenRunCases = computed<SoloCaseSpecSource[]>(() => {
  const raw = activeRun.value?.frozen_config?.cases
  if (!Array.isArray(raw)) return []
  return raw.filter(
    (item): item is SoloCaseSpecSource =>
      Boolean(item && typeof item === 'object' && typeof (item as Record<string, unknown>).id === 'string'),
  )
})

const runInProgress = computed(
  () => activeRun.value?.status === 'queued' || activeRun.value?.status === 'running',
)
const workbenchLocked = computed(() => runInProgress.value || agentBusy.value)

const frozenTargetIds = computed<string[]>(() => {
  const ft = activeRun.value?.frozen_config?.frozen_targets
  if (Array.isArray(ft)) {
    return ft
      .map(item => (item && typeof item === 'object' ? String((item as Record<string, unknown>).id || '') : ''))
      .filter(Boolean)
  }
  return (activeRun.value?.url_summaries ?? []).map(u => u.target_url_id)
})

const selectedSet = computed(() => new Set(selectedTargetIds.value))

/** 当前已勾选且已绑定基址的目标 URL（决定中央滚动区的展示组与开始测试开关）。 */
const checkedBoundTargets = computed(() =>
  targets.value.filter(t => t.bound && Boolean(t.base_url) && selectedSet.value.has(t.id)),
)

const defaultPathTemplates = computed(() =>
  endpoints.value.filter(e => e.method !== 'WEBSOCKET').map(e => e.path),
)

const loginEndpointCandidates = computed(() => {
  const loginMatches = endpoints.value
    .filter(e => {
      const hay = `${e.path} ${e.summary}`.toLowerCase()
      return e.method === 'POST' && /(login|signin|sign-in|auth|token|登录)/.test(hay)
    })
    .map(e => e.key)
  if (loginMatches.length > 0) return loginMatches
  return endpoints.value.filter(e => e.method === 'POST').map(e => e.key)
})

/** 按上传先后顺序排列的已上传文档列表（v1 → v2 → ...）。 */
const uploadedDocsOrdered = computed(() =>
  [...catalogs.value].sort((a, b) => a.version - b.version),
)

function matchEndpointsForTarget(target: ProjectTargetUrl): string[] {
  const allEps = endpoints.value
  const exact = allEps
    .filter(ep => (ep.service_key || 'default') === target.service_key)
    .map(ep => ep.key)
  if (exact.length > 0) return exact
  if (target.service_key === 'default') return allEps.map(ep => ep.key)
  return []
}

/** 按目标 URL 派生已勾选接口表：默认全选，仅排除用户显式取消勾选的接口（切版本/合入新文档自动勾选新接口）。 */
const selectedEndpointsByUrl = computed<Record<string, string[]>>(() => {
  const out: Record<string, string[]> = {}
  for (const target of targets.value) {
    const validKeys = matchEndpointsForTarget(target)
    const unchecked = new Set(uncheckedEndpointsByUrl.value[target.id] ?? [])
    out[target.id] = validKeys.filter(k => !unchecked.has(k))
  }
  return out
})

function persistUncheckedSelection(map: Record<string, string[]>): void {
  const pid = projectId.value
  if (!pid) return
  writeCachedUncheckedSelection(pid, map)
  if (typeof updateProjectConfig === 'function') {
    void Promise.resolve(
      updateProjectConfig(pid, {
        workbench_selection: { unchecked_endpoints_by_url: map },
      }),
    ).catch(() => {})
  }
}

async function persistAllowWrites(): Promise<void> {
  const pid = projectId.value
  if (!pid || typeof updateProjectConfig !== 'function') return
  try {
    const updated = await updateProjectConfig(pid, { allow_writes: allowWrites.value })
    if (!unmounted && projectId.value === pid && updated) {
      allowWrites.value = Boolean(updated.allow_writes)
    }
  } catch (err) {
    if (!unmounted) {
      toasts.push('danger', '保存允许写入配置失败', describeError(err))
    }
  }
}

function handleToggleEndpoint(payload: { targetUrlId: string; endpointKey: string }): void {
  if (workbenchLocked.value) return
  const unchecked = new Set(uncheckedEndpointsByUrl.value[payload.targetUrlId] ?? [])
  if (unchecked.has(payload.endpointKey)) unchecked.delete(payload.endpointKey)
  else unchecked.add(payload.endpointKey)
  const nextMap = {
    ...uncheckedEndpointsByUrl.value,
    [payload.targetUrlId]: Array.from(unchecked),
  }
  uncheckedEndpointsByUrl.value = nextMap
  persistUncheckedSelection(nextMap)
}

async function handleToggleUrlEndpoints(payload: {
  targetUrlId: string
  endpointKeys: string[]
  selectAll: boolean
}): Promise<void> {
  if (workbenchLocked.value) return
  const target = targets.value.find(t => t.id === payload.targetUrlId)
  const allKeys = target ? matchEndpointsForTarget(target) : payload.endpointKeys
  const nextMap = {
    ...uncheckedEndpointsByUrl.value,
    [payload.targetUrlId]: payload.selectAll ? [] : allKeys,
  }
  uncheckedEndpointsByUrl.value = nextMap
  persistUncheckedSelection(nextMap)

  if (!payload.selectAll && allKeys.length > 0) {
    // 清理该 URL 清空接口的测试结果视图，并仅删除未在其他已勾选目标上保留勾选的数据库用例
    const pid = projectId.value
    const stillSelectedElsewhere = new Set<string>()
    for (const other of checkedBoundTargets.value) {
      if (other.id === payload.targetUrlId) continue
      const otherUnchecked = new Set(nextMap[other.id] ?? [])
      for (const ek of matchEndpointsForTarget(other)) {
        if (!otherUnchecked.has(ek)) stillSelectedElsewhere.add(ek)
      }
    }
    const keysToDelete = allKeys.filter(k => !stillSelectedElsewhere.has(k))
    if (liveUrlSummaries.value[payload.targetUrlId]) {
      const nextSummaries = { ...liveUrlSummaries.value }
      delete nextSummaries[payload.targetUrlId]
      liveUrlSummaries.value = nextSummaries
      if (Object.keys(nextSummaries).length === 0 && activeRun.value) {
        clearedRunId.value = activeRun.value.id
      }
    }
    if (activeRun.value) {
      const remainingSummaries = (activeRun.value.url_summaries ?? []).filter(
        u => u.target_url_id !== payload.targetUrlId,
      )
      const remainingEvidence = (activeRun.value.evidence ?? []).filter(
        ev => ev.target_url_id !== payload.targetUrlId,
      )
      activeRun.value = {
        ...activeRun.value,
        url_summaries: remainingSummaries,
        evidence: remainingEvidence,
      }
      if (remainingSummaries.length === 0) {
        clearedRunId.value = activeRun.value.id
      }
    }
    if (pid && keysToDelete.length > 0 && typeof deleteProjectCasesBatch === 'function') {
      try {
        await deleteProjectCasesBatch(pid, keysToDelete)
        if (!unmounted && projectId.value === pid) {
          const delSet = new Set(keysToDelete)
          cases.value = cases.value.filter(c => !delSet.has(c.endpoint_key))
        }
      } catch (err) {
        if (!unmounted) {
          toasts.push('danger', '清空接口用例失败', describeError(err))
        }
      }
    }
  }
}

const checkedEndpointsByUrlScoped = computed<Record<string, string[]>>(() => {
  const out: Record<string, string[]> = {}
  for (const target of checkedBoundTargets.value) {
    out[target.id] =
      selectedEndpointsByUrl.value[target.id] ?? matchEndpointsForTarget(target)
  }
  return out
})

const checkedEndpointKeysUnion = computed<string[]>(() => {
  const seen = new Set<string>()
  for (const keys of Object.values(checkedEndpointsByUrlScoped.value)) {
    for (const k of keys) seen.add(k)
  }
  return Array.from(seen)
})

const totalCheckedEndpointCount = computed(() =>
  Object.values(checkedEndpointsByUrlScoped.value).reduce((sum, list) => sum + list.length, 0),
)

/** Agent 快捷测试与分析按钮：合并为单个主测试按钮，点击后写入输入框供用户修改每接口用例数后再发送。 */
const xiaoyQuickPrompts = computed<ChatQuickPrompt[]>(() => {
  const urlCount = checkedBoundTargets.value.length
  const epKeys = checkedEndpointKeysUnion.value
  const epPreview = epKeys.slice(0, 3).join('、')
  const epTail = epKeys.length > 3 ? ` 等 ${epKeys.length} 个接口` : ''
  const defaultCasesPerEp = workbenchSettings.casesPerEndpoint
  const selectionDisabled =
    !project.value || urlCount === 0 || totalCheckedEndpointCount.value === 0
  const disabledHint = !project.value
    ? '请先新建项目或导入接口文档'
    : urlCount === 0
      ? '请先在顶部勾选至少一个已绑定的目标 URL'
      : '请至少勾选一个要测试的接口'

  const testPrompt =
    urlCount > 0 && epKeys.length > 0
      ? `请测试当前勾选的 ${urlCount} 个目标 URL 下的接口（${epPreview}${epTail}），复用已有用例，仅对未生成用例的接口首次生成每接口 ${defaultCasesPerEp} 条不重复测试用例并完成执行与总结。`
      : `请测试当前勾选的目标 URL 与接口，复用已有用例，仅对未生成用例的接口首次生成每接口 ${defaultCasesPerEp} 条不重复测试用例并完成执行与总结。`

  const comparePrompt =
    '请结合当前勾选的多个目标 URL 节点，执行或对比相同接口在不同节点上的状态码、耗时与断言差异，并给出异常节点定位建议。'

  const summaryPrompt =
    '请结合本次测试的结果要点、通过率、耗时统计和失败断言，为我生成一份清晰的风险总结与修复优先级建议。'

  return [
    {
      id: 'start-collaborative-test',
      label: '测试选中接口',
      prompt: testPrompt,
      primary: true,
      autoSend: false,
      disabled: selectionDisabled || workbenchLocked.value,
      title: selectionDisabled
        ? disabledHint
        : `点击填入测试指令（默认复用已有用例，仅对未生成用例接口首次按每接口 ${defaultCasesPerEp} 条生成；如需重生成可改为「重新生成接口测试用例」）`,
    },
    {
      id: 'compare-nodes',
      label: '对比多节点差异',
      prompt: comparePrompt,
      autoSend: false,
      disabled: workbenchLocked.value,
    },
    {
      id: 'summarize-results',
      label: '总结当前结果',
      prompt: summaryPrompt,
      autoSend: false,
      disabled: workbenchLocked.value,
    },
  ]
})

/** 严格基于当前仍在展示的实时/有效汇总生成图表数据：清空后绝不回退到已清除的旧运行快照。 */
const liveSummariesList = computed<UrlRunSummary[]>(() =>
  Object.values(liveUrlSummaries.value).filter(
    u =>
      (u.total_cases ?? 0) > 0 ||
      ((u.endpoints?.length ?? 0) > 0 && u.endpoints.some(ep => (ep.cases?.length ?? 0) > 0)),
  ),
)

const chartRun = computed<AcceptanceRunDetail | null>(() => {
  if (!activeRun.value || liveSummariesList.value.length === 0) return null
  const allowedTargets = new Set(liveSummariesList.value.map(u => u.target_url_id))
  const allowedPairs = new Set<string>()
  for (const u of liveSummariesList.value) {
    for (const ep of u.endpoints ?? []) {
      allowedPairs.add(`${u.target_url_id}::${ep.endpoint_key}`)
    }
  }
  const filteredEvidence = (activeRun.value.evidence ?? []).filter(ev => {
    const tid = ev.target_url_id
    if (!tid) return allowedTargets.size > 0
    if (!allowedTargets.has(tid)) return false
    if (ev.target_key && allowedPairs.size > 0) {
      return allowedPairs.has(`${tid}::${ev.target_key}`)
    }
    return true
  })
  return {
    ...activeRun.value,
    url_summaries: liveSummariesList.value,
    evidence: filteredEvidence,
  }
})

/** 传给 Agent 的当前测试上下文：包含勾选 URL、勾选接口、已上传文档与结果要点；若锁定节点证据则合并之。 */
const xiaoyContext = computed<WorkbenchNodeContext | null>(() => {
  const sharedMeta = {
    environment_id: activeEnvironment.value?.id ?? activeRun.value?.environment_id ?? null,
    environment_name: activeEnvironment.value?.name ?? activeRun.value?.environment_name ?? '',
    catalog_version: activeCatalog.value?.version ?? activeRun.value?.catalog_version ?? null,
    selected_target_url_ids: checkedBoundTargets.value.map(t => t.id),
    selected_endpoint_keys: checkedEndpointKeysUnion.value,
    selected_endpoints_by_url: checkedEndpointsByUrlScoped.value,
    allow_writes: allowWrites.value,
    cases_per_endpoint: workbenchSettings.casesPerEndpoint,
    uploaded_documents: uploadedDocsOrdered.value.map(doc => ({
      version: doc.version,
      source_label: doc.source_label,
      title: doc.title,
      endpoint_count: doc.endpoint_count,
      source_type: doc.source_type,
    })),
    result_highlights:
      (activeRun.value?.summary_metrics?.result_highlights as Record<string, unknown> | undefined) ??
      null,
  }
  if (pinnedContext.value) {
    return {
      ...pinnedContext.value,
      ...sharedMeta,
    }
  }
  if (!project.value) return null
  const firstChecked = checkedBoundTargets.value[0]
  const firstSummary = firstChecked ? liveUrlSummaries.value[firstChecked.id] : undefined
  return {
    page: 'workbench',
    has_result: Boolean(activeRun.value),
    project_id: projectId.value,
    project_name: project.value.name || '未命名项目',
    run_id: activeRun.value?.id ?? null,
    service_key: firstChecked?.service_key ?? 'default',
    service_name: firstChecked?.service_name ?? project.value.name,
    target_url_id: firstChecked?.id ?? '',
    target_label: firstChecked?.label ?? '未勾选节点',
    target_url: firstChecked?.base_url ?? '',
    endpoint: '',
    endpoint_key: firstSummary?.endpoints?.[0]?.endpoint_key ?? '',
    verdict: activeRun.value?.verdict ?? 'pending',
    applied_skills: (activeRun.value?.applied_skills ?? activeSkills.value).map(s => ({
      id: s.id,
      scope: s.scope,
      name: s.name,
    })),
    ...sharedMeta,
  }
})

function stopLiveStream(): void {
  liveAbort?.abort()
  liveAbort = null
}

function resetToEmptyProjectState(): void {
  project.value = null
  environments.value = []
  activeEnvId.value = ''
  catalogs.value = []
  activeCatalog.value = null
  targets.value = []
  selectedTargetIds.value = []
  uncheckedEndpointsByUrl.value = {}
  skillsOverview.value = null
  cases.value = []
  projectRuns.value = []
  activeRun.value = null
  liveUrlSummaries.value = {}
  endpointLiveProgress.value = {}
  pinnedContext.value = null
  allowWrites.value = false
}

/** 从 liveUrlSummaries 中移除指定接口（并自动裁剪空目标组、重算计数），确保发起新测试时旧结果与底部图表同步清空。 */
function removeEndpointFromLiveSummaries(ek: string, scopedTargetUrlId?: string): void {
  const nextSummaries: Record<string, UrlRunSummary> = {}
  let changed = false
  for (const [tid, urlSum] of Object.entries(liveUrlSummaries.value)) {
    if (scopedTargetUrlId && tid !== scopedTargetUrlId) {
      nextSummaries[tid] = urlSum
      continue
    }
    if (urlSum.endpoints?.some(e => e.endpoint_key === ek)) {
      changed = true
      const kept = urlSum.endpoints.filter(e => e.endpoint_key !== ek)
      if (kept.length > 0) {
        nextSummaries[tid] = {
          ...urlSum,
          endpoints: kept,
          passed: kept.reduce((s, e) => s + e.passed, 0),
          failed: kept.reduce((s, e) => s + e.failed, 0),
          skipped: kept.reduce((s, e) => s + e.skipped, 0),
          insufficient_evidence: kept.reduce((s, e) => s + e.insufficient_evidence, 0),
          total_cases: kept.reduce((s, e) => s + e.cases.length, 0),
          endpoint_count: kept.length,
        }
      }
    } else {
      nextSummaries[tid] = urlSum
    }
  }
  if (changed) {
    liveUrlSummaries.value = nextSummaries
  }
}

/** 处理单个接口的实时生成/测试进度帧：生成或新一轮测试开始时自动清除旧用例结果与底部统计图表。 */
function handleEndpointProgress(progress: WorkbenchEndpointProgressPayload): void {
  const ek = String(progress.endpoint_key || '').trim()
  if (!ek) return
  const nextProgress = { ...endpointLiveProgress.value }
  if (progress.phase === 'generating') {
    for (const k of Object.keys(nextProgress)) {
      if (k.endsWith(`::${ek}`)) delete nextProgress[k]
    }
    nextProgress[ek] = progress
    // 清除该接口在 liveUrlSummaries 中的旧测试结果；重新排队/生成时同步清理旧保存样例，避免新旧混显
    removeEndpointFromLiveSummaries(ek)
    if (progress.status === 'queued' || progress.status === 'generating') {
      cases.value = cases.value.filter(c => c.endpoint_key !== ek)
    }
  } else {
    delete nextProgress[ek]
    const key = progress.target_url_id ? `${progress.target_url_id}::${ek}` : ek
    if (progress.status === 'testing' && (progress.done_cases ?? 0) === 0) {
      removeEndpointFromLiveSummaries(ek, progress.target_url_id || undefined)
    }
    if (progress.status === 'done') {
      delete nextProgress[key]
    } else {
      nextProgress[key] = progress
    }
  }
  endpointLiveProgress.value = nextProgress
}

/** 处理子 Agent 助手流直接推送的单条用例执行结果帧，实现与逐接口进度同步的零延迟流式展示。 */
function handleWorkbenchCaseResult(frame: Record<string, unknown>): void {
  applyLiveCaseResult(frame as unknown as AcceptanceLiveFrame)
}

/** 处理测试账号弹窗增删改查后同步当前项目配置状态。 */
function handleTestAccountsUpdated(cfg: ProjectConfigResponse): void {
  allowWrites.value = Boolean(cfg.allow_writes)
}

function hydrateSummariesFromRun(run: AcceptanceRunDetail | null): void {
  const isRunning = run?.status === 'queued' || run?.status === 'running'
  const next: Record<string, UrlRunSummary> = {}
  for (const item of run?.url_summaries ?? []) {
    const existing = liveUrlSummaries.value[item.target_url_id]
    if (
      isRunning &&
      existing &&
      (existing.endpoints?.length ?? 0) > (item.endpoints?.length ?? 0)
    ) {
      next[item.target_url_id] = existing
    } else {
      next[item.target_url_id] = item
    }
  }
  liveUrlSummaries.value = next
}

/** 原地合入单条 case_result 实时帧，避免替换列表造成滚动跳动。 */
function applyLiveCaseResult(frame: AcceptanceLiveFrame): void {
  const tid = frame.target_url_id
  const ek = frame.endpoint_key
  if (!tid || !ek) return

  const existingUrl = liveUrlSummaries.value[tid]
  const targetMeta = targets.value.find(t => t.id === tid)
  const urlObj: UrlRunSummary = existingUrl ?? {
    target_url_id: tid,
    service_key: frame.service_key || targetMeta?.service_key || 'default',
    service_name: frame.service_name || targetMeta?.service_name || '服务',
    label: frame.target_label || targetMeta?.label || '节点',
    base_url: frame.target_url || targetMeta?.base_url || '',
    status: 'running',
    verdict: 'pending',
    passed: 0,
    failed: 0,
    skipped: 0,
    insufficient_evidence: 0,
    total_cases: 0,
    endpoint_count: 0,
    endpoints: [],
  }
  if (!existingUrl) {
    liveUrlSummaries.value[tid] = urlObj
  }

  let epObj = urlObj.endpoints.find(e => e.endpoint_key === ek)
  if (!epObj) {
    const catEp = endpoints.value.find(e => e.key === ek)
    epObj = {
      endpoint_key: ek,
      method: catEp?.method || 'GET',
      path: catEp?.path || ek,
      summary: catEp?.summary || '',
      status: 'running',
      http_status: null,
      passed: 0,
      failed: 0,
      skipped: 0,
      insufficient_evidence: 0,
      cases: [],
    }
    urlObj.endpoints.push(epObj)
  }

  const caseId = frame.case_id || ek
  let caseObj = epObj.cases.find(c => c.case_id === caseId)
  if (!caseObj) {
    caseObj = {
      case_id: caseId,
      case_name: frame.case_name || '接口用例',
      category: frame.category || 'functional',
      status: 'running',
      http_status: null,
      latency_ms: null,
      error_kind: null,
      rounds: [],
    }
    epObj.cases.push(caseObj)
  }

  const roundStatus: 'passed' | 'failed' | 'skipped' | 'insufficient_evidence' =
    frame.status === 'passed' ||
    frame.status === 'failed' ||
    frame.status === 'skipped' ||
    frame.status === 'insufficient_evidence'
      ? frame.status
      : frame.passed === true
        ? 'passed'
        : frame.passed === false
          ? 'failed'
          : frame.error_kind === 'write_not_allowed'
            ? 'skipped'
            : 'insufficient_evidence'

  const roundIndex = typeof frame.round_index === 'number' ? frame.round_index : 0
  const roundEntry = {
    round_index: roundIndex,
    status: roundStatus,
    http_status: frame.http_status ?? null,
    latency_ms: frame.latency_ms ?? null,
    error_kind: frame.error_kind ?? null,
    assertions: frame.assertions ?? [],
  }
  const existingRoundIdx = caseObj.rounds.findIndex(r => r.round_index === roundIndex)
  if (existingRoundIdx >= 0) {
    caseObj.rounds[existingRoundIdx] = roundEntry
  } else {
    caseObj.rounds.push(roundEntry)
  }

  caseObj.status = roundStatus
  caseObj.http_status = frame.http_status ?? caseObj.http_status
  caseObj.latency_ms = frame.latency_ms ?? caseObj.latency_ms
  caseObj.error_kind = frame.error_kind ?? caseObj.error_kind

  epObj.http_status = caseObj.http_status ?? epObj.http_status
  epObj.passed = epObj.cases.filter(c => c.status === 'passed').length
  epObj.failed = epObj.cases.filter(c => c.status === 'failed').length
  epObj.skipped = epObj.cases.filter(c => c.status === 'skipped').length
  epObj.insufficient_evidence = epObj.cases.filter(c => c.status === 'insufficient_evidence').length
  epObj.status =
    epObj.failed > 0
      ? 'failed'
      : epObj.insufficient_evidence > 0
        ? 'insufficient_evidence'
        : epObj.passed > 0
          ? 'passed'
          : epObj.skipped > 0
            ? 'skipped'
            : 'running'

  urlObj.passed = urlObj.endpoints.reduce((s, e) => s + e.passed, 0)
  urlObj.failed = urlObj.endpoints.reduce((s, e) => s + e.failed, 0)
  urlObj.skipped = urlObj.endpoints.reduce((s, e) => s + e.skipped, 0)
  urlObj.insufficient_evidence = urlObj.endpoints.reduce((s, e) => s + e.insufficient_evidence, 0)
  urlObj.total_cases = urlObj.endpoints.reduce((s, e) => s + e.cases.length, 0)
  urlObj.verdict =
    urlObj.failed > 0
      ? 'failed'
      : urlObj.insufficient_evidence > 0
        ? 'insufficient_evidence'
        : urlObj.passed > 0
          ? 'passed'
          : 'pending'
}

async function attachLiveStream(runId: string): Promise<void> {
  stopLiveStream()
  const controller = new AbortController()
  const pid = projectId.value
  liveAbort = controller
  try {
    await followAcceptanceRun(runId, controller.signal, frame => {
      if (controller.signal.aborted || unmounted || projectId.value !== pid) return
      if (frame.type === 'endpoint_progress' && frame.endpoint_key) {
        const rawStatus = frame.status
        const safeStatus: WorkbenchEndpointProgressPayload['status'] =
          rawStatus === 'queued' ||
          rawStatus === 'generating' ||
          rawStatus === 'ready' ||
          rawStatus === 'testing' ||
          rawStatus === 'done'
            ? rawStatus
            : 'testing'
        handleEndpointProgress({
          phase: frame.phase || 'testing',
          status: safeStatus,
          ...(frame.target_url_id ? { target_url_id: frame.target_url_id } : {}),
          endpoint_key: frame.endpoint_key,
          done_cases: frame.done_cases,
          total_cases: frame.total_cases,
          passed_cases: frame.passed_cases,
        })
      } else if (frame.type === 'case_result') {
        applyLiveCaseResult(frame)
      } else if (frame.url_summaries && frame.url_summaries.length > 0) {
        const next: Record<string, UrlRunSummary> = { ...liveUrlSummaries.value }
        for (const item of frame.url_summaries) {
          next[item.target_url_id] = item
        }
        liveUrlSummaries.value = next
      }
      if (frame.type === 'event' && frame.event && activeRun.value?.id === runId) {
        const exists = activeRun.value.events.some(ev => ev.seq === frame.event!.seq)
        if (!exists) {
          activeRun.value = {
            ...activeRun.value,
            events: [...activeRun.value.events, frame.event],
          }
        }
      } else if (frame.type === 'round' || frame.type === 'done') {
        void refreshRunDetail(runId).catch(() => {})
      }
    })
    if (controller.signal.aborted || unmounted || projectId.value !== pid) return
    await refreshRunDetail(runId)
  } catch {
    // 路由切换中断流观察绝不停止后台执行
  } finally {
    if (liveAbort === controller) liveAbort = null
  }
}

let loadSeq = 0
let catalogSeq = 0
let selectionSeq = 0
let unmounted = false

/** 拉取验收运行最新快照并同步各节点摘要；若已卸载或切换项目则忽略迟到响应。 */
async function refreshRunDetail(runId: string): Promise<void> {
  const expectedProjectId = projectId.value
  try {
    const detail = await getAcceptanceRun(runId)
    if (unmounted || (expectedProjectId && detail.project_id !== expectedProjectId)) return
    clearedRunId.value = null
    activeRun.value = detail
    hydrateSummariesFromRun(detail)
    const isRunning = detail.status === 'queued' || detail.status === 'running'
    if (isRunning) {
      workbenchRuns?.setActiveRun('workbench', detail.id)
      workbenchRuns?.setActiveHistory('workbench', detail.id)
      if (!liveAbort) void attachLiveStream(runId)
    } else {
      if (workbenchRuns?.activeRunId.workbench === detail.id) {
        workbenchRuns.setActiveRun('workbench', null)
      }
      endpointLiveProgress.value = {}
      if (projectId.value && projectId.value === detail.project_id) {
        const [nextCases, nextRuns] = await Promise.all([
          listProjectCases(projectId.value).catch(() => cases.value),
          listAcceptanceRuns(projectId.value).catch(() => projectRuns.value),
        ])
        if (unmounted || projectId.value !== detail.project_id) return
        cases.value = nextCases
        projectRuns.value = Array.isArray(nextRuns) ? nextRuns : projectRuns.value
      }
    }
  } catch {
    // 后台刷新或切页期间的瞬时错误不抛出未处理 Promise 拒绝
  }
}

const pendingDeleteDoc = ref<{ doc: CatalogVersionSummary; seq: number } | null>(null)
const deletingCatalogVersion = ref<number | null>(null)

function requestDeleteCatalog(doc: CatalogVersionSummary, seq: number): void {
  if (workbenchLocked.value || deletingCatalogVersion.value !== null) return
  pendingDeleteDoc.value = { doc, seq }
}

async function confirmDeleteCatalog(): Promise<void> {
  const pid = projectId.value
  const pending = pendingDeleteDoc.value
  if (!pid || !pending) return
  const { doc } = pending
  deletingCatalogVersion.value = doc.version
  try {
    await deleteProjectCatalog(pid, doc.version)
    appResources?.invalidateProjectOverviews()
    pendingDeleteDoc.value = null
    const [catList, targetList, caseList] = await Promise.all([
      listProjectCatalogs(pid),
      listProjectTargets(pid).catch(() => [] as ProjectTargetUrl[]),
      listProjectCases(pid).catch(() => [] as ProjectCase[]),
    ])
    if (unmounted || projectId.value !== pid) return
    catalogs.value = catList
    targets.value = Array.isArray(targetList) ? targetList : []
    cases.value = Array.isArray(caseList) ? caseList : []
    selectedTargetIds.value = targets.value
      .filter(t => t.bound && t.selected)
      .map(t => t.id)
    uncheckedEndpointsByUrl.value = {}
    if (catList.length > 0) {
      const currentStillExists =
        activeCatalog.value && catList.some(c => c.version === activeCatalog.value?.version)
      await loadCatalogVersion(
        currentStillExists ? activeCatalog.value!.version : catList[0].version,
      )
    } else {
      activeCatalog.value = null
    }
    toasts.push('info', '已删除接口文档', doc.source_label || doc.title)
  } catch (err) {
    toasts.push('danger', '删除接口文档失败', describeError(err))
  } finally {
    deletingCatalogVersion.value = null
  }
}

/** 加载指定版本的项目接口目录；采用序号防乱序覆盖。 */
async function loadCatalogVersion(version?: number | null): Promise<void> {
  const pid = projectId.value
  if (!pid) return
  const seq = ++catalogSeq
  try {
    const catalog = await getProjectCatalog(pid, version)
    if (unmounted || seq !== catalogSeq || projectId.value !== pid) return
    activeCatalog.value = catalog
  } catch {
    if (!unmounted && seq === catalogSeq && projectId.value === pid) {
      activeCatalog.value = null
    }
  }
}

/** 初始化项目列表并根据当前路由定位目标工作台项目；通过单调序号防止快速切换项目乱序覆盖。 */
async function bootstrapProjectsAndRoute(): Promise<void> {
  const seq = ++loadSeq
  loading.value = true
  loadError.value = ''
  stopLiveStream()

  try {
    if (appResources) {
      allProjects.value = await appResources.loadProjectOverviews({ limit: 80 })
    } else {
      const overviewPage = await listProjectOverviews(80, 0)
      allProjects.value = overviewPage?.items ?? []
    }
    if (unmounted || seq !== loadSeq) return
  } catch {
    if (unmounted || seq !== loadSeq) return
    allProjects.value = []
  }

  const targetPid = routeProjectId.value
  if (!targetPid) {
    // 无项目时直接以「空项目」状态进入工作台，不再拦截门禁
    if (allProjects.value.length === 0) {
      resetToEmptyProjectState()
      loading.value = false
      return
    }
    let remembered = ''
    try {
      remembered = window.localStorage.getItem(LAST_PROJECT_STORAGE_KEY) || ''
    } catch {
      remembered = ''
    }
    const chosen =
      allProjects.value.find(p => p.id === remembered)?.id || allProjects.value[0].id
    await router.replace(`/projects/${encodeURIComponent(chosen)}`)
    return
  }

  try {
    window.localStorage.setItem(LAST_PROJECT_STORAGE_KEY, targetPid)
  } catch {
    // ignore storage errors
  }
  await loadWorkbenchForProject(targetPid, seq)
}

/** 并行加载指定项目的环境、目录、用例、历史运行、目标 URL 与 Skill 状态，丢弃过期请求响应。 */
async function loadWorkbenchForProject(pid: string, seq = ++loadSeq): Promise<void> {
  loading.value = true
  loadError.value = ''
  pinnedContext.value = null
  endpointLiveProgress.value = {}
  stopLiveStream()

  try {
    const [projRes, envPage, catList, caseList, runList, targetList, skillOv, projCfg] = await Promise.all([
      request<Project>(`/api/projects/${encodeURIComponent(pid)}`),
      listEnvironments(pid, 50, 0),
      listProjectCatalogs(pid),
      listProjectCases(pid),
      listAcceptanceRuns(pid).catch(() => [] as AcceptanceRunSummary[]),
      listProjectTargets(pid).catch(() => [] as ProjectTargetUrl[]),
      getProjectSkills(pid).catch(() => null),
      typeof getProjectConfig === 'function'
        ? Promise.resolve(getProjectConfig(pid)).catch(() => null)
        : Promise.resolve(null),
    ])
    if (unmounted || seq !== loadSeq) return

    project.value = projRes
    environments.value = envPage.items
    activeEnvId.value = environments.value[0]?.id ?? ''
    catalogs.value = catList
    cases.value = caseList
    projectRuns.value = Array.isArray(runList) ? runList : []
    targets.value = Array.isArray(targetList) ? targetList : []
    selectedTargetIds.value = targets.value
      .filter(t => t.bound && t.selected)
      .map(t => t.id)
    allowWrites.value = Boolean(projCfg?.allow_writes ?? false)
    const rawSel = projCfg?.workbench_selection?.unchecked_endpoints_by_url
    const serverUnchecked =
      rawSel && typeof rawSel === 'object' && !Array.isArray(rawSel)
        ? (rawSel as Record<string, string[]>)
        : null
    const cachedUnchecked = readCachedUncheckedSelection(pid)
    uncheckedEndpointsByUrl.value = serverUnchecked ?? cachedUnchecked
    writeCachedUncheckedSelection(pid, uncheckedEndpointsByUrl.value)
    skillsOverview.value = skillOv

    if (catList.length > 0) {
      await loadCatalogVersion(catList[0].version)
      if (unmounted || seq !== loadSeq) return
    } else {
      activeCatalog.value = null
    }

    const queryRunId = typeof route.query?.run === 'string' ? route.query.run : ''
    const runningRun = projectRuns.value.find(
      r => r.status === 'running' || r.status === 'queued',
    )
    const initialRun =
      (queryRunId && projectRuns.value.find(r => r.id === queryRunId)) ||
      runningRun ||
      projectRuns.value[0] ||
      null

    if (initialRun) {
      await refreshRunDetail(initialRun.id)
    } else {
      activeRun.value = null
      liveUrlSummaries.value = {}
    }
  } catch (err) {
    if (unmounted || seq !== loadSeq) return
    if (allProjects.value.length === 0) {
      resetToEmptyProjectState()
    } else {
      loadError.value = describeError(err)
    }
  } finally {
    if (!unmounted && seq === loadSeq) loading.value = false
  }
}

/* ---------- Create & Switch Project ---------- */

function openNewProjectModal(): void {
  newProjectName.value = ''
  newProjectDesc.value = ''
  newProjectModalOpen.value = true
}

async function handleCreateProject(): Promise<void> {
  const name = newProjectName.value.trim()
  if (!name) {
    toasts.push('warning', '请填写项目名称')
    return
  }
  creatingProject.value = true
  try {
    const created = await createProject({
      name,
      description: newProjectDesc.value.trim(),
    })
    appResources?.invalidateProjectOverviews()
    newProjectModalOpen.value = false
    toasts.push('success', '已新建项目', created.name)
    await router.push(`/projects/${encodeURIComponent(created.id)}`)
  } catch (err) {
    toasts.push('danger', '新建项目失败', describeError(err))
  } finally {
    creatingProject.value = false
  }
}

function handleSwitchProject(nextPid: string): void {
  if (!nextPid) {
    resetToEmptyProjectState()
    if (route.path !== '/workbench') {
      void router.push('/workbench')
    }
    return
  }
  if (nextPid === projectId.value) return
  void router.push(`/projects/${encodeURIComponent(nextPid)}`)
}

/* ---------- Target URL Multi-Select Actions ---------- */

/** 持久化目标 URL 勾选集合；使用递增序号屏蔽快速连点时的乱序回写。 */
async function persistTargetSelection(nextIds: string[]): Promise<void> {
  selectedTargetIds.value = nextIds
  const pid = projectId.value
  if (!pid) return
  const seq = ++selectionSeq
  try {
    const updated = await updateProjectTargetSelection(pid, nextIds)
    if (unmounted || seq !== selectionSeq || projectId.value !== pid) return
    if (Array.isArray(updated) && updated.length > 0) {
      targets.value = updated
      selectedTargetIds.value = updated.filter(t => t.bound && t.selected).map(t => t.id)
    }
  } catch (err) {
    if (!unmounted && seq === selectionSeq) {
      toasts.push('danger', '保存目标 URL 勾选状态失败', describeError(err))
    }
  }
}

function handleToggleTarget(targetId: string): void {
  if (workbenchLocked.value) return
  const target = targets.value.find(t => t.id === targetId)
  if (!target || !target.bound) return
  const next = new Set(selectedTargetIds.value)
  if (next.has(targetId)) next.delete(targetId)
  else next.add(targetId)
  void persistTargetSelection(Array.from(next))
}

function handleSelectAllBound(): void {
  if (workbenchLocked.value) return
  const allBound = targets.value.filter(t => t.bound && Boolean(t.base_url)).map(t => t.id)
  void persistTargetSelection(allBound)
}

async function handleClearAllSelected(): Promise<void> {
  if (workbenchLocked.value) return
  const pid = projectId.value
  const previouslySelected = targets.value.filter(t => selectedSet.value.has(t.id))
  const clearedEndpointKeys = Array.from(
    new Set(previouslySelected.flatMap(t => matchEndpointsForTarget(t))),
  )
  await persistTargetSelection([])
  clearedRunId.value = activeRun.value?.id ?? clearedRunId.value
  liveUrlSummaries.value = {}
  activeRun.value = null
  endpointLiveProgress.value = {}
  if (pid && clearedEndpointKeys.length > 0 && typeof deleteProjectCasesBatch === 'function') {
    try {
      await deleteProjectCasesBatch(pid, clearedEndpointKeys)
      if (!unmounted && projectId.value === pid) {
        const keySet = new Set(clearedEndpointKeys)
        cases.value = cases.value.filter(c => !keySet.has(c.endpoint_key))
      }
    } catch (err) {
      if (!unmounted) {
        toasts.push('danger', '清理已生成测试用例失败', describeError(err))
      }
    }
  }
}

async function handleBindTarget(payload: {
  targetId: string
  baseUrl: string
  label?: string
}): Promise<void> {
  if (!projectId.value || workbenchLocked.value) return
  mutatingTarget.value = true
  try {
    const updated = await updateProjectTarget(projectId.value, payload.targetId, {
      base_url: payload.baseUrl,
      label: payload.label,
    })
    targets.value = targets.value.map(t => (t.id === updated.id ? updated : t))
    toasts.push('success', '目标 URL 绑定成功', `${updated.service_name} · ${updated.base_url}`)
  } catch (err) {
    toasts.push('danger', '绑定目标 URL 失败', describeError(err))
  } finally {
    mutatingTarget.value = false
  }
}

async function handleRemoveTarget(targetId: string): Promise<void> {
  if (!projectId.value || workbenchLocked.value) return
  mutatingTarget.value = true
  try {
    await deleteProjectTarget(projectId.value, targetId)
    targets.value = targets.value.filter(t => t.id !== targetId)
    selectedTargetIds.value = selectedTargetIds.value.filter(id => id !== targetId)
    toasts.push('info', '已移除目标 URL')
  } catch (err) {
    toasts.push('danger', '移除目标 URL 失败', describeError(err))
  } finally {
    mutatingTarget.value = false
  }
}

/* ---------- Cancel In-Flight Run ---------- */

async function handleCancelRun(): Promise<void> {
  if (!activeRun.value) return
  cancellingRun.value = true
  try {
    activeRun.value = await cancelAcceptanceRun(activeRun.value.id)
    hydrateSummariesFromRun(activeRun.value)
    toasts.push('info', '已停止运行中的测试任务')
  } catch (err) {
    toasts.push('danger', '停止任务失败', describeError(err))
  } finally {
    cancellingRun.value = false
  }
}

/* ---------- Agent Explain & Evidence Lookup Hooks ---------- */

async function openEvidenceByFilter(filter: MemoryEvidenceFilter): Promise<void> {
  evidenceModalFilter.value = filter
  evidenceModalError.value = ''
  evidenceModalOpen.value = true
  if (activeRun.value?.id === filter.runId) {
    evidenceModalRun.value = activeRun.value
    evidenceModalLoading.value = false
    return
  }
  evidenceModalRun.value = null
  evidenceModalLoading.value = true
  try {
    const detail = await getAcceptanceRun(filter.runId)
    if (unmounted) return
    evidenceModalRun.value = detail
  } catch (err) {
    if (!unmounted) {
      evidenceModalError.value = describeError(err)
    }
  } finally {
    if (!unmounted) evidenceModalLoading.value = false
  }
}

function handleSelectMemoryRef(block: MemoryRefBlock): void {
  void openEvidenceByFilter({
    runId: block.run_id,
    evidenceId: block.evidence_id ?? null,
    targetUrlId: block.target_url_id ?? null,
    endpointKey: block.endpoint_key ?? null,
    caseId: block.case_id ?? null,
    roundIndex: block.round_index ?? null,
    label: block.label,
    scopeNote: block.scope_note || undefined,
  })
}

async function handleLoadSourceRunInWorkbench(runId: string): Promise<void> {
  evidenceModalOpen.value = false
  await refreshRunDetail(runId)
  toasts.push('info', '已切换至原验收运行', runId.slice(0, 8))
}

async function handleExplainInXiaoy(payload: {
  context: WorkbenchNodeContext
  prompt: string
}): Promise<void> {
  pinnedContext.value = payload.context
  await nextTick()
  taskChatRef.value?.askPrompt(payload.prompt)
}

let soloTestSeq = 0

/** 确认「单独测试」后补齐用例最新请求规格、按需注入当前项目运行态鉴权头/登录体并跳转到目标测试页。 */
async function handleSoloTest(payload: {
  target: ProjectTargetUrl
  endpoint: CatalogEndpoint
  caseObj: UrlRunCaseSummary
  handoff: SoloTestHandoffPayload
  hasCaseSpec: boolean
}): Promise<void> {
  const pid = projectId.value
  const seq = ++soloTestSeq
  let finalHandoff = payload.handoff
  if (!payload.hasCaseSpec && pid) {
    try {
      const latestCases = await listProjectCases(pid)
      if (unmounted || projectId.value !== pid || seq !== soloTestSeq) return
      cases.value = latestCases
      const matched = latestCases.find(c => c.id === payload.caseObj.case_id)
      if (matched) {
        finalHandoff = buildSoloTestHandoff({
          target: payload.target,
          endpoint: payload.endpoint,
          caseSummary: payload.caseObj,
          projectCase: matched,
        })
      }
    } catch {
      if (unmounted || projectId.value !== pid || seq !== soloTestSeq) return
      // 无法补拉用例规格时保留已构造的接口契约预填数据继续跳转。
    }
  }
  if (
    pid &&
    typeof resolveProjectSoloTestAuth === 'function' &&
    (finalHandoff.scope === 'console' || finalHandoff.scope === 'websocket')
  ) {
    try {
      const authRes = await resolveProjectSoloTestAuth(pid, {
        service_key: payload.target.service_key || 'default',
        base_url: payload.target.base_url || '',
        endpoint_key: payload.endpoint.key,
        category: payload.caseObj.category || 'functional',
      })
      if (unmounted || projectId.value !== pid || seq !== soloTestSeq) return
      if (authRes?.injected) {
        const mergedHeaders: Record<string, string> = { ...finalHandoff.headers }
        const existingLower = new Set(Object.keys(mergedHeaders).map(k => k.toLowerCase()))
        for (const [hk, hv] of Object.entries(authRes.headers || {})) {
          if (!existingLower.has(hk.toLowerCase())) {
            mergedHeaders[hk] = hv
          }
        }
        if (finalHandoff.scope === 'console') {
          finalHandoff = {
            ...finalHandoff,
            headers: mergedHeaders,
            ...(authRes.body_override
              ? {
                  bodyMode: 'json',
                  body: JSON.stringify(authRes.body_override, null, 2),
                }
              : {}),
          }
        } else {
          finalHandoff = {
            ...finalHandoff,
            headers: mergedHeaders,
          }
        }
        if (authRes.note) {
          toasts.push('info', '已自动携带测试登录态', authRes.note)
        }
      }
    } catch {
      if (unmounted || projectId.value !== pid || seq !== soloTestSeq) return
      // 解析运行态鉴权失败时不阻断正常单独测试跳转
    }
  }
  if (unmounted || projectId.value !== pid || seq !== soloTestSeq) return
  workbenchRuns?.setSoloPrefill(finalHandoff)
  await router.push({ path: finalHandoff.routePath })
}

/** 当 Agent 启动多 URL 执行引擎时，立即清空旧轮次残留统计并绑定到新实时结果流。 */
async function handleXiaoyRunBound(payload: AssistantRunBoundPayload): Promise<void> {
  if (!payload.history_id) return
  if (activeRun.value?.id && activeRun.value.id !== payload.history_id) {
    liveUrlSummaries.value = {}
  }
  clearedRunId.value = null
  try {
    await refreshRunDetail(payload.history_id)
    if (projectId.value) {
      projectRuns.value = await listAcceptanceRuns(projectId.value).catch(() => projectRuns.value)
    }
  } catch {
    // 非验收运行 ID 时静默忽略
  }
}

/** 响应 Agent 工具触发的工作台实时联动（项目配置更新 / 新用例同步），不弹步骤完成框。 */
async function handleXiaoyFormPatch(patch: Record<string, unknown>): Promise<void> {
  const pid = projectId.value
  if (!pid) return
  if (patch.action === 'selection_updated') {
    if (!patch.project_id || String(patch.project_id) === pid) {
      const nextTargetIds = Array.isArray(patch.selected_target_url_ids)
        ? patch.selected_target_url_ids.map(x => String(x || '').trim()).filter(Boolean)
        : null
      if (nextTargetIds !== null) {
        const nextSet = new Set(nextTargetIds)
        selectedTargetIds.value = nextTargetIds
        targets.value = targets.value.map(t => ({
          ...t,
          selected: t.bound ? nextSet.has(t.id) : t.selected,
        }))
      }
      const rawUnchecked = patch.unchecked_endpoints_by_url
      if (rawUnchecked && typeof rawUnchecked === 'object' && !Array.isArray(rawUnchecked)) {
        const normalized: Record<string, string[]> = {}
        for (const [tid, list] of Object.entries(rawUnchecked as Record<string, unknown>)) {
          if (Array.isArray(list)) {
            normalized[tid] = list.map(item => String(item || '').trim()).filter(Boolean)
          }
        }
        uncheckedEndpointsByUrl.value = normalized
        writeCachedUncheckedSelection(pid, normalized)
      }
      const epCount = Array.isArray(patch.selected_endpoint_keys)
        ? patch.selected_endpoint_keys.length
        : new Set(Object.values(selectedEndpointsByUrl.value).flat()).size
      const urlCount = nextTargetIds?.length ?? selectedTargetIds.value.length
      toasts.push(
        'info',
        '已同步工作台勾选状态',
        `当前已勾选 ${urlCount} 个目标 URL、共 ${epCount} 个接口。`,
      )
    }
    return
  }
  if (patch.action === 'project_config_updated') {
    if (!patch.project_id || String(patch.project_id) === pid) {
      allowWrites.value = Boolean(patch.allow_writes)
      toasts.push(
        'info',
        `项目写权限已${allowWrites.value ? '开启' : '关闭'}`,
        '已同步保存为当前项目的持久化配置。',
      )
    }
    return
  }
  if (patch.action === 'run_updated') {
    if (!patch.project_id || String(patch.project_id) === pid) {
      const targetRunId = String(patch.run_id || activeRun.value?.id || '').trim()
      try {
        const [nextCases, nextRuns] = await Promise.all([
          listProjectCases(pid).catch(() => cases.value),
          listAcceptanceRuns(pid).catch(() => projectRuns.value),
        ])
        if (unmounted || projectId.value !== pid) return
        cases.value = nextCases
        projectRuns.value = nextRuns
        if (targetRunId) {
          clearedRunId.value = null
          await refreshRunDetail(targetRunId)
        }
      } catch {
        // 后台同步失败时不阻断 Agent 对话输出
      }
    }
    return
  }
  if (patch.action !== 'cases_generated') return
  try {
    const nextCases = await listProjectCases(pid)
    if (unmounted || projectId.value !== pid) return
    cases.value = nextCases
  } catch {
    // 后台同步失败时不阻断 Agent 对话输出
  }
}

function handleCaseUpdated(updated: ProjectCase): void {
  const idx = cases.value.findIndex(c => c.id === updated.id)
  if (idx >= 0) {
    cases.value = [
      ...cases.value.slice(0, idx),
      updated,
      ...cases.value.slice(idx + 1),
    ]
  } else {
    cases.value = [...cases.value, updated]
  }
  if (!runInProgress.value) {
    for (const urlSummary of Object.values(liveUrlSummaries.value)) {
      for (const ep of urlSummary.endpoints ?? []) {
        const hit = ep.cases.find(c => c.case_id === updated.id)
        if (hit) {
          hit.case_name = updated.name
          hit.category = updated.category
        }
      }
    }
  }
  toasts.push('success', '已保存测试用例修改', updated.name)
}

function handleCaseDeleted(caseId: string): void {
  cases.value = cases.value.filter(c => c.id !== caseId)
  if (!runInProgress.value) {
    const nextSummaries: Record<string, UrlRunSummary> = {}
    for (const [tid, urlSummary] of Object.entries(liveUrlSummaries.value)) {
      const keptEndpoints = (urlSummary.endpoints ?? [])
        .map(ep => {
          const filteredCases = ep.cases.filter(c => c.case_id !== caseId)
          if (filteredCases.length === ep.cases.length) return ep
          return {
            ...ep,
            cases: filteredCases,
            passed: filteredCases.filter(c => c.status === 'passed').length,
            failed: filteredCases.filter(c => c.status === 'failed').length,
            skipped: filteredCases.filter(c => c.status === 'skipped').length,
            insufficient_evidence: filteredCases.filter(
              c => c.status === 'insufficient_evidence',
            ).length,
          }
        })
        .filter(ep => ep.cases.length > 0)
      if (keptEndpoints.length > 0) {
        nextSummaries[tid] = {
          ...urlSummary,
          endpoints: keptEndpoints,
          passed: keptEndpoints.reduce((s, e) => s + e.passed, 0),
          failed: keptEndpoints.reduce((s, e) => s + e.failed, 0),
          skipped: keptEndpoints.reduce((s, e) => s + e.skipped, 0),
          insufficient_evidence: keptEndpoints.reduce((s, e) => s + e.insufficient_evidence, 0),
          total_cases: keptEndpoints.reduce((s, e) => s + e.cases.length, 0),
          endpoint_count: keptEndpoints.length,
        }
      }
    }
    liveUrlSummaries.value = nextSummaries
    if (Object.keys(nextSummaries).length === 0 && activeRun.value) {
      clearedRunId.value = activeRun.value.id
    }
  }
  toasts.push('info', '已删除测试用例')
}

async function handleXiaoyRunCompleted(payload: {
  scope: string
  historyId: string | null
}): Promise<void> {
  endpointLiveProgress.value = {}
  const pid = projectId.value
  if (!pid) return
  const targetRunId = payload.historyId || activeRun.value?.id || null
  try {
    const [nextCases, nextRuns, projCfg] = await Promise.all([
      listProjectCases(pid).catch(() => cases.value),
      listAcceptanceRuns(pid).catch(() => projectRuns.value),
      typeof getProjectConfig === 'function'
        ? Promise.resolve(getProjectConfig(pid)).catch(() => null)
        : Promise.resolve(null),
    ])
    if (unmounted || projectId.value !== pid) return
    cases.value = nextCases
    projectRuns.value = nextRuns
    if (projCfg) {
      allowWrites.value = Boolean(projCfg.allow_writes)
    }
    const isFreshRun = Boolean(payload.historyId && payload.historyId !== clearedRunId.value)
    const shouldHydrate =
      Boolean(targetRunId) &&
      nextRuns.some(r => r.id === targetRunId) &&
      (isFreshRun || targetRunId !== clearedRunId.value)
    if (shouldHydrate && targetRunId) {
      await refreshRunDetail(targetRunId)
    }
  } catch {
    // ignore background sync errors
  }
}

/* ---------- Unified Import & Diff ---------- */

function openImportModal(): void {
  importModalOpen.value = true
}

async function handleImported(payload: { projectId: string; version: number }): Promise<void> {
  appResources?.invalidateProjectOverviews()
  if (payload.projectId !== projectId.value) {
    await router.push(`/projects/${encodeURIComponent(payload.projectId)}`)
  } else {
    await bootstrapProjectsAndRoute()
  }
}

/** 环境弹窗保存后刷新环境列表，失败时提示而不产生未处理异常。 */
async function handleEnvironmentsUpdated(): Promise<void> {
  const pid = projectId.value
  if (!pid) return
  try {
    const envPage = await listEnvironments(pid, 50, 0)
    if (unmounted || projectId.value !== pid) return
    environments.value = envPage.items
    if (!environments.value.some(e => e.id === activeEnvId.value)) {
      activeEnvId.value = environments.value[0]?.id ?? ''
    }
  } catch (err) {
    if (!unmounted) {
      toasts.push('danger', '刷新环境列表失败', describeError(err))
    }
  }
}

watch(
  () => [route.params.projectId, route.path],
  ([nextPid, nextPath], [prevPid, prevPath]) => {
    if (nextPid === prevPid && nextPath === prevPath) return
    if (nextPid && allProjects.value.length > 0 && prevPath === '/workbench') {
      try {
        window.localStorage.setItem(LAST_PROJECT_STORAGE_KEY, String(nextPid))
      } catch {
        // ignore storage errors
      }
      void loadWorkbenchForProject(String(nextPid))
      return
    }
    void bootstrapProjectsAndRoute()
  },
)

watch(
  () => route.query?.run,
  (nextRun) => {
    const rid = typeof nextRun === 'string' ? nextRun.trim() : ''
    if (rid && rid !== activeRun.value?.id && projectId.value) {
      void refreshRunDetail(rid)
    }
  },
)

onMounted(() => {
  void bootstrapProjectsAndRoute()
})

onBeforeUnmount(() => {
  unmounted = true
  stopLiveStream()
})
</script>

<template>
  <div class="workbench-page" data-testid="workbench-page">
    <!-- Loading -->
    <div v-if="loading" class="wb-center-state">
      <LazyStatusSvg variant="running" :size="20" />
      <span>正在加载项目工作台…</span>
    </div>

    <!-- Error state -->
    <div v-else-if="loadError" class="wb-center-state is-error">
      <span>{{ loadError }}</span>
      <button type="button" class="btn btn-sm" @click="bootstrapProjectsAndRoute">重试</button>
    </div>

    <!-- Direct Multi-URL Workbench (works seamlessly with empty project or saved project) -->
    <template v-else>
      <!-- Fixed Single-Row Top Action Bar -->
      <header class="wb-topbar">
        <div class="top-left">
          <select
            v-if="allProjects.length > 0"
            class="select proj-switcher"
            :value="project?.id ?? ''"
            :title="project?.name ?? ''"
            aria-label="切换当前项目"
            data-testid="project-switcher"
            @change="handleSwitchProject(($event.target as HTMLSelectElement).value)"
          >
            <option v-for="p in allProjects" :key="p.id" :value="p.id">
              {{ p.name }}
            </option>
          </select>

          <button
            type="button"
            class="btn btn-sm"
            data-testid="btn-new-project"
            title="新建一个项目并保存在工作台"
            @click="openNewProjectModal"
          >
            <FolderPlus :size="13" />
            <span>新建项目</span>
          </button>

          <button
            type="button"
            class="btn btn-ghost btn-sm"
            data-testid="btn-import-unified"
            title="导入接口文档（OpenAPI / Swagger）或从本机项目路径扫描提取"
            @click="openImportModal"
          >
            <Upload :size="13" />
            <span>导入</span>
          </button>

          <div
            v-if="project && uploadedDocsOrdered.length > 0"
            class="uploaded-docs-inline"
            role="group"
            aria-label="已上传接口文档列表"
            data-testid="uploaded-docs-bar"
          >
            <div
              v-for="(doc, idx) in uploadedDocsOrdered"
              :key="doc.id"
              class="doc-pill"
              :class="{ 'is-active': activeCatalog?.version === doc.version }"
              data-testid="uploaded-doc-item"
            >
              <button
                type="button"
                class="doc-pill-main"
                :title="`#${idx + 1} ${doc.source_label || doc.title}（${doc.endpoint_count} 个接口，点击切换查看）`"
                @click="loadCatalogVersion(doc.version)"
              >
                <span class="doc-seq">#{{ idx + 1 }}</span>
                <FileCode2 :size="12" />
                <span class="doc-name">{{ doc.source_label || doc.title }}</span>
                <span class="doc-count">{{ doc.endpoint_count }}接口</span>
              </button>
              <button
                type="button"
                class="doc-pill-delete"
                data-testid="btn-delete-catalog-doc"
                :disabled="workbenchLocked || deletingCatalogVersion === doc.version"
                :aria-label="`删除接口文档 ${doc.source_label || doc.title}`"
                :title="
                  workbenchLocked
                    ? '测试运行中暂不可删除文档'
                    : `删除接口文档 #${idx + 1} ${doc.source_label || doc.title}`
                "
                @click.stop="requestDeleteCatalog(doc, idx + 1)"
              >
                <LazyStatusSvg v-if="deletingCatalogVersion === doc.version" variant="running" :size="11" />
                <X v-else :size="11" />
              </button>
            </div>
          </div>
        </div>

        <div class="top-right">
          <button
            v-if="project"
            type="button"
            class="btn btn-sm skill-trigger-btn"
            data-testid="btn-open-project-skills"
            :title="activeSkills[0] ? `当前唯一生效 Skill：${activeSkills[0].name}` : '单选配置生效测试 Skill（最多 1 个）'"
            @click="skillModalOpen = true"
          >
            <BookOpenCheck :size="13" />
            <span>{{ activeSkills[0] ? `Skill · ${activeSkills[0].name}` : 'Skill (0/1)' }}</span>
          </button>

          <button
            v-if="project"
            type="button"
            class="btn btn-ghost btn-sm"
            title="管理测试账号与基础运行环境"
            data-testid="btn-open-env-config"
            @click="envModalOpen = true"
          >
            <Sliders :size="13" />
          </button>

          <label
            v-if="project"
            class="write-perm-toggle"
            :class="{ 'is-enabled': allowWrites }"
            data-testid="toggle-allow-writes"
            :title="
              allowWrites
                ? '已开启写操作权限（项目级持久化）：将真实执行 POST / PUT / PATCH / DELETE 写接口用例'
                : '默认跳过写操作正向用例；勾选后将作为当前项目配置持久保存'
            "
          >
            <input
              v-model="allowWrites"
              type="checkbox"
              :disabled="workbenchLocked"
              @change="persistAllowWrites"
            />
            <span>允许写入</span>
          </label>

          <button
            v-if="runInProgress"
            type="button"
            class="btn btn-danger btn-sm"
            :disabled="cancellingRun"
            data-testid="btn-stop-project-test"
            @click="handleCancelRun"
          >
            <Square :size="13" />
            <span>停止测试</span>
          </button>
        </div>
      </header>

      <!-- Fixed Top Single-Row Target URL Multi-Select Bar -->
      <TargetUrlBar
        :targets="targets"
        :selected-ids="selectedTargetIds"
        :frozen-target-ids="frozenTargetIds"
        :run-in-progress="runInProgress"
        :locked="workbenchLocked"
        :busy="mutatingTarget"
        @toggle="handleToggleTarget"
        @select-all="handleSelectAllBound"
        @clear-all="handleClearAllSelected"
        @bind="handleBindTarget"
        @remove="handleRemoveTarget"
      />

      <!-- Body: [Central Single-Scroll Multi-URL Pane | Right Always-Visible Agent Panel] (No History Rail) -->
      <div class="wb-body-row">
        <div class="wb-main-split-wrap">
          <ResizableSplit
            v-model:size="centerSplitSize"
            direction="horizontal"
            persist-key="api-agent.workbench.center.width"
            :min="480"
            :min-other="320"
            :max-other="500"
            :fit-other="340"
            label="拖动调整中央测试区与右侧 Agent 对话区宽度"
          >
            <template #first>
              <section
                class="wb-center-scroll scroll-y"
                aria-label="项目工作台测试执行与结果区"
                data-testid="workbench-center-scroll"
              >
                <div
                  v-if="!project"
                  class="empty-project-banner"
                  data-testid="empty-project-state"
                >
                  <svg class="empty-sketch" width="92" height="58" viewBox="0 0 92 58" fill="none" aria-hidden="true">
                    <path
                      d="M10 14 C30 11, 62 12, 82 14 L80 48 C58 50, 32 49, 12 48 Z"
                      stroke="currentColor"
                      stroke-width="2"
                      stroke-linecap="round"
                      stroke-linejoin="round"
                    />
                    <path d="M11 24 C36 22, 58 23, 81 24" stroke="currentColor" stroke-width="1.6" />
                    <path d="M26 36 L44 36 M52 36 L68 36" stroke="var(--accent)" stroke-width="2" stroke-linecap="round" />
                  </svg>
                  <h2>暂无已保存项目</h2>
                  <p>
                    你可以直接点击顶部「新建项目」创建项目，或点击「导入」载入 OpenAPI / Swagger 文档、CRM 双后端示例与本机源码目录，完成后即可勾选多个目标 URL 发起测试。
                  </p>
                  <div class="empty-project-actions">
                    <button type="button" class="btn btn-primary btn-sm" @click="openNewProjectModal">
                      <FolderPlus :size="14" />
                      <span>新建项目</span>
                    </button>
                    <button type="button" class="btn btn-sm" @click="openImportModal">
                      <Upload :size="14" />
                      <span>导入接口文档 / 项目路径</span>
                    </button>
                  </div>
                </div>

                <template v-else>
                  <MultiUrlResultsFeed
                    ref="resultsFeedRef"
                    :project-id="project.id"
                    :project-name="project.name"
                    :checked-targets="checkedBoundTargets"
                    :endpoints="endpoints"
                    :cases="cases"
                    :frozen-cases="frozenRunCases"
                    :url-summaries="liveUrlSummaries"
                    :selected-endpoints-by-url="selectedEndpointsByUrl"
                    :endpoint-progress="endpointLiveProgress"
                    :active-run-id="activeRun?.id ?? null"
                    :active-run-status="activeRun?.status ?? null"
                    :applied-skills="activeRun?.applied_skills ?? activeSkills"
                    :run-in-progress="runInProgress"
                    :locked="workbenchLocked"
                    @explain="handleExplainInXiaoy"
                    @toggle-endpoint="handleToggleEndpoint"
                    @toggle-url-endpoints="handleToggleUrlEndpoints"
                    @solo-test="handleSoloTest"
                    @case-updated="handleCaseUpdated"
                    @case-deleted="handleCaseDeleted"
                  />

                  <TestResultCharts
                    v-if="chartRun && !runInProgress && !hasLiveEndpointProgress && liveSummariesList.length > 0"
                    :run="chartRun"
                    :url-summaries="liveSummariesList"
                    :run-in-progress="runInProgress"
                  />
                </template>
              </section>
            </template>

            <template #second>
              <!-- Right Always-Visible Agent Panel -->
              <aside class="wb-xiaoy-pane" aria-label="Agent 智能助手对话" data-testid="wb-xiaoy-pane">
                <TaskChat
                  ref="taskChatRef"
                  scope="workbench"
                  :execution-id="activeRun?.id || project?.id || 'empty-project'"
                  :current-test="xiaoyContext"
                  :settings="{ allow_writes: allowWrites, cases_per_endpoint: workbenchSettings.casesPerEndpoint }"
                  :quick-prompts="xiaoyQuickPrompts"
                  :allow-remember="false"
                  @busy="agentBusy = $event"
                  @endpoint-progress="handleEndpointProgress"
                  @workbench-case-result="handleWorkbenchCaseResult"
                  @run-bound="handleXiaoyRunBound"
                  @run-completed="handleXiaoyRunCompleted"
                  @apply-form-patch="handleXiaoyFormPatch"
                  @select-memory-ref="handleSelectMemoryRef"
                >
                  <template #context-banner>
                    <div
                      v-if="pinnedContext"
                      class="xiaoy-context-banner"
                      data-testid="xiaoy-context-banner"
                    >
                      <div class="ctx-head">
                        <span class="ctx-tag">已锁定节点证据</span>
                        <strong>
                          {{ pinnedContext.service_name }} · {{ pinnedContext.target_label }}
                        </strong>
                        <button
                          type="button"
                          class="ctx-close"
                          aria-label="清除锁定证据"
                          @click="pinnedContext = null"
                        >
                          <X :size="12" />
                        </button>
                      </div>
                      <div class="ctx-meta">
                        <code>{{ pinnedContext.target_url }}</code>
                        <code>{{ pinnedContext.endpoint }}</code>
                        <span v-if="pinnedContext.round_index !== null && pinnedContext.round_index !== undefined">
                          Round {{ pinnedContext.round_index }}
                        </span>
                        <span v-if="pinnedContext.http_status !== null && pinnedContext.http_status !== undefined">
                          HTTP {{ pinnedContext.http_status }}
                        </span>
                      </div>
                    </div>
                  </template>
                </TaskChat>
              </aside>
            </template>
          </ResizableSplit>
        </div>
      </div>
    </template>

    <!-- Delete Uploaded Document Confirmation Modal -->
    <AppModal
      :open="pendingDeleteDoc !== null"
      title="删除接口文档"
      subtitle="删除后将同步移除该文档独有的服务目标，既有历史测试报告仍会保留"
      width="440px"
      @update:open="(open: boolean) => { if (!open) pendingDeleteDoc = null }"
    >
      <div
        v-if="pendingDeleteDoc"
        class="delete-doc-confirm-body"
        data-testid="delete-doc-confirm-modal"
      >
        <p class="delete-doc-desc">
          确认删除已导入的接口文档
          <strong class="mono">
            #{{ pendingDeleteDoc.seq }}
            {{ pendingDeleteDoc.doc.source_label || pendingDeleteDoc.doc.title }}
          </strong>
          （v{{ pendingDeleteDoc.doc.version }}，含 {{ pendingDeleteDoc.doc.endpoint_count }} 个接口）吗？
        </p>
      </div>
      <template #footer>
        <button
          type="button"
          class="btn btn-ghost"
          :disabled="deletingCatalogVersion !== null"
          @click="pendingDeleteDoc = null"
        >
          取消
        </button>
        <button
          type="button"
          class="btn btn-danger"
          :disabled="deletingCatalogVersion !== null"
          data-testid="btn-confirm-delete-doc"
          @click="confirmDeleteCatalog"
        >
          <LazyStatusSvg v-if="deletingCatalogVersion !== null" variant="running" :size="14" />
          <span>确认删除</span>
        </button>
      </template>
    </AppModal>

    <!-- New Empty Project Modal -->
    <AppModal
      v-model:open="newProjectModalOpen"
      title="新建项目"
      subtitle="创建后会自动保存到项目列表（可在侧栏「执行结果 → 项目列表」查看与管理）"
      width="480px"
    >
      <form class="new-proj-form" @submit.prevent="handleCreateProject">
        <label class="field">
          <span>项目名称 *</span>
          <input
            v-model="newProjectName"
            class="input"
            type="text"
            maxlength="80"
            placeholder="例如：电商订单验收项目"
            data-testid="input-new-project-name"
          />
        </label>
        <label class="field">
          <span>项目说明（选填）</span>
          <input
            v-model="newProjectDesc"
            class="input"
            type="text"
            maxlength="500"
            placeholder="简述被测服务范围或节点说明"
            data-testid="input-new-project-desc"
          />
        </label>
      </form>
      <template #footer>
        <button type="button" class="btn btn-ghost" @click="newProjectModalOpen = false">取消</button>
        <button
          type="button"
          class="btn btn-primary"
          :disabled="creatingProject"
          data-testid="btn-confirm-new-project"
          @click="handleCreateProject"
        >
          <LazyStatusSvg v-if="creatingProject" variant="running" :size="14" />
          <span>创建并进入</span>
        </button>
      </template>
    </AppModal>

    <!-- Unified Import Modal (OpenAPI / Swagger + Source Directory) -->
    <ProjectImportModal
      v-model:open="importModalOpen"
      mode="openapi"
      :projects="allProjects"
      :default-project-id="project?.id ?? null"
      @imported="handleImported"
    />

    <MemoryEvidenceModal
      v-model:open="evidenceModalOpen"
      :loading="evidenceModalLoading"
      :error="evidenceModalError"
      :run="evidenceModalRun"
      :filter="evidenceModalFilter"
      @load-run="handleLoadSourceRunInWorkbench"
    />

    <ProjectSkillModal
      v-if="project"
      v-model:open="skillModalOpen"
      :project-id="project.id"
      :overview="skillsOverview"
      @updated="skillsOverview = $event"
    />

    <EnvironmentProfileModal
      v-if="project"
      v-model:open="envModalOpen"
      :project-id="project.id"
      :environments="environments"
      :active-environment-id="activeEnvId"
      :default-path-templates="defaultPathTemplates"
      :login-endpoint-candidates="loginEndpointCandidates"
      @updated="handleEnvironmentsUpdated"
      @accounts-updated="handleTestAccountsUpdated"
    />
  </div>
</template>

<style scoped>
.workbench-page {
  height: 100%;
  width: 100%;
  min-width: 0;
  min-height: 0;
  display: flex;
  flex-direction: column;
  overflow: hidden;
  background: var(--bg-canvas);
}

.wb-center-state {
  flex: 1;
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 10px;
  font-size: 13.5px;
  color: var(--text-tertiary);
}

.wb-center-state.is-error {
  color: var(--danger);
}

/* Single-Row Top Bar (Project Switcher + Import + Inline Uploaded Docs + Run Actions) */
.wb-topbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  padding: 6px 14px;
  border-bottom: 1px solid var(--border-subtle);
  background: var(--bg-canvas);
  flex-shrink: 0;
  flex-wrap: nowrap;
  min-width: 0;
}

.top-left {
  display: flex;
  align-items: center;
  gap: 7px;
  flex: 1;
  min-width: 0;
  flex-wrap: nowrap;
}

.top-right {
  display: flex;
  align-items: center;
  gap: 7px;
  flex: none;
  flex-wrap: nowrap;
}

.proj-switcher {
  width: auto;
  height: 29px;
  font-size: 12.5px;
  font-weight: 700;
  min-width: 148px;
  max-width: 224px;
  padding-inline: 8px 24px;
  line-height: 27px;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
  flex: none;
}

.memory-trigger-btn,
.skill-trigger-btn {
  border-color: var(--ink-stroke);
  max-width: 196px;
}

.memory-trigger-btn span,
.skill-trigger-btn span {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.start-test-btn {
  font-weight: 700;
  white-space: nowrap;
}

.write-perm-toggle {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  height: 29px;
  padding: 0 9px;
  border: 1.4px solid var(--border-subtle);
  border-radius: var(--radius-ink-sm);
  background: var(--bg-surface);
  color: var(--text-secondary);
  font-size: 12px;
  font-weight: 600;
  white-space: nowrap;
  cursor: pointer;
  user-select: none;
}

.write-perm-toggle input {
  margin: 0;
  accent-color: var(--accent);
  cursor: pointer;
}

.write-perm-toggle.is-enabled {
  border-color: var(--accent);
  background: var(--accent-soft);
  color: var(--accent);
}

/* Inline Uploaded Documents Strip (merged into topbar next to 导入) */
.uploaded-docs-inline {
  display: flex;
  align-items: center;
  gap: 5px;
  flex: 1;
  min-width: 0;
  overflow-x: auto;
  overflow-y: hidden;
  padding: 1px 0 1px 6px;
  border-left: 1px solid var(--border-subtle);
  scrollbar-width: thin;
}

.uploaded-docs-inline::-webkit-scrollbar {
  height: 4px;
}

.uploaded-docs-inline::-webkit-scrollbar-thumb {
  background: var(--border-subtle);
  border-radius: 999px;
}

.doc-pill {
  flex: 0 0 auto;
  display: inline-flex;
  align-items: center;
  gap: 2px;
  height: 25px;
  padding: 0 4px 0 8px;
  border: 1.2px solid var(--border-subtle);
  border-radius: 999px;
  background: var(--bg-surface);
  color: var(--text-primary);
  font-size: 11.5px;
  white-space: nowrap;
}

.doc-pill:hover {
  border-color: var(--accent);
}

.doc-pill.is-active {
  border-color: var(--accent);
  background: var(--accent-soft);
  color: var(--accent);
  font-weight: 600;
}

.doc-pill-main {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  height: 100%;
  padding: 0 2px 0 0;
  border: 0;
  background: transparent;
  color: inherit;
  font: inherit;
  cursor: pointer;
}

.doc-pill-delete {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 18px;
  height: 18px;
  padding: 0;
  border: 0;
  border-radius: 999px;
  background: transparent;
  color: var(--text-tertiary);
  cursor: pointer;
  transition: background 120ms ease, color 120ms ease;
}

.doc-pill-delete:hover:not(:disabled) {
  background: var(--danger-soft);
  color: var(--danger);
}

.doc-pill-delete:disabled {
  opacity: 0.4;
  cursor: not-allowed;
}

.delete-doc-confirm-body {
  padding: 4px 0;
}

.delete-doc-desc {
  margin: 0;
  font-size: 13px;
  line-height: 1.6;
  color: var(--text-secondary);
}

.doc-seq {
  font-family: var(--font-mono);
  font-size: 10.5px;
  font-weight: 700;
  opacity: 0.8;
}

.doc-name {
  font-family: var(--font-mono);
  max-width: 190px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.doc-count {
  font-size: 10.5px;
  color: var(--text-tertiary);
}

.doc-pill.is-active .doc-count {
  color: var(--accent);
}

@media (max-width: 980px) {
  .wb-topbar {
    flex-wrap: wrap;
  }
}

/* Main Body Row: [Central Multi-URL Pane | Right Agent Panel] */
.wb-body-row {
  flex: 1;
  min-height: 0;
  min-width: 0;
  display: flex;
  overflow: hidden;
}

.wb-main-split-wrap {
  flex: 1;
  min-width: 0;
  min-height: 0;
  overflow: hidden;
}

.wb-center-scroll {
  height: 100%;
  width: 100%;
  min-width: 0;
  min-height: 0;
  overflow-y: auto;
  overflow-x: hidden;
  background: var(--bg-canvas);
}

.empty-project-banner {
  margin: 48px auto;
  max-width: 520px;
  padding: 32px 28px;
  text-align: center;
  border: 2px dashed var(--ink-stroke);
  border-radius: var(--radius-ink-lg);
  background: var(--bg-canvas);
}

.empty-sketch {
  color: var(--ink-stroke);
  margin-bottom: 10px;
}

.empty-project-banner h2 {
  margin: 0 0 8px;
  font-size: 18px;
  color: var(--text-primary);
}

.empty-project-banner p {
  margin: 0 0 18px;
  font-size: 13px;
  line-height: 1.65;
  color: var(--text-tertiary);
}

.empty-project-actions {
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 10px;
  flex-wrap: wrap;
}

.wb-xiaoy-pane {
  height: 100%;
  min-height: 0;
  display: flex;
  flex-direction: column;
  background: var(--bg-canvas);
}

.wb-xiaoy-pane :deep(.task-chat) {
  flex: 1;
  height: 100%;
  min-height: 0;
}

.xiaoy-context-banner {
  margin: 0 12px 8px;
  padding: 8px 10px;
  border: 1.5px solid var(--accent);
  border-radius: var(--radius-ink-sm);
  background: var(--accent-soft);
  font-size: 11.5px;
  display: flex;
  flex-direction: column;
  gap: 4px;
  flex-shrink: 0;
}

.ctx-head {
  display: flex;
  align-items: center;
  gap: 6px;
}

.ctx-tag {
  font-size: 10.5px;
  font-weight: 700;
  padding: 1px 7px;
  border-radius: 999px;
  background: var(--action-fill);
  color: var(--text-on-accent);
  white-space: nowrap;
  flex-shrink: 0;
}

.ctx-close {
  margin-left: auto;
  border: none;
  background: transparent;
  color: var(--text-tertiary);
  cursor: pointer;
  display: inline-flex;
  padding: 2px;
}

.ctx-meta {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  color: var(--text-tertiary);
}

.ctx-meta code {
  font-family: var(--font-mono);
  font-size: 11px;
  color: var(--text-primary);
  background: var(--bg-canvas);
  padding: 1px 5px;
  border-radius: 4px;
}

.new-proj-form {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.new-proj-form .field {
  display: flex;
  flex-direction: column;
  gap: 5px;
  font-size: 12.5px;
  font-weight: 600;
  color: var(--text-secondary);
}
</style>
