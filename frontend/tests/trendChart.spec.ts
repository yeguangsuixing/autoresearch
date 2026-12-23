import { beforeAll, describe, expect, it, vi } from 'vitest'
import { mount } from '@vue/test-utils'

const { setOption } = vi.hoisted(() => ({ setOption: vi.fn() }))

vi.mock('echarts/core', () => ({
  use: vi.fn(),
  init: vi.fn(() => ({ setOption, resize: vi.fn(), dispose: vi.fn() })),
}))
vi.mock('echarts/charts', () => ({ LineChart: {}, ScatterChart: {} }))
vi.mock('echarts/components', () => ({ GridComponent: {}, MarkLineComponent: {}, TooltipComponent: {} }))
vi.mock('echarts/renderers', () => ({ CanvasRenderer: {} }))

import TrendChart from '../src/components/TrendChart.vue'

beforeAll(() => {
  class RO {
    observe() {}
    unobserve() {}
    disconnect() {}
  }
  ;(globalThis as any).ResizeObserver = RO
})

describe('TrendChart', () => {
  it('skips null metric points instead of rendering them as 0', () => {
    setOption.mockClear()
    mount(TrendChart, {
      props: {
        trend: [
          { serial: 1, metrics: [10, null], result: null },
          { serial: 2, metrics: [null, 5], result: null },
          { serial: 3, metrics: [12, 6], result: null },
        ],
        target: [null, null],
        domain: 0,
        metricNames: ['唤醒率', '误唤醒'],
      },
    })
    const option = setOption.mock.calls[0][0]
    expect(option.series[0].data).toEqual([
      [1, 10],
      [3, 12],
    ])
    expect(option.series[1].data).toEqual([
      [1, 10],
      [3, 12],
    ])
  })
})
