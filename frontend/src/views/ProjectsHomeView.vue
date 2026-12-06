<script setup lang="ts">
/**
 * 首页展示（/projects，根路径 / 默认重定向至此）：
 * - 融合 savetoshelf.com 的极简留白、居中单焦点与平铺区块节奏，以及「手绘墨线极简风」视觉语言：
 *   米白纸张底面 #FCFBF9、粗细起伏手绘黑墨线 #0A0A0A、唯一亮蓝强调色 #1E90FF、完全扁平零阴影零渐变；
 * - 配备独立竖直滚动条、顶部极简吸附导航、2px 扁平阅读进度线、逐笔描边内联 SVG 简笔插画，
 *   以及基于 IntersectionObserver 的卡片竖直跳跃加载（v-jump-in）。
 */
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import {
  AlertCircle,
  ArrowRight,
  ArrowUp,
  CheckCircle2,
  Clock,
  FileCode2,
  FolderSearch,
  HelpCircle,
  Loader2,
  RefreshCw,
  Search,
  Trash2,
  XCircle,
} from 'lucide-vue-next'
import BounceText from '@/components/BounceText.vue'
import LazyStatusSvg from '@/components/LazyStatusSvg.vue'
import CodeInteractiveHero from '@/components/projects/CodeInteractiveHero.vue'
import InkSketchIllustrations from '@/components/projects/InkSketchIllustrations.vue'
import ProjectImportModal from '@/components/projects/ProjectImportModal.vue'
import { describeError } from '@/api/client'
import {
  deleteProject,
  listProjectOverviews,
  TEST_CATEGORIES,
  type ProjectCardOverview,
} from '@/api/workbench'
import { formatRelative } from '@/lib/format'
import { vJumpIn } from '@/directives/scrollReveal'
import { useOptionalAppResourcesStore } from '@/stores/appResources'
import { useToastStore } from '@/stores/toasts'

const appResources = useOptionalAppResourcesStore()

type SketchIconName =
  | 'cap-catalog'
  | 'cap-debug'
  | 'cap-realtime'
  | 'cap-smart'
  | 'cap-model'
  | 'cap-accept'

interface ShowcaseCapability {
  id: string
  index: string
  title: string
  subtitle: string
  description: string
  tags: string[]
  actionLabel: string
  sketch: SketchIconName
  route?: string
  importMode?: 'openapi' | 'source'
  scrollTo?: string
}

interface UsageStep {
  num: string
  title: string
  summary: string
  snippet: string
  note: string
}

const SECTION_NAV = [
  { id: 'sec-hero', num: '01', label: '概览' },
  { id: 'sec-capabilities', num: '02', label: '核心能力' },
  { id: 'sec-workflow', num: '03', label: '使用流程' },
  { id: 'sec-categories', num: '04', label: '十类验收' },
  { id: 'sec-workspaces', num: '05', label: '项目工作台' },
] as const

const CAPABILITY_CARDS: ShowcaseCapability[] = [
  {
    id: 'catalog',
    index: '01',
    title: '统一接口目录与源码 AST 提取',
    subtitle: 'OpenAPI / Swagger · 本地源码扫描',
    description:
      '支持导入 OpenAPI 3.x / Swagger 2.0（JSON & YAML）或直接选择本机后端源码目录提取 FastAPI / Flask / Spring / Express 路由候选；一键预览新增接口并归并至项目接口目录。',
    tags: ['OpenAPI 3.x', 'AST 扫描', '多服务目录'],
    actionLabel: '立即导入接口',
    sketch: 'cap-catalog',
    importMode: 'openapi',
  },
  {
    id: 'hoppscotch',
    index: '02',
    title: '单点调试与多步骤业务变量链',
    subtitle: 'Hoppscotch 风格 · 状态化编排',
    description:
      '围绕同一接口目录完成参数、请求体、鉴权引用、5 类确定性断言与 JSON Pointer 变量提取；在业务场景中清晰呈现登录提取 Token、搜索提取 ID 并传递给详情接口的完整依赖链。',
    tags: ['HTTP / SSE', 'JSON Pointer', '{{var}} 链'],
    actionLabel: '打开接口测试',
    sketch: 'cap-debug',
    route: '/request',
  },
  {
    id: 'realtime',
    index: '03',
    title: '实时测试（WebSocket & SSE）',
    subtitle: '双向帧收发 · 预设调度 · 多轮套件',
    description:
      '面向实时流式与双向连接场景，支持 WebSocket 握手子协议、定时预设消息发送、文本/二进制逐帧时间线审计、字节与时长硬上限防护，以及 Agent 多轮实时套件与断言持久化。',
    tags: ['WebSocket', 'WHATWG SSE', '后台保活'],
    actionLabel: '进入实时测试',
    sketch: 'cap-realtime',
    route: '/long-connection',
  },
  {
    id: 'intelligent',
    index: '04',
    title: '多 URL 工作台与主/子 Agent 协同',
    subtitle: '多节点勾选 · 鉴权协商 · 自动复测闭环',
    description:
      '导入接口文档或扫描本机项目源码后，勾选目标 URL 与待测接口，由主 Agent 负责规划、询问测试账号/JWT 与写入权限，并调度子 Agent 生成去重用例与执行测试，遇到可修复失败自动复测并在行内实时展示进度。',
    tags: ['主/子 Agent 协同', 'JWT 自动协商', '项目级持久化配置'],
    actionLabel: '进入项目工作台',
    sketch: 'cap-smart',
    route: '/workbench',
  },
  {
    id: 'model-testing',
    index: '05',
    title: '大模型多协议能力与模态探测',
    subtitle: 'OpenAI · Anthropic · Gemini 兼容',
    description:
      '一键发现供应方可用模型清单并并发探测流式首字延迟（TTFT）、工具调用、结构化 JSON 输出与多模态输入输出能力，生成持久化能力矩阵且全程零明文密钥落盘。',
    tags: ['TTFT 量化', 'Tool Call', '零明文落盘'],
    actionLabel: '前往大模型测试',
    sketch: 'cap-model',
    route: '/model-testing',
  },
  {
    id: 'acceptance',
    index: '06',
    title: '双引擎驱动与十类自动验收',
    subtitle: 'Native HTTPX · Postman CLI · MCP',
    description:
      '原生毫秒级 httpx 驱动与 Postman CLI 隔离沙箱自由切换，开放标准 stdio MCP 协议；后端独立冻结计划快照并按原始断言证据确定性裁定通过/不通过/证据不足，支持随时一键复跑。',
    tags: ['Native / Postman', 'stdio MCP', '确定性裁定'],
    actionLabel: '查看十类验收',
    sketch: 'cap-accept',
    scrollTo: 'sec-categories',
  },
]

const USAGE_STEPS: UsageStep[] = [
  {
    num: '01',
    title: '导入契约或扫描源码',
    summary:
      '上传 OpenAPI / Swagger 文档，或通过本机目录选择器只读扫描后端项目生成接口目录，预览解析结果后一键导入。',
    snippet: 'import/openapi/preview -> endpoints(+12) -> commit',
    note: '内置完整 CRM 双后端示例（Java + Python），可一键载入体验',
  },
  {
    num: '02',
    title: '勾选目标 URL 与接口范围',
    summary:
      '在项目工作台勾选同服务多节点或跨服务目标 URL 及待测接口，允许写入、测试账号等配置按项目自动持久化保存。',
    snippet: 'targets(Java:8081, RAG:8002) -> select endpoints -> config saved',
    note: '支持随时增删接口文档与一键展开/收起服务下全部用例',
  },
  {
    num: '03',
    title: '主/子 Agent 协同规划与执行',
    summary:
      '点击右侧 Agent 快捷按钮填充测试指令（可按需临时调整每接口用例数）并发送；主 Agent 协商 JWT 测试账号与写权限，子 Agent 生成去重用例并逐接口实时回传进度，失败自动诊断复测。',
    snippet: 'Plan -> Auth/JWT & Write Guard -> Sub-Agent Cases -> Execute & Retry Loop',
    note: '偏好对话会自动记入全局唯一记忆，可在系统设置中随时查看与编辑',
  },
  {
    num: '04',
    title: '下钻原始证据与报告复盘',
    summary:
      '查看后端确定性计算的三态裁定与「目标 × 接口」可视化统计图表，点击任意失败用例弹窗下钻断言实际值或一键让 Agent 解释，导出脱敏报告。',
    snippet: 'verdict: PASSED | FAILED | INSUFFICIENT_EVIDENCE -> report.md',
    note: '支持随时追加新文档归并到当前项目继续测试',
  },
]

const router = useRouter()
const toasts = useToastStore()

const scrollRootRef = ref<HTMLElement | null>(null)
const scrollProgress = ref(0)
const isNavCompact = ref(false)
const activeSectionId = ref<string>('sec-hero')

const loading = ref(false)
const loadError = ref('')
const projects = ref<ProjectCardOverview[]>([])
const keyword = ref('')
const verdictFilter = ref<'all' | 'passed' | 'failed' | 'insufficient_evidence' | 'needs_review'>('all')

const importModalOpen = ref(false)
const importModalMode = ref<'openapi' | 'source'>('openapi')
const importTargetProjectId = ref<string | null>(null)
const deletingId = ref<string | null>(null)

const HOME_PROJECT_LIMIT = 6

const totalEndpoints = computed(() =>
  projects.value.reduce((acc, item) => acc + item.endpoint_count, 0),
)
const totalCases = computed(() =>
  projects.value.reduce((acc, item) => acc + item.cases_count + item.scenarios_count, 0),
)
const passedCount = computed(() =>
  projects.value.filter(item => item.last_acceptance_verdict === 'passed').length,
)

const filteredProjects = computed(() => {
  const q = keyword.value.trim().toLowerCase()
  return projects.value.filter(item => {
    if (
      q &&
      !item.name.toLowerCase().includes(q) &&
      !item.description.toLowerCase().includes(q) &&
      !item.latest_catalog_title.toLowerCase().includes(q)
    ) {
      return false
    }
    if (verdictFilter.value === 'all') return true
    if (verdictFilter.value === 'needs_review') {
      return item.needs_review_cases_count > 0 || item.pending_endpoints_count > 0
    }
    return item.last_acceptance_verdict === verdictFilter.value
  })
})

/** 首页工作台最多展示 6 个项目卡片，完整列表由「全部」按钮跳转至执行结果的项目列表页。 */
const visibleProjects = computed(() => filteredProjects.value.slice(0, HOME_PROJECT_LIMIT))
const hasMoreProjects = computed(() => filteredProjects.value.length > HOME_PROJECT_LIMIT)

function goAllProjectsHistory(): void {
  void router.push({ path: '/history', query: { tab: 'projects' } })
}

function verdictPresentation(verdict: ProjectCardOverview['last_acceptance_verdict']) {
  switch (verdict) {
    case 'passed':
      return { label: '验收通过', tone: 'verdict-passed', icon: CheckCircle2 }
    case 'failed':
      return { label: '验收不通过', tone: 'verdict-failed', icon: XCircle }
    case 'insufficient_evidence':
      return { label: '证据不足', tone: 'verdict-insufficient', icon: HelpCircle }
    case 'running':
      return { label: '验收运行中', tone: 'verdict-running', icon: Loader2 }
    default:
      return { label: '待验收', tone: 'verdict-idle', icon: Clock }
  }
}

function sourceLabel(type: string | null): string {
  if (type === 'openapi') return 'OpenAPI / Swagger'
  if (type === 'source_scan') return '源码扫描'
  if (type === 'merged') return '文档 + 源码'
  return '尚未导入目录'
}

function scrollToSection(sectionId: string): void {
  const container = scrollRootRef.value
  const target = container?.querySelector<HTMLElement>(`#${sectionId}`)
  if (!container || !target) return
  const offsetTop = Math.max(0, target.offsetTop - 76)
  if (typeof container.scrollTo === 'function') {
    container.scrollTo({ top: offsetTop, behavior: 'smooth' })
  } else {
    container.scrollTop = offsetTop
  }
}

let scrollRafId: number | null = null

/** 计算阅读进度与当前可视锚点段落，通过 requestAnimationFrame 合并高频滚动事件。 */
function syncScrollMetrics(): void {
  const container = scrollRootRef.value
  if (!container) return
  const maxScroll = Math.max(1, container.scrollHeight - container.clientHeight)
  scrollProgress.value = Math.min(100, Math.max(0, (container.scrollTop / maxScroll) * 100))
  isNavCompact.value = container.scrollTop > 36

  const anchorY = container.scrollTop + Math.min(240, container.clientHeight * 0.36)
  let current: string = SECTION_NAV[0].id
  for (const sec of SECTION_NAV) {
    const el = container.querySelector<HTMLElement>(`#${sec.id}`)
    if (el && el.offsetTop <= anchorY) {
      current = sec.id
    }
  }
  activeSectionId.value = current
}

function onContainerScroll(): void {
  if (typeof window === 'undefined' || typeof window.requestAnimationFrame !== 'function') {
    syncScrollMetrics()
    return
  }
  if (scrollRafId !== null) return
  scrollRafId = window.requestAnimationFrame(() => {
    scrollRafId = null
    syncScrollMetrics()
  })
}

function handleCapabilityAction(card: ShowcaseCapability): void {
  if (card.importMode) {
    openImport(card.importMode, null)
    return
  }
  if (card.scrollTo) {
    scrollToSection(card.scrollTo)
    return
  }
  if (card.route) {
    void router.push(card.route)
  }
}

async function fetchProjects(force = false): Promise<void> {
  if (!force && appResources?.projectOverviewsLoaded) {
    projects.value = [...appResources.projectOverviews]
  }
  loading.value = projects.value.length === 0
  loadError.value = ''
  try {
    if (appResources) {
      // 首页采取 SWR：有缓存时先瞬时呈现，同时后台刷新以同步最新测试结论与项目变动
      projects.value = await appResources.loadProjectOverviews({ force: true, limit: 100 })
    } else {
      const page = await listProjectOverviews(100, 0)
      projects.value = page.items
    }
  } catch (err) {
    if (projects.value.length === 0) loadError.value = describeError(err)
  } finally {
    loading.value = false
  }
}

function openImport(mode: 'openapi' | 'source', projectId: string | null = null): void {
  importModalMode.value = mode
  importTargetProjectId.value = projectId
  importModalOpen.value = true
}

function enterWorkbench(projectId: string): void {
  void router.push(`/projects/${encodeURIComponent(projectId)}`)
}

function onImported(payload: { projectId: string; version: number }): void {
  appResources?.invalidateProjectOverviews()
  enterWorkbench(payload.projectId)
}

async function onDeleteProject(proj: ProjectCardOverview): Promise<void> {
  if (deletingId.value) return
  if (
    typeof window !== 'undefined' &&
    !window.confirm(`确认删除项目「${proj.name}」及其所有接口目录、用例、场景与测试报告？`)
  ) {
    return
  }
  deletingId.value = proj.id
  try {
    await deleteProject(proj.id)
    projects.value = projects.value.filter(item => item.id !== proj.id)
    appResources?.removeProjectOverview(proj.id)
    toasts.push('success', `已删除项目「${proj.name}」`)
  } catch (err) {
    toasts.push('danger', '删除失败', describeError(err))
  } finally {
    deletingId.value = null
  }
}

onMounted(() => {
  void fetchProjects()
  syncScrollMetrics()
})

onBeforeUnmount(() => {
  if (scrollRafId !== null && typeof window !== 'undefined' && typeof window.cancelAnimationFrame === 'function') {
    window.cancelAnimationFrame(scrollRafId)
    scrollRafId = null
  }
  scrollProgress.value = 0
})
</script>

<template>
  <div
    ref="scrollRootRef"
    class="showcase-home"
    data-scroll-container="true"
    @scroll.passive="onContainerScroll"
  >
    <!-- 顶部 2px 扁平亮蓝阅读进度线 -->
    <div class="scroll-progress-track" aria-hidden="true">
      <div class="scroll-progress-fill" :style="{ width: `${scrollProgress}%` }" />
    </div>

    <!-- 顶部悬浮极简墨线导览栏（参考 savetoshelf.com 滚动微收窄药丸导航） -->
    <header class="floating-nav-wrap">
      <nav
        class="floating-nav"
        :class="{ 'is-compact': isNavCompact }"
        aria-label="首页快捷导航"
      >
        <button type="button" class="nav-brand" @click="scrollToSection('sec-hero')">
          <span class="nav-brand-dot" aria-hidden="true" />
          <span class="nav-brand-name">
            <BounceText text="API-Agent" :base-delay="20" :step-ms="22" />
          </span>
        </button>

        <div class="nav-links">
          <button
            v-for="(item, idx) in SECTION_NAV.slice(1)"
            :key="item.id"
            type="button"
            class="nav-link text-jump-line"
            :class="{ 'is-active': activeSectionId === item.id }"
            :style="{ '--text-jump-delay': `${70 + idx * 45}ms` }"
            @click="scrollToSection(item.id)"
          >
            {{ item.label }}
          </button>
        </div>

        <button
          type="button"
          class="nav-cta"
          @click="openImport('openapi', null)"
        >
          <span>导入项目</span>
          <ArrowRight :size="13" />
        </button>
      </nav>
    </header>

    <!-- 右侧极简墨点章节锚点（仅宽屏显示） -->
    <nav class="section-rail" aria-label="首页章节进度">
      <button
        v-for="item in SECTION_NAV"
        :key="item.id"
        type="button"
        class="rail-dot-btn"
        :class="{ 'is-active': activeSectionId === item.id }"
        :aria-label="`跳转到 ${item.label}`"
        @click="scrollToSection(item.id)"
      >
        <span class="rail-dot-label">{{ item.label }}</span>
        <span class="rail-dot" aria-hidden="true" />
      </button>
    </nav>

    <div class="showcase-container">
      <!-- Screen 01: 居中单焦点手绘墨线 Hero -->
      <section id="sec-hero" class="showcase-screen hero-screen" v-jump-in="{ immediate: true }">
        <CodeInteractiveHero
          :project-count="projects.length"
          :endpoint-count="totalEndpoints"
          :case-count="totalCases"
          :passed-project-count="passedCount"
          @import-openapi="openImport('openapi', null)"
          @import-source="openImport('source', null)"
        />

        <div class="screen-connector">
          <button
            type="button"
            class="connector-trigger"
            aria-label="向下查看核心能力"
            @click="scrollToSection('sec-capabilities')"
          >
            <InkSketchIllustrations name="vertical-connector" />
            <span class="connector-label">继续向下探索</span>
          </button>
        </div>
      </section>

      <!-- Screen 02: 六大核心能力（居中标题 + 手绘墨线简笔 SVG 卡片） -->
      <section id="sec-capabilities" class="showcase-screen">
        <div class="screen-header" v-jump-in="{ delay: 0 }">
          <span class="screen-eyebrow">
            <BounceText text="01 · 核心能力" scroll-trigger :base-delay="0" :step-ms="20" />
          </span>
          <h2 class="screen-heading">
            <BounceText text="六大核心能力，覆盖 API 全生命周期测试" scroll-trigger wrap :base-delay="70" :step-ms="20" />
          </h2>
          <p class="screen-desc">
            围绕同一份接口目录串联手动调试、实时流连接、多 URL 项目工作台、大模型能力探测与十类自动验收。每项能力均可直接体验。
          </p>
        </div>

        <div class="capability-grid">
          <article
            v-for="(card, idx) in CAPABILITY_CARDS"
            :key="card.id"
            v-jump-in="{ delay: idx * 70 }"
            class="cap-card"
          >
            <div class="cap-card-top">
              <div class="cap-sketch-wrap">
                <InkSketchIllustrations :name="card.sketch" :size="40" />
              </div>
              <span class="cap-index">{{ card.index }}</span>
            </div>

            <div class="cap-card-body">
              <div class="cap-subtitle mono">{{ card.subtitle }}</div>
              <h3 class="cap-title">{{ card.title }}</h3>
              <p class="cap-desc">{{ card.description }}</p>
            </div>

            <div class="cap-tags">
              <span v-for="tag in card.tags" :key="tag" class="cap-tag mono">{{ tag }}</span>
            </div>

            <div class="cap-card-foot">
              <button
                type="button"
                class="cap-action-btn"
                @click="handleCapabilityAction(card)"
              >
                <span>{{ card.actionLabel }}</span>
                <ArrowRight :size="14" class="cap-action-arrow" />
              </button>
            </div>
          </article>
        </div>

        <div class="screen-connector" aria-hidden="true">
          <InkSketchIllustrations name="vertical-connector" />
        </div>
      </section>

      <!-- Screen 03: 四步使用流程（居中标题置于蓝色箭头下方，与 01/03/04 保持一致） -->
      <section id="sec-workflow" class="showcase-screen">
        <div class="screen-header" v-jump-in="{ delay: 0 }">
          <span class="screen-eyebrow">
            <BounceText text="02 · 使用流程" scroll-trigger :base-delay="0" :step-ms="20" />
          </span>
          <h2 class="screen-heading">
            <BounceText text="四步跑通从接口导入到可追溯验收" scroll-trigger wrap :base-delay="70" :step-ms="20" />
          </h2>
          <p class="screen-desc">
            既支持无模型纯确定性契约执行，也可由主/子 Agent 协同完成测试账号鉴权协商、去重用例生成、失败自动复测与证据解读。
          </p>
        </div>

        <div class="workflow-band" v-jump-in="{ delay: 40 }">
          <div class="workflow-lead">
            <div class="workflow-illustration">
              <InkSketchIllustrations name="step-clipboard" />
            </div>

            <p class="workflow-lead-note">
              支持一键载入内置 CRM 双后端示例（Java + Python + WebSocket），完整体验多服务协同测试闭环。
            </p>

            <button
              type="button"
              class="btn btn-primary workflow-start-btn"
              @click="openImport('openapi', null)"
            >
              <FileCode2 :size="15" />
              <span>载入示例契约开始</span>
              <ArrowRight :size="14" />
            </button>
          </div>

          <div class="workflow-steps">
            <article
              v-for="(step, idx) in USAGE_STEPS"
              :key="step.num"
              v-jump-in="{ delay: idx * 80 }"
              class="workflow-card"
            >
              <div class="wf-row">
                <span class="wf-circle">{{ step.num }}</span>
                <div class="wf-content">
                  <h3 class="wf-title">{{ step.title }}</h3>
                  <p class="wf-summary">{{ step.summary }}</p>
                  <div class="wf-code mono">{{ step.snippet }}</div>
                  <div class="wf-note">{{ step.note }}</div>
                </div>
              </div>
            </article>
          </div>
        </div>

        <div class="screen-connector" aria-hidden="true">
          <InkSketchIllustrations name="vertical-connector" />
        </div>
      </section>

      <!-- Screen 04: 十类自动验收与双边界说明 -->
      <section id="sec-categories" class="showcase-screen">
        <div class="screen-header" v-jump-in="{ delay: 0 }">
          <span class="screen-eyebrow">
            <BounceText text="03 · 验收矩阵" scroll-trigger :base-delay="0" :step-ms="20" />
          </span>
          <h2 class="screen-heading">
            <BounceText text="十类测试进入验收，各自具备明确通过证据" scroll-trigger wrap :base-delay="70" :step-ms="20" />
          </h2>
          <p class="screen-desc">
            同一接口或业务场景可挂载多类测试标签；后端严格区分「通过」「不通过」与「证据不足」，绝不把缺失前提误判为通过。
          </p>
        </div>

        <div class="categories-grid">
          <div
            v-for="(cat, idx) in TEST_CATEGORIES"
            :key="cat.id"
            v-jump-in="{ delay: idx * 45 }"
            class="cat-showcase-card"
          >
            <span class="cat-code">{{ String(idx + 1).padStart(2, '0') }}</span>
            <div class="cat-body">
              <strong class="cat-name">{{ cat.label }}</strong>
              <p class="cat-evidence">{{ cat.evidence }}</p>
            </div>
          </div>
        </div>

        <div class="boundary-sheet" v-jump-in="{ delay: 100 }">
          <div class="boundary-col">
            <div class="boundary-kicker">AGENT // 智能辅助边界</div>
            <h3 class="boundary-title">生成草稿、对照补测与证据解读</h3>
            <p class="boundary-desc">
              补充测试数据组合、生成负向与边界用例草稿、在只读预算内提出对照补测方案，并严格引用真实证据 ID 解释失败原因。
            </p>
          </div>
          <div class="boundary-divider" aria-hidden="true" />
          <div class="boundary-col">
            <div class="boundary-kicker boundary-kicker-blue">SYSTEM // 确定性裁定边界</div>
            <h3 class="boundary-title">冻结快照、安全门禁与三态裁定</h3>
            <p class="boundary-desc">
              独立冻结当前测试范围与环境快照、强制校验目标域名与写操作许可、保存完整原始证据并确定性计算统计指标与最终结论。
            </p>
          </div>
        </div>

        <div class="screen-connector" aria-hidden="true">
          <InkSketchIllustrations name="vertical-connector" />
        </div>
      </section>

      <!-- Screen 05: 已导入项目工作台列表 -->
      <section id="sec-workspaces" class="showcase-screen workspaces-screen">
        <div class="screen-header" v-jump-in="{ delay: 0 }">
          <span class="screen-eyebrow">
            <BounceText text="04 · 项目工作台" scroll-trigger :base-delay="0" :step-ms="20" />
            <span>（{{ String(filteredProjects.length).padStart(2, '0') }}）</span>
          </span>
          <h2 class="screen-heading">
            <BounceText text="选择一个项目，进入测试工作台" scroll-trigger wrap :base-delay="70" :step-ms="22" />
          </h2>
          <p class="screen-desc">
            每个项目独立维护多服务接口目录、目标 URL、测试 Skill 与可追溯测试报告。
          </p>
        </div>

        <div class="workspace-toolbar" v-jump-in="{ delay: 40 }">
          <div class="search-wrap">
            <Search :size="15" class="search-icon" />
            <input
              v-model="keyword"
              class="input search-input"
              placeholder="筛选项目名称、描述或目录标题..."
              aria-label="筛选项目"
            />
          </div>

          <div class="filter-group" role="tablist" aria-label="按验收状态筛选">
            <button
              v-for="item in ([
                ['all', '全部'],
                ['passed', '通过'],
                ['failed', '不通过'],
                ['insufficient_evidence', '证据不足'],
                ['needs_review', '待复核'],
              ] as const)"
              :key="item[0]"
              type="button"
              role="tab"
              :aria-selected="verdictFilter === item[0]"
              class="filter-chip"
              :class="{ 'is-active': verdictFilter === item[0] }"
              @click="verdictFilter = item[0]"
            >
              {{ item[1] }}
            </button>
          </div>

          <div class="toolbar-actions">
            <button
              type="button"
              class="btn btn-sm"
              :disabled="loading"
              @click="fetchProjects(true)"
            >
              <RefreshCw :size="13" :class="{ spinning: loading }" />
              <span>刷新</span>
            </button>
            <button
              type="button"
              class="btn btn-sm workspace-all-btn"
              data-testid="btn-view-all-projects"
              title="前往执行结果查看全部项目列表"
              @click="goAllProjectsHistory"
            >
              <span>全部</span>
              <ArrowRight :size="13" />
            </button>
          </div>
        </div>

        <div v-if="loadError" class="error-banner">
          <AlertCircle :size="15" />
          <span>加载项目列表失败：{{ loadError }}</span>
        </div>

        <div v-else-if="loading && projects.length === 0" class="loading-grid">
          <div v-for="n in 3" :key="n" class="skeleton-card" />
        </div>

        <div v-else-if="filteredProjects.length === 0" class="empty-stage" v-jump-in="{ delay: 60 }">
          <InkSketchIllustrations name="empty-sketch" />
          <h3 class="empty-title">
            {{ projects.length === 0 ? '还没有导入任何 API 项目' : '没有匹配当前筛选条件的项目' }}
          </h3>
          <p class="empty-desc">
            {{
              projects.length === 0
                ? '先导入一份 OpenAPI / Swagger 文档（内置 CRM 示例可一键体验），或直接选择本机后端源码目录提取接口目录。'
                : '试试清空搜索关键词或切换验收状态筛选条件。'
            }}
          </p>
          <div v-if="projects.length === 0" class="empty-actions">
            <button type="button" class="btn btn-primary" @click="openImport('openapi', null)">
              <FileCode2 :size="14" />
              <span>导入接口文档</span>
            </button>
            <button type="button" class="btn" @click="openImport('source', null)">
              <FolderSearch :size="14" />
              <span>从项目路径提取</span>
            </button>
          </div>
        </div>

        <div v-else class="workspace-cards-wrap">
          <div class="project-cards-grid">
            <article
              v-for="(proj, idx) in visibleProjects"
              :key="proj.id"
              v-jump-in="{ delay: idx * 60 }"
              class="project-card"
              tabindex="0"
              role="button"
              :aria-label="`进入项目 ${proj.name} 的测试工作台`"
              @click="enterWorkbench(proj.id)"
              @keydown.enter="enterWorkbench(proj.id)"
            >
            <div class="card-head">
              <div class="card-identity">
                <div class="card-badge mono">{{ proj.name.slice(0, 2).toUpperCase() }}</div>
                <div class="card-titles">
                  <h3 class="card-name truncate">{{ proj.name }}</h3>
                  <span class="card-source mono">{{ sourceLabel(proj.latest_source_type) }}</span>
                </div>
              </div>

              <span class="verdict-pill" :class="verdictPresentation(proj.last_acceptance_verdict).tone">
                <LazyStatusSvg
                  v-if="proj.last_acceptance_verdict === 'running'"
                  variant="running"
                  :size="13"
                />
                <component
                  :is="verdictPresentation(proj.last_acceptance_verdict).icon"
                  v-else
                  :size="12"
                />
                <span>{{ verdictPresentation(proj.last_acceptance_verdict).label }}</span>
              </span>
            </div>

            <p class="card-desc">
              {{ proj.description || proj.latest_catalog_title || '点击进入该项目的接口调试与自动验收工作台。' }}
            </p>

            <div class="card-metrics">
              <div class="metric-box">
                <span class="metric-label">接口数</span>
                <strong class="metric-val mono">{{ proj.endpoint_count }}</strong>
              </div>
              <div class="metric-box">
                <span class="metric-label">目标 URL</span>
                <strong class="metric-val mono">
                  {{ proj.target_urls_count ?? proj.environments_count }}
                </strong>
              </div>
              <div class="metric-box">
                <span class="metric-label">用例 / 场景</span>
                <strong class="metric-val mono">{{ proj.cases_count }} / {{ proj.scenarios_count }}</strong>
              </div>
            </div>

            <div
              v-if="proj.pending_endpoints_count > 0 || proj.needs_review_cases_count > 0"
              class="card-review-strip"
            >
              <AlertCircle :size="12" />
              <span v-if="proj.pending_endpoints_count > 0">{{ proj.pending_endpoints_count }} 个接口待核对</span>
              <span v-if="proj.needs_review_cases_count > 0">{{ proj.needs_review_cases_count }} 条用例待复核</span>
            </div>

            <div class="card-foot">
              <span class="card-time">
                {{
                  proj.last_acceptance_at
                    ? `上次验收 ${formatRelative(proj.last_acceptance_at)}`
                    : proj.latest_imported_at
                      ? `导入于 ${formatRelative(proj.latest_imported_at)}`
                      : `创建于 ${formatRelative(proj.created_at)}`
                }}
              </span>

              <div class="card-actions" @click.stop>
                <button
                  type="button"
                  class="icon-action"
                  title="删除项目"
                  :aria-label="`删除项目 ${proj.name}`"
                  :disabled="deletingId === proj.id"
                  @click="onDeleteProject(proj)"
                >
                  <Trash2 :size="13" />
                </button>
                <button
                  type="button"
                  class="enter-btn"
                  @click="enterWorkbench(proj.id)"
                >
                  <span>工作台</span>
                  <ArrowRight :size="13" />
                </button>
              </div>
            </div>
          </article>
          </div>

          <div v-if="hasMoreProjects" class="workspace-more-bar">
            <span class="workspace-more-hint">
              当前展示前 {{ HOME_PROJECT_LIMIT }} 个项目（共 {{ filteredProjects.length }} 个）
            </span>
            <button
              type="button"
              class="btn btn-sm workspace-all-btn"
              data-testid="btn-view-more-projects"
              @click="goAllProjectsHistory"
            >
              <span>查看全部项目</span>
              <ArrowRight :size="13" />
            </button>
          </div>
        </div>
      </section>

      <!-- Closing Banner（参考 savetoshelf.com 底部单一强调色扁平收尾模块） -->
      <section class="closing-cta-band" v-jump-in="{ delay: 40 }">
        <span class="closing-kicker">
          <BounceText text="READY TO VERIFY" scroll-trigger :base-delay="0" :step-ms="22" />
        </span>
        <h2 class="closing-heading">
          <BounceText text="把每一次接口变更，都落成可复跑的验收证据" scroll-trigger wrap :base-delay="80" :step-ms="20" />
        </h2>
        <p class="closing-desc">
          本地优先运行，零明文密钥落盘。现在导入你的第一份接口文档，或直接载入内置 CRM 示例体验完整验收闭环。
        </p>
        <div class="closing-actions">
          <button
            type="button"
            class="closing-btn closing-btn-paper"
            @click="openImport('openapi', null)"
          >
            <FileCode2 :size="15" />
            <span>立即导入接口文档</span>
            <ArrowRight :size="14" />
          </button>
          <button
            type="button"
            class="closing-btn closing-btn-outline"
            @click="openImport('source', null)"
          >
            <FolderSearch :size="15" />
            <span>从项目路径提取</span>
          </button>
        </div>
      </section>

      <!-- 极简单行页脚 -->
      <footer class="showcase-footer">
        <span class="footer-brand">API-Agent · 手绘墨线极简 API 测试与自动验收工作台</span>
        <button type="button" class="back-top-btn" @click="scrollToSection('sec-hero')">
          <span>回到顶部</span>
          <ArrowUp :size="13" />
        </button>
      </footer>
    </div>

    <ProjectImportModal
      v-model:open="importModalOpen"
      :mode="importModalMode"
      :projects="projects"
      :fixed-project-id="importTargetProjectId"
      @imported="onImported"
    />
  </div>
</template>

<style scoped>
/* 独立竖直滚动容器 + 扁平手绘风格竖直滚动条 */
.showcase-home {
  position: relative;
  height: 100%;
  min-height: 0;
  overflow-y: scroll;
  overflow-x: hidden;
  scroll-behavior: smooth;
  scrollbar-gutter: stable;
  scrollbar-width: thin;
  scrollbar-color: var(--ink-stroke) var(--bg-rail);
  background: var(--bg-canvas);
}

.showcase-home::-webkit-scrollbar {
  width: 9px;
}

.showcase-home::-webkit-scrollbar-track {
  background: var(--bg-rail);
  border-left: 1px solid var(--border-subtle);
}

.showcase-home::-webkit-scrollbar-thumb {
  background: var(--ink-stroke);
  border-radius: 999px;
  border: 2px solid var(--bg-rail);
}

.showcase-home::-webkit-scrollbar-thumb:hover {
  background: var(--ink-blue);
}

/* 顶部 2px 扁平阅读进度条（无阴影无发光） */
.scroll-progress-track {
  position: sticky;
  top: 0;
  left: 0;
  right: 0;
  z-index: 30;
  height: 2.5px;
  background: var(--border-subtle);
  pointer-events: none;
}

.scroll-progress-fill {
  height: 100%;
  background: var(--ink-blue);
  transition: width 90ms linear;
}

/* 顶部悬浮极简墨线导览栏（不透明纸面承托避免滚动内容从顶部缝隙透出） */
.floating-nav-wrap {
  position: sticky;
  top: 2px;
  z-index: 26;
  padding: 10px 24px 6px;
  background: var(--bg-canvas);
}

.floating-nav {
  pointer-events: auto;
  max-width: 980px;
  margin: 0 auto;
  padding: 8px 10px 8px 16px;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 14px;
  background: var(--bg-surface);
  border-style: solid;
  border-width: var(--ink-border-width);
  border-color: var(--ink-stroke);
  border-radius: var(--radius-ink-pill);
  transition: max-width 280ms var(--ease-out), padding 280ms var(--ease-out);
}

.floating-nav.is-compact {
  max-width: 780px;
  padding: 6px 8px 6px 14px;
}

.nav-brand {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  border: none;
  background: transparent;
  color: var(--text-primary);
  font-weight: 750;
  font-size: 14px;
  letter-spacing: -0.02em;
  cursor: pointer;
}

.nav-brand-dot {
  width: 9px;
  height: 9px;
  border-radius: 55% 45% 48% 52% / 48% 55% 45% 52%;
  background: var(--ink-blue);
  border: 1.5px solid var(--ink-stroke);
}

.nav-links {
  display: inline-flex;
  align-items: center;
  gap: 4px;
}

.nav-link {
  padding: 5px 11px;
  border: 1.5px solid transparent;
  border-radius: var(--radius-ink-pill);
  background: transparent;
  color: var(--text-secondary);
  font-size: 12.5px;
  font-weight: 600;
  cursor: pointer;
  transition: border-color 160ms ease, color 160ms ease, background 160ms ease;
}

.nav-link:hover {
  color: var(--text-primary);
  border-color: var(--border-subtle);
}

.nav-link.is-active {
  color: var(--text-primary);
  border-color: var(--ink-stroke);
  background: var(--bg-rail);
}

.nav-cta {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 6px 14px;
  border-style: solid;
  border-width: var(--ink-border-thin);
  border-color: var(--ink-stroke);
  border-radius: var(--radius-ink-pill);
  background: var(--action-fill);
  color: var(--text-on-accent);
  font-size: 12.5px;
  font-weight: 700;
  cursor: pointer;
  transition: background 160ms ease;
}

.nav-cta:hover {
  background: var(--action-fill-hover);
  animation: ink-jitter 260ms ease-in-out 1;
}

/* 右侧极简墨点章节指示器 */
.section-rail {
  position: fixed;
  right: 20px;
  top: 50%;
  transform: translateY(-50%);
  z-index: 20;
  display: flex;
  flex-direction: column;
  align-items: flex-end;
  gap: 10px;
}

.rail-dot-btn {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  padding: 3px 4px;
  border: none;
  background: transparent;
  color: var(--text-tertiary);
  cursor: pointer;
}

.rail-dot-label {
  padding: 2px 9px;
  border: 1.5px solid var(--ink-stroke);
  border-radius: var(--radius-ink-pill);
  background: var(--bg-surface);
  color: var(--text-primary);
  font-size: 11px;
  font-weight: 600;
  opacity: 0;
  transform: translateX(6px);
  pointer-events: none;
  transition: opacity 160ms ease, transform 160ms var(--ease-out);
  white-space: nowrap;
}

.rail-dot-btn:hover .rail-dot-label,
.rail-dot-btn:focus-visible .rail-dot-label {
  opacity: 1;
  transform: translateX(0);
}

.rail-dot {
  width: 8px;
  height: 8px;
  border-radius: 50%;
  border: 1.6px solid var(--ink-stroke);
  background: var(--bg-surface);
  transition: transform 180ms ease, background 180ms ease, border-color 180ms ease;
}

.rail-dot-btn.is-active .rail-dot {
  transform: scale(1.28);
  background: var(--ink-blue);
  border-color: var(--ink-stroke);
}

/* 居中留白主容器 */
.showcase-container {
  max-width: 1020px;
  margin: 0 auto;
  padding: 28px 28px 64px;
  display: flex;
  flex-direction: column;
}

.showcase-screen {
  display: flex;
  flex-direction: column;
  align-items: center;
  padding: 18px 0 8px;
}

.hero-screen {
  padding-top: 8px;
}

/* 屏幕间居中手绘引线 */
.screen-connector {
  margin: 34px 0 18px;
  display: flex;
  justify-content: center;
}

.connector-trigger {
  display: inline-flex;
  flex-direction: column;
  align-items: center;
  gap: 6px;
  border: none;
  background: transparent;
  color: var(--text-tertiary);
  cursor: pointer;
  transition: color 180ms ease;
}

.connector-trigger:hover {
  color: var(--text-primary);
}

.connector-label {
  font-family: var(--font-hand);
  font-size: 12.5px;
  letter-spacing: 0.03em;
}

/* 居中单焦点章节抬头 */
.screen-header {
  max-width: 660px;
  margin: 0 auto 38px;
  text-align: center;
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 10px;
}

.screen-eyebrow {
  display: inline-flex;
  align-items: center;
  padding: 3px 12px;
  border-style: solid;
  border-width: var(--ink-border-thin);
  border-color: var(--ink-stroke);
  border-radius: var(--radius-ink-pill);
  background: var(--bg-rail);
  color: var(--text-primary);
  font-family: var(--font-hand);
  font-size: 12.5px;
  font-weight: 700;
}

.screen-heading {
  margin: 0;
  font-family: var(--font-display);
  font-size: clamp(24px, 3vw, 34px);
  font-weight: 750;
  line-height: 1.24;
  letter-spacing: -0.025em;
  color: var(--text-primary);
}

.screen-desc {
  margin: 0;
  font-size: 14.5px;
  line-height: 1.75;
  color: var(--text-tertiary);
}

.left-heading,
.left-desc {
  text-align: left;
}

/* Screen 02: 六大核心能力扁平手绘墨线卡片 */
.capability-grid {
  width: 100%;
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 20px;
}

.cap-card {
  display: flex;
  flex-direction: column;
  gap: 14px;
  padding: 24px 22px 20px;
  background: var(--bg-surface);
  border-style: solid;
  border-width: var(--ink-border-width);
  border-color: var(--ink-stroke);
  border-radius: var(--radius-ink-lg);
  transition: transform 200ms var(--ease-out), border-color 180ms ease;
}

.cap-card:hover {
  transform: translateY(-3px);
  border-color: var(--ink-blue);
}

.cap-card:hover .cap-sketch-wrap {
  animation: ink-jitter 320ms ease-in-out 1;
}

.cap-card-top {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 10px;
}

.cap-sketch-wrap {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 48px;
  height: 48px;
  border-style: solid;
  border-width: var(--ink-border-thin);
  border-color: var(--border-subtle);
  border-radius: var(--radius-ink-md);
  background: var(--bg-rail);
}

.cap-index {
  font-family: var(--font-hand);
  font-size: 14px;
  font-weight: 700;
  color: var(--ink-blue);
}

.cap-card-body {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.cap-subtitle {
  font-size: 11px;
  color: var(--text-tertiary);
}

.cap-title {
  margin: 0;
  font-size: 16px;
  font-weight: 700;
  line-height: 1.38;
  color: var(--text-primary);
}

.cap-desc {
  margin: 0;
  font-size: 13px;
  line-height: 1.68;
  color: var(--text-secondary);
}

.cap-tags {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  margin-top: auto;
}

.cap-tag {
  padding: 2px 8px;
  border-style: solid;
  border-width: 1.2px;
  border-color: var(--border-subtle);
  border-radius: var(--radius-ink-pill);
  background: var(--bg-rail);
  color: var(--text-secondary);
  font-size: 10.5px;
}

.cap-card-foot {
  padding-top: 12px;
  border-top: 1.4px dashed var(--border-subtle);
}

.cap-action-btn {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 0;
  border: none;
  background: transparent;
  color: var(--text-primary);
  font-size: 13px;
  font-weight: 700;
  cursor: pointer;
  transition: color 160ms ease;
}

.cap-action-btn:hover {
  color: var(--accent);
}

.cap-action-btn:hover .cap-action-arrow {
  transform: translateX(4px);
}

.cap-action-arrow {
  transition: transform 200ms var(--ease-out);
}

/* Screen 03: savetoshelf.com 双栏浅纸面流程区 */
.workflow-band {
  width: 100%;
  display: grid;
  grid-template-columns: minmax(280px, 0.9fr) minmax(0, 1.15fr);
  gap: 36px;
  align-items: start;
  padding: 44px 38px;
  background: var(--bg-rail);
  border-style: solid;
  border-width: var(--ink-border-width);
  border-color: var(--ink-stroke);
  border-radius: var(--radius-ink-lg);
}

.workflow-lead {
  display: flex;
  flex-direction: column;
  align-items: center;
  text-align: center;
  gap: 16px;
  padding-top: 8px;
}

.workflow-lead-note {
  margin: 0;
  max-width: 280px;
  font-size: 13px;
  line-height: 1.65;
  color: var(--text-secondary);
}

.workflow-illustration {
  margin: 10px 0 6px;
  padding: 12px 16px;
  background: var(--bg-surface);
  border-style: solid;
  border-width: var(--ink-border-thin);
  border-color: var(--ink-stroke);
  border-radius: var(--radius-ink-md);
}

.workflow-start-btn {
  margin-top: 4px;
}

.workflow-steps {
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.workflow-card {
  padding: 18px 20px;
  background: var(--bg-surface);
  border-style: solid;
  border-width: var(--ink-border-width);
  border-color: var(--ink-stroke);
  border-radius: var(--radius-ink-md);
  transition: transform 180ms var(--ease-out), border-color 180ms ease;
}

.workflow-card:hover {
  transform: translateX(4px);
  border-color: var(--ink-blue);
}

.wf-row {
  display: flex;
  align-items: flex-start;
  gap: 14px;
}

.wf-circle {
  flex: none;
  width: 34px;
  height: 34px;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  border-style: solid;
  border-width: var(--ink-border-thin);
  border-color: var(--ink-stroke);
  border-radius: 52% 48% 55% 45% / 47% 53% 47% 53%;
  background: var(--bg-rail);
  color: var(--text-primary);
  font-family: var(--font-hand);
  font-size: 13.5px;
  font-weight: 700;
  transition: background 180ms ease, color 180ms ease;
}

.workflow-card:hover .wf-circle {
  background: var(--action-fill);
  color: var(--text-on-accent);
}

.wf-content {
  min-width: 0;
  flex: 1;
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.wf-title {
  margin: 0;
  font-size: 15px;
  font-weight: 700;
  color: var(--text-primary);
}

.wf-summary {
  margin: 0;
  font-size: 12.8px;
  line-height: 1.65;
  color: var(--text-secondary);
}

.wf-code {
  padding: 7px 10px;
  border: 1.3px solid var(--border-subtle);
  border-radius: var(--radius-ink-sm);
  background: var(--bg-rail);
  color: var(--text-primary);
  font-size: 11px;
  overflow-x: auto;
  white-space: nowrap;
}

.wf-note {
  font-family: var(--font-hand);
  font-size: 12px;
  color: var(--text-tertiary);
}

/* Screen 04: 十类验收矩阵与双边界表 */
.categories-grid {
  width: 100%;
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 14px;
}

.cat-showcase-card {
  display: flex;
  align-items: flex-start;
  gap: 14px;
  padding: 16px 18px;
  background: var(--bg-surface);
  border-style: solid;
  border-width: var(--ink-border-thin);
  border-color: var(--ink-stroke);
  border-radius: var(--radius-ink-md);
  transition: border-color 180ms ease, transform 180ms var(--ease-out);
}

.cat-showcase-card:hover {
  border-color: var(--ink-blue);
  transform: translateY(-2px);
}

.cat-code {
  flex: none;
  padding: 2px 8px;
  border: 1.4px solid var(--ink-stroke);
  border-radius: var(--radius-ink-pill);
  background: var(--bg-rail);
  color: var(--ink-blue);
  font-family: var(--font-hand);
  font-size: 12px;
  font-weight: 700;
}

.cat-body {
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.cat-name {
  font-size: 14px;
  font-weight: 700;
  color: var(--text-primary);
}

.cat-evidence {
  margin: 0;
  font-size: 12.5px;
  line-height: 1.6;
  color: var(--text-tertiary);
}

.boundary-sheet {
  width: 100%;
  margin-top: 22px;
  padding: 26px 28px;
  display: grid;
  grid-template-columns: minmax(0, 1fr) 2px minmax(0, 1fr);
  gap: 28px;
  align-items: stretch;
  background: var(--bg-rail);
  border-style: solid;
  border-width: var(--ink-border-width);
  border-color: var(--ink-stroke);
  border-radius: var(--radius-ink-lg);
}

.boundary-col {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.boundary-kicker {
  font-family: var(--font-mono);
  font-size: 11px;
  font-weight: 700;
  letter-spacing: 0.04em;
  color: var(--text-secondary);
}

.boundary-kicker-blue {
  color: var(--accent);
}

.boundary-title {
  margin: 0;
  font-size: 16px;
  font-weight: 700;
  color: var(--text-primary);
}

.boundary-desc {
  margin: 0;
  font-size: 13px;
  line-height: 1.7;
  color: var(--text-secondary);
}

.boundary-divider {
  border-left: 1.8px dashed var(--ink-stroke);
}

/* Screen 05: 项目工作台列表 */
.workspaces-screen {
  width: 100%;
}

.workspace-toolbar {
  width: 100%;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
  margin-bottom: 20px;
}

.toolbar-actions {
  display: inline-flex;
  align-items: center;
  gap: 8px;
}

.workspace-all-btn {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  border-color: var(--ink-stroke);
  font-weight: 600;
}

.workspace-all-btn:hover {
  border-color: var(--ink-blue);
  color: var(--ink-blue);
}

.workspace-cards-wrap {
  width: 100%;
  display: flex;
  flex-direction: column;
  gap: 16px;
}

.workspace-more-bar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
  padding: 12px 16px;
  background: var(--bg-surface);
  border-style: dashed;
  border-width: var(--ink-border-thin);
  border-color: var(--ink-stroke);
  border-radius: var(--radius-ink-md);
}

.workspace-more-hint {
  font-size: 12.5px;
  color: var(--text-secondary);
}

.search-wrap {
  position: relative;
  flex: 1 1 240px;
  max-width: 340px;
}

.search-icon {
  position: absolute;
  left: 12px;
  top: 50%;
  transform: translateY(-50%);
  color: var(--text-tertiary);
  pointer-events: none;
}

.search-input {
  padding-left: 34px;
}

.filter-group {
  display: inline-flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px;
}

.filter-chip {
  padding: 5px 12px;
  border-style: solid;
  border-width: var(--ink-border-thin);
  border-color: var(--border-subtle);
  border-radius: var(--radius-ink-pill);
  background: var(--bg-surface);
  color: var(--text-secondary);
  font-size: 12px;
  font-weight: 600;
  cursor: pointer;
  transition: border-color 160ms ease, background 160ms ease, color 160ms ease;
}

.filter-chip:hover {
  border-color: var(--ink-stroke);
  color: var(--text-primary);
}

.filter-chip.is-active {
  border-color: var(--ink-stroke);
  background: var(--action-fill);
  color: var(--text-on-accent);
  font-weight: 700;
}

.error-banner {
  width: 100%;
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 12px 16px;
  border: 1.8px solid var(--ink-stroke);
  border-radius: var(--radius-ink-md);
  background: var(--danger-soft);
  color: var(--danger);
  font-size: 13px;
}

.loading-grid {
  width: 100%;
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 18px;
}

.skeleton-card {
  height: 210px;
  border-style: solid;
  border-width: var(--ink-border-thin);
  border-color: var(--border-subtle);
  border-radius: var(--radius-ink-lg);
  background: var(--bg-rail);
}

.empty-stage {
  width: 100%;
  display: flex;
  flex-direction: column;
  align-items: center;
  text-align: center;
  gap: 12px;
  padding: 46px 24px;
  background: var(--bg-surface);
  border-style: dashed;
  border-width: 2px;
  border-color: var(--ink-stroke);
  border-radius: var(--radius-ink-lg);
}

.empty-title {
  margin: 0;
  font-size: 18px;
  font-weight: 700;
  color: var(--text-primary);
}

.empty-desc {
  margin: 0;
  max-width: 480px;
  font-size: 13.5px;
  line-height: 1.7;
  color: var(--text-tertiary);
}

.empty-actions {
  display: flex;
  gap: 12px;
  margin-top: 8px;
  flex-wrap: wrap;
  justify-content: center;
}

.project-cards-grid {
  width: 100%;
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(308px, 1fr));
  gap: 18px;
}

.project-card {
  display: flex;
  flex-direction: column;
  gap: 14px;
  padding: 20px 20px 16px;
  background: var(--bg-surface);
  border-style: solid;
  border-width: var(--ink-border-width);
  border-color: var(--ink-stroke);
  border-radius: var(--radius-ink-lg);
  cursor: pointer;
  transition: transform 180ms var(--ease-out), border-color 180ms ease;
}

.project-card:hover,
.project-card:focus-visible {
  border-color: var(--ink-blue);
  transform: translateY(-2px);
}

.project-card:focus-visible {
  outline: 2px solid var(--ink-blue);
  outline-offset: 2px;
}

.card-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 10px;
}

.card-identity {
  display: flex;
  align-items: center;
  gap: 11px;
  min-width: 0;
}

.card-badge {
  flex: none;
  width: 38px;
  height: 38px;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  border-style: solid;
  border-width: var(--ink-border-thin);
  border-color: var(--ink-stroke);
  border-radius: var(--radius-ink-md);
  background: var(--bg-rail);
  color: var(--text-primary);
  font-size: 12.5px;
  font-weight: 700;
}

.card-titles {
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.card-name {
  margin: 0;
  font-size: 15.5px;
  font-weight: 700;
  color: var(--text-primary);
}

.card-source {
  font-size: 11px;
  color: var(--text-tertiary);
}

.verdict-pill {
  flex: none;
  display: inline-flex;
  align-items: center;
  gap: 4px;
  padding: 3px 9px;
  border-style: solid;
  border-width: 1.4px;
  border-color: var(--ink-stroke);
  border-radius: var(--radius-ink-pill);
  background: var(--bg-rail);
  color: var(--text-primary);
  font-size: 11px;
  font-weight: 700;
}

.verdict-running {
  background: var(--action-fill);
  color: var(--text-on-accent);
}

.verdict-passed {
  background: var(--success-soft);
  color: var(--success);
  border-color: var(--success-border);
}

.verdict-failed {
  background: var(--danger-soft);
  color: var(--danger);
  border-color: var(--danger-border);
}

.verdict-insufficient {
  background: var(--warning-soft);
  color: var(--warning);
  border-color: var(--warning-border);
}

.card-desc {
  margin: 0;
  font-size: 13px;
  line-height: 1.62;
  color: var(--text-secondary);
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
  min-height: 42px;
}

.card-metrics {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 8px;
  padding: 10px;
  border-style: solid;
  border-width: var(--ink-border-thin);
  border-color: var(--border-subtle);
  border-radius: var(--radius-ink-md);
  background: var(--bg-rail);
}

.metric-box {
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.metric-label {
  font-size: 10.5px;
  color: var(--text-tertiary);
}

.metric-val {
  display: inline-flex;
  align-items: center;
  gap: 3px;
  font-size: 13px;
  font-weight: 700;
  color: var(--text-primary);
}

.inline-icon {
  color: var(--accent);
}

.card-review-strip {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
  padding: 6px 10px;
  border: 1.3px dashed var(--ink-stroke);
  border-radius: var(--radius-ink-sm);
  background: var(--warning-soft);
  color: var(--warning);
  font-size: 11.5px;
  font-weight: 600;
}

.card-foot {
  margin-top: auto;
  padding-top: 10px;
  border-top: 1.3px dashed var(--border-subtle);
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.card-time {
  font-size: 11.5px;
  color: var(--text-tertiary);
}

.card-actions {
  display: inline-flex;
  align-items: center;
  gap: 6px;
}

.icon-action {
  width: 30px;
  height: 30px;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  border: 1.4px solid transparent;
  border-radius: var(--radius-ink-sm);
  background: transparent;
  color: var(--text-tertiary);
  cursor: pointer;
}

.icon-action:hover {
  border-color: var(--danger-border);
  background: var(--danger-soft);
  color: var(--danger);
}

.enter-btn {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  height: 30px;
  padding: 0 11px;
  border-style: solid;
  border-width: var(--ink-border-thin);
  border-color: var(--ink-stroke);
  border-radius: var(--radius-ink-sm);
  background: var(--bg-rail);
  color: var(--text-primary);
  font-size: 12px;
  font-weight: 700;
  cursor: pointer;
  transition: background 160ms ease, color 160ms ease;
}

.enter-btn:hover {
  background: var(--action-fill);
  color: var(--text-on-accent);
  animation: ink-jitter 260ms ease-in-out 1;
}

/* Closing CTA Banner（唯一强调色 #1E90FF 扁平手绘收尾） */
.closing-cta-band {
  margin-top: 64px;
  padding: 46px 32px;
  display: flex;
  flex-direction: column;
  align-items: center;
  text-align: center;
  gap: 14px;
  background: var(--action-fill);
  color: var(--text-on-accent);
  border-style: solid;
  border-width: var(--ink-border-width);
  border-color: var(--ink-stroke);
  border-radius: var(--radius-ink-lg);
}

.closing-kicker {
  font-family: var(--font-hand);
  font-size: 13px;
  font-weight: 700;
  letter-spacing: 0.08em;
}

.closing-heading {
  margin: 0;
  max-width: 620px;
  font-family: var(--font-display);
  font-size: clamp(22px, 3vw, 32px);
  font-weight: 750;
  line-height: 1.24;
  letter-spacing: -0.02em;
}

.closing-desc {
  margin: 0;
  max-width: 520px;
  font-size: 14px;
  line-height: 1.7;
  opacity: 0.88;
}

.closing-actions {
  margin-top: 10px;
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 12px;
  flex-wrap: wrap;
}

.closing-btn {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  height: 42px;
  padding: 0 20px;
  border-style: solid;
  border-width: var(--ink-border-width);
  border-color: var(--ink-stroke);
  border-radius: var(--radius-ink-md);
  font-size: 13.5px;
  font-weight: 700;
  cursor: pointer;
  transition: transform 180ms var(--ease-out), background 160ms ease;
}

.closing-btn:hover {
  animation: ink-jitter 260ms ease-in-out 1;
}

.closing-btn-paper {
  background: var(--bg-surface);
  color: var(--text-primary);
}

.closing-btn-outline {
  background: transparent;
  color: var(--text-on-accent);
}

.closing-btn-outline:hover {
  background: color-mix(in srgb, var(--bg-surface) 22%, transparent);
}

/* 极简单行页脚 */
.showcase-footer {
  margin-top: 40px;
  padding-top: 20px;
  border-top: 1.6px solid var(--border-subtle);
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
}

.footer-brand {
  font-size: 12.5px;
  color: var(--text-tertiary);
}

.back-top-btn {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 5px 12px;
  border-style: solid;
  border-width: var(--ink-border-thin);
  border-color: var(--ink-stroke);
  border-radius: var(--radius-ink-pill);
  background: var(--bg-surface);
  color: var(--text-primary);
  font-size: 12px;
  font-weight: 600;
  cursor: pointer;
}

.back-top-btn:hover {
  background: var(--bg-rail);
}

@media (max-width: 1280px) {
  .section-rail {
    display: none;
  }
}

@media (max-width: 960px) {
  .capability-grid {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
  .workflow-band {
    grid-template-columns: 1fr;
    padding: 32px 24px;
  }
  .boundary-sheet {
    grid-template-columns: 1fr;
    gap: 18px;
  }
  .boundary-divider {
    border-left: none;
    border-top: 1.8px dashed var(--ink-stroke);
    height: 1px;
  }
}

@media (max-width: 720px) {
  .floating-nav-wrap {
    padding: 0 12px;
  }
  .nav-links {
    display: none;
  }
  .showcase-container {
    padding: 18px 16px 48px;
  }
  .capability-grid,
  .categories-grid,
  .loading-grid {
    grid-template-columns: 1fr;
  }
  .closing-cta-band {
    padding: 34px 20px;
  }
}
</style>
