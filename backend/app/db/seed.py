"""显式演示数据种子工具。

默认不会随服务启动写入演示数据（Settings.seed_demo 默认 False）。启用方式：
- 环境变量：ORBIT_SEED_DEMO=true（或 backend/.env 中写入 ORBIT_SEED_DEMO=true）后启动服务；
- 手动写入当前配置的数据库：在 backend 目录执行 ``python -m app.db.seed``。
"""

import copy

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.security import hash_password
from app.models import Experiment, Firm, Goal, Project, ProjectConfigVersion, StorageAccount, User
from app.services import prompts
from app.services.metric_schema import project_task_type
from app.services.sim import BASE, NAMES, default_dataset, default_tests, fill_goal, finish_experiment

DEMO_PASSWORD = "orbit123"

# 演示企业 / 演示账号严格白名单：/auth/demo-accounts 只返回这里定义且数据库特征一致的账号。
DEMO_FIRM_NAMES = ("星河智能", "云川声学")
DEMO_USERS = (
    {"name": "林澈", "email": "lin@xinghe.example", "firm": "星河智能", "role": "firm_admin"},
    {"name": "宋宁", "email": "song@xinghe.example", "firm": "星河智能", "role": "member"},
    {"name": "沈言", "email": "shen@yunchuan.example", "firm": "云川声学", "role": "firm_admin"},
    {"name": "平台管理员", "email": "admin@orbit.example", "firm": None, "role": "platform_admin"},
)
DEMO_EMAILS = frozenset(u["email"] for u in DEMO_USERS)
DEMO_USER_BY_EMAIL = {u["email"]: u for u in DEMO_USERS}


def _seed_project(db: Session, owner: User, name: str, domain: int, share: bool, goal_name: str, target: list, n: int, hist_n: int, version: int = 1) -> Goal:
    info = [
        name,
        "语音降噪" if domain else "CNN 图像分类",
        "CPU · Python 3.11",
        "自动生成，训练/验证/测试 8:1:1",
        "、".join(NAMES[domain]),
        "仅调整训练代码，不修改测试集",
    ]
    project = Project(firm_id=owner.firm_id, owner_id=owner.id, name=name, domain=domain, share=share, info=info, metric_keys=[0, 1, 2], base_metrics=list(BASE[domain]))
    db.add(project)
    db.flush()
    ver = ProjectConfigVersion(
        project_id=project.id, version=1, info=info, metric_keys=[0, 1, 2], base_metrics=list(BASE[domain]),
        metric_names=list(NAMES[domain]), task_type=project_task_type(project),
        dataset=default_dataset(domain), tests=default_tests(), brief="",
    )
    db.add(ver)
    db.flush()
    project.current_version_id = ver.id
    goal = Goal(
        firm_id=owner.firm_id, project_id=project.id, config_version_id=ver.id, version=version, name=goal_name,
        target=target, n=n, slots=None, tests=copy.deepcopy(ver.tests), dataset=copy.deepcopy(ver.dataset),
        state="研究中", best=list(BASE[domain]), top=0, serial=0, log=[], guide="", held=[],
        brief=prompts.build_prompt(db, owner.id, 2, {"项目": name, "目标": goal_name, "指标": NAMES[domain], "阈值": target, "测试": ver.tests, "并发": n, "设备": None}),
    )
    db.add(goal)
    db.flush()
    histories: list[Experiment] = []
    for i in range(hist_n):
        goal.serial += 1
        serial = goal.serial
        kind = (serial + goal.top) % 6
        exp = Experiment(
            firm_id=owner.firm_id, goal_id=goal.id, serial=serial, kind=kind, parent=goal.top, refs_list=[],
            slot=(i % 10) + 1, device="CPU", dataset=copy.deepcopy(goal.dataset), tests=copy.deepcopy(goal.tests),
            prompt_snapshot="（种子历史实验）任务书 Prompt 快照已固化", warm=False, state="running", t=0,
            length=23 + (serial * 17) % 41,
        )
        db.add(exp)
        exp.goal = goal
        histories.append(exp)
        finish_experiment(db, goal, exp, histories, hist_count=i)
    fill_goal(db, goal, project)
    running = db.scalars(select(Experiment).where(Experiment.goal_id == goal.id, Experiment.state == "running").order_by(Experiment.slot)).all()
    for i, e in enumerate(running):
        e.t = int(e.length * ((i * 37 + 15) % 95) / 100)
    return goal


def seed_demo(db: Session) -> None:
    if (db.scalar(select(func.count(Firm.id))) or 0) > 0:
        return
    firms = [Firm(name=name) for name in DEMO_FIRM_NAMES]
    db.add_all(firms)
    db.flush()
    firm_by_name = {f.name: f for f in firms}
    pwd = hash_password(DEMO_PASSWORD)
    users = []
    for item in DEMO_USERS:
        firm = firm_by_name[item["firm"]] if item["firm"] else None
        users.append(User(
            firm_id=firm.id if firm else None, name=item["name"], email=item["email"],
            password_hash=pwd, role=item["role"],
        ))
    db.add_all(users)
    db.flush()
    db.add_all([
        StorageAccount(firm_id=firms[0].id, used_gb=0.0, auto=False, locked=False, events=[]),
        StorageAccount(firm_id=firms[1].id, used_gb=0.0, auto=False, locked=False, events=[]),
    ])
    _seed_project(db, users[0], "CNN · 几何图形分类", 0, False, "提升分类准确率", [99, 98, None], 10, 358)
    _seed_project(db, users[0], "实时语音降噪", 1, True, "低延迟降噪", [3.6, 0.96, 0.28], 10, 526)
    _seed_project(db, users[1], "远场语音增强", 1, True, "远场可懂度", [None, 0.98, None], 4, 160)
    _seed_project(db, users[2], "车内降噪", 1, False, "提升语音质量", [3.7, None, None], 6, 202)
    db.commit()


def main() -> None:
    from app.core.config import get_settings
    from app.db.session import init_schema, make_engine, make_session_factory

    settings = get_settings()
    engine = make_engine(settings.database_url)
    init_schema(engine)
    with make_session_factory(engine)() as db:
        seed_demo(db)
    print("演示数据已写入（仅在空库时生效）。")


if __name__ == "__main__":
    main()
