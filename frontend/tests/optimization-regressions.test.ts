/** Targeted regressions for frontend lifecycle, streaming, palette/theme, and rendering optimizations. */
import { nextTick } from 'vue'
import { createPinia, setActivePinia } from 'pinia'
import { flushPromises, mount } from '@vue/test-utils'
import { describe, expect, it, vi } from 'vitest'
import { ApiError, readConsoleFrames } from '@/api/client'
import * as endpoints from '@/api/endpoints'
import { transitionTheme } from '@/lib/appearance'
import { DEFAULT_PALETTES, savePalette } from '@/lib/palette'
import AiMarkdown from '@/components/AiMarkdown.vue'
import AppModal from '@/components/AppModal.vue'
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

  it('HistoryView preserves quotes in response headers and multiplies multi-round task totals', async () => {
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
        if (url === '/api/tasks') {
          return new Response(
            JSON.stringify({
              items: [
                {
                  id: 't-multi',
                  title: '多轮群测',
                  origin: 'http://127.0.0.1:8080',
                  source: 'ai',
                  badge: 'AI 测试',
                  total_rounds: 3,
                  status: 'completed',
                  stage: 'finished',
                  created_at: '2026-12-01T10:00:00Z',
                  error_kind: null,
                },
              ],
            }),
            { headers: { 'Content-Type': 'application/json' } },
          )
        }
        if (url === '/api/tasks/t-multi') {
          return new Response(
            JSON.stringify({
              id: 't-multi',
              title: '多轮群测',
              origin: 'http://127.0.0.1:8080',
              source: 'ai',
              badge: 'AI 测试',
              total_rounds: 3,
              status: 'completed',
              stage: 'finished',
              created_at: '2026-12-01T10:00:00Z',
              error_kind: null,
              snapshot: {
                cases: [
                  { name: 'c1', protocol: 'http', method: 'GET', path: '/a', source: 'document', assertions: [] },
                  { name: 'c2', protocol: 'http', method: 'GET', path: '/b', source: 'document', assertions: [] },
                ],
                warnings: [],
                engine: 'native',
              },
              results: [{ index: 0, name: 'c1', protocol: 'http', source: 'document', status: 'passed', assertions: [] }],
              summary: 'done',
            }),
            { headers: { 'Content-Type': 'application/json' } },
          )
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

    // Switch to 智能群测 tab, select task row, and verify 2 cases * 3 rounds = 6 total
    const taskTab = wrapper.findAll('.tab').find(btn => btn.text().includes('智能群测'))
    expect(taskTab).toBeTruthy()
    await taskTab!.trigger('click')
    await flushPromises()
    await wrapper.find('.row').trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('1 / 6 条已记录')

    wrapper.unmount()
  })
})
