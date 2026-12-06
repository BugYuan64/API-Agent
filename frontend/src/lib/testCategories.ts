/**
 * 十类 API 测试维度权威元数据（唯一数据源）。
 *
 * 职责：集中维护 10 类测试的完整名称、图表短标签与验证证据说明，
 * 供工作台 API 类型、统计分析引擎、结果流与图表组件统一复用，避免多处复制文案漂移。
 */

export type TestCategory =
  | 'functional'
  | 'validation'
  | 'exception'
  | 'auth'
  | 'security'
  | 'idempotency'
  | 'workflow'
  | 'performance'
  | 'dependency_fault'
  | 'compatibility'

export interface TestCategoryInfo {
  id: TestCategory
  label: string
  shortLabel: string
  evidence: string
}

export const TEST_CATEGORIES: readonly TestCategoryInfo[] = [
  { id: 'functional', label: '正向功能', shortLabel: '功能', evidence: '有效数据 + HTTP/结构/业务断言 + 回读/只读库校验' },
  { id: 'validation', label: '参数校验', shortLabel: '校验', evidence: '缺参 / null / 空串 / 类型错 / 边界值的字段级错误' },
  { id: 'exception', label: '异常安全', shortLabel: '异常', evidence: '约定异常错误码格式 + 零堆栈与内部详情泄露检测' },
  { id: 'auth', label: '鉴权与权限', shortLabel: '鉴权', evidence: '未登录、过期会话与多角色数据归属授权矩阵' },
  { id: 'security', label: '安全防护', shortLabel: '安全', evidence: '源码参数绑定/输出编码防护 + 脱敏与限流固定回归' },
  { id: 'idempotency', label: '幂等与并发', shortLabel: '幂等', evidence: '隔离数据重复提交/并发竞争 + 最终业务状态一致性' },
  { id: 'workflow', label: '业务流程', shortLabel: '流程', evidence: '多步骤变量提取传递 + 独立会话 + 前置失败影响标注' },
  { id: 'performance', label: '性能基准', shortLabel: '性能', evidence: '分档并发 P95/P99、吞吐、错误率、稳态与首访对比' },
  { id: 'dependency_fault', label: '依赖容错', shortLabel: '容错', evidence: '依赖替身延迟/超时/错误下的重试次数与降级结果' },
  { id: 'compatibility', label: '兼容与回归', shortLabel: '兼容', evidence: '旧版契约差异对比 + 受影响基线用例新版本复跑' },
] as const

export const TEST_CATEGORY_LABEL: Record<TestCategory, string> = Object.fromEntries(
  TEST_CATEGORIES.map(c => [c.id, c.label]),
) as Record<TestCategory, string>

export const TEST_CATEGORY_SHORT_LABEL: Record<TestCategory, string> = Object.fromEntries(
  TEST_CATEGORIES.map(c => [c.id, c.shortLabel]),
) as Record<TestCategory, string>
