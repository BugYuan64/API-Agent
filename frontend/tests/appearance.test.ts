/** 外观偏好、调色板对比度与真实侧栏组件回归。 */
import fs from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import { defineComponent, h, nextTick, reactive } from 'vue'
import { mount } from '@vue/test-utils'
import { describe, expect, it, vi } from 'vitest'
import {
  SIDEBAR_STORAGE_KEY,
  THEME_STORAGE_KEY,
  applyTheme,
  initializeAppearance,
  readSidebarCollapsed,
  readTheme,
  transitionTheme,
  writeSidebarCollapsed,
  writeTheme,
} from '@/lib/appearance'
import {
  DEFAULT_PALETTES,
  getPalette,
  resetPalette,
  savePalette,
} from '@/lib/palette'
import { COLOR_LABELS } from '@/lib/palettePresets'

const routeState = reactive({ path: '/testcases' })

vi.mock('vue-router', async () => {
  const actual = await vi.importActual<typeof import('vue-router')>('vue-router')
  return {
    ...actual,
    useRoute: () => routeState,
    RouterLink: defineComponent({
      name: 'RouterLink',
      props: { to: { type: String, required: true } },
      setup(props, { attrs, slots }) {
        return () => h('a', { ...attrs, href: props.to }, slots.default?.())
      },
    }),
  }
})

import AppSidebar from '@/components/AppSidebar.vue'

const FRONTEND_ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..')

function contrastRatio(foreground: string, background: string): number {
  function luminance(hex: string): number {
    const channels = (hex.slice(1).match(/../g) ?? []).map(value => parseInt(value, 16) / 255)
    const [red, green, blue] = channels.map(value =>
      value <= 0.04045 ? value / 12.92 : ((value + 0.055) / 1.055) ** 2.4,
    )
    return 0.2126 * red + 0.7152 * green + 0.0722 * blue
  }
  const levels = [luminance(foreground), luminance(background)].sort((a, b) => b - a)
  return (levels[0] + 0.05) / (levels[1] + 0.05)
}

describe('appearance, theme palette, and AppSidebar', () => {
  it('theme and collapsed preference survive reload and reject unknown persisted values', () => {
    expect(readTheme()).toBe('dark')
    expect(readSidebarCollapsed()).toBe(false)
    writeTheme('light')
    writeSidebarCollapsed(true)
    initializeAppearance()
    expect(readTheme()).toBe('light')
    expect(document.documentElement.dataset.theme).toBe('light')
    expect(readSidebarCollapsed()).toBe(true)

    window.localStorage.setItem(THEME_STORAGE_KEY, 'invalid')
    window.localStorage.setItem(SIDEBAR_STORAGE_KEY, 'yes')
    expect(readTheme()).toBe('dark')
    expect(readSidebarCollapsed()).toBe(false)
  })

  it('blocked browser storage still permits changing the document theme', () => {
    vi.spyOn(Storage.prototype, 'getItem').mockImplementation(() => {
      throw new Error('Storage denied')
    })
    vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => {
      throw new Error('Storage denied')
    })
    expect(readTheme()).toBe('dark')
    expect(readSidebarCollapsed()).toBe(false)
    expect(() => writeTheme('light')).not.toThrow()
    expect(() => writeSidebarCollapsed(true)).not.toThrow()
    applyTheme('light')
    expect(document.documentElement.dataset.theme).toBe('light')
  })

  it('theme switching uses a view transition when supported', () => {
    let updated = false
    document.documentElement.dataset.theme = 'dark'
    ;(document as Document & { startViewTransition?: unknown }).startViewTransition = (
      callback: () => void,
    ) => {
      updated = true
      callback()
      return { finished: Promise.resolve() }
    }
    transitionTheme('light')
    expect(updated).toBe(true)
    expect(document.documentElement.dataset.theme).toBe('light')
  })

  it('theme and sidebar transitions explicitly retain motion under reduced-motion preferences', () => {
    const tokens = fs.readFileSync(path.join(FRONTEND_ROOT, 'src/styles/tokens.css'), 'utf8')
    const base = fs.readFileSync(path.join(FRONTEND_ROOT, 'src/styles/base.css'), 'utf8')
    const sidebar = fs.readFileSync(path.join(FRONTEND_ROOT, 'src/components/AppSidebar.vue'), 'utf8')
    expect(tokens).toMatch(/prefers-reduced-motion: reduce[\s\S]*?transition-duration: 0\.01ms/)
    expect(base).toMatch(/prefers-reduced-motion: reduce[\s\S]*?view-transition-group\(root\)[\s\S]*?760ms !important/)
    expect(sidebar).toMatch(/prefers-reduced-motion: reduce[\s\S]*?\.sidebar[\s\S]*?transition-duration: 560ms !important/)
    expect(sidebar).toMatch(/transition: width 560ms cubic-bezier/)
  })

  it('theme and logo collapse controls do not navigate, remove separate collapse button and show project tooltip bubble', async () => {
    routeState.path = '/testcases'
    const wrapper = mount(AppSidebar)
    try {
      const expanded = wrapper.html()
      expect(expanded).toMatch(/aria-label="切换亮色主题"/)
      expect(wrapper.find('.brand-trigger').attributes('aria-expanded')).toBe('true')
      expect(wrapper.find('.brand-tooltip').attributes('role')).toBe('tooltip')
      expect(expanded).toContain('API-Agent · API 工作台')
      expect(wrapper.find('.sidebar-toggle').exists()).toBe(false)
      expect(wrapper.find('.brand-text').exists()).toBe(false)
      expect(wrapper.find('a[href="/testcases"]').attributes('aria-current')).toBe('page')
      expect(wrapper.findAll('[aria-current="page"]')).toHaveLength(1)

      await wrapper.find('.brand-trigger').trigger('click')
      await wrapper.find('button[aria-label="切换亮色主题"]').trigger('click')
      await nextTick()

      const collapsed = wrapper.html()
      expect(routeState.path).toBe('/testcases')
      expect(window.localStorage.getItem(THEME_STORAGE_KEY)).toBe('light')
      expect(window.localStorage.getItem(SIDEBAR_STORAGE_KEY)).toBe('true')
      expect(document.documentElement.dataset.theme).toBe('light')
      expect(wrapper.classes()).toContain('sidebar-collapsed')
      expect(wrapper.find('.brand-trigger').attributes('aria-expanded')).toBe('false')
      expect(collapsed).toMatch(/aria-label="切换暗色主题"/)

      const expandedHrefs = [...expanded.matchAll(/href="([^"]+)"/g)].map(m => m[1])
      const collapsedHrefs = [...collapsed.matchAll(/href="([^"]+)"/g)].map(m => m[1])
      expect(collapsedHrefs).toEqual(expandedHrefs)
      expect(collapsedHrefs).not.toContain('/executions')
      expect(collapsedHrefs).not.toContain('/projects')

      for (const label of ['接口测试', '长连接测试', '智能群测', '大模型测试', '执行结果', '系统设置']) {
        expect(collapsed).toContain(`title="${label}"`)
        expect(collapsed).toContain(`aria-label="${label}"`)
      }
      expect(collapsed).toContain('API 工作台')
      expect(collapsed).toContain('点击展开侧边栏')
      expect(collapsed).toContain('单点测试')

      // External theme change (e.g. ThemePaletteSettings "切换到暗色主题实时查看") syncs sidebar label
      transitionTheme('dark')
      await nextTick()
      await nextTick()
      expect(wrapper.find('button[aria-label="切换亮色主题"]').exists()).toBe(true)
    } finally {
      wrapper.unmount()
    }
  })

  it('project logo uses continuous signal transmission animation and customizable logo/assistant palette defaults', () => {
    const logoSource = fs.readFileSync(path.join(FRONTEND_ROOT, 'src/components/ProjectLogo.vue'), 'utf8')
    expect(logoSource).toMatch(/@keyframes signal-ring-emit/)
    expect(logoSource).toMatch(/@keyframes signal-arc-wave/)
    expect(logoSource).toMatch(/@keyframes signal-core-pulse/)
    expect(logoSource).toMatch(/var\(--logo-color/)

    expect(DEFAULT_PALETTES.dark['assistant-color']).toBe('#3c82f6')
    expect(DEFAULT_PALETTES.light['assistant-color']).toBe('#3c82f6')
    expect(DEFAULT_PALETTES.dark['assistant-eye-color']).toBe('#ffffff')
    expect(DEFAULT_PALETTES.light['assistant-eye-color']).toBe('#ffffff')
    expect(COLOR_LABELS['logo-color']).toBeTruthy()
    expect(COLOR_LABELS['assistant-color']).toBeTruthy()
    expect(COLOR_LABELS['assistant-eye-color']).toBeTruthy()

    document.documentElement.dataset.theme = 'dark'
    savePalette('dark', {
      ...DEFAULT_PALETTES.dark,
      'logo-color': '#FF6600',
      'assistant-color': '#00AABB',
      'assistant-eye-color': '#112233',
    })
    expect(document.documentElement.style.getPropertyValue('--palette-logo-color')).toBe('#FF6600')
    expect(document.documentElement.style.getPropertyValue('--palette-assistant-color')).toBe('#00AABB')
    expect(document.documentElement.style.getPropertyValue('--palette-assistant-eye-color')).toBe('#112233')

    resetPalette('dark')
    expect(document.documentElement.style.getPropertyValue('--palette-logo-color')).toBe(
      DEFAULT_PALETTES.dark['logo-color'],
    )
    expect(document.documentElement.style.getPropertyValue('--palette-assistant-color')).toBe(
      DEFAULT_PALETTES.dark['assistant-color'],
    )
    expect(document.documentElement.style.getPropertyValue('--palette-assistant-eye-color')).toBe(
      DEFAULT_PALETTES.dark['assistant-eye-color'],
    )
  })

  it('early head script restores the same theme default before stylesheet loading', () => {
    const html = fs.readFileSync(path.join(FRONTEND_ROOT, 'index.html'), 'utf8')
    const script = html.match(/<script>([\s\S]*?)<\/script>/)?.[1] ?? ''
    for (const [stored, expected] of [
      [null, 'dark'],
      ['dark', 'dark'],
      ['light', 'light'],
      ['wrong', 'dark'],
    ] as const) {
      const doc = { documentElement: { dataset: {} as Record<string, string> } }
      new Function('localStorage', 'document', script)({ getItem: () => stored }, doc)
      expect(doc.documentElement.dataset.theme).toBe(expected)
    }
  })

  it('both palettes keep primary actions, secondary text and active tabs readable', () => {
    for (const [name, colors] of Object.entries(DEFAULT_PALETTES)) {
      for (const [foreground, background] of [
        ['text-on-accent', 'action-fill'],
        ['text-on-accent', 'action-fill-hover'],
        ['text-tertiary', 'bg-surface'],
        ['text-secondary', 'bg-sidebar'],
        ['accent', 'bg-surface'],
      ]) {
        expect(colors[foreground], `${name}: missing ${foreground}`).toBeTruthy()
        expect(colors[background], `${name}: missing ${background}`).toBeTruthy()
        expect(
          contrastRatio(colors[foreground], colors[background]),
          `${name}: ${foreground} on ${background} contrast`,
        ).toBeGreaterThanOrEqual(4.5)
      }
    }
  })

  it('palette overrides are validated, isolated by theme, applied live and reset independently', () => {
    const customDark = { ...DEFAULT_PALETTES.dark, accent: '#123456' }
    document.documentElement.dataset.theme = 'dark'
    savePalette('dark', customDark)
    expect(document.documentElement.style.getPropertyValue('--palette-accent')).toBe('#123456')

    savePalette('light', { ...DEFAULT_PALETTES.light, accent: 'red' })
    expect(getPalette('light').accent).toBe(DEFAULT_PALETTES.light.accent)
    expect(getPalette('dark').accent).toBe('#123456')

    resetPalette('light')
    expect(getPalette('dark').accent).toBe('#123456')
    resetPalette('dark')
    expect(getPalette('dark').accent).toBe(DEFAULT_PALETTES.dark.accent)
  })
})
