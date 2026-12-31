import { afterEach, describe, expect, it, vi } from 'vitest'
import { ApiError, api, bindDraftBreedEnvs, bindProjectBreedEnvs, bindProjectTestEnv, cancelExperimentAgentMessage, captureRenewedToken, checkProjectTests, exportDraftChat, exportExperimentAgent, exportExperimentReport, exportSubagent, getCoordinatorLlmRequests, getCoordinatorSummary, getDirectorLlmRequests, getDraftLlmRequests, getExperimentAgentLlmRequests, getSubagentLlmRequests, getDirectorSummary, getToken, isPersistentToken, request, requestExperimentAgentCompact, setToken, steerCoordinatorMessage, steerExperimentAgentMessage, streamRequest } from '../src/api/client'

describe('api client', () => {
  afterEach(() => {
    vi.unstubAllGlobals()
    localStorage.clear()
    sessionStorage.clear()
  })

  it('记住登录：勾选存 localStorage，未勾选只存 sessionStorage（关闭浏览器即失效）', () => {
    setToken('remembered-token', { remember: true })
    expect(getToken()).toBe('remembered-token')
    expect(localStorage.getItem('orbit_token')).toBe('remembered-token')
    expect(sessionStorage.getItem('orbit_token_session')).toBeNull()
    expect(isPersistentToken()).toBe(true)

    setToken('session-token', { remember: false })
    expect(getToken()).toBe('session-token')
    expect(localStorage.getItem('orbit_token')).toBeNull()
    expect(sessionStorage.getItem('orbit_token_session')).toBe('session-token')
    expect(isPersistentToken()).toBe(false)

    // 未指定 remember 时沿用持久存储（兼容旧调用）
    setToken('default-token')
    expect(localStorage.getItem('orbit_token')).toBe('default-token')
    expect(sessionStorage.getItem('orbit_token_session')).toBeNull()

    // 清空令牌两种存储都清
    setToken('x', { remember: false })
    setToken('')
    expect(getToken()).toBe('')
    expect(localStorage.getItem('orbit_token')).toBeNull()
    expect(sessionStorage.getItem('orbit_token_session')).toBeNull()
  })

  it('后端返回 401 时清理令牌并广播 orbit:unauthorized（仅一次）', async () => {
    setToken('expired-token', { remember: true })
    const fetchMock = vi.fn().mockResolvedValue({
      ok: false,
      status: 401,
      statusText: 'Unauthorized',
      headers: { get: () => 'application/json' },
      json: async () => ({ detail: 'TOKEN_EXPIRED' }),
    })
    vi.stubGlobal('fetch', fetchMock)
    let unauthorizedCount = 0
    const onUnauthorized = () => { unauthorizedCount += 1 }
    window.addEventListener('orbit:unauthorized', onUnauthorized)
    try {
      await expect(api.get('/healthz')).rejects.toMatchObject({ status: 401 })
      expect(getToken()).toBe('')
      expect(localStorage.getItem('orbit_token')).toBeNull()
      expect(sessionStorage.getItem('orbit_token_session')).toBeNull()
      expect(unauthorizedCount).toBe(1)
    } finally {
      window.removeEventListener('orbit:unauthorized', onUnauthorized)
    }
  })

  // 缺口记录：request 对每个 401 响应都广播一次 orbit:unauthorized，没有并发去重；
  // 三个并发 401 会触发 3 次事件。App.vue 的 onUnauthorized 未做防抖，理论上会重复执行登出。
  // 此处按当前实现断言真实行为（令牌清理与事件次数），待后端/前端补去重后收紧为 toBe(1)。
  it('多个并发请求同时 401 时请求各自失败、令牌被清理，事件按实现逐次广播（无去重）', async () => {
    setToken('expired-token', { remember: true })
    const fetchMock = vi.fn().mockResolvedValue({
      ok: false,
      status: 401,
      statusText: 'Unauthorized',
      headers: { get: () => 'application/json' },
      json: async () => ({ detail: 'TOKEN_EXPIRED' }),
    })
    vi.stubGlobal('fetch', fetchMock)
    let unauthorizedCount = 0
    const onUnauthorized = () => { unauthorizedCount += 1 }
    window.addEventListener('orbit:unauthorized', onUnauthorized)
    try {
      const results = await Promise.allSettled([api.get('/healthz'), api.get('/healthz'), api.get('/healthz')])
      expect(results.every((r) => r.status === 'rejected')).toBe(true)
      expect(getToken()).toBe('')
      expect(unauthorizedCount).toBe(3)
    } finally {
      window.removeEventListener('orbit:unauthorized', onUnauthorized)
    }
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

  it('响应头 X-Access-Token 的续期令牌会替换本地令牌并广播 orbit:token-renewed', async () => {
    const fresh = 'eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxIn0.c2lnbmF0dXJl'
    const old = 'eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxIn0.b2xk'
    setToken(old)
    const events: string[] = []
    const listener = (ev: Event) => events.push((ev as CustomEvent).detail)
    window.addEventListener('orbit:token-renewed', listener)
    const fetchMock = vi.fn().mockResolvedValue({
      ok: true,
      headers: { get: (name: string) => (name.toLowerCase() === 'x-access-token' ? fresh : 'application/json') },
      json: async () => ({ ok: 1 }),
    })
    vi.stubGlobal('fetch', fetchMock)
    await request('GET', '/healthz')
    expect(getToken()).toBe(fresh)
    expect(events).toEqual([fresh])
    // 与当前令牌相同或非 JWT 形态不替换
    setToken(old)
    events.length = 0
    captureRenewedToken({ headers: { get: () => old } } as any)
    captureRenewedToken({ headers: { get: () => 'not-a-jwt' } } as any)
    expect(getToken()).toBe(old)
    expect(events).toEqual([])
    window.removeEventListener('orbit:token-renewed', listener)
  })

  it('会话令牌（未勾选记住登录）滑动续期后仍只保存在 sessionStorage，不升级为持久令牌', async () => {
    const fresh = 'eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxIn0.c2Vzc2lvbg'
    const old = 'eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxIn0.b2xk'
    setToken(old, { remember: false })
    const fetchMock = vi.fn().mockResolvedValue({
      ok: true,
      headers: { get: (name: string) => (name.toLowerCase() === 'x-access-token' ? fresh : 'application/json') },
      json: async () => ({ ok: 1 }),
    })
    vi.stubGlobal('fetch', fetchMock)
    await request('GET', '/healthz')
    expect(getToken()).toBe(fresh)
    expect(localStorage.getItem('orbit_token')).toBeNull()
    expect(sessionStorage.getItem('orbit_token_session')).toBe(fresh)
    expect(isPersistentToken()).toBe(false)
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

  it('parses SSE events from streamRequest across chunks', async () => {
    setToken('tok')
    const enc = new TextEncoder()
    const chunks = [
      'data: {"type":"text","delta":"你"}\n\ndata: {"type":"tool_call","id":"c1","name":"update_profile","arguments":{"名称":"A"}}\n\n',
      'data: {"type":"question","question_id":"q1","question":"任务？","options":[]}\n\ndata: {"type":"done","draft":{"id":1}}\n\n',
    ]
    const body = new ReadableStream({
      start(controller) {
        for (const c of chunks) controller.enqueue(enc.encode(c))
        controller.close()
      },
    })
    const fetchMock = vi.fn().mockResolvedValue({
      ok: true,
      status: 200,
      headers: { get: () => 'text/event-stream' },
      body,
    })
    vi.stubGlobal('fetch', fetchMock)
    const events: any[] = []
    await streamRequest('/projects/chat-drafts/1/messages/stream', { text: 'hi' }, (ev) => events.push(ev))
    expect(events.map((e) => e.type)).toEqual(['text', 'tool_call', 'question', 'done'])
    expect(events[0].delta).toBe('你')
    expect(events[1].arguments).toEqual({ 名称: 'A' })
    const [url, init] = fetchMock.mock.calls[0]
    expect(url).toBe('/api/v1/projects/chat-drafts/1/messages/stream')
    expect(init.method).toBe('POST')
    expect(init.headers.Authorization).toBe('Bearer tok')
    expect(JSON.parse(init.body)).toEqual({ text: 'hi' })
  })

  it('binds project test env and checks project tests', async () => {
    setToken('tok')
    const checkResult = {
      env_id: 2,
      effective_env_id: 2,
      env_name: '测试机',
      is_separate: true,
      available: true,
      message: '2/2 存在',
      items: [
        { name: '基准测试集', path: '/data/test', description: '', exists: true, is_dir: true, error: '' },
        { name: '噪声场景', path: '/data/test_noise', description: '仅用于最终验收', exists: false, is_dir: false, error: '' },
      ],
    }
    const fetchMock = vi.fn().mockImplementation(async (url: string) => ({
      ok: true,
      status: 200,
      headers: { get: () => 'application/json' },
      json: async () => (url.endsWith('/tests/check') ? checkResult : { ok: true, test_env_id: 2 }),
    }))
    vi.stubGlobal('fetch', fetchMock)
    await expect(bindProjectTestEnv(7, 2)).resolves.toEqual({ ok: true, test_env_id: 2 })
    const [bindUrl, bindInit] = fetchMock.mock.calls[0]
    expect(bindUrl).toBe('/api/v1/projects/7/test-env')
    expect(bindInit.method).toBe('PUT')
    expect(JSON.parse(bindInit.body)).toEqual({ env_id: 2 })

    await bindProjectTestEnv(7, null)
    const [unbindUrl, unbindInit] = fetchMock.mock.calls[1]
    expect(unbindUrl).toBe('/api/v1/projects/7/test-env')
    expect(JSON.parse(unbindInit.body)).toEqual({ env_id: null })

    await expect(checkProjectTests(7)).resolves.toEqual(checkResult)
    const [checkUrl, checkInit] = fetchMock.mock.calls[2]
    expect(checkUrl).toBe('/api/v1/projects/7/tests/check')
    expect(checkInit.method).toBe('POST')
  })

  it('binds project / draft breeding envs with env_ids list', async () => {
    setToken('tok')
    const fetchMock = vi.fn().mockImplementation(async (url: string) => ({
      ok: true,
      status: 200,
      headers: { get: () => 'application/json' },
      json: async () =>
        url.includes('/chat-drafts/')
          ? { id: 5, breed_env_ids: [2] }
          : { ok: true, breed_env_ids: [3, 1] },
    }))
    vi.stubGlobal('fetch', fetchMock)
    await expect(bindProjectBreedEnvs(7, [3, 1])).resolves.toEqual({ ok: true, breed_env_ids: [3, 1] })
    const [pUrl, pInit] = fetchMock.mock.calls[0]
    expect(pUrl).toBe('/api/v1/projects/7/breeding-envs')
    expect(pInit.method).toBe('PUT')
    expect(JSON.parse(pInit.body)).toEqual({ env_ids: [3, 1] })

    await expect(bindDraftBreedEnvs(5, [])).resolves.toEqual({ id: 5, breed_env_ids: [2] })
    const [dUrl, dInit] = fetchMock.mock.calls[1]
    expect(dUrl).toBe('/api/v1/projects/chat-drafts/5/breeding-envs')
    expect(dInit.method).toBe('PUT')
    expect(JSON.parse(dInit.body)).toEqual({ env_ids: [] })
  })

  it('exportExperimentAgent requests GET agent-export with encoded format', async () => {
    setToken('tok')
    const exportResult = { filename: 'experiment-123-agent-export.md', content: '# 执行者 Agent' }
    const fetchMock = vi.fn().mockResolvedValue({
      ok: true,
      status: 200,
      headers: { get: () => 'application/json' },
      json: async () => exportResult,
    })
    vi.stubGlobal('fetch', fetchMock)

    await expect(exportExperimentAgent(123)).resolves.toEqual(exportResult)
    const [url, init] = fetchMock.mock.calls[0]
    expect(url).toBe('/api/v1/experiments/123/agent-export?format=markdown')
    expect(init.method).toBe('GET')
    expect(init.headers.Authorization).toBe('Bearer tok')

    await exportExperimentAgent(456, 'json v2')
    const [url2] = fetchMock.mock.calls[1]
    expect(url2).toBe('/api/v1/experiments/456/agent-export?format=json%20v2')
  })

  it('exportExperimentReport requests GET report export with default and encoded format', async () => {
    setToken('tok')
    const exportResult = { filename: 'experiment-123-report.md', content: '# 实验报告', format: 'markdown', section_count: 4 }
    const fetchMock = vi.fn().mockResolvedValue({
      ok: true,
      status: 200,
      headers: { get: () => 'application/json' },
      json: async () => exportResult,
    })
    vi.stubGlobal('fetch', fetchMock)

    await expect(exportExperimentReport(123)).resolves.toEqual(exportResult)
    const [url, init] = fetchMock.mock.calls[0]
    expect(url).toBe('/api/v1/experiments/123/report/export?format=markdown')
    expect(init.method).toBe('GET')
    expect(init.headers.Authorization).toBe('Bearer tok')

    await exportExperimentReport(456, 'json v2')
    const [url2, init2] = fetchMock.mock.calls[1]
    expect(url2).toBe('/api/v1/experiments/456/report/export?format=json%20v2')
    expect(init2.method).toBe('GET')
  })

  it('exportSubagent requests GET subagent export with default and encoded format', async () => {
    setToken('tok')
    const exportResult = { filename: 'subagent-9-export.md', content: '# 子 Agent', format: 'markdown', message_count: 3 }
    const fetchMock = vi.fn().mockResolvedValue({
      ok: true,
      status: 200,
      headers: { get: () => 'application/json' },
      json: async () => exportResult,
    })
    vi.stubGlobal('fetch', fetchMock)

    await expect(exportSubagent(4, 9)).resolves.toEqual(exportResult)
    const [url, init] = fetchMock.mock.calls[0]
    expect(url).toBe('/api/v1/goals/4/subagents/9/export?format=markdown')
    expect(init.method).toBe('GET')
    expect(init.headers.Authorization).toBe('Bearer tok')

    await exportSubagent(4, 9, 'json v2')
    const [url2, init2] = fetchMock.mock.calls[1]
    expect(url2).toBe('/api/v1/goals/4/subagents/9/export?format=json%20v2')
    expect(init2.method).toBe('GET')
  })

  it('exportDraftChat requests GET chat-draft export with default and encoded format', async () => {
    setToken('tok')
    const exportResult = { filename: 'draft-7-chat.md', content: '# 草稿对话', format: 'markdown', message_count: 4 }
    const fetchMock = vi.fn().mockResolvedValue({
      ok: true,
      status: 200,
      headers: { get: () => 'application/json' },
      json: async () => exportResult,
    })
    vi.stubGlobal('fetch', fetchMock)

    await expect(exportDraftChat(7)).resolves.toEqual(exportResult)
    const [url, init] = fetchMock.mock.calls[0]
    expect(url).toBe('/api/v1/projects/chat-drafts/7/export?format=markdown')
    expect(init.method).toBe('GET')
    expect(init.headers.Authorization).toBe('Bearer tok')

    await exportDraftChat(8, 'json v2')
    const [url2, init2] = fetchMock.mock.calls[1]
    expect(url2).toBe('/api/v1/projects/chat-drafts/8/export?format=json%20v2')
    expect(init2.method).toBe('GET')
  })

  it('cancelExperimentAgentMessage posts to agent-messages seq cancel endpoint', async () => {
    setToken('tok')
    const cancelResult = { ok: true, seq: 7, status: 'cancelled' }
    const fetchMock = vi.fn().mockResolvedValue({
      ok: true,
      status: 200,
      headers: { get: () => 'application/json' },
      json: async () => cancelResult,
    })
    vi.stubGlobal('fetch', fetchMock)

    await expect(cancelExperimentAgentMessage(123, 7)).resolves.toEqual(cancelResult)
    const [url, init] = fetchMock.mock.calls[0]
    expect(url).toBe('/api/v1/experiments/123/agent-messages/7/cancel')
    expect(init.method).toBe('POST')
    expect(init.headers.Authorization).toBe('Bearer tok')
    expect(JSON.parse(init.body)).toEqual({})

    // 失败时透传后端 detail
    const conflictMock = vi.fn().mockResolvedValue({
      ok: false,
      status: 409,
      statusText: 'Conflict',
      headers: { get: () => 'application/json' },
      json: async () => ({ detail: '消息已发送，无法撤回' }),
    })
    vi.stubGlobal('fetch', conflictMock)
    await expect(cancelExperimentAgentMessage(123, 8)).rejects.toMatchObject({
      status: 409,
      detail: '消息已发送，无法撤回',
    })
    const [url2, init2] = conflictMock.mock.calls[0]
    expect(url2).toBe('/api/v1/experiments/123/agent-messages/8/cancel')
    expect(init2.method).toBe('POST')
  })

  it('steerCoordinatorMessage posts to coordinator/messages/steer（带可选 session_id query）', async () => {
    setToken('tok')
    const steerResult = { ok: true, steered: true, active: true, message_id: 77, session_id: 3, queued: true }
    const fetchMock = vi.fn().mockResolvedValue({
      ok: true,
      status: 200,
      headers: { get: () => 'application/json' },
      json: async () => steerResult,
    })
    vi.stubGlobal('fetch', fetchMock)

    await expect(steerCoordinatorMessage(4, 3, { text: '改为降低学习率', attachments: [4, 5] })).resolves.toEqual(steerResult)
    const [url, init] = fetchMock.mock.calls[0]
    expect(url).toBe('/api/v1/goals/4/coordinator/messages/steer?session_id=3')
    expect(init.method).toBe('POST')
    expect(JSON.parse(init.body)).toEqual({ text: '改为降低学习率', attachments: [4, 5] })

    // 默认会话无已知 id（null/0）：省略 session_id
    vi.clearAllMocks()
    await expect(steerCoordinatorMessage(4, null, { text: '仅附件', attachments: [9] })).resolves.toEqual(steerResult)
    const [url2, init2] = fetchMock.mock.calls[0]
    expect(url2).toBe('/api/v1/goals/4/coordinator/messages/steer')
    expect(init2.method).toBe('POST')
    expect(JSON.parse(init2.body)).toEqual({ text: '仅附件', attachments: [9] })

    // 协调者未在运行：409 透传后端 detail
    const conflictMock = vi.fn().mockResolvedValue({
      ok: false,
      status: 409,
      statusText: 'Conflict',
      headers: { get: () => 'application/json' },
      json: async () => ({ detail: '协调者当前未在运行，无法插队发送' }),
    })
    vi.stubGlobal('fetch', conflictMock)
    await expect(steerCoordinatorMessage(4, 1, { text: '插队' })).rejects.toMatchObject({
      status: 409,
      detail: '协调者当前未在运行，无法插队发送',
    })
  })

  it('steerExperimentAgentMessage posts to agent-messages steer endpoint', async () => {
    setToken('tok')
    const steerResult = { ok: true, steered: true, seq: 13 }
    const fetchMock = vi.fn().mockResolvedValue({
      ok: true,
      status: 200,
      headers: { get: () => 'application/json' },
      json: async () => steerResult,
    })
    vi.stubGlobal('fetch', fetchMock)

    await expect(steerExperimentAgentMessage(123, { text: '改为降低学习率', attachments: [4, 5] })).resolves.toEqual(steerResult)
    const [url, init] = fetchMock.mock.calls[0]
    expect(url).toBe('/api/v1/experiments/123/agent-messages/steer')
    expect(init.method).toBe('POST')
    expect(init.headers.Authorization).toBe('Bearer tok')
    expect(JSON.parse(init.body)).toEqual({ text: '改为降低学习率', attachments: [4, 5] })

    // 会话未运行：409 透传后端 detail
    const conflictMock = vi.fn().mockResolvedValue({
      ok: false,
      status: 409,
      statusText: 'Conflict',
      headers: { get: () => 'application/json' },
      json: async () => ({ detail: '执行者 Agent 当前未在运行，无法插队发送' }),
    })
    vi.stubGlobal('fetch', conflictMock)
    await expect(steerExperimentAgentMessage(123, { text: '插队' })).rejects.toMatchObject({
      status: 409,
      detail: '执行者 Agent 当前未在运行，无法插队发送',
    })
    const [url2, init2] = conflictMock.mock.calls[0]
    expect(url2).toBe('/api/v1/experiments/123/agent-messages/steer')
    expect(init2.method).toBe('POST')
  })

  it('requestExperimentAgentCompact posts to agent-compact endpoint', async () => {
    setToken('tok')
    const compactResult = { ok: true, queued: true, seq: 9 }
    const fetchMock = vi.fn().mockResolvedValue({
      ok: true,
      status: 200,
      headers: { get: () => 'application/json' },
      json: async () => compactResult,
    })
    vi.stubGlobal('fetch', fetchMock)

    await expect(requestExperimentAgentCompact(123)).resolves.toEqual(compactResult)
    const [url, init] = fetchMock.mock.calls[0]
    expect(url).toBe('/api/v1/experiments/123/agent-compact')
    expect(init.method).toBe('POST')
    expect(init.headers.Authorization).toBe('Bearer tok')
    expect(JSON.parse(init.body)).toEqual({})

    // 409 时透传后端 detail
    const conflictMock = vi.fn().mockResolvedValue({
      ok: false,
      status: 409,
      statusText: 'Conflict',
      headers: { get: () => 'application/json' },
      json: async () => ({ detail: 'Agent 未在运行，无法压缩' }),
    })
    vi.stubGlobal('fetch', conflictMock)
    await expect(requestExperimentAgentCompact(456)).rejects.toMatchObject({
      status: 409,
      detail: 'Agent 未在运行，无法压缩',
    })
    const [url2, init2] = conflictMock.mock.calls[0]
    expect(url2).toBe('/api/v1/experiments/456/agent-compact')
    expect(init2.method).toBe('POST')
  })

  it('getCoordinatorSummary / getDirectorSummary request the summary GET endpoints', async () => {
    setToken('tok')
    const summary = {
      has_summary: true,
      summary: '较早对话摘要',
      covered_id: 2,
      model: 'gpt-4o-mini',
      updated_at: '2026-12-23 10:05:00',
      summary_tokens: 120,
    }
    const fetchMock = vi.fn().mockResolvedValue({
      ok: true,
      status: 200,
      headers: { get: () => 'application/json' },
      json: async () => summary,
    })
    vi.stubGlobal('fetch', fetchMock)

    await expect(getCoordinatorSummary(42)).resolves.toEqual(summary)
    const [url, init] = fetchMock.mock.calls[0]
    expect(url).toBe('/api/v1/goals/42/coordinator/summary')
    expect(init.method).toBe('GET')
    expect(init.headers.Authorization).toBe('Bearer tok')

    await expect(getDirectorSummary(7)).resolves.toEqual(summary)
    const [url2, init2] = fetchMock.mock.calls[1]
    expect(url2).toBe('/api/v1/projects/7/director-chat/summary')
    expect(init2.method).toBe('GET')
    expect(init2.headers.Authorization).toBe('Bearer tok')
  })

  it('streamRequest throws ApiError with backend detail', async () => {
    const fetchMock = vi.fn().mockResolvedValue({
      ok: false,
      status: 409,
      statusText: 'Conflict',
      headers: { get: () => 'application/json' },
      json: async () => ({ detail: 'AGENT_NOT_CONFIGURED: 请填写上下文窗口' }),
    })
    vi.stubGlobal('fetch', fetchMock)
    await expect(streamRequest('/projects/chat-drafts/1/messages/stream', { text: 'hi' }, () => {})).rejects.toBeInstanceOf(ApiError)
  })

  it('getCoordinatorLlmRequests builds messageId / latest / kind query params', async () => {
    setToken('tok')
    const result = { requests: [], active: false }
    const fetchMock = vi.fn().mockResolvedValue({
      ok: true,
      status: 200,
      headers: { get: () => 'application/json' },
      json: async () => result,
    })
    vi.stubGlobal('fetch', fetchMock)

    await expect(getCoordinatorLlmRequests(42, { messageId: 7 })).resolves.toEqual(result)
    const [url1, init1] = fetchMock.mock.calls[0]
    expect(url1).toBe('/api/v1/goals/42/coordinator/llm-requests?message_id=7')
    expect(init1.method).toBe('GET')
    expect(init1.headers.Authorization).toBe('Bearer tok')

    await getCoordinatorLlmRequests(42, { latest: true })
    expect(fetchMock.mock.calls[1][0]).toBe('/api/v1/goals/42/coordinator/llm-requests?latest=1')

    await getCoordinatorLlmRequests(42, { kind: 'coordinator_turn' })
    expect(fetchMock.mock.calls[2][0]).toBe('/api/v1/goals/42/coordinator/llm-requests?kind=coordinator_turn')
  })

  it('getCoordinatorLlmRequests encodes query values and handles combined/default params', async () => {
    const fetchMock = vi.fn().mockResolvedValue({
      ok: true,
      status: 200,
      headers: { get: () => 'application/json' },
      json: async () => ({ requests: [] }),
    })
    vi.stubGlobal('fetch', fetchMock)

    await getCoordinatorLlmRequests(9)
    expect(fetchMock.mock.calls[0][0]).toBe('/api/v1/goals/9/coordinator/llm-requests')

    await getCoordinatorLlmRequests(9, { messageId: 3, latest: true, kind: 'a&b c/d' })
    const url = fetchMock.mock.calls[1][0] as string
    expect(url.startsWith('/api/v1/goals/9/coordinator/llm-requests?')).toBe(true)
    expect(url).toContain('message_id=3')
    expect(url).toContain('latest=1')
    expect(url).toContain('kind=a%26b+c%2Fd')
    expect(url).not.toContain(' ')
  })

  it('getExperimentAgentLlmRequests builds messageId / latest query params', async () => {
    setToken('tok')
    const result = { requests: [], message_id: null, active: false }
    const fetchMock = vi.fn().mockResolvedValue({
      ok: true,
      status: 200,
      headers: { get: () => 'application/json' },
      json: async () => result,
    })
    vi.stubGlobal('fetch', fetchMock)

    await expect(getExperimentAgentLlmRequests(123, { messageId: 7 })).resolves.toEqual(result)
    const [url1, init1] = fetchMock.mock.calls[0]
    expect(url1).toBe('/api/v1/experiments/123/agent-llm-requests?message_id=7')
    expect(init1.method).toBe('GET')
    expect(init1.headers.Authorization).toBe('Bearer tok')

    await getExperimentAgentLlmRequests(123, { latest: true })
    expect(fetchMock.mock.calls[1][0]).toBe('/api/v1/experiments/123/agent-llm-requests?latest=1')
  })

  it('getExperimentAgentLlmRequests handles default params and combined query', async () => {
    const fetchMock = vi.fn().mockResolvedValue({
      ok: true,
      status: 200,
      headers: { get: () => 'application/json' },
      json: async () => ({ requests: [] }),
    })
    vi.stubGlobal('fetch', fetchMock)

    await getExperimentAgentLlmRequests(9)
    expect(fetchMock.mock.calls[0][0]).toBe('/api/v1/experiments/9/agent-llm-requests')

    await getExperimentAgentLlmRequests(9, { messageId: 3, latest: true })
    expect(fetchMock.mock.calls[1][0]).toBe('/api/v1/experiments/9/agent-llm-requests?message_id=3&latest=1')
  })

  it('getSubagentLlmRequests builds messageId / latest / kind query params', async () => {
    setToken('tok')
    const result = { requests: [], message_id: 3, active: false }
    const fetchMock = vi.fn().mockResolvedValue({
      ok: true,
      status: 200,
      headers: { get: () => 'application/json' },
      json: async () => result,
    })
    vi.stubGlobal('fetch', fetchMock)

    await expect(getSubagentLlmRequests(4, 9, { messageId: 3 })).resolves.toEqual(result)
    const [url1, init1] = fetchMock.mock.calls[0]
    expect(url1).toBe('/api/v1/goals/4/subagents/9/llm-requests?message_id=3')
    expect(init1.method).toBe('GET')
    expect(init1.headers.Authorization).toBe('Bearer tok')

    await getSubagentLlmRequests(4, 9, { latest: true })
    expect(fetchMock.mock.calls[1][0]).toBe('/api/v1/goals/4/subagents/9/llm-requests?latest=1')

    await getSubagentLlmRequests(4, 9, { messageId: 6, kind: 'compaction' })
    expect(fetchMock.mock.calls[2][0]).toBe('/api/v1/goals/4/subagents/9/llm-requests?message_id=6&kind=compaction')
  })

  it('getSubagentLlmRequests handles default params and encoded kind', async () => {
    const fetchMock = vi.fn().mockResolvedValue({
      ok: true,
      status: 200,
      headers: { get: () => 'application/json' },
      json: async () => ({ requests: [] }),
    })
    vi.stubGlobal('fetch', fetchMock)

    await getSubagentLlmRequests(4, 9)
    expect(fetchMock.mock.calls[0][0]).toBe('/api/v1/goals/4/subagents/9/llm-requests')

    await getSubagentLlmRequests(4, 9, { latest: true, kind: 'a&b c/d' })
    expect(fetchMock.mock.calls[1][0]).toBe('/api/v1/goals/4/subagents/9/llm-requests?latest=1&kind=a%26b+c%2Fd')
  })

  it('getDraftLlmRequests builds messageId / latest / kind query params', async () => {
    setToken('tok')
    const result = { requests: [], turn_id: null, message_id: 5, active: false }
    const fetchMock = vi.fn().mockResolvedValue({
      ok: true,
      status: 200,
      headers: { get: () => 'application/json' },
      json: async () => result,
    })
    vi.stubGlobal('fetch', fetchMock)

    await expect(getDraftLlmRequests(12, { messageId: 5 })).resolves.toEqual(result)
    const [url1, init1] = fetchMock.mock.calls[0]
    expect(url1).toBe('/api/v1/projects/chat-drafts/12/llm-requests?message_id=5')
    expect(init1.method).toBe('GET')
    expect(init1.headers.Authorization).toBe('Bearer tok')

    await getDraftLlmRequests(12, { latest: true })
    expect(fetchMock.mock.calls[1][0]).toBe('/api/v1/projects/chat-drafts/12/llm-requests?latest=1')

    await getDraftLlmRequests(12, { kind: 'compaction' })
    expect(fetchMock.mock.calls[2][0]).toBe('/api/v1/projects/chat-drafts/12/llm-requests?kind=compaction')
  })

  it('getDraftLlmRequests handles default params and combined encoded query', async () => {
    const fetchMock = vi.fn().mockResolvedValue({
      ok: true,
      status: 200,
      headers: { get: () => 'application/json' },
      json: async () => ({ requests: [] }),
    })
    vi.stubGlobal('fetch', fetchMock)

    await getDraftLlmRequests(9)
    expect(fetchMock.mock.calls[0][0]).toBe('/api/v1/projects/chat-drafts/9/llm-requests')

    await getDraftLlmRequests(9, { messageId: 0, latest: true, kind: 'a&b c/d' })
    const url = fetchMock.mock.calls[1][0] as string
    expect(url.startsWith('/api/v1/projects/chat-drafts/9/llm-requests?')).toBe(true)
    expect(url).toContain('message_id=0')
    expect(url).toContain('latest=1')
    expect(url).toContain('kind=a%26b+c%2Fd')
    expect(url).not.toContain(' ')
  })

  it('getDirectorLlmRequests builds messageId / latest / kind query params', async () => {
    setToken('tok')
    const result = { requests: [], turn_id: null, message_id: null, active: false }
    const fetchMock = vi.fn().mockResolvedValue({
      ok: true,
      status: 200,
      headers: { get: () => 'application/json' },
      json: async () => result,
    })
    vi.stubGlobal('fetch', fetchMock)

    await expect(getDirectorLlmRequests(42, { messageId: 7 })).resolves.toEqual(result)
    const [url1, init1] = fetchMock.mock.calls[0]
    expect(url1).toBe('/api/v1/projects/42/director/llm-requests?message_id=7')
    expect(init1.method).toBe('GET')
    expect(init1.headers.Authorization).toBe('Bearer tok')

    await getDirectorLlmRequests(42, { latest: true })
    expect(fetchMock.mock.calls[1][0]).toBe('/api/v1/projects/42/director/llm-requests?latest=1')

    await getDirectorLlmRequests(42, { kind: 'chat' })
    expect(fetchMock.mock.calls[2][0]).toBe('/api/v1/projects/42/director/llm-requests?kind=chat')
  })

  it('getDirectorLlmRequests handles default params and encodes combined query', async () => {
    const fetchMock = vi.fn().mockResolvedValue({
      ok: true,
      status: 200,
      headers: { get: () => 'application/json' },
      json: async () => ({ requests: [] }),
    })
    vi.stubGlobal('fetch', fetchMock)

    await getDirectorLlmRequests(9)
    expect(fetchMock.mock.calls[0][0]).toBe('/api/v1/projects/9/director/llm-requests')

    await getDirectorLlmRequests(9, { messageId: 3, latest: true, kind: 'a&b c/d' })
    const url = fetchMock.mock.calls[1][0] as string
    expect(url.startsWith('/api/v1/projects/9/director/llm-requests?')).toBe(true)
    expect(url).toContain('message_id=3')
    expect(url).toContain('latest=1')
    expect(url).toContain('kind=a%26b+c%2Fd')
    expect(url).not.toContain(' ')
  })
})
