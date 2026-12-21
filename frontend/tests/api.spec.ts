import { afterEach, describe, expect, it, vi } from 'vitest'
import { ApiError, api, getToken, request, setToken } from '../src/api/client'

describe('api client', () => {
  afterEach(() => {
    vi.unstubAllGlobals()
    localStorage.clear()
  })

  it('stores token and sends bearer header', async () => {
    setToken('abc')
    expect(getToken()).toBe('abc')
    const fetchMock = vi.fn().mockResolvedValue({
      ok: true,
      headers: { get: () => 'application/json' },
      json: async () => ({ ok: 1 }),
    })
    vi.stubGlobal('fetch', fetchMock)
    const res = await api.get('/healthz')
    expect(res).toEqual({ ok: 1 })
    const [url, init] = fetchMock.mock.calls[0]
    expect(url).toBe('/api/v1/healthz')
    expect(init.headers.Authorization).toBe('Bearer abc')
  })

  it('throws ApiError with backend detail', async () => {
    const fetchMock = vi.fn().mockResolvedValue({
      ok: false,
      status: 409,
      statusText: 'Conflict',
      headers: { get: () => 'application/json' },
      json: async () => ({ detail: 'AGENT_NOT_CONFIGURED: 请先配置' }),
    })
    vi.stubGlobal('fetch', fetchMock)
    await expect(request('POST', '/goals/1/start', {})).rejects.toBeInstanceOf(ApiError)
    try {
      await request('POST', '/goals/1/start', {})
    } catch (e: any) {
      expect(e.status).toBe(409)
      expect(e.message).toContain('AGENT_NOT_CONFIGURED')
    }
  })
})
