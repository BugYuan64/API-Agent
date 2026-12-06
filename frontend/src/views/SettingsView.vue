<script setup lang="ts">
/** 系统设置页：按四类标签（模型与知识、测试与引擎、外观与交互、系统与会话）分区管理全部配置。 */

import { ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import {
  LogOut,
  Palette,
  RotateCw,
  Settings as SettingsIcon,
  Settings2,
  ShieldCheck,
  SlidersHorizontal,
  Sparkles,
} from 'lucide-vue-next'
import KnowledgeBaseSettings from '@/components/KnowledgeBaseSettings.vue'
import TestSettingsFields from '@/components/TestSettingsFields.vue'
import ThemePaletteSettings from '@/components/ThemePaletteSettings.vue'
import BounceText from '@/components/BounceText.vue'
import EngineSettingsCard from '@/components/settings/EngineSettingsCard.vue'
import LlmSettingsCard from '@/components/settings/LlmSettingsCard.vue'
import TestSkillSettingsCard from '@/components/settings/TestSkillSettingsCard.vue'
import AgentMemorySettingsCard from '@/components/settings/AgentMemorySettingsCard.vue'
import '@/components/settings/settingsCard.css'
import { describeError } from '@/api/client'
import { COPY } from '@/lib/copy'
import { resetWorkbench } from '@/lib/workbenchReset'
import { useToastStore } from '@/stores/toasts'
import { vMagnetic, vSpotlight } from '@/directives/pointerEffects'

type SettingsTabId = 'models' | 'testing' | 'appearance' | 'system'

const SETTINGS_TABS: readonly {
  id: SettingsTabId
  label: string
  hint: string
  icon: typeof Sparkles
}[] = [
  { id: 'models', label: '模型与知识', hint: '大模型服务、向量知识库、测试 Skill 与 Agent 全局记忆', icon: Sparkles },
  { id: 'testing', label: '测试与引擎', hint: '执行引擎与各测试工作台默认偏好', icon: SlidersHorizontal },
  { id: 'appearance', label: '外观与交互', hint: '主题预设、亮暗配色与鼠标动效', icon: Palette },
  { id: 'system', label: '系统与会话', hint: '运行环境、重置偏好与会话管理', icon: ShieldCheck },
]

function parseTabId(raw: unknown): SettingsTabId | null {
  const val = Array.isArray(raw) ? raw[0] : raw
  if (val === 'models' || val === 'testing' || val === 'appearance' || val === 'system') {
    return val
  }
  return null
}

function resolveOptionalRoute() {
  if (typeof useRoute !== 'function') return null
  try {
    return useRoute()
  } catch {
    return null
  }
}

const optionalRoute = resolveOptionalRoute()

function resolveInitialTab(): SettingsTabId {
  const fromRoute = parseTabId(optionalRoute?.query?.tab)
  if (fromRoute) return fromRoute
  if (typeof window === 'undefined') return 'models'
  return parseTabId(new URLSearchParams(window.location.search).get('tab')) ?? 'models'
}

const activeTab = ref<SettingsTabId>(resolveInitialTab())

if (optionalRoute) {
  watch(
    () => optionalRoute.query.tab,
    nextTab => {
      const parsed = parseTabId(nextTab)
      if (parsed) activeTab.value = parsed
    },
  )
}

function selectTab(tabId: SettingsTabId) {
  activeTab.value = tabId
}

function handleTabKeydown(event: KeyboardEvent, index: number) {
  let nextIndex = index
  if (event.key === 'ArrowRight') nextIndex = (index + 1) % SETTINGS_TABS.length
  else if (event.key === 'ArrowLeft') nextIndex = (index - 1 + SETTINGS_TABS.length) % SETTINGS_TABS.length
  else if (event.key === 'Home') nextIndex = 0
  else if (event.key === 'End') nextIndex = SETTINGS_TABS.length - 1
  else return
  event.preventDefault()
  const target = SETTINGS_TABS[nextIndex]
  activeTab.value = target.id
  const el = document.getElementById(`settings-tab-${target.id}`)
  el?.focus()
}

/** 退出登录：当前仅做交互响应与视觉反馈，不做具体账号注销或跳转 */
function handleLogout() {
  useToastStore().push(
    'info',
    '已退出当前工作会话',
    '当前系统运行在本地单机模式，无远程账号状态。',
  )
}

/** 只重置浏览器内的工作台偏好，重新加载后统一读取默认值。 */
async function resetLocalPreferences() {
  if (!window.confirm(COPY.workbenchReset.confirm)) return
  try {
    await resetWorkbench(window.localStorage, window.caches)
    window.location.reload()
  } catch (error) {
    useToastStore().push('danger', COPY.workbenchReset.failed, describeError(error))
  }
}
</script>

<template>
  <div class="settings-page scroll-y">
    <div class="settings-container">
      <div class="page-head">
        <div class="head-icon">
          <SettingsIcon :size="20" />
        </div>
        <div>
          <h1 class="page-title"><BounceText :text="COPY.navigation.systemSettings" :base-delay="90" :step-ms="34" /></h1>
          <p class="page-desc">
            按模型与知识、测试与引擎、外观与交互、系统与会话四类分区配置本地工作台。
          </p>
        </div>
      </div>

      <!-- 四类系统设置标签页导航 -->
      <nav
        class="settings-tabs"
        role="tablist"
        aria-label="系统设置分类"
        data-testid="settings-tabs"
      >
        <button
          v-for="(tab, idx) in SETTINGS_TABS"
          :id="`settings-tab-${tab.id}`"
          :key="tab.id"
          type="button"
          role="tab"
          class="settings-tab"
          :class="{ 'is-active': activeTab === tab.id }"
          :aria-selected="activeTab === tab.id"
          :aria-controls="`settings-panel-${tab.id}`"
          :tabindex="activeTab === tab.id ? 0 : -1"
          :title="tab.hint"
          :data-testid="`settings-tab-${tab.id}`"
          @click="selectTab(tab.id)"
          @keydown="handleTabKeydown($event, idx)"
        >
          <component :is="tab.icon" :size="15" aria-hidden="true" />
          <span>{{ tab.label }}</span>
        </button>
      </nav>

      <!-- 标签 1：模型与知识 -->
      <div
        v-show="activeTab === 'models'"
        id="settings-panel-models"
        role="tabpanel"
        aria-labelledby="settings-tab-models"
        :hidden="activeTab !== 'models'"
        class="settings-panel"
        data-testid="settings-panel-models"
      >
        <!-- 大模型服务配置 -->
        <LlmSettingsCard />

        <!-- 向量知识库准备与构建 -->
        <section v-spotlight class="card" aria-labelledby="kb-card-title">
          <div class="card-header">
            <div class="card-title-group">
              <Sparkles :size="17" class="accent-icon" />
              <div>
                <h2 id="kb-card-title" class="card-title">Agent 向量知识库</h2>
                <p class="card-sub">
                  覆盖 API-Agent 全部功能与使用方法的知识库，配置向量模型后可一键构建向量索引。
                </p>
              </div>
            </div>
          </div>
          <div class="card-body"><KnowledgeBaseSettings /></div>
        </section>

        <!-- 测试 Skill（默认系统测试方法） -->
        <TestSkillSettingsCard />

        <!-- Agent 全局记忆（全站唯一，跨页面生效） -->
        <AgentMemorySettingsCard />
      </div>

      <!-- 标签 2：测试与引擎 -->
      <div
        v-show="activeTab === 'testing'"
        id="settings-panel-testing"
        role="tabpanel"
        aria-labelledby="settings-tab-testing"
        :hidden="activeTab !== 'testing'"
        class="settings-panel"
        data-testid="settings-panel-testing"
      >
        <!-- 测试执行引擎与详情弹窗 -->
        <EngineSettingsCard />

        <!-- 工作台设置 -->
        <section v-spotlight class="card" aria-labelledby="test-workbench-settings">
          <div class="card-header">
            <div class="card-title-group">
              <div>
                <h2 id="test-workbench-settings" class="card-title">工作台设置</h2>
                <p class="card-sub">与测试页共用配置，修改后自动保存在当前浏览器。</p>
              </div>
            </div>
            <button v-magnetic type="button" class="btn btn-ghost btn-sm" @click="resetLocalPreferences">
              <RotateCw :size="14" />{{ COPY.workbenchReset.action }}
            </button>
          </div>
          <div class="card-body workbench-settings">
            <fieldset><legend>项目工作台</legend><TestSettingsFields group="workbench" /></fieldset>
            <fieldset><legend>{{ COPY.navigation.request }}</legend><TestSettingsFields group="console" /></fieldset>
            <fieldset><legend>长连接测试</legend><TestSettingsFields group="websocket" /></fieldset>
          </div>
        </section>
      </div>

      <!-- 标签 3：外观与交互 -->
      <div
        v-show="activeTab === 'appearance'"
        id="settings-panel-appearance"
        role="tabpanel"
        aria-labelledby="settings-tab-appearance"
        :hidden="activeTab !== 'appearance'"
        class="settings-panel"
        data-testid="settings-panel-appearance"
      >
        <!-- 外观与配色 -->
        <section v-spotlight class="card" aria-labelledby="appearance-settings-title">
          <div class="card-header">
            <div class="card-title-group">
              <Settings2 :size="17" class="accent-icon" />
              <div>
                <h2 id="appearance-settings-title" class="card-title">外观、配色与鼠标动效</h2>
                <p class="card-sub">选择精选主题预设、精细调整亮暗配色，并自由开关阻尼光标与指针交互动效。</p>
              </div>
            </div>
          </div>
          <div class="card-body"><ThemePaletteSettings /></div>
        </section>
      </div>

      <!-- 标签 4：系统与会话 -->
      <div
        v-show="activeTab === 'system'"
        id="settings-panel-system"
        role="tabpanel"
        aria-labelledby="settings-tab-system"
        :hidden="activeTab !== 'system'"
        class="settings-panel"
        data-testid="settings-panel-system"
      >
        <!-- 本地偏好维护 -->
        <section v-spotlight class="card" aria-labelledby="local-prefs-title">
          <div class="card-header">
            <div class="card-title-group">
              <RotateCw :size="17" class="accent-icon" />
              <div>
                <h2 id="local-prefs-title" class="card-title">本地工作台偏好</h2>
                <p class="card-sub">
                  恢复默认分栏尺寸、测试参数与浏览器缓存偏好（不影响数据库中的历史测试记录与项目）。
                </p>
              </div>
            </div>
          </div>
          <div class="card-body">
            <div class="session-info-row">
              <div>
                <div class="session-label">恢复默认本地偏好</div>
                <div class="session-desc">清空当前浏览器保存的布局与测试页设置后自动刷新页面</div>
              </div>
              <button v-magnetic type="button" class="btn btn-sm" @click="resetLocalPreferences">
                <RotateCw :size="14" />
                <span>{{ COPY.workbenchReset.action }}</span>
              </button>
            </div>
          </div>
        </section>

        <!-- 账户与会话操作 -->
        <section v-spotlight class="card" aria-labelledby="session-card-title">
          <div class="card-header">
            <div class="card-title-group">
              <LogOut :size="17" class="danger-icon" />
              <div>
                <h2 id="session-card-title" class="card-title">会话与操作</h2>
                <p class="card-sub">
                  管理当前本地客户端的会话状态。
                </p>
              </div>
            </div>
          </div>
          <div class="card-body">
            <div class="session-info-row">
              <div>
                <div class="session-label">当前运行环境</div>
                <div class="session-desc">API-Agent 单进程本地工作台（无需外部身份认证）</div>
              </div>
              <button
                v-magnetic
                type="button"
                class="btn btn-danger"
                @click="handleLogout"
              >
                <LogOut :size="14" />
                <span>退出登录</span>
              </button>
            </div>
          </div>
        </section>
      </div>
    </div>
  </div>
</template>

<style scoped>
/* 设置页是长表单，必须能纵向滚动。
   此前用 `display:flex` + `height:100%`，内部内容会超出容器却不让外层滚动
   （scrollHeight 恒等于 clientHeight），导致下半部分内容不可见、按钮点不到。 */
.settings-page {
  padding: 24px 20px 64px;
  min-height: 100%;
  box-sizing: border-box;
}

.workbench-settings { display: grid; gap: 12px; }
.workbench-settings fieldset { margin: 0; min-width: 0; padding: 8px 12px 12px; border: 1px solid var(--border-subtle); border-radius: var(--radius-md); }
.workbench-settings legend { padding-inline: 4px; font-weight: 600; }

.settings-container {
  width: 100%;
  max-width: 820px;
  margin: 0 auto;
  display: flex;
  flex-direction: column;
  gap: 18px;
}

.page-head {
  display: flex;
  align-items: flex-start;
  gap: 12px;
  margin-bottom: 2px;
}

.head-icon {
  display: grid;
  place-items: center;
  width: 36px;
  height: 36px;
  border-radius: var(--radius-md);
  background: var(--control-gradient);
  border: 1px solid var(--border-default);
  color: var(--text-primary);
  flex: none;
}

.page-title {
  margin: 0;
  font-size: 17px;
  font-weight: 650;
  letter-spacing: -0.015em;
  color: var(--text-primary);
}

.page-desc {
  margin: 4px 0 0;
  font-size: 12px;
  color: var(--text-tertiary);
  line-height: 1.6;
}

/* 四类系统设置标签栏 */
.settings-tabs {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 6px;
  padding: 5px;
  background: var(--bg-rail);
  border: var(--ink-border-width) solid var(--ink-stroke);
  border-radius: var(--radius-ink-md);
}

.settings-tab {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 7px;
  height: 36px;
  padding: 0 12px;
  border: 1.5px solid transparent;
  border-radius: var(--radius-ink-sm);
  background: transparent;
  color: var(--text-secondary);
  font-size: 13px;
  font-weight: 550;
  white-space: nowrap;
  cursor: pointer;
  transition:
    background var(--motion-fast) var(--ease-out),
    border-color var(--motion-fast) var(--ease-out),
    color var(--motion-fast) var(--ease-out);
}

.settings-tab:hover:not(.is-active) {
  background: var(--bg-subtle);
  color: var(--text-primary);
}

.settings-tab.is-active {
  background: var(--bg-surface);
  border-color: var(--accent);
  color: var(--accent);
  font-weight: 650;
}

.settings-panel {
  display: flex;
  flex-direction: column;
  gap: 20px;
}

@media (max-width: 640px) {
  .settings-tabs {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
}

/* 退出登录行 */
.session-info-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
}

.session-label {
  font-size: 13px;
  font-weight: 600;
  color: var(--text-primary);
}

.session-desc {
  font-size: 11.5px;
  color: var(--text-tertiary);
  margin-top: 2px;
}
</style>
