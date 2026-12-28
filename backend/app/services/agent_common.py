"""Shared constants, tool schemas and cross-module helpers for the agent service modules.

Split out of ``app.services.agent``; that module remains the compatibility facade.
"""

import logging


def resolve_agent_attr(name: str):
    """Resolve ``name`` through the ``app.services.agent`` facade.

    Names that tests commonly monkeypatch on ``app.services.agent`` (LLM
    helpers, budgets, cross-module entry points) are looked up at call time so
    existing stubs keep working after the module split.
    """
    import app.services.agent as agent_mod

    return getattr(agent_mod, name)

log = logging.getLogger("orbit")

PLAN_JSON_RULE = "你必须只输出一个合法的 JSON 对象，不要输出任何解释、Markdown 代码块或多余文字。"
PLAN_SCHEMA_HINT = """请以协调者身份，基于以上上下文给出下一阶段研究规划。输出 JSON 对象，字段如下：
{
  "summary": "一句话方向判断（不超过 80 字）",
  "ideas": [
    {"title": "方向名（不超过 12 字）", "direction": "从可选方向中选一个", "change": "唯一实验改动（具体、可执行）", "hypothesis": "引用的假设账本 code（如 H2），或空字符串表示新想法（可选）", "rationale": "依据（引用上面某次实验或经验）", "risk": "风险与回退"}
  ],
  "next_steps": ["后续动作，1–3 条"]
}
要求：ideas 给 3–6 条；可检验假设不写进计划，统一用 add_hypothesis 登记到假设账本，idea 的 hypothesis 填账本 code（如 H2）或留空表示新想法；每条 idea 的 direction 必须从以下列表中选择：{directions}。"""

PLANNABLE_STATES = ("待开始", "研究中", "已暂停", "干预中")

ROLE_JSON_RULE = "你必须只输出一个合法的 JSON 对象，不要输出任何解释、Markdown 代码块或多余文字。"

# 所有工具共用的 purpose 参数：模型每次调用工具时用一句简短中文说明调用目的，前端展示在工具卡片上
TOOL_PURPOSE_PROP = {
    "type": "string",
    "description": "必填：用一句简短中文说明调用这个工具的目的（不超过 30 字），例如「查看训练脚本入口」，会展示给用户",
}

DRAFT_TOOL_RULE = """可用工具与参数格式见 tools 字段（每个工具的用途、入参、返回都在工具说明里）。使用时遵守以下策略：
- 修改/补充/核对档案、训练数据源或独立测试集之前，先调用 read_profile 读取最新状态，不要凭记忆或猜测；改档案/测试集/训练集用 update_profile。
- 用户同时给出训练数据与独立测试集时，在同一次 update_profile 调用里同时写「训练集」或「追加训练集」与「测试集」，逐条核对不要遗漏；「训练集」（全量替换）与「追加训练集」（按名称/路径追加或更新）不要对同一批数据重复填写；测试集可附「描述」（用途说明，可选）与「类型」（仅语音唤醒项目），写法见 update_profile 参数说明。
- delete_test_set 只删除用户点名的测试集；被任一目标（含已归档）引用时不能删除，需先修订相关目标；删除是草稿级操作，用户确认修改后才生效。
- 用户提到已配置的环境（如“17服务器”“那台机器”）或要求使用/绑定已有环境时，先 list_training_envs 查可用环境与 id，再用 bind_training_env 绑定；只有需要新建或修改主机/凭据/目录等配置时才用 configure_training_env，信息不全时先 ask_user 收集。凭据只写入环境记录，回复里不要复述密码、私钥或口令。
- 文件/命令工具（list_files / read_file / search_files / run_bash）只能通过 SSH 在远端环境执行，不能读取平台本机或用户本地磁盘；分析训练工程时先列根目录，再读 README、入口脚本与配置，信息足够后给结论。未绑定运行环境时先提示用户配置/绑定，不要尝试本机路径。
- 项目创建/修改完成前必须调用 validate_training_contract 并确保通过；需要时用 write_training_contract_file 生成或修正脚本，写完后再次 validate_training_contract 自检。
要求：
- 每次调用任何工具，都在参数里附带 purpose 字段（一句简短中文，不超过 30 字，例如「查看训练脚本入口」），它会展示给用户。
- 用户给出的训练数据目录 / 独立测试集直接用 update_profile 的 训练集 / 追加训练集 / 测试集 字段写入草稿，不要声称不支持；当前已登记的目录与测试集见上下文中的「训练数据」「测试集」。
- 中文 Markdown 回复，简洁友好，不输出 JSON；不编造用户未提供的字段，相同值不重复记录。
- 研究任务自由填写、不限领域；后端按任务自动匹配指标模板（详见 update_profile 的「指标」参数说明），最多 3 个指标，第 3 个按越低越好。修改已有项目不能改变领域。
- 信息齐全时提示用户核对并确认；需要追问时优先用 ask_user。
- 训练工程目录只是只读参考；每个实验由平台在创建时分配独立工作目录，执行者 Agent 只在该工作目录修改代码或配置。"""

TEST_ITEM_SCHEMA = {
    "type": "object",
    "properties": {
        "名称": {"type": "string", "description": "测试集名称，例如 噪声场景"},
        "路径": {"type": "string", "description": "测试集独立目录，例如 /data/test_noise 或 D:\\data\\test_noise"},
        "描述": {"type": "string", "description": "测试集说明（可选），例如 噪声场景，仅用于最终验收"},
        "类型": {
            "type": "string",
            "enum": ["", "wake", "false_wake", "唤醒", "误唤醒"],
            "description": "测试集类型（可选）：仅语音唤醒项目可用；wake/唤醒=唤醒测试集，false_wake/误唤醒=误唤醒测试集，空=普通测试集",
        },
    },
    "required": ["名称", "路径"],
    "additionalProperties": False,
}

ROW_ITEM_SCHEMA = {
    "type": "object",
    "properties": {
        "名称": {"type": "string", "description": "数据源名称，例如 主训练集"},
        "类别": {"type": "string", "description": "数据类型，例如 语音、图像、文本、合成"},
        "路径": {"type": "string", "description": "训练数据目录，例如 /data/train 或 D:\\data\\train"},
        "权重": {"type": "number", "description": "采样权重，默认 1；0 表示停用"},
        "来源": {"type": "string", "enum": ["本地目录", "Agent 生成", "公网下载"], "description": "数据来源，默认 本地目录"},
        "说明": {"type": "string", "description": "备注；来源为 Agent 生成 时填写生成规则与种子，公网下载 时填写 HTTPS 地址与授权说明（空格分隔）"},
    },
    "required": ["名称", "类别", "路径"],
    "additionalProperties": False,
}

UPDATE_PROFILE_TOOL = {
    "type": "function",
    "function": {
        "name": "update_profile",
        "description": (
            "记录/更新用户本轮明确给出的项目档案字段、独立测试集与训练数据源（只填用户给出的内容）。"
            "档案字段：名称、任务、环境、数据、指标、约束；"
            "测试集：独立测试集数组（按名称/路径追加或更新；每项可含 描述，用于说明测试集用途，可选；可含 类型，仅语音唤醒项目可用：wake=唤醒测试集 / false_wake=误唤醒测试集，可选）；"
            "训练集：训练数据源完整列表（整体替换）；追加训练集：只追加/更新指定训练数据源。"
            "其中「数据」只是数据与划分的文字说明，结构化训练目录请用「训练集」；同一批数据不要同时填 训练集 与 追加训练集；"
            "用户同时给出训练数据与测试集时，在同一次调用里把 测试集 一并写入，不要遗漏。"
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "purpose": TOOL_PURPOSE_PROP,
                "名称": {"type": "string", "description": "项目名称（不超过 80 字）"},
                "任务": {"type": "string", "description": "研究任务，自由填写（如 CNN 图像分类、语音降噪、文本分类、推荐模型等）"},
                "环境": {"type": "string", "description": "运行环境，例如 CPU · Python 3.11"},
                "数据": {"type": "string", "description": "数据与划分的文字说明"},
                "指标": {"type": "string", "description": "希望跟踪的指标（最多 3 个；图像类默认 准确率、F1、延迟；语音类默认 PESQ、STOI、RTF；其他任务填写自己的指标名，第 3 个按越低越好处理）"},
                "约束": {"type": "string", "description": "执行与约束"},
                "测试集": {
                    "type": "array",
                    "description": "独立测试集列表：按名称或路径追加/更新（已有测试集不会被删除；名称与路径必须唯一，目录不能与训练数据目录相同；每项可含 描述 与 类型，可选；类型仅语音唤醒项目可用）",
                    "items": TEST_ITEM_SCHEMA,
                },
                "追加测试集": {
                    "type": "array",
                    "description": "同「测试集」：追加或更新指定的独立测试集，已有测试集保持不变（每项可含 描述 与 类型，可选）",
                    "items": TEST_ITEM_SCHEMA,
                },
                "训练集": {
                    "type": "array",
                    "description": "训练数据源完整列表（整体替换草稿中现有训练数据源；至少 1 个，权重总和需大于 0；请把仍需保留的已有数据源一并列出。只新增或修改个别目录时用「追加训练集」）",
                    "items": ROW_ITEM_SCHEMA,
                },
                "追加训练集": {
                    "type": "array",
                    "description": "追加或更新指定的训练数据源：按名称或路径匹配现有项并更新本次给出的字段，未提及的已有数据源保持不变",
                    "items": ROW_ITEM_SCHEMA,
                },
            },
            "additionalProperties": False,
        },
    },
}

READ_PROFILE_TOOL = {
    "type": "function",
    "function": {
        "name": "read_profile",
        "description": "读取当前项目草稿的档案、训练数据源与独立测试集（只读）。修改、补充或核对档案/训练集/测试集之前，或用户询问当前已登记内容时调用。",
        "parameters": {"type": "object", "properties": {"purpose": TOOL_PURPOSE_PROP}, "additionalProperties": False},
    },
}

DELETE_TEST_SET_TOOL = {
    "type": "function",
    "function": {
        "name": "delete_test_set",
        "description": (
            "从当前项目草稿中删除一个独立测试集（草稿级操作，用户确认修改后才落库）。"
            "按名称匹配，给出 path 时按名称与路径精确匹配；该测试集被任一目标（含已归档目标）引用时不能删除，"
            "需先修订相关目标。只删除用户明确要求删除的测试集。"
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "purpose": TOOL_PURPOSE_PROP,
                "name": {"type": "string", "description": "要删除的测试集名称"},
                "path": {"type": "string", "description": "测试集路径（可选；给出时按名称与路径精确匹配）"},
            },
            "required": ["purpose", "name"],
            "additionalProperties": False,
        },
    },
}

READ_TRAINING_ENV_TOOL = {
    "type": "function",
    "function": {
        "name": "read_training_env",
        "description": (
            "只读读取当前草稿绑定（或修改项目绑定）的 SSH 远端运行环境信息：主机、端口、用户名、认证方式、"
            "是否已设置密码/私钥、主机指纹、远端工作根目录 remote_root、参考训练工程目录 reference_dir、"
            "环境激活命令 activate_cmd、并发上限 max_parallel 与最近连接状态（绝不返回密码/私钥/口令），"
            "同时返回测试环境信息（test_env / test_env_id，未单独配置时 test_env 为空）；"
            "若环境可连通会列出参考训练工程目录顶层。查看或修改运行环境前先调用。"
        ),
        "parameters": {"type": "object", "properties": {"purpose": TOOL_PURPOSE_PROP}, "additionalProperties": False},
    },
}

CONFIGURE_TRAINING_ENV_TOOL = {
    "type": "function",
    "function": {
        "name": "configure_training_env",
        "description": (
            "新建或更新 SSH 远端运行环境（绑定到当前草稿，确认后生效到项目）并立即测试连接。"
            "可用 role=training（默认）绑定运行环境，或 role=test 绑定测试环境（测试集所在机器，可与运行环境不同）。"
            "新建需要 name、host、username、auth_type（password 或 key）及对应密码或私钥；"
            "修改已有环境时传 env_id，未传或留空的字段/凭据保持原值。"
            "remote_root 为远端工作根目录，reference_dir 为该机器上训练工程的固定路径（只读参考），"
            "activate_cmd 为环境激活命令（如 source /path/venv/bin/activate），max_parallel 为并发上限。"
            "凭据只写入环境记录，不要在回复中复述。"
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "purpose": TOOL_PURPOSE_PROP,
                "role": {
                    "type": "string",
                    "enum": ["training", "test"],
                    "description": "绑定用途：training 运行环境（默认）或 test 测试环境（测试集所在机器，可与运行环境不同）",
                },
                "env_id": {"type": "integer", "description": "更新已有运行环境时填写其 id；新建时省略"},
                "name": {"type": "string", "description": "运行环境名称，例如 GPU 训练机"},
                "host": {"type": "string", "description": "SSH 主机地址（IP 或域名）"},
                "port": {"type": "integer", "description": "SSH 端口，默认 22"},
                "username": {"type": "string", "description": "SSH 用户名"},
                "auth_type": {"type": "string", "enum": ["password", "key"], "description": "认证方式：password（密码）或 key（私钥），默认 password"},
                "password": {"type": "string", "description": "SSH 密码（auth_type=password 时填写；更新已有环境时留空表示不修改）"},
                "private_key": {"type": "string", "description": "SSH 私钥全文（auth_type=key 时填写；更新已有环境时留空表示不修改）"},
                "passphrase": {"type": "string", "description": "私钥口令（可选；更新已有环境时留空表示不修改）"},
                "remote_root": {"type": "string", "description": "远端工作根目录（实验工作目录创建在其下），例如 /data/orbit"},
                "reference_dir": {"type": "string", "description": "该机器上训练工程的固定路径（只读参考），例如 /data/project/train"},
                "activate_cmd": {"type": "string", "description": "环境激活命令（非交互 bash 执行，需自包含），例如 source /data/venv/bin/activate && conda activate train"},
                "max_parallel": {"type": "integer", "description": "并发实验上限（正整数，省略表示不额外限制）"},
                "note": {"type": "string", "description": "备注（可选）"},
                "test": {"type": "boolean", "description": "写入后是否立即测试连接并探测环境，默认 true"},
            },
            "additionalProperties": False,
        },
    },
}

LIST_TRAINING_ENVS_TOOL = {
    "type": "function",
    "function": {
        "name": "list_training_envs",
        "description": (
            "列出当前用户已配置的全部 SSH 运行环境（仅公开字段与最近探测摘要，绝不返回密码/私钥/口令），"
            "并标注每个环境在当前草稿中已绑定的用途（bound 含 training=运行环境 / test=测试环境），"
            "同时返回当前草稿的 env_id 与 test_env_id。"
            "用户提到已配置的环境（如“17服务器”“那台机器”）或要求使用/绑定已有环境时，"
            "先调用本工具查看可用环境与 id，再用 bind_training_env 绑定。"
        ),
        "parameters": {"type": "object", "properties": {"purpose": TOOL_PURPOSE_PROP}, "additionalProperties": False},
    },
}

BIND_TRAINING_ENV_TOOL = {
    "type": "function",
    "function": {
        "name": "bind_training_env",
        "description": (
            "把当前用户已配置的某个 SSH 运行环境绑定到当前草稿（确认后生效到项目），不修改任何环境配置。"
            "env_id 必填（来自 list_training_envs）；role=training（默认）绑定为运行环境，"
            "role=test 绑定为测试环境（测试集所在机器，可与运行环境不同）。"
            "只有需要新建或修改主机/凭据/目录等配置时才用 configure_training_env；查看当前绑定详情用 read_training_env。"
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "purpose": TOOL_PURPOSE_PROP,
                "env_id": {"type": "integer", "description": "要绑定的运行环境 id（先用 list_training_envs 查看）"},
                "role": {
                    "type": "string",
                    "enum": ["training", "test"],
                    "description": "绑定用途：training 运行环境（默认）或 test 测试环境（测试集所在机器，可与运行环境不同）",
                },
            },
            "required": ["env_id"],
            "additionalProperties": False,
        },
    },
}

ASK_USER_TOOL = {
    "type": "function",
    "function": {
        "name": "ask_user",
        "description": "Question Tool：向用户提问并暂停等待回答。一次可提出 1–6 个问题（questions 数组），每个问题可带 options；用户也可以在界面自由输入回答。",
        "parameters": {
            "type": "object",
            "properties": {
                "purpose": TOOL_PURPOSE_PROP,
                "questions": {
                    "type": "array",
                    "minItems": 1,
                    "maxItems": 6,
                    "description": "要问用户的问题列表（一次可以问多个）",
                    "items": {
                        "type": "object",
                        "properties": {
                            "question": {"type": "string", "description": "给用户看的问题"},
                            "options": {
                                "type": "array",
                                "description": "可选选项（最多 6 个）；用户也可以在界面自由输入回答",
                                "items": {
                                    "type": "object",
                                    "properties": {
                                        "label": {"type": "string"},
                                        "description": {"type": "string"},
                                    },
                                    "required": ["label"],
                                },
                            },
                        },
                        "required": ["question"],
                        "additionalProperties": False,
                    },
                },
            },
            "required": ["questions"],
            "additionalProperties": False,
        },
    },
}

REMOTE_ENV_PROP = {
    "type": "string",
    "enum": ["training", "test"],
    "description": "操作所在环境：默认 training（运行环境）；test 表示测试环境（测试集所在机器，只读）",
}

FILE_READ_TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "list_files",
            "description": "列出目录中的文件与子目录（只读）。",
            "parameters": {
                "type": "object",
                "properties": {
                    "purpose": TOOL_PURPOSE_PROP,
                    "env": REMOTE_ENV_PROP,
                    "path": {"type": "string", "description": "相对基准目录的路径，默认当前目录"},
                    "pattern": {"type": "string", "description": "可选的文件名通配符，例如 *.py"},
                },
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "read_file",
            "description": "读取文本文件内容（只读，可指定起止行号）。",
            "parameters": {
                "type": "object",
                "properties": {
                    "purpose": TOOL_PURPOSE_PROP,
                    "env": REMOTE_ENV_PROP,
                    "path": {"type": "string", "description": "相对基准目录的文件路径"},
                    "start_line": {"type": "integer", "description": "起始行号（从 1 开始，可选）"},
                    "end_line": {"type": "integer", "description": "结束行号（含，可选）"},
                },
                "required": ["path"],
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "search_files",
            "description": "按关键词搜索文本文件内容（只读）。",
            "parameters": {
                "type": "object",
                "properties": {
                    "purpose": TOOL_PURPOSE_PROP,
                    "env": REMOTE_ENV_PROP,
                    "query": {"type": "string", "description": "要搜索的关键词"},
                    "path": {"type": "string", "description": "相对基准目录的子目录或文件，默认整个基准目录"},
                    "pattern": {"type": "string", "description": "可选的文件名通配符，例如 *.py"},
                },
                "required": ["query"],
                "additionalProperties": False,
            },
        },
    },
]

FILE_WRITE_TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "write_file",
            "description": "在实验工作目录内新建或覆盖文本文件（自动创建父目录）。只能写入实验工作目录。",
            "parameters": {
                "type": "object",
                "properties": {
                    "purpose": TOOL_PURPOSE_PROP,
                    "env": REMOTE_ENV_PROP,
                    "path": {"type": "string", "description": "相对实验工作目录的文件路径"},
                    "content": {"type": "string", "description": "完整的文件内容"},
                },
                "required": ["path", "content"],
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "edit_file",
            "description": "在实验工作目录内对已有文本文件做精确字符串替换（old_string 必须在文件中唯一，或用 replace_all 替换全部）。",
            "parameters": {
                "type": "object",
                "properties": {
                    "purpose": TOOL_PURPOSE_PROP,
                    "env": REMOTE_ENV_PROP,
                    "path": {"type": "string", "description": "相对实验工作目录的文件路径"},
                    "old_string": {"type": "string", "description": "要被替换的原文本（需与文件内容完全一致）"},
                    "new_string": {"type": "string", "description": "替换后的新文本"},
                    "replace_all": {"type": "boolean", "description": "是否替换所有匹配项，默认 false"},
                },
                "required": ["path", "old_string", "new_string"],
                "additionalProperties": False,
            },
        },
    },
]

RUN_BASH_TOOL = {
    "type": "function",
    "function": {
        "name": "run_bash",
        "description": "在平台后端主机上执行 shell 命令并返回输出（Windows 使用 PowerShell，Linux/macOS 使用 bash）。可用于运行脚本、查看环境、执行测试、批量处理文件等。",
        "parameters": {
            "type": "object",
            "properties": {
                "purpose": TOOL_PURPOSE_PROP,
                "env": REMOTE_ENV_PROP,
                "command": {"type": "string", "description": "要执行的命令"},
                "cwd": {"type": "string", "description": "工作目录（可选；相对路径基于默认工作目录）"},
                "timeout_seconds": {"type": "integer", "description": "超时秒数（可选，默认 30，最大 120）"},
            },
            "required": ["command"],
            "additionalProperties": False,
        },
    },
}

VALIDATE_TRAINING_CONTRACT_TOOL = {
    "type": "function",
    "function": {
        "name": "validate_training_contract",
        "description": (
            "在当前草稿已绑定的训练环境上校验训练契约：参考工程根目录必须有 orbit_metrics.py 与 orbit_eval.py，"
            "训练入口脚本按项目节奏（每个 epoch 或按 step 间隔）保存 checkpoint（epoch-XXXX.pt / step-XXXXXX.pt）并追加 checkpoints.jsonl；"
            "校验会在参考工程目录真实执行 `python orbit_metrics.py`（前置环境激活命令），检查退出码为 0、stdout 每行合法指标 JSON、"
            "非空输出带可推算训练进度的 epoch/total_epochs 或 step/total_steps 字段且指标名与项目一致；"
            "输出为空（训练未开始/日志不存在）时会静态检查脚本必须包含进度字段；"
            "绑定测试环境时还检查测试环境 orbit_eval.py。"
            "返回逐项检查的结构化 JSON；项目创建 / 修改完成前必须调用并通过。"
        ),
        "parameters": {
            "type": "object",
            "properties": {"purpose": TOOL_PURPOSE_PROP},
            "additionalProperties": False,
        },
    },
}

WRITE_TRAINING_CONTRACT_FILE_TOOL = {
    "type": "function",
    "function": {
        "name": "write_training_contract_file",
        "description": (
            "在训练环境参考训练工程目录内新建或覆盖文本文件，用于生成 / 更新 orbit_metrics.py、orbit_eval.py、"
            "TRAINING_CONTRACT.md 或修正训练入口保存 checkpoint 的逻辑。path 必须是参考工程目录内的相对路径，"
            "不能包含 ..；只允许 .py/.md/.yaml/.yml/.json；内容不超过 200KB。写入后应再次调用 validate_training_contract 自检。"
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "purpose": TOOL_PURPOSE_PROP,
                "path": {"type": "string", "description": "相对参考训练工程目录的文件路径，例如 orbit_metrics.py"},
                "content": {"type": "string", "description": "完整的文件内容（UTF-8 文本）"},
            },
            "required": ["path", "content"],
            "additionalProperties": False,
        },
    },
}

