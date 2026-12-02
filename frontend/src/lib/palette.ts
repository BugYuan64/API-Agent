/** Central light/dark default color palettes and browser-local customization. */
export type PaletteTheme = 'dark' | 'light'

export const PALETTE_STORAGE_KEY = 'api-agent.palette'

/** 暗色默认：深空星靛 — 午夜蓝黑层级配柔和暮紫高光与清透语义色。 */
const DARK_DEFAULT: Record<string, string> = {
  'bg-app': '#0b0c12', 'bg-canvas': '#12141e', 'bg-sidebar': '#0e1018', 'bg-surface': '#171a26',
  'bg-rail': '#141723', 'bg-subtle': '#1d2130', 'bg-sunken': '#0f111a', 'bg-input': '#131622',
  'bg-hover': '#23273a', 'bg-active': '#2a2f47', 'text-primary': '#f2f3fa', 'text-secondary': '#c2c5db',
  'text-tertiary': '#9499b8', 'text-inverse': '#0e1018', 'text-on-accent': '#ffffff', 'switch-thumb': '#ffffff',
  'border-subtle': '#24283b', 'border-default': '#323750', 'border-strong': '#4f5678',
  accent: '#a89eff', 'accent-hover': '#c4bdff', 'accent-soft': '#231f42', 'accent-border': '#4d4388',
  'action-fill': '#5b4ee0', 'action-fill-hover': '#685be8',
  success: '#5ee2a8', 'success-soft': '#14332a', 'success-border': '#265c49',
  warning: '#f2c66d', 'warning-soft': '#342917', 'warning-border': '#5f4a24',
  danger: '#f68e9c', 'danger-soft': '#371d26', 'danger-border': '#673344',
  info: '#7cc4fa', 'info-soft': '#172e45', 'info-border': '#2c5278',
  'method-get': '#5ee2a8', 'method-post': '#f2c66d', 'method-put': '#7cc4fa', 'method-patch': '#c4a6ff', 'method-delete': '#f68e9c',
  'shadow-color': '#05060c', 'border-highlight': '#8c7dff', 'brand-highlight': '#5b4ee0', 'brand-start': '#b5a8ff',
  'logo-color': '#8678ff', 'assistant-color': '#3c82f6', 'assistant-eye-color': '#ffffff',
  'cursor-dot': '#f2f3fa', 'cursor-ring': '#a89eff', 'modal-backdrop': '#070811',
}

/** 亮色默认：晨雾薰衣草 — 借鉴柔和薰衣草雾底、纯白浮层与暮紫强调色。 */
const LIGHT_DEFAULT: Record<string, string> = {
  'bg-app': '#eceefa', 'bg-canvas': '#f6f7fe', 'bg-sidebar': '#e8eaf8', 'bg-surface': '#ffffff',
  'bg-rail': '#f2f3fc', 'bg-subtle': '#eef0fa', 'bg-sunken': '#f1f2fb', 'bg-input': '#ffffff',
  'bg-hover': '#e4e6f7', 'bg-active': '#dadcf5', 'text-primary': '#1b1b26', 'text-secondary': '#47445e',
  'text-tertiary': '#625e7a', 'text-inverse': '#ffffff', 'text-on-accent': '#ffffff', 'switch-thumb': '#ffffff',
  'border-subtle': '#e1e2f2', 'border-default': '#cfd2e9', 'border-strong': '#9e9fc2',
  accent: '#4f3fc7', 'accent-hover': '#3e2fb0', 'accent-soft': '#ece9ff', 'accent-border': '#cbc2fb',
  'action-fill': '#5242cf', 'action-fill-hover': '#4333ba',
  success: '#11744d', 'success-soft': '#e7f7ef', 'success-border': '#bae5d0',
  warning: '#955b14', 'warning-soft': '#fff4df', 'warning-border': '#efd4a1',
  danger: '#be3144', 'danger-soft': '#ffedf0', 'danger-border': '#f2c2ca',
  info: '#1f63ad', 'info-soft': '#eaf3ff', 'info-border': '#c0daf7',
  'method-get': '#11744d', 'method-post': '#955b14', 'method-put': '#1f63ad', 'method-patch': '#7449b8', 'method-delete': '#be3144',
  'shadow-color': '#2a1e56', 'border-highlight': '#6d5ce7', 'brand-highlight': '#5242cf', 'brand-start': '#a99cf8',
  'logo-color': '#5242cf', 'assistant-color': '#3c82f6', 'assistant-eye-color': '#ffffff',
  'cursor-dot': '#1b1b26', 'cursor-ring': '#6d5ce7', 'modal-backdrop': '#1b1736',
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
