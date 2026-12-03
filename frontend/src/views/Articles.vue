<template>
  <div>
    <div class="page-head"><h2>文章</h2><span class="sub">监听到的文章（含受限文）</span></div>
    <div class="toolbar">
      <el-input v-model="filter.q" placeholder="搜索标题或公众号" clearable style="width:220px" @keyup.enter="search" />
      <el-select v-model="feedId" placeholder="全部公众号" clearable style="width:170px" @change="search">
        <el-option v-for="f in feeds" :key="f.id" :label="f.name || '（未命名）'" :value="f.id" />
      </el-select>
      <el-select v-model="filter.restricted" placeholder="全部类型" clearable style="width:120px" @change="search">
        <el-option label="仅受限文" value="1" />
      </el-select>
      <span class="grow" />
      <el-button @click="exportCsv" title="按当前筛选导出（上限 5000 条）">导出 CSV</el-button>
    </div>
    <SkelRows v-if="loading" :rows="10" />
    <el-table v-else :data="items" style="width:100%">
      <el-table-column label="标题" min-width="300" show-overflow-tooltip>
        <template #default="{ row }">
          <el-link :underline="false" style="font-weight:500" @click="open(row)">{{ row.title || '（无标题）' }}</el-link>
          <el-tag v-if="row.restricted" size="small" type="warning" style="margin-left:6px">受限</el-tag>
        </template>
      </el-table-column>
      <el-table-column prop="feed_name" label="公众号" width="150" show-overflow-tooltip />
      <el-table-column label="阅读" width="90" align="right">
        <template #default="{ row }"><span v-if="row.read_num" class="mono">{{ row.read_num >= 10000 ? (row.read_num/10000).toFixed(1)+'w' : row.read_num }}</span><span v-else style="color:var(--muted2)">—</span></template>
      </el-table-column>
      <el-table-column label="赞" width="70" align="right">
        <template #default="{ row }"><span v-if="row.like_num" class="mono">{{ row.like_num }}</span><span v-else style="color:var(--muted2)">—</span></template>
      </el-table-column>
      <el-table-column label="发布时间" width="150">
        <template #default="{ row }"><span :title="rel(row.published_at)">{{ fmtTime(row.published_at) }}</span></template>
      </el-table-column>
      <el-table-column label="采集时间" width="150">
        <template #default="{ row }"><span :title="rel(row.collected_at)">{{ fmtTime(row.collected_at) }}</span></template>
      </el-table-column>
      <el-table-column label="最近检测" width="150">
        <template #default="{ row }"><span :title="`${rel(row.last_collect_at)}（该号最近一次轮询）`">{{ fmtTime(row.last_collect_at) }}</span></template>
      </el-table-column>
      <el-table-column label="原文" width="70" align="center">
        <template #default="{ row }">
          <a v-if="row.url" :href="row.url" target="_blank" rel="noopener" class="lnk">↗</a>
          <span v-else style="color:var(--muted2)">—</span>
        </template>
      </el-table-column>
    </el-table>
    <el-pagination v-model:current-page="page" :page-size="20" :total="total" layout="total, prev, pager, next"
      style="margin-top:14px;justify-content:flex-end" @current-change="load" />

    <el-dialog v-model="reader" :title="current?.title || '阅读'" width="760" top="6vh">
      <div v-if="current?.restricted" style="color:var(--yellow);font-size:13px;padding:6px 0 12px">该内容受微信保护，仅限微信内查看，请点下方「微信原文」。</div>
      <div v-else-if="detail?.content_html && detail.content_html.length > 100" class="art-body" v-html="detail.content_html" v-loading="loadingArt" />
      <iframe v-else-if="reader" :src="`/api/articles/${current.id}/snapshot`" sandbox="allow-same-origin allow-popups" class="reader-frame" />
      <template #footer>
        <el-button v-if="current?.url" tag="a" :href="current.url" target="_blank" rel="noopener" type="primary">微信原文 ↗</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { useRoute } from 'vue-router'
import { api, fmtTime, rel } from '../api/http'
import SkelRows from '../components/SkelRows.vue'

const route = useRoute()
const feeds = ref<any[]>([])
const items = ref<any[]>([])
const total = ref(0)
const page = ref(1)
const loading = ref(false)
const filter = ref<any>({ q: '', restricted: '' })
const feedId = ref<number | ''>('')
const reader = ref(false)
const current = ref<any>(null)

const search = () => { page.value = 1; load() }
const load = async () => {
  loading.value = true
  try {
    const qs = new URLSearchParams({ page: String(page.value), ...filter.value } as any)
    if (feedId.value) qs.set('feed_id', String(feedId.value))
    const d = await api('/api/articles?' + qs)
    items.value = d.items || []
    total.value = d.total || 0
  } finally { loading.value = false }
}
const detail = ref<any>(null); const loadingArt = ref(false)
const open = async (row: any) => {
  current.value = row
  reader.value = true
  detail.value = null
  loadingArt.value = true
  try { detail.value = await api(`/api/articles/${row.id}`) } catch {} finally { loadingArt.value = false }
}
const exportCsv = () => {
  const qs = new URLSearchParams({ ...filter.value } as any)
  if (feedId.value) qs.set('feed_id', String(feedId.value))
  location.href = '/api/articles/export' + (qs.toString() ? '?' + qs : '')
}
onMounted(async () => {
  if (route.query.feed_id) feedId.value = Number(route.query.feed_id)
  api('/api/feeds').then((d: any) => (feeds.value = d.feeds || []))
  load()
})
</script>

<style scoped>
.toolbar{display:flex;align-items:center;gap:10px;margin-bottom:10px;flex-wrap:wrap}
.grow{flex:1}
.lnk{color:var(--primary);text-decoration:none}
.lnk:hover{text-decoration:underline}
.art-body{max-height:64vh;overflow-y:auto;font-size:14.5px;line-height:1.75;padding:4px 8px}
.art-body :deep(img){max-width:100%;height:auto;border-radius:8px;margin:8px 0}
.art-body :deep(p){margin:10px 0}
.art-body :deep(section){margin:10px 0}
.reader-frame{width:100%;height:60vh;border:1px solid var(--border);border-radius:8px;background:var(--card)}
</style>
