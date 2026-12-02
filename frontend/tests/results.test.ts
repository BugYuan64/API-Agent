import { describe, expect, it } from 'vitest'
import {
  assertionVerdict,
  caseVerdict,
  countCaseOutcomes,
  presentManagementError,
  presentResult,
  resultCodeLabel,
  taskProgress,
} from '@/lib/results'

describe('results classification and labels', () => {
  it('case outcomes keep execution errors and unknowns distinct from failed assertions', () => {
    expect(
      ['passed', 'failed', 'error', 'timed_out', 'skipped', 'unknown'].map(status => caseVerdict(status).tone),
    ).toEqual(['success', 'danger', 'danger', 'warning', 'warning', 'neutral'])
    expect(caseVerdict('failed').label).not.toBe(caseVerdict('error').label)
    expect(
      countCaseOutcomes([
        { status: 'passed' },
        { status: 'failed' },
        { status: 'skipped' },
        { status: 'future_status' },
      ])
        .filter(({ count }) => count > 0)
        .map(({ label, count }) => [label, count]),
    ).toEqual([
      ['通过', 1],
      ['未通过', 1],
      ['已跳过', 1],
      ['未评估', 1],
    ])
  })

  it('workflow completion is informational, not a passing verdict', () => {
    expect(taskProgress('completed').tone).toBe('info')
    expect(taskProgress('timed_out').tone).toBe('warning')
    expect(taskProgress('future_status').tone).toBe('neutral')
  })

  it('a local target timeout has its own 504 label without inventing target HTTP', () => {
    const shown = presentResult({
      status: 'timed_out',
      error_kind: 'request_timeout',
      result_code: 'REQUEST_TIMEOUT',
      result_status: 504,
    })
    expect(shown.title).toBe('请求超时')
    expect(shown.resultStatus).toBe(504)
    expect(shown.tone).toBe('warning')
  })

  it('an actual HTTP 504 response remains a target response, not a missing-response timeout', () => {
    const shown = presentResult({ ok: true, result_code: 'HTTP_RESPONSE', result_status: 200 }, 504)
    expect(shown.code).toBe('HTTP_RESPONSE')
    expect(shown.title).toBe('目标返回 HTTP 504')
    expect(shown.tone).toBe('danger')
  })

  it('legacy timeout history and cancellation can be displayed without new fields', () => {
    expect(presentResult({ ok: false, error_kind: 'request_timeout' }).title).toBe('请求超时')
    const cancelled = presentResult({ status: 'cancelled' })
    expect(cancelled.title).toBe('已取消')
    expect(cancelled.tone).toBe('neutral')
    expect(cancelled.resultStatus).toBeNull()
  })

  it('an unassessed assertion is not painted as a failed assertion', () => {
    expect(assertionVerdict(null)).toEqual({ label: '未评估', symbol: '—', tone: 'neutral' })
    expect(assertionVerdict(false).label).toBe('未通过')
    expect(assertionVerdict(true).label).toBe('通过')
  })

  it('a new server result code stays visible instead of becoming success', () => {
    const shown = presentResult({ result_code: 'FUTURE_RESULT', result_status: null })
    expect(shown.title).toMatch(/FUTURE_RESULT/)
    expect(shown.tone).not.toBe('success')
  })

  it('management failures distinguish browser deadline from target timeout and cancellation', () => {
    expect(presentManagementError('client_timeout', 0).code).toBe('BROWSER_TIMEOUT')
    expect(presentManagementError('client_timeout', 0).resultStatus).toBeNull()
    expect(presentManagementError('request_cancelled', 0).tone).toBe('neutral')
    expect(presentManagementError('network_error', 0).code).toBe('MANAGEMENT_CONNECTION_FAILED')
    expect(presentManagementError('target_not_loopback', 400).code).toBe('POLICY_REJECTED')
    expect(presentResult({ error_kind: 'model_authentication_failed' }).code).toBe('MODEL_AUTH_FAILED')
    expect(presentResult({ status: 'completed' }).code).toBe('COMPLETED')
  })

  it('a 3xx response is an informational target result, not a failure', () => {
    const shown = presentResult({ ok: true, result_code: 'HTTP_RESPONSE', result_status: 200 }, 302)
    expect(shown.code).toBe('HTTP_RESPONSE')
    expect(shown.title).toBe('目标返回 HTTP 302')
    expect(shown.tone).toBe('info')
  })

  it('1xx stays neutral so it is never mistaken for a success', () => {
    const shown = presentResult({ ok: true, result_code: 'HTTP_RESPONSE' }, 101)
    expect(shown.tone).toBe('neutral')
  })

  it('the semantic result code is labelled so it cannot be read as a target HTTP status', () => {
    expect(resultCodeLabel(422)).toBe('结果码 422')
    expect(resultCodeLabel(null)).toBeNull()
    expect(resultCodeLabel(undefined)).toBeNull()
  })
})
