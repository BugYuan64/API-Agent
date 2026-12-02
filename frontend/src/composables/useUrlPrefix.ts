/** 跨工作台共用的 URL 前缀与可编辑后缀拼接组合式函数，避免在多页面重复实现前缀切换逻辑。 */
import { computed, ref, type ComputedRef, type Ref } from 'vue'
import { joinTargetUrl, urlSuffix } from '@/lib/urlPrefixes'

export interface UseUrlPrefixOptions {
  /** 初始前缀值（可从跨页 Pinia 仓库恢复）。 */
  initialPrefix?: string
  /** 可选只读/锁定守卫；返回 true 时忽略前缀切换。 */
  isLocked?: () => boolean
  /** 前缀切换完成后的回调（如同步跨页状态仓库）。 */
  onChange?: () => void
}

/** 管理 URL 前缀与地址后缀联动，保持有效完整目标地址 `effectiveUrl` 始终同步。 */
export function useUrlPrefix(
  address: { get: () => string; set: (value: string) => void },
  options: UseUrlPrefixOptions = {},
): {
  urlPrefix: Ref<string>
  effectiveUrl: ComputedRef<string>
  selectUrlPrefix: (prefix: string) => void
} {
  const urlPrefix = ref(options.initialPrefix ?? '')
  const effectiveUrl = computed(() => joinTargetUrl(urlPrefix.value, address.get()))

  function selectUrlPrefix(prefix: string): void {
    if (options.isLocked?.()) return
    const previous = urlPrefix.value
    const current = address.get()
    urlPrefix.value = prefix
    address.set(
      prefix ? urlSuffix(current, prefix, previous) : joinTargetUrl(previous, current) || current,
    )
    options.onChange?.()
  }

  return { urlPrefix, effectiveUrl, selectUrlPrefix }
}
