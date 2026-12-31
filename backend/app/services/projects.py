import copy
import json
import re
import threading
import time

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.events import bus
from app.db.base import local_str, utcnow
from app.models import (
    AuditLog,
    ConversationDraft,
    Goal,
    Project,
    ProjectConfigVersion,
    ProjectMessage,
    TrainingEnv,
    User,
)
from app.services import contract, prompts, remote_ssh, training_env, uploads
from app.services.metric_schema import (
    DEFAULT_METRIC_NAMES,
    DOMAIN_TASK_TYPES,
    TASK_TYPE_LABELS,
    defs_for_task,
    is_custom_metric_task,
    project_metric_defs,
    project_task_type,
    task_type_label,
    task_type_metric_count,
    test_kind_options,
    version_task_type,
)
from app.services.metric_schema import detect_task_type as detect_task_type_for
from app.services.sim import (
    EXAMPLES,
    FIELDS,
    NAMES,
    QUESTIONS,
    default_tests,
    goal_effective_concurrency,
    goal_gpu_count,
    metric_names,
    ratio,
)
from app.services.test_sets import make_test, test_kind, test_meta, test_parts

DOMAIN_WORDS = re.compile(r"声|音|降噪")
VISION_WORDS = re.compile(r"图|视觉|cnn|vision|image|检测|分割", re.I)
ANY_DOMAIN = re.compile(r"声|音|降噪|图|视觉|cnn", re.I)
PREFIX = re.compile(r"^(名称|任务|环境|数据|指标|约束)[：:]\s*([\s\S]+)")

TASK_TYPE_ALIASES = {
    "vision": "vision", "视觉": "vision",
    "acoustic": "acoustic", "声学": "acoustic",
    "generic": "generic", "通用": "generic",
    "wake_word": "wake_word", "wake-word": "wake_word", "wake word": "wake_word",
    "wakeword": "wake_word", "wake": "wake_word", "唤醒": "wake_word",
    "唤醒词": "wake_word", "语音唤醒": "wake_word",
    "asr": "asr", "语音识别": "asr", "语音转写": "asr",
}


def normalize_task_type_input(value) -> str:
    """归一化用户输入的任务类型（大小写不敏感，支持中文别名）；未知值抛 ValueError。"""
    text = str(value or "").strip()
    key = text.lower() if text.isascii() else text
    if key in TASK_TYPE_ALIASES:
        return TASK_TYPE_ALIASES[key]
    raise ValueError(f"未知项目类型：{text}")


def empty_base_metrics(count: int) -> list:
    """新建项目 / 切换任务类型后的基线：与指标数量等长的 None 列表（尚未测量）。

    方案 A：新项目不再把模板默认值写进基线，避免目标详情把没测过的模板值当成
    “当前最佳”。历史项目与历史版本保持原样，不做数据迁移。
    """
    return [None] * max(0, int(count))


def carry_base_metrics(prev: list | None, count: int) -> list:
    """沿用已有版本的基线；指标数量变化无法对应时整列置空（视为未测量）。"""
    vals = list(prev or [])
    if len(vals) != count:
        return empty_base_metrics(count)
    return vals


def metric_count_for(custom_names, task_type: str) -> int:
    """配置版本实际展示的指标个数（legacy 固定 3 个；唤醒 / 识别 2 个）。"""
    return len(custom_names) if custom_names else task_type_metric_count(task_type)


def task_type_options(domain: int | None) -> list[dict]:
    """可切换的任务类型选项：语音唤醒 / 语音识别 / 当前领域对应的 legacy 类型（去重）。"""
    legacy = DOMAIN_TASK_TYPES.get(domain if isinstance(domain, int) else 2, "generic")
    out: list[dict] = []
    for tt in ("wake_word", "asr", legacy):
        if any(item["value"] == tt for item in out):
            continue
        out.append({"value": tt, "label": TASK_TYPE_LABELS[tt]})
    return out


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


def resolve_task_metrics(domain: int, task_type: str, text: str) -> tuple[list[str] | None, list[int]]:
    """按项目任务类型解析指标：唤醒 / 识别项目固定使用 schema 指标（忽略用户自定义指标文字）。"""
    if is_custom_metric_task(task_type):
        names = list(DEFAULT_METRIC_NAMES[task_type])
        return names, list(range(len(names)))
    return resolve_metrics(domain, text)


def _draft_task_type(draft) -> str:
    values = getattr(draft, "values", None) or []
    task = str(values[1]) if len(values) > 1 and values[1] else ""
    return detect_task_type_for(task, detect_domain(task))


def _require_wake_project(task_type: str, kind: str) -> None:
    if kind and task_type != "wake_word":
        raise HTTPException(status_code=422, detail="仅语音唤醒项目支持唤醒/误唤醒测试集类型")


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


def project_breed_envs(db: Session, project: Project) -> list[TrainingEnv]:
    """项目绑定的有效繁衍环境（存在且属于项目属主），按项目绑定顺序返回。"""
    return training_env.valid_envs_for_owner(db, project.owner_id, project.breed_env_ids)


def project_general_envs(db: Session, project: Project) -> list[TrainingEnv]:
    """项目绑定的有效通用环境（存在且属于项目属主，kind=general），按项目绑定顺序返回。"""
    return [
        e for e in training_env.valid_envs_for_owner(db, project.owner_id, project.general_env_ids)
        if training_env.env_kind(e) == "general"
    ]


def _director_review_interval_minutes(project: Project) -> int:
    """项目生效的定时复盘间隔（分钟）：NULL 回退默认 60；0 表示关闭定时复盘。"""
    raw = getattr(project, "director_review_interval_minutes", None)
    if raw is None:
        return 60
    try:
        val = int(raw)
    except (TypeError, ValueError):
        return 60
    return max(0, val)


def project_dto(db: Session, project: Project, user: User, with_goals: bool = True, with_messages: bool = True) -> dict:
    ver = current_version(db, project)
    owner = project.owner_id == user.id
    ds = copy.deepcopy(ver.dataset)
    if not owner:
        for r in ds["rows"]:
            r[2] = "（共享项目隐藏路径）"
    goals = db.scalars(select(Goal).where(Goal.project_id == project.id).order_by(Goal.id)).all()
    # 训练环境：env_id 对所有可见 viewer 返回（共享成员据此知道项目是否处于真实训练模式）；
    # env 摘要含主机/用户名，仅在项目属主查看且环境同属该项目属主时返回，避免向共享成员泄露。
    env = db.get(TrainingEnv, project.env_id) if project.env_id else None
    if env is not None and env.owner_id != project.owner_id:
        env = None
    test_env = db.get(TrainingEnv, project.test_env_id) if project.test_env_id else None
    if test_env is not None and test_env.owner_id != project.owner_id:
        test_env = None
    # 繁衍环境（多选）：id 列表对所有可见成员返回，摘要仅属主可见
    breed_envs = project_breed_envs(db, project)
    # 通用环境（多选）：同繁衍环境，id 列表对所有可见成员返回，摘要仅属主可见
    general_envs = project_general_envs(db, project)
    tt = project_task_type(project)
    resource_options = training_env.resource_options(env) if (owner and env is not None) else training_env.resource_options(None)
    dto = {
        "id": project.id, "firm_id": project.firm_id, "owner_id": project.owner_id,
        "owner_name": project.owner.name if project.owner else "",
        "name": project.name, "domain": project.domain, "share": project.share, "mine": owner,
        "version": ver.version, "info": ver.info, "metric_keys": ver.metric_keys,
        "base_metrics": ver.base_metrics, "metric_names": metric_names(project),
        "task_type": tt, "task_type_label": task_type_label(tt),
        "task_type_options": task_type_options(project.domain),
        "metric_defs": project_metric_defs(project), "test_kind_options": test_kind_options(tt),
        "resource_options": resource_options,
        "labels": ver.metric_keys, "dataset": ds, "dataset_version": ds["ver"],
        "dataset_manifest": list(getattr(ver, "dataset_manifest", None) or []),
        "tests": ver.tests, "brief": ver.brief if owner else "",
        "env_id": env.id if env is not None else None,
        "env": training_env.env_summary(env) if owner else None,
        "test_env_id": project.test_env_id,
        "test_env": training_env.env_summary(test_env) if owner else None,
        "breed_env_ids": [e.id for e in breed_envs],
        "breed_envs": [training_env.env_summary(e) for e in breed_envs] if owner else [],
        "general_env_ids": [e.id for e in general_envs],
        "general_envs": [training_env.env_summary(e) for e in general_envs] if owner else [],
        "contract": project.contract,
        "run_command": getattr(project, "run_command", None) or "",
        # 模型训练专家定时复盘间隔（分钟）：0 表示关闭定时复盘；未设置回退默认 60
        "director_review_interval_minutes": _director_review_interval_minutes(project),
        "created_at": local_str(project.created_at), "updated_at": local_str(project.updated_at),
    }
    if with_goals:
        dto["goals"] = [goal_summary(db, g) for g in goals]
    if with_messages and owner:
        rows = db.scalars(
            select(ProjectMessage).where(ProjectMessage.project_id == project.id).order_by(ProjectMessage.id)
        ).all()
        dto["messages"] = [
            {
                "id": m.id,
                "role": m.role,
                "content": m.content or "",
                "created_at": local_str(m.created_at),
            }
            for m in rows
        ]
    else:
        dto["messages"] = []
    return dto


def goal_summary(db: Session, goal) -> dict:
    from app.models import Experiment
    from app.services import controls
    from app.services.sim import desc

    pending = controls.pending_action(goal.id)
    # 只统计运行中 / 历史实验数量：按 state 聚合计数，避免把该目标全部实验整行（含日志/指标 JSON）读进内存
    # （大目标上万条实验时整行加载会让 GET /projects、项目详情等接口耗时到秒级）
    state_counts = db.execute(
        select(Experiment.state, func.count()).where(Experiment.goal_id == goal.id).group_by(Experiment.state)
    ).all()
    live_count = sum(int(cnt) for state, cnt in state_counts if state == "running")
    hist_count = sum(int(cnt) for state, cnt in state_counts if state != "running")
    return {
        "id": goal.id, "project_id": goal.project_id, "name": goal.name,
        "state": controls.apply_pending(goal.state, pending),
        "archived": goal.archived_at is not None,
        "target": goal.target, "desc": desc(goal), "version": goal.version, "n": goal.n,
        "slots": goal.slots,
        "gpus_per_experiment": goal_gpu_count(goal),
        "execution_mode": "executor" if str(getattr(goal, "execution_mode", "") or "") == "executor" else "platform",
        "effective_concurrency": goal_effective_concurrency(goal),
        "tests": goal.tests, "live_count": live_count, "hist_count": hist_count,
        "best": goal.best, "top": goal.top, "held": goal.held or [], "from_goal_id": goal.from_goal_id,
        "guide": goal.guide or "",
        "conditions": goal.conditions or [],
        "subagent_max_parallel": (
            int(goal.subagent_max_parallel) if goal.subagent_max_parallel is not None else 3
        ),
    }


def _draft_breed_raw_ids(d: ConversationDraft, project=None):
    """草稿生效的繁衍环境原始 id 列表：优先草稿自身；modify 草稿为 None 时回退项目当前绑定。"""
    raw = getattr(d, "breed_env_ids", None)
    if raw is None and d.kind == "modify" and project is not None:
        raw = getattr(project, "breed_env_ids", None)
    return raw


def _draft_general_raw_ids(d: ConversationDraft, project=None):
    """草稿生效的通用环境原始 id 列表：优先草稿自身；modify 草稿为 None 时回退项目当前绑定。"""
    raw = getattr(d, "general_env_ids", None)
    if raw is None and d.kind == "modify" and project is not None:
        raw = getattr(project, "general_env_ids", None)
    return raw


def _draft_messages_dto(messages, fallback_created_at: str | None = None) -> list:
    """草稿消息 DTO：助手消息补充有序片段 segments（旧数据缺失时返回 []），并保持旧字段兼容。"""
    out: list = []
    for m in messages or []:
        if not isinstance(m, dict):
            out.append(m)
            continue
        if m.get("role") == "user" and m.get("status") == "queued":
            # 排队占位消息（等待 drain 进本轮请求）不在历史里展示，由排队接口/SSe 另行呈现
            continue
        item = dict(m)
        item.pop("from_history", None)
        if item.get("role") == "assistant":
            segs = item.get("segments")
            item["segments"] = [dict(seg) for seg in segs if isinstance(seg, dict)] if isinstance(segs, list) else []
            tools = item.get("tools")
            if isinstance(tools, list):
                item["tools"] = [
                    {**t, "created_at": t.get("created_at") or ""} if isinstance(t, dict) else t
                    for t in tools
                ]
        out.append(item)
    # 旧草稿的种子开场消息（创建时未写 created_at）：整条对话只有这一条且没时间时，用草稿创建时间兜底，
    # 避免界面显示「时间未知」；其余历史消息保持原样。
    if fallback_created_at and len(out) == 1 and isinstance(out[0], dict) and not out[0].get("created_at"):
        out[0]["created_at"] = fallback_created_at
    return out


_CONTRACT_DIFF_IGNORED_KEYS = ("checked_at",)


def _contract_fingerprint(contract) -> object:
    """契约校验结果的语义指纹：忽略校验时间 checked_at（每次重新校验都会变），其余字段（ok / 未通过项 / 环境等）变化才算变化。"""
    if not isinstance(contract, dict) or not contract:
        return None
    data = {k: v for k, v in contract.items() if k not in _CONTRACT_DIFF_IGNORED_KEYS}
    try:
        return json.dumps(data, ensure_ascii=False, sort_keys=True, default=str)
    except Exception:  # noqa: BLE001 不可序列化时退化为原始值比较
        return json.dumps(contract, ensure_ascii=False, sort_keys=True, default=str)


def _draft_contract_changed(db: Session | None, d: ConversationDraft, project) -> bool:
    """修改草稿的契约校验结果是否与项目现有契约不同（仅修改草稿且草稿自身做过契约校验时才算）。"""
    draft_contract = getattr(d, "contract", None)
    if not draft_contract:
        return False
    return _contract_fingerprint(draft_contract) != _contract_fingerprint(getattr(project, "contract", None))


def _draft_effective_env_id(d: ConversationDraft, project):
    """草稿生效的训练环境 id：优先草稿自身绑定，modify 草稿未单独绑定时回退项目绑定。"""
    env_id = getattr(d, "env_id", None)
    if env_id is None and project is not None:
        env_id = getattr(project, "env_id", None)
    return env_id


def contract_fix_pending(d: ConversationDraft, project=None) -> bool:
    """草稿的初始指令（契约修复 / 初始消息）是否尚未被 Agent 消费（draft_agent_turn 消费后会把 contract_fix_upto 清空）。"""
    upto = getattr(d, "contract_fix_upto", None)
    if getattr(d, "kind", None) != "modify" or not isinstance(upto, int):
        return False
    msgs = d.messages if isinstance(d.messages, list) else []
    if upto < 0 or upto >= len(msgs):
        return False
    msg = msgs[upto]
    return isinstance(msg, dict) and msg.get("role") == "user" and bool(str(msg.get("content") or "").strip())


def take_pending_initial_message(d: ConversationDraft) -> tuple[str, int] | None:
    """取出尚未被 Agent 消费的初始指令（内容与消息下标），并清空待消费标记（只消费一次）。"""
    if not contract_fix_pending(d):
        return None
    upto = int(d.contract_fix_upto)
    content = str(d.messages[upto].get("content") or "")
    d.contract_fix_upto = None
    return content, upto


def _modify_draft_seed_messages(db: Session, project_id: int, created_at: str) -> list:
    history = _project_conversation_seed(db, project_id)
    return history + [{
        "role": "assistant",
        "content": "**修改项目**：选择档案中的一项，或输入「环境：CPU 8 核」。",
        "created_at": created_at,
    }]


def prepare_initial_message(db: Session, user: User, project: Project, d: ConversationDraft, prompt: str) -> ConversationDraft:
    """为修改草稿预置一条初始用户指令（追加到 messages 末尾，由后端首轮对话自动执行；已消费后才可再次准备）。"""
    prompt = str(prompt or "").strip()
    if not prompt or d.kind != "modify":
        return d
    if getattr(d, "contract_fix_upto", None) is not None:
        return d
    msgs = list(d.messages or [])
    msgs.append({"role": "user", "content": prompt, "created_at": local_str(utcnow()) or ""})
    d.messages = msgs
    d.contract_fix_upto = len(msgs) - 1
    if d.contract_fix_prompt:
        db.add(AuditLog(
            firm_id=user.firm_id, user_id=user.id, action="project.contract.fix",
            detail={"project_id": project.id, "draft_id": d.id},
        ))
    return d


def draft_dto(d: ConversationDraft, current_info: list | None = None, domain: int | None = None, project=None, db=None) -> dict:
    tt = project_task_type(project) if project is not None else _draft_task_type(d)
    _, keys = resolve_task_metrics(domain, tt, d.values[4]) if domain is not None else (None, [])
    complete = all(d.values) and len(d.rows) > 0 and len(keys) > 0
    if db is not None:
        breed_envs = training_env.valid_envs_for_owner(db, d.user_id, _draft_breed_raw_ids(d, project))
        breed_env_ids = [e.id for e in breed_envs]
        general_envs = [
            e for e in training_env.valid_envs_for_owner(db, d.user_id, _draft_general_raw_ids(d, project))
            if training_env.env_kind(e) == "general"
        ]
        general_env_ids = [e.id for e in general_envs]
    else:
        breed_envs = []
        breed_env_ids = training_env.normalize_env_ids(_draft_breed_raw_ids(d, project))
        general_envs = []
        general_env_ids = training_env.normalize_env_ids(_draft_general_raw_ids(d, project))
    changed = True
    if d.kind == "modify" and project is not None and current_info is not None:
        env_changed = getattr(d, "env_id", None) is not None and getattr(d, "env_id", None) != getattr(project, "env_id", None)
        test_env_changed = getattr(d, "test_env_id", None) is not None and getattr(d, "test_env_id", None) != getattr(project, "test_env_id", None)
        if db is not None:
            project_breed_ids = [e.id for e in project_breed_envs(db, project)]
        else:
            project_breed_ids = training_env.normalize_env_ids(getattr(project, "breed_env_ids", None))
        breed_env_changed = (
            getattr(d, "breed_env_ids", None) is not None and breed_env_ids != project_breed_ids
        )
        if db is not None:
            project_general_ids = [e.id for e in project_general_envs(db, project)]
        else:
            project_general_ids = training_env.normalize_env_ids(getattr(project, "general_env_ids", None))
        general_env_changed = (
            getattr(d, "general_env_ids", None) is not None and general_env_ids != project_general_ids
        )
        # 仅训练契约校验结果变化（如 Agent 修复 orbit_metrics.py 后草稿校验通过）也视为项目变更
        contract_changed = _draft_contract_changed(db, d, project)
        changed = bool(
            d.test_changed or d.ds_changed
            or any(d.values[i] != current_info[i] for i in range(6))
            or env_changed or test_env_changed or breed_env_changed or general_env_changed
            or contract_changed
        )
    contract = getattr(d, "contract", None)
    if (
        contract is None
        and d.kind == "modify"
        and project is not None
        and getattr(d, "env_id", None) == getattr(project, "env_id", None)
        and getattr(d, "test_env_id", None) == getattr(project, "test_env_id", None)
    ):
        # 修改草稿未换环境且尚未重新校验时，只读回退展示项目最近一次契约（不写回草稿）
        contract = getattr(project, "contract", None)
    job = _confirm_job(d.id)
    confirming = d.status == "confirming"
    confirm_error = (job.get("error") or "") if d.status == "draft" else ""
    if d.status == "confirmed":
        confirm_project_id = job.get("project_id") or d.project_id
    else:
        confirm_project_id = None
    return {
        "id": d.id, "kind": d.kind, "project_id": d.project_id, "env_id": getattr(d, "env_id", None),
        "status": d.status, "confirming": confirming, "confirm_error": confirm_error,
        "confirm_project_id": confirm_project_id,
        "test_env_id": getattr(d, "test_env_id", None),
        "breed_env_ids": breed_env_ids,
        "breed_envs": [training_env.env_summary(e) for e in breed_envs],
        "general_env_ids": general_env_ids,
        "general_envs": [training_env.env_summary(e) for e in general_envs],
        "values": d.values, "rows": d.rows,
        "tests": d.tests, "messages": _draft_messages_dto(d.messages, local_str(d.created_at)), "index": d.index, "test_changed": d.test_changed,
        "ds_changed": d.ds_changed, "keys": keys, "ready": bool(complete), "changed": changed,
        "task_type": tt, "task_type_label": task_type_label(tt),
        "task_type_options": task_type_options(domain if domain is not None else getattr(project, "domain", None)),
        "metric_defs": defs_for_task(project, tt), "test_kind_options": test_kind_options(tt),
        "fields": FIELDS, "questions": QUESTIONS, "examples": EXAMPLES,
        "context_summary": d.context_summary or "", "summary_upto": int(d.summary_upto or 0),
        "pending_question": getattr(d, "pending_question", None),
        "contract": contract,
        "contract_fix": bool(str(getattr(d, "contract_fix_prompt", None) or "").strip()),
        "contract_fix_pending": contract_fix_pending(d, project),
        "contract_fix_prompt": str(getattr(d, "contract_fix_prompt", None) or "") or None,
    }


def _assistant(content: str, agent: dict | None = None) -> dict:
    msg = {"role": "assistant", "content": content}
    if agent:
        msg["agent"] = agent
    return msg


def _user(content: str) -> dict:
    return {"role": "user", "content": content}


def _project_conversation_seed(db: Session, project_id: int, limit: int = 80) -> list:
    """项目历史对话 → 修改草稿开场历史消息（仅 user/assistant 非空正文；标记 from_history 避免确认时重复写入）。"""
    rows = db.scalars(
        select(ProjectMessage).where(ProjectMessage.project_id == project_id).order_by(ProjectMessage.id)
    ).all()
    out: list = []
    for m in rows:
        if m.role not in ("user", "assistant"):
            continue
        content = (m.content or "").strip()
        if not content:
            continue
        item = {"role": m.role, "content": content, "from_history": True}
        ts = local_str(m.created_at)
        if ts:
            item["created_at"] = ts
        out.append(item)
    if limit and len(out) > limit:
        out = out[-limit:]
    return out


def _modify_draft_seed_messages(db: Session, project_id: int, created_at: str) -> list:
    history = _project_conversation_seed(db, project_id)
    return history + [{
        "role": "assistant",
        "content": "**修改项目**：选择档案中的一项，或输入「环境：CPU 8 核」。",
        "created_at": created_at,
    }]


def create_draft(
    db: Session, user: User, kind: str, project_id: int | None = None,
    *, auto_fix_contract: bool = False, message: str | None = None,
) -> ConversationDraft:
    if user.firm_id is None:
        raise HTTPException(status_code=403, detail="平台管理员不能创建项目草稿")
    if kind not in ("new", "modify"):
        raise HTTPException(status_code=422, detail="kind 只能是 new 或 modify")
    values = [""] * 6
    rows: list = []
    tests = default_tests()
    created_at = local_str(utcnow()) or ""
    messages = [{
        "role": "assistant",
        "content": "### 你好，我是 Orbit\n我们一起补齐实验资料。可以分多轮回答，也可以用 Markdown 和代码块。\n\n" + QUESTIONS[0],
        "created_at": created_at,
    }]
    index = 0
    env_id = None
    test_env_id = None
    breed_env_ids: list[int] = []
    general_env_ids: list[int] = []
    contract_fix_prompt = None
    initial_message = ""
    if kind == "modify":
        if project_id is None:
            raise HTTPException(status_code=422, detail="修改项目需要 project_id")
        project = get_owned_project(db, user, project_id)
        ver = current_version(db, project)
        values = list(ver.info)
        rows = copy.deepcopy(ver.dataset["rows"])
        tests = copy.deepcopy(ver.tests)
        messages = _modify_draft_seed_messages(db, project_id, created_at)
        index = -1
        env_id = project.env_id  # 保留项目已有的训练环境绑定
        test_env_id = project.test_env_id  # 保留项目已有的测试环境绑定
        breed_env_ids = training_env.normalize_env_ids(project.breed_env_ids)  # 复制项目当前的繁衍环境绑定
        general_env_ids = training_env.normalize_env_ids(project.general_env_ids)  # 复制项目当前的通用环境绑定
        extra = str(message or "").strip()
        if auto_fix_contract:
            # 契约修复草稿：按项目当前契约校验结果生成初始修复指令
            instruction = contract.contract_fix_instruction(getattr(project, "contract", None))
            if extra:
                instruction += "\n\n补充说明：" + extra
            contract_fix_prompt = instruction
            messages = messages + [{"role": "user", "content": instruction, "created_at": created_at}]
            index = len(messages) - 1
        elif extra:
            # 通用初始指令：预置一条用户消息，草稿加载后由对话流自动发起（仅消费一次）
            initial_message = extra
            messages = messages + [{"role": "user", "content": extra, "created_at": created_at}]
            index = len(messages) - 1
    d = ConversationDraft(
        firm_id=user.firm_id, user_id=user.id, project_id=project_id, env_id=env_id, test_env_id=test_env_id,
        breed_env_ids=breed_env_ids, general_env_ids=general_env_ids,
        kind=kind, values=values, rows=rows, tests=tests, messages=messages, index=index, status="draft",
        contract_fix_prompt=contract_fix_prompt,
        contract_fix_upto=(len(messages) - 1) if (contract_fix_prompt or initial_message) else None,
    )
    db.add(d)
    db.flush()
    if contract_fix_prompt:
        db.add(AuditLog(
            firm_id=user.firm_id, user_id=user.id, action="project.contract.fix",
            detail={"project_id": project_id, "draft_id": d.id},
        ))
    return d


def set_project_run_command(db: Session, user: User, project_id: int, command) -> dict:
    """保存项目级默认训练启动命令模板（空串表示清空，恢复平台默认模板）。"""
    project = get_owned_project(db, user, project_id)
    if command is not None and not isinstance(command, str):
        raise HTTPException(status_code=422, detail="训练启动命令必须是字符串")
    text = str(command or "").strip()
    if len(text) > 1000:
        raise HTTPException(status_code=422, detail="训练启动命令不能超过 1000 字")
    project.run_command = text or None
    db.add(AuditLog(
        firm_id=project.firm_id,
        user_id=user.id,
        action="project.run_command",
        detail={"project_id": project.id, "command": text[:300]},
    ))
    db.commit()
    db.refresh(project)
    return project_dto(db, project, user)


def set_project_breeding_envs(db: Session, user: User, project_id: int, raw_ids) -> list[int]:
    """绑定/解绑项目繁衍环境（多选列表）：owner 校验、校验环境归属、去重保持顺序并写审计日志。"""
    project = get_owned_project(db, user, project_id)
    ids = training_env.clean_submitted_env_ids(db, user.id, raw_ids, expected_kind="breeding")
    project.breed_env_ids = ids
    db.add(AuditLog(
        firm_id=project.firm_id,
        user_id=user.id,
        action="project.breeding_envs",
        detail={"project_id": project.id, "env_ids": ids},
    ))
    db.commit()
    db.refresh(project)
    return list(project.breed_env_ids or [])


def set_draft_breeding_envs(db: Session, user: User, draft_id: int, raw_ids) -> ConversationDraft:
    """草稿阶段绑定/解绑繁衍环境（多选列表）；返回更新后的草稿。"""
    draft = get_draft_for_user(db, user, draft_id)
    draft.breed_env_ids = training_env.clean_submitted_env_ids(db, user.id, raw_ids, expected_kind="breeding")
    db.commit()
    db.refresh(draft)
    return draft


def set_project_general_envs(db: Session, user: User, project_id: int, raw_ids) -> list[int]:
    """绑定/解绑项目通用环境（多选列表）：owner 校验、校验环境归属与 kind=general、去重保持顺序并写审计日志。"""
    project = get_owned_project(db, user, project_id)
    ids = training_env.clean_submitted_env_ids(db, user.id, raw_ids, expected_kind="general")
    project.general_env_ids = ids
    db.add(AuditLog(
        firm_id=project.firm_id,
        user_id=user.id,
        action="project.general_envs",
        detail={"project_id": project.id, "env_ids": ids},
    ))
    db.commit()
    db.refresh(project)
    return list(project.general_env_ids or [])


def set_draft_general_envs(db: Session, user: User, draft_id: int, raw_ids) -> ConversationDraft:
    """草稿阶段绑定/解绑通用环境（多选列表）；返回更新后的草稿。"""
    draft = get_draft_for_user(db, user, draft_id)
    draft.general_env_ids = training_env.clean_submitted_env_ids(db, user.id, raw_ids, expected_kind="general")
    db.commit()
    db.refresh(draft)
    return draft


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


_TEST_UPDATE_KEYS = ("测试集", "追加测试集", "测试集列表")
_ROW_REPLACE_KEYS = ("训练集", "训练数据", "训练数据源", "训练集列表")
_ROW_APPEND_KEYS = ("追加训练集", "追加训练数据", "追加训练数据源")
_ROW_SOURCE_VALUES = {
    "本地目录": 0, "本地": 0, "现有目录": 0, "0": 0,
    "agent生成": 1, "agent生成数据": 1, "生成": 1, "1": 1,
    "公网下载": 2, "公网数据": 2, "公网": 2, "2": 2,
}


def _cmp_dir(path) -> str:
    """目录比较用规范化（去首尾空白与末尾斜杠，不改变展示用原路径）。"""
    return str(path or "").strip().rstrip("/\\")


def _parse_agent_row(item) -> tuple[dict | None, str]:
    """解析 update_profile 给出的一条训练数据源；返回 (规范化条目, 错误信息)。"""
    if not isinstance(item, dict):
        return None, "每项训练数据需为对象（含 名称、类别、路径）"

    def pick(*keys):
        for k in keys:
            if k in item and item[k] is not None:
                return item[k], True
        return "", False

    name = str(pick("名称", "name")[0]).strip()
    category = str(pick("类别", "category")[0]).strip()
    path = str(pick("路径", "path")[0]).strip()
    if not name or not category or not path:
        return None, "每项训练数据需包含 名称、类别、路径"
    weight_raw, has_weight = pick("权重", "weight")
    if not has_weight or str(weight_raw).strip() == "":
        weight, has_weight = 1.0, False
    else:
        try:
            weight = float(weight_raw)
        except Exception:
            return None, f"训练数据「{name}」的权重必须是数字"
        if weight < 0:
            return None, f"训练数据「{name}」的权重不能为负数"
    source_raw, has_source = pick("来源", "source")
    if not has_source or str(source_raw).strip() == "":
        source, has_source = 0, False
    elif isinstance(source_raw, bool):
        return None, f"训练数据「{name}」的来源不合法"
    elif isinstance(source_raw, (int, float)):
        source = int(source_raw)
    else:
        source = _ROW_SOURCE_VALUES.get(str(source_raw).strip().lower().replace(" ", ""), -1)
    if source not in (0, 1, 2):
        return None, f"训练数据「{name}」的来源只能是 本地目录 / Agent 生成 / 公网下载"
    note_raw, has_note = pick("说明", "note", "备注")
    note = str(note_raw or "").strip()
    return {
        "名称": name[:80], "类别": category[:40], "路径": path[:400], "权重": weight,
        "来源": source, "说明": note[:300],
        "given": {"权重": has_weight, "来源": has_source, "说明": has_note},
    }, ""


def _validate_agent_rows(draft: ConversationDraft, candidate: list) -> tuple[list | None, str]:
    try:
        clean = _validate_rows(candidate)
    except HTTPException as exc:
        return None, str(exc.detail)
    test_paths = {_cmp_dir(t[1]) for t in (draft.tests or []) if isinstance(t, (list, tuple)) and len(t) >= 2}
    for r in clean:
        if _cmp_dir(r[2]) in test_paths:
            return None, f"训练目录 {r[2]} 与独立测试集目录相同，请为测试集使用独立目录"
    return clean, ""


def _apply_agent_row_updates(draft: ConversationDraft, updates: dict) -> tuple[list[str], list[str]]:
    """处理 update_profile 的 训练集（完整替换列表）/ 追加训练集（按名称或路径合并）。"""
    applied: list[str] = []
    rejected: list[str] = []
    replace_items = next((updates[k] for k in _ROW_REPLACE_KEYS if isinstance(updates.get(k), list)), None)
    append_items = next((updates[k] for k in _ROW_APPEND_KEYS if isinstance(updates.get(k), list)), None)
    if replace_items is None and append_items is None:
        return applied, rejected
    current = [list(r) for r in (draft.rows or [])]
    candidate = current
    ok = True
    if replace_items is not None:
        parsed = []
        for item in replace_items:
            row, err = _parse_agent_row(item)
            if row is None:
                rejected.append(f"训练集（{err}）")
                ok = False
                break
            parsed.append([row["名称"], row["类别"], row["路径"], row["权重"], row["来源"], row["说明"]])
        if ok:
            candidate = parsed
    if ok and append_items is not None:
        merged = [list(r) for r in candidate]
        for item in append_items:
            row, err = _parse_agent_row(item)
            if row is None:
                rejected.append(f"训练集（{err}）")
                ok = False
                break
            by_name = next((i for i, r in enumerate(merged) if r[0] == row["名称"]), None)
            by_path = next((i for i, r in enumerate(merged) if _cmp_dir(r[2]) == _cmp_dir(row["路径"])), None)
            if by_name is not None and by_path is not None and by_name != by_path:
                rejected.append(f"训练集（「{row['名称']}」与目录 {row['路径']} 分别属于不同数据源，无法合并）")
                ok = False
                break
            idx = by_name if by_name is not None else by_path
            if idx is None:
                merged.append([row["名称"], row["类别"], row["路径"], row["权重"], row["来源"], row["说明"]])
            else:
                old = merged[idx]
                merged[idx] = [
                    row["名称"], row["类别"], row["路径"],
                    row["权重"] if row["given"]["权重"] else old[3],
                    row["来源"] if row["given"]["来源"] else old[4],
                    row["说明"] if row["given"]["说明"] else (old[5] if len(old) > 5 else ""),
                ]
        if ok:
            candidate = merged
    if not ok:
        return applied, rejected
    clean, err = _validate_agent_rows(draft, candidate)
    if clean is None:
        rejected.append(f"训练集（{err}）")
        return applied, rejected
    if clean != current:
        draft.rows = clean
        draft.ds_changed = True
    applied.append("训练集")
    return applied, rejected


def _apply_agent_test_updates(draft: ConversationDraft, updates: dict) -> tuple[list[str], list[str]]:
    """处理 update_profile 的 测试集：按名称或路径追加/更新独立测试集（不删除已有测试集）。

    每项支持 dict（名称/路径 + 可选 描述/description、类型/kind）或 list/tuple（[名称, 路径, 描述?, 类型?]）。
    未提供描述时：新增项描述为空；更新已有项保留原描述。类型仅语音唤醒项目支持 wake / false_wake（中文别名 唤醒 / 误唤醒），
    未提供时新增项为空、更新已有项保留原类型。空类型仍存为 [name, path, description]，非空存为 [name, path, description, kind]。
    """
    from app.services.metric_schema import normalize_test_kind

    applied: list[str] = []
    rejected: list[str] = []
    items = next((updates[k] for k in _TEST_UPDATE_KEYS if isinstance(updates.get(k), list)), None)
    if items is None:
        return applied, rejected
    task_type = _draft_task_type(draft)
    parsed: list[tuple[str, str, str, bool, str, bool]] = []
    for item in items:
        if isinstance(item, dict):
            name = str(item.get("名称") or item.get("name") or "").strip()
            path = str(item.get("路径") or item.get("path") or "").strip()
            has_desc = ("描述" in item) or ("description" in item)
            desc = str(item.get("描述") if item.get("描述") is not None else (item.get("description") or "")).strip()[:300]
            has_kind = ("类型" in item) or ("kind" in item)
            raw_kind = item.get("类型") if item.get("类型") is not None else (item.get("kind") or "")
        elif isinstance(item, (list, tuple)) and len(item) >= 2:
            name, path = str(item[0]).strip(), str(item[1]).strip()
            has_desc = len(item) >= 3
            desc = str(item[2] or "").strip()[:300] if has_desc else ""
            has_kind = len(item) >= 4
            raw_kind = item[3] if has_kind else ""
        else:
            rejected.append("测试集（每项需包含 名称 与 路径）")
            return applied, rejected
        if not name or not path:
            rejected.append("测试集（名称与路径不能为空）")
            return applied, rejected
        kind = ""
        if has_kind:
            try:
                kind = normalize_test_kind(raw_kind)
            except ValueError:
                rejected.append(f"测试集（未知测试集类型：{str(raw_kind).strip() or '空'}）")
                return applied, rejected
            if kind and task_type != "wake_word":
                rejected.append("测试集（仅语音唤醒项目支持唤醒/误唤醒测试集类型）")
                return applied, rejected
        parsed.append((name[:80], path[:400], desc, has_desc, kind, has_kind))
    old_tests = [list(t) for t in (draft.tests or [])]
    tests = [list(t) for t in old_tests]
    row_paths = {_cmp_dir(r[2]) for r in (draft.rows or []) if len(r) >= 3}
    for name, path, desc, has_desc, kind, has_kind in parsed:
        if _cmp_dir(path) in row_paths:
            rejected.append(f"测试集（目录 {path} 与训练数据目录相同，独立测试集需使用独立目录）")
            return applied, rejected
        by_name = next((i for i, t in enumerate(tests) if test_parts(t)[0] == name), None)
        by_path = next((i for i, t in enumerate(tests) if _cmp_dir(test_parts(t)[1]) == _cmp_dir(path)), None)
        if by_name is not None and by_path is not None and by_name != by_path:
            rejected.append(f"测试集（「{name}」与目录 {path} 分别已被不同测试集占用）")
            return applied, rejected
        idx = by_name if by_name is not None else by_path
        if idx is None:
            tests.append(make_test(name, path, desc if has_desc else "", kind if has_kind else ""))
        else:
            old_desc = test_parts(tests[idx])[2]
            old_kind = test_kind(tests[idx])
            tests[idx] = make_test(name, path, desc if has_desc else old_desc, kind if has_kind else old_kind)
    old_norm = [make_test(test_parts(t)[0], test_parts(t)[1], test_parts(t)[2], test_kind(t)) for t in old_tests]
    new_norm = [make_test(test_parts(t)[0], test_parts(t)[1], test_parts(t)[2], test_kind(t)) for t in tests]
    if new_norm != old_norm:
        draft.test_changed = True
    if tests != old_tests:
        draft.tests = tests
    applied.append("测试集")
    return applied, rejected


def _apply_agent_updates(d: ConversationDraft, editing, updates: dict) -> tuple[list[str], list[str]]:
    """把模型给出的档案字段、训练数据源与独立测试集更新写入草稿（逐项校验），返回 (已记录, 未采纳)。"""
    vals = list(d.values)
    applied: list[str] = []
    rejected: list[str] = []
    short = {"名称": "项目名称", "任务": "研究任务", "环境": "运行环境", "数据": "数据与划分", "指标": "指标", "约束": "执行与约束"}
    fields_applied = False
    for raw_name, value in (updates or {}).items():
        if not isinstance(value, (str, int, float)) or isinstance(value, bool):
            continue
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
        fields_applied = True
    # 训练数据源先于测试集处理：测试集校验会对照最新的训练目录
    row_applied, row_rejected = _apply_agent_row_updates(d, updates or {})
    test_applied, test_rejected = _apply_agent_test_updates(d, updates or {})
    # 训练数据源写入后，若「数据与划分」尚未填写，给一个与界面一致的默认说明
    if row_applied and not vals[3]:
        vals[3] = "已登记训练目录，验证与测试集独立固定"
        fields_applied = True
    applied.extend(row_applied)
    applied.extend(test_applied)
    rejected.extend(row_rejected)
    rejected.extend(test_rejected)
    if fields_applied or applied:
        d.values = vals
        domain = editing.domain if editing is not None else detect_domain(vals[1] or "")
        task_type = project_task_type(editing) if editing is not None else detect_task_type_for(vals[1] or "", domain)
        nxt = next((i for i, x in enumerate(vals) if not x), -1)
        if vals[1] and vals[4] and not resolve_task_metrics(domain, task_type, vals[4])[1]:
            nxt = 4
        d.index = nxt
    return applied, rejected


def _draft_result(db: Session, user: User, d: ConversationDraft, inject: str = "") -> dict:
    project = _project_for_draft(db, d)
    editing = project if d.kind == "modify" else None
    result = draft_dto(d, editing.info if editing else None, _draft_domain(db, user, d), project, db=db)
    result["last_prompt"] = inject
    result["pending_question"] = getattr(d, "pending_question", None)
    return result


def stream_draft_turn(db: Session, user: User, draft, *, text: str = "", answer: str | None = None,
                      question_id: str | None = None, settings=None, transport=None,
                      drain=None, claim_done=None, persist=None, resume=None,
                      session_factory=None, turn_id: int | None = None, message_id: int | None = None,
                      edit_message_id: int | None = None, stop_requested=None, stop_info=None,
                      attachments: list | None = None, app_state=None, edit_attachments: list | None = None):
    """流式对话回合（生成器）：角色开关开启时走真实 Agent（流式 + 工具 + Question Tool），
    关闭时走内置规则助手（离线演示 / E2E）。调用方负责 commit。
    后台运行时模式下传入 drain（取走排队用户消息）/ claim_done（回合收尾原子关闭）/ persist（提交数据库）。
    session_factory / turn_id / message_id / edit_message_id 透传给 draft_agent_turn，
    用于把本回合的 LLM 请求写入 llm_request_logs（见 agent.draft_agent_turn）。
    """
    if draft is None or draft.user_id != user.id or draft.firm_id != user.firm_id:
        yield {"type": "error", "error": "草稿不存在"}
        return
    if draft.status != "draft":
        yield {"type": "error", "error": "草稿已确认或关闭"}
        return
    from app.providers.llm import LLMError
    from app.services import agent as agent_svc

    def _queued_items(raw) -> list[dict]:
        from app.services import uploads as uploads_svc

        out: list[dict] = []
        for item in raw or []:
            if isinstance(item, dict):
                t = str(item.get("text") or "").strip()
                a = uploads_svc.normalize_descriptors(item.get("attachments"))
            else:
                t = str(item or "").strip()
                a = []
            if t or a:
                out.append({"text": t, "attachments": a or None})
        return out

    def _take_queued() -> list[dict]:
        if drain is None:
            return []
        return _queued_items(drain())

    def _take_queued_texts() -> list[str]:
        return [entry["text"] for entry in _take_queued() if entry.get("text")]

    def _persist_error_queued(queued: list[dict]) -> None:
        """出错时把已排队的用户消息也保留为草稿中的用户消息，避免丢失。"""
        queued = [entry for entry in queued if entry.get("text")]
        if not queued:
            return
        msgs = list(draft.messages or [])
        pending = draft.pending_question if isinstance(draft.pending_question, dict) else None
        if pending:
            msgs.append({
                "role": "tool",
                "tool_call_id": pending.get("tool_call_id") or "",
                "name": "ask_user",
                "content": "（用户未回答该问题，直接发送了新消息）",
                "ui": {"name": "ask_user", "label": "提问回答", "ok": False, "summary": "用户未回答，已跳过", "purpose": pending.get("purpose") or ""},
            })
            draft.pending_question = None
        for entry in queued:
            qt = entry.get("text") or ""
            for i in range(len(msgs) - 1, -1, -1):
                m = msgs[i]
                if (
                    m.get("role") == "user" and m.get("status") == "queued"
                    and str(m.get("content") or "") == qt
                ):
                    msgs.pop(i)
                    break
            user_msg = {"role": "user", "content": qt}
            if entry.get("attachments"):
                user_msg["attachments"] = entry["attachments"]
            msgs.append(user_msg)
        draft.messages = msgs
        if persist is not None:
            persist()

    if settings is None or not agent_svc.agent_roles_enabled(settings):
        # 对话 Agent 不做降级：没有真实模型时直接返回原因，避免用规则模板冒充 Agent 回复
        yield {
            "type": "error",
            "error": (
                "未启用真实模型：平台未开启 Agent 角色或当前账号尚未配置可用模型，"
                "对话 Agent 不会降级为规则模板；请先在「Agent 设置」配置模型后重试。"
            ),
        }
        return
    if settings is not None and agent_svc.agent_roles_enabled(settings):
        def _user_message_events(entries: list[dict]):
            for entry in entries:
                ev = {"type": "user_message", "content": entry.get("text") or ""}
                if entry.get("attachments"):
                    ev["attachments"] = list(entry["attachments"])
                yield ev

        try:
            yield from agent_svc.draft_agent_turn(
                db, user, draft, text=text, answer=answer, question_id=question_id,
                settings=settings, transport=transport, drain=drain, claim_done=claim_done, persist=persist,
                resume=resume, session_factory=session_factory, turn_id=turn_id, message_id=message_id,
                edit_message_id=edit_message_id, attachments=attachments, edit_attachments=edit_attachments,
                stop_requested=stop_requested, stop_info=stop_info, app_state=app_state,
            )
        except HTTPException as exc:
            queued = _take_queued()
            _persist_error_queued(queued)
            yield from _user_message_events(queued)
            yield {"type": "error", "error": str(exc.detail)}
        except LLMError as exc:
            queued = _take_queued()
            _persist_error_queued(queued)
            yield from _user_message_events(queued)
            yield {"type": "error", "error": f"Agent 调用失败：{exc.message}"}
        return
    content_text = text if answer is None else str(answer or "")
    try:
        res = send_message(db, user, draft.id, content_text, settings=None, transport=transport)
    except HTTPException as exc:
        yield {"type": "error", "error": str(exc.detail)}
        return
    for entry in _take_queued():
        qt = entry.get("text") or ""
        um = {"type": "user_message", "content": qt}
        if entry.get("attachments"):
            um["attachments"] = list(entry["attachments"])
        yield um
        try:
            res = send_message(
                db, user, draft.id, qt, settings=None, transport=transport,
                attachments=entry.get("attachments"),
            )
        except HTTPException as exc:
            yield {"type": "error", "error": str(exc.detail)}
            return
    yield {"type": "done", "draft": res, "last_prompt": res.get("last_prompt", ""), "pending_question": None}


def send_message(db: Session, user: User, draft_id: int, text: str, *, settings=None, transport=None,
                 attachments: list | None = None) -> dict:
    d = get_draft_for_user(db, user, draft_id)
    if d.status != "draft":
        raise HTTPException(status_code=409, detail="草稿已确认或关闭")
    text = (text or "").strip()
    if not text:
        raise HTTPException(status_code=422, detail="消息不能为空")
    attachments = list(attachments or []) or None
    if settings is not None:
        from app.providers.llm import LLMError
        from app.services import agent as agent_svc

        if agent_svc.agent_roles_enabled(settings):
            # 真实 Agent 回合（非流式）：收集事件；调用失败直接报错，不降级为规则助手
            last_prompt = ""
            out: dict | None = None
            errors: list[str] = []
            try:
                for ev in agent_svc.draft_agent_turn(
                    db, user, d, text=text, settings=settings, transport=transport,
                    attachments=attachments, edit_message_id=None,
                ):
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
    user_msg = _user(text)
    if attachments:
        user_msg["attachments"] = uploads.normalize_descriptors(attachments)
    msgs.append(user_msg)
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
        task_type = project_task_type(editing) if editing is not None else detect_task_type_for(vals[1] or "", domain)
        nxt = next((i for i, x in enumerate(vals) if not x), -1)
        if vals[1] and vals[4] and not resolve_task_metrics(domain, task_type, vals[4])[1]:
            nxt = 4
        d.index = nxt
        if nxt < 0:
            reply = f"已记录 **{FIELDS[idx]}**。 请核对档案，确认后才会生效。"
        else:
            if vals[4]:
                custom, _keys = resolve_task_metrics(domain, task_type, vals[4])
                names = custom or (metric_names(editing) if editing is not None else NAMES[domain])
            elif is_custom_metric_task(task_type):
                names = list(DEFAULT_METRIC_NAMES[task_type])
            else:
                names = NAMES[domain]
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
    with _confirm_jobs_lock:
        _confirm_jobs.pop(draft_id, None)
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
    return draft_dto(d, editing.info if editing else None, _draft_domain(db, user, d), editing, db=db)


def add_draft_test(db: Session, user: User, draft_id: int, name: str, path: str, description: str = "", kind: str = "") -> dict:
    d = get_draft_for_user(db, user, draft_id)
    if d.status != "draft":
        raise HTTPException(status_code=409, detail="草稿已确认或关闭")
    name = (name or "").strip()
    path = (path or "").strip().rstrip("/")
    if not name or not path:
        raise HTTPException(status_code=422, detail="测试集名称与目录不能为空")
    from app.services.metric_schema import normalize_test_kind
    try:
        kind = normalize_test_kind(kind)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    _require_wake_project(_draft_task_type(d), kind)
    if any(test_parts(t)[0] == name or test_parts(t)[1].rstrip("/") == path for t in d.tests) or any(str(r[2]).rstrip("/") == path for r in d.rows):
        raise HTTPException(status_code=422, detail="测试集名称和路径需独立")
    d.tests = list(d.tests) + [make_test(name, path, description, kind)]
    d.test_changed = True
    msgs = list(d.messages or [])
    msgs.append(_user("追加测试集：" + name))
    msgs.append(_assistant("已登记为独立测试集，不回写历史结果。"))
    d.messages = msgs
    editing = _project_for_draft(db, d) if d.kind == "modify" else None
    db.flush()
    return draft_dto(d, editing.info if editing else None, _draft_domain(db, user, d), editing, db=db)


MANIFEST_MAX_FILES = 2000
MANIFEST_BUDGET_SECONDS = 3.0
MANIFEST_MARKER = "@@ORBIT_MANIFEST "
MANIFEST_MAX_OUTPUT = 200_000
MANIFEST_HEREDOC = "ORBIT_MANIFEST_PY"
MANIFEST_SCRIPT = r'''
import hashlib
import json
import os
import stat
import time

PATHS = __ORBIT_PATHS__
MAX_FILES = __ORBIT_MAX_FILES__
BUDGET_SECONDS = __ORBIT_BUDGET_SECONDS__


def _scan(path):
    entry = {"exists": False, "file_count": 0, "total_bytes": 0, "hash": None, "truncated": False}
    started = time.monotonic()
    root = os.path.expanduser(str(path))
    try:
        st = os.lstat(root)
    except OSError:
        return entry
    if stat.S_ISLNK(st.st_mode) or not stat.S_ISDIR(st.st_mode):
        return entry
    entry["exists"] = True
    hasher = hashlib.sha256()
    files = 0
    total = 0
    stop = False
    for current, dirs, names in os.walk(root, followlinks=False):
        if stop or time.monotonic() - started > BUDGET_SECONDS or files >= MAX_FILES:
            entry["truncated"] = True
            break
        kept = []
        for d in sorted(dirs):
            try:
                if os.path.islink(os.path.join(current, d)):
                    continue
            except OSError:
                continue
            kept.append(d)
        dirs[:] = kept
        names.sort()
        for fn in names:
            if stop or time.monotonic() - started > BUDGET_SECONDS or files >= MAX_FILES:
                entry["truncated"] = True
                stop = True
                break
            fp = os.path.join(current, fn)
            try:
                lst = os.lstat(fp)
            except OSError:
                continue
            if stat.S_ISLNK(lst.st_mode) or not stat.S_ISREG(lst.st_mode):
                continue
            rel = os.path.relpath(fp, root).replace(os.sep, "/")
            size = int(lst.st_size)
            mtime = int(lst.st_mtime)
            if size <= 1024 * 1024:
                try:
                    with open(fp, "rb") as f:
                        digest = hashlib.sha256(f.read()).hexdigest()
                except OSError:
                    digest = f"{size}:{mtime}"
            else:
                digest = f"{rel}:{size}:{mtime}"
            hasher.update(f"{rel}\0{size}\0{digest}\n".encode("utf-8"))
            files += 1
            total += size
            if files >= MAX_FILES:
                entry["truncated"] = True
                stop = True
                break
    entry["file_count"] = files
    entry["total_bytes"] = total
    entry["hash"] = hasher.hexdigest()[:32] if files else None
    return entry


print("@@ORBIT_MANIFEST " + json.dumps([_scan(p) for p in PATHS], ensure_ascii=True))
'''


def _manifest_limit(max_files) -> int:
    try:
        return max(0, int(max_files))
    except (TypeError, ValueError):
        return MANIFEST_MAX_FILES


def _manifest_budget(budget_seconds) -> float:
    try:
        value = float(budget_seconds)
    except (TypeError, ValueError):
        return MANIFEST_BUDGET_SECONDS
    if not (value >= 0):  # NaN / 负数
        return MANIFEST_BUDGET_SECONDS
    return 1e12 if value == float("inf") else value


def _env_manifest_budget(env) -> float | None:
    """训练环境配置的每目录校验超时（秒）；仅合法值 1–120 才采用，否则返回 None。"""
    raw = getattr(env, "manifest_timeout_seconds", None) if env is not None else None
    if raw is None or isinstance(raw, bool):
        return None
    try:
        value = float(raw)
    except (TypeError, ValueError):
        return None
    lo = training_env.MANIFEST_TIMEOUT_MIN_SECONDS
    hi = training_env.MANIFEST_TIMEOUT_MAX_SECONDS
    if not (lo <= value <= hi):
        return None
    return value


def build_manifest_script(
    paths, *, max_files: int = MANIFEST_MAX_FILES, budget_seconds: float = MANIFEST_BUDGET_SECONDS
) -> str:
    """生成远端训练环境执行的 Python 脚本（路径以 JSON 字面量安全嵌入，禁止 shell 拼接）。"""
    script = MANIFEST_SCRIPT
    script = script.replace("__ORBIT_PATHS__", json.dumps([str(p) for p in (paths or [])], ensure_ascii=True))
    script = script.replace("__ORBIT_MAX_FILES__", str(_manifest_limit(max_files)))
    script = script.replace("__ORBIT_BUDGET_SECONDS__", repr(_manifest_budget(budget_seconds)))
    return script.strip("\n")


def build_manifest_command(env, script: str) -> str:
    """包装远端命令：有环境激活命令时前置，脚本经带引号的 heredoc 传入（不经过 shell 展开）。"""
    activate = (getattr(env, "activate_cmd", None) or "").strip()
    prefix = f"{activate} && " if activate else ""
    return f"{prefix}python - <<'{MANIFEST_HEREDOC}'\n{script}\n{MANIFEST_HEREDOC}\n"


def parse_manifest_output(stdout: str) -> list[dict]:
    """解析远端脚本输出的 @@ORBIT_MANIFEST JSON 行；无标记或格式错误抛 ValueError。"""
    payload = None
    for raw in (stdout or "").splitlines():
        if raw.startswith(MANIFEST_MARKER):
            payload = raw[len(MANIFEST_MARKER):]
    if payload is None:
        raise ValueError("远端脚本未返回数据指纹")
    data = json.loads(payload)
    if not isinstance(data, list):
        raise ValueError("远端数据指纹格式不正确")
    return data


def _manifest_scrub(text: str, target=None, settings=None) -> str:
    """压缩错误信息并抹去可能出现的密码 / 私钥 / 口令 / 平台密钥。"""
    secrets: list[str] = []
    if target is not None:
        for attr in ("password", "private_key", "passphrase"):
            value = getattr(target, attr, None)
            if value:
                raw = str(value)
                secrets.append(raw)
                secrets.extend(line.strip() for line in raw.splitlines() if len(line.strip()) >= 8)
    fernet = getattr(settings, "fernet_secret", None) if settings is not None else None
    if fernet:
        secrets.append(str(fernet))
    for secret in sorted({s for s in secrets if s}, key=len, reverse=True):
        text = text.replace(secret, "***")
    one_line = " ".join(text.split())
    return one_line[:200] if len(one_line) > 200 else one_line


def _manifest_env(db: Session, user_id: int, env_id) -> TrainingEnv | None:
    """取用于远端指纹校验的训练环境；不存在或不属于该用户时返回 None。"""
    if not env_id:
        return None
    try:
        env = db.get(TrainingEnv, int(env_id))
    except (TypeError, ValueError):
        return None
    if env is None or env.owner_id != user_id:
        return None
    return env


def dataset_manifest(
    rows, *, env=None, settings=None,
    max_files: int = MANIFEST_MAX_FILES, budget_seconds: float | None = None,
) -> list[dict]:
    """为训练数据源生成可复现指纹：相对路径 + 大小 + 内容/元数据哈希。

    指纹通过平台 SSH 在项目绑定的训练环境（env）里执行 Python 脚本计算，不访问平台本机路径：
    - ≤1MB 的文件按内容哈希；更大的文件按（相对路径、大小、修改时间）哈希，避免读大文件；
    - 文件数 / 耗时受上限保护，触顶时标记 truncated；
    - 未绑定训练环境、远端路径不存在或 SSH 校验失败时 exists=False，并给出中文 remote_hint。
    """
    entries: list[dict] = []
    for row in rows or []:
        try:
            name, path = str(row[0]), str(row[2])
        except Exception:  # noqa: BLE001 脏数据跳过
            continue
        entries.append({
            "name": name, "path": path, "exists": False, "file_count": 0,
            "total_bytes": 0, "hash": None, "truncated": False, "remote_hint": "",
        })
    if not entries:
        return []
    if env is None:
        for entry in entries:
            entry["remote_hint"] = "未绑定训练环境，无法在远端校验数据目录"
        return entries
    target = None
    try:
        target = training_env.target_for(env, secret=getattr(settings, "fernet_secret", None))
        if budget_seconds is not None:
            budget = _manifest_budget(budget_seconds)
        else:
            env_budget = _env_manifest_budget(env)
            budget = env_budget if env_budget is not None else MANIFEST_BUDGET_SECONDS
        script = build_manifest_script(
            [entry["path"] for entry in entries], max_files=max_files, budget_seconds=budget
        )
        command = build_manifest_command(env, script)
        manifest_timeout = min(600.0, max(10.0, budget * max(1, len(entries)) + 10.0))
        result = remote_ssh.run(
            target, command, timeout=manifest_timeout, max_output=MANIFEST_MAX_OUTPUT
        )
        exit_code = int(getattr(result, "exit_code", -1))
        stdout = getattr(result, "stdout", "") or ""
        stderr = getattr(result, "stderr", "") or ""
        if exit_code != 0:
            detail = " ".join(stderr.split())[:200] or f"退出码 {exit_code}"
            raise RuntimeError(detail)
        remote_entries = parse_manifest_output(stdout)
        if len(remote_entries) != len(entries):
            raise ValueError("远端数据指纹结果数量不一致")
    except Exception as exc:  # noqa: BLE001 SSH / 脚本失败不抛 500
        detail = _manifest_scrub(str(exc).strip() or exc.__class__.__name__, target, settings)
        for entry in entries:
            entry["exists"] = False
            entry["file_count"] = 0
            entry["total_bytes"] = 0
            entry["hash"] = None
            entry["truncated"] = False
            entry["remote_hint"] = f"远端校验失败：{detail}"
        return entries
    for entry, remote in zip(entries, remote_entries):
        if not isinstance(remote, dict):
            entry["remote_hint"] = f"远端校验失败：{entry['path']} 结果格式不正确"
            continue
        if not remote.get("exists"):
            entry["remote_hint"] = f"远端路径不存在：{entry['path']}"
            continue
        entry["exists"] = True
        entry["file_count"] = max(0, int(remote.get("file_count") or 0))
        entry["total_bytes"] = max(0, int(remote.get("total_bytes") or 0))
        digest = remote.get("hash")
        entry["hash"] = str(digest) if digest else None
        entry["truncated"] = bool(remote.get("truncated"))
        entry["remote_hint"] = ""
    return entries


_confirm_jobs: dict[int, dict] = {}
_confirm_jobs_lock = threading.Lock()
CONFIRM_JOB_KEEP_SECONDS = 900.0
CONFIRM_STALE_ERROR = "上次提交已中断，请重新提交"


def _confirm_job(draft_id: int) -> dict:
    with _confirm_jobs_lock:
        return dict(_confirm_jobs.get(draft_id) or {})


def confirm_job_status(draft_id: int) -> dict:
    """草稿确认的异步任务状态：running / error / project_id。"""
    job = _confirm_job(draft_id)
    if not job:
        return {"running": False, "done": False, "error": "", "project_id": None, "started_at": None, "duration": 0.0}
    return {
        "running": not job.get("done"),
        "done": bool(job.get("done")),
        "error": job.get("error") or "",
        "project_id": job.get("project_id"),
        "started_at": job.get("started_at"),
        "duration": float(job.get("duration") or 0.0),
    }


def recover_stale_confirm(db: Session, d: ConversationDraft, *, commit: bool = True) -> bool:
    """服务重启后草稿可能卡在 confirming 且内存中无活跃任务：重置回 draft 并记录可读错误。"""
    if d.status != "confirming":
        return False
    with _confirm_jobs_lock:
        job = _confirm_jobs.get(d.id)
        if job and not job.get("done"):
            return False
        succeeded = bool(job and job.get("done") and not job.get("error") and job.get("project_id") is not None)
        if not succeeded:
            if job:
                # 保留后台任务已记录的真实失败原因，避免被「已中断」覆盖
                if not job.get("error"):
                    job["error"] = CONFIRM_STALE_ERROR
            else:
                _confirm_jobs[d.id] = {
                    "started_at": time.time(), "done": True, "error": CONFIRM_STALE_ERROR,
                    "project_id": None, "duration": 0.0,
                }
    if succeeded:
        # 后台已成功，本次请求读到的是旧快照：以数据库最新状态为准，不覆盖 confirmed
        db.refresh(d)
        return False
    db.refresh(d)
    if d.status != "confirming":
        return False
    d.status = "draft"
    if commit:
        db.commit()
    return True


def _prune_confirm_jobs(keep_id: int | None = None) -> None:
    cutoff = time.time() - CONFIRM_JOB_KEEP_SECONDS
    with _confirm_jobs_lock:
        for did, item in list(_confirm_jobs.items()):
            if did != keep_id and item.get("done") and float(item.get("started_at") or 0.0) < cutoff:
                _confirm_jobs.pop(did, None)


def start_confirm_draft(app_state, user: User, draft_id: int, brief: str = "", settings=None) -> dict:
    """异步确认草稿：立即返回 confirming / confirmed 状态，后台线程执行 confirm_draft。"""
    user_id = user.id
    with app_state.session_factory() as db:
        d = get_draft_for_user(db, user, draft_id)
        firm_id = d.firm_id
        if d.status == "confirmed":
            return {"status": "confirmed", "draft_id": draft_id, "confirm_project_id": d.project_id}
        if d.status == "confirming":
            with _confirm_jobs_lock:
                job = _confirm_jobs.get(draft_id)
                active = bool(job and not job.get("done"))
                done_ok = bool(job and job.get("done") and not job.get("error") and job.get("project_id") is not None)
                done_ok_pid = job.get("project_id") if done_ok else None
            if active:
                return {"status": "confirming", "draft_id": draft_id}
            if done_ok_pid is not None:
                return {"status": "confirmed", "draft_id": draft_id, "confirm_project_id": done_ok_pid}
            # 服务重启导致的中断：重置回 draft 并保留可读错误，然后重新启动
            with _confirm_jobs_lock:
                _confirm_jobs[draft_id] = {
                    "started_at": time.time(), "done": True, "error": CONFIRM_STALE_ERROR,
                    "project_id": None, "duration": 0.0,
                }
            d.status = "draft"
            db.commit()
        with _confirm_jobs_lock:
            job = _confirm_jobs.get(draft_id)
            if job and not job.get("done"):
                return {"status": "confirming", "draft_id": draft_id}
            job = {
                "started_at": time.time(), "done": False, "error": "",
                "project_id": None, "duration": 0.0,
            }
            _confirm_jobs[draft_id] = job
        try:
            d.status = "confirming"
            db.commit()
        except Exception:
            with _confirm_jobs_lock:
                _confirm_jobs.pop(draft_id, None)
            raise

    def worker() -> None:
        started = time.time()
        error = ""
        project_id = None
        try:
            with app_state.session_factory() as db2:
                u = db2.get(User, user_id)
                result = confirm_draft(db2, u, draft_id, brief=brief, settings=settings)
                project_id = result["id"]
        except HTTPException as exc:
            error = str(exc.detail)
        except Exception as exc:  # noqa: BLE001
            error = f"内部错误：{exc}"
        finally:
            # 先记录任务结果，再解锁草稿；即使解锁写库失败，GET 的 recover_stale_confirm 也能带回真实错误
            job["done"] = True
            job["error"] = error[:400]
            job["project_id"] = project_id
            job["duration"] = time.time() - started
            if error:
                try:
                    with app_state.session_factory() as db3:
                        d3 = db3.get(ConversationDraft, draft_id)
                        if d3 is not None and d3.status == "confirming":
                            d3.status = "draft"
                            db3.commit()
                except Exception:  # noqa: BLE001
                    pass
            if project_id is not None:
                bus.publish(firm_id, {"type": "project.updated", "project_id": project_id})
            _prune_confirm_jobs(keep_id=draft_id)

    threading.Thread(target=worker, name=f"orbit-confirm-{draft_id}", daemon=True).start()
    return {"status": "confirming", "draft_id": draft_id}


def confirm_draft(db: Session, user: User, draft_id: int, brief: str = "", settings=None) -> dict:
    d = get_draft_for_user(db, user, draft_id)
    if d.status not in ("draft", "confirming"):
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
        task_type = p.task_type if p.task_type in ("vision", "acoustic", "generic", "wake_word", "asr") else detect_task_type_for(d.values[1], domain)
    else:
        p = None
        task_type = detect_task_type_for(d.values[1], domain)
    custom_names, keys = resolve_task_metrics(domain, task_type, d.values[4])
    if not keys:
        raise HTTPException(status_code=422, detail="未识别到可用指标")
    if not d.tests:
        raise HTTPException(status_code=422, detail="至少保留一个独立测试集")

    if d.kind == "new":
        manifest_env = _manifest_env(db, user.id, d.env_id)
        base = empty_base_metrics(metric_count_for(custom_names, task_type))
        breed_ids = [e.id for e in training_env.valid_envs_for_owner(db, user.id, getattr(d, "breed_env_ids", None))]
        general_ids = [
            e.id for e in training_env.valid_envs_for_owner(db, user.id, getattr(d, "general_env_ids", None))
            if training_env.env_kind(e) == "general"
        ]
        project = Project(
            firm_id=user.firm_id, owner_id=user.id, name=d.values[0], domain=domain, share=False,
            env_id=d.env_id, test_env_id=d.test_env_id, breed_env_ids=breed_ids, general_env_ids=general_ids,
            task_type=task_type,
            info=list(d.values), metric_keys=keys, base_metrics=base, metric_names=custom_names,
            contract=copy.deepcopy(d.contract) if d.contract else None,
        )
        db.add(project)
        db.flush()
        ver = ProjectConfigVersion(
            project_id=project.id, version=1, info=list(d.values), metric_keys=keys,
            metric_names=custom_names, task_type=task_type,
            base_metrics=base, dataset={"ver": 1, "rows": clean_rows},
            dataset_manifest=dataset_manifest(clean_rows, env=manifest_env, settings=settings),
            tests=copy.deepcopy(d.tests), brief=brief,
        )
        db.add(ver)
        db.flush()
        project.current_version_id = ver.id
        d.project_id = project.id
    else:
        project = get_owned_project(db, user, d.project_id)
        manifest_env = _manifest_env(db, user.id, d.env_id or project.env_id)
        prev = current_version(db, project)
        env_changed = d.env_id is not None and d.env_id != project.env_id
        test_env_changed = d.test_env_id is not None and d.test_env_id != project.test_env_id
        project_breed_ids = [e.id for e in project_breed_envs(db, project)]
        draft_breed_ids = None
        if getattr(d, "breed_env_ids", None) is not None:
            draft_breed_ids = [e.id for e in training_env.valid_envs_for_owner(db, user.id, d.breed_env_ids)]
        breed_env_changed = draft_breed_ids is not None and draft_breed_ids != project_breed_ids
        project_general_ids = [e.id for e in project_general_envs(db, project)]
        draft_general_ids = None
        if getattr(d, "general_env_ids", None) is not None:
            draft_general_ids = [
                e.id for e in training_env.valid_envs_for_owner(db, user.id, d.general_env_ids)
                if training_env.env_kind(e) == "general"
            ]
        general_env_changed = draft_general_ids is not None and draft_general_ids != project_general_ids
        # 与 draft_dto 的 changed 同口径：仅训练契约校验结果变化（如 Agent 修复脚本后草稿校验通过）也允许提交并写回 project.contract
        contract_changed = _draft_contract_changed(db, d, project)
        changed = bool(
            d.test_changed or d.ds_changed or any(d.values[i] != prev.info[i] for i in range(6))
            or env_changed or test_env_changed or breed_env_changed or general_env_changed
            or contract_changed
        )
        if not changed:
            raise HTTPException(status_code=409, detail="未检测到项目变更")
        base = carry_base_metrics(prev.base_metrics, metric_count_for(custom_names, task_type))
        dataset = {"ver": (prev.dataset["ver"] + 1 if d.ds_changed else prev.dataset["ver"]), "rows": clean_rows}
        ver = ProjectConfigVersion(
            project_id=project.id, version=prev.version + 1, info=list(d.values), metric_keys=keys,
            metric_names=custom_names, task_type=task_type,
            base_metrics=base, dataset=dataset,
            dataset_manifest=dataset_manifest(clean_rows, env=manifest_env, settings=settings),
            tests=copy.deepcopy(d.tests), brief=brief,
        )
        db.add(ver)
        db.flush()
        project.current_version_id = ver.id
        project.name = d.values[0]
        project.info = list(d.values)
        project.metric_keys = keys
        project.metric_names = custom_names
        project.task_type = task_type
        if d.env_id is not None:
            project.env_id = d.env_id
        if d.test_env_id is not None:
            project.test_env_id = d.test_env_id
        if draft_breed_ids is not None:
            project.breed_env_ids = draft_breed_ids
        if draft_general_ids is not None:
            project.general_env_ids = draft_general_ids
        if d.contract:
            # 草稿做过契约校验：以草稿结果为准写回 project.contract（未通过状态同样保留，门禁继续拦截启动）
            # 若该契约是对旧训练 / 测试环境校验的（后又换环境但未重验），不写回，按换环境清空处理
            contract_env_id = d.contract.get("env_id") if isinstance(d.contract, dict) else None
            contract_test_env_id = d.contract.get("test_env_id") if isinstance(d.contract, dict) else None
            stale_for_env = (
                (env_changed and contract_env_id is not None and contract_env_id != project.env_id)
                or (test_env_changed and contract_test_env_id is not None and contract_test_env_id != project.test_env_id)
            )
            project.contract = None if stale_for_env else copy.deepcopy(d.contract)
        elif env_changed or test_env_changed:
            # 训练 / 测试环境已更换且本次没有新契约：旧契约不再适用
            project.contract = None
    for m in d.messages:
        if not isinstance(m, dict) or m.get("from_history"):
            continue
        content = m.get("content", "")
        if m.get("role", "assistant") == "assistant" and not str(content or "").strip():
            continue
        db.add(ProjectMessage(project_id=project.id, user_id=user.id if m.get("role") == "user" else None,
                              role=m.get("role", "assistant"), content=content))
    d.status = "confirmed"
    audit_detail = {"project_id": project.id, "version": ver.version, "dataset_version": ver.dataset["ver"]}
    if d.kind == "modify" and isinstance(d.contract, dict) and d.contract:
        # 记录本次提交写回的契约状态（未通过也记录，便于追溯）
        audit_detail["contract_ok"] = bool(d.contract.get("ok"))
        audit_detail["contract_checked_at"] = d.contract.get("checked_at")
    db.add(AuditLog(firm_id=user.firm_id, user_id=user.id, action="project.create" if d.kind == "new" else "project.modify",
                    detail=audit_detail))
    db.commit()
    db.refresh(project)
    return project_dto(db, project, user)


def update_dataset(db: Session, user: User, project_id: int, rows: list, brief: str = "", settings=None) -> dict:
    project = get_owned_project(db, user, project_id)
    clean = _validate_rows(rows)
    prev = current_version(db, project)
    new_ds = {"ver": prev.dataset["ver"] + 1, "rows": clean}
    manifest_env = _manifest_env(db, user.id, project.env_id)
    ver = ProjectConfigVersion(
        project_id=project.id, version=prev.version + 1, info=list(prev.info), metric_keys=list(prev.metric_keys),
        metric_names=list(prev.metric_names) if prev.metric_names else None,
        task_type=version_task_type(prev, project),
        base_metrics=list(prev.base_metrics or []), dataset=new_ds,
        dataset_manifest=dataset_manifest(clean, env=manifest_env, settings=settings),
        tests=copy.deepcopy(prev.tests), brief=brief or prev.brief,
    )
    db.add(ver)
    db.flush()
    project.current_version_id = ver.id
    db.add(AuditLog(firm_id=user.firm_id, user_id=user.id, action="project.dataset", detail={"project_id": project.id, "dataset_version": new_ds["ver"]}))
    db.commit()
    db.refresh(project)
    return project_dto(db, project, user)


def update_profile(db: Session, user: User, project_id: int, values: list[str], brief: str = "") -> dict:
    """在项目页手动编辑 6 个档案字段并生成新的配置版本（数据版本、测试集与环境绑定保持不变）。"""
    project = get_owned_project(db, user, project_id)
    if not isinstance(values, list) or len(values) != 6:
        raise HTTPException(status_code=422, detail="项目档案需包含 6 个字段")
    clean: list[str] = []
    for i, raw in enumerate(values):
        v = str(raw).strip() if raw is not None else ""
        if not v:
            raise HTTPException(status_code=422, detail="项目档案 6 个字段都不能为空")
        clean.append(v[: 80 if i == 0 else 600])
    if detect_domain(clean[1]) != project.domain:
        raise HTTPException(status_code=422, detail="已有项目不能跨领域修改")
    task_type = project_task_type(project)
    custom_names, keys = resolve_task_metrics(project.domain, task_type, clean[4])
    if not keys:
        raise HTTPException(status_code=422, detail="未识别到可用指标")
    prev = current_version(db, project)
    if list(prev.info) == clean:
        raise HTTPException(status_code=409, detail="未检测到项目变更")
    base = carry_base_metrics(prev.base_metrics, metric_count_for(custom_names, task_type))
    ver = ProjectConfigVersion(
        project_id=project.id, version=prev.version + 1, info=list(clean), metric_keys=keys,
        metric_names=custom_names, task_type=task_type,
        base_metrics=base, dataset=copy.deepcopy(prev.dataset),
        tests=copy.deepcopy(prev.tests), brief=brief or prev.brief,
    )
    db.add(ver)
    db.flush()
    project.current_version_id = ver.id
    project.name = clean[0]
    project.info = list(clean)
    project.metric_keys = keys
    project.metric_names = custom_names
    project.task_type = task_type
    project.base_metrics = base
    db.add(AuditLog(firm_id=user.firm_id, user_id=user.id, action="project.profile", detail={"project_id": project.id, "version": ver.version}))
    db.commit()
    db.refresh(project)
    return project_dto(db, project, user)


def append_test(db: Session, user: User, project_id: int, name: str, path: str, description: str = "", kind: str = "", meta=None) -> dict:
    project = get_owned_project(db, user, project_id)
    name = (name or "").strip()
    path = (path or "").strip().rstrip("/")
    if not name or not path:
        raise HTTPException(status_code=422, detail="测试集名称与目录不能为空")
    from app.services.metric_schema import normalize_test_kind
    try:
        kind = normalize_test_kind(kind)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    _require_wake_project(project_task_type(project), kind)
    prev = current_version(db, project)
    tests = copy.deepcopy(prev.tests)
    if any(test_parts(t)[0] == name or test_parts(t)[1].rstrip("/") == path for t in tests) or any(r[2].rstrip("/") == path for r in prev.dataset["rows"]):
        raise HTTPException(status_code=422, detail="测试集名称和路径需独立")
    tests.append(make_test(name, path, description, kind, meta))
    ver = ProjectConfigVersion(
        project_id=project.id, version=prev.version + 1, info=list(prev.info), metric_keys=list(prev.metric_keys),
        metric_names=list(prev.metric_names) if prev.metric_names else None,
        task_type=version_task_type(prev, project),
        base_metrics=list(prev.base_metrics or []), dataset=copy.deepcopy(prev.dataset), tests=tests, brief=prev.brief,
    )
    db.add(ver)
    db.flush()
    project.current_version_id = ver.id
    db.add(AuditLog(firm_id=user.firm_id, user_id=user.id, action="project.test_suite", detail={"project_id": project.id, "name": name}))
    db.commit()
    db.refresh(project)
    return project_dto(db, project, user)


def update_test_kind(db: Session, user: User, project_id: int, index: int, kind: str) -> dict:
    """修改既有测试集的类型（唤醒 / 误唤醒 / 普通），生成新的配置版本（测试集只追加不删除）。"""
    project = get_owned_project(db, user, project_id)
    prev = current_version(db, project)
    tests = copy.deepcopy(prev.tests or [])
    if not isinstance(index, int) or index < 0 or index >= len(tests):
        raise HTTPException(status_code=404, detail="测试集不存在")
    from app.services.metric_schema import normalize_test_kind
    try:
        norm = normalize_test_kind(kind)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    _require_wake_project(project_task_type(project), norm)
    name, path, desc = test_parts(tests[index])
    old_kind = test_kind(tests[index])
    if old_kind == norm:
        return project_dto(db, project, user)
    tests[index] = make_test(name, path, desc, norm, test_meta(tests[index]))
    ver = ProjectConfigVersion(
        project_id=project.id, version=prev.version + 1, info=list(prev.info), metric_keys=list(prev.metric_keys),
        metric_names=list(prev.metric_names) if prev.metric_names else None,
        task_type=version_task_type(prev, project),
        base_metrics=list(prev.base_metrics or []), dataset=copy.deepcopy(prev.dataset), tests=tests, brief=prev.brief,
    )
    db.add(ver)
    db.flush()
    project.current_version_id = ver.id
    db.add(AuditLog(firm_id=user.firm_id, user_id=user.id, action="project.test_kind",
                    detail={"project_id": project.id, "index": index, "name": name, "kind": norm}))
    db.commit()
    db.refresh(project)
    return project_dto(db, project, user)


def update_task_type(db: Session, user: User, project_id: int, task_type: str) -> dict:
    """手动修改已有项目的任务类型，生成新的配置版本（已有目标仍按各自版本冻结，不受影响）。"""
    project = get_owned_project(db, user, project_id)
    try:
        tt = normalize_task_type_input(task_type)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    old_tt = project_task_type(project)
    if tt == old_tt:
        return project_dto(db, project, user)
    if tt not in ("wake_word", "asr") and DOMAIN_TASK_TYPES.get(project.domain) != tt:
        raise HTTPException(status_code=422, detail="已有项目不能跨领域修改项目类型")
    prev = current_version(db, project)
    if tt == "wake_word":
        names = list(DEFAULT_METRIC_NAMES["wake_word"])
        keys = [0, 1]
        tests = copy.deepcopy(prev.tests or [])
    elif tt == "asr":
        names = list(DEFAULT_METRIC_NAMES["asr"])
        keys = list(range(len(names)))
        tests = [make_test(*test_parts(t), "", test_meta(t)) for t in (prev.tests or [])]
    else:
        names = list(NAMES[project.domain])
        keys = [0, 1, 2]
        tests = [make_test(*test_parts(t), "", test_meta(t)) for t in (prev.tests or [])]
    # 指标集合随任务类型变化：旧基线无法对应到新指标，统一置空（待首个实验重新建立）
    base = empty_base_metrics(len(names))
    info = list(prev.info or [])
    while len(info) < 5:
        info.append("")
    info[4] = "，".join(names)
    ver = ProjectConfigVersion(
        project_id=project.id, version=prev.version + 1, info=info, metric_keys=keys,
        metric_names=names, task_type=tt, base_metrics=base,
        dataset=copy.deepcopy(prev.dataset), tests=tests, brief=prev.brief,
    )
    db.add(ver)
    db.flush()
    project.current_version_id = ver.id
    project.task_type = tt
    project.metric_keys = keys
    project.metric_names = names
    project.base_metrics = base
    project.info = info
    db.add(AuditLog(firm_id=user.firm_id, user_id=user.id, action="project.task_type",
                    detail={"project_id": project.id, "version": ver.version, "task_type": tt, "previous_task_type": old_tt}))
    db.commit()
    db.refresh(project)
    return project_dto(db, project, user)


def delete_test(db: Session, user: User, project_id: int, name: str, path: str = "") -> dict:
    """删除一个独立测试集并生成新的配置版本。

    - 仅项目属主可操作（不存在 / 不可见 404，非属主 403）；
    - 按名称匹配，同时给出 path 时按「名称 + 路径」精确匹配；
    - 目标（含已归档目标）仍引用该测试集时拒绝删除（409）；
    - 历史配置版本保持只读不变，只把项目指向新版本。
    """
    from app.db.base import utcnow

    project = get_owned_project(db, user, project_id)
    name = (name or "").strip()
    path = (path or "").strip().rstrip("/")
    if not name and not path:
        raise HTTPException(status_code=422, detail="测试集名称不能为空")
    prev = current_version(db, project)
    tests = copy.deepcopy(prev.tests or [])

    def matched(item) -> bool:
        t_name, t_path, _ = test_parts(item)
        if name and t_name != name:
            return False
        if path and t_path.rstrip("/") != path:
            return False
        return True

    hits = [i for i, t in enumerate(tests) if matched(t)]
    if not hits:
        raise HTTPException(status_code=404, detail="测试集不存在")

    # 目标引用写的是删除前的整条快照，按名称（或显式给出的路径）判定引用关系
    def referenced(item) -> bool:
        t_name, t_path, _ = test_parts(item)
        if name and t_name == name:
            return True
        return bool(path) and t_path.rstrip("/") == path

    goals = db.scalars(select(Goal).where(Goal.project_id == project.id).order_by(Goal.id)).all()
    if any(referenced(t) for g in goals for t in (g.tests or [])):
        raise HTTPException(status_code=409, detail="该测试集已被目标引用，不能删除")

    drop = set(hits)
    kept = [t for i, t in enumerate(tests) if i not in drop]
    ver = ProjectConfigVersion(
        project_id=project.id, version=prev.version + 1, info=list(prev.info), metric_keys=list(prev.metric_keys),
        metric_names=list(prev.metric_names) if prev.metric_names else None,
        task_type=version_task_type(prev, project),
        base_metrics=list(prev.base_metrics or []), dataset=copy.deepcopy(prev.dataset), tests=kept, brief=prev.brief,
    )
    db.add(ver)
    db.flush()
    project.current_version_id = ver.id
    db.add(AuditLog(firm_id=user.firm_id, user_id=user.id, action="project.test_delete",
                    detail={"project_id": project.id, "name": name, "version": ver.version, "at": str(utcnow())}))
    db.commit()
    db.refresh(project)
    return project_dto(db, project, user)


def _is_conn_error(exc: Exception) -> bool:
    """判断远端异常是否为连接级（认证 / 指纹 / 超时 / 无法建立连接），而非单个路径的检查失败。"""
    if isinstance(exc, (remote_ssh.RemoteAuthError, remote_ssh.RemoteHostKeyError, remote_ssh.RemoteTimeoutError)):
        return True
    text = str(exc) or ""
    prefixes = (
        "SSH 连接失败", "SSH 连接建立失败", "SSH 认证失败", "SSH 操作失败：连接", "SSH 连接已失效",
        "无法解析远端主机地址", "远端拒绝连接", "无法读取远端主机密钥",
        "未配置远端主机地址", "未配置 SSH 用户名", "未提供 SSH", "等待远端 SSH 握手超时",
    )
    return text.startswith(prefixes)


def check_project_tests(db: Session, user: User, project_id: int, settings) -> dict:
    """在项目的有效测试环境上校验当前版本各独立测试集目录是否存在（仅项目属主）。"""
    project = get_owned_project(db, user, project_id)
    ver = current_version(db, project)
    train = db.get(TrainingEnv, project.env_id) if project.env_id else None
    if train is not None and train.owner_id != project.owner_id:
        train = None
    test = db.get(TrainingEnv, project.test_env_id) if project.test_env_id else None
    if test is not None and test.owner_id != project.owner_id:
        test = None
    effective = test or train
    items: list[dict] = []
    for t in (ver.tests or []):
        name, path, desc = test_parts(t)
        items.append({"name": name, "path": path, "description": desc, "exists": None, "is_dir": False, "error": ""})
    result = {
        "env_id": test.id if test else None,
        "effective_env_id": effective.id if effective else None,
        "env_name": effective.name if effective else "",
        "is_separate": bool(test and train and test.id != train.id),
        "available": False,
        "message": "",
        "items": items,
    }
    if effective is None:
        result["message"] = "未绑定训练环境或测试环境"
        return result
    try:
        target = training_env.target_for(effective, secret=getattr(settings, "fernet_secret", None))
    except Exception as exc:  # noqa: BLE001 凭据解密等失败按环境不可用处理
        result["message"] = str(exc).strip() or "读取训练环境凭据失败"
        return result
    for item in items:
        path = item["path"]
        if not path:
            item["error"] = "测试集路径为空"
            continue
        try:
            info = remote_ssh.stat(target, path)
        except Exception as exc:  # noqa: BLE001 单条检查异常记录到 item，不中断其余条目
            if _is_conn_error(exc):
                result["message"] = str(exc).strip() or "SSH 连接失败"
                for it in items:
                    it["exists"] = None
                    it["is_dir"] = False
                    it["error"] = ""
                return result
            item["error"] = str(exc).strip() or "检查失败"
            continue
        if info is None:
            item["exists"] = False
            item["is_dir"] = False
        else:
            item["exists"] = True
            item["is_dir"] = bool(info.get("is_dir"))
    result["available"] = True
    result["message"] = f"已检查 {len(items)} 个测试集"
    return result


def set_share(db: Session, user: User, project_id: int, share: bool) -> dict:
    project = get_owned_project(db, user, project_id)
    project.share = bool(share)
    db.add(AuditLog(firm_id=user.firm_id, user_id=user.id, action="project.share", detail={"project_id": project.id, "share": project.share}))
    db.commit()
    db.refresh(project)
    return project_dto(db, project, user)


def project_message(db: Session, user: User, project_id: int, text: str) -> dict:
    """项目留言：仅记录用户消息，不冒充模型回复，也不声称已修改项目档案。"""
    project = get_owned_project(db, user, project_id)
    inject = prompts.build_prompt(db, user.id, 1, {"项目": project.name, "消息": text})
    reply = (
        "消息已记录。当前项目留言未接入模型，不会自动修改项目档案、数据源或测试集；"
        "如需修改，请在对话工作区完成修改并确认生成新配置版本。"
    )
    db.add(ProjectMessage(project_id=project.id, user_id=user.id, role="user", content=text, prompt_snapshot=inject))
    db.add(ProjectMessage(project_id=project.id, role="assistant", content=reply))
    db.commit()
    return {"messages": [{"role": "user", "content": text}, {"role": "assistant", "content": reply}], "prompt": inject}


def list_drafts(db: Session, user: User) -> list[ConversationDraft]:
    return db.scalars(
        select(ConversationDraft).where(
            ConversationDraft.user_id == user.id,
            ConversationDraft.status.in_(("draft", "confirming")),
        ).order_by(ConversationDraft.id.desc())
    ).all()
