/** Browser-local transcripts for real test executions, including pre-existing links. */
import type { CaseLinkBlock, CaseLinkTone, MemoryRefBlock, PageScope } from '@/api/types'

const VALID_SCOPES: ReadonlySet<string> = new Set<PageScope>([
  'console',
  'websocket',
  'tasks',
  'model_testing',
  'workbench',
])

const VALID_TONES: ReadonlySet<string> = new Set<CaseLinkTone>([
  'success',
  'danger',
  'warning',
  'info',
  'neutral',
])

const transcriptPrefix = (scope: string) => `api-agent.chat.${scope}.`
const executionPrefix = (scope: string) => `api-agent.chat-execution.${scope}.`

export function chatTranscriptKey(scope: string, executionId: string): string {
  let transcriptId = executionId
  try {
    transcriptId = window.localStorage.getItem(`${executionPrefix(scope)}${executionId}`) ?? executionId
  } catch {
    // Use the direct key if storage is unavailable.
  }
  return `${transcriptPrefix(scope)}${transcriptId}`
}

export function removeTestChat(scope: string, executionId: string): void {
  try {
    window.localStorage.removeItem(chatTranscriptKey(scope, executionId))
    window.localStorage.removeItem(`${executionPrefix(scope)}${executionId}`)
  } catch {
    // Storage failure must not undo deletion of the test itself.
  }
}

/** Only called after explicitly clearing all tests for this scope. */
export function clearTestChats(scope: string): void {
  try {
    const storage = window.localStorage
    for (let index = storage.length - 1; index >= 0; index--) {
      const key = storage.key(index)
      if (key?.startsWith(transcriptPrefix(scope)) || key?.startsWith(executionPrefix(scope))) storage.removeItem(key)
    }
    storage.removeItem(`api-agent.chat-history.${scope}`)
  } catch {
    // Keep the execution history clear even if browser storage is blocked.
  }
}

function normalizeTone(raw: unknown): CaseLinkTone {
  if (typeof raw !== 'string') return 'neutral'
  const lowered = raw.trim().toLowerCase()
  if (VALID_TONES.has(lowered)) return lowered as CaseLinkTone
  if (lowered === 'error' || lowered === 'failed' || lowered === 'fail') return 'danger'
  if (lowered === 'ok' || lowered === 'passed' || lowered === 'pass' || lowered === 'available') return 'success'
  if (lowered === 'warn' || lowered === 'partial' || lowered === 'cancelled') return 'warning'
  return 'neutral'
}

/** 校验并规范化来自后端流或持久化线程的单条 CaseLinkBlock；非法项返回 null。 */
export function normalizeCaseLinkBlock(value: unknown): CaseLinkBlock | null {
  if (!value || typeof value !== 'object' || Array.isArray(value)) return null
  const raw = value as Record<string, unknown>
  if (raw.type !== 'case_link') return null
  if (typeof raw.scope !== 'string' || !VALID_SCOPES.has(raw.scope)) return null
  if (typeof raw.history_id !== 'string' || !raw.history_id.trim()) return null
  if (typeof raw.case_id !== 'string' || !raw.case_id.trim()) return null

  const historyId = raw.history_id.trim()
  const caseId = raw.case_id.trim()
  const rawRound = typeof raw.round === 'number' ? raw.round : Number(raw.round)
  const round = Number.isFinite(rawRound) && rawRound >= 1 ? Math.trunc(rawRound) : 1
  const label = typeof raw.label === 'string' && raw.label.trim() ? raw.label.trim() : caseId
  const status = typeof raw.status === 'string' && raw.status.trim() ? raw.status.trim() : 'completed'

  return {
    type: 'case_link',
    scope: raw.scope as PageScope,
    history_id: historyId,
    case_id: caseId,
    round,
    label,
    status,
    tone: normalizeTone(raw.tone),
  }
}

/** 批量过滤并规范化 CaseLinkBlock 列表。 */
export function normalizeCaseLinkBlocks(values: unknown): CaseLinkBlock[] {
  if (!Array.isArray(values)) return []
  const result: CaseLinkBlock[] = []
  for (const item of values) {
    const normalized = normalizeCaseLinkBlock(item)
    if (normalized) result.push(normalized)
  }
  return result
}

/** 按 (scope, history_id, round, case_id) 去重 CaseLinkBlock，保留首次出现顺序并采用最新状态。 */
export function dedupeCaseLinkBlocks(blocks: CaseLinkBlock[]): CaseLinkBlock[] {
  const map = new Map<string, CaseLinkBlock>()
  for (const block of blocks) {
    const key = `${block.scope}:${block.history_id}:${block.round}:${block.case_id}`
    map.set(key, block)
  }
  return [...map.values()]
}

/** 校验并规范化来自后端流或持久化线程的单条历史发现溯源块（memory_ref）。 */
export function normalizeMemoryRefBlock(value: unknown): MemoryRefBlock | null {
  if (!value || typeof value !== 'object' || Array.isArray(value)) return null
  const raw = value as Record<string, unknown>
  if (raw.type !== 'memory_ref') return null
  const memoryId = typeof raw.memory_id === 'string' ? raw.memory_id.trim() : ''
  const runId = typeof raw.run_id === 'string' ? raw.run_id.trim() : ''
  if (!memoryId || !runId) return null

  const label =
    typeof raw.label === 'string' && raw.label.trim()
      ? raw.label.trim()
      : typeof raw.endpoint_key === 'string' && raw.endpoint_key.trim()
        ? raw.endpoint_key.trim()
        : '原运行证据'

  return {
    type: 'memory_ref',
    memory_id: memoryId,
    prompt_tag: typeof raw.prompt_tag === 'string' ? raw.prompt_tag.trim() : undefined,
    kind: raw.kind === 'preference' ? 'preference' : 'finding',
    label,
    project_id: typeof raw.project_id === 'string' ? raw.project_id.trim() : undefined,
    run_id: runId,
    run_name: typeof raw.run_name === 'string' ? raw.run_name.trim() : undefined,
    evidence_id: typeof raw.evidence_id === 'string' && raw.evidence_id.trim() ? raw.evidence_id.trim() : null,
    target_url_id: typeof raw.target_url_id === 'string' && raw.target_url_id.trim() ? raw.target_url_id.trim() : null,
    target_label: typeof raw.target_label === 'string' ? raw.target_label.trim() : undefined,
    target_url: typeof raw.target_url === 'string' ? raw.target_url.trim() : undefined,
    endpoint_key: typeof raw.endpoint_key === 'string' ? raw.endpoint_key.trim() : undefined,
    case_id: typeof raw.case_id === 'string' && raw.case_id.trim() ? raw.case_id.trim() : null,
    case_name: typeof raw.case_name === 'string' ? raw.case_name.trim() : undefined,
    round_index: typeof raw.round_index === 'number' && Number.isFinite(raw.round_index) ? raw.round_index : null,
    environment_name: typeof raw.environment_name === 'string' ? raw.environment_name.trim() : undefined,
    catalog_version:
      typeof raw.catalog_version === 'number' && Number.isFinite(raw.catalog_version)
        ? raw.catalog_version
        : null,
    observed_at: typeof raw.observed_at === 'string' ? raw.observed_at.trim() : null,
    scope_match: typeof raw.scope_match === 'string' ? raw.scope_match.trim() : undefined,
    scope_note: typeof raw.scope_note === 'string' ? raw.scope_note.trim() : undefined,
    is_historical_observation: Boolean(raw.is_historical_observation),
    cited: Boolean(raw.cited),
  }
}

/** 批量过滤并规范化 MemoryRefBlock 列表。 */
export function normalizeMemoryRefBlocks(values: unknown): MemoryRefBlock[] {
  if (!Array.isArray(values)) return []
  const result: MemoryRefBlock[] = []
  for (const item of values) {
    const normalized = normalizeMemoryRefBlock(item)
    if (normalized) result.push(normalized)
  }
  return result
}

/** 按 (memory_id, run_id) 去重 MemoryRefBlock。 */
export function dedupeMemoryRefBlocks(blocks: MemoryRefBlock[]): MemoryRefBlock[] {
  const map = new Map<string, MemoryRefBlock>()
  for (const block of blocks) {
    const key = `${block.memory_id}:${block.run_id}`
    map.set(key, block)
  }
  return [...map.values()]
}

/** 发送新消息后触发旧对话缓存清理的对话轮数阈值（>= 5 轮即立刻清理；用户发出 + AI 回复 = 1 轮）。 */
export const CONTEXT_TRIGGER_ROUNDS = 5
/** 触发清理后仅保留发送新消息的前 1 轮对话。 */
export const CONTEXT_KEEP_PRIOR_ROUNDS = 1

export interface ChatTurnLike {
  role: 'user' | 'assistant'
  content: string
}

/** 将按时间顺序排列的对话消息按逻辑轮次分组（相邻 user + assistant 计为 1 轮，孤立消息单独计 1 轮）。 */
export function splitConversationRounds<T extends ChatTurnLike>(messages: readonly T[]): T[][] {
  const rounds: T[][] = []
  let idx = 0
  while (idx < messages.length) {
    const cur = messages[idx]
    const next = idx + 1 < messages.length ? messages[idx + 1] : undefined
    if (cur.role === 'user' && next && next.role === 'assistant') {
      rounds.push([cur, next])
      idx += 2
      continue
    }
    rounds.push([cur])
    idx += 1
  }
  return rounds
}

export interface PrunedSendContext<T extends ChatTurnLike> {
  compressed: boolean
  archivedRounds: number
  keptPriorRounds: number
  baseTurns: T[]
  displayTurns: T[]
}

/** 发送新消息时按轮数判断上下文：若加上新消息后对话轮数 >= 5，立即清空旧缓存，仅保留发送新消息的前 1 轮对话。 */
export function pruneContextForNewMessage<T extends ChatTurnLike>(
  previous: readonly T[],
  newMessage: T,
  triggerRounds = CONTEXT_TRIGGER_ROUNDS,
  keepPriorRounds = CONTEXT_KEEP_PRIOR_ROUNDS,
): PrunedSendContext<T> {
  const priorRounds = splitConversationRounds(previous)
  const totalRoundsAfterSend = priorRounds.length + 1
  if (totalRoundsAfterSend >= triggerRounds && priorRounds.length >= keepPriorRounds) {
    const keptPrior = priorRounds.slice(-keepPriorRounds).flat()
    const archivedRounds = Math.max(0, priorRounds.length - keepPriorRounds)
    return {
      compressed: archivedRounds > 0,
      archivedRounds,
      keptPriorRounds: keepPriorRounds,
      baseTurns: keptPrior,
      displayTurns: [...keptPrior, newMessage],
    }
  }
  const copied = previous.slice()
  return {
    compressed: false,
    archivedRounds: 0,
    keptPriorRounds: priorRounds.length,
    baseTurns: copied,
    displayTurns: [...copied, newMessage],
  }
}
