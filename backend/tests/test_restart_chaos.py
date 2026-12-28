"""重启/崩溃恢复混沌：后端进程在刚写入后被 SIGKILL，重启后校验「无卡死、无重复、无丢失」不变量。

说明：模拟模式的 running 实验是「模拟推进中」的正常状态（重启后由下一次 tick 继续推进），
不要求重启后消失；真实远端实验的重启对账由 test_remote_* 覆盖。
"""
import os
import socket
import sqlite3
import subprocess
import sys
import time
from pathlib import Path

import httpx

BACKEND = Path(__file__).resolve().parents[1]


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _start_backend(db_path: Path, port: int, log_path: Path) -> subprocess.Popen:
    env = os.environ.copy()
    env.update({
        "ORBIT_DATABASE_URL": "sqlite:///" + db_path.as_posix(),
        "ORBIT_SEED_DEMO": "true",
        "ORBIT_SIM_AUTOSTART": "false",
        "ORBIT_LLM_AGENTS_ENABLED": "false",
        "ORBIT_WORKSPACE_DIR": str(db_path.parent / "workspaces"),
    })
    with open(log_path, "ab") as log:
        proc = subprocess.Popen(
            [sys.executable, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", str(port)],
            cwd=str(BACKEND), env=env, stdout=log, stderr=subprocess.STDOUT,
        )
    url = f"http://127.0.0.1:{port}"
    deadline = time.time() + 90
    while time.time() < deadline:
        if proc.poll() is not None:
            raise RuntimeError("backend exited: " + log_path.read_text(encoding="utf-8", errors="ignore")[-2000:])
        try:
            if httpx.get(url + "/healthz", timeout=1).status_code == 200:
                return proc
        except Exception:
            time.sleep(0.25)
    proc.kill()
    raise RuntimeError("backend start timeout")


def _kill(proc: subprocess.Popen) -> None:
    """跨平台硬杀：POSIX 上 Popen.kill() 即 SIGKILL；Windows 上调用 TerminateProcess。"""
    try:
        proc.kill()
    except OSError:
        pass
    try:
        proc.wait(timeout=5)
    except subprocess.TimeoutExpired:
        try:
            proc.kill()
            proc.wait(timeout=5)
        except Exception:  # noqa: BLE001
            pass


def _invariants(db_path: Path) -> list[str]:
    conn = sqlite3.connect(db_path)
    problems: list[str] = []
    try:
        cur = conn.cursor()
        # 1) 对话轮次不能停在 running
        try:
            rows = cur.execute("SELECT id, status FROM chat_turns WHERE status = 'running'").fetchall()
            if rows:
                problems.append(f"重启后 chat_turns 仍有 running 行: {rows[:5]}")
        except sqlite3.OperationalError:
            pass
        # 2) 同一目标下实验 serial 不能重复
        dup = cur.execute(
            "SELECT goal_id, serial, COUNT(*) c FROM experiments GROUP BY goal_id, serial HAVING c > 1"
        ).fetchall()
        if dup:
            problems.append(f"实验 serial 重复: {dup[:5]}")
        # 3) 计划版本号连续无空洞（仅成功计划）
        try:
            rows = cur.execute(
                "SELECT goal_id, plan_version FROM agent_runs WHERE kind='plan' AND status='ok' "
                "ORDER BY goal_id, plan_version"
            ).fetchall()
            by_goal: dict[int, list[int]] = {}
            for gid, ver in rows:
                by_goal.setdefault(gid, []).append(ver)
            for gid, vers in by_goal.items():
                expect = list(range(1, len(vers) + 1))
                if [v for v in vers if v is not None] != expect:
                    problems.append(f"目标 {gid} 计划版本不连续: {vers}")
        except sqlite3.OperationalError:
            pass
        # 4) 通知不能永久停在处理中
        try:
            rows = cur.execute("SELECT id, text FROM coordinator_notices WHERE state = '处理中'").fetchall()
            if rows:
                problems.append(f"重启后仍有处理中通知: {rows[:3]}")
        except sqlite3.OperationalError:
            pass
        # 5) goal.top 必须指向本目标内存在的已完成实验（或 0/基线）
        try:
            rows = cur.execute(
                "SELECT g.id, g.top FROM goals g WHERE g.top IS NOT NULL AND g.top > 0 "
                "AND NOT EXISTS (SELECT 1 FROM experiments e WHERE e.goal_id = g.id AND e.serial = g.top "
                "AND e.state = 'completed')"
            ).fetchall()
            if rows:
                problems.append(f"goal.top 指向不存在/未完成实验: {rows[:5]}")
        except sqlite3.OperationalError:
            pass
        # 6) 知识库条目编号在目标内唯一
        try:
            rows = cur.execute(
                "SELECT goal_id, code, COUNT(*) c FROM knowledge_entries GROUP BY goal_id, code HAVING c > 1"
            ).fetchall()
            if rows:
                problems.append(f"知识库条目编号重复: {rows[:5]}")
        except sqlite3.OperationalError:
            pass
    finally:
        conn.close()
    return problems


def test_restart_chaos_kill_and_recover(tmp_path):
    """反复 SIGKILL 后端进程，重启后校验不变量；同时验证演示数据下接口仍可用。"""
    db_path = tmp_path / "chaos.db"
    log_path = tmp_path / "chaos.log"
    port = _free_port()
    proc = _start_backend(db_path, port, log_path)
    base = f"http://127.0.0.1:{port}"
    try:
        r = httpx.post(base + "/api/v1/auth/login",
                       json={"email": "lin@xinghe.example", "password": "orbit123"}, timeout=20)
        headers = {"Authorization": "Bearer " + r.json()["token"]}
        client = httpx.Client(base_url=base, headers=headers, timeout=20)
        client.get("/api/v1/overview")
        client.post("/api/v1/projects/chat-drafts", json={"kind": "new"})
        for round_no in range(3):
            time.sleep(0.15)
            _kill(proc)
            proc = _start_backend(db_path, port, log_path)
            problems = _invariants(db_path)
            assert not problems, f"第 {round_no + 1} 轮重启后不变量被破坏：\n" + "\n".join(problems)
            assert httpx.get(base + "/healthz", timeout=5).status_code == 200
        r = httpx.post(base + "/api/v1/auth/login",
                       json={"email": "lin@xinghe.example", "password": "orbit123"}, timeout=20)
        assert r.status_code == 200, r.text
    finally:
        _kill(proc)
