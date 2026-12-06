/**
 * 分栏阈值与持久化的行为回归。
 *
 * 覆盖用户明确要求的语义：拖到阈值后不再变化、另一侧不会被挤没、
 * 刷新后尺寸能恢复、存储不可用时仍可拖动。
 */
import fs from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import { createPinia, setActivePinia } from 'pinia'
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, test, vi } from 'vitest'
import { nextTick } from 'vue'
import { triggerAllResizeObservers } from './setup'

const apiMocks = vi.hoisted(() => ({
  getLLMConfig: vi.fn(),
  updateLLMConfig: vi.fn(),
  getLLMModels: vi.fn(),
  pingLLM: vi.fn(),
  engineList: vi.fn(),
  getKnowledgeStatus: vi.fn(),
  listConsoleHistory: vi.fn(),
  getActiveConsoleRuns: vi.fn(),
  listStreams: vi.fn(),
  getActiveStreams: vi.fn(),
  getActiveAssistantRuns: vi.fn(),
}))

const taskApiMocks = vi.hoisted(() => ({
  listTasks: vi.fn(),
}))

vi.mock('@/api/endpoints', () => ({
  getLLMConfig: apiMocks.getLLMConfig,
  updateLLMConfig: apiMocks.updateLLMConfig,
  getLLMModels: apiMocks.getLLMModels,
  pingLLM: apiMocks.pingLLM,
  engineList: apiMocks.engineList,
  getKnowledgeStatus: apiMocks.getKnowledgeStatus,
  listConsoleHistory: apiMocks.listConsoleHistory,
  getActiveConsoleRuns: apiMocks.getActiveConsoleRuns,
  listStreams: apiMocks.listStreams,
  getActiveStreams: apiMocks.getActiveStreams,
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
  selectLLMModel: vi.fn(),
  startAssistantRun: vi.fn(),
  followAssistantRun: vi.fn(),
  cancelAssistantRun: vi.fn(),
  getAssistantThread: vi.fn(),
  migrateAssistantThread: vi.fn(),
  updateKnowledgeConfig: vi.fn(),
  buildKnowledgeIndex: vi.fn(),
}))

vi.mock('@/api/tasks', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/api/tasks')>()
  return {
    ...actual,
    listTasks: taskApiMocks.listTasks,
  }
})

import AppModal from '@/components/AppModal.vue'
import HistoryList from '@/components/HistoryList.vue'
import ModelPicker from '@/components/ModelPicker.vue'
import ResizableSplit from '@/components/ResizableSplit.vue'
import TaskChat from '@/components/TaskChat.vue'
import TestWorkspace from '@/components/TestWorkspace.vue'
import { useEngineSelection } from '@/lib/engines'
import { clampSize, readStoredSize, writeStoredSize } from '@/lib/split'
import {
  adjacentWidthRange,
  allocateWorkspaceWidth,
  WORKSPACE_LAYOUT_BOUNDS as bounds,
} from '@/lib/workspaceLayout'
import { useToastStore } from '@/stores/toasts'
import LongConnection from '@/views/LongConnection.vue'
import RequestConsole from '@/views/RequestConsole.vue'
import SettingsView from '@/views/SettingsView.vue'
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

function dispatchWindowPointer(type: string, init: { pointerId?: number; clientX?: number; clientY?: number }) {
  const event = new Event(type) as PointerEvent
  Object.defineProperties(event, {
    pointerId: { value: init.pointerId ?? 1 },
    clientX: { value: init.clientX ?? 0 },
    clientY: { value: init.clientY ?? 0 },
  })
  window.dispatchEvent(event)
}

function triggerHandlePointerDown(
  wrapper: VueWrapper,
  init: { pointerId?: number; button?: number; clientX?: number; clientY?: number },
) {
  const handle = wrapper.find('.split-handle').element
  const event = new Event('pointerdown', { bubbles: true, cancelable: true }) as PointerEvent
  Object.defineProperties(event, {
    pointerId: { value: init.pointerId ?? 1 },
    button: { value: init.button ?? 0 },
    clientX: { value: init.clientX ?? 0 },
    clientY: { value: init.clientY ?? 0 },
  })
  handle.dispatchEvent(event)
}

function mountMeasuredSplit(
  props: InstanceType<typeof ResizableSplit>['$props'],
  initialWidth = 1200,
  initialHeight = 800,
) {
  let width = initialWidth
  let height = initialHeight
  const wrapper = trackMount(mount(ResizableSplit, { props }))
  vi.spyOn(wrapper.element, 'getBoundingClientRect').mockImplementation(() => makeRect(width, height))
  triggerAllResizeObservers()

  const readCurrentSize = () => Number(wrapper.find('.split-handle').attributes('aria-valuenow'))
  const resize = async (nextWidth: number, nextHeight = height) => {
    width = nextWidth
    height = nextHeight
    triggerAllResizeObservers()
    await nextTick()
  }

  return { wrapper, readCurrentSize, resize }
}

function mountMeasuredWorkspace(saved = true, initialWidth = 850) {
  if (saved) {
    window.localStorage.setItem('history', '205')
    window.localStorage.setItem('editor', '325')
    window.localStorage.setItem('editor.second', '320')
  }
  let width = initialWidth
  const wrapper = trackMount(
    mount(TestWorkspace, {
      props: {
        historyKey: 'history',
        editorKey: 'editor',
        assistantKey: 'assistant',
        editorWidth: 335,
      },
    }),
  )
  vi.spyOn(wrapper.element, 'getBoundingClientRect').mockImplementation(() => makeRect(width))
  triggerAllResizeObservers()

  const splits = () => wrapper.findAllComponents(ResizableSplit)
  const readWidths = () => {
    const [outerSplit, , editorSplit] = splits()
    const mainWidth = outerSplit.props('size')
    const editor = editorSplit.props('size')
    const total = Number.parseFloat((outerSplit.element as HTMLElement).style.maxWidth)
    return { history: total - mainWidth, editor, results: mainWidth - editor }
  }
  const resize = async (nextWidth: number) => {
    width = nextWidth
    triggerAllResizeObservers()
    await nextTick()
  }

  return { wrapper, splits, readWidths, resize }
}

beforeEach(() => {
  setActivePinia(createPinia())
  const selection = useEngineSelection()
  selection.engines.value = []
  selection.selected.value = 'native'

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
  apiMocks.pingLLM.mockResolvedValue({ ok: true, latency_ms: 12, message: 'ok' })
  apiMocks.engineList.mockResolvedValue({
    default: 'native',
    items: [
      { id: 'native', available: true, version: '1.1.0', engine: 'native' },
      { id: 'postman', available: true, version: '2.4.0', engine: 'postman-cli' },
    ],
  })
  apiMocks.getKnowledgeStatus.mockResolvedValue({
    status: 'unconfigured',
    configured: false,
    ready: false,
    retrieval_mode: 'lexical_fallback',
    corpus_hash: 'abc',
    chunk_count: 10,
    vector_count: 0,
    embedding_model: null,
    embedding_dimensions: null,
    built_at: null,
    last_error: null,
    config: {
      enabled: true,
      use_llm_endpoint: true,
      base_url: null,
      effective_base_url: 'https://api.example/v1',
      model: '',
      dimensions: null,
      top_k: 4,
      timeout_seconds: 30,
      has_api_key: false,
      has_effective_api_key: false,
    },
    documents: [],
  })
  apiMocks.listConsoleHistory.mockResolvedValue({ items: [] })
  apiMocks.getActiveConsoleRuns.mockResolvedValue({ items: [] })
  apiMocks.listStreams.mockResolvedValue({ items: [] })
  apiMocks.getActiveStreams.mockResolvedValue({ items: [], manual_sessions: [], ai_suites: [] })
  apiMocks.getActiveAssistantRuns.mockResolvedValue({ items: [] })
  taskApiMocks.listTasks.mockResolvedValue({ items: [] })
})

afterEach(() => {
  while (mounted.length) {
    mounted.pop()?.unmount()
  }
  document.body.classList.remove('split-dragging', 'split-dragging-vertical')
})

describe('split panes, layout bounds, and settings/modal regressions', () => {
  test('temporary viewport compression preserves saved widths and restores the history preference', async () => {
    window.localStorage.setItem('history', '278')
    const pane = mountMeasuredSplit({
      size: 278,
      min: 200,
      minOther: 910,
      fitOther: 620,
      persistKey: 'history',
    })
    await pane.resize(418)
    expect(pane.readCurrentSize()).toBe(102)
    expect(pane.wrapper.emitted('update:size')).toBeUndefined()
    expect(window.localStorage.getItem('history')).toBe('278')
    await pane.resize(1368)
    expect(pane.readCurrentSize()).toBe(278)
  })

  test('the shared workspace redistributes width without persisting temporary sizes and adjusts adjacent panes on drag', async () => {
    const workspace = mountMeasuredWorkspace(true, 850)
    await nextTick()
    expect(workspace.readWidths()).toEqual({ history: 205, editor: 325, results: 320 })

    await workspace.resize(840)
    expect(workspace.readWidths()).toEqual({ history: 200, editor: 320, results: 320 })

    await workspace.resize(420)
    expect(workspace.readWidths()).toEqual({ history: 100, editor: 160, results: 160 })

    await workspace.resize(0)
    await workspace.resize(1300)
    expect(workspace.readWidths()).toEqual({ history: 200, editor: 720, results: 380 })
    expect(window.localStorage.getItem('history')).toBe('205')
    expect(window.localStorage.getItem('editor')).toBe('325')
    expect(window.localStorage.getItem('editor.second')).toBe('320')

    const [outerSplit, , editorSplit] = workspace.splits()
    editorSplit.vm.$emit('update:size', 660)
    await nextTick()
    expect(workspace.readWidths()).toEqual({ history: 200, editor: 660, results: 440 })

    // Right-side history divider trades width directly with its adjacent neighbor (results)
    outerSplit.vm.$emit('update:size', 1060)
    await nextTick()
    expect(workspace.readWidths()).toEqual({ history: 240, editor: 660, results: 400 })
    expect(window.localStorage.getItem('history')).toBe('205')
    expect(window.localStorage.getItem('editor')).toBe('325')
    expect(window.localStorage.getItem('editor.second')).toBe('320')

    outerSplit.vm.$emit('size-commit')
    await nextTick()
    expect(window.localStorage.getItem('history')).toBe('240')
    expect(window.localStorage.getItem('editor')).toBe('660')
    expect(window.localStorage.getItem('editor.second')).toBe('400')
  })

  test('a fresh workspace opens with minimum history width and minimum assistant height', async () => {
    const workspace = mountMeasuredWorkspace(false, 2200)
    await nextTick()
    await workspace.resize(2200)
    expect(workspace.readWidths().history).toBe(bounds.history.min)
    await workspace.resize(1460)
    expect(workspace.readWidths().history).toBe(bounds.history.min)

    const verticalSplit = workspace.splits()[1]
    let height = 800
    vi.spyOn(verticalSplit.element, 'getBoundingClientRect').mockImplementation(() => makeRect(1200, height))

    for (const nextHeight of [640, 800.25, 1600]) {
      height = nextHeight
      triggerAllResizeObservers()
      await nextTick()
      const verticalHandle = verticalSplit.find('[aria-label="调整测试区与 AI 对话高度"]')
      const upperSize = Number(verticalHandle.attributes('aria-valuenow'))
      expect(nextHeight - upperSize).toBe(bounds.assistantHeight.min)
    }
  })

  test('fast pointer moves are coalesced and only the final size is saved', async () => {
    vi.useFakeTimers()
    const pane = mountMeasuredSplit({ size: 300, persistKey: 'size' })
    await nextTick()

    // Quick click before hold threshold does not commit
    triggerHandlePointerDown(pane.wrapper, { pointerId: 1, button: 0, clientX: 300, clientY: 0 })
    dispatchWindowPointer('pointerup', { pointerId: 1, clientX: 300, clientY: 0 })
    expect(pane.wrapper.emitted('size-commit')).toBeUndefined()

    // Hold past HOLD_MS (260ms) to enter dragging
    triggerHandlePointerDown(pane.wrapper, { pointerId: 1, button: 0, clientX: 300, clientY: 0 })
    vi.advanceTimersByTime(260)
    dispatchWindowPointer('pointermove', { pointerId: 1, clientX: 330, clientY: 0 })
    dispatchWindowPointer('pointermove', { pointerId: 1, clientX: 350, clientY: 0 })
    expect(pane.readCurrentSize()).toBe(300)

    // Animation frame coalesces the two moves into a single +50 delta without persisting
    vi.advanceTimersByTime(20)
    await nextTick()
    const resizeEvents = () =>
      (pane.wrapper.emitted('resize') ?? []).map((args) => (args[0] as { delta: number }).delta)
    expect(resizeEvents()).toEqual([50])
    expect(window.localStorage.getItem('size')).toBeNull()

    // Pointer move + release commits final size
    dispatchWindowPointer('pointermove', { pointerId: 1, clientX: 370, clientY: 0 })
    dispatchWindowPointer('pointerup', { pointerId: 1, clientX: 370, clientY: 0 })
    vi.advanceTimersByTime(20)
    await nextTick()
    expect(resizeEvents()).toEqual([50, 20])
    expect(window.localStorage.getItem('size')).toBe('370')
    expect(pane.wrapper.emitted('size-commit')).toHaveLength(1)

    // Keyboard adjustment commits immediately
    await pane.wrapper.find('.split-handle').trigger('keydown', { key: 'ArrowRight' })
    expect(window.localStorage.getItem('size')).toBe('380')
    expect(pane.wrapper.emitted('size-commit')).toHaveLength(2)
  })

  test('a drag-only reservation limits the outer divider without resizing it as the inner divider moves', async () => {
    const pane = mountMeasuredSplit({
      size: 236,
      min: 175,
      minOther: 510,
      fitOther: 510,
      resizeMinOther: 920,
    })
    await nextTick()

    await pane.wrapper.find('.split-handle').trigger('keydown', { key: 'End' })
    expect(pane.readCurrentSize()).toBe(280)
    expect(pane.wrapper.emitted('resize')).toEqual([[{ delta: 44, remaining: 920 }]])

    await pane.wrapper.setProps({ resizeMinOther: 970 })
    await nextTick()
    expect(pane.readCurrentSize()).toBe(280)
    expect(pane.wrapper.emitted('resize')).toHaveLength(1)
  })

  test('a drag past the lower threshold stops at the minimum', () => {
    expect(clampSize({ size: 100, min: 220, available: 1200 })).toBe(220)
    expect(clampSize({ size: -400, min: 220, available: 1200 })).toBe(220)
  })

  test('a drag past the upper threshold stops before squeezing the other pane', () => {
    // 容器 1200，另一侧最小 360 → 本侧最多 840
    expect(clampSize({ size: 1100, min: 220, minOther: 360, available: 1200 })).toBe(840)
    expect(clampSize({ size: 2000, min: 220, minOther: 360, available: 1200 })).toBe(840)
  })

  test('an explicit max caps the size even when the container is wide', () => {
    expect(clampSize({ size: 900, min: 220, max: 600, minOther: 100, available: 2000 })).toBe(600)
  })

  test('a container too small for both minimums still respects the primary minimum', () => {
    // 总宽 500，两侧最小 220+360 已放不下：仍返回本侧最小值而不是更小
    expect(clampSize({ size: 300, min: 220, minOther: 360, available: 500 })).toBe(220)
  })

  test('unmeasured container applies only min/max, not the other-pane limit', () => {
    expect(clampSize({ size: 500, min: 220, minOther: 360, available: 0 })).toBe(500)
  })

  test('changing workspace width transfers space to editor, results, then history in either direction', () => {
    const initial = { history: 260, editor: 600, results: 640 }
    expect(allocateWorkspaceWidth(1600, initial)).toEqual({ history: 260, editor: 700, results: 640 })
    expect(allocateWorkspaceWidth(1660, initial)).toEqual({ history: 260, editor: 720, results: 680 })
    expect(allocateWorkspaceWidth(1720, initial)).toEqual({ history: 280, editor: 720, results: 720 })
    expect(allocateWorkspaceWidth(1400, initial)).toEqual({ history: 260, editor: 500, results: 640 })
    expect(allocateWorkspaceWidth(1200, initial)).toEqual({ history: 260, editor: 320, results: 620 })
    expect(allocateWorkspaceWidth(870, initial)).toEqual({ history: 230, editor: 320, results: 320 })
    const expanded = allocateWorkspaceWidth(1660, initial)
    expect(allocateWorkspaceWidth(1500, expanded)).toEqual({ history: 260, editor: 560, results: 680 })
    expect(allocateWorkspaceWidth(3000, initial)).toEqual({ history: 360, editor: 720, results: 720 })
    expect(allocateWorkspaceWidth(420, initial)).toEqual({ history: 100, editor: 160, results: 160 })
    expect(allocateWorkspaceWidth(400, initial, true)).toEqual({ history: 0, editor: 200, results: 200 })
  })

  test('workspace drag limits reserve both adjacent panes without touching the third', () => {
    const widths = { history: 260, editor: 700, results: 400 }
    expect(adjacentWidthRange(widths, 'history')).toEqual({ min: 240, max: 360 })
    expect(adjacentWidthRange(widths, 'editor')).toEqual({ min: 380, max: 720 })
    expect(adjacentWidthRange({ history: 100, editor: 160, results: 160 }, 'editor')).toEqual({ min: 160, max: 160 })
  })

  test('assistant height obeys both shared bounds including keyboard and restored sizes', async () => {
    window.localStorage.setItem('upper', '240')
    const pane = mountMeasuredSplit({
      direction: 'vertical',
      size: 260,
      min: bounds.upperMinHeight,
      minOther: bounds.assistantHeight.min,
      maxOther: bounds.assistantHeight.max,
      fitOther: bounds.assistantHeight.min,
      persistKey: 'upper',
    })
    await pane.resize(1200, 800.25)
    expect(800.25 - pane.readCurrentSize()).toBe(420)

    await pane.wrapper.find('.split-handle').trigger('keydown', { key: 'End' })
    expect(800.25 - pane.readCurrentSize()).toBe(200)

    await pane.wrapper.find('.split-handle').trigger('keydown', { key: 'Home' })
    expect(800.25 - pane.readCurrentSize()).toBe(420)
  })

  test('saved size is restored, and missing or invalid values fall back', () => {
    expect(readStoredSize('k', 300)).toBe(300)
    writeStoredSize('k', 417)
    expect(readStoredSize('k', 300)).toBe(417)
    window.localStorage.setItem('k', 'not-a-number')
    expect(readStoredSize('k', 300)).toBe(300)
    window.localStorage.setItem('k', '-5')
    expect(readStoredSize('k', 300)).toBe(300)
    expect(readStoredSize(undefined, 300)).toBe(300)
  })

  test('storage being unavailable never blocks dragging', () => {
    vi.spyOn(window, 'localStorage', 'get').mockReturnValue({
      length: 0,
      clear: () => {},
      key: () => null,
      removeItem: () => {},
      getItem: () => {
        throw new Error('denied')
      },
      setItem: () => {
        throw new Error('denied')
      },
    })
    expect(readStoredSize('k', 300)).toBe(300)
    expect(() => writeStoredSize('k', 400)).not.toThrow()
  })

  test('each workspace key keeps its own size', () => {
    writeStoredSize('api-agent.layout.console.history', 240)
    writeStoredSize('api-agent.layout.long-connection.history', 300)
    expect(readStoredSize('api-agent.layout.console.history', 268)).toBe(240)
    expect(readStoredSize('api-agent.layout.long-connection.history', 268)).toBe(300)
  })

  test('the hit band is wide enough to grab without pixel-perfect aiming', () => {
    const source = fs.readFileSync(path.join(__dirname, '../src/components/ResizableSplit.vue'), 'utf8')
    // 命中带必须覆盖整条边界：水平分栏占满高度、垂直分栏占满宽度。
    expect(source).toMatch(/\.split-horizontal > \.split-handle \{[\s\S]*?top: 0;[\s\S]*?bottom: 0;/)
    expect(source).toMatch(/\.split-vertical > \.split-handle \{[\s\S]*?left: 0;[\s\S]*?right: 0;/)
    // 且不能窄到需要精确命中（>= 8px）。
    const widthMatch = source.match(/\.split-horizontal > \.split-handle \{[\s\S]*?width: (\d+)px;/)
    expect(widthMatch).toBeTruthy()
    expect(Number(widthMatch![1])).toBeGreaterThanOrEqual(8)
  })

  test('dragging requires a hold, and drift during the hold cancels it', async () => {
    vi.useFakeTimers()
    const pane = mountMeasuredSplit({ size: 300 })
    await nextTick()

    // Pressing enters holding (not dragging yet)
    triggerHandlePointerDown(pane.wrapper, { pointerId: 1, button: 0, clientX: 300, clientY: 0 })
    await nextTick()
    expect(pane.wrapper.classes()).toContain('holding')
    expect(pane.wrapper.classes()).not.toContain('dragging')

    // Drift > 6px during hold cancels it so text selection isn't mistaken for drag
    dispatchWindowPointer('pointermove', { pointerId: 1, clientX: 308, clientY: 0 })
    await nextTick()
    expect(pane.wrapper.classes()).not.toContain('holding')
    vi.advanceTimersByTime(300)
    await nextTick()
    expect(pane.wrapper.classes()).not.toContain('dragging')

    // Small drift (<= 6px) preserves hold until HOLD_MS elapses
    triggerHandlePointerDown(pane.wrapper, { pointerId: 2, button: 0, clientX: 300, clientY: 0 })
    dispatchWindowPointer('pointermove', { pointerId: 2, clientX: 304, clientY: 0 })
    vi.advanceTimersByTime(260)
    await nextTick()
    expect(pane.wrapper.classes()).toContain('dragging')
    dispatchWindowPointer('pointerup', { pointerId: 2, clientX: 304, clientY: 0 })
  })

  test('a drag session always ends even if the pointer leaves the handle', async () => {
    vi.useFakeTimers()
    const pane = mountMeasuredSplit({ direction: 'vertical', size: 300 })
    await nextTick()

    triggerHandlePointerDown(pane.wrapper, { pointerId: 5, button: 0, clientX: 0, clientY: 300 })
    vi.advanceTimersByTime(260)
    await nextTick()
    expect(pane.wrapper.classes()).toContain('dragging')
    expect(document.body.classList.contains('split-dragging')).toBe(true)
    expect(document.body.classList.contains('split-dragging-vertical')).toBe(true)

    // Pointer released on window (outside the handle) clears dragging and both body classes
    dispatchWindowPointer('pointerup', { pointerId: 5, clientX: 0, clientY: 320 })
    await nextTick()
    expect(pane.wrapper.classes()).not.toContain('dragging')
    expect(document.body.classList.contains('split-dragging')).toBe(false)
    expect(document.body.classList.contains('split-dragging-vertical')).toBe(false)

    // pointercancel on window also ends the drag session cleanly
    triggerHandlePointerDown(pane.wrapper, { pointerId: 6, button: 0, clientX: 0, clientY: 300 })
    vi.advanceTimersByTime(260)
    await nextTick()
    expect(pane.wrapper.classes()).toContain('dragging')
    dispatchWindowPointer('pointercancel', { pointerId: 6, clientX: 0, clientY: 300 })
    await nextTick()
    expect(pane.wrapper.classes()).not.toContain('dragging')
    expect(document.body.classList.contains('split-dragging')).toBe(false)
    expect(document.body.classList.contains('split-dragging-vertical')).toBe(false)

    // Window blur ends an active drag session instead of leaving split-dragging stuck
    triggerHandlePointerDown(pane.wrapper, { pointerId: 7, button: 0, clientX: 0, clientY: 300 })
    vi.advanceTimersByTime(260)
    await nextTick()
    expect(pane.wrapper.classes()).toContain('dragging')
    window.dispatchEvent(new Event('blur'))
    await nextTick()
    expect(pane.wrapper.classes()).not.toContain('dragging')
    expect(document.body.classList.contains('split-dragging')).toBe(false)
    expect(document.body.classList.contains('split-dragging-vertical')).toBe(false)

    // Mouse re-entering after releasing button outside the viewport (buttons === 0) ends the drag cleanly
    triggerHandlePointerDown(pane.wrapper, { pointerId: 8, button: 0, clientX: 0, clientY: 300 })
    vi.advanceTimersByTime(260)
    await nextTick()
    expect(pane.wrapper.classes()).toContain('dragging')
    const releasedMove = new Event('pointermove') as PointerEvent
    Object.defineProperties(releasedMove, {
      pointerId: { value: 8 },
      pointerType: { value: 'mouse' },
      buttons: { value: 0 },
      clientX: { value: 0 },
      clientY: { value: 340 },
    })
    window.dispatchEvent(releasedMove)
    await nextTick()
    expect(pane.wrapper.classes()).not.toContain('dragging')
    expect(document.body.classList.contains('split-dragging')).toBe(false)
    expect(document.body.classList.contains('split-dragging-vertical')).toBe(false)

    const source = fs.readFileSync(path.join(__dirname, '../src/components/ResizableSplit.vue'), 'utf8')
    const template = source.slice(source.indexOf('<template>'))
    expect(template).not.toMatch(/@pointermove|@pointerup/)
  })

  test('the separator uses outlined resize cursors and a plain line without arrow artwork', () => {
    const source = fs.readFileSync(path.join(__dirname, '../src/components/ResizableSplit.vue'), 'utf8')

    expect(source).toMatch(/col-resize/)
    expect(source).toMatch(/row-resize/)
    expect(source).toMatch(/url\("data:image\/svg\+xml,/)
    expect(source).toMatch(/stroke='%23000'/)
    expect(source).toMatch(/fill='%23fff'/)
    expect(source.replace(/cursor:\s*\n?\s*url\("data:image\/svg\+xml,[^"]+"\)/g, '')).not.toMatch(
      /grip-arrow|data:image\/svg/,
    )
    expect(source).toMatch(/\.split-handle:hover > \.split-grip/)

    expect(source).toMatch(/\.split-horizontal > \.split-handle > \.split-grip \{[\s\S]*?width: 1px;/)
    expect(source).toMatch(/\.split-vertical > \.split-handle > \.split-grip \{[\s\S]*?height: 1px;/)
    expect(source).toMatch(/background: var\(--border-subtle\)/)
    expect(source).toMatch(/opacity: 0\.55/)

    expect(source).not.toMatch(/\.split-handle:hover::before/)
    expect(source).not.toMatch(/\.split-handle:focus-visible::before/)
    expect(source).not.toMatch(/cursor: (grab|grabbing)/)
  })

  test('the resize cursor stays locked for the whole drag, not just over the handle', async () => {
    const source = fs.readFileSync(path.join(__dirname, '../src/components/ResizableSplit.vue'), 'utf8')
    const draggingRule = source.slice(source.indexOf('body.split-dragging),'))
    expect(draggingRule).toMatch(/col-resize !important/)
    expect(draggingRule).toMatch(/row-resize !important/)
    expect(draggingRule).toMatch(/url\("data:image\/svg\+xml,/)
    expect(source).toMatch(/body\.split-dragging \*\)[\s\S]{0,400}col-resize !important/)
    expect(source).toMatch(/split-dragging-vertical/)

    // Behavioral check: horizontal drag locks only split-dragging, vertical drag locks split-dragging-vertical too
    vi.useFakeTimers()
    const horizontal = mountMeasuredSplit({ direction: 'horizontal', size: 300 })
    triggerHandlePointerDown(horizontal.wrapper, { pointerId: 10, button: 0, clientX: 300, clientY: 0 })
    vi.advanceTimersByTime(260)
    expect(document.body.classList.contains('split-dragging')).toBe(true)
    expect(document.body.classList.contains('split-dragging-vertical')).toBe(false)
    dispatchWindowPointer('pointerup', { pointerId: 10, clientX: 300, clientY: 0 })

    const vertical = mountMeasuredSplit({ direction: 'vertical', size: 300 })
    triggerHandlePointerDown(vertical.wrapper, { pointerId: 11, button: 0, clientX: 0, clientY: 300 })
    vi.advanceTimersByTime(260)
    expect(document.body.classList.contains('split-dragging')).toBe(true)
    expect(document.body.classList.contains('split-dragging-vertical')).toBe(true)
    dispatchWindowPointer('pointerup', { pointerId: 11, clientX: 0, clientY: 300 })
  })

  test('the three test pages use the shared history, editor, results and assistant layout', async () => {
    const views = [
      { name: 'RequestConsole', component: RequestConsole },
      { name: 'LongConnection', component: LongConnection },
      { name: 'TestCasesView', component: TestCasesView },
    ]

    for (const { name, component } of views) {
      const pinia = createPinia()
      setActivePinia(pinia)
      const wrapper = trackMount(
        mount(component, {
          global: {
            plugins: [pinia],
            stubs: { TaskChat: true },
          },
        }),
      )
      await flushPromises()

      const workspace = wrapper.findComponent(TestWorkspace)
      expect(workspace.exists(), `${name} must use TestWorkspace`).toBe(true)
      expect(workspace.props('historyKey')).toBeTruthy()
      expect(workspace.props('editorKey')).toBeTruthy()
      expect(workspace.props('assistantKey')).toBeTruthy()

      // Every page populates all four slots (history, editor, results, assistant) and delegates splits to TestWorkspace
      expect(workspace.findComponent(HistoryList).exists()).toBe(true)
      expect(workspace.findComponent(TaskChat).exists()).toBe(true)
      expect(wrapper.findAllComponents(ResizableSplit)).toHaveLength(
        workspace.findAllComponents(ResizableSplit).length,
      )

      const verticalSplit = workspace
        .findAllComponents(ResizableSplit)
        .find((split) => split.props('direction') === 'vertical')
      expect(verticalSplit).toBeDefined()
      expect(verticalSplit!.props('maxOther')).toBe(bounds.assistantHeight.max)

      if (name === 'RequestConsole') {
        const historyList = workspace.findComponent(HistoryList)
        expect(typeof historyList.props('onDelete')).toBe('function')
        expect(historyList.props('onClear')).toBeNull()
      }

      wrapper.unmount()
    }
  })

  test('the settings page is a scrollable long form', () => {
    const src = fs.readFileSync(path.join(__dirname, '../src/views/SettingsView.vue'), 'utf8')
    const block = src.slice(src.indexOf('.settings-page {'), src.indexOf('.settings-container {'))
    expect(block).not.toMatch(/display:\s*flex/)
    expect(block).not.toMatch(/^\s*height:\s*100%/m)
    expect(block).toMatch(/min-height:\s*100%/)
  })

  test('model field shows exactly one control', async () => {
    // ModelPicker shows input when models list is empty, select when populated
    const emptyPicker = trackMount(
      mount(ModelPicker, {
        props: { label: '助手模型', models: [], modelValue: 'gpt-4o' },
      }),
    )
    expect(emptyPicker.findAll('input')).toHaveLength(1)
    expect(emptyPicker.findAll('select')).toHaveLength(0)

    const populatedPicker = trackMount(
      mount(ModelPicker, {
        props: { label: '助手模型', models: ['gpt-4o', 'deepseek-chat'], modelValue: 'gpt-4o' },
      }),
    )
    expect(populatedPicker.findAll('select')).toHaveLength(1)
    expect(populatedPicker.findAll('input')).toHaveLength(0)

    // SettingsView toggles custom generation model override and submits generation_model when enabled
    const pinia = createPinia()
    setActivePinia(pinia)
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
    await flushPromises()

    const pickers = wrapper.findAllComponents(ModelPicker)
    expect(pickers).toHaveLength(2)
    expect(pickers[1].props('disabled')).toBe(true)

    const switchInput = wrapper.find('input[role="switch"]')
    expect((switchInput.element as HTMLInputElement).checked).toBe(false)
    await switchInput.setValue(true)
    expect(pickers[1].props('disabled')).toBe(false)

    await pickers[1].find('input').setValue('custom-gen-model')
    const saveBtn = wrapper.findAll('button').find((btn) => btn.text().includes('保存模型配置'))
    expect(saveBtn).toBeDefined()
    await saveBtn!.trigger('click')
    await flushPromises()

    expect(apiMocks.updateLLMConfig).toHaveBeenCalledWith(
      expect.objectContaining({ generation_model: 'custom-gen-model' }),
    )
  })

  test('every engine card exposes a config entry that opens a modal', async () => {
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
    await flushPromises()

    const configButtons = wrapper.findAll('.engine-config-btn')
    expect(configButtons).toHaveLength(2)

    // Native engine modal
    await configButtons[0].trigger('click')
    await vi.dynamicImportSettled()
    await flushPromises()
    const modal = wrapper.findComponent(AppModal)
    expect(modal.props('open')).toBe(true)
    expect(modal.props('title')).toBe('本地原生引擎配置')
    expect(wrapper.find('[role="dialog"]').text()).toContain('本地原生引擎详情')
    expect(wrapper.find('[role="dialog"]').text()).not.toContain('postmanmcp 服务详情')

    // Cancel closes modal
    await wrapper.find('[role="dialog"] button.btn-ghost').trigger('click')
    await nextTick()
    expect(modal.props('open')).toBe(false)

    // Postman engine modal
    await configButtons[1].trigger('click')
    await nextTick()
    expect(modal.props('open')).toBe(true)
    expect(modal.props('title')).toBe('Postman CLI 引擎配置')
    expect(wrapper.find('[role="dialog"]').text()).toContain('postmanmcp 服务详情')

    // Confirm closes modal and pushes feedback toast
    await wrapper.find('[role="dialog"] button.btn-accent').trigger('click')
    await nextTick()
    expect(modal.props('open')).toBe(false)
    expect(toastStore.items.at(-1)?.title).toBe('Postman CLI 引擎 配置已保存')
  })

  test('the modal component locks scroll and supports Esc', async () => {
    const wrapper = trackMount(
      mount(AppModal, {
        props: {
          open: true,
          title: '确认操作',
        },
      }),
    )
    await nextTick()

    expect(document.body.querySelector('[role="dialog"]')).not.toBeNull()
    expect(document.body.style.overflow).toBe('hidden')

    window.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' }))
    await nextTick()
    expect(wrapper.emitted('update:open')).toEqual([[false]])
    expect(wrapper.emitted('cancel')).toHaveLength(1)

    await wrapper.setProps({ open: false })
    await nextTick()
    expect(document.body.style.overflow).toBe('')
  })

  test('SettingsView organizes all sections into four accessible tabs and switches panels cleanly', async () => {
    const pinia = createPinia()
    setActivePinia(pinia)
    const wrapper = trackMount(
      mount(SettingsView, {
        global: {
          plugins: [pinia],
          stubs: {
            Teleport: true,
            ThemePaletteSettings: true,
            KnowledgeBaseSettings: true,
            TestSettingsFields: true,
            TestSkillSettingsCard: true,
          },
        },
      }),
    )
    await flushPromises()

    const tabs = wrapper.findAll('[role="tab"]')
    expect(tabs.map((t) => t.text())).toEqual([
      '模型与知识',
      '测试与引擎',
      '外观与交互',
      '系统与会话',
    ])

    // Default tab is models
    expect(wrapper.find('[data-testid="settings-tab-models"]').attributes('aria-selected')).toBe('true')
    expect(wrapper.find('[data-testid="settings-panel-models"]').isVisible()).toBe(true)
    expect(wrapper.find('[data-testid="settings-panel-testing"]').isVisible()).toBe(false)
    expect(wrapper.find('[data-testid="settings-panel-appearance"]').isVisible()).toBe(false)
    expect(wrapper.find('[data-testid="settings-panel-system"]').isVisible()).toBe(false)

    // Click each remaining tab and verify single visible panel
    await wrapper.find('[data-testid="settings-tab-testing"]').trigger('click')
    expect(wrapper.find('[data-testid="settings-panel-testing"]').isVisible()).toBe(true)
    expect(wrapper.find('[data-testid="settings-panel-models"]').isVisible()).toBe(false)

    await wrapper.find('[data-testid="settings-tab-appearance"]').trigger('click')
    expect(wrapper.find('[data-testid="settings-panel-appearance"]').isVisible()).toBe(true)
    expect(wrapper.find('[data-testid="settings-panel-testing"]').isVisible()).toBe(false)

    await wrapper.find('[data-testid="settings-tab-system"]').trigger('click')
    expect(wrapper.find('[data-testid="settings-panel-system"]').isVisible()).toBe(true)
    expect(wrapper.find('[data-testid="settings-panel-appearance"]').isVisible()).toBe(false)

    // Keyboard ArrowRight wraps back from system -> models
    await wrapper.find('[data-testid="settings-tab-system"]').trigger('keydown', { key: 'ArrowRight' })
    expect(wrapper.find('[data-testid="settings-tab-models"]').attributes('aria-selected')).toBe('true')
    expect(wrapper.find('[data-testid="settings-panel-models"]').isVisible()).toBe(true)
  })
})
