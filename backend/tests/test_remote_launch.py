"""远端启动命令：激活命令必须作用于启动 shell 本身（macOS 依赖 setsid 垫片）。"""
from types import SimpleNamespace

from app.services.remote_exec import build_launch_command


def _env(activate):
    return SimpleNamespace(activate_cmd=activate)


def test_activate_prefix_comes_before_cd():
    cmd = build_launch_command(_env("export PATH=/opt/orbit-shim:$PATH"), "/data/orbit/p1/g1/exp-000001")
    assert cmd.startswith("export PATH=/opt/orbit-shim:$PATH ; ")
    assert "cd /data/orbit/p1/g1/exp-000001" in cmd
    assert "rm -f orbit.exit train.log" in cmd
    assert "setsid nohup bash run.sh" in cmd
    assert "nohup bash run.sh" in cmd
    assert cmd.rstrip().endswith("echo launched")


def test_without_activate_starts_with_cd():
    cmd = build_launch_command(_env(None), "/data/orbit/x")
    assert cmd.startswith("cd /data/orbit/x")


def test_special_characters_are_quoted():
    cmd = build_launch_command(_env(""), "/data/orbit/exp dir/1")
    assert "'/data/orbit/exp dir/1'" in cmd
