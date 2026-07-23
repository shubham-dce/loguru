from unittest.mock import MagicMock
import pytest
import asyncio
import threading

from loguru import logger
from loguru._transaction import Transaction, TransactionError, get_current_transaction

def make_core_with_handler():
    core = MagicMock()
    handler = MagicMock()
    core.handlers = {1 : handler}
    return core, handler

def test_logger_transaction_returns_transaction_bound_to_core():
    txn = logger.transaction()
    assert isinstance(txn, Transaction)
    assert txn._core is logger._core

def test_no_active_transaction_by_default():
    assert get_current_transaction() is None

def test_transaction_is_current_inside_with_block():
    core, _ = make_core_with_handler()
    with Transaction(core) as txn:
        assert get_current_transaction() is txn
    assert get_current_transaction() is None

def test_nested_transaction_parent_child_relationship():
    core, _ = make_core_with_handler()
    with Transaction(core) as outer:
        assert get_current_transaction() is outer
        with Transaction(core) as inner:
            assert get_current_transaction() is inner
        assert get_current_transaction() is outer
    assert get_current_transaction() is None

def test_commit_dispatches_buffered_entries_to_handlers_in_order():
    core, handler = make_core_with_handler()
    with Transaction(core) as txn:
        txn.record(("a", 10, False, False, None))
        txn.record(("b", 20, False, False, None))
    assert handler.emit.call_args_list == [
        (("a", 10, False, False, None),),
        (("b", 20, False, False, None),),
    ]

def test_commit_dispatches_to_every_registered_handler():
    core = MagicMock()
    handler_a = MagicMock()
    handler_b = MagicMock()
    core.handlers = {1: handler_a, 2: handler_b}
    with Transaction(core) as txn:
        txn.record(("record", 10, False, False, None))
    handler_a.emit.assert_called_once_with("record", 10, False, False, None)
    handler_b.emit.assert_called_once_with("record", 10, False, False, None)


def test_rollback_discards_buffer_without_dispatching():
    core, handler = make_core_with_handler()
    with pytest.raises(RuntimeError):
        with Transaction(core) as txn:
            txn.record(("record", 10, False, False, None))
            raise RuntimeError("boom")
    handler.emit.assert_not_called()


def test_explicit_rollback_discards_buffer():
    core, handler = make_core_with_handler()
    with Transaction(core) as txn:
        txn.record(("record", 10, False, False, None))
        txn.rollback()
    handler.emit.assert_not_called()


def test_nested_commit_promotes_to_parent_without_dispatching_early():
    core, handler = make_core_with_handler()
    with Transaction(core) as outer:
        with Transaction(core) as inner:
            inner.record(("record", 10, False, False, None))
            inner.commit()
        # Inner committed, but outer hasn't yet: nothing should be dispatched so far.
        handler.emit.assert_not_called()
    # Outer committed on clean exit: now the promoted entry should be dispatched.
    handler.emit.assert_called_once_with("record", 10, False, False, None)


def test_nested_rollback_only_discards_inner_entries():
    core, handler = make_core_with_handler()
    with Transaction(core) as outer:
        outer.record(("outer_record", 10, False, False, None))
        with Transaction(core) as inner:
            inner.record(("inner_record", 20, False, False, None))
            inner.rollback()
    handler.emit.assert_called_once_with("outer_record", 10, False, False, None)


def test_outer_rollback_discards_everything_including_committed_inner():
    core, handler = make_core_with_handler()
    with Transaction(core) as outer:
        with Transaction(core) as inner:
            inner.record(("inner_record", 20, False, False, None))
            inner.commit()
        outer.rollback()
    handler.emit.assert_not_called()


def test_commit_twice_raises():
    core, _ = make_core_with_handler()
    txn = Transaction(core)
    with txn:
        txn.commit()
        with pytest.raises(TransactionError):
            txn.commit()


def test_rollback_after_commit_raises():
    core, _ = make_core_with_handler()
    txn = Transaction(core)
    with txn:
        txn.commit()
        with pytest.raises(TransactionError):
            txn.rollback()


def test_entering_same_transaction_twice_raises():
    core, _ = make_core_with_handler()
    txn = Transaction(core)
    with txn:
        with pytest.raises(TransactionError):
            txn.__enter__()


def test_is_active_reflects_lifecycle():
    core, _ = make_core_with_handler()
    txn = Transaction(core)
    assert txn.is_active is False
    with txn:
        assert txn.is_active is True
        txn.commit()
        assert txn.is_active is False
    assert txn.is_active is False


def test_empty_transaction_commit_is_a_noop():
    core, handler = make_core_with_handler()
    with Transaction(core):
        pass
    handler.emit.assert_not_called()

def test_transaction_defers_dispatch_until_commit():
    logger.remove()
    received = []
    logger.add(lambda message: received.append(str(message)), format="{message}")

    with logger.transaction():
        logger.info("buffered")
        assert received == []
    
    assert received == ["buffered\n"]

def test_log_calls_outside_transaction_are_unaffected():
    logger.remove()
    received = []
    logger.add(lambda message: received.append(str(message)), format="{message}")

    logger.info("before")
    assert received == ["before\n"]  #dispatched immediately, not a part of transaction

    with logger.transaction():
        logger.info("buffered")
        assert received == ["before\n"]  

    assert received == ["before\n", "buffered\n"]  

    logger.info("after")
    assert received == ["before\n", "buffered\n", "after\n"]

def test_transaction_auto_rollback_on_exception():
    logger.remove()
    received = []
    logger.add(lambda message: received.append(str(message)), format="{message}")

    with pytest.raises(RuntimeError):
        with logger.transaction():
            logger.info("will be discarded")
            raise RuntimeError("boom")

    assert received == []

def test_transaction_explicit_rollback_with_real_logger():
    logger.remove()
    received = []
    logger.add(lambda message: received.append(str(message)), format="{message}")

    with logger.transaction() as txn:
        logger.info("will be discarded")
        txn.rollback()

    assert received == []

def test_nested_transactions_with_real_logger():
    logger.remove()
    received = []
    logger.add(lambda message: received.append(str(message)), format="{message}")

    with logger.transaction():
        logger.info("outer-1")
        with logger.transaction() as inner:
            logger.info("inner-kept")
            inner.commit()
        with logger.transaction() as inner2:
            logger.info("inner-discarded")
            inner2.rollback()
        logger.info("outer-2")

    assert received == ["outer-1\n", "inner-kept\n", "outer-2\n"]

def test_transaction_dispatches_to_all_handlers():
    logger.remove()
    received_a, received_b = [], []
    logger.add(lambda message: received_a.append(str(message)), format="{message}")
    logger.add(lambda message: received_b.append(str(message)), format="{message}")

    with logger.transaction():
        logger.info("hello")

    assert received_a == ["hello\n"]
    assert received_b == ["hello\n"]

def test_transaction_respects_per_handler_level_filtering():
    logger.remove()
    received = []
    logger.add(
        lambda message: received.append(str(message)), format="{level} {message}", level="WARNING"
    )

    with logger.transaction():
        logger.info("suppressed")
        logger.warning("kept")

    assert received == ["WARNING kept\n"]

def test_transaction_preserves_bound_context():
    logger.remove()
    received = []
    logger.add(lambda message: received.append(str(message)), format="{message} {extra[request_id]}")

    with logger.transaction():
        logger.bind(request_id=42).info("processing")

    assert received == ["processing 42\n"]

def test_transaction_with_no_handlers_buffers_nothing():
    logger.remove() 

    with logger.transaction():
        logger.info("into the void")
    # No error: _log()'s existing "if not core.handlers: return" guard fires 

    received = []
    logger.add(lambda message: received.append(str(message)), format="{message}")
    logger.info("after")

    assert received == ["after\n"]

def test_transaction_uses_handlers_active_at_commit_time():
    logger.remove()
    received = []

    with logger.transaction():
        logger.info("buffered before handler added")
        logger.add(lambda message: received.append(str(message)), format="{message}")
        logger.info("buffered after handler added")

    # first call gets dropped as no handler active at that moment and the guard `if not core.handlers` returns from the _logger, while second message has an handler registered before commit runs and hence that should be expected in received
    assert received == [
        "buffered after handler added\n",
    ]

def test_three_level_nesting_all_commit_flushes_in_order():
    logger.remove()
    received = []
    logger.add(lambda message: received.append(str(message)), format="{message}")

    with logger.transaction():
        logger.info("outer")
        with logger.transaction():
            logger.info("middle")
            with logger.transaction():
                logger.info("inner")

    assert received == ["outer\n", "middle\n", "inner\n"]

def test_middle_rollback_discards_middle_and_committed_inner():
    logger.remove()
    received = []
    logger.add(lambda message: received.append(str(message)), format="{message}")

    with logger.transaction():
        logger.info("outer-kept")
        with logger.transaction() as middle:
            logger.info("middle-discarded")
            with logger.transaction() as inner:
                logger.info("inner-discarded")
                inner.commit()  # Promotes into middle's buffer.
            middle.rollback()  # Discards middle's buffer, including the promoted inner entry.

    # Only the outer transaction's own entry survives.
    assert received == ["outer-kept\n"]

def test_sibling_nested_transactions_preserve_order_with_outer_entries():
    logger.remove()
    received = []
    logger.add(lambda message: received.append(str(message)), format="{message}")

    with logger.transaction():
        logger.info("outer-1")
        with logger.transaction() as a:
            logger.info("a")
            a.commit()
        logger.info("outer-2")
        with logger.transaction() as b:
            logger.info("b")
            b.rollback()
        logger.info("outer-3")

    assert received == ["outer-1\n", "a\n", "outer-2\n", "outer-3\n"]

def test_manual_commit_mid_block_stops_further_buffering_into_it():
    logger.remove()
    received = []
    logger.add(lambda message: received.append(str(message)), format="{message}")

    with logger.transaction() as txn:
        logger.info("before commit")
        txn.commit()
        logger.info("after commit") # dispatched immediately as no transaction exist

    assert received == ["before commit\n", "after commit\n"]

def test_manual_rollback_mid_block_stops_further_buffering_into_it():
    logger.remove()
    received = []
    logger.add(lambda message: received.append(str(message)), format="{message}")

    with logger.transaction() as txn:
        logger.info("before rollback")
        txn.rollback()
        logger.info("after rollback")  # Dispatches immediately; not swallowed by the rolled-back buffer.

    assert received == ["after rollback\n"]

def test_new_transaction_after_manual_commit_does_not_inherit_resolved_parent():
    logger.remove()
    received = []
    logger.add(lambda message: received.append(str(message)), format="{message}")

    with logger.transaction() as outer:
        logger.info("outer-entry")
        outer.commit()
        # Opened after outer resolved: must not be parented to the now-resolved outer,
        # or its own commit would try to extend a buffer nobody will ever flush again.
        with logger.transaction() as fresh:
            logger.info("fresh-entry")

    assert received == ["outer-entry\n", "fresh-entry\n"]

def test_manual_commit_mid_block_inside_nested_transaction_routes_to_grandparent():
    logger.remove()
    received = []
    logger.add(lambda message: received.append(str(message)), format="{message}")

    with logger.transaction():
        logger.info("outer")
        with logger.transaction() as middle:
            logger.info("middle-before-commit")
            middle.commit()
            # middle is resolved now; outer is "current" again, so this is buffered
            # into outer, not lost, and not misattributed to a resolved transaction.
            logger.info("middle-after-commit-routes-to-outer")

    assert received == ["outer\n", "middle-before-commit\n", "middle-after-commit-routes-to-outer\n"]

# ---- test existing functionalities ----

def test_transaction_commit_with_enqueue_handler():
    logger.remove()
    received = []
    logger.add(lambda message: received.append(str(message)), format="{message}", enqueue=True)

    with logger.transaction():
        logger.info("queued")

    logger.complete()  # Wait for the background writer thread to drain the queue.
    assert received == ["queued\n"]

def test_transaction_rollback_with_enqueue_handler_never_queues():
    logger.remove()
    received = []
    logger.add(lambda message: received.append(str(message)), format="{message}", enqueue=True)

    with logger.transaction() as txn:
        logger.info("discarded")
        txn.rollback()

    logger.complete()
    assert received == []

def test_transaction_captures_contextualize_value_per_call():
    logger.remove()
    received = []
    logger.add(lambda message: received.append(str(message)), format="{message} {extra[task_id]}")

    with logger.transaction():
        with logger.contextualize(task_id=1):
            logger.info("first")
        with logger.contextualize(task_id=2):
            logger.info("second")

    assert received == ["first 1\n", "second 2\n"]

def test_handler_removed_before_commit_does_not_receive_buffered_entry():
    logger.remove()
    received = []
    handler_id = logger.add(lambda message: received.append(str(message)), format="{message}")

    with logger.transaction():
        logger.info("buffered while handler existed")
        logger.remove(handler_id)

    assert received == []

def test_handler_added_and_different_handler_removed_before_commit():
    logger.remove()
    received_a, received_b = [], []
    handler_a = logger.add(lambda message: received_a.append(str(message)), format="{message}")

    with logger.transaction():
        logger.info("only a exists")
        handler_b = logger.add(lambda message: received_b.append(str(message)), format="{message}")
        logger.remove(handler_a)
        logger.info("only b exists now")

    assert received_a == []
    assert received_b == ["only a exists\n", "only b exists now\n"]

def test_thread_isolation_of_transactions():
    logger.remove()
    received = []
    logger.add(lambda message: received.append(str(message)), format="{message}")

    b_done = threading.Event()

    def thread_a():
        with logger.transaction():
            logger.info("a-1")
            b_done.wait()  # waits here for b to complete the transaction commit
            logger.info("a-2")

    def thread_b():
        with logger.transaction():
            logger.info("b-1")
            logger.info("b-2")
        b_done.set()

    ta = threading.Thread(target=thread_a)
    tb = threading.Thread(target=thread_b)
    ta.start()
    tb.start()
    ta.join()
    tb.join()

    # handler is same for both threads
    assert received == ["b-1\n", "b-2\n", "a-1\n", "a-2\n"]

def test_transaction_async_isolation():
    logger.remove()
    received = []
    logger.add(lambda message: received.append(str(message)), format="{message} {extra[i]}")

    async def worker(i):
        with logger.contextualize(i=i):
            with logger.transaction():
                logger.info("Start")
                await asyncio.sleep(0.01)
                logger.info("End")

    async def main():
        await asyncio.gather(*(worker(i) for i in range(5)))

    asyncio.run(main())

    
    for i in range(5):
        start_index = received.index("Start %d\n" % i)
        assert received[start_index + 1] == "End %d\n" % i # corresponding end should be next to the start of that thread

def test_transaction_does_not_leak_into_sibling_asyncio_task():
    logger.remove()
    received = []
    logger.add(lambda message: received.append(str(message)), format="{message}")

    async def transactional_worker():
        with logger.transaction():
            logger.info("buffered")
            await asyncio.sleep(0.01)

    async def plain_worker():
        await asyncio.sleep(0)
        logger.info("immediate")  # No transaction open in this task: dispatches right away.

    async def main():
        await asyncio.gather(transactional_worker(), plain_worker())

    asyncio.run(main())

    # "immediate" must appear before "buffered": the transactional task is still
    # asleep (well inside its still-open transaction) when the sibling task logs,
    # proving the two concurrently running tasks don't share transaction state.
    assert received.index("immediate\n") < received.index("buffered\n")

def test_task_created_inside_open_transaction_inherits_it():
    logger.remove()
    received = []
    logger.add(lambda message: received.append(str(message)), format="{message}")

    async def child():
        # No transaction is opened here directly: it relies on inheriting whatever
        # transaction (if any) was current in the context this task was spawned from.
        logger.info("child-entry")

    async def main():
        with logger.transaction():
            logger.info("parent-entry")
            await asyncio.create_task(child())
            # Still inside the open transaction: nothing dispatched yet, even though
            # the child task has already finished running and logging.
            assert received == []

    asyncio.run(main())

    # Both entries were buffered into the same (parent's) transaction, since
    # asyncio.create_task() copies the current context - including which
    # transaction is "active" - at task-creation time.
    assert received == ["parent-entry\n", "child-entry\n"]