from datetime import datetime, timedelta

from loguru import logger
from loguru._replay import RecordStore, read_records, replay


def test_record_store_round_trip_preserves_the_record(tmp_path):
    
    store_path = tmp_path / "app.replay"

    
    sink_id = logger.add(RecordStore(store_path), format="{message}")
    logger.bind(user_id=42, request_id="abc-123").info("user logged in")
    logger.remove(sink_id)

    entries = list(read_records(store_path))
    assert len(entries) == 1
    record = entries[0].record

    assert record["message"] == "user logged in"
    assert record["level"].name == "INFO"
    assert record["extra"]["user_id"] == 42
    assert record["extra"]["request_id"] == "abc-123"

    
    assert isinstance(record["time"], datetime)
    assert isinstance(record["elapsed"], timedelta)


def test_read_records_yields_the_exact_formatted_text_too(tmp_path):
    
    store_path = tmp_path / "app.replay"

    sink_id = logger.add(RecordStore(store_path), format="{level} {message}")
    logger.info("hello")
    logger.remove(sink_id)

    entry = next(read_records(store_path))
    assert str(entry) == "INFO hello\n"
    assert entry.record["message"] == "hello"


def test_record_store_preserves_the_exception_as_far_as_pickling_allows(tmp_path):
    
    store_path = tmp_path / "app.replay"
    sink_id = logger.add(RecordStore(store_path), format="{message}", catch=False)

    try:
        1 / 0
    except ZeroDivisionError:
        logger.exception("division failed")

    logger.remove(sink_id)
    entry = next(read_records(store_path))

    exception = entry.record["exception"]
    assert exception.type is ZeroDivisionError
    assert isinstance(exception.value, ZeroDivisionError)
    assert str(exception.value) == "division by zero"

    
    assert exception.traceback is not None
    assert any(
        frame.name == "test_record_store_preserves_the_exception_as_far_as_pickling_allows"
        for frame in exception.traceback.stack
    )

    
    assert "ZeroDivisionError: division by zero" in str(entry)

# test regarding dispatch

def test_replay_reformats_using_the_format_given_at_replay_time(tmp_path):
    store_path = tmp_path / "app.replay"

    sink_id = logger.add(RecordStore(store_path), format="{message}")
    logger.info("hello")
    logger.remove(sink_id)

    dispatched = []

    replay(store_path, dispatched.append, format="{level} : {message}")

    assert dispatched == ["INFO : hello\n"]

def test_replay_dispatches_to_any_sink_type(tmp_path):
    store_path = tmp_path / "app.replay"
    output_path = tmp_path / "replayed.log"

    sink_id = logger.add(RecordStore(store_path), format="{message}")
    logger.info("hello")
    logger.remove(sink_id)

    replay(store_path, output_path, format="{message}")

    assert output_path.read_text() == "hello\n"

def test_replay_applies_filter_to_select_records(tmp_path):
    store_path = tmp_path / "app.replay"
    
    sink_id = logger.add(RecordStore(store_path), format="{message}")
    logger.bind(important=True).info("keep me")
    logger.bind(important=False).info("skip me")
    logger.bind(important=True).info("keep me too")
    logger.remove(sink_id)

    dispatched = []
    replay(store_path, dispatched.append, format="{message}", filter=lambda record: record["extra"].get("important", False))

    assert dispatched == ["keep me\n", "keep me too\n"]

def test_replay_returns_the_number_of_records_read(tmp_path):
    store_path = tmp_path / "app.replay"

    sink_id = logger.add(RecordStore(store_path), format="{message}")
    logger.info("one")
    logger.info("two")
    logger.info("three")
    logger.remove(sink_id)

    count = replay(store_path, lambda message: None, format="{message}", filter=lambda r: False)

    assert count == 3

def test_replay_degrades_exceptions_gracefully_instead_of_crashing(tmp_path):
    store_path = tmp_path/"app.replay"
    sink_id = logger.add(RecordStore(store_path), format="{message}", catch=False)

    try:
        1 / 0
    except ZeroDivisionError:
        logger.exception("division failed")
    
    logger.remove(sink_id)

    dispatched = []
    replay(store_path, dispatched.append, format="{message}")

    assert dispatched == ["division failed\nZeroDivisionError: division by zero\n"]

    rendered = dispatched[0].record["exception"].rendered
    assert "Traceback (most recent call last)" in rendered
    assert "1 / 0" in rendered

class Unpicklable:
    def __reduce__(self): 
        raise TypeError("cannot pickle Unpicklable")
    
def test_record_store_keeps_the_record_even_extra_contains_unpicklable_value(tmp_path):
    store_path = tmp_path / "app.replay"
    sink_id = logger.add(RecordStore(store_path), format="{message}", catch=False)

    logger.bind(user_id=12, connection=Unpicklable()).info("hello")
    logger.remove(sink_id)

    entries = list(read_records(store_path))
    assert len(entries) == 1

    record = entries[0].record
    assert record["message"] == "hello"
    assert record["extra"]["user_id"] == 12
    assert "Unpicklable" in repr(record["extra"]["connection"])

def test_read_records_stops_cleanly_at_a_truncated_trailing_entry(tmp_path):
    import pickle

    store_path = tmp_path / "app.replay"
    sink_id = logger.add(RecordStore(store_path), format="{message}")
    logger.info("one")
    logger.info("two")
    logger.remove(sink_id)

    complete_bytes = pickle.dumps(
        ({"message": "three"}, "three\n"), protocol=pickle.HIGHEST_PROTOCOL
    )

    with open(store_path, "ab") as file:
        file.write(complete_bytes[: len(complete_bytes) // 2])

    records = list(read_records(store_path))

    assert [entry.record["message"] for entry in records] == ["one", "two"]

def test_replay_handles_a_custom_level_when_colorizing(tmp_path):
    logger.level("CUSTOM_LEVEL", no=25, color="<blue>")

    store_path = tmp_path / "app.replay"
    sink_id = logger.add(RecordStore(store_path), format="{message}")
    logger.log("CUSTOM_LEVEL", "custom message")
    logger.remove(sink_id)

    dispatched = []
    replay(store_path, dispatched.append, format="{message}", colorize=True)

    assert len(dispatched) == 1
    assert "custom message" in dispatched[0]
