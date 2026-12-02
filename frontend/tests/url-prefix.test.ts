/** 共享 `useUrlPrefix` 组合式函数行为回归：验证前缀切换、锁定守卫与回调联动。 */
import { describe, expect, test, vi } from 'vitest'
import { ref } from 'vue'
import { useUrlPrefix } from '@/composables/useUrlPrefix'

describe('useUrlPrefix composable', () => {
  test('joins prefix and editable suffix and switches prefixes cleanly', () => {
    const address = ref('http://127.0.0.1:8000/api/items')
    const onChange = vi.fn()
    const { urlPrefix, effectiveUrl, selectUrlPrefix } = useUrlPrefix(
      {
        get: () => address.value,
        set: (value) => {
          address.value = value
        },
      },
      { onChange },
    )

    expect(urlPrefix.value).toBe('')
    expect(effectiveUrl.value).toBe('http://127.0.0.1:8000/api/items')

    selectUrlPrefix('http://127.0.0.1:8000')
    expect(urlPrefix.value).toBe('http://127.0.0.1:8000')
    expect(address.value).toBe('/api/items')
    expect(effectiveUrl.value).toBe('http://127.0.0.1:8000/api/items')
    expect(onChange).toHaveBeenCalledTimes(1)

    selectUrlPrefix('')
    expect(urlPrefix.value).toBe('')
    expect(address.value).toBe('http://127.0.0.1:8000/api/items')
    expect(effectiveUrl.value).toBe('http://127.0.0.1:8000/api/items')
    expect(onChange).toHaveBeenCalledTimes(2)
  })

  test('ignores prefix changes while locked and supports initialPrefix', () => {
    const address = ref('/health')
    const locked = ref(true)
    const onChange = vi.fn()
    const { urlPrefix, effectiveUrl, selectUrlPrefix } = useUrlPrefix(
      {
        get: () => address.value,
        set: (value) => {
          address.value = value
        },
      },
      {
        initialPrefix: 'https://api.example.com',
        isLocked: () => locked.value,
        onChange,
      },
    )

    expect(effectiveUrl.value).toBe('https://api.example.com/health')

    selectUrlPrefix('http://localhost:8000')
    expect(urlPrefix.value).toBe('https://api.example.com')
    expect(address.value).toBe('/health')
    expect(onChange).not.toHaveBeenCalled()

    locked.value = false
    selectUrlPrefix('')
    expect(urlPrefix.value).toBe('')
    expect(address.value).toBe('https://api.example.com/health')
    expect(onChange).toHaveBeenCalledTimes(1)
  })
})
