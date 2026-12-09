from coach import config, settings
from coach.rules import Engine
from coach.rules.support import (
    BUY_WARD,
    PULL,
    PULL_EXPLAIN,
    BuyWardReminder,
    PullReminder,
    build,
    load_small_camps,
)
from coach.state import MatchState


def play(state, payload, clocks, engine):
    for clock in clocks:
        payload["map"]["clock_time"] = clock
        state.update(payload)
        engine(state)


def at(position):
    return lambda snap: position


def stand_at_small_camp(payload, team="radiant"):
    _, x, y = next(c for c in load_small_camps() if c[0] == team)
    payload["hero"]["xpos"], payload["hero"]["ypos"] = x + 300, y - 200


def minutes(first, last):
    """Each second from first to last."""
    return list(range(first, last + 1))


def test_small_camps_cover_both_sides():
    teams = {team for team, _, _ in load_small_camps()}
    assert teams == {"radiant", "dire"}


def test_pull_is_said_by_the_own_small_camp_and_explained_once(payload):
    said = []
    engine = Engine([PullReminder(at(5), explain=True)], said.append)
    stand_at_small_camp(payload)
    play(MatchState(), payload, minutes(130, 260), engine)
    assert said == [PULL_EXPLAIN, PULL, PULL]  # 2:13, 3:13, 4:13


def test_pull_said_at_most_times_and_not_after_until(payload):
    said = []
    engine = Engine([PullReminder(at(4), explain=False, times=2)], said.append)
    stand_at_small_camp(payload)
    play(MatchState(), payload, minutes(130, 700), engine)
    assert said == [PULL, PULL]
    said.clear()
    engine = Engine([PullReminder(at(4), until=193)], said.append)
    play(MatchState(), payload, minutes(250, 400), engine)
    assert said == []


def test_no_pull_for_cores_unknown_position_or_away_from_own_camp(payload):
    said = []
    stand_at_small_camp(payload)
    for position in (1, 2, 3, 0):
        play(MatchState(), payload, minutes(130, 140), Engine([PullReminder(at(position))], said.append))
    play(MatchState(), payload, minutes(130, 140), Engine([PullReminder(None)], said.append))
    stand_at_small_camp(payload, team="dire")  # the player is radiant
    play(MatchState(), payload, minutes(130, 140), Engine([PullReminder(at(5))], said.append))
    payload["hero"]["xpos"], payload["hero"]["ypos"] = 0, 0
    play(MatchState(), payload, minutes(130, 140), Engine([PullReminder(at(5))], said.append))
    assert said == []


def test_no_pull_while_dead(payload):
    said = []
    stand_at_small_camp(payload)
    payload["hero"]["alive"] = False
    play(MatchState(), payload, minutes(130, 140), Engine([PullReminder(at(5))], said.append))
    assert said == []


def test_new_match_pulls_again(payload):
    said = []
    rule = PullReminder(at(5), explain=True, times=1)
    stand_at_small_camp(payload)
    play(MatchState(), payload, minutes(130, 140), Engine([rule], said.append))
    rule.reset()
    play(MatchState(), payload, minutes(130, 140), Engine([rule], said.append))
    assert said == [PULL_EXPLAIN, PULL_EXPLAIN]


def no_wards(payload):
    for key, item in payload["items"].items():
        if item.get("name", "").startswith("item_ward"):
            payload["items"][key] = {"name": "empty"}


def test_buy_ward_after_three_minutes_without_one_then_every_five(payload):
    said = []
    no_wards(payload)
    engine = Engine([BuyWardReminder(at(5))], said.append)
    state = MatchState()
    play(state, payload, minutes(0, 269), engine)
    assert said == []  # counted from 1:30
    play(state, payload, [270], engine)
    assert said == [BUY_WARD]
    play(state, payload, minutes(271, 569), engine)
    assert said == [BUY_WARD]
    play(state, payload, [570], engine)
    assert said == [BUY_WARD, BUY_WARD]


def test_holding_a_ward_anywhere_restarts_the_count(payload):
    said = []
    no_wards(payload)
    engine = Engine([BuyWardReminder(at(4))], said.append)
    state = MatchState()
    play(state, payload, minutes(200, 260), engine)
    payload["items"]["stash0"] = {"name": "item_ward_observer", "charges": 1}
    play(state, payload, minutes(261, 300), engine)
    payload["items"]["stash0"] = {"name": "empty"}
    play(state, payload, minutes(301, 480), engine)
    assert said == []
    play(state, payload, [481], engine)
    assert said == [BUY_WARD]


def test_buy_ward_only_for_known_supports(payload):
    said = []
    no_wards(payload)
    for rule in (BuyWardReminder(at(1)), BuyWardReminder(at(0)), BuyWardReminder(None)):
        play(MatchState(), payload, minutes(0, 600), Engine([rule], said.append))
    assert said == []


def test_build_follows_config_and_mode():
    assert [r.name for r in build({}, at(5))] == ["pull", "buy_ward"]
    assert build({"pull": {"enabled": False}, "buy_ward": {"enabled": False}}) == []
    pull, ward = build({"pull": {"until": 300}, "buy_ward": {"empty": 60}}, at(5), beginner=True)
    assert pull.until == 300 and pull.explain and ward.empty == 60
    assert not build({}, at(5))[0].explain


def test_defaults_match_the_shipped_config_and_experienced_mode_is_quiet():
    defaults = config._read_toml(config.DEFAULTS_FILE)
    pull, ward = build(defaults["reminders"], at(5))
    assert (pull.first, pull.until, pull.times) == (133, 553, 3)
    assert (ward.first, ward.empty, ward.every) == (90, 180, 300)
    for name in ("pull", "buy_ward"):
        assert not settings.mode_default(name, "experienced", defaults)
        assert settings.mode_default(name, "beginner", defaults)
