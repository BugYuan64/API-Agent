<script setup lang="ts">
/** 长连接 AI 多轮测试套件面板：展示轮次进度、冷却提示、摘要与可点击只读回放的子用例芯片列表。 */

import { MessageSquareText, Sparkles } from 'lucide-vue-next'
import type { StreamSession, StreamSubCaseSummary, StreamSuiteStatus } from '@/api/types'
import { subCaseStatusLabel, subCaseTone, type StreamSubCaseTone } from '@/lib/streamTimeline'

defineProps<{
  suiteStatus: StreamSuiteStatus | null
  session: StreamSession | null
  suiteSummaryText: string | null
  subCases: StreamSubCaseSummary[]
  subCasesHistoryId: string | null
  activeHistoryId: string | null
  readonlyCaseId: string | null
}>()

const emit = defineEmits<{
  'inspect-case': [
    historyId: string,
    caseId: string,
    meta: { round: number; label: string; status: string; tone: StreamSubCaseTone },
  ]
  'explain-case': [item: StreamSubCaseSummary]
}>()
</script>

<template>
  <div class="suite-panel">
    <div class="suite-panel-head">
      <span class="suite-panel-title">
        <Sparkles :size="13" aria-hidden="true" />
        {{ suiteStatus?.title || session?.title || 'AI 多轮 WebSocket 测试套件' }}
      </span>
      <div class="suite-panel-meta">
        <span v-if="suiteStatus" class="tag tag-info">
          第 {{ suiteStatus.current_round }} / {{ suiteStatus.total_rounds }} 轮
        </span>
        <span v-if="suiteStatus && suiteStatus.total_cases > 0" class="suite-count">
          已完成 {{ suiteStatus.completed_cases }} / {{ suiteStatus.total_cases }} 用例
        </span>
        <span v-else-if="subCases.length" class="suite-count">
          共 {{ subCases.length }} 条子用例
        </span>
        <span v-if="suiteStatus?.stage === 'cooling_down'" class="tag tag-warning">
          冷却中{{ suiteStatus.cooldown_remaining_ms != null ? ` · ${suiteStatus.cooldown_remaining_ms}ms` : '' }}
        </span>
      </div>
    </div>
    <p v-if="suiteSummaryText" class="suite-summary">{{ suiteSummaryText }}</p>
    <div v-if="subCases.length" class="subcase-list" role="group" aria-label="AI 测试子用例列表">
      <div
        v-for="item in subCases"
        :key="item.id"
        class="subcase-item-wrap"
      >
        <button
          type="button"
          class="subcase-chip"
          :class="[
            `subcase-tone-${subCaseTone(item)}`,
            { 'subcase-chip-active': readonlyCaseId === item.id },
          ]"
          :aria-current="readonlyCaseId === item.id ? 'true' : undefined"
          @click="
            emit('inspect-case', item.parent_session_id || subCasesHistoryId || activeHistoryId || '', item.id, {
              round: item.round_index,
              label: item.label,
              status: item.status,
              tone: subCaseTone(item),
            })
          "
        >
          <span class="subcase-round">R{{ item.round_index }}</span>
          <span class="subcase-name">{{ item.label }}</span>
          <span class="subcase-status">{{ subCaseStatusLabel(item.status) }}</span>
        </button>
        <button
          type="button"
          class="subcase-explain-btn"
          data-testid="btn-ws-subcase-explain"
          title="让 Agent 解释此 WebSocket 子用例结果"
          @click="emit('explain-case', item)"
        >
          <MessageSquareText :size="11" aria-hidden="true" />
          <span>解释</span>
        </button>
      </div>
    </div>
  </div>
</template>

<style scoped>
.suite-panel {
  display: flex;
  flex-direction: column;
  gap: 7px;
  padding: 10px 16px;
  border-bottom: 1px solid var(--border-subtle);
  background: var(--bg-subtle);
  flex: none;
}

.suite-panel-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  flex-wrap: wrap;
}

.suite-panel-title {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  font-size: 12px;
  font-weight: 600;
  color: var(--text-primary);
}

.suite-panel-meta {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}

.suite-count {
  font-size: 11px;
  color: var(--text-secondary);
}

.suite-summary {
  margin: 0;
  font-size: 11.5px;
  color: var(--text-secondary);
  line-height: 1.5;
}

.subcase-list {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}

.subcase-item-wrap {
  display: inline-flex;
  align-items: center;
  gap: 3px;
}

.subcase-explain-btn {
  display: inline-flex;
  align-items: center;
  gap: 3px;
  height: 25px;
  padding: 0 6px;
  border: 1px solid var(--border-subtle);
  border-radius: var(--radius-sm);
  background: transparent;
  color: var(--text-tertiary);
  font-size: 10.5px;
  cursor: pointer;
}

.subcase-explain-btn:hover {
  border-color: var(--accent-border);
  color: var(--accent);
  background: var(--accent-soft);
}

.subcase-chip {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  height: 25px;
  padding: 0 8px;
  border: 1px solid var(--border-default);
  border-radius: var(--radius-sm);
  background: var(--bg-surface);
  color: var(--text-primary);
  font-size: 11px;
  cursor: pointer;
  transition: border-color var(--motion-fast), background var(--motion-fast);
}

.subcase-chip:hover {
  border-color: var(--accent-border);
  background: var(--bg-hover);
}

.subcase-chip-active {
  border-color: var(--ink-blue);
  border-width: 1.8px;
  background: var(--accent-soft);
}

.subcase-round {
  font-family: var(--font-mono);
  font-size: 10px;
  color: var(--text-tertiary);
}

.subcase-name {
  max-width: 180px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.subcase-status {
  font-size: 10px;
  font-weight: 600;
}

.subcase-tone-success .subcase-status { color: var(--success); }
.subcase-tone-danger .subcase-status { color: var(--danger); }
.subcase-tone-warning .subcase-status { color: var(--warning); }
.subcase-tone-info .subcase-status { color: var(--info); }
.subcase-tone-neutral .subcase-status { color: var(--text-tertiary); }
</style>
