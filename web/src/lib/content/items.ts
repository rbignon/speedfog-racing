import type { ContentItem } from "./types";

export const CONTENT_ITEMS: ContentItem[] = [
  // ---------- Beginner tips ----------
  // The first four also feed the solo download modal's "Starter Tips", so
  // keep the fundamentals at the top.
  {
    id: "vigor-first",
    kind: "tip",
    level: "beginner",
    title: "Level up before you leave",
    short:
      "You spawn with **runes in your purse**: spend them all at the starting grace, **mostly into Vigor**. Enemy damage scales with route depth, and surviving a hit beats dealing one.",
  },
  {
    id: "touch-every-grace",
    kind: "tip",
    level: "beginner",
    title: "Touch every grace",
    short:
      "**Touch every Site of Grace** you pass, even without sitting: discovering it is quick, and it becomes a **fast-travel point** for backtracking.",
  },
  {
    id: "backtrack-freely",
    kind: "tip",
    level: "beginner",
    title: "Backtrack without guilt",
    short:
      "Fog gates are one-way, but you can always **fast travel back** to any grace you have found. Revisiting an earlier zone to take another exit is often the fastest route.",
  },
  {
    id: "check-care-package",
    kind: "tip",
    level: "beginner",
    title: "Check your care package",
    short:
      "In most modes a **care package** of random spells, talismans, tears and armor sits in your inventory at the start, next to your **pre-upgraded class weapon**. Look through it at the first grace: a **rebirth** there (Larval Tears are given) can turn a great find into your build.",
  },
  {
    id: "radahn-grace",
    kind: "tip",
    level: "beginner",
    zoneIds: ["caelid_radahn"],
    title: "The Radahn grace",
    short:
      "After defeating **Radahn**, activate the **grace in his arena** before leaving, or you will not be able to progress to the next zone.",
  },
  {
    id: "maliketh-grace",
    kind: "tip",
    level: "beginner",
    zoneIds: ["farumazula_maliketh"],
    title: "The Maliketh grace",
    short:
      "After defeating **Maliketh**, a **grace appears in his arena**. You can **fast travel** back to it later to backtrack, or use it to **take the post-fight warp again**.",
  },
  {
    id: "morgott-grace",
    kind: "tip",
    level: "beginner",
    zoneIds: ["leyndell_throne"],
    title: "The Morgott grace",
    short:
      "After defeating **Morgott**, **sit at the grace in his arena** and **talk to Melina**, or you will not be able to leave the arena.",
  },
  {
    id: "dead-end-boss-arenas",
    kind: "tip",
    level: "beginner",
    zoneIds: [
      "academy_courtyard",
      "leyndell_bedchamber",
      "leyndell2_bedchamber",
    ],
    title: "Dead-end boss arenas",
    short:
      "When you arrive in any **Academy of Raya Lucaria** zone, in **Leyndell** or in **Ashen Leyndell**, do not **drop down into a boss arena** you can reach from there: beating that boss gets you nothing, and **no fog gate** leads out of the arena. Leave through one of the zone's **exit fog gates** instead.",
  },
  {
    id: "marika-stakes",
    kind: "tip",
    level: "beginner",
    title: "Stake of Marika in every arena",
    short:
      "Every boss arena has its own **Stake of Marika**. When you die to the boss, the respawn screen offers it next to your last grace: take it and you are **back in the arena**, ready to retry the boss with **no path to redo**.",
  },
  {
    id: "overlay-exits",
    kind: "tip",
    level: "beginner",
    title: "Read the exit list",
    short:
      "The in-game overlay lists **every exit** of your current zone, with its destination once discovered. Check it before committing to a route.",
  },
  {
    id: "spend-runes-early",
    kind: "tip",
    level: "beginner",
    title: "Spend runes early",
    short:
      "Levels are cheap at the start. **Spend your runes right after a boss** instead of carrying them into the next zone.",
  },
  {
    id: "same-depth-zones",
    kind: "tip",
    level: "beginner",
    title: "Same depth, same effort",
    short:
      "Parallel zones at the same **depth** of the route are of the **same type** and take a **similar time** to clear. Pick a branch for what you play best, not because it looks shorter.",
  },
  {
    id: "metro-map-second-screen",
    kind: "tip",
    level: "beginner",
    title: "Metro map on a second screen",
    short:
      "Keep the **metro map** open on a second screen during your run: it reveals your route and follows your progress **in real time**.",
  },
  {
    id: "tier-rescale",
    kind: "tip",
    level: "beginner",
    title: "Tier vs normal tier",
    short:
      "When the overlay shows '**tier X, normally Y**', the zone was rescaled: a large gap means enemies hit much harder or softer than that zone usually does.",
  },
  {
    id: "hardcore-economy",
    kind: "tip",
    level: "beginner",
    pools: [
      "hardcore",
      "training_hardcore",
      "hardcore_boss_rush",
      "training_hardcore_boss_rush",
      "hardcore_boss_shuffle",
    ],
    title: "Hardcore economy",
    short:
      "In Hardcore your weapons start at **+0**. Buy smithing stones at the **Roundtable shop** and upgrade **one weapon**: every weapon you pick up afterwards is **auto-upgraded to match** your highest level.",
  },
  {
    id: "scadutree-fragments",
    kind: "tip",
    level: "beginner",
    title: "Scadutree fragments do nothing",
    short:
      "The **Scadutree Blessing** and **Revered Spirit Ash** buffs are neutralized in SpeedFog. Do not detour for fragments in DLC zones: they will not make you stronger.",
  },

  // ---------- Advanced tips ----------
  {
    id: "godrick-great-rune",
    kind: "tip",
    level: "advanced",
    title: "Godrick's Great Rune",
    short:
      "**Godrick's Great Rune** raises every stat, and it hides a base-game quirk: while it is active, **every zone reload restores some HP and FP**. Fog gates reload the zone, so activate it with a Rune Arc and enjoy the top-up all run long.",
  },
  {
    id: "quit-outs",
    kind: "tip",
    level: "advanced",
    title: "Quit-outs are allowed",
    short:
      "**Quitting to the main menu** is legal. Use it to escape a bad fall or to reset a dangerous pull, but each quit-out adds a **2-second penalty** to your in-game time.",
  },
  {
    id: "bell",
    kind: "tip",
    level: "advanced",
    title: "Bell of Return",
    short:
      "The **Bell of Return** in your inventory warps you to the Chapel of Anticipation **without losing your runes**, so it doubles as an escape from a bad spot.",
  },
  {
    id: "save-recovery",
    kind: "tip",
    level: "advanced",
    title: "Crashed save recovery",
    short:
      "If the game crashes and then **refuses to reload your save**, run **recovery.bat** from your seed pack folder: pressing Enter twice restores the **most recent backup**.",
  },
  {
    id: "gap-splits",
    kind: "tip",
    level: "advanced",
    title: "Gaps are split-based",
    short:
      "The leaderboard gap compares you to the leader **at the same point of the route**, not in real time. A shrinking gap means you are actually gaining.",
  },
  {
    id: "boss-rush-forward",
    kind: "tip",
    level: "advanced",
    pools: [
      "boss_rush",
      "hardcore_boss_rush",
      "training_boss_rush",
      "training_hardcore_boss_rush",
    ],
    title: "Backtrack by going forward",
    short:
      "In Boss Rush, when you need to backtrack, prefer **moving forward through entry fog gates**: chaining arenas is usually faster.",
  },
  {
    id: "zone-sheet-skips",
    kind: "tip",
    level: "advanced",
    title: "Learn skips from the map",
    short:
      "Click any **dungeon you have discovered** on the **metro map** to open its sheet and learn the **skips** available there, with videos.",
  },
  {
    id: "gaol-keys",
    kind: "tip",
    level: "advanced",
    zoneIds: ["charo_gaol"],
    title: "Lamenter's Gaol keys",
    short:
      "**Lamenter's Gaol** is split by two locked doors, and you start with **both gaol keys** in your inventory. There is no key to hunt in the cells: open each door on sight and walk the dungeon straight through to its **exit fog gate**.",
  },
  {
    id: "fia-champions-fortissax",
    kind: "tip",
    level: "advanced",
    zoneIds: ["deeproot_boss"],
    title: "Fortissax is a decoy",
    short:
      "In the **Fia's Champions** arena, **Fortissax** can be waiting near the entrance, but it is not the boss you need: push on to the **far end of the arena** for the real fight.",
  },

  // ---------- Game changes: start ----------
  {
    id: "chapel-grace",
    kind: "game_change",
    category: "start",
    level: "beginner",
    title: "Starting grace",
    short:
      "You start at the **Chapel of Anticipation** with a Site of Grace added right there, already active.",
    body: "Runs begin at the **Chapel of Anticipation**, where SpeedFog injects a **Site of Grace** that the base game does not have. It is pre-activated and usable for fast travel, and your respawn point is moved away from the Grafted Scion.",
  },
  {
    id: "roundtable-start",
    kind: "game_change",
    category: "start",
    level: "beginner",
    title: "Roundtable Hold from the start",
    short:
      "The **Roundtable Hold** is unlocked from the start, and **Kale** has moved there.",
    body: "The **Roundtable Hold** is available from the first minute, without picking up the Wizened Finger. **Kale** the merchant has moved there, next to the **Twin Maiden Husks** shop.",
  },
  {
    id: "great-runes-restored",
    kind: "game_change",
    category: "start",
    level: "beginner",
    title: "All Great Runes restored",
    short:
      "You start with **every Great Rune restored**. Activate one with a **Rune Arc** to get its buff immediately.",
  },
  {
    id: "care-package",
    kind: "game_change",
    category: "start",
    level: "beginner",
    title: "Care package",
    short:
      "In most modes, every seed starts with a randomized **care package** of spells, talismans, tears and armor (weapons too in some modes), **identical for every racer**, and your class weapon comes **pre-upgraded**.",
  },
  {
    id: "starting-keys",
    kind: "game_change",
    category: "start",
    level: "beginner",
    title: "Softlock keys granted",
    short:
      "**Key items** that would cause softlocks are granted at start: whetblades, the Spirit Calling Bell, talisman pouches, the lantern and more.",
  },
  {
    id: "merchants-relocated",
    kind: "game_change",
    category: "start",
    level: "advanced",
    title: "Merchants relocated",
    short:
      "**Open-world merchants** are relocated inside zones. Keep an eye out, they can carry useful gear.",
  },

  // ---------- Game changes: traversal ----------
  {
    id: "one-way-fogs",
    kind: "game_change",
    category: "traversal",
    level: "beginner",
    title: "One-way fog gates",
    short:
      "Fog gates only go **forward** and are rewired by the seed. To revisit a zone, **fast travel** to one of its graces.",
  },
  {
    id: "opened-gates",
    kind: "game_change",
    category: "traversal",
    level: "advanced",
    zoneIds: ["sewer", "stormveil", "belurat", "ensis"],
    title: "Pre-opened gates",
    short:
      "Barred gates that would block the route are **already open**, including the **Leyndell sewer grates**, a **Stormveil gate**, the **Belurat main gate** and the **Castle Ensis gate**.",
  },
  {
    id: "boss-return-portal",
    kind: "game_change",
    category: "traversal",
    level: "beginner",
    title: "Return portals in arenas",
    short:
      "Boss arenas on the route have a **return portal**, and are exits to the next zone.",
  },
  {
    id: "fog-bloodstains",
    kind: "game_change",
    category: "traversal",
    level: "advanced",
    title: "Bloodstains at fog gates",
    short:
      "**Bloodstains** can appear on the ground in front of a fog gate: the more racers died in the zone beyond, the **more blood** you will see.",
  },
  {
    id: "academy-abduction-height",
    kind: "game_change",
    category: "traversal",
    level: "advanced",
    zoneIds: ["academy"],
    title: "Academy abduction height",
    short:
      "At the **Academy of Raya Lucaria**, getting **abducted at the bottom of the elevator** only works if you drop into the void **less than 30 meters above the ground**, instead of 100 meters in the Item Randomizer.",
  },
  {
    id: "dragon-temple-lift-reset",
    kind: "game_change",
    category: "traversal",
    level: "advanced",
    zoneIds: ["farumazula_lift"],
    title: "Dragon Temple elevator",
    short:
      "In **Farum Azula - Dragon Temple Lift**, you arrive at the **bottom of an elevator**. If you send it up without riding it, there is **no lever** to call it back: fast travel back and take the **fog gate that led you here** again to bring it down.",
  },
  {
    id: "reprimand-spiritspring",
    kind: "game_change",
    category: "traversal",
    level: "advanced",
    zoneIds: ["reprimand"],
    title: "Fort of Reprimand spiritspring",
    short:
      "When the **Fort of Reprimand** is in the seed, the **spiritspring in the ravine** behind **Edredd's chapel** is removed: it would let you jump past the fort's fog gates.",
  },
  //
  // ---------- Game changes: combat ----------
  {
    id: "torrent-arenas",
    kind: "game_change",
    category: "combat",
    level: "advanced",
    zoneIds: [
      "deeproot_boss",
      "ainsel_boss",
      "siofra_boss",
      "siofra_nokron_boss",
    ],
    title: "Torrent in boss arenas",
    short:
      "**Torrent** can be summoned in arenas where the base game forbids him: **Fia's Champions**, **Astel**, **Ancestor Spirit** and **Regal Ancestor Spirit**.",
  },
  {
    id: "untouchables-damageable",
    kind: "game_change",
    category: "combat",
    level: "advanced",
    title: "Untouchables can be hit",
    short:
      "**Aging Untouchables**, the lantern-bearing figures the base game keeps **immune until you parry** them, are **damageable from the first hit** in SpeedFog. No parry needed to bring one down.",
  },
  {
    id: "boss-arena-lock",
    kind: "game_change",
    category: "combat",
    level: "beginner",
    title: "Arenas lock behind you",
    short:
      "Entering a boss arena **locks its exits**. Once inside, the only way forward is through the boss.",
  },
  {
    id: "tier-scaling",
    kind: "game_change",
    category: "combat",
    level: "beginner",
    title: "Depth-based scaling",
    short:
      "Enemies scale with the zone's **tier** (its depth in the route), not with their vanilla location.",
  },

  // ---------- Game changes: economy ----------
  {
    id: "roundtable-shop",
    kind: "game_change",
    category: "economy",
    level: "beginner",
    title: "Roundtable smithing shop",
    short:
      "The **Twin Maiden Husks** sell **smithing stones**, and in some modes the **Sentry's Torch**.",
  },
  {
    id: "no-stat-requirements",
    kind: "game_change",
    category: "economy",
    level: "beginner",
    title: "No stat requirements",
    short:
      "**Stat requirements on weapons are removed**: wield anything you pick up. Weapons come **upgraded to your highest level**.",
  },
  {
    id: "all-recipes",
    kind: "game_change",
    category: "economy",
    level: "advanced",
    title: "All recipes unlocked",
    short:
      "**Every crafting recipe** is unlocked from the start, and crafting materials are randomized into the world.",
  },

  // ---------- Game changes: QoL ----------
  {
    id: "rebirth-any-grace",
    kind: "game_change",
    category: "qol",
    level: "beginner",
    title: "Rebirth anywhere",
    short:
      "**Rebirth** (respec) is available at **any Site of Grace** for a Larval Tear, not just at Rennala.",
  },
  {
    id: "fast-graces",
    kind: "game_change",
    category: "qol",
    level: "advanced",
    title: "Faster graces",
    short:
      "Sitting at and discovering graces is **much faster** than in the base game.",
  },
  {
    id: "no-menu-delay",
    kind: "game_change",
    category: "qol",
    level: "advanced",
    title: "No menu input delay",
    short: "The **input delay** when opening menus is removed.",
  },

  // ---------- Skips  ----------
  {
    id: "farum-dragon-template-lift-skip",
    kind: "skip",
    zoneIds: ["farumazula_lift"],
    difficulty: 2,
    title: "Dragon Temple Lift",
    short: "Fast way to Godskin Duo gate",
    video: {
      youtubeId: "aKfimBgI4aI",
    },
  },
  {
    id: "academy-abducted-skip",
    kind: "skip",
    zoneIds: ["academy"],
    difficulty: 3,
    title: "Academy abducted",
    short: "Easy skip to get abducted",
    video: {
      youtubeId: "MlN9gyDkOcM",
    },
  },
  {
    id: "unsightly-catacombs-skip",
    kind: "skip",
    zoneIds: ["altus_catacombs"],
    difficulty: 1,
    title: "Unsightly catacombs skip",
    short: "Fast way to go to the lever",
    video: {
      youtubeId: "_qz1RvgUKM0",
    },
  },
  {
    id: "mohg-sewer-skip",
    kind: "skip",
    zoneIds: ["sewer"],
    difficulty: 2,
    title: "Mohg Sewer Skip",
    short: "Skip to go to the elevator quickly",
    video: {
      youtubeId: "jxTcc9mZigE",
    },
  },
  {
    id: "academy-rooftops-skip",
    kind: "skip",
    zoneIds: ["academy_rooftops"],
    difficulty: 1,
    title: "Academy Rooftops Redwolf Skip",
    short: "Going fast to Redwolf from Academy Rooftops",
    video: {
      youtubeId: "zGvn2ISu3M4",
    },
  },
  {
    id: "gaol-cave-lever-skip",
    kind: "skip",
    zoneIds: ["caelid_gaolcave"],
    difficulty: 2,
    title: "Gaol Cave lever skip",
    short: "Fast access to the lever",
    video: {
      youtubeId: "lWW4ulJjl6c",
    },
  },
  {
    id: "darklight-skip",
    kind: "skip",
    zoneIds: ["scadualtus_catacombs"],
    difficulty: 4,
    title: "Darklight Catacombs skip",
    short: "",
    video: {
      youtubeId: "oKFhWYJ-LNU",
    },
  },
  {
    id: "academy-front-skip",
    kind: "skip",
    zoneIds: ["academy_entrance"],
    difficulty: 3,
    title: "Academy Front Gate Skip",
    short: "",
    video: {
      youtubeId: "to-Y_iEq5Ls",
    },
  },
  {
    id: "volcano-manor-cage-skip",
    kind: "skip",
    zoneIds: ["volcano_town"],
    difficulty: 3,
    title: "Volcano Manor Cage Skip",
    short: "Arriving after abduction",
    video: {
      youtubeId: "VPiCtAzdzv4",
    },
  },
  {
    id: "volcano-manor-traversal-skip",
    kind: "skip",
    zoneIds: ["volcano_town"],
    difficulty: 4,
    title: "Volcano Manor Double Skips",
    short: "Coming from the manor",
    video: {
      youtubeId: "R-DTHE-60gI",
    },
  },
  {
    id: "castle-morne-skip",
    kind: "skip",
    zoneIds: ["peninsula_morne"],
    difficulty: 4,
    title: "Castle Morne Skips",
    short: "Run through with skips",
    video: {
      youtubeId: "HQAIkDbeYDE",
    },
  },
  {
    id: "raya-tunnel-skip",
    kind: "skip",
    zoneIds: ["liurnia_tunnel"],
    difficulty: 5,
    title: "Raya Crystal Tunnel Skip",
    short: "Skip to elevator",
    video: {
      youtubeId: "zhmEV-85ZRE",
    },
  },
  {
    id: "scorpion-catacombs-skip",
    kind: "skip",
    zoneIds: ["rauhbase_catacombs"],
    difficulty: 4,
    title: "Scorpion River Catacombs Skip",
    short: "Skip the first part",
    video: {
      youtubeId: "Ge8Uyuc9naE",
    },
  },
  {
    id: "leyndell-skip",
    kind: "skip",
    zoneIds: ["leyndell"],
    difficulty: 3,
    title: "Leyndell Skip",
    short: "3 versions of the skip, from fastest to easier",
    video: {
      youtubeId: "U1RWdWrnTjY",
    },
  },
  {
    id: "sage-cave-skip",
    kind: "skip",
    zoneIds: ["altus_sagescave"],
    difficulty: 5,
    title: "Sage's Cave Skip",
    short: "Hard",
    video: {
      youtubeId: "O7bslEj-vFs",
    },
  },
  {
    id: "specimen-storehouse-skip",
    kind: "skip",
    zoneIds: ["storehouse"],
    difficulty: 3,
    title: "Hand skip",
    short: "",
    video: {
      youtubeId: "ZoEMvNgeJQM",
    },
  },
  {
    id: "rauh-east-tree-skip",
    kind: "skip",
    zoneIds: ["rauhruins_east"],
    difficulty: 5,
    title: "Tree skip",
    short: "",
    video: {
      youtubeId: "MFN0z5d_ahg",
    },
  },
  {
    id: "rauh-west-to-romina-skip",
    kind: "skip",
    zoneIds: ["rauhruins_west"],
    difficulty: 4,
    title: "Furnace Golem to Romina Skip",
    short: "",
    video: {
      youtubeId: "vBpaUGaDdtg",
    },
  },
  {
    id: "farum-bird-skip",
    kind: "skip",
    zoneIds: ["farumazula"],
    difficulty: 3,
    title: "Bird skip",
    short: "",
    video: {
      youtubeId: "GwJm_vCvgls",
    },
  },
  {
    id: "sellia-tunnel-skip",
    kind: "skip",
    zoneIds: ["caelid_selliatunnel"],
    difficulty: 2,
    title: "Sellia Crystal Tunnel skip",
    short: "",
    video: {
      youtubeId: "yAckrwdV7SE",
    },
  },
  {
    id: "dragon-pit-skip",
    kind: "skip",
    zoneIds: ["gravesite_dragonpit"],
    difficulty: 4,
    title: "Dragon's Pit skip",
    short: "",
    video: {
      youtubeId: "O6iINXP1ccU",
    },
  },
  {
    id: "nokron-skip",
    kind: "skip",
    zoneIds: ["siofra_nokron"],
    difficulty: 3,
    title: "Skip to teleporter",
    short:
      "Nokron skip down to get the teleporter beside Fingerslayer Blade faster",
    video: {
      youtubeId: "yTWtl8rOpxY",
    },
  },
  {
    id: "shaded-castle-skip",
    kind: "skip",
    zoneIds: ["altus_shaded"],
    difficulty: 1,
    title: "Backwards Fast Route",
    short: "",
    video: {
      youtubeId: "BkxpWreZKxY",
    },
  },
  {
    id: "quick-crystal-tunnel-skip",
    kind: "skip",
    zoneIds: ["liurnia_tunnel"],
    difficulty: 4,
    title: "Quick Crystal Tunnel Skip",
    short: "",
    video: {
      youtubeId: "kydL-KGRu54",
    },
  },
  {
    id: "rauhbase-forge-skip",
    kind: "skip",
    zoneIds: ["rauhbase_forge"],
    difficulty: 2,
    title: "Pipe Jump Skip",
    short: "",
    video: {
      youtubeId: "9GrxQdWohLc",
    },
  },
  {
    id: "rauhbase-forge-skip2",
    kind: "skip",
    zoneIds: ["rauhbase_forge"],
    difficulty: 2,
    title: "Taylew Forge Skip",
    short: "",
    video: {
      youtubeId: "Q1QruRcGh80",
    },
  },
  {
    id: "nokron-hard-skip",
    kind: "skip",
    zoneIds: ["siofra_nokron"],
    difficulty: 5,
    title: "Fingerslayer Blade Skip",
    short: "",
    video: {
      youtubeId: "gWe7T5xCVF4",
    },
  },
  {
    id: "darklight-punch-skip",
    kind: "skip",
    zoneIds: ["scadualtus_catacombs"],
    difficulty: 4,
    title: "Punch Version",
    short: "",
    video: {
      youtubeId: "Dz_l05fPiPY",
    },
  },
  {
    id: "belurat-rooftop-skip",
    kind: "skip",
    zoneIds: ["belurat"],
    difficulty: 3,
    title: "Rooftop Skip (bottom to top)",
    short: "",
    video: {
      youtubeId: "trMtMagiX54",
    },
  },
  {
    id: "belurat-tree-skip",
    kind: "skip",
    zoneIds: ["belurat"],
    difficulty: 4,
    title: "Tree Skip (bottom to top)",
    short: "you don't have to rely on Door enemy rng",
    video: {
      youtubeId: "8Cif1WemQsw",
    },
  },
  {
    id: "caria-backwards",
    kind: "skip",
    zoneIds: ["liurnia_manor"],
    difficulty: 1,
    title: "Backwards Route",
    short: "",
    video: {
      youtubeId: "BPZkjRXO57g",
    },
  },
  {
    id: "ruined-forge-skip",
    kind: "skip",
    zoneIds: ["gravesite_forge"],
    difficulty: 1,
    title: "Starfall Past skip",
    short: "Skip pulling the lever twice",
    video: {
      youtubeId: "LwSUepF1cAE",
    },
  },
  {
    id: "gaius-to-entrance-skip",
    kind: "skip",
    zoneIds: ["storehouse_back"],
    difficulty: 1,
    title: "From Gaius gate dropping down to Shadow Keep entrance",
    short: "",
    video: {
      youtubeId: "qhByf8BHb6I",
    },
  },
  {
    id: "ensis-backwards",
    kind: "skip",
    zoneIds: ["ensis"],
    difficulty: 1,
    title: "Backwards crack route",
    short: "",
    video: {
      youtubeId: "gk1j32g_Yno",
    },
  },
  {
    id: "academy-rennala-skip",
    kind: "skip",
    zoneIds: ["academy_courtyard"],
    difficulty: 1,
    title: "Rennala Skip",
    short: "",
    video: {
      twitchClipId: "VainCogentWoodpeckerBudBlast-ZyD_tMIBEY4CtZYo",
      thumbnail:
        "https://static-cdn.jtvnw.net/twitch-video-assets/twitch-vap-video-assets-prod-us-west-2/fe4cb841-ebec-42c1-99bf-ef94fb1f0b5c/landscape/thumb/thumb-0000000000-480x272.jpg",
    },
  },
  {
    id: "highroad-cave-skip",
    kind: "skip",
    zoneIds: ["limgrave_highroadcave"],
    difficulty: 2,
    title: "Highroad Cave Skip",
    short: "",
    video: {
      youtubeId: "kbiah2UIQn8",
    },
  },
  {
    id: "sewer-flame-strat",
    kind: "skip",
    zoneIds: ["sewer_flame"],
    difficulty: 2,
    title: "Frenzied Flame Proscription strat",
    short: "",
    video: {
      youtubeId: "vkxkCXDPU-o",
    },
  },
  {
    id: "caelid-tower-skip",
    kind: "skip",
    zoneIds: ["caelid_tower"],
    difficulty: 2,
    title: "Caelid Divine Tower Skip",
    short: "",
    video: {
      youtubeId: "UtRrRa5pbMA",
    },
  },
  {
    id: "ordina-skip",
    kind: "skip",
    zoneIds: ["ordina"],
    difficulty: 5,
    title: "Ordina Skip",
    short: "",
    video: {
      youtubeId: "TqXR-pQm8OM",
    },
  },
  {
    id: "ordina-fast-skip",
    kind: "skip",
    zoneIds: ["ordina"],
    difficulty: 5,
    title: "Fast Ordina Skip",
    short: "",
    video: {
      twitchClipId: "DeafPopularQuailPipeHype-IbBfuOvqsp5VXkPP",
      thumbnail:
        "https://static-cdn.jtvnw.net/twitch-video-assets/twitch-vap-video-assets-prod-us-west-2/8648d719-749c-434e-b128-dddd15bf792e/landscape/thumb/thumb-0000000000-480x272.jpg",
    },
  },
  {
    id: "sellia-skip",
    kind: "skip",
    zoneIds: ["caelid_sellia"],
    difficulty: 2,
    title: "Sellia Skip",
    short: "",
    video: {
      youtubeId: "zRp8wXC0-VE",
    },
  },
];
