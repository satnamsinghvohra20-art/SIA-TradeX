"""Bounded best-effort notification dispatcher, separate from paper decisions."""
import logging
from queue import Queue, Full, Empty
from threading import Event, Lock, Thread


class NotificationDispatcher:
    def __init__(self, capacity=128):
        if capacity < 1:
            raise ValueError("Notification capacity must be positive")
        self._queue = Queue(maxsize=capacity)
        self._lock = Lock()
        self._closing = Event()
        self._worker = None
        self._submitted = self._completed = self._errors = self._dropped = 0

    def submit(self, callback, *args, **kwargs):
        """Never wait for network delivery or for queue space."""
        with self._lock:
            if self._closing.is_set():
                self._dropped += 1
                return False
            if self._worker is None:
                worker = Thread(target=self._run, name="paper_notifications", daemon=True)
                try:
                    worker.start()
                except RuntimeError:
                    self._dropped += 1
                    logging.getLogger(__name__).warning("Notification worker could not start; alert dropped")
                    return False
                self._worker = worker
            try:
                self._queue.put_nowait((callback, args, kwargs))
            except Full:
                self._dropped += 1
                logging.getLogger(__name__).warning("Notification queue full; alert dropped")
                return False
            self._submitted += 1
            return True

    def _run(self):
        while not self._closing.is_set() or not self._queue.empty():
            try:
                callback, args, kwargs = self._queue.get(timeout=.05)
            except Empty:
                continue
            try:
                callback(*args, **kwargs)
                with self._lock:
                    self._completed += 1
            except Exception as exc:
                with self._lock:
                    self._errors += 1
                # Do not log API credentials potentially embedded in exceptions.
                logging.getLogger(__name__).warning("Notification callback failed: %s", type(exc).__name__)
            finally:
                self._queue.task_done()

    def snapshot(self):
        with self._lock:
            return {"submitted": self._submitted, "completed_callbacks": self._completed,
                    "callback_errors": self._errors, "dropped": self._dropped,
                    "queued": self._queue.qsize()}

    def close(self, timeout=1.0):
        """Try to drain pending work, but never block engine shutdown indefinitely."""
        with self._lock:
            self._closing.set()
            worker = self._worker
        if worker:
            worker.join(timeout)
