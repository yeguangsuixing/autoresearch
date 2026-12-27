/** 工具名称与图标：协调者、模型训练专家、执行者 Agent 共用同一套中文名。 */
const TOOL_LABELS: Record<string, string> = {
  // 实验与槽位
  start_experiment: '立即派发实验',
  stop_experiment: '停止实验',
  freeze_slot: '冻结槽位',
  release_slot: '解冻槽位',
  schedule_message: '设置定时消息',
  web_search: '网络搜索',
  web_fetch: '抓取网页',
  list_scheduled_messages: '查看定时消息',
  cancel_scheduled_message: '取消定时消息',
  get_experiments: '查询实验',
  get_agent_messages: '查看 Agent 消息',
  send_experiment_message: '给执行者发消息',
  get_experiment_messages: '查看执行者消息记录',
  message_coordinator: '给协调者发消息',
  // 执行者监督（训练/评估阶段）
  get_training_status: '查询训练状态',
  list_checkpoints: '列出 checkpoint',
  run_eval: '评估 checkpoint',
  finish_experiment: '收口实验',
  abort_experiment: '终止并放弃实验',
  submit_training: '提交训练',
  abort_preparation: '放弃本次准备',
  // 计划与战略
  read_plan: '读取本目标计划',
  write_plan: '更新研究计划',
  // 待办清单
  add_todo: '添加待办',
  list_todos: '查看待办清单',
  update_todo: '更新待办',
  // 研究假设账本
  add_hypothesis: '登记假设',
  list_hypotheses: '查看假设账本',
  update_hypothesis: '修改假设',
  link_experiment: '关联实验到假设',
  conclude_hypothesis: '裁定假设结论',
  read_strategy: '读取研究战略',
  write_strategy: '写入研究战略',
  // 子 Agent
  spawn_subagent: '派发子 Agent',
  get_subagent: '查看子 Agent',
  list_subagents: '列出子 Agent',
  stop_subagent: '停止子 Agent',
  // 项目与数据
  read_project_config: '读取项目档案',
  update_project_config: '修改项目档案',
  list_data_breeding: '查看数据繁衍',
  start_data_breeding: '启动数据繁衍',
  // 模型训练专家
  list_goals: '列出研究目标',
  get_goal_experiments: '查询目标实验',
  // 文件与命令
  list_files: '列出文件',
  read_file: '读取文件',
  search_files: '搜索文件',
  write_file: '写入文件',
  edit_file: '编辑文件',
  run_bash: '执行命令',
  // 训练契约
  validate_training_contract: '校验训练契约',
  write_training_contract_file: '写入契约文件',
  // 项目筹备对话
  ask_user: '询问用户',
  read_profile: '读取项目档案',
  delete_test_set: '删除测试集',
  read_training_env: '读取运行环境',
  list_training_envs: '列出运行环境',
  bind_training_env: '绑定运行环境',
  configure_training_env: '配置运行环境',
}

export function toolLabel(name?: string | null): string {
  const key = String(name || '')
  return TOOL_LABELS[key] || key || '工具调用'
}

export function toolIcon(name?: string | null): string {
  const key = String(name || '')
  if (key === 'freeze_slot') return '❄'
  if (key === 'release_slot') return '☀'
  if (key === 'stop_experiment') return '⏹'
  if (key === 'send_experiment_message' || key === 'message_coordinator') return '✉'
  if (key === 'get_experiment_messages') return '☰'
  if (key === 'start_experiment' || key === 'start_data_breeding') return '▶'
  if (key === 'list_data_breeding') return '🌱'
  if (key === 'schedule_message' || key === 'list_scheduled_messages') return '⏰'
  if (key === 'cancel_scheduled_message') return '✕'
  if (key === 'validate_training_contract') return '✓'
  if (key === 'ask_user') return '❝'
  if (key === 'web_search') return '🌐'
  if (key === 'web_fetch') return '📄'
  if (key === 'bind_training_env' || key === 'configure_training_env') return '⚙'
  if (key === 'add_hypothesis') return '❓'
  if (key === 'list_hypotheses') return '☰'
  if (key === 'add_todo' || key === 'list_todos' || key === 'update_todo') return '☑'
  if (key === 'link_experiment') return '🔗'
  if (key === 'conclude_hypothesis') return '⚖'
  if (key === 'get_training_status') return '⌕'
  if (key === 'list_checkpoints') return '▤'
  if (key === 'run_eval') return '✓'
  if (key === 'finish_experiment') return '⏹'
  if (key === 'abort_experiment') return '✕'
  if (key === 'submit_training') return '▶'
  if (key === 'abort_preparation') return '✕'
  if (key.startsWith('write_') || key.startsWith('update_') || key === 'edit_file') return '✎'
  if (key.startsWith('read_') || key === 'list_goals') return '☰'
  if (key.startsWith('get_') || key === 'search_files') return '⌕'
  if (key === 'list_files') return '▤'
  if (key === 'run_bash') return '⌘'
  return '⚙'
}
