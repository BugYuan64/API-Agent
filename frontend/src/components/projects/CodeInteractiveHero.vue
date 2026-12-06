<script setup lang="ts">
/**
 * 首页第一屏（手绘墨线极简风 · 参考 savetoshelf.com 居中单焦点与大留白构图）：
 * - 米白色纸张底面、居中大标题配亮蓝 #1E90FF 手绘描边下划线、清晰双入口按钮；
 * - 底部展示可交互内联 SVG 手绘测试流图（4 个简笔手绘节点 + 逐笔描边连接线 + 实时项目计数）；
 * - 保留极轻量的 Canvas 纸面墨迹跟随层（静止零 CPU、严格遵守 motionSettings.pointerEffects 与 prefers-reduced-motion）。
 */
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { ArrowRight, FileCode2, FolderSearch } from 'lucide-vue-next'
import BounceText from '@/components/BounceText.vue'
import InkSketchIllustrations from './InkSketchIllustrations.vue'
import { useMotionSettings } from '@/lib/motionSettings'

const props = defineProps<{
  projectCount: number
  endpointCount: number
  caseCount: number
  passedProjectCount: number
}>()

const emit = defineEmits<{
  (event: 'import-openapi'): void
  (event: 'import-source'): void
}>()

const { settings: motion } = useMotionSettings()
const heroRef = ref<HTMLElement | null>(null)
const canvasRef = ref<HTMLCanvasElement | null>(null)
const activeNode = ref<number>(0)

const SKETCH_NODES = [
  {
    step: '01',
    title: '导入契约 / 源码',
    sub: 'OpenAPI · AST 扫描',
    caption: '解析 JSON / YAML 或静态扫描本机路由，导入前先预览新增、变更与待核对接口。',
  },
  {
    step: '02',
    title: '调试与变量链',
    sub: '试跑 · {{var}} 传递',
    caption: '同一接口目录下直接试跑单接口，或串联登录、搜索、详情等多步骤变量传递链。',
  },
  {
    step: '03',
    title: 'Agent 多轮补测',
    sub: '草稿 · 预算内对照',
    caption: '冻结首轮已批准计划，针对失败断言与边界缺口在只读预算内执行多轮对照验证。',
  },
  {
    step: '04',
    title: '十类验收报告',
    sub: '证据下钻 · 复跑回归',
    caption: '后端确定性裁定通过 / 不通过 / 证据不足，导出脱敏 Markdown 报告并支持新版本复跑。',
  },
] as const

interface InkDot {
  x: number
  y: number
  r: number
  alpha: number
  isBlue: boolean
}

let inkDots: InkDot[] = []
let rafId: number | null = null
let reducedMotionQuery: MediaQueryList | null = null
let resizeObserver: ResizeObserver | null = null
let canvasW = 0
let canvasH = 0
let inkColor = '#0a0a0a'
let blueColor = '#1e90ff'

function animationsAllowed(): boolean {
  if (!motion.pointerEffects) return false
  if (reducedMotionQuery?.matches) return false
  return true
}

function readCanvasColors(): void {
  if (typeof window === 'undefined') return
  const styles = window.getComputedStyle(document.documentElement)
  inkColor = styles.getPropertyValue('--text-primary').trim() || '#0a0a0a'
  blueColor = styles.getPropertyValue('--ink-blue').trim() || '#1e90ff'
}

function resizeCanvas(): void {
  const host = heroRef.value
  const canvas = canvasRef.value
  if (!host || !canvas) return
  const rect = host.getBoundingClientRect()
  if (rect.width <= 0 || rect.height <= 0) return
  canvasW = rect.width
  canvasH = rect.height
  const dpr = Math.min(window.devicePixelRatio || 1, 2)
  canvas.width = Math.round(canvasW * dpr)
  canvas.height = Math.round(canvasH * dpr)
  const ctx = canvas.getContext('2d')
  if (ctx) {
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0)
    ctx.clearRect(0, 0, canvasW, canvasH)
  }
}

function renderInkTrail(): void {
  rafId = null
  const canvas = canvasRef.value
  if (!canvas) return
  const ctx = canvas.getContext('2d')
  if (!ctx) return

  ctx.clearRect(0, 0, canvasW, canvasH)
  if (!animationsAllowed() || inkDots.length === 0) {
    inkDots = []
    return
  }

  for (let i = inkDots.length - 1; i >= 0; i -= 1) {
    const dot = inkDots[i]
    dot.alpha -= 0.022
    dot.r += dot.isBlue ? 0.8 : 0.08
    if (dot.alpha <= 0.01) {
      inkDots.splice(i, 1)
      continue
    }
    ctx.save()
    ctx.globalAlpha = dot.alpha
    if (dot.isBlue) {
      ctx.strokeStyle = blueColor
      ctx.lineWidth = 1.6
      ctx.setLineDash?.([4, 4])
      ctx.beginPath()
      ctx.arc(dot.x, dot.y, dot.r, 0, Math.PI * 2)
      ctx.stroke()
    } else {
      ctx.fillStyle = inkColor
      ctx.beginPath()
      ctx.arc(dot.x, dot.y, dot.r, 0, Math.PI * 2)
      ctx.fill()
    }
    ctx.restore()
  }

  if (inkDots.length > 0) {
    rafId = window.requestAnimationFrame(renderInkTrail)
  }
}

function scheduleRender(): void {
  if (rafId !== null) return
  rafId = window.requestAnimationFrame(renderInkTrail)
}

function onHeroPointerMove(event: PointerEvent): void {
  if (event.pointerType === 'touch' || !animationsAllowed()) return
  const host = heroRef.value
  if (!host) return
  const rect = host.getBoundingClientRect()
  const x = event.clientX - rect.left
  const y = event.clientY - rect.top
  if (inkDots.length < 24) {
    inkDots.push({ x, y, r: 1.4, alpha: 0.22, isBlue: false })
  }
  scheduleRender()
}

function onHeroPointerDown(event: PointerEvent): void {
  if (!animationsAllowed()) return
  const host = heroRef.value
  if (!host) return
  const rect = host.getBoundingClientRect()
  inkDots.push({
    x: event.clientX - rect.left,
    y: event.clientY - rect.top,
    r: 6,
    alpha: 0.45,
    isBlue: true,
  })
  scheduleRender()
}

const statsText = computed(() => [
  { label: '已建项目', value: props.projectCount },
  { label: '接口目录', value: props.endpointCount },
  { label: '用例与场景', value: props.caseCount },
  { label: '已通过项目', value: props.passedProjectCount },
])

let themeObserver: MutationObserver | null = null

watch(
  () => motion.pointerEffects,
  () => {
    if (!motion.pointerEffects) {
      inkDots = []
      renderInkTrail()
    }
  },
)

onMounted(() => {
  if (typeof window !== 'undefined' && typeof window.matchMedia === 'function') {
    reducedMotionQuery = window.matchMedia('(prefers-reduced-motion: reduce)')
  }
  readCanvasColors()
  resizeCanvas()
  if (typeof ResizeObserver !== 'undefined' && heroRef.value) {
    resizeObserver = new ResizeObserver(resizeCanvas)
    resizeObserver.observe(heroRef.value)
  }
  if (typeof MutationObserver !== 'undefined') {
    themeObserver = new MutationObserver(readCanvasColors)
    themeObserver.observe(document.documentElement, {
      attributes: true,
      attributeFilter: ['data-theme', 'style'],
    })
  }
})

onBeforeUnmount(() => {
  if (rafId !== null) window.cancelAnimationFrame(rafId)
  resizeObserver?.disconnect()
  themeObserver?.disconnect()
})
</script>

<template>
  <section
    ref="heroRef"
    class="code-hero"
    @pointermove="onHeroPointerMove"
    @pointerdown="onHeroPointerDown"
  >
    <canvas ref="canvasRef" class="code-hero-canvas" aria-hidden="true" />

    <div class="hero-inner">
      <!-- 顶部居中手绘徽标（参考 savetoshelf.com 极简留白构图） -->
      <div class="hero-pill">
        <InkSketchIllustrations name="sparkle" :size="15" />
        <span class="hero-pill-text">
          <BounceText text="以项目为单位的 API 测试与自动验收" :base-delay="20" :step-ms="16" wrap />
        </span>
      </div>

      <!-- 居中主标题 + 亮蓝 #1E90FF 手绘描边下划线 -->
      <h1 class="hero-headline">
        <span><BounceText text="让每个项目的 API，" :base-delay="70" :step-ms="24" wrap /></span>
        <span class="headline-row">
          <span><BounceText text="从导入到验收" :base-delay="260" :step-ms="26" wrap /></span>
          <span class="headline-mark">
            <span><BounceText text="一笔画清" :base-delay="420" :step-ms="32" /></span>
            <InkSketchIllustrations name="underline" class="headline-underline" />
          </span>
        </span>
      </h1>

      <p class="hero-subtitle text-jump-line" style="--text-jump-delay: 360ms">
        导入 OpenAPI 文档或扫描本机项目源码，围绕同一份接口目录完成单点试跑、业务变量链编排、Agent 多轮补测与十类自动验收。
      </p>

      <!-- 居中双入口手绘墨线按钮（唯一强调色 #1E90FF 用于首要操作） -->
      <div class="hero-actions text-jump-line" style="--text-jump-delay: 460ms">
        <button
          type="button"
          class="ink-cta ink-cta-primary"
          data-testid="btn-import-openapi"
          @click="emit('import-openapi')"
        >
          <FileCode2 :size="16" :stroke-width="2" />
          <span>导入接口文档</span>
          <ArrowRight :size="15" class="cta-arrow" />
        </button>

        <button
          type="button"
          class="ink-cta ink-cta-secondary"
          data-testid="btn-import-source"
          @click="emit('import-source')"
        >
          <FolderSearch :size="16" :stroke-width="2" />
          <span>从项目路径提取</span>
        </button>
      </div>

      <!-- 居中内联 SVG 手绘动效流程草图（每屏单一主体，干净留白） -->
      <div class="sketch-stage text-jump-line" style="--text-jump-delay: 540ms">
        <div class="sketch-stage-head">
          <span class="hand-note">sketch // 闭环脉络</span>
          <div class="mini-stats">
            <span v-for="stat in statsText" :key="stat.label" class="mini-stat">
              <span class="mini-stat-label">{{ stat.label }}</span>
              <strong class="mini-stat-val mono">{{ stat.value }}</strong>
            </span>
          </div>
        </div>

        <svg
          class="sketch-flow-svg"
          viewBox="0 0 820 146"
          fill="none"
          role="img"
          aria-label="API 测试与自动验收四步手绘流程图"
        >
          <!-- 节点间的手绘动效连线 -->
          <path
            class="flow-arrow flow-arrow-1"
            d="M188 68 C206 62 214 63 226 68 M219 61 L228 68.5 L218 74.5"
            stroke-width="2.1"
            stroke-linecap="round"
            stroke-linejoin="round"
          />
          <path
            class="flow-arrow flow-arrow-2"
            d="M398 68 C416 74 424 72 436 68 M429 61.5 L438 68 L428.5 74.5"
            stroke-width="2.1"
            stroke-linecap="round"
            stroke-linejoin="round"
          />
          <path
            class="flow-arrow flow-arrow-3 flow-arrow-blue"
            d="M608 68 C626 61 634 63 646 68 M639 61 L648 68.5 L638.5 74.5"
            stroke-width="2.3"
            stroke-linecap="round"
            stroke-linejoin="round"
          />

          <!-- 4 个手绘不规则框节点（可悬停/点击切换注解） -->
          <g
            v-for="(node, idx) in SKETCH_NODES"
            :key="node.step"
            class="sketch-node-group"
            :class="{ 'is-active': activeNode === idx }"
            tabindex="0"
            role="button"
            :aria-label="`${node.step} ${node.title}`"
            @mouseenter="activeNode = idx"
            @focus="activeNode = idx"
            @click="activeNode = idx"
          >
            <path
              class="sketch-box-path"
              :transform="`translate(${18 + idx * 210}, 20)`"
              d="M8 5 C54 2 116 3 162 6 C167 34 166 66 163 92 C112 96 54 95 6 91 C3 62 4 32 8 5 Z"
              stroke-width="2.2"
              stroke-linecap="round"
              stroke-linejoin="round"
            />
            <text
              :x="36 + idx * 210"
              y="46"
              class="svg-step-num"
            >{{ node.step }}</text>
            <text
              :x="36 + idx * 210"
              y="72"
              class="svg-node-title"
            >{{ node.title }}</text>
            <text
              :x="36 + idx * 210"
              y="94"
              class="svg-node-sub"
            >{{ node.sub }}</text>
          </g>
        </svg>

        <p class="sketch-caption">
          <span class="caption-badge mono">{{ SKETCH_NODES[activeNode].step }}</span>
          <span>{{ SKETCH_NODES[activeNode].caption }}</span>
        </p>
      </div>
    </div>
  </section>
</template>

<style scoped>
.code-hero {
  position: relative;
  width: 100%;
  padding: 58px 28px 46px;
  border-style: solid;
  border-width: var(--ink-border-width);
  border-color: var(--ink-stroke);
  border-radius: var(--radius-ink-lg);
  background: var(--bg-surface);
  overflow: hidden;
}

.code-hero-canvas {
  position: absolute;
  inset: 0;
  width: 100%;
  height: 100%;
  pointer-events: none;
  z-index: 0;
}

.hero-inner {
  position: relative;
  z-index: 1;
  max-width: 860px;
  margin: 0 auto;
  display: flex;
  flex-direction: column;
  align-items: center;
  text-align: center;
}

.hero-pill {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  padding: 6px 15px;
  border-style: solid;
  border-width: var(--ink-border-thin);
  border-color: var(--ink-stroke);
  border-radius: var(--radius-ink-pill);
  background: var(--bg-rail);
  color: var(--text-primary);
  font-size: 12.5px;
  font-weight: 600;
}

.hero-headline {
  margin: 24px 0 0;
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 6px;
  font-family: var(--font-display);
  font-size: clamp(30px, 4.8vw, 56px);
  font-weight: 750;
  line-height: 1.14;
  letter-spacing: -0.03em;
  color: var(--text-primary);
}

.headline-row {
  display: inline-flex;
  align-items: baseline;
  justify-content: center;
  flex-wrap: wrap;
  gap: 0 10px;
}

.headline-mark {
  position: relative;
  display: inline-flex;
  flex-direction: column;
  align-items: center;
}

.headline-underline {
  position: absolute;
  left: -4px;
  right: -4px;
  bottom: -10px;
  pointer-events: none;
}

.hero-subtitle {
  margin: 24px 0 0;
  max-width: 560px;
  font-size: 15.5px;
  line-height: 1.75;
  color: var(--text-tertiary);
}

.hero-actions {
  margin-top: 30px;
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 14px;
  flex-wrap: wrap;
}

.ink-cta {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 9px;
  height: 44px;
  padding: 0 22px;
  border-style: solid;
  border-width: var(--ink-border-width);
  border-color: var(--ink-stroke);
  border-radius: var(--radius-ink-md);
  font-size: 14px;
  font-weight: 650;
  cursor: pointer;
  transition: background 180ms ease, transform 180ms var(--ease-out);
}

.ink-cta:hover {
  animation: ink-jitter 280ms ease-in-out 1;
}

.ink-cta:active {
  transform: scale(0.97);
}

.ink-cta-primary {
  background: var(--action-fill);
  color: var(--text-on-accent);
}

.ink-cta-primary:hover {
  background: var(--action-fill-hover);
}

.ink-cta-primary:hover .cta-arrow {
  transform: translateX(4px);
}

.cta-arrow {
  transition: transform 220ms var(--ease-out);
}

.ink-cta-secondary {
  background: var(--bg-surface);
  color: var(--text-primary);
}

.ink-cta-secondary:hover {
  background: var(--bg-hover);
}

/* 居中内联 SVG 手绘流程图舞台 */
.sketch-stage {
  margin-top: 40px;
  width: 100%;
  padding: 18px 20px 16px;
  border-style: solid;
  border-width: var(--ink-border-thin);
  border-color: var(--border-subtle);
  border-radius: var(--radius-ink-lg);
  background: var(--bg-rail);
  text-align: left;
}

.sketch-stage-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
  margin-bottom: 6px;
}

.hand-note {
  font-family: var(--font-hand);
  font-size: 13px;
  color: var(--text-secondary);
}

.mini-stats {
  display: flex;
  align-items: center;
  gap: 14px;
  flex-wrap: wrap;
}

.mini-stat {
  display: inline-flex;
  align-items: baseline;
  gap: 5px;
  font-size: 11.5px;
}

.mini-stat-label {
  color: var(--text-tertiary);
}

.mini-stat-val {
  font-size: 13px;
  font-weight: 700;
  color: var(--text-primary);
}

.sketch-flow-svg {
  width: 100%;
  height: auto;
  display: block;
}

.flow-arrow {
  stroke: var(--text-primary);
  stroke-dasharray: 80;
  stroke-dashoffset: 80;
  animation: ink-stroke-draw 680ms cubic-bezier(0.22, 0.85, 0.3, 1) forwards;
}

.flow-arrow-1 { animation-delay: 260ms; }
.flow-arrow-2 { animation-delay: 460ms; }
.flow-arrow-3 {
  stroke: var(--ink-blue);
  animation-delay: 660ms;
}

.sketch-node-group {
  cursor: pointer;
  outline: none;
}

.sketch-box-path {
  fill: var(--bg-surface);
  stroke: var(--text-primary);
  transition: fill 180ms ease, stroke 180ms ease;
}

.sketch-node-group:hover .sketch-box-path,
.sketch-node-group:focus-visible .sketch-box-path,
.sketch-node-group.is-active .sketch-box-path {
  stroke: var(--ink-blue);
  fill: var(--accent-soft);
}

.svg-step-num {
  font-family: var(--font-hand);
  font-size: 13px;
  font-weight: 700;
  fill: var(--ink-blue);
}

.svg-node-title {
  font-family: var(--font-sans);
  font-size: 14.5px;
  font-weight: 700;
  fill: var(--text-primary);
}

.svg-node-sub {
  font-family: var(--font-mono);
  font-size: 10.5px;
  fill: var(--text-tertiary);
}

.sketch-caption {
  margin: 8px 0 0;
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 12.5px;
  color: var(--text-secondary);
  line-height: 1.55;
}

.caption-badge {
  flex: none;
  padding: 1px 7px;
  border-radius: var(--radius-ink-pill);
  border: 1.5px solid var(--ink-stroke);
  background: var(--action-fill);
  color: var(--text-on-accent);
  font-size: 11px;
  font-weight: 700;
}

@media (max-width: 720px) {
  .code-hero {
    padding: 36px 16px 28px;
  }
  .hero-actions {
    width: 100%;
  }
  .ink-cta {
    width: 100%;
  }
  .sketch-stage {
    padding: 12px;
  }
}

@media (prefers-reduced-motion: reduce) {
  .flow-arrow {
    stroke-dashoffset: 0 !important;
    animation: none !important;
  }
}
</style>
