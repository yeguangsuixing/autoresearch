/** 实验运行模式判定工具：只依据后端返回的 mode 字段，缺失时返回 unknown，不凭缺省断言模拟或真实 */
export type RunMode = 'real' | 'sim' | 'mixed' | 'unknown'

export function resolveRunMode(items: any[] | null | undefined): RunMode {
  let hasReal = false
  let hasSim = false
  for (const x of Array.isArray(items) ? items : []) {
    if (!x) continue
    if (x.mode === 'real') hasReal = true
    else if (x.mode === 'sim') hasSim = true
  }
  if (hasReal && hasSim) return 'mixed'
  if (hasReal) return 'real'
  if (hasSim) return 'sim'
  return 'unknown'
}

export function goalModeNote(mode: RunMode): string {
  switch (mode) {
    case 'real':
      return '此处为远端真实训练结果。'
    case 'sim':
      return '此处为后端模拟结果。'
    case 'mixed':
      return '此处包含真实训练与模拟实验结果，以各实验报告标注为准。'
    default:
      return '实验运行模式以各实验报告标注为准。'
  }
}
