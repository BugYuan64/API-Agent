import fs from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import { createPinia, setActivePinia } from 'pinia'
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, test, vi } from 'vitest'
import { nextTick } from 'vue'
import { ApiError } from '@/api/client'
import type {
  ConsoleHistory,
  ConsoleSseEvent,
  ModelProfile,
  StreamEvent,
  StreamHistory,
  StreamSession,
} from '@/api/types'

const endpointControl = vi.hoisted(() => ({
  probeProviderModelsStream: undefined as undefined | ((...args: any[]) => Promise<any>),
}))

const apiMocks = vi.hoisted(() => ({
  sendConsoleRequest: vi.fn(),
  listConsoleHistory: vi.fn(),
  readConsoleHistory: vi.fn(),
  deleteConsoleHistory: vi.fn(),
  clearConsoleHistory: vi.fn(),
  startStream: vi.fn(),
  stopStream: vi.fn(),
  readStream: vi.fn(),
  readStreamInputs: vi.fn(),
  sendStreamMessage: vi.fn(),
  listStreams: vi.fn(),
  deleteStream: vi.fn(),
  getLLMConfig: vi.fn(),
  updateLLMConfig: vi.fn(),
  getLLMModels: vi.fn(),
  selectLLMModel: vi.fn(),
  pingLLM: vi.fn(),
  engineList: vi.fn(),
  discoverProviderModels: vi.fn(),
  probeProviderModels: vi.fn(),
  getKnowledgeStatus: vi.fn(),
  updateKnowledgeConfig: vi.fn(),
  buildKnowledgeIndex: vi.fn(),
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
  useRoute: () => ({ query: {}, meta: {} }),
  useRouter: () => ({ push: vi.fn(async () => {}), replace: vi.fn(async () => {}) }),
}))

vi.mock('@/api/endpoints', () => ({
  // Legacy fallback paths are exercised by omitting persistent run/assistant APIs
  startConsoleRun: undefined,
  followConsoleRun: undefined,
  cancelConsoleRun: undefined,
  getActiveConsoleRuns: undefined,
  getConsoleSubCase: undefined,
  startAssistantRun: undefined,
  followAssistantRun: undefined,
  cancelAssistantRun: undefined,
  getAssistantThread: undefined,
  getActiveAssistantRuns: undefined,
  migrateAssistantThread: undefined,
  startModelTestRun: undefined,
  followModelTestRun: undefined,
  cancelModelTestRun: undefined,
  getActiveModelTestRuns: undefined,
  listModelTestRuns: undefined,
  getModelTestRun: undefined,
  getModelTestSubCase: undefined,
  deleteModelTestRun: undefined,
  clearModelTestRuns: undefined,
  getActiveStreams: undefined,
  followStreamSuite: undefined,
  cancelStreamSuite: undefined,
  listStreamSubCases: undefined,
  getStreamSubCase: undefined,
  // Active mocks
  sendConsoleRequest: apiMocks.sendConsoleRequest,
  listConsoleHistory: apiMocks.listConsoleHistory,
  readConsoleHistory: apiMocks.readConsoleHistory,
  deleteConsoleHistory: apiMocks.deleteConsoleHistory,
  clearConsoleHistory: apiMocks.clearConsoleHistory,
  startStream: apiMocks.startStream,
  stopStream: apiMocks.stopStream,
  readStream: apiMocks.readStream,
  readStreamInputs: apiMocks.readStreamInputs,
  sendStreamMessage: apiMocks.sendStreamMessage,
  listStreams: apiMocks.listStreams,
  deleteStream: apiMocks.deleteStream,
  getLLMConfig: apiMocks.getLLMConfig,
  updateLLMConfig: apiMocks.updateLLMConfig,
  getLLMModels: apiMocks.getLLMModels,
  selectLLMModel: apiMocks.selectLLMModel,
  pingLLM: apiMocks.pingLLM,
  engineList: apiMocks.engineList,
  discoverProviderModels: apiMocks.discoverProviderModels,
  probeProviderModels: apiMocks.probeProviderModels,
  get probeProviderModelsStream() {
    return endpointControl.probeProviderModelsStream
  },
  getKnowledgeStatus: apiMocks.getKnowledgeStatus,
  updateKnowledgeConfig: apiMocks.updateKnowledgeConfig,
  buildKnowledgeIndex: apiMocks.buildKnowledgeIndex,
}))

import AiMarkdown from '@/components/AiMarkdown.vue'
import AppModal from '@/components/AppModal.vue'
import AssistantAvatar from '@/components/AssistantAvatar.vue'
import KnowledgeBaseSettings from '@/components/KnowledgeBaseSettings.vue'
import ModelPicker from '@/components/ModelPicker.vue'
import TaskChat from '@/components/TaskChat.vue'
import TestSettingsFields from '@/components/TestSettingsFields.vue'
import TestWorkspace from '@/components/TestWorkspace.vue'
import UrlInput from '@/components/UrlInput.vue'
import { buildConsoleTestContext } from '@/lib/assistantContext'
import { chatTranscriptKey, removeTestChat } from '@/lib/chatHistory'
import { countCaseOutcomes } from '@/lib/results'
import {
  consoleSettings,
  resetTestSettings,
  webSocketSettings,
  type TestSettingsGroup,
} from '@/lib/testSettings'
import { joinTargetUrl, normalizeUrlPrefix, urlSuffix } from '@/lib/urlPrefixes'
import { useStreamWorkbenchStore } from '@/stores/streamWorkbench'
import { useToastStore } from '@/stores/toasts'
import HistoryView from '@/views/HistoryView.vue'
import LongConnection from '@/views/LongConnection.vue'
import ModelTestingView from '@/views/ModelTestingView.vue'
import RequestConsole from '@/views/RequestConsole.vue'
import SettingsView from '@/views/SettingsView.vue'

const __dirname = path.dirname(fileURLToPath(import.meta.url))
const mounted: VueWrapper[] = []

function trackMount<T extends VueWrapper>(wrapper: T): T {
  mounted.push(wrapper)
  return wrapper
}

function deferred<T = any>() {
  let resolve!: (value: T | PromiseLike<T>) => void
  let reject!: (reason?: unknown) => void
  const promise = new Promise<T>((yes, no) => {
    resolve = yes
    reject = no
  })
  return { promise, resolve, reject }
}

function reloadTestSettingsFromStorage() {
  const evt = new Event('storage') as Event & { key: string | null; storageArea: Storage }
  Object.defineProperties(evt, {
    key: { value: null },
    storageArea: { value: window.localStorage },
  })
  window.dispatchEvent(evt)
}

function makeStreamSession(overrides: Partial<StreamSession> = {}): StreamSession {
  return {
    id: 'session',
    kind: 'websocket',
    url: 'ws://127.0.0.1:8010/ws',
    status: 'closed',
    finished: true,
    stop_reason: null,
    error_kind: null,
    error_message: null,
    http_status: null,
    content_type: null,
    subprotocol: null,
    close_code: null,
    close_reason: null,
    event_count: 0,
    byte_count: 0,
    sent_count: 0,
    truncated_count: 0,
    opened_at: null,
    closed_at: null,
    ...overrides,
  }
}

function makeStreamHistory(overrides: Partial<StreamHistory> = {}): StreamHistory {
  return {
    id: 'session',
    kind: 'websocket',
    url: 'ws://127.0.0.1:8010/ws',
    request_headers: {},
    status: 'closed',
    stop_reason: null,
    error_kind: null,
    error_message: null,
    http_status: null,
    content_type: null,
    subprotocol: null,
    close_code: null,
    close_reason: null,
    event_count: 0,
    byte_count: 0,
    sent_count: 0,
    truncated_count: 0,
    settings: {},
    opened_at: null,
    closed_at: null,
    created_at: '2026-11-22T00:00:00Z',
    ...overrides,
  }
}

function makeConsoleHistory(overrides: Partial<ConsoleHistory> = {}): ConsoleHistory {
  return {
    id: 'h1',
    project_id: null,
    method: 'GET',
    url: 'http://127.0.0.1:8010/health',
    request_headers: {},
    body_mode: 'none',
    body_preview: null,
    ok: true,
    status_code: 200,
    response_headers: {},
    response_preview: '',
    response_bytes: 0,
    elapsed_ms: 10,
    error_kind: null,
    error_message: null,
    created_at: '2026-11-22T00:00:00Z',
    ...overrides,
  }
}

function makeModelEntry(id: string): ModelProfile {
  return {
    id,
    owned_by: 'acme',
    created: null,
    model_type: 'chat',
    type_source: 'inferred',
    availability: { status: 'untested', source: 'untested', latency_ms: null, detail: null },
    tool_calling: { status: 'untested', source: 'untested', latency_ms: null, detail: null },
    streaming: { status: 'untested', source: 'untested', latency_ms: null, ttft_ms: null, detail: null },
    structured_output: { status: 'untested', source: 'untested', latency_ms: null, detail: null },
    input_modalities: [{ modality: 'text', status: 'inferred', source: 'inferred', detail: null }],
    output_modalities: [{ modality: 'text', status: 'inferred', source: 'inferred', detail: null }],
    raw_metadata: {},
  }
}

function findButton(wrapper: VueWrapper, label: string) {
  const btn = wrapper.findAll('button').find((el) => el.text().includes(label))
  expect(btn, `expected button containing "${label}"`).toBeDefined()
  return btn!
}

beforeEach(() => {
  setActivePinia(createPinia())
  resetTestSettings()
  endpointControl.probeProviderModelsStream = undefined
  for (const mockFn of Object.values(apiMocks)) mockFn.mockReset()

  apiMocks.sendConsoleRequest.mockResolvedValue({
    ok: true,
    request: { method: 'GET', url: 'http://127.0.0.1:8010/health' },
    response: null,
    error_kind: null,
    error_message: null,
    elapsed_ms: 10,
  })
  apiMocks.listConsoleHistory.mockResolvedValue({ items: [] })
  apiMocks.readConsoleHistory.mockImplementation(async (id: string) => makeConsoleHistory({ id }))
  apiMocks.deleteConsoleHistory.mockResolvedValue(null)
  apiMocks.clearConsoleHistory.mockResolvedValue(null)

  apiMocks.startStream.mockResolvedValue(makeStreamSession())
  apiMocks.stopStream.mockResolvedValue(makeStreamSession({ finished: true, stop_reason: 'client_stopped' }))
  apiMocks.readStream.mockResolvedValue({
    session: makeStreamSession(),
    events: [],
    next_cursor: 0,
    has_more: false,
    finished: true,
  })
  apiMocks.readStreamInputs.mockResolvedValue({
    url: 'ws://127.0.0.1:8010/ws',
    request_headers: {},
    subprotocols: [],
    scheduled_messages: [],
  })
  apiMocks.sendStreamMessage.mockResolvedValue(makeStreamSession({ status: 'open', finished: false }))
  apiMocks.listStreams.mockResolvedValue({ items: [] })
  apiMocks.deleteStream.mockResolvedValue(null)

  apiMocks.getLLMConfig.mockResolvedValue({
    enabled: true,
    provider: 'openai',
    base_url: 'https://api.example/v1',
    model: 'gpt-4o',
    generation_model: null,
    timeout_seconds: 60,
    has_api_key: true,
  })
  apiMocks.updateLLMConfig.mockImplementation(async (body: Record<string, unknown>) => ({
    enabled: Boolean(body.enabled),
    provider: 'openai',
    base_url: body.base_url ?? null,
    model: String(body.model ?? 'gpt-4o'),
    generation_model: (body.generation_model as string | null | undefined) ?? null,
    timeout_seconds: Number(body.timeout_seconds ?? 60),
    has_api_key: true,
  }))
  apiMocks.getLLMModels.mockResolvedValue({ ok: true, count: 0, models: [] })
  apiMocks.selectLLMModel.mockImplementation(async (model: string) => ({ model }))
  apiMocks.pingLLM.mockResolvedValue({ ok: true, latency_ms: 10, message: 'ok' })
  apiMocks.engineList.mockResolvedValue({ items: [], default: 'native' })
  apiMocks.discoverProviderModels.mockResolvedValue({
    ok: true,
    base_url: 'https://provider.example.com/v1',
    http_status: 200,
    latency_ms: 100,
    count: 0,
    message: 'ok',
    models: [],
  })
  apiMocks.probeProviderModels.mockResolvedValue({
    ok: true,
    base_url: 'https://provider.example.com/v1',
    tested_count: 0,
    available_count: 0,
    tool_supported_count: 0,
    message: 'done',
    results: [],
  })
  apiMocks.getKnowledgeStatus.mockResolvedValue({
    status: 'unconfigured',
    configured: false,
    ready: false,
    retrieval_mode: 'lexical_fallback',
    corpus_hash: 'abc123',
    chunk_count: 0,
    vector_count: 0,
    embedding_model: null,
    embedding_dimensions: null,
    built_at: null,
    last_error: null,
    config: {
      enabled: true,
      use_llm_endpoint: true,
      base_url: null,
      effective_base_url: 'http://127.0.0.1:11434/v1',
      model: '',
      dimensions: null,
      top_k: 4,
      timeout_seconds: 30,
      has_api_key: false,
      has_effective_api_key: false,
    },
    documents: [],
  })
  apiMocks.updateKnowledgeConfig.mockResolvedValue(null)
  apiMocks.buildKnowledgeIndex.mockResolvedValue(null)

})

afterEach(() => {
  while (mounted.length) {
    mounted.pop()?.unmount()
  }
})

describe('workflow regressions', () => {
  test('previously linked test chats remain readable and can be removed with the test', () => {
    window.localStorage.setItem('api-agent.chat.console.chat-one', '[{"role":"user","content":"你好"}]')
    window.localStorage.setItem('api-agent.chat-execution.console.request-one', 'chat-one')
    window.localStorage.setItem('api-agent.chat.console.chat-only', '[]')

    expect(chatTranscriptKey('console', 'request-one')).toBe('api-agent.chat.console.chat-one')
    removeTestChat('console', 'request-one')
    expect(window.localStorage.getItem('api-agent.chat-execution.console.request-one')).toBeNull()
    expect(window.localStorage.getItem('api-agent.chat.console.chat-one')).toBeNull()
    expect(window.localStorage.getItem('api-agent.chat.console.chat-only')).toBe('[]')
  })

  test('console clears previous success while waiting and keeps browser timeout outside target results', async () => {
    const pinia = createPinia()
    setActivePinia(pinia)
    apiMocks.sendConsoleRequest.mockResolvedValueOnce({
      ok: true,
      elapsed_ms: 12,
      request: { method: 'GET', url: 'http://127.0.0.1:8010/health' },
      response: {
        status: 200,
        reason: 'OK',
        headers: {},
        body: 'healthy',
        body_bytes: 7,
        body_truncated: false,
        body_encoding: null,
        elapsed_ms: 12,
        redirects: [],
      },
      error_kind: null,
      error_message: null,
    })

    const wrapper = trackMount(
      mount(RequestConsole, { global: { plugins: [pinia], stubs: { TaskChat: true } } }),
    )
    await flushPromises()

    await findButton(wrapper, '发送').trigger('click')
    await flushPromises()
    expect(wrapper.find('.response-stats').text()).toContain('200')

    const pending = deferred()
    apiMocks.sendConsoleRequest.mockReturnValueOnce(pending.promise)
    await findButton(wrapper, '发送').trigger('click')
    await nextTick()
    expect(wrapper.find('.response-stats').text()).toContain('正在等待响应')
    expect(wrapper.find('.raw-response').exists()).toBe(false)

    pending.reject(new ApiError(0, 'client_timeout', 'timeout'))
    await flushPromises()
    expect(wrapper.find('.raw-response').exists()).toBe(false)
    const errText = wrapper.find('.response-error').text()
    expect(errText).toContain('BROWSER_TIMEOUT')
    expect(errText).not.toContain('管理接口 HTTP')
  })

  test('the console keeps the response split and SSE events across stream completion', async () => {
    const pinia = createPinia()
    setActivePinia(pinia)
    const final = deferred()
    let notify!: (frame: { type: 'sse_start' } | { type: 'sse_event'; event: ConsoleSseEvent }) => void
    apiMocks.sendConsoleRequest.mockImplementation((_request: unknown, onProgress: typeof notify) => {
      notify = onProgress
      return final.promise
    })

    const wrapper = trackMount(
      mount(RequestConsole, { global: { plugins: [pinia], stubs: { TaskChat: true } } }),
    )
    await flushPromises()

    const responseSplit = /class="response-split"[\s\S]*class="response-content code-block scroll-y"[\s\S]*class="response-headers"/
    expect(wrapper.html()).toMatch(responseSplit)
    expect(wrapper.find('.response-headers').text()).toContain('暂无响应头')

    await findButton(wrapper, '请求头').trigger('click')
    await findButton(wrapper, '发送').trigger('click')

    notify({ type: 'sse_start' })
    await nextTick()
    expect(wrapper.html()).toMatch(responseSplit)
    expect(wrapper.find('.response-stats').text()).toContain('正在接收 SSE · 0 个事件')
    expect(wrapper.find('.response-headers').text()).toContain('等待响应头')

    notify({ type: 'sse_event', event: { event: 'message', data: '首条数据' } })
    await nextTick()
    expect(wrapper.find('.response-stats').text()).toContain('正在接收 SSE · 1 个事件')
    expect(wrapper.find('.sse-events').text()).toContain('首条数据')

    notify({ type: 'sse_event', event: { event: 'message', data: '第二条数据' } })
    await nextTick()
    expect(wrapper.find('.response-stats').text()).toContain('正在接收 SSE · 2 个事件')
    expect(wrapper.find('.sse-events').text()).toContain('首条数据')
    expect(wrapper.find('.sse-events').text()).toContain('第二条数据')
    expect(wrapper.find('.response-stats').text()).not.toContain('200')

    final.resolve({
      ok: true,
      elapsed_ms: 100,
      request: { method: 'GET', url: 'http://127.0.0.1:8010/health' },
      response: {
        status: 200,
        reason: 'OK',
        body: 'data: 首条数据\n\ndata: 第二条数据\n\n',
        body_bytes: 44,
        body_truncated: true,
        body_encoding: null,
        elapsed_ms: 100,
        headers: { 'content-type': ['text/event-stream'] },
        redirects: [],
        sse: {
          events: ['首条数据', '第二条数据'].map((data) => ({ event: 'message', data })),
          stop_reason: 'observation_complete',
        },
      },
      error_kind: null,
      error_message: null,
    })
    await flushPromises()

    expect(wrapper.html()).toMatch(responseSplit)
    expect(wrapper.find('.sse-events').text()).toContain('首条数据')
    expect(wrapper.find('.sse-events').text()).toContain('第二条数据')
    expect(wrapper.find('.response-headers').text()).toContain('text/event-stream')
    expect(wrapper.find('.raw-response').exists()).toBe(false)
    expect(wrapper.find('.response-headers').text()).not.toContain('等待响应头')
    expect(findButton(wrapper, '请求头').classes()).toContain('tab-active')
  })

  test('clearing the console during SSE hides late events and still refreshes saved history', async () => {
    const pinia = createPinia()
    setActivePinia(pinia)
    const final = deferred()
    let notify!: (frame: { type: 'sse_event'; event: ConsoleSseEvent }) => void
    let signal!: AbortSignal
    const record = makeConsoleHistory({
      id: 'saved',
      method: 'GET',
      url: 'http://127.0.0.1:9100/sse',
      ok: true,
      response_preview: 'saved response',
    })
    apiMocks.sendConsoleRequest.mockImplementation(
      (_input: unknown, onProgress: typeof notify, requestSignal: AbortSignal) => {
        notify = onProgress
        signal = requestSignal
        return final.promise
      },
    )
    apiMocks.listConsoleHistory.mockResolvedValue({ items: [record] })
    apiMocks.readConsoleHistory.mockResolvedValue(record)

    const wrapper = trackMount(
      mount(RequestConsole, { global: { plugins: [pinia], stubs: { TaskChat: true } } }),
    )
    await flushPromises()

    await findButton(wrapper, '发送').trigger('click')
    notify({ type: 'sse_event', event: { event: 'message', data: 'first' } })
    await nextTick()

    await wrapper.find('button[title="清除当前响应显示"]').trigger('click')
    notify({ type: 'sse_event', event: { event: 'message', data: 'late' } })
    await nextTick()

    expect(signal.aborted).toBe(false)
    expect(wrapper.find('.sse-events').exists()).toBe(false)

    final.resolve({
      ok: true,
      request: { method: 'GET', url: record.url },
      response: null,
      elapsed_ms: 10,
      error_kind: null,
      error_message: null,
    })
    await flushPromises()

    expect(wrapper.find('.raw-response').exists()).toBe(false)
    expect(wrapper.find('.response-empty').exists()).toBe(true)
    const historyItems = wrapper.findAll('.history-item')
    expect(historyItems).toHaveLength(1)

    await historyItems[0].trigger('click')
    await flushPromises()
    expect(wrapper.find('.raw-response').text()).toBe('saved response')
  })

  test('console settings apply to different requests and survive reopening the page', async () => {
    const initial = { timeoutMs: 60000, sseDurationMs: 30000, sseMaxEvents: 1000, followRedirects: true }
    window.localStorage.setItem('api-agent.console.settings', JSON.stringify(initial))
    reloadTestSettingsFromStorage()

    const requests: any[] = []
    const historicalUrl = 'http://127.0.0.1:9000/old'
    const oldRecord = makeConsoleHistory({ id: 'old', method: 'GET', url: historicalUrl, ok: true })
    apiMocks.sendConsoleRequest.mockImplementation(async (request: unknown) => {
      requests.push(request)
      return { ok: true, request: { method: 'GET', url: '' }, response: null, elapsed_ms: 5, error_kind: null, error_message: null }
    })
    apiMocks.listConsoleHistory.mockResolvedValue({ items: [oldRecord] })
    apiMocks.readConsoleHistory.mockResolvedValue(oldRecord)

    const payloadSettings = ({ timeout_ms, sse_duration_ms, sse_max_events, follow_redirects }: any) => [
      timeout_ms,
      sse_duration_ms,
      sse_max_events,
      follow_redirects,
    ]

    const pinia1 = createPinia()
    setActivePinia(pinia1)
    const page = trackMount(
      mount(RequestConsole, { global: { plugins: [pinia1], stubs: { TaskChat: true } } }),
    )
    await flushPromises()
    await findButton(page, '发送').trigger('click')
    await flushPromises()
    expect(payloadSettings(requests[0])).toEqual([60000, 30000, 1000, true])

    Object.assign(consoleSettings, { timeoutMs: 40000, sseDurationMs: 20000, sseMaxEvents: 600, followRedirects: false })
    await page.find('.history-item').trigger('click')
    await flushPromises()
    await findButton(page, '发送').trigger('click')
    await flushPromises()
    expect(requests[1].url).toBe(historicalUrl)
    expect(payloadSettings(requests[1])).toEqual([40000, 20000, 600, false])
    page.unmount()

    const pinia2 = createPinia()
    setActivePinia(pinia2)
    reloadTestSettingsFromStorage()
    const reopened = trackMount(
      mount(RequestConsole, { global: { plugins: [pinia2], stubs: { TaskChat: true } } }),
    )
    await flushPromises()
    await findButton(reopened, '发送').trigger('click')
    await flushPromises()
    expect(requests[2].url).not.toBe(historicalUrl)
    expect(payloadSettings(requests[2])).toEqual([40000, 20000, 600, false])
  })

  test('WebSocket settings start collapsed and carry their values into new sessions', async () => {
    window.localStorage.setItem('api-agent.websocket.send-interval-ms', '1200')
    reloadTestSettingsFromStorage()

    const sessions: any[] = []
    const finishedSession = makeStreamSession({ id: 'session', finished: true })
    apiMocks.startStream.mockImplementation(async (request: unknown) => {
      sessions.push(request)
      return finishedSession
    })
    apiMocks.listStreams.mockResolvedValue({ items: [makeStreamHistory({ id: 'old' })] })
    apiMocks.readStream.mockResolvedValue({
      session: { ...finishedSession, id: 'old' },
      events: [],
      next_cursor: 0,
      has_more: false,
      finished: true,
    })

    const pinia1 = createPinia()
    setActivePinia(pinia1)
    const page = trackMount(
      mount(LongConnection, { global: { plugins: [pinia1], stubs: { TaskChat: true } } }),
    )
    await flushPromises()

    await findButton(page, '开始连接').trigger('click')
    await flushPromises()
    expect(sessions[0].send_interval_ms).toBe(1200)

    const detailsEl = page.find('details.connection-settings').element as HTMLDetailsElement
    expect(detailsEl.open).toBe(false)
    expect(page.find('details.connection-settings > summary').text()).toBe('设置')

    Object.assign(webSocketSettings, {
      sendIntervalMs: 0,
      maxEvents: 350,
      connectTimeoutMs: 8000,
      maxDurationMs: 45000,
      pingIntervalMs: 0,
    })
    await page.find('.history-item').trigger('click')
    await flushPromises()
    await page.find('input[aria-label="长连接地址"]').setValue('ws://127.0.0.1:9000/other')
    await findButton(page, '开始连接').trigger('click')
    await flushPromises()
    page.unmount()

    const pinia2 = createPinia()
    setActivePinia(pinia2)
    reloadTestSettingsFromStorage()
    const reopened = trackMount(
      mount(LongConnection, { global: { plugins: [pinia2], stubs: { TaskChat: true } } }),
    )
    await flushPromises()
    await findButton(reopened, '开始连接').trigger('click')
    await flushPromises()

    expect(sessions[0].url).not.toBe(sessions[1].url)
    const payloadSettings = ({ send_interval_ms, max_events, connect_timeout_ms, max_duration_ms, ping_interval_ms }: any) => [
      send_interval_ms,
      max_events,
      connect_timeout_ms,
      max_duration_ms,
      ping_interval_ms,
    ]
    expect(sessions.map(payloadSettings)).toEqual([
      [1200, 200, 60000, 900000, 20000],
      [0, 350, 8000, 45000, 0],
      [0, 350, 8000, 45000, 0],
    ])
  })

  test('settings edits clamp to the nearest boundary and report the correction', async () => {
    const cases: Array<[TestSettingsGroup, string, string, number, number]> = [
      ['console', '超时（毫秒）', 'timeoutMs', 100, 60000],
      ['websocket', '发送间隔（毫秒）', 'sendIntervalMs', 0, 60000],
      ['task', '任务总时长（秒）', 'wallTimeSeconds', 10, 3600],
    ]
    for (const [group, labelText, key, min, max] of cases) {
      const pinia = createPinia()
      setActivePinia(pinia)
      const toastStore = useToastStore(pinia)
      const wrapper = trackMount(
        mount(TestSettingsFields, {
          props: { group },
          global: { plugins: [pinia] },
        }),
      )
      const fieldLabel = wrapper.findAll('label.number-field').find((el) => el.text().includes(labelText))
      expect(fieldLabel).toBeDefined()
      const inputWrapper = fieldLabel!.find('input')
      const inputEl = inputWrapper.element as HTMLInputElement

      for (const [raw, expected] of [
        [min - 1, min],
        [max + 1, max],
      ]) {
        inputEl.value = String(raw)
        await inputWrapper.trigger('change')
        expect(inputEl.value).toBe(String(expected))
        expect(JSON.parse(window.localStorage.getItem('api-agent.test-settings') ?? '{}')[group][key]).toBe(expected)
        expect(toastStore.items.at(-1)?.title).toMatch(/超出范围/)
      }
      wrapper.unmount()
    }
  })

  test('shared AI Markdown renders streamed sections and escapes model HTML', async () => {
    const initialText = '## 概览\n- **重点**与`示例`\n\n```json\n{"ok": true}'
    const wrapper = trackMount(mount(AiMarkdown, { props: { text: initialText } }))

    expect(wrapper.find('h3').text()).toBe('概览')
    expect(wrapper.find('ul strong').text()).toBe('重点')
    expect(wrapper.find('ul code').text()).toBe('示例')
    expect(wrapper.find('pre code').text()).toBe('{"ok": true}')

    await wrapper.setProps({ text: `${initialText}\n\`\`\`\n<img src="fixture">` })
    expect(wrapper.html()).toContain('&lt;img')
    expect(wrapper.find('img').exists()).toBe(false)
  })

  test('protocol and host prefixes can be completed in the address field', () => {
    expect(normalizeUrlPrefix('WS://')).toBe('ws://')
    expect(joinTargetUrl('http://', '127.0.0.1:8002/api')).toBe('http://127.0.0.1:8002/api')
    expect(joinTargetUrl('http://', '')).toBe('')
    expect(joinTargetUrl('http://', 'http://127.0.0.1')).toBe('')
    expect(joinTargetUrl('http://127.0.0.1', ':8002/api')).toBe('http://127.0.0.1:8002/api')
    expect(joinTargetUrl('ws://[::1]', ':9000/events')).toBe('ws://[::1]:9000/events')
    expect(joinTargetUrl('http://127.0.0.1:8002', ':9000/api')).toBe('')
    expect(joinTargetUrl('http://127.0.0.1', ':65536/api')).toBe('')
    expect(urlSuffix('http://127.0.0.1:8002/api', 'http://127.0.0.1')).toBe(':8002/api')
    expect(urlSuffix('127.0.0.1:8002/api', 'http://127.0.0.1', 'http://')).toBe(':8002/api')
    expect(urlSuffix(':8002/api', 'http://', 'http://127.0.0.1')).toBe('127.0.0.1:8002/api')
  })

  test('clearing a WebSocket timeline retains its live cursor and cancels stale replay display', async () => {
    const live = makeStreamSession({ id: 'live', status: 'open', finished: false, event_count: 4 })
    const saved = makeStreamSession({ id: 'saved', status: 'closed', finished: true, event_count: 1 })
    const savedHistory = makeStreamHistory({ id: 'saved', status: 'closed', event_count: 1 })
    const lateReplay = deferred()

    let savedReads = 0
    apiMocks.listStreams.mockResolvedValue({ items: [savedHistory] })
    apiMocks.readStream.mockImplementation((id: string) => {
      if (id === 'live') {
        return new Promise(() => {})
      }
      savedReads++
      if (savedReads === 1) {
        return Promise.resolve({
          session: saved,
          events: [{ sequence: 1, direction: 'in', kind: 'text', data: 'replayed', data_bytes: 8, truncated: false, elapsed_ms: 5 }],
          next_cursor: 1,
          has_more: false,
          finished: true,
        })
      }
      if (savedReads === 2) {
        return lateReplay.promise
      }
      return Promise.resolve({
        session: saved,
        events: [{ sequence: 1, direction: 'in', kind: 'text', data: 'replayed-again', data_bytes: 14, truncated: false, elapsed_ms: 5 }],
        next_cursor: 1,
        has_more: false,
        finished: true,
      })
    })

    const pinia = createPinia()
    setActivePinia(pinia)
    const streamStore = useStreamWorkbenchStore(pinia)
    streamStore.saveSnapshot({
      url: 'ws://127.0.0.1:8010/ws',
      subprotocols: '',
      scheduled: '',
      urlPrefix: '',
      headerRows: [{ name: '', value: '' }],
      outgoing: '',
      filter: 'all',
      autoScroll: true,
      activeHistoryId: 'live',
      activeSessionId: 'live',
      activeSuiteId: null,
      suiteStatus: null,
      session: live,
      events: [{ session_id: 'live', sequence: 4, direction: 'in', kind: 'text', event_name: null, data: 'live-msg', data_bytes: 8, truncated: false, elapsed_ms: 10 }],
      cursor: 4,
      collapsedSequences: [],
      subCases: [],
      subCasesHistoryId: null,
      readonlyReplay: null,
      draftVersion: 0,
    })

    const wrapper = trackMount(
      mount(LongConnection, { global: { plugins: [pinia], stubs: { TaskChat: true } } }),
    )
    await flushPromises()

    // Clear during live session: retains session and cursor = 4, clears displayed events
    await wrapper.find('button[title="清除当前时间线显示"]').trigger('click')
    await nextTick()
    expect(wrapper.find('.stage-foot').text()).toContain('live')
    expect(wrapper.find('.stage-foot').text()).toContain('4 / 4 已加载')
    expect(wrapper.findAll('.event')).toHaveLength(0)

    // Replay saved record once so finished session is displayed, then trigger slow replay and clear mid-flight
    await wrapper.find('.history-item').trigger('click')
    await flushPromises()
    expect(wrapper.findAll('.event')).toHaveLength(1)

    await wrapper.find('.history-item').trigger('click')
    await nextTick()
    await wrapper.find('button[title="清除当前时间线显示"]').trigger('click')
    lateReplay.resolve({
      session: saved,
      events: [{ sequence: 1, direction: 'in', kind: 'text', data: 'stale', data_bytes: 5, truncated: false, elapsed_ms: 5 }],
      next_cursor: 1,
      has_more: false,
      finished: true,
    })
    await flushPromises()
    expect(wrapper.find('.stage-foot').exists()).toBe(false)
    expect(wrapper.findAll('.event')).toHaveLength(0)

    // Replaying again succeeds cleanly
    await wrapper.find('.history-item').trigger('click')
    await flushPromises()
    expect(wrapper.findAll('.event')).toHaveLength(1)
    expect(wrapper.find('.event-seq').text()).toBe('#1')
  })

  test('settings defaults to enabled, validates timeout, and only sends generation_model when active or clearing', async () => {
    const payloads: any[] = []
    apiMocks.updateLLMConfig.mockImplementation(async (body: Record<string, unknown>) => {
      payloads.push(JSON.parse(JSON.stringify(body)))
      return {
        enabled: Boolean(body.enabled),
        provider: 'openai',
        base_url: body.base_url ?? null,
        model: String(body.model ?? 'gpt-4o'),
        generation_model: (body.generation_model as string | null | undefined) ?? null,
        timeout_seconds: Number(body.timeout_seconds ?? 60),
        has_api_key: true,
      }
    })

    const pinia = createPinia()
    setActivePinia(pinia)
    const toastStore = useToastStore(pinia)
    const wrapper = trackMount(
      mount(SettingsView, {
        global: {
          plugins: [pinia],
          stubs: {
            Teleport: true,
            ThemePaletteSettings: true,
            KnowledgeBaseSettings: true,
            TestSettingsFields: true,
          },
        },
      }),
    )

    // Defaults to enabled before load completes
    const enabledToggle = wrapper.find('label[title="切换启用状态"] input[type="checkbox"]')
    expect((enabledToggle.element as HTMLInputElement).checked).toBe(true)
    await flushPromises()

    const timeoutInput = wrapper.find('input[type="number"][min="1"][max="600"]')
    await timeoutInput.setValue('')
    await findButton(wrapper, '保存模型配置').trigger('click')
    await flushPromises()
    expect(payloads).toHaveLength(0)
    expect(toastStore.items.at(-1)?.title).toMatch(/超时时间/)

    await timeoutInput.setValue('90')
    await findButton(wrapper, '保存模型配置').trigger('click')
    await flushPromises()
    expect('generation_model' in payloads[0]).toBe(false)
    expect(payloads[0].enabled).toBe(true)

    const genSwitch = wrapper.find('input[role="switch"]')
    await genSwitch.setValue(true)
    const genPickerInput = wrapper.findAllComponents(ModelPicker)[1].find('input')
    await genPickerInput.setValue('gen-model')
    await findButton(wrapper, '保存模型配置').trigger('click')
    await flushPromises()
    expect(payloads[1].generation_model).toBe('gen-model')

    await genSwitch.setValue(false)
    await findButton(wrapper, '保存模型配置').trigger('click')
    await flushPromises()
    expect(payloads[2].generation_model).toBeNull()
  })

  test('refreshing or mounting TaskChat with persisted history automatically snaps output to the bottom', async () => {
    window.localStorage.setItem(
      'api-agent.chat.console.exec-reload-1',
      JSON.stringify([
        { role: 'user', content: '旧消息 1' },
        { role: 'assistant', content: '旧回复 1' },
        { role: 'user', content: '最新消息 2' },
        { role: 'assistant', content: '最新回复 2' },
      ]),
    )

    const wrapper = trackMount(
      mount(TaskChat, {
        props: { scope: 'console', executionId: 'exec-reload-1' },
      }),
    )
    const outputEl = wrapper.find('.ai-output').element as HTMLElement

    let currentScrollHeight = 900
    let currentScrollTop = 0
    Object.defineProperties(outputEl, {
      clientHeight: { configurable: true, get: () => 200 },
      scrollHeight: { configurable: true, get: () => currentScrollHeight },
      scrollTop: {
        configurable: true,
        get: () => currentScrollTop,
        set: (value: number) => {
          currentScrollTop = Math.max(0, Math.min(value, Math.max(0, currentScrollHeight - 200)))
        },
      },
    })

    await flushPromises()
    await nextTick()
    expect(outputEl.scrollTop).toBe(700)

    // Each assistant turn renders a mini copy button at the bottom; user turns do not
    const copyButtons = wrapper.findAll('[data-testid="btn-copy-turn"]')
    expect(copyButtons).toHaveLength(2)
    const writeText = vi.fn().mockResolvedValue(undefined)
    Object.defineProperty(navigator, 'clipboard', {
      configurable: true,
      value: { writeText },
    })
    await copyButtons[1].trigger('click')
    await flushPromises()
    expect(writeText).toHaveBeenCalledWith('最新回复 2')
    expect(copyButtons[1].text()).toContain('已复制')
    expect(copyButtons[0].text()).toContain('复制')
    expect(copyButtons[0].text()).not.toContain('已复制')
  })

  test('deleting an active WebSocket session stops polling and resets live state', async () => {
    const pending = deferred()
    let pollSignal!: AbortSignal
    apiMocks.startStream.mockResolvedValue(makeStreamSession({ id: 'ws-live', status: 'open', finished: false }))
    apiMocks.readStream.mockImplementation((_id: string, _after: number, _wait: number, signal: AbortSignal) => {
      pollSignal = signal
      return pending.promise
    })
    apiMocks.listStreams.mockResolvedValue({
      items: [makeStreamHistory({ id: 'ws-live', url: 'ws://127.0.0.1:9100/ws', status: 'open', event_count: 1 })],
    })
    apiMocks.deleteStream.mockResolvedValue(null)

    const pinia = createPinia()
    setActivePinia(pinia)
    const wrapper = trackMount(
      mount(LongConnection, { global: { plugins: [pinia], stubs: { TaskChat: true } } }),
    )
    await flushPromises()

    await findButton(wrapper, '开始连接').trigger('click')
    await flushPromises()
    expect(wrapper.find('.stage-foot').text()).toContain('ws-live')

    await wrapper.find('.history-delete').trigger('click')
    await flushPromises()

    expect(pollSignal.aborted).toBe(true)
    expect(wrapper.find('.stage-foot').exists()).toBe(false)
    expect(wrapper.findAll('.event')).toHaveLength(0)

    pending.resolve({
      session: makeStreamSession({ id: 'ws-live', finished: true }),
      events: [{ sequence: 1, direction: 'in', kind: 'text', data: 'late', data_bytes: 4, truncated: false, elapsed_ms: 1 }],
      next_cursor: 1,
      has_more: false,
      finished: true,
    })
    await flushPromises()
    expect(wrapper.find('.stage-foot').exists()).toBe(false)
  })

  test('history view filters records by URL/keyword and status across tabs and resets status on tab switch', async () => {
    apiMocks.listConsoleHistory.mockResolvedValue({
      items: [
        makeConsoleHistory({ id: 'h1', method: 'GET', url: 'http://127.0.0.1:8010/health', ok: true, status_code: 200 }),
        makeConsoleHistory({ id: 'h2', method: 'POST', url: 'http://127.0.0.1:8010/api/login', ok: true, status_code: 401 }),
        makeConsoleHistory({ id: 'h3', method: 'GET', url: 'http://127.0.0.1:9100/sse', ok: true, status_code: 200, response_headers: { 'content-type': ['text/event-stream'] } }),
        makeConsoleHistory({ id: 'h4', method: 'GET', url: 'http://127.0.0.1:9100/down', ok: false, status_code: null, error_kind: 'request_timeout' }),
      ],
    })
    apiMocks.listStreams.mockResolvedValue({
      items: [
        makeStreamHistory({ id: 's1', url: 'ws://127.0.0.1:9100/ws', status: 'closed', stop_reason: 'client_stopped' }),
        makeStreamHistory({ id: 's2', url: 'ws://127.0.0.1:9100/reject', status: 'error', stop_reason: 'handshake_rejected' }),
        makeStreamHistory({ id: 's3', url: 'ws://127.0.0.1:9100/live', status: 'connecting', stop_reason: null }),
      ],
    })
    wbApiMocks.listProjectOverviews.mockResolvedValue({
      items: [
        {
          id: 'p1',
          name: 'CRM 冒烟项目',
          description: '8088 服务',
          created_at: '2026-12-04T10:00:00Z',
          endpoint_count: 3,
          pending_endpoints_count: 0,
          latest_catalog_version: 1,
          latest_catalog_title: 'CRM',
          latest_source_type: 'openapi',
          latest_imported_at: null,
          environments_count: 1,
          target_urls_count: 1,
          unbound_targets_count: 0,
          cases_count: 3,
          approved_cases_count: 3,
          needs_review_cases_count: 0,
          scenarios_count: 0,
          acceptance_runs_count: 1,
          last_acceptance_run_id: null,
          last_acceptance_verdict: 'passed',
          last_acceptance_status: 'completed',
          last_acceptance_at: null,
        },
        {
          id: 'p2',
          name: '订单测试 9100',
          description: '9100 节点',
          created_at: '2026-12-04T10:00:00Z',
          endpoint_count: 2,
          pending_endpoints_count: 0,
          latest_catalog_version: 1,
          latest_catalog_title: 'Orders',
          latest_source_type: 'openapi',
          latest_imported_at: null,
          environments_count: 1,
          target_urls_count: 2,
          unbound_targets_count: 0,
          cases_count: 2,
          approved_cases_count: 2,
          needs_review_cases_count: 0,
          scenarios_count: 0,
          acceptance_runs_count: 1,
          last_acceptance_run_id: null,
          last_acceptance_verdict: 'failed',
          last_acceptance_status: 'completed',
          last_acceptance_at: null,
        },
        {
          id: 'p3',
          name: '空白回归 9100',
          description: '未测试',
          created_at: '2026-12-04T10:00:00Z',
          endpoint_count: 0,
          pending_endpoints_count: 0,
          latest_catalog_version: null,
          latest_catalog_title: '',
          latest_source_type: null,
          latest_imported_at: null,
          environments_count: 0,
          target_urls_count: 0,
          unbound_targets_count: 0,
          cases_count: 0,
          approved_cases_count: 0,
          needs_review_cases_count: 0,
          scenarios_count: 0,
          acceptance_runs_count: 0,
          last_acceptance_run_id: null,
          last_acceptance_verdict: 'none',
          last_acceptance_status: null,
          last_acceptance_at: null,
        },
      ],
      page: { limit: 100, offset: 0, total: 3 },
    })

    const pinia = createPinia()
    setActivePinia(pinia)
    const wrapper = trackMount(mount(HistoryView, { global: { plugins: [pinia] } }))
    await flushPromises()

    const searchInput = wrapper.find('.filter-input')
    const statusSelect = wrapper.find('.filter-status')
    const visibleUrls = () => wrapper.findAll('.row .row-url').map((el) => el.text())

    await statusSelect.setValue('4xx')
    expect(visibleUrls()).toEqual(['http://127.0.0.1:8010/api/login'])

    await statusSelect.setValue('all')
    await searchInput.setValue('9100')
    expect(visibleUrls()).toEqual(['http://127.0.0.1:9100/sse', 'http://127.0.0.1:9100/down'])

    await statusSelect.setValue('error')
    expect(visibleUrls()).toEqual(['http://127.0.0.1:9100/down'])

    await statusSelect.setValue('sse')
    expect(visibleUrls()).toEqual(['http://127.0.0.1:9100/sse'])

    await findButton(wrapper, '长连接会话').trigger('click')
    await nextTick()
    expect((statusSelect.element as HTMLSelectElement).value).toBe('all')
    expect(visibleUrls()).toEqual([
      'ws://127.0.0.1:9100/ws',
      'ws://127.0.0.1:9100/reject',
      'ws://127.0.0.1:9100/live',
    ])

    await statusSelect.setValue('open')
    expect(visibleUrls()).toEqual(['ws://127.0.0.1:9100/live'])

    await statusSelect.setValue('error')
    expect(visibleUrls()).toEqual(['ws://127.0.0.1:9100/reject'])

    await findButton(wrapper, '项目列表').trigger('click')
    await nextTick()
    expect((statusSelect.element as HTMLSelectElement).value).toBe('all')
    expect(visibleUrls()).toEqual(['订单测试 9100', '空白回归 9100'])

    await statusSelect.setValue('failed')
    expect(visibleUrls()).toEqual(['订单测试 9100'])

    await statusSelect.setValue('none')
    expect(visibleUrls()).toEqual(['空白回归 9100'])

    await wrapper.find('.filter-clear').trigger('click')
    expect(visibleUrls()).toEqual(['CRM 冒烟项目', '订单测试 9100', '空白回归 9100'])
  })

  test('WebSocket headers and subprotocols start collapsed and timeline events toggle independently', async () => {
    const started: unknown[] = []
    apiMocks.startStream.mockImplementation(async (input: unknown) => {
      started.push(input)
      return makeStreamSession({ id: 'ws-started', finished: true })
    })

    const pinia = createPinia()
    setActivePinia(pinia)
    const streamStore = useStreamWorkbenchStore(pinia)
    const sampleEvents: StreamEvent[] = [
      { session_id: 'ws-ui', sequence: 1, direction: 'in', kind: 'open', event_name: null, data: 'WebSocket handshake complete', data_bytes: 28, truncated: false, elapsed_ms: 12 },
      { session_id: 'ws-ui', sequence: 2, direction: 'out', kind: 'text', event_name: null, data: '{"type":"ping"}', data_bytes: 15, truncated: false, elapsed_ms: 35 },
      { session_id: 'ws-ui', sequence: 3, direction: 'in', kind: 'text', event_name: null, data: '{"type":"pong","onlineCount":2}', data_bytes: 31, truncated: false, elapsed_ms: 48 },
    ]
    streamStore.saveSnapshot({
      url: 'ws://127.0.0.1:8010/ws',
      subprotocols: '',
      scheduled: '',
      urlPrefix: 'ws://127.0.0.1:9000',
      headerRows: [{ name: '', value: '' }],
      outgoing: '',
      filter: 'all',
      autoScroll: true,
      activeHistoryId: 'ws-ui',
      activeSessionId: null,
      activeSuiteId: null,
      suiteStatus: null,
      session: makeStreamSession({ id: 'ws-ui', status: 'open', finished: false, url: 'ws://127.0.0.1:8088/api/ws/chat', event_count: 3, sent_count: 1, byte_count: 64 }),
      events: sampleEvents,
      cursor: 3,
      collapsedSequences: [],
      subCases: [],
      subCasesHistoryId: null,
      readonlyReplay: null,
      draftVersion: 0,
    })

    const wrapper = trackMount(
      mount(LongConnection, { global: { plugins: [pinia], stubs: { TaskChat: true } } }),
    )
    await flushPromises()

    const sampleChip = wrapper.find('.sample-chip')
    expect(sampleChip.text()).toBe('CRM Java WS 双向对话')
    await sampleChip.trigger('click')
    expect(wrapper.findComponent(UrlInput).props('modelValue')).toBe('')
    expect((wrapper.find('input[aria-label="长连接地址"]').element as HTMLInputElement).value).toBe(
      'ws://127.0.0.1:8081/api/ws/chat?room=lobby&name=API测试端',
    )
    expect(started).toEqual([])

    const sections = wrapper.findAll('details.connection-section')
    expect(sections).toHaveLength(2)
    expect((sections[0].element as HTMLDetailsElement).open).toBe(false)
    expect(sections[0].find('summary').text()).toContain('请求头')
    expect((sections[1].element as HTMLDetailsElement).open).toBe(false)
    expect(sections[1].find('summary').text()).toContain('子协议（逗号分隔）')

    expect(wrapper.find('.event-tone-open').exists()).toBe(true)
    expect(wrapper.find('.event-tone-out').exists()).toBe(true)
    expect(wrapper.find('.event-tone-in').exists()).toBe(true)
    expect(wrapper.findAll('.event-body')).toHaveLength(3)

    // 折叠第 2 条发送记录，第 3 条接收记录仍保持展开
    const eventHeads = wrapper.findAll('.event-head')
    await eventHeads[1].trigger('click')
    const events = wrapper.findAll('.event')
    expect(events[1].classes()).toContain('event-collapsed')
    expect(events[1].find('.event-preview').exists()).toBe(true)
    expect(events[2].classes()).not.toContain('event-collapsed')
    expect(events[2].find('.event-body').text()).toContain('pong')

    // 批量折叠与批量展开
    await findButton(wrapper, '全部折叠').trigger('click')
    expect(wrapper.findAll('.event-body')).toHaveLength(0)

    await findButton(wrapper, '全部展开').trigger('click')
    expect(wrapper.findAll('.event-body')).toHaveLength(3)
  })

  test('WebSocket timeline keeps compact single-line short JSON, auto-collapses verbose payloads, skips chevron on empty lifecycle frames, and toggles cleanly', async () => {
    const verboseWelcome = JSON.stringify({
      type: 'welcome',
      sessionId: 'ws-d0de6cae',
      room: 'lobby',
      name: 'API测试端',
      peers: ['API测试端', '客服A', '客服B', '客服C'],
      welcomeMessage: '欢迎加入 CRM WebSocket 实时聊天室，这是一条较长的欢迎初始化载荷用于测试默认折叠效果。',
    })
    const liveEvents: StreamEvent[] = [
      { sequence: 1, direction: 'in', kind: 'open', event_name: null, event_id: null, data: '', data_bytes: 0, truncated: false, elapsed_ms: 12, created_at: '2026-12-06T00:00:00Z' },
      { sequence: 2, direction: 'in', kind: 'text', event_name: null, event_id: null, data: verboseWelcome, data_bytes: verboseWelcome.length, truncated: false, elapsed_ms: 28, created_at: '2026-12-06T00:00:00Z' },
      { sequence: 3, direction: 'out', kind: 'text', event_name: null, event_id: null, data: '{"type":"ping"}', data_bytes: 15, truncated: false, elapsed_ms: 31, created_at: '2026-12-06T00:00:00Z' },
    ]

    apiMocks.startStream.mockResolvedValue(
      makeStreamSession({ id: 'ws-crm-compact', status: 'open', finished: false, url: 'ws://127.0.0.1:8081/api/ws/chat', event_count: 3, sent_count: 1, byte_count: verboseWelcome.length + 15 }),
    )
    apiMocks.readStream.mockResolvedValue({
      session: makeStreamSession({ id: 'ws-crm-compact', status: 'open', finished: false, url: 'ws://127.0.0.1:8081/api/ws/chat', event_count: 3, sent_count: 1, byte_count: verboseWelcome.length + 15 }),
      events: liveEvents,
      next_cursor: 3,
      has_more: false,
      finished: true,
    })

    const pinia = createPinia()
    setActivePinia(pinia)
    const wrapper = trackMount(
      mount(LongConnection, { global: { plugins: [pinia], stubs: { TaskChat: true } } }),
    )
    await flushPromises()
    await wrapper.find('.actions .start-button').trigger('click')
    await flushPromises()

    const cards = wrapper.findAll('.event')
    expect(cards).toHaveLength(3)
    // #1 empty lifecycle event is static (no expandable chevron button)
    expect(cards[0].classes()).toContain('event-static')
    expect(cards[0].find('button.event-head').exists()).toBe(false)
    // #2 verbose 200+ byte welcome JSON auto-collapses with type badge & inline preview
    expect(cards[1].classes()).toContain('event-collapsed')
    expect(cards[1].find('.event-type-tag').text()).toBe('welcome')
    expect(cards[1].find('.event-preview').text()).toContain('ws-d0de6cae')
    expect(cards[1].find('.event-body').exists()).toBe(false)
    // #3 short JSON stays expanded on a single compact line (no multi-line bloat)
    expect(cards[2].classes()).not.toContain('event-collapsed')
    expect(cards[2].find('.event-body').text()).toBe('{"type":"ping"}')
    expect(cards[2].find('.event-body').text()).not.toContain('\n')

    // Clicking #2's expand button expands formatted JSON cleanly; clicking again collapses it back
    await cards[1].find('button.event-head').trigger('click')
    expect(cards[1].classes()).not.toContain('event-collapsed')
    expect(cards[1].find('.event-body').text()).toContain('"sessionId": "ws-d0de6cae"')
    await cards[1].find('button.event-head').trigger('click')
    expect(cards[1].classes()).toContain('event-collapsed')
  })

  test('unified UrlInput renders quick protocol prefixes and powers ModelTestingView and SettingsView without model test history', async () => {
    const discovered: any[] = []
    const probed: any[] = []
    const savedSettings: any[] = []

    const urlInput = trackMount(
      mount(UrlInput, {
        props: {
          modelValue: 'https://',
          address: 'provider.example.com/v1',
          label: 'Base URL',
          placeholder: 'https://api.openai.com/v1',
          websocket: false,
          disabled: false,
        },
      }),
    )
    expect(urlInput.text()).toContain('常用协议')
    expect(urlInput.text()).toContain('https://')
    expect(urlInput.text()).toContain('http://')
    expect(urlInput.text()).not.toContain('ws://')

    const wsUrlInput = trackMount(
      mount(UrlInput, {
        props: {
          modelValue: '',
          address: 'provider.example.com/v1',
          label: 'Base URL',
          placeholder: 'ws://127.0.0.1:8080/ws',
          websocket: true,
          disabled: false,
        },
      }),
    )
    expect(wsUrlInput.text()).toContain('ws://')
    expect(wsUrlInput.text()).toContain('wss://')

    apiMocks.discoverProviderModels.mockImplementation(async (payload: unknown) => {
      discovered.push(payload)
      return {
        ok: true,
        base_url: 'https://provider.example.com/v1',
        http_status: 200,
        latency_ms: 120,
        count: 1,
        message: '成功拉取 1 个模型',
        models: [makeModelEntry('deepseek-v4.1-flash')],
      }
    })
    apiMocks.probeProviderModels.mockImplementation(async (payload: any) => {
      probed.push(payload)
      return {
        ok: true,
        base_url: payload.base_url,
        tested_count: 1,
        available_count: 1,
        tool_supported_count: 1,
        message: 'done',
        results: [],
      }
    })

    const modelPinia = createPinia()
    setActivePinia(modelPinia)
    const modelPage = trackMount(
      mount(ModelTestingView, {
        global: { plugins: [modelPinia], stubs: { TaskChat: true, Teleport: true } },
      }),
    )
    await flushPromises()

    modelPage.findComponent(UrlInput).vm.$emit('update:modelValue', 'https://')
    await modelPage.find('input[aria-label="Base URL"]').setValue('provider.example.com')
    await findButton(modelPage, '拉取模型列表').trigger('click')
    await flushPromises()

    expect(discovered[0].base_url).toBe('https://provider.example.com')
    expect(modelPage.findComponent(UrlInput).props('modelValue')).toBe('https://')
    expect((modelPage.find('input[aria-label="Base URL"]').element as HTMLInputElement).value).toBe(
      'provider.example.com/v1',
    )

    await modelPage.find('.row-probe-btn').trigger('click')
    await flushPromises()
    expect(probed[0].base_url).toBe('https://provider.example.com/v1')

    expect(modelPage.find('h1').text()).toBe('大模型测试')
    expect(modelPage.text()).not.toContain('模型测试服务')
    expect(modelPage.text()).not.toContain('测试历史')

    apiMocks.updateLLMConfig.mockImplementation(async (body: Record<string, unknown>) => {
      savedSettings.push(body)
      return {
        enabled: true,
        provider: 'openai',
        base_url: body.base_url,
        model: body.model,
        generation_model: null,
        timeout_seconds: body.timeout_seconds,
        has_api_key: false,
      }
    })

    const settingsPinia = createPinia()
    setActivePinia(settingsPinia)
    const settingsPage = trackMount(
      mount(SettingsView, {
        global: {
          plugins: [settingsPinia],
          stubs: {
            Teleport: true,
            ThemePaletteSettings: true,
            KnowledgeBaseSettings: true,
            TestSettingsFields: true,
          },
        },
      }),
    )
    await flushPromises()

    settingsPage.findComponent(UrlInput).vm.$emit('update:modelValue', 'https://')
    await settingsPage.find('input[aria-label="接口 Base URL"]').setValue('api.example.com/v1')
    await findButton(settingsPage, '保存模型配置').trigger('click')
    await flushPromises()
    expect(savedSettings[0].base_url).toBe('https://api.example.com/v1')
  })

  test('ModelTestingView splits input and results, supports multi-filters, adjacent system buttons, and modal-confirmed clear all', async () => {
    const sampleModels: ModelProfile[] = [
      {
        id: 'chat-pro-vision',
        owned_by: 'acme',
        created: null,
        model_type: 'chat',
        type_source: 'inferred',
        availability: { status: 'available', source: 'probed', latency_ms: 1200, detail: 'ok' },
        tool_calling: { status: 'supported', source: 'probed', latency_ms: 900, detail: 'tool_calls' },
        input_modalities: [
          { modality: 'text', status: 'supported', source: 'probed', detail: null },
          { modality: 'image', status: 'supported', source: 'probed', detail: null },
        ],
        output_modalities: [
          { modality: 'text', status: 'supported', source: 'probed', detail: null },
          { modality: 'reasoning', status: 'supported', source: 'probed', detail: null },
        ],
        raw_metadata: {},
      },
      {
        id: 'chat-text-only',
        owned_by: 'acme',
        created: null,
        model_type: 'chat',
        type_source: 'inferred',
        availability: { status: 'unavailable', source: 'probed', latency_ms: 500, detail: 'HTTP 502' },
        tool_calling: { status: 'unsupported', source: 'probed', latency_ms: 300, detail: '400' },
        input_modalities: [
          { modality: 'text', status: 'inferred', source: 'inferred', detail: null },
          { modality: 'image', status: 'unsupported', source: 'probed', detail: null },
        ],
        output_modalities: [{ modality: 'text', status: 'inferred', source: 'inferred', detail: null }],
        raw_metadata: {},
      },
      {
        id: 'flux-image-gen',
        owned_by: 'studio',
        created: null,
        model_type: 'image',
        type_source: 'inferred',
        availability: { status: 'unsupported', source: 'untested', latency_ms: null, detail: null },
        tool_calling: { status: 'unsupported', source: 'inferred', latency_ms: null, detail: null },
        input_modalities: [{ modality: 'text', status: 'inferred', source: 'inferred', detail: null }],
        output_modalities: [{ modality: 'image', status: 'inferred', source: 'inferred', detail: null }],
        raw_metadata: {},
      },
    ]

    apiMocks.getLLMConfig.mockResolvedValue({
      enabled: true,
      provider: 'openai',
      base_url: 'https://provider.example.com/v1',
      model: 'chat-pro-vision',
      generation_model: null,
      timeout_seconds: 60,
      has_api_key: true,
    })
    apiMocks.discoverProviderModels.mockResolvedValue({
      ok: true,
      base_url: 'https://provider.example.com/v1',
      http_status: 200,
      latency_ms: 210,
      count: 3,
      message: 'ok',
      models: sampleModels,
    })

    const pinia = createPinia()
    setActivePinia(pinia)
    const wrapper = trackMount(
      mount(ModelTestingView, {
        global: { plugins: [pinia], stubs: { TaskChat: true, Teleport: true } },
      }),
    )
    await flushPromises()

    await findButton(wrapper, '填入系统设置地址').trigger('click')
    expect((wrapper.find('input[aria-label="Base URL"]').element as HTMLInputElement).value).toBe(
      'https://provider.example.com/v1',
    )
    const savedKeyBtn = wrapper.findAll('.system-btn')[1]
    expect(savedKeyBtn.attributes('aria-pressed')).toBe('true')
    await savedKeyBtn.trigger('click')
    expect(savedKeyBtn.attributes('aria-pressed')).toBe('false')

    // 拉取 3 个模型并填入临时密钥、勾选输出模态
    await findButton(wrapper, '拉取模型列表').trigger('click')
    await flushPromises()
    wrapper.findComponent(UrlInput).vm.$emit('update:modelValue', 'https://')
    await wrapper.find('.key-input-wrap input').setValue('ephemeral-test-key')
    const outputModCheck = wrapper
      .findAll('.check-pill')
      .find((el) => el.text().includes('输出模态'))!
      .find('input')
    await outputModCheck.setValue(true)

    const visibleIds = () => wrapper.findAll('tbody .model-id').map((el) => el.text())
    const availSelect = wrapper.find('select[aria-label="按可用性筛选"]')
    const toolSelect = wrapper.find('select[aria-label="按工具调用筛选"]')
    const inModSelect = wrapper.find('select[aria-label="按输入模态筛选"]')
    const outModSelect = wrapper.find('select[aria-label="按输出模态筛选"]')

    await availSelect.setValue('available')
    expect(visibleIds()).toEqual(['chat-pro-vision'])

    await wrapper.find('.reset-filter-btn').trigger('click')
    await toolSelect.setValue('supported')
    expect(visibleIds()).toEqual(['chat-pro-vision'])

    await wrapper.find('.reset-filter-btn').trigger('click')
    await inModSelect.setValue('image_probed')
    expect(visibleIds()).toEqual(['chat-pro-vision'])

    await wrapper.find('.reset-filter-btn').trigger('click')
    await inModSelect.setValue('text_only')
    expect(visibleIds()).toEqual(['chat-text-only', 'flux-image-gen'])

    await wrapper.find('.reset-filter-btn').trigger('click')
    await outModSelect.setValue('reasoning')
    expect(visibleIds()).toEqual(['chat-pro-vision'])

    await wrapper.find('.reset-filter-btn').trigger('click')
    await outModSelect.setValue('image')
    expect(visibleIds()).toEqual(['flux-image-gen'])

    // 渲染结构校验：左右分栏 + 系统设置双按钮紧挨 + 清空确认弹窗文案
    expect(wrapper.findComponent(TestWorkspace).props('editorKey')).toBe('api-agent.layout.model-testing.config')
    expect(wrapper.find('.input-pane.scroll-y').exists()).toBe(true)
    expect(wrapper.find('.result-pane.scroll-y').exists()).toBe(true)
    expect(wrapper.find('.system-actions').text()).toContain('填入系统设置地址')
    expect(wrapper.find('.system-actions').text()).toContain('复用系统同源密钥')

    const inputPaneSfc = fs.readFileSync(
      path.join(__dirname, '../src/components/model-testing/ModelTestingInputPane.vue'),
      'utf8',
    )
    const systemActionsRule = inputPaneSfc.slice(
      inputPaneSfc.indexOf('.system-actions {'),
      inputPaneSfc.indexOf('.input-form {'),
    )
    expect(systemActionsRule).toMatch(/display:\s*grid/)
    expect(systemActionsRule).toMatch(/grid-template-columns:\s*repeat\(2,\s*minmax\(0,\s*1fr\)\)/)
    expect(systemActionsRule).not.toMatch(/flex-wrap:\s*wrap/)
    expect(systemActionsRule).not.toMatch(/font-weight:\s*600/)
    const tableSfc = fs.readFileSync(
      path.join(__dirname, '../src/components/model-testing/ModelCapabilityTable.vue'),
      'utf8',
    )
    const filterSelectRule = tableSfc.slice(
      tableSfc.indexOf('.filter-select {'),
      tableSfc.indexOf('.filter-count {'),
    )
    expect(filterSelectRule).toMatch(/width:\s*auto/)
    expect(filterSelectRule).toMatch(/flex:\s*0 0 auto/)
    const tableWrapRule = tableSfc.slice(
      tableSfc.indexOf('.table-wrap {'),
      tableSfc.indexOf('.model-table tbody tr {'),
    )
    expect(tableWrapRule).toMatch(/overflow-y:\s*auto/)
    expect(tableWrapRule).toMatch(/max-height:\s*clamp\(/)
    expect(tableWrapRule).toMatch(/position:\s*sticky/)

    // 清空弹窗：取消保留所有内容，确认则全部输入输出清空
    await wrapper.find('.clear-btn').trigger('click')
    const modal = wrapper.findComponent(AppModal)
    expect(modal.props('open')).toBe(true)
    expect(wrapper.find('[role="dialog"]').text()).toContain('确认清空')

    await wrapper.find('[role="dialog"] button.btn-ghost').trigger('click')
    expect(modal.props('open')).toBe(false)
    expect(wrapper.find('.reset-filter-btn').exists()).toBe(true)
    expect((wrapper.find('.key-input-wrap input').element as HTMLInputElement).value).toBe('ephemeral-test-key')

    await wrapper.find('.clear-btn').trigger('click')
    await wrapper.find('[role="dialog"] button.btn-danger').trigger('click')
    expect(modal.props('open')).toBe(false)
    expect(wrapper.findComponent(UrlInput).props('modelValue')).toBe('')
    expect((wrapper.find('input[aria-label="Base URL"]').element as HTMLInputElement).value).toBe('')
    expect((wrapper.find('.key-input-wrap input').element as HTMLInputElement).value).toBe('')
    expect((wrapper.find('select[aria-label="接口协议"]').element as HTMLSelectElement).value).toBe('auto')
    expect((outputModCheck.element as HTMLInputElement).checked).toBe(false)
    expect(wrapper.find('.discover-banner').exists()).toBe(false)
    expect(wrapper.findAll('tbody tr')).toHaveLength(0)
    expect((availSelect.element as HTMLSelectElement).value).toBe('all')
    expect((toolSelect.element as HTMLSelectElement).value).toBe('all')
    expect((inModSelect.element as HTMLSelectElement).value).toBe('all')
    expect((outModSelect.element as HTMLSelectElement).value).toBe('all')
    expect((wrapper.find('.search-input').element as HTMLInputElement).value).toBe('')
  })

  test('ModelTestingView supports protocol selection, streaming TTFT, and structured output badges', async () => {
    const discoverCalls: any[] = []
    const probeCalls: any[] = []
    apiMocks.getLLMConfig.mockResolvedValue(null)
    apiMocks.discoverProviderModels.mockImplementation(async (body: unknown) => {
      discoverCalls.push(body)
      return {
        ok: true,
        protocol: 'anthropic',
        base_url: 'https://api.anthropic.com/v1',
        http_status: 200,
        latency_ms: 95,
        count: 1,
        message: '成功拉取 1 个模型',
        models: [
          {
            ...makeModelEntry('claude-sonnet-4-5'),
            owned_by: 'anthropic',
          },
        ],
      }
    })
    apiMocks.probeProviderModels.mockImplementation(async (body: unknown) => {
      probeCalls.push(body)
      return {
        ok: true,
        protocol: 'anthropic',
        base_url: 'https://api.anthropic.com/v1',
        tested_count: 1,
        available_count: 1,
        tool_supported_count: 1,
        streaming_supported_count: 1,
        structured_output_supported_count: 1,
        message: '已完成探测',
        results: [
          {
            id: 'claude-sonnet-4-5',
            owned_by: 'anthropic',
            created: null,
            model_type: 'chat',
            type_source: 'inferred',
            availability: { status: 'available', source: 'probed', latency_ms: 420, detail: 'Anthropic Messages 可用' },
            tool_calling: { status: 'supported', source: 'probed', latency_ms: 380, detail: 'tool_use' },
            streaming: { status: 'supported', source: 'probed', latency_ms: 510, ttft_ms: 145, detail: 'SSE 可用' },
            structured_output: { status: 'supported', source: 'probed', latency_ms: 410, detail: 'Schema 支持' },
            input_modalities: [{ modality: 'text', status: 'supported', source: 'probed', detail: null }],
            output_modalities: [
              { modality: 'text', status: 'supported', source: 'probed', detail: null },
              { modality: 'json', status: 'supported', source: 'probed', detail: null },
            ],
            raw_metadata: {},
          },
        ],
      }
    })

    const pinia = createPinia()
    setActivePinia(pinia)
    const wrapper = trackMount(
      mount(ModelTestingView, {
        global: { plugins: [pinia], stubs: { TaskChat: true, Teleport: true } },
      }),
    )
    await flushPromises()

    await wrapper.find('input[aria-label="Base URL"]').setValue('https://api.anthropic.com/v1')
    await wrapper.find('select[aria-label="接口协议"]').setValue('anthropic')
    await wrapper.findAll('.check-pill').find((el) => el.text().includes('流式 SSE'))!.find('input').setValue(true)
    await wrapper.findAll('.check-pill').find((el) => el.text().includes('结构化输出'))!.find('input').setValue(true)

    await findButton(wrapper, '拉取模型列表').trigger('click')
    await flushPromises()
    expect(discoverCalls[0].protocol).toBe('anthropic')
    expect(wrapper.find('.discover-banner').text()).toContain('Anthropic')

    await wrapper.find('.row-probe-btn').trigger('click')
    await flushPromises()
    expect(probeCalls[0].protocol).toBe('anthropic')
    expect(probeCalls[0].checks).toContain('streaming')
    expect(probeCalls[0].checks).toContain('structured_output')

    expect(wrapper.text()).toContain('TTFT 145ms')
    expect(wrapper.text()).toContain('Schema')
    expect(wrapper.text()).toContain('Anthropic')
  })

  test('RequestConsole scope notice reflects unrestricted valid targets with optional allowlist guardrails', async () => {
    const pinia = createPinia()
    setActivePinia(pinia)
    const wrapper = trackMount(
      mount(RequestConsole, { global: { plugins: [pinia], stubs: { TaskChat: true } } }),
    )
    await flushPromises()

    await findButton(wrapper, '设置').trigger('click')
    const noticeText = wrapper.find('.scope-note').text()
    expect(noticeText).not.toContain('只允许数字回环地址')
    expect(noticeText).not.toContain('target_not_loopback')
    expect(noticeText).toContain('TARGET_ALLOWED_ORIGINS')
    expect(noticeText).toContain('跨源重定向自动剥离认证头')
  })

  test('AssistantAvatar renders blue squircle eyes-only expressions and auto-switches on timer', async () => {
    vi.useFakeTimers()
    const wrapper = trackMount(
      mount(AssistantAvatar, {
        props: { size: 30, state: 'idle', minIntervalMs: 1000, maxIntervalMs: 1000 },
      }),
    )

    const vm = wrapper.vm as unknown as {
      expression: string
      nextRandomExpression: () => string
      EXPRESSIONS: readonly string[]
    }
    expect(vm.EXPRESSIONS.length).toBeGreaterThanOrEqual(10)
    expect(wrapper.attributes('data-expression')).toBe('peek')
    expect(vi.getTimerCount()).toBe(1)

    const initial = wrapper.attributes('data-expression')
    const switched = vm.nextRandomExpression()
    await nextTick()
    expect(switched).not.toBe(initial)
    expect(wrapper.attributes('data-expression')).toBe(switched)

    // 自动定时器触发也会切换到与当前不同的新表情并继续调度下一次切换
    const beforeTick = wrapper.attributes('data-expression')
    vi.advanceTimersByTime(1000)
    await nextTick()
    expect(wrapper.attributes('data-expression')).not.toBe(beforeTick)
    expect(vi.getTimerCount()).toBe(1)

    expect(wrapper.classes()).toContain('assistant-avatar')
    expect(wrapper.find('.avatar-body').exists()).toBe(true)

    const avatarSource = fs.readFileSync(path.join(__dirname, '../src/components/AssistantAvatar.vue'), 'utf8')
    expect(avatarSource).toMatch(/var\(--assistant-color,\s*#3c82f6\)/)
    expect(avatarSource).toMatch(/var\(--assistant-eye-color,\s*#ffffff\)/)
  })

  test('KnowledgeBaseSettings loads prepared corpus, saves embedding config and triggers vector build', async () => {
    const savedPayloads: any[] = []
    let buildCount = 0
    const baseStatus = {
      status: 'unconfigured',
      configured: false,
      ready: false,
      retrieval_mode: 'lexical_fallback',
      corpus_hash: 'abc123',
      chunk_count: 20,
      vector_count: 0,
      embedding_model: null,
      embedding_dimensions: null,
      built_at: null,
      last_error: null,
      config: {
        enabled: true,
        use_llm_endpoint: true,
        base_url: null,
        effective_base_url: 'http://127.0.0.1:11434/v1',
        model: '',
        dimensions: null,
        top_k: 4,
        timeout_seconds: 30,
        has_api_key: false,
        has_effective_api_key: false,
      },
      documents: [{ doc_id: 'overview', category: '项目总览', title: '总览', sections: ['页面'], chunk_count: 2 }],
    }
    apiMocks.getKnowledgeStatus.mockImplementation(async () =>
      buildCount
        ? { ...baseStatus, status: 'ready', configured: true, ready: true, retrieval_mode: 'vector', vector_count: 20, embedding_dimensions: 1536 }
        : baseStatus,
    )
    apiMocks.updateKnowledgeConfig.mockImplementation(async (payload: any) => {
      savedPayloads.push(payload)
      return { ...baseStatus, status: 'unbuilt', configured: true, config: { ...baseStatus.config, model: payload.model } }
    })
    apiMocks.buildKnowledgeIndex.mockImplementation(async () => {
      buildCount++
      return {
        ok: true,
        status: 'ready',
        chunk_count: 20,
        vector_count: 20,
        embedding_model: 'BAAI/bge-m3',
        embedding_dimensions: 1536,
        corpus_hash: 'abc123',
        built_at: '2026-11-26T00:00:00Z',
        duration_ms: 42,
        message: '构建成功',
      }
    })

    const pinia = createPinia()
    setActivePinia(pinia)
    const wrapper = trackMount(mount(KnowledgeBaseSettings, { global: { plugins: [pinia] } }))
    await flushPromises()

    expect(wrapper.text()).toContain('20 / 0')
    await wrapper.find('input[placeholder*="BAAI/bge-m3"]').setValue('BAAI/bge-m3')
    await findButton(wrapper, '构建向量知识库').trigger('click')
    await flushPromises()

    expect(savedPayloads).toHaveLength(1)
    expect(savedPayloads[0].model).toBe('BAAI/bge-m3')
    expect(buildCount).toBe(1)
    expect(wrapper.text()).toContain('向量索引就绪')
    expect(wrapper.text()).toContain('Chroma 向量语义检索')
  })

  test('AssistantAvatar renders compact 30px rounded-squircle white eyes without any mouth and animates every expression', () => {
    const avatarWrapper = trackMount(mount(AssistantAvatar))
    const rootEl = avatarWrapper.element as HTMLElement
    expect(rootEl.style.width).toBe('30px')
    expect(rootEl.style.height).toBe('30px')
    expect(avatarWrapper.find('svg').attributes('viewBox')).toBe('0 0 36 36')
    expect(avatarWrapper.find('.avatar-body').exists()).toBe(true)
    expect(avatarWrapper.html()).not.toMatch(/face-mouth|face-eq-bar|mouth/i)

    const chatWrapper = trackMount(mount(TaskChat, { props: { scope: 'console' } }))
    const childAvatar = chatWrapper.findComponent(AssistantAvatar)
    expect(childAvatar.exists()).toBe(true)
    expect(childAvatar.props('size')).toBe(30)
    expect(childAvatar.props('state')).toBe('idle')

    const avatarSfc = fs.readFileSync(path.join(__dirname, '../src/components/AssistantAvatar.vue'), 'utf8')
    expect(avatarSfc).toMatch(/--eye-color:\s*var\(--assistant-eye-color,\s*#ffffff\)/)
    expect(avatarSfc).not.toMatch(/face-mouth|face-eq-bar|mouth/i)
    for (const kf of [
      'peek-blink',
      'happy-bounce',
      'wink-squeeze',
      'look-scan',
      'double-blink',
      'sparkle-twinkle',
      'curious-widen',
      'focused-scan',
      'surprised-pop',
      'sleepy-breathe',
      'love-beat',
    ]) {
      expect(avatarSfc, `missing animation @keyframes ${kf}`).toMatch(new RegExp(`@keyframes\\s+${kf}\\b`))
    }
  })

  test('ModelTestingView allows enqueuing additional models while probing and updates each result immediately', async () => {
    const inflight = new Map<string, { gate: ReturnType<typeof deferred>; onFrame: (frame: any) => void }>()
    endpointControl.probeProviderModelsStream = async (body: { models: string[] }, onFrame: (frame: any) => void) => {
      const modelId = body.models[0]
      const gate = deferred()
      inflight.set(modelId, { gate, onFrame })
      onFrame({ type: 'model_start', model_id: modelId })
      return gate.promise
    }
    apiMocks.getLLMConfig.mockResolvedValue(null)
    apiMocks.discoverProviderModels.mockResolvedValue({
      ok: true,
      base_url: 'https://queue.example/v1',
      http_status: 200,
      latency_ms: 80,
      count: 5,
      message: 'ok',
      models: ['m1', 'm2', 'm3', 'm4', 'm5'].map(makeModelEntry),
    })

    const finishModel = (id: string, latencyMs: number) => {
      const entry = inflight.get(id)
      expect(entry, `expected ${id} to be in-flight`).toBeDefined()
      const profile: ModelProfile = {
        ...makeModelEntry(id),
        availability: { status: 'available', source: 'probed', latency_ms: latencyMs, detail: '可用' },
        tool_calling: { status: 'supported', source: 'probed', latency_ms: latencyMs + 10, detail: '支持' },
      }
      entry!.onFrame({
        type: 'model_result',
        model_id: id,
        model: profile,
        completed: 1,
        total: 1,
      })
      entry!.gate.resolve({
        ok: true,
        protocol: 'openai',
        base_url: 'https://queue.example/v1',
        tested_count: 1,
        available_count: 1,
        tool_supported_count: 1,
        message: `已完成 ${id} 探测`,
        results: [profile],
      })
    }

    const pinia = createPinia()
    setActivePinia(pinia)
    const wrapper = trackMount(
      mount(ModelTestingView, {
        global: { plugins: [pinia], stubs: { TaskChat: true, Teleport: true } },
      }),
    )
    await flushPromises()

    await wrapper.find('input[aria-label="Base URL"]').setValue('https://queue.example/v1')
    await findButton(wrapper, '拉取模型列表').trigger('click')
    await flushPromises()

    await wrapper.find('input[aria-label="选择 m1"]').setValue(true)
    await wrapper.find('input[aria-label="选择 m2"]').setValue(true)

    const rowOf = (id: string) => wrapper.findAll('tbody tr').find((tr) => tr.find('.model-id').text() === id)!

    // 1. 先点单个模型 m1：仅 m1 处于探测中，其它模型仍可点击加入队列
    await rowOf('m1').find('.row-probe-btn').trigger('click')
    await nextTick()
    expect(wrapper.find('.probe-queue-bar').exists()).toBe(true)
    expect(wrapper.find('.probe-spinner').exists()).toBe(true)
    expect(wrapper.text()).toContain('加入探测队列（+1）')
    expect(rowOf('m1').classes()).toContain('row-probing')
    expect(rowOf('m2').find('.row-probe-btn').attributes('disabled')).toBeUndefined()
    expect(rowOf('m2').find('.row-probe-btn').text()).toBe('探测')

    // 2. 在 m1 尚未返回时，继续依次点击 m2、m3、m4、m5 加入消费队列
    await rowOf('m2').find('.row-probe-btn').trigger('click')
    await rowOf('m3').find('.row-probe-btn').trigger('click')
    await rowOf('m4').find('.row-probe-btn').trigger('click')
    await rowOf('m5').find('.row-probe-btn').trigger('click')
    await nextTick()

    expect(wrapper.find('.probe-queue-text').text()).toContain('0 / 5')
    expect(wrapper.find('.probe-queue-bar').text()).toContain('探测中 4')
    expect(wrapper.find('.probe-queue-bar').text()).toContain('排队中 1')
    expect(rowOf('m5').classes()).toContain('row-queued')

    // 3. m2 率先完成：仅 m2 立即更新结果并释放等待态，m1 仍在探测中，且 m5 自动出队补位开始探测
    finishModel('m2', 95)
    await flushPromises()

    expect(wrapper.find('.probe-queue-text').text()).toContain('1 / 5')
    expect(rowOf('m2').classes()).not.toContain('row-probing')
    expect(rowOf('m1').classes()).toContain('row-probing')
    expect(rowOf('m5').classes()).toContain('row-probing')
    expect(wrapper.find('.probe-queue-bar').text()).not.toContain('排队中')
    expect(rowOf('m2').text()).toContain('可用 · 95ms')
    expect(rowOf('m1').text()).toContain('探测中')

    // 4. 其余模型陆续完成，队列自然清空
    finishModel('m1', 510)
    finishModel('m3', 320)
    finishModel('m4', 280)
    finishModel('m5', 140)
    await flushPromises()

    expect(wrapper.find('.probe-queue-bar').exists()).toBe(false)
    for (const [id, ms] of [
      ['m1', 510],
      ['m2', 95],
      ['m3', 320],
      ['m4', 280],
      ['m5', 140],
    ] as const) {
      expect(rowOf(id).text()).toContain(`可用 · ${ms}ms`)
    }

    const sharedCss = fs.readFileSync(
      path.join(__dirname, '../src/components/model-testing/modelTestingShared.css'),
      'utf8',
    )
    expect(sharedCss).toMatch(/@media \(prefers-reduced-motion: reduce\)[\s\S]*\.probe-spinner[\s\S]*animation-iteration-count:\s*infinite/)
  })
})
