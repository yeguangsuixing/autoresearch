"""Goal-bound coordinator tools. Never take the goal or actor from model arguments."""
import json
import re
import time

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.exc import SQLAlchemyError

from app.db.base import local_str
from app.models import AgentRun, AuditLog, CoordinatorTodo, Experiment, ExperimentAgentEvent
from app.providers.llm import LLMError
from app.services import controls, goals, research_director, scheduled_messages
from app.services.contract import project_contract_blocker
from app.services.locks import with_goal_lock
from app.services.sim import (
    dispatch_backoff_state,
    dispatch_blockers,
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
        "hypothesis": TEXT, "rationale": TEXT, "risk": TEXT,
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
        "direction 必填（title 与 change 至少）。调用后只创建实验并返回「准备中」，不会等待工作区创建、实验 Agent 改代码或训练提交；"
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
        },
        ["direction"],
    ),
    _tool("stop_experiment", "停止当前目标指定序号实验（不冻结槽位）。协调者可根据实验状态自行判断（明显异常、反复失败、偏离约束、长时间无进展或资源浪费），需说明具体原因；停止后槽位立即可复用",
          {"serial": NUMBER, "reason": TEXT}, ["serial", "reason"]),
    _tool("get_experiments", "查询当前目标实验状态、进度与结果；按序号倒序，before 为翻页上界（不含）",
          {"serial": NUMBER, "before": NUMBER}),
    _tool("get_agent_messages", "按实验序号查询最近 Agent 消息；before 为事件序号上界（不含）",
          {"serial": NUMBER, "before": NUMBER}, ["serial"]),
    _tool("read_strategy", "只读读取项目模型训练专家最新研究战略（项目级候选池，协调者不能修改）：项目摘要/诊断/跨实验假设，以及本目标的现状评估、下一阶段聚焦、候选思路、应避免事项与后续动作", {}),
    _tool("read_plan", "读取当前目标的研究计划（协调者自己维护；与只读的研究战略分开）", {}),
    _tool(
        "write_plan",
        "写入/更新当前目标的研究计划（协调者自己维护的作战计划与候选方向）。研究战略属于项目模型训练专家、协调者只读，不能用本工具修改；"
        "summary 说明本目标当前作战思路，ideas 是下一步候选方向（title 为方向名，change 为具体改动，其余可选），"
        "hypotheses 为可检验假设，next_steps 为后续动作",
        {
            "summary": TEXT,
            "ideas": {"type": "array", "items": PLAN_IDEA, "minItems": 1, "maxItems": 8},
            "hypotheses": {"type": "array", "items": TEXT, "maxItems": 6},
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
        "启动一个只读研究子 Agent（只能只读查询本目标与训练环境文件，不能修改任何东西，不能提问或再派子 Agent）。"
        "objective 必填，写清调研目标与需要的结论；title 可选。mode=wait（默认）：需要结果才能继续决策时使用，"
        "阻塞等待子 Agent 完成并直接返回结构化摘要（最多等待 600 秒，超时返回仍在运行的 subagent_id，之后可用 get_subagent 查询；"
        "等待期间父对话停止会打断并停止该子 Agent）；mode=background：耗时或独立的调研/分析任务，立即返回 subagent_id，"
        "完成后平台会发【子 Agent 完成】通知，再用 get_subagent 获取详情。每个目标有并发上限（默认 3，可在设置中调整），"
        "达到上限会直接拒绝且不排队。",
        {"objective": TEXT, "title": TEXT, "mode": {"type": "string", "enum": ["wait", "background"]}},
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
]
FIELDS = {t["function"]["name"]: t["function"]["parameters"]["properties"] for t in TOOLS}


def _plan_payload(db, goal):
    """本目标最新一条 ok 计划；无计划时明确返回 exists=False，绝不回退研究战略。"""
    from app.services.agent import latest_ok_plan

    run = latest_ok_plan(db, goal.id)
    if run is None or not isinstance(run.result, dict):
        return {
            "exists": False, "summary": "", "hypotheses": [], "ideas": [], "next_steps": [],
            "hint": "尚未写入计划：用 write_plan 写入本目标计划；研究战略请用 read_strategy 读取",
        }
    res = run.result
    return {
        "exists": True,
        "run_id": run.id,
        "updated_at": local_str(run.created_at) or "",
        "model": run.model or "",
        "summary": res.get("summary") or "",
        "hypotheses": res.get("hypotheses") or [],
        "ideas": res.get("ideas") or [],
        "next_steps": res.get("next_steps") or [],
    }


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
    query = select(Experiment).where(Experiment.goal_id == goal.id)
    if "serial" in args:
        query = query.where(Experiment.serial == args["serial"])
    before = args.get("before")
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
    return [{"serial": e.serial, "state": e.state, "progress": [e.t, e.length],
             "result": e.result, "metrics": dict(zip(metric_names(goal), e.metrics or [])),
             "note": (e.note or "")[:200]}
            for e in db.scalars(query.order_by(Experiment.serial.desc()).limit(12))]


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
    summary = f"实验 #{serial} 已中断，槽位 {exp.slot} 已释放（不冻结，可由后续实验复用）"
    if exp.env_id or exp.remote_dir:
        summary += "；远端取消命令已执行" if exp.remote_status == "cancelled" else "；远端取消未确认，请人工核查"
    from app.services import ops as ops_svc

    ops_svc.record_event(
        db, category="dispatch", action="coordinator.stop_experiment", status="ok", actor="coordinator",
        firm_id=goal.firm_id, project_id=goal.project_id, goal_id=goal.id,
        summary=f"协调者停止实验 #{serial}：{reason.strip()[:120]}",
        detail={"goal_id": goal.id, "serial": serial, "slot": exp.slot, "reason": reason.strip()[:200]},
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
    held = list(goal.held or [])
    if exp.slot not in held:
        return True, f"槽位 {exp.slot}（实验 #{serial}）当前未冻结", ""
    held.remove(exp.slot)
    goal.held = sorted(held)
    if not goal.held and goal.state == "干预中":
        goal.state = "研究中"
    reason = str(args.get("reason") or "").strip()[:200]
    goals._log(goal, f"协调者解除槽位冻结 · 实验 #{serial} · 槽位 {exp.slot}" + (f" · 原因：{reason}" if reason else ""))
    db.add(AuditLog(
        firm_id=goal.firm_id, user_id=user.id, action="goal.coordinator.release_slot",
        detail={"goal_id": goal.id, "serial": serial, "slot": exp.slot},
    ))
    from app.services import ops as ops_svc

    ops_svc.record_event(
        db, category="dispatch", action="coordinator.release_slot", status="ok", actor="coordinator",
        firm_id=goal.firm_id, project_id=goal.project_id, goal_id=goal.id,
        summary=f"协调者解冻槽位 {exp.slot}（实验 #{serial}）" + (f" · 原因：{reason}" if reason else ""),
        detail={"goal_id": goal.id, "serial": serial, "slot": exp.slot, "reason": reason},
    )
    db.commit()
    goals._publish(goal.firm_id, "goal.updated", goal.id)
    return True, f"已解除实验 #{serial} 对应槽位 {exp.slot} 的冻结；后续实验会按并发自动补位", ""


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


@with_goal_lock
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


@with_goal_lock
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


@with_goal_lock
def _freeze_slot(db, user, goal_id, args, instruction):
    serial = args.get("serial")
    slot = args.get("slot")
    if not serial and not slot:
        raise ValueError("须指定槽位或实验序号")
    db.expire_all()
    goal = goals.get_owned_goal(db, user, goal_id)
    if serial and not slot:
        exp = db.scalar(select(Experiment).filter_by(goal_id=goal.id, serial=serial))
        if exp is None:
            raise ValueError("当前目标中未找到实验")
        slot = exp.slot
    if not isinstance(slot, int) or slot < 1:
        raise ValueError("槽位必须为正整数")
    goals.freeze_slot(db, user, goal_id, int(slot), reason=str(args.get("reason") or ""))
    reason = str(args.get("reason") or "").strip()[:200]
    from app.services import ops as ops_svc

    ops_svc.record_event(
        db, category="dispatch", action="coordinator.freeze_slot", status="ok", actor="coordinator",
        firm_id=goal.firm_id, project_id=goal.project_id, goal_id=goal.id,
        summary=f"协调者冻结槽位 {slot}" + (f" · 原因：{reason}" if reason else ""),
        detail={"goal_id": goal.id, "slot": int(slot), "serial": serial, "reason": reason},
    )
    db.commit()
    return True, f"已冻结槽位 {slot}，该槽位不再自动派发；正在运行的实验不受影响", ""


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

    工作区创建、实验 Agent 改代码、远端提交都在后台线程完成（dispatch_jobs），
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
        slot = sim.dispatch_slot(goal, live)
        if len(live) >= limit or slot is None or (
            real and time.monotonic() < sim._REMOTE_DISPATCH_BACKOFF.get(goal.id, 0.0)
        ):
            blockers = dispatch_blockers(db, goal, settings) or ["当前没有空闲槽位"]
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
        serial = goal.serial + 1
        exp = sim.create_experiment_row(
            db, goal, project, idea=idea, slot=slot, serial=serial, real=real, real_env=real_env,
            exps=exps, repeat_leader=repeat_leader, repeat_members=repeat_members,
        )
        db.flush()
        exp_id = int(exp.id)
        firm_id = goal.firm_id
        title = str(idea.get("title") or "").strip()
        sim._goal_log_insert(
            goal,
            f"开始准备 #{serial} → Agent {slot}"
            + (f" · 协调者指派「{title}」" if title else "")
            + (" · 沿用重复组方向" if repeat_leader is not None else ""),
        )
        db.commit()

    # 锁外提交后台准备：工作区、实验 Agent 与远端提交都不在 goal_lock 内执行
    dispatch_jobs.start_preparation(None, factory, exp_id, idea, settings, transport=transport)
    goals._publish(firm_id, "goal.updated", goal_id)
    return (
        True,
        f"已开始准备实验 #{serial}（准备中）",
        json.dumps({"added": 1, "serials": [serial], "state": "preparing"}, ensure_ascii=False),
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
                return subagents.spawn_tool(
                    db, user, goal_id, objective, title or "", mode,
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
                    "hypotheses": args.get("hypotheses"),
                    "ideas": raw_ideas,
                    "next_steps": args.get("next_steps"),
                },
                goal.project.domain,
            )
            purpose = str(args.get("purpose") or "")
            run = AgentRun(
                firm_id=goal.firm_id,
                goal_id=goal.id,
                user_id=user.id,
                kind="plan",
                status="ok",
                provider=agent_svc.provider_name(cfg.base_url),
                base_url=cfg.base_url,
                model=cfg.model,
                prompt=("[协调者 write_plan] " + purpose)[:20000],
                response=json.dumps(plan, ensure_ascii=False),
                result=plan,
                error="",
                latency_ms=0,
            )
            db.add(run)
            from app.services import ops as ops_svc

            ops_svc.record_event(
                db, category="strategy", action="coordinator.write_plan", status="ok", actor="coordinator",
                firm_id=goal.firm_id, project_id=goal.project_id, goal_id=goal.id,
                summary=f"协调者更新研究计划（{len(plan['ideas'])} 条候选方向）",
                detail={"goal_id": goal.id, "run_id": run.id, "idea_count": len(plan["ideas"])},
            )
            firm_id = goal.firm_id
            db.commit()
            goals._publish(firm_id, "goal.plan", goal.id)
            return (
                True,
                f"计划已更新（{len(plan['ideas'])} 条候选方向）",
                json.dumps(
                    {"run_id": run.id, "updated_at": local_str(run.created_at) or "", "ideas": len(plan["ideas"])},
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
