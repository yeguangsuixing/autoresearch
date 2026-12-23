"""Goal-bound coordinator tools. Never take the goal or actor from model arguments."""
import json
import re

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError

from app.models import AgentRun, Experiment, ExperimentAgentEvent
from app.providers.llm import LLMError
from app.services import agent, goals
from app.services.locks import with_goal_lock
from app.services.sim import metric_names

TEXT = {"type": "string"}
NUMBER = {"type": "integer", "minimum": 1}
STRINGS = {"type": "array", "items": TEXT}
IDEA = {"type": "object", "properties": dict.fromkeys(
    ("title", "change", "hypothesis", "direction", "risk", "rationale"), TEXT
), "required": ["title", "change"]}


def _tool(name, description, fields, required=()):
    return {"type": "function", "function": {
        "name": name, "description": description,
        "parameters": {"type": "object", "properties": {"purpose": TEXT, **fields},
                       "required": ["purpose", *required], "additionalProperties": False},
    }}


TOOLS = [
    _tool("stop_experiment", "仅按所有者最新明确指令停止当前目标指定序号实验并冻结槽位，说明原因",
          {"serial": NUMBER, "reason": TEXT}, ["serial", "reason"]),
    _tool("get_experiments", "查询当前目标实验状态、进度与结果；按序号倒序，before 为翻页上界（不含）",
          {"serial": NUMBER, "before": NUMBER}),
    _tool("get_agent_messages", "按实验序号查询最近 Agent 消息；before 为事件序号上界（不含）",
          {"serial": NUMBER, "before": NUMBER}, ["serial"]),
    _tool("write_guidance", "更新当前目标的方向指导，不停止实验", {"guide": TEXT}, ["guide"]),
    _tool("read_plan", "读取当前目标 Agent 规划看板", {}),
    _tool("write_plan", "保存完整规划为新版本，至少一条候选方向", {
        "summary": TEXT, "hypotheses": STRINGS, "ideas": {"type": "array", "items": IDEA},
        "next_steps": STRINGS,
    }, ["ideas"]),
]
FIELDS = {t["function"]["name"]: t["function"]["parameters"]["properties"] for t in TOOLS}


def _query(db, goal, name, args):
    if name == "read_plan":
        run = agent.latest_ok_plan(db, goal.id)
        return {"plan": run.result if run else None, "guide": goal.guide}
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


@with_goal_lock
def _stop(db, user, goal_id, args, instruction, settings, transport):
    serial = args.get("serial")
    reason = args.get("reason")
    if not serial or not isinstance(reason, str) or not 0 < len(reason.strip()) <= 500:
        raise ValueError("须指定实验序号及 1 至 500 字停止原因")
    target = rf"(?:当前目标的?)?(?:实验)?(?:编号)?第?[#＃]?0*{serial}(?:号)?(?:实验)?"
    verb = r"(?:停止|停掉|中断|终止|停下)"
    command = rf"(?:请)?(?:帮我)?(?:立即)?(?:{verb}{target}|把{target}{verb})"
    if not re.fullmatch(command + r"(?:[，,](?:原因[:：]?|因为)[^，,。？！?!\n]+)?[。！!]?",
                        re.sub(r"[ \t]", "", instruction.strip())):
        raise ValueError(f"需所有者明确指令，例如：停止实验 #{serial}")
    db.expire_all()
    goal = goals.get_owned_goal(db, user, goal_id)
    exp = db.scalar(select(Experiment).filter_by(goal_id=goal.id, serial=serial))
    if exp is None:
        raise ValueError("当前目标中未找到实验")
    if exp.state != "running":
        return exp.state == "interrupted", f"实验 #{serial} 状态为 {exp.state}，未再次停止", ""
    goals.intervene(db, user, goal_id, {
        "action": "halt_selected", "experiment_ids": [exp.id], "reason": reason.strip(),
    }, settings=settings, transport=transport)
    db.refresh(exp)
    summary = f"实验 #{serial} 已中断，槽位 {exp.slot} 已冻结"
    if exp.env_id or exp.remote_dir:
        summary += "；远端取消命令已执行" if exp.remote_status == "cancelled" else "；远端取消未确认，请人工核查"
    return True, summary, ""


def execute(db, user, goal_id, name, args, *, instruction="", settings=None, transport=None):
    try:
        db.expire_all()
        goal = goals.get_owned_goal(db, user, goal_id)
        if name not in FIELDS or args.keys() - FIELDS[name].keys():
            raise ValueError("未知工具或参数")
        for key in ("serial", "before"):
            if key in args and (type(args[key]) is not int or not 0 < args[key] < 2**63):
                raise ValueError("序号必须为正整数")
        if name == "stop_experiment":
            return _stop(db, user, goal_id, args, instruction, settings, transport)
        if name == "write_guidance":
            guide = args.get("guide")
            if not isinstance(guide, str) or not 0 < len(guide.strip()) <= 2000:
                raise ValueError("指导须为 1 至 2000 字")
            goals.intervene(db, user, goal_id, {"action": "guidance", "guide": guide})
            return True, "已更新方向指导", ""
        if name == "write_plan":
            if goal.state in ("已终止", "已修订", "已达成"):
                raise ValueError("目标已结束")
            plan = agent.normalize_plan(args, goal.project.domain)
            db.add(AgentRun(goal_id=goal.id, firm_id=goal.firm_id, user_id=user.id, kind="plan",
                            status="ok", provider="coordinator", result=plan,
                            response=json.dumps(plan, ensure_ascii=False)))
            db.commit()
            return True, "已更新 Agent 规划看板", ""
        data = _query(db, goal, name, args)
        db.commit()
        return True, "当前目标查询完成", json.dumps(data, ensure_ascii=False)
    except (HTTPException, ValueError, LLMError, SQLAlchemyError) as exc:
        db.rollback()
        if isinstance(exc, SQLAlchemyError):
            return False, "数据库操作失败", ""
        return False, str(getattr(exc, "detail", exc))[:160], ""
