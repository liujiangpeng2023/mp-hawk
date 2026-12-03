<template>
  <div>
    <div class="page-head"><h2>设置</h2><span class="sub">采集参数</span></div>

    <div class="set-grid">
      <el-card shadow="never">
        <template #header><b>采集节流</b></template>
        <el-form label-position="top">
          <div class="row2">
            <el-form-item label="号间停顿（秒）">
              <el-input-number v-model="form.feed_gap_seconds" :min="30" :max="3600" style="width:100%" />
              <div class="help">两个公众号采集之间的间隔（风控红线）</div>
            </el-form-item>
            <el-form-item label="文内停顿（秒）">
              <el-input-number v-model="form.inner_gap_seconds" :min="2" :max="60" style="width:100%" />
              <div class="help">封面→正文之间的间隔（执行时 +0~2s 抖动）</div>
            </el-form-item>
          </div>
          <el-alert type="info" :closable="false" class="sched-note"
            title="采集排期为自适应：按各号近 7 天发文频率自动安排间隔（高产号更勤、晚间黄金档加密），无需手动设置轮询间隔。" />
          <el-button type="primary" :loading="saving" @click="save">保存设置</el-button>
        </el-form>
      </el-card>
    </div>
  </div>
</template>

<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { ElMessage } from 'element-plus'
import { api } from '../api/http'
const form = ref<any>({ feed_gap_seconds: 60, inner_gap_seconds: 4 })
const saving = ref(false)
const load = async () => {
  const d = await api('/api/settings')
  for (const k of Object.keys(form.value)) {
    if (d[k] !== undefined) form.value[k] = Number(d[k])
  }
}
const save = async () => {
  saving.value = true
  try {
    await api('/api/settings', { method: 'PUT', data: form.value })
    ElMessage.success('已保存，下轮生效')
  } catch {} finally { saving.value = false }
}
onMounted(load)
</script>

<style scoped>
.set-grid{display:grid;grid-template-columns:minmax(0,640px);gap:14px;align-items:start}
.card-head{display:flex;align-items:center;justify-content:space-between}
.help{font-size:12px;color:var(--muted);line-height:1.5}
.row2{display:grid;grid-template-columns:1fr 1fr;gap:0 18px}
.sched-note{margin-bottom:14px}
</style>
