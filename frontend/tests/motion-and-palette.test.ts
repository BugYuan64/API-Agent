/** 主题预设对比度、ThemePaletteSettings 交互、自定义阻尼光标与磁力/柔光指令回归测试。 */
import fs from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import { defineComponent, h, nextTick } from 'vue'
import { mount } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

const __dirname = path.dirname(fileURLToPath(import.meta.url))
import BounceText from '@/components/BounceText.vue'
import ThemePaletteSettings from '@/components/ThemePaletteSettings.vue'
import { useCursor } from '@/composables/useCursor'
import { vMagnetic, vSpotlight } from '@/directives/pointerEffects'
import {
  GREEN_TEXT_HIGHLIGHT_NAME,
  computeGreenTextRanges,
} from '@/lib/greenTextHighlight'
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
    expect(document.documentElement.dataset.greenTextLens).toBe('on')
    expect(document.documentElement.style.getPropertyValue('--cursor-text-lens-radius')).toBe('56px')

    updateMotionSettings({ customCursor: false, clickRipple: false, greenTextLens: false, greenTextRadius: 84 })
    expect(document.documentElement.dataset.customCursor).toBe('off')
    expect(document.documentElement.dataset.clickRipple).toBe('off')
    expect(document.documentElement.dataset.greenTextLens).toBe('off')
    expect(document.documentElement.style.getPropertyValue('--cursor-text-lens-radius')).toBe('84px')
    expect(JSON.parse(window.localStorage.getItem(MOTION_STORAGE_KEY) ?? '{}')).toEqual({
      customCursor: false,
      pointerEffects: true,
      clickRipple: false,
      greenTextLens: false,
      greenTextRadius: 84,
    })

    // 半径越界自动夹紧在 24..120px 范围内
    updateMotionSettings({ greenTextRadius: 999 })
    expect(document.documentElement.style.getPropertyValue('--cursor-text-lens-radius')).toBe('120px')
    updateMotionSettings({ greenTextRadius: 5 })
    expect(document.documentElement.style.getPropertyValue('--cursor-text-lens-radius')).toBe('24px')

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

      // Toggle custom cursor switch off and adjust green text lens switch + radius
      const cursorSwitch = wrapper.find('input[aria-label="启用阻尼追赶光标"]')
      await cursorSwitch.setValue(false)
      expect(document.documentElement.dataset.customCursor).toBe('off')

      const lensSwitch = wrapper.find('input[aria-label="启用指针范围文字变绿"]')
      expect(lensSwitch.exists()).toBe(true)
      await lensSwitch.setValue(false)
      expect(document.documentElement.dataset.greenTextLens).toBe('off')
      await lensSwitch.setValue(true)
      expect(document.documentElement.dataset.greenTextLens).toBe('on')

      const radiusSlider = wrapper.find('input[aria-label="指针文字变绿半径"]')
      expect(radiusSlider.exists()).toBe(true)
      await radiusSlider.setValue('78')
      await radiusSlider.trigger('input')
      expect(document.documentElement.style.getPropertyValue('--cursor-text-lens-radius')).toBe('78px')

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

      // Hovering or clicking a native scrollbar yields to the OS cursor (avoiding Chromium scrollbar-drag freeze)
      const scroller = document.createElement('div')
      Object.defineProperties(scroller, {
        offsetWidth: { value: 1000, configurable: true },
        clientWidth: { value: 991, configurable: true },
        clientLeft: { value: 0, configurable: true },
        offsetHeight: { value: 600, configurable: true },
        clientHeight: { value: 600, configurable: true },
        clientTop: { value: 0, configurable: true },
        scrollHeight: { value: 1800, configurable: true },
        scrollWidth: { value: 991, configurable: true },
      })
      vi.spyOn(scroller, 'getBoundingClientRect').mockReturnValue({
        left: 200,
        right: 1200,
        top: 0,
        bottom: 600,
        width: 1000,
        height: 600,
        x: 200,
        y: 0,
        toJSON: () => ({}),
      })
      document.body.appendChild(scroller)
      try {
        // Inside scrollable content (x=1180 < 200+991=1191): custom cursor stays active
        scroller.dispatchEvent(createPointerEvent('pointermove', { clientX: 1180, clientY: 200 }))
        expect(dot.classList.contains('is-visible')).toBe(true)
        expect(document.body.classList.contains('has-cursor')).toBe(true)

        // Entering the 9px vertical scrollbar strip (x=1195 >= 1191): yields cleanly to OS cursor
        scroller.dispatchEvent(createPointerEvent('pointermove', { clientX: 1195, clientY: 200 }))
        expect(dot.classList.contains('is-visible')).toBe(false)
        expect(document.body.classList.contains('has-cursor')).toBe(false)

        // Direct mousedown on scrollbar also hides immediately
        scroller.dispatchEvent(createPointerEvent('pointermove', { clientX: 900, clientY: 200 }))
        expect(document.body.classList.contains('has-cursor')).toBe(true)
        const md = new MouseEvent('mousedown', { bubbles: true, clientX: 1196, clientY: 220, button: 0 })
        scroller.dispatchEvent(md)
        expect(dot.classList.contains('is-visible')).toBe(false)
        expect(document.body.classList.contains('has-cursor')).toBe(false)

        // Moving pointer back to content restores custom cursor cleanly at the new coordinates
        scroller.dispatchEvent(createPointerEvent('pointermove', { clientX: 860, clientY: 340 }))
        expect(dot.classList.contains('is-visible')).toBe(true)
        expect(document.body.classList.contains('has-cursor')).toBe(true)

        // pointercancel (e.g. browser native widget taking capture) hides custom cursor cleanly
        window.dispatchEvent(createPointerEvent('pointercancel'))
        expect(dot.classList.contains('is-visible')).toBe(false)
        expect(document.body.classList.contains('has-cursor')).toBe(false)
      } finally {
        scroller.remove()
      }

      // Turning off customCursor hides dot/ring immediately
      btn.dispatchEvent(createPointerEvent('pointermove', { clientX: 120, clientY: 80 }))
      expect(document.body.classList.contains('has-cursor')).toBe(true)
      updateMotionSettings({ customCursor: false })
      await nextTick()
      expect(document.body.classList.contains('has-cursor')).toBe(false)
      expect(dot.classList.contains('is-visible')).toBe(false)
    } finally {
      wrapper.unmount()
      expect(document.body.classList.contains('has-cursor')).toBe(false)
    }
  })

  it('greenTextHighlight selects only characters within mouse radius via CSS.highlights without splitting DOM text nodes', async () => {
    vi.useFakeTimers()
    const highlights = new Map<string, unknown>()
    class FakeHighlight extends Set<unknown> {
      constructor(...items: unknown[]) {
        super(items)
      }
    }
    class FakeStaticRange {
      startContainer: Node
      startOffset: number
      endContainer: Node
      endOffset: number
      constructor(init: StaticRangeInit) {
        this.startContainer = init.startContainer
        this.startOffset = init.startOffset
        this.endContainer = init.endContainer
        this.endOffset = init.endOffset
      }
    }

    const originalCSS = (globalThis as Record<string, unknown>).CSS
    const originalHighlight = (globalThis as Record<string, unknown>).Highlight
    const originalStaticRange = (globalThis as Record<string, unknown>).StaticRange
    const originalElementsFromPoint = document.elementsFromPoint
    const originalCreateRange = document.createRange

    const para = document.createElement('p')
    para.textContent = 'ABCDEF'
    document.body.appendChild(para)
    const textNode = para.firstChild as Text

    try {
      Object.defineProperty(globalThis, 'CSS', {
        configurable: true,
        value: { highlights },
      })
      Object.defineProperty(globalThis, 'Highlight', {
        configurable: true,
        value: FakeHighlight,
      })
      Object.defineProperty(globalThis, 'StaticRange', {
        configurable: true,
        value: FakeStaticRange,
      })
      Object.defineProperty(document, 'elementsFromPoint', {
        configurable: true,
        value: vi.fn(() => [para]),
      })
      Object.defineProperty(document, 'createRange', {
        configurable: true,
        value: () => {
          let start = 0
          let end = 0
          return {
            setStart(_node: Node, offset: number) {
              start = offset
            },
            setEnd(_node: Node, offset: number) {
              end = offset
            },
            getBoundingClientRect(): DOMRect {
              // Each character is 20px wide starting at x=100 (A=100..120, B=120..140, C=140..160, D=160..180, E=180..200, F=200..220)
              const left = 100 + start * 20
              const right = 100 + end * 20
              return {
                left,
                right,
                top: 90,
                bottom: 110,
                width: right - left,
                height: 20,
                x: left,
                y: 90,
                toJSON: () => ({}),
              }
            },
            detach() {},
          }
        },
      })

      // Mouse centered at x=150, y=100 with radius=35 -> hits B(center 130, d=20), C(150, d=0), D(170, d=20) => merged [1, 4)
      const ranges = computeGreenTextRanges(150, 100, 35)
      expect(ranges).toHaveLength(1)
      expect(ranges[0].startContainer).toBe(textNode)
      expect(ranges[0].startOffset).toBe(1)
      expect(ranges[0].endOffset).toBe(4)
      // DOM text node untouched (never split)
      expect(para.childNodes).toHaveLength(1)

      // Drive via useCursor with customCursor=false -> highlight still registers & clears on toggle off
      updateMotionSettings({ customCursor: false, greenTextLens: true, greenTextRadius: 35 })
      const Harness = defineComponent({
        setup() {
          const { dot, ring, ripple } = useCursor()
          return () =>
            h('div', [
              h('div', { ref: dot, class: 'cursor-dot' }),
              h('div', { ref: ring, class: 'cursor-ring' }),
              h('div', { ref: ripple, class: 'cursor-ripple' }),
            ])
        },
      })
      const wrapper = mount(Harness, { attachTo: document.body })
      try {
        para.dispatchEvent(createPointerEvent('pointermove', { clientX: 150, clientY: 100 }))
        vi.advanceTimersByTime(20)
        expect(highlights.has(GREEN_TEXT_HIGHLIGHT_NAME)).toBe(true)

        updateMotionSettings({ greenTextLens: false })
        await nextTick()
        expect(highlights.has(GREEN_TEXT_HIGHLIGHT_NAME)).toBe(false)
      } finally {
        wrapper.unmount()
      }
    } finally {
      para.remove()
      vi.useRealTimers()
      Object.defineProperty(globalThis, 'CSS', { configurable: true, value: originalCSS })
      Object.defineProperty(globalThis, 'Highlight', { configurable: true, value: originalHighlight })
      Object.defineProperty(globalThis, 'StaticRange', { configurable: true, value: originalStaticRange })
      Object.defineProperty(document, 'elementsFromPoint', {
        configurable: true,
        value: originalElementsFromPoint,
      })
      Object.defineProperty(document, 'createRange', {
        configurable: true,
        value: originalCreateRange,
      })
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

  it('BounceText wrap mode groups ASCII words and scrollTrigger reveals via IntersectionObserver', async () => {
    const callbacks: IntersectionObserverCallback[] = []
    class FakeIO {
      callback: IntersectionObserverCallback
      constructor(cb: IntersectionObserverCallback) {
        this.callback = cb
        callbacks.push(cb)
      }
      observe() {}
      disconnect() {}
    }
    vi.stubGlobal('IntersectionObserver', FakeIO as unknown as typeof IntersectionObserver)
    const wrapper = mount(BounceText, {
      props: { text: '让每个项目的 API，一笔画清', wrap: true, scrollTrigger: true, baseDelay: 50, stepMs: 20 },
    })
    try {
      expect(wrapper.text()).toBe('让每个项目的 API，一笔画清')
      expect(wrapper.find('.bounce-text').classes()).toContain('is-wrap')
      expect(wrapper.find('.bounce-text').classes()).toContain('is-waiting')
      expect(wrapper.find('.bounce-word').text()).toBe('API')
      expect(callbacks).toHaveLength(1)

      callbacks[0](
        [{ isIntersecting: true, intersectionRatio: 0.5 } as IntersectionObserverEntry],
        {} as IntersectionObserver,
      )
      await nextTick()
      expect(wrapper.find('.bounce-text').classes()).not.toContain('is-waiting')
    } finally {
      wrapper.unmount()
      vi.unstubAllGlobals()
    }
  })

  it('TaskChat renders Agent identity and keeps composer docked to bottom even when empty', () => {
    const taskChatSource = fs.readFileSync(
      path.resolve(__dirname, '../src/components/TaskChat.vue'),
      'utf8',
    )
    const copySource = fs.readFileSync(
      path.resolve(__dirname, '../src/lib/copy.ts'),
      'utf8',
    )
    expect(copySource).toContain("heading: 'Agent'")
    expect(copySource).toContain("inputPlaceholder: '向 Agent 提问'")
    expect(copySource).not.toContain('小Y')
    expect(taskChatSource).toMatch(/\.task-chat\s*\{[\s\S]*?grid-template-rows:\s*auto minmax\(0,\s*1fr\) auto;/)
    expect(taskChatSource).not.toMatch(/\.task-chat\.is-empty\s*\{[\s\S]*?grid-template-rows:\s*auto 0px auto;/)
    expect(taskChatSource).toMatch(/\.composer-dock\s*\{[\s\S]*?align-self:\s*end;/)
  })
})
