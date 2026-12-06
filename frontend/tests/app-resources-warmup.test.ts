/** 应用级全局资源缓存与首屏后两阶段空闲预热回归测试。 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'

const endpointMocks = vi.hoisted(() => ({
  getLLMConfig: vi.fn(),
  getLLMModels: vi.fn(),
  selectLLMModel: vi.fn(),
  updateLLMConfig: vi.fn(),
  getKnowledgeStatus: vi.fn(),
  updateKnowledgeConfig: vi.fn(),
  buildKnowledgeIndex: vi.fn(),
  engineList: vi.fn(),
  engineStatus: vi.fn(),
  getHealth: vi.fn(),
  getActiveAssistantRuns: vi.fn(),
  getAssistantThread: vi.fn(),
}))

const wbMocks = vi.hoisted(() => ({
  listTestSkills: vi.fn(),
  createTestSkill: vi.fn(),
  updateTestSkill: vi.fn(),
  deleteTestSkill: vi.fn(),
  listProjectOverviews: vi.fn(),
}))

vi.mock('@/api/endpoints', async () => {
  const actual = await vi.importActual<typeof import('@/api/endpoints')>('@/api/endpoints')
  return {
    ...actual,
    ...endpointMocks,
  }
})

vi.mock('@/api/workbench', async () => {
  const actual = await vi.importActual<typeof import('@/api/workbench')>('@/api/workbench')
  return {
    ...actual,
    ...wbMocks,
  }
})

import { useAppResourcesStore } from '@/stores/appResources'
import TaskChat from '@/components/TaskChat.vue'
import LlmSettingsCard from '@/components/settings/LlmSettingsCard.vue'
import TestSkillSettingsCard from '@/components/settings/TestSkillSettingsCard.vue'
import KnowledgeBaseSettings from '@/components/KnowledgeBaseSettings.vue'
import EngineSettingsCard from '@/components/settings/EngineSettingsCard.vue'
import { useEngineSelection } from '@/lib/engines'

const mounted: VueWrapper[] = []
function track<T extends VueWrapper>(w: T): T {
  mounted.push(w)
  return w
}

describe('appResources global cache and two-phase idle warmup', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    setActivePinia(createPinia())
    endpointMocks.getLLMConfig.mockResolvedValue({
      enabled: true,
      provider: 'openai',
      base_url: 'https://api.example.com/v1',
      model: 'deepseek-v4.1-flash',
      generation_model: null,
      timeout_seconds: 60,
      has_api_key: true,
    })
    endpointMocks.getLLMModels.mockResolvedValue({
      ok: true,
      models: ['deepseek-v4.1-flash', 'gpt-4o', 'qwen-max'],
      count: 3,
      message: 'ok',
    })
    endpointMocks.selectLLMModel.mockImplementation(async (model: string) => ({
      enabled: true,
      provider: 'openai',
      base_url: 'https://api.example.com/v1',
      model,
      generation_model: null,
      timeout_seconds: 60,
      has_api_key: true,
    }))
    endpointMocks.getKnowledgeStatus.mockResolvedValue({
      status: 'ready',
      configured: true,
      ready: true,
      retrieval_mode: 'vector',
      chunk_count: 10,
      vector_count: 10,
      embedding_dimensions: 1536,
      corpus_hash: 'h1',
      built_at: '2026-12-05T00:00:00Z',
      config: {
        enabled: true,
        use_llm_endpoint: true,
        base_url: null,
        effective_base_url: 'https://api.example.com/v1',
        model: 'text-embedding-3-small',
        dimensions: null,
        top_k: 4,
        timeout_seconds: 30,
        has_api_key: false,
        has_effective_api_key: true,
      },
      documents: [],
    })
    wbMocks.listTestSkills.mockResolvedValue([
      {
        id: 'sk-1',
        scope: 'system',
        project_id: null,
        slug: 'default',
        name: '系统默认测试方法',
        description: 'desc',
        content: '## 边界',
        enabled: true,
        is_default: true,
        sha256: 'abc',
        created_at: '2026-12-05T00:00:00Z',
        updated_at: '2026-12-05T00:00:00Z',
      },
    ])
    wbMocks.listProjectOverviews.mockResolvedValue({
      items: [
        {
          id: 'p-1',
          name: 'CRM 演示项目',
          description: '',
          created_at: '2026-12-05T00:00:00Z',
          endpoint_count: 12,
          pending_endpoints_count: 0,
          latest_catalog_version: 1,
          latest_catalog_title: 'CRM',
          latest_source_type: 'openapi',
          latest_imported_at: '2026-12-05T00:00:00Z',
          environments_count: 1,
          cases_count: 6,
          approved_cases_count: 6,
          needs_review_cases_count: 0,
          scenarios_count: 0,
          acceptance_runs_count: 1,
          last_acceptance_run_id: 'r-1',
          last_acceptance_verdict: 'passed',
          last_acceptance_status: 'completed',
          last_acceptance_at: '2026-12-05T00:00:00Z',
          target_urls_count: 2,
          unbound_targets_count: 0,
        },
      ],
      page: { limit: 100, offset: 0, total: 1 },
    })
    endpointMocks.engineList.mockResolvedValue({
      default: 'native',
      items: [{ id: 'native', available: true, version: '1.1.0', engine: 'native' }],
    })
    endpointMocks.getActiveAssistantRuns.mockResolvedValue({ items: [] })
    endpointMocks.getAssistantThread.mockResolvedValue({ messages: [] })
  })

  afterEach(() => {
    while (mounted.length) mounted.pop()?.unmount()
    vi.useRealTimers()
  })

  it('runs two-phase warmup once after first paint and gates remote getLLMModels on enabled+base_url', async () => {
    vi.useFakeTimers()
    const origRaf = window.requestAnimationFrame
    const origIdle = window.requestIdleCallback
    window.requestAnimationFrame = ((cb: FrameRequestCallback) =>
      setTimeout(() => cb(performance.now()), 16) as unknown as number) as typeof window.requestAnimationFrame
    ;(window as unknown as Record<string, unknown>).requestIdleCallback = undefined

    try {
      const store = useAppResourcesStore()
      store.warmupAfterFirstPaint()
      store.warmupAfterFirstPaint() // Idempotent second call must be ignored

      // Phase 1 fires after two rAF ticks (~32ms)
      await vi.advanceTimersByTimeAsync(40)
      await flushPromises()
      expect(endpointMocks.getLLMConfig).toHaveBeenCalledTimes(1)
      expect(wbMocks.listTestSkills).toHaveBeenCalledTimes(1)
      expect(endpointMocks.getKnowledgeStatus).toHaveBeenCalledTimes(1)
      // Phase 2 has not fired yet before idle timeout
      expect(endpointMocks.getLLMModels).toHaveBeenCalledTimes(0)

      // Phase 2 fires in idle slot (350ms fallback)
      await vi.advanceTimersByTimeAsync(400)
      await flushPromises()
      expect(endpointMocks.getLLMModels).toHaveBeenCalledTimes(1)
      expect(store.llmModels).toEqual(['deepseek-v4.1-flash', 'gpt-4o', 'qwen-max'])
      expect(store.llmModelsLoaded).toBe(true)
      expect(store.warmupCompleted).toBe(true)
    } finally {
      window.requestAnimationFrame = origRaf
      ;(window as unknown as Record<string, unknown>).requestIdleCallback = origIdle
    }
  })

  it('skips remote getLLMModels during warmup when LLM is disabled or base_url is missing', async () => {
    vi.useFakeTimers()
    const origRaf = window.requestAnimationFrame
    const origIdle = window.requestIdleCallback
    window.requestAnimationFrame = ((cb: FrameRequestCallback) =>
      setTimeout(() => cb(performance.now()), 16) as unknown as number) as typeof window.requestAnimationFrame
    ;(window as unknown as Record<string, unknown>).requestIdleCallback = undefined
    endpointMocks.getLLMConfig.mockResolvedValueOnce({
      enabled: false,
      provider: 'openai',
      base_url: null,
      model: 'gpt-4o',
      generation_model: null,
      timeout_seconds: 60,
      has_api_key: false,
    })

    try {
      const store = useAppResourcesStore()
      store.warmupAfterFirstPaint()
      await vi.advanceTimersByTimeAsync(500)
      await flushPromises()
      expect(endpointMocks.getLLMConfig).toHaveBeenCalledTimes(1)
      expect(endpointMocks.getLLMModels).toHaveBeenCalledTimes(0)
      expect(store.llmModelsLoaded).toBe(false)
    } finally {
      window.requestAnimationFrame = origRaf
      ;(window as unknown as Record<string, unknown>).requestIdleCallback = origIdle
    }
  })

  it('deduplicates concurrent model fetches, serves cached models in TaskChat & LlmSettingsCard, and invalidates on base_url change', async () => {
    let resolveModels!: (v: unknown) => void
    endpointMocks.getLLMModels.mockImplementationOnce(
      () =>
        new Promise(resolve => {
          resolveModels = resolve
        }),
    )

    const pinia = createPinia()
    setActivePinia(pinia)
    const store = useAppResourcesStore()
    await store.loadLLMConfig()

    // Two concurrent loadLLMModels calls must share one network request
    const p1 = store.loadLLMModels({ silent: true })
    const p2 = store.loadLLMModels({ silent: true })
    expect(endpointMocks.getLLMModels).toHaveBeenCalledTimes(1)
    resolveModels({ ok: true, models: ['deepseek-v4.1-flash', 'gpt-4o'], count: 2, message: 'ok' })
    const [m1, m2] = await Promise.all([p1, p2])
    expect(m1).toEqual(['deepseek-v4.1-flash', 'gpt-4o'])
    expect(m2).toEqual(['deepseek-v4.1-flash', 'gpt-4o'])

    // Mounting TaskChat + opening model menu hits cache with 0 extra network calls
    const chat = track(
      mount(TaskChat, {
        props: { scope: 'console', executionId: 'h-1' },
        global: { plugins: [pinia] },
      }),
    )
    await flushPromises()
    expect(endpointMocks.getLLMConfig).toHaveBeenCalledTimes(1)
    await chat.find('.model-choice').trigger('click')
    await flushPromises()
    expect(endpointMocks.getLLMModels).toHaveBeenCalledTimes(1)
    expect(chat.findAll('.model-option').map(b => b.text())).toEqual([
      'deepseek-v4.1-flash',
      'gpt-4o',
    ])

    // Explicit refresh button forces a fresh model + config fetch
    await chat.find('button[aria-label="刷新模型列表"]').trigger('click')
    await flushPromises()
    expect(endpointMocks.getLLMModels).toHaveBeenCalledTimes(2)
    const configCallsAfterRefresh = endpointMocks.getLLMConfig.mock.calls.length

    // Mounting LlmSettingsCard reuses cached config + cached model list with 0 extra network calls
    const llmCard = track(mount(LlmSettingsCard, { global: { plugins: [pinia] } }))
    await flushPromises()
    expect(endpointMocks.getLLMConfig).toHaveBeenCalledTimes(configCallsAfterRefresh)
    expect(llmCard.findAll('select option').map(o => o.text())).toContain('deepseek-v4.1-flash')

    // Changing base_url invalidates cached models
    store.setLLMConfig({
      enabled: true,
      provider: 'openai',
      base_url: 'https://new-provider.example.com/v1',
      model: 'gpt-4o',
      generation_model: null,
      timeout_seconds: 60,
      has_api_key: true,
    })
    expect(store.llmModelsLoaded).toBe(false)
    expect(store.llmModels).toEqual([])
  })

  it('reuses cached system skills, KB status, engines, and project overviews without redundant requests', async () => {
    const pinia = createPinia()
    setActivePinia(pinia)
    const store = useAppResourcesStore()

    await Promise.all([
      store.loadSystemSkills(),
      store.loadKnowledgeStatus(),
      store.loadProjectOverviews({ limit: 100 }),
    ])
    expect(wbMocks.listTestSkills).toHaveBeenCalledTimes(1)
    expect(endpointMocks.getKnowledgeStatus).toHaveBeenCalledTimes(1)
    expect(wbMocks.listProjectOverviews).toHaveBeenCalledTimes(1)

    // Mounting settings cards after warmup triggers 0 duplicate requests
    track(mount(TestSkillSettingsCard, { global: { plugins: [pinia] } }))
    track(mount(KnowledgeBaseSettings, { global: { plugins: [pinia] } }))
    await flushPromises()
    expect(wbMocks.listTestSkills).toHaveBeenCalledTimes(1)
    expect(endpointMocks.getKnowledgeStatus).toHaveBeenCalledTimes(1)

    // Second project overviews call within fresh SWR window hits cache
    const cachedProjects = await store.loadProjectOverviews({ limit: 80 })
    expect(cachedProjects).toHaveLength(1)
    expect(wbMocks.listProjectOverviews).toHaveBeenCalledTimes(1)
    store.removeProjectOverview('p-1')
    expect(store.projectOverviews).toHaveLength(0)

    // Engine ensureLoaded reuses already-loaded list without re-probing on EngineSettingsCard mount
    await useEngineSelection().refresh()
    const callsAfterFirst = endpointMocks.engineList.mock.calls.length
    track(mount(EngineSettingsCard, { global: { plugins: [pinia] } }))
    await flushPromises()
    expect(endpointMocks.engineList).toHaveBeenCalledTimes(callsAfterFirst)
  })
})
