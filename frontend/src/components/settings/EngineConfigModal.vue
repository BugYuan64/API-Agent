<script setup lang="ts">
/** 引擎配置弹窗：按选中引擎分别展示 postmanmcp 接入信息或本地原生引擎断言能力。 */

import { computed } from 'vue'
import { Server, Terminal, Wrench } from 'lucide-vue-next'
import AppModal from '@/components/AppModal.vue'
import CopyButton from '@/components/CopyButton.vue'
import { engineMeta } from '@/lib/engines'

const props = defineProps<{
  open: boolean
  engineId: string
  engineVersion: string
}>()

const emit = defineEmits<{
  'update:open': [value: boolean]
  save: []
  cancel: []
}>()

/** 按弹窗所选 ID 读取引擎显示名；未知 ID 使用共享元信息回退。 */
const engineName = computed(() => engineMeta(props.engineId).name)

/** 生成本地 MCP 接入配置示例供复制；只输出非秘密模板，不安装、连接或修改服务配置。 */
const mcpConfigJson = computed(() => {
  return JSON.stringify(
    {
      mcpServers: {
        postmanmcp: {
          command: 'uv',
          args: ['run', '--project', 'backend', '--locked', 'api-agent-mcp'],
          env: {
            TARGET_ALLOWED_ORIGINS: '["http://127.0.0.1:8080"]',
            OMIT_RESPONSE_PAYLOAD: 'false',
          },
        },
      },
    },
    null,
    2,
  )
})
</script>

<template>
  <!-- 引擎配置弹窗：点击任意引擎右上角的齿轮打开 -->
  <AppModal
    :open="open"
    :title="`${engineName}配置`"
    :subtitle="
      engineId === 'postman'
        ? 'MCP 服务元信息、受控工具清单与外部客户端接入配置。保存按钮已预留，暂不写入后端配置。'
        : '本地原生引擎的运行方式与断言能力。该引擎无外部服务，保存按钮已预留。'
    "
    confirm-text="保存"
    @update:open="emit('update:open', $event)"
    @confirm="emit('save')"
    @cancel="emit('cancel')"
  >
    <div class="modal-engine">
      <!-- 按引擎分别渲染：弹窗展示的是「该引擎自己的」服务详情，
           而不是把 postmanmcp 的内容套给所有引擎。 -->
      <div v-if="engineId === 'postman'" class="mcp-server-box">
        <div class="server-box-header">
          <div class="server-box-title">
            <Terminal :size="15" class="server-icon" />
            <span class="server-name">postmanmcp 服务详情</span>
            <span class="server-badge">系统内置</span>
          </div>
          <span class="server-transport">协议：stdio (标准输入输出)</span>
        </div>

        <div class="mcp-meta-grid">
          <div class="mcp-meta-item">
            <span class="meta-label">服务标识 (ID)</span>
            <span class="meta-val mono">postmanmcp</span>
          </div>
          <div class="mcp-meta-item">
            <span class="meta-label">通信传输</span>
            <span class="meta-val">stdio (子进程标准输入输出)</span>
          </div>
          <div class="mcp-meta-item">
            <span class="meta-label">启动命令 (Command)</span>
            <span class="meta-val mono">uv run --project backend --locked api-agent-mcp</span>
          </div>
          <div class="mcp-meta-item">
            <span class="meta-label">执行基座</span>
            <span class="meta-val">受控原生 Postman CLI (Newman v2.1 报告)</span>
          </div>
        </div>

        <div class="mcp-tools-section">
          <div class="tools-section-title">
            <Wrench :size="13" />
            <span>受控工具清单 (Tools - 严格纯数据契约，无任意代码/文件/Shell 执行)</span>
          </div>
          <div class="mcp-tools-grid">
            <div class="tool-card">
              <div class="tool-card-head">
                <code class="tool-name">postman_status</code>
                <span class="tool-tag tag-read">只读探活</span>
              </div>
              <div class="tool-desc">
                探测原生 Postman CLI 在本地的可用性及版本号（零网络请求、安全探测）。
              </div>
            </div>

            <div class="tool-card">
              <div class="tool-card-head">
                <code class="tool-name">validate_plan</code>
                <span class="tool-tag tag-validate">结构校验</span>
              </div>
              <div class="tool-desc">
                离线校验 v1 ExecutionPlan 结构自洽性与目标白名单策略（零网络开销）。
              </div>
            </div>

            <div class="tool-card">
              <div class="tool-card-head">
                <code class="tool-name">run_plan</code>
                <span class="tool-tag tag-exec">受控执行</span>
              </div>
              <div class="tool-desc">
                在临时隔离沙箱中驱动 Postman CLI 执行 API 计划，产出确定性断言差异报告。
              </div>
            </div>
          </div>
        </div>

        <div class="config-snippet">
          <div class="snippet-header">
            <span class="snippet-title">外部客户端接入配置 (Claude Desktop / Cursor / Cline)</span>
            <CopyButton :text="mcpConfigJson" label="复制配置" copied-label="已复制" />
          </div>
          <pre class="snippet-code"><code>{{ mcpConfigJson }}</code></pre>
        </div>
      </div>

      <!-- 本地原生引擎：没有外部服务，展示它自己的内建能力。 -->
      <div v-else class="mcp-server-box">
        <div class="server-box-header">
          <div class="server-box-title">
            <Server :size="15" class="server-icon" />
            <span class="server-name">本地原生引擎详情</span>
            <span class="server-badge">系统内置</span>
          </div>
          <span class="server-transport">协议：进程内执行（无外部进程）</span>
        </div>

        <div class="mcp-meta-grid">
          <div class="mcp-meta-item">
            <span class="meta-label">引擎标识 (ID)</span>
            <span class="meta-val mono">native</span>
          </div>
          <div class="mcp-meta-item">
            <span class="meta-label">运行方式</span>
            <span class="meta-val">进程内 httpx，不启动子进程</span>
          </div>
          <div class="mcp-meta-item">
            <span class="meta-label">当前版本</span>
            <span class="meta-val mono">{{ engineVersion || '—' }}</span>
          </div>
          <div class="mcp-meta-item">
            <span class="meta-label">外部依赖</span>
            <span class="meta-val">无（纯 Python，跨平台）</span>
          </div>
        </div>

        <div class="mcp-tools-section">
          <div class="tools-section-title">
            <Wrench :size="13" />
            <span>引擎能力（5 类受控断言，与 Postman CLI 引擎判定一致）</span>
          </div>
          <div class="mcp-tools-grid">
            <div class="tool-card">
              <div class="tool-card-head">
                <code class="tool-name">status</code>
                <span class="tool-tag tag-read">状态码</span>
              </div>
              <div class="tool-desc">比对 HTTP 状态码是否等于期望值。</div>
            </div>
            <div class="tool-card">
              <div class="tool-card-head">
                <code class="tool-name">json_equals</code>
                <span class="tool-tag tag-validate">值相等</span>
              </div>
              <div class="tool-desc">按 JSON Pointer 取值并做类型严格的深比较。</div>
            </div>
            <div class="tool-card">
              <div class="tool-card-head">
                <code class="tool-name">json_exists</code>
                <span class="tool-tag tag-read">字段存在</span>
              </div>
              <div class="tool-desc">按 JSON Pointer 检查目标路径是否存在。</div>
            </div>
            <div class="tool-card">
              <div class="tool-card-head">
                <code class="tool-name">content_type</code>
                <span class="tool-tag tag-exec">响应类型</span>
              </div>
              <div class="tool-desc">校验 Content-Type 是否为 application/json。</div>
            </div>
            <div class="tool-card">
              <div class="tool-card-head">
                <code class="tool-name">response_time</code>
                <span class="tool-tag tag-validate">耗时上限</span>
              </div>
              <div class="tool-desc">校验单次请求耗时不超过设定的毫秒阈值。</div>
            </div>
          </div>
        </div>

        <div class="config-snippet">
          <div class="snippet-header">
            <span class="snippet-title">说明</span>
          </div>
          <pre class="snippet-code"><code>本地原生引擎在 API-Agent 进程内直接发包，无服务端配置项。若需要沙箱隔离与外部报告，
请切换到 Postman CLI 引擎并配置其 MCP 服务。</code></pre>
        </div>
      </div>
    </div>
  </AppModal>
</template>

<style scoped>
/* 弹窗内的引擎详情：外层已是模态卡片，这里不再套第二层圆角边框。 */
.modal-engine .mcp-server-box {
  border: 0;
  background: transparent;
  padding: 0;
}

.mcp-server-box {
  display: flex;
  flex-direction: column;
  gap: 16px;
  padding: 16px;
  border-radius: var(--radius-md);
  border: 1px solid var(--border-subtle);
  background: var(--bg-canvas);
}

.server-box-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 10px;
  padding-bottom: 12px;
  border-bottom: 1px solid var(--border-subtle);
}

.server-box-title {
  display: flex;
  align-items: center;
  gap: 8px;
}

.server-icon {
  color: var(--accent);
}

.server-name {
  font-size: 13px;
  font-weight: 650;
  color: var(--text-primary);
}

.server-badge {
  font-size: 10px;
  padding: 1px 6px;
  border-radius: 99px;
  background: var(--accent-soft);
  color: var(--accent);
  font-weight: 550;
}

.server-transport {
  font-size: 11px;
  color: var(--text-tertiary);
  font-family: var(--font-mono);
}

.mcp-meta-grid {
  display: grid;
  grid-template-columns: repeat(2, 1fr);
  gap: 10px 16px;
  padding: 12px;
  background: var(--bg-surface);
  border: 1px solid var(--border-subtle);
  border-radius: var(--radius-sm);
}

.mcp-meta-item {
  display: flex;
  flex-direction: column;
  gap: 3px;
}

.meta-label {
  font-size: 11px;
  color: var(--text-tertiary);
}

.meta-val {
  font-size: 12px;
  font-weight: 500;
  color: var(--text-primary);
}

.mcp-tools-section {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.tools-section-title {
  display: flex;
  align-items: center;
  gap: 6px;
  font-size: 11.5px;
  font-weight: 600;
  color: var(--text-secondary);
}

.mcp-tools-grid {
  display: grid;
  grid-template-columns: repeat(3, 1fr);
  gap: 10px;
}

.tool-card {
  display: flex;
  flex-direction: column;
  gap: 6px;
  padding: 10px 12px;
  background: var(--bg-surface);
  border: 1px solid var(--border-subtle);
  border-radius: var(--radius-sm);
}

.tool-card-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 6px;
}

.tool-name {
  font-size: 11.5px;
  font-weight: 600;
  color: var(--accent);
}

.tool-tag {
  font-size: 9.5px;
  padding: 1px 5px;
  border-radius: 4px;
  font-weight: 500;
}

.tag-read {
  background: var(--bg-subtle);
  color: var(--text-secondary);
}

.tag-validate {
  background: var(--info-soft);
  color: var(--info);
}

.tag-exec {
  background: var(--success-soft);
  color: var(--success);
}

.tool-desc {
  font-size: 11px;
  color: var(--text-secondary);
  line-height: 1.5;
}

.config-snippet {
  display: flex;
  flex-direction: column;
  border: 1px solid var(--border-subtle);
  border-radius: var(--radius-sm);
  background: var(--bg-surface);
  overflow: hidden;
}

.snippet-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 6px 12px;
  background: var(--bg-subtle);
  border-bottom: 1px solid var(--border-subtle);
}

.snippet-title {
  font-size: 11px;
  font-weight: 550;
  color: var(--text-secondary);
}

.snippet-code {
  margin: 0;
  padding: 12px;
  font-size: 11.5px;
  font-family: var(--font-mono);
  color: var(--text-primary);
  background: var(--bg-sunken);
  overflow-x: auto;
  line-height: 1.5;
}

@media (max-width: 720px) {
  .mcp-meta-grid,
  .mcp-tools-grid {
    grid-template-columns: 1fr;
  }
}
</style>
