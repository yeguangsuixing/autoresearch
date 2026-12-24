from sqlalchemy import event, select

from app.models import Experiment, Goal, Project, User


def _seed_overview_data(app):
    with app.state.session_factory() as db:
        admin1 = db.scalar(select(User).where(User.email == "admin1@test.local"))
        member1 = db.scalar(select(User).where(User.email == "member1@test.local"))
        assert admin1 is not None and member1 is not None

        p1 = Project(firm_id=admin1.firm_id, owner_id=admin1.id, name="项目一", domain=0, share=False,
                     metric_keys=[0, 1, 2], info=[], base_metrics=[])
        p2 = Project(firm_id=member1.firm_id, owner_id=member1.id, name="项目二", domain=0, share=True,
                     metric_keys=[0, 1, 2], info=[], base_metrics=[])
        p3 = Project(firm_id=member1.firm_id, owner_id=member1.id, name="项目三", domain=0, share=False,
                     metric_keys=[0, 1, 2], info=[], base_metrics=[])
        db.add_all([p1, p2, p3])
        db.flush()

        g1 = Goal(firm_id=admin1.firm_id, project_id=p1.id, name="目标A", state="已达成", target=[90, None, None],
                  tests=[], dataset={}, best=[88, None, None], n=2, slots=["GPU 0"])
        g2 = Goal(firm_id=admin1.firm_id, project_id=p1.id, name="目标B", state="研究中", target=[80, None, None],
                  tests=[], dataset={}, best=[None, None, None], n=2)
        g3 = Goal(firm_id=member1.firm_id, project_id=p2.id, name="目标C", state="待开始", target=[70, None, None],
                  tests=[], dataset={}, best=[None, None, None], n=2)
        g4 = Goal(firm_id=member1.firm_id, project_id=p3.id, name="隐藏目标", state="研究中", target=[60, None, None],
                  tests=[], dataset={}, best=[None, None, None], n=2)
        db.add_all([g1, g2, g3, g4])
        db.flush()

        # g1: 2 个运行中（slot 顺序打乱插入）+ 2 个历史，其中 1 个刷新最佳
        exps = [
            Experiment(firm_id=g1.firm_id, goal_id=g1.id, serial=1, kind=1, slot=1, state="completed",
                       metrics=[80, None, None], result="刷新最佳", env_id=1),
            Experiment(firm_id=g1.firm_id, goal_id=g1.id, serial=2, kind=1, slot=0, state="running",
                       metrics=None),
            Experiment(firm_id=g1.firm_id, goal_id=g1.id, serial=3, kind=1, slot=2, state="running",
                       metrics=None),
            Experiment(firm_id=g1.firm_id, goal_id=g1.id, serial=4, kind=1, slot=1, state="interrupted",
                       metrics=[70, None, None]),
            Experiment(firm_id=g1.firm_id, goal_id=g2.id, serial=10, kind=1, slot=0, state="completed",
                       metrics=[75, None, None]),
        ]
        db.add_all(exps)
        db.commit()
        return {"p1": p1.id, "p2": p2.id, "g1": g1.id, "g2": g2.id, "g3": g3.id}


def test_overview_ordering_fields_and_scope(client, app, h_admin1):
    ids = _seed_overview_data(app)

    r = client.get("/api/v1/overview?scope=all", headers=h_admin1)
    assert r.status_code == 200, r.text
    body = r.json()
    # 可见项目按 id 顺序（p1、p2；p3 未共享不可见），项目内按 Goal.id 顺序
    assert [g["id"] for g in body["goals"]] == [ids["g1"], ids["g2"], ids["g3"]]
    assert [g["name"] for g in body["goals"]] == ["目标A", "目标B", "目标C"]
    assert [g["project_id"] for g in body["goals"]] == [ids["p1"], ids["p1"], ids["p2"]]
    assert body["stats"] == {"live_experiments": 2, "goals": 3, "hist_experiments": 3, "achieved": 1}

    ga = body["goals"][0]
    assert ga["state"] == "已达成"
    assert ga["mine"] is True and ga["share"] is False and ga["owner_name"] == "林澈"
    assert ga["hist_count"] == 2 and ga["live_count"] == 2 and ga["refresh_count"] == 1
    # live 按 slot 排序：serial 2 (slot 0) 在前，serial 3 (slot 2) 在后
    assert [e["serial"] for e in ga["live"]] == [2, 3]
    # trend 仅包含有 metrics 的历史实验，按 serial 顺序
    assert [t["serial"] for t in ga["trend"]] == [1, 4]
    assert ga["trend"][0]["mode"] == "real" and ga["trend"][1]["mode"] == "sim"

    gb = body["goals"][1]
    assert gb["state"] == "研究中"
    assert gb["hist_count"] == 1 and gb["live_count"] == 0 and gb["refresh_count"] == 0
    assert [t["serial"] for t in gb["trend"]] == [10]

    gc = body["goals"][2]
    assert gc["mine"] is False and gc["share"] is True and gc["owner_name"] == "宋宁"
    assert gc["hist_count"] == 0 and gc["live_count"] == 0

    mine = client.get("/api/v1/overview?scope=mine", headers=h_admin1).json()
    assert [g["id"] for g in mine["goals"]] == [ids["g1"], ids["g2"]]
    assert mine["stats"] == {"live_experiments": 2, "goals": 2, "hist_experiments": 3, "achieved": 1}

    shared = client.get("/api/v1/overview?scope=shared", headers=h_admin1).json()
    assert [g["id"] for g in shared["goals"]] == [ids["g3"]]
    assert shared["stats"] == {"live_experiments": 0, "goals": 1, "hist_experiments": 0, "achieved": 0}


def _count_selects(app, fn):
    selects = []

    def before_cursor_execute(conn, cursor, statement, parameters, context, executemany):
        if statement.lstrip().upper().startswith("SELECT"):
            selects.append(statement)

    event.listen(app.state.engine, "before_cursor_execute", before_cursor_execute)
    try:
        result = fn()
    finally:
        event.remove(app.state.engine, "before_cursor_execute", before_cursor_execute)
    return result, len(selects)


def test_overview_query_count_is_constant_in_goal_count(client, app, h_admin1):
    ids = _seed_overview_data(app)
    with app.state.session_factory() as db:
        extra = []
        for i in range(12):
            g = Goal(firm_id=1, project_id=ids["p1"], name=f"批量目标{i}", state="研究中",
                     target=[50, None, None], tests=[], dataset={}, best=[None, None, None], n=1)
            db.add(g)
            db.flush()
            for s in range(1, 4):
                extra.append(Experiment(firm_id=1, goal_id=g.id, serial=s, kind=1, slot=s % 2,
                                        state="completed" if s % 2 else "running"))
        db.add_all(extra)
        db.commit()

    body_few, few_selects = _count_selects(app, lambda: client.get("/api/v1/overview?scope=all", headers=h_admin1).json())
    assert len(body_few["goals"]) == 15

    # 增加更多目标与实验后查询次数不应随目标数线性增长
    with app.state.session_factory() as db:
        extra = []
        for i in range(24):
            g = Goal(firm_id=1, project_id=ids["p1"], name=f"更多目标{i}", state="研究中",
                     target=[50, None, None], tests=[], dataset={}, best=[None, None, None], n=1)
            db.add(g)
            db.flush()
            for s in range(1, 3):
                extra.append(Experiment(firm_id=1, goal_id=g.id, serial=s, kind=1, slot=0, state="completed"))
        db.add_all(extra)
        db.commit()

    body_many, many_selects = _count_selects(app, lambda: client.get("/api/v1/overview?scope=all", headers=h_admin1).json())
    assert len(body_many["goals"]) == 39
    assert len(body_many["goals"]) > len(body_few["goals"])
    assert many_selects == few_selects
    # 批量查询：远少于目标数（原 N+1 实现约为 1 + 2*目标数）
    assert many_selects <= 6
