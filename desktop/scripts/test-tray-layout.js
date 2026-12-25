#!/usr/bin/env node
/**
 * 托盘快捷面板定位纯函数单元测试。用法：node scripts/test-tray-layout.js
 */
const assert = require('node:assert/strict')
const { computeTrayPanelPosition } = require('../tray-layout.js')

const work = { x: 0, y: 0, width: 1920, height: 1032 }
const panel = { width: 360, height: 520 }
// 面板高度 520 在工作区 1032 内：y 最大 1032 - 520 - 8 = 504
const MAX_Y = 1032 - 520 - 8

const bottom = computeTrayPanelPosition({ x: 1840, y: 1040, width: 24, height: 24 }, panel, work)
assert.equal(bottom.x, 1920 - 360 - 8, '应贴右边界留 8px 边距')
assert.equal(bottom.y, MAX_Y, '应显示在托盘图标上方且不超出工作区')

const mid = computeTrayPanelPosition({ x: 900, y: 1040, width: 24, height: 24 }, panel, work)
assert.equal(mid.x, 900 + 12 - 180)
assert.equal(mid.y, MAX_Y)

const top = computeTrayPanelPosition({ x: 600, y: 4, width: 24, height: 24 }, panel, work)
assert.equal(top.x, 600 + 12 - 180)
assert.equal(top.y, 4 + 24 + 8)

const second = computeTrayPanelPosition(
  { x: 3800, y: 1040, width: 24, height: 24 },
  panel,
  { x: 1920, y: 0, width: 1920, height: 1032 },
)
assert.equal(second.x, 1920 + 1920 - 360 - 8, '不应越出右屏')
assert.equal(second.y, MAX_Y, '应夹在工作区高度内')

const left = computeTrayPanelPosition({ x: 0, y: 1040, width: 24, height: 24 }, panel, work)
assert.equal(left.x, 8)

const fallback = computeTrayPanelPosition({ x: 0, y: 0, width: 0, height: 0 }, panel, work)
assert.deepEqual(fallback, { x: 1920 - 360 - 12, y: 1032 - 520 - 12 })
const missing = computeTrayPanelPosition(null, panel, work)
assert.deepEqual(missing, fallback)

console.log('test-tray-layout: OK')