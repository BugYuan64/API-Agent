/** Targeted regressions for frontend lifecycle, streaming, palette/theme, and rendering optimizations. */
const test = require('node:test')
const assert = require('node:assert/strict')
const fs = require('node:fs')
const path = require('node:path')
const ts = require('typescript')
const vue = require('vue')
const { compile } = require('@vue/compiler-dom')
const { renderToString } = require('@vue/server-renderer')

function loadTsModule(relPath, deps = {}) {
  const source = fs.readFileSync(path.join(__dirname, '..', relPath), 'utf8')
  const { outputText } = ts.transpileModule(source, {
    compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.CommonJS },
  })
  const exports = {}
  const keys = Object.keys(deps)
  new Function('exports', ...keys, outputText)(exports, ...Object.values(deps))
  return exports
}

function memoryStorage(initial = {}) {
  const values = new Map(Object.entries(initial))
  return {
    getItem: key => (values.has(key) ? values.get(key) : null),
    setItem: (key, value) => values.set(key, String(value)),
    removeItem: key => values.delete(key),
  }
}

test('readNdjsonStream flushes trailing EOF frame without newline and rejects corrupt JSON as incomplete_stream', async () => {
  const mockWindow = { setTimeout: () => 1, clearTimeout: () => {} }
  const client = loadTsModule('src/api/client.ts', {
    window: mockWindow,
    fetch: () => { throw new Error('unexpected fetch') },
  })

  // Trailing frame without trailing '\n'
  const noNewline = new Response('{"type":"result","result":{"ok":true}}', {
    headers: { 'Content-Type': 'application/x-ndjson' },
  })
  const result = await client.readConsoleFrames(noNewline, () => {})
  assert.deepEqual(result, { ok: true })

  // Malformed JSON becomes ApiError(incomplete_stream) rather than SyntaxError
  const malformed = new Response('{"type":"result"\n', {
    headers: { 'Content-Type': 'application/x-ndjson' },
  })
  await assert.rejects(
    client.readConsoleFrames(malformed, () => {}),
    error => error instanceof client.ApiError && error.code === 'incomplete_stream',
  )
})

test('endpoints.ts URL-encodes interpolated path parameters including agent report via request()', async () => {
  const urls = []
  const mockWindow = { setTimeout: () => 1, clearTimeout: () => {} }
  const mockFetch = async url => {
    urls.push(url)
    if (url.endsWith('/report')) return new Response('# Report\nOK', { status: 200 })
    return new Response(JSON.stringify({ ok: true }), {
      status: 200,
      headers: { 'Content-Type': 'application/json' },
    })
  }
  const client = loadTsModule('src/api/client.ts', { window: mockWindow, fetch: mockFetch })
  const endpoints = loadTsModule('src/api/endpoints.ts', {
    require: id => {
      if (id === './client') return client
      throw new Error(`Unexpected require: ${id}`)
    },
  })

  await endpoints.listEnvironments('proj/a?b#c')
  await endpoints.deleteConsoleHistory('rec/1?x=1')
  await endpoints.readStream('ws/1#frag', 0, 500)
  await endpoints.deleteExecution('exec/1?k=v')
  await endpoints.getAgentRun('run/1#top')
  const report = await endpoints.getAgentReport('run/1#top')

  assert.equal(report, '# Report\nOK')
  assert.ok(urls.includes('/api/projects/proj%2Fa%3Fb%23c/environments?limit=50&offset=0'))
  assert.ok(urls.includes('/api/console/history/rec%2F1%3Fx%3D1'))
  assert.ok(urls.includes('/api/streams/ws%2F1%23frag?after=0&wait_ms=500'))
  assert.ok(urls.includes('/api/executions/exec%2F1%3Fk%3Dv'))
  assert.ok(urls.includes('/api/agent/runs/run%2F1%23top'))
  assert.ok(urls.includes('/api/agent/runs/run%2F1%23top/report'))
})

test('HistoryList avoids Vue 3 double-fire when onDelete or onClear prop callback is supplied', () => {
  const sfc = fs.readFileSync(path.join(__dirname, '../src/components/HistoryList.vue'), 'utf8')
  const script = sfc
    .split('<script setup lang="ts">')[1]
    .split('</script>')[0]
    .replace(/^\s*import[\s\S]*?from\s+['"][^'"]+['"]\r?\n/gm, '')
  const js = ts.transpileModule(script, {
    compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.CommonJS },
  }).outputText

  const propCalls = []
  const emitCalls = []
  const props = vue.reactive({
    title: '历史',
    items: [],
    onDelete: id => propCalls.push(['delete', id]),
    onClear: () => propCalls.push(['clear']),
  })
  const scope = vue.effectScope()
  const state = scope.run(() =>
    new Function(
      'exports',
      'computed',
      'ref',
      'withDefaults',
      'defineProps',
      'defineEmits',
      'defineExpose',
      `${js}; return { requestDelete, requestClear }`,
    )(
      {},
      vue.computed,
      vue.ref,
      () => props,
      () => props,
      () => (event, ...args) => emitCalls.push([event, ...args]),
      () => {},
    ),
  )

  state.requestDelete('item-1')
  state.requestClear()
  assert.deepEqual(propCalls, [['delete', 'item-1'], ['clear']])
  assert.deepEqual(emitCalls, [])

  // Without prop callback, falls back to emitting events
  props.onDelete = undefined
  props.onClear = undefined
  state.requestDelete('item-2')
  state.requestClear()
  assert.deepEqual(emitCalls, [['delete', 'item-2'], ['clear']])
  scope.stop()
})

test('AppModal ref-counts body scroll lock across overlapping modal instances', async () => {
  const sfc = fs.readFileSync(path.join(__dirname, '../src/components/AppModal.vue'), 'utf8')
  const moduleScript = sfc.split('<script lang="ts">')[1].split('</script>')[0]
  const setupScript = sfc
    .split('<script setup lang="ts">')[1]
    .split('</script>')[0]
    .replace(/^\s*import[\s\S]*?from\s+['"][^'"]+['"]\r?\n/gm, '')
  const moduleJs = ts.transpileModule(moduleScript, {
    compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.CommonJS },
  }).outputText
  const setupJs = ts.transpileModule(setupScript, {
    compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.CommonJS },
  }).outputText

  const doc = { body: { style: { overflow: '' } } }
  const win = { addEventListener: () => {}, removeEventListener: () => {} }
  // Compile module factory so two instances share the same module-level openModalLockCount
  const factory = new Function(
    'vue', 'document', 'window',
    `${moduleJs}
     return function createInstance(instanceProps) {
       const unmounts = []
       const scope = vue.effectScope()
       scope.run(() => {
         const { watch } = vue
         const onBeforeUnmount = fn => unmounts.push(fn)
         const withDefaults = () => instanceProps
         const defineProps = () => instanceProps
         const defineEmits = () => () => {}
         ${setupJs}
       })
       return { unmount: () => { unmounts.forEach(fn => fn()); scope.stop() } }
     }`,
  )(vue, doc, win)

  const propsA = vue.reactive({ open: true, title: 'Modal A' })
  const propsB = vue.reactive({ open: true, title: 'Modal B' })
  const modalA = factory(propsA)
  const modalB = factory(propsB)
  assert.equal(doc.body.style.overflow, 'hidden')

  // Closing Modal A while Modal B is still open MUST preserve overflow: hidden
  propsA.open = false
  await vue.nextTick()
  assert.equal(doc.body.style.overflow, 'hidden')

  // Unmounting Modal A does not double-decrement
  modalA.unmount()
  assert.equal(doc.body.style.overflow, 'hidden')

  // Closing Modal B finally releases scroll lock
  modalB.unmount()
  assert.equal(doc.body.style.overflow, '')
})

test('savePalette applies sanitized hex values only and transitionTheme ignores stale fallback timers', () => {
  const applied = new Map()
  const dataset = { theme: 'dark' }
  const doc = {
    documentElement: {
      dataset,
      style: {
        setProperty: (k, v) => applied.set(k, v),
        removeProperty: k => applied.delete(k),
      },
    },
  }
  const storage = memoryStorage()
  const paletteMod = loadTsModule('src/lib/palette.ts', {
    window: { localStorage: storage },
    document: doc,
  })

  paletteMod.savePalette('dark', {
    ...paletteMod.DEFAULT_PALETTES.dark,
    accent: 'red; background:url(javascript:alert(1))',
  })
  assert.equal(applied.get('--palette-accent'), paletteMod.DEFAULT_PALETTES.dark.accent)

  // Rapid theme switches without startViewTransition must not let timer #1 clear flag set by switch #2
  const scheduled = []
  const prevSetTimeout = globalThis.setTimeout
  globalThis.setTimeout = fn => { scheduled.push(fn); return scheduled.length }
  try {
    const appearanceMod = loadTsModule('src/lib/appearance.ts', {
      window: { localStorage: storage },
      document: doc,
      require: id => {
        if (id === './palette') return paletteMod
        throw new Error(`Unexpected require: ${id}`)
      },
    })
    appearanceMod.transitionTheme('light')
    appearanceMod.transitionTheme('dark')
    assert.equal(scheduled.length, 2)
    assert.equal(dataset.themeTransitioning, 'true')
    // Fire stale timer #1 — must be ignored
    scheduled[0]()
    assert.equal(dataset.themeTransitioning, 'true')
    // Fire latest timer #2 — clears transitioning attribute
    scheduled[1]()
    assert.equal(dataset.themeTransitioning, undefined)
  } finally {
    globalThis.setTimeout = prevSetTimeout
  }
})

test('AiMarkdown pre-tokenizes inline strong/code blocks and escapes raw HTML', async () => {
  const sfc = fs.readFileSync(path.join(__dirname, '../src/components/AiMarkdown.vue'), 'utf8')
  const script = sfc
    .split('<script setup lang="ts">')[1]
    .split('</script>')[0]
    .replace(/^\s*import[\s\S]*?from\s+['"][^'"]+['"]\r?\n/gm, '')
  const js = ts.transpileModule(script, {
    compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.CommonJS },
  }).outputText
  const template = sfc.split('<template>')[1].split('<style')[0].replace(/<\/template>\s*$/, '')
  const render = new Function('Vue', compile(template, { mode: 'function' }).code)(vue)

  const props = vue.reactive({
    text: '## 结论\n\n- 检查 **状态码** 与 `POST /orders` <script>alert(1)</script>\n\n普通段落 **加粗**。',
  })
  const scope = vue.effectScope()
  const state = scope.run(() =>
    new Function('computed', 'defineProps', `${js}; return { blocks }`)(vue.computed, () => props),
  )
  const ctx = vue.proxyRefs({ ...props, ...state })
  const html = await renderToString(vue.createSSRApp({ render: () => render(ctx, []) }))
  assert.match(html, /<h3>结论<\/h3>/)
  assert.match(html, /<strong>状态码<\/strong>/)
  assert.match(html, /<code>POST \/orders<\/code>/)
  assert.match(html, /&lt;script&gt;alert\(1\)&lt;\/script&gt;/)
  assert.match(html, /<strong>加粗<\/strong>/)
  scope.stop()
})

test('HistoryView preserves quotes in response headers and multiplies multi-round task totals', () => {
  const source = fs.readFileSync(path.join(__dirname, '../src/views/HistoryView.vue'), 'utf8')
  assert.doesNotMatch(source, /JSON\.stringify\(value\)\.replace/)
  assert.match(source, /Array\.isArray\(value\)\s*\?\s*value\.join\(', '\)\s*:\s*String\(value \?\? ''\)/)
  assert.match(source, /task\.snapshot\.cases\.length \* Math\.max\(1, task\.total_rounds \?\? 1\)/)
})
