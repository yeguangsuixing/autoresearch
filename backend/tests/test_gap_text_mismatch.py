from types import SimpleNamespace

import app.services.sim as sim


def test_gap_text_tolerates_metric_name_mismatch(monkeypatch):
    goal = SimpleNamespace(target=[1.0, 2.0, 3.0], project=SimpleNamespace(domain=1))
    monkeypatch.setattr(sim, "metric_names", lambda g: ["A", "B"])
    monkeypatch.setattr(sim, "goal_task_type", lambda g: "asr")
    monkeypatch.setattr(sim, "is_custom_metric_task", lambda t: True)
    monkeypatch.setattr(
        sim,
        "goal_metric_defs",
        lambda g: [
            {"name": "A", "decimals": 2, "direction": "le", "format": "number"},
            {"name": "B", "decimals": 2, "direction": "le", "format": "number"},
        ],
    )
    monkeypatch.setattr(sim, "metric_direction", lambda g, i: "le")
    out = sim.gap_text(goal, [0.5, 0.5, 0.5])
    assert "指标 3" in out
    assert "A" in out and "B" in out
