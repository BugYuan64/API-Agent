/**
 * 全局自定义阻尼光标（参考 Introduce 单套统一视觉与物理参数）：
 * - 全站统一圆点 + 追赶外圈形态，不因悬浮按钮、输入框、下拉框或分栏分隔线而放大、变形或闪回系统箭头；
 * - 中心圆点精准跟随指针，外圈按距离动态阻尼追赶并在收敛后自动停帧（零空闲 CPU）；
 * - 左键按下平滑收缩、松开以二阶弹簧弹回，并可选触发轻量点击涟漪；
 * - 仅在真正长按进入分栏拖动（body.split-dragging）、触控输入、窗口失焦、页面隐藏及卸载时自动退让。
 */
import { onBeforeUnmount, onMounted, ref, watch } from 'vue'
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
    targetScale = pressed ? PRESS_SCALE : REST_SCALE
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

  /** 鼠标事件统一显示圆点与光圈；触控输入或真正进入分栏拖拽时平滑退让给系统光标。 */
  function onPointer(event: PointerEvent): boolean {
    if (event.pointerType && event.pointerType !== 'mouse') {
      hide()
      return false
    }
    if (!enabled || !dot.value || !ring.value || isSplitDragging()) {
      hide()
      return false
    }
    mx = event.clientX
    my = event.clientY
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

  /** 隐藏后取消逐帧任务并复位物理状态，恢复系统原生光标（幂等，避免重复改写 body.class 触发观察器死循环）。 */
  function hide(): void {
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
        if (isSplitDragging() && (shown || pressed || document.body.classList.contains('has-cursor'))) {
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
