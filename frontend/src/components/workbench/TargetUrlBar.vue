<script setup lang="ts">
/**
 * 工作台顶部单行「目标 URL」多选复选框栏：
 * - 所有目标 URL 均由导入的接口文档/项目扫描自动识别，不提供手工新增目标 URL；
 * - 默认以紧凑单行呈现（左侧标题与计数 + 中部横向可滚动 URL 复选框 + 右侧全选/清空）；
 * - 缺少运行基址的服务显示「待绑定」，支持点击「填写地址」或链接图标内联补录/修改基址。
 */
import { computed, ref } from 'vue'
import { Check, Link2, Trash2, X } from 'lucide-vue-next'
import type { ProjectTargetUrl } from '@/api/workbench'

const props = defineProps<{
  targets: ProjectTargetUrl[]
  selectedIds: string[]
  frozenTargetIds?: string[]
  runInProgress?: boolean
  busy?: boolean
  locked?: boolean
}>()

const isLocked = computed(() => Boolean(props.busy || props.locked || props.runInProgress))

const emit = defineEmits<{
  (event: 'toggle', targetId: string): void
  (event: 'select-all'): void
  (event: 'clear-all'): void
  (event: 'bind', payload: { targetId: string; baseUrl: string; label?: string }): void
  (event: 'remove', targetId: string): void
}>()

const bindingTargetId = ref<string | null>(null)
const bindingTarget = computed(
  () => props.targets.find(t => t.id === bindingTargetId.value) ?? null,
)
const bindUrlDraft = ref('')
const bindLabelDraft = ref('')
const bindError = ref('')

const selectedSet = computed(() => new Set(props.selectedIds))
const boundTargets = computed(() => props.targets.filter(t => t.bound && Boolean(t.base_url)))
const selectedBoundCount = computed(
  () => boundTargets.value.filter(t => selectedSet.value.has(t.id)).length,
)
const unboundCount = computed(() => props.targets.length - boundTargets.value.length)

/** 运行期间若当前勾选集合与本轮冻结的目标 URL 不一致，提示用户本轮范围已冻结。 */
const selectionDiffersFromFrozen = computed(() => {
  if (!props.runInProgress || !props.frozenTargetIds?.length) return false
  const frozen = new Set(props.frozenTargetIds)
  if (frozen.size !== selectedBoundCount.value) return true
  for (const id of props.selectedIds) {
    if (!frozen.has(id)) return true
  }
  return false
})

/** 打开指定目标节点的行内 URL 绑定表单（任务运行锁定时忽略）。 */
function openInlineBind(target: ProjectTargetUrl) {
  if (isLocked.value) return
  bindingTargetId.value = target.id
  bindUrlDraft.value = target.base_url || 'http://127.0.0.1:'
  bindLabelDraft.value = target.label || `${target.service_name} 节点`
  bindError.value = ''
}

/** 关闭行内 URL 绑定表单并清除错误提示。 */
function cancelInlineBind() {
  bindingTargetId.value = null
  bindError.value = ''
}

/** 校验 http(s) 基址格式后向上抛出目标 URL 绑定事件。 */
function submitInlineBind(targetId: string) {
  const cleaned = bindUrlDraft.value.trim()
  if (!/^https?:\/\/\S+/i.test(cleaned)) {
    bindError.value = '请输入合法的 http:// 或 https:// 基址'
    return
  }
  bindError.value = ''
  emit('bind', {
    targetId,
    baseUrl: cleaned,
    label: bindLabelDraft.value.trim() || undefined,
  })
  bindingTargetId.value = null
}
</script>

<template>
  <section class="target-url-bar" aria-label="目标 URL 多选栏" data-testid="target-url-bar">
    <div class="target-single-row" data-testid="target-url-single-row">
      <div class="bar-title-group">
        <span class="bar-label">目标 URL</span>
        <span class="bar-counter" :title="`已选 ${selectedBoundCount} / ${boundTargets.length} 个已绑定地址${unboundCount > 0 ? `，${unboundCount} 个待绑定` : ''}`">
          <strong>{{ selectedBoundCount }}</strong>/{{ boundTargets.length }}
          <template v-if="unboundCount > 0"> · {{ unboundCount }}待绑</template>
        </span>
      </div>

      <div v-if="targets.length === 0" class="bar-empty-inline">
        导入接口文档后自动识别并列出目标 URL
      </div>

      <div v-else class="target-chip-list" role="group" aria-label="勾选要测试的目标 URL">
        <div
          v-for="target in targets"
          :key="target.id"
          class="target-chip"
          :class="{
            'is-checked': target.bound && selectedSet.has(target.id),
            'is-unbound': !target.bound,
          }"
          :data-target-id="target.id"
          :data-service-key="target.service_key"
        >
          <label class="chip-check-label">
            <input
              type="checkbox"
              :checked="target.bound && selectedSet.has(target.id)"
              :disabled="!target.bound || isLocked"
              :aria-label="`${target.service_name} ${target.label} ${target.base_url || '待绑定'}`"
              @change="emit('toggle', target.id)"
            />
            <span class="chip-service">{{ target.service_name }}</span>
            <span class="chip-sep">·</span>
            <span class="chip-node">{{ target.label }}</span>
          </label>

          <template v-if="target.bound && target.base_url">
            <code class="chip-url" :title="target.base_url">{{ target.base_url }}</code>
            <span class="chip-ep-count">{{ target.endpoint_count }}接口</span>
            <button
              type="button"
              class="chip-icon-btn"
              :disabled="isLocked"
              title="编辑该目标 URL 基址"
              :aria-label="`编辑 ${target.label}`"
              @click="openInlineBind(target)"
            >
              <Link2 :size="12" />
            </button>
          </template>

          <template v-else>
            <span class="chip-unbound-badge">待绑定</span>
            <span class="chip-ep-count">{{ target.endpoint_count }}接口</span>
            <button
              type="button"
              class="btn-bind-inline"
              :disabled="isLocked"
              :data-testid="`btn-bind-${target.service_key}`"
              @click="openInlineBind(target)"
            >
              填写地址
            </button>
          </template>

          <button
            v-if="targets.length > 1"
            type="button"
            class="chip-icon-btn chip-del-btn"
            :disabled="isLocked"
            title="移除此目标 URL"
            :aria-label="`移除 ${target.label}`"
            @click="emit('remove', target.id)"
          >
            <Trash2 :size="12" />
          </button>
        </div>
      </div>

      <div v-if="targets.length > 0" class="bar-quick-actions">
        <button
          type="button"
          class="ink-link-btn"
          :disabled="isLocked || boundTargets.length === 0"
          @click="emit('select-all')"
        >
          全选
        </button>
        <button
          type="button"
          class="ink-link-btn"
          :disabled="isLocked || selectedBoundCount === 0"
          @click="emit('clear-all')"
        >
          清空
        </button>
      </div>
    </div>

    <!-- 内联地址绑定/编辑浮条（仅点击「填写地址」或编辑图标时展开） -->
    <form
      v-if="bindingTarget"
      class="inline-bind-form"
      @submit.prevent="submitInlineBind(bindingTarget.id)"
    >
      <span class="bind-target-badge">{{ bindingTarget.service_name }}</span>
      <input
        v-model="bindLabelDraft"
        class="input bind-label-input"
        type="text"
        placeholder="节点名称"
        aria-label="节点名称"
      />
      <input
        v-model="bindUrlDraft"
        class="input bind-url-input"
        type="url"
        placeholder="http://127.0.0.1:9101"
        aria-label="目标服务基址"
      />
      <button type="submit" class="btn btn-primary btn-sm" data-testid="btn-save-bind">
        <Check :size="13" />
        <span>绑定</span>
      </button>
      <button type="button" class="btn btn-ghost btn-sm" @click="cancelInlineBind">
        <X :size="13" />
      </button>
      <span v-if="bindError" class="inline-err">{{ bindError }}</span>
    </form>

    <p v-if="selectionDiffersFromFrozen" class="frozen-notice" role="status">
      勾选变化仅更新当前中央浏览列表与下一轮测试选择；本轮正在运行中的任务将继续按启动时冻结的
      <strong>{{ frozenTargetIds?.length ?? 0 }}</strong> 个目标 URL 完成执行。
    </p>
  </section>
</template>

<style scoped>
.target-url-bar {
  padding: 6px 14px;
  border-bottom: 1px solid var(--border-subtle);
  background: var(--bg-canvas);
  display: flex;
  flex-direction: column;
  gap: 6px;
  flex-shrink: 0;
}

.target-single-row {
  display: flex;
  align-items: center;
  gap: 10px;
  min-height: 30px;
  min-width: 0;
}

.bar-title-group {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  flex: none;
  white-space: nowrap;
}

.bar-label {
  font-size: 12px;
  font-weight: 700;
  color: var(--text-primary);
  letter-spacing: 0.02em;
}

.bar-counter {
  font-family: var(--font-mono);
  font-size: 11px;
  color: var(--text-tertiary);
  padding: 1px 6px;
  border: 1px solid var(--border-subtle);
  border-radius: 999px;
  background: var(--bg-surface);
}

.bar-counter strong {
  color: var(--accent);
}

.bar-empty-inline {
  flex: 1;
  min-width: 0;
  font-size: 12px;
  color: var(--text-tertiary);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.bar-quick-actions {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  flex: none;
  white-space: nowrap;
  padding-left: 6px;
  border-left: 1px solid var(--border-subtle);
}

.ink-link-btn {
  border: none;
  background: transparent;
  padding: 2px 3px;
  font-size: 11.5px;
  color: var(--text-tertiary);
  cursor: pointer;
  text-decoration: underline;
  text-underline-offset: 3px;
}

.ink-link-btn:hover:not(:disabled) {
  color: var(--accent);
}

.ink-link-btn:disabled {
  opacity: 0.45;
  cursor: not-allowed;
}

.target-chip-list {
  flex: 1;
  min-width: 0;
  display: flex;
  flex-direction: row;
  flex-wrap: nowrap;
  gap: 7px;
  align-items: center;
  overflow-x: auto;
  overflow-y: hidden;
  padding: 2px 0;
  scrollbar-width: thin;
}

.target-chip-list::-webkit-scrollbar {
  height: 4px;
}

.target-chip-list::-webkit-scrollbar-thumb {
  background: var(--border-subtle);
  border-radius: 999px;
}

.target-chip {
  position: relative;
  flex: 0 0 auto;
  display: inline-flex;
  align-items: center;
  flex-wrap: nowrap;
  white-space: nowrap;
  gap: 5px;
  padding: 3px 8px;
  background: var(--bg-surface);
  border: 1.4px solid var(--border-subtle);
  border-radius: var(--radius-ink-sm);
  font-size: 12px;
  transition: border-color 140ms ease, background 140ms ease;
}

.bind-target-badge {
  font-size: 11.5px;
  font-weight: 700;
  padding: 2px 8px;
  border: 1.3px solid var(--ink-stroke);
  border-radius: 999px;
  background: var(--bg-surface);
  color: var(--text-primary);
  white-space: nowrap;
}

.target-chip.is-checked {
  border-color: var(--accent);
  background: var(--accent-soft);
}

.target-chip.is-unbound {
  border-style: dashed;
  border-color: var(--ink-stroke);
  background: var(--bg-canvas);
}

.chip-check-label {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  cursor: pointer;
  user-select: none;
}

.chip-check-label input[type='checkbox'] {
  accent-color: var(--accent);
  width: 13px;
  height: 13px;
  cursor: pointer;
  margin: 0;
}

.chip-check-label input[type='checkbox']:disabled {
  cursor: not-allowed;
}

.chip-service {
  font-weight: 700;
  color: var(--text-primary);
}

.chip-sep {
  color: var(--text-tertiary);
}

.chip-node {
  color: var(--text-secondary);
}

.chip-url {
  font-family: var(--font-mono);
  font-size: 11px;
  color: var(--text-secondary);
  background: var(--bg-canvas);
  padding: 1px 5px;
  border: 1px solid var(--border-subtle);
  border-radius: 4px;
  max-width: 190px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.chip-ep-count {
  font-size: 11px;
  color: var(--text-tertiary);
}

.chip-unbound-badge {
  font-size: 10.5px;
  font-weight: 700;
  padding: 1px 6px;
  border: 1.2px solid var(--ink-stroke);
  border-radius: 999px;
  color: var(--text-primary);
  background: var(--bg-subtle);
}

.btn-bind-inline {
  padding: 1px 7px;
  font-size: 11px;
  font-weight: 600;
  color: var(--accent);
  background: transparent;
  border: 1.2px solid var(--accent);
  border-radius: 999px;
  cursor: pointer;
}

.btn-bind-inline:hover:not(:disabled) {
  background: var(--action-fill);
  border-color: var(--ink-stroke);
  color: var(--text-on-accent);
}

.btn-bind-inline:disabled,
.chip-icon-btn:disabled {
  opacity: 0.45;
  cursor: not-allowed;
}

.chip-icon-btn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 20px;
  height: 20px;
  border: none;
  background: transparent;
  color: var(--text-tertiary);
  border-radius: 4px;
  cursor: pointer;
}

.chip-icon-btn:hover {
  color: var(--text-primary);
  background: var(--bg-hover);
}

.chip-del-btn:hover {
  color: var(--danger);
}

.inline-bind-form {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px;
  width: 100%;
  padding-top: 6px;
  border-top: 1px dashed var(--border-subtle);
}

.bind-label-input {
  width: 140px;
  height: 26px;
  font-size: 12px;
}

.bind-url-input {
  flex: 1 1 220px;
  min-width: 180px;
  height: 26px;
  font-size: 12px;
  font-family: var(--font-mono);
}

.inline-err {
  font-size: 11.5px;
  color: var(--danger);
}

.frozen-notice {
  margin: 0;
  padding: 4px 9px;
  font-size: 11.5px;
  color: var(--text-primary);
  background: var(--accent-soft);
  border: 1.2px solid var(--accent);
  border-radius: 7px;
}
</style>
