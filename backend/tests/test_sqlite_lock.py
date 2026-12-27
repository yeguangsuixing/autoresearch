"""SQLite 锁竞争：外部持写锁期间，接口写入应等待（busy_timeout）而不是立即失败；锁释放后成功。"""
import sqlite3
import threading
import time

from tests.conftest import configure_agent, create_goal, create_project


def test_write_waits_for_sqlite_lock_then_succeeds(client, app, h_admin1):
    configure_agent(client, h_admin1)
    project = create_project(client, h_admin1, name="锁竞争项目")
    goal = create_goal(client, h_admin1, project["id"], name="锁竞争目标", target=[99.9, None, None], concurrency=1)
    gid = goal["id"]
    db_path = app.state.settings.database_url.replace("sqlite:///", "")
    held = threading.Event()
    release = threading.Event()

    def holder():
        conn = sqlite3.connect(db_path, timeout=30)
        conn.execute("BEGIN IMMEDIATE")
        conn.execute("UPDATE goals SET guide = guide WHERE id = ?", (gid,))
        held.set()
        release.wait(timeout=5)
        conn.rollback()
        conn.close()

    t = threading.Thread(target=holder, daemon=True)
    t.start()
    assert held.wait(timeout=5)
    result: list[int] = []

    def writer():
        r = client.post(f"/api/v1/goals/{gid}/interventions", headers=h_admin1,
                        json={"action": "guidance", "guide": "锁竞争下的指导"})
        result.append(r.status_code)

    wt = threading.Thread(target=writer)
    start = time.monotonic()
    wt.start()
    time.sleep(0.6)
    release.set()
    wt.join(timeout=35)
    elapsed = time.monotonic() - start
    t.join(timeout=5)
    assert result and result[0] in (200, 409), result
    assert elapsed >= 0.5, f"写请求没有等待锁（{elapsed:.2f}s），可能走了错误路径"
    detail = client.get(f"/api/v1/goals/{gid}", headers=h_admin1).json()
    assert detail["guide"] == "锁竞争下的指导"
