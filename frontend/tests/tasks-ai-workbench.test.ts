import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { defineComponent, h, nextTick, type PropType } from 'vue'
import type {
  Catalog,
  TaskProgressFrame,
  TaskRecord,
  TestCase,
} from '@/api/tasks'
import type { AssistantRunBoundPayload, CaseLinkBlock } from '@/api/types'
import HistoryList, { type HistoryEntry } from '@/components/HistoryList.vue'
import TaskDraft from '@/components/TaskDraft.vue'
import TaskResultTree from '@/components/TaskResultTree.vue'
import UrlInput from '@/components/UrlInput.vue'
import {
  activeTaskWait,
  buildHistoryCatalog,
  buildTaskResultTree,
  catalogFromHistory,
  findTaskCaseForResult,
  findTaskResultByCaseId,
  historyToCatalog,
} from '@/lib/taskResults'
import { resetTestSettings, taskSettings } from '@/lib/testSettings'
import { useTasksWorkbenchStore } from '@/stores/tasksWorkbench'
import { useWorkbenchRunsStore } from '@/stores/workbenchRuns'
import LongConnection from '@/views/LongConnection.vue'
import ModelTestingView from '@/views/ModelTestingView.vue'
import RequestConsole from '@/views/RequestConsole.vue'
import TestCasesView from '@/views/TestCasesView.vue'

const taskApiMocks = vi.hoisted(() => ({
  listTasks: vi.fn(),
  readTask: vi.fn(),
  readTaskDocument: vi.fn(),
  startTask: vi.fn(),
  rerunTask: vi.fn(),
  followTask: vi.fn(),
  cancelTask: vi.fn(),
  deleteTask: vi.fn(),
  recognizeDocument: vi.fn(),
  regenerateTests: vi.fn(),
  generateProjectDocument: vi.fn(),
}))

const endpointMocks = vi.hoisted(() => ({
  getLLMConfig: vi.fn(),
  listModelTestRuns: vi.fn(),
  getActiveModelTestRuns: vi.fn(),
  listConsoleHistory: vi.fn(),
  getActiveConsoleRuns: vi.fn(),
  listStreams: vi.fn(),
  getActiveStreams: vi.fn(),
}))

vi.mock('vue-router', () => ({
  useRoute: () => ({ query: {} }),
  useRouter: () => ({ push: vi.fn(), replace: vi.fn() }),
}))

vi.mock('@/api/tasks', async importOriginal => {
  const actual = await importOriginal<typeof import('@/api/tasks')>()
  return {
    ...actual,
    ...taskApiMocks,
  }
})

vi.mock('@/api/endpoints', async importOriginal => {
  const actual = await importOriginal<typeof import('@/api/endpoints')>()
  return {
    ...actual,
    ...endpointMocks,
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
    taskId: { type: String, default: undefined },
    executionId: { type: String as PropType<string | null>, default: null },
    draftVersion: { type: Number, default: 0 },
    currentTest: { type: Object as PropType<Record<string, unknown> | null>, default: null },
    settings: { type: Object as PropType<Record<string, unknown> | null>, default: null },
    baseCatalog: { type: Object as PropType<Catalog | null>, default: null },
    activeCaseId: { type: String as PropType<string | null>, default: null },
  },
  emits: ['busy', 'run-bound', 'run-completed', 'select-case'],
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

const TaskSummaryStub = defineComponent({
  name: 'TaskSummary',
  props: {
    text: { type: String as PropType<string | null>, default: null },
    pending: { type: Boolean, default: false },
    status: { type: String, default: '' },
  },
  setup(props) {
    return () => h('div', { class: 'task-summary-stub' }, props.text || props.status)
  },
})

function makeSampleCases(): TestCase[] {
  return [
    {
      name: '查询健康状态',
      protocol: 'http',
      method: 'GET',
      path: '/health',
      source: 'document',
      kind: 'contract',
      headers: { 'X-Env': 'test' },
      assertions: [{ kind: 'status', expected: 200 }],
    },
    {
      name: '创建订单',
      protocol: 'http',
      method: 'POST',
      path: '/orders',
      source: 'generated',
      kind: 'test',
      headers: { Authorization: 'Bearer {{token}}' },
      body: { sku: 'item-1', qty: 2 },
      assertions: [{ kind: 'status', expected: 201 }],
      extract: [{ name: 'order_id', source: 'json', pointer: '/id' }],
    },
  ]
}

function makeMultiRoundTask(id = 'task-ai-1', overrides: Partial<TaskRecord> = {}): TaskRecord {
  const cases = makeSampleCases()
  return {
    id,
    title: 'AI 多轮订单压测',
    origin: 'http://127.0.0.1:9100',
    source: 'ai',
    badge: 'AI 测试',
    total_rounds: 2,
    current_round: 2,
    cooldown_ms: 800,
    cooldown_remaining_ms: null,
    tests_per_url: 4,
    status: 'completed',
    stage: 'finished',
    current_index: null,
    active_stream: null,
    created_at: '2026-11-27T10:00:00Z',
    error_kind: null,
    summary: '2 轮共执行 4 条用例，第 2 轮创建订单失败。',
    snapshot: {
      origin: 'http://127.0.0.1:9100',
      variables: { token: 'seed-tok', tenant: 'acme' },
      cases,
      operations: [
        { path: '/health', example_index: 0, case_indices: [0] },
        { path: '/orders', example_index: 1, case_indices: [1] },
      ],
      warnings: [],
      engine: 'native-contract-v1',
    },
    results: [
      {
        index: 0,
        case_id: 'r1:c0',
        round: 1,
        case_index: 0,
        execution_index: 0,
        name: '查询健康状态',
        protocol: 'http',
        source: 'document',
        status: 'passed',
        assertions: [{ kind: 'status', expected: 200, actual: 200, passed: true }],
      },
      {
        index: 1,
        case_id: 'r1:c1',
        round: 1,
        case_index: 1,
        execution_index: 1,
        name: '创建订单',
        protocol: 'http',
        source: 'generated',
        status: 'passed',
        assertions: [{ kind: 'status', expected: 201, actual: 201, passed: true }],
      },
      {
        index: 2,
        case_id: 'r2:c0',
        round: 2,
        case_index: 0,
        execution_index: 2,
        name: '查询健康状态',
        protocol: 'http',
        source: 'document',
        status: 'passed',
        assertions: [{ kind: 'status', expected: 200, actual: 200, passed: true }],
      },
      {
        index: 3,
        case_id: 'r2:c1',
        round: 2,
        case_index: 1,
        execution_index: 3,
        name: '创建订单',
        protocol: 'http',
        source: 'generated',
        status: 'failed',
        reason: 'status_mismatch',
        assertions: [{ kind: 'status', expected: 201, actual: 429, passed: false }],
      },
    ],
    ...overrides,
  }
}

const mountedWrappers: VueWrapper[] = []

function mountTestCases(pinia = createPinia()) {
  setActivePinia(pinia)
  const wrapper = mount(TestCasesView, {
    global: {
      plugins: [pinia],
      stubs: {
        TaskChat: TaskChatStub,
        TaskSummary: TaskSummaryStub,
      },
    },
  })
  mountedWrappers.push(wrapper)
  return {
    wrapper,
    pinia,
    workbenchRuns: useWorkbenchRunsStore(pinia),
    tasksStore: useTasksWorkbenchStore(pinia),
  }
}

beforeEach(() => {
  resetTestSettings()
  taskApiMocks.listTasks.mockResolvedValue({ items: [] })
  taskApiMocks.readTask.mockImplementation(async (id: string) =>
    makeMultiRoundTask(id, { status: 'completed', stage: 'finished' }),
  )
  taskApiMocks.readTaskDocument.mockResolvedValue('{}')
  taskApiMocks.startTask.mockImplementation(async () =>
    makeMultiRoundTask('started-default', { status: 'completed', stage: 'finished' }),
  )
  taskApiMocks.rerunTask.mockImplementation(async () =>
    makeMultiRoundTask('rerun-default', { status: 'completed', stage: 'finished' }),
  )
  taskApiMocks.followTask.mockResolvedValue(undefined)
  taskApiMocks.cancelTask.mockImplementation(async (id: string) =>
    makeMultiRoundTask(id, { status: 'cancelled', stage: 'finished' }),
  )
  taskApiMocks.deleteTask.mockResolvedValue(null)
  taskApiMocks.recognizeDocument.mockRejectedValue(new Error('Unexpected recognizeDocument'))
  taskApiMocks.regenerateTests.mockRejectedValue(new Error('Unexpected regenerateTests'))
  taskApiMocks.generateProjectDocument.mockRejectedValue(
    new Error('Unexpected generateProjectDocument'),
  )

  endpointMocks.getLLMConfig.mockResolvedValue(null)
  endpointMocks.listModelTestRuns.mockResolvedValue({
    items: [],
    page: { limit: 50, offset: 0, total: 0 },
  })
  endpointMocks.getActiveModelTestRuns.mockResolvedValue({ items: [] })
  endpointMocks.listConsoleHistory.mockResolvedValue({ items: [] })
  endpointMocks.getActiveConsoleRuns.mockResolvedValue({ items: [] })
  endpointMocks.listStreams.mockResolvedValue({ items: [] })
  endpointMocks.getActiveStreams.mockResolvedValue({
    items: [],
    manual_sessions: [],
    ai_suites: [],
  })
})

afterEach(() => {
  while (mountedWrappers.length > 0) {
    mountedWrappers.pop()?.unmount()
  }
})

describe('tasks-ai-workbench', () => {
  it('taskResults multi-round indexing preserves every round without overwriting, retains variables in catalogFromHistory, and resolves case_id', () => {
    const task = makeMultiRoundTask()
    const tree = buildTaskResultTree(task.snapshot, task.results, { totalRounds: task.total_rounds })
    expect(tree).toHaveLength(2)

    // /health group has both Round 1 and Round 2 results preserved
    const healthGroup = tree[0]
    expect(healthGroup.cases).toHaveLength(2)
    expect(healthGroup.cases.map(item => [item.round, item.caseId, item.result?.status])).toEqual([
      [1, 'r1:c0', 'passed'],
      [2, 'r2:c0', 'passed'],
    ])

    // /orders group preserves Round 1 passed AND Round 2 failed (no overwriting!)
    const ordersGroup = tree[1]
    expect(ordersGroup.cases).toHaveLength(2)
    expect(ordersGroup.cases.map(item => [item.round, item.caseId, item.result?.status])).toEqual([
      [1, 'r1:c1', 'passed'],
      [2, 'r2:c1', 'failed'],
    ])
    expect(ordersGroup.outcomes.find(o => o.status === 'passed')?.count).toBe(1)
    expect(ordersGroup.outcomes.find(o => o.status === 'failed')?.count).toBe(1)

    // Also works when results reuse index=0 across rounds instead of execution_index
    const repeatedIndexResults = [
      {
        index: 0,
        round: 1,
        status: 'passed' as const,
        name: '查询健康状态',
        protocol: 'http' as const,
        source: 'document' as const,
        assertions: [],
      },
      {
        index: 0,
        round: 2,
        status: 'error' as const,
        name: '查询健康状态',
        protocol: 'http' as const,
        source: 'document' as const,
        assertions: [],
      },
    ]
    const repeatedTree = buildTaskResultTree(
      {
        ...task.snapshot,
        cases: [task.snapshot.cases[0]],
        operations: [{ path: '/health', example_index: 0, case_indices: [0] }],
      },
      repeatedIndexResults,
    )
    expect(repeatedTree[0].cases.map(item => [item.round, item.caseId, item.result?.status])).toEqual([
      [1, 'r1:c0', 'passed'],
      [2, 'r2:c0', 'error'],
    ])

    // catalogFromHistory / historyToCatalog / buildHistoryCatalog preserve snapshot.variables
    const converted = catalogFromHistory(task.snapshot, task.title)
    expect(converted.variables).toEqual({ token: 'seed-tok', tenant: 'acme' })
    expect(converted.variables).not.toBe(task.snapshot.variables)
    expect(historyToCatalog).toBe(catalogFromHistory)
    expect(buildHistoryCatalog).toBe(catalogFromHistory)

    // findTaskResultByCaseId and findTaskCaseForResult locate exact multi-round target
    const matchedResult = findTaskResultByCaseId(task.results, 'r2:c1')
    expect(matchedResult?.status).toBe('failed')
    expect(matchedResult?.execution_index).toBe(3)

    const resolved = findTaskCaseForResult(task, 'r2:c1')
    expect(resolved).toBeTruthy()
    expect(resolved?.round).toBe(2)
    expect(resolved?.caseIndex).toBe(1)
    expect(resolved?.case_index).toBe(1)
    expect(resolved?.testCase?.path).toBe('/orders')
    expect(resolved?.result?.status).toBe('failed')

    // activeTaskWait works accurately in Round 2 even when Round 1 already recorded index 0
    const runningRound2 = makeMultiRoundTask('live-r2', {
      status: 'running',
      stage: 'executing',
      current_round: 2,
      current_index: 0,
      results: task.results.slice(0, 2),
    })
    const wait = activeTaskWait(runningRound2)
    expect(wait).toBeTruthy()
    expect(wait?.index).toBe(0)
    expect(wait?.round).toBe(2)
    expect(wait?.caseId).toBe('r2:c0')
  })

  it('TestCasesView removes onBeforeRouteLeave route-blocking completely', () => {
    const viewPath = resolve(__dirname, '../src/views/TestCasesView.vue')
    const source = readFileSync(viewPath, 'utf8')
    expect(source).not.toMatch(/onBeforeRouteLeave/)
    expect(source).not.toMatch(/from\s+['"]vue-router['"]/)
  })

  it('TestCasesView maps AI history badges & running state, forwards tests_per_url/cooldown_ms/draftEndpoints to TaskChat & startTask, and renders cooling_down stage', async () => {
    const startPayloads: Array<Record<string, unknown>> = []
    const coolingTask = makeMultiRoundTask('cooling-task', {
      status: 'running',
      stage: 'cooling_down',
      total_rounds: 3,
      current_round: 2,
      cooldown_remaining_ms: 1500,
    })

    taskApiMocks.listTasks.mockResolvedValue({
      items: [
        {
          id: 'ai-running',
          title: 'AI 回归',
          source: 'ai',
          badge: 'AI 测试',
          total_rounds: 3,
          current_round: 2,
          status: 'running',
          stage: 'cooling_down',
          created_at: '2026-11-27T11:00:00Z',
          error_kind: null,
        },
        {
          id: 'manual-done',
          title: '手动测试',
          source: 'manual',
          badge: null,
          status: 'completed',
          stage: 'finished',
          created_at: '2026-11-27T10:00:00Z',
          error_kind: null,
        },
      ],
    })
    taskApiMocks.startTask.mockImplementation(async (payload: Record<string, unknown>) => {
      startPayloads.push(payload)
      return makeMultiRoundTask('started-1', { status: 'completed', stage: 'finished' })
    })
    taskApiMocks.readTask.mockImplementation(async (id: string) =>
      id === 'cooling-task' ? coolingTask : makeMultiRoundTask(id, { status: 'completed', stage: 'finished' }),
    )
    const coolingFollow = deferred<void>()
    taskApiMocks.followTask.mockImplementation(() => coolingFollow.promise)

    const pinia = createPinia()
    setActivePinia(pinia)
    const tasksStore = useTasksWorkbenchStore(pinia)
    tasksStore.origin = 'http://127.0.0.1:9100'
    tasksStore.catalog = {
      format: 'openapi',
      title: '订单服务',
      endpoints: makeSampleCases(),
      cases: [],
      warnings: [],
    }
    taskSettings.testsPerUrl = 6
    taskSettings.cooldownMs = 1200

    const { wrapper } = mountTestCases(pinia)
    await flushPromises()

    const entries = wrapper.findComponent(HistoryList).props('items') as HistoryEntry[]
    const aiEntry = entries.find(item => item.id === 'ai-running')
    const manualEntry = entries.find(item => item.id === 'manual-done')
    expect(aiEntry?.badges).toEqual([{ label: 'AI 测试', tone: 'info' }])
    expect(aiEntry?.running).toBe(true)
    expect(manualEntry?.badges).toBeUndefined()
    expect(manualEntry?.running).toBe(false)

    // Verify TaskChat receives settings, currentTest, and baseCatalog
    const chatProps = wrapper.findComponent(TaskChatStub).props() as {
      scope: string
      settings: Record<string, unknown>
      currentTest: { settings: Record<string, unknown>; draft_endpoints: unknown[] }
      baseCatalog: Catalog | null
    }
    expect(chatProps.scope).toBe('tasks')
    expect(chatProps.settings.tests_per_url).toBe(6)
    expect(chatProps.settings.testsPerUrl).toBe(6)
    expect(chatProps.settings.cooldown_ms).toBe(1200)
    expect(chatProps.currentTest.settings.tests_per_url).toBe(6)
    expect(chatProps.currentTest.settings.cooldown_ms).toBe(1200)
    expect(chatProps.currentTest.draft_endpoints).toHaveLength(2)
    expect(chatProps.baseCatalog?.endpoints).toHaveLength(2)

    // Submit new catalog forwards cooldown_ms
    await wrapper.find('.actions button.btn-primary').trigger('click')
    await flushPromises()
    expect(startPayloads).toHaveLength(1)
    expect(startPayloads[0].cooldown_ms).toBe(1200)

    // Bind a cooling_down run and verify overview renders cooling_down stage & round badge
    wrapper.findComponent(TaskChatStub).vm.$emit('run-bound', {
      scope: 'tasks',
      history_id: 'cooling-task',
      previous_history_id: null,
      badge: 'AI 测试',
      title: 'AI 冷却中任务',
      forked: false,
    } satisfies AssistantRunBoundPayload)
    await flushPromises()

    expect(wrapper.find('.run-overview').text()).toContain('冷却中')
    expect(wrapper.find('.run-overview').text()).toContain('第 2 / 3 轮')
  })

  it('select-case locks TestCasesView in read-only replay mode, TaskDraft locks inputs & highlights focused case, and TaskResultTree expands & focuses multi-round case', async () => {
    const aiTask = makeMultiRoundTask('task-ai-replay')
    taskApiMocks.readTask.mockResolvedValue(aiTask)
    taskApiMocks.listTasks.mockResolvedValue({ items: [aiTask] })

    const { wrapper, workbenchRuns, tasksStore } = mountTestCases()
    await flushPromises()

    // Trigger @select-case from an AI CaseLinkBlock chip
    wrapper.findComponent(TaskChatStub).vm.$emit('select-case', {
      type: 'case_link',
      scope: 'tasks',
      history_id: 'task-ai-replay',
      case_id: 'r2:c1',
      round: 2,
      label: '第 2 轮 · #2 创建订单',
      status: 'failed',
      tone: 'danger',
    } satisfies CaseLinkBlock)
    await flushPromises()

    expect(workbenchRuns.readonlyReplay.tasks?.caseId).toBe('r2:c1')
    expect(tasksStore.focusedCaseId).toBe('r2:c1')

    const banner = wrapper.find('.readonly-banner')
    expect(banner.exists()).toBe(true)
    expect(banner.text()).toContain('只读回放')
    expect(banner.text()).toContain('第 2 轮')
    expect(banner.text()).toContain('第 2 轮 · #2 创建订单')
    expect(banner.find('.readonly-retest-btn').exists()).toBe(true)

    // Embedded TaskDraft receives readonly=true, focusedCaseId/Index, and blocks mutations
    const draftComp = wrapper.findComponent(TaskDraft)
    expect(draftComp.exists()).toBe(true)
    expect(draftComp.props('readonly')).toBe(true)
    expect(draftComp.props('disabled')).toBe(true)
    expect(draftComp.props('focusedCaseId')).toBe('r2:c1')
    expect(draftComp.props('focusedCaseIndex')).toBe(1)

    // Attempting to emit change while locked must NOT overwrite replayEdits
    draftComp.vm.$emit('change', { kind: 'history', index: 1 }, { ...aiTask.snapshot.cases[1], path: '/hacked' })
    await flushPromises()
    expect(tasksStore.replayEdits[1]).toBeUndefined()

    // Verify TaskDraft readonly DOM markup & locked controls
    expect(draftComp.find('.draft').attributes('data-readonly')).toBe('true')
    const focusedCaseLi = draftComp.find('li.draft-case-focused[data-case-index="1"][data-focused="true"]')
    expect(focusedCaseLi.exists()).toBe(true)
    expect(focusedCaseLi.find('details').attributes('open')).toBeDefined()
    expect(focusedCaseLi.text()).toContain('当前回放')

    const readonlyMethodInput = focusedCaseLi.find('input[value="POST"]')
    const readonlyPathInput = focusedCaseLi.find('input[value="/orders"]')
    expect(readonlyMethodInput.attributes('readonly')).toBeDefined()
    expect(readonlyMethodInput.attributes('disabled')).toBeDefined()
    expect(readonlyPathInput.attributes('readonly')).toBeDefined()
    expect(readonlyPathInput.attributes('disabled')).toBeDefined()
    expect(draftComp.find('button[aria-label="删除 POST /orders"]').attributes('disabled')).toBeDefined()

    const editBtn = focusedCaseLi.find('button[title="只读回放模式，点击「再次测试」后可修改"]')
    expect(editBtn.exists()).toBe(true)
    expect(editBtn.attributes('disabled')).toBeDefined()
    expect(editBtn.text()).toBe('修改请求')
    await editBtn.trigger('click')
    expect(focusedCaseLi.find('form').exists()).toBe(false)

    // Verify embedded TaskResultTree renders round badges, expands group & focused case, and invokes scrollIntoView
    const treeComp = wrapper.findComponent(TaskResultTree)
    expect(treeComp.exists()).toBe(true)
    const treeVm = treeComp.vm as unknown as {
      focusCase: (caseId: string) => boolean
      openGroups: Set<string>
      openCases: Set<string>
    }
    expect(typeof treeVm.focusCase).toBe('function')
    expect(treeVm.openGroups.has('operation:1')).toBe(true)
    expect(treeVm.openCases.has('r2:c1')).toBe(true)
    expect(treeComp.text()).toContain('第 1 轮')
    expect(treeComp.text()).toContain('第 2 轮')

    const focusedCard = treeComp.find('details.case-focused[data-case-id="r2:c1"][data-focused="true"]')
    expect(focusedCard.exists()).toBe(true)
    expect(focusedCard.attributes('open')).toBeDefined()

    const scrollSpy = vi.fn()
    focusedCard.element.scrollIntoView = scrollSpy
    expect(treeVm.focusCase('r2:c1')).toBe(true)
    await nextTick()
    expect(scrollSpy).toHaveBeenCalledTimes(1)
  })

  it('testAgain ("再次测试") unlocks read-only replay, preserves editable catalog with variables, clears run, and increments draftVersion for fresh blank chat', async () => {
    const aiTask = makeMultiRoundTask('task-finished-ai')
    taskApiMocks.readTask.mockResolvedValue(aiTask)
    taskApiMocks.listTasks.mockResolvedValue({ items: [aiTask] })

    const { wrapper, workbenchRuns, tasksStore } = mountTestCases()
    await flushPromises()

    wrapper.findComponent(TaskChatStub).vm.$emit('select-case', {
      type: 'case_link',
      scope: 'tasks',
      history_id: 'task-finished-ai',
      case_id: 'r2:c1',
      round: 2,
      label: '第 2 轮 · #2 创建订单',
      status: 'failed',
      tone: 'danger',
    } satisfies CaseLinkBlock)
    await flushPromises()

    expect(wrapper.find('.readonly-banner').exists()).toBe(true)
    const beforeVersion = wrapper.findComponent(TaskChatStub).props('draftVersion') as number

    // Click 「再次测试」
    await wrapper.find('.readonly-retest-btn').trigger('click')
    await flushPromises()

    expect(wrapper.find('.readonly-banner').exists()).toBe(false)
    expect(workbenchRuns.readonlyReplay.tasks).toBeNull()
    expect(workbenchRuns.activeHistoryId.tasks).toBeNull()
    expect(wrapper.findComponent(TaskChatStub).props('executionId')).toBeNull()
    expect(wrapper.findComponent(TaskChatStub).props('draftVersion')).toBe(beforeVersion + 1)
    expect(wrapper.findComponent(UrlInput).props('address')).toBe('http://127.0.0.1:9100')
    expect(tasksStore.catalog?.endpoints).toHaveLength(2)
    expect(tasksStore.catalog?.variables).toEqual({ token: 'seed-tok', tenant: 'acme' })
    expect(wrapper.findComponent(TaskDraft).props('readonly')).toBe(false)
    expect(wrapper.findComponent(TaskDraft).props('disabled')).toBe(false)

    // Editing is unlocked on the prepared catalog
    wrapper.findComponent(TaskDraft).vm.$emit(
      'change',
      { kind: 'example', operation: 0 },
      { ...tasksStore.catalog!.endpoints[0], path: '/health?fresh=1' },
    )
    await flushPromises()
    expect(tasksStore.catalog?.endpoints[0].path).toBe('/health?fresh=1')

    // newTest clears everything and increments draftVersion again
    const onNewTest = wrapper.findComponent(HistoryList).props('onNewTest') as (() => void) | null
    expect(typeof onNewTest).toBe('function')
    onNewTest!()
    await flushPromises()

    expect(wrapper.findComponent(UrlInput).props('address')).toBe('')
    expect(tasksStore.catalog).toBeNull()
    expect(tasksStore.run).toBeNull()
    expect(workbenchRuns.readonlyReplay.tasks).toBeNull()
    expect(wrapper.findComponent(TaskChatStub).props('draftVersion')).toBe(beforeVersion + 2)
  })

  it('TestCasesView cross-page unmount never cancels running task and remount auto-reconnects followTask with live progress', async () => {
    const sharedPinia = createPinia()
    const firstFollow = deferred<void>()
    const secondFollow = deferred<void>()
    let firstSignal: AbortSignal | undefined
    let secondOnFrame!: (frame: TaskProgressFrame, full: boolean) => void
    const runningTask = makeMultiRoundTask('bg-task-1', {
      status: 'running',
      stage: 'executing',
      current_round: 1,
      current_index: 1,
      results: makeMultiRoundTask().results.slice(0, 1),
      summary: null,
    })

    taskApiMocks.listTasks.mockResolvedValue({ items: [] })
    taskApiMocks.readTask.mockResolvedValue(runningTask)
    taskApiMocks.followTask.mockImplementationOnce((_id: string, signal?: AbortSignal) => {
      firstSignal = signal
      return firstFollow.promise
    })

    const first = mountTestCases(sharedPinia)
    await flushPromises()

    taskApiMocks.listTasks.mockResolvedValue({ items: [runningTask] })
    first.wrapper.findComponent(TaskChatStub).vm.$emit('run-bound', {
      scope: 'tasks',
      history_id: 'bg-task-1',
      previous_history_id: null,
      badge: 'AI 测试',
      title: 'AI 多轮订单压测',
      forked: true,
      run_id: 'asst-1',
    } satisfies AssistantRunBoundPayload)
    await flushPromises()

    expect(first.workbenchRuns.activeRunId.tasks).toBe('bg-task-1')
    expect(first.tasksStore.activeTaskId).toBe('bg-task-1')
    expect(firstSignal).toBeDefined()
    expect(firstSignal?.aborted).toBe(false)

    // Navigate to another route: unmount aborts local followTask observer ONLY, NEVER cancels backend task
    first.wrapper.unmount()
    firstFollow.reject(new Error('observer aborted'))
    await flushPromises()

    expect(firstSignal?.aborted).toBe(true)
    expect(taskApiMocks.cancelTask).not.toHaveBeenCalled()
    expect(first.workbenchRuns.activeRunId.tasks).toBe('bg-task-1')
    expect(first.tasksStore.run?.id).toBe('bg-task-1')
    expect(first.tasksStore.origin).toBe('http://127.0.0.1:9100')

    // Navigate back to Smart Group Testing: remount restores store and auto-reconnects followTask
    const reconnectedIds: string[] = []
    taskApiMocks.followTask.mockImplementationOnce(
      (
        id: string,
        _signal: AbortSignal | undefined,
        onFrame: (frame: TaskProgressFrame, full: boolean) => void,
      ) => {
        reconnectedIds.push(id)
        secondOnFrame = onFrame
        return secondFollow.promise
      },
    )

    const second = mountTestCases(sharedPinia)

    // State hydrated synchronously before mount async calls settle
    expect(second.wrapper.findComponent(UrlInput).props('address')).toBe('http://127.0.0.1:9100')
    expect(second.wrapper.findComponent(TaskChatStub).props('executionId')).toBe('bg-task-1')

    await flushPromises()

    expect(reconnectedIds).toEqual(['bg-task-1'])
    expect(typeof secondOnFrame).toBe('function')

    // Stream cooling_down frame followed by completion
    secondOnFrame(
      {
        type: 'progress',
        status: 'running',
        stage: 'cooling_down',
        current_round: 1,
        total_rounds: 2,
        current_index: null,
        cooldown_remaining_ms: 500,
        active_stream: null,
        error_kind: null,
        results: makeMultiRoundTask().results.slice(0, 2),
        events: [],
        events_seen: 0,
        summary: null,
      },
      true,
    )
    await flushPromises()
    expect(second.wrapper.find('.run-overview').text()).toContain('冷却中')
    expect(second.tasksStore.run?.results).toHaveLength(2)

    secondOnFrame(
      {
        type: 'progress',
        status: 'completed',
        stage: 'finished',
        current_round: 2,
        total_rounds: 2,
        current_index: null,
        cooldown_remaining_ms: null,
        active_stream: null,
        error_kind: null,
        results: makeMultiRoundTask().results.slice(2),
        events: [],
        events_seen: 0,
        summary: '最终总结已生成',
      },
      false,
    )
    secondFollow.resolve()
    await flushPromises()

    expect(second.tasksStore.run?.status).toBe('completed')
    expect(second.tasksStore.run?.results).toHaveLength(4)
    expect(second.wrapper.find('.task-summary-stub').text()).toBe('最终总结已生成')
    expect(second.workbenchRuns.activeRunId.tasks).toBeNull()
    expect(taskApiMocks.cancelTask).not.toHaveBeenCalled()
  })

  it('TestCasesView preserves test document across selectHistory, testAgain, removeOperation, route switch, and submit, and keeps primary 开始测试 button clickable with label 开始测试', async () => {
    const sharedPinia = createPinia()
    const docText = JSON.stringify({
      openapi: '3.0.3',
      info: { title: '客户服务' },
      paths: {
        '/health': { get: { responses: { '200': { description: 'ok' } } } },
        '/orders': { post: { responses: { '201': { description: 'created' } } } },
      },
    })
    const docTask = (id: string, overrides: Partial<TaskRecord> = {}): TaskRecord =>
      makeMultiRoundTask(id, {
        title: '客户服务',
        source: 'manual',
        badge: null,
        total_rounds: 1,
        current_round: 1,
        results: makeMultiRoundTask().results.slice(0, 2),
        snapshot: {
          ...makeMultiRoundTask().snapshot,
          document: { filename: 'customer-api.json' },
        },
        ...overrides,
      })

    const startPayloads: Array<Record<string, unknown>> = []
    const rerunPayloads: Array<Record<string, unknown>> = []
    const docReads: string[] = []
    let createdSeq = 0

    taskApiMocks.listTasks.mockResolvedValue({ items: [docTask('hist-doc-1')] })
    taskApiMocks.readTask.mockImplementation(async (id: string) => docTask(id))
    taskApiMocks.readTaskDocument.mockImplementation(async (id: string) => {
      docReads.push(id)
      return docText
    })
    taskApiMocks.startTask.mockImplementation(async (payload: Record<string, unknown>) => {
      startPayloads.push(payload)
      const id = `started-doc-${++createdSeq}`
      const doc = payload.document as { filename: string } | undefined
      return docTask(id, {
        snapshot: {
          ...docTask(id).snapshot,
          document: doc ? { filename: doc.filename } : undefined,
        },
      })
    })
    taskApiMocks.rerunTask.mockImplementation(async (id: string, payload: Record<string, unknown>) => {
      rerunPayloads.push({ id, ...payload })
      return docTask(`rerun-doc-${++createdSeq}`)
    })

    const page = mountTestCases(sharedPinia)
    await flushPromises()

    // 1. Selecting a history item with a document preserves filename, download link, and clickable 「开始测试」
    page.wrapper.findComponent(HistoryList).vm.$emit('select', 'hist-doc-1')
    await flushPromises()

    const docLink = page.wrapper.find('a.document-name')
    expect(docLink.exists()).toBe(true)
    expect(docLink.attributes('href')).toBe('/api/tasks/hist-doc-1/document')
    expect(docLink.attributes('download')).toBeDefined()
    expect(docLink.text()).toBe('customer-api.json')
    expect(page.wrapper.findComponent(UrlInput).props('address')).toBe('http://127.0.0.1:9100')

    const primaryBtn = page.wrapper.find('.actions button.btn-primary')
    expect(primaryBtn.text()).toBe('开始测试')
    expect(primaryBtn.attributes('disabled')).toBeUndefined()
    expect(page.wrapper.find('.actions').text()).not.toContain('再次测试')

    // 2. Clicking submit on history triggers rerunTask (not startTask) and keeps button label 「开始测试」
    await primaryBtn.trigger('click')
    await flushPromises()
    expect(rerunPayloads).toHaveLength(1)
    expect(rerunPayloads[0].id).toBe('hist-doc-1')
    expect(page.wrapper.find('a.document-name').text()).toBe('customer-api.json')
    expect(page.wrapper.find('.actions button.btn-primary').text()).toBe('开始测试')

    // 3. Clicking 「再次测试」 in results header unlocks catalog while retaining document filename & link
    await page.wrapper.find('.result-actions .retest-btn').trigger('click')
    await flushPromises()
    expect(page.tasksStore.replaySource).toBeNull()
    expect(page.tasksStore.catalog).toBeTruthy()
    expect(page.wrapper.find('a.document-name').text()).toBe('customer-api.json')

    // 4. Removing an operation and switching away/back via tasksWorkbench store preserves document
    await page.wrapper.find('button[aria-label="删除 GET /health"]').trigger('click')
    await flushPromises()
    expect(page.tasksStore.catalog?.endpoints).toHaveLength(1)
    page.wrapper.unmount()

    const remounted = mountTestCases(sharedPinia)
    await flushPromises()
    expect(remounted.wrapper.find('a.document-name').text()).toBe('customer-api.json')
    expect(remounted.tasksStore.catalog?.endpoints).toHaveLength(1)
    expect(remounted.wrapper.find('.actions button.btn-primary').text()).toBe('开始测试')
    expect(remounted.wrapper.find('.actions button.btn-primary').attributes('disabled')).toBeUndefined()

    await remounted.wrapper.find('.actions button.btn-primary').trigger('click')
    await flushPromises()
    expect(startPayloads).toHaveLength(1)
    expect(startPayloads[0].document).toEqual({ filename: 'customer-api.json', text: docText })
    expect(remounted.wrapper.find('a.document-name').text()).toBe('customer-api.json')

    // 5. Even if testAgain runs BEFORE background prefetch finishes (cold documentInput), sourceDocument still loads from documentSourceId
    const coldStartPayloads: Array<Record<string, unknown>> = []
    const coldPrefetchGate = deferred<string>()
    let coldReadCount = 0
    taskApiMocks.listTasks.mockResolvedValue({ items: [docTask('cold-1')] })
    taskApiMocks.readTask.mockImplementation(async (id: string) => docTask(id))
    taskApiMocks.readTaskDocument.mockImplementation((id: string) => {
      docReads.push(id)
      coldReadCount++
      return coldReadCount === 1 ? coldPrefetchGate.promise : Promise.resolve(docText)
    })
    taskApiMocks.startTask.mockImplementation(async (payload: Record<string, unknown>) => {
      coldStartPayloads.push(payload)
      return docTask('cold-started')
    })

    const coldPage = mountTestCases(createPinia())
    await flushPromises()
    coldPage.wrapper.findComponent(HistoryList).vm.$emit('select', 'cold-1')
    await flushPromises()
    expect(coldPage.tasksStore.document).toBeNull()

    await coldPage.wrapper.find('.result-actions .retest-btn').trigger('click')
    await flushPromises()
    expect(coldPage.wrapper.find('a.document-name').text()).toBe('customer-api.json')

    await coldPage.wrapper.find('.actions button.btn-primary').trigger('click')
    await flushPromises()
    expect(coldStartPayloads).toHaveLength(1)
    expect(coldStartPayloads[0].document).toEqual({ filename: 'customer-api.json', text: docText })
    expect(docReads.length).toBeGreaterThanOrEqual(2)
  })

  it('TestCasesView handles AI-triggered tasks without a document cleanly and all 4 workbenches keep primary submit button labels stable', async () => {
    const aiNoDoc = makeMultiRoundTask('ai-no-doc-1', {
      status: 'completed',
      stage: 'finished',
    })
    const rerunPayloads: Array<Record<string, unknown>> = []
    const startPayloads: Array<Record<string, unknown>> = []

    taskApiMocks.listTasks.mockResolvedValue({ items: [aiNoDoc] })
    taskApiMocks.readTask.mockResolvedValue(aiNoDoc)
    taskApiMocks.rerunTask.mockImplementation(async (id: string, payload: Record<string, unknown>) => {
      rerunPayloads.push({ id, ...payload })
      return makeMultiRoundTask('ai-no-doc-rerun')
    })
    taskApiMocks.startTask.mockImplementation(async (payload: Record<string, unknown>) => {
      startPayloads.push(payload)
      return makeMultiRoundTask('ai-no-doc-start')
    })

    const page = mountTestCases()
    await flushPromises()

    page.wrapper.findComponent(TaskChatStub).vm.$emit('run-bound', {
      scope: 'tasks',
      history_id: 'ai-no-doc-1',
      previous_history_id: null,
      badge: 'AI 测试',
      title: 'AI 多轮订单压测',
      forked: true,
      run_id: 'asst-no-doc',
    } satisfies AssistantRunBoundPayload)
    await flushPromises()

    expect(page.wrapper.find('.document-name').text()).toBe('未上传接口文档')
    expect(page.wrapper.find('.actions button.btn-primary').text()).toBe('开始测试')
    expect(page.wrapper.find('.actions button.btn-primary').attributes('disabled')).toBeUndefined()

    await page.wrapper.find('.actions button.btn-primary').trigger('click')
    await flushPromises()
    expect(rerunPayloads).toHaveLength(1)
    expect(rerunPayloads[0].id).toBe('ai-no-doc-1')

    await page.wrapper.find('.result-actions .retest-btn').trigger('click')
    await flushPromises()
    expect(page.wrapper.find('.actions button.btn-primary').text()).toBe('开始测试')

    await page.wrapper.find('.actions button.btn-primary').trigger('click')
    await flushPromises()
    expect(startPayloads).toHaveLength(1)
    expect('document' in startPayloads[0]).toBe(false)

    // Verify all 4 workbenches keep their real primary submit button labels stable in rendered DOM
    const modelPinia = createPinia()
    setActivePinia(modelPinia)
    const modelWrapper = mount(ModelTestingView, {
      global: { plugins: [modelPinia], stubs: { TaskChat: TaskChatStub, AppModal: true } },
    })
    mountedWrappers.push(modelWrapper)

    const consolePinia = createPinia()
    setActivePinia(consolePinia)
    const consoleWrapper = mount(RequestConsole, {
      global: { plugins: [consolePinia], stubs: { TaskChat: TaskChatStub } },
    })
    mountedWrappers.push(consoleWrapper)

    const streamPinia = createPinia()
    setActivePinia(streamPinia)
    const streamWrapper = mount(LongConnection, {
      global: { plugins: [streamPinia], stubs: { TaskChat: TaskChatStub } },
    })
    mountedWrappers.push(streamWrapper)
    await flushPromises()

    expect(modelWrapper.findAll('.config-actions .action-btn')[1].text()).toContain('开始探测（0）')
    expect(consoleWrapper.find('.url-bar > button.btn-accent').text()).toContain('发送')
    expect(streamWrapper.find('.actions .start-button').text()).toContain('开始连接')
  })
})
