"""历史目标默认开启「目标持续优化」：仅 migrate 前未设置的 NULL 目标回填为开启，显式关闭不受影响。"""

from sqlalchemy import create_engine

from app.db.base import Base
from app.db.session import init_schema
from app.models import Goal, Project, User


def _seed_old_goals(engine):
    """模拟功能上线前的旧库：创建包含若干条 NULL/已关闭 continue_optimizing 的目标。"""
    from sqlalchemy.orm import sessionmaker

    factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False, future=True)
    with factory() as db:
        admin = User(
            firm_id=1, email="lin@xinghe.example", name="林", password_hash="x", role="firm_admin",
        )
        db.add(admin)
        db.flush()
        project = Project(
            firm_id=1, owner_id=admin.id, name="旧项目", domain=0, info=["", "CNN 图像分类"],
            metric_names=["准确率 %", "F1 %", "延迟 ms"], metric_keys=[0, 1, 2],
        )
        db.add(project)
        db.flush()
        for name, state, continue_optimizing in (
            ("旧目标A", "已暂停", None),
            ("旧目标B", "研究中", None),
            ("显式关闭", "已暂停", False),
            ("显式开启", "研究中", True),
        ):
            db.add(Goal(
                firm_id=1, project_id=project.id, name=name, target=[95, None, None], n=1,
                tests=[["基准测试集", "/data/test"]], dataset={"ver": 1, "rows": []},
                state=state, best=[80], top=0, serial=0, log=[], held=[], continue_optimizing=continue_optimizing,
            ))
        db.commit()


def test_legacy_goals_default_enable_continue_optimizing():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    _seed_old_goals(engine)
    init_schema(engine)
    from sqlalchemy.orm import sessionmaker

    factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False, future=True)
    with factory() as db:
        rows = db.query(Goal).all()
    by_name = {g.name: g.continue_optimizing for g in rows}
    assert by_name["旧目标A"] is True
    assert by_name["旧目标B"] is True
    assert by_name["显式关闭"] is False
    assert by_name["显式开启"] is True

    # 再次 init 不会把显式关闭改回
    init_schema(engine)
    with factory() as db:
        rows = db.query(Goal).all()
    by_name = {g.name: g.continue_optimizing for g in rows}
    assert by_name["显式关闭"] is False
    assert by_name["旧目标A"] is True
