"""目标控制操作（暂停 / 恢复 / 终止）的异步调度与过渡状态。

HTTP 请求只做只读校验并登记待执行动作后立即返回（前端看到「暂停中 / 恢复中 / 终止中」）；
真正的写库与（恢复时的）模型派发在后台线程池中排队，等全局目标锁释放后再执行，
避免模型调用占用目标锁 / SQLite 写事务时阻塞接口响应。
"""

import logging
import threading
from concurrent.futures import ThreadPoolExecutor

log = logging.getLogger("orbit")

_pending: dict[int, str] = {}
_lock = threading.Lock()
_executor = ThreadPoolExecutor(max_workers=4, thread_name_prefix="goal-control")

ACTION_LABELS = {"pause": "暂停", "terminate": "终止", "resume": "恢复"}

# 过渡状态：待执行动作 + 当前数据库状态 → 展示状态
_TRANSITIONS = {
    "pause": (("研究中",), "暂停中"),
    "terminate": (("待开始", "研究中", "已暂停", "干预中", "达标收尾"), "终止中"),
    "resume": (("已暂停", "干预中", "研究中"), "恢复中"),
}


def pending_action(goal_id: int) -> str | None:
    with _lock:
        return _pending.get(goal_id)


def set_pending(goal_id: int, action: str) -> None:
    with _lock:
        _pending[goal_id] = action


def clear_pending(goal_id: int, action: str | None = None) -> None:
    with _lock:
        if action is None or _pending.get(goal_id) == action:
            _pending.pop(goal_id, None)


def apply_pending(state: str, action: str | None) -> str:
    if not action:
        return state
    states, label = _TRANSITIONS.get(action, ((), state))
    return label if state in states else state


def effective_state(goal_id: int, state: str) -> str:
    return apply_pending(state, pending_action(goal_id))


def schedule(runtime, fn, *args, **kwargs):
    """在后台执行目标控制任务；没有运行时（直接调用服务层）时同步执行。"""
    if runtime is None or getattr(runtime, "session_factory", None) is None:
        fn(*args, **kwargs)
        return None

    def run():
        try:
            fn(*args, **kwargs)
        except Exception:  # noqa: BLE001
            log.exception("goal control task failed")

    return _executor.submit(run)
