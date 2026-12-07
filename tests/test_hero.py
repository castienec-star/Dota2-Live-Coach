import pytest

from coach.items import load_items, lookup
from coach.rules import Engine
from coach.rules.hero import (
    AegisPush,
    Buyback,
    ItemReady,
    LowHealth,
    SkillPoint,
    WandCharges,
    WardReminder,
    WorthBuying,
    build,
    parse_builds,
)
from coach.state import MatchState


def run(rule, payload, steps):
    """Apply each step's changes to the payload, tick the clock, collect lines."""
    said = []
    engine = Engine([rule], said.append)
    state = MatchState()
    clock = payload["map"]["clock_time"]
    for step in steps:
        clock += step.pop("dt", 1)
        payload["map"]["clock_time"] = clock
        for path, value in step.items():
            section, key = path.split(".")
            payload[section][key] = value
        state.update(payload)
        engine(state)
    return said


def test_low_health_once_until_healed(payload):
    said = run(LowHealth(), payload, [
        {"hero.health": 1000},
        {"hero.health": 300},  # 22%, but still falling fast
        {"hero.health": 250},
        {"hero.health": 250},
        {"hero.health": 250},  # the burst is over: back off now
        {"hero.health": 240},
        {"hero.health": 1300, "dt": 30},
        {"hero.health": 330, "dt": 5},
        {"hero.health": 320},
    ])
    assert said == ["Low health, back off."] * 2


def test_no_back_off_while_health_is_falling_fast(payload):
    # Burst down to death: a warning a second before dying only distracts.
    said = run(LowHealth(), payload, [
        {"hero.health": 1300},
        {"hero.health": 900},
        {"hero.health": 500},
        {"hero.health": 200},
        {"hero.health": 0, "hero.alive": False},
    ])
    assert said == []


def test_go_heal_when_health_lingers_low(payload):
    payload["items"]["slot0"] = {"name": "item_tango", "charges": 3}
    steps = [{"hero.health": 500}]  # 36%: under 40, over the back off line
    steps += [{"hero.health": 500} for _ in range(10)]
    said = run(LowHealth(), payload, steps)
    assert said == ["You're at 36 percent health. Use your Tango before the next fight."]


def test_no_go_heal_while_still_taking_damage(payload):
    steps = [{"hero.health": 540 - 4 * i} for i in range(12)]  # slowly losing health
    said = run(LowHealth(), payload, steps)
    assert said == []


def test_low_health_silent_when_dead(payload):
    said = run(LowHealth(), payload, [{"hero.health": 0, "hero.alive": False}])
    assert said == []


def test_buyback_warns_when_gold_drops_under_cost(payload):
    payload["map"]["clock_time"] = 1900
    payload["hero"]["buyback_cost"] = 2000
    said = run(Buyback(), payload, [
        {"player.gold": 2500},
        {"player.gold": 1800},
        {"player.gold": 1700},
    ])
    assert said == ["You are under buyback gold. Buyback costs 2000."]


def test_buyback_quiet_early_or_on_cooldown(payload):
    payload["hero"]["buyback_cost"] = 2000
    payload["player"]["gold"] = 100
    assert run(Buyback(), payload, [{}]) == []  # 11:05, before 30:00
    payload["map"]["clock_time"] = 1900
    payload["hero"]["buyback_cooldown"] = 300
    assert run(Buyback(), payload, [{}]) == []


def test_skill_point_after_delay(payload):
    steps = [{"hero.level": 12}] + [{} for _ in range(12)]
    said = run(SkillPoint(), payload, [{}] + steps)
    assert said == ["Skill point unused."]


def test_skill_point_spent_in_time(payload):
    said = run(SkillPoint(), payload, [
        {},
        {"hero.level": 12},
        {"abilities.ability2": {"name": "antimage_counterspell", "level": 2}},
    ] + [{} for _ in range(15)])
    assert said == []


def test_skill_point_counts_talents(payload):
    said = run(SkillPoint(), payload, [
        {},
        {"hero.level": 12},
        {"hero.talent_1": True},
    ] + [{} for _ in range(15)])
    assert said == []


def test_skill_point_quiet_past_max_level(payload):
    payload["hero"]["level"] = 16
    said = run(SkillPoint(), payload, [{}, {"hero.level": 17}] + [{} for _ in range(15)])
    assert said == []


def test_item_ready_announces_next_unowned_item(payload):
    items = load_items()
    rule = ItemReady(parse_builds({"antimage": ["Power Treads", "Manta Style"]}, items))
    said = run(rule, payload, [
        {"player.gold": 3000},
        {"player.gold": 4700},
        {"player.gold": 4800},
    ])
    # Treads are already owned (sample inventory), so Manta is next.
    assert said == ["You have gold for Manta Style."]


def test_any_boots_count_for_the_builds_boots(payload):
    # The sample hero has Power Treads; a build's Arcane Boots are done.
    items = load_items()
    rule = ItemReady(parse_builds({"antimage": ["Arcane Boots", "Glimmer Cape"]}, items))
    said = run(rule, payload, [{"player.gold": 3000}])
    assert said == ["You have gold for Glimmer Cape."]


def test_boots_of_travel_still_come_on_top_of_other_boots(payload):
    items = load_items()
    rule = ItemReady(parse_builds({"antimage": ["Phase Boots", "Boots of Travel"]}, items))
    said = run(rule, payload, [{"player.gold": 5000}])
    assert said == ["You have gold for Boots of Travel."]


def test_an_upgrade_counts_as_owning_the_item(payload):
    payload["items"]["slot3"] = {"name": "item_hurricane_pike", "purchaser": 0, "can_cast": True}
    items = load_items()
    rule = ItemReady(parse_builds({"antimage": ["Force Staff", "Black King Bar"]}, items))
    said = run(rule, payload, [{"player.gold": 5000}])
    assert said == ["You have gold for Black King Bar."]


def test_item_ready_uses_default_build():
    items = load_items()
    rule = ItemReady(parse_builds({"default": ["blink"]}, items))
    assert rule.builds["default"][0].name == "Blink Dagger"


def test_support_without_build_uses_support_default(payload):
    from coach.heroes import HeroIndex

    builds = parse_builds({"default": ["Battle Fury"], "default_support": ["Glimmer Cape"]}, load_items())
    rule = ItemReady(builds, HeroIndex(), popular={})
    assert rule.build_for("crystal_maiden")[0].name == "Glimmer Cape"
    assert rule.build_for("antimage")[0].name == "Battle Fury"
    # Without hero roles every hero falls back to "default".
    assert ItemReady(builds, popular={}).build_for("crystal_maiden")[0].name == "Battle Fury"


def test_empty_hero_build_turns_reminder_off(payload):
    from coach.heroes import HeroIndex

    builds = parse_builds({"default": ["Battle Fury"], "pudge": []}, load_items())
    assert ItemReady(builds, HeroIndex(), popular={"pudge": [load_items()["item_blink"]]}).build_for("pudge") == []


def test_default_builds_name_real_heroes_and_items(tmp_path):
    from coach import config
    from coach.heroes import HeroIndex

    cfg = config.load(app_dir=tmp_path)
    keys = {h.key for h in HeroIndex().heroes.values()}
    assert {"default", "default_support"} <= set(cfg.builds)
    for hero, names in cfg.builds.items():
        # "spirit_breaker_pos3" is a build for one position of a hero.
        name = hero.rsplit("_pos", 1)[0] if hero[-1:].isdigit() and "_pos" in hero else hero
        assert name in keys | {"default", "default_support"}, f"no hero called {hero!r}"
        assert len(names) == len(set(names)), f"repeated item in the build for {hero}"
    # Fails loudly if a patch removes an item a build names.
    parse_builds(cfg.builds, load_items())


def test_top_low_bracket_picks_have_their_own_build(tmp_path):
    # The top 25 picks from Herald to Ancient (docs/strategy/low-bracket-meta.md)
    # get a hand-written build, not the popularity or role fallback.
    from coach import config

    builds = config.load(app_dir=tmp_path).builds
    for hero in (
        "shadow_shaman", "windrunner", "antimage", "earthshaker", "necrolyte",
        "crystal_maiden", "lina", "dragon_knight", "life_stealer", "phantom_lancer",
        "tidehunter", "lich", "sven",
        # ROADMAP item 20: the next most-picked heroes without a build.
        "rubick", "invoker", "techies", "skywrath_mage", "obsidian_destroyer", "undying",
        "hoodwink", "magnataur", "silencer", "spectre", "vengefulspirit", "furion",
        # ROADMAP item 21: the batch after that.
        "nevermore", "queenofpain", "jakiro", "faceless_void", "snapfire", "venomancer",
        "ancient_apparition", "dawnbreaker", "disruptor", "ursa", "dark_willow", "slardar",
        # ROADMAP item 22.
        "razor", "riki", "grimstroke", "night_stalker", "warlock", "shredder", "weaver",
        "dazzle", "winter_wyvern", "tinker", "storm_spirit", "ember_spirit",
        # ROADMAP item 23.
        "doom_bringer", "centaur", "templar_assassin", "monkey_king", "arc_warden",
        "death_prophet", "abyssal_underlord", "kunkka", "clinkz", "phoenix", "marci", "pugna",
    ):
        assert builds.get(hero), f"no build for {hero}"


def test_every_bundled_build_starts_with_boots(tmp_path):
    # The popularity fallback could start without boots (Necrophos began
    # with Radiance); a hand-written build never should.
    from coach import config
    from coach.rules.hero import BOOTS

    for hero, found in parse_builds(config.load(app_dir=tmp_path).builds, load_items()).items():
        assert found[0].key in BOOTS, f"the build for {hero} doesn't start with boots"


def test_default_builds_never_list_an_item_and_its_upgrade(tmp_path):
    from coach import config
    from coach.rules.hero import UPGRADES

    for hero, found in parse_builds(config.load(app_dir=tmp_path).builds, load_items()).items():
        keys = {i.key for i in found}
        for item in keys:
            assert not keys & set(UPGRADES.get(item, ())), f"{hero} lists {item} and its upgrade"


def test_harpoon_counts_as_the_builds_echo_sabre(payload):
    items = load_items()
    payload["hero"]["name"] = "npc_dota_hero_sven"
    payload["items"]["slot0"] = {"name": "item_harpoon"}
    rule = ItemReady(parse_builds({"sven": ["Echo Sabre", "Black King Bar"]}, items))
    from coach.state import Snapshot

    assert rule.next_item(Snapshot.from_payload(payload)).name == "Black King Bar"


def test_unknown_item_is_an_error():
    with pytest.raises(ValueError):
        parse_builds({"luna": ["Not An Item"]}, load_items())


def test_lookup_accepts_names_and_keys():
    items = load_items()
    assert lookup(items, "Black King Bar").key == "item_black_king_bar"
    assert lookup(items, "black_king_bar").cost == lookup(items, "item_black_king_bar").cost


def worth_buying(build, items=("Magic Wand", "stats"), **options):
    from coach.heroes import HeroIndex

    all_items = load_items()
    cheap = [i if i == "stats" else lookup(all_items, i) for i in items]
    return WorthBuying(parse_builds({"antimage": build}, all_items), HeroIndex(), cheap, **options)


def test_worth_buying_while_saving_for_a_big_item(payload):
    payload["items"]["slot2"] = {"name": "empty"}  # no wand
    said = run(worth_buying(["Black King Bar"]), payload, [{"player.gold": 600}])
    assert said == ["Buy a Magic Wand now, you'll get your Black King Bar later."]


def test_worth_buying_skips_owned_items_and_uses_hero_attribute(payload):
    # The sample hero already has a Magic Wand; Anti-Mage is agility.
    said = run(worth_buying(["Black King Bar"]), payload, [{"player.gold": 600}])
    assert said == ["Buy a Wraith Band now, you'll get your Black King Bar later."]


def test_worth_buying_once_per_item_with_cooldown(payload):
    payload["items"]["slot2"] = {"name": "empty"}
    said = run(worth_buying(["Black King Bar"]), payload, [
        {"player.gold": 600},
        {"player.gold": 600, "dt": 60},  # Magic Wand not bought, still in cooldown
        {"player.gold": 600, "dt": 200},
        {"player.gold": 600, "dt": 200},
    ])
    assert said == [
        "Buy a Magic Wand now, you'll get your Black King Bar later.",
        "Buy a Wraith Band now, you'll get your Black King Bar later.",
    ]


def test_worth_buying_quiet_when_big_item_is_close_or_cheap_one_unaffordable(payload):
    payload["items"]["slot2"] = {"name": "empty"}
    rule = worth_buying(["Black King Bar"])
    assert run(rule, payload, [{"player.gold": 3500}]) == []  # BKB is 550 away
    assert run(rule, payload, [{"player.gold": 300}]) == []  # can't afford a wand


def test_worth_buying_while_saving_for_boots(payload):
    # Every build starts with boots of 1500 gold or less: the early game,
    # when a wand helps most, must still get the suggestion.
    payload["items"]["slot0"] = payload["items"]["slot2"] = {"name": "empty"}
    payload["map"]["clock_time"] = 180
    said = run(worth_buying(["Power Treads", "Black King Bar"]), payload, [{"player.gold": 700}])
    assert said == ["Buy a Magic Wand now, you'll get your Power Treads later."]


def test_worth_buying_quiet_late_or_without_a_build(payload):
    payload["items"]["slot2"] = {"name": "empty"}
    payload["map"]["clock_time"] = 26 * 60
    assert run(worth_buying(["Black King Bar"]), payload, [{"player.gold": 600}]) == []
    payload["map"]["clock_time"] = 600
    assert run(worth_buying([]), payload, [{"player.gold": 600}]) == []


def lineup(*keys):
    from coach.heroes import HeroIndex

    index = HeroIndex()
    return lambda: [index.by_key(k) for k in keys]


def test_worth_buying_counters_the_told_enemy_lineup(payload):
    # The sample hero has a Magic Wand already: Raindrops come first.
    said = run(
        worth_buying(["Black King Bar"], enemies=lineup("lina", "lion", "axe")),
        payload,
        [{"player.gold": 600}],
    )
    assert said == ["Buy Infused Raindrops now: Lina and Lion do a lot of magic damage."]


def test_worth_buying_wand_against_one_spell_spammer(payload):
    payload["items"]["slot2"] = {"name": "empty"}
    said = run(worth_buying(["Black King Bar"], enemies=lineup("bristleback")), payload, [
        {"player.gold": 600},
        {"player.gold": 600, "dt": 200},
    ])
    # The wand is said once, with the reason, then the usual list goes on.
    assert said == [
        "Buy a Magic Wand now: Bristleback casts a lot of spells.",
        "Buy a Wraith Band now, you'll get your Black King Bar later.",
    ]


def test_worth_buying_without_lineup_counters_keeps_the_usual_items(payload):
    payload["items"]["slot2"] = {"name": "empty"}
    for enemies in (lineup(), lineup("axe", "sven")):
        said = run(worth_buying(["Black King Bar"], enemies=enemies), payload, [{"player.gold": 600}])
        assert said == ["Buy a Magic Wand now, you'll get your Black King Bar later."]


def test_worth_buying_counter_keeps_the_limits(payload):
    enemies = lineup("lina")
    # Owned, too late, or the big item is close: nothing.
    payload["items"]["slot3"] = {"name": "item_infused_raindrop"}
    assert run(worth_buying(["Black King Bar"], enemies=enemies), payload, [{"player.gold": 600}]) == [
        "Buy a Wraith Band now, you'll get your Black King Bar later."
    ]
    payload["items"]["slot3"] = {"name": "empty"}
    payload["map"]["clock_time"] = 26 * 60
    assert run(worth_buying(["Black King Bar"], enemies=enemies), payload, [{"player.gold": 600}]) == []
    payload["map"]["clock_time"] = 600
    assert run(worth_buying(["Black King Bar"], enemies=enemies), payload, [{"player.gold": 3500}]) == []


def test_worth_buying_raindrops_only_once_the_shop_sells_them(payload):
    payload["map"]["clock_time"] = 120
    rule = worth_buying(["Black King Bar"], enemies=lineup("lina"))
    said = run(rule, payload, [{"player.gold": 600}, {"player.gold": 600, "dt": 200}])
    assert said == [
        "Buy a Wraith Band now, you'll get your Black King Bar later.",
        "Buy Infused Raindrops now: Lina does a lot of magic damage.",
    ]


def test_worth_buying_no_raindrops_after_the_laning_stage(payload):
    payload["map"]["clock_time"] = 13 * 60
    said = run(worth_buying(["Black King Bar"], enemies=lineup("lina")), payload, [{"player.gold": 600}])
    assert said == ["Buy a Wraith Band now, you'll get your Black King Bar later."]


def test_cheap_counters_name_real_heroes_and_items():
    from coach.heroes import HeroIndex
    from coach.rules.hero import CHEAP_COUNTERS

    index, items = HeroIndex(), load_items()
    for counter in CHEAP_COUNTERS:
        assert counter.item in items
        for key in counter.heroes:
            assert index.by_key(key) is not None, key


def test_worth_buying_unknown_item_is_an_error():
    with pytest.raises(ValueError):
        build({"worth_buying": {"items": ["Not An Item"]}}, {"default": ["blink"]})


def test_wand_once_per_time_hurt(payload):
    # Sample wand has 14 charges; 412/1380 hp is about 30%.
    said = run(WandCharges(), payload, [
        {},
        {"dt": 40},
        {"hero.health": 1300},
        {"hero.health": 400, "dt": 31},
    ])
    assert said == ["Use your wand, 14 charges."] * 2


def test_wand_quiet_when_healthy(payload):
    assert run(WandCharges(), payload, [{"hero.health": 1300}]) == []


def test_ward_after_holding(payload):
    payload["items"]["slot3"] = {"name": "item_ward_observer", "can_cast": True, "charges": 1}
    said = run(WardReminder(), payload, [{} for _ in range(61)])
    assert said == ["Place your observer ward."]


def test_build_reads_config_switches():
    rules = build({"wand": {"enabled": False}, "low_health": {"below": 30}}, {})
    names = [r.name for r in rules]
    assert "wand" not in names and "item_ready" not in names
    low = next(r for r in rules if r.name == "low_health")
    assert low.below == 30


def test_default_config_builds(tmp_path):
    from coach import config

    cfg = config.load(app_dir=tmp_path)
    rules = build(cfg.reminders, cfg.builds)
    assert {r.name for r in rules} >= {
        "low_health", "buyback", "skill_point", "wand", "ward", "aegis", "item_ready", "worth_buying",
    }


def test_spirit_breaker_builds(tmp_path):
    from coach import config

    cfg = config.load(app_dir=tmp_path)
    ready = ItemReady(parse_builds(cfg.builds, load_items()))
    # Unknown position or 4: the roaming support build; 3: the core one.
    assert ready.build_for("spirit_breaker")[1].name == "Spirit Vessel"
    assert ready.build_for("spirit_breaker", 4)[1].name == "Spirit Vessel"
    assert ready.build_for("spirit_breaker", 3)[1].name == "Shadow Blade"


def test_aegis_push_once_then_runs_out_warning(payload):
    steps = [{}, {"items.slot5": {"name": "item_aegis"}}] + [{"items.slot5": {"name": "item_aegis"}} for _ in range(5)]
    steps += [{"items.slot5": {"name": "item_aegis"}, "dt": 240}, {"items.slot5": {"name": "item_aegis"}, "dt": 10}]
    said = run(AegisPush(), payload, steps)
    assert said == [AegisPush.PUSH, AegisPush.EXPIRING]


def test_aegis_said_again_for_the_next_one(payload):
    aegis = {"items.slot5": {"name": "item_aegis"}}
    gone = {"items.slot5": {"name": "empty"}}
    said = run(AegisPush(warn_after=0), payload, [dict(aegis), dict(gone), dict(aegis, dt=600), dict(aegis, dt=300)])
    assert said == [AegisPush.PUSH, AegisPush.PUSH]


def test_aegis_quiet_without_it(payload):
    assert run(AegisPush(), payload, [{}, {"dt": 300}]) == []
