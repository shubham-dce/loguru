from loguru._record_key import get_record_key


def make_record(message, level_name):
    # Build a minimal stand-in for a loguru record. get_record_key only touches
    # the "message" and "level" fields, and "level" only needs a "name"
    # attribute, so a tiny fake is enough.
    class Level:
        def __init__(self, name):
            self.name = name

    return {"message" : message, "level" : Level(level_name)}


def test_same_message_and_level_is_same_key():
    # Identical message and level are the same event -> same key (repeats).
    r1 = make_record("DB Connection failed", "ERROR")
    r2 = make_record("DB Connection failed", "ERROR")
    assert get_record_key(r1) == get_record_key(r2)

def test_same_message_and_diff_level_is_diff_key():
    # The level is part of the identity, so the same text at a different level
    # is treated as a distinct event.
    r1 = make_record("DB Connection failed", "ERROR")
    r2 = make_record("DB Connection failed", "WARNING")
    assert get_record_key(r1) != get_record_key(r2)

def test_diff_message_and_same_level_is_diff_key():
    # Different text at the same level is likewise a distinct event.
    r1 = make_record("DB Connection failed", "ERROR")
    r2 = make_record("Timeout Occurred", "ERROR")
    assert get_record_key(r1) != get_record_key(r2)
