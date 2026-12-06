<script setup lang="ts">
/**
 * 历史验收发现的原运行证据回看弹窗：
 * - 点击对话回复下方的「历史发现证据」芯片或项目记忆弹窗中的「查看原运行证据」时打开；
 * - 展示原验收运行的环境、目录版本、目标节点与匹配断言明细，并支持一键在工作台载入该次历史运行。
 */
import { computed } from 'vue'
import { ExternalLink, Loader2 } from 'lucide-vue-next'
import AppModal from '@/components/AppModal.vue'
import type { AcceptanceEvidence, AcceptanceRunDetail } from '@/api/workbench'
import { COPY } from '@/lib/copy'

export interface MemoryEvidenceFilter {
  runId: string
  evidenceId?: string | null
  targetUrlId?: string | null
  endpointKey?: string | null
  caseId?: string | null
  roundIndex?: number | null
  label?: string
  scopeNote?: string
}

const props = defineProps<{
  open: boolean
  loading: boolean
  error: string
  run: AcceptanceRunDetail | null
  filter: MemoryEvidenceFilter | null
}>()

const emit = defineEmits<{
  (event: 'update:open', value: boolean): void
  (event: 'load-run', runId: string): void
}>()

const matchedEvidence = computed<AcceptanceEvidence[]>(() => {
  const all = props.run?.evidence ?? []
  const f = props.filter
  if (!f || !all.length) return all.slice(0, 15)

  if (f.evidenceId) {
    const exact = all.filter(item => item.id === f.evidenceId)
    if (exact.length) return exact
  }
  const narrow = all.filter(item => {
    if (f.targetUrlId && item.target_url_id && item.target_url_id !== f.targetUrlId) return false
    if (f.endpointKey && item.target_key !== f.endpointKey) return false
    if (f.caseId && item.case_id !== f.caseId) return false
    if (f.roundIndex != null && item.round_index !== f.roundIndex) return false
    return true
  })
  if (narrow.length) return narrow.slice(0, 20)

  if (f.endpointKey) {
    const byEp = all.filter(item => item.target_key === f.endpointKey)
    if (byEp.length) return byEp.slice(0, 20)
  }
  const failedOnly = all.filter(item => item.passed === false)
  return (failedOnly.length ? failedOnly : all).slice(0, 15)
})

const subtitle = computed(() => {
  if (!props.run) return props.filter?.label || ''
  const bits = [
    props.run.name || `运行 ${props.run.id.slice(0, 8)}`,
    props.run.environment_name || '默认环境',
    `目录 v${props.run.catalog_version}`,
  ]
  return bits.join(' · ')
})

/** 将断言期望/实际值格式化为单行可读字符串并按长度截断。 */
function formatValue(val: unknown): string {
  if (val === undefined) return '—'
  if (val === null) return 'null'
  if (typeof val === 'string') return val.length > 100 ? `${val.slice(0, 100)}…` : val
  const text = JSON.stringify(val)
  return text.length > 120 ? `${text.slice(0, 120)}…` : text
}

/** 将后端验收裁定枚举映射为中文展示标签。 */
function verdictText(verdict: string): string {
  switch (verdict) {
    case 'passed':
      return '通过'
    case 'failed':
      return '存在失败'
    case 'insufficient_evidence':
      return '证据不足'
    default:
      return verdict || '已完成'
  }
}
</script>

<template>
  <AppModal
    :open="open"
    :title="COPY.projectMemory.evidenceModalTitle"
    :subtitle="subtitle"
    width="720px"
    @update:open="emit('update:open', $event)"
  >
    <div class="ev-modal-body" data-testid="memory-evidence-modal">
      <div v-if="filter?.scopeNote" class="ev-scope-banner" data-testid="memory-evidence-scope-note">
        <strong>{{ COPY.projectMemory.historicalBadge }}：</strong>
        <span>{{ filter.scopeNote }}；以下为原运行冻结证据，请结合本次实际执行确认结论。</span>
      </div>

      <div v-if="loading" class="ev-state">
        <Loader2 :size="16" class="spinning" />
        <span>正在读取原运行结构化证据…</span>
      </div>

      <div v-else-if="error" class="ev-state is-error">
        {{ error }}
      </div>

      <template v-else-if="run">
        <div class="ev-run-meta mono">
          <span class="tag tag-neutral">运行 {{ run.id.slice(0, 8) }}</span>
          <span class="tag" :class="run.verdict === 'passed' ? 'tag-success' : 'tag-danger'">
            {{ verdictText(run.verdict) }}
          </span>
          <span v-if="run.environment_name" class="tag tag-info">{{ run.environment_name }}</span>
          <span class="tag tag-neutral">目录 v{{ run.catalog_version }}</span>
          <span v-if="run.ended_at || run.created_at" class="ev-time">
            {{ (run.ended_at || run.created_at).slice(0, 19).replace('T', ' ') }}
          </span>
        </div>

        <div v-if="matchedEvidence.length === 0" class="ev-empty">
          该次验收运行未包含可展示的明细断言记录。
        </div>

        <ul v-else class="ev-list" data-testid="memory-evidence-list">
          <li
            v-for="ev in matchedEvidence"
            :key="ev.id"
            class="ev-item"
            :data-passed="String(ev.passed)"
            data-testid="memory-evidence-row"
          >
            <div class="ev-item-head mono">
              <span class="ev-mark">{{ ev.passed === true ? '✓' : ev.passed === false ? '✕' : '?' }}</span>
              <strong>{{ ev.target_key }}</strong>
              <span v-if="ev.target_label" class="tag tag-neutral">{{ ev.target_label }}</span>
              <span class="tag tag-neutral">Round {{ ev.round_index }}</span>
              <span v-if="ev.http_status != null" class="tag tag-neutral">HTTP {{ ev.http_status }}</span>
              <span v-if="ev.latency_ms != null" class="ev-lat">{{ Math.round(ev.latency_ms) }}ms</span>
            </div>
            <div v-if="ev.case_name" class="ev-case-name">用例：{{ ev.case_name }}</div>
            <div class="ev-assert mono">
              <code>{{ ev.kind }}<template v-if="ev.pointer"> {{ ev.pointer }}</template></code>
              <div
                v-if="ev.expected !== undefined && ev.expected !== null"
                class="ev-compare"
              >
                <span class="ev-side is-expected">
                  <span class="ev-side-tag">期望</span>
                  <span class="ev-side-val">{{ formatValue(ev.expected) }}</span>
                </span>
                <span class="ev-arrow" aria-hidden="true">→</span>
                <span class="ev-side is-actual" :data-passed="String(ev.passed)">
                  <span class="ev-side-tag">实际</span>
                  <span class="ev-side-val">{{ formatValue(ev.actual) }}</span>
                </span>
              </div>
              <span v-else-if="ev.actual !== undefined" class="ev-side is-actual">
                <span class="ev-side-tag">实际</span>
                <span class="ev-side-val">{{ formatValue(ev.actual) }}</span>
              </span>
            </div>
            <div v-if="ev.message" class="ev-msg">{{ ev.message }}</div>
          </li>
        </ul>
      </template>
    </div>

    <template #footer>
      <button
        v-if="run"
        type="button"
        class="btn btn-sm btn-primary"
        data-testid="btn-load-source-run"
        @click="emit('load-run', run.id)"
      >
        <ExternalLink :size="13" />
        <span>{{ COPY.projectMemory.loadSourceRun }}</span>
      </button>
      <button type="button" class="btn btn-ghost btn-sm" @click="emit('update:open', false)">
        关闭
      </button>
    </template>
  </AppModal>
</template>

<style scoped>
.ev-modal-body {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.ev-scope-banner {
  padding: 8px 10px;
  border: 1.4px solid var(--warning-border);
  border-radius: var(--radius-ink-sm);
  background: var(--warning-soft);
  color: var(--text-primary);
  font-size: 12px;
  line-height: 1.5;
}

.ev-state {
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 8px;
  padding: 24px 12px;
  color: var(--text-tertiary);
  font-size: 12.5px;
}

.ev-state.is-error {
  color: var(--danger);
}

.ev-run-meta {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px;
  font-size: 11.5px;
}

.ev-time {
  color: var(--text-tertiary);
  margin-left: auto;
}

.ev-empty {
  padding: 20px;
  text-align: center;
  border: 1px dashed var(--border-default);
  border-radius: var(--radius-ink-sm);
  color: var(--text-tertiary);
  font-size: 12.5px;
}

.ev-list {
  list-style: none;
  margin: 0;
  padding: 0;
  display: flex;
  flex-direction: column;
  gap: 8px;
  max-height: 400px;
  overflow-y: auto;
}

.ev-item {
  padding: 9px 11px;
  border: 1.4px solid var(--border-subtle);
  border-radius: var(--radius-ink-sm);
  background: var(--bg-canvas);
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.ev-item[data-passed='false'] {
  border-color: var(--danger-border);
  background: var(--danger-soft);
}

.ev-item-head {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px;
  font-size: 12px;
}

.ev-mark {
  font-weight: 700;
}

.ev-lat {
  color: var(--text-tertiary);
  font-size: 11px;
}

.ev-case-name {
  font-size: 12px;
  color: var(--text-secondary);
}

.ev-assert {
  display: flex;
  flex-direction: column;
  gap: 5px;
  font-size: 11.5px;
  color: var(--text-primary);
}

.ev-assert code {
  align-self: flex-start;
  background: var(--bg-surface);
  padding: 1px 6px;
  border-radius: 4px;
}

.ev-compare {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px;
}

.ev-side {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  padding: 2px 7px;
  border-radius: 6px;
  background: var(--bg-surface);
  border: 1px solid var(--border-subtle);
  max-width: 100%;
  word-break: break-word;
}

.ev-side.is-actual[data-passed='true'] {
  border-color: var(--success-border, var(--border-subtle));
  background: var(--success-soft);
  color: var(--success);
}

.ev-side.is-actual[data-passed='false'] {
  border-color: var(--danger-border);
  background: color-mix(in srgb, var(--danger) 12%, var(--bg-surface));
  color: var(--danger);
}

.ev-side-tag {
  font-size: 10px;
  font-weight: 700;
  opacity: 0.72;
  flex: none;
}

.ev-side-val {
  font-weight: 600;
}

.ev-arrow {
  font-weight: 700;
  color: var(--text-tertiary);
}

.ev-msg {
  font-size: 12px;
  color: var(--text-secondary);
  line-height: 1.5;
}
</style>
