/** 草稿 / 项目运行环境下拉选择辅助函数 */

export interface EnvOptionLike {
  id: number
  name: string
  username?: string
  host?: string
}

/** 绑定 id → select 绑定值（空串表示未绑定 / 与运行环境相同） */
export function envSelectValue(envId: number | null | undefined): string {
  if (envId === null || envId === undefined) return ''
  return String(envId)
}

/** select 变更值 → env_id（空串或非法值返回 null） */
export function parseEnvSelectValue(value: string | number | null | undefined): number | null {
  if (value === null || value === undefined) return null
  const text = String(value).trim()
  if (!text) return null
  const n = Number(text)
  return Number.isInteger(n) && n > 0 ? n : null
}

/** 下拉选项文案：{{name}}（{{username}}@{{host}}） */
export function envOptionLabel(env: EnvOptionLike): string {
  const who = [env.username, env.host].filter(Boolean).join('@')
  return who ? `${env.name}（${who}）` : env.name
}
