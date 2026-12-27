import { mount } from '@vue/test-utils'
import { describe, expect, it, vi } from 'vitest'
import { defineComponent, effectScope, h } from 'vue'
import { useOrbitEvent } from '../src/utils/useOrbitEvent'

function emitOrbit(detail: any) {
  window.dispatchEvent(new CustomEvent('orbit:event', { detail }))
}

describe('useOrbitEvent', () => {
  it('订阅 window 上的 orbit:event 并收到 detail；手动取消后不再收到', () => {
    const handler = vi.fn()
    const off = useOrbitEvent(handler)
    emitOrbit({ type: 'goal.updated', goal_id: 4 })
    expect(handler).toHaveBeenCalledTimes(1)
    expect(handler.mock.calls[0][0]).toEqual({ type: 'goal.updated', goal_id: 4 })

    off()
    emitOrbit({ type: 'goal.updated', goal_id: 5 })
    expect(handler).toHaveBeenCalledTimes(1)
  })

  it('组件卸载自动解绑（effectScope dispose 同样生效）', () => {
    const handler = vi.fn()
    const Comp = defineComponent({
      setup() {
        useOrbitEvent(handler)
        return () => h('div')
      },
    })
    const wrapper = mount(Comp)
    emitOrbit({ type: 'a' })
    expect(handler).toHaveBeenCalledTimes(1)

    wrapper.unmount()
    emitOrbit({ type: 'b' })
    expect(handler).toHaveBeenCalledTimes(1)

    const handler2 = vi.fn()
    const scope = effectScope()
    scope.run(() => {
      useOrbitEvent(handler2)
    })
    scope.stop()
    emitOrbit({ type: 'c' })
    expect(handler2).not.toHaveBeenCalled()
  })
})
