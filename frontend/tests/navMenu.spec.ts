import { describe, expect, it } from 'vitest'
import { activeMenuForPath, buildNavMenu } from '../src/utils/navMenu'

describe('navMenu', () => {
  it('未登录返回空菜单', () => {
    expect(buildNavMenu(null)).toEqual([])
    expect(buildNavMenu(undefined)).toEqual([])
  })

  it('平台管理员只看到平台菜单', () => {
    const keys = buildNavMenu({ is_platform_admin: true, is_admin: true }).map((i) => i.key)
    expect(keys).toEqual(['ops', 'quality', 'evolution', 'wiki', 'admin'])
  })

  it('普通成员看不到运维与管理入口', () => {
    const keys = buildNavMenu({ is_platform_admin: false, is_admin: false }).map((i) => i.key)
    expect(keys).toContain('overview')
    expect(keys).toContain('evals')
    expect(keys).toContain('wiki')
    expect(keys).not.toContain('ops')
    expect(keys).not.toContain('admin')
  })

  it('企业管理员可见运维平台、质量观测、自进化与账号管理', () => {
    const keys = buildNavMenu({ is_platform_admin: false, is_admin: true }).map((i) => i.key)
    expect(keys).toEqual(['overview', 'projects', 'environments', 'evals', 'research', 'storage', 'wiki', 'ops', 'quality', 'evolution', 'admin'])
  })

  it('路由路径映射到高亮菜单', () => {
    expect(activeMenuForPath('/')).toBe('overview')
    expect(activeMenuForPath('/projects/3')).toBe('projects')
    expect(activeMenuForPath('/chat/12')).toBe('projects')
    expect(activeMenuForPath('/goals/5')).toBe('research')
    expect(activeMenuForPath('/goals/5/compare')).toBe('research')
    expect(activeMenuForPath('/environments')).toBe('environments')
    expect(activeMenuForPath('/evals')).toBe('evals')
    expect(activeMenuForPath('/storage')).toBe('storage')
    expect(activeMenuForPath('/ops/usage')).toBe('ops')
    expect(activeMenuForPath('/quality')).toBe('quality')
    expect(activeMenuForPath('/evolution/1')).toBe('evolution')
    expect(activeMenuForPath('/wiki')).toBe('wiki')
    expect(activeMenuForPath('/admin')).toBe('admin')
    expect(activeMenuForPath('/unknown')).toBe('')
  })
})
