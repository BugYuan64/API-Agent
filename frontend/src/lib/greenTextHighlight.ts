/**
 * 基于 CSS Custom Highlight API 的鼠标半径纯文字变绿引擎：
 * - 不拆分、不改写任何 DOM 文本节点（与 Vue 虚拟 DOM 完全兼容，零布局重排）；
 * - 通过 ::highlight(cursor-green-text) 仅改变半径内字符文字颜色，不产生任何绿色光圈或背景/按钮泛色；
 * - 利用视口采样 + 递归二分边界裁剪，即使在数万字符的 JSON/日志节点上也能保持亚毫秒级帧耗时。
 */

export const GREEN_TEXT_HIGHLIGHT_NAME = 'cursor-green-text'

const MAX_CANDIDATE_NODES = 48
const MAX_CHAR_CHECKS_PER_FRAME = 320
const PRUNE_LEAF_CHARS = 14
const MOVE_EPSILON_PX = 1.5

/** 跳过容器级外壳，避免对整页子树做无谓遍历。 */
const SKIP_SUBTREE_TAGS = new Set([
  'HTML',
  'BODY',
  'SCRIPT',
  'STYLE',
  'SVG',
  'NOSCRIPT',
  'TEXTAREA',
  'INPUT',
  'SELECT',
  'OPTION',
])

const RING_SAMPLE_OFFSETS: ReadonlyArray<readonly [number, number]> = [
  [0, 0],
  // 内圈 6 点（0.5R）
  [0.5, 0],
  [0.25, 0.433],
  [-0.25, 0.433],
  [-0.5, 0],
  [-0.25, -0.433],
  [0.25, -0.433],
  // 外圈 8 点（0.92R）
  [0.92, 0],
  [0.65, 0.65],
  [0, 0.92],
  [-0.65, 0.65],
  [-0.92, 0],
  [-0.65, -0.65],
  [0, -0.92],
  [0.65, -0.65],
]

export function supportsCustomHighlight(): boolean {
  return (
    typeof window !== 'undefined' &&
    typeof document !== 'undefined' &&
    typeof CSS !== 'undefined' &&
    'highlights' in CSS &&
    typeof Highlight !== 'undefined' &&
    typeof StaticRange !== 'undefined' &&
    typeof document.elementsFromPoint === 'function'
  )
}

function rectsIntersectBox(
  rect: DOMRect,
  minX: number,
  minY: number,
  maxX: number,
  maxY: number,
): boolean {
  if (rect.width === 0 && rect.height === 0) return false
  return rect.right >= minX && rect.left <= maxX && rect.bottom >= minY && rect.top <= maxY
}

function collectCandidateTextNodes(mx: number, my: number, radius: number): Text[] {
  const vw = window.innerWidth
  const vh = window.innerHeight
  const seenElements = new Set<Element>()
  const textNodes: Text[] = []
  const seenText = new Set<Text>()

  const pushTextNode = (node: Text): void => {
    if (seenText.has(node) || textNodes.length >= MAX_CANDIDATE_NODES) return
    if (!/\S/.test(node.data)) return
    seenText.add(node)
    textNodes.push(node)
  }

  for (const [ox, oy] of RING_SAMPLE_OFFSETS) {
    const px = mx + ox * radius
    const py = my + oy * radius
    if (px < 0 || py < 0 || px >= vw || py >= vh) continue
    const hits = document.elementsFromPoint(px, py)
    for (const el of hits) {
      if (seenElements.has(el) || SKIP_SUBTREE_TAGS.has(el.tagName)) continue
      seenElements.add(el)

      // 优先收集命中元素的直接文本子节点（覆盖 p / span / button / td / pre 等绝大多数场景）。
      for (let child = el.firstChild; child !== null; child = child.nextSibling) {
        if (child.nodeType === Node.TEXT_NODE) {
          pushTextNode(child as Text)
        }
      }
      if (textNodes.length >= MAX_CANDIDATE_NODES) return textNodes

      // 对局部紧凑元素（如 BounceText、卡片、按钮、标题行）补充向下遍历，避免单字 span 漏检。
      if (el.childElementCount > 0 && el.childElementCount <= 36) {
        const box = el.getBoundingClientRect()
        if (box.width <= radius * 7 && box.height <= radius * 7) {
          const walker = document.createTreeWalker(el, NodeFilter.SHOW_TEXT)
          let current = walker.nextNode()
          while (current !== null) {
            const parent = current.parentElement
            if (parent && !SKIP_SUBTREE_TAGS.has(parent.tagName)) {
              pushTextNode(current as Text)
              if (textNodes.length >= MAX_CANDIDATE_NODES) return textNodes
            }
            current = walker.nextNode()
          }
        }
      }
    }
  }
  return textNodes
}

/** 计算指定视口坐标与半径内的全部命中字符区间（合并连续字符为 StaticRange）。 */
export function computeGreenTextRanges(mx: number, my: number, radius: number): StaticRange[] {
  if (!supportsCustomHighlight() || radius <= 0) return []
  const candidates = collectCandidateTextNodes(mx, my, radius)
  if (!candidates.length) return []

  const minX = mx - radius
  const maxX = mx + radius
  const minY = my - radius
  const maxY = my + radius
  const rSq = radius * radius

  const measureRange = document.createRange()
  const ranges: StaticRange[] = []
  let charChecks = 0

  const scanLeaf = (node: Text, start: number, end: number): void => {
    const data = node.data
    let runStart = -1
    let runEnd = -1
    let i = start
    while (i < end && charChecks < MAX_CHAR_CHECKS_PER_FRAME) {
      const code = data.codePointAt(i) ?? 0
      const step = code > 0xffff ? 2 : 1
      const next = Math.min(i + step, end)

      // 空白字符仅在处于命中连续段内部时顺延，避免对纯空白额外测距。
      if (data[i] === '\n' || data[i] === '\r') {
        if (runStart !== -1) {
          ranges.push(
            new StaticRange({
              startContainer: node,
              startOffset: runStart,
              endContainer: node,
              endOffset: runEnd,
            }),
          )
          runStart = -1
          runEnd = -1
        }
        i = next
        continue
      }

      charChecks += 1
      measureRange.setStart(node, i)
      measureRange.setEnd(node, next)
      const rect = measureRange.getBoundingClientRect()
      const cx = rect.left + rect.width * 0.5
      const cy = rect.top + rect.height * 0.5
      const hit =
        (rect.width > 0 || rect.height > 0) &&
        (cx - mx) * (cx - mx) + (cy - my) * (cy - my) <= rSq

      if (hit) {
        if (runStart === -1) runStart = i
        runEnd = next
      } else if (runStart !== -1) {
        ranges.push(
          new StaticRange({
            startContainer: node,
            startOffset: runStart,
            endContainer: node,
            endOffset: runEnd,
          }),
        )
        runStart = -1
        runEnd = -1
      }
      i = next
    }
    if (runStart !== -1) {
      ranges.push(
        new StaticRange({
          startContainer: node,
          startOffset: runStart,
          endContainer: node,
          endOffset: runEnd,
        }),
      )
    }
  }

  const visitSlice = (node: Text, start: number, end: number): void => {
    if (start >= end || charChecks >= MAX_CHAR_CHECKS_PER_FRAME) return
    measureRange.setStart(node, start)
    measureRange.setEnd(node, end)
    if (!rectsIntersectBox(measureRange.getBoundingClientRect(), minX, minY, maxX, maxY)) {
      return
    }
    if (end - start <= PRUNE_LEAF_CHARS) {
      scanLeaf(node, start, end)
      return
    }
    let mid = (start + end) >> 1
    // 防止在 UTF-16 代理对中间切断。
    const code = node.data.charCodeAt(mid)
    if (code >= 0xdc00 && code <= 0xdfff && mid > start) {
      mid -= 1
    }
    if (mid <= start || mid >= end) {
      scanLeaf(node, start, end)
      return
    }
    visitSlice(node, start, mid)
    visitSlice(node, mid, end)
  }

  for (const node of candidates) {
    if (charChecks >= MAX_CHAR_CHECKS_PER_FRAME) break
    visitSlice(node, 0, node.data.length)
  }
  measureRange.detach?.()
  return ranges
}

export interface GreenTextHighlighter {
  /** 更新指针位置与生效半径（经 rAF 合并节流，移动距离过小时跳过重算）。 */
  update(mx: number, my: number, radius: number, force?: boolean): void
  /** 立即清空当前文字高亮并取消挂起的帧调度。 */
  clear(): void
}

export function createGreenTextHighlighter(): GreenTextHighlighter {
  let rafId: number | null = null
  let active = false
  let pendingX = -1000
  let pendingY = -1000
  let pendingRadius = 0
  let lastX = -1000
  let lastY = -1000
  let lastRadius = 0

  function applyNow(): void {
    rafId = null
    if (!supportsCustomHighlight() || pendingRadius <= 0) {
      clear()
      return
    }
    lastX = pendingX
    lastY = pendingY
    lastRadius = pendingRadius
    const ranges = computeGreenTextRanges(pendingX, pendingY, pendingRadius)
    if (ranges.length === 0) {
      if (active) {
        CSS.highlights.delete(GREEN_TEXT_HIGHLIGHT_NAME)
        active = false
      }
      return
    }
    CSS.highlights.set(GREEN_TEXT_HIGHLIGHT_NAME, new Highlight(...ranges))
    active = true
  }

  function update(mx: number, my: number, radius: number, force = false): void {
    if (!supportsCustomHighlight()) return
    if (
      !force &&
      Math.abs(mx - lastX) < MOVE_EPSILON_PX &&
      Math.abs(my - lastY) < MOVE_EPSILON_PX &&
      radius === lastRadius &&
      rafId === null
    ) {
      return
    }
    pendingX = mx
    pendingY = my
    pendingRadius = radius
    if (rafId === null) {
      rafId = window.requestAnimationFrame(applyNow)
    }
  }

  function clear(): void {
    if (rafId !== null) {
      window.cancelAnimationFrame(rafId)
      rafId = null
    }
    lastX = -1000
    lastY = -1000
    lastRadius = 0
    if (active && supportsCustomHighlight()) {
      CSS.highlights.delete(GREEN_TEXT_HIGHLIGHT_NAME)
    }
    active = false
  }

  return { update, clear }
}
