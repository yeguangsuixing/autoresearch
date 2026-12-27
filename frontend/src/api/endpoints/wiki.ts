import type { WikiDoc, WikiSearchResponse, WikiSectionsResponse } from '../types'
import { api } from '../core'

/* ---------- Wiki 本地检索 API ---------- */

export interface WikiSearchOptions {
  limit?: number
  section?: string
}

/** GET /api/v1/wiki/search?q=<词>&limit=10&section=<可选> */
export function searchWiki(q: string, opts?: WikiSearchOptions): Promise<WikiSearchResponse> {
  const params = new URLSearchParams()
  params.set('q', q)
  if (opts?.limit !== undefined) params.set('limit', String(opts.limit))
  if (opts?.section) params.set('section', opts.section)
  return api.get<WikiSearchResponse>(`/wiki/search?${params.toString()}`)
}

/** GET /api/v1/wiki/sections */
export function getWikiSections(): Promise<WikiSectionsResponse> {
  return api.get<WikiSectionsResponse>('/wiki/sections')
}

/** GET /api/v1/wiki/docs/{doc_id} */
export function getWikiDoc(docId: string | number): Promise<WikiDoc> {
  return api.get<WikiDoc>(`/wiki/docs/${encodeURIComponent(String(docId))}`)
}
