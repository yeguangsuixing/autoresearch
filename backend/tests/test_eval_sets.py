"""评测集与基准管理接口。"""

from app.services import eval_sets as eval_svc


def test_normalize_items_parses_text_and_structures():
    assert eval_svc.normalize_items("") == []
    assert eval_svc.normalize_items("  \n ") == []
    assert eval_svc.normalize_items("你好 | 您好\n没有期望\n中文｜分隔") == [
        {"input": "你好", "expected": "您好", "note": ""},
        {"input": "没有期望", "expected": "", "note": ""},
        {"input": "中文", "expected": "分隔", "note": ""},
    ]
    assert eval_svc.normalize_items('[{"question": "Q1", "answer": "A1"}, {"prompt": "Q2", "label": "A2", "remark": "r"}]') == [
        {"input": "Q1", "expected": "A1", "note": ""},
        {"input": "Q2", "expected": "A2", "note": "r"},
    ]
    # 空输入被忽略；超长截断
    long_text = "x" * 5000
    items = eval_svc.normalize_items([{"input": "  "}, {"input": long_text}])
    assert len(items) == 1 and len(items[0]["input"]) == eval_svc.MAX_ITEM_TEXT


def test_normalize_tags_and_kind():
    assert eval_svc.normalize_tags("a, b，a; c") == ["a", "b", "a; c"]
    assert eval_svc.normalize_tags(["x", " x ", ""]) == ["x"]
    assert eval_svc.normalize_kind(None) == "custom"
    assert eval_svc.normalize_kind("QA") == "qa"


def test_eval_set_crud_and_benchmarks(client, h_admin1, h_admin2):
    # 创建（逐行文本用例）
    r = client.post("/api/v1/eval-sets", headers=h_admin1, json={
        "name": "客服问答评测集",
        "description": "基础问答",
        "kind": "qa",
        "tags": "客服, 中文",
        "items": "你好 | 您好\n退货怎么处理 | 联系客服",
    })
    assert r.status_code == 200, r.text
    created = r.json()
    set_id = created["id"]
    assert created["name"] == "客服问答评测集"
    assert created["kind"] == "qa" and created["kind_label"] == "问答"
    assert created["tags"] == ["客服", "中文"]
    assert created["item_count"] == 2
    assert created["items"][0] == {"input": "你好", "expected": "您好", "note": ""}
    assert created["benchmarks"] == []

    # 列表
    r = client.get("/api/v1/eval-sets", headers=h_admin1)
    assert r.status_code == 200
    items = r.json()["items"]
    assert [i["id"] for i in items] == [set_id]
    assert "items" not in items[0]  # 列表不返回完整用例
    assert items[0]["benchmark_count"] == 0

    # 搜索
    assert client.get("/api/v1/eval-sets", headers=h_admin1, params={"q": "客服"}).json()["items"]
    assert client.get("/api/v1/eval-sets", headers=h_admin1, params={"q": "不存在"}).json()["items"] == []

    # 更新：追加用例、改标签
    r = client.put(f"/api/v1/eval-sets/{set_id}", headers=h_admin1, json={
        "items": created["items"] + [{"input": "价格", "expected": "见官网"}],
        "tags": ["客服"],
    })
    assert r.status_code == 200, r.text
    updated = r.json()
    assert updated["item_count"] == 3 and updated["tags"] == ["客服"]

    # 基准 CRUD
    r = client.post("/api/v1/benchmarks", headers=h_admin1, json={
        "eval_set_id": set_id, "name": "准确率基线", "metric": "accuracy",
        "baseline_value": 0.82, "target_value": 0.9, "higher_is_better": True, "notes": "上线门槛",
    })
    assert r.status_code == 200, r.text
    bench = r.json()
    bench_id = bench["id"]
    assert bench["eval_set_id"] == set_id and bench["baseline_value"] == 0.82 and bench["target_value"] == 0.9
    assert bench["higher_is_better"] is True

    r = client.get("/api/v1/benchmarks", headers=h_admin1, params={"eval_set_id": set_id})
    assert [b["id"] for b in r.json()["items"]] == [bench_id]
    detail = client.get(f"/api/v1/eval-sets/{set_id}", headers=h_admin1).json()
    assert detail["benchmark_count"] == 1 and detail["benchmarks"][0]["id"] == bench_id

    r = client.put(f"/api/v1/benchmarks/{bench_id}", headers=h_admin1, json={
        "baseline_value": 0.85, "higher_is_better": False, "target_value": None,
    })
    assert r.status_code == 200, r.text
    changed = r.json()
    assert changed["baseline_value"] == 0.85 and changed["higher_is_better"] is False and changed["target_value"] is None

    # 其他用户不可见、不可改
    assert client.get(f"/api/v1/eval-sets/{set_id}", headers=h_admin2).status_code == 404
    assert client.put(f"/api/v1/eval-sets/{set_id}", headers=h_admin2, json={"name": "x"}).status_code == 404
    assert client.delete(f"/api/v1/eval-sets/{set_id}", headers=h_admin2).status_code == 404
    assert client.get("/api/v1/eval-sets", headers=h_admin2).json()["items"] == []
    assert client.post("/api/v1/benchmarks", headers=h_admin2, json={"eval_set_id": set_id, "name": "越权"}).status_code == 404
    assert client.delete(f"/api/v1/benchmarks/{bench_id}", headers=h_admin2).status_code == 404

    # 删除评测集级联删除基准
    r = client.delete(f"/api/v1/eval-sets/{set_id}", headers=h_admin1)
    assert r.status_code == 200
    assert client.get(f"/api/v1/eval-sets/{set_id}", headers=h_admin1).status_code == 404
    assert client.get("/api/v1/benchmarks", headers=h_admin1).json()["items"] == []


def test_eval_set_and_benchmark_validation(client, h_admin1):
    assert client.post("/api/v1/eval-sets", headers=h_admin1, json={"name": "  "}).status_code == 422
    assert client.post("/api/v1/eval-sets", headers=h_admin1, json={"name": "x", "kind": "unknown"}).status_code == 422
    assert client.post("/api/v1/eval-sets", headers=h_admin1, json={"name": "x", "items": 123}).status_code == 422

    r = client.post("/api/v1/eval-sets", headers=h_admin1, json={"name": "空评测集"})
    assert r.status_code == 200
    set_id = r.json()["id"]
    assert r.json()["item_count"] == 0 and r.json()["kind"] == "custom"

    assert client.post("/api/v1/benchmarks", headers=h_admin1, json={"name": "无评测集"}).status_code == 422
    assert client.post("/api/v1/benchmarks", headers=h_admin1, json={"eval_set_id": set_id, "name": ""}).status_code == 422
    assert client.post("/api/v1/benchmarks", headers=h_admin1, json={
        "eval_set_id": set_id, "name": "坏数字", "baseline_value": "abc",
    }).status_code == 422
    assert client.post("/api/v1/benchmarks", headers=h_admin1, json={"eval_set_id": 999999, "name": "不存在"}).status_code == 404

    # 默认指标 accuracy，基线与目标可空
    r = client.post("/api/v1/benchmarks", headers=h_admin1, json={"eval_set_id": set_id, "name": "默认基准"})
    assert r.status_code == 200
    b = r.json()
    assert b["metric"] == "accuracy" and b["baseline_value"] is None and b["target_value"] is None
    assert b["higher_is_better"] is True

    # 更新时数字校验
    assert client.put(f"/api/v1/benchmarks/{b['id']}", headers=h_admin1, json={"baseline_value": "x"}).status_code == 422
