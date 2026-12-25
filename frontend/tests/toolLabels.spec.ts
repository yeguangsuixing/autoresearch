import { describe, expect, it } from 'vitest'
import { toolIcon, toolLabel } from '../src/utils/toolLabels'

describe('toolLabels 定时消息', () => {
  it('给出中文名与闹钟图标', () => {
    expect(toolLabel('schedule_message')).toBe('设置定时消息')
    expect(toolIcon('schedule_message')).toBe('⏰')
  })

  it('列出与取消定时消息的标签与图标', () => {
    expect(toolLabel('list_scheduled_messages')).toBe('查看定时消息')
    expect(toolIcon('list_scheduled_messages')).toBe('⏰')
    expect(toolLabel('cancel_scheduled_message')).toBe('取消定时消息')
    expect(toolIcon('cancel_scheduled_message')).toBe('✕')
  })
})
