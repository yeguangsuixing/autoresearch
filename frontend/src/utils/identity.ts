import type { DemoAccount } from '../api/types'

type CurrentUser = {
  id: number
  name: string
  email?: string
  role?: string
  firm_id?: number | null
  firm_name?: string
} | null | undefined

/**
 * 顶栏「演示身份」下拉的选项来源。
 *
 * 后端 `/auth/demo-accounts` 只在演示模式（seed_demo）下返回白名单账号；
 * 未开启时返回空数组，el-select 找不到匹配 option 会把用户 id 直接当标签显示（例如 "1"）。
 * 这里兜底成当前登录人，保证任何部署下都显示可读名称。
 */
export function identityAccounts(accounts: DemoAccount[], user: CurrentUser): DemoAccount[] {
  if (accounts.length) return accounts
  if (!user) return []
  return [{
    id: user.id,
    name: user.name,
    email: user.email || '',
    role: user.role || '',
    firm_id: user.firm_id ?? null,
    firm_name: user.firm_name || '当前账号',
    role_name: '',
    demo_password: '',
  }]
}
