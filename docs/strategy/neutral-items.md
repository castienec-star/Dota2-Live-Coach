# Neutral item tiers

Backs the neutral item reminder (`NeutralTierReminder` in
`coach/rules/timers.py`, ROADMAP item 7). Uses only the game clock.

## How neutral items work now

Neutral items are no longer dropped or bought. Cleared jungle camps drop
Madstone (2 to the hero who kills a regular camp and 1 to a random ally;
large camps give 3 and 2). When you have enough Madstone for the next tier,
a sound plays and the Madstone counter in the HUD flashes; clicking it shows
four artifacts (an active or passive item) and four enchantments (passive
stats) to pick from. A new tier replaces the old item, and tiers are crafted
in order.

How much Madstone you can hold is capped by game time, which is what makes
each tier "open". Patch 7.42 cut the tiers from five to four and opens the
first one at the horn:

| Tier | Opens (normal) |
|---|---|
| 1 | 0:00 |
| 2 | 15:00 |
| 3 | 30:00 |
| 4 | 50:00 |

Madstone is no longer capped from 65:00. Also new in 7.42: the artifacts you
can be offered are picked at the start of the game (one from each of four
pools per tier) and are listed in the Neutrals tab of the shop, so a player
can look ahead at what their tier will offer.

Source: the 7.42 patch notes (dotaconstants `build/patchnotes.json`, key
`7_42`, "Neutral Items: Global Changes"; checked 2026-12-03). 7.41 opened
tiers at 5, 15, 25, 35 and 60 minutes ([Liquipedia, Neutral
Item](https://liquipedia.net/dota2/Neutral_Item)). Turbo times aren't in the
notes, so the coach doesn't name them. Liquipedia disagreed on the tier 1
cost, so the coach never names a cost.

## What a beginner should hear

- New players miss the system entirely: the counter is small and the sound
  is easy to lose in a fight. So when tier 1 opens (at the horn since 7.42) the coach explains it once in one
  sentence: clear camps for Madstone, click the flashing counter, pick one.
- At later tiers a reminder to upgrade is enough; the same counter is used.
- Supports get Madstone too (the ally share), so the reminder is for every
  position.
- GSI does not give the Madstone count, so the coach can't say "you have
  enough now". It only says when a tier opens.
