<script setup lang="ts">
/** 测试执行引擎卡片：维护引擎选择、可用性刷新与引擎详情弹窗入口。 */

import { computed, defineAsyncComponent, onMounted, ref } from 'vue'
import {
  AlertCircle,
  Blocks,
  CheckCircle2,
  Download,
  Loader2,
  RefreshCw,
  Server,
  Settings2,
  Terminal,
} from 'lucide-vue-next'
import { describeError } from '@/api/client'
import { engineMeta, useEngineSelection } from '@/lib/engines'
import { useToastStore } from '@/stores/toasts'
import { vMagnetic, vSpotlight } from '@/directives/pointerEffects'

const EngineConfigModal = defineAsyncComponent(() => import('@/components/settings/EngineConfigModal.vue'))

/** 引擎选择与元信息统一来自 `lib/engines`，两页共享同一份存储。 */
const {
  engines,
  loading: enginesLoading,
  selected: activeEngineId,
  activeEngine,
  refresh: refreshEnginesBase,
  ensureLoaded: ensureEnginesLoaded,
  select: selectEngineBase,
} = useEngineSelection()

/** 选中引擎时给出可见反馈（纯提示，不改变选择语义）。 */
function selectEngine(id: string) {
  selectEngineBase(id)
  useToastStore().push(
    'info',
    `已选用「${engineMeta(id).name}」`,
    '计划执行与 MCP 工具调用将默认使用该引擎',
  )
}

/** 导入引擎：本轮只做界面占位，尚未实现具体导入逻辑。 */
function importEngine() {
  useToastStore().push(
    'info',
    '导入引擎（功能预览）',
    '支持接入自定义 MCP 测试引擎的能力正在规划中，当前仅展示入口。',
  )
}

/* ---------- 引擎配置弹窗 ---------- */
const configOpen = ref(false)
const modalMounted = ref(false)
const configEngineId = ref<string>('')

/** 按弹窗所选 ID 读取引擎显示名；未知 ID 使用共享元信息回退。 */
const configEngineName = computed(() => engineMeta(configEngineId.value).name)
/** 当前弹窗对应的引擎条目（版本、可用性等）。 */
const configEngine = computed(
  () => engines.value.find((item) => item.id === configEngineId.value) ?? null,
)
/** 读取弹窗引擎的可用版本字符串；未加载或未报告时为空。 */
const configEngineVersion = computed(() => configEngine.value?.version ?? '')

/** 打开某个引擎的配置弹窗（每个引擎卡片右上角都有入口）。 */
function openEngineConfig(engine: { id: string }): void {
  configEngineId.value = engine.id
  modalMounted.value = true
  configOpen.value = true
}

/** 关闭引擎配置弹窗；不保存配置或变更当前引擎。 */
function closeEngineConfig(): void {
  configOpen.value = false
}

/** 保存按钮当前为预留：只给出反馈，暂不写后端配置。 */
function saveEngineConfig(): void {
  const name = configEngineName.value
  configOpen.value = false
  useToastStore().push(
    'success',
    `${name} 配置已保存`,
    '当前为预留入口：配置项尚未持久化到后端',
  )
}

/** 刷新共享引擎列表：初次挂载复用顶栏已探活缓存，点击刷新按钮时强制重新探活。 */
async function refreshEngines(showToast = false, force = showToast) {
  try {
    if (force) {
      await refreshEnginesBase()
    } else {
      await ensureEnginesLoaded()
    }
    if (showToast) {
      const ready = engines.value.filter((item) => item.available).length
      useToastStore().push(
        'success',
        '引擎状态已刷新',
        `${ready}/${engines.value.length} 个引擎在当前环境就绪`,
      )
    }
  } catch (error) {
    if (showToast) {
      useToastStore().push('danger', '引擎探测失败', describeError(error))
    }
  }
}

onMounted(() => {
  refreshEngines()
})
</script>

<template>
  <section v-spotlight class="card">
    <div class="card-header">
      <div class="card-title-group">
        <Blocks :size="17" class="accent-icon" />
        <div>
          <h2 class="card-title">测试执行引擎</h2>
          <p class="card-sub">
            选择执行测试计划所用的引擎。测试内容与执行引擎已解耦，切换引擎无需改动计划 JSON。
          </p>
        </div>
      </div>
      <div class="mcp-header-status">
        <span v-if="enginesLoading" class="tag tag-neutral">
          <Loader2 :size="12" class="spinning" />
          <span>探测中...</span>
        </span>
        <span v-else-if="activeEngine?.available" class="tag tag-success">
          <CheckCircle2 :size="12" />
          <span>已选引擎就绪</span>
        </span>
        <span v-else class="tag tag-danger">
          <AlertCircle :size="12" />
          <span>已选引擎不可用</span>
        </span>
      </div>
    </div>

    <div class="card-body">
      <!-- 引擎卡片列表 -->
      <div class="engine-list">
        <div
          v-for="item in engines"
          :key="item.id"
          v-spotlight
          class="engine-card"
          :class="{ 'engine-card-active': item.id === activeEngineId }"
          role="button"
          tabindex="0"
          @click="selectEngine(item.id)"
          @keydown.enter.prevent="selectEngine(item.id)"
          @keydown.space.prevent="selectEngine(item.id)"
        >
          <div class="engine-card-head">
            <span class="engine-icon" :class="item.id === 'native' ? 'icon-native' : 'icon-cli'">
              <component :is="item.id === 'native' ? Server : Terminal" :size="15" />
            </span>
            <span class="engine-name">{{ engineMeta(item.id).name }}</span>
            <span class="engine-kind">{{ engineMeta(item.id).kind }}</span>
            <span
              class="engine-dot"
              :class="item.available ? 'dot-ok' : 'dot-bad'"
              :title="item.available ? '就绪' : item.error_kind ?? '不可用'"
            />
            <!-- 每个引擎右上角都有配置入口；详情以弹窗呈现，不挤占页面高度。 -->
            <button
              type="button"
              class="engine-config-btn"
              :title="`配置 ${engineMeta(item.id).name}`"
              @click.stop="openEngineConfig(item)"
            >
              <Settings2 :size="12" />
            </button>
          </div>
          <div class="engine-desc">{{ engineMeta(item.id).description }}</div>
          <div class="engine-meta">
            <span class="mono">{{ item.id }}</span>
            <span class="meta-sep">·</span>
            <span>{{ engineMeta(item.id).transports }}</span>
            <template v-if="item.version">
              <span class="meta-sep">·</span>
              <span class="mono">v{{ item.version }}</span>
            </template>
            <template v-if="!item.available && item.error_kind">
              <span class="meta-sep">·</span>
              <span class="engine-error">{{ item.error_kind }}</span>
            </template>
          </div>
        </div>

        <!-- 导入引擎（界面占位，未实现具体逻辑） -->
        <div
          class="engine-card engine-card-import"
          role="button"
          tabindex="0"
          @click="importEngine"
          @keydown.enter.prevent="importEngine"
        >
          <div class="engine-card-head">
            <span class="engine-icon icon-import">
              <Download :size="15" />
            </span>
            <span class="engine-name">导入引擎</span>
            <span class="engine-kind">预览</span>
          </div>
          <div class="engine-desc">
            接入自定义 MCP 测试引擎（如远端执行器）。当前仅展示入口，导入逻辑尚未实现。
          </div>
          <div class="engine-meta">
            <span>支持 stdio / HTTP MCP 引擎</span>
          </div>
        </div>
      </div>
    </div>

    <div class="card-footer">
      <button
        v-magnetic="{ strength: 0.14, maxOffset: 4 }"
        type="button"
        class="btn btn-ghost"
        :disabled="enginesLoading"
        @click="refreshEngines(true)"
      >
        <Loader2 v-if="enginesLoading" :size="14" class="spinning" />
        <RefreshCw v-else :size="14" />
        <span>{{ enginesLoading ? '正在探测...' : '刷新引擎状态' }}</span>
      </button>
      <div class="flex-fill" />
      <span class="mcp-footer-hint">所选引擎会保存为计划执行与 MCP 调用的默认执行引擎</span>
    </div>
  </section>

  <EngineConfigModal
    v-if="modalMounted"
    v-model:open="configOpen"
    :engine-id="configEngineId"
    :engine-version="configEngineVersion"
    @save="saveEngineConfig"
    @cancel="closeEngineConfig"
  />
</template>

<style scoped>
/* MCP 服务部分 */
.mcp-header-status {
  display: flex;
  align-items: center;
}

/* 引擎选择卡片 */
.engine-list {
  display: grid;
  grid-template-columns: repeat(2, 1fr);
  gap: 10px;
}

.engine-card {
  display: flex;
  flex-direction: column;
  gap: 7px;
  padding: 12px 14px;
  position: relative;
  border-style: solid;
  border-width: var(--ink-border-thin);
  border-color: var(--ink-stroke);
  border-radius: var(--radius-ink-md);
  background: var(--bg-surface);
  text-align: left;
  cursor: pointer;
  transition: border-color 0.15s, background 0.15s;
}

.engine-card:hover {
  border-color: var(--accent-border);
  background: var(--bg-hover);
}

.engine-card:focus-visible {
  outline: 2px solid var(--accent);
  outline-offset: 2px;
}

/* 每个引擎右上角的配置齿轮：与状态圆点同一条视觉线上，点击不触发“选中引擎”。 */
.engine-config-btn {
  display: grid;
  place-items: center;
  width: 22px;
  height: 22px;
  margin-left: 4px;
  border: 1px solid transparent;
  border-radius: 6px;
  background: transparent;
  color: var(--text-tertiary);
  cursor: pointer;
  flex: none;
}

.engine-config-btn:hover {
  border-color: var(--border-default);
  background: var(--bg-surface);
  color: var(--text-primary);
}

.engine-card-active {
  border-color: var(--ink-blue);
  border-width: var(--ink-border-width);
  background: var(--accent-soft);
  box-shadow: none;
}

.engine-card-active:hover {
  background: var(--accent-soft);
}

.engine-card-import {
  border-style: dashed;
  background: var(--bg-canvas);
}

.engine-card-head {
  display: flex;
  align-items: center;
  gap: 7px;
}

.engine-icon {
  display: grid;
  place-items: center;
  width: 26px;
  height: 26px;
  border-radius: var(--radius-sm);
  flex: none;
}

.icon-native {
  background: var(--success-soft);
  color: var(--success);
}

.icon-cli {
  background: var(--accent-soft);
  color: var(--accent);
}

.icon-import {
  background: var(--bg-subtle);
  color: var(--text-tertiary);
}

.engine-name {
  font-size: 12.5px;
  font-weight: 650;
  color: var(--text-primary);
}

.engine-kind {
  font-size: 9.5px;
  padding: 1px 5px;
  border-radius: 4px;
  background: var(--bg-subtle);
  color: var(--text-tertiary);
  font-weight: 500;
}

.engine-dot {
  width: 7px;
  height: 7px;
  border-radius: 50%;
  margin-left: auto;
  flex: none;
}

.dot-ok {
  background: var(--success);
}

.dot-bad {
  background: var(--danger);
}

.engine-desc {
  font-size: 11px;
  color: var(--text-secondary);
  line-height: 1.55;
}

.engine-meta {
  display: flex;
  align-items: center;
  gap: 5px;
  flex-wrap: wrap;
  font-size: 10.5px;
  color: var(--text-tertiary);
}

.meta-sep {
  opacity: 0.5;
}

.engine-error {
  color: var(--danger);
}

.mcp-footer-hint {
  font-size: 11.5px;
  color: var(--text-tertiary);
}
</style>
