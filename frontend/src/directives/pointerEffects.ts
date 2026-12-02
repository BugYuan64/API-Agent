/**
 * 鼠标微动效指令（参考 Introduce/src/directives.js 磁力吸附手感并扩展卡片指针柔光）：
 * - v-magnetic：鼠标移入按钮/控件时按偏移轻微吸附（rAF 节流 + 先读布局后写样式），移出后平滑回弹；
 * - v-spotlight：为卡片与预设项写入 --spot-x / --spot-y，渲染跟随指针的径向微光。
 * 两者均响应 motionSettings.pointerEffects、缓存后的媒体查询与 prefers-reduced-motion。
 */
import type { App, Directive } from 'vue'
import { useMotionSettings } from '@/lib/motionSettings'

export interface MagneticOptions {
  strength?: number
  maxOffset?: number
}

interface MagneticRecord {
  onMove: (event: PointerEvent) => void
  onLeave: () => void
  resetTimer: number | null
  raf: number | null
  pendingX: number
  pendingY: number
  strength: number
  maxOffset: number
}

interface SpotlightRecord {
  onMove: (event: PointerEvent) => void
  onLeave: () => void
  raf: number | null
  pendingX: number
  pendingY: number
}

const magneticMap = new WeakMap<HTMLElement, MagneticRecord>()
const spotlightMap = new WeakMap<HTMLElement, SpotlightRecord>()

let cachedMatchMediaFn: typeof window.matchMedia | null = null
let cachedFineMedia: MediaQueryList | null = null
let cachedReducedMedia: MediaQueryList | null = null
let cachedFineMatches = false
let cachedReducedMatches = false

function syncCachedMedia(): void {
  if (typeof window === 'undefined' || typeof window.matchMedia !== 'function') {
    cachedMatchMediaFn = null
    cachedFineMedia = null
    cachedReducedMedia = null
    cachedFineMatches = false
    cachedReducedMatches = false
    return
  }
  if (cachedMatchMediaFn === window.matchMedia && cachedFineMedia && cachedReducedMedia) {
    return
  }
  cachedMatchMediaFn = window.matchMedia
  cachedFineMedia = window.matchMedia('(any-hover: hover) and (any-pointer: fine)')
  cachedReducedMedia = window.matchMedia('(prefers-reduced-motion: reduce)')
  cachedFineMatches = cachedFineMedia.matches
  cachedReducedMatches = cachedReducedMedia.matches
  const fineRef = cachedFineMedia
  const reducedRef = cachedReducedMedia
  fineRef.addEventListener?.('change', () => {
    if (cachedFineMedia === fineRef) cachedFineMatches = fineRef.matches
  })
  reducedRef.addEventListener?.('change', () => {
    if (cachedReducedMedia === reducedRef) cachedReducedMatches = reducedRef.matches
  })
}

function isPointerEffectsAllowed(): boolean {
  if (typeof window === 'undefined') return false
  const { settings } = useMotionSettings()
  if (!settings.pointerEffects) return false
  if (typeof window.matchMedia !== 'function') return false
  syncCachedMedia()
  return cachedFineMatches && !cachedReducedMatches
}

function clamp(value: number, limit: number): number {
  return Math.max(-limit, Math.min(limit, value))
}

function parseMagneticOptions(value: MagneticOptions | number | undefined): {
  strength: number
  maxOffset: number
} {
  if (typeof value === 'number') {
    return { strength: Number.isFinite(value) ? value : 0.16, maxOffset: 5.5 }
  }
  return {
    strength: typeof value?.strength === 'number' && Number.isFinite(value.strength) ? value.strength : 0.16,
    maxOffset: typeof value?.maxOffset === 'number' && Number.isFinite(value.maxOffset) ? value.maxOffset : 5.5,
  }
}

export const vMagnetic: Directive<HTMLElement, MagneticOptions | number | undefined> = {
  mounted(el, binding) {
    const opts = parseMagneticOptions(binding.value)
    const record: MagneticRecord = {
      strength: opts.strength,
      maxOffset: opts.maxOffset,
      resetTimer: null,
      raf: null,
      pendingX: 0,
      pendingY: 0,
      onMove(event: PointerEvent) {
        if (event.pointerType === 'touch' || !isPointerEffectsAllowed()) return
        if (el.hasAttribute('disabled') || el.getAttribute('aria-disabled') === 'true') return
        if (record.resetTimer !== null) {
          window.clearTimeout(record.resetTimer)
          record.resetTimer = null
        }
        record.pendingX = event.clientX
        record.pendingY = event.clientY
        if (record.raf !== null) return
        record.raf = window.requestAnimationFrame(() => {
          record.raf = null
          const rect = el.getBoundingClientRect()
          if (rect.width <= 0 || rect.height <= 0) return
          const dx = clamp((record.pendingX - rect.left - rect.width / 2) * record.strength, record.maxOffset)
          const dy = clamp((record.pendingY - rect.top - rect.height / 2) * record.strength * 1.22, record.maxOffset)
          el.style.transition = 'none'
          el.style.transform = `translate3d(${dx.toFixed(2)}px, ${dy.toFixed(2)}px, 0)`
        })
      },
      onLeave() {
        if (record.raf !== null) {
          window.cancelAnimationFrame(record.raf)
          record.raf = null
        }
        if (record.resetTimer !== null) {
          window.clearTimeout(record.resetTimer)
          record.resetTimer = null
        }
        if (!el.style.transform) return
        el.style.transition = 'transform 420ms cubic-bezier(0.2, 0.75, 0.2, 1)'
        el.style.transform = ''
        record.resetTimer = window.setTimeout(() => {
          record.resetTimer = null
          el.style.transition = ''
        }, 430)
      },
    }
    magneticMap.set(el, record)
    el.addEventListener('pointermove', record.onMove, { passive: true })
    el.addEventListener('pointerleave', record.onLeave)
    el.addEventListener('pointercancel', record.onLeave)
  },

  updated(el, binding) {
    const record = magneticMap.get(el)
    if (!record) return
    const opts = parseMagneticOptions(binding.value)
    record.strength = opts.strength
    record.maxOffset = opts.maxOffset
  },

  unmounted(el) {
    const record = magneticMap.get(el)
    if (!record) return
    if (record.raf !== null) window.cancelAnimationFrame(record.raf)
    if (record.resetTimer !== null) window.clearTimeout(record.resetTimer)
    el.removeEventListener('pointermove', record.onMove)
    el.removeEventListener('pointerleave', record.onLeave)
    el.removeEventListener('pointercancel', record.onLeave)
    el.style.transform = ''
    el.style.transition = ''
    magneticMap.delete(el)
  },
}

function attachSpotlight(el: HTMLElement): void {
  if (spotlightMap.has(el)) return
  el.classList.add('fx-spotlight')
  const record: SpotlightRecord = {
    raf: null,
    pendingX: 0,
    pendingY: 0,
    onMove(event: PointerEvent) {
      if (event.pointerType === 'touch' || !isPointerEffectsAllowed()) {
        el.classList.remove('is-spot-active')
        return
      }
      record.pendingX = event.clientX
      record.pendingY = event.clientY
      if (record.raf !== null) return
      record.raf = window.requestAnimationFrame(() => {
        record.raf = null
        const rect = el.getBoundingClientRect()
        el.style.setProperty('--spot-x', `${(record.pendingX - rect.left).toFixed(1)}px`)
        el.style.setProperty('--spot-y', `${(record.pendingY - rect.top).toFixed(1)}px`)
        el.classList.add('is-spot-active')
      })
    },
    onLeave() {
      if (record.raf !== null) {
        window.cancelAnimationFrame(record.raf)
        record.raf = null
      }
      el.classList.remove('is-spot-active')
    },
  }
  spotlightMap.set(el, record)
  el.addEventListener('pointermove', record.onMove, { passive: true })
  el.addEventListener('pointerleave', record.onLeave)
  el.addEventListener('pointercancel', record.onLeave)
}

function detachSpotlight(el: HTMLElement): void {
  const record = spotlightMap.get(el)
  if (!record) return
  if (record.raf !== null) window.cancelAnimationFrame(record.raf)
  el.removeEventListener('pointermove', record.onMove)
  el.removeEventListener('pointerleave', record.onLeave)
  el.removeEventListener('pointercancel', record.onLeave)
  el.classList.remove('fx-spotlight', 'is-spot-active')
  el.style.removeProperty('--spot-x')
  el.style.removeProperty('--spot-y')
  spotlightMap.delete(el)
}

export const vSpotlight: Directive<HTMLElement, boolean | undefined> = {
  mounted(el, binding) {
    if (binding.value === false) return
    attachSpotlight(el)
  },

  updated(el, binding) {
    if (binding.value === false) detachSpotlight(el)
    else attachSpotlight(el)
  },

  unmounted(el) {
    detachSpotlight(el)
  },
}

export function installPointerDirectives(app: App): void {
  app.directive('magnetic', vMagnetic)
  app.directive('spotlight', vSpotlight)
}
