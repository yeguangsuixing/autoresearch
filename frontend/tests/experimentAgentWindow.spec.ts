import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { defineComponent, h, nextTick } from 'vue'
import type { ExperimentAgentEvent, ExperimentAgentTrace } from '../src/api/types'

vi.mock('../src/api/client', async () => (await import('./helpers/mockApiClient')).apiClientMock())

import { api } from '../src/api/client'
import ExperimentAgentDialog from '../src/components/ExperimentAgentDialog.vue'

const ElDialogStub = defineComponent({
  name: 'ElDialog',
  props: { modelValue: Boolean, title: String },
  emits: ['update:modelValue'],
  setup(props, { slots }) {
    return () => (props.modelValue ? h('div', { class: 'el-dialog' }, [slots.default ? slots.default() : null]) : null)
  },
})

/** 130 条事件：每条都是单条时间线条目（user / assistant 交替），下标即 timeline 真实下标 */
function eventsOf(count: number): ExperimentAgentEvent[] {
  return Array.from({ length: count }, (_, i) => ({
    seq: i + 1,
    type: i % 2 === 0 ? 'user' : 'assistant',
    content: i === 0 ? '最旧标记事件' : `执行记录 ${i + 1}`,
    status: i % 2 === 0 ? 'sent' : undefined,
  })) as ExperimentAgentEvent[]
}

function makeTrace(events: ExperimentAgentEvent[]): ExperimentAgentTrace {
  return {
    experiment_id: 123,
    serial: 5,
    status: 'done',
    active: false,
    model: 'gpt-test',
    started_at: '2026-12-23T07:00:00',
    finished_at: '2026-12-23T07:05:00',
    summary: '',
    error: '',
    context: null,
    events,
  }
}

let wrappers: any[] = []
let scrollCalls: Element[] = []

async function mountDialogReady(trace: ExperimentAgentTrace) {
  vi.mocked(api.get).mockResolvedValue(trace)
  const wrapper = mount(ExperimentAgentDialog, {
    props: { modelValue: true, experimentId: trace.experiment_id, serial: trace.serial },
    global: { stubs: { 'el-dialog': ElDialogStub } },
  })
  wrappers.push(wrapper)
  await flushPromises()
  return wrapper
}

const eventItems = (wrapper: any) => wrapper.findAll('[data-testid="exp-agent-event"]')
const loadEarlier = (wrapper: any) => wrapper.find('[data-testid="exp-agent-load-earlier"]')

beforeEach(() => {
  vi.clearAllMocks()
  scrollCalls = []
  Object.defineProperty(HTMLElement.prototype, 'scrollIntoView', {
    configurable: true,
    writable: true,
    value: vi.fn(function (this: Element) {
      scrollCalls.push(this)
    }),
  })
})

afterEach(() => {
  wrappers.forEach((w) => {
    try {
      w.unmount()
    } catch {
      /* already unmounted */
    }
  })
  wrappers = []
})

describe('ExperimentAgentDialog 长时间线渲染窗口（默认只渲染最近 60 条 + 加载更早）', () => {
  it('130 条事件默认只渲染最近 60 条，每次向前补 40 条，全部加载后按钮消失', async () => {
    const wrapper = await mountDialogReady(makeTrace(eventsOf(130)))

    expect(eventItems(wrapper)).toHaveLength(60)
    expect(loadEarlier(wrapper).exists()).toBe(true)
    expect(loadEarlier(wrapper).text()).toContain('加载更早 40 条')
    // 渲染的是最后 60 条（真实下标 70–129），更早的未渲染
    expect(wrapper.text()).toContain('执行记录 130')
    expect(wrapper.text()).not.toContain('执行记录 70')
    expect(eventItems(wrapper)[0].attributes('data-exp-index')).toBe('70')
    expect(eventItems(wrapper)[59].attributes('data-exp-index')).toBe('129')

    await loadEarlier(wrapper).trigger('click')
    await nextTick()
    expect(eventItems(wrapper)).toHaveLength(100)
    expect(loadEarlier(wrapper).text()).toContain('加载更早 30 条')
    expect(eventItems(wrapper)[0].attributes('data-exp-index')).toBe('30')

    await loadEarlier(wrapper).trigger('click')
    await nextTick()
    expect(eventItems(wrapper)).toHaveLength(130)
    expect(loadEarlier(wrapper).exists()).toBe(false)
    expect(eventItems(wrapper)[0].attributes('data-exp-index')).toBe('0')
    expect(wrapper.text()).toContain('最旧标记事件')
    wrapper.unmount()
  })

  it('事件不足 60 条时全部渲染且没有加载更早按钮', async () => {
    const wrapper = await mountDialogReady(makeTrace(eventsOf(5)))
    expect(eventItems(wrapper)).toHaveLength(5)
    expect(loadEarlier(wrapper).exists()).toBe(false)
    expect(eventItems(wrapper).map((el: any) => el.attributes('data-exp-index'))).toEqual(['0', '1', '2', '3', '4'])
    wrapper.unmount()
  })

  it('搜索时渲染全部事件并隐藏加载更早；命中窗口外的最旧条目可被定位滚动', async () => {
    const wrapper = await mountDialogReady(makeTrace(eventsOf(130)))
    expect(eventItems(wrapper)).toHaveLength(60)

    const input = wrapper.find('[data-testid="exp-agent-search-input"]')
    await input.setValue('最旧标记')
    await input.trigger('keydown', { key: 'Enter' })
    await flushPromises()

    expect(eventItems(wrapper)).toHaveLength(130)
    expect(loadEarlier(wrapper).exists()).toBe(false)
    const hit = eventItems(wrapper).filter((e: any) => e.classes().includes('exp-search-hit'))
    expect(hit).toHaveLength(1)
    expect(hit[0].attributes('data-exp-index')).toBe('0')
    expect(scrollCalls[scrollCalls.length - 1]).toBe(hit[0].element)
    wrapper.unmount()
  })
})
