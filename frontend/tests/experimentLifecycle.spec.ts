// 实验报告页的生命周期进度图：已完成 / 失败 / 运行中 / 各阶段当前步骤的颜色与文案。
import { mount } from '@vue/test-utils'
import { nextTick } from 'vue'
import { describe, expect, it } from 'vitest'
import ExperimentLifecycle from '../src/components/ExperimentLifecycle.vue'

function report(overrides: { experiment?: Record<string, any>; header?: Record<string, any>; mode?: string } = {}): any {
  const experiment = {
    id: 1, serial: 3, state: 'completed', result: '刷新最佳', metrics: [0.95, 0.5, 10],
    note: '', workspace: '/ws/exp-3', workspace_note: '',
    launch_state: 'sim', progress: 100, stage: null,
    ...(overrides.experiment || {}),
  }
  const header = { live: true, unstarted: false, benchmark: null, status: '刷新最佳', ...(overrides.header || {}) }
  return {
    mode: overrides.mode ?? 'sim',
    experiment,
    header,
    metric_names: ['准确率', '困惑度', '延迟'],
    sections: [],
  }
}

function mountLifecycle(r: any) {
  return mount(ExperimentLifecycle, { props: { report: r } })
}

function tones(w: ReturnType<typeof mountLifecycle>): string[] {
  return w.findAll('.lc-step').map((n) => n.attributes('data-tone') || '')
}

describe('ExperimentLifecycle 实验生命周期进度图', () => {
  it('成功完成的实验：前 6 步已走过（蓝），最后一步成功（绿）', () => {
    const w = mountLifecycle(report({ header: { live: false, benchmark: '当前最佳方案' } }))
    expect(w.attributes('data-outcome')).toBe('success')
    expect(tones(w)).toEqual(['done', 'done', 'done', 'done', 'done', 'done', 'success'])
    expect(w.get('[data-testid="report-lifecycle-summary"]').text()).toContain('实验完成')
    expect(w.get('[data-testid="report-lifecycle-summary"]').text()).toContain('刷新最佳')
  })

  it('准备阶段失败的实验：派发/工作区已走过，Agent 改代码失败（红），后续未到达（灰）', () => {
    const r = report({
      header: { live: false, status: '中断' },
      experiment: {
        state: 'interrupted', result: '中断', metrics: null, launch_state: 'aborted',
        workspace: '/ws/exp-16',
        workspace_note: '放弃本次准备：运行环境未配置/未绑定',
        note: '准备阶段放弃：运行环境未配置/未绑定',
      },
    })
    const w = mountLifecycle(r)
    expect(w.attributes('data-outcome')).toBe('failed')
    expect(tones(w)).toEqual(['done', 'done', 'failed', 'pending', 'pending', 'pending', 'pending'])
    expect(w.get('[data-testid="report-lifecycle-summary"]').text()).toContain('停在「Agent 改代码」')
  })

  it('工作目录都未创建就准备失败：停在工作区一步', () => {
    const r = report({
      header: { live: false, status: '中断' },
      experiment: {
        state: 'interrupted', result: '中断', metrics: null, launch_state: 'aborted',
        workspace: null, note: '实验工作目录创建失败：连接超时',
      },
    })
    const w = mountLifecycle(r)
    expect(tones(w)).toEqual(['done', 'failed', 'pending', 'pending', 'pending', 'pending', 'pending'])
    expect(w.get('[data-testid="report-lifecycle-summary"]').text()).toContain('停在「准备工作区」')
  })

  it('未启动的实验：停在训练运行一步', () => {
    const r = report({
      header: { live: false, unstarted: true, status: '未启动' },
      experiment: { state: 'interrupted', result: '中断', metrics: null, launch_state: 'submitted', workspace: '/ws/exp-9' },
    })
    const w = mountLifecycle(r)
    expect(tones(w)).toEqual(['done', 'done', 'done', 'done', 'failed', 'pending', 'pending'])
  })

  it('真实训练运行中：提交已完成，训练运行为当前步骤（橙）', () => {
    const r = report({
      mode: 'real',
      header: { live: true, status: '运行中' },
      experiment: {
        state: 'running', result: null, metrics: null, launch_state: 'submitted',
        remote_status: 'running', progress: 40, stage: '训练中', workspace: '/remote/exp-5',
      },
    })
    const w = mountLifecycle(r)
    expect(w.attributes('data-outcome')).toBe('running')
    expect(tones(w)).toEqual(['done', 'done', 'done', 'done', 'current', 'pending', 'pending'])
    const summary = w.get('[data-testid="report-lifecycle-summary"]').text()
    expect(summary).toContain('当前阶段：训练运行')
    expect(summary).toContain('真实训练')
  })

  it('准备中且工作区已创建：Agent 改代码为当前步骤；未建工作区则当前步骤为准备工作区', () => {
    const base = {
      header: { live: true, status: '运行中' },
      experiment: { state: 'running', result: null, metrics: null, launch_state: 'preparing', progress: 0, stage: '准备' },
    }
    const withWs = mountLifecycle(report({ ...base, experiment: { ...base.experiment, workspace: '/ws/exp-7' } }))
    expect(tones(withWs)).toEqual(['done', 'done', 'current', 'pending', 'pending', 'pending', 'pending'])
    const noWs = mountLifecycle(report({ ...base, experiment: { ...base.experiment, workspace: null } }))
    expect(tones(noWs)).toEqual(['done', 'current', 'pending', 'pending', 'pending', 'pending', 'pending'])
  })

  it('模拟推进的评估中 / 总结中阶段分别高亮对应步骤', () => {
    const ev = mountLifecycle(report({
      header: { live: true, status: '运行中' },
      experiment: { state: 'running', result: null, metrics: null, launch_state: 'sim', progress: 90, stage: '评估中' },
    }))
    expect(tones(ev)).toEqual(['done', 'done', 'done', 'done', 'done', 'current', 'pending'])
    const sm = mountLifecycle(report({
      header: { live: true, status: '运行中' },
      experiment: { state: 'running', result: null, metrics: null, launch_state: 'sim', progress: 97, stage: '总结中' },
    }))
    expect(tones(sm)).toEqual(['done', 'done', 'done', 'done', 'done', 'done', 'current'])
  })

  it('真实训练高进度（99%）仍停在训练运行，不按百分比显示评估 / 总结', () => {
    const r = mountLifecycle(report({
      mode: 'real',
      header: { live: true, status: '运行中' },
      experiment: {
        state: 'running', result: null, metrics: null, launch_state: 'submitted',
        remote_status: 'running', progress: 99, stage: '训练中', workspace: '/remote/exp-6',
      },
    }))
    expect(tones(r)).toEqual(['done', 'done', 'done', 'done', 'current', 'pending', 'pending'])
  })

  it('真实训练进程退出后（评估中）高亮指标评测步骤', () => {
    const r = mountLifecycle(report({
      mode: 'real',
      header: { live: true, status: '运行中' },
      experiment: {
        state: 'running', result: null, metrics: null, launch_state: 'submitted',
        remote_status: 'exited', remote_exit: 0, progress: 99, stage: '评估中', workspace: '/remote/exp-6',
      },
    }))
    expect(tones(r)).toEqual(['done', 'done', 'done', 'done', 'done', 'current', 'pending'])
  })

  it('远端训练失败且无指标：训练运行失败（红）', () => {
    const r = report({
      mode: 'real',
      header: { live: false, status: '失败' },
      experiment: {
        state: 'completed', result: '失败', metrics: null, launch_state: 'submitted',
        workspace: '/remote/exp-8', note: '远端训练失败，退出码 1；日志末尾：CUDA OOM',
      },
    })
    const w = mountLifecycle(r)
    expect(w.attributes('data-outcome')).toBe('failed')
    expect(tones(w)).toEqual(['done', 'done', 'done', 'done', 'failed', 'pending', 'pending'])
  })
})

// ExperimentLifecycle 是纯展示组件（无弹窗、无键盘交互、无 Escape 处理），
// 此处补充键盘事件不产生副作用的守护：组件不应因 keydown 改变任何渲染状态。
describe('ExperimentLifecycle 键盘事件无副作用', () => {
  it('任意 keydown（含 Escape）不改变生命周期步数与 data-outcome', async () => {
    const w = mountLifecycle(report({ header: { live: false, benchmark: '当前最佳方案' } }))
    const before = tones(w)
    const outcomeBefore = w.attributes('data-outcome')
    await w.find('[data-testid="report-lifecycle"]').trigger('keydown', { key: 'Escape' })
    document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }))
    await nextTick()
    expect(tones(w)).toEqual(before)
    expect(w.attributes('data-outcome')).toBe(outcomeBefore)
  })
})
