import fs from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import { createPinia, setActivePinia } from 'pinia'
import { mount, type VueWrapper } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, test, vi } from 'vitest'
import { h, nextTick } from 'vue'
import HistoryList, { type HistoryEntry } from '@/components/HistoryList.vue'
import ResizableSplit from '@/components/ResizableSplit.vue'
import TestSettingsFields from '@/components/TestSettingsFields.vue'
import TestWorkspace from '@/components/TestWorkspace.vue'
import {
  buildConsoleTestContext,
  buildModelTestingContext,
  buildTaskTestContext,
  buildWebSocketTestContext,
} from '@/lib/assistantContext'
import {
  adjacentWidthRange,
  allocateWorkspaceWidth,
  getWorkspaceMaxWidth,
  resolveWorkspaceBounds,
  WORKSPACE_LAYOUT_BOUNDS,
  workspaceMaxWidth,
} from '@/lib/workspaceLayout'
import {
  consoleSettings,
  modelTestingSettings,
  resetTestSettings,
  taskSettings,
  testSettings,
  webSocketSettings,
  type TestSettingsGroup,
} from '@/lib/testSettings'
import { router } from '@/router'
import { useToastStore } from '@/stores/toasts'
import { PAGE_SCOPES, useWorkbenchRunsStore } from '@/stores/workbenchRuns'
import type { ModelProfile } from '@/api/types'
import { triggerAllResizeObservers } from './setup'

const __dirname = path.dirname(fileURLToPath(import.meta.url))
const mounted: VueWrapper[] = []

function trackMount<T extends VueWrapper>(wrapper: T): T {
  mounted.push(wrapper)
  return wrapper
}

beforeEach(() => {
  setActivePinia(createPinia())
  resetTestSettings()
})

afterEach(() => {
  while (mounted.length) {
    mounted.pop()?.unmount()
  }
})

describe('shared AI testing infrastructure', () => {
  test('HistoryList renders badges after label and before delete, supports legacy badge, running dot, and preserves slots', () => {
    const items: HistoryEntry[] = [
      {
        id: 'ai-run',
        label: 'POST /api/orders 超长标题会被省略但徽标不能被压扁',
        tone: 'info',
        status: '运行中',
        meta: '刚刚',
        running: true,
        badge: 'AI 测试',
        badges: [
          { label: 'AI 测试', tone: 'info', title: '由 Agent 自动编排' },
          { label: '3 轮', tone: 'warning', title: '共 3 轮循环测试' },
        ],
      },
      {
        id: 'legacy-badge',
        label: 'GET /api/health',
        tone: 'success',
        status: '200',
        meta: '1 分钟前',
        badge: 'AI 回归',
      },
      {
        id: 'plain',
        label: 'GET /api/plain',
        tone: 'neutral',
        status: '200',
        meta: '2 分钟前',
      },
    ]

    const wrapper = trackMount(
      mount(HistoryList, {
        props: {
          title: '请求历史',
          items,
          emptyText: '暂无记录',
          activeId: 'ai-run',
          onDelete: vi.fn(),
          onNewTest: null,
        },
        slots: {
          'head-actions': () => [h('span', { class: 'slot-head-marker' }, '头部插槽')],
          prefix: ({ item }: { item: HistoryEntry }) => [
            h('span', { class: 'slot-prefix-marker' }, item.id),
          ],
          actions: ({ item }: { item: HistoryEntry }) => [
            h('span', { class: 'slot-actions-marker' }, `act:${item.id}`),
          ],
        },
      }),
    )

    // Slots preserved
    expect(wrapper.find('.slot-head-marker').text()).toBe('头部插槽')
    expect(wrapper.find('.slot-prefix-marker').text()).toBe('ai-run')
    expect(wrapper.find('.slot-actions-marker').text()).toBe('act:ai-run')

    // Running dot appears only once (for ai-run)
    expect(wrapper.findAll('.history-running-dot')).toHaveLength(1)

    // Badges appear immediately after .history-label and before .history-delete, without duplicating 'AI 测试'
    const firstItem = wrapper.findAll('.history-item')[0]
    const firstHtml = firstItem.html()
    const labelPos = firstHtml.indexOf('class="history-label truncate"')
    const badgesPos = firstHtml.indexOf('class="history-badges"')
    const deletePos = firstHtml.indexOf('class="history-delete"')
    expect(labelPos).toBeGreaterThan(0)
    expect(badgesPos).toBeGreaterThan(labelPos)
    expect(deletePos).toBeGreaterThan(badgesPos)
    expect(firstHtml.match(/AI 测试/g) ?? []).toHaveLength(1)
    expect(firstItem.find('.history-badge-info').attributes('title')).toBe('由 Agent 自动编排')
    const warningBadge = firstItem.find('.history-badge-warning')
    expect(warningBadge.attributes('title')).toBe('共 3 轮循环测试')
    expect(warningBadge.text()).toBe('3 轮')

    // Legacy single badge fallback renders on second item
    const secondItem = wrapper.findAll('.history-item')[1]
    const legacyBadge = secondItem.find('.history-badge-info')
    expect(legacyBadge.attributes('title')).toBe('AI 回归')
    expect(legacyBadge.text()).toBe('AI 回归')

    // CSS guarantees flex: none on badges so they never collapse
    const sfcSource = fs.readFileSync(path.join(__dirname, '../src/components/HistoryList.vue'), 'utf8')
    expect(sfcSource).toMatch(/\.history-badges\s*\{[\s\S]*?flex:\s*none;/)
    expect(sfcSource).toMatch(/\.history-badge\s*\{[\s\S]*?flex:\s*none;/)
  })

  test('workspaceLayout and TestWorkspace support configurable resultsMax override while keeping default 720 intact', async () => {
    // Default remains 720 and immutable
    expect(WORKSPACE_LAYOUT_BOUNDS.results.max).toBe(720)
    expect(workspaceMaxWidth).toBe(360 + 720 + 720)
    expect(getWorkspaceMaxWidth()).toBe(1800)
    expect(getWorkspaceMaxWidth(1400)).toBe(360 + 720 + 1400)
    expect(resolveWorkspaceBounds({ resultsMax: 1400 }).results).toEqual({ min: 320, max: 1400 })
    expect(resolveWorkspaceBounds(100).results).toEqual({ min: 320, max: 320 })

    // allocateWorkspaceWidth expands results up to 1400 when overridden (number or options object)
    const initial = { history: 260, editor: 600, results: 640 }
    expect(allocateWorkspaceWidth(2200, initial, false, 1400)).toEqual({
      history: 260,
      editor: 720,
      results: 1220,
    })
    expect(allocateWorkspaceWidth(2600, initial, false, { resultsMax: 1400 })).toEqual({
      history: 360,
      editor: 720,
      results: 1400,
    })
    // Default without override still caps at 720
    expect(allocateWorkspaceWidth(2600, initial)).toEqual({ history: 360, editor: 720, results: 720 })

    // adjacentWidthRange respects resultsMax override when dragging editor divider
    const wideWidths = { history: 260, editor: 500, results: 1100 }
    expect(adjacentWidthRange(wideWidths, 'editor', false, 1400)).toEqual({ min: 320, max: 720 })
    expect(adjacentWidthRange({ history: 260, editor: 500, results: 1200 }, 'editor', false, 1400)).toEqual({
      min: 320,
      max: 720,
    })
    expect(adjacentWidthRange({ history: 260, editor: 500, results: 1300 }, 'editor', false, 1400)).toEqual({
      min: 400,
      max: 720,
    })

    // Mount real TestWorkspace.vue with resultsMax: 1400
    const wrapper = trackMount(
      mount(TestWorkspace, {
        props: {
          historyKey: 'h',
          editorKey: 'e',
          assistantKey: 'a',
          editorWidth: 360,
          resultsMax: 1400,
        },
      }),
    )

    vi.spyOn(wrapper.element, 'getBoundingClientRect').mockReturnValue({
      width: 2200,
      height: 800,
      top: 0,
      left: 0,
      right: 2200,
      bottom: 800,
      x: 0,
      y: 0,
      toJSON: () => ({}),
    })
    triggerAllResizeObservers()
    await nextTick()

    const splits = wrapper.findAllComponents(ResizableSplit)
    const outerSplit = splits[0]
    const editorSplit = splits[2]
    const outerEl = outerSplit.element as HTMLElement

    const mainWidth = outerSplit.props('size')
    const editorWidth = editorSplit.props('size')
    const totalMaxWidth = Number.parseFloat(outerEl.style.maxWidth)
    const historyWidth = totalMaxWidth - mainWidth
    const resultsWidth = mainWidth - editorWidth

    expect(historyWidth).toBe(200)
    expect(editorWidth).toBe(600)
    expect(resultsWidth).toBe(1400)
    expect(outerEl.style.getPropertyValue('--workspace-results-max')).toBe('1400px')
  })

  test('testSettings and TestSettingsFields support cooldownMs across all 4 groups and persist/reset modelTestingSettings', async () => {
    expect(consoleSettings.cooldownMs).toBe(500)
    expect(webSocketSettings.cooldownMs).toBe(500)
    expect(taskSettings.cooldownMs).toBe(500)
    expect({ ...modelTestingSettings }).toEqual({ timeoutSeconds: 20, concurrency: 4, cooldownMs: 500 })

    // Editing modelTestingSettings persists to dedicated localStorage key
    modelTestingSettings.timeoutSeconds = 45
    modelTestingSettings.concurrency = 8
    modelTestingSettings.cooldownMs = 1200
    expect(JSON.parse(window.localStorage.getItem('api-agent.settings.model_testing') ?? 'null')).toEqual({
      timeoutSeconds: 45,
      concurrency: 8,
      cooldownMs: 1200,
    })

    // Reload restores persisted modelTestingSettings
    vi.resetModules()
    const reloaded = await import('@/lib/testSettings')
    expect({ ...reloaded.modelTestingSettings }).toEqual({ timeoutSeconds: 45, concurrency: 8, cooldownMs: 1200 })

    // resetTestSettings restores defaults and clears storage keys
    reloaded.resetTestSettings()
    expect({ ...reloaded.modelTestingSettings }).toEqual({ timeoutSeconds: 20, concurrency: 4, cooldownMs: 500 })
    expect(window.localStorage.getItem('api-agent.settings.model_testing')).toBeNull()
    expect(window.localStorage.getItem('api-agent.test-settings')).toBeNull()

    // TestSettingsFields renders cooldownMs for all 4 groups and clamps out-of-range edits
    const groups: TestSettingsGroup[] = ['console', 'websocket', 'task', 'model_testing']
    for (const group of groups) {
      resetTestSettings()
      const pinia = createPinia()
      setActivePinia(pinia)
      const toastStore = useToastStore(pinia)

      const wrapper = trackMount(
        mount(TestSettingsFields, {
          props: {
            group,
            disabled: false,
            generationLocked: false,
          },
          global: { plugins: [pinia] },
        }),
      )

      const html = wrapper.html()
      expect(html).toContain('每轮冷却 (ms)')
      expect(html).toMatch(/step="100"/)

      const cooldownLabel = wrapper
        .findAll('label.number-field')
        .find((label) => label.text().includes('每轮冷却 (ms)'))
      expect(cooldownLabel).toBeDefined()
      const inputWrapper = cooldownLabel!.find('input')
      const inputEl = inputWrapper.element as HTMLInputElement

      inputEl.value = '-100'
      await inputWrapper.trigger('change')
      expect(inputEl.value).toBe('0')
      expect(testSettings[group].cooldownMs).toBe(0)

      inputEl.value = '90000'
      await inputWrapper.trigger('change')
      expect(inputEl.value).toBe('60000')
      expect(testSettings[group].cooldownMs).toBe(60000)
      expect(toastStore.items.at(-1)?.title).toMatch(/超出范围/)

      wrapper.unmount()
    }
  })

  test('assistantContext supports 4-page contexts, task settings/draftEndpoints, and strict model testing redaction', () => {
    // Console context with settings + URL credential redaction
    const consoleCtx = buildConsoleTestContext({
      method: 'POST',
      url: 'https://user:pass@api.example.com/v1/orders?api_key=sk-secret-123&page=2',
      headers: { Authorization: 'Bearer top-secret', 'X-Trace': 'ok' },
      bodyMode: 'json',
      body: '{"item":"book"}',
      result: null,
      liveEvents: null,
      localFailure: null,
      responseCleared: false,
      settings: { timeoutMs: 30000, cooldownMs: 800, followRedirects: true },
    })
    expect(consoleCtx.page).toBe('console')
    const consoleReq = consoleCtx.request as { url: string; headers: Record<string, string> }
    expect(consoleReq.headers.Authorization).toBe('[redacted]')
    expect(consoleReq.headers['X-Trace']).toBe('ok')
    expect(consoleReq.url).not.toContain('pass')
    expect(consoleReq.url).not.toContain('sk-secret-123')
    expect(consoleReq.url).toMatch(/page=2/)
    expect(consoleCtx.settings).toEqual({ timeout_ms: 30000, cooldown_ms: 800, follow_redirects: true })

    // WebSocket context with settings
    const wsCtx = buildWebSocketTestContext({
      url: 'wss://ws.example.com/chat?token=ws-secret&room=1',
      headers: { Cookie: 'sid=123' },
      subprotocols: ['v1'],
      session: null,
      events: [],
      settings: { sendIntervalMs: 300, cooldownMs: 1000 },
    })
    expect(wsCtx.page).toBe('websocket')
    const wsReq = wsCtx.request as { url: string; headers: Record<string, string> }
    expect(wsReq.headers.Cookie).toBe('[redacted]')
    expect(wsReq.url).not.toContain('ws-secret')
    expect(wsCtx.settings).toEqual({ send_interval_ms: 300, cooldown_ms: 1000 })

    // Task context with settings (tests_per_url + cooldown_ms) and draftEndpoints
    const taskCtx = buildTaskTestContext({
      origin: 'http://127.0.0.1:8088',
      run: null,
      resultsCleared: false,
      draftEndpointCount: 2,
      draftCaseCount: 6,
      settings: { testsPerUrl: 5, allowWrites: false, observationMs: 15000, wallTimeSeconds: 600, cooldownMs: 750 },
      draftEndpoints: [
        { method: 'GET', path: '/api/items', protocol: 'http', name: '查询列表' },
        { method: 'POST', path: '/api/items', protocol: 'http' },
      ],
    })
    expect(taskCtx.page).toBe('tasks')
    expect(taskCtx.has_result).toBe(false)
    expect(taskCtx.settings).toEqual({
      tests_per_url: 5,
      allow_writes: false,
      observation_ms: 15000,
      wall_time_seconds: 600,
      cooldown_ms: 750,
    })
    expect(taskCtx.draft_endpoints).toEqual([
      { method: 'GET', path: '/api/items', protocol: 'http', name: '查询列表' },
      { method: 'POST', path: '/api/items', protocol: 'http' },
    ])

    // Model testing context: aggregates summary and NEVER leaks raw apiKey
    const sampleModels: ModelProfile[] = [
      {
        id: 'gpt-4o',
        owned_by: 'openai',
        created: null,
        model_type: 'chat',
        type_source: 'inferred',
        availability: { status: 'available', source: 'probed', latency_ms: 210, detail: 'ok' },
        tool_calling: { status: 'supported', source: 'probed', latency_ms: 250, detail: 'tool_calls' },
        streaming: { status: 'supported', source: 'probed', latency_ms: 300, ttft_ms: 90, detail: 'sse' },
        structured_output: { status: 'supported', source: 'probed', latency_ms: 220, detail: 'schema' },
        input_modalities: [{ modality: 'text', status: 'supported', source: 'probed', detail: null }],
        output_modalities: [{ modality: 'text', status: 'supported', source: 'probed', detail: null }],
        raw_metadata: { secret_hint: 'never-include' },
      },
      {
        id: 'broken-model',
        owned_by: 'openai',
        created: null,
        model_type: 'chat',
        type_source: 'inferred',
        availability: { status: 'unavailable', source: 'probed', latency_ms: 100, detail: 'HTTP 502' },
        tool_calling: { status: 'unsupported', source: 'probed', latency_ms: null, detail: null },
        streaming: { status: 'unsupported', source: 'probed', latency_ms: null, ttft_ms: null, detail: null },
        structured_output: { status: 'untested', source: 'untested', latency_ms: null, detail: null },
        input_modalities: [],
        output_modalities: [],
        raw_metadata: {},
      },
    ]

    const modelCtx = buildModelTestingContext({
      baseUrl: 'https://admin:pw123@proxy.example.com/v1?api_key=sk-raw-secret',
      protocol: 'openai',
      useSavedKey: false,
      apiKey: 'sk-super-raw-custom-key-999',
      timeoutSeconds: 30,
      checks: { availability: true, tool_calling: true, streaming: true, structured_output: false },
      cooldownMs: 600,
      models: sampleModels,
      activeModelId: 'gpt-4o',
    })

    expect(modelCtx.page).toBe('model_testing')
    expect(modelCtx.has_result).toBe(true)
    expect(modelCtx.config.protocol).toBe('openai')
    expect(modelCtx.config.use_saved_key).toBe(false)
    expect(modelCtx.config.has_custom_api_key).toBe(true)
    expect(modelCtx.config.timeout_seconds).toBe(30)
    expect(modelCtx.config.checks).toEqual(['availability', 'tool_calling', 'streaming'])
    expect(modelCtx.config.cooldown_ms).toBe(600)
    expect(modelCtx.summary).toEqual({
      total: 2,
      available: 1,
      unavailable: 1,
      tool_supported: 1,
      streaming: 1,
      structured: 1,
    })
    expect(modelCtx.active_model?.id).toBe('gpt-4o')
    expect(modelCtx.active_model?.ttft_ms).toBe(90)
    expect(modelCtx.models_preview).toHaveLength(2)

    // Strict zero-secret guarantee across serialized context
    const serialized = JSON.stringify(modelCtx)
    expect(serialized).not.toContain('sk-super-raw-custom-key-999')
    expect(serialized).not.toContain('sk-raw-secret')
    expect(serialized).not.toContain('pw123')
    expect(serialized).not.toContain('never-include')
  })

  test('workbenchRuns Pinia store isolates per-scope runtime handles and readonly replay across route switches', () => {
    expect(PAGE_SCOPES).toEqual(['console', 'websocket', 'tasks', 'model_testing', 'workbench'])
    const appPinia = createPinia()
    setActivePinia(appPinia)
    const store = useWorkbenchRunsStore()

    // Initial state is null across all 4 scopes
    for (const scope of PAGE_SCOPES) {
      expect(store.activeRunId[scope]).toBeNull()
      expect(store.activeHistoryId[scope]).toBeNull()
      expect(store.activeAssistantRunId[scope]).toBeNull()
      expect(store.readonlyReplay[scope]).toBeNull()
    }

    store.setActiveRun('console', 'run-http-1')
    store.setActiveHistory('console', 'hist-http-1')
    store.setActiveAssistantRun('console', 'asst-1')
    store.enterReadonlyReplay('console', { historyId: 'hist-http-1', caseId: 'r1:c0', round: 1, label: '空参边界' })

    store.setActiveRun('model_testing', 'probe-run-9')
    store.setActiveHistory('tasks', 'task-7')

    expect(store.activeRunId.console).toBe('run-http-1')
    expect(store.activeHistoryId.console).toBe('hist-http-1')
    expect(store.activeAssistantRunId.console).toBe('asst-1')
    expect(store.readonlyReplay.console).toEqual({
      historyId: 'hist-http-1',
      caseId: 'r1:c0',
      round: 1,
      label: '空参边界',
    })
    expect(store.activeRunId.model_testing).toBe('probe-run-9')
    expect(store.activeHistoryId.tasks).toBe('task-7')

    store.exitReadonlyReplay('console')
    expect(store.readonlyReplay.console).toBeNull()
    expect(store.activeRunId.console).toBe('run-http-1')

    // resetScope only clears the target scope
    store.resetScope('console')
    expect(store.activeRunId.console).toBeNull()
    expect(store.activeHistoryId.console).toBeNull()
    expect(store.activeAssistantRunId.console).toBeNull()
    expect(store.activeRunId.model_testing).toBe('probe-run-9')
    expect(store.activeHistoryId.tasks).toBe('task-7')
  })

  test('router defines canonical meta.scope for all 4 test pages while preserving route names and redirects', () => {
    expect(router).toBeTruthy()
    const byPath = new Map(router.getRoutes().map((route) => [route.path, route]))

    expect(byPath.get('/request')?.name).toBe('request')
    expect(byPath.get('/request')?.meta.scope).toBe('console')
    expect(byPath.get('/request')?.meta.title).toBe('接口测试')

    expect(byPath.get('/long-connection')?.name).toBe('long-connection')
    expect(byPath.get('/long-connection')?.meta.scope).toBe('websocket')
    expect(byPath.get('/long-connection')?.meta.title).toBe('WebSocket 调试')

    expect(byPath.get('/testcases')?.name).toBe('testcases')
    expect(byPath.get('/testcases')?.meta.scope).toBe('tasks')
    expect(byPath.get('/testcases')?.meta.title).toBe('智能群测')

    expect(byPath.get('/model-testing')?.name).toBe('model-testing')
    expect(byPath.get('/model-testing')?.meta.scope).toBe('model_testing')
    expect(byPath.get('/model-testing')?.meta.title).toBe('大模型测试')

    // Homepage routes to project center; project workbench & legacy redirects remain intact
    expect(byPath.get('/')?.redirect).toBe('/projects')
    expect(byPath.get('/projects')?.name).toBe('projects')
    expect(byPath.get('/projects/:projectId')?.name).toBe('project-workbench')
    expect(byPath.get('/plan')?.redirect).toBe('/testcases')
    expect(byPath.get('/agent')?.redirect).toBe('/testcases')
  })
})
