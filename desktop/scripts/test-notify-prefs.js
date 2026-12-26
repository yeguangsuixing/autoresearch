#!/usr/bin/env node
/**
 * 桌面端通知偏好纯函数单测。用法：node scripts/test-notify-prefs.js
 */
const assert = require('node:assert/strict')
const {
  DEFAULT_PREFS,
  normalizePrefs,
  inQuietHours,
  targetOf,
  shouldDesktopNotify,
} = require('../notify-prefs.js')

// 清洗与默认值
const norm = normalizePrefs({ kinds: { warning: false }, dndStart: '9:5', dndEnd: '25:00', mutedGoals: [3, 3, 'x', 0, -1], groupWindowMs: 999999 })
assert.equal(norm.enabled, true)
assert.deepEqual(norm.kinds, { info: true, warning: false, critical: true })
assert.equal(norm.dndStart, '22:00', '非法时间回退默认')
assert.equal(norm.dndEnd, '08:00')
assert.deepEqual(norm.mutedGoals, [3])
assert.equal(norm.groupWindowMs, 10000)
assert.equal(normalizePrefs(null).groupWindowMs, DEFAULT_PREFS.groupWindowMs)

// 免打扰时段：跨午夜
const dnd = { dndEnabled: true, dndStart: '22:00', dndEnd: '08:00' }
const at = (h, m = 0) => new Date(2026, 11, 26, h, m, 0)
assert.equal(inQuietHours(dnd, at(23)), true)
assert.equal(inQuietHours(dnd, at(3)), true)
assert.equal(inQuietHours(dnd, at(8)), false)
assert.equal(inQuietHours(dnd, at(12)), false)
assert.equal(inQuietHours(dnd, at(22)), true)
// 非跨午夜
assert.equal(inQuietHours({ dndEnabled: true, dndStart: '12:00', dndEnd: '13:30' }, at(13, 0)), true)
assert.equal(inQuietHours({ dndEnabled: true, dndStart: '12:00', dndEnd: '13:30' }, at(13, 30)), false)
assert.equal(inQuietHours({ dndEnabled: false }, at(23)), false)
assert.equal(inQuietHours({ dndEnabled: true, dndStart: '22:00', dndEnd: '22:00' }, at(23)), false)

// 目标解析
assert.deepEqual(targetOf({ link_path: '/goals/7' }), { goalId: 7, projectId: 0 })
assert.deepEqual(targetOf({ link_path: '/projects/3?x=1' }), { goalId: 0, projectId: 3 })
assert.deepEqual(targetOf({ target_type: 'goal', target_id: 9 }), { goalId: 9, projectId: 0 })
assert.deepEqual(targetOf({ target_type: 'system', link_path: '/ops' }), { goalId: 0, projectId: 0 })

// 过滤规则
const warningGoal7 = { severity: 'warning', title: '实验失败', link_path: '/goals/7' }
assert.equal(shouldDesktopNotify({}, warningGoal7, at(12)).notify, true)
assert.equal(shouldDesktopNotify({ enabled: false }, warningGoal7, at(12)).reason, 'disabled')
assert.equal(shouldDesktopNotify({ kinds: { warning: false } }, warningGoal7, at(12)).reason, 'kind-disabled')
assert.equal(shouldDesktopNotify({ mutedGoals: [7] }, warningGoal7, at(12)).reason, 'muted-goal')
assert.equal(shouldDesktopNotify({ mutedProjects: [3] }, { severity: 'warning', link_path: '/projects/3' }, at(12)).reason, 'muted-project')
assert.equal(shouldDesktopNotify({ dndEnabled: true, dndStart: '22:00', dndEnd: '08:00' }, warningGoal7, at(23)).reason, 'dnd')
assert.equal(shouldDesktopNotify({ dndEnabled: true, dndStart: '22:00', dndEnd: '08:00' }, warningGoal7, at(12)).notify, true)

// critical 不受免打扰与静音目标影响，但可在分类里关闭
const critical = { severity: 'critical', title: '严重错误', link_path: '/goals/7' }
assert.equal(shouldDesktopNotify({ dndEnabled: true, dndStart: '22:00', dndEnd: '08:00', mutedGoals: [7] }, critical, at(23)).notify, true)
assert.equal(shouldDesktopNotify({ kinds: { critical: false } }, critical, at(12)).reason, 'kind-disabled')

console.log('test-notify-prefs: OK')
