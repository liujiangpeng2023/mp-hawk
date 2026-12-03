import axios from 'axios'
import { ElMessage } from 'element-plus'

// 单机版：无会话，401 只可能是接口不存在，不再跳登录页
export const http = axios.create({ baseURL: '', timeout: 20000, withCredentials: true })

http.interceptors.response.use(
  r => r.data,
  err => {
    const status = err.response?.status
    ElMessage.error(err.response?.data?.error || `请求失败（${status ?? '网络'}）`)
    return Promise.reject(err)
  }
)

export async function api<T = any>(path: string, opts: any = {}): Promise<T> {
  return http.request({ url: path, ...opts }) as any
}

export const fmtTime = (s?: string | null) => (s ? String(s).replace('T', ' ').slice(0, 19) : '—')
export const fmtTimeShort = (s?: string | null) => (s ? String(s).replace('T', ' ').slice(5, 16) : '—')
export const rel = (t?: string | null): string => {
  if (!t) return ''
  const d = new Date(String(t).replace(/-/g, '/'))
  if (isNaN(d.getTime())) return ''
  const diff = (Date.now() - d.getTime()) / 1000
  if (diff < 60) return '刚刚'
  if (diff < 3600) return `${Math.floor(diff / 60)} 分钟前`
  if (diff < 86400) return `${Math.floor(diff / 3600)} 小时前`
  return `${Math.floor(diff / 86400)} 天前`
}
