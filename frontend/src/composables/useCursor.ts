/**
 * 全局自定义阻尼光标（参考 Introduce 物理参数并针对桌面 IDE 工作台适配）：
 * - 中心圆点精准跟随指针，外圈按距离动态阻尼追赶并在收敛后自动停帧（零空闲 CPU）；
 * - 悬停可交互元素时外圈轻柔放大并亮起强调色，悬停文本输入区时圆点变为纤细光束；
 * - 左键按下平滑收缩、松开以二阶弹簧弹回，并可选触发轻量点击涟漪；
 * - 触控输入、分栏拖动（split-dragging / .split-handle）、原生取色器/下拉菜单、
 *   窗口失焦、页面隐藏及组件卸载时自动退让并恢复系统原生光标。
 */
import { onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useMotionSettings } from '@/lib/motionSettings'

const CAPTURE_PASSIVE: AddEventListenerOptions = { capture: true, passive: true }
const MAX_STEP = 1 / 120

/** 外圈追赶阻尼（以 60fps 单帧衰减计）：距圆心越远追赶越快，靠近后柔和落位。 */
const CHASE_DAMPING_NEAR = 0.9
const CHASE_DAMPING_FAR = 0.68
const CHASE_DIST_REF = 120

/** 状态缩放与二阶弹簧参数。 */
const REST_SCALE = 1
const HOVER_SCALE = 1.42
const TEXT_SCALE = 0.72
const PRESS_SCALE = 0.68
const DOT_SCALE_RATIO = 0.45
const PRESS_STIFFNESS = 280
const PRESS_DAMPING = 24
const RELEASE_STIFFNESS = 340
const RELEASE_DAMPING = 15.5
const MIN_PRESS_MS = 110
const RIPPLE_DURATION_MS = 460

type CursorMode = 'default' | 'hover' | 'text'

const NATIVE_YIELD_SELECTOR =
  '.split-handle, input[type="color"], input[type="range"], select'

const TEXT_INPUT_SELECTOR =
  'input:not([type="checkbox"]):not([type="radio"]):not([type="color"]):not([type="range"]):not([type="button"]):not([type="submit"]):not([type="reset"]):not([type="file"]), textarea, [contenteditable="true"]'

const INTERACTIVE_SELECTOR = [
  'a[href]',
  'button:not(:disabled)',
  '[role="button"]',
  '[role="tab"]',
  '[role="switch"]',
  'summary',
  'label.color-field',
  'label.switch-control',
  '.preset-card',
  '.preset-chip',
  '.engine-card',
  '.sample-chip',
  '.cat-chip',
  '.suite-case-chip',
  '.subcase-chip',
  '.nav-item',
  '.row',
  '[data-cursor="interactive"]',
].join(', ')

function asElement(target: EventTarget | null): Element | null {
  if (typeof Element === 'undefined' || !target) return null
  if (target instanceof Element) return target
  if (typeof Node !== 'undefined' && target instanceof Node) return target.parentElement
  return null
}

function prefersReducedMotion(): boolean {
  if (typeof window === 'undefined' || typeof window.matchMedia !== 'function') return false
  return window.matchMedia('(prefers-reduced-motion: reduce)').matches
}

function shouldYieldToNative(target: EventTarget | null): boolean {
  if (typeof document !== 'undefined' && document.body.classList.contains('split-dragging')) {
    return true
  }
  const el = asElement(target)
  return Boolean(el?.closest(NATIVE_YIELD_SELECTOR))
}

function resolveCursorMode(target: EventTarget | null): CursorMode {
  const el = asElement(target)
  if (!el) return 'default'
  if (el.closest(TEXT_INPUT_SELECTOR)) return 'text'
  if (el.closest(INTERACTIVE_SELECTOR)) return 'hover'
  return 'default'
}

export function useCursor() {
  const dot = ref<HTMLElement | null>(null)
  const ring = ref<HTMLElement | null>(null)
  const ripple = ref<HTMLElement | null>(null)
  const { settings: motion } = useMotionSettings()

  let pointerQuery: MediaQueryList | null = null
  let bodyObserver: MutationObserver | null = null
  let enabled = false
  let shown = false
  let pressed = false
  let mode: CursorMode = 'default'
  let pressedAt = 0
  let releaseTimer: number | null = null
  let rippleTimer: number | null = null
  let raf: number | null = null
  let previousTime = 0
  let mx = -100
  let my = -100
  let rx = -100
  let ry = -100
  let scale = REST_SCALE
  let targetScale = REST_SCALE
  let scaleVel = 0

  function restingScaleFor(nextMode: CursorMode): number {
    if (nextMode === 'hover') return HOVER_SCALE
    if (nextMode === 'text') return TEXT_SCALE
    return REST_SCALE
  }

  function clearReleaseTimer(): void {
    if (releaseTimer === null) return
    window.clearTimeout(releaseTimer)
    releaseTimer = null
  }

  function clearRippleTimer(): void {
    if (rippleTimer === null) return
    window.clearTimeout(rippleTimer)
    rippleTimer = null
  }

  function applyTransforms(): void {
    if (!dot.value || !ring.value) return
    const dotScale = mode === 'text'
      ? 1
      : scale < 1
        ? 1 + (scale - 1) * DOT_SCALE_RATIO
        : 1
    dot.value.style.transform = `translate3d(${mx}px, ${my}px, 0) translate(-50%, -50%) scale(${dotScale})`
    ring.value.style.transform = `translate3d(${rx}px, ${ry}px, 0) translate(-50%, -50%) scale(${scale})`
  }

  function applyModeClasses(nextMode: CursorMode): void {
    if (mode === nextMode) return
    mode = nextMode
    dot.value?.classList.toggle('is-hover', mode === 'hover')
    dot.value?.classList.toggle('is-text', mode === 'text')
    ring.value?.classList.toggle('is-hover', mode === 'hover')
    ring.value?.classList.toggle('is-text', mode === 'text')
    if (!pressed) {
      targetScale = restingScaleFor(mode)
      if (shown && enabled) start()
    }
  }

  function stepPhysics(dt: number): void {
    const dx = mx - rx
    const dy = my - ry
    const dist = Math.hypot(dx, dy)
    const distRatio = dist / (dist + CHASE_DIST_REF)
    const damping = CHASE_DAMPING_NEAR - (CHASE_DAMPING_NEAR - CHASE_DAMPING_FAR) * distRatio
    const followRate = 1 - Math.pow(damping, dt * 60)
    rx += dx * followRate
    ry += dy * followRate

    const stiffness = pressed ? PRESS_STIFFNESS : RELEASE_STIFFNESS
    const springDamping = pressed ? PRESS_DAMPING : RELEASE_DAMPING
    const accel = stiffness * (targetScale - scale) - springDamping * scaleVel
    scaleVel += accel * dt
    scale += scaleVel * dt
  }

  /** 逐帧推进追赶与弹性缩放物理，收敛后自动停帧以节省性能。 */
  function frame(now: number): void {
    raf = null
    if (!shown || !enabled || !dot.value || !ring.value) return

    const rawDt = previousTime ? (now - previousTime) / 1000 : 1 / 60
    previousTime = now
    let remaining = Math.min(Math.max(rawDt, 1 / 240), 0.04)
    while (remaining > 0) {
      const step = Math.min(remaining, MAX_STEP)
      stepPhysics(step)
      remaining -= step
    }

    const posError = Math.hypot(mx - rx, my - ry)
    const scaleError = Math.abs(targetScale - scale)
    const settled = posError < 0.08 && scaleError < 0.001 && Math.abs(scaleVel) < 0.005
    if (settled) {
      rx = mx
      ry = my
      scale = targetScale
      scaleVel = 0
      previousTime = 0
    }

    applyTransforms()
    if (!settled) {
      raf = window.requestAnimationFrame(frame)
    }
  }

  function start(): void {
    if (raf !== null || !shown || !enabled) return
    raf = window.requestAnimationFrame(frame)
  }

  function setPressed(nextPressed: boolean): void {
    pressed = nextPressed
    targetScale = pressed ? PRESS_SCALE : restingScaleFor(mode)
    ring.value?.classList.toggle('is-down', pressed)
    if (shown && enabled) start()
  }

  function finishRelease(): void {
    clearReleaseTimer()
    if (!pressed) return
    setPressed(false)
  }

  function triggerRipple(x: number, y: number): void {
    if (!ripple.value || !motion.clickRipple || prefersReducedMotion()) return
    clearRippleTimer()
    ripple.value.style.setProperty('--ripple-x', `${x}px`)
    ripple.value.style.setProperty('--ripple-y', `${y}px`)
    ripple.value.classList.remove('is-burst')
    // 强制重排以重新播放点击涟漪动画，复用单一 DOM 节点避免节点堆积。
    void ripple.value.offsetWidth
    ripple.value.classList.add('is-burst')
    rippleTimer = window.setTimeout(() => {
      rippleTimer = null
      ripple.value?.classList.remove('is-burst')
    }, RIPPLE_DURATION_MS)
  }

  /** 鼠标事件显示光标；触控设备、分栏拖动或原生控件时立即隐藏并交还系统光标。 */
  function onPointer(event: PointerEvent): boolean {
    if (event.pointerType && event.pointerType !== 'mouse') {
      hide()
      return false
    }
    if (!enabled || !dot.value || !ring.value || shouldYieldToNative(event.target)) {
      hide()
      return false
    }
    mx = event.clientX
    my = event.clientY
    const nextMode = resolveCursorMode(event.target)
    if (!shown) {
      shown = true
      rx = mx
      ry = my
      mode = 'default'
      scale = restingScaleFor(nextMode)
      targetScale = scale
      scaleVel = 0
      previousTime = 0
      applyModeClasses(nextMode)
      applyTransforms()
      dot.value.classList.add('is-visible')
      ring.value.classList.add('is-visible')
      document.body.classList.add('has-cursor')
    } else {
      applyModeClasses(nextMode)
    }
    start()
    return true
  }

  function onPointerMove(event: PointerEvent): void {
    if (!onPointer(event)) return
    // 兜底：若原生拖拽或菜单吞掉了 pointerup，则在左键松开后的移动时自动弹回。
    if (pressed && releaseTimer === null && (event.buttons & 1) === 0) {
      finishRelease()
    }
  }

  function onPointerDown(event: PointerEvent): void {
    if (!onPointer(event)) return
    if (event.button !== 0) return
    triggerRipple(mx, my)
    clearReleaseTimer()
    pressedAt = performance.now()
    if (pressed) {
      scaleVel = Math.min(scaleVel, -1.2)
      start()
    } else {
      setPressed(true)
    }
  }

  function onPointerUp(event: PointerEvent): void {
    if ((event.pointerType && event.pointerType !== 'mouse') || !pressed) return
    const remaining = MIN_PRESS_MS - (performance.now() - pressedAt)
    if (remaining <= 0) {
      finishRelease()
    } else {
      clearReleaseTimer()
      releaseTimer = window.setTimeout(finishRelease, remaining)
    }
  }

  function onPointerCancel(): void {
    finishRelease()
  }

  /** 隐藏后取消逐帧任务并复位物理状态，恢复系统原生光标。 */
  function hide(): void {
    shown = false
    clearReleaseTimer()
    clearRippleTimer()
    pressed = false
    mode = 'default'
    scale = REST_SCALE
    targetScale = REST_SCALE
    scaleVel = 0
    previousTime = 0
    if (raf !== null) window.cancelAnimationFrame(raf)
    raf = null
    dot.value?.classList.remove('is-visible', 'is-hover', 'is-text')
    ring.value?.classList.remove('is-visible', 'is-down', 'is-hover', 'is-text')
    ripple.value?.classList.remove('is-burst')
    if (typeof document !== 'undefined') {
      document.body.classList.remove('has-cursor')
    }
  }

  function syncPreferences(): void {
    const fine = Boolean(pointerQuery?.matches)
    enabled = fine && motion.customCursor
    if (!enabled || (typeof document !== 'undefined' && document.hidden)) {
      hide()
    } else {
      start()
    }
  }

  const stopMotionWatch = watch(() => motion.customCursor, syncPreferences)

  onMounted(() => {
    if (typeof window === 'undefined' || typeof window.matchMedia !== 'function') return
    pointerQuery = window.matchMedia('(any-hover: hover) and (any-pointer: fine)')
    syncPreferences()
    document.addEventListener('pointermove', onPointerMove, { passive: true })
    window.addEventListener('pointerdown', onPointerDown, CAPTURE_PASSIVE)
    window.addEventListener('pointerup', onPointerUp, CAPTURE_PASSIVE)
    window.addEventListener('pointercancel', onPointerCancel, CAPTURE_PASSIVE)
    window.addEventListener('dragstart', onPointerCancel, CAPTURE_PASSIVE)
    document.documentElement.addEventListener('pointerleave', hide)
    window.addEventListener('blur', hide)
    document.addEventListener('visibilitychange', syncPreferences)
    pointerQuery.addEventListener?.('change', syncPreferences)
    if (typeof MutationObserver !== 'undefined') {
      bodyObserver = new MutationObserver(() => {
        if (document.body.classList.contains('split-dragging')) hide()
      })
      bodyObserver.observe(document.body, { attributes: true, attributeFilter: ['class'] })
    }
  })

  onBeforeUnmount(() => {
    stopMotionWatch()
    hide()
    document.removeEventListener('pointermove', onPointerMove)
    window.removeEventListener('pointerdown', onPointerDown, true)
    window.removeEventListener('pointerup', onPointerUp, true)
    window.removeEventListener('pointercancel', onPointerCancel, true)
    window.removeEventListener('dragstart', onPointerCancel, true)
    document.documentElement.removeEventListener('pointerleave', hide)
    window.removeEventListener('blur', hide)
    document.removeEventListener('visibilitychange', syncPreferences)
    pointerQuery?.removeEventListener?.('change', syncPreferences)
    bodyObserver?.disconnect()
    bodyObserver = null
  })

  return { dot, ring, ripple }
}
