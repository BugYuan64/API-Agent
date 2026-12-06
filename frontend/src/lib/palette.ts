/** Central light/dark default color palettes and browser-local customization. */
export type PaletteTheme = 'dark' | 'light'

export const PALETTE_STORAGE_KEY = 'api-agent.palette'

/** 暗色默认：墨夜手绘 — 哑光炭黑画纸配粉白墨线与唯一亮蓝强调色（扁平无渐变无阴影）。 */
const DARK_DEFAULT: Record<string, string> = {
  'bg-app': '#0d0d0c', 'bg-canvas': '#141412', 'bg-sidebar': '#111110', 'bg-surface': '#181816',
  'bg-rail': '#131311', 'bg-subtle': '#21211e', 'bg-sunken': '#10100e', 'bg-input': '#161614',
  'bg-hover': '#262622', 'bg-active': '#172b40', 'text-primary': '#f7f5f0', 'text-secondary': '#d4d1c8',
  'text-tertiary': '#a3a19a', 'text-inverse': '#0a0a0a', 'text-on-accent': '#0a0a0a', 'switch-thumb': '#fcfbf9',
  'border-subtle': '#30302b', 'border-default': '#e8e5dc', 'border-strong': '#f7f5f0',
  accent: '#4da6ff', 'accent-hover': '#75bcff', 'accent-soft': '#13273d', 'accent-border': '#1e90ff',
  'action-fill': '#1e90ff', 'action-fill-hover': '#3aa0ff',
  success: '#4ad692', 'success-soft': '#132a1f', 'success-border': '#2e7d57',
  warning: '#f0be56', 'warning-soft': '#2c2312', 'warning-border': '#8c6922',
  danger: '#f27885', 'danger-soft': '#2f161b', 'danger-border': '#963b47',
  info: '#4da6ff', 'info-soft': '#13273d', 'info-border': '#1e90ff',
  'method-get': '#4ad692', 'method-post': '#4da6ff', 'method-put': '#f0be56', 'method-patch': '#d4d1c8', 'method-delete': '#f27885',
  'border-highlight': '#1e90ff',
  'logo-color': '#1e90ff', 'assistant-color': '#3c82f6', 'assistant-eye-color': '#ffffff',
  'cursor-dot': '#f7f5f0', 'cursor-ring': '#1e90ff', 'modal-backdrop': '#0a0a0a',
}

/** 亮色默认：手绘墨线 — 米白纸张 #FCFBF9、粗黑墨线 #0A0A0A 与唯一强调色亮蓝 #1E90FF。 */
const LIGHT_DEFAULT: Record<string, string> = {
  'bg-app': '#f3f1ea', 'bg-canvas': '#fcfbf9', 'bg-sidebar': '#f4f2ec', 'bg-surface': '#fcfbf9',
  'bg-rail': '#f4f2ec', 'bg-subtle': '#efece4', 'bg-sunken': '#f4f2ec', 'bg-input': '#fcfbf9',
  'bg-hover': '#ece9e0', 'bg-active': '#e6f2ff', 'text-primary': '#0a0a0a', 'text-secondary': '#2b2b28',
  'text-tertiary': '#52524c', 'text-inverse': '#fcfbf9', 'text-on-accent': '#0a0a0a', 'switch-thumb': '#fcfbf9',
  'border-subtle': '#d4d0c5', 'border-default': '#0a0a0a', 'border-strong': '#0a0a0a',
  accent: '#0b6ed4', 'accent-hover': '#0856a8', 'accent-soft': '#e8f4ff', 'accent-border': '#1e90ff',
  'action-fill': '#1e90ff', 'action-fill-hover': '#3aa0ff',
  success: '#116d43', 'success-soft': '#ebf7f0', 'success-border': '#116d43',
  warning: '#8c530e', 'warning-soft': '#fdf5e6', 'warning-border': '#8c530e',
  danger: '#b82535', 'danger-soft': '#fdedef', 'danger-border': '#b82535',
  info: '#0b6ed4', 'info-soft': '#e8f4ff', 'info-border': '#1e90ff',
  'method-get': '#116d43', 'method-post': '#0b6ed4', 'method-put': '#8c530e', 'method-patch': '#2b2b28', 'method-delete': '#b82535',
  'border-highlight': '#1e90ff',
  'logo-color': '#1e90ff', 'assistant-color': '#3c82f6', 'assistant-eye-color': '#ffffff',
  'cursor-dot': '#0a0a0a', 'cursor-ring': '#1e90ff', 'modal-backdrop': '#0a0a0a',
}

export const DEFAULT_PALETTES: Record<PaletteTheme, Record<string, string>> = {
  dark: DARK_DEFAULT,
  light: LIGHT_DEFAULT,
}

/** Read validated user overrides without modifying the canonical defaults. */
export function readPaletteOverrides(): Partial<Record<PaletteTheme, Record<string, string>>> {
  try {
    const parsed: unknown = JSON.parse(window.localStorage.getItem(PALETTE_STORAGE_KEY) ?? '{}')
    if (!parsed || typeof parsed !== 'object') return {}
    const source = parsed as Record<string, unknown>
    return Object.fromEntries((['dark', 'light'] as const).map(theme => {
      const values = source[theme]
      if (!values || typeof values !== 'object') return [theme, {}]
      const valid = Object.fromEntries(Object.entries(values).filter(([key, value]) =>
        Object.hasOwn(DEFAULT_PALETTES[theme], key) && typeof value === 'string' && /^#[\da-f]{6}$/i.test(value),
      ))
      return [theme, valid]
    }))
  } catch {
    return {}
  }
}

/** Return a fresh merged palette so controls cannot mutate frozen defaults. */
export function getPalette(theme: PaletteTheme): Record<string, string> {
  return { ...DEFAULT_PALETTES[theme], ...readPaletteOverrides()[theme] }
}

/** Apply every shared token to the root so all components update together. */
export function applyPalette(theme: PaletteTheme, palette = getPalette(theme)): void {
  if (typeof document === 'undefined') return
  const root = document.documentElement
  for (const [token, value] of Object.entries(palette)) root.style.setProperty(`--palette-${token}`, value)
}

/** Persist one theme's customization; other theme values and defaults remain untouched. */
export function savePalette(theme: PaletteTheme, palette: Record<string, string>): void {
  const all = readPaletteOverrides()
  const valid = Object.fromEntries(Object.entries(palette).filter(([key, value]) =>
    Object.hasOwn(DEFAULT_PALETTES[theme], key) && /^#[\da-f]{6}$/i.test(value),
  ))
  all[theme] = valid
  try { window.localStorage.setItem(PALETTE_STORAGE_KEY, JSON.stringify(all)) } catch { /* Current colors remain active for this session. */ }
  if (document.documentElement.dataset.theme === theme) {
    applyPalette(theme, { ...DEFAULT_PALETTES[theme], ...valid })
  }
}

/** Reset only the active theme to the canonical palette. */
export function resetPalette(theme: PaletteTheme): void {
  const all = readPaletteOverrides()
  delete all[theme]
  try { window.localStorage.setItem(PALETTE_STORAGE_KEY, JSON.stringify(all)) } catch { /* Runtime defaults still apply. */ }
  if (document.documentElement.dataset.theme === theme) applyPalette(theme, DEFAULT_PALETTES[theme])
}
