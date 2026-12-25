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

describe('toolLabels 研究假设账本', () => {
  it('给出中文名', () => {
    expect(toolLabel('add_hypothesis')).toBe('登记假设')
    expect(toolLabel('list_hypotheses')).toBe('查看假设账本')
    expect(toolLabel('update_hypothesis')).toBe('修改假设')
    expect(toolLabel('link_experiment')).toBe('关联实验到假设')
    expect(toolLabel('conclude_hypothesis')).toBe('裁定假设结论')
  })

  it('给出图标', () => {
    expect(toolIcon('add_hypothesis')).toBe('❓')
    expect(toolIcon('list_hypotheses')).toBe('☰')
    expect(toolIcon('update_hypothesis')).toBe('✎')
    expect(toolIcon('link_experiment')).toBe('🔗')
    expect(toolIcon('conclude_hypothesis')).toBe('⚖')
  })
})

describe('toolLabels 网络搜索', () => {
  it('给出中文名与图标', () => {
    expect(toolLabel('web_search')).toBe('网络搜索')
    expect(toolIcon('web_search')).toBe('🌐')
    expect(toolLabel('web_fetch')).toBe('抓取网页')
    expect(toolIcon('web_fetch')).toBe('📄')
  })
})