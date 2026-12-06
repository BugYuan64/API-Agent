<script setup lang="ts">
/** 大模型测试详情面板：展示只读子用例请求/观测快照、选中模型能力与原始元数据明细、以及多轮子用例快速切换卡片。 */

import { computed } from 'vue'
import { MessageSquareText } from 'lucide-vue-next'
import type {
  ModelProfile,
  ModelTestRunDetail,
  ModelTestSubCaseSnapshot,
} from '@/api/types'
import {
  capabilityLabel,
  capabilityTone,
  capOf,
  CATEGORY_LABELS,
  MODALITY_LABELS,
  subCaseStatusLabel,
  type ModelProbeQueueState,
} from '@/lib/modelTesting'
import type { ModelTestingReadonlyReplay } from '@/stores/modelTestingWorkbench'

const props = defineProps<{
  isReadOnlyReplay: boolean
  readonlyReplay: ModelTestingReadonlyReplay | null
  activeModel: ModelProfile | null
  currentRun: ModelTestRunDetail | null
  probingStateOf: (modelId: string) => ModelProbeQueueState | null
  isModelWaiting: (modelId: string) => boolean
}>()

const emit = defineEmits<{
  'select-subcase': [runId: string, subCase: ModelTestSubCaseSnapshot]
  'explain-model': [model: ModelProfile]
  'explain-subcase': [subCase: ModelTestSubCaseSnapshot]
}>()

const readonlyObservationJson = computed(() =>
  JSON.stringify(props.readonlyReplay?.subCase?.observation ?? {}, null, 2),
)

const activeModelRawMetadataJson = computed(() =>
  JSON.stringify(props.activeModel?.raw_metadata ?? {}, null, 2) || '{}',
)
</script>

<template>
  <!-- 子用例只读回放请求快照卡片 -->
  <section v-if="isReadOnlyReplay && readonlyReplay?.subCase" class="panel detail-card replay-snapshot-card">
    <div class="detail-head">
      <div>
        <h2 class="mono">子用例回放快照 · {{ readonlyReplay.subCase.case_id }}</h2>
        <span class="hint">
          第 {{ readonlyReplay.subCase.round_index }} 轮 · 模型 {{ readonlyReplay.subCase.model_id }}
          <template v-if="readonlyReplay.subCase.latency_ms != null"> · 耗时 {{ Math.round(readonlyReplay.subCase.latency_ms) }}ms</template>
          <template v-if="readonlyReplay.subCase.ttft_ms != null"> · TTFT {{ Math.round(readonlyReplay.subCase.ttft_ms) }}ms</template>
        </span>
      </div>
      <span class="badge" :class="`badge-${capabilityTone(readonlyReplay.subCase.status)}`">
        {{ subCaseStatusLabel(readonlyReplay.subCase.status) }}
      </span>
    </div>
    <div class="detail-grid">
      <div class="detail-box">
        <h3>请求参数快照（已脱敏）</h3>
        <dl class="kv-list">
          <dt>Base URL</dt>
          <dd class="mono">{{ readonlyReplay.subCase.request_snapshot?.base_url ?? '—' }}</dd>
          <dt>协议 / 端点</dt>
          <dd class="mono">
            {{ readonlyReplay.subCase.request_snapshot?.protocol ?? '—' }}
            <template v-if="readonlyReplay.subCase.request_snapshot?.endpoint_path">
              · {{ readonlyReplay.subCase.request_snapshot.endpoint_path }}
            </template>
          </dd>
          <dt>探测项</dt>
          <dd>{{ (readonlyReplay.subCase.checks ?? []).join(', ') || '—' }}</dd>
          <dt>单次超时</dt>
          <dd class="mono">{{ readonlyReplay.subCase.request_snapshot?.timeout_seconds ?? '—' }} s</dd>
        </dl>
      </div>
      <div class="detail-box detail-raw">
        <h3>观测快照</h3>
        <pre class="mono raw-json">{{ readonlyObservationJson }}</pre>
      </div>
    </div>
  </section>

  <!-- 选中模型详情面板 -->
  <section v-if="activeModel" class="panel detail-card">
    <div class="detail-head">
      <div>
        <div class="detail-title-row">
          <h2 class="mono">{{ activeModel.id }}</h2>
          <span
            v-if="isModelWaiting(activeModel.id)"
            class="badge badge-waiting"
            :class="probingStateOf(activeModel.id) === 'queued' ? 'badge-queued' : 'badge-probing'"
          >
            <svg
              class="probe-spinner probe-spinner-sm"
              :class="{ 'probe-spinner-queued': probingStateOf(activeModel.id) === 'queued' }"
              viewBox="0 0 20 20"
              fill="none"
              aria-hidden="true"
            >
              <circle class="probe-spinner-track" cx="10" cy="10" r="7.2" />
              <circle class="probe-spinner-arc" cx="10" cy="10" r="7.2" />
            </svg>
            <span>{{ probingStateOf(activeModel.id) === 'queued' ? '队列等待中…' : '正在探测中…' }}</span>
          </span>
        </div>
        <span class="hint">
          类型：{{ CATEGORY_LABELS[activeModel.model_type] }}
          <template v-if="activeModel.owned_by"> · 提供方：{{ activeModel.owned_by }}</template>
        </span>
      </div>
      <div class="legend">
        <button
          type="button"
          class="btn btn-ghost btn-sm"
          data-testid="btn-model-detail-explain"
          title="让 Agent 结合详细探测证据解释该模型表现"
          @click="emit('explain-model', activeModel)"
        >
          <MessageSquareText :size="12" aria-hidden="true" />
          <span>让 Agent 解释</span>
        </button>
        <span class="mod-chip mod-probed">实测支持</span>
        <span class="mod-chip mod-meta">元数据声明</span>
        <span class="mod-chip mod-inferred">规则推断</span>
        <span class="mod-chip mod-unsupported">实测不支持</span>
      </div>
    </div>

    <div class="detail-grid">
      <div class="detail-box">
        <h3>可用性与进阶能力</h3>
        <dl class="kv-list">
          <dt>可用性</dt>
          <dd>{{ capabilityLabel(activeModel.availability, 'availability') }} — {{ activeModel.availability.detail || '尚未执行探测' }}</dd>
          <dt>工具调用</dt>
          <dd>{{ capabilityLabel(activeModel.tool_calling, 'tool') }} — {{ activeModel.tool_calling.detail || '尚未执行探测' }}</dd>
          <dt>流式 SSE</dt>
          <dd>{{ capabilityLabel(activeModel.streaming, 'streaming') }} — {{ capOf(activeModel.streaming).detail || '尚未执行探测' }}</dd>
          <dt>结构化输出</dt>
          <dd>{{ capabilityLabel(activeModel.structured_output, 'structured') }} — {{ capOf(activeModel.structured_output).detail || '尚未执行探测' }}</dd>
        </dl>
      </div>

      <div class="detail-box">
        <h3>模态明细</h3>
        <dl class="kv-list">
          <dt>输入模态</dt>
          <dd>
            <span v-for="m in activeModel.input_modalities" :key="`d-in-${m.modality}`" class="detail-mod">
              {{ MODALITY_LABELS[m.modality] }}（{{ m.detail || m.status }}）
            </span>
            <span v-if="!activeModel.input_modalities.length">暂无记录</span>
          </dd>
          <dt>输出模态</dt>
          <dd>
            <span v-for="m in activeModel.output_modalities" :key="`d-out-${m.modality}`" class="detail-mod">
              {{ MODALITY_LABELS[m.modality] }}（{{ m.detail || m.status }}）
            </span>
            <span v-if="!activeModel.output_modalities.length">暂无记录</span>
          </dd>
        </dl>
      </div>
    </div>

    <details class="raw-meta-fold">
      <summary>原始元数据 (/models)</summary>
      <pre class="mono raw-json">{{ activeModelRawMetadataJson }}</pre>
    </details>
  </section>

  <!-- 当前运行的多轮子用例快照快速切换列表 -->
  <section v-if="currentRun?.sub_cases?.length" class="panel detail-card subcases-card">
    <div class="detail-head">
      <h2>探测子用例明细（{{ currentRun.sub_cases.length }}）</h2>
      <span class="hint">点击任意子用例进入只读回放</span>
    </div>
    <div class="subcase-chips">
      <button
        v-for="sub in currentRun.sub_cases"
        :key="sub.case_id"
        type="button"
        class="subcase-chip"
        :class="{ 'subcase-chip-active': readonlyReplay?.caseId === sub.case_id }"
        @click="emit('select-subcase', currentRun.id, sub)"
      >
        <span class="mono">R{{ sub.round_index }}</span>
        <span class="mono">{{ sub.model_id }}</span>
        <span class="badge" :class="`badge-${capabilityTone(sub.status)}`">{{ subCaseStatusLabel(sub.status) }}</span>
        <span v-if="sub.latency_ms != null" class="hint mono">{{ Math.round(sub.latency_ms) }}ms</span>
      </button>
    </div>
  </section>
</template>

<style scoped>
.detail-card {
  padding: 14px 18px;
  display: flex;
  flex-direction: column;
  gap: 12px;
  flex: none;
}

.detail-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  flex-wrap: wrap;
}

.detail-head h2 {
  margin: 0;
  font-size: 14px;
}

.detail-title-row {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.legend {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}

.detail-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 10px;
}

.raw-meta-fold {
  border-top: 1px solid var(--border-subtle);
  padding-top: 8px;
}

.raw-meta-fold > summary {
  font-size: 11.5px;
  font-weight: 600;
  color: var(--text-tertiary);
  cursor: pointer;
  user-select: none;
}

.raw-meta-fold[open] .raw-json {
  margin-top: 8px;
  padding: 8px 10px;
  border-radius: 6px;
  background: var(--bg-subtle);
}

.replay-snapshot-card .detail-grid {
  grid-template-columns: repeat(2, minmax(0, 1fr));
}

.detail-box {
  padding: 11px 13px;
  border-radius: var(--radius-md);
  border: 1px solid var(--border-subtle);
  background: var(--bg-subtle);
}

.detail-box h3 {
  margin: 0 0 8px;
  font-size: 12px;
  color: var(--text-secondary);
}

.kv-list {
  margin: 0;
  display: grid;
  gap: 6px;
  font-size: 12px;
}

.kv-list dt {
  font-size: 11px;
  color: var(--text-tertiary);
}

.kv-list dd {
  margin: 0;
  color: var(--text-primary);
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}

.detail-mod {
  font-size: 11.5px;
}

.raw-json {
  margin: 0;
  max-height: 150px;
  overflow: auto;
  font-size: 11px;
  line-height: 1.5;
  color: var(--text-secondary);
  white-space: pre-wrap;
  word-break: break-word;
}

.subcase-chips {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}

.subcase-chip {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 5px 9px;
  border: 1px solid var(--border-subtle);
  border-radius: var(--radius-sm);
  background: var(--bg-subtle);
  color: var(--text-primary);
  font-size: 11.5px;
  cursor: pointer;
}

.subcase-chip:hover {
  background: var(--bg-hover);
  border-color: var(--border-strong);
}

.subcase-chip-active {
  border-color: var(--accent);
  background: var(--accent-soft);
}

@media (max-width: 1180px) {
  .detail-grid,
  .replay-snapshot-card .detail-grid { grid-template-columns: 1fr; }
}
</style>
