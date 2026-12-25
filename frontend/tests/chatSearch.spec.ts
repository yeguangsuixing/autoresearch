import { describe, expect, it } from 'vitest'
import { buildSnippet, messageSearchText, searchMessages, splitHighlight } from '../src/utils/chatSearch'

describe('chatSearch 纯函数', () => {
  it('messageSearchText 汇总 content、reasoning、segments 文本与工具字段', () => {
    const msg = {
      id: 1,
      role: 'assistant',
      content: '结论：准确率提升到 91%',
      reasoning: '先检查数据泄漏',
      segments: [
        { type: 'reasoning', text: '思考片段内容' },
        { type: 'text', text: '正文片段内容' },
        {
          type: 'tool',
          name: 'run_bash',
          purpose: '查看训练日志',
          summary: '返回 10 行',
          args: { command: 'tail -n 10 train.log', nested: { k: '深层参数值' } },
          output: 'loss=0.12',
        },
      ],
      tools: [
        { name: 'read_file', purpose: '读取配置', summary: '配置文件已读取', args: { path: '/data/cfg.yaml' }, output: 'lr: 0.001' },
      ],
    }
    const text = messageSearchText(msg)
    for (const expected of [
      '结论：准确率提升到 91%',
      '先检查数据泄漏',
      '思考片段内容',
      '正文片段内容',
      'run_bash',
      '查看训练日志',
      '返回 10 行',
      'tail -n 10 train.log',
      '深层参数值',
      'loss=0.12',
      'read_file',
      '读取配置',
      '配置文件已读取',
      '/data/cfg.yaml',
      'lr: 0.001',
    ]) {
      expect(text).toContain(expected)
    }
  })

  it('messageSearchText 容忍字符串消息、空值与循环引用对象，不抛错', () => {
    expect(messageSearchText('纯字符串消息')).toBe('纯字符串消息')
    expect(messageSearchText(null)).toBe('')
    expect(messageSearchText(undefined)).toBe('')
    expect(messageSearchText({})).toBe('')
    const cyclic: any = { content: '循环对象正文' }
    cyclic.tools = [{ name: 't1', args: cyclic }]
    expect(() => messageSearchText(cyclic)).not.toThrow()
    expect(messageSearchText(cyclic)).toContain('循环对象正文')
    // segments 中混入 null/数字/字符串也不抛错
    const messy: any = { content: 'x', segments: [null, 123, '片段字符串', { type: 'tool', name: 'tool_x', summary: '工具摘要' }] }
    const text = messageSearchText(messy)
    expect(text).toContain('片段字符串')
    expect(text).toContain('工具摘要')
  })

  it('searchMessages 大小写不敏感、返回消息下标与命中字段', () => {
    const messages = [
      { id: 1, role: 'user', content: '请检查 GPU 利用率' },
      { id: 2, role: 'assistant', content: 'GPU 利用率偏低，怀疑数据加载' },
      { id: 3, role: 'assistant', content: '与问题无关的回复', reasoning: 'gpu 调度细节', tools: [{ name: 'gpu_info', summary: 'GPU 状态正常' }] },
    ]
    const res = searchMessages(messages, 'gpu')
    expect(res.map((r) => r.index)).toEqual([0, 1, 2])
    expect(res[0].fields).toContain('content')
    expect(res[1].fields).toContain('content')
    expect(res[2].fields).toEqual(expect.arrayContaining(['reasoning', 'tools']))
    expect(res[0].snippet).toContain('GPU')
  })

  it('searchMessages 命中 segments 与工具卡片字段（name/purpose/args/output）', () => {
    const messages = [
      { id: 1, role: 'assistant', content: '普通回复', segments: [{ type: 'text', text: 'segments 命中特定词' }] },
      {
        id: 2,
        role: 'assistant',
        content: '',
        tools: [{ name: 'spawn_subagent', purpose: '派发特定词任务', args: { objective: '里的特定词' }, output: '输出里的特定词' }],
      },
    ]
    const res = searchMessages(messages, '特定词')
    expect(res).toHaveLength(2)
    expect(res[0].fields).toContain('segments')
    expect(res[1].fields).toContain('tools')
  })

  it('searchMessages 忽略纯空白查询与空数组，并支持 limit', () => {
    const messages = Array.from({ length: 6 }, (_, i) => ({ content: `匹配词 ${i}` }))
    expect(searchMessages(messages, '   ')).toEqual([])
    expect(searchMessages(messages, '')).toEqual([])
    expect(searchMessages([], '匹配词')).toEqual([])
    expect(searchMessages(null as any, '匹配词')).toEqual([])
    expect(searchMessages(messages, '匹配词', 3)).toHaveLength(3)
    expect(searchMessages(messages, '匹配词', 3).map((r) => r.index)).toEqual([0, 1, 2])
  })

  it('snippet 截取命中词附近约 60 字并带省略号，空白折叠', () => {
    const long = 'A'.repeat(200) + '\n\n  命中词  ' + 'B'.repeat(200)
    const res = searchMessages([{ content: long }], '命中词')
    expect(res).toHaveLength(1)
    const { snippet } = res[0]
    expect(snippet).toContain('命中词')
    expect(snippet.startsWith('…')).toBe(true)
    expect(snippet.endsWith('…')).toBe(true)
    expect(snippet).not.toContain('\n')
    // 省略号外主体长度约 60 字（24 + 3 + 36）
    expect(snippet.replace(/…/g, '').length).toBeLessThanOrEqual(70)
    expect(snippet.length).toBeGreaterThan(40)
  })

  it('buildSnippet 对短文本不添加多余省略号', () => {
    expect(buildSnippet('短文本命中词结尾', 3, 3)).toBe('短文本命中词结尾')
  })

  it('searchMessages 对正则特殊字符按字面量匹配，不抛错', () => {
    const messages = [
      { content: '错误码 a.*+?[x] (test) $1 ^$' },
      { content: '不包含特殊符号的普通文本' },
    ]
    const res = searchMessages(messages, '.*+?[x]')
    expect(res).toHaveLength(1)
    expect(res[0].index).toBe(0)
    expect(searchMessages(messages, '(((')).toEqual([])
  })

  it('splitHighlight 按不区分大小写拆分命中片段并保留原始大小写', () => {
    const parts = splitHighlight('Hello GPU and gpu again', 'Gpu')
    expect(parts).toEqual([
      { text: 'Hello ', hit: false },
      { text: 'GPU', hit: true },
      { text: ' and ', hit: false },
      { text: 'gpu', hit: true },
      { text: ' again', hit: false },
    ])
    expect(parts.map((p) => p.text).join('')).toBe('Hello GPU and gpu again')
  })

  it('splitHighlight 处理空查询、无命中、空文本与特殊字符', () => {
    expect(splitHighlight('abc', '')).toEqual([{ text: 'abc', hit: false }])
    expect(splitHighlight('abc', '   ')).toEqual([{ text: 'abc', hit: false }])
    expect(splitHighlight('abc', 'zzz')).toEqual([{ text: 'abc', hit: false }])
    expect(splitHighlight('', 'abc')).toEqual([])
    const parts = splitHighlight('a.b+c a.b+c', 'a.b+c')
    expect(parts).toEqual([
      { text: 'a.b+c', hit: true },
      { text: ' ', hit: false },
      { text: 'a.b+c', hit: true },
    ])
    // 连续命中
    expect(splitHighlight('aaaa', 'aa')).toEqual([
      { text: 'aa', hit: true },
      { text: 'aa', hit: true },
    ])
  })
})
