/** 大模型测试工作台的纯函数、常量与类型定义：不依赖 Vue 响应式或网络请求。 */
import type {
  CapabilityResult,
  ModalityItem,
  ModelCategory,
  ModelProfile,
  ModelProtocol,
  ModelTestRunStatus,
  ModelTestSubCaseSnapshot,
  ProbeCheckName,
  ResolvedModelProtocol,
} from '@/api/types'
import type {
  AvailabilityFilter,
  InputModalityFilter,
  OutputModalityFilter,
  ToolFilter,
} from '@/stores/modelTestingWorkbench'

export type ModelProbeQueueState = 'queued' | 'probing'
export type ModelTestingLiveStage = 'idle' | 'executing' | 'cooling_down' | 'finished'

export interface ModelTestingFormState {
  baseUrl: string
  /** 仅驻留内存的临时 API Key，绝不写入任何持久存储。 */
  apiKey: string
  useSavedKey: boolean
  protocol: ModelProtocol
  timeoutSeconds: number
}

export interface ModelTestingStats {
  total: number
  available: number
  unavailable: number
  toolSupported: number
  multimodal: number
}

export interface ModelCategoryTab {
  key: 'all' | ModelCategory
  label: string
  count: number
}

export const UNTESTED_CAP: CapabilityResult = {
  status: 'untested',
  source: 'untested',
  latency_ms: null,
  ttft_ms: null,
  detail: null,
}

export const PROTOCOL_OPTIONS: { value: ModelProtocol; label: string }[] = [
  { value: 'auto', label: '自动识别（推荐）' },
  { value: 'openai', label: 'OpenAI 兼容' },
  { value: 'anthropic', label: 'Anthropic Messages' },
  { value: 'gemini', label: 'Gemini generateContent' },
]

export const PROTOCOL_LABELS: Record<ResolvedModelProtocol, string> = {
  openai: 'OpenAI 兼容',
  anthropic: 'Anthropic',
  gemini: 'Gemini',
}

export const VALID_PROTOCOLS: ReadonlySet<string> = new Set<ModelProtocol>([
  'auto',
  'openai',
  'anthropic',
  'gemini',
])

export const ALL_CHECK_NAMES: readonly ProbeCheckName[] = [
  'availability',
  'tool_calling',
  'input_modalities',
  'output_modalities',
  'streaming',
  'structured_output',
]

export const CATEGORY_LABELS: Record<ModelCategory, string> = {
  chat: '对话',
  reasoning: '推理',
  embedding: '向量嵌入',
  rerank: '重排',
  image: '图像',
  audio: '语音',
  video: '视频',
  moderation: '内容审核',
  unknown: '未知',
}

export const MODALITY_LABELS: Record<ModalityItem['modality'], string> = {
  text: '文本',
  image: '图像',
  audio: '音频',
  video: '视频',
  file: '文件',
  reasoning: '推理链',
  embedding: '向量',
  json: 'JSON',
}

export const CHECK_OPTIONS: { key: ProbeCheckName; label: string; hint: string }[] = [
  { key: 'availability', label: '模型可用性', hint: '最小开销验证对话、向量、重排、审核、图像或语音端点是否可用' },
  { key: 'tool_calling', label: '工具调用', hint: '声明函数工具并检测是否返回工具调用' },
  { key: 'input_modalities', label: '输入模态', hint: '包含文本与轻量 1×1 PNG 视觉输入探测' },
  { key: 'output_modalities', label: '输出模态', hint: '观测文本、推理链、图像、音频与向量等输出能力' },
  { key: 'streaming', label: '流式 SSE', hint: '验证流式事件输出并测量首字延迟（TTFT）' },
  { key: 'structured_output', label: '结构化输出', hint: '探测 json_schema / responseSchema 与 json_object 约束输出' },
]

export const AVAILABILITY_OPTIONS: { value: AvailabilityFilter; label: string }[] = [
  { value: 'all', label: '全部可用性' },
  { value: 'available', label: '实测可用' },
  { value: 'unavailable', label: '不可用 / 错误' },
  { value: 'unsupported', label: '暂不支持探测' },
  { value: 'untested', label: '尚未探测' },
]

export const TOOL_OPTIONS: { value: ToolFilter; label: string }[] = [
  { value: 'all', label: '全部工具能力' },
  { value: 'supported', label: '支持工具调用' },
  { value: 'partial', label: '仅接受参数' },
  { value: 'unsupported', label: '不支持工具' },
  { value: 'untested', label: '未测 / 仅元数据' },
]

export const INPUT_MODALITY_OPTIONS: { value: InputModalityFilter; label: string }[] = [
  { value: 'all', label: '全部输入模态' },
  { value: 'multimodal', label: '含多模态输入' },
  { value: 'image', label: '支持图像输入' },
  { value: 'image_probed', label: '实测支持图像' },
  { value: 'audio', label: '含音频输入' },
  { value: 'video', label: '含视频输入' },
  { value: 'text_only', label: '仅文本输入' },
]

export const OUTPUT_MODALITY_OPTIONS: { value: OutputModalityFilter; label: string }[] = [
  { value: 'all', label: '全部输出模态' },
  { value: 'reasoning', label: '支持推理链' },
  { value: 'text', label: '文本输出' },
  { value: 'image', label: '图像输出' },
  { value: 'audio', label: '音频输出' },
  { value: 'embedding', label: '向量输出' },
]

/** 读取能力探测结果，缺失时返回未测占位对象。 */
export function capOf(cap?: CapabilityResult | null): CapabilityResult {
  return cap ?? UNTESTED_CAP
}

/** 规范化目标地址的协议与主机端口（小写 origin），用于同源密钥复用校验。 */
export function normalizeOrigin(url: string | null | undefined): string {
  if (!url) return ''
  const trimmed = url.trim()
  if (!trimmed) return ''
  const withScheme = trimmed.includes('://')
    ? trimmed
    : `${/^(localhost|127\.|\[::1\])/i.test(trimmed) ? 'http' : 'https'}://${trimmed}`
  try {
    const parsed = new URL(withScheme)
    return `${parsed.protocol}//${parsed.host}`.toLowerCase()
  } catch {
    return ''
  }
}

/** 创建默认探测项勾选映射。 */
export function createDefaultChecks(): Record<ProbeCheckName, boolean> {
  return {
    availability: true,
    tool_calling: true,
    input_modalities: true,
    output_modalities: false,
    streaming: false,
    structured_output: false,
  }
}

/** 根据后端返回的探测项列表原地同步勾选状态。 */
export function applyChecksToMap(
  target: Record<ProbeCheckName, boolean>,
  list: readonly ProbeCheckName[] | readonly string[] | null | undefined,
): void {
  if (!list || !list.length) return
  const activeSet = new Set(list)
  for (const key of ALL_CHECK_NAMES) {
    target[key] = activeSet.has(key)
  }
}

/** 判断模态项是否具备可用迹象（实测支持、元数据声明或命名推断，排除实测不支持/错误）。 */
export function isModalityPositive(mod: ModalityItem): boolean {
  return mod.status === 'supported' || mod.status === 'inferred'
}

export function matchesAvailability(item: ModelProfile, filter: AvailabilityFilter): boolean {
  if (filter === 'all') return true
  if (filter === 'available') return item.availability.status === 'available'
  if (filter === 'unavailable') return ['unavailable', 'error'].includes(item.availability.status)
  if (filter === 'unsupported') return item.availability.status === 'unsupported'
  return item.availability.status === 'untested'
}

export function matchesTool(item: ModelProfile, filter: ToolFilter): boolean {
  if (filter === 'all') return true
  if (filter === 'supported') return item.tool_calling.status === 'supported'
  if (filter === 'partial') return item.tool_calling.status === 'partial'
  if (filter === 'unsupported') return ['unsupported', 'unavailable'].includes(item.tool_calling.status)
  return ['untested', 'inferred', 'unknown'].includes(item.tool_calling.status)
}

export function matchesInputModality(item: ModelProfile, filter: InputModalityFilter): boolean {
  if (filter === 'all') return true
  const positive = item.input_modalities.filter(isModalityPositive)
  if (filter === 'multimodal') return positive.some((mod) => mod.modality !== 'text')
  if (filter === 'image') return positive.some((mod) => mod.modality === 'image')
  if (filter === 'image_probed') {
    return item.input_modalities.some(
      (mod) => mod.modality === 'image' && mod.status === 'supported' && mod.source === 'probed',
    )
  }
  if (filter === 'audio') return positive.some((mod) => mod.modality === 'audio')
  if (filter === 'video') return positive.some((mod) => mod.modality === 'video')
  return positive.length > 0 && positive.every((mod) => mod.modality === 'text')
}

export function matchesOutputModality(item: ModelProfile, filter: OutputModalityFilter): boolean {
  if (filter === 'all') return true
  return item.output_modalities.some((mod) => mod.modality === filter && isModalityPositive(mod))
}

/** 统计当前模型列表的可用、不可用、工具调用与多模态概览数。 */
export function computeModelStats(models: readonly ModelProfile[]): ModelTestingStats {
  let available = 0
  let unavailable = 0
  let toolSupported = 0
  let multimodal = 0
  for (const m of models) {
    const avail = m.availability.status
    if (avail === 'available') available += 1
    else if (avail === 'unavailable' || avail === 'error') unavailable += 1
    if (m.tool_calling.status === 'supported') toolSupported += 1
    if (m.input_modalities.some((mod) => mod.modality !== 'text' && isModalityPositive(mod))) {
      multimodal += 1
    }
  }
  return { total: models.length, available, unavailable, toolSupported, multimodal }
}

/** 将新探测到的模型画像增量合并入现有列表，避免覆盖未重测项。 */
export function mergeModelProfiles(
  current: readonly ModelProfile[],
  updatedList: readonly ModelProfile[],
  options: { appendMissing?: boolean } = {},
): ModelProfile[] {
  if (!updatedList.length) return [...current]
  const byId = new Map(updatedList.map((item) => [item.id, item]))
  const existingIds = new Set<string>()
  const merged = current.map((existing) => {
    existingIds.add(existing.id)
    const fresh = byId.get(existing.id)
    if (!fresh) return existing
    const freshStream = capOf(fresh.streaming)
    const freshStruct = capOf(fresh.structured_output)
    return {
      ...existing,
      model_type: fresh.type_source === 'probed' ? fresh.model_type : existing.model_type,
      type_source: fresh.type_source === 'probed' ? fresh.type_source : existing.type_source,
      availability: fresh.availability.source !== 'untested' ? fresh.availability : existing.availability,
      tool_calling: fresh.tool_calling.source !== 'untested' ? fresh.tool_calling : existing.tool_calling,
      streaming: freshStream.source !== 'untested' ? freshStream : existing.streaming,
      structured_output: freshStruct.source !== 'untested' ? freshStruct : existing.structured_output,
      input_modalities: fresh.input_modalities.length ? fresh.input_modalities : existing.input_modalities,
      output_modalities: fresh.output_modalities.length ? fresh.output_modalities : existing.output_modalities,
    }
  })
  if (options.appendMissing) {
    for (const fresh of updatedList) {
      if (!existingIds.has(fresh.id)) {
        merged.push(fresh)
      }
    }
  }
  return merged
}

/** 按 case_id 去重合并增量到达的子用例快照。 */
export function appendUniqueSubCases(
  existing: readonly ModelTestSubCaseSnapshot[],
  incoming: readonly ModelTestSubCaseSnapshot[] | undefined,
): ModelTestSubCaseSnapshot[] {
  if (!incoming?.length) return [...existing]
  const map = new Map<string, ModelTestSubCaseSnapshot>()
  for (const item of existing) map.set(item.case_id, item)
  for (const item of incoming) map.set(item.case_id, item)
  return [...map.values()]
}

export function runStatusMeta(status: ModelTestRunStatus | string): { label: string; tone: string } {
  switch (status) {
    case 'queued':
      return { label: '排队中', tone: 'info' }
    case 'running':
      return { label: '探测中', tone: 'info' }
    case 'completed':
      return { label: '已完成', tone: 'success' }
    case 'cancelled':
      return { label: '已停止', tone: 'warning' }
    case 'interrupted':
      return { label: '已中断', tone: 'warning' }
    case 'error':
      return { label: '异常', tone: 'danger' }
    default:
      return { label: status, tone: 'neutral' }
  }
}

export function capabilityLabel(
  cap: CapabilityResult | undefined,
  mode: 'availability' | 'tool' | 'streaming' | 'structured',
): string {
  const safe = capOf(cap)
  if (mode === 'availability') {
    if (safe.status === 'available') return safe.latency_ms != null ? `可用 · ${Math.round(safe.latency_ms)}ms` : '可用'
    if (safe.status === 'unavailable') return '不可用'
    if (safe.status === 'unsupported') return '暂不支持'
    if (safe.status === 'error') return '错误'
    return '未测'
  }
  if (mode === 'streaming') {
    if (safe.status === 'supported') {
      return safe.ttft_ms != null ? `TTFT ${Math.round(safe.ttft_ms)}ms` : '支持流式'
    }
    if (safe.status === 'partial') return '非 SSE'
    if (safe.status === 'unsupported') return '不支持'
    if (safe.status === 'error') return '错误'
    return '未测'
  }
  if (mode === 'structured') {
    if (safe.status === 'supported') return 'Schema'
    if (safe.status === 'partial') return 'JSON Object'
    if (safe.status === 'unsupported') return '不支持'
    if (safe.status === 'error') return '错误'
    return '未测'
  }
  if (safe.status === 'supported') return '支持'
  if (safe.status === 'partial') return '接受参数'
  if (safe.status === 'unsupported') return '不支持'
  if (safe.status === 'inferred') return '元数据声明'
  if (safe.status === 'error') return '错误'
  return '未测'
}

/** 将子用例或能力状态枚举映射为面向用户的中文标签，避免页面裸露英文枚举值。 */
export function subCaseStatusLabel(status: string | null | undefined): string {
  switch (status) {
    case 'available':
      return '可用'
    case 'supported':
      return '支持'
    case 'completed':
      return '已完成'
    case 'passed':
      return '通过'
    case 'partial':
      return '部分支持'
    case 'inferred':
      return '推断'
    case 'unsupported':
      return '不支持'
    case 'unavailable':
      return '不可用'
    case 'failed':
      return '失败'
    case 'error':
      return '异常'
    case 'queued':
      return '排队中'
    case 'running':
      return '探测中'
    case 'cancelled':
      return '已停止'
    case 'interrupted':
      return '已中断'
    case 'untested':
      return '未测'
    default:
      return status || '未知'
  }
}

export function capabilityTone(status: CapabilityResult['status'] | string | undefined): string {
  if (status === 'available' || status === 'supported' || status === 'completed' || status === 'passed') {
    return 'success'
  }
  if (status === 'partial' || status === 'inferred' || status === 'queued' || status === 'running') {
    return 'info'
  }
  if (status === 'unsupported' || status === 'cancelled' || status === 'interrupted') {
    return 'warning'
  }
  if (status === 'unavailable' || status === 'error' || status === 'failed') {
    return 'danger'
  }
  return 'neutral'
}

export function categoryTone(category: ModelCategory): string {
  if (category === 'chat') return 'accent'
  if (category === 'reasoning') return 'info'
  if (category === 'embedding' || category === 'rerank') return 'success'
  if (category === 'image' || category === 'audio' || category === 'video') return 'warning'
  return 'neutral'
}

export function typeSourceLabel(source: ModelProfile['type_source']): string {
  if (source === 'probed') return '实测'
  if (source === 'metadata') return '元数据'
  if (source === 'inferred') return '推断'
  return ''
}

export function modalityClass(mod: ModalityItem): string {
  if (mod.status === 'supported' && mod.source === 'probed') return 'mod-probed'
  if (mod.status === 'supported' && mod.source === 'metadata') return 'mod-meta'
  if (mod.status === 'inferred') return 'mod-inferred'
  if (mod.status === 'unsupported') return 'mod-unsupported'
  return 'mod-neutral'
}
