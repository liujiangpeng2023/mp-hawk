<template>
  <div>
    <div class="page-head"><h2>日志</h2><span class="sub">采集轮询与调度记录</span></div>
    <div class="toolbar">
      <span class="stat">共 <b>{{ total.toLocaleString() }}</b> 条</span>
      <el-select v-model="filter.status" clearable placeholder="全部状态" style="width:120px" @change="search">
        <el-option v-for="(l, s) in stLabel" :key="s" :label="l" :value="s" />
      </el-select>
      <el-select v-model="filter.feed_id" clearable placeholder="全部公众号" style="width:160px" @change="search">
        <el-option v-for="f in feeds" :key="f.id" :label="f.name || '（未命名）'" :value="f.id" />
      </el-select>
      <el-input v-model="filter.q" placeholder="搜消息内容" clearable style="width:200px" @keyup.enter="search" />
      <span class="grow" /><el-button :icon="'Refresh'" @click="load">刷新</el-button>
    </div>
    <SkelRows v-if="loading" :rows="10" />
    <el-table v-else :data="items" style="width:100%"
      :row-class-name="({ row }: any) => (row.status === 'fail' || row.status === 'risk' ? 'row-bad' : '')">
      <template #empty>
        <div class="empty-tip">
          <template v-if="filter.status || filter.feed_id || filter.q">
            <span>没有匹配的日志</span>
            <span class="e-act" @click="filter = { status: '', feed_id: '', q: '' }; search()">清除筛选</span>
          </template>
          <template v-else>暂无采集日志，订阅公众号后会自动记录</template>
        </div>
      </template>
      <el-table-column label="时间" width="140">
        <template #default="{ row }"><span :title="rel(row.created_at)" class="mono">{{ fmtTime(row.created_at) }}</span></template>
      </el-table-column>
      <el-table-column label="状态" width="92" align="center">
        <template #default="{ row }"><span class="pill" :class="row.status">{{ stLabel[row.status] || row.status }}</span></template>
      </el-table-column>
      <el-table-column label="公众号" width="140" show-overflow-tooltip>
        <template #default="{ row }">{{ row.feed_name || '（全局调度）' }}</template>
      </el-table-column>
      <el-table-column prop="message" label="内容" min-width="320" show-overflow-tooltip />
    </el-table>
    <el-pagination v-model:current-page="page" :page-size="30" :total="total" layout="total, prev, pager, next"
      style="margin-top:14px;justify-content:flex-end" @current-change="load" />
  </div>
</template>

<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { api, fmtTime, rel } from '../api/http'
import SkelRows from '../components/SkelRows.vue'
const feeds = ref<any[]>([])
const items = ref<any[]>([])
const total = ref(0); const page = ref(1); const loading = ref(false)
const filter = ref<any>({ status: '', feed_id: '', q: '' })
const stLabel: any = { new: '新文', skip: '跳过', fail: '失败', risk: '风控', round: '整轮', restricted: '受限文', deleted: '已删除' }
const search = () => { page.value = 1; load() }
const load = async () => {
  loading.value = true
  try {
    const qs = new URLSearchParams({ page: String(page.value) } as any)
    for (const [k, v] of Object.entries(filter.value)) if (v) qs.set(k, String(v))
    const d = await api('/api/logs?' + qs)
    items.value = d.items || []; total.value = d.total || 0
  } finally { loading.value = false }
}
onMounted(async () => {
  api('/api/feeds').then((d: any) => (feeds.value = d.feeds || []))
  load()
})
</script>

<style scoped>
</style>
