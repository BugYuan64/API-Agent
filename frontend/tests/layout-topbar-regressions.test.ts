import fs from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import { createPinia, setActivePinia } from 'pinia'
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, test, vi } from 'vitest'
import { nextTick } from 'vue'
import { triggerAllResizeObservers } from './setup'

const apiMocks = vi.hoisted(() => ({
  getHealth: vi.fn(),
  engineStatus: vi.fn(),
  engineList: vi.fn(),
  getLLMConfig: vi.fn(),
  listConsoleHistory: vi.fn(),
  getActiveConsoleRuns: vi.fn(),
  listStreams: vi.fn(),
  getActiveStreams: vi.fn(),
  listModelTestRuns: vi.fn(),
  getActiveModelTestRuns: vi.fn(),
  getActiveAssistantRuns: vi.fn(),
}))

const taskApiMocks = vi.hoisted(() => ({
  listTasks: vi.fn(),
}))

vi.mock('@/api/endpoints', () => ({
  getHealth: apiMocks.getHealth,
  engineStatus: apiMocks.engineStatus,
  engineList: apiMocks.engineList,
  getLLMConfig: apiMocks.getLLMConfig,
  listConsoleHistory: apiMocks.listConsoleHistory,
  getActiveConsoleRuns: apiMocks.getActiveConsoleRuns,
  listStreams: apiMocks.listStreams,
  getActiveStreams: apiMocks.getActiveStreams,
  listModelTestRuns: apiMocks.listModelTestRuns,
  getActiveModelTestRuns: apiMocks.getActiveModelTestRuns,
  getActiveAssistantRuns: apiMocks.getActiveAssistantRuns,
  sendConsoleRequest: vi.fn(),
  startConsoleRun: vi.fn(),
  followConsoleRun: vi.fn(),
  cancelConsoleRun: vi.fn(),
  readConsoleHistory: vi.fn(),
  deleteConsoleHistory: vi.fn(),
  getConsoleSubCase: vi.fn(),
  startStream: vi.fn(),
  stopStream: vi.fn(),
  readStream: vi.fn(),
  readStreamInputs: vi.fn(),
  sendStreamMessage: vi.fn(),
  deleteStream: vi.fn(),
  followStreamSuite: vi.fn(),
  cancelStreamSuite: vi.fn(),
  listStreamSubCases: vi.fn(),
  getStreamSubCase: vi.fn(),
  discoverProviderModels: vi.fn(),
  probeProviderModels: vi.fn(),
  probeProviderModelsStream: vi.fn(),
  startModelTestRun: vi.fn(),
  followModelTestRun: vi.fn(),
  cancelModelTestRun: vi.fn(),
  getModelTestRun: vi.fn(),
  getModelTestSubCase: vi.fn(),
  deleteModelTestRun: vi.fn(),
  getLLMModels: vi.fn(),
  selectLLMModel: vi.fn(),
  startAssistantRun: vi.fn(),
  followAssistantRun: vi.fn(),
  cancelAssistantRun: vi.fn(),
  getAssistantThread: vi.fn(),
  migrateAssistantThread: vi.fn(),
}))

vi.mock('vue-router', () => ({
  useRoute: () => ({ query: {}, meta: {} }),
  useRouter: () => ({ push: vi.fn(async () => {}), replace: vi.fn(async () => {}) }),
}))

vi.mock('@/api/tasks', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/api/tasks')>()
  return {
    ...actual,
    listTasks: taskApiMocks.listTasks,
  }
})

import AppTopbar from '@/components/AppTopbar.vue'
import ResizableSplit from '@/components/ResizableSplit.vue'
import TestWorkspace from '@/components/TestWorkspace.vue'
import { engineMeta, useEngineSelection } from '@/lib/engines'
import { useStreamWorkbenchStore } from '@/stores/streamWorkbench'
import LongConnection from '@/views/LongConnection.vue'
import ModelTestingView from '@/views/ModelTestingView.vue'
import RequestConsole from '@/views/RequestConsole.vue'
import TestCasesView from '@/views/TestCasesView.vue'

const __dirname = path.dirname(fileURLToPath(import.meta.url))
const mounted: VueWrapper[] = []

function trackMount<T extends VueWrapper>(wrapper: T): T {
  mounted.push(wrapper)
  return wrapper
}

function makeRect(width: number, height = 800): DOMRect {
  return {
    width,
    height,
    top: 0,
    left: 0,
    right: width,
    bottom: height,
    x: 0,
    y: 0,
    toJSON: () => ({}),
  }
}

beforeEach(() => {
  setActivePinia(createPinia())
  const selection = useEngineSelection()
  selection.engines.value = []
  selection.selected.value = 'native'

  apiMocks.getHealth.mockResolvedValue({ status: 'ok' })
  apiMocks.engineList.mockResolvedValue({ items: [], default: 'native' })
  apiMocks.engineStatus.mockResolvedValue({ available: true, version: '1.1.0', engine: 'native' })
  apiMocks.getLLMConfig.mockResolvedValue({
    enabled: true,
    provider: 'openai',
    base_url: null,
    model: 'gpt-4o',
    generation_model: null,
    timeout_seconds: 60,
    has_api_key: false,
  })
  apiMocks.listConsoleHistory.mockResolvedValue({ items: [] })
  apiMocks.getActiveConsoleRuns.mockResolvedValue({ items: [] })
  apiMocks.listStreams.mockResolvedValue({ items: [] })
  apiMocks.getActiveStreams.mockResolvedValue({ items: [], manual_sessions: [], ai_suites: [] })
  apiMocks.listModelTestRuns.mockResolvedValue({ items: [] })
  apiMocks.getActiveModelTestRuns.mockResolvedValue({ items: [] })
  apiMocks.getActiveAssistantRuns.mockResolvedValue({ items: [] })
  taskApiMocks.listTasks.mockResolvedValue({ items: [] })
})

afterEach(() => {
  while (mounted.length) {
    mounted.pop()?.unmount()
  }
})

describe('layout and topbar regressions', () => {
  test('TestWorkspace hides history rail when container width falls below 3-pane minimum (e.g. 900x800)', async () => {
    let width = 1200
    const wrapper = trackMount(
      mount(TestWorkspace, {
        props: {
          historyKey: 'h',
          editorKey: 'e',
          assistantKey: 'a',
          editorWidth: 360,
          hideHistoryOnNarrow: true,
        },
      }),
    )

    vi.spyOn(wrapper.element, 'getBoundingClientRect').mockImplementation(() => makeRect(width))
    triggerAllResizeObservers()
    await nextTick()

    const splits = wrapper.findAllComponents(ResizableSplit)
    const outerSplit = splits[0]
    const editorSplit = splits[2]
    const outerEl = outerSplit.element as HTMLElement

    expect(outerEl.classList.contains('history-hidden')).toBe(false)

    // Simulate narrow viewport where TestWorkspace collapses right history rail to 42px compact toggle strip
    width = 690
    triggerAllResizeObservers()
    await nextTick()

    expect(outerEl.classList.contains('history-hidden')).toBe(true)
    const compactMain = outerSplit.props('size')
    const compactEditor = editorSplit.props('size')
    const compactTotal = Number.parseFloat(outerEl.style.maxWidth)
    const compactRail = compactTotal - compactMain
    const compactResults = compactMain - compactEditor
    expect(compactRail).toBe(42)
    expect(compactEditor).toBeGreaterThanOrEqual(320)
    expect(compactResults).toBeGreaterThanOrEqual(320)

    // Expanding back restores full flush-right history rail
    width = 1200
    triggerAllResizeObservers()
    await nextTick()

    expect(outerEl.classList.contains('history-hidden')).toBe(false)
    const restoredTotal = Number.parseFloat(outerEl.style.maxWidth)
    expect(restoredTotal - outerSplit.props('size')).toBeGreaterThanOrEqual(200)

    // User clicking the right-edge hide button smoothly collapses to icon-only rail (tooltip-only copy),
    // trades width ONLY with the adjacent results pane (editor width and total workspace width stay pixel-identical),
    // and persists preference.
    const beforeTotal = Number.parseFloat(outerEl.style.maxWidth)
    const beforeEditor = editorSplit.props('size')
    const beforeResults = outerSplit.props('size') - beforeEditor
    const beforeHistory = beforeTotal - outerSplit.props('size')

    const toggleBtn = wrapper.find('[data-testid="btn-toggle-history"]')
    expect(toggleBtn.attributes('aria-expanded')).toBe('true')
    await toggleBtn.trigger('click')
    await nextTick()
    expect(outerEl.classList.contains('history-hidden')).toBe(true)
    expect(toggleBtn.attributes('aria-expanded')).toBe('false')
    expect(window.localStorage.getItem('h.collapsed')).toBe('true')
    expect(toggleBtn.find('.history-rail-tag').exists()).toBe(false)
    expect(toggleBtn.find('.history-toggle-icon').text().trim()).toBe('')
    expect(toggleBtn.find('.history-tooltip').text()).toContain('展开请求历史')

    const collapsedTotal = Number.parseFloat(outerEl.style.maxWidth)
    const collapsedEditor = editorSplit.props('size')
    const collapsedResults = outerSplit.props('size') - collapsedEditor
    expect(collapsedTotal).toBe(beforeTotal)
    expect(collapsedEditor).toBe(beforeEditor)
    expect(collapsedResults).toBe(beforeResults + (beforeHistory - 42))

    await toggleBtn.trigger('click')
    await nextTick()
    expect(outerEl.classList.contains('history-hidden')).toBe(false)
    expect(toggleBtn.attributes('aria-expanded')).toBe('true')
    expect(window.localStorage.getItem('h.collapsed')).toBe('false')
    expect(Number.parseFloat(outerEl.style.maxWidth)).toBe(beforeTotal)
    expect(editorSplit.props('size')).toBe(beforeEditor)
    expect(outerSplit.props('size') - editorSplit.props('size')).toBe(beforeResults)
  })

  test('AppTopbar watches selectedEngine and refreshes engine version on switch', async () => {
    const probed: string[] = []
    apiMocks.engineStatus.mockImplementation(async (id: string) => {
      probed.push(id)
      return id === 'native'
        ? { available: true, version: '1.1.0', engine: 'native' }
        : { available: true, version: '2.4.0', engine: 'postman-cli' }
    })

    const wrapper = trackMount(
      mount(AppTopbar, {
        global: {
          mocks: { $route: { meta: { title: '接口测试' } } },
          stubs: { RouterLink: true },
        },
      }),
    )
    await flushPromises()
    expect(wrapper.text()).toContain('本地原生引擎 v1.1.0')

    useEngineSelection().select('postman')
    await flushPromises()
    expect(probed).toEqual(['native', 'postman'])
    expect(wrapper.text()).toContain('Postman CLI 引擎 v2.4.0')
  })

  test('all 4 workbenches enable hide-history-on-narrow, wrap toolbars cleanly, and ModelTestingView avoids 200px head-actions overflow', async () => {
    const views = [
      { name: 'RequestConsole', component: RequestConsole },
      { name: 'LongConnection', component: LongConnection },
      { name: 'TestCasesView', component: TestCasesView },
      { name: 'ModelTestingView', component: ModelTestingView },
    ]

    for (const { name, component } of views) {
      const pinia = createPinia()
      setActivePinia(pinia)
      const wrapper = trackMount(
        mount(component, {
          global: {
            plugins: [pinia],
            stubs: { TaskChat: true, Teleport: true },
          },
        }),
      )
      await flushPromises()

      const workspace = wrapper.findComponent(TestWorkspace)
      expect(workspace.exists(), `${name} must render TestWorkspace`).toBe(true)
      expect(workspace.props('hideHistoryOnNarrow'), `${name} must set hide-history-on-narrow`).toBe(true)

      if (name === 'ModelTestingView') {
        expect(wrapper.find('.history-head .retest-head-btn').exists()).toBe(false)
      }
      wrapper.unmount()
    }

    const reqResponse = fs.readFileSync(
      path.join(__dirname, '../src/components/console/ConsoleResponsePane.vue'),
      'utf8',
    )
    expect(reqResponse).toMatch(/\.response-stats\s*\{[\s\S]*?flex-wrap:\s*wrap/)
    const lcStage = fs.readFileSync(
      path.join(__dirname, '../src/components/streams/StreamTimelineStage.vue'),
      'utf8',
    )
    expect(lcStage).toMatch(/\.timeline-toolbar\s*\{[\s\S]*?flex-wrap:\s*wrap/)

    expect(engineMeta('postman-cli').name).toBe('Postman CLI 引擎')
  })

  test('AppTopbar syncs version immediately from activeEngine cache before async status resolves', async () => {
    let resolveSlowProbe: ((value: unknown) => void) | undefined
    apiMocks.engineList.mockResolvedValue({
      default: 'native',
      items: [
        { id: 'native', available: true, version: '1.1.0', engine: 'native' },
        { id: 'postman', available: true, version: '1.82.0', engine: 'postman-cli' },
      ],
    })
    apiMocks.engineStatus.mockImplementation((id: string) => {
      if (id === 'postman') {
        return new Promise((resolve) => {
          resolveSlowProbe = resolve
        })
      }
      return Promise.resolve({ available: true, version: '1.1.0', engine: 'native' })
    })

    const wrapper = trackMount(
      mount(AppTopbar, {
        global: {
          mocks: { $route: { meta: { title: '接口测试' } } },
          stubs: { RouterLink: true },
        },
      }),
    )
    await flushPromises()
    expect(wrapper.text()).toContain('本地原生引擎 v1.1.0')

    // Switch to postman: even while slow CLI probe is still pending, cached activeEngine version renders immediately.
    useEngineSelection().select('postman')
    await nextTick()
    expect(wrapper.text()).toContain('Postman CLI 引擎 v1.82.0')

    // Once async probe finishes with an updated version, topbar reflects it too.
    resolveSlowProbe?.({ available: true, version: '1.83.0', engine: 'postman-cli' })
    await flushPromises()
    expect(wrapper.text()).toContain('Postman CLI 引擎 v1.83.0')
  })

  test('ModelTestingView pins col-actions sticky right and RequestConsole/LongConnection wrap narrow toolbars', async () => {
    const modelPinia = createPinia()
    setActivePinia(modelPinia)
    const modelWrapper = trackMount(
      mount(ModelTestingView, {
        global: {
          plugins: [modelPinia],
          stubs: { TaskChat: true, Teleport: true },
        },
      }),
    )
    await flushPromises()
    expect(modelWrapper.findComponent(TestWorkspace).props('editorWidth')).toBe(320)

    const mtTable = fs.readFileSync(
      path.join(__dirname, '../src/components/model-testing/ModelCapabilityTable.vue'),
      'utf8',
    )
    expect(mtTable).toMatch(/\.col-actions\s*\{[\s\S]*?position:\s*sticky;[\s\S]*?right:\s*0;/)

    const reqEditor = fs.readFileSync(
      path.join(__dirname, '../src/components/console/ConsoleRequestEditor.vue'),
      'utf8',
    )
    expect(reqEditor).toMatch(/\.request-head\s*\{[\s\S]*?flex-wrap:\s*wrap/)
    expect(reqEditor).toMatch(/\.url-bar\s*\{[\s\S]*?flex-wrap:\s*wrap/)
    expect(reqEditor).toMatch(/\.tabs\s*\{[\s\S]*?flex-wrap:\s*wrap/)

    const lcConfig = fs.readFileSync(
      path.join(__dirname, '../src/components/streams/StreamConfigPane.vue'),
      'utf8',
    )
    const lcStage = fs.readFileSync(
      path.join(__dirname, '../src/components/streams/StreamTimelineStage.vue'),
      'utf8',
    )
    expect(lcConfig).toMatch(/\.composer-foot\s*\{[\s\S]*?flex-wrap:\s*wrap/)
    expect(lcConfig).toMatch(/\.actions\s*\{[\s\S]*?flex-wrap:\s*wrap/)
    expect(lcStage).toMatch(/\.stage-foot\s*\{[\s\S]*?flex-wrap:\s*wrap/)

    // Mount LongConnection with readonlyReplay.notes populated via streamWorkbench store and verify rendered notes
    const lcPinia = createPinia()
    setActivePinia(lcPinia)
    const streamStore = useStreamWorkbenchStore(lcPinia)
    streamStore.saveSnapshot({
      url: 'ws://127.0.0.1:8088/ws',
      subprotocols: '',
      scheduled: '',
      urlPrefix: '',
      headerRows: [{ name: '', value: '' }],
      outgoing: '',
      filter: 'all',
      autoScroll: true,
      activeHistoryId: 'suite-1',
      activeSessionId: null,
      activeSuiteId: null,
      suiteStatus: null,
      session: null,
      events: [],
      cursor: 0,
      collapsedSequences: [],
      subCases: [],
      subCasesHistoryId: null,
      readonlyReplay: {
        historyId: 'suite-1',
        caseId: 'case-1',
        round: 1,
        label: '握手校验',
        status: 'passed',
        notes: ['首帧延迟正常', '子协议已协商'],
      },
      draftVersion: 0,
    })

    const lcWrapper = trackMount(
      mount(LongConnection, {
        global: {
          plugins: [lcPinia],
          stubs: { TaskChat: true },
        },
      }),
    )
    await flushPromises()
    const notesItems = lcWrapper.findAll('.readonly-notes li').map((item) => item.text())
    expect(notesItems).toEqual(['首帧延迟正常', '子协议已协商'])
  })
})
