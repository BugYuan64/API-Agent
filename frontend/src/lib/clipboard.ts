/**
 * 共享剪贴板复制工具。
 *
 * 职责：统一处理浏览器 `navigator.clipboard.writeText` 与非安全上下文下的临时 `<textarea>` 回退，
 * 避免多个组件重复维护相同复制逻辑。
 * 边界：当文本为空或两种通道均失败时返回 `false`，不向外抛出未捕获异常。
 */

/** 将文本复制到系统剪贴板；返回是否成功完成复制。 */
export async function copyTextToClipboard(text: string): Promise<boolean> {
  if (!text) return false
  try {
    if (navigator?.clipboard?.writeText) {
      await navigator.clipboard.writeText(text)
      return true
    }
  } catch {
    // 非安全上下文或权限受限时静默回退至临时 textarea。
  }
  if (typeof document === 'undefined') return false
  try {
    const area = document.createElement('textarea')
    area.value = text
    area.setAttribute('readonly', '')
    area.style.position = 'fixed'
    area.style.left = '-9999px'
    area.style.opacity = '0'
    document.body.appendChild(area)
    area.select()
    const ok = document.execCommand('copy')
    area.remove()
    return ok !== false
  } catch {
    return false
  }
}
