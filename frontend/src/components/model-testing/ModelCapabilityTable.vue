<script setup lang="ts">
/** 大模型能力矩阵表格面板：承载类型页签、搜索、多维筛选、实时探测进度条与吸顶操作列模型表。 */

import { computed, ref } from 'vue'
import { Cpu, Filter, MessageSquareText, RotateCcw, Search, Square, Wrench } from 'lucide-vue-next'
import EmptyState from '@/components/EmptyState.vue'
import LazyStatusSvg from '@/components/LazyStatusSvg.vue'
import type { ModelCategory, ModelProfile, ProbeCheckName } from '@/api/types'
import {
  AVAILABILITY_OPTIONS,
  capabilityLabel,
  capabilityTone,
  capOf,
  CATEGORY_LABELS,
  categoryTone,
  INPUT_MODALITY_OPTIONS,
  MODALITY_LABELS,
  modalityClass,
  OUTPUT_MODALITY_OPTIONS,
  TOOL_OPTIONS,
  typeSourceLabel,
  type ModelCategoryTab,
  type ModelProbeQueueState,
  type ModelTestingLiveStage,
} from '@/lib/modelTesting'
import type {
  AvailabilityFilter,
  InputModalityFilter,
  OutputModalityFilter,
  ToolFilter,
} from '@/stores/modelTestingWorkbench'

const props = defineProps<{
  modelsCount: number
  filteredModels: ModelProfile[]
  categoryTabs: ModelCategoryTab[]
  categoryFilter: 'all' | ModelCategory
  searchQuery: string
  availabilityFilter: AvailabilityFilter
  toolFilter: ToolFilter
  inputModalityFilter: InputModalityFilter
  outputModalityFilter: OutputModalityFilter
  hasActiveFilters: boolean
  selectedIdSet: Set<string>
  allFilteredSelected: boolean
  activeModelId: string | null
  isReadOnlyReplay: boolean
  enabledChecksCount: number
  hasPersistentRunApi: boolean
  liveRunning: boolean
  probing: boolean
  liveStage: ModelTestingLiveStage
  currentRound: number
  totalRounds: number
  cooldownMs: number
  cooldownRemainingMs: number | null
  probingCompleted: number
  probingTotal: number
  activeProbingCount: number
  queuedProbingCount: number
  probeProgressPercent: number
  cancellingRun: boolean
  probingStateOf: (modelId: string) => ModelProbeQueueState | null
  isModelWaiting: (modelId: string) => boolean
  hasQueuedCheck: (modelId: string, check: ProbeCheckName) => boolean
  waitLabelFor: (modelId: string) => string
}>()

const emit = defineEmits<{
  'update:categoryFilter': [value: 'all' | ModelCategory]
  'update:searchQuery': [value: string]
  'update:availabilityFilter': [value: AvailabilityFilter]
  'update:toolFilter': [value: ToolFilter]
  'update:inputModalityFilter': [value: InputModalityFilter]
  'update:outputModalityFilter': [value: OutputModalityFilter]
  'update:activeModelId': [value: string]
  'reset-filters': []
  'toggle-selection': [id: string]
  'toggle-select-all': []
  'probe-model': [id: string]
  'explain-model': [model: ModelProfile]
  'stop-probing': []
}>()

const filtersCollapsedByUser = ref(false)
const showFilterRow = computed(
  () =>
    props.hasActiveFilters ||
    (props.modelsCount > 0 && !filtersCollapsedByUser.value),
)
</script>

<template>
  <section class="panel matrix-card">
    <div class="matrix-toolbar">
      <div class="category-tabs">
        <button
          v-for="tab in categoryTabs"
          :key="tab.key"
          type="button"
          class="cat-chip"
          :class="{ 'cat-chip-active': categoryFilter === tab.key }"
          @click="emit('update:categoryFilter', tab.key)"
        >
          <span>{{ tab.label }}</span>
          <span class="cat-count">{{ tab.count }}</span>
        </button>
      </div>
      <div class="toolbar-right">
        <div class="search-box">
          <Search :size="13" />
          <input
            :value="searchQuery"
            class="input search-input"
            placeholder="筛选模型 ID 或提供方…"
            spellcheck="false"
            @input="emit('update:searchQuery', ($event.target as HTMLInputElement).value)"
          />
        </div>
        <button
          v-if="modelsCount > 0"
          type="button"
          class="btn btn-ghost btn-sm filter-toggle-btn"
          :class="{ 'is-active': showFilterRow }"
          :aria-expanded="showFilterRow"
          data-testid="btn-toggle-model-filters"
          @click="filtersCollapsedByUser = !filtersCollapsedByUser"
        >
          <Filter :size="12" aria-hidden="true" />
          <span>筛选</span>
        </button>
        <button
          v-if="filteredModels.length"
          type="button"
          class="btn btn-sm"
          :disabled="isReadOnlyReplay"
          @click="emit('toggle-select-all')"
        >
          {{ allFilteredSelected ? '取消全选' : `全选（${filteredModels.length}）` }}
        </button>
      </div>
    </div>

    <!-- 轻量化多维筛选条（空状态自动隐藏，有模型时清爽单行呈现且可一键折叠） -->
    <div v-show="showFilterRow" class="filter-row" role="group" aria-label="模型多维筛选条件">
      <span class="filter-label">
        <Filter :size="12" aria-hidden="true" />
        筛选
      </span>
      <select
        :value="availabilityFilter"
        class="select filter-select"
        aria-label="按可用性筛选"
        @change="emit('update:availabilityFilter', ($event.target as HTMLSelectElement).value as AvailabilityFilter)"
      >
        <option v-for="opt in AVAILABILITY_OPTIONS" :key="opt.value" :value="opt.value">
          {{ opt.label }}
        </option>
      </select>
      <select
        :value="toolFilter"
        class="select filter-select"
        aria-label="按工具调用筛选"
        @change="emit('update:toolFilter', ($event.target as HTMLSelectElement).value as ToolFilter)"
      >
        <option v-for="opt in TOOL_OPTIONS" :key="opt.value" :value="opt.value">
          {{ opt.label }}
        </option>
      </select>
      <select
        :value="inputModalityFilter"
        class="select filter-select"
        aria-label="按输入模态筛选"
        @change="emit('update:inputModalityFilter', ($event.target as HTMLSelectElement).value as InputModalityFilter)"
      >
        <option v-for="opt in INPUT_MODALITY_OPTIONS" :key="opt.value" :value="opt.value">
          {{ opt.label }}
        </option>
      </select>
      <select
        :value="outputModalityFilter"
        class="select filter-select"
        aria-label="按输出模态筛选"
        @change="emit('update:outputModalityFilter', ($event.target as HTMLSelectElement).value as OutputModalityFilter)"
      >
        <option v-for="opt in OUTPUT_MODALITY_OPTIONS" :key="opt.value" :value="opt.value">
          {{ opt.label }}
        </option>
      </select>
      <span v-if="modelsCount && hasActiveFilters" class="filter-count mono">
        命中 {{ filteredModels.length }} / {{ modelsCount }}
      </span>
      <button
        v-if="hasActiveFilters"
        type="button"
        class="btn btn-ghost btn-sm reset-filter-btn"
        @click="emit('reset-filters')"
      >
        <RotateCcw :size="12" />
        重置筛选
      </button>
    </div>

    <!-- 实时探测进度条（含多轮轮次与冷却状态） -->
    <div v-if="probing" class="probe-queue-bar" role="status" aria-live="polite">
      <div class="probe-queue-main">
        <LazyStatusSvg variant="testing" :size="16" />
        <span v-if="liveStage === 'cooling_down'" class="probe-queue-text">
          轮间冷却中（第 <strong class="mono">{{ currentRound }} / {{ totalRounds }}</strong> 轮，剩余
          <strong class="mono">{{ cooldownRemainingMs ?? cooldownMs }}ms</strong>）
        </span>
        <span v-else-if="totalRounds > 1" class="probe-queue-text">
          第 <strong class="mono">{{ currentRound || 1 }} / {{ totalRounds }}</strong> 轮探测中：已完成
          <strong class="mono">{{ probingCompleted }} / {{ probingTotal }}</strong>
        </span>
        <span v-else class="probe-queue-text">
          消费队列并发探测中：已完成 <strong class="mono">{{ probingCompleted }} / {{ probingTotal }}</strong>
        </span>
        <span v-if="activeProbingCount > 0" class="probe-queue-chip probe-queue-chip-active mono">探测中 {{ activeProbingCount }}</span>
        <span v-if="queuedProbingCount > 0" class="probe-queue-chip mono">排队中 {{ queuedProbingCount }}</span>
      </div>
      <div class="probe-queue-right">
        <div class="probe-progress-track" aria-hidden="true">
          <div class="probe-progress-fill" :style="{ width: `${probeProgressPercent}%` }" />
        </div>
        <button type="button" class="btn btn-ghost btn-sm stop-probe-btn" :disabled="cancellingRun" @click="emit('stop-probing')">
          <Square :size="11" />
          停止
        </button>
      </div>
    </div>

    <div v-if="!modelsCount" class="matrix-empty">
      <EmptyState
        :icon="Cpu"
        title="尚未拉取模型"
        description="在左侧填写 Base URL 与 API Key 后点击「拉取模型列表」，即可查看模型分类、可用性、工具调用与输入/输出模态。"
      />
    </div>

    <div v-else-if="!filteredModels.length" class="matrix-empty">
      <EmptyState
        :icon="Filter"
        title="没有符合筛选条件的模型"
        description="可放宽可用性、工具调用或模态筛选条件，或点击下方按钮重置筛选。"
      />
      <div class="empty-actions">
        <button type="button" class="btn btn-sm" @click="emit('reset-filters')">
          <RotateCcw :size="13" />
          重置筛选
        </button>
      </div>
    </div>

    <div v-else class="table-wrap">
      <table class="model-table">
        <thead>
          <tr>
            <th class="col-check">
              <input
                type="checkbox"
                :checked="allFilteredSelected"
                :disabled="isReadOnlyReplay"
                aria-label="全选当前模型"
                @change="emit('toggle-select-all')"
              />
            </th>
            <th>模型 ID</th>
            <th>模型类型</th>
            <th>可用性</th>
            <th>工具调用</th>
            <th>流式 / 结构化</th>
            <th>输入模态</th>
            <th>输出模态</th>
            <th class="col-actions">操作</th>
          </tr>
        </thead>
        <tbody>
          <tr
            v-for="item in filteredModels"
            :key="item.id"
            :class="{
              'row-active': activeModelId === item.id,
              'row-probing': probingStateOf(item.id) === 'probing',
              'row-queued': probingStateOf(item.id) === 'queued',
            }"
            @click="emit('update:activeModelId', item.id)"
          >
            <td class="col-check" @click.stop>
              <input
                type="checkbox"
                :checked="selectedIdSet.has(item.id)"
                :disabled="isReadOnlyReplay"
                :aria-label="`选择 ${item.id}`"
                @change="emit('toggle-selection', item.id)"
              />
            </td>
            <td>
              <div class="model-id mono">{{ item.id }}</div>
              <div v-if="item.owned_by" class="model-owner">{{ item.owned_by }}</div>
            </td>
            <td>
              <span class="badge" :class="`badge-${categoryTone(item.model_type)}`">
                {{ CATEGORY_LABELS[item.model_type] }}
              </span>
              <span v-if="typeSourceLabel(item.type_source)" class="source-hint">
                {{ typeSourceLabel(item.type_source) }}
              </span>
            </td>
            <td>
              <span
                v-if="isModelWaiting(item.id) && (hasQueuedCheck(item.id, 'availability') || hasQueuedCheck(item.id, 'output_modalities'))"
                class="badge badge-waiting"
                :class="probingStateOf(item.id) === 'queued' ? 'badge-queued' : 'badge-probing'"
              >
                <svg
                  class="probe-spinner probe-spinner-sm"
                  :class="{ 'probe-spinner-queued': probingStateOf(item.id) === 'queued' }"
                  viewBox="0 0 20 20"
                  fill="none"
                  aria-hidden="true"
                >
                  <circle class="probe-spinner-track" cx="10" cy="10" r="7.2" />
                  <circle class="probe-spinner-arc" cx="10" cy="10" r="7.2" />
                </svg>
                <span>{{ waitLabelFor(item.id) }}</span>
              </span>
              <span
                v-else
                class="badge"
                :class="`badge-${capabilityTone(item.availability.status)}`"
                :title="item.availability.detail || ''"
              >
                {{ capabilityLabel(item.availability, 'availability') }}
              </span>
            </td>
            <td>
              <span
                v-if="isModelWaiting(item.id) && hasQueuedCheck(item.id, 'tool_calling')"
                class="badge badge-waiting"
                :class="probingStateOf(item.id) === 'queued' ? 'badge-queued' : 'badge-probing'"
              >
                <svg
                  class="probe-spinner probe-spinner-sm"
                  :class="{ 'probe-spinner-queued': probingStateOf(item.id) === 'queued' }"
                  viewBox="0 0 20 20"
                  fill="none"
                  aria-hidden="true"
                >
                  <circle class="probe-spinner-track" cx="10" cy="10" r="7.2" />
                  <circle class="probe-spinner-arc" cx="10" cy="10" r="7.2" />
                </svg>
                <span>{{ waitLabelFor(item.id) }}</span>
              </span>
              <span
                v-else
                class="badge"
                :class="`badge-${capabilityTone(item.tool_calling.status)}`"
                :title="item.tool_calling.detail || ''"
              >
                <Wrench v-if="item.tool_calling.status === 'supported'" :size="11" />
                {{ capabilityLabel(item.tool_calling, 'tool') }}
              </span>
            </td>
            <td>
              <div class="modality-group">
                <span
                  v-if="isModelWaiting(item.id) && hasQueuedCheck(item.id, 'streaming')"
                  class="badge badge-waiting"
                  :class="probingStateOf(item.id) === 'queued' ? 'badge-queued' : 'badge-probing'"
                >
                  <svg
                    class="probe-spinner probe-spinner-sm"
                    :class="{ 'probe-spinner-queued': probingStateOf(item.id) === 'queued' }"
                    viewBox="0 0 20 20"
                    fill="none"
                    aria-hidden="true"
                  >
                    <circle class="probe-spinner-track" cx="10" cy="10" r="7.2" />
                    <circle class="probe-spinner-arc" cx="10" cy="10" r="7.2" />
                  </svg>
                  <span>{{ probingStateOf(item.id) === 'queued' ? '排队中' : '流式探测' }}</span>
                </span>
                <span
                  v-else
                  class="badge"
                  :class="`badge-${capabilityTone(capOf(item.streaming).status)}`"
                  :title="capOf(item.streaming).detail || '流式 SSE 尚未探测'"
                >
                  {{ capabilityLabel(item.streaming, 'streaming') }}
                </span>
                <span
                  v-if="isModelWaiting(item.id) && hasQueuedCheck(item.id, 'structured_output')"
                  class="badge badge-waiting"
                  :class="probingStateOf(item.id) === 'queued' ? 'badge-queued' : 'badge-probing'"
                >
                  <svg
                    class="probe-spinner probe-spinner-sm"
                    :class="{ 'probe-spinner-queued': probingStateOf(item.id) === 'queued' }"
                    viewBox="0 0 20 20"
                    fill="none"
                    aria-hidden="true"
                  >
                    <circle class="probe-spinner-track" cx="10" cy="10" r="7.2" />
                    <circle class="probe-spinner-arc" cx="10" cy="10" r="7.2" />
                  </svg>
                  <span>{{ probingStateOf(item.id) === 'queued' ? '排队中' : '结构探测' }}</span>
                </span>
                <span
                  v-else
                  class="badge"
                  :class="`badge-${capabilityTone(capOf(item.structured_output).status)}`"
                  :title="capOf(item.structured_output).detail || '结构化输出尚未探测'"
                >
                  {{ capabilityLabel(item.structured_output, 'structured') }}
                </span>
              </div>
            </td>
            <td>
              <div class="modality-group">
                <span
                  v-for="mod in item.input_modalities"
                  :key="`in-${mod.modality}`"
                  class="mod-chip"
                  :class="modalityClass(mod)"
                  :title="mod.detail || mod.source"
                >
                  {{ MODALITY_LABELS[mod.modality] }}
                </span>
                <span v-if="!item.input_modalities.length" class="muted-dash">—</span>
              </div>
            </td>
            <td>
              <div class="modality-group">
                <span
                  v-for="mod in item.output_modalities"
                  :key="`out-${mod.modality}`"
                  class="mod-chip"
                  :class="modalityClass(mod)"
                  :title="mod.detail || mod.source"
                >
                  {{ MODALITY_LABELS[mod.modality] }}
                </span>
                <span v-if="!item.output_modalities.length" class="muted-dash">—</span>
              </div>
            </td>
            <td class="col-actions" @click.stop>
              <div class="row-actions-group">
                <button
                  type="button"
                  class="btn btn-sm row-probe-btn"
                  :class="{ 'btn-loading': isModelWaiting(item.id) }"
                  :disabled="isReadOnlyReplay || isModelWaiting(item.id) || !enabledChecksCount || (hasPersistentRunApi && liveRunning)"
                  @click="emit('probe-model', item.id)"
                >
                  <svg
                    v-if="isModelWaiting(item.id)"
                    class="probe-spinner probe-spinner-sm"
                    :class="{ 'probe-spinner-queued': probingStateOf(item.id) === 'queued' }"
                    viewBox="0 0 20 20"
                    fill="none"
                    aria-hidden="true"
                  >
                    <circle class="probe-spinner-track" cx="10" cy="10" r="7.2" />
                    <circle class="probe-spinner-arc" cx="10" cy="10" r="7.2" />
                  </svg>
                  <span>{{ isModelWaiting(item.id) ? waitLabelFor(item.id) : '探测' }}</span>
                </button>
                <button
                  type="button"
                  class="btn btn-ghost btn-sm row-explain-btn"
                  data-testid="btn-model-row-explain"
                  title="让 Agent 解释该模型的探测结果与适用场景"
                  @click="emit('explain-model', item)"
                >
                  <MessageSquareText :size="12" aria-hidden="true" />
                  <span>Agent</span>
                </button>
              </div>
            </td>
          </tr>
        </tbody>
      </table>
    </div>
  </section>
</template>

<style scoped>
/* 矩阵表格与多维筛选 */
.matrix-card {
  display: flex;
  flex-direction: column;
  overflow: hidden;
  flex: none;
}

.matrix-toolbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding: 8px 12px;
  border-bottom: 1px solid var(--border-subtle);
  background: var(--bg-surface);
  flex-wrap: wrap;
  flex: none;
}

.filter-toggle-btn {
  height: 26px;
  padding: 0 8px;
  font-size: 11.5px;
  color: var(--text-secondary);
}

.filter-toggle-btn.is-active {
  color: var(--accent);
  background: var(--accent-soft);
}

.category-tabs {
  display: flex;
  align-items: center;
  gap: 5px;
  flex-wrap: wrap;
}

.cat-chip {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  height: 25px;
  padding: 0 9px;
  border: 1px solid var(--border-subtle);
  border-radius: 999px;
  background: var(--bg-surface);
  color: var(--text-secondary);
  font-size: 11.5px;
}

.cat-chip-active {
  border-color: var(--accent-border);
  background: var(--accent-soft);
  color: var(--accent);
  font-weight: 600;
}

.cat-count {
  font-family: var(--font-mono);
  font-size: 10.5px;
  opacity: 0.8;
}

.toolbar-right {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.search-box {
  position: relative;
  display: flex;
  align-items: center;
  color: var(--text-tertiary);
}

.search-box svg {
  position: absolute;
  left: 9px;
  pointer-events: none;
}

.search-input {
  width: 200px;
  height: 27px;
  padding-left: 27px;
  font-size: 12px;
}

.filter-row {
  display: flex;
  flex-direction: row;
  align-items: center;
  gap: 6px;
  padding: 7px 12px;
  border-bottom: 1px solid var(--border-subtle);
  background: var(--bg-canvas);
  flex-wrap: wrap;
  flex: none;
}

.filter-label {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  flex: none;
  white-space: nowrap;
  font-size: 11.5px;
  font-weight: 600;
  color: var(--text-tertiary);
  margin-right: 2px;
}

.filter-select {
  width: auto;
  flex: 0 0 auto;
  min-width: 110px;
  height: 28px;
  padding: 0 24px 0 9px;
  font-size: 12px;
  border: 1px solid var(--border-default);
  border-radius: var(--radius-sm);
  background: var(--bg-surface);
  color: var(--text-primary);
}

.filter-count {
  flex: none;
  white-space: nowrap;
  font-size: 11px;
  color: var(--text-tertiary);
  margin-left: auto;
}

.reset-filter-btn {
  flex: none;
  white-space: nowrap;
  height: 28px;
}

.matrix-empty {
  padding: 36px 16px;
}

.empty-actions {
  display: flex;
  justify-content: center;
  margin-top: 10px;
}

/* 模型列表独立滚动容器：列表较长时在卡片内独立滚动，表头吸顶且不把下方详情面板顶出视野 */
.table-wrap {
  flex: 1 1 auto;
  min-height: 0;
  max-height: clamp(240px, 46vh, 520px);
  overflow-x: auto;
  overflow-y: auto;
  overscroll-behavior: contain;
  scrollbar-gutter: stable;
}

.model-table {
  width: 100%;
  border-collapse: separate;
  border-spacing: 0;
  font-size: 12px;
}

.model-table th,
.model-table td {
  padding: 8px 8px;
  text-align: left;
  border-bottom: 1px solid var(--border-subtle);
  vertical-align: middle;
}

.model-table th {
  position: sticky;
  top: 0;
  z-index: 2;
  font-size: 11px;
  font-weight: 600;
  color: var(--text-tertiary);
  background: var(--bg-subtle);
  white-space: nowrap;
}

.model-table tbody tr {
  cursor: pointer;
  transition: background var(--motion-fast);
}

.model-table tbody tr:hover {
  background: var(--bg-hover);
}

.model-table tbody tr.row-active {
  background: var(--bg-active);
}

.model-table tbody tr.row-probing {
  background: color-mix(in srgb, var(--accent-soft) 52%, transparent);
}

.model-table tbody tr.row-queued {
  background: color-mix(in srgb, var(--info-soft) 32%, transparent);
}

.col-check {
  width: 32px;
  text-align: center;
}

.col-actions {
  position: sticky;
  right: 0;
  z-index: 1;
  width: 118px;
  text-align: right;
  background: var(--bg-surface);
  border-left: 1px solid var(--border-subtle);
}

.row-actions-group {
  display: inline-flex;
  align-items: center;
  justify-content: flex-end;
  gap: 4px;
}

.row-explain-btn {
  padding: 0 6px;
  height: 26px;
  font-size: 11px;
  color: var(--text-secondary);
}

.row-explain-btn:hover {
  color: var(--accent);
}

.model-table th.col-actions {
  z-index: 3;
  background: var(--bg-subtle);
}

.model-table tbody tr:hover td.col-actions {
  background: var(--bg-hover);
}

.model-table tbody tr.row-active td.col-actions {
  background: var(--bg-active);
}

.row-probe-btn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 5px;
  min-width: 66px;
  padding: 0 9px;
  white-space: nowrap;
}

.model-id {
  min-width: 148px;
  max-width: 240px;
  font-weight: 600;
  color: var(--text-primary);
  word-break: break-word;
  overflow-wrap: anywhere;
}

.model-owner {
  font-size: 10.5px;
  color: var(--text-tertiary);
  margin-top: 2px;
}

.source-hint {
  margin-left: 5px;
  font-size: 10px;
  color: var(--text-tertiary);
}

.modality-group {
  display: flex;
  align-items: center;
  gap: 4px;
  flex-wrap: wrap;
}

.muted-dash {
  color: var(--text-tertiary);
}

.probe-queue-bar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding: 8px 14px;
  border-bottom: 1px solid var(--accent-border);
  background: color-mix(in srgb, var(--accent-soft) 55%, var(--bg-surface));
  color: var(--accent);
  font-size: 12px;
  flex-wrap: wrap;
}

.probe-queue-main {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.probe-queue-text {
  color: var(--text-primary);
  font-weight: 500;
}

.probe-queue-chip {
  padding: 1px 7px;
  border-radius: 999px;
  font-size: 11px;
  border: 1px solid var(--border-subtle);
  background: var(--bg-surface);
  color: var(--text-secondary);
}

.probe-queue-chip-active {
  border-color: var(--accent-border);
  background: var(--accent-soft);
  color: var(--accent);
}

.probe-queue-right {
  display: flex;
  align-items: center;
  gap: 10px;
}

.probe-progress-track {
  width: 112px;
  height: 6px;
  border-radius: 999px;
  background: color-mix(in srgb, var(--accent) 18%, var(--bg-subtle));
  overflow: hidden;
}

.probe-progress-fill {
  height: 100%;
  border-radius: 999px;
  background: var(--accent);
  transition: width 220ms ease;
}

.stop-probe-btn {
  height: 24px;
  padding: 0 8px;
  font-size: 11.5px;
  color: var(--danger);
}
</style>
