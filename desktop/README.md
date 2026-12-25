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

## 首次使用

1. 双击安装并启动 Orbit，首次进入「连接 Orbit 服务器」窗口；
2. 输入服务器地址（如 `http://192.168.1.10:8000` 或 `https://orbit.example.com`），点「测试连接」；
3. 点「保存并进入」，之后每次启动直接进主界面；需换服务器时用菜单「文件 → 切换服务器…」或托盘菜单。

## 与网页版的关系

同一份 `frontend/dist`：网页版由 FastAPI 托管在服务器上；桌面端把同一份产物打进安装包，API 指向远程服务器。前端只需 `getApiBase()` 一处可配置基地址，其余代码无需区分。
