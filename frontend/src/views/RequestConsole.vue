<script setup lang="ts">
/** HTTP 调试页面：编排历史列表、请求编辑器、响应面板与 Agent 助手，支持跨页不断连后台运行、
 * AI 多轮测试历史标注与点击子用例进入只读回放锁定。 */

import { computed, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import HistoryList from '@/components/HistoryList.vue'
import TaskChat, { type ChatQuickPrompt } from '@/components/TaskChat.vue'
import TestWorkspace from '@/components/TestWorkspace.vue'
import ConsoleRequestEditor from '@/components/console/ConsoleRequestEditor.vue'
import ConsoleResponsePane from '@/components/console/ConsoleResponsePane.vue'
import { useConsoleExecution } from '@/composables/useConsoleExecution'
import {
  useConsoleHistoryReplay,
  type ConsoleHistoryReplayController,
} from '@/composables/useConsoleHistoryReplay'
import { useHeaderRows } from '@/composables/useHeaderRows'
import { useUrlPrefix } from '@/composables/useUrlPrefix'
import type { ConsoleHistory, ConsoleSubCase } from '@/api/types'
import { buildConsoleTestContext } from '@/lib/assistantContext'
import {
  methodAllowsBody,
  normalizeBodyMode,
  normalizeHttpMethod,
  type ConsoleRequestForm,
  type ConsoleSample,
} from '@/lib/consoleHelpers'
import { isSseHistory, looksLikeJson, prettyJson } from '@/lib/format'
import { consoleSettings } from '@/lib/testSettings'
import { useConsoleWorkbenchStore, type ConsoleTab } from '@/stores/consoleWorkbench'
import { useToastStore } from '@/stores/toasts'
import { useOptionalWorkbenchRunsStore } from '@/stores/workbenchRuns'

const resolveWorkbenchRuns = useOptionalWorkbenchRunsStore

function resolveConsoleWorkbench() {
  if (typeof useConsoleWorkbenchStore !== 'function') return null
  try {
    return useConsoleWorkbenchStore()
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
const consoleStore = resolveConsoleWorkbench()
const taskChatRef = ref<{ askPrompt: (q: string) => void } | null>(null)

const form = reactive<ConsoleRequestForm>({
  method: 'GET',
  url: 'http://127.0.0.1:8002/health',
  bodyMode: 'none',
  body: '',
})

/** 头以「行」的形式编辑（Postman/Apifox 的心智模型），折叠规则与长连接页共用一份。 */
const {
  rows: headerRows,
  headers: activeHeaders,
  count: headerCount,
  add: addHeaderRowRaw,
  remove: removeHeaderRowRaw,
} = useHeaderRows()

const tab = ref<ConsoleTab>('body')

/** GET/HEAD/OPTIONS 不允许携带请求体（后端会 422），所以切到这些方法时自动收敛。 */
watch(
  () => form.method,
  (method) => {
    if (methodAllowsBody(method) && form.bodyMode === 'none') {
      form.bodyMode = 'json'
    }
    if (!methodAllowsBody(method)) {
      form.bodyMode = 'none'
      tab.value = tab.value === 'body' ? 'headers' : tab.value
    }
  },
  { flush: 'sync' },
)

let replay!: ConsoleHistoryReplayController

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
    isLocked: () => replay.isReadOnlyReplay.value,
  },
)

const execution = useConsoleExecution({
  form,
  urlPrefix,
  effectiveUrl,
  activeHeaders,
  tab,
  workbenchRuns,
  consoleStore,
  hooks: {
    isReadOnlyReplay: () => replay.isReadOnlyReplay.value,
    isRestoringHistory: () => replay.restoringHistory.value,
    getActiveHistoryId: () => replay.activeHistoryId.value,
    setActiveHistoryId: (id) => {
      replay.activeHistoryId.value = id
    },
    setActiveDetail: (detail) => {
      replay.activeDetail.value = detail
    },
    loadHistory: () => replay.loadHistory(),
    applyHistoryDetail: (record, opts) => replay.applyHistoryDetail(record, opts),
    syncStoreState: () => replay.syncStoreState(),
  },
})

replay = useConsoleHistoryReplay({
  form,
  urlPrefix,
  headerRows,
  tab,
  workbenchRuns,
  consoleStore,
  execution,
})

// 在 setup 阶段若已有跨页保留的状态，立即同步回填以避免 TaskChat 首次渲染抖动。
replay.restoreFromStore()

/** 传给 AI 助手与后端工具的当前接口测试设置（含冷却时间）。 */
const consoleSettingsPayload = computed(() => ({
  timeoutMs: consoleSettings.timeoutMs,
  sseDurationMs: consoleSettings.sseDurationMs,
  sseMaxEvents: consoleSettings.sseMaxEvents,
  followRedirects: consoleSettings.followRedirects,
  cooldownMs: consoleSettings.cooldownMs,
}))

/** 供智能助手 Agent 当前测试结果读取工具使用的脱敏实时快照。 */
const assistantContext = computed(() =>
  buildConsoleTestContext({
    method: form.method,
    url: effectiveUrl.value || form.url,
    headers: activeHeaders.value,
    bodyMode: form.bodyMode,
    body: form.body,
    result: execution.result.value,
    liveEvents: execution.liveEvents.value,
    localFailure: execution.localFailure.value,
    responseCleared: execution.responseCleared.value,
    settings: consoleSettingsPayload.value,
  }),
)

function updateHeaderRow(index: number, field: 'name' | 'value', value: string) {
  if (replay.isReadOnlyReplay.value) return
  const target = headerRows.value[index]
  if (target) target[field] = value
}

function addHeaderRow() {
  if (replay.isReadOnlyReplay.value) return
  addHeaderRowRaw()
}

function removeHeaderRow(index: number) {
  if (replay.isReadOnlyReplay.value) return
  removeHeaderRowRaw(index)
}

/** 将示例方法、地址、请求头与正文填入表单，不自动发送。 */
function applySample(sample: ConsoleSample) {
  if (replay.isReadOnlyReplay.value) return
  form.method = sample.method
  urlPrefix.value = ''
  form.url = sample.url
  if (sample.headers && Object.keys(sample.headers).length > 0) {
    headerRows.value = [
      ...Object.entries(sample.headers).map(([name, value]) => ({ name, value })),
      { name: '', value: '' },
    ]
  } else {
    headerRows.value = [{ name: '', value: '' }]
  }
  if (sample.body) {
    form.bodyMode = 'json'
    form.body = sample.body
    tab.value = 'body'
  } else {
    form.body = ''
    form.bodyMode = 'none'
    if (sample.headers && Object.keys(sample.headers).length > 0) {
      tab.value = 'headers'
    }
  }
}

const consoleQuickPrompts = computed<ChatQuickPrompt[]>(() => [
  {
    id: 'fill-rag-ask',
    label: '帮我填入接口参数',
    prompt:
      '请帮我把 CRM Python RAG 问答接口（POST http://127.0.0.1:8002/ask，正文 {"question":"CRM系统有哪些核心功能模块？"}）填入请求表单，先不要直接发送，我自己点发送。',
    primary: true,
  },
  {
    id: 'test-current-boundaries',
    label: '帮我测当前接口边界',
    prompt: `请对当前接口（${form.method} ${effectiveUrl.value || form.url}）执行一轮正向与边界参数测试，并总结通过情况与潜在缺陷。`,
  },
  {
    id: 'fill-crm-list',
    label: '填入 CRM 客户查询',
    prompt:
      '请帮我把 CRM Java 客户分页查询接口（GET http://127.0.0.1:8081/api/customer/list?pageNum=1&pageSize=10）填入表单，不要自动发送。',
  },
  {
    id: 'explain-current',
    label: '解释当前响应',
    prompt: '请读取当前 HTTP/SSE 响应结果，帮我解释状态码、响应体字段含义与潜在异常原因。',
  },
])

function handleExplainResult(customPrompt?: string) {
  const url = effectiveUrl.value || form.url
  const status = execution.result.value?.response?.status
  const prompt =
    customPrompt ||
    `请读取并解释接口 ${form.method} ${url} 的当前测试响应${status != null ? `（HTTP ${status}）` : ''}，指出状态码、响应内容要点以及可能的问题或改进建议。`
  taskChatRef.value?.askPrompt(prompt)
}

function handleExplainSubCase(subCase: ConsoleSubCase) {
  replay.selectSubCase(subCase)
  const prompt =
    `请结合子用例「${subCase.label}」（R${subCase.round_index} · ${subCase.method} ${subCase.url}，状态码 ${subCase.status_code ?? '无响应'}）的详细执行证据，帮我解释测试结果与断言原因。`
  taskChatRef.value?.askPrompt(prompt)
}

function handleApplyFormPatch(patch: Record<string, unknown>) {
  if (replay.isReadOnlyReplay.value) {
    replay.exitReadonlyReplay()
  }
  const nextMethod = normalizeHttpMethod(typeof patch.method === 'string' ? patch.method : form.method)
  form.method = nextMethod
  if (typeof patch.url === 'string' && patch.url.trim()) {
    urlPrefix.value = ''
    form.url = patch.url.trim()
  }
  if (patch.headers && typeof patch.headers === 'object' && !Array.isArray(patch.headers)) {
    const entries = Object.entries(patch.headers as Record<string, unknown>)
      .filter(([k]) => k.trim().length > 0)
      .map(([name, value]) => ({ name, value: String(value ?? '') }))
    headerRows.value = entries.length > 0 ? [...entries, { name: '', value: '' }] : [{ name: '', value: '' }]
  }
  if (typeof patch.body === 'string') {
    form.body = patch.body
  }
  if (typeof patch.body_mode === 'string') {
    form.bodyMode = normalizeBodyMode(patch.body_mode, nextMethod)
  } else if (methodAllowsBody(nextMethod) && form.body.trim()) {
    form.bodyMode = 'json'
  }
  if (form.bodyMode !== 'none' && form.body.trim()) {
    tab.value = 'body'
  }
  replay.syncStoreState()
  useToastStore().push(
    'success',
    'Agent 已填入接口参数',
    typeof patch.summary === 'string' && patch.summary ? patch.summary : '核对后点击「发送」即可开始测试',
  )
}

/** 对合法 JSON 正文进行美化；非法文本保留原状并给出提示。 */
function formatBody() {
  if (replay.isReadOnlyReplay.value) return
  if (!looksLikeJson(form.body)) {
    useToastStore().push('warning', '当前内容不是合法 JSON', '格式化只在内容是 JSON 时可用')
    return
  }
  form.body = prettyJson(form.body)
}

function extractQueryHistoryId(): string | null {
  const raw = route?.query?.historyId
  if (typeof raw === 'string' && raw.trim()) return raw.trim()
  if (Array.isArray(raw) && typeof raw[0] === 'string' && raw[0].trim()) return raw[0].trim()
  return null
}

/** 从「执行结果」带 historyId 打开指定 HTTP 请求记录并清理一次性查询参数。 */
async function openHistoryFromQuery(historyId: string): Promise<void> {
  void replay.loadHistory()
  await replay.restoreById(historyId, { silent: true })
  if (router && typeof router.replace === 'function') {
    void router.replace({ path: '/request', query: {} }).catch(() => {})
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
      if (id && id !== replay.activeHistoryId.value) {
        void openHistoryFromQuery(id)
      }
    },
  )
}

onMounted(() => {
  const soloPrefill = workbenchRuns?.consumeSoloPrefill('console') ?? null
  if (soloPrefill && soloPrefill.scope === 'console') {
    replay.applySoloPrefill(soloPrefill)
    void replay.loadHistory()
    return
  }
  const queryHistoryId = extractQueryHistoryId()
  if (queryHistoryId) {
    void openHistoryFromQuery(queryHistoryId)
    return
  }
  replay.restoreOnMount()
  void replay.loadHistory()
  void execution.reconnectActiveConsoleRun()
})

/** 切页卸载时仅保存内存快照并中止本地流观察器，绝不取消后端正在运行的测试任务。 */
onBeforeUnmount(() => {
  execution.markUnmounted()
  replay.markUnmounted()
  replay.syncStoreState()
  execution.abortLocalObservers()
  replay.abortHistoryReads()
})
</script>

<template>
  <TestWorkspace
    history-key="api-agent.layout.console.history"
    editor-key="api-agent.layout.console.request-width"
    assistant-key="api-agent.layout.console.chat"
    :editor-width="460"
    hide-history-on-narrow
  >
    <!-- 左栏：历史请求，与 apifox 的「快捷请求」列表同位 -->
    <template #history>
      <HistoryList
        title="请求历史"
        :items="replay.historyEntries.value"
        :active-id="replay.activeHistoryId.value"
        empty-text="还没有请求记录。发送一次请求后，这里会保留脱敏摘要。"
        :on-delete="replay.removeHistoryById"
        :on-new-test="replay.newTest"
        @select="replay.restoreById"
      >
        <template #prefix="{ item }">
          <span v-if="isSseHistory(item.raw as ConsoleHistory | undefined)" class="tag tag-accent">SSE</span>
        </template>
      </HistoryList>
    </template>

    <template #editor>
      <ConsoleRequestEditor
        :form="form"
        :url-prefix="urlPrefix"
        :header-rows="headerRows"
        :header-count="headerCount"
        :tab="tab"
        :sending="execution.sending.value"
        :cancelling-run="execution.cancellingRun.value"
        :restoring-history="replay.restoringHistory.value"
        :active-history-id="replay.activeHistoryId.value"
        :active-run-id="execution.activeRunId.value"
        :is-read-only-replay="replay.isReadOnlyReplay.value"
        :readonly-replay="replay.readonlyReplay.value"
        :active-sub-case="replay.activeSubCase.value"
        :readonly-status-badge="replay.readonlyStatusBadge.value"
        @update:method="form.method = $event"
        @update:url="form.url = $event"
        @update:url-prefix="selectUrlPrefix"
        @update:body-mode="form.bodyMode = $event"
        @update:body="form.body = $event"
        @update:tab="tab = $event"
        @update-header="updateHeaderRow"
        @add-header="addHeaderRow"
        @remove-header="removeHeaderRow"
        @apply-sample="applySample"
        @format-body="formatBody"
        @send="execution.send"
        @stop-run="execution.stopActiveRun"
        @retest="replay.retestCurrent"
        @new-test="replay.newTest"
        @exit-readonly="replay.exitReadonlyReplay"
      />
    </template>

    <template #results>
      <ConsoleResponsePane
        :sending="execution.sending.value"
        :response-cleared="execution.responseCleared.value"
        :result="execution.result.value"
        :live-events="execution.liveEvents.value"
        :local-failure="execution.localFailure.value"
        :detail-request="execution.detailRequest.value"
        :active-history-id="replay.activeHistoryId.value"
        :active-detail="replay.activeDetail.value"
        :active-run-progress="execution.activeRunProgress.value"
        :suite-cases="replay.suiteCases.value"
        :active-sub-case="replay.activeSubCase.value"
        @clear-response="execution.clearResponse"
        @select-case="replay.selectSubCase"
        @explain-result="handleExplainResult"
        @explain-subcase="handleExplainSubCase"
      />
    </template>

    <template #assistant>
      <TaskChat
        ref="taskChatRef"
        scope="console"
        :execution-id="replay.activeHistoryId.value"
        :draft-version="replay.draftVersion.value"
        :current-test="assistantContext"
        :settings="consoleSettingsPayload"
        :active-case-id="replay.readonlyReplay.value?.caseId ?? null"
        :quick-prompts="consoleQuickPrompts"
        @select-case="replay.handleSelectCase"
        @run-bound="replay.handleRunBound"
        @run-completed="replay.handleRunCompleted"
        @apply-form-patch="handleApplyFormPatch"
      />
    </template>
  </TestWorkspace>
</template>
