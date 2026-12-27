import type { User } from '../api/types'

export interface NavItem {
  key: string
  icon: string
  label: string
}

const opsItem: NavItem = { key: 'ops', icon: '🛠', label: '运维平台' }
const qualityItem: NavItem = { key: 'quality', icon: '◉', label: '质量观测' }
const evolutionItem: NavItem = { key: 'evolution', icon: '♻', label: '自进化提案' }
const wikiItem: NavItem = { key: 'wiki', icon: '📖', label: '接入文档' }
const adminItem: NavItem = { key: 'admin', icon: '◎', label: '账号管理' }

/** 侧边导航菜单：按登录用户角色（平台管理员 / 企业管理员 / 普通成员）生成 */
export function buildNavMenu(user: Pick<User, 'is_platform_admin' | 'is_admin'> | null | undefined): NavItem[] {
  if (!user) return []
  if (user.is_platform_admin) return [opsItem, qualityItem, evolutionItem, wikiItem, adminItem]
  const items: NavItem[] = [
    { key: 'overview', icon: '▦', label: '全局总览' },
    { key: 'projects', icon: '▤', label: '项目中心' },
    { key: 'environments', icon: '⚙', label: '运行环境' },
    { key: 'evals', icon: '🧪', label: '评测集与基准' },
    { key: 'research', icon: '◈', label: '研究详情' },
    { key: 'storage', icon: '◫', label: '存储管理' },
    wikiItem,
  ]
  if (user.is_admin) items.push(opsItem, qualityItem, evolutionItem, adminItem)
  return items
}

/** 当前路由路径对应的高亮菜单 key */
export function activeMenuForPath(path: string): string {
  if (path.startsWith('/projects') || path.startsWith('/chat')) return 'projects'
  if (path.startsWith('/goals')) return 'research'
  if (path.startsWith('/experiments')) return 'research'
  if (path === '/environments') return 'environments'
  if (path.startsWith('/evals')) return 'evals'
  if (path === '/storage') return 'storage'
  if (path.startsWith('/ops')) return 'ops'
  if (path.startsWith('/quality')) return 'quality'
  if (path.startsWith('/evolution')) return 'evolution'
  if (path === '/wiki') return 'wiki'
  if (path === '/admin') return 'admin'
  if (path === '/') return 'overview'
  return ''
}
