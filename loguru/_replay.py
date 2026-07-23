"""Utilities to persist log records to disk and replay them afterwards.

The classes and functions defined here allow the raw log records produced by the ``logger`` to be
serialized to a file and later re-dispatched to any sink. This is useful to reformat, filter or
re-render logs after the fact, without having to reproduce the events that generated them.

A :class:`RecordStore` is used as a sink to write records, while :func:`read_records` and
:func:`replay` are used to read them back.
"""

import pickle
import traceback as traceback_module
from os import PathLike

from ._handler import Message
from ._logger import Core, Logger


class StoredException:
    """A picklable snapshot of an exception attached to a stored record.

    Live traceback objects cannot be pickled and some exception values are not picklable either, so
    :class:`RecordStore` replaces the ``record["exception"]`` tuple with an instance of this class.

    Attributes
    ----------
    type :
        The class of the captured exception, or ``None`` if there was none.
    value :
        The exception instance, or ``None`` if it could not be pickled.
    traceback :
        A :class:`traceback.TracebackException` capturing the stack (including local variables) at
        the time of logging, or ``None``. Note that this is not a live traceback object.
    rendered :
        The fully formatted traceback as a string, or ``None`` if it could not be rendered.
    """

    def __init__(self, type, value, traceback, rendered):
        self.type = type
        self.value = value
        self.traceback = traceback
        self.rendered = rendered

    def __repr__(self):
        return "(type=%r, value=%r, traceback=%r)" % (self.type, self.value, self.traceback)


def _capture_exception(exception):
    """Convert a live ``record["exception"]`` tuple into a picklable :class:`StoredException`."""
    if exception is None:
        return None

    type_, value, tb = exception.type, exception.value, exception.traceback

    # The value may reference unpicklable objects; drop it rather than fail the whole dump.
    try:
        pickle.dumps(value)
    except Exception:
        stored_value = None
    else:
        stored_value = value

    traceback_summary = None
    rendered = None
    if tb is not None:
        try:
            traceback_summary = traceback_module.TracebackException(
                type_, value, tb, capture_locals=True
            )
            rendered = "".join(traceback_summary.format())
        except Exception:
            traceback_summary = None
            rendered = None

    return StoredException(type_, stored_value, traceback_summary, rendered)


class UnpicklableValue:
    """Placeholder standing in for an ``extra`` value that could not be pickled.

    Only the ``repr()`` of the original value is preserved, so that stored records remain usable for
    display even when the value itself cannot be serialized.
    """

    def __init__(self, value_repr):
        self.repr = value_repr

    def __repr__(self):
        return self.repr


def _sanitize_extra(extra):
    """Return a copy of ``extra`` with unpicklable values replaced by :class:`UnpicklableValue`."""
    sanitized = {}
    for key, value in extra.items():
        try:
            pickle.dumps(value)
        except Exception:
            sanitized[key] = UnpicklableValue(repr(value))
        else:
            sanitized[key] = value
    return sanitized


class RecordStore:
    """A sink that serializes log records to a file for later replay.

    Instances are meant to be passed as a sink to :meth:`~loguru._logger.Logger.add`. Each received
    message is pickled (both the raw ``dict`` record and its formatted text) and appended to
    ``path``, producing a binary log that can be re-read with :func:`read_records` or re-dispatched
    with :func:`replay`.

    Because records may contain objects that cannot be pickled, the exception (if any) is converted
    to a :class:`StoredException` and unpicklable ``extra`` values are replaced with
    :class:`UnpicklableValue` placeholders.

    Parameters
    ----------
    path : |str| or path-like
        The file to which records are appended. It is opened in binary append mode, so an existing
        store is extended rather than overwritten.

    Examples
    --------
    >>> from loguru import logger, RecordStore
    >>> handler_id = logger.add(RecordStore("app.replay"))
    >>> logger.info("Something happened")
    >>> logger.remove(handler_id)  # Flushes and closes the underlying file.
    """

    def __init__(self, path):
        self._path = path
        self._file = open(path, "ab")

    def write(self, message):
        """Serialize and append the record of ``message`` to the underlying file."""
        record = message.record.copy()
        record["exception"] = _capture_exception(record["exception"])
        record["extra"] = _sanitize_extra(record["extra"])

        # HIGHEST_PROTOCOL keeps the binary format compact and fast to load back.
        pickle.dump((record, str(message)), self._file, protocol=pickle.HIGHEST_PROTOCOL)

    def flush(self):
        """Flush any buffered record to the underlying file."""
        self._file.flush()

    def stop(self):
        """Close the underlying file. Called automatically when the sink is removed."""
        self._file.close()


def read_records(path):
    """Read back the records previously written by a :class:`RecordStore`.

    Reading stops cleanly at the first truncated or corrupted entry (for instance if the process
    writing the store was interrupted mid-record), so a partially written trailing entry is silently
    ignored rather than raising.

    Parameters
    ----------
    path : |str| or path-like
        The store file to read, as previously written by a :class:`RecordStore`.

    Yields
    ------
    ``Message``
        A ``str`` subclass whose ``record`` attribute holds the deserialized ``dict`` record. Its
        string value is the exact text that was formatted when the record was stored.
    """
    with open(path, "rb") as file:
        while True:
            try:
                record, text = pickle.load(file)
            except EOFError:
                break
            except pickle.UnpicklingError:
                # Trailing entry was truncated (e.g. the writer was interrupted); stop cleanly.
                break
            entry = Message(text)
            entry.record = record
            yield entry


def replay(source, sink, *, format="{message}", filter=None, level=0, **kwargs):
    """Re-dispatch previously stored records to a new sink.

    Records are read from ``source``, then re-emitted to ``sink`` through a throwaway logger
    configured with the given formatting options, as if they were freshly logged. This makes it
    possible to reformat, filter, colorize or redirect stored logs after the fact.

    Parameters
    ----------
    source : |str|, path-like or iterable
        Either the path to a store written by a :class:`RecordStore`, or an iterable of entries as
        produced by :func:`read_records`.
    sink :
        The destination to which records are re-dispatched, accepting the same values as the
        ``sink`` argument of :meth:`~loguru._logger.Logger.add`.
    format : |str| or callable, optional
        The format used to render each record, forwarded to :meth:`~loguru._logger.Logger.add`.
    filter : callable, |str| or |dict|, optional
        A filter selecting which records are dispatched, forwarded to
        :meth:`~loguru._logger.Logger.add`.
    level : |int| or |str|, optional
        The minimum severity level of records to dispatch, forwarded to
        :meth:`~loguru._logger.Logger.add`.
    **kwargs
        Additional keyword arguments forwarded to :meth:`~loguru._logger.Logger.add` (for example
        ``colorize`` or ``serialize``).

    Returns
    -------
    int
        The number of records read from ``source``, regardless of whether ``filter`` and ``level``
        selected them for dispatch.

    Examples
    --------
    >>> from loguru import replay
    >>> import sys
    >>> replay("app.replay", sys.stderr, format="{time} | {level} | {message}")
    """
    if isinstance(source, (str, PathLike)):
        entries = read_records(source)
    else:
        entries = source

    core = Core()
    replay_logger = Logger(
        core=core,
        exception=None,
        depth=0,
        record=False,
        lazy=False,
        colors=False,
        raw=False,
        capture=True,
        patchers=[],
        extra={},
    )

    handler_id = replay_logger.add(sink, format=format, filter=filter, level=level, **kwargs)
    handler = core.handlers[handler_id]

    count = 0
    try:
        for entry in entries:
            original_record = entry.record
            exception = original_record["exception"]

            # The handler expects a live ``(type, value, traceback)`` tuple, so temporarily swap the
            # stored exception back into that shape (the traceback cannot be restored).
            if exception is not None:
                record = {**original_record, "exception": (exception.type, exception.value, None)}
            else:
                record = original_record

            level_name = record["level"].name
            if level_name not in core.levels:  # Register custom levels on the throwaway logger.
                replay_logger.level(level_name, no=record["level"].no, icon=record["level"].icon)
            handler.emit(
                record, level_name, from_decorator=False, is_raw=False, colored_message=None
            )

            if exception is not None:
                record["exception"] = exception

            count += 1
    finally:
        replay_logger.remove(handler_id)

    return count
