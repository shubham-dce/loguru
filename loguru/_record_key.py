"""Helpers to derive the identity key used by throttling and deduplication.

Both the throttling and deduplication features need a way to decide whether two
log records are "the same" so that repeats can be counted and suppressed. That
notion of sameness is centralized here so both features stay consistent.
"""


def get_record_key(record):
    """Return a hashable key identifying a log record for repeat detection.

    Two records are considered repeats of each other (and therefore share a
    throttling/deduplication counter) when they produce the same key. The key is
    built from the fully formatted message together with the level name, so an
    identical message logged at two different levels is treated as two distinct
    events.

    Parameters
    ----------
    record : dict
        A loguru record. Only the ``"message"`` and ``"level"`` entries are used.

    Returns
    -------
    tuple
        A ``(message, level_name)`` tuple suitable for use as a dictionary key.
    """
    return (record["message"], record["level"].name)
