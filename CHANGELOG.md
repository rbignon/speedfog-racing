# Changelog

All notable changes to SpeedFog Racing are documented in this file.

## [1.36.0] - 2026-12-17

### Seeds

- **Four new zones** join the pool:
  - **Ordina, Liturgical Town**: you arrive on its south approach and leave by its sending gate, which works as soon as you reach it, through the evergaol or with the Ordina Skip. The **evergaol puzzle now needs only two of its four flames**
  - **Sellia, Town of Sorcery**, between the town side of the Nox Duo's fog and a new sending gate in the Church of the Plague
  - **Frenzied Flame Proscription**: you arrive above it, at the old Morgott barrier, and leave by a fog at the illusory wall past its grace. That barrier is also a **second exit of Mohg, the Omen's arena**, open once he is defeated
  - **Divine Tower of Caelid**
- **Godrick the Grafted**'s arena gets a second exit: a fog in the doorway to the throne room, open once he is defeated
- **Godskin Noble**'s arena gets a third exit, at the upper lift of the Temple of Eiglay, open once he is defeated. The zone no longer spreads into the rest of the Volcano Manor
- **Leyndell** (both versions): the arch from the Queen's Bedchamber down into the Erdtree Sanctuary is sealed by a grey fog. Walking into Godfrey's or Gideon's arena from Leyndell was a dead end with no exit: those arenas now only come as their own boss zones
- **Enir-Ilim**: the window drop down to Belurat is sealed by a grey fog
- **Death markers now also show at warp exits** (sending gates, return portals, coffins, etc.)
- **Expedition**: bosses no longer drop weapons (combat consumables instead), and Sacred Tears come from major bosses only, as in Standard and Sprint

### Relay races

- **Take the baton from a teammate who is playing**: while you wait, hold F8 to take the baton from its holder
- In a boss zone, the waiting line names the boss your holder is fighting
- Fix: a baton passed right after a fog gate could leave the new holder with no zone name and no exits on their overlay
- On the race page:
  - The organizer can **change the team size** during setup
  - Members show their state as an icon (a torch for the holder, an hourglass while waiting, a flag once finished, ...) and a red dot when their mod is disconnected
  - The map names every runner of a team who played a zone, marks the zones several of them played, and no longer draws paths the team never took after a take
  - The layer comparison marks each baton swap and names who held the baton on each depth

### Casting

- **Cast Setup now works on relay races**: a **Teams** scene presents each team (members, races played, best time in the race's pool, style), each team's POV follows whoever holds the baton, the Quad, Focus and Duel cards show the team and its members, the Metro log names every baton pass, and the OBS collection export has a relay version
- **Intro, Talk, Pause and End scenes on any race**, not only on an event stage
- Fix: after a stage handed over to its next race, the Quad, Focus and Duel cards lost their avatars

### Winter

- **Mulled Wine** now restores 30 HP at a time (it gave only 3)

### Website

- **New skips**: Furnace Golem to Romina Skip, Ordina Skip, Fast Ordina Skip, Sellia Skip, Caelid Divine Tower Skip, and a Frenzied Flame Proscription strat

## [1.35.0] - 2026-12-02

### Relay races (Beta)

- **New race format: Relay**, a team race on a single seed. Teams of 2 to 6 runners share one run: **one runner plays at a time** and hands the baton to a teammate, while the others wait at the Roundtable Hold
  - **Each runner keeps their own character**: the baton carries the team's in-game time, its lit graces and its slain bosses, and you land at the entrance of the furthest zone your team reached
  - The **loot of each boss** the team kills (items and runes) goes to every member
  - Each runner plays **at most their share of the zones, plus one** (30 zones in teams of 3: 11 zones each), so everyone gets a turn
  - **The baton key (F8)**: when the baton is yours, press it to list your teammates, tap to move to the next one and hold to pass. While you wait, hold it to take the baton once it is free: a holder who disconnects has 60 seconds to come back before a teammate can take over
  - Every member starts a **New Game** and plays the whole race on that save
  - A runner who abandons goes out alone: **the team plays on** as long as one member is left
- **Teams** are set up on the race page: the organizer creates them, or lets the runners create their own. Runners join or move to a team, and each team picks the runner who starts
- Relay races allow no Elden Drift items, deathless or late join, and count on neither the Speedrun boards, the community stats nor the rewards

### Winter

- **Winter has come to every game mode**: snow on the ground, the roofs and the foliage, heavy snowfall, and Torrent becomes a **Frozen Reindeer** (thanks to Pandamygdala for the [Frozen Reindeer Mount](https://www.nexusmods.com/eldenring/mods/2691))
- **Winter theme**, in English and French: Christmas and New Year boss names and banners, and the Golden Seed and the Sacred Tear get new names and icons (thanks to Ayanee_Ksh for the icons, Mikshul for most of the names)
- **New Christmas mode**, non-competitive: **each new zone gives you a Gift** on arrival. Open it from your quick items for an effect that lasts until the next fog gate; a gift left unopened is lost there. Bonuses are more than twice as likely as maluses, the gifts behind the starting fog gates are always bonuses, and the final boss's always helps the fight
  - **Bonuses**: Reindeer's Breath (fast stamina recovery), Woollen Coat (40% less damage taken), Mulled Wine (slow HP regeneration), Shepherd's Star (40% more attack power), Seven-League Boots (twice the max equip load), Gold Coins (twice the runes, at boss arenas only), Candy Cane (10,000 runes)
  - **Maluses**: Night Before Christmas (darkness), Hangover (40% less max HP), Frost (half the max stamina, slow recovery), Firecracker (you explode 3 seconds later, for 300 HP)
  - And a lump of **Coal**, which does nothing
  - Thanks to Ayanee_Ksh for the gift icon

### Elden Drift

- The **Red Shell** now **explodes** on its target after its damage, and the **Lightning** sets off the same explosion before it slows and shrinks: it staggers the victim, without hurting them further or anyone around. The **Banana** makes its victim slip
- The item banners no longer darken the top of the screen: a soft band sits behind the banner alone

### Stats

- **Daily Seeds now count in your profile's Mode Stats** (runs and best time), like races

### Website

- **New skip**: Highroad Cave Skip

## [1.34.0] - 2026-11-20

### Elden Drift

- **New race format: Elden Drift**, a race with items. **Each boss kill gives you an item** (if you hold none), drawn by your place in the race: mild or defensive ones at the front, punishing ones at the back. Use it from your quick item slot
  - **At the front**: Rune Pouch (runes, more of them later in the race), Banana (damages the runner just behind you)
  - **At the front and in the middle**: Mushroom (infinite stamina for 30 s), Giant (everyone else grows huge for 15 s)
  - **In the middle**: Shield (held, not used: blocks the next item aimed at you), Ink (hides everyone else's exits on their overlay for 30 s), Junk Weapon (forces a junk weapon into the right hand of the runner just ahead of you)
  - **In the middle and at the back**: Red Shell (heavy damage to the runner just ahead of you), Hammer (everyone else fat-rolls for 15 s), Vanish (everyone else's character turns invisible for 15 s), Slow-mo (slows the runner just ahead of you for 15 s), Camera (first-person, upside-down or wide camera for the runner just ahead of you, for 15 s), Talisman Thief (steals a talisman from the runner just ahead of you, for good), Toxic Blossom (poisons everyone else)
  - **At the back**: Blue Shell (halves the leader's max HP for 15 s), Lightning (slows and shrinks everyone else for 15 s), Flask Stopper (blocks everyone else's flasks for 15 s), Star (invincible for 15 s, and items aimed at you are blocked), Unseen Foes (hides everyone else's enemies for 15 s), Hunter (sends Margit after the leader for 15 s)
  - The Banana and the Red Shell never kill, and the Blue Shell and the Hunter hit the leader **even if that is you**
- Elden Drift races are for community races only (no Daily Seed, Speedrun or event race), and count on neither the Speedrun boards nor the community stats
- Thanks to Ayanee_Ksh for the item icons

### Races

- **Rename a race** while it is in setup: the organizer gets an Edit button beside its title

### Daily Seed

- A streak can now bank up to **3 freezes** (was 2), from the Daily Seed of November 21st. The cap was briefly 7 from November 11th: if you hold more than 3, you keep them, and earn a new one once you are back under 3

### Stats

- **Boss kill times**: the mod now reports the moment each boss dies
  - The **layer comparison** of a race can show the time to the boss kill instead of the time spent on the depth (Boss kill / Depth time switch)
  - The **Boss tab** of the Stats page shows the median time to kill a boss, once it has five recorded kills
- A boss renamed over time (duos and trios named after the fight, for instance) keeps a single row in the Boss tab, under its latest name

### In-game

- A **fog gate crossed while disconnected from the server is no longer lost if you close the game** before the connection comes back: the mod sends it at the next launch, with the time you crossed it at

### Seeds

- **Major boss arenas now weigh differently in the early, mid and late game**, from the fight lengths measured in your races: a boss that drags on at high scaling counts for more there, so parallel paths have closer durations
- **Randomized minor bosses of the same depth are closer in fight length**: the longest one weighs at most twice the shortest
- **Chill**: enemy scaling now rises steadily through the run, instead of staying low early and ramping up hard at the end
- **Sprint** now always opens on a boss arena
- Dragons can no longer be drawn in the Demi-Human Chiefs' arena

## [1.33.0] - 2026-11-08

### LiveSplit

- **LiveSplit is now allowed**, as long as you don't use SoulSplitter (it writes the game timer). The mod links to LiveSplit on its own (the overlay says "LiveSplit linked"), switches it to Game Time, **starts the timer once you are in game, splits at each new depth and stops on the final boss**, with the same in-game times as the site
- **Download the splits files** from the site: one segment per depth, with "Personal Best" and "SpeedFog WR" comparisons
  - A **seed file**, whose segments are named after the zones and bosses of your best run on that seed (the seed's best run if you have none), from a seed page (Play this seed in Set Seed), or from the page of a Set Seed race or solo run
  - A **category file** (Depth 1, Depth 2, ...), compared against the Random Seed record and your own best run, from the Speedrun board's toolbar or the page of a Speedrun race or solo run
  - A seed still being run blind, such as a regular race on it, gives neither a record nor a personal best, so its pacing spoils nothing
  - "SpeedFog WR" is a separate comparison: right-click LiveSplit and pick Compare Against to use it

### Speedrun

- A **finished race or solo run shows on the boards right away** (it used to take up to 15 minutes)
- **Re-rolling the seed of a Speedrun race now asks for a reason**, sent to the admins with the seed you give up, and the race keeps counting on the boards. A Speedrun race whose seed was re-rolled without a report before this release no longer counts
- **Regular races get a fresh seed whenever the pool can spare one**, so they count on the Random Seed board. A seed an earlier race had already shown is drawn only once the pool runs low on fresh ones, and race creation warns you when a pool is in that state
- **Set Seed runs name every exit** in the overlay: the seed's map is public, so you see the next zone or boss instead of "???"
- The **Speedrun page lists the live and upcoming Speedrun and Set Seed races**, which no longer appear on the home page, the dashboard and the Races page (those list regular races only)
- Once your ranked solo run is over, its page's **New Run** opens the Start a run window of its category in Random Seed, and a Set Seed run gets a **Play Again** button on the same seed
- A **board or seed page link shared on Discord** (or anywhere else) now shows its own card: the category, the record, its holder and the seed, instead of the site's generic one

### Races

- New **trusted** role, granted by the admins: a trusted organizer can **start a race alone when it has a late-join window**, betting on late joiners, instead of waiting for a second participant

### Seeds

- **Chill** now scales up to **tier 16** (was 14) without its eight hardest major bosses: Malenia, Promised Consort Radahn, Dragonlord Placidusax, Bayle, Scadutree Avatar, Metyr, Godskin Duo and Valiant Gargoyles

## [1.32.0] - 2026-11-03

### Speedrun

- **New Speedrun page** in the navbar, with speedrun.com style boards (it replaces the speedrun.fog tab of the Stats page). Each game mode is a category with two boards:
  - **Set Seed**: every run, blind or replayed. **Any seed played since September 1st can be replayed**, as often as you like while its files are kept on the server, so you can route a seed and grind it
  - **Random Seed**: blind runs only, on seeds the runner had never seen
- The boards count races, Daily Seeds, event races and the solo runs started from the Speedrun page, on the seeds generated since **September 1st** (Elden Ring 1.17). A regular race counts unless it was **reset after its start**, its seed was **re-rolled without a seed report**, or it drew a seed an earlier race had shown before giving it up
- **Start a run** from a board: Random Seed or Set Seed (type a seed ID, or click **WR** for the record seed), solo or race
  - A **Random Seed solo run** gets a fresh seed nobody has played. Its page stays blind (no spoiler, no full map, no ghosts) until the run ends. It expires after 24 hours, and you cannot start a new one after leaving 3 unfinished within 24 hours
  - These solo runs get the races' **cheat tool detection**, and a finish counts only once you reached the final boss
- **Seed pages**: every played seed has its own page, with all the runs on it, its map, the replay and the layer comparison, and whether it can still be replayed. Click a board row, or the seed badge of a finished race, Daily Seed or Speedrun solo run, to open it, then replay the seed solo or open a race on it from there
  - A player who finished a run on a seed can **protect** it (up to 3 seeds), so its files are never deleted from the server (a seed out of its pool may otherwise lose them after 30 days without a run, unless it is among its category's 10 best). A seed that can no longer be replayed is struck through on the boards
- **OBS overlay** for the boards: the top players, the next ones cycling, and your own best pinned at the bottom

### Races

- **Rules update** for races, Daily Seeds and ranked runs: skips are allowed **within a zone**, but **no sequence break**: reaching a zone other than through its fog gate is forbidden
- **Your seed pack always carries the latest SpeedFog mod**, whatever the seed's age: the mod is added when you download it
- The left sidebar of the race and Daily Seed pages **folds away** to give the map more room

### Seeds

- The **Halloween theme** is over: new seeds get the usual boss and item names, icons and fog gates back
- **Gaol Cave** and **Dragonbarrow Cave** can no longer be entered at the drop-down into their boss arena (Frenzied Duelist, Beastmen of Farum Azula)

### Website

- **New skips**: Rennala Skip (Raya Lucaria Academy), Taylew Forge Skip, and a backwards route through Castle Ensis
- Fix: the **activity heatmap** of the Stats page counted a race at its start, so the async qualifiers piled up on the same few hours. Each runner now counts when they joined, and only if they played
- Fix: the **Before you race** window and other dialogs now scroll when taller than the screen

### Speedfog × Ignite Season One

- **Season One rewards**: the playoff runners get the **Kindled** name style, the Top 32 champion the **Phoenix** name style and the **Season One Champion** badge
- **No more bloodstains at the fog gates in event races** (qualifiers, playoffs, showcases), so a playoff runner can no longer read where their opponents died

## [1.31.0] - 2026-10-20

### Elden Ring 1.17.2

- **SpeedFog now runs on Elden Ring 1.17.2**

### In-game

- Fix: while the game reloaded the menu, the status line flashed 00:00:00 then --:--:--, the playoff cutoff countdown restarted from zero and the leaderboard gaps measured you at 0. The overlay now holds your last in-game time until your save is back

### Website

- **Duo and trio bosses are now named after the group** rather than one of its members (e.g. "Putrid Crystalian Trio" instead of "Putrid Crystalian (Staff)")
- A randomized boss arena is now named after the boss you fight there

### Casting

- **Download a ready-to-import OBS scene collection** from the Cast Setup panel: one file for the race, or one for the whole match that follows the stage from race to race. It carries every scene (Quad, Focus, Duel, Metro, Browser, and Talk once the panel knows the event and the stage), the runners' POV sources, placeholder scenes for your webcam(s) and the browser capture, and an audio scene (mic, Discord, music). The POVs' audio goes through OBS's mixer: they start muted, and a runner you mute stays silent
- **Match scenes follow their stage**. Between two races the scene stays on the previous one, then hands over to the next race once its seeds are released.

### Save Backups

- **Mid-warp saves are detected**: Elden Ring writes its save at the start of every fog-gate warp, in a state it cannot load back (infinite loading screen). A periodic backup now **waits for the warp to settle** (up to 45 s). When the game hangs mid-warp, the backup is **tagged warp** in the recovery menu, never offered as the default pick.

## [1.30.0] - 2026-10-13

### Speedfog × Ignite Season One

- **The playoff cutoff now runs on IGT**: every run must finish within **10 in-game minutes of the race's best time**. A crash, a relaunch or a save restore no longer costs you time against it
- New **Duel** scene: two runners head to head, with the gap between them
- New **Browser** scene: allows the caster to display the metro map and interact with it (zoom in/out, view node details, display the comparison graph, etc.)
- Display the players' current weapons

### Seeds

- **Zone durations recalibrated** from data
- **Ainsel River Main** leaves the zone pool
- Large bosses no longer land in the **Black Knife Assassin's arena** of Black Knife Catacombs
- **No more useless pickups**: an item you already hold the maximum of from your starting items or the care package (crystal tears, whetblades, Talisman Pouches, keys, ...) could also lie in the world or sit in a shop, often as a boss drop, where picking it up did nothing. Those copies are now **Rune Arcs**
- The **Spirit Spring jump at the back of Fort of Reprimand** (behind Edredd's chapel) is available again: the shortcut saves little time and rewards players who know it
- Fix: **Tarnished Pack owners could buy the Reverse-Bladed Sword** from the Twin Maiden Husks (and some other merchant gear) in every seed, items the other racers never saw. Those shop entries are now gone outside the Tarnished mode

### In-game

- **The leaderboard now centers on you**: the top 3, then the three runners ahead of you and the three behind, each gap measured **between you and that runner** (negative ahead, positive behind). Thanks to @Mitchriz for the idea.
  - **F10** now cycles between this layout, hidden, and the **top 10**
  - Pick the layout the overlay starts on in your settings
- The default **overlay font size** goes from 18 to 20 px

### Races

- **Compare runs depth by depth**: select two or more runners in the leaderboard of a race or a daily, and a **gap chart** follows the map's depths under it, with a **detail panel** setting their times beside the field's at each depth. It shows where you lost time: a slower branch, or a slower clear of the same zone. Thanks to @NPT for the idea.

### Save Backups

- **Restoring the right backup is easier**:
  - Backups keep a **permanent number**, so restoring one and relaunching no longer shifts the menu
  - Relaunching no longer erases an earlier launch's backups: **each launch keeps its own last 10**
  - The recovery menu **groups backups by game launch**, marks those already restored, and reminds you to pick one from before the problem
  - Your current save is **backed up before a restore**, so a wrong pick can be undone
  - A backup is **skipped while the save hasn't changed**, so a game stuck on a loading screen no longer fills the menu with copies of the broken save

## [1.29.0] - 2026-10-02

### Seeds

- **Halloween theme**, available in English and French (thanks to @Mikshul for most of the boss names)
- **Fairer boss draws**: when bosses are randomized, one of the quickest bosses and one of the longest can no longer share a layer (e.g. Soldier of Godrick never meets Commander O'Neil past the early game). Boss lengths are calibrated from race clear times, separately for the early, mid and late game, since some bosses take much longer at high scaling than others
- **Dragonlord Placidusax, Scadutree Avatar, Metyr and Bayle are back** among the final bosses they were removed from in 1.28.0, but Placidusax, Metyr and Bayle come up less often than before
- Four DLC NPC bosses (**Dancer of Ranah**, **Knight of the Solitary Gaol**, **Rakshasa** and **Red Bear**) are no longer drawn to replace other bosses
- Large bosses no longer land in the small arenas of the **Mad Pumpkin Heads** (Waypoint Ruins, Caelem Ruins) and the **Royal Revenant** (Kingsrealm Ruins)
- **Miranda's arena** and the **Fell Twins' arena** are no longer picked as zones
- Fix: dying in the arena of the **Ancestor Spirit** (Siofra River) or the **Regal Ancestor Spirit** (Nokron) could respawn you outside it, past its fog gate. You now respawn at the arena's fog gate.

### Speedfog × Ignite Season One

- Fix: **DNF ranking**. Runners who abandoned on the same deepest layer were ranked by when they gave up, so the longer you kept trying, the lower you ranked. They now rank by when they first reached that layer

### Races

- Add a **Cheat tool detection**: reports to the race organizer, who sees the flagged runner on the race page, and to the admins
- **Disqualifications and bans**: the race organizer (the admins on dailies) can disqualify a runner
- **Late join** now defaults to a 30-minute window when creating a race (was 10)

### Casting

- New **OBS caster scenes** for broadcasts: **Quad** (four POVs), **Focus** (one runner), **Metro** (the live map) and **Talk** (an event evening's standings, showcase matches included). The race's casters set them up from a **Cast Setup** panel on the race page, with position guides and a delay to stay in sync with the stream's video

## [1.28.0] - 2026-09-18

### Speedfog × Ignite Season One

These changes apply during the event:

- **Bosses no longer drop weapons**: their drops now carry combat consumables instead (Exalted Flesh, Golden Vow, pickled livers, boluses, throwing daggers, greases, ...)
- Sprint now gets the same care package as the other modes
- **Dragonlord Placidusax, Scadutree Avatar, Metyr and Bayle** are no longer final bosses

### Seeds

- **Dragons are banned from most arenas**: a randomized dragon now only lands in the larger ones
- **Fia's Champions** and the **Ghostflame Dragon and its skeletons** are no longer drawn to replace other bosses
- The boss pool keeps only the **Altus Tibia Mariner**
- The **Fire Giant** arena can now also lead onward by **burning the Erdtree** at the Forge of the Giants (mostly to prevent soft-locks)
- Fix: a few bosses placed in another boss's arena, such as **Hornsent**, still wore that arena's vanilla name on their healthbar (a Hornsent read "Ancient Hero of Zamor"). They now show their own name

### Auras

- New **random aura**: once you own at least two auras, the picker offers a **Random** tile that draws one of your auras for each race, daily or training session
- Fix: changing your aura while the game was running could leave your character **flipping between the old and the new aura** at each loading screen

### Website

- Fix: the **death skull in a training map's zone popup** no longer stretches the popup to full height
- Fix: on phones, the **navigation bar now wraps** onto extra rows instead of cutting off links

## [1.27.0] - 2026-09-08

### Elden Ring 1.17.1

- **SpeedFog now runs on Elden Ring 1.17.1**

### Seeds

- **The intro cutscene is gone** (courtesy to @psiphicode)
- The **Belurat main gate**, next to the first grace, now opens at startup
- Fix: **most boss helpers ignored enemy scaling**. The adds spawned alongside a randomized boss (Rennala's students, Commander O'Neil's soldiers, ...) were scaled to another arena's tier, or not at all. They now scale with their arena like the boss itself
- Fix: when the enemy randomizer places a **regular enemy in a boss arena**, its healthbar showed the arena's vanilla boss name. It now shows the enemy's own name

## [1.26.0] - 2026-09-02

### Tarnished Mode

- New **Tarnished** mode (you must own it to play)
  - Every starting class carries Tarnished Pack gear
  - The three Spectral Steed Regalia are unlocked from the start, and Torrent begins the run with a randomized skin
  - The Tarnished Pack weapons and invaders join the randomization pools

### Elden Ring 1.17

- thefifthmatt's **Item Randomizer is now on v0.12**, with full 1.17 support. The two limitations announced in 1.25.0 are lifted:
  - The **Idus Knight** and **Heavy Knight** starting equipment is **now randomized** like every other class
  - For Tarnished Pack owners, the **invasions in Radahn's arena is gone**
- the mod is no longer compatible with version 1.16

### Seeds

- **Shadow Realm Blessings no longer included in boss drops**
- **Shaded Castle** now uses only its main entrance as a spawn point
- **Summer is over**: the Sunbathing Outdoors mode retires, and boss names and banners drop their seasonal skins

## [1.25.0] - 2026-08-29

### Elden Ring 1.17

- **SpeedFog now runs on Elden Ring 1.17** (the Tarnished Pack update)
- Until thefifthmatt's randomizer is updated for 1.17, two limitations apply:
  - The two new starting classes, **Idus Knight** and **Heavy Knight**, are **not randomized**. You are allowed to use them in the meantime to get familiar with them
  - For Tarnished Pack owners, the **invasion in Radahn's arena is still present**. It will be removed in a future update
- To keep playing on an older game version while Steam updates the main install, the launcher can now target a **frozen copy of the game**: copy the `ELDEN RING\Game` folder before the update, then set the `SPEEDFOG_GAME_PATH` environment variable or write `game_path=<path>` in `%APPDATA%\SpeedFog\config.ini`. The setting applies to every seed

### Seeds

- **Fairer zone selection**: zones with no other zone of the same duration (**Messmer**, **Caelid Abandoned Cave**, ...) were systematically under-picked by the generator. They now show up at their fair share
- **Balanced routes**: the fastest and slowest paths from start to final boss can no longer drift more than 2 minutes apart on Sprint and 4 minutes on the other modes
- Zone durations recalibrated from race data
- **Boss Rush** and **Expedition** final tier lowered to 21 (from 23 and 25)
- The **Castle Ensis barred gate** and the **two one-way doors** of the Subterranean Shunning-Grounds sewer corridor now open at startup
- The **Academy Glintstone Key** and the **Rusty Key** are no longer given at start, and the Twin Maiden Husks no longer sell the **Sentry's Torch**
- Fix: the **Fog Rift Catacombs** spawn restriction to the main entrance was silently ignored. It now applies

### Races

- The **race rules now sit above the map**, and a **Deathless** race gets its own callout in the download modal and on the daily page
- When clicking a zone on the map, the **Visited by** list now highlights your own row and shows each racer's gap to the fastest clear of that zone

### Website

- **Race chats are now kept forever** (they used to be purged after 7 days), and opening a race loads its last 100 messages instead of 50
- Fix: **Poison, Blood and Occult weapons were missing** from the weapon tracking

## [1.24.0] - 2026-08-12

### Timer

- **The race timer now matches LiveSplit**: the mod backports [SoulSplitter's IGT corrections](https://github.com/FrankvdStam/SoulSplitter/wiki/IGT-in-soulsgames-explained):
  - **The timer is now framerate-independent**. Elden Ring silently drops a fraction of a millisecond every frame unless it holds a locked 60 FPS, so weaker machines quietly accumulated shorter timers. Every lost fraction is now restored, keeping IGT comparable across machines
  - **Blackscreen loading fades no longer count** (deaths, fast travels, fog gate crossings): fade length depends on your hardware, not your run, so the timer now freezes while the screen fades
- The overlay now **reveals your new zone the exact moment the loading fade ends**, instead of inferring it from the in-game clock

### Seeds

- **Launching a seed while Elden Ring is already running is now refused** with an error popup
- The **save-backup helper now stops as soon as the game exits**, instead of lingering in the background

### Mod

- The overlay's **death counter now wears SpeedFog's drawn skull**

## [1.23.0] - 2026-08-10

### Deathless

- New **Deathless** race option: one life for the whole run, your first death eliminates you

### Website

- **Sitewide visual refresh** following a new SpeedFog graphic charter
- Skip videos now **open on YouTube**, instead of playing in the small embedded player

### Seeds

- The Elden Ring **title screen now wears a SpeedFog badge**
- **Fog Rift Catacombs** now uses only its main entrance as a spawn point
- Fix: the **first phase of the Midra fight ignored enemy scaling** and kept its vanilla late-DLC stats whatever the arena's tier. It now scales with its arena like the boss itself

## [1.22.0] - 2026-08-01

### Saves

- **Wrong-save protection**: loading a save further along than your race save (a previous run's save, another character) now freezes your progress and shows a persistent warning banner instead of corrupting your timer

### Seeds

- Fix: **Radagon and the Elden Beast ignored enemy scaling**. Whatever the mode's final tier, they kept their vanilla stats and rune reward. They now scale with the final tier like every other boss
- Fix: **enemy scaling above tier 21 now actually applies**. The fog randomizer silently capped tiers 22-34 down to tier 21 stats. The endgame of **Hardcore, Hard Boss Rush, Expedition, and Boss Rush** now hits as hard as intended
- **Expedition**'s final tier lowered from 28 to 25 to compensate
- **Hardcore mode** now starts with **7 Golden Seeds and 4 Sacred Tears** (up from 3 and 2)
- New **Hardcore Boss Shuffle** mode
- The **Hard Boss Rush**'s final tier climbs from 28 to 32
- **Chill**'s final tier raised from 10 to 14
- **UWYG modes now use a dedicated item pool** with a much wider weapon selection dropping from bosses, while the other modes go back to the curated selection
- **Auto-upgrade equipped items**. It is now not necessary to drop weapons on the floor anymore.

## [1.21.0] - 2026-07-26

### Quit-outs

- **Quitting out now costs time**: the mod adds a **2-second penalty** to your IGT
- The map and leaderboard no longer risk re-detecting the wrong zone from your reload position after a quit-out
- Fix: quitting out right after killing a boss could respawn you at the **arena entrance** instead of where you stood when it died (for example in the **Starscourge Radahn's arena**)

### Seeds

- **Fort of Reprimand joins the zone pool**, carved out of Scadu Altus behind brand-new fog gates
- The **Invisible Black Knife Assassin** is excluded from the boss pool
- Fix: seed generation could fail when **Placidusax or Metyr** was the final boss
- Fix: the phantom skin wasn't applied ingame

### Zone Codex

- New **map icon in the navbar**
- New skips: **Backwards Route** through Caria Manor and the Quick Crystal Tunnel Skip

## [1.20.0] - 2026-07-21

### Chat

- You can now **react** to chat messages with 👍, 👎, 😂 or 😢
- You can now **reply** to a specific message

### Seeds

- **Enir-Ilim joins the zone pool**, cut in two by a brand-new fog gate at the top of the stairs before the Spiral Rise
- Renamed **Grand Library** and **East** zones for clarity

## [1.19.0] - 2026-07-17

### Stats

- The **ELO rating system has been removed**, along with the rankings leaderboard and the rating block on profiles
- The [stats page](https://speedfog.racing/stats) now opens on an **Overview** tab with community stats

### Rewards

- Victory rewards are no longer tied to ELO: the **Gold Aura** and the **Daily Crown** name style now reward your first weekly daily-seed championship, the **Silver Aura** your first public race win, and the **Cyan Aura** and the **Dawnrunner** name style your first daily-seed win

### Zone Codex

- Every skip now carries a **difficulty rating**, from one to five frogs
- New skips documented across the codex
- Zones now show their **fastest clear time** next to the median, and the zone index gains a sortable Fastest column
- The zone codex drawer is now also available on **training session** pages

### Seeds

- Fix: **quitting out** could respawn you at your last Site of Grace instead of where you stood. Position saving now works everywhere.
- A boss can no longer be placed in **its own vanilla arena**
- Burning the Erdtree is no longer an exit of the Fire Giant arena
- Placidusax is now more likely to be picked as the **final boss**
- Seed names now include the name of the mode

### Mod

- Exits leading to an already-discovered zone now show the **name of the boss** waiting behind the fog gate (when there is one) instead of the zone name

## [1.18.0] - 2026-07-09

### Zone Codex

- New [Zone Codex](https://speedfog.racing/zones): page lists every zone raced over the last 90 days with stats
- Zones document their known **skips**, with embedded videos
- During a race or a daily, clicking a zone on the map can open its codex sheet directly in the chat sidebar

### Tips

- New **tip ticker** on the race page: rotating gameplay tips over the map while waiting for the start
- New [Game Changes](https://speedfog.racing/game-changes) page: a reference of everything SpeedFog changes compared to the vanilla game

### Seeds

- Fix: helper enemies added by the enemy randomizer (e.g. **Godskin Duo** or the **Niall adds**) are now scaled to their boss arena's tier. They previously could inherit the surrounding map's default tier, spawning wildly under- or over-scaled
- Fix: **Borealis** wasn't considered as a dragon, so could be found in incompatible arenas

## [1.17.0] - 2026-07-05

### Races

- The race leaderboard on the website now matches the in-game overlay: rows follow the same ordering, and a **LiveSplit-style gap to the leader** is shown and updated live, identical to what the mod displays
- **Late join** (10-minute window) is now enabled by default when creating a race
- Public but invite-only races no longer ping the @Runner role on Discord
- Public scheduled races are now published to the [events.malenia.win](https://events.malenia.win) community calendar, with the participant list kept in sync as players join and leave

### Seeds

- Item Randomizer updated to **v0.12alpha**
- Randomized boss names now display correctly on every arena
- Zone rebalance: increased the weight of Mohgwyn Palace, the Stone Coffin Fissure, and Rykard. Mohgwyn Palace is now classified as a mini dungeon instead of a legacy dungeon

## [1.16.0] - 2026-06-21

### Seeds

- **Summer theme** (available in English and French)
- A much wider selection of weapons can now drop from bosses (thanks to Pirl)
- Torrent can be summoned again in the Astel, Ancestor Spirits, and Fia's Champions boss arenas
- Fix: the Crucible Spiritcaller Snail can no longer be placed in an arena the player can escape from

### Races

- Organizers can now set **custom rules** for a race (e.g. _"Powerstance forbidden"_): added in the advanced options at creation, and shown to players on the race page and in the seed download window

## [1.15.0] - 2026-06-18

### Rewards

- New **Speedfrog** green name style and a Frog badge, granted the first time you finish a race or daily seed
- New **Daily Winner** badge for everyone who placed 1st on at least one daily seed during the past week

### Seeds

- Removed the useless "Shadow Realm Blessing" entry from the Site of Grace menu: the DLC blessing submenu it opens is irrelevant in SpeedFog, since enemies are scaled by fog tiers rather than Scadutree leveling
- Reduced the weight of Leonine Misbegotten
- Zone cluster weights rebalanced from production data

### Daily Seed

- Redesigned the "Play now" button

### Website

- Seed packs now download natively through the browser, with progress, ETA, and resume support, instead of being buffered in memory
- Reworker about and help pages
- Removed the Beta badge from the site
- Added an easter egg

## [1.14.0] - 2026-06-13

### Seeds

- Removed the Caelid Guardian Golem from the boss pool
- Lowered the chance of Promised Consort Radahn (PCR) or Radabeast being picked as the final boss
- The default maximum number of parallel paths is now 3 (was 4)

### Mod

- The Elden Ring 1.12+ menu input delay is now removed by a dedicated DLL (`MenuInputDelayFix.dll`) bundled in every seed pack

## [1.13.0] - 2026-06-07

### Seeds

- **UWYG Boss Rush**: Rykard is no longer part of the boss rush
- Reduced the weight of the Volcano Manor stretch reached after Godskin Noble
- Six bosses downgraded to minor: Ancestor Spirit, Dryleaf Dane (Leda fight), Ancient Dragon-Man, Elemer of the Briar, Devonia, and Jori Elder Inquisitor
- Two outgoing fog gates from the same node can share a proximity group again: with balanced parallel branches, adjacent gates now create genuine path divergence between players instead of forcing everyone toward the nearest one
- Exclude DLC mausoleums from candidate arenas

### Modes

- Each mode can now define its own rules, shown as a **Mode Rules** section in the seed download window and in a quick popover on the mode's settings card

### Races

- Fix: the no-show timeout now waits for the late-join window to close before abandoning early registrants, so someone who registered ahead of an open window is no longer swept before it elapses

### Mod Overlay

- Fixed the leaderboard "+ N more" footer: when you rank outside the top 9 in a large race, it now counts only the players hidden below your row instead of also counting those already represented by the "…" separator
- The seed-mismatch banner now also fires mid-session: if a daily seed is rerolled while you are already running, the overlay flags your loaded seed pack as stale instead of noticing only at the next connection

## [1.12.0] - 2026-06-01

### Daily Seed

- Daily seeds now award points: finishing a daily scores points out of **100** based on your rank in the field, so a perfect week tops out at **700**.
- New weekly leaderboard: points add up across the week's daily seeds, with a Daily / Week toggle on the daily page to switch between a single day's standings and the running weekly totals
- The weekly champion(s) are now decided by total weekly points instead of by most first-place finishes
- Qualified abandoners earn points too: you score as long as you got past the first fog gate

### Seeds

- Demi-Human boss arenas are now classified as small
- New mode: **UWYG Boss Rush**, an "Use What You Get" linear boss rush

## [1.11.1] - 2026-05-28

### Seeds

- Fia's Champions downgraded to a minor boss
- Parallel branches in the same graph layer now have closer weights, so sibling paths have more comparable durations

### Mod

- Support for Elden Ring 1.16.2

## [1.11.0] - 2026-05-28

### Seeds

- Removed the vanilla Stake of Marika at Mohg and Astel, which could respawn the player outside the boss arena and softlock the run
- Hardcore mode: Lamenter's Gaol keys are now part of the item pool, Gargoyles nerfed

### Races

- Quit-outs are now allowed by the rules

### Stats

- New weapons tracking: the mod reports your equipped weapons (one or two hands) every second, attributed to the zone you are in
- Race leaderboard rows show the dominant weapon combos used by each participant, with a popover detailing the top combos and their share of time played
- Metro map node popups show the dominant weapon combo used in that zone across the field
- New "Weapons" tab on the stats page

## [1.10.2] - 2026-05-22

### Seeds

- Lightning Divine Warrior is now a regular boss instead of a major boss
- Dragon bosses disallowed in additional arenas
- Darklight and Scorpion catacombs: only main entrances are used as spawn points
- Zone weights rebalanced so parallel paths at the same depth have closer durations
- Aging Untouchables can now be damaged without parrying them

### Races

- Public races now require a scheduled start time

### Training

- Removed the "Slow run" option

## [1.10.1] - 2026-05-20

### Seeds

- Volcano Hallway: exit fog gates restricted
- Crucible Knight Duo removed from the boss pool
- Dragon bosses can no longer spawn in arenas that are too small for them

### Mod Overlay

- Visual refresh: overlay now follows the SpeedFog graphic charter
- Fix: reloading a stale save mid-session could leave a finish flag set in game memory, preventing a fresh run from ever firing its finish. The mod now detects save reloads and flushes per-save flag state

## [1.10.0] - 2026-05-17

### Seeds

- New zones added:
  - Nokron
  - Pre-Nokron
  - Ainsel River start
  - Main Ainsel River
  - Deeproot Depths
  - Stone Coffin Fissure
  - Ancient Ruins of Rauh
- Haligtree and Elphael downgraded to mini dungeons
- Minor elite ennemies removed:
  - Lobster
  - Large Bigmouth Imp
  - Golden Leonine Misbegotten
  - Omen
  - One of the Fire Knights
  - One of the Smith Golems
- Boss Rush: major-boss pool size per generation reduced from 15 to 12 so the pool is no longer exhausted near the end of the graph and silently replaced by minor bosses, yielding a more balanced run
- Multi-phase bosses are no longer swapped between them
- When several paths converge on the same node, the merge now reuses a single canonical entry fog gate, preserving that node's exit capacity
- Fix: two outgoing fog gates from a single node can no longer share a proximity group, so parallel branches actually spread across the area instead of clustering on adjacent gates
- Fix: many previously inert candidates (Rugalea, Death Rite Bird Charos, and ~70 others) now appear as minor bosses

### Item Randomizer

- Sacred Flask Upgrades (Golden Seeds, Sacred Tears) now spawn on major bosses, DLC revered spirit locations and DLC forges rewards
- Removed drop of useless key items: Rusty Key, Academy Glintstone Key, both Dectus medallion halves, both Haligtree Secret medallion halves, and the Hole-Laden Necklace

### Daily Seed

- Reaching a 14-day daily streak now permanently grants a new Molten Aura phantom skin

## [1.9.0] - 2026-05-14

### Daily Seed

- New daily streak system: a counter of consecutive qualifying days on the daily, displayed alongside the daily week grid and on your profile next to a best-streak high score
- Eligibility: a daily counts toward your streak as soon as you make it past the first fog gate. You don't have to finish, abandoning after reaching the second zone still credits the day; registering without playing or skipping the daily entirely does not
- Freezes catch missed days automatically before the streak breaks. You earn one every 7 consecutive qualifying days, capped at 2 in stock; each missed day consumes one. With both saved you can miss up to two days in a row before the streak resets

## [1.8.0] - 2026-05-12

### Daily Seed

- Live projected leaderboard in the in-game overlay during daily races: replays from earlier runners are projected against your current IGT and pushed once per second, so you always see where you stand

### Seeds

- New exit-driven seed generator: every fog gate of a given zone is routed to a zone of the next depth, up to the number of zones available at that depth, yielding more varied connections
- Improved weight balancing between zones at the same depth, so parallel paths have closer durations
- Boss Rush mode: more major bosses and up to 3 parallel paths per depth
- Removed Colossal Fingercreeper from the boss pool
- Removed Farum Azula Temple as a possible legacy dungeon
- Item Randomizer: boss scale and phase HP options are now set explicitly

### Races

- Fixed a stale-save bypass that could grant an unintended finish when reloading a save with a finish flag already set

### Rewards

- Weathered name template recolored to a warm bronze

## [1.7.1] - 2026-05-07

### Daily Seed

- Week-grid navigation on the daily pages, with inline prev/next controls and bounded earlier nav
- Disable inactivity monitor on daily seeds

### Seeds

- Removed the balcony above Godskin Duo
- Reverted the loader from ME3 back to ModEngine 2, because of intermittent in-game stutters

### Stats

- New stats cards on /dashboard and /user/[username], with a weekly activity series

## [1.7.0] - 2026-05-02

### Rewards

- New rewards system: badges and name templates, equipped from /settings and shown in chat, leaderboard, profile, and the in-game overlay
- Phantom skins: equip a cosmetic phantom aura that shows on your character in-game and on your avatar on the website

### Daily Seed

- New Daily Seed feature: a fresh seed every day, shared by everyone

### Races

- Late-join window: auto-finish is held off during the window, and the no-show cutoff is scoped per participant

### Seeds

- Add Haligtree Town as a legacy dungeon
- Stormveil's barred gate is now open at startup
- Boss arena fixes: Vaillant Gargoyles excluded from two-phase arenas
- Tuned arena and boss sizes
- Sprint pools now include only remembrance bosses as final ones
- Migrated from ModEngine 2 to ME3
- SpeedFog now ships with a Linux launcher alongside the Windows one

## [1.6.0] - 2026-04-22

### Races

- Late-join mode: organizers can keep registration open after the race starts. Running races show an "Open" badge with a deadline countdown and a Join button in the sidebar
- Auto-end: organizers can set a maximum race duration, after which the race automatically finalizes and any unfinished runners are marked as abandoned

### Seeds

- Boss randomization now respects arena compatibility (thanks to Ignite's [Boss Arena Randomizer](https://github.com/ignitesouls/BossArenaRandomizer))
- Updated list of elite enemies used as minor bosses
- Ancestor Spirit reclassified as a minor boss
- Fia's Champions can't be in a two phase arena anymore (fuck you)
- Drop-in entrances into major boss arenas are no longer used as a major boss (e.g. Red Wolf of Radagon)
- Hardcore mode: minor bosses are now randomized
- Hardcore mode: care package removed
- Varied run-complete messages

### In-game

- Race-ends countdown in the overlay, with a warning color when under 30 minutes remaining

### Website

- Rich link previews: race pages now generate a dynamic social image, with scheduled times shown in the organizer's timezone
- Pool selection replaced by a compact tab bar on the training and race creation pages
- Pool settings card simplified
- Zones stats window shortened to 30 days to better reflect the current meta

## [1.5.10] - 2026-04-16

### Seeds

- Minor boss randomization: add elite ennemies:
  - Colossal Fingercreeper
  - Crucible Knights (including Devonia)
  - Divine Bird Warriors (Lightning, Frost and Wind)
  - Elder Lion
  - Fire Knights
  - Fire Prelates
  - Giant Death Crab
  - Guardian Golem
  - Hornsent
  - Lobster
  - Omen
  - Runebear
  - Smith Golem
- Divine Beast Dancing Lion and Basilisks excluded from minor boss randomization
- Patches excluded from boss candidates

### In-game

- Fix: leaderboard now keeps the "ready" / "registered" label for pre-launch players once the race starts, instead of switching to a misleading "1/N" layer count

## [1.5.9] - 2026-04-15

### Seeds

- New mode: Boss Rush, made exclusively of boss arenas and major bosses, no legacy dungeons or mini dungeons
- Most major boss arenas can now be used as pass-through path candidates (their entry can serve as an exit), increasing topology variety
- Redmane Castle boss excluded from candidates, as it can be missing when the Radahn festival is active
- Chill mode: minor bosses are now randomized and swapped between each other
- Rebalanced final boss probabilities
- Bloodstain height reduced for better in-world readability

### Website

- Renamed "pool" to "mode" and "layer" to "depth" across the UI

## [1.5.8] - 2026-04-10

### Seeds

- Boss arenas now lock their exits when entered, making it impossible to skip a boss by walking through without engaging it
- More boss arenas can serve as pass-through path candidates, since exit restrictions are no longer needed to prevent skips

### In-game

- Death markers now appear only at exit fog gates, focusing the visual signal on where it best indicates zone difficulty
- Fix: prevent state desync after network blips

## [1.5.7] - 2026-04-07

### Seeds

- Bosses in multi-boss fights are now swapped between each other on Boss Shuffle, Expedition, Sprint, and Standard pools
- Chill seeds now feature more major bosses and fewer mini dungeons
- Arena size is now taken into account when randomizing bosses
- Recalibrated zone weights from observed race data (797 participants, 153 seeds)
- Rebalanced item distribution: reduce ashes of war to 35, added staves, seals, shields and 51 melee weapons
- Sainted Hero's Grave excluded from mini dungeon candidates
- Well Depths Key and Hole-Laden Necklace removed from guaranteed key items
- Seeds now always branch when only one path exists, improving topology variety
- Fix: Gideon can no longer be skipped via side exits in his arena
- Fix: save file backup no longer interferes with Elden Ring's autosave during compression

### Website

- Welcome panel now shows gameplay tips, Sprint is pre-selected and marked "Recommended" on the training page for new players
- Improved race creation form defaults and UX
- Redesigned pool settings display on race pages
- System messages now appear in public chat when a player finishes or abandons
- Fix: personal highlights (Speed Demon, Zone Wall) now compare against the runner-up instead of the mean, reducing false positives
- Fix: seed reroll now properly broadcasts the updated race state

### Performance

- Multiple server and database optimizations for higher spectator concurrency

## [1.5.6] - 2026-04-04

### Chat

- Dual-channel chat: racers coordinate in a private Participants channel during the race, then unlock Spoilers on finish to discuss freely without spoiling others still playing. Messages are persistent and restored on reconnect

### Seeds

- Mimic Tear and Ancestor Spirit classified as major bosses
- Castle Sol now uses its main entrance only
- Godskin Duo arena restricted to front left exit
- Bayle's arena entry can no longer be used as an exit
- Grafted Scion boss arena entry can no longer be used as an exit
- Leyndell Colosseum no longer grouped with Gideon entrances on the bedroom cluster
- Standard pool rebalanced: more major bosses (10, up from 8), fewer mini dungeons (6, down from 8)

### Website

- The website URL is now [https://speedfog.racing](https://speedfog.racing)

## [1.5.5] - 2026-04-01

### Stats

- Fixed systematic ELO deflation that unfairly penalized active players
- New players now calibrate faster with adaptive K factor during their first 10 races
- Zone and boss stats count abandoned runs as backtracks at the player's last visited location

### In-game

- Grace sit animation is now faster
- Standup animation is now instant

### Website

- Seed reporting: re-rolling a seed now lets you flag it as buggy with an optional reason
- Improved personal highlight detection (Boss Slayer, Clean Streak, Lead Lost)

## [1.5.4] - 2026-03-31

### Stats

- ELO fairness: rating changes against provisional players are now weighted by their confidence, and race winners can no longer lose ELO

### Seeds

- Fix: Colosseum fogs no longer incorrectly grouped with Godfrey/Gideon fogs in Leyndell

### In-game

- "Heavy door opened" text popup no longer appears when opening doors in catacombs
- Fix: "Repeat warp" grace menu works correctly again for Maliketh

## [1.5.3] - 2026-03-30

### Stats

- Private races are now excluded from ELO calculations

### Seeds

- Starting weapons upgraded to +25 on Expedition, Chill, Sprint, Standard, and Boss Shuffle pools
- Starting runes increased to 40k on Expedition, Sprint, Standard, and Boss Shuffle pools
- Reworked item distribution: ashes of war, and crystal tears now placed at key locations
- Golden Trees and Marika Churches are now key item locations
- Dragonkin Soldier of Nokstella classified as major boss
- Added conflict between Radahn and Redmane Castle boss to reduce the risk of Radahn's festival being active
- Fix: custom weapons with ashes of war now upgrade correctly

### In-game

- Fix: run complete banner no longer replays when warping between zones
- Fix: burning the Erdtree no longer disrupts zone tracking for the rest of the run

### Website

- Open registration visibility: joinable races badge in navbar, "Open" badge and Join button on race cards, "Races to Join" section on dashboard
- Replay Metro map respects player selection filter
- Improved Metro map label contrast for accessibility and @Mitchriz
- Fix: entrance nodes hidden correctly in progressive Metro map visibility

## [1.5.2] - 2026-03-28

### Stats

- ELO revamp: ratings now factor in seed difficulty, field strength, and number of races played, with a confidence badge on the leaderboard.
- Dominant traits use percentile ranking with descriptive labels (e.g. "Top 5% Rusher")

### Seeds

- Runes are awarded directly rather than through Lord's Runes
- Starting runes reduced (Chill: 150k to 100k, others except Hardcore: 100k to 25k)
- Starting class weapons upgraded to +24 on all pools except Hardcore
- Whetstone Knife given on all pools
- Lamenter's Gaol keys removed from Hardcore pools
- Colosseum entrance grouped with Gideon/Goldfrey fogs to prevent adjacent entry/exit pairs
- Snowfield tunnel restricted to its main entrance gate
- Fix: Spirit Calling Bell now correctly usable

### In-game

- Fix: gap timing updates correctly on the last layer when the leader finishes

### Races

- Editable combobox for scheduling race time

## [1.5.1] - 2026-03-26

### Seeds

- Zone weights recalibrated from observed race data (316 participants, 65 seeds), improving run pacing accuracy
- Weight-matched cluster selection: parallel branches now correctly pick zones with similar difficulty, producing more balanced splits

### Races

- Personal highlights on finished race pages: 15 detectors across combat, pathing, and competitive categories surface your standout moments (boss slayer, smart backtrack, comeback, and more)
- Fix: private races now appear in the race listing for participants, organizers, and casters
- Fix: participant list now updates in real-time for spectators when players join or leave during setup

### In-game

- Fresh save validation: the mod rejects stale saves (IGT > 15s) when joining a race or starting a solo session, preventing corrupted zone data. Starting a New Game clears the rejection

### Metro map

- Fix: player trailing paths no longer draw straight lines across the map on backtracks
- Fix: zoomed metro view stays centered on finished players in the OBS overlay instead of switching to full map

## [1.5.0] - 2026-03-25

### Death markers

- Bloodstain visuals now appear at fog gate entrances where other players have died, revealing zone difficulty at a glance. Markers are activated dynamically as deaths occur during the race.

### Seeds

- Fix: Godskin Noble entry can no longer be used as exit, preventing broken paths
- Fix: path splits no longer reuse a cluster already picked by a passant branch

### In-game

- Fix: death marker flags are re-applied after exiting a loading screen
- Fix: overlay now shows IGT instead of a permanent "GO!" message on reconnect

### Races

- Ephemeral race chat: participants can exchange messages during a race via a collapsible sidebar
- Organizer controls moved to a compact toolbar under the DAG
- Open registration and max participants can now be updated after race creation

### Website

- Pool settings card now visible on solo session detail pages
- Various UI polish (OBS button, scrollbars, badges, icons)

## [1.4.4] - 2026-03-22

### Seeds

- Final boss is now selected from a weighted pool instead of uniform random, for better variety across runs
- Sentry's Torch sold at Roundtable Hold on all pools except Hardcore
- Malenia nerfed on Chill seeds
- Minor boss randomization disabled on Hardcore seeds
- Fix: Earthbore Cave boss can no longer use entry as exit, preventing broken paths

### In-game

- Zone reveal now triggers at the end of the loading screen instead of using a suspense countdown

## [1.4.3] - 2026-03-21

### Stats

- Boss stats now show the actual randomized boss name instead of the vanilla boss name
- Multi-phase bosses (e.g. Rennala, Fire Giant) are now tracked with both phase names
- Abandoned races are now included in profile stats, pool stats, and dashboard

### Seeds

- Starting tier set to 3 on all pools (Sprint and Hardcore now match Standard and Chill)
- Legacy dungeons are no longer forced as the first layer on Hardcore seeds
- Fewer final boss candidates on Standard and Hardcore seeds
- Rennala's arena and Midra can no longer serve as through-pass zones, since the boss fight can be skipped
- Royal Ancestor Spirit and Valiant Gargoyles are now classified as major bosses

### In-game

- Overlay now shows the current layer number when backtracking
- Fix: zone reveal delay was sometimes bypassed, briefly showing the next zone early

## [1.4.2] - 2026-03-19

### Stats

- New global stats page with ELO leaderboard, zone analytics, boss analytics, and play styles
- ELO rating system with margin-of-victory scoring
- 7 behavioral traits: Rusher, Cautious, Explorer, Pathfinder, Boss Slayer, Resilient, Rage Quitter
- Play style traits on user profiles, ELO rating in profile header
- Zone stats: deadliest, most backtracked, slowest, and fastest zones
- Boss stats: kill rates, average deaths, and backtrack ratios for major bosses
- Players with fewer than 3 completed races are hidden as provisional

### Seeds

- Save backup system: seed packs now include an automatic backup daemon and recovery scripts for Windows and Linux
- Convergence and fallback zone selection uses weighted random picks for more even type distribution across the map
- More boss arenas (Morgott, Hoarah Loux, Godskin Noble, Gaius, Romina) can now serve as split points, since entry fog gates can also be used as exits
- New proximity groups for Stranded Graveyard and Shadow Keep Storehouse elevator fogs
- Maximum parallel paths reduced from 4 to 3 on Hardcore seeds

## [1.4.1] - 2026-03-18

### Seeds

- Margit and Morgott can no longer both appear in the same run
- Sewer barred gates in Subterranean Shunning-Grounds are now opened at game start
- Proximity groups for Leyndell, Academy, and Farum Azula prevent entry/exit pairs from using adjacent fog gates
- Mohgwyn Palace added to the generation pool
- Spirit Calling Bell given as a starting item, enabling spirit ash summoning from the start
- Fix: tiers no longer regress between layers
- Fix: recently-split branches no longer get immediately consumed by a rebalance on an unrelated branch
- Fix: rebalancing now works with 2 parallel paths (merge-first strategy), producing better-paced maps
- Fix: crosslinks now work through sequences of boss arenas
- Fix: vanilla Stake of Marika at Radahn no longer causes a softlock by respawning outside the DAG

### Races

- Inactivity timeout increased from 15 to 30 minutes
- Sprint Final now measures time spent on the final boss specifically, instead of summing all final-tier zones

### Solo

- New expedition pool for long runs (~5h, 90-100 layers)
- Discord notification when starting a solo run while live on Twitch

### In-game

- Fix: zone detection after death no longer incorrectly backtracks to an adjacent zone

### Metro map

- Fix: large DAGs (100+ layers) are now readable with dynamic max zoom

## [1.4.0] - 2026-03-14

### Seeds

- Starting tier raised from 1 to 3 on Standard and Chill
- Maximum parallel paths reduced from 4 to 3
- Sprint pool expanded with more bosses and a higher final tier
- Maps have fewer long linear stretches: branches are now more evenly spaced with automatic rebalancing
- 5 new zones added to the generation pool: Castle Morne, Dragon's Pit, Scadu Altus Catacombs, and Shadow Keep West Rampart
- Cross-links can now reuse entry fog gates, creating more shortcut opportunities
- Boss Shuffle: the final boss is now also randomized (a bug causing instant deaths on multi-phase bosses has been fixed)
- Fix: zone detection completely reworked: fog gate tracking is now significantly more reliable

### In-game

- Fix: gap timing no longer shows gaps larger than your own play time when entering a zone late
- Fix: gap timing no longer jumps to +0:00 when falling behind the leader's pace

### Website

- New changelog page: view all updates directly on the website
- Help page redesigned as "How to Play"
- Difficulty curve now shown in pool settings
- Fix: login link on the race detail page now works correctly

## [1.3.5] - 2026-03-09

### Seeds

- Care package expanded: weapon pool grows from 18 to 43 weapons covering all categories, armor pool from 6 to 15 pieces per slot with light/medium/heavy options
- Final tier rebalanced across pools: Chill and Sprint lowered from 12 to 10, Standard from 20 to 18
- Fix: generated maps no longer exceed the configured maximum layer count
- Fix: seed discard now processes all pools instead of only the first one

### Races

- Seed pack can now be downloaded while the race is running, not just during setup
- Fix: scheduled time now shows "To be defined" instead of being hidden when no time is set

### In-game

- Fix: backtracking through fog gates is now properly detected. Event flags are cleared after capture so the game can re-trigger them on revisit
- Fix: ambiguous zone detection after death or remembrance now picks the most recently visited zone instead of an arbitrary candidate

### Metro map

- Fix: player path lines no longer draw straight lines across the map after a teleport. Paths now break at teleport gaps

### Website

- Fix: abandoned players now see the full metro map instead of the fog-of-war view

## [1.3.4] - 2026-03-06

### Seeds

- Boss randomization now supports 3 levels: none, minor bosses only, or all bosses (previously just on/off)
- Minor boss randomization enabled on all pools except Chill; Boss Shuffle pool now randomizes all bosses including major ones
- Rusty Key added to starting items, no more Gostoc detour at Stormveil
- All crafting recipes unlocked from the start
- Smithing stones, gloveworts, and crafting materials are now randomized
- Talismans, notable weapons, and crystal tears now appear at seedtree, church, and cross locations
- Fix: somber smithing stone shop prices now match normal weapon upgrade costs
- Fix: cross-links no longer connect zones that are too close together geographically
- Fix: multi-zone boss clusters no longer leave broken exits

### Races

- Countdown (10→1→GO!) at race start
- At least 2 participants required to start a race

### In-game

- Fix: phantom path lines no longer appear on the overlay after fast-travel or teleport
- Fix: zone detection after loading screens is now more reliable

### Metro map

- Layer number displayed in the node popup

## [1.3.3] - 2026-03-03

### Seeds

- New "Chill" pool for relaxed races: generous starting resources, gentler difficulty curve, and more legacy dungeons
- Difficulty scaling tuned per pool: Chill eases you in with a gentle plateau, Hardcore ramps up sharply in the endgame
- Boss and mini dungeon proportions adjusted, zones limited to 2 entrances max
- Fix: legacy dungeon zones now show location names instead of boss names (e.g. "Academy of Raya Lucaria after Red Wolf" instead of "Red Wolf of Radagon")
- Maps can now split and merge independently, so wider splits no longer force faster convergence

### Solo

- OBS metro map overlay for solo training sessions, so streamers can now show their training runs in OBS
- Cancelled and abandoned sessions are now distinct: sessions where you never connected are marked as cancelled and excluded from your solo run counter

### Streaming

- OBS metro map overlay font size can be set via URL parameter for easier readability tuning

### In-game

- Fix: gap timing for other players no longer jumps every second in the overlay
- Fix: zone tracking no longer conflicts with item spawn flags on seeds with 100+ connections
- Fix: backtracking via death or teleport now correctly records zone history

### Website

- Settings onboarding banner for new users pointing to language and overlay options
- Highlight selection improved with more varied results and community highlights prioritized over individual ones
- Fix: nodes no longer clipped at edges in follow mode
- Fix: duplicate zones no longer appear across highlight cards

### Translations

- Improved French translations with proper contractions and elision rules (e.g. "de Astel" → "d'Astel")
- Fix: exit fog gate descriptions now use the correct text variant

## [1.3.2] - 2026-02-28

### Logic

- Zone history now tracks backtracking: when a player returns to a previously visited zone, time and deaths are correctly attributed to each visit instead of being lumped with the wrong zone
- Players who don't connect within 15 minutes of race start are automatically abandoned, and the race auto-finishes if all remaining players are done

### Seeds

- Cross-links enabled on all pools: fog gates can now connect distant branches, creating shortcuts and more route variety
- Standard pool now requires at least 2 legacy dungeons per seed

### Streaming

- Casters can self-join a race with a "Cast this race" button, no need for the organizer to add them manually
- LIVE badge on the leaderboard and caster list for participants and casters currently streaming on Twitch

### In-game

- Gap timer now freezes when you finish or when the race ends, instead of continuing to tick
- Fix: players on the same zone are now sorted by who arrived first instead of total IGT
- Fix: gap timing for other players updates smoothly in real-time instead of jumping on each server update

### Website

- Fix: time spent now shows correctly for abandoned players in the zone popup
- Fix: Discord notifications are now sent when a race auto-finishes due to all players abandoning

## [1.3.1] - 2026-02-27

### Logic

- Cross-links between DAG branches: fog gates can now connect parallel paths, creating alternate routes and more interesting race decisions
- Final boss candidates restricted to Remembrance bosses across all pools

### Solo

- Mark a solo session as a "slow run" to exclude it from your performance stats, useful for casual runs, testing, or practice sessions

### In-game

- LiveSplit-style gap timing in the leaderboard overlay: gaps stay fixed while within the leader's pace, then grow in real-time when falling behind. Gaps ahead of the leader's pace are shown in green, gaps behind in red

### Metro map

- Zone click popup on the race replay: click any node during replay to see entrance/exit details and visitor stats
- Fix: abandoned players no longer orbit endlessly on the race replay

### Streaming

- OBS overlay configuration panel: set max leaderboard lines and enable auto-follow for the DAG overlay
- Live player dots on the DAG overlay during a running race
- Follow mode for the DAG overlay: the camera automatically tracks player progression with trailing paths
- During setup, the DAG overlay now shows the real map structure (labels hidden) so streamers can position their OBS overlay before the race starts

## [1.3.0] - 2026-02-26

### Logic

- Zone weights recalibrated from production race data, so run lengths are now more balanced and predictable
- Traversal constraints prevent degenerate seeds where entry and exit fog gates are right next to each other (Stormveil, Academy, Haligtree, etc.)
- Multi-zone boss areas where the boss can be skipped (e.g. Ashen Leyndell) are no longer treated as mandatory boss encounters
- Boss zone weights now use a phase-based system (multi-phase bosses like Rennala, Messmer, Fire Giant count double) instead of timing data
- Fix: zone tracking could resolve to an unexplored zone on death or fast travel
- Fix: shared exit fog gates no longer silently drop event flag registrations, fixing ~40% of seed build failures
- Fix: 3 DLC key items (Hole-Laden Necklace, Well Depths Key, Messmer's Kindling) excluded from randomization, fixing 60% of remaining seed build failures
- Fix: Sealing Tree zone tracking no longer breaks due to a vanilla event flag conflict
- Fix: Fissure preboss zone excluded from clustering to prevent broken paths

### Seeds

- Boss zone names now consistently show the boss name (e.g. "Leyndell - Godfrey" instead of "Leyndell - Erdtree Sanctuary")
- All minor boss types (Miniboss, Night Miniboss, Dragon Miniboss, Evergaol) now swap with each other in Boss Shuffle mode
- Hostile NPCs now randomize among themselves instead of being left in their original positions
- Training pools aligned with their race counterparts
- Pool settings now display stonesword keys and gargoyle poison status
- Maps can now branch into up to 4 parallel paths (previously 3), producing wider and more varied race maps
- Split probability increased across all pools, so race maps now branch much more frequently, reducing long linear stretches

### Solo

- Ghost replay: watch previous participants' runs on the training map as animated ghosts
- Start and end datetimes now shown on training detail page

### Races

- F1-style gap timing in the leaderboard overlay: each player sees their time gap to the leader, using split times for running players and final time delta for finished players
- Players can now abandon a running race via a "Rage quit" button on the race page
- Inactive players (IGT unchanged for 5 minutes) are automatically abandoned
- Add to calendar button (Google, Apple, Outlook) on scheduled race pages
- Discord bot integration: scheduled events are automatically created and synced with the race lifecycle, and @Runner is mentioned on race creation
- DNF players are now sorted by progression (furthest first) instead of arbitrary order

### In-game

- Your own entry is always visible in the leaderboard overlay, even when the board is full
- During setup phase, the overlay shows participant status (ready/not ready) instead of progress
- Fix: ready status now uses orange to match the website leaderboard colors

### Website

- Finished race cards now show the winner's name and avatar
- Recent results section added to the homepage
- Player search bar in the navigation bar
- Fix: profile links on leaderboard player names now work correctly

### Translations

- 40+ new French translations for full coverage
- Entrance text and exit labels are now translated on the metro map
- Fix: possessive patterns now match zone names with or without "'s"

## [1.2.0] - 2026-02-23

### Logic

- Completely reworked seed generation algorithm: zones are now selected cluster-first, producing more varied and balanced paths
- 5 additional major boss correctly integrated: Hoarah-Loux, Gideon, Placidusax, Putrescent Knight, and Rennala
- Radagon/Elden Beast is now a valid final boss. The Erdtree warp now correctly forces Maliketh's defeat, preventing the softlock where Erdtree thorns blocked access
- Major bosses with a single fog gate (Messmer, Malenia, Bayle, etc.) can now appear as pass-through zones mid-run, not just as final boss dead-ends
- Great Runes are now pre-activated at the start of a run to prevent a softlock at Fia's Champions
- Fix: zone tracking could resolve to an unexplored zone on death or fast travel

### Seeds

- 6 Stonesword Keys given as starting items
- Miquella's Cross locations can now contain key items and flask upgrades
- Training pools aligned with their race counterparts

### Race Replay

- Animated race replay on the metro map: watch all participants progress through the map in real time
- Playback controls: play/pause, speed adjustment, and seekbar
- Player tokens show skulls on death and a crown for the winner
- Toggle between the static map and the animated replay

### Race Highlights

- Automatically generated post-race highlights: fastest zones, closest finishes, death-heavy areas, and more
- Highlights are displayed on the finished race page with interactive links to the relevant zones on the map

### Metro map

- Death skull icons on nodes where players died
- Node popup now shows your own visit stats (time spent, deaths) during a race
- Entrance/exit labels prefixed with "From"/"To" for clarity

### Website

- "Training" mode renamed to "Solo"
- Seed pack download now shows a confirmation modal with rules and installation steps
- Dashboard activity rows show more details and color-coded status
- Game rules section added to the help page

## [1.1.1] - 2026-02-21

### Seeds

- Seedtree and church added as key item placement locations
- Fix: boss arena exits are now pruned from one-way entry zones

### In-game

- Per-zone death tracking with death counter in overlay

### Metro map

- Node popup now displays the randomized boss name
- Entrance fog gate names displayed on connections between zones

### Website

- Dashboard and profile redesign with stat cards and per-pool stats table
- Twitch link on user profile page

## [1.1.0] - 2026-02-20

### Seeds

- New pool "Boss Shuffle": minor and major bosses are randomized, the final boss is still a major boss in its own arena
- All seeds have been discarded and regenerated (4 per pool)
- Improved seed balance: legacy dungeons (Stormveil, Leyndell, Volcano Manor, etc.) no longer disproportionately dominate path weights

### Logic

- Enir-Ilim is now excluded from zones to prevent softlock
- Auriza Side Tomb is now excluded from zone generation (confusing trap-chest dungeon that appeared too frequently)
- The sending gate at Redmane Castle is now ignored as it is only active during the Radahn festival
- Legacy dungeons (Stormveil, Academy, Leyndell, etc.) can now appear as split/merge nodes in the DAG
- Zones unreachable from their entry fogs are now automatically pruned, preventing broken seeds
- To prevent using the same zones as split/merge nodes, two improvements were made:
  - Multiple paths can now lead to the same spawn point in a zone
  - An entrance fog gate in a zone can also serve as an exit

### Races

- When creating a race, the organizer can choose to let players join on their own until the race starts
- Participants can no longer see other participants' zones in the leaderboard
- Your placement and player count now appear on finished race cards in your profile
- Finished races are now sorted by most recent first

### In-game

- New in-game shortcut F10 to toggle the leaderboard
- IGT (In-Game Time) is now frozen when the race is over
- Improved precision when detecting the player's position after a death
- Fix: warp detection after burning the Erdtree in the Fire Giant arena
- Fix: leaderboard not updating until players reached the 2nd zone
- Fix: zone transitions during long loading screens were missed
- Fix: position tracking when revisiting a zone
- Fix: prevent Ashes of War re-spawn on WebSocket reconnect
- Default overlay font size reduced from 32 to 18

### Metro map

- The zone popup now displays how much time was spent in the area

### Website

- More information about seed pools on the website
- You can change the font size of the in-game overlay in the settings page
- Improved date picker for race scheduling

### Translations

- French translation corrections

## [1.0.0] - 2026-02-19

Initial release, first version used in a real race.

### Races

- Race creation with invitations and participant management
- Multiple seed pools: Standard, Sprint, Hardcore
- Seed pack download with organizer-controlled release timing
- Seed re-roll during setup
- Private and public races
- Scheduled races with date/time picker
- Caster role for commentators
- User profile with stats and activity timeline
- Personal dashboard with active sessions and recent activity
- Paginated race listing
- Training mode with anonymous spectator access

### In-game

- Real-time overlay with zone name, IGT, deaths, tier, and leaderboard
- Automatic zone and boss detection via event flags
- Overlay updates on fast travel
- Reliable zone transitions even during long loading screens

### Metro map

- Interactive metro-style visualization of the race path
- Click any node to see fog gate text, exits/entrances, visitors, time spent, and zone deaths
- Click leaderboard players to highlight their path on the map
- Progress line showing your current route
- Animated map on homepage

### Website

- Race pages with lobby, running, and finished state layouts
- Podium for finished races
- Color-coded leaderboard (20-color palette)
- OBS Overlays for streamers
- Help & Game Rules page

### Translations

- French translation of zone names and game data
