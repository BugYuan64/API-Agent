/** Targeted regressions for frontend lifecycle, streaming, palette/theme, and rendering optimizations. */
import fs from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import { nextTick } from 'vue'
import { createPinia, setActivePinia } from 'pinia'
import { flushPromises, mount } from '@vue/test-utils'
import { describe, expect, it, vi } from 'vitest'
import { ApiError, readConsoleFrames } from '@/api/client'
import * as endpoints from '@/api/endpoints'
import { transitionTheme } from '@/lib/appearance'
import { buildConsoleTestContext, redactSnapshotUrl } from '@/lib/assistantContext'
import { chatTranscriptKey } from '@/lib/chatHistory'
import { useEngineSelection } from '@/lib/engines'
import { DEFAULT_PALETTES, savePalette } from '@/lib/palette'
import AiMarkdown from '@/components/AiMarkdown.vue'
import AppModal from '@/components/AppModal.vue'
import CopyButton from '@/components/CopyButton.vue'
import HistoryList from '@/components/HistoryList.vue'
import HistoryView from '@/views/HistoryView.vue'

vi.mock('vue-router', async () => {
  const actual = await vi.importActual<typeof import('vue-router')>('vue-router')
  return {
    ...actual,
    useRouter: () => ({ push: vi.fn() }),
  }
})

describe('optimization regressions', () => {
  it('readNdjsonStream flushes trailing EOF frame without newline and rejects corrupt JSON as incomplete_stream', async () => {
    const noNewline = new Response('{"type":"result","result":{"ok":true}}', {
      headers: { 'Content-Type': 'application/x-ndjson' },
    })
    expect(await readConsoleFrames(noNewline, () => {})).toEqual({ ok: true })

    const malformed = new Response('{"type":"result"\n', {
      headers: { 'Content-Type': 'application/x-ndjson' },
    })
    await expect(readConsoleFrames(malformed, () => {})).rejects.toSatisfy(
      (err: unknown) => err instanceof ApiError && err.code === 'incomplete_stream',
    )
  })

  it('endpoints.ts URL-encodes interpolated path parameters including agent report via request()', async () => {
    const urls: string[] = []
    vi.stubGlobal(
      'fetch',
      vi.fn(async (url: string) => {
        urls.push(url)
        if (url.endsWith('/report')) return new Response('# Report\nOK', { status: 200 })
        return new Response(JSON.stringify({ ok: true }), {
          status: 200,
          headers: { 'Content-Type': 'application/json' },
        })
      }),
    )

    await endpoints.listEnvironments('proj/a?b#c')
    await endpoints.deleteConsoleHistory('rec/1?x=1')
    await endpoints.readStream('ws/1#frag', 0, 500)
    await endpoints.deleteExecution('exec/1?k=v')
    await endpoints.getAgentRun('run/1#top')
    const report = await endpoints.getAgentReport('run/1#top')

    expect(report).toBe('# Report\nOK')
    expect(urls).toContain('/api/projects/proj%2Fa%3Fb%23c/environments?limit=50&offset=0')
    expect(urls).toContain('/api/console/history/rec%2F1%3Fx%3D1')
    expect(urls).toContain('/api/streams/ws%2F1%23frag?after=0&wait_ms=500')
    expect(urls).toContain('/api/executions/exec%2F1%3Fk%3Dv')
    expect(urls).toContain('/api/agent/runs/run%2F1%23top')
    expect(urls).toContain('/api/agent/runs/run%2F1%23top/report')
  })

  it('HistoryList avoids Vue 3 double-fire when onDelete or onClear prop callback is supplied', async () => {
    const onDelete = vi.fn()
    const onClear = vi.fn()
    const wrapper = mount(HistoryList, {
      props: {
        title: '历史',
        emptyText: '空',
        items: [{ id: 'item-1', label: 'GET /ping', tone: 'success', status: '200', meta: '刚刚' }],
        onDelete,
        onClear,
      },
    })

    await wrapper.find('.history-delete').trigger('click')
    await wrapper.find('button[title="清空全部历史"]').trigger('click')
    expect(onDelete).toHaveBeenCalledTimes(1)
    expect(onDelete).toHaveBeenCalledWith('item-1')
    expect(onClear).toHaveBeenCalledTimes(1)
    expect(wrapper.emitted('delete')).toBeUndefined()
    expect(wrapper.emitted('clear')).toBeUndefined()
    wrapper.unmount()
  })

  it('AppModal ref-counts body scroll lock across overlapping modal instances', async () => {
    const modalA = mount(AppModal, {
      props: { open: true, title: 'Modal A' },
      global: { stubs: { Teleport: true } },
    })
    const modalB = mount(AppModal, {
      props: { open: true, title: 'Modal B' },
      global: { stubs: { Teleport: true } },
    })

    expect(document.body.style.overflow).toBe('hidden')

    await modalA.setProps({ open: false })
    await nextTick()
    expect(document.body.style.overflow).toBe('hidden')

    modalA.unmount()
    expect(document.body.style.overflow).toBe('hidden')

    modalB.unmount()
    expect(document.body.style.overflow).toBe('')
  })

  it('savePalette applies sanitized hex values only and transitionTheme ignores stale fallback timers', () => {
    document.documentElement.dataset.theme = 'dark'
    savePalette('dark', {
      ...DEFAULT_PALETTES.dark,
      accent: 'red; background:url(javascript:alert(1))',
    })
    expect(document.documentElement.style.getPropertyValue('--palette-accent')).toBe(
      DEFAULT_PALETTES.dark.accent,
    )

    vi.useFakeTimers()
    transitionTheme('light')
    vi.advanceTimersByTime(300)
    transitionTheme('dark')
    expect(document.documentElement.dataset.themeTransitioning).toBe('true')

    // At +500ms (800ms after switch #1, 500ms after switch #2), stale timer #1 fired and MUST be ignored
    vi.advanceTimersByTime(500)
    expect(document.documentElement.dataset.themeTransitioning).toBe('true')

    // At +300ms (800ms after switch #2), latest timer #2 clears the attribute
    vi.advanceTimersByTime(300)
    expect(document.documentElement.dataset.themeTransitioning).toBeUndefined()
  })

  it('AiMarkdown pre-tokenizes inline strong/code blocks and escapes raw HTML', () => {
    const wrapper = mount(AiMarkdown, {
      props: {
        text: '## 结论\n\n- 检查 **状态码** 与 `POST /orders` <script>alert(1)</script>\n\n普通段落 **加粗**。',
      },
    })
    expect(wrapper.find('h3').text()).toBe('结论')
    expect(wrapper.findAll('strong').map(el => el.text())).toEqual(['状态码', '加粗'])
    expect(wrapper.find('code').text()).toBe('POST /orders')
    expect(wrapper.find('script').exists()).toBe(false)
    expect(wrapper.html()).toContain('&lt;script&gt;alert(1)&lt;/script&gt;')
    wrapper.unmount()
  })

  it('HistoryView preserves quotes in response headers and lists workbench saved projects under 项目列表', async () => {
    const pinia = createPinia()
    setActivePinia(pinia)

    vi.stubGlobal(
      'fetch',
      vi.fn(async (url: string) => {
        if (url.startsWith('/api/console/history')) {
          return new Response(
            JSON.stringify({
              items: [
                {
                  id: 'h-quoted',
                  method: 'GET',
                  url: 'http://127.0.0.1:8080/items',
                  title: null,
                  source: 'manual',
                  badge: null,
                  request_headers: {},
                  body_mode: 'none',
                  body_preview: null,
                  ok: true,
                  status_code: 200,
                  elapsed_ms: 12,
                  error_kind: null,
                  error_message: null,
                  response_headers: { ETag: ['"v1-abc"'], 'X-List': ['a', 'b'] },
                  response_preview: '{}',
                  response_bytes: 2,
                  created_at: '2026-12-01T10:00:00Z',
                },
              ],
            }),
            { headers: { 'Content-Type': 'application/json' } },
          )
        }
        if (url.startsWith('/api/streams')) {
          return new Response(JSON.stringify({ items: [] }), {
            headers: { 'Content-Type': 'application/json' },
          })
        }
        if (url.startsWith('/api/projects/overview')) {
          return new Response(
            JSON.stringify({
              items: [
                {
                  id: 'proj-saved-1',
                  name: '电商联调项目',
                  description: '来自工作台的保存项目',
                  created_at: '2026-12-04T10:00:00Z',
                  endpoint_count: 4,
                  pending_endpoints_count: 0,
                  latest_catalog_version: 2,
                  latest_catalog_title: '电商 API',
                  latest_source_type: 'openapi',
                  latest_imported_at: '2026-12-04T10:00:00Z',
                  environments_count: 1,
                  target_urls_count: 3,
                  unbound_targets_count: 0,
                  cases_count: 4,
                  approved_cases_count: 4,
                  needs_review_cases_count: 0,
                  scenarios_count: 0,
                  acceptance_runs_count: 1,
                  last_acceptance_run_id: 'run-p1',
                  last_acceptance_verdict: 'passed',
                  last_acceptance_status: 'completed',
                  last_acceptance_at: '2026-12-04T10:05:00Z',
                },
              ],
              page: { limit: 100, offset: 0, total: 1 },
            }),
            { headers: { 'Content-Type': 'application/json' } },
          )
        }
        if (url === '/api/projects/proj-saved-1/targets') {
          return new Response(
            JSON.stringify([
              {
                id: 't1',
                project_id: 'proj-saved-1',
                service_key: 'order-service',
                service_name: '订单服务',
                label: '订单节点 A',
                base_url: 'http://127.0.0.1:9101',
                bound: true,
                selected: true,
                auth_ref: null,
                sort_order: 0,
                endpoint_count: 2,
                created_at: '2026-12-04T10:00:00Z',
                updated_at: '2026-12-04T10:00:00Z',
              },
            ]),
            { headers: { 'Content-Type': 'application/json' } },
          )
        }
        if (url === '/api/projects/proj-saved-1/acceptance-runs') {
          return new Response(JSON.stringify([]), {
            headers: { 'Content-Type': 'application/json' },
          })
        }
        if (url.startsWith('/api/model-testing/runs')) {
          return new Response(JSON.stringify({ items: [] }), {
            headers: { 'Content-Type': 'application/json' },
          })
        }
        return new Response(JSON.stringify({}), { headers: { 'Content-Type': 'application/json' } })
      }),
    )

    const wrapper = mount(HistoryView, { global: { plugins: [pinia] } })
    await flushPromises()

    // Select the first HTTP history row and verify inner quotes & array joining
    await wrapper.find('.row').trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('"v1-abc"')
    expect(wrapper.text()).toContain('a, b')

    // 智能群测 tab is removed; switch to 项目列表 tab and inspect workbench saved project
    expect(wrapper.findAll('.tab').some(btn => btn.text().includes('智能群测'))).toBe(false)
    const projTab = wrapper.findAll('.tab').find(btn => btn.text().includes('项目列表'))
    expect(projTab).toBeTruthy()
    await projTab!.trigger('click')
    await flushPromises()
    await wrapper.find('.row').trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('电商联调项目')
    expect(wrapper.text()).toContain('http://127.0.0.1:9101')
    expect(wrapper.text()).toContain('在工作台打开')

    wrapper.unmount()
  })

  it('keeps palette.ts decoupled from palettePresets.ts and CopyButton evaluates lazy getters only on click', async () => {
    const dir = path.dirname(fileURLToPath(import.meta.url))
    const paletteSrc = fs.readFileSync(path.join(dir, '../src/lib/palette.ts'), 'utf8')
    expect(paletteSrc).not.toContain('palettePresets')

    const writeText = vi.fn().mockResolvedValue(undefined)
    Object.defineProperty(navigator, 'clipboard', {
      configurable: true,
      value: { writeText },
    })

    const getter = vi.fn(() => 'lazy-exported-timeline')
    const wrapper = mount(CopyButton, {
      props: { text: getter, label: '导出' },
    })
    expect(getter).not.toHaveBeenCalled()

    await wrapper.find('button').trigger('click')
    await flushPromises()
    expect(getter).toHaveBeenCalledTimes(1)
    expect(writeText).toHaveBeenCalledWith('lazy-exported-timeline')
    wrapper.unmount()
  })

  it('deduplicates concurrent engine refresh() calls into a single API request', async () => {
    let releaseFetch!: () => void
    const gate = new Promise<void>(resolve => { releaseFetch = resolve })
    const fetchMock = vi.fn(async () => {
      await gate
      return new Response(
        JSON.stringify({
          items: [{ id: 'native', available: true, version: '1.0' }],
          default: 'native',
        }),
        { status: 200, headers: { 'Content-Type': 'application/json' } },
      )
    })
    vi.stubGlobal('fetch', fetchMock)

    const { refresh } = useEngineSelection()
    const p1 = refresh()
    const p2 = refresh()
    const p3 = refresh()
    expect(fetchMock).toHaveBeenCalledTimes(1)
    releaseFetch()
    await Promise.all([p1, p2, p3])
    expect(fetchMock).toHaveBeenCalledTimes(1)
  })

  it('redacts prefixed query credentials and redirect URLs in assistantContext', () => {
    const redacted = redactSnapshotUrl(
      'https://api.example.com/v1?auth_token=tok_secret&x-goog-api-key=g_secret&client_secret=cs_secret&page=2',
    )
    expect(redacted).not.toContain('tok_secret')
    expect(redacted).not.toContain('g_secret')
    expect(redacted).not.toContain('cs_secret')
    expect(redacted).toContain('page=2')

    const ctx = buildConsoleTestContext({
      method: 'GET',
      url: 'https://api.example.com/start',
      headers: {},
      bodyMode: 'none',
      body: '',
      result: {
        ok: true,
        history_id: 'h-redir',
        elapsed_ms: 12,
        error_kind: null,
        error_message: null,
        response: {
          status: 200,
          reason: 'OK',
          elapsed_ms: 12,
          body_bytes: 2,
          body_truncated: false,
          headers: {},
          body: '{}',
          redirects: ['https://sso.example.com/cb?session_token=secret-hop-99&ok=1'],
        },
      },
      liveEvents: null,
      localFailure: null,
      responseCleared: false,
    })
    const redirects = (ctx.response as { redirects?: string[] } | null)?.redirects ?? []
    expect(redirects[0]).not.toContain('secret-hop-99')
    expect(redirects[0]).toContain('ok=1')
  })

  it('HistoryView prevents double-delete and preserves active model-testing chat threads on clear', async () => {
    const pinia = createPinia()
    setActivePinia(pinia)
    vi.spyOn(window, 'confirm').mockReturnValue(true)

    const runningChatKey = chatTranscriptKey('model_testing', 'mt-running')
    const doneChatKey = chatTranscriptKey('model_testing', 'mt-done')
    window.localStorage.setItem(runningChatKey, JSON.stringify([{ role: 'user', content: 'keep me' }]))
    window.localStorage.setItem(doneChatKey, JSON.stringify([{ role: 'user', content: 'drop me' }]))

    let releaseDelete!: () => void
    const deleteGate = new Promise<void>(resolve => { releaseDelete = resolve })
    let deleteCount = 0

    vi.stubGlobal(
      'fetch',
      vi.fn(async (url: string, init?: RequestInit) => {
        if (url.startsWith('/api/console/history') && init?.method === 'DELETE') {
          deleteCount++
          await deleteGate
          return new Response(null, { status: 204 })
        }
        if (url.startsWith('/api/console/history')) {
          return new Response(
            JSON.stringify({
              items: [
                {
                  id: 'h-double',
                  method: 'GET',
                  url: 'http://127.0.0.1:8080/ping',
                  ok: true,
                  status_code: 200,
                  elapsed_ms: 5,
                  request_headers: {},
                  body_mode: 'none',
                  body_preview: null,
                  response_headers: {},
                  response_preview: 'ok',
                  response_bytes: 2,
                  error_kind: null,
                  error_message: null,
                  created_at: '2026-12-01T10:00:00Z',
                },
              ],
            }),
            { headers: { 'Content-Type': 'application/json' } },
          )
        }
        if (url.startsWith('/api/streams') || url === '/api/tasks') {
          return new Response(JSON.stringify({ items: [] }), { headers: { 'Content-Type': 'application/json' } })
        }
        if (url === '/api/model-testing/runs' && init?.method === 'DELETE') {
          return new Response(null, { status: 204 })
        }
        if (url.startsWith('/api/model-testing/runs')) {
          return new Response(
            JSON.stringify({
              items: [
                {
                  id: 'mt-running',
                  title: '进行中',
                  source: 'manual',
                  badge: null,
                  status: 'running',
                  base_url: 'https://api.example.com/v1',
                  protocol: 'openai',
                  resolved_protocol: 'openai',
                  target_models: ['gpt-4o'],
                  total_rounds: 1,
                  completed_rounds: 0,
                  cooldown_ms: 0,
                  sub_case_count: 0,
                  summary: null,
                  summary_text: null,
                  created_at: '2026-12-01T10:00:00Z',
                },
                {
                  id: 'mt-done',
                  title: '已完成',
                  source: 'manual',
                  badge: null,
                  status: 'completed',
                  base_url: 'https://api.example.com/v1',
                  protocol: 'openai',
                  resolved_protocol: 'openai',
                  target_models: ['gpt-4o'],
                  total_rounds: 1,
                  completed_rounds: 1,
                  cooldown_ms: 0,
                  sub_case_count: 1,
                  summary: null,
                  summary_text: null,
                  created_at: '2026-12-01T09:00:00Z',
                },
              ],
            }),
            { headers: { 'Content-Type': 'application/json' } },
          )
        }
        return new Response(JSON.stringify({}), { headers: { 'Content-Type': 'application/json' } })
      }),
    )

    const wrapper = mount(HistoryView, { global: { plugins: [pinia] } })
    await flushPromises()

    // Select HTTP row and click delete twice rapidly -> only 1 DELETE fires
    await wrapper.find('.row').trigger('click')
    await nextTick()
    const delBtn = wrapper.find('button[aria-label="删除这条记录"]')
    await delBtn.trigger('click')
    await delBtn.trigger('click')
    expect(deleteCount).toBe(1)
    releaseDelete()
    await flushPromises()

    // Switch to 大模型测试 tab and clear -> running chat preserved, completed chat removed
    const mtTab = wrapper.findAll('.tab').find(btn => btn.text().includes('大模型测试'))
    expect(mtTab).toBeTruthy()
    await mtTab!.trigger('click')
    await nextTick()
    const clearBtn = wrapper.findAll('button').find(btn => btn.text().includes('清空'))
    expect(clearBtn).toBeTruthy()
    await clearBtn!.trigger('click')
    await flushPromises()

    expect(window.localStorage.getItem(runningChatKey)).not.toBeNull()
    expect(window.localStorage.getItem(doneChatKey)).toBeNull()

    wrapper.unmount()
  })
})
