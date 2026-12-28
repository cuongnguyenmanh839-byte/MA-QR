import json
import queue
import threading
from typing import Any, Dict, Generator, List


class EventBus:
    """
    Hàng đợi Pub/Sub nhẹ dùng cho Server-Sent Events (SSE),
    giúp đồng bộ thời gian thực giữa Màn hình điểm danh rời (/kiosk)
    và Giao diện quản trị chính (/).
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._subscribers: List[queue.Queue] = []

    def publish(self, event_type: str, payload: Dict[str, Any]) -> None:
        message = json.dumps({"type": event_type, "data": payload}, ensure_ascii=False)
        with self._lock:
            dead = []
            for q in self._subscribers:
                try:
                    q.put_nowait(message)
                except queue.Full:
                    dead.append(q)
            for q in dead:
                if q in self._subscribers:
                    self._subscribers.remove(q)

    def stream(self) -> Generator[str, None, None]:
        q: queue.Queue = queue.Queue(maxsize=50)
        with self._lock:
            self._subscribers.append(q)
        try:
            yield "event: connected\ndata: {\"ok\": true}\n\n"
            while True:
                try:
                    msg = q.get(timeout=20)
                    yield f"event: message\ndata: {msg}\n\n"
                except queue.Empty:
                    yield ": heartbeat\n\n"
        finally:
            with self._lock:
                if q in self._subscribers:
                    self._subscribers.remove(q)
