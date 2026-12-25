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

function dbInfo(): any {
  return {
    dialect: 'sqlite',
    driver: 'sqlite3',
    version: 'SQLite 3.45.1',
    database: 'orbit.db',
  }
}

async function mountWiki() {
  const wrapper = mount(WikiView)
  await flushPromises()
  return wrapper
}

beforeEach(() => {
  mockGet.mockReset()
  mockGet.mockImplementation(((path: string) => {
    if (path === '/system/database') return Promise.resolve(dbInfo())
    return Promise.resolve(webhookStatus())
  }) as any)
})

describe('WikiView 环境升级章节', () => {
  it('存在 section#upgrade 与目录锚点，且位于数据库章节之后', async () => {
    const wrapper = await mountWiki()

    const section = wrapper.find('section#upgrade')
    expect(section.exists()).toBe(true)
    expect(section.attributes('data-testid')).toBe('wiki-upgrade')
    expect(section.find('h2').text()).toContain('环境升级指南')

    const toc = wrapper.find('nav.wiki-toc a[href="#upgrade"]')
    expect(toc.exists()).toBe(true)
    expect(toc.text()).toContain('环境升级')

    const html = wrapper.html()
    expect(html.indexOf('id="database"')).toBeGreaterThanOrEqual(0)
    expect(html.indexOf('id="database"')).toBeLessThan(html.indexOf('id="upgrade"'))
    wrapper.unmount()
  })

  it('包含升级所需的关键命令与说明', async () => {
    const wrapper = await mountWiki()
    const text = wrapper.find('section#upgrade').text()

    const expected = [
      'git pull --ff-only origin main',
      'backend\\.venv\\Scripts\\python.exe -m pip install -e backend',
      'psycopg[binary]>=3.2',
      'docker compose -f docker-compose.postgres.yml up -d',
      'orbit-postgres',
      'migrate_sqlite_to_pg',
      '--dry-run',
      '--truncate',
      'ORBIT_DATABASE_URL',
      'postgresql+psycopg://orbit:orbit@127.0.0.1:15433/orbit',
      'pg_dump',
      'git rev-parse --short HEAD',
      '/healthz',
      'Remove-Item Env:ORBIT_DATABASE_URL',
    ]
    for (const item of expected) {
      expect(text, `缺少：${item}`).toContain(item)
    }

    // 升级前 / 第 1 步 / 第 2 步 / 第 3 步 A / 第 3 步 B 与回退、检查清单
    expect(text).toContain('升级前')
    expect(text).toContain('第 1 步：拉取代码')
    expect(text).toContain('第 2 步：更新后端依赖')
    expect(text).toContain('第 3 步 A：继续用 SQLite')
    expect(text).toContain('第 3 步 B：切换到 PostgreSQL')
    expect(text).toContain('回退')
    expect(text).toContain('升级后检查清单')
    expect(text).toContain('跨平台注意')
    expect(text).toContain('未读徽标')
    expect(text).toContain('通知 Webhook')
    wrapper.unmount()
  })

  it('提供可复制的代码块', async () => {
    const wrapper = await mountWiki()

    const section = wrapper.find('section#upgrade')
    const copyButtons = section.findAll('[data-testid="doc-copy"]')
    expect(copyButtons.length).toBeGreaterThan(0)
    expect(copyButtons[0].text()).toBe('复制')
    wrapper.unmount()
  })

  it('页面接口全部失败时该章节仍完整可见（不依赖接口）', async () => {
    mockGet.mockRejectedValue(new Error('网络不可达'))

    const wrapper = await mountWiki()

    expect(wrapper.find('[data-testid="webhook-status-error"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="db-status-error"]').exists()).toBe(true)
    const section = wrapper.find('section#upgrade')
    expect(section.exists()).toBe(true)
    const text = section.text()
    expect(text).toContain('环境升级指南')
    expect(text).toContain('git pull --ff-only')
    expect(text).toContain('migrate_sqlite_to_pg')
    expect(section.findAll('[data-testid="doc-copy"]').length).toBeGreaterThan(0)
    wrapper.unmount()
  })
})
