import { flushPromises, mount } from '@vue/test-utils'
import { beforeEach, describe, expect, it, vi } from 'vitest'

vi.mock('../src/api/client', () => ({
  api: { get: vi.fn(), post: vi.fn(), put: vi.fn(), patch: vi.fn(), del: vi.fn() },
  connectEvents: vi.fn(() => () => {}),
  getToken: vi.fn(() => ''),
  setToken: vi.fn(),
}))

import { api } from '../src/api/client'
import WikiView from '../src/views/WikiView.vue'

const mockGet = vi.mocked(api.get)

function webhookStatus(): any {
  return {
    enabled: true,
    min_severity: 'critical',
    url_host: 'hooks.example.com',
    transport: 'https',
    last_sent_at: '2026-12-25 10:05:00',
  }
}

function dbInfo(overrides: Record<string, any> = {}): any {
  return {
    dialect: 'postgresql',
    driver: 'psycopg',
    version: 'PostgreSQL 18.0',
    database: 'orbit',
    ...overrides,
  }
}

function routeGet(handler: (path: string) => Promise<any>) {
  mockGet.mockImplementation(handler as any)
}

function withDb(db: any | (() => Promise<any>)) {
  routeGet((path) => {
    if (path === '/system/database') {
      return typeof db === 'function' ? db() : Promise.resolve(db)
    }
    return Promise.resolve(webhookStatus())
  })
}

async function mountWiki() {
  const wrapper = mount(WikiView)
  await flushPromises()
  return wrapper
}

beforeEach(() => {
  mockGet.mockReset()
})

describe('WikiView 当前数据库卡片', () => {
  it('PostgreSQL 时展示类型、驱动、版本与库名', async () => {
    withDb(dbInfo())

    const wrapper = await mountWiki()

    expect(mockGet).toHaveBeenCalledWith('/system/database')
    expect(wrapper.find('[data-testid="db-status"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="db-dialect"]').text()).toBe('PostgreSQL')
    expect(wrapper.find('[data-testid="db-driver"]').text()).toBe('psycopg')
    expect(wrapper.find('[data-testid="db-version"]').text()).toBe('PostgreSQL 18.0')
    expect(wrapper.find('[data-testid="db-name"]').text()).toBe('orbit')
    expect(wrapper.find('[data-testid="db-sqlite-hint"]').exists()).toBe(false)
    wrapper.unmount()
  })

  it('SQLite 时展示 SQLite 与默认存储提示', async () => {
    withDb(
      dbInfo({
        dialect: 'sqlite',
        driver: 'sqlite3',
        version: 'SQLite 3.45.1',
        database: 'orbit.db',
      }),
    )

    const wrapper = await mountWiki()

    expect(wrapper.find('[data-testid="db-dialect"]').text()).toBe('SQLite')
    expect(wrapper.find('[data-testid="db-driver"]').text()).toBe('sqlite3')
    expect(wrapper.find('[data-testid="db-version"]').text()).toBe('SQLite 3.45.1')
    expect(wrapper.find('[data-testid="db-name"]').text()).toBe('orbit.db')
    const hint = wrapper.find('[data-testid="db-sqlite-hint"]')
    expect(hint.exists()).toBe(true)
    expect(hint.text()).toContain('ORBIT_DATABASE_URL')
    wrapper.unmount()
  })

  it('版本为空时显示「未知」', async () => {
    withDb(dbInfo({ version: null }))

    const wrapper = await mountWiki()

    expect(wrapper.find('[data-testid="db-version"]').text()).toBe('未知')
    wrapper.unmount()
  })

  it('接口失败时显示错误与重试，正文仍然可见', async () => {
    let fail = true
    withDb(() =>
      fail ? Promise.reject(new Error('数据库不可达')) : Promise.resolve(dbInfo()),
    )

    const wrapper = await mountWiki()

    const error = wrapper.find('[data-testid="db-status-error"]')
    expect(error.exists()).toBe(true)
    expect(error.text()).toContain('数据库不可达')
    expect(wrapper.find('[data-testid="db-status-retry"]').exists()).toBe(true)

    // 文档正文与 Webhook 状态不受数据库接口失败影响
    expect(wrapper.find('[data-testid="webhook-enabled"]').text()).toBe('已启用')
    const text = wrapper.text()
    expect(text).toContain('ORBIT_DATABASE_URL')
    expect(text).toContain('python -m scripts.migrate_sqlite_to_pg')
    expect(text).toContain('docker compose -f docker-compose.postgres.yml up -d')

    fail = false
    await wrapper.find('[data-testid="db-status-retry"]').trigger('click')
    await flushPromises()

    expect(wrapper.find('[data-testid="db-status-error"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="db-dialect"]').text()).toBe('PostgreSQL')
    expect(wrapper.find('[data-testid="db-name"]').text()).toBe('orbit')
    wrapper.unmount()
  })
})

describe('WikiView 数据库章节内容', () => {
  it('包含环境变量、迁移、docker compose 与回退说明', async () => {
    withDb(dbInfo())

    const wrapper = await mountWiki()
    const text = wrapper.text()

    expect(text).toContain('数据库（PostgreSQL）')
    expect(text).toContain('ORBIT_DATABASE_URL')
    expect(text).toContain('postgresql+psycopg://orbit:orbit@127.0.0.1:15433/orbit')
    expect(text).toContain('docker-compose.postgres.yml')
    expect(text).toContain('docker compose -f docker-compose.postgres.yml up -d')
    expect(text).toContain('pg_isready')
    expect(text).toContain('python -m scripts.migrate_sqlite_to_pg')
    expect(text).toContain('--dry-run')
    expect(text).toContain('--truncate')
    expect(text).toContain('sqlite:///./orbit.db')
    expect(text).toContain('pg_dump')
    expect(text).toContain('pool_pre_ping')
    expect(text).toContain('自增序列')

    const toc = wrapper.find('nav.wiki-toc a[href="#database"]')
    expect(toc.exists()).toBe(true)
    expect(toc.text()).toContain('数据库')
    wrapper.unmount()
  })
})
