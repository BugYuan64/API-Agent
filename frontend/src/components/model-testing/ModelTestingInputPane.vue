<script setup lang="ts">
/** 大模型测试左侧输入面板：提供系统设置快捷填充、端点/密钥/协议/探测项表单及拉取/开始/停止操作。 */

import {
  Cpu,
  Eye,
  EyeOff,
  KeyRound,
  Play,
  RefreshCw,
  Sparkles,
  Square,
  Trash2,
} from 'lucide-vue-next'
import TestSettingsFields from '@/components/TestSettingsFields.vue'
import UrlInput from '@/components/UrlInput.vue'
import type { LLMConfig, ModelProtocol, ProbeCheckName } from '@/api/types'
import { COPY } from '@/lib/copy'
import {
  CHECK_OPTIONS,
  PROTOCOL_OPTIONS,
  type ModelTestingFormState,
  type ModelTestingLiveStage,
} from '@/lib/modelTesting'

defineProps<{
  form: ModelTestingFormState
  urlPrefix: string
  effectiveBaseUrl: string
  showKey: boolean
  savedConfig: LLMConfig | null
  canReuseSavedKey: boolean
  reuseSavedKeyActive: boolean
  checks: Record<ProbeCheckName, boolean>
  enabledChecksCount: number
  selectedCount: number
  selectableProbeIds: string[]
  discovering: boolean
  probing: boolean
  hasPersistentRunApi: boolean
  liveRunning: boolean
  liveStage: ModelTestingLiveStage
  currentRound: number
  totalRounds: number
  probingCompleted: number
  probingTotal: number
  cancellingRun: boolean
  isReadOnlyReplay: boolean
}>()

const emit = defineEmits<{
  'update:baseUrl': [value: string]
  'update:urlPrefix': [value: string]
  'update:apiKey': [value: string]
  'update:showKey': [value: boolean]
  'update:protocol': [value: ModelProtocol]
  'toggle-check': [key: ProbeCheckName, checked: boolean]
  'fill-system-settings': []
  'toggle-use-saved-key': []
  'apply-sample': [preset: 'crm_rag_llm' | 'crm_full_probe']
  'request-clear-all': []
  discover: []
  'run-probe': [ids: string[]]
  'stop-probing': []
}>()
</script>

<template>
  <aside class="input-pane scroll-y">
    <div class="pane-head">
      <div class="title-wrap">
        <div class="title-icon"><Cpu :size="18" /></div>
        <div class="title-copy">
          <h1>{{ COPY.navigation.modelTesting }}</h1>
          <p class="subtitle">拉取模型清单并探测可用性、工具调用与多模态支持</p>
        </div>
      </div>
      <button
        type="button"
        class="btn btn-ghost btn-sm clear-btn"
        :disabled="discovering || probing || isReadOnlyReplay"
        title="清空全部测试输入与响应结果"
        @click="emit('request-clear-all')"
      >
        <Trash2 :size="13" />
        清空
      </button>
    </div>

    <!-- 系统设置两个快捷按钮固定等宽紧挨排列 -->
    <div class="system-actions" role="group" aria-label="系统设置快捷填充">
      <button
        type="button"
        class="btn btn-sm system-btn"
        :disabled="!savedConfig?.base_url || isReadOnlyReplay"
        :title="savedConfig?.base_url ? `填入系统设置地址：${savedConfig.base_url}` : '系统设置尚未配置 Base URL'"
        @click="emit('fill-system-settings')"
      >
        <Sparkles :size="13" />
        <span class="system-btn-label">填入系统设置地址</span>
      </button>
      <button
        type="button"
        class="btn btn-sm system-btn"
        :class="{ 'system-btn-active': reuseSavedKeyActive }"
        :aria-pressed="reuseSavedKeyActive"
        :disabled="!canReuseSavedKey || !!form.apiKey.trim() || isReadOnlyReplay"
        :title="form.apiKey.trim()
          ? '已填写临时 API Key，将优先使用上方密钥'
          : canReuseSavedKey
            ? '切换是否同源复用系统设置已保存的密钥'
            : '仅当地址与系统设置同源且系统已保存密钥时可复用'"
        @click="emit('toggle-use-saved-key')"
      >
        <KeyRound :size="13" />
        <span class="system-btn-label">{{ reuseSavedKeyActive ? '已复用系统同源密钥' : '复用系统同源密钥' }}</span>
      </button>
    </div>

    <div class="mt-samples" role="group" aria-label="CRM 模型探测快捷示例">
      <span class="mt-samples-lbl">示例</span>
      <button
        type="button"
        class="mt-sample-chip"
        data-testid="btn-mt-sample-crm-rag"
        :disabled="isReadOnlyReplay"
        title="填入 CRM RAG 所用大模型兼容服务（复用系统配置地址与密钥）及核心探测项"
        @click="emit('apply-sample', 'crm_rag_llm')"
      >
        CRM RAG 模型探测
      </button>
      <button
        type="button"
        class="mt-sample-chip"
        data-testid="btn-mt-sample-crm-full"
        :disabled="isReadOnlyReplay"
        title="填入 CRM 联调全维能力探测（含流式 SSE、工具调用与结构化输出）"
        @click="emit('apply-sample', 'crm_full_probe')"
      >
        全维能力预设
      </button>
    </div>

    <div class="input-form">
      <div class="field">
        <span class="field-label">Base URL</span>
        <UrlInput
          :address="form.baseUrl"
          :model-value="urlPrefix"
          label="Base URL"
          placeholder="https://api.openai.com/v1"
          :disabled="isReadOnlyReplay"
          @update:address="emit('update:baseUrl', $event)"
          @update:model-value="emit('update:urlPrefix', $event)"
          @submit="emit('discover')"
        />
      </div>

      <label class="field">
        <span class="field-label">API Key（仅本次探测内存使用，不持久化）</span>
        <div class="key-input-wrap">
          <input
            :value="form.apiKey"
            :type="showKey ? 'text' : 'password'"
            class="input mono"
            :disabled="isReadOnlyReplay"
            :placeholder="reuseSavedKeyActive ? '将复用系统设置同源密钥（可在此覆盖）' : 'sk-...'"
            autocomplete="off"
            spellcheck="false"
            @input="emit('update:apiKey', ($event.target as HTMLInputElement).value)"
            @keydown.enter="emit('discover')"
          />
          <button
            type="button"
            class="btn btn-ghost btn-icon key-eye"
            :disabled="isReadOnlyReplay"
            :title="showKey ? '隐藏密钥' : '显示密钥'"
            @click="emit('update:showKey', !showKey)"
          >
            <EyeOff v-if="showKey" :size="14" />
            <Eye v-else :size="14" />
          </button>
        </div>
      </label>

      <label class="field">
        <span class="field-label">接口协议</span>
        <select
          :value="form.protocol"
          class="select"
          aria-label="接口协议"
          :disabled="isReadOnlyReplay"
          @change="emit('update:protocol', ($event.target as HTMLSelectElement).value as ModelProtocol)"
        >
          <option v-for="opt in PROTOCOL_OPTIONS" :key="opt.value" :value="opt.value">
            {{ opt.label }}
          </option>
        </select>
      </label>

      <details
        class="fold-panel check-panel"
        data-testid="probe-checks-panel"
        role="group"
        aria-label="模型能力探测项"
      >
        <summary class="fold-summary">
          <span>探测项</span>
          <span class="fold-meta mono">{{ enabledChecksCount }}/{{ CHECK_OPTIONS.length }}</span>
        </summary>
        <div class="check-grid">
          <label
            v-for="item in CHECK_OPTIONS"
            :key="item.key"
            class="check-pill"
            :class="{ 'check-pill-disabled': isReadOnlyReplay }"
            :title="item.hint"
          >
            <input
              :checked="checks[item.key]"
              type="checkbox"
              :disabled="isReadOnlyReplay"
              @change="emit('toggle-check', item.key, ($event.target as HTMLInputElement).checked)"
            />
            <span>{{ item.label }}</span>
          </label>
        </div>
      </details>

      <details class="fold-panel settings-panel">
        <summary>设置</summary>
        <div class="settings-body">
          <TestSettingsFields group="model_testing" :disabled="isReadOnlyReplay" />
        </div>
      </details>
    </div>

    <div class="config-actions">
      <button
        type="button"
        class="btn btn-accent action-btn"
        :class="{ 'btn-loading': discovering }"
        :disabled="discovering || !effectiveBaseUrl || isReadOnlyReplay"
        @click="emit('discover')"
      >
        <svg v-if="discovering" class="probe-spinner" viewBox="0 0 20 20" fill="none" aria-hidden="true">
          <circle class="probe-spinner-track" cx="10" cy="10" r="7.2" />
          <circle class="probe-spinner-arc" cx="10" cy="10" r="7.2" />
        </svg>
        <RefreshCw v-else :size="14" />
        <span>{{ discovering ? '拉取模型列表中…' : '拉取模型列表' }}</span>
      </button>
      <button
        type="button"
        class="btn action-btn"
        :class="{ 'btn-loading': probing }"
        :disabled="isReadOnlyReplay || !selectableProbeIds.length || !enabledChecksCount || (hasPersistentRunApi && liveRunning)"
        @click="emit('run-probe', selectableProbeIds)"
      >
        <svg v-if="probing" class="probe-spinner" viewBox="0 0 20 20" fill="none" aria-hidden="true">
          <circle class="probe-spinner-track" cx="10" cy="10" r="7.2" />
          <circle class="probe-spinner-arc" cx="10" cy="10" r="7.2" />
        </svg>
        <Play v-else :size="14" />
        <span>
          {{
            probing
              ? (hasPersistentRunApi
                ? (liveStage === 'cooling_down'
                  ? `轮间冷却中（第 ${currentRound}/${totalRounds} 轮）`
                  : `探测中（${probingCompleted}/${probingTotal}）`)
                : (selectableProbeIds.length
                  ? `加入探测队列（+${selectableProbeIds.length}）`
                  : `并发探测中（${probingCompleted}/${probingTotal}）`))
              : `开始探测（${selectedCount}）`
          }}
        </span>
      </button>
      <button
        v-if="probing"
        type="button"
        class="btn btn-danger action-btn"
        :disabled="cancellingRun"
        @click="emit('stop-probing')"
      >
        <Square :size="13" />
        <span>{{ cancellingRun ? '正在停止…' : '停止探测' }}</span>
      </button>
    </div>
  </aside>
</template>

<style scoped>
.input-pane {
  height: 100%;
  min-height: 0;
  padding: 14px 14px 20px;
  display: flex;
  flex-direction: column;
  gap: 11px;
  background: var(--bg-surface);
  box-sizing: border-box;
}

.pane-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.title-wrap {
  display: flex;
  align-items: center;
  gap: 8px;
  min-width: 0;
}

.title-copy {
  min-width: 0;
}

.title-icon {
  width: 28px;
  height: 28px;
  border-radius: 8px;
  background: var(--accent-soft);
  color: var(--accent);
  display: grid;
  place-items: center;
  flex: none;
}

.title-wrap h1 {
  margin: 0;
  font-size: 14px;
  font-weight: 650;
}

.subtitle {
  margin: 1px 0 0;
  font-size: 11px;
  color: var(--text-tertiary);
  line-height: 1.35;
}

.clear-btn {
  flex: none;
  color: var(--text-secondary);
}

.clear-btn:not(:disabled):hover {
  color: var(--danger);
  background: var(--danger-soft);
}

/* 填写系统设置两个按钮固定等宽并排，避免点击激活时因文案/字重变化触发折行或撑大 */
.system-actions {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 6px;
  flex: none;
}

.system-btn {
  width: 100%;
  min-width: 0;
  height: 27px;
  padding: 0 6px;
  gap: 4px;
  justify-content: center;
  white-space: nowrap;
}

.system-btn svg {
  flex: none;
}

.system-btn-label {
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.system-btn-active {
  border-color: var(--accent-border);
  background: var(--accent-soft);
  color: var(--accent);
}

.input-form {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.mt-samples {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}

.mt-samples-lbl {
  font-size: 11px;
  color: var(--text-tertiary);
}

.mt-sample-chip {
  height: 22px;
  padding: 0 8px;
  border: 1px solid var(--border-subtle);
  border-radius: 999px;
  background: var(--bg-canvas);
  color: var(--text-secondary);
  font-size: 11px;
  cursor: pointer;
}

.mt-sample-chip:hover:not(:disabled) {
  border-color: var(--accent-border);
  color: var(--accent);
  background: var(--accent-soft);
}

.key-input-wrap {
  position: relative;
  display: flex;
  align-items: center;
}

.key-input-wrap .input {
  padding-right: 34px;
}

.key-eye {
  position: absolute;
  right: 2px;
  width: 28px;
  height: 28px;
}

.fold-panel {
  border: 1px solid var(--border-subtle);
  border-radius: 8px;
  background: var(--bg-canvas);
  padding: 7px 10px;
}

.fold-panel > summary {
  font-size: 12px;
  font-weight: 600;
  color: var(--text-secondary);
  cursor: pointer;
  user-select: none;
  list-style: none;
  display: flex;
  align-items: center;
  justify-content: flex-start;
  gap: 6px;
}

.fold-panel > summary::-webkit-details-marker {
  display: none;
}

.fold-panel > summary::before {
  content: '▸';
  font-size: 10px;
  color: var(--text-tertiary);
  flex: none;
  transition: transform 140ms ease;
}

.fold-panel[open] > summary::before {
  transform: rotate(90deg);
}

.fold-summary {
  flex: 1;
}

.fold-meta {
  margin-left: auto;
  font-size: 11px;
  font-weight: 500;
  color: var(--text-tertiary);
}

.check-grid {
  margin-top: 8px;
  padding-top: 8px;
  border-top: 1px solid var(--border-subtle);
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 5px;
}

.check-pill {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 5px 8px;
  border-radius: 6px;
  border: 1px solid transparent;
  background: var(--bg-subtle);
  font-size: 11.5px;
  color: var(--text-secondary);
  cursor: pointer;
}

.check-pill:hover {
  border-color: var(--border-subtle);
  color: var(--text-primary);
}

.check-pill-disabled {
  opacity: 0.6;
  cursor: not-allowed;
}

.settings-body {
  margin-top: 8px;
  padding-top: 8px;
  border-top: 1px solid var(--border-subtle);
}

.config-actions {
  display: flex;
  flex-direction: column;
  gap: 7px;
  margin-top: 2px;
}

.action-btn {
  width: 100%;
  justify-content: center;
  height: 32px;
}
</style>
