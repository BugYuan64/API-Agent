/**
 * 全局自定义阻尼光标（参考 Introduce 单套统一视觉与物理参数）：
 * - 全站统一圆点 + 追赶外圈形态，不因悬浮按钮、输入框、下拉框或分栏分隔线而放大、变形或闪回系统箭头；
 * - 中心圆点精准跟随指针，外圈按距离动态阻尼追赶并在收敛后自动停帧（零空闲 CPU）；
 * - 左键按下平滑收缩、松开以二阶弹簧弹回，并可选触发轻量点击涟漪；
 * - 仅在真正长按进入分栏拖动（body.split-dragging）、触控输入、窗口失焦、页面隐藏及卸载时自动退让。
 */
import { onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { createGreenTextHighlighter } from '@/lib/greenTextHighlight'
import { useMotionSettings } from '@/lib/motionSettings'

const CAPTURE_PASSIVE: AddEventListenerOptions = { capture: true, passive: true }
const MAX_STEP = 1 / 120

/** 外圈追赶阻尼（以 60fps 单帧残留比例计）：数值越小跟手越紧，保留轻盈缓动而不拖沓。 */
const CHASE_DAMPING_NEAR = 0.68
const CHASE_DAMPING_FAR = 0.42
const CHASE_DIST_REF = 90

/** 按压收缩与二阶弹簧回弹参数（与 Introduce 一致）。 */
const REST_SCALE = 1
const PRESS_SCALE = 0.68
const DOT_SCALE_RATIO = 0.45
const PRESS_STIFFNESS = 280
const PRESS_DAMPING = 24
const RELEASE_STIFFNESS = 340
const RELEASE_DAMPING = 15.5
const MIN_PRESS_MS = 110
const RIPPLE_DURATION_MS = 460

function prefersReducedMotion(): boolean {
  if (typeof window === 'undefined' || typeof window.matchMedia !== 'function') return false
  return window.matchMedia('(prefers-reduced-motion: reduce)').matches
}

function isSplitDragging(): boolean {
  return typeof document !== 'undefined' && document.body.classList.contains('split-dragging')
}

/**
 * 几何判定指针是否落在某个滚动容器（含根视口）的原生滚动条区域内。
 * Chromium 拖动原生滚动条时会吞掉全部 pointermove/mousemove 事件，
 * 及时退让给系统原生光标可避免自定义光标卡死在原位。
 */
function isPointOnElementScrollbar(
  el: Element,
  clientX: number,
  clientY: number,
  tolerance = 0,
): boolean {
  if (typeof window === 'undefined' || typeof document === 'undefined') return false
  if (el === document.documentElement || el === document.body) {
    const root = document.documentElement
    const rootV = window.innerWidth - root.clientWidth
    if (
      root.clientWidth > 0 &&
      root.scrollHeight > root.clientHeight &&
      rootV >= 5 &&
      rootV <= 32 &&
      clientX >= root.clientWidth - tolerance
    ) {
      return true
    }
    const rootH = window.innerHeight - root.clientHeight
    if (
      root.clientHeight > 0 &&
      root.scrollWidth > root.clientWidth &&
      rootH >= 5 &&
      rootH <= 32 &&
      clientY >= root.clientHeight - tolerance
    ) {
      return true
    }
    return false
  }
  if (!(el instanceof HTMLElement)) return false
  const dw = el.offsetWidth - el.clientWidth
  const dh = el.offsetHeight - el.clientHeight
  const hasVBar = el.clientWidth > 0 && dw >= 5 && dw <= 32 && el.scrollHeight > el.clientHeight
  const hasHBar = el.clientHeight > 0 && dh >= 5 && dh <= 32 && el.scrollWidth > el.clientWidth
  if (!hasVBar && !hasHBar) return false

  const rect = el.getBoundingClientRect()
  if (hasVBar) {
    const contentRight = rect.left + el.clientLeft + el.clientWidth
    const inY = clientY >= rect.top - tolerance && clientY <= rect.bottom + tolerance
    if (
      inY &&
      rect.right - contentRight >= 5 &&
      clientX >= contentRight - tolerance &&
      clientX <= rect.right + tolerance
    ) {
      return true
    }
    if (
      inY &&
      el.clientLeft >= 5 &&
      clientX >= rect.left - tolerance &&
      clientX <= rect.left + el.clientLeft + tolerance
    ) {
      return true
    }
  }
  if (hasHBar) {
    const contentBottom = rect.top + el.clientTop + el.clientHeight
    const inX = clientX >= rect.left - tolerance && clientX <= rect.right + tolerance
    if (
      inX &&
      rect.bottom - contentBottom >= 5 &&
      clientY >= contentBottom - tolerance &&
      clientY <= rect.bottom + tolerance
    ) {
      return true
    }
  }
  return false
}

function isEventOnScrollbar(event: MouseEvent | PointerEvent): boolean {
  if (typeof document === 'undefined') return false
  let el: Element | null =
    event.target instanceof Element
      ? event.target
      : event.target instanceof Node
        ? event.target.parentElement
        : null
  while (el) {
    if (isPointOnElementScrollbar(el, event.clientX, event.clientY)) return true
    el = el.parentElement
  }
  return isPointOnElementScrollbar(document.documentElement, event.clientX, event.clientY)
}

export function useCursor() {
  const dot = ref<HTMLElement | null>(null)
  const ring = ref<HTMLElement | null>(null)
  const ripple = ref<HTMLElement | null>(null)
  const { settings: motion } = useMotionSettings()
  const textHighlighter = createGreenTextHighlighter()

  let pointerQuery: MediaQueryList | null = null
  let bodyObserver: MutationObserver | null = null
  let cursorEnabled = false
  let lensEnabled = false
  let shown = false
  let hasPointerPos = false
  let pressed = false
  let pressedAt = 0
  let lastWheelAt = 0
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
    const dotScale = 1 + (scale - 1) * DOT_SCALE_RATIO
    dot.value.style.transform = `translate3d(${mx}px, ${my}px, 0) translate(-50%, -50%) scale(${dotScale})`
    ring.value.style.transform = `translate3d(${rx}px, ${ry}px, 0) translate(-50%, -50%) scale(${scale})`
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

  /** 逐帧推进追赶与弹性按压物理，收敛后自动停帧以节省性能。 */
  function frame(now: number): void {
    raf = null
    if (!shown || !cursorEnabled || !dot.value || !ring.value) return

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
    if (raf !== null || !shown || !cursorEnabled) return
    raf = window.requestAnimationFrame(frame)
  }

  function setPressed(nextPressed: boolean): void {
    pressed = nextPressed
    targetScale = pressed ? PRESS_SCALE : REST_SCALE
    ring.value?.classList.toggle('is-down', pressed)
    if (shown && cursorEnabled) start()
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

  /** 仅隐藏自定义光标圆点/外圈并归还系统光标（幂等，避免重复改写 body.class 触发观察器死循环）。 */
  function hideCursor(): void {
    const hasCursorClass = typeof document !== 'undefined' && document.body.classList.contains('has-cursor')
    if (!shown && !pressed && raf === null && releaseTimer === null && rippleTimer === null && !hasCursorClass) {
      return
    }
    shown = false
    clearReleaseTimer()
    clearRippleTimer()
    pressed = false
    scale = REST_SCALE
    targetScale = REST_SCALE
    scaleVel = 0
    previousTime = 0
    if (raf !== null) window.cancelAnimationFrame(raf)
    raf = null
    dot.value?.classList.remove('is-visible')
    ring.value?.classList.remove('is-visible', 'is-down')
    ripple.value?.classList.remove('is-burst')
    if (hasCursorClass) {
      document.body.classList.remove('has-cursor')
    }
  }

  /** 鼠标事件统一驱动圆点/光圈与纯文字变绿高亮；触控输入、滚动条区域或分栏拖拽时平滑退让。 */
  function onPointer(event: PointerEvent): boolean {
    if (event.pointerType && event.pointerType !== 'mouse') {
      hide()
      return false
    }
    if ((!cursorEnabled && !lensEnabled) || isSplitDragging() || isEventOnScrollbar(event)) {
      hide()
      return false
    }
    mx = event.clientX
    my = event.clientY
    hasPointerPos = true

    if (lensEnabled) {
      textHighlighter.update(mx, my, motion.greenTextRadius)
    } else {
      textHighlighter.clear()
    }

    if (cursorEnabled && dot.value && ring.value) {
      if (!shown) {
        shown = true
        rx = mx
        ry = my
        scale = REST_SCALE
        targetScale = REST_SCALE
        scaleVel = 0
        previousTime = 0
        applyTransforms()
        dot.value.classList.add('is-visible')
        ring.value.classList.add('is-visible')
        document.body.classList.add('has-cursor')
      }
      start()
    } else {
      hideCursor()
    }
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
    if (!cursorEnabled || event.button !== 0) return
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

  function onMouseDown(event: MouseEvent): void {
    if (isEventOnScrollbar(event)) {
      hide()
    }
  }

  function onWheel(): void {
    lastWheelAt = performance.now()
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
    hide()
  }

  function onScroll(event: Event): void {
    if (shown) {
      const targetEl =
        event.target === document
          ? document.documentElement
          : event.target instanceof Element
            ? event.target
            : null
      const draggedWithoutWheel = pressed && performance.now() - lastWheelAt > 120
      const nearTargetScrollbar =
        targetEl !== null && isPointOnElementScrollbar(targetEl, mx, my, 4)
      if (draggedWithoutWheel || nearTargetScrollbar) {
        hide()
        return
      }
    }
    if (!lensEnabled || !hasPointerPos || isSplitDragging()) return
    textHighlighter.update(mx, my, motion.greenTextRadius, true)
  }

  /** 隐藏后取消逐帧任务并复位物理状态，同步清空纯文字变绿高亮并恢复系统原生光标。 */
  function hide(): void {
    hasPointerPos = false
    textHighlighter.clear()
    hideCursor()
  }

  function syncPreferences(): void {
    const fine = Boolean(pointerQuery?.matches)
    cursorEnabled = fine && motion.customCursor
    lensEnabled = fine && motion.greenTextLens
    if (typeof document !== 'undefined' && document.hidden) {
      hide()
      return
    }
    if (!lensEnabled) {
      textHighlighter.clear()
    } else if (hasPointerPos && !isSplitDragging()) {
      textHighlighter.update(mx, my, motion.greenTextRadius, true)
    }
    if (!cursorEnabled) {
      hideCursor()
    } else if (shown) {
      start()
    }
  }

  const stopMotionWatch = watch(
    () => [motion.customCursor, motion.greenTextLens, motion.greenTextRadius],
    syncPreferences,
  )

  onMounted(() => {
    if (typeof window === 'undefined' || typeof window.matchMedia !== 'function') return
    pointerQuery = window.matchMedia('(any-hover: hover) and (any-pointer: fine)')
    syncPreferences()
    document.addEventListener('pointermove', onPointerMove, { passive: true })
    window.addEventListener('pointerdown', onPointerDown, CAPTURE_PASSIVE)
    window.addEventListener('mousedown', onMouseDown, CAPTURE_PASSIVE)
    window.addEventListener('wheel', onWheel, CAPTURE_PASSIVE)
    window.addEventListener('pointerup', onPointerUp, CAPTURE_PASSIVE)
    window.addEventListener('pointercancel', onPointerCancel, CAPTURE_PASSIVE)
    window.addEventListener('dragstart', onPointerCancel, CAPTURE_PASSIVE)
    window.addEventListener('scroll', onScroll, CAPTURE_PASSIVE)
    document.documentElement.addEventListener('pointerleave', hide)
    window.addEventListener('blur', hide)
    document.addEventListener('visibilitychange', syncPreferences)
    pointerQuery.addEventListener?.('change', syncPreferences)
    if (typeof MutationObserver !== 'undefined') {
      bodyObserver = new MutationObserver(() => {
        if (
          isSplitDragging() &&
          (shown || hasPointerPos || pressed || document.body.classList.contains('has-cursor'))
        ) {
          hide()
        }
      })
      bodyObserver.observe(document.body, { attributes: true, attributeFilter: ['class'] })
    }
  })

  onBeforeUnmount(() => {
    stopMotionWatch()
    hide()
    document.removeEventListener('pointermove', onPointerMove)
    window.removeEventListener('pointerdown', onPointerDown, true)
    window.removeEventListener('mousedown', onMouseDown, true)
    window.removeEventListener('wheel', onWheel, true)
    window.removeEventListener('pointerup', onPointerUp, true)
    window.removeEventListener('pointercancel', onPointerCancel, true)
    window.removeEventListener('dragstart', onPointerCancel, true)
    window.removeEventListener('scroll', onScroll, true)
    document.documentElement.removeEventListener('pointerleave', hide)
    window.removeEventListener('blur', hide)
    document.removeEventListener('visibilitychange', syncPreferences)
    pointerQuery?.removeEventListener?.('change', syncPreferences)
    bodyObserver?.disconnect()
    bodyObserver = null
  })

  return { dot, ring, ripple }
}
