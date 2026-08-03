"""One document through the models at a time.

The models sit at ~3 GB resident and each in-flight page adds hundreds of MB, so
concurrent documents buy swap thrashing rather than throughput. Every entry point
goes through this slot, including the synchronous endpoint.
"""
import threading
from contextlib import contextmanager

from .errors import ServiceBusy

_slot = threading.Semaphore(1)
_busy = False


@contextmanager
def inference_slot(wait_s: float | None = 0.0):
    """wait_s of 0 fails fast with 429; None waits indefinitely."""
    global _busy

    if wait_s is None:
        acquired = _slot.acquire()
    elif wait_s > 0:
        acquired = _slot.acquire(timeout=wait_s)
    else:
        acquired = _slot.acquire(blocking=False)

    if not acquired:
        raise ServiceBusy("another document is being processed; retry shortly")

    _busy = True
    try:
        yield
    finally:
        _busy = False
        _slot.release()


def busy() -> bool:
    return _busy
