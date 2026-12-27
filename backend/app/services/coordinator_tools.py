"""Goal-bound coordinator tools. Never take the goal or actor from model arguments."""
import json
import re
import time

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.exc import SQLAlchemyError

from app.db.base import local_str, utcnow
from app.models import (
    AgentRun,
    AuditLog,
    CoordinatorTodo,
    Experiment,
    ExperimentAgentEvent,
    Hypothesis,
    HypothesisExperiment,
)
from app.providers.llm import LLMError
from app.services import (
    controls,
    experiment_trace,
    goals,
    hypothesis_eval,
    research_director,
    scheduled_messages,
)
from app.services.contract import project_contract_blocker
from app.services.locks import with_goal_lock
from app.services.progress import progress_info
from app.services.sim import (
    dispatch_backoff_state,
    dispatch_blockers,
    experiment_slot_indices,
    metric_names,
    pause_for_contract,
)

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


def _plan_payload(db, goal):
    """本目标最新一条 ok 计划；无计划时明确返回 exists=False，绝不回退研究战略。"""
    from app.services.agent import latest_ok_plan

    run = latest_ok_plan(db, goal.id)
    if run is None or not isinstance(run.result, dict):
        return {
            "exists": False, "summary": "", "ideas": [], "next_steps": [],
            "hint": "尚未写入计划：用 write_plan 写入本目标计划；研究战略请用 read_strategy 读取",
        }
    from app.services.agent import plan_version_of

    res = run.result
    return {
        "exists": True,
        "run_id": run.id,
        "version": plan_version_of(db, run),
        "updated_at": local_str(run.created_at) or "",
        "model": run.model or "",
        "summary": res.get("summary") or "",
        "ideas": res.get("ideas") or [],
        "next_steps": res.get("next_steps") or [],
        "warnings": res.get("warnings") or [],
    }


def _hypothesis_code_warnings(db, goal, ideas) -> list[str]:
    """检查 idea.hypothesis 填写的假设 code 是否在账本中；不存在时给出提醒（不拒绝写入计划）。"""
    rows = db.scalars(select(Hypothesis.code).where(Hypothesis.goal_id == goal.id)).all()
    codes = {str(c or "").strip().upper() for c in rows if str(c or "").strip()}
    warnings: list[str] = []
    for idea in ideas or []:
        if not isinstance(idea, dict):
            continue
        raw = str(idea.get("hypothesis") or "").strip()
        if not raw or raw.upper() in codes:
            continue
        title = str(idea.get("title") or idea.get("change") or "").strip()[:40]
        warnings.append(
            f"idea「{title}」的 hypothesis={raw[:40]} 不在假设账本中，请先 add_hypothesis 登记（或清空该字段表示新想法）"
        )
    return warnings


def _todo_dto(todo: CoordinatorTodo) -> dict:
    return {
        "id": todo.id,
        "content": todo.content,
        "status": todo.status,
        "created_at": local_str(todo.created_at) or "",
        "updated_at": local_str(todo.updated_at) or "",
    }


def _todos_overview(db, goal) -> dict:
    """本目标全部待办（按 sort_id、id 排序）及计数。"""
    todos = db.scalars(
        select(CoordinatorTodo)
        .where(CoordinatorTodo.goal_id == goal.id)
        .order_by(CoordinatorTodo.sort_id, CoordinatorTodo.id)
    ).all()
    dtos = [_todo_dto(t) for t in todos]
    return {
        "todos": dtos,
        "pending_count": sum(1 for t in todos if t.status == "pending"),
        "done_count": sum(1 for t in todos if t.status == "done"),
    }


def _query(db, goal, name, args):
    if name == "read_strategy":
        return research_director.strategy_for_goal(db, goal.id)
    if name == "read_plan":
        return _plan_payload(db, goal)
    if name == "list_todos":
        status = args.get("status")
        if status is not None and status not in ("pending", "done", "cancelled"):
            raise ValueError("status 只能是 pending、done 或 cancelled")
        data = _todos_overview(db, goal)
        if status:
            data["todos"] = [t for t in data["todos"] if t["status"] == status]
        return data
    if name == "list_hypotheses":
        return hypotheses_overview(db, goal, status=args.get("status"))
    query = select(Experiment).where(Experiment.goal_id == goal.id)
    if "serial" in args:
        query = query.where(Experiment.serial == args["serial"])
    before = args.get("before")
    if name == "get_experiment_messages":
        if "serial" not in args or (exp := db.scalar(query)) is None:
            raise ValueError("当前目标中未找到实验")
        return experiment_trace.coordinator_message_history(db, exp.id)
    if name == "get_agent_messages":
        if "serial" not in args or (exp := db.scalar(query)) is None:
            raise ValueError("当前目标中未找到实验")
        event = ExperimentAgentEvent
        stmt = select(event).where(event.experiment_id == exp.id)
        if before:
            stmt = stmt.where(event.seq < before)
        events = db.scalars(stmt.order_by(event.seq.desc()).limit(8)).all()
        return [{"seq": e.seq, "type": e.type, "message": json.dumps(e.data, ensure_ascii=False)[:800]}
                for e in reversed(events)]
    if before:
        query = query.where(Experiment.serial < before)
    out = []
    for e in db.scalars(query.order_by(Experiment.serial.desc()).limit(12)):
        info = progress_info(e)
        out.append({
            "serial": e.serial, "state": e.state, "progress": [e.t, e.length],
            "progress_unit": info["unit"], "progress_percent": info["percent"],
            "progress_label": info["label"],
            "result": e.result, "metrics": dict(zip(metric_names(goal), e.metrics or [])),
            "note": (e.note or "")[:200],
        })
    return out


STOP_VERBS = ("停止", "停掉", "停了", "中断", "终止", "停下")
RELEASE_VERBS = (
    "解冻", "释放", "解除冻结", "不冻结", "取消冻结", "解除占用", "解封",
    "恢复派发", "继续派", "可以派", "恢复派", "放开",
)
FREEZE_VERBS = (
    "冻结", "冻住", "停用", "暂停派发", "别再派发", "别派", "先不派", "先别派",
    "留着别派", "暂时不用", "先不启用",
)
_FREEZE_NEGATION = re.compile(r"(?:不要|别|不必|无需|先别|暂不|取消|不能|禁止)[^,，。；;！!]{0,8}(?:冻结|停用|暂停派发)")
_STOP_NEGATION = re.compile(r"(?:不要|别|不必|无需|先别|暂不|取消|不能|禁止)[^,，。；;！!]{0,8}(?:停止|停掉|停了|中断|终止|停下)")
_RELEASE_NEGATION = re.compile(r"(?:不要|别|不必|无需|先别|暂不|取消|不能|禁止)[^,，。；;！!]{0,8}(?:解冻|释放|解除)")
_INQUIRY = ("为什么", "为何", "是否", "怎么会", "怎么回事")


def _split_clauses(text: str) -> list[str]:
    parts = re.split(r"[\n。；;！!]", text)
    return [p.strip(" ,，、") for p in parts if p.strip(" ,，、")]


def _serial_re(serial: int) -> re.Pattern:
    return re.compile(rf"(?:实验|编号|第)?[#＃]?0*{serial}(?![0-9])(?:个|号)?(?:实验)?")


def _slot_re(slot: int) -> re.Pattern:
    return re.compile(rf"(?:槽位|设备|第)0*{slot}(?![0-9])(?:个)?(?:槽位|设备)?")


def _clause_allows(clause: str, *, verbs: tuple[str, ...], negative: re.Pattern, targets: list[re.Pattern]) -> bool:
    if not clause or "？" in clause or "?" in clause:
        return False
    if any(q in clause for q in _INQUIRY):
        return False
    if not any(v in clause for v in verbs):
        return False
    if not any(t.search(clause) for t in targets):
        return False
    return not negative.search(clause)


def _owner_said_stop(instruction: str, serial: int) -> bool:
    """所有者消息里出现明确的停止 #N 指令即可（支持多行、一条消息里多个实验）。"""
    text = re.sub(r"[ \t\u3000]", "", instruction or "")
    if not text:
        return False
    targets = [_serial_re(serial)]
    return any(
        _clause_allows(c, verbs=STOP_VERBS, negative=_STOP_NEGATION, targets=targets)
        for c in _split_clauses(text)
    )


def _clause_is_request(clause: str, *, verbs: tuple[str, ...], negative: re.Pattern) -> bool:
    """子句是否表达了对应动作的请求：含动作动词、不是问句、不含否定。"""
    if not clause or "？" in clause or "?" in clause:
        return False
    if any(q in clause for q in _INQUIRY):
        return False
    if not any(v in clause for v in verbs):
        return False
    return not negative.search(clause)


def _clause_numbers(clause: str) -> set[int]:
    return {int(n) for n in re.findall(r"\d+", clause)}


def _owner_expressed(instruction: str, *, verbs: tuple[str, ...], negative: re.Pattern, wanted: set[int]) -> bool:
    """自然人说话就执行：子句里有明确序号时要求与目标对齐；没有任何序号时按意图执行。

    自动轮次（instruction 为空）不会命中，避免模型自行冻结/解冻。
    """
    text = re.sub(r"[ \t\u3000]", "", instruction or "")
    if not text:
        return False
    wanted = {n for n in wanted if n}
    for clause in _split_clauses(text):
        if not _clause_is_request(clause, verbs=verbs, negative=negative):
            continue
        nums = _clause_numbers(clause)
        if not nums:
            return True
        if nums & wanted:
            return True
    return False


def _owner_said_freeze(instruction: str, serial: int, slot: int) -> bool:
    return _owner_expressed(
        instruction, verbs=FREEZE_VERBS, negative=_FREEZE_NEGATION, wanted={slot, serial},
    )


def _owner_said_release(instruction: str, serial: int, slot: int) -> bool:
    return _owner_expressed(
        instruction, verbs=RELEASE_VERBS, negative=_RELEASE_NEGATION, wanted={slot, serial},
    )


@with_goal_lock
def _stop(db, user, goal_id, args, instruction, settings, transport):
    serial = args.get("serial")
    reason = args.get("reason")
    if not serial or not isinstance(reason, str) or not 0 < len(reason.strip()) <= 500:
        raise ValueError("须指定实验序号及 1 至 500 字停止原因")
    db.expire_all()
    goal = goals.get_owned_goal(db, user, goal_id)
    exp = db.scalar(select(Experiment).filter_by(goal_id=goal.id, serial=serial))
    if exp is None:
        raise ValueError("当前目标中未找到实验")
    if exp.state != "running":
        return exp.state == "interrupted", f"实验 #{serial} 状态为 {exp.state}，未再次停止", ""
    goals.intervene(db, user, goal_id, {
        "action": "halt_selected", "experiment_ids": [exp.id], "reason": reason.strip(), "freeze": False,
        # 停止动作只负责停实验并释放槽位；补位交给后续调度 tick，
        # 避免协调者停止实验时被补位模型的超时/失败误判为停止失败。
        "refill": False,
    }, settings=settings, transport=transport)
    db.refresh(exp)
    stopped_slots = experiment_slot_indices(exp)
    stopped_slot_text = "槽位 " + "、".join(str(x) for x in stopped_slots) if len(stopped_slots) > 1 else f"槽位 {exp.slot}"
    summary = f"实验 #{serial} 已中断，{stopped_slot_text} 已释放（不冻结，可由后续实验复用）"
    if exp.env_id or exp.remote_dir:
        summary += "；远端取消命令已执行" if exp.remote_status == "cancelled" else "；远端取消未确认，请人工核查"
    from app.services import ops as ops_svc

    ops_svc.record_event(
        db, category="dispatch", action="coordinator.stop_experiment", status="ok", actor="coordinator",
        firm_id=goal.firm_id, project_id=goal.project_id, goal_id=goal.id,
        summary=f"协调者停止实验 #{serial}：{reason.strip()[:120]}",
        detail={"goal_id": goal.id, "serial": serial, "slot": exp.slot, "slots": stopped_slots, "reason": reason.strip()[:200]},
    )
    db.commit()
    return True, summary, ""


@with_goal_lock
def _release_slot(db, user, goal_id, args, instruction):
    serial = args.get("serial")
    if not serial:
        raise ValueError("请指定实验序号")
    db.expire_all()
    goal = goals.get_owned_goal(db, user, goal_id)
    exp = db.scalar(select(Experiment).filter_by(goal_id=goal.id, serial=serial))
    if exp is None:
        raise ValueError("当前目标中未找到实验")
    exp_slots = experiment_slot_indices(exp)
    held = list(goal.held or [])
    frozen_slots = [s for s in exp_slots if s in held]
    if not frozen_slots:
        slot_text = "、".join(str(s) for s in exp_slots) if len(exp_slots) > 1 else str(exp.slot)
        return True, f"槽位 {slot_text}（实验 #{serial}）当前未冻结", ""
    for s in frozen_slots:
        held.remove(s)
    goal.held = sorted(held)
    if not goal.held and goal.state == "干预中":
        goal.state = "研究中"
    reason = str(args.get("reason") or "").strip()[:200]
    slot_text = "、".join(str(s) for s in frozen_slots)
    goals._log(goal, f"协调者解除槽位冻结 · 实验 #{serial} · 槽位 {slot_text}" + (f" · 原因：{reason}" if reason else ""))
    db.add(AuditLog(
        firm_id=goal.firm_id, user_id=user.id, action="goal.coordinator.release_slot",
        detail={"goal_id": goal.id, "serial": serial, "slot": exp.slot, "slots": frozen_slots},
    ))
    from app.services import ops as ops_svc

    ops_svc.record_event(
        db, category="dispatch", action="coordinator.release_slot", status="ok", actor="coordinator",
        firm_id=goal.firm_id, project_id=goal.project_id, goal_id=goal.id,
        summary=f"协调者解冻槽位 {slot_text}（实验 #{serial}）" + (f" · 原因：{reason}" if reason else ""),
        detail={"goal_id": goal.id, "serial": serial, "slot": exp.slot, "slots": frozen_slots, "reason": reason},
    )
    db.commit()
    goals._publish(goal.firm_id, "goal.updated", goal.id)
    return True, f"已解除实验 #{serial} 对应槽位 {slot_text} 的冻结；后续实验会按并发自动补位", ""


SCHEDULE_MIN_SECONDS = 30
SCHEDULE_MAX_SECONDS = 604800
SCHEDULE_MESSAGE_MAX_CHARS = 2000


def _schedule_message(db, goal, args):
    """协调者给自己设的定时提醒：只登记不等待，到点由后台任务投递回本目标协调者对话。"""
    if goal.state != "研究中":
        raise ValueError(f"目标当前状态为 {goal.state}，只有「研究中」的目标可以设置定时消息")
    delay = args.get("delay_seconds")
    if type(delay) is not int or not SCHEDULE_MIN_SECONDS <= delay <= SCHEDULE_MAX_SECONDS:
        raise ValueError("delay_seconds 须为 30 至 604800 之间的整数秒")
    message = args.get("message")
    if not isinstance(message, str) or not 0 < len(message.strip()) <= SCHEDULE_MESSAGE_MAX_CHARS:
        raise ValueError("message 须为 1 至 2000 字的提醒内容")
    row = scheduled_messages.schedule(db, goal, message.strip(), delay)
    db.commit()
    due_at = local_str(row.due_at) or ""
    minutes = max(1, int(round(delay / 60)))
    return (
        True,
        f"已设置定时消息：{due_at}（约 {minutes} 分钟后），编号 #{row.id}；可用 cancel_scheduled_message 取消",
        json.dumps({"id": row.id, "due_at": due_at, "delay_seconds": delay}, ensure_ascii=False),
    )


def _list_scheduled_messages(db, goal_id, args):
    include_done = args.get("include_done")
    if include_done is None:
        include_done = False
    if not isinstance(include_done, bool):
        raise ValueError("include_done 必须是布尔值")
    data = scheduled_messages.list_messages(db, goal_id, include_done)
    db.commit()
    return True, "定时消息列表", json.dumps(data, ensure_ascii=False)


def _cancel_scheduled_message(db, goal_id, args):
    message_id = args.get("message_id")
    if type(message_id) is not int or message_id < 1:
        raise ValueError("message_id 必须为正整数")
    row = scheduled_messages.cancel(db, goal_id, message_id)
    db.commit()
    due_at = local_str(row.due_at) or ""
    return True, f"已取消定时消息 #{row.id}（原定 {due_at}）", ""


TODO_MAX_CHARS = 2000


def _record_todo_event(db, goal, action, summary, detail):
    from app.services import ops as ops_svc

    ops_svc.record_event(
        db, category="chat", action=action, status="ok", actor="coordinator",
        firm_id=goal.firm_id, project_id=goal.project_id, goal_id=goal.id,
        summary=summary, detail=detail,
    )


def _add_todo(db, user, goal_id, args):
    """向目标待办清单添加一条待办（goal 级共享，跨会话可见）。"""
    db.expire_all()
    goal = goals.get_owned_goal(db, user, goal_id)
    content = args.get("content")
    if not isinstance(content, str) or not content.strip():
        raise ValueError("content 不能为空：请用一句话简明描述要做什么")
    content = content.strip()[:TODO_MAX_CHARS]
    max_sort = db.scalar(
        select(func.max(CoordinatorTodo.sort_id)).where(CoordinatorTodo.goal_id == goal.id)
    )
    todo = CoordinatorTodo(
        firm_id=goal.firm_id,
        goal_id=goal.id,
        user_id=user.id,
        content=content,
        status="pending",
        sort_id=(max_sort or 0) + 1,
    )
    db.add(todo)
    db.flush()
    total_pending = db.scalar(
        select(func.count()).select_from(CoordinatorTodo).where(
            CoordinatorTodo.goal_id == goal.id, CoordinatorTodo.status == "pending"
        )
    ) or 0
    _record_todo_event(
        db, goal, "coordinator.todo.add",
        f"协调者添加待办：{content[:120]}",
        {"goal_id": goal.id, "todo_id": todo.id, "content": content[:200]},
    )
    db.commit()
    return (
        True,
        f"已添加待办 #{todo.id}（当前待完成 {total_pending} 条）",
        json.dumps({"ok": True, "todo": _todo_dto(todo), "total_pending": int(total_pending)}, ensure_ascii=False),
    )


def _update_todo(db, user, goal_id, args):
    """更新待办状态/内容：todo_id 必须存在于本目标，否则报错（跨目标 todo_id 一律拒绝）。"""
    db.expire_all()
    goal = goals.get_owned_goal(db, user, goal_id)
    todo_id = args.get("todo_id")
    if type(todo_id) is not int or todo_id < 1:
        raise ValueError("todo_id 必须为正整数")
    todo = db.scalar(
        select(CoordinatorTodo).where(
            CoordinatorTodo.id == todo_id, CoordinatorTodo.goal_id == goal.id
        )
    )
    if todo is None:
        raise ValueError(f"待办不存在：本目标清单中没有 #{todo_id}")
    status = args.get("status")
    content = args.get("content")
    if status is None and content is None:
        raise ValueError("status 与 content 至少提供一个")
    if status is not None and status not in ("pending", "done", "cancelled"):
        raise ValueError("status 只能是 pending、done 或 cancelled")
    updates = []
    if status is not None:
        todo.status = status
        updates.append(f"状态改为 {status}")
    if content is not None:
        if not content.strip():
            raise ValueError("content 不能为空：如需移除待办请改用 cancelled 状态")
        todo.content = content.strip()[:TODO_MAX_CHARS]
        updates.append("内容已改写")
    _record_todo_event(
        db, goal, "coordinator.todo.update",
        f"协调者更新待办 #{todo.id}：{'、'.join(updates) or '无变更'}",
        {"goal_id": goal.id, "todo_id": todo.id, "status": todo.status},
    )
    db.commit()
    return (
        True,
        f"已更新待办 #{todo.id}：{'、'.join(updates) or '无变更'}",
        json.dumps({"ok": True, "todo": _todo_dto(todo)}, ensure_ascii=False),
    )


# ---------- 研究假设账本 ----------
HYPOTHESIS_STATUSES = ("open", "testing", "supported", "refuted", "inconclusive", "dropped")
HYPOTHESIS_CONCLUDE_STATUSES = ("supported", "refuted", "inconclusive", "dropped")
HYPOTHESIS_RELATIONS = ("tests", "control", "ablation")
HYPOTHESIS_STATEMENT_MAX = 300
HYPOTHESIS_RATIONALE_MAX = 2000
HYPOTHESIS_CONCLUSION_MAX = 1000
HYPOTHESIS_CODE_MAX = 16
PREDICTED_OPS = (">=", "<=", ">", "<")
# 每目标未结论（open/testing）假设上限 30 条；全部状态合计上限 100 条
HYPOTHESIS_MAX_ACTIVE = 30
HYPOTHESIS_MAX_TOTAL = 100
# 上下文里的紧凑账本上限（字符数）
HYPOTHESIS_LEDGER_MAX_CHARS = 1500
HYPOTHESIS_LEDGER_CONCLUDED_LIMIT = 10
HYPOTHESIS_LEDGER_REFUTED_LIMIT = 5


def _statement_key(text: str) -> str:
    """statement 去重用的简单规范化：去掉全部空白并转小写。"""
    return re.sub(r"\s+", "", str(text or "")).lower()


def _normalize_predicted(raw) -> dict | None:
    """校验并规范化 predicted：{metric, op, target, test_set}；None 表示不设预期。"""
    if raw is None:
        return None
    if not isinstance(raw, dict):
        raise ValueError("predicted 必须是对象（metric/op/target/test_set）")
    metric = raw.get("metric")
    if not isinstance(metric, str) or not metric.strip():
        raise ValueError("predicted.metric 不能为空")
    op = raw.get("op")
    if op not in PREDICTED_OPS:
        raise ValueError("predicted.op 只能是 >=、<=、> 或 <")
    target = raw.get("target")
    if isinstance(target, bool) or not isinstance(target, (int, float)):
        raise ValueError("predicted.target 必须是数值")
    test_set = raw.get("test_set")
    if test_set is None:
        test_set = ""
    if not isinstance(test_set, str):
        raise ValueError("predicted.test_set 必须是字符串")
    return {
        "metric": metric.strip()[:120],
        "op": op,
        "target": target,
        "test_set": test_set.strip()[:120],
    }


def _normalize_hypothesis_code(raw, goal_id: int, db) -> str:
    """校验用户指定的 code：非空、≤16 字符、目标内唯一。"""
    code = str(raw or "").strip()
    if not code or len(code) > HYPOTHESIS_CODE_MAX:
        raise ValueError(f"code 须为 1 至 {HYPOTHESIS_CODE_MAX} 个字符")
    exists = db.scalar(
        select(Hypothesis.id).where(Hypothesis.goal_id == goal_id, Hypothesis.code == code)
    )
    if exists is not None:
        raise ValueError(f"假设编号 {code} 已存在，请换一个编号或留空自动生成")
    return code


def _next_hypothesis_code(db, goal_id: int) -> str:
    """生成下一个 H{n} 编号：取已有 H 数字编号最大值 +1，并避开已占用的编号。"""
    used = set(db.scalars(select(Hypothesis.code).where(Hypothesis.goal_id == goal_id)).all())
    max_n = 0
    for code in used:
        m = re.fullmatch(r"H(\d+)", str(code or ""))
        if m:
            max_n = max(max_n, int(m.group(1)))
    n = max_n + 1
    while f"H{n}" in used:
        n += 1
    return f"H{n}"


def _hypothesis_experiment_rows(db, goal, hypothesis_ids: list[int]) -> dict[int, list[dict]]:
    """批量取假设关联的实验（按实验序号升序）：{hypothesis_id: [{serial, relation, result, metrics, ...}]}。

    二期起每项另带自动判定字段：verdict（predicted_met/predicted_not_met/inconclusive/null）、
    verdict_note、verdict_metrics（含 repeats / has_control，假设级证据汇总可直接从这些行派生）；
    另带 state（completed 等，供 evidence 只统计已完成实验）。
    """
    out: dict[int, list[dict]] = {hid: [] for hid in hypothesis_ids}
    if not hypothesis_ids:
        return out
    names = metric_names(goal)
    rows = db.execute(
        select(HypothesisExperiment, Experiment)
        .join(Experiment, Experiment.id == HypothesisExperiment.experiment_id)
        .where(
            HypothesisExperiment.hypothesis_id.in_(hypothesis_ids),
            Experiment.goal_id == goal.id,
        )
        .order_by(Experiment.serial, HypothesisExperiment.id)
    ).all()
    for link, exp in rows:
        metrics: dict = {}
        if exp.metrics:
            metrics = {
                names[i]: exp.metrics[i] for i in range(min(len(names), len(exp.metrics)))
            }
        out.setdefault(link.hypothesis_id, []).append({
            "serial": exp.serial,
            "relation": link.relation,
            "state": exp.state or "",
            "result": exp.result or "",
            "metrics": metrics,
            "verdict": link.verdict,
            "verdict_note": link.verdict_note or "",
            "verdict_metrics": link.verdict_metrics,
        })
    return out


def _hypothesis_evidence(experiments: list[dict]) -> dict:
    """由关联实验行派生假设级证据：{repeats, has_control, met_count, not_met_count, recommended}。"""
    return hypothesis_eval.evidence_from_rows(experiments)


def _hypothesis_dto(hyp: Hypothesis, experiments: list[dict]) -> dict:
    """假设 DTO（字段名与前端约定一致）；evidence 为假设级自动证据汇总。"""
    return {
        "id": hyp.id,
        "code": hyp.code,
        "statement": hyp.statement,
        "rationale": hyp.rationale or "",
        "predicted": hyp.predicted,
        "status": hyp.status,
        "conclusion": hyp.conclusion or "",
        "concluded_by": hyp.concluded_by or "",
        "concluded_at": local_str(hyp.concluded_at) or "",
        "experiments": experiments,
        "evidence": _hypothesis_evidence(experiments),
        "created_at": local_str(hyp.created_at) or "",
        "updated_at": local_str(hyp.updated_at) or "",
    }


def _hypothesis_counts(rows: list[Hypothesis]) -> dict:
    counts = {s: 0 for s in HYPOTHESIS_STATUSES}
    for h in rows:
        if h.status in counts:
            counts[h.status] += 1
    return {"total": len(rows), **counts}


def hypotheses_overview(db, goal, *, status: str | None = None) -> dict:
    """本目标假设账本（按 id 升序）及计数；status 可选过滤列表，counts 始终统计全量。"""
    if status is not None and status not in HYPOTHESIS_STATUSES:
        raise ValueError(
            "status 只能是 open、testing、supported、refuted、inconclusive 或 dropped"
        )
    rows = db.scalars(
        select(Hypothesis).where(Hypothesis.goal_id == goal.id).order_by(Hypothesis.id)
    ).all()
    counts = _hypothesis_counts(rows)
    selected = [h for h in rows if status is None or h.status == status]
    linked = _hypothesis_experiment_rows(db, goal, [h.id for h in selected])
    items = [_hypothesis_dto(h, linked.get(h.id, [])) for h in selected]
    # 顶层同时给出 counts 与各状态计数，兼容工具侧「顶层统计」的读取方式
    return {"hypotheses": items, "counts": counts, **counts}


def _clip_chars(text: str, limit: int) -> str:
    text = str(text or "")
    return text if len(text) <= limit else text[: max(0, limit - 1)] + "…"


def compact_hypotheses_text(db, goal) -> str:
    """协调者/模型训练专家上下文用的紧凑假设账本（≤1500 字）。

    open/testing 全列；已结论的只列最近 10 条；另列最近若干已证伪 statement 摘要，避免重复提出。
    """
    rows = db.scalars(
        select(Hypothesis).where(Hypothesis.goal_id == goal.id).order_by(Hypothesis.id)
    ).all()
    counts = _hypothesis_counts(rows)
    header = (
        f"【假设账本】共 {counts['total']} 条：open {counts['open']} · testing {counts['testing']} · "
        f"supported {counts['supported']} · refuted {counts['refuted']} · "
        f"inconclusive {counts['inconclusive']} · dropped {counts['dropped']}"
    )
    if not rows:
        return header + "\n尚无假设；可用 add_hypothesis 登记可检验假设。"
    active = [h for h in rows if h.status in ("open", "testing")]
    concluded = [h for h in rows if h.status not in ("open", "testing")]
    concluded.sort(key=lambda h: (h.concluded_at or h.updated_at or h.created_at), reverse=True)

    linked = _hypothesis_experiment_rows(db, goal, [h.id for h in rows])

    exp_labels = {
        "predicted_met": "满足", "predicted_not_met": "不满足", "inconclusive": "无法判定",
    }

    def exp_text(hyp: Hypothesis) -> str:
        items = linked.get(hyp.id, [])
        if not items:
            return "未关联实验"
        def one(e: dict) -> str:
            label = exp_labels.get(e.get("verdict") or "")
            return f"#{e['serial']} {e['relation']}" + (f"[{label}]" if label else "")
        return "、".join(one(e) for e in items[:8]) + (
            f" 等 {len(items)} 个" if len(items) > 8 else ""
        )

    def evidence_text(hyp: Hypothesis) -> str:
        ev = _hypothesis_evidence(linked.get(hyp.id, []))
        if ev["recommended"] == hypothesis_eval.VERDICT_NEEDS_MORE_DATA:
            reason = "无对照" if not ev["has_control"] else f"仅 {ev['repeats']} 个验证实验"
            return f"｜证据：{ev['repeats']} 验证实验/{'有' if ev['has_control'] else '无'}对照（{reason}）"
        return f"｜证据充分，自动推荐 {ev['recommended']}"

    def predicted_text(hyp: Hypothesis) -> str:
        p = hyp.predicted
        if not isinstance(p, dict) or not p.get("metric"):
            return ""
        tail = f" @ {p.get('test_set')}" if p.get("test_set") else ""
        return f"｜预测：{p.get('metric')} {p.get('op')} {p.get('target')}{tail}"

    lines: list[str] = [header]
    omitted = 0
    if active:
        lines.append("进行中/待验证（open/testing）：")
        for h in active:
            ev = _hypothesis_evidence(linked.get(h.id, []))
            line = (
                f"- {h.code} [{h.status}] {_clip_chars(h.statement, 90)}"
                f"{predicted_text(h)}{evidence_text(h)}｜实验：{exp_text(h)}"
            )
            if ev["recommended"] == hypothesis_eval.VERDICT_NEEDS_MORE_DATA:
                line += " (需补证据)"
            if h.rationale:
                line += f"｜依据：{_clip_chars(h.rationale, 40)}"
            lines.append(line)
    if concluded:
        lines.append(f"最近结论（最多 {HYPOTHESIS_LEDGER_CONCLUDED_LIMIT} 条）：")
        for h in concluded[:HYPOTHESIS_LEDGER_CONCLUDED_LIMIT]:
            line = (
                f"- {h.code} [{h.status}] {_clip_chars(h.statement, 70)}"
                f" → {_clip_chars(h.conclusion or '未填写结论', 60)}｜实验：{exp_text(h)}"
            )
            lines.append(line)
    refuted = [h for h in concluded if h.status == "refuted"]
    if refuted:
        lines.append("已证伪（避免重复提出同一方向）：")
        for h in refuted[:HYPOTHESIS_LEDGER_REFUTED_LIMIT]:
            lines.append(f"- {h.code} {_clip_chars(h.statement, 70)}")

    # 逐行拼装并控制总长度（≤1500 字）；超出时保留前面的行并给出省略说明
    out: list[str] = []
    total = 0
    for idx, line in enumerate(lines):
        # 为可能的省略说明预留空间
        reserve = 24 if idx < len(lines) - 1 else 0
        if total + len(line) + 1 + reserve > HYPOTHESIS_LEDGER_MAX_CHARS:
            omitted = len(lines) - idx
            break
        out.append(line)
        total += len(line) + 1
    if omitted:
        note = f"…（其余 {omitted} 行已省略，详见 list_hypotheses）"
        if total + len(note) > HYPOTHESIS_LEDGER_MAX_CHARS:
            note = _clip_chars(note, max(1, HYPOTHESIS_LEDGER_MAX_CHARS - total))
        out.append(note)
    text = "\n".join(out)
    if len(text) > HYPOTHESIS_LEDGER_MAX_CHARS:
        text = text[: HYPOTHESIS_LEDGER_MAX_CHARS - 1] + "…"
    return text


def _record_hypothesis_event(db, goal, action, summary, detail, *, actor="coordinator"):
    """运维事件（goal.audit 可见）：假设类事件归入「对话与待办」类别。"""
    from app.services import ops as ops_svc

    ops_svc.record_event(
        db, category="chat", action=action, status="ok", actor=actor,
        firm_id=goal.firm_id, project_id=goal.project_id, goal_id=goal.id,
        summary=summary, detail=detail,
    )


def _create_hypothesis(
    db, goal, *, statement: str, rationale: str, predicted: dict | None, code: str | None,
    created_by: str, check_active: bool = True,
) -> tuple[Hypothesis, bool]:
    """新建假设（不提交）：返回 (hypothesis, duplicate)。重复 statement 时返回已存在的那条。"""
    key = _statement_key(statement)
    existing_rows = db.scalars(
        select(Hypothesis).where(Hypothesis.goal_id == goal.id).order_by(Hypothesis.id)
    ).all()
    for h in existing_rows:
        if _statement_key(h.statement) == key:
            return h, True
    if len(existing_rows) >= HYPOTHESIS_MAX_TOTAL:
        raise ValueError(f"假设数量已达上限（每目标最多 {HYPOTHESIS_MAX_TOTAL} 条）")
    active_count = sum(1 for h in existing_rows if h.status in ("open", "testing"))
    if check_active and active_count >= HYPOTHESIS_MAX_ACTIVE:
        raise ValueError(
            f"未结论假设数量已达上限（每目标最多 {HYPOTHESIS_MAX_ACTIVE} 条 open/testing，"
            "请先给已有假设下结论）"
        )
    if code:
        hyp_code = _normalize_hypothesis_code(code, goal.id, db)
    else:
        hyp_code = _next_hypothesis_code(db, goal.id)
    hyp = Hypothesis(
        firm_id=goal.firm_id,
        goal_id=goal.id,
        code=hyp_code,
        statement=statement,
        rationale=rationale,
        predicted=predicted,
        status="open",
        conclusion="",
        concluded_by="",
        concluded_at=None,
        created_by=created_by,
    )
    db.add(hyp)
    db.flush()
    return hyp, False


def _add_hypothesis(db, user, goal_id, args):
    """向目标假设账本登记一条假设；规范化后 statement 重复时返回已有 id。"""
    db.expire_all()
    goal = goals.get_owned_goal(db, user, goal_id)
    statement = args.get("statement")
    if not isinstance(statement, str) or not statement.strip():
        raise ValueError("statement 不能为空：请用一句话写清可检验假设")
    statement = statement.strip()
    if len(statement) > HYPOTHESIS_STATEMENT_MAX:
        raise ValueError(f"statement 不能超过 {HYPOTHESIS_STATEMENT_MAX} 字")
    rationale = args.get("rationale")
    if not isinstance(rationale, str) or not rationale.strip():
        raise ValueError("rationale 不能为空：请写明依据（已有实验号/观察/文献）")
    rationale = rationale.strip()
    if len(rationale) > HYPOTHESIS_RATIONALE_MAX:
        raise ValueError(f"rationale 不能超过 {HYPOTHESIS_RATIONALE_MAX} 字")
    predicted = _normalize_predicted(args.get("predicted"))
    raw_code = args.get("code")
    if raw_code is not None and not isinstance(raw_code, str):
        raise ValueError("code 必须是字符串")
    hyp, duplicate = _create_hypothesis(
        db, goal, statement=statement, rationale=rationale, predicted=predicted,
        code=raw_code, created_by="coordinator",
    )
    if not duplicate:
        goals._log(goal, f"协调者登记假设 {hyp.code}：{_clip_chars(hyp.statement, 80)}")
        _record_hypothesis_event(
            db, goal, "coordinator.hypothesis.add",
            f"协调者登记假设 {hyp.code}：{_clip_chars(hyp.statement, 120)}",
            {"goal_id": goal.id, "hypothesis_id": hyp.id, "code": hyp.code},
        )
        db.commit()
        goals._publish(goal.firm_id, "goal.updated", goal.id)
        dto = _hypothesis_dto(hyp, [])
        return (
            True,
            f"已登记假设 {hyp.code}（当前共 {len(_hypothesis_rows(db, goal))} 条）",
            json.dumps(
                {"ok": True, "id": dto["id"], "code": dto["code"], "hypothesis": dto, "duplicate": False},
                ensure_ascii=False,
            ),
        )
    dto = _hypothesis_dto(hyp, _hypothesis_experiment_rows(db, goal, [hyp.id]).get(hyp.id, []))
    db.commit()
    return (
        True,
        f"假设已存在（{hyp.code}），未重复登记；如需调整请用 update_hypothesis",
        json.dumps(
            {"ok": True, "id": dto["id"], "code": dto["code"], "hypothesis": dto, "duplicate": True},
            ensure_ascii=False,
        ),
    )


def _hypothesis_rows(db, goal) -> list[Hypothesis]:
    return db.scalars(
        select(Hypothesis).where(Hypothesis.goal_id == goal.id).order_by(Hypothesis.id)
    ).all()


def _get_hypothesis(db, goal, raw_id) -> Hypothesis:
    if type(raw_id) is not int or raw_id < 1:
        raise ValueError("hypothesis_id 必须为正整数")
    hyp = db.scalar(
        select(Hypothesis).where(Hypothesis.id == raw_id, Hypothesis.goal_id == goal.id)
    )
    if hyp is None:
        raise ValueError(f"假设不存在：本目标账本中没有 #{raw_id}")
    return hyp


def _update_hypothesis(db, user, goal_id, args):
    """修订假设内容：仅 status∈{open, testing} 且尚未关联任何实验时允许。"""
    db.expire_all()
    goal = goals.get_owned_goal(db, user, goal_id)
    hyp = _get_hypothesis(db, goal, args.get("hypothesis_id"))
    if hyp.status not in ("open", "testing"):
        raise ValueError(f"假设 {hyp.code} 已结论（status={hyp.status}），不可修改；如需新方向请用 add_hypothesis")
    link_count = db.scalar(
        select(func.count()).select_from(HypothesisExperiment).where(
            HypothesisExperiment.hypothesis_id == hyp.id
        )
    ) or 0
    if link_count:
        raise ValueError(f"假设 {hyp.code} 已关联 {int(link_count)} 个实验，不可修改；如需调整请另建新假设")
    has_statement = "statement" in args
    has_rationale = "rationale" in args
    has_predicted = "predicted" in args
    if not (has_statement or has_rationale or has_predicted):
        raise ValueError("至少提供 statement、rationale、predicted 之一")
    updates: list[str] = []
    if has_statement:
        statement = args.get("statement")
        if not isinstance(statement, str) or not statement.strip():
            raise ValueError("statement 不能为空")
        statement = statement.strip()
        if len(statement) > HYPOTHESIS_STATEMENT_MAX:
            raise ValueError(f"statement 不能超过 {HYPOTHESIS_STATEMENT_MAX} 字")
        key = _statement_key(statement)
        others = db.scalars(
            select(Hypothesis).where(Hypothesis.goal_id == goal.id, Hypothesis.id != hyp.id)
        ).all()
        for other in others:
            if _statement_key(other.statement) == key:
                raise ValueError(f"与已有假设 {other.code} 重复，未修改 statement")
        hyp.statement = statement
        updates.append("statement")
    if has_rationale:
        rationale = args.get("rationale")
        if not isinstance(rationale, str) or not rationale.strip():
            raise ValueError("rationale 不能为空")
        rationale = rationale.strip()
        if len(rationale) > HYPOTHESIS_RATIONALE_MAX:
            raise ValueError(f"rationale 不能超过 {HYPOTHESIS_RATIONALE_MAX} 字")
        hyp.rationale = rationale
        updates.append("rationale")
    if has_predicted:
        hyp.predicted = _normalize_predicted(args.get("predicted"))
        updates.append("predicted")
    hyp.updated_at = utcnow()
    goals._log(goal, f"协调者修订假设 {hyp.code}：{'、'.join(updates)}")
    _record_hypothesis_event(
        db, goal, "coordinator.hypothesis.update",
        f"协调者修订假设 {hyp.code}：{'、'.join(updates)}",
        {"goal_id": goal.id, "hypothesis_id": hyp.id, "code": hyp.code, "fields": updates},
    )
    db.commit()
    goals._publish(goal.firm_id, "goal.updated", goal.id)
    dto = _hypothesis_dto(hyp, _hypothesis_experiment_rows(db, goal, [hyp.id]).get(hyp.id, []))
    return (
        True,
        f"已修订假设 {hyp.code}：{'、'.join(updates)}",
        json.dumps({"ok": True, "hypothesis": dto}, ensure_ascii=False),
    )


def _link_experiment(db, user, goal_id, args):
    """把本目标的一条实验挂到假设下；假设 open → testing。"""
    db.expire_all()
    goal = goals.get_owned_goal(db, user, goal_id)
    hyp = _get_hypothesis(db, goal, args.get("hypothesis_id"))
    if hyp.status not in ("open", "testing"):
        raise ValueError(f"假设 {hyp.code} 已结论（status={hyp.status}），不能再关联新实验；请改用 add_hypothesis 派生的新假设")
    serial = args.get("serial")
    if type(serial) is not int or serial < 1:
        raise ValueError("serial 必须为正整数")
    relation = args.get("relation")
    if relation is None:
        relation = "tests"
    if relation not in HYPOTHESIS_RELATIONS:
        raise ValueError("relation 只能是 tests、control 或 ablation")
    exp = db.scalar(select(Experiment).where(Experiment.goal_id == goal.id, Experiment.serial == serial))
    if exp is None:
        raise ValueError(f"当前目标中未找到实验 #{serial}")
    link = db.scalar(
        select(HypothesisExperiment).where(
            HypothesisExperiment.hypothesis_id == hyp.id,
            HypothesisExperiment.experiment_id == exp.id,
        )
    )
    created = False
    relation_changed = False
    if link is None:
        link = HypothesisExperiment(
            hypothesis_id=hyp.id, experiment_id=exp.id, relation=relation, created_at=utcnow(),
        )
        db.add(link)
        db.flush()
        created = True
    elif link.relation != relation:
        link.relation = relation
        link.verdict = None
        link.verdict_note = ""
        link.verdict_metrics = None
        link.verdict_at = None
        relation_changed = True
    # 同期写入实验列与假设快照（首次关联或尚无快照时），旧数据补 snapshot
    if exp.hypothesis_id is None or exp.hypothesis_snapshot is None:
        exp.hypothesis_id = hyp.id
        exp.hypothesis_snapshot = hypothesis_eval.snapshot_for_hypothesis(hyp)
    previous_status = hyp.status
    if hyp.status == "open":
        hyp.status = "testing"
    if created or relation_changed or previous_status != hyp.status:
        hyp.updated_at = utcnow()
        goals._log(
            goal,
            f"假设 {hyp.code} 关联实验 #{serial}（{relation}）"
            + ("，状态 open→testing" if previous_status != hyp.status else ""),
        )
        _record_hypothesis_event(
            db, goal, "coordinator.hypothesis.link",
            f"假设 {hyp.code} 关联实验 #{serial}（{relation}）",
            {"goal_id": goal.id, "hypothesis_id": hyp.id, "serial": serial, "relation": relation,
             "created": created},
        )
    # 关联的是已完成实验（或关系变化 / 尚未判定过）：立即补算一次自动判定（不抛异常、不重复通知）
    verdict_info = None
    if exp.state == "completed" and (
        created or relation_changed or (link.verdict is None and link.verdict_at is None)
    ):
        evaluated = hypothesis_eval.evaluate_for_experiment(db, goal, exp) or {}
        for item in evaluated.get("links") or []:
            if item.get("hypothesis_id") == hyp.id:
                verdict_info = item
                break
    db.commit()
    goals._publish(goal.firm_id, "goal.updated", goal.id)
    dto = _hypothesis_dto(hyp, _hypothesis_experiment_rows(db, goal, [hyp.id]).get(hyp.id, []))
    action = "已关联" if created else "已存在关联"
    summary = (
        f"假设 {hyp.code} {action}实验 #{serial}（{relation}）"
        + ("，状态改为 testing" if previous_status != hyp.status else "")
    )
    payload = {"ok": True, "hypothesis": dto, "serial": serial, "relation": relation, "created": created,
               "status": hyp.status}
    if verdict_info is not None and verdict_info.get("verdict"):
        payload["verdict"] = verdict_info["verdict"]
        payload["verdict_note"] = verdict_info.get("note") or ""
        summary += f"；自动判定 {verdict_info['verdict']}"
    return (
        True,
        summary,
        json.dumps(payload, ensure_ascii=False),
    )


def _evidence_warning(evidence: dict) -> str:
    """证据不足（验证实验 < 2 或缺对照）时的一句话警告；证据充分返回空串。"""
    if evidence.get("recommended") != hypothesis_eval.VERDICT_NEEDS_MORE_DATA:
        return ""
    reasons = []
    if int(evidence.get("repeats") or 0) < hypothesis_eval.MIN_REPEATS:
        reasons.append(f"仅 {int(evidence.get('repeats') or 0)} 个验证实验")
    if not evidence.get("has_control"):
        reasons.append("缺少对照")
    why = "/".join(reasons) or "证据不足"
    return f"{why}，证据不足，建议补证据（start_experiment 补重复实验或挂 control 对照）或改为 inconclusive"


def _conclude_hypothesis_row(
    db, goal, hyp: Hypothesis, *, status: str, conclusion: str, concluded_by: str,
    next_hypothesis: str | None = None,
) -> tuple[Hypothesis, str, str, Hypothesis | None, bool]:
    """给假设写入结论（不提交）；返回 (hyp, warning, 关联实验数, 派生假设, 派生是否重复)。

    证据不足（已完成验证实验 < 2 或缺 relation=control 对照）时按 status 给 warning；
    协调者工具侧据此拒绝 supported/refuted，人工裁断（REST）不受限，仅回传 warning。
    """
    links = _hypothesis_experiment_rows(db, goal, [hyp.id]).get(hyp.id, [])
    evidence_count = len(links)
    evidence = _hypothesis_evidence(links)
    warning = _evidence_warning(evidence) if status in ("supported", "refuted") else ""
    hyp.status = status
    hyp.conclusion = conclusion
    hyp.concluded_by = concluded_by
    hyp.concluded_at = utcnow()
    hyp.updated_at = utcnow()
    derived: Hypothesis | None = None
    derived_duplicate = False
    if next_hypothesis:
        derived, derived_duplicate = _create_hypothesis(
            db, goal, statement=next_hypothesis,
            rationale=f"由假设 {hyp.code}（{status}）派生：{conclusion}",
            predicted=None, code=None, created_by=concluded_by, check_active=False,
        )
    return hyp, warning, str(evidence_count), derived, derived_duplicate


def _conclude_hypothesis(db, user, goal_id, args):
    """给假设下结论；supported/refuted 需要证据充分（≥2 个已完成验证实验且有 control 对照），
    证据不足直接拒绝（提示补实验或改用 inconclusive）；inconclusive/dropped 不受限；可派生新假设。"""
    db.expire_all()
    goal = goals.get_owned_goal(db, user, goal_id)
    hyp = _get_hypothesis(db, goal, args.get("hypothesis_id"))
    status = args.get("status")
    if status not in HYPOTHESIS_CONCLUDE_STATUSES:
        raise ValueError("status 只能是 supported、refuted、inconclusive 或 dropped")
    conclusion = args.get("conclusion")
    if not isinstance(conclusion, str) or not conclusion.strip():
        raise ValueError("conclusion 不能为空：请用一句话说明依据")
    conclusion = conclusion.strip()
    if len(conclusion) > HYPOTHESIS_CONCLUSION_MAX:
        raise ValueError(f"conclusion 不能超过 {HYPOTHESIS_CONCLUSION_MAX} 字")
    # 证据门槛（先校验参数格式，再校验证据，避免空 conclusion 的错误被证据提示掩盖）
    if status in ("supported", "refuted"):
        evidence = hypothesis_eval.hypothesis_evidence_summary(db, hyp)
        if evidence["recommended"] == hypothesis_eval.VERDICT_NEEDS_MORE_DATA:
            reasons = []
            if evidence["repeats"] < hypothesis_eval.MIN_REPEATS:
                reasons.append(f"验证实验 {evidence['repeats']}/{hypothesis_eval.MIN_REPEATS}")
            if not evidence["has_control"]:
                reasons.append("无 relation=control 对照")
            # 注意 execute 会把错误截断到 160 字：把补证据建议放在前面
            raise ValueError(
                f"证据不足，未结论：假设 {hyp.code} {'、'.join(reasons)}。"
                f"请用 start_experiment(hypothesis_code=\"{hyp.code}\") 补重复实验并挂 control 对照，"
                "或改用 inconclusive"
            )
    raw_next = args.get("next_hypothesis")
    next_statement = ""
    if raw_next is not None:
        if not isinstance(raw_next, str):
            raise ValueError("next_hypothesis 必须是字符串")
        next_statement = raw_next.strip()
        if len(next_statement) > HYPOTHESIS_STATEMENT_MAX:
            raise ValueError(f"next_hypothesis 不能超过 {HYPOTHESIS_STATEMENT_MAX} 字")
    hyp, warning, evidence_count, derived, derived_duplicate = _conclude_hypothesis_row(
        db, goal, hyp, status=status, conclusion=conclusion, concluded_by="coordinator",
        next_hypothesis=next_statement or None,
    )
    goals._log(
        goal,
        f"协调者结论假设 {hyp.code}：{status} · {_clip_chars(conclusion, 80)}"
        + (f" · 派生 {derived.code}" if derived is not None else ""),
    )
    _record_hypothesis_event(
        db, goal, "coordinator.hypothesis.conclude",
        f"协调者结论假设 {hyp.code}：{status} · {_clip_chars(conclusion, 100)}",
        {"goal_id": goal.id, "hypothesis_id": hyp.id, "code": hyp.code, "status": status,
         "evidence_count": int(evidence_count), "warning": warning,
         "next_hypothesis_code": derived.code if derived is not None else ""},
    )
    db.commit()
    goals._publish(goal.firm_id, "goal.updated", goal.id)
    dto = _hypothesis_dto(hyp, _hypothesis_experiment_rows(db, goal, [hyp.id]).get(hyp.id, []))
    payload: dict = {
        "ok": True, "hypothesis": dto, "evidence_count": int(evidence_count),
        "warning": warning, "status": hyp.status, "conclusion": hyp.conclusion,
    }
    if derived is not None:
        payload["next_hypothesis"] = _hypothesis_dto(
            derived, _hypothesis_experiment_rows(db, goal, [derived.id]).get(derived.id, [])
        )
        payload["next_code"] = derived.code
        payload["next_hypothesis_code"] = derived.code
        payload["next_duplicate"] = derived_duplicate
    summary = f"已结论假设 {hyp.code}：{status}"
    if warning:
        summary += f"（{warning}）"
    if derived is not None:
        summary += f"；已派生新假设 {derived.code}" + ("（已存在）" if derived_duplicate else "")
    return True, summary, json.dumps(payload, ensure_ascii=False)


def conclude_hypothesis_by_user(db, goal, hypothesis_id, status: str, conclusion: str, user):
    """人工裁断（REST）：写 Hypothesis、goal.log、AuditLog 与运维事件；调用方负责提交/发布。

    人工裁断不受证据门槛限制（人是最终裁决），返回 (hyp, evidence_warning)：证据不足时
    warning 非空，由 REST 写入 DTO 的 evidence_warning 供前端提示。
    """
    hyp = _get_hypothesis(db, goal, hypothesis_id)
    if status not in HYPOTHESIS_CONCLUDE_STATUSES:
        raise ValueError("status 只能是 supported、refuted、inconclusive 或 dropped")
    if not isinstance(conclusion, str) or not conclusion.strip():
        raise ValueError("conclusion 不能为空：请用一句话说明裁断依据")
    conclusion = conclusion.strip()
    if len(conclusion) > HYPOTHESIS_CONCLUSION_MAX:
        raise ValueError(f"conclusion 不能超过 {HYPOTHESIS_CONCLUSION_MAX} 字")
    # 人工裁断是最终裁决：证据不足不拒绝，只在 evidence_warning 里提示（前端展示）
    hyp, warning, evidence_count, _derived, _dup = _conclude_hypothesis_row(
        db, goal, hyp, status=status, conclusion=conclusion,
        concluded_by=f"user:{user.id}",
    )
    goals._log(
        goal,
        f"用户裁断假设 {hyp.code}：{status} · {_clip_chars(conclusion, 80)}"
        + (f" · {warning}" if warning else ""),
    )
    db.add(AuditLog(
        firm_id=goal.firm_id, user_id=user.id, action="goal.hypothesis.conclude",
        detail={"goal_id": goal.id, "hypothesis_id": hyp.id, "code": hyp.code,
                "status": status, "conclusion": _clip_chars(conclusion, 300),
                "evidence_warning": warning},
    ))
    _record_hypothesis_event(
        db, goal, "goal.hypothesis.conclude",
        f"用户裁断假设 {hyp.code}：{status} · {_clip_chars(conclusion, 100)}",
        {"goal_id": goal.id, "hypothesis_id": hyp.id, "code": hyp.code, "status": status,
         "evidence_count": int(evidence_count), "user_id": user.id, "evidence_warning": warning},
        actor="user",
    )
    return hyp, warning


def _send_experiment_message(db, goal, args):
    """协调者给执行者 Agent 发送纠偏消息：默认插队，支持排队；每实验有总量上限。"""
    serial = args.get("serial")
    raw_text = args.get("text")
    if type(serial) is not int or serial < 1:
        raise ValueError("serial 必须为正整数")
    if not isinstance(raw_text, str) or not raw_text.strip():
        raise ValueError("text 不能为空")
    text = raw_text.strip()
    if len(text) > 2000:
        raise ValueError("text 不能超过 2000 字")
    mode = str(args.get("mode") or "steer").strip().lower()
    if mode not in ("steer", "queue"):
        raise ValueError("mode 只能是 steer 或 queue")
    db.expire_all()
    exp = db.scalar(select(Experiment).filter_by(goal_id=goal.id, serial=serial))
    if exp is None:
        raise ValueError(f"当前目标中未找到实验 #{serial}")
    block = experiment_trace.coordinator_message_block_reason(db, exp.id)
    if block:
        raise ValueError(f"无法向实验 #{serial} 的执行者 Agent 发送消息：{block}")
    used = experiment_trace.coordinator_message_count(db, exp.id)
    limit = experiment_trace.COORDINATOR_MESSAGE_LIMIT
    if used >= limit:
        raise ValueError(
            f"实验 #{serial} 的协调者消息已达上限（{limit} 条）：请不要再继续纠偏，"
            "直接评估并停止当前实验，然后重新派发一个新实验"
        )
    try:
        if mode == "steer":
            res = experiment_trace.steer_message(db, exp.id, text, sender="coordinator")
        else:
            res = experiment_trace.post_message(db, exp.id, text, sender="coordinator")
    except HTTPException as exc:
        raise ValueError(
            f"无法向实验 #{serial} 的执行者 Agent 发送消息：{getattr(exc, 'detail', exc)}"
        ) from exc
    seq = int(res.get("seq") or 0)
    steered = bool(res.get("steered"))
    waiting_start = bool(res.get("waiting_start"))
    goals._log(
        goal,
        f"协调者向实验 #{serial} 执行者 Agent 发送纠偏消息（{'插队' if steered else mode}）：{_clip_chars(text, 80)}",
    )
    db.commit()
    from app.services import ops as ops_svc

    ops_svc.record_event(
        db, category="dispatch", action="coordinator.send_experiment_message", status="ok",
        actor="coordinator", firm_id=goal.firm_id, project_id=goal.project_id, goal_id=goal.id,
        summary=(
            f"协调者向实验 #{serial} 执行者 Agent 发送纠偏消息"
            f"（{'插队' if steered else ('等待启动' if waiting_start else '排队')}）"
        ),
        detail={"goal_id": goal.id, "serial": serial, "seq": seq, "mode": mode,
                "steered": steered, "waiting_start": waiting_start, "used": used + 1, "limit": limit},
    )
    db.commit()
    payload = {
        "ok": True, "serial": serial, "seq": seq, "mode": mode,
        "steered": steered, "queued": True, "waiting_start": waiting_start,
        "sender": "coordinator", "used": used + 1, "limit": limit,
    }
    summary = f"已向实验 #{serial} 的执行者 Agent 发送纠偏消息"
    if steered:
        summary += "（已插队，将在当前步骤检查点立即处理）"
    elif waiting_start:
        summary += "（实验仍在准备阶段，执行者启动后会先处理这条消息）"
    elif mode == "queue":
        summary += "（排队，执行者下一轮模型请求前处理）"
    else:
        summary += "（已入队）"
    return True, summary, json.dumps(payload, ensure_ascii=False)


@with_goal_lock
def _freeze_slot(db, user, goal_id, args, instruction):
    serial = args.get("serial")
    slot = args.get("slot")
    if not serial and not slot:
        raise ValueError("须指定槽位或实验序号")
    db.expire_all()
    goal = goals.get_owned_goal(db, user, goal_id)
    slots_to_freeze: list[int] = []
    if serial and not slot:
        exp = db.scalar(select(Experiment).filter_by(goal_id=goal.id, serial=serial))
        if exp is None:
            raise ValueError("当前目标中未找到实验")
        slots_to_freeze = experiment_slot_indices(exp)
    else:
        if not isinstance(slot, int) or slot < 1:
            raise ValueError("槽位必须为正整数")
        slots_to_freeze = [int(slot)]
    if not slots_to_freeze:
        raise ValueError("未找到可冻结的槽位")
    reason = str(args.get("reason") or "").strip()[:200]
    held_before = set(goal.held or [])
    newly = []
    for one_slot in slots_to_freeze:
        if one_slot in held_before:
            continue
        goals.freeze_slot(db, user, goal_id, int(one_slot), reason=reason)
        newly.append(int(one_slot))
    if not newly:
        slot_text = "、".join(str(s) for s in slots_to_freeze)
        raise ValueError(f"槽位 {slot_text} 已经冻结")
    from app.services import ops as ops_svc

    slot_text = "、".join(str(s) for s in newly)
    ops_svc.record_event(
        db, category="dispatch", action="coordinator.freeze_slot", status="ok", actor="coordinator",
        firm_id=goal.firm_id, project_id=goal.project_id, goal_id=goal.id,
        summary=f"协调者冻结槽位 {slot_text}" + (f" · 原因：{reason}" if reason else ""),
        detail={"goal_id": goal.id, "slot": newly[0], "slots": newly, "serial": serial, "reason": reason},
    )
    db.commit()
    return True, f"已冻结槽位 {slot_text}，该槽位不再自动派发；正在运行的实验不受影响", ""


SEED_DIRECTION_LIMITS = {"title": 120, "change": 2000, "hypothesis": 600, "rationale": 600, "risk": 400}


def _seed_direction(raw) -> dict | None:
    """协调者直接携带的实验方向：title 与 change 均非空才生效，其余字段可选并截断。

    direction 传了但缺字段时明确报错（而不是再调一次模型），让协调者补齐后立即重试。
    """
    if raw is None:
        return None
    if not isinstance(raw, dict):
        raise ValueError("direction 必须是对象（含 title 与 change）")
    title = str(raw.get("title") or "").strip()[:SEED_DIRECTION_LIMITS["title"]]
    change = str(raw.get("change") or "").strip()[:SEED_DIRECTION_LIMITS["change"]]
    if not title or not change:
        raise ValueError("direction 需要同时提供非空 title 与 change：平台将按此直接派发，不再请求模型")
    idea = {"title": title, "change": change}
    for key in ("hypothesis", "rationale", "risk"):
        text = str(raw.get(key) or "").strip()
        if text:
            idea[key] = text[:SEED_DIRECTION_LIMITS[key]]
    kind = raw.get("kind")
    if isinstance(kind, int) and not isinstance(kind, bool):
        idea["kind"] = kind
    return idea


def _start_experiment(db, user, goal_id, args, settings, transport, session_factory=None):
    """协调者显式派发：方向必须由协调者给出；只创建「准备中」实验并立即返回。

    工作区创建、执行者 Agent 改代码、远端提交都在后台线程完成（dispatch_jobs），
    不在 goal_lock 内跑模型或 SSH，其他目标操作不会被一次派发长时间阻塞。
    """
    from app.models import TrainingEnv
    from app.services import dispatch_jobs, llm_trace, sim
    from app.services.locks import goal_lock

    with goal_lock:
        db.expire_all()
        goal = goals.get_owned_goal(db, user, goal_id)
        if goal.state != "研究中":
            raise ValueError("目标当前不是研究中，无法派发")
        if controls.pending_action(goal.id):
            raise ValueError("目标有排队操作，请稍后再试")
        blocker = project_contract_blocker(goal.project)
        if blocker:
            # 契约门禁先于任何派发动作：自动暂停目标，不再请求协调者，也避免下一轮继续派发
            paused = pause_for_contract(db, goal, blocker)
            db.commit()
            return (
                True,
                f"未派发：{blocker}；目标已自动暂停，修复并重新校验训练契约后点击「恢复派发」",
                json.dumps({"added": 0, "blockers": [blocker], "paused": paused}, ensure_ascii=False),
            )
        try:
            seed_idea = _seed_direction(args.get("direction"))
        except ValueError as exc:
            raise ValueError(
                "未派发：start_experiment 需要 direction（title 与 change 必填），请先决定方向再派发"
            ) from exc
        if not seed_idea:
            raise ValueError("未派发：start_experiment 需要 direction（title 与 change 必填），请先决定方向再派发")
        # 可选：指向本目标已有假设编号（H1…），派发成功后自动建立 tests 关联
        link_hypothesis = None
        raw_hyp_code = args.get("hypothesis_code")
        if raw_hyp_code is not None:
            if not isinstance(raw_hyp_code, str) or not raw_hyp_code.strip():
                raise ValueError("未派发：hypothesis_code 必须是假设编号字符串（如 H2），或省略")
            hyp_code = raw_hyp_code.strip()
            link_hypothesis = db.scalar(
                select(Hypothesis).where(Hypothesis.goal_id == goal.id, Hypothesis.code == hyp_code)
            )
            if link_hypothesis is None:
                raise ValueError(f"未派发：本目标假设账本中没有 {hyp_code}，请先用 add_hypothesis 登记或省略 hypothesis_code")
            if link_hypothesis.status not in ("open", "testing"):
                raise ValueError(
                    f"未派发：假设 {hyp_code} 已结论（status={link_hypothesis.status}），不能再关联新实验；"
                    "请用 add_hypothesis 登记新假设"
                )
        default_gpu_count = sim.goal_gpu_count(goal)
        raw_gpu_count = args.get("gpu_count")
        if raw_gpu_count is None or raw_gpu_count == "":
            exp_gpu_count = default_gpu_count
        else:
            if isinstance(raw_gpu_count, bool) or not isinstance(raw_gpu_count, int):
                raise ValueError("gpu_count 必须是正整数")
            if raw_gpu_count < 1 or raw_gpu_count > default_gpu_count:
                raise ValueError(
                    f"gpu_count 需在 1–{default_gpu_count} 之间（本目标每实验 GPU 数上限 {default_gpu_count}）"
                )
            exp_gpu_count = int(raw_gpu_count)
        factory = session_factory or llm_trace.session_factory_for(db)
        if factory is None:
            raise ValueError("缺少数据库会话工厂，无法后台准备实验")
        project = goal.project
        exps = db.scalars(
            select(Experiment).where(Experiment.goal_id == goal.id).order_by(Experiment.serial)
        ).all()
        live = [e for e in exps if e.state == "running"]
        real_env = db.get(TrainingEnv, project.env_id) if project.env_id else None
        real = real_env is not None
        if project.env_id and real_env is None:
            sim._goal_log_insert(
                goal, f"项目绑定的训练环境 #{project.env_id} 已不存在，已回退为模拟模式", dedupe=True
            )
        limit = sim.dispatch_limit(goal, real, real_env)
        slot_choice = sim.dispatch_slot_group(goal, live, gpu_count=exp_gpu_count)
        if len(live) >= limit or slot_choice is None or (
            real and time.monotonic() < sim._REMOTE_DISPATCH_BACKOFF.get(goal.id, 0.0)
        ):
            blockers = dispatch_blockers(db, goal, settings, gpu_count=exp_gpu_count) or ["当前没有空闲槽位"]
            detail = "；".join(blockers)
            from app.services import ops as ops_svc

            ops_svc.record_event(
                db, category="dispatch", action="experiment.dispatch", status="error", actor="coordinator",
                firm_id=goal.firm_id, project_id=project.id, goal_id=goal.id,
                summary=f"未派发实验：{detail[:200]}",
                detail={"goal_id": goal.id, "blockers": blockers},
            )
            db.commit()
            payload = {"added": 0, "blockers": blockers}
            backoff = dispatch_backoff_state(goal.id)
            if backoff:
                payload.update(backoff)
            return True, f"未派发：{detail}", json.dumps(payload, ensure_ascii=False)
        # 重复实验组未派满时沿用组长方向，避免把同一组拆成不同改动
        repeat_leader = None
        repeat_members: list = []
        if sim.repeat_total(goal) > 1:
            group = sim._open_repeat_group(goal, exps)
            if group is not None:
                repeat_leader, repeat_members, _total = group
        if repeat_leader is not None:
            idea = dict(repeat_leader.idea or {})
        else:
            seed_kind = seed_idea.get("kind")
            # 与 fill_goal 的 seed 方向保持同一结构（action/kind 供报告与方向名使用）
            idea = {**seed_idea, "action": "dispatch", "kind": seed_kind if seed_kind is not None else "model"}
        slot = int(slot_choice["slot"])
        slots_now = list(slot_choice["slots"])
        devices_now = list(slot_choice["devices"])
        serial = goal.serial + 1
        exp = sim.create_experiment_row(
            db, goal, project, idea=idea, slots=slots_now, devices=devices_now, gpu_count=exp_gpu_count,
            serial=serial, real=real,
            real_env=real_env, exps=exps, repeat_leader=repeat_leader, repeat_members=repeat_members,
        )
        db.flush()
        exp_id = int(exp.id)
        firm_id = goal.firm_id
        if link_hypothesis is not None:
            existing_link = db.scalar(
                select(HypothesisExperiment).where(
                    HypothesisExperiment.hypothesis_id == link_hypothesis.id,
                    HypothesisExperiment.experiment_id == exp.id,
                )
            )
            if existing_link is None:
                db.add(HypothesisExperiment(
                    hypothesis_id=link_hypothesis.id, experiment_id=exp.id,
                    relation="tests", created_at=utcnow(),
                ))
            # 假设账本二期：实验列 + 派发时 predicted 快照（两处都写；关联表以 relation 为准）
            exp.hypothesis_id = link_hypothesis.id
            exp.hypothesis_snapshot = hypothesis_eval.snapshot_for_hypothesis(link_hypothesis)
            if link_hypothesis.status == "open":
                link_hypothesis.status = "testing"
            link_hypothesis.updated_at = utcnow()
        title = str(idea.get("title") or "").strip()
        sim._goal_log_insert(
            goal,
            f"开始准备 #{serial} → Agent {slot}"
            + (f"（槽位 {'、'.join(str(s) for s in slots_now)} · {exp_gpu_count} GPU）" if len(slots_now) > 1 else "")
            + (f" · 协调者指派「{title}」" if title else "")
            + (" · 沿用重复组方向" if repeat_leader is not None else "")
            + (f" · 关联假设 {link_hypothesis.code}" if link_hypothesis is not None else ""),
        )
        linked_code = link_hypothesis.code if link_hypothesis is not None else ""
        db.commit()

    # 锁外提交后台准备：工作区、执行者 Agent 与远端提交都不在 goal_lock 内执行
    dispatch_jobs.start_preparation(None, factory, exp_id, idea, settings, transport=transport)
    goals._publish(firm_id, "goal.updated", goal_id)
    payload = {"added": 1, "serials": [serial], "state": "preparing"}
    if exp_gpu_count > 1:
        payload["gpu_count"] = exp_gpu_count
    if linked_code:
        payload["hypothesis_code"] = linked_code
    return (
        True,
        f"已开始准备实验 #{serial}（准备中）" + (f"，已关联假设 {linked_code}" if linked_code else ""),
        json.dumps(payload, ensure_ascii=False),
    )



def _normalize_questions(raw) -> list[dict]:
    out: list[dict] = []
    for item in raw or []:
        if not isinstance(item, dict):
            continue
        question = str(item.get("question") or "").strip()
        if not question:
            continue
        options: list[dict] = []
        for opt in item.get("options") or []:
            if isinstance(opt, str) and opt.strip():
                options.append({"label": opt.strip()})
            elif isinstance(opt, dict) and str(opt.get("label") or "").strip():
                label = str(opt.get("label")).strip()
                desc = str(opt.get("description") or "").strip()
                options.append({"label": label, "description": desc} if desc else {"label": label})
        out.append({"id": f"q{len(out) + 1}", "question": question[:500], "options": options[:6]})
        if len(out) >= 6:
            break
    return out


def execute(db, user, goal_id, name, args, *, instruction="", settings=None, transport=None,
            stop_requested=None, session_factory=None):
    try:
        db.expire_all()
        goal = goals.get_owned_goal(db, user, goal_id)
        if name == "write_plan" and isinstance(args, dict) and "hypotheses" in args:
            # 假设单一事实源：假设统一记在假设账本；旧提示词/模型仍传计划 hypotheses 时忽略（不写入、不报错）
            args = {k: v for k, v in args.items() if k != "hypotheses"}
        if name not in FIELDS or args.keys() - FIELDS[name].keys():
            raise ValueError("未知工具或参数")
        if name in ("spawn_subagent", "get_subagent", "list_subagents", "stop_subagent"):
            from app.services import subagents

            if name == "spawn_subagent":
                objective = args.get("objective")
                if not isinstance(objective, str) or not 0 < len(objective.strip()) <= 4000:
                    raise ValueError("spawn_subagent 需要 1 至 4000 字的 objective")
                title = args.get("title")
                if title is not None and not isinstance(title, str):
                    raise ValueError("title 必须是字符串")
                mode = str(args.get("mode") or "wait").strip()
                if mode not in ("wait", "background"):
                    raise ValueError("mode 只能是 wait 或 background")
                writable = args.get("writable", False)
                if writable is None:
                    writable = False
                if not isinstance(writable, bool):
                    raise ValueError("writable 必须是布尔值")
                return subagents.spawn_tool(
                    db, user, goal_id, objective, title or "", mode,
                    writable=writable,
                    settings=settings, transport=transport, stop_requested=stop_requested,
                    session_factory=session_factory,
                )
            if name == "list_subagents":
                return subagents.list_tool(db, goal_id, str(args.get("status") or ""))
            subagent_id = args.get("subagent_id")
            if type(subagent_id) is not int or subagent_id < 1:
                raise ValueError("subagent_id 必须为正整数")
            if name == "get_subagent":
                include_events = args.get("include_events", False)
                if include_events is None:
                    include_events = False
                if not isinstance(include_events, bool):
                    raise ValueError("include_events 必须是布尔值")
                return subagents.get_tool(db, goal_id, subagent_id, include_events)
            reason = args.get("reason")
            if reason is not None and not isinstance(reason, str):
                raise ValueError("reason 必须是字符串")
            return subagents.stop_tool(db, user, goal_id, subagent_id, reason or "")
        for key in ("serial", "before"):
            if key in args and (type(args[key]) is not int or not 0 < args[key] < 2**63):
                raise ValueError("序号必须为正整数")
        if name == "ask_user":
            questions = _normalize_questions(args.get("questions"))
            if not questions:
                raise ValueError("ask_user 需要 questions 数组（1–6 个问题）")
            return True, f"已向用户提出 {len(questions)} 个问题，等待回答", json.dumps(
                {"questions": questions}, ensure_ascii=False,
            )
        if name in ("read_project_config", "update_project_config"):
            from app.services import projects
            p = projects.get_owned_project(db, user, goal.project_id)
            v = projects.current_version(db, p)
            if name == "read_project_config":
                return True, "项目档案", json.dumps(dict(version=v.version, profile=v.info, dataset=v.dataset, tests=v.tests), ensure_ascii=False)
            if args.get("version") != v.version or goal.state in ("已终止", "已达成", "已修订"):
                raise ValueError("目标已结束或版本已变化，需重新读取项目")
            data = json.loads(str(args.get("payload") or ""))
            op = args.get("operation")
            db.info["orbit_source_goal"] = goal_id
            try:
                if op == "profile" and isinstance(data, list) and all(isinstance(t,str) for t in data):
                    projects.update_profile(db, user, p.id, data)
                elif op == "dataset" and isinstance(data, list):
                    projects.update_dataset(db, user, p.id, data, settings=settings)
                elif op == "append_test" and isinstance(data, dict):
                    projects.append_test(db, user, p.id, str(data.get("name") or ""), str(data.get("path") or ""))
                else:
                    raise ValueError("不支持的操作或数据格式")
            finally:
                db.info.pop("orbit_source_goal", None)
            return True, "项目已更新，其他研究中目标将收到通知", ""
        if name in ("list_data_breeding", "start_data_breeding", "cancel_data_breeding"):
            from app.services import data_breeding

            project = goal.project
            if name == "list_data_breeding":
                data = data_breeding.tool_overview(db, project)
                return True, "数据繁衍状态", json.dumps(data, ensure_ascii=False)
            if name == "start_data_breeding":
                raw_params = args.get("params")
                if isinstance(raw_params, str):
                    try:
                        raw_params = json.loads(raw_params) if raw_params.strip() else {}
                    except Exception as exc:  # noqa: BLE001
                        raise ValueError("params 必须是 JSON 对象") from exc
                if raw_params is not None and not isinstance(raw_params, dict):
                    raise ValueError("params 必须是对象")
                payload = {k: args.get(k) for k in ("source_path", "name", "weight", "env_id", "env_ids") if k in args}
                if raw_params is not None:
                    payload["params"] = raw_params
                task = data_breeding.start_task(db, user, project.id, payload, settings=settings)
                ok = task["status"] == "running"
                if ok:
                    env_names = [n for n in (task.get("env_names") or []) if n]
                    env_name = task.get("env_name") or "、".join(env_names)
                    run_count = len(task.get("runs") or []) or len(task.get("env_ids") or [])
                    out_count = len(task.get("output_dirs") or []) or run_count
                    summary = (
                        f"已启动繁衍任务 #{task['id']}（{task['name']}）"
                        f"，{run_count} 台繁衍环境 / {out_count} 个输出目录"
                        + (f"，繁衍环境：{env_name}" if env_name else "")
                    )
                else:
                    summary = f"繁衍任务 #{task['id']} 在繁衍环境上启动失败：{task['error']}"
                return ok, summary, json.dumps(task, ensure_ascii=False)
            task_id = args.get("task_id")
            if type(task_id) is not int or task_id < 1:
                raise ValueError("任务序号必须为正整数")
            task = data_breeding.cancel_task(db, user, project.id, task_id, settings=settings)
            return True, f"已取消繁衍任务 #{task['id']}", json.dumps(task, ensure_ascii=False)
        if name == "freeze_slot":
            return _freeze_slot(db, user, goal_id, args, instruction)
        if name == "start_experiment":
            return _start_experiment(
                db, user, goal_id, args, settings, transport, session_factory=session_factory,
            )
        if name == "stop_experiment":
            return _stop(db, user, goal_id, args, instruction, settings, transport)
        if name == "send_experiment_message":
            return _send_experiment_message(db, goal, args)
        if name == "release_slot":
            return _release_slot(db, user, goal_id, args, instruction)
        if name == "schedule_message":
            return _schedule_message(db, goal, args)
        if name == "list_scheduled_messages":
            return _list_scheduled_messages(db, goal_id, args)
        if name == "cancel_scheduled_message":
            return _cancel_scheduled_message(db, goal_id, args)
        if name == "add_todo":
            return _add_todo(db, user, goal_id, args)
        if name == "update_todo":
            return _update_todo(db, user, goal_id, args)
        if name == "add_hypothesis":
            return _add_hypothesis(db, user, goal_id, args)
        if name == "link_experiment":
            return _link_experiment(db, user, goal_id, args)
        if name == "conclude_hypothesis":
            return _conclude_hypothesis(db, user, goal_id, args)
        if name == "update_hypothesis":
            return _update_hypothesis(db, user, goal_id, args)
        if name == "write_plan":
            from app.services import agent as agent_svc

            summary = args.get("summary")
            if not isinstance(summary, str) or not 0 < len(summary.strip()) <= 300:
                raise ValueError("计划摘要须为 1 至 300 字")
            raw_ideas = args.get("ideas")
            if (
                not isinstance(raw_ideas, list)
                or not 1 <= len(raw_ideas) <= 8
                or not all(isinstance(i, dict) for i in raw_ideas)
            ):
                raise ValueError("计划候选方向须为 1 至 8 个对象")
            cfg = agent_svc._cfg(db, goal.project.owner_id)
            if cfg is None:
                raise ValueError("协调者模型未配置，请先在「Agent 设置」中配置模型")
            plan = agent_svc.normalize_plan(
                {
                    "summary": summary,
                    "ideas": raw_ideas,
                    "next_steps": args.get("next_steps"),
                },
                goal.project.domain,
            )
            purpose = str(args.get("purpose") or "")
            # 负结果闭环：idea 与已证伪假设相似 / idea.hypothesis 不在账本中时给出警告（不改写 plan 本身，warnings 随 plan 保留）
            refuted_warnings = hypothesis_eval.find_refuted_similarity_warnings(db, goal, plan["ideas"])
            code_warnings = _hypothesis_code_warnings(db, goal, plan["ideas"])
            plan_warnings = [*refuted_warnings, *code_warnings]
            plan_version = agent_svc.next_plan_version(db, goal.id)
            run = AgentRun(
                firm_id=goal.firm_id,
                goal_id=goal.id,
                user_id=user.id,
                kind="plan",
                status="ok",
                plan_version=plan_version,
                provider=agent_svc.provider_name(cfg.base_url),
                base_url=cfg.base_url,
                model=cfg.model,
                prompt=("[协调者 write_plan] " + purpose)[:20000],
                response=json.dumps(plan, ensure_ascii=False),
                result={**plan, "warnings": plan_warnings},
                error="",
                latency_ms=0,
            )
            db.add(run)
            from app.services import ops as ops_svc

            ops_svc.record_event(
                db, category="strategy", action="coordinator.write_plan", status="ok", actor="coordinator",
                firm_id=goal.firm_id, project_id=goal.project_id, goal_id=goal.id,
                summary=(
                    f"协调者更新研究计划 v{plan_version}（{len(plan['ideas'])} 条候选方向）"
                    + (f" · {len(refuted_warnings)} 条与已证伪假设相似" if refuted_warnings else "")
                    + (f" · {len(code_warnings)} 条 hypothesis 不在假设账本" if code_warnings else "")
                ),
                detail={"goal_id": goal.id, "run_id": run.id, "idea_count": len(plan["ideas"]),
                        "warnings": plan_warnings},
            )
            firm_id = goal.firm_id
            db.commit()
            goals._publish(firm_id, "goal.plan", goal.id)
            summary = f"计划已更新（v{plan_version} · {len(plan['ideas'])} 条候选方向）"
            if refuted_warnings:
                summary += f"；注意：{len(refuted_warnings)} 条候选方向与已证伪假设相似，请改用其它方向"
            if code_warnings:
                summary += (
                    f"；注意：{len(code_warnings)} 条候选方向的 hypothesis 不在假设账本中，"
                    "请先 add_hypothesis 登记或清空该字段"
                )
                for w in code_warnings:
                    m = re.search(r"hypothesis=([^\s]+)", w)
                    if m:
                        summary += f"（{m.group(1)}）"
            return (
                True,
                summary,
                json.dumps(
                    {"run_id": run.id, "version": plan_version,
                     "updated_at": local_str(run.created_at) or "",
                     "ideas": len(plan["ideas"]), "warnings": plan_warnings},
                    ensure_ascii=False,
                ),
            )
        data = _query(db, goal, name, args)
        db.commit()
        return True, "当前目标查询完成", json.dumps(data, ensure_ascii=False)
    except (HTTPException, ValueError, LLMError, SQLAlchemyError) as exc:
        db.rollback()
        if isinstance(exc, SQLAlchemyError):
            return False, "数据库操作失败", ""
        return False, str(getattr(exc, "detail", exc))[:160], ""
