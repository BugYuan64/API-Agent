import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { defineComponent, h, type PropType } from 'vue'
import type {
  AssistantRunBoundPayload,
  CaseLinkBlock,
  ConsoleHistory,
  ConsoleHistoryDetail,
  ConsoleLiveFrame,
  ConsoleRequestInput,
  ConsoleSubCase,
} from '@/api/types'
import HistoryList, { type HistoryEntry } from '@/components/HistoryList.vue'
import UrlInput from '@/components/UrlInput.vue'
import { consoleSettings, resetTestSettings } from '@/lib/testSettings'
import { useConsoleWorkbenchStore } from '@/stores/consoleWorkbench'
import { useWorkbenchRunsStore } from '@/stores/workbenchRuns'
import RequestConsole from '@/views/RequestConsole.vue'

const endpointMocks = vi.hoisted(() => ({
  listConsoleHistory: vi.fn(),
  readConsoleHistory: vi.fn(),
  deleteConsoleHistory: vi.fn(),
  sendConsoleRequest: vi.fn(),
  startConsoleRun: vi.fn(),
  followConsoleRun: vi.fn(),
  cancelConsoleRun: vi.fn(),
  getActiveConsoleRuns: vi.fn(),
  getConsoleSubCase: vi.fn(),
}))

vi.mock('@/api/endpoints', () => ({
  ...endpointMocks,
}))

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
    activeCaseId: { type: String as PropType<string | null>, default: null },
  },
  emits: ['select-case', 'run-bound', 'run-completed', 'busy'],
  setup(props) {
    return () =>
      h('div', {
        class: 'mock-task-chat',
        'data-scope': props.scope,
        'data-execution-id': props.executionId ?? 'none',
        'data-draft-version': String(props.draftVersion ?? 0),
        'data-active-case-id': props.activeCaseId ?? 'none',
      })
  },
})

const mountedWrappers: VueWrapper[] = []

function mountConsole(pinia = createPinia()) {
  setActivePinia(pinia)
  const wrapper = mount(RequestConsole, {
    global: {
      plugins: [pinia],
      stubs: {
        TaskChat: TaskChatStub,
      },
    },
  })
  mountedWrappers.push(wrapper)
  return {
    wrapper,
    pinia,
    workbenchRuns: useWorkbenchRunsStore(pinia),
    consoleStore: useConsoleWorkbenchStore(pinia),
  }
}

beforeEach(() => {
  resetTestSettings()
  endpointMocks.listConsoleHistory.mockResolvedValue({ items: [] })
  endpointMocks.readConsoleHistory.mockRejectedValue(new Error('readConsoleHistory not mocked'))
  endpointMocks.deleteConsoleHistory.mockResolvedValue(null)
  endpointMocks.sendConsoleRequest.mockResolvedValue({
    ok: true,
    request: { method: 'GET', url: '' },
    response: null,
    error_kind: null,
    error_message: null,
    elapsed_ms: 1,
  })
  endpointMocks.startConsoleRun.mockImplementation(async (payload: ConsoleRequestInput) => ({
    id: 'console-run-default',
    source: 'manual',
    title: null,
    badge: null,
    status: 'completed',
    stage: 'finished',
    method: payload.method,
    url: payload.url,
    ok: true,
    status_code: 200,
    elapsed_ms: 10,
    error_kind: null,
    error_message: null,
    total_rounds: 1,
    current_round: 1,
    total_cases: 1,
    completed_cases: 1,
    cooldown_ms: 500,
    cooldown_remaining_ms: null,
    summary: null,
    created_at: '2026-11-27T10:00:00Z',
  }))
  endpointMocks.followConsoleRun.mockResolvedValue({
    type: 'done',
    run_id: 'console-run-default',
    status: 'completed',
    ok: true,
  })
  endpointMocks.cancelConsoleRun.mockResolvedValue(null)
  endpointMocks.getActiveConsoleRuns.mockResolvedValue({ items: [] })
  endpointMocks.getConsoleSubCase.mockRejectedValue(new Error('getConsoleSubCase not mocked'))
})

afterEach(() => {
  while (mountedWrappers.length > 0) {
    mountedWrappers.pop()?.unmount()
  }
})

describe('console-ai-workbench', () => {
  it('console history maps AI badge, round badge, title fallback, and running indicator accurately', async () => {
    const historyItems: ConsoleHistory[] = [
      {
        id: 'ai-running-1',
        project_id: null,
        method: 'POST',
        url: 'http://127.0.0.1:8080/api/orders',
        request_headers: {},
        body_mode: 'json',
        body_preview: null,
        ok: false,
        status_code: null,
        elapsed_ms: 0,
        error_kind: null,
        error_message: null,
        response_headers: {},
        response_preview: null,
        response_bytes: 0,
        source: 'ai',
        title: '订单边界多轮回归',
        badge: 'AI 测试',
        status: 'running',
        total_rounds: 3,
        sub_case_count: 6,
        created_at: '2026-11-27T10:00:00Z',
      },
      {
        id: 'ai-done-2',
        project_id: null,
        method: 'GET',
        url: 'http://127.0.0.1:8080/health',
        request_headers: {},
        body_mode: 'none',
        body_preview: null,
        ok: true,
        status_code: 200,
        elapsed_ms: 420,
        error_kind: null,
        error_message: null,
        response_headers: {},
        response_preview: '{"ok":true}',
        response_bytes: 11,
        source: 'ai',
        title: null,
        badge: null,
        status: 'completed',
        total_rounds: 1,
        sub_case_count: 2,
        created_at: '2026-11-27T09:59:00Z',
      },
      {
        id: 'manual-1',
        project_id: null,
        method: 'GET',
        url: 'http://127.0.0.1:8010/health',
        request_headers: {},
        body_mode: 'none',
        body_preview: null,
        ok: true,
        status_code: 200,
        elapsed_ms: 15,
        error_kind: null,
        error_message: null,
        response_headers: {},
        response_preview: 'ok',
        response_bytes: 2,
        source: 'manual',
        title: null,
        badge: null,
        status: 'completed',
        total_rounds: 1,
        sub_case_count: 0,
        created_at: '2026-11-27T09:58:00Z',
      },
    ]

    endpointMocks.listConsoleHistory.mockResolvedValue({ items: historyItems })
    const liveGate = deferred<ConsoleLiveFrame>()
    endpointMocks.followConsoleRun.mockImplementation(() => liveGate.promise)

    const { wrapper } = mountConsole()
    await flushPromises()

    const entries = wrapper.findComponent(HistoryList).props('items') as HistoryEntry[]
    expect(entries).toHaveLength(3)

    // AI running record with custom title & multi-round badge
    expect(entries[0].label).toBe('订单边界多轮回归')
    expect(entries[0].running).toBe(true)
    expect(entries[0].status).toBe('运行中')
    expect(entries[0].tone).toBe('info')
    expect(entries[0].badges).toEqual([
      { label: 'AI 测试', tone: 'info' },
      { label: '3 轮', tone: 'neutral' },
    ])

    // AI completed record without explicit title/badge falls back to method + url & default 'AI 测试'
    expect(entries[1].label).toBe('GET http://127.0.0.1:8080/health')
    expect(entries[1].running).toBe(false)
    expect(entries[1].badges).toEqual([{ label: 'AI 测试', tone: 'info' }])
    expect(entries[1].tone).toBe('success')

    // Manual completed record has no AI badge, shows method + url and status code
    expect(entries[2].label).toBe('GET http://127.0.0.1:8010/health')
    expect(entries[2].running).toBe(false)
    expect(entries[2].badges).toBeUndefined()
    expect(entries[2].status).toBe('200')
    expect(entries[2].tone).toBe('success')

    // Active run marks a matching history entry as running even if list snapshot lagged
    wrapper.findComponent(TaskChatStub).vm.$emit('run-bound', {
      scope: 'console',
      history_id: 'manual-1',
      previous_history_id: null,
      badge: null,
      title: null,
      forked: false,
    } satisfies AssistantRunBoundPayload)
    await flushPromises()

    const updatedEntries = wrapper.findComponent(HistoryList).props('items') as HistoryEntry[]
    expect(updatedEntries[2].running).toBe(true)
    expect(updatedEntries[2].status).toBe('运行中')
  })

  it('clicking a CaseLinkBlock loads sub-case snapshot and locks all request inputs; clicking 再次测试 unlocks and starts a new blank AI chat', async () => {
    const subCaseFixture: ConsoleSubCase = {
      id: 'sc-400',
      parent_id: 'hist-ai-1',
      round_index: 2,
      case_index: 1,
      label: '空用户名边界',
      method: 'POST',
      url: 'http://127.0.0.1:8080/api/user/login',
      request_headers: { 'Content-Type': 'application/json', Authorization: '[redacted]' },
      body_mode: 'json',
      request_body: '{"username":"","password":"123"}',
      ok: true,
      status_code: 400,
      elapsed_ms: 42,
      error_kind: null,
      error_message: null,
      response_headers: { 'content-type': ['application/json'] },
      response_preview: '{"error":"username required"}',
      response_bytes: 29,
      http_version: 'HTTP/1.1',
      response_reason: 'Bad Request',
      redirects: [],
      sse: null,
      assertion_summary: {
        passed: true,
        checks: [{ kind: 'status', expected: 400, actual: 400, passed: true }],
      },
      created_at: '2026-11-27T10:10:00Z',
    }

    endpointMocks.getConsoleSubCase.mockImplementation(async (historyId: string, caseId: string) => {
      expect(historyId).toBe('hist-ai-1')
      expect(caseId).toBe('sc-400')
      return subCaseFixture
    })
    endpointMocks.readConsoleHistory.mockResolvedValue({
      id: 'hist-ai-1',
      project_id: null,
      method: 'POST',
      url: 'http://127.0.0.1:8080/api/user/login',
      request_headers: {},
      body_mode: 'json',
      body_preview: null,
      request_body: null,
      ok: true,
      status_code: 400,
      elapsed_ms: 120,
      error_kind: null,
      error_message: null,
      response_headers: {},
      response_preview: null,
      response_bytes: 0,
      source: 'ai',
      title: '登录边界测试',
      badge: 'AI 测试',
      status: 'completed',
      summary: '2 轮测试完成',
      total_rounds: 2,
      sub_case_count: 1,
      sub_cases: [subCaseFixture],
      created_at: '2026-11-27T10:10:00Z',
    } satisfies ConsoleHistoryDetail)

    const { wrapper, workbenchRuns } = mountConsole()
    await flushPromises()

    const initialDraftVersion = wrapper.findComponent(TaskChatStub).props('draftVersion') as number

    // Emit CaseLinkBlock click from TaskChat
    wrapper.findComponent(TaskChatStub).vm.$emit('select-case', {
      type: 'case_link',
      scope: 'console',
      history_id: 'hist-ai-1',
      case_id: 'sc-400',
      round: 2,
      label: '空用户名边界',
      status: 'HTTP 400',
      tone: 'warning',
    } satisfies CaseLinkBlock)
    await flushPromises()

    expect(endpointMocks.getConsoleSubCase).toHaveBeenCalledTimes(1)
    expect(workbenchRuns.readonlyReplay.console).toEqual({
      historyId: 'hist-ai-1',
      caseId: 'sc-400',
      round: 2,
      label: '空用户名边界',
    })

    // Form fields reflect sub-case snapshot and are locked
    expect((wrapper.find('select.method-select').element as HTMLSelectElement).value).toBe('POST')
    expect(wrapper.find('select.method-select').attributes('disabled')).toBeDefined()
    expect(wrapper.findComponent(UrlInput).props('address')).toBe('http://127.0.0.1:8080/api/user/login')
    expect(wrapper.findComponent(UrlInput).props('disabled')).toBe(true)
    expect((wrapper.find('textarea.body-editor').element as HTMLTextAreaElement).value).toBe(
      '{"username":"","password":"123"}',
    )
    expect(wrapper.find('textarea.body-editor').attributes('disabled')).toBeDefined()
    expect(wrapper.text()).toContain('400')
    expect(wrapper.text()).toContain('username required')

    // Read-only banner & TaskChat activeCaseId rendered
    const banner = wrapper.find('.readonly-banner')
    expect(banner.exists()).toBe(true)
    expect(banner.text()).toContain('第 2 轮')
    expect(banner.text()).toContain('空用户名边界')
    expect(banner.text()).toContain('再次测试')
    expect(wrapper.findComponent(TaskChatStub).props('activeCaseId')).toBe('sc-400')
    expect(wrapper.findComponent(TaskChatStub).props('executionId')).toBe('hist-ai-1')

    // Send button, sample chips, and URL prefix updates are blocked while locked
    const sendButton = wrapper.find('.url-bar > button.btn-accent')
    expect(sendButton.attributes('disabled')).toBeDefined()
    await sendButton.trigger('click')
    wrapper.findComponent(UrlInput).vm.$emit('update:modelValue', 'https://')
    await flushPromises()
    expect(endpointMocks.startConsoleRun).not.toHaveBeenCalled()
    expect(wrapper.findComponent(UrlInput).props('modelValue')).toBe('')

    // Switch to headers tab and verify inputs & add button are locked
    const headersTab = wrapper.findAll('.tabs .tab').find(btn => btn.text().startsWith('请求头'))
    expect(headersTab).toBeDefined()
    await headersTab!.trigger('click')
    const headerInputs = wrapper.findAll('.header-table input')
    expect(headerInputs.length).toBeGreaterThanOrEqual(2)
    for (const input of headerInputs) {
      expect(input.attributes('disabled')).toBeDefined()
      expect(input.attributes('readonly')).toBeDefined()
    }
    const addHeaderBtn = wrapper.find('button.add-header')
    expect(addHeaderBtn.attributes('disabled')).toBeDefined()
    const rowCountBefore = wrapper.findAll('.header-table .header-row').length
    await addHeaderBtn.trigger('click')
    expect(wrapper.findAll('.header-table .header-row')).toHaveLength(rowCountBefore)

    // Clicking 「再次测试」 unlocks inputs, clears activeHistoryId/result, bumps draftVersion, keeps request params
    const retestBtn = banner.find('button.btn-accent')
    await retestBtn.trigger('click')
    await flushPromises()

    expect(wrapper.find('.readonly-banner').exists()).toBe(false)
    expect(workbenchRuns.readonlyReplay.console).toBeNull()
    expect(workbenchRuns.activeHistoryId.console).toBeNull()
    expect(wrapper.findComponent(UrlInput).props('disabled')).toBe(false)
    expect(wrapper.findComponent(UrlInput).props('address')).toBe('http://127.0.0.1:8080/api/user/login')
    expect((wrapper.find('select.method-select').element as HTMLSelectElement).value).toBe('POST')

    const bodyTab = wrapper.findAll('.tabs .tab').find(btn => btn.text() === '请求体')
    await bodyTab!.trigger('click')
    expect((wrapper.find('textarea.body-editor').element as HTMLTextAreaElement).value).toBe(
      '{"username":"","password":"123"}',
    )

    // TaskChat receives executionId=null, activeCaseId=null, and incremented draftVersion
    const chatProps = wrapper.findComponent(TaskChatStub).props()
    expect(chatProps.executionId).toBeNull()
    expect(chatProps.activeCaseId).toBeNull()
    expect(chatProps.draftVersion).toBe(initialDraftVersion + 1)

    // Sending works again now that inputs are unlocked
    await wrapper.find('.url-bar > button.btn-accent').trigger('click')
    await flushPromises()
    expect(endpointMocks.startConsoleRun).toHaveBeenCalledTimes(1)
  })

  it('@run-bound refreshes console history, sets activeHistoryId, exits stale read-only replay, and follows live progress', async () => {
    const liveGate = deferred<ConsoleLiveFrame>()
    let emitFrame!: (frame: ConsoleLiveFrame) => void
    const followedIds: string[] = []

    const staleSubCase: ConsoleSubCase = {
      id: 'old-c',
      parent_id: 'old-h',
      round_index: 1,
      case_index: 0,
      label: '旧用例',
      method: 'GET',
      url: 'http://127.0.0.1:8080/old',
      request_headers: {},
      body_mode: 'none',
      request_body: null,
      ok: true,
      status_code: 200,
      elapsed_ms: 10,
      error_kind: null,
      error_message: null,
      response_headers: {},
      response_preview: 'ok',
      response_bytes: 2,
      http_version: 'HTTP/1.1',
      response_reason: 'OK',
      redirects: [],
      sse: null,
      assertion_summary: null,
      created_at: '2026-11-27T10:00:00Z',
    }
    endpointMocks.getConsoleSubCase.mockResolvedValue(staleSubCase)
    endpointMocks.listConsoleHistory.mockResolvedValue({
      items: [
        {
          id: 'ai-run-99',
          project_id: null,
          method: 'GET',
          url: 'http://127.0.0.1:8080/api/items',
          request_headers: {},
          body_mode: 'none',
          body_preview: null,
          ok: false,
          status_code: null,
          elapsed_ms: 0,
          error_kind: null,
          error_message: null,
          response_headers: {},
          response_preview: null,
          response_bytes: 0,
          source: 'ai',
          title: 'AI 列表接口巡检',
          badge: 'AI 测试',
          status: 'running',
          total_rounds: 2,
          sub_case_count: 0,
          created_at: '2026-11-27T10:20:00Z',
        },
      ],
    })
    endpointMocks.followConsoleRun.mockImplementation(
      (runId: string, _signal: AbortSignal | undefined, onFrame: (frame: ConsoleLiveFrame) => void) => {
        followedIds.push(runId)
        emitFrame = onFrame
        return liveGate.promise
      },
    )

    const { wrapper, workbenchRuns } = mountConsole()
    await flushPromises()
    const listCallsAfterMount = endpointMocks.listConsoleHistory.mock.calls.length

    // Enter a stale read-only replay before AI starts a new suite
    wrapper.findComponent(TaskChatStub).vm.$emit('select-case', {
      type: 'case_link',
      scope: 'console',
      history_id: 'old-h',
      case_id: 'old-c',
      round: 1,
      label: '旧用例',
      status: 'HTTP 200',
      tone: 'success',
    } satisfies CaseLinkBlock)
    await flushPromises()
    expect(wrapper.find('.readonly-banner').exists()).toBe(true)

    wrapper.findComponent(TaskChatStub).vm.$emit('run-bound', {
      scope: 'console',
      history_id: 'ai-run-99',
      previous_history_id: 'old-h',
      badge: 'AI 测试',
      title: 'AI 列表接口巡检',
      forked: true,
      run_id: 'asst-1',
    } satisfies AssistantRunBoundPayload)
    await flushPromises()

    expect(wrapper.find('.readonly-banner').exists()).toBe(false)
    expect(workbenchRuns.activeHistoryId.console).toBe('ai-run-99')
    expect(workbenchRuns.activeRunId.console).toBe('ai-run-99')
    expect(endpointMocks.listConsoleHistory).toHaveBeenCalledTimes(listCallsAfterMount + 1)
    expect(followedIds).toEqual(['ai-run-99'])

    // Stream cooling_down frame
    emitFrame({
      type: 'cooling_down',
      run_id: 'ai-run-99',
      round: 1,
      cooldown_ms: 500,
      cooldown_remaining_ms: 300,
    })
    await flushPromises()
    expect(wrapper.text()).toContain('轮间冷却中 · 300ms')

    // Complete run with sub-cases
    liveGate.resolve({
      type: 'done',
      run_id: 'ai-run-99',
      status: 'completed',
      ok: true,
      summary: '共执行 2 条用例：全部通过',
      record: {
        id: 'ai-run-99',
        project_id: null,
        method: 'GET',
        url: 'http://127.0.0.1:8080/api/items',
        request_headers: {},
        body_mode: 'none',
        body_preview: null,
        request_body: null,
        ok: true,
        status_code: 200,
        elapsed_ms: 530,
        error_kind: null,
        error_message: null,
        response_headers: { 'content-type': ['application/json'] },
        response_preview: '[]',
        response_bytes: 2,
        source: 'ai',
        title: 'AI 列表接口巡检',
        badge: 'AI 测试',
        status: 'completed',
        summary: '共执行 2 条用例：全部通过',
        total_rounds: 2,
        sub_case_count: 1,
        sub_cases: [
          {
            id: 'sc-1',
            parent_id: 'ai-run-99',
            round_index: 1,
            case_index: 0,
            label: '默认列表',
            method: 'GET',
            url: 'http://127.0.0.1:8080/api/items',
            request_headers: {},
            body_mode: 'none',
            request_body: null,
            ok: true,
            status_code: 200,
            elapsed_ms: 15,
            error_kind: null,
            error_message: null,
            response_headers: {},
            response_preview: '[]',
            response_bytes: 2,
            http_version: 'HTTP/1.1',
            response_reason: 'OK',
            redirects: [],
            sse: null,
            assertion_summary: null,
            created_at: '2026-11-27T10:20:01Z',
          },
        ],
        created_at: '2026-11-27T10:20:00Z',
      },
    })
    await flushPromises()

    expect(workbenchRuns.activeRunId.console).toBeNull()
    expect(endpointMocks.listConsoleHistory).toHaveBeenCalledTimes(listCallsAfterMount + 2)
    expect(wrapper.findAll('.suite-case-chip')).toHaveLength(1)
    expect(wrapper.find('.suite-case-chip').text()).toContain('默认列表')
  })

  it('onBeforeUnmount NEVER cancels backend run; remount restores form draft and auto-reconnects active run via getActiveConsoleRuns + followConsoleRun', async () => {
    const sharedPinia = createPinia()
    const firstFollow = deferred<ConsoleLiveFrame>()
    const secondFollow = deferred<ConsoleLiveFrame>()
    let firstSignal: AbortSignal | undefined
    let secondOnFrame!: (frame: ConsoleLiveFrame) => void
    const followedRunIds: string[] = []

    endpointMocks.startConsoleRun.mockImplementation(async (payload: ConsoleRequestInput) => ({
      id: 'bg-console-run-1',
      source: 'manual',
      title: null,
      badge: null,
      status: 'running',
      stage: 'executing',
      method: payload.method,
      url: payload.url,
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
      created_at: '2026-11-27T10:30:00Z',
    }))
    endpointMocks.followConsoleRun.mockImplementationOnce((runId: string, signal?: AbortSignal) => {
      followedRunIds.push(runId)
      firstSignal = signal
      return firstFollow.promise
    })
    endpointMocks.getActiveConsoleRuns.mockResolvedValue({ items: [] })

    // First mount: edit form and start a persistent console run
    const first = mountConsole(sharedPinia)
    await flushPromises()

    await first.wrapper.find('select.method-select').setValue('POST')
    first.wrapper.findComponent(UrlInput).vm.$emit('update:address', 'http://127.0.0.1:8080/api/sse-stream')
    await flushPromises()
    const jsonModeBtn = first.wrapper.findAll('.mode-chip').find(btn => btn.text() === 'JSON')
    await jsonModeBtn!.trigger('click')
    await first.wrapper.find('textarea.body-editor').setValue('{"stream":true}')
    const headersTab = first.wrapper.findAll('.tabs .tab').find(btn => btn.text().startsWith('请求头'))
    await headersTab!.trigger('click')
    const headerInputs = first.wrapper.findAll('.header-table input')
    await headerInputs[0].setValue('X-Trace')
    await headerInputs[1].setValue('trace-77')

    await first.wrapper.find('.url-bar > button.btn-accent').trigger('click')
    await flushPromises()
    expect(first.workbenchRuns.activeRunId.console).toBe('bg-console-run-1')

    // Navigate away: unmount aborts local reader ONLY and preserves backend run & draft state
    first.wrapper.unmount()
    firstFollow.reject(new Error('local observer aborted'))
    await flushPromises()

    expect(firstSignal?.aborted).toBe(true)
    expect(endpointMocks.cancelConsoleRun).not.toHaveBeenCalled()
    expect(first.workbenchRuns.activeRunId.console).toBe('bg-console-run-1')
    expect(first.consoleStore.form.url).toBe('http://127.0.0.1:8080/api/sse-stream')
    expect(first.consoleStore.form.body).toBe('{"stream":true}')

    // Second mount (navigating back): restores form draft and reconnects to bg-console-run-1
    endpointMocks.getActiveConsoleRuns.mockResolvedValue({
      items: [
        {
          id: 'bg-console-run-1',
          source: 'manual',
          title: null,
          badge: null,
          status: 'running',
          stage: 'executing',
          method: 'POST',
          url: 'http://127.0.0.1:8080/api/sse-stream',
          ok: false,
          status_code: null,
          elapsed_ms: 150,
          error_kind: null,
          error_message: null,
          total_rounds: 1,
          current_round: 1,
          total_cases: 1,
          completed_cases: 0,
          cooldown_ms: 500,
          cooldown_remaining_ms: null,
          summary: null,
          created_at: '2026-11-27T10:30:00Z',
        },
      ],
    })
    endpointMocks.followConsoleRun.mockImplementationOnce(
      (runId: string, _signal: AbortSignal | undefined, onFrame: (frame: ConsoleLiveFrame) => void) => {
        followedRunIds.push(runId)
        secondOnFrame = onFrame
        return secondFollow.promise
      },
    )
    endpointMocks.cancelConsoleRun.mockImplementation(async (runId: string) => ({
      id: runId,
      status: 'cancelled',
      ok: false,
      method: 'POST',
      url: 'http://127.0.0.1:8080/api/sse-stream',
      request_headers: {},
      body_mode: 'json',
      body_preview: null,
      elapsed_ms: 200,
      error_kind: 'cancelled',
      error_message: 'cancelled',
      response_headers: {},
      response_preview: null,
      response_bytes: 0,
      created_at: '2026-11-27T10:30:00Z',
    }))

    const second = mountConsole(sharedPinia)

    // Form draft (including active headers tab and body) restored from consoleWorkbench store immediately
    expect((second.wrapper.find('select.method-select').element as HTMLSelectElement).value).toBe('POST')
    expect(second.wrapper.findComponent(UrlInput).props('address')).toBe(
      'http://127.0.0.1:8080/api/sse-stream',
    )
    const restoredHeaderInputs = second.wrapper.findAll('.header-table input')
    expect((restoredHeaderInputs[0].element as HTMLInputElement).value).toBe('X-Trace')
    expect((restoredHeaderInputs[1].element as HTMLInputElement).value).toBe('trace-77')
    const restoredBodyTab = second.wrapper.findAll('.tabs .tab').find(btn => btn.text() === '请求体')
    await restoredBodyTab!.trigger('click')
    expect((second.wrapper.find('textarea.body-editor').element as HTMLTextAreaElement).value).toBe(
      '{"stream":true}',
    )

    await flushPromises()
    expect(followedRunIds).toEqual(['bg-console-run-1', 'bg-console-run-1'])
    expect(second.wrapper.find('.stop-run-btn').exists()).toBe(true)

    // Receive live SSE event and final result after reconnect
    secondOnFrame({ type: 'sse_event', event: { event: 'delta', data: 'chunk-1' } })
    await flushPromises()
    expect(second.wrapper.find('.sse-events').text()).toContain('chunk-1')

    secondFollow.resolve({
      type: 'result',
      result: {
        ok: true,
        history_id: 'bg-console-run-1',
        request: { method: 'POST', url: 'http://127.0.0.1:8080/api/sse-stream' },
        response: {
          status: 200,
          reason: 'OK',
          http_version: 'HTTP/1.1',
          headers: { 'content-type': ['text/event-stream'] },
          body: 'data: chunk-1\n\n',
          body_bytes: 15,
          body_truncated: false,
          body_encoding: null,
          elapsed_ms: 480,
          redirects: [],
          sse: {
            events: [{ event: 'delta', data: 'chunk-1' }],
            stop_reason: 'observation_complete',
          },
        },
        error_kind: null,
        error_message: null,
        elapsed_ms: 480,
      },
    })
    await flushPromises()

    expect(second.workbenchRuns.activeRunId.console).toBeNull()
    expect(second.wrapper.find('.stop-run-btn').exists()).toBe(false)
    expect(second.wrapper.text()).toContain('200 OK')
    expect(second.wrapper.find('.sse-events').text()).toContain('chunk-1')
    expect(endpointMocks.cancelConsoleRun).not.toHaveBeenCalled()

    // Explicit stop button invokes cancelConsoleRun
    const stopGate = deferred<ConsoleLiveFrame>()
    endpointMocks.followConsoleRun.mockImplementationOnce(() => stopGate.promise)
    second.wrapper.findComponent(TaskChatStub).vm.$emit('run-bound', {
      scope: 'console',
      history_id: 'bg-stop-2',
      previous_history_id: null,
      badge: 'AI 测试',
      title: '可停止测试',
      forked: false,
    } satisfies AssistantRunBoundPayload)
    await flushPromises()

    await second.wrapper.find('.stop-run-btn').trigger('click')
    await flushPromises()
    expect(endpointMocks.cancelConsoleRun).toHaveBeenCalledWith('bg-stop-2')
    expect(second.workbenchRuns.activeRunId.console).toBeNull()
  })

  it('restoring an AI multi-round history shows sub-cases overview and selecting a sub-case enters read-only replay', async () => {
    const aiDetail: ConsoleHistoryDetail = {
      id: 'ai-multi-1',
      project_id: null,
      method: 'POST',
      url: 'http://127.0.0.1:8080/api/echo',
      request_headers: { 'Content-Type': 'application/json' },
      body_mode: 'json',
      body_preview: '{"msg":"hi"}',
      request_body: '{"msg":"hi"}',
      ok: true,
      status_code: 200,
      elapsed_ms: 610,
      error_kind: null,
      error_message: null,
      response_headers: { 'content-type': ['application/json'] },
      response_preview: '{"echo":"hi"}',
      response_bytes: 13,
      source: 'ai',
      title: 'Echo 多轮压测',
      badge: 'AI 测试',
      status: 'completed',
      summary: '共执行 2 条用例（2 轮，冷却 500 ms）：通过 2 条。',
      total_rounds: 2,
      cooldown_ms: 500,
      sub_case_count: 2,
      sub_cases: [
        {
          id: 'sc-r1',
          parent_id: 'ai-multi-1',
          round_index: 1,
          case_index: 0,
          label: '首轮正常请求',
          method: 'POST',
          url: 'http://127.0.0.1:8080/api/echo',
          request_headers: { 'Content-Type': 'application/json' },
          body_mode: 'json',
          request_body: '{"msg":"round1"}',
          ok: true,
          status_code: 200,
          elapsed_ms: 21,
          error_kind: null,
          error_message: null,
          response_headers: { 'content-type': ['application/json'] },
          response_preview: '{"echo":"round1"}',
          response_bytes: 17,
          http_version: 'HTTP/1.1',
          response_reason: 'OK',
          redirects: [],
          sse: null,
          assertion_summary: null,
          created_at: '2026-11-27T11:00:00Z',
        },
        {
          id: 'sc-r2',
          parent_id: 'ai-multi-1',
          round_index: 2,
          case_index: 0,
          label: '二轮超长边界',
          method: 'POST',
          url: 'http://127.0.0.1:8080/api/echo',
          request_headers: { 'Content-Type': 'application/json' },
          body_mode: 'json',
          request_body: '{"msg":"round2"}',
          ok: true,
          status_code: 413,
          elapsed_ms: 18,
          error_kind: null,
          error_message: null,
          response_headers: {},
          response_preview: '{"error":"too large"}',
          response_bytes: 21,
          http_version: 'HTTP/1.1',
          response_reason: 'Payload Too Large',
          redirects: [],
          sse: null,
          assertion_summary: null,
          created_at: '2026-11-27T11:00:01Z',
        },
      ],
      created_at: '2026-11-27T11:00:00Z',
    }

    endpointMocks.listConsoleHistory.mockResolvedValue({ items: [aiDetail] })
    endpointMocks.readConsoleHistory.mockResolvedValue(aiDetail)

    const { wrapper, workbenchRuns } = mountConsole()
    await flushPromises()

    wrapper.findComponent(HistoryList).vm.$emit('select', 'ai-multi-1')
    await flushPromises()

    expect(wrapper.find('.readonly-banner').exists()).toBe(false)
    expect(wrapper.find('.suite-overview').exists()).toBe(true)
    expect(wrapper.find('.suite-overview').text()).toContain('Echo 多轮压测')
    expect(wrapper.find('.suite-overview').text()).toContain('首轮正常请求')
    expect(wrapper.find('.suite-overview').text()).toContain('二轮超长边界')
    expect(wrapper.find('button.retest-btn').exists()).toBe(true)

    const subCaseButtons = wrapper.findAll('.suite-case-chip')
    expect(subCaseButtons).toHaveLength(2)
    await subCaseButtons[1].trigger('click')
    await flushPromises()

    expect(wrapper.find('.readonly-banner').exists()).toBe(true)
    expect((wrapper.find('textarea.body-editor').element as HTMLTextAreaElement).value).toBe(
      '{"msg":"round2"}',
    )
    expect(wrapper.text()).toContain('413')
    expect(workbenchRuns.readonlyReplay.console?.caseId).toBe('sc-r2')
  })

  it('RequestConsole forwards console settings including cooldownMs to buildConsoleTestContext and TaskChat, and guards unmount against backend cancel', async () => {
    const liveGate = deferred<ConsoleLiveFrame>()
    let observerSignal: AbortSignal | undefined
    endpointMocks.followConsoleRun.mockImplementation((_runId: string, signal?: AbortSignal) => {
      observerSignal = signal
      return liveGate.promise
    })

    const { wrapper } = mountConsole()
    await flushPromises()

    consoleSettings.cooldownMs = 1200
    consoleSettings.timeoutMs = 15000
    await flushPromises()

    const chatProps = wrapper.findComponent(TaskChatStub).props() as {
      settings: Record<string, unknown>
      currentTest: { settings: Record<string, unknown> }
    }
    expect(chatProps.settings.cooldownMs).toBe(1200)
    expect(chatProps.settings.timeoutMs).toBe(15000)
    expect(chatProps.currentTest.settings.cooldown_ms).toBe(1200)
    expect(chatProps.currentTest.settings.timeout_ms).toBe(15000)

    // Behavioral unmount guard: active background run observer aborts locally, NEVER calls cancelConsoleRun
    wrapper.findComponent(TaskChatStub).vm.$emit('run-bound', {
      scope: 'console',
      history_id: 'console-unmount-guard',
      previous_history_id: null,
      badge: 'AI 测试',
      title: '切页保活测试',
      forked: false,
    } satisfies AssistantRunBoundPayload)
    await flushPromises()

    wrapper.unmount()
    liveGate.reject(new Error('observer aborted'))
    await flushPromises()
    expect(observerSignal?.aborted).toBe(true)
    expect(endpointMocks.cancelConsoleRun).not.toHaveBeenCalled()
  })
})
