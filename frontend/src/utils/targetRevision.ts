/** 目标修订弹窗回填：合并项目详情与目标详情中的真实字段，不使用写死下标/假默认值 */
export function buildReviseProject(goal: any, projectDetail: any): any {
  if (!goal) return null
  const p = projectDetail || {}
  return {
    id: goal.project_id,
    name: p.name || goal.project_name,
    domain: p.domain ?? goal.domain,
    metric_names: (Array.isArray(p.metric_names) && p.metric_names.length ? p.metric_names : goal.metric_names) || [],
    metric_keys: p.metric_keys ?? goal.project_metric_keys ?? [],
    metric_defs: p.metric_defs ?? goal.metric_defs,
    tests: p.tests ?? goal.project_tests ?? goal.tests,
    task_type: p.task_type ?? goal.task_type,
    task_type_label: p.task_type_label ?? goal.task_type_label,
    test_kind_options: p.test_kind_options ?? goal.test_kind_options,
    resource_options: p.resource_options ?? null,
    env_id: p.env_id ?? null,
    env: p.env ?? null,
  }
}

/** 目标修订回填已有 conditions 与 concurrency（CPU 并发 / GPU 槽位数量） */
export function buildRevisePrevious(goal: any): any {
  if (!goal) return null
  return {
    id: goal.id,
    name: goal.name,
    target: goal.target,
    tests: goal.tests,
    slots: goal.slots,
  gpus_per_experiment: (goal as any).gpus_per_experiment ?? 1,
    n: goal.n,
    concurrency: goal.concurrency ?? goal.n ?? null,
    conditions: Array.isArray(goal.conditions) ? goal.conditions : [],
    execution_mode: (goal as any).execution_mode ?? null,
    continue_optimizing: (goal as any).continue_optimizing === true,
  }
}
