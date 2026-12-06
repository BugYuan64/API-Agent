<script setup lang="ts">
/**
 * 项目测试配置弹窗（测试账号管理 + 基础运行环境）：
 * - 测试账号：集中查看、新增、修改、启用切换与删除当前项目的全部测试账号（兼容用户提供与 Agent 自动创建来源）；
 * - 基础环境：管理项目级环境基址（Origin）、环境变量名鉴权引用与允许的路径模板。
 */
import { computed, ref, watch } from 'vue'
import { Bot, Check, CheckCircle2, KeyRound, Loader2, Pencil, Plus, Save, Trash2, User } from 'lucide-vue-next'
import AppModal from '@/components/AppModal.vue'
import { createEnvironment, updateEnvironment } from '@/api/endpoints'
import { describeError } from '@/api/client'
import {
  activateProjectTestAccount,
  createProjectTestAccount,
  deleteProjectTestAccount,
  getProjectConfig,
  updateProjectTestAccount,
  type ProjectConfigResponse,
  type ProjectTestAccountSummary,
} from '@/api/workbench'
import type { Environment } from '@/api/types'
import { useToastStore } from '@/stores/toasts'

const props = defineProps<{
  open: boolean
  projectId: string
  environments: Environment[]
  activeEnvironmentId: string
  defaultPathTemplates: string[]
  loginEndpointCandidates?: string[]
}>()

const emit = defineEmits<{
  (event: 'update:open', value: boolean): void
  (event: 'updated', envId: string): void
  (event: 'accounts-updated', config: ProjectConfigResponse): void
}>()

const toasts = useToastStore()
const tab = ref<'accounts' | 'env'>('accounts')
const saving = ref(false)
const errText = ref('')

// ---------- Test Accounts State ----------
const accountsLoading = ref(false)
const accountsBusy = ref(false)
const testAccounts = ref<ProjectTestAccountSummary[]>([])
const hasRuntimeToken = ref(false)
const showAccountForm = ref(false)
const editingAccountId = ref<string | null>(null)
const confirmingDeleteId = ref<string | null>(null)

const accountForm = ref({
  source: 'user' as 'user' | 'agent',
  identifier_field: 'email',
  identifier: '',
  password: '',
  token_header_name: 'token',
  token_prefix: '',
  login_endpoint_key: '',
  token_pointer: '',
  note: '',
  set_active: true,
})

const isEditingAccount = computed(() => editingAccountId.value !== null)

/** 重置测试账号表单状态为默认值。 */
function resetAccountForm(): void {
  editingAccountId.value = null
  showAccountForm.value = false
  accountForm.value = {
    source: 'user',
    identifier_field: 'email',
    identifier: '',
    password: '',
    token_header_name: 'token',
    token_prefix: '',
    login_endpoint_key: props.loginEndpointCandidates?.[0] ?? '',
    token_pointer: '',
    note: '',
    set_active: true,
  }
}

/** 将后端项目配置响应应用到本地测试账号列表与运行态 Token 标记。 */
function applyConfig(cfg: ProjectConfigResponse | null): void {
  if (!cfg) {
    testAccounts.value = []
    hasRuntimeToken.value = false
    return
  }
  const list = Array.isArray(cfg.test_accounts) ? cfg.test_accounts : []
  if (list.length > 0) {
    testAccounts.value = list
  } else if (cfg.test_account) {
    testAccounts.value = [cfg.test_account]
  } else {
    testAccounts.value = []
  }
  hasRuntimeToken.value = Boolean(cfg.has_runtime_token)
}

let accountsLoadSeq = 0

/** 拉取当前项目的脱敏测试账号配置；使用递增序号丢弃过期响应，避免快切项目串数据。 */
async function loadTestAccounts(): Promise<void> {
  if (!props.projectId || typeof getProjectConfig !== 'function') return
  const seq = ++accountsLoadSeq
  accountsLoading.value = true
  try {
    const cfg = await getProjectConfig(props.projectId)
    if (seq !== accountsLoadSeq) return
    applyConfig(cfg)
  } catch (err) {
    if (seq !== accountsLoadSeq) return
    errText.value = describeError(err)
  } finally {
    if (seq === accountsLoadSeq) {
      accountsLoading.value = false
    }
  }
}

/** 打开新建测试账号表单。 */
function openAddAccount(): void {
  errText.value = ''
  confirmingDeleteId.value = null
  resetAccountForm()
  showAccountForm.value = true
}

/** 载入已有测试账号至编辑表单（密码字段默认留空，不修改则保留已存密码）。 */
function openEditAccount(acct: ProjectTestAccountSummary): void {
  errText.value = ''
  confirmingDeleteId.value = null
  editingAccountId.value = acct.id
  accountForm.value = {
    source: acct.source === 'agent' ? 'agent' : 'user',
    identifier_field: acct.identifier_field || 'email',
    identifier: acct.identifier || '',
    password: '',
    token_header_name: acct.token_header_name || 'token',
    token_prefix: acct.token_prefix ?? '',
    login_endpoint_key: acct.login_endpoint_key || '',
    token_pointer: acct.token_pointer || '',
    note: acct.note || '',
    set_active: acct.is_active,
  }
  showAccountForm.value = true
}

/** 快捷切换无前缀自定义头（如 token）或标准 Authorization Bearer 前缀。 */
function applyPrefixPreset(preset: 'none' | 'bearer'): void {
  if (preset === 'bearer') {
    accountForm.value.token_header_name = 'Authorization'
    accountForm.value.token_prefix = 'Bearer '
  } else {
    if (accountForm.value.token_header_name.toLowerCase() === 'authorization') {
      accountForm.value.token_header_name = 'token'
    }
    accountForm.value.token_prefix = ''
  }
}

/** 校验并提交新建或修改测试账号请求；失败时在弹窗内展示可读错误。 */
async function submitAccountForm(): Promise<void> {
  if (!props.projectId) return
  const cleanIdent = accountForm.value.identifier.trim()
  if (!cleanIdent) {
    errText.value = '请填写测试账号（邮箱或用户名）'
    return
  }
  if (!isEditingAccount.value && !accountForm.value.password.trim()) {
    errText.value = '新建测试账号时请填写密码'
    return
  }
  errText.value = ''
  accountsBusy.value = true
  try {
    const common = {
      source: accountForm.value.source,
      identifier_field: accountForm.value.identifier_field.trim() || 'email',
      identifier: cleanIdent,
      token_header_name: accountForm.value.token_header_name.trim() || 'token',
      token_prefix: accountForm.value.token_prefix,
      login_endpoint_key: accountForm.value.login_endpoint_key.trim() || null,
      token_pointer: accountForm.value.token_pointer.trim() || null,
      note: accountForm.value.note.trim(),
      set_active: accountForm.value.set_active,
    }
    let updated: ProjectConfigResponse
    if (editingAccountId.value) {
      updated = await updateProjectTestAccount(props.projectId, editingAccountId.value, {
        ...common,
        ...(accountForm.value.password ? { password: accountForm.value.password } : {}),
      })
      toasts.push('success', '已更新测试账号', cleanIdent)
    } else {
      updated = await createProjectTestAccount(props.projectId, {
        ...common,
        password: accountForm.value.password,
      })
      toasts.push('success', '已添加测试账号', cleanIdent)
    }
    applyConfig(updated)
    emit('accounts-updated', updated)
    resetAccountForm()
  } catch (err) {
    errText.value = describeError(err)
  } finally {
    accountsBusy.value = false
  }
}

async function handleActivateAccount(acct: ProjectTestAccountSummary): Promise<void> {
  if (!props.projectId || acct.is_active || accountsBusy.value) return
  errText.value = ''
  accountsBusy.value = true
  try {
    const updated = await activateProjectTestAccount(props.projectId, acct.id)
    applyConfig(updated)
    emit('accounts-updated', updated)
    toasts.push('info', '已切换当前测试账号', acct.identifier)
  } catch (err) {
    errText.value = describeError(err)
  } finally {
    accountsBusy.value = false
  }
}

async function handleDeleteAccount(acct: ProjectTestAccountSummary): Promise<void> {
  if (!props.projectId || accountsBusy.value) return
  errText.value = ''
  accountsBusy.value = true
  try {
    const updated = await deleteProjectTestAccount(props.projectId, acct.id)
    applyConfig(updated)
    emit('accounts-updated', updated)
    confirmingDeleteId.value = null
    if (editingAccountId.value === acct.id) resetAccountForm()
    toasts.push('info', '已删除测试账号', acct.identifier)
  } catch (err) {
    errText.value = describeError(err)
  } finally {
    accountsBusy.value = false
  }
}

function accountStatusLabel(status: string): string {
  if (status === 'valid') return '已验通'
  if (status === 'invalid') return '已失效'
  return '待验证'
}

// ---------- Basic Environment State ----------
const editingEnvId = ref('')
const envName = ref('Docker 测试')
const envOrigin = ref('http://127.0.0.1:8088')
const envAuthKind = ref<'none' | 'bearer' | 'header' | 'api_key'>('none')
const envAuthVar = ref('')
const envAuthHeader = ref('token')
const envPathsText = ref('/')

function loadForEnvironment(envId: string): void {
  editingEnvId.value = envId
  const found = props.environments.find(e => e.id === envId)
  if (found) {
    envName.value = found.name
    envOrigin.value = found.config.origin
    envAuthKind.value = found.config.auth_ref?.kind ?? 'none'
    envAuthVar.value = found.config.auth_ref?.env_var ?? ''
    envAuthHeader.value = found.config.auth_ref?.header_name ?? 'token'
    envPathsText.value = found.config.path_templates.join('\n')
  } else {
    envName.value = '新测试环境'
    envOrigin.value = 'http://127.0.0.1:8088'
    envAuthKind.value = 'none'
    envAuthVar.value = ''
    envAuthHeader.value = 'token'
    envPathsText.value = (props.defaultPathTemplates.length ? props.defaultPathTemplates : ['/']).join('\n')
  }
}

watch(
  () => props.open,
  isOpen => {
    if (!isOpen) return
    errText.value = ''
    confirmingDeleteId.value = null
    resetAccountForm()
    loadForEnvironment(props.activeEnvironmentId || props.environments[0]?.id || '')
    void loadTestAccounts()
  },
)

async function saveEnvironment(): Promise<void> {
  saving.value = true
  errText.value = ''
  try {
    const paths = envPathsText.value
      .split(/\r?\n/)
      .map(s => s.trim())
      .filter(Boolean)
    const authRef =
      envAuthKind.value === 'none' || !envAuthVar.value.trim()
        ? null
        : {
            kind: envAuthKind.value,
            env_var: envAuthVar.value.trim(),
            header_name: envAuthKind.value === 'bearer' ? null : envAuthHeader.value.trim() || 'token',
          }

    let savedEnvId = editingEnvId.value
    const existing = props.environments.find(e => e.id === editingEnvId.value)
    if (existing) {
      await updateEnvironment(existing.id, {
        expected_version: existing.current_version,
        origin: envOrigin.value.trim(),
        allowed_methods: ['GET', 'POST', 'PUT', 'PATCH', 'DELETE'],
        path_templates: paths.length ? paths : ['/'],
        auth_ref: authRef,
        replay_policy: existing.config.replay_policy,
        sensitive_field_rules: existing.config.sensitive_field_rules,
      })
      savedEnvId = existing.id
    } else {
      const created = await createEnvironment(props.projectId, {
        name: envName.value.trim() || '默认测试环境',
        origin: envOrigin.value.trim(),
        allowed_methods: ['GET', 'POST', 'PUT', 'PATCH', 'DELETE'],
        path_templates: paths.length ? paths : ['/'],
        auth_ref: authRef,
        replay_policy: { allow_replay: false, allow_non_idempotent: false },
        sensitive_field_rules: [],
      })
      savedEnvId = created.id
    }

    toasts.push('success', '基础环境配置已保存')
    emit('updated', savedEnvId)
    emit('update:open', false)
  } catch (err) {
    errText.value = describeError(err)
  } finally {
    saving.value = false
  }
}
</script>

<template>
  <AppModal
    :open="open"
    title="测试账号与运行环境"
    subtitle="管理项目级测试账号（用户提供 / Agent 自动创建）与基础运行环境；密码与 Token 绝不回显明文。"
    width="760px"
    @update:open="emit('update:open', $event)"
  >
    <div class="env-modal-body" data-testid="env-profile-modal">
      <div class="tabs" role="tablist">
        <button
          type="button"
          role="tab"
          class="tab"
          :class="{ 'tab-active': tab === 'accounts' }"
          :aria-selected="tab === 'accounts'"
          data-testid="tab-test-accounts"
          @click="tab = 'accounts'"
        >
          测试账号
          <span v-if="testAccounts.length > 0" class="tab-badge mono">{{ testAccounts.length }}</span>
        </button>
        <button
          type="button"
          role="tab"
          class="tab"
          :class="{ 'tab-active': tab === 'env' }"
          :aria-selected="tab === 'env'"
          data-testid="tab-basic-env"
          @click="tab = 'env'"
        >
          基础环境
        </button>
      </div>

      <div v-if="errText" class="err-box" role="alert">{{ errText }}</div>

      <!-- Tab 1: Test Accounts CRUD (User-provided & Agent-created) -->
      <div v-if="tab === 'accounts'" class="tab-panel" data-testid="panel-test-accounts">
        <div class="acct-toolbar">
          <p class="acct-hint">
            用户手动添加的账号与 Agent 自动注册的测试账号统一在此展示与管理；测试执行和单独测试均自动复用「当前启用」账号的鉴权配置。
          </p>
          <button
            v-if="!showAccountForm"
            type="button"
            class="btn btn-primary btn-sm"
            data-testid="btn-add-test-account"
            :disabled="accountsBusy"
            @click="openAddAccount"
          >
            <Plus :size="13" />
            <span>添加测试账号</span>
          </button>
        </div>

        <!-- Add / Edit Form -->
        <div v-if="showAccountForm" class="acct-form-card" data-testid="test-account-form">
          <div class="acct-form-head">
            <strong>{{ isEditingAccount ? '修改测试账号' : '添加项目测试账号' }}</strong>
            <div class="prefix-presets">
              <button
                type="button"
                class="preset-chip"
                @click="applyPrefixPreset('none')"
              >
                自定义头无前缀（如 CRM token）
              </button>
              <button
                type="button"
                class="preset-chip"
                @click="applyPrefixPreset('bearer')"
              >
                Bearer Authorization
              </button>
            </div>
          </div>

          <div class="grid-2">
            <label class="field">
              <span class="field-label">账号字段名</span>
              <input
                v-model="accountForm.identifier_field"
                class="input mono"
                placeholder="email 或 username"
                data-testid="acct-input-field"
              />
            </label>
            <label class="field">
              <span class="field-label">测试账号（邮箱 / 用户名）</span>
              <input
                v-model="accountForm.identifier"
                class="input mono"
                placeholder="admin@example.com"
                data-testid="acct-input-identifier"
              />
            </label>
            <label class="field">
              <span class="field-label">
                密码{{ isEditingAccount ? '（留空则保留原密码）' : '' }}
              </span>
              <input
                v-model="accountForm.password"
                type="password"
                autocomplete="new-password"
                class="input mono"
                :placeholder="isEditingAccount ? '••••••••（留空不改）' : '请输入测试账号密码'"
                data-testid="acct-input-password"
              />
            </label>
            <label class="field">
              <span class="field-label">来源标记</span>
              <select v-model="accountForm.source" class="select" data-testid="acct-input-source">
                <option value="user">用户提供</option>
                <option value="agent">Agent 创建</option>
              </select>
            </label>
            <label class="field">
              <span class="field-label">鉴权请求头名称</span>
              <input
                v-model="accountForm.token_header_name"
                class="input mono"
                placeholder="token 或 Authorization"
                data-testid="acct-input-header"
              />
            </label>
            <label class="field">
              <span class="field-label">Token 前缀（留空即无前缀直传）</span>
              <input
                v-model="accountForm.token_prefix"
                class="input mono"
                placeholder="留空 或 Bearer "
                data-testid="acct-input-prefix"
              />
            </label>
            <label class="field">
              <span class="field-label">登录接口键（可选）</span>
              <input
                v-model="accountForm.login_endpoint_key"
                list="acct-login-endpoint-options"
                class="input mono"
                placeholder="POST /api/user/login"
                data-testid="acct-input-login-ep"
              />
              <datalist id="acct-login-endpoint-options">
                <option v-for="ep in loginEndpointCandidates || []" :key="ep" :value="ep" />
              </datalist>
            </label>
            <label class="field">
              <span class="field-label">备注（可选）</span>
              <input
                v-model="accountForm.note"
                class="input"
                placeholder="如：管理员测试账号"
                data-testid="acct-input-note"
              />
            </label>
          </div>

          <label class="acct-active-check">
            <input v-model="accountForm.set_active" type="checkbox" />
            <span>设为当前项目默认启用的测试账号</span>
          </label>

          <div class="acct-form-actions">
            <button
              type="button"
              class="btn btn-primary btn-sm"
              :disabled="accountsBusy"
              data-testid="btn-save-test-account"
              @click="submitAccountForm"
            >
              <Loader2 v-if="accountsBusy" :size="13" class="spinning" />
              <Check v-else :size="13" />
              <span>{{ isEditingAccount ? '保存修改' : '确认添加' }}</span>
            </button>
            <button
              type="button"
              class="btn btn-ghost btn-sm"
              :disabled="accountsBusy"
              @click="resetAccountForm"
            >
              取消
            </button>
          </div>
        </div>

        <!-- Account List -->
        <div v-if="accountsLoading" class="acct-empty">
          <Loader2 :size="15" class="spinning" />
          <span>正在加载测试账号…</span>
        </div>

        <div v-else-if="testAccounts.length === 0 && !showAccountForm" class="acct-empty" data-testid="test-accounts-empty">
          <KeyRound :size="18" />
          <span>当前项目尚未保存测试账号，点击右上角「添加测试账号」或由右侧 Agent 自动注册创建。</span>
        </div>

        <ul v-else-if="testAccounts.length > 0" class="acct-list" data-testid="test-accounts-list">
          <li
            v-for="acct in testAccounts"
            :key="acct.id"
            class="acct-card"
            :class="{ 'is-active': acct.is_active }"
            data-testid="test-account-item"
          >
            <div class="acct-card-top">
              <div class="acct-identity">
                <span class="acct-source-pill" :data-source="acct.source">
                  <Bot v-if="acct.source === 'agent'" :size="11" />
                  <User v-else :size="11" />
                  <span>{{ acct.source === 'agent' ? 'Agent 创建' : '用户提供' }}</span>
                </span>
                <code class="acct-ident-val mono">{{ acct.identifier }}</code>
                <span v-if="acct.is_active" class="acct-tag is-active-tag">
                  <CheckCircle2 :size="11" />
                  <span>当前启用</span>
                </span>
                <span class="acct-tag" :data-status="acct.status">
                  {{ accountStatusLabel(acct.status) }}
                </span>
                <span v-if="acct.has_active_token" class="acct-tag is-token-tag">
                  Token 已就绪
                </span>
              </div>

              <div class="acct-actions">
                <button
                  v-if="!acct.is_active"
                  type="button"
                  class="acct-action-btn"
                  :disabled="accountsBusy"
                  data-testid="btn-activate-test-account"
                  @click="handleActivateAccount(acct)"
                >
                  设为启用
                </button>
                <button
                  type="button"
                  class="acct-action-btn"
                  :disabled="accountsBusy"
                  data-testid="btn-edit-test-account"
                  @click="openEditAccount(acct)"
                >
                  <Pencil :size="11" />
                  <span>修改</span>
                </button>
                <template v-if="confirmingDeleteId === acct.id">
                  <button
                    type="button"
                    class="acct-action-btn is-danger"
                    :disabled="accountsBusy"
                    data-testid="btn-confirm-delete-test-account"
                    @click="handleDeleteAccount(acct)"
                  >
                    确认删除
                  </button>
                  <button
                    type="button"
                    class="acct-action-btn"
                    :disabled="accountsBusy"
                    @click="confirmingDeleteId = null"
                  >
                    取消
                  </button>
                </template>
                <button
                  v-else
                  type="button"
                  class="acct-action-btn is-danger-ghost"
                  :disabled="accountsBusy"
                  data-testid="btn-delete-test-account"
                  @click="confirmingDeleteId = acct.id"
                >
                  <Trash2 :size="11" />
                  <span>删除</span>
                </button>
              </div>
            </div>

            <div class="acct-meta mono">
              <span>字段：{{ acct.identifier_field }}</span>
              <span>密码：{{ acct.has_password ? '已保存' : '未设置' }}</span>
              <span>
                鉴权头：{{ acct.token_header_name }}
                （{{ acct.token_prefix ? `前缀 "${acct.token_prefix}"` : '无前缀' }}）
              </span>
              <span v-if="acct.login_endpoint_key">登录：{{ acct.login_endpoint_key }}</span>
            </div>
            <p v-if="acct.note" class="acct-note">{{ acct.note }}</p>
          </li>
        </ul>
      </div>

      <!-- Tab 2: Basic Runtime Environment -->
      <div v-else class="tab-panel" data-testid="panel-basic-env">
        <div class="env-selector-row">
          <select
            :value="editingEnvId"
            class="select"
            @change="loadForEnvironment(($event.target as HTMLSelectElement).value)"
          >
            <option value="">＋ 新建运行环境</option>
            <option v-for="env in environments" :key="env.id" :value="env.id">
              {{ env.name }}（当前 v{{ env.current_version }} · {{ env.config.origin }}）
            </option>
          </select>
        </div>

        <div class="grid-2">
          <label class="field">
            <span class="field-label">环境名称</span>
            <input v-model="envName" class="input" :disabled="Boolean(editingEnvId)" />
          </label>
          <label class="field">
            <span class="field-label">目标服务基址 (Origin)</span>
            <input v-model="envOrigin" class="input mono" placeholder="http://127.0.0.1:8088" />
          </label>
          <label class="field">
            <span class="field-label">环境变量鉴权注入（可选）</span>
            <select v-model="envAuthKind" class="select">
              <option value="none">不自动注入</option>
              <option value="bearer">Bearer Token (Authorization)</option>
              <option value="header">自定义请求头 (如 token)</option>
              <option value="api_key">API Key 请求头</option>
            </select>
          </label>
          <label v-if="envAuthKind !== 'none'" class="field">
            <span class="field-label">凭据环境变量名（仅变量名）</span>
            <input v-model="envAuthVar" class="input mono" placeholder="CRM_TEST_TOKEN" />
          </label>
          <label v-if="envAuthKind === 'header' || envAuthKind === 'api_key'" class="field">
            <span class="field-label">自定义请求头名称</span>
            <input v-model="envAuthHeader" class="input mono" placeholder="token" />
          </label>
        </div>
        <label class="field">
          <span class="field-label">允许的路径模板（每行一条）</span>
          <textarea v-model="envPathsText" class="textarea mono" rows="5" />
        </label>
      </div>
    </div>

    <template #footer>
      <template v-if="tab === 'env'">
        <button type="button" class="btn btn-ghost" @click="emit('update:open', false)">取消</button>
        <button type="button" class="btn btn-primary" :disabled="saving" @click="saveEnvironment">
          <Loader2 v-if="saving" :size="14" class="spinning" />
          <Save v-else :size="14" />
          <span>保存基础环境</span>
        </button>
      </template>
      <template v-else>
        <button type="button" class="btn btn-ghost" @click="emit('update:open', false)">关闭</button>
      </template>
    </template>
  </AppModal>
</template>

<style scoped>
.env-modal-body {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.tab-panel {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.tab-badge {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  min-width: 17px;
  height: 17px;
  padding: 0 5px;
  margin-left: 5px;
  border-radius: 999px;
  background: var(--accent-soft);
  color: var(--accent);
  font-size: 10.5px;
  font-weight: 700;
}

.grid-2 {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 10px 12px;
}

.acct-toolbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
}

.acct-hint {
  margin: 0;
  flex: 1;
  min-width: 240px;
  font-size: 12px;
  color: var(--text-secondary);
  line-height: 1.5;
}

.acct-form-card {
  display: flex;
  flex-direction: column;
  gap: 10px;
  padding: 12px;
  border: 1.4px solid var(--border-default);
  border-radius: var(--radius-ink-md, 10px);
  background: var(--bg-subtle);
}

.acct-form-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  flex-wrap: wrap;
  font-size: 12.5px;
  color: var(--text-primary);
}

.prefix-presets {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}

.preset-chip {
  padding: 2px 8px;
  border: 1px solid var(--border-subtle);
  border-radius: 999px;
  background: var(--bg-surface);
  color: var(--text-secondary);
  font-size: 11px;
  cursor: pointer;
  transition: border-color 120ms ease, color 120ms ease;
}

.preset-chip:hover {
  border-color: var(--accent);
  color: var(--accent);
}

.acct-active-check {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  font-size: 12px;
  color: var(--text-secondary);
  cursor: pointer;
}

.acct-form-actions {
  display: flex;
  align-items: center;
  gap: 8px;
}

.acct-empty {
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 8px;
  padding: 26px 14px;
  border: 1px dashed var(--border-default);
  border-radius: var(--radius-ink-md, 10px);
  color: var(--text-tertiary);
  font-size: 12.5px;
  text-align: center;
}

.acct-list {
  list-style: none;
  margin: 0;
  padding: 0;
  display: flex;
  flex-direction: column;
  gap: 8px;
  max-height: 360px;
  overflow-y: auto;
}

.acct-card {
  display: flex;
  flex-direction: column;
  gap: 6px;
  padding: 10px 12px;
  border: 1.4px solid var(--border-subtle);
  border-radius: var(--radius-ink-md, 10px);
  background: var(--bg-canvas);
}

.acct-card.is-active {
  border-color: var(--accent);
  background: color-mix(in srgb, var(--accent) 4%, var(--bg-canvas));
}

.acct-card-top {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  flex-wrap: wrap;
}

.acct-identity {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
  min-width: 0;
}

.acct-source-pill {
  display: inline-flex;
  align-items: center;
  gap: 3px;
  padding: 1px 7px;
  border-radius: 999px;
  font-size: 10.5px;
  font-weight: 600;
  background: var(--bg-subtle);
  color: var(--text-secondary);
}

.acct-source-pill[data-source='agent'] {
  background: var(--accent-soft);
  color: var(--accent);
}

.acct-ident-val {
  font-size: 12.5px;
  font-weight: 700;
  color: var(--text-primary);
  word-break: break-all;
}

.acct-tag {
  display: inline-flex;
  align-items: center;
  gap: 3px;
  padding: 1px 7px;
  border-radius: 999px;
  font-size: 10.5px;
  font-weight: 600;
  background: var(--bg-subtle);
  color: var(--text-secondary);
}

.acct-tag.is-active-tag {
  background: var(--action-fill);
  color: var(--text-on-accent);
}

.acct-tag[data-status='valid'],
.acct-tag.is-token-tag {
  background: var(--success-soft);
  color: var(--success);
}

.acct-tag[data-status='invalid'] {
  background: var(--danger-soft);
  color: var(--danger);
}

.acct-actions {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  flex: none;
}

.acct-action-btn {
  display: inline-flex;
  align-items: center;
  gap: 3px;
  padding: 2px 8px;
  border-radius: 999px;
  border: 1px solid var(--border-default);
  background: var(--bg-surface);
  color: var(--text-secondary);
  font-size: 11px;
  font-weight: 600;
  cursor: pointer;
  transition: border-color 120ms ease, color 120ms ease, background 120ms ease;
}

.acct-action-btn:hover:not(:disabled) {
  border-color: var(--accent);
  color: var(--accent);
  background: var(--accent-soft);
}

.acct-action-btn.is-danger-ghost:hover:not(:disabled) {
  border-color: var(--danger);
  color: var(--danger);
  background: var(--danger-soft);
}

.acct-action-btn.is-danger {
  border-color: var(--danger);
  background: var(--danger);
  color: var(--text-inverse);
}

.acct-action-btn:disabled {
  opacity: 0.5;
  cursor: not-allowed;
}

.acct-meta {
  display: flex;
  flex-wrap: wrap;
  gap: 6px 14px;
  font-size: 11px;
  color: var(--text-secondary);
}

.acct-note {
  margin: 0;
  font-size: 11.5px;
  color: var(--text-tertiary);
  line-height: 1.45;
}

.err-box {
  padding: 8px 10px;
  border-radius: var(--radius-md);
  border: 1px solid var(--danger-border);
  background: var(--danger-soft);
  color: var(--danger);
  font-size: 12px;
}

@media (max-width: 640px) {
  .grid-2 {
    grid-template-columns: 1fr;
  }
}
</style>
