import pickle
import re
import sys
import time
import threading

import pytest

from loguru import logger

from .conftest import default_threading_excepthook


class NotPicklable:
    def __getstate__(self):
        raise pickle.PicklingError("You shall not serialize me!")

    def __setstate__(self, state):
        pass


class NotPicklableTypeError:
    def __getstate__(self):
        raise TypeError("You shall not serialize me!")

    def __setstate__(self, state):
        pass


class NotUnpicklable:
    def __getstate__(self):
        return "..."

    def __setstate__(self, state):
        raise pickle.UnpicklingError("You shall not de-serialize me!")


class NotUnpicklableTypeError:
    def __getstate__(self):
        return "..."

    def __setstate__(self, state):
        raise TypeError("You shall not de-serialize me!")


class NotWritable:
    def write(self, message):
        if "fail" in message.record["extra"]:
            raise RuntimeError("You asked me to fail...")
        print(message, end="")


def test_enqueue():
    x = []

    def sink(message):
        time.sleep(0.1)
        x.append(message)

    logger.add(sink, format="{message}", enqueue=True)
    logger.debug("Test")
    assert len(x) == 0
    logger.complete()
    assert len(x) == 1
    assert x[0] == "Test\n"


def test_enqueue_with_exception():
    x = []

    def sink(message):
        time.sleep(0.1)
        x.append(message)

    logger.add(sink, format="{message}", enqueue=True)

    try:
        1 / 0  # noqa: B018
    except ZeroDivisionError:
        logger.exception("Error")

    assert len(x) == 0
    logger.complete()
    assert len(x) == 1
    lines = x[0].splitlines()

    assert lines[0] == "Error"
    assert lines[-1] == "ZeroDivisionError: division by zero"


def test_caught_exception_queue_put(writer, capsys):
    logger.add(writer, enqueue=True, catch=True, format="{message}")

    logger.info("It's fine")
    logger.bind(broken=NotPicklable()).info("Bye bye...")
    logger.info("It's fine again")
    logger.remove()

    out, err = capsys.readouterr()
    lines = err.strip().splitlines()
    assert writer.read() == "It's fine\nIt's fine again\n"
    assert out == ""
    assert lines[0] == "--- Logging error in Loguru Handler #0 ---"
    assert re.match(r"Record was: \{.*Bye bye.*\}", lines[1])
    assert "PicklingError: You shall not serialize me!" in err
    assert lines[-1] == "--- End of logging error ---"


def test_caught_exception_queue_get(writer, capsys):
    logger.add(writer, enqueue=True, catch=True, format="{message}")

    logger.info("It's fine")
    logger.bind(broken=NotUnpicklable()).info("Bye bye...")
    logger.info("It's fine again")
    logger.remove()

    out, err = capsys.readouterr()
    lines = err.strip().splitlines()
    assert writer.read() == "It's fine\nIt's fine again\n"
    assert out == ""
    assert lines[0] == "--- Logging error in Loguru Handler #0 ---"
    assert lines[1] == "Record was: None"
    assert "UnpicklingError: You shall not de-serialize me!" in err
    assert lines[-1] == "--- End of logging error ---"


def test_caught_exception_sink_write(capsys):
    logger.add(NotWritable(), enqueue=True, catch=True, format="{message}")

    logger.info("It's fine")
    logger.bind(fail=True).info("Bye bye...")
    logger.info("It's fine again")
    logger.remove()

    out, err = capsys.readouterr()
    lines = err.strip().splitlines()
    assert out == "It's fine\nIt's fine again\n"
    assert lines[0] == "--- Logging error in Loguru Handler #0 ---"
    assert re.match(r"Record was: \{.*Bye bye.*\}", lines[1])
    assert "RuntimeError: You asked me to fail..." in err
    assert lines[-1] == "--- End of logging error ---"


def test_not_caught_exception_queue_put(writer, capsys):
    logger.add(writer, enqueue=True, catch=False, format="{message}")

    logger.info("It's fine")

    with pytest.raises(pickle.PicklingError, match=r"You shall not serialize me!"):
        logger.bind(broken=NotPicklable()).info("Bye bye...")

    logger.remove()

    out, err = capsys.readouterr()
    assert writer.read() == "It's fine\n"
    assert out == ""
    assert err == ""


def test_not_caught_exception_queue_get(writer, capsys):
    logger.add(writer, enqueue=True, catch=False, format="{message}")

    with default_threading_excepthook():
        logger.info("It's fine")
        logger.bind(broken=NotUnpicklable()).info("Bye bye...")
        logger.info("It's fine again")
        logger.remove()

    out, err = capsys.readouterr()
    lines = err.strip().splitlines()
    assert writer.read() == "It's fine\nIt's fine again\n"
    assert out == ""
    assert lines[0] == "--- Logging error in Loguru Handler #0 ---"
    assert lines[1] == "Record was: None"
    assert "UnpicklingError: You shall not de-serialize me!" in err
    assert lines[-1] == "--- End of logging error ---"


def test_not_caught_exception_sink_write(capsys):
    logger.add(NotWritable(), enqueue=True, catch=False, format="{message}")

    with default_threading_excepthook():
        logger.info("It's fine")
        logger.bind(fail=True).info("Bye bye...")
        logger.info("It's fine again")
        logger.remove()

    out, err = capsys.readouterr()
    lines = err.strip().splitlines()
    assert out == "It's fine\nIt's fine again\n"
    assert lines[0] == "--- Logging error in Loguru Handler #0 ---"
    assert re.match(r"Record was: \{.*Bye bye.*\}", lines[1])
    assert "RuntimeError: You asked me to fail..." in err
    assert lines[-1] == "--- End of logging error ---"


def test_not_caught_exception_sink_write_then_complete(capsys):
    logger.add(NotWritable(), enqueue=True, catch=False, format="{message}")

    with default_threading_excepthook():
        logger.bind(fail=True).info("Bye bye...")
        logger.complete()
        logger.complete()  # Called twice to ensure it's re-usable.
        logger.remove()

    out, err = capsys.readouterr()
    lines = err.strip().splitlines()
    assert out == ""
    assert lines[0] == "--- Logging error in Loguru Handler #0 ---"
    assert re.match(r"Record was: \{.*Bye bye.*\}", lines[1])
    assert "RuntimeError: You asked me to fail..." in err
    assert lines[-1] == "--- End of logging error ---"


def test_not_caught_exception_queue_get_then_complete(writer, capsys):
    logger.add(writer, enqueue=True, catch=False, format="{message}")

    with default_threading_excepthook():
        logger.bind(broken=NotUnpicklable()).info("Bye bye...")
        logger.complete()
        logger.complete()
        logger.remove()

    out, err = capsys.readouterr()
    lines = err.strip().splitlines()
    assert writer.read() == ""
    assert out == ""
    assert lines[0] == "--- Logging error in Loguru Handler #0 ---"
    assert lines[1] == "Record was: None"
    assert "UnpicklingError: You shall not de-serialize me!" in err
    assert lines[-1] == "--- End of logging error ---"


def test_wait_for_all_messages_enqueued(capsys):
    def slow_sink(message):
        time.sleep(0.01)
        sys.stderr.write(message)

    logger.add(slow_sink, enqueue=True, catch=False, format="{message}")

    for i in range(10):
        logger.info(i)

    logger.complete()

    out, err = capsys.readouterr()

    assert out == ""
    assert err == "".join("%d\n" % i for i in range(10))


@pytest.mark.parametrize("exception_value", [NotPicklable(), NotPicklableTypeError()])
def test_logging_not_picklable_exception(exception_value):
    exception = None

    def sink(message):
        nonlocal exception
        exception = message.record["exception"]

    logger.add(sink, enqueue=True, catch=False)

    try:
        raise ValueError(exception_value)
    except Exception:
        logger.exception("Oups")

    logger.remove()

    type_, value, traceback_ = exception
    assert type_ is ValueError
    assert value is None
    assert traceback_ is None


@pytest.mark.parametrize("exception_value", [NotUnpicklable(), NotUnpicklableTypeError()])
def test_logging_not_unpicklable_exception(exception_value):
    exception = None

    def sink(message):
        nonlocal exception
        exception = message.record["exception"]

    logger.add(sink, enqueue=True, catch=False)

    try:
        raise ValueError(exception_value)
    except Exception:
        logger.exception("Oups")

    logger.remove()

    type_, value, traceback_ = exception
    assert type_ is ValueError
    assert value is None
    assert traceback_ is None

# ---- Bounded Queue Tests ----

def test_queue_size_default_is_unbounded():
    received = []
    release = threading.Event()

    def sink(message):
        release.wait()  # Freeze the writer so that messages pile up in the queue.
        received.append(message)

    logger.add(sink, format="{message}", enqueue=True)

    for i in range(20):
        logger.info(str(i))

    release.set()  # Let the worker (sink) start appending the messages to "received".
    logger.complete()  # Ensure all enqueued messages are processed and the queue is empty.

    assert len(received) == 20  # Nothing dropped.
    

def test_queue_size_bounds_the_queue_and_drops_low_level_messages():
    received = []
    release = threading.Event()

    def sink(message):
        release.wait()  # Block on the first message until the release flag is set.
        received.append(message)

    # Queue capacity = 2.
    logger.add(sink, format="{message}", enqueue=True, queue_size=2)

    logger.info("0")
    time.sleep(0.05)  # Allow time for "0" to be dequeued and passed to the sink.

    # All below the default drop level: only 2 fit in the queue, the rest are dropped.
    for i in range(1, 20):
        logger.info(str(i))

    release.set()  # Wake up the worker thread.
    logger.complete()

    # "received" must be ["0\n", "1\n", "2\n"].
    assert [message.strip() for message in received] == ["0", "1", "2"]


def test_fatal_messages_are_never_dropped_even_when_queue_is_full():
    received = []
    release = threading.Event()

    def sink(message):
        release.wait()
        received.append(message)

    logger.add(sink, format="{message}", enqueue=True, queue_size=1)

    logger.info("filler")  # Held by the worker thread.
    time.sleep(0.05)

    logger.info("stored-1")  # Stored in the queue.
    time.sleep(0.05)

    # Queue already at max capacity: dropped since DEBUG is below the default ERROR drop level.
    logger.debug("dropped-1")
    time.sleep(0.05)

    result = {}

    def send_critical():
        logger.critical("must-arrive")
        result["returned"] = True

    # Run send_critical on a separate thread so the main thread does not block and the test proceeds.
    blocked_thread = threading.Thread(target=send_critical)
    blocked_thread.start()
    time.sleep(0.05)

    assert blocked_thread.is_alive()
    assert "returned" not in result

    release.set()
    blocked_thread.join(timeout=2)

    assert not blocked_thread.is_alive()
    logger.complete()

    assert [message.strip() for message in received] == ["filler", "stored-1", "must-arrive"]

def test_custom_queue_drop_level():
    received = []
    release = threading.Event()

    def sink(message):
        release.wait()
        received.append(message)

    logger.add(sink, format="{message}", enqueue=True, queue_size=1, queue_drop_level="CRITICAL")

    logger.info("filler")
    time.sleep(0.05)

    logger.debug("stored-1")
    time.sleep(0.05)

    logger.error("dropped-1")  # Dropped as the queue is full and ERROR is below CRITICAL.
    time.sleep(0.05)

    release.set()
    logger.complete()

    assert [message.strip() for message in received] == ["filler", "stored-1"]

@pytest.mark.parametrize("queue_size", [-1, -10])
def test_invalid_queue_size_value(queue_size):
    with pytest.raises(
        ValueError, match=r"^Invalid queue size value, it should be a positive integer, not: -\d+$"
    ):
        logger.add(lambda m: None, enqueue=True, queue_size=queue_size)

@pytest.mark.parametrize("queue_size", [4.3, object(), "2"])
def test_invalid_queue_size_type(queue_size):
    with pytest.raises(TypeError):
        logger.add(lambda m: None, enqueue=True, queue_size=queue_size)


def test_unknown_queue_drop_level(writer):
    with pytest.raises(ValueError, match=r"^Level 'foo' does not exist$"):
        logger.add(writer, enqueue=True, queue_size=1, queue_drop_level="foo")


