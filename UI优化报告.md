mp-hawk 公众号采集服务前端 UI 全面优化报告

日期：2026-11-21
执行：fe-dev 智能体
范围：仅 UI 层（frontend/src 下 .vue/.css 视图代码），未动业务逻辑、API 调用与后端，未重启服务。
依据：mp-hawk-conventions 技能（UI 约定·视觉定稿）+ ui-design-standard 技能（§0/§2/§4 自检）审查 13 个视图页后逐项落地；对齐 videodl 同期优化手法（骨架屏、状态小圆点、数字等宽右对齐、focus-visible 焦点环、空态文案细分）。

一、全局层（styles/index.css 重构）

1. 设计 token 补齐：新增 --primary-soft（品牌色 8% 悬浮底）、--blue、--shadow-1/--shadow-2 两级投影，暗色主题同步覆盖，投影/hover 底不再散落硬编码。
2. EP 变量桥接扩展：补 --el-color-success/warning/danger/error、--el-border-color-lighter、--el-border-radius-base，EP 弹窗/表单校验/危险按钮全站继承品牌 token。
3. 状态胶囊全站统一：.pill 提升为全局类（浅底描边圆角胶囊 + 5px 前置小圆点，电流色圆点），new/skip/fail/risk/restricted/missed/plain 语义一套，原来 Feeds 与 Logs 各写一份且无圆点。
4. 状态小圆点 .st-dot（ok 带光晕/off/warn/run/bad）：替代 Users/Queue 里的手写"●/○/▲"符号。
5. 页头与工具条节奏统一：.page-head/.toolbar/.stat/.grow/.sub-h 上收为全局类，各页删除重复 scoped 定义，间距节奏全站一致（工具条 12px、页头 14px）。
6. 空态容器 .empty-tip：居中细分文案 + e-act 引导操作链接；el-empty 描述色统一。
7. 焦点可达性：focus-visible 焦点环补 EP 组件（按钮/输入/选择器），输入框聚焦统一品牌色内外发光。
8. 行 hover 过渡 .12s、滚动条 hover 变深、暗色下 row-bad/投影/primary-soft 全部适配。

二、布局与响应式（BasicLayout.vue）

1. 窄屏（<=900px）侧栏收窄为 64px 图标栏：品牌只留 Logo、分组标题与文字隐藏、底部账号卡纵向收窄；内容区留白压缩。
2. 页头样式去重（改用全局类），矮屏密度档/极端矮屏 zoom 档保持不变（既有定稿）。

三、各页面改动

1. Feeds.vue：异常告警文案按口径去除"受限"（受限文不是异常，技能铁律）；空态细分"没有匹配的公众号（清除筛选）/还没有公众号（立即添加）"；统计显示"匹配 X / Y"；工具条与 pill 样式去重。
2. Logs.vue：新增总数统计、刷新按钮带 Refresh 图标；空态细分（筛选无结果 vs 暂无日志）；pill 全局化。
3. ApiLogs.vue：同 Logs 处理（统计/刷新图标/空态细分），工具条去重。
4. Users.vue：在线/离线状态换 .st-dot（在线绿点带光晕）；"绑定公众号"数字列改右对齐；空态引导。
5. Cookies.vue：状态列换统一 pill（可用/冷却中/其他）；统计改"可用 X / Y 个"；最近错误空值显"—"且错误红字；空态引导。
6. MyCookies.vue：v-loading 遮罩改骨架屏（全站加载态定稿）；状态 pill 统一；最近错误同样处理。
7. Keys.vue：加载态改骨架屏；空态 el-empty 规范化（image-size 收敛）；"重置/吊销"危险操作从卡内上移到工具条（常驻可见）；今日/累计调用数字千分位；管理表"启用/已吊销"换 pill；接口文档改为低调文字链。
8. Webhooks.vue：归属"全局/私有"换统一 pill；空态已有引导保持。
9. Queue.vue：执行流水状态符号换 .st-dot（执行中/排队/到期）；补空态文案。
10. Home.vue：告警条"⚠"字符换 WarningFilled 图标组件（禁 emoji/符号当图标）。
11. Login.vue：输入框深底 #14161b、圆角 8px 与内页一致；按钮补 focus-visible 态；小屏 20px 内边距防贴边。登录页独立深色门面（定稿保持）。

四、未做（按定稿与约束）

1. 不上卡片视图/列配置拖拽（用户定稿否决项）。
2. 侧栏保持深色（2026-11-20 用户确认）。
3. 不动滚动归属/矮屏档位（既有定稿且已验证过的指纹）。
4. 不改任何接口调用、参数与业务逻辑；受限文口径仅修正文案，不改 isBad 判定（判定本就只认 fail/risk）。

五、核验结果

1. pnpm build（vue-tsc -b && vite build）：通过，exit 0，8.47s 出包，产物落 frontend/dist。
2. python3 scripts/selfcheck.py：自检通过（无缺失定义/重复路由/无对应接口）。
3. 产物抽查：index-dMxu7T8e.css 含 st-dot/e-act/primary-soft/row-bad/skel/focus-visible；BasicLayout CSS 含 max-width:900px 响应式；index.html 引用 hash 与产物一致。
4. nginx 8888 首页 200，静态托管直接生效（新构建已落盘，无需重启）。
5. git 提交：a25206c（中文一行式，改动清单留痕）。
