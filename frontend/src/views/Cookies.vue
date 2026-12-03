<template>
  <div>
    <div class="page-head">
      <h2>登录账号</h2>
      <span class="sub">扫码登录微信读书，程序用该账号读取公众号最新文章</span>
    </div>

    <el-alert v-if="scan.status === 'running'" type="info" :closable="false" class="scanbar">
      <template #title>已打开登录窗口：点窗口右上角「登录」显示二维码，用手机微信扫码。登录成功后窗口会自动关闭。</template>
    </el-alert>
    <el-alert v-else-if="['error', 'timeout', 'cancelled'].includes(scan.status)" type="warning"
      :closable="false" class="scanbar" :title="scan.message || '扫码未完成'" />

    <div class="toolbar">
      <span class="stat">可用 <b>{{ okN }}</b> / {{ list.length }} 个</span>
      <span class="grow" />
      <el-button type="primary" :icon="'Lock'" :loading="scan.status === 'running'" @click="scanLogin">
        {{ scan.status === 'running' ? '等待扫码…' : '扫码登录' }}
      </el-button>
      <el-button :icon="'Edit'" @click="openPaste">手动粘贴</el-button>
    </div>

    <SkelRows v-if="loading" :rows="5" />
    <el-table v-else :data="list" style="width:100%">
      <template #empty>
        <div class="empty-tip">
          <span>还没有登录账号，点右上角「扫码登录」用微信扫码</span>
          <span class="e-act" @click="scanLogin">立即登录</span>
        </div>
      </template>
      <el-table-column prop="name" label="名称" width="160" />
      <el-table-column label="值（脱敏）" min-width="180">
        <template #default="{ row }"><code class="mono">{{ row.masked }}</code></template>
      </el-table-column>
      <el-table-column label="状态" width="110" align="center">
        <template #default="{ row }">
          <span v-if="row.status === 'active'" class="pill new">可用</span>
          <span v-else-if="row.status === 'cooldown'" class="pill risk">冷却中</span>
          <span v-else class="pill plain">{{ row.status }}</span>
        </template>
      </el-table-column>
      <el-table-column label="最近成功" width="150">
        <template #default="{ row }"><span :title="rel(row.last_ok_at)">{{ fmtTime(row.last_ok_at) }}</span></template>
      </el-table-column>
      <el-table-column prop="last_err" label="最近错误" min-width="160" show-overflow-tooltip>
        <template #default="{ row }">
          <span v-if="row.last_err" style="color:var(--red)">{{ row.last_err }}</span>
          <span v-else class="dim">—</span>
        </template>
      </el-table-column>
      <el-table-column label="操作" width="80" align="center">
        <template #default="{ row }">
          <el-button link type="danger" size="small" @click="del(row)">删除</el-button>
        </template>
      </el-table-column>
    </el-table>

    <el-dialog v-model="dlg" title="手动粘贴 Cookie" width="560">
      <el-alert type="info" :closable="false" style="margin-bottom:14px"
        title="扫码不可用时的兜底入口：从浏览器 weread.qq.com 请求头复制完整 Cookie（含 wr_vid / wr_skey），添加前会先验活" />
      <el-form label-position="top">
        <el-form-item label="名称（可选）"><el-input v-model="form.name" placeholder="如 我的账号" /></el-form-item>
        <el-form-item label="Cookie 值">
          <el-input v-model="form.value" type="textarea" :rows="4" placeholder="wr_vid=…; wr_skey=…; …" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="dlg = false">取消</el-button>
        <el-button type="primary" :loading="saving" @click="save">验活并添加</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { api, fmtTime, rel } from '../api/http'
import SkelRows from '../components/SkelRows.vue'

const list = ref<any[]>([])
const loading = ref(false)
const saving = ref(false)
const dlg = ref(false)
const form = ref({ name: '', value: '' })
const scan = ref<any>({ status: 'idle', message: '' })
let timer: any = null

const okN = computed(() => list.value.filter((c: any) => c.status === 'active').length)

const load = async () => {
  loading.value = true
  try { list.value = (await api('/api/cookies')).cookies || [] } finally { loading.value = false }
}

const scanLogin = async () => {
  try {
    scan.value = await api('/api/cookies/scan', { method: 'POST' })
    startPoll()
  } catch {}
}

const startPoll = () => {
  clearInterval(timer)
  timer = setInterval(async () => {
    try {
      const s: any = await api('/api/cookies/scan/status')
      scan.value = s
      if (['success', 'error', 'cancelled', 'timeout'].includes(s.status)) {
        clearInterval(timer)
        if (s.status === 'success') {
          ElMessage.success(s.message || '登录成功')
          load()
        }
      }
    } catch { clearInterval(timer) }
  }, 1500)
}

const openPaste = () => { form.value = { name: '', value: '' }; dlg.value = true }

const save = async () => {
  if (!form.value.value.trim()) { ElMessage.warning('请粘贴 Cookie'); return }
  saving.value = true
  try {
    await api('/api/cookies', { method: 'POST', data: form.value, timeout: 60000 })
    ElMessage.success('已添加')
    dlg.value = false
    load()
  } catch {} finally { saving.value = false }
}

const del = async (row: any) => {
  try {
    await ElMessageBox.confirm(`删除账号「${row.name}」？删除后将无法采集，需要重新扫码登录。`, '删除', { type: 'warning' })
  } catch { return }
  try { await api(`/api/cookies/${row.id}`, { method: 'DELETE' }); ElMessage.success('已删除'); load() } catch {}
}

onMounted(async () => {
  await load()
  try {
    const s: any = await api('/api/cookies/scan/status')
    if (s.status === 'running') { scan.value = s; startPoll() }
  } catch {}
})
onUnmounted(() => clearInterval(timer))
</script>

<style scoped>
.dim { color: var(--muted2) }
.scanbar { margin-bottom: 12px }
</style>
