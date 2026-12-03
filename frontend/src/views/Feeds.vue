<template>
  <div>
    <div class="page-head"><h2>公众号</h2><span class="sub">订阅的号按间隔轮询最新一篇</span></div>
    <div class="toolbar">
      <span class="stat">共 <b>{{ filtered.length }}</b> / {{ feeds.length }} 个<span v-if="badN" :style="{color:'var(--red)'}"> · 异常 {{ badN }}</span></span>
      <el-select v-model="stFilter" clearable placeholder="全部" size="default" style="width:110px">
        <el-option label="有更新" value="new" /><el-option label="采集异常" value="bad" />
      </el-select>
      <el-input v-model="q" placeholder="搜索号名或标题" clearable style="width:220px" :prefix-icon="'Search'" />
      <span class="grow" />
      <el-button type="primary" :icon="'Plus'" @click="dlg = true; form = { url: '' }">添加公众号</el-button>
    </div>
    <el-alert v-if="badN && stFilter !== 'bad'" type="error" :closable="false" class="badbar"
      @click="stFilter = 'bad'">
      <template #title>{{ badN }} 个公众号采集异常（失败/风控），点击查看</template>
    </el-alert>
    <SkelRows v-if="loading" :rows="8" />
    <el-table v-else :data="filtered" style="width:100%">
      <template #empty>
        <div class="empty-tip">
          <template v-if="q || stFilter">
            <span>没有匹配的公众号</span>
            <span class="e-act" @click="q = ''; stFilter = ''">清除筛选</span>
          </template>
          <template v-else>
            <span>还没有公众号，点右上角「添加公众号」开始订阅</span>
            <span class="e-act" @click="dlg = true; form = { url: '' }">立即添加</span>
          </template>
        </div>
      </template>
      <el-table-column label="公众号" min-width="190" width="280">
        <template #default="{ row }">
          <div class="feed-name">
            <img v-if="row.avatar" :src="row.avatar" class="sq sq-img" referrerpolicy="no-referrer" @error="($event.target as HTMLImageElement).style.display='none'" />
            <span v-else class="sq" :style="sqStyle(row)">{{ (row.name || '?').slice(0, 1) }}</span>
            <div><b>{{ row.name || '首采后自动获取' }}</b>
              <div class="mono tiny"><span class="bid">{{ row.book_id || '—' }}</span></div>
            </div>
          </div>
        </template>
      </el-table-column>
      <el-table-column label="状态" width="80" align="center">
        <template #default="{ row }">
          <span v-if="row.last_status === 'new'" class="pill new">有更新</span>
          <span v-else-if="['fail','risk'].includes(row.last_status)" class="pill fail">{{ statusLabel[row.last_status] }}</span>
          <span v-else-if="row.last_status === 'restricted'" class="pill restricted">受限文</span>
          <span v-else class="dim">—</span>
        </template>
      </el-table-column>
      <el-table-column label="篇数" width="70" align="right">
        <template #default="{ row }"><span class="mono">{{ (row.article_count || 0).toLocaleString() }}</span></template>
      </el-table-column>
      <el-table-column label="最近采集" width="150">
        <template #default="{ row }"><span :title="rel(row.last_collect_at)">{{ fmtTimeShort(row.last_collect_at) }}</span></template>
      </el-table-column>
      <el-table-column label="最新文章" min-width="260" show-overflow-tooltip>
        <template #default="{ row }">
          <span v-if="['fail','risk'].includes(row.last_status)" style="color:var(--red)" :title="row.fail_reason">{{ row.fail_reason || '采集异常' }}</span>
          <span v-else-if="row.last_status === 'restricted'" style="color:var(--yellow)">最新一篇为受限文（仅微信内可看），已收录标题与链接</span>
          <span v-else-if="row.last_title">{{ row.last_title }}</span>
          <span v-else class="dim">尚未采集到文章</span>
        </template>
      </el-table-column>
      <el-table-column label="操作" width="200" align="center">
        <template #default="{ row }">
          <el-button link type="primary" size="small" @click="collect(row)">采集</el-button>
          <el-button link type="primary" size="small" @click="$router.push(`/articles?feed_id=${row.id}`)">文章</el-button>
          <el-button link type="danger" size="small" @click="del(row)">删除</el-button>
        </template>
      </el-table-column>
    </el-table>

    <el-dialog v-model="dlg" title="添加公众号" width="480">
      <el-form label-position="top">
        <el-form-item label="任意一篇文章链接">
          <el-input v-model="form.url" placeholder="粘贴该公众号任意一篇文章的链接，自动解析订阅" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="dlg = false">取消</el-button>
        <el-button type="primary" :loading="saving" @click="save">订阅</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { api, fmtTimeShort, rel } from '../api/http'

const feeds = ref<any[]>([])
const q = ref('')
const stFilter = ref('')
const loading = ref(false)
const dlg = ref(false)
const saving = ref(false)
const form = ref({ url: '' })
const statusLabel: any = { new: '有新文', skip: '无更新', fail: '失败', risk: '风控', restricted: '受限文', deleted: '已删除' }

// 受限文是正常成功路径(照常入库标题+链接, 游标前进), 不算采集异常
const isBad = (f: any) => ['fail', 'risk'].includes(f.last_status)
const filtered = computed(() => feeds.value.filter((f: any) => {
  if (stFilter.value === 'bad' && !isBad(f)) return false
  if (stFilter.value === 'new' && f.last_status !== 'new') return false
  if (q.value && !`${f.name ?? ''} ${f.last_title ?? ''}`.toLowerCase().includes(q.value.toLowerCase())) return false
  return true
}))
const badN = computed(() => feeds.value.filter(isBad).length)

const sqStyle = (row: any) => {
  const hue = [...(row.name || 'x')].reduce((a, c) => a + c.charCodeAt(0), 0) % 360
  return `background:hsl(${hue} 45% 90%);color:hsl(${hue} 45% 30%)`
}

const load = async () => {
  loading.value = true
  try { feeds.value = (await api('/api/feeds')).feeds || [] } finally { loading.value = false }
}
const collect = async (row: any) => {
  try {
    await api(`/api/feeds/${row.id}/collect`, { method: 'POST' })
    ElMessage.success(`已提交「${row.name}」即时采集`)
    setTimeout(load, 3000)
  } catch {}
}
const del = async (row: any) => {
  try {
    await ElMessageBox.confirm(`删除「${row.name}」及其全部文章？该操作不可恢复。`, '删除公众号', { type: 'warning', confirmButtonText: '删除', confirmButtonClass: 'el-button--danger' })
  } catch { return }
  try { await api(`/api/feeds/${row.id}`, { method: 'DELETE' }); ElMessage.success('已删除'); load() } catch {}
}
const save = async () => {
  if (!form.value.url.trim()) { ElMessage.warning('请粘贴文章链接'); return }
  saving.value = true
  try {
    const r: any = await api('/api/feeds', { method: 'POST', data: { input: form.value.url.trim() }, timeout: 60000 })
    ElMessage.success(r.existed ? '该公众号已在库中，已为你绑定' : '已订阅，等待首轮采集')
    dlg.value = false
    load()
  } catch {} finally { saving.value = false }
}
onMounted(load)
</script>

<style scoped>
.feed-name{display:flex;align-items:center;gap:9px}
.sq{width:30px;height:30px;border-radius:9999px;display:inline-flex;align-items:center;justify-content:center;font-weight:700;font-size:13px;flex-shrink:0}
.sq-img{object-fit:cover;background:#f0f2f5}
.tiny{font-size:11px;color:var(--muted2);display:flex;align-items:center;gap:6px;min-width:0}
.tiny .bid{overflow:hidden;min-width:0;word-break:break-all}
.dim{color:var(--muted2)}
.pill.own{flex-shrink:0;background:var(--card2);color:var(--muted);border:1px solid var(--border)}
.badbar{margin-bottom:12px;cursor:pointer}
</style>
