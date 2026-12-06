<script setup lang="ts">
/** 应用顶栏：依赖健康检查 API、引擎共享选择和图标组件，分别显示管理后端及执行引擎状态。探测失败显示未知或异常状态，不替代各页面的业务错误提示。 */

import { computed, onMounted, ref, watch } from 'vue'
import { Activity, ChevronRight, RefreshCw, ServerCog, Settings as SettingsIcon } from 'lucide-vue-next'
import { engineStatus, getHealth } from '@/api/endpoints'
import type { EngineStatus } from '@/api/types'
import { COPY } from '@/lib/copy'
import { engineMeta, useEngineSelection } from '@/lib/engines'
import BounceText from '@/components/BounceText.vue'
import { vMagnetic } from '@/directives/pointerEffects'

/** 顶栏展示两个真实状态：管理后端是否存活、执行引擎是否可用。
 *  两者都失败时界面仍可用（页面会各自提示），但用户能立刻知道问题出在哪一层。 */
const healthError = ref(false)
const engine = ref<EngineStatus | null>(null)
const loading = ref(false)
let engineProbeSeq = 0

/** 顶栏显示“当前选中的引擎”及其状态，而不是写死某一个引擎名称。 */
const { selected: selectedEngine, activeEngine, refresh: refreshEngineList } = useEngineSelection()

/** 仅按当前选中引擎重新探测状态与版本号，先同步已拉取的列表快照避免切换时版本号停滞或闪烁，并用单调序号屏蔽乱序返回。 */
async function refreshSelectedEngine(target: string = selectedEngine.value) {
  const seq = ++engineProbeSeq
  const cached = activeEngine?.value?.id === target ? activeEngine.value : null
  engine.value = cached
  try {
    const result = await engineStatus(target)
    if (seq === engineProbeSeq && selectedEngine.value === target) {
      engine.value = result
    }
  } catch {
    if (seq === engineProbeSeq && selectedEngine.value === target) {
      engine.value = cached
    }
  }
}

/** 刷新引擎列表后并行探测管理后端和所选引擎；探测失败各自映射为异常或未知。始终同步列表并解除 loading。 */
async function refresh() {
  loading.value = true
  try {
    // 每次主动刷新或首次挂载都先同步引擎列表（含服务端默认值与最新版本号），
    // 再按当前选中项实时探活，确保切换引擎或重测后顶栏版本号保持一致。
    try {
      await refreshEngineList()
    } catch {
      // 引擎列表刷新失败时仍继续探测健康检查与单引擎状态，避免阻塞顶栏。
    }
    const target = selectedEngine.value
    const cached = activeEngine?.value?.id === target ? activeEngine.value : null
    if (cached) {
      engine.value = cached
    }
    const seq = ++engineProbeSeq
    const [healthResult, engineResult] = await Promise.allSettled([
      getHealth(),
      engineStatus(target),
    ])
    healthError.value = healthResult.status === 'rejected'
    if (seq === engineProbeSeq && selectedEngine.value === target) {
      engine.value = engineResult.status === 'fulfilled' ? engineResult.value : cached
    }
  } finally {
    loading.value = false
  }
}

watch(selectedEngine, (next, prev) => {
  if (next !== prev) {
    void refreshSelectedEngine(next)
  }
})

if (activeEngine) {
  watch(activeEngine, (next) => {
    if (next && next.id === selectedEngine.value) {
      engine.value = next
    }
  })
}

/** 结合当前引擎元信息与探测结果生成名称、不可用或未知标签；只在已有版本时追加版本号。 */
const engineLabel = computed(() => {
  const name = engineMeta(selectedEngine.value).name
  if (!engine.value) return `${name} 状态未知`
  if (!engine.value.available) return `${name} 不可用`
  return engine.value.version ? `${name} v${engine.value.version}` : name
})

/** 将当前引擎探测结果转换为展示色调；没有结果为 neutral，不可用为 warning。 */
const engineTone = computed(() => {
  if (!engine.value) return 'neutral'
  return engine.value.available ? 'success' : 'warning'
})

onMounted(refresh)
</script>

<template>
  <header class="topbar">
    <div class="crumbs">
      <span class="crumb-root">
        <BounceText
          :text="COPY.app.name"
          :play-key="$route.path ?? String($route.meta.title ?? 'console')"
          :base-delay="20"
          :step-ms="28"
        />
      </span>
      <ChevronRight
        :key="`sep-${$route.path ?? String($route.meta.title ?? 'console')}`"
        class="crumb-sep topbar-sep-pop"
        style="--pop-delay: 155ms"
        :size="13"
        aria-hidden="true"
      />
      <span class="crumb-current">
        <BounceText
          :text="String($route.meta.title ?? '控制台')"
          :play-key="$route.path ?? String($route.meta.title ?? 'console')"
          :base-delay="175"
          :step-ms="36"
        />
      </span>
    </div>

    <div class="status">
      <div class="pill" :class="healthError ? 'pill-danger' : 'pill-success'" :title="healthError ? '后端未连接' : '后端在线'" :aria-label="healthError ? '后端未连接' : '后端在线'">
        <Activity
          :key="`health-icon-${$route.path ?? String($route.meta.title ?? 'console')}`"
          class="topbar-sep-pop"
          style="--pop-delay: 200ms"
          :size="12"
        />
        <span>
          <BounceText
            :text="healthError ? '后端未连接' : '后端在线'"
            :play-key="$route.path ?? String($route.meta.title ?? 'console')"
            :base-delay="220"
            :step-ms="28"
          />
        </span>
      </div>
      <div class="pill" :class="`pill-${engineTone}`" :title="engineLabel" :aria-label="engineLabel">
        <ServerCog
          :key="`engine-icon-${$route.path ?? String($route.meta.title ?? 'console')}`"
          class="topbar-sep-pop"
          style="--pop-delay: 275ms"
          :size="12"
        />
        <span>
          <BounceText
            :text="engineLabel"
            :play-key="$route.path ?? String($route.meta.title ?? 'console')"
            :base-delay="295"
            :step-ms="20"
          />
        </span>
      </div>
      <button
        v-magnetic="{ strength: 0.2, maxOffset: 4 }"
        class="btn btn-ghost btn-icon"
        title="刷新状态"
        :disabled="loading"
        @click="refresh"
      >
        <RefreshCw :size="14" :class="{ spinning: loading }" />
      </button>
      <RouterLink
        v-magnetic="{ strength: 0.2, maxOffset: 4 }"
        to="/settings"
        class="btn btn-ghost btn-icon"
        title="系统设置与大模型配置"
      >
        <SettingsIcon :size="14" />
      </RouterLink>
    </div>
  </header>
</template>

<style scoped>
.topbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
  height: var(--topbar-height);
  flex: none;
  padding: 0 18px;
  background: var(--bg-surface);
  border-bottom: 1.5px solid var(--border-subtle);
  overflow: visible;
}

.crumbs {
  display: flex;
  align-items: center;
  gap: 7px;
  font-size: 12.5px;
  min-width: 0;
}

.crumb-root {
  white-space: nowrap;
  color: var(--text-tertiary);
  padding-block: 14px;
  margin-block: -14px;
}

.crumb-sep {
  color: var(--border-strong);
  flex: none;
}

.crumb-current {
  font-weight: 600;
  color: var(--text-primary);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
  padding-block: 14px;
  margin-block: -14px;
}

.status {
  display: flex;
  align-items: center;
  gap: 6px;
  flex: none;
}

.pill {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  height: 24px;
  padding: 0 8px;
  border-radius: var(--radius-ink-pill);
  font-size: 11px;
  font-weight: 550;
  border-style: solid;
  border-width: 1.4px 1.2px 1.6px 1.3px;
  border-color: transparent;
}

.pill-success {
  color: var(--success);
}

.pill-warning {
  background: var(--warning-soft);
  color: var(--warning);
  border-color: var(--warning-border);
}

.pill-danger {
  background: var(--danger-soft);
  color: var(--danger);
  border-color: var(--danger-border);
}

.pill-neutral {
  color: var(--text-secondary);
}

.status > .btn-icon { width: 27px; height: 27px; }

@media (max-width: 800px) {
  .topbar { padding: 0 12px; gap: 8px; }
  .crumb-root, .crumb-sep { display: none; }
  .status { gap: 4px; }
  .pill { padding: 0 6px; font-size: 10.5px; }
}

@media (max-width: 600px) {
  .pill span { display: none; }
  .pill { width: 26px; justify-content: center; }
}
</style>
