import { describe, expect, it } from 'vitest'
import { nextReconnectDelay } from '../src/utils/reconnect'

describe('nextReconnectDelay', () => {
  it('指数退避并封顶 30 秒', () => {
    expect(nextReconnectDelay(0)).toBe(1000)
    expect(nextReconnectDelay(1)).toBe(2000)
    expect(nextReconnectDelay(2)).toBe(4000)
    expect(nextReconnectDelay(3)).toBe(8000)
    expect(nextReconnectDelay(4)).toBe(16000)
    expect(nextReconnectDelay(5)).toBe(30000)
    expect(nextReconnectDelay(99)).toBe(30000)
  })
  it('非法/负数参数按首次处理', () => {
    expect(nextReconnectDelay(-3)).toBe(1000)
    expect(nextReconnectDelay(Number.NaN)).toBe(1000)
  })
})
