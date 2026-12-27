import { describe, expect, it } from 'vitest'
import {
  HIGHLIGHT_LANGUAGES,
  hasHighlightLanguage,
  highlightWithHljs,
} from '../src/utils/codeHighlight'
import { highlightCode, renderMarkdown } from '../src/utils/markdown'

describe('highlight.js 按需语言子集', () => {
  it('注册了界面与测试常用的语言子集（不再打包 common 全量）', () => {
    for (const lang of ['python', 'javascript', 'typescript', 'bash', 'json', 'sql', 'yaml', 'markdown', 'xml', 'css', 'go', 'rust', 'java', 'dockerfile', 'ini', 'plaintext']) {
      expect(HIGHLIGHT_LANGUAGES).toContain(lang)
      expect(hasHighlightLanguage(lang)).toBe(true)
    }
    // 未注册语言不报错，交由调用方回退纯转义文本
    expect(hasHighlightLanguage('not-a-real-lang')).toBe(false)
    expect(hasHighlightLanguage('')).toBe(false)
  })

  it('highlight.js 内置别名（js / ts / py / sh / yml / html / md）可正常识别', () => {
    expect(hasHighlightLanguage('js')).toBe(true)
    expect(hasHighlightLanguage('ts')).toBe(true)
    expect(hasHighlightLanguage('py')).toBe(true)
    expect(hasHighlightLanguage('sh')).toBe(true)
    expect(hasHighlightLanguage('yml')).toBe(true)
    expect(hasHighlightLanguage('html')).toBe(true)
    expect(hasHighlightLanguage('md')).toBe(true)
  })

  it('highlightWithHljs：未知语言返回 null；已知语言返回带 token 的转义片段', () => {
    expect(highlightWithHljs('const a = 1', 'not-a-real-lang')).toBeNull()
    const js = highlightWithHljs('const a = "<b>"', 'js')
    expect(js).toContain('hljs-keyword')
    expect(js).not.toContain('<b>')
    expect(js).toContain('&lt;b&gt;')
  })

  it('highlightCode：已知语言着色，未注册语言回退转义文本', () => {
    expect(highlightCode('def f():\n  return 1', 'python')).toContain('hljs-keyword')
    expect(highlightCode('a: 1\nb: 2', 'yaml')).toContain('hljs-attr')
    expect(highlightCode('SELECT * FROM t', 'sql')).toContain('hljs-keyword')
    expect(highlightCode('<x>', 'haskell')).toBe('&lt;x&gt;')
  })

  it('renderMarkdown 中 bash / json / js / ts 代码块保持既有高亮行为', () => {
    expect(renderMarkdown('```bash\necho hi\n```')).toContain('hljs-built_in')
    expect(renderMarkdown('```json\n{"a": 1}\n```')).toContain('hljs-attr')
    expect(renderMarkdown('```js\nconst a = 1\n```')).toContain('language-js')
    expect(renderMarkdown('```ts\nlet n: number = 1\n```')).toContain('hljs-keyword')
  })
})
