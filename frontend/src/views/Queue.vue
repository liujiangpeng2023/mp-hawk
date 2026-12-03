<template>
  <div>
    <div class="page-head"><h2>任务队列</h2><span class="sub">自适应调度的执行与安排</span></div>
    <div class="kpis">
      <el-card shadow="never"><div class="k-label">调度状态</div><div class="k-val">{{ q.running ? '采集中' : '待机' }}</div></el-card>
      <el-card shadow="never"><div class="k-label">排队中</div><div class="k-val mono">{{ q.queue }}</div></el-card>
      <el-card shadow="never"><div class="k-label">已排期</div><div class="k-val mono">{{ (q.upcoming || []).length }}</div></el-card>
      <el-card shadow="never"><div class="k-label">最近到期</div><div class="k-val" style="font-size:16px;padding-top:8px">{{ fmtTime(q.next_round?.at) }}</div></el-card>
      <el-card shadow="never"><div class="k-label">服务器时间</div><div class="k-val mono" style="font-size:16px;padding-top:8px">{{ fmtTime(q.now) }}</div></el-card>
    </div>
    <el-card shadow="never" class="panel">
      <template #header><b>执行流水</b><span class="sub-h">执行中 → 排队（手动优先）→ 已排期（自适应）</span></template>
      <el-table :data="pipeline" style="width:100%" :row-class-name="rowCls">
        <template #empty><div class="empty-tip">当前没有执行与排队任务，各号按自适应排期等待到期</div></template>
        <el-table-column label="顺序" width="60" align="center">
          <template #default="{ $index }"><span class="mono seq">{{ $index + 1 }}</span></template>
        </el-table-column>
        <el-table-column prop="feed_name" label="公众号" min-width="150" />
        <el-table-column label="来源" width="86" align="center">
          <template #default="{ row }">
            <el-tag v-if="row.kind === 'manual'" size="small" effect="plain" type="warning">手动</el-tag>
            <el-tag v-else-if="row.kind === 'auto'" size="small" effect="plain" type="info">自动</el-tag>
            <el-tag v-else size="small" effect="plain">排期</el-tag>
          </template>
        </el-table-column>
        <el-table-column label="状态" width="100" align="center">
          <template #default="{ row }">
            <span v-if="row.state === 'running'" class="st-dot run">执行中</span>
            <span v-else-if="row.state === 'queued'" class="st-dot off">排队</span>
            <span v-else-if="isDue(row)" class="st-dot bad">到期</span>
            <span v-else class="dim">已排期</span>
          </template>
        </el-table-column>
        <el-table-column label="时间" width="160">
          <template #default="{ row }">
            <span v-if="row.state === 'running'" class="mono">{{ row.eta }}</span>
            <span v-else-if="row.state === 'queued'" :title="rel(row.eta)" class="mono">{{ row.eta }}</span>
            <span v-else :title="`${row.next_due_at}（${dueLabel(row)}后）`" class="mono">{{ fmtTime(row.next_due_at).slice(5) }}</span>
          </template>
        </el-table-column>
      </el-table>
    </el-card>
    <el-card shadow="never" class="panel" style="margin-top:14px">
      <template #header><b>近 24 小时采集节奏</b><span class="sub-h">每小时采集次数（自适应分布：晚间加密、凌晨放松）</span></template>
      <div class="hours">
        <div v-for="h in hourBars" :key="h.h" class="h-item" :title="`${h.h}:00 · ${h.n} 次`">
          <span class="v">{{ h.n || '' }}</span>
          <div class="hb" :style="{ height: barH(h.n) }" :class="{ hot: isEvening(h.h) }" />
          <span class="hl">{{ h.h }}</span>
        </div>
      </div>
    </el-card>
  </div>
</template>

<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref } from 'vue'
import { api, fmtTime, rel } from '../api/http'
const q = ref<any>({ items: [] })
let timer: any = null
const load = async () => { try { q.value = await api('/api/queue') } catch {} }
onMounted(() => { load(); timer = setInterval(() => { if (document.visibilityState === 'visible') load() }, 5000) })
onUnmounted(() => clearInterval(timer))

const dueHours = (f: any) => (new Date(String(f.next_due_at).replace(/-/g, '/')).getTime() - Date.now()) / 3600000
const isDue = (f: any) => dueHours(f) <= 0
const dueLabel = (f: any) => {
  const h = dueHours(f)
  if (h <= 0) return '到期'
  if (h < 1) return `${Math.max(1, Math.round(h * 60))} 分`
  if (h < 10) return `${h.toFixed(1)} 时`
  return `${Math.round(h)} 时`
}
// 执行流水：running → 手动排队 → 自动排队 → 已排期（按到期时间）；同一号队列优先
const pipeline = computed(() => {
  const items = q.value.items || []
  const inQueue = new Set(items.map((i: any) => i.feed_id))
  const live = items.map((i: any) => ({
    id: i.feed_id, feed_name: i.feed_name,
    kind: i.kind || (i.manual ? 'manual' : 'auto'),
    state: i.state === 'running' ? 'running' : 'queued',
    eta: i.eta, next_due_at: ''
  }))
  // 手动插队显示在最前（仅 running 之后）
  live.sort((a: any, b: any) => (a.state === 'running' ? -1 : 0) - (b.state === 'running' ? -1 : 0)
    || (a.kind === 'manual' ? -1 : 1) - (b.kind === 'manual' ? -1 : 1))
  const scheduled = (q.value.upcoming || [])
    .filter((f: any) => !inQueue.has(f.id))
    .map((f: any) => ({ ...f, feed_name: f.name, kind: 'sched', state: 'sched', eta: '' }))
  return [...live, ...scheduled]
})
const rowCls = ({ row }: any) => (row.state === 'running' ? 'row-running' : '')
// 24 根柱：近 24 小时逐小时（含零）
const hourBars = computed(() => {
  const map: any = {}
  for (const r of q.value.hourly || []) map[String(Number(r.h))] = r.n
  const out: any[] = []
  const start = new Date()
  start.setHours(start.getHours() - 23, 0, 0, 0)
  for (let i = 0; i < 24; i++) {
    const d = new Date(start.getTime() + i * 3600000)
    const h = String(d.getHours())
    out.push({ h: h.padStart(2, '0'), n: map[h] || 0 })
  }
  return out
})
const maxN = computed(() => Math.max(1, ...(q.value.hourly || []).map((r: any) => r.n)))
const barH = (n: number) => `${Math.max(3, ((n || 0) / maxN.value) * 90)}px`
const isEvening = (h: string) => Number(h) >= 18 && Number(h) < 24
</script>

<style scoped>
.kpis{display:grid;grid-template-columns:repeat(5,minmax(0,1fr));gap:14px;margin-bottom:14px}
.k-label{font-size:12.5px;color:var(--muted)}
.k-val{font-size:24px;font-weight:700;margin-top:2px}
.panel :deep(.el-card__header){padding:13px 18px;font-size:14px}
.sub-h{font-size:12px;color:var(--muted);font-weight:400;margin-left:10px}
.seq{color:var(--muted2)}
.panel :deep(.el-table){max-height:420px}
.panel :deep(.el-table__row){height:36px}
.panel :deep(.el-table .cell){line-height:1.3;padding:6px 8px}
.panel :deep(.el-table td.el-table__cell){padding:4px 0}
.dim{color:var(--muted2);font-size:11.5px}
:deep(.row-running){--el-table-tr-bg-color:var(--green-bg)}
.hours{display:flex;align-items:flex-end;gap:5px;height:140px;padding:8px 4px 0}
.h-item{flex:1;display:flex;flex-direction:column;align-items:center;justify-content:flex-end;height:100%;gap:4px;cursor:default}
.h-item .v{font-size:10.5px;color:var(--muted);font-family:var(--mono);height:13px}
.hb{width:100%;border-radius:4px 4px 1px 1px;background:var(--primary);opacity:.3}
.hb.hot{opacity:.75}
.hl{font-size:10px;color:var(--muted);font-family:var(--mono)}
</style>
