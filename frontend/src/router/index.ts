import { createRouter, createWebHashHistory } from 'vue-router'

// 单机版：无登录、无角色，全部页面对本机用户开放
const routes = [
  {
    path: '/', component: () => import('../layout/BasicLayout.vue'),
    children: [
      { path: '', redirect: '/home' },
      { path: 'home', component: () => import('../views/Home.vue'), meta: { title: '总览', group: '监控', icon: 'Odometer' } },
      { path: 'feeds', component: () => import('../views/Feeds.vue'), meta: { title: '公众号', group: '监控', icon: 'ChatDotRound' } },
      { path: 'articles', component: () => import('../views/Articles.vue'), meta: { title: '文章', group: '监控', icon: 'Document' } },
      { path: 'logs', component: () => import('../views/Logs.vue'), meta: { title: '采集日志', group: '监控', icon: 'Tickets' } },
      { path: 'cookies', component: () => import('../views/Cookies.vue'), meta: { title: '登录账号', group: '配置', icon: 'Cookie' } },
      { path: 'webhooks', component: () => import('../views/Webhooks.vue'), meta: { title: '推送提醒', group: '配置', icon: 'Bell' } },
      { path: 'queue', component: () => import('../views/Queue.vue'), meta: { title: '任务队列', group: '系统', icon: 'List' } },
      { path: 'settings', component: () => import('../views/Settings.vue'), meta: { title: '设置', group: '系统', icon: 'Setting' } },
    ]
  },
  { path: '/:pathMatch(.*)*', redirect: '/home' }
]

const router = createRouter({ history: createWebHashHistory(), routes })

router.afterEach(to => { document.title = `${to.meta.title ?? ''} · 公众号监听` })

export default router
