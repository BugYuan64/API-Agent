/** 浏览器应用入口：创建 Vue 实例，注册 Pinia、路由与全局指针微动效指令，加载样式并挂载到 #app。 */
import { createApp } from 'vue'
import { createPinia } from 'pinia'
import App from './App.vue'
import { router } from './router'
import { initializeAppearance } from './lib/appearance'
import { installPointerDirectives } from './directives/pointerEffects'
import './styles/tokens.css'
import './styles/base.css'
import './styles/motion.css'

initializeAppearance()
const app = createApp(App)
installPointerDirectives(app)
app.use(createPinia()).use(router).mount('#app')
