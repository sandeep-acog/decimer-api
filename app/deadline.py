"""Wall-clock budget for a unit of work."""
import time

from .errors import DeadlineExceeded


class Deadline:
    def __init__(self, seconds: float):
        self.expires_at = time.monotonic() + max(seconds, 0.0)

    def remaining(self) -> float:
        return self.expires_at - time.monotonic()

    def expired(self) -> bool:
        return self.remaining() <= 0

    def check(self, what: str) -> None:
        if self.expired():
            raise DeadlineExceeded(what)

    def child(self, seconds: float) -> "Deadline":
        """A nested budget that can never outlive this one."""
        return Deadline(min(seconds, max(self.remaining(), 0.0)))
