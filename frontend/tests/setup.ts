/** Vitest 全局浏览器环境夹具：补齐 happy-dom 缺失 API、禁止真实网络请求并在每用例前重置全局状态。 */
import { afterEach, beforeEach, vi } from 'vitest'

/** 可由布局与分栏测试主动触发的 ResizeObserver 替身。 */
export class MockResizeObserver implements ResizeObserver {
  static instances: MockResizeObserver[] = []
  readonly callback: ResizeObserverCallback
  readonly observed = new Set<Element>()

  constructor(callback: ResizeObserverCallback) {
    this.callback = callback
    MockResizeObserver.instances.push(this)
  }

  observe(target: Element): void {
    this.observed.add(target)
  }

  unobserve(target: Element): void {
    this.observed.delete(target)
  }

  disconnect(): void {
    this.observed.clear()
  }

  trigger(): void {
    this.callback([], this)
  }
}

export function triggerAllResizeObservers(): void {
  for (const instance of [...MockResizeObserver.instances]) {
    if (instance.observed.size > 0) instance.trigger()
  }
}

if (typeof globalThis.ResizeObserver === 'undefined' || globalThis.ResizeObserver !== MockResizeObserver) {
  vi.stubGlobal('ResizeObserver', MockResizeObserver)
}

if (typeof window !== 'undefined' && typeof window.matchMedia !== 'function') {
  Object.defineProperty(window, 'matchMedia', {
    writable: true,
    configurable: true,
    value: vi.fn((query: string) => ({
      matches: false,
      media: query,
      onchange: null,
      addListener: vi.fn(),
      removeListener: vi.fn(),
      addEventListener: vi.fn(),
      removeEventListener: vi.fn(),
      dispatchEvent: vi.fn(),
    })),
  })
}

if (typeof HTMLElement !== 'undefined') {
  const proto = HTMLElement.prototype as HTMLElement & {
    hidePopover?: () => void
    showPopover?: () => void
  }
  if (typeof proto.hidePopover !== 'function') {
    proto.hidePopover = () => {}
  }
  if (typeof proto.showPopover !== 'function') {
    proto.showPopover = () => {}
  }
}

if (typeof HTMLDialogElement !== 'undefined') {
  const dialogProto = HTMLDialogElement.prototype as HTMLDialogElement & {
    showModal?: () => void
    close?: () => void
  }
  if (typeof dialogProto.showModal !== 'function') {
    dialogProto.showModal = function showModal(this: HTMLDialogElement) {
      this.open = true
    }
  }
  if (typeof dialogProto.close !== 'function') {
    dialogProto.close = function close(this: HTMLDialogElement) {
      this.open = false
    }
  }
}

if (typeof Element !== 'undefined') {
  Element.prototype.scrollIntoView = vi.fn()
}

if (typeof navigator !== 'undefined' && !navigator.clipboard) {
  Object.defineProperty(navigator, 'clipboard', {
    configurable: true,
    value: { writeText: vi.fn().mockResolvedValue(undefined) },
  })
}

if (typeof document !== 'undefined' && typeof document.execCommand !== 'function') {
  document.execCommand = vi.fn(() => true)
}

if (typeof URL !== 'undefined') {
  if (typeof URL.createObjectURL !== 'function') {
    URL.createObjectURL = vi.fn(() => 'blob:mock')
  }
  if (typeof URL.revokeObjectURL !== 'function') {
    URL.revokeObjectURL = vi.fn()
  }
}

const defaultNetworkGuard = () => {
  throw new Error('Network is prohibited in frontend tests')
}

beforeEach(() => {
  MockResizeObserver.instances = []
  vi.stubGlobal('fetch', vi.fn(defaultNetworkGuard))
  vi.stubGlobal('confirm', vi.fn(() => true))
  if (typeof window !== 'undefined') {
    try {
      window.localStorage.clear()
      window.sessionStorage.clear()
    } catch {
      // Ignore tests that stub throwing storage.
    }
  }
  if (typeof document !== 'undefined') {
    document.body.style.overflow = ''
    document.body.classList.remove('has-cursor')
    delete document.documentElement.dataset.theme
    delete document.documentElement.dataset.themeTransitioning
  }
})

afterEach(() => {
  vi.useRealTimers()
  if (typeof document !== 'undefined') {
    delete (document as Document & { startViewTransition?: unknown }).startViewTransition
  }
})
