# Dota 2 Live Coach

A Windows app that listens to your own Dota 2 game and speaks short coaching
reminders aloud, then reviews the match afterwards.

## Fair-play rule

The coach only tells you things you could already see or work out yourself.

- Data comes only from Valve's official Game State Integration (your own hero
  and the game clock) and public post-game match data.
- Output is audio only. Nothing is drawn over the game.
- It never reads game memory, edits game files, sends input, or looks up
  other players' profiles.
- It never looks at your screen during your games. What it can't get from
  GSI (your position, the other heroes in the match), it asks you out loud or
  lets you type.
- Replay review is the one exception, and only after the game: while you
  watch one of your own replays, the coach may look at the replay on screen
  with a vision model running on your PC. It only captures the screen while
  Dota reports a replay, and the first update from a live match turns it off.
  Frames stay in memory and are never saved or sent anywhere.
- Voice questions (on by default, once installed): your microphone is only heard by speech
  models running on your PC. Nothing is recorded or sent anywhere.

## Setup (Windows)

**Without Python (test build).** Every change to `main` builds an installer,
**DotaCoachSetup** (run it, then start "Dota 2 Live Coach" from the Start
menu), and a `DotaCoach` app folder on GitHub: open the repo's **Actions** tab, pick the
newest **windows app** run, and download **DotaCoach-windows** under
*Artifacts* (needs a GitHub login). Unzip it, double-click
`Set up Dota 2.bat` once, add `-gamestateintegration` to Dota's launch
options (below), then double-click `DotaCoach.exe` before each match. It is
not signed yet, so Windows may warn ("More info > Run anyway"). Everything
below is the Python way, which gets updates first.

Requires Python 3.12 or newer from [python.org](https://www.python.org/downloads/windows/),
which also installs the `py` launcher. Use `py` rather than `python`: on many
PCs `python` opens the Microsoft Store instead.

Install Git once (then open a new Command Prompt so it is found):

```
winget install --id Git.Git -e
```

Then, in Command Prompt. The `cd` matters: `py -m pip install` must run
inside the downloaded folder. `[voice]` adds the speech models the coach
uses to ask and answer questions out loud.

```
git clone https://github.com/castienec-star/Dota2-Live-Coach.git
cd Dota2-Live-Coach
py -m pip install -e ".[voice]"
py -m coach install
```

No Git? Click **Code > Download ZIP** on GitHub, unzip it, then `cd` into the
unzipped folder before running `py -m pip install -e ".[voice]"`.

`install` finds Dota 2 through Steam and writes
`gamestate_integration_coach.cfg` into
`dota 2 beta\game\dota\cfg\gamestate_integration\`. If it cannot find Dota,
pass the folder: `py -m coach install --dota-path "D:\SteamLibrary\steamapps\common\dota 2 beta"`.

Then in Steam, right-click Dota 2 > Properties > Launch Options and add
`-gamestateintegration`.

Forgot `install`? `py -m coach` does it for you: on every start it checks
that file and writes it when it is missing or out of date. Right after
writing it, the coach says hello out loud (if you hear nothing, check the
Windows sound output and try `py -m coach say`) and prints what is left to
do, numbered. It also reads Steam's own settings file (`localconfig.vdf`,
read only) to see whether Dota 2 has the `-gamestateintegration` launch
option, and prints the steps when it doesn't. When everything is already set
up, it says nothing.

## Replay review

Review one of your replays with the coach: in the app, open **Replay review**
(Dashboard or the side bar), pick a mode and press **Start review**, then open
the match in Dota 2 under **Watch > Replays**. Set the replay's vision to your
team and the camera to your hero, so you see what you saw in the game.

- The coach follows only your own hero, the same data your game sent you.
  It finds your hero from your own recordings, or you pick it in the window.
- It takes a frame of the replay every second. A vision model on your PC
  looks back over the last seconds (a few frames and your own numbers) and
  talks your mistakes over with you in the past tense, like a coach next to
  you: "There you stayed at half health with three of them missing..."
  It also says when you did something well, like pulling the creeps' aggro
  to deny. It doesn't talk over itself or repeat a point it already made.
- Ask it out loud: "hey coach, what should I have done there?" It answers
  from the last seconds of the replay (pause on the moment first), then
  keeps listening a few seconds for a follow-up.
- **Analyze this moment in depth**: pause on a moment and press the button,
  or say "hey coach, analyze this moment in depth". The coach takes the last
  20 seconds (12 frames, and second by second: health, every spell and item
  used and when) and answers in five parts: reaction time (measured from the
  first hit to the first spell or item), decision making, abilities, items,
  and what to improve. It takes about 30 to 60 seconds.
- **How a real coach talks**: after recording a live coaching session with
  `learn-screen` (the recording is kept), `py -m coach learn-dialogue NAME`
  writes down the session and picks out the coach's moves (questions,
  corrections, praise, instructions, check-ins). Replay review and the live
  chat get a few of them as examples of tone, never as facts, and never say
  them word for word.
- **Check the live tips against the videos**: `py -m coach audit-tips` gives
  every line the live coach says on its own (clock reminders with their
  timings, and the written tips) to your Ollama model with the video lessons
  about the same thing. It says whether the coaches agree, whether the timing
  fits, how they would say it, and which tips the videos teach that the live
  coach never says. It changes nothing: read `tip_audit/report.md` in the app
  folder and apply what holds up.
- **Prepare first** (or `--prepare`): the coach watches the replay alone,
  at normal speed or 2x, with more frames and as much time as each moment
  needs, and saves its comments by game time without talking. Turn it off and
  open the replay again: each comment comes right when the replay reaches it,
  the graphics card stays free, and "hey coach" questions are still answered
  live. Saved in `%APPDATA%\Dota2LiveCoach\replay_notes`.
- **Key moments**: it talks over the seconds before each of your deaths,
  fights that went badly, every pause, every kill, and every 45 seconds. Any graphics
  card with 6 GB or more.
- **Continuous**: it looks back every few seconds (10 by default) for the
  whole replay. Needs a stronger graphics card, about 8 GB free.

It needs [Ollama](https://ollama.com) and a vision model, once:
`ollama pull qwen2.5vl:7b` (about 6 GB), or the lighter `ollama pull gemma3:4b`
(about 4 GB). From Command Prompt: `py -m coach replay-review --mode continuous --interval 10`.

### Learn from coaching videos

Replay review can learn how a real coach thinks from a coaching video that
is on your PC (one you are allowed to use):

```
py -m coach learn-video "C:\Videos\lane review.mp4"
```

It writes down what the coach says (the voice packages' speech model), takes
the frames from each moment, and has your vision model write a lesson card:
the situation, the coach's point, why, and what to do. Cards are saved in
the app folder's `lessons\` (open the JSON files to read or delete them). In
replay review, the lessons that match the moment (same stage of the game,
same kind of moment) are given to the model as a real coach's examples.

For a video you can only watch online (YouTube), play it on screen and let
the coach watch and listen along:

```
py -m coach learn-screen "Lane review by a coach"
```

Start the video full screen, on your main display, within 10 seconds
(black bars around it, as on an ultrawide screen, are cut off). It saves four frames a second and
the sound the PC plays, stops when the video has been silent for 10 seconds
(or on Ctrl+C), then makes lesson cards the same way. The recording stays
in the app folder's `screen-recordings` (about 1 GB per 30 minutes; add
`--discard` to delete it once the lessons are saved), and
`learn-screen --again "Lane review by a coach"` remakes its lessons. Never
run it during a match of your own.

Trained a model on your lessons (`training/README.md`)? Name it
`dota-coach-...` in Ollama and it shows up in the Replay review window's
model list.

## Update

New features only reach you once you update. Close the coach window, then
double-click `update.bat` in the coach folder (or run it in Command Prompt).
It downloads the newest version and installs the voice packages. Then start
the coach again.

When the coach starts, its first line says which version it is, e.g.
`Dota 2 Live Coach, version from 2026-10-29 01:40 (b944970)`. If it also says
`Voice questions are OFF`, the voice packages are missing: run `update.bat`
again. If you copied `coach.toml` to `%APPDATA%\Dota2LiveCoach\` from an
older version, your copy overrides the new defaults: delete the lines you
didn't change on purpose (for example `enabled = false` under `[listen]`).

## Run

The app window: a dashboard with **Start coach**, whether Dota 2 is
connected and a live feed of what the coach says, plus pages to turn every
reminder on or off and change its timings (how early runes are called, the
low-health line, the minutes of the last-hit and game checks...), the voice,
the questions the coach asks, your position and rank. Saving writes only what
differs from the defaults to your own `%APPDATA%\Dota2LiveCoach\coach.toml`,
and restarts a running coach so the change applies at once. In the Windows
app, open "Dota 2 Live Coach" from the Start menu; with Python:

```
py -m pip install -e ".[app]"
py -m coach app
```

Or run the coach straight in the console:

```
py -m coach
```

Start a match (a bot match works). The console logs your hero's state every
10 seconds, and each match is recorded to
`%APPDATA%\Dota2LiveCoach\recordings\` as a `.jsonl` file, together with
every line the coach said (or skipped as too late) and the game time.

### Settings window

```
py -m coach settings
```

opens a small window (in the app: double-click "Coach settings.bat") to pick
beginner or experienced mode, choose the voice and its speed (with a "Test the
voice" button), turn each reminder on or off, and edit the item build of any
hero or the role defaults. It opens on the hero of your last recorded match.
Saving writes only what differs from the defaults to your own
`%APPDATA%\Dota2LiveCoach\coach.toml`; the old file is kept next to it as
`coach.toml.bak`, because comments in it are not kept. Restart the coach to
use the new settings. Everything else (timings, the wake word, models) is
still set in `coach.toml` itself.

If your own `%APPDATA%\Dota2LiveCoach\coach.toml` still has settings an older
version used (such as `[pregame.capture]`), the coach names them on start.

If Dota sends nothing for a minute after the coach starts, the coach says so
and prints what to check: whether the GSI config file is there and up to date
(if not, run `py -m coach install` again), the `-gamestateintegration` launch
option, restarting Dota after installing, and the port. When Dota connects
after that, it tells you.

## English or Spanish

The coach speaks English or Spanish (*Voice & questions > Language* in the app,
or `[coach] language = "es"` in coach.toml), and the app window follows.

- **Spoken lines**: rune, stack, health, buyback, item and question lines have
  built-in Spanish, so they are never late. Anything else is translated once
  by the death tips' local model (Ollama) and remembered in
  `translations_es.json`; without a model it is said in English.
- **Model replies** (death tips, the briefing, answers, item advice) are asked
  for in Spanish directly. Hero and item names stay in English.
- **Voice**: with no voice chosen, the coach picks an installed Spanish
  Windows voice. Add one in Windows Settings > Time & language > Speech.
- **Questions**: ask in Spanish ("¿cómo voy?", "¿qué compro?", "¿cuál es mi
  siguiente objeto?"). The wake word stays "hey coach"; speech-to-text uses
  the Whisper model without ".en", which understands Spanish.

## Voice reminders

Once the horn sounds, the coach speaks clock reminders through Windows'
built-in voice. Defaults follow patch 7.41:

| Reminder | Default timing |
| --- | --- |
| Power rune | 15 s before 6:00, then every 2 minutes; after 20:00 every 4 minutes |
| Gold (bounty) runes | 15 s before 4:00, then every 4 minutes; after 20:00 every 8 minutes |
| Wisdom shrines | 20 s before 7:00, then every 7 minutes |
| Water rune | 10 s before 2:00 and 4:00 (mid only, once your position is known) |
| Stack the camp | at :53 each minute until 11:53, only when your hero is near a neutral camp |
| Night has started | when night falls, for the first 3 nights (not Night Stalker's ultimate); `[reminders.night]` |
| Think Roshan after a won fight | once, at 20:00; `[reminders.roshan]` |
| Neutral items | when each tier opens: 5:00, 15:00, 25:00, 35:00 and 60:00 (the first time, how to craft one from Madstone) |

"Near a camp" uses your own hero's position and the fixed 7.41 camp spots
(see `THIRD_PARTY_NOTICES.md`). Game State Integration does not say whether a
camp is alive, already stacked or blocked, so the coach cannot check that.

Already know the basics? Put this in your own `coach.toml` and the coach only
says when you have the gold for your next item, stacks, the power rune and
buyback (and the review after the match). It still answers when you ask, and
any reminder you turn on or off yourself stays as you set it:

```toml
[coach]
mode = "experienced"
```

The default, `mode = "beginner"`, says every reminder in this section and asks short
questions during the match. The first rune, shrine and stack call of each match
also says why it matters ("Gold runes in 15 seconds. They give gold to your
whole team, so take the closest one when it's safe."), then the short line takes
over. `explain_times = 0` in a reminder's table turns that off, `2` says it twice.

### Your hero

| Reminder | When |
| --- | --- |
| You have gold for (item) | You can afford the next item on your build list |
| Buy a (cheap item) now, you'll get your (item) later | Before 25:00, you are still 600+ gold short of the next build item (boots included) and you can afford a Magic Wand or your hero's Bracer, Wraith Band or Null Talisman that you don't own. Each one at most once a match. If you told the coach the enemy heroes, a cheap counter comes first with the reason: "Buy Infused Raindrops now: Lina does a lot of magic damage" (3:00 to 12:00) or "Buy a Magic Wand now: Bristleback casts a lot of spells" |
| (n) last hits at 5 minutes ... | At 5:00 and 10:00, cores only: your last hits against a simple target (15 at 5:00, 35 at 10:00, lower or higher for your rank once the coach knows it), with one thing to work on when you're well behind. Supports hear nothing. Change the minutes in `[reminders.last_hits]` |
| The laning phase is over. Your focus now: ... | Once, at 10:30, the one thing to work on for your role now that laning is over (farm jungle camps between waves, group up for towers and Roshan, or for supports, ward and walk with your cores), the same as asking "What should I focus on now?". Change the time or turn it off in `[reminders.focus_check]` |
| You're ahead / about even / behind for (minutes) ... | At 15:00 and 25:00, your gold, experience and last hits per minute against public numbers for your hero, with what to do about it (see "How am I doing?" below). It also names one item to get, the same pick as "What should I buy?" (a counter to the enemy heroes you told it, a defensive item, your next build item or a late-game item). Change the minutes in `[reminders.game_check]` |
| Low health, back off | Health drops under 25% (again after you heal over 40%), once a burst of damage has stopped |
| Go heal | Health stays under 40% for 10 s without taking damage; names a Salve, Bottle, Tango or Faerie Fire you carry |
| Under buyback gold | After 30:00, your gold drops under the buyback cost |
| Skill point unused | 10 s after a level-up you haven't spent (up to level 16) |
| Use your wand | Hurt under 50% with a Magic Wand/Stick of 10+ charges |
| Place your observer ward | An observer ward has sat in your inventory for 60 s |
| You have the Aegis: take high ground with your whole team now | The Aegis appears in your inventory; 4 minutes later, if you still hold it, "Your Aegis runs out in a minute". Beginner mode only; `[reminders.aegis]` |

Item builds are per hero in the `[builds]` section of `coach.toml`, for
example `luna = ["Power Treads", "Manta Style", "Black King Bar"]`. The coach
comes with simple builds for the 80 or so heroes picked most from Herald to
Ancient (Ancient Apparition, Anti-Mage, Arc Warden, Axe, Bristleback, Centaur
Warrunner, Clinkz, Crystal Maiden, Dark Willow, Dawnbreaker, Dazzle, Death
Prophet, Disruptor, Doom, Dragon Knight, Drow Ranger, Earthshaker, Ember
Spirit, Faceless Void, Grimstroke, Hoodwink, Invoker, Jakiro, Juggernaut,
Kunkka, Legion Commander, Lich, Lifestealer, Lina, Lion, Luna, Magnus, Marci,
Monkey King, Nature's Prophet, Necrophos, Night Stalker, Ogre Magi, Outworld
Destroyer, Phantom Assassin, Phantom Lancer, Phoenix, Pudge, Pugna, Queen of
Pain, Razor, Riki, Rubick, Shadow Fiend, Shadow Shaman, Silencer, Skywrath
Mage, Slardar, Slark, Snapfire, Sniper, Spectre, Storm Spirit, Sven, Techies,
Templar Assassin, Tidehunter, Timbersaw, Tinker, Underlord, Undying, Ursa,
Vengeful Spirit, Venomancer, Viper, Warlock, Weaver, Windranger, Winter
Wyvern, Witch Doctor, Wraith King, Zeus and a few roaming supports). Every bundled build starts with boots. Any other hero gets the items real players build on it most, from
OpenDota's public item popularity bundled in `coach/data/item_popularity.json`
(fetched 2026-10-30, patch 7.41f): boots first, then the most bought big
items of the mid and late game, leaving out bare components (Ultimate Orb,
Mystic Staff), Divine Rapier, Aghanim's Blessing, and an item whose upgrade
is also on the list. The numbers mix every position, so in positions 4 and 5
a hero whose popular items are a carry's (expensive, or several of Butterfly,
Manta, Bloodthorn and the like) gets the support build instead.
To read fresher numbers (about three minutes, public aggregate numbers only):

```
py -m coach refresh-items
```

A hero with too little data gets a support build in positions 4 and 5
(`default_support`), otherwise a core build (`default`); while your position
isn't known, it goes by the hero's usual role. Builds can also depend on your position:
`pudge_pos2 = [...]` is Pudge's build when you play mid, and `pos3 = [...]` is
for any hero without its own list when you play offlane (it comes before the
popular items). Put `pudge = []` in
your own `coach.toml` to turn the reminder off for one hero.

Any reminder can be limited to some positions, e.g. `positions = [4, 5]` under
`[reminders.stack]`. Out of the box only the water rune reminder is (mid only).
The position is the one you said or typed at the start of the game, or the one
set in `[pregame]`; until it is known, every reminder is said. Prices come from OpenDota's
item data; `coach/data/PATCH` names the patch the bundled data is current for
(7.41f).

### After the match: three things to work on

When the match ends, the coach says up to three short points from your own
game and saves them in `%APPDATA%\Dota2LiveCoach\reviews\`:

- **Deaths:** dying twice or more before 10 minutes, three deaths within six
  minutes, or seven or more in the game, with one habit to fix it.
- **Last hits at 10 minutes** (cores only): under 28, against a target of 35.
- **First big item** (over 1800 gold): later than 20 minutes for a core or 25
  for a support, or none at all.

If there is less to fix, it says what went well. Games under 5 minutes get no
review.

From the second match on, the review opens with last game's first point:
"You fixed last game's point: 30 last hits at 10 minutes, up from 18. Well
done.", "Better than last game: ..." or "Last game's point is still the one
to work on: ...". It is skipped when you switched between core and support.
At 10:00 the last-hit line also says when you beat last game's count ("30
last hits at 10 minutes, up from 18 last game"). Last game is kept in
`reviews\last.json`; delete it to start fresh.

After your third loss in a row in one sitting, the review ends with one calm
line: "That's three losses in a row. Take a ten-minute break before the next
game: stand up, drink some water. A short break helps more than another
queue." It is said right after the match, before you queue again, at most once
a day. The coach only reads its own review files to count the losses; games
more than 90 minutes apart count as separate sittings. Change the number or
turn it off (0) with `break_after_losses` under `[reminders.review]`.

After a win that makes three or more games today, the review ends with
"Three games today and you won this one: a good game to stop on if you're
tired." It is said once a day at most; change the number or turn it off (0)
with `stop_after_games` under `[reminders.review]`. Read the review of any recorded match again with
`py -m coach review "%APPDATA%\Dota2LiveCoach\recordings\<file>.jsonl"`, or
turn it off with `enabled = false` under `[reminders.review]`. The targets are
explained in `docs/strategy/post-game-review.md`.

### Death-timer tips

When you die with at least 10 seconds to wait, the coach speaks one short tip
for your next life, if it is ready before you respawn. The tip is based only on
your own hero's stats and items, plus what you answered to the coach's
questions this match (for example "find Pudge on the minimap before you
fight" after you said Pudge gives you trouble). The coach never looks up
anything about the enemies in your game.

Tips also look at your own last 15 seconds alive: a save or escape item that
was ready (Black King Bar, Shadow Blade, Blink Dagger, Force Staff, Glimmer
Cape...), an ultimate off cooldown, a wand with 10 or more charges, or a spell
you cast under 35% health just before dying. "You died with your Shadow Blade
ready. Press it as soon as the fight turns." beats a general tip, and the model
gets the same facts.

After three deaths within six minutes, the tip is one calm line instead:
"That's 3 deaths in 4 minutes. Take a breath: farm near your towers until
your team groups up and get Black King Bar before anything greedy." The item
is the first defensive item for your role you don't own yet (Black King Bar
for a core, Glimmer Cape or Force Staff for a support). It is said once per
streak; `streak` and `streak_window` under `[reminders.death_tip]` change
it, and `streak = 0` turns it off.

Choose where tips come from with `provider` in `[reminders.death_tip]`:

| Provider | Cost | Needs |
| --- | --- | --- |
| `ollama` (default) | Free | [Ollama](https://ollama.com) running on your PC with a model pulled |
| `claude` | About a cent per tip | A Claude API key in `ANTHROPIC_API_KEY` |
| `builtin` | Free | Nothing; written tips based on your stats, role and game stage |

If the model is not running or takes longer than `timeout` seconds, the coach
falls back to a built-in tip, so you always get one.

Built-in tips fit your role and the game stage. A support dying at 6:00
hears about vision and the river, a core at 15:00 about farming the jungle
between waves and taking a tower after a won fight, anyone after 25:00 about
never farming a side lane alone. Drow Ranger, Sniper, Lina and Shadow Fiend
hear where to stand in fights, and Anti-Mage and Nature's Prophet hear to join
fights in the mid game, since that is how those heroes lose at low MMR.
Supports don't hear the last-hit or buyback lines. The same line is never
said twice in a row.

**Free local tips with Ollama (Windows):**

```
winget install --id Ollama.Ollama -e
ollama pull llama3.1:8b
```

Ollama then runs in the background (tray icon) and starts with Windows. The
8B model needs about 5 GB of GPU memory and only works for a moment at each
death. Check it with `ollama run llama3.1:8b "say hi"`. To use another model,
pull it and set `ollama_model`.

**On a PC with less GPU memory** (under 8 GB, or if Dota's frame rate drops
with the coach running), use the 3B model, about 2 GB:

```
ollama pull llama3.2:3b
```

and set `ollama_model = "llama3.2:3b"` under `[reminders.death_tip]`. Item
advice and the pre-game briefing use the same model unless you give them
their own `ollama_model`, so only one model sits in GPU memory (the coach
warns at start if you set different ones). During a match `ollama ps` shows
the model loaded: each question asks Ollama to keep it for 30 minutes, so
answers come back fast. The coach loads it while you pick your hero, so the
briefing and the first tip aren't late, and tells Ollama to drop it from GPU
memory as soon as the match is over: at the victory or defeat screen, when
you leave or abandon the match, when Dota has sent nothing for three minutes
(closed or crashed), and when you close the coach. Set
`free_after_match = false` under `[items]` to leave it to Ollama.

**What the model knows about Dota.** Small local models know little about
the current patch and guess what heroes and items do. So every question to
the model carries short cards from the bundled patch data
(`coach/data/knowledge.json`, built from OpenDota's public dotaconstants): for
a death tip, your own abilities, your items and the hero you said gives you
trouble; for item advice, what each candidate does and the enemy ultimates
(and whether they go through a Black King Bar); for the briefing, every
hero's abilities in the draft you gave. The cards carry no numbers, so the
coach's checks still catch invented timings. To see which model does best on
your PC, run the test set in [Development](#development).

**Claude instead:** set `provider = "claude"` and your key, then open a new
Command Prompt:

```
setx ANTHROPIC_API_KEY "sk-ant-..."
```

### Pre-game briefing

In the countdown before the horn, the coach speaks a short briefing: what your
lineup is good and bad at, which enemy hero to watch, and when each team is
strongest. When those stretches begin in the game, it reminds you ("Your
team's strongest stretch starts now...").

It uses:

- **The draft and your position**, which you tell the coach. Once picks are
  done (strategy time, or right after the horn if you started the coach
  late), it asks out loud, with no wake word needed: "What position are you
  playing, one to five?", "Who's on your team?" and "Who are the enemy
  heroes?". Answer after the beep, all in one go ("Anti-Mage, Crystal Maiden,
  Lion, Pudge, Shadow Fiend") or a few at a time, or say "skip". Short names
  like "storm", "QoP" or "WR" work. It reads back what it understood
  ("Enemies: ... Right?"); fix a mistake with "no, Lina not Lion". The
  briefing waits for your answers.

  If the coach can't listen (no microphone, or the voice packages aren't
  installed), it asks the same questions in the coach window instead and
  tells you so out loud: type the answer and press Enter (Enter alone skips).
  Or type in the coach window at any time: `vs am cm lion pudge sf`
  for enemies, `with luna tide` for allies, `pos 4` for your position
  (`clear` starts over). To never be asked your position, set `position`
  under `[pregame]`, or per hero under `[pregame.positions]` (e.g.
  `pudge = 4`). To turn the questions off, set `start_questions = false`
  under `[listen]`. Your own hero is always known.
- **Short questions during the match** about what the game data can't show:
  "How did your lane go: won, even or lost?" around 10 minutes, then "Which
  enemy hero is giving you the most trouble?", "Is their carry farming
  freely?" and "Is your team ahead or behind in fights?". The coach only asks
  at a calm moment (while you wait to respawn, or when your hero is healthy
  and hasn't been hit for a while), never in a fight, at most one question
  every 5 minutes and each once a match. Answer in a word after the beep and
  it gives one line of advice ("Then group up with your team and go find
  their carry"); say nothing or "skip" and it lets it go. Your answers also
  steer "What should I buy?", the 15 and 25 minute check and death tips:
  the hero giving you trouble gets countered first, and losing fights or a
  free-farming enemy carry means a defensive item. Answers are forgotten
  after the match. Around 12, 20 and 30 minutes, then every 10, it also
  says "Check the enemy items, then tell me what you see": click an enemy
  hero or open the scoreboard and answer like "Lion has Glimmer, and Sven
  has BKB" (see the enemy items line under voice questions). Turn them off
  with `game_questions = false` (or only the item checks with
  `enemy_items_check = false`), or space them out with `question_every`,
  under `[listen]`. See
  [docs/strategy/game-state-questions.md](docs/strategy/game-state-questions.md).
- **Public hero statistics** from [OpenDota](https://www.opendota.com): how
  each hero does against the others and by game length, like Dota Plus shows.
  They are saved on your PC and refreshed weekly.
- **Your own games**: after each match the coach learns from its recording
  (your deaths and when they happen, last hits at 10 minutes, item timings),
  plus your own public match history if "Expose Public Match Data" is on in
  Dota. This is how it learns your playstyle: the more you play, the more
  personal the briefing gets.
- **Ollama** turns those facts into the spoken briefing. Without it, a written
  briefing from the same facts is used. Small models like to make things up,
  so the coach checks what the model wrote before speaking it: a briefing
  that names a hero you didn't tell it about, uses a number that isn't in the
  facts, mentions a "jungler", or talks about teammates or enemies it knows
  nothing about is dropped (the coach window says why) and the written
  briefing is spoken instead. Until it knows at least some picks or has
  learned from your games, it doesn't ask the model at all. Death tips get the
  same hero check.

### Ask the coach out loud

Hands free, no window or key: say **"hey coach"**, wait for the beep, then
ask. The coach answers six questions straight away from your own hero's
data, the game clock and the enemy heroes you told it, and anything else
with a local model (see below):

- "How am I doing?" / "Am I ahead?": from 8 minutes on, whether you are
  ahead, even or behind for this point of the match, comparing your gold,
  experience and last hits per minute with public OpenDota numbers for your
  hero (supports only by experience), and what to do about it. As Nature's
  Prophet (and Anti-Mage from 25 minutes), heroes that lose low-bracket games
  by farming alone, an even or behind answer says to group up with your team
  instead of to farm. Numbers for
  every hero come with the coach (fetched 2026-10-30, patch 7.41f); a hero
  added after that is read once from OpenDota if `opendota` is on in
  `[pregame]`, and without it the coach compares you roughly with cores or
  supports in general and says so. Before
  8 minutes it gives your last hits against a simple target (about 35 at
  10 minutes for a core) and your deaths so far. No microphone? Type `how`
  in the coach window for the same answer. See
  [docs/strategy/ahead-or-behind.md](docs/strategy/ahead-or-behind.md).
  To save the numbers for every hero, so the answer never needs the
  internet mid-match (about three minutes, public aggregate numbers only):

  ```
  py -m coach refresh-benchmarks
  ```

  **Compared with your own rank.** A Herald isn't held to a Legend's
  numbers. Tell the coach your medal once and "how am I doing?", the 15/25
  minute check and the last-hit targets use only numbers from players of
  your medal on the current patch (a Legend only against Legends): "You're about even for Herald at 15 minutes."
  Say "hey coach, my rank is Archon" (or "my MMR is 2500"), answer the
  one-time question at the start of a game, type `rank archon` in the coach
  window, or set `rank` in `[player]` in `coach.toml`. Otherwise the coach
  reads the medal on your own public OpenDota profile. "What's my rank?"
  says which one it uses. The numbers per medal come from public ranked
  matches on OpenDota (about 40 minutes to refresh, public data only):

  ```
  py -m coach refresh-brackets
  ```

  It asks OpenDota once every 2 seconds and, when OpenDota says "too many
  requests", waits up to 10 minutes before going on. If OpenDota still
  refuses (its free daily limit), the medals already finished are saved
  and the rest are named; run it again later and it continues where it
  stopped, because the matches it read are kept for 3 days.

- "What should I buy?": one item for right now, from how your game is going
  and the enemy heroes you named at the start of the game (or typed). A
  counter comes first, picked for your position: Monkey King Bar against
  Phantom Assassin, Dust or Sentries against invisible heroes, Black King
  Bar, Pipe or Glimmer Cape against a lot of magic damage, and so on; the
  hero you said gives you the most trouble is countered first. When you are
  behind, or told the coach your team is losing fights or their carry is
  farming freely, and nothing needs countering, a defensive item; otherwise
  the next item on your build, and once your build list is done, a strong
  late-game item for your role (Black King Bar, Linken's Sphere or
  Aghanim's Scepter for cores; Pipe, Crimson Guard or Shiva's Guard for
  offlaners; Glimmer Cape, Force Staff, Ghost Scepter or Aeon Disk for
  supports), so it always names an item. For example: "You're behind for 20 minutes.
  Get Black King Bar next, 1200 more gold: Lina and Lion do a lot of magic
  damage." See
  [docs/strategy/situational-items.md](docs/strategy/situational-items.md).
  With Ollama running (the same free model as the death tips), those rules
  only make a short list of up to four items (the rule's pick, your next
  build item, a counter, a defensive item) and the model picks one of them
  from your own numbers and what you told the coach, and says why in a few
  words. It can only answer with an item on that list; if it is slow (over
  `timeout` seconds), not running or gives a bad answer, the rule's pick is
  said. Set `advisor = "rules"` under `[items]` in your `coach.toml` to
  skip the model, or `"claude"` to use the paid Claude API instead. The
  coach works the answer out in the background every 15 seconds, so it is
  ready when you ask, and when the pick changes to a counter or a defensive
  item (not just your next build item) it says so unasked, at most every two
  minutes. Set `announce = false` under `[items]` to only hear it when you ask.
  No microphone? Type `buy` in the coach window for the same answer.
- "What's my next item?": the next item on your build and how much gold you
  still need; once the build is done, the item "What should I buy?" would
  name.
- Tell it what an enemy has: "Lion has Glimmer and Force Staff", "enemy Sven
  bought BKB". You see enemy items by clicking an enemy hero or on the
  scoreboard; the coach never reads them itself. It reads back what it
  heard ("Got it, Lion has Glimmer Cape and Force Staff."), the latest report
  for a hero replaces the older one ("Lion has Force Staff, not Glimmer"),
  and "forget the enemy items" clears them. Common nicknames work (bkb, mkb,
  glimmer, force, euls, linkens, aeon, blademail, mek, aghs...). Only the
  enemy heroes you told the coach count, and the list is gone after the
  match. No microphone? Type the same sentence in the coach window.
  "What should I buy?" and the 15/25 minute check then counter what you
  told it, e.g. "Buy Nullifier now: Lion has Glimmer Cape and Force Staff."
- "What should I focus on now?" (or "what should I do now?", "any tips?"):
  one clear priority while you're alive, without waiting to die for a tip.
  Low health comes first ("back off and heal"), then what your own numbers
  show (no buyback gold late, the hero you said gives you trouble, low last
  hits, dying often, your team losing fights, no Town Portal scroll), and
  otherwise a line for your role and the game stage, the same ones as the
  built-in death tips (last hitting and lane safety early, farming jungle
  camps and taking objectives mid game, staying grouped late). Asking again
  gives the next line. No microphone? Type `focus` in the coach window.
- "How did I do today?" (or "what's my record?", "how many games tonight?"),
  any time, also in the menu between games: today's wins and losses, the
  point to fix that came up most in today's match reviews with one thing to
  try next game, and either "you won the last one, a good game to stop on"
  or, after two losses in a row, a nudge to take a short break. It only
  reads the coach's own review files in `reviews\`, so games played with
  the coach closed don't count. No microphone? Type `today` in the coach
  window.
- "What hero should I learn?" (or "who should I play as support?", "easy
  carry heroes?"), any time, also between games: two or three simple heroes
  (Wraith King, Dragon Knight, Witch Doctor and the like) that win at least
  half their games at your own medal this patch, with their win rate and
  why each is easy, and a nudge to stick with one for ten games. Name a role
  in the question, or the coach uses your position this game; otherwise you
  hear two cores and a support. Until the coach knows your medal it names
  the safe picks without numbers and asks for your rank. No microphone? Type
  `learn` (or `learn support`) in the coach window.
- "Am I getting better?" (or "am I improving?", "how was my week?"), any
  time: your deaths per game over your last five games against the five
  before, and your last hits at 10 minutes in the games you played as a
  core, with "you're getting better" when one of them improved, or one
  thing to try when you're dying more. It needs at least four match
  reviews in `reviews\`. No microphone? Type `trend` in the coach window.
- "Can I buy back?": the buyback cost against your gold, or its cooldown.
- "When is the next rune?": the next power rune, gold runes and wisdom
  shrines.

Anything else ("how do I play against Pudge?", "should I farm or push?")
goes to the same free local model as the death tips, with only your own
hero's numbers, your build and what to buy now, how you're doing, the heroes
you told the coach and your answers to its questions, plus your last few
questions this match so "and after that?" works. It answers in a sentence or
two and says so when it doesn't know. A reply that names a hero you didn't
tell it about is dropped, and one that arrives after you died or lost a lot
of health isn't said at all. Without Ollama running (or slower than
`chat_timeout` seconds) you hear the list of built-in questions instead. Set
`chat = false` under `[listen]` to turn this off; it uses the death tips'
`provider`, so `provider = "builtin"` turns it off too. No microphone? Type
the question in the coach window instead, e.g. `how do I play against pudge`.

It's a conversation, not one question at a time. After each answer the coach
beeps and listens again for `follow_up` seconds (6 by default), with no wake
word, so you can reply, say what you see or ask "and then?"; stay quiet and
the talk ends. When good advice needs something it can't see (what the
enemies bought, how the last fight went), the model may ask you back. From
15:00, every 8 minutes at a calm moment, the coach also starts the talk
itself: "How's the game going? Tell me what's happening and I'll help."
Whatever you say goes to the model, which answers for your situation.
Turn that question off with `check_in = false`, or the listening after
answers with `follow_up = 0`.

The chat also knows this patch's win rate of your hero and every hero you
told it about, in public games of your own rank bracket over the last week
(a Legend player gets Legend numbers only), so "is Pudge strong right now?"
gets a real answer. While the coach doesn't know your rank it leaves the win
rates out rather than mix brackets, and OpenDota has none for Immortal. The numbers are OpenDota's
public hero stats: Dotabuff has the same kind of numbers but no public API
to read them from, and copying its pages by program isn't allowed. Save them (a few seconds,
public aggregate numbers only) with:

```
py -m coach refresh-hero-stats
```

It refuses when OpenDota shows a newer patch than the coach's data is for
(`coach/data/PATCH`), or one less than a week old, so the numbers never mix
two patches, and a saved file from another patch is ignored.

Voice questions are on by default and
needs two free speech models that run on your PC (downloaded once, about
200 MB). Install them once; until you do, the coach simply doesn't listen:

```
py -m pip install -e ".[voice]"
```

To turn it off, set `enabled = false` under `[listen]` in your `coach.toml`. A headset
helps so game sound and Discord don't wake the coach; it never listens while
it is talking itself. Change the wake word, the microphone, or use the
lighter `tiny.en` model there too.

Test the voice with `py -m coach say`. Pick another installed voice, change
the speed, or retime and turn off reminders in the `[voice]` and
`[reminders.*]` sections of `coach.toml`. Rune timings change between
patches, so check them after a big update.

Replay a recording without Dota:

```
py -m coach replay "%APPDATA%\Dota2LiveCoach\recordings\<file>.jsonl" --speed 1
```

`--speed 1` speaks the reminders in real time; without it the replay runs
instantly and prints them instead.

Settings live in `config/coach.toml`; copy it to
`%APPDATA%\Dota2LiveCoach\coach.toml` to override them, or use the settings
window (`py -m coach settings`) for the common ones.

## Development

```
py -m pip install -e ".[dev]"
py -m pytest
```

Build the app folder yourself (lands in `dist\DotaCoach\`):

```
py -m pip install -e ".[voice,build]"
py packaging\build_exe.py
```

`py -m coach --version` (or `DotaCoach.exe --version`) prints which version
you have.

**Which model coaches best?** `evals/cases.json` holds a fixed set of game
moments (deaths, item questions, briefings) with what a good answer contains.
With Ollama running, this asks the model each one through the real prompts
and checks, with and without the knowledge cards, and prints a score:

```
py -m coach.evals --model llama3.1:8b
py -m coach.evals --model qwen3:14b --runs 3
```

A point when the line would be spoken (it passed the coach's checks), and one
when it is on point. Add a case whenever the coach says something wrong in a
game. After a patch refresh, rebuild the cards from a dotaconstants checkout
with `py -m coach.knowledge path/to/dotaconstants/build`.

Where the project is heading: [VISION.md](VISION.md) (who it is for and the
path to a paid app) and [ROADMAP.md](ROADMAP.md) (what gets built next).
