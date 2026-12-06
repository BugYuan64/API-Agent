/** 跨页面切换保留的工作台运行句柄与只读回放状态：按 PageScope 隔离，切页不丢后台任务或选中上下文。 */
import { defineStore } from 'pinia'
import { reactive, ref } from 'vue'
import type { SoloTestHandoffPayload, SoloTestTargetScope } from '@/lib/soloTestHandoff'

/** 五个工作台页面的规范作用域标识（含项目多 URL 工作台）。 */
export type PageScope = 'console' | 'websocket' | 'tasks' | 'model_testing' | 'workbench'

export const PAGE_SCOPES: readonly PageScope[] = [
  'console',
  'websocket',
  'tasks',
  'model_testing',
  'workbench',
] as const

/** 点击 AI 回复中的用例超链接后进入的只读回放目标。 */
export interface ReadonlyReplayState {
  historyId: string
  caseId: string
  round?: number
  label?: string
}

function createScopeMap<T>(initial: T): Record<PageScope, T> {
  return {
    console: initial,
    websocket: initial,
    tasks: initial,
    model_testing: initial,
    workbench: initial,
  }
}

function normalizeId(value: string | null | undefined): string | null {
  if (!value) return null
  const trimmed = value.trim()
  return trimmed ? trimmed : null
}

/** 统一保存五个工作台作用域的后台运行 ID、历史选中 ID、助手运行 ID、只读回放与单独测试预填上下文。 */
export const useWorkbenchRunsStore = defineStore('workbenchRuns', () => {
  const activeRunId = reactive<Record<PageScope, string | null>>(createScopeMap<string | null>(null))
  const activeHistoryId = reactive<Record<PageScope, string | null>>(createScopeMap<string | null>(null))
  const activeAssistantRunId = reactive<Record<PageScope, string | null>>(createScopeMap<string | null>(null))
  const readonlyReplay = reactive<Record<PageScope, ReadonlyReplayState | null>>(
    createScopeMap<ReadonlyReplayState | null>(null),
  )
  /** 从工作台「单独测试」确认跳转至对应测试页的一次性内存预填数据，消费即清除。 */
  const pendingSoloPrefill = ref<SoloTestHandoffPayload | null>(null)

  /** 写入一次性跨页单独测试预填负载；传 null 清空。 */
  function setSoloPrefill(payload: SoloTestHandoffPayload | null): void {
    pendingSoloPrefill.value = payload ? { ...payload } : null
  }

  /** 按目标作用域消费并清除一次性预填负载，仅匹配对应测试页时返回。 */
  function consumeSoloPrefill<S extends SoloTestTargetScope>(
    scope: S,
  ): Extract<SoloTestHandoffPayload, { scope: S }> | null {
    if (!pendingSoloPrefill.value || pendingSoloPrefill.value.scope !== scope) {
      return null
    }
    const matched = pendingSoloPrefill.value as Extract<SoloTestHandoffPayload, { scope: S }>
    pendingSoloPrefill.value = null
    return matched
  }

  /** 记录指定作用域当前正在运行的后台任务 ID。 */
  function setActiveRun(scope: PageScope, runId: string | null): void {
    activeRunId[scope] = normalizeId(runId)
  }

  /** 记录指定作用域当前选中的历史记录 ID。 */
  function setActiveHistory(scope: PageScope, historyId: string | null): void {
    activeHistoryId[scope] = normalizeId(historyId)
  }

  /** 记录指定作用域当前活跃的 Agent 助手运行 ID。 */
  function setActiveAssistantRun(scope: PageScope, runId: string | null): void {
    activeAssistantRunId[scope] = normalizeId(runId)
  }

  /** 为指定作用域进入子用例只读回放态。 */
  function enterReadonlyReplay(scope: PageScope, payload: ReadonlyReplayState): void {
    readonlyReplay[scope] = { ...payload }
  }

  /** 退出指定作用域的只读回放态。 */
  function exitReadonlyReplay(scope: PageScope): void {
    readonlyReplay[scope] = null
  }

  /** 清空指定作用域的运行态句柄、回放态及同作用域未消费的单独测试预填。 */
  function resetScope(scope: PageScope): void {
    activeRunId[scope] = null
    activeHistoryId[scope] = null
    activeAssistantRunId[scope] = null
    readonlyReplay[scope] = null
    if (pendingSoloPrefill.value?.scope === scope) {
      pendingSoloPrefill.value = null
    }
  }

  return {
    activeRunId,
    activeHistoryId,
    activeAssistantRunId,
    readonlyReplay,
    pendingSoloPrefill,
    setActiveRun,
    setActiveHistory,
    setActiveAssistantRun,
    enterReadonlyReplay,
    exitReadonlyReplay,
    setSoloPrefill,
    consumeSoloPrefill,
    resetScope,
  }
})

/** 安全获取工作台运行句柄 Store；在无 Pinia 上下文的孤立单测中返回 null 而不抛错。 */
export function useOptionalWorkbenchRunsStore(): ReturnType<typeof useWorkbenchRunsStore> | null {
  try {
    return useWorkbenchRunsStore()
  } catch {
    return null
  }
}
