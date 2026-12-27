"""真实演示种子数据回放：读取全部 GET 端点，任何 5xx 都视为回归。"""

import collections


def test_replay_demo(demo_app, h_admin1):
    app, client, tokens = demo_app
    headers = tokens["lin@xinghe.example"]
    spec = client.app.openapi()
    ov = client.get("/api/v1/overview", headers=headers).json()
    goal_id = ov["goals"][0]["id"] if ov.get("goals") else 1
    projects = client.get("/api/v1/projects?scope=mine", headers=headers).json().get("projects") or []
    pid = projects[0]["id"] if projects else 1
    detail = client.get(f"/api/v1/goals/{goal_id}", headers=headers).json()
    live = (detail.get("live") or [{}])[0]
    exp_id = live.get("id") or 1
    ids = {"goal_id": goal_id, "project_id": pid, "exp_id": exp_id, "experiment_id": exp_id,
           "draft_id": 1, "eval_set_id": 1, "benchmark_id": 1, "env_id": 1, "upload_id": 1,
           "hypothesis_id": 1, "subagent_id": 1, "notification_id": 1, "user_id": 1, "session_id": 1,
           "message_id": 1, "seq": 1, "thread_id": 1, "task_id": 1, "proposal_id": 1, "slot": "CPU 1",
           "index": 0, "role": "0", "doc_id": "overview"}
    bad = []
    counts = collections.Counter()
    for path, ops in spec["paths"].items():
        if "get" not in ops or not path.startswith("/api/v1"):
            continue
        if "{" in path:
            names = [p.split("}")[0] for p in path.split("{")[1:]]
            if any(n not in ids for n in names):
                continue
            url = path
            for n in names:
                url = url.replace("{" + n + "}", str(ids[n]))
        else:
            url = path
        # 跳过 SSE/流式
        if "stream" in url:
            continue
        spec_ops = ops["get"].get("parameters", [])
        params = {}
        for q in spec_ops:
            if q.get("in") == "query" and q.get("required"):
                params[q["name"]] = "1" if "goal" in q["name"] or "id" in q["name"] else "x"
        try:
            r = client.get(url, params=params, headers=headers)
            counts[r.status_code] += 1
            if r.status_code >= 500:
                bad.append((r.status_code, url, r.text[:120]))
        except Exception as exc:
            bad.append(("EXC", url, str(exc)[:120]))
    assert counts.get(200, 0) >= 40, dict(counts)
    assert not bad, "演示数据回放出现 5xx：\n" + "\n".join(str(b) for b in bad[:20])
