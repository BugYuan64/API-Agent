<script setup lang="ts">
/** 大模型测试结果顶栏横幅与概览统计条：展示只读回放横幅、历史摘要横幅、模型发现状态与 5 项核心指标。 */

import { CheckCircle2, Lock, RotateCcw, XCircle } from 'lucide-vue-next'
import type { ModelDiscoverResult, ModelTestRunDetail } from '@/api/types'
import {
  capabilityTone,
  PROTOCOL_LABELS,
  runStatusMeta,
  subCaseStatusLabel,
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
        {{ subCaseStatusLabel(readonlyReplay.status) }}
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

  <!-- 紧凑单行概览统计条（缩小面积，保持页面清爽通透） -->
  <section class="stats-row" data-testid="model-stats-strip" aria-label="模型探测统计概览">
    <div class="stat-cell" title="已拉取模型总数">
      <span class="stat-dot is-neutral" aria-hidden="true" />
      <span class="stat-label">已拉取</span>
      <strong class="stat-value">{{ stats.total }}</strong>
    </div>
    <div class="stat-cell" title="实测可用模型数">
      <span class="stat-dot is-success" aria-hidden="true" />
      <span class="stat-label">可用</span>
      <strong class="stat-value is-success">{{ stats.available }}</strong>
    </div>
    <div class="stat-cell" title="不可用或探测出错的模型数">
      <span class="stat-dot is-danger" aria-hidden="true" />
      <span class="stat-label">不可用</span>
      <strong class="stat-value is-danger">{{ stats.unavailable }}</strong>
    </div>
    <div class="stat-cell" title="支持工具调用的模型数">
      <span class="stat-dot is-accent" aria-hidden="true" />
      <span class="stat-label">工具调用</span>
      <strong class="stat-value">{{ stats.toolSupported }}</strong>
    </div>
    <div class="stat-cell" title="含多模态输入的模型数">
      <span class="stat-dot is-info" aria-hidden="true" />
      <span class="stat-label">多模态</span>
      <strong class="stat-value">{{ stats.multimodal }}</strong>
    </div>
  </section>
</template>

<style scoped>
.replay-banner,
.run-summary-banner {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  flex-wrap: nowrap;
  padding: 7px 11px;
  border-radius: 9px;
  border: 1px solid var(--info-border);
  background: var(--info-soft);
  flex: none;
}

.run-summary-banner {
  border-color: var(--border-subtle);
  background: var(--bg-surface);
}

.replay-banner > button,
.run-summary-banner > button {
  flex: none;
  white-space: nowrap;
}

.replay-banner-main {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
  min-width: 0;
  flex: 1;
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

/* 紧凑轻量化统计条（换行不产生孤立竖线） */
.stats-row {
  display: inline-flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 4px 10px;
  align-self: flex-start;
  background: var(--bg-surface);
  border: 1px solid var(--border-subtle);
  border-radius: 9px;
  padding: 4px 10px;
  flex: none;
}

.stat-cell {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 2px 4px;
}

.stat-dot {
  width: 6px;
  height: 6px;
  border-radius: 999px;
  flex: none;
}

.stat-dot.is-neutral { background: var(--text-tertiary); }
.stat-dot.is-success { background: var(--success); }
.stat-dot.is-danger { background: var(--danger); }
.stat-dot.is-accent { background: var(--accent); }
.stat-dot.is-info { background: var(--info, var(--accent)); }

.stat-label {
  font-size: 11.5px;
  color: var(--text-tertiary);
  white-space: nowrap;
}

.stat-value {
  font-size: 13px;
  font-weight: 700;
  font-family: var(--font-mono);
  color: var(--text-primary);
}

.stat-value.is-success { color: var(--success); }
.stat-value.is-danger { color: var(--danger); }
</style>
