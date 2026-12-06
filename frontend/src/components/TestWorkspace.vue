<script setup lang="ts">
/**
 * 四个测试工作台共用的分栏外壳：
 * - 左侧主区域承载「填写区 | 结果区」与下方「Agent AI 对话」；
 * - 请求历史固定置于最右侧紧挨屏幕边缘，支持拖动调节宽度及类似侧边栏的平滑收起/展开动画（560ms），
 *   收起后保留紧贴右缘的紧凑图标条，悬停弹出左侧功能提示气泡，点击即可重新展开。
 */
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { History, PanelRightClose } from 'lucide-vue-next'
import ResizableSplit from './ResizableSplit.vue'
import { readStoredSize, writeStoredSize } from '@/lib/split'
import {
  allocateWorkspaceWidth,
  adjacentWidthRange,
  getWorkspaceMaxWidth,
  resolveWorkspaceBounds,
  WORKSPACE_LAYOUT_BOUNDS as bounds,
  workspaceMinWidth,
  type WorkspaceWidths,
} from '@/lib/workspaceLayout'

const HISTORY_COLLAPSED_RAIL_PX = 42
const COLLAPSE_ANIMATION_MS = 580

const props = defineProps<{
  historyKey: string
  editorKey: string
  assistantKey: string
  editorWidth: number
  hideHistoryOnNarrow?: boolean
  /** 可选放宽结果区最大宽度（例如大模型能力矩阵传入 1400）；默认沿用 720。 */
  resultsMax?: number
}>()

const collapseStorageKey = computed(() => `${props.historyKey}.collapsed`)

function readHistoryCollapsed(): boolean {
  if (typeof window === 'undefined') return false
  try {
    return window.localStorage.getItem(collapseStorageKey.value) === 'true'
  } catch {
    return false
  }
}

function writeHistoryCollapsed(collapsed: boolean): void {
  if (typeof window === 'undefined') return
  try {
    window.localStorage.setItem(collapseStorageKey.value, String(collapsed))
  } catch {
    // 存储受限时保留内存态。
  }
}

const root = ref<HTMLElement | null>(null)
/** 无已保存尺寸时，上方占满余量，让 Agent 保持最小高度。 */
const upperHeight = ref(Infinity)
const narrowHidden = ref(false)
const userCollapsed = ref(readHistoryCollapsed())
const narrowOverlayOpen = ref(false)
const historyAnimating = ref(false)
const expandedHistoryWidth = ref(readStoredSize(props.historyKey, 0) || bounds.history.min)
const widths = ref<WorkspaceWidths>({
  history: bounds.history.min,
  editor: props.editorWidth,
  results: bounds.results.min,
})

let desktopWidths: WorkspaceWidths | undefined
let compactWidths: WorkspaceWidths | undefined
let observer: ResizeObserver | undefined
let narrowViewport: MediaQueryList | undefined
let animTimer: ReturnType<typeof setTimeout> | null = null
let unmounted = false
let measuredWidth = 0

const resultKey = `${props.editorKey}.second`
const effectiveResultsMax = computed(() => resolveWorkspaceBounds(props.resultsMax).results.max)

/** 历史栏在主布局流中是否处于收起态（用户主动收起，或窄屏自动折叠）。 */
const historyHidden = computed(() => narrowHidden.value || userCollapsed.value)
/** 视觉上历史列表是否展开（窄屏点击右侧条时以浮层展开，不挤压编辑区）。 */
const historyVisuallyCollapsed = computed(() =>
  narrowHidden.value ? !narrowOverlayOpen.value : userCollapsed.value,
)
const historyOverlayActive = computed(() => narrowHidden.value && narrowOverlayOpen.value)
const railWidthPx = computed(() => (historyHidden.value ? HISTORY_COLLAPSED_RAIL_PX : widths.value.history))
const mainWidth = computed(() => widths.value.editor + widths.value.results)

/** 用户手动收起右侧历史栏时，相邻结果区吸收腾出宽度，允许其上限同步放宽而不挤压编辑区。 */
const effectiveCollapsedResultsMax = computed(() =>
  userCollapsed.value && !narrowHidden.value
    ? effectiveResultsMax.value + Math.max(0, expandedHistoryWidth.value - HISTORY_COLLAPSED_RAIL_PX)
    : effectiveResultsMax.value,
)

const editorRange = computed(() =>
  adjacentWidthRange(widths.value, 'editor', historyHidden.value, effectiveCollapsedResultsMax.value),
)

/** 右侧历史栏与相邻结果区的双向拖动范围，转换为外层分栏 #first（主区总宽）的合法区间。 */
const mainRange = computed(() => {
  if (historyHidden.value) {
    return { min: mainWidth.value, max: mainWidth.value }
  }
  const resultsMax = effectiveResultsMax.value
  const pairTotal = widths.value.results + widths.value.history
  const minHistory = Math.max(bounds.history.min, pairTotal - resultsMax)
  const maxHistory = Math.min(bounds.history.max, pairTotal - bounds.results.min)
  const total = mainWidth.value + widths.value.history
  const minMain = total - maxHistory
  const maxMain = total - minHistory
  return minMain <= maxMain
    ? { min: minMain, max: maxMain }
    : { min: mainWidth.value, max: mainWidth.value }
})

const shellStyle = computed(() => ({
  maxWidth: `${mainWidth.value + railWidthPx.value}px`,
  '--workspace-results-max': `${effectiveResultsMax.value}px`,
}))

function triggerCollapseTransition(): void {
  historyAnimating.value = true
  if (animTimer !== null) clearTimeout(animTimer)
  animTimer = setTimeout(() => {
    animTimer = null
    historyAnimating.value = false
  }, COLLAPSE_ANIMATION_MS)
}

function toggleHistoryCollapsed(): void {
  triggerCollapseTransition()
  if (narrowHidden.value) {
    narrowOverlayOpen.value = !narrowOverlayOpen.value
    return
  }
  const nextCollapsed = !userCollapsed.value
  const current = widths.value
  userCollapsed.value = nextCollapsed
  writeHistoryCollapsed(nextCollapsed)

  if (nextCollapsed) {
    // 隐藏右侧历史栏：仅将腾出的宽度交给紧邻的结果区，编辑区宽度与整页总宽均保持零位移。
    const savedH = Math.max(HISTORY_COLLAPSED_RAIL_PX, current.history || expandedHistoryWidth.value)
    expandedHistoryWidth.value = savedH
    desktopWidths = { ...current, history: savedH }
    const freed = Math.max(0, savedH - HISTORY_COLLAPSED_RAIL_PX)
    widths.value = {
      history: 0,
      editor: current.editor,
      results: current.results + freed,
    }
    return
  }

  // 展开右侧历史栏：优先完全由紧邻结果区退让宽度，保持编辑区与页面整体水平位置不动。
  const totalWidth = current.editor + current.results + HISTORY_COLLAPSED_RAIL_PX
  const desiredH = Math.max(
    bounds.history.min,
    Math.min(bounds.history.max, expandedHistoryWidth.value || bounds.history.min),
  )
  const maxFromResults = current.results + HISTORY_COLLAPSED_RAIL_PX - bounds.results.min
  if (maxFromResults >= bounds.history.min) {
    const nextH = Math.min(desiredH, maxFromResults)
    const taken = nextH - HISTORY_COLLAPSED_RAIL_PX
    const restored: WorkspaceWidths = {
      history: nextH,
      editor: current.editor,
      results: current.results - taken,
    }
    expandedHistoryWidth.value = nextH
    widths.value = restored
    desktopWidths = restored
    return
  }

  // 极端情形（收起期间用户将编辑区拖至极宽导致结果区不足）：维持总宽不变，仅按差额微调编辑区。
  const nextH = Math.min(desiredH, Math.max(bounds.history.min, totalWidth - bounds.editor.min - bounds.results.min))
  const nextResults = bounds.results.min
  const nextEditor = Math.max(bounds.editor.min, totalWidth - nextH - nextResults)
  const restored: WorkspaceWidths = {
    history: nextH,
    editor: nextEditor,
    results: totalWidth - nextH - nextEditor,
  }
  expandedHistoryWidth.value = nextH
  widths.value = restored
  desktopWidths = restored
}

/** 按容器可用宽度重新分配三栏，避免临时窄视口挤压覆写桌面偏好。 */
function measureWidth(): void {
  const total = root.value?.getBoundingClientRect().width ?? 0
  if (total <= 0) return
  const narrow = Boolean(
    props.hideHistoryOnNarrow &&
      ((narrowViewport?.matches ?? false) || total < workspaceMinWidth(false)),
  )
  if (!narrow && narrowOverlayOpen.value) {
    narrowOverlayOpen.value = false
  }
  const collapsedInFlow = narrow || userCollapsed.value
  if (total === measuredWidth && narrow === narrowHidden.value && collapsedInFlow === historyHidden.value) {
    return
  }
  measuredWidth = total
  narrowHidden.value = narrow
  const resultsMax = effectiveResultsMax.value

  // 窄屏自动折叠（浮层模式）：在排除 42px 右缘条后的空间内重新分配编辑区与结果区。
  if (narrow) {
    const availableForAllocation = Math.max(0, total - HISTORY_COLLAPSED_RAIL_PX)
    let previous = compactWidths
    if (!previous) {
      const editor = readStoredSize(props.editorKey, props.editorWidth)
      const maxCap = bounds.editor.max + resultsMax
      previous = {
        history: 0,
        editor,
        results: readStoredSize(resultKey, Math.min(availableForAllocation, maxCap) - editor),
      }
    }
    const next = allocateWorkspaceWidth(availableForAllocation, previous, true, props.resultsMax)
    widths.value = next
    if (availableForAllocation >= workspaceMinWidth(true)) {
      compactWidths = next
    }
    return
  }

  // 桌面端：先以展开基线计算三栏总宽，再在用户折叠态下把历史区腾出宽度全额转给相邻结果区，确保收起/展开零页面位移。
  let previous = desktopWidths
  let available = total
  if (!previous) {
    const savedHistory = readStoredSize(props.historyKey, 0)
    const history = savedHistory || bounds.history.min
    if (!savedHistory) {
      available = Math.min(total, bounds.history.min + bounds.editor.max + resultsMax)
    }
    const editor = readStoredSize(props.editorKey, props.editorWidth)
    const maxCap = getWorkspaceMaxWidth(resultsMax)
    previous = {
      history,
      editor,
      results: readStoredSize(resultKey, Math.min(available, maxCap) - history - editor),
    }
  }

  const expanded = allocateWorkspaceWidth(available, previous, false, props.resultsMax)
  expandedHistoryWidth.value = expanded.history
  if (total >= workspaceMinWidth(false)) {
    desktopWidths = expanded
  }

  if (userCollapsed.value) {
    const freed = Math.max(0, expanded.history - HISTORY_COLLAPSED_RAIL_PX)
    widths.value = {
      history: 0,
      editor: expanded.editor,
      results: expanded.results + freed,
    }
  } else {
    widths.value = expanded
  }
}

watch(
  () => props.resultsMax,
  () => {
    measuredWidth = 0
    measureWidth()
  },
)

/** 拖动填写区/结果区分隔条时，只在两者之间交换宽度。 */
function resizeEditor(value: number): void {
  const current = widths.value
  const next: WorkspaceWidths = {
    ...current,
    editor: value,
    results: current.results + current.editor - value,
  }
  widths.value = next
  if (narrowHidden.value) {
    compactWidths = next
  } else if (userCollapsed.value) {
    const savedH = expandedHistoryWidth.value
    const freed = Math.max(0, savedH - HISTORY_COLLAPSED_RAIL_PX)
    desktopWidths = {
      history: savedH,
      editor: next.editor,
      results: Math.max(bounds.results.min, next.results - freed),
    }
  } else {
    desktopWidths = next
  }
}

/** 拖动结果区/右侧历史栏分隔条时，只在结果区与历史栏之间交换宽度。 */
function resizeMainVsHistory(nextMain: number): void {
  if (historyHidden.value) return
  const current = widths.value
  const total = current.editor + current.results + current.history
  const nextHistory = total - nextMain
  const nextResults = current.results + current.history - nextHistory
  const next: WorkspaceWidths = {
    ...current,
    history: nextHistory,
    results: nextResults,
  }
  expandedHistoryWidth.value = nextHistory
  widths.value = next
  desktopWidths = next
}

function persistNeighbor(): void {
  const current = widths.value
  if (!historyHidden.value) writeStoredSize(props.historyKey, current.history)
  writeStoredSize(props.editorKey, current.editor)
  const storedResults =
    userCollapsed.value && !narrowHidden.value
      ? Math.max(
          bounds.results.min,
          current.results - Math.max(0, expandedHistoryWidth.value - HISTORY_COLLAPSED_RAIL_PX),
        )
      : current.results
  writeStoredSize(resultKey, storedResults)
}

onMounted(() => {
  if (props.hideHistoryOnNarrow) {
    narrowViewport = window.matchMedia(`(max-width: ${bounds.narrowViewport}px)`)
    narrowViewport.addEventListener('change', measureWidth)
  }
  measureWidth()
  void nextTick(() => {
    if (!unmounted) measureWidth()
  })
  observer = new ResizeObserver(measureWidth)
  if (root.value) observer.observe(root.value)
})

onBeforeUnmount(() => {
  unmounted = true
  if (animTimer !== null) clearTimeout(animTimer)
  observer?.disconnect()
  narrowViewport?.removeEventListener('change', measureWidth)
})
</script>

<template>
  <div ref="root" class="test-workspace">
    <ResizableSplit
      class="workspace-split"
      :class="{
        'history-hidden': historyHidden,
        'history-animating': historyAnimating,
      }"
      :style="shellStyle"
      :size="mainWidth"
      :range="mainRange"
      direction="horizontal"
      label="拖动调整工作区与右侧历史栏宽度"
      @update:size="resizeMainVsHistory"
      @size-commit="persistNeighbor"
    >
      <template #first>
        <ResizableSplit
          v-model:size="upperHeight"
          direction="vertical"
          :persist-key="assistantKey"
          :min="bounds.upperMinHeight"
          :min-other="bounds.assistantHeight.min"
          :max-other="bounds.assistantHeight.max"
          :fit-other="bounds.assistantHeight.min"
          label="调整测试区与 AI 对话高度"
        >
          <template #first>
            <ResizableSplit
              :size="widths.editor"
              :range="editorRange"
              label="拖动调整填写区与结果区宽度"
              @update:size="resizeEditor"
              @size-commit="persistNeighbor"
            >
              <template #first><slot name="editor" /></template>
              <template #second><slot name="results" /></template>
            </ResizableSplit>
          </template>
          <template #second><slot name="assistant" /></template>
        </ResizableSplit>
      </template>

      <template #second>
        <div
          class="workspace-history-shell"
          :class="{
            'is-collapsed': historyVisuallyCollapsed,
            'is-overlay': historyOverlayActive,
          }"
        >
          <button
            type="button"
            class="history-toggle-btn"
            :class="{ 'is-collapsed-rail': historyVisuallyCollapsed }"
            :aria-label="historyVisuallyCollapsed ? '展开请求历史' : '隐藏请求历史'"
            :aria-expanded="!historyVisuallyCollapsed"
            data-testid="btn-toggle-history"
            @click="toggleHistoryCollapsed"
          >
            <span class="history-toggle-icon" aria-hidden="true">
              <History v-if="historyVisuallyCollapsed" :size="17" :stroke-width="1.85" />
              <PanelRightClose v-else :size="15" :stroke-width="1.85" />
            </span>
            <span class="history-tooltip" role="tooltip">
              <span class="history-tooltip-title">
                {{ historyVisuallyCollapsed ? '展开请求历史' : '隐藏请求历史' }}
              </span>
              <span class="history-tooltip-desc">
                {{
                  historyVisuallyCollapsed
                    ? '点击平滑展开右侧历史栏，查看历史记录、回放或再次测试。'
                    : '点击像侧边栏一样收起右侧历史栏，释放更多编辑与结果空间。'
                }}
              </span>
            </span>
          </button>

          <div class="workspace-history" :aria-hidden="historyVisuallyCollapsed" :inert="historyVisuallyCollapsed">
            <slot name="history" />
          </div>
        </div>
      </template>
    </ResizableSplit>
  </div>
</template>

<style scoped>
.test-workspace {
  position: relative;
  height: 100%;
  width: 100%;
  min-width: 0;
  min-height: 0;
  overflow: hidden;
}

.workspace-split {
  overflow: visible;
}

.workspace-split > :deep(.split-second) {
  overflow: visible;
}

/* 仅在点击收起/展开时平滑过渡外层主区与右侧历史栏轨道（560ms），内层编辑区保持静止零位移。 */
.workspace-split.history-animating {
  transition: grid-template-columns 560ms cubic-bezier(.22, .75, .2, 1);
}

.workspace-split.history-animating > :deep(.split-handle) {
  transition: left 560ms cubic-bezier(.22, .75, .2, 1);
}

.history-hidden > :deep(.split-handle) {
  display: none;
}

.workspace-history-shell {
  position: relative;
  display: flex;
  flex-direction: column;
  width: 100%;
  height: 100%;
  min-width: 0;
  min-height: 0;
  border-left: 1px solid color-mix(in srgb, var(--border-subtle) 70%, transparent);
  background: var(--bg-rail);
  overflow: visible;
}

.workspace-history-shell.is-overlay {
  position: fixed;
  top: var(--topbar-height);
  right: 0;
  bottom: 0;
  width: min(300px, calc(100vw - 72px));
  z-index: 45;
  border-left: 2px solid var(--ink-stroke);
  box-shadow: none;
}

.workspace-history {
  flex: 1;
  min-width: 0;
  min-height: 0;
  height: 100%;
  overflow: hidden;
  opacity: 1;
  transform: translateX(0);
  transition:
    opacity 260ms ease,
    transform 560ms cubic-bezier(.22, .75, .2, 1);
}

.workspace-history-shell.is-collapsed .workspace-history {
  opacity: 0;
  transform: translateX(16px);
  pointer-events: none;
}

.workspace-history :deep(.history-column) {
  border-left: 0;
  border-right: 0;
}

/* 为右上角收起按钮预留空间，防止遮挡「新建测试」或标题。 */
.workspace-history :deep(.history-head) {
  padding-right: 40px;
}

.history-toggle-btn {
  position: absolute;
  top: 8px;
  right: 6px;
  z-index: 12;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 30px;
  height: 30px;
  padding: 0;
  border: 1px solid transparent;
  border-radius: var(--radius-md);
  background: transparent;
  color: var(--text-tertiary);
  cursor: pointer;
  transition:
    color var(--motion-fast, 150ms) ease,
    background var(--motion-fast, 150ms) ease,
    border-color var(--motion-fast, 150ms) ease;
}

.history-toggle-btn:hover {
  color: var(--text-primary);
  background: var(--bg-hover);
  border-color: var(--border-subtle);
}

.history-toggle-btn.is-collapsed-rail {
  top: 8px;
  right: 6px;
  width: 30px;
  height: 30px;
  padding: 0;
  border-style: solid;
  border-width: var(--ink-border-thin);
  border-color: transparent;
  border-radius: var(--radius-ink-md);
  color: var(--text-secondary);
}

.history-toggle-btn.is-collapsed-rail:hover {
  color: var(--text-primary);
  background: var(--accent-soft);
  border-color: var(--ink-stroke);
  animation: ink-jitter 260ms ease-in-out 1;
}

.history-toggle-icon {
  display: grid;
  place-items: center;
}

/* 左侧弹出提示气泡（与左侧侧边栏同款视觉语言，防右侧屏幕裁切）。 */
.history-tooltip {
  position: absolute;
  top: 0;
  right: calc(100% + 10px);
  z-index: 60;
  display: flex;
  flex-direction: column;
  gap: 3px;
  width: max-content;
  max-width: min(230px, calc(100vw - 84px));
  padding: 8px 11px;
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
  transform: translateX(6px);
  transition: opacity 160ms ease, transform 160ms ease, visibility 160ms ease;
}

.history-tooltip::after {
  content: '';
  position: absolute;
  top: 14px;
  right: -6px;
  width: 9px;
  height: 9px;
  border-top: 1.8px solid var(--ink-stroke);
  border-right: 1.8px solid var(--ink-stroke);
  background: var(--bg-surface);
  transform: translateY(-50%) rotate(45deg);
}

.history-toggle-btn:hover .history-tooltip,
.history-toggle-btn:focus-visible .history-tooltip {
  opacity: 1;
  visibility: visible;
  transform: translateX(0);
}

.history-tooltip-title {
  color: var(--text-primary);
  font-size: 12px;
  font-weight: 650;
  line-height: 1.3;
}

.history-tooltip-desc {
  color: var(--text-secondary);
  font-size: 11px;
  font-weight: 400;
  line-height: 1.5;
  writing-mode: horizontal-tb;
  letter-spacing: 0;
}

@media (prefers-reduced-motion: reduce) {
  .workspace-split.history-animating,
  .workspace-split.history-animating > :deep(.split-handle),
  .workspace-history {
    transition-duration: 560ms !important;
    transition-timing-function: cubic-bezier(.22, .75, .2, 1) !important;
  }
}
</style>
