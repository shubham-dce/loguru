from loguru._throttle import Throttle


def test_first_occurrence_always_allowed():
    # A key never seen before is due immediately (next_at starts at 1).
    throttle = Throttle()
    assert throttle.allow("k") is True

def test_third_occurrence_is_suppressed():
    # Allowed occurrences follow 1, 2, 4, 8, ... so the 3rd call falls between
    # the 2nd and 4th thresholds and is suppressed.
    throttle = Throttle()
    throttle.allow("k") # 1st call -> allowed (threshold 1)
    throttle.allow("k") # 2nd call -> allowed (threshold 2)
    assert throttle.allow("k") is False # 3rd call -> suppressed

def test_occurrence_follow_exponential_pattern():
    # Over 20 consecutive occurrences, only the powers of two get through.
    throttle = Throttle()
    allowed = [n for n in range(1, 21) if throttle.allow("k")]
    assert allowed == [1, 2, 4, 8, 16]
    assert allowed != [1, 2, 3, 8, 16]

def test_diff_key_does_not_share_state():
    # Each key is throttled independently, with its own counter.
    throttle = Throttle()
    assert throttle.allow("k") is True
    assert throttle.allow("k") is True
    assert throttle.allow("a") is True
    assert throttle.allow("a") is True
    assert throttle.allow("k") is False # 3rd call for k, should be suppressed
    assert throttle.allow("a") is False # 3rd call for a, should be suppressed

def test_min_interval_overrides_exponential_backoff(monkeypatch):
    # With min_interval set, an emit is forced once enough time has elapsed,
    # even if the occurrence count has not reached the next threshold.
    # time.monotonic is faked so elapsed time is fully controlled by the test.
    fake_time = [0.0]
    monkeypatch.setattr("time.monotonic", lambda: fake_time[0])
    throttle = Throttle(min_interval = 5.0)

    assert throttle.allow("k") is True # 1st call -> allowed, last_emit = 0.0
    fake_time[0] = 0.5
    throttle.allow("k") # 2nd call -> allowed by threshold, last_emit = 0.5

    fake_time[0] = 2.0
    assert throttle.allow("k") is False # 3rd call: below threshold 4 and only 1.5s < 5s elapsed

    fake_time[0] = 3.0
    throttle.allow("k") # 4th call -> allowed by exponential threshold, last_emit = 3.0

    fake_time[0] = 8.0
    assert throttle.allow("k") is True # 5th call: below next threshold, but 5s elapsed since last emit

def test_min_interval_not_declared_in_throttle(monkeypatch):
    # Without min_interval, elapsed time is irrelevant: even a huge time jump
    # cannot force an emit, only the occurrence count matters.
    fake_time = [0.0]
    monkeypatch.setattr("time.monotonic", lambda: fake_time[0])

    throttle = Throttle()
    throttle.allow("k") # 1st call -> allowed (threshold 1)
    throttle.allow("k") # 2nd call -> allowed (threshold 2)
    fake_time[0] = 9999.0 # huge jump

    assert throttle.allow("k") is False # 3rd call: below threshold 4, and no min_interval to force an emit