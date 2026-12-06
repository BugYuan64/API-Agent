<script setup lang="ts">
/**
 * 项目长期记忆管理与确认保存弹窗（测试偏好 + 历史验收发现）：
 * - 支持查看、筛选、搜索、编辑、启停与删除当前项目的全部长期记忆；
 * - 承接聊天旁「记住这条」与验收结果「保存为项目记忆」的预填草稿，确认后调用独立后端接口落库；
 * - 历史验收发现展示环境、目标节点、接口键、目录版本与观测日期，并可一键回看原运行证据。
 */
import { computed, ref, watch } from 'vue'
import {
  BookmarkCheck,
  BookmarkPlus,
  ExternalLink,
  Pencil,
  Plus,
  Save,
  Search,
  Trash2,
  X,
} from 'lucide-vue-next'
import AppModal from '@/components/AppModal.vue'
import {
  deleteProjectMemory,
  saveFindingMemory,
  savePreferenceMemory,
  updateProjectMemory,
  type ProjectMemory,
  type ProjectMemoryKind,
  type ProjectMemoryPreferencePreset,
  type ProjectMemoryTaskType,
} from '@/api/workbench'
import { describeError } from '@/api/client'
import { COPY } from '@/lib/copy'
import { useToastStore } from '@/stores/toasts'

export interface ProjectMemoryDraft {
  mode: 'preference' | 'finding'
  title?: string
  content?: string
  memoryKey?: string
  taskType?: ProjectMemoryTaskType
  sourceThreadId?: string | null
  sourceMessageId?: string | null
  sourceExcerpt?: string
  // Finding provenance fields
  runId?: string
  runName?: string
  evidenceId?: string | null
  targetUrlId?: string | null
  targetLabel?: string
  targetUrl?: string
  endpointKey?: string
  caseId?: string | null
  caseName?: string
  roundIndex?: number | null
  environmentId?: string | null
  environmentName?: string
  catalogVersion?: number | null
}

const DEFAULT_PRESETS: readonly ProjectMemoryPreferencePreset[] = [
  {
    key: 'report.failed_first',
    label: '失败用例优先',
    task_type: 'report',
    example: '验收总结先列失败用例，再列通过项',
  },
  {
    key: 'report.conclusion_first',
    label: '结论先行',
    task_type: 'report',
    example: '回复先给核心结论与风险等级，再展开细节',
  },
  {
    key: 'case.pagination_boundary',
    label: '分页与末页边界',
    task_type: 'case_design',
    example: '列表接口回归优先补充空页、首页、末页与超大页码用例',
  },
  {
    key: 'case.boundary_focus',
    label: '参数边界强化',
    task_type: 'case_design',
    example: '设计用例时重点覆盖缺参、空值、非法类型与越界值',
  },
  {
    key: 'response.concise',
    label: '简洁要点输出',
    task_type: 'general',
    example: '回答保持简洁，优先用要点列表和表格展示',
  },
]

const TASK_TYPE_OPTIONS: ReadonlyArray<{ value: ProjectMemoryTaskType; label: string }> = [
  { value: 'general', label: '通用' },
  { value: 'report', label: '验收总结' },
  { value: 'case_design', label: '用例设计' },
  { value: 'debugging', label: '排障分析' },
  { value: 'execution', label: '测试执行' },
]

const props = defineProps<{
  open: boolean
  projectId: string
  memories: ProjectMemory[]
  presets?: ProjectMemoryPreferencePreset[]
  currentCatalogVersion?: number | null
  currentEnvironmentName?: string
  initialDraft?: ProjectMemoryDraft | null
}>()

const emit = defineEmits<{
  (event: 'update:open', value: boolean): void
  (event: 'changed'): void
  (event: 'open-evidence', memory: ProjectMemory): void
}>()

const toasts = useToastStore()

const filterKind = ref<'all' | ProjectMemoryKind>('all')
const searchQuery = ref('')

// Create / prefilled draft form
const formOpen = ref(false)
const draftMode = ref<'preference' | 'finding'>('preference')
const draftMemoryKey = ref('')
const draftTitle = ref('')
const draftContent = ref('')
const draftTaskType = ref<ProjectMemoryTaskType>('general')
const draftSourceMeta = ref<ProjectMemoryDraft | null>(null)
const savingDraft = ref(false)

// Inline edit state
const editingId = ref<string | null>(null)
const editTitle = ref('')
const editContent = ref('')
const editMemoryKey = ref('')
const editTaskType = ref<ProjectMemoryTaskType>('general')
const savingEdit = ref(false)
const deletingId = ref<string | null>(null)

const effectivePresets = computed(() =>
  props.presets && props.presets.length > 0 ? props.presets : DEFAULT_PRESETS,
)

function applyDraft(draft: ProjectMemoryDraft | null | undefined): void {
  if (!draft) {
    formOpen.value = false
    draftSourceMeta.value = null
    return
  }
  draftMode.value = draft.mode
  draftMemoryKey.value = draft.memoryKey ?? ''
  draftTitle.value = draft.title ?? ''
  draftContent.value = draft.content ?? ''
  draftTaskType.value = draft.taskType ?? (draft.mode === 'finding' ? 'case_design' : 'general')
  draftSourceMeta.value = draft
  formOpen.value = true
  editingId.value = null
}

watch(
  () => [props.open, props.initialDraft] as const,
  ([isOpen, draft]) => {
    if (!isOpen) return
    searchQuery.value = ''
    editingId.value = null
    if (draft) {
      filterKind.value = 'all'
      applyDraft(draft)
    } else {
      formOpen.value = false
      draftSourceMeta.value = null
    }
  },
  { immediate: true },
)

const filteredMemories = computed(() => {
  const q = searchQuery.value.trim().toLowerCase()
  return props.memories.filter(item => {
    if (filterKind.value !== 'all' && item.kind !== filterKind.value) return false
    if (!q) return true
    return (
      item.title.toLowerCase().includes(q) ||
      item.content.toLowerCase().includes(q) ||
      (item.memory_key || '').toLowerCase().includes(q) ||
      item.endpoint_key.toLowerCase().includes(q) ||
      item.target_label.toLowerCase().includes(q) ||
      item.environment_name.toLowerCase().includes(q)
    )
  })
})

const preferenceCount = computed(() => props.memories.filter(m => m.kind === 'preference').length)
const findingCount = computed(() => props.memories.filter(m => m.kind === 'finding').length)

function taskTypeLabel(value: string): string {
  return TASK_TYPE_OPTIONS.find(opt => opt.value === value)?.label ?? value
}

function formatDateShort(iso: string | null | undefined): string {
  if (!iso) return ''
  const parsed = new Date(iso)
  if (Number.isNaN(parsed.getTime())) return iso.slice(0, 10)
  return parsed.toISOString().slice(0, 10)
}

function isHistoricalScope(item: ProjectMemory): boolean {
  if (item.kind !== 'finding') return false
  if (
    props.currentCatalogVersion != null &&
    item.catalog_version != null &&
    item.catalog_version !== props.currentCatalogVersion
  ) {
    return true
  }
  if (
    props.currentEnvironmentName &&
    item.environment_name &&
    item.environment_name.toLowerCase() !== props.currentEnvironmentName.toLowerCase()
  ) {
    return true
  }
  return false
}

function openBlankPreferenceForm(): void {
  draftMode.value = 'preference'
  draftMemoryKey.value = ''
  draftTitle.value = ''
  draftContent.value = ''
  draftTaskType.value = 'general'
  draftSourceMeta.value = null
  editingId.value = null
  formOpen.value = true
}

function applyPreset(preset: ProjectMemoryPreferencePreset): void {
  draftMemoryKey.value = preset.key
  draftTaskType.value = preset.task_type
  if (!draftTitle.value.trim()) draftTitle.value = preset.label
  if (!draftContent.value.trim()) draftContent.value = preset.example
}

async function handleSaveDraft(): Promise<void> {
  if (!props.projectId || savingDraft.value) return
  savingDraft.value = true
  try {
    if (draftMode.value === 'preference') {
      const content = draftContent.value.trim()
      if (!content) {
        toasts.push('warning', '请填写偏好内容')
        return
      }
      const saved = await savePreferenceMemory(props.projectId, {
        memory_key: draftMemoryKey.value.trim() || null,
        title: draftTitle.value.trim(),
        content,
        task_type: draftTaskType.value,
        source_type: draftSourceMeta.value ? 'chat' : 'manual',
        source_thread_id: draftSourceMeta.value?.sourceThreadId ?? null,
        source_message_id: draftSourceMeta.value?.sourceMessageId ?? null,
        source_excerpt: draftSourceMeta.value?.sourceExcerpt ?? '',
      })
      formOpen.value = false
      draftSourceMeta.value = null
      emit('changed')
      toasts.push(
        'success',
        saved.deduplicated ? '已更新同键项目偏好' : '已保存项目偏好',
        saved.memory_key || saved.title,
      )
    } else {
      const meta = draftSourceMeta.value
      if (!meta?.runId) {
        toasts.push('warning', '缺少来源验收运行信息')
        return
      }
      const saved = await saveFindingMemory(props.projectId, {
        run_id: meta.runId,
        evidence_id: meta.evidenceId ?? null,
        environment_id: meta.environmentId ?? null,
        target_url_id: meta.targetUrlId ?? null,
        endpoint_key: meta.endpointKey ?? null,
        case_id: meta.caseId ?? null,
        round_index: meta.roundIndex ?? null,
        title: draftTitle.value.trim() || null,
        content: draftContent.value.trim() || null,
        task_type: draftTaskType.value,
      })
      formOpen.value = false
      draftSourceMeta.value = null
      emit('changed')
      toasts.push(
        'success',
        saved.deduplicated ? '已更新该证据对应的历史发现（自动去重）' : '已保存为项目历史发现',
        saved.title,
      )
    }
  } catch (err) {
    toasts.push('danger', '保存项目记忆失败', describeError(err))
  } finally {
    savingDraft.value = false
  }
}

function startEdit(item: ProjectMemory): void {
  formOpen.value = false
  editingId.value = item.id
  editTitle.value = item.title
  editContent.value = item.content
  editMemoryKey.value = item.memory_key || ''
  editTaskType.value = item.task_type
}

function cancelEdit(): void {
  editingId.value = null
}

async function handleSaveEdit(item: ProjectMemory): Promise<void> {
  const content = editContent.value.trim()
  if (!content) {
    toasts.push('warning', '记忆内容不能为空')
    return
  }
  savingEdit.value = true
  try {
    await updateProjectMemory(props.projectId, item.id, {
      title: editTitle.value.trim(),
      content,
      task_type: editTaskType.value,
      ...(item.kind === 'preference' && editMemoryKey.value.trim()
        ? { memory_key: editMemoryKey.value.trim().toLowerCase() }
        : {}),
    })
    editingId.value = null
    emit('changed')
    toasts.push('success', '已更新项目记忆', editTitle.value.trim() || item.title)
  } catch (err) {
    toasts.push('danger', '更新项目记忆失败', describeError(err))
  } finally {
    savingEdit.value = false
  }
}

async function handleDelete(item: ProjectMemory): Promise<void> {
  if (!window.confirm(COPY.projectMemory.deleteConfirm)) return
  deletingId.value = item.id
  try {
    await deleteProjectMemory(props.projectId, item.id)
    if (editingId.value === item.id) editingId.value = null
    emit('changed')
    toasts.push('info', '已删除项目记忆', item.title)
  } catch (err) {
    toasts.push('danger', '删除项目记忆失败', describeError(err))
  } finally {
    deletingId.value = null
  }
}
</script>

<template>
  <AppModal
    :open="open"
    :title="COPY.projectMemory.modalTitle"
    :subtitle="COPY.projectMemory.modalSubtitle"
    width="780px"
    @update:open="emit('update:open', $event)"
  >
    <div class="memory-modal-body" data-testid="project-memory-modal">
      <!-- Top filter + search + add bar -->
      <div class="memory-toolbar">
        <div class="tabs" role="tablist" aria-label="筛选记忆类型">
          <button
            type="button"
            class="tab"
            :class="{ 'tab-active': filterKind === 'all' }"
            data-testid="memory-tab-all"
            @click="filterKind = 'all'"
          >
            全部 ({{ memories.length }})
          </button>
          <button
            type="button"
            class="tab"
            :class="{ 'tab-active': filterKind === 'preference' }"
            data-testid="memory-tab-preference"
            @click="filterKind = 'preference'"
          >
            {{ COPY.projectMemory.preferenceLabel }} ({{ preferenceCount }})
          </button>
          <button
            type="button"
            class="tab"
            :class="{ 'tab-active': filterKind === 'finding' }"
            data-testid="memory-tab-finding"
            @click="filterKind = 'finding'"
          >
            {{ COPY.projectMemory.findingLabel }} ({{ findingCount }})
          </button>
        </div>

        <div class="memory-toolbar-right">
          <label class="memory-search-wrap">
            <Search :size="13" aria-hidden="true" />
            <input
              v-model="searchQuery"
              type="search"
              class="input memory-search-input"
              placeholder="搜索偏好键、接口或内容…"
              aria-label="搜索项目记忆"
              data-testid="memory-search-input"
            />
          </label>
          <button
            type="button"
            class="btn btn-sm btn-primary"
            data-testid="btn-add-preference-memory"
            @click="openBlankPreferenceForm"
          >
            <Plus :size="13" />
            <span>{{ COPY.projectMemory.addPreference }}</span>
          </button>
        </div>
      </div>

      <!-- Create / Confirm Draft Form -->
      <form
        v-if="formOpen"
        class="memory-draft-box"
        data-testid="memory-draft-form"
        @submit.prevent="handleSaveDraft"
      >
        <div class="draft-head">
          <strong class="draft-title">
            <BookmarkPlus :size="14" />
            <span>
              {{
                draftMode === 'preference'
                  ? '保存项目测试偏好（同语义键自动更新）'
                  : '收藏已完成验收发现（关联来源证据并去重）'
              }}
            </span>
          </strong>
          <button
            type="button"
            class="btn btn-ghost btn-sm"
            aria-label="取消保存草稿"
            @click="formOpen = false"
          >
            <X :size="13" />
          </button>
        </div>

        <!-- Preference preset chips -->
        <div v-if="draftMode === 'preference'" class="preset-row">
          <span class="preset-label">常用语义键：</span>
          <button
            v-for="preset in effectivePresets"
            :key="preset.key"
            type="button"
            class="preset-chip mono"
            :class="{ 'is-active': draftMemoryKey === preset.key }"
            :title="preset.example"
            @click="applyPreset(preset)"
          >
            {{ preset.label }}
          </button>
        </div>

        <!-- Finding immutable provenance summary -->
        <div v-else-if="draftSourceMeta" class="finding-source-preview">
          <span class="tag tag-info mono">运行 {{ (draftSourceMeta.runId || '').slice(0, 8) }}</span>
          <span v-if="draftSourceMeta.environmentName" class="tag tag-neutral">
            {{ draftSourceMeta.environmentName }}
          </span>
          <span v-if="draftSourceMeta.targetLabel" class="tag tag-neutral">
            {{ draftSourceMeta.targetLabel }}
          </span>
          <code v-if="draftSourceMeta.endpointKey" class="mono source-ep">
            {{ draftSourceMeta.endpointKey }}
          </code>
          <span v-if="draftSourceMeta.catalogVersion != null" class="tag tag-neutral mono">
            v{{ draftSourceMeta.catalogVersion }}
          </span>
          <span v-if="draftSourceMeta.roundIndex != null" class="tag tag-neutral mono">
            Round {{ draftSourceMeta.roundIndex }}
          </span>
        </div>

        <div class="draft-grid">
          <label v-if="draftMode === 'preference'" class="field">
            <span class="field-label">语义键（选填，例如 report.failed_first）</span>
            <input
              v-model="draftMemoryKey"
              type="text"
              class="input mono"
              maxlength="120"
              placeholder="留空则按偏好意图自动生成稳定键"
              data-testid="input-memory-key"
            />
          </label>
          <label class="field">
            <span class="field-label">适用任务类型</span>
            <select v-model="draftTaskType" class="select" data-testid="select-memory-task-type">
              <option v-for="opt in TASK_TYPE_OPTIONS" :key="opt.value" :value="opt.value">
                {{ opt.label }}
              </option>
            </select>
          </label>
          <label class="field">
            <span class="field-label">简短标题（选填）</span>
            <input
              v-model="draftTitle"
              type="text"
              class="input"
              maxlength="180"
              :placeholder="
                draftMode === 'preference'
                  ? '例如：回归总结先列失败项'
                  : '留空由服务端依据证据自动生成'
              "
              data-testid="input-memory-title"
            />
          </label>
        </div>

        <label class="field">
          <span class="field-label">
            {{
              draftMode === 'preference'
                ? '偏好内容 *（将自动脱敏凭据）'
                : '发现简述（选填，留空由服务端依据已落库结构化结果生成）'
            }}
          </span>
          <textarea
            v-model="draftContent"
            class="textarea"
            rows="3"
            maxlength="1200"
            :placeholder="
              draftMode === 'preference'
                ? '例如：验收总结先列失败用例，再列通过项'
                : '例如：测试环境的订单列表曾出现分页末页为空，回归时优先补测末页'
            "
            data-testid="textarea-memory-content"
          />
        </label>

        <div class="draft-actions">
          <button type="button" class="btn btn-ghost btn-sm" @click="formOpen = false">取消</button>
          <button
            type="button"
            class="btn btn-primary btn-sm"
            :disabled="savingDraft || (draftMode === 'preference' && !draftContent.trim())"
            data-testid="btn-confirm-save-memory"
            @click="handleSaveDraft"
          >
            <BookmarkCheck :size="13" />
            <span>{{ savingDraft ? '保存中…' : '确认保存到当前项目' }}</span>
          </button>
        </div>
      </form>

      <!-- Empty state -->
      <div v-if="filteredMemories.length === 0" class="memory-empty" data-testid="memory-empty-state">
        <p>{{ COPY.projectMemory.emptyText }}</p>
      </div>

      <!-- Memory list -->
      <ul v-else class="memory-list" data-testid="memory-list">
        <li
          v-for="item in filteredMemories"
          :key="item.id"
          class="memory-card"
          :data-memory-id="item.id"
          :data-kind="item.kind"
          data-testid="memory-item-card"
        >
          <template v-if="editingId === item.id">
            <div class="memory-edit-form" data-testid="memory-edit-form">
              <div class="draft-grid">
                <label v-if="item.kind === 'preference'" class="field">
                  <span class="field-label">语义键</span>
                  <input
                    v-model="editMemoryKey"
                    type="text"
                    class="input mono"
                    maxlength="120"
                    data-testid="input-edit-memory-key"
                  />
                </label>
                <label class="field">
                  <span class="field-label">适用任务</span>
                  <select v-model="editTaskType" class="select">
                    <option v-for="opt in TASK_TYPE_OPTIONS" :key="opt.value" :value="opt.value">
                      {{ opt.label }}
                    </option>
                  </select>
                </label>
                <label class="field">
                  <span class="field-label">标题</span>
                  <input
                    v-model="editTitle"
                    type="text"
                    class="input"
                    maxlength="180"
                    data-testid="input-edit-memory-title"
                  />
                </label>
              </div>
              <label class="field">
                <span class="field-label">内容 *</span>
                <textarea
                  v-model="editContent"
                  class="textarea"
                  rows="3"
                  maxlength="1200"
                  data-testid="textarea-edit-memory-content"
                />
              </label>
              <div class="draft-actions">
                <button type="button" class="btn btn-ghost btn-sm" @click="cancelEdit">取消</button>
                <button
                  type="button"
                  class="btn btn-primary btn-sm"
                  :disabled="savingEdit || !editContent.trim()"
                  data-testid="btn-save-edit-memory"
                  @click="handleSaveEdit(item)"
                >
                  <Save :size="13" />
                  <span>{{ savingEdit ? '保存中…' : '保存修改' }}</span>
                </button>
              </div>
            </div>
          </template>

          <template v-else>
            <div class="memory-card-head">
              <div class="memory-badges">
                <span
                  class="tag"
                  :class="item.kind === 'preference' ? 'tag-accent' : 'tag-info'"
                >
                  {{
                    item.kind === 'preference'
                      ? COPY.projectMemory.preferenceLabel
                      : COPY.projectMemory.findingLabel
                  }}
                </span>
                <span v-if="item.memory_key" class="tag tag-neutral mono">
                  {{ item.memory_key }}
                </span>
                <span class="tag tag-neutral">{{ taskTypeLabel(item.task_type) }}</span>
                <span v-if="isHistoricalScope(item)" class="tag tag-warning" data-testid="memory-historical-badge">
                  {{ COPY.projectMemory.historicalBadge }}
                </span>
              </div>

              <div class="memory-card-actions">
                <button
                  v-if="item.kind === 'finding' && item.source_run_id"
                  type="button"
                  class="btn btn-ghost btn-sm"
                  data-testid="btn-memory-open-evidence"
                  @click="emit('open-evidence', item)"
                >
                  <ExternalLink :size="12" />
                  <span>{{ COPY.projectMemory.viewSourceEvidence }}</span>
                </button>
                <button
                  type="button"
                  class="btn btn-ghost btn-sm"
                  data-testid="btn-memory-edit"
                  aria-label="编辑记忆"
                  @click="startEdit(item)"
                >
                  <Pencil :size="12" />
                  <span>编辑</span>
                </button>
                <button
                  type="button"
                  class="btn btn-ghost btn-sm memory-del-btn"
                  :disabled="deletingId === item.id"
                  data-testid="btn-memory-delete"
                  aria-label="删除记忆"
                  @click="handleDelete(item)"
                >
                  <Trash2 :size="12" />
                  <span>删除</span>
                </button>
              </div>
            </div>

            <div v-if="item.title && item.title !== item.content" class="memory-title">
              {{ item.title }}
            </div>
            <p class="memory-content">{{ item.content }}</p>

            <div class="memory-meta-row mono">
              <span v-if="item.environment_name">环境：{{ item.environment_name }}</span>
              <span v-if="item.target_label">节点：{{ item.target_label }}</span>
              <code v-if="item.endpoint_key">{{ item.endpoint_key }}</code>
              <span v-if="item.catalog_version != null">目录 v{{ item.catalog_version }}</span>
              <span v-if="item.observed_at">观测于 {{ formatDateShort(item.observed_at) }}</span>
              <span v-else>更新于 {{ formatDateShort(item.updated_at) }}</span>
            </div>
          </template>
        </li>
      </ul>
    </div>

    <template #footer>
      <button type="button" class="btn btn-ghost btn-sm" @click="emit('update:open', false)">
        关闭
      </button>
    </template>
  </AppModal>
</template>

<style scoped>
.memory-modal-body {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.memory-toolbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  flex-wrap: wrap;
}

.memory-toolbar-right {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.memory-search-wrap {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 0 8px;
  border: 1.4px solid var(--border-default);
  border-radius: var(--radius-ink-sm);
  background: var(--bg-input);
  color: var(--text-tertiary);
}

.memory-search-input {
  width: 190px;
  height: 27px;
  padding: 0;
  border: 0;
  background: transparent;
  font-size: 12px;
}

.memory-search-input:focus {
  box-shadow: none;
  outline: none;
}

.memory-draft-box {
  display: flex;
  flex-direction: column;
  gap: 10px;
  padding: 12px;
  border: 1.5px dashed var(--ink-stroke);
  border-radius: var(--radius-ink-sm);
  background: var(--bg-surface);
}

.draft-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.draft-title {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  font-size: 13px;
  color: var(--text-primary);
}

.preset-row {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px;
}

.preset-label {
  font-size: 11.5px;
  color: var(--text-tertiary);
}

.preset-chip {
  border: 1.2px solid var(--border-default);
  border-radius: 999px;
  background: var(--bg-canvas);
  color: var(--text-secondary);
  font-size: 11px;
  padding: 2px 9px;
  cursor: pointer;
}

.preset-chip:hover,
.preset-chip.is-active {
  border-color: var(--accent);
  background: var(--accent-soft);
  color: var(--accent);
}

.finding-source-preview {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px;
  padding: 7px 9px;
  border-radius: var(--radius-ink-sm);
  background: var(--bg-canvas);
  border: 1px solid var(--border-subtle);
}

.source-ep {
  font-size: 11.5px;
  color: var(--text-primary);
}

.draft-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(180px, 1fr));
  gap: 8px;
}

.draft-actions {
  display: flex;
  justify-content: flex-end;
  gap: 8px;
}

.memory-empty {
  padding: 28px 16px;
  text-align: center;
  border: 1px dashed var(--border-default);
  border-radius: var(--radius-ink-sm);
  color: var(--text-tertiary);
  font-size: 12.5px;
}

.memory-empty p {
  margin: 0;
}

.memory-list {
  list-style: none;
  margin: 0;
  padding: 0;
  display: flex;
  flex-direction: column;
  gap: 9px;
  max-height: 460px;
  overflow-y: auto;
}

.memory-card {
  padding: 10px 12px;
  border: 1.5px solid var(--border-subtle);
  border-radius: var(--radius-ink-sm);
  background: var(--bg-canvas);
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.memory-card-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  flex-wrap: wrap;
}

.memory-badges {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 5px;
}

.memory-card-actions {
  display: inline-flex;
  align-items: center;
  gap: 4px;
}

.memory-del-btn:hover:not(:disabled) {
  color: var(--danger);
  background: var(--danger-soft);
}

.memory-title {
  font-size: 13px;
  font-weight: 700;
  color: var(--text-primary);
}

.memory-content {
  margin: 0;
  font-size: 12.5px;
  line-height: 1.55;
  color: var(--text-secondary);
  white-space: pre-wrap;
  overflow-wrap: anywhere;
}

.memory-meta-row {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
  font-size: 11px;
  color: var(--text-tertiary);
}

.memory-meta-row code {
  color: var(--text-primary);
  background: var(--bg-subtle);
  padding: 1px 5px;
  border-radius: 4px;
}

.memory-edit-form {
  display: flex;
  flex-direction: column;
  gap: 8px;
}
</style>
