<script setup lang="ts">
/**
 * 统一项目导入与目录差异预览弹窗：
 * - 模式 1（openapi）：上传或粘贴 OpenAPI / Swagger JSON/YAML（含一键载入 CRM 示例契约）；
 * - 模式 2（source）：调用本机目录选择器或填写项目路径，执行静态 AST/正则扫描并可选 Agent 补全；
 * - 生效前展示新增、变更、移除、冲突、待核对接口及受影响已绑定用例数，用户确认后生效落盘。
 */
import { computed, ref, watch } from 'vue'
import {
  AlertTriangle,
  CheckCircle2,
  Eye,
  FileCode2,
  FolderOpen,
  Loader2,
  ShieldAlert,
  Sparkles,
  Upload,
} from 'lucide-vue-next'
import AppModal from '@/components/AppModal.vue'
import { describeError } from '@/api/client'
import {
  SAMPLE_CRM_OPENAPI_YAML,
  commitOpenApiImport,
  commitSourceImport,
  pickSourceDirectory,
  previewOpenApiImport,
  previewSourceImport,
  type CatalogImportPreview,
  type ProjectCardOverview,
} from '@/api/workbench'
import { useToastStore } from '@/stores/toasts'

const props = defineProps<{
  open: boolean
  mode: 'openapi' | 'source'
  projects: ProjectCardOverview[]
  fixedProjectId?: string | null
  defaultProjectId?: string | null
}>()

const emit = defineEmits<{
  (event: 'update:open', value: boolean): void
  (event: 'imported', payload: { projectId: string; version: number }): void
}>()

const toasts = useToastStore()

const activeMode = ref<'openapi' | 'source'>(props.mode)
const targetProjectId = ref<string>(props.fixedProjectId ?? props.defaultProjectId ?? '')
const projectName = ref('')
const projectDescription = ref('')
const defaultEnvName = ref('Docker 测试')
const defaultOrigin = ref('http://127.0.0.1:8081')

// OpenAPI inputs
const filename = ref('crm-dual-openapi.json')
const docContent = ref('')
const mergeWithExisting = ref(true)

// Source scan inputs
const sourceDirectory = ref('')
const enrichWithAgent = ref(false)
const pickingDir = ref(false)

// Preview state
const loadingPreview = ref(false)
const committing = ref(false)
const previewError = ref('')
const preview = ref<CatalogImportPreview | null>(null)
const confirmedKeys = ref<Set<string>>(new Set())
const previewFilter = ref<'all' | 'needs_review'>('all')

watch(
  () => [props.open, props.mode, props.fixedProjectId, props.defaultProjectId] as const,
  ([isOpen, nextMode, fixedId, defaultId]) => {
    if (!isOpen) return
    activeMode.value = nextMode
    targetProjectId.value = fixedId ?? defaultId ?? ''
    preview.value = null
    previewError.value = ''
    confirmedKeys.value = new Set()
    previewFilter.value = 'all'
    mergeWithExisting.value = true
    if (nextMode === 'source') {
      defaultEnvName.value = '本地测试环境'
    } else {
      defaultEnvName.value = 'Docker 测试'
    }
  },
)

const isNewProject = computed(() => !targetProjectId.value)

const modalTitle = computed(() =>
  activeMode.value === 'openapi' ? '导入接口文档（OpenAPI / Swagger）' : '从本机项目路径提取接口目录',
)

const modalSubtitle = computed(() =>
  activeMode.value === 'openapi'
    ? '解析方法、路径、参数、请求体与响应定义，导入前可预览全部接口清单'
    : '项目目录仅用于只读读取源码，真正发送测试请求时使用所选运行环境',
)

const filteredPreviewEndpoints = computed(() => {
  if (!preview.value) return []
  return preview.value.endpoints.filter(ep => {
    if (previewFilter.value === 'needs_review') return ep.review_status === 'needs_review'
    return true
  })
})

function toggleConfirmKey(key: string): void {
  const next = new Set(confirmedKeys.value)
  if (next.has(key)) next.delete(key)
  else next.add(key)
  confirmedKeys.value = next
}

function loadSampleCrm(): void {
  filename.value = 'crm-dual-backend.openapi.json'
  docContent.value = SAMPLE_CRM_OPENAPI_YAML
  if (!projectName.value) projectName.value = 'CRM 双后端（Java + Python）'
  if (!projectDescription.value) {
    projectDescription.value = 'CRM Java 后端（8081，9 接口）+ Python RAG 服务（8002，3 接口）完整联调示例'
  }
  defaultOrigin.value = 'http://127.0.0.1:8081'
  preview.value = null
  previewError.value = ''
}

/** 读取本地 OpenAPI/Swagger 文件内容；重置 input.value 确保重复选同一文件仍触发变更事件。 */
function onFileChange(event: Event): void {
  const input = event.target as HTMLInputElement
  const file = input.files?.[0]
  input.value = ''
  if (!file) return
  if (file.size > 2_000_000) {
    previewError.value = '文件过大（上限 2 MB），请精简后重试。'
    return
  }
  filename.value = file.name
  const reader = new FileReader()
  reader.onload = () => {
    docContent.value = String(reader.result ?? '')
    preview.value = null
    previewError.value = ''
  }
  reader.onerror = () => {
    previewError.value = `读取文件失败：${file.name}`
  }
  reader.readAsText(file, 'utf-8')
}

async function onPickDirectory(): Promise<void> {
  pickingDir.value = true
  previewError.value = ''
  try {
    const picked = await pickSourceDirectory()
    if (!picked.cancelled && picked.directory) {
      sourceDirectory.value = picked.directory
      if (isNewProject.value && !projectName.value && picked.suggested_name) {
        projectName.value = picked.suggested_name
      }
      preview.value = null
    }
  } catch (err) {
    previewError.value = describeError(err)
  } finally {
    pickingDir.value = false
  }
}

let previewSeq = 0

/** 发起 OpenAPI 或本机源码目录预览解析；通过递增序号丢弃过期或已关闭弹窗后的迟到响应。 */
async function runPreview(): Promise<void> {
  const seq = ++previewSeq
  previewError.value = ''
  loadingPreview.value = true
  try {
    if (activeMode.value === 'openapi') {
      if (!docContent.value.trim()) {
        previewError.value = '请上传 OpenAPI / Swagger 文件、粘贴文档正文，或点击「载入 CRM 示例契约」。'
        return
      }
      const res = await previewOpenApiImport({
        project_id: targetProjectId.value || null,
        filename: filename.value.trim() || 'openapi.yaml',
        content: docContent.value,
      })
      if (seq !== previewSeq || !props.open) return
      preview.value = res
      if (isNewProject.value && !projectName.value) {
        projectName.value = res.suggested_project_name
      }
      if (res.server_url && !defaultOrigin.value.trim()) defaultOrigin.value = res.server_url
    } else {
      if (!sourceDirectory.value.trim()) {
        previewError.value = '请先通过本机目录选择器选择项目路径，或填写绝对路径。'
        return
      }
      const res = await previewSourceImport({
        project_id: targetProjectId.value || null,
        directory: sourceDirectory.value.trim(),
        enrich_with_agent: enrichWithAgent.value,
      })
      if (seq !== previewSeq || !props.open) return
      preview.value = res
      if (isNewProject.value && !projectName.value) {
        projectName.value = res.suggested_project_name
      }
    }
  } catch (err) {
    if (seq !== previewSeq || !props.open) return
    previewError.value = describeError(err)
  } finally {
    if (seq === previewSeq) {
      loadingPreview.value = false
    }
  }
}

async function confirmCommit(): Promise<void> {
  if (!preview.value) {
    await runPreview()
    return
  }
  if (isNewProject.value && !projectName.value.trim()) {
    previewError.value = '请填写新项目名称。'
    return
  }
  committing.value = true
  previewError.value = ''
  try {
    const result =
      activeMode.value === 'openapi'
        ? await commitOpenApiImport({
            project_id: targetProjectId.value || null,
            project_name: isNewProject.value ? projectName.value.trim() : null,
            project_description: projectDescription.value.trim(),
            filename: filename.value.trim() || 'openapi.yaml',
            content: docContent.value,
            confirmed_endpoint_keys: Array.from(confirmedKeys.value),
            default_origin: defaultOrigin.value.trim() || null,
            default_environment_name: defaultEnvName.value.trim() || 'Docker 测试',
            merge_with_existing: !isNewProject.value && mergeWithExisting.value,
          })
        : await commitSourceImport({
            project_id: targetProjectId.value || null,
            project_name: isNewProject.value ? projectName.value.trim() : null,
            project_description: projectDescription.value.trim(),
            directory: sourceDirectory.value.trim(),
            enrich_with_agent: enrichWithAgent.value,
            confirmed_endpoint_keys: Array.from(confirmedKeys.value),
            default_origin: defaultOrigin.value.trim() || null,
            default_environment_name: defaultEnvName.value.trim() || '本地测试环境',
            merge_with_existing: !isNewProject.value && mergeWithExisting.value,
          })

    toasts.push(
      'success',
      '接口文档已成功导入',
      `共导入 ${result.catalog.endpoint_count} 个接口，正在进入项目工作台。`,
    )
    emit('update:open', false)
    emit('imported', { projectId: result.project.id, version: result.catalog.version })
  } catch (err) {
    previewError.value = describeError(err)
  } finally {
    committing.value = false
  }
}
</script>

<template>
  <AppModal
    :open="open"
    :title="modalTitle"
    :subtitle="modalSubtitle"
    width="860px"
    @update:open="emit('update:open', $event)"
  >
    <div class="import-modal-body">
      <div v-if="!fixedProjectId" class="mode-switch">
        <button
          type="button"
          class="mode-btn"
          :class="{ 'is-active': activeMode === 'openapi' }"
          @click="activeMode = 'openapi'; preview = null"
        >
          <FileCode2 :size="14" />
          <span>导入接口文档（OpenAPI / Swagger）</span>
        </button>
        <button
          type="button"
          class="mode-btn"
          :class="{ 'is-active': activeMode === 'source' }"
          @click="activeMode = 'source'; preview = null"
        >
          <FolderOpen :size="14" />
          <span>从项目路径提取（静态扫描）</span>
        </button>
      </div>

      <!-- Target project dropdown + real import button on its right -->
      <div class="project-import-row" data-testid="project-import-row">
        <label class="field">
          <span class="field-label">归属项目</span>
          <select v-model="targetProjectId" class="select" :disabled="Boolean(fixedProjectId)" @change="preview = null">
            <option value="">＋ 新建项目</option>
            <option v-for="proj in projects" :key="proj.id" :value="proj.id">
              {{ proj.name }}
            </option>
          </select>
        </label>

        <label
          v-if="activeMode === 'openapi'"
          class="btn btn-primary real-import-btn"
          data-testid="btn-choose-doc-file"
        >
          <Upload :size="14" />
          <span>选择 JSON / YAML 文件</span>
          <input type="file" accept=".json,.yaml,.yml" class="sr-file" @change="onFileChange" />
        </label>

        <button
          v-else
          type="button"
          class="btn btn-primary real-import-btn"
          :disabled="pickingDir"
          data-testid="btn-pick-source-dir"
          @click="onPickDirectory"
        >
          <Loader2 v-if="pickingDir" :size="14" class="spinning" />
          <FolderOpen v-else :size="14" />
          <span>选择本机目录</span>
        </button>
      </div>

      <!-- Additional new-project fields -->
      <div v-if="isNewProject" class="form-grid">
        <label class="field">
          <span class="field-label">项目名称 *</span>
          <input v-model="projectName" class="input" placeholder="例如：CRM 客户管理系统" />
        </label>

        <label class="field">
          <span class="field-label">默认运行环境名称</span>
          <input v-model="defaultEnvName" class="input" placeholder="例如：Docker 测试" />
        </label>

        <label class="field">
          <span class="field-label">默认目标服务基址（发请求时使用）</span>
          <input v-model="defaultOrigin" class="input mono" placeholder="http://127.0.0.1:8088" />
        </label>

        <label class="field">
          <span class="field-label">项目说明</span>
          <input v-model="projectDescription" class="input" placeholder="简述被测服务业务范围（选填）" />
        </label>
      </div>

      <label v-else class="check-row" data-testid="merge-existing-row">
        <input
          v-model="mergeWithExisting"
          type="checkbox"
          class="switch"
          data-testid="chk-merge-existing"
        />
        <span>保留已上传文档的接口与目标 URL（多文档累加合并到当前项目）</span>
      </label>

      <!-- OpenAPI Input Section -->
      <div v-if="activeMode === 'openapi'" class="source-section">
        <div class="source-bar">
          <span class="hint mono">{{ filename }}</span>
          <div class="sample-mini-group" data-testid="sample-mini-group">
            <span class="sample-mini-label">快捷示例：</span>
            <button
              type="button"
              class="sample-mini-btn"
              data-testid="btn-sample-crm"
              @click="loadSampleCrm"
            >
              <Sparkles :size="11" />
              <span>载入 CRM 双后端完整示例（Java + Python）</span>
            </button>
          </div>
        </div>
        <textarea
          v-model="docContent"
          class="textarea mono"
          rows="7"
          placeholder="粘贴 OpenAPI 3.0 / Swagger 2.0 JSON 或 YAML 内容，或点击上方「选择 JSON / YAML 文件」导入..."
          @input="preview = null"
        />
      </div>

      <!-- Source Directory Input Section -->
      <div v-else class="source-section">
        <input
          v-model="sourceDirectory"
          class="input mono"
          placeholder="例如：D:\Projects\my-crm-service（只读扫描，不修改源码）"
          @input="preview = null"
        />
        <label class="check-row">
          <input v-model="enrichWithAgent" type="checkbox" class="switch" />
          <span>同时使用已配置的 Agent 模型补充参数与业务含义（未配置大模型时自动使用静态路由候选）</span>
        </label>
      </div>

      <div class="preview-action-row">
        <button
          type="button"
          class="btn"
          :disabled="loadingPreview"
          data-testid="btn-preview-import"
          @click="runPreview"
        >
          <Loader2 v-if="loadingPreview" :size="14" class="spinning" />
          <Eye v-else :size="14" />
          <span>{{ loadingPreview ? '正在解析接口文档...' : '预览接口清单' }}</span>
        </button>
        <span class="hint">预览不会写入数据库，确认无误后再点击右下角导入。</span>
      </div>

      <div v-if="previewError" class="alert-box alert-danger">
        <AlertTriangle :size="15" />
        <span>{{ previewError }}</span>
      </div>

      <!-- Catalog Preview Panel -->
      <div v-if="preview" class="preview-panel">
        <div class="preview-summary">
          <span class="tag tag-accent mono">接口总数 {{ preview.endpoint_count }}</span>
          <span v-if="preview.discovered_services?.length" class="tag mono">
            服务数 {{ preview.discovered_services.length }}
          </span>
          <span v-if="preview.pending_review_count" class="tag tag-warning mono">
            待核对 {{ preview.pending_review_count }}
          </span>
        </div>

        <div v-if="preview.security_findings.length" class="security-preview">
          <div class="sec-head">
            <ShieldAlert :size="13" />
            <span>源码静态安全防护线索</span>
          </div>
          <div class="sec-tags">
            <span
              v-for="item in preview.security_findings.slice(0, 6)"
              :key="`${item.rule_id}-${item.line ?? 0}`"
              class="tag"
              :class="item.status === 'verified' ? 'tag-success' : item.status === 'failed' ? 'tag-danger' : 'tag-warning'"
              :title="item.detail"
            >
              {{ item.rule_name }} · {{ item.status }}
            </span>
          </div>
        </div>

        <div v-if="preview.pending_review_count > 0" class="filter-pills">
          <button
            v-for="tab in ([
              ['all', `全部 (${preview.endpoint_count})`],
              ['needs_review', `待核对 (${preview.pending_review_count})`],
            ] as const)"
            :key="tab[0]"
            type="button"
            class="pill-btn"
            :class="{ 'is-active': previewFilter === tab[0] }"
            @click="previewFilter = tab[0]"
          >
            {{ tab[1] }}
          </button>
        </div>

        <div class="preview-table-wrap scroll-y">
          <table class="table">
            <thead>
              <tr>
                <th>方法</th>
                <th>路径与分组</th>
                <th>状态</th>
                <th>核对</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="ep in filteredPreviewEndpoints" :key="ep.key">
                <td>
                  <span class="method" :class="`method-${ep.method.toLowerCase()}`">{{ ep.method }}</span>
                </td>
                <td>
                  <div class="mono ep-path">{{ ep.path }}</div>
                  <div class="hint">{{ ep.service_name || ep.tag }} · {{ ep.summary || '未填写摘要' }}</div>
                  <div v-if="ep.warnings.length" class="ep-warn">{{ ep.warnings[0] }}</div>
                </td>
                <td>
                  <div class="badge-stack">
                    <span
                      class="tag"
                      :class="ep.review_status === 'confirmed' || confirmedKeys.has(ep.key) ? 'tag-success' : 'tag-warning'"
                    >
                      {{ ep.review_status === 'confirmed' || confirmedKeys.has(ep.key) ? '已确认' : '待核对' }}
                    </span>
                  </div>
                </td>
                <td>
                  <button
                    v-if="ep.review_status === 'needs_review'"
                    type="button"
                    class="btn btn-sm btn-ghost"
                    @click="toggleConfirmKey(ep.key)"
                  >
                    <CheckCircle2 :size="13" />
                    <span>{{ confirmedKeys.has(ep.key) ? '撤销确认' : '标记已核对' }}</span>
                  </button>
                  <span v-else class="hint">—</span>
                </td>
              </tr>
            </tbody>
          </table>
        </div>
      </div>
    </div>

    <template #footer>
      <button type="button" class="btn btn-ghost" @click="emit('update:open', false)">取消</button>
      <button
        type="button"
        class="btn btn-primary"
        :disabled="committing || loadingPreview"
        data-testid="btn-commit-import"
        @click="confirmCommit"
      >
        <Loader2 v-if="committing" :size="14" class="spinning" />
        <span>{{ preview ? '确认导入并进入工作台' : '下一步：预览接口' }}</span>
      </button>
    </template>
  </AppModal>
</template>

<style scoped>
.import-modal-body {
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.mode-switch {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 8px;
}

.mode-btn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 7px;
  height: 36px;
  border-style: solid;
  border-width: var(--ink-border-thin);
  border-color: var(--border-subtle);
  border-radius: var(--radius-ink-md);
  background: var(--bg-rail);
  color: var(--text-secondary);
  font-size: 12.5px;
  font-weight: 600;
}

.mode-btn.is-active {
  border-color: var(--ink-stroke);
  background: var(--action-fill);
  color: var(--text-on-accent);
  font-weight: 700;
}

.project-import-row {
  display: grid;
  grid-template-columns: minmax(0, 1fr) auto;
  align-items: end;
  gap: 12px;
}

.real-import-btn {
  height: 36px;
  padding: 0 14px;
  font-size: 13px;
  font-weight: 700;
  white-space: nowrap;
  cursor: pointer;
}

.form-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 10px 12px;
}

.source-section {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.source-bar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 8px;
}

.sample-mini-group {
  display: inline-flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px;
}

.sample-mini-label {
  font-size: 11px;
  color: var(--text-tertiary);
}

.sample-mini-btn {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  height: 22px;
  padding: 0 8px;
  border: 1px solid var(--border-subtle);
  border-radius: 999px;
  background: transparent;
  color: var(--text-secondary);
  font-size: 11px;
  font-weight: 500;
  line-height: 1;
  cursor: pointer;
  transition: border-color var(--motion-fast, 140ms) ease, color var(--motion-fast, 140ms) ease, background var(--motion-fast, 140ms) ease;
}

.sample-mini-btn:hover {
  border-color: var(--accent);
  color: var(--accent);
  background: var(--accent-soft);
}

.sr-file {
  display: none;
}

.check-row {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  font-size: 12px;
  color: var(--text-secondary);
}

.preview-action-row {
  display: flex;
  align-items: center;
  gap: 12px;
  flex-wrap: wrap;
}

.alert-box {
  display: flex;
  align-items: flex-start;
  gap: 8px;
  padding: 9px 12px;
  border-radius: var(--radius-md);
  font-size: 12px;
  line-height: 1.5;
}

.alert-danger {
  border: 1px solid var(--danger-border);
  background: var(--danger-soft);
  color: var(--danger);
}

.preview-panel {
  display: flex;
  flex-direction: column;
  gap: 10px;
  padding: 12px;
  border: 1px solid var(--border-default);
  border-radius: var(--radius-lg);
  background: var(--bg-rail);
}

.preview-summary {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}

.security-preview {
  display: flex;
  flex-direction: column;
  gap: 6px;
  padding: 8px 10px;
  border-radius: var(--radius-md);
  border: 1px solid var(--border-subtle);
  background: var(--bg-surface);
}

.sec-head {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  font-size: 11.5px;
  font-weight: 600;
  color: var(--text-secondary);
}

.sec-tags {
  display: flex;
  flex-wrap: wrap;
  gap: 5px;
}

.filter-pills {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}

.pill-btn {
  padding: 4px 10px;
  border: 1px solid var(--border-subtle);
  border-radius: 999px;
  background: var(--bg-surface);
  color: var(--text-secondary);
  font-size: 11.5px;
}

.pill-btn.is-active {
  border-color: var(--accent);
  background: var(--accent-soft);
  color: var(--accent);
  font-weight: 600;
}

.preview-table-wrap {
  max-height: 240px;
  border: 1px solid var(--border-subtle);
  border-radius: var(--radius-md);
  background: var(--bg-surface);
}

.ep-path {
  font-size: 12px;
  color: var(--text-primary);
}

.ep-warn {
  margin-top: 2px;
  font-size: 11px;
  color: var(--warning);
}

.badge-stack {
  display: flex;
  flex-wrap: wrap;
  gap: 4px;
}
</style>
