<script setup lang="ts">
/** 接口测试请求编辑区：管理方法/地址栏、只读回放提示条、快捷示例、请求体、请求头与全局设置页签。 */

import { computed } from 'vue'
import {
  ArrowUpRight,
  Braces,
  Clock3,
  Loader2,
  Lock,
  RotateCcw,
  Send,
  Square,
  Trash2,
} from 'lucide-vue-next'
import TestSettingsFields from '@/components/TestSettingsFields.vue'
import UrlInput from '@/components/UrlInput.vue'
import type { BodyMode, ConsoleSubCase, HttpMethod } from '@/api/types'
import type { HeaderRow } from '@/composables/useHeaderRows'
import {
  CONSOLE_BODY_MODES,
  CONSOLE_METHODS,
  CONSOLE_SAMPLES,
  methodAllowsBody,
  type ConsoleBadgeMeta,
  type ConsoleRequestForm,
  type ConsoleSample,
} from '@/lib/consoleHelpers'
import { looksLikeJson } from '@/lib/format'
import type { ConsoleTab } from '@/stores/consoleWorkbench'
import type { ReadonlyReplayState } from '@/stores/workbenchRuns'

const props = defineProps<{
  form: ConsoleRequestForm
  urlPrefix: string
  headerRows: HeaderRow[]
  headerCount: number
  tab: ConsoleTab
  sending: boolean
  cancellingRun: boolean
  restoringHistory: boolean
  activeHistoryId: string | null
  activeRunId: string | null
  isReadOnlyReplay: boolean
  readonlyReplay: ReadonlyReplayState | null
  activeSubCase: ConsoleSubCase | null
  readonlyStatusBadge: ConsoleBadgeMeta | null
}>()

const emit = defineEmits<{
  'update:method': [value: HttpMethod]
  'update:url': [value: string]
  'update:urlPrefix': [value: string]
  'update:bodyMode': [value: BodyMode]
  'update:body': [value: string]
  'update:tab': [value: ConsoleTab]
  'update-header': [index: number, field: 'name' | 'value', value: string]
  'add-header': []
  'remove-header': [index: number]
  'apply-sample': [sample: ConsoleSample]
  'format-body': []
  send: []
  'stop-run': []
  retest: []
  'new-test': []
  'exit-readonly': []
}>()

const hasBody = computed(() => methodAllowsBody(props.form.method))
const bodyLooksLikeJson = computed(() => {
  if (props.form.bodyMode === 'none' || props.form.bodyMode === 'form') return false
  const trimmed = props.form.body.trimStart()
  if (!trimmed || (trimmed[0] !== '{' && trimmed[0] !== '[')) return false
  return looksLikeJson(trimmed)
})
</script>

<template>
  <section class="workbench scroll-y">
    <header class="request-head">
      <h1 class="panel-title"><ArrowUpRight :size="15" aria-hidden="true" /> 请求</h1>
      <div class="request-head-actions">
        <button
          v-if="activeHistoryId && !sending && !isReadOnlyReplay"
          type="button"
          class="btn btn-sm retest-btn"
          title="以当前请求参数开启全新测试与全新 AI 对话"
          @click="emit('retest')"
        >
          <RotateCcw :size="13" aria-hidden="true" />
          <span>再次测试</span>
        </button>
        <span class="protocol-label">HTTP</span>
      </div>
    </header>

    <div v-if="isReadOnlyReplay" class="readonly-banner" role="status" aria-label="只读回放模式">
      <div class="readonly-banner-main">
        <Lock :size="14" class="readonly-icon" aria-hidden="true" />
        <div class="readonly-banner-text">
          <div class="readonly-banner-title">
            <span>只读回放</span>
            <span class="tag tag-info">第 {{ readonlyReplay?.round ?? 1 }} 轮</span>
            <span class="readonly-case-label">{{ readonlyReplay?.label || activeSubCase?.label }}</span>
            <span v-if="readonlyStatusBadge" class="tag" :class="`tag-${readonlyStatusBadge.tone}`">
              {{ readonlyStatusBadge.label }}
            </span>
          </div>
          <p class="hint readonly-banner-hint">当前正在查看 AI 测试子用例快照，请求参数已锁定。</p>
        </div>
      </div>
      <div class="readonly-banner-actions">
        <button type="button" class="btn btn-accent btn-sm" @click="emit('retest')">
          <RotateCcw :size="13" aria-hidden="true" />
          <span>再次测试</span>
        </button>
        <button type="button" class="btn btn-sm" @click="emit('new-test')">新建测试</button>
        <button type="button" class="btn btn-ghost btn-sm" @click="emit('exit-readonly')">退出只读</button>
      </div>
    </div>

    <div class="url-bar">
      <UrlInput
        :address="form.url"
        :model-value="urlPrefix"
        label="请求地址"
        placeholder="http://127.0.0.1:8080/api/..."
        :disabled="isReadOnlyReplay"
        @update:address="emit('update:url', $event)"
        @update:model-value="emit('update:urlPrefix', $event)"
        @submit="emit('send')"
      >
        <template #leading>
          <select
            :value="form.method"
            class="method-select method"
            :class="`method-${form.method.toLowerCase()}`"
            aria-label="HTTP 方法"
            :disabled="isReadOnlyReplay"
            @change="emit('update:method', ($event.target as HTMLSelectElement).value as HttpMethod)"
          >
            <option v-for="method in CONSOLE_METHODS" :key="method" :value="method">{{ method }}</option>
          </select>
        </template>
      </UrlInput>
      <button
        class="btn btn-accent"
        :disabled="isReadOnlyReplay || sending || restoringHistory"
        @click="emit('send')"
      >
        <Loader2 v-if="sending" :size="14" class="spinning" />
        <Send v-else :size="14" />
        <span>{{ sending ? '发送中' : '发送' }}</span>
      </button>
      <button
        v-if="activeRunId"
        type="button"
        class="btn stop-run-btn"
        :disabled="cancellingRun"
        title="显式停止当前后台运行的测试"
        @click="emit('stop-run')"
      >
        <Square :size="12" aria-hidden="true" />
        <span>{{ cancellingRun ? '停止中' : '停止测试' }}</span>
      </button>
    </div>

    <div class="samples">
      <span class="samples-label">示例</span>
      <button
        v-for="sample in CONSOLE_SAMPLES"
        :key="sample.label"
        class="sample-chip"
        :title="`${sample.method} ${sample.url}`"
        :disabled="isReadOnlyReplay"
        @click="emit('apply-sample', sample)"
      >
        {{ sample.label }}
      </button>
    </div>

    <div class="tabs">
      <button
        v-for="item in [
          { key: 'body', label: '请求体' },
          { key: 'headers', label: `请求头 ${headerCount || ''}`.trim() },
          { key: 'meta', label: '设置' },
        ]"
        :key="item.key"
        class="tab"
        :class="{ 'tab-active': tab === item.key }"
        @click="emit('update:tab', item.key as ConsoleTab)"
      >
        {{ item.label }}
      </button>
      <div class="tabs-fill" />
      <span class="send-hint hint"><kbd>Enter</kbd> 发送</span>
    </div>

    <div v-if="tab === 'body'" class="tab-body">
      <div class="body-modes">
        <button
          v-for="mode in CONSOLE_BODY_MODES"
          :key="mode.value"
          class="mode-chip"
          :class="{ 'mode-chip-active': form.bodyMode === mode.value }"
          :disabled="isReadOnlyReplay || (!hasBody && mode.value !== 'none')"
          @click="emit('update:bodyMode', mode.value)"
        >
          {{ mode.label }}
        </button>
        <div class="tabs-fill" />
        <button
          v-if="bodyLooksLikeJson"
          class="btn btn-ghost btn-sm"
          :disabled="isReadOnlyReplay"
          @click="emit('format-body')"
        >
          <Braces :size="13" />
          格式化
        </button>
      </div>
      <p v-if="!hasBody" class="hint body-hint">
        {{ form.method }} 不支持请求体，后端会拒绝携带 body 的该类请求。
      </p>
      <textarea
        :value="form.body"
        class="textarea mono body-editor"
        spellcheck="false"
        :disabled="isReadOnlyReplay || form.bodyMode === 'none'"
        :readonly="isReadOnlyReplay"
        :placeholder="form.bodyMode === 'none' ? '选择一种请求体类型后开始编辑' : '在此粘贴请求体'"
        @input="emit('update:body', ($event.target as HTMLTextAreaElement).value)"
      />
    </div>

    <div v-else-if="tab === 'headers'" class="tab-body">
      <div class="header-table">
        <div class="header-row header-row-head">
          <span>名称</span>
          <span>值</span>
          <span />
        </div>
        <div v-for="(row, index) in headerRows" :key="row.id ?? index" class="header-row">
          <input
            :value="row.name"
            class="input mono"
            placeholder="Content-Type"
            spellcheck="false"
            :disabled="isReadOnlyReplay"
            :readonly="isReadOnlyReplay"
            @input="emit('update-header', index, 'name', ($event.target as HTMLInputElement).value)"
          />
          <input
            :value="row.value"
            class="input mono"
            placeholder="application/json"
            spellcheck="false"
            :disabled="isReadOnlyReplay"
            :readonly="isReadOnlyReplay"
            @input="emit('update-header', index, 'value', ($event.target as HTMLInputElement).value)"
          />
          <button
            class="btn btn-ghost btn-icon btn-sm"
            title="删除这一行"
            :disabled="isReadOnlyReplay"
            @click="emit('remove-header', index)"
          >
            <Trash2 :size="13" />
          </button>
        </div>
      </div>
      <button class="btn btn-sm add-header" :disabled="isReadOnlyReplay" @click="emit('add-header')">+ 添加请求头</button>
      <p class="hint">
        Host、Content-Length、Connection 等由传输层管理的头不允许覆盖；
        凭据类头会以
        <code>[redacted]</code> 的形式保存到历史。
      </p>
    </div>

    <div v-else class="tab-body meta-grid">
      <p class="hint settings-hint">适用于本浏览器的所有接口测试请求，不随历史回填而改变。</p>
      <TestSettingsFields class="settings-fields" group="console" />
      <div class="scope-note">
        <Clock3 :size="14" />
        <div>
          <strong>目标策略与护栏</strong>
          <p>
            默认支持任意合法 HTTP/HTTPS 域名、局域网 IP、回环与公网地址；
            若服务端配置了 <code>TARGET_ALLOWED_ORIGINS</code>，仅放行白名单源。
            跨源重定向自动剥离认证头，禁止 URL 内嵌账号密码与覆盖传输保留头。
          </p>
        </div>
      </div>
    </div>
  </section>
</template>

<style scoped>
.workbench {
  display: flex;
  flex-direction: column;
  height: 100%;
  min-width: 0;
  min-height: 0;
  /* 请求编辑区使用统一主题表面，保持分栏边缘连续。 */
  background: var(--bg-surface);
}

.request-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 8px 12px;
  flex: none;
  padding: 14px 20px 0;
}

.request-head-actions {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
}

.panel-title {
  display: flex;
  align-items: center;
  gap: 7px;
  margin: 0;
  font-size: 14px;
  font-weight: 650;
}

.panel-title svg { color: var(--text-tertiary); }

.protocol-label {
  padding: 2px 6px;
  border: 1px solid var(--border-subtle);
  border-radius: var(--radius-sm);
  color: var(--text-tertiary);
  font: 10px/1.3 var(--font-mono);
  letter-spacing: 0.06em;
}

.readonly-banner {
  display: flex;
  flex-direction: column;
  gap: 8px;
  margin: 10px 20px 0;
  padding: 10px 12px;
  border: 1px solid var(--info-border);
  border-radius: var(--radius-md);
  background: var(--info-soft);
  flex: none;
}

.readonly-banner-main {
  display: flex;
  align-items: flex-start;
  gap: 8px;
  min-width: 0;
}

.readonly-icon {
  color: var(--info);
  flex: none;
  margin-top: 2px;
}

.readonly-banner-text {
  display: flex;
  flex-direction: column;
  gap: 3px;
  min-width: 0;
}

.readonly-banner-title {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px;
  font-size: 12px;
  font-weight: 600;
  color: var(--text-primary);
}

.readonly-case-label {
  color: var(--text-secondary);
  font-weight: 500;
  word-break: break-word;
}

.readonly-banner-hint {
  margin: 0;
  font-size: 11px;
}

.readonly-banner-actions {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px;
}

.url-bar {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
  padding: 12px 20px 10px;
  flex: none;
}

.url-bar > :deep(.url-input) {
  flex: 1 1 220px;
  min-width: 0;
}

.method-select {
  width: 91px;
  height: 35px;
  align-self: stretch;
  flex: none;
  border: 0;
  border-right: 1px solid var(--border-subtle);
  border-radius: 7px 0 0 7px;
  background: var(--bg-subtle);
  font-size: 12px;
  line-height: 35px;
  padding: 0 9px;
}

.method-select:disabled {
  opacity: 0.65;
  cursor: not-allowed;
}

.method-select:focus-visible { outline-offset: -2px; }

.url-bar .btn {
  height: 38px;
  padding: 0 16px;
}

.stop-run-btn {
  border: 1px solid var(--danger-border);
  background: var(--danger-soft);
  color: var(--danger);
  white-space: nowrap;
}

.stop-run-btn:hover:not(:disabled) {
  border-color: var(--danger);
}

.samples {
  display: flex;
  align-items: center;
  gap: 6px;
  padding: 0 20px 10px;
  flex: none;
  flex-wrap: nowrap;
  overflow-x: auto;
  overflow-y: hidden;
  scrollbar-width: none;
}

.samples::-webkit-scrollbar {
  display: none;
}

.samples-label {
  flex: none;
  white-space: nowrap;
  font-size: 11px;
  color: var(--text-tertiary);
}

.sample-chip {
  flex: none;
  white-space: nowrap;
  height: 24px;
  padding: 0 8px;
  border: 1px solid transparent;
  border-radius: var(--radius-sm);
  background: var(--bg-subtle);
  color: var(--text-secondary);
  font-size: 11.5px;
}

.sample-chip:hover:not(:disabled) {
  border-color: var(--accent-border);
  color: var(--accent);
  background: var(--accent-soft);
}

.sample-chip:disabled {
  opacity: 0.45;
  cursor: not-allowed;
}

.tabs {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 2px 4px;
  padding: 0 20px;
  border-bottom: 1px solid var(--border-subtle);
  flex: none;
}

.tab-active {
  font-weight: 600;
}

.send-hint { white-space: nowrap; }
.send-hint kbd {
  padding: 1px 4px;
  border: 1px solid var(--border-default);
  border-radius: 4px;
  font: 10px var(--font-mono);
}

.tabs-fill {
  flex: 1;
}

.tab-body {
  display: flex;
  flex-direction: column;
  flex: 1;
  min-height: 0;
  padding: 12px 20px;
}

.body-modes {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 5px;
  margin-bottom: 9px;
}

.mode-chip {
  height: 24px;
  padding: 0 10px;
  border: 1px solid var(--border-default);
  border-radius: var(--radius-sm);
  background: var(--bg-surface);
  color: var(--text-secondary);
  font-size: 11.5px;
}

.mode-chip:hover:not(:disabled) {
  border-color: var(--border-strong);
}

.mode-chip-active {
  background: var(--accent-soft);
  border-color: var(--accent-border);
  color: var(--accent);
}

.mode-chip:disabled {
  opacity: 0.45;
  cursor: not-allowed;
}

.body-editor {
  flex: 1;
  min-height: 100px;
  background: var(--bg-sunken);
}

.body-editor:disabled {
  opacity: 0.72;
  cursor: not-allowed;
}

.body-hint {
  margin: 0 0 8px;
}

.header-table {
  display: flex;
  flex-direction: column;
  gap: 5px;
}

.header-row {
  display: grid;
  grid-template-columns: 1fr 1.4fr 28px;
  gap: 6px;
  align-items: center;
}

.header-row-head {
  font-size: 11px;
  color: var(--text-tertiary);
  padding: 0 2px;
}

.header-row .input {
  height: 30px;
}

.header-row .input:disabled {
  opacity: 0.72;
  cursor: not-allowed;
}

.add-header {
  margin-top: 9px;
}

.meta-grid {
  display: grid;
  grid-template-columns: 220px 1fr;
  gap: 14px 20px;
  align-items: start;
}

.settings-hint {
  grid-column: 1 / -1;
  margin: 0;
}

.settings-fields { grid-column: 1 / -1; }

.scope-note {
  grid-column: 1 / -1;
  display: flex;
  gap: 9px;
  padding: 11px 13px;
  border-radius: var(--radius-md);
  background: var(--bg-subtle);
  border: 1px solid var(--border-subtle);
  color: var(--text-secondary);
}

.scope-note p {
  margin: 3px 0 0;
  font-size: 11.5px;
  line-height: 1.65;
  color: var(--text-tertiary);
}

.scope-note strong {
  font-size: 12px;
}

@media (max-width: 680px) {
  .request-head, .url-bar, .samples, .tabs, .tab-body {
    padding-inline: 12px;
  }
  .readonly-banner {
    margin-inline: 12px;
  }
  .url-bar .btn { padding: 0 10px; }
  .send-hint { display: none; }
  .panel-title { white-space: nowrap; }
}
</style>
