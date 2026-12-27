/**
 * 代码块语法高亮：只注册常用语言子集，替代 `highlight.js/lib/common`（36 种语言，约 410KB 源码）。
 *
 * - 语言别名（js / ts / py / sh / yml / html …）由 highlight.js 自带别名表处理；
 * - 不调用 highlightAuto，未注册语言的代码块由 markdown.ts 回退为纯转义文本；
 * - 本模块只被 markdown.ts（懒加载的视图 chunk）引用，不进入首屏入口 chunk。
 */
import hljs from 'highlight.js/lib/core'
import bash from 'highlight.js/lib/languages/bash'
import css from 'highlight.js/lib/languages/css'
import dockerfile from 'highlight.js/lib/languages/dockerfile'
import go from 'highlight.js/lib/languages/go'
import ini from 'highlight.js/lib/languages/ini'
import java from 'highlight.js/lib/languages/java'
import javascript from 'highlight.js/lib/languages/javascript'
import json from 'highlight.js/lib/languages/json'
import markdown from 'highlight.js/lib/languages/markdown'
import plaintext from 'highlight.js/lib/languages/plaintext'
import python from 'highlight.js/lib/languages/python'
import rust from 'highlight.js/lib/languages/rust'
import sql from 'highlight.js/lib/languages/sql'
import typescript from 'highlight.js/lib/languages/typescript'
import xml from 'highlight.js/lib/languages/xml'
import yaml from 'highlight.js/lib/languages/yaml'

/** 已注册的语言子集（覆盖界面与测试常见代码块：python / js / ts / bash / json / sql / yaml / markdown 等） */
export const HIGHLIGHT_LANGUAGES = [
  'bash',
  'css',
  'dockerfile',
  'go',
  'ini',
  'java',
  'javascript',
  'json',
  'markdown',
  'plaintext',
  'python',
  'rust',
  'sql',
  'typescript',
  'xml',
  'yaml',
] as const

hljs.registerLanguage('bash', bash)
hljs.registerLanguage('css', css)
hljs.registerLanguage('dockerfile', dockerfile)
hljs.registerLanguage('go', go)
hljs.registerLanguage('ini', ini)
hljs.registerLanguage('java', java)
hljs.registerLanguage('javascript', javascript)
hljs.registerLanguage('json', json)
hljs.registerLanguage('markdown', markdown)
hljs.registerLanguage('plaintext', plaintext)
hljs.registerLanguage('python', python)
hljs.registerLanguage('rust', rust)
hljs.registerLanguage('sql', sql)
hljs.registerLanguage('typescript', typescript)
hljs.registerLanguage('xml', xml)
hljs.registerLanguage('yaml', yaml)

/** 已注册语言（含别名，如 js / ts / py / sh / yml）才返回 true */
export function hasHighlightLanguage(lang: string): boolean {
  return Boolean(lang && hljs.getLanguage(lang))
}

/** 同步高亮：未知语言或高亮异常时返回 null，由调用方回退转义文本 */
export function highlightWithHljs(code: string, lang: string): string | null {
  if (!hasHighlightLanguage(lang)) return null
  try {
    return hljs.highlight(code, { language: lang, ignoreIllegals: true }).value
  } catch {
    return null
  }
}
