/** 项目工作台长期记忆（记住这条、保存为项目记忆、管理编辑/删除、原运行证据回看）前端回归测试。 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { reactive } from 'vue'
import type { Environment, MemoryRefBlock, Project } from '@/api/types'
import type {
  AcceptanceRunDetail,
  CatalogEndpoint,
  CatalogVersionDetail,
  CatalogVersionSummary,
  ProjectCardOverview,
  ProjectMemory,
  ProjectTargetUrl,
} from '@/api/workbench'

const routerPush = vi.fn()
const routerReplace = vi.fn()
const routeState = reactive({
  path: '/projects/proj-orders-1',
  params: { projectId: 'proj-orders-1' } as Record<string, string>,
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
  listProjectCatalogs: vi.fn(),
  getProjectCatalog: vi.fn(),
  listProjectCases: vi.fn(),
  listAcceptanceRuns: vi.fn(),
  getAcceptanceRun: vi.fn(),
  listProjectTargets: vi.fn(),
  getProjectSkills: vi.fn(),
  listProjectMemories: vi.fn(),
  savePreferenceMemory: vi.fn(),
  saveFindingMemory: vi.fn(),
  updateProjectMemory: vi.fn(),
  deleteProjectMemory: vi.fn(),
  followAcceptanceRun: vi.fn(),
}))

const endpointMocks = vi.hoisted(() => ({
  listEnvironments: vi.fn(),
  getLLMConfig: vi.fn(),
  getLLMModels: vi.fn(),
  getAssistantThread: vi.fn(),
  migrateAssistantThread: vi.fn(),
  getActiveAssistantRuns: vi.fn(),
  startAssistantRun: vi.fn(),
  followAssistantRun: vi.fn(),
  cancelAssistantRun: vi.fn(),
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

import MultiUrlResultsFeed from '@/components/workbench/MultiUrlResultsFeed.vue'
import ProjectMemoryModal from '@/components/workbench/ProjectMemoryModal.vue'
import TaskChat from '@/components/TaskChat.vue'
import ProjectWorkbenchView from '@/views/ProjectWorkbenchView.vue'

const SAMPLE_PROJECT: Project = {
  id: 'proj-orders-1',
  name: '订单服务项目',
  description: '订单分页回归项目',
  created_at: '2026-12-04T01:00:00Z',
}

const SAMPLE_OVERVIEW: ProjectCardOverview = {
  id: 'proj-orders-1',
  name: '订单服务项目',
  description: '订单分页回归项目',
  created_at: '2026-12-04T01:00:00Z',
  endpoint_count: 1,
  pending_endpoints_count: 0,
  latest_catalog_version: 2,
  latest_catalog_title: 'Orders API',
  latest_source_type: 'openapi',
  latest_imported_at: '2026-12-05T01:00:00Z',
  environments_count: 1,
  cases_count: 1,
  approved_cases_count: 1,
  needs_review_cases_count: 0,
  scenarios_count: 0,
  acceptance_runs_count: 1,
  last_acceptance_run_id: 'run-orders-1',
  last_acceptance_verdict: 'failed',
  last_acceptance_status: 'completed',
  last_acceptance_at: '2026-12-04T12:00:00Z',
}

const SAMPLE_ENV: Environment = {
  id: 'env-test-1',
  project_id: 'proj-orders-1',
  name: '测试环境',
  current_version: 1,
  created_at: '2026-12-04T01:00:00Z',
  config: {
    id: 'env-v1',
    environment_id: 'env-test-1',
    version: 1,
    origin: 'http://127.0.0.1:18080',
    allowed_methods: ['GET'],
    path_templates: ['/api/orders'],
    auth_ref: null,
    replay_policy: { allow_replay: true, allow_non_idempotent: false },
    sensitive_field_rules: [],
    created_at: '2026-12-04T01:00:00Z',
  },
}

const SAMPLE_TARGET: ProjectTargetUrl = {
  id: 'target-orders-a',
  project_id: 'proj-orders-1',
  service_key: 'default',
  service_name: '订单服务',
  label: '测试节点 A',
  base_url: 'http://127.0.0.1:18080',
  bound: true,
  selected: true,
  auth_ref: null,
  sort_order: 0,
  endpoint_count: 1,
  created_at: '2026-12-04T01:00:00Z',
  updated_at: '2026-12-04T01:00:00Z',
}

const SAMPLE_ENDPOINT: CatalogEndpoint = {
  key: 'GET /api/orders',
  method: 'GET',
  path: '/api/orders',
  service_key: 'default',
  service_name: '订单服务',
  tag: '订单',
  tags: ['订单'],
  summary: '订单列表',
  description: '分页查询订单',
  operation_id: 'list_orders',
  protocol: 'http',
  parameters: [],
  request_body_required: false,
  request_content_type: 'application/json',
  request_schema: {},
  request_example: null,
  responses: [],
  auth_required: false,
  auth_schemes: [],
  source_origin: 'openapi',
  source_files: ['orders-v2.yaml'],
  framework: '',
  review_status: 'confirmed',
  warnings: [],
}

const SAMPLE_CATALOG_SUMMARY: CatalogVersionSummary = {
  id: 'cat-v2',
  project_id: 'proj-orders-1',
  version: 2,
  source_type: 'openapi',
  source_label: 'orders-v2.yaml',
  source_sha256: 'sha2',
  title: 'Orders API',
  server_url: 'http://127.0.0.1:18080',
  endpoint_count: 1,
  pending_review_count: 0,
  diff_summary: {},
  warnings: [],
  created_at: '2026-12-05T01:00:00Z',
}

const SAMPLE_CATALOG_DETAIL: CatalogVersionDetail = {
  ...SAMPLE_CATALOG_SUMMARY,
  endpoints: [SAMPLE_ENDPOINT],
  security_findings: [],
  raw_meta: {},
}

const SAMPLE_RUN_DETAIL: AcceptanceRunDetail = {
  id: 'run-orders-1',
  project_id: 'proj-orders-1',
  project_name: '订单服务项目',
  name: '订单分页回归 #1',
  catalog_version: 1,
  baseline_catalog_version: null,
  environment_id: 'env-test-1',
  environment_name: '测试环境',
  environment_version: 1,
  engine: 'native',
  status: 'completed',
  verdict: 'failed',
  stop_reason: null,
  categories: ['functional'],
  required_categories: ['functional'],
  summary_metrics: { passed_assertions: 0, failed_assertions: 1 },
  url_summaries: [
    {
      target_url_id: 'target-orders-a',
      service_key: 'default',
      service_name: '订单服务',
      label: '测试节点 A',
      base_url: 'http://127.0.0.1:18080',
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
          endpoint_key: 'GET /api/orders',
          method: 'GET',
          path: '/api/orders',
          summary: '订单列表',
          status: 'failed',
          http_status: 500,
          passed: 0,
          failed: 1,
          skipped: 0,
          insufficient_evidence: 0,
          cases: [
            {
              case_id: 'case-orders-last-page',
              case_name: '订单列表分页末页校验',
              category: 'functional',
              status: 'failed',
              http_status: 500,
              latency_ms: 42,
              error_kind: null,
              rounds: [
                {
                  round_index: 0,
                  status: 'failed',
                  http_status: 500,
                  latency_ms: 42,
                  error_kind: null,
                  assertions: [
                    {
                      kind: 'status',
                      pointer: '',
                      expected: 200,
                      actual: 500,
                      passed: false,
                      message: '分页末页返回 500 空数据',
                    },
                  ],
                },
              ],
            },
          ],
        },
      ],
    },
  ],
  applied_skills: [],
  duration_ms: 120,
  created_at: '2026-12-04T12:00:00Z',
  started_at: '2026-12-04T12:00:00Z',
  ended_at: '2026-12-04T12:00:01Z',
  frozen_config: {},
  coverage_matrix: [],
  missing_evidence: [],
  performance_report: null,
  compatibility_report: null,
  security_report: null,
  commentary: null,
  budget_usage: {},
  events: [],
  rounds: [],
  evidence: [
    {
      id: 'ev-orders-1',
      run_id: 'run-orders-1',
      round_index: 0,
      evidence_key: 'r0:case-orders-last-page:a0',
      target_url_id: 'target-orders-a',
      target_url: 'http://127.0.0.1:18080',
      service_key: 'default',
      service_name: '订单服务',
      target_label: '测试节点 A',
      target_type: 'endpoint',
      target_key: 'GET /api/orders',
      category: 'functional',
      case_id: 'case-orders-last-page',
      case_version: 1,
      case_name: '订单列表分页末页校验',
      assertion_index: 0,
      kind: 'status',
      pointer: '',
      expected: 200,
      actual: 500,
      actual_present: true,
      actual_type: 'int',
      passed: false,
      http_status: 500,
      latency_ms: 42,
      error_kind: null,
      message: '分页末页返回 500 空数据',
      created_at: '2026-12-04T12:00:01Z',
    },
  ],
}

const SAMPLE_MEMORIES: ProjectMemory[] = [
  {
    id: 'mem-pref-1',
    project_id: 'proj-orders-1',
    kind: 'preference',
    memory_key: 'report.failed_first',
    dedupe_key: 'pref:report.failed_first',
    title: '失败用例优先',
    content: '验收总结先列失败用例，再列通过项',
    task_type: 'report',
    environment_id: null,
    environment_name: '',
    target_url_id: null,
    target_label: '',
    target_url: '',
    endpoint_key: '',
    catalog_version: null,
    scope_json: { task_type: 'report' },
    source_type: 'chat',
    source_run_id: null,
    source_evidence_id: null,
    source_thread_id: 'proj-orders-1',
    source_message_id: null,
    source_json: {},
    tags: [],
    status: 'active',
    observed_at: null,
    created_at: '2026-12-04T12:05:00Z',
    updated_at: '2026-12-04T12:05:00Z',
  },
  {
    id: 'mem-find-1',
    project_id: 'proj-orders-1',
    kind: 'finding',
    memory_key: null,
    dedupe_key: 'finding:run:run-orders-1:ev:ev-orders-1',
    title: 'GET /api/orders · 订单列表分页末页校验',
    content: '测试环境的订单列表曾出现分页末页为空',
    task_type: 'case_design',
    environment_id: 'env-test-1',
    environment_name: '测试环境',
    target_url_id: 'target-orders-a',
    target_label: '测试节点 A',
    target_url: 'http://127.0.0.1:18080',
    endpoint_key: 'GET /api/orders',
    catalog_version: 1,
    scope_json: {},
    source_type: 'acceptance_finding',
    source_run_id: 'run-orders-1',
    source_evidence_id: 'ev-orders-1',
    source_thread_id: null,
    source_message_id: null,
    source_json: {
      run_id: 'run-orders-1',
      run_name: '订单分页回归 #1',
      case_id: 'case-orders-last-page',
      round_index: 0,
    },
    tags: ['functional'],
    status: 'active',
    observed_at: '2026-12-04T12:00:01Z',
    created_at: '2026-12-04T12:06:00Z',
    updated_at: '2026-12-04T12:06:00Z',
  },
]

const mounted: VueWrapper[] = []

function track<T extends VueWrapper>(w: T): T {
  mounted.push(w)
  return w
}

describe('Project-level long-term memory frontend workflows', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
    vi.clearAllMocks()
    routeState.path = '/projects/proj-orders-1'
    routeState.params = { projectId: 'proj-orders-1' }
    routeState.query = {}

    clientMocks.request.mockResolvedValue(SAMPLE_PROJECT)
    endpointMocks.listEnvironments.mockResolvedValue({
      items: [SAMPLE_ENV],
      page: { limit: 50, offset: 0, total: 1 },
    })
    endpointMocks.getLLMConfig.mockResolvedValue({ model: 'mock-model', enabled: true })
    endpointMocks.getLLMModels.mockResolvedValue({ ok: true, models: ['mock-model'] })
    endpointMocks.getActiveAssistantRuns.mockResolvedValue({ items: [] })
    endpointMocks.getAssistantThread.mockResolvedValue({
      id: 'thread-1',
      scope: 'workbench',
      history_id: 'run-orders-1',
      title: null,
      active_run_id: null,
      messages: [
        {
          id: 'msg-u-1',
          role: 'user',
          content: '帮我设计订单列表的回归用例',
          blocks: [],
        },
        {
          id: 'msg-a-1',
          role: 'assistant',
          content: '参考 [M1]，请补充分页末页用例。',
          blocks: [
            {
              type: 'memory_ref',
              memory_id: 'mem-find-1',
              prompt_tag: 'M1',
              kind: 'finding',
              label: 'GET /api/orders · 订单列表分页末页校验',
              run_id: 'run-orders-1',
              evidence_id: 'ev-orders-1',
              target_url_id: 'target-orders-a',
              endpoint_key: 'GET /api/orders',
              case_id: 'case-orders-last-page',
              round_index: 0,
              catalog_version: 1,
              is_historical_observation: true,
              scope_note: '接口目录版本已变更（原记录：v1，当前：v2）',
            } satisfies MemoryRefBlock,
          ],
        },
      ],
    })

    wbMocks.listProjectOverviews.mockResolvedValue({
      items: [SAMPLE_OVERVIEW],
      page: { limit: 80, offset: 0, total: 1 },
    })
    wbMocks.listProjectCatalogs.mockResolvedValue([SAMPLE_CATALOG_SUMMARY])
    wbMocks.getProjectCatalog.mockResolvedValue(SAMPLE_CATALOG_DETAIL)
    wbMocks.listProjectCases.mockResolvedValue([])
    wbMocks.listAcceptanceRuns.mockResolvedValue([SAMPLE_RUN_DETAIL])
    wbMocks.getAcceptanceRun.mockResolvedValue(SAMPLE_RUN_DETAIL)
    wbMocks.listProjectTargets.mockResolvedValue([SAMPLE_TARGET])
    wbMocks.getProjectSkills.mockResolvedValue({
      project_id: 'proj-orders-1',
      system_skills: [],
      project_skills: [],
      bound_skill_ids: [],
      active_skills: [],
    })
    wbMocks.listProjectMemories.mockResolvedValue({
      project_id: 'proj-orders-1',
      total: SAMPLE_MEMORIES.length,
      active_count: SAMPLE_MEMORIES.length,
      items: SAMPLE_MEMORIES,
      preference_presets: [],
    })
    wbMocks.savePreferenceMemory.mockResolvedValue(SAMPLE_MEMORIES[0])
    wbMocks.saveFindingMemory.mockResolvedValue(SAMPLE_MEMORIES[1])
    wbMocks.updateProjectMemory.mockResolvedValue({
      ...SAMPLE_MEMORIES[0],
      content: '编辑后的偏好内容',
    })
    wbMocks.deleteProjectMemory.mockResolvedValue(null)
  })

  afterEach(() => {
    while (mounted.length > 0) {
      mounted.pop()?.unmount()
    }
  })

  it('TaskChat renders remember action and clickable historical memory_ref chips', async () => {
    const wrapper = track(
      mount(TaskChat, {
        props: {
          scope: 'workbench',
          executionId: 'run-orders-1',
          allowRemember: true,
        },
      }),
    )
    await flushPromises()

    const rememberButtons = wrapper.findAll('[data-testid="btn-remember-turn"]')
    expect(rememberButtons.length).toBe(2)
    await rememberButtons[0].trigger('click')
    const remembered = wrapper.emitted('remember-turn')
    expect(remembered).toBeTruthy()
    expect(remembered?.[0]?.[0]).toMatchObject({
      turn: { role: 'user', content: '帮我设计订单列表的回归用例' },
    })

    const refChip = wrapper.find('[data-testid="memory-ref-chip"]')
    expect(refChip.exists()).toBe(true)
    expect(refChip.text()).toContain('历史观察')
    expect(refChip.text()).toContain('v1')
    await refChip.trigger('click')
    const selected = wrapper.emitted('select-memory-ref')
    expect(selected?.[0]?.[0]).toMatchObject({
      run_id: 'run-orders-1',
      evidence_id: 'ev-orders-1',
      is_historical_observation: true,
    })
  })

  it('MultiUrlResultsFeed hides legacy per-endpoint and modal memory buttons cleanly', async () => {
    const urlSummaries = { 'target-orders-a': SAMPLE_RUN_DETAIL.url_summaries![0] }
    const completedFeed = track(
      mount(MultiUrlResultsFeed, {
        props: {
          projectId: 'proj-orders-1',
          projectName: '订单服务项目',
          checkedTargets: [SAMPLE_TARGET],
          endpoints: [SAMPLE_ENDPOINT],
          cases: [],
          urlSummaries,
          activeRunId: 'run-orders-1',
          activeRunStatus: 'completed',
          appliedSkills: [],
          runInProgress: false,
        },
        global: { stubs: { Teleport: true } },
      }),
    )

    // Workbench memory entry buttons were removed in favor of global memory in Settings
    expect(completedFeed.find('[data-testid="btn-endpoint-save-memory"]').exists()).toBe(false)
    // Case row stays clean (sole trailing button is 单独测试)
    expect(completedFeed.find('[data-testid="btn-case-solo-test"]').exists()).toBe(true)

    // Detail modal footer also omits legacy memory button
    await completedFeed.find('[data-testid="endpoint-case-row"]').trigger('click')
    await flushPromises()
    expect(completedFeed.find('[data-testid="btn-modal-save-memory"]').exists()).toBe(false)
  })

  it('ProjectMemoryModal creates, edits, deletes memories and opens original evidence', async () => {
    const wrapper = track(
      mount(ProjectMemoryModal, {
        props: {
          open: true,
          projectId: 'proj-orders-1',
          memories: SAMPLE_MEMORIES,
          currentCatalogVersion: 2,
          currentEnvironmentName: '测试环境',
          initialDraft: {
            mode: 'preference',
            content: '验收总结先列失败用例，再列通过项',
            memoryKey: 'report.failed_first',
            taskType: 'report',
          },
        },
        global: { stubs: { Teleport: true } },
      }),
    )
    await flushPromises()

    // Historical badge shown on v1 finding when current catalog is v2
    expect(wrapper.find('[data-testid="memory-historical-badge"]').exists()).toBe(true)

    // Confirm prefilled preference save
    await wrapper.find('[data-testid="btn-confirm-save-memory"]').trigger('click')
    await flushPromises()
    expect(wbMocks.savePreferenceMemory).toHaveBeenCalledWith(
      'proj-orders-1',
      expect.objectContaining({
        memory_key: 'report.failed_first',
        content: '验收总结先列失败用例，再列通过项',
        task_type: 'report',
      }),
    )

    // Inline edit existing memory
    const editButtons = wrapper.findAll('[data-testid="btn-memory-edit"]')
    await editButtons[0].trigger('click')
    await wrapper.find('[data-testid="textarea-edit-memory-content"]').setValue('编辑后的偏好内容')
    await wrapper.find('[data-testid="btn-save-edit-memory"]').trigger('click')
    await flushPromises()
    expect(wbMocks.updateProjectMemory).toHaveBeenCalledWith(
      'proj-orders-1',
      'mem-pref-1',
      expect.objectContaining({ content: '编辑后的偏好内容' }),
    )

    // Delete memory
    const deleteButtons = wrapper.findAll('[data-testid="btn-memory-delete"]')
    await deleteButtons[0].trigger('click')
    await flushPromises()
    expect(wbMocks.deleteProjectMemory).toHaveBeenCalledWith('proj-orders-1', 'mem-pref-1')

    // Click view original run evidence on finding card
    await wrapper.find('[data-testid="btn-memory-open-evidence"]').trigger('click')
    expect(wrapper.emitted('open-evidence')?.[0]?.[0]).toMatchObject({
      id: 'mem-find-1',
      source_run_id: 'run-orders-1',
    })
  })

  it('ProjectWorkbenchView omits topbar memory button while keeping chat memory_ref evidence modal', async () => {
    const wrapper = track(
      mount(ProjectWorkbenchView, {
        global: {
          stubs: { Teleport: true, RouterLink: true },
        },
      }),
    )
    await flushPromises()

    // Workbench topbar no longer renders a project-memory trigger button (managed globally in Settings)
    expect(wrapper.find('[data-testid="btn-open-project-memories"]').exists()).toBe(false)

    // Clicking memory_ref chip inside TaskChat still opens MemoryEvidenceModal with original run evidence
    const refChip = wrapper.find('[data-testid="memory-ref-chip"]')
    expect(refChip.exists()).toBe(true)
    await refChip.trigger('click')
    await flushPromises()

    const evModal = wrapper.find('[data-testid="memory-evidence-modal"]')
    expect(evModal.exists()).toBe(true)
    expect(evModal.text()).toContain('分页末页返回 500 空数据')
    expect(wrapper.find('[data-testid="memory-evidence-scope-note"]').exists()).toBe(true)
  })
})
