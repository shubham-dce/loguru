"""Buffering of log messages so they can be atomically committed or discarded.

This module implements the machinery behind :meth:`Logger.transaction()`. A transaction
temporarily intercepts every log message emitted from the current thread or asynchronous task
and stores it in an in-memory buffer instead of sending it to the handlers immediately. When
the transaction is committed the buffered messages are flushed to the handlers all at once;
when it is rolled back they are discarded without ever reaching the handlers.

The "currently active" transaction is tracked through a :class:`~contextvars.ContextVar`. This
guarantees the buffering is isolated per execution context: concurrent threads and ``asyncio``
tasks each observe their own transaction (or none at all) rather than a shared global state.
"""
from contextvars import ContextVar

# Holds the transaction that is currently active for the running thread/asyncio task, or ``None``
# when logging should behave normally. Being a ContextVar, its value is not shared across threads
# nor across asyncio tasks, which is what makes transactions isolated per execution context.
_current_transaction = ContextVar("loguru_current_transaction", default=None)


def get_current_transaction():
    """Return the :class:`Transaction` active in the current context, or ``None`` if there is none.

    This is called by ``Logger._log()`` to decide whether a log message should be buffered into a
    transaction rather than dispatched straight to the handlers.
    """
    return _current_transaction.get()


class TransactionError(Exception):
    """Raised when a transaction is used incorrectly.

    This covers misuses such as entering the same transaction twice or resolving (committing or
    rolling back) a transaction that has already been resolved.
    """

    pass


class Transaction:
    """Buffer log messages and either commit them to the handlers or discard them all at once.

    Instances are created by :meth:`Logger.transaction()` and are meant to be used as a context
    manager. While the ``with`` block is active, every log message emitted from the same context
    is captured into an internal buffer instead of being sent to the handlers. On a clean exit the
    buffer is committed (flushed to the handlers); if an exception propagates out of the block the
    buffer is rolled back (discarded).

    Transactions can be nested. A nested transaction that commits does not flush to the handlers
    directly; instead it promotes its buffered messages into the enclosing transaction's buffer, so
    the outermost transaction remains in control of when messages actually reach the handlers.
    """

    def __init__(self, core):
        self._core = core
        # Ordered list of buffered log entries awaiting commit or rollback.
        self._buffer = []
        # Enclosing transaction (if any), captured on ``__enter__`` to support nesting.
        self._parent = None
        # ContextVar reset token, used to restore the previously active transaction.
        self._token = None
        # True once committed or rolled back; guards against resolving twice.
        self._resolved = False
        # True while inside the ``with`` block; guards against entering twice.
        self._entered = False
        # True once the ContextVar token has been reset; ensures it is reset only once.
        self._context_reset = False

    @property
    def is_active(self):
        """Whether the transaction is currently buffering messages (entered, not yet resolved)."""
        return self._entered and not self._resolved

    def record(self, entry):
        """Append a log entry to the buffer.

        The ``entry`` is the tuple of positional arguments that would otherwise be passed to
        ``Handler.emit()``, i.e. ``(record, level_id, from_decorator, raw, colored_message)``.
        """
        self._buffer.append(entry)

    def __enter__(self):
        if self._entered:
            raise TransactionError("Transaction is already active and cannot be entered twice")
        # Remember the transaction that was active before us so nesting can be restored on exit,
        # then install ourselves as the current transaction and keep the token needed to undo it.
        self._parent = _current_transaction.get()
        self._token = _current_transaction.set(self)
        self._entered = True
        return self

    def __exit__(self, exc_type, exc_value, traceback):
        try:
            # Resolve automatically unless the user already committed or rolled back explicitly.
            if not self._resolved:
                if exc_type is None:
                    # Clean exit: keep the buffered messages.
                    self.commit()
                else:
                    # An exception is propagating out of the block: discard the buffered messages.
                    self.rollback()
        finally:
            # Always restore the previous transaction and mark the block as exited, even if the
            # commit/rollback above raised.
            self._restore_context()
            self._entered = False
        return False  # Never suppress an exception propagating out of the ``with`` block.

    def _restore_context(self):
        # Reinstate the previously active transaction. Guarded so that an explicit commit/rollback
        # followed by ``__exit__`` does not attempt to reset the same token twice.
        if self._token is not None and not self._context_reset:
            _current_transaction.reset(self._token)
            self._context_reset = True

    def commit(self):
        """Resolve the transaction by keeping its buffered messages.

        If this transaction is nested inside another one, its buffered messages are promoted to the
        parent's buffer and will be flushed (or discarded) together with the parent. Otherwise, the
        buffered messages are dispatched to the handlers currently registered on the core.

        Raises
        ------
        TransactionError
            If the transaction has already been committed or rolled back.
        """
        if self._resolved:
            raise TransactionError(
                "Transaction has already been resolved, either committed or rolled back"
            )
        self._resolved = True
        # Restore the previous transaction eagerly so any further logging in this context (e.g.
        # after a manual ``commit()`` inside the block) is no longer buffered into this resolved
        # transaction.
        self._restore_context()
        if self._parent is not None:
            # Nested commit: hand our buffer over to the enclosing transaction instead of flushing,
            # preserving order so the outer transaction stays in charge of the final dispatch.
            self._parent._buffer.extend(self._buffer)
        else:
            # Top-level commit: replay every buffered entry through the handlers registered right
            # now, so per-handler filtering and any add/remove during the block are honored.
            for record, level_id, from_decorator, raw, colored_messages in self._buffer:
                for handler in self._core.handlers.values():
                    handler.emit(record, level_id, from_decorator, raw, colored_messages)
        # Drop references to the buffered entries now that they have been handled.
        self._buffer = []

    def rollback(self):
        """Resolve the transaction by discarding its buffered messages.

        The buffered messages are dropped and never reach the handlers. For a nested transaction
        this only discards its own buffer; messages already promoted to a parent by a committed
        inner transaction remain in the parent's buffer (and share the parent's eventual fate).

        Raises
        ------
        TransactionError
            If the transaction has already been committed or rolled back.
        """
        if self._resolved:
            raise TransactionError(
                "Transaction has already been resolved, either committed or rolled back"
            )
        self._resolved = True
        # As with ``commit()``, restore the previous transaction so subsequent logging is no longer
        # captured by this now-resolved transaction.
        self._restore_context()
        self._buffer = []  # Discard the buffered entries entirely.
