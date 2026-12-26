# -*- coding: utf-8 -*-
"""自定义两指标项目的目标：目标详情暴露 goal_metric_keys，修改目标只接受目标版本启用的指标。"""

from __future__ import annotations

from tests.conftest import create_goal, create_project


def test_custom_two_metric_goal_edit_uses_goal_metric_keys(client, h_admin1):
    p = create_project(
        client, h_admin1, name="双指标项目", task="文本分类模型微调", metrics="清晰度、噪声",
    )
    assert p["metric_keys"] == [0, 1]
    assert p["metric_names"] == ["清晰度", "噪声", "耗时 ms"]
    assert len(p["metric_defs"]) == 3

    g = create_goal(client, h_admin1, p["id"], name="双指标目标", target=[0.9, 20, None], concurrency=1)
    assert g["goal_metric_keys"] == [0, 1]
    assert g["metric_names"] == ["清晰度", "噪声", "耗时 ms"]
    assert g["target"] == [0.9, 20.0, None]

    # 未启用的第三个指标（耗时 ms）不能写入目标值
    r = client.patch(
        f"/api/v1/goals/{g['id']}", headers=h_admin1,
        json={"name": g["name"], "target": [0.9, 20, 0.5]},
    )
    assert r.status_code == 422, r.text
    assert r.json()["detail"] == "目标指标必须在项目已定义指标中"

    # 启用指标可正常修改，未启用指标保持 null
    r = client.patch(
        f"/api/v1/goals/{g['id']}", headers=h_admin1,
        json={"name": g["name"], "target": [0.92, 18, None]},
    )
    assert r.status_code == 200, r.text
    assert r.json()["target"] == [0.92, 18.0, None]


def test_goal_metric_keys_frozen_after_project_metrics_expand(client, h_admin1):
    p = create_project(
        client, h_admin1, name="指标扩容项目", task="文本分类模型微调", metrics="清晰度、噪声",
    )
    g = create_goal(client, h_admin1, p["id"], name="旧目标", target=[0.9, 20, None], concurrency=1)
    assert g["goal_metric_keys"] == [0, 1]

    values = list(p["info"])
    values[4] = "清晰度、噪声、耗时"
    r = client.put(f"/api/v1/projects/{p['id']}/profile", headers=h_admin1, json={"values": values})
    assert r.status_code == 200, r.text
    detail = client.get(f"/api/v1/goals/{g['id']}", headers=h_admin1).json()
    assert detail["project_metric_keys"] == [0, 1, 2]
    assert detail["goal_metric_keys"] == [0, 1]

    # 目标按创建时的版本冻结：新启用的第三个指标不可写入旧目标
    r = client.patch(
        f"/api/v1/goals/{g['id']}", headers=h_admin1,
        json={"name": g["name"], "target": [0.9, 20, 0.3]},
    )
    assert r.status_code == 422, r.text
