<template>
  <div class="layout">
    <aside class="sidebar">
      <div class="brand">
        <svg class="logo" viewBox="0 0 32 32"><rect width="32" height="32" rx="7" fill="#0f766e"/><path d="M7 14a9 9 0 0 1 9 9" stroke="#fff" stroke-width="2.4" stroke-linecap="round" fill="none"/><path d="M7 7a16 16 0 0 1 16 16" stroke="#5eead4" stroke-width="2.4" stroke-linecap="round" fill="none"/><circle cx="8.5" cy="22.5" r="2" fill="#fff"/></svg>
        <div><b>公众号监听</b><small>PulseMonitor</small></div>
      </div>
      <el-scrollbar class="nav-scroll">
        <div v-for="(items, g) in grouped" :key="g" class="nav-group">
          <div class="grp">{{ g }}</div>
          <router-link v-for="r in items" :key="r.path" :to="r.path" class="nav-item"
            :class="{ active: isActive(r.path) }">
            <el-icon><component :is="r.meta.icon" /></el-icon><span>{{ r.meta.title }}</span>
          </router-link>
        </div>
      </el-scrollbar>
      <div class="side-foot">
        <span class="avatar">本</span>
        <div class="who"><b>本机</b><small>单机版 · 数据存本机</small></div>
      </div>
    </aside>
    <div class="right">
      <header class="topbar">
        <div class="crumb">公众号监听 <span class="sep">›</span> <b>{{ route.meta.title }}</b></div>
        <div class="spacer" />
        <el-button circle text title="切换主题" @click="toggleTheme">
          <el-icon :size="17"><component :is="isDark ? 'Sunny' : 'Moon'" /></el-icon>
        </el-button>
      </header>
      <main class="main"><router-view v-slot="{ Component }"><transition name="fade" mode="out-in"><component :is="Component" /></transition></router-view></main>
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'

const route = useRoute()
const router = useRouter()

// 单机版无角色：全部路由可见
const grouped = computed(() => {
  const all = router.getRoutes().filter(r => r.meta?.group)
  const map: Record<string, any[]> = {}
  for (const r of all) (map[String(r.meta.group)] ||= []).push(r)
  return map
})
const isActive = (p: string) => (p === '/home' ? route.path === '/home' : route.path.startsWith(p))

const isDark = ref(document.documentElement.classList.contains('dark'))
const toggleTheme = () => {
  isDark.value = !isDark.value
  document.documentElement.classList.toggle('dark', isDark.value)
  localStorage.setItem('mhk-theme', isDark.value ? 'dark' : 'light')
}
</script>

<style scoped>
.layout{display:flex;height:100vh;overflow:hidden}
.sidebar{width:232px;flex-shrink:0;background:var(--sidebar-bg);color:var(--sidebar-fg);display:flex;flex-direction:column}
.brand{display:flex;align-items:center;gap:10px;padding:16px 18px 14px}
.brand .logo{width:32px;height:32px;flex-shrink:0}
.brand b{font-size:14.5px;color:#f1f5f9;display:block;line-height:1.2}
.brand small{font-size:11px;color:var(--sidebar-fg-muted)}
.nav-scroll{flex:1}
.nav-group{margin:6px 0 14px}
.grp{font-size:11px;color:var(--sidebar-fg-muted);padding:0 20px 6px;letter-spacing:.08em}
.nav-item{display:flex;align-items:center;gap:10px;padding:8px 10px;margin:1px 10px;border-radius:8px;color:var(--sidebar-fg);text-decoration:none;font-size:13.5px;position:relative;transition:background .12s,color .12s}
.nav-item:hover{background:rgba(255,255,255,.06);color:#f1f5f9}
.nav-item.active{background:rgba(15,118,110,.28);color:#5eead4;font-weight:600}
.nav-item.active::before{content:'';position:absolute;left:-10px;top:7px;bottom:7px;width:3px;border-radius:0 3px 3px 0;background:#14b8a6}
.side-foot{display:flex;align-items:center;gap:9px;padding:12px 16px;border-top:1px solid rgba(255,255,255,.06)}
.avatar{width:30px;height:30px;border-radius:9999px;background:rgba(20,184,166,.2);color:#5eead4;display:flex;align-items:center;justify-content:center;font-weight:700;font-size:13px}
.who{flex:1;min-width:0}
.who b{display:block;font-size:13px;color:#f1f5f9}
.who small{font-size:11px;color:var(--sidebar-fg-muted)}
.quit{color:var(--sidebar-fg-muted)}
.quit:hover{color:#fca5a5!important}
.right{flex:1;min-width:0;display:flex;flex-direction:column}
.topbar{height:56px;flex-shrink:0;background:var(--card);border-bottom:1px solid var(--border);display:flex;align-items:center;padding:0 22px;gap:12px}
.crumb{font-size:13px;color:var(--muted)}
.crumb b{color:var(--text);font-size:15px}
.sep{margin:0 6px;color:var(--muted2)}
.spacer{flex:1}
.main{flex:1;min-height:0;overflow-y:auto;padding:10px 24px 24px}
/* 响应式：窄屏侧栏收窄为图标栏（≤900px），内容区留白压缩 */
@media (max-width:900px){
  .sidebar{width:64px}
  .brand{padding:14px 0 10px;justify-content:center}
  .brand>div{display:none}
  .grp{display:none}
  .nav-item{justify-content:center;margin:1px 8px;padding:9px 0}
  .nav-item span{display:none}
  .nav-item.active::before{left:-8px}
  .side-foot{flex-direction:column;gap:6px;padding:10px 8px}
  .who{display:none}
  .main{padding:8px 14px 16px}
  .topbar{padding:0 14px}
}
</style>
