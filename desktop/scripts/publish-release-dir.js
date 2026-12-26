#!/usr/bin/env node
/**
 * 将编译好的桌面端安装包发布到仓库固定目录 desktop-updates/。
 *
 * 目录内容：
 *   latest.yml                     当前最新版本（electron-updater generic 更新源）
 *   Orbit Setup <version>.exe      安装包本体（Git LFS 跟踪）
 *   Orbit Setup <version>.exe.blockmap
 *
 * 保留策略（默认）：最近 5 个小版本（版本总数不超过 5），且最多保留最近 3 个大版本
 * （例如 4.0.0 / 3.0.0 / 2.0.0 / 1.0.0 / 0.9.0 只保留前三个大版本）。
 *
 * 用法：
 *   node scripts/publish-release-dir.js
 *   node scripts/publish-release-dir.js --src "release/Orbit Setup 0.5.0.exe"
 *   node scripts/publish-release-dir.js --dir ../desktop-updates --keep-minor 5 --keep-major 3
 */
const fs = require('node:fs')
const path = require('node:path')
const { spawnSync } = require('node:child_process')

const ROOT = path.resolve(__dirname, '..')
const REPO = path.resolve(ROOT, '..')
const DEFAULT_DIR = path.join(REPO, 'desktop-updates')
const VERSION_RE = /^v?(\d+)\.(\d+)\.(\d+)(?:[-+].*)?$/
const EXE_RE = /^Orbit Setup (\d+\.\d+\.\d+)\.exe$/i

function parseArgs(argv) {
  const out = {}
  for (let i = 0; i < argv.length; i += 1) {
    const a = argv[i]
    if (!a.startsWith('--')) continue
    const key = a.slice(2)
    const next = argv[i + 1]
    if (next && !next.startsWith('--')) {
      out[key] = next
      i += 1
    } else {
      out[key] = true
    }
  }
  return out
}

function parseVersion(text) {
  const m = VERSION_RE.exec(String(text || '').trim())
  if (!m) return null
  return { major: Number(m[1]), minor: Number(m[2]), patch: Number(m[3]), text: `${m[1]}.${m[2]}.${m[3]}` }
}

function compareVersion(a, b) {
  return a.major - b.major || a.minor - b.minor || a.patch - b.patch
}

/**
 * 选择要保留的版本：按版本号从新到旧，最多保留 keepMinor 个版本，且最多跨 keepMajor 个大版本。
 * 大版本数超过上限后，更旧的大版本整体丢弃。
 */
function selectRetained(versions, { keepMinor = 5, keepMajor = 3 } = {}) {
  const parsed = versions
    .map((v) => (typeof v === 'string' ? parseVersion(v) : v))
    .filter(Boolean)
    .sort((a, b) => compareVersion(b, a))
  const kept = []
  const majors = new Set()
  for (const v of parsed) {
    if (kept.length >= keepMinor) break
    if (!majors.has(v.major)) {
      if (majors.size >= keepMajor) break
      majors.add(v.major)
    }
    kept.push(v)
  }
  return kept
}

function latestExeInDir(releaseDir) {
  if (!fs.existsSync(releaseDir)) return ''
  const exes = fs.readdirSync(releaseDir).filter((name) => EXE_RE.test(name))
  if (!exes.length) return ''
  exes.sort((a, b) => {
    const va = parseVersion(EXE_RE.exec(a)[1])
    const vb = parseVersion(EXE_RE.exec(b)[1])
    return compareVersion(vb, va)
  })
  return path.join(releaseDir, exes[0])
}

function publishReleaseDir({
  src,
  outDir = DEFAULT_DIR,
  version = '',
  keepMinor = 5,
  keepMajor = 3,
} = {}) {
  const source = path.resolve(src || '')
  if (!src || !fs.existsSync(source)) {
    throw new Error(`找不到安装包：${src || '(未指定 --src)'}`)
  }
  const baseName = path.basename(source)
  const exeMatch = EXE_RE.exec(baseName)
  const ver = parseVersion(version || (exeMatch ? exeMatch[1] : '') || JSON.parse(fs.readFileSync(path.join(ROOT, 'package.json'), 'utf8')).version)
  if (!ver) throw new Error(`无法识别安装包版本：${baseName}`)
  const fileName = `Orbit Setup ${ver.text}.exe`
  const destDir = path.resolve(outDir)
  fs.mkdirSync(destDir, { recursive: true })

  // 防止误把旧版本当成最新发布（例如在旧分支重新构建）
  const existing = fs.readdirSync(destDir)
    .map((name) => EXE_RE.exec(name))
    .filter(Boolean)
    .map((m) => parseVersion(m[1]))
    .filter(Boolean)
  const newestExisting = existing.sort((a, b) => compareVersion(b, a))[0]
  if (newestExisting && compareVersion(ver, newestExisting) < 0) {
    throw new Error(`待发布版本 ${ver.text} 低于目录中已有版本 ${newestExisting.text}，已中止`)
  }

  const destExe = path.join(destDir, fileName)
  if (path.resolve(source) !== path.resolve(destExe)) fs.copyFileSync(source, destExe)
  const srcBlockmap = `${source}.blockmap`
  const destBlockmap = `${destExe}.blockmap`
  if (fs.existsSync(srcBlockmap) && path.resolve(srcBlockmap) !== path.resolve(destBlockmap)) {
    fs.copyFileSync(srcBlockmap, destBlockmap)
  }

  // 复用 gen-update-feed 生成 latest.yml（sha512 / size / releaseDate / URL 编码）
  const feed = spawnSync(
    process.execPath,
    [path.join(__dirname, 'gen-update-feed.js'), '--src', destExe, '--out', destDir, '--version', ver.text],
    { encoding: 'utf8' },
  )
  if (feed.status !== 0) {
    throw new Error(feed.stderr || feed.stdout || '生成 latest.yml 失败')
  }

  const allVersions = fs.readdirSync(destDir)
    .map((name) => EXE_RE.exec(name))
    .filter(Boolean)
    .map((m) => parseVersion(m[1]))
    .filter(Boolean)
  const retained = selectRetained(allVersions, { keepMinor, keepMajor })
  const keepSet = new Set(retained.map((v) => v.text))
  const removed = []
  for (const name of fs.readdirSync(destDir)) {
    const m = EXE_RE.exec(name)
    if (!m || keepSet.has(parseVersion(m[1]).text)) continue
    fs.rmSync(path.join(destDir, name), { force: true })
    fs.rmSync(path.join(destDir, `${name}.blockmap`), { force: true })
    removed.push(name)
  }

  return {
    dir: destDir,
    version: ver.text,
    latestYml: path.join(destDir, 'latest.yml'),
    kept: retained.map((v) => v.text),
    removed,
  }
}

function main() {
  const args = parseArgs(process.argv.slice(2))
  const keepMinor = Number(args['keep-minor'] || 5)
  const keepMajor = Number(args['keep-major'] || 3)
  const src = args.src || latestExeInDir(path.join(ROOT, 'release'))
  const result = publishReleaseDir({
    src,
    outDir: args.dir || DEFAULT_DIR,
    version: args.version || '',
    keepMinor,
    keepMajor,
  })
  console.log(`[publish-release-dir] ${result.version} → ${result.dir}`)
  console.log(`[publish-release-dir] latest.yml: ${result.latestYml}`)
  console.log(`[publish-release-dir] 保留版本（最多 ${keepMinor} 个小版本 / ${keepMajor} 个大版本）：${result.kept.join(', ')}`)
  if (result.removed.length) console.log(`[publish-release-dir] 已清理旧版本：${result.removed.join(', ')}`)
}

if (require.main === module) {
  try {
    main()
  } catch (e) {
    console.error(`[publish-release-dir] ${e.message || e}`)
    process.exit(1)
  }
}

module.exports = { parseVersion, compareVersion, selectRetained, publishReleaseDir, EXE_RE }
