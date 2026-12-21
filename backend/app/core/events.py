import asyncio
from collections import defaultdict


class EventBus:
    def __init__(self) -> None:
        self._subs: dict[int, list[tuple[asyncio.AbstractEventLoop, asyncio.Queue]]] = defaultdict(list)

    def subscribe(self, firm_id: int) -> asyncio.Queue:
        loop = asyncio.get_running_loop()
        q: asyncio.Queue = asyncio.Queue()
        self._subs[firm_id].append((loop, q))
        return q

    def unsubscribe(self, firm_id: int, q: asyncio.Queue) -> None:
        self._subs[firm_id] = [(lp, qq) for lp, qq in self._subs.get(firm_id, []) if qq is not q]

    def publish(self, firm_id: int, event: dict) -> None:
        for loop, q in list(self._subs.get(firm_id, [])):
            try:
                loop.call_soon_threadsafe(q.put_nowait, event)
            except RuntimeError:
                pass

    def subscriber_count(self, firm_id: int) -> int:
        return len(self._subs.get(firm_id, []))


bus = EventBus()
