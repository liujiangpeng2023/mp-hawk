# mp-hawk · 公众号监听（Windows 桌面版）

基于微信读书「公众号文章」接口的本地公众号监控工具。扫码登录自己的微信读书账号后订阅公众号，程序在本机按自适应排期采集新文章，正文入库，可选推送到群机器人。

**单机运行，无需服务器、无需注册登录，双击即用。**

## 与服务器版的区别

| | 服务器版 | 桌面版 |
|---|---|---|
| 部署 | FastAPI + nginx + systemd | 单个 exe，双击运行 |
| 账号 | 管理员维护公共 Cookie 池 + 多用户 | 每人扫码登录自己的账号 |
| 数据 | 中心库，多租户隔离 | 本机 SQLite，各机器独立 |
| 访问 | 浏览器 | 内嵌 WebView2 窗口（本地回环） |
| 采集逻辑 | 自适应排期 / 风控口径 | **完全一致，未改动** |

## 功能

**采集**
- 增量采集：每号独立自适应排期（发文频率 × 时段热档 × 连续跳过系数，clamp 1.5~14h），调度线程每 60s 挑到期号入串行队列
- 历史回填：每号每次拉最新 1 页，只入库标题与发布时间
- 自动探测：每号每天 1 页补漏，全局间隔 ≥1h，仅白天执行，可开关
- 正文抓取：新文正文直接入库；受限文照常入库元数据推进游标（属正常现象）

**界面**
- 总览：采集频率图、近 7 天入库趋势、接口可用状态
- 公众号 / 文章：筛选、搜索、正文阅读、CSV 导出
- 采集日志 / 任务队列：排障用
- 登录账号：扫码登录、Cookie 状态与冷却
- 推送提醒：企业微信 / 钉钉 / 飞书机器人
- 设置：采集间隔、号间间隔、探测开关

## 使用流程

1. **登录**：左侧「登录账号」→「扫码登录」→ 在弹出的窗口点右上角「登录」→ 手机微信扫码。成功后窗口自动关闭，Cookie 自动入库。
2. **订阅**：左侧「公众号」→「添加公众号」→ 粘贴该号任意一篇文章链接，自动解析 `__biz` 并换算 `book_id`。
3. **等待采集**：新号会立即入队一次，之后按自适应排期跑。号名在首采后从正文页自动回填。
4. **可选**：配置推送机器人；在设置里调整采集间隔。

## 数据位置

```
%APPDATA%\mp-hawk\
  mp-hawk.db      # SQLite（WAL），公众号 / 文章 / 日志 / 设置
  mp-hawk.log     # 运行日志（滚动，2MB × 4）
```

可用环境变量 `MPHAWK_DATA_DIR` 覆盖数据目录（便携模式）。

## 开发

```bash
pip install -r requirements.txt
cd frontend && npm install && npm run build
cd .. && python run_client.py
```

开发态前端热更新：

```bash
cd frontend && npm run dev          # vite dev server，代理 /api 到 127.0.0.1:18888
python -m uvicorn mp_hawk.app:app --host 127.0.0.1 --port 18888
```

## 打包

```bat
build_win.bat
```

产物：`dist\mp-hawk\mp-hawk.exe`（onedir 绿色版，整目录压缩分发）。

技术要点：
- 前端 `dist` 由 `mp-hawk.spec` 打进包内（`_MEIPASS/frontend/dist`），路径统一走 `mp_hawk/paths.py`
- 窗口加载的是 `http://127.0.0.1:<动态端口>/`，不是 `file://`——前端用相对路径请求 `/api`，必须有同源后端
- 命名互斥体防双开：两个进程同跑会抢同一 SQLite 并双跑采集，触发风控

## 目录结构

```
run_client.py     # 桌面入口：单实例锁 → 本地服务 → WebView2 窗口
mp-hawk.spec      # PyInstaller 配置（onedir）
build_win.bat     # 一键构建（前端 + 打包）
mp_hawk/
  app.py          # FastAPI 路由 + 静态托管（无认证）
  paths.py        # 开发态/打包态路径解析，数据目录
  login_flow.py   # 扫码登录：窗口 + Cookie 提取 + 验活入库
  worker.py       # 调度器 + 串行消费队列 + 自适应排期
  weread.py       # 微信读书接口封装（风控码识别/节流/签名）
  db.py           # SQLite WAL + SCHEMA + 触发器 + 迁移
  notify.py       # Webhook 推送
frontend/         # Vue3 + Element Plus（npm run build → dist）
scripts/          # selfcheck 自检 / backfill 回填
assets/           # 图标
```

## 环境要求

- Windows 10 1803+ 或 Windows 11
- WebView2 Runtime（Win11 自带；Win10 若缺失需安装，程序启动失败会提示）

## 免责

采集依赖微信读书登录态，仅用于个人订阅内容的本地归档。请遵守微信读书用户协议，控制采集频率，勿用于批量抓取或商业分发。
