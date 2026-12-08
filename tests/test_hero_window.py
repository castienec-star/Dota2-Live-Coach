from coach import hero_window as hw
from coach.benchmarks import Benchmarks, hero_pace
from coach.state import Snapshot


def test_mmr_window_in_rank_tiers():
    assert hw.tier_of(0) == 11 and hw.tier_of(154 * 12) == 33  # Crusader 3
    assert hw.window(3850) == (hw.tier_of(2850), hw.tier_of(4850))
    assert hw.mmr_of_medal("legend") == int(22.5 * 154) and hw.mmr_of_medal(None) is None


def _match(mid, hero, lh, gpm, kills):
    return {"match_id": mid, "duration": 40 * 60,
            "players": [{"hero_id": hero, "last_hits": lh, "gold_per_min": gpm, "kills": kills}]}


def test_sample_reads_only_games_with_the_hero_in_the_window():
    listed = [{"match_id": 3, "lobby_type": 7, "game_mode": 22, "duration": 2400, "start_time": 10,
               "radiant_team": [32, 1], "dire_team": [2]},
              {"match_id": 2, "lobby_type": 7, "game_mode": 22, "duration": 2400, "start_time": 10,
               "radiant_team": "5,6", "dire_team": "7"}]
    calls = []

    def get(path):
        calls.append(path)
        if path.startswith("/publicMatches"):
            return listed if "less_than" not in path else []
        return _match(3, 32, 200, 500, 10)

    found = hw.sample(get, 32, 41, 55, pause=0)
    assert found["last_hits_per_min"] == [5.0] and found["kills_per_min"] == [0.25]
    assert "/matches/2" not in calls and "min_rank=41&max_rank=55" in calls[0]


def test_window_is_read_in_the_background_then_used(tmp_path, monkeypatch):
    jobs = []
    listed = [{"match_id": 100 + i, "lobby_type": 7, "game_mode": 22, "duration": 2400, "start_time": 10,
               "radiant_team": [32], "dire_team": []} for i in range(hw.MIN_GAMES)]

    def get(path):
        if path.startswith("/constants/patch"):
            return None
        if path.startswith("/publicMatches"):
            return listed if "less_than" not in path else []
        return _match(1, 32, 160, 450, 8)

    monkeypatch.setattr(hw.time, "sleep", lambda s: None)
    window = hw.HeroWindow(tmp_path, get, {"riki": 32}, lambda: 3850, run=jobs.append)
    assert window.info("riki") is None and len(jobs) == 1
    jobs[0]()
    info = window.info("riki")
    assert info["games"] == hw.MIN_GAMES
    pace = hero_pace(Benchmarks(heroes={}), Snapshot(clock_time=1800, hero_name="npc_dota_hero_riki"), info["curves"])
    assert pace["last_hits"] == 120 and pace["gpm"] == 450 and pace["kills"] == 6
    again = hw.HeroWindow(tmp_path, None, {"riki": 32}, lambda: 3850)
    assert again.info("riki")["games"] == hw.MIN_GAMES  # kept on disk


def test_immortal_mmr_reaches_the_immortal_tier():
    assert hw.window(5800) == (hw.tier_of(4800), 80) and hw.tier_of(4800) == 72
