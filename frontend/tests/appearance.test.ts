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
import { COPY } from '@/lib/copy'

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
    expect(readTheme()).toBe('light')
    expect(readSidebarCollapsed()).toBe(false)
    writeTheme('dark')
    writeSidebarCollapsed(true)
    initializeAppearance()
    expect(readTheme()).toBe('dark')
    expect(document.documentElement.dataset.theme).toBe('dark')
    expect(readSidebarCollapsed()).toBe(true)

    window.localStorage.setItem(THEME_STORAGE_KEY, 'invalid')
    window.localStorage.setItem(SIDEBAR_STORAGE_KEY, 'yes')
    expect(readTheme()).toBe('light')
    expect(readSidebarCollapsed()).toBe(false)
  })

  it('blocked browser storage still permits changing the document theme', () => {
    vi.spyOn(Storage.prototype, 'getItem').mockImplementation(() => {
      throw new Error('Storage denied')
    })
    vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => {
      throw new Error('Storage denied')
    })
    expect(readTheme()).toBe('light')
    expect(readSidebarCollapsed()).toBe(false)
    expect(() => writeTheme('dark')).not.toThrow()
    expect(() => writeSidebarCollapsed(true)).not.toThrow()
    applyTheme('dark')
    expect(document.documentElement.dataset.theme).toBe('dark')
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

  it('theme, compact sidebar, and right history rail transitions explicitly retain motion under reduced-motion preferences', () => {
    const tokens = fs.readFileSync(path.join(FRONTEND_ROOT, 'src/styles/tokens.css'), 'utf8')
    const base = fs.readFileSync(path.join(FRONTEND_ROOT, 'src/styles/base.css'), 'utf8')
    const sidebar = fs.readFileSync(path.join(FRONTEND_ROOT, 'src/components/AppSidebar.vue'), 'utf8')
    const workspace = fs.readFileSync(path.join(FRONTEND_ROOT, 'src/components/TestWorkspace.vue'), 'utf8')
    expect(tokens).toMatch(/prefers-reduced-motion: reduce[\s\S]*?transition-duration: 0\.01ms/)
    expect(base).toMatch(/prefers-reduced-motion: reduce[\s\S]*?view-transition-group\(root\)[\s\S]*?760ms !important/)
    expect(sidebar).toMatch(/prefers-reduced-motion: reduce[\s\S]*?\.sidebar[\s\S]*?transition-duration: 560ms !important/)
    expect(workspace).toMatch(/transition: grid-template-columns 560ms cubic-bezier/)
    expect(workspace).toMatch(/prefers-reduced-motion: reduce[\s\S]*?transition-duration: 560ms !important/)
  })

  it('sidebar stays permanently compact without expand state, uses Brand Logo for 首页 instead of a duplicate Home icon, puts theme toggle beside nav buttons, and syncs theme', async () => {
    routeState.path = '/workbench'
    const wrapper = mount(AppSidebar)
    try {
      const initial = wrapper.html()
      expect(wrapper.classes()).toContain('sidebar-compact')
      expect(wrapper.classes()).not.toContain('sidebar-collapsed')
      expect(wrapper.find('.sidebar-label').exists()).toBe(false)
      expect(wrapper.find('.sidebar-foot').exists()).toBe(false)
      expect(wrapper.find('nav .sidebar-control').exists()).toBe(true)
      expect(initial).toMatch(/aria-label="切换暗色主题"/)
      expect(wrapper.find('.brand-tooltip').attributes('role')).toBe('tooltip')
      expect(initial).toContain('API-Agent · API 工作台')
      expect(wrapper.find('.sidebar-toggle').exists()).toBe(false)
      expect(wrapper.find('a[href="/workbench"]').attributes('aria-current')).toBe('page')
      expect(wrapper.findAll('[aria-current="page"]')).toHaveLength(1)

      // /projects/:projectId highlights 工作台 rather than Brand Logo homepage
      routeState.path = '/projects/proj-1'
      await nextTick()
      expect(wrapper.find('a[href="/workbench"]').attributes('aria-current')).toBe('page')
      expect(wrapper.find('a.brand-trigger').attributes('aria-current')).toBeUndefined()

      routeState.path = '/workbench'
      await nextTick()
      await wrapper.find('button[aria-label="切换暗色主题"]').trigger('click')
      await nextTick()

      const afterToggle = wrapper.html()
      expect(routeState.path).toBe('/workbench')
      expect(window.localStorage.getItem(THEME_STORAGE_KEY)).toBe('dark')
      expect(document.documentElement.dataset.theme).toBe('dark')
      expect(afterToggle).toMatch(/aria-label="切换亮色主题"/)

      // Brand logo links directly to /projects homepage, marks active on /projects, scrolls .showcase-home to top, and separates icon categories
      const brandLink = wrapper.find('a.brand-trigger')
      expect(brandLink.exists()).toBe(true)
      expect(brandLink.attributes('href')).toBe('/projects')
      const groups = wrapper.findAll('nav .nav-group').map(g => g.attributes('data-nav-group'))
      expect(groups).toEqual(['project', 'single-tests', 'model-testing', 'records', 'settings', 'appearance'])
      expect(wrapper.findAll('nav .nav-divider')).toHaveLength(5)

      const mainEl = document.createElement('main')
      mainEl.className = 'content'
      const showcaseEl = document.createElement('div')
      showcaseEl.className = 'showcase-home'
      const scrollSpy = vi.fn()
      showcaseEl.scrollTo = scrollSpy
      mainEl.appendChild(showcaseEl)
      document.body.appendChild(mainEl)
      try {
        routeState.path = '/projects'
        await nextTick()
        expect(brandLink.attributes('aria-current')).toBe('page')
        expect(brandLink.classes()).toContain('brand-trigger-active')
        await brandLink.trigger('click')
        expect(scrollSpy).toHaveBeenCalledWith({ top: 0, behavior: 'smooth' })
      } finally {
        mainEl.remove()
        routeState.path = '/workbench'
        await nextTick()
      }

      const navHrefs = wrapper.findAll('nav a').map(el => el.attributes('href'))
      expect(navHrefs).not.toContain('/projects')
      expect(navHrefs).not.toContain('/executions')
      expect(navHrefs).not.toContain('/testcases')
      expect(navHrefs[0]).toBe('/workbench')
      expect(navHrefs).toContain('/long-connection')

      for (const label of ['工作台', '接口测试', '实时测试', '大模型测试', '执行结果', '系统设置']) {
        expect(afterToggle).toContain(`aria-label="${label}"`)
        expect(afterToggle).not.toContain(`title="${label}"`)
      }
      expect(afterToggle).not.toContain('aria-label="首页展示"')
      expect(afterToggle).toContain('API 工作台')
      expect(afterToggle).toContain(COPY.sidebarTooltips.brand)
      expect(afterToggle).toContain('点击返回首页展示')

      // External theme change (e.g. ThemePaletteSettings "切换到亮色主题实时查看") syncs sidebar label
      transitionTheme('light')
      await nextTick()
      await nextTick()
      expect(wrapper.find('button[aria-label="切换暗色主题"]').exists()).toBe(true)
    } finally {
      wrapper.unmount()
    }
  })

  it('sidebar hover and focus bubbles show concrete feature descriptions (including 实时测试 and theme button) and clamp near bottom', async () => {
    vi.useFakeTimers()
    routeState.path = '/request'
    const wrapper = mount(AppSidebar)
    try {
      const tooltip = wrapper.find('.sidebar-tooltip')
      expect(tooltip.attributes('role')).toBe('tooltip')
      expect(tooltip.classes()).not.toContain('is-visible')

      // Mouse hover over nav item shows feature description after brief debounce
      const requestLink = wrapper.find('nav a[href="/request"]')
      await requestLink.trigger('mouseenter')
      expect(tooltip.classes()).not.toContain('is-visible')
      vi.advanceTimersByTime(190)
      await nextTick()
      await nextTick()

      expect(tooltip.classes()).toContain('is-visible')
      expect(tooltip.text()).toContain('接口测试')
      expect(tooltip.text()).toContain(COPY.sidebarTooltips.request)
      expect(requestLink.attributes('aria-describedby')).toBe('sidebar-nav-tooltip')

      // Switching directly to other nav items updates immediately without flickering closed
      const navChecks: Array<[string, string, string]> = [
        ['/workbench', '工作台', COPY.sidebarTooltips.workbench],
        ['/long-connection', '实时测试', COPY.sidebarTooltips.websocket],
        ['/model-testing', '大模型测试', COPY.sidebarTooltips.modelTesting],
        ['/history', '执行结果', COPY.sidebarTooltips.executionResults],
        ['/settings', '系统设置', COPY.sidebarTooltips.systemSettings],
      ]
      for (const [href, label, description] of navChecks) {
        const link = wrapper.find(`nav a[href="${href}"]`)
        await link.trigger('mouseenter')
        await nextTick()
        await nextTick()
        expect(tooltip.classes()).toContain('is-visible')
        expect(tooltip.text()).toContain(label)
        expect(tooltip.text()).toContain(description)
        expect(link.attributes('aria-describedby')).toBe('sidebar-nav-tooltip')
      }

      // Theme control near bottom clamps tooltip inside sidebar height and updates reactively on theme switch
      const sidebarEl = wrapper.element as HTMLElement
      const themeBtn = wrapper.find('.sidebar-control')
      const tipEl = tooltip.element as HTMLElement
      vi.spyOn(sidebarEl, 'getBoundingClientRect').mockReturnValue({
        top: 0, bottom: 800, left: 0, right: 206, width: 206, height: 800, x: 0, y: 0, toJSON: () => ({}),
      })
      vi.spyOn(themeBtn.element, 'getBoundingClientRect').mockReturnValue({
        top: 755, bottom: 788, left: 9, right: 197, width: 188, height: 33, x: 9, y: 755, toJSON: () => ({}),
      })
      Object.defineProperty(tipEl, 'offsetHeight', { configurable: true, value: 84 })

      await themeBtn.trigger('mouseenter')
      await nextTick()
      await nextTick()
      expect(tooltip.text()).toContain('切换暗色主题')
      expect(tooltip.text()).toContain(COPY.sidebarTooltips.themeToDark)
      expect(Number.parseFloat(tipEl.style.top)).toBeLessThanOrEqual(800 - 84 - 10)
      expect(Number.parseFloat(tipEl.style.getPropertyValue('--tooltip-arrow-top'))).toBeGreaterThanOrEqual(14)

      // Escape dismisses visible tooltip; focus alone MUST NOT reopen tooltip (hover-only prevents window-return popup)
      window.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' }))
      await nextTick()
      expect(tooltip.classes()).not.toContain('is-visible')

      await themeBtn.trigger('focus')
      await nextTick()
      await nextTick()
      expect(tooltip.classes()).not.toContain('is-visible')

      // Hovering again shows tooltip, and moving to brand logo clears nav tooltip immediately
      await themeBtn.trigger('mouseenter')
      vi.advanceTimersByTime(200)
      await nextTick()
      await nextTick()
      expect(tooltip.classes()).toContain('is-visible')

      await wrapper.find('.brand-trigger').trigger('mouseenter')
      await nextTick()
      expect(tooltip.classes()).not.toContain('is-visible')
    } finally {
      wrapper.unmount()
      vi.useRealTimers()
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
      [null, 'light'],
      ['dark', 'dark'],
      ['light', 'light'],
      ['wrong', 'light'],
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
