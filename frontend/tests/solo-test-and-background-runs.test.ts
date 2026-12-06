import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { reactive } from 'vue'
import type {
  ConsoleHistory,
  ConsoleHistoryDetail,
  ConsoleRunSummary,
  ModelTestRunDetail,
  StreamHistory,
  StreamSession,
} from '@/api/types'
import type {
  CatalogEndpoint,
  ProjectCase,
  ProjectTargetUrl,
  UrlRunCaseSummary,
} from '@/api/workbench'
import {
  buildSoloTestConfirmMessage,
  buildSoloTestHandoff,
  resolveSoloTestScope,
} from '@/lib/soloTestHandoff'

const routeState = reactive({
  path: '/request',
  params: {} as Record<string, string>,
  query: {} as Record<string, string>,
})

const routerMocks = {
  push: vi.fn().mockResolvedValue(undefined),
  replace: vi.fn().mockResolvedValue(undefined),
}

vi.mock('vue-router', () => ({
  useRoute: () => routeState,
  useRouter: () => routerMocks,
}))

const endpointMocks = vi.hoisted(() => ({
  listConsoleHistory: vi.fn(),
  readConsoleHistory: vi.fn(),
  deleteConsoleHistory: vi.fn(),
  clearConsoleHistory: vi.fn(),
  startConsoleRun: vi.fn(),
  followConsoleRun: vi.fn(),
  getActiveConsoleRuns: vi.fn(),
  cancelConsoleRun: vi.fn(),
  sendConsoleRequest: vi.fn(),
  getConsoleSubCase: vi.fn(),
  listStreams: vi.fn(),
  readStream: vi.fn(),
  readStreamInputs: vi.fn(),
  deleteStream: vi.fn(),
  startStream: vi.fn(),
  stopStream: vi.fn(),
  sendStreamMessage: vi.fn(),
  getActiveStreams: vi.fn(),
  listStreamSubCases: vi.fn(),
  getStreamSubCase: vi.fn(),
  followStreamSuite: vi.fn(),
  cancelStreamSuite: vi.fn(),
  getLLMConfig: vi.fn(),
  discoverProviderModels: vi.fn(),
  probeModel: vi.fn(),
  startModelTestRun: vi.fn(),
  listModelTestRuns: vi.fn(),
  getActiveModelTestRuns: vi.fn(),
  getModelTestRun: vi.fn(),
  getModelTestSubCase: vi.fn(),
  followModelTestRun: vi.fn(),
  cancelModelTestRun: vi.fn(),
  deleteModelTestRun: vi.fn(),
  clearModelTestRuns: vi.fn(),
}))

const workbenchApiMocks = vi.hoisted(() => ({
  listProjectOverviews: vi.fn(),
  listProjectTargets: vi.fn(),
  listAcceptanceRuns: vi.fn(),
  deleteProject: vi.fn(),
  deleteAcceptanceRun: vi.fn(),
  acceptanceReportUrl: vi.fn((id: string) => `/api/acceptance-runs/${id}/report`),
}))

vi.mock('@/api/endpoints', () => endpointMocks)
vi.mock('@/api/workbench', () => workbenchApiMocks)

import HistoryView from '@/views/HistoryView.vue'
import LongConnection from '@/views/LongConnection.vue'
import ModelTestingView from '@/views/ModelTestingView.vue'
import RequestConsole from '@/views/RequestConsole.vue'
import MultiUrlResultsFeed from '@/components/workbench/MultiUrlResultsFeed.vue'
import { useConsoleWorkbenchStore } from '@/stores/consoleWorkbench'
import { useStreamWorkbenchStore } from '@/stores/streamWorkbench'
import { useModelTestingWorkbenchStore } from '@/stores/modelTestingWorkbench'
import { useWorkbenchRunsStore } from '@/stores/workbenchRuns'
import { useToastStore } from '@/stores/toasts'

function stubMatchMedia() {
  Object.defineProperty(window, 'matchMedia', {
    writable: true,
    value: vi.fn().mockImplementation((query: string) => ({
      matches: false,
      media: query,
      onchange: null,
      addEventListener: vi.fn(),
      removeEventListener: vi.fn(),
      addListener: vi.fn(),
      removeListener: vi.fn(),
      dispatchEvent: vi.fn(),
    })),
  })
}

function makeTarget(overrides: Partial<ProjectTargetUrl> = {}): ProjectTargetUrl {
  return {
    id: 'tgt-1',
    project_id: 'proj-1',
    service_key: 'crm-java',
    service_name: 'crm-java',
    label: 'CRM Node A',
    base_url: 'http://127.0.0.1:8081',
    bound: true,
    selected: true,
    auth_ref: null,
    sort_order: 0,
    endpoint_count: 2,
    created_at: '2026-12-04T10:00:00Z',
    updated_at: '2026-12-04T10:00:00Z',
    ...overrides,
  }
}

function makeEndpoint(overrides: Partial<CatalogEndpoint> = {}): CatalogEndpoint {
  const method = overrides.method ?? 'POST'
  const path = overrides.path ?? '/api/customers/{customerId}/notes'
  return {
    key: overrides.key ?? `${method} ${path}`,
    service_key: 'crm-java',
    service_name: 'crm-java',
    method,
    path,
    tag: 'customers',
    tags: ['customers'],
    summary: '创建客户跟进记录',
    description: '',
    operation_id: 'createCustomerNote',
    protocol: 'http',
    parameters: [
      {
        name: 'customerId',
        location: 'path',
        required: true,
        param_type: 'integer',
        description: '',
        example: '42',
        schema_definition: { type: 'integer' },
      },
      {
        name: 'notify',
        location: 'query',
        required: false,
        param_type: 'boolean',
        description: '',
        example: 'true',
        schema_definition: { type: 'boolean' },
      },
      {
        name: 'X-Tenant',
        location: 'header',
        required: true,
        param_type: 'string',
        description: '',
        example: 'acme',
        schema_definition: { type: 'string' },
      },
    ],
    request_body_required: true,
    request_content_type: 'application/json',
    request_schema: { type: 'object', properties: { content: { type: 'string' } } },
    request_example: null,
    responses: [],
    auth_required: false,
    auth_schemes: [],
    source_origin: 'openapi',
    source_files: [],
    framework: 'spring',
    review_status: 'confirmed',
    warnings: [],
    ...overrides,
  }
}

function makeCaseSummary(overrides: Partial<UrlRunCaseSummary> = {}): UrlRunCaseSummary {
  return {
    case_id: 'case-1',
    case_name: '创建客户跟进正向校验',
    category: 'functional',
    status: 'passed',
    http_status: 201,
    latency_ms: 35,
    error_kind: null,
    rounds: [],
    ...overrides,
  }
}

function makeProjectCase(overrides: Partial<ProjectCase> = {}): ProjectCase {
  return {
    id: 'case-1',
    project_id: 'proj-1',
    endpoint_key: 'POST /api/customers/{customerId}/notes',
    name: '创建客户跟进正向校验',
    category: 'functional',
    basis: 'contract',
    approval_status: 'approved',
    request_spec: {
      method: 'POST',
      path: '/api/customers/88/notes',
      headers: { Authorization: 'Bearer tok-123', 'X-Trace': 'trace-9' },
      query: { notify: 'true', lang: 'zh' },
      body: { content: '回访客户', priority: 1 },
    },
    assertions: [],
    extracts: [],
    notes: '',
    source_evidence: [],
    created_at: '2026-12-04T10:00:00Z',
    updated_at: '2026-12-04T10:00:00Z',
    ...overrides,
  }
}

function makeHttpHistory(overrides: Partial<ConsoleHistory> = {}): ConsoleHistory {
  return {
    id: 'http-1',
    method: 'POST',
    url: 'http://127.0.0.1:8081/api/orders',
    request_headers: { 'X-Trace': '1' },
    body_mode: 'json',
    body_preview: '{"item":"book"}',
    ok: true,
    status_code: 200,
    elapsed_ms: 55,
    error_kind: null,
    error_message: null,
    response_headers: { 'content-type': ['application/json'] },
    response_preview: '{"ok":true}',
    response_bytes: 11,
    created_at: '2026-12-04T10:00:00Z',
    status: 'completed',
    ...overrides,
  }
}

function makeHttpDetail(overrides: Partial<ConsoleHistoryDetail> = {}): ConsoleHistoryDetail {
  return {
    ...makeHttpHistory(),
    request_body: '{"item":"book"}',
    sub_cases: [],
    ...overrides,
  }
}

function makeStreamHistory(overrides: Partial<StreamHistory> = {}): StreamHistory {
  return {
    id: 'ws-1',
    kind: 'websocket',
    url: 'ws://127.0.0.1:8081/api/ws/chat',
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
    event_count: 3,
    byte_count: 64,
    sent_count: 1,
    truncated_count: 0,
    settings: {},
    opened_at: '2026-12-04T10:00:00Z',
    closed_at: '2026-12-04T10:00:02Z',
    created_at: '2026-12-04T10:00:00Z',
    ...overrides,
  }
}

function makeModelDetail(id: string, status: ModelTestRunDetail['status'] = 'completed'): ModelTestRunDetail {
  return {
    id,
    source: 'manual',
    title: `探测 ${id}`,
    badge: null,
    status,
    base_url: 'https://api.example.com/v1',
    protocol: 'openai',
    resolved_protocol: 'openai',
    used_saved_key: false,
    checks: ['availability'],
    target_models: ['gpt-4o'],
    total_rounds: 1,
    completed_rounds: status === 'completed' ? 1 : 0,
    cooldown_ms: 500,
    timeout_seconds: 25,
    concurrency: 4,
    summary_text: '完成探测',
    summary: {
      total_models: 1,
      tested_count: 1,
      available_count: 1,
      unavailable_count: 0,
      error_count: 0,
      tool_supported_count: 1,
      streaming_supported_count: 1,
      structured_output_supported_count: 1,
      total_cases: 1,
      completed_cases: status === 'completed' ? 1 : 0,
      avg_latency_ms: 120,
      avg_ttft_ms: 45,
    },
    error_kind: null,
    error_message: null,
    created_at: '2026-12-04T10:00:00Z',
    finished_at: status === 'completed' ? '2026-12-04T10:00:03Z' : null,
    discover_meta: null,
    models_snapshot: [],
    sub_cases: [],
  }
}

describe('solo-test handoff, background run continuity, and execution results open actions', () => {
  const mounted: VueWrapper[] = []

  function trackMount<T extends VueWrapper>(wrapper: T): T {
    mounted.push(wrapper)
    return wrapper
  }

  beforeEach(() => {
    vi.resetAllMocks()
    stubMatchMedia()
    routerMocks.push.mockResolvedValue(undefined)
    routerMocks.replace.mockResolvedValue(undefined)
    workbenchApiMocks.acceptanceReportUrl.mockImplementation((id: string) => `/api/acceptance-runs/${id}/report`)
    routeState.path = '/request'
    routeState.params = {}
    routeState.query = {}
    window.localStorage.clear()
    endpointMocks.listConsoleHistory.mockResolvedValue({ items: [] })
    endpointMocks.getActiveConsoleRuns.mockResolvedValue({ items: [] })
    endpointMocks.listStreams.mockResolvedValue({ items: [] })
    endpointMocks.getActiveStreams.mockResolvedValue({ items: [], manual_sessions: [], ai_suites: [] })
    endpointMocks.listModelTestRuns.mockResolvedValue({ items: [], page: { limit: 50, offset: 0, total: 0 } })
    endpointMocks.getActiveModelTestRuns.mockResolvedValue({ items: [] })
    endpointMocks.getLLMConfig.mockResolvedValue(null)
    workbenchApiMocks.listProjectOverviews.mockResolvedValue({ items: [], page: { limit: 100, offset: 0, total: 0 } })
    workbenchApiMocks.listProjectTargets.mockResolvedValue([])
    workbenchApiMocks.listAcceptanceRuns.mockResolvedValue([])
  })

  afterEach(() => {
    vi.useRealTimers()
    while (mounted.length) {
      mounted.pop()?.unmount()
    }
  })

  it('builds accurate solo-test handoff payloads and confirmation copy for HTTP, SSE, WebSocket, and Model Testing', () => {
    const httpTarget = makeTarget()
    const httpEp = makeEndpoint()
    const httpCase = makeCaseSummary()
    const projectCase = makeProjectCase()

    expect(resolveSoloTestScope(httpEp, httpTarget)).toBe('console')
    expect(buildSoloTestConfirmMessage('接口测试页')).toBe('是否跳转到接口测试页进行单独测试？')
    expect(buildSoloTestConfirmMessage('长连接测试页')).toBe('是否跳转到长连接测试页进行单独测试？')
    expect(buildSoloTestConfirmMessage('大模型测试页')).toBe('是否跳转到大模型测试页进行单独测试？')

    const httpHandoff = buildSoloTestHandoff({
      target: httpTarget,
      endpoint: httpEp,
      caseSummary: httpCase,
      projectCase,
    })
    expect(httpHandoff.scope).toBe('console')
    expect(httpHandoff.routePath).toBe('/request')
    expect(httpHandoff.pageName).toBe('接口测试页')
    if (httpHandoff.scope === 'console') {
      expect(httpHandoff.method).toBe('POST')
      expect(httpHandoff.url).toBe('http://127.0.0.1:8081/api/customers/88/notes?notify=true&lang=zh')
      expect(httpHandoff.headers).toMatchObject({
        Authorization: 'Bearer tok-123',
        'X-Trace': 'trace-9',
      })
      expect(httpHandoff.bodyMode).toBe('json')
      expect(JSON.parse(httpHandoff.body)).toEqual({ content: '回访客户', priority: 1 })
    }

    const wsEp = makeEndpoint({
      key: 'WEBSOCKET /api/ws/chat',
      method: 'WEBSOCKET',
      path: '/api/ws/chat',
      protocol: 'websocket',
    })
    const wsCaseSpec = makeProjectCase({
      id: 'case-ws',
      endpoint_key: wsEp.key,
      name: '聊天室心跳校验',
      request_spec: {
        method: 'WEBSOCKET',
        path: '/api/ws/chat',
        query: { room: 'lobby' },
        headers: { 'X-Token': 'abc', 'Sec-WebSocket-Protocol': 'chat.v1' },
        body: ['{"type":"ping"}', 'hello'],
      },
    })
    const wsHandoff = buildSoloTestHandoff({
      target: makeTarget({ base_url: 'https://chat.example.com' }),
      endpoint: wsEp,
      caseSummary: makeCaseSummary({ case_id: 'case-ws', case_name: '聊天室心跳校验' }),
      projectCase: wsCaseSpec,
    })
    expect(wsHandoff.scope).toBe('websocket')
    expect(wsHandoff.routePath).toBe('/long-connection')
    if (wsHandoff.scope === 'websocket') {
      expect(wsHandoff.url).toBe('wss://chat.example.com/api/ws/chat?room=lobby')
      expect(wsHandoff.subprotocols).toBe('chat.v1')
      expect(wsHandoff.scheduled).toBe('{"type":"ping"}\nhello')
      expect(wsHandoff.headers).toEqual({ 'X-Token': 'abc' })
    }
  })

  it('MultiUrlResultsFeed shows 单独测试 confirmation modal and hands off prefilled data to RequestConsole & LongConnection', async () => {
    const pinia = createPinia()
    setActivePinia(pinia)
    const workbenchRuns = useWorkbenchRunsStore()

    const target = makeTarget()
    const ep = makeEndpoint()
    const caseObj = makeCaseSummary()
    const projectCase = makeProjectCase()

    const feedWrapper = trackMount(
      mount(MultiUrlResultsFeed, {
        props: {
          projectId: 'proj-1',
          projectName: 'CRM 项目',
          checkedTargets: [target],
          endpoints: [ep],
          cases: [projectCase],
          urlSummaries: {
            [target.id]: {
              target_url_id: target.id,
              target_label: target.label,
              service_key: target.service_key,
              service_name: target.service_name,
              base_url: target.base_url || '',
              verdict: 'passed',
              passed: 1,
              failed: 0,
              skipped: 0,
              insufficient_evidence: 0,
              total_cases: 1,
              endpoints: [
                {
                  endpoint_key: ep.key,
                  method: ep.method,
                  path: ep.path,
                  summary: ep.summary,
                  status: 'passed',
                  http_status: 201,
                  passed: 1,
                  failed: 0,
                  skipped: 0,
                  insufficient_evidence: 0,
                  cases: [caseObj],
                },
              ],
            },
          },
          activeRunId: 'run-1',
          appliedSkills: [],
          runInProgress: false,
        },
        global: {
          plugins: [pinia],
          stubs: { teleport: true },
        },
      }),
    )

    // Clicking the trailing 「单独测试」 button opens the confirmation modal, not the detail modal
    await feedWrapper.find('[data-testid="btn-case-solo-test"]').trigger('click')
    await flushPromises()
    expect(feedWrapper.find('[data-testid="case-detail-modal"]').exists()).toBe(false)
    const confirmModal = feedWrapper.find('[data-testid="solo-test-confirm-modal"]')
    expect(confirmModal.exists()).toBe(true)
    expect(confirmModal.text()).toContain('是否跳转到接口测试页进行单独测试？')

    await feedWrapper.find('[data-testid="btn-confirm-solo-test"]').trigger('click')
    await flushPromises()
    const emitted = feedWrapper.emitted('solo-test')
    expect(emitted).toHaveLength(1)
    const soloPayload = emitted![0][0] as { handoff: ReturnType<typeof buildSoloTestHandoff> }
    workbenchRuns.setSoloPrefill(soloPayload.handoff)

    // Mounting RequestConsole automatically fills the form and is immediately ready to click 发送
    let capturedRunInput: Record<string, unknown> | null = null
    endpointMocks.startConsoleRun.mockImplementation(async (input: Record<string, unknown>) => {
      capturedRunInput = input
      const summary: ConsoleRunSummary = {
        id: 'run-solo-1',
        source: 'manual',
        title: null,
        badge: null,
        status: 'running',
        stage: 'executing',
        method: 'POST',
        url: String(input.url),
        ok: false,
        status_code: null,
        elapsed_ms: 0,
        error_kind: null,
        error_message: null,
        total_rounds: 1,
        current_round: 1,
        total_cases: 1,
        completed_cases: 0,
        cooldown_ms: 500,
        cooldown_remaining_ms: null,
        summary: null,
        created_at: '2026-12-04T10:00:00Z',
      }
      return summary
    })
    endpointMocks.followConsoleRun.mockResolvedValue({
      type: 'result',
      result: {
        ok: true,
        history_id: 'run-solo-1',
        response: {
          status: 201,
          headers: {},
          body: '{"id":1}',
          truncated: false,
          bytes: 8,
          elapsed_ms: 20,
          redirects: [],
          sse: null,
        },
        error_kind: null,
        error_message: null,
      },
    })

    const consoleWrapper = trackMount(
      mount(RequestConsole, {
        global: {
          plugins: [pinia],
          stubs: { TaskChat: true },
        },
      }),
    )
    await flushPromises()

    expect((consoleWrapper.find('select').element as HTMLSelectElement).value).toBe('POST')
    const urlInput = consoleWrapper.find('input[placeholder*="http"]')
    expect((urlInput.element as HTMLInputElement).value).toBe(
      'http://127.0.0.1:8081/api/customers/88/notes?notify=true&lang=zh',
    )
    expect(useToastStore().items.some((t) => t.title.includes('已自动填入单独测试数据'))).toBe(true)

    const sendBtn = consoleWrapper.findAll('button').find((b) => b.text().trim() === '发送')
    expect(sendBtn).toBeDefined()
    await sendBtn!.trigger('click')
    await flushPromises()

    expect(endpointMocks.startConsoleRun).toHaveBeenCalledTimes(1)
    expect(capturedRunInput).toMatchObject({
      method: 'POST',
      url: 'http://127.0.0.1:8081/api/customers/88/notes?notify=true&lang=zh',
      body_mode: 'json',
    })
    expect((capturedRunInput as { headers: Record<string, string> }).headers).toMatchObject({
      Authorization: 'Bearer tok-123',
      'X-Trace': 'trace-9',
    })

    // Also verify WebSocket solo-test prefill in LongConnection
    const wsHandoff = buildSoloTestHandoff({
      target: makeTarget({ base_url: 'http://127.0.0.1:8081' }),
      endpoint: makeEndpoint({
        key: 'WEBSOCKET /api/ws/chat',
        method: 'WEBSOCKET',
        path: '/api/ws/chat',
        protocol: 'websocket',
      }),
      caseSummary: makeCaseSummary({ case_id: 'case-ws', case_name: 'WS 回显测试' }),
      projectCase: makeProjectCase({
        id: 'case-ws',
        endpoint_key: 'WEBSOCKET /api/ws/chat',
        request_spec: {
          method: 'WEBSOCKET',
          path: '/api/ws/chat',
          query: { room: 'qa' },
          headers: { 'X-Client': 'solo', 'Sec-WebSocket-Protocol': 'echo.v1' },
          body: ['{"type":"ping"}'],
        },
      }),
    })
    workbenchRuns.setSoloPrefill(wsHandoff)

    let capturedStreamInput: Record<string, unknown> | null = null
    endpointMocks.startStream.mockImplementation(async (input: Record<string, unknown>) => {
      capturedStreamInput = input
      const created: StreamSession = {
        id: 'ws-solo-1',
        kind: 'websocket',
        url: String(input.url),
        status: 'open',
        finished: false,
        stop_reason: null,
        error_kind: null,
        error_message: null,
        http_status: 101,
        content_type: null,
        subprotocol: 'echo.v1',
        close_code: null,
        close_reason: null,
        event_count: 1,
        byte_count: 16,
        sent_count: 0,
        truncated_count: 0,
        opened_at: '2026-12-04T10:00:00Z',
        closed_at: null,
      }
      return created
    })
    endpointMocks.readStream.mockResolvedValue({
      session: { id: 'ws-solo-1', kind: 'websocket', url: 'ws://127.0.0.1:8081/api/ws/chat?room=qa', status: 'closed', finished: true },
      events: [],
      next_cursor: 0,
      has_more: false,
      finished: true,
    })

    const wsWrapper = trackMount(
      mount(LongConnection, {
        global: {
          plugins: [pinia],
          stubs: { TaskChat: true },
        },
      }),
    )
    await flushPromises()

    const connectBtn = wsWrapper.findAll('button').find((b) => b.text().includes('开始连接'))
    expect(connectBtn).toBeDefined()
    await connectBtn!.trigger('click')
    await flushPromises()

    expect(endpointMocks.startStream).toHaveBeenCalledTimes(1)
    expect(capturedStreamInput).toMatchObject({
      kind: 'websocket',
      url: 'ws://127.0.0.1:8081/api/ws/chat?room=qa',
      subprotocols: ['echo.v1'],
      send: ['{"type":"ping"}'],
    })
  })

  it('persists active run handles if user exits page while startConsoleRun / startStream is still in-flight, and detached history poller refreshes until completion', async () => {
    vi.useFakeTimers()
    const pinia = createPinia()
    setActivePinia(pinia)
    const workbenchRuns = useWorkbenchRunsStore()
    const consoleStore = useConsoleWorkbenchStore()

    let resolveStartRun!: (value: ConsoleRunSummary) => void
    endpointMocks.startConsoleRun.mockImplementation(
      () =>
        new Promise<ConsoleRunSummary>((resolve) => {
          resolveStartRun = resolve
        }),
    )

    const consoleWrapper = trackMount(
      mount(RequestConsole, {
        global: { plugins: [pinia], stubs: { TaskChat: true } },
      }),
    )
    await flushPromises()

    const sendBtn = consoleWrapper.findAll('button').find((b) => b.text().trim() === '发送')
    await sendBtn!.trigger('click')
    // User exits the test page immediately while POST /api/console/runs is still in-flight
    consoleWrapper.unmount()
    mounted.pop()

    resolveStartRun({
      id: 'run-inflight-1',
      source: 'manual',
      title: null,
      badge: null,
      status: 'running',
      stage: 'executing',
      method: 'GET',
      url: 'http://127.0.0.1:8002/health',
      ok: false,
      status_code: null,
      elapsed_ms: 0,
      error_kind: null,
      error_message: null,
      total_rounds: 1,
      current_round: 1,
      total_cases: 1,
      completed_cases: 0,
      cooldown_ms: 500,
      cooldown_remaining_ms: null,
      summary: null,
      created_at: '2026-12-04T10:00:00Z',
    })
    await flushPromises()

    expect(workbenchRuns.activeRunId.console).toBe('run-inflight-1')
    expect(consoleStore.activeRunId).toBe('run-inflight-1')
    expect(endpointMocks.cancelConsoleRun).not.toHaveBeenCalled()

    // Now test detached polling: console history contains a running record NOT currently followed
    endpointMocks.listConsoleHistory.mockReset()
    endpointMocks.listConsoleHistory
      .mockResolvedValueOnce({
        items: [makeHttpHistory({ id: 'bg-run-1', status: 'running', ok: false, status_code: null })],
      })
      .mockResolvedValueOnce({
        items: [makeHttpHistory({ id: 'bg-run-1', status: 'completed', ok: true, status_code: 200 })],
      })
    // Open a different history record via query so bg-run-1 is detached
    endpointMocks.readConsoleHistory.mockResolvedValue(
      makeHttpDetail({ id: 'done-1', url: 'http://127.0.0.1:8081/done', status: 'completed', ok: true, status_code: 200 }),
    )
    routeState.path = '/request'
    routeState.query = { historyId: 'done-1' }

    const consoleWrapper2 = trackMount(
      mount(RequestConsole, {
        global: { plugins: [pinia], stubs: { TaskChat: true } },
      }),
    )
    await flushPromises()
    expect(endpointMocks.listConsoleHistory).toHaveBeenCalledTimes(1)
    expect(consoleWrapper2.text()).toContain('运行中')

    // Advance detached poll timer -> background run refreshes to 200 completed and timer stops
    await vi.advanceTimersByTimeAsync(2600)
    await flushPromises()
    expect(endpointMocks.listConsoleHistory).toHaveBeenCalledTimes(2)
    expect(consoleWrapper2.text()).toContain('200')

    await vi.advanceTimersByTimeAsync(6000)
    await flushPromises()
    expect(endpointMocks.listConsoleHistory).toHaveBeenCalledTimes(2)
  })

  it('opens specific history records via ?historyId= on RequestConsole, LongConnection (beyond top 20), and ModelTestingView without being clobbered by another active run', async () => {
    const pinia = createPinia()
    setActivePinia(pinia)

    // 1. LongConnection opening an older history record (not in top 20 list) via ?historyId=
    endpointMocks.listStreams.mockResolvedValue({ items: [] })
    endpointMocks.getActiveStreams.mockResolvedValue({
      items: [
        {
          id: 'ws-other-active',
          kind: 'manual',
          url: 'ws://127.0.0.1:8081/other',
          status: 'open',
          stage: 'open',
          source: 'manual',
          title: null,
          badge: null,
          current_round: 1,
          total_rounds: 1,
          completed_cases: 0,
          total_cases: 1,
          cooldown_ms: 0,
          cooldown_remaining_ms: null,
        },
      ],
      manual_sessions: [],
      ai_suites: [],
    })
    endpointMocks.readStreamInputs.mockResolvedValue({
      url: 'ws://127.0.0.1:8081/older-record',
      request_headers: { 'X-Old': '1' },
      subprotocols: ['v1'],
      scheduled_messages: ['hello-old'],
    })
    endpointMocks.readStream.mockResolvedValue({
      session: {
        id: 'ws-old-99',
        kind: 'websocket',
        url: 'ws://127.0.0.1:8081/older-record',
        status: 'closed',
        finished: true,
        stop_reason: 'client_stopped',
        error_kind: null,
        error_message: null,
        http_status: 101,
        content_type: null,
        subprotocol: 'v1',
        close_code: 1000,
        close_reason: null,
        event_count: 1,
        byte_count: 9,
        sent_count: 1,
        truncated_count: 0,
        opened_at: '2026-12-04T09:00:00Z',
        closed_at: '2026-12-04T09:00:05Z',
      },
      events: [
        {
          sequence: 1,
          direction: 'in',
          kind: 'text',
          event_name: null,
          data: 'old-frame',
          data_bytes: 9,
          truncated: false,
          elapsed_ms: 10,
        },
      ],
      next_cursor: 1,
      has_more: false,
      finished: true,
    })

    routeState.path = '/long-connection'
    routeState.query = { historyId: 'ws-old-99' }
    const wsWrapper = trackMount(
      mount(LongConnection, {
        global: { plugins: [pinia], stubs: { TaskChat: true } },
      }),
    )
    await flushPromises()

    expect(endpointMocks.readStreamInputs).toHaveBeenCalledWith('ws-old-99', expect.anything())
    expect(useStreamWorkbenchStore().activeHistoryId).toBe('ws-old-99')
    expect(wsWrapper.text()).toContain('old-frame')
    expect(endpointMocks.getActiveStreams).not.toHaveBeenCalled()

    // 2. ModelTestingView opening completed ?historyId=mt-target when another run mt-other is active
    const targetDetail = makeModelDetail('mt-target', 'completed')
    endpointMocks.listModelTestRuns.mockResolvedValue({
      items: [makeModelDetail('mt-other', 'running'), targetDetail],
      page: { limit: 50, offset: 0, total: 2 },
    })
    endpointMocks.getModelTestRun.mockResolvedValue(targetDetail)
    endpointMocks.getActiveModelTestRuns.mockResolvedValue({
      items: [
        {
          id: 'mt-other',
          source: 'manual',
          title: '其他运行中探测',
          badge: null,
          status: 'running',
          stage: 'executing',
          base_url: 'https://other.example.com/v1',
          protocol: 'openai',
          current_round: 1,
          total_rounds: 1,
          completed_rounds: 0,
          total_cases: 2,
          completed_cases: 1,
          cooldown_ms: 500,
          cooldown_remaining_ms: null,
          created_at: '2026-12-04T10:00:00Z',
        },
      ],
    })

    routeState.path = '/model-testing'
    routeState.query = { historyId: 'mt-target' }
    trackMount(
      mount(ModelTestingView, {
        global: { plugins: [pinia], stubs: { TaskChat: true } },
      }),
    )
    await flushPromises()

    expect(endpointMocks.getModelTestRun).toHaveBeenCalledWith('mt-target', expect.anything())
    expect(useModelTestingWorkbenchStore().activeHistoryId).toBe('mt-target')
    expect(endpointMocks.followModelTestRun).not.toHaveBeenCalled()
  })

  it('HistoryView shows running HTTP banner (not error), filters running separately, auto-refreshes silently while active, and navigates via all open buttons', async () => {
    vi.useFakeTimers()
    const pinia = createPinia()
    setActivePinia(pinia)

    const runningHttp = makeHttpHistory({
      id: 'http-running',
      url: 'http://127.0.0.1:8081/slow',
      status: 'running',
      ok: false,
      status_code: null,
      elapsed_ms: 0,
    })
    const completedHttp = makeHttpHistory({
      id: 'http-running',
      url: 'http://127.0.0.1:8081/slow',
      status: 'completed',
      ok: true,
      status_code: 200,
      elapsed_ms: 1200,
    })

    endpointMocks.listConsoleHistory
      .mockResolvedValueOnce({ items: [runningHttp] })
      .mockResolvedValueOnce({ items: [completedHttp] })
    endpointMocks.listStreams.mockResolvedValue({
      items: [makeStreamHistory({ id: 'ws-live', status: 'open', stop_reason: null })],
    })
    endpointMocks.readStream.mockResolvedValue({
      session: { id: 'ws-live', kind: 'websocket', url: 'ws://127.0.0.1:8081/api/ws/chat', status: 'open', finished: false },
      events: [],
      next_cursor: 0,
      has_more: false,
      finished: false,
    })

    const wrapper = trackMount(
      mount(HistoryView, {
        global: { plugins: [pinia] },
      }),
    )
    await flushPromises()

    // Running HTTP should NOT match error filter, and SHOULD match running filter
    const statusSelect = wrapper.find('select.filter-status')
    await statusSelect.setValue('error')
    expect(wrapper.findAll('.list .row')).toHaveLength(0)

    await statusSelect.setValue('running')
    expect(wrapper.findAll('.list .row')).toHaveLength(1)
    expect(wrapper.find('.list .row .running-dot').exists()).toBe(true)

    await wrapper.find('.list .row').trigger('click')
    await flushPromises()
    expect(wrapper.find('.detail-running').exists()).toBe(true)
    expect(wrapper.find('.detail-error').exists()).toBe(false)
    expect(wrapper.find('[data-testid="btn-open-http-page"]').text()).toContain('在接口测试页打开')

    // Silent auto-refresh ticks because there are active runs
    await vi.advanceTimersByTimeAsync(2600)
    await flushPromises()
    expect(endpointMocks.listConsoleHistory).toHaveBeenCalledTimes(2)
    await statusSelect.setValue('all')
    expect(wrapper.find('.detail-running').exists()).toBe(false)
    expect(wrapper.find('.detail').text()).toContain('200')
  })

  it('HistoryView honors ?tab=projects query param and renders AI WebSocket sub-case events inline', async () => {
    const pinia = createPinia()
    setActivePinia(pinia)

    workbenchApiMocks.listProjectOverviews.mockResolvedValue({
      items: [
        {
          id: 'proj-alpha',
          name: 'CRM 演示项目',
          description: '完整项目列表测试',
          created_at: '2026-12-05T00:00:00Z',
          endpoint_count: 12,
          pending_endpoints_count: 0,
          latest_catalog_version: 1,
          latest_catalog_title: 'CRM API',
          latest_source_type: 'openapi',
          latest_imported_at: '2026-12-05T00:00:00Z',
          environments_count: 1,
          cases_count: 12,
          approved_cases_count: 12,
          needs_review_cases_count: 0,
          scenarios_count: 1,
          acceptance_runs_count: 1,
          last_acceptance_run_id: 'run-1',
          last_acceptance_verdict: 'passed',
          last_acceptance_status: 'completed',
          last_acceptance_at: '2026-12-05T00:10:00Z',
          target_urls_count: 2,
          unbound_targets_count: 0,
        },
      ],
    })
    endpointMocks.listStreams.mockResolvedValue({
      items: [
        makeStreamHistory({
          id: 'ws-ai-suite',
          source: 'ai',
          badge: 'AI 测试',
          status: 'passed',
          event_count: 2,
          sub_case_count: 1,
        }),
      ],
    })
    endpointMocks.readStream.mockResolvedValue({
      session: {
        id: 'ws-ai-suite',
        kind: 'websocket',
        url: 'ws://127.0.0.1:8081/api/ws/chat',
        status: 'passed',
        finished: true,
      },
      events: [],
      next_cursor: 0,
      has_more: false,
      finished: true,
    })
    endpointMocks.listStreamSubCases.mockResolvedValue({
      session_id: 'ws-ai-suite',
      items: [
        {
          id: 'sub-1',
          round_index: 1,
          case_index: 0,
          label: '第 1 轮 · 握手回显',
          status: 'passed',
          event_count: 2,
        },
      ],
      total: 1,
    })
    endpointMocks.getStreamSubCase.mockResolvedValue({
      session_id: 'ws-ai-suite',
      case_id: 'sub-1',
      events: [
        {
          session_id: 'sub-1',
          sequence: 1,
          direction: 'in',
          kind: 'text',
          event_name: null,
          data: '{"pong":true}',
          data_bytes: 13,
          truncated: false,
          elapsed_ms: 14,
        },
      ],
    })

    routeState.path = '/history'
    routeState.query = { tab: 'projects' }
    const wrapper = trackMount(
      mount(HistoryView, {
        global: { plugins: [pinia] },
      }),
    )
    await flushPromises()

    // Projects tab should be active immediately from query.tab=projects
    const activeTab = wrapper.find('.tabs .tab-active')
    expect(activeTab.text()).toContain('项目列表')
    expect(wrapper.find('.list').text()).toContain('CRM 演示项目')

    // Switch to stream tab and verify AI suite sub-case events are loaded inline
    const streamTab = wrapper.findAll('.tabs .tab').find(b => b.text().includes('长连接会话'))
    await streamTab!.trigger('click')
    await flushPromises()
    await wrapper.find('.list .row').trigger('click')
    await flushPromises()

    expect(endpointMocks.listStreamSubCases).toHaveBeenCalledWith('ws-ai-suite', expect.anything())
    expect(wrapper.find('.detail').text()).toContain('第 1 轮 · 握手回显')
    expect(wrapper.find('.detail').text()).toContain('{"pong":true}')
  })

  it('renders WEBSOCKET endpoints in MultiUrlResultsFeed, buckets HTTP 101 as 1xx, and keeps ConsoleRequestEditor samples single-row', async () => {
    const { buildWorkbenchAnalytics } = await import('@/lib/testAnalytics')
    const { CONSOLE_SAMPLES } = await import('@/lib/consoleHelpers')
    const ConsoleRequestEditor = (await import('@/components/console/ConsoleRequestEditor.vue')).default

    // 1. ConsoleRequestEditor renders concise single-row sample chips with URL title hints
    const editor = trackMount(
      mount(ConsoleRequestEditor, {
        props: {
          form: {
            method: 'GET',
            url: 'http://127.0.0.1:8081/api/customer/list',
            bodyMode: 'none',
            body: '',
          },
          headerRows: [],
          tab: 'body',
          activeHistoryId: null,
          urlPrefix: 'http://',
          sending: false,
          restoringHistory: false,
          headerCount: 0,
          isReadOnlyReplay: false,
          readonlyReplay: null,
          activeSubCase: null,
          readonlyStatusBadge: null,
          activeRunId: null,
          cancellingRun: false,
        },
      }),
    )
    const chips = editor.findAll('.samples .sample-chip')
    expect(chips.length).toBe(CONSOLE_SAMPLES.length)
    expect(chips[0].attributes('title')).toContain('127.0.0.1:8081')
    expect(chips.every(c => c.text().length <= 12)).toBe(true)

    // 2. MultiUrlResultsFeed displays WEBSOCKET endpoint as WS, renders WS 101, and hands off messages to /long-connection
    const pinia = createPinia()
    setActivePinia(pinia)
    const workbenchRuns = useWorkbenchRunsStore()
    const target = makeTarget()
    const wsEp = makeEndpoint({
      key: 'WEBSOCKET /api/ws/chat',
      method: 'WEBSOCKET',
      path: '/api/ws/chat',
      summary: '实时双向对话（WebSocket）',
      protocol: 'websocket',
      request_example: ['{"type":"ping"}', '{"type":"peers"}'],
    })
    const wsCase = makeProjectCase({
      id: 'case-ws-1',
      endpoint_key: wsEp.key,
      name: '实时双向对话 · WebSocket 握手与消息收发验证',
      request_spec: {
        method: 'WEBSOCKET',
        protocol: 'websocket',
        path: '/api/ws/chat',
        query: { room: 'lobby', name: 'API测试端' },
        headers: {},
        body: null,
        messages: ['{"type":"ping"}', '{"type":"peers"}'],
        expect_handshake_status: 101,
        assertions: [],
        extract: [],
        depends_on: [],
        always_run: false,
      },
    })
    const wsSummary = makeCaseSummary({
      case_id: 'case-ws-1',
      case_name: wsCase.name,
      status: 'passed',
      http_status: 101,
      latency_ms: 140,
      rounds: [
        {
          round_index: 0,
          status: 'passed',
          http_status: 101,
          latency_ms: 140,
          error_kind: null,
          assertions: [
            {
              kind: 'ws_handshake',
              pointer: '',
              expected: 101,
              actual: 101,
              passed: true,
              message: 'WebSocket 握手升级成功（HTTP 101）',
            },
          ],
        },
      ],
    })
    const urlSummary = {
      target_url_id: target.id,
      service_key: target.service_key,
      service_name: target.service_name,
      label: target.label,
      base_url: target.base_url || '',
      status: 'completed',
      verdict: 'passed' as const,
      passed: 1,
      failed: 0,
      skipped: 0,
      insufficient_evidence: 0,
      total_cases: 1,
      endpoint_count: 1,
      endpoints: [
        {
          endpoint_key: wsEp.key,
          method: 'WEBSOCKET',
          path: wsEp.path,
          summary: wsEp.summary,
          status: 'passed' as const,
          http_status: 101,
          passed: 1,
          failed: 0,
          skipped: 0,
          insufficient_evidence: 0,
          cases: [wsSummary],
        },
      ],
    }

    const feed = trackMount(
      mount(MultiUrlResultsFeed, {
        props: {
          projectId: 'proj-ws',
          projectName: 'CRM 项目',
          checkedTargets: [target],
          endpoints: [wsEp],
          cases: [wsCase],
          urlSummaries: { [target.id]: urlSummary },
          activeRunId: null,
          appliedSkills: [],
          runInProgress: false,
          selectedEndpointsByUrl: { [target.id]: [wsEp.key] },
        },
        global: {
          plugins: [pinia],
          stubs: { teleport: true },
        },
      }),
    )
    expect(feed.find('.ep-method').text()).toBe('WS')
    expect(feed.find('.ep-path').text()).toBe('/api/ws/chat')
    expect(feed.find('.case-net').text()).toContain('WS 101')

    await feed.find('[data-testid="btn-case-solo-test"]').trigger('click')
    await flushPromises()
    const confirmModal = feed.find('[data-testid="solo-test-confirm-modal"]')
    expect(confirmModal.exists()).toBe(true)
    expect(confirmModal.text()).toContain('是否跳转到长连接测试页进行单独测试？')
    await feed.find('[data-testid="btn-confirm-solo-test"]').trigger('click')
    await flushPromises()
    const emitted = feed.emitted('solo-test')
    expect(emitted).toHaveLength(1)
    const soloPayload = emitted![0][0] as { handoff: ReturnType<typeof buildSoloTestHandoff> }
    workbenchRuns.setSoloPrefill(soloPayload.handoff)
    const prefill = workbenchRuns.consumeSoloPrefill('websocket')
    expect(prefill).not.toBeNull()
    if (prefill && prefill.scope === 'websocket') {
      expect(prefill.url).toBe('ws://127.0.0.1:8081/api/ws/chat?room=lobby&name=API%E6%B5%8B%E8%AF%95%E7%AB%AF')
      expect(prefill.scheduled).toBe('{"type":"ping"}\n{"type":"peers"}')
    }

    // 3. Analytics buckets HTTP 101 under 1xx instead of none/no-response
    const analytics = buildWorkbenchAnalytics(null, [urlSummary])
    const b1xx = analytics.httpBuckets.find(b => b.key === '1xx')
    expect(b1xx).toBeDefined()
    expect(b1xx!.count).toBe(1)
    expect(b1xx!.codes[0]).toEqual({ code: '101', count: 1 })
    const bNone = analytics.httpBuckets.find(b => b.key === 'none')
    expect(bNone!.count).toBe(0)
  })
})
