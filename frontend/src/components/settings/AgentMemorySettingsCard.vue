<script setup lang="ts">
/**
 * 系统设置 · Agent 全局唯一记忆管理卡片（归属「模型与知识」标签页）：
 * - 记忆全局唯一，跨项目工作台、接口测试、长连接测试、大模型测试全部同步生效；
 * - 支持查看 Agent 在聊天中自动记录的偏好与手动添加的记忆，支持搜索、编辑、启停与删除。
 */
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { BookMarked, Check, Pencil, Plus, Power, RefreshCw, Search, Trash2, X } from 'lucide-vue-next'
import LazyStatusSvg from '@/components/LazyStatusSvg.vue'
import { describeError } from '@/api/client'
import { COPY } from '@/lib/copy'
import {
  createGlobalMemory,
  deleteGlobalMemory,
  listGlobalMemories,
  updateGlobalMemory,
  type GlobalMemory,
  type GlobalMemoryCategory,
} from '@/api/workbench'
import { useToastStore } from '@/stores/toasts'
import { vSpotlight } from '@/directives/pointerEffects'

const toasts = useToastStore()

const loading = ref(false)
const saving = ref(false)
const items = ref<GlobalMemory[]>([])
const query = ref('')
const showNewForm = ref(false)
const editingId = ref<string | null>(null)
const confirmDeleteId = ref<string | null>(null)

const CATEGORY_OPTIONS: Array<{ value: GlobalMemoryCategory; label: string }> = [
  { value: 'preference', label: '长期偏好' },
  { value: 'style', label: '回复风格' },
  { value: 'testing', label: '测试习惯' },
  { value: 'report', label: '报告格式' },
  { value: 'general', label: '通用说明' },
]

const SCOPE_LABELS: Record<string, string> = {
  manual: '手动添加',
  workbench: `项目${COPY.navigation.workbench}`,
  console: COPY.navigation.request,
  websocket: COPY.navigation.websocket,
  model_testing: COPY.navigation.modelTesting,
  tasks: COPY.navigation.intelligentTests,
}

const busyIds = ref<Set<string>>(new Set())
let unmounted = false

const form = ref({
  title: '',
  content: '',
  category: 'preference' as GlobalMemoryCategory,
  tagsText: '',
})

const filteredItems = computed(() => {
  const q = query.value.trim().toLowerCase()
  if (!q) return items.value
  return items.value.filter(
    m =>
      m.title.toLowerCase().includes(q) ||
      m.content.toLowerCase().includes(q) ||
      (m.memory_key || '').toLowerCase().includes(q) ||
      m.tags.some(t => t.toLowerCase().includes(q)),
  )
})

const activeCount = computed(() => items.value.filter(m => m.status === 'active').length)

function categoryLabel(cat: string): string {
  return CATEGORY_OPTIONS.find(o => o.value === cat)?.label || cat || '长期偏好'
}

function scopeLabel(scope: string): string {
  return SCOPE_LABELS[scope] || scope || '全局'
}

function parseTags(text: string): string[] {
  return text
    .split(/[,，\s]+/)
    .map(s => s.trim())
    .filter(Boolean)
    .slice(0, 8)
}

async function fetchMemories() {
  loading.value = true
  try {
    const res = await listGlobalMemories({ include_archived: true })
    if (unmounted) return
    items.value = Array.isArray(res?.items) ? res.items : []
  } catch (err) {
    if (unmounted) return
    toasts.push('danger', '加载全局记忆失败', describeError(err))
  } finally {
    if (!unmounted) loading.value = false
  }
}

function openCreateForm() {
  editingId.value = null
  confirmDeleteId.value = null
  form.value = { title: '', content: '', category: 'preference', tagsText: '' }
  showNewForm.value = true
}

function openEditForm(item: GlobalMemory) {
  showNewForm.value = false
  confirmDeleteId.value = null
  editingId.value = item.id
  form.value = {
    title: item.title,
    content: item.content,
    category: (CATEGORY_OPTIONS.some(o => o.value === item.category)
      ? item.category
      : 'preference') as GlobalMemoryCategory,
    tagsText: item.tags.join(', '),
  }
}

function cancelForm() {
  showNewForm.value = false
  editingId.value = null
}

async function submitCreate() {
  const content = form.value.content.trim()
  if (!content) {
    toasts.push('warning', '请填写记忆内容')
    return
  }
  saving.value = true
  try {
    const saved = await createGlobalMemory({
      title: form.value.title.trim(),
      content,
      category: form.value.category,
      source_scope: 'manual',
      tags: parseTags(form.value.tagsText),
    })
    const idx = items.value.findIndex(m => m.id === saved.id)
    if (idx >= 0) items.value.splice(idx, 1, saved)
    else items.value.unshift(saved)
    showNewForm.value = false
    toasts.push('success', saved.deduplicated ? '已更新同类全局记忆' : '已添加全局记忆', saved.title)
  } catch (err) {
    toasts.push('danger', '保存记忆失败', describeError(err))
  } finally {
    saving.value = false
  }
}

async function submitEdit(memoryId: string) {
  const content = form.value.content.trim()
  if (!content) {
    toasts.push('warning', '记忆内容不能为空')
    return
  }
  saving.value = true
  try {
    const updated = await updateGlobalMemory(memoryId, {
      title: form.value.title.trim(),
      content,
      category: form.value.category,
      tags: parseTags(form.value.tagsText),
    })
    const idx = items.value.findIndex(m => m.id === updated.id)
    if (idx >= 0) items.value.splice(idx, 1, updated)
    editingId.value = null
    toasts.push('success', '已更新全局记忆', updated.title)
  } catch (err) {
    toasts.push('danger', '更新记忆失败', describeError(err))
  } finally {
    saving.value = false
  }
}

async function toggleStatus(item: GlobalMemory) {
  if (busyIds.value.has(item.id)) return
  const nextBusy = new Set(busyIds.value)
  nextBusy.add(item.id)
  busyIds.value = nextBusy
  const nextStatus = item.status === 'active' ? 'archived' : 'active'
  try {
    const updated = await updateGlobalMemory(item.id, { status: nextStatus })
    if (unmounted) return
    const idx = items.value.findIndex(m => m.id === updated.id)
    if (idx >= 0) items.value.splice(idx, 1, updated)
    toasts.push('info', nextStatus === 'active' ? '已启用记忆' : '已暂停记忆', updated.title)
  } catch (err) {
    if (!unmounted) toasts.push('danger', '切换记忆状态失败', describeError(err))
  } finally {
    const cleaned = new Set(busyIds.value)
    cleaned.delete(item.id)
    busyIds.value = cleaned
  }
}

async function confirmDelete(memoryId: string) {
  if (busyIds.value.has(memoryId)) return
  const nextBusy = new Set(busyIds.value)
  nextBusy.add(memoryId)
  busyIds.value = nextBusy
  try {
    await deleteGlobalMemory(memoryId)
    if (unmounted) return
    items.value = items.value.filter(m => m.id !== memoryId)
    confirmDeleteId.value = null
    if (editingId.value === memoryId) editingId.value = null
    toasts.push('info', '已删除全局记忆')
  } catch (err) {
    if (!unmounted) toasts.push('danger', '删除记忆失败', describeError(err))
  } finally {
    const cleaned = new Set(busyIds.value)
    cleaned.delete(memoryId)
    busyIds.value = cleaned
  }
}

onMounted(() => {
  void fetchMemories()
})

onBeforeUnmount(() => {
  unmounted = true
})
</script>

<template>
  <section
    v-spotlight
    class="card"
    aria-labelledby="global-memory-card-title"
    data-testid="agent-memory-settings-card"
  >
    <div class="card-header">
      <div class="card-title-group">
        <BookMarked :size="17" class="accent-icon" />
        <div>
          <h2 id="global-memory-card-title" class="card-title">Agent 全局记忆</h2>
          <p class="card-sub">
            全局唯一、跨全部测试页同步生效（当前生效 {{ activeCount }} / 共 {{ items.length }} 条）。
            对话中说出「我想要你…」「我喜欢…」时 Agent 会自动记录，也可在此查看和修改。
          </p>
        </div>
      </div>
      <div class="mem-head-actions">
        <button
          type="button"
          class="btn btn-ghost btn-sm"
          :disabled="loading"
          title="刷新全局记忆列表"
          @click="fetchMemories"
        >
          <LazyStatusSvg v-if="loading" variant="running" :size="14" />
          <RefreshCw v-else :size="14" />
        </button>
        <button
          type="button"
          class="btn btn-primary btn-sm"
          data-testid="btn-add-global-memory"
          @click="openCreateForm"
        >
          <Plus :size="14" />
          <span>新增记忆</span>
        </button>
      </div>
    </div>

    <div class="card-body mem-body">
      <div v-if="items.length > 0" class="mem-search-row">
        <Search :size="14" class="mem-search-icon" />
        <input
          v-model="query"
          type="text"
          class="input mem-search-input"
          placeholder="搜索全局记忆标题、内容或标签..."
          data-testid="global-memory-search"
        />
      </div>

      <!-- Create Form -->
      <div v-if="showNewForm" class="mem-form" data-testid="global-memory-create-form">
        <div class="mem-form-grid">
          <label class="mem-field">
            <span>标题（可选）</span>
            <input
              v-model="form.title"
              type="text"
              class="input"
              maxlength="180"
              placeholder="例如：测试报告优先展示失败项"
              data-testid="global-memory-title-input"
            />
          </label>
          <label class="mem-field">
            <span>分类</span>
            <select v-model="form.category" class="select">
              <option v-for="opt in CATEGORY_OPTIONS" :key="opt.value" :value="opt.value">
                {{ opt.label }}
              </option>
            </select>
          </label>
        </div>
        <label class="mem-field">
          <span>记忆内容</span>
          <textarea
            v-model="form.content"
            class="textarea"
            rows="3"
            maxlength="1200"
            placeholder="例如：以后所有接口测试总结都优先列出失败用例并给出精简排查步骤。"
            data-testid="global-memory-content-input"
          />
        </label>
        <label class="mem-field">
          <span>标签（逗号分隔，可选）</span>
          <input v-model="form.tagsText" type="text" class="input" placeholder="如：报告, 精简" />
        </label>
        <div class="mem-form-actions">
          <button
            type="button"
            class="btn btn-primary btn-sm"
            :disabled="saving"
            data-testid="btn-save-new-global-memory"
            @click="submitCreate"
          >
            <LazyStatusSvg v-if="saving" variant="running" :size="13" />
            <Check v-else :size="13" />
            <span>保存记忆</span>
          </button>
          <button type="button" class="btn btn-ghost btn-sm" @click="cancelForm">
            <X :size="13" />
            <span>取消</span>
          </button>
        </div>
      </div>

      <div v-if="loading && items.length === 0" class="mem-empty">
        <LazyStatusSvg variant="thinking" :size="16" />
        <span>正在读取全局记忆…</span>
      </div>

      <div v-else-if="filteredItems.length === 0" class="mem-empty" data-testid="global-memory-empty">
        <span>
          {{
            items.length === 0
              ? '暂无全局记忆。你可以在任意页面对 Agent 说「我喜欢… / 我想要你…」，或点击右上角「新增记忆」。'
              : '未找到匹配的记忆条目。'
          }}
        </span>
      </div>

      <ul v-else class="mem-list" data-testid="global-memory-list">
        <li
          v-for="item in filteredItems"
          :key="item.id"
          class="mem-item"
          :class="{ 'is-archived': item.status !== 'active' }"
          data-testid="global-memory-item"
        >
          <template v-if="editingId === item.id">
            <div class="mem-form" data-testid="global-memory-edit-form">
              <div class="mem-form-grid">
                <label class="mem-field">
                  <span>标题</span>
                  <input
                    v-model="form.title"
                    type="text"
                    class="input"
                    maxlength="180"
                    data-testid="global-memory-edit-title"
                  />
                </label>
                <label class="mem-field">
                  <span>分类</span>
                  <select v-model="form.category" class="select">
                    <option v-for="opt in CATEGORY_OPTIONS" :key="opt.value" :value="opt.value">
                      {{ opt.label }}
                    </option>
                  </select>
                </label>
              </div>
              <label class="mem-field">
                <span>内容</span>
                <textarea
                  v-model="form.content"
                  class="textarea"
                  rows="3"
                  maxlength="1200"
                  data-testid="global-memory-edit-content"
                />
              </label>
              <label class="mem-field">
                <span>标签</span>
                <input v-model="form.tagsText" type="text" class="input" />
              </label>
              <div class="mem-form-actions">
                <button
                  type="button"
                  class="btn btn-primary btn-sm"
                  :disabled="saving"
                  data-testid="btn-save-edit-global-memory"
                  @click="submitEdit(item.id)"
                >
                  <Check :size="13" />
                  <span>保存修改</span>
                </button>
                <button type="button" class="btn btn-ghost btn-sm" @click="cancelForm">
                  取消
                </button>
              </div>
            </div>
          </template>

          <template v-else>
            <div class="mem-item-head">
              <div class="mem-item-title-row">
                <strong class="mem-item-title">{{ item.title }}</strong>
                <span class="mem-badge">{{ categoryLabel(item.category) }}</span>
                <span class="mem-badge is-subtle">{{ scopeLabel(item.source_scope) }}</span>
                <span v-if="item.status !== 'active'" class="mem-badge is-muted">已暂停</span>
              </div>
              <div class="mem-item-actions">
                <button
                  type="button"
                  class="btn btn-ghost btn-sm"
                  :title="item.status === 'active' ? '暂停生效' : '重新启用'"
                  @click="toggleStatus(item)"
                >
                  <Power :size="13" />
                </button>
                <button
                  type="button"
                  class="btn btn-ghost btn-sm"
                  title="编辑记忆"
                  data-testid="btn-edit-global-memory"
                  @click="openEditForm(item)"
                >
                  <Pencil :size="13" />
                </button>
                <template v-if="confirmDeleteId === item.id">
                  <button
                    type="button"
                    class="btn btn-danger btn-sm"
                    data-testid="btn-confirm-delete-global-memory"
                    @click="confirmDelete(item.id)"
                  >
                    确认删除
                  </button>
                  <button
                    type="button"
                    class="btn btn-ghost btn-sm"
                    @click="confirmDeleteId = null"
                  >
                    取消
                  </button>
                </template>
                <button
                  v-else
                  type="button"
                  class="btn btn-ghost btn-sm"
                  title="删除记忆"
                  data-testid="btn-delete-global-memory"
                  @click="confirmDeleteId = item.id"
                >
                  <Trash2 :size="13" />
                </button>
              </div>
            </div>
            <p class="mem-item-content">{{ item.content }}</p>
            <div v-if="item.tags.length > 0" class="mem-tags">
              <span v-for="t in item.tags" :key="t" class="mem-tag">#{{ t }}</span>
            </div>
          </template>
        </li>
      </ul>
    </div>
  </section>
</template>

<style scoped>
.mem-head-actions {
  display: inline-flex;
  align-items: center;
  gap: 8px;
}

.mem-body {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.mem-search-row {
  position: relative;
  display: flex;
  align-items: center;
}

.mem-search-icon {
  position: absolute;
  left: 10px;
  color: var(--text-tertiary);
  pointer-events: none;
}

.mem-search-input {
  width: 100%;
  padding-left: 30px;
}

.mem-form {
  display: flex;
  flex-direction: column;
  gap: 10px;
  padding: 12px;
  border: 1px solid var(--border-default);
  border-radius: 10px;
  background: var(--bg-subtle);
}

.mem-form-grid {
  display: grid;
  grid-template-columns: minmax(0, 1fr) 160px;
  gap: 10px;
}

.mem-field {
  display: flex;
  flex-direction: column;
  gap: 4px;
  font-size: 12px;
  font-weight: 600;
  color: var(--text-secondary);
}

.mem-field .input,
.mem-field .select,
.mem-field .textarea {
  font-weight: 400;
}

.mem-form-actions {
  display: flex;
  align-items: center;
  gap: 8px;
}

.mem-empty {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 18px 14px;
  border: 1px dashed var(--border-default);
  border-radius: 10px;
  font-size: 12.5px;
  color: var(--text-tertiary);
}

.mem-list {
  list-style: none;
  margin: 0;
  padding: 0;
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.mem-item {
  padding: 12px 14px;
  border: 1px solid var(--border-subtle);
  border-radius: 10px;
  background: var(--bg-canvas);
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.mem-item.is-archived {
  opacity: 0.62;
}

.mem-item-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  flex-wrap: wrap;
}

.mem-item-title-row {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
  min-width: 0;
}

.mem-item-title {
  font-size: 13px;
  color: var(--text-primary);
}

.mem-badge {
  font-size: 11px;
  padding: 1px 7px;
  border-radius: 999px;
  background: var(--accent-soft);
  color: var(--accent);
  font-weight: 600;
}

.mem-badge.is-subtle {
  background: var(--bg-subtle);
  color: var(--text-secondary);
  font-weight: 500;
}

.mem-badge.is-muted {
  background: var(--bg-subtle);
  color: var(--text-tertiary);
}

.mem-item-actions {
  display: inline-flex;
  align-items: center;
  gap: 4px;
}

.mem-item-content {
  margin: 0;
  font-size: 12.5px;
  line-height: 1.6;
  color: var(--text-secondary);
  white-space: pre-wrap;
  word-break: break-word;
}

.mem-tags {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}

.mem-tag {
  font-size: 11px;
  color: var(--text-tertiary);
  font-family: var(--font-mono);
}

@media (max-width: 640px) {
  .mem-form-grid {
    grid-template-columns: 1fr;
  }
}
</style>
