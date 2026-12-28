"""协调者工具入口：参数校验与按工具名分发。"""
import json

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError

from app.models import Experiment, ExperimentAgentEvent
from app.providers.llm import LLMError
from app.services import experiment_trace, goals, research_director
from app.services.progress import progress_info
from app.services.sim import metric_names

from .experiments import (
    _freeze_slot,
    _release_slot,
    _send_experiment_message,
    _start_experiment,
    _stop,
)
from .hypotheses import hypotheses_overview
from .hypothesis_tools import (
    _add_hypothesis,
    _conclude_hypothesis,
    _link_experiment,
    _update_hypothesis,
)
from .plans import _plan_payload, _write_plan
from .schemas import FIELDS
from .todos import (
    _add_todo,
    _cancel_scheduled_message,
    _list_scheduled_messages,
    _schedule_message,
    _todos_overview,
    _update_todo,
)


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
                general_envs = [
                    {
                        "id": e.id,
                        "name": e.name or "",
                        "host": e.host or "",
                        "remote_root": e.remote_root or "",
                        "reference_dir": e.reference_dir or "",
                    }
                    for e in projects.project_general_envs(db, p)
                ]
                return True, "项目档案", json.dumps(dict(
                    version=v.version, profile=v.info, dataset=v.dataset, tests=v.tests,
                    general_envs=general_envs,
                ), ensure_ascii=False)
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
            return _write_plan(db, user, goal, args)


        data = _query(db, goal, name, args)
        db.commit()
        return True, "当前目标查询完成", json.dumps(data, ensure_ascii=False)
    except (HTTPException, ValueError, LLMError, SQLAlchemyError) as exc:
        db.rollback()
        if isinstance(exc, SQLAlchemyError):
            return False, "数据库操作失败", ""
        return False, str(getattr(exc, "detail", exc))[:160], ""
