/**
 * 竖直滚动跳跃加载指令（v-jump-in）：
 * - 当元素滚入可见视口时触发带轻微回弹的竖直跳跃入场动效（translateY + scale 弹簧感），
 *   支持通过 binding.value.delay 错峰波浪式弹出展示卡片；
 * - 自动寻找最近的竖直滚动祖先容器作为 IntersectionObserver 的 root，兼容容器内局部滚动；
 * - 若运行环境不支持 IntersectionObserver 或用户开启 prefers-reduced-motion，则立即显现不阻塞内容。
 */
import type { Directive } from 'vue'

export interface JumpInOptions {
  delay?: number
  immediate?: boolean
}

const observerMap = new WeakMap<HTMLElement, IntersectionObserver>()

export function findScrollParent(el: HTMLElement): HTMLElement | null {
  let parent = el.parentElement
  while (parent) {
    if (parent.dataset.scrollContainer === 'true') return parent
    if (typeof window !== 'undefined' && typeof window.getComputedStyle === 'function') {
      const overflowY = window.getComputedStyle(parent).overflowY
      if (overflowY === 'auto' || overflowY === 'scroll') return parent
    }
    parent = parent.parentElement
  }
  return null
}

export function prefersReducedMotion(): boolean {
  if (typeof window === 'undefined' || typeof window.matchMedia !== 'function') return false
  return window.matchMedia('(prefers-reduced-motion: reduce)').matches
}

function revealNow(el: HTMLElement): void {
  el.classList.add('is-jumped-in')
}

export const vJumpIn: Directive<HTMLElement, JumpInOptions | number | undefined> = {
  mounted(el, binding) {
    const opts: JumpInOptions =
      typeof binding.value === 'number' ? { delay: binding.value } : binding.value ?? {}
    const delay = Math.max(0, Math.min(900, Math.round(opts.delay ?? 0)))
    el.style.setProperty('--jump-delay', `${delay}ms`)
    el.classList.add('jump-reveal')

    if (opts.immediate || prefersReducedMotion() || typeof IntersectionObserver === 'undefined') {
      revealNow(el)
      return
    }

    const scrollRoot = findScrollParent(el)
    const observer = new IntersectionObserver(
      (entries) => {
        for (const entry of entries) {
          if (entry.isIntersecting || entry.intersectionRatio > 0) {
            revealNow(el)
            observer.disconnect()
            observerMap.delete(el)
            break
          }
        }
      },
      {
        root: scrollRoot,
        rootMargin: '0px 0px -16px 0px',
        threshold: 0.02,
      },
    )
    observer.observe(el)
    observerMap.set(el, observer)
  },

  unmounted(el) {
    const observer = observerMap.get(el)
    if (observer) {
      observer.disconnect()
      observerMap.delete(el)
    }
  },
}
