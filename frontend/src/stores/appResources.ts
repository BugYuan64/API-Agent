/**
 * 应用级全局只读/低频配置资源内存缓存与首屏后空闲预热编排：
 * - 仅驻留内存（Pinia），绝不将模型清单或配置写入 localStorage，避免跨会话脏数据与私有信息落盘；
 * - 统一管理全局 LLM 配置、已配置服务的模型列表、系统测试 Skill、知识库状态与项目概览 SWR 缓存；
 * - 首屏绘制稳定后按「纯本地毫秒配置 → 空闲期条件预拉模型列表 + 核心路由 Chunk」两阶段静默预热，
 *   并与用户交互按需读取共享同一 in-flight Promise 去重，写操作后精确回写或失效。
 */
import { defineStore, getActivePinia, type Pinia } from 'pinia'
import { getCurrentInstance, ref } from 'vue'
import { getKnowledgeStatus, getLLMConfig, getLLMModels } from '@/api/endpoints'
import type { KnowledgeStatus, LLMConfig } from '@/api/types'
import {
  listProjectOverviews,
  listTestSkills,
  type ProjectCardOverview,
  type TestSkill,
} from '@/api/workbench'

export interface LoadCacheOptions {
  force?: boolean
  signal?: AbortSignal
}

export interface LoadModelsOptions {
  force?: boolean
  silent?: boolean
  signal?: AbortSignal
}

export interface LoadOverviewsOptions {
  force?: boolean
  limit?: number
  staleMs?: number
}

/** 仅按调用方自身的 AbortSignal 提前放弃等待，绝不中断供多组件共享的 store 级在途请求。 */
function raceWithAbort<T>(promise: Promise<T>, signal?: AbortSignal): Promise<T> {
  if (!signal) return promise
  if (signal.aborted) {
    return Promise.reject(new DOMException('Aborted', 'AbortError'))
  }
  return new Promise<T>((resolve, reject) => {
    const onAbort = () => reject(new DOMException('Aborted', 'AbortError'))
    signal.addEventListener('abort', onAbort, { once: true })
    promise.then(
      val => {
        signal.removeEventListener('abort', onAbort)
        resolve(val)
      },
      err => {
        signal.removeEventListener('abort', onAbort)
        reject(err)
      },
    )
  })
}

const DEFAULT_OVERVIEW_STALE_MS = 15_000

const CORE_ROUTE_LOADERS: readonly (() => Promise<unknown>)[] = [
  () => import('@/views/ProjectWorkbenchView.vue'),
  () => import('@/views/RequestConsole.vue'),
  () => import('@/views/LongConnection.vue'),
  () => import('@/views/SettingsView.vue'),
]

function normalizeBaseUrl(raw: string | null | undefined): string | null {
  const clean = (raw ?? '').trim().replace(/\/+$/, '')
  return clean || null
}

function sanitizeModels(raw: readonly string[] | null | undefined): string[] {
  if (!Array.isArray(raw)) return []
  const seen = new Set<string>()
  const out: string[] = []
  for (const item of raw) {
    if (typeof item !== 'string') continue
    const name = item.trim()
    if (!name || name.length > 120 || seen.has(name)) continue
    seen.add(name)
    out.push(name)
  }
  return out
}

function shouldSkipChunkPrefetch(): boolean {
  if (typeof navigator === 'undefined') return true
  const conn = (
    navigator as Navigator & {
      connection?: { saveData?: boolean; effectiveType?: string }
    }
  ).connection
  if (!conn) return false
  if (conn.saveData) return true
  return conn.effectiveType === 'slow-2g' || conn.effectiveType === '2g'
}

export const useAppResourcesStore = defineStore('appResources', () => {
  /* ---------- 1. Global LLM Config ---------- */
  const llmConfig = ref<LLMConfig | null>(null)
  const llmConfigLoaded = ref(false)
  let llmConfigPromise: Promise<LLMConfig> | null = null

  /* ---------- 2. Configured LLM Service Model List ---------- */
  const llmModels = ref<string[]>([])
  const llmModelsLoaded = ref(false)
  const llmModelsBaseUrl = ref<string | null>(null)
  const llmModelsLoading = ref(false)
  let llmModelsPromise: Promise<string[]> | null = null
  let llmModelsPromiseBaseUrl: string | null = null
  let llmModelsGeneration = 0

  /* ---------- 3. System Test Skills ---------- */
  const systemSkills = ref<TestSkill[]>([])
  const systemSkillsLoaded = ref(false)
  let systemSkillsPromise: Promise<TestSkill[]> | null = null

  /* ---------- 4. Agent Vector Knowledge Base Status ---------- */
  const knowledgeStatus = ref<KnowledgeStatus | null>(null)
  const knowledgeStatusLoaded = ref(false)
  let knowledgeStatusPromise: Promise<KnowledgeStatus> | null = null

  /* ---------- 5. Project Overviews (SWR Cache) ---------- */
  const projectOverviews = ref<ProjectCardOverview[]>([])
  const projectOverviewsLoaded = ref(false)
  const projectOverviewsFetchedAt = ref(0)
  let projectOverviewsPromise: Promise<ProjectCardOverview[]> | null = null

  /* ---------- Warmup Scheduling Handles ---------- */
  const warmupStarted = ref(false)
  const warmupCompleted = ref(false)
  const chunksPrefetched = ref(false)
  let warmupCancelled = false
  let rafId1: number | null = null
  let rafId2: number | null = null
  let idleHandle: number | null = null
  let fallbackTimer: ReturnType<typeof setTimeout> | null = null

  function invalidateLLMModels(): void {
    llmModelsGeneration += 1
    llmModels.value = []
    llmModelsLoaded.value = false
    llmModelsBaseUrl.value = null
    llmModelsPromise = null
    llmModelsPromiseBaseUrl = null
    llmModelsLoading.value = false
  }

  function setLLMConfig(next: LLMConfig): void {
    const prev = llmConfig.value
    const prevBase = normalizeBaseUrl(prev?.base_url)
    const nextBase = normalizeBaseUrl(next?.base_url)
    const keyChanged = prev !== null && prev.has_api_key !== next.has_api_key
    llmConfig.value = { ...next }
    llmConfigLoaded.value = true
    if (prevBase !== nextBase || !next.enabled || !nextBase || keyChanged) {
      invalidateLLMModels()
    }
  }

  function patchLLMModel(model: string): void {
    const clean = model.trim()
    if (!clean) return
    if (llmConfig.value) {
      llmConfig.value = { ...llmConfig.value, model: clean }
    }
  }

  async function loadLLMConfig(options: LoadCacheOptions = {}): Promise<LLMConfig> {
    if (!options.force && llmConfigLoaded.value && llmConfig.value) {
      return llmConfig.value
    }
    if (!options.force && llmConfigPromise) {
      return llmConfigPromise
    }
    const req = (async () => {
      const data = await getLLMConfig()
      if (data) {
        setLLMConfig(data)
      }
      return data
    })()
    llmConfigPromise = req
    try {
      return await req
    } finally {
      if (llmConfigPromise === req) llmConfigPromise = null
    }
  }

  function setLLMModels(models: readonly string[], baseUrl: string | null): void {
    const normalizedBase = normalizeBaseUrl(baseUrl)
    const activeBase = normalizeBaseUrl(llmConfig.value?.base_url)
    if (activeBase && normalizedBase && activeBase !== normalizedBase) return
    llmModels.value = sanitizeModels(models)
    llmModelsBaseUrl.value = normalizedBase ?? activeBase
    llmModelsLoaded.value = true
  }

  /**
   * 按已保存的大模型服务配置加载可用模型列表：
   * - 前置门控：仅当 enabled && base_url 有效时才发外部请求；
   * - 命中缓存直接返回；并发请求自动复用同一 Promise；
   * - 仅在服务端明确 ok=true 时标记已缓存，失败时保持未命中以便用户点击重试。
   */
  async function loadLLMModels(options: LoadModelsOptions = {}): Promise<string[]> {
    let cfg = llmConfig.value
    if (!cfg || !llmConfigLoaded.value) {
      try {
        cfg = await loadLLMConfig()
      } catch {
        return []
      }
    }
    const targetBase = normalizeBaseUrl(cfg?.base_url)
    if (!cfg || !cfg.enabled || !targetBase) {
      return []
    }
    if (!options.force && llmModelsLoaded.value && llmModelsBaseUrl.value === targetBase) {
      return llmModels.value
    }
    if (!options.force && llmModelsPromise && llmModelsPromiseBaseUrl === targetBase) {
      return raceWithAbort(llmModelsPromise, options.signal)
    }

    const gen = ++llmModelsGeneration
    llmModelsLoading.value = true
    let req: Promise<string[]> | null = null
    req = (async () => {
      try {
        const res = await getLLMModels(undefined)
        if (gen !== llmModelsGeneration) {
          return llmModels.value
        }
        if (res?.ok) {
          const cleaned = sanitizeModels(res.models)
          llmModels.value = cleaned
          llmModelsBaseUrl.value = targetBase
          llmModelsLoaded.value = true
          return cleaned
        }
        return []
      } catch (err) {
        if (!options.silent) throw err
        return []
      } finally {
        if (llmModelsPromise === req) {
          llmModelsPromise = null
          llmModelsPromiseBaseUrl = null
        }
        if (gen === llmModelsGeneration) {
          llmModelsLoading.value = false
        }
      }
    })()

    llmModelsPromise = req
    llmModelsPromiseBaseUrl = targetBase
    return raceWithAbort(req, options.signal)
  }

  function setSystemSkills(items: TestSkill[]): void {
    systemSkills.value = Array.isArray(items) ? [...items] : []
    systemSkillsLoaded.value = true
  }

  function invalidateSystemSkills(): void {
    systemSkillsLoaded.value = false
    systemSkillsPromise = null
  }

  async function loadSystemSkills(options: LoadCacheOptions = {}): Promise<TestSkill[]> {
    if (!options.force && systemSkillsLoaded.value) {
      return systemSkills.value
    }
    if (!options.force && systemSkillsPromise) {
      return systemSkillsPromise
    }
    const req = (async () => {
      const items = await listTestSkills({ scope: 'system' })
      const safe = Array.isArray(items) ? items : []
      setSystemSkills(safe)
      return safe
    })()
    systemSkillsPromise = req
    try {
      return await req
    } finally {
      if (systemSkillsPromise === req) systemSkillsPromise = null
    }
  }

  function setKnowledgeStatus(next: KnowledgeStatus): void {
    knowledgeStatus.value = next
    knowledgeStatusLoaded.value = true
  }

  function invalidateKnowledgeStatus(): void {
    knowledgeStatusLoaded.value = false
    knowledgeStatusPromise = null
  }

  async function loadKnowledgeStatus(options: LoadCacheOptions = {}): Promise<KnowledgeStatus> {
    if (!options.force && knowledgeStatusLoaded.value && knowledgeStatus.value) {
      return knowledgeStatus.value
    }
    if (!options.force && knowledgeStatusPromise) {
      return raceWithAbort(knowledgeStatusPromise, options.signal)
    }
    const req = (async () => {
      const next = await getKnowledgeStatus()
      setKnowledgeStatus(next)
      return next
    })()
    knowledgeStatusPromise = req
    try {
      return await raceWithAbort(req, options.signal)
    } finally {
      if (knowledgeStatusPromise === req) knowledgeStatusPromise = null
    }
  }

  function setProjectOverviews(items: ProjectCardOverview[]): void {
    projectOverviews.value = Array.isArray(items) ? [...items] : []
    projectOverviewsLoaded.value = true
    projectOverviewsFetchedAt.value = Date.now()
  }

  function removeProjectOverview(projectId: string): void {
    if (!projectOverviewsLoaded.value) return
    projectOverviews.value = projectOverviews.value.filter(item => item.id !== projectId)
    projectOverviewsFetchedAt.value = Date.now()
  }

  function invalidateProjectOverviews(): void {
    projectOverviewsLoaded.value = false
    projectOverviewsFetchedAt.value = 0
    projectOverviewsPromise = null
  }

  async function loadProjectOverviews(
    options: LoadOverviewsOptions = {},
  ): Promise<ProjectCardOverview[]> {
    const staleMs = options.staleMs ?? DEFAULT_OVERVIEW_STALE_MS
    const isFresh =
      projectOverviewsLoaded.value &&
      Date.now() - projectOverviewsFetchedAt.value < staleMs
    if (!options.force && isFresh) {
      return projectOverviews.value
    }
    if (!options.force && projectOverviewsPromise) {
      return projectOverviewsPromise
    }
    const limit = options.limit ?? 100
    const req = (async () => {
      const page = await listProjectOverviews(limit, 0)
      const items = Array.isArray(page?.items) ? page.items : []
      setProjectOverviews(items)
      return items
    })()
    projectOverviewsPromise = req
    try {
      return await req
    } finally {
      if (projectOverviewsPromise === req) projectOverviewsPromise = null
    }
  }

  async function prefetchCoreRouteChunks(): Promise<void> {
    if (chunksPrefetched.value || warmupCancelled || shouldSkipChunkPrefetch()) return
    chunksPrefetched.value = true
    for (const loader of CORE_ROUTE_LOADERS) {
      if (warmupCancelled) return
      try {
        await loader()
      } catch {
        // 静默忽略空闲路由预取异常，实际导航时由 Vue Router 按正常路径加载
      }
    }
  }

  async function runWarmupPipeline(): Promise<void> {
    if (warmupCancelled) return
    // Phase 1: 纯本地毫秒级配置并发预热（零外部网络调用）
    await Promise.allSettled([
      loadLLMConfig(),
      loadSystemSkills(),
      loadKnowledgeStatus(),
    ])
    if (warmupCancelled) return

    // Phase 2: 浏览器空闲期条件预拉远端模型列表 + 低优先级预取核心路由 Chunk
    const schedulePhase2 = () => {
      if (warmupCancelled) return
      void loadLLMModels({ silent: true }).finally(() => {
        if (!warmupCancelled) warmupCompleted.value = true
      })
      void prefetchCoreRouteChunks()
    }

    if (typeof window !== 'undefined' && typeof window.requestIdleCallback === 'function') {
      idleHandle = window.requestIdleCallback(
        () => {
          idleHandle = null
          schedulePhase2()
        },
        { timeout: 1500 },
      )
    } else {
      fallbackTimer = setTimeout(() => {
        fallbackTimer = null
        schedulePhase2()
      }, 350)
    }
  }

  /**
   * 首屏绘制完成后按两阶段静默预热全局资源；单次会话内幂等，仅触发一次。
   * 不论从首页或任意深链进入均可安全调用，且不会阻塞首屏关键渲染。
   */
  function warmupAfterFirstPaint(): void {
    if (warmupStarted.value) return
    warmupStarted.value = true
    warmupCancelled = false
    if (typeof window !== 'undefined' && typeof window.requestAnimationFrame === 'function') {
      rafId1 = window.requestAnimationFrame(() => {
        rafId1 = null
        if (warmupCancelled) return
        rafId2 = window.requestAnimationFrame(() => {
          rafId2 = null
          if (!warmupCancelled) void runWarmupPipeline()
        })
      })
    } else {
      fallbackTimer = setTimeout(() => {
        fallbackTimer = null
        if (!warmupCancelled) void runWarmupPipeline()
      }, 60)
    }
  }

  function cancelWarmup(): void {
    warmupCancelled = true
    if (rafId1 !== null && typeof window !== 'undefined' && typeof window.cancelAnimationFrame === 'function') {
      window.cancelAnimationFrame(rafId1)
      rafId1 = null
    }
    if (rafId2 !== null && typeof window !== 'undefined' && typeof window.cancelAnimationFrame === 'function') {
      window.cancelAnimationFrame(rafId2)
      rafId2 = null
    }
    if (idleHandle !== null && typeof window !== 'undefined' && typeof window.cancelIdleCallback === 'function') {
      window.cancelIdleCallback(idleHandle)
      idleHandle = null
    }
    if (fallbackTimer !== null) {
      clearTimeout(fallbackTimer)
      fallbackTimer = null
    }
  }

  return {
    llmConfig,
    llmConfigLoaded,
    llmModels,
    llmModelsLoaded,
    llmModelsBaseUrl,
    llmModelsLoading,
    systemSkills,
    systemSkillsLoaded,
    knowledgeStatus,
    knowledgeStatusLoaded,
    projectOverviews,
    projectOverviewsLoaded,
    projectOverviewsFetchedAt,
    warmupStarted,
    warmupCompleted,
    chunksPrefetched,
    loadLLMConfig,
    setLLMConfig,
    patchLLMModel,
    loadLLMModels,
    setLLMModels,
    invalidateLLMModels,
    loadSystemSkills,
    setSystemSkills,
    invalidateSystemSkills,
    loadKnowledgeStatus,
    setKnowledgeStatus,
    invalidateKnowledgeStatus,
    loadProjectOverviews,
    setProjectOverviews,
    removeProjectOverview,
    invalidateProjectOverviews,
    warmupAfterFirstPaint,
    cancelWarmup,
  }
})

/** 在可能未安装 Pinia 的孤立单测场景中安全获取全局资源缓存仓库，无注入 Pinia 时静默返回 null。 */
export function useOptionalAppResourcesStore(): ReturnType<typeof useAppResourcesStore> | null {
  const instance = getCurrentInstance()
  if (instance) {
    const installed = instance.appContext.config.globalProperties.$pinia as Pinia | undefined
    return installed ? useAppResourcesStore(installed) : null
  }
  const active = getActivePinia()
  return active ? useAppResourcesStore(active) : null
}
