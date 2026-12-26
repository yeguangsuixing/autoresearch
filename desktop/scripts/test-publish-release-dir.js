#!/usr/bin/env node
/** desktop-updates/ 保留策略单测：node scripts/test-publish-release-dir.js */
const assert = require('node:assert/strict')
const fs = require('node:fs')
const os = require('node:os')
const path = require('node:path')
const { selectRetained, parseVersion, EXE_RE } = require('./publish-release-dir.js')
const { publishReleaseDir } = require('./publish-release-dir.js')

// 解析安装包版本号
assert.equal(parseVersion('v1.2.3').text, '1.2.3')
assert.equal(parseVersion('0.5.0-beta').text, '0.5.0')
assert.equal(parseVersion('bad'), null)
assert.equal(EXE_RE.exec('Orbit Setup 0.5.0.exe')[1], '0.5.0')

// 最近 5 个小版本且最多 3 个大版本
const keep = selectRetained(['0.1.0', '0.2.0', '0.3.0', '0.4.0', '0.5.0'], { keepMinor: 5, keepMajor: 3 })
assert.deepEqual(keep.map((v) => v.text), ['0.5.0', '0.4.0', '0.3.0', '0.2.0', '0.1.0'])

const keep2 = selectRetained(
  ['1.0.0', '1.1.0', '2.0.0', '2.1.0', '2.2.0', '3.0.0', '3.1.0', '4.0.0'],
  { keepMinor: 5, keepMajor: 3 },
)
// 最新 5 个：4.0.0, 3.1.0, 3.0.0, 2.2.0, 2.1.0 → 大版本 4/3/2 共 3 个
assert.deepEqual(keep2.map((v) => v.text), ['4.0.0', '3.1.0', '3.0.0', '2.2.0', '2.1.0'])

// 最新版本跨了 4 个大版本：只保留最近 3 个大版本
const keep3 = selectRetained(
  ['1.0.0', '2.0.0', '3.0.0', '4.0.0'],
  { keepMinor: 5, keepMajor: 3 },
)
assert.deepEqual(keep3.map((v) => v.text), ['4.0.0', '3.0.0', '2.0.0'])

// 发布时自动生成 latest.yml 并清理超出保留策略的旧版本
const tmp = fs.mkdtempSync(path.join(os.tmpdir(), 'publish-release-dir-'))
try {
  const outDir = path.join(tmp, 'desktop-updates')
  fs.mkdirSync(outDir, { recursive: true })
  for (const v of ['0.1.0', '0.2.0', '0.3.0', '0.4.0']) {
    fs.writeFileSync(path.join(outDir, `Orbit Setup ${v}.exe`), `exe-${v}`)
    fs.writeFileSync(path.join(outDir, `Orbit Setup ${v}.exe.blockmap`), `bm-${v}`)
  }
  const srcDir = path.join(tmp, 'release')
  fs.mkdirSync(srcDir, { recursive: true })
  const src = path.join(srcDir, 'Orbit Setup 0.5.0.exe')
  fs.writeFileSync(src, 'exe-0.5.0')
  fs.writeFileSync(`${src}.blockmap`, 'bm-0.5.0')
  const result = publishReleaseDir({ src, outDir, keepMinor: 5, keepMajor: 3 })
  assert.equal(result.version, '0.5.0')
  assert.deepEqual(result.kept, ['0.5.0', '0.4.0', '0.3.0', '0.2.0', '0.1.0'])
  assert.deepEqual(result.removed, [])
  const files = fs.readdirSync(outDir).sort()
  assert.ok(files.includes('latest.yml'))
  assert.ok(files.includes('Orbit Setup 0.5.0.exe'))
  assert.ok(files.includes('Orbit Setup 0.5.0.exe.blockmap'))
  const yml = fs.readFileSync(path.join(outDir, 'latest.yml'), 'utf8')
  assert.match(yml, /version: 0\.5\.0/)
  assert.match(yml, /Orbit%20Setup%200\.5\.0\.exe/)

  // 发布 0.6.0 后 0.1.0 被清理
  const src6 = path.join(srcDir, 'Orbit Setup 0.6.0.exe')
  fs.writeFileSync(src6, 'exe-0.6.0')
  const result6 = publishReleaseDir({ src: src6, outDir, keepMinor: 5, keepMajor: 3 })
  assert.deepEqual(result6.kept, ['0.6.0', '0.5.0', '0.4.0', '0.3.0', '0.2.0'])
  assert.deepEqual(result6.removed, ['Orbit Setup 0.1.0.exe'])
  assert.equal(fs.existsSync(path.join(outDir, 'Orbit Setup 0.1.0.exe')), false)
  assert.equal(fs.existsSync(path.join(outDir, 'Orbit Setup 0.1.0.exe.blockmap')), false)

  // 旧版本不允许覆盖发布
  const old = path.join(srcDir, 'Orbit Setup 0.3.5.exe')
  fs.writeFileSync(old, 'exe-old')
  assert.throws(() => publishReleaseDir({ src: old, outDir }), /低于/)
} finally {
  fs.rmSync(tmp, { recursive: true, force: true })
}

console.log('test-publish-release-dir: OK')
