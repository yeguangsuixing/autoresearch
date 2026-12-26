#!/usr/bin/env node
/**
 * 生成 electron-updater generic provider 的 latest.yml（静默自动更新的元数据）。
 *
 * 用法：
 *   node scripts/gen-update-feed.js --src <安装包路径> --out <输出目录> [--version 0.4.0]
 *
 * 产物（写入输出目录，供服务器 /desktop-updates/ 或任意静态目录托管）：
 *   latest.yml                         版本、文件名、sha512、大小、发布日期
 *   <安装包文件名>.blockmap             差分更新块映射（与 latest.yml 同目录）
 *   <安装包文件名>                      安装包本体（若不在输出目录则复制）
 *
 * electron-builder 在未配置 publish 时默认不会生成 latest.yml：这里按 electron-updater 的格式
 * 直接生成（与 electron-builder 输出字段一致：version / files[] / path / sha512 / releaseDate）。
 */
const fs = require('node:fs')
const path = require('node:path')
const crypto = require('node:crypto')

function parseArgs(argv) {
  const out = {}
  for (let i = 0; i < argv.length; i += 1) {
    const a = argv[i]
    if (a.startsWith('--')) {
      const key = a.slice(2)
      const next = argv[i + 1]
      if (next && !next.startsWith('--')) {
        out[key] = next
        i += 1
      } else {
        out[key] = true
      }
    }
  }
  return out
}

function sha512Base64(file) {
  return crypto.createHash('sha512').update(fs.readFileSync(file)).digest('base64')
}

function yamlQuote(value) {
  const s = String(value)
  return `'${s.replace(/'/g, "''")}'`
}

function main() {
  const args = parseArgs(process.argv.slice(2))
  if (!args.src) {
    console.error('[gen-update-feed] 需要 --src <安装包路径>')
    process.exit(1)
  }
  const src = path.resolve(args.src)
  if (!fs.existsSync(src)) {
    console.error(`[gen-update-feed] 找不到安装包：${src}`)
    process.exit(1)
  }
  const pkg = JSON.parse(fs.readFileSync(path.join(__dirname, '..', 'package.json'), 'utf8'))
  const version = String(args.version || pkg.version || '').replace(/^v/i, '')
  const outDir = args.out ? path.resolve(args.out) : path.dirname(src)
  fs.mkdirSync(outDir, { recursive: true })
  const fileName = path.basename(src)
  const destExe = path.join(outDir, fileName)
  if (path.resolve(destExe) !== src) fs.copyFileSync(src, destExe)

  // 差分更新块映射：electron-builder 打包时已生成 <exe>.blockmap；没有则跳过（全量下载仍可用）
  const srcBlockmap = `${src}.blockmap`
  const destBlockmap = `${destExe}.blockmap`
  if (fs.existsSync(srcBlockmap)) {
    if (path.resolve(srcBlockmap) !== path.resolve(destBlockmap)) fs.copyFileSync(srcBlockmap, destBlockmap)
  }

  const stat = fs.statSync(destExe)
  const sha512 = sha512Base64(destExe)
  const releaseDate = new Date(stat.mtimeMs).toISOString()
  // URL 中对空格等字符做百分号编码，服务端静态托管会解码回实际文件名
  const urlName = encodeURIComponent(fileName).replace(/%2F/g, '/')
  // 与 electron-builder 的 latest.yml 结构保持一致（文件列表 + 顶层 path/sha512）
  const lines = [
    `version: ${version}`,
    'files:',
    `  - url: ${yamlQuote(urlName)}`,
    `    sha512: ${yamlQuote(sha512)}`,
    `    size: ${stat.size}`,
    `path: ${yamlQuote(fileName)}`,
    `sha512: ${yamlQuote(sha512)}`,
    `releaseDate: ${yamlQuote(releaseDate)}`,
    '',
  ]
  fs.writeFileSync(path.join(outDir, 'latest.yml'), lines.join('\n'), 'utf8')
  console.log(`[gen-update-feed] ${path.join(outDir, 'latest.yml')} ← ${fileName} (${version}, ${stat.size} bytes)`)
}

main()
