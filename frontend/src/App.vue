<script setup lang="ts">
/** 应用根组件：侧栏置于工作区之外，顶栏与页面共享一层画布，挂载全局阻尼光标并在首屏绘制后静默预热全局只读资源。 */

import { onBeforeUnmount, onMounted } from 'vue'
import AppSidebar from '@/components/AppSidebar.vue'
import AppTopbar from '@/components/AppTopbar.vue'
import ToastHost from '@/components/ToastHost.vue'
import { useCursor } from '@/composables/useCursor'
import { useOptionalAppResourcesStore } from '@/stores/appResources'

const { dot: cursorDot, ring: cursorRing, ripple: cursorRipple } = useCursor()
const appResources = useOptionalAppResourcesStore()

onMounted(() => {
  appResources?.warmupAfterFirstPaint()
})

onBeforeUnmount(() => {
  appResources?.cancelWarmup()
})
</script>

<template>
  <div class="shell">
    <!-- 全局隐藏 SVG 滤镜定义，供页面内联手绘墨线按需调用 -->
    <svg class="ink-svg-defs" width="0" height="0" aria-hidden="true" focusable="false">
      <defs>
        <filter id="ink-wobble" x="-6%" y="-6%" width="112%" height="112%">
          <feTurbulence type="fractalNoise" baseFrequency="0.035" numOctaves="2" seed="7" result="noise" />
          <feDisplacementMap in="SourceGraphic" in2="noise" scale="1.35" xChannelSelector="R" yChannelSelector="G" />
        </filter>
      </defs>
    </svg>
    <AppSidebar />
    <div class="main">
      <AppTopbar />
      <main class="content scroll-y">
        <RouterView v-slot="{ Component }">
          <component :is="Component" />
        </RouterView>
      </main>
    </div>
    <ToastHost />
    <div ref="cursorDot" class="cursor-dot" aria-hidden="true" />
    <div ref="cursorRing" class="cursor-ring" aria-hidden="true" />
    <div ref="cursorRipple" class="cursor-ripple" aria-hidden="true" />
  </div>
</template>

<style scoped>
.ink-svg-defs {
  position: absolute;
  width: 0;
  height: 0;
  pointer-events: none;
}

.shell {
  display: flex;
  height: 100%;
  background: var(--bg-app);
}

.main {
  display: flex;
  flex-direction: column;
  flex: 1;
  min-width: 0;
  min-height: 0;
  margin: 0;
  border-left: 1.8px solid var(--ink-stroke);
  border-radius: 0;
  box-shadow: none;
  overflow: hidden;
  background: var(--bg-canvas);
}

.content {
  flex: 1;
  min-height: 0;
  background: var(--bg-canvas);
}

@media (max-width: 720px) {
  .main {
    margin: 0;
    border-left: 1.5px solid var(--ink-stroke);
  }
}
</style>
