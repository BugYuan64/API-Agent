/**
 * 工作台单用例跳转对应测试页的纯函数数据构造器：
 * - 负责按接口协议与目标地址识别目标测试页（接口测试页 / 长连接测试页 / 大模型测试页）；
 * - 将项目目标 URL、目录接口契约与已保存/冻结测试用例的 request_spec 解析为可直接执行的表单预填数据；
 * - 不直接访问路由或 Pinia 仓库，便于在工作台组件与单元测试中独立复用。
 */
import type { BodyMode, HttpMethod, ModelProtocol } from '@/api/types'
import type {
  CaseRequestSpec,
  CatalogEndpoint,
  ProjectCase,
  ProjectTargetUrl,
  UrlRunCaseSummary,
} from '@/api/workbench'
import { methodAllowsBody, normalizeHttpMethod } from '@/lib/consoleHelpers'
import { COPY } from '@/lib/copy'
import { looksLikeJson, prettyJson } from '@/lib/format'

export type SoloTestTargetScope = 'console' | 'websocket' | 'model_testing'

export interface ConsoleSoloPrefill {
  scope: 'console'
  pageName: string
  routePath: '/request'
  actionLabel: string
  caseName: string
  method: HttpMethod
  url: string
  headers: Record<string, string>
  bodyMode: BodyMode
  body: string
}

export interface WebSocketSoloPrefill {
  scope: 'websocket'
  pageName: string
  routePath: '/long-connection'
  actionLabel: string
  caseName: string
  url: string
  headers: Record<string, string>
  subprotocols: string
  scheduled: string
}

export interface ModelTestingSoloPrefill {
  scope: 'model_testing'
  pageName: string
  routePath: '/model-testing'
  actionLabel: string
  caseName: string
  baseUrl: string
  protocol: ModelProtocol
}

export type SoloTestHandoffPayload =
  | ConsoleSoloPrefill
  | WebSocketSoloPrefill
  | ModelTestingSoloPrefill

/** 支持来自项目用例列表或运行冻结快照（frozen_config.cases）的最小用例结构。 */
export interface SoloCaseSpecSource {
  id: string
  endpoint_key?: string
  name?: string
  request_spec?: Partial<CaseRequestSpec> | null
}

export interface BuildSoloTestHandoffInput {
  target: ProjectTargetUrl
  endpoint: CatalogEndpoint
  caseSummary: UrlRunCaseSummary
  projectCase?: ProjectCase | SoloCaseSpecSource | null
}

const PATH_PARAM_RE = /\{([^}]+)\}/g

/** 生成跳转二次确认弹窗文案：「是否跳转到{对应测试页}进行单独测试？」 */
export function buildSoloTestConfirmMessage(pageName: string): string {
  return `是否跳转到${pageName}进行单独测试？`
}

/** 按接口协议、方法与地址判断应当跳转的目标测试页作用域。 */
export function resolveSoloTestScope(
  endpoint: Pick<CatalogEndpoint, 'method' | 'protocol'>,
  target: Pick<ProjectTargetUrl, 'base_url'>,
  rawPath?: string,
): SoloTestTargetScope {
  const proto = String(endpoint.protocol || '').toLowerCase()
  const method = String(endpoint.method || '').toUpperCase()
  const baseUrl = String(target.base_url || '').trim()
  const pathText = String(rawPath || '').trim()
  if (
    proto === 'websocket' ||
    proto === 'ws' ||
    method === 'WEBSOCKET' ||
    method === 'WS' ||
    /^wss?:\/\//i.test(baseUrl) ||
    /^wss?:\/\//i.test(pathText)
  ) {
    return 'websocket'
  }
  if (proto === 'model_testing' || proto === 'llm') {
    return 'model_testing'
  }
  return 'console'
}

/** 从 Schema / 参数元数据中提取可读默认样例值，用于缺少保存用例规格时的兜底填充。 */
function inferFallbackParamValue(
  name: string,
  paramType: string,
  example: unknown,
  schema?: Record<string, unknown>,
): string {
  if (example !== undefined && example !== null && String(example).trim() !== '') {
    return String(example)
  }
  const s = schema ?? {}
  if (s.example !== undefined && s.example !== null) return String(s.example)
  if (s.default !== undefined && s.default !== null) return String(s.default)
  if (Array.isArray(s.enum) && s.enum.length > 0 && s.enum[0] != null) return String(s.enum[0])
  const kind = String(s.type || paramType || 'string').toLowerCase()
  if (kind === 'integer' || kind === 'number') {
    return typeof s.minimum === 'number' ? String(s.minimum) : '1'
  }
  if (kind === 'boolean') return 'true'
  return `sample_${name}`
}

/** 用参数样例替换路径模板中的 `{param}` 占位符，确保填入测试页的地址可直接发送。 */
function resolvePathPlaceholders(rawPath: string, endpoint: CatalogEndpoint): string {
  if (!rawPath.includes('{')) return rawPath
  const pathParams = new Map<string, string>()
  for (const param of endpoint.parameters ?? []) {
    if (param.location === 'path') {
      pathParams.set(
        param.name,
        inferFallbackParamValue(param.name, param.param_type, param.example, param.schema_definition),
      )
    }
  }
  return rawPath.replace(PATH_PARAM_RE, (_match, paramName: string) => {
    const val = pathParams.get(paramName) ?? '1'
    return encodeURIComponent(val)
  })
}

/** 拼接目标基址、具体路径与查询参数，避免重复斜杠或重复前缀，并按需转换为 ws/wss。 */
function buildTargetUrl(
  baseUrl: string | null | undefined,
  concretePath: string,
  query: Record<string, string>,
  websocket: boolean,
): string {
  const trimmedBase = String(baseUrl || '').trim().replace(/\/+$/, '')
  const trimmedPath = String(concretePath || '/').trim() || '/'
  let fullUrl: string

  if (/^(https?|wss?):\/\//i.test(trimmedPath)) {
    fullUrl = trimmedPath
  } else if (!trimmedBase) {
    fullUrl = trimmedPath
  } else {
    const normalizedPath = trimmedPath.startsWith('/') ? trimmedPath : `/${trimmedPath}`
    let joined = `${trimmedBase}${normalizedPath}`
    try {
      const parsedBase = new URL(trimmedBase)
      const basePath = parsedBase.pathname.replace(/\/+$/, '')
      if (basePath && normalizedPath.startsWith(`${basePath}/`)) {
        joined = `${parsedBase.origin}${normalizedPath}`
      }
    } catch {
      // 基址非标准 URL 时保持直接拼接结果。
    }
    fullUrl = joined
  }

  const queryEntries = Object.entries(query).filter(([key]) => key.trim().length > 0)
  if (queryEntries.length > 0) {
    try {
      const parsed = new URL(fullUrl)
      for (const [key, value] of queryEntries) {
        parsed.searchParams.set(key, value)
      }
      fullUrl = parsed.toString()
    } catch {
      const sep = fullUrl.includes('?') ? '&' : '?'
      const qs = new URLSearchParams(queryEntries).toString()
      if (qs) fullUrl = `${fullUrl}${sep}${qs}`
    }
  }

  if (websocket) {
    fullUrl = fullUrl.replace(/^http:\/\//i, 'ws://').replace(/^https:\/\//i, 'wss://')
  }
  return fullUrl
}

/** 根据请求体 Schema 合成最小可用 JSON 样例对象（仅在没有用例与示例时兜底）。 */
function synthesizeBodyFromSchema(schema: Record<string, unknown> | null | undefined, depth = 0): unknown {
  if (!schema || typeof schema !== 'object' || depth > 2) return null
  if (schema.example !== undefined) return schema.example
  if (schema.default !== undefined) return schema.default
  const type = String(schema.type || (schema.properties ? 'object' : '')).toLowerCase()
  if (type === 'object' && schema.properties && typeof schema.properties === 'object') {
    const props = schema.properties as Record<string, Record<string, unknown>>
    const required = Array.isArray(schema.required) ? (schema.required as string[]) : []
    const keys = required.length > 0 ? required : Object.keys(props).slice(0, 6)
    const obj: Record<string, unknown> = {}
    for (const key of keys) {
      const prop = props[key]
      if (!prop || typeof prop !== 'object') continue
      const pType = String(prop.type || 'string').toLowerCase()
      if (prop.example !== undefined) obj[key] = prop.example
      else if (prop.default !== undefined) obj[key] = prop.default
      else if (Array.isArray(prop.enum) && prop.enum.length > 0) obj[key] = prop.enum[0]
      else if (pType === 'integer' || pType === 'number') obj[key] = typeof prop.minimum === 'number' ? prop.minimum : 1
      else if (pType === 'boolean') obj[key] = true
      else if (pType === 'array') obj[key] = []
      else if (pType === 'object') obj[key] = synthesizeBodyFromSchema(prop, depth + 1) ?? {}
      else obj[key] = inferFallbackParamValue(key, pType, undefined, prop)
    }
    return Object.keys(obj).length > 0 ? obj : null
  }
  return null
}

/** 将请求体对象或文本转换为接口测试页表单的 (bodyMode, body) 二元组。 */
function resolveHttpBody(
  method: HttpMethod,
  rawBody: unknown,
  contentType?: string,
): { bodyMode: BodyMode; body: string } {
  if (!methodAllowsBody(method)) {
    return { bodyMode: 'none', body: '' }
  }
  if (rawBody === null || rawBody === undefined) {
    return { bodyMode: 'none', body: '' }
  }
  if (typeof rawBody === 'string') {
    if (!rawBody) return { bodyMode: 'none', body: '' }
    if ((contentType || '').toLowerCase().includes('x-www-form-urlencoded')) {
      return { bodyMode: 'form', body: rawBody }
    }
    if (looksLikeJson(rawBody)) {
      return { bodyMode: 'json', body: prettyJson(rawBody) }
    }
    return { bodyMode: 'text', body: rawBody }
  }
  return {
    bodyMode: 'json',
    body: JSON.stringify(rawBody, null, 2),
  }
}

/** 将 WebSocket 用例预设消息列表或正文规范化为长连接页的多行待发文本。 */
function resolveWebSocketScheduled(rawBody: unknown, fallbackExample: unknown): string {
  const source = rawBody !== undefined && rawBody !== null ? rawBody : fallbackExample
  if (source === null || source === undefined) return ''
  if (Array.isArray(source)) {
    return source
      .map(item => (typeof item === 'string' ? item : JSON.stringify(item)))
      .filter(line => line.trim().length > 0)
      .join('\n')
  }
  if (typeof source === 'string') return source
  return JSON.stringify(source)
}

/** 构造项目工作台单个测试用例跳转至对应测试页所需的完整预填数据。 */
export function buildSoloTestHandoff(input: BuildSoloTestHandoffInput): SoloTestHandoffPayload {
  const { target, endpoint, caseSummary, projectCase } = input
  const spec = projectCase?.request_spec ?? null
  const hasCaseSpec = spec !== null && spec !== undefined
  const caseName = caseSummary.case_name || projectCase?.name || `${endpoint.method} ${endpoint.path}`

  const rawPath = (typeof spec?.path === 'string' && spec.path.trim()) ? spec.path.trim() : endpoint.path
  const scope = resolveSoloTestScope(endpoint, target, rawPath)
  const concretePath = resolvePathPlaceholders(rawPath, endpoint)

  // 查询参数：优先采用用例精确规格（保留缺失/空值校验用例的意图），无用例规格时从目录参数示例兜底。
  const query: Record<string, string> = {}
  if (hasCaseSpec && spec.query && typeof spec.query === 'object') {
    for (const [k, v] of Object.entries(spec.query)) {
      if (k.trim() && v !== undefined && v !== null) {
        query[k] = String(v)
      }
    }
  } else if (!hasCaseSpec) {
    for (const param of endpoint.parameters ?? []) {
      if (param.location === 'query' && (param.example !== undefined || param.required)) {
        query[param.name] = inferFallbackParamValue(
          param.name,
          param.param_type,
          param.example,
          param.schema_definition,
        )
      }
    }
  }

  // 请求头：优先采用用例精确规格，无用例规格时从目录 header 参数示例兜底。
  const headers: Record<string, string> = {}
  if (hasCaseSpec && spec.headers && typeof spec.headers === 'object') {
    for (const [k, v] of Object.entries(spec.headers)) {
      if (k.trim() && v !== undefined && v !== null) {
        headers[k] = String(v)
      }
    }
  } else if (!hasCaseSpec) {
    for (const param of endpoint.parameters ?? []) {
      if (param.location === 'header' && (param.example !== undefined || param.required)) {
        headers[param.name] = inferFallbackParamValue(
          param.name,
          param.param_type,
          param.example,
          param.schema_definition,
        )
      }
    }
  }

  if (scope === 'websocket') {
    const specRecord = spec as Record<string, unknown> | null
    let subprotocols = ''
    if (Array.isArray(specRecord?.subprotocols)) {
      subprotocols = specRecord.subprotocols.map(s => String(s).trim()).filter(Boolean).join(', ')
    } else if (typeof specRecord?.subprotocols === 'string') {
      subprotocols = specRecord.subprotocols.trim()
    }
    const cleanHeaders: Record<string, string> = {}
    for (const [k, v] of Object.entries(headers)) {
      if (k.toLowerCase() === 'sec-websocket-protocol') {
        if (!subprotocols) subprotocols = v
      } else {
        cleanHeaders[k] = v
      }
    }
    const url = buildTargetUrl(target.base_url, concretePath, query, true)
    const rawScheduled =
      hasCaseSpec && Array.isArray(specRecord?.messages) && specRecord.messages.length > 0
        ? specRecord.messages
        : hasCaseSpec && specRecord?.send !== undefined
          ? specRecord.send
          : hasCaseSpec
            ? spec.body
            : undefined
    const scheduled = resolveWebSocketScheduled(rawScheduled, endpoint.request_example)
    return {
      scope: 'websocket',
      pageName: COPY.soloTest.pageNames.websocket,
      routePath: '/long-connection',
      actionLabel: COPY.soloTest.actionLabels.websocket,
      caseName,
      url,
      headers: cleanHeaders,
      subprotocols,
      scheduled,
    }
  }

  if (scope === 'model_testing') {
    return {
      scope: 'model_testing',
      pageName: COPY.soloTest.pageNames.model_testing,
      routePath: '/model-testing',
      actionLabel: COPY.soloTest.actionLabels.model_testing,
      caseName,
      baseUrl: String(target.base_url || '').trim(),
      protocol: 'auto',
    }
  }

  const method = normalizeHttpMethod(spec?.method || endpoint.method)
  const url = buildTargetUrl(target.base_url, concretePath, query, false)
  const fallbackBody =
    endpoint.request_example !== undefined && endpoint.request_example !== null
      ? endpoint.request_example
      : synthesizeBodyFromSchema(endpoint.request_schema)
  const rawBody = hasCaseSpec ? spec.body : fallbackBody
  const { bodyMode, body } = resolveHttpBody(method, rawBody, endpoint.request_content_type)

  return {
    scope: 'console',
    pageName: COPY.soloTest.pageNames.console,
    routePath: '/request',
    actionLabel: COPY.soloTest.actionLabels.console,
    caseName,
    method,
    url,
    headers,
    bodyMode,
    body,
  }
}
