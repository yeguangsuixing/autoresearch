import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest'
import {
  ApiError,
  releaseUploadBlobUrl,
  resolveUploadBlobUrl,
  stopExperimentAgent,
  uploadChatFile,
} from '../src/api/client'

/**
 * 真实 api/client 层的契约测试（不 mock client 模块）：
 * - 上传 multipart：POST /api/v1/uploads + Authorization 头 + FormData 字段 file；错误 detail 透传
 * - 鉴权取图：后端 get_current_user 只认 Bearer 头（不支持 ?token=），所以用 fetch(blob) + object URL；
 *   引用释放（releaseUploadBlobUrl）归零时 revoke。
 * - 停止接口的 URL 与请求方法。
 */

function jsonResponse(status: number, data: any): any {
  return {
    ok: status >= 200 && status < 300,
    status,
    statusText: status >= 200 && status < 300 ? 'OK' : 'Error',
    headers: { get: (k: string) => (String(k).toLowerCase() === 'content-type' ? 'application/json' : null) },
    json: async () => data,
    text: async () => JSON.stringify(data),
    blob: async () => new Blob(['x'], { type: 'application/octet-stream' }),
  }
}

function lastFetchCall(): { url: string; init: any } {
  const fetchMock = vi.mocked(fetch as any)
  const call = fetchMock.mock.calls[fetchMock.mock.calls.length - 1]
  return { url: String(call[0]), init: call[1] || {} }
}

beforeAll(() => {
  if (!(URL as any).createObjectURL) (URL as any).createObjectURL = vi.fn(() => 'blob:mock')
  if (!(URL as any).revokeObjectURL) (URL as any).revokeObjectURL = vi.fn()
})

beforeEach(() => {
  vi.stubGlobal('fetch', vi.fn())
  localStorage.setItem('orbit_token', 'test-token')
  vi.mocked(URL.createObjectURL as any).mockClear?.()
  vi.mocked(URL.revokeObjectURL as any).mockClear?.()
})

afterEach(() => {
  vi.unstubAllGlobals()
  localStorage.clear()
  delete (window as any).__ORBIT_API_BASE__
})

describe('对话附件客户端（真实 api/client）', () => {
  it('uploadChatFile：multipart POST /api/v1/uploads，带 Authorization 头，字段名 file，返回附件描述', async () => {
    const dto = { id: 7, filename: 'a.png', mime: 'image/png', size: 3, url: '/api/v1/uploads/7', kind: 'image' }
    vi.mocked(fetch as any).mockResolvedValue(jsonResponse(201, dto))
    const file = new File(['abc'], 'a.png', { type: 'image/png' })

    const att = await uploadChatFile(file)
    expect(att).toEqual(dto)
    const { url, init } = lastFetchCall()
    expect(url).toBe('/api/v1/uploads')
    expect(init.method).toBe('POST')
    expect(init.headers.Authorization).toBe('Bearer test-token')
    // multipart：不能手动设 Content-Type（交给浏览器带 boundary）
    expect(init.headers['Content-Type']).toBeUndefined()
    expect(init.body).toBeInstanceOf(FormData)
    const sent = (init.body as FormData).get('file') as File
    expect(sent).toBeTruthy()
    expect(sent.name).toBe('a.png')
  })

  it('uploadChatFile：桌面端注入 window.__ORBIT_API_BASE__ 时请求该 base 下的 /api/v1/uploads（Authorization + multipart 保持不变）', async () => {
    const dto = { id: 8, filename: 'b.png', mime: 'image/png', size: 3, url: '/api/v1/uploads/8', kind: 'image' }
    vi.mocked(fetch as any).mockResolvedValue(jsonResponse(201, dto))
    ;(window as any).__ORBIT_API_BASE__ = 'https://example.test'
    const file = new File(['abc'], 'b.png', { type: 'image/png' })

    const att = await uploadChatFile(file)
    expect(att).toEqual(dto)
    const { url, init } = lastFetchCall()
    expect(url).toBe('https://example.test/api/v1/uploads')
    expect(init.method).toBe('POST')
    expect(init.headers.Authorization).toBe('Bearer test-token')
    expect(init.headers['Content-Type']).toBeUndefined()
    expect(init.body).toBeInstanceOf(FormData)
    expect((init.body as FormData).get('file')).toBeTruthy()

    // base 末尾多余的 / 会被裁掉，不产生双斜杠
    ;(window as any).__ORBIT_API_BASE__ = 'https://example.test/'
    await uploadChatFile(file)
    expect(lastFetchCall().url).toBe('https://example.test/api/v1/uploads')
  })

  it('uploadChatFile：401 时清空 token 并派发 orbit:unauthorized 事件后抛出 ApiError', async () => {
    vi.mocked(fetch as any).mockResolvedValue(jsonResponse(401, { detail: '未登录或令牌缺失' }))
    const onUnauthorized = vi.fn()
    window.addEventListener('orbit:unauthorized', onUnauthorized)
    await expect(uploadChatFile(new File(['x'], 'a.png', { type: 'image/png' }))).rejects.toMatchObject({
      status: 401,
      detail: '未登录或令牌缺失',
    })
    expect(onUnauthorized).toHaveBeenCalledTimes(1)
    expect(localStorage.getItem('orbit_token')).toBeNull()
    window.removeEventListener('orbit:unauthorized', onUnauthorized)
  })

  it('uploadChatFile：415 / 413 时抛出带后端 detail 的 ApiError', async () => {
    vi.mocked(fetch as any).mockResolvedValue(jsonResponse(415, { detail: '不支持的文件类型：仅支持图片与文本文件' }))
    await expect(uploadChatFile(new File(['x'], 'a.exe'))).rejects.toMatchObject({
      status: 415,
      detail: '不支持的文件类型：仅支持图片与文本文件',
    })

    vi.mocked(fetch as any).mockResolvedValue(jsonResponse(413, { detail: '文件过大：单个附件不能超过 10 MB' }))
    let caught: any = null
    try {
      await uploadChatFile(new File(['x'], 'big.png'))
    } catch (e) {
      caught = e
    }
    expect(caught).toBeInstanceOf(ApiError)
    expect(caught.status).toBe(413)
    expect(caught.detail).toBe('文件过大：单个附件不能超过 10 MB')
  })

  it('resolveUploadBlobUrl：带 Bearer 头 fetch 附件流并生成 object URL（不使用 ?token= query）；引用归零时 revoke', async () => {
    vi.mocked(fetch as any).mockResolvedValue({ ...jsonResponse(200, {}), blob: async () => new Blob(['img'], { type: 'image/png' }) })
    vi.mocked(URL.createObjectURL as any).mockReturnValue('blob:upload-5')

    const u = await resolveUploadBlobUrl({ id: 5, url: '/api/v1/uploads/5', filename: 'shot.png', mime: 'image/png', size: 3, kind: 'image' })
    expect(u).toBe('blob:upload-5')
    const { url, init } = lastFetchCall()
    expect(url).toBe('/api/v1/uploads/5')
    expect(url).not.toContain('token=')
    expect(init.headers.Authorization).toBe('Bearer test-token')

    // 再取一次命中缓存，不重复请求
    const again = await resolveUploadBlobUrl(5)
    expect(again).toBe('blob:upload-5')
    expect(fetch).toHaveBeenCalledTimes(1)

    // 第一次 release 仍被其它引用持有 → 不 revoke
    releaseUploadBlobUrl(5)
    await Promise.resolve()
    expect(URL.revokeObjectURL).not.toHaveBeenCalled()

    // 引用归零 → revokeObjectURL
    releaseUploadBlobUrl({ id: 5, url: '/api/v1/uploads/5', filename: 'shot.png', mime: 'image/png', size: 3, kind: 'image' })
    await Promise.resolve()
    await Promise.resolve()
    expect(URL.revokeObjectURL).toHaveBeenCalledWith('blob:upload-5')
  })

  it('resolveUploadBlobUrl：401 时清空 token 并派发 unauthorized 事件后拒绝', async () => {
    vi.mocked(fetch as any).mockResolvedValue(jsonResponse(401, { detail: '未登录或令牌缺失' }))
    const onUnauthorized = vi.fn()
    window.addEventListener('orbit:unauthorized', onUnauthorized)
    await expect(resolveUploadBlobUrl(9)).rejects.toMatchObject({ status: 401 })
    expect(onUnauthorized).toHaveBeenCalledTimes(1)
    expect(localStorage.getItem('orbit_token')).toBeNull()
    window.removeEventListener('orbit:unauthorized', onUnauthorized)
  })
})

describe('停止接口 URL（真实 api/client）', () => {
  it('stopExperimentAgent：POST /api/v1/experiments/{id}/agent-stop，带默认停止原因字段', async () => {
    vi.mocked(fetch as any).mockResolvedValue(jsonResponse(200, { ok: true, active: true, stopping: true }))
    const res = await stopExperimentAgent(123)
    expect(res).toMatchObject({ ok: true, active: true, stopping: true })
    const { url, init } = lastFetchCall()
    expect(url).toBe('/api/v1/experiments/123/agent-stop')
    expect(init.method).toBe('POST')
    expect(init.headers.Authorization).toBe('Bearer test-token')
    expect(JSON.parse(init.body)).toEqual({ reason_code: 'other', reason_label: '用户主动停止', note: '' })
  })
})
