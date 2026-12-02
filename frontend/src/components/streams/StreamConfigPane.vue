<script setup lang="ts">
/** 长连接左侧配置面板：承载只读回放提示、地址与示例、双向消息输入、折叠式请求头/子协议/设置及启停操作。 */

import { CircleStop, Loader2, Lock, Play, RotateCcw, Send } from 'lucide-vue-next'
import TestSettingsFields from '@/components/TestSettingsFields.vue'
import UrlInput from '@/components/UrlInput.vue'
import type { HeaderRow } from '@/composables/useHeaderRows'
import type { StreamFormState } from '@/composables/useStreamHistoryReplay'
import {
  STREAM_SAMPLES,
  subCaseStatusLabel,
  type StreamSample,
} from '@/lib/streamTimeline'
import type { StreamReadonlyReplayMeta } from '@/stores/streamWorkbench'

defineProps<{
  form: StreamFormState
  urlPrefix: string
  headerRows: HeaderRow[]
  headerCount: number
  subprotocolList: string[]
  messageDraft: string
  outgoing: string
  isLive: boolean
  isSuiteRunning: boolean
  isReadOnlyReplay: boolean
  readonlyReplay: StreamReadonlyReplayMeta | null
  connecting: boolean
  stopping: boolean
  cancellingSuite: boolean
  sendingMessage: boolean
  restoringHistory: boolean
  canRetest: boolean
}>()

const emit = defineEmits<{
  'update:url': [value: string]
  'update:urlPrefix': [value: string]
  'update:subprotocols': [value: string]
  'update:messageDraft': [value: string]
  'update-header': [index: number, field: 'name' | 'value', value: string]
  'add-header': []
  'remove-header': [index: number]
  'apply-sample': [sample: StreamSample]
  start: []
  stop: []
  'cancel-suite': []
  'send-message': []
  retest: []
}>()
</script>

<template>
  <aside class="lc-config scroll-y">
    <div class="config-head">
      <h2 class="config-title">WebSocket 调试</h2>
      <p class="config-sub">WebSocket 双向连接调试</p>
    </div>

    <div v-if="isReadOnlyReplay && readonlyReplay" class="readonly-banner" role="status">
      <div class="readonly-banner-top">
        <span class="readonly-badge">
          <Lock :size="12" aria-hidden="true" />
          只读回放
        </span>
        <span class="readonly-round">第 {{ readonlyReplay.round }} 轮</span>
        <span class="readonly-status">{{ subCaseStatusLabel(readonlyReplay.status) }}</span>
      </div>
      <p class="readonly-label" :title="readonlyReplay.label">{{ readonlyReplay.label }}</p>
      <ul v-if="readonlyReplay.notes?.length" class="readonly-notes">
        <li v-for="(note, idx) in readonlyReplay.notes" :key="idx">{{ note }}</li>
      </ul>
      <p class="readonly-hint">正在查看 AI 子用例执行快照，所有连接参数已锁定，不可编辑。</p>
      <button type="button" class="btn btn-accent btn-sm retest-btn" @click="emit('retest')">
        <RotateCcw :size="13" aria-hidden="true" />
        再次测试
      </button>
    </div>

    <div class="field">
      <span class="field-label">地址</span>
      <UrlInput
        :address="form.url"
        :model-value="urlPrefix"
        websocket
        label="长连接地址"
        placeholder="ws://127.0.0.1:9001/ws"
        :disabled="isReadOnlyReplay"
        @update:address="emit('update:url', $event)"
        @update:model-value="emit('update:urlPrefix', $event)"
        @submit="emit('start')"
      />
    </div>

    <div class="samples">
      <span class="samples-label">示例</span>
      <button
        v-for="sample in STREAM_SAMPLES"
        :key="sample.label"
        type="button"
        class="sample-chip"
        :disabled="isReadOnlyReplay"
        @click="emit('apply-sample', sample)"
      >
        {{ sample.label }}
      </button>
    </div>

    <div class="field message-composer">
      <div class="message-head">
        <span class="field-label">{{ isLive ? '发送消息（双向实时互通）' : '输入内容（连接后自动发送，每行一条）' }}</span>
        <span class="composer-mode" :class="{ 'composer-mode-live': isLive, 'composer-mode-locked': isReadOnlyReplay }">
          {{ isReadOnlyReplay ? '只读回放 · 已锁定' : isLive ? '已连接 · 实时发送' : '未连接 · 自动发送' }}
        </span>
      </div>
      <textarea
        :value="messageDraft"
        class="textarea mono"
        rows="3"
        spellcheck="false"
        :disabled="isReadOnlyReplay"
        :readonly="isReadOnlyReplay"
        :placeholder="isLive ? '输入要发送的文本或 JSON，点击「发送」或按 Ctrl+Enter 实时发送…' : '{&quot;type&quot;:&quot;subscribe&quot;}'"
        @input="emit('update:messageDraft', ($event.target as HTMLTextAreaElement).value)"
        @keydown.ctrl.enter.prevent="!isReadOnlyReplay && isLive && emit('send-message')"
        @keydown.meta.enter.prevent="!isReadOnlyReplay && isLive && emit('send-message')"
      />
      <div class="composer-foot">
        <span class="composer-hint">
          {{
            isReadOnlyReplay
              ? '只读回放模式下不可编辑或发送消息，点击「再次测试」解锁参数并开始新测试。'
              : isLive
                ? 'Ctrl+Enter 快捷发送，实时收发记录见右侧时间线。'
                : '点击下方「开始连接」建立会话后，可在此直接点击发送实时消息。'
          }}
        </span>
        <button
          type="button"
          class="btn btn-sm composer-send-btn"
          :class="{ 'btn-accent': isLive && !isReadOnlyReplay }"
          :disabled="isReadOnlyReplay || !isLive || sendingMessage || !outgoing.trim()"
          :title="isReadOnlyReplay ? '只读回放模式下不可发送消息' : isLive ? '向当前 WebSocket 会话实时发送消息' : '建立连接后可实时发送消息'"
          @click="emit('send-message')"
        >
          <Loader2 v-if="sendingMessage" :size="13" class="spinning" />
          <Send v-else :size="13" />
          {{ sendingMessage ? '发送中' : '发送' }}
        </button>
      </div>
    </div>

    <details class="connection-section">
      <summary class="section-summary">
        <span class="section-title">请求头</span>
        <span v-if="headerCount" class="section-badge">{{ headerCount }}</span>
      </summary>
      <div class="section-body">
        <div class="header-list">
          <div v-for="(row, index) in headerRows" :key="row.id ?? index" class="header-row">
            <input
              :value="row.name"
              class="input mono"
              placeholder="名称"
              spellcheck="false"
              :disabled="isReadOnlyReplay"
              @input="emit('update-header', index, 'name', ($event.target as HTMLInputElement).value)"
            />
            <input
              :value="row.value"
              class="input mono"
              placeholder="值"
              spellcheck="false"
              :disabled="isReadOnlyReplay"
              @input="emit('update-header', index, 'value', ($event.target as HTMLInputElement).value)"
            />
            <button
              type="button"
              class="btn btn-ghost btn-icon btn-sm"
              title="删除"
              :disabled="isReadOnlyReplay"
              @click="emit('remove-header', index)"
            >
              ×
            </button>
          </div>
        </div>
        <button type="button" class="btn btn-sm add-header-btn" :disabled="isReadOnlyReplay" @click="emit('add-header')">
          + 添加
        </button>
      </div>
    </details>

    <details class="connection-section">
      <summary class="section-summary">
        <span class="section-title">子协议（逗号分隔）</span>
        <span v-if="subprotocolList.length" class="section-badge">{{ subprotocolList.length }}</span>
      </summary>
      <div class="section-body">
        <input
          :value="form.subprotocols"
          class="input mono"
          placeholder="graphql-ws"
          :disabled="isReadOnlyReplay"
          @input="emit('update:subprotocols', ($event.target as HTMLInputElement).value)"
        />
      </div>
    </details>

    <details class="connection-settings">
      <summary>设置</summary>
      <p class="hint">连接限制和发送间隔自动保存在当前浏览器，适用于后续新建连接。</p>
      <TestSettingsFields group="websocket" :disabled="isReadOnlyReplay" />
    </details>

    <div class="actions">
      <button
        v-if="isSuiteRunning"
        type="button"
        class="btn btn-danger start-button"
        :disabled="cancellingSuite"
        @click="emit('cancel-suite')"
      >
        <Loader2 v-if="cancellingSuite" :size="14" class="spinning" />
        <CircleStop v-else :size="14" />
        {{ cancellingSuite ? '停止中' : '停止 AI 测试' }}
      </button>
      <button
        v-else-if="!isLive"
        type="button"
        class="btn btn-accent start-button"
        :disabled="isReadOnlyReplay || connecting || restoringHistory"
        @click="emit('start')"
      >
        <Loader2 v-if="connecting" :size="14" class="spinning" />
        <Play v-else :size="14" />
        {{ connecting ? '连接中' : '开始连接' }}
      </button>
      <button v-else type="button" class="btn btn-danger start-button" :disabled="stopping" @click="emit('stop')">
        <CircleStop :size="14" />
        {{ stopping ? '停止中' : '停止会话' }}
      </button>
      <button
        v-if="canRetest"
        type="button"
        class="btn btn-sm retest-action-btn"
        title="解锁参数并开启全新的测试与空白 AI 对话"
        @click="emit('retest')"
      >
        <RotateCcw :size="13" aria-hidden="true" />
        再次测试
      </button>
    </div>
  </aside>
</template>

<style scoped>
.lc-config {
  height: 100%;
  padding: 16px 16px 24px;
  border-right: 1px solid var(--border-subtle);
  background: var(--bg-surface);
  display: flex;
  flex-direction: column;
  gap: 13px;
}

.config-head {
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.config-title {
  margin: 0;
  font-size: 14px;
  font-weight: 650;
  letter-spacing: -0.01em;
}

.config-sub {
  margin: 0;
  font-size: 11.5px;
  color: var(--text-tertiary);
}

.readonly-banner {
  display: flex;
  flex-direction: column;
  gap: 6px;
  padding: 10px 11px;
  border: 1px solid var(--info-border);
  border-radius: var(--radius-md);
  background: var(--info-soft);
}

.readonly-banner-top {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}

.readonly-badge {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  padding: 1px 6px;
  border-radius: var(--radius-sm);
  background: var(--bg-surface);
  border: 1px solid var(--info-border);
  color: var(--info);
  font-size: 11px;
  font-weight: 600;
}

.readonly-round,
.readonly-status {
  font-size: 11px;
  color: var(--text-secondary);
}

.readonly-label {
  margin: 0;
  font-size: 12px;
  font-weight: 600;
  color: var(--text-primary);
  word-break: break-word;
}

.readonly-hint {
  margin: 0;
  font-size: 11px;
  color: var(--text-secondary);
  line-height: 1.45;
}

.readonly-notes {
  margin: 0;
  padding-left: 16px;
  display: flex;
  flex-direction: column;
  gap: 2px;
  font-size: 11px;
  color: var(--danger);
  line-height: 1.45;
}

.retest-btn {
  align-self: flex-start;
}

.samples {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
  margin-top: -5px;
}

.samples-label {
  font-size: 11px;
  color: var(--text-tertiary);
}

.sample-chip {
  height: 24px;
  padding: 0 8px;
  border: 1px solid var(--border-subtle);
  border-radius: var(--radius-sm);
  background: var(--bg-subtle);
  color: var(--text-secondary);
  font-size: 11.5px;
  transition: border-color var(--motion-fast), color var(--motion-fast), background var(--motion-fast);
}

.sample-chip:hover:not(:disabled) {
  border-color: var(--accent-border);
  color: var(--accent);
  background: var(--accent-soft);
}

.sample-chip:disabled {
  opacity: 0.55;
  cursor: not-allowed;
}

.message-composer {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.message-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  flex-wrap: wrap;
}

.composer-mode {
  display: inline-flex;
  align-items: center;
  height: 20px;
  padding: 0 7px;
  border-radius: 999px;
  border: 1px solid var(--border-subtle);
  background: var(--bg-subtle);
  color: var(--text-tertiary);
  font-size: 11px;
  font-weight: 500;
}

.composer-mode-live {
  border-color: var(--success-border);
  background: var(--success-soft);
  color: var(--success);
}

.composer-mode-locked {
  border-color: var(--info-border);
  background: var(--info-soft);
  color: var(--info);
}

.composer-foot {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 8px;
}

.composer-hint {
  font-size: 11px;
  color: var(--text-tertiary);
  line-height: 1.4;
}

.composer-send-btn {
  flex: none;
  min-width: 72px;
}

.header-list {
  display: flex;
  flex-direction: column;
  gap: 5px;
  margin-bottom: 5px;
}

.header-row {
  display: grid;
  grid-template-columns: 1fr 1.2fr 26px;
  gap: 5px;
}

.header-row .input {
  height: 29px;
}

.connection-section,
.connection-settings {
  border: 1px solid var(--border-subtle);
  border-radius: var(--radius-md);
  background: var(--bg-subtle);
  padding: 7px 10px;
  transition: border-color var(--motion-fast), background var(--motion-fast);
}

.connection-section:hover,
.connection-settings:hover {
  border-color: var(--border-default);
}

.connection-section[open],
.connection-settings[open] {
  background: var(--bg-surface);
  border-color: var(--border-default);
}

.connection-section summary,
.connection-settings summary {
  cursor: pointer;
  font-size: 12px;
  font-weight: 500;
  color: var(--text-secondary);
  user-select: none;
}

.connection-section[open] > summary,
.connection-settings[open] > summary {
  color: var(--text-primary);
}

.section-summary {
  display: list-item;
}

.section-title {
  margin-left: 2px;
}

.section-badge {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  min-width: 17px;
  height: 17px;
  margin-left: 6px;
  padding: 0 5px;
  border-radius: 999px;
  background: var(--accent-soft);
  border: 1px solid var(--accent-border);
  color: var(--accent);
  font-family: var(--font-mono);
  font-size: 10.5px;
  font-weight: 600;
  vertical-align: middle;
}

.section-body {
  margin-top: 8px;
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.add-header-btn {
  width: 100%;
}

.connection-settings .field {
  margin-top: 8px;
}

.actions {
  display: flex;
  flex-wrap: wrap;
  gap: 7px;
  margin-top: 2px;
}

.start-button {
  flex: 1;
  height: 34px;
}

.retest-action-btn {
  height: 34px;
  white-space: nowrap;
}
</style>
