import copy
import re

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import AuditLog, ConversationDraft, Goal, Project, ProjectConfigVersion, ProjectMessage, User
from app.services import prompts
from app.services.sim import BASE, EXAMPLES, FIELDS, NAMES, QUESTIONS, default_tests, metric_names, ratio

DOMAIN_WORDS = re.compile(r"声|音|降噪")
VISION_WORDS = re.compile(r"图|视觉|cnn|vision|image|检测|分割", re.I)
ANY_DOMAIN = re.compile(r"声|音|降噪|图|视觉|cnn", re.I)
PREFIX = re.compile(r"^(名称|任务|环境|数据|指标|约束)[：:]\s*([\s\S]+)")


def keys_of(domain: int, text: str) -> list[int]:
    pats = [r"pesq", r"stoi", r"rtf"] if domain else [r"准确|accuracy", r"f1", r"延迟|耗时|latency"]
    return [i for i, p in enumerate(pats) if re.search(p, text or "", re.I)]


def detect_domain(task: str) -> int:
    """按研究任务自动匹配指标模板：声学→1，视觉→0，其他→2（通用）。"""
    text = task or ""
    if DOMAIN_WORDS.search(text):
        return 1
    if VISION_WORDS.search(text):
        return 0
    return 2


def parse_metric_names(text: str) -> list[str]:
    parts = [re.sub(r"\s+", " ", p).strip(" 。.;；:：") for p in re.split(r"[、，,;；/|\n]+", text or "")]
    parts = [p for p in parts if p and len(p) <= 30]
    return parts[:3]


def resolve_metrics(domain: int, text: str) -> tuple[list[str] | None, list[int]]:
    """解析项目指标：返回 (自定义指标名或 None 表示用领域默认, 启用的指标下标)。

    视觉/声学领域优先匹配领域默认指标关键词；匹配不到或通用领域时，按用户写出的指标名自定义
    （最多 3 个，前两个按越高越好、第 3 个按越低越好处理）。
    """
    text = (text or "").strip()
    if not text:
        return None, []
    if domain in (0, 1):
        keys = keys_of(domain, text)
        if keys:
            return None, keys
    names = parse_metric_names(text)
    if not names:
        return None, []
    default = NAMES[domain] if 0 <= domain < len(NAMES) else NAMES[2]
    full = names + [default[i] for i in range(len(names), 3)]
    return full, list(range(len(names)))


def can_view(user: User, project: Project) -> bool:
    if user.firm_id is None or user.firm_id != project.firm_id:
        return False
    return project.owner_id == user.id or bool(project.share)


def visible_projects(db: Session, user: User) -> list[Project]:
    if user.firm_id is None:
        return []
    rows = db.scalars(select(Project).where(Project.firm_id == user.firm_id).order_by(Project.id)).all()
    return [p for p in rows if can_view(user, p)]


def get_project_or_404(db: Session, user: User, project_id: int) -> Project:
    p = db.get(Project, project_id)
    if not p or not can_view(user, p):
        raise HTTPException(status_code=404, detail="项目不存在或不可见")
    return p


def get_owned_project(db: Session, user: User, project_id: int) -> Project:
    p = get_project_or_404(db, user, project_id)
    if p.owner_id != user.id:
        raise HTTPException(status_code=403, detail="仅项目创建者可执行此操作")
    return p


def current_version(db: Session, project: Project) -> ProjectConfigVersion:
    v = db.get(ProjectConfigVersion, project.current_version_id) if project.current_version_id else None
    if v is None:
        v = db.scalar(select(ProjectConfigVersion).where(ProjectConfigVersion.project_id == project.id).order_by(ProjectConfigVersion.version.desc()))
    if v is None:
        raise HTTPException(status_code=500, detail="项目配置版本缺失")
    return v


def project_dto(db: Session, project: Project, user: User, with_goals: bool = True) -> dict:
    ver = current_version(db, project)
    owner = project.owner_id == user.id
    ds = copy.deepcopy(ver.dataset)
    if not owner:
        for r in ds["rows"]:
            r[2] = "（共享项目隐藏路径）"
    goals = db.scalars(select(Goal).where(Goal.project_id == project.id).order_by(Goal.id)).all()
    dto = {
        "id": project.id, "firm_id": project.firm_id, "owner_id": project.owner_id,
        "owner_name": project.owner.name if project.owner else "",
        "name": project.name, "domain": project.domain, "share": project.share, "mine": owner,
        "version": ver.version, "info": ver.info, "metric_keys": ver.metric_keys,
        "base_metrics": ver.base_metrics, "metric_names": metric_names(project),
        "labels": ver.metric_keys, "dataset": ds, "dataset_version": ds["ver"],
        "tests": ver.tests, "brief": ver.brief if owner else "",
        "created_at": str(project.created_at), "updated_at": str(project.updated_at),
    }
    if with_goals:
        dto["goals"] = [goal_summary(db, g) for g in goals]
    return dto


def goal_summary(db: Session, goal) -> dict:
    from app.models import Experiment
    from app.services import controls
    from app.services.sim import desc

    pending = controls.pending_action(goal.id)
    exps = db.scalars(select(Experiment).where(Experiment.goal_id == goal.id)).all()
    live = [e for e in exps if e.state == "running"]
    hist = [e for e in exps if e.state != "running"]
    return {
        "id": goal.id, "project_id": goal.project_id, "name": goal.name,
        "state": controls.apply_pending(goal.state, pending),
        "target": goal.target, "desc": desc(goal), "version": goal.version, "n": goal.n,
        "slots": goal.slots, "tests": goal.tests, "live_count": len(live), "hist_count": len(hist),
        "best": goal.best, "top": goal.top, "held": goal.held or [], "from_goal_id": goal.from_goal_id,
        "guide": goal.guide or "",
    }


def draft_dto(d: ConversationDraft, current_info: list | None = None, domain: int | None = None, project=None) -> dict:
    _, keys = resolve_metrics(domain, d.values[4]) if domain is not None else (None, [])
    complete = all(d.values) and len(d.rows) > 0 and len(keys) > 0
    changed = True
    if d.kind == "modify" and project is not None and current_info is not None:
        changed = bool(d.test_changed or d.ds_changed or any(d.values[i] != current_info[i] for i in range(6)))
    return {
        "id": d.id, "kind": d.kind, "project_id": d.project_id, "values": d.values, "rows": d.rows,
        "tests": d.tests, "messages": d.messages, "index": d.index, "test_changed": d.test_changed,
        "ds_changed": d.ds_changed, "keys": keys, "ready": bool(complete), "changed": changed,
        "fields": FIELDS, "questions": QUESTIONS, "examples": EXAMPLES,
        "context_summary": d.context_summary or "", "summary_upto": int(d.summary_upto or 0),
        "pending_question": getattr(d, "pending_question", None),
    }


def _assistant(content: str, agent: dict | None = None) -> dict:
    msg = {"role": "assistant", "content": content}
    if agent:
        msg["agent"] = agent
    return msg


def _user(content: str) -> dict:
    return {"role": "user", "content": content}


def create_draft(db: Session, user: User, kind: str, project_id: int | None = None) -> ConversationDraft:
    if user.firm_id is None:
        raise HTTPException(status_code=403, detail="平台管理员不能创建项目草稿")
    if kind not in ("new", "modify"):
        raise HTTPException(status_code=422, detail="kind 只能是 new 或 modify")
    values = [""] * 6
    rows: list = []
    tests = default_tests()
    messages = [{
        "role": "assistant",
        "content": "### 你好，我是 Orbit\n我们一起补齐实验资料。可以分多轮回答，也可以用 Markdown 和代码块。\n\n" + QUESTIONS[0],
    }]
    index = 0
    if kind == "modify":
        if project_id is None:
            raise HTTPException(status_code=422, detail="修改项目需要 project_id")
        project = get_owned_project(db, user, project_id)
        ver = current_version(db, project)
        values = list(ver.info)
        rows = copy.deepcopy(ver.dataset["rows"])
        tests = copy.deepcopy(ver.tests)
        messages = [{"role": "assistant", "content": "**修改项目**：选择档案中的一项，或输入「环境：CPU 8 核」。"}]
        index = -1
    d = ConversationDraft(
        firm_id=user.firm_id, user_id=user.id, project_id=project_id, kind=kind, values=values,
        rows=rows, tests=tests, messages=messages, index=index, status="draft",
    )
    db.add(d)
    db.flush()
    return d


def get_draft_for_user(db: Session, user: User, draft_id: int) -> ConversationDraft:
    d = db.get(ConversationDraft, draft_id)
    if not d or d.user_id != user.id or d.firm_id != user.firm_id:
        raise HTTPException(status_code=404, detail="草稿不存在")
    return d


def _draft_domain(db: Session, user: User, d: ConversationDraft) -> int:
    if d.kind == "modify" and d.project_id:
        p = db.get(Project, d.project_id)
        return p.domain if p else 0
    return detect_domain(d.values[1] or "")


def _project_for_draft(db: Session, d: ConversationDraft):
    return db.get(Project, d.project_id) if d.project_id else None


def _apply_agent_updates(d: ConversationDraft, editing, updates: dict) -> tuple[list[str], list[str]]:
    """把模型给出的档案字段更新写入草稿（逐项校验领域与指标），返回 (已记录, 未采纳)。"""
    vals = list(d.values)
    applied: list[str] = []
    rejected: list[str] = []
    short = {"名称": "项目名称", "任务": "研究任务", "环境": "运行环境", "数据": "数据与划分", "指标": "指标", "约束": "执行与约束"}
    for raw_name, value in (updates or {}).items():
        name = short.get(raw_name, raw_name)
        if name not in FIELDS:
            continue
        idx = FIELDS.index(name)
        v = str(value).strip()[: 80 if idx == 0 else 600]
        if not v:
            continue
        if idx == 1:
            # 研究任务自由填写，不限领域；修改已有项目时不能改变领域（指标模板不同）
            if editing is not None and detect_domain(v) != editing.domain:
                rejected.append(name)
                continue
        vals[idx] = v
        applied.append(name)
    if applied:
        d.values = vals
        domain = editing.domain if editing is not None else detect_domain(vals[1] or "")
        nxt = next((i for i, x in enumerate(vals) if not x), -1)
        if vals[1] and vals[4] and not resolve_metrics(domain, vals[4])[1]:
            nxt = 4
        d.index = nxt
    return applied, rejected


def _draft_result(db: Session, user: User, d: ConversationDraft, inject: str = "") -> dict:
    project = _project_for_draft(db, d)
    editing = project if d.kind == "modify" else None
    result = draft_dto(d, editing.info if editing else None, _draft_domain(db, user, d), project)
    result["last_prompt"] = inject
    result["pending_question"] = getattr(d, "pending_question", None)
    return result


def stream_draft_turn(db: Session, user: User, draft, *, text: str = "", answer: str | None = None,
                      question_id: str | None = None, settings=None, transport=None):
    """流式对话回合（生成器）：角色开关开启时走真实 Agent（流式 + 工具 + Question Tool），
    关闭时走内置规则助手（离线演示 / E2E）。调用方负责 commit。
    """
    if draft is None or draft.user_id != user.id or draft.firm_id != user.firm_id:
        yield {"type": "error", "error": "草稿不存在"}
        return
    if draft.status != "draft":
        yield {"type": "error", "error": "草稿已确认或关闭"}
        return
    from app.providers.llm import LLMError
    from app.services import agent as agent_svc

    if settings is not None and agent_svc.agent_roles_enabled(settings):
        try:
            yield from agent_svc.draft_agent_turn(
                db, user, draft, text=text, answer=answer, question_id=question_id,
                settings=settings, transport=transport,
            )
        except HTTPException as exc:
            yield {"type": "error", "error": str(exc.detail)}
        except LLMError as exc:
            yield {"type": "error", "error": f"Agent 调用失败：{exc.message}"}
        return
    content_text = text if answer is None else str(answer or "")
    try:
        res = send_message(db, user, draft.id, content_text, settings=None, transport=transport)
    except HTTPException as exc:
        yield {"type": "error", "error": str(exc.detail)}
        return
    yield {"type": "done", "draft": res, "last_prompt": res.get("last_prompt", ""), "pending_question": None}


def send_message(db: Session, user: User, draft_id: int, text: str, *, settings=None, transport=None) -> dict:
    d = get_draft_for_user(db, user, draft_id)
    if d.status != "draft":
        raise HTTPException(status_code=409, detail="草稿已确认或关闭")
    text = (text or "").strip()
    if not text:
        raise HTTPException(status_code=422, detail="消息不能为空")
    if settings is not None:
        from app.providers.llm import LLMError
        from app.services import agent as agent_svc

        if agent_svc.agent_roles_enabled(settings):
            # 真实 Agent 回合（非流式）：收集事件；调用失败直接报错，不降级为规则助手
            last_prompt = ""
            out: dict | None = None
            errors: list[str] = []
            try:
                for ev in agent_svc.draft_agent_turn(db, user, d, text=text, settings=settings, transport=transport):
                    if ev.get("type") == "done":
                        last_prompt = ev.get("last_prompt") or last_prompt
                        out = ev.get("draft")
                    elif ev.get("type") == "error":
                        errors.append(str(ev.get("error") or "未知错误"))
            except LLMError as exc:
                errors.append(exc.message)
            if errors:
                raise HTTPException(status_code=502, detail=f"Agent 调用失败：{errors[-1]}")
            if out is None:
                out = _draft_result(db, user, d)
            result = dict(out)
            result["last_prompt"] = last_prompt
            result["pending_question"] = d.pending_question
            return result
    project = _project_for_draft(db, d)
    editing = project if d.kind == "modify" else None
    ctx = {"档案": d.values, "目录": d.rows, "测试": d.tests, "消息": text}
    inject = prompts.build_prompt(db, user.id, 1 if editing else 0, ctx)
    msgs = list(d.messages or [])
    msgs.append(_user(text))
    # 角色开关关闭（ORBIT_LLM_AGENTS_ENABLED=false）：沿用内置规则助手
    m = PREFIX.match(text)
    idx = ["名称", "任务", "环境", "数据", "指标", "约束"].index(m.group(1)) if m else d.index
    v = m.group(2) if m else text
    if idx < 0:
        msgs.append(_assistant("请先点击要修改的资料项，或用 **环境：**、**数据：**、**指标：** 等前缀。"))
    elif idx == 1 and editing and detect_domain(v) != editing.domain:
        msgs.append(_assistant("已有项目不能跨领域修改；如需更换任务类型，请新建项目。"))
    else:
        vals = list(d.values)
        vals[idx] = v
        d.values = vals
        domain = detect_domain(vals[1] or "")
        if editing:
            domain = editing.domain
        nxt = next((i for i, x in enumerate(vals) if not x), -1)
        if vals[1] and vals[4] and not resolve_metrics(domain, vals[4])[1]:
            nxt = 4
        d.index = nxt
        if nxt < 0:
            reply = f"已记录 **{FIELDS[idx]}**。 请核对档案，确认后才会生效。"
        else:
            custom, _keys = resolve_metrics(domain, vals[4]) if vals[4] else (None, [])
            names = custom or NAMES[domain]
            extra = (" 可用指标：" + "、".join(names)) if nxt == 4 else ""
            reply = f"已记录 **{FIELDS[idx]}**。 " + QUESTIONS[nxt] + extra
        msgs.append(_assistant(reply))
    d.messages = msgs
    db.add(AuditLog(firm_id=user.firm_id, user_id=user.id, action="draft.message", detail={"draft_id": d.id, "agent": False}))
    db.flush()
    return _draft_result(db, user, d, inject)


def delete_draft(db: Session, user: User, draft_id: int) -> dict:
    d = get_draft_for_user(db, user, draft_id)
    if d.status != "draft":
        raise HTTPException(status_code=409, detail="草稿已确认，不能删除")
    db.delete(d)
    db.add(AuditLog(firm_id=user.firm_id, user_id=user.id, action="draft.delete", detail={"draft_id": draft_id}))
    db.flush()
    return {"ok": True, "id": draft_id}


def _validate_rows(rows: list) -> list:
    if not isinstance(rows, list) or not rows:
        raise HTTPException(status_code=422, detail="需登记至少一个训练数据目录")
    out = []
    paths = set()
    for r in rows:
        if not isinstance(r, (list, tuple)) or len(r) < 6:
            raise HTTPException(status_code=422, detail="数据源格式错误")
        name, category, path, weight, source, note = r[0], r[1], r[2], r[3], r[4], r[5]
        if not str(name).strip() or not str(category).strip() or not str(path).strip():
            raise HTTPException(status_code=422, detail="请补齐数据源名称、类别与目录")
        try:
            w = float(weight)
        except Exception:
            raise HTTPException(status_code=422, detail="采样权重必须是数字")
        if w < 0:
            raise HTTPException(status_code=422, detail="权重不能为负数")
        try:
            src = int(source)
        except Exception:
            src = -1
        if src not in (0, 1, 2):
            raise HTTPException(status_code=422, detail="数据来源不合法")
        note = str(note or "")
        if src == 1 and not note.strip():
            raise HTTPException(status_code=422, detail="Agent 生成数据需填写生成规则与种子")
        if src == 2 and not re.match(r"^https://\S+\s+\S", note.strip()):
            raise HTTPException(status_code=422, detail="公网数据需填写 HTTPS 来源与授权说明")
        norm = str(path).strip().rstrip("/")
        if norm in paths:
            raise HTTPException(status_code=422, detail="数据目录不可重复")
        paths.add(norm)
        out.append([str(name).strip(), str(category).strip(), norm, w, src, note.strip()])
    if not any(float(r[3]) > 0 for r in out):
        raise HTTPException(status_code=422, detail="权重总和必须大于零")
    return out


def update_draft_rows(db: Session, user: User, draft_id: int, rows: list) -> dict:
    d = get_draft_for_user(db, user, draft_id)
    if d.status != "draft":
        raise HTTPException(status_code=409, detail="草稿已确认或关闭")
    clean = _validate_rows(rows)
    d.rows = clean
    d.ds_changed = True
    vals = list(d.values)
    if not vals[3]:
        vals[3] = "已登记训练目录，验证与测试集独立固定"
        d.values = vals
        nxt = next((i for i, x in enumerate(vals) if not x), -1)
        d.index = nxt
    msgs = list(d.messages or [])
    msgs.append(_user("更新训练配方：\n" + "\n".join(f"- {r[0]} · {r[1]} · {ratio(clean, r)}" for r in clean)))
    extra = ""
    if d.index >= 0:
        extra = QUESTIONS[d.index]
    msgs.append(_assistant("已暂存。确认项目后，仅新派发的实验使用此配方。" + (" " + extra if extra else "")))
    d.messages = msgs
    editing = _project_for_draft(db, d) if d.kind == "modify" else None
    db.flush()
    return draft_dto(d, editing.info if editing else None, _draft_domain(db, user, d), editing)


def add_draft_test(db: Session, user: User, draft_id: int, name: str, path: str) -> dict:
    d = get_draft_for_user(db, user, draft_id)
    if d.status != "draft":
        raise HTTPException(status_code=409, detail="草稿已确认或关闭")
    name = (name or "").strip()
    path = (path or "").strip().rstrip("/")
    if not name or not path:
        raise HTTPException(status_code=422, detail="测试集名称与目录不能为空")
    if any(t[0] == name or t[1].rstrip("/") == path for t in d.tests) or any(str(r[2]).rstrip("/") == path for r in d.rows):
        raise HTTPException(status_code=422, detail="测试集名称和路径需独立")
    d.tests = list(d.tests) + [[name, path]]
    d.test_changed = True
    msgs = list(d.messages or [])
    msgs.append(_user("追加测试集：" + name))
    msgs.append(_assistant("已登记为独立测试集，不回写历史结果。"))
    d.messages = msgs
    editing = _project_for_draft(db, d) if d.kind == "modify" else None
    db.flush()
    return draft_dto(d, editing.info if editing else None, _draft_domain(db, user, d), editing)


def confirm_draft(db: Session, user: User, draft_id: int, brief: str = "") -> dict:
    d = get_draft_for_user(db, user, draft_id)
    if d.status != "draft":
        raise HTTPException(status_code=409, detail="草稿已处理")
    if not all(d.values):
        raise HTTPException(status_code=422, detail="项目档案尚未补齐")
    clean_rows = _validate_rows(d.rows)
    domain = detect_domain(d.values[1])
    if d.kind == "modify":
        p = get_owned_project(db, user, d.project_id)
        if domain != p.domain:
            raise HTTPException(status_code=422, detail="已有项目不能跨领域修改")
        domain = p.domain
    custom_names, keys = resolve_metrics(domain, d.values[4])
    if not keys:
        raise HTTPException(status_code=422, detail="未识别到可用指标")
    if not d.tests:
        raise HTTPException(status_code=422, detail="至少保留一个独立测试集")

    if d.kind == "new":
        project = Project(
            firm_id=user.firm_id, owner_id=user.id, name=d.values[0], domain=domain, share=False,
            info=list(d.values), metric_keys=keys, base_metrics=list(BASE[domain]), metric_names=custom_names,
        )
        db.add(project)
        db.flush()
        ver = ProjectConfigVersion(
            project_id=project.id, version=1, info=list(d.values), metric_keys=keys,
            base_metrics=list(BASE[domain]), dataset={"ver": 1, "rows": clean_rows},
            tests=copy.deepcopy(d.tests), brief=brief,
        )
        db.add(ver)
        db.flush()
        project.current_version_id = ver.id
    else:
        project = get_owned_project(db, user, d.project_id)
        prev = current_version(db, project)
        changed = d.test_changed or d.ds_changed or any(d.values[i] != prev.info[i] for i in range(6))
        if not changed:
            raise HTTPException(status_code=409, detail="未检测到项目变更")
        dataset = {"ver": (prev.dataset["ver"] + 1 if d.ds_changed else prev.dataset["ver"]), "rows": clean_rows}
        ver = ProjectConfigVersion(
            project_id=project.id, version=prev.version + 1, info=list(d.values), metric_keys=keys,
            base_metrics=prev.base_metrics, dataset=dataset, tests=copy.deepcopy(d.tests), brief=brief,
        )
        db.add(ver)
        db.flush()
        project.current_version_id = ver.id
        project.name = d.values[0]
        project.info = list(d.values)
        project.metric_keys = keys
        project.metric_names = custom_names
    for m in d.messages:
        db.add(ProjectMessage(project_id=project.id, user_id=user.id if m.get("role") == "user" else None,
                              role=m.get("role", "assistant"), content=m.get("content", "")))
    d.status = "confirmed"
    db.add(AuditLog(firm_id=user.firm_id, user_id=user.id, action="project.create" if d.kind == "new" else "project.modify",
                    detail={"project_id": project.id, "version": ver.version, "dataset_version": ver.dataset["ver"]}))
    db.commit()
    db.refresh(project)
    return project_dto(db, project, user)


def update_dataset(db: Session, user: User, project_id: int, rows: list, brief: str = "") -> dict:
    project = get_owned_project(db, user, project_id)
    clean = _validate_rows(rows)
    prev = current_version(db, project)
    new_ds = {"ver": prev.dataset["ver"] + 1, "rows": clean}
    ver = ProjectConfigVersion(
        project_id=project.id, version=prev.version + 1, info=list(prev.info), metric_keys=list(prev.metric_keys),
        base_metrics=list(prev.base_metrics), dataset=new_ds, tests=copy.deepcopy(prev.tests), brief=brief or prev.brief,
    )
    db.add(ver)
    db.flush()
    project.current_version_id = ver.id
    db.add(AuditLog(firm_id=user.firm_id, user_id=user.id, action="project.dataset", detail={"project_id": project.id, "dataset_version": new_ds["ver"]}))
    db.commit()
    db.refresh(project)
    return project_dto(db, project, user)


def append_test(db: Session, user: User, project_id: int, name: str, path: str) -> dict:
    project = get_owned_project(db, user, project_id)
    name = (name or "").strip()
    path = (path or "").strip().rstrip("/")
    if not name or not path:
        raise HTTPException(status_code=422, detail="测试集名称与目录不能为空")
    prev = current_version(db, project)
    tests = copy.deepcopy(prev.tests)
    if any(t[0] == name or t[1].rstrip("/") == path for t in tests) or any(r[2].rstrip("/") == path for r in prev.dataset["rows"]):
        raise HTTPException(status_code=422, detail="测试集名称和路径需独立")
    tests.append([name, path])
    ver = ProjectConfigVersion(
        project_id=project.id, version=prev.version + 1, info=list(prev.info), metric_keys=list(prev.metric_keys),
        base_metrics=list(prev.base_metrics), dataset=copy.deepcopy(prev.dataset), tests=tests, brief=prev.brief,
    )
    db.add(ver)
    db.flush()
    project.current_version_id = ver.id
    db.add(AuditLog(firm_id=user.firm_id, user_id=user.id, action="project.test_suite", detail={"project_id": project.id, "name": name}))
    db.commit()
    db.refresh(project)
    return project_dto(db, project, user)


def set_share(db: Session, user: User, project_id: int, share: bool) -> dict:
    project = get_owned_project(db, user, project_id)
    project.share = bool(share)
    db.add(AuditLog(firm_id=user.firm_id, user_id=user.id, action="project.share", detail={"project_id": project.id, "share": project.share}))
    db.commit()
    db.refresh(project)
    return project_dto(db, project, user)


def project_message(db: Session, user: User, project_id: int, text: str) -> dict:
    project = get_owned_project(db, user, project_id)
    inject = prompts.build_prompt(db, user.id, 1, {"项目": project.name, "消息": text})
    db.add(ProjectMessage(project_id=project.id, user_id=user.id, role="user", content=text, prompt_snapshot=inject))
    db.add(ProjectMessage(project_id=project.id, role="assistant", content="已收到。请在对话工作区修改档案、数据源或测试集，确认后生成新配置版本。"))
    db.commit()
    return {"messages": [{"role": "user", "content": text}, {"role": "assistant", "content": "已收到。请在对话工作区修改档案、数据源或测试集，确认后生成新配置版本。"}], "prompt": inject}


def list_drafts(db: Session, user: User) -> list[ConversationDraft]:
    return db.scalars(select(ConversationDraft).where(ConversationDraft.user_id == user.id, ConversationDraft.status == "draft").order_by(ConversationDraft.id.desc())).all()
