"""实验进度统一展示：真实远端优先使用原始 epoch/step 进度，旧真实实验回退百分比，模拟实验回退 epoch。"""
from __future__ import annotations


def _num(value) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _fmt(value) -> str:
    if not _num(value):
        return "—"
    f = float(value)
    if abs(f - round(f)) < 1e-9:
        return str(int(round(f)))
    return f"{f:.4g}"


def progress_info(exp) -> dict:
    data = getattr(exp, "remote_metrics", None)
    data = data if isinstance(data, dict) else {}
    prog = data.get("progress") if isinstance(data.get("progress"), dict) else {}
    unit = str(prog.get("unit") or "").strip().lower()
    value, total = prog.get("value"), prog.get("total")
    if unit not in ("epoch", "step"):
        points = [p for p in (data.get("points") or []) if isinstance(p, dict)]
        explicit = next(
            (str(p.get("unit")).strip().lower() for p in points
             if str(p.get("unit") or "").strip().lower() in ("epoch", "step")),
            "",
        )
        if explicit:
            unit = explicit
        elif any(_num(p.get("epoch")) for p in points):
            unit = "epoch"
        elif any(_num(p.get("step")) for p in points):
            unit = "step"
    if unit in ("epoch", "step") and _num(value) and _num(total) and float(total) > 0:
        raw_pct = prog.get("percent")
        if not _num(raw_pct):
            raw_pct = int(round(100.0 * float(value) / float(total)))
        pct = int(raw_pct) if abs(float(raw_pct) - round(float(raw_pct))) < 1e-9 else round(float(raw_pct), 1)
        short = f"{unit} {_fmt(value)}/{_fmt(total)}"
        return {"unit": unit, "value": value, "total": total, "percent": pct,
                "short_label": short, "label": f"{short}（{pct}%）"}

    t = int(getattr(exp, "t", 0) or 0)
    length = int(getattr(exp, "length", 0) or 0)
    pct = min(100, int(round(100.0 * t / length))) if length > 0 else 0
    if getattr(exp, "env_id", None):
        # 旧真实实验只保存了归一化进度，无法还原原始 epoch/step 数值
        return {"unit": "percent", "value": pct, "total": 100, "percent": pct,
                "short_label": f"{pct}%", "label": f"{pct}%"}
    return {"unit": "epoch", "value": t, "total": length, "percent": pct,
            "short_label": f"epoch {t}/{length}", "label": f"epoch {t}/{length}（{pct}%）"}


def progress_label(exp) -> str:
    return str(progress_info(exp).get("label") or "")


# ---------------------------------------------------------------- 实验阶段（stage）
#
# 阶段只对「运行中（state=running）」的实验有意义：
# - 真实实验（env_id 非空）：按远端真实执行状态推导，不看 t/length 百分比——
#     * 未提交远端（launch_state=preparing，或 remote_status 为空/submitted 且 remote_started_at 为空）→ 准备
#     * 远端训练进程已退出 / 消失 / 被取消（remote_exit 非空或 remote_status in exited/vanished/cancelled）
#       但实验尚未收口（仍 running）→ 平台/执行者正在评估 checkpoint、写指标并收口 → 评估中
#     * 其余（已提交、远端进程在运行或刚提交尚未被轮询到）→ 训练中
#   真实实验收口（finish_experiment）在同一个同步调用里写完指标、回报并置 completed，
#   不存在「指标已写入、仍 running 等收口」的中间态，因此真实实验没有「总结中」阶段。
# - 模拟实验：模拟引擎按 t/length 推进（无真实评估进程），沿用阈值：准备 → 训练中 → 评估中 → 总结中。
#
# 只依赖 Experiment 的标量字段，可在任意展示处复用（报告 / DTO / 协调者上下文 / 运维 / 桌面监控 / 报告图）。
EXIT_SEEN_STATUSES = ("exited", "vanished", "cancelled")


def remote_exit_seen(exp) -> bool:
    """远端训练进程是否已结束（拿到退出码，或被判定消失 / 取消）。"""
    return getattr(exp, "remote_exit", None) is not None or str(getattr(exp, "remote_status", "") or "") in EXIT_SEEN_STATUSES


def remote_not_submitted(exp) -> bool:
    """真实实验是否尚未提交远端训练（准备阶段）。"""
    launch = str(getattr(exp, "launch_state", "") or "")
    if launch == "preparing":
        return True
    status = getattr(exp, "remote_status", None)
    return status in (None, "", "submitted") and not getattr(exp, "remote_started_at", None)


def real_stage(exp) -> str:
    """真实实验（env_id 非空）当前阶段的真实推导。"""
    if remote_not_submitted(exp):
        return "准备"
    if remote_exit_seen(exp):
        return "评估中"
    return "训练中"


def sim_stage(exp) -> str:
    """模拟实验（无 env_id）按模拟引擎推进进度 t/length 的阶段（历史口径，保持不变）。"""
    total = max(1, int(getattr(exp, "length", 0) or 0))
    t = int(getattr(exp, "t", 0) or 0)
    if t < 3:
        return "准备"
    if t >= total - 2:
        return "总结中"
    if t > total * 0.8:
        return "评估中"
    return "训练中"


def experiment_stage(exp) -> str:
    """统一阶段入口：真实实验（env_id 非空）按真实状态推导，模拟实验按 t/length 阈值。"""
    if getattr(exp, "env_id", None):
        return real_stage(exp)
    return sim_stage(exp)


def live_stage(exp) -> str | None:
    """运行中实验的阶段展示值；非运行中（已完成 / 失败 / 中断）返回 None。"""
    if str(getattr(exp, "state", "") or "") != "running":
        return None
    return experiment_stage(exp)
