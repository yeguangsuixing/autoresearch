# 桌面端更新源（固定仓库目录）

本目录是 Orbit 桌面端更新源（electron-updater generic provider），由 `desktop/scripts/publish-release-dir.js` 维护，并随仓库提交；部署时把 `ORBIT_DESKTOP_UPDATE_DIR` 指向本目录即可。

- `latest.yml`：当前最新版本、安装包文件名、sha512、大小与发布日期；后端 `/api/v1/meta/build` 的 `latest_version` / `download_url` / `update_url` 自动从这里推导。
- `Orbit Setup <version>.exe`：Windows 安装包，约 122 MB，使用 **Git LFS** 跟踪（见根目录 `.gitattributes`）。
- `Orbit Setup <version>.exe.blockmap`：增量更新块映射（普通 Git 文件）。

## 保留策略

- 最多保留最近 **5 个小版本**（目录中安装包总数不超过 5）。
- 最多保留最近 **3 个大版本**（跨 4 个及以上大版本时，更旧的大版本全部清理）。
- 发布新版本时自动清理超出策略的旧安装包及其 `.blockmap`，`latest.yml` 始终指向最新版本。

## 发布新版本

```powershell
cd desktop
npm run dist:win
npm run publish-release-dir -- --src "release/Orbit Setup 0.6.0.exe"
cd ..
git add desktop-updates
git commit -m "发布桌面端 0.6.0"
git push
```

推送后，GitHub Actions 工作流 `.github/workflows/desktop-release.yml` 会自动按 `latest.yml` 的版本号创建/更新 GitHub Release（tag 为 `v<version>`），并上传安装包、`.blockmap` 与 `latest.yml` 作为 Release 附件，例如：
`https://github.com/yeguangsuixing/autoresearch/releases/tag/v0.5.0`。手动改本目录的说明/脚本也会触发一次 Release 同步（始终按当前 `latest.yml` 的版本号更新对应 Release）。

## 部署注意

服务器首次拉取需要 Git LFS：

```bash
sudo apt-get install -y git-lfs   # 或对应发行版的安装方式
git lfs install
git lfs pull
```

之后 `git pull` 会自动更新本目录下的安装包与 `latest.yml`，重启后端即可生效。

不要把 LFS 指针文件当安装包：若发现 `Orbit Setup *.exe` 只有一两百字节，执行 `git lfs pull` 重新拉取。
