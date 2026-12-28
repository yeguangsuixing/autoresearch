import type { ProjectContract } from '../api/types'

/**
 * 训练契约校验规则版本，与后端 `app/services/contract.py` 的 `CONTRACT_VERSION` 保持一致。
 * - 1（旧版静态规则，契约结果无 version 字段）
 * - 2 = 真实执行 orbit_metrics.py 并检查训练期进度字段
 */
export const CONTRACT_RULE_VERSION = 2

/** 契约结果是否按旧版规则校验（无 version 或版本低于当前规则）；仅用于界面提示，不阻塞既有已通过项目 */
export function isLegacyContract(contract: ProjectContract | null | undefined): boolean {
  if (!contract) return false
  const version = contract.version
  return typeof version !== 'number' || version < CONTRACT_RULE_VERSION
}
