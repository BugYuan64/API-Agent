/** 主题预设、分组标签与预设匹配逻辑：仅由设置页按需加载，避免拖大首屏主包。 */
import { DEFAULT_PALETTES, type PaletteTheme } from './palette'

export interface PalettePreset {
  id: string
  name: string
  description: string
  swatches: readonly [string, string, string, string]
  colors: Record<string, string>
}

export const COLOR_GROUPS = [
  { label: '界面背景', tokens: ['bg-app', 'bg-canvas', 'bg-sidebar', 'bg-surface', 'bg-rail', 'bg-subtle', 'bg-sunken', 'bg-input', 'bg-hover', 'bg-active', 'switch-thumb', 'modal-backdrop'] },
  { label: '文字与边框', tokens: ['text-primary', 'text-secondary', 'text-tertiary', 'text-inverse', 'text-on-accent', 'border-subtle', 'border-default', 'border-strong', 'border-highlight'] },
  { label: '强调色', tokens: ['accent', 'accent-hover', 'accent-soft', 'accent-border', 'action-fill', 'action-fill-hover'] },
  { label: '状态色', tokens: ['success', 'success-soft', 'success-border', 'warning', 'warning-soft', 'warning-border', 'danger', 'danger-soft', 'danger-border', 'info', 'info-soft', 'info-border'] },
  { label: '请求方法', tokens: ['method-get', 'method-post', 'method-put', 'method-patch', 'method-delete'] },
  { label: '品牌、光标与阴影', tokens: ['logo-color', 'assistant-color', 'assistant-eye-color', 'brand-highlight', 'brand-start', 'cursor-dot', 'cursor-ring', 'shadow-color'] },
] as const

export const COLOR_LABELS: Record<string, string> = {
  'bg-app': '应用底色', 'bg-canvas': '工作画布', 'bg-sidebar': '侧栏背景', 'bg-surface': '面板背景',
  'bg-rail': '次级面板', 'bg-subtle': '控件背景', 'bg-sunken': '内嵌背景', 'bg-input': '输入框背景',
  'bg-hover': '悬停背景', 'bg-active': '选中背景', 'text-primary': '主要文字', 'text-secondary': '次要文字',
  'text-tertiary': '辅助文字', 'text-inverse': '反色文字', 'text-on-accent': '强调色上文字',
  'border-subtle': '弱边框', 'border-default': '标准边框', 'border-strong': '强调边框',
  accent: '强调色', 'accent-hover': '强调色悬停', 'accent-soft': '强调色浅底', 'accent-border': '强调色边框',
  'action-fill': '主要操作', 'action-fill-hover': '主要操作悬停',
  success: '成功文字', 'success-soft': '成功浅底', 'success-border': '成功边框',
  warning: '警告文字', 'warning-soft': '警告浅底', 'warning-border': '警告边框',
  danger: '错误文字', 'danger-soft': '错误浅底', 'danger-border': '错误边框',
  info: '信息文字', 'info-soft': '信息浅底', 'info-border': '信息边框',
  'method-get': 'GET', 'method-post': 'POST', 'method-put': 'PUT', 'method-patch': 'PATCH', 'method-delete': 'DELETE',
  'shadow-color': '阴影', 'border-highlight': '高亮边框',
  'logo-color': '项目 Logo 配色', 'assistant-color': 'AI 助手脸部底色', 'assistant-eye-color': 'AI 助手表情眼色',
  'brand-highlight': '品牌高光', 'brand-start': '品牌渐变起点', 'cursor-dot': '光标中心圆点', 'cursor-ring': '光标追赶外圈',
  'switch-thumb': '开关滑块', 'modal-backdrop': '弹窗遮罩',
}

const DARK_DEFAULT = DEFAULT_PALETTES.dark
const LIGHT_DEFAULT = DEFAULT_PALETTES.light

/** 精选主题预设：每套均满足 WCAG AA 文本/主操作对比度，支持在设置页一键切换。 */
export const PALETTE_PRESETS: Record<PaletteTheme, readonly PalettePreset[]> = {
  dark: [
    {
      id: 'indigo-night',
      name: '深空星靛',
      description: '默认 · 午夜蓝黑与暮紫高光',
      swatches: ['#0e1018', '#171a26', '#5b4ee0', '#a89eff'],
      colors: DARK_DEFAULT,
    },
    {
      id: 'aurora-teal',
      name: '极光青岚',
      description: '深海青墨配澄澈青碧点缀',
      swatches: ['#091216', '#101d23', '#0b6e78', '#56dfd8'],
      colors: {
        ...DARK_DEFAULT,
        'bg-app': '#070e12', 'bg-canvas': '#0c171c', 'bg-sidebar': '#091216', 'bg-surface': '#112027',
        'bg-rail': '#0e1b21', 'bg-subtle': '#172932', 'bg-sunken': '#0a1419', 'bg-input': '#0e1c22',
        'bg-hover': '#1c323d', 'bg-active': '#223c49',
        'text-primary': '#ecf8f8', 'text-secondary': '#b6d0d4', 'text-tertiary': '#8aa9b0',
        'border-subtle': '#1d323b', 'border-default': '#284450', 'border-strong': '#3f6778',
        accent: '#56dfd8', 'accent-hover': '#86ece6', 'accent-soft': '#123338', 'accent-border': '#25666e',
        'action-fill': '#0b6e78', 'action-fill-hover': '#0e7c86',
        'border-highlight': '#46c8c3', 'brand-highlight': '#0b6e78', 'brand-start': '#74ece5',
        'logo-color': '#35cbc5', 'cursor-dot': '#ecf8f8', 'cursor-ring': '#56dfd8',
        'shadow-color': '#03080b', 'modal-backdrop': '#040a0d',
      },
    },
    {
      id: 'amber-studio',
      name: '暮夜琥珀',
      description: '暖黑胶片质感与琥珀鎏金',
      swatches: ['#110f0d', '#1c1915', '#9e500a', '#f5be6b'],
      colors: {
        ...DARK_DEFAULT,
        'bg-app': '#0d0b09', 'bg-canvas': '#15120f', 'bg-sidebar': '#110f0d', 'bg-surface': '#1d1915',
        'bg-rail': '#181512', 'bg-subtle': '#26211c', 'bg-sunken': '#12100d', 'bg-input': '#171410',
        'bg-hover': '#2e2822', 'bg-active': '#393129',
        'text-primary': '#faf3e8', 'text-secondary': '#d1c4b2', 'text-tertiary': '#a99b88',
        'border-subtle': '#2d261f', 'border-default': '#3e352b', 'border-strong': '#635545',
        accent: '#f5be6b', 'accent-hover': '#fad193', 'accent-soft': '#332515', 'accent-border': '#6d4c24',
        'action-fill': '#9e500a', 'action-fill-hover': '#ad590d',
        'border-highlight': '#df9c46', 'brand-highlight': '#9e500a', 'brand-start': '#f5c77e',
        'logo-color': '#e8a245', 'cursor-dot': '#faf3e8', 'cursor-ring': '#f5be6b',
        'shadow-color': '#080604', 'modal-backdrop': '#0a0806',
      },
    },
    {
      id: 'rose-obsidian',
      name: '黑曜玫瑰',
      description: '深邃梅紫黑曜与轻盈樱粉',
      swatches: ['#120d14', '#1d1621', '#ad3366', '#f498bc'],
      colors: {
        ...DARK_DEFAULT,
        'bg-app': '#0d090f', 'bg-canvas': '#151018', 'bg-sidebar': '#120d14', 'bg-surface': '#1d1621',
        'bg-rail': '#18121c', 'bg-subtle': '#261d2c', 'bg-sunken': '#120d15', 'bg-input': '#17111b',
        'bg-hover': '#2f2336', 'bg-active': '#3a2b43',
        'text-primary': '#fbf1f6', 'text-secondary': '#d4becb', 'text-tertiary': '#aa92a3',
        'border-subtle': '#2d2233', 'border-default': '#3f2f47', 'border-strong': '#634a70',
        accent: '#f498bc', 'accent-hover': '#f9b7d0', 'accent-soft': '#371b2b', 'accent-border': '#75385a',
        'action-fill': '#ad3366', 'action-fill-hover': '#bf3c72',
        'border-highlight': '#df729d', 'brand-highlight': '#ad3366', 'brand-start': '#f6adc9',
        'logo-color': '#e06798', 'cursor-dot': '#fbf1f6', 'cursor-ring': '#f498bc',
        'shadow-color': '#08040a', 'modal-backdrop': '#0a060c',
      },
    },
  ],
  light: [
    {
      id: 'lavender-mist',
      name: '晨雾薰衣草',
      description: '默认 · 轻雾紫白与深暮靛蓝',
      swatches: ['#e8eaf8', '#ffffff', '#5242cf', '#6d5ce7'],
      colors: LIGHT_DEFAULT,
    },
    {
      id: 'mint-breeze',
      name: '晴空薄荷',
      description: '冰川薄荷画布与深翠青操作色',
      swatches: ['#e5f1ef', '#ffffff', '#0f736b', '#14877d'],
      colors: {
        ...LIGHT_DEFAULT,
        'bg-app': '#e6f1f0', 'bg-canvas': '#f4faf9', 'bg-sidebar': '#e3efee', 'bg-surface': '#ffffff',
        'bg-rail': '#eef7f6', 'bg-subtle': '#eaf3f2', 'bg-sunken': '#edf5f4', 'bg-input': '#ffffff',
        'bg-hover': '#dceceb', 'bg-active': '#cfe5e3',
        'text-primary': '#132424', 'text-secondary': '#3b5656', 'text-tertiary': '#526f70',
        'border-subtle': '#d8e9e7', 'border-default': '#c3dbd8', 'border-strong': '#8db3ae',
        accent: '#0f736b', 'accent-hover': '#0a5e58', 'accent-soft': '#e2f6f3', 'accent-border': '#b2dfd9',
        'action-fill': '#0f736b', 'action-fill-hover': '#0b615a',
        'border-highlight': '#18968b', 'brand-highlight': '#0f736b', 'brand-start': '#6ad4c8',
        'logo-color': '#0f736b', 'cursor-dot': '#132424', 'cursor-ring': '#14877d',
        'shadow-color': '#103533', 'modal-backdrop': '#102626',
      },
    },
    {
      id: 'warm-editorial',
      name: '暖纸珊瑚',
      description: '温润象牙纸面配赤陶珊瑚红',
      swatches: ['#f2ece4', '#ffffff', '#b53f26', '#d45a3f'],
      colors: {
        ...LIGHT_DEFAULT,
        'bg-app': '#f2ece4', 'bg-canvas': '#faf6f1', 'bg-sidebar': '#efe8df', 'bg-surface': '#ffffff',
        'bg-rail': '#f6f1ea', 'bg-subtle': '#f3ede5', 'bg-sunken': '#f4eee6', 'bg-input': '#ffffff',
        'bg-hover': '#e9e0d5', 'bg-active': '#e2d6c8',
        'text-primary': '#261e1a', 'text-secondary': '#594b43', 'text-tertiary': '#716158',
        'border-subtle': '#e9dfd3', 'border-default': '#dacdbf', 'border-strong': '#b09d8b',
        accent: '#b53f26', 'accent-hover': '#96311c', 'accent-soft': '#fdeee9', 'accent-border': '#f0c5b8',
        'action-fill': '#b53f26', 'action-fill-hover': '#9d341e',
        'border-highlight': '#d45a3f', 'brand-highlight': '#b53f26', 'brand-start': '#f09f89',
        'logo-color': '#b53f26', 'cursor-dot': '#261e1a', 'cursor-ring': '#c84f34',
        'shadow-color': '#3b2419', 'modal-backdrop': '#281b15',
      },
    },
    {
      id: 'graphite-paper',
      name: '极简石墨',
      description: '理性中性浅灰与清锐钴蓝',
      swatches: ['#eceef2', '#ffffff', '#2d53b8', '#466fd4'],
      colors: {
        ...LIGHT_DEFAULT,
        'bg-app': '#eceef2', 'bg-canvas': '#f7f8fb', 'bg-sidebar': '#e9ecf1', 'bg-surface': '#ffffff',
        'bg-rail': '#f2f4f8', 'bg-subtle': '#eef0f5', 'bg-sunken': '#f0f2f6', 'bg-input': '#ffffff',
        'bg-hover': '#e2e6ee', 'bg-active': '#d7dde9',
        'text-primary': '#1a1f2b', 'text-secondary': '#454e61', 'text-tertiary': '#5d677c',
        'border-subtle': '#dfe3ec', 'border-default': '#ccd2df', 'border-strong': '#99a3b8',
        accent: '#2d53b8', 'accent-hover': '#22429a', 'accent-soft': '#eaf0ff', 'accent-border': '#c2d3fa',
        'action-fill': '#2d53b8', 'action-fill-hover': '#2345a0',
        'border-highlight': '#466fd4', 'brand-highlight': '#2d53b8', 'brand-start': '#8caaf4',
        'logo-color': '#2d53b8', 'cursor-dot': '#1a1f2b', 'cursor-ring': '#3f68d0',
        'shadow-color': '#18243d', 'modal-backdrop': '#141c2c',
      },
    },
  ],
}

/** Match the active color map against a built-in preset (case-insensitive hex comparison). */
export function matchPalettePreset(theme: PaletteTheme, palette: Record<string, string>): string | null {
  const presets = PALETTE_PRESETS[theme]
  for (const preset of presets) {
    let matches = true
    for (const [token, expected] of Object.entries(preset.colors)) {
      if ((palette[token] ?? '').toLowerCase() !== expected.toLowerCase()) {
        matches = false
        break
      }
    }
    if (matches) return preset.id
  }
  return null
}
