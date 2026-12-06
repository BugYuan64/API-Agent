<script setup lang="ts">
/** 接口测试 AI 多轮套件概览面板：展示套件标题、摘要与可点击进入只读回放的子用例芯片列表。 */

import { MessageSquareText, Sparkles } from 'lucide-vue-next'
import type { ConsoleSubCase } from '@/api/types'
import { subCaseBadgeMeta } from '@/lib/consoleHelpers'

defineProps<{
  suiteBadge: string
  suiteTitle: string
  totalRounds: number
  suiteSummary: string | null
  suiteCases: ConsoleSubCase[]
  activeSubCaseId: string | null
}>()

const emit = defineEmits<{
  'select-case': [subCase: ConsoleSubCase]
  'explain-case': [subCase: ConsoleSubCase]
}>()
</script>

<template>
  <section class="suite-overview" aria-label="AI 测试子用例概览">
    <div class="suite-overview-head">
      <span class="tag tag-info"><Sparkles :size="11" aria-hidden="true" /> {{ suiteBadge }}</span>
      <strong class="suite-title truncate" :title="suiteTitle">{{ suiteTitle }}</strong>
      <span v-if="totalRounds > 1" class="tag">
        共 {{ totalRounds }} 轮
      </span>
      <span v-if="suiteCases.length" class="hint suite-count">{{ suiteCases.length }} 条子用例（点击进入只读回放）</span>
    </div>
    <p v-if="suiteSummary" class="suite-summary">{{ suiteSummary }}</p>
    <div v-if="suiteCases.length" class="suite-case-list">
      <div
        v-for="subCase in suiteCases"
        :key="subCase.id"
        class="suite-case-item"
      >
        <button
          type="button"
          class="suite-case-chip"
          :class="{ 'suite-case-chip-active': activeSubCaseId === subCase.id }"
          :aria-current="activeSubCaseId === subCase.id ? 'true' : undefined"
          @click="emit('select-case', subCase)"
        >
          <span class="suite-case-round">R{{ subCase.round_index }}</span>
          <span class="suite-case-method mono">{{ subCase.method }}</span>
          <span class="suite-case-label truncate">{{ subCase.label }}</span>
          <span class="tag" :class="`tag-${subCaseBadgeMeta(subCase).tone}`">
            {{ subCaseBadgeMeta(subCase).label }}
          </span>
        </button>
        <button
          type="button"
          class="suite-explain-btn"
          data-testid="btn-console-subcase-explain"
          title="让 Agent 解释此子用例测试结果"
          @click="emit('explain-case', subCase)"
        >
          <MessageSquareText :size="11" aria-hidden="true" />
          <span>解释</span>
        </button>
      </div>
    </div>
  </section>
</template>

<style scoped>
.suite-overview {
  display: flex;
  flex-direction: column;
  gap: 6px;
  padding: 10px 20px;
  border-bottom: 1px solid var(--border-subtle);
  background: var(--bg-subtle);
  flex: none;
}

.suite-overview-head {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
  min-width: 0;
}

.suite-title {
  font-size: 12.5px;
  color: var(--text-primary);
  min-width: 0;
}

.suite-count {
  margin-left: auto;
  font-size: 11px;
}

.suite-summary {
  margin: 0;
  font-size: 12px;
  color: var(--text-secondary);
  line-height: 1.5;
}

.suite-case-list {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  max-height: 104px;
  overflow-y: auto;
}

.suite-case-item {
  display: inline-flex;
  align-items: center;
  gap: 3px;
  max-width: 100%;
}

.suite-explain-btn {
  display: inline-flex;
  align-items: center;
  gap: 3px;
  padding: 3px 6px;
  border: 1px solid var(--border-subtle);
  border-radius: var(--radius-sm);
  background: transparent;
  color: var(--text-tertiary);
  font-size: 10.5px;
  cursor: pointer;
}

.suite-explain-btn:hover {
  border-color: var(--accent-border);
  color: var(--accent);
  background: var(--accent-soft);
}

.suite-case-chip {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  max-width: 100%;
  padding: 4px 8px;
  border: 1px solid var(--border-default);
  border-radius: var(--radius-sm);
  background: var(--bg-surface);
  color: var(--text-primary);
  font-size: 11.5px;
}

.suite-case-chip:hover {
  border-color: var(--accent-border);
  background: var(--bg-hover);
}

.suite-case-chip-active {
  border-color: var(--accent);
  background: var(--accent-soft);
}

.suite-case-round {
  padding: 1px 4px;
  border-radius: 3px;
  background: var(--bg-subtle);
  color: var(--text-tertiary);
  font: 10px/1.2 var(--font-mono);
}

.suite-case-method {
  font-size: 10.5px;
  font-weight: 600;
  color: var(--text-secondary);
}

.suite-case-label {
  max-width: 220px;
}

@media (max-width: 680px) {
  .suite-overview {
    padding-inline: 12px;
  }
}
</style>
