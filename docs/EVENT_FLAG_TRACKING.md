# Event Flag Tracking & Zone Progression

How the mod detects fog gate traversals and boss kills via EMEVD event flags, and how the server resolves them into zone progression.

## Overview

The mod reads event flags from Elden Ring's memory at 10Hz. When a flag is detected:

- **Fog gate flags** are deferred until the loading screen exits.
- **Final boss kill (finish_event)** is sent immediately (no loading screen on boss kill).
- **Other boss kills (boss defeat flags)** are sent immediately too, once each, and never cleared.
- **Race item uses (use flags)** are sent immediately and cleared, so every use is reported.

The server maps `flag_id` → `node_id` via the seed's `event_map`, updates progression, and broadcasts leaderboard/zone updates. Newer protocol versions also attach a client-local `message_id` to each `event_flag`, allowing ACK-based replay after reconnect without duplicating committed history.

## Mod-Side: Event Flag Polling

### VirtualMemoryFlag Memory Layout

The game stores EMEVD event flags in a sparse `std::map<category, page>` (MSVC red-black tree). Each category covers `divisor` flags (typically 1000).

**Tree node layout** (each 0x38+ bytes):

| Offset | Type   | Field                                             |
| ------ | ------ | ------------------------------------------------- |
| +0x00  | usize  | Left child pointer                                |
| +0x08  | usize  | Parent/first-child pointer (used from root)       |
| +0x10  | usize  | Right child pointer                               |
| +0x19  | u8     | Sentinel byte (0=real node, non-0=sentinel/null)  |
| +0x20  | i32    | Category key (flag_id / divisor)                  |
| +0x28  | i32    | Address mode (1=formula, 2=absent, >2=direct ptr) |
| +0x30  | varies | Multiplier (mode 1) or data pointer (mode >2)     |

**`find_category_page()`**: Traverses from `manager + 0x38` (root), starting at `root[+0x08]`. Standard BST search with max 64 iterations and sentinel detection. Tracks the last candidate node where traversal went left. After traversal, verifies the candidate key matches. Resolves the data address by mode:

- Mode 1: formula `(manager[0x20] * node[0x30]) + manager[0x28]`
- Mode 2: flag doesn't exist → `None`
- Mode >2: direct pointer at `node[0x30]`

**`is_flag_set()`**: Calls `find_category_page()`, then reads bit `7 - (remainder & 7)` of byte `remainder >> 3` in the category page. Returns `Option<bool>`: `None` on memory read failure (loading screens), `Some(false)` or `Some(true)`.

### Category 1050294

SpeedFog uses category 1050294 for zone tracking flags (saved, 4xxx offsets). The category is allocated when the injected EMEVD references it. Flags in the 4xxx range persist across area reloads, ensuring the mod's forced rescan at loading exit can catch any flags the 10Hz poll missed.

The `EVENT_FLAG_BASE` in `../speedfog/speedfog/output.py` is `1050294000`, giving flag IDs `1050294000` through `1050294999`.

### Polling Loop

Every 100ms (`POLL_INTERVAL = 100ms`), the tracker iterates all `event_ids` received from `auth_ok`, then, while the run is live, the next few boss defeat flags not reported yet, then, in a race with items, the race item use flag (the Race Item goods'):

```
for each flag_id in event_ids, then up to 8 boss_flags not in triggered_flags (in rotation, live run only),
        then every goods use flag (race with items, live run only: the Race Item's):
    if flag_id in boss_flags:
        if is_flag_set(flag_id) == Some(true) and race running and runner neither finished nor out:
            triggered_flags.insert(flag_id)
            → send immediately (or buffer if disconnected, before ready, or in the countdown)
    elif flag_id in item_use_flags:
        if is_flag_set(flag_id) == Some(true) and race running and runner neither finished nor out:
            set_flag(flag_id, false)   // the next use raises it again
            → send immediately (or buffer if disconnected, before ready, or in the countdown)
    elif flag_id == finish_event:
        if flag_id in triggered_flags: skip
        if is_flag_set(flag_id) == Some(true):
            triggered_flags.insert(flag_id)
            → send immediately (or buffer if disconnected)
    else:
        if is_flag_set(flag_id) == Some(true):
            set_flag(flag_id, false)   // clear for re-traversal detection
            → push to deferred_event_flags
```

**`finish_event` is one-shot**: Uses `triggered_flags` (HashSet), so the player can only finish once. On a relay race the mod itself raises it in the save of each member still in whose team finished (see `docs/RELAY.md`, the end of a relay), so the seed's RUN COMPLETE banner plays for them: the written flag joins `triggered_flags` first, so the poll does not report it, and the poll never lowers a `finish_event` flag. A save reload (below) flushes that set, and the poll then meets the flag again: `am_i_finished` (on a relay race the team's row, which reads finished) is what keeps it from being sent, kept in `pending_event_flags` or recorded as an arrival. Preserved across reconnects (so a finish that was sent before disconnect doesn't fire again on reconnect rescan). Cleared on a detected **save reload** so a stale save's pre-set finish_event doesn't block the fresh save's real finish: each frame, if the live IGT regresses by more than 60 seconds (`SAVE_RELOAD_IGT_DROP_MS = 60_000`) from the previous reading, the mod assumes the player loaded a save and flushes `triggered_flags`, `deferred_event_flags`, and `pending_event_flags`. Zero readings are ignored for all reload classification: GameDataMan's play_time transiently reads 0 while a menu reload repopulates it, so 0 carries no information (a real racing save's IGT is never 0 when readable). Elden Ring's IGT is monotonic while a save is in memory; only a menu load repopulates GameDataMan from disk, so a regression always means a save load. The 60-second threshold is chosen to distinguish between legitimate backup restores (regressions larger than 60s, accepted by the server) and quit-out reloads: on a quit-out of the same save, the on-disk IGT value lags the last in-memory reading by the post-flush fade time (typically 1-2 seconds). The quit-out penalty arms only for regressions strictly under 60 seconds; at 60 seconds or more the per-save flag flush fires instead, preventing the mod from re-sending flags for progress the restored save no longer has: the server accepts large rollbacks by design (backup restores are legitimate), so a stale report would be recorded, not bounced.

**Boss defeat flags are one-shot too**: `auth_ok.seed.boss_flags` lists the vanilla defeat flag of every boss node but the final boss, whose kill is the finish. The shell reads them after `event_ids` in the same scans (10Hz poll, loading-exit rescan, reconnect rescan), only while the run is live (race running, runner neither finished nor out: abandoned or disqualified), and only those not in `triggered_flags`, so a reported kill costs no further read. They sit in many categories other than 1050294, so a read cannot use the cached category page: `is_flag_set_cached` falls back to a full tree lookup, several cross-process memory reads per flag. A scan therefore reads at most `BOSS_FLAG_READS_PER_POLL = 8` of them, rotating through the seed's sorted list from where the previous scan's window ended (a reported flag takes no slot, and a flag that could not be read waits for its next turn rather than holding the rotation): with n flags unreported, each is read every ceil(n/8) scans, about 0.6 s at the median 47 boss flags of a seed and 1.3 s at the maximum 101, and a kill is reported at worst that much later, with the IGT of the scan that saw it. A flag found set is reported once through `event_flag` (with its `message_id`, ACK and replay, like the other flags) and is **never cleared** in game memory: clearing a defeat flag would bring the boss back. It is sent at once while connected, `ready` sent and past the countdown, and buffered in `pending_event_flags` otherwise: on the frame the connection comes back, the kill goes out after `ready` and the replay of the flags still in flight, so an unacknowledged fog into the boss's node reaches the server before it. Every scan stamps the kill with the held IGT (the last good reading through a reload's transient 0). Outside the live run nothing is read, and a set flag the machine is handed anyway is left unmarked, so the live run's scans report a boss killed before the start. The reported set follows `finish_event`'s: a save reload flushes it, and a new game process starts without it, so every boss already dead in the loaded save is reported again at the current IGT (except a kill still unacknowledged, restored with its own IGT, see below); the server keeps the first kill, so this changes nothing once a kill is recorded. A kill the server dropped for want of a visit of its node (its fog lost), re-reported after the node was visited again, is recorded at the re-report's IGT. A boss kill is no LiveSplit arrival.

**Race item use flags are repeatable and immediate**: in a race with items (`RaceInfo.race_items`), `auth_ok.seed.race_item_catalog.goods` gives the Race Item goods a use flag (`1050290101`), which the game's event raises on every use, whatever item it holds; the Shield's goods has none. The shell reads the use flags after the boss window, in the same scans (10Hz poll, loading-exit rescan, reconnect rescan), while the run is live. A set one is cleared in game memory at once, so the next use raises it again, and sent like a boss kill: at once through `event_flag` (with its `message_id`, ACK and replay) while connected, `ready` sent and past the countdown, buffered in `pending_event_flags` otherwise, stamped with the held IGT. It never joins `triggered_flags` (each use is a new report) and is no LiveSplit arrival. The use flags sit in SpeedFog's persistent category 1050290 (use flags 1050290100-1050290199, removal flags 1050290200-1050290299, next to the [`items_spawned_flag`](ITEM_SPAWNER.md#layer-3-persistent-event-flag)), not in 1050294: the shell resolves that category's page once per scan, from the first use flag, and reads every use flag through it, so unlike a boss flag none costs a tree lookup of its own. A goods' removal flag is never read: the mod only raises it on `item_remove {goods}`, and the game's event clears it. Both writes, a use flag's clear and a removal flag's raise, go through the tracker's `SetGameFlag` execution, which resolves the page of a batch's first flag write and falls back to a full lookup for a flag of another category.

**Regular fog gate flags are repeatable**: After capture, the flag is cleared in game memory (`set_flag(false)`) so the EMEVD script can re-set it on the next fog gate traversal. This enables backtrack detection: re-traversing an already-visited fog gate produces a new `event_flag` message.

**Polling runs always**: Even when disconnected or race not running. Flags are cleared after capture (for re-traversal detection), so polling must be continuous.

### Deferred vs Immediate Flags

| Flag type         | Sent when                | Why                              |
| ----------------- | ------------------------ | -------------------------------- |
| Fog gate flags    | Loading screen exit      | Loading screen = zone transition |
| `finish_event`    | Immediately on detection | No loading screen on boss kills  |
| Boss defeat flags | Immediately on detection | No loading screen on boss kills  |
| Item use flags    | Immediately on detection | No loading screen on item uses   |

Fog gate traversal triggers a loading screen. The flag is detected during polling but stored in `deferred_event_flags`. At loading screen exit, all deferred flags are sent.

### Loading Screen Detection

The mod reads `game_state.read_position()` every frame:

- `Some(pos)` → position readable → not loading
- `None` → position unreadable → loading screen

The loading screen exit is detected by `position_readable && !was_position_readable`.

### Loading Screen Exit Actions

At the `position_readable` rising edge:

1. **Forced rescan**: Immediately re-reads all `event_ids` (and the next boss defeat flags of the rotation) to catch flags set during loading (e.g., Erdtree burn, Maliketh warp cutscene). Newly detected regular flags are cleared in game memory and added to `deferred_event_flags`. A `finish_event` caught here is sent **immediately** if connected (no deferral, since boss kills have no loading screen, but edge cases like Maliketh's cutscene can trigger both a flag and a loading screen).

2. **Deferred flags exist** → send all deferred `event_flag` messages to server. Each send gets a fresh `message_id` and remains in the mod's in-flight set until `event_flag_ack` arrives. This needs the mod connected, the race running and past its countdown, the player not finished and no wrong save frozen. Otherwise, while the race runs and the player has not finished (countdown, disconnection, wrong save), the deferred flags move to `pending_event_flags`, sent at the next reconnection; when the race is not running (setup, or the race is over) or the player has finished, they are dropped. A fog crossed before the race start therefore normally leaves no trace, since its flag is already cleared in game memory (a connection drop before its loading exit parks it in `pending_event_flags` instead).

3. **No deferred flags** → this is a death/respawn/quit-out/fast-travel:
   - Capture grace entity ID from warp hook (fast travel only).
   - Send `zone_query { grace_entity_id, map_id, position, play_region_id }`.
   - Clear captured grace entity ID.

4. **Race items** (race with items): after every flag of the frame, while connected, `item_inventory` reports the race goods held (by goods key), so a use made just before a quit-out reaches the server first; the reconnect frame sends one too, once the player is loaded. Then, connected or not, the grant spawns and item effects that waited for the load go; a grant whose spawn failed waits for the next game load or reconnection. Nothing of this happens on a wrong save or with an outdated seed pack, and once the run is over what still waits is dropped. See `RACE_ITEMS.md`.

### LiveSplit Depth Tracking

Captured fog flags and the finish also feed the depth tracker that drives LiveSplit. At each capture site (10Hz poll, loading-exit rescan, reconnect rescan, and a flag restored after a game restart, see below), the mod looks up the layer the flag leads to in `auth_ok.seed.flag_layers` (the finish counts as layer `total_layers`) and records it at the capture IGT. This happens only while the run is live: race running past its countdown, runner neither finished nor out, no wrong save. The tracker is a high watermark with a single entry point: a layer is recorded only when it is deeper than every layer already recorded, so a back-out or a revisit records nothing. At `auth_ok`, the local runner's `layer_entry_igts` seed it, which is the catch-up after a relaunch. A new attempt starts on a real race start (setup to running, a re-run after a race reset included; a solo session's `race_start`, resent after every `auth_ok`, is no start), which clears the layers, or on a per-save flush that lands on a fresh character (IGT at most 60 seconds), which also clears the layers; a backup restore further in keeps them. Without `flag_layers` (an older server), LiveSplit is left alone. How the recorded depths drive LiveSplit is in `docs/LIVESPLIT.md`.

### Surviving a Game Restart

The deferred, pending and in-flight sets live in process memory, and a captured regular flag is already cleared in game memory. Without a copy, a game closed or crashed before the server acknowledged a flag (typically while offline) would lose that traversal for good: the next launch's scans find nothing, and the runner has to cross the fog again to move the tracker on. The mod therefore saves every unacknowledged event flag (`flag_id`, capture IGT, and the `message_id` once sent) with the participant id and the run's attempt (`race.attempt_id`, refreshed by the `race_info_update` of a race start) in `speedfog_racing_unacked.json`, next to the DLL (one folder per seed pack).

- **Saving.** At the end of each tick and each server message, `RaceMachine` compares a fingerprint of the set with the last saved one and emits `PersistUnackedFlags` only when it changed: a capture, a send and an ack, about three times per fog gate. With nothing unacknowledged and nothing saved, the check costs four emptiness tests per frame. A background thread writes the latest state (temporary file, then rename; three attempts 100 ms apart, for a virus scanner or sync client holding the file) and deletes the file once the set is empty, so a frame never waits on the disk.
- **Restoring.** The tracker reads the file once at startup. Its flags wait until `auth_ok` names the same participant and the process's first IGT reading (the save loaded at launch, or a save loaded later through a per-save flush while they still wait) is known. They are dropped when they belong to another participant or another attempt (a race reset and run again, or a Set Seed run reset while the game was closed: a fog from the first minute of the old attempt passes the 60 s test below against the New Game's save; the server would ignore it, the history being empty until the New Game's first status update, but the mod would record its depth for LiveSplit in the new attempt), when the race no longer runs or the run is finished, and one by one when the loaded save's IGT sits 60 s or more below the flag's (`detect_save_reload`, the bound of the per-save flush: a restored backup does not contain that traversal). The others go back where they were, in flight with their original `message_id` (the server recognizes a message it already recorded) or pending, and are sent right away with their capture IGT, ahead of the frame's loading-exit zone query and without waiting for a reconnection: the mod usually connects on the title screen, before the save loads. New messages start above the highest restored id, in case the PC clock went back between launches. Each restored capture also feeds the LiveSplit depth tracker, as a fresh one would: the server's `layer_entry_igts` at `auth_ok` do not know it yet, so its depth would otherwise be a skipped split. A restored `finish_event` or boss defeat flag also joins `triggered_flags`, since the flag stays set in the save and the next scan would otherwise report it again at the later IGT; a kill made just before a crash thereby keeps its real IGT.

Zone queries are not saved: the next loading exit queries the zone again.

### Zone Reveal Timing

Separate from the loading exit event dispatch above, zone reveal has its own logic:

When the server sends a `zone_update`, the mod stores it in `pending_zone_update` and stamps `pending_zone_received_at`. While a zone update is pending, the loading byte is read from game memory (otherwise it is skipped); the CSMenuManImp screen-state/blackscreen chains are not exclusive to a pending reveal, they are also read continuously mid-run for the IGT freeze. Reveal behavior while pending:

- Primary signal: reveal once `position_readable && screen_in_game && !blackscreen` (the CSMenuManImp screen state, direct in-game read with no fade covering it): move `pending_zone_update` to `current_zone` (displayed on overlay). This is immune to the world-clock failure modes below and also reveals correctly on frozen-clock event seeds, since it never depends on the loading byte.
- Fallback: when the direct signal is unavailable (`screen_in_game` is `None`: unmapped build or unreadable pointer chain), reveal once the loading byte is clear (or unreadable) AND the position is readable, as before.
- Defensive timeout `ZONE_REVEAL_TIMEOUT = 5s` from receipt: on the fallback path, frozen-clock event seeds (weather plugin FreezeTime, seeds generated before the 2026-07-15 generator fix) never clear the byte, so the reveal falls back to the timeout, still gated on a readable position (a reveal never fires before the world is loaded). Logged as `warn!("Zone revealed (timeout, reveal signal stuck)")`, the log marker for those seeds. FreezeTime seeds now reveal normally at load exit whenever the direct signal is available, since it does not depend on the world clock.
- A zone update still pending after `ZONE_REVEAL_STALL_WARN = 30s` logs a one-shot `warn!` (diagnostic only): both reveal paths require a readable position, so this is the trace left when position readability breaks or flickers, also emitted when the player idles that long in a menu with a pending zone.

The loading byte at `[[EventFlagMan]+0x28]+0x113` (the CE table's "In cut-scene/loading screen") packs engine event flags 2200-2207; its only moving bit (flag 2200) means "world clock stopped": ON during loading screens and cutscenes, permanently ON under the weather plugin's frozen clock. Exact on normal seeds; the timeout bounds the frozen-clock case. It stays visible in the debug overlay of debug builds (`read_loading_byte`).

Historical note: between 2026-07-13 and 2026-07-15 reveals used a grace-based condition instead (position continuously readable for 1s), assuming the visible loading screen always ends a fixed ~0.9s after the position becomes readable. In-game verification showed that tail is variable (often much longer), which revealed zones while the loading screen was still displayed; the byte-based condition was restored with the timeout reduced from 15s to 5s.

The overlay keeps showing the old zone until the reveal. A `pre_reveal_layer` snapshot freezes the X/Y counter and tier display so they don't leak the new layer before the zone name updates. On a relay race, where the row is the team's, a runner waiting for the baton takes no snapshot (a teammate moves the team, and no reveal of the runner's own would release it), and turning waiting drops one taken while holding (see `docs/RELAY.md`, "Mod"). Last-writer-wins: if two flags fire in rapid succession, only the last `zone_update` is shown.

---

## Server-Side: Event Flag Resolution

### `handle_event_flag()` (`websocket/mod.py`)

```
receive event_flag { flag_id, igt_ms, message_id? }
    │
    ├── participant.status != PLAYING?
    │       → ack(message_id) if present (finish replay after lost ACK)
    │       → return
    │
    ├── flag_id a race item use flag? (a goods of the seed's race_items catalog)
    │       → same guards as below (initialized history, graph, plausible IGT)
    │       → never a zone_history entry
    │       → after the session: the _on_item_used hook (race with items on:
    │         resolve the held item if held as that goods, else ignore)
    │       → then ack(message_id) always
    │       → return (no zone_update, no leaderboard_update)
    │
    ├── flag_id in the seed's boss defeat flags? (not event_map)
    │       → same guards as below (initialized history, graph, plausible IGT)
    │       → stamp boss_kill_igt_ms on the node's most recent visit
    │         (first kill kept; no visit of the node or IGT 0 → ignored)
    │       → ack(message_id) always
    │       → new kill: broadcast a zone_history snapshot to spectators
    │       → return (no zone_update, no leaderboard_update)
    │
    ├── flag_id == finish_event?
    │       ├── yes → update igt_ms + current_layer=total_layers,
    │       │         write the final boss's boss_kill_igt_ms (the finish IGT), commit
    │       │         ack(message_id) if present
    │       │         exit session, call handle_finished() in new session
    │       │
    │       └── no → look up event_map[str(flag_id)] → node_id
    │                  │
    │                  ├── not found → warn + return
    │                  │
    │                  ├── message_id already present in prior fog entry?
    │                  │       → ack(message_id)
    │                  │       → return (idempotent replay)
    │                  │
    │                  ├── node_id in zone_history? (revisit)
    │                  │       → append to zone_history (with current igt_ms, message_id)
    │                  │       → update current_zone + igt_ms
    │                  │       → current_layer unchanged (high watermark)
    │                  │       → ack(message_id) if present
    │                  │       → unicast zone_update to mod
    │                  │       → broadcast player_update to all
    │                  │
    │                  └── new discovery (first visit)
    │                          → append to zone_history (with message_id)
    │                          → update current_layer (high watermark, never regress)
    │                          → ack(message_id) if present
    │                          → broadcast leaderboard_update to all
    │                          → unicast zone_update to mod
```

Boss defeat flags come from the seed graph (`defeat_flag` on each node, see `extract_boss_flags`), not from `event_map`. The final boss is left out: its kill is the finish, and the shared finish branch writes its `boss_kill_igt_ms` with the finish IGT (the clamped one `handle_finished` records). A flag carried by two nodes is dropped. A kill never appends a `zone_history` entry. After the commit, a new kill triggers the `_on_boss_killed` hook once; a re-report or a replay is acked and calls nothing. The handler caches the boss flag map per graph, and a race loads only the participant and its race for a boss flag (`_load_entity_for_event_flag`), not the field, seed and casters a fog flag's broadcasts need: after a game restart or a backup restore the mod re-reports every kill so far, up to 8 per poll.

Race item use flags come from the seed's race item catalog (the `use_flag` of each goods, `use_flag_map`: use flag to goods key; only the Race Item has one), cached per graph like the boss flags, and a race takes the same light load for them. The `_on_item_used` hook runs on every report, replays included, with the goods key, and the ACK follows it, so a use is only acked once its resolution committed. The hook acts only when the runner holds an item of that goods, whatever item it is, which the first resolution clears, and ignores a use older in IGT than the held item's grant (made before the kill that granted it): a replay after a lost ACK is ignored, and never spends an item granted since. See `RACE_ITEMS.md` for the resolution.

`message_id` is optional for backward compatibility with older mods. When absent, the server behaves as before: no ACK and no idempotent replay protection for that message.

### Zone Query Resolution (`grace_service.py`)

Three-strategy cascade for resolving where the player is after a death/fast-travel:

**Strategy 1, Grace lookup** (highest confidence):
`grace_entity_id` → `graces.json` mapping → `zone_id` → find graph node with matching `zones` array.

**Strategy 2, Map-based lookup** (fallback):

1. `map_id` → `fog.txt` (complete map→zone mapping) → candidate `zone_ids`.
2. If position available **and** `grace_entity_id` is present (fast travel context), use `submaps.txt` to narrow to one zone_id. Position is skipped for death/respawn because it reflects the respawn point (grace/stake), not where the player was fighting.
3. Find graph nodes whose `zones` array intersects candidates.
4. If still ambiguous, filter by `zone_history` (player can only be in an already-explored node).
5. If still ambiguous and no `grace_entity_id` (death/remembrance context), pick the most recently visited node from `zone_history`.

**Strategy 3, None**: Ambiguous or no data (including fast travel with failed grace lookup, as guessing would pollute the MetroDag). No `zone_update` sent; overlay stays on previous zone.

Zone queries do **not** modify `zone_history` (progression). They only update `current_zone` (overlay display pointer) and trigger `player_update` for all connections (mods + spectators).

### Grace Entity ID Capture (Warp Hook)

The grace entity ID is the most reliable signal for resolving where the player landed after a fast travel: it maps directly to a zone via `graces.json`. The catch is that this ID is only available at the _call site_ of the warp function. By the time the loading screen exits and the mod runs its zone-resolution logic, the game has already returned from the warp call and the argument is gone.

To capture it, the mod installs an inline detour on the game's warp function at startup (`eldenring/warp_hook.rs::install`). The detour intercepts every fast-travel call, reads the grace argument, stores it in a global atomic, then forwards to the original function so the warp proceeds normally.

#### Hook Target

The detour is installed on `func_warp = lua_warp + 2`. The `+ 2` skips a trailing `RET` instruction belonging to the previous function (the `lua_warp` symbol from `libeldenring` points two bytes before the actual function entry). The hook is wired up via [`retour::GenericDetour<WarpFn>`](https://docs.rs/retour) which handles the trampoline allocation and the inline jump patch.

The function signature is `extern "system" fn(u64, u64, u32)`, where the third argument is `grace_entity_id - 0x3e8` (the game stores it pre-offset by 1000). The hook adds `0x3e8` back before storing.

#### Re-Entrancy Guard

`IN_HOOK: AtomicBool` guards against re-entry: if the original warp function (or anything it calls) ends up calling our hook again, we log a warn, forward to the original without storing, and skip. The guard uses an RAII drop wrapper (`ReentrancyGuard`) so the flag is always released, even on panic or early return.

#### Panic Safety

The hook body runs inside `catch_unwind` (with `AssertUnwindSafe`). A panic crossing an FFI boundary is undefined behavior, so we catch any unwind, log it, and still call the original function via `call_original_safe` (itself wrapped in `catch_unwind`) to avoid breaking fast travel. The re-entrancy flag is force-reset on the panic path in case the guard's `Drop` didn't run.

#### Storage and Consumption

The captured ID lives in `CAPTURED_GRACE_ENTITY_ID: AtomicU32` (0 = no warp captured). The tracker's loading-exit handler (see "Loading Screen Exit Actions" above):

1. Reads the value via `get_captured_grace_entity_id()`.
2. Sends it as part of `zone_query` if the loading was a death/respawn/quit-out/fast-travel (no deferred fog flags).
3. Calls `clear_captured_grace_entity_id()` to reset to 0 so the next non-warp loading screen (e.g. a death) doesn't reuse a stale ID.

The clear also runs in the disconnected branch, so a warp that happens while disconnected doesn't taint the next reconnect's loading exit.

---

## Gap Timing

LiveSplit-style gap computation. The gap is fixed (entry delta) while the player is within the leader's time budget on a layer, then grows in real-time once exceeded. Negative gaps (player ahead of leader's pace) are supported.

### Leader Splits

`build_leader_splits(zone_history, graph_json)` walks the leader's `zone_history` and builds `{layer: first_igt_at_layer}`. Skips entries whose `node_id` is not in the graph. Deduplicates by taking the first IGT at each layer.

### Layer Entry IGT

`get_layer_entry_igt(zone_history, current_layer, graph_json)` finds the player's IGT when they first entered their current layer. Sent as `layer_entry_igt` in `ParticipantInfo`.

### Server-Side Gap Computation

`compute_gap_ms(status, igt_ms, current_layer, player_layer_entry_igt, leader_splits, leader_igt_ms, is_leader, leader_finished)`:

| Condition                                                  | Result                                                 |
| ---------------------------------------------------------- | ------------------------------------------------------ |
| Is leader                                                  | `None`                                                 |
| Status = `finished`                                        | `igt_ms - leader_igt_ms` (direct delta)                |
| Status = `playing`, within leader's time budget            | `player_layer_entry_igt - leader_splits[layer]`        |
| Status = `playing`, exceeded leader's time budget          | `igt_ms - leader_splits[layer + 1]`                    |
| Status = `playing`, last layer, leader finished, in budget | `player_layer_entry_igt - leader_splits[layer]`        |
| Status = `playing`, last layer, leader finished, exceeded  | entry delta + overshoot (uses `leader_igt_ms` as exit) |
| Status = `playing`, leader still on same layer             | `player_layer_entry_igt - leader_splits[layer]`        |
| Status = `playing`, no split for layer                     | `None`                                                 |
| Status = `abandoned`                                       | `player_layer_entry_igt - leader_splits[layer]`        |
| Status = `abandoned`, no split for layer or start layer    | `None`                                                 |
| Other statuses                                             | `None`                                                 |

"Within budget" means the player's time in the layer hasn't exceeded the leader's time in the same layer. A DNF never gets the overshoot: it ranks on its arrival on its deepest layer, and its gap shows that arrival. On the last layer, when the leader has finished, `leader_igt_ms` is used as the leader's exit time (since no `leader_splits[layer + 1]` exists).

### Leaderboard Sorting

Players on the same layer are sorted by layer entry IGT (who arrived first), not total IGT. This ensures the true leader on a layer is the one who reached it first, regardless of their current total IGT. DNFs (`abandoned`) on the same deepest layer follow the same rule, so a runner who reached it first and kept trying is not passed by one who arrived later but quit sooner. The entry IGT comes from the per-layer cache (`layer_entry_igts`), then, given `graph_json`, from a `zone_history` scan; with neither, the sort falls back to total IGT.

### Client-Side Gap Computation (Mod)

For playing players during a running race, the mod recomputes gaps locally each frame using the same formula with `leader_splits` + `layer_entry_igt` from `leaderboard_update` and `player_update` messages. For the local player, while they play, the mod substitutes the real-time local IGT (read from game memory) instead of the server's `igt_ms`. For other players, the mod uses their server-provided `igt_ms` directly; gaps step in discrete increments aligned with the server's `player_update` cadence (~1s). A DNF row shows no gap, during the race or after it: the server's `gap_ms` keeps one for the web (see [Gap Timing](PROTOCOL.md#gap-timing)).

When a player finishes or the race ends, the mod uses the server-computed `gap_ms` (frozen at the time of the last leaderboard update) instead of recomputing client-side. This prevents gap drift from game memory IGT continuing to tick after finish. For the same reason, gaps against a finished local player leading the race use their server-recorded final IGT, never the game's, so a runner on the last layer gains the overrun of the leader's actual time there.

In the centered leaderboard layout (the default), the mod instead measures every gap between the local player and each runner with the same formula, the one of the pair ranked ahead standing in for the leader and its own splits (`layer_entry_igts`) for `leader_splits`, so runners ahead read negative and runners behind positive, the other way round while their IGTs have drifted apart (see [Gap Timing](PROTOCOL.md#gap-timing)).

Gaps are color-coded: green for negative (ahead of the pace measured against), soft red for positive (behind it).

`broadcast_player_update()` omits `gap_ms` (computing it requires the full sorted participant list) but includes `layer_entry_igt` and `layer_entry_igts` so mods can compute gaps client-side.

---

## Constants Summary

| Constant                 | Value      | Location                | Purpose                                         |
| ------------------------ | ---------- | ----------------------- | ----------------------------------------------- |
| Poll interval            | 100ms      | `core/race_machine.rs`  | Event flag read frequency                       |
| `ZONE_REVEAL_TIMEOUT`    | 5s         | `core/race_machine.rs`  | Reveal fallback when the reveal signal is stuck |
| `ZONE_REVEAL_STALL_WARN` | 30s        | `core/race_machine.rs`  | One-shot warn for stuck zone reveals            |
| `EVENT_FLAG_BASE`        | 1050294000 | `output.py`             | First SpeedFog event flag ID (saved, 4xxx)      |
| Flag range               | 0-999      | category 1050294        | Zone tracking + finish + death markers          |
| Divisor                  | 1000       | game memory             | Flags per category page                         |
| Max tree iterations      | 64         | `event_flags.rs`        | Guard against infinite tree traversal           |
| Status update interval   | 1s         | `core/race_machine.rs`  | Throttle for IGT/death broadcasts               |
| Inactivity timeout       | 15min      | `inactivity_monitor.py` | Auto-abandon threshold (stale IGT + no-show)    |
| Inactivity poll          | 60s        | `inactivity_monitor.py` | Monitor check frequency                         |
