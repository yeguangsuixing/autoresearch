import { flushPromises, mount } from '@vue/test-utils'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { defineComponent, h } from 'vue'

vi.mock('../src/api/client', async () => (await import('./helpers/mockApiClient')).apiClientMock())

vi.mock('element-plus/es/components/message/index', async () => (await import('./helpers/elementPlusMessageMock')).elementPlusMessageMock())

vi.mock('element-plus/es/components/message-box/index', () => ({
  ElMessageBox: { confirm: vi.fn() },
}))

import {
  createBenchmark,
  createEvalSet,
  deleteBenchmark,
  deleteEvalSet,
  getEvalSet,
  listBenchmarks,
  listEvalSets,
  updateEvalSet,
} from '../src/api/client'
import { ElMessageBox } from 'element-plus/es/components/message-box/index'
import EvalSetsView from '../src/views/EvalSetsView.vue'

const ElDialogStub = defineComponent({
  name: 'ElDialog',
  props: { modelValue: Boolean, title: String },
  emits: ['update:modelValue'],
  setup(props, { slots }) {
    return () =>
      props.modelValue
        ? h('div', { class: 'el-dialog' }, [h('h3', props.title || ''), slots.default ? slots.default() : null])
        : null
  },
})

const SET = {
  id: 3,
  name: '客服问答评测集',
  description: '基础问答',
  kind: 'qa',
  kind_label: '问答',
  tags: ['客服', '中文'],
  item_count: 2,
  benchmark_count: 1,
  created_at: '2026-01-01T00:00:00Z',
  updated_at: '2026-01-01T00:00:00Z',
}

const BENCH = {
  id: 9,
  eval_set_id: 3,
  name: '准确率基线',
  description: '',
  metric: 'accuracy',
  baseline_value: 0.82,
  target_value: 0.9,
  higher_is_better: true,
  notes: '上线门槛',
  created_at: '2026-01-01T00:00:00Z',
  updated_at: '2026-01-01T00:00:00Z',
}

function mountView() {
  return mount(EvalSetsView, { global: { stubs: { 'el-dialog': ElDialogStub } } })
}

describe('EvalSetsView 评测集与基准', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    vi.mocked(listEvalSets).mockResolvedValue({ items: [SET] as any })
    vi.mocked(listBenchmarks).mockResolvedValue({ items: [BENCH] as any })
    vi.mocked(ElMessageBox.confirm).mockResolvedValue('confirm' as any)
  })

  it('加载并渲染评测集、用例数、标签与基准', async () => {
    const wrapper = mountView()
    await flushPromises()
    expect(listEvalSets).toHaveBeenCalledTimes(1)
    expect(listBenchmarks).toHaveBeenCalledWith(3)

    const card = wrapper.find('[data-testid="eval-card-3"]')
    expect(card.exists()).toBe(true)
    expect(card.text()).toContain('客服问答评测集')
    expect(card.find('[data-testid="eval-kind"]').text()).toBe('问答')
    expect(card.find('[data-testid="eval-item-count"]').text()).toBe('2 条用例')
    expect(card.text()).toContain('客服')

    const row = card.find('[data-testid="eval-bench-row-9"]')
    expect(row.text()).toContain('准确率基线')
    expect(row.text()).toContain('0.82')
    expect(row.text()).toContain('0.9')
    expect(row.text()).toContain('越高越好')
  })

  it('新建评测集：逐行文本用例随表单提交', async () => {
    vi.mocked(createEvalSet).mockResolvedValue({ ...SET, id: 4 } as any)
    const wrapper = mountView()
    await flushPromises()

    await wrapper.find('[data-testid="evals-new-btn"]').trigger('click')
    await wrapper.find('[data-testid="eval-name"]').setValue('新评测集')
    await wrapper.find('[data-testid="eval-description"]').setValue('描述')
    await wrapper.find('[data-testid="eval-kind-select"]').setValue('classification')
    await wrapper.find('[data-testid="eval-tags"]').setValue('分类, 英文')
    await wrapper.find('[data-testid="eval-items"]').setValue('猫 | animal\n狗 | animal\n\n第三行')
    await flushPromises()
    expect(wrapper.find('[data-testid="eval-items-count"]').text()).toContain('3 条用例')

    await wrapper.find('form').trigger('submit')
    await flushPromises()
    expect(createEvalSet).toHaveBeenCalledWith({
      name: '新评测集',
      description: '描述',
      kind: 'classification',
      tags: '分类, 英文',
      items: '猫 | animal\n狗 | animal\n\n第三行',
    })
    expect(wrapper.find('.el-dialog').exists()).toBe(false)
    expect(listEvalSets).toHaveBeenCalledTimes(2)
  })

  it('名称为空时阻止保存并提示', async () => {
    const wrapper = mountView()
    await flushPromises()
    await wrapper.find('[data-testid="evals-new-btn"]').trigger('click')
    await wrapper.find('[data-testid="eval-name"]').setValue('   ')
    await wrapper.find('form').trigger('submit')
    await flushPromises()
    expect(createEvalSet).not.toHaveBeenCalled()
    expect(wrapper.find('[data-testid="eval-dialog-error"]').text()).toContain('评测集名称不能为空')
  })

  it('编辑评测集：加载详情（含备注时用 JSON 展示）并保存', async () => {
    vi.mocked(getEvalSet).mockResolvedValue({
      ...SET,
      items: [{ input: '你好', expected: '您好', note: '礼貌用语' }],
    } as any)
    vi.mocked(updateEvalSet).mockResolvedValue(SET as any)
    const wrapper = mountView()
    await flushPromises()

    await wrapper.find('[data-testid="eval-edit-3"]').trigger('click')
    await flushPromises()
    expect(getEvalSet).toHaveBeenCalledWith(3)
    const itemsInput = wrapper.find('[data-testid="eval-items"]').element as HTMLTextAreaElement
    expect(itemsInput.value).toContain('"note": "礼貌用语"')
    expect((wrapper.find('[data-testid="eval-tags"]').element as HTMLInputElement).value).toBe('客服, 中文')

    await wrapper.find('form').trigger('submit')
    await flushPromises()
    expect(updateEvalSet).toHaveBeenCalledWith(3, expect.objectContaining({ name: '客服问答评测集', kind: 'qa' }))
  })

  it('添加基准：提交数字类型的基线与目标值', async () => {
    vi.mocked(createBenchmark).mockResolvedValue({ ...BENCH, id: 10 } as any)
    const wrapper = mountView()
    await flushPromises()

    await wrapper.find('[data-testid="eval-add-bench-3"]').trigger('click')
    await wrapper.find('[data-testid="bench-name"]').setValue('延迟基线')
    await wrapper.find('[data-testid="bench-metric"]').setValue('latency_ms')
    await wrapper.find('[data-testid="bench-baseline"]').setValue('120')
    await wrapper.find('[data-testid="bench-target"]').setValue('80')
    await wrapper.find('[data-testid="bench-higher"]').setValue(false)
    await wrapper.find('form').trigger('submit')
    await flushPromises()
    expect(createBenchmark).toHaveBeenCalledWith({
      eval_set_id: 3,
      name: '延迟基线',
      metric: 'latency_ms',
      baseline_value: 120,
      target_value: 80,
      higher_is_better: false,
      notes: '',
    })
  })

  it('删除评测集与基准前确认，确认后调用删除接口并刷新', async () => {
    vi.mocked(deleteEvalSet).mockResolvedValue({ ok: true, id: 3 })
    vi.mocked(deleteBenchmark).mockResolvedValue({ ok: true, id: 9 })
    const wrapper = mountView()
    await flushPromises()

    await wrapper.find('[data-testid="eval-bench-delete-9"]').trigger('click')
    await flushPromises()
    expect(ElMessageBox.confirm).toHaveBeenCalled()
    expect(deleteBenchmark).toHaveBeenCalledWith(9)

    await wrapper.find('[data-testid="eval-delete-3"]').trigger('click')
    await flushPromises()
    expect(deleteEvalSet).toHaveBeenCalledWith(3)
  })

  it('取消确认时不删除', async () => {
    vi.mocked(ElMessageBox.confirm).mockRejectedValue('cancel' as any)
    const wrapper = mountView()
    await flushPromises()
    await wrapper.find('[data-testid="eval-delete-3"]').trigger('click')
    await flushPromises()
    expect(deleteEvalSet).not.toHaveBeenCalled()
  })

  it('加载失败显示错误信息', async () => {
    vi.mocked(listEvalSets).mockRejectedValue(new Error('服务不可用'))
    const wrapper = mountView()
    await flushPromises()
    expect(wrapper.find('[data-testid="evals-error"]').text()).toContain('服务不可用')
  })
  it('空列表显示空态文案，不渲染评测集卡片也不显示错误', async () => {
    vi.mocked(listEvalSets).mockResolvedValue({ items: [] } as any)
    const wrapper = mountView()
    await flushPromises()

    expect(wrapper.find('[data-testid="evals-error"]').exists()).toBe(false)
    const empty = wrapper.find('[data-testid="evals-empty"]')
    expect(empty.exists()).toBe(true)
    expect(empty.text()).toBe('暂无评测集，点击「新建评测集」创建。')
    expect(wrapper.findAll('.eval-card')).toHaveLength(0)
    expect(listBenchmarks).not.toHaveBeenCalled()
  })

  it('加载失败后点击搜索重试成功，错误消失并渲染评测集', async () => {
    vi.mocked(listEvalSets)
      .mockRejectedValueOnce(new Error('502 网关错误'))
      .mockResolvedValueOnce({ items: [SET] } as any)
    const wrapper = mountView()
    await flushPromises()

    // 失败态：显示错误，且不显示列表
    expect(listEvalSets).toHaveBeenCalledTimes(1)
    expect(wrapper.find('[data-testid="evals-error"]').text()).toContain('502 网关错误')
    expect(wrapper.findAll('.eval-card')).toHaveLength(0)

    // 点击搜索按钮重试：发起第二次请求并渲染数据
    await wrapper.find('[data-testid="evals-search-btn"]').trigger('click')
    await flushPromises()
    expect(listEvalSets).toHaveBeenCalledTimes(2)
    expect(wrapper.find('[data-testid="evals-error"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="eval-card-3"]').text()).toContain('客服问答评测集')
  })

  it('基准加载失败时回退为空基准并显示「暂无基准」而不是崩溃', async () => {
    vi.mocked(listBenchmarks).mockRejectedValue(new Error('基准接口失败'))
    const wrapper = mountView()
    await flushPromises()

    expect(wrapper.find('[data-testid="eval-card-3"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="eval-bench-table"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="eval-bench-empty"]').text()).toBe('暂无基准')
  })

  it('新建评测集保存失败时在弹窗内提示，弹窗不关闭且列表不刷新', async () => {
    vi.mocked(createEvalSet).mockRejectedValue(new Error('创建失败：名称重复'))
    const wrapper = mountView()
    await flushPromises()
    await wrapper.find('[data-testid="evals-new-btn"]').trigger('click')
    await wrapper.find('[data-testid="eval-name"]').setValue('重名评测集')
    await wrapper.find('form').trigger('submit')
    await flushPromises()

    expect(createEvalSet).toHaveBeenCalledTimes(1)
    expect(wrapper.find('[data-testid="eval-dialog-error"]').text()).toContain('创建失败：名称重复')
    expect(wrapper.find('.el-dialog').exists()).toBe(true)
    expect(listEvalSets).toHaveBeenCalledTimes(1)
    expect(wrapper.find('[data-testid="eval-save"]').attributes('disabled')).toBeUndefined()
  })
})
