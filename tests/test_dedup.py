import multiprocessing
import pytest
from loguru import logger
from loguru._dedup import Deduplicator

class ManualScheduler:
    """Deterministic stand-in for the real timer-based scheduler.

    Instead of firing a flush after a real delay, it stores the pending
    callback keyed by the record key so a test can trigger the flush explicitly
    via ``fire()``. This removes timing from the tests and makes them
    deterministic.
    """

    def __init__(self):
        self.scheduled = {} # key -> pending flush callback

    def schedule(self, delay, callback, args):
        # Record the pending flush; the key doubles as the cancellation handle.
        key = args[0]
        self.scheduled[key] = callback
        return key

    def cancel(self, handle):
        # Drop the pending flush for this handle (a no-op if already fired).
        self.scheduled.pop(handle, None)

    def fire(self, key):
        # Simulate the silence timeout elapsing for this key.
        callback = self.scheduled.pop(key, None)
        if callback:
            callback(key)

def make_dedup():
    # Wire a Deduplicator to the manual scheduler and collect emitted summaries
    # as (key, count) tuples so assertions can inspect what was flushed.
    summaries = []
    scheduler = ManualScheduler()
    dedup = Deduplicator(
        emit_summary=lambda key, count: summaries.append((key, count)),
        scheduler=scheduler.schedule,
        cancel=scheduler.cancel,
    )
    return dedup, scheduler, summaries

def test_single_occurrence_prints_without_summary():
    # A message logged exactly once is emitted immediately (process -> True) and
    # produces no "(repeated ...)" summary when its quiet period elapses.
    dedup, scheduler, summaries = make_dedup()

    assert dedup.process("k") is True # first occurrence
    scheduler.fire("k")                 # simulate silence timeout
    assert summaries == []              # nothing repeated - no summary

def test_repeats_are_suppressed_and_summarized_once_silence_time_elapses():
    # First occurrence passes; the two repeats are suppressed and counted, then
    # summarized as a single "(repeated 2 times)" once silence elapses.
    dedup, scheduler, summaries = make_dedup()

    assert dedup.process("k") is True
    assert dedup.process("k") is False
    assert dedup.process("k") is False

    scheduler.fire("k")
    assert summaries == [("k", 2)]

def test_diff_key_do_not_share_counts():
    # Each key keeps its own count: "a" repeated once summarizes as 1, while "b"
    # seen once produces no summary.
    dedup, scheduler, summaries = make_dedup()

    dedup.process("a")
    dedup.process("b")
    dedup.process("a")

    scheduler.fire("a")
    scheduler.fire("b")

    assert summaries == [("a", 1)]

def test_new_occurrence_after_flush_starts_fresh_cycle():
    # Once a key has been flushed, its state is discarded, so the next
    # occurrence is treated as a brand-new first occurrence.
    dedup, scheduler, summaries = make_dedup()

    dedup.process("k")
    dedup.process("k")
    scheduler.fire("k")

    assert dedup.process("k") is True
    scheduler.fire("k")
    assert summaries == [("k", 1)]

def test_repeat_resets_the_silence_timer():
    # Each repeat cancels the previous pending flush and schedules a new one, so
    # firing leaves a single pending flush that summarizes the one repeat.
    dedup, scheduler, summaries = make_dedup()

    dedup.process("k")
    dedup.process("k")

    scheduler.fire("k")
    assert summaries == [("k", 1)]

def test_cancel_all_stops_pending_flushes():
    # _cancel_all() (used on handler stop) removes pending flushes so no summary
    # fires afterwards.
    dedup, scheduler, summaries = make_dedup()
    dedup.process("k")
    dedup.process("k")
    dedup._cancel_all()
    scheduler.fire("k") # timer was removed, nothing scheduled
    assert summaries == []


def test_dedup_with_enqueue_and_context_raises():
    # dedup relies on in-memory timers/locks that cannot cross process
    # boundaries, so combining it with enqueue + a multiprocessing context is
    # rejected up front.
    ctx = multiprocessing.get_context("spawn")
    with pytest.raises(ValueError, match="dedup.*enqueue"):
        logger.add(lambda msg: None, dedup=1.0, enqueue=True, context=ctx)