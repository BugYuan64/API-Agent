/** 项目中心首页（代码风格鼠标交互 Hero + 导入预览）与项目工作台（Hoppscotch 编辑 + 场景变量链 + 验收报告）回归测试。 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { reactive } from 'vue'
import type { Environment, Project } from '@/api/types'
import type {
  AcceptanceRunDetail,
  AcceptanceRunSummary,
  CatalogDiffSummary,
  CatalogEndpoint,
  CatalogImportPreview,
  CatalogVersionDetail,
  CatalogVersionSummary,
  CoverageCell,
  ProjectCardOverview,
  ProjectCase,
  ProjectScenario,
  TestCategory,
  TryRunResponse,
} from '@/api/workbench'
import { resetMotionSettings, updateMotionSettings } from '@/lib/motionSettings'

const routerPush = vi.fn()
const routerReplace = vi.fn()
const routeState = reactive({
  path: '/projects',
  params: { projectId: 'proj-crm-1' } as Record<string, string>,
  query: {} as Record<string, string>,
})

vi.mock('vue-router', async () => {
  const actual = await vi.importActual<typeof import('vue-router')>('vue-router')
  return {
    ...actual,
    useRoute: () => routeState,
    useRouter: () => ({ push: routerPush, replace: routerReplace }),
  }
})

const clientMocks = vi.hoisted(() => ({
  request: vi.fn(),
}))

vi.mock('@/api/client', async () => {
  const actual = await vi.importActual<typeof import('@/api/client')>('@/api/client')
  return {
    ...actual,
    request: clientMocks.request,
  }
})

const wbMocks = vi.hoisted(() => ({
  listProjectOverviews: vi.fn(),
  previewOpenApiImport: vi.fn(),
  commitOpenApiImport: vi.fn(),
  pickSourceDirectory: vi.fn(),
  previewSourceImport: vi.fn(),
  commitSourceImport: vi.fn(),
  listProjectCatalogs: vi.fn(),
  getProjectCatalog: vi.fn(),
  deleteProjectCatalog: vi.fn(),
  diffProjectCatalogs: vi.fn(),
  confirmCatalogEndpoint: vi.fn(),
  listProjectCases: vi.fn(),
  createProjectCase: vi.fn(),
  updateProjectCase: vi.fn(),
  approveProjectCase: vi.fn(),
  deleteProjectCase: vi.fn(),
  deleteProjectCasesBatch: vi.fn(),
  getProjectConfig: vi.fn(),
  updateProjectConfig: vi.fn(),
  createProjectTestAccount: vi.fn(),
  updateProjectTestAccount: vi.fn(),
  deleteProjectTestAccount: vi.fn(),
  activateProjectTestAccount: vi.fn(),
  resolveProjectSoloTestAuth: vi.fn(),
  listGlobalMemories: vi.fn(),
  createGlobalMemory: vi.fn(),
  updateGlobalMemory: vi.fn(),
  deleteGlobalMemory: vi.fn(),
  generateProjectDrafts: vi.fn(),
  listProjectScenarios: vi.fn(),
  createProjectScenario: vi.fn(),
  updateProjectScenario: vi.fn(),
  deleteProjectScenario: vi.fn(),
  projectTryRun: vi.fn(),
  getTestProfile: vi.fn(),
  updateTestProfile: vi.fn(),
  listAcceptanceRuns: vi.fn(),
  listAllAcceptanceRuns: vi.fn(),
  startAcceptanceRun: vi.fn(),
  getAcceptanceRun: vi.fn(),
  cancelAcceptanceRun: vi.fn(),
  rerunAcceptanceRun: vi.fn(),
  deleteAcceptanceRun: vi.fn(),
  followAcceptanceRun: vi.fn(),
  listProjectTargets: vi.fn(),
  createProjectTarget: vi.fn(),
  updateProjectTarget: vi.fn(),
  deleteProjectTarget: vi.fn(),
  updateProjectTargetSelection: vi.fn(),
  getProjectSkills: vi.fn(),
  updateProjectSkillBindings: vi.fn(),
  listProjectMemories: vi.fn(),
  savePreferenceMemory: vi.fn(),
  saveFindingMemory: vi.fn(),
  updateProjectMemory: vi.fn(),
  deleteProjectMemory: vi.fn(),
  acceptanceReportMarkdownUrl: vi.fn((id: string) => `/api/acceptance-runs/${id}/report.md`),
}))

const endpointMocks = vi.hoisted(() => ({
  listEnvironments: vi.fn(),
  createEnvironment: vi.fn(),
  updateEnvironment: vi.fn(),
  createProject: vi.fn(),
  deleteProject: vi.fn(),
}))

vi.mock('@/api/workbench', async () => {
  const actual = await vi.importActual<typeof import('@/api/workbench')>('@/api/workbench')
  return {
    ...actual,
    ...wbMocks,
  }
})

vi.mock('@/api/endpoints', async () => {
  const actual = await vi.importActual<typeof import('@/api/endpoints')>('@/api/endpoints')
  return {
    ...actual,
    ...endpointMocks,
  }
})

import AiMarkdown from '@/components/AiMarkdown.vue'
import CodeInteractiveHero from '@/components/projects/CodeInteractiveHero.vue'
import ProjectImportModal from '@/components/projects/ProjectImportModal.vue'
import ProjectSkillModal from '@/components/workbench/ProjectSkillModal.vue'
import TaskChat from '@/components/TaskChat.vue'
import ProjectsHomeView from '@/views/ProjectsHomeView.vue'
import ProjectWorkbenchView from '@/views/ProjectWorkbenchView.vue'

const SAMPLE_PROJECT: Project = {
  id: 'proj-crm-1',
  name: 'CRM 客户中心',
  description: 'Docker 测试环境 CRM API 自动验收项目',
  created_at: '2026-12-04T01:00:00Z',
}

const SAMPLE_ENDPOINTS: CatalogEndpoint[] = [
  {
    key: 'POST /api/user/login',
    method: 'POST',
    path: '/api/user/login',
    tag: '鉴权',
    tags: ['鉴权'],
    summary: '用户登录',
    description: '获取登录凭证',
    operation_id: 'user_login',
    protocol: 'http',
    parameters: [],
    request_body_required: true,
    request_content_type: 'application/json',
    request_schema: { type: 'object', required: ['username', 'password'] },
    request_example: { username: 'sales_a', password: 'demo-value' },
    responses: [
      { status: '200', description: 'OK', content_type: 'application/json', body_schema: {}, example: null },
    ],
    auth_required: false,
    auth_schemes: [],
    source_origin: 'openapi',
    source_files: ['crm-v2.yaml'],
    framework: '',
    review_status: 'confirmed',
    warnings: [],
  },
  {
    key: 'GET /api/customer/list',
    method: 'GET',
    path: '/api/customer/list',
    tag: '客户',
    tags: ['客户'],
    summary: '客户搜索',
    description: '按关键词分页查询客户列表',
    operation_id: 'customer_list',
    protocol: 'http',
    parameters: [
      {
        name: 'keyword',
        location: 'query',
        required: true,
        param_type: 'string',
        description: '客户关键词',
        example: 'Acme',
        schema_definition: { type: 'string' },
      },
    ],
    request_body_required: false,
    request_content_type: '',
    request_schema: {},
    request_example: null,
    responses: [
      { status: '200', description: 'OK', content_type: 'application/json', body_schema: {}, example: null },
    ],
    auth_required: true,
    auth_schemes: ['bearerAuth'],
    source_origin: 'openapi',
    source_files: ['crm-v2.yaml'],
    framework: '',
    review_status: 'needs_review',
    warnings: ['目录更新后 keyword 变为必填，请确认示例参数'],
  },
  {
    key: 'GET /api/customer/{id}',
    method: 'GET',
    path: '/api/customer/{id}',
    tag: '客户',
    tags: ['客户'],
    summary: '客户详情',
    description: '读取单个客户详情',
    operation_id: 'customer_detail',
    protocol: 'http',
    parameters: [
      {
        name: 'id',
        location: 'path',
        required: true,
        param_type: 'string',
        description: '客户 ID',
        example: 'cust-101',
        schema_definition: { type: 'string' },
      },
    ],
    request_body_required: false,
    request_content_type: '',
    request_schema: {},
    request_example: null,
    responses: [
      { status: '200', description: 'OK', content_type: 'application/json', body_schema: {}, example: null },
    ],
    auth_required: true,
    auth_schemes: ['bearerAuth'],
    source_origin: 'openapi',
    source_files: ['crm-v2.yaml'],
    framework: '',
    review_status: 'confirmed',
    warnings: [],
  },
]

const SAMPLE_OVERVIEW: ProjectCardOverview[] = [
  {
    id: 'proj-crm-1',
    name: 'CRM 客户中心',
    description: 'Docker 测试环境 CRM API 自动验收项目',
    created_at: '2026-12-04T01:00:00Z',
    endpoint_count: 3,
    pending_endpoints_count: 1,
    latest_catalog_version: 2,
    latest_catalog_title: 'CRM API',
    latest_source_type: 'openapi',
    latest_imported_at: '2026-12-04T02:00:00Z',
    environments_count: 1,
    cases_count: 2,
    approved_cases_count: 1,
    needs_review_cases_count: 1,
    scenarios_count: 1,
    acceptance_runs_count: 1,
    last_acceptance_run_id: 'run-acc-1',
    last_acceptance_verdict: 'failed',
    last_acceptance_status: 'completed',
    last_acceptance_at: '2026-12-04T02:30:00Z',
  },
]

const SAMPLE_ENV: Environment = {
  id: 'env-docker-1',
  project_id: 'proj-crm-1',
  name: 'Docker 测试环境',
  current_version: 1,
  created_at: '2026-12-04T01:00:00Z',
  config: {
    id: 'ev-1',
    environment_id: 'env-docker-1',
    version: 1,
    origin: 'http://127.0.0.1:18080',
    allowed_methods: ['GET', 'POST', 'PUT', 'PATCH', 'DELETE'],
    path_templates: ['/api/user/login', '/api/customer/list', '/api/customer/{id}'],
    auth_ref: null,
    replay_policy: { allow_replay: true, allow_non_idempotent: false },
    sensitive_field_rules: [],
    created_at: '2026-12-04T01:00:00Z',
  },
}

const SAMPLE_CATALOG_SUMMARY: CatalogVersionSummary = {
  id: 'cat-v2',
  project_id: 'proj-crm-1',
  version: 2,
  source_type: 'openapi',
  source_label: 'crm-v2.yaml',
  source_sha256: 'abc123',
  title: 'CRM API',
  server_url: 'http://127.0.0.1:18080',
  endpoint_count: 3,
  pending_review_count: 1,
  diff_summary: { added_count: 1, changed_count: 1, removed_count: 0, breaking_count: 1 },
  warnings: [],
  created_at: '2026-12-04T02:00:00Z',
}

const SAMPLE_CATALOG_DETAIL: CatalogVersionDetail = {
  ...SAMPLE_CATALOG_SUMMARY,
  endpoints: SAMPLE_ENDPOINTS,
  security_findings: [
    {
      rule_id: 'sql_parameter_binding',
      rule_name: 'SQL 参数化绑定检查',
      status: 'verified',
      detail: '未检测到字符串拼接 SQL',
      file: '',
      line: null,
    },
  ],
  raw_meta: {},
}

const SAMPLE_CASES: ProjectCase[] = [
  {
    id: 'case-1',
    project_id: 'proj-crm-1',
    catalog_version_id: 'cat-v2',
    endpoint_key: 'GET /api/customer/list',
    name: '客户搜索 · 正常请求功能验证',
    description: '校验返回列表字段',
    category: 'functional',
    approval_status: 'approved',
    basis: 'contract',
    rationale: '契约响应含 /data/list',
    source_quote: null,
    version: 2,
    needs_review: true,
    review_reason: '接口目录更新至 v2：参数 query.keyword 必填性变更',
    tags: ['客户'],
    request_spec: {
      method: 'GET',
      path: '/api/customer/list',
      query: { keyword: 'Acme' },
      headers: {},
      body: null,
      assertions: [
        { kind: 'status', pointer: '', expected: 200 },
        { kind: 'json_exists', pointer: '/data/list', expected: null },
      ],
      extract: [],
      depends_on: [],
      always_run: false,
      auth_mode: 'inherit_env',
      check_no_stacktrace: true,
    },
    created_at: '2026-12-04T01:30:00Z',
    updated_at: '2026-12-04T02:00:00Z',
  },
]

const SAMPLE_SCENARIOS: ProjectScenario[] = [
  {
    id: 'scen-1',
    project_id: 'proj-crm-1',
    catalog_version_id: 'cat-v2',
    name: '客户查询闭环流程',
    description: '登录 -> 搜索客户提取 ID -> 查看客户详情',
    categories: ['workflow', 'functional'],
    needs_review: false,
    review_reason: '',
    version: 1,
    variables: {},
    steps: [
      {
        step_id: 'step-login',
        name: '登录获取凭证',
        endpoint_key: 'POST /api/user/login',
        request_spec: {
          method: 'POST',
          path: '/api/user/login',
          query: {},
          headers: {},
          body: { username: 'sales_a', password: 'demo-value' },
          assertions: [{ kind: 'status', pointer: '', expected: 200 }],
          extract: [
            {
              name: 'crm_token',
              source: 'json',
              pointer: '/data/token',
              header_name: '',
              required: true,
              sensitive: true,
            },
          ],
          depends_on: [],
          always_run: false,
        },
      },
      {
        step_id: 'step-search',
        name: '搜索客户',
        endpoint_key: 'GET /api/customer/list',
        request_spec: {
          method: 'GET',
          path: '/api/customer/list',
          query: { keyword: 'Acme' },
          headers: { 'X-Token': '{{crm_token}}' },
          body: null,
          assertions: [{ kind: 'status', pointer: '', expected: 200 }],
          extract: [
            {
              name: 'customer_id',
              source: 'json',
              pointer: '/data/list/0/id',
              header_name: '',
              required: true,
              sensitive: false,
            },
          ],
          depends_on: ['step-login'],
          always_run: false,
        },
      },
      {
        step_id: 'step-detail',
        name: '查询客户详情',
        endpoint_key: 'GET /api/customer/{id}',
        request_spec: {
          method: 'GET',
          path: '/api/customer/{{customer_id}}',
          query: {},
          headers: { 'X-Token': '{{crm_token}}' },
          body: null,
          assertions: [{ kind: 'status', pointer: '', expected: 200 }],
          extract: [],
          depends_on: ['step-search'],
          always_run: false,
        },
      },
    ],
    created_at: '2026-12-04T01:40:00Z',
    updated_at: '2026-12-04T01:40:00Z',
  },
]

function emptyCell(): CoverageCell {
  return { status: 'not_selected', passed: 0, failed: 0, unknown: 0, evidence_ids: [], missing_reasons: [] }
}

function makeCells(overrides: Partial<Record<TestCategory, CoverageCell>>): Record<TestCategory, CoverageCell> {
  return {
    functional: emptyCell(),
    validation: emptyCell(),
    exception: emptyCell(),
    auth: emptyCell(),
    security: emptyCell(),
    idempotency: emptyCell(),
    workflow: emptyCell(),
    performance: emptyCell(),
    dependency_fault: emptyCell(),
    compatibility: emptyCell(),
    ...overrides,
  }
}

const SAMPLE_RUN_SUMMARY: AcceptanceRunSummary = {
  id: 'run-acc-1',
  project_id: 'proj-crm-1',
  name: 'CRM 客户中心 · v2 自动验收',
  status: 'completed',
  verdict: 'failed',
  stop_reason: 'completed',
  catalog_version: 2,
  baseline_catalog_version: 1,
  environment_id: 'env-docker-1',
  environment_name: 'Docker 测试环境',
  environment_version: 1,
  engine: 'native',
  categories: ['functional', 'workflow', 'security'],
  required_categories: ['functional', 'workflow'],
  duration_ms: 1280,
  summary_metrics: {
    total_evidence: 4,
    passed_assertions: 3,
    failed_assertions: 1,
    unknown_assertions: 0,
    missing_evidence_count: 1,
    pass_rate: 75,
  },
  created_at: '2026-12-04T02:20:00Z',
  started_at: '2026-12-04T02:20:01Z',
  ended_at: '2026-12-04T02:21:00Z',
}

const SAMPLE_RUN_DETAIL: AcceptanceRunDetail = {
  ...SAMPLE_RUN_SUMMARY,
  frozen_config: {},
  coverage_matrix: [
    {
      target_type: 'endpoint',
      target_key: 'GET /api/customer/list',
      label: 'GET /api/customer/list',
      cells: makeCells({
        functional: {
          status: 'failed',
          passed: 1,
          failed: 1,
          unknown: 0,
          evidence_ids: ['r0:case-1:a1'],
          missing_reasons: [],
        },
        workflow: {
          status: 'insufficient_evidence',
          passed: 0,
          failed: 0,
          unknown: 0,
          evidence_ids: [],
          missing_reasons: ['未执行'],
        },
        security: {
          status: 'passed',
          passed: 1,
          failed: 0,
          unknown: 0,
          evidence_ids: ['r0:sec:a0'],
          missing_reasons: [],
        },
      }),
    },
  ],
  missing_evidence: [
    {
      category: 'auth',
      target_key: 'GET /api/customer/list',
      reason: '未配置测试环境鉴权矩阵（auth_matrix）',
    },
  ],
  performance_report: null,
  compatibility_report: null,
  security_report: {
    rules: [
      {
        rule_id: 'sql_parameter_binding',
        rule_name: 'SQL 参数化绑定检查',
        status: 'verified',
        file: '',
        line: null,
        detail: '未检测到字符串拼接 SQL',
      },
    ],
    verified_count: 1,
    failed_count: 0,
    warning_count: 0,
  },
  commentary: {
    used_llm: false,
    overview: '本次自动验收系统裁定为「不通过」：共记录 4 条断言证据，失败 1 条。',
    recommendations: ['[r0:case-1:a1] 修复 GET /api/customer/list 的 json_exists(/data/list) 断言偏差。'],
    referenced_evidence_ids: ['r0:case-1:a1'],
  },
  budget_usage: { requests_used: 5, max_target_requests: 60 },
  events: [
    { seq: 1, timestamp: '2026-12-04T02:20:01Z', stage: 'freeze', message: '已冻结目录 v2 与环境 v1。' },
  ],
  rounds: [
    {
      id: 'rnd-0',
      run_id: 'run-acc-1',
      round_index: 0,
      kind: 'frozen_plan',
      trigger_reason: '执行冻结验收基线',
      target_expectation: '覆盖已批准用例与场景',
      status: 'completed',
      plan_snapshot: {},
      executions: [],
      diagnosis: null,
      adaptation: null,
      duration_ms: 920,
      created_at: '2026-12-04T02:20:01Z',
    },
    {
      id: 'rnd-1',
      run_id: 'run-acc-1',
      round_index: 1,
      kind: 'agent_followup',
      trigger_reason: '首轮检测到 1 条失败断言，在只读预算内执行对照验证',
      target_expectation: '确认失败是否跨有结果/无结果查询稳定复现',
      status: 'completed',
      plan_snapshot: {},
      executions: [],
      diagnosis: null,
      adaptation: null,
      duration_ms: 360,
      created_at: '2026-12-04T02:20:03Z',
    },
  ],
  evidence: [
    {
      id: 'ev-1',
      run_id: 'run-acc-1',
      round_index: 0,
      evidence_key: 'r0:case-1:a1',
      target_type: 'endpoint',
      target_key: 'GET /api/customer/list',
      category: 'functional',
      case_id: 'case-1',
      case_version: 2,
      case_name: '客户搜索 · 正常请求功能验证',
      assertion_index: 1,
      kind: 'json_exists',
      pointer: '/data/list',
      expected: null,
      actual: null,
      actual_present: false,
      actual_type: 'missing',
      passed: false,
      http_status: 200,
      latency_ms: 42,
      error_kind: null,
      message: '响应体中缺少字段 /data/list',
      created_at: '2026-12-04T02:20:02Z',
    },
  ],
}

const SAMPLE_DIFF: CatalogDiffSummary = {
  from_version: 1,
  to_version: 2,
  added_count: 1,
  changed_count: 1,
  removed_count: 0,
  unchanged_count: 1,
  conflict_count: 0,
  needs_review_count: 1,
  breaking_count: 1,
  impacted_endpoint_keys: ['GET /api/customer/list'],
  impacted_case_count: 1,
  impacted_scenario_count: 0,
  items: [
    {
      key: 'GET /api/customer/list',
      method: 'GET',
      path: '/api/customer/list',
      tag: '客户',
      summary: '客户搜索',
      change_type: 'changed',
      breaking: true,
      changes: ['参数 query.keyword 必填性变更：False -> True'],
      warnings: [],
    },
  ],
}

const mounted: VueWrapper[] = []

function track<T extends VueWrapper>(w: T): T {
  mounted.push(w)
  return w
}

describe('Project homepage and Hoppscotch acceptance workbench', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    resetMotionSettings()
    routeState.path = '/projects'
    routeState.params = { projectId: 'proj-crm-1' }

    vi.spyOn(HTMLCanvasElement.prototype, 'getContext').mockReturnValue({
      setTransform: vi.fn(),
      clearRect: vi.fn(),
      beginPath: vi.fn(),
      moveTo: vi.fn(),
      lineTo: vi.fn(),
      stroke: vi.fn(),
      arc: vi.fn(),
      fill: vi.fn(),
      fillText: vi.fn(),
      save: vi.fn(),
      restore: vi.fn(),
      setLineDash: vi.fn(),
      createRadialGradient: vi.fn(() => ({ addColorStop: vi.fn() })),
      fillStyle: '',
      strokeStyle: '',
      lineWidth: 1,
      font: '',
      textAlign: 'left',
      textBaseline: 'middle',
      globalAlpha: 1,
    } as unknown as CanvasRenderingContext2D)

    clientMocks.request.mockResolvedValue(SAMPLE_PROJECT)
    wbMocks.listProjectOverviews.mockResolvedValue({
      items: SAMPLE_OVERVIEW,
      page: { limit: 50, offset: 0, total: SAMPLE_OVERVIEW.length },
    })
    wbMocks.listProjectCatalogs.mockResolvedValue([SAMPLE_CATALOG_SUMMARY])
    wbMocks.getProjectCatalog.mockResolvedValue(SAMPLE_CATALOG_DETAIL)
    wbMocks.listProjectCases.mockResolvedValue(SAMPLE_CASES)
    wbMocks.getProjectConfig.mockResolvedValue({
      project_id: 'proj-crm-1',
      allow_writes: false,
      test_account: null,
      has_runtime_token: false,
      workbench_selection: {},
      updated_at: null,
    })
    wbMocks.updateProjectConfig.mockImplementation(
      async (pid: string, body: Record<string, unknown>) => ({
        project_id: pid,
        allow_writes: Boolean(body.allow_writes ?? false),
        test_account: null,
        has_runtime_token: false,
        workbench_selection: (body.workbench_selection as Record<string, unknown>) ?? {},
        updated_at: '2026-12-05T00:00:00Z',
      }),
    )
    wbMocks.deleteProjectCasesBatch.mockResolvedValue({ deleted: 1 })
    wbMocks.listGlobalMemories.mockResolvedValue({ total: 0, active_count: 0, items: [] })
    wbMocks.listProjectScenarios.mockResolvedValue(SAMPLE_SCENARIOS)
    wbMocks.listAcceptanceRuns.mockResolvedValue([SAMPLE_RUN_SUMMARY])
    wbMocks.listAllAcceptanceRuns.mockResolvedValue([
      { ...SAMPLE_RUN_SUMMARY, project_name: 'CRM 客户中心' },
      {
        ...SAMPLE_RUN_SUMMARY,
        id: 'run-other-proj-1',
        project_id: 'proj-orders-2',
        project_name: '电商订单平台',
        name: '电商订单平台 · v1 · 3 个目标 URL 测试',
        verdict: 'passed',
      },
    ])
    wbMocks.getAcceptanceRun.mockResolvedValue(SAMPLE_RUN_DETAIL)
    wbMocks.listProjectTargets.mockResolvedValue([
      {
        id: 'tgt-order-a',
        project_id: 'proj-crm-1',
        service_key: 'default',
        service_name: 'CRM 客户中心',
        label: 'CRM 节点 A',
        base_url: 'http://127.0.0.1:18080',
        bound: true,
        selected: true,
        auth_ref: null,
        sort_order: 0,
        endpoint_count: 3,
        created_at: '2026-12-04T01:00:00Z',
        updated_at: '2026-12-04T01:00:00Z',
      },
      {
        id: 'tgt-order-b',
        project_id: 'proj-crm-1',
        service_key: 'default',
        service_name: 'CRM 客户中心',
        label: 'CRM 节点 B',
        base_url: 'http://127.0.0.1:18081',
        bound: true,
        selected: true,
        auth_ref: null,
        sort_order: 1,
        endpoint_count: 3,
        created_at: '2026-12-04T01:00:00Z',
        updated_at: '2026-12-04T01:00:00Z',
      },
      {
        id: 'tgt-inventory-unbound',
        project_id: 'proj-crm-1',
        service_key: 'inventory-service',
        service_name: '库存服务',
        label: '待绑定地址',
        base_url: null,
        bound: false,
        selected: false,
        auth_ref: null,
        sort_order: 2,
        endpoint_count: 1,
        created_at: '2026-12-04T01:00:00Z',
        updated_at: '2026-12-04T01:00:00Z',
      },
    ])
    wbMocks.updateProjectTargetSelection.mockImplementation(async (_pid: string, ids: string[]) => {
      const current = await wbMocks.listProjectTargets()
      const s = new Set(ids)
      return current.map((t: { id: string; bound: boolean }) => ({ ...t, selected: t.bound && s.has(t.id) }))
    })
    wbMocks.listProjectMemories.mockResolvedValue({
      project_id: 'proj-crm-1',
      total: 0,
      active_count: 0,
      items: [],
      preference_presets: [],
    })
    wbMocks.getProjectSkills.mockResolvedValue({
      project_id: 'proj-crm-1',
      system_skills: [
        {
          id: 'sk-sys-1',
          scope: 'system',
          project_id: null,
          slug: 'system-default-api-testing',
          name: '系统默认 API 测试方法',
          description: '默认测试边界与补测条件',
          content: '## 测试边界',
          enabled: true,
          is_default: true,
          sha256: 'abc12345',
          created_at: '2026-12-04T01:00:00Z',
          updated_at: '2026-12-04T01:00:00Z',
        },
      ],
      project_skills: [
        {
          id: 'sk-proj-1',
          scope: 'project',
          project_id: 'proj-crm-1',
          slug: 'crm-node-compare',
          name: 'CRM 双节点一致性 Skill',
          description: '对比节点 A 与 B 响应差异',
          content: '## 覆盖要点',
          enabled: true,
          is_default: false,
          sha256: 'def67890',
          created_at: '2026-12-04T01:00:00Z',
          updated_at: '2026-12-04T01:00:00Z',
        },
      ],
      bound_skill_ids: ['sk-sys-1', 'sk-proj-1'],
      active_skills: [
        {
          id: 'sk-sys-1',
          scope: 'system',
          project_id: null,
          slug: 'system-default-api-testing',
          name: '系统默认 API 测试方法',
          description: '默认测试边界与补测条件',
          content: '## 测试边界',
          enabled: true,
          is_default: true,
          sha256: 'abc12345',
          created_at: '2026-12-04T01:00:00Z',
          updated_at: '2026-12-04T01:00:00Z',
        },
        {
          id: 'sk-proj-1',
          scope: 'project',
          project_id: 'proj-crm-1',
          slug: 'crm-node-compare',
          name: 'CRM 双节点一致性 Skill',
          description: '对比节点 A 与 B 响应差异',
          content: '## 覆盖要点',
          enabled: true,
          is_default: false,
          sha256: 'def67890',
          created_at: '2026-12-04T01:00:00Z',
          updated_at: '2026-12-04T01:00:00Z',
        },
      ],
    })
    wbMocks.diffProjectCatalogs.mockResolvedValue(SAMPLE_DIFF)
    endpointMocks.listEnvironments.mockResolvedValue({
      items: [SAMPLE_ENV],
      page: { limit: 100, offset: 0, total: 1 },
    })
  })

  afterEach(() => {
    while (mounted.length) {
      mounted.pop()?.unmount()
    }
    vi.restoreAllMocks()
  })

  it('CodeInteractiveHero exposes dual import CTAs and safely handles mouse code interactions + motion disable', async () => {
    const wrapper = track(
      mount(CodeInteractiveHero, {
        props: {
          projectCount: 2,
          endpointCount: 18,
          caseCount: 12,
          passedProjectCount: 1,
        },
      }),
    )

    expect(wrapper.text()).toContain('导入接口文档')
    expect(wrapper.text()).toContain('从项目路径提取')
    expect(wrapper.text()).toContain('18')
    expect(wrapper.find('canvas.code-hero-canvas').exists()).toBe(true)
    expect(wrapper.findAll('.hero-headline .bounce-glyph').length).toBeGreaterThanOrEqual(15)
    expect(wrapper.find('.hero-subtitle').classes()).toContain('text-jump-line')

    const hero = wrapper.find('.code-hero')
    await hero.trigger('pointermove', { clientX: 240, clientY: 160 })
    await hero.trigger('pointerdown', { clientX: 240, clientY: 160 })
    await hero.trigger('pointerleave')

    updateMotionSettings({ pointerEffects: false })
    await hero.trigger('pointermove', { clientX: 120, clientY: 90 })

    await wrapper.find('[data-testid="btn-import-openapi"]').trigger('click')
    await wrapper.find('[data-testid="btn-import-source"]').trigger('click')
    expect(wrapper.emitted('import-openapi')).toHaveLength(1)
    expect(wrapper.emitted('import-source')).toHaveLength(1)
  })

  it('ProjectsHomeView displays project cards with metrics/verdict, opens OpenAPI preview/commit, and navigates to workbench', async () => {
    const pinia = createPinia()
    setActivePinia(pinia)

    const previewResp: CatalogImportPreview = {
      project_id: null,
      suggested_project_name: 'CRM 示例 API',
      source_type: 'openapi',
      source_label: 'crm-sample.yaml',
      source_sha256: 'sha-demo',
      title: 'CRM 示例 API',
      server_url: 'http://127.0.0.1:8088',
      endpoint_count: 3,
      pending_review_count: 1,
      endpoints: SAMPLE_ENDPOINTS,
      diff: {
        ...SAMPLE_DIFF,
        from_version: null,
        to_version: 1,
        added_count: 3,
        changed_count: 0,
        removed_count: 0,
        unchanged_count: 0,
        impacted_case_count: 0,
        impacted_scenario_count: 0,
        items: [],
      },
      warnings: [],
      security_findings: [],
      scan_stats: {},
    }
    wbMocks.previewOpenApiImport.mockResolvedValue(previewResp)
    wbMocks.commitOpenApiImport.mockResolvedValue({
      project: { ...SAMPLE_PROJECT, id: 'proj-new-2', name: 'CRM 示例 API' },
      catalog: SAMPLE_CATALOG_DETAIL,
      diff: previewResp.diff,
      environment_id: 'env-new-1',
    })

    const wrapper = track(
      mount(ProjectsHomeView, {
        global: {
          plugins: [pinia],
          stubs: { Teleport: true },
        },
      }),
    )
    await flushPromises()

    // Showcase homepage features dedicated vertical scroll container, capability cards, 4-step usage guide & 10-category matrix
    expect(wrapper.find('.showcase-home[data-scroll-container="true"]').exists()).toBe(true)
    expect(wrapper.find('.scroll-progress-track').exists()).toBe(true)
    expect(wrapper.text()).toContain('六大核心能力，覆盖 API 全生命周期测试')
    expect(wrapper.text()).toContain('四步跑通从接口导入到可追溯验收')
    expect(wrapper.text()).toContain('十类测试进入验收，各自具备明确通过证据')
    expect(wrapper.findAll('.cap-card')).toHaveLength(6)
    expect(wrapper.findAll('.workflow-card')).toHaveLength(4)
    expect(wrapper.findAll('.cat-showcase-card')).toHaveLength(10)

    // Clicking the 实时测试 showcase capability card navigates to /long-connection
    const realtimeBtn = wrapper.findAll('.cap-action-btn').find(b => b.text().includes('进入实时测试'))
    expect(realtimeBtn).toBeTruthy()
    await realtimeBtn!.trigger('click')
    expect(routerPush).toHaveBeenCalledWith('/long-connection')

    expect(wrapper.text()).toContain('CRM 客户中心')
    expect(wrapper.text()).not.toContain('v2')
    expect(wrapper.text()).toContain('目标 URL')
    expect(wrapper.text()).toContain('不通过')
    expect(wrapper.text()).toContain('1 条用例待复核')

    await wrapper.find('.project-card').trigger('click')
    expect(routerPush).toHaveBeenCalledWith('/projects/proj-crm-1')

    await wrapper.find('[data-testid="btn-import-openapi"]').trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('载入 CRM 双后端完整示例（Java + Python）')

    const sampleBtn = wrapper
      .findAll('button')
      .find(b => b.text().includes('载入 CRM 双后端完整示例（Java + Python）'))
    expect(sampleBtn).toBeTruthy()
    await sampleBtn!.trigger('click')

    await wrapper.find('[data-testid="btn-preview-import"]').trigger('click')
    await flushPromises()

    expect(wbMocks.previewOpenApiImport).toHaveBeenCalledTimes(1)
    expect(wrapper.text()).toContain('接口总数 3')
    expect(wrapper.text()).toContain('待核对 1')

    await wrapper.find('[data-testid="btn-commit-import"]').trigger('click')
    await flushPromises()

    expect(wbMocks.commitOpenApiImport).toHaveBeenCalledTimes(1)
    expect(routerPush).toHaveBeenCalledWith('/projects/proj-new-2')
  })

  it('ProjectWorkbenchView supports Hoppscotch try-run, scenario variable chain inspection, Agent drafts, and acceptance report drilldown', async () => {
    const pinia = createPinia()
    setActivePinia(pinia)
    routeState.path = '/projects/proj-crm-1'
    routeState.params = { projectId: 'proj-crm-1' }

    const tryRunResp: TryRunResponse = {
      mode: 'endpoint',
      status: 'passed',
      origin: 'http://127.0.0.1:18080',
      engine: 'native',
      duration_ms: 35,
      stacktrace_leaks: [],
      error_kind: null,
      executions: [
        {
          id: 'try-1',
          status: 'passed',
          http_status: 200,
          response_time_ms: 35,
          error_kind: null,
          assertions: [
            {
              index: 0,
              kind: 'status',
              passed: true,
              message: 'HTTP 200',
              pointer: '',
              actual: 200,
              actual_present: true,
              actual_type: 'int',
              actual_truncated: false,
            },
            {
              index: 1,
              kind: 'json_exists',
              passed: true,
              message: '/data/list 存在',
              pointer: '/data/list',
              actual: [{ id: 'cust-101' }],
              actual_present: true,
              actual_type: 'array',
              actual_truncated: false,
            },
          ],
          extracted: [],
          response: {
            status: 200,
            headers: { 'content-type': 'application/json' },
            body: '{"code":"0","data":{"list":[{"id":"cust-101"}]}}',
            body_truncated: false,
          },
        },
      ],
    }
    wbMocks.projectTryRun.mockResolvedValue(tryRunResp)
    wbMocks.generateProjectDrafts.mockResolvedValue({
      used_agent: false,
      warnings: [],
      data_samples: {},
      drafts: SAMPLE_CASES,
    })

    const wrapper = track(
      mount(ProjectWorkbenchView, {
        global: {
          plugins: [pinia],
          stubs: { Teleport: true, TaskChat: true, RouterLink: true },
        },
      }),
    )
    await flushPromises()

    // Workbench defaults directly to Multi-URL view with unified 导入, 新建项目, NO 3 mode tabs, NO 生效 Skill strip, and NO history rail
    expect(wrapper.text()).toContain('CRM 客户中心')
    expect(wrapper.text()).toContain('目标 URL')
    expect(wrapper.text()).toContain('CRM 节点 A')
    expect(wrapper.text()).toContain('CRM 节点 B')
    expect(wrapper.text()).toContain('待绑定')
    expect(wrapper.find('[data-testid="btn-new-project"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="btn-import-unified"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="tab-live"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="tab-acceptance"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="tab-studio"]').exists()).toBe(false)
    expect(wrapper.find('.active-skills-strip').exists()).toBe(false)
    expect(wrapper.find('[data-testid="project-history-rail"]').exists()).toBe(false)
    expect(wrapper.text()).not.toContain('生效 Skill：')
    expect(wrapper.findAll('[data-testid="url-group-card"]')).toHaveLength(2)

    // Creating a brand new project inside the workbench persists via createProject and routes to it
    endpointMocks.createProject.mockResolvedValueOnce({
      id: 'proj-created-99',
      name: '新空白联调项目',
      description: '从工作台新建',
      created_at: '2026-12-04T08:00:00Z',
    })
    await wrapper.find('[data-testid="btn-new-project"]').trigger('click')
    await flushPromises()
    await wrapper.find('[data-testid="input-new-project-name"]').setValue('新空白联调项目')
    await wrapper.find('[data-testid="input-new-project-desc"]').setValue('从工作台新建')
    await wrapper.find('[data-testid="btn-confirm-new-project"]').trigger('click')
    await flushPromises()
    expect(endpointMocks.createProject).toHaveBeenCalledWith({
      name: '新空白联调项目',
      description: '从工作台新建',
    })
    expect(routerPush).toHaveBeenCalledWith('/projects/proj-created-99')
  })

  it('allows entering /workbench directly as an empty project when zero projects exist and locks Node B evidence when clicking 让 Agent 解释', async () => {
    const pinia = createPinia()
    setActivePinia(pinia)

    // 1. Zero projects -> enters full Multi-URL workbench directly in empty project mode (no gate)
    routeState.path = '/workbench'
    routeState.params = {}
    wbMocks.listProjectOverviews.mockResolvedValueOnce({
      items: [],
      page: { limit: 80, offset: 0, total: 0 },
    })
    const emptyWrapper = track(
      mount(ProjectWorkbenchView, {
        global: {
          plugins: [pinia],
          stubs: { Teleport: true, TaskChat: true, RouterLink: true },
        },
      }),
    )
    await flushPromises()
    expect(emptyWrapper.find('[data-testid="workbench-project-gate"]').exists()).toBe(false)
    expect(emptyWrapper.find('[data-testid="empty-project-state"]').exists()).toBe(true)
    expect(emptyWrapper.find('[data-testid="project-switcher"]').exists()).toBe(false)
    expect(emptyWrapper.text()).not.toContain('空项目')
    expect(emptyWrapper.find('[data-testid="btn-new-project"]').exists()).toBe(true)
    expect(emptyWrapper.find('[data-testid="btn-import-unified"]').exists()).toBe(true)
    expect(emptyWrapper.find('[data-testid="wb-xiaoy-pane"]').exists()).toBe(true)

    // 2. With multi-URL run (Node A 200 vs Node B 500), clicking 让 Agent 解释 on Node B injects exact Node B evidence
    routeState.path = '/projects/proj-crm-1'
    routeState.params = { projectId: 'proj-crm-1' }
    wbMocks.getAcceptanceRun.mockResolvedValueOnce({
      ...SAMPLE_RUN_DETAIL,
      applied_skills: [
        {
          id: 'sk-sys-1',
          scope: 'system',
          slug: 'system-default-api-testing',
          name: '系统默认 API 测试方法',
          description: '默认测试方法',
          content: '## 测试边界',
          sha256: 'abc12345',
        },
      ],
      url_summaries: [
        {
          target_url_id: 'tgt-order-a',
          service_key: 'default',
          service_name: 'CRM 客户中心',
          label: 'CRM 节点 A',
          base_url: 'http://127.0.0.1:18080',
          status: 'completed',
          verdict: 'passed',
          passed: 1,
          failed: 0,
          skipped: 0,
          insufficient_evidence: 0,
          total_cases: 1,
          endpoint_count: 1,
          endpoints: [
            {
              endpoint_key: 'GET /api/customer/list',
              method: 'GET',
              path: '/api/customer/list',
              summary: '客户搜索',
              status: 'passed',
              http_status: 200,
              passed: 1,
              failed: 0,
              skipped: 0,
              insufficient_evidence: 0,
              cases: [
                {
                  case_id: 'case-1',
                  case_name: '客户搜索正向校验',
                  category: 'functional',
                  status: 'passed',
                  http_status: 200,
                  latency_ms: 18,
                  error_kind: null,
                  rounds: [
                    {
                      round_index: 0,
                      status: 'passed',
                      http_status: 200,
                      latency_ms: 18,
                      error_kind: null,
                      assertions: [
                        { kind: 'status', pointer: '', expected: 200, actual: 200, passed: true, message: 'ok' },
                      ],
                    },
                  ],
                },
              ],
            },
          ],
        },
        {
          target_url_id: 'tgt-order-b',
          service_key: 'default',
          service_name: 'CRM 客户中心',
          label: 'CRM 节点 B',
          base_url: 'http://127.0.0.1:18081',
          status: 'completed',
          verdict: 'failed',
          passed: 0,
          failed: 1,
          skipped: 0,
          insufficient_evidence: 0,
          total_cases: 1,
          endpoint_count: 1,
          endpoints: [
            {
              endpoint_key: 'GET /api/customer/list',
              method: 'GET',
              path: '/api/customer/list',
              summary: '客户搜索',
              status: 'failed',
              http_status: 500,
              passed: 0,
              failed: 1,
              skipped: 0,
              insufficient_evidence: 0,
              cases: [
                {
                  case_id: 'case-1',
                  case_name: '客户搜索正向校验',
                  category: 'functional',
                  status: 'failed',
                  http_status: 500,
                  latency_ms: 42,
                  error_kind: null,
                  rounds: [
                    {
                      round_index: 1,
                      status: 'failed',
                      http_status: 500,
                      latency_ms: 42,
                      error_kind: null,
                      assertions: [
                        { kind: 'status', pointer: '', expected: 200, actual: 500, passed: false, message: 'HTTP 500' },
                      ],
                    },
                  ],
                },
              ],
            },
          ],
        },
      ],
    })

    const askSpy = vi.fn()
    const wbWrapper = track(
      mount(ProjectWorkbenchView, {
        global: {
          plugins: [pinia],
          stubs: {
            Teleport: true,
            RouterLink: true,
            TaskChat: {
              template: '<div class="task-chat-stub"><slot name="context-banner" /></div>',
              methods: { askPrompt: askSpy },
            },
          },
        },
      }),
    )
    await flushPromises()

    const nodeBCard = wbWrapper.find('[data-target-url-id="tgt-order-b"]')
    expect(nodeBCard.exists()).toBe(true)
    expect(nodeBCard.text()).toContain('HTTP 500')

    const nodeBAskBtn = nodeBCard.find('[data-endpoint-key="GET /api/customer/list"] [data-testid="btn-ask-xiaoy"]')
    expect(nodeBAskBtn.exists()).toBe(true)
    await nodeBAskBtn.trigger('click')
    await flushPromises()

    const banner = wbWrapper.find('[data-testid="xiaoy-context-banner"]')
    expect(banner.exists()).toBe(true)
    expect(banner.text()).toContain('CRM 节点 B')
    expect(banner.text()).toContain('http://127.0.0.1:18081')
    expect(banner.text()).toContain('GET /api/customer/list')
    expect(banner.text()).toContain('Round 1')
    expect(banner.text()).toContain('HTTP 500')
    expect(askSpy).toHaveBeenCalledTimes(1)
    expect(askSpy.mock.calls[0][0]).toContain('http://127.0.0.1:18081')

    // Redundant bottom PerUrlAcceptanceView is removed; only final statistical charts render at the bottom below MultiUrlResultsFeed
    expect(wbWrapper.find('[data-testid="per-url-acceptance-view"]').exists()).toBe(false)
    const centerChildren = wbWrapper.find('[data-testid="workbench-center-scroll"]').element.children
    expect(centerChildren[0].getAttribute('data-testid')).toBe('multi-url-feed')
    expect(centerChildren[1].getAttribute('data-testid')).toBe('test-result-charts')

    // Minimalist per-endpoint result pill + clean case list rows (full assertions & rounds open in detail modal)
    expect(nodeBCard.find('[data-testid="ep-case-progress"]').text()).toContain('0/1')

    const caseList = nodeBCard.find('[data-testid="endpoint-cases-list"]')
    expect(caseList.exists()).toBe(true)
    const caseRows = caseList.findAll('[data-testid="endpoint-case-row"]')
    expect(caseRows).toHaveLength(1)
    expect(caseRows[0].text()).toContain('客户搜索正向校验')
    expect(caseRows[0].text()).toContain('500')
    expect(caseRows[0].text()).toContain('42ms')
    expect(caseRows[0].text()).toContain('失败')

    // Clicking the case row directly opens clean modal with full assertions & rounds (and lets user trigger Agent or 单独测试 from modal)
    await caseRows[0].trigger('click')
    await flushPromises()
    const caseModal = wbWrapper.find('[data-testid="case-detail-modal"]')
    expect(caseModal.exists()).toBe(true)
    expect(caseModal.text()).toContain('Round 1')
    expect(caseModal.text()).toContain('期望')
    expect(caseModal.text()).toContain('→')
    expect(caseModal.text()).toContain('实际')
    expect(caseModal.text()).toContain('200')
    expect(caseModal.text()).toContain('500')
    expect(wbWrapper.find('[data-testid="btn-modal-solo-test"]').text()).toContain('单独测试')

    // Trailing button on each case row is now 「单独测试」 and opens confirmation modal before navigating
    expect(caseRows[0].find('[data-testid="btn-case-detail"]').exists()).toBe(false)
    const soloBtn = caseRows[0].find('[data-testid="btn-case-solo-test"]')
    expect(soloBtn.exists()).toBe(true)
    expect(soloBtn.text()).toContain('单独测试')
    await soloBtn.trigger('click')
    await flushPromises()
    const soloConfirmModal = wbWrapper.find('[data-testid="solo-test-confirm-modal"]')
    expect(soloConfirmModal.exists()).toBe(true)
    expect(soloConfirmModal.text()).toContain('是否跳转到接口测试页进行单独测试？')
    await wbWrapper.find('[data-testid="btn-cancel-solo-test"]').trigger('click')
    await flushPromises()
    expect(wbWrapper.find('[data-testid="solo-test-confirm-modal"]').exists()).toBe(false)

    // Minimalist bottom analytics opens matrix & deduplicated failure causes inside detail modal on click
    const chartDetailBtn = wbWrapper.find('[data-testid="btn-charts-details"]')
    expect(chartDetailBtn.exists()).toBe(true)
    await chartDetailBtn.trigger('click')
    await flushPromises()

    const matrixPanel = wbWrapper.find('[data-testid="chart-matrix"]')
    expect(matrixPanel.exists()).toBe(true)
    expect(matrixPanel.text()).toContain('节点差异')
    expect(matrixPanel.text()).toContain('HTTP 200')
    expect(matrixPanel.text()).toContain('HTTP 500')

    const failurePanel = wbWrapper.find('[data-testid="chart-failure-causes"]')
    expect(failurePanel.exists()).toBe(true)
    expect(failurePanel.text()).toContain('HTTP 状态码不符')
    expect(failurePanel.text()).toContain('CRM 节点 B')
  })

  it('keeps generated and tested cases while a partial run generates only missing cases', async () => {
    routeState.path = '/projects/proj-crm-1'
    const [generated, tested, missing] = SAMPLE_ENDPOINTS
    const saved = [
      { ...SAMPLE_CASES[0], id: 'case-login', endpoint_key: generated.key },
      SAMPLE_CASES[0],
    ]
    wbMocks.listProjectCases.mockResolvedValue(saved)
    const wrapper = track(
      mount(ProjectWorkbenchView, {
        global: { plugins: [createPinia()], stubs: { Teleport: true, TaskChat: true } },
      }),
    )
    await flushPromises()
    const chat = wrapper.findComponent(TaskChat).vm
    const feed = wrapper.findComponent({ name: 'MultiUrlResultsFeed' })
    const target = 'tgt-order-a'
    chat.$emit('workbench-case-result', {
      target_url_id: target, endpoint_key: tested.key, case_id: saved[1].id, status: 'passed',
    })
    await flushPromises()
    expect(feed.props('cases')).toEqual(saved)
    const progress = {
      phase: 'generating' as const, endpoint_key: missing.key, status: 'generating' as const,
      generated_count: 1, target_count: 3,
    }
    chat.$emit('endpoint-progress', progress)
    await flushPromises()
    expect(feed.props('endpointProgress')).toEqual({ [missing.key]: progress })
    expect(feed.props('cases')).toEqual(saved)
    expect(feed.props('urlSummaries')).toMatchObject({
      [target]: { endpoints: [{ endpoint_key: tested.key, cases: [{ status: 'passed' }] }] },
    })

    for (const ep of [generated, tested]) {
      chat.$emit('endpoint-progress', {
        phase: 'testing', endpoint_key: ep.key, target_url_id: target, status: 'testing', done_cases: 0,
      })
    }
    await flushPromises()
    expect(feed.props('cases')).toEqual(saved)
  })

  it('lists uploaded docs chronologically, filters checked endpoints, renders SVG charts, and fills quick prompts without auto-sending', async () => {
    const pinia = createPinia()
    setActivePinia(pinia)
    routeState.path = '/projects/proj-crm-1'
    routeState.params = { projectId: 'proj-crm-1' }

    const doc1: CatalogVersionSummary = {
      ...SAMPLE_CATALOG_SUMMARY,
      id: 'cat-v1',
      version: 1,
      source_label: 'orders-api.yaml',
      title: '订单文档',
      endpoint_count: 2,
    }
    const doc2: CatalogVersionSummary = {
      ...SAMPLE_CATALOG_SUMMARY,
      id: 'cat-v2',
      version: 2,
      source_label: 'users-api.yaml',
      title: '用户文档',
      endpoint_count: 3,
    }
    wbMocks.listProjectCatalogs.mockResolvedValueOnce([doc2, doc1])
    wbMocks.getAcceptanceRun.mockResolvedValueOnce({
      ...SAMPLE_RUN_DETAIL,
      summary_metrics: {
        ...SAMPLE_RUN_DETAIL.summary_metrics,
        subagent: {
          subagent_role: 'case_generator_subagent',
          used_llm: false,
          endpoint_count: 2,
          generated_case_count: 4,
          reused_case_count: 1,
          total_cases_ready: 5,
          duration_ms: 14.2,
          summary: '子 Agent（契约规则批量合成）已为 2 个选定接口就绪 5 条用例。',
        },
        result_highlights: {
          run_name: '多节点协同测试',
          verdict: 'failed',
          overall: {
            total_cases: 4,
            passed: 3,
            failed: 1,
            skipped: 0,
            insufficient_evidence: 0,
            pass_rate_pct: 75,
            url_count: 2,
          },
          latency_stats: { avg_ms: 28.5, p95_ms: 42, max_ms: 42, count: 4 },
          per_url_highlights: [
            {
              target_url_id: 'tgt-order-a',
              service_name: 'CRM 客户中心',
              label: 'CRM 节点 A',
              base_url: 'http://127.0.0.1:18080',
              verdict: 'passed',
              passed: 2,
              failed: 0,
              skipped: 0,
              insufficient_evidence: 0,
              avg_latency_ms: 15,
            },
            {
              target_url_id: 'tgt-order-b',
              service_name: 'CRM 客户中心',
              label: 'CRM 节点 B',
              base_url: 'http://127.0.0.1:18081',
              verdict: 'failed',
              passed: 1,
              failed: 1,
              skipped: 0,
              insufficient_evidence: 0,
              avg_latency_ms: 42,
            },
          ],
          endpoint_latencies: [
            {
              target_url_id: 'tgt-order-a',
              target_label: 'CRM 节点 A',
              base_url: 'http://127.0.0.1:18080',
              endpoint_key: 'GET /api/customer/list',
              method: 'GET',
              path: '/api/customer/list',
              status: 'passed',
              http_status: 200,
              avg_latency_ms: 15,
            },
            {
              target_url_id: 'tgt-order-b',
              target_label: 'CRM 节点 B',
              base_url: 'http://127.0.0.1:18081',
              endpoint_key: 'GET /api/customer/list',
              method: 'GET',
              path: '/api/customer/list',
              status: 'failed',
              http_status: 500,
              avg_latency_ms: 42,
            },
          ],
          cross_node_divergences: [
            {
              endpoint_key: 'GET /api/customer/list',
              nodes: [
                { label: 'CRM 节点 A', base_url: 'http://127.0.0.1:18080', status: 'passed', http_status: 200 },
                { label: 'CRM 节点 B', base_url: 'http://127.0.0.1:18081', status: 'failed', http_status: 500 },
              ],
            },
          ],
          top_failures: [],
        },
      },
      url_summaries: [
        {
          target_url_id: 'tgt-order-a',
          service_key: 'default',
          service_name: 'CRM 客户中心',
          label: 'CRM 节点 A',
          base_url: 'http://127.0.0.1:18080',
          status: 'completed',
          verdict: 'passed',
          passed: 2,
          failed: 0,
          skipped: 0,
          insufficient_evidence: 0,
          total_cases: 2,
          endpoint_count: 2,
          endpoints: [],
        },
      ],
    })

    const wbWrapper = track(
      mount(ProjectWorkbenchView, {
        global: {
          plugins: [pinia],
          stubs: { Teleport: true, RouterLink: true, TaskChat: true },
        },
      }),
    )
    await flushPromises()

    // 1. Catalog version dropdown is removed; uploaded docs live inside .wb-topbar beside 导入, and TargetUrlBar is single-row with no manual Add button
    expect(wbWrapper.find('select.ver-select').exists()).toBe(false)
    expect(wbWrapper.find('[data-testid="btn-add-target-url"]').exists()).toBe(false)
    expect(wbWrapper.find('[data-testid="target-url-single-row"]').exists()).toBe(true)
    const topbar = wbWrapper.find('.wb-topbar')
    expect(topbar.find('[data-testid="btn-import-unified"]').exists()).toBe(true)
    expect(topbar.find('[data-testid="uploaded-docs-bar"]').exists()).toBe(true)
    const docItems = topbar.findAll('[data-testid="uploaded-doc-item"]')
    expect(docItems).toHaveLength(2)
    expect(docItems[0].text()).toContain('#1')
    expect(docItems[0].text()).toContain('orders-api.yaml')
    expect(docItems[1].text()).toContain('#2')
    expect(docItems[1].text()).toContain('users-api.yaml')

    // 2. Minimalist 2x2 multi-chart SVG dashboard: single-row summary strip + Donut + HTTP Column + Lollipop Latency (P95) + Dimension/Nodes chart + on-demand detail modal
    const charts = wbWrapper.find('[data-testid="test-result-charts"]')
    expect(charts.exists()).toBe(true)
    expect(charts.find('[data-testid="charts-summary-strip"]').text()).toContain('75%')
    expect(charts.find('[data-testid="chart-donut"] svg').exists()).toBe(true)
    expect(charts.find('[data-testid="chart-http-status"] svg').exists()).toBe(true)
    expect(charts.find('[data-testid="chart-latency"] svg').exists()).toBe(true)
    expect(charts.find('[data-testid="chart-latency"]').text()).toContain('P95')
    expect(charts.find('[data-testid="chart-dimension"] svg').exists()).toBe(true)
    await charts.find('[data-testid="btn-charts-details"]').trigger('click')
    await flushPromises()
    expect(charts.find('[data-testid="multi-agent-pipeline"]').text()).toContain('子 Agent 生成 5 条用例')

    // 3. Topbar no longer exposes 「开始项目测试」; testing entry is ONE merged quick button filling input (user sends)
    expect(wbWrapper.find('[data-testid="btn-start-project-test"]').exists()).toBe(false)
    const wbChat = wbWrapper.findComponent(TaskChat)
    const wbQuickPrompts = wbChat.props('quickPrompts') as Array<{
      id: string
      label: string
      prompt: string
      autoSend?: boolean
      primary?: boolean
    }>
    const mainPrompt = wbQuickPrompts.find(p => p.id === 'start-collaborative-test')
    expect(mainPrompt).toBeDefined()
    expect(mainPrompt?.label).toBe('测试选中接口')
    expect(mainPrompt?.primary).toBe(true)
    expect(mainPrompt?.autoSend).toBe(false)
    expect(mainPrompt?.prompt).toContain('复用已有用例')
    expect(mainPrompt?.prompt).toContain('未生成用例')
    expect(mainPrompt?.prompt).toContain('不重复测试用例')
    expect(wbQuickPrompts.find(p => p.id === 'step-1-generate-cases')).toBeUndefined()
    expect(wbQuickPrompts.find(p => p.id === 'step-2-execute-tests')).toBeUndefined()

    // Unchecking 1 endpoint under Node A & toggling 「允许写入」 propagates to Agent's TaskChat currentTest context
    const nodeA = wbWrapper.find('[data-target-url-id="tgt-order-a"]')
    const epCheckboxes = nodeA.findAll('[data-testid="endpoint-checkbox"]')
    expect(epCheckboxes.length).toBe(3)
    await epCheckboxes[0].setValue(false)
    await flushPromises()
    expect(nodeA.find('[data-testid="url-ep-sel-count"]').text()).toContain('2/3')

    const ctxAfterUncheck = wbChat.props('currentTest') as Record<string, unknown>
    const byUrlAfterUncheck = ctxAfterUncheck.selected_endpoints_by_url as Record<string, string[]>
    expect(byUrlAfterUncheck['tgt-order-a']).toHaveLength(2)
    expect(byUrlAfterUncheck['tgt-order-a']).not.toContain('POST /api/user/login')
    expect(ctxAfterUncheck.allow_writes).toBe(false)

    const writeToggle = wbWrapper.find('[data-testid="toggle-allow-writes"] input')
    expect(writeToggle.exists()).toBe(true)
    await writeToggle.setValue(true)
    await flushPromises()
    const ctxAfterWriteToggle = wbChat.props('currentTest') as Record<string, unknown>
    expect(ctxAfterWriteToggle.allow_writes).toBe(true)

    // 4. TaskChat quick prompts without autoSend fill textarea without auto-sending
    const chatWrapper = track(
      mount(TaskChat, {
        props: {
          scope: 'workbench',
          executionId: null,
          quickPrompts: [
            {
              id: 'compare-nodes',
              label: '对比多节点差异',
              prompt: '请对比选中的 2 个节点差异，补充要求：',
              primary: true,
            },
          ],
        },
        global: { plugins: [pinia] },
      }),
    )
    await flushPromises()
    const chip = chatWrapper.find('[data-testid="quick-prompt-chip"]')
    expect(chip.exists()).toBe(true)
    expect(chip.text()).toContain('对比多节点差异')
    await chip.trigger('click')
    await flushPromises()
    const textarea = chatWrapper.find('[data-testid="chat-input"]')
    expect((textarea.element as HTMLTextAreaElement).value).toBe('请对比选中的 2 个节点差异，补充要求：')
    // Must NOT auto-send (no user turn rendered yet)
    expect(chatWrapper.findAll('.chat-turn')).toHaveLength(0)

    // 5. ProjectImportModal places the real import button to the right of the project dropdown & compacts sample buttons
    const importModalWrapper = track(
      mount(ProjectImportModal, {
        props: {
          open: true,
          mode: 'openapi',
          projects: SAMPLE_OVERVIEW,
          defaultProjectId: 'proj-crm-1',
        },
        global: {
          plugins: [pinia],
          stubs: { Teleport: true },
        },
      }),
    )
    await flushPromises()
    const importRow = importModalWrapper.find('[data-testid="project-import-row"]')
    expect(importRow.exists()).toBe(true)
    expect(importRow.find('select').exists()).toBe(true)
    expect(importRow.find('select').text()).not.toContain('当前 v')
    expect(importRow.find('[data-testid="btn-choose-doc-file"]').exists()).toBe(true)
    expect(importModalWrapper.find('[data-testid="btn-sample-crm"]').classes()).toContain('sample-mini-btn')
    // Fake 9101/9102 multi-service sample button was removed; only the full dual-backend CRM sample remains
    expect(importModalWrapper.find('[data-testid="btn-sample-multi"]').exists()).toBe(false)

    // 6. ProjectSkillModal enforces single active Skill via radio buttons across multiple saved Skills
    const skillModalWrapper = track(
      mount(ProjectSkillModal, {
        props: {
          open: true,
          projectId: 'proj-crm-1',
          overview: {
            project_id: 'proj-crm-1',
            system_skills: [
              {
                id: 'sk-sys-1',
                scope: 'system',
                project_id: null,
                slug: 'default-sys',
                name: '系统默认测试方法',
                description: '默认',
                content: '默认内容',
                enabled: true,
                is_default: true,
                sha256: 'aaa',
                created_at: '2026-12-04T00:00:00Z',
                updated_at: '2026-12-04T00:00:00Z',
              },
            ],
            project_skills: [
              {
                id: 'sk-proj-1',
                scope: 'project',
                project_id: 'proj-crm-1',
                slug: 'proj-1',
                name: '项目规则 A',
                description: '规则 A',
                content: '内容 A',
                enabled: true,
                is_default: false,
                sha256: 'bbb',
                created_at: '2026-12-04T00:00:00Z',
                updated_at: '2026-12-04T00:00:00Z',
              },
              {
                id: 'sk-proj-2',
                scope: 'project',
                project_id: 'proj-crm-1',
                slug: 'proj-2',
                name: '项目规则 B',
                description: '规则 B',
                content: '内容 B',
                enabled: true,
                is_default: false,
                sha256: 'ccc',
                created_at: '2026-12-04T00:00:00Z',
                updated_at: '2026-12-04T00:00:00Z',
              },
            ],
            bound_skill_ids: ['sk-proj-1'],
            active_skills: [
              {
                id: 'sk-proj-1',
                scope: 'project',
                project_id: 'proj-crm-1',
                slug: 'proj-1',
                name: '项目规则 A',
                description: '规则 A',
                content: '内容 A',
                enabled: true,
                is_default: false,
                sha256: 'bbb',
                created_at: '2026-12-04T00:00:00Z',
                updated_at: '2026-12-04T00:00:00Z',
              },
            ],
          },
        },
        global: {
          plugins: [pinia],
          stubs: { Teleport: true, RouterLink: true },
        },
      }),
    )
    await flushPromises()
    const radios = skillModalWrapper.findAll('[data-testid="skill-radio-input"]')
    expect(radios).toHaveLength(3)
    expect((radios[1].element as HTMLInputElement).checked).toBe(true)
    await radios[2].setValue(true)
    await flushPromises()
    wbMocks.updateProjectSkillBindings.mockResolvedValueOnce({
      project_id: 'proj-crm-1',
      system_skills: [],
      project_skills: [],
      bound_skill_ids: ['sk-proj-2'],
      active_skills: [{ id: 'sk-proj-2', name: '项目规则 B' }],
    })
    await skillModalWrapper.find('[data-testid="btn-save-skill-bindings"]').trigger('click')
    await flushPromises()
    expect(wbMocks.updateProjectSkillBindings).toHaveBeenCalledWith('proj-crm-1', ['sk-proj-2'])

    // 7. AiMarkdown renders Markdown tables, Mermaid pie/xychart/flowchart/sequence, and JSON charts as inline SVGs
    const mdText = [
      '### 综合测试汇总',
      '| 节点 | 通过 | 失败 |',
      '| --- | --- | --- |',
      '| 节点 A | **3** | 0 |',
      '| 节点 B | 1 | **2** |',
      '',
      '```mermaid',
      'pie title 执行分布',
      '    "通过" : 4',
      '    "失败" : 2',
      '```',
      '',
      '```mermaid',
      'xychart-beta',
      '    title "各节点耗时(ms)"',
      '    x-axis ["节点A", "节点B"]',
      '    bar [18, 42]',
      '```',
      '',
      '```mermaid',
      'flowchart LR',
      '    A[子Agent生成] --> B[Agent执行] --> C[要点总结]',
      '```',
      '',
      '```chart',
      '{"type":"bar","title":"接口状态统计","labels":["200","500"],"values":[5,1]}',
      '```',
    ].join('\n')
    const mdWrapper = track(mount(AiMarkdown, { props: { text: mdText } }))
    await flushPromises()
    expect(mdWrapper.find('[data-testid="md-table"]').exists()).toBe(true)
    expect(mdWrapper.findAll('[data-testid="md-table"] tbody tr')).toHaveLength(2)
    const chartCards = mdWrapper.findAll('[data-testid="md-chart-card"]')
    expect(chartCards).toHaveLength(4)
    expect(chartCards.map(c => c.attributes('data-chart-kind'))).toEqual(['pie', 'xy', 'flow', 'xy'])
    expect(mdWrapper.findAll('[data-testid="md-chart-svg"]')).toHaveLength(4)
  })

  it('ships full 12-endpoint dual-backend CRM sample and removes version diff controls', async () => {
    const { SAMPLE_CRM_OPENAPI_YAML } =
      await vi.importActual<typeof import('@/api/workbench')>('@/api/workbench')
    const { CONSOLE_SAMPLES } = await import('@/lib/consoleHelpers')
    const { STREAM_SAMPLES } = await import('@/lib/streamTimeline')

    const parsed = JSON.parse(SAMPLE_CRM_OPENAPI_YAML) as {
      'x-services': Array<{ key: string; name: string; servers: Array<{ url: string }> }>
      paths: Record<string, Record<string, unknown>>
    }
    const serverUrls = parsed['x-services'].flatMap(s => s.servers.map(srv => srv.url))
    expect(serverUrls).toEqual(['http://127.0.0.1:8081', 'http://127.0.0.1:8002'])
    const httpMethods = new Set(['get', 'post', 'put', 'delete', 'patch', 'head', 'options'])
    let endpointCount = 0
    for (const methods of Object.values(parsed.paths)) {
      for (const m of Object.keys(methods)) {
        if (httpMethods.has(m.toLowerCase())) endpointCount += 1
      }
    }
    // Java 8081 (9 endpoints including /api/ws/chat) + Python 8002 (3 endpoints) = 12 endpoints
    expect(endpointCount).toBe(12)
    expect(SAMPLE_CRM_OPENAPI_YAML).not.toContain('123456')

    // Console samples cover both CRM Java (8081) and Python RAG (8002)
    expect(CONSOLE_SAMPLES.some(s => s.url.includes('127.0.0.1:8081'))).toBe(true)
    expect(CONSOLE_SAMPLES.some(s => s.url.includes('127.0.0.1:8002'))).toBe(true)
    // Stream samples target live CRM Java WS on 8081 with real data messages
    expect(STREAM_SAMPLES.every(s => s.url.startsWith('ws://127.0.0.1:8081/api/ws/chat'))).toBe(true)
    expect(STREAM_SAMPLES.every(s => s.scheduled.trim().length > 0)).toBe(true)
  })

  it('ProjectsHomeView caps displayed project cards at 6 and navigates to /history?tab=projects via 全部 button', async () => {
    const eightProjects: ProjectCardOverview[] = Array.from({ length: 8 }, (_, idx) => ({
      id: `proj-${idx + 1}`,
      name: `项目 ${idx + 1}`,
      description: `说明 ${idx + 1}`,
      created_at: '2026-12-05T00:00:00Z',
      endpoint_count: idx + 2,
      pending_endpoints_count: 0,
      latest_catalog_version: 1,
      latest_catalog_title: `目录 ${idx + 1}`,
      latest_source_type: 'openapi',
      latest_imported_at: '2026-12-05T00:00:00Z',
      environments_count: 1,
      cases_count: 3,
      approved_cases_count: 3,
      needs_review_cases_count: 0,
      scenarios_count: 0,
      acceptance_runs_count: 1,
      last_acceptance_run_id: `run-${idx + 1}`,
      last_acceptance_verdict: 'passed',
      last_acceptance_status: 'completed',
      last_acceptance_at: '2026-12-05T00:10:00Z',
      target_urls_count: 1,
      unbound_targets_count: 0,
    }))
    wbMocks.listProjectOverviews.mockResolvedValue({
      items: eightProjects,
      page: { limit: 60, offset: 0, total: 8 },
    })

    const wrapper = track(mount(ProjectsHomeView))
    await flushPromises()

    expect(wrapper.findAll('.project-card')).toHaveLength(6)
    expect(wrapper.find('.workspace-more-bar').exists()).toBe(true)
    expect(wrapper.find('.workspace-more-hint').text()).toContain('前 6 个项目（共 8 个）')

    await wrapper.find('[data-testid="btn-view-all-projects"]').trigger('click')
    expect(routerPush).toHaveBeenCalledWith({ path: '/history', query: { tab: 'projects' } })

    routerPush.mockClear()
    await wrapper.find('[data-testid="btn-view-more-projects"]').trigger('click')
    expect(routerPush).toHaveBeenCalledWith({ path: '/history', query: { tab: 'projects' } })
  })

  it('supports deleting uploaded catalog docs with confirmation and one-click per-service expand/collapse', async () => {
    const MultiUrlResultsFeed = (await import('@/components/workbench/MultiUrlResultsFeed.vue'))
      .default

    // 1. Delete uploaded catalog document via topbar button + confirmation modal
    const cat1: CatalogVersionSummary = {
      id: 'cat-del-1',
      project_id: 'proj-crm-1',
      version: 1,
      source_type: 'openapi',
      source_label: 'crm-java.yaml',
      title: 'CRM Java',
      server_url: 'http://127.0.0.1:8081',
      endpoint_count: 2,
      pending_review_count: 0,
      warnings: [],
      created_at: '2026-12-05T01:00:00Z',
    }
    const cat2: CatalogVersionSummary = {
      id: 'cat-del-2',
      project_id: 'proj-crm-1',
      version: 2,
      source_type: 'openapi',
      source_label: 'crm-rag.yaml',
      title: 'CRM RAG',
      server_url: 'http://127.0.0.1:8002',
      endpoint_count: 1,
      pending_review_count: 0,
      warnings: [],
      created_at: '2026-12-05T02:00:00Z',
    }
    const targetJava = {
      id: 'tgt-java',
      project_id: 'proj-crm-1',
      service_key: 'crm-java',
      service_name: 'CRM Java',
      label: 'CRM Java 8081',
      base_url: 'http://127.0.0.1:8081',
      bound: true,
      selected: true,
      auth_ref: null,
      sort_order: 0,
      endpoint_count: 2,
      created_at: '2026-12-05T01:00:00Z',
      updated_at: '2026-12-05T01:00:00Z',
    }
    const targetRag = {
      id: 'tgt-rag',
      project_id: 'proj-crm-1',
      service_key: 'crm-rag',
      service_name: 'CRM RAG',
      label: 'CRM RAG 8002',
      base_url: 'http://127.0.0.1:8002',
      bound: true,
      selected: true,
      auth_ref: null,
      sort_order: 1,
      endpoint_count: 1,
      created_at: '2026-12-05T02:00:00Z',
      updated_at: '2026-12-05T02:00:00Z',
    }
    const epJava1: CatalogEndpoint = {
      ...SAMPLE_ENDPOINTS[0],
      service_key: 'crm-java',
      service_name: 'CRM Java',
    }
    const epJava2: CatalogEndpoint = {
      ...SAMPLE_ENDPOINTS[0],
      key: 'GET /api/customer/list',
      method: 'GET',
      path: '/api/customer/list',
      summary: '客户列表',
      service_key: 'crm-java',
      service_name: 'CRM Java',
    }
    const epRag: CatalogEndpoint = {
      ...SAMPLE_ENDPOINTS[0],
      key: 'GET /health',
      method: 'GET',
      path: '/health',
      summary: '健康检查',
      service_key: 'crm-rag',
      service_name: 'CRM RAG',
    }

    let currentCatalogs = [cat2, cat1]
    let currentTargets = [targetJava, targetRag]
    wbMocks.listProjectOverviews.mockResolvedValue({
      items: [
        {
          id: 'proj-crm-1',
          name: 'CRM 客户中心',
          description: '',
          created_at: '2026-12-05T00:00:00Z',
          endpoint_count: 3,
          pending_endpoints_count: 0,
          latest_catalog_version: 2,
          latest_catalog_title: 'CRM RAG',
          latest_source_type: 'openapi',
          latest_imported_at: '2026-12-05T02:00:00Z',
          environments_count: 0,
          cases_count: 0,
          approved_cases_count: 0,
          needs_review_cases_count: 0,
          scenarios_count: 0,
          acceptance_runs_count: 0,
          last_acceptance_run_id: null,
          last_acceptance_verdict: null,
          last_acceptance_status: null,
          last_acceptance_at: null,
          target_urls_count: 2,
          unbound_targets_count: 0,
        },
      ],
      page: { limit: 60, offset: 0, total: 1 },
    })
    clientMocks.request.mockImplementation(async (path: string) => {
      if (path === '/api/projects/proj-crm-1') return SAMPLE_PROJECT
      return { items: [], page: { limit: 20, offset: 0, total: 0 } }
    })
    wbMocks.listProjectCatalogs.mockImplementation(async () => currentCatalogs)
    wbMocks.getProjectCatalog.mockImplementation(async (_pid: string, ver?: number) => ({
      ...(ver === 1 ? cat1 : cat2),
      endpoints: ver === 1 ? [epJava1, epJava2] : [epJava1, epJava2, epRag],
      diff_summary: {
        from_version: null,
        to_version: ver ?? 2,
        added_count: 1,
        changed_count: 0,
        removed_count: 0,
        unchanged_count: 0,
        needs_review_count: 0,
        breaking_count: 0,
        impacted_endpoint_keys: [],
        impacted_case_count: 0,
        impacted_scenario_count: 0,
        items: [],
      },
      security_findings: [],
      raw_meta: {},
    }))
    wbMocks.listProjectTargets.mockImplementation(async () => currentTargets)
    wbMocks.listProjectCases.mockResolvedValue([])
    wbMocks.listAcceptanceRuns.mockResolvedValue([])
    wbMocks.listProjectMemories.mockResolvedValue({
      project_id: 'proj-crm-1',
      total: 0,
      active_count: 0,
      items: [],
      preference_presets: [],
    })
    wbMocks.getProjectSkills.mockResolvedValue({
      project_id: 'proj-crm-1',
      system_skills: [],
      project_skills: [],
      bound_skill_ids: [],
      active_skills: [],
    })
    wbMocks.deleteProjectCatalog.mockImplementation(async (_pid: string, ver: number) => {
      currentCatalogs = currentCatalogs.filter(c => c.version !== ver)
      if (ver === 2) currentTargets = [targetJava]
    })

    routeState.path = '/projects/proj-crm-1'
    routeState.params = { projectId: 'proj-crm-1' }
    const wb = track(
      mount(ProjectWorkbenchView, {
        global: { stubs: { teleport: true } },
      }),
    )
    await flushPromises()

    expect(wb.findAll('[data-testid="uploaded-doc-item"]')).toHaveLength(2)
    const deleteBtns = wb.findAll('[data-testid="btn-delete-catalog-doc"]')
    expect(deleteBtns).toHaveLength(2)

    // Delete #2 (crm-rag.yaml, version 2)
    await deleteBtns[1].trigger('click')
    await flushPromises()
    const confirmModal = wb.find('[data-testid="delete-doc-confirm-modal"]')
    expect(confirmModal.exists()).toBe(true)
    expect(confirmModal.text()).toContain('crm-rag.yaml')

    await wb.find('[data-testid="btn-confirm-delete-doc"]').trigger('click')
    await flushPromises()
    expect(wbMocks.deleteProjectCatalog).toHaveBeenCalledWith('proj-crm-1', 2)
    expect(wb.findAll('[data-testid="uploaded-doc-item"]')).toHaveLength(1)
    expect(wb.find('[data-testid="uploaded-doc-item"]').text()).toContain('crm-java.yaml')

    // 2. Per-service one-click expand/collapse button in MultiUrlResultsFeed
    const feed = track(
      mount(MultiUrlResultsFeed, {
        props: {
          projectId: 'proj-crm-1',
          projectName: 'CRM 客户中心',
          checkedTargets: [targetJava, targetRag],
          endpoints: [epJava1, epJava2, epRag],
          cases: [],
          urlSummaries: {},
          selectedEndpointsByUrl: {
            [targetJava.id]: [epJava1.key, epJava2.key],
            [targetRag.id]: [epRag.key],
          },
          activeRunId: null,
          appliedSkills: [],
          runInProgress: false,
        },
        global: { stubs: { teleport: true } },
      }),
    )

    const cards = feed.findAll('[data-testid="url-group-card"]')
    expect(cards).toHaveLength(2)
    const javaToggle = cards[0].find('[data-testid="btn-url-toggle-expand-all"]')
    const ragToggle = cards[1].find('[data-testid="btn-url-toggle-expand-all"]')
    expect(javaToggle.text()).toContain('一键展开')
    expect(ragToggle.text()).toContain('一键展开')
    expect(cards[0].findAll('.cases-panel')).toHaveLength(0)

    // Click Java service's 一键展开 -> expands all 2 Java endpoints only, flips label to 一键收起
    await javaToggle.trigger('click')
    await flushPromises()
    expect(cards[0].findAll('.cases-panel')).toHaveLength(2)
    expect(javaToggle.text()).toContain('一键收起')
    expect(cards[1].findAll('.cases-panel')).toHaveLength(0)
    expect(ragToggle.text()).toContain('一键展开')

    // Collapse one Java endpoint manually -> button flips back to 一键展开
    await cards[0].findAll('.ep-row')[0].trigger('click')
    await flushPromises()
    expect(cards[0].findAll('.cases-panel')).toHaveLength(1)
    expect(javaToggle.text()).toContain('一键展开')

    // Click 一键展开 again -> expands all 2; click 一键收起 -> collapses all 2
    await javaToggle.trigger('click')
    await flushPromises()
    expect(cards[0].findAll('.cases-panel')).toHaveLength(2)
    expect(javaToggle.text()).toContain('一键收起')

    await javaToggle.trigger('click')
    await flushPromises()
    expect(cards[0].findAll('.cases-panel')).toHaveLength(0)
    expect(javaToggle.text()).toContain('一键展开')
  })

  it('supports reviewing, editing, and deleting generated test cases between Step 1 and Step 2', async () => {
    const { default: MultiUrlResultsFeed } = await import(
      '@/components/workbench/MultiUrlResultsFeed.vue'
    )
    const targetJava = {
      id: 'tgt-review-java',
      project_id: 'proj-crm-1',
      service_key: 'crm-java',
      service_name: 'CRM Java 后端',
      label: 'CRM Java 后端',
      base_url: 'http://127.0.0.1:8081',
      bound: true,
      selected: true,
      sort_order: 0,
      source: 'doc',
      auth_ref: null,
      created_at: '2026-12-05T00:00:00Z',
      updated_at: '2026-12-05T00:00:00Z',
    }
    const epCustomer: CatalogEndpoint = {
      key: 'GET /api/customer/list',
      method: 'GET',
      protocol: 'http',
      path: '/api/customer/list',
      service_key: 'crm-java',
      service_name: 'CRM Java 后端',
      summary: '客户分页查询',
      tag: '客户',
      source_file: null,
      source_line: null,
      review_status: 'confirmed',
      auth_required: true,
      parameters: [],
      request_example: null,
      responses: [],
    }
    const generatedCase: ProjectCase = {
      id: 'case-review-1',
      project_id: 'proj-crm-1',
      catalog_version_id: 'cat-1',
      endpoint_key: 'GET /api/customer/list',
      name: '客户分页正向查询',
      description: '子Agent生成',
      category: 'functional',
      approval_status: 'approved',
      basis: 'contract',
      rationale: '验证默认分页',
      source_quote: null,
      version: 1,
      needs_review: false,
      review_reason: '',
      request_spec: {
        method: 'GET',
        protocol: 'http',
        path: '/api/customer/list',
        query: { pageNum: '1', pageSize: '10' },
        headers: {},
        body: null,
        assertions: [{ kind: 'status_code', expected: 200 }],
        extract: [],
        depends_on: [],
        always_run: false,
      },
      tags: ['subagent_batch'],
      created_at: '2026-12-05T00:00:00Z',
      updated_at: '2026-12-05T00:00:00Z',
    }

    const updatedCase: ProjectCase = {
      ...generatedCase,
      name: '人工修改后的客户分页用例',
      version: 2,
      request_spec: {
        ...generatedCase.request_spec,
        query: { pageNum: '2', pageSize: '20' },
      },
    }
    wbMocks.updateProjectCase.mockResolvedValueOnce(updatedCase)
    wbMocks.deleteProjectCase.mockResolvedValueOnce(undefined)

    const feed = track(
      mount(MultiUrlResultsFeed, {
        props: {
          projectId: 'proj-crm-1',
          projectName: 'CRM 客户中心',
          checkedTargets: [targetJava],
          endpoints: [epCustomer],
          cases: [generatedCase],
          urlSummaries: {},
          selectedEndpointsByUrl: { [targetJava.id]: [epCustomer.key] },
          activeRunId: null,
          appliedSkills: [],
          runInProgress: false,
        },
        global: { stubs: { teleport: true } },
      }),
    )

    // Step-completion banner was removed in favor of compact per-endpoint inline progress
    expect(feed.find('[data-testid="case-review-banner"]').exists()).toBe(false)

    // Expand endpoint via exposed helper
    ;(feed.vm as unknown as { expandEndpoints: (keys: string[]) => void }).expandEndpoints([
      epCustomer.key,
    ])
    await flushPromises()

    // Click row's inline edit button -> opens modal straight into edit form
    const editBtn = feed.find('[data-testid="btn-case-edit"]')
    expect(editBtn.exists()).toBe(true)
    await editBtn.trigger('click')
    await flushPromises()

    expect(feed.find('[data-testid="case-edit-form"]').exists()).toBe(true)
    await feed.find('[data-testid="case-edit-name"]').setValue('人工修改后的客户分页用例')
    await feed
      .find('[data-testid="case-edit-query"]')
      .setValue(JSON.stringify({ pageNum: '2', pageSize: '20' }))
    await feed.find('[data-testid="btn-save-case-edit"]').trigger('click')
    await flushPromises()

    expect(wbMocks.updateProjectCase).toHaveBeenCalledTimes(1)
    expect(wbMocks.updateProjectCase).toHaveBeenCalledWith(
      'proj-crm-1',
      'case-review-1',
      expect.objectContaining({
        name: '人工修改后的客户分页用例',
        request_spec: expect.objectContaining({
          query: { pageNum: '2', pageSize: '20' },
        }),
      }),
    )
    expect(feed.emitted('case-updated')?.[0]?.[0]).toEqual(updatedCase)
    // Back to view mode showing spec preview
    expect(feed.find('[data-testid="case-spec-preview"]').exists()).toBe(true)

    // Delete the case with inline confirmation
    await feed.find('[data-testid="btn-modal-delete-case"]').trigger('click')
    await flushPromises()
    await feed.find('[data-testid="btn-modal-confirm-delete-case"]').trigger('click')
    await flushPromises()

    expect(wbMocks.deleteProjectCase).toHaveBeenCalledWith('proj-crm-1', 'case-review-1')
    expect(feed.emitted('case-deleted')?.[0]?.[0]).toBe('case-review-1')
  })

  it('enforces single-slot generating/result exclusivity, pass-count-only pill, checkbox locking, and clear-URL case deletion', async () => {
    const { default: MultiUrlResultsFeed } = await import(
      '@/components/workbench/MultiUrlResultsFeed.vue'
    )
    const { default: SettingsView } = await import('@/views/SettingsView.vue')

    const targetJava = {
      id: 'tgt-slot-java',
      project_id: 'proj-crm-1',
      service_key: 'crm-java',
      service_name: 'CRM Java',
      label: 'CRM Java 8081',
      base_url: 'http://127.0.0.1:8081',
      bound: true,
      selected: true,
      sort_order: 0,
      endpoint_count: 1,
      auth_ref: null,
      created_at: '2026-12-05T00:00:00Z',
      updated_at: '2026-12-05T00:00:00Z',
    }
    const epCustomer: CatalogEndpoint = {
      ...SAMPLE_ENDPOINTS[1],
      service_key: 'crm-java',
      service_name: 'CRM Java',
    }
    const summaryWithPartialFailure = {
      'tgt-slot-java': {
        target_url_id: 'tgt-slot-java',
        service_key: 'crm-java',
        service_name: 'CRM Java',
        label: 'CRM Java 8081',
        base_url: 'http://127.0.0.1:8081',
        status: 'completed',
        verdict: 'failed' as const,
        passed: 5,
        failed: 1,
        skipped: 0,
        insufficient_evidence: 0,
        total_cases: 6,
        endpoint_count: 1,
        endpoints: [
          {
            endpoint_key: epCustomer.key,
            method: 'GET',
            path: '/api/customer/list',
            summary: '客户搜索',
            status: 'failed',
            http_status: 200,
            passed: 5,
            failed: 1,
            skipped: 0,
            insufficient_evidence: 0,
            cases: [
              {
                case_id: 'c-ok',
                case_name: '正常分页',
                category: 'functional',
                status: 'passed',
                http_status: 200,
                latency_ms: 22,
                error_kind: null,
                rounds: [],
              },
            ],
          },
        ],
      },
    }

    // 1. Final result pill shows pass count ONLY ("通过 5/6", never "失败 · 5/6")
    const resultFeed = track(
      mount(MultiUrlResultsFeed, {
        props: {
          projectId: 'proj-crm-1',
          projectName: 'CRM 客户中心',
          checkedTargets: [targetJava],
          endpoints: [epCustomer],
          cases: [],
          urlSummaries: summaryWithPartialFailure,
          selectedEndpointsByUrl: { [targetJava.id]: [epCustomer.key] },
          activeRunId: 'run-1',
          appliedSkills: [],
          runInProgress: false,
          locked: false,
        },
        global: { stubs: { teleport: true } },
      }),
    )
    const pillText = resultFeed.find('[data-testid="ep-case-progress"]').text().trim()
    expect(pillText).toBe('通过 5/6')
    expect(pillText).not.toContain('失败')
    expect(resultFeed.find('.ep-lat').exists()).toBe(true)

    // 2. While generating cases, old latency & old result pill disappear; same slot shows LazyStatusSvg + 生成中…
    await resultFeed.setProps({
      locked: true,
      endpointProgress: {
        [epCustomer.key]: {
          phase: 'generating',
          endpoint_key: epCustomer.key,
          status: 'generating',
          generated_count: 0,
          target_count: 3,
        },
      },
    })
    await flushPromises()
    expect(resultFeed.find('.ep-lat').exists()).toBe(false)
    const genPill = resultFeed.find('[data-testid="ep-case-progress"]')
    expect(genPill.text()).toContain('生成中')
    expect(genPill.text()).not.toContain('5/6')
    expect(genPill.find('[data-testid="lazy-status-svg"]').exists()).toBe(true)
    expect(genPill.find('[data-testid="bouncing-dots"]').exists()).toBe(true)
    expect(genPill.findAll('[data-testid="bouncing-dots"] .lazy-dot')).toHaveLength(3)

    // 3. Checkboxes & per-URL select/clear buttons are disabled while locked
    expect(
      (resultFeed.find('[data-testid="endpoint-checkbox"]').element as HTMLInputElement).disabled,
    ).toBe(true)
    expect(
      (resultFeed.find('[data-testid="btn-url-clear-eps"]').element as HTMLButtonElement).disabled,
    ).toBe(true)

    // 4. SettingsView places Skill & Global Memory under 模型与知识, removes 智能群测, adds 项目工作台 under 测试与引擎
    wbMocks.listGlobalMemories.mockResolvedValue({ total: 0, active_count: 0, items: [] })
    const settingsWrapper = track(
      mount(SettingsView, {
        global: {
          plugins: [createPinia()],
          stubs: {
            Teleport: true,
            LlmSettingsCard: { template: '<div data-testid="stub-llm" />' },
            KnowledgeBaseSettings: { template: '<div data-testid="stub-kb" />' },
            TestSkillSettingsCard: { template: '<div data-testid="stub-skill" />' },
            EngineSettingsCard: { template: '<div data-testid="stub-engine" />' },
            ThemePaletteSettings: { template: '<div data-testid="stub-theme" />' },
          },
        },
      }),
    )
    await flushPromises()
    const modelsPanel = settingsWrapper.find('[data-testid="settings-panel-models"]')
    expect(modelsPanel.find('[data-testid="stub-skill"]').exists()).toBe(true)
    expect(modelsPanel.find('[data-testid="agent-memory-settings-card"]').exists()).toBe(true)

    const testingPanel = settingsWrapper.find('[data-testid="settings-panel-testing"]')
    expect(testingPanel.text()).toContain('项目工作台')
    expect(testingPanel.text()).not.toContain('智能群测')

    // 5. ProjectsHomeView places 「02 · 使用流程」 centered header directly inside #sec-workflow (outside .workflow-band)
    wbMocks.listProjectOverviews.mockResolvedValue({
      items: [],
      page: { limit: 60, offset: 0, total: 0 },
    })
    const homeWrapper = track(mount(ProjectsHomeView))
    await flushPromises()
    const workflowSec = homeWrapper.find('#sec-workflow')
    expect(workflowSec.find(':scope > .screen-header').text()).toContain('02 · 使用流程')
    expect(workflowSec.find('.workflow-band .screen-eyebrow').exists()).toBe(false)
  })

  it('AppSidebar only displays tooltips on mouse hover and never pops up on focus or window return', async () => {
    vi.useFakeTimers()
    try {
      const { default: AppSidebar } = await import('@/components/AppSidebar.vue')
      routeState.path = '/workbench'
      const wrapper = track(
        mount(AppSidebar, {
          global: {
            stubs: {
              RouterLink: {
                template: '<a class="router-link-stub" v-bind="$attrs"><slot /></a>',
              },
            },
          },
        }),
      )
      await flushPromises()

      const navItems = wrapper.findAll('a.nav-item')
      expect(navItems.length).toBeGreaterThan(0)
      const tooltip = wrapper.find('#sidebar-nav-tooltip')

      // Focusing an icon (e.g. when returning to the browser from another program) MUST NOT open tooltip
      await navItems[0].trigger('focus')
      window.dispatchEvent(new Event('focus'))
      vi.advanceTimersByTime(300)
      await flushPromises()
      expect(tooltip.classes()).not.toContain('is-visible')

      // Hovering the icon with the mouse DOES show the tooltip after hover delay
      await navItems[0].trigger('mouseenter')
      vi.advanceTimersByTime(200)
      await flushPromises()
      expect(tooltip.classes()).toContain('is-visible')

      // Leaving the icon hides the tooltip again
      await navItems[0].trigger('mouseleave')
      vi.advanceTimersByTime(150)
      await flushPromises()
      expect(tooltip.classes()).not.toContain('is-visible')
    } finally {
      vi.useRealTimers()
    }
  })

  it('EnvironmentProfileModal keeps only Test Accounts and Basic Env tabs and supports full account CRUD', async () => {
    const { default: EnvironmentProfileModal } = await import(
      '@/components/workbench/EnvironmentProfileModal.vue'
    )
    const initialAccounts = [
      {
        id: 'acct-user-1',
        source: 'user' as const,
        is_active: true,
        identifier_field: 'email',
        identifier: 'admin@elcrms.com',
        has_password: true,
        login_endpoint_key: 'POST /api/user/login',
        register_endpoint_key: null,
        token_header_name: 'token',
        token_prefix: '',
        token_pointer: '/data/token',
        status: 'valid',
        has_active_token: true,
        note: '管理员测试账号',
      },
      {
        id: 'acct-agent-1',
        source: 'agent' as const,
        is_active: false,
        identifier_field: 'email',
        identifier: 'autotest_agent_01@example.com',
        has_password: true,
        login_endpoint_key: 'POST /api/user/login',
        register_endpoint_key: 'POST /api/user/register',
        token_header_name: 'token',
        token_prefix: '',
        token_pointer: '/data/token',
        status: 'unverified',
        has_active_token: false,
        note: 'Agent 自动注册',
      },
    ]

    wbMocks.getProjectConfig.mockResolvedValue({
      project_id: 'proj-crm-1',
      allow_writes: true,
      test_account: initialAccounts[0],
      test_accounts: initialAccounts,
      has_runtime_token: true,
      workbench_selection: {},
      updated_at: '2026-12-06T00:00:00Z',
    })
    wbMocks.createProjectTestAccount.mockResolvedValue({
      project_id: 'proj-crm-1',
      allow_writes: true,
      test_account: {
        ...initialAccounts[0],
        id: 'acct-new-1',
        identifier: 'qa_new@example.com',
        is_active: true,
      },
      test_accounts: [
        { ...initialAccounts[0], is_active: false },
        initialAccounts[1],
        {
          ...initialAccounts[0],
          id: 'acct-new-1',
          identifier: 'qa_new@example.com',
          is_active: true,
        },
      ],
      has_runtime_token: false,
      workbench_selection: {},
      updated_at: '2026-12-06T00:01:00Z',
    })
    wbMocks.deleteProjectTestAccount.mockResolvedValue({
      project_id: 'proj-crm-1',
      allow_writes: true,
      test_account: initialAccounts[0],
      test_accounts: [initialAccounts[0]],
      has_runtime_token: true,
      workbench_selection: {},
      updated_at: '2026-12-06T00:02:00Z',
    })

    const pinia = createPinia()
    setActivePinia(pinia)
    const wrapper = track(
      mount(EnvironmentProfileModal, {
        props: {
          open: false,
          projectId: 'proj-crm-1',
          environments: [SAMPLE_ENV],
          activeEnvironmentId: SAMPLE_ENV.id,
          defaultPathTemplates: ['/api/customer/list'],
          loginEndpointCandidates: ['POST /api/user/login'],
        },
        global: {
          plugins: [pinia],
          stubs: { Teleport: true },
        },
      }),
    )

    await wrapper.setProps({ open: true })
    await flushPromises()

    // Only 2 tabs remain; all 4 legacy unused tabs are removed
    const tabs = wrapper.findAll('[role="tab"]')
    expect(tabs).toHaveLength(2)
    expect(tabs[0].text()).toContain('测试账号')
    expect(tabs[1].text()).toContain('基础环境')
    expect(wrapper.text()).not.toContain('鉴权矩阵')
    expect(wrapper.text()).not.toContain('只读库验证器')
    expect(wrapper.text()).not.toContain('依赖故障替身')
    expect(wrapper.text()).not.toContain('性能与首访')

    // Displays both user-provided and Agent-created accounts
    const items = wrapper.findAll('[data-testid="test-account-item"]')
    expect(items).toHaveLength(2)
    expect(items[0].text()).toContain('用户提供')
    expect(items[0].text()).toContain('admin@elcrms.com')
    expect(items[1].text()).toContain('Agent 创建')
    expect(items[1].text()).toContain('autotest_agent_01@example.com')

    // Add a new account
    await wrapper.find('[data-testid="btn-add-test-account"]').trigger('click')
    await wrapper.find('[data-testid="acct-input-identifier"]').setValue('qa_new@example.com')
    await wrapper.find('[data-testid="acct-input-password"]').setValue('Pass1234')
    await wrapper.find('[data-testid="btn-save-test-account"]').trigger('click')
    await flushPromises()
    expect(wbMocks.createProjectTestAccount).toHaveBeenCalledTimes(1)
    expect(wrapper.findAll('[data-testid="test-account-item"]')).toHaveLength(3)

    // Delete an account via inline confirmation
    await wrapper.findAll('[data-testid="btn-delete-test-account"]')[1].trigger('click')
    await wrapper.find('[data-testid="btn-confirm-delete-test-account"]').trigger('click')
    await flushPromises()
    expect(wbMocks.deleteProjectTestAccount).toHaveBeenCalledTimes(1)
  })

  it('MultiUrlResultsFeed renders arrow-separated assertion cards and per-endpoint streaming states', async () => {
    const { default: MultiUrlResultsFeed } = await import(
      '@/components/workbench/MultiUrlResultsFeed.vue'
    )
    const ep1 = SAMPLE_ENDPOINTS[0]
    const ep2 = SAMPLE_ENDPOINTS[1]
    const target = {
      id: 'tgt-1',
      project_id: 'proj-crm-1',
      service_key: 'default',
      service_name: 'CRM Java',
      label: '直连',
      base_url: 'http://127.0.0.1:8081',
      bound: true,
      selected: true,
      auth_ref: null,
      sort_order: 0,
      endpoint_count: 2,
      created_at: '2026-12-06T00:00:00Z',
      updated_at: '2026-12-06T00:00:00Z',
    }
    const feed = track(
      mount(MultiUrlResultsFeed, {
        props: {
          projectId: 'proj-crm-1',
          projectName: 'CRM',
          checkedTargets: [target],
          endpoints: [ep1, ep2],
          cases: SAMPLE_CASES,
          urlSummaries: {
            'tgt-1': {
              target_url_id: 'tgt-1',
              service_key: 'default',
              service_name: 'CRM Java',
              label: '直连',
              base_url: 'http://127.0.0.1:8081',
              status: 'completed',
              verdict: 'failed',
              passed: 1,
              failed: 1,
              skipped: 0,
              insufficient_evidence: 0,
              total_cases: 2,
              endpoint_count: 1,
              endpoints: [
                {
                  endpoint_key: ep1.key,
                  method: ep1.method,
                  path: ep1.path,
                  summary: ep1.summary,
                  status: 'failed',
                  http_status: 200,
                  passed: 0,
                  failed: 1,
                  skipped: 0,
                  insufficient_evidence: 0,
                  cases: [
                    {
                      case_id: SAMPLE_CASES[0].id,
                      case_name: '边界校验 · 小数 ID',
                      category: 'validation',
                      status: 'failed',
                      http_status: 200,
                      latency_ms: 28,
                      error_kind: null,
                      rounds: [
                        {
                          round_index: 0,
                          status: 'failed',
                          http_status: 200,
                          latency_ms: 28,
                          error_kind: null,
                          assertions: [
                            {
                              kind: 'no_stacktrace_leak',
                              pointer: '',
                              expected: '无堆栈或 SQL 内部错误泄露',
                              actual: ['java_internal_type_leak'],
                              passed: false,
                              message: '响应体泄露内部错误特征：java_internal_type_leak',
                            },
                          ],
                        },
                      ],
                    },
                  ],
                },
              ],
            },
          },
          endpointProgress: {
            [ep1.key]: {
              phase: 'generating',
              endpoint_key: ep1.key,
              status: 'generating',
              generated_count: 0,
              target_count: 3,
            },
            [ep2.key]: {
              phase: 'generating',
              endpoint_key: ep2.key,
              status: 'queued',
              generated_count: 0,
              target_count: 3,
            },
          },
          activeRunId: 'run-1',
          appliedSkills: [],
          runInProgress: false,
        },
        global: {
          stubs: { Teleport: true },
        },
      }),
    )
    await flushPromises()

    // Per-endpoint streaming: ep1 is actively generating with shimmer; ep2 stays queued (待生成), NOT generating!
    const pills = feed.findAll('[data-testid="ep-case-progress"]')
    expect(pills[0].text()).toContain('生成中')
    expect(pills[0].classes()).toContain('is-shimmer')
    expect(pills[1].text()).toContain('待生成')
    expect(pills[1].classes()).not.toContain('is-shimmer')

    // Clear generating progress and open case detail modal -> verify arrow-separated assertion card
    await feed.setProps({ endpointProgress: {} })
    await flushPromises()
    await feed.find('[data-testid="endpoint-case-row"]').trigger('click')
    await flushPromises()

    const assertCard = feed.find('[data-testid="modal-assert-row"]')
    expect(assertCard.exists()).toBe(true)
    expect(assertCard.text()).toContain('内部错误零泄露')
    expect(assertCard.text()).toContain('期望')
    expect(assertCard.text()).toContain('→')
    expect(assertCard.text()).toContain('实际')
    expect(assertCard.text()).toContain('java_internal_type_leak')
    expect(assertCard.text()).not.toContain('["java_internal_type_leak"]')
  })

  it('ProjectWorkbenchView syncs target URL and endpoint checkboxes live when Agent emits selection_updated form_patch', async () => {
    const epLogin = {
      ...SAMPLE_CATALOG_DETAIL.endpoints[0],
      key: 'POST /api/user/login',
      method: 'POST' as const,
      path: '/api/user/login',
      service_key: 'crm-java',
      service_name: 'CRM Java',
      summary: '用户登录',
    }
    const epList = {
      ...SAMPLE_CATALOG_DETAIL.endpoints[0],
      key: 'GET /api/customer/list',
      method: 'GET' as const,
      path: '/api/customer/list',
      service_key: 'crm-java',
      service_name: 'CRM Java',
      summary: '客户列表',
    }
    const epHealth = {
      ...SAMPLE_CATALOG_DETAIL.endpoints[0],
      key: 'GET /health',
      method: 'GET' as const,
      path: '/health',
      service_key: 'crm-rag',
      service_name: 'CRM RAG',
      summary: '健康检查',
    }
    const javaTarget = {
      id: 't-java',
      project_id: 'proj-crm-1',
      service_key: 'crm-java',
      service_name: 'CRM Java',
      label: 'CRM Java',
      base_url: 'http://127.0.0.1:8081',
      environment_id: 'env-1',
      source: 'openapi' as const,
      selected: true,
      sort_order: 0,
      bound: true,
      endpoint_count: 2,
      created_at: '2026-12-06T00:00:00Z',
      updated_at: '2026-12-06T00:00:00Z',
    }
    const ragTarget = {
      id: 't-rag',
      project_id: 'proj-crm-1',
      service_key: 'crm-rag',
      service_name: 'CRM RAG',
      label: 'CRM RAG',
      base_url: 'http://127.0.0.1:8002',
      environment_id: 'env-1',
      source: 'openapi' as const,
      selected: true,
      sort_order: 1,
      bound: true,
      endpoint_count: 1,
      created_at: '2026-12-06T00:00:00Z',
      updated_at: '2026-12-06T00:00:00Z',
    }

    routeState.path = '/projects/proj-crm-1'
    routeState.params = { projectId: 'proj-crm-1' }
    wbMocks.listProjectOverviews.mockResolvedValue({
      items: SAMPLE_OVERVIEW,
      page: { limit: 60, offset: 0, total: SAMPLE_OVERVIEW.length },
    })
    clientMocks.request.mockImplementation(async (path: string) => {
      if (path === '/api/projects/proj-crm-1') return SAMPLE_PROJECT
      return { items: [], page: { limit: 20, offset: 0, total: 0 } }
    })
    wbMocks.listProjectCatalogs.mockResolvedValue([SAMPLE_CATALOG_SUMMARY])
    wbMocks.getProjectCatalog.mockResolvedValue({
      ...SAMPLE_CATALOG_DETAIL,
      endpoints: [epLogin, epList, epHealth],
    })
    wbMocks.listProjectCases.mockResolvedValue([])
    wbMocks.listAcceptanceRuns.mockResolvedValue([])
    wbMocks.listProjectTargets.mockResolvedValue([javaTarget, ragTarget])
    wbMocks.getProjectSkills.mockResolvedValue({
      system_skills: [],
      project_skills: [],
      active_skills: [],
    })
    wbMocks.getProjectConfig.mockResolvedValue({
      schema_version: '1',
      project_id: 'proj-crm-1',
      allow_writes: false,
      test_account: null,
      test_accounts: [],
      has_runtime_token: false,
      workbench_selection: { unchecked_endpoints_by_url: {} },
      updated_at: null,
    })

    const wrapper = track(
      mount(ProjectWorkbenchView, {
        global: {
          plugins: [createPinia()],
          stubs: {
            Teleport: true,
            TaskChat: {
              name: 'TaskChat',
              template: '<div data-testid="task-chat-stub" />',
              emits: [
                'busy',
                'select-case',
                'run-bound',
                'run-completed',
                'apply-form-patch',
                'select-memory-ref',
                'endpoint-progress',
                'workbench-case-result',
              ],
            },
          },
        },
      }),
    )
    await flushPromises()

    // Initially both targets (3 endpoints total) are checked
    let epCheckboxes = wrapper.findAll('[data-testid="endpoint-checkbox"]')
    expect(epCheckboxes).toHaveLength(3)
    expect(epCheckboxes.every(cb => (cb.element as HTMLInputElement).checked)).toBe(true)

    // Agent emits selection_updated form_patch narrowing to ONLY GET /api/customer/list on t-java
    wrapper.findComponent({ name: 'TaskChat' }).vm.$emit('apply-form-patch', {
      action: 'selection_updated',
      project_id: 'proj-crm-1',
      selected_target_url_ids: ['t-java'],
      unchecked_endpoints_by_url: {
        't-java': ['POST /api/user/login'],
        't-rag': ['GET /health'],
      },
      selected_endpoint_keys: ['GET /api/customer/list'],
    })
    await flushPromises()

    // Only t-java group remains visible (t-rag unchecked), and only GET /api/customer/list checkbox is checked!
    epCheckboxes = wrapper.findAll('[data-testid="endpoint-checkbox"]')
    expect(epCheckboxes).toHaveLength(2)
    expect((epCheckboxes[0].element as HTMLInputElement).checked).toBe(false)
    expect((epCheckboxes[1].element as HTMLInputElement).checked).toBe(true)
  })

  it('clears bottom TestResultCharts alongside endpoint cases both when clicking 清空 and when starting a new test', async () => {
    const epList = {
      ...SAMPLE_CATALOG_DETAIL.endpoints[0],
      key: 'GET /api/customer/list',
      method: 'GET' as const,
      path: '/api/customer/list',
      service_key: 'crm-java',
      service_name: 'CRM Java',
      summary: '客户列表',
    }
    const javaTarget = {
      id: 't-java',
      project_id: 'proj-crm-1',
      service_key: 'crm-java',
      service_name: 'CRM Java',
      label: 'CRM Java',
      base_url: 'http://127.0.0.1:8081',
      environment_id: 'env-1',
      source: 'openapi' as const,
      selected: true,
      sort_order: 0,
      bound: true,
      endpoint_count: 1,
      created_at: '2026-12-06T00:00:00Z',
      updated_at: '2026-12-06T00:00:00Z',
    }
    const completedRun: AcceptanceRunDetail = {
      ...SAMPLE_RUN_DETAIL,
      id: 'run-chart-clear-1',
      project_id: 'proj-crm-1',
      status: 'completed',
      verdict: 'passed',
      url_summaries: [
        {
          target_url_id: 't-java',
          service_key: 'crm-java',
          service_name: 'CRM Java',
          label: 'CRM Java',
          base_url: 'http://127.0.0.1:8081',
          status: 'completed',
          verdict: 'passed',
          passed: 1,
          failed: 0,
          skipped: 0,
          insufficient_evidence: 0,
          total_cases: 1,
          endpoint_count: 1,
          endpoints: [
            {
              endpoint_key: epList.key,
              method: 'GET',
              path: epList.path,
              summary: epList.summary,
              status: 'passed',
              http_status: 200,
              latency_ms: 25,
              passed: 1,
              failed: 0,
              skipped: 0,
              insufficient_evidence: 0,
              cases: [
                {
                  case_id: 'c-list-1',
                  case_name: '客户列表正向',
                  category: 'functional',
                  status: 'passed',
                  http_status: 200,
                  latency_ms: 25,
                  error_kind: null,
                  rounds: [
                    {
                      round_index: 0,
                      status: 'passed',
                      http_status: 200,
                      latency_ms: 25,
                      error_kind: null,
                      assertions: [{ kind: 'status_code', expected: 200, actual: 200, passed: true }],
                    },
                  ],
                },
              ],
            },
          ],
        },
      ],
    }

    routeState.path = '/projects/proj-crm-1'
    routeState.params = { projectId: 'proj-crm-1' }
    wbMocks.listProjectOverviews.mockResolvedValue({
      items: SAMPLE_OVERVIEW,
      page: { limit: 60, offset: 0, total: SAMPLE_OVERVIEW.length },
    })
    clientMocks.request.mockImplementation(async (path: string) => {
      if (path === '/api/projects/proj-crm-1') return SAMPLE_PROJECT
      return { items: [], page: { limit: 20, offset: 0, total: 0 } }
    })
    wbMocks.listProjectCatalogs.mockResolvedValue([SAMPLE_CATALOG_SUMMARY])
    wbMocks.getProjectCatalog.mockResolvedValue({
      ...SAMPLE_CATALOG_DETAIL,
      endpoints: [epList],
    })
    wbMocks.listProjectCases.mockResolvedValue([
      { ...SAMPLE_CASES[0], id: 'c-list-1', endpoint_key: epList.key },
    ])
    wbMocks.listAcceptanceRuns.mockResolvedValue([
      { ...SAMPLE_RUN_SUMMARY, id: completedRun.id, status: 'completed', verdict: 'passed' },
    ])
    wbMocks.getAcceptanceRun.mockResolvedValue(completedRun)
    wbMocks.listProjectTargets.mockResolvedValue([javaTarget])
    wbMocks.getProjectSkills.mockResolvedValue({
      system_skills: [],
      project_skills: [],
      active_skills: [],
    })
    wbMocks.getProjectConfig.mockResolvedValue({
      schema_version: '1',
      project_id: 'proj-crm-1',
      allow_writes: false,
      test_account: null,
      test_accounts: [],
      has_runtime_token: false,
      workbench_selection: { unchecked_endpoints_by_url: {} },
      updated_at: null,
    })
    wbMocks.deleteProjectCasesBatch.mockResolvedValue({ deleted_count: 1, endpoint_keys: [epList.key] })

    const wrapper = track(
      mount(ProjectWorkbenchView, {
        global: {
          plugins: [createPinia()],
          stubs: {
            Teleport: true,
            TaskChat: {
              name: 'TaskChat',
              template: '<div data-testid="task-chat-stub" />',
              emits: [
                'busy',
                'select-case',
                'run-bound',
                'run-completed',
                'apply-form-patch',
                'select-memory-ref',
                'endpoint-progress',
                'workbench-case-result',
              ],
            },
          },
        },
      }),
    )
    await flushPromises()

    // 1. Completed run initially displays bottom TestResultCharts
    expect(wrapper.find('[data-testid="test-result-charts"]').exists()).toBe(true)

    // 2. Starting a new test (generating progress) immediately clears old endpoint cases & hides bottom charts
    wrapper.findComponent({ name: 'TaskChat' }).vm.$emit('endpoint-progress', {
      phase: 'generating',
      endpoint_key: epList.key,
      status: 'generating',
      generated_count: 0,
      target_count: 3,
    })
    await flushPromises()
    expect(wrapper.find('[data-testid="test-result-charts"]').exists()).toBe(false)

    // 3. After run completes and charts return, clicking per-URL 清空 clears BOTH cases AND bottom charts (no stale fallback!)
    wrapper.findComponent({ name: 'TaskChat' }).vm.$emit('run-completed', {
      scope: 'workbench',
      historyId: completedRun.id,
    })
    await flushPromises()
    expect(wrapper.find('[data-testid="test-result-charts"]').exists()).toBe(true)

    await wrapper.find('[data-testid="btn-url-clear-eps"]').trigger('click')
    await flushPromises()
    expect(wbMocks.deleteProjectCasesBatch).toHaveBeenCalledWith('proj-crm-1', [epList.key])
    expect(wrapper.find('[data-testid="test-result-charts"]').exists()).toBe(false)
  })

  it('refreshes parent run in-place on run_updated form_patch without wiping untouched endpoints and syncs allowWrites on run-completed', async () => {
    const epOk = {
      ...SAMPLE_CATALOG_DETAIL.endpoints[0],
      key: 'GET /api/customer/list',
      method: 'GET' as const,
      path: '/api/customer/list',
      service_key: 'crm-java',
      service_name: 'CRM Java',
      summary: '客户列表',
    }
    const epFlaky = {
      ...SAMPLE_CATALOG_DETAIL.endpoints[0],
      key: 'POST /api/user/login',
      method: 'POST' as const,
      path: '/api/user/login',
      service_key: 'crm-java',
      service_name: 'CRM Java',
      summary: '用户登录',
    }
    const javaTarget = {
      id: 't-java',
      project_id: 'proj-crm-1',
      service_key: 'crm-java',
      service_name: 'CRM Java',
      label: 'CRM Java',
      base_url: 'http://127.0.0.1:8081',
      environment_id: 'env-1',
      source: 'openapi' as const,
      selected: true,
      sort_order: 0,
      bound: true,
      endpoint_count: 2,
      created_at: '2026-12-06T00:00:00Z',
      updated_at: '2026-12-06T00:00:00Z',
    }
    const initialRun: AcceptanceRunDetail = {
      ...SAMPLE_RUN_DETAIL,
      id: 'run-merge-1',
      project_id: 'proj-crm-1',
      status: 'completed',
      verdict: 'failed',
      url_summaries: [
        {
          target_url_id: 't-java',
          service_key: 'crm-java',
          service_name: 'CRM Java',
          label: 'CRM Java',
          base_url: 'http://127.0.0.1:8081',
          status: 'completed',
          verdict: 'failed',
          passed: 1,
          failed: 1,
          skipped: 0,
          insufficient_evidence: 0,
          total_cases: 2,
          endpoint_count: 2,
          endpoints: [
            {
              endpoint_key: epOk.key,
              method: 'GET',
              path: '/api/customer/list',
              summary: '客户列表',
              status: 'passed',
              http_status: 200,
              latency_ms: 15,
              passed: 1,
              failed: 0,
              skipped: 0,
              insufficient_evidence: 0,
              cases: [
                {
                  case_id: 'c-ok',
                  case_name: '列表正常',
                  category: 'functional',
                  status: 'passed',
                  http_status: 200,
                  latency_ms: 15,
                  rounds: [],
                },
              ],
            },
            {
              endpoint_key: epFlaky.key,
              method: 'POST',
              path: '/api/user/login',
              summary: '用户登录',
              status: 'failed',
              http_status: 500,
              latency_ms: 20,
              passed: 0,
              failed: 1,
              skipped: 0,
              insufficient_evidence: 0,
              cases: [
                {
                  case_id: 'c-flaky-1',
                  case_name: '登录失败',
                  category: 'functional',
                  status: 'failed',
                  http_status: 500,
                  latency_ms: 20,
                  rounds: [],
                },
              ],
            },
          ],
        },
      ],
    }
    const mergedRun: AcceptanceRunDetail = {
      ...initialRun,
      verdict: 'passed',
      url_summaries: [
        {
          ...initialRun.url_summaries[0],
          verdict: 'passed',
          passed: 2,
          failed: 0,
          endpoints: [
            initialRun.url_summaries[0].endpoints[0],
            {
              ...initialRun.url_summaries[0].endpoints[1],
              status: 'passed',
              http_status: 200,
              passed: 1,
              failed: 0,
              cases: [
                {
                  case_id: 'c-flaky-2',
                  case_name: '登录复测通过',
                  category: 'functional',
                  status: 'passed',
                  http_status: 200,
                  latency_ms: 12,
                  rounds: [],
                },
              ],
            },
          ],
        },
      ],
    }

    routeState.params = { projectId: 'proj-crm-1' }
    routeState.path = '/projects/proj-crm-1'
    routeState.query = {}
    clientMocks.request.mockResolvedValue({ ...SAMPLE_PROJECT, id: 'proj-crm-1' })
    endpointMocks.listEnvironments.mockResolvedValue({ items: [], page: { total: 0, limit: 50, offset: 0, has_more: false } })
    wbMocks.listProjectOverviews.mockResolvedValue({
      items: [{ ...SAMPLE_OVERVIEW, id: 'proj-crm-1' }],
      page: { total: 1, limit: 100, offset: 0, has_more: false },
    })
    wbMocks.listProjectCatalogs.mockResolvedValue([SAMPLE_CATALOG_SUMMARY])
    wbMocks.getProjectCatalog.mockResolvedValue({
      ...SAMPLE_CATALOG_DETAIL,
      endpoints: [epOk, epFlaky],
    })
    wbMocks.listProjectCases.mockResolvedValue([
      { ...SAMPLE_CASES[0], id: 'c-ok', endpoint_key: epOk.key },
      { ...SAMPLE_CASES[0], id: 'c-flaky-2', endpoint_key: epFlaky.key },
    ])
    wbMocks.listAcceptanceRuns.mockResolvedValue([
      { ...SAMPLE_RUN_SUMMARY, id: initialRun.id, status: 'completed', verdict: 'failed' },
    ])
    wbMocks.getAcceptanceRun.mockResolvedValueOnce(initialRun).mockResolvedValue(mergedRun)
    wbMocks.listProjectTargets.mockResolvedValue([javaTarget])
    wbMocks.getProjectSkills.mockResolvedValue({
      system_skills: [],
      project_skills: [],
      active_skills: [],
    })
    wbMocks.getProjectConfig
      .mockResolvedValueOnce({
        schema_version: '1',
        project_id: 'proj-crm-1',
        allow_writes: false,
        test_account: null,
        test_accounts: [],
        has_runtime_token: false,
        workbench_selection: { unchecked_endpoints_by_url: {} },
        updated_at: null,
      })
      .mockResolvedValue({
        schema_version: '1',
        project_id: 'proj-crm-1',
        allow_writes: true,
        test_account: null,
        test_accounts: [],
        has_runtime_token: false,
        workbench_selection: { unchecked_endpoints_by_url: {} },
        updated_at: null,
      })

    const wrapper = track(
      mount(ProjectWorkbenchView, {
        global: {
          plugins: [createPinia()],
          stubs: {
            Teleport: true,
            TaskChat: {
              name: 'TaskChat',
              template: '<div data-testid="task-chat-stub" />',
              emits: [
                'busy',
                'select-case',
                'run-bound',
                'run-completed',
                'apply-form-patch',
                'select-memory-ref',
                'endpoint-progress',
                'workbench-case-result',
              ],
            },
          },
        },
      }),
    )
    await flushPromises()

    const allowWritesInput = () =>
      wrapper.find('[data-testid="toggle-allow-writes"] input').element as HTMLInputElement
    expect(allowWritesInput().checked).toBe(false)

    // Emit run_updated form_patch after in-place retry merge -> both endpoints remain present & updated
    wrapper.findComponent({ name: 'TaskChat' }).vm.$emit('apply-form-patch', {
      action: 'run_updated',
      project_id: 'proj-crm-1',
      run_id: initialRun.id,
      retried_endpoint_keys: [epFlaky.key],
    })
    await flushPromises()
    expect(wrapper.text()).toContain('列表正常')
    expect(wrapper.text()).toContain('登录复测通过')

    // Emit run-completed -> syncs allowWrites from persisted project config
    wrapper.findComponent({ name: 'TaskChat' }).vm.$emit('run-completed', {
      scope: 'workbench',
      historyId: initialRun.id,
    })
    await flushPromises()
    expect(allowWritesInput().checked).toBe(true)
  })
})
