<script setup lang="ts">
/** WebSocket 调试页面：编排历史列表、连接配置、时间线舞台与小Y 助手，支持跨页重连与 AI 多轮测试子用例只读回放。 */

import { computed, onBeforeUnmount, onMounted, reactive } from 'vue'
import HistoryList from '@/components/HistoryList.vue'
import TaskChat from '@/components/TaskChat.vue'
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
import { buildWebSocketTestContext } from '@/lib/assistantContext'
import {
  parseScheduledMessages,
  parseSubprotocols,
  type StreamSample,
} from '@/lib/streamTimeline'
import { webSocketSettings } from '@/lib/testSettings'
import { useStreamWorkbenchStore } from '@/stores/streamWorkbench'
import { useWorkbenchRunsStore } from '@/stores/workbenchRuns'

function resolveWorkbenchRuns() {
  if (typeof useWorkbenchRunsStore !== 'function') return null
  try {
    return useWorkbenchRunsStore()
  } catch {
    return null
  }
}

function resolveStreamWorkbench() {
  if (typeof useStreamWorkbenchStore !== 'function') return null
  try {
    return useStreamWorkbenchStore()
  } catch {
    return null
  }
}

const workbenchRuns = resolveWorkbenchRuns()
const streamWorkbench = resolveStreamWorkbench()

/** 连接地址、子协议和待发消息随当前表单编辑。 */
const form = reactive<StreamFormState>({
  url: 'ws://127.0.0.1:8010/ws',
  subprotocols: '',
  scheduled: '',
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

/** 透传给 AI 助手小Y 的 WebSocket 工作台设置（含冷却时间等）。 */
const assistantSettings = computed(() => ({ ...webSocketSettings }))

/** 供 AI 助手小Y 读取当前长连接会话、设置与时间线证据的脱敏快照。 */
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

/** 将示例连接地址、子协议和自动发送消息填入表单，不自动建立连接。 */
function applySample(sample: StreamSample): void {
  if (historyReplay.isReadOnlyReplay.value) return
  urlPrefix.value = ''
  form.url = sample.url
  form.subprotocols = sample.subprotocols
  form.scheduled = sample.scheduled
  headerRows.value = [{ name: '', value: '' }]
  syncToStore()
}

onMounted(() => {
  void historyReplay.loadHistory()
  void streamSession.reconnectActiveStreams()
})

/** 切页卸载时仅保存状态并中止本地轮询/观察流，绝不调用 stopStream 或 cancelStreamSuite 杀掉后台任务。 */
onBeforeUnmount(() => {
  streamSession.markUnmounted()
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
        :timeline-export-text="streamSession.timelineExportText.value"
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
      />
    </template>

    <template #assistant>
      <TaskChat
        scope="websocket"
        :execution-id="historyReplay.activeHistoryId.value"
        :draft-version="streamSession.draftVersion.value"
        :current-test="assistantContext"
        :settings="assistantSettings"
        :active-case-id="historyReplay.readonlyReplay.value?.caseId ?? null"
        @run-bound="streamSession.handleRunBound"
        @run-completed="streamSession.handleRunCompleted"
        @select-case="historyReplay.handleSelectCase"
      />
    </template>
  </TestWorkspace>
</template>
