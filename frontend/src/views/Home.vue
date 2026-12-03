<template>
  <div>
    <div class="page-head"><h2>总览</h2><span class="sub">监控运行状态与今日动态</span></div>
    <div class="kpis">
      <el-card shadow="never" class="kpi"><div class="k-top"><span class="k-ic ic-teal"><el-icon><Document /></el-icon></span><span class="k-label">今日新文章</span></div><div class="k-val mono">{{ st.today_new }}</div><div class="k-sub">较昨日 <b :class="trendDelta.startsWith('+') ? 'up' : trendDelta.startsWith('-') ? 'down' : ''">{{ trendDelta }}</b></div></el-card>
      <el-card shadow="never" class="kpi"><div class="k-top"><span class="k-ic ic-blue"><el-icon><ChatDotRound /></el-icon></span><span class="k-label">订阅公众号</span></div><div class="k-val mono">{{ feeds.length }}</div><div class="k-sub">异常 <b :class="badFeeds.length ? 'bad' : ''">{{ badFeeds.length }}</b> 个</div></el-card>
      <el-card shadow="never" class="kpi"><div class="k-top"><span class="k-ic ic-amber"><el-icon><Key /></el-icon></span><span class="k-label">登录账号</span></div><div class="k-val mono">{{ st.cookies_ok }}<span class="k-total">/{{ st.cookies_all }}</span></div><div class="k-sub">可用 / 总数</div></el-card>
      <el-card shadow="never" class="kpi"><div class="k-top"><span class="k-ic ic-run" :class="st.running ? 'on' : ''"><el-icon><VideoPlay /></el-icon></span><span class="k-label">调度状态</span></div><div class="k-val" :class="st.running ? 'run' : ''">{{ st.running ? '采集中' : '待机' }}</div><div class="k-sub">下轮 {{ fmtTimeShort(st.next_round?.at) || '—' }}</div></el-card>
    </div>
    <el-card shadow="never" class="panel api-health">
      <template #header><b>接口可用状态</b></template>
      <div class="api-row">
        <div v-for="a in st.api_health || []" :key="a.api" class="api-item">
          <span class="dot" :class="a.ok ? 'ok' : 'bad'"></span>
          <div class="api-txt">
            <div class="api-label">{{ a.label }}</div>
            <div class="api-note">{{ a.note }}</div>
          </div>
        </div>
      </div>
    </el-card>
    <div class="grid2">
      <el-card shadow="never" class="panel">
        <template #header><b>最新入库</b></template>
        <div v-if="!st.latest_articles?.length" class="empty-t">暂无文章</div>
        <div v-for="a in st.latest_articles" :key="a.id" class="art-row">
          <span class="dot" :class="a.restricted ? 'r' : ''" />
          <div class="art-info">
            <div class="art-title">{{ a.title }}</div>
            <div class="art-meta">{{ a.feed_name }} · {{ rel(a.collected_at) }}</div>
          </div>
        </div>
      </el-card>
      <el-card shadow="never" class="panel">
        <template #header><b>近 7 天入库趋势</b></template>
        <div class="bars">
          <div v-for="(d, i) in trend" :key="i" class="bar-item">
            <span class="v">{{ d.count || '' }}</span>
            <div class="bar" :class="{ today: i === trend.length - 1 }" :style="{ height: barH(d.count) }" />
            <span class="d">{{ d.date.slice(5) }}</span>
          </div>
        </div>
        <template v-if="badFeeds.length">
          <el-divider style="margin:10px 0" />
          <div class="alert-line" @click="$router.push('/feeds')">
            <el-icon style="vertical-align:-2px"><WarningFilled /></el-icon>
            {{ badFeeds.length }} 个公众号采集异常，点击查看
          </div>
        </template>
      </el-card>
    </div>
    <el-card shadow="never" class="panel" style="margin-top:14px">
      <template #header><b>采集频率</b>
        <span class="sub-h">每个柱 = 该分钟/小时的采集动作次数（新文章/跳过/失败/风控/受限文）</span>
        <span class="mode-switch">
          <button class="mode-btn" :class="{ on: actMode === 'minute' }" @click="actMode = 'minute'">近 1 小时·按分钟</button>
          <button class="mode-btn" :class="{ on: actMode === 'hour' }" @click="actMode = 'hour'">近 24 小时·按小时</button>
        </span>
      </template>
      <div class="act-chart">
        <div class="act-col" v-for="(b, i) in actBuckets" :key="i"
             :title="`${b.label} · ${b.count} 次`">
          <div class="act-bar" :class="{ hot: b.count >= actMax && b.count > 0, zero: !b.count }"
               :style="{ height: actH(b.count) }" />
        </div>
      </div>
      <div class="act-axis">
        <span class="mono">{{ actBuckets[0]?.label }}</span>
        <span class="mono">{{ actBuckets[Math.floor(actBuckets.length / 2)]?.label }}</span>
        <span class="mono">{{ actBuckets[actBuckets.length - 1]?.label }}（当前）</span>
      </div>
      <div class="act-legend">峰值 {{ actPeak.count || 0 }} 次 @ {{ actPeak.label || '—' }} · 合计 {{ actTotal }} 次</div>
    </el-card>
    <el-card shadow="never" class="panel" style="margin-top:14px">
      <template #header><b>调度雷达</b><span class="sub-h">每个号的下次采集安排（自适应：按发文频率与时段）</span></template>
      <div class="radar">
        <div v-for="f in radarFeeds" :key="f.id" class="radar-row" :title="`${f.name} · ${f.next_due_at}`">
          <img v-if="f.avatar" :src="f.avatar" class="r-ava" referrerpolicy="no-referrer" />
          <span class="r-name">{{ f.name || '未命名' }}</span>
          <div class="r-track">
            <div class="r-bar" :class="dueCls(f)" :style="{ width: duePct(f) + '%' }" />
          </div>
          <span class="r-due mono" :class="{ urgent: isDue(f) }">{{ dueLabel(f) }}</span>
        </div>
      </div>
    </el-card>
  </div>
</template>

<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref } from 'vue'
import { Document, ChatDotRound, Key, VideoPlay, WarningFilled } from '@element-plus/icons-vue'
import { api, fmtTimeShort, rel } from '../api/http'

const st = ref<any>({})
const feeds = ref<any[]>([])
const trend = ref<any[]>([])
let timer: any = null

const badFeeds = computed(() => feeds.value.filter((f: any) => ['fail', 'risk'].includes(f.last_status)))
const trendDelta = computed(() => {
  if (trend.value.length < 2) return '—'
  const y = trend.value[trend.value.length - 2]?.count || 0
  const t = st.value.today_new || 0
  return t > y ? `+${t - y}` : t < y ? `${t - y}` : '持平'
})
const maxN = computed(() => Math.max(1, ...trend.value.map((d: any) => d.count || 0)))
// 调度雷达：按下次到期排序，轨道长度 = 距下次时长（12h 满格）
const radarFeeds = computed(() => [...feeds.value]
  .filter((f: any) => f.next_due_at)
  .sort((a: any, b: any) => a.next_due_at.localeCompare(b.next_due_at)))
const dueHours = (f: any) => (new Date(String(f.next_due_at).replace(/-/g, '/')).getTime() - Date.now()) / 3600000
const isDue = (f: any) => dueHours(f) <= 0
const duePct = (f: any) => Math.max(2, Math.min(100, (dueHours(f) / 12) * 100))
const dueCls = (f: any) => (isDue(f) ? 'due' : dueHours(f) < 1 ? 'soon' : '')
const dueLabel = (f: any) => {
  const h = dueHours(f)
  if (h <= 0) return '到期'
  if (h < 1) return `${Math.max(1, Math.round(h * 60))} 分`
  return `${h.toFixed(1)} 时`
}
const barH = (n: number) => `${Math.max(4, ((n || 0) / maxN.value) * 120)}px`

// ---- 采集频率可视化（近1h按分钟 / 近24h按小时）----
const actMode = ref<'minute' | 'hour'>('minute')
const actData = ref<{ minute: any[]; hour: any[] }>({ minute: [], hour: [] })
const actBuckets = computed(() => actData.value[actMode.value] || [])
const actMax = computed(() => Math.max(1, ...actBuckets.value.map((b: any) => b.count || 0)))
const actPeak = computed(() => {
  const arr = actBuckets.value
  return arr.length ? arr.reduce((m: any, b: any) => ((b.count || 0) > (m.count || 0) ? b : m), arr[0]) : { label: '—', count: 0 }
})
const actTotal = computed(() => actBuckets.value.reduce((s: number, b: any) => s + (b.count || 0), 0))
const actH = (n: number) => `${Math.max(2, ((n || 0) / actMax.value) * 120)}px`

const load = async () => {
  try {
    const [s, f, a] = await Promise.all([api('/api/status'), api('/api/feeds'), api('/api/collect_activity')])
    st.value = s
    feeds.value = f.feeds || []
    trend.value = s.trend_7d || []
    actData.value = a || { minute: [], hour: [] }
  } catch {}
}
onMounted(() => { load(); timer = setInterval(() => { if (document.visibilityState === 'visible') load() }, 30000) })
onUnmounted(() => clearInterval(timer))
</script>

<style scoped>
.kpis{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:14px;margin-bottom:16px}
.api-health{margin-bottom:16px}
.api-row{display:flex;flex-wrap:wrap;gap:10px 28px}
.api-item{display:flex;align-items:center;gap:9px;min-width:200px}
.api-item .dot{width:9px;height:9px;border-radius:50%;flex-shrink:0}
.api-item .dot.ok{background:#22c55e;box-shadow:0 0 6px #22c55e88}
.api-item .dot.bad{background:#ef4444;box-shadow:0 0 6px #ef444488}
.api-label{font-size:13px;font-weight:600}
.api-note{font-size:12px;color:#909399}
@media(max-width:900px){.kpis{grid-template-columns:repeat(2,minmax(0,1fr))}}
.kpi :deep(.el-card__body){padding:16px 18px}
.k-top{display:flex;align-items:center;gap:10px;margin-bottom:6px}
.k-ic{width:30px;height:30px;border-radius:8px;display:inline-flex;align-items:center;justify-content:center;flex-shrink:0}
.k-ic .el-icon{font-size:16px}
.ic-teal{background:rgba(15,118,110,.10);color:var(--primary)}
.ic-blue{background:rgba(37,99,235,.10);color:#2563eb}
.ic-amber{background:rgba(217,119,6,.12);color:var(--yellow)}
.ic-run{background:var(--card2);color:var(--muted)}
.ic-run.on{background:rgba(5,150,105,.12);color:var(--green)}
html.dark .ic-blue{background:rgba(59,130,246,.16)}
.k-label{font-size:12.5px;color:var(--muted)}
.k-val{font-size:28px;font-weight:700;letter-spacing:-.03em;line-height:1.3;margin-top:2px}
.k-total{font-size:15px;color:var(--muted);font-weight:500}
.k-sub{font-size:12px;color:var(--muted);margin-top:2px}
.k-sub .bad{color:var(--red)}
.k-sub .up{color:var(--green)} .k-sub .down{color:var(--red)}
.k-val.run{color:var(--primary);font-size:22px;padding-top:6px}
.grid2{display:grid;grid-template-columns:1.2fr 1fr;gap:14px}
@media(max-width:900px){.grid2{grid-template-columns:1fr}}
.panel :deep(.el-card__header){padding:14px 18px;font-size:14px}
.art-row{display:flex;gap:10px;padding:9px 0;border-bottom:1px solid var(--border);align-items:flex-start}
.art-row:last-child{border-bottom:none}
.dot{width:7px;height:7px;border-radius:9999px;background:var(--primary);margin-top:6px;flex-shrink:0}
.dot.r{background:var(--yellow)}
.art-info{min-width:0;flex:1}
.art-title{font-size:13.5px;line-height:1.45;overflow:hidden;text-overflow:ellipsis;display:-webkit-box;-webkit-line-clamp:1;-webkit-box-orient:vertical}
.art-meta{font-size:12px;color:var(--muted);margin-top:2px}
.bars{display:flex;align-items:flex-end;gap:12px;height:190px;padding:8px 4px 0}
.bar-item{flex:1;display:flex;flex-direction:column;align-items:center;justify-content:flex-end;height:100%;gap:5px}
.bar-item .v{font-size:11px;color:var(--muted);font-family:var(--mono);height:14px}
.bar{width:100%;max-width:44px;border-radius:6px 6px 2px 2px;background:linear-gradient(180deg,rgba(15,118,110,.42),rgba(15,118,110,.18));transition:height .3s ease}
.bar.today{background:linear-gradient(180deg,#14b8a6,#0f766e);box-shadow:0 2px 8px -2px rgba(15,118,110,.5)}
.bar-item .d{font-size:11px;color:var(--muted);font-family:var(--mono)}
.empty-t{color:var(--muted);font-size:13px;padding:20px 0;text-align:center}
.sub-h{font-size:12px;color:var(--muted);font-weight:400;margin-left:10px}
.radar{display:flex;flex-direction:column;gap:6px;padding:4px 0}
.radar-row{display:grid;grid-template-columns:130px 1fr 52px;gap:10px;align-items:center}
.r-ava{width:16px;height:16px;border-radius:50%;object-fit:cover;position:absolute;margin-left:-19px}
.radar-row{position:relative}
.r-name{font-size:12.5px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.r-track{height:8px;border-radius:9999px;background:var(--card2);overflow:hidden}
.r-bar{height:100%;border-radius:9999px;background:var(--primary);opacity:.55;transition:width .3s ease}
.r-bar.soon{opacity:.8;background:var(--yellow)}
.r-bar.due{opacity:1;background:var(--red)}
.r-due{font-size:11.5px;color:var(--muted);text-align:right}
.r-due.urgent{color:var(--red);font-weight:600}
.alert-line{display:flex;align-items:center;gap:6px;color:var(--red);font-size:13px;cursor:pointer;padding:2px 0}
.alert-line:hover{text-decoration:underline}
/* 采集频率可视化 */
.mode-switch{float:right;display:inline-flex;gap:0;border:1px solid var(--border);border-radius:8px;overflow:hidden}
.mode-btn{border:none;background:transparent;color:var(--muted);font-size:12px;padding:4px 10px;cursor:pointer;font-family:inherit}
.mode-btn.on{background:var(--primary);color:#fff}
.act-chart{display:flex;align-items:flex-end;gap:2px;height:132px;padding:6px 2px 0}
.act-col{flex:1;display:flex;align-items:flex-end;height:100%;min-width:2px}
.act-bar{width:100%;min-height:2px;border-radius:2px 2px 0 0;background:linear-gradient(180deg,rgba(15,118,110,.5),rgba(15,118,110,.2));transition:height .25s ease}
.act-bar.hot{background:linear-gradient(180deg,#14b8a6,#0f766e)}
.act-bar.zero{background:var(--border);opacity:.5}
.act-axis{display:flex;justify-content:space-between;font-size:11px;color:var(--muted);margin-top:5px;padding:0 2px}
.act-legend{font-size:12px;color:var(--muted);margin-top:8px}
</style>
