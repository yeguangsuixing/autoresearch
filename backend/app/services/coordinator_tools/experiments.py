"""实验派发/停止、槽位冻结解冻与执行者纠偏消息工具。"""
import json
import time

from fastapi import HTTPException
from sqlalchemy import select

from app.db.base import utcnow
from app.models import AuditLog, Experiment, Hypothesis, HypothesisExperiment
from app.services import controls, experiment_trace, goals, hypothesis_eval
from app.services.contract import project_contract_blocker
from app.services.locks import with_goal_lock
from app.services.sim import (
    dispatch_backoff_state,
    dispatch_blockers,
    experiment_slot_indices,
    pause_for_contract,
)

from .common import _clip_chars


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
