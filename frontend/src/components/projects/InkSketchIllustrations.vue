<script setup lang="ts">
/**
 * 手绘墨线简笔内联 SVG 插画与图标集：
 * - 全部采用内联 SVG 路径，笔触粗细自然起伏（round cap/join），仅用主墨色与唯一亮蓝强调色 #1E90FF；
 * - 支持描边逐笔画出（stroke-dasharray / stroke-dashoffset）与悬停轻微抖动，严格遵循 prefers-reduced-motion。
 */
defineProps<{
  name:
    | 'sparkle'
    | 'underline'
    | 'cap-catalog'
    | 'cap-debug'
    | 'cap-realtime'
    | 'cap-smart'
    | 'cap-model'
    | 'cap-accept'
    | 'step-clipboard'
    | 'empty-sketch'
    | 'vertical-connector'
  size?: number
}>()
</script>

<template>
  <!-- 标题徽标闪烁简笔星 -->
  <svg
    v-if="name === 'sparkle'"
    class="ink-svg ink-sparkle"
    :width="size ?? 16"
    :height="size ?? 16"
    viewBox="0 0 24 24"
    fill="none"
    aria-hidden="true"
  >
    <path
      class="ink-path ink-blue-stroke"
      d="M12 2.5 C12.4 8.2 15.8 11.6 21.5 12 C15.8 12.5 12.4 15.9 12 21.5 C11.5 15.9 8.2 12.5 2.5 12 C8.2 11.6 11.5 8.2 12 2.5 Z"
      stroke-width="2.1"
      stroke-linecap="round"
      stroke-linejoin="round"
    />
  </svg>

  <!-- 标题亮蓝马克笔手绘下划线 -->
  <svg
    v-else-if="name === 'underline'"
    class="ink-svg ink-underline-svg"
    viewBox="0 0 260 22"
    fill="none"
    preserveAspectRatio="none"
    aria-hidden="true"
  >
    <path
      class="ink-draw-line ink-blue-stroke"
      style="--stroke-len: 290; --draw-delay: 240ms"
      d="M5 14.5 C58 7.5 142 6.5 255 12.5"
      stroke-width="4.2"
      stroke-linecap="round"
    />
    <path
      class="ink-draw-line ink-blue-stroke"
      style="--stroke-len: 240; --draw-delay: 460ms"
      d="M28 19 C96 15 178 14.2 238 17.5"
      stroke-width="2"
      stroke-linecap="round"
      opacity="0.72"
    />
  </svg>

  <!-- 屏幕间竖直手绘引线 -->
  <svg
    v-else-if="name === 'vertical-connector'"
    class="ink-svg ink-connector"
    width="26"
    height="84"
    viewBox="0 0 26 84"
    fill="none"
    aria-hidden="true"
  >
    <path
      class="ink-draw-line ink-main-stroke"
      style="--stroke-len: 95; --draw-delay: 80ms"
      d="M13 3 C11.2 24 15.4 46 12.6 74"
      stroke-width="1.9"
      stroke-linecap="round"
    />
    <path
      class="ink-draw-line ink-blue-stroke"
      style="--stroke-len: 28; --draw-delay: 360ms"
      d="M7.5 67.5 L12.8 76.5 L18.5 67.8"
      stroke-width="2.1"
      stroke-linecap="round"
      stroke-linejoin="round"
    />
  </svg>

  <!-- 能力01：统一接口目录与源码扫描 -->
  <svg
    v-else-if="name === 'cap-catalog'"
    class="ink-svg ink-cap-icon"
    :width="size ?? 40"
    :height="size ?? 40"
    viewBox="0 0 44 44"
    fill="none"
    aria-hidden="true"
  >
    <path
      class="ink-draw-line ink-main-stroke"
      style="--stroke-len: 140"
      d="M9 7.5 C15 6.8 22 7.2 27.5 7.5 L35 15 L34.6 36.2 C26 37 16 36.8 9.2 36.4 Z"
      stroke-width="2.1"
      stroke-linecap="round"
      stroke-linejoin="round"
    />
    <path
      class="ink-draw-line ink-main-stroke"
      style="--stroke-len: 32; --draw-delay: 140ms"
      d="M27 7.8 L27.2 15.4 L34.6 15.2"
      stroke-width="1.8"
      stroke-linecap="round"
      stroke-linejoin="round"
    />
    <path
      class="ink-draw-line ink-blue-stroke"
      style="--stroke-len: 44; --draw-delay: 220ms"
      d="M16.5 22 L13 25.5 L16.6 29 M27.2 22 L30.8 25.5 L27 29 M23.4 20.5 L20.2 30.5"
      stroke-width="2.1"
      stroke-linecap="round"
      stroke-linejoin="round"
    />
  </svg>

  <!-- 能力02：单点调试与多步骤变量链 -->
  <svg
    v-else-if="name === 'cap-debug'"
    class="ink-svg ink-cap-icon"
    :width="size ?? 40"
    :height="size ?? 40"
    viewBox="0 0 44 44"
    fill="none"
    aria-hidden="true"
  >
    <path
      class="ink-draw-line ink-main-stroke"
      style="--stroke-len: 130"
      d="M6.5 14 C12 13.2 17 13.5 19.5 14 C19.8 18 19.5 22 19.2 24.5 C14.5 25 10 24.8 6.8 24.2 Z"
      stroke-width="2"
      stroke-linecap="round"
      stroke-linejoin="round"
    />
    <path
      class="ink-draw-line ink-main-stroke"
      style="--stroke-len: 130; --draw-delay: 120ms"
      d="M24.8 21.5 C30 20.8 35 21.2 37.8 21.8 C38.2 26 37.8 30 37.4 33 C32.5 33.4 28 33.2 24.6 32.6 Z"
      stroke-width="2"
      stroke-linecap="round"
      stroke-linejoin="round"
    />
    <path
      class="ink-draw-line ink-blue-stroke"
      style="--stroke-len: 60; --draw-delay: 240ms"
      d="M19.6 18.8 C25 16.5 27.5 14.2 30.6 18.6 M27.4 18.5 L31.2 19.4 L30.8 15.2"
      stroke-width="2.2"
      stroke-linecap="round"
      stroke-linejoin="round"
    />
  </svg>

  <!-- 能力03：实时测试 WebSocket & SSE -->
  <svg
    v-else-if="name === 'cap-realtime'"
    class="ink-svg ink-cap-icon"
    :width="size ?? 40"
    :height="size ?? 40"
    viewBox="0 0 44 44"
    fill="none"
    aria-hidden="true"
  >
    <path
      class="ink-draw-line ink-main-stroke"
      style="--stroke-len: 100"
      d="M7 22.5 C12 22 14.5 11.5 18 11.8 C21.5 12 22.5 33 26.2 32.6 C29.6 32.2 31.8 22 37.2 22.2"
      stroke-width="2.2"
      stroke-linecap="round"
      stroke-linejoin="round"
    />
    <circle class="ink-blue-stroke" cx="37.2" cy="22.2" r="3" stroke-width="2.1" />
    <path
      class="ink-draw-line ink-blue-stroke"
      style="--stroke-len: 36; --draw-delay: 260ms"
      d="M8.5 13 C11.5 10.2 15 10 17.5 11.8"
      stroke-width="1.8"
      stroke-linecap="round"
    />
  </svg>

  <!-- 能力04：智能群测与 Agent 工具助手 -->
  <svg
    v-else-if="name === 'cap-smart'"
    class="ink-svg ink-cap-icon"
    :width="size ?? 40"
    :height="size ?? 40"
    viewBox="0 0 44 44"
    fill="none"
    aria-hidden="true"
  >
    <path
      class="ink-draw-line ink-main-stroke"
      style="--stroke-len: 130"
      d="M11 14 C16.5 12.8 28 13.2 33 14.2 C34 20.5 33.8 27 32.8 32.5 C26.5 33.4 17 33.2 11.2 32.2 C10.4 26 10.6 19.5 11 14 Z"
      stroke-width="2.1"
      stroke-linecap="round"
      stroke-linejoin="round"
    />
    <path
      class="ink-draw-line ink-blue-stroke"
      style="--stroke-len: 32; --draw-delay: 160ms"
      d="M22 13.2 L22.2 7.2 M19.8 7 L24.5 7.2"
      stroke-width="2.1"
      stroke-linecap="round"
    />
    <circle class="ink-main-stroke" cx="17.5" cy="22.2" r="2.1" stroke-width="2" />
    <circle class="ink-main-stroke" cx="26.8" cy="22.2" r="2.1" stroke-width="2" />
    <path
      class="ink-draw-line ink-blue-stroke"
      style="--stroke-len: 26; --draw-delay: 260ms"
      d="M17.5 27.6 C20.4 29.5 24 29.4 26.8 27.5"
      stroke-width="2"
      stroke-linecap="round"
    />
  </svg>

  <!-- 能力05：大模型多协议能力矩阵 -->
  <svg
    v-else-if="name === 'cap-model'"
    class="ink-svg ink-cap-icon"
    :width="size ?? 40"
    :height="size ?? 40"
    viewBox="0 0 44 44"
    fill="none"
    aria-hidden="true"
  >
    <path
      class="ink-draw-line ink-main-stroke"
      style="--stroke-len: 120"
      d="M13.5 13.2 L30.8 13.5 L30.4 30.8 L13.2 30.5 Z"
      stroke-width="2.1"
      stroke-linecap="round"
      stroke-linejoin="round"
    />
    <path
      class="ink-draw-line ink-main-stroke"
      style="--stroke-len: 80; --draw-delay: 150ms"
      d="M18 13 L18 7.5 M26 13 L26 7.5 M18 31 L18 36.5 M26 31 L26 36.5 M13 18 L7.5 18 M13 26 L7.5 26 M31 18 L36.5 18 M31 26 L36.5 26"
      stroke-width="1.9"
      stroke-linecap="round"
    />
    <path
      class="ink-draw-line ink-blue-stroke"
      style="--stroke-len: 40; --draw-delay: 260ms"
      d="M18.5 22 L21.2 24.8 L26.5 19.2"
      stroke-width="2.3"
      stroke-linecap="round"
      stroke-linejoin="round"
    />
  </svg>

  <!-- 能力06：双引擎与十类自动验收 -->
  <svg
    v-else-if="name === 'cap-accept'"
    class="ink-svg ink-cap-icon"
    :width="size ?? 40"
    :height="size ?? 40"
    viewBox="0 0 44 44"
    fill="none"
    aria-hidden="true"
  >
    <path
      class="ink-draw-line ink-main-stroke"
      style="--stroke-len: 130"
      d="M22 6.8 C27.5 9.2 32 10 35.4 10.6 C35 21 31.8 30.2 22 37.2 C12.4 30.4 9.2 21.2 8.6 10.8 C12.2 10 16.8 9 22 6.8 Z"
      stroke-width="2.1"
      stroke-linecap="round"
      stroke-linejoin="round"
    />
    <path
      class="ink-draw-line ink-blue-stroke"
      style="--stroke-len: 44; --draw-delay: 220ms"
      d="M15.8 22.2 L20.2 26.8 L29.2 16.8"
      stroke-width="2.5"
      stroke-linecap="round"
      stroke-linejoin="round"
    />
  </svg>

  <!-- 流程插画：手绘验收清单板 -->
  <svg
    v-else-if="name === 'step-clipboard'"
    class="ink-svg ink-clipboard-svg"
    viewBox="0 0 260 154"
    fill="none"
    aria-hidden="true"
  >
    <path
      class="ink-draw-line ink-main-stroke"
      style="--stroke-len: 520"
      d="M22 24 C85 21 168 22 238 25 C241 64 239 106 237 138 C170 142 90 140 23 137 C19 98 20 60 22 24 Z"
      stroke-width="2.1"
      stroke-linecap="round"
      stroke-linejoin="round"
    />
    <path
      class="ink-draw-line ink-main-stroke"
      style="--stroke-len: 120; --draw-delay: 140ms"
      d="M92 22 C93 12 101 10 130 10 C159 10 167 12 168 23"
      stroke-width="2.1"
      stroke-linecap="round"
    />
    <path
      class="ink-draw-line ink-blue-stroke"
      style="--stroke-len: 40; --draw-delay: 240ms"
      d="M44 54 L51 61 L63 48"
      stroke-width="2.4"
      stroke-linecap="round"
      stroke-linejoin="round"
    />
    <path
      class="ink-draw-line ink-main-stroke"
      style="--stroke-len: 140; --draw-delay: 300ms"
      d="M78 56 C116 54.5 162 55.2 212 56.5"
      stroke-width="2"
      stroke-linecap="round"
    />
    <path
      class="ink-draw-line ink-blue-stroke"
      style="--stroke-len: 40; --draw-delay: 420ms"
      d="M44 84 L51 91 L63 78"
      stroke-width="2.4"
      stroke-linecap="round"
      stroke-linejoin="round"
    />
    <path
      class="ink-draw-line ink-main-stroke"
      style="--stroke-len: 130; --draw-delay: 480ms"
      d="M78 86 C115 85 152 85.8 192 86.2"
      stroke-width="2"
      stroke-linecap="round"
    />
    <path
      class="ink-draw-line ink-blue-stroke"
      style="--stroke-len: 40; --draw-delay: 600ms"
      d="M44 114 L51 121 L63 108"
      stroke-width="2.4"
      stroke-linecap="round"
      stroke-linejoin="round"
    />
    <path
      class="ink-draw-line ink-main-stroke"
      style="--stroke-len: 110; --draw-delay: 660ms"
      d="M78 116 C110 115 140 115.6 172 116"
      stroke-width="2"
      stroke-linecap="round"
    />
  </svg>

  <!-- 空状态插画：手绘空白画册与签字笔 -->
  <svg
    v-else
    class="ink-svg ink-empty-svg"
    viewBox="0 0 180 110"
    fill="none"
    aria-hidden="true"
  >
    <path
      class="ink-draw-line ink-main-stroke"
      style="--stroke-len: 360"
      d="M24 28 C44 25 68 26 90 32 C112 26 136 25 156 28 L154 88 C134 85 112 86 90 92 C68 86 46 85 26 88 Z"
      stroke-width="2.1"
      stroke-linecap="round"
      stroke-linejoin="round"
    />
    <path
      class="ink-draw-line ink-main-stroke"
      style="--stroke-len: 70; --draw-delay: 140ms"
      d="M90 32 L90 92"
      stroke-width="1.8"
      stroke-linecap="round"
    />
    <path
      class="ink-draw-line ink-blue-stroke"
      style="--stroke-len: 90; --draw-delay: 260ms"
      d="M42 48 C56 47 68 48 76 50 M42 62 C54 61 65 62 74 64 M106 49 C120 48 132 48 140 49"
      stroke-width="2"
      stroke-linecap="round"
    />
    <path
      class="ink-draw-line ink-blue-stroke"
      style="--stroke-len: 70; --draw-delay: 420ms"
      d="M116 69 L126 75 L142 58"
      stroke-width="2.4"
      stroke-linecap="round"
      stroke-linejoin="round"
    />
  </svg>
</template>

<style scoped>
.ink-svg {
  display: block;
  overflow: visible;
}

.ink-main-stroke {
  stroke: var(--text-primary);
}

.ink-blue-stroke {
  stroke: var(--ink-blue);
}

.ink-draw-line {
  stroke-dasharray: var(--stroke-len, 200);
  stroke-dashoffset: var(--stroke-len, 200);
  animation: ink-stroke-draw 820ms cubic-bezier(0.22, 0.85, 0.3, 1) var(--draw-delay, 0ms) forwards;
}

.ink-underline-svg {
  width: 100%;
  height: 18px;
}

.ink-clipboard-svg {
  width: 100%;
  max-width: 240px;
  height: auto;
}

.ink-empty-svg {
  width: 164px;
  height: auto;
}

@keyframes sparkle-wiggle {
  0%, 100% { transform: rotate(0deg) scale(1); }
  50% { transform: rotate(10deg) scale(1.08); }
}

.ink-sparkle {
  animation: sparkle-wiggle 3.4s ease-in-out infinite;
}

@media (prefers-reduced-motion: reduce) {
  .ink-draw-line {
    stroke-dashoffset: 0 !important;
    animation: none !important;
  }
  .ink-sparkle {
    animation: none !important;
  }
}
</style>
