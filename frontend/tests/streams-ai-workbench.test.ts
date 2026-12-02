import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { defineComponent, h, type PropType } from 'vue'
import type {
  AssistantRunBoundPayload,
  CaseLinkBlock,
  StreamHistoryItem,
  StreamStartInput,
  StreamSuiteLiveFrame,
} from '@/api/types'
import HistoryList, { type HistoryEntry } from '@/components/HistoryList.vue'
import UrlInput from '@/components/UrlInput.vue'
import { resetTestSettings, webSocketSettings } from '@/lib/testSettings'
import { useStreamWorkbenchStore } from '@/stores/streamWorkbench'
import { useWorkbenchRunsStore } from '@/stores/workbenchRuns'
import LongConnection from '@/views/LongConnection.vue'

const endpointMocks = vi.hoisted(() => ({
  listStreams: vi.fn(),
  getActiveStreams: vi.fn(),
  readStreamInputs: vi.fn(),
  readStream: vi.fn(),
  listStreamSubCases: vi.fn(),
  getStreamSubCase: vi.fn(),
  followStreamSuite: vi.fn(),
  cancelStreamSuite: vi.fn(),
  startStream: vi.fn(),
  stopStream: vi.fn(),
  sendStreamMessage: vi.fn(),
  deleteStream: vi.fn(),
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
  emits: ['run-bound', 'run-completed', 'select-case', 'busy'],
  setup(props) {
    return () =>
      h('div', {
        class: 'mock-task-chat',
        'data-scope': props.scope,
        'data-active-case': props.activeCaseId ?? '',
      })
  },
})

const mountedWrappers: VueWrapper[] = []

function mountStreams(pinia = createPinia()) {
  setActivePinia(pinia)
  const wrapper = mount(LongConnection, {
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
    streamWorkbench: useStreamWorkbenchStore(pinia),
  }
}

beforeEach(() => {
  resetTestSettings()
  endpointMocks.listStreams.mockResolvedValue({ items: [] })
  endpointMocks.getActiveStreams.mockResolvedValue({
    items: [],
    manual_sessions: [],
    ai_suites: [],
  })
  endpointMocks.readStreamInputs.mockResolvedValue({
    url: 'ws://127.0.0.1:8010/ws',
    request_headers: {},
    subprotocols: [],
    scheduled_messages: [],
  })
  endpointMocks.readStream.mockImplementation(async (id: string) => ({
    session: {
      id,
      kind: 'websocket',
      url: 'ws://127.0.0.1:8010/ws',
      status: 'closed',
      finished: true,
      stop_reason: null,
      error_kind: null,
      error_message: null,
      http_status: 101,
      content_type: null,
      subprotocol: null,
      close_code: null,
      close_reason: null,
      event_count: 0,
      sent_count: 0,
      byte_count: 0,
      truncated_count: 0,
      opened_at: null,
      closed_at: null,
    },
    events: [],
    next_cursor: 0,
    finished: true,
    has_more: false,
  }))
  endpointMocks.listStreamSubCases.mockImplementation(async (id: string) => ({
    session_id: id,
    items: [],
    total: 0,
  }))
  endpointMocks.getStreamSubCase.mockRejectedValue(new Error('Unexpected getStreamSubCase'))
  endpointMocks.followStreamSuite.mockRejectedValue(new Error('Unexpected followStreamSuite'))
  endpointMocks.cancelStreamSuite.mockRejectedValue(new Error('Unexpected cancelStreamSuite'))
  endpointMocks.startStream.mockRejectedValue(new Error('Unexpected startStream'))
  endpointMocks.stopStream.mockRejectedValue(new Error('Unexpected stopStream'))
  endpointMocks.sendStreamMessage.mockRejectedValue(new Error('Unexpected sendStreamMessage'))
  endpointMocks.deleteStream.mockResolvedValue(null)
})

afterEach(() => {
  while (mountedWrappers.length > 0) {
    mountedWrappers.pop()?.unmount()
  }
})

describe('streams-ai-workbench', () => {
  it('LongConnection maps AI badges, multi-round badges, running indicators, and loads sub-cases on AI suite replay', async () => {
    const subCaseCalls: string[] = []
    const items: StreamHistoryItem[] = [
      {
        id: 'ai-suite-1',
        kind: 'websocket',
        url: 'ws://127.0.0.1:8088/api/ws/chat',
        request_headers: {},
        status: 'running',
        stop_reason: null,
        error_kind: null,
        error_message: null,
        http_status: 101,
        content_type: null,
        subprotocol: null,
        close_code: null,
        close_reason: null,
        event_count: 14,
        byte_count: 420,
        sent_count: 4,
        truncated_count: 0,
        settings: {},
        opened_at: '2026-11-27T10:00:00Z',
        closed_at: null,
        created_at: '2026-11-27T10:00:00Z',
        source: 'ai',
        title: '聊天室多轮稳定性测试',
        badge: 'AI 测试',
        total_rounds: 3,
        sub_case_count: 6,
        summary: '共计划 3 轮 6 条 WebSocket 用例',
      },
      {
        id: 'ai-suite-fallback-badge',
        kind: 'websocket',
        url: 'ws://127.0.0.1:8088/api/ws/echo',
        request_headers: {},
        status: 'completed',
        stop_reason: null,
        error_kind: null,
        error_message: null,
        http_status: 101,
        content_type: null,
        subprotocol: null,
        close_code: null,
        close_reason: null,
        event_count: 8,
        byte_count: 200,
        sent_count: 2,
        truncated_count: 0,
        settings: {},
        opened_at: '2026-11-27T09:50:00Z',
        closed_at: '2026-11-27T09:51:00Z',
        created_at: '2026-11-27T09:50:00Z',
        source: 'ai',
        title: null,
        badge: null,
        total_rounds: 1,
        sub_case_count: 2,
        summary: '2 条用例全部通过',
      },
      {
        id: 'manual-live-1',
        kind: 'websocket',
        url: 'ws://127.0.0.1:9000/live',
        request_headers: {},
        status: 'open',
        stop_reason: null,
        error_kind: null,
        error_message: null,
        http_status: 101,
        content_type: null,
        subprotocol: null,
        close_code: null,
        close_reason: null,
        event_count: 3,
        byte_count: 90,
        sent_count: 1,
        truncated_count: 0,
        settings: {},
        opened_at: '2026-11-27T09:40:00Z',
        closed_at: null,
        created_at: '2026-11-27T09:40:00Z',
        source: 'manual',
      },
      {
        id: 'manual-closed-1',
        kind: 'websocket',
        url: 'ws://127.0.0.1:9000/done',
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
        event_count: 5,
        byte_count: 120,
        sent_count: 2,
        truncated_count: 0,
        settings: {},
        opened_at: '2026-11-27T09:30:00Z',
        closed_at: '2026-11-27T09:31:00Z',
        created_at: '2026-11-27T09:30:00Z',
        source: 'manual',
      },
    ]

    endpointMocks.listStreams.mockResolvedValue({ items })
    endpointMocks.readStreamInputs.mockResolvedValue({
      url: 'ws://127.0.0.1:8088/api/ws/echo',
      request_headers: { 'X-Suite': 'ai' },
      subprotocols: ['chat.v1'],
      scheduled_messages: ['ping'],
    })
    endpointMocks.readStream.mockImplementation(async (id: string) => ({
      session: {
        id,
        kind: 'websocket',
        url: 'ws://127.0.0.1:8088/api/ws/echo',
        status: 'completed',
        finished: true,
        stop_reason: null,
        error_kind: null,
        error_message: null,
        http_status: 101,
        content_type: null,
        subprotocol: null,
        close_code: null,
        close_reason: null,
        event_count: 8,
        byte_count: 200,
        sent_count: 2,
        truncated_count: 0,
        opened_at: '2026-11-27T09:50:00Z',
        closed_at: '2026-11-27T09:51:00Z',
        source: 'ai',
        title: '回显测试套件',
        badge: 'AI 测试',
        summary: '2 条用例全部通过',
        sub_case_count: 2,
      },
      events: [],
      next_cursor: 0,
      finished: true,
      has_more: false,
    }))
    endpointMocks.listStreamSubCases.mockImplementation(async (id: string) => {
      subCaseCalls.push(id)
      return {
        session_id: id,
        total: 2,
        items: [
          {
            id: 'sub-1',
            parent_session_id: id,
            round_index: 1,
            case_index: 0,
            case_label: '正常握手回显',
            label: '正常握手回显',
            url: 'ws://127.0.0.1:8088/api/ws/echo',
            status: 'closed',
            stop_reason: 'target_closed',
            error_kind: null,
            error_message: null,
            http_status: 101,
            subprotocol: null,
            close_code: 1000,
            close_reason: '',
            event_count: 4,
            byte_count: 100,
            sent_count: 1,
            truncated_count: 0,
            opened_at: null,
            closed_at: null,
            created_at: '2026-11-27T09:50:00Z',
          },
          {
            id: 'sub-2',
            parent_session_id: id,
            round_index: 1,
            case_index: 1,
            case_label: '异常鉴权拒绝',
            label: '异常鉴权拒绝',
            url: 'ws://127.0.0.1:8088/api/ws/echo',
            status: 'error',
            stop_reason: 'handshake_rejected',
            error_kind: 'handshake_rejected',
            error_message: 'HTTP 401',
            http_status: 401,
            subprotocol: null,
            close_code: null,
            close_reason: null,
            event_count: 1,
            byte_count: 32,
            sent_count: 0,
            truncated_count: 0,
            opened_at: null,
            closed_at: null,
            created_at: '2026-11-27T09:50:05Z',
          },
        ],
      }
    })

    const { wrapper } = mountStreams()
    await flushPromises()

    const entries = wrapper.findComponent(HistoryList).props('items') as HistoryEntry[]
    expect(entries).toHaveLength(4)

    // AI multi-round running suite
    expect(entries[0].label).toBe('聊天室多轮稳定性测试')
    expect(entries[0].running).toBe(true)
    expect(entries[0].tone).toBe('info')
    expect(entries[0].badges?.[0]).toEqual({ label: 'AI 测试', tone: 'info' })
    expect(entries[0].badges?.[1].label).toBe('3 轮')
    expect(entries[0].meta).toMatch(/6 用例 · 14 条/)

    // AI suite with null title/badge falls back cleanly
    expect(entries[1].label).toBe('WS · ws://127.0.0.1:8088/api/ws/echo')
    expect(entries[1].running).toBe(false)
    expect(entries[1].tone).toBe('success')
    expect(entries[1].badges).toEqual([{ label: 'AI 测试', tone: 'info' }])

    // Manual open session marked running
    expect(entries[2].running).toBe(true)
    expect(entries[2].badges).toBeUndefined()
    expect(entries[2].status).toBe('已连接')

    // Manual closed session not running
    expect(entries[3].running).toBe(false)
    expect(entries[3].badges).toBeUndefined()
    expect(entries[3].tone).toBe('success')
    expect(entries[3].status).toBe('手动停止')

    // Replaying grouped AI suite loads sub-cases and displays suite summary & chips
    wrapper.findComponent(HistoryList).vm.$emit('select', 'ai-suite-fallback-badge')
    await flushPromises()

    expect(subCaseCalls).toEqual(['ai-suite-fallback-badge'])
    expect(wrapper.find('.suite-panel').exists()).toBe(true)
    expect(wrapper.find('.suite-panel').text()).toContain('2 条用例全部通过')
    const chips = wrapper.findAll('.subcase-chip')
    expect(chips).toHaveLength(2)
    expect(chips[0].text()).toContain('正常握手回显')
    expect(chips[1].text()).toContain('异常鉴权拒绝')
  })

  it('select-case loads sub-case snapshot, locks all inputs in read-only replay, and 再次测试 unlocks with new blank AI chat', async () => {
    const startedStreams: StreamStartInput[] = []
    const subCaseRequests: Array<{ historyId: string; caseId: string }> = []

    endpointMocks.getStreamSubCase.mockImplementation(async (historyId: string, caseId: string) => {
      subCaseRequests.push({ historyId, caseId })
      return {
        session_id: historyId,
        case_id: caseId,
        round_index: 2,
        case_index: 1,
        case_label: '第 2 轮 · 心跳重连验证',
        label: '第 2 轮 · 心跳重连验证',
        readonly: true,
        inputs: {
          url: 'ws://127.0.0.1:8088/api/ws/chat?room=vip',
          request_headers: { Authorization: '[redacted]', 'X-Client': 'suite-r2' },
          subprotocols: ['chat.v2'],
          scheduled_messages: ['{"type":"ping"}', '{"type":"echo","msg":"hi"}'],
        },
        session: {
          id: caseId,
          kind: 'websocket',
          url: 'ws://127.0.0.1:8088/api/ws/chat?room=vip',
          status: 'closed',
          finished: true,
          stop_reason: 'target_closed',
          error_kind: null,
          error_message: null,
          http_status: 101,
          content_type: null,
          subprotocol: 'chat.v2',
          close_code: 1000,
          close_reason: 'normal',
          event_count: 2,
          byte_count: 48,
          sent_count: 1,
          truncated_count: 0,
          opened_at: '2026-11-27T10:05:00Z',
          closed_at: '2026-11-27T10:05:02Z',
          source: 'ai',
          parent_session_id: historyId,
          round_index: 2,
          case_index: 1,
          case_label: '第 2 轮 · 心跳重连验证',
        },
        events: [
          {
            session_id: caseId,
            sequence: 1,
            direction: 'out',
            kind: 'text',
            event_name: null,
            data: '{"type":"ping"}',
            data_bytes: 15,
            truncated: false,
            elapsed_ms: 10,
          },
          {
            session_id: caseId,
            sequence: 2,
            direction: 'in',
            kind: 'text',
            event_name: null,
            data: '{"type":"pong","ok":true}',
            data_bytes: 25,
            truncated: false,
            elapsed_ms: 28,
          },
        ],
      }
    })
    endpointMocks.startStream.mockImplementation(async (payload: StreamStartInput) => {
      startedStreams.push(payload)
      return {
        id: 'ws-fresh-after-retest',
        kind: 'websocket',
        url: payload.url,
        status: 'closed',
        finished: true,
        stop_reason: 'target_closed',
        error_kind: null,
        error_message: null,
        http_status: 101,
        content_type: null,
        subprotocol: null,
        close_code: 1000,
        close_reason: null,
        event_count: 0,
        byte_count: 0,
        sent_count: 0,
        truncated_count: 0,
        opened_at: null,
        closed_at: null,
      }
    })

    const { wrapper, workbenchRuns } = mountStreams()
    await flushPromises()

    const initialDraftVersion = wrapper.findComponent(TaskChatStub).props('draftVersion') as number

    // Click a CaseLinkBlock emitted by TaskChat
    wrapper.findComponent(TaskChatStub).vm.$emit('select-case', {
      type: 'case_link',
      scope: 'websocket',
      history_id: 'suite-hist-42',
      case_id: 'sub-case-r2-1',
      round: 2,
      label: '第 2 轮 · 心跳重连验证',
      status: 'passed',
      tone: 'success',
    } satisfies CaseLinkBlock)
    await flushPromises()

    expect(subCaseRequests).toEqual([{ historyId: 'suite-hist-42', caseId: 'sub-case-r2-1' }])
    expect(workbenchRuns.readonlyReplay.websocket).toEqual({
      historyId: 'suite-hist-42',
      caseId: 'sub-case-r2-1',
      round: 2,
      label: '第 2 轮 · 心跳重连验证',
    })

    // Form fields reflect sub-case snapshot and are locked
    expect(wrapper.findComponent(UrlInput).props('address')).toBe(
      'ws://127.0.0.1:8088/api/ws/chat?room=vip',
    )
    expect(wrapper.findComponent(UrlInput).props('disabled')).toBe(true)
    expect((wrapper.find('input[placeholder="graphql-ws"]').element as HTMLInputElement).value).toBe('chat.v2')
    expect(wrapper.find('input[placeholder="graphql-ws"]').attributes('disabled')).toBeDefined()
    expect((wrapper.find('textarea.textarea').element as HTMLTextAreaElement).value).toBe(
      '{"type":"ping"}\n{"type":"echo","msg":"hi"}',
    )
    expect(wrapper.find('textarea.textarea').attributes('disabled')).toBeDefined()
    expect(wrapper.findAll('.header-list .header-row')).toHaveLength(2)
    expect(wrapper.find('input[placeholder="名称"]').attributes('disabled')).toBeDefined()
    expect(wrapper.find('input[placeholder="值"]').attributes('disabled')).toBeDefined()
    expect(wrapper.find('.sample-chip').attributes('disabled')).toBeDefined()
    expect(wrapper.find('.add-header-btn').attributes('disabled')).toBeDefined()
    expect(wrapper.find('.start-button').attributes('disabled')).toBeDefined()
    expect(wrapper.text()).toContain('pong')

    // TaskChat props forwarded accurately
    const lockedChatProps = wrapper.findComponent(TaskChatStub).props() as {
      scope: string
      executionId: string | null
      activeCaseId: string | null
      settings: Record<string, unknown>
      currentTest: { settings: Record<string, unknown> }
    }
    expect(lockedChatProps.scope).toBe('websocket')
    expect(lockedChatProps.executionId).toBe('suite-hist-42')
    expect(lockedChatProps.activeCaseId).toBe('sub-case-r2-1')
    expect(lockedChatProps.settings.cooldownMs).toBe(webSocketSettings.cooldownMs)
    expect(lockedChatProps.currentTest.settings.cooldown_ms).toBe(webSocketSettings.cooldownMs)

    // Read-only banner checks
    const banner = wrapper.find('.readonly-banner')
    expect(banner.exists()).toBe(true)
    expect(banner.text()).toContain('只读回放')
    expect(banner.text()).toContain('第 2 轮 · 心跳重连验证')
    expect(banner.text()).toContain('再次测试')

    // Guarded mutations & execution are blocked while in read-only replay lock
    wrapper.findComponent(UrlInput).vm.$emit('update:modelValue', 'wss://blocked.example')
    await wrapper.find('.sample-chip').trigger('click')
    await wrapper.find('.start-button').trigger('click')
    await wrapper.find('.composer-send-btn').trigger('click')
    await flushPromises()
    expect(wrapper.findComponent(UrlInput).props('address')).toBe(
      'ws://127.0.0.1:8088/api/ws/chat?room=vip',
    )
    expect((wrapper.find('textarea.textarea').element as HTMLTextAreaElement).value).toBe(
      '{"type":"ping"}\n{"type":"echo","msg":"hi"}',
    )
    expect(startedStreams).toEqual([])
    expect(endpointMocks.sendStreamMessage).not.toHaveBeenCalled()

    // Click 「再次测试」: unlocks inputs, clears activeHistoryId/session/events, increments draftVersion
    await banner.find('.retest-btn').trigger('click')
    await flushPromises()

    expect(wrapper.find('.readonly-banner').exists()).toBe(false)
    expect(workbenchRuns.readonlyReplay.websocket).toBeNull()
    expect(wrapper.findComponent(UrlInput).props('disabled')).toBe(false)
    expect(wrapper.findComponent(UrlInput).props('address')).toBe(
      'ws://127.0.0.1:8088/api/ws/chat?room=vip',
    )
    expect(wrapper.findComponent(TaskChatStub).props('executionId')).toBeNull()
    expect(wrapper.findComponent(TaskChatStub).props('activeCaseId')).toBeNull()
    expect(wrapper.findComponent(TaskChatStub).props('draftVersion')).toBe(initialDraftVersion + 1)

    // User can immediately start a brand-new connection after 再次测试
    await wrapper.find('.start-button').trigger('click')
    await flushPromises()
    expect(startedStreams).toHaveLength(1)
    expect(startedStreams[0].url).toBe('ws://127.0.0.1:8088/api/ws/chat?room=vip')
    expect(wrapper.findComponent(TaskChatStub).props('executionId')).toBe('ws-fresh-after-retest')

    // newTest clears everything including form fields and increments draftVersion again
    const onNewTest = wrapper.findComponent(HistoryList).props('onNewTest') as (() => void) | null
    expect(typeof onNewTest).toBe('function')
    onNewTest!()
    await flushPromises()
    expect(wrapper.findComponent(UrlInput).props('address')).toBe('')
    expect((wrapper.find('textarea.textarea').element as HTMLTextAreaElement).value).toBe('')
    expect(wrapper.findComponent(TaskChatStub).props('executionId')).toBeNull()
    expect(wrapper.findComponent(TaskChatStub).props('draftVersion')).toBe(initialDraftVersion + 2)
  })

  it('@run-bound refreshes history, clears stale readonly replay, follows AI suite live frames, and supports explicit cancel', async () => {
    let onSuiteFrame!: (frame: StreamSuiteLiveFrame) => void
    const suiteGate = deferred<StreamSuiteLiveFrame>()
    const followedIds: string[] = []
    const cancelledIds: string[] = []
    const subCaseFetches: string[] = []

    endpointMocks.getStreamSubCase.mockResolvedValue({
      session_id: 'old-hist',
      case_id: 'old-case',
      round_index: 1,
      case_index: 0,
      case_label: '旧用例',
      label: '旧用例',
      readonly: true,
      inputs: {
        url: 'ws://127.0.0.1:8088/old',
        request_headers: {},
        subprotocols: [],
        scheduled_messages: [],
      },
      session: {
        id: 'old-case',
        kind: 'websocket',
        url: 'ws://127.0.0.1:8088/old',
        status: 'closed',
        finished: true,
        stop_reason: 'target_closed',
        error_kind: null,
        error_message: null,
        http_status: 101,
        content_type: null,
        subprotocol: null,
        close_code: 1000,
        close_reason: null,
        event_count: 0,
        byte_count: 0,
        sent_count: 0,
        truncated_count: 0,
        opened_at: null,
        closed_at: null,
      },
      events: [],
    })
    endpointMocks.listStreamSubCases.mockImplementation(async (id: string) => {
      subCaseFetches.push(id)
      return { session_id: id, items: [], total: 0 }
    })
    endpointMocks.followStreamSuite.mockImplementation(
      (
        suiteId: string,
        _signal: AbortSignal | undefined,
        onFrame: (frame: StreamSuiteLiveFrame) => void,
      ) => {
        followedIds.push(suiteId)
        onSuiteFrame = onFrame
        return suiteGate.promise
      },
    )
    endpointMocks.cancelStreamSuite.mockImplementation(async (suiteId: string) => {
      cancelledIds.push(suiteId)
      return {
        id: suiteId,
        status: 'cancelled',
        stage: 'finished',
        source: 'ai',
        title: 'AI 压力套件',
        badge: 'AI 测试',
        url: 'ws://127.0.0.1:8088/api/ws/chat',
        current_round: 1,
        total_rounds: 3,
        completed_cases: 1,
        total_cases: 3,
        cooldown_ms: 500,
        cooldown_remaining_ms: null,
        summary: '测试已取消：已完成 1 条用例',
        error_kind: 'cancelled',
        error_message: null,
      }
    })

    const { wrapper, workbenchRuns } = mountStreams()
    await flushPromises()
    const historyCallsAfterMount = endpointMocks.listStreams.mock.calls.length

    // Seed a stale read-only replay first
    wrapper.findComponent(TaskChatStub).vm.$emit('select-case', {
      type: 'case_link',
      scope: 'websocket',
      history_id: 'old-hist',
      case_id: 'old-case',
      round: 1,
      label: '旧用例',
      status: 'closed',
      tone: 'success',
    } satisfies CaseLinkBlock)
    await flushPromises()
    expect(wrapper.find('.readonly-banner').exists()).toBe(true)
    subCaseFetches.length = 0

    // Emit @run-bound from TaskChat
    wrapper.findComponent(TaskChatStub).vm.$emit('run-bound', {
      scope: 'websocket',
      history_id: 'suite-live-99',
      previous_history_id: 'old-hist',
      badge: 'AI 测试',
      title: 'AI 压力套件',
      forked: true,
      run_id: 'asst-run-1',
    } satisfies AssistantRunBoundPayload)
    await flushPromises()

    expect(wrapper.find('.readonly-banner').exists()).toBe(false)
    expect(workbenchRuns.readonlyReplay.websocket).toBeNull()
    expect(wrapper.findComponent(TaskChatStub).props('executionId')).toBe('suite-live-99')
    expect(workbenchRuns.activeRunId.websocket).toBe('suite-live-99')
    expect(endpointMocks.listStreams).toHaveBeenCalledTimes(historyCallsAfterMount + 1)
    expect(followedIds).toEqual(['suite-live-99'])

    // Emit cooling_down and case_done frames
    onSuiteFrame({
      type: 'cooling_down',
      suite_id: 'suite-live-99',
      current_round: 1,
      total_rounds: 3,
      cooldown_ms: 500,
      cooldown_remaining_ms: 300,
    })
    await flushPromises()
    expect(wrapper.find('.stage-title').text()).toContain('轮间冷却中')

    onSuiteFrame({
      type: 'case_done',
      suite_id: 'suite-live-99',
      case_link: {
        type: 'case_link',
        scope: 'websocket',
        history_id: 'suite-live-99',
        case_id: 'sub-r1-0',
        round: 1,
        label: '第 1 轮 · 冒烟',
        status: 'passed',
        tone: 'success',
      },
    })
    await flushPromises()
    expect(subCaseFetches).toEqual(['suite-live-99'])
    expect(wrapper.text()).toContain('停止 AI 测试')
    expect(wrapper.text()).toContain('冷却中 · 300ms')

    // Explicit cancel button invokes cancelStreamSuite
    await wrapper.find('.actions .start-button').trigger('click')
    await flushPromises()
    expect(cancelledIds).toEqual(['suite-live-99'])
    expect(workbenchRuns.activeRunId.websocket).toBeNull()
    expect(wrapper.find('.suite-summary').text()).toContain('测试已取消：已完成 1 条用例')

    // @run-completed refreshes history & sub-cases
    const beforeCompletedHistory = endpointMocks.listStreams.mock.calls.length
    wrapper.findComponent(TaskChatStub).vm.$emit('run-completed', {
      scope: 'websocket',
      historyId: 'suite-live-99',
    })
    await flushPromises()
    expect(endpointMocks.listStreams).toHaveBeenCalledTimes(beforeCompletedHistory + 1)
    expect(subCaseFetches).toHaveLength(3)
  })

  it('unmount NEVER stops backend manual WS session and remount seamlessly reconnects polling from saved cursor', async () => {
    vi.useFakeTimers()
    const sharedPinia = createPinia()
    let firstPollSignal: AbortSignal | undefined
    const firstPollGate = deferred()
    const secondPollGate = deferred()
    const readCalls: Array<{ mount: number; id: string; after: number; waitMs: number }> = []

    endpointMocks.startStream.mockImplementation(async (payload: StreamStartInput) => ({
      id: 'ws-persist-1',
      kind: 'websocket',
      url: payload.url,
      status: 'open',
      finished: false,
      stop_reason: null,
      error_kind: null,
      error_message: null,
      http_status: 101,
      content_type: null,
      subprotocol: null,
      close_code: null,
      close_reason: null,
      event_count: 0,
      byte_count: 0,
      sent_count: 0,
      truncated_count: 0,
      opened_at: '2026-11-27T11:00:00Z',
      closed_at: null,
    }))
    endpointMocks.readStream.mockImplementation(
      (id: string, after: number, waitMs: number, signal?: AbortSignal) => {
        readCalls.push({ mount: 1, id, after, waitMs })
        if (readCalls.length === 1) {
          return Promise.resolve({
            session: {
              id,
              kind: 'websocket',
              url: 'ws://127.0.0.1:8088/api/ws/chat',
              status: 'open',
              finished: false,
              stop_reason: null,
              error_kind: null,
              error_message: null,
              http_status: 101,
              content_type: null,
              subprotocol: null,
              close_code: null,
              close_reason: null,
              event_count: 1,
              byte_count: 12,
              sent_count: 0,
              truncated_count: 0,
              opened_at: '2026-11-27T11:00:00Z',
              closed_at: null,
            },
            events: [
              {
                session_id: id,
                sequence: 1,
                direction: 'in',
                kind: 'text',
                event_name: null,
                data: 'hello-1',
                data_bytes: 7,
                truncated: false,
                elapsed_ms: 15,
              },
            ],
            next_cursor: 1,
            finished: false,
            has_more: false,
          })
        }
        firstPollSignal = signal
        return firstPollGate.promise
      },
    )

    // First mount: start manual session and receive event #1
    const first = mountStreams(sharedPinia)
    await flushPromises()

    first.wrapper.findComponent(UrlInput).vm.$emit('update:address', 'ws://127.0.0.1:8088/api/ws/chat')
    await first.wrapper.find('textarea.textarea').setValue('initial-msg')
    await first.wrapper.find('.start-button').trigger('click')
    await flushPromises()

    expect(first.wrapper.findAll('.event-body').map(el => el.text())).toEqual(['hello-1'])
    expect(first.workbenchRuns.activeRunId.websocket).toBe('ws-persist-1')

    // Advance timer so the next poll tick starts an in-flight readStream before navigating away
    await vi.advanceTimersByTimeAsync(60)
    expect(firstPollSignal).toBeDefined()

    // Navigate away: unmount MUST abort local poll only, NEVER call stopStream!
    first.wrapper.unmount()
    expect(firstPollSignal?.aborted).toBe(true)
    expect(endpointMocks.stopStream).not.toHaveBeenCalled()
    expect(first.workbenchRuns.activeRunId.websocket).toBe('ws-persist-1')
    expect(first.streamWorkbench.activeSessionId).toBe('ws-persist-1')
    expect(first.streamWorkbench.events).toHaveLength(1)

    // Second mount (navigating back): restores saved form/events and reconnects live polling from cursor=1
    endpointMocks.getActiveStreams.mockResolvedValue({
      items: [
        {
          id: 'ws-persist-1',
          kind: 'manual',
          source: 'manual',
          url: 'ws://127.0.0.1:8088/api/ws/chat',
          title: null,
          badge: null,
          status: 'open',
          stage: 'streaming',
          current_round: 1,
          total_rounds: 1,
          completed_cases: 0,
          total_cases: 1,
          cooldown_ms: 500,
          cooldown_remaining_ms: null,
          opened_at: '2026-11-27T11:00:00Z',
        },
      ],
      manual_sessions: [
        {
          id: 'ws-persist-1',
          kind: 'manual',
          source: 'manual',
          url: 'ws://127.0.0.1:8088/api/ws/chat',
          title: null,
          badge: null,
          status: 'open',
          stage: 'streaming',
          current_round: 1,
          total_rounds: 1,
          completed_cases: 0,
          total_cases: 1,
          cooldown_ms: 500,
          cooldown_remaining_ms: null,
          opened_at: '2026-11-27T11:00:00Z',
        },
      ],
      ai_suites: [],
    })
    endpointMocks.readStream.mockImplementation((id: string, after: number, waitMs: number) => {
      readCalls.push({ mount: 2, id, after, waitMs })
      if (waitMs === 0) {
        return Promise.resolve({
          session: {
            id,
            kind: 'websocket',
            url: 'ws://127.0.0.1:8088/api/ws/chat',
            status: 'open',
            finished: false,
            stop_reason: null,
            error_kind: null,
            error_message: null,
            http_status: 101,
            content_type: null,
            subprotocol: null,
            close_code: null,
            close_reason: null,
            event_count: 2,
            byte_count: 24,
            sent_count: 0,
            truncated_count: 0,
            opened_at: '2026-11-27T11:00:00Z',
            closed_at: null,
          },
          events: [
            {
              session_id: id,
              sequence: 2,
              direction: 'in',
              kind: 'text',
              event_name: null,
              data: 'hello-2',
              data_bytes: 7,
              truncated: false,
              elapsed_ms: 80,
            },
          ],
          next_cursor: 2,
          finished: false,
          has_more: false,
        })
      }
      return secondPollGate.promise
    })

    const second = mountStreams(sharedPinia)

    // Before onMounted resolves, saved form and event #1 are immediately restored from Pinia
    expect(second.wrapper.findComponent(UrlInput).props('address')).toBe(
      'ws://127.0.0.1:8088/api/ws/chat',
    )
    expect(second.streamWorkbench.form.scheduled).toBe('initial-msg')
    expect(second.wrapper.findAll('.event-body').map(el => el.text())).toEqual(['hello-1'])

    await flushPromises()

    // Catch-up read fetched event #2 from cursor=1, then live polling resumed from cursor=2
    expect(second.wrapper.findAll('.event-body').map(el => el.text())).toEqual(['hello-1', 'hello-2'])
    expect(readCalls.some(c => c.mount === 2 && c.after === 1 && c.waitMs === 0)).toBe(true)
    expect(readCalls.some(c => c.mount === 2 && c.after === 2 && c.waitMs === 1200)).toBe(true)
    expect(endpointMocks.stopStream).not.toHaveBeenCalled()
  })

  it('unmount NEVER cancels backend AI suite and remount automatically re-attaches followStreamSuite and refreshes on done', async () => {
    const sharedPinia = createPinia()
    let firstSuiteSignal: AbortSignal | undefined
    const firstSuiteGate = deferred<StreamSuiteLiveFrame>()
    let secondOnFrame!: (frame: StreamSuiteLiveFrame) => void
    const secondSuiteGate = deferred<StreamSuiteLiveFrame>()
    const followCalls: Array<{ mount: number; suiteId: string }> = []

    endpointMocks.followStreamSuite.mockImplementationOnce((suiteId: string, signal?: AbortSignal) => {
      followCalls.push({ mount: 1, suiteId })
      firstSuiteSignal = signal
      return firstSuiteGate.promise
    })

    const first = mountStreams(sharedPinia)
    await flushPromises()

    first.wrapper.findComponent(TaskChatStub).vm.$emit('run-bound', {
      scope: 'websocket',
      history_id: 'ai-suite-bg-7',
      previous_history_id: null,
      badge: 'AI 测试',
      title: '后台 WS 套件',
      forked: false,
    } satisfies AssistantRunBoundPayload)
    await flushPromises()
    expect(first.streamWorkbench.activeSuiteId).toBe('ai-suite-bg-7')

    // Unmount: aborts local reader only, NEVER cancels backend AI suite
    first.wrapper.unmount()
    expect(firstSuiteSignal?.aborted).toBe(true)
    expect(endpointMocks.cancelStreamSuite).not.toHaveBeenCalled()
    expect(first.workbenchRuns.activeRunId.websocket).toBe('ai-suite-bg-7')
    expect(first.streamWorkbench.activeSuiteId).toBe('ai-suite-bg-7')

    // Remount: getActiveStreams returns active AI suite -> auto-attaches followStreamSuite
    endpointMocks.getActiveStreams.mockResolvedValue({
      items: [
        {
          id: 'ai-suite-bg-7',
          kind: 'ai_suite',
          source: 'ai',
          url: 'ws://127.0.0.1:8088/api/ws/chat',
          title: '后台 WS 套件',
          badge: 'AI 测试',
          status: 'running',
          stage: 'executing',
          current_round: 2,
          total_rounds: 2,
          completed_cases: 1,
          total_cases: 2,
          cooldown_ms: 500,
          cooldown_remaining_ms: null,
          opened_at: '2026-11-27T11:05:00Z',
        },
      ],
      manual_sessions: [],
      ai_suites: [
        {
          id: 'ai-suite-bg-7',
          kind: 'ai_suite',
          source: 'ai',
          url: 'ws://127.0.0.1:8088/api/ws/chat',
          title: '后台 WS 套件',
          badge: 'AI 测试',
          status: 'running',
          stage: 'executing',
          current_round: 2,
          total_rounds: 2,
          completed_cases: 1,
          total_cases: 2,
          cooldown_ms: 500,
          cooldown_remaining_ms: null,
          opened_at: '2026-11-27T11:05:00Z',
        },
      ],
    })
    endpointMocks.followStreamSuite.mockImplementationOnce(
      (
        suiteId: string,
        _signal: AbortSignal | undefined,
        onFrame: (frame: StreamSuiteLiveFrame) => void,
      ) => {
        followCalls.push({ mount: 2, suiteId })
        secondOnFrame = onFrame
        return secondSuiteGate.promise
      },
    )

    const second = mountStreams(sharedPinia)
    await flushPromises()

    expect(followCalls).toEqual([
      { mount: 1, suiteId: 'ai-suite-bg-7' },
      { mount: 2, suiteId: 'ai-suite-bg-7' },
    ])
    expect(second.wrapper.text()).toContain('停止 AI 测试')
    const beforeDoneRefreshes = endpointMocks.listStreams.mock.calls.length

    // Complete the AI suite on the reconnected stream
    const doneFrame: StreamSuiteLiveFrame = {
      type: 'done',
      suite_id: 'ai-suite-bg-7',
      id: 'ai-suite-bg-7',
      status: 'completed',
      stage: 'finished',
      source: 'ai',
      title: '后台 WS 套件',
      badge: 'AI 测试',
      url: 'ws://127.0.0.1:8088/api/ws/chat',
      current_round: 2,
      total_rounds: 2,
      completed_cases: 2,
      total_cases: 2,
      cooldown_ms: 500,
      cooldown_remaining_ms: null,
      summary: '共计划 2 轮 2 条 WebSocket 用例，全部通过。',
      error_kind: null,
      error_message: null,
    }
    secondOnFrame(doneFrame)
    secondSuiteGate.resolve(doneFrame)
    await flushPromises()

    expect(second.streamWorkbench.activeSuiteId).toBeNull()
    expect(second.workbenchRuns.activeRunId.websocket).toBeNull()
    expect(second.wrapper.find('.suite-summary').text()).toBe('共计划 2 轮 2 条 WebSocket 用例，全部通过。')
    expect(endpointMocks.listStreams.mock.calls.length).toBeGreaterThan(beforeDoneRefreshes)
    expect(endpointMocks.cancelStreamSuite).not.toHaveBeenCalled()
  })

  it('fresh mount (page reload) auto-restores inputs and resumes polling for an active manual session', async () => {
    const inputRequests: string[] = []
    const pollGate = deferred()

    endpointMocks.getActiveStreams.mockResolvedValue({
      items: [],
      manual_sessions: [
        {
          id: 'ws-reload-1',
          kind: 'manual',
          source: 'manual',
          url: 'ws://127.0.0.1:8088/api/ws/reload',
          title: null,
          badge: null,
          status: 'open',
          stage: 'streaming',
          current_round: 1,
          total_rounds: 1,
          completed_cases: 0,
          total_cases: 1,
          cooldown_ms: 500,
          cooldown_remaining_ms: null,
          opened_at: '2026-11-27T11:10:00Z',
        },
      ],
      ai_suites: [],
    })
    endpointMocks.readStreamInputs.mockImplementation(async (id: string) => {
      inputRequests.push(id)
      return {
        url: 'ws://127.0.0.1:8088/api/ws/reload',
        request_headers: { 'X-Env': 'dev' },
        subprotocols: ['proto-a'],
        scheduled_messages: ['hello'],
      }
    })
    endpointMocks.readStream.mockImplementation((id: string, after: number, waitMs: number) => {
      if (waitMs === 0) {
        return Promise.resolve({
          session: {
            id,
            kind: 'websocket',
            url: 'ws://127.0.0.1:8088/api/ws/reload',
            status: 'open',
            finished: false,
            stop_reason: null,
            error_kind: null,
            error_message: null,
            http_status: 101,
            content_type: null,
            subprotocol: 'proto-a',
            close_code: null,
            close_reason: null,
            event_count: 1,
            byte_count: 10,
            sent_count: 1,
            truncated_count: 0,
            opened_at: '2026-11-27T11:10:00Z',
            closed_at: null,
          },
          events: [
            {
              session_id: id,
              sequence: 1,
              direction: 'out',
              kind: 'text',
              event_name: null,
              data: 'hello',
              data_bytes: 5,
              truncated: false,
              elapsed_ms: 5,
            },
          ],
          next_cursor: 1,
          finished: false,
          has_more: false,
        })
      }
      expect(after).toBe(1)
      return pollGate.promise
    })

    const { wrapper, streamWorkbench } = mountStreams()
    await flushPromises()

    expect(inputRequests).toEqual(['ws-reload-1'])
    expect(wrapper.findComponent(UrlInput).props('address')).toBe('ws://127.0.0.1:8088/api/ws/reload')
    expect((wrapper.find('input[placeholder="graphql-ws"]').element as HTMLInputElement).value).toBe(
      'proto-a',
    )
    expect(streamWorkbench.form.scheduled).toBe('hello')
    expect(wrapper.findComponent(TaskChatStub).props('executionId')).toBe('ws-reload-1')
    expect(wrapper.find('.actions .start-button').text()).toContain('停止会话')
    expect(wrapper.findAll('.event-body')).toHaveLength(1)
  })

  it('LongConnection enforces safe unmount without backend kill and complete TaskChat wiring', async () => {
    const suiteGate = deferred<StreamSuiteLiveFrame>()
    let suiteSignal: AbortSignal | undefined
    endpointMocks.followStreamSuite.mockImplementation((_suiteId: string, signal?: AbortSignal) => {
      suiteSignal = signal
      return suiteGate.promise
    })

    const { wrapper } = mountStreams()
    await flushPromises()

    const chat = wrapper.findComponent(TaskChatStub)
    expect(chat.exists()).toBe(true)
    expect(chat.props('scope')).toBe('websocket')
    expect(chat.props('currentTest')).toBeTruthy()
    expect(chat.props('settings')).toBeTruthy()
    expect(chat.props('activeCaseId')).toBeNull()

    // Bind a live AI suite via TaskChat and verify unmount never calls stopStream or cancelStreamSuite
    chat.vm.$emit('run-bound', {
      scope: 'websocket',
      history_id: 'ws-guard-suite',
      previous_history_id: null,
      badge: 'AI 测试',
      title: '切页保活',
      forked: false,
    } satisfies AssistantRunBoundPayload)
    await flushPromises()

    wrapper.unmount()
    expect(suiteSignal?.aborted).toBe(true)
    expect(endpointMocks.stopStream).not.toHaveBeenCalled()
    expect(endpointMocks.cancelStreamSuite).not.toHaveBeenCalled()
  })
})
