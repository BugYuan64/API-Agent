<script setup lang="ts">
/** 系统设置页：编排工作台偏好、外观配色、大模型服务配置、向量知识库、测试执行引擎与本地会话卡片。 */

import {
  LogOut,
  RotateCw,
  Settings as SettingsIcon,
  Settings2,
  Sparkles,
} from 'lucide-vue-next'
import KnowledgeBaseSettings from '@/components/KnowledgeBaseSettings.vue'
import TestSettingsFields from '@/components/TestSettingsFields.vue'
import ThemePaletteSettings from '@/components/ThemePaletteSettings.vue'
import BounceText from '@/components/BounceText.vue'
import EngineSettingsCard from '@/components/settings/EngineSettingsCard.vue'
import LlmSettingsCard from '@/components/settings/LlmSettingsCard.vue'
import { describeError } from '@/api/client'
import { COPY } from '@/lib/copy'
import { resetWorkbench } from '@/lib/workbenchReset'
import { useToastStore } from '@/stores/toasts'
import { vMagnetic, vSpotlight } from '@/directives/pointerEffects'

/** 退出登录：当前仅做交互响应与视觉反馈，不做具体账号注销或跳转 */
function handleLogout() {
  useToastStore().push(
    'info',
    '已退出当前工作会话',
    '当前系统运行在本地单机模式，无远程账号状态。',
  )
}

/** 只重置浏览器内的工作台偏好，重新加载后统一读取默认值。 */
async function resetLocalPreferences() {
  if (!window.confirm(COPY.workbenchReset.confirm)) return
  try {
    await resetWorkbench(window.localStorage, window.caches)
    window.location.reload()
  } catch (error) {
    useToastStore().push('danger', COPY.workbenchReset.failed, describeError(error))
  }
}
</script>

<template>
  <div class="settings-page scroll-y">
    <div class="settings-container">
      <div class="page-head">
        <div class="head-icon">
          <SettingsIcon :size="20" />
        </div>
        <div>
          <h1 class="page-title"><BounceText text="系统设置" :base-delay="90" :step-ms="34" /></h1>
          <p class="page-desc">
            配置 OpenAI 兼容的大模型服务，选择测试执行引擎，并管理内置 MCP 工具服务与本地工作台状态。
          </p>
        </div>
      </div>

      <!-- 工作台设置 -->
      <section v-spotlight class="card" aria-labelledby="test-workbench-settings">
        <div class="card-header">
          <div class="card-title-group">
            <div>
              <h2 id="test-workbench-settings" class="card-title">工作台设置</h2>
              <p class="card-sub">与测试页共用配置，修改后自动保存在当前浏览器。</p>
            </div>
          </div>
          <button v-magnetic type="button" class="btn btn-ghost btn-sm" @click="resetLocalPreferences">
            <RotateCw :size="14" />{{ COPY.workbenchReset.action }}
          </button>
        </div>
        <div class="card-body workbench-settings">
          <fieldset><legend>接口测试</legend><TestSettingsFields group="console" /></fieldset>
          <fieldset><legend>长连接测试</legend><TestSettingsFields group="websocket" /></fieldset>
          <fieldset><legend>智能测试</legend><TestSettingsFields group="task" /></fieldset>
        </div>
      </section>

      <!-- 外观与配色 -->
      <section v-spotlight class="card" aria-labelledby="appearance-settings-title">
        <div class="card-header">
          <div class="card-title-group">
            <Settings2 :size="17" class="accent-icon" />
            <div>
              <h2 id="appearance-settings-title" class="card-title">外观、配色与鼠标动效</h2>
              <p class="card-sub">选择精选主题预设、精细调整亮暗配色，并自由开关阻尼光标与指针交互动效。</p>
            </div>
          </div>
        </div>
        <div class="card-body"><ThemePaletteSettings /></div>
      </section>

      <!-- 大模型服务配置 -->
      <LlmSettingsCard />

      <!-- 向量知识库准备与构建 -->
      <section v-spotlight class="card" aria-labelledby="kb-card-title">
        <div class="card-header">
          <div class="card-title-group">
            <Sparkles :size="17" class="accent-icon" />
            <div>
              <h2 id="kb-card-title" class="card-title">AI 助手小Y 向量知识库</h2>
              <p class="card-sub">
                覆盖 API-Agent 全部功能与使用方法的知识库，配置向量模型后可一键构建向量索引。
              </p>
            </div>
          </div>
        </div>
        <div class="card-body"><KnowledgeBaseSettings /></div>
      </section>

      <!-- 测试执行引擎与详情弹窗 -->
      <EngineSettingsCard />

      <!-- 账户与会话操作 -->
      <section v-spotlight class="card">
        <div class="card-header">
          <div class="card-title-group">
            <LogOut :size="17" class="danger-icon" />
            <div>
              <h2 class="card-title">会话与操作</h2>
              <p class="card-sub">
                管理当前本地客户端的会话状态。
              </p>
            </div>
          </div>
        </div>
        <div class="card-body">
          <div class="session-info-row">
            <div>
              <div class="session-label">当前运行环境</div>
              <div class="session-desc">API-Agent 单进程本地工作台（无需外部身份认证）</div>
            </div>
            <button
              v-magnetic
              type="button"
              class="btn btn-danger"
              @click="handleLogout"
            >
              <LogOut :size="14" />
              <span>退出登录</span>
            </button>
          </div>
        </div>
      </section>
    </div>
  </div>
</template>

<style scoped>
@import '../components/settings/settingsCard.css';

/* 设置页是长表单，必须能纵向滚动。
   此前用 `display:flex` + `height:100%`，内部内容会超出容器却不让外层滚动
   （scrollHeight 恒等于 clientHeight），导致下半部分内容不可见、按钮点不到。 */
.settings-page {
  padding: 24px 20px 64px;
  min-height: 100%;
  box-sizing: border-box;
}

.workbench-settings { display: grid; gap: 12px; }
.workbench-settings fieldset { margin: 0; min-width: 0; padding: 8px 12px 12px; border: 1px solid var(--border-subtle); border-radius: var(--radius-md); }
.workbench-settings legend { padding-inline: 4px; font-weight: 600; }

.settings-container {
  width: 100%;
  max-width: 820px;
  margin: 0 auto;
  display: flex;
  flex-direction: column;
  gap: 20px;
}

.page-head {
  display: flex;
  align-items: flex-start;
  gap: 12px;
  margin-bottom: 4px;
}

.head-icon {
  display: grid;
  place-items: center;
  width: 36px;
  height: 36px;
  border-radius: var(--radius-md);
  background: var(--control-gradient);
  border: 1px solid var(--border-default);
  color: var(--text-primary);
  flex: none;
}

.page-title {
  margin: 0;
  font-size: 17px;
  font-weight: 650;
  letter-spacing: -0.015em;
  color: var(--text-primary);
}

.page-desc {
  margin: 4px 0 0;
  font-size: 12px;
  color: var(--text-tertiary);
  line-height: 1.6;
}

/* 退出登录行 */
.session-info-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
}

.session-label {
  font-size: 13px;
  font-weight: 600;
  color: var(--text-primary);
}

.session-desc {
  font-size: 11.5px;
  color: var(--text-tertiary);
  margin-top: 2px;
}
</style>
