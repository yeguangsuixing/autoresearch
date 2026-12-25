#!/usr/bin/env node
/**
 * 服务端版本握手 / 桌面端更新策略单元测试（不依赖 Electron，直接用 node 运行）。
 * 用法：node scripts/test-version-policy.js
 */
const assert = require('node:assert/strict')
const fs = require('node:fs')
const path = require('node:path')
const vm = require('node:vm')

const mainSrc = fs.readFileSync(path.join(__dirname, '..', 'main.js'), 'utf8')

function extract(name) {
  const re = new RegExp(`(?:^|\\n)function ${name}\\([^)]*\\) \\{[\\s\\S]*?\\n\\}`)
  const m = mainSrc.match(re)
  if (!m) throw new Error(`function ${name} not found`)
  return m[0]
}

// 在一个最小沙箱里执行 main.js 中的版本比较函数
const ctx = {}
vm.createContext(ctx)
vm.runInContext(extract('compareVersions'), ctx)
vm.runInContext(extract('computeUiBuild'), ctx)

const { compareVersions } = ctx
assert.equal(compareVersions('0.1.0', '0.1.0'), 0)
assert.equal(compareVersions('0.1.0', '0.2.0'), -1)
assert.equal(compareVersions('0.2.0', '0.1.0'), 1)
assert.equal(compareVersions('0.10.0', '0.9.9'), 1)
assert.equal(compareVersions('v0.2.0', '0.2.0'), 0)
assert.equal(compareVersions('0.2', '0.2.0'), 0)
assert.equal(compareVersions('1.0.0', '1.0.0-beta'), 0)
assert.equal(compareVersions('', '0.0.1'), -1)
assert.equal(compareVersions('0.1.0', ''), 1)

// computeUiBuild 依赖 UI_DIR / fs / crypto，沙箱里补上
const crypto = require('node:crypto')
const uiDir = path.join(__dirname, '..', 'ui')
ctx.fs = fs
ctx.crypto = crypto
ctx.path = path
ctx.UI_DIR = uiDir
const expected = crypto.createHash('sha256').update(fs.readFileSync(path.join(uiDir, 'index.html'))).digest('hex').slice(0, 12)
assert.equal(ctx.computeUiBuild(), expected)

console.log('test-version-policy: OK')
