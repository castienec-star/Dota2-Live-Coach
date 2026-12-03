"""Situational items: what to buy now, from how your game is going and the
enemy heroes you told the coach about.

The enemy lineup only comes from you (the start-of-game questions or typed
picks), and so do the in-match answers (how your lane went, who gives you
trouble, whether their carry farms freely, who wins fights); the coach never
looks anything up. Enemy items count only when the player said they saw
them (coach/enemy_items.py); enemy positions and net worth are never used.
See docs/strategy/situational-items.md for where each rule comes from.
"""

from __future__ import annotations

from dataclasses import dataclass

from .benchmarks import Verdict
from .game_questions import Notes
from .heroes import HeroInfo
from .items import ItemInfo
from .state import Snapshot


@dataclass(frozen=True)
class Threat:
    reason: str  # said after the hero names, e.g. "do a lot of magic damage"
    heroes: frozenset[str]  # hero keys
    items: dict[str, str]  # role ("core", "offlane", "support") -> item key
    least: int = 1  # how many enemies with it before it is worth an item


def _keys(text: str) -> frozenset[str]:
    return frozenset(text.split())


# In the order they are checked; the first one a role has an item for wins.
THREATS = [
    Threat(
        "can turn invisible",
        _keys("riki clinkz bounty_hunter weaver nyx_assassin mirana treant sand_king"),
        {"core": "item_dust", "offlane": "item_dust", "support": "item_ward_sentry"},
    ),
    Threat(
        "dodge your attacks",
        _keys("phantom_assassin windrunner brewmaster"),
        {"core": "item_monkey_king_bar"},
    ),
    Threat(
        "make illusions",
        _keys("phantom_lancer naga_siren chaos_knight terrorblade meepo"),
        {"core": "item_maelstrom", "offlane": "item_maelstrom"},
    ),
    Threat(
        "heal a lot",
        _keys(
            "huskar alchemist necrolyte abaddon life_stealer oracle omniknight witch_doctor"
            " dazzle shredder"
        ),
        {"core": "item_skadi", "offlane": "item_spirit_vessel", "support": "item_spirit_vessel"},
    ),
    Threat(
        "do a lot of magic damage",
        _keys(
            "lina lion zuus leshrac skywrath_mage queenofpain tinker necrolyte pugna"
            " death_prophet ogre_magi witch_doctor jakiro lich invoker storm_spirit puck"
            " nyx_assassin nevermore huskar sand_king keeper_of_the_light ember_spirit"
            " phoenix disruptor grimstroke muerta snapfire"
        ),
        {"core": "item_black_king_bar", "offlane": "item_pipe", "support": "item_glimmer_cape"},
        least=2,
    ),
    Threat(
        "have a lot of stuns",
        _keys(
            "lion shadow_shaman earthshaker sand_king tidehunter magnataur enigma faceless_void"
            " bane legion_commander doom_bringer batrider axe centaur slardar sven"
            " dragon_knight ogre_magi crystal_maiden witch_doctor jakiro kunkka mars"
            " primal_beast spirit_breaker chaos_knight skeleton_king pudge"
        ),
        {"core": "item_black_king_bar", "offlane": "item_black_king_bar", "support": "item_force_staff"},
        least=2,
    ),
    Threat(
        "hit hard with attacks",
        _keys(
            "phantom_assassin sven troll_warlord ursa slark juggernaut skeleton_king drow_ranger"
            " sniper luna faceless_void medusa life_stealer monkey_king chaos_knight"
            " templar_assassin clinkz riki bloodseeker weaver phantom_lancer terrorblade"
        ),
        {"offlane": "item_blade_mail", "support": "item_ghost"},
        least=2,
    ),
]

@dataclass(frozen=True)
class ItemThreat:
    """Enemy items the player told the coach about, and what answers them."""

    enemy_items: frozenset[str]  # item keys
    items: dict[str, str]  # role ("core", "offlane", "support") -> item key


# Checked before the hero threats: an item the player saw beats a guess from
# the hero. In this order; see docs/strategy/situational-items.md.
ITEM_THREATS = [
    ItemThreat(
        # Saves and escapes: Nullifier dispels Ghost Scepter, Glimmer Cape and
        # Lotus Orb, and mutes the target so it can't press Force Staff or Eul's.
        _keys(
            "item_ghost item_glimmer_cape item_force_staff item_hurricane_pike item_cyclone"
            " item_wind_waker item_lotus_orb"
        ),
        {"core": "item_nullifier"},
    ),
    ItemThreat(_keys("item_butterfly"), {"core": "item_monkey_king_bar"}),
    ItemThreat(
        _keys("item_invis_sword item_silver_edge"),
        {"core": "item_dust", "offlane": "item_dust", "support": "item_ward_sentry"},
    ),
    ItemThreat(
        _keys("item_mekansm item_guardian_greaves item_holy_locket item_satanic"),
        {"core": "item_skadi", "offlane": "item_spirit_vessel", "support": "item_spirit_vessel"},
    ),
]

# When you are behind and no threat calls for something, buy to stay alive.
DEFENSIVE = {
    "core": ["item_black_king_bar"],
    "offlane": ["item_black_king_bar", "item_blade_mail"],
    "support": ["item_glimmer_cape", "item_force_staff"],
}

# When your build list is done and nothing else calls for an item: strong
# late-game items for the role, so the coach still names one.
LATE = {
    "core": ["item_black_king_bar", "item_sphere", "item_ultimate_scepter"],
    "offlane": ["item_black_king_bar", "item_pipe", "item_crimson_guard", "item_shivas_guard"],
    "support": ["item_glimmer_cape", "item_force_staff", "item_ghost", "item_aeon_disk"],
}
BUILD_DONE = "your build list is done"

# Items that already hold a cheaper one, so owning them counts as owning it.
UPGRADES = {
    "item_maelstrom": ("item_mjollnir", "item_gungir"),
    "item_ghost": ("item_ethereal_blade",),
    "item_force_staff": ("item_hurricane_pike", "item_caduceus"),
    "item_ward_sentry": ("item_ward_dispenser",),
}


@dataclass(frozen=True)
class Pick:
    item: ItemInfo
    reason: str  # "" when it isn't about the enemy heroes


def role(position: int, support: bool) -> str:
    """"core" for positions 1 and 2, "offlane" for 3, "support" for 4 and 5;
    while the position isn't known, support or core from the hero."""
    if position == 3:
        return "offlane"
    return "support" if support else "core"


def owns(snap: Snapshot, key: str) -> bool:
    return any(snap.has_item(k) for k in (key, *UPGRADES.get(key, ())))


def _names(heroes: list[HeroInfo]) -> str:
    names = [h.name for h in heroes[:2]]
    return " and ".join(names)


def _wanted(threat: Threat, role_name: str, snap: Snapshot, items: dict[str, ItemInfo]) -> str | None:
    key = threat.items.get(role_name)
    if key is None or owns(snap, key) or key not in items:
        return None
    return key


def against(
    enemies: list[HeroInfo],
    role_name: str,
    snap: Snapshot,
    items: dict[str, ItemInfo],
    trouble: HeroInfo | None = None,
) -> Pick | None:
    """The first threat in the enemy lineup with an item for your role that
    you don't own yet. The hero giving you the most trouble comes first, and
    one is enough for any threat."""
    if trouble is not None:
        for threat in THREATS:
            key = _wanted(threat, role_name, snap, items)
            if trouble.key in threat.heroes and key is not None:
                return Pick(items[key], f"{trouble.name} {_singular(threat.reason)}")
    for threat in THREATS:
        found = [h for h in enemies if h.key in threat.heroes]
        key = threat.items.get(role_name)
        if len(found) < threat.least or key is None or owns(snap, key) or key not in items:
            continue
        verb = threat.reason if len(found) > 1 else _singular(threat.reason)
        return Pick(items[key], f"{_names(found)} {verb}")
    return None


def against_items(
    enemy_items: dict[HeroInfo, tuple[ItemInfo, ...]],
    role_name: str,
    snap: Snapshot,
    items: dict[str, ItemInfo],
) -> Pick | None:
    """A counter to the enemy items the player told the coach about, e.g.
    Nullifier because "Lion has Glimmer Cape and Force Staff"."""
    for threat in ITEM_THREATS:
        key = threat.items.get(role_name)
        if key is None or owns(snap, key) or key not in items:
            continue
        seen = [
            (hero, [i.name for i in held if i.key in threat.enemy_items])
            for hero, held in enemy_items.items()
        ]
        seen = [(hero, names) for hero, names in seen if names][:2]
        if seen:
            why = " and ".join(f"{hero.name} has {' and '.join(names)}" for hero, names in seen)
            return Pick(items[key], why)
    return None


def _singular(reason: str) -> str:
    """"do a lot of magic damage" -> "does a lot of magic damage"."""
    verb, _, rest = reason.partition(" ")
    verb = {"do": "does", "have": "has", "can": "can"}.get(verb, verb + "s")
    return f"{verb} {rest}"


def struggling(verdict: Verdict | None, notes: Notes | None) -> str | None:
    """Why you should buy to stay alive, or None. "" when the verdict says
    you're behind. Your own numbers beat what you said earlier, so when they
    say you're ahead, the answers don't count; how your lane went only counts
    while there is no verdict."""
    if verdict is not None and verdict.kind == "behind":
        return ""
    if notes is None or (verdict is not None and verdict.kind == "ahead"):
        return None
    if notes.fights == "lost":
        return "your team is losing fights"
    if notes.carry_free:
        return "their carry is farming freely"
    if notes.lane == "lost" and verdict is None:
        return "your lane was hard"
    return None


def defensive(snap: Snapshot, role_name: str, items: dict[str, ItemInfo], reason: str = "") -> Pick | None:
    """The first defensive item for your role you don't own yet."""
    for key in DEFENSIVE[role_name]:
        if not owns(snap, key) and key in items:
            return Pick(items[key], reason)
    return None


def late(snap: Snapshot, role_name: str, items: dict[str, ItemInfo]) -> Pick | None:
    """The first late-game item for your role you don't own yet, for when
    your build list is done."""
    for key in LATE[role_name]:
        if not owns(snap, key) and key in items:
            return Pick(items[key], BUILD_DONE)
    return None


def recommend(
    snap: Snapshot,
    verdict: Verdict | None,
    enemies: list[HeroInfo],
    role_name: str,
    items: dict[str, ItemInfo],
    next_item: ItemInfo | None,
    notes: Notes | None = None,
) -> Pick | None:
    """What to buy now. A counter to enemy items you told the coach about
    comes first, then a threat from the enemy lineup (the trouble hero before
    the others); when you are behind or told the coach the game is going
    badly, a defensive item; otherwise the next item on your build, or once
    that is done, a late-game item for your role."""
    pick = against_items(notes.enemy_items, role_name, snap, items) if notes else None
    if pick is not None:
        return pick
    pick = against(enemies, role_name, snap, items, notes.trouble if notes else None)
    if pick is not None:
        return pick
    reason = struggling(verdict, notes)
    if reason is not None and (pick := defensive(snap, role_name, items, reason)) is not None:
        return pick
    if next_item is not None:
        return Pick(next_item, "")
    return late(snap, role_name, items)


def spoken(pick: Pick | None, verdict: Verdict | None, snap: Snapshot) -> str:
    """One or two short sentences: the verdict, then the item and why."""
    parts = []
    if verdict is not None:
        minutes = f"{verdict.minute} minutes"
        parts.append(
            {
                "ahead": f"You're ahead for {minutes}.",
                "even": f"You're about even for {minutes}.",
                "behind": f"You're behind for {minutes}.",
            }[verdict.kind]
        )
    if pick is None:
        parts.append("You own every item I would suggest. Keep gold for buyback.")
    else:
        item = pick.item
        if snap.gold >= item.cost:
            buy = f"Buy {item.name} now"
        else:
            buy = f"Get {item.name} next, {item.cost - snap.gold} more gold"
        if pick.reason:
            buy += f": {pick.reason}"
        elif verdict is not None and verdict.kind == "behind":
            buy += " to stay alive"
        parts.append(buy + ".")
    return " ".join(parts)
