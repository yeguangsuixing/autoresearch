import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

vi.mock('../src/api/client', () => ({
  getApiBase: () => '',
  getToken: vi.fn(() => 'tok'),
}))

import { getToken } from '../src/api/client'
import { installClientErrorReporting, resetClientErrorDedupe } from '../src/utils/clientErrors'

let installed = false

function emitError(message: string) {
  window.dispatchEvent(new ErrorEvent('error', { message, error: new Error(message) }))
}

function emitRejection(reason: any) {
  const ev: any = new Event('unhandledrejection')
  ev.reason = reason
  window.dispatchEvent(ev)
}

describe('clientErrors 全局错误上报', () => {
  let fetchMock: ReturnType<typeof vi.fn>

  beforeEach(() => {
    resetClientErrorDedupe()
    fetchMock = vi.fn(() => Promise.resolve({ ok: true }))
    vi.stubGlobal('fetch', fetchMock)
    if (!installed) {
      installClientErrorReporting()
      installed = true
    }
  })

  afterEach(() => {
    vi.mocked(getToken).mockReturnValue('tok')
  })

  it('未捕获错误上报，并在去重窗口内忽略重复', () => {
    emitError('TypeError: boom')
    expect(fetchMock).toHaveBeenCalledTimes(1)
    const [url, init] = fetchMock.mock.calls[0]
    expect(url).toBe('/api/v1/client-errors')
    const body = JSON.parse(init.body)
    expect(body.message).toBe('TypeError: boom')
    expect(body.source).toBe('error')
    expect(body.path).toBe('/')
    expect(init.headers.Authorization).toBe('Bearer tok')
    emitError('TypeError: boom')
    expect(fetchMock).toHaveBeenCalledTimes(1)
    emitError('ReferenceError: other')
    expect(fetchMock).toHaveBeenCalledTimes(2)
  })

  it('未处理 Promise 拒绝也会上报', () => {
    emitRejection(new Error('rejected!'))
    expect(fetchMock).toHaveBeenCalledTimes(1)
    const body = JSON.parse(fetchMock.mock.calls[0][1].body)
    expect(body.message).toBe('Error: rejected!')
    expect(body.source).toBe('unhandledrejection')
  })

  it('未登录不上报', () => {
    vi.mocked(getToken).mockReturnValue('')
    emitError('TypeError: no token')
    expect(fetchMock).not.toHaveBeenCalled()
  })
})
