import { describe, expect, it } from 'vitest'
import { envOptionLabel, envSelectValue, parseEnvSelectValue } from '../src/utils/env'

describe('env select utils', () => {
  it('envSelectValue 将绑定 id 转为 select 字符串值，空值为空串', () => {
    expect(envSelectValue(7)).toBe('7')
    expect(envSelectValue(null)).toBe('')
    expect(envSelectValue(undefined)).toBe('')
  })

  it('parseEnvSelectValue 将空串/非法值转为 null，合法正整数转为 number', () => {
    expect(parseEnvSelectValue('')).toBeNull()
    expect(parseEnvSelectValue('   ')).toBeNull()
    expect(parseEnvSelectValue(null)).toBeNull()
    expect(parseEnvSelectValue(undefined)).toBeNull()
    expect(parseEnvSelectValue('abc')).toBeNull()
    expect(parseEnvSelectValue('0')).toBeNull()
    expect(parseEnvSelectValue('-3')).toBeNull()
    expect(parseEnvSelectValue('1.5')).toBeNull()
    expect(parseEnvSelectValue('7')).toBe(7)
    expect(parseEnvSelectValue(7)).toBe(7)
  })

  it('envOptionLabel 拼接 name（username@host）', () => {
    expect(envOptionLabel({ id: 1, name: 'A100 训练机', username: 'trainer', host: '10.0.0.5' })).toBe(
      'A100 训练机（trainer@10.0.0.5）',
    )
    expect(envOptionLabel({ id: 2, name: '仅名称' })).toBe('仅名称')
  })
})
