import { describe, expect, it } from 'vitest'
import type { GoalHypothesis } from '../src/api/types'
import {
  HYPOTHESIS_STATUS_META,
  computeHypothesisCounts,
  emptyHypothesisCounts,
  experimentChipTitle,
  experimentVerdictClass,
  experimentVerdictKey,
  experimentVerdictLabel,
  hasHypothesisVerdictSignal,
  hypothesisCodeNum,
  hypothesisEvidenceText,
  hypothesisNeedsMoreData,
  hypothesisRecommended,
  hypothesisRecommendedLabel,
  hypothesisStatusClass,
  hypothesisStatusLabel,
  hypothesisTimeValue,
  isHypothesisActive,
  normalizeHypothesisCounts,
  showHypothesisVerdictBadge,
} from '../src/utils/hypothesisView'
import { eventKindOf, eventText } from '../src/utils/researchEvents'

function hypo(over: Partial<GoalHypothesis> = {}): GoalHypothesis {
  return { id: 1, code: 'H-3', status: 'testing', ...over } as GoalHypothesis
}

describe('hypothesisView', () => {
  it('统计与归一化计数', () => {
    const list = [
      hypo({ id: 1, status: 'open' }),
      hypo({ id: 2, status: 'testing' }),
      hypo({ id: 3, status: 'supported' }),
    ]
    const c = computeHypothesisCounts(list)
    expect(c).toEqual({ total: 3, open: 1, testing: 1, supported: 1, refuted: 0, inconclusive: 0, dropped: 0 })
    expect(emptyHypothesisCounts().total).toBe(0)
    const norm = normalizeHypothesisCounts({ total: 5, open: 2, supported: 'x' }, list)
    expect(norm.total).toBe(5)
    expect(norm.open).toBe(2)
    expect(norm.testing).toBe(1)
    // total=0 但列表非空时按列表重算
    expect(normalizeHypothesisCounts({ total: 0 }, list).total).toBe(3)
    expect(normalizeHypothesisCounts(null, list).total).toBe(3)
  })

  it('状态文案、样式与排序键', () => {
    expect(hypothesisStatusLabel('supported')).toBe('已证实')
    expect(hypothesisStatusLabel('')).toBe('未知')
    expect(hypothesisStatusClass('refuted')).toBe(HYPOTHESIS_STATUS_META.refuted.cls)
    expect(hypothesisStatusClass('nope')).toBe('hypo-badge-muted')
    expect(isHypothesisActive('open')).toBe(true)
    expect(isHypothesisActive('supported')).toBe(false)
    expect(hypothesisCodeNum(hypo({ code: 'H-12' }))).toBe(12)
    expect(hypothesisCodeNum(hypo({ code: '' }))).toBe(Number.MAX_SAFE_INTEGER)
    expect(hypothesisTimeValue(hypo({ concluded_at: '2026-01-02T00:00:00Z' }))).toBe(Date.parse('2026-01-02T00:00:00Z'))
    expect(hypothesisTimeValue(hypo({}))).toBe(0)
  })

  it('推荐结论优先取 evidence，否则按实验 verdict 推导', () => {
    expect(hypothesisRecommended(hypo({ evidence: { recommended: 'needs_more_data' } } as any))).toBe('needs_more_data')
    expect(hypothesisRecommended(hypo({ experiments: [{ verdict: 'predicted_met' }, { verdict: 'predicted_met' }] } as any))).toBe('supported')
    expect(hypothesisRecommended(hypo({ experiments: [{ verdict: 'predicted_not_met' }] } as any))).toBe('refuted')
    expect(hypothesisRecommended(hypo({ experiments: [{ verdict: 'predicted_met' }, { verdict: 'predicted_not_met' }] } as any))).toBe('inconclusive')
    expect(hypothesisRecommended(hypo({ experiments: [] } as any))).toBe('')
    expect(hypothesisRecommendedLabel(hypo({ evidence: { recommended: 'refuted' } } as any))).toBe('建议证伪')
    expect(hypothesisNeedsMoreData(hypo({ evidence: { recommended: 'needs_more_data' } } as any))).toBe(true)
  })

  it('判定徽标只在进行中且有信号时展示', () => {
    const testing = hypo({ status: 'testing', experiments: [{ verdict: 'predicted_met' }] } as any)
    expect(hasHypothesisVerdictSignal(testing)).toBe(true)
    expect(showHypothesisVerdictBadge(testing)).toBe(true)
    const concluded = hypo({ status: 'supported', experiments: [{ verdict: 'predicted_met' }] } as any)
    expect(showHypothesisVerdictBadge(concluded)).toBe(false)
    expect(showHypothesisVerdictBadge(hypo({ status: 'open', experiments: [] } as any))).toBe(false)
    expect(showHypothesisVerdictBadge(null)).toBe(false)
  })

  it('实验级判定与证据文案', () => {
    expect(experimentVerdictKey('predicted_met')).toBe('met')
    expect(experimentVerdictKey('predicted_not_met')).toBe('not_met')
    expect(experimentVerdictKey('inconclusive')).toBe('inconclusive')
    expect(experimentVerdictKey(null)).toBe('')
    expect(experimentVerdictLabel('predicted_met')).toBe('✓ 达标')
    expect(experimentVerdictClass('predicted_not_met')).toBe('exp-verdict-not-met')
    expect(experimentChipTitle({ serial: 2, verdict_note: ' 备注 ' })).toBe('备注')
    expect(experimentChipTitle({ serial: 2, verdict: 'predicted_met' })).toBe('自动判定：✓ 达标')
    expect(experimentChipTitle({ serial: 2 })).toBe('查看 EXP-2 实验报告')
    expect(hypothesisEvidenceText(hypo({ evidence: { repeats: 3, has_control: true } } as any))).toBe('验证 3 次 · 有对照')
    expect(hypothesisEvidenceText(hypo({}))).toBe('')
  })
})

describe('researchEvents', () => {
  it('事件分类与正文清洗', () => {
    expect(eventKindOf({ id: 'log-1', text: 'x' } as any)).toBe('log')
    expect(eventKindOf({ id: 'e1', text: '实验失败：超时' } as any)).toBe('warn')
    expect(eventKindOf({ id: 'e2', text: '派发给实验 Agent' } as any)).toBe('tool')
    expect(eventKindOf({ id: 'e3', text: '完成', serial: 4 } as any)).toBe('experiment')
    expect(eventKindOf({ id: 'e4', text: '完成' } as any)).toBe('platform')
    expect(eventText({ id: 'e5', text: '通知协调者 · 完成 · 实验 EXP-1 已结束' } as any)).toBe('实验 EXP-1 已结束')
    expect(eventText({ id: 'e6', text: '原样文本' } as any)).toBe('原样文本')
  })
})
