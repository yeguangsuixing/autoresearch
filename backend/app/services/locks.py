import functools
import threading

# Serialises goal mutations (interventions, lifecycle transitions) with the background tick.
# The app runs a single process; the lock keeps tick transactions from interleaving with
# user actions such as "halt all" and committing stale snapshots afterwards.
goal_lock = threading.RLock()


def with_goal_lock(fn):
    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        with goal_lock:
            return fn(*args, **kwargs)

    return wrapper
