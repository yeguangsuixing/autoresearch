/* ---------- Wiki 本地检索（GET /api/v1/wiki/*） ---------- */

/** GET /api/v1/wiki/search 的单条检索结果 */
export interface WikiSearchResult {
  id: string | number
  title: string
  /** 章节 id（与页面上 `<section id="...">` 一致，如 webhook / database） */
  section: string
  /** 锚点（不带 `#` 前缀）：章节 id 或小标题 slug，前端用 document.getElementById(anchor) 定位 */
  anchor: string
  /** 命中片段（纯文本，前端需转义后再高亮） */
  snippet: string
  score: number
  /** 命中字段：title / body / heading 等，后端决定取值 */
  matched_in: string[]
}

/** GET /api/v1/wiki/search 响应 */
export interface WikiSearchResponse {
  query: string
  total: number
  results: WikiSearchResult[]
}

/** GET /api/v1/wiki/sections 的单个章节 */
export interface WikiSection {
  id: string
  title: string
  summary: string
  doc_count: number
}

/** GET /api/v1/wiki/sections 响应 */
export interface WikiSectionsResponse {
  sections: WikiSection[]
}

/** GET /api/v1/wiki/docs/{doc_id} 响应 */
export interface WikiDoc {
  id: string | number
  title: string
  section: string
  summary: string
  markdown: string
  headings: { level: number; text: string; anchor: string }[]
}
