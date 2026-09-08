"""Reminder polling policy and per-runtime check ownership (stdlib only).

Start and end are notification targets, with no advance window and at most five
minutes of catch-up after sleep or polling delays. The separate campus deadline
guard intentionally warns before a deadline. No reminder data is migrated here.
"""

from contextlib import contextmanager
from datetime import datetime, timezone
import errno
import os
from pathlib import Path


LATE_WINDOW_MINUTES = 5


def timing_status(target: datetime, now: datetime) -> str:
    """Return pending, due or missed using elapsed time, including DST changes."""
    elapsed = now.timestamp() - target.timestamp()
    if elapsed < 0:
        return "pending"
    if elapsed <= LATE_WINDOW_MINUTES * 60:
        return "due"
    return "missed"


def notification_key(reminder_id, phase: str, target: datetime) -> str:
    """Bind acceptance to a target instant, not a reusable numeric list ID."""
    return f"{reminder_id}:{phase}:{target.astimezone(timezone.utc).isoformat()}"


def notification_accepted(state: dict, reminder_id, phase: str, target: datetime) -> bool:
    if notification_key(reminder_id, phase, target) in state:
        return True
    legacy = f"{reminder_id}:{phase}"
    if legacy not in state:
        return False
    # Old records contain only the acceptance time. Honor records compatible
    # with the old 30-minute advance/current catch-up windows, without applying
    # clearly unrelated old IDs to new dates. Unparseable evidence fails closed.
    try:
        accepted = datetime.fromisoformat(state[legacy])
        if accepted.tzinfo is None:
            accepted = accepted.replace(tzinfo=target.tzinfo)
        elapsed = accepted.timestamp() - target.timestamp()
    except (ValueError, TypeError):
        return True
    return -30 * 60 <= elapsed <= LATE_WINDOW_MINUTES * 60


@contextmanager
def reminder_check_lock(state_path: Path):
    """Yield ownership without waiting; errors other than contention propagate.

    Lock a persistent sibling, not the JSON inode replaced by atomic writes.
    Never unlink it: doing so could allow simultaneous owners on different inodes.
    OS locks release on process exit, including crashes, without stale-lock TTLs.
    """
    lock_path = state_path.with_name(state_path.name + ".lock")
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    with lock_path.open("a+b") as handle:
        if os.name == "nt":
            import msvcrt

            if handle.tell() == 0:
                handle.write(b"\0")
                handle.flush()
            handle.seek(0)
            acquire = lambda: msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            release = lambda: msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl

            acquire = lambda: fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            release = lambda: fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
        try:
            acquire()
        except OSError as error:
            if error.errno not in (errno.EACCES, errno.EAGAIN, errno.EDEADLK):
                raise
            yield False
            return
        try:
            yield True
        finally:
            release()
