import { describe, expect, it } from 'vitest'
import { normalizeAskOptions, parseAskPayload, parseAskQuestions } from '../src/utils/question'

describe('parseAskQuestions', () => {
  it('解析新格式 questions 数组（含 label/description 选项与字符串选项）', () => {
    const raw = {
      purpose: '确认训练配置',
      questions: [
        {
          question: '使用哪张 GPU？',
          options: [
            { label: 'A100', description: '40G 显存' },
            { label: 'V100' },
          ],
        },
        { question: '是否开启混合精度？', options: ['是', { label: '否', description: '使用 FP32' }] },
      ],
    }
    expect(parseAskQuestions(raw)).toEqual([
      {
        question: '使用哪张 GPU？',
        options: [
          { label: 'A100', description: '40G 显存' },
          { label: 'V100', description: '' },
        ],
      },
      {
        question: '是否开启混合精度？',
        options: [
          { label: '是', description: '' },
          { label: '否', description: '使用 FP32' },
        ],
      },
    ])
  })

  it('兼容旧格式单个 question / options 与 JSON 字符串', () => {
    const legacy = JSON.stringify({
      purpose: '了解数据位置',
      question: '训练集在哪里？',
      options: [{ label: '/data/train', description: '默认目录' }, { label: '/mnt/data' }],
    })
    expect(parseAskQuestions(legacy)).toEqual([
      {
        question: '训练集在哪里？',
        options: [
          { label: '/data/train', description: '默认目录' },
          { label: '/mnt/data', description: '' },
        ],
      },
    ])
    expect(parseAskPayload(legacy)).toEqual({
      purpose: '了解数据位置',
      questions: [
        {
          question: '训练集在哪里？',
          options: [
            { label: '/data/train', description: '默认目录' },
            { label: '/mnt/data', description: '' },
          ],
        },
      ],
    })
  })

  it('支持字符串问题项、text 字段与 questions 优先于旧 question', () => {
    expect(parseAskQuestions({ questions: ['问题一', { text: '问题二', options: [] }] })).toEqual([
      { question: '问题一', options: [] },
      { question: '问题二', options: [] },
    ])
    expect(
      parseAskQuestions({
        question: '旧问题',
        questions: [{ question: '新问题', options: [{ label: 'A' }] }],
      }),
    ).toEqual([{ question: '新问题', options: [{ label: 'A', description: '' }] }])
  })

  it('非法 JSON / 空值 / 缺问题时返回空结果', () => {
    expect(parseAskQuestions('')).toEqual([])
    expect(parseAskQuestions('{not-json')).toEqual([])
    expect(parseAskQuestions(null)).toEqual([])
    expect(parseAskQuestions(undefined)).toEqual([])
    expect(parseAskQuestions(123)).toEqual([])
    expect(parseAskQuestions({ purpose: '只有目的' })).toEqual([])
    expect(parseAskQuestions({ questions: [{ question: '   ' }, { options: [] }, null] })).toEqual([])
    expect(parseAskPayload('{bad')).toEqual({ purpose: '', questions: [] })
    expect(parseAskPayload({ question: '旧问题', description: '旧目的' })).toEqual({
      purpose: '旧目的',
      questions: [{ question: '旧问题', options: [] }],
    })
  })

  it('normalizeAskOptions 过滤无效选项并兼容 desc / value 字段', () => {
    expect(normalizeAskOptions(null)).toEqual([])
    expect(
      normalizeAskOptions(['  ', { label: '' }, { label: 'A', desc: '说明' }, { value: 'B' }, 'C']),
    ).toEqual([
      { label: 'A', description: '说明' },
      { label: 'B', description: '' },
      { label: 'C', description: '' },
    ])
  })
})
