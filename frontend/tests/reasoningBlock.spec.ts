import { mount } from '@vue/test-utils'
import { describe, expect, it } from 'vitest'
import ReasoningBlock from '../src/components/ReasoningBlock.vue'

describe('ReasoningBlock 思考过程组件', () => {
  it('空文本或纯空白不渲染', () => {
    const empty = mount(ReasoningBlock, { props: { text: '' } })
    expect(empty.find('[data-testid="reasoning-block"]').exists()).toBe(false)
    const blank = mount(ReasoningBlock, { props: { text: '  \n\t ' } })
    expect(blank.find('[data-testid="reasoning-block"]').exists()).toBe(false)
  })

  it('默认折叠展示纯文本思考内容、标题与字数行数', () => {
    const text = '第一步：检查数据。\n第二步：对比基线。'
    const wrapper = mount(ReasoningBlock, { props: { text } })
    const root = wrapper.find('[data-testid="reasoning-block"]')
    expect(root.exists()).toBe(true)
    expect(root.attributes('open')).toBeUndefined()
    expect(root.find('[data-testid="reasoning-title"]').text()).toBe('思考过程')
    expect(root.find('[data-testid="reasoning-meta"]').text()).toContain('字')
    expect(root.find('[data-testid="reasoning-meta"]').text()).toContain('2 行')
    expect(root.find('[data-testid="reasoning-text"]').element.tagName).toBe('PRE')
    expect(root.find('[data-testid="reasoning-text"]').text()).toBe(text)
  })

  it('streaming 时显示思考中状态', () => {
    const wrapper = mount(ReasoningBlock, { props: { text: '还在想…', streaming: true } })
    const root = wrapper.find('[data-testid="reasoning-block"]')
    expect(root.classes()).toContain('streaming')
    expect(root.find('[data-testid="reasoning-title"]').text()).toContain('思考中')
  })
})

describe('ReasoningBlock 思考时间', () => {
  it('传入 time 时在 summary 显示完整日期时间，未传时不渲染时间元素', () => {
    const withTime = mount(ReasoningBlock, { props: { text: '思考内容', time: '2026-12-23T09:01:05' } })
    const el = withTime.find('[data-testid="reasoning-summary"] [data-testid="reasoning-time"]')
    expect(el.exists()).toBe(true)
    expect(el.text()).toBe('2026-12-23 09:01:05')
    expect(el.attributes('datetime')).toBe('2026-12-23T09:01:05')
    const without = mount(ReasoningBlock, { props: { text: '思考内容' } })
    expect(without.find('[data-testid="reasoning-time"]').exists()).toBe(false)
  })
})
