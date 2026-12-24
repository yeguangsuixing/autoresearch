"""overlay 工作目录占用口径：只统计可写层 upper/work，不把只读参考工程算进来。"""

from __future__ import annotations

from types import SimpleNamespace

from app.services import experiment_ops, remote_ssh, training_env


def test_measure_remote_workspace_overlay_counts_upper_only(monkeypatch):
    calls: list[str] = []
    monkeypatch.setattr(training_env, "target_for", lambda env, secret=None: SimpleNamespace(host="h"))
    monkeypatch.setattr(
        remote_ssh, "run",
        lambda target, cmd, timeout=None: calls.append(cmd) or SimpleNamespace(exit_code=0, stdout="2048\n"),
    )
    settings = SimpleNamespace(fernet_secret="secret")

    n, scope = experiment_ops._measure_remote_workspace(
        SimpleNamespace(id=1), "/data/orbit/p1/g1/exp-000001/merged", "overlay", settings,
    )
    assert n == 2048 * 1024 and scope == "upper"
    cmd = calls[0]
    assert "/upper" in cmd and "/work" in cmd
    assert "/merged" not in cmd

    # 非 overlay 模式：统计完整工作目录
    n2, scope2 = experiment_ops._measure_remote_workspace(
        SimpleNamespace(id=1), "/data/orbit/p1/g1/exp-000002", "copy", settings,
    )
    assert n2 == 2048 * 1024 and scope2 == "full"
    assert "exp-000002" in calls[1] and "/merged" not in calls[1]
