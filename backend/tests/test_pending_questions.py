"""待回答问题全局提醒：草稿待答与目标待答聚合、结构字段、排序分页、归属过滤与结构兼容。"""

from __future__ import annotations

from datetime import datetime, timedelta

from app.models import ConversationDraft, Goal, Project, User

BASE = datetime(2026, 1, 1, 0, 0, 0)
URL = "/api/v1/pending-questions"


def _user(app, email: str) -> tuple[int, int | None]:
    with app.state.session_factory() as db:
        user = db.query(User).filter(User.email == email).one()
        return user.id, user.firm_id


def _add_draft(app, *, user_id: int, firm_id: int, values=None, status: str = "draft", pending=None,
               project_id: int | None = None, created_at=None, updated_at=None) -> int:
    when = created_at or BASE
    with app.state.session_factory() as db:
        draft = ConversationDraft(
            firm_id=firm_id, user_id=user_id, project_id=project_id,
            kind="modify" if project_id else "new",
            values=values if values is not None else ["草稿甲", "", "", "", "", ""],
            rows=[], tests=[], messages=[], status=status, pending_question=pending,
            created_at=when, updated_at=updated_at or when,
        )
        db.add(draft)
        db.commit()
        return draft.id


def _add_project(app, *, firm_id: int, owner_id: int, name: str) -> int:
    with app.state.session_factory() as db:
        project = Project(
            firm_id=firm_id, owner_id=owner_id, name=name,
            info=["", "", "", "", "", ""],
        )
        db.add(project)
        db.commit()
        return project.id


def _add_goal(app, *, firm_id: int, project_id: int, name: str, pending=None, state: str = "研究中",
              created_at=None, updated_at=None, archived_at=None) -> int:
    when = created_at or BASE
    with app.state.session_factory() as db:
        goal = Goal(
            firm_id=firm_id, project_id=project_id, name=name, target=[None, None, None],
            tests=[], dataset={}, state=state, pending_question=pending,
            created_at=when, updated_at=updated_at or when, archived_at=archived_at,
        )
        db.add(goal)
        db.commit()
        return goal.id


def _draft_pending_single(question="下一步选哪个测试集？", options=None, purpose="确认评估口径") -> dict:
    return {
        "id": "p1", "tool_call_id": "call_1", "question": question,
        "options": options or [], "purpose": purpose,
    }


def _draft_pending_multi(questions: list[dict], purpose="确认评估口径") -> dict:
    return {
        "id": "p2", "tool_call_id": "call_2",
        "questions": questions, "purpose": purpose,
    }


def _goal_pending(questions: list[dict], purpose="确认评估口径", created_at="2026-01-02 10:00:00") -> dict:
    return {"questions": questions, "purpose": purpose, "created_at": created_at}


def test_aggregates_draft_and_goal_with_fields(app, client, h_admin1):
    uid, firm_id = _user(app, "admin1@test.local")
    project_id = _add_project(app, firm_id=firm_id, owner_id=uid, name="图像项目")
    goal_id = _add_goal(
        app, firm_id=firm_id, project_id=project_id, name="目标甲",
        pending=_goal_pending([
            {"question": "本轮以哪个测试集为准？", "options": [{"label": "基准测试集"}, {"label": "唤醒测试集"}]},
            {"question": "最多跑几轮？"},
        ], created_at="2026-01-02 10:00:00"),
    )
    # 草稿提问时间更新（UTC 03:00 => 本地 11:00），应排在目标之前
    draft_id = _add_draft(
        app, user_id=uid, firm_id=firm_id, values=["草稿甲", "", "", "", "", ""],
        pending=_draft_pending_multi([
            {"question": "草稿问题一", "options": [{"label": "基准"}, {"value": "wake", "label": "唤醒"}]},
        ]),
        updated_at=datetime(2026, 1, 2, 3, 0, 0),
    )
    # 关联项目且草稿名称为空：标题回退「项目草稿 #id」并带项目名
    linked_id = _add_draft(
        app, user_id=uid, firm_id=firm_id, project_id=project_id,
        values=["", "", "", "", "", ""],
        pending=_draft_pending_single(question="关联项目问题"),
        updated_at=datetime(2026, 1, 1, 1, 0, 0),
    )

    r = client.get(URL, headers=h_admin1)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["total"] == 3
    assert [item["kind"] for item in body["items"]] == ["draft", "goal", "draft"]
    assert [item["target_id"] for item in body["items"]] == [draft_id, goal_id, linked_id]

    first = body["items"][0]
    assert first == {
        "kind": "draft",
        "target_id": draft_id,
        "title": "草稿甲",
        "questions": [{"text": "草稿问题一", "options": ["基准", "唤醒"]}],
        "question_id": "p2",
        "purpose": "确认评估口径",
        "created_at": "2026-01-02 11:00:00",
        "status_label": "待确认",
    }

    goal_item = body["items"][1]
    assert goal_item["kind"] == "goal"
    assert goal_item["target_id"] == goal_id
    assert goal_item["title"] == "目标甲 · 图像项目"
    assert goal_item["questions"] == [
        {"text": "本轮以哪个测试集为准？", "options": ["基准测试集", "唤醒测试集"]},
        {"text": "最多跑几轮？", "options": []},
    ]
    assert goal_item["purpose"] == "确认评估口径"
    assert goal_item["created_at"] == "2026-01-02 10:00:00"
    assert goal_item["status_label"] == "研究中"

    linked = body["items"][2]
    assert linked["title"] == f"项目草稿 #{linked_id} · 图像项目"
    assert linked["created_at"] == "2026-01-01 09:00:00"


def test_options_and_multi_question_compat(app, client, h_admin1):
    uid, firm_id = _user(app, "admin1@test.local")
    # 草稿旧单问题结构：options 字符串数组 + 对象数组混用
    draft_id = _add_draft(
        app, user_id=uid, firm_id=firm_id,
        pending=_draft_pending_single(
            question="选哪种数据划分？",
            options=["8:1:1", {"label": "7:2:1", "value": "721"}, {"value": "v-only", "label": "6:3:1"}, "8:1:1"],
        ),
    )
    project_id = _add_project(app, firm_id=firm_id, owner_id=uid, name="兼容项目")
    goal_id = _add_goal(
        app, firm_id=firm_id, project_id=project_id, name="兼容目标",
        pending=_goal_pending([
            {"question": "第一个问题", "options": ["A", "B"]},
            {"question": "第二个问题", "options": [{"label": "X"}], "purpose": "单独说明"},
            {"question": "   "},
            "第三个问题",
        ], created_at="2026-01-03 08:00:00"),
    )

    r = client.get(URL, headers=h_admin1)
    assert r.status_code == 200, r.text
    items = {item["kind"]: item for item in r.json()["items"]}
    assert r.json()["total"] == 2

    draft_item = items["draft"]
    assert draft_item["target_id"] == draft_id
    assert draft_item["questions"] == [
        {"text": "选哪种数据划分？", "options": ["8:1:1", "7:2:1", "6:3:1"]},
    ]

    goal_item = items["goal"]
    assert goal_item["target_id"] == goal_id
    assert goal_item["questions"] == [
        {"text": "第一个问题", "options": ["A", "B"]},
        {"text": "第二个问题", "options": ["X"], "purpose": "单独说明"},
        {"text": "第三个问题", "options": []},
    ]


def test_sort_desc_limit_50_and_total(app, client, h_admin1):
    uid, firm_id = _user(app, "admin1@test.local")
    ids: list[int] = []
    for i in range(55):
        ids.append(_add_draft(
            app, user_id=uid, firm_id=firm_id,
            pending=_draft_pending_single(question=f"问题{i}"),
            updated_at=BASE + timedelta(minutes=i),
        ))

    r = client.get(URL, headers=h_admin1)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["total"] == 55
    assert len(body["items"]) == 50
    assert [item["target_id"] for item in body["items"]] == list(reversed(ids))[:50]
    created = [item["created_at"] for item in body["items"]]
    assert created == sorted(created, reverse=True)
    assert created[0] == "2026-01-01 08:54:00"  # 第 55 条：UTC 00:54 => 东八区 08:54
    assert all(item["kind"] == "draft" for item in body["items"])


def test_user_and_firm_scoping(app, client, h_admin1, h_member1, h_admin2):
    a1_id, f1 = _user(app, "admin1@test.local")
    m1_id, _ = _user(app, "member1@test.local")
    a2_id, f2 = _user(app, "admin2@test.local")

    a1_draft = _add_draft(app, user_id=a1_id, firm_id=f1, pending=_draft_pending_single(question="A1 草稿"))
    m1_draft = _add_draft(app, user_id=m1_id, firm_id=f1, pending=_draft_pending_single(question="M1 草稿"))
    a2_draft = _add_draft(app, user_id=a2_id, firm_id=f2, pending=_draft_pending_single(question="A2 草稿"))

    a1_project = _add_project(app, firm_id=f1, owner_id=a1_id, name="A1 项目")
    m1_project = _add_project(app, firm_id=f1, owner_id=m1_id, name="M1 项目")
    a2_project = _add_project(app, firm_id=f2, owner_id=a2_id, name="A2 项目")
    a1_goal = _add_goal(
        app, firm_id=f1, project_id=a1_project, name="A1 目标",
        pending=_goal_pending([{"question": "A1 目标问题"}], created_at="2026-01-02 09:00:00"),
    )
    m1_goal = _add_goal(
        app, firm_id=f1, project_id=m1_project, name="M1 目标",
        pending=_goal_pending([{"question": "M1 目标问题"}], created_at="2026-01-02 09:00:00"),
    )
    a2_goal = _add_goal(
        app, firm_id=f2, project_id=a2_project, name="A2 目标",
        pending=_goal_pending([{"question": "A2 目标问题"}], created_at="2026-01-02 09:00:00"),
    )

    a1 = client.get(URL, headers=h_admin1).json()
    assert a1["total"] == 2
    assert {(i["kind"], i["target_id"]) for i in a1["items"]} == {
        ("draft", a1_draft), ("goal", a1_goal),
    }
    # 同公司其他用户的草稿不会泄漏给管理员（管理员不特殊放开）
    assert m1_draft not in {i["target_id"] for i in a1["items"] if i["kind"] == "draft"}
    assert m1_goal not in {i["target_id"] for i in a1["items"] if i["kind"] == "goal"}

    m1 = client.get(URL, headers=h_member1).json()
    assert m1["total"] == 2
    assert {(i["kind"], i["target_id"]) for i in m1["items"]} == {
        ("draft", m1_draft), ("goal", m1_goal),
    }

    a2 = client.get(URL, headers=h_admin2).json()
    assert a2["total"] == 2
    assert {(i["kind"], i["target_id"]) for i in a2["items"]} == {
        ("draft", a2_draft), ("goal", a2_goal),
    }


def test_excludes_empty_non_draft_and_missing_text(app, client, h_admin1):
    uid, firm_id = _user(app, "admin1@test.local")
    project_id = _add_project(app, firm_id=firm_id, owner_id=uid, name="过滤项目")

    valid_draft = _add_draft(app, user_id=uid, firm_id=firm_id, pending=_draft_pending_single(question="有效草稿问题"))
    valid_goal = _add_goal(
        app, firm_id=firm_id, project_id=project_id, name="有效目标",
        pending=_goal_pending([{"question": "有效目标问题"}], created_at="2026-01-02 12:00:00"),
    )

    # 草稿：pending 为空 / 非 draft 状态 / skipped / 缺问题文本
    _add_draft(app, user_id=uid, firm_id=firm_id, pending=None)
    _add_draft(app, user_id=uid, firm_id=firm_id, status="confirming", pending=_draft_pending_single(question="确认中"))
    _add_draft(app, user_id=uid, firm_id=firm_id, status="confirmed", pending=_draft_pending_single(question="已确认"))
    _add_draft(app, user_id=uid, firm_id=firm_id, pending={"skipped": True})
    _add_draft(app, user_id=uid, firm_id=firm_id, pending=_draft_pending_single(question="   "))
    _add_draft(
        app, user_id=uid, firm_id=firm_id,
        pending=_draft_pending_multi([{"question": ""}, {"options": ["只有一个选项"]}]),
    )

    # 目标：pending 为空 / 缺问题文本 / 已归档
    _add_goal(app, firm_id=firm_id, project_id=project_id, name="空目标", pending=None)
    _add_goal(
        app, firm_id=firm_id, project_id=project_id, name="缺文本目标",
        pending=_goal_pending([{"question": "  "}, {"options": ["A"]}], created_at="2026-01-02 12:00:00"),
    )
    _add_goal(
        app, firm_id=firm_id, project_id=project_id, name="归档目标",
        pending=_goal_pending([{"question": "归档目标问题"}], created_at="2026-01-02 12:00:00"),
        archived_at=BASE,
    )

    body = client.get(URL, headers=h_admin1).json()
    assert body["total"] == 2
    assert {(i["kind"], i["target_id"]) for i in body["items"]} == {
        ("draft", valid_draft), ("goal", valid_goal),
    }
    assert all(item["questions"] for item in body["items"])


def test_requires_login(client):
    assert client.get(URL).status_code == 401
    assert client.get(URL, headers={"Authorization": "Bearer invalid"}).status_code == 401


def test_admin_only_sees_own(app, client, h_platform, h_admin1, h_member1):
    platform_id, platform_firm = _user(app, "platform@test.local")
    a1_id, f1 = _user(app, "admin1@test.local")

    platform_draft = _add_draft(
        app, user_id=platform_id, firm_id=f1,
        pending=_draft_pending_single(question="平台管理员自己的草稿问题"),
    )
    admin_draft = _add_draft(app, user_id=a1_id, firm_id=f1, pending=_draft_pending_single(question="A1 草稿问题"))
    project_id = _add_project(app, firm_id=f1, owner_id=a1_id, name="A1 项目")
    admin_goal = _add_goal(
        app, firm_id=f1, project_id=project_id, name="A1 目标",
        pending=_goal_pending([{"question": "A1 目标问题"}], created_at="2026-01-02 12:00:00"),
    )

    platform = client.get(URL, headers=h_platform).json()
    assert platform["total"] == 1
    assert [(i["kind"], i["target_id"]) for i in platform["items"]] == [("draft", platform_draft)]
    assert platform_firm is None

    # 其他用户（同公司管理员 / 普通成员）也看不到平台管理员的草稿
    admin_body = client.get(URL, headers=h_admin1).json()
    assert {(i["kind"], i["target_id"]) for i in admin_body["items"]} == {
        ("draft", admin_draft), ("goal", admin_goal),
    }
    member_body = client.get(URL, headers=h_member1).json()
    assert member_body["total"] == 0
    assert member_body["items"] == []
