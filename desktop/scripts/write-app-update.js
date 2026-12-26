#!/usr/bin/env node
/**
 * 打包后写入 resources/app-update.yml（electron-updater 的运行时更新源配置）。
 *
 * 背景：打包时 package.json 的 build.publish 未配置，因此 electron-builder 默认不写 app-update.yml；
 * 而运行时通过 autoUpdater.setFeedURL() 覆盖更新源又依赖 app-update.yml 存在（electron-updater 读取时
 * 对缺失文件会直接报错）。这里写入占位 generic 配置，实际更新源由服务端 /api/v1/meta/build 的
 * desktop.update_url（或 ORBIT_DESKTOP_UPDATE_URL）在运行时决定。
 *
 * 用法：node scripts/write-app-update.js [输出目录，默认 release/win-unpacked/resources]
 */
const fs = require('node:fs')
const path = require('node:path')

const root = path.resolve(__dirname, '..')
const targetDir = process.argv[2]
  ? path.resolve(process.argv[2])
  : path.join(root, 'release', 'win-unpacked', 'resources')

const content = "provider: generic\nurl: ''\n"
fs.mkdirSync(targetDir, { recursive: true })
const out = path.join(targetDir, 'app-update.yml')
fs.writeFileSync(out, content, 'utf8')
console.log(`[app-update] 已写入 ${out}`)
