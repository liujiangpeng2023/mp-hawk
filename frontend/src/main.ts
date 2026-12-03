import { createApp } from 'vue'
import ElementPlus from 'element-plus'
import 'element-plus/dist/index.css'
// 顺序要紧：EP 默认变量 → EP 暗色变量 → 项目 token 覆盖
// 项目的桥接选择器写成 :root, html.dark，特异性与 EP 对齐且在最后加载，
// 否则会被 EP 的 :root（0,1,0）压过，导致暗色下组件不跟随（历史 bug 根因）
import 'element-plus/theme-chalk/dark/css-vars.css'
import * as Icons from '@element-plus/icons-vue'
import App from './App.vue'
import router from './router'
import './styles/index.css'

// 防主题闪烁：默认浅色
const t = localStorage.getItem('mhk-theme')
if (t === 'dark') document.documentElement.classList.add('dark')

const app = createApp(App)
for (const [name, comp] of Object.entries(Icons)) app.component(name, comp)
app.use(ElementPlus).use(router).mount('#app')
