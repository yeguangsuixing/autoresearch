#!/usr/bin/env node
/**
 * 桌面端自动更新源解析与检查节流纯函数单测。用法：node scripts/test-update-feed.js
 */
const assert = require('node:assert/strict')
const { normalizeFeedUrl, dirOfFileUrl, resolveUpdateFeed, shouldAutoCheck } = require('../update-feed.js')

// URL 规范化：自动补结尾斜杠，非 http 拒绝
assert.equal(normalizeFeedUrl('https://orbit.example.com/desktop'), 'https://orbit.example.com/desktop/')
assert.equal(normalizeFeedUrl('https://orbit.example.com/desktop/'), 'https://orbit.example.com/desktop/')
assert.equal(normalizeFeedUrl('ftp://x'), '')
assert.equal(normalizeFeedUrl(''), '')

// 从安装包地址推导目录
assert.equal(
  dirOfFileUrl('https://orbit.example.com/desktop/Orbit-Setup-0.4.0.exe'),
  'https://orbit.example.com/desktop/',
)

// 优先级：env > config > policy.update_url > directory(download_url)
const policy = {
  update_url: 'http://server.example.com/desktop-updates/',
  download_url: 'http://other.example.com/files/Orbit-Setup-0.4.0.exe',
}
assert.equal(resolveUpdateFeed({ envUrl: 'https://env.example.com/u', configUrl: 'https://cfg.example.com/u', serverPolicy: policy }), 'https://env.example.com/u/')
assert.equal(resolveUpdateFeed({ configUrl: 'https://cfg.example.com/u', serverPolicy: policy }), 'https://cfg.example.com/u/')
assert.equal(resolveUpdateFeed({ serverPolicy: policy }), 'http://server.example.com/desktop-updates/')
assert.equal(
  resolveUpdateFeed({ serverPolicy: { download_url: 'https://orbit.example.com/desktop/Orbit-Setup-0.4.0.exe' } }),
  'https://orbit.example.com/desktop/',
)
assert.equal(resolveUpdateFeed({ serverPolicy: {} }), '')
assert.equal(resolveUpdateFeed({}), '')

// 节流：
const base = { enabled: true, feed: 'https://x/u/', now: 10_000_000, intervalMs: 3600_000 }
assert.equal(shouldAutoCheck({ ...base, status: 'idle', lastCheckAt: 0 }), true)
assert.equal(shouldAutoCheck({ ...base, status: 'idle', lastCheckAt: base.now - 1000 }), false)
assert.equal(shouldAutoCheck({ ...base, status: 'idle', lastCheckAt: base.now - 3600_000 }), true)
assert.equal(shouldAutoCheck({ ...base, status: 'checking', lastCheckAt: 0 }), false)
assert.equal(shouldAutoCheck({ ...base, status: 'downloading', lastCheckAt: 0 }), false)
assert.equal(shouldAutoCheck({ ...base, status: 'downloaded', lastCheckAt: 0 }), false)
assert.equal(shouldAutoCheck({ ...base, status: 'error', lastCheckAt: 0 }), true)
assert.equal(shouldAutoCheck({ ...base, enabled: false, lastCheckAt: 0 }), false)
assert.equal(shouldAutoCheck({ ...base, feed: '', lastCheckAt: 0 }), false)

console.log('test-update-feed: OK')
