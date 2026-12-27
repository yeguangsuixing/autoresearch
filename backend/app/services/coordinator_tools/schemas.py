"""协调者工具 JSON Schema 定义、TOOLS 列表与字段表。"""


TEXT = {"type": "string"}
NUMBER = {"type": "integer", "minimum": 1}
NUMBER_FLOAT = {"type": "number", "minimum": 0}
PLAN_IDEA = {
    "type": "object",
    "properties": {
        "title": TEXT, "change": TEXT, "direction": TEXT,
        "hypothesis": {**TEXT, "description": "可选：引用的假设账本 code（如 H2）；留空表示新想法，由协调者用 add_hypothesis 登记到假设账本"},
        "rationale": TEXT, "risk": TEXT,
    },
    "required": ["title", "change"],
    "additionalProperties": False,
}


def _tool(name, description, fields, required=()):
    return {"type": "function", "function": {
        "name": name, "description": description,
        "parameters": {"type": "object", "properties": {"purpose": TEXT, **fields},
                       "required": ["purpose", *required], "additionalProperties": False},
    }}


ASK_QUESTION_ITEM = {
    "type": "object",
    "properties": {
        "question": TEXT,
        "options": {
            "type": "array", "maxItems": 6,
            "items": {
                "type": "object",
                "properties": {"label": TEXT, "description": TEXT},
                "required": ["label"], "additionalProperties": False,
            },
        },
    },
    "required": ["question"], "additionalProperties": False,
}

TOOLS = [
    _tool(
        "ask_user",
        "向用户提问并等待回答（一次可提 1–6 个问题，每个问题可带选项）。信息不足、需要用户确认方向或做取舍时先用它提问；"
        "提出后结束本轮、等用户回答，不要自行假设答案。用户也可以在对话框直接输入回答。",
        {"questions": {"type": "array", "minItems": 1, "maxItems": 6, "items": ASK_QUESTION_ITEM}},
        ["questions"],
    ),
    _tool("read_project_config", "读取本目标所属项目的最新档案、训练配方与测试集", {}),
    _tool("update_project_config", "按当前版本修改项目。先读取再提交。operation 为 profile(六字段字符串数组)、dataset(完整训练行数组)、append_test(名称和路径对象)。payload 为 JSON 字符串。", {"version": NUMBER, "operation": TEXT, "payload": TEXT}, ["version", "operation", "payload"]),
    _tool("freeze_slot", "冻结指定槽位（不停止正在运行的实验），冻结后该槽位不再自动派发。协调者可自行判断（槽位连续失败、远端异常、需要保留资源、维护等）并说明原因；serial 用于定位相关实验，slot 为槽位号",
          {"serial": NUMBER, "slot": NUMBER, "reason": TEXT}),
    _tool("release_slot", "解冻指定实验所在槽位（不影响正在运行的实验），解冻后恢复自动派发。协调者可自行判断（问题已解决、资源恢复等）并说明原因；serial 用于定位实验",
          {"serial": NUMBER, "reason": TEXT}, ["serial"]),
    _tool(
        "schedule_message",
        "设置一条定时消息（协调者给自己设的提醒）：调用后立即返回、不会等待；到点平台会在本目标协调者对话里发一条以"
        "「【定时消息】」开头的消息，内容就是 message。适合需要等一段时间再回来决策的场景（观察训练进展、等冷却期结束），"
        "不要用它做高频轮询（看实验进度用 get_experiments 或等平台事件）。只能设置未来提醒；"
        "设置后可用 list_scheduled_messages 查看、cancel_scheduled_message 按编号取消。"
        "目标当前不是「研究中」（已结束）时会被拒绝。",
        {
            "delay_seconds": {"type": "integer", "minimum": 30, "maximum": 604800},
            "message": {"type": "string", "minLength": 1, "maxLength": 2000},
        },
        ["delay_seconds", "message"],
    ),
    _tool(
        "list_scheduled_messages",
        "查看本目标的定时消息：默认只列「待触发」的（按到点时间升序），返回编号 id、到点时间（东八区）、"
        "剩余秒数 in_seconds 与内容 message；include_done=true 时额外返回最近 10 条已触发/已取消的记录（含 notice_id）。",
        {"include_done": {"type": "boolean"}},
    ),
    _tool(
        "cancel_scheduled_message",
        "按编号取消本目标一条仍未触发的定时消息；message_id 来自 schedule_message 的返回值或 list_scheduled_messages 的 id。"
        "不能取消其他目标的定时消息，已触发或已取消的会直接报错。",
        {"message_id": NUMBER},
        ["message_id"],
    ),
    _tool(
        "start_experiment",
        "按协调者已确定的方向立即开一个实验（幂等，可跳过总结窗口）。本工具只执行、不生成方向："
        "direction 必填（title 与 change 至少）。调用后只创建实验并返回「准备中」，不会等待工作区创建、执行者 Agent 改代码或训练提交；"
        "后台结果通过平台事件通知：提交成功会收到「实验 #N 已提交训练」，放弃或准备失败会收到通知及原因。"
        "调用后不要反复调用 start_experiment 等待结果，也不要假设训练已开始；可以继续处理其他工作或结束本轮。"
        "需要查看当前阶段时用 get_experiments 看 launch_state（preparing/submitted/sim）与实验状态。"
        "项目训练契约未校验或未通过时不会派发，并自动暂停目标、返回具体原因。",
        {
            "reason": TEXT,
            "direction": {
                "type": "object",
                "properties": {
                    "title": TEXT, "change": TEXT, "hypothesis": TEXT,
                    "rationale": TEXT, "risk": TEXT,
                },
                "required": ["title", "change"],
                "additionalProperties": False,
            },
            "hypothesis_code": {
                "type": "string",
                "description": "可选：本实验验证的假设编号（如 H2）；派发成功后自动挂到该假设下（relation=tests），并把假设的 predicted 快照写进实验供完成时自动判定；证据不足（需补证据）的假设用它补重复验证实验",
            },
            "gpu_count": {
                **NUMBER,
                "description": "可选：本实验占用的 GPU 数，1 到目标「每实验 GPU 数」之间；省略使用目标默认值。用于同一个目标里按需安排单卡/多卡实验",
            },
        },
        ["direction"],
    ),
    _tool("stop_experiment", "停止当前目标指定序号实验（不冻结槽位）。协调者可根据实验状态自行判断（明显异常、反复失败、偏离约束、长时间无进展或资源浪费），需说明具体原因；停止后槽位立即可复用",
          {"serial": NUMBER, "reason": TEXT}, ["serial", "reason"]),
    _tool("get_experiments", "查询当前目标实验状态、进度与结果；按序号倒序，before 为翻页上界（不含）",
          {"serial": NUMBER, "before": NUMBER}),
    _tool("get_agent_messages", "按实验序号查询最近 Agent 消息；before 为事件序号上界（不含）",
          {"serial": NUMBER, "before": NUMBER}, ["serial"]),
    _tool(
        "get_experiment_messages",
        "查看某实验的协调者↔执行者消息记录：协调者发出的纠偏消息及状态"
        "（queued/delivered/acknowledged/expired/cancelled），以及执行者发来的回执/提问。"
        "发送纠偏前先查看，避免重复发送或遗漏执行者的问题。",
        {"serial": NUMBER}, ["serial"],
    ),
    _tool(
        "send_experiment_message",
        "给本目标某个实验的执行者 Agent 发一条纠偏/沟通消息，不重派实验。"
        "适合发现执行者方向偏差、改动不符合要求、遗漏验证或需要及时补充信息时使用。"
        "默认 mode=steer：立即打断执行者当前生成/工具轮，带着消息开始新一轮；"
        "mode=queue：等执行者下一轮模型请求前再处理。"
        "消息要基于已看到的事实写清问题和正确做法；每个实验最多发送 5 条协调者消息，"
        "达到上限或多次纠偏仍无改善时不要再发，直接 stop_experiment 并重新派发新实验。"
        "实验准备阶段（执行者尚未启动或重启暂未恢复）也可先入队；实验已提交训练或执行者已结束时无法送达。",
        {
            "serial": NUMBER,
            "text": {"type": "string", "minLength": 1, "maxLength": 2000},
            "mode": {
                "type": "string", "enum": ["steer", "queue"],
                "description": "steer（默认）立即插队；queue 等待下一轮模型请求前处理",
            },
        },
        ["serial", "text"],
    ),
    _tool("read_strategy", "只读读取项目模型训练专家最新研究战略（项目级候选池，协调者不能修改）：项目摘要/诊断，以及本目标的现状评估、下一阶段聚焦、候选思路（可能引用假设账本 code）、应避免事项与后续动作；研究假设见假设账本（list_hypotheses）", {}),
    _tool("read_plan", "读取当前目标的研究计划（协调者自己维护；与只读的研究战略分开）", {}),
    _tool(
        "write_plan",
        "写入/更新当前目标的研究计划（协调者自己维护的作战计划与候选方向）。研究战略属于项目模型训练专家、协调者只读，不能用本工具修改；"
        "假设不再写在计划里：用 add_hypothesis 登记到假设账本，idea.hypothesis 填账本 code（如 H2）或留空表示新想法。"
        "summary 说明本目标当前作战思路，ideas 是下一步候选方向（title 为方向名，change 为具体改动，"
        "hypothesis 可选填已有假设 code 如 H2 或空字符串表示新想法，其余可选），"
        "next_steps 为后续动作；"
        "候选方向与已证伪假设相似、或 idea.hypothesis 填的 code 不在假设账本中时返回 warnings 提示（计划本身不改写），请据此调整",
        {
            "summary": TEXT,
            "ideas": {"type": "array", "items": PLAN_IDEA, "minItems": 1, "maxItems": 8},
            "next_steps": {"type": "array", "items": TEXT, "maxItems": 5},
        },
        ["summary", "ideas"],
    ),
    _tool(
        "list_data_breeding",
        "查看本项目数据繁衍配置（是否已配置繁衍命令、黑名单条目/路径数量）、绑定的繁衍环境（env_bound / envs），以及最近 10 个繁衍任务的状态与汇总",
        {},
    ),
    _tool(
        "start_data_breeding",
        "按项目配置的繁衍命令在绑定的繁衍环境上启动数据繁衍任务（远端输入目录 -> 输出目录）；source_path 必填且不能是独立测试集目录；可选 env_ids（整数数组）一次选择多个已绑定的繁衍环境，在同一任务下为每个环境并行启动一份繁衍命令并各自输出独立目录，可选 env_id 指定单个环境（env_ids 优先）；都不指定时自动选择当前 running/pending 繁衍任务最少的一台。一次可选择多个繁衍环境，并行输出多个目录并全部自动登记：任务全部结束后把每个成功输出目录都登记为新训练数据源并只生成一个新数据版本 D{n+1}",
        {
            "source_path": TEXT, "name": TEXT, "weight": NUMBER_FLOAT, "params": {"type": "object"},
            "env_id": NUMBER,
            "env_ids": {"type": "array", "items": {"type": "integer"}},
        },
        ["source_path"],
    ),
    _tool("cancel_data_breeding", "取消排队中或运行中的数据繁衍任务", {"task_id": NUMBER}, ["task_id"]),
    _tool(
        "spawn_subagent",
        "启动一个研究子 Agent。默认只读（只能只读查询本目标与训练环境文件，不能修改任何东西，不能提问或再派子 Agent）；"
        "如协调者需要子 Agent 修改训练环境允许范围内的文件，可显式传 writable=true 授权写权限（可使用 write_file / edit_file / run_bash，"
        "仅限训练环境允许范围，仍不能修改测试集、项目/目标/实验/指导/计划，不能启停实验、提问或再派子 Agent）。"
        "objective 必填，写清调研/修改目标与需要的结论；title 可选。mode=wait（默认）：需要结果才能继续决策时使用，"
        "阻塞等待子 Agent 完成并直接返回结构化摘要（最多等待 600 秒，超时返回仍在运行的 subagent_id，之后可用 get_subagent 查询；"
        "等待期间父对话停止会打断并停止该子 Agent）；mode=background：耗时或独立的调研/分析任务，立即返回 subagent_id，"
        "完成后平台会发【子 Agent 完成】通知，再用 get_subagent 获取详情。每个目标有并发上限（默认 3，可在设置中调整），"
        "达到上限会直接拒绝且不排队。",
        {"objective": TEXT, "title": TEXT, "mode": {"type": "string", "enum": ["wait", "background"]},
         "writable": {"type": "boolean", "description": "是否授权写权限，默认 false（只读研究助手）；true 时允许使用 write_file / edit_file / run_bash 修改训练环境允许范围内的文件"}},
        ["objective"],
    ),
    _tool(
        "get_subagent",
        "查询子 Agent 的状态、摘要、错误与最近工具事件要点；include_events=true 返回最近事件",
        {"subagent_id": NUMBER, "include_events": {"type": "boolean"}},
        ["subagent_id"],
    ),
    _tool(
        "list_subagents",
        "列出当前目标的子 Agent（按创建倒序），可用 status 过滤：running/interrupted/done/failed/stopped",
        {"status": TEXT},
    ),
    _tool(
        "stop_subagent",
        "停止正在运行或等待中的子 Agent（reason 可选）；已结束的子 Agent 幂等返回",
        {"subagent_id": NUMBER, "reason": TEXT},
        ["subagent_id"],
    ),
    _tool(
        "add_todo",
        "向当前目标的待办清单添加一条待办（一次一条）：适合记录「待某实验完成后复盘」「提醒用户确认测试集」这类跨轮次的行动项。"
        "content 必填，用一句话简明描述要做什么；清单归属本目标、跨会话共享，任何会话写入后其余会话均可查看。",
        {"content": TEXT},
        ["content"],
    ),
    _tool(
        "list_todos",
        "查看当前目标的待办清单及各条状态：缺省返回全部（按加入顺序排列），可用 status 过滤 pending/done/cancelled。",
        {"status": TEXT},
    ),
    _tool(
        "update_todo",
        "更新待办事项：可标记完成（done）、取消（cancelled）或重新打开（pending），也可改写内容；"
        "todo_id 来自 add_todo 的返回值或 list_todos 列表。待办完成或不再适用时，应及时用本工具更新状态。",
        {"todo_id": NUMBER, "status": {"type": "string", "enum": ["pending", "done", "cancelled"]}, "content": TEXT},
        ["todo_id"],
    ),
    _tool(
        "add_hypothesis",
        "向当前目标的研究假设账本登记一条可检验假设（一次一条）：statement 为一句话可检验假设（≤300 字），"
        "rationale 为登记依据（引用已有实验号/观察/文献，≥1 字）；可选 predicted 写量化预期"
        "（metric/op/target/test_set），可选 code 指定编号（缺省自动生成 H1、H2…）。"
        "与已有假设措辞高度相似（规范化后完全相同）时不会新建，直接返回已有假设 id 并提示重复。"
        "每目标未结论（open/testing）假设上限 30 条、全部假设上限 100 条。",
        {
            "statement": TEXT,
            "rationale": TEXT,
            "predicted": {
                "type": "object",
                "properties": {
                    "metric": TEXT,
                    "op": {"type": "string", "enum": [">=", "<=", ">", "<"]},
                    "target": {"type": "number"},
                    "test_set": TEXT,
                },
                "required": ["metric", "op", "target"],
                "additionalProperties": False,
            },
            "code": TEXT,
        },
        ["statement", "rationale"],
    ),
    _tool(
        "link_experiment",
        "把当前目标的一条实验挂到某条假设下，建立「实验验证了哪条假设」的关联：hypothesis_id 来自 add_hypothesis/list_hypotheses，"
        "serial 为当前目标内的实验序号；relation 为 tests（验证，默认）/ control（对照）/ ablation（消融）。"
        "假设处于 open 时自动置为 testing；重复关联同一条实验幂等。会同步把假设（含 predicted 快照）写入实验；"
        "若关联的是已完成实验，会立即按 predicted 自动补算 verdict（predicted_met/predicted_not_met/inconclusive）。",
        {
            "hypothesis_id": NUMBER,
            "serial": NUMBER,
            "relation": {"type": "string", "enum": ["tests", "control", "ablation"]},
        },
        ["hypothesis_id", "serial"],
    ),
    _tool(
        "conclude_hypothesis",
        "给一条假设下结论：status 为 supported（证实）/ refuted（证伪）/ inconclusive（不确定）/ dropped（放弃），"
        "conclusion 必填（一句话说明依据）。supported/refuted 需要证据充分：至少 2 个已完成的验证实验（tests/ablation）"
        "且有 relation=control 的已完成对照；证据不足（账本标「需补证据」/ evidence.recommended=needs_more_data）时会被拒绝——"
        "先用 start_experiment(hypothesis_code=...) 补同方向重复实验或挂 control 对照，或改用 inconclusive。"
        "inconclusive/dropped 不受限。可选 next_hypothesis：证伪后派生的新假设陈述（一句话），会新建一条 open 假设并返回其 code。"
        "证伪的假设保留在账本中，不要重复提出同一方向。",
        {
            "hypothesis_id": NUMBER,
            "status": {"type": "string", "enum": ["supported", "refuted", "inconclusive", "dropped"]},
            "conclusion": TEXT,
            "next_hypothesis": TEXT,
        },
        ["hypothesis_id", "status", "conclusion"],
    ),
    _tool(
        "list_hypotheses",
        "查看当前目标的研究假设账本：可选 status 过滤（open/testing/supported/refuted/inconclusive/dropped）。"
        "返回每条假设的 id、code、statement、rationale、predicted、status、conclusion、evidence 与关联实验"
        "（serial/relation/result/metrics/verdict/verdict_note/verdict_metrics），以及顶层统计 "
        "total/open/testing/supported/refuted/inconclusive/dropped。evidence={repeats, has_control, met_count, "
        "not_met_count, recommended}；recommended=needs_more_data 表示需补证据（验证实验 < 2 或缺对照）。",
        {"status": TEXT},
    ),
    _tool(
        "update_hypothesis",
        "修订尚未验证的假设内容：仅当假设 status 为 open 或 testing 且尚未关联任何实验时，可改写 statement/rationale/predicted；"
        "已结论或已挂实验的假设不可修改（请另建新假设）。",
        {
            "hypothesis_id": NUMBER,
            "statement": TEXT,
            "rationale": TEXT,
            "predicted": {
                "type": "object",
                "properties": {
                    "metric": TEXT,
                    "op": {"type": "string", "enum": [">=", "<=", ">", "<"]},
                    "target": {"type": "number"},
                    "test_set": TEXT,
                },
                "required": ["metric", "op", "target"],
                "additionalProperties": False,
            },
        },
        ["hypothesis_id"],
    ),
]
FIELDS = {t["function"]["name"]: t["function"]["parameters"]["properties"] for t in TOOLS}
