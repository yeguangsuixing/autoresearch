"""可复现性：数据目录指纹与环境依赖快照。"""
import pathlib
from types import SimpleNamespace

from app.services import training_env as env_svc
from app.services.projects import dataset_manifest


def _make_tree(root: pathlib.Path) -> None:
    (root / "sub").mkdir(parents=True, exist_ok=True)
    (root / "a.txt").write_text("hello", encoding="utf-8")
    (root / "sub" / "b.bin").write_bytes(b"0123456789")


def test_manifest_is_stable_and_detects_changes(tmp_path):
    root = tmp_path / "data"
    _make_tree(root)

    first = dataset_manifest([["主训练集", "图形", str(root), 3, 0, ""]])[0]
    second = dataset_manifest([["主训练集", "图形", str(root), 3, 0, ""]])[0]
    assert first["exists"] is True
    assert first["file_count"] == 2 and first["total_bytes"] == 15
    assert first["hash"] and first["hash"] == second["hash"]

    (root / "a.txt").write_text("hellO", encoding="utf-8")
    third = dataset_manifest([["主训练集", "图形", str(root), 3, 0, ""]])[0]
    assert third["hash"] != first["hash"]


def test_manifest_marks_missing_and_remote_paths(tmp_path):
    missing = dataset_manifest([["远端", "图形", "/remote/path/not/here", 1, 0, ""]])[0]
    assert missing["exists"] is False and missing["hash"] is None
    assert missing["remote_hint"]


def test_manifest_truncates_at_file_limit(tmp_path):
    root = tmp_path / "many"
    root.mkdir()
    for i in range(5):
        (root / f"f{i}.txt").write_text(str(i), encoding="utf-8")
    entry = dataset_manifest([["主", "图形", str(root), 1, 0, ""]], max_files=3)[0]
    assert entry["file_count"] == 3 and entry["truncated"] is True


def test_env_lock_is_truncated_and_failure_is_silent(monkeypatch):
    big = "pkg==1.0\n" * 5000
    monkeypatch.setattr(env_svc.remote_ssh, "run", lambda *a, **k: SimpleNamespace(stdout=big, exit_code=0))
    lock = env_svc.collect_env_lock(target=None)
    assert lock is not None and len(lock) <= env_svc.ENV_LOCK_MAX_BYTES

    def boom(*a, **k):
        raise RuntimeError("ssh down")

    monkeypatch.setattr(env_svc.remote_ssh, "run", boom)
    assert env_svc.collect_env_lock(target=None) is None

    monkeypatch.setattr(env_svc.remote_ssh, "run", lambda *a, **k: SimpleNamespace(stdout="", exit_code=0))
    assert env_svc.collect_env_lock(target=None) is None
