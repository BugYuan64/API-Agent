/** 项目中心、统一接口目录、用例/场景、即时试跑与十类自动验收报告的前端类型和 API 封装。 */

import { ApiError, readNdjsonStream, request } from './client'
import type { HttpMethod, Paged } from './types'

export type AssertionKind = 'status' | 'json_equals' | 'json_exists' | 'content_type' | 'response_time'

export interface Assertion {
  kind: AssertionKind
  pointer: string
  expected: unknown
}

export interface VariableExtract {
  name: string
  source: 'json' | 'header' | 'status'
  pointer: string
  header_name: string
  required: boolean
  sensitive: boolean
}

export type CatalogSourceType = 'openapi' | 'source_scan' | 'merged'
export type ReviewStatus = 'confirmed' | 'needs_review'
export type ApprovalStatus = 'draft' | 'approved' | 'archived'
export type CaseBasis = 'manual' | 'contract' | 'inferred'
export type VerdictStatus = 'pending' | 'passed' | 'failed' | 'insufficient_evidence'

import type { TestCategory } from '@/lib/testCategories'
export {
  TEST_CATEGORIES,
  TEST_CATEGORY_LABEL,
  TEST_CATEGORY_SHORT_LABEL,
  type TestCategory,
  type TestCategoryInfo,
} from '@/lib/testCategories'

export interface ProjectCardOverview {
  id: string
  name: string
  description: string
  created_at: string
  endpoint_count: number
  pending_endpoints_count: number
  latest_catalog_version: number | null
  latest_catalog_title: string
  latest_source_type: string | null
  latest_imported_at: string | null
  environments_count: number
  target_urls_count?: number
  unbound_targets_count?: number
  cases_count: number
  approved_cases_count: number
  needs_review_cases_count: number
  scenarios_count: number
  acceptance_runs_count: number
  last_acceptance_run_id: string | null
  last_acceptance_verdict: 'passed' | 'failed' | 'insufficient_evidence' | 'running' | 'pending' | 'none'
  last_acceptance_status: string | null
  last_acceptance_at: string | null
}

export interface CatalogParameter {
  name: string
  location: 'path' | 'query' | 'header' | 'cookie'
  required: boolean
  param_type: string
  description: string
  example: unknown
  schema_definition: Record<string, unknown>
}

export interface CatalogResponseSpec {
  status: string
  description: string
  content_type: string
  body_schema: Record<string, unknown>
  example: unknown
}

export interface CatalogEndpoint {
  key: string
  method: HttpMethod | 'WEBSOCKET'
  path: string
  service_key?: string
  service_name?: string
  tag: string
  tags: string[]
  summary: string
  description: string
  operation_id: string
  protocol: 'http' | 'sse' | 'websocket'
  parameters: CatalogParameter[]
  request_body_required: boolean
  request_content_type: string
  request_schema: Record<string, unknown>
  request_example: unknown
  responses: CatalogResponseSpec[]
  auth_required: boolean
  auth_schemes: string[]
  source_origin: CatalogSourceType
  source_files: string[]
  framework: string
  review_status: ReviewStatus
  warnings: string[]
}

export interface CatalogDiffItem {
  key: string
  method: string
  path: string
  tag: string
  summary: string
  change_type: 'added' | 'changed' | 'removed' | 'conflict' | 'needs_review'
  breaking: boolean
  changes: string[]
  warnings: string[]
}

export interface CatalogDiffSummary {
  from_version: number | null
  to_version: number | null
  added_count: number
  changed_count: number
  removed_count: number
  unchanged_count: number
  conflict_count: number
  needs_review_count: number
  breaking_count: number
  impacted_endpoint_keys: string[]
  impacted_case_count: number
  impacted_scenario_count: number
  items: CatalogDiffItem[]
}

export interface SecurityFinding {
  rule_id: string
  rule_name: string
  status: 'verified' | 'warning' | 'failed'
  file: string
  line: number | null
  detail: string
}

export interface DiscoveredServiceTarget {
  label: string
  base_url: string | null
}

export interface DiscoveredService {
  service_key: string
  service_name: string
  endpoint_count: number
  targets: DiscoveredServiceTarget[]
}

export interface ProjectTargetUrl {
  id: string
  project_id: string
  service_key: string
  service_name: string
  label: string
  base_url: string | null
  bound: boolean
  selected: boolean
  auth_ref: Record<string, unknown> | null
  sort_order: number
  endpoint_count: number
  created_at: string
  updated_at: string
}

export type SkillScope = 'system' | 'project'

export interface TestSkill {
  id: string
  scope: SkillScope
  project_id: string | null
  slug: string
  name: string
  description: string
  content: string
  enabled: boolean
  is_default: boolean
  sha256: string
  created_at: string
  updated_at: string
}

export interface AppliedSkillSnapshot {
  id: string
  scope: SkillScope
  slug: string
  name: string
  description: string
  content: string
  sha256: string
}

export interface ProjectSkillsOverview {
  project_id: string
  system_skills: TestSkill[]
  project_skills: TestSkill[]
  bound_skill_ids: string[]
  active_skills: TestSkill[]
}

export interface UrlRunAssertionItem {
  kind: string
  pointer: string
  expected: unknown
  actual: unknown
  passed: boolean | null
  message: string
}

export interface UrlRunCaseRound {
  round_index: number
  status: 'passed' | 'failed' | 'skipped' | 'insufficient_evidence'
  http_status: number | null
  latency_ms: number | null
  error_kind: string | null
  assertions: UrlRunAssertionItem[]
}

export interface UrlRunCaseSummary {
  case_id: string
  case_name: string
  category: string
  status: 'passed' | 'failed' | 'skipped' | 'insufficient_evidence' | 'running' | 'pending'
  http_status: number | null
  latency_ms: number | null
  error_kind: string | null
  rounds: UrlRunCaseRound[]
}

export interface UrlRunEndpointSummary {
  endpoint_key: string
  method: string
  path: string
  summary: string
  status: 'passed' | 'failed' | 'skipped' | 'insufficient_evidence' | 'running' | 'pending'
  http_status: number | null
  passed: number
  failed: number
  skipped: number
  insufficient_evidence: number
  cases: UrlRunCaseSummary[]
}

export interface SubAgentBatchReport {
  subagent_role: string
  used_llm: boolean
  endpoint_count: number
  generated_case_count: number
  reused_case_count: number
  total_cases_ready: number
  case_ids?: string[]
  categories?: string[]
  duration_ms: number
  summary: string
}

export interface ResultHighlightUrl {
  target_url_id: string
  service_name: string
  label: string
  base_url: string
  verdict: string
  passed: number
  failed: number
  skipped: number
  insufficient_evidence: number
  avg_latency_ms: number | null
}

export interface ResultHighlightLatency {
  target_url_id: string
  target_label: string
  base_url: string
  endpoint_key: string
  method: string
  path: string
  status: string
  http_status: number | null
  avg_latency_ms: number | null
}

export interface ResultHighlightDivergence {
  endpoint_key: string
  nodes: Array<{
    label: string
    base_url: string
    status: string
    http_status: number | null
  }>
}

export interface ResultHighlights {
  run_name: string
  verdict: string
  overall: {
    total_cases: number
    passed: number
    failed: number
    skipped: number
    insufficient_evidence: number
    pass_rate_pct: number
    url_count: number
  }
  latency_stats: {
    avg_ms: number
    p95_ms: number
    max_ms: number
    count: number
  }
  per_url_highlights: ResultHighlightUrl[]
  endpoint_latencies: ResultHighlightLatency[]
  cross_node_divergences: ResultHighlightDivergence[]
  top_failures: Array<Record<string, unknown>>
  applied_skills?: Array<{ scope?: string; name?: string }>
  subagent?: SubAgentBatchReport | null
}

export interface UrlRunSummary {
  target_url_id: string
  service_key: string
  service_name: string
  label: string
  base_url: string
  status: string
  verdict: VerdictStatus
  passed: number
  failed: number
  skipped: number
  insufficient_evidence: number
  total_cases: number
  endpoint_count: number
  endpoints: UrlRunEndpointSummary[]
}

export interface CatalogImportPreview {
  project_id: string | null
  suggested_project_name: string
  source_type: CatalogSourceType
  source_label: string
  source_sha256: string
  title: string
  server_url: string | null
  endpoint_count: number
  pending_review_count: number
  endpoints: CatalogEndpoint[]
  discovered_services?: DiscoveredService[]
  diff: CatalogDiffSummary
  warnings: string[]
  security_findings: SecurityFinding[]
  scan_stats: Record<string, unknown>
}

export interface CatalogVersionSummary {
  id: string
  project_id: string
  version: number
  source_type: CatalogSourceType
  source_label: string
  source_sha256: string
  title: string
  server_url: string | null
  endpoint_count: number
  pending_review_count: number
  diff_summary: Record<string, unknown>
  warnings: string[]
  created_at: string
}

export interface CatalogVersionDetail extends CatalogVersionSummary {
  endpoints: CatalogEndpoint[]
  security_findings: SecurityFinding[]
  raw_meta: Record<string, unknown>
}

export interface PickDirectoryResponse {
  cancelled: boolean
  directory: string | null
  suggested_name: string | null
}

export interface CaseRequestSpec {
  method: HttpMethod | 'WEBSOCKET'
  protocol?: 'http' | 'sse' | 'websocket'
  path: string
  query: Record<string, string>
  headers: Record<string, string>
  body: unknown
  messages?: string[]
  subprotocols?: string[]
  expect_handshake_status?: number | null
  ws_max_duration_ms?: number
  assertions: Assertion[]
  extract: VariableExtract[]
  depends_on: string[]
  always_run: boolean
  auth_mode?: 'inherit_env' | 'none' | 'profile'
  auth_profile_name?: string | null
  check_no_stacktrace?: boolean
  expected_error_fields?: string[]
  concurrency?: number
  repeat_count?: number
  readback_path?: string | null
  readback_pointer?: string | null
  readback_expected?: unknown
}

export interface ProjectCase {
  id: string
  project_id: string
  catalog_version_id: string | null
  endpoint_key: string
  name: string
  description: string
  category: TestCategory
  approval_status: ApprovalStatus
  basis: CaseBasis
  rationale: string
  source_quote: string | null
  version: number
  needs_review: boolean
  review_reason: string
  request_spec: CaseRequestSpec
  tags: string[]
  created_at: string
  updated_at: string
}

export interface ProjectCaseVersion {
  id: string
  case_id: string
  version: number
  name: string
  category: TestCategory
  approval_status: ApprovalStatus
  basis: CaseBasis
  rationale: string
  request_spec: CaseRequestSpec
  created_at: string
}

export interface ScenarioStepSpec {
  step_id: string
  name: string
  endpoint_key: string
  request_spec: CaseRequestSpec
}

export interface ProjectScenario {
  id: string
  project_id: string
  catalog_version_id: string | null
  name: string
  description: string
  categories: TestCategory[]
  version: number
  needs_review: boolean
  review_reason: string
  variables: Record<string, string | number | boolean>
  steps: ScenarioStepSpec[]
  created_at: string
  updated_at: string
}

export interface DraftGenerateResponse {
  used_agent: boolean
  warnings: string[]
  data_samples: Record<string, Record<string, unknown>>
  drafts: ProjectCase[]
}

export interface TryRunAssertionResult {
  index: number
  kind: string
  passed: boolean | null
  message: string | null
  pointer: string
  actual: unknown
  actual_present: boolean
  actual_type: string | null
  actual_truncated: boolean
}

export interface TryRunExecution {
  id: string
  status: string
  http_status: number | null
  response_time_ms: number | null
  error_kind: string | null
  assertions: TryRunAssertionResult[]
  extracted: Array<{
    name: string
    source: string
    ok: boolean
    sensitive: boolean
    value: unknown
    message?: string | null
  }>
  response?: {
    status_text?: string | null
    headers?: Record<string, string[]>
    body?: string | null
    body_bytes?: number
    body_truncated?: boolean
  } | null
}

export interface TryRunResponse {
  mode: 'endpoint' | 'scenario'
  status: string
  origin: string
  engine: string
  duration_ms: number
  executions: TryRunExecution[]
  stacktrace_leaks: string[]
  error_kind: string | null
}

export interface AuthMatrixRole {
  name: string
  role_kind: 'unauthenticated' | 'expired' | 'role_a' | 'role_b' | 'custom'
  auth_kind: 'none' | 'bearer' | 'header' | 'api_key'
  env_var: string | null
  header_name: string | null
  expected_status: number
  ownership_note: string
}

export interface DbValidatorSpec {
  name: string
  endpoint_key: string
  kind: 'sqlite_readonly' | 'http_readback'
  sqlite_path: string | null
  query_sql: string | null
  readback_path: string | null
  pointer: string
  expected_value: unknown
}

export interface FaultStubSpec {
  name: string
  endpoint_key: string
  fault_type: 'delay' | 'timeout' | 'http_error'
  inject_headers: Record<string, string>
  expected_status: number
  max_latency_ms: number
  expected_degraded_pointer: string | null
  expected_degraded_value: unknown
  expected_retry_count: number | null
}

export interface PerfConfigSpec {
  tiers: number[]
  requests_per_tier: number
  max_p95_ms: number
  max_p99_ms: number
  max_error_rate: number
  min_rps: number
  browser_check_url: string | null
}

export interface ProjectTestProfile {
  id: string | null
  project_id: string
  environment_id: string | null
  auth_matrix: AuthMatrixRole[]
  db_validators: DbValidatorSpec[]
  fault_stubs: FaultStubSpec[]
  perf_config: Partial<PerfConfigSpec>
  security_rules: {
    forbidden_response_fields?: string[]
    rate_limit_endpoint_key?: string | null
    rate_limit_burst?: number
    expect_rate_limit_status?: number
  }
  updated_at: string | null
}

export interface CoverageCell {
  status: 'passed' | 'failed' | 'insufficient_evidence' | 'not_configured' | 'not_selected'
  passed: number
  failed: number
  unknown: number
  evidence_ids: string[]
  missing_reasons: string[]
}

export interface CoverageMatrixRow {
  target_type: 'endpoint' | 'scenario'
  target_key: string
  label: string
  cells: Record<TestCategory, CoverageCell>
}

export interface MissingEvidenceItem {
  category: string
  target_key: string
  reason: string
}

export interface AcceptanceEvidence {
  id: string
  run_id: string
  round_index: number
  evidence_key: string
  target_url_id?: string | null
  target_url?: string | null
  service_key?: string | null
  service_name?: string | null
  target_label?: string | null
  target_type: string
  target_key: string
  category: TestCategory
  case_id: string
  case_version: number
  case_name: string
  assertion_index: number | null
  kind: string
  pointer: string
  expected: unknown
  actual: unknown
  actual_present: boolean
  actual_type: string | null
  passed: boolean | null
  http_status: number | null
  latency_ms: number | null
  error_kind: string | null
  message: string
  created_at: string
}

export interface AcceptanceRound {
  id: string
  run_id: string
  round_index: number
  kind: string
  trigger_reason: string
  target_expectation: string
  status: string
  plan_snapshot: Record<string, unknown>
  executions: Record<string, unknown>[]
  diagnosis: Record<string, unknown> | null
  adaptation: Record<string, unknown> | null
  duration_ms: number
  created_at: string
}

export interface AcceptanceRunSummary {
  id: string
  project_id: string
  project_name?: string | null
  name: string
  catalog_version: number
  baseline_catalog_version: number | null
  environment_id: string | null
  environment_name: string
  environment_version: number
  engine: string
  status: string
  verdict: VerdictStatus
  stop_reason: string | null
  categories: TestCategory[]
  required_categories: TestCategory[]
  summary_metrics: {
    total_targets?: number
    total_evidence?: number
    passed_assertions?: number
    failed_assertions?: number
    unknown_assertions?: number
    missing_evidence_count?: number
    pass_rate?: number
    url_count?: number
    passed_urls?: number
    failed_urls?: number
    skipped_cases?: number
    category_verdicts?: Record<string, string>
    subagent?: SubAgentBatchReport | null
    result_highlights?: ResultHighlights | null
  }
  url_summaries?: UrlRunSummary[]
  applied_skills?: AppliedSkillSnapshot[]
  duration_ms: number
  created_at: string
  started_at: string | null
  ended_at: string | null
}

export interface AcceptanceRunDetail extends AcceptanceRunSummary {
  frozen_config: Record<string, unknown>
  coverage_matrix: CoverageMatrixRow[]
  missing_evidence: MissingEvidenceItem[]
  performance_report: {
    status: string
    highest_passing_tier: number | null
    thresholds?: Record<string, number>
    tiers?: Array<{
      concurrency: number
      total_requests: number
      rps: number
      p50_ms: number
      p95_ms: number
      p99_ms: number
      error_rate: number
      steady_state_drift: number
      passed: boolean
    }>
    browser_check?: {
      configured: boolean
      url?: string | null
      idle_ttfb_ms?: number | null
      under_load_ttfb_ms?: number | null
      status: string
    }
  } | null
  compatibility_report: CatalogDiffSummary | null
  security_report: {
    rules: SecurityFinding[]
    verified_count: number
    failed_count: number
    warning_count: number
  } | null
  commentary: {
    used_llm?: boolean
    overview?: string
    recommendations?: string[]
    referenced_evidence_ids?: string[]
  } | null
  budget_usage: Record<string, number>
  events: Array<{ seq: number; timestamp: string; stage: string; message: string }>
  rounds: AcceptanceRound[]
  evidence: AcceptanceEvidence[]
}

export interface AcceptanceLiveFrame {
  type:
    | 'snapshot'
    | 'status'
    | 'event'
    | 'round'
    | 'case_result'
    | 'endpoint_progress'
    | 'heartbeat'
    | 'done'
  run_id?: string
  phase?: 'generating' | 'testing'
  status?: string
  done_cases?: number
  total_cases?: number
  passed_cases?: number
  verdict?: VerdictStatus
  stop_reason?: string | null
  round_index?: number
  kind?: string
  trigger_reason?: string
  evidence_count?: number
  failed_count?: number
  target_url_id?: string
  target_url?: string
  service_key?: string
  service_name?: string
  target_label?: string
  endpoint_key?: string
  case_id?: string
  case_name?: string
  category?: string
  passed?: boolean | null
  http_status?: number | null
  latency_ms?: number | null
  error_kind?: string | null
  assertions?: UrlRunAssertionItem[]
  url_summaries?: UrlRunSummary[]
  event?: { seq: number; timestamp: string; stage: string; message: string }
  events?: Array<{ seq: number; timestamp: string; stage: string; message: string }>
  summary_metrics?: Record<string, unknown>
}

/* ---------- Project Overview & Catalog Imports ---------- */

export const listProjectOverviews = (limit = 50, offset = 0) =>
  request<Paged<ProjectCardOverview>>(`/api/projects/overview?limit=${limit}&offset=${offset}`)

export const updateProjectMeta = (
  projectId: string,
  body: { name?: string; description?: string },
) => request(`/api/projects/${encodeURIComponent(projectId)}`, { method: 'PUT', body })

export const deleteProject = (projectId: string) =>
  request<void>(`/api/projects/${encodeURIComponent(projectId)}`, { method: 'DELETE' })

export const previewOpenApiImport = (body: {
  project_id?: string | null
  filename: string
  content: string
}) =>
  request<CatalogImportPreview>('/api/projects/import/openapi/preview', {
    method: 'POST',
    body,
    timeoutMs: 60_000,
  })

export const commitOpenApiImport = (body: {
  project_id?: string | null
  project_name?: string | null
  project_description?: string
  filename: string
  content: string
  confirmed_endpoint_keys?: string[]
  default_origin?: string | null
  default_environment_name?: string
  merge_with_existing?: boolean
}) =>
  request<{
    project: { id: string; name: string; description: string; created_at: string }
    catalog: CatalogVersionDetail
    diff: CatalogDiffSummary
  }>('/api/projects/import/openapi/commit', {
    method: 'POST',
    body,
    timeoutMs: 60_000,
  })

export const pickSourceDirectory = () =>
  request<PickDirectoryResponse>('/api/projects/import/source/pick-directory', {
    method: 'POST',
    timeoutMs: 125_000,
  })

export const previewSourceImport = (body: {
  project_id?: string | null
  directory: string
  enrich_with_agent: boolean
}) =>
  request<CatalogImportPreview>('/api/projects/import/source/preview', {
    method: 'POST',
    body,
    timeoutMs: 200_000,
  })

export const commitSourceImport = (body: {
  project_id?: string | null
  project_name?: string | null
  project_description?: string
  directory: string
  enrich_with_agent: boolean
  confirmed_endpoint_keys?: string[]
  default_origin?: string | null
  default_environment_name?: string
  merge_with_existing?: boolean
}) =>
  request<{
    project: { id: string; name: string; description: string; created_at: string }
    catalog: CatalogVersionDetail
    diff: CatalogDiffSummary
  }>('/api/projects/import/source/commit', {
    method: 'POST',
    body,
    timeoutMs: 200_000,
  })

export const listProjectCatalogs = (projectId: string) =>
  request<CatalogVersionSummary[]>(
    `/api/projects/${encodeURIComponent(projectId)}/catalogs`,
  )

export const getProjectCatalog = (projectId: string, version?: number | null) =>
  request<CatalogVersionDetail>(
    version
      ? `/api/projects/${encodeURIComponent(projectId)}/catalogs/${version}`
      : `/api/projects/${encodeURIComponent(projectId)}/catalogs/latest`,
  )

export const deleteProjectCatalog = (projectId: string, version: number) =>
  request<void>(`/api/projects/${encodeURIComponent(projectId)}/catalogs/${version}`, {
    method: 'DELETE',
  })

export const diffProjectCatalogs = (
  projectId: string,
  fromVersion: number,
  toVersion: number,
) =>
  request<CatalogDiffSummary>(
    `/api/projects/${encodeURIComponent(projectId)}/catalogs/diff?from_version=${fromVersion}&to_version=${toVersion}`,
  )

export const confirmCatalogEndpoint = (
  projectId: string,
  version: number,
  body: {
    endpoint_key: string
    review_status?: ReviewStatus
    summary?: string
    tag?: string
    auth_required?: boolean
  },
) =>
  request<CatalogVersionDetail>(
    `/api/projects/${encodeURIComponent(projectId)}/catalogs/${version}/confirm`,
    { method: 'PATCH', body },
  )

/* ---------- Cases, Scenarios, Drafts, Profiles & Try-Run ---------- */

export const listProjectCases = (
  projectId: string,
  filters?: { endpoint_key?: string; category?: string; approval_status?: string },
) => {
  const qs = new URLSearchParams()
  if (filters?.endpoint_key) qs.set('endpoint_key', filters.endpoint_key)
  if (filters?.category) qs.set('category', filters.category)
  if (filters?.approval_status) qs.set('approval_status', filters.approval_status)
  const suffix = qs.toString() ? `?${qs.toString()}` : ''
  return request<ProjectCase[]>(`/api/projects/${encodeURIComponent(projectId)}/cases${suffix}`)
}

export const createProjectCase = (
  projectId: string,
  body: {
    endpoint_key: string
    catalog_version_id?: string | null
    name: string
    description?: string
    category: TestCategory
    approval_status?: ApprovalStatus
    basis?: CaseBasis
    rationale?: string
    request_spec: CaseRequestSpec
    tags?: string[]
  },
) =>
  request<ProjectCase>(`/api/projects/${encodeURIComponent(projectId)}/cases`, {
    method: 'POST',
    body,
  })

export const updateProjectCase = (
  projectId: string,
  caseId: string,
  body: Partial<{
    name: string
    description: string
    category: TestCategory
    approval_status: ApprovalStatus
    rationale: string
    needs_review: boolean
    review_reason: string
    request_spec: CaseRequestSpec
    tags: string[]
  }>,
) =>
  request<ProjectCase>(
    `/api/projects/${encodeURIComponent(projectId)}/cases/${encodeURIComponent(caseId)}`,
    { method: 'PUT', body },
  )

export const approveProjectCase = (
  projectId: string,
  caseId: string,
  body: { approval_status?: ApprovalStatus; clear_needs_review?: boolean } = {},
) =>
  request<ProjectCase>(
    `/api/projects/${encodeURIComponent(projectId)}/cases/${encodeURIComponent(caseId)}/approve`,
    { method: 'POST', body: { approval_status: 'approved', clear_needs_review: true, ...body } },
  )

export const deleteProjectCase = (projectId: string, caseId: string) =>
  request<void>(
    `/api/projects/${encodeURIComponent(projectId)}/cases/${encodeURIComponent(caseId)}`,
    { method: 'DELETE' },
  )

export const deleteProjectCasesBatch = (projectId: string, endpointKeys?: string[]) => {
  const qs = new URLSearchParams()
  if (endpointKeys && endpointKeys.length > 0) {
    for (const key of endpointKeys) qs.append('endpoint_key', key)
  }
  const suffix = qs.toString() ? `?${qs.toString()}` : ''
  return request<{ deleted: number }>(
    `/api/projects/${encodeURIComponent(projectId)}/cases${suffix}`,
    { method: 'DELETE' },
  )
}

/* ---------- Project-Level Persistent Config ---------- */

export interface ProjectTestAccountSummary {
  id: string
  source: 'user' | 'agent'
  is_active: boolean
  identifier_field: string
  identifier: string
  has_password: boolean
  login_endpoint_key: string | null
  register_endpoint_key: string | null
  token_header_name: string
  token_prefix: string
  token_pointer: string | null
  status: string
  has_active_token: boolean
  note: string
  created_at?: string | null
  updated_at?: string | null
}

export interface ProjectTestAccountInput {
  source?: 'user' | 'agent'
  identifier_field: string
  identifier: string
  password?: string | null
  extra_fields?: Record<string, unknown>
  login_endpoint_key?: string | null
  register_endpoint_key?: string | null
  token_header_name?: string
  token_prefix?: string
  token_pointer?: string | null
  note?: string
  set_active?: boolean
}

export interface ProjectTestAccountUpdate {
  source?: 'user' | 'agent'
  identifier_field?: string
  identifier?: string
  password?: string | null
  login_endpoint_key?: string | null
  register_endpoint_key?: string | null
  token_header_name?: string
  token_prefix?: string
  token_pointer?: string | null
  note?: string
  set_active?: boolean
}

export interface ProjectConfigResponse {
  project_id: string
  allow_writes: boolean
  test_account: ProjectTestAccountSummary | null
  test_accounts: ProjectTestAccountSummary[]
  has_runtime_token: boolean
  workbench_selection: Record<string, unknown>
  updated_at: string | null
}

export interface SoloTestAuthRequest {
  service_key: string
  base_url: string
  endpoint_key: string
  category?: string
}

export interface SoloTestAuthResponse {
  injected: boolean
  headers: Record<string, string>
  body_override: Record<string, unknown> | null
  source: string | null
  note: string
}

export const getProjectConfig = (projectId: string) =>
  request<ProjectConfigResponse>(`/api/projects/${encodeURIComponent(projectId)}/config`)

export const updateProjectConfig = (
  projectId: string,
  body: {
    allow_writes?: boolean
    clear_test_account?: boolean
    workbench_selection?: Record<string, unknown>
  },
) =>
  request<ProjectConfigResponse>(`/api/projects/${encodeURIComponent(projectId)}/config`, {
    method: 'PATCH',
    body,
  })

export const createProjectTestAccount = (projectId: string, body: ProjectTestAccountInput) =>
  request<ProjectConfigResponse>(`/api/projects/${encodeURIComponent(projectId)}/test-accounts`, {
    method: 'POST',
    body,
  })

export const updateProjectTestAccount = (
  projectId: string,
  accountId: string,
  body: ProjectTestAccountUpdate,
) =>
  request<ProjectConfigResponse>(
    `/api/projects/${encodeURIComponent(projectId)}/test-accounts/${encodeURIComponent(accountId)}`,
    {
      method: 'PUT',
      body,
    },
  )

export const deleteProjectTestAccount = (projectId: string, accountId: string) =>
  request<ProjectConfigResponse>(
    `/api/projects/${encodeURIComponent(projectId)}/test-accounts/${encodeURIComponent(accountId)}`,
    {
      method: 'DELETE',
    },
  )

export const activateProjectTestAccount = (projectId: string, accountId: string) =>
  request<ProjectConfigResponse>(
    `/api/projects/${encodeURIComponent(projectId)}/test-accounts/${encodeURIComponent(accountId)}/activate`,
    {
      method: 'POST',
    },
  )

export const resolveProjectSoloTestAuth = (projectId: string, body: SoloTestAuthRequest) =>
  request<SoloTestAuthResponse>(`/api/projects/${encodeURIComponent(projectId)}/solo-test-auth`, {
    method: 'POST',
    body,
  })

/* ---------- Global Unique Agent Memories ---------- */

export type GlobalMemoryCategory = 'preference' | 'style' | 'testing' | 'report' | 'general'

export interface GlobalMemory {
  id: string
  kind: string
  memory_key: string | null
  dedupe_key: string
  title: string
  content: string
  category: GlobalMemoryCategory | string
  source_scope: string
  tags: string[]
  status: 'active' | 'archived'
  created_at: string
  updated_at: string
  deduplicated?: boolean
}

export interface GlobalMemoryListResponse {
  total: number
  active_count: number
  items: GlobalMemory[]
  preference_presets?: Array<{ key: string; label: string; task_type: string; example: string }>
}

export const listGlobalMemories = (params?: {
  status?: 'active' | 'archived'
  category?: string
  q?: string
  include_archived?: boolean
}) => {
  const qs = new URLSearchParams()
  if (params?.status) qs.set('status', params.status)
  if (params?.category) qs.set('category', params.category)
  if (params?.q) qs.set('q', params.q)
  if (params?.include_archived !== undefined) {
    qs.set('include_archived', String(params.include_archived))
  }
  const suffix = qs.toString() ? `?${qs.toString()}` : ''
  return request<GlobalMemoryListResponse>(`/api/memories${suffix}`)
}

export const createGlobalMemory = (body: {
  title?: string
  content: string
  memory_key?: string | null
  category?: GlobalMemoryCategory
  source_scope?: string
  tags?: string[]
}) => request<GlobalMemory>('/api/memories', { method: 'POST', body })

export const updateGlobalMemory = (
  memoryId: string,
  body: Partial<{
    title: string
    content: string
    memory_key: string | null
    category: GlobalMemoryCategory
    tags: string[]
    status: 'active' | 'archived'
  }>,
) => request<GlobalMemory>(`/api/memories/${encodeURIComponent(memoryId)}`, { method: 'PUT', body })

export const deleteGlobalMemory = (memoryId: string) =>
  request<void>(`/api/memories/${encodeURIComponent(memoryId)}`, { method: 'DELETE' })

export const listCaseVersions = (projectId: string, caseId: string) =>
  request<ProjectCaseVersion[]>(
    `/api/projects/${encodeURIComponent(projectId)}/cases/${encodeURIComponent(caseId)}/versions`,
  )

export const listProjectScenarios = (projectId: string) =>
  request<ProjectScenario[]>(`/api/projects/${encodeURIComponent(projectId)}/scenarios`)

export const createProjectScenario = (
  projectId: string,
  body: {
    catalog_version_id?: string | null
    name: string
    description?: string
    categories?: TestCategory[]
    variables?: Record<string, string | number | boolean>
    steps: ScenarioStepSpec[]
  },
) =>
  request<ProjectScenario>(`/api/projects/${encodeURIComponent(projectId)}/scenarios`, {
    method: 'POST',
    body,
  })

export const updateProjectScenario = (
  projectId: string,
  scenarioId: string,
  body: Partial<{
    name: string
    description: string
    categories: TestCategory[]
    needs_review: boolean
    review_reason: string
    variables: Record<string, string | number | boolean>
    steps: ScenarioStepSpec[]
  }>,
) =>
  request<ProjectScenario>(
    `/api/projects/${encodeURIComponent(projectId)}/scenarios/${encodeURIComponent(scenarioId)}`,
    { method: 'PUT', body },
  )

export const deleteProjectScenario = (projectId: string, scenarioId: string) =>
  request<void>(
    `/api/projects/${encodeURIComponent(projectId)}/scenarios/${encodeURIComponent(scenarioId)}`,
    { method: 'DELETE' },
  )

export const generateProjectDrafts = (
  projectId: string,
  body: {
    catalog_version?: number | null
    endpoint_keys: string[]
    categories: TestCategory[]
    use_agent: boolean
    save_as_drafts: boolean
  },
) =>
  request<DraftGenerateResponse>(
    `/api/projects/${encodeURIComponent(projectId)}/drafts/generate`,
    { method: 'POST', body, timeoutMs: 90_000 },
  )

export const projectTryRun = (
  projectId: string,
  body: {
    mode: 'endpoint' | 'scenario'
    environment_id?: string | null
    origin_override?: string | null
    engine?: 'native' | 'postman'
    timeout_ms?: number
    request_spec?: CaseRequestSpec
    scenario_id?: string
    scenario_steps?: ScenarioStepSpec[]
    variables?: Record<string, string | number | boolean>
    runtime_headers?: Record<string, string>
  },
) =>
  request<TryRunResponse>(`/api/projects/${encodeURIComponent(projectId)}/try-run`, {
    method: 'POST',
    body,
    timeoutMs: 60_000,
  })

export const getProjectProfile = (projectId: string, environmentId?: string | null) =>
  request<ProjectTestProfile>(
    `/api/projects/${encodeURIComponent(projectId)}/profiles${
      environmentId ? `?environment_id=${encodeURIComponent(environmentId)}` : ''
    }`,
  )

export const saveProjectProfile = (
  projectId: string,
  body: {
    environment_id?: string | null
    auth_matrix: AuthMatrixRole[]
    db_validators: DbValidatorSpec[]
    fault_stubs: FaultStubSpec[]
    perf_config: PerfConfigSpec
    security_rules: ProjectTestProfile['security_rules']
  },
) =>
  request<ProjectTestProfile>(`/api/projects/${encodeURIComponent(projectId)}/profiles`, {
    method: 'PUT',
    body,
  })

export const rollbackProjectEnvironment = (
  environmentId: string,
  body: { target_version: number; expected_version: number },
) =>
  request(`/api/environments/${encodeURIComponent(environmentId)}/rollback`, {
    method: 'POST',
    body,
  })

/* ---------- Acceptance Runs & Reports ---------- */

export const startAcceptanceRun = (
  projectId: string,
  body: {
    name?: string
    catalog_version?: number | null
    baseline_catalog_version?: number | null
    environment_id?: string | null
    target_url_ids?: string[]
    skill_ids?: string[]
    auto_generate_cases?: boolean
    endpoint_keys?: string[]
    selected_endpoints_by_url?: Record<string, string[]>
    user_instruction?: string
    case_ids?: string[]
    scenario_ids?: string[]
    categories?: TestCategory[]
    required_categories?: TestCategory[]
    engine?: 'native' | 'postman'
    allow_writes?: boolean
    pass_criteria?: {
      require_all_required_categories?: boolean
      max_failed_assertions?: number
      max_p95_ms?: number
      max_p99_ms?: number
      max_error_rate?: number
      forbid_stacktrace_leak?: boolean
    }
    budget?: {
      max_rounds?: number
      max_target_requests?: number
      max_model_calls?: number
      wall_time_seconds?: number
      allow_mutating_followups?: boolean
      enable_agent_followups?: boolean
    }
  },
) =>
  request<AcceptanceRunSummary>(
    `/api/projects/${encodeURIComponent(projectId)}/acceptance-runs`,
    { method: 'POST', body },
  )

export const listAcceptanceRuns = (projectId: string) =>
  request<AcceptanceRunSummary[]>(
    `/api/projects/${encodeURIComponent(projectId)}/acceptance-runs`,
  )

export const listAllAcceptanceRuns = (filters?: {
  project_id?: string | null
  limit?: number
  offset?: number
}) => {
  const qs = new URLSearchParams()
  if (filters?.project_id) qs.set('project_id', filters.project_id)
  if (filters?.limit) qs.set('limit', String(filters.limit))
  if (filters?.offset) qs.set('offset', String(filters.offset))
  const suffix = qs.toString() ? `?${qs.toString()}` : ''
  return request<AcceptanceRunSummary[]>(`/api/acceptance-runs${suffix}`)
}

/* ---------- Multi-Service Target URLs ---------- */

export const listProjectTargets = (projectId: string) =>
  request<ProjectTargetUrl[]>(`/api/projects/${encodeURIComponent(projectId)}/targets`)

export const createProjectTarget = (
  projectId: string,
  body: {
    service_key?: string
    service_name?: string
    label?: string
    base_url?: string | null
    selected?: boolean
  },
) =>
  request<ProjectTargetUrl>(`/api/projects/${encodeURIComponent(projectId)}/targets`, {
    method: 'POST',
    body,
  })

export const updateProjectTarget = (
  projectId: string,
  targetId: string,
  body: {
    service_key?: string
    service_name?: string
    label?: string
    base_url?: string | null
    clear_base_url?: boolean
    selected?: boolean
  },
) =>
  request<ProjectTargetUrl>(
    `/api/projects/${encodeURIComponent(projectId)}/targets/${encodeURIComponent(targetId)}`,
    { method: 'PATCH', body },
  )

export const deleteProjectTarget = (projectId: string, targetId: string) =>
  request<void>(
    `/api/projects/${encodeURIComponent(projectId)}/targets/${encodeURIComponent(targetId)}`,
    { method: 'DELETE' },
  )

export const updateProjectTargetSelection = (projectId: string, selectedTargetIds: string[]) =>
  request<ProjectTargetUrl[]>(
    `/api/projects/${encodeURIComponent(projectId)}/targets/selection`,
    { method: 'PUT', body: { selected_target_ids: selectedTargetIds } },
  )

/* ---------- System & Project Test Skills ---------- */

export const listTestSkills = (filters?: { scope?: SkillScope; project_id?: string }) => {
  const qs = new URLSearchParams()
  if (filters?.scope) qs.set('scope', filters.scope)
  if (filters?.project_id) qs.set('project_id', filters.project_id)
  const suffix = qs.toString() ? `?${qs.toString()}` : ''
  return request<TestSkill[]>(`/api/skills${suffix}`)
}

export const createTestSkill = (body: {
  scope?: SkillScope
  project_id?: string | null
  slug?: string | null
  name: string
  description?: string
  content: string
  enabled?: boolean
  is_default?: boolean
  bind_immediately?: boolean
}) => request<TestSkill>('/api/skills', { method: 'POST', body })

export const updateTestSkill = (
  skillId: string,
  body: Partial<{
    name: string
    description: string
    content: string
    enabled: boolean
    is_default: boolean
  }>,
) => request<TestSkill>(`/api/skills/${encodeURIComponent(skillId)}`, { method: 'PUT', body })

export const deleteTestSkill = (skillId: string) =>
  request<void>(`/api/skills/${encodeURIComponent(skillId)}`, { method: 'DELETE' })

export const getProjectSkills = (projectId: string) =>
  request<ProjectSkillsOverview>(`/api/projects/${encodeURIComponent(projectId)}/skills`)

export const updateProjectSkillBindings = (projectId: string, skillIds: string[]) =>
  request<ProjectSkillsOverview>(
    `/api/projects/${encodeURIComponent(projectId)}/skills/bindings`,
    { method: 'PUT', body: { skill_ids: skillIds } },
  )

export const getAcceptanceRun = (runId: string) =>
  request<AcceptanceRunDetail>(`/api/acceptance-runs/${encodeURIComponent(runId)}`)

export const cancelAcceptanceRun = (runId: string) =>
  request<AcceptanceRunDetail>(`/api/acceptance-runs/${encodeURIComponent(runId)}/cancel`, {
    method: 'POST',
  })

export const rerunAcceptanceRun = (
  runId: string,
  body: { catalog_version?: number | null; environment_id?: string | null; name?: string } = {},
) =>
  request<AcceptanceRunSummary>(`/api/acceptance-runs/${encodeURIComponent(runId)}/rerun`, {
    method: 'POST',
    body,
  })

export const deleteAcceptanceRun = (runId: string) =>
  request<void>(`/api/acceptance-runs/${encodeURIComponent(runId)}`, { method: 'DELETE' })

export const acceptanceReportUrl = (runId: string) =>
  `/api/acceptance-runs/${encodeURIComponent(runId)}/report`

export const followAcceptanceRun = (
  runId: string,
  signal: AbortSignal | undefined,
  onFrame: (frame: AcceptanceLiveFrame) => void,
) =>
  request<AcceptanceLiveFrame>(`/api/acceptance-runs/${encodeURIComponent(runId)}/live`, {
    signal,
    timeoutMs: 960_000,
    readResponse: response =>
      readNdjsonStream<AcceptanceLiveFrame, AcceptanceLiveFrame>(
        response,
        '验收实时进度流提前中断',
        frame => {
          onFrame(frame)
          if (frame.type === 'done') {
            return { done: true, value: frame }
          }
          return null
        },
      ),
  })

export async function downloadAcceptanceMarkdown(runId: string): Promise<string> {
  const res = await fetch(acceptanceReportUrl(runId))
  if (!res.ok) {
    throw new ApiError(res.status, `http_${res.status}`, '无法导出验收报告 Markdown')
  }
  return res.text()
}

/** 完整 CRM 双后端（Java 8081 + Python RAG 8002）OpenAPI 3.1 示例契约（含全部 12 个真实接口，纯非秘密占位符）。 */
export const SAMPLE_CRM_OPENAPI_YAML = JSON.stringify(
  {
    openapi: '3.1.0',
    info: {
      title: 'CRM 双后端完整接口（Java + Python RAG）',
      version: '1.0.0',
      description:
        '本机 Docker 部署的 CRM Java 后端（127.0.0.1:8081，含鉴权、客户 CRUD、SSE 问答与 WebSocket 实时对话）与 Python RAG 问答服务（127.0.0.1:8002，含健康检查、同步与流式问答）完整合并契约。鉴权接口的 token 请求头为占位示例，实测时可通过环境变量或登录后替换。',
    },
    'x-services': [
      {
        key: 'crm-java',
        name: 'CRM Java 后端',
        servers: [{ url: 'http://127.0.0.1:8081', description: 'Java 后端直连' }],
      },
      {
        key: 'crm-rag',
        name: 'CRM Python RAG',
        servers: [{ url: 'http://127.0.0.1:8002', description: 'RAG 服务直连' }],
      },
    ],
    paths: {
      '/api/user/register': {
        post: {
          'x-service': 'crm-java',
          'x-service-name': 'CRM Java 后端',
          tags: ['鉴权'],
          summary: '用户注册',
          operationId: 'register',
          requestBody: {
            required: true,
            content: {
              'application/json': {
                schema: { $ref: '#/components/schemas/RegisterRequest' },
                example: {
                  name: '接口测试用户',
                  email: 'apireg@example.com',
                  phone: '13900003333',
                  company: '测试公司',
                  password: 'DEMO_PASSWORD_123',
                  confirmPassword: 'DEMO_PASSWORD_123',
                },
              },
            },
          },
          responses: {
            '200': {
              description: '注册结果；校验失败返回 HTTP 200 + code=400/500',
              content: { 'application/json': { schema: { $ref: '#/components/schemas/Result' } } },
            },
          },
        },
      },
      '/api/user/login': {
        post: {
          'x-service': 'crm-java',
          'x-service-name': 'CRM Java 后端',
          tags: ['鉴权'],
          summary: '用户登录',
          operationId: 'login',
          requestBody: {
            required: true,
            content: {
              'application/json': {
                schema: { $ref: '#/components/schemas/LoginRequest' },
                example: { email: 'demo@example.com', password: 'DEMO_PASSWORD_123' },
              },
            },
          },
          responses: {
            '200': {
              description: '登录结果；成功返回 JWT token',
              content: {
                'application/json': { schema: { $ref: '#/components/schemas/LoginResponse' } },
              },
            },
          },
        },
      },
      '/api/customer/list': {
        get: {
          'x-service': 'crm-java',
          'x-service-name': 'CRM Java 后端',
          tags: ['客户'],
          summary: '客户分页查询',
          operationId: 'customerList',
          parameters: [
            {
              name: 'token',
              in: 'header',
              required: true,
              schema: { type: 'string' },
              example: 'REPLACE_WITH_TOKEN',
            },
            { name: 'keyword', in: 'query', required: false, schema: { type: 'string' }, example: '华为' },
            {
              name: 'pageNum',
              in: 'query',
              required: false,
              schema: { type: 'integer', minimum: 1, default: 1 },
              example: 1,
            },
            {
              name: 'pageSize',
              in: 'query',
              required: false,
              schema: { type: 'integer', minimum: 1, maximum: 100, default: 10 },
              example: 10,
            },
          ],
          responses: {
            '200': {
              description: '客户分页列表',
              content: {
                'application/json': { schema: { $ref: '#/components/schemas/PageResult' } },
              },
            },
            '401': { description: '未登录或 token 失效' },
          },
        },
      },
      '/api/customer/{id}': {
        parameters: [
          {
            name: 'token',
            in: 'header',
            required: true,
            schema: { type: 'string' },
            example: 'REPLACE_WITH_TOKEN',
          },
          { name: 'id', in: 'path', required: true, schema: { type: 'integer', minimum: 1 }, example: 1 },
        ],
        get: {
          'x-service': 'crm-java',
          'x-service-name': 'CRM Java 后端',
          tags: ['客户'],
          summary: '客户详情',
          operationId: 'customerDetail',
          responses: {
            '200': {
              description: '客户详情',
              content: {
                'application/json': {
                  schema: {
                    type: 'object',
                    properties: {
                      code: { type: 'string' },
                      msg: { type: 'string' },
                      data: { $ref: '#/components/schemas/CustomerVO' },
                    },
                  },
                },
              },
            },
            '401': { description: '未登录或 token 失效' },
          },
        },
        put: {
          'x-service': 'crm-java',
          'x-service-name': 'CRM Java 后端',
          tags: ['客户'],
          summary: '编辑客户',
          operationId: 'updateCustomer',
          requestBody: {
            required: true,
            content: {
              'application/json': { schema: { $ref: '#/components/schemas/CustomerRequest' } },
            },
          },
          responses: {
            '200': {
              description: '编辑结果',
              content: { 'application/json': { schema: { $ref: '#/components/schemas/Result' } } },
            },
            '401': { description: '未登录或 token 失效' },
          },
        },
        delete: {
          'x-service': 'crm-java',
          'x-service-name': 'CRM Java 后端',
          tags: ['客户'],
          summary: '删除客户（软删除）',
          operationId: 'deleteCustomer',
          responses: {
            '200': {
              description: '删除结果',
              content: { 'application/json': { schema: { $ref: '#/components/schemas/Result' } } },
            },
            '401': { description: '未登录或 token 失效' },
          },
        },
      },
      '/api/customer': {
        post: {
          'x-service': 'crm-java',
          'x-service-name': 'CRM Java 后端',
          tags: ['客户'],
          summary: '新增客户',
          operationId: 'createCustomer',
          parameters: [
            {
              name: 'token',
              in: 'header',
              required: true,
              schema: { type: 'string' },
              example: 'REPLACE_WITH_TOKEN',
            },
          ],
          requestBody: {
            required: true,
            content: {
              'application/json': {
                schema: { $ref: '#/components/schemas/CustomerRequest' },
                example: {
                  name: '测试客户',
                  company: '测试公司',
                  email: 'apitester@example.com',
                  phone: '13900002222',
                  status: 'potential',
                },
              },
            },
          },
          responses: {
            '200': {
              description: '新增结果',
              content: { 'application/json': { schema: { $ref: '#/components/schemas/Result' } } },
            },
            '401': { description: '未登录或 token 失效' },
          },
        },
      },
      '/api/chat/ask/stream': {
        get: {
          'x-service': 'crm-java',
          'x-service-name': 'CRM Java 后端',
          tags: ['智能问答'],
          summary: '流式问答（SSE）',
          operationId: 'chatAskStream',
          parameters: [
            {
              name: 'token',
              in: 'header',
              required: true,
              schema: { type: 'string' },
              example: 'REPLACE_WITH_TOKEN',
            },
            {
              name: 'question',
              in: 'query',
              required: true,
              schema: { type: 'string', minLength: 1 },
              example: 'CRM系统有哪些核心功能模块？',
            },
          ],
          responses: {
            '200': {
              description: 'SSE 事件流',
              content: { 'text/event-stream': { schema: { type: 'string' } } },
            },
            '401': { description: '未登录或 token 失效' },
          },
        },
      },
      '/api/ws/chat': {
        get: {
          'x-service': 'crm-java',
          'x-service-name': 'CRM Java 后端',
          tags: ['实时对话'],
          summary: '实时双向对话（WebSocket）',
          operationId: 'chatWebSocket',
          'x-protocol': 'websocket',
          'x-messages': [
            '{"type":"ping"}',
            '{"type":"peers"}',
            '你好，来自 API-Agent WebSocket 客户端',
          ],
          parameters: [
            { name: 'room', in: 'query', required: false, schema: { type: 'string', default: 'lobby' }, example: 'lobby' },
            { name: 'name', in: 'query', required: false, schema: { type: 'string' }, example: 'API测试端' },
          ],
          responses: {
            '101': { description: 'WebSocket 握手升级成功' },
            '401': { description: '非法 token 拒绝握手' },
          },
        },
      },
      '/health': {
        get: {
          'x-service': 'crm-rag',
          'x-service-name': 'CRM Python RAG',
          tags: ['RAG 服务'],
          summary: '健康检查',
          operationId: 'ragHealth',
          responses: {
            '200': {
              description: '服务正常',
              content: {
                'application/json': { schema: { $ref: '#/components/schemas/HealthResponse' } },
              },
            },
          },
        },
      },
      '/ask': {
        post: {
          'x-service': 'crm-rag',
          'x-service-name': 'CRM Python RAG',
          tags: ['RAG 服务'],
          summary: '非流式问答',
          operationId: 'ragAsk',
          requestBody: {
            required: true,
            content: {
              'application/json': {
                schema: { $ref: '#/components/schemas/QuestionRequest' },
                example: { question: 'CRM系统有哪些核心功能模块？' },
              },
            },
          },
          responses: {
            '200': {
              description: '完整回答',
              content: {
                'application/json': { schema: { $ref: '#/components/schemas/AnswerResponse' } },
              },
            },
            '400': { description: '问题为空' },
            '422': { description: '请求体校验失败' },
          },
        },
      },
      '/ask/stream': {
        post: {
          'x-service': 'crm-rag',
          'x-service-name': 'CRM Python RAG',
          tags: ['RAG 服务'],
          summary: '流式问答（SSE）',
          operationId: 'ragAskStream',
          requestBody: {
            required: true,
            content: {
              'application/json': {
                schema: { $ref: '#/components/schemas/QuestionRequest' },
                example: { question: '你好' },
              },
            },
          },
          responses: {
            '200': {
              description: 'SSE 事件流',
              content: { 'text/event-stream': { schema: { type: 'string' } } },
            },
            '400': { description: '问题为空' },
            '422': { description: '请求体校验失败' },
          },
        },
      },
    },
    components: {
      schemas: {
        LoginRequest: {
          type: 'object',
          required: ['email', 'password'],
          properties: {
            email: { type: 'string', format: 'email', example: 'demo@example.com' },
            password: { type: 'string', minLength: 6, example: 'DEMO_PASSWORD_123' },
          },
        },
        RegisterRequest: {
          type: 'object',
          required: ['name', 'email', 'phone', 'company', 'password', 'confirmPassword'],
          properties: {
            name: { type: 'string', maxLength: 100 },
            email: { type: 'string', format: 'email' },
            phone: { type: 'string', pattern: '^1[3-9]\\d{9}$' },
            company: { type: 'string', maxLength: 200 },
            password: { type: 'string', minLength: 6, maxLength: 32 },
            confirmPassword: { type: 'string' },
          },
        },
        CustomerRequest: {
          type: 'object',
          required: ['name', 'company', 'email', 'phone'],
          properties: {
            name: { type: 'string' },
            company: { type: 'string' },
            email: { type: 'string', format: 'email' },
            phone: { type: 'string', pattern: '^1[3-9]\\d{9}$' },
            status: { type: 'string', enum: ['active', 'potential', 'inactive'] },
            lastContact: { type: 'string', format: 'date' },
          },
        },
        Result: {
          type: 'object',
          properties: {
            code: { type: 'string', enum: ['200', '400', '401', '500'] },
            msg: { type: 'string' },
            data: {},
          },
        },
        LoginResponse: {
          type: 'object',
          properties: {
            code: { type: 'string' },
            msg: { type: 'string' },
            data: {
              type: 'object',
              properties: {
                token: { type: 'string' },
                userId: { type: 'integer' },
                name: { type: 'string' },
                email: { type: 'string' },
              },
            },
          },
        },
        CustomerVO: {
          type: 'object',
          properties: {
            id: { type: 'integer' },
            name: { type: 'string' },
            company: { type: 'string' },
            email: { type: 'string' },
            phone: { type: 'string' },
            status: { type: 'string', enum: ['active', 'potential', 'inactive'] },
          },
        },
        PageResult: {
          type: 'object',
          properties: {
            code: { type: 'string' },
            msg: { type: 'string' },
            data: {
              type: 'object',
              properties: {
                total: { type: 'integer' },
                list: { type: 'array', items: { $ref: '#/components/schemas/CustomerVO' } },
              },
            },
          },
        },
        QuestionRequest: {
          type: 'object',
          required: ['question'],
          properties: {
            question: { type: 'string', minLength: 1, example: 'CRM系统有哪些核心功能模块？' },
          },
        },
        HealthResponse: {
          type: 'object',
          properties: { status: { type: 'string', example: 'ok' } },
        },
        AnswerResponse: {
          type: 'object',
          properties: { answer: { type: 'string' } },
        },
      },
    },
  },
  null,
  2,
)

/** 向后兼容别名：统一指向真实可联调的 CRM 双后端完整示例。 */
export const SAMPLE_MULTI_SERVICE_OPENAPI_YAML = SAMPLE_CRM_OPENAPI_YAML

/* ---------- Project-Level Long-Term Memory ---------- */

export type ProjectMemoryKind = 'preference' | 'finding'
export type ProjectMemoryStatus = 'active' | 'archived'
export type ProjectMemoryTaskType = 'general' | 'report' | 'case_design' | 'execution' | 'debugging'
export type ProjectMemorySourceType = 'chat' | 'acceptance_finding' | 'manual'

export interface ProjectMemoryPreferencePreset {
  key: string
  label: string
  task_type: ProjectMemoryTaskType
  example: string
}

export interface ProjectMemory {
  id: string
  project_id: string
  kind: ProjectMemoryKind
  memory_key: string | null
  dedupe_key: string | null
  title: string
  content: string
  task_type: ProjectMemoryTaskType
  environment_id: string | null
  environment_name: string
  target_url_id: string | null
  target_label: string
  target_url: string
  endpoint_key: string
  catalog_version: number | null
  scope_json: Record<string, unknown>
  source_type: ProjectMemorySourceType
  source_run_id: string | null
  source_evidence_id: string | null
  source_thread_id: string | null
  source_message_id: string | null
  source_json: Record<string, unknown>
  tags: string[]
  status: ProjectMemoryStatus
  observed_at: string | null
  created_at: string
  updated_at: string
  deduplicated?: boolean
}

export interface ProjectMemoryListResponse {
  project_id: string
  total: number
  active_count: number
  items: ProjectMemory[]
  preference_presets: ProjectMemoryPreferencePreset[]
}

export interface SavePreferenceMemoryPayload {
  memory_key?: string | null
  title?: string
  content: string
  task_type?: ProjectMemoryTaskType
  environment_id?: string | null
  environment_name?: string
  target_url_id?: string | null
  endpoint_key?: string
  tags?: string[]
  source_type?: ProjectMemorySourceType
  source_run_id?: string | null
  source_thread_id?: string | null
  source_message_id?: string | null
  source_excerpt?: string
}

export interface SaveFindingMemoryPayload {
  run_id: string
  evidence_id?: string | null
  environment_id?: string | null
  target_url_id?: string | null
  endpoint_key?: string | null
  case_id?: string | null
  round_index?: number | null
  title?: string | null
  content?: string | null
  task_type?: ProjectMemoryTaskType | null
  tags?: string[]
}

export interface UpdateProjectMemoryPayload {
  memory_key?: string | null
  title?: string | null
  content?: string
  task_type?: ProjectMemoryTaskType
  environment_id?: string | null
  environment_name?: string | null
  endpoint_key?: string | null
  tags?: string[]
  status?: ProjectMemoryStatus
}

export const listProjectMemories = (
  projectId: string,
  params?: {
    kind?: ProjectMemoryKind
    status?: ProjectMemoryStatus
    endpoint_key?: string
    q?: string
    include_archived?: boolean
  },
) => {
  const sp = new URLSearchParams()
  if (params?.kind) sp.set('kind', params.kind)
  if (params?.status) sp.set('status', params.status)
  if (params?.endpoint_key) sp.set('endpoint_key', params.endpoint_key)
  if (params?.q) sp.set('q', params.q)
  if (params?.include_archived) sp.set('include_archived', 'true')
  const qs = sp.toString()
  return request<ProjectMemoryListResponse>(
    `/api/projects/${encodeURIComponent(projectId)}/memories${qs ? `?${qs}` : ''}`,
  )
}

export const savePreferenceMemory = (projectId: string, body: SavePreferenceMemoryPayload) =>
  request<ProjectMemory>(`/api/projects/${encodeURIComponent(projectId)}/memories/preferences`, {
    method: 'POST',
    body,
  })

export const saveFindingMemory = (projectId: string, body: SaveFindingMemoryPayload) =>
  request<ProjectMemory>(`/api/projects/${encodeURIComponent(projectId)}/memories/findings`, {
    method: 'POST',
    body,
  })

export const updateProjectMemory = (
  projectId: string,
  memoryId: string,
  body: UpdateProjectMemoryPayload,
) =>
  request<ProjectMemory>(
    `/api/projects/${encodeURIComponent(projectId)}/memories/${encodeURIComponent(memoryId)}`,
    { method: 'PUT', body },
  )

export const deleteProjectMemory = (projectId: string, memoryId: string) =>
  request<null>(
    `/api/projects/${encodeURIComponent(projectId)}/memories/${encodeURIComponent(memoryId)}`,
    { method: 'DELETE' },
  )
