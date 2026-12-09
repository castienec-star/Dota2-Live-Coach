import pytest

from coach.gsi_server import Coach
from coach.replay_review import DIED, PAUSED, ReplayReview, burst, numbers, spread, stage
from coach.speaker import HIGH, NORMAL
from coach.state import Snapshot


def replay(clock=240, health=800, alive=True, paused=False, last_hits=18, state="DOTA_GAMERULES_STATE_GAME_IN_PROGRESS"):
    return {
        "map": {"matchid": "1", "clock_time": clock, "paused": paused, "game_state": state},
        "player": {"team2": {"player0": {"accountid": "42", "team_name": "radiant", "gold": 900,
                                         "last_hits": last_hits}},
                   "team3": {"player5": {"accountid": "7", "team_name": "dire"}}},
        "hero": {"team2": {"player0": {"name": "npc_dota_hero_juggernaut", "health": health, "max_health": 1000,
                                       "alive": alive, "level": 5}},
                 "team3": {"player5": {"name": "npc_dota_hero_lion", "health": 500, "max_health": 600}}},
        "items": {"team2": {"player0": {"slot0": {"name": "item_magic_wand"}}}},
    }


class Rig:
    def __init__(self, mode="moments", replies=("You stayed too far up the lane at half health. Backing to the tower would have kept you alive.",)):
        self.now = 0.0
        self.said, self.asked, self.grabs = [], [], 0
        self.replies = list(replies)
        self.talking = False

        def ask(prompt, frames):
            self.asked.append((prompt, frames))
            return self.replies[min(len(self.asked), len(self.replies)) - 1]

        def grab():
            self.grabs += 1
            return f"frame{self.grabs}".encode()

        self.review = ReplayReview({42}, None, mode, ask, grab,
                                   lambda text, **kw: self.said.append((text, kw)),
                                   clock=lambda: self.now, run=lambda job: job(), busy=lambda: self.talking)
        self.coach = Coach("t")
        self.coach.replay = self.review
        self.coach.listeners.append(self.review)

    def send(self, payload, dt=1.0):
        self.now += dt
        return self.coach.handle(payload)

    def play(self, seconds, **kw):
        """The replay plays on: an update and a tick each second."""
        for _ in range(seconds):
            self.send(replay(clock=self.review.snap.clock_time + 1 if self.review.snap.clock_time else 240, **kw))
            self.review.tick()


def test_coach_sees_only_your_hero():
    rig = Rig()
    snap = rig.send(replay())
    assert snap.hero_name == "npc_dota_hero_juggernaut" and snap.gold == 900
    assert snap.team == "radiant"


def test_four_frames_a_second_and_a_burst_before_the_moment_goes_to_the_model():
    rig = Rig()
    rig.play(3)
    for _ in range(36):  # 9 more seconds, ticking four times a second
        rig.now += 0.25
        rig.review.tick()
    assert rig.grabs == 3 + 36
    rig.send(replay(clock=253, health=0, alive=False), dt=0.1)
    prompt, frames = rig.asked[-1]
    assert len(frames) == 8 and frames[-1] == b"frame39"
    assert frames[-5:] == [b"frame35", b"frame36", b"frame37", b"frame38", b"frame39"]  # the last 1.25 s, all of it
    assert "died at the end" in prompt and "laning stage" in prompt
    assert "juggernaut" in prompt and "lion" not in prompt
    assert rig.said[-1][1] == {"priority": HIGH, "max_delay": 30.0}


def test_paused_replay_takes_no_frames_but_is_talked_over():
    rig = Rig()
    rig.play(5)
    rig.send(replay(clock=245, paused=True))
    assert "paused" in rig.asked[-1][0]
    grabs = rig.grabs
    for _ in range(5):
        rig.now += 1
        rig.review.tick()
    assert rig.grabs == grabs


def test_fast_health_loss_is_a_moment():
    rig = Rig()
    rig.play(3)
    rig.send(replay(clock=243, health=300), dt=0.5)
    assert "lost a lot of health" in rig.asked[-1][0]


def test_continuous_looks_back_over_everything_since_last_time():
    rig = Rig(mode="continuous", replies=["You missed three last hits in a row there.",
                                          "Your wave pushed into their tower and you followed it."])
    rig.play(21)
    assert len(rig.asked) == 2  # every 10 s
    assert len(rig.asked[1][1]) == 8
    assert rig.said[0][1] == {"priority": NORMAL, "max_delay": 30.0}
    assert "Already covered earlier" in rig.asked[1][0]


def test_repeats_are_not_said_again():
    same = "You stayed in lane at half health with three enemies missing. Backing off would have saved you."
    rig = Rig(mode="continuous", replies=[same, same.replace("Backing off", "Going back")])
    rig.play(21)
    # The repeat is asked about once more, with a nudge, and still not said.
    assert len(rig.asked) == 3 and len(rig.said) == 1
    assert "only repeated a point" in rig.asked[2][0] and "only repeated" not in rig.asked[1][0]


def test_a_repeat_gets_one_more_try_for_a_new_point():
    old = "You stayed in lane at half health with three enemies missing. Backing off would have saved you."
    new = "Nice, you denied the ranged creep there. That costs their laner gold."
    rig = Rig(mode="continuous", replies=[old, old, new])
    rig.play(21)
    assert [t for t, _ in rig.said][-1].endswith("you denied the ranged creep there. That costs their laner gold.")


def test_no_new_look_while_the_coach_is_talking():
    rig = Rig(mode="continuous")
    rig.talking = True
    rig.play(25)
    assert rig.asked == []
    rig.talking = False
    rig.play(1)
    assert len(rig.asked) == 1


def test_skip_replies_are_not_said():
    rig = Rig(replies=["skip"])
    rig.play(2)
    assert rig.review.look(PAUSED)
    assert rig.said == []


def test_live_match_shuts_the_screen_and_isnt_coached():
    rig = Rig()
    rig.play(3)
    live = {"map": {"matchid": "2", "clock_time": 60}, "player": {"steamid": "76561197960265770", "gold": 600},
            "hero": {"name": "npc_dota_hero_axe"}}
    snap = rig.send(live)
    assert not rig.review.gate.open
    assert snap.hero_name == "npc_dota_hero_juggernaut"  # the live update was dropped
    grabs = rig.grabs
    assert not rig.review.look(DIED)
    rig.review.tick()
    assert rig.asked == [] and rig.grabs == grabs and not rig.review.frames


def test_unknown_hero_is_not_guessed():
    rig = Rig()
    rig.review.accounts = set()
    assert rig.send(replay()).hero_name is None
    rig.review.hero = "npc_dota_hero_lion"
    assert rig.send(replay()).hero_name == "npc_dota_hero_lion"


def test_rewinding_forgets_the_old_seconds():
    rig = Rig()
    rig.play(6)
    rig.send(replay(clock=100))
    assert not rig.review.frames


def test_numbers_and_stage():
    a = Snapshot(clock_time=230, hero_name="h", health=800, max_health=1000, last_hits=17, gold=500)
    b = Snapshot(clock_time=240, hero_name="h", health=300, max_health=1000, last_hits=17, gold=520, deaths=1,
                 alive=False)
    text = numbers([a, b])
    assert text.startswith("Totals at 4:00: 17 last hits, 0 denies, 0/1/0, net worth 520, 0 GPM, 0 XPM. "
                           "From 3:50 to 4:00: health 80% to 30%")
    assert "died" in text and "last hits," not in text.split("From")[1]  # no change in last hits, so none listed
    b.last_hits, b.denies = 22, 1
    assert "Totals at 4:00: 22 last hits, 1 denies" in numbers([a, b]) and "+5 last hits, +1 denies" in numbers([a, b])
    assert "laning stage" in stage(240) and "mid game" in stage(900) and stage(None) == ""
    assert spread(list(range(10)), 4) == [0, 3, 6, 9] and spread([1, 2], 4) == [1, 2]
    assert spread([1, 2, 3], 1) == [3] and spread([1, 2], 0) == []
    timed = [(t / 4, t) for t in range(40)]
    assert burst(timed, 8, 5, 8.75) == [0, 17, 34, 35, 36, 37, 38, 39]


def test_bad_mode():
    with pytest.raises(ValueError):
        ReplayReview(set(), None, "sometimes", None, lambda: None, print)


def test_improvised_item_advice_and_fake_kills_are_dropped():
    rig = Rig(mode="continuous", replies=[
        "You could have used the wand to farm creeps, gaining gold and experience.",
        "Staying near your creeps would have helped you get those early kills.",
        "You let the wave push to their tower and lost three last hits.",
    ])
    rig.play(31)
    assert len(rig.asked) == 3
    # Said with the game time of the moment it looked at, since the replay moved on.
    assert [text for text, _ in rig.said] == ["At 4:29, you let the wave push to their tower and lost three last hits."]
    assert "Items: magic wand." in rig.asked[0][0]  # the coach still sees the items


def test_wand_for_a_fight_is_fine():
    rig = Rig(mode="continuous", replies=["You went into the lotus fight at low health and never broke your wand. "
                                          "Those charges would have kept you alive."])
    rig.play(11)
    assert len(rig.said) == 1


def test_unused_wand_at_death_may_be_mentioned():
    rig = Rig(replies=["You died with fifteen wand charges. Breaking the wand in that fight would have saved you."])
    wand = {"slot0": {"name": "item_magic_wand", "charges": 15, "can_cast": True, "cooldown": 0}}
    for _ in range(5):
        p = replay(clock=(rig.review.snap.clock_time or 239) + 1)
        p["items"]["team2"]["player0"] = wand
        rig.send(p)
        rig.review.tick()
    rig.send(replay(clock=245, health=0, alive=False), dt=0.1)
    assert "still had ready: magic wand (15 charges)" in rig.asked[-1][0]
    assert len(rig.said) == 1


def test_regular_looks_rotate_what_to_look_at():
    rig = Rig(mode="continuous", replies=["You missed two denies.", "You trade badly into their support.",
                                          "Your wave met under their tower."])
    rig.play(31)
    focuses = [p.split("This time, look most at: ")[1].split(".")[0] for p, _ in rig.asked]
    assert len(set(focuses)) == 3


def test_quiet_looks_leave_a_note(caplog):
    rig = Rig(mode="continuous", replies=["skip"])
    with caplog.at_level("INFO"):
        rig.play(11)
    assert "nothing stood out" in caplog.text


def test_replay_review_shows_matching_lessons():
    from coach.lessons import Lesson

    rig = Rig(mode="continuous")
    rig.review.lessons = [Lesson("Lane at 4:00", "He stayed near his creeps", "Safe from ganks",
                                 "Stand behind your creep wave", "laning", ["positioning", "last hits"])]
    rig.play(11)
    assert "A real coach's lessons" in rig.asked[0][0] and "He stayed near his creeps" in rig.asked[0][0]


def test_the_coach_also_praises_what_went_well():
    from coach.replay_review import REASONS, REGULAR, SYSTEM

    assert "did something well" in SYSTEM
    assert "denied the ranged creep" in SYSTEM
    assert "did well" in REASONS[REGULAR]


def test_a_spoken_question_is_answered_from_the_last_seconds():
    rig = Rig(replies=("You pulled the creeps well there and denied the ranged one.",
                       "Yes, back to the tower would have been safer."))
    assert rig.review.question("how did I do?") == "Open a replay first, then ask me about it."
    rig.play(5)
    first = len(rig.asked)
    reply = rig.review.question("was that deny good?")
    prompt, frames = rig.asked[first]
    assert "The player asks: was that deny good?" in prompt and frames
    assert reply == rig.replies[min(first + 1, 2) - 1]
    rig.review.question("and then?")
    assert "- Player: was that deny good?" in rig.asked[-1][0]
    assert not rig.review._busy


def test_a_question_the_frames_cant_answer():
    rig = Rig(replies=("skip",))
    rig.play(3)
    assert rig.review.question("where was their mid?") == (
        "I can't tell from these frames. Pause on the moment and ask again."
    )


def test_copied_old_points_are_cut():
    rig = Rig()
    rig.review.recent.append("You gained 5 last hits and denied 1 creep, which is good. Keep farming.")
    glued = ("You gained 5 last hits and denied 1 creep, which is good. Keep farming. | You should have "
             "pulled the creeps back toward your tower.")
    assert rig.review.fresh(glued) == ""  # only the old point before the "|"
    mixed = "You gained 5 last hits and denied 1 creep, which is good. Then you walked into their tower range."
    assert rig.review.fresh(mixed) == "Then you walked into their tower range."


def test_a_sentence_said_twice_in_one_reply_is_said_once():
    rig = Rig()
    twice = "Nice deny on the ranged creep. Then you stood too close. Nice deny on the ranged creep."
    assert rig.review.fresh(twice) == "Nice deny on the ranged creep. Then you stood too close."


def test_pace_line_compares_farm_with_public_games():
    from coach.__main__ import replay_pace
    from coach.benchmarks import Benchmarks

    snap = Snapshot(clock_time=480, hero_name="npc_dota_hero_riki", last_hits=27, gpm=380, xpm=420)
    line = replay_pace(Benchmarks())(snap)
    assert line.startswith("Public Riki games have about") and "the player has 27, 380 GPM, 0 kills" in line
    assert replay_pace(Benchmarks())(Snapshot(clock_time=30, hero_name="npc_dota_hero_riki")) == ""


def test_a_broken_comparison_doesnt_stop_a_look():
    rig = Rig()
    rig.review.pace = lambda snap: 1 / 0
    rig.play(3)
    assert rig.review._pace(rig.review.snap) == ""


def test_the_style_example_is_never_said():
    rig = Rig()
    copied = ("There you stayed at half health with three of them missing from the map. "
              "Then you walked under their tower.")
    assert rig.review.fresh(copied) == "Then you walked under their tower."


def test_a_misheard_wake_word_or_copied_example_isnt_an_answer():
    rig = Rig(replies=("You stayed at half health with three of them missing from the map.",))
    rig.play(3)
    assert rig.review.question("a star coach") == "Yes? Ask me about this moment."
    assert not rig.asked[3:]  # the model wasn't asked
    assert rig.review.question("what did I do wrong there?") == (
        "I can't tell from these frames. Pause on the moment and ask again."
    )


def test_big_models_get_fewer_frames():
    rig = Rig()
    rig.review.frames_per_look, rig.review.burst_frames = 4, 3
    rig.play(12)
    rig.send(replay(clock=252, health=0, alive=False), dt=0.1)
    assert len(rig.asked[-1][1]) == 4


def test_an_important_moment_says_to_go_back_to_it():
    rig = Rig(replies=("IMPORTANT: You denied the ranged creep by pulling aggro. Great lane control.",))
    rig.play(3)
    rig.review.look("regular")  # guided pauses off (the default): just the time
    assert rig.said[-1][0] == "At 4:02, you denied the ranged creep by pulling aggro. Great lane control."
    rig.review.guided = True
    rig.review.recent.clear()
    rig.review.look("regular")
    assert rig.said[-1][0] == ("Pause the replay and go back to 4:02. "
                               "You denied the ranged creep by pulling aggro. Great lane control.")
    assert rig.review.look("regular") is False  # waits for the player to go back
    rig.send(replay(clock=200))  # rewound
    assert rig.review._hold_until is None


def test_a_mistake_without_its_fix_is_not_said():
    from coach.replay_review import ReplayReview
    # Castien's replay test: the "backing off" half was an old point, and
    # "you stood too close ... vulnerable" alone made no sense.
    reply = ("You stood too close to the enemy creeps and took their aggro. "
             "Backing off to your own creeps would have kept you safe.")
    assert ReplayReview.lost_fix(reply, "You stood too close to the enemy creeps and took their aggro.")
    assert not ReplayReview.lost_fix(reply, "Backing off to your own creeps would have kept you safe.")
    assert not ReplayReview.lost_fix("Nice deny on the creep. Then you stood too close. Nice deny on the creep.",
                                     "Nice deny on the creep. Then you stood too close.")


def test_the_prompt_asks_for_a_concrete_cause():
    from coach.replay_review import SYSTEM
    assert "creep aggro" in SYSTEM and "vulnerable" in SYSTEM and "enemy tower range" in SYSTEM


def _prepared_rig(tmp_path, prepare, replies=("IMPORTANT: You walked past your creeps at low health. Staying behind them would have saved you.",), guided=False):
    from coach.replay_notes import Notes
    rig = Rig(replies=replies)
    rig.review = ReplayReview({42}, None, "moments", rig.review.ask, rig.review.grab,
                              lambda text, **kw: rig.said.append((text, kw)), clock=lambda: rig.now,
                              run=lambda job: job(), busy=lambda: rig.talking,
                              notes=Notes(tmp_path), prepare=prepare, guided=guided)
    rig.coach.replay = rig.review
    rig.coach.listeners[-1] = rig.review
    return rig


def test_preparing_saves_comments_by_game_time_and_says_nothing(tmp_path):
    from coach.replay_notes import Notes
    rig = _prepared_rig(tmp_path, prepare=True)
    rig.talking = True  # nothing waits for the voice while preparing
    rig.play(5)
    rig.send(replay(clock=246, health=0, alive=False), dt=0.1)
    assert rig.asked and rig.said == []
    notes = Notes(tmp_path).load("1")
    assert [(n.at, n.reason, n.important) for n in notes] == [(246, DIED, True)]
    assert notes[0].text.startswith("You walked past")


def test_the_review_says_prepared_comments_on_time_without_looking(tmp_path):
    from coach.replay_notes import Note, Notes
    Notes(tmp_path).add("1", Note(250, DIED, "You walked past your creeps.", True))
    Notes(tmp_path).add("1", Note(300, "regular", "Nice deny on the ranged creep.", False))
    rig = _prepared_rig(tmp_path, prepare=False, guided=True)
    rig.play(9)  # 240..248
    assert rig.said == []
    rig.play(3)  # reaches 250
    assert rig.said[-1][0] == "Pause the replay here. You walked past your creeps."
    rig.send(replay(clock=245), dt=1)  # rewound before it: said again when reached
    rig.play(70)
    assert [t for t, _ in rig.said].count("Pause the replay here. You walked past your creeps.") == 2
    assert rig.said[-1] == ("Nice deny on the ranged creep.", {"priority": NORMAL, "max_delay": 15})
    assert rig.asked == []  # no live looks with prepared comments
    rig.send(replay(clock=200), dt=1)
    rig.send(replay(clock=400), dt=1)  # a jump far past them: not said late
    assert len(rig.said) == 3


def test_replay_window_passes_prepare(tmp_path):
    from coach.replay_api import ReplayApi
    started = []

    class Proc:
        running = True
        def __init__(self, args): started.append(args)
        def start(self): pass
        def stop(self): pass
        def poll(self): return []

    api = ReplayApi(tmp_path, process=Proc, installed=lambda m, u: True, trained=lambda u: [])
    try:
        api.start({"prepare": True})
    except Exception:
        pass
    assert "--prepare" in started[0]


def test_own_net_worth_is_dotas_or_gold_plus_items():
    from coach.replay_review import net_worth
    from coach.state import Item
    snap = Snapshot(gold=300, items=[Item("slot0", "item_magic_wand", 5, True, 0)])
    assert net_worth(snap) > 300
    assert net_worth(Snapshot(gold=300, net_worth=4200)) == 4200
    assert Snapshot.from_payload({"player": {"net_worth": 4200}}).net_worth == 4200


def test_mumbled_filler_is_not_a_question():
    rig = Rig()
    rig.play(3)
    assert rig.review.question("Mhm. Mhm. Mhm. Mhm. Mhm") == "Yes? Ask me about this moment."
    assert rig.asked == []


def test_the_net_worth_panel_comes_from_the_spectator_data():
    from coach.replay_review import net_worth_board
    payload = replay()
    payload["player"]["team2"]["player0"]["net_worth"] = 4490
    payload["player"]["team2"]["player1"] = {"net_worth": 6222}
    payload["player"]["team3"]["player5"]["net_worth"] = 4936
    line = net_worth_board(payload, ("team2", "player0"))
    assert line.startswith("Net worth panel: the player has 4490, 3 of 3 heroes; their team 10712 against 4936 (+5776)")
    assert net_worth_board(replay(), ("team2", "player0")) == ""
    rig = Rig()
    rig.send(payload)
    assert "Net worth panel" in rig.review.board


def test_the_first_replay_update_is_saved_once(tmp_path):
    import json
    rig = Rig()
    rig.review.sample = tmp_path / "logs" / "sample.json"
    rig.send(replay(clock=240))
    rig.send(replay(clock=300))
    assert json.loads((tmp_path / "logs" / "sample.json").read_text())["map"]["clock_time"] == 240


def test_a_kill_is_talked_over_and_a_jump_ahead_drops_old_frames():
    from coach.replay_review import KILL
    rig = Rig()
    rig.play(15)
    payload = replay(clock=256)
    payload["player"]["team2"]["player0"]["kills"] = 1
    rig.send(payload)
    assert KILL in rig.asked[-1][0] or "got a kill" in rig.asked[-1][0]
    rig.send(replay(clock=400))
    assert not rig.review.frames


def test_an_unfinished_sentence_is_not_said():
    from coach.replay_review import finished
    assert finished("You walked into their tower range. Better: disengage and fall back to your tower when you") == \
        "You walked into their tower range."
    assert finished("Better: fall back to your") == ""
    assert finished("Nice kill.") == "Nice kill."


def test_thanks_gets_youre_welcome_without_the_model():
    rig = Rig()
    rig.play(3)
    assert rig.review.question("Thank you") == "You're welcome."
    assert rig.asked == []


def test_a_sentence_pointing_back_at_a_cut_one_goes_too():
    old = "You were far behind in last hits at this minute."
    rig = Rig(mode="continuous", replies=[f"{old} That's a 25% farm deficit. Then you walked into their tower range alone."])
    rig.review.recent.append(old)
    rig.play(21)
    assert rig.said and "That's" not in rig.said[-1][0] and "tower range" in rig.said[-1][0]


def test_earlier_points_are_topics_and_the_retry_is_more_varied():
    from coach.replay_review import topic
    assert topic("At 18:31, you used Blink Strike to jump on their support and got the kill.") == \
        "you used Blink Strike to jump on ..."
    temps = []
    rig = Rig()
    old = "You walked up the river alone without vision and their support saw you coming."
    rig.review.recent.append(old)

    def ask(prompt, frames, temperature=0.4):
        temps.append(temperature)
        assert old not in prompt
        return old
    rig.review.ask = ask
    rig.play(3)
    rig.review.look("regular")
    assert temps == [0.4, 0.8]


def test_the_team_net_worth_lead_change_goes_into_the_next_look():
    payload = replay()
    payload["player"]["team2"]["player0"]["net_worth"] = 5000
    payload["player"]["team3"]["player5"]["net_worth"] = 4000
    rig = Rig(mode="continuous")
    rig.send(payload)
    rig.review._lead_change()  # the first look
    payload["player"]["team3"]["player5"]["net_worth"] = 7000
    rig.send(payload)
    assert rig.review._lead_change() == "Since the last look, the team's net worth lead went from +1000 to -2000."


def test_only_items_and_spells_that_went_on_cooldown_were_used():
    from coach.replay_review import used_line
    from coach.state import Ability, Item
    a = Snapshot(items=[Item("slot0", "item_manta", None, True, 0)],
                 abilities=[Ability("riki_blink_strike", 4, True, 0, False)])
    b = Snapshot(items=[Item("slot0", "item_manta", None, True, 0)],
                 abilities=[Ability("riki_blink_strike", 4, True, 7, False)])
    assert used_line([a, b]) == "Used in these seconds: blink strike. Never say they used any other item or spell."
    assert used_line([a, a]).startswith("No item or spell was used")


def test_a_kill_seen_again_after_a_rewind_is_not_talked_over_twice():
    rig = Rig()
    rig.play(15)
    killed = replay(clock=256)
    killed["player"]["team2"]["player0"]["kills"] = 1
    rig.send(killed)
    asked = len(rig.asked)
    rig.send(replay(clock=240))  # rewound
    rig.now += 20
    rig.send(replay(clock=255))
    killed["map"]["clock_time"] = 256
    rig.send(killed)
    assert len(rig.asked) == asked


def test_timeline_measures_the_reaction_time():
    from coach.replay_review import timeline
    from coach.state import Ability
    spell = lambda cd: [Ability("riki_blink_strike", 4, True, cd, False)]  # noqa: E731
    history = [
        (0.0, Snapshot(health=1000, max_health=1000, abilities=spell(0))),
        (1.0, Snapshot(health=600, max_health=1000, abilities=spell(0))),
        (2.5, Snapshot(health=550, max_health=1000, abilities=spell(7))),
    ]
    events = timeline(history, now=3.0)
    assert events[0] == "2.0 s: health 100% to 60%" and "0.5 s: used blink strike" in events
    assert events[-1] == "Reaction time: 1.5 s from the first hit to the first spell or item"


def test_an_in_depth_look_uses_more_frames_a_longer_answer_and_the_timeline():
    rig = Rig()
    calls = []

    def ask(prompt, frames, num_predict=120):
        calls.append((prompt, frames, num_predict))
        return ("Reaction time: you blinked away in under a second. Decision making: diving their tower was "
                "too greedy. Abilities: good Smoke Screen. Items: no item used. To improve: wait for your team.")
    rig.review.ask = ask
    rig.play(25)
    reply = rig.review.question("analyze this moment in depth")
    prompt, frames, words = calls[-1]
    assert len(frames) == 12 and words == 380 and "five short parts" in prompt
    assert reply.startswith("Reaction time:") and rig.said[-1][0] == "Let me look at this moment in depth."


def test_the_window_button_asks_for_an_in_depth_look(tmp_path):
    rig = Rig()
    rig.review.deep_file = tmp_path / "replay_deep.request"
    asked = []
    rig.review.deep = lambda: asked.append(True)
    rig.play(2)
    rig.review.deep_file.write_text("1")
    rig.review.tick()
    import time as _t
    _t.sleep(0.05)
    assert asked and not rig.review.deep_file.exists()
