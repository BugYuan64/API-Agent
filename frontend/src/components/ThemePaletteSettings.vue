<script setup lang="ts">
/** 主题配色预设、实时预览、精细调色与鼠标物理动效设置面板。 */
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import {
  Check,
  ChevronDown,
  ChevronUp,
  Moon,
  MousePointer2,
  Palette,
  RotateCcw,
  Sparkles,
  Sun,
  Wand2,
} from 'lucide-vue-next'
import AssistantAvatar from './AssistantAvatar.vue'
import { DEFAULT_THEME, transitionTheme, writeTheme } from '@/lib/appearance'
import {
  MAX_GREEN_TEXT_RADIUS,
  MIN_GREEN_TEXT_RADIUS,
  useMotionSettings,
} from '@/lib/motionSettings'
import {
  DEFAULT_PALETTES,
  getPalette,
  resetPalette,
  savePalette,
  type PaletteTheme,
} from '@/lib/palette'
import {
  COLOR_GROUPS,
  COLOR_LABELS,
  PALETTE_PRESETS,
  matchPalettePreset,
  type PalettePreset,
} from '@/lib/palettePresets'
import { vMagnetic, vSpotlight } from '@/directives/pointerEffects'

/** 读取根节点当前已应用主题；未显式设置时回退到项目默认主题（DEFAULT_THEME）。 */
function readDocumentTheme(): PaletteTheme {
  if (typeof document === 'undefined') return DEFAULT_THEME
  const raw = document.documentElement.dataset.theme
  if (raw === 'dark' || raw === 'light') return raw
  return DEFAULT_THEME
}

const initialTheme = readDocumentTheme()
const theme = ref<PaletteTheme>(initialTheme)
const activeDocumentTheme = ref<PaletteTheme>(initialTheme)
const palette = ref<Record<string, string>>(getPalette(initialTheme))
const saved = ref(false)
const showCustomTokens = ref(true)
const playgroundInput = ref('GET https://api.example.com/v1/health')
const playgroundPulse = ref(0)

const { settings: motion, update: updateMotion, reset: resetMotion } = useMotionSettings()

const title = computed(() => (theme.value === 'dark' ? '暗色主题' : '亮色主题'))
const presets = computed(() => PALETTE_PRESETS[theme.value])
const activePresetId = computed(() => matchPalettePreset(theme.value, palette.value))
const isEditingActiveTheme = computed(() => theme.value === activeDocumentTheme.value)
const totalTokenCount = computed(() =>
  COLOR_GROUPS.reduce((sum, group) => sum + group.tokens.length, 0),
)

/** 实时将当前编辑中的调色板注入预览卡片，编辑非当前激活主题时也能直观预览整体观感。 */
const previewStyle = computed(() => {
  const p = palette.value
  return {
    '--pv-app': p['bg-app'],
    '--pv-canvas': p['bg-canvas'],
    '--pv-sidebar': p['bg-sidebar'],
    '--pv-surface': p['bg-surface'],
    '--pv-subtle': p['bg-subtle'],
    '--pv-active': p['bg-active'],
    '--pv-border': p['border-subtle'],
    '--pv-border-strong': p['border-default'],
    '--pv-text': p['text-primary'],
    '--pv-text-2': p['text-secondary'],
    '--pv-text-3': p['text-tertiary'],
    '--pv-accent': p['accent'],
    '--pv-accent-soft': p['accent-soft'],
    '--pv-accent-border': p['accent-border'],
    '--pv-action': p['action-fill'],
    '--pv-on-accent': p['text-on-accent'],
    '--pv-success': p['success'],
    '--pv-success-soft': p['success-soft'],
    '--pv-warning': p['warning'],
    '--pv-warning-soft': p['warning-soft'],
    '--pv-danger': p['danger'],
    '--pv-danger-soft': p['danger-soft'],
    '--pv-get': p['method-get'],
    '--pv-post': p['method-post'],
    '--pv-del': p['method-delete'],
    '--pv-cursor-dot': p['cursor-dot'] ?? p['text-primary'],
    '--pv-cursor-ring': p['cursor-ring'] ?? p['accent'],
    '--assistant-color': p['assistant-color'],
    '--assistant-eye-color': p['assistant-eye-color'],
  }
})

let themeObserver: MutationObserver | null = null

/** 同步根节点激活主题并加载该主题的当前配色。 */
function syncTheme(): void {
  const active = readDocumentTheme()
  activeDocumentTheme.value = active
  theme.value = active
  palette.value = getPalette(active)
}

/** 切换当前编辑的目标主题（暗色 / 亮色）。 */
function selectEditingTheme(next: PaletteTheme): void {
  theme.value = next
  palette.value = getPalette(next)
  saved.value = false
}

/** 将正在编辑的主题设为当前应用激活主题，沿用圆弧波纹主题切换动效。 */
function activateEditingTheme(event?: MouseEvent): void {
  const target = event?.currentTarget as HTMLElement | null
  const bounds = target?.getBoundingClientRect()
  if (bounds) {
    document.documentElement.style.setProperty('--theme-origin-x', `${bounds.left + bounds.width / 2}px`)
    document.documentElement.style.setProperty('--theme-origin-y', `${bounds.top + bounds.height / 2}px`)
  }
  activeDocumentTheme.value = theme.value
  transitionTheme(theme.value)
  writeTheme(theme.value)
}

/** 一键应用预设配色方案并立即持久化。 */
function applyPreset(preset: PalettePreset): void {
  palette.value = { ...preset.colors }
  savePalette(theme.value, palette.value)
  saved.value = true
}

/** 拖动取色器时仅实时更新内存调色板与当前主题的单个 CSS 变量，避免高频写 localStorage。 */
function previewColor(token: string, value: string): void {
  const upper = value.toUpperCase()
  palette.value[token] = upper
  saved.value = false
  if (
    typeof document !== 'undefined' &&
    document.documentElement.dataset.theme === theme.value &&
    /^#[\da-f]{6}$/i.test(upper)
  ) {
    document.documentElement.style.setProperty(`--palette-${token}`, upper)
  }
}

/** 取色确认（change）时统一校验并持久化当前主题调色板。 */
function commitColor(token: string, value: string): void {
  palette.value[token] = value.toUpperCase()
  savePalette(theme.value, palette.value)
  saved.value = true
}

/** 仅重置当前正在编辑的主题配色，不影响另一套主题自定义项。 */
function resetCurrentTheme(): void {
  resetPalette(theme.value)
  palette.value = { ...DEFAULT_PALETTES[theme.value] }
  saved.value = false
}

function toggleMotion(
  key: 'customCursor' | 'pointerEffects' | 'clickRipple' | 'greenTextLens',
  event: Event,
): void {
  updateMotion({ [key]: (event.target as HTMLInputElement).checked })
}

function updateGreenTextRadius(event: Event): void {
  const next = Number((event.target as HTMLInputElement).value)
  if (Number.isFinite(next)) {
    updateMotion({ greenTextRadius: next })
  }
}

onMounted(() => {
  syncTheme()
  if (typeof MutationObserver !== 'undefined') {
    themeObserver = new MutationObserver(() => {
      const prevActive = activeDocumentTheme.value
      const active = readDocumentTheme()
      activeDocumentTheme.value = active
      // 仅当用户此前正在编辑激活主题（而非单独编辑另一套主题）时跟随切换标签页。
      if (theme.value === prevActive) {
        theme.value = active
        palette.value = getPalette(active)
      }
    })
    themeObserver.observe(document.documentElement, { attributes: true, attributeFilter: ['data-theme'] })
  }
})

onBeforeUnmount(() => {
  themeObserver?.disconnect()
  themeObserver = null
})
</script>

<template>
  <section class="palette-settings" aria-labelledby="palette-title">
    <header class="palette-head">
      <div>
        <h2 id="palette-title">主题配色方案</h2>
        <p>一键切换精选方案或精细调整{{ title }}调色板；所有修改均实时生效并保存在当前浏览器。</p>
      </div>
      <div class="palette-actions">
        <span v-if="saved" class="saved-state" role="status"><Check :size="13" />已保存</span>
        <button
          v-magnetic="{ strength: 0.14, maxOffset: 4 }"
          type="button"
          class="btn btn-sm"
          @click="resetCurrentTheme"
        >
          <RotateCcw :size="13" />重置{{ title }}
        </button>
      </div>
    </header>

    <!-- 主题选择分段器 -->
    <div class="theme-bar">
      <div class="theme-segment" role="tablist" aria-label="编辑哪个主题的配色">
        <button
          type="button"
          role="tab"
          class="segment-btn"
          :class="{ 'is-active': theme === 'dark' }"
          :aria-selected="theme === 'dark'"
          @click="selectEditingTheme('dark')"
        >
          <Moon :size="13" />
          <span>暗色主题</span>
        </button>
        <button
          type="button"
          role="tab"
          class="segment-btn"
          :class="{ 'is-active': theme === 'light' }"
          :aria-selected="theme === 'light'"
          @click="selectEditingTheme('light')"
        >
          <Sun :size="13" />
          <span>亮色主题</span>
        </button>
      </div>
      <button
        v-if="!isEditingActiveTheme"
        v-magnetic="{ strength: 0.15, maxOffset: 4 }"
        type="button"
        class="btn btn-sm btn-ghost apply-theme-btn"
        @click="activateEditingTheme"
      >
        <Sparkles :size="13" />
        <span>切换到{{ title }}实时查看</span>
      </button>
      <span v-else class="active-theme-pill">当前已激活</span>
    </div>

    <!-- 精选一键主题预设 -->
    <div class="section-block">
      <div class="section-label-row">
        <span class="section-label"><Palette :size="13" />精选{{ title }}预设</span>
        <span class="section-meta">{{ activePresetId ? '已匹配内置方案' : '自定义配色' }}</span>
      </div>
      <div class="preset-grid">
        <button
          v-for="preset in presets"
          :key="preset.id"
          v-spotlight
          type="button"
          class="preset-card"
          :class="{ 'is-selected': activePresetId === preset.id }"
          :aria-pressed="activePresetId === preset.id"
          @click="applyPreset(preset)"
        >
          <div class="preset-swatches" aria-hidden="true">
            <span
              v-for="(hex, idx) in preset.swatches"
              :key="idx"
              class="preset-swatch"
              :style="{ background: hex }"
            />
          </div>
          <div class="preset-info">
            <div class="preset-title-row">
              <span class="preset-name">{{ preset.name }}</span>
              <span v-if="activePresetId === preset.id" class="preset-check">
                <Check :size="11" />
              </span>
            </div>
            <span class="preset-desc">{{ preset.description }}</span>
          </div>
        </button>
      </div>
    </div>

    <!-- 实时配色效果微缩预览 -->
    <div class="preview-shell" :style="previewStyle" aria-label="配色实时预览">
      <aside class="pv-sidebar" aria-hidden="true">
        <span class="pv-logo" />
        <span class="pv-nav pv-nav-active" />
        <span class="pv-nav" />
        <span class="pv-nav" />
      </aside>
      <div class="pv-main">
        <div class="pv-topbar">
          <div class="pv-methods">
            <span class="pv-method pv-get">GET</span>
            <span class="pv-method pv-post">POST</span>
            <span class="pv-method pv-del">DELETE</span>
          </div>
          <div class="pv-cursor-badge" title="自定义光标配色预览">
            <span class="pv-cursor-ring"><span class="pv-cursor-dot" /></span>
            <span>光标色</span>
          </div>
        </div>
        <div class="pv-body">
          <div class="pv-copy">
            <div class="pv-title">接口工作台实时预览</div>
            <div class="pv-sub">对比度、墨线边框与语义状态同步展示</div>
            <div class="pv-chips">
              <span class="pv-chip pv-chip-ok">200 OK</span>
              <span class="pv-chip pv-chip-warn">WARN</span>
              <span class="pv-chip pv-chip-err">ERR</span>
              <span class="pv-cta">发送请求</span>
            </div>
          </div>
          <div class="pv-avatar">
            <AssistantAvatar :size="30" />
            <span>点击切换 Agent 表情</span>
          </div>
        </div>
      </div>
    </div>

    <!-- 鼠标动效与交互体验（参考 Introduce 物理光标与磁力吸附） -->
    <div v-spotlight class="motion-panel" aria-labelledby="motion-panel-title">
      <div class="motion-head">
        <div class="motion-title-wrap">
          <MousePointer2 :size="15" class="motion-icon" />
          <div>
            <h3 id="motion-panel-title">鼠标动效与交互反馈</h3>
            <p>全站统一圆点与轻量阻尼追赶外圈，配磁力微吸附与卡片柔光；仅在长按拖动分栏或触控时退让。</p>
          </div>
        </div>
        <button
          v-magnetic="{ strength: 0.14, maxOffset: 4 }"
          type="button"
          class="btn btn-ghost btn-sm"
          @click="resetMotion"
        >
          <RotateCcw :size="12" />恢复默认
        </button>
      </div>

      <div class="motion-toggles">
        <label class="motion-option">
          <div class="motion-option-text">
            <span class="motion-option-name">阻尼追赶光标</span>
            <span class="motion-option-desc">中心圆点精准跟随，外圈距离阻尼追赶，左键按压弹簧回弹</span>
          </div>
          <span class="mini-switch">
            <input
              type="checkbox"
              role="switch"
              class="mini-switch-input"
              aria-label="启用阻尼追赶光标"
              :checked="motion.customCursor"
              @change="toggleMotion('customCursor', $event)"
            />
            <span class="mini-switch-track" />
          </span>
        </label>

        <label class="motion-option">
          <div class="motion-option-text">
            <span class="motion-option-name">磁力吸附与卡片柔光</span>
            <span class="motion-option-desc">关键按钮轻磁力吸附回弹，卡片边缘跟随指针柔和发光</span>
          </div>
          <span class="mini-switch">
            <input
              type="checkbox"
              role="switch"
              class="mini-switch-input"
              aria-label="启用磁力吸附与卡片柔光"
              :checked="motion.pointerEffects"
              @change="toggleMotion('pointerEffects', $event)"
            />
            <span class="mini-switch-track" />
          </span>
        </label>

        <label class="motion-option">
          <div class="motion-option-text">
            <span class="motion-option-name">点击光环涟漪</span>
            <span class="motion-option-desc">左键点击时在落点扩散轻盈光环，减弱动效偏好下自动静默</span>
          </div>
          <span class="mini-switch">
            <input
              type="checkbox"
              role="switch"
              class="mini-switch-input"
              aria-label="启用点击光环涟漪"
              :checked="motion.clickRipple"
              @change="toggleMotion('clickRipple', $event)"
            />
            <span class="mini-switch-track" />
          </span>
        </label>

        <div class="motion-option motion-option-stack">
          <label class="motion-option-head">
            <div class="motion-option-text">
              <span class="motion-option-name">指针范围文字变绿</span>
              <span class="motion-option-desc">以鼠标为中心，半径内文字逐字变绿（仅文字变色，无绿色光圈）</span>
            </div>
            <span class="mini-switch">
              <input
                type="checkbox"
                role="switch"
                class="mini-switch-input"
                aria-label="启用指针范围文字变绿"
                :checked="motion.greenTextLens"
                @change="toggleMotion('greenTextLens', $event)"
              />
              <span class="mini-switch-track" />
            </span>
          </label>
          <div class="lens-radius-row" :class="{ 'is-disabled': !motion.greenTextLens }">
            <span class="lens-radius-label">生效半径</span>
            <input
              type="range"
              class="lens-radius-slider"
              aria-label="指针文字变绿半径"
              :min="MIN_GREEN_TEXT_RADIUS"
              :max="MAX_GREEN_TEXT_RADIUS"
              step="2"
              :disabled="!motion.greenTextLens"
              :value="motion.greenTextRadius"
              @input="updateGreenTextRadius"
            />
            <span class="lens-radius-value mono">{{ motion.greenTextRadius }}px</span>
          </div>
        </div>
      </div>

      <!-- 动效现场体验区 -->
      <div v-spotlight class="motion-playground">
        <div class="playground-label">
          <Wand2 :size="13" />
          <span>即时体验区</span>
        </div>
        <button
          v-magnetic="{ strength: 0.22, maxOffset: 6 }"
          type="button"
          class="btn btn-accent btn-sm playground-btn"
          @click="playgroundPulse++"
        >
          <Sparkles :size="13" />
          <span>悬停磁力 / 点击回弹{{ playgroundPulse > 0 ? ` · ${playgroundPulse}` : '' }}</span>
        </button>
        <input
          v-model="playgroundInput"
          type="text"
          class="input mono playground-input"
          aria-label="文本光标体验输入框"
        />
      </div>
    </div>

    <!-- 精细配色令牌编辑 -->
    <div class="tokens-section">
      <button
        type="button"
        class="tokens-toggle"
        :aria-expanded="showCustomTokens"
        @click="showCustomTokens = !showCustomTokens"
      >
        <span class="tokens-toggle-title">
          精细颜色变量调节
          <span class="tokens-count">{{ totalTokenCount }} 项</span>
        </span>
        <component :is="showCustomTokens ? ChevronUp : ChevronDown" :size="15" />
      </button>

      <div v-show="showCustomTokens" class="color-groups">
        <div v-for="group in COLOR_GROUPS" :key="group.label" class="color-group">
          <div class="color-group-head">
            <h3>{{ group.label }}</h3>
            <span class="group-count">{{ group.tokens.length }}</span>
          </div>
          <div class="color-grid">
            <label v-for="token in group.tokens" :key="token" class="color-field">
              <span class="color-label">{{ COLOR_LABELS[token] }}</span>
              <input
                :value="palette[token]"
                type="color"
                :aria-label="`${title}${COLOR_LABELS[token]}颜色`"
                @input="previewColor(token, ($event.target as HTMLInputElement).value)"
                @change="commitColor(token, ($event.target as HTMLInputElement).value)"
              />
              <code>{{ palette[token] }}</code>
            </label>
          </div>
        </div>
      </div>
    </div>
  </section>
</template>

<style scoped>
.palette-settings {
  display: grid;
  gap: 18px;
}

.palette-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 16px;
}

.palette-head h2 {
  margin: 0;
  font-size: 14.5px;
  font-weight: 650;
  color: var(--text-primary);
}

.palette-head p {
  margin: 4px 0 0;
  color: var(--text-secondary);
  font-size: 12px;
}

.palette-actions {
  display: flex;
  align-items: center;
  gap: 10px;
  flex: none;
}

.saved-state {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  padding: 2px 8px;
  border-radius: 99px;
  background: var(--success-soft);
  color: var(--success);
  font-size: 11px;
  font-weight: 550;
}

/* 主题分段切换条 */
.theme-bar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 10px;
}

.theme-segment {
  display: inline-flex;
  padding: 3px;
  border: 1px solid var(--border-subtle);
  border-radius: var(--radius-md);
  background: var(--bg-sunken);
  gap: 3px;
}

.segment-btn {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  height: 28px;
  padding: 0 12px;
  border: 1px solid transparent;
  border-radius: var(--radius-sm);
  background: transparent;
  color: var(--text-secondary);
  font-size: 12px;
  font-weight: 500;
  transition: background var(--motion-fast) var(--ease-out),
    color var(--motion-fast) var(--ease-out),
    border-color var(--motion-fast) var(--ease-out),
    box-shadow var(--motion-fast) var(--ease-out);
}

.segment-btn:hover {
  color: var(--text-primary);
}

.segment-btn.is-active {
  background: var(--bg-surface);
  border-color: var(--ink-stroke);
  color: var(--text-primary);
  font-weight: 600;
  box-shadow: none;
}

.active-theme-pill {
  display: inline-flex;
  align-items: center;
  height: 24px;
  padding: 0 9px;
  border-radius: 99px;
  background: var(--accent-soft);
  border: 1px solid var(--accent-border);
  color: var(--accent);
  font-size: 11px;
  font-weight: 550;
}

.apply-theme-btn {
  color: var(--accent);
}

/* 主题预设网格 */
.section-block {
  display: grid;
  gap: 9px;
}

.section-label-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.section-label {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  font-size: 12px;
  font-weight: 600;
  color: var(--text-secondary);
}

.section-meta {
  font-size: 11px;
  color: var(--text-tertiary);
}

.preset-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(175px, 1fr));
  gap: 10px;
}

.preset-card {
  display: flex;
  flex-direction: column;
  gap: 9px;
  padding: 10px 11px;
  border-style: solid;
  border-width: var(--ink-border-thin);
  border-color: var(--ink-stroke);
  border-radius: var(--radius-ink-md);
  background: var(--bg-surface);
  text-align: left;
  overflow: hidden;
  transition: border-color var(--motion-fast) var(--ease-out),
    transform var(--motion-fast) var(--ease-out),
    background var(--motion-fast) var(--ease-out);
}

.preset-card:hover {
  border-color: var(--ink-blue);
  transform: translateY(-2px);
  box-shadow: none;
}

.preset-card.is-selected {
  border-color: var(--ink-blue);
  border-width: var(--ink-border-width);
  background: color-mix(in srgb, var(--accent-soft) 55%, var(--bg-surface));
  box-shadow: none;
}

.preset-swatches {
  display: grid;
  grid-template-columns: repeat(4, 1fr);
  gap: 4px;
  height: 16px;
}

.preset-swatch {
  border-radius: 4px;
  border: 1px solid color-mix(in srgb, var(--text-primary) 14%, transparent);
}

.preset-info {
  display: flex;
  flex-direction: column;
  gap: 2px;
  min-width: 0;
}

.preset-title-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 6px;
}

.preset-name {
  font-size: 12.5px;
  font-weight: 650;
  color: var(--text-primary);
}

.preset-check {
  display: grid;
  place-items: center;
  width: 17px;
  height: 17px;
  border-radius: 99px;
  background: var(--action-fill);
  color: var(--text-on-accent);
  flex: none;
}

.preset-desc {
  font-size: 11px;
  color: var(--text-tertiary);
  line-height: 1.4;
}

/* 实时配色微缩预览 */
.preview-shell {
  display: grid;
  grid-template-columns: 38px minmax(0, 1fr);
  border-style: solid;
  border-width: var(--ink-border-thin);
  border-color: var(--pv-border);
  border-radius: var(--radius-ink-lg);
  background: var(--pv-app);
  overflow: hidden;
  box-shadow: none;
}

.pv-sidebar {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 7px;
  padding: 10px 0;
  background: var(--pv-sidebar);
  border-right: 1px solid var(--pv-border);
}

.pv-logo {
  width: 18px;
  height: 18px;
  border-radius: 5px;
  border: 1.4px solid var(--pv-text);
  background: var(--pv-action);
  margin-bottom: 4px;
}

.pv-nav {
  width: 18px;
  height: 6px;
  border-radius: 99px;
  background: var(--pv-border-strong);
  opacity: 0.7;
}

.pv-nav-active {
  background: var(--pv-accent);
  opacity: 1;
}

.pv-main {
  display: flex;
  flex-direction: column;
  background: var(--pv-canvas);
  min-width: 0;
}

.pv-topbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding: 7px 12px;
  background: var(--pv-surface);
  border-bottom: 1px solid var(--pv-border);
}

.pv-methods {
  display: flex;
  align-items: center;
  gap: 8px;
  font-family: var(--font-mono);
  font-size: 10.5px;
  font-weight: 700;
}

.pv-get { color: var(--pv-get); }
.pv-post { color: var(--pv-post); }
.pv-del { color: var(--pv-del); }

.pv-cursor-badge {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  font-size: 10.5px;
  color: var(--pv-text-3);
}

.pv-cursor-ring {
  display: grid;
  place-items: center;
  width: 16px;
  height: 16px;
  border-radius: 50%;
  border: 1.5px solid var(--pv-cursor-ring);
}

.pv-cursor-dot {
  width: 4px;
  height: 4px;
  border-radius: 50%;
  background: var(--pv-cursor-dot);
}

.pv-body {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 12px;
  padding: 12px 14px;
}

.pv-copy {
  display: flex;
  flex-direction: column;
  gap: 4px;
  min-width: 0;
}

.pv-title {
  font-size: 12.5px;
  font-weight: 650;
  color: var(--pv-text);
}

.pv-sub {
  font-size: 11px;
  color: var(--pv-text-3);
}

.pv-chips {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px;
  margin-top: 4px;
}

.pv-chip {
  display: inline-flex;
  align-items: center;
  height: 20px;
  padding: 0 7px;
  border-radius: 5px;
  font-size: 10px;
  font-weight: 600;
}

.pv-chip-ok { background: var(--pv-success-soft); color: var(--pv-success); }
.pv-chip-warn { background: var(--pv-warning-soft); color: var(--pv-warning); }
.pv-chip-err { background: var(--pv-danger-soft); color: var(--pv-danger); }

.pv-cta {
  display: inline-flex;
  align-items: center;
  height: 22px;
  padding: 0 9px;
  border-radius: 6px;
  background: var(--pv-action);
  color: var(--pv-on-accent);
  font-size: 10.5px;
  font-weight: 600;
}

.pv-avatar {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  padding: 5px 10px 5px 7px;
  border-radius: var(--radius-md);
  background: var(--pv-surface);
  border: 1px solid var(--pv-border);
  color: var(--pv-text-2);
  font-size: 11px;
}

/* 鼠标动效控制面板 */
.motion-panel {
  display: grid;
  gap: 12px;
  padding: 14px 15px;
  border: 1px solid var(--border-subtle);
  border-radius: var(--radius-lg);
  background: color-mix(in srgb, var(--bg-rail) 86%, var(--accent-soft) 14%);
  overflow: hidden;
}

.motion-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 12px;
}

.motion-title-wrap {
  display: flex;
  align-items: flex-start;
  gap: 9px;
}

.motion-icon {
  color: var(--accent);
  margin-top: 2px;
  flex: none;
}

.motion-title-wrap h3 {
  margin: 0;
  font-size: 13px;
  font-weight: 650;
  color: var(--text-primary);
}

.motion-title-wrap p {
  margin: 3px 0 0;
  font-size: 11.5px;
  color: var(--text-tertiary);
  line-height: 1.5;
}

.motion-toggles {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 8px;
}

.motion-option {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 10px;
  padding: 10px 11px;
  border: 1px solid var(--border-subtle);
  border-radius: var(--radius-md);
  background: var(--bg-surface);
  cursor: pointer;
  transition: border-color var(--motion-fast) var(--ease-out), background var(--motion-fast) var(--ease-out);
}

.motion-option-stack {
  flex-direction: column;
  align-items: stretch;
  gap: 8px;
  cursor: default;
}

.motion-option-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 10px;
  cursor: pointer;
}

.lens-radius-row {
  display: flex;
  align-items: center;
  gap: 8px;
  padding-top: 6px;
  border-top: 1px dashed var(--border-subtle);
}

.lens-radius-row.is-disabled {
  opacity: 0.48;
}

.lens-radius-label {
  font-size: 11px;
  color: var(--text-tertiary);
  white-space: nowrap;
}

.lens-radius-slider {
  flex: 1;
  min-width: 0;
  height: 4px;
  accent-color: var(--success);
  cursor: pointer;
}

.lens-radius-slider:disabled {
  cursor: not-allowed;
}

.lens-radius-value {
  min-width: 40px;
  text-align: right;
  font-size: 11px;
  color: var(--text-secondary);
}

.motion-option:hover {
  border-color: var(--accent-border);
  background: color-mix(in srgb, var(--bg-surface) 92%, var(--accent-soft) 8%);
}

.motion-option-text {
  display: flex;
  flex-direction: column;
  gap: 3px;
  min-width: 0;
}

.motion-option-name {
  font-size: 12px;
  font-weight: 600;
  color: var(--text-primary);
}

.motion-option-desc {
  font-size: 11px;
  color: var(--text-tertiary);
  line-height: 1.45;
}

.mini-switch {
  position: relative;
  display: inline-flex;
  flex: none;
  margin-top: 2px;
}

.mini-switch-input {
  position: absolute;
  width: 1px;
  height: 1px;
  opacity: 0;
}

.mini-switch-track {
  position: relative;
  display: inline-block;
  width: 32px;
  height: 18px;
  border: 1.2px solid var(--ink-stroke);
  border-radius: 99px;
  background: var(--bg-subtle);
  transition: background var(--motion-fast) var(--ease-out), border-color var(--motion-fast) var(--ease-out);
}

.mini-switch-track::after {
  content: '';
  position: absolute;
  top: 1px;
  left: 1px;
  width: 14px;
  height: 14px;
  border-radius: 50%;
  border: 1px solid var(--ink-stroke);
  background: var(--switch-thumb);
  box-shadow: none;
  transition: transform var(--motion-fast) var(--ease-out);
}

.mini-switch-input:checked + .mini-switch-track {
  background: var(--action-fill);
  border-color: var(--ink-stroke);
}

.mini-switch-input:checked + .mini-switch-track::after {
  transform: translateX(14px);
}

.mini-switch-input:focus-visible + .mini-switch-track {
  outline: 2px solid var(--accent);
  outline-offset: 2px;
}

.motion-playground {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 10px;
  padding: 10px 12px;
  border: 1px dashed var(--accent-border);
  border-radius: var(--radius-md);
  background: var(--bg-surface);
  overflow: hidden;
}

.playground-label {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  color: var(--accent);
  font-size: 11.5px;
  font-weight: 600;
  white-space: nowrap;
}

.playground-btn {
  flex: none;
}

.playground-input {
  flex: 1;
  min-width: 180px;
  height: 28px;
  font-size: 11.5px;
}

/* 精细颜色令牌调节 */
.tokens-section {
  display: grid;
  gap: 12px;
}

.tokens-toggle {
  display: flex;
  align-items: center;
  justify-content: space-between;
  width: 100%;
  padding: 9px 12px;
  border: 1px solid var(--border-subtle);
  border-radius: var(--radius-md);
  background: var(--bg-rail);
  color: var(--text-primary);
  font-size: 12.5px;
  font-weight: 600;
  transition: border-color var(--motion-fast) var(--ease-out), background var(--motion-fast) var(--ease-out);
}

.tokens-toggle:hover {
  border-color: var(--border-default);
  background: var(--bg-hover);
}

.tokens-toggle-title {
  display: inline-flex;
  align-items: center;
  gap: 8px;
}

.tokens-count,
.group-count {
  display: inline-flex;
  align-items: center;
  height: 18px;
  padding: 0 6px;
  border-radius: 99px;
  background: var(--bg-subtle);
  color: var(--text-tertiary);
  font-size: 10.5px;
  font-weight: 500;
}

.color-groups {
  display: grid;
  gap: 14px;
}

.color-group {
  display: grid;
  gap: 7px;
}

.color-group-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.color-group h3 {
  margin: 0;
  color: var(--text-secondary);
  font-size: 12px;
  font-weight: 600;
}

.color-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(190px, 1fr));
  gap: 6px;
}

.color-field {
  display: grid;
  grid-template-columns: minmax(0, 1fr) 30px 58px;
  align-items: center;
  gap: 8px;
  min-width: 0;
  min-height: 34px;
  padding: 4px 8px;
  border: 1px solid var(--border-subtle);
  border-radius: var(--radius-sm);
  background: var(--bg-surface);
  transition: border-color var(--motion-fast) var(--ease-out), background var(--motion-fast) var(--ease-out);
}

.color-field:hover {
  border-color: var(--accent-border);
  background: var(--bg-hover);
}

.color-label {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-size: 12px;
}

.color-field input {
  width: 28px;
  height: 24px;
  padding: 1px;
  border: 1px solid var(--border-default);
  border-radius: 5px;
  background: var(--bg-surface);
  cursor: pointer;
}

.color-field code {
  color: var(--text-tertiary);
  font-size: 10px;
  text-align: end;
}

@media (max-width: 720px) {
  .motion-toggles {
    grid-template-columns: 1fr;
  }
}

@media (max-width: 640px) {
  .palette-head,
  .motion-head {
    flex-direction: column;
  }

  .palette-actions {
    width: 100%;
    justify-content: space-between;
  }
}
</style>
