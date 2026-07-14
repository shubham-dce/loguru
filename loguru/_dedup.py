"""Deduplication of consecutive repeated log messages.

Where :mod:`loguru._throttle` thins out a burst of repeats as they happen, the
:class:`Deduplicator` takes the opposite approach: it emits the first
occurrence immediately, then stays silent while identical messages keep coming,
and finally emits a single summary line (``"... (repeated N times)."``) once the
message has been quiet for ``flush_delay`` seconds. This turns a flood of
identical lines into two lines: the original plus a trailing count.

The "quiet period" is tracked with a per-key timer. A pluggable scheduler is
used so the timer machinery can be swapped out in tests (see ``scheduler`` and
``cancel`` below).
"""

import threading


def _default_scheduler(delay, callback, args):
    """Schedule ``callback(*args)`` to run after ``delay`` seconds.

    Uses a daemon :class:`threading.Timer` so a pending flush never keeps the
    interpreter alive at shutdown. Returns the timer handle, which is passed
    back to :func:`_default_cancel` to abort the flush if a new repeat arrives
    first.
    """
    timer = threading.Timer(delay, callback, args)
    timer.daemon = True
    timer.start()
    return timer


def _default_cancel(handle):
    """Cancel a pending flush previously scheduled by :func:`_default_scheduler`."""
    handle.cancel()


class Deduplicator:
    """Collapse consecutive repeats of a message into a single summary line.

    For each distinct key the deduplicator keeps a repeat count and a pending
    "flush" timer. The first occurrence is passed through immediately and starts
    the timer. Every subsequent repeat increments the count and resets the timer,
    so the flush only fires after ``flush_delay`` seconds without any new repeat.
    When it fires, a summary is emitted (via ``emit_summary``) reporting how many
    times the message repeated, and the key's state is discarded so the next
    occurrence starts a fresh cycle.

    All state is guarded by a lock because the flush runs on a separate
    (timer) thread.

    Parameters
    ----------
    emit_summary : callable
        Called as ``emit_summary(key, count)`` when a key's quiet period elapses
        and at least one repeat was suppressed. ``count`` is the number of
        suppressed repeats (i.e. occurrences after the first).
    flush_delay : float, optional
        Seconds of silence after which a key's summary is emitted. Defaults to
        ``1.0``.
    scheduler : callable, optional
        Used to schedule a flush; called as ``scheduler(delay, callback, args)``
        and must return a handle. Defaults to a daemon :class:`threading.Timer`.
        Overridable to make flushing deterministic in tests.
    cancel : callable, optional
        Used to cancel a pending flush; called as ``cancel(handle)`` with a
        handle previously returned by ``scheduler``.
    """

    def __init__(self, emit_summary, flush_delay=1.0, scheduler=None, cancel=None):
        self._emit_summary = emit_summary
        self._flush_delay = flush_delay

        self._scheduler = scheduler or _default_scheduler
        self._cancel = cancel or _default_cancel

        # Per-key state: key -> {"count", "timer"}. "count" is the number of
        # suppressed repeats and "timer" is the handle of the pending flush.
        self._state = {}

        self._lock = threading.Lock()

    def process(self, key):
        """Register an occurrence of ``key`` and report whether to emit it now.

        Parameters
        ----------
        key : hashable
            Identity of the message (see :func:`loguru._record_key.get_record_key`).

        Returns
        -------
        bool
            ``True`` for the first occurrence of a cycle (which should be emitted
            immediately), ``False`` for a repeat (which is suppressed and counted;
            it will be reflected in the eventual summary).
        """
        with self._lock:
            if key not in self._state:
                # First occurrence: let it through and arm the flush timer.
                self._state[key] = {"count": 0, "timer": None}
                self._schedule_flush(key)
                return True

            # Repeat: count it, and restart the timer so the flush is deferred
            # until the message has been quiet for a full flush_delay.
            self._state[key]["count"] += 1
            self._cancel_pending(key)
            self._schedule_flush(key)
            return False

    def _schedule_flush(self, key):
        """Arm (or re-arm) the flush timer for ``key``. Caller must hold the lock."""
        handle = self._scheduler(self._flush_delay, self._flush, (key,))
        self._state[key]["timer"] = handle

    def _cancel_pending(self, key):
        """Cancel the pending flush for ``key`` if any. Caller must hold the lock."""
        handle = self._state[key]["timer"]
        if handle is not None:
            self._cancel(handle)

    def _flush(self, key):
        """Emit the summary for ``key`` and clear its state.

        Runs on the scheduler's thread once ``key`` has been quiet for
        ``flush_delay`` seconds. A summary is only emitted if at least one repeat
        was suppressed; a lone first occurrence needs no "(repeated ...)" line.
        """
        with self._lock:
            entry = self._state.pop(key, None)
        if entry and entry["count"] > 0:
            self._emit_summary(key, entry["count"])

    def _cancel_all(self):
        """Cancel every pending flush and drop all state.

        Called when the handler is stopped so that no summary fires after
        teardown and no daemon timer is left dangling.
        """
        with self._lock:
            for entry in self._state.values():
                if entry["timer"] is not None:
                    self._cancel(entry["timer"])
        self._state.clear()
