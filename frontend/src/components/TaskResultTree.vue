<script setup lang="ts">
import { computed, nextTick, reactive, ref, watch } from 'vue'
import { ChevronRight } from 'lucide-vue-next'
import ResponseDetails from './ResponseDetails.vue'
import type { TaskRecord } from '@/api/tasks'
import type { ConsoleSseEvent } from '@/api/types'
import { describeAssertionKind } from '@/lib/format'
import { assertionVerdict, caseVerdict } from '@/lib/results'
import {
  activeTaskWait,
  buildTaskCaseId,
  buildTaskResultTree,
  caseBodyText,
  findTaskCaseForResult,
  resultRound,
  savedRequestData,
  sseDataText,
  taskCaseLabel,
  taskCaseMessage,
  taskCaseProtocol,
  taskResponsePayload,
} from '@/lib/taskResults'

const props = defineProps<{
  task: TaskRecord
  streamWait?: ReturnType<typeof activeTaskWait> | { index: number; label: string; round?: number; caseId?: string } | null
  liveEvents?: ConsoleSseEvent[]
  liveEventsSeen?: number
  focusedCaseId?: string | null
}>()

const rootRef = ref<HTMLUListElement | null>(null)
const openGroups = reactive(new Set<string>())
const openFormats = reactive(new Set<string>())
const openCases = reactive(new Set<string>())
const activeFocusedCaseId = ref<string | null>(props.focusedCaseId ?? null)

const totalRounds = computed(() => {
  const fromResults = props.task.results.reduce(
    (max, item) => Math.max(max, resultRound(item, props.task.snapshot.cases.length)),
    1,
  )
  return Math.max(1, props.task.total_rounds ?? 1, fromResults)
})
const isMultiRound = computed(() => totalRounds.value > 1)

const streamWaitCaseId = computed(() => {
  if (!props.streamWait) return undefined
  if ('caseId' in props.streamWait && props.streamWait.caseId) return props.streamWait.caseId
  const round = ('round' in props.streamWait && props.streamWait.round)
    ? props.streamWait.round
    : Math.max(1, props.task.current_round || 1)
  return buildTaskCaseId(round, props.streamWait.index)
})

const liveSseCaseId = computed(() => props.task.active_stream === 'sse' ? streamWaitCaseId.value : undefined)
const currentExecutingCaseId = computed(() => {
  if (props.task.status !== 'running' || props.task.stage !== 'executing' || props.task.current_index == null) return undefined
  return buildTaskCaseId(Math.max(1, props.task.current_round || 1), props.task.current_index)
})
const livePreview = computed(() => ({ events: props.liveEvents ?? [], total_events: props.liveEventsSeen }))

const tree = computed(() => buildTaskResultTree(props.task.snapshot, props.task.results, {
  totalRounds: props.task.total_rounds,
}).map(group => ({
  ...group,
  streamWait: streamWaitCaseId.value && group.cases.some(item => item.caseId === streamWaitCaseId.value)
    ? props.streamWait : null,
  cases: group.cases.map(item => {
    const payload = taskResponsePayload(item.result)
    const liveSse = item.caseId === liveSseCaseId.value
    const isStreamWaiting = streamWaitCaseId.value === item.caseId
    const isExecuting = currentExecutingCaseId.value === item.caseId
    return {
      ...item,
      payload,
      liveSse,
      protocolLabel: taskCaseProtocol(item.input, item.result).toUpperCase(),
      sourceLabel: taskCaseLabel(item.input, group.example),
      bodyText: caseBodyText(item.input),
      messageText: item.result ? taskCaseMessage(item.result) : '',
      verdict: item.result ? caseVerdict(item.result.status, item.result.reason)
        : isStreamWaiting && props.streamWait ? { label: props.streamWait.label, tone: 'info', symbol: '◷' }
        : isExecuting
          ? { label: '执行中', tone: 'info', symbol: '◷' }
          : { label: ['queued', 'running'].includes(props.task.status) ? '待执行' : '尚无结果', tone: 'neutral', symbol: '—' },
    }
  }),
})))

function resolveCaseSse(item: { liveSse: boolean; payload: ReturnType<typeof taskResponsePayload> }) {
  return item.liveSse ? livePreview.value : item.payload.sse
}

function formattedExample(example: NonNullable<(typeof tree.value)[number]['example']>): string {
  return JSON.stringify(savedRequestData(example), null, 2)
}

/** Open the receiving case once when its SSE stream starts and leave its result visible. */
watch(liveSseCaseId, caseId => {
  if (!caseId) return
  const group = tree.value.find(item => item.cases.some(testCase => testCase.caseId === caseId))
  if (group) openGroups.add(group.key)
  openCases.add(caseId)
}, { immediate: true })

function resolveTreeCaseId(caseId: string | null | undefined): string | null {
  if (!caseId) return null
  const trimmed = caseId.trim()
  if (!trimmed) return null
  for (const group of tree.value) {
    const exact = group.cases.find(item => item.caseId === trimmed)
    if (exact) return exact.caseId
  }
  const resolved = findTaskCaseForResult(props.task, trimmed)
  if (resolved) {
    for (const group of tree.value) {
      const matched = group.cases.find(
        item => item.caseId === resolved.caseId || (item.round === resolved.round && item.caseIndex === resolved.caseIndex),
      )
      if (matched) return matched.caseId
    }
    return resolved.caseId
  }
  return trimmed
}

/** Expand the matching operation group and case card, highlight it, and scroll it into view. */
function focusCase(caseId: string): boolean {
  const targetId = resolveTreeCaseId(caseId)
  activeFocusedCaseId.value = targetId
  if (!targetId) return false
  const group = tree.value.find(entry => entry.cases.some(item => item.caseId === targetId))
  if (!group) return false
  openGroups.add(group.key)
  openCases.add(targetId)
  void nextTick(() => {
    const root = rootRef.value
    if (!root || typeof root.querySelectorAll !== 'function') return
    const candidates = root.querySelectorAll<HTMLElement>('[data-case-id]')
    for (const element of candidates) {
      if (element.dataset?.caseId === targetId || element.getAttribute('data-case-id') === targetId) {
        element.scrollIntoView?.({ block: 'center', behavior: 'smooth' })
        break
      }
    }
  })
  return true
}

watch(
  () => [props.focusedCaseId, tree.value.length] as const,
  ([caseId]) => {
    if (caseId) focusCase(caseId)
    else activeFocusedCaseId.value = null
  },
  { immediate: true },
)

function trackOpen<Key>(items: Set<Key>, key: Key, event: Event) {
  if ((event.currentTarget as HTMLDetailsElement).open) items.add(key)
  else items.delete(key)
}

defineExpose({ focusCase, openGroups, openCases })
</script>

<template>
  <p v-if="!tree.length" class="muted">任务没有可展示的接口或用例。</p>
  <ul v-else ref="rootRef" class="operation-tree" aria-label="接口测试结果">
    <li v-for="group in tree" :key="group.key">
      <details class="operation" :open="openGroups.has(group.key)" @toggle="trackOpen(openGroups, group.key, $event)">
        <summary class="operation-head">
          <ChevronRight class="chevron" :size="15" aria-hidden="true" />
          <span class="node-copy">
            <span class="route"><span class="tag tag-accent">{{ group.method }}</span><code>{{ group.path }}</code></span>
            <span v-if="group.example && group.example.name !== group.path && group.example.name !== group.example.path" class="muted">{{ group.example.name }}</span>
          </span>
          <span class="operation-meta">
            <span v-if="group.streamWait" class="tag tag-info verdict">{{ group.streamWait.label }} <strong>1</strong></span>
            <span v-for="outcome in group.outcomes" :key="outcome.status" class="tag verdict" :class="`tag-${outcome.tone}`">
              <span aria-hidden="true">{{ outcome.symbol }}</span>{{ outcome.label }} <strong>{{ outcome.count }}</strong>
            </span>
            <span class="tag" :class="group.protocol === 'http' ? 'tag-info' : 'tag-accent'">{{ group.protocol.toUpperCase() }}</span>
            <span class="muted total">{{ group.cases.length }} 条用例</span>
          </span>
        </summary>
        <div class="operation-body">
          <details class="api-format" :open="openFormats.has(group.key)" @toggle="trackOpen(openFormats, group.key, $event)">
            <summary class="api-format-head">
              <ChevronRight class="chevron" :size="13" aria-hidden="true" />
              API 格式
            </summary>
            <div v-if="openFormats.has(group.key)" class="api-format-body">
              <p class="signature"><code>{{ group.protocol.toUpperCase() }} · {{ group.method }} {{ group.path }}</code></p>
              <template v-if="group.example">
                <p class="muted">接口请求示例与预期断言</p>
                <pre>{{ formattedExample(group.example) }}</pre>
              </template>
            </div>
          </details>
          <ul class="branches" aria-label="测试用例">
            <li v-for="(item, position) in group.cases" :key="item.caseId">
              <details
                class="case outcome-card"
                :class="[`outcome-${item.verdict.tone}`, { 'case-focused': activeFocusedCaseId === item.caseId }]"
                :data-case-id="item.caseId"
                :data-round="item.round"
                :data-focused="activeFocusedCaseId === item.caseId ? 'true' : undefined"
                :open="openCases.has(item.caseId)"
                @toggle="trackOpen(openCases, item.caseId, $event)"
              >
                <summary class="case-head">
                  <ChevronRight class="chevron" :size="15" aria-hidden="true" />
                  <span class="node-copy">
                    <span class="case-name">
                      <span v-if="isMultiRound || item.round > 1" class="tag tag-info round-badge">第 {{ item.round }} 轮</span>
                      <span class="muted">#{{ position + 1 }}</span> {{ item.input.name }} <span class="case-source muted">{{ item.sourceLabel }}</span>
                    </span>
                  </span>
                  <span class="tag verdict" :class="`tag-${item.verdict.tone}`"><span aria-hidden="true">{{ item.verdict.symbol }}</span>{{ item.verdict.label }}</span>
                </summary>
                <div v-if="openCases.has(item.caseId)" class="case-body">
                  <section class="detail">
                    <h4>测试数据</h4>
                    <p class="signature"><code>{{ item.protocolLabel }} · {{ item.input.method }} {{ item.input.path }}</code></p>
                    <pre v-if="item.bodyText">{{ item.bodyText }}</pre>
                    <pre v-if="item.input.messages?.length">{{ item.input.messages.join('\n') }}</pre>
                  </section>
                  <section class="detail">
                    <header class="result-head">
                      <h4>测试结果</h4>
                      <ResponseDetails :data="item.result ? { ...item.result, request: item.input } : item.liveSse ? { request: item.input, response: { sse: resolveCaseSse(item) }, pending: true } : null"
                        note="详情使用本次用例记录中的请求、断言和响应。正文或事件可能按记录上限截断。" />
                    </header>
                    <div v-if="resolveCaseSse(item)" class="case-response" aria-label="SSE 响应正文" :aria-busy="item.liveSse">
                      <pre v-if="resolveCaseSse(item)!.events.length">{{ sseDataText(resolveCaseSse(item)!.events) }}</pre>
                      <p v-else class="muted">{{ item.liveSse ? '正在等待首条 SSE 事件…' : '未收到 SSE 事件。' }}</p>
                      <p v-if="(resolveCaseSse(item)!.total_events ?? 0) > resolveCaseSse(item)!.events.length" class="muted">显示前 {{ resolveCaseSse(item)!.events.length }} 条事件。</p>
                    </div>
                    <template v-else-if="item.result">
                      <pre v-if="item.payload.body" aria-label="响应正文">{{ item.payload.body }}</pre>
                      <div v-else-if="item.payload.messages?.length" aria-label="接收的 WebSocket 消息">
                        <pre v-for="event in item.payload.messages" :key="event.sequence">{{ event.data }}</pre>
                      </div>
                    </template>
                    <template v-if="item.result">
                      <p v-if="item.messageText" class="reason">{{ item.messageText }}</p>
                      <div v-if="item.result.extracted?.length" class="extracted-vars" aria-label="已提取变量">
                        <div v-for="ext in item.result.extracted" :key="ext.name" class="assertion-row">
                          <span class="tag verdict" :class="ext.ok ? 'tag-success' : 'tag-danger'">
                            <span aria-hidden="true">{{ ext.ok ? '✓' : '✕' }}</span>{{ ext.ok ? '已提取' : '提取失败' }}
                          </span>
                          <div>
                            <strong>{{ ext.name }}</strong> <code class="muted">{{ ext.source }}</code>
                            <div class="muted">{{ ext.ok ? `值 ${JSON.stringify(ext.value) ?? '—'}` : (ext.message || '未命中') }}</div>
                          </div>
                        </div>
                      </div>
                      <p v-if="!item.payload.sse && !item.result.assertions.length" class="muted">没有记录断言结果。</p>
                      <div v-for="(assertion, index) in item.payload.sse ? [] : item.result.assertions" :key="index" class="assertion-row">
                        <span class="tag verdict" :class="`tag-${assertionVerdict(assertion.passed).tone}`">
                          <span aria-hidden="true">{{ assertionVerdict(assertion.passed).symbol }}</span>{{ assertionVerdict(assertion.passed).label }}
                        </span>
                        <div>
                          <strong>{{ describeAssertionKind(assertion.kind) }}</strong> <code v-if="assertion.pointer">{{ assertion.pointer }}</code>
                          <div class="muted">期望 <code>{{ JSON.stringify(assertion.expected) ?? '—' }}</code> · 实际 <code>{{ JSON.stringify(assertion.actual) ?? '—' }}</code></div>
                        </div>
                      </div>
                    </template>
                    <p v-else-if="!item.liveSse" class="muted">{{ item.verdict.label }}</p>
                  </section>
                </div>
              </details>
            </li>
          </ul>
        </div>
      </details>
    </li>
  </ul>
</template>

<style scoped>
.operation-tree, .branches { list-style: none; margin: 0; padding: 0; }
.operation-tree { display: grid; gap: 8px; }
.operation { background: var(--bg-surface); border: 1px solid var(--accent-border); border-radius: var(--radius-md); }
.operation-head, .case-head { display: flex; align-items: center; gap: 6px; padding: 4px 8px; min-height: 28px; cursor: pointer; list-style: none; border-radius: inherit; }
.operation-head {
  flex-wrap: wrap;
  border-inline-start: 4px solid var(--accent);
  background: color-mix(in srgb, var(--accent) 10%, var(--accent-soft));
}
.operation-head:hover { background: color-mix(in srgb, var(--accent) 16%, var(--accent-soft)); }
.operation[open] > .operation-head { border-end-start-radius: 0; border-end-end-radius: 0; }
.operation-head .node-copy { flex-basis: 160px; }
.operation-meta { display: flex; flex-wrap: wrap; align-items: center; justify-content: flex-end; gap: 6px; min-width: 0; margin-inline-start: auto; }
.operation-head::-webkit-details-marker, .api-format-head::-webkit-details-marker, .case-head::-webkit-details-marker { display: none; }
.case-head:hover, .case[open] > summary { background: color-mix(in srgb, var(--outcome-ink) 10%, transparent); }
.chevron { flex: none; color: var(--text-secondary); }
.operation-head > .chevron { color: var(--accent); }
.api-format-head > .chevron { color: inherit; }
.case-head > .chevron { color: var(--outcome-ink); }
details[open] > summary > .chevron { transform: rotate(90deg); }
.node-copy { flex: 1; min-width: 0; display: flex; align-items: baseline; flex-wrap: wrap; gap: 2px 6px; overflow-wrap: anywhere; }
.route { display: flex; flex-wrap: wrap; align-items: center; gap: 6px; }
.route code { min-width: 0; font-weight: 600; }
.case-name { display: inline-flex; flex-wrap: wrap; align-items: center; gap: 4px; font-weight: 600; }
.case-name .muted { font-variant-numeric: tabular-nums; }
.round-badge { flex: none; font-weight: 500; }
.case-source { font-weight: 400; margin-inline-start: 4px; }
.operation-tree :deep(.tag) { height: 18px; padding-inline: 5px; }
.case.outcome-card {
  margin: 0;
  border-color: color-mix(in srgb, var(--outcome-rail) 45%, var(--border-subtle));
  border-inline-start: 4px solid var(--outcome-rail);
  background: color-mix(in srgb, var(--outcome-surface) 76%, var(--bg-surface));
}
.case.case-focused {
  outline: 2px solid var(--accent);
  outline-offset: 1px;
  box-shadow: 0 0 0 3px var(--accent-soft);
}
.total { white-space: nowrap; }
.operation-body { padding: 8px 10px 9px; border-top: 1px solid var(--accent-border); }
.api-format { margin-inline-start: 10px; margin-block-end: 8px; font-size: 12px; }
.api-format-head {
  display: flex;
  align-items: center;
  gap: 4px;
  inline-size: fit-content;
  min-height: 24px;
  padding: 2px 7px;
  list-style: none;
  cursor: pointer;
  border: 1px solid color-mix(in srgb, var(--info) 52%, var(--info-border));
  border-radius: var(--radius-sm);
  background: var(--info-soft);
  color: var(--info);
  font-weight: 650;
}
.api-format-head:hover { background: color-mix(in srgb, var(--info) 10%, var(--info-soft)); }
.api-format-body {
  margin-block-start: 4px;
  padding: 5px 8px 7px;
  background: color-mix(in srgb, var(--info-soft) 60%, var(--bg-surface));
  border: 1px solid var(--info-border);
  border-inline-start: 3px solid var(--info);
  border-radius: var(--radius-sm);
}
.api-format-body > p { margin: 0 0 5px; }
h4 { margin: 0; font-size: 12px; }
.branches {
  --branch-rail: color-mix(in srgb, var(--accent) 42%, var(--border-default));
  --branch-indent: 16px;
  margin-inline-start: 15px;
  padding-inline-start: var(--branch-indent);
  border-inline-start: 1px solid var(--branch-rail);
}
.branches > li { position: relative; }
.branches > li + li { margin-top: 5px; }
.branches > li::before {
  content: '';
  position: absolute;
  inline-size: var(--branch-indent);
  inset-block-start: 14px;
  inset-inline-start: calc(-1 * var(--branch-indent));
  border-block-start: 1px solid var(--branch-rail);
}
.case-body { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(100%, 210px), 1fr)); gap: 6px; padding: 6px; border-top: 1px solid var(--border-subtle); }
.detail { min-width: 0; overflow-wrap: anywhere; }
.result-head { display: flex; align-items: center; justify-content: space-between; gap: 6px; }
.signature { margin: 6px 0; overflow-wrap: anywhere; }
.muted { color: var(--text-secondary); font-size: 12px; }
.reason { margin: 6px 0; color: var(--outcome-ink); }
.assertion-row { display: flex; align-items: flex-start; gap: 6px; padding: 6px 0; font-size: 12px; overflow-wrap: anywhere; }
pre { margin: 4px 0 0; padding: 6px; max-height: 180px; overflow: auto; background: var(--bg-canvas); border: 1px solid var(--border-subtle); border-radius: var(--radius-sm); white-space: pre-wrap; overflow-wrap: anywhere; font-size: 12px; }
.api-format pre { max-height: 120px; }
</style>
