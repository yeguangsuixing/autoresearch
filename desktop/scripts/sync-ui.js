#!/usr/bin/env node
/**
 * 把 ../frontend/dist 同步到 desktop/ui，供 Electron 的 app:// 协议与打包使用。
 * 用法：node scripts/sync-ui.js
 */
const fs = require('node:fs')
const path = require('node:path')

const root = path.resolve(__dirname, '..')
const src = path.resolve(root, '..', 'frontend', 'dist')
const dest = path.join(root, 'ui')

if (!fs.existsSync(path.join(src, 'index.html'))) {
  console.error(`[sync-ui] 未找到 ${src}/index.html，请先在 frontend 目录执行 npm run build`)
  process.exit(1)
}

fs.rmSync(dest, { recursive: true, force: true })
fs.mkdirSync(dest, { recursive: true })
fs.cpSync(src, dest, { recursive: true })

let count = 0
function walk(dir) {
  for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
    const p = path.join(dir, entry.name)
    if (entry.isDirectory()) walk(p)
    else count += 1
  }
}
walk(dest)
console.log(`[sync-ui] 已同步 ${count} 个文件 → ${dest}`)
