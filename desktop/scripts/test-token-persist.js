#!/usr/bin/env node
/**
 * 桌面端登录令牌持久化单元测试（不依赖 Electron，直接用 node 运行）。
 * 验证“记住登录”（persist 默认 true）落盘 token.dat，不记住时只留进程内存并清掉旧 token.dat。
 * 用法：node scripts/test-token-persist.js
 */
const assert = require('node:assert/strict')
const fs = require('node:fs')
const os = require('node:os')
const path = require('node:path')
const vm = require('node:vm')

const mainSrc = fs.readFileSync(path.join(__dirname, '..', 'main.js'), 'utf8')

function extract(name) {
  const re = new RegExp(`(?:^|\\n)function ${name}\\([^)]*\\) \\{[\\s\\S]*?\\n\\}`)
  const m = mainSrc.match(re)
  if (!m) throw new Error(`function ${name} not found`)
  return m[0]
}

const tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), 'orbit-token-test-'))
const tokenFile = path.join(tmpDir, 'token.dat')

// 在沙箱里执行 main.js 中的令牌读写函数；safeStorage 不可用 → 明文存储（plain:v1:）
const ctx = {
  fs,
  path,
  TOKEN_FILE: tokenFile,
  tokenCache: null,
  tokenPersisted: false,
  require: () => ({}),
  console,
}
vm.createContext(ctx)
for (const name of ['readTokenFile', 'loadToken', 'saveToken']) {
  vm.runInContext(extract(name), ctx)
}

try {
  // 1) 记住登录（默认 persist）：落盘，读回一致，tokenPersisted=true
  const saved = ctx.saveToken('remember-token-1')
  assert.equal(saved.stored, true)
  assert.equal(ctx.tokenPersisted, true)
  assert.equal(ctx.tokenCache, 'remember-token-1')
  assert.equal(fs.existsSync(tokenFile), true)
  assert.equal(ctx.loadToken(), 'remember-token-1')
  assert.match(ctx.readTokenFile(), /^plain:v1:remember-token-1$/)

  // 2) 显式 persist: true 同样持久
  ctx.saveToken('remember-token-2', { persist: true })
  assert.equal(ctx.tokenPersisted, true)
  assert.equal(ctx.loadToken(), 'remember-token-2')

  // 3) 不记住登录（persist: false）：只留进程内存，清掉旧的 token.dat
  const session = ctx.saveToken('session-token', { persist: false })
  assert.equal(session.stored, false)
  assert.equal(session.sessionOnly, true)
  assert.equal(ctx.tokenCache, 'session-token')
  assert.equal(ctx.tokenPersisted, false)
  assert.equal(fs.existsSync(tokenFile), false)
  assert.equal(ctx.readTokenFile(), '')
  assert.equal(ctx.loadToken(), '')

  // 4) 清空令牌：内存与文件都清空
  ctx.saveToken('remember-token-3')
  ctx.saveToken('')
  assert.equal(ctx.tokenCache, '')
  assert.equal(ctx.tokenPersisted, false)
  assert.equal(fs.existsSync(tokenFile), false)

  // 5) 无令牌启动时 tokenPersisted 初始为 false（模拟 app.whenReady 的 tokenPersisted = Boolean(tokenCache)）
  ctx.tokenCache = ctx.loadToken()
  ctx.tokenPersisted = Boolean(ctx.tokenCache)
  assert.equal(ctx.tokenPersisted, false)
  ctx.saveToken('remember-token-4')
  ctx.tokenCache = ctx.loadToken()
  ctx.tokenPersisted = Boolean(ctx.tokenCache)
  assert.equal(ctx.tokenCache, 'remember-token-4')
  assert.equal(ctx.tokenPersisted, true)

  console.log('test-token-persist: OK')
} finally {
  try { fs.rmSync(tmpDir, { recursive: true, force: true }) } catch { /* ignore */ }
}
