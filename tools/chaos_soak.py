#!/usr/bin/env python3
"""混沌长跑脚本：在临时 SQLite 上启动演示后端，随机执行接口操作并随机 SIGKILL/重启，
每轮校验「数据不重不漏、无卡死、无 500」不变量。用于本地/定时任务里持续找 bug。

用法：
    python tools/chaos_soak.py --rounds 5 [--seed 42] [--keep]
退出码 0 表示全部轮次通过；发现不变量被破坏时打印详情并以 1 退出。
"""
from __future__ import annotations

import argparse
import os
import random
import shutil
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _start(db_path: Path, port: int, log_path: Path) -> subprocess.Popen:
    env = os.environ.copy()
    env.update({
        "ORBIT_DATABASE_URL": "sqlite:///" + db_path.as_posix(),
        "ORBIT_SEED_DEMO": "true",
        "ORBIT_SIM_AUTOSTART": "true",
        "ORBIT_SIM_TICK_SECONDS": "0.5",
        "ORBIT_LLM_AGENTS_ENABLED": "false",
        "ORBIT_WORKSPACE_DIR": str(db_path.parent / "workspaces"),
    })
    with open(log_path, "ab") as log:
        proc = subprocess.Popen(
            [sys.executable, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", str(port)],
            cwd=str(BACKEND), env=env, stdout=log, stderr=subprocess.STDOUT,
        )
    deadline = time.time() + 90
    while time.time() < deadline:
        if proc.poll() is not None:
            raise RuntimeError("backend exited: " + log_path.read_text(encoding="utf-8", errors="ignore")[-2000:])
        try:
            if httpx.get(f"http://127.0.0.1:{port}/healthz", timeout=1).status_code == 200:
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
        try:
            rows = cur.execute("SELECT id, status FROM chat_turns WHERE status = 'running'").fetchall()
            if rows:
                problems.append(f"chat_turns 仍有 running: {rows[:3]}")
        except sqlite3.OperationalError:
            pass
        dup = cur.execute(
            "SELECT goal_id, serial, COUNT(*) c FROM experiments GROUP BY goal_id, serial HAVING c > 1"
        ).fetchall()
        if dup:
            problems.append(f"实验 serial 重复: {dup[:3]}")
        dup2 = cur.execute(
            "SELECT goal_id, code, COUNT(*) c FROM knowledge_entries GROUP BY goal_id, code HAVING c > 1"
        ).fetchall()
        if dup2:
            problems.append(f"知识库编号重复: {dup2[:3]}")
        try:
            rows = cur.execute(
                "SELECT goal_id, plan_version FROM agent_runs WHERE kind='plan' AND status='ok' ORDER BY goal_id, plan_version"
            ).fetchall()
            by_goal: dict[int, list[int]] = {}
            for gid, ver in rows:
                by_goal.setdefault(gid, []).append(ver)
            for gid, vers in by_goal.items():
                if [v for v in vers if v is not None] != list(range(1, len(vers) + 1)):
                    problems.append(f"目标 {gid} 计划版本不连续: {vers}")
        except sqlite3.OperationalError:
            pass
        rows = cur.execute(
            "SELECT g.id, g.top FROM goals g WHERE g.top IS NOT NULL AND g.top > 0 AND NOT EXISTS "
            "(SELECT 1 FROM experiments e WHERE e.goal_id = g.id AND e.serial = g.top AND e.state = 'completed')"
        ).fetchall()
        if rows:
            problems.append(f"goal.top 指向未完成实验: {rows[:3]}")
    finally:
        conn.close()
    return problems


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--rounds", type=int, default=3)
    ap.add_argument("--seed", type=int, default=None)
    ap.add_argument("--keep", action="store_true", help="保留临时目录（数据库与日志）")
    args = ap.parse_args()
    rng = random.Random(args.seed)
    workdir = Path(tempfile.mkdtemp(prefix="orbit-chaos-soak-"))
    db_path = workdir / "chaos.db"
    log_path = workdir / "chaos.log"
    port = _free_port()
    base = f"http://127.0.0.1:{port}"
    proc = _start(db_path, port, log_path)
    failures: list[str] = []
    try:
        tok = httpx.post(base + "/api/v1/auth/login",
                         json={"email": "lin@xinghe.example", "password": "orbit123"}, timeout=20).json()["token"]
        client = httpx.Client(base_url=base, headers={"Authorization": "Bearer " + tok}, timeout=30)
        for rnd in range(1, args.rounds + 1):
            # 随机操作：查询、建草稿、推进 tick、创建目标、改并发
            for _ in range(rng.randint(2, 5)):
                op = rng.choice(["overview", "draft", "tick", "goal", "goals", "experiments"])
                try:
                    if op == "overview":
                        r = client.get("/api/v1/overview")
                    elif op == "draft":
                        r = client.post("/api/v1/projects/chat-drafts", json={"kind": "new"})
                    elif op == "tick":
                        r = client.post("/api/v1/sim/tick")
                    elif op == "goals":
                        r = client.get("/api/v1/projects")
                    elif op == "experiments":
                        goals = client.get("/api/v1/overview").json().get("goals") or []
                        r = client.get(f"/api/v1/goals/{goals[0]['id']}/experiments") if goals else httpx.Response(200, request=httpx.Request("GET", base))
                    else:
                        goals = client.get("/api/v1/overview").json().get("goals") or []
                        r = client.get(f"/api/v1/goals/{goals[0]['id']}") if goals else httpx.Response(200, request=httpx.Request("GET", base))
                    if r.status_code >= 500:
                        failures.append(f"round {rnd}: {op} -> {r.status_code} {r.text[:120]}")
                except Exception as exc:  # noqa: BLE001
                    failures.append(f"round {rnd}: {op} 异常 {exc}")
            # 随机时刻 SIGKILL 并重启
            time.sleep(rng.uniform(0.05, 0.4))
            _kill(proc)
            proc = _start(db_path, port, log_path)
            problems = _invariants(db_path)
            if problems:
                failures.append(f"round {rnd} 重启后不变量破坏: " + "; ".join(problems))
            tok = httpx.post(base + "/api/v1/auth/login",
                             json={"email": "lin@xinghe.example", "password": "orbit123"}, timeout=20).json()["token"]
            client = httpx.Client(base_url=base, headers={"Authorization": "Bearer " + tok}, timeout=30)
            print(f"round {rnd}/{args.rounds} ok")
    finally:
        _kill(proc)
        if args.keep:
            print("保留临时目录：", workdir)
        else:
            shutil.rmtree(workdir, ignore_errors=True)
    if failures:
        print("发现不变量破坏：")
        for f in failures:
            print(" -", f)
        return 1
    print("全部轮次通过")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
