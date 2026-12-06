import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { defineComponent, h, type PropType } from 'vue'
import { ApiError } from '@/api/client'
import type {
  AssistantRunBoundPayload,
  CaseLinkBlock,
  ModelProfile,
  ModelTestLiveFrame,
  ModelTestRunDetail,
} from '@/api/types'
import HistoryList, { type HistoryEntry } from '@/components/HistoryList.vue'
import TestSettingsFields from '@/components/TestSettingsFields.vue'
import TestWorkspace from '@/components/TestWorkspace.vue'
import UrlInput from '@/components/UrlInput.vue'
import { resetTestSettings } from '@/lib/testSettings'
import { useToastStore } from '@/stores/toasts'
import { useWorkbenchRunsStore } from '@/stores/workbenchRuns'
import HistoryView from '@/views/HistoryView.vue'
import ModelTestingView from '@/views/ModelTestingView.vue'

const routerMocks = vi.hoisted(() => ({
  push: vi.fn(),
  replace: vi.fn(),
  route: { query: {} as Record<string, string | string[] | undefined> },
}))

const endpointMocks = vi.hoisted(() => ({
  getLLMConfig: vi.fn(),
  discoverProviderModels: vi.fn(),
  probeProviderModels: vi.fn(),
  probeProviderModelsStream: vi.fn(),
  startModelTestRun: vi.fn(),
  followModelTestRun: vi.fn(),
  getActiveModelTestRuns: vi.fn(),
  listModelTestRuns: vi.fn(),
  getModelTestRun: vi.fn(),
  getModelTestSubCase: vi.fn(),
  cancelModelTestRun: vi.fn(),
  deleteModelTestRun: vi.fn(),
  clearModelTestRuns: vi.fn(),
  listConsoleHistory: vi.fn(),
  deleteConsoleHistory: vi.fn(),
  clearConsoleHistory: vi.fn(),
  listStreams: vi.fn(),
  readStream: vi.fn(),
  deleteStream: vi.fn(),
}))

const taskApiMocks = vi.hoisted(() => ({
  listTasks: vi.fn(),
  readTask: vi.fn(),
  deleteTask: vi.fn(),
}))

const wbApiMocks = vi.hoisted(() => ({
  listProjectOverviews: vi.fn(),
  listProjectTargets: vi.fn(),
  listAcceptanceRuns: vi.fn(),
  deleteProject: vi.fn(),
  deleteAcceptanceRun: vi.fn(),
  acceptanceReportUrl: (id: string) => `/api/acceptance-runs/${id}/report`,
}))

vi.mock('@/api/workbench', () => wbApiMocks)

vi.mock('vue-router', () => ({
  useRoute: () => routerMocks.route,
  useRouter: () => ({
    push: routerMocks.push,
    replace: routerMocks.replace,
  }),
}))

vi.mock('@/api/endpoints', () => ({
  ...endpointMocks,
}))

vi.mock('@/api/tasks', async importOriginal => {
  const actual = await importOriginal<typeof import('@/api/tasks')>()
  return {
    ...actual,
    ...taskApiMocks,
  }
})

function deferred<T = unknown>() {
  let resolve!: (value: T | PromiseLike<T>) => void
  let reject!: (reason?: unknown) => void
  const promise = new Promise<T>((yes, no) => {
    resolve = yes
    reject = no
  })
  return { promise, resolve, reject }
}

const TaskChatStub = defineComponent({
  name: 'TaskChat',
  props: {
    scope: { type: String, required: true },
    executionId: { type: String as PropType<string | null>, default: null },
    draftVersion: { type: Number, default: 0 },
    currentTest: { type: Object as PropType<Record<string, unknown> | null>, default: null },
    settings: { type: Object as PropType<Record<string, unknown> | null>, default: null },
    ephemeralApiKey: { type: String as PropType<string | null>, default: null },
    activeCaseId: { type: String as PropType<string | null>, default: null },
  },
  emits: ['busy', 'select-case', 'run-bound', 'run-completed'],
  setup(props) {
    return () =>
      h('div', {
        class: 'mock-task-chat',
        'data-scope': props.scope,
        'data-execution-id': props.executionId ?? '',
        'data-active-case-id': props.activeCaseId ?? '',
      })
  },
})

function sampleProfile(id: string, overrides: Partial<ModelProfile> = {}): ModelProfile {
  return {
    id,
    owned_by: 'openai',
    created: null,
    model_type: 'chat',
    type_source: 'inferred',
    availability: { status: 'available', source: 'probed', latency_ms: 185, detail: 'HTTP 200' },
    tool_calling: { status: 'supported', source: 'probed', latency_ms: 210, detail: 'tool_calls' },
    streaming: { status: 'supported', source: 'probed', latency_ms: 240, ttft_ms: 68, detail: 'SSE OK' },
    structured_output: { status: 'supported', source: 'probed', latency_ms: 190, detail: 'json_schema' },
    input_modalities: [
      { modality: 'text', status: 'supported', source: 'probed', detail: null },
      { modality: 'image', status: 'supported', source: 'probed', detail: '1x1 PNG' },
    ],
    output_modalities: [
      { modality: 'text', status: 'supported', source: 'probed', detail: null },
    ],
    raw_metadata: { id },
    ...overrides,
  }
}

function sampleRunDetail(id: string, overrides: Partial<ModelTestRunDetail> = {}): ModelTestRunDetail {
  const profile = sampleProfile('gpt-4o')
  return {
    id,
    title: 'AI 模型探测 · gpt-4o @ api.example.com（2 轮）',
    source: 'ai',
    badge: 'AI 测试',
    status: 'completed',
    error_message: null,
    base_url: 'https://api.example.com/v1',
    protocol: 'openai',
    resolved_protocol: 'openai',
    used_saved_key: false,
    has_custom_api_key: true,
    timeout_seconds: 20,
    concurrency: 4,
    checks: ['availability', 'tool_calling', 'streaming'],
    target_models: ['gpt-4o'],
    cooldown_ms: 500,
    total_rounds: 2,
    completed_rounds: 2,
    sub_case_count: 2,
    summary: {
      tested_count: 1,
      total_cases: 2,
      completed_cases: 2,
      available_count: 1,
      unavailable_count: 0,
      error_count: 0,
      tool_supported_count: 1,
      streaming_supported_count: 1,
      structured_output_supported_count: 1,
      vision_supported_count: 1,
      avg_latency_ms: 185,
      avg_ttft_ms: 68,
      completed_rounds: 2,
      total_rounds: 2,
      message: '共探测 1/1 个模型（2/2 轮，2/2 条用例），可用 1 个',
    },
    summary_text: '共探测 1/1 个模型（2/2 轮，2/2 条用例），可用 1 个',
    started_at: '2026-11-27T10:00:00Z',
    finished_at: '2026-11-27T10:00:05Z',
    created_at: '2026-11-27T10:00:00Z',
    updated_at: '2026-11-27T10:00:05Z',
    discover_meta: null,
    models_snapshot: [profile],
    rounds: [],
    sub_cases: [
      {
        case_id: 'r1:gpt-4o',
        round_index: 1,
        case_index: 0,
        label: '第 1 轮 · gpt-4o',
        model_id: 'gpt-4o',
        checks: ['availability', 'tool_calling', 'streaming'],
        status: 'available',
        latency_ms: 185,
        ttft_ms: 68,
        request_snapshot: {
          base_url: 'https://api.example.com/v1',
          protocol: 'openai',
          endpoint_path: '/chat/completions',
          model_id: 'gpt-4o',
          checks: ['availability', 'tool_calling', 'streaming'],
          timeout_seconds: 20,
          round_index: 1,
        },
        observation: { available: true, latency_ms: 185 },
        profile,
        created_at: '2026-11-27T10:00:01Z',
      },
    ],
    ...overrides,
  }
}

const mountedWrappers: VueWrapper[] = []

function mountModelTesting(pinia = createPinia()) {
  setActivePinia(pinia)
  const wrapper = mount(ModelTestingView, {
    global: {
      plugins: [pinia],
      stubs: {
        TaskChat: TaskChatStub,
        AppModal: true,
      },
    },
  })
  mountedWrappers.push(wrapper)
  return {
    wrapper,
    pinia,
    workbenchRuns: useWorkbenchRunsStore(pinia),
    toasts: useToastStore(pinia),
  }
}

function mountHistory(pinia = createPinia()) {
  setActivePinia(pinia)
  const wrapper = mount(HistoryView, {
    global: {
      plugins: [pinia],
      stubs: {
        AiMarkdown: true,
        TaskResultTree: true,
      },
    },
  })
  mountedWrappers.push(wrapper)
  return {
    wrapper,
    pinia,
    workbenchRuns: useWorkbenchRunsStore(pinia),
  }
}

beforeEach(() => {
  resetTestSettings()
  routerMocks.route.query = {}
  routerMocks.push.mockResolvedValue(undefined)
  routerMocks.replace.mockResolvedValue(undefined)

  endpointMocks.getLLMConfig.mockResolvedValue(null)
  endpointMocks.discoverProviderModels.mockResolvedValue({
    ok: true,
    base_url: 'https://api.example.com/v1',
    protocol: 'openai',
    resolved_protocol: 'openai',
    endpoint_path: '/models',
    status_code: 200,
    elapsed_ms: 50,
    total_count: 0,
    message: '已发现 0 个模型',
    models: [],
  })
  endpointMocks.probeProviderModels.mockRejectedValue(new Error('Unexpected probeProviderModels'))
  endpointMocks.probeProviderModelsStream.mockRejectedValue(new Error('Unexpected probeProviderModelsStream'))
  endpointMocks.startModelTestRun.mockRejectedValue(new Error('Unexpected startModelTestRun'))
  endpointMocks.followModelTestRun.mockRejectedValue(new Error('Unexpected followModelTestRun'))
  endpointMocks.getActiveModelTestRuns.mockResolvedValue({ items: [] })
  endpointMocks.listModelTestRuns.mockResolvedValue({
    items: [],
    page: { limit: 50, offset: 0, total: 0 },
  })
  endpointMocks.getModelTestRun.mockRejectedValue(new Error('Unexpected getModelTestRun'))
  endpointMocks.getModelTestSubCase.mockRejectedValue(new Error('Unexpected getModelTestSubCase'))
  endpointMocks.cancelModelTestRun.mockRejectedValue(new Error('Unexpected cancelModelTestRun'))
  endpointMocks.deleteModelTestRun.mockResolvedValue(null)
  endpointMocks.clearModelTestRuns.mockResolvedValue(null)
  endpointMocks.listConsoleHistory.mockResolvedValue({ items: [] })
  endpointMocks.deleteConsoleHistory.mockResolvedValue(null)
  endpointMocks.clearConsoleHistory.mockResolvedValue(null)
  endpointMocks.listStreams.mockResolvedValue({ items: [] })
  endpointMocks.readStream.mockRejectedValue(new Error('Unexpected readStream'))
  endpointMocks.deleteStream.mockResolvedValue(null)

  taskApiMocks.listTasks.mockResolvedValue({ items: [] })
  taskApiMocks.readTask.mockRejectedValue(new Error('Unexpected readTask'))
  taskApiMocks.deleteTask.mockResolvedValue(null)
})

afterEach(() => {
  while (mountedWrappers.length > 0) {
    mountedWrappers.pop()?.unmount()
  }
})

describe('model-testing-workbench', () => {
  it('ModelTestingView mounts inside TestWorkspace(results-max=1400) with HistoryList, collapsed settings, TaskChat(model_testing) and never cancels runs on unmount', async () => {
    const liveGate = deferred<ModelTestLiveFrame>()
    let observerSignal: AbortSignal | undefined
    endpointMocks.followModelTestRun.mockImplementation((_runId: string, signal?: AbortSignal) => {
      observerSignal = signal
      return liveGate.promise
    })

    const { wrapper } = mountModelTesting()
    await flushPromises()

    expect(wrapper.findComponent(TestWorkspace).props('resultsMax')).toBe(1400)
    expect(wrapper.findComponent(HistoryList).exists()).toBe(true)
    expect(wrapper.findComponent(TaskChatStub).props('scope')).toBe('model_testing')

    const checksDetails = wrapper.find('[data-testid="probe-checks-panel"]')
    expect(checksDetails.exists()).toBe(true)
    expect(checksDetails.attributes('open')).toBeUndefined()
    expect(checksDetails.find('summary').text()).toContain('探测项')

    const statsStrip = wrapper.find('[data-testid="model-stats-strip"]')
    expect(statsStrip.exists()).toBe(true)
    expect(statsStrip.findAll('.stat-cell')).toHaveLength(5)

    const settingsDetails = wrapper.find('details.settings-panel')
    expect(settingsDetails.exists()).toBe(true)
    expect(settingsDetails.attributes('open')).toBeUndefined()
    expect(settingsDetails.find('summary').text()).toBe('设置')
    expect(settingsDetails.findComponent(TestSettingsFields).props('group')).toBe('model_testing')

    // Behavioral unmount invariant: active run observer aborts locally, NEVER calls cancelModelTestRun
    wrapper.findComponent(TaskChatStub).vm.$emit('run-bound', {
      scope: 'model_testing',
      history_id: 'mt-unmount-guard',
      previous_history_id: null,
      badge: 'AI 测试',
      title: '切页保活探测',
      forked: false,
    } satisfies AssistantRunBoundPayload)
    await flushPromises()

    wrapper.unmount()
    liveGate.reject(new DOMException('Aborted', 'AbortError'))
    await flushPromises()
    expect(observerSignal?.aborted).toBe(true)
    expect(endpointMocks.cancelModelTestRun).not.toHaveBeenCalled()
  })

  it('modelTestingWorkbench store preserves form, memory-only apiKey, discovered models and replay state across route switches without touching localStorage', async () => {
    const storePath = resolve(__dirname, '../src/stores/modelTestingWorkbench.ts')
    const storeSource = readFileSync(storePath, 'utf8')
    const storeCodeWithoutComments = storeSource
      .replace(/\/\*[\s\S]*?\*\//g, '')
      .replace(/\/\/[^\n]*/g, '')
    expect(storeCodeWithoutComments).not.toMatch(/localStorage|sessionStorage/)

    const sharedPinia = createPinia()
    const claudeProfile = sampleProfile('claude-sonnet-4-5')
    endpointMocks.discoverProviderModels.mockResolvedValue({
      ok: true,
      base_url: 'https://proxy.example.com/v1',
      protocol: 'anthropic',
      resolved_protocol: 'anthropic',
      endpoint_path: '/v1/models',
      status_code: 200,
      elapsed_ms: 40,
      total_count: 1,
      message: '已发现 1 个模型',
      models: [claudeProfile],
    })

    const first = mountModelTesting(sharedPinia)
    await flushPromises()

    first.wrapper.findComponent(UrlInput).vm.$emit('update:modelValue', 'https://')
    first.wrapper.findComponent(UrlInput).vm.$emit('update:address', 'proxy.example.com/v1')
    await first.wrapper.find('.key-input-wrap input').setValue('sk-ephemeral-memory-only-secret')
    await first.wrapper.find('select[aria-label="接口协议"]').setValue('anthropic')

    // Click 「拉取模型列表」 and select the discovered model
    const discoverBtn = first.wrapper.findAll('.config-actions .action-btn')[0]
    await discoverBtn.trigger('click')
    await flushPromises()
    await first.wrapper.find('input[aria-label="选择 claude-sonnet-4-5"]').trigger('change')
    await flushPromises()

    // Context snapshot NEVER leaks raw apiKey, while ephemeral prop carries it in memory
    const chatProps = first.wrapper.findComponent(TaskChatStub).props() as {
      currentTest: { config: { has_custom_api_key: boolean } }
      ephemeralApiKey: string | null
    }
    expect(JSON.stringify(chatProps.currentTest)).not.toContain('sk-ephemeral-memory-only-secret')
    expect(chatProps.currentTest.config.has_custom_api_key).toBe(true)
    expect(chatProps.ephemeralApiKey).toBe('sk-ephemeral-memory-only-secret')

    // Simulate route switch (unmount -> remount)
    first.wrapper.unmount()

    // Verify localStorage NEVER contains the apiKey
    const dumpedStorage = Array.from({ length: window.localStorage.length }, (_, idx) => {
      const key = window.localStorage.key(idx)
      return key ? `${key}=${window.localStorage.getItem(key)}` : ''
    }).join('\n')
    expect(dumpedStorage).not.toContain('sk-ephemeral-memory-only-secret')

    const second = mountModelTesting(sharedPinia)
    await flushPromises()

    expect(second.wrapper.findComponent(UrlInput).props('modelValue')).toBe('https://')
    expect(second.wrapper.findComponent(UrlInput).props('address')).toBe('proxy.example.com/v1')
    expect((second.wrapper.find('.key-input-wrap input').element as HTMLInputElement).value).toBe(
      'sk-ephemeral-memory-only-secret',
    )
    expect((second.wrapper.find('select[aria-label="接口协议"]').element as HTMLSelectElement).value).toBe(
      'anthropic',
    )
    const restoredCheckbox = second.wrapper.find('input[aria-label="选择 claude-sonnet-4-5"]')
    expect(restoredCheckbox.exists()).toBe(true)
    expect((restoredCheckbox.element as HTMLInputElement).checked).toBe(true)
  })

  it('ModelTestingView runs persistent probes via startModelTestRun + followModelTestRun, survives unmount without cancelling, auto-reconnects on mount, and cancels only on explicit stopProbing', async () => {
    const sharedPinia = createPinia()
    const startedPayloads: Array<Record<string, unknown>> = []
    const cancelledIds: string[] = []
    const followCalls: Array<{ runId: string; signal?: AbortSignal }> = []
    const firstGate = deferred<ModelTestLiveFrame>()
    let firstSignal: AbortSignal | undefined
    const secondGate = deferred<ModelTestLiveFrame>()
    let secondOnFrame!: (frame: ModelTestLiveFrame) => void

    const untestedGpt = sampleProfile('gpt-4o', {
      availability: { status: 'untested', source: 'untested', latency_ms: null, detail: null },
    })
    const runInitial = sampleRunDetail('run-live-1', {
      source: 'manual',
      badge: null,
      status: 'running',
      total_rounds: 1,
      completed_rounds: 0,
      sub_cases: [],
    })

    endpointMocks.listModelTestRuns.mockResolvedValue({
      items: [runInitial],
      page: { limit: 50, offset: 0, total: 1 },
    })
    endpointMocks.discoverProviderModels.mockResolvedValue({
      ok: true,
      base_url: 'https://api.example.com/v1',
      protocol: 'openai',
      resolved_protocol: 'openai',
      endpoint_path: '/models',
      status_code: 200,
      elapsed_ms: 25,
      total_count: 1,
      message: '已发现 1 个模型',
      models: [untestedGpt],
    })
    endpointMocks.startModelTestRun.mockImplementation(async (body: Record<string, unknown>) => {
      startedPayloads.push(body)
      return runInitial
    })
    endpointMocks.followModelTestRun.mockImplementation(
      (
        runId: string,
        signal: AbortSignal | undefined,
        onFrame: (frame: ModelTestLiveFrame) => void,
      ) => {
        followCalls.push({ runId, signal })
        if (followCalls.length === 1) {
          firstSignal = signal
          onFrame({
            type: 'progress',
            run_id: runId,
            title: runInitial.title,
            source: 'manual',
            badge: null,
            status: 'running',
            stage: 'executing',
            base_url: runInitial.base_url,
            protocol: 'openai',
            resolved_protocol: 'openai',
            current_round: 1,
            total_rounds: 1,
            completed_rounds: 0,
            cooldown_ms: 500,
            cooldown_remaining_ms: null,
            current_models: ['gpt-4o'],
            completed_cases: 0,
            total_cases: 1,
            models_snapshot: [untestedGpt],
            new_sub_cases: [],
            summary: null,
            summary_text: null,
            error_message: null,
          })
          return firstGate.promise
        }
        secondOnFrame = onFrame
        return secondGate.promise
      },
    )
    endpointMocks.getActiveModelTestRuns.mockResolvedValue({ items: [] })
    endpointMocks.cancelModelTestRun.mockImplementation(async (id: string) => {
      cancelledIds.push(id)
      return { ...runInitial, status: 'cancelled' }
    })

    const page1 = mountModelTesting(sharedPinia)
    await flushPromises()

    page1.wrapper.findComponent(UrlInput).vm.$emit('update:address', 'https://api.example.com/v1')
    await flushPromises()
    await page1.wrapper.findAll('.config-actions .action-btn')[0].trigger('click')
    await flushPromises()
    await page1.wrapper.find('input[aria-label="选择 gpt-4o"]').trigger('change')
    await flushPromises()

    // Click 「开始探测（1）」
    await page1.wrapper.findAll('.config-actions .action-btn')[1].trigger('click')
    await flushPromises()

    expect(startedPayloads).toHaveLength(1)
    expect(startedPayloads[0].cooldown_ms).toBe(500)
    expect(page1.workbenchRuns.activeRunId.model_testing).toBe('run-live-1')
    expect(page1.wrapper.text()).toContain('停止探测')

    // Unmount (route switch) MUST NOT cancel backend run; only aborts local observer
    page1.wrapper.unmount()
    firstGate.reject(new DOMException('Aborted', 'AbortError'))
    await flushPromises()

    expect(firstSignal?.aborted).toBe(true)
    expect(cancelledIds).toEqual([])
    expect(page1.workbenchRuns.activeRunId.model_testing).toBe('run-live-1')

    // Remount auto-reconnects to active run and reflects cooling_down stage
    endpointMocks.getActiveModelTestRuns.mockResolvedValue({
      items: [
        {
          id: 'run-live-1',
          title: runInitial.title,
          source: 'manual',
          badge: null,
          status: 'running',
          stage: 'cooling_down',
          base_url: runInitial.base_url,
          protocol: 'openai',
          resolved_protocol: 'openai',
          target_models: ['gpt-4o'],
          checks: ['availability', 'tool_calling'],
          current_round: 1,
          total_rounds: 2,
          completed_rounds: 1,
          cooldown_ms: 500,
          cooldown_remaining_ms: 300,
          current_models: [],
          completed_cases: 1,
          total_cases: 2,
          started_at: '2026-11-27T10:00:00Z',
          created_at: '2026-11-27T10:00:00Z',
        },
      ],
    })

    const page2 = mountModelTesting(sharedPinia)
    await flushPromises()

    expect(followCalls).toHaveLength(2)
    expect(followCalls[1].runId).toBe('run-live-1')
    expect(page2.wrapper.text()).toContain('轮间冷却中')

    secondOnFrame({
      type: 'cooling_down',
      run_id: 'run-live-1',
      title: runInitial.title,
      source: 'manual',
      badge: null,
      status: 'running',
      stage: 'cooling_down',
      base_url: runInitial.base_url,
      protocol: 'openai',
      resolved_protocol: 'openai',
      current_round: 1,
      total_rounds: 2,
      completed_rounds: 1,
      cooldown_ms: 500,
      cooldown_remaining_ms: 200,
      current_models: [],
      completed_cases: 1,
      total_cases: 2,
      models_snapshot: [sampleProfile('gpt-4o')],
      new_sub_cases: [],
      summary: null,
      summary_text: null,
      error_message: null,
    })
    await flushPromises()
    expect(page2.wrapper.text()).toContain('轮间冷却中')

    // Explicit stop button calls cancelModelTestRun
    const stopBtn = page2.wrapper.find('.config-actions .btn-danger')
    expect(stopBtn.exists()).toBe(true)
    await stopBtn.trigger('click')
    await flushPromises()

    expect(cancelledIds).toEqual(['run-live-1'])
    expect(page2.workbenchRuns.activeRunId.model_testing).toBeNull()
  })

  it('ModelTestingView supports @run-bound live reattach, @select-case readonly replay lock, 再次测试 unlock+draftVersion++, and 409 delete protection', async () => {
    const aiRun = sampleRunDetail('ai-run-42')
    const followed: string[] = []
    let subCaseRequested: { runId: string; caseId: string } | null = null

    endpointMocks.listModelTestRuns.mockResolvedValue({
      items: [aiRun],
      page: { limit: 50, offset: 0, total: 1 },
    })
    endpointMocks.getModelTestRun.mockResolvedValue(aiRun)
    endpointMocks.getModelTestSubCase.mockImplementation(async (runId: string, caseId: string) => {
      subCaseRequested = { runId, caseId }
      return aiRun.sub_cases[0]
    })
    endpointMocks.followModelTestRun.mockImplementation(
      async (
        runId: string,
        _signal: AbortSignal | undefined,
        onFrame: (frame: ModelTestLiveFrame) => void,
      ) => {
        followed.push(runId)
        const done: ModelTestLiveFrame = {
          type: 'done',
          run_id: runId,
          title: aiRun.title,
          source: 'ai',
          badge: 'AI 测试',
          status: 'completed',
          stage: 'finished',
          base_url: aiRun.base_url,
          protocol: 'openai',
          resolved_protocol: 'openai',
          current_round: 2,
          total_rounds: 2,
          completed_rounds: 2,
          cooldown_ms: 500,
          cooldown_remaining_ms: null,
          current_models: [],
          completed_cases: 2,
          total_cases: 2,
          models_snapshot: aiRun.models_snapshot,
          new_sub_cases: aiRun.sub_cases,
          summary: aiRun.summary,
          summary_text: aiRun.summary_text,
          error_message: null,
          run: aiRun,
        }
        onFrame(done)
        return done
      },
    )
    endpointMocks.deleteModelTestRun.mockRejectedValue(
      new ApiError(409, 'model_test_run_active', 'Run is active'),
    )
    endpointMocks.discoverProviderModels.mockRejectedValue(
      new Error('discover must not execute in readonly replay'),
    )
    endpointMocks.startModelTestRun.mockRejectedValue(
      new Error('startModelTestRun must not execute in readonly replay'),
    )

    const { wrapper, workbenchRuns, toasts } = mountModelTesting()
    await flushPromises()

    // @run-bound refreshes history and attaches live observer
    wrapper.findComponent(TaskChatStub).vm.$emit('run-bound', {
      scope: 'model_testing',
      history_id: 'ai-run-42',
      previous_history_id: null,
      badge: 'AI 测试',
      title: aiRun.title,
      forked: false,
    } satisfies AssistantRunBoundPayload)
    await flushPromises()

    expect(followed).toEqual(['ai-run-42'])
    expect(wrapper.findComponent(HistoryList).props('activeId')).toBe('ai-run-42')
    const historyEntries = wrapper.findComponent(HistoryList).props('items') as HistoryEntry[]
    expect(historyEntries[0].badges?.[0].label).toBe('AI 测试')

    wrapper.findComponent(TaskChatStub).vm.$emit('run-completed', {
      scope: 'model_testing',
      historyId: 'ai-run-42',
    })
    await flushPromises()
    expect(wrapper.find('input[aria-label="选择 gpt-4o"]').exists()).toBe(true)

    // @select-case enters read-only replay lock mode
    wrapper.findComponent(TaskChatStub).vm.$emit('select-case', {
      type: 'case_link',
      scope: 'model_testing',
      history_id: 'ai-run-42',
      case_id: 'r1:gpt-4o',
      round: 1,
      label: '第 1 轮 · gpt-4o',
      status: 'available',
      tone: 'success',
    } satisfies CaseLinkBlock)
    await flushPromises()

    expect(workbenchRuns.readonlyReplay.model_testing?.caseId).toBe('r1:gpt-4o')
    expect(wrapper.find('.replay-banner').exists()).toBe(true)
    expect(wrapper.text()).toContain('只读回放')
    expect(wrapper.text()).toContain('再次测试')
    expect(wrapper.text()).toContain('子用例回放快照')

    // Controls are disabled and blocked while in read-only replay
    const actionButtons = wrapper.findAll('.config-actions .action-btn')
    expect(actionButtons[0].attributes('disabled')).toBeDefined()
    expect(actionButtons[1].attributes('disabled')).toBeDefined()
    await actionButtons[0].trigger('click')
    await actionButtons[1].trigger('click')
    await flushPromises()
    expect(endpointMocks.discoverProviderModels).not.toHaveBeenCalled()
    expect(endpointMocks.startModelTestRun).not.toHaveBeenCalled()

    // Explicit 「再次测试」 unlocks controls, clears activeHistoryId/results, and bumps draftVersion++
    const prevDraftVersion = wrapper.findComponent(TaskChatStub).props('draftVersion') as number
    await wrapper.find('.replay-banner button.btn-accent').trigger('click')
    await flushPromises()

    expect(wrapper.find('.replay-banner').exists()).toBe(false)
    expect(wrapper.findComponent(HistoryList).props('activeId')).toBeNull()
    expect(wrapper.find('input[aria-label="选择 gpt-4o"]').exists()).toBe(false)
    expect(wrapper.findComponent(TaskChatStub).props('draftVersion')).toBe(prevDraftVersion + 1)
    expect(workbenchRuns.readonlyReplay.model_testing).toBeNull()
    expect(wrapper.findComponent(UrlInput).props('address')).toBe('https://api.example.com/v1')

    // 409 active delete shows graceful warning toast
    const onDelete = wrapper.findComponent(HistoryList).props('onDelete') as ((id: string) => void) | null
    expect(typeof onDelete).toBe('function')
    onDelete!('ai-run-42')
    await flushPromises()
    expect(toasts.items.at(-1)?.tone).toBe('warning')
    expect(toasts.items.at(-1)?.title).toMatch(/无法删除运行中的任务/)

    // Switching to another run's case fetches via getModelTestSubCase
    wrapper.findComponent(TaskChatStub).vm.$emit('select-case', {
      type: 'case_link',
      scope: 'model_testing',
      history_id: 'other-run-99',
      case_id: 'r1:gpt-4o',
      round: 1,
      label: '第 1 轮 · gpt-4o',
      status: 'available',
      tone: 'success',
    } satisfies CaseLinkBlock)
    await flushPromises()
    expect(subCaseRequested).toEqual({ runId: 'other-run-99', caseId: 'r1:gpt-4o' })
  })

  it('HistoryView renders all 4 tabs including 大模型测试, displays AI badges across all 4 tabs, and opens model test in workbench', async () => {
    const modelDetail = sampleRunDetail('mt-1')
    const deleted: string[] = []
    let clearedModels = 0

    endpointMocks.listConsoleHistory.mockResolvedValue({
      items: [
        {
          id: 'h-ai',
          method: 'POST',
          url: 'http://127.0.0.1:8080/api/orders',
          title: 'AI 订单边界测试',
          source: 'ai',
          badge: 'AI 测试',
          request_headers: {},
          body_mode: 'json',
          body_preview: null,
          ok: true,
          status_code: 200,
          elapsed_ms: 42,
          error_kind: null,
          error_message: null,
          response_headers: {},
          response_preview: '{}',
          response_bytes: 2,
          created_at: '2026-11-27T10:00:00Z',
        },
      ],
    })
    endpointMocks.listStreams.mockResolvedValue({
      items: [
        {
          id: 's-ai',
          kind: 'websocket',
          url: 'ws://127.0.0.1:8080/ws',
          title: 'AI 心跳压测',
          source: 'ai',
          badge: null,
          request_headers: {},
          status: 'closed',
          stop_reason: 'client_stopped',
          error_kind: null,
          error_message: null,
          http_status: 101,
          content_type: null,
          subprotocol: null,
          close_code: 1000,
          close_reason: null,
          event_count: 4,
          byte_count: 120,
          sent_count: 2,
          truncated_count: 0,
          settings: {},
          opened_at: '2026-11-27T10:00:00Z',
          closed_at: '2026-11-27T10:00:02Z',
          created_at: '2026-11-27T10:00:00Z',
        },
      ],
    })
    wbApiMocks.listProjectOverviews.mockResolvedValue({
      items: [
        {
          id: 'proj-wb-1',
          name: '工作台保存项目',
          description: '电商多节点项目',
          created_at: '2026-12-04T10:00:00Z',
          endpoint_count: 3,
          pending_endpoints_count: 0,
          latest_catalog_version: 1,
          latest_catalog_title: '电商 API',
          latest_source_type: 'openapi',
          latest_imported_at: '2026-12-04T10:00:00Z',
          environments_count: 1,
          target_urls_count: 2,
          unbound_targets_count: 0,
          cases_count: 3,
          approved_cases_count: 3,
          needs_review_cases_count: 0,
          scenarios_count: 0,
          acceptance_runs_count: 1,
          last_acceptance_run_id: 'run-1',
          last_acceptance_verdict: 'passed',
          last_acceptance_status: 'completed',
          last_acceptance_at: '2026-12-04T10:05:00Z',
        },
      ],
      page: { limit: 100, offset: 0, total: 1 },
    })
    wbApiMocks.listProjectTargets.mockResolvedValue([])
    wbApiMocks.listAcceptanceRuns.mockResolvedValue([])
    endpointMocks.listModelTestRuns.mockResolvedValue({
      items: [modelDetail],
      page: { limit: 60, offset: 0, total: 1 },
    })
    endpointMocks.getModelTestRun.mockResolvedValue(modelDetail)
    endpointMocks.deleteModelTestRun.mockImplementation(async (id: string) => {
      deleted.push(id)
      return null
    })
    endpointMocks.clearModelTestRuns.mockImplementation(async () => {
      clearedModels++
      return null
    })

    const { wrapper, workbenchRuns } = mountHistory()
    await flushPromises()

    // Verify 4 tabs (智能群测 removed, 项目列表 added) and AI badge on HTTP tab
    const tabs = wrapper.findAll('.tabs .tab')
    expect(tabs.map(t => t.text())).toEqual([
      'HTTP 请求 1',
      '长连接会话 1',
      '项目列表 1',
      '大模型测试 1',
    ])
    expect(wrapper.find('.ai-badge').text()).toBe('AI 测试')

    // Verify HTTP tab has 「在接口测试页打开」 button
    await wrapper.find('.list .row').trigger('click')
    await flushPromises()
    const openHttpBtn = wrapper.find('[data-testid="btn-open-http-page"]')
    expect(openHttpBtn.exists()).toBe(true)
    expect(openHttpBtn.text()).toContain('在接口测试页打开')
    await openHttpBtn.trigger('click')
    expect(workbenchRuns.activeHistoryId.console).toBe('h-ai')
    expect(routerMocks.push).toHaveBeenCalledWith({
      path: '/request',
      query: { historyId: 'h-ai' },
    })

    // Verify AI badge and 「在长连接测试页打开」 button on Stream tab
    await tabs[1].trigger('click')
    expect(wrapper.find('.ai-badge').text()).toBe('AI 测试')
    await wrapper.find('.list .row').trigger('click')
    await flushPromises()
    const openStreamBtn = wrapper.find('[data-testid="btn-open-stream-page"]')
    expect(openStreamBtn.exists()).toBe(true)
    expect(openStreamBtn.text()).toContain('在长连接测试页打开')
    await openStreamBtn.trigger('click')
    expect(workbenchRuns.activeHistoryId.websocket).toBe('s-ai')
    expect(routerMocks.push).toHaveBeenCalledWith({
      path: '/long-connection',
      query: { historyId: 's-ai' },
    })

    // Verify 项目列表 tab shows workbench saved project and opens it in workbench
    await tabs[2].trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('工作台保存项目')
    await wrapper.find('.list .row').trigger('click')
    await flushPromises()
    await wrapper.find('[data-testid="btn-open-project-workbench"]').trigger('click')
    expect(routerMocks.push).toHaveBeenCalledWith({ path: '/projects/proj-wb-1' })

    // Verify 4th tab 大模型测试: filter, detail, AI badge, and open in workbench
    await tabs[3].trigger('click')
    expect(wrapper.findAll('.list .row')).toHaveLength(1)

    await wrapper.find('input.filter-input').setValue('gpt-4o')
    expect(wrapper.findAll('.list .row')).toHaveLength(1)

    await wrapper.find('select.filter-status').setValue('error')
    expect(wrapper.findAll('.list .row')).toHaveLength(0)

    await wrapper.find('select.filter-status').setValue('completed')
    expect(wrapper.findAll('.list .row')).toHaveLength(1)

    await wrapper.find('.list .row').trigger('click')
    await flushPromises()

    expect(wrapper.find('.detail').text()).toContain('在大模型测试页打开')
    expect(wrapper.find('.detail').text()).toContain('gpt-4o')
    expect(wrapper.find('.detail').text()).toContain('TTFT 68ms')
    expect(wrapper.find('.ai-badge').text()).toBe('AI 测试')

    // Click 「在大模型测试页打开」
    const openBtn = wrapper.find('[data-testid="btn-open-model-testing-page"]')
    expect(openBtn.exists()).toBe(true)
    expect(openBtn.text()).toContain('在大模型测试页打开')
    await openBtn.trigger('click')
    expect(workbenchRuns.activeHistoryId.model_testing).toBe('mt-1')
    expect(routerMocks.push).toHaveBeenCalledWith({
      path: '/model-testing',
      query: { historyId: 'mt-1' },
    })

    // Delete single record
    await wrapper.find('button[aria-label="删除这条记录"]').trigger('click')
    await flushPromises()
    expect(deleted).toEqual(['mt-1'])
    expect(wrapper.findAll('.list .row')).toHaveLength(0)

    // Reload list and test Clear All
    const refreshBtn = wrapper.findAll('.page-actions button').find(btn => btn.text() === '刷新')
    await refreshBtn!.trigger('click')
    await flushPromises()
    expect(wrapper.findAll('.list .row')).toHaveLength(1)

    const clearBtn = wrapper.find('.page-actions .btn-danger')
    await clearBtn.trigger('click')
    await flushPromises()
    expect(clearedModels).toBe(1)
    expect(wrapper.findAll('.list .row')).toHaveLength(0)
  })
})
