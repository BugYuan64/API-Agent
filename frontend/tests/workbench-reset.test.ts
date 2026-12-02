import { describe, expect, it } from 'vitest'
import { resetWorkbench } from '@/lib/workbenchReset'

describe('workbenchReset', () => {
  it('reset removes workbench preferences and cache but preserves model and history data', async () => {
    const retained = [
      'api-agent.chat-history.console',
      'api-agent.chat.console.some-id',
      'api-agent.chat-execution.console.some-id',
      'api-agent.llm',
      'unrelated',
    ]
    const removed = [
      'api-agent.layout.console.chat',
      'api-agent.test-settings',
      'api-agent.settings.model_testing',
      'api-agent.console.settings',
      'api-agent.websocket.send-interval-ms',
      'api-agent.theme',
      'api-agent.sidebar-collapsed',
      'api-agent.palette',
      'api-agent.engine',
      'api-agent.url-prefixes',
    ]
    const keys = new Set([...removed, ...retained])
    const caches = new Set(['test-cache'])

    await resetWorkbench(
      {
        get length() {
          return keys.size
        },
        key: index => [...keys][index] ?? null,
        removeItem: key => {
          keys.delete(key)
        },
      },
      {
        keys: async () => [...caches],
        delete: async key => caches.delete(key),
      },
    )

    expect([...keys]).toEqual(retained)
    expect(caches.size).toBe(0)
  })
})
