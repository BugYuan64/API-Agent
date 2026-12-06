<script setup lang="ts">
/** 接口测试响应展示区：渲染状态统计、AI 子用例概览、SSE 实时流、重定向链、响应体与响应头分栏。 */

import { computed } from 'vue'
import { ArrowDownLeft, ArrowUpRight, FileCode2, MessageSquareText } from 'lucide-vue-next'
import CopyButton from '@/components/CopyButton.vue'
import EmptyState from '@/components/EmptyState.vue'
import LazyStatusSvg from '@/components/LazyStatusSvg.vue'
import ResponseDetails from '@/components/ResponseDetails.vue'
import ConsoleSuiteOverview from '@/components/console/ConsoleSuiteOverview.vue'
import type {
  ConsoleHistoryDetail,
  ConsoleResult,
  ConsoleRunSummary,
  ConsoleSseEvent,
  ConsoleSubCase,
} from '@/api/types'
import { extractBlockedRedirect, formatResponseBody } from '@/lib/consoleHelpers'
import { COPY } from '@/lib/copy'
import { describeRedirect, formatBytes, formatDuration, statusTone } from '@/lib/format'
import { presentResult, resultCodeLabel, type ResultPresentation } from '@/lib/results'
import type { ConsoleDetailRequest } from '@/stores/consoleWorkbench'

const props = defineProps<{
  sending: boolean
  responseCleared: boolean
  result: ConsoleResult | null
  liveEvents: ConsoleSseEvent[] | null
  localFailure: ResultPresentation | null
  detailRequest: ConsoleDetailRequest | null
  activeHistoryId: string | null
  activeDetail: ConsoleHistoryDetail | null
  activeRunProgress: ConsoleRunSummary | null
  suiteCases: ConsoleSubCase[]
  activeSubCase: ConsoleSubCase | null
}>()

const emit = defineEmits<{
  'clear-response': []
  'select-case': [subCase: ConsoleSubCase]
  'explain-result': [prompt?: string]
  'explain-subcase': [subCase: ConsoleSubCase]
}>()

const responseBodyText = computed(() => formatResponseBody(props.result?.response?.body))
const responseEvents = computed(() => props.result?.response?.sse?.events ?? props.liveEvents)
const responseHeaders = computed(() => Object.entries(props.result?.response?.headers ?? {}))
const responseTone = computed(() => statusTone(props.result?.response?.status))
const resultInfo = computed(() =>
  props.result ? presentResult(props.result, props.result.response?.status) : null,
)
const blockedRedirect = computed(() => extractBlockedRedirect(props.result?.response))

const responseDetails = computed(() => {
  if (props.responseCleared || !props.detailRequest) return null
  if (props.result) {
    return { ...props.result, request: { ...props.result.request, ...props.detailRequest } }
  }
  if (props.localFailure) {
    return { request: props.detailRequest, response: null, error: props.localFailure }
  }
  if (props.liveEvents) {
    return { request: props.detailRequest, response: { sse: { events: props.liveEvents } }, pending: props.sending }
  }
  return null
})

const showSuiteOverview = computed(
  () =>
    props.suiteCases.length > 0 ||
    props.activeDetail?.source === 'ai' ||
    props.activeRunProgress?.source === 'ai',
)

const suiteTitle = computed(
  () => props.activeDetail?.title || props.activeRunProgress?.title || 'AI 接口测试套件',
)

const suiteBadge = computed(
  () => props.activeDetail?.badge || props.activeRunProgress?.badge || 'AI 测试',
)

const suiteSummary = computed(
  () => props.activeDetail?.summary || props.activeRunProgress?.summary || null,
)

const totalRounds = computed(
  () => props.activeDetail?.total_rounds ?? props.activeRunProgress?.total_rounds ?? 1,
)
</script>

<template>
  <div class="response">
    <div class="response-head">
      <h2 class="panel-title"><ArrowDownLeft :size="15" aria-hidden="true" /> 响应</h2>
      <div class="response-stats">
        <span v-if="sending && !responseCleared" class="tag tag-info" role="status">
          <LazyStatusSvg variant="testing" :size="15" />
          {{
            activeRunProgress?.stage === 'cooling_down'
              ? `轮间冷却中 · ${activeRunProgress.cooldown_remaining_ms ?? activeRunProgress.cooldown_ms}ms`
              : activeRunProgress?.source === 'ai'
                ? `AI 测试中 · 第 ${Math.max(1, activeRunProgress.current_round)}/${activeRunProgress.total_rounds} 轮 (${activeRunProgress.completed_cases}/${activeRunProgress.total_cases})`
                : responseEvents
                  ? `正在接收 SSE · ${responseEvents.length} 个事件`
                  : '正在等待响应…'
          }}
        </span>
        <template v-else-if="result">
          <span v-if="result.response" class="tag status-dot" :class="`tag-${responseTone}`">
            {{ result.response.status }} {{ result.response.reason ?? '' }}
          </span>
          <span v-else class="tag status-dot" :class="`tag-${resultInfo?.tone}`">
            {{ resultInfo?.title }}<template v-if="resultCodeLabel(resultInfo?.resultStatus)"> · {{ resultCodeLabel(resultInfo?.resultStatus) }}</template>
          </span>
          <span class="tag">{{ formatDuration(result.elapsed_ms) }}</span>
          <span v-if="result.response" class="tag">{{ formatBytes(result.response.body_bytes) }}</span>
          <span v-if="result.response?.sse" class="tag tag-accent">SSE · {{ result.response.sse.events.length }} 事件 · {{ result.response.sse.stop_reason }}</span>
          <CopyButton v-if="responseBodyText" :text="responseBodyText" label="复制响应" />
        </template>
        <button
          v-if="result || localFailure || (responseEvents && responseEvents.length > 0)"
          type="button"
          class="btn btn-ghost btn-sm"
          data-testid="btn-console-explain"
          title="让 Agent 读取当前响应证据并解释状态码、正文或错误原因"
          @click="emit('explain-result')"
        >
          <MessageSquareText :size="12" aria-hidden="true" />
          <span>让 Agent 解释</span>
        </button>
        <ResponseDetails
          :key="detailRequest ? 'response' : 'empty'"
          :data="responseDetails"
          :note="activeHistoryId ? '历史响应显示当时保存的脱敏数据和正文预览。' : undefined"
        />
        <button
          type="button"
          class="btn btn-ghost btn-sm"
          title="清除当前响应显示"
          :disabled="!result && !localFailure && (!sending || responseCleared)"
          @click="emit('clear-response')"
        >
          清除
        </button>
      </div>
    </div>

    <ConsoleSuiteOverview
      v-if="showSuiteOverview"
      :suite-badge="suiteBadge"
      :suite-title="suiteTitle"
      :total-rounds="totalRounds"
      :suite-summary="suiteSummary"
      :suite-cases="suiteCases"
      :active-sub-case-id="activeSubCase?.id ?? null"
      @select-case="emit('select-case', $event)"
      @explain-case="emit('explain-subcase', $event)"
    />

    <div class="response-split">
      <div class="response-content code-block scroll-y">
        <div v-if="activeSubCase?.assertion_summary?.checks?.length" class="assertion-summary">
          <span class="mini-label">子用例断言</span>
          <div class="assertion-checks">
            <span
              v-for="(check, idx) in activeSubCase.assertion_summary.checks"
              :key="idx"
              class="tag"
              :class="check.passed ? 'tag-success' : 'tag-danger'"
            >
              {{ check.kind }}: 期望 {{ String(check.expected) }} / 实际 {{ String(check.actual) }}
            </span>
          </div>
        </div>

        <div v-if="responseEvents !== null" class="sse-events" aria-label="已接收的 SSE 事件">
          <p v-if="!responseEvents.length" class="hint">{{ sending ? '等待首个事件…' : '未收到事件。' }}</p>
          <div v-for="(event, index) in responseEvents" :key="index" class="sse-event">
            <span class="mini-label">{{ index + 1 }} · {{ event.event }}</span>
            <pre>{{ event.data }}</pre>
          </div>
        </div>

        <div v-if="localFailure" class="response-error">
          <div class="error-title">{{ localFailure.title }}</div>
          <p class="error-detail">{{ localFailure.message }}</p>
          <p class="hint">结果码：<code>{{ localFailure.code }}</code><template v-if="localFailure.resultStatus != null">；管理接口 HTTP {{ localFailure.resultStatus }}</template></p>
        </div>
        <div v-else-if="!result && (!sending || responseCleared) && responseEvents === null" class="response-empty">
          <EmptyState
            :icon="FileCode2"
            title="还没有响应"
            :description="COPY.empty.consoleResponse"
          />
        </div>

        <div v-else-if="result && !result.response" class="response-error">
          <div class="error-title">{{ resultInfo?.title }}</div>
          <p class="error-detail">{{ resultInfo?.message }}</p>
          <p class="hint">
            结果码：<code>{{ resultInfo?.code }}</code>；错误类别：<code>{{ result.error_kind }}</code>。
            这表示本服务没能取得完整、可评估的 HTTP 响应，
            不代表目标返回了某个错误状态码。
          </p>
        </div>

        <template v-if="result?.response">
          <div v-if="result.response.body_truncated" class="truncated-note">
            {{ result.response.sse ? '仅显示已观察到的 SSE 内容。' : '响应体已截断展示（显示前 1,000,000 字符）。' }}
          </div>
          <div v-if="blockedRedirect" class="redirect-blocked">
            <div class="redirect-head">
              <ArrowUpRight :size="12" />
              目标返回 <strong>{{ describeRedirect(blockedRedirect.status, blockedRedirect.reason) }}</strong>，默认不跟随跳转
            </div>
            <div v-if="blockedRedirect.location" class="redirect-hop">
              <span class="tag tag-info">{{ blockedRedirect.status }}</span>
              <span class="hop-arrow">→</span>
              <span class="hop-url">{{ blockedRedirect.location }}</span>
            </div>
            <div class="redirect-hint">如需跟随，在「设置」中开启「跟随重定向」。跳转仍会逐跳校验目标范围。</div>
          </div>
          <div v-if="result.response.redirects.length" class="redirect-note">
            <div class="redirect-head">已跟随跳转：</div>
            <div v-for="(hop, index) in result.response.redirects" :key="index" class="redirect-hop">
              <span class="tag" :class="`tag-${statusTone(hop.status)}`">
                {{ describeRedirect(hop.status, hop.reason) }}
              </span>
              <span class="hop-arrow">→</span>
              <span class="hop-url">{{ hop.url }}</span>
              <span v-if="hop.cross_origin" class="tag tag-warning">跨源 · 已剥离凭据</span>
            </div>
            <div class="redirect-hop">
              <span class="tag" :class="`tag-${statusTone(result.response.status)}`">
                {{ describeRedirect(result.response.status, result.response.reason) }}
              </span>
              <span class="hop-final">最终响应</span>
            </div>
          </div>
          <pre v-if="responseEvents === null" class="raw-response">{{ responseBodyText || '（空响应体）' }}</pre>
        </template>
      </div>
      <section class="response-headers" aria-label="响应头">
        <div class="mini-label">响应头</div>
        <div class="response-header-list scroll-y">
          <p v-if="!responseHeaders.length" class="hint">{{ sending && !responseCleared ? '等待响应头…' : '暂无响应头。' }}</p>
          <div v-for="([name, values]) in responseHeaders" :key="name" class="header-line">
            <span class="header-name">{{ name }}</span>
            <span class="header-value">{{ values.join(', ') }}</span>
          </div>
        </div>
      </section>
    </div>
  </div>
</template>

<style scoped>
.panel-title {
  display: flex;
  align-items: center;
  gap: 7px;
  margin: 0;
  font-size: 14px;
  font-weight: 650;
}

.panel-title svg { color: var(--text-tertiary); }

.response {
  display: flex;
  flex-direction: column;
  height: 100%;
  min-height: 0;
  /* 不再画上边框：与请求区同底色，靠分隔条的手柄提示可调，避免双层浅灰线。 */
  background: var(--bg-surface);
}

.response-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 6px 12px;
  padding: 10px 16px;
  border-bottom: 1px solid var(--border-subtle);
  border-top: 1px solid var(--border-subtle);
  background: var(--bg-rail);
  flex: none;
}

.response-head .panel-title { flex: none; }

.response-stats {
  display: flex;
  align-items: center;
  justify-content: flex-end;
  flex-wrap: wrap;
  gap: 6px;
  min-width: 0;
  min-height: 28px;
}

.response-stats > .btn,
.response-stats > .tag {
  flex: none;
  white-space: nowrap;
}

.response-stats > :deep(*) {
  flex: none;
  white-space: nowrap;
}

.assertion-summary {
  padding: 8px 10px;
  border-radius: var(--radius-sm);
  border: 1px solid var(--border-subtle);
  background: var(--bg-surface);
}

.assertion-checks {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}

.response-empty {
  display: grid;
  align-items: center;
  flex: 1;
}

.response-empty :deep(.empty-icon) {
  margin-bottom: 5px;
  border: 1.6px solid var(--ink-stroke);
  border-radius: var(--radius-ink-md);
  background: var(--bg-rail);
  box-shadow: none;
}

.response-error {
  padding: 20px 16px;
}

.error-title {
  font-size: 13px;
  font-weight: 650;
  color: var(--danger);
}

.error-detail {
  margin: 6px 0 8px;
  font-size: 12px;
  color: var(--text-secondary);
  font-family: var(--font-mono);
  word-break: break-word;
}

.response-content {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.sse-event + .sse-event { border-top: 1px solid var(--border-subtle); }
.sse-event pre, .raw-response { font-family: var(--font-mono); white-space: pre-wrap; overflow-wrap: anywhere; }
.sse-event pre { margin: 4px 0 8px; }
.raw-response { margin: 0; }

.truncated-note,
.redirect-note {
  padding: 6px 10px;
  border-radius: var(--radius-sm);
  background: var(--warning-soft);
  color: var(--warning);
  font-size: 11.5px;
}

.redirect-note {
  background: var(--info-soft);
  color: var(--info);
  display: flex;
  flex-direction: column;
  align-items: stretch;
  gap: 4px;
}

/* 未跟随的 3xx：独立提示，说明跳转被刻意拦下而不是失败。 */
.redirect-blocked {
  padding: 8px 10px;
  border-radius: var(--radius-sm);
  background: var(--info-soft);
  color: var(--info);
  font-size: 11.5px;
  display: flex;
  flex-direction: column;
  gap: 5px;
  border-left: 2px solid var(--info);
}

.redirect-head {
  display: flex;
  align-items: center;
  gap: 5px;
  font-weight: 600;
}

.redirect-hint {
  color: var(--text-tertiary);
  font-size: 11px;
}

.redirect-hop {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
  font-size: 11.5px;
}

.hop-arrow {
  font-family: var(--font-mono);
  color: var(--text-tertiary);
}

.hop-url {
  font-family: var(--font-mono);
  color: var(--text-secondary);
  word-break: break-all;
}

.hop-final {
  color: var(--text-tertiary);
  font-size: 11px;
}

.response-split {
  display: grid;
  grid-template-columns: minmax(0, 1fr) 290px;
  grid-template-rows: minmax(0, 1fr);
  padding: 12px 20px 16px;
  gap: 12px;
  flex: 1;
  min-height: 0;
}

.code-block {
  margin: 0;
  padding: 11px 12px;
  border-radius: var(--radius-md);
  background: var(--bg-sunken);
  border: 1px solid var(--border-subtle);
  font-size: 11.5px;
  line-height: 1.65;
  white-space: pre-wrap;
  word-break: break-word;
  overflow: auto;
}

.response-headers {
  display: flex;
  flex-direction: column;
  min-height: 0;
  min-width: 0;
  padding: 2px 0;
}

.response-header-list { min-height: 0; overflow: auto; }
.response-header-list .hint { margin: 0; }

.mini-label {
  font-size: 10.5px;
  font-weight: 600;
  letter-spacing: 0.06em;
  text-transform: uppercase;
  color: var(--text-tertiary);
  margin-bottom: 6px;
}

.header-line {
  display: flex;
  flex-direction: column;
  gap: 1px;
  padding: 5px 0;
  border-bottom: 1px solid var(--border-subtle);
  font-size: 11px;
}

.header-name {
  font-family: var(--font-mono);
  font-weight: 600;
  color: var(--text-secondary);
}

.header-value {
  font-family: var(--font-mono);
  color: var(--text-tertiary);
  word-break: break-all;
}

@media (max-width: 1180px) {
  .response-split {
    grid-template-columns: minmax(0, 1fr);
    grid-template-rows: minmax(0, 1fr) minmax(54px, 30%);
  }
}

@media (max-width: 680px) {
  .response-head, .response-split {
    padding-inline: 12px;
  }
  .panel-title { white-space: nowrap; }
}
</style>
