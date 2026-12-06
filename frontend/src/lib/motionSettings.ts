/** 浏览器本地鼠标动效偏好：统一控制自定义阻尼光标、磁力/光晕跟随、点击涟漪与指针文字变绿透镜。 */
import { reactive } from 'vue'

export interface MotionSettings {
  customCursor: boolean
  pointerEffects: boolean
  clickRipple: boolean
  greenTextLens: boolean
  greenTextRadius: number
}

export const MOTION_STORAGE_KEY = 'api-agent.motion'
export const MIN_GREEN_TEXT_RADIUS = 24
export const MAX_GREEN_TEXT_RADIUS = 120

export const DEFAULT_MOTION_SETTINGS: Readonly<MotionSettings> = Object.freeze({
  customCursor: true,
  pointerEffects: true,
  clickRipple: true,
  greenTextLens: true,
  greenTextRadius: 56,
})

function clampGreenTextRadius(value: unknown): number {
  if (typeof value !== 'number' || !Number.isFinite(value)) {
    return DEFAULT_MOTION_SETTINGS.greenTextRadius
  }
  return Math.min(MAX_GREEN_TEXT_RADIUS, Math.max(MIN_GREEN_TEXT_RADIUS, Math.round(value)))
}

function readStoredMotion(): MotionSettings {
  if (typeof window === 'undefined') return { ...DEFAULT_MOTION_SETTINGS }
  try {
    const raw = window.localStorage.getItem(MOTION_STORAGE_KEY)
    if (!raw) return { ...DEFAULT_MOTION_SETTINGS }
    const parsed: unknown = JSON.parse(raw)
    if (!parsed || typeof parsed !== 'object') return { ...DEFAULT_MOTION_SETTINGS }
    const obj = parsed as Record<string, unknown>
    return {
      customCursor: typeof obj.customCursor === 'boolean' ? obj.customCursor : DEFAULT_MOTION_SETTINGS.customCursor,
      pointerEffects: typeof obj.pointerEffects === 'boolean' ? obj.pointerEffects : DEFAULT_MOTION_SETTINGS.pointerEffects,
      clickRipple: typeof obj.clickRipple === 'boolean' ? obj.clickRipple : DEFAULT_MOTION_SETTINGS.clickRipple,
      greenTextLens: typeof obj.greenTextLens === 'boolean' ? obj.greenTextLens : DEFAULT_MOTION_SETTINGS.greenTextLens,
      greenTextRadius: clampGreenTextRadius(obj.greenTextRadius),
    }
  } catch {
    return { ...DEFAULT_MOTION_SETTINGS }
  }
}

function writeStoredMotion(settings: MotionSettings): void {
  if (typeof window === 'undefined') return
  try {
    window.localStorage.setItem(MOTION_STORAGE_KEY, JSON.stringify(settings))
  } catch {
    // 隐私模式或存储受限时保持内存态生效。
  }
}

const state = reactive<MotionSettings>(readStoredMotion())

/** 将当前动效开关同步到 html data 属性与 CSS 变量，供纯 CSS 规则快速感知。 */
export function syncMotionDataset(settings: MotionSettings = state): void {
  if (typeof document === 'undefined') return
  const root = document.documentElement
  root.dataset.customCursor = settings.customCursor ? 'on' : 'off'
  root.dataset.pointerEffects = settings.pointerEffects ? 'on' : 'off'
  root.dataset.clickRipple = settings.clickRipple ? 'on' : 'off'
  root.dataset.greenTextLens = settings.greenTextLens ? 'on' : 'off'
  root.style.setProperty('--cursor-text-lens-radius', `${clampGreenTextRadius(settings.greenTextRadius)}px`)
}

/** 重新从 localStorage 同步动效偏好（应用初始化或测试重置后调用）。 */
export function initializeMotionSettings(): MotionSettings {
  const next = readStoredMotion()
  state.customCursor = next.customCursor
  state.pointerEffects = next.pointerEffects
  state.clickRipple = next.clickRipple
  state.greenTextLens = next.greenTextLens
  state.greenTextRadius = next.greenTextRadius
  syncMotionDataset(state)
  return state
}

/** 更新单项或多项动效偏好并立即持久化。 */
export function updateMotionSettings(patch: Partial<MotionSettings>): MotionSettings {
  if (typeof patch.customCursor === 'boolean') state.customCursor = patch.customCursor
  if (typeof patch.pointerEffects === 'boolean') state.pointerEffects = patch.pointerEffects
  if (typeof patch.clickRipple === 'boolean') state.clickRipple = patch.clickRipple
  if (typeof patch.greenTextLens === 'boolean') state.greenTextLens = patch.greenTextLens
  if (typeof patch.greenTextRadius === 'number') state.greenTextRadius = clampGreenTextRadius(patch.greenTextRadius)
  writeStoredMotion({
    customCursor: state.customCursor,
    pointerEffects: state.pointerEffects,
    clickRipple: state.clickRipple,
    greenTextLens: state.greenTextLens,
    greenTextRadius: state.greenTextRadius,
  })
  syncMotionDataset(state)
  return state
}

/** 重置动效偏好为默认值。 */
export function resetMotionSettings(): MotionSettings {
  if (typeof window !== 'undefined') {
    try {
      window.localStorage.removeItem(MOTION_STORAGE_KEY)
    } catch {
      // ignore
    }
  }
  state.customCursor = DEFAULT_MOTION_SETTINGS.customCursor
  state.pointerEffects = DEFAULT_MOTION_SETTINGS.pointerEffects
  state.clickRipple = DEFAULT_MOTION_SETTINGS.clickRipple
  state.greenTextLens = DEFAULT_MOTION_SETTINGS.greenTextLens
  state.greenTextRadius = DEFAULT_MOTION_SETTINGS.greenTextRadius
  syncMotionDataset(state)
  return state
}

/** 响应式只读/可操作入口，所有组件共享同一份状态。 */
export function useMotionSettings() {
  return {
    settings: state,
    update: updateMotionSettings,
    reset: resetMotionSettings,
  }
}
