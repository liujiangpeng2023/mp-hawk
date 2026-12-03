<template>
  <div>
    <div class="page-head"><h2>推送提醒</h2><span class="sub">新文章推 标题/时间/链接 到群机器人，Cookie 失效等系统告警也走这里</span></div>
    <div class="toolbar"><span class="stat">共 <b>{{ hooks.length }}</b> 条</span><span class="grow" />
      <el-button type="primary" :icon="'Plus'" @click="dlg = true; form = { kind: 'wecom', url: '', secret: '', feed_id: 0 }">添加推送</el-button></div>
    <SkelRows v-if="loading" :rows="5" />
    <el-table v-else :data="hooks" style="width:100%">
      <template #empty>
        <div class="empty-tip">还没有推送通道，点右上角「添加推送」配置群机器人（新文章 / Cookie 失效告警）</div>
      </template>
      <el-table-column label="类型" width="120"><template #default="{ row }">{{ kindLabel[row.kind] || row.kind }}</template></el-table-column>
      <el-table-column label="范围" width="160"><template #default="{ row }">{{ scopeLabel(row) }}</template></el-table-column>
      <el-table-column label="Webhook" min-width="220" show-overflow-tooltip><template #default="{ row }"><span class="mono tiny">{{ row.url }}</span></template></el-table-column>
      <el-table-column label="最近成功" width="150"><template #default="{ row }"><span :title="rel(row.last_ok_at)">{{ fmtTime(row.last_ok_at) }}</span></template></el-table-column>
      <el-table-column label="最近错误" min-width="150" show-overflow-tooltip>
        <template #default="{ row }">
          <span v-if="row.last_err" style="color:var(--red)">{{ row.last_err }}</span>
          <span v-else class="dim">—</span>
        </template>
      </el-table-column>
      <el-table-column label="操作" width="80" align="center">
        <template #default="{ row }"><el-button link type="danger" size="small" @click="del(row)">删除</el-button></template>
      </el-table-column>
    </el-table>

    <el-dialog v-model="dlg" title="添加推送" width="520">
      <el-form label-position="top">
        <el-form-item label="类型">
          <el-select v-model="form.kind" style="width:100%">
            <el-option v-for="(l, k) in kindLabel" :key="k" :label="l" :value="k" />
          </el-select>
        </el-form-item>
        <el-form-item label="接收范围">
          <el-select v-model="form.feed_id" style="width:100%">
            <el-option label="全部公众号（含系统告警）" :value="0" />
            <el-option v-for="f in feeds" :key="f.id" :label="f.name || `#${f.id}`" :value="f.id" />
          </el-select>
        </el-form-item>
        <el-form-item label="Webhook 地址（https）"><el-input v-model="form.url" placeholder="https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=…" /></el-form-item>
        <el-form-item label="加签密钥（钉钉/飞书可选）"><el-input v-model="form.secret" /></el-form-item>
      </el-form>
      <template #footer><el-button @click="dlg = false">取消</el-button><el-button type="primary" :loading="saving" @click="save">添加</el-button></template>
    </el-dialog>
  </div>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { api, fmtTime, rel } from '../api/http'
import SkelRows from '../components/SkelRows.vue'
const hooks = ref<any[]>([]); const feeds = ref<any[]>([])
const loading = ref(false); const saving = ref(false)
const dlg = ref(false); const form = ref<any>({ kind: 'wecom', url: '', secret: '', feed_id: 0 })
const kindLabel: any = { wecom: '企业微信机器人', dingtalk: '钉钉机器人', feishu: '飞书机器人' }
const scopeLabel = (row: any) => {
  if (row.feed_id !== 0) return row.feed_name || `#${row.feed_id}`
  return '全部公众号 + 系统告警'
}
const load = async () => {
  loading.value = true
  try {
    hooks.value = (await api('/api/webhooks')).webhooks || []
    feeds.value = (await api('/api/feeds')).feeds || []
  } finally { loading.value = false }
}
const save = async () => {
  if (!form.value.url.trim()) { ElMessage.warning('请填写 Webhook 地址'); return }
  if (!form.value.url.startsWith('https://')) { ElMessage.warning('Webhook 地址必须以 https:// 开头'); return }
  saving.value = true
  try { await api('/api/webhooks', { method: 'POST', data: form.value }); ElMessage.success('已添加'); dlg.value = false; load() } catch {} finally { saving.value = false }
}
const del = async (row: any) => {
  try { await ElMessageBox.confirm(`删除这条 ${kindLabel[row.kind]} 推送？`, '删除', { type: 'warning' }) } catch { return }
  try { await api(`/api/webhooks/${row.id}`, { method: 'DELETE' }); ElMessage.success('已删除'); load() } catch {}
}
onMounted(load)
</script>

<style scoped>
.tiny{font-size:12px}
.dim{color:var(--muted2)}
</style>
