<script setup lang="ts">
/** 大模型测试结果顶栏横幅与概览统计条：展示只读回放横幅、历史摘要横幅、模型发现状态与 5 项核心指标。 */

import { CheckCircle2, Lock, RotateCcw, XCircle } from 'lucide-vue-next'
import type { ModelDiscoverResult, ModelTestRunDetail } from '@/api/types'
import {
  capabilityTone,
  PROTOCOL_LABELS,
  runStatusMeta,
  type ModelTestingStats,
} from '@/lib/modelTesting'
import type { ModelTestingReadonlyReplay } from '@/stores/modelTestingWorkbench'

defineProps<{
  isReadOnlyReplay: boolean
  readonlyReplay: ModelTestingReadonlyReplay | null
  currentRun: ModelTestRunDetail | null
  liveRunning: boolean
  discoverMeta: Omit<ModelDiscoverResult, 'models'> | null
  stats: ModelTestingStats
}>()

const emit = defineEmits<{
  retest: []
}>()
</script>

<template>
  <!-- 子用例只读回放锁定横幅 -->
  <div v-if="isReadOnlyReplay && readonlyReplay" class="replay-banner" role="status">
    <div class="replay-banner-main">
      <span class="badge badge-info">
        <Lock :size="11" aria-hidden="true" />
        只读回放
      </span>
      <strong class="replay-title">{{ readonlyReplay.label }}</strong>
      <span class="badge badge-neutral mono">R{{ readonlyReplay.round }}</span>
      <span class="badge badge-neutral mono">{{ readonlyReplay.modelId }}</span>
      <span class="badge" :class="`badge-${capabilityTone(readonlyReplay.status)}`">
        {{ readonlyReplay.status }}
      </span>
    </div>
    <button type="button" class="btn btn-sm btn-accent" @click="emit('retest')">
      <RotateCcw :size="12" aria-hidden="true" />
      再次测试
    </button>
  </div>

  <!-- 已结束历史运行摘要横幅 -->
  <div v-else-if="currentRun && !liveRunning" class="run-summary-banner">
    <div class="replay-banner-main">
      <span class="badge" :class="`badge-${runStatusMeta(currentRun.status).tone}`">
        {{ runStatusMeta(currentRun.status).label }}
      </span>
      <span v-if="currentRun.badge || currentRun.source === 'ai'" class="badge badge-info">
        {{ currentRun.badge || 'AI 测试' }}
      </span>
      <strong class="replay-title">{{ currentRun.title || currentRun.base_url }}</strong>
      <span v-if="currentRun.total_rounds > 1" class="badge badge-neutral">
        {{ currentRun.completed_rounds }} / {{ currentRun.total_rounds }} 轮
      </span>
      <span v-if="currentRun.summary_text" class="hint">{{ currentRun.summary_text }}</span>
    </div>
    <button type="button" class="btn btn-sm" @click="emit('retest')">
      <RotateCcw :size="12" aria-hidden="true" />
      再次测试
    </button>
  </div>

  <div
    v-if="discoverMeta"
    class="discover-banner"
    :class="discoverMeta.ok ? 'banner-ok' : 'banner-err'"
  >
    <CheckCircle2 v-if="discoverMeta.ok" :size="15" />
    <XCircle v-else :size="15" />
    <span class="banner-msg">{{ discoverMeta.message }}</span>
    <span v-if="discoverMeta.protocol" class="banner-meta">{{ PROTOCOL_LABELS[discoverMeta.protocol] }}</span>
    <span v-if="discoverMeta.http_status" class="banner-meta">HTTP {{ discoverMeta.http_status }}</span>
    <span class="banner-meta">{{ Math.round(discoverMeta.latency_ms) }} ms</span>
  </div>

  <!-- 概览统计条 -->
  <section class="stats-row">
    <div class="stat-card">
      <span class="stat-label">已拉取模型</span>
      <strong class="stat-value">{{ stats.total }}</strong>
    </div>
    <div class="stat-card stat-card-success">
      <span class="stat-label">实测可用</span>
      <strong class="stat-value">{{ stats.available }}</strong>
    </div>
    <div class="stat-card stat-card-danger">
      <span class="stat-label">不可用 / 错误</span>
      <strong class="stat-value">{{ stats.unavailable }}</strong>
    </div>
    <div class="stat-card stat-card-accent">
      <span class="stat-label">支持工具调用</span>
      <strong class="stat-value">{{ stats.toolSupported }}</strong>
    </div>
    <div class="stat-card stat-card-info">
      <span class="stat-label">含多模态输入</span>
      <strong class="stat-value">{{ stats.multimodal }}</strong>
    </div>
  </section>
</template>

<style scoped>
@import './modelTestingShared.css';

.replay-banner,
.run-summary-banner {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  flex-wrap: wrap;
  padding: 9px 12px;
  border-radius: var(--radius-md);
  border: 1px solid var(--info-border);
  background: var(--info-soft);
  flex: none;
}

.run-summary-banner {
  border-color: var(--border-subtle);
  background: var(--bg-subtle);
}

.replay-banner-main {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
  min-width: 0;
}

.replay-title {
  font-size: 12.5px;
  color: var(--text-primary);
}

.discover-banner {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 8px 12px;
  border-radius: var(--radius-md);
  font-size: 12px;
  border: 1px solid transparent;
  flex: none;
}

.banner-ok {
  background: var(--success-soft);
  border-color: var(--success-border);
  color: var(--success);
}

.banner-err {
  background: var(--danger-soft);
  border-color: var(--danger-border);
  color: var(--danger);
}

.banner-msg {
  font-weight: 500;
  flex: 1;
}

.banner-meta {
  font-family: var(--font-mono);
  font-size: 11px;
  opacity: 0.9;
}

/* 统计条 */
.stats-row {
  display: grid;
  grid-template-columns: repeat(5, minmax(0, 1fr));
  gap: 10px;
  flex: none;
}

.stat-card {
  background: var(--bg-surface);
  border: 1px solid var(--border-subtle);
  border-left: 3px solid var(--border-strong);
  border-radius: var(--radius-md);
  padding: 10px 12px;
  display: flex;
  flex-direction: column;
  gap: 3px;
}

.stat-card-success { border-left-color: var(--success); }
.stat-card-danger { border-left-color: var(--danger); }
.stat-card-accent { border-left-color: var(--accent); }
.stat-card-info { border-left-color: var(--info); }

.stat-label {
  font-size: 11px;
  color: var(--text-tertiary);
}

.stat-value {
  font-size: 18px;
  font-weight: 700;
  font-family: var(--font-mono);
  color: var(--text-primary);
}

@media (max-width: 1180px) {
  .stats-row { grid-template-columns: repeat(3, minmax(0, 1fr)); }
}
</style>
