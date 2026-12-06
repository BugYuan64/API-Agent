import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { defineComponent, h } from 'vue'
import { ApiError } from '@/api/client'
import type { AssistantLiveFrame, CaseLinkBlock } from '@/api/types'
import AssistantAvatar from '@/components/AssistantAvatar.vue'
import TaskChat from '@/components/TaskChat.vue'
import {
  dedupeCaseLinkBlocks,
  normalizeCaseLinkBlock,
  normalizeCaseLinkBlocks,
} from '@/lib/chatHistory'
import { useWorkbenchRunsStore } from '@/stores/workbenchRuns'

const endpointMocks = vi.hoisted(() => ({
  getLLMConfig: vi.fn(),
  getLLMModels: vi.fn(),
  selectLLMModel: vi.fn(),
  getAssistantThread: vi.fn(),
  migrateAssistantThread: vi.fn(),
  getActiveAssistantRuns: vi.fn(),
  startAssistantRun: vi.fn(),
  followAssistantRun: vi.fn(),
  cancelAssistantRun: vi.fn(),
}))

const taskMocks = vi.hoisted(() => ({
  chatWithAssistant: vi.fn(),
}))

vi.mock('@/api/endpoints', () => ({
  ...endpointMocks,
}))

vi.mock('@/api/tasks', async importOriginal => {
  const actual = await importOriginal<typeof import('@/api/tasks')>()
  return {
    ...actual,
    chatWithAssistant: taskMocks.chatWithAssistant,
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

const AiMarkdownStub = defineComponent({
  name: 'AiMarkdown',
  props: { text: { type: String, default: '' } },
  setup(props) {
    return () => h('div', { class: 'ai-md' }, props.text)
  },
})

const mountedWrappers: VueWrapper[] = []

function mountChat(
  props: {
    scope: string
    executionId?: string | null
    activeCaseId?: string | null
    draftVersion?: number
    taskId?: string
  },
  pinia = createPinia(),
) {
  setActivePinia(pinia)
  const wrapper = mount(TaskChat, {
    props,
    global: {
      plugins: [pinia],
      stubs: {
        AiMarkdown: AiMarkdownStub,
      },
    },
  })
  mountedWrappers.push(wrapper)
  return { wrapper, pinia, store: useWorkbenchRunsStore(pinia) }
}

beforeEach(() => {
  endpointMocks.getLLMConfig.mockResolvedValue({ model: 'gpt-4o' })
  endpointMocks.getLLMModels.mockResolvedValue({ ok: true, models: ['gpt-4o'] })
  endpointMocks.selectLLMModel.mockImplementation(async (model: string) => ({ model }))
  endpointMocks.getAssistantThread.mockResolvedValue({
    id: null,
    scope: 'console',
    history_id: '',
    title: null,
    active_run_id: null,
    messages: [],
  })
  endpointMocks.migrateAssistantThread.mockResolvedValue({
    id: 'thr-mig',
    scope: 'console',
    history_id: '',
    title: null,
    active_run_id: null,
    messages: [],
  })
  endpointMocks.getActiveAssistantRuns.mockResolvedValue({ items: [] })
  endpointMocks.startAssistantRun.mockResolvedValue({
    run_id: 'asst-1',
    scope: 'console',
    history_id: null,
    status: 'running',
  })
  endpointMocks.followAssistantRun.mockResolvedValue({
    type: 'done',
    text: '',
    history_id: null,
    blocks: [],
  })
  endpointMocks.cancelAssistantRun.mockResolvedValue({
    run_id: 'asst-1',
    status: 'cancelled',
  })
  taskMocks.chatWithAssistant.mockResolvedValue('')
})

afterEach(() => {
  while (mountedWrappers.length > 0) {
    mountedWrappers.pop()?.unmount()
  }
})

describe('assistant-chat-api', () => {
  it('CaseLinkBlock normalization and deduplication validate scopes, tones, rounds, and preserve order', () => {
    expect(normalizeCaseLinkBlock(null)).toBeNull()
    expect(
      normalizeCaseLinkBlock({ type: 'other', scope: 'console', history_id: 'h1', case_id: 'c1' }),
    ).toBeNull()
    expect(
      normalizeCaseLinkBlock({ type: 'case_link', scope: 'invalid', history_id: 'h1', case_id: 'c1' }),
    ).toBeNull()
    expect(
      normalizeCaseLinkBlock({ type: 'case_link', scope: 'console', history_id: '  ', case_id: 'c1' }),
    ).toBeNull()
    expect(
      normalizeCaseLinkBlock({ type: 'case_link', scope: 'console', history_id: 'h1', case_id: '' }),
    ).toBeNull()

    const normalized = normalizeCaseLinkBlock({
      type: 'case_link',
      scope: 'model_testing',
      history_id: ' run-9 ',
      case_id: ' r2:gpt-4o ',
      round: 2.8,
      label: ' 第 2 轮 · gpt-4o ',
      status: 'unavailable',
      tone: 'error',
    })
    expect(normalized).toEqual({
      type: 'case_link',
      scope: 'model_testing',
      history_id: 'run-9',
      case_id: 'r2:gpt-4o',
      round: 2,
      label: '第 2 轮 · gpt-4o',
      status: 'unavailable',
      tone: 'danger',
    })

    const passedAlias = normalizeCaseLinkBlock({
      type: 'case_link',
      scope: 'console',
      history_id: 'h1',
      case_id: 'c-pass',
      round: 1,
      label: '通过用例',
      status: 'HTTP 200',
      tone: 'passed',
    })
    expect(passedAlias?.tone).toBe('success')

    const fallbackBlock = normalizeCaseLinkBlock({
      type: 'case_link',
      scope: 'console',
      history_id: 'h1',
      case_id: 'c1',
      round: 0,
      label: '',
      status: '',
      tone: 'unknown-tone',
    })
    expect(fallbackBlock).toEqual({
      type: 'case_link',
      scope: 'console',
      history_id: 'h1',
      case_id: 'c1',
      round: 1,
      label: 'c1',
      status: 'completed',
      tone: 'neutral',
    })

    const blocks = normalizeCaseLinkBlocks([
      {
        type: 'case_link',
        scope: 'console',
        history_id: 'h1',
        case_id: 'c1',
        round: 1,
        label: '空参',
        status: 'running',
        tone: 'info',
      },
      { type: 'text', content: 'ignored' },
      {
        type: 'case_link',
        scope: 'console',
        history_id: 'h1',
        case_id: 'c2',
        round: 1,
        label: '正常',
        status: 'HTTP 200',
        tone: 'success',
      },
      {
        type: 'case_link',
        scope: 'console',
        history_id: 'h1',
        case_id: 'c1',
        round: 1,
        label: '空参',
        status: 'HTTP 400',
        tone: 'warning',
      },
    ])
    expect(blocks).toHaveLength(3)

    const deduped = dedupeCaseLinkBlocks(blocks)
    expect(deduped).toHaveLength(2)
    expect(deduped[0].case_id).toBe('c1')
    expect(deduped[0].status).toBe('HTTP 400')
    expect(deduped[0].tone).toBe('warning')
    expect(deduped[1].case_id).toBe('c2')
  })

  it('endpoints.ts maps persistent console, stream, model-testing, and assistant routes & NDJSON streams accurately', async () => {
    const calls: Array<{ url: string; method: string; body: unknown }> = []
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL, init: RequestInit = {}) => {
        const url = String(input)
        calls.push({
          url,
          method: init.method ?? 'GET',
          body: typeof init.body === 'string' ? JSON.parse(init.body) : undefined,
        })
        if (url.endsWith('/live')) {
          if (url.startsWith('/api/assistant/runs/')) {
            const ndjson =
              [
                JSON.stringify({ type: 'status', phase: 'testing', message: '执行中' }),
                JSON.stringify({
                  type: 'case_link',
                  block: {
                    type: 'case_link',
                    scope: 'console',
                    history_id: 'h-new',
                    case_id: 'sc-1',
                    round: 1,
                    label: '边界用例',
                    status: 'HTTP 200',
                    tone: 'success',
                  },
                }),
                JSON.stringify({ type: 'text', text: '测试完成' }),
                JSON.stringify({ type: 'done', text: '测试完成', history_id: 'h-new', blocks: [] }),
              ].join('\n') + '\n'
            return new Response(ndjson, { headers: { 'Content-Type': 'application/x-ndjson' } })
          }
          if (url.startsWith('/api/console/runs/')) {
            const ndjson =
              JSON.stringify({ type: 'done', run_id: 'cr-1', status: 'completed', ok: true }) + '\n'
            return new Response(ndjson, { headers: { 'Content-Type': 'application/x-ndjson' } })
          }
          if (url.startsWith('/api/streams/suites/')) {
            const ndjson =
              JSON.stringify({
                type: 'done',
                suite_id: 'ss-1',
                id: 'ss-1',
                status: 'completed',
                stage: 'finished',
                source: 'ai',
                title: null,
                badge: 'AI 测试',
                url: 'ws://127.0.0.1/ws',
                current_round: 1,
                total_rounds: 1,
                completed_cases: 1,
                total_cases: 1,
                cooldown_ms: 500,
                cooldown_remaining_ms: null,
                summary: 'ok',
                error_kind: null,
                error_message: null,
              }) + '\n'
            return new Response(ndjson, { headers: { 'Content-Type': 'application/x-ndjson' } })
          }
          if (url.startsWith('/api/model-testing/runs/')) {
            const ndjson =
              JSON.stringify({
                type: 'done',
                run_id: 'mt-1',
                status: 'completed',
                stage: 'finished',
              }) + '\n'
            return new Response(ndjson, { headers: { 'Content-Type': 'application/x-ndjson' } })
          }
        }
        if (init.method === 'DELETE') {
          return new Response(null, { status: 204 })
        }
        return new Response(
          JSON.stringify({
            ok: true,
            items: [],
            run_id: 'asst-1',
            scope: 'console',
            history_id: null,
            status: 'running',
          }),
          {
            status: 200,
            headers: { 'Content-Type': 'application/json' },
          },
        )
      }),
    )

    const endpoints = await vi.importActual<typeof import('@/api/endpoints')>('@/api/endpoints')

    // Console persistent endpoints
    await endpoints.startConsoleRun({
      method: 'GET',
      url: 'http://127.0.0.1:8000',
      headers: {},
      body_mode: 'none',
      timeout_ms: 1000,
      follow_redirects: false,
    })
    await endpoints.getActiveConsoleRuns()
    const consoleFrames: string[] = []
    await endpoints.followConsoleRun('cr-1', undefined, frame => consoleFrames.push(frame.type))
    await endpoints.cancelConsoleRun('cr-1')
    await endpoints.getConsoleSubCase('rec-1', 'sub-1')

    // Streams active / sub-cases / AI suite endpoints
    await endpoints.getActiveStreams()
    await endpoints.listStreamSubCases('ws-1')
    await endpoints.getStreamSubCase('ws-1', 'child-1')
    const suiteFrames: string[] = []
    await endpoints.followStreamSuite('ss-1', undefined, frame => suiteFrames.push(frame.type))
    await endpoints.cancelStreamSuite('ss-1')

    // Model testing persistent endpoints (including path-encoded case_id with slash)
    await endpoints.startModelTestRun({ models: ['gpt-4o'], rounds: 2, cooldown_ms: 500 })
    await endpoints.getActiveModelTestRuns()
    await endpoints.listModelTestRuns(20, 0)
    await endpoints.getModelTestRun('mt-1')
    await endpoints.getModelTestSubCase('mt-1', 'r1:openai/gpt-4o')
    const modelFrames: string[] = []
    await endpoints.followModelTestRun('mt-1', undefined, frame => modelFrames.push(frame.type))
    await endpoints.cancelModelTestRun('mt-1')
    await endpoints.deleteModelTestRun('mt-1')
    await endpoints.clearModelTestRuns()

    // Assistant endpoints
    await endpoints.startAssistantRun({
      scope: 'console',
      history_id: 'h1',
      messages: [{ role: 'user', content: '测试一下' }],
    })
    await endpoints.getActiveAssistantRuns('console')
    const assistantFrames: string[] = []
    const assistantDone = await endpoints.followAssistantRun('asst-1', undefined, frame =>
      assistantFrames.push(frame.type),
    )
    await endpoints.cancelAssistantRun('asst-1')
    await endpoints.getAssistantThread('console', 'h1')
    await endpoints.migrateAssistantThread('console', 'h1', {
      messages: [{ role: 'user', content: 'hi' }],
    })
    await endpoints.deleteAssistantThread('console', 'h1')

    expect(consoleFrames).toEqual(['done'])
    expect(suiteFrames).toEqual(['done'])
    expect(modelFrames).toEqual(['done'])
    expect(assistantFrames).toEqual(['status', 'case_link', 'text', 'done'])
    expect(assistantDone.history_id).toBe('h-new')

    const requestedPaths = calls.map(c => `${c.method} ${c.url}`)
    expect(requestedPaths).toContain('POST /api/console/runs')
    expect(requestedPaths).toContain('GET /api/console/runs/active')
    expect(requestedPaths).toContain('GET /api/console/runs/cr-1/live')
    expect(requestedPaths).toContain('POST /api/console/runs/cr-1/cancel')
    expect(requestedPaths).toContain('GET /api/console/history/rec-1/cases/sub-1')
    expect(requestedPaths).toContain('GET /api/streams/active')
    expect(requestedPaths).toContain('GET /api/streams/ws-1/cases')
    expect(requestedPaths).toContain('GET /api/streams/ws-1/cases/child-1')
    expect(requestedPaths).toContain('GET /api/streams/suites/ss-1/live')
    expect(requestedPaths).toContain('POST /api/streams/suites/ss-1/cancel')
    expect(requestedPaths).toContain('POST /api/model-testing/runs')
    expect(requestedPaths).toContain('GET /api/model-testing/runs/active')
    expect(requestedPaths).toContain('GET /api/model-testing/runs?limit=20&offset=0')
    expect(requestedPaths).toContain('GET /api/model-testing/runs/mt-1')
    expect(requestedPaths).toContain('GET /api/model-testing/runs/mt-1/cases/r1%3Aopenai/gpt-4o')
    expect(requestedPaths).toContain('GET /api/model-testing/runs/mt-1/live')
    expect(requestedPaths).toContain('POST /api/model-testing/runs/mt-1/cancel')
    expect(requestedPaths).toContain('DELETE /api/model-testing/runs/mt-1')
    expect(requestedPaths).toContain('DELETE /api/model-testing/runs')
    expect(requestedPaths).toContain('POST /api/assistant/runs')
    expect(requestedPaths).toContain('GET /api/assistant/runs/active?scope=console')
    expect(requestedPaths).toContain('GET /api/assistant/runs/asst-1/live')
    expect(requestedPaths).toContain('POST /api/assistant/runs/asst-1/cancel')
    expect(requestedPaths).toContain('GET /api/assistant/threads/console/h1')
    expect(requestedPaths).toContain('PUT /api/assistant/threads/console/h1/migrate')
    expect(requestedPaths).toContain('DELETE /api/assistant/threads/console/h1')
  })

  it('TaskChat atomic fork via run_bound isolates new run conversation, streams clickable CaseLinkBlock chips, and emits events', async () => {
    const streamGate = deferred<{
      type: 'done'
      text: string
      history_id: string
      blocks: CaseLinkBlock[]
    }>()
    let emitFrame!: (frame: AssistantLiveFrame) => void

    window.localStorage.setItem(
      'api-agent.chat.console.old-hist',
      JSON.stringify([
        { role: 'user', content: '旧历史的问题' },
        { role: 'assistant', content: '旧历史的回复' },
      ]),
    )

    endpointMocks.getAssistantThread.mockImplementation(async (_scope: string, historyId: string) => ({
      id: historyId === 'old-hist' ? 'thr-old' : null,
      scope: 'console',
      history_id: historyId,
      title: null,
      active_run_id: null,
      messages:
        historyId === 'old-hist'
          ? [
              { id: 'm1', role: 'user', content: '旧历史的问题', blocks: [] },
              { id: 'm2', role: 'assistant', content: '旧历史的回复', blocks: [] },
            ]
          : [],
    }))
    endpointMocks.startAssistantRun.mockResolvedValue({
      run_id: 'asst-run-fork',
      scope: 'console',
      history_id: 'old-hist',
      status: 'running',
    })
    endpointMocks.followAssistantRun.mockImplementation(
      (_runId: string, _signal: AbortSignal | undefined, onFrame: (frame: AssistantLiveFrame) => void) => {
        emitFrame = onFrame
        return streamGate.promise
      },
    )
    endpointMocks.cancelAssistantRun.mockResolvedValue({
      run_id: 'asst-run-fork',
      status: 'cancelled',
    })

    const { wrapper, store } = mountChat({
      scope: 'console',
      executionId: 'old-hist',
      activeCaseId: 'sc-2',
    })
    await flushPromises()

    expect(wrapper.findAll('article.chat-turn')).toHaveLength(2)

    // Send a new prompt that triggers an AI test and forks away from old-hist
    await wrapper.find('textarea').setValue('帮我跑 2 轮边界测试')
    await wrapper.find('form.composer').trigger('submit')
    await flushPromises()

    // Optimistic prompt must NOT pollute old-hist localStorage before fork decision
    expect(JSON.parse(window.localStorage.getItem('api-agent.chat.console.old-hist') ?? '[]')).toHaveLength(2)
    expect(store.activeAssistantRunId.console).toBe('asst-run-fork')

    // Backend emits testing status & cooling_down status
    emitFrame({ type: 'status', phase: 'testing' })
    await flushPromises()
    expect(wrapper.find('.chat-status-label').text()).toBe('正在执行 AI 测试')
    expect(wrapper.findComponent(AssistantAvatar).props('state')).toBe('reading')

    emitFrame({ type: 'status', phase: 'cooling_down' })
    await flushPromises()
    expect(wrapper.find('.chat-status-label').text()).toBe('轮间冷却中')
    expect(wrapper.findComponent(AssistantAvatar).props('state')).toBe('thinking')

    // Atomic fork run_bound -> new-hist
    emitFrame({
      type: 'run_bound',
      scope: 'console',
      history_id: 'new-hist',
      previous_history_id: 'old-hist',
      badge: 'AI 测试',
      title: 'AI 边界测试',
      forked: true,
      run_id: 'asst-run-fork',
    })
    await flushPromises()

    // Atomic fork MUST discard old-hist turns and keep ONLY the triggering user prompt (+ live status turn)
    const nonStatusTurns = wrapper.findAll('article.chat-turn:not([role="status"])')
    expect(nonStatusTurns.map(turn => turn.find('p').text())).toEqual(['帮我跑 2 轮边界测试'])
    const boundEvents = wrapper.emitted('run-bound')
    expect(boundEvents).toHaveLength(1)
    expect(boundEvents?.[0][0]).toMatchObject({
      history_id: 'new-hist',
      previous_history_id: 'old-hist',
      forked: true,
    })

    // Live CaseLinkBlocks appear as clickable buttons even before done
    const block1: CaseLinkBlock = {
      type: 'case_link',
      scope: 'console',
      history_id: 'new-hist',
      case_id: 'sc-1',
      round: 1,
      label: '空参边界',
      status: 'HTTP 400',
      tone: 'warning',
    }
    const block2: CaseLinkBlock = {
      type: 'case_link',
      scope: 'console',
      history_id: 'new-hist',
      case_id: 'sc-2',
      round: 2,
      label: '正常请求',
      status: 'HTTP 200',
      tone: 'success',
    }
    emitFrame({ type: 'case_link', block: block1 })
    emitFrame({ type: 'case_link', block: block2 })
    await flushPromises()

    expect(wrapper.find('.case-link-list').exists()).toBe(true)
    const chip1 = wrapper.find('.case-link-chip[data-case-id="sc-1"]')
    const chip2 = wrapper.find('.case-link-chip[data-case-id="sc-2"]')
    expect(chip1.attributes('data-tone')).toBe('warning')
    expect(chip2.attributes('data-tone')).toBe('success')
    expect(chip2.attributes('aria-current')).toBe('true')
    expect(chip1.find('.case-link-round').text()).toBe('R1')
    expect(chip2.find('.case-link-round').text()).toBe('R2')
    expect(wrapper.find('.chat-cancel').exists()).toBe(true)

    // Clicking a live CaseLinkBlock emits select-case with the block
    await chip1.trigger('click')
    expect(wrapper.emitted('select-case')?.[0]).toEqual([block1])

    // Complete the run
    streamGate.resolve({
      type: 'done',
      text: '2 轮测试全部完成。',
      history_id: 'new-hist',
      blocks: [block1],
    })
    await flushPromises()

    const completedTurns = wrapper.findAll('article.chat-turn')
    expect(completedTurns).toHaveLength(2)
    expect(completedTurns[0].find('p').text()).toBe('帮我跑 2 轮边界测试')
    expect(completedTurns[1].find('.ai-md').text()).toBe('2 轮测试全部完成。')
    expect(completedTurns[1].findAll('.case-link-chip')).toHaveLength(2)
    expect(store.activeAssistantRunId.console).toBeNull()

    expect(wrapper.emitted('run-completed')).toEqual([
      [{ scope: 'console', historyId: 'new-hist' }],
    ])

    // Clicking a persisted CaseLinkBlock chip also emits select-case
    await wrapper.find('.case-link-chip[data-case-id="sc-2"]').trigger('click')
    expect(wrapper.emitted('select-case')?.[1]).toEqual([block2])
  })

  it('TaskChat unmount NEVER cancels backend run and remount automatically reconnects via workbenchRuns / active runs', async () => {
    const firstStream = deferred<{
      type: 'done'
      text: string
      history_id: string
      blocks: CaseLinkBlock[]
    }>()
    const secondStream = deferred<{
      type: 'done'
      text: string
      history_id: string
      blocks: CaseLinkBlock[]
    }>()
    let firstSignal: AbortSignal | undefined
    let secondOnFrame!: (frame: AssistantLiveFrame) => void
    const sharedPinia = createPinia()

    endpointMocks.getAssistantThread.mockResolvedValue({
      id: 'thr-1',
      scope: 'model_testing',
      history_id: 'mt-1',
      title: null,
      active_run_id: null,
      messages: [],
    })
    endpointMocks.getActiveAssistantRuns.mockResolvedValue({ items: [] })
    endpointMocks.startAssistantRun.mockResolvedValue({
      run_id: 'asst-bg-1',
      scope: 'model_testing',
      history_id: 'mt-1',
      status: 'running',
    })
    endpointMocks.followAssistantRun.mockImplementationOnce((_runId: string, signal?: AbortSignal) => {
      firstSignal = signal
      return firstStream.promise
    })

    const first = mountChat({ scope: 'model_testing', executionId: 'mt-1' }, sharedPinia)
    await flushPromises()

    await first.wrapper.find('textarea').setValue('帮我测 3 轮模型可用性')
    await first.wrapper.find('form.composer').trigger('submit')
    await flushPromises()
    expect(first.store.activeAssistantRunId.model_testing).toBe('asst-bg-1')

    // Simulate navigating to another page: unmount aborts local observer ONLY, NEVER cancels backend run
    first.wrapper.unmount()
    firstStream.reject(new Error('observer aborted'))
    await flushPromises()
    expect(firstSignal?.aborted).toBe(true)
    expect(endpointMocks.cancelAssistantRun).not.toHaveBeenCalled()
    expect(first.store.activeAssistantRunId.model_testing).toBe('asst-bg-1')

    // Second mount (navigating back): auto-reconnects to asst-bg-1 and finishes cleanly
    const followIds: string[] = []
    endpointMocks.getAssistantThread.mockResolvedValue({
      id: 'thr-1',
      scope: 'model_testing',
      history_id: 'mt-1',
      title: null,
      active_run_id: null,
      messages: [{ id: 'u1', role: 'user', content: '帮我测 3 轮模型可用性', blocks: [] }],
    })
    endpointMocks.getActiveAssistantRuns.mockImplementation(async (scope: string) => {
      expect(scope).toBe('model_testing')
      return {
        items: [{ run_id: 'asst-bg-1', scope: 'model_testing', history_id: 'mt-1', status: 'running' }],
      }
    })
    endpointMocks.startAssistantRun.mockRejectedValue(
      new Error('Should not start a new run during reconnect'),
    )
    endpointMocks.followAssistantRun.mockImplementation(
      (runId: string, _signal: AbortSignal | undefined, onFrame: (frame: AssistantLiveFrame) => void) => {
        followIds.push(runId)
        secondOnFrame = onFrame
        return secondStream.promise
      },
    )

    const second = mountChat({ scope: 'model_testing', executionId: 'mt-1' }, sharedPinia)
    await flushPromises()

    expect(followIds).toEqual(['asst-bg-1'])
    expect(second.wrapper.find('article.chat-turn[role="status"]').exists()).toBe(true)

    secondOnFrame({ type: 'status', phase: 'testing' })
    await flushPromises()
    expect(second.wrapper.find('.chat-status-label').text()).toBe('正在执行 AI 测试')

    secondStream.resolve({ type: 'done', text: '重连后收到的最终结论', history_id: 'mt-1', blocks: [] })
    await flushPromises()

    expect(second.wrapper.find('article.chat-turn[role="status"]').exists()).toBe(false)
    expect(second.store.activeAssistantRunId.model_testing).toBeNull()
    expect(endpointMocks.cancelAssistantRun).not.toHaveBeenCalled()
  })

  it('TaskChat migrates legacy localStorage transcript when server thread is empty and falls back on 404/405', async () => {
    window.localStorage.setItem(
      'api-agent.chat.websocket.ws-old',
      JSON.stringify([
        { role: 'user', content: '旧 WS 问题' },
        { role: 'assistant', content: '旧 WS 答案' },
      ]),
    )

    endpointMocks.getAssistantThread.mockResolvedValue({
      id: null,
      scope: 'websocket',
      history_id: 'ws-old',
      title: null,
      active_run_id: null,
      messages: [],
    })
    endpointMocks.startAssistantRun.mockRejectedValue(new ApiError(404, 'not_found', 'Not found'))
    endpointMocks.followAssistantRun.mockRejectedValue(new Error('Should not follow after 404'))
    taskMocks.chatWithAssistant.mockResolvedValue('兼容回退回复')

    const { wrapper } = mountChat({ scope: 'websocket', executionId: 'ws-old' })
    await flushPromises()

    // Legacy messages displayed and migrated in background
    expect(wrapper.findAll('article.chat-turn')).toHaveLength(2)
    expect(endpointMocks.migrateAssistantThread).toHaveBeenCalledTimes(1)
    expect(endpointMocks.migrateAssistantThread).toHaveBeenCalledWith('websocket', 'ws-old', {
      messages: [
        { role: 'user', content: '旧 WS 问题' },
        { role: 'assistant', content: '旧 WS 答案' },
      ],
    })

    // Sending gracefully falls back to chatWithAssistant when /api/assistant/runs returns 404
    await wrapper.find('textarea').setValue('再问一句')
    await wrapper.find('form.composer').trigger('submit')
    await flushPromises()

    expect(taskMocks.chatWithAssistant).toHaveBeenCalledTimes(1)
    const turns = wrapper.findAll('article.chat-turn')
    expect(turns.at(-1)?.find('.ai-md').text()).toBe('兼容回退回复')
  })

  it('TaskChat auto-attaches to thread active_run_id when switching history and supports explicit cancelRun', async () => {
    const activeStream = deferred<{
      type: 'done'
      text: string
      history_id: string
      blocks: CaseLinkBlock[]
    }>()
    const attachedIds: string[] = []
    const cancelledIds: string[] = []

    endpointMocks.getAssistantThread.mockImplementation(async (_scope: string, historyId: string) => ({
      id: `thr-${historyId}`,
      scope: 'tasks',
      history_id: historyId,
      title: null,
      active_run_id: historyId === 'task-running' ? 'asst-live-9' : null,
      messages:
        historyId === 'task-running'
          ? [{ id: 'u1', role: 'user', content: '帮我执行群测', blocks: [] }]
          : [],
    }))
    endpointMocks.startAssistantRun.mockRejectedValue(new Error('unexpected start'))
    endpointMocks.followAssistantRun.mockImplementation((runId: string) => {
      attachedIds.push(runId)
      return activeStream.promise
    })
    endpointMocks.cancelAssistantRun.mockImplementation(async (runId: string) => {
      cancelledIds.push(runId)
      return { run_id: runId, status: 'cancelled' }
    })

    const { wrapper } = mountChat({ scope: 'tasks', executionId: 'task-idle' })
    await flushPromises()

    // Switch to a history item with an active backend assistant run
    await wrapper.setProps({ executionId: 'task-running' })
    await flushPromises()

    expect(attachedIds).toEqual(['asst-live-9'])
    expect(wrapper.find('article.chat-turn[role="status"]').exists()).toBe(true)
    expect(wrapper.find('.chat-cancel').exists()).toBe(true)

    // Clicking the explicit stop button invokes cancelAssistantRun
    await wrapper.find('.chat-cancel').trigger('click')
    await flushPromises()
    expect(cancelledIds).toEqual(['asst-live-9'])

    activeStream.resolve({
      type: 'done',
      text: '已停止，保留部分用例结果。',
      history_id: 'task-running',
      blocks: [],
    })
    await flushPromises()
    expect(wrapper.find('article.chat-turn[role="status"]').exists()).toBe(false)
    expect(wrapper.find('.chat-cancel').exists()).toBe(false)
  })

  it('TaskChat renders clickable persisted CaseLinkBlock chips, status phases, and guards unmount against cancelling attached runs', async () => {
    const attachedGate = deferred<{
      type: 'done'
      text: string
      history_id: string
      blocks: CaseLinkBlock[]
    }>()
    let attachedSignal: AbortSignal | undefined
    let emitFrame!: (frame: AssistantLiveFrame) => void

    const persistedBlock: CaseLinkBlock = {
      type: 'case_link',
      scope: 'console',
      history_id: 'hist-77',
      case_id: 'sc-persisted',
      round: 2,
      label: '持久化子用例',
      status: 'HTTP 200',
      tone: 'success',
    }

    endpointMocks.getAssistantThread.mockResolvedValue({
      id: 'thr-77',
      scope: 'console',
      history_id: 'hist-77',
      title: null,
      active_run_id: 'asst-attached-77',
      messages: [
        { id: 'u1', role: 'user', content: '执行多轮回归', blocks: [] },
        { id: 'a1', role: 'assistant', content: '上一轮完成', blocks: [persistedBlock] },
      ],
    })
    endpointMocks.followAssistantRun.mockImplementation(
      (
        _runId: string,
        signal: AbortSignal | undefined,
        onFrame: (frame: AssistantLiveFrame) => void,
      ) => {
        attachedSignal = signal
        emitFrame = onFrame
        return attachedGate.promise
      },
    )

    const { wrapper } = mountChat({
      scope: 'console',
      executionId: 'hist-77',
      activeCaseId: 'sc-persisted',
    })
    await flushPromises()

    // Persisted CaseLinkBlock renders cleanly and emits select-case on click
    const chip = wrapper.find('.case-link-list .case-link-chip[data-case-id="sc-persisted"]')
    expect(chip.exists()).toBe(true)
    expect(chip.attributes('aria-current')).toBe('true')
    await chip.trigger('click')
    expect(wrapper.emitted('select-case')).toEqual([[persistedBlock]])

    // Live status labels reflect testing and cooling_down phases
    emitFrame({ type: 'status', phase: 'testing' })
    await flushPromises()
    expect(wrapper.find('.chat-status-label').text()).toBe('正在执行 AI 测试')

    emitFrame({ type: 'status', phase: 'cooling_down' })
    await flushPromises()
    expect(wrapper.find('.chat-status-label').text()).toBe('轮间冷却中')

    // Unmount aborts only the local observer and NEVER cancels the backend assistant run
    wrapper.unmount()
    attachedGate.reject(new Error('observer aborted'))
    await flushPromises()
    expect(attachedSignal?.aborted).toBe(true)
    expect(endpointMocks.cancelAssistantRun).not.toHaveBeenCalled()
  })

  it('TaskChat preserves in-flight pending_user_message on reload and trims to 1 round with toast on context_compressed', async () => {
    const { useToastStore } = await import('@/stores/toasts')
    const streamGate = deferred<AssistantLiveFrame & { type: 'done' }>()
    let emitFrame: (frame: AssistantLiveFrame) => void = () => {}

    endpointMocks.getAssistantThread.mockResolvedValue({
      scope: 'console',
      history_id: 'hist-reload-compress',
      title: null,
      active_run_id: 'asst-run-comp',
      pending_user_message: '请帮我分析最近 20 条接口慢查询原因',
      messages: [
        { id: 'u1', role: 'user', content: '旧问题 1', blocks: [] },
        { id: 'a1', role: 'assistant', content: '旧回答 1', blocks: [] },
        { id: 'u2', role: 'user', content: '旧问题 2', blocks: [] },
        { id: 'a2', role: 'assistant', content: '旧回答 2', blocks: [] },
      ],
    })
    endpointMocks.followAssistantRun.mockImplementation(
      (
        _runId: string,
        _signal: AbortSignal | undefined,
        onFrame: (frame: AssistantLiveFrame) => void,
      ) => {
        emitFrame = onFrame
        return streamGate.promise
      },
    )

    const { wrapper } = mountChat({
      scope: 'console',
      executionId: 'hist-reload-compress',
    })
    await flushPromises()

    // Reload mid-run: pending_user_message is immediately shown alongside prior turns without disappearing!
    const renderedTexts = wrapper.findAll('article.chat-turn').map(el => el.text())
    expect(renderedTexts.some(t => t.includes('请帮我分析最近 20 条接口慢查询原因'))).toBe(true)

    // Receiving user_message frame must not duplicate the pending user turn
    emitFrame({ type: 'user_message', text: '请帮我分析最近 20 条接口慢查询原因' })
    await flushPromises()
    const userTurnCount = wrapper.findAll('article.chat-turn[data-role="user"]').length
    expect(userTurnCount).toBe(3)

    // Backend triggers long-thread compression -> pushes bottom-right toast & keeps ONLY latest 1 round
    emitFrame({
      type: 'context_compressed',
      archived_rounds: 2,
      kept_rounds: 1,
      total_compressed_rounds: 2,
    })
    streamGate.resolve({
      type: 'done',
      history_id: 'hist-reload-compress',
      text: '已完成慢查询分析总结。',
      blocks: [],
      compressed: true,
    })
    await flushPromises()

    const toasts = useToastStore()
    expect(toasts.items.some(t => t.title === '已压缩当前对话记录')).toBe(true)

    // Display and localStorage cache keep ONLY the 1 prior round before the new message + current round (4 turns)
    const finalTurns = wrapper.findAll('article.chat-turn')
    expect(finalTurns).toHaveLength(4)
    expect(finalTurns[0].text()).toContain('旧问题 2')
    expect(finalTurns[1].text()).toContain('旧回答 2')
    expect(finalTurns[2].text()).toContain('请帮我分析最近 20 条接口慢查询原因')
    expect(finalTurns[3].text()).toContain('已完成慢查询分析总结。')

    const cached = JSON.parse(
      window.localStorage.getItem('api-agent.chat.console.hist-reload-compress') ?? '[]',
    ) as Array<{ role: string; content: string }>
    expect(cached).toHaveLength(4)
    expect(cached[0].content).toBe('旧问题 2')
    expect(cached[2].content).toBe('请帮我分析最近 20 条接口慢查询原因')
  })

  it('TaskChat prunes old cache immediately upon sending round 5 while preserving prior long rounds 1-4', async () => {
    const { useToastStore } = await import('@/stores/toasts')
    const longAnswer = `长回复内容 ${'测试详情。'.repeat(1200)}` // >6000 chars per reply

    // Preload 3 completed rounds (>18,000 chars total) — sending round 4 must NOT prune!
    const threeRounds = Array.from({ length: 3 }, (_, i) => [
      { id: `u${i + 1}`, role: 'user' as const, content: `问题 ${i + 1}`, blocks: [] },
      { id: `a${i + 1}`, role: 'assistant' as const, content: `回答 ${i + 1} ${longAnswer}`, blocks: [] },
    ]).flat()

    endpointMocks.getAssistantThread.mockResolvedValue({
      scope: 'workbench',
      history_id: 'hist-5-rounds',
      title: null,
      active_run_id: null,
      messages: threeRounds,
    })

    const sentPayloads: Array<{ messages: Array<{ role: string; content: string }> }> = []
    endpointMocks.startAssistantRun.mockImplementation(async (body: { messages: Array<{ role: string; content: string }> }) => {
      sentPayloads.push(body)
      return { run_id: `run-${sentPayloads.length}`, scope: 'workbench', history_id: 'hist-5-rounds', status: 'running' }
    })
    endpointMocks.followAssistantRun.mockImplementation(async (runId: string) => ({
      type: 'done',
      history_id: 'hist-5-rounds',
      text: `回复 ${runId}`,
      blocks: [],
      compressed: false,
    }))

    const { wrapper } = mountChat({
      scope: 'workbench',
      executionId: 'hist-5-rounds',
    })
    await flushPromises()

    // Send 4th round: 3 prior rounds + 1 new = 4 (< 5) -> keep ALL 3 prior rounds despite >18k chars
    await wrapper.find('textarea').setValue('问题 4')
    await wrapper.find('form').trigger('submit')
    await flushPromises()

    expect(sentPayloads[0].messages).toHaveLength(7) // 3 prior rounds (6) + 问题 4
    expect(sentPayloads[0].messages[0].content).toBe('问题 1')
    expect(wrapper.findAll('article.chat-turn')).toHaveLength(8) // 4 full rounds intact
    const toasts = useToastStore()
    expect(toasts.items.some(t => t.title === '已压缩当前对话记录')).toBe(false)

    // Send 5th round: 4 prior rounds + 1 new = 5 (>= 5) -> immediately clear rounds 1..3, keep ONLY round 4 + 问题 5
    await wrapper.find('textarea').setValue('问题 5')
    await wrapper.find('form').trigger('submit')
    await flushPromises()

    expect(sentPayloads[1].messages).toHaveLength(3) // ONLY round 4 (2 msgs) + 问题 5
    expect(sentPayloads[1].messages[0].content).toBe('问题 4')
    expect(sentPayloads[1].messages[1].content).toBe('回复 run-1')
    expect(sentPayloads[1].messages[2].content).toBe('问题 5')
    expect(toasts.items.some(t => t.title === '已压缩当前对话记录')).toBe(true)

    // Final transcript keeps round 4 (prior round) + round 5 (new round) = 4 messages
    const after5 = wrapper.findAll('article.chat-turn')
    expect(after5).toHaveLength(4)
    expect(after5[0].text()).toContain('问题 4')
    expect(after5[2].text()).toContain('问题 5')
    expect(after5[3].text()).toContain('回复 run-2')
  })
})
