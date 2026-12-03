# Patch 7.42: what changed for low-bracket players

Patch 7.42 came out on 2026-11-18. This note picks the changes a Herald to
Ancient player should know about, says what the coach now does about each,
and lists what it could do next.

Source: the official 7.42 notes as published in dotaconstants
`build/patchnotes.json` (key `7_42`, dotaconstants 10.9.0, 2026-11-19),
read on 2026-12-03. Camp positions: gem-dota `camp_zones.json` (version 5,
`dota_patch` 7.42). Coverage: [Forbes, 2026-11-18](https://www.forbes.com/sites/mikestubbs/2026/11/18/dota-2-finally-gets-major-update-with-742-patch-notes/).

## Changed in the coach with this patch

| Change in 7.42 | What the coach does now |
|---|---|
| Neutral items: four tiers at 0:00, 15:00, 30:00, 50:00 (were five, at 5/15/25/35/60) | Tier reminders at the new times; the Madstone explanation now comes at the horn (`neutral-items.md`) |
| Twin Gates moved to the map rims; small flooded and medium stream camps moved; new Radigull, Odobenus, Eimermole and Ancient Ogre Seal camps | "Stack the camp" uses the 7.42 camp spots (`coach/data/camps_7_42.json`) |
| Revenant's Brooch is no longer in the shop (now a tier 3 neutral artifact) | Gone from the item list, so "what should I buy?" can't suggest it |
| New items: Berserker's Sabatons (Phase Boots + Armlet), Skypiercer (Halberd + Sange), Starforge (Meteor Hammer), Ristul's Devotion (Vladmir's), Caduceus (Force Staff + Phylactery), Bloodslinger | In the item list; owning the upgrade counts as owning the part; Sabatons count as boots |
| Price changes: Heaven's Halberd 3300 to 2400 (now Ogre Axe + Helm of Iron Will), Necronomicon 2050 to 2700, Sange/Yasha/Kaya 2100 to 2000, Butterfly 5450 to 5000 and others | Gold lines ("900 more gold for...") use the new prices |
| Meepo is now a Universal hero | Hero data updated |

## Worth telling a beginner (not built yet)

These are the changes most likely to change what a low-bracket player
should do. They are ideas for future reminders, each from the notes above.

- **Tormentor comes at 15:00, not 20:00, and drops more.** Every kill gives a
  Greater Horn of Battle (one use: a wave of mega creeps in every lane), and
  from the second kill an Aghanim's Shard. Its reflected damage starts lower
  (15%, was 35%). For a low-bracket team a 15:00 Tormentor is free value most
  games ignore. Idea: one line at 14:45, "Tormentor spawns at 15:00; take it
  as a team after a won fight."
- **Roshan comes back faster each time he dies** (base respawn one minute
  shorter per kill, down to five minutes). Late games will see more Aegis
  fights; the "think Roshan after a won fight" line could repeat after each
  Roshan kill the player hears about (GSI only reports the player's own Aegis,
  so the coach can't know every kill).
- **Dying costs less experience time.** Every hero gets 50 experience per
  minute from the horn, even while dead, and passive gold is a flat 90 per
  minute all game. Kills are worth more for low-level victims (100 + 10 per
  level, was 125 + 8 per level), so feeding a level-6 enemy support is cheaper
  than before but feeding a high-level carry costs more.
- **Pulling creeps far out of lane slows them** (up to 25% over 10 s), except
  pulls near the safe-lane tier 1. Supports in low brackets drag waves into
  the jungle a lot; the classic pull next to the tier 1 is unchanged.
- **Glyph has two charges** (6 minute recharge each) and no longer resets when
  a tower falls. A beginner can now use it twice to save towers.
- **Wisdom Shrines give less** (200, then 200 more per use, was 300 more), so
  they still matter, but a little less.
- **Invisibility Rune also hides you from True Sight** (like Smoke) while no
  enemy hero or building is near. Sentries won't find a rune-invisible hero
  walking in the jungle.
- **Wards and couriers take a fixed number of hits** (pip health). Any hero
  attack takes off one pip; melee heroes take two off a courier. Killing an
  enemy courier in lane is easier for melee heroes.
- **Heroes start with more health** (base 200, was 120) and gain less per
  Strength (20, was 22). Early kills take a little longer, so a level 1 or 2
  gank is less certain.
- **Spells and items hit softer**: most magic and pure spells deal less
  damage, and spell amplification, cast range and area items give less. A
  low-bracket nuker build (Kaya, Aether Lens) is weaker than in 7.41.
- **Late-game siege creeps come twice as often** (every 2.5 minutes from
  30:00), and melee creeps no longer increase at 30:00. Pushing high ground
  late is a bit easier.

## Data not refreshed here

The public OpenDota numbers bundled with the coach (hero win rates per medal,
popular items, GPM and last-hit benchmarks, medal brackets) are still from
7.41f: OpenDota's API isn't reachable from the cloud run. The win-rate file
is ignored for a new patch on its own; the others keep working with 7.41f
numbers until they are refreshed with `py -m coach refresh-hero-stats`,
`refresh-items`, `refresh-benchmarks` and `refresh-brackets`.
