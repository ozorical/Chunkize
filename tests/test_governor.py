from endstone_chunkize.generation.governor import Governor


def readings(governor, values):
    return [governor.observe(value) for value in values]


def test_ramps_by_doubling_while_the_server_has_headroom():
    governor = Governor(1, 10, 45.0)
    assert readings(governor, [10.0] * 5) == [2, 4, 8, 10, 10]


def test_grows_one_at_a_time_after_the_first_overload():
    governor = Governor(1, 10, 45.0)
    readings(governor, [10.0, 10.0])
    assert governor.observe(50.0) == 3
    assert readings(governor, [10.0, 10.0]) == [4, 5]


def test_halves_on_severe_overload():
    governor = Governor(1, 10, 45.0)
    readings(governor, [10.0] * 4)
    assert governor.observe(80.0) == 5
    assert governor.observe(80.0) == 2
    assert governor.observe(80.0) == 1
    assert governor.observe(80.0) == 1


def test_holds_inside_the_band_between_headroom_and_target():
    governor = Governor(1, 10, 45.0)
    readings(governor, [10.0, 10.0])
    assert readings(governor, [40.0, 44.0, 37.0]) == [4, 4, 4]


def test_world_area_limit_caps_the_ceiling_then_probes_upward():
    governor = Governor(1, 10, 45.0)
    readings(governor, [10.0] * 4)
    governor.area_limit_reached(3)
    assert governor.limit == 3
    assert governor.observe(10.0) == 4
    assert governor.ceiling == 4


def test_area_limit_wins_over_the_minimum():
    governor = Governor(4, 10, 45.0)
    governor.area_limit_reached(2)
    assert governor.observe(10.0) == 3
    assert governor.observe(60.0) == 3
