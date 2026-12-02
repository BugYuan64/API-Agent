import { describe, expect, it } from 'vitest'
import { activeStreamWait, buildTaskDraftGroups, buildTaskResultTree } from '@/lib/taskResults'
import type { Catalog, TaskCaseResult, TaskRecord, TaskSnapshot, TestCase } from '@/api/tasks'

const requestCase = (
  path: string,
  method = 'GET',
  protocol: TestCase['protocol'] = 'http',
): TestCase => ({
  name: '重复名称',
  protocol,
  method,
  path,
  source: 'document',
  kind: 'document',
  assertions: [],
})

const caseResult = (index: number, status: string): TaskCaseResult => ({
  index,
  name: '用例',
  protocol: 'http',
  source: 'document',
  status,
  assertions: [],
})

describe('taskResults tree and stream waits', () => {
  it('saved operations retain their template, variant cases and per-index verdicts during polling', () => {
    const cases = [
      requestCase('/users/7?mode=short'),
      requestCase('/users/0'),
      requestCase('/users/7?mode=full'),
      requestCase('/users/me'),
    ]
    const snapshot: TaskSnapshot = {
      cases,
      operations: [
        { path: '/users/{id}', example_index: 2, case_indices: [1, 2] },
        { path: '/users/me', example_index: 3, case_indices: [3] },
      ],
      warnings: [],
      engine: 'native',
    }
    const groups = buildTaskResultTree(snapshot, [caseResult(1, 'failed'), caseResult(0, 'passed')])
    expect(groups.map(group => group.path)).toEqual(['/users/{id}', '/users/me'])
    expect(groups[0].example).toBe(cases[2])
    expect(groups[0].cases.map(item => [item.index, item.result?.status])).toEqual([
      [0, 'passed'],
      [1, 'failed'],
      [2, undefined],
    ])
    expect(groups[1].cases[0].result).toBeUndefined()
  })

  it('each interface counts only its recorded outcomes, including legacy results and newly polled cases', () => {
    const snapshot: TaskSnapshot = {
      cases: [
        requestCase('/items?q=one'),
        requestCase('/items?q=two'),
        requestCase('/items?q=three'),
        requestCase('/items', 'POST'),
        requestCase('/items?archive=true', 'POST'),
        requestCase('/profiles'),
      ],
      warnings: [],
      engine: 'native',
    }
    const results = [
      caseResult(0, 'passed'),
      caseResult(1, 'passed'),
      caseResult(3, 'failed'),
      caseResult(4, 'unrecognized_verdict'),
    ]
    const counts = (records: TaskCaseResult[]) =>
      buildTaskResultTree(snapshot, records).map(group =>
        group.outcomes.map(({ status, count }) => [status, count]),
      )
    expect(counts(results)).toEqual([
      [['passed', 2]],
      [
        ['failed', 1],
        ['unknown', 1],
      ],
      [],
    ])
    expect(counts([...results, caseResult(2, 'skipped')])).toEqual([
      [
        ['passed', 2],
        ['skipped', 1],
      ],
      [
        ['failed', 1],
        ['unknown', 1],
      ],
      [],
    ])
  })

  it('older history groups by protocol, method and path without treating query variants as new APIs', () => {
    const snapshot: TaskSnapshot = {
      cases: [
        requestCase('/items?q=one'),
        requestCase('/items?q=two'),
        requestCase('/items', 'POST'),
        requestCase('/items', 'GET', 'sse'),
      ],
      warnings: [],
      engine: 'native',
    }
    const groups = buildTaskResultTree(snapshot, [])
    expect(
      groups.map(group => [group.protocol, group.method, group.path, group.cases.map(item => item.index)]),
    ).toEqual([
      ['http', 'GET', '/items', [0, 1]],
      ['http', 'POST', '/items', [2]],
      ['sse', 'GET', '/items', [3]],
    ])
    expect(groups[0].example).toBeUndefined()
    expect(groups[0].cases[1].input.path).toBe('/items?q=two')
  })

  it('stream waits track the active unfinished case and clear at completion or cancellation', () => {
    const task: TaskRecord = {
      id: 't1',
      status: 'running',
      stage: 'executing',
      current_index: 0,
      created_at: '2026-12-01T00:00:00Z',
      error_kind: null,
      results: [],
      summary: null,
      snapshot: {
        cases: [requestCase('/chat'), requestCase('/ws', 'GET', 'websocket')],
        warnings: [],
        engine: 'native',
      },
    }
    expect(activeStreamWait(task)).toBeNull()
    const waiting: TaskRecord = { ...task, active_stream: 'sse' }
    expect(activeStreamWait(waiting)).toEqual({ index: 0, label: '等待 SSE 流结束' })
    expect(activeStreamWait({ ...waiting, results: [caseResult(0, 'passed')] })).toBeNull()
    expect(activeStreamWait({ ...waiting, status: 'cancelled' })).toBeNull()
    expect(activeStreamWait({ ...waiting, stage: 'summarizing' })).toBeNull()
    expect(activeStreamWait({ ...task, current_index: 1 })).toEqual({
      index: 1,
      label: '等待 WebSocket 观察结束',
    })
  })

  it('contract boundary cases do not inflate the per-operation test count', () => {
    const catalog: Catalog = {
      format: 'openapi',
      cases: [],
      warnings: [],
      endpoints: [
        {
          ...requestCase('/items/1', 'DELETE'),
          path_template: '/items/{id}',
          generated_cases: [
            { ...requestCase('/items/2', 'DELETE'), source: 'generated', kind: 'contract' },
            { ...requestCase('/items/3', 'DELETE'), source: 'generated', kind: 'test' },
          ],
        },
      ],
    }
    const [group] = buildTaskDraftGroups(catalog)
    expect(group.testCount).toBe(1)
    expect(group.cases.map(item => item.label)).toEqual(['契约示例', '契约示例', 'test'])
  })
})
