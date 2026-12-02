import { defineComponent } from 'vue'
import { mount } from '@vue/test-utils'
import { describe, expect, it, vi } from 'vitest'
import { ApiError, describeError, readConsoleFrames, request } from '@/api/client'
import { usePolling } from '@/composables/usePolling'

function deferred<T = unknown>() {
  let resolve!: (value: T) => void
  let reject!: (reason?: unknown) => void
  const promise = new Promise<T>((yes, no) => {
    resolve = yes
    reject = no
  })
  return { promise, resolve, reject }
}

const settle = async () => {
  for (let i = 0; i < 12; i++) await Promise.resolve()
}

function mountPolling<T>(options: Parameters<typeof usePolling<T>>[0]) {
  let poll!: ReturnType<typeof usePolling<T>>
  const Host = defineComponent({
    setup() {
      poll = usePolling(options)
      return () => null
    },
  })
  const wrapper = mount(Host)
  return { poll, wrapper }
}

describe('transport and polling lifecycle', () => {
  it('restarting an in-flight poll resumes the new generation without concurrent GETs', async () => {
    vi.useFakeTimers()
    const first = deferred<string>()
    const second = deferred<string>()
    const values: string[] = []
    let calls = 0

    const { poll, wrapper } = mountPolling<string>({
      fetch: () => (++calls === 1 ? first.promise : second.promise),
      onResult: value => values.push(value),
      isTerminal: () => false,
      intervalMs: 10,
    })

    poll.start()
    poll.start()
    expect(calls).toBe(1)

    first.resolve('stale')
    await settle()
    if (calls === 1) {
      await vi.advanceTimersByTimeAsync(15)
    }
    expect(calls).toBe(2)

    second.resolve('current')
    await settle()
    expect(values).toEqual(['current'])

    poll.stop()
    wrapper.unmount()
  })

  it('unmount aborts an in-flight poll and suppresses its late result', async () => {
    vi.useFakeTimers()
    const pending = deferred<string>()
    const values: string[] = []
    let signal: AbortSignal | undefined

    const { poll, wrapper } = mountPolling<string>({
      fetch: current => {
        signal = current
        return pending.promise
      },
      onResult: value => values.push(value),
      isTerminal: () => false,
      intervalMs: 10,
    })
    poll.start()

    wrapper.unmount()
    pending.resolve('late')
    await settle()

    expect(signal?.aborted).toBe(true)
    expect(values).toEqual([])
    expect(vi.getTimerCount()).toBe(0)
  })

  it('a pre-aborted signal never starts an HTTP request', async () => {
    let calls = 0
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => {
        calls++
        return new Response('{}')
      }),
    )
    const controller = new AbortController()
    controller.abort()
    await expect(request('/fixture', { signal: controller.signal })).rejects.toMatchObject({
      code: 'request_cancelled',
    })
    expect(calls).toBe(0)
  })

  it('HTTP timeout remains active while reading the response body', async () => {
    vi.useFakeTimers()
    const body = deferred<string>()
    vi.stubGlobal(
      'fetch',
      vi.fn(async (_url: string, options?: RequestInit) => {
        options?.signal?.addEventListener('abort', () => body.reject(new Error('body aborted')))
        return { ok: true, text: () => body.promise } as unknown as Response
      }),
    )

    const reading = request('/fixture', { timeoutMs: 5000 })
    const rejection = expect(reading).rejects.toMatchObject({
      code: 'client_timeout',
      status: 0,
    })
    await settle()
    expect(vi.getTimerCount()).toBe(1)

    await vi.advanceTimersByTimeAsync(5000)
    await rejection
    expect(vi.getTimerCount()).toBe(0)
  })

  it('caller cancellation during body reading is distinct from the browser deadline', async () => {
    vi.useFakeTimers()
    const body = deferred<string>()
    const caller = new AbortController()
    vi.stubGlobal(
      'fetch',
      vi.fn(async (_url: string, options?: RequestInit) => {
        options?.signal?.addEventListener('abort', () => body.reject(new Error('cancelled')))
        return { ok: true, text: () => body.promise } as unknown as Response
      }),
    )

    const reading = request('/fixture', { signal: caller.signal })
    const rejection = expect(reading).rejects.toMatchObject({ code: 'request_cancelled' })
    await settle()

    caller.abort()
    await rejection
    expect(vi.getTimerCount()).toBe(0)
  })

  it('console preserves a structured 504 result so it can be displayed and saved', async () => {
    const result = {
      ok: false,
      request: { method: 'GET', url: '/fixture' },
      response: null,
      error_kind: 'request_timeout',
      result_code: 'REQUEST_TIMEOUT',
      result_status: 504,
      elapsed_ms: 50,
    }
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => new Response(JSON.stringify(result), { status: 504 })),
    )
    expect(await request('/fixture', { acceptResultErrors: true })).toEqual(result)
  })

  it('console opt-in does not hide a management validation or policy rejection', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(
        async () =>
          new Response(
            JSON.stringify({ error: { code: 'target_not_allowed', message: 'Target rejected' } }),
            { status: 400 },
          ),
      ),
    )
    await expect(request('/fixture', { acceptResultErrors: true })).rejects.toMatchObject({
      status: 400,
      code: 'target_not_allowed',
    })
  })

  it('live console publishes split UTF-8 events before the result arrives', async () => {
    const events: unknown[] = []
    const observed = deferred<void>()
    let stream!: ReadableStreamDefaultController<Uint8Array>
    const body = new ReadableStream<Uint8Array>({
      start(controller) {
        stream = controller
      },
    })
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => new Response(body, { headers: { 'Content-Type': 'application/x-ndjson' } })),
    )

    const reading = request('/fixture', {
      readResponse: response =>
        readConsoleFrames(response, frame => {
          events.push(frame)
          if (frame.type === 'sse_event') observed.resolve()
        }),
    })
    const result = { ok: true }
    const first = { type: 'sse_event', event: { event: 'message', data: '中文' } }
    const bytes = Buffer.from(JSON.stringify(first) + '\n')
    const split = bytes.indexOf(Buffer.from('中')) + 1
    stream.enqueue(bytes.subarray(0, split))
    stream.enqueue(bytes.subarray(split))
    await observed.promise
    expect(events).toEqual([first])

    stream.enqueue(Buffer.from(JSON.stringify({ type: 'result', result }) + '\n'))
    expect(await reading).toEqual(result)
  })

  it('live console reports an interrupted stream when no final frame arrives', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(
        async () =>
          new Response('{"type":"sse_start"}\n', {
            headers: { 'Content-Type': 'application/x-ndjson' },
          }),
      ),
    )
    await expect(
      request('/fixture', { readResponse: response => readConsoleFrames(response, () => {}) }),
    ).rejects.toMatchObject({ code: 'incomplete_stream' })
  })

  it('describeError includes sanitized validation field details alongside request_id', () => {
    const error = new ApiError(
      422,
      'validation_error',
      'Request validation failed',
      [{ field: 'generation_model', reason: 'Extra inputs are not permitted' }],
      'ea6bea6c-1234-5678-9abc-def012345678',
    )
    expect(describeError(error)).toBe(
      'Request validation failed：generation_model: Extra inputs are not permitted（request_id ea6bea6c）',
    )
  })
})
