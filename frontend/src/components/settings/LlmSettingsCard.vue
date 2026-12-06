<script setup lang="ts">
/** 大模型服务配置卡片：管理 OpenAI 兼容端点、密钥（永不回显明文）、模型选择、连通探测与配置保存。 */

import { computed, onBeforeUnmount, onMounted, reactive, ref } from 'vue'
import {
  CheckCircle2,
  Eye,
  EyeOff,
  KeyRound,
  Link2,
  Loader2,
  Radio,
  RotateCw,
  Save,
  Server,
  ShieldCheck,
  SlidersHorizontal,
  Sparkles,
  Trash2,
  Zap,
} from 'lucide-vue-next'
import ModelPicker from '@/components/ModelPicker.vue'
import UrlInput from '@/components/UrlInput.vue'
import { describeError } from '@/api/client'
import {
  getLLMConfig,
  getLLMModels,
  pingLLM,
  updateLLMConfig,
} from '@/api/endpoints'
import type { LLMConfig } from '@/api/types'
import { useUrlPrefix } from '@/composables/useUrlPrefix'
import { COPY } from '@/lib/copy'
import { useToastStore } from '@/stores/toasts'
import { useOptionalAppResourcesStore } from '@/stores/appResources'
import { vMagnetic, vSpotlight } from '@/directives/pointerEffects'

const appResources = useOptionalAppResourcesStore()

const PRESETS = [
  {
    name: 'DeepSeek',
    url: 'https://api.deepseek.com/v1',
    model: 'deepseek-chat',
    tag: '推荐',
  },
  {
    name: 'OpenAI 官方',
    url: 'https://api.openai.com/v1',
    model: 'gpt-4o',
    tag: '国际',
  },
  {
    name: '智谱 GLM',
    url: 'https://open.bigmodel.cn/api/paas/v4',
    model: 'glm-4-plus',
    tag: '国内',
  },
  {
    name: 'Ollama (本地)',
    url: 'http://127.0.0.1:11434/v1',
    model: 'qwen2.5:7b',
    tag: '无需密钥',
  },
  {
    name: 'OneAPI / 聚合中转',
    url: 'http://127.0.0.1:3000/v1',
    model: 'gpt-4o',
    tag: '自建',
  },
]

const form = reactive({
  enabled: true,
  baseUrl: '',
  apiKey: '',
  model: 'gpt-4o',
  generationModel: '',
  customGenerationModel: false,
  timeoutSeconds: 60,
})

const loading = ref(false)
const saving = ref(false)
const testing = ref(false)
const showKey = ref(false)
const hasSavedKey = ref(false)
const hasSavedGenerationModel = ref(false)
const fetchingModels = ref(false)
const availableModels = ref<string[]>([])
let unmounted = false
let pingAbort: AbortController | null = null
let modelsAbort: AbortController | null = null

const pingStatus = ref<{
  tested: boolean
  ok: boolean
  latencyMs: number
  message: string
} | null>(null)

const {
  urlPrefix,
  effectiveUrl: effectiveBaseUrl,
  selectUrlPrefix,
} = useUrlPrefix({
  get: () => form.baseUrl,
  set: (value) => {
    form.baseUrl = value
  },
})

/** 仅判断当前表单是否填写 Base URL；不表示配置已保存或服务可连通。 */
const isConfigured = computed(() => !!effectiveBaseUrl.value)
const modelCopy = COPY.modelSettings
const generationModel = computed({
  get: () => (form.customGenerationModel ? form.generationModel : form.model),
  set: (value: string) => {
    if (form.customGenerationModel) form.generationModel = value
  },
})

function hydrateFromConfig(config: LLMConfig): void {
  form.enabled = config.enabled
  urlPrefix.value = ''
  form.baseUrl = config.base_url ?? ''
  form.model = config.model ?? 'gpt-4o'
  form.generationModel = config.generation_model ?? ''
  form.customGenerationModel = !!config.generation_model
  hasSavedGenerationModel.value = !!config.generation_model
  form.timeoutSeconds = config.timeout_seconds ?? 60
  hasSavedKey.value = config.has_api_key
  form.apiKey = '' // 绝不在前端回显真实密钥明文
  const savedBase = (config.base_url ?? '').trim().replace(/\/+$/, '')
  if (
    appResources?.llmModelsLoaded &&
    appResources.llmModels.length > 0 &&
    appResources.llmModelsBaseUrl === (savedBase || null)
  ) {
    availableModels.value = [...appResources.llmModels]
  }
}

/** 读取已保存模型配置填入表单，密钥仅保留存在标志且清空明文输入；优先命中全局缓存以消除切页重复请求。 */
async function loadSettings() {
  if (appResources?.llmConfigLoaded && appResources.llmConfig) {
    hydrateFromConfig(appResources.llmConfig)
    return
  }
  loading.value = true
  try {
    const config: LLMConfig = appResources
      ? await appResources.loadLLMConfig()
      : await getLLMConfig()
    if (unmounted) return
    hydrateFromConfig(config)
  } catch (error) {
    if (!unmounted) {
      useToastStore().push('danger', '获取模型配置失败', describeError(error))
    }
  } finally {
    if (!unmounted) loading.value = false
  }
}

/** Seed the first custom draft from the current assistant choice; keep it when toggled off. */
function toggleGenerationModel(event: Event): void {
  form.customGenerationModel = (event.target as HTMLInputElement).checked
  if (form.customGenerationModel && !form.generationModel.trim()) form.generationModel = form.model
}

/** 切换密钥明文/密文，并给出与当前状态一致的提示。 */
function toggleKeyVisibility(): void {
  showKey.value = !showKey.value
  useToastStore().push(
    'info',
    showKey.value ? '密钥已明文显示' : '密钥已隐藏',
    showKey.value ? '请确认周围无人，显示状态不会保存' : undefined,
  )
}

/** 将指定预设的地址和模型填入表单并清理旧探测结果；仅本地编辑，需要保存后才生效。 */
function applyPreset(preset: (typeof PRESETS)[number]) {
  urlPrefix.value = ''
  form.baseUrl = preset.url
  form.model = preset.model
  pingStatus.value = null
  useToastStore().push('info', `已填入 ${preset.name} 预设`, `Base URL 与推荐模型已就绪`)
}

/** 通过后端使用当前表单探测模型连通性；空地址拦截，接口或探测失败写入失败状态并提示，始终解除 testing。 */
async function testConnection() {
  if (!effectiveBaseUrl.value) {
    useToastStore().push('warning', '请先填写接口 Base URL')
    return
  }
  pingAbort?.abort()
  const controller = new AbortController()
  pingAbort = controller
  testing.value = true
  pingStatus.value = null
  try {
    const res = await pingLLM(
      {
        base_url: effectiveBaseUrl.value,
        api_key: form.apiKey.trim() || undefined,
        model: form.model.trim() || undefined,
      },
      controller.signal,
    )
    if (unmounted || pingAbort !== controller) return
    pingStatus.value = {
      tested: true,
      ok: res.ok,
      latencyMs: res.latency_ms,
      message: res.message ?? (res.ok ? '服务连通正常' : '连通失败'),
    }
    if (res.ok) {
      useToastStore().push(
        'success',
        '大模型接口连接成功',
        `响应延迟 ${res.latency_ms}ms · ${res.message ?? ''}`,
      )
    } else {
      useToastStore().push('danger', '接口连通失败', res.message ?? undefined)
    }
  } catch (error) {
    if (unmounted || controller.signal.aborted || pingAbort !== controller) return
    pingStatus.value = {
      tested: true,
      ok: false,
      latencyMs: 0,
      message: describeError(error),
    }
    useToastStore().push('danger', '连通性测试异常', describeError(error))
  } finally {
    if (pingAbort === controller) {
      pingAbort = null
      if (!unmounted) testing.value = false
    }
  }
}

/** 按当前地址与可选新密钥读取可用模型；空地址拦截，空列表和服务失败分别提示，始终解除加载态。 */
async function fetchModels() {
  if (!effectiveBaseUrl.value) {
    useToastStore().push('warning', '请先填写接口 Base URL')
    return
  }
  modelsAbort?.abort()
  const controller = new AbortController()
  modelsAbort = controller
  fetchingModels.value = true
  try {
    const res = await getLLMModels(
      {
        base_url: effectiveBaseUrl.value,
        api_key: form.apiKey.trim() || undefined,
      },
      controller.signal,
    )
    if (unmounted || modelsAbort !== controller) return
    if (res.ok && res.models.length > 0) {
      availableModels.value = res.models
      if (!form.apiKey.trim()) {
        appResources?.setLLMModels(res.models, effectiveBaseUrl.value)
      }
      useToastStore().push('success', '获取模型列表成功', `从服务成功获取到 ${res.count} 个可用模型`)
    } else if (res.ok) {
      availableModels.value = []
      if (!form.apiKey.trim()) {
        appResources?.setLLMModels([], effectiveBaseUrl.value)
      }
      useToastStore().push('warning', '服务未返回任何模型', res.message ?? '')
    } else {
      useToastStore().push('danger', '获取模型列表失败', res.message ?? '')
    }
  } catch (error) {
    if (unmounted || controller.signal.aborted || modelsAbort !== controller) return
    useToastStore().push('danger', '获取模型列表异常', describeError(error))
  } finally {
    if (modelsAbort === controller) {
      modelsAbort = null
      if (!unmounted) fetchingModels.value = false
    }
  }
}

/** 校验响应超时时间处于后端允许的 1~600 秒范围；空值或越界时返回 null。 */
function validTimeoutSeconds(): number | null {
  const value = Number(form.timeoutSeconds)
  if (form.timeoutSeconds === ('' as unknown as number) || !Number.isFinite(value)) return null
  if (value < 1 || value > 600) return null
  return value
}

/** 经浏览器确认后发送空密钥清除已保存值，同时提交当前表单配置；失败提示，成功只回显密钥存在状态。 */
async function clearApiKey() {
  if (saving.value) return
  if (!confirm('确定要清空已在本地保存的 API Key 吗？')) return
  const timeout = validTimeoutSeconds()
  if (timeout === null) {
    useToastStore().push('warning', '响应超时时间需在 1 到 600 秒之间')
    return
  }
  saving.value = true
  try {
    const updated = await updateLLMConfig({
      enabled: form.enabled,
      provider: 'openai',
      base_url: effectiveBaseUrl.value || null,
      api_key: '', // 传空串通知后端置空
      model: form.model.trim() || 'gpt-4o',
      timeout_seconds: timeout,
    })
    if (unmounted) return
    appResources?.setLLMConfig(updated)
    hasSavedKey.value = updated.has_api_key
    form.apiKey = ''
    useToastStore().push('info', '已清空 API Key', '已从本地数据库中清除保存的密钥')
  } catch (error) {
    if (!unmounted) {
      useToastStore().push('danger', '清空密钥失败', describeError(error))
    }
  } finally {
    if (!unmounted) saving.value = false
  }
}

/** 保存当前模型配置；空密钥输入以 undefined 保留旧值，成功清空明文输入，失败提示并解除 saving。 */
async function saveSettings() {
  const override = form.customGenerationModel
    ? form.generationModel.trim()
    : (hasSavedGenerationModel.value ? null : undefined)
  if (override === '') {
    useToastStore().push('warning', modelCopy.required)
    return
  }
  const timeout = validTimeoutSeconds()
  if (timeout === null) {
    useToastStore().push('warning', '响应超时时间需在 1 到 600 秒之间')
    return
  }
  saving.value = true
  try {
    const updated = await updateLLMConfig({
      enabled: form.enabled,
      provider: 'openai',
      base_url: effectiveBaseUrl.value || null,
      api_key: form.apiKey.trim() ? form.apiKey.trim() : undefined,
      model: form.model.trim() || 'gpt-4o',
      generation_model: override,
      timeout_seconds: timeout,
    })
    if (unmounted) return
    appResources?.setLLMConfig(updated)
    hasSavedKey.value = updated.has_api_key
    hasSavedGenerationModel.value = !!updated.generation_model
    form.apiKey = '' // 提交后清空输入框，显示已保存状态
    useToastStore().push('success', '设置已保存', '配置已持久化至本地 SQLite 数据库')
  } catch (error) {
    if (!unmounted) {
      useToastStore().push('danger', '保存失败', describeError(error))
    }
  } finally {
    if (!unmounted) saving.value = false
  }
}

onMounted(() => {
  loadSettings()
})

onBeforeUnmount(() => {
  unmounted = true
  pingAbort?.abort()
  pingAbort = null
  modelsAbort?.abort()
  modelsAbort = null
})
</script>

<template>
  <section v-spotlight class="card">
    <div class="card-header">
      <div class="card-title-group">
        <Sparkles :size="17" class="accent-icon" />
        <div>
          <h2 class="card-title">大模型服务 (OpenAI 兼容协议)</h2>
          <p class="card-sub">
            支持通用 OpenAI 兼容协议的 Response 接口（支持 Function/Tool Calling），包括 DeepSeek、智谱、Ollama、OneAPI 等。
          </p>
        </div>
      </div>
      <label class="switch-control" title="切换启用状态">
        <span class="switch-label">{{ form.enabled ? '已启用' : '已停用' }}</span>
        <input v-model="form.enabled" type="checkbox" class="switch-input" />
        <span class="switch-slider" />
      </label>
    </div>

    <div class="card-body">
      <!-- 常用预设芯片 -->
      <div class="presets-section">
        <span class="presets-label">常用服务一键预设：</span>
        <div class="presets-list">
          <button
            v-for="preset in PRESETS"
            :key="preset.name"
            v-magnetic="{ strength: 0.14, maxOffset: 4 }"
            type="button"
            class="preset-chip"
            @click="applyPreset(preset)"
          >
            <span class="preset-name">{{ preset.name }}</span>
            <span class="preset-tag">{{ preset.tag }}</span>
          </button>
        </div>
      </div>

      <!-- 表单网格 -->
      <div class="form-grid">
        <!-- Base URL -->
        <div class="field field-full">
          <span class="field-label-row">
            <span class="field-label">接口 Base URL <span class="required">*</span></span>
            <span class="field-hint">支持任何兼容 OpenAI 规范的端点</span>
          </span>
          <UrlInput
            v-model:address="form.baseUrl"
            :model-value="urlPrefix"
            label="接口 Base URL"
            placeholder="https://api.openai.com/v1 或 https://api.deepseek.com/v1"
            @update:model-value="selectUrlPrefix"
            @submit="testConnection"
          >
            <template #leading>
              <span class="url-leading-icon" aria-hidden="true">
                <Server :size="15" />
              </span>
            </template>
          </UrlInput>
        </div>

        <!-- API Key -->
        <label class="field field-full">
          <span class="field-label-row">
            <span class="field-label">API Key (密钥)</span>
            <span class="field-key-actions">
              <span v-if="hasSavedKey" class="key-badge">
                <CheckCircle2 :size="12" /> 已保存有效密钥
              </span>
              <button
                v-if="hasSavedKey"
                type="button"
                class="btn-text-danger"
                title="清除本地数据库中已保存的密钥"
                @click.prevent="clearApiKey"
              >
                <Trash2 :size="11" />
                <span>清空密钥</span>
              </button>
              <span v-else class="field-hint">本地私有存储，绝不回显明文</span>
            </span>
          </span>
          <div class="input-with-icon">
            <KeyRound :size="15" class="input-prefix-icon" />
            <input
              v-model="form.apiKey"
              :type="showKey ? 'text' : 'password'"
              class="input mono with-icon with-suffix"
              :placeholder="hasSavedKey ? '输入新密钥以覆盖保存，若不修改请留空' : 'sk-••••••••••••••••'"
              spellcheck="false"
              autocomplete="off"
            />
            <button
              type="button"
              class="icon-suffix-btn"
              :title="showKey ? '隐藏密钥' : '显示密钥'"
              @click="toggleKeyVisibility"
            >
              <EyeOff v-if="showKey" :size="14" />
              <Eye v-else :size="14" />
            </button>
          </div>
        </label>

        <!-- 模型名称与在线获取 -->
        <div class="field field-full">
          <span class="field-label-row">
            <span class="field-label">{{ modelCopy.assistant }} <span class="required">*</span></span>
            <div class="model-action-group">
              <span v-if="availableModels.length > 0" class="tag tag-neutral">
                已拉取 {{ availableModels.length }} 个模型
              </span>
              <button
                type="button"
                class="btn btn-ghost btn-sm fetch-models-btn"
                :disabled="fetchingModels || !isConfigured"
                title="向服务接口发送 GET /models 获取可用模型清单"
                @click="fetchModels"
              >
                <Loader2 v-if="fetchingModels" :size="13" class="spinning" />
                <RotateCw v-else :size="13" />
                <span>{{ fetchingModels ? '拉取中...' : '获取模型列表' }}</span>
              </button>
            </div>
          </span>

          <ModelPicker v-model="form.model" :models="availableModels" :label="modelCopy.assistant" />
          <span class="field-hint">{{ modelCopy.assistantUses }}</span>
        </div>

        <div class="field field-full">
          <div class="field-label-row">
            <span class="field-label">{{ modelCopy.generation }}</span>
            <label class="switch-control" :title="form.customGenerationModel ? modelCopy.custom : modelCopy.follow">
              <input
                type="checkbox" role="switch" class="switch-input" :aria-label="modelCopy.toggle"
                :checked="form.customGenerationModel" @change="toggleGenerationModel"
              />
              <span class="switch-slider switch-slider--icon" aria-hidden="true">
                <SlidersHorizontal v-if="form.customGenerationModel" :size="12" class="switch-state-icon" />
                <Link2 v-else :size="12" class="switch-state-icon" />
              </span>
            </label>
          </div>
          <ModelPicker
            v-model="generationModel" :models="availableModels" :label="modelCopy.generation"
            :disabled="!form.customGenerationModel"
          />
        </div>

        <!-- 超时时间 -->
        <label class="field">
          <span class="field-label">响应超时时间 (秒)</span>
          <input
            v-model.number="form.timeoutSeconds"
            type="number"
            class="input"
            min="1"
            max="600"
            step="5"
          />
        </label>
      </div>

      <!-- 连通性测试状态卡片 -->
      <div
        v-if="pingStatus"
        class="ping-result"
        :class="pingStatus.ok ? 'ping-ok' : 'ping-err'"
      >
        <component :is="pingStatus.ok ? CheckCircle2 : Zap" :size="15" class="ping-icon" />
        <div class="ping-text">
          <div class="ping-title">
            {{ pingStatus.ok ? '服务连通测试成功' : '服务连通失败' }}
            <span v-if="pingStatus.ok" class="ping-ms">({{ pingStatus.latencyMs }} ms)</span>
          </div>
          <div class="ping-desc">{{ pingStatus.message }}</div>
        </div>
      </div>

      <!-- 提示说明 -->
      <div class="security-banner">
        <ShieldCheck :size="15" class="banner-icon" />
        <div class="banner-text">
          <strong>安全保证</strong>：配置已持久化于本地 SQLite 数据库，
          在界面中永不回显明文密钥。
        </div>
      </div>
    </div>

    <div class="card-footer">
      <button
        type="button"
        class="btn btn-ghost"
        :disabled="testing || !isConfigured"
        @click="testConnection"
      >
        <Loader2 v-if="testing" :size="14" class="spinning" />
        <Radio v-else :size="14" />
        <span>{{ testing ? '正在探测...' : '测试连通性' }}</span>
      </button>
      <div class="flex-fill" />
      <button
        v-magnetic="{ strength: 0.16, maxOffset: 5 }"
        type="button"
        class="btn btn-accent"
        :disabled="saving || loading"
        @click="saveSettings"
      >
        <Loader2 v-if="saving" :size="14" class="spinning" />
        <Save v-else :size="14" />
        <span>{{ saving ? '保存中...' : '保存模型配置' }}</span>
      </button>
    </div>
  </section>
</template>

<style scoped>
.url-leading-icon {
  display: inline-flex;
  align-items: center;
  padding: 0 4px 0 10px;
  color: var(--text-tertiary);
  flex: none;
}

/* 常用预设芯片 */
.presets-section {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
  padding: 10px 12px;
  border-radius: var(--radius-md);
  background: var(--bg-canvas);
}

.presets-label {
  font-size: 11.5px;
  font-weight: 550;
  color: var(--text-secondary);
}

.presets-list {
  display: flex;
  gap: 6px;
  flex-wrap: wrap;
}

.preset-chip {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  height: 25px;
  padding: 0 9px;
  border: 1px solid var(--border-default);
  border-radius: 99px;
  background: var(--bg-surface);
  color: var(--text-primary);
  font-size: 11px;
  cursor: pointer;
  transition: all 0.15s;
}

.preset-chip:hover {
  border-color: var(--accent);
  color: var(--accent);
  background: var(--accent-soft);
}

.preset-tag {
  font-size: 9.5px;
  padding: 1px 4px;
  border-radius: 4px;
  background: var(--bg-subtle);
  color: var(--text-tertiary);
}

/* 表单布局 */
.form-grid {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 16px;
}

.field-full {
  grid-column: 1 / -1;
}

.field-label-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
}

.required {
  color: var(--danger);
}

.field-hint {
  font-size: 11px;
  color: var(--text-tertiary);
}

.key-badge {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  font-size: 11px;
  font-weight: 500;
  color: var(--success);
  background: var(--success-soft);
  padding: 1px 7px;
  border-radius: 99px;
}

.field-key-actions {
  display: flex;
  align-items: center;
  gap: 8px;
}

.btn-text-danger {
  display: inline-flex;
  align-items: center;
  gap: 3px;
  background: transparent;
  border: 0;
  color: var(--danger);
  font-size: 11px;
  cursor: pointer;
  padding: 1px 4px;
  border-radius: 4px;
}

.btn-text-danger:hover {
  background: var(--danger-soft);
}

.model-action-group {
  display: flex;
  align-items: center;
  gap: 8px;
}

.fetch-models-btn {
  height: 24px;
  padding: 0 8px;
  font-size: 11px;
  gap: 4px;
}

.input-with-icon {
  position: relative;
  display: flex;
  align-items: center;
}

.input-prefix-icon {
  position: absolute;
  left: 10px;
  color: var(--text-tertiary);
  pointer-events: none;
}

.input.with-icon {
  padding-left: 32px;
}

.input.with-suffix {
  padding-right: 36px;
}

.icon-suffix-btn {
  position: absolute;
  right: 6px;
  display: grid;
  place-items: center;
  width: 24px;
  height: 24px;
  border: 0;
  border-radius: 4px;
  background: transparent;
  color: var(--text-tertiary);
  cursor: pointer;
}

.icon-suffix-btn:hover {
  color: var(--text-primary);
  background: var(--bg-hover);
}

/* 连通性测试卡片 */
.ping-result {
  display: flex;
  align-items: flex-start;
  gap: 10px;
  padding: 11px 14px;
  border-radius: var(--radius-md);
  font-size: 12px;
}

.ping-ok {
  background: var(--success-soft);
  border: 1px solid var(--success-border);
  color: var(--success);
}

.ping-err {
  background: var(--danger-soft);
  border: 1px solid var(--danger-border);
  color: var(--danger);
}

.ping-icon {
  margin-top: 1px;
  flex: none;
}

.ping-title {
  font-weight: 600;
}

.ping-ms {
  font-family: var(--font-mono);
  font-weight: normal;
}

.ping-desc {
  margin-top: 2px;
  font-size: 11.5px;
  opacity: 0.9;
}

/* 安全说明条 */
.security-banner {
  display: flex;
  align-items: flex-start;
  gap: 9px;
  padding: 10px 13px;
  border-radius: var(--radius-md);
  background: var(--bg-subtle);
  color: var(--text-tertiary);
  font-size: 11.5px;
  line-height: 1.6;
}

.banner-icon {
  color: var(--text-secondary);
  margin-top: 2px;
  flex: none;
}

.banner-text strong {
  color: var(--text-secondary);
}

/* 优雅原生样式的 Switch 开关 */
.switch-control {
  position: relative;
  display: inline-flex;
  flex: none;
  align-items: center;
  gap: 8px;
  white-space: nowrap;
  cursor: pointer;
  user-select: none;
}

.switch-label {
  font-size: 12px;
  font-weight: 550;
  color: var(--text-secondary);
}

.switch-input {
  position: absolute;
  width: 1px;
  height: 1px;
  opacity: 0;
}

.switch-slider {
  position: relative;
  display: inline-block;
  width: 36px;
  height: 20px;
  background: var(--bg-subtle);
  border: 1.2px solid var(--ink-stroke);
  border-radius: 99px;
  transition: background var(--motion-normal), border-color var(--motion-normal);
}

.switch-slider::after {
  content: '';
  position: absolute;
  top: 1px;
  left: 1px;
  width: 16px;
  height: 16px;
  background: var(--switch-thumb);
  border: 1.2px solid var(--ink-stroke);
  border-radius: 50%;
  box-shadow: none;
  transition: transform 0.2s;
}

.switch-input:checked + .switch-slider {
  background: var(--accent-gradient);
  border-color: var(--ink-stroke);
}

/* 保留原生复选框键盘交互，焦点投射到可见开关轨道。 */
.switch-input:focus-visible + .switch-slider {
  outline: 2px solid var(--accent);
  outline-offset: 3px;
}

.switch-input:checked + .switch-slider::after {
  transform: translateX(16px);
}

.switch-slider--icon {
  width: 42px;
}

.switch-slider--icon .switch-state-icon {
  position: absolute;
  top: 50%;
  right: 5px;
  transform: translateY(-50%);
  color: var(--text-secondary);
}

.switch-input:checked + .switch-slider--icon::after {
  transform: translateX(22px);
}

.switch-input:checked + .switch-slider--icon .switch-state-icon {
  right: auto;
  left: 5px;
  color: var(--switch-thumb);
}

@media (max-width: 720px) {
  .form-grid {
    grid-template-columns: 1fr;
  }
}
</style>
