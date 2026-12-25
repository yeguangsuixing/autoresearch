import { describe, expect, it } from 'vitest'
import { toolIcon, toolLabel } from '../src/utils/toolLabels'

describe('toolLabels 定时消息', () => {
  it('给出中文名与闹钟图标', () => {
    expect(toolLabel('schedule_message')).toBe('设置定时消息')
    expect(toolIcon('schedule_message')).toBe('⏰')
  })
})
