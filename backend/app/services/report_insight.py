"""实验研究报告的决策辅助内容：顶部结论速览、实验设计与可信度、产物与评估、失败根因、下一步行动。

只使用实验记录中的真实字段（不推断补全）；未记录的项明确标注「未记录」。
本模块被 sim.py 的报告构建（真实 / 模拟模式）与 report_export.py 的 Markdown 渲染共用。
"""

from app.db.base import local_strdef _text(value) -> str:
    return "" if value is None else str(value).strip()


def _fmt_time(value) -> str:
    try:
        return local_str(value) or "—（未记录）"
    except Exception:  # noqa: BLE001
        return "—（未记录）"


def evaluate_evidence(run, goal_name: str, live: bool, status: str, metrics) -> dict:
    """评估实验回报是否可用：调用失败 / 空内容 / 看起来像错误信息都不作为经验使用。"""
    if run is None:
        return {"ok": False, "failed": False, "reason": "none", "model": ""}
    model = _text(getattr(run, "model", "")) or "未知模型"
    state = _text(getattr(run, "status", ""))
    if state == "error":
        err = _text(getattr(run, "error", ""))[:160] or "未知错误"
        return {
            "ok": False, "failed": True, "reason": "error", "model": model,
            "error": err, "note": f"执行者 Agent 回报失败（{model}）：{err}",
        }
    res = run.result if isinstance(getattr(run, "result", None), dict) else {}
    fields = {
        "report": _text(res.get("report")), "lesson": _text(res.get("lesson")),
        "next_step": _text(res.get("next_step")), "implementation_summary": _text(res.get("implementation_summary")),
    }
    if not any(fields.values()):
        return {"ok": False, "failed": True, "reason": "empty", "model": model,
                "note": f"执行者 Agent 回报失败（{model}）：模型未返回有效内容"}
    joined = " ".join(fields.values())
    low = joined.lower()
    error_markers = (
        "回报失败", "请求超时", "timed out", "timeout", "connection error", "connection refused",
        "http 5", "http 4", "rate limit", "llm_incidents", "incident_",
    )
    if _text(res.get("kind")) == "error" or any(m in low for m in error_markers):
        return {"ok": False, "failed": True, "reason": "errorlike", "model": model,
                "note": f"执行者 Agent 回报失败（{model}）：返回内容像错误信息（{joined[:80]}）"}
    return {"ok": True, "failed": False, "reason": "", "model": model, "fields": fields}


def lesson_from_report(report: dict | None) -> str:
    if not isinstance(report, dict):
        return ""
    return _text(report.get("lesson"))


def is_polluted_lesson(content: str) -> bool:
    """旧数据中把 Agent 调用失败信息写成了知识库正文：这类条目不能当作实验经验展示。"""
    text = _text(content)
    if not text:
        return True
    if text.startswith("执行者 Agent 回报失败"):
        return True
    low = text.lower()
    markers = (
        "请求超时", "timed out", "the read operation timed out", "llm_incidents", "incident_",
        "connection error", "connection refused", "回报失败",
    )
    return any(m in low or m in text for m in markers)


def knowledge_info(db, exp, goal) -> dict:
    """查知识库条目并区分可用经验 / 内容失效 / 未记录。"""
    entry = None
    if db is not None and exp.id:
        try:
            from sqlalchemy import select            from app.models import KnowledgeEntry

            entry = db.scalars(
                select(KnowledgeEntry).where(KnowledgeEntry.experiment_id == exp.id).order_by(KnowledgeEntry.id.desc())
            ).first()
        except Exception:  # noqa: BLE001 查询失败按未记录处理
            entry = None
    if entry is None:
        if db is not None and getattr(exp, "group_serial", None) is not None:
            try:
                from sqlalchemy import select                from app.models import KnowledgeEntry

                other = db.scalars(
                    select(KnowledgeEntry).where(
                        KnowledgeEntry.goal_id == goal.id,
                        KnowledgeEntry.code == f"K-{goal.id:02d}-{int(exp.group_serial)}",
                    ).order_by(KnowledgeEntry.id.desc())
                ).first()
            except Exception:  # noqa: BLE001
                other = None
            if other is not None:
                polluted = is_polluted_lesson(other.content)
                return {
                    "entry": other, "valid": not polluted, "code": other.code, "kind": other.kind or "",
                    "content": "" if polluted else _text(other.content),
                    "credibility": other.credibility or "—（未记录）",
                    "written_at": _fmt_time(other.created_at), "source": "group",
                    "polluted_text": _text(other.content) if polluted else "",
                }
        return {
            "entry": None, "valid": False, "code": f"K-{goal.id:02d}-{exp.serial}", "kind": "",
            "content": "", "credibility": "—（未记录：无知识库条目）", "written_at": "—（未记录）",
            "source": "none", "polluted_text": "",
        }
    content = _text(entry.content)
    polluted = is_polluted_lesson(content)
    kind = _text(entry.kind) or ("未知" if polluted else "")
    return {
        "entry": entry, "valid": not polluted, "code": entry.code or f"K-{goal.id:02d}-{exp.serial}",
        "kind": kind, "content": "" if polluted else content,
        "credibility": entry.credibility or "—（未记录）",
        "written_at": _fmt_time(entry.created_at),
        "polluted_text": content if polluted else "", "source": "entry",
    }


def checkpoint_info(db, exp) -> dict:
    """Checkpoint 产物信息（真实 / 模拟均从 Checkpoint 表读取，不编造）。"""
    rows = []
    if db is not None and exp.id:
        try:
            from sqlalchemy import select
            from app.models import Checkpoint

            rows = list(db.scalars(select(Checkpoint).where(Checkpoint.experiment_id == exp.id)).all())
        except Exception:  # noqa: BLE001 查询失败按未记录处理
            rows = []
    records = [
        {
            "path": c.path, "size_mb": c.size_mb, "protected": bool(getattr(c, "protected", False)),
            "keep_until": _text(getattr(c, "keep_until", "")) or "",
        }
        for c in rows
    ]
    return checkpoint_rows_out(records)


def design_and_credibility(
    *, exp, names, repeats: int, parent_label: str, parent_vals_text: str, warm_flag: bool,
    direction_label: str, seed: str | None, live: bool, executed_ok: bool, changes: dict | None = None,
    goal_guide: str = "",
) -> dict:
    """实验设计与可信度：对照、改动、数据版本、seed、重复实验与可信度等级。"""
    repeat_items = []
    group_serial = getattr(exp, "group_serial", None)
    if group_serial is not None and repeats > 1:
        idx = int(getattr(exp, "repeat_index", 0) or 0) + 1
        repeat_items.append(f"重复实验组 #{int(group_serial)}：组内第 {idx}/{repeats} 次（组内中位数判定）")
    if repeats <= 1:
        repeat_items.append("单次实验（未做重复验证）")
    design_rows = [
        ["对照组 / 基线", f"{parent_label}（{parent_vals_text}）"],
        ["控制变量 / 改动范围", f"本轮方向「{direction_label}」；"
         + (f"依据工具调用记录改动 {len(changes.get('files') or [])} 个文件（见变更审阅）"
            if changes and changes.get("available") else "真实改动见第四节 / 变更审阅")],
        ["保持不变项", goal_guide or "除变更审阅列出的文件外，训练工程其余配置与上游版本一致"],
        ["数据版本", f"D{exp.dataset.get('ver', 1)} 快照" if isinstance(exp.dataset, dict) and exp.dataset else "—（未记录）"],
        ["随机种子", seed or "—（未记录）"],
        ["重复次数", f"目标设置重复 {repeats} 次" if repeats > 1 else "1 次（单次实验）"],
        ["可信度等级", _credibility_label(repeats, exp.result, executed_ok)],
    ]
    items = list(repeat_items)
    if warm_flag and parent_label.startswith("EXP-"):
        items.append(f"继承方式：Recipe + Checkpoint（来源 {parent_label}）")
    if live:
        items.append("实验正在运行，结束后再按真实指标判定可信度与结论。")
    elif repeats <= 1 and executed_ok:
        items.append("结论仅来自本次单次实验；如需确认稳健性，建议同配置复跑并在重复实验中复验。")
    elif not executed_ok:
        items.append("实验未产生有效指标，无法评估改动效果。")
    else:
        items.append("重复组按组内中位数判定，单次结果不直接替换最佳。")
    if changes and changes.get("available"):
        items.append(f"变量控制：依据工具调用记录共改动 {len(changes.get('files') or [])} 个文件（详见变更审阅）。")
    return {
        "title": "实验设计与变量控制（可信度）",
        "rows": design_rows,
        "items": items,
        "credibility": _credibility_label(repeats, exp.result, executed_ok),
    }


def _credibility_label(repeats: int, result: str, executed_ok: bool) -> str:
    if not executed_ok:
        return "低（实验未产生有效指标）"
    if repeats and repeats > 1:
        return f"中（{repeats} 次重复，组内中位数）"
    if result == "刷新最佳":
        return "中（单次实验，待复验）"
    return "中（单次实验）"


def classify_failure(exp, stage_hint: str = "") -> dict:
    """失败 / 异常根因：只按退出码、远端状态、note 与日志尾部归纳；无证据时明确注明。"""
    note = _text(exp.note)
    log_text = _text(exp.remote_log)
    tail = "\n".join([ln for ln in log_text.splitlines() if ln.strip()][-8:])
    low = (note + "\n" + tail).lower()
    if getattr(exp, "state", "") == "running":
        category, root = "运行中（未结束）", "实验仍在运行，尚无失败根因。"
    elif getattr(exp, "remote_exit", None) is not None and exp.remote_exit != 0:
        if any(k in low for k in ("memory", "oom", "out of memory", "cuda", "显存")):
            category, root = "资源", "进程异常退出，日志/说明中出现内存或 CUDA 相关错误线索"
        elif any(k in low for k in ("timeout", "timed out", "超时")):
            category, root = "超时", "进程退出或超时，日志中出现超时线索"
        elif any(k in low for k in ("no such file", "not found", "missing", "找不到", "不存在")):
            category, root = "数据 / 文件", "进程异常退出，日志/说明中出现文件或路径缺失线索"
        elif "traceback" in low or "error" in low or "exception" in low:
            category, root = "代码 / 运行时", "进程异常退出，日志中出现异常或错误堆栈"
        else:
            category, root = "未知（证据不足）", f"进程异常退出（退出码 {exp.remote_exit}），日志中未见明确根因线索"
    elif getattr(exp, "remote_exit", None) == 0 and getattr(exp, "metrics", None) is None:
        category, root = "评估 / 指标", "训练进程正常结束但未采集到有效指标（可能缺少评估输出或指标脚本无输出）"
    elif getattr(exp, "state", "") == "interrupted":
        category, root = "人工终止", "实验被用户终止，结果不完整"
    else:
        category, root = "未知 / 未记录", "缺少失败退出码与错误日志，无法判定根因"
    stage = stage_hint or (
        "训练中" if getattr(exp, "state", "") == "running" else
        "训练结束" if getattr(exp, "remote_exit", None) is not None else "进程中断 / 异常退出"
    )
    evidence = "；".join([p for p in [
        f"退出码 {exp.remote_exit}" if getattr(exp, "remote_exit", None) is not None else "",
        f"远端状态 {exp.remote_status}" if getattr(exp, "remote_status", None) else "",
        f"说明：{note[:200]}" if note else "",
        f"日志尾部：{tail.splitlines()[-1][:160]}" if tail.splitlines() else "",
    ] if p]) or "—（未记录）"
    return {
        "title": "失败 / 异常根因",
        "category": category, "root": root, "evidence": evidence, "stage": stage,
        "rows": [
            ["失败阶段", stage], ["根因分类", category], ["直接原因", root],
            ["证据（退出码 / 日志 / 说明）", evidence],
            ["修复 / 重试条件", "问题修复或参数调整后由协调者重新派发；未修复前不重复同一配置。"],
        ],
    }


def decision_and_next(*, exp, live: bool, result: str, downstream: list, agent_next_step: str = "") -> dict:
    """第七章增强：是否采纳、下一步行动、需复验项与后续实验。"""
    if live:
        return {
            "adopt": "进行中（待结束后复核）", "next_actions": ["等待执行者回报与指标采集后由协调者复核。"],
            "verify": ["实验结束后需复核指标与目标条件。"], "items": ["后续动作待协调者派发。"],
        }
    if result == "刷新最佳":
        adopt = "已采纳：已更新当前最佳（top），后续派发以本实验为父本"
    elif result == "持平":
        adopt = "等价方案：保留记录，不替换当前最佳"
    elif result in ("失败", "中断"):
        adopt = "未采纳：不更新当前最佳（失败/中断记录保留）"
    else:
        adopt = "未采纳：未超过当时最佳，保留为负向 / 边界证据"
    actions = []
    if result == "刷新最佳":
        actions.append(f"将当前最佳基线上移到 EXP-{exp.serial}；后续派发的实验默认以它为父本（除非协调者指定其他来源）。")
    elif result in ("失败", "中断"):
        actions.append("不更新最佳；协调者复核失败现场后决定修复重试或派发替代实验。")
    else:
        actions.append("不更新最佳；协调者将此配置标记为低优先级，避免重复同一组合，考虑与其他已验证方向组合或调整改动强度。")
    verify = ["当前为单次实验，结果需在后续实验或重复组中复验（推荐同配置复跑 ≥2 次并比较方差）。"]
    if result != "刷新最佳":
        verify.append("若结论与假设预期不符，需检查数据版本、seed 与训练日志是否一致后再下负面结论。")
    if agent_next_step:
        actions.append(f"执行者 Agent 下一步建议：{agent_next_step}")
    items = []
    if downstream:
        items.append(f"已有 {len(downstream)} 个后续实验直接继承或引用了本实验。")
    else:
        items.append("暂无后续实验引用本实验（实验刚完成或结果未被采纳）。")
    return {"adopt": adopt, "next_actions": actions, "verify": verify, "items": items}


def quick_summary(
    *, live: bool, result: str, direction_label: str, metrics_text: str, best_text: str,
    credibility: str, next_step: str, agent_failed_note: str = "", metrics_improved: bool | None = None,
) -> dict:
    """顶部结论速览（非编号章节）：一两句话 + 关键事实。"""
    if live:
        return {
            "title": "结论速览",
            "one_line": f"实验正在执行（{direction_label}），结束后由执行者回报与协调者复核。",
            "cards": [
                ["判定", "进行中"],
                ["假设是否被支持", "待实验结束后判定"],
                ["关键指标 vs 来源", "实验运行中，尚无最终指标"],
                ["是否进入当前最佳", "—（运行中）"],
                ["可信度 / 是否需复验", "进行中"],
                ["下一步建议", next_step or "等待实验结束后复核"],
            ],
        }
    verdict = result or "未知"
    if verdict == "刷新最佳":
        hyp_msg = "假设被支持（刷新当前最佳）" if metrics_improved is not False else "结果刷新最佳，但与主指标方向不一致，需复核"
    elif verdict in ("未超越", "持平", "未超越（中位）"):
        hyp_msg = "假设未获支持（未超过当时最佳）"
    elif verdict in ("失败", "中断"):
        hyp_msg = "假设无法判定（执行失败 / 中断）"
    else:
        hyp_msg = f"结果：{verdict}"
    one_line = (
        f"方向「{direction_label}」本次结果：{verdict}；关键指标 {metrics_text or '—（未记录）'}；"
        f"{best_text or '—（未记录）'}。"
    )
    if agent_failed_note:
        one_line += f"（{agent_failed_note}）"
    return {
        "title": "结论速览",
        "one_line": one_line,
        "cards": [
            ["判定", verdict],
            ["假设是否被支持", hyp_msg],
            ["关键指标 vs 来源", metrics_text or "—（未记录）"],
            ["是否进入当前最佳", best_text or "—（未记录）"],
            ["可信度 / 是否需复验", credibility or "—（未记录）"],
            ["下一步建议", next_step or "—（未记录）"],
        ],
    }

def checkpoint_rows_out(records: list[dict]) -> dict:
    """把 checkpoint 清单（dict: path/size_mb/protected/keep_until）渲染成报告「产物与评估」行。

    同时被实时读取（checkpoint_info，来自 Checkpoint 表）与完成时刻固化快照（exp.report_frozen["checkpoints"]）
    共用，保证两条路径输出口径一致。"""
    if not records:
        return {
            "recorded": False, "count": 0, "protected": 0, "paths": [],
            "rows": [
                ["Checkpoint / 模型产物", "—（未记录：本次未生成或未登记 best.pt）"],
                ["Checkpoint 评估", "—（未记录：无 checkpoint 评估结果）"],
            ],
        }
    paths = [_text(c.get("path")) for c in records if _text(c.get("path"))]
    sizes = [
        f"{float(c['size_mb']):.1f} MB" if c.get("size_mb") is not None else "—"
        for c in records
    ]
    protected = sum(1 for c in records if c.get("protected"))
    keep_label = _text(records[0].get("keep_until")) or ""
    rows_out = [
        ["采用的 checkpoint", "；".join(paths) or "—（未记录）"],
        ["checkpoint 大小 / 保护", ("；".join(sizes) or "—") + " · " + ("已保护" if protected else "未保护")
         + (f" · 保留期 {keep_label}" if keep_label else "")],
        ["评估测试集", "实验登记的测试集；checkpoint 评估结果见按测试集指标表（未采集时为「—」）"],
        ["checkpoint 选择依据", "优先采用训练脚本保存的 best.pt；平台按远端 best.pt 实际存在登记"],
    ]
    return {"recorded": True, "count": len(records), "protected": protected, "paths": paths, "rows": rows_out}
