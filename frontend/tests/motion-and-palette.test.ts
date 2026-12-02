/** 主题预设对比度、ThemePaletteSettings 交互、自定义阻尼光标与磁力/柔光指令回归测试。 */
import { defineComponent, h, nextTick } from 'vue'
import { mount } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import BounceText from '@/components/BounceText.vue'
import ThemePaletteSettings from '@/components/ThemePaletteSettings.vue'
import { useCursor } from '@/composables/useCursor'
import { vMagnetic, vSpotlight } from '@/directives/pointerEffects'
import {
  DEFAULT_MOTION_SETTINGS,
  MOTION_STORAGE_KEY,
  initializeMotionSettings,
  resetMotionSettings,
  updateMotionSettings,
} from '@/lib/motionSettings'
import {
  DEFAULT_PALETTES,
  getPalette,
  type PaletteTheme,
} from '@/lib/palette'
import {
  COLOR_GROUPS,
  COLOR_LABELS,
  PALETTE_PRESETS,
  matchPalettePreset,
} from '@/lib/palettePresets'
import { resetWorkbench } from '@/lib/workbenchReset'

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

function mockMatchMedia(options: { finePointer?: boolean; reducedMotion?: boolean } = {}) {
  const { finePointer = true, reducedMotion = false } = options
  const listeners = new Map<string, Set<() => void>>()
  const stub = vi.fn((query: string) => {
    const isFineQuery = query.includes('any-pointer: fine') || query.includes('pointer: fine')
    const isReduceQuery = query.includes('prefers-reduced-motion: reduce')
    const matches = isFineQuery ? finePointer : isReduceQuery ? reducedMotion : false
    return {
      matches,
      media: query,
      onchange: null,
      addListener: vi.fn(),
      removeListener: vi.fn(),
      addEventListener: vi.fn((_: string, cb: () => void) => {
        if (!listeners.has(query)) listeners.set(query, new Set())
        listeners.get(query)!.add(cb)
      }),
      removeEventListener: vi.fn((_: string, cb: () => void) => {
        listeners.get(query)?.delete(cb)
      }),
      dispatchEvent: vi.fn(),
    }
  })
  Object.defineProperty(window, 'matchMedia', { writable: true, configurable: true, value: stub })
  return stub
}

function createPointerEvent(
  type: string,
  init: {
    pointerType?: string
    clientX?: number
    clientY?: number
    button?: number
    buttons?: number
  } = {},
): PointerEvent {
  const event = new Event(type, { bubbles: true, cancelable: true }) as PointerEvent
  Object.defineProperties(event, {
    pointerType: { value: init.pointerType ?? 'mouse' },
    clientX: { value: init.clientX ?? 0 },
    clientY: { value: init.clientY ?? 0 },
    button: { value: init.button ?? 0 },
    buttons: { value: init.buttons ?? 0 },
  })
  return event
}

describe('curated theme presets, motion settings, cursor physics, and pointer directives', () => {
  beforeEach(() => {
    mockMatchMedia({ finePointer: true, reducedMotion: false })
    initializeMotionSettings()
    document.documentElement.dataset.theme = 'dark'
  })

  afterEach(() => {
    resetMotionSettings()
    document.body.classList.remove('has-cursor', 'split-dragging', 'split-dragging-vertical')
  })

  it('every curated preset has complete token coverage, valid hex values, and WCAG AA >= 4.5 contrast', () => {
    const groupedTokens = new Set<string>(COLOR_GROUPS.flatMap(group => [...group.tokens]))

    for (const theme of ['dark', 'light'] as const satisfies readonly PaletteTheme[]) {
      const canonicalKeys = Object.keys(DEFAULT_PALETTES[theme]).sort()
      expect(groupedTokens.size).toBe(canonicalKeys.length)
      for (const token of canonicalKeys) {
        expect(groupedTokens.has(token), `${theme}: token ${token} missing from COLOR_GROUPS`).toBe(true)
        expect(COLOR_LABELS[token], `${theme}: token ${token} missing from COLOR_LABELS`).toBeTruthy()
      }

      expect(PALETTE_PRESETS[theme].length).toBeGreaterThanOrEqual(4)
      for (const preset of PALETTE_PRESETS[theme]) {
        expect(Object.keys(preset.colors).sort()).toEqual(canonicalKeys)
        for (const [token, hex] of Object.entries(preset.colors)) {
          expect(hex, `${theme}/${preset.id}: invalid hex for ${token}`).toMatch(/^#[\da-f]{6}$/i)
        }
        expect(matchPalettePreset(theme, preset.colors)).toBe(preset.id)
        expect(matchPalettePreset(theme, { ...preset.colors, accent: '#010203' })).toBeNull()

        for (const [fg, bg] of [
          ['text-on-accent', 'action-fill'],
          ['text-on-accent', 'action-fill-hover'],
          ['text-tertiary', 'bg-surface'],
          ['text-secondary', 'bg-sidebar'],
          ['accent', 'bg-surface'],
        ]) {
          expect(
            contrastRatio(preset.colors[fg], preset.colors[bg]),
            `${theme}/${preset.id}: ${fg} on ${bg} contrast`,
          ).toBeGreaterThanOrEqual(4.5)
        }
      }
    }
  })

  it('motion settings persist, survive malformed storage, sync dataset, and clear via resetWorkbench', async () => {
    expect(initializeMotionSettings()).toEqual(DEFAULT_MOTION_SETTINGS)
    expect(document.documentElement.dataset.customCursor).toBe('on')
    expect(document.documentElement.dataset.pointerEffects).toBe('on')

    updateMotionSettings({ customCursor: false, clickRipple: false })
    expect(document.documentElement.dataset.customCursor).toBe('off')
    expect(document.documentElement.dataset.clickRipple).toBe('off')
    expect(JSON.parse(window.localStorage.getItem(MOTION_STORAGE_KEY) ?? '{}')).toEqual({
      customCursor: false,
      pointerEffects: true,
      clickRipple: false,
    })

    window.localStorage.setItem(MOTION_STORAGE_KEY, '{broken json')
    expect(initializeMotionSettings()).toEqual(DEFAULT_MOTION_SETTINGS)

    updateMotionSettings({ pointerEffects: false })
    await resetWorkbench(window.localStorage)
    expect(window.localStorage.getItem(MOTION_STORAGE_KEY)).toBeNull()
  })

  it('ThemePaletteSettings switches themes, applies presets, edits cursor colors, and toggles motion settings', async () => {
    const wrapper = mount(ThemePaletteSettings)
    try {
      const presetCards = wrapper.findAll('.preset-card')
      expect(presetCards).toHaveLength(PALETTE_PRESETS.dark.length)

      // Apply second dark preset ("极光青岚")
      await presetCards[1].trigger('click')
      await nextTick()
      const aurora = PALETTE_PRESETS.dark[1]
      expect(getPalette('dark').accent).toBe(aurora.colors.accent)
      expect(document.documentElement.style.getPropertyValue('--palette-accent')).toBe(aurora.colors.accent)
      expect(wrapper.text()).toContain('已保存')

      // Switch editing tab to light theme without mutating active dark document theme yet
      const lightTab = wrapper.findAll('[role="tab"]').find(btn => btn.text().includes('亮色主题'))
      expect(lightTab).toBeTruthy()
      await lightTab!.trigger('click')
      await nextTick()
      expect(wrapper.find('.apply-theme-btn').exists()).toBe(true)

      // Apply light preset ("晴空薄荷") and confirm dark overrides remain isolated
      const lightPresets = wrapper.findAll('.preset-card')
      await lightPresets[1].trigger('click')
      await nextTick()
      expect(getPalette('light').accent).toBe(PALETTE_PRESETS.light[1].colors.accent)
      expect(getPalette('dark').accent).toBe(aurora.colors.accent)

      // Edit custom cursor ring token directly via color input
      const cursorInput = wrapper.find('input[aria-label="亮色主题光标追赶外圈颜色"]')
      expect(cursorInput.exists()).toBe(true)
      await cursorInput.setValue('#2288ff')
      await cursorInput.trigger('change')
      expect(getPalette('light')['cursor-ring']).toBe('#2288FF')

      // Toggle custom cursor switch off
      const cursorSwitch = wrapper.find('input[aria-label="启用阻尼追赶光标"]')
      await cursorSwitch.setValue(false)
      expect(document.documentElement.dataset.customCursor).toBe('off')

      // Reset current editing theme restores canonical light default
      const resetBtn = wrapper.findAll('button').find(btn => btn.text().includes('重置亮色主题'))
      await resetBtn!.trigger('click')
      expect(getPalette('light').accent).toBe(DEFAULT_PALETTES.light.accent)
    } finally {
      wrapper.unmount()
    }
  })

  it('useCursor keeps uniform ring size across interactive/split-handle hover and yields only on split-dragging, touch, toggle-off, or unmount', async () => {
    const CursorHarness = defineComponent({
      setup() {
        const { dot, ring, ripple } = useCursor()
        return () =>
          h('div', [
            h('button', { class: 'target-btn', type: 'button' }, 'Click'),
            h('input', { class: 'target-input', type: 'text' }),
            h('select', { class: 'target-select' }),
            h('button', { class: 'split-handle', type: 'button' }),
            h('div', { ref: dot, class: 'cursor-dot' }),
            h('div', { ref: ring, class: 'cursor-ring' }),
            h('div', { ref: ripple, class: 'cursor-ripple' }),
          ])
      },
    })

    const wrapper = mount(CursorHarness, { attachTo: document.body })
    try {
      const dot = wrapper.find('.cursor-dot').element as HTMLElement
      const ring = wrapper.find('.cursor-ring').element as HTMLElement
      const ripple = wrapper.find('.cursor-ripple').element as HTMLElement
      const btn = wrapper.find('.target-btn').element
      const input = wrapper.find('.target-input').element
      const select = wrapper.find('.target-select').element
      const splitHandle = wrapper.find('.split-handle').element

      // Hover interactive button -> stays uniform scale(1), never adds is-hover
      btn.dispatchEvent(createPointerEvent('pointermove', { clientX: 120, clientY: 80 }))
      expect(dot.classList.contains('is-visible')).toBe(true)
      expect(ring.classList.contains('is-visible')).toBe(true)
      expect(ring.classList.contains('is-hover')).toBe(false)
      expect(ring.style.transform).toContain('scale(1)')
      expect(document.body.classList.contains('has-cursor')).toBe(true)

      // Left press -> pressed state + click ripple burst
      btn.dispatchEvent(createPointerEvent('pointerdown', { clientX: 120, clientY: 80, button: 0, buttons: 1 }))
      expect(ring.classList.contains('is-down')).toBe(true)
      expect(ripple.classList.contains('is-burst')).toBe(true)

      // Moving over input, select, or split handle without dragging keeps unified custom cursor (no abrupt arrow flash)
      for (const el of [input, select, splitHandle]) {
        el.dispatchEvent(createPointerEvent('pointermove', { clientX: 200, clientY: 90, buttons: 0 }))
        expect(dot.classList.contains('is-visible')).toBe(true)
        expect(dot.classList.contains('is-text')).toBe(false)
        expect(ring.classList.contains('is-hover')).toBe(false)
        expect(document.body.classList.contains('has-cursor')).toBe(true)
      }

      // Entering actual split drag (body.split-dragging) yields native resize cursor cleanly
      // without re-mutating body.classList (which causes an infinite MutationObserver microtask loop in Chromium)
      const removeClassSpy = vi.spyOn(document.body.classList, 'remove')
      document.body.classList.add('split-dragging')
      await nextTick()
      await Promise.resolve()
      expect(dot.classList.contains('is-visible')).toBe(false)
      expect(document.body.classList.contains('has-cursor')).toBe(false)
      expect(removeClassSpy).toHaveBeenCalledTimes(1)

      // Adding split-dragging-vertical and moving pointer during drag must never call classList.remove again
      document.body.classList.add('split-dragging-vertical')
      await nextTick()
      await Promise.resolve()
      splitHandle.dispatchEvent(createPointerEvent('pointermove', { clientX: 240, clientY: 120, buttons: 1 }))
      splitHandle.dispatchEvent(createPointerEvent('pointermove', { clientX: 280, clientY: 140, buttons: 1 }))
      await nextTick()
      expect(removeClassSpy).toHaveBeenCalledTimes(1)
      removeClassSpy.mockRestore()
      document.body.classList.remove('split-dragging', 'split-dragging-vertical')

      // Touch input hides custom cursor cleanly
      btn.dispatchEvent(createPointerEvent('pointermove', { clientX: 120, clientY: 80 }))
      expect(document.body.classList.contains('has-cursor')).toBe(true)
      btn.dispatchEvent(createPointerEvent('pointermove', { pointerType: 'touch', clientX: 120, clientY: 80 }))
      expect(document.body.classList.contains('has-cursor')).toBe(false)

      // Turning off customCursor setting hides immediately
      btn.dispatchEvent(createPointerEvent('pointermove', { clientX: 120, clientY: 80 }))
      expect(document.body.classList.contains('has-cursor')).toBe(true)
      updateMotionSettings({ customCursor: false })
      await nextTick()
      expect(document.body.classList.contains('has-cursor')).toBe(false)
    } finally {
      wrapper.unmount()
      expect(document.body.classList.contains('has-cursor')).toBe(false)
    }
  })

  it('vMagnetic and vSpotlight apply clamped motion/glow and respect toggle and unmount cleanup', () => {
    vi.useFakeTimers()
    const DirectiveHarness = defineComponent({
      directives: { magnetic: vMagnetic, spotlight: vSpotlight },
      template: `
        <div v-spotlight class="spot-card">
          <button v-magnetic="{ strength: 0.25, maxOffset: 5 }" type="button" class="mag-btn">Action</button>
        </div>
      `,
    })

    const wrapper = mount(DirectiveHarness, { attachTo: document.body })
    try {
      const card = wrapper.find('.spot-card').element as HTMLElement
      const btn = wrapper.find('.mag-btn').element as HTMLElement

      vi.spyOn(card, 'getBoundingClientRect').mockReturnValue({
        left: 10,
        top: 20,
        width: 200,
        height: 100,
        right: 210,
        bottom: 120,
        x: 10,
        y: 20,
        toJSON: () => ({}),
      })
      vi.spyOn(btn, 'getBoundingClientRect').mockReturnValue({
        left: 100,
        top: 100,
        width: 100,
        height: 40,
        right: 200,
        bottom: 140,
        x: 100,
        y: 100,
        toJSON: () => ({}),
      })

      // Magnetic pulls clamped within maxOffset (5px) via rAF and springs back on leave
      btn.dispatchEvent(createPointerEvent('pointermove', { clientX: 200, clientY: 140 }))
      vi.advanceTimersByTime(20)
      expect(btn.style.transform).toBe('translate3d(5.00px, 5.00px, 0)')

      btn.dispatchEvent(createPointerEvent('pointerleave'))
      expect(btn.style.transform).toBe('')
      expect(btn.style.transition).toContain('transform')
      vi.advanceTimersByTime(450)
      expect(btn.style.transition).toBe('')

      // Spotlight sets --spot-x / --spot-y via rAF and clears active state on leave
      expect(card.classList.contains('fx-spotlight')).toBe(true)
      card.dispatchEvent(createPointerEvent('pointermove', { clientX: 60, clientY: 70 }))
      vi.advanceTimersByTime(20)
      expect(card.classList.contains('is-spot-active')).toBe(true)
      expect(card.style.getPropertyValue('--spot-x')).toBe('50.0px')
      expect(card.style.getPropertyValue('--spot-y')).toBe('50.0px')

      card.dispatchEvent(createPointerEvent('pointerleave'))
      expect(card.classList.contains('is-spot-active')).toBe(false)

      // Disabled pointerEffects prevents magnetic movement
      updateMotionSettings({ pointerEffects: false })
      btn.dispatchEvent(createPointerEvent('pointermove', { clientX: 190, clientY: 130 }))
      expect(btn.style.transform).toBe('')
    } finally {
      wrapper.unmount()
    }
  })

  it('BounceText renders staggered jumping glyphs, preserves exact ASCII spaces, and replays on playKey change', async () => {
    const wrapper = mount(BounceText, {
      props: { text: '本地原生引擎 v1.1.0', playKey: '/request', baseDelay: 40, stepMs: 25 },
    })
    try {
      expect(wrapper.text()).toBe('本地原生引擎 v1.1.0')
      expect(wrapper.find('.bounce-text').attributes('aria-label')).toBe('本地原生引擎 v1.1.0')
      const glyphs = wrapper.findAll('.bounce-glyph')
      expect(glyphs).toHaveLength(Array.from('本地原生引擎 v1.1.0').length)
      expect(glyphs[0].attributes('style')).toContain('--glyph-index: 0')
      expect(glyphs[0].attributes('style')).toContain('--glyph-base-delay: 40ms')
      expect(glyphs[6].classes()).toContain('is-space')

      const initialNode = wrapper.find('.bounce-text').element
      await wrapper.setProps({ playKey: '/settings' })
      await nextTick()
      expect(wrapper.find('.bounce-text').element).not.toBe(initialNode)
    } finally {
      wrapper.unmount()
    }
  })
})
