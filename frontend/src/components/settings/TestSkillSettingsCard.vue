<script setup lang="ts">
/**
 * 系统设置「测试 Skill」卡片：
 * 管理 Agent 全局默认的系统测试 Skill（测试边界、覆盖要点与补测条件），
 * 支持编辑内容、新建方法、切换默认生效项与删除非唯一系统 Skill。
 */
import { computed, onMounted, ref } from 'vue'
import { BookOpenCheck, Check, Plus, Save, Star, Trash2 } from 'lucide-vue-next'
import {
  createTestSkill,
  deleteTestSkill,
  listTestSkills,
  updateTestSkill,
  type TestSkill,
} from '@/api/workbench'
import { describeError } from '@/api/client'
import { useToastStore } from '@/stores/toasts'
import { useOptionalAppResourcesStore } from '@/stores/appResources'
import { vMagnetic, vSpotlight } from '@/directives/pointerEffects'

const appResources = useOptionalAppResourcesStore()

const skills = ref<TestSkill[]>([])
const loading = ref(false)
const saving = ref(false)
const selectedId = ref<string | null>(null)
const creating = ref(false)

const formName = ref('')
const formDesc = ref('')
const formContent = ref('')
const formEnabled = ref(true)
const formIsDefault = ref(false)

const selectedSkill = computed(() => skills.value.find(s => s.id === selectedId.value) ?? null)

/** 选中指定系统 Skill 并同步右侧编辑表单。 */
function selectSkill(skill: TestSkill) {
  creating.value = false
  selectedId.value = skill.id
  formName.value = skill.name
  formDesc.value = skill.description
  formContent.value = skill.content
  formEnabled.value = skill.enabled
  formIsDefault.value = skill.is_default
}

function startCreate() {
  creating.value = true
  selectedId.value = null
  formName.value = ''
  formDesc.value = ''
  formContent.value = `## 测试边界\n- 仅执行只读验证与参数校验变异。\n\n## 覆盖要点\n- 验证正向 2xx 状态码与关键字段。\n- 核查错误码规范且无堆栈泄露。\n\n## 补测条件\n- 首轮失败的只读接口触发 Round 1 节点复验。`
  formEnabled.value = true
  formIsDefault.value = false
}

function applySkillList(items: TestSkill[]) {
  skills.value = Array.isArray(items) ? items : []
  if (skills.value.length > 0) {
    const current = skills.value.find(s => s.id === selectedId.value)
      ?? skills.value.find(s => s.is_default)
      ?? skills.value[0]
    if (current) selectSkill(current)
  }
}

/** 拉取系统测试 Skill 列表；优先命中全局缓存，写操作后通过 force=true 强制同步。 */
async function loadSkills(silent = false, force = false) {
  if (!force && appResources?.systemSkillsLoaded) {
    applySkillList(appResources.systemSkills)
    return
  }
  loading.value = true
  try {
    const items = appResources
      ? await appResources.loadSystemSkills({ force })
      : await listTestSkills({ scope: 'system' })
    applySkillList(Array.isArray(items) ? items : [])
  } catch (err) {
    if (!silent) {
      useToastStore().push('warning', '读取测试 Skill 列表失败', describeError(err))
    }
  } finally {
    loading.value = false
  }
}

async function handleSave() {
  const name = formName.value.trim()
  const content = formContent.value.trim()
  if (!name || !content) {
    useToastStore().push('warning', '请补全 Skill 名称与正文', '名称与测试方法内容均不能为空。')
    return
  }
  saving.value = true
  try {
    if (creating.value || !selectedId.value) {
      const created = await createTestSkill({
        scope: 'system',
        name,
        description: formDesc.value.trim(),
        content,
        enabled: formEnabled.value,
        is_default: formIsDefault.value,
      })
      await loadSkills(false, true)
      selectSkill(created)
      useToastStore().push('success', '已新增系统测试 Skill', created.name)
    } else {
      const updated = await updateTestSkill(selectedId.value, {
        name,
        description: formDesc.value.trim(),
        content,
        enabled: formEnabled.value,
        is_default: formIsDefault.value,
      })
      await loadSkills(false, true)
      selectSkill(updated)
      useToastStore().push('success', '已保存系统测试 Skill', updated.name)
    }
  } catch (err) {
    useToastStore().push('danger', '保存测试 Skill 失败', describeError(err))
  } finally {
    saving.value = false
  }
}

async function handleSetDefault(skill: TestSkill) {
  saving.value = true
  try {
    await updateTestSkill(skill.id, { is_default: true, enabled: true })
    await loadSkills(false, true)
    useToastStore().push('success', '已设为默认系统 Skill', skill.name)
  } catch (err) {
    useToastStore().push('danger', '切换默认 Skill 失败', describeError(err))
  } finally {
    saving.value = false
  }
}

async function handleDelete(skill: TestSkill) {
  if (!window.confirm(`确认删除系统测试 Skill「${skill.name}」？`)) return
  saving.value = true
  try {
    await deleteTestSkill(skill.id)
    selectedId.value = null
    await loadSkills(false, true)
    useToastStore().push('info', '已删除系统测试 Skill', skill.name)
  } catch (err) {
    useToastStore().push('danger', '无法删除该 Skill', describeError(err))
  } finally {
    saving.value = false
  }
}

onMounted(() => {
  void loadSkills(true)
})
</script>

<template>
  <section v-spotlight class="card" aria-labelledby="test-skill-settings-title">
    <div class="card-header">
      <div class="card-title-group">
        <BookOpenCheck :size="17" class="accent-icon" />
        <div>
          <h2 id="test-skill-settings-title" class="card-title">测试 Skill</h2>
          <p class="card-sub">
            可保存多个系统与项目测试 Skill；为保证测试行为约束明确，同时最多仅允许 1 个 Skill 生效（此处设置全局默认项，项目工作台可单选切换）。
          </p>
        </div>
      </div>
      <button v-magnetic type="button" class="btn btn-sm" @click="startCreate">
        <Plus :size="14" />
        <span>新建系统 Skill</span>
      </button>
    </div>

    <div class="card-body skill-settings-layout">
      <aside class="skill-list-col" aria-label="系统测试 Skill 列表">
        <p v-if="loading && !skills.length" class="skill-muted">正在加载系统测试 Skill…</p>
        <p v-else-if="!skills.length" class="skill-muted">暂无系统 Skill，可点击右上角新建。</p>
        <button
          v-for="sk in skills"
          :key="sk.id"
          type="button"
          class="skill-row-btn"
          :class="{ active: !creating && selectedId === sk.id }"
          @click="selectSkill(sk)"
        >
          <div class="skill-row-head">
            <span class="skill-row-name">{{ sk.name }}</span>
            <span v-if="sk.is_default" class="skill-badge-default">默认</span>
          </div>
          <p class="skill-row-desc">{{ sk.description || '系统测试方法定义' }}</p>
        </button>
      </aside>

      <div class="skill-editor-col">
        <div class="skill-field-grid">
          <label class="skill-field">
            <span>Skill 名称</span>
            <input
              v-model="formName"
              class="input"
              type="text"
              maxlength="120"
              placeholder="例如：系统默认 API 测试方法"
            />
          </label>
          <label class="skill-field">
            <span>简要说明</span>
            <input
              v-model="formDesc"
              class="input"
              type="text"
              maxlength="400"
              placeholder="概括测试边界、覆盖重点与补测策略"
            />
          </label>
        </div>

        <label class="skill-field">
          <span>测试方法正文（Markdown：测试边界 / 覆盖要点 / 补测条件）</span>
          <textarea
            v-model="formContent"
            class="textarea skill-content-area"
            rows="9"
            maxlength="20000"
            placeholder="编写 Agent 执行时遵循的测试边界、覆盖要点与补测条件…"
          />
        </label>

        <div class="skill-editor-footer">
          <div class="skill-toggles">
            <label class="skill-check">
              <input v-model="formEnabled" type="checkbox" />
              <span>启用</span>
            </label>
            <label class="skill-check">
              <input v-model="formIsDefault" type="checkbox" />
              <span>设为全局默认</span>
            </label>
          </div>
          <div class="skill-actions">
            <button
              v-if="!creating && selectedSkill && !formIsDefault"
              type="button"
              class="btn btn-ghost btn-sm"
              :disabled="saving"
              @click="handleSetDefault(selectedSkill)"
            >
              <Star :size="14" />
              <span>设为默认</span>
            </button>
            <button
              v-if="!creating && selectedSkill && skills.length > 1"
              type="button"
              class="btn btn-ghost btn-sm"
              :disabled="saving"
              @click="handleDelete(selectedSkill)"
            >
              <Trash2 :size="14" />
              <span>删除</span>
            </button>
            <button
              v-magnetic
              type="button"
              class="btn btn-primary btn-sm"
              :disabled="saving"
              @click="handleSave"
            >
              <Save v-if="!saving" :size="14" />
              <Check v-else :size="14" />
              <span>{{ creating ? '创建 Skill' : '保存 Skill' }}</span>
            </button>
          </div>
        </div>
      </div>
    </div>
  </section>
</template>

<style scoped>
.skill-settings-layout {
  display: grid;
  grid-template-columns: 240px minmax(0, 1fr);
  gap: 16px;
}

.skill-list-col {
  display: flex;
  flex-direction: column;
  gap: 8px;
  border-right: 1px solid var(--border-subtle);
  padding-right: 14px;
}

.skill-row-btn {
  text-align: left;
  background: var(--bg-canvas);
  border: 1.5px solid var(--border-subtle);
  border-radius: var(--radius-ink-sm);
  padding: 10px 12px;
  cursor: pointer;
  color: var(--text-primary);
  transition: border-color 140ms ease, background 140ms ease;
}

.skill-row-btn:hover {
  border-color: var(--ink-stroke);
  background: var(--bg-hover);
}

.skill-row-btn.active {
  border-color: var(--accent);
  background: var(--accent-soft);
}

.skill-row-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 6px;
}

.skill-row-name {
  font-size: 13px;
  font-weight: 600;
  color: var(--text-primary);
}

.skill-badge-default {
  font-size: 11px;
  padding: 1px 7px;
  border: 1.2px solid var(--accent);
  border-radius: 999px;
  color: var(--accent);
  flex-shrink: 0;
}

.skill-row-desc {
  margin: 4px 0 0;
  font-size: 12px;
  color: var(--text-tertiary);
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
}

.skill-editor-col {
  display: flex;
  flex-direction: column;
  gap: 12px;
  min-width: 0;
}

.skill-field-grid {
  display: grid;
  grid-template-columns: minmax(170px, 0.85fr) minmax(0, 1.35fr);
  gap: 10px;
}

.skill-field {
  display: flex;
  flex-direction: column;
  gap: 5px;
  font-size: 12px;
  font-weight: 600;
  color: var(--text-secondary);
}

.skill-content-area {
  font-family: var(--font-mono);
  font-size: 12.5px;
  line-height: 1.55;
  resize: vertical;
  min-height: 180px;
}

.skill-editor-footer {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 10px;
}

.skill-toggles,
.skill-actions {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
}

.skill-check {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  font-size: 12.5px;
  color: var(--text-primary);
  cursor: pointer;
}

.skill-muted {
  font-size: 12.5px;
  color: var(--text-tertiary);
  margin: 4px 0;
}

@media (max-width: 820px) {
  .skill-settings-layout {
    grid-template-columns: 1fr;
  }
  .skill-list-col {
    border-right: none;
    border-bottom: 1px solid var(--border-subtle);
    padding-right: 0;
    padding-bottom: 12px;
  }
  .skill-field-grid {
    grid-template-columns: 1fr;
  }
}
</style>
