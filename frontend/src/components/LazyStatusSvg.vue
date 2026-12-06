<script setup lang="ts">
/**
 * 全站统一动态状态指示组件：
 * - generating / thinking：三个圆点错峰上下来回跳动（清晰直观的等待/生成中动效）；
 * - testing / running：柔和旋转手绘环 + 呼吸核心圆点；
 * - 即使系统开启 prefers-reduced-motion 仍保留必要的工作状态加载指示，仅在显式 data-motion="reduced" 时静止。
 */
withDefaults(
  defineProps<{
    variant?: 'generating' | 'testing' | 'thinking' | 'running' | 'idle'
    size?: number
  }>(),
  {
    variant: 'running',
    size: 16,
  },
)
</script>

<template>
  <span
    class="lazy-status-svg"
    :class="`is-${variant}`"
    :style="{ '--lazy-size': `${size}px` }"
    data-testid="lazy-status-svg"
    aria-hidden="true"
  >
    <!-- 三点错峰上下来回跳动（生成用例 / 子 Agent 思考等待中） -->
    <span
      v-if="variant === 'generating' || variant === 'thinking'"
      class="bounce-dots"
      data-testid="bouncing-dots"
    >
      <span class="lazy-dot lazy-dot-1" />
      <span class="lazy-dot lazy-dot-2" />
      <span class="lazy-dot lazy-dot-3" />
    </span>

    <!-- 柔和手绘旋转呼吸环（测试执行中 / 后台运行中） -->
    <svg
      v-else-if="variant === 'testing' || variant === 'running'"
      viewBox="0 0 20 20"
      fill="none"
      class="lazy-svg-el"
    >
      <path
        class="lazy-halo"
        d="M10 2.6 C14.4 2.4, 17.5 5.6, 17.3 10.1 C17.1 14.5, 14.1 17.4, 9.8 17.3 C5.5 17.2, 2.6 14.2, 2.7 9.9 C2.8 5.7, 5.7 2.8, 10 2.6 Z"
        stroke="currentColor"
        stroke-width="1.6"
        stroke-linecap="round"
        stroke-dasharray="28 14"
      />
      <circle class="lazy-core" cx="10" cy="10" r="2.4" fill="currentColor" />
    </svg>

    <!-- 轻柔慢呼吸光点 -->
    <svg v-else viewBox="0 0 16 16" fill="none" class="lazy-svg-el">
      <circle class="lazy-core" cx="8" cy="8" r="3" fill="currentColor" />
    </svg>
  </span>
</template>

<style scoped>
.lazy-status-svg {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  flex: none;
  height: var(--lazy-size, 16px);
  color: currentColor;
  vertical-align: middle;
}

.bounce-dots {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 3px;
  height: 100%;
  padding: 0 1px;
}

.lazy-dot {
  display: inline-block;
  width: clamp(3.6px, calc(var(--lazy-size, 16px) * 0.28), 5.5px);
  height: clamp(3.6px, calc(var(--lazy-size, 16px) * 0.28), 5.5px);
  border-radius: 50%;
  background: currentColor;
  will-change: transform, opacity;
  animation: lazy-dot-bounce 1.05s cubic-bezier(0.38, 0.05, 0.25, 1) infinite;
}

.lazy-dot-1 {
  animation-delay: 0s;
}

.lazy-dot-2 {
  animation-delay: 0.16s;
}

.lazy-dot-3 {
  animation-delay: 0.32s;
}

.lazy-svg-el {
  width: var(--lazy-size, 16px);
  height: var(--lazy-size, 16px);
  overflow: visible;
}

.lazy-halo {
  transform-box: fill-box;
  transform-origin: center;
  animation: lazy-rock 1.55s linear infinite;
}

.lazy-core {
  transform-box: fill-box;
  transform-origin: center;
  animation: lazy-breathe 1.35s ease-in-out infinite;
}

@keyframes lazy-dot-bounce {
  0%,
  68%,
  100% {
    transform: translateY(2.2px) scale(0.86);
    opacity: 0.42;
  }
  32% {
    transform: translateY(-4.2px) scale(1.12);
    opacity: 1;
  }
}

@keyframes lazy-rock {
  0% {
    transform: rotate(0deg) scale(0.96);
    stroke-dashoffset: 0;
    opacity: 0.72;
  }
  50% {
    transform: rotate(180deg) scale(1.04);
    stroke-dashoffset: -21;
    opacity: 1;
  }
  100% {
    transform: rotate(360deg) scale(0.96);
    stroke-dashoffset: -42;
    opacity: 0.72;
  }
}

@keyframes lazy-breathe {
  0%,
  100% {
    transform: scale(0.72);
    opacity: 0.48;
  }
  50% {
    transform: scale(1.22);
    opacity: 1;
  }
}

/* 必要的功能性运行状态指示：即使操作系统关闭窗口动画（prefers-reduced-motion），仍保持清晰可辨的跳动/旋转反馈 */
@media (prefers-reduced-motion: reduce) {
  .lazy-dot {
    animation-duration: 1.05s !important;
    animation-iteration-count: infinite !important;
  }

  .lazy-halo {
    animation-duration: 1.55s !important;
    animation-iteration-count: infinite !important;
  }

  .lazy-core {
    animation-duration: 1.35s !important;
    animation-iteration-count: infinite !important;
  }
}

:global(:root[data-motion='reduced']) .lazy-dot,
:global(:root[data-motion='reduced']) .lazy-halo,
:global(:root[data-motion='reduced']) .lazy-core {
  animation: none !important;
}
</style>
