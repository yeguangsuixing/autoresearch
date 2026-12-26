# Orbit 桌面端（Electron）

本地界面 + 连接远程 Orbit 服务器的 PC 桌面客户端。界面（`frontend/dist`）随安装包本地托管，数据与 Agent 全部走远程服务器，因此界面启动快、不依赖服务器托管静态资源，升级桌面端与升级服务器互不影响。

## 架构

```text
Electron 主进程 (main.js)
├── app:// 自定义协议 ──→ desktop/ui（由 frontend/dist 同步而来，hash 路由）
├── 设置窗口 (setup.html) ── 首次启动或菜单「切换服务器…」时填写服务器地址
├── preload.js ── 注入 window.__ORBIT_API_BASE__ / window.__ORBIT_DESKTOP__ / window.orbitDesktop
├── 托盘（显示主窗口 / 重新加载 / 切换服务器 / 退出）+ 关闭窗口最小化到托盘
├── 系统通知（页面通过 orbitDesktop.notify 触发，点击通知回到对应页面）
└── 窗口位置/大小记忆（userData/config.json）
```

- 前端 `api/client.ts` 的 `getApiBase()` 读取 `window.__ORBIT_API_BASE__`；网页版该值为空，仍走同源 `/api/v1`，行为不变。
- 桌面端路由自动切到 hash 模式（`window.__ORBIT_DESKTOP__`），网页版保持 history 模式。
- 服务器地址保存在 `%APPDATA%/orbit-desktop/config.json`（macOS/Linux 为对应 userData 目录）：
  ```json
  { "serverUrl": "http://192.168.1.10:8000", "closeToTray": true, "windowBounds": { "x": 100, "y": 100, "width": 1440, "height": 900 } }
  ```
- 后端默认 `ORBIT_CORS_ORIGINS=*`，`app://bundle` 来源的请求可直接跨域访问；如服务器收紧了 CORS，需要把 `app://bundle`（或 `null`）加入白名单。

## 开发

要求：Node 20+；先在 `frontend` 构建最新界面。

```powershell
cd frontend
npm install
npm run build

cd ..\desktop
npm install
node node_modules\electron\install.js   # 若 npm 未自动下载 Electron 二进制时手动执行一次
npm run sync-ui                          # 把 ../frontend/dist 同步到 desktop/ui
npm start                                # 启动桌面端
```

> `node_modules\electron\install.js`：部分 npm 版本默认拦截 install scripts，Electron 二进制不会自动下载，手动执行一次即可。`npm run sync-ui` 会在 `frontend/dist` 更新后重新同步界面。

## 打包

```powershell
npm run dist:win      # Windows x64 NSIS 安装包 → release/Orbit Setup <version>.exe
npm run dist:mac      # macOS dmg（需在 macOS 上构建）
npm run dist:linux    # Linux AppImage / deb
```

- 打包前会自动 `sync-ui`，把最新 `frontend/dist` 打进安装包。
- 未配置代码签名证书时 electron-builder 会跳过签名，首次运行 Windows SmartScreen 可能提示；正式分发需配置证书并在 `package.json` 的 `build.win` 里指定。
- 图标在 `assets/icon.png`（256×256）与 `assets/tray.png`（托盘/窗口图标）。

## 冒烟测试（无需人工点界面）

```powershell
# 主窗口：加载 app://bundle、注入 apiBase、跨域请求 /api/v1/meta/build 返回 200
$env:ORBIT_DESKTOP_CONFIG="$env:TEMP\orbit-smoke.json"
[System.IO.File]::WriteAllText($env:ORBIT_DESKTOP_CONFIG, '{"serverUrl":"http://127.0.0.1:8000"}')
node_modules\electron\dist\electron.exe . --smoke

# 设置窗口：无配置启动时进入 setup.html，检查输入框与 orbitDesktop API
[System.IO.File]::WriteAllText($env:ORBIT_DESKTOP_CONFIG, '{}')
node_modules\electron\dist\electron.exe . --smoke
```

输出 `SMOKE_RESULT {...}` / `SMOKE_SETUP_RESULT {...}` 即通过；设置 `ORBIT_SMOKE_SAVE=http://127.0.0.1:8000` 可自动执行一次「保存服务器 → 进入主窗口」链路。

版本握手另有专项验证：

```powershell
# 版本号比较与本地界面哈希的纯函数单测
node scripts/test-version-policy.js

# 把 ORBIT_DESKTOP_CONFIG 指向一个返回不同 build / latest_version / min_version 的测试服务器，
# SMOKE_RESULT 会带 updateState（ok / ui-stale / desktop-outdated / unsupported）
# 与 hasUpdateBanner / updateBannerText；设置 ORBIT_SMOKE_REMOTE=1 会在 ui-stale 时点击
# 「改用服务器界面」并输出 SMOKE_REMOTE_RESULT（导航到服务器地址）。
```

## 首次使用

1. 双击安装并启动 Orbit，首次进入「连接 Orbit 服务器」窗口；
2. 输入服务器地址（如 `http://192.168.1.10:8000` 或 `https://orbit.example.com`），点「测试连接」；
3. 点「保存并进入」，之后每次启动直接进主界面；需换服务器时用菜单「文件 → 切换服务器…」或托盘菜单。

## 通知、工具提问与桌面端体验

- **通知实时推送**：后端用户通知在事务提交后经 SSE 广播 `notification` 事件（`user_notifications._queue_notify_event` + Session `after_commit`），前端收到后立即弹系统通知，不再等 30 秒轮询；窗口不在前台时任务栏闪烁（`flashFrame`）。点击系统通知会聚焦主窗口、跳转到通知对应页面，并把该条通知标记已读（主进程回传 `{ path, notificationId }`）。`critical` 级别以高优先级展示。
- **工具提问（`ask_user`）提醒**：前端全局待回答问题（草稿 + 协调者）通过 `orbitDesktop.syncPending(items)` 同步到主进程：
  - 新问题到达时弹系统通知，内容为「目标/草稿标题 + 问题 + 可选选项」，点击通知打开对应页面并自动弹出回答框；
  - 任务栏叠加红点（Windows `setOverlayIcon`）、托盘图标切换为带红点版本、托盘菜单列出「待回答的问题（N）」并可点击直达；
  - 同一问题只提醒一次（按 `kind:target_id:created_at:问题文本` 去重，记录在 `config.notifiedPendingKeys`），重启应用不会重复提醒，应用关闭期间新到的问题下次启动会提醒一次；
  - 后端在 `ask_user` 产生待回答问题时广播 `chat.question` / `goal.chat` SSE 事件，正在运行的桌面端可立即刷新，不必等 30 秒轮询。
- **托盘与角标**：托盘提示实时显示「N 个待回答 · M 条未读 · K 个对话生成中」；非 Windows 平台同时设置 Dock/任务栏数字角标（`app.setBadgeCount`）。
- **后台不掉线**：主窗口设置 `backgroundThrottling: false`，最小化/隐藏到托盘时仍保持 SSE 连接、通知与待回答轮询；切到后台时前端还会主动刷新一次未读与待回答。首次关闭窗口隐藏到托盘时提示一次「仍在后台运行」。
- **对话生成中阻止睡眠**：草稿对话、目标协调者对话、模型训练专家对话生成期间向主进程上报 `setRunning`，主进程用 `powerSaveBlocker('prevent-app-suspension')` 阻止系统进入睡眠，全部结束后自动恢复。
- **全局快捷键**：`Ctrl+Shift+O`（macOS 为 `Cmd+Shift+O`）在任意应用中呼出/隐藏 Orbit 主窗口。
- **窗口菜单**：「窗口」菜单提供「关闭窗口时最小化到托盘」与「开机自动启动」开关（开机自启在打包后的安装版生效）；窗口缩放比例会记忆到配置。
- **首次隐藏提示**：首次点关闭隐藏到托盘时发一条静默系统通知，说明应用仍在后台运行。

## 托盘快捷面板

左键单击托盘图标（或右键菜单「打开快捷面板」）弹出一个无边框、置顶、不占任务栏的快捷面板（`tray-panel.html`，宽 380px，高度随列表内容在 360~600px 之间），点击面板外部或按 Esc 自动隐藏；再次点击托盘图标收起。

面板内容：

- 顶部：连接服务器 `host:port` 及健康状态圆点（每 30 秒用 `/healthz` 探测一次，不可达变红）、刷新、隐藏；
- 统计：待回答问题数 / 未读通知数 / 生成中对话数；
- **待回答问题**：标题 + 问题原文 + 可选选项，点击打开主窗口对应页面（目标页/草稿页）并自动弹出回答框；
- **未读通知**：最近 6 条未读通知（标题、正文、严重度、时间），点击打开对应页面并标记已读；
- 快捷入口：首页、项目中心、运行环境、存储管理、运维平台、接入文档；
- 底部：刷新状态、显示主窗口、检查更新、退出 Orbit。

实现要点：

- 面板窗口为单例（`trayPanelWindow`），启动时预创建并隐藏，`blur` 隐藏、关闭拦截为隐藏，复用不重建；
- 定位使用纯函数 `computeTrayPanelPosition(trayBounds, panelSize, workArea)`（`desktop/tray-layout.js`）：按托盘图标位置与显示器工作区计算，底部任务栏时向上展开、顶部任务栏时向下展开，水平居中并夹在工作区内，多显示器场景下使用托盘所在屏幕的工作区；托盘边界无效时贴右下角；
- 托盘左键单击经过 220ms 防抖区分单击/双击：单击开合快捷面板，双击直接显示主窗口；右键弹出托盘菜单（新增「打开快捷面板」）；
- 状态数据由主进程 `trayPanelState()` 汇总：`badge`（待回答/未读/生成中）、`pending`（来自 `orbit:sync-pending`）、`notifications`（前端通过 `orbitDesktop.setUnread(count, items)` 同步最近未读）、`serverOk`；
- 面板按钮通过 `orbitDesktop.trayAction(action, payload)` 调主进程：`open-pending` / `open-notification` / `open-path` / `show-main` / `check-update` / `hide` / `quit` / `refresh`。

纯函数单测与面板冒烟：

```powershell
node scripts/test-tray-layout.js            # 定位计算单测

$env:ORBIT_DESKTOP_CONFIG="$env:TEMP\orbit-smoke-tray.json"
[System.IO.File]::WriteAllText($env:ORBIT_DESKTOP_CONFIG, '{"serverUrl":"http://127.0.0.1:8000"}')
$env:ORBIT_SMOKE_TRAY_PANEL = "1"
node_modules\electron\dist\electron.exe . --smoke
```

输出 `SMOKE_TRAY_PANEL_RESULT`（面板标题、`trayAction` 可用、待回答/未读条目数）与 `SMOKE_TRAY_ACTION_RESULT`（点击第一条待回答后面板隐藏、主窗口显示）即通过。

桌面端专项冒烟（验证角标、待回答同步、防休眠与托盘状态）：

```powershell
$env:ORBIT_SMOKE_BADGE = "1"
node_modules\electron\dist\electron.exe . --smoke
```

输出 `SMOKE_BADGE_RESULT`（应看到 `badge.pending=2`、`badge.unread=2`、`badge.running=1`、`trayAlert=true`、`powerBlocker=true`）与 `SMOKE_BADGE_CLEAR`（清理后 `pending=0`、`running=0`、`powerBlocker=false`）即通过。

## 服务端升级与客户端版本兼容

服务端升级后，旧桌面端可能还在用安装包内置的旧界面（`desktop/ui`）。处理机制如下：

1. **构建握手**：服务端 `GET /api/v1/meta/build` 返回 `build`（服务器 `frontend/dist/index.html` 的 sha256 前 12 位），以及桌面端版本策略 `desktop: { latest_version, min_version, download_url, remote_ui }`；桌面端启动时和每 5 分钟各拉取一次，与本地内置界面构建（`LOCAL_UI_BUILD`，同一哈希口径）及自身版本比较。
2. **界面过期 → 改用服务器最新界面**：服务器 `build` 与本地内置不一致时，弹出提示/页面横幅「服务器界面已更新」，可一键「改用服务器界面」（主窗口 `loadURL` 到服务器地址，仍由 preload 注入桌面端能力，页面使用 hash 路由）；下次服务端升级只需刷新即可，无需重新安装桌面端。选「稍后」本轮不再打扰，服务器再次构建变化后会重新提示。
3. **桌面端有新版本 → 提示下载**：服务器 latest.yml 中的最新版本号（或未托管更新目录时用 `ORBIT_DESKTOP_LATEST_VERSION`）高于当前版本时提示（不阻断）；`ORBIT_DESKTOP_DOWNLOAD_URL` 可显式指定安装包地址（未配置时按更新目录推导，「下载新版桌面端」按钮通过系统浏览器打开）。
4. **API 不兼容 → 强制升级**：服务器配置 `ORBIT_DESKTOP_MIN_VERSION`，低于该版本的桌面端会弹窗要求升级并给出下载地址。
5. **旧服务器兼容**：服务器未返回 `desktop` 字段时按「仅比较 build」处理；`build` 为 `unknown`（未构建前端）时不触发提示。
6. **手动检查**：菜单「文件 → 检查更新」、托盘菜单「检查更新」可立即重新拉取策略。

服务端策略通过环境变量（或 `.env`）配置（更新源目录固定为仓库根下的 `desktop-updates/`）：

```powershell
ORBIT_DESKTOP_UPDATE_DIR=<仓库根>/desktop-updates
# 可选覆盖项（默认都从更新目录 latest.yml 自动推导）
# ORBIT_DESKTOP_MIN_VERSION=0.2.0
# ORBIT_DESKTOP_DOWNLOAD_URL=https://orbit.example.com/desktop/Orbit-Setup-0.5.0.exe
```

发版流程：`npm run dist:win` 打包，再执行 `npm run publish-release-dir` 把新安装包写入仓库 `desktop-updates/`（自动生成 `latest.yml` 并按「最近 5 个小版本 / 最多 3 个大版本」清理旧包），随后提交并推送仓库即可；服务端 `git pull` 后重启即在固定路径拿到更新源，不需要手工拷贝安装包或维护最新版本号。如遇不兼容 API 变更，再把 `ORBIT_DESKTOP_MIN_VERSION` 提高。`0.1.0` 及更早版本没有版本握手逻辑，需要手动升级一次到带握手的版本，之后即可享受自动提示与界面回退。

## 实验监控置顶小窗

面向自动研究「长时间跑实验」的值守场景，桌面端新增无边框置顶监控小窗（`monitor.html`，默认 420×560，可缩放并记忆位置）：

- **数据来源**：后端 `GET /api/v1/monitor/active` 返回当前用户可见项目内的活跃目标（有运行中实验或状态为研究中/干预中/已暂停）、每个目标下的运行中实验（进度、阶段、指标、设备/槽位、已运行时长、真实/模拟与运行环境名）、槽位占用与近 24 小时失败/中断实验。渲染进程每 10 秒轮询一次，并在 SSE `goal.*` / `experiment` / `project.*` / `chat` 事件后 600ms 内触发刷新，通过 `orbitDesktop.syncMonitor(data)` 同步给主进程。
- **界面内容**：顶部统计（运行中实验、活跃目标、槽位占用、待回答问题）；活跃目标卡片显示目标名、状态、待回答标记、项目名、槽位占用与最佳指标；每个运行中实验显示 `EXP-序号`、设备、进度条与百分比、阶段、指标摘要、已运行时长，真实实验带运行环境名标签；下方列出近 24 小时失败/中断实验（设备、原因、完成时间）；点击目标或实验打开主窗口对应目标页。
- **入口**：托盘右键菜单「实验监控小窗（N 个实验运行中）」、托盘快捷面板「实验监控」区块的「置顶小窗」、窗口菜单「实验监控置顶小窗」、全局快捷键 `Ctrl+Shift+M`（macOS 为 `Cmd+Shift+M`）；上次关闭时保持打开则下次启动自动恢复（`config.monitorOpen`）。
- **托盘联动**：托盘提示追加「N 个实验运行中」，快捷面板新增实验监控区块（运行中/槽位、前 3 个目标与实验进度，点击打开目标页），面板高度会随之自适应（上限 720px）。
- **小窗行为**：置顶（`floating`）、不拦截关闭（关闭即隐藏、实例复用）、位置越界自动夹回工作区、窗口尺寸与位置保存在 `config.monitorBounds`；小窗头部「刷新」会通知渲染进程立刻拉取最新数据。

冒烟验证（注入示例监控数据渲染小窗与托盘面板）：

```powershell
$env:ORBIT_DESKTOP_CONFIG="$env:TEMP\orbit-smoke-mon.json"
[System.IO.File]::WriteAllText($env:ORBIT_DESKTOP_CONFIG, '{"serverUrl":"http://127.0.0.1:8000"}')
$env:ORBIT_SMOKE_MONITOR = "1"
$env:ORBIT_SMOKE_MONITOR_SHOT = "release\monitor-window-smoke.png"   # 可选：保存截图
node_modules\electron\dist\electron.exe . --smoke
```

输出 `SMOKE_MONITOR_RESULT`（`running=2`、`goals=1`、`exps=2`、`failures=1`、`slots="2/2"`、`emptyVisible=false`）与 `SMOKE_MONITOR_ACTION_RESULT`（点击目标卡片后 `mainVisible=true`）即通过。

## 快捷处理（不用打开主窗口）

- **托盘面板一键回答 `ask_user`**：单问题且带可选项的待回答条目下方显示选项按钮（`tray-quick-option`），点击直接把答案提交（`orbitDesktop.trayAction('quick-answer', {...})` → 主进程转发 `orbit:quick-answer` → 渲染进程 `handleQuickAnswer` 带令牌调用草稿/协调者 SSE 接口），面板保持打开；后端 `/api/v1/pending-questions` 新增 `question_id`（草稿 `pending_question.id`），草稿回答可精确匹配提问。多题或无选项的问题仍需点条目打开主窗口填写。
- **监控小窗暂停/恢复目标**：目标卡片头部对所有者显示「暂停」/「恢复」按钮（`monitor-goal-action`），调用 `monitorAction('goal-action', { goalId, action })` 转发 `orbit:quick-action` 由渲染进程 `POST /goals/{id}/pause|resume`，并乐观显示「暂停中…/恢复中…」；存在冻结槽位时禁用恢复并提示到目标页处理。
- **监控面板同样可快捷回答**：托盘面板「实验监控」区块列出运行中实验进度与槽位，头部「置顶小窗」按钮打开监控小窗。

快捷处理冒烟：`ORBIT_SMOKE_TRAY_PANEL=1` 的 `SMOKE_TRAY_PANEL_RESULT` 带 `quickOptions=2`、`monitorGoals=1`，并输出 `SMOKE_TRAY_QUICK_ANSWER`（转发 `{ kind: 'goal', answer: 'A' }` 且面板仍打开）；`ORBIT_SMOKE_MONITOR=1` 的 `SMOKE_MONITOR_RESULT` 带 `goalActions=1`，并输出 `SMOKE_MONITOR_GOAL_ACTION`（转发 `{ goalId: 7, action: 'pause' }`）。

## 通知分级与降噪

- **分类开关**：提示 / 警告 / 严重 三个级别可分别开启或关闭（总开关「启用桌面端系统通知」优先）。
- **免打扰时段**：默认 22:00–08:00（支持跨午夜），时段内不弹提示/警告通知；严重（critical）通知仍会提醒，除非在分类里关闭严重级别。
- **静音目标/项目**：通知中心每条通知右侧有「静音」按钮，可对所属目标或项目静音（只影响桌面端系统通知，站内通知中心仍照常显示）；已静音列表与「全部恢复」在通知设置里查看。
- **聚合**：1.5 秒内到达的多条通知合并为一条系统通知（「Orbit 有 N 条新通知」+ 前 3 条标题），点击打开通知中心。
- 偏好保存在 `config.notifyPrefs`（`%APPDATA%/orbit-desktop/config.json`），渲染进程通过 `orbitDesktop.getNotifyPrefs()/setNotifyPrefs(prefs)` 读写；前端 `src/utils/notifyPrefs.ts` 与主进程 `desktop/notify-prefs.js` 使用同一套过滤规则（渲染进程先过滤再发送，主进程用同一规则兜底并负责聚合，避免重复或穿透规则）。
- 入口：顶栏通知中心头部「通知设置」；冒烟 `ORBIT_SMOKE_NOTIFY_PREFS=1` 输出各类过滤判定结果，纯函数单测 `node scripts/test-notify-prefs.js`。

## 断线与离线体验

- **SSE 退避重连**：事件流断开后按 1s → 2s → 4s → 8s → 16s → 30s 退避重连（`src/utils/reconnect.ts`），恢复后重置；断线时前端顶部显示「与服务器的连接已断开，正在自动重连…」横幅并提供「立即重试」。
- **健康探测确认离线**：SSE 断开 1.5 秒后探测 `GET /api/v1/monitor/health`，失败则判定离线并每 5 秒重试；恢复后自动横幅消失并提示「已重新连接服务器」。
- **桌面端联动**：渲染进程通过 `orbitDesktop.setConnectionState({status, attempts, since})` 同步到主进程；离线 8 秒以上发系统通知「与 Orbit 服务器的连接已断开」，恢复后通知「已重新连接」；托盘提示追加「服务器连接中断/重连中」、托盘图标与快捷面板服务器状态圆点变红或变黄，面板顶部显示断线横幅与「诊断」按钮（`tray-connection` / `tray-diagnose`）。
- **连接诊断**：`diagnoseServer()` 依次检查服务器可达（耗时）、`/healthz`（服务名/API 版本/服务器时间）、CORS 响应头、登录鉴权接口（未登录应 401）、`/meta/build` 版本握手与 API 版本兼容、SSE 可达、自动更新源 `latest.yml`。入口：文件菜单/托盘菜单「连接诊断…」（弹窗）、托盘面板「诊断」、设置窗口「测试连接」后的诊断面板（`setup.html` 内嵌结果列表，`orbitDesktop.diagnoseServer(url)` 支持指定地址）。
- **恢复上次页面**：登录后若当前在首页且 `localStorage['orbit.lastRoute']` 保存了非首页路径，自动回到上次停留页面；断线期间不主动清空页面与输入。
- 冒烟：`ORBIT_SMOKE_DIAGNOSE=1` 输出 `SMOKE_DIAGNOSE_RESULT`（对不可达地址应 `ok: false`）；`ORBIT_SMOKE_SETUP_DIAG=http://127.0.0.1:8000` 在设置窗口执行诊断并输出 `SMOKE_SETUP_DIAG_RESULT`（8 项检查全 ✓）。

## 全局快捷输入、多服务器、锁屏与安全存储

- **全局快速发送条（`Ctrl+Shift+Space`）**：无边框置顶小输入条（`quick-input.html`），下拉选择发送对象（待回答的目标/草稿优先，其次活跃目标），输入后 Enter 发送；渲染进程通过 `orbitDesktop.syncQuickTargets()` 提供对象列表、主进程转发 `orbit:quick-send` 由渲染进程带令牌调用协调者/草稿 SSE，发送后 0.7 秒自动隐藏；托盘菜单、文件菜单同入口。
- **托盘 Jump List（Windows）**：开始菜单/任务栏快捷列表增加「显示主窗口 / 实验监控 / 快速发送」，通过 `--show` / `--monitor` / `--quick` 启动参数直接打开对应窗口（单实例二次启动同样支持 `--monitor` / `--quick`）。
- **多服务器**：服务器地址保存为档案列表（`config.servers`，名称+地址），设置窗口顶部列出最近服务器一键切换；托盘与文件菜单「切换服务器」子菜单列出已保存服务器（当前项打勾）与「管理服务器…」。切换服务器会清空登录令牌（不跨服务器复用）并重新加载。设置窗口新增「忽略自签名 HTTPS 证书错误」开关（`orbitDesktop.setInsecureTls`，写入 `config.allowInsecureTls`，仅影响本应用会话证书校验，默认关闭）。代理通过 `ORBIT_DESKTOP_PROXY` 或 `config.proxyUrl` 设置（默认会话 `setProxy`）。
- **锁屏**：`Ctrl+Shift+L` / 托盘与文件菜单「锁定界面」→ 主进程发 `orbit:lock`，前端显示全屏锁屏遮罩（隐藏页面内容），需重新输入当前账号登录密码（调 `/auth/login` 校验，不更换令牌）解锁；系统锁屏/休眠时自动锁定（`config.autoLockOnSystemLock !== false` 时）。
- **登录令牌安全存储**：桌面端令牌不再写 `localStorage`，由主进程 `safeStorage`（Windows DPAPI / macOS Keychain）加密落盘到 userData 下的 `token.dat`（`enc:v1:` 前缀），`orbitDesktop.getToken()/setToken()` 同步读写；安全存储不可用时回退明文并标记。网页版不变。注：`config.json` 仍保存服务器地址等非敏感配置，令牌单独存放且不随配置导出。
- **多屏与休眠**：显示器移除/新增/DPI 变化后自动把越界窗口拉回主屏幕可见区域；系统 `resume` 后主动刷新监控与连接状态；窗口边界越界时启动自动夹回工作区。

冒烟：`ORBIT_SMOKE_QUICK_INPUT=1`（`SMOKE_QUICK_INPUT_RESULT` + `SMOKE_QUICK_SEND_RESULT`）、`ORBIT_SMOKE_TOKEN=1`（`SMOKE_TOKEN_RESULT` 应 `encrypted: true`、`rawContainsPlain: false`）、`ORBIT_SMOKE_LOCK=1`（`SMOKE_LOCK_RESULT`）。

## 日志、崩溃自愈与诊断包

- **日志落盘**：主进程 `console` 输出（含关键 warn/error）同时追加到 `<userData>/logs/orbit.log`，渲染进程 warn/error 与调试输出追加到 `logs/renderer.log`；单文件超过 2MB 自动轮转为 `.1`。
- **渲染进程崩溃自愈**：主窗口 `render-process-gone`（非 clean-exit）时记录日志、发系统通知「Orbit 界面进程异常退出」，800ms 后自动重载恢复页面（同一分钟内只处理一次）；`did-fail-load` 记录到日志便于排查。
- **诊断包导出**：菜单「帮助 → 导出诊断包…」生成 `orbit-diagnostics-<时间>.json`，内容包含应用与 Electron 版本、当前服务器与服务器档案、界面构建、连接与更新状态、令牌安全存储信息、通知偏好、脱敏后的 `config.json`（token/secret/password/key 等字段替换为 `***`）、完整连接诊断结果与主进程/渲染进程日志尾部；导出后在资源管理器中定位文件。`ORBIT_DIAGNOSTICS_OUT=<路径>`（或冒烟）可跳过保存对话框直接落盘；`orbitDesktop.diagnosticsBundle()` 可只读获取诊断包对象。
- 冒烟：`ORBIT_SMOKE_DIAGNOSTICS=1` 输出 `SMOKE_DIAGNOSTICS_RESULT`（诊断检查数、日志大小、配置脱敏情况）。

## 跨平台与发布说明

- **Windows**：NSIS x64 安装包；未配置代码签名证书时 SmartScreen 会提示，正式分发前应在 `build.win` 配置证书（`certificateFile`/`certificatePassword` 或 `sign` 钩子），并给自动更新源使用 HTTPS。
- **macOS**：`npm run dist:mac` 构建 dmg；分发前需要 Apple Developer ID 签名与公证（`notarize`），令牌安全存储走 Keychain（safeStorage），托盘/全局快捷键行为与 Windows 一致（菜单栏图标、dock 角标）。
- **Linux**：`npm run dist:linux` 构建 AppImage/deb；托盘图标依赖桌面环境（`tray.getBounds` 不可用时快捷面板自动贴右下角），令牌安全存储回退为 `basic_text`（建议本地登录密钥环）；AppImage 需要 `--no-sandbox` 或 SUID 沙箱配置。
- 更新源与服务端托管保持跨平台一致；Windows 安装包发布到仓库 `desktop-updates/`（Git LFS），macOS/Linux 安装包同样放在该目录（`.gitattributes` 已覆盖 dmg/AppImage/deb/zip）；最新版本号与下载地址自动从 `latest.yml` 推导。

## 静默自动下载与安装

桌面端集成 `electron-updater`（generic provider），新版本在后台静默下载、空闲时自动重启静默安装：

- **更新源**：服务端 `GET /api/v1/meta/build` 的 `desktop.update_url`（generic provider 根地址，需可访问 `latest.yml` 与安装包）。优先级：环境变量 `ORBIT_DESKTOP_UPDATE_URL` > 本地配置 `updateUrl` > 服务端 `desktop.update_url` > `desktop.download_url` 所在目录。服务端配置 `ORBIT_DESKTOP_UPDATE_DIR` 后会自动在 `/desktop-updates/` 只读托管该目录下的 `latest.yml`、安装包与 blockmap，并按请求的 Host 自动推导 `update_url` 与最新安装包的 `download_url`。
- **检查时机**：应用启动后延迟 15 秒检查一次；之后每 30 分钟最多检查一次（服务器策略每 5 分钟刷新时顺带触发）；菜单「文件 → 检查更新」「帮助 → 检查桌面端更新」、托盘菜单「检查更新」、托盘快捷面板「检查更新」都会立即检查。开发模式默认跳过，可设 `ORBIT_AUTO_UPDATE_FORCE=1` 强制测试；设置 `ORBIT_DISABLE_AUTO_UPDATE=1` 或关闭「窗口 → 自动检查并下载桌面端更新」可禁用。
- **静默下载**：`autoDownload = true`，下载进度通过 `orbit:updater-state` 推送到前端横幅与托盘快捷面板（「正在后台静默下载桌面端新版本 x.y.z（45%）」）；完成后发系统通知「Orbit 新版本已就绪」（点击通知可立即重启安装）。
- **静默安装**：
  - 默认开启「新版本下载后自动重启安装」（`config.silentAutoInstall !== false`）：下载完成后等待 30 秒，仅在「没有生成中的对话、没有待回答问题、主窗口未聚焦或已隐藏」时自动 `quitAndInstall(false, true)` 重启并静默安装；用户正在使用窗口、正在生成对话或有待回答问题时继续等待（窗口失焦后 8 秒、对话结束或待回答问题清空后 10 秒重新检查）；
  - 关闭该开关时：退出应用（托盘退出 / 菜单退出 / 快捷键退出）时自动静默安装（`autoInstallOnAppQuit` + 退出入口调用 `quitAndInstall`），也可点击横幅/通知/托盘面板上的「立即重启安装」。
- **状态展示**：前端横幅显示下载进度/已下载待重启并提供「立即重启安装」按钮；托盘菜单显示「正在下载更新 x%…」或「重启并安装 x.y.z」，退出项变为「退出并安装 x.y.z」；托盘快捷面板顶部显示更新横幅与「重启安装」按钮；窗口「帮助 → 检查桌面端更新」可手动检查并弹出结果。
- **打包配置**：`desktop/resources/app-update.yml` 作为占位配置（`provider: generic, url: ''`）随 `extraResources` 打进安装包 `resources/app-update.yml`，实际更新源运行时由 `setFeedURL` 覆盖；`npm run dist:win` 打包后自动执行 `scripts/write-app-update.js` 补写解包目录的 `app-update.yml`。
- **更新源目录固定在仓库 `desktop-updates/`**：安装包本体（`.exe`，约 122 MB，用 Git LFS 跟踪）和 `.blockmap` 随仓库提交，`latest.yml` 是仓库里的普通文本文件。服务端只需配置 `ORBIT_DESKTOP_UPDATE_DIR=<仓库>/desktop-updates`，部署时 `git pull` 即同步新版本，无需手工拷贝安装包。
- **保留策略**：`npm run publish-release-dir` 发布会自动清理旧版本，**最多保留最近 5 个小版本（版本总数 ≤ 5），且最多保留最近 3 个大版本**（例如 4.x / 3.x / 2.x 各版本保留，1.x 全部清理）。`latest.yml` 始终指向当前发布的最新版本；`ORBIT_DESKTOP_LATEST_VERSION` 不再需要手工配置。发布时若待发布版本低于目录中已有最新版本会中止，避免误发旧版本。

服务端示例配置：

```powershell
# Windows
set ORBIT_DESKTOP_UPDATE_DIR=E:\projects\autoresearch\desktop-updates
# Linux（部署目录为仓库根）
export ORBIT_DESKTOP_UPDATE_DIR=/opt/autoresearch/desktop-updates
```

发版流程：

```powershell
cd desktop
# 1. 发布新版本号并打包（package.json 的 version 或 --config.extraMetadata.version 更新版本号）
npm run dist:win
# 2. 把 release/ 下的最新安装包发布到仓库 desktop-updates/（自动生成 latest.yml 并按保留策略清理旧版本）
npm run publish-release-dir -- --src "release/Orbit Setup 0.6.0.exe"
# 3. 提交并推送安装包与 latest.yml（首次会通过 Git LFS 上传大文件）
git add desktop-updates && git commit -m "发布桌面端 0.6.0" && git push
```

部署服务器 `git pull` 后重启后端即可（更新源目录路径不变）；已安装 0.4.0+ 的桌面端会在下次检查时自动后台下载并在空闲/退出时静默安装，无需用户操作。服务端需能访问 GitHub（或通过其他方式同步仓库），`git pull` 才能拿到 LFS 安装包。

自动更新冒烟（本地静态更新源 + 打包后的 `Orbit.exe`）：

```powershell
# 1) 用任意静态服务器托管 latest.yml（version 高于当前版本）+ 安装包
# 2) 运行打包后的 exe，指定更新源与期望状态 downloaded
$env:ORBIT_DESKTOP_UPDATE_URL = "http://127.0.0.1:18097/"
$env:ORBIT_SMOKE_UPDATER = "downloaded"
# 可选：$env:ORBIT_SMOKE_UPDATER_SHOT = "release\updater-banner-smoke.png" 保留横幅截图
.\release\win-unpacked\Orbit.exe --smoke
```

输出 `SMOKE_UPDATER_RESULT`（`status: "downloaded"`、`version: "0.4.1"`、`currentVersion: "0.4.0"`）、`SMOKE_UPDATER_BANNER`（横幅文案含「已下载完成」「立即重启安装」且 `hasInstall: true`）即通过；纯函数解析/节流单测为 `node scripts/test-update-feed.js`。

## 与网页版的关系

同一份 `frontend/dist`：网页版由 FastAPI 托管在服务器上；桌面端把同一份产物打进安装包，API 指向远程服务器。前端只需 `getApiBase()` 一处可配置基地址，其余代码无需区分。桌面端内置界面过期时，会自动回退到服务器托管的最新前端（此时等价于网页版界面 + 桌面端壳）。
