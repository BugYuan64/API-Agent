<script setup lang="ts">
/**
 * 固定紧凑型图标侧边栏：始终保持收起图标态（无展开形态），
 * 顶部保留项目信号动画 Logo（点击返回首页展示），主导航按钮与主题切换按钮紧邻排布，
 * 仅在鼠标悬浮对应图标时在右侧弹出统一样式的功能介绍气泡，并自动防边缘裁切定位。
 */
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch, type Component } from 'vue'
import { RouterLink, useRoute } from 'vue-router'
import {
  Braces,
  Cable,
  Cpu,
  History,
  ListTree,
  Moon,
  Settings as SettingsIcon,
  Sun,
} from 'lucide-vue-next'
import ProjectLogo from './ProjectLogo.vue'
import { readTheme, transitionTheme, writeTheme } from '@/lib/appearance'
import { COPY } from '@/lib/copy'
import { vMagnetic } from '@/directives/pointerEffects'

type NavRoutePath =
  | '/workbench'
  | '/request'
  | '/long-connection'
  | '/model-testing'
  | '/history'
  | '/settings'

type SidebarTooltipKey = NavRoutePath | 'theme'

interface NavItem {
  to: NavRoutePath
  label: string
  groupLabel?: string
  description: string
  icon: Component
}

interface NavGroup {
  id: string
  label: string
  items: NavItem[]
}

interface SidebarTooltipContent {
  title: string
  group?: string
  description: string
}

const TOOLTIP_ID = 'sidebar-nav-tooltip'
const TOOLTIP_SHOW_DELAY_MS = 160
const TOOLTIP_HIDE_DELAY_MS = 90
const TOOLTIP_EDGE_PADDING_PX = 10
const TOOLTIP_ARROW_PADDING_PX = 14

/** 固定紧凑侧栏的按类别分组导航入口；顶部 Logo 已承担首页入口，此处不再重复放置首页图标。 */
const navGroups: NavGroup[] = [
  {
    id: 'project',
    label: COPY.navigation.projectAcceptance,
    items: [
      {
        to: '/workbench',
        label: COPY.navigation.workbench,
        groupLabel: COPY.navigation.projectAcceptance,
        description: COPY.sidebarTooltips.workbench,
        icon: ListTree,
      },
    ],
  },
  {
    id: 'single-tests',
    label: COPY.navigation.singleTests,
    items: [
      {
        to: '/request',
        label: COPY.navigation.request,
        groupLabel: COPY.navigation.singleTests,
        description: COPY.sidebarTooltips.request,
        icon: Braces,
      },
      {
        to: '/long-connection',
        label: COPY.navigation.websocket,
        groupLabel: COPY.navigation.singleTests,
        description: COPY.sidebarTooltips.websocket,
        icon: Cable,
      },
    ],
  },
  {
    id: 'model-testing',
    label: COPY.navigation.modelTesting,
    items: [
      {
        to: '/model-testing',
        label: COPY.navigation.modelTesting,
        groupLabel: COPY.navigation.modelTesting,
        description: COPY.sidebarTooltips.modelTesting,
        icon: Cpu,
      },
    ],
  },
  {
    id: 'records',
    label: COPY.navigation.records,
    items: [
      {
        to: '/history',
        label: COPY.navigation.executionResults,
        groupLabel: COPY.navigation.records,
        description: COPY.sidebarTooltips.executionResults,
        icon: History,
      },
    ],
  },
  {
    id: 'settings',
    label: COPY.navigation.settings,
    items: [
      {
        to: '/settings',
        label: COPY.navigation.systemSettings,
        groupLabel: COPY.navigation.settings,
        description: COPY.sidebarTooltips.systemSettings,
        icon: SettingsIcon,
      },
    ],
  },
]

const navItems: NavItem[] = navGroups.flatMap((group) => group.items)

const navTooltipByPath = new Map<NavRoutePath, SidebarTooltipContent>(
  navItems.map((item) => [
    item.to,
    {
      title: item.label,
      group: item.groupLabel,
      description: item.description,
    },
  ]),
)

const route = useRoute()
const theme = ref(readTheme())

const sidebarRef = ref<HTMLElement | null>(null)
const tooltipRef = ref<HTMLElement | null>(null)
const activeTooltipKey = ref<SidebarTooltipKey | null>(null)
const tooltipVisible = ref(false)
const tooltipTop = ref(0)
const tooltipArrowTop = ref<number | null>(null)

let activeTooltipTarget: HTMLElement | null = null
let showTimer: ReturnType<typeof setTimeout> | null = null
let hideTimer: ReturnType<typeof setTimeout> | null = null
let tooltipSeq = 0

/** 根据当前激活的侧栏入口或主题状态派生气泡标题与功能简介，确保主题切换后文案即时更新。 */
const activeTooltip = computed<SidebarTooltipContent | null>(() => {
  if (!activeTooltipKey.value) return null
  if (activeTooltipKey.value === 'theme') {
    const isDark = theme.value === 'dark'
    return {
      title: isDark ? '切换亮色主题' : '切换暗色主题',
      group: '外观',
      description: isDark ? COPY.sidebarTooltips.themeToLight : COPY.sidebarTooltips.themeToDark,
    }
  }
  return navTooltipByPath.get(activeTooltipKey.value) ?? null
})

/** 按路径识别当前入口：/projects/:projectId 与 /workbench 归属于「工作台」，精确 /projects 由顶部 Logo 标识。 */
const isActive = (to: string) => {
  if (to === '/workbench') {
    return (
      route.path === '/workbench' ||
      route.path.startsWith('/workbench/') ||
      route.path.startsWith('/projects/')
    )
  }
  return route.path === to || route.path.startsWith(`${to}/`)
}

const isHomeActive = computed(() => route.path === '/projects')

function clearTooltipTimers(): void {
  if (showTimer !== null) {
    clearTimeout(showTimer)
    showTimer = null
  }
  if (hideTimer !== null) {
    clearTimeout(hideTimer)
    hideTimer = null
  }
}

/** 计算悬浮气泡相对侧栏的纵向坐标与左侧指针偏移，靠近顶/底边缘时自动夹紧。 */
function positionTooltip(target: HTMLElement | null): void {
  const sidebarEl = sidebarRef.value
  const tipEl = tooltipRef.value
  if (!sidebarEl || !target || !tipEl) return

  const sidebarRect = sidebarEl.getBoundingClientRect()
  const targetRect = target.getBoundingClientRect()
  if (sidebarRect.height <= 0 || targetRect.height <= 0) {
    tooltipTop.value = 0
    tooltipArrowTop.value = null
    return
  }

  const tipHeight = tipEl.offsetHeight || tipEl.getBoundingClientRect().height
  const itemCenterY = targetRect.top - sidebarRect.top + targetRect.height / 2
  const desiredTop = itemCenterY - tipHeight / 2
  const maxTop = Math.max(
    TOOLTIP_EDGE_PADDING_PX,
    sidebarRect.height - tipHeight - TOOLTIP_EDGE_PADDING_PX,
  )
  const clampedTop = Math.max(TOOLTIP_EDGE_PADDING_PX, Math.min(maxTop, desiredTop))
  const maxArrowTop = Math.max(TOOLTIP_ARROW_PADDING_PX, tipHeight - TOOLTIP_ARROW_PADDING_PX)
  const arrowTop = Math.max(
    TOOLTIP_ARROW_PADDING_PX,
    Math.min(maxArrowTop, itemCenterY - clampedTop),
  )

  tooltipTop.value = Math.round(clampedTop)
  tooltipArrowTop.value = Math.round(arrowTop)
}

function hideTooltipImmediately(): void {
  clearTooltipTimers()
  tooltipSeq += 1
  tooltipVisible.value = false
  activeTooltipTarget = null
}

async function activateTooltip(key: SidebarTooltipKey, target: HTMLElement | null): Promise<void> {
  const seq = ++tooltipSeq
  activeTooltipKey.value = key
  activeTooltipTarget = target
  await nextTick()
  if (seq !== tooltipSeq || activeTooltipKey.value !== key) return
  positionTooltip(target)
  tooltipVisible.value = true
}

function onItemPointerEnter(key: SidebarTooltipKey, event: MouseEvent): void {
  clearTooltipTimers()
  const target = event.currentTarget as HTMLElement | null
  if (tooltipVisible.value) {
    void activateTooltip(key, target)
    return
  }
  showTimer = setTimeout(() => {
    showTimer = null
    void activateTooltip(key, target)
  }, TOOLTIP_SHOW_DELAY_MS)
}

function onItemPointerLeave(): void {
  if (showTimer !== null) {
    clearTimeout(showTimer)
    showTimer = null
  }
  if (!tooltipVisible.value) return
  hideTimer = setTimeout(() => {
    hideTimer = null
    tooltipSeq += 1
    tooltipVisible.value = false
    activeTooltipTarget = null
  }, TOOLTIP_HIDE_DELAY_MS)
}

function onItemPointerDown(): void {
  hideTooltipImmediately()
}

function onVisibilityChange(): void {
  if (document.hidden) {
    hideTooltipImmediately()
  }
}

function onDocumentKeydown(event: KeyboardEvent): void {
  if (event.key === 'Escape' && tooltipVisible.value) {
    hideTooltipImmediately()
  }
}

/** 点击侧边栏 Logo 始终回到首页（/projects）；若已在首页则平滑回到顶部。 */
function handleBrandClick(): void {
  hideTooltipImmediately()
  if (route.path === '/projects') {
    const homeScroller =
      document.querySelector<HTMLElement>('.showcase-home') ??
      document.querySelector<HTMLElement>('main.content')
    homeScroller?.scrollTo?.({ top: 0, behavior: 'smooth' })
  }
}

function toggleTheme(event?: MouseEvent): void {
  const target = event?.currentTarget as HTMLElement | null
  const bounds = target?.getBoundingClientRect()
  document.documentElement.style?.setProperty('--theme-origin-x', `${bounds ? bounds.left + bounds.width / 2 : 32}px`)
  document.documentElement.style?.setProperty('--theme-origin-y', `${bounds ? bounds.top + bounds.height / 2 : 32}px`)
  theme.value = theme.value === 'dark' ? 'light' : 'dark'
}

watch(theme, (value) => {
  transitionTheme(value)
  writeTheme(value)
  if (tooltipVisible.value && activeTooltipKey.value === 'theme') {
    void nextTick(() => positionTooltip(activeTooltipTarget))
  }
})

let themeObserver: MutationObserver | null = null

function syncDocumentTheme(): void {
  const active = document.documentElement.dataset.theme
  if ((active === 'light' || active === 'dark') && active !== theme.value) {
    theme.value = active
  }
}

onMounted(() => {
  if (typeof MutationObserver !== 'undefined') {
    themeObserver = new MutationObserver(syncDocumentTheme)
    themeObserver.observe(document.documentElement, { attributes: true, attributeFilter: ['data-theme'] })
  }
  window.addEventListener('keydown', onDocumentKeydown)
  window.addEventListener('blur', hideTooltipImmediately)
  window.addEventListener('focus', hideTooltipImmediately)
  window.addEventListener('resize', hideTooltipImmediately)
  document.addEventListener('visibilitychange', onVisibilityChange)
})

onBeforeUnmount(() => {
  clearTooltipTimers()
  themeObserver?.disconnect()
  themeObserver = null
  window.removeEventListener('keydown', onDocumentKeydown)
  window.removeEventListener('blur', hideTooltipImmediately)
  window.removeEventListener('focus', hideTooltipImmediately)
  window.removeEventListener('resize', hideTooltipImmediately)
  document.removeEventListener('visibilitychange', onVisibilityChange)
})
</script>

<template>
  <aside
    ref="sidebarRef"
    class="sidebar sidebar-compact"
    aria-label="应用侧边栏"
    @mouseleave="hideTooltipImmediately"
  >
    <div class="brand">
      <RouterLink
        to="/projects"
        class="brand-trigger"
        :class="{ 'brand-trigger-active': isHomeActive }"
        :aria-label="`${COPY.app.name}，返回首页展示`"
        :aria-current="isHomeActive ? 'page' : undefined"
        @mouseenter="hideTooltipImmediately"
        @focus="hideTooltipImmediately"
        @click="handleBrandClick"
      >
        <span class="brand-logo-wrap" aria-hidden="true">
          <ProjectLogo :size="32" />
        </span>
        <span class="brand-tooltip" role="tooltip">
          <span class="brand-tooltip-name">API-Agent · {{ COPY.app.name }}</span>
          <span class="brand-tooltip-desc">{{ COPY.sidebarTooltips.brand }}</span>
          <span class="brand-tooltip-hint">点击返回首页展示</span>
        </span>
      </RouterLink>
    </div>

    <nav class="nav scroll-y" aria-label="主导航" @scroll.passive="hideTooltipImmediately">
      <template v-for="(group, groupIdx) in navGroups" :key="group.id">
        <span
          v-if="groupIdx > 0"
          class="nav-divider"
          role="separator"
          aria-hidden="true"
        />
        <div class="nav-group" :data-nav-group="group.id" role="group" :aria-label="group.label">
          <RouterLink
            v-for="item in group.items"
            :key="item.to"
            :to="item.to"
            class="nav-item"
            :class="{ 'nav-item-active': isActive(item.to) }"
            :aria-label="item.label"
            :aria-describedby="tooltipVisible && activeTooltipKey === item.to ? TOOLTIP_ID : undefined"
            :aria-current="isActive(item.to) ? 'page' : undefined"
            @mouseenter="onItemPointerEnter(item.to, $event)"
            @mouseleave="onItemPointerLeave"
            @pointerdown="onItemPointerDown"
            @click="hideTooltipImmediately"
          >
            <span class="sidebar-icon" aria-hidden="true">
              <component :is="item.icon" :size="17" :stroke-width="1.85" />
            </span>
          </RouterLink>
        </div>
      </template>

      <span class="nav-divider" role="separator" aria-hidden="true" />

      <div class="nav-group" data-nav-group="appearance" role="group" aria-label="外观">
        <button
          v-magnetic="{ strength: 0.14, maxOffset: 3 }"
          class="nav-item sidebar-control"
          type="button"
          :aria-label="theme === 'dark' ? '切换亮色主题' : '切换暗色主题'"
          :aria-describedby="tooltipVisible && activeTooltipKey === 'theme' ? TOOLTIP_ID : undefined"
          @mouseenter="onItemPointerEnter('theme', $event)"
          @mouseleave="onItemPointerLeave"
          @pointerdown="onItemPointerDown"
          @click="toggleTheme"
        >
          <span class="sidebar-icon" aria-hidden="true">
            <Sun v-if="theme === 'dark'" :size="17" :stroke-width="1.85" />
            <Moon v-else :size="17" :stroke-width="1.85" />
          </span>
        </button>
      </div>
    </nav>

    <div
      :id="TOOLTIP_ID"
      ref="tooltipRef"
      class="sidebar-tooltip"
      :class="{ 'is-visible': tooltipVisible && activeTooltip !== null }"
      role="tooltip"
      :aria-hidden="!tooltipVisible || activeTooltip === null"
      :style="{
        top: `${tooltipTop}px`,
        '--tooltip-arrow-top': tooltipArrowTop !== null ? `${tooltipArrowTop}px` : '50%',
      }"
    >
      <template v-if="activeTooltip">
        <div class="sidebar-tooltip-head">
          <span class="sidebar-tooltip-title">{{ activeTooltip.title }}</span>
          <span v-if="activeTooltip.group" class="sidebar-tooltip-group">{{ activeTooltip.group }}</span>
        </div>
        <p class="sidebar-tooltip-desc">{{ activeTooltip.description }}</p>
      </template>
    </div>
  </aside>
</template>

<style scoped>
.sidebar {
  position: relative;
  z-index: 30;
  display: flex;
  flex: none;
  flex-direction: column;
  align-items: center;
  width: var(--sidebar-collapsed-width);
  height: 100%;
  overflow: visible;
  color: var(--text-primary);
  background: var(--bg-sidebar, var(--bg-surface));
  transition: background 560ms ease, color 560ms ease;
}

.brand {
  position: relative;
  z-index: 40;
  display: flex;
  flex: none;
  align-items: center;
  justify-content: center;
  width: 100%;
  height: calc(var(--topbar-height) + 14px);
  overflow: visible;
}

.brand-trigger {
  position: relative;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  padding: 3px;
  border: 1.5px solid transparent;
  border-radius: var(--radius-ink-sm);
  background: transparent;
  cursor: pointer;
  transition: border-color 180ms ease, background 180ms ease;
}

.brand-trigger-active {
  border-color: var(--accent);
  background: var(--accent-soft);
}

.brand-logo-wrap {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  transform: scale(1);
  transition: transform 240ms cubic-bezier(.22,.75,.2,1);
}

.brand-trigger:hover .brand-logo-wrap {
  transform: scale(1.06);
}

.brand-trigger:active .brand-logo-wrap {
  transform: scale(0.95);
}

.brand-trigger:focus-visible {
  outline: 2px solid var(--accent);
  outline-offset: 3px;
}

.brand-tooltip,
.sidebar-tooltip {
  position: absolute;
  z-index: 60;
  display: flex;
  flex-direction: column;
  gap: 4px;
  width: max-content;
  max-width: min(264px, calc(100vw - 84px));
  padding: 9px 12px;
  border-style: solid;
  border-width: var(--ink-border-width);
  border-color: var(--ink-stroke);
  border-radius: var(--radius-ink-md);
  background: var(--bg-surface);
  color: var(--text-primary);
  box-shadow: none;
  text-align: left;
  white-space: normal;
  pointer-events: none;
  opacity: 0;
  visibility: hidden;
  transform: translateX(-6px);
  transition: opacity 160ms ease, transform 160ms ease, visibility 160ms ease;
}

.brand-tooltip {
  top: -6px;
  left: calc(100% + 14px);
}

.sidebar-tooltip {
  top: 0;
  left: calc(100% + 10px);
}

.brand-tooltip::before,
.sidebar-tooltip::before {
  content: '';
  position: absolute;
  left: -6px;
  width: 9px;
  height: 9px;
  border-left: 1.8px solid var(--ink-stroke);
  border-bottom: 1.8px solid var(--ink-stroke);
  background: var(--bg-surface);
  transform: translateY(-50%) rotate(45deg);
}

.brand-tooltip::before {
  top: 22px;
}

.sidebar-tooltip::before {
  top: var(--tooltip-arrow-top, 50%);
}

.brand-trigger:hover .brand-tooltip,
.sidebar-tooltip.is-visible {
  opacity: 1;
  visibility: visible;
  transform: translateX(0);
}

.brand-tooltip-name,
.sidebar-tooltip-title {
  color: var(--text-primary);
  font-size: 12.5px;
  font-weight: 650;
  line-height: 1.3;
}

.sidebar-tooltip-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.sidebar-tooltip-group {
  flex: none;
  color: var(--text-tertiary);
  font-size: 10.5px;
  font-weight: 500;
  line-height: 1.2;
}

.brand-tooltip-desc,
.sidebar-tooltip-desc {
  margin: 0;
  color: var(--text-secondary);
  font-size: 11.5px;
  font-weight: 400;
  line-height: 1.52;
}

.brand-tooltip-hint {
  margin-top: 1px;
  color: var(--text-tertiary);
  font-size: 10.5px;
  line-height: 1.25;
}

.nav {
  flex: 1;
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 0;
  width: 100%;
  padding: 6px 8px 14px;
  overflow-x: hidden;
  scrollbar-gutter: auto;
}

.nav-group {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 4px;
  width: 100%;
  flex: none;
}

.nav-divider {
  display: block;
  width: 22px;
  height: 1px;
  margin: 10px 0;
  background: var(--border-subtle);
  opacity: 0.8;
  flex: none;
}

.nav-item {
  position: relative;
  display: grid;
  place-items: center;
  width: 38px;
  height: 36px;
  padding: 0;
  border-style: solid;
  border-width: 1.6px 1.3px 1.8px 1.5px;
  border-color: transparent;
  border-radius: var(--radius-ink-sm);
  color: var(--text-secondary);
  background: transparent;
  flex: none;
  transition:
    color var(--motion-fast, 150ms) var(--ease-out, ease),
    background var(--motion-fast, 150ms) var(--ease-out, ease),
    border-color var(--motion-fast, 150ms) var(--ease-out, ease),
    transform 180ms var(--ease-out, ease);
}

.nav-item:hover {
  color: var(--text-primary);
  background: var(--bg-hover);
  border-color: var(--ink-stroke);
  animation: ink-jitter 280ms ease-in-out 1;
}

.nav-item-active,
.nav-item-active:hover {
  color: var(--text-on-accent);
  background: var(--action-fill);
  border-color: var(--ink-stroke);
  box-shadow: none;
}

.nav-item-active::before {
  display: none;
}

.sidebar-icon {
  display: grid;
  place-items: center;
  width: 20px;
  height: 20px;
}

.sidebar-icon svg {
  flex: none;
  width: 17px;
  height: 17px;
}

.nav-item:focus-visible,
.sidebar-control:focus-visible {
  outline: 2px solid var(--accent);
  outline-offset: -2px;
}

@media (prefers-reduced-motion: reduce) {
  .sidebar,
  .sidebar .brand-trigger,
  .sidebar .brand-logo-wrap {
    transition-duration: 560ms !important;
    transition-timing-function: cubic-bezier(.22,.75,.2,1) !important;
  }
}
</style>
