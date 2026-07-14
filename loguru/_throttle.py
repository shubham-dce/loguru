"""Rate-limiting of repeated log messages via per-key exponential backoff.

A noisy call site that logs the same message in a tight loop can flood a sink.
The :class:`Throttle` collapses such bursts by letting fewer and fewer of the
repeats through as they keep coming: the 1st, 2nd, 4th, 8th, ... occurrence is
emitted while everything in between is dropped. This keeps a record that the
event is still happening without emitting every single occurrence.
"""

import time


class Throttle:
    """Decide which repeated occurrences of a message are allowed through.

    Each distinct key is rate-limited independently. For a given key the number
    of occurrences required before the next emit doubles every time an emit is
    allowed, so the allowed occurrences follow the sequence 1, 2, 4, 8, 16, ...
    (exponential backoff). This means a message that keeps repeating is logged
    ever more sparsely instead of on every call.

    Optionally, a ``min_interval`` acts as a safety valve: even if the
    occurrence count has not yet reached the next backoff threshold, an emit is
    allowed once enough wall-clock time has elapsed since the last one. This
    guarantees a still-active event is surfaced at least every ``min_interval``
    seconds rather than potentially going quiet for a very long time.

    Parameters
    ----------
    min_interval : float, optional
        Maximum number of seconds to stay silent between emits for a key. If
        ``None``, only the exponential backoff on occurrence count applies.
    """

    def __init__(self, min_interval=None):
        self._min_interval = min_interval

        # Per-key state: key -> {"count", "next_at", "last_emit"}.
        # "count" is the total occurrences seen, "next_at" is the occurrence
        # number at which the next emit is due, and "last_emit" is the monotonic
        # timestamp of the previous allowed emit.
        self._state = {}

    def allow(self, key):
        """Return whether the current occurrence of ``key`` should be emitted.

        Must be called exactly once per occurrence, as it advances the internal
        counter as a side effect.

        Parameters
        ----------
        key : hashable
            Identity of the message (see :func:`loguru._record_key.get_record_key`).

        Returns
        -------
        bool
            ``True`` if this occurrence should be emitted, ``False`` if it should
            be suppressed.
        """
        now = time.monotonic()

        # The first time a key is seen it is due immediately ("next_at" == 1).
        if key not in self._state:
            self._state[key] = {"count": 0, "next_at": 1, "last_emit": now}

        entry = self._state[key]
        entry["count"] += 1

        # Emit if this occurrence reaches the next exponential threshold.
        occurrence_hit = entry["count"] >= entry["next_at"]

        # Or emit if min_interval seconds have passed since the last allowed emit.
        time_elapsed = self._min_interval is not None and (
            now - entry["last_emit"] >= self._min_interval
        )

        if occurrence_hit or time_elapsed:
            # Double the threshold so the next emit requires twice as many
            # occurrences, and record when this emit happened.
            entry["next_at"] = entry["next_at"] * 2
            entry["last_emit"] = now
            return True

        return False
