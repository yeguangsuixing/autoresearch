import { describe, expect, it } from 'vitest'
import { escapeHtml, highlightCode, normalizeCodeLang, renderCodeBlock, renderMarkdown } from '../src/utils/markdown'

describe('markdown 代码块高亮与渲染容器', () => {
  it('围栏代码块渲染 .md-code 容器：语言名 + 复制按钮 + pre/code', () => {
    const html = renderMarkdown('```python\nprint("hi")\n```')
    expect(html).toContain('<div class="md-code">')
    expect(html).toContain('<div class="md-code-head">')
    expect(html).toContain('<span class="md-code-lang">python</span>')
    expect(html).toContain('<button type="button" class="md-code-copy" data-copy-code>复制</button>')
    expect(html).toContain('<pre class="md-code-pre"><code class="hljs language-python">')
    expect(html).toContain('print')
    expect(html).toContain('</code></pre></div>')
  })

  it('Python 代码关键字被 highlight.js token 包裹', () => {
    const html = renderMarkdown('```python\ndef add(a, b):\n    return a + b\n```')
    expect(html).toContain('hljs-keyword')
    expect(html).toContain('hljs-title')
    expect(html).toContain('>def</span>')
    expect(html).toContain('>return</span>')
    expect(html).toContain('add')
  })

  it('TypeScript 代码关键字 / 字符串被 token 包裹（含 ts 别名）', () => {
    const tsHtml = renderMarkdown('```typescript\nconst answer: string = "hi"\nfunction greet(name: string) { return name }\n```')
    expect(tsHtml).toContain('language-typescript')
    expect(tsHtml).toContain('hljs-keyword')
    expect(tsHtml).toContain('hljs-string')
    expect(tsHtml).toContain('const')

    const aliasHtml = renderMarkdown('```ts\nconst n: number = 1\n```')
    expect(aliasHtml).toContain('<span class="md-code-lang">ts</span>')
    expect(aliasHtml).toContain('hljs-keyword')
    expect(aliasHtml).toContain('const')
  })

  it('未知语言不报错，且内容 HTML 转义（<script> 不出现）', () => {
    expect(() =>
      renderMarkdown('```not-a-real-lang\n<script>alert(1)</script>\n```'),
    ).not.toThrow()
    const html = renderMarkdown('```not-a-real-lang\n<script>alert(1)</script>\n```')
    expect(html).toContain('<div class="md-code">')
    expect(html).toContain('<span class="md-code-lang">not-a-real-lang</span>')
    expect(html).not.toContain('<script>')
    expect(html).not.toContain('<script')
    expect(html).toContain('&lt;script&gt;alert(1)&lt;/script&gt;')
  })

  it('已知语言中的原始 HTML 同样被转义', () => {
    const html = renderMarkdown('```python\nprint("<script>alert(1)</script>")\n```')
    expect(html).not.toContain('<script>')
    expect(html).not.toContain('<script')
    expect(html).toContain('&lt;script&gt;')
  })

  it('无代码块的普通 Markdown 输出与 markdown-it 默认一致', () => {
    expect(renderMarkdown('你好 **世界**')).toBe('<p>你好 <strong>世界</strong></p>\n')
    expect(renderMarkdown('第一行\n第二行')).toBe('<p>第一行<br>\n第二行</p>\n')
    expect(renderMarkdown('')).toBe('')
    expect(renderMarkdown(null)).toBe('')
  })

  it('行内代码不包装成 .md-code，也不做代码块高亮', () => {
    const html = renderMarkdown('使用 `const x = 1` 即可')
    expect(html).toContain('<code>const x = 1</code>')
    expect(html).not.toContain('md-code')
    expect(html).not.toContain('data-copy-code')
    expect(html).not.toContain('hljs')
  })

  it('无语言围栏代码块回退为 text 标签并转义内容', () => {
    const html = renderMarkdown('```\nplain <b>x</b>\n```')
    expect(html).toContain('<span class="md-code-lang">text</span>')
    expect(html).toContain('data-copy-code')
    expect(html).toContain('<code class="hljs">')
    expect(html).not.toContain('<b>x</b>')
    expect(html).toContain('&lt;b&gt;x&lt;/b&gt;')
  })

  it('info 字符串只取首个语言标识，附加参数不进入标签与类名', () => {
    const html = renderMarkdown('```python title="demo.py"\nx = 1\n```')
    expect(html).toContain('<span class="md-code-lang">python</span>')
    expect(html).toContain('language-python')
    expect(html).not.toContain('title=&quot;demo.py&quot;')
    expect(html).not.toContain('language-python title')
  })

  it('恶意语言标识被转义，不注入标签', () => {
    const html = renderMarkdown('```"><img src=x onerror=alert(1)>\ncode\n```')
    expect(html).not.toContain('<img')
    expect(html).toContain('&lt;img')
  })

  it('多个代码块各自独立包装，普通段落不受影响', () => {
    const html = renderMarkdown('段落\n\n```js\nconst a = 1\n```\n\n中间\n\n```bash\necho hi\n```')
    expect((html.match(/class="md-code"/g) || []).length).toBe(2)
    expect(html).toContain('<span class="md-code-lang">js</span>')
    expect(html).toContain('<span class="md-code-lang">bash</span>')
    expect(html).toContain('<p>段落</p>')
    expect(html).toContain('<p>中间</p>')
  })

  it('导出辅助函数：escapeHtml / normalizeCodeLang / highlightCode / renderCodeBlock', () => {
    expect(escapeHtml(`<a href="x">&'`)).toBe('&lt;a href=&quot;x&quot;&gt;&amp;&#39;')
    expect(normalizeCodeLang('  Python  title=x ')).toBe('python')
    expect(normalizeCodeLang('')).toBe('')
    expect(highlightCode('<x>', 'nope')).toBe('&lt;x&gt;')
    expect(highlightCode('const a = 1', 'js')).toContain('hljs-keyword')
    const block = renderCodeBlock('x < y', 'unknown')
    expect(block).toContain('x &lt; y')
    expect(block).toContain('data-copy-code')
  })
})
