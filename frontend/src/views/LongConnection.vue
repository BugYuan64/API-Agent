<script setup lang="ts">
/** WebSocket 调试页面：编排历史列表、连接配置、时间线舞台与 Agent 助手，支持跨页重连与 AI 多轮测试子用例只读回放。 */

import { computed, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import HistoryList from '@/components/HistoryList.vue'
import TaskChat, { type ChatQuickPrompt } from '@/components/TaskChat.vue'
import TestWorkspace from '@/components/TestWorkspace.vue'
import StreamConfigPane from '@/components/streams/StreamConfigPane.vue'
import StreamTimelineStage from '@/components/streams/StreamTimelineStage.vue'
import { useHeaderRows } from '@/composables/useHeaderRows'
import {
  useStreamHistoryReplay,
  type StreamFormState,
} from '@/composables/useStreamHistoryReplay'
import {
  useStreamSession,
  type UseStreamSessionReturn,
} from '@/composables/useStreamSession'
import { useUrlPrefix } from '@/composables/useUrlPrefix'
import type { StreamEvent, StreamSubCaseSummary } from '@/api/types'
import { buildWebSocketTestContext } from '@/lib/assistantContext'
import {
  parseScheduledMessages,
  parseSubprotocols,
  subCaseTone,
  type StreamSample,
} from '@/lib/streamTimeline'
import { webSocketSettings } from '@/lib/testSettings'
import { useStreamWorkbenchStore } from '@/stores/streamWorkbench'
import { useToastStore } from '@/stores/toasts'
import { useOptionalWorkbenchRunsStore } from '@/stores/workbenchRuns'

const resolveWorkbenchRuns = useOptionalWorkbenchRunsStore

function resolveStreamWorkbench() {
  if (typeof useStreamWorkbenchStore !== 'function') return null
  try {
    return useStreamWorkbenchStore()
  } catch {
    return null
  }
}

function resolveRoute() {
  if (typeof useRoute !== 'function') return null
  try {
    return useRoute()
  } catch {
    return null
  }
}

function resolveRouter() {
  if (typeof useRouter !== 'function') return null
  try {
    return useRouter()
  } catch {
    return null
  }
}

const route = resolveRoute()
const router = resolveRouter()
const workbenchRuns = resolveWorkbenchRuns()
const streamWorkbench = resolveStreamWorkbench()
const taskChatRef = ref<{ askPrompt: (q: string) => void } | null>(null)

/** 连接地址、子协议和待发消息随当前表单编辑。 */
const form = reactive<StreamFormState>({
  url: 'ws://127.0.0.1:8081/api/ws/chat?room=lobby&name=API测试端',
  subprotocols: '',
  scheduled: '{"type":"ping"}\n你好，来自 API-Agent WebSocket 客户端',
})

/** 头行编辑与折叠规则与接口调试页共用同一份实现。 */
const {
  rows: headerRows,
  headers: activeHeaders,
  count: headerCount,
  add: addHeaderRowRaw,
  remove: removeHeaderRowRaw,
} = useHeaderRows()

const subprotocolList = computed(() => parseSubprotocols(form.subprotocols))
const scheduledMessages = computed(() => parseScheduledMessages(form.scheduled))

let streamSession!: UseStreamSessionReturn

/** 将当前页面状态同步至 Pinia 跨页持久化存储，供路由切回时无损恢复。 */
function syncToStore(): void {
  if (!streamWorkbench) return
  streamWorkbench.saveSnapshot({
    url: form.url,
    subprotocols: form.subprotocols,
    scheduled: form.scheduled,
    urlPrefix: urlPrefix.value,
    headerRows: headerRows.value,
    outgoing: streamSession.outgoing.value,
    filter: streamSession.filter.value,
    autoScroll: streamSession.autoScroll.value,
    activeHistoryId: historyReplay.activeHistoryId.value,
    activeSessionId: streamSession.activeSessionId.value,
    activeSuiteId: streamSession.activeSuiteId.value,
    suiteStatus: streamSession.suiteStatus.value,
    session: streamSession.session.value,
    events: streamSession.events.value,
    cursor: streamSession.cursor.value,
    collapsedSequences: streamSession.collapsedSequences.value,
    subCases: historyReplay.subCases.value,
    subCasesHistoryId: historyReplay.subCasesHistoryId.value,
    readonlyReplay: historyReplay.readonlyReplay.value,
    draftVersion: streamSession.draftVersion.value,
  })
}

const {
  urlPrefix,
  effectiveUrl,
  selectUrlPrefix,
} = useUrlPrefix(
  {
    get: () => form.url,
    set: (value) => {
      form.url = value
    },
  },
  {
    isLocked: () => historyReplay.isReadOnlyReplay.value,
    onChange: syncToStore,
  },
)

const historyReplay = useStreamHistoryReplay({
  form,
  urlPrefix,
  headerRows,
  workbenchRuns,
  syncToStore,
  getSession: () => streamSession,
})

streamSession = useStreamSession({
  form,
  urlPrefix,
  effectiveUrl,
  headerRows,
  activeHeaders,
  subprotocolList,
  scheduledMessages,
  workbenchRuns,
  historyReplay,
  syncToStore,
})

/** 从 Pinia 跨页存储恢复先前的表单、时间线、AI 套件与只读回放状态。 */
function restoreFromStore(): void {
  if (streamWorkbench?.hydrated) {
    form.url = streamWorkbench.form.url
    form.subprotocols = streamWorkbench.form.subprotocols
    form.scheduled = streamWorkbench.form.scheduled
    urlPrefix.value = streamWorkbench.urlPrefix
    headerRows.value = streamWorkbench.headerRows.length
      ? streamWorkbench.headerRows.map((row) => ({ name: row.name, value: row.value }))
      : [{ name: '', value: '' }]
    streamSession.outgoing.value = streamWorkbench.outgoing
    streamSession.filter.value = streamWorkbench.filter
    streamSession.autoScroll.value = streamWorkbench.autoScroll
    historyReplay.activeHistoryId.value =
      streamWorkbench.activeHistoryId ?? workbenchRuns?.activeHistoryId.websocket ?? null
    streamSession.activeSessionId.value = streamWorkbench.activeSessionId
    streamSession.activeSuiteId.value = streamWorkbench.activeSuiteId
    streamSession.suiteStatus.value = streamWorkbench.suiteStatus ? { ...streamWorkbench.suiteStatus } : null
    streamSession.session.value = streamWorkbench.session ? { ...streamWorkbench.session } : null
    streamSession.events.value = streamWorkbench.events.slice()
    streamSession.cursor.value = streamWorkbench.cursor
    streamSession.collapsedSequences.value = streamWorkbench.collapsedSequences.slice()
    historyReplay.subCases.value = streamWorkbench.subCases.slice()
    historyReplay.subCasesHistoryId.value = streamWorkbench.subCasesHistoryId
    historyReplay.readonlyReplay.value = streamWorkbench.readonlyReplay
      ? { ...streamWorkbench.readonlyReplay }
      : null
    streamSession.draftVersion.value = streamWorkbench.draftVersion
    return
  }
  if (workbenchRuns) {
    if (workbenchRuns.activeHistoryId.websocket) {
      historyReplay.activeHistoryId.value = workbenchRuns.activeHistoryId.websocket
    }
    const storedReplay = workbenchRuns.readonlyReplay.websocket
    if (storedReplay) {
      historyReplay.readonlyReplay.value = {
        historyId: storedReplay.historyId,
        caseId: storedReplay.caseId,
        round: storedReplay.round ?? 1,
        label: storedReplay.label || storedReplay.caseId,
        status: 'completed',
      }
    }
  }
}

restoreFromStore()

/** 透传给智能助手 Agent 的 WebSocket 工作台设置（含冷却时间与当前待发消息）。 */
const assistantSettings = computed(() => ({
  ...webSocketSettings,
  url: effectiveUrl.value || form.url,
  scheduled_messages: scheduledMessages.value,
}))

/** 供智能助手 Agent 读取当前长连接会话、设置与时间线证据的脱敏快照。 */
const assistantContext = computed(() =>
  buildWebSocketTestContext({
    url: effectiveUrl.value || form.url,
    headers: activeHeaders.value,
    subprotocols: subprotocolList.value,
    session: streamSession.session.value,
    events: streamSession.events.value,
    settings: { ...webSocketSettings },
  }),
)

function updateHeaderRow(index: number, field: 'name' | 'value', value: string): void {
  if (historyReplay.isReadOnlyReplay.value) return
  const target = headerRows.value[index]
  if (target) target[field] = value
}

function addHeaderRow(): void {
  if (historyReplay.isReadOnlyReplay.value) return
  addHeaderRowRaw()
}

function removeHeaderRow(index: number): void {
  if (historyReplay.isReadOnlyReplay.value) return
  removeHeaderRowRaw(index)
}

/** 将示例连接地址、子协议、请求头和自动发送消息填入表单，不自动建立连接。 */
function applySample(sample: StreamSample): void {
  if (historyReplay.isReadOnlyReplay.value) return
  urlPrefix.value = ''
  form.url = sample.url
  form.subprotocols = sample.subprotocols
  form.scheduled = sample.scheduled
  if (sample.headers && Object.keys(sample.headers).length > 0) {
    headerRows.value = [
      ...Object.entries(sample.headers).map(([name, value]) => ({ name, value })),
      { name: '', value: '' },
    ]
  } else {
    headerRows.value = [{ name: '', value: '' }]
  }
  syncToStore()
}

const wsQuickPrompts = computed<ChatQuickPrompt[]>(() => [
  {
    id: 'fill-crm-ws',
    label: '帮我填好 WS 参数',
    prompt:
      '请帮我把 CRM Java WebSocket 地址（ws://127.0.0.1:8081/api/ws/chat?room=lobby&name=API测试端）与 ping、peers 及聊天测试消息填入表单，先不要直接连接，我自己点开始连接。',
    primary: true,
  },
  {
    id: 'test-crm-ws-send',
    label: '发数据实测当前 WS',
    prompt: `请对当前 WebSocket（${effectiveUrl.value || form.url}）执行实测，连接后依次发送 {"type":"ping"}、{"type":"peers"} 和一条中文测试消息，验证服务端返回事件并总结结果。`,
  },
  {
    id: 'test-ws-invalid-token',
    label: '测非法 Token 拒绝',
    prompt:
      '请测试携带非法 token 请求头（token: invalid-token-test）连接 ws://127.0.0.1:8081/api/ws/chat 时，握手是否按预期被拒绝。',
  },
  {
    id: 'explain-ws-timeline',
    label: '解释当前收发时间线',
    prompt: '请读取当前 WebSocket 会话与事件时间线，帮我解释握手状态、发出的测试数据、服务端回包和结束原因。',
  },
])

function handleExplainSession(): void {
  const s = streamSession.session.value
  const url = s?.url || effectiveUrl.value || form.url
  taskChatRef.value?.askPrompt(
    `请读取并解释 WebSocket 会话（${url}，状态：${streamSession.statusLabel.value}，发送 ${s?.sent_count ?? 0} 条、事件 ${s?.event_count ?? 0} 条）的收发时间线与关键结果。`,
  )
}

function handleExplainEvent(event: StreamEvent): void {
  const dir = event.direction === 'in' ? '收到' : '发出'
  const preview = (event.data || '').slice(0, 120)
  taskChatRef.value?.askPrompt(
    `请解释当前 WebSocket 时间线第 #${event.sequence} 条${dir}事件（类型 ${event.kind}${preview ? `，内容片段：${preview}` : ''}）的含义以及它在协议流程中的作用。`,
  )
}

function handleExplainSubCase(item: StreamSubCaseSummary): void {
  const hid = item.parent_session_id || historyReplay.subCasesHistoryId.value || historyReplay.activeHistoryId.value || ''
  if (hid) {
    void historyReplay.inspectSubCase(hid, item.id, {
      round: item.round_index,
      label: item.label,
      status: item.status,
      tone: subCaseTone(item),
    })
  }
  taskChatRef.value?.askPrompt(
    `请读取并解释 WebSocket 子用例「${item.label}」（R${item.round_index}，状态 ${item.status}，已发送 ${item.sent_count} 条、事件 ${item.event_count} 条）的测试证据与结论。`,
  )
}

function handleApplyFormPatch(patch: Record<string, unknown>): void {
  if (historyReplay.isReadOnlyReplay.value) {
    historyReplay.exitReadonlyReplay()
  }
  if (typeof patch.url === 'string' && patch.url.trim()) {
    urlPrefix.value = ''
    form.url = patch.url.trim()
  }
  if (Array.isArray(patch.subprotocols)) {
    form.subprotocols = patch.subprotocols.map(s => String(s)).filter(Boolean).join(', ')
  }
  if (typeof patch.scheduled === 'string') {
    form.scheduled = patch.scheduled
  } else if (Array.isArray(patch.send)) {
    form.scheduled = patch.send.map(s => String(s)).filter(Boolean).join('\n')
  }
  if (patch.headers && typeof patch.headers === 'object' && !Array.isArray(patch.headers)) {
    const entries = Object.entries(patch.headers as Record<string, unknown>)
      .filter(([k]) => k.trim().length > 0)
      .map(([name, value]) => ({ name, value: String(value ?? '') }))
    headerRows.value = entries.length > 0 ? [...entries, { name: '', value: '' }] : [{ name: '', value: '' }]
  }
  syncToStore()
  useToastStore().push(
    'success',
    'Agent 已填入长连接参数',
    typeof patch.summary === 'string' && patch.summary ? patch.summary : '核对后点击「开始连接」即可测试',
  )
}

function extractQueryHistoryId(): string | null {
  const raw = route?.query?.historyId
  if (typeof raw === 'string' && raw.trim()) return raw.trim()
  if (Array.isArray(raw) && typeof raw[0] === 'string' && raw[0].trim()) return raw[0].trim()
  return null
}

/** 从「执行结果」带 historyId 打开指定长连接会话并清理一次性查询参数。 */
async function openHistoryFromQuery(historyId: string): Promise<void> {
  void historyReplay.loadHistory()
  await historyReplay.openById(historyId, { silent: true })
  if (router && typeof router.replace === 'function') {
    void router.replace({ path: '/long-connection', query: {} }).catch(() => {})
  }
}

if (route) {
  watch(
    () => route.query?.historyId,
    (next) => {
      const id =
        typeof next === 'string' && next.trim()
          ? next.trim()
          : Array.isArray(next) && typeof next[0] === 'string' && next[0].trim()
            ? next[0].trim()
            : null
      if (id && id !== historyReplay.activeHistoryId.value) {
        void openHistoryFromQuery(id)
      }
    },
  )
}

onMounted(() => {
  const soloPrefill = workbenchRuns?.consumeSoloPrefill('websocket') ?? null
  if (soloPrefill && soloPrefill.scope === 'websocket') {
    streamSession.applySoloPrefill(soloPrefill)
    void historyReplay.loadHistory()
    return
  }
  const queryHistoryId = extractQueryHistoryId()
  if (queryHistoryId) {
    void openHistoryFromQuery(queryHistoryId)
    return
  }
  void historyReplay.loadHistory()
  void streamSession.reconnectActiveStreams()
})

/** 切页卸载时仅保存状态并中止本地轮询/观察流，绝不调用 stopStream 或 cancelStreamSuite 杀掉后台任务。 */
onBeforeUnmount(() => {
  streamSession.markUnmounted()
  historyReplay.clearDetachedPollTimer()
  syncToStore()
  streamSession.bumpWorkspaceGeneration()
  historyReplay.bumpReplayGeneration()
  streamSession.stopPolling()
  streamSession.stopSuiteObserver()
})
</script>

<template>
  <TestWorkspace
    history-key="api-agent.layout.long-connection.history"
    editor-key="api-agent.layout.long-connection.config"
    assistant-key="api-agent.layout.websocket.chat"
    :editor-width="320"
    hide-history-on-narrow
  >
    <!-- 左：最近会话（独立列，可拖动宽度） -->
    <template #history>
      <HistoryList
        title="最近会话"
        :items="historyReplay.historyEntries.value"
        :active-id="historyReplay.activeHistoryId.value"
        empty-text="还没有会话记录。建立一次连接后会出现在这里。"
        :on-delete="historyReplay.removeHistoryById"
        :on-new-test="streamSession.newTest"
        @select="historyReplay.replayById"
      />
    </template>

    <template #editor>
      <StreamConfigPane
        :form="form"
        :url-prefix="urlPrefix"
        :header-rows="headerRows"
        :header-count="headerCount"
        :subprotocol-list="subprotocolList"
        :message-draft="streamSession.messageDraft.value"
        :outgoing="streamSession.outgoing.value"
        :is-live="streamSession.isLive.value"
        :is-suite-running="streamSession.isSuiteRunning.value"
        :is-read-only-replay="historyReplay.isReadOnlyReplay.value"
        :readonly-replay="historyReplay.readonlyReplay.value"
        :connecting="streamSession.connecting.value"
        :stopping="streamSession.stopping.value"
        :cancelling-suite="streamSession.cancellingSuite.value"
        :sending-message="streamSession.sendingMessage.value"
        :restoring-history="historyReplay.restoringHistory.value"
        :can-retest="streamSession.canRetest.value"
        @update:url="form.url = $event"
        @update:url-prefix="selectUrlPrefix"
        @update:subprotocols="form.subprotocols = $event"
        @update:message-draft="streamSession.messageDraft.value = $event"
        @update-header="updateHeaderRow"
        @add-header="addHeaderRow"
        @remove-header="removeHeaderRow"
        @apply-sample="applySample"
        @start="streamSession.start"
        @stop="streamSession.stop"
        @cancel-suite="streamSession.cancelActiveSuite"
        @send-message="streamSession.sendMessage"
        @retest="streamSession.retest"
      />
    </template>

    <template #results>
      <StreamTimelineStage
        :session="streamSession.session.value"
        :events="streamSession.events.value"
        :filtered-events="streamSession.filteredEvents.value"
        :cursor="streamSession.cursor.value"
        :filter="streamSession.filter.value"
        :auto-scroll="streamSession.autoScroll.value"
        :collapsed-set="streamSession.collapsedSet.value"
        :all-filtered-collapsed="streamSession.allFilteredCollapsed.value"
        :timeline-export-text="streamSession.timelineExportText"
        :status-tone="streamSession.statusTone.value"
        :status-label="streamSession.statusLabel.value"
        :is-live="streamSession.isLive.value"
        :is-suite-running="streamSession.isSuiteRunning.value"
        :is-read-only-replay="historyReplay.isReadOnlyReplay.value"
        :readonly-replay="historyReplay.readonlyReplay.value"
        :suite-status="streamSession.suiteStatus.value"
        :show-suite-panel="streamSession.showSuitePanel.value"
        :suite-summary-text="streamSession.suiteSummaryText.value"
        :sub-cases="historyReplay.subCases.value"
        :sub-cases-history-id="historyReplay.subCasesHistoryId.value"
        :active-history-id="historyReplay.activeHistoryId.value"
        :connecting="streamSession.connecting.value"
        :cancelling-suite="streamSession.cancellingSuite.value"
        :restoring-history="historyReplay.restoringHistory.value"
        :can-retest="streamSession.canRetest.value"
        :load-response-details="historyReplay.loadResponseDetails"
        @update:filter="streamSession.filter.value = $event"
        @update:auto-scroll="streamSession.autoScroll.value = $event"
        @toggle-event="streamSession.toggleEvent"
        @toggle-all-events="streamSession.toggleAllEvents"
        @clear-timeline="streamSession.clearTimeline"
        @cancel-suite="streamSession.cancelActiveSuite"
        @retest="streamSession.retest"
        @inspect-case="(hId, cId, meta) => historyReplay.inspectSubCase(hId, cId, meta)"
        @explain-session="handleExplainSession"
        @explain-event="handleExplainEvent"
        @explain-subcase="handleExplainSubCase"
      />
    </template>

    <template #assistant>
      <TaskChat
        ref="taskChatRef"
        scope="websocket"
        :execution-id="historyReplay.activeHistoryId.value"
        :draft-version="streamSession.draftVersion.value"
        :current-test="assistantContext"
        :settings="assistantSettings"
        :active-case-id="historyReplay.readonlyReplay.value?.caseId ?? null"
        :quick-prompts="wsQuickPrompts"
        @run-bound="streamSession.handleRunBound"
        @run-completed="streamSession.handleRunCompleted"
        @select-case="historyReplay.handleSelectCase"
        @apply-form-patch="handleApplyFormPatch"
      />
    </template>
  </TestWorkspace>
</template>
