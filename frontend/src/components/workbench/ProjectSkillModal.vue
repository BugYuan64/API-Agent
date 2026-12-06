<script setup lang="ts">
/**
 * 项目 Skill 管理与单选生效弹窗：
 * - 支持保存多个系统 Skill 与项目专属 Skill，但为保证测试行为约束明确，同时最多仅允许 1 个 Skill 生效；
 * - 支持通过上传 .md/.txt 文件或粘贴文本导入新的项目 Skill，并可选是否立即切换为当前生效项。
 */
import { ref, watch } from 'vue'
import { RouterLink } from 'vue-router'
import { BookOpenCheck, Check, Plus, Trash2, Upload } from 'lucide-vue-next'
import AppModal from '@/components/AppModal.vue'
import {
  createTestSkill,
  deleteTestSkill,
  getProjectSkills,
  updateProjectSkillBindings,
  type ProjectSkillsOverview,
  type TestSkill,
} from '@/api/workbench'
import { describeError } from '@/api/client'
import { useToastStore } from '@/stores/toasts'

const props = defineProps<{
  open: boolean
  projectId: string
  overview: ProjectSkillsOverview | null
}>()

const emit = defineEmits<{
  (event: 'update:open', value: boolean): void
  (event: 'updated', overview: ProjectSkillsOverview): void
}>()

const toasts = useToastStore()

/** 当前选中的唯一生效 Skill ID（空字符串表示遵循系统默认，单选互斥，最多 1 条生效）。 */
const selectedSkillId = ref<string>('')
const savingBindings = ref(false)
const showImportForm = ref(false)
const newName = ref('')
const newDesc = ref('')
const newContent = ref('')
const activateAfterImport = ref(true)
const creatingSkill = ref(false)

watch(
  () => [props.open, props.overview] as const,
  ([isOpen, ov]) => {
    if (!isOpen || !ov) return
    selectedSkillId.value = ov.bound_skill_ids[0] ?? ov.active_skills[0]?.id ?? ''
    showImportForm.value = false
    activateAfterImport.value = true
  },
  { immediate: true },
)

function selectSkill(skillId: string) {
  selectedSkillId.value = skillId
}

/** 从本地 Markdown/纯文本文件读取项目 Skill 正文，并限制体积防止误选超大文件。 */
function onSkillFileSelected(event: Event) {
  const input = event.target as HTMLInputElement
  const file = input.files?.[0]
  input.value = ''
  if (!file) return
  if (file.size > 256 * 1024) {
    toasts.push('warning', '文件过大', 'Skill 文件大小不能超过 256 KB。')
    return
  }
  if (!newName.value.trim()) {
    newName.value = file.name.replace(/\.(md|txt|markdown)$/i, '')
  }
  const reader = new FileReader()
  reader.onload = () => {
    newContent.value = String(reader.result ?? '')
  }
  reader.onerror = () => {
    toasts.push('danger', '读取 Skill 文件失败', file.name)
  }
  reader.readAsText(file, 'utf-8')
}

async function handleCreateProjectSkill() {
  const name = newName.value.trim()
  const content = newContent.value.trim()
  if (!name || !content) {
    toasts.push('warning', '请填写项目 Skill 名称与内容')
    return
  }
  creatingSkill.value = true
  try {
    const created = await createTestSkill({
      scope: 'project',
      project_id: props.projectId,
      name,
      description: newDesc.value.trim(),
      content,
      enabled: true,
      bind_immediately: activateAfterImport.value,
    })
    const updated = activateAfterImport.value
      ? await updateProjectSkillBindings(props.projectId, [created.id])
      : await getProjectSkills(props.projectId)
    emit('updated', updated)
    selectedSkillId.value = updated.bound_skill_ids[0] ?? updated.active_skills[0]?.id ?? ''
    newName.value = ''
    newDesc.value = ''
    newContent.value = ''
    showImportForm.value = false
    toasts.push(
      'success',
      activateAfterImport.value ? '已导入并设为当前唯一生效 Skill' : '已保存项目 Skill（未切换当前生效项）',
      created.name,
    )
  } catch (err) {
    toasts.push('danger', '导入项目 Skill 失败', describeError(err))
  } finally {
    creatingSkill.value = false
  }
}

/** 删除指定项目 Skill 并刷新项目生效绑定概览。 */
async function handleDeleteProjectSkill(skill: TestSkill) {
  if (!window.confirm(`确认删除项目 Skill「${skill.name}」？`)) return
  try {
    await deleteTestSkill(skill.id)
    const nextIds = selectedSkillId.value === skill.id ? [] : selectedSkillId.value ? [selectedSkillId.value] : []
    const updated = await updateProjectSkillBindings(props.projectId, nextIds)
    emit('updated', updated)
    selectedSkillId.value = updated.bound_skill_ids[0] ?? updated.active_skills[0]?.id ?? ''
    toasts.push('info', '已删除项目 Skill', skill.name)
  } catch (err) {
    toasts.push('danger', '删除项目 Skill 失败', describeError(err))
  }
}

/** 持久化当前唯一生效的测试 Skill 绑定并关闭弹窗。 */
async function handleSaveBindings() {
  savingBindings.value = true
  try {
    const nextIds = selectedSkillId.value ? [selectedSkillId.value] : []
    const updated = await updateProjectSkillBindings(props.projectId, nextIds)
    emit('updated', updated)
    emit('update:open', false)
    const activeName = updated.active_skills[0]?.name
    toasts.push(
      'success',
      '已更新唯一生效 Skill',
      activeName ? `当前生效：${activeName}` : '当前未启用额外 Skill',
    )
  } catch (err) {
    toasts.push('danger', '保存 Skill 绑定失败', describeError(err))
  } finally {
    savingBindings.value = false
  }
}
</script>

<template>
  <AppModal
    :open="open"
    title="项目测试 Skill 管理（单选生效）"
    subtitle="可保存多个系统/项目 Skill；为保证测试行为约束明确，同时最多仅允许 1 个 Skill 生效。"
    width="760px"
    @update:open="emit('update:open', $event)"
  >
    <div class="skill-modal-body" data-testid="project-skill-modal-body">
      <section class="skill-group">
        <div class="group-head">
          <h3>系统 Skill（在「设置 → 测试 Skill」全局配置）</h3>
          <RouterLink class="settings-jump" to="/settings" @click="emit('update:open', false)">
            前往设置页编辑 →
          </RouterLink>
        </div>
        <div class="skill-cards">
          <label
            v-for="sk in overview?.system_skills ?? []"
            :key="sk.id"
            class="skill-check-card"
            :class="{ checked: selectedSkillId === sk.id }"
          >
            <input
              type="radio"
              name="active-project-skill"
              :value="sk.id"
              :checked="selectedSkillId === sk.id"
              :aria-label="`选择项目 Skill：${sk.name}`"
              data-testid="skill-radio-input"
              @change="selectSkill(sk.id)"
            />
            <div class="skill-card-info">
              <div class="skill-card-title">
                <strong>{{ sk.name }}</strong>
                <span class="scope-pill">系统</span>
                <span v-if="sk.is_default" class="default-pill">默认</span>
                <span v-if="selectedSkillId === sk.id" class="active-pill">当前生效</span>
              </div>
              <p>{{ sk.description || '系统默认测试方法' }}</p>
            </div>
          </label>
        </div>
      </section>

      <section class="skill-group">
        <div class="group-head">
          <h3>项目 Skill（可保存多个，单选切换生效）</h3>
          <button
            type="button"
            class="btn btn-sm"
            data-testid="btn-toggle-import-skill"
            @click="showImportForm = !showImportForm"
          >
            <Plus :size="13" />
            <span>{{ showImportForm ? '收起导入' : '导入 / 新建项目 Skill' }}</span>
          </button>
        </div>

        <form v-if="showImportForm" class="import-skill-box" @submit.prevent="handleCreateProjectSkill">
          <div class="import-row">
            <input
              v-model="newName"
              class="input"
              type="text"
              maxlength="120"
              placeholder="项目 Skill 名称（如：订单节点一致性 Skill）"
              aria-label="项目 Skill 名称"
            />
            <label class="btn btn-sm file-upload-btn">
              <Upload :size="13" />
              <span>从 .md/.txt 导入</span>
              <input type="file" accept=".md,.txt,.markdown" hidden @change="onSkillFileSelected" />
            </label>
          </div>
          <input
            v-model="newDesc"
            class="input"
            type="text"
            maxlength="400"
            placeholder="简要说明测试边界、业务规则或补测重点"
            aria-label="项目 Skill 说明"
          />
          <textarea
            v-model="newContent"
            class="textarea"
            rows="6"
            placeholder="输入项目专属测试方法正文（Markdown）…"
            aria-label="项目 Skill 正文"
          />
          <div class="import-actions">
            <label class="activate-check">
              <input v-model="activateAfterImport" type="checkbox" />
              <span>导入后立即设为当前唯一生效 Skill</span>
            </label>
            <button
              type="submit"
              class="btn btn-primary btn-sm"
              :disabled="creatingSkill"
              data-testid="btn-submit-project-skill"
            >
              <BookOpenCheck :size="13" />
              <span>{{ activateAfterImport ? '导入并设为生效' : '仅保存到项目' }}</span>
            </button>
          </div>
        </form>

        <div v-if="(overview?.project_skills ?? []).length === 0" class="empty-proj-skills">
          当前项目尚未保存专属 Skill，运行时将使用上方选中的单个系统 Skill。
        </div>

        <div v-else class="skill-cards">
          <div
            v-for="sk in overview?.project_skills ?? []"
            :key="sk.id"
            class="skill-check-card"
            :class="{ checked: selectedSkillId === sk.id }"
          >
            <input
              type="radio"
              name="active-project-skill"
              :value="sk.id"
              :checked="selectedSkillId === sk.id"
              :aria-label="`选择项目 Skill：${sk.name}`"
              data-testid="skill-radio-input"
              @change="selectSkill(sk.id)"
            />
            <div class="skill-card-info" @click="selectSkill(sk.id)">
              <div class="skill-card-title">
                <strong>{{ sk.name }}</strong>
                <span class="scope-pill scope-project">项目</span>
                <span v-if="selectedSkillId === sk.id" class="active-pill">当前生效</span>
              </div>
              <p>{{ sk.description || sk.content.slice(0, 120) }}</p>
            </div>
            <button
              type="button"
              class="btn btn-ghost btn-sm"
              title="删除此项目 Skill"
              @click="handleDeleteProjectSkill(sk)"
            >
              <Trash2 :size="13" />
            </button>
          </div>
        </div>
      </section>
    </div>

    <template #footer>
      <button type="button" class="btn btn-ghost" @click="emit('update:open', false)">取消</button>
      <button
        type="button"
        class="btn btn-primary"
        :disabled="savingBindings"
        data-testid="btn-save-skill-bindings"
        @click="handleSaveBindings"
      >
        <Check :size="14" />
        <span>保存生效 Skill</span>
      </button>
    </template>
  </AppModal>
</template>

<style scoped>
.skill-modal-body {
  display: flex;
  flex-direction: column;
  gap: 18px;
}

.active-pill {
  font-size: 10.5px;
  font-weight: 700;
  padding: 1px 7px;
  border-radius: 999px;
  background: var(--action-fill);
  color: var(--text-on-accent);
}

.activate-check {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  font-size: 12px;
  color: var(--text-secondary);
  margin-right: auto;
  cursor: pointer;
}

.skill-group {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.group-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
}

.group-head h3 {
  margin: 0;
  font-size: 13.5px;
  font-weight: 700;
  color: var(--text-primary);
}

.settings-jump {
  font-size: 12px;
  color: var(--accent);
  text-decoration: underline;
  text-underline-offset: 3px;
}

.skill-cards {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.skill-check-card {
  display: flex;
  align-items: flex-start;
  gap: 10px;
  padding: 10px 12px;
  background: var(--bg-canvas);
  border: 1.5px solid var(--border-subtle);
  border-radius: var(--radius-ink-sm);
  cursor: pointer;
}

.skill-check-card.checked {
  border-color: var(--accent);
  background: var(--accent-soft);
}

.skill-check-card input[type='radio'] {
  margin-top: 3px;
  accent-color: var(--accent);
}

.skill-card-info {
  flex: 1;
  min-width: 0;
}

.skill-card-title {
  display: flex;
  align-items: center;
  gap: 6px;
  font-size: 13px;
}

.skill-card-info p {
  margin: 4px 0 0;
  font-size: 12px;
  color: var(--text-tertiary);
}

.scope-pill,
.default-pill {
  font-size: 11px;
  padding: 1px 6px;
  border-radius: 999px;
  border: 1.2px solid var(--border-subtle);
  color: var(--text-tertiary);
}

.scope-project,
.default-pill {
  border-color: var(--accent);
  color: var(--accent);
}

.import-skill-box {
  display: flex;
  flex-direction: column;
  gap: 8px;
  padding: 12px;
  background: var(--bg-surface);
  border: 1.5px dashed var(--ink-stroke);
  border-radius: var(--radius-ink-sm);
}

.import-row {
  display: flex;
  gap: 8px;
  align-items: center;
}

.import-row .input {
  flex: 1;
}

.file-upload-btn {
  flex-shrink: 0;
  cursor: pointer;
}

.import-actions {
  display: flex;
  justify-content: flex-end;
}

.empty-proj-skills {
  font-size: 12.5px;
  color: var(--text-tertiary);
  padding: 10px 12px;
  border: 1px dashed var(--border-subtle);
  border-radius: var(--radius-ink-sm);
}
</style>
