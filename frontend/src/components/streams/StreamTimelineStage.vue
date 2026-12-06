<script setup lang="ts">
/** 长连接右侧会话与时间线舞台：展示连接状态、AI 套件面板、筛选工具栏、可折叠事件帧列表与底部统计栏。 */

import { nextTick, onBeforeUnmount, ref, watch } from 'vue'
import {
  ArrowDownToLine,
  ArrowUpFromLine,
  Cable,
  Check,
  ChevronDown,
  ChevronRight,
  ChevronsDownUp,
  ChevronsUpDown,
  CircleStop,
  Copy,
  MessageSquareText,
  Radio,
  RotateCcw,
} from 'lucide-vue-next'
import CopyButton from '@/components/CopyButton.vue'
import EmptyState from '@/components/EmptyState.vue'
import LazyStatusSvg from '@/components/LazyStatusSvg.vue'
import ResponseDetails from '@/components/ResponseDetails.vue'
import StreamSuitePanel from '@/components/streams/StreamSuitePanel.vue'
import type { StreamEvent, StreamSession, StreamSubCaseSummary, StreamSuiteStatus } from '@/api/types'
import { copyTextToClipboard } from '@/lib/clipboard'
import { describeStopReason, formatBytes, formatDuration, formatRelative } from '@/lib/format'
import { presentResult, resultCodeLabel } from '@/lib/results'
import {
  eventBody,
  eventJsonTypeBadge,
  eventLabel,
  eventPreview,
  eventTone,
  isEventExpandable,
  isEventLifecycle,
  type StreamFilter,
  type StreamStatusTone,
  type StreamSubCaseTone,
} from '@/lib/streamTimeline'
import type { StreamReadonlyReplayMeta } from '@/stores/streamWorkbench'

const props = defineProps<{
  session: StreamSession | null
  events: StreamEvent[]
  filteredEvents: StreamEvent[]
  cursor: number
  filter: StreamFilter
  autoScroll: boolean
  collapsedSet: Set<number>
  allFilteredCollapsed: boolean
  timelineExportText: string | (() => string)
  statusTone: StreamStatusTone
  statusLabel: string
  isLive: boolean
  isSuiteRunning: boolean
  isReadOnlyReplay: boolean
  readonlyReplay: StreamReadonlyReplayMeta | null
  suiteStatus: StreamSuiteStatus | null
  showSuitePanel: boolean
  suiteSummaryText: string | null
  subCases: StreamSubCaseSummary[]
  subCasesHistoryId: string | null
  activeHistoryId: string | null
  connecting: boolean
  cancellingSuite: boolean
  restoringHistory: boolean
  canRetest: boolean
  loadResponseDetails: (signal: AbortSignal) => Promise<{ request: unknown; response: unknown }>
}>()

const emit = defineEmits<{
  'update:filter': [value: StreamFilter]
  'update:autoScroll': [value: boolean]
  'toggle-event': [sequence: number]
  'toggle-all-events': []
  'clear-timeline': []
  'cancel-suite': []
  retest: []
  'inspect-case': [
    historyId: string,
    caseId: string,
    meta: { round: number; label: string; status: string; tone: StreamSubCaseTone },
  ]
  'explain-session': []
  'explain-event': [event: StreamEvent]
  'explain-subcase': [item: StreamSubCaseSummary]
}>()

const logRef = ref<HTMLElement | null>(null)
const copiedSeq = ref<number | null>(null)
let copiedTimer: number | undefined

function isEventCollapsed(sequence: number): boolean {
  return props.collapsedSet.has(sequence)
}

/** 复制单条时间线事件报文至系统剪贴板并短暂展示已复制反馈。 */
async function copyEventPayload(event: StreamEvent): Promise<void> {
  const value = event.data ? eventBody(event) : ''
  if (!value) return
  await copyTextToClipboard(value)
  copiedSeq.value = event.sequence
  if (typeof window !== 'undefined') {
    window.clearTimeout(copiedTimer)
    copiedTimer = window.setTimeout(() => {
      copiedSeq.value = null
    }, 1500)
  }
}

onBeforeUnmount(() => {
  if (typeof window !== 'undefined') {
    window.clearTimeout(copiedTimer)
  }
})

/** 新事件到达且 autoScroll 开关开启时，等待 DOM 更新后滚动到底部；不检测用户滚动位置。 */
watch(
  () => props.events.length,
  async () => {
    if (!props.autoScroll) return
    await nextTick()
    const element = logRef.value
    if (element) element.scrollTop = element.scrollHeight
  },
)
</script>

<template>
  <section class="lc-stage">
    <div class="stage-head">
      <div class="stage-title">
        <LazyStatusSvg
          v-if="isLive || isSuiteRunning || connecting"
          :variant="isSuiteRunning ? 'testing' : 'running'"
          :size="14"
        />
        <span v-else class="stage-dot" :class="`dot-${statusTone}`" />
        <span>{{ statusLabel }}</span>
        <span v-if="session || isSuiteRunning" class="tag">WebSocket</span>
        <span v-if="isReadOnlyReplay && readonlyReplay" class="tag tag-info">
          只读回放 · 第 {{ readonlyReplay.round }} 轮
        </span>
        <span v-else-if="suiteStatus?.badge || session?.badge || session?.source === 'ai'" class="tag tag-info">
          {{ suiteStatus?.badge || session?.badge || 'AI 测试' }}
        </span>
        <span v-if="session?.subprotocol" class="tag tag-info">子协议 {{ session.subprotocol }}</span>
      </div>
      <div v-if="session || isSuiteRunning" class="stage-stats">
        <template v-if="session">
          <span class="stat stat-in"><ArrowDownToLine :size="12" />{{ session.event_count }} 事件</span>
          <span class="stat stat-out"><ArrowUpFromLine :size="12" />{{ session.sent_count }} 发送</span>
          <span class="stat">{{ formatBytes(session.byte_count) }}</span>
          <span v-if="session.truncated_count" class="stat stat-warn">
            {{ session.truncated_count }} 条截断
          </span>
          <span class="stat">{{ describeStopReason(session.stop_reason) }}</span>
          <CopyButton v-if="session" :text="session.url" label="复制地址" />
          <button
            type="button"
            class="btn btn-ghost btn-sm"
            data-testid="btn-ws-explain-session"
            title="让 Agent 结合收发时间线解释当前 WebSocket 会话"
            @click="emit('explain-session')"
          >
            <MessageSquareText :size="12" aria-hidden="true" />
            <span>让 Agent 解释</span>
          </button>
        </template>
        <button
          v-if="isSuiteRunning"
          type="button"
          class="btn btn-danger btn-sm"
          :disabled="cancellingSuite"
          @click="emit('cancel-suite')"
        >
          <CircleStop :size="12" />
          {{ cancellingSuite ? '停止中' : '停止 AI 测试' }}
        </button>
        <button
          v-else-if="canRetest"
          type="button"
          class="btn btn-ghost btn-sm"
          @click="emit('retest')"
        >
          <RotateCcw :size="12" />
          再次测试
        </button>
      </div>
    </div>

    <StreamSuitePanel
      v-if="showSuitePanel"
      :suite-status="suiteStatus"
      :session="session"
      :suite-summary-text="suiteSummaryText"
      :sub-cases="subCases"
      :sub-cases-history-id="subCasesHistoryId"
      :active-history-id="activeHistoryId"
      :readonly-case-id="readonlyReplay?.caseId ?? null"
      @inspect-case="(hId, cId, meta) => emit('inspect-case', hId, cId, meta)"
      @explain-case="emit('explain-subcase', $event)"
    />

    <div v-if="session?.error_kind" class="stage-error">
      <strong>{{ presentResult(session).title }}<template v-if="resultCodeLabel(presentResult(session).resultStatus)"> · {{ resultCodeLabel(presentResult(session).resultStatus) }}</template></strong>
      <span>{{ presentResult(session).message }}</span>
    </div>

    <div class="timeline-toolbar">
      <div class="filter-group">
        <button
          v-for="item in [
            { key: 'all', label: '全部' },
            { key: 'in', label: '接收' },
            { key: 'out', label: '发送' },
          ]"
          :key="item.key"
          class="filter-chip"
          :class="[`filter-chip-${item.key}`, { 'filter-chip-active': filter === item.key }]"
          @click="emit('update:filter', item.key as StreamFilter)"
        >
          {{ item.label }}
        </button>
      </div>
      <div class="toolbar-fill" />
      <label class="auto-scroll">
        <input
          :checked="autoScroll"
          type="checkbox"
          class="switch"
          @change="emit('update:autoScroll', ($event.target as HTMLInputElement).checked)"
        />
        自动滚动
      </label>
      <button
        v-if="filteredEvents.length"
        type="button"
        class="btn btn-ghost btn-sm"
        :title="allFilteredCollapsed ? '展开当前列表中的所有收发记录' : '折叠当前列表中的所有收发记录'"
        @click="emit('toggle-all-events')"
      >
        <ChevronsUpDown v-if="allFilteredCollapsed" :size="13" />
        <ChevronsDownUp v-else :size="13" />
        {{ allFilteredCollapsed ? '全部展开' : '全部折叠' }}
      </button>
      <CopyButton
        v-if="events.length"
        :text="timelineExportText"
        label="导出时间线"
      />
      <ResponseDetails
        :key="session?.id"
        :load="loadResponseDetails"
        :disabled="!session || connecting || restoringHistory"
        note="包含已记录的握手参数与收发事件。连接进行中时，详情显示打开时已收到的事件。"
      />
      <button
        type="button"
        class="btn btn-ghost btn-sm"
        title="清除当前时间线显示"
        :disabled="!events.length && !session?.finished"
        @click="emit('clear-timeline')"
      >
        清除
      </button>
    </div>

    <div ref="logRef" class="timeline scroll-y">
      <div v-if="!session" class="timeline-empty">
        <EmptyState
          :icon="Cable"
          title="开始 WebSocket 调试"
          description="记录每一帧、关闭码与协商到的子协议。收尾原因会区分目标主动关闭和本服务按上限停止。"
        />
      </div>
      <div v-else-if="!filteredEvents.length" class="timeline-empty">
        <EmptyState
          :icon="Radio"
          :title="isLive ? '等待目标推送…' : subCases.length ? '请选择上方子用例查看事件流' : '没有符合筛选的事件'"
          :description="isLive ? '连接已建立，目标还没有发来数据。' : subCases.length ? '点击上方子用例标签或右侧 AI 助手中的用例链接即可只读回放完整收发事件。' : '可以切换筛选条件，或检查结束原因。'"
        />
      </div>
      <article
        v-for="event in filteredEvents"
        :key="event.sequence"
        class="event"
        :class="[
          `event-${event.direction}`,
          `event-tone-${eventTone(event)}`,
          {
            'event-lifecycle': isEventLifecycle(event),
            'event-static': !isEventExpandable(event),
            'event-collapsed': isEventExpandable(event) && isEventCollapsed(event.sequence),
          },
        ]"
      >
        <div class="event-head-wrap">
          <button
            v-if="isEventExpandable(event)"
            type="button"
            class="event-head"
            :aria-expanded="!isEventCollapsed(event.sequence)"
            :title="isEventCollapsed(event.sequence) ? '点击展开此条内容' : '点击折叠此条内容'"
            @click="emit('toggle-event', event.sequence)"
          >
            <span class="event-chevron" aria-hidden="true">
              <ChevronRight v-if="isEventCollapsed(event.sequence)" :size="13" />
              <ChevronDown v-else :size="13" />
            </span>
            <span class="event-seq">#{{ event.sequence }}</span>
            <span class="event-dir" :class="`dir-${event.direction}`">
              <ArrowDownToLine v-if="event.direction === 'in'" :size="10" />
              <ArrowUpFromLine v-else :size="10" />
              {{ event.direction === 'in' ? '收' : '发' }}
            </span>
            <span class="event-kind" :class="`kind-${eventTone(event)}`">{{ eventLabel(event) }}</span>
            <span v-if="eventJsonTypeBadge(event)" class="event-type-tag mono">{{ eventJsonTypeBadge(event) }}</span>
            <span v-if="isEventCollapsed(event.sequence) && event.data" class="event-preview">{{ eventPreview(event) }}</span>
            <span class="event-fill" />
            <span class="event-size">{{ formatBytes(event.data_bytes) }}</span>
            <span class="event-time">+{{ formatDuration(event.elapsed_ms) }}</span>
          </button>
          <div v-else class="event-head event-head-static">
            <span class="event-seq">#{{ event.sequence }}</span>
            <span class="event-dir" :class="`dir-${event.direction}`">
              <ArrowDownToLine v-if="event.direction === 'in'" :size="10" />
              <ArrowUpFromLine v-else :size="10" />
              {{ event.direction === 'in' ? '收' : '发' }}
            </span>
            <span class="event-kind" :class="`kind-${eventTone(event)}`">{{ eventLabel(event) }}</span>
            <span class="event-fill" />
            <span v-if="event.data_bytes > 0" class="event-size">{{ formatBytes(event.data_bytes) }}</span>
            <span class="event-time">+{{ formatDuration(event.elapsed_ms) }}</span>
          </div>
          <button
            v-if="event.data"
            type="button"
            class="event-copy-btn"
            :class="{ 'is-copied': copiedSeq === event.sequence }"
            data-testid="btn-ws-copy-event"
            :title="copiedSeq === event.sequence ? '已复制' : '复制此条消息内容'"
            @click.stop="copyEventPayload(event)"
          >
            <Check v-if="copiedSeq === event.sequence" :size="11" aria-hidden="true" />
            <Copy v-else :size="11" aria-hidden="true" />
          </button>
          <button
            type="button"
            class="event-explain-btn"
            data-testid="btn-ws-explain-event"
            title="让 Agent 解释此条 WebSocket 事件"
            @click.stop="emit('explain-event', event)"
          >
            <MessageSquareText :size="11" aria-hidden="true" />
            <span>Agent</span>
          </button>
        </div>
        <div v-if="isEventExpandable(event) && !isEventCollapsed(event.sequence)" class="event-content">
          <pre v-if="event.data" class="event-body">{{ eventBody(event) }}</pre>
          <div v-if="event.truncated" class="event-truncated">该条事件已截断（保留前 64KiB）</div>
        </div>
      </article>
    </div>

    <footer v-if="session" class="stage-foot">
      <span>会话 {{ session.id.slice(0, 8) }}</span>
      <span v-if="session.http_status">HTTP {{ session.http_status }}</span>
      <span v-if="session.content_type" class="truncate">{{ session.content_type }}</span>
      <span v-if="session.close_code != null">关闭码 {{ session.close_code }}</span>
      <span v-if="session.opened_at">建立于 {{ formatRelative(session.opened_at) }}</span>
      <span class="foot-fill" />
      <span>{{ cursor }} / {{ session.event_count }} 已加载</span>
    </footer>
  </section>
</template>

<style scoped>
.lc-stage {
  display: flex;
  flex-direction: column;
  flex: 1;
  min-width: 0;
  min-height: 0;
  /* 与其他测试页保持一致的主题表面。 */
  background: var(--bg-surface);
}

.stage-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding: 11px 16px;
  background: var(--panel-header-gradient);
  border-bottom: 1px solid var(--border-subtle);
  flex: none;
  flex-wrap: wrap;
}

.stage-title {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 12.5px;
  font-weight: 600;
  flex-wrap: wrap;
}

.stage-dot {
  width: 7px;
  height: 7px;
  border-radius: 50%;
}

.dot-success {
  background: var(--success);
  animation: pulse 1.8s ease-in-out infinite;
}

.dot-info {
  background: var(--info);
  animation: pulse 1.8s ease-in-out infinite;
}

.dot-danger {
  background: var(--danger);
}

.dot-neutral {
  background: var(--border-strong);
}

@keyframes pulse {
  0%, 100% { opacity: 1; }
  50% { opacity: 0.45; }
}

.stage-stats {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 11px;
  color: var(--text-tertiary);
  flex-wrap: wrap;
}

.stat {
  display: inline-flex;
  align-items: center;
  gap: 3px;
}

.stat-in {
  color: var(--success);
  font-weight: 600;
}

.stat-out {
  color: var(--accent);
  font-weight: 600;
}

.stat-warn {
  color: var(--warning);
}

.stage-error {
  display: flex;
  gap: 8px;
  padding: 8px 16px;
  background: var(--danger-soft);
  color: var(--danger);
  font-size: 11.5px;
  flex: none;
}

.stage-error strong {
  font-family: var(--font-mono);
}

.timeline-toolbar {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px 9px;
  padding: 8px 16px;
  flex: none;
}

.timeline-toolbar > .btn,
.timeline-toolbar > .auto-scroll {
  flex: none;
  white-space: nowrap;
}

.filter-group {
  display: flex;
  gap: 2px;
  padding: 2px;
  border-radius: var(--radius-sm);
  border: 1px solid var(--border-subtle);
  background: var(--bg-subtle);
}

.filter-chip {
  height: 22px;
  padding: 0 9px;
  border: 0;
  border-radius: 5px;
  background: transparent;
  color: var(--text-secondary);
  font-size: 11.5px;
}

.filter-chip-active {
  background: var(--bg-surface);
  border: 1.3px solid var(--ink-stroke);
  color: var(--text-primary);
  font-weight: 650;
  box-shadow: none;
}

.filter-chip-in.filter-chip-active {
  background: var(--success-soft);
  color: var(--success);
}

.filter-chip-out.filter-chip-active {
  background: var(--accent-soft);
  color: var(--accent);
}

.toolbar-fill {
  flex: 1;
}

.auto-scroll {
  display: flex;
  align-items: center;
  gap: 5px;
  font-size: 11.5px;
  color: var(--text-secondary);
}

.switch {
  width: 14px;
  height: 14px;
  accent-color: var(--accent);
}

.timeline {
  flex: 1;
  min-height: 0;
  padding: 4px 12px 14px;
  display: flex;
  flex-direction: column;
  gap: 5px;
  overflow-y: auto;
}

.timeline-empty {
  display: grid;
  place-items: center;
  flex: 1;
}

.event {
  flex: none;
  border: 1px solid var(--border-subtle);
  border-left-width: 3px;
  border-radius: 7px;
  background: var(--bg-surface);
  box-shadow: none;
  overflow: hidden;
  transition: border-color var(--motion-fast), background var(--motion-fast);
}

.event-static {
  border-radius: 6px;
}

.event-tone-in {
  border-color: var(--success-border);
  border-left-color: var(--success);
  background: color-mix(in srgb, var(--success-soft) 45%, var(--bg-surface));
}

.event-tone-out {
  border-color: var(--accent-border);
  border-left-color: var(--accent);
  background: color-mix(in srgb, var(--accent-soft) 48%, var(--bg-surface));
}

.event-tone-open {
  border-color: var(--info-border);
  border-left-color: var(--info);
  background: color-mix(in srgb, var(--info-soft) 55%, var(--bg-surface));
}

.event-tone-close {
  border-color: var(--warning-border);
  border-left-color: var(--warning);
  background: color-mix(in srgb, var(--warning-soft) 55%, var(--bg-surface));
}

.event-tone-error {
  border-color: var(--danger-border);
  border-left-color: var(--danger);
  background: color-mix(in srgb, var(--danger-soft) 62%, var(--bg-surface));
}

.event-tone-comment {
  border-color: var(--border-default);
  border-left-color: var(--text-tertiary);
  background: var(--bg-subtle);
}

.event-head-wrap {
  display: flex;
  align-items: center;
  width: 100%;
}

.event-head-wrap .event-head {
  flex: 1;
  min-width: 0;
}

.event-copy-btn,
.event-explain-btn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 3px;
  height: 22px;
  padding: 0 6px;
  border: 1px solid transparent;
  border-radius: 5px;
  background: transparent;
  color: var(--text-tertiary);
  font-size: 10.5px;
  cursor: pointer;
  opacity: 0.6;
  flex: none;
}

.event-explain-btn {
  margin-right: 5px;
}

.event-copy-btn.is-copied {
  opacity: 1;
  color: var(--success);
  border-color: var(--success-border);
  background: var(--success-soft);
}

.event:hover .event-copy-btn,
.event-copy-btn:focus-visible,
.event:hover .event-explain-btn,
.event-explain-btn:focus-visible {
  opacity: 1;
  border-color: var(--border-subtle);
  background: var(--bg-surface);
  color: var(--accent);
}

.event-head {
  display: flex;
  align-items: center;
  gap: 6px;
  width: 100%;
  min-height: 28px;
  border: 0;
  padding: 4px 8px;
  background: transparent;
  font-size: 11.5px;
  color: var(--text-tertiary);
  text-align: left;
  cursor: pointer;
  transition: background var(--motion-fast);
}

.event-head-static {
  min-height: 24px;
  padding: 3px 8px;
  cursor: default;
}

.event-type-tag {
  flex: none;
  padding: 0 5px;
  border-radius: 4px;
  border: 1px solid var(--border-subtle);
  background: var(--bg-surface);
  color: var(--text-secondary);
  font-size: 10px;
  line-height: 1.5;
}

.event-tone-in .event-head-wrap {
  background: color-mix(in srgb, var(--success-soft) 88%, var(--bg-surface));
}

.event-tone-in .event-head:hover {
  background: color-mix(in srgb, var(--success-soft) 100%, var(--bg-hover));
}

.event-tone-out .event-head-wrap {
  background: color-mix(in srgb, var(--accent-soft) 90%, var(--bg-surface));
}

.event-tone-out .event-head:hover {
  background: color-mix(in srgb, var(--accent-soft) 100%, var(--bg-hover));
}

.event-tone-open .event-head-wrap {
  background: color-mix(in srgb, var(--info-soft) 90%, var(--bg-surface));
}

.event-tone-open .event-head:hover {
  background: color-mix(in srgb, var(--info-soft) 100%, var(--bg-hover));
}

.event-tone-close .event-head-wrap {
  background: color-mix(in srgb, var(--warning-soft) 90%, var(--bg-surface));
}

.event-tone-close .event-head:hover {
  background: color-mix(in srgb, var(--warning-soft) 100%, var(--bg-hover));
}

.event-tone-error .event-head-wrap {
  background: color-mix(in srgb, var(--danger-soft) 92%, var(--bg-surface));
}

.event-tone-error .event-head:hover {
  background: color-mix(in srgb, var(--danger-soft) 100%, var(--bg-hover));
}

.event-chevron {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  color: var(--text-secondary);
  flex: none;
}

.event-seq {
  font-family: var(--font-mono);
  font-size: 10.5px;
  font-weight: 600;
  color: var(--text-secondary);
  flex: none;
}

.event-dir {
  display: inline-flex;
  align-items: center;
  gap: 3px;
  padding: 1px 7px;
  border-radius: 999px;
  font-size: 10.5px;
  font-weight: 700;
  flex: none;
}

.dir-in {
  background: var(--success-soft);
  border: 1px solid var(--success-border);
  color: var(--success);
}

.dir-out {
  background: var(--accent-soft);
  border: 1px solid var(--accent-border);
  color: var(--accent);
}

.event-kind {
  font-weight: 600;
  color: var(--text-primary);
  flex: none;
}

.kind-open { color: var(--info); }
.kind-close { color: var(--warning); }
.kind-error { color: var(--danger); }

.event-preview {
  min-width: 0;
  flex: 1 1 auto;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-family: var(--font-mono);
  font-size: 11px;
  color: var(--text-secondary);
  padding-left: 4px;
}

.event-fill {
  flex: 1;
}

.event-collapsed .event-fill {
  flex: 0 1 auto;
}

.event-size,
.event-time {
  font-family: var(--font-mono);
  font-size: 10.5px;
  padding: 1px 5px;
  border-radius: 4px;
  background: color-mix(in srgb, var(--bg-surface) 75%, transparent);
  color: var(--text-secondary);
  flex: none;
}

.event-content {
  border-top: 1px solid var(--border-subtle);
  background: color-mix(in srgb, var(--bg-surface) 92%, transparent);
}

.event-tone-in .event-content {
  border-top-color: color-mix(in srgb, var(--success-border) 65%, transparent);
}

.event-tone-out .event-content {
  border-top-color: color-mix(in srgb, var(--accent-border) 65%, transparent);
}

.event-tone-open .event-content {
  border-top-color: color-mix(in srgb, var(--info-border) 65%, transparent);
}

.event-tone-close .event-content {
  border-top-color: color-mix(in srgb, var(--warning-border) 65%, transparent);
}

.event-tone-error .event-content {
  border-top-color: color-mix(in srgb, var(--danger-border) 65%, transparent);
}

.event-body {
  margin: 0;
  padding: 6px 10px;
  max-height: 220px;
  overflow: auto;
  font-size: 11.5px;
  line-height: 1.48;
  white-space: pre-wrap;
  word-break: break-word;
  color: var(--text-primary);
}

.event-truncated {
  padding: 5px 11px;
  background: var(--warning-soft);
  color: var(--warning);
  font-size: 10.5px;
}

.stage-foot {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 4px 12px;
  flex: none;
  min-height: 30px;
  padding: 4px 16px;
  border-top: 1px solid var(--border-subtle);
  background: var(--bg-surface);
  font-size: 10.5px;
  color: var(--text-tertiary);
  font-family: var(--font-mono);
}

.foot-fill {
  flex: 1;
}
</style>
