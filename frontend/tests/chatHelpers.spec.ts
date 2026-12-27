import { describe, expect, it } from 'vitest'
import { appendStreamDelta, localChatTime, streamSegKey } from '../src/utils/chatHelpers'

interface Seg {
  type: string
  text?: string | null
  created_at?: string | null
}

describe('appendStreamDelta', () => {
  it('空增量不产生任何变化', () => {
    const list: Seg[] = []
    appendStreamDelta(list, 'text', '', '2026-12-23 10:00:00')
    expect(list).toEqual([])

    appendStreamDelta(list, 'text', 'A', '2026-12-23 10:00:00')
    appendStreamDelta(list, 'text', '', '2026-12-23 10:00:01')
    expect(list).toEqual([{ type: 'text', text: 'A', created_at: '2026-12-23 10:00:00' }])
  })

  it('首段使用传入的 created_at；缺省时用本地时间', () => {
    const list: Seg[] = []
    appendStreamDelta(list, 'reasoning', '想', '2026-12-23 11:00:00')
    expect(list).toEqual([{ type: 'reasoning', text: '想', created_at: '2026-12-23 11:00:00' }])

    appendStreamDelta(list, 'text', '答')
    expect(list).toHaveLength(2)
    expect(list[1].type).toBe('text')
    expect(list[1].text).toBe('答')
    expect(list[1].created_at).toMatch(/^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}$/)
  })

  it('同类型追加到末尾段（原地修改并保留对象与 created_at）', () => {
    const list: Seg[] = []
    appendStreamDelta(list, 'text', '你', '2026-12-23 10:00:00')
    const first = list[0]
    appendStreamDelta(list, 'text', '好', '2026-12-23 10:00:05')
    expect(list).toHaveLength(1)
    expect(list[0]).toBe(first)
    expect(list[0].text).toBe('你好')
    expect(list[0].created_at).toBe('2026-12-23 10:00:00')
  })

  it('末尾段缺少 created_at 时补齐', () => {
    const list: Seg[] = [{ type: 'text', text: '前' }]
    appendStreamDelta(list, 'text', '后', '2026-12-23 12:00:00')
    expect(list).toEqual([{ type: 'text', text: '前后', created_at: '2026-12-23 12:00:00' }])
  })

  it('切换类型必须新起一段', () => {
    const list: Seg[] = []
    appendStreamDelta(list, 'reasoning', '思考', '2026-12-23 10:00:00')
    appendStreamDelta(list, 'text', '正文', '2026-12-23 10:00:01')
    appendStreamDelta(list, 'reasoning', '再想', '2026-12-23 10:00:02')
    expect(list.map((s) => `${s.type}:${s.text}`)).toEqual(['reasoning:思考', 'text:正文', 'reasoning:再想'])
  })

  it('与 streamSegKey / localChatTime 配合正常', () => {
    const list: Seg[] = []
    appendStreamDelta(list, 'text', 'A', '2026-12-23 10:00:00')
    expect(streamSegKey(list[0], 0)).toBe('text-0-0')
    expect(localChatTime()).toMatch(/^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}$/)
  })
})
