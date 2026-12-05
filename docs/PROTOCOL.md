# SpeedFog Racing - Protocol Reference

Reference document for API endpoints and WebSocket messages.

## REST API

### System

| Method | Endpoint  | Auth | Description                                                                                                                     |
| ------ | --------- | ---- | ------------------------------------------------------------------------------------------------------------------------------- |
| GET    | `/health` | -    | Health check (`{ status, version, announcement, announcement_url, announcement_link_text }`), exempt from the per-IP rate limit |

`announcement`, `announcement_url` and `announcement_link_text` mirror the `ANNOUNCEMENT` / `ANNOUNCEMENT_URL` / `ANNOUNCEMENT_LINK_TEXT` settings (null when unset) and feed the site-wide web banner; the link reads "Read more" unless a link text is set.

### Authentication

| Method | Endpoint             | Auth   | Description                                                                                                                                                                                      |
| ------ | -------------------- | ------ | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| GET    | `/api/auth/twitch`   | -      | Redirect to Twitch OAuth (`?redirect_url`, must match an allowed origin, else the configured default is used)                                                                                    |
| GET    | `/api/auth/callback` | -      | OAuth callback, redirects with `?code=` (ephemeral)                                                                                                                                              |
| POST   | `/api/auth/exchange` | -      | Exchange auth code for API token                                                                                                                                                                 |
| GET    | `/api/auth/me`       | Bearer | Get current user info (public, no `api_token`) with played-run counts (`race_count`, `daily_count`, `training_count`) and the caller's own ban (`banned_at`, `ban_reason`, null when not banned) |
| POST   | `/api/auth/logout`   | Bearer | Regenerate API token (invalidates session)                                                                                                                                                       |

### Races

An endpoint reserved to the organizer also accepts an admin (`_require_organizer`).

| Method | Endpoint                                        | Auth             | Description                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                              |
| ------ | ----------------------------------------------- | ---------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| GET    | `/api/races`                                    | -                | List races (`?status=setup,running,...`, `?mode=normal,speedrun,set_seed`: comma-separated lists, combinable). Excludes Daily Seeds (`daily_date IS NULL`).                                                                                                                                                                                                                                                                                                                                                                              |
| POST   | `/api/races`                                    | Bearer           | Create race (status: SETUP); `relay_team_size` (2 to 6) makes it a relay race (422 with `race_items`, `deathless`, a late-join window or a mode other than `normal`; 400 when the pool has no relay seed, and 400 `Relay races are not available yet` while the server's `RELAY_RACES_ENABLED` is off), and a racing organizer then opens `Team 1` as its first runner                                                                                                                                                                   |
| GET    | `/api/races/{id}`                               | -                | Race details with participants and casters; `participants[].debug_flags` (cheat detections) is filled for the organizer and admins only, `participants[].disqualification_reason` for the runner, the organizer and admins; a relay race adds `relay_team_size`, `relay_runners_create_teams`, `relay_cap` (zones one runner may play on a full team, null on a solo race), `relay_teams[]` (`{id, name, color_index, placeholder, first_runner_id, member_ids, status}`) and `participants[].relay_team_id`; `unranked_code` is `relay` |
| PATCH  | `/api/races/{id}`                               | Bearer           | Update race settings (organizer or admin; most fields SETUP only); `relay_runners_create_teams` (SETUP only, relay races only, 400 otherwise); `relay_team_size` (SETUP only, relay races only, 2 to 6, 409 below the largest team); a relay race refuses `race_items`, `deathless` and `late_join_window_minutes` with a 400                                                                                                                                                                                                            |
| POST   | `/api/races/{id}/participants`                  | Bearer           | Add participant (organizer only); on a relay race the body also carries `relay_team_id` or `create_team: true` for an existing user (400 `Pick a team to join a relay race` without one; an invite for an unknown user carries none, the invitee picks)                                                                                                                                                                                                                                                                                  |
| POST   | `/api/races/{id}/relay-teams`                   | Bearer           | Relay race, SETUP only. Organizer or admin: adds an empty placeholder team (`{name?}`); a runner (when `relay_runners_create_teams`, else 403): creates a team and joins it, registering first through the `join` checks, or moves there from another team. Returns the race detail                                                                                                                                                                                                                                                      |
| PATCH  | `/api/races/{id}/relay-teams/{team_id}`         | Bearer           | Rename (`name`, 1 to 40 characters after trimming, else 422) or choose the first runner (`first_runner_id`, 400 unless a member); the team's members, the organizer or an admin (403 otherwise). Returns the race detail                                                                                                                                                                                                                                                                                                                 |
| DELETE | `/api/races/{id}/relay-teams/{team_id}`         | Bearer           | Delete an empty team (organizer or admin; 409 `Team has members`); 204                                                                                                                                                                                                                                                                                                                                                                                                                                                                   |
| POST   | `/api/races/{id}/relay-teams/{team_id}/join`    | Bearer           | Join the race into this team, or move there from another team (403 on an invite-only race unless already a participant; 409 `Team is full` or already in it). Returns the race detail                                                                                                                                                                                                                                                                                                                                                    |
| POST   | `/api/races/{id}/participants/{pid}/relay-team` | Bearer           | Move a runner to another team, body `{team_id}` (organizer or admin; 409 `Team is full`). Returns the race detail                                                                                                                                                                                                                                                                                                                                                                                                                        |
| DELETE | `/api/races/{id}/participants/{pid}`            | Bearer           | Remove participant (organizer, SETUP only)                                                                                                                                                                                                                                                                                                                                                                                                                                                                                               |
| POST   | `/api/races/{id}/participants/{pid}/disqualify` | Bearer           | Disqualify a participant (organizer or admin, RUNNING or FINISHED race), body `{reason, scope?}` (reason 1 to 500 characters; `scope` `"team"` (default) or `"runner"`, relay races only: whether the runner's team goes out with them; `"team"` on a member already disqualified alone puts their team out, 400 `Already disqualified` once the team is)                                                                                                                                                                                |
| DELETE | `/api/races/{id}/participants/{pid}/disqualify` | Bearer           | Cancel a disqualification (organizer or admin); restores the previous status (abandoned for a run still going if the race finished since), or a fresh entry if the race was restarted since; on a relay race only once the race is back in setup (400 otherwise)                                                                                                                                                                                                                                                                         |
| POST   | `/api/races/{id}/casters`                       | Bearer           | Add caster (organizer or admin)                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                          |
| DELETE | `/api/races/{id}/casters/{cid}`                 | Bearer           | Remove caster (organizer or admin)                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                       |
| DELETE | `/api/races/{id}/invites/{invite_id}`           | Bearer           | Revoke invite (organizer, SETUP only)                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                    |
| POST   | `/api/races/{id}/join`                          | Bearer           | Self-join open-registration race (SETUP only); on a relay race the optional body `{relay_team_id?, create_team?}` names the team (400 `Pick a team to join a relay race` without one)                                                                                                                                                                                                                                                                                                                                                    |
| POST   | `/api/races/{id}/leave`                         | Bearer           | Leave race (SETUP only)                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                  |
| POST   | `/api/races/{id}/release-seeds`                 | Bearer           | Release seeds for download (organizer, SETUP)                                                                                                                                                                                                                                                                                                                                                                                                                                                                                            |
| POST   | `/api/races/{id}/reroll-seed`                   | Bearer           | Reroll the seed (organizer, SETUP; not a Set Seed race; speedrun: a seed report with a reason (400 otherwise), then the pool floor (409); never a seed this race's rerolls gave up, 400 once none is left). The old seed becomes SEEN (exceptions: CONSUMED for a reset race, REPORTED on a report, AVAILABLE in a training pool, DISCARDED in a discarded pool; see `RACE_LIFECYCLE.md`). Daily Seeds: RUNNING only, resets every participant, the old seed stays CONSUMED.                                                             |
| POST   | `/api/races/{id}/start`                         | Bearer           | Start race: SETUP → RUNNING (organizer; 2 participants, 1 for a `trusted` user on a race with a late-join window, any for an admin: see `RACE_LIFECYCLE.md`)                                                                                                                                                                                                                                                                                                                                                                             |
| POST   | `/api/races/{id}/reset`                         | Bearer           | Reset race: RUNNING → SETUP (organizer)                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                  |
| POST   | `/api/races/{id}/finish`                        | Bearer           | Force-finish race: RUNNING → FINISHED (organizer)                                                                                                                                                                                                                                                                                                                                                                                                                                                                                        |
| DELETE | `/api/races/{id}`                               | Bearer           | Delete race (organizer, any status)                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                      |
| GET    | `/api/races/{id}/seed-pack-ticket`              | Bearer           | Mint a short-lived download ticket for own seed pack (same gating as the download)                                                                                                                                                                                                                                                                                                                                                                                                                                                       |
| GET    | `/api/races/{id}/my-seed-pack`                  | Bearer or ticket | Download own seed pack (requires seeds released)                                                                                                                                                                                                                                                                                                                                                                                                                                                                                         |

Without `limit`, a `GET /api/races` listing that can include finished races (no `status`, or one containing `finished`) is capped at 100 rows (`offset` then applies as well); `total` and `has_more` report the truncation. Active-only listings (`setup`, `running`) stay complete.

### Daily Seeds

| Method | Endpoint                             | Auth | Description                                                                                                                                                                                                                                                                                                 |
| ------ | ------------------------------------ | ---- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| GET    | `/api/daily/today`                   | -    | Current rotation day's Daily Seed as `RaceResponse`, or 404 if none yet.                                                                                                                                                                                                                                    |
| GET    | `/api/daily/{yyyy-mm-dd}`            | -    | Look up a Daily Seed by rotation date. Returns `RaceDetailResponse` or 404.                                                                                                                                                                                                                                 |
| GET    | `/api/daily/recent?limit=N`          | -    | Past Daily Seeds (`daily_date < today`), most recent first. `limit` in `[1, 30]`, default 7.                                                                                                                                                                                                                |
| GET    | `/api/daily/week`                    | -    | Returns `DailyWeekResponse` (seven calendar-week cells + `my_streak` + `winners`). `winners`: `null` for the current/future week, `[]` for a past week with no qualified, otherwise list of `WinnerSummary {user, total_points}` tied at max points. Optional `?date=YYYY-MM-DD` anchors the returned week. |
| GET    | `/api/daily/week/leaderboard?date=X` | -    | `WeeklyLeaderboardResponse`: ranking for the week containing `X`. Public, no auth. Fields `week_starting`, `week_ending`, `dailies_total` (closed dailies in displayed week), `entries[]` with `rank`, `user`, `total_points`, `dailies_played`, `total_deaths`, `weapon_combos`.                           |

Daily Seeds are regular `Race` rows with `daily_date IS NOT NULL`; the underlying race / participant lifecycle (start, finish, abandon, reroll) and WebSocket protocol are unchanged. See [DAILY_SEED.md](DAILY_SEED.md) for the rotation, reroll-while-running, stats-skip, and Discord rules.

### Pools

| Method | Endpoint              | Auth | Description                                                                                                                                                                                                                  |
| ------ | --------------------- | ---- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| GET    | `/api/pools`          | -    | Pool stats with TOML metadata (`{ [name]: { available, seen, race_items_available, relay_available, speedrun_floor, consumed, discarded, played_by_user, pool_config } }`; `relay_available` is 0 while relay races are off) |
| GET    | `/api/pools?type=...` | -    | Filter pools by type (e.g. `?type=training`)                                                                                                                                                                                 |

### Users

| Method | Endpoint                         | Auth   | Description                                                                                                                                                                                                   |
| ------ | -------------------------------- | ------ | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| GET    | `/api/users/search`              | Bearer | Search users by username or display name prefix (`?q=`)                                                                                                                                                       |
| GET    | `/api/users/me`                  | Bearer | Get user profile                                                                                                                                                                                              |
| PATCH  | `/api/users/me/locale`           | Bearer | Update locale preference                                                                                                                                                                                      |
| PATCH  | `/api/users/me/settings`         | Bearer | Update overlay settings (`font_size`, `leaderboard_mode`, `relay_boss_music`); only the fields sent change, `relay_boss_music` (boolean, on when absent) is written into the seed pack's `[relay] boss_music` |
| GET    | `/api/users/me/races`            | Bearer | Races where user is organizer or participant                                                                                                                                                                  |
| GET    | `/api/users/{username}`          | -      | Public user profile                                                                                                                                                                                           |
| GET    | `/api/users/{username}/activity` | -      | User activity timeline                                                                                                                                                                                        |

### Invites

| Method | Endpoint                     | Auth   | Description                                                                                                                                                                                                |
| ------ | ---------------------------- | ------ | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| GET    | `/api/invite/{token}`        | -      | Get invite info (race name, organizer, `race_status`, `race_mode`, invited username, `race_id`; a relay race adds `relay_team_size`, `relay_runners_create_teams` and `relay_teams[]` for the team picker) |
| POST   | `/api/invite/{token}/accept` | Bearer | Accept invite; on a relay race the optional body `{relay_team_id?, create_team?}` names the team (400 without one)                                                                                         |

### i18n

| Method | Endpoint            | Auth | Description            |
| ------ | ------------------- | ---- | ---------------------- |
| GET    | `/api/i18n/locales` | -    | List available locales |

### Admin

| Method | Endpoint                                     | Auth           | Description                                                                                                                                |
| ------ | -------------------------------------------- | -------------- | ------------------------------------------------------------------------------------------------------------------------------------------ |
| POST   | `/api/admin/seeds/scan`                      | Bearer (admin) | Rescan seed pool (`{ pool_name? }`)                                                                                                        |
| GET    | `/api/admin/seeds/stats`                     | Bearer (admin) | Pool statistics                                                                                                                            |
| POST   | `/api/admin/seeds/discard`                   | Bearer (admin) | Discard seeds from pool                                                                                                                    |
| PUT    | `/api/admin/seeds/{seed}/set-seed-exclusion` | Bearer (admin) | Exclude a played seed (number or 6+ character prefix) from Set Seed, body `{reason}` (1 to 500 characters); see [SPEEDRUN.md](SPEEDRUN.md) |
| DELETE | `/api/admin/seeds/{seed}/set-seed-exclusion` | Bearer (admin) | Lift a seed's Set Seed exclusion                                                                                                           |
| GET    | `/api/admin/pools`                           | Bearer (admin) | List pools (incl. disabled) with seed counts                                                                                               |
| PATCH  | `/api/admin/pools/{name}`                    | Bearer (admin) | Toggle `enabled` and/or set `speedrun_floor` (`{ enabled?: bool, speedrun_floor?: int >= 0 \| null }`, null clears the override)           |
| GET    | `/api/admin/users`                           | Bearer (admin) | List all users                                                                                                                             |
| PATCH  | `/api/admin/users/{user_id}`                 | Bearer (admin) | Update user role, body `{role}`: `user`, `organizer` or `trusted` (never an admin's, never to admin)                                       |
| POST   | `/api/admin/users/{user_id}/ban`             | Bearer (admin) | Ban an account, body `{reason}` (never an admin or oneself); applies the ban side effects                                                  |
| DELETE | `/api/admin/users/{user_id}/ban`             | Bearer (admin) | Lift a ban (nothing removed at ban time is restored)                                                                                       |
| GET    | `/api/admin/activity`                        | Bearer (admin) | Admin activity timeline                                                                                                                    |
| GET    | `/api/admin/cheat-detections`                | Bearer (admin) | Participants with cheat detections, most recent first (max 100); `zone_names` maps each detection zone to its display name                 |

---

## Protocol Version

The mod-server wire protocol carries its own version, independent from
release numbers. Current: **1.22**. It is defined in
`server/speedfog_racing/websocket/schemas.py` (`PROTOCOL_VERSION`) and
`mod/src/core/protocol.rs` (`PROTOCOL_VERSION`), which must stay identical.

Bump rules:

- Breaking change to the wire protocol: major + 1 (minor resets to 0).
- Backward-compatible addition worth signalling: minor + 1 (optional).
- No wire change: unchanged.

Version history:

- **1.22** - relay pulls: mod to server `relay_take_request.holder_id` (the holder the runner saw holding the baton online: the server then asks that holder for its state, for the runner who asked; null or absent when the runner saw the baton free), server to mod `relay_release.pulled` (true for such a release), and the `relay_refused` codes `holder_changed` and `holder_unresponsive`. A compatible addition: a relay race still accepts a 1.19 mod (`RELAY_MIN_PROTOCOL` stays 1.19), whose take request names no holder and keeps its meaning, and a holder mod of 1.19 or newer answers a pulled release as any other (it reads no `pulled`).
- **1.21** - `RelayInfo.zone_boss`: the boss(es) of the zone `zone_name` names when it is a boss node (boss arena, major boss, final boss), named as a discovered exit names one (its `randomized_bosses`, else its `boss_name`, joined with ", "), null for any other zone. The mod's waiting line reads "<holder> is at <boss>" with it. A compatible addition: a relay race still accepts a 1.19 mod (`RELAY_MIN_PROTOCOL` stays 1.19), which ignores the field, and a mod reads it absent (a server older than 1.21) as null.
- **1.20** - relay boss music (graph.json 4.20): `RelayInfo.music_flags` (to a waiting member still in the race while the team's holder fights a boss the seed has music for, the flags its mod keeps raised: the theme's flag, then the heat flags of the fight's phase) and `RelayInfo.music_watch_flags` (to that holder, the boss's heat-up flags its mod reads), both empty by default; mod to server `status_update.boss_phase`, how many of those heat-up flags the holder's mod reads raised. A compatible addition: a relay race still accepts a 1.19 mod (`RELAY_MIN_PROTOCOL` stays 1.19), which ignores the two lists and never sends `boss_phase`.
- **1.19** - relay races: `auth_ok.relay` (`RelayInfo | null`, the runner's team, role and the seed's relay flags; null on any other race), server to mod `relay_update`, `relay_release`, `relay_take`, `relay_refused` and `relay_loot`, mod to server `relay_ready`, `relay_handoff_request`, `relay_take_request`, `relay_state`, `relay_taken` and `relay_bound` (see [Relay messages](#relay-messages-relay-races)). A relay race refuses a mod below 1.19 at auth; every other race keeps accepting a 1.18 mod, which never sees the fields.
- **1.18** - the Lightning slows and shrinks: `item_effect.effect.kind` gains `lightning {speffect_id, duration_ms, scale_pct}` (to every other runner: its SpEffect row forces a slow walk, `scale_pct` the size, both for `duration_ms`); the Mini and its `scale` use are gone, `scale` stays for the Giant. A race with items refuses a mod below 1.18 at auth: a 1.17 mod drops the unknown kind, so its runner would never be hit by a Lightning.
- **1.17** - race items lot 4 (graph.json 4.14): `item_effect.effect.kind` gains `steal_talisman {talismans, roll, report_id}` (the Talisman Thief, to the victim; `talismans` is the seed's table, a list of `{id, flag}`, `roll` a random u32 picking among the talismans the victim wears), `talisman {talisman_id}` (to the thief, once the victim reported), `junk_weapon {weapon_id}` (to the victim) and `hunter {chr_id, npc_param_id, think_id, duration_ms, report_id}` (to the leader); new mod to server `item_report {report_id, landed, talisman_id}`, the outcome of a `steal_talisman` or `hunter` effect (`talisman_id` null unless a talisman was taken), which the server answers with an `item_effect` (`talisman`) or `item_notice`. A race with items refuses a mod below 1.17 at auth: a 1.16 mod knows none of the three effects.
- **1.16** - `zone_update.defeat_flag` (int or null): the zone's boss defeat flag, one of the seed's `boss_flags` (a boss arena, the final boss's aside), null elsewhere. In a boss arena with unused exits whose boss lives, the mod hides the exits at once and runs the Ink's time from the kill. A race with items refuses a mod below 1.16 at auth: a 1.15 mod would run that time through the fight.
- **1.15** - race items lot 3: `item_effect.effect.kind` gains `vanish {duration_ms}`, `unseen_foes {duration_ms}`, `slow_mo {duration_ms, speed_pct}`, `scale {duration_ms, scale_pct}` (Mini and Giant) and `camera {duration_ms, variant}` (`first_person`, `inverted` or `wide`), memory effects with no SpEffect row; the Star is a `speffect` (`speffect_id` 1450833, its `duration_ms` from the catalog) sent to the sender's own mod; new server to mod `item_notice {banner}`, a banner with nothing applied (a Star holder's "blocked" banner). A race with items refuses a mod below 1.15 at auth.
- **1.14** - race items lot 2 (graph.json 4.13): `zone_update.unused_exits` (int or null), the count of the zone's exits no edge takes, null on a seed that predates 4.13; `item_effect.effect.duration_ms` on the `speffect` kind (a timed effect: Mushroom, Blue Shell, Lightning, Flask Stopper; absent for an instant one such as the Rune Pouch) and on `equip_load` (the Hammer), so the mod can time the effect on its load-paused play clock and apply it again with its time left at a loading exit. A race with items refuses a mod below 1.14 at auth; a 4.12 seed stays drawable (`unused_exits` null, its Ink starts at once).
- **1.13** - race items on one goods (graph.json 4.12): `race_item_catalog` becomes `{goods: {goods_key: {goods_id, use_flag, remove_flag, icon_id}}, items: {item_key: {name, icon, icon_id, goods}}}`. Every usable item is held as the one Race Item goods, whose use flag is the only one and resolves the item held; the Shield keeps a goods of its own, without a use flag. `held_item` on `auth_ok` (the item the runner holds, confirmed or not); `item_effect.banner` may be null (a self item's effect, sent to the sender's own mod, its banner on `item_result`); `item_remove` names a `goods` instead of an `item`; `item_inventory` reports `goods` instead of `items`. A race with items refuses a mod below 1.13 at auth; the 1.12 catalog's per-item goods are gone. A race without items sends `race_item_catalog` as `{}` (no `goods` or `items` key), which an older mod reads as no catalog, so it keeps authenticating on those races.
- **1.12** - race items: `race_items` boolean on the `race` object (RaceInfo), default false; `race_item_catalog` on the seed (`{item_key: {goods_id, use_flag, remove_flag, name, icon}}`, empty unless the race has items on); server to mod `item_grant`, `item_effect`, `item_result` and `item_remove`; mod to server `item_received` and `item_inventory`. Use flags travel through the existing `event_flag`. A race with items refuses a mod below 1.12 at auth (see below); other races keep accepting older mods, which ignore the new fields.
- **1.11** - boss kill times: `boss_flags` on the seed (the defeat flag of every boss node but the final boss), and an optional `boss_kill_igt_ms` on `zone_history` entries. Older mods ignore `boss_flags`, and a newer mod facing an older server finds it empty and watches no boss.
- **1.10** - LiveSplit: `flag_layers`, `seed_number` and `category` on the seed; the local runner's `layer_entry_igts` on `auth_ok`. The mod drives LiveSplit from them (one segment per layer). Older mods ignore the fields, and a newer mod facing an older server finds them empty or absent and does not drive LiveSplit.
- **1.9** - ranked runs: `ranked` boolean on the `race` object (RaceInfo), default false. True for a race or a solo session in Speedrun or Set Seed mode. The mod reads and sends debug flags in a solo session only when it is true (races always do). Older mods ignore the field, so a ranked solo session refuses them at auth (see below); a newer mod facing an older server gets false.
- **1.8** - in-game cutoff: optional `igt_cutoff_ms` on the `race` object (RaceInfo), the in-game time a run must finish by. The server eliminates a playing runner past it; the mod counts the local IGT down to it while the local runner plays. Older mods ignore the field (no countdown on such a race), and a newer mod facing an older server keeps the wall-clock countdown.
- **1.7** - per-runner splits: optional `layer_entry_igts` on `ParticipantInfo` (`leaderboard_update`, `player_update`), each runner's first-arrival IGT per layer. The mod's centered leaderboard measures every gap between the local player and each runner on their own splits (see [Gap Timing](#gap-timing)); older mods ignore the field, and a newer mod facing an older server keeps leader-relative gaps.
- **1.6** - disqualification: participant status `disqualified` (terminal, ranked last), set by the race organizer or an admin. The mod shows a "DISQUALIFIED" line to the runner concerned and "DQ" in the leaderboard; older mods read it as an unknown status and keep working.
- **1.5** - cheat detection: optional `debug_flags` list on `status_update` (wire names of the game debug flags seen since the race start, omitted when empty). The server records the first observation of each flag and alerts the race organizer and admins; see `docs/CHEAT_DETECTION.md`.
- **1.4** - deathless race option: `deathless` boolean on the `race` object (RaceInfo), default false. When true, the server abandons a participant on their first in-race death; the mod shows a local death banner and a "DEATHLESS" overlay tag.
- **1.3** - error codes and TTL display semantics: `code` field on `error` messages (optional, absent on legacy errors); five codes with display categories (blocking: `wrong_save`, `fresh_save_required`; waiting: `race_not_running`, `countdown`, `session_inactive`). Server re-sends the error on every rejected message while the condition holds (~1s); mod displays coded conditions for 3 seconds after receipt. Close codes expanded with `4008` (rate limit), `1000` (race reset, non-permanent), `4001` (race deleted, permanent).
- **1.2** - quit-out penalty and tracking: `quit_out` boolean field on `zone_query` (optional, omitted when false); `quit_out_penalty_ms` integer field on `race` (default 2000, 0 disables). See the [`auth_ok`](#auth_ok) note for when the mod applies the penalty.
- **1.1** - chat reactions and replies (spectator connection only): `chat_reaction` / `chat_reaction_update` messages; `id`, `reply_to`, `reactions` fields on `chat_message`. No mod-side change.
- **1.0** - initial versioned protocol.

At auth, the mod sends `protocol_version`; a different major (either
direction) is rejected with `auth_error` and close code 4003. A mod that
omits the field is assumed to speak protocol 1.0. Same major with an older
minor is accepted silently: minor lag is compatibility metadata (logged at
auth, available for capability gating), never a user-facing prompt, because
mods are distributed inside seed packs and players have no "update the mod"
action to take. Only a breaking change (major bump) warrants a player-visible
message, and that is the rejection above. The `MIN_MOD_VERSION` server
setting can additionally reject old _release_ versions for non-protocol
emergencies.

Three capability gates exist, each with an `auth_error` telling the player to
download the pack again (it carries the current mod), and each compared by
`protocol_at_least` in `versioning.py`, which reads an absent value as 1.0:

- A ranked solo session (Speedrun or Set Seed mode) requires protocol 1.9 or
  newer (`RANKED_SOLO_MIN_PROTOCOL` in `websocket/schemas.py`), the version
  from which the mod reports debug flags in a solo session.
- A race with items (`race_items` on) requires protocol 1.18 or newer
  (`RACE_ITEMS_MIN_PROTOCOL`), the version from which the mod applies the
  Lightning (`lightning`: its slow walk and its shrink); from 1.17 it plays the
  Talisman Thief, Junk Weapon and Hunter effects and answers them with an
  `item_report`; from 1.16 it runs an Ink
  held in a boss arena from the boss's kill (`zone_update.defeat_flag`); from 1.15 it
  applies the memory effects (Vanish, Unseen Foes, Slow-mo, Giant, Camera)
  and shows an `item_notice`; from 1.14 it times the timed effects
  with the duration they carry (`duration_ms`) and applies them again after a
  load, and holds an Ink until the zone has unused exits
  (`zone_update.unused_exits`). Switching the option in SETUP closes the
  race's mods with code 1000, so each one authenticates again and meets the
  gate (and gets the matching catalog).

- A relay race requires protocol 1.19 or newer (`RELAY_MIN_PROTOCOL`), the
  version from which the mod speaks the `relay_*` messages and reads
  `auth_ok.relay`.

Other races, Daily Seeds, events and practice sessions keep accepting any mod
of the current major.

---

## WebSocket: Mod Connection

**Endpoint:** `WS /ws/mod/{race_id}`

### Connection Lifecycle

```
CONNECT
  ↓
[AUTH PHASE: 5s timeout for auth message]
  ↓ auth_ok
REGISTER in room → broadcast leaderboard_update
  ↓
[HEARTBEAT: server sends ping every 30s]
[MESSAGE LOOP: process incoming messages]
  ↓ disconnect
UNREGISTER → broadcast leaderboard_update
```

### Client → Server

#### `auth`

First message after connection. Authenticates the mod. Must arrive within 5 seconds or the connection is closed (code 4001).

```json
{
  "type": "auth",
  "mod_token": "player_specific_token",
  "protocol_version": "1.0",
  "mod_version": "1.17.0"
}
```

`protocol_version` (optional): wire-protocol version spoken by the mod (see [Protocol Version](#protocol-version)). Absent on pre-versioning builds, which are assumed to speak `1.0`. An incompatible major is rejected with `auth_error` + close 4003.

`mod_version` (optional): mod release version, used for server logs and the admin activity view only, never for decisions (except the emergency `MIN_MOD_VERSION` gate).

#### Relay messages from the mod (relay races)

Sent only on a relay race, by a mod of protocol 1.19 or newer. The server answers a refused request with `relay_refused`. See [Relay messages](#relay-messages-relay-races) for the types and the two sequences.

| Message                 | Fields                                                            | When                                                                                                                                                                                                                                                                                                      |
| ----------------------- | ----------------------------------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `relay_ready`           | `ready: bool`                                                     | A waiting runner is (or stops being) loaded at the Roundtable Hold with its lock raised. Readiness does not survive the socket: the mod sends it again after every `auth_ok`                                                                                                                              |
| `relay_handoff_request` | `to_participant_id: str`                                          | The holder confirmed a teammate in the menu                                                                                                                                                                                                                                                               |
| `relay_take_request`    | `holder_id: str \| null` (1.22)                                   | A waiting runner holds F8: on a free baton (`holder_id` null, absent before 1.22), or to take it from the holder it saw online (`holder_id` that holder)                                                                                                                                                  |
| `relay_state`           | `handoff_id: str \| null`, `state: CharacterState`, `igt_ms: int` | Checkpoint at a zone entry (`handoff_id` null) or answer to `relay_release`                                                                                                                                                                                                                               |
| `relay_taken`           | `handoff_id: str`                                                 | The new holder has finished what it could apply (also after abandoning an apply the game never answered, or with an IGT it could not confirm in time, each with a status line on the mod), lowered its lock and raised its warp flag                                                                      |
| `relay_bound`           | `token: int`                                                      | The mod wrote the member's `RelayInfo.token` into its save. Recorded once, for that token from a validated member not bound yet, and answered with a `relay_update` to that member (`bound: true`); any other is ignored and answered by nothing. A `token` outside 1 to 2^24 - 1 is dropped as malformed |

#### `item_received`

Races with items. The granted goods are in the inventory, freshly spawned or already there: `{"type": "item_received", "grant_id": 3}`.

#### `item_report`

Races with items. The outcome of a `steal_talisman` or `hunter` effect the mod played: `{"type": "item_report", "report_id": 12, "landed": true, "talisman_id": 1000}`. `report_id` echoes the effect's; `landed` is whether a talisman was taken (steal) or the Hunter spawned; `talisman_id` is null unless a talisman was taken. Only the effect's target is answered, once, within five minutes of the effect: any other report is ignored. The server answers a landed steal with `item_effect` `talisman` to the thief and `item_notice` to the victim, a steal not landed with an `item_notice` to the thief, a Hunter not landed with an `item_notice` to its sender, and a landed Hunter with nothing. A `talisman_id` outside the seed's table counts as not landed.

#### `item_inventory`

Races with items. The race goods in the inventory, by goods key (`race_item_catalog.goods`): `{"type": "item_inventory", "goods": ["race_item"]}`. The Race Item's use flag arrives through `event_flag`.

#### `ready`

Player is in-game and ready to race. Transitions status from `registered` → `ready`.

```json
{
  "type": "ready"
}
```

#### `status_update`

Periodic update (every ~1 second; on a relay race with a save token the mod sends none from a load until the token is read on its first loaded frame, `docs/RELAY.md` "Before a load's first read"). Also auto-transitions `ready` → `playing` if race is running. Rejected with `error` if race is not running (see [Race State Gating](#race-state-gating)) or if the reported IGT outruns wall-clock time since the last accepted report by more than 60 seconds (wrong save detected). When rejected as a wrong save, the error message is "Wrong save loaded, please reload your race save", and this error is re-sent on every rejected update so the mod's banner remains effectively continuous. Recovery is stateless: the next plausible report is simply accepted. Nothing is recorded from a rejected update. On a race with an `igt_cutoff_ms`, an update whose recorded IGT passes it eliminates the runner (status `abandoned`, with the elimination's `leaderboard_update`, `race_state` and system chat); a finish past it does the same instead of finishing.

```json
{
  "type": "status_update",
  "igt_ms": 123456,
  "death_count": 5,
  "weapons": [null, 2000025],
  "debug_flags": ["one_shot"]
}
```

`weapons` is `[left_hand, right_hand]` raw runtime `EquipParamWeapon` IDs (param row + upgrade level, e.g. `2000025` = Longsword +25). Each slot is `null` when the hand is empty, masked under two-handing, unreadable, or filled with the Unarmed sentinel (`110000`). The field is omitted by older mod builds. The server discards weapons whose `wep_type` is in the excluded set (staves, seals, shields, torches), bumps the surviving combo's per-zone counter on the current `zone_history` entry, and relays the same combo on the `player_update` that follows (see [`player_update`](#player_update)), so spectators track a swap within a tick. A tick that resolves to `[null, null]` after filtering (loading screen, unreadable memory, empty hands, or all-filtered types) is skipped: the counters already accumulated for the current zone are preserved, and the `player_update` carries no observation.

`debug_flags` lists the wire names of the game debug flags (practice tool / TarnishedTool switches such as `one_shot` or `player_no_death`) the mod read as on since the race start. It is cumulative, so a flag switched off again is still reported; omitted when empty and by pre-1.5 mods. Unknown names and malformed values are ignored without rejecting the update. The server keeps the first observation of each flag on the participant (`igt_ms`, `node_id`, `detected_at`); training sessions ignore the field. See `docs/CHEAT_DETECTION.md`.

`boss_phase` (1.20, relay races) is the phase of the boss fight the team's holder is in: how many of the `music_watch_flags` of its last `RelayInfo` the holder's mod reads raised, counted from the first, so 0 to 2 (the second raised without the first counts 0, and a flag that cannot be read counts as not raised). It is left out when 0, and a mod before 1.20 never sends it: the server reads it absent as 0. The server hears it from the holder alone, under the rule that decides whose progress it applies (see "Progress on a relay race" in [Relay messages](#relay-messages-relay-races)), reads a value that is not an integer (a boolean included) as 0 without rejecting the update, and keeps it between 0 and the number of watch flags it named. A change of the fight's phase sends the team a `relay_update`, whose `music_flags` carry the heat flags of that phase. Server side in `docs/RELAY.md` ("Boss music" under "Baton").

#### `event_flag`

Sent when the mod detects an event flag transition (0 → 1). The server resolves a fog flag to a DAG node via the seed's `event_map`. A boss defeat flag (one of the seed's `boss_flags`) resolves instead to the node carrying it as `defeat_flag` in `graph.json`: the kill's IGT is stamped as `boss_kill_igt_ms` on that node's most recent `zone_history` visit, never as a new entry, and only the first kill is kept; a kill with no visit of its node, or at IGT 0, is acked and ignored. If the flag matches `finish_event`, the player is auto-finished. A race item use flag (the `use_flag` of a `race_item_catalog` goods: the Race Item's, the only one) never adds a `zone_history` entry: the server resolves the item the runner holds, whatever it is, when it is held as that goods, sending `item_remove` to a Shield holder that blocked it, `item_notice` to a Star holder that blocked it, `item_effect` to the targets and `item_result` to the sender, in that order (see [Item messages](#item-messages-races-with-items)), and ignores it otherwise; it is acked after the resolution. The resolution clears the held item, and a use older in IGT than the held item's grant is ignored, so the replay of a resolved use never spends an item granted since (any item: they share the goods). Rejected if race is not running (see [Race State Gating](#race-state-gating)) or if the reported IGT is implausible (outruns wall-clock time by more than 60 seconds, wrong save detected). Rejected events are ACKed (if `message_id` is present) so the mod stops replaying them, but nothing is recorded.

`message_id` is optional for backward compatibility. Newer mods attach a monotonically increasing client-local ID so the server can acknowledge persistence and deduplicate replayed `event_flag` messages after reconnect.

**Revisited nodes:** Multiple flags can map to the same DAG node (e.g., shared entrance merges where several branches connect to a single cluster). When a player backtracks and re-enters a previously visited node, a new entry is appended to `zone_history` with the current `igt_ms`. This enables accurate per-visit time and death attribution. A flag resolving to the node of the last entry within 1 s of its IGT (`SHARED_ENTRANCE_DEDUP_MS`) is that arrival's counterpart, not a revisit (a shared entrance raises several flags at once): it gets no entry and no `zone_update`, only its `event_flag_ack` when it carries a `message_id`. On a relay race a flag is folded only into the runner's own last entry with no take recorded on it, since a take hands the team's IGT to its receiver (`RELAY.md`, Baton, "Operations", `relay_taken`). Only first visits trigger a `leaderboard_update` broadcast; revisits trigger a `player_update` instead. In both cases a `zone_history` snapshot is also emitted to spectators so they can update their local store.

**Timing:** Regular event flags (fog gate traversals) are detected immediately by polling but deferred until loading screen exit. This ensures spectators see progress updates in sync with the player's arrival, and prevents zone name spoilers during loading screens. The `finish_event` (final boss kill) and the seed's `boss_flags` (the other boss kills) are the exception: they are sent immediately since boss kills don't trigger a loading screen, once each, and never cleared in game memory. Race item use flags are also sent immediately, and cleared after capture like fog flags.

**Acknowledgement:** On new protocol versions, the server sends `event_flag_ack` after the `event_flag` has been committed; a race item use flag is acked once its resolution has committed and its item messages have been sent. The mod keeps the flag in an in-flight set until this ACK arrives. If the connection drops first, the mod replays the unacknowledged `event_flag` on reconnect; if the game closes first, the next launch replays it, with the previous process's `message_id` (see "Surviving a Game Restart" in `EVENT_FLAG_TRACKING.md`). The server stores `message_id` in `zone_history` entries of type `"fog"` and treats replays with the same `message_id` as idempotent (ACK again, no second append). The server also ACKs messages that it deduplicates or rejects on its own (shared-entrance counterpart, unknown flag, history cap reached, or wrong save): without that ACK the mod would keep the message in-flight and replay it after a reconnect, and the dedup check against `history[-1]` would no longer match once the player has progressed, causing a stale duplicate with the original (older) `igt_ms` to be appended.

```json
{
  "type": "event_flag",
  "flag_id": 1040292842,
  "igt_ms": 4532100,
  "message_id": 17
}
```

| Field        | Type       | Description                                                       |
| ------------ | ---------- | ----------------------------------------------------------------- |
| `flag_id`    | `integer`  | Event flag ID set by the EMEVD script                             |
| `igt_ms`     | `integer`  | In-game time in milliseconds at the moment of the transition      |
| `message_id` | `integer?` | Optional client-generated idempotency key for ACK/replay handling |

#### `zone_query`

Sent at loading screen exit when no event_flag was detected (death, respawn, fast travel, quit-out). All fields are optional. The server tries grace lookup first, then falls back to map_id-based resolution. When `igt_ms` is present, the query is rejected if the reported IGT is implausible (outruns wall-clock time by more than 60 seconds, wrong save detected). Rejected queries are ACKed (if `message_id` is present) so the mod stops replaying them, but nothing is recorded.

```json
{
  "type": "zone_query",
  "igt_ms": 60000,
  "grace_entity_id": 10002950,
  "map_id": "m10_00_00_00",
  "position": [100.0, 50.0, 200.0],
  "play_region_id": 12345,
  "quit_out": true
}
```

| Field             | Type                        | Description                                                                                                                                                                                                                                                                                                                                                                                                                                                        |
| ----------------- | --------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| `igt_ms`          | `integer`                   | In-game time in milliseconds at the moment of the query                                                                                                                                                                                                                                                                                                                                                                                                            |
| `grace_entity_id` | `integer \| null`           | Grace entity ID captured by the warp hook during fast travel                                                                                                                                                                                                                                                                                                                                                                                                       |
| `map_id`          | `string \| null`            | Map ID string (e.g. `m10_00_00_00`) for map-based fallback                                                                                                                                                                                                                                                                                                                                                                                                         |
| `position`        | `[number, number, number]?` | Player position `[x, y, z]` (reserved for future use)                                                                                                                                                                                                                                                                                                                                                                                                              |
| `play_region_id`  | `integer \| null`           | Play region ID (reserved for future use)                                                                                                                                                                                                                                                                                                                                                                                                                           |
| `quit_out`        | `boolean?`                  | Optional, omitted when false; marks a post-quit-out reload (on a relay race, also the reload of the member's save after another one) so the server resumes the participant's current zone (logged as an info line, "quit-out detected, resuming node_id=...") instead of running the resolution heuristics. Falls back to those heuristics (trusting the reported position) if the stored current zone is no longer part of the seed's graph (e.g. after a reroll) |

**Response:** The server sends a `zone_update` (unicast) if the query resolves to a node in the current seed's graph. No response if unresolvable or ambiguous.

**Backtrack recording:** When the resolved node differs from `current_zone`, the server appends a new `zone_history` entry (recording the backtrack via death/teleport/quit-out) and emits a `zone_history` snapshot to spectators. First visits trigger `leaderboard_update`; revisits trigger `player_update`. If the resolved node matches `current_zone`, only `current_zone` is refreshed (no history append, no `zone_history` snapshot).

#### `finished`

Player finished the race. Server-side schema only; the mod does not send this directly. Instead, finishing is handled automatically when the server receives an `event_flag` matching the seed's `finish_event`. The server does accept `finished` if sent directly, but this path is not used by the mod in practice. A finish whose IGT is past the race's `igt_cutoff_ms` eliminates the runner instead, like a `status_update` past it.

```json
{
  "type": "finished",
  "igt_ms": 7654321
}
```

#### `pong`

Heartbeat response. Sent by the mod in reply to a server `ping`.

```json
{
  "type": "pong"
}
```

### Server → Client

#### `auth_ok`

Authentication successful. Contains initial race state.

```json
{
  "type": "auth_ok",
  "participant_id": "uuid",
  "race": {
    "id": "uuid",
    "name": "Sunday Showdown",
    "status": "setup",
    "started_at": null,
    "seeds_released_at": null,
    "race_ends_at": null
  },
  "seed": {
    "seed_id": "uuid",
    "total_layers": 12,
    "graph_json": null,
    "event_ids": [1040292801, 1040292802, 1040292847],
    "finish_event": 1040292847,
    "spawn_items": [
      { "id": 10500, "qty": 1 },
      { "id": 16300, "qty": 1 }
    ],
    "items_spawned_flag": 1050290000
  },
  "participants": [
    {
      "id": "uuid",
      "twitch_username": "player1",
      "twitch_display_name": "Player1",
      "status": "registered",
      "current_zone": null,
      "current_layer": 0,
      "current_layer_tier": null,
      "igt_ms": 0,
      "death_count": 0,
      "color_index": 0,
      "mod_connected": false,
      "zone_history": null
    }
  ]
}
```

`participant_id`: the authenticated participant's UUID, used by the mod to identify itself in leaderboard updates.

`seed_id`: the seed's UUID, used by the mod to detect stale seed packs after a reroll (compared against the seed_id in the local config).

`event_ids`: sorted list of event flag IDs the mod should monitor. Opaque to the mod, no mapping to zones or nodes is provided. `graph_json` is always `null` for mods.

`finish_event` _(int | null)_: Flag ID for the final boss kill. The mod sends this immediately (no loading screen on boss kill). Fog flags are deferred to loading screen exit.

`held_item` _(string | null)_: on a race with items, the item key the runner holds, confirmed or not, so a restarted mod restores its goods' icon and the held row; null otherwise.

`boss_flags`: sorted defeat flags of every boss node of the seed except the final boss. The mod reports each one once, at once, through `event_flag` and never clears it in game memory; the server records the kill on the node's `zone_history` (see [`event_flag`](#event_flag)). Empty from an older server, and then the mod watches no boss.

`spawn_items`: list of items to spawn at runtime via `func_item_inject`. Used for item types not supported by EMEVD's `DirectlyGivePlayerItem` (e.g., Gem/Ash of War, type 4). Each entry has `id` (EquipParamGem row ID) and `qty` (default 1). The mod spawns these once after game load, using `items_spawned_flag` to prevent re-giving on reconnect or game restart. `null` if no runtime-spawned items exist.

`items_spawned_flag`: (int, optional) Event flag ID for runtime item spawn prevention. When present, the mod checks this flag before spawning items, and sets it after. Persists in save file (saved flag range). `null` if not provided by graph.json (backward compat: mod skips flag check).

`latest_mod_version`: (string, optional) no longer sent. The server used it as a soft update notice on protocol-minor lag; that concept does not fit the seed-pack distribution model (see [Protocol Version](#protocol-version)), so the server omits it unconditionally. The field name stays reserved because deployed mod builds still render a notice when it is present.

**Note:** The `race` object includes `started_at`, `seeds_released_at`, and `race_ends_at`. `started_at` is the effective gameplay start: on race launch the server sets it to `now + countdown_seconds` so the countdown window doesn't eat into the configured duration. `race_ends_at` is `null` until the race transitions to `running` (it is computed from `started_at + race_duration_minutes`); when the race starts, the server pushes a [`race_info_update`](#race_info_update) so mods that authed in `setup` pick up the now-populated value. The `race` object also includes `quit_out_penalty_ms` (integer milliseconds, default 2000, 0 disables); the mod applies this penalty to the in-game timer at the reload after each detected quit-out during a running race or training session, with an overlay banner. On a relay race it applies none while a take is in progress, from its receipt to its acknowledgement (the take writes the team's IGT), and a return to the member's own save after another one (its token found again after a load, an earlier read of the process having found it, `docs/RELAY.md`, "The save token") is paid the same way. The `race` object also carries `attempt_id` (string, optional), an opaque id of the run's current attempt: the race's `started_at` and seed (absent before the start, so a mod that authed in setup gets it from the `race_info_update` pushed at the start), or a solo session's reset count. It changes when a race is reset and run again, when its seed is re-rolled after the start (a Daily Seed), or when a Set Seed solo run is reset. The mod saves it with the event flags the server has not acknowledged, and a relaunch drops those of another attempt (see "Surviving a Game Restart" in `EVENT_FLAG_TRACKING.md`). Older mods ignore it; no protocol bump, since the server never needs to know whether a mod reads it.

On a relay race `auth_ok` gains `relay` (a `RelayInfo`, see [Relay messages](#relay-messages-relay-races)); it is `null` on any other race.

#### `auth_error`

Authentication failed. Connection is closed with code 4003. A banned account gets the message "Your account is banned" (race and training mods alike).

```json
{
  "type": "auth_error",
  "message": "Invalid mod token"
}
```

#### `error`

Generic error during the message loop (not auth phase). Sent when a gameplay message is rejected. Examples: race not running, wrong save detected (IGT outruns wall-clock time by more than 60 seconds). The server re-sends the error on every rejected message while the condition holds (approximately once per second), so the mod's error display remains effective without requiring explicit ACK or state tracking.

```json
{
  "type": "error",
  "message": "Race not running",
  "code": "race_not_running"
}
```

```json
{
  "type": "error",
  "message": "Wrong save loaded, please reload your race save",
  "code": "wrong_save"
}
```

| Field     | Type             | Description                                                                                             |
| --------- | ---------------- | ------------------------------------------------------------------------------------------------------- |
| `message` | `string`         | Human-readable error description                                                                        |
| `code`    | `string \| null` | Optional machine-readable error code (see table below). `null` for legacy errors or unknown conditions. |

**Error codes and display semantics:**

| Code                  | Category | Meaning                                                                                                                                                                                                                                                                                                | Server Message (rendered by mod as persistent coded condition) |
| --------------------- | -------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ | -------------------------------------------------------------- |
| `wrong_save`          | Blocking | Player loaded a save with IGT too high (likely a prior-run save)                                                                                                                                                                                                                                       | "Wrong save loaded, please reload your race save"              |
| `fresh_save_required` | Blocking | First status_update of a race or training session with a non-fresh save (IGT > 60s)                                                                                                                                                                                                                    | "Please start a New Game"                                      |
| `race_not_running`    | Waiting  | Race has not started or has finished                                                                                                                                                                                                                                                                   | "Race not running"                                             |
| `countdown`           | Waiting  | Race is in countdown phase (event flags not yet accepted); for the status_update-driven codes, the server re-sends the error on every rejected message while the condition holds, but `countdown` is emitted once per rejected `event_flag`, so its line shows as a short flash rather than persisting | "Race countdown in progress"                                   |
| `session_inactive`    | Waiting  | Training session ended (finished, abandoned, or cancelled) while the mod is still connected                                                                                                                                                                                                            | "Solo session not active"                                      |

**Display logic:** The mod caches the most recent error receipt timestamp and renders the coded condition with a persistent red banner (blocking codes) or calm amber line (waiting codes) if the timestamp is younger than 3 seconds. This 3-second window allows errors to persist visibly as the server re-sends them every ~1 second, but drop automatically after resolution without requiring a separate clear message. The mod logs a coded condition once per stretch: `[WS] Error` at warn level when it is not already displayed (a new code, or the same one after it expired), `[WS] Error again` at debug level for the re-sends. Unknown or absent codes fall back to legacy behavior: a transient 3-second display, and a warn line each time. Old mod builds ignore the `code` field entirely.

#### `race_start`

Race has started. Followed immediately by a `zone_update` unicast for the start node (on a relay race, to each team's holder only). Includes `countdown_seconds` for a cosmetic countdown before the race effectively begins. During the countdown period, the server rejects `event_flag` messages. Clients should display a countdown (N→1→GO!) and delay event flag / status update sending. When `countdown_seconds` is `0`, there is no countdown (backward compatible).

```json
{
  "type": "race_start",
  "countdown_seconds": 10
}
```

#### `leaderboard_update`

Broadcast to all mods and spectators when any player's state changes (ready, new zone discovery, finish).

```json
{
  "type": "leaderboard_update",
  "participants": [...],
  "leader_splits": { "0": 0, "1": 30000, "2": 75000 }
}
```

| Field           | Type             | Description                                                                   |
| --------------- | ---------------- | ----------------------------------------------------------------------------- |
| `participants`  | `list`           | Pre-sorted participant list (see [Leaderboard Sorting](#leaderboard-sorting)) |
| `leader_splits` | `dict<int,int>?` | Leader's entry IGT per layer (`null` if no leader yet)                        |

`leader_splits` maps layer index → IGT at which the leader first entered that layer. Used by the mod for client-side LiveSplit gap computation. Keys are serialized as strings in JSON.

`zone_history` is always `null` in `leaderboard_update` broadcasts (and in `player_update`). Clients bootstrap the full history from `race_state` on the spectator endpoint, then apply `zone_history` snapshots to track new visits and death attribution. Mods don't consume `zone_history`, so they never need a fresh copy. See [zone_history updates](#zone_history-updates).

**Async races (per-mod projection).** Daily Seeds (`daily_date != null`) and event qualifier seeds (`event_slot` of the form `qualifier:<mode>:<n>`), together `Race.projects_ghosts`, replay against asynchronous ghosts, so a finished or concurrent runner must appear as if racing in parallel with the local viewer. For these races, web spectators still receive the real-state payload, but each connected mod whose participant is currently `playing` receives a payload tailored to its own IGT: every other participant's `status`, `current_zone`, `current_layer`, `igt_ms`, `death_count` and `zone_history` are projected to the viewer's IGT; a `boss_kill_igt_ms` on a `zone_history` entry past that IGT is dropped from the projected entry. The wire format is identical to a regular `leaderboard_update`; the mod does not know it is consuming a projection. Non-playing mods (ready, registered, finished, abandoned) receive the same real payload as spectators, so projection is suspended outside the viewer's `playing` window. See `server/speedfog_racing/websocket/race/projection.py`.

#### `race_status_change`

Race status changed. Broadcast to all mods and spectators. Includes `started_at` and `countdown_seconds` when transitioning to `running`.

```json
{
  "type": "race_status_change",
  "status": "running",
  "started_at": "2026-02-19T14:00:00Z",
  "countdown_seconds": 10
}
```

| Field               | Type      | Description                                                                                                                |
| ------------------- | --------- | -------------------------------------------------------------------------------------------------------------------------- |
| `status`            | `string`  | New race status (`running`, `finished`)                                                                                    |
| `started_at`        | `string?` | ISO 8601 timestamp of effective gameplay start (already shifted by `countdown_seconds`); included when status is `running` |
| `countdown_seconds` | `int?`    | Cosmetic countdown duration in seconds, included for `running`                                                             |

**Note:** The mod does not currently consume `started_at` from this message; the field is silently ignored by serde. The mod refreshes the rest of its cached RaceInfo from a separate `race_info_update` broadcast (see below).

#### `race_info_update`

A refreshed [RaceInfo](#raceinfo) snapshot broadcast to all mods and spectators whenever a race-level field changes outside the normal lifecycle messages. Receivers replace their cached RaceInfo wholesale (no per-field merge). Emitted in four situations:

- The organizer or an admin issues a `PATCH /races/{id}` that mutates a tracked field (`name`, `is_public`, `open_registration`, `max_participants`, `scheduled_at`, `late_join_window_minutes`, `race_duration_minutes`, `private_dag`, `deathless`, `custom_rules`). No-op PATCHes do not broadcast.
- The race transitions from `setup` to `running` (`POST /races/{id}/start`). At that point `started_at` becomes non-null and `race_ends_at` becomes computable; the broadcast lets mods that authed in `setup` pick up the new deadlines without reconnecting.
- The seed is rerolled (`POST /races/{id}/reroll-seed`). `race_state` carries the new full seed to spectators, but mods are not on that channel, so the `race_info_update` is what delivers the new `seed_id` to a connected mod, letting it raise the "SEED OUTDATED" banner mid-session (not just at the next `auth_ok`).
- A finish moves the in-game cutoff of an event's playoff stage or showcase race (`igt_cutoff_ms`): the first finish sets it, a later, faster one brings it down, and a disqualification or its cancellation recomputes it (see the Playoff scoring section of `EVENTS.md`).

```json
{
  "type": "race_info_update",
  "race": {
    "id": "uuid",
    "name": "Sunday Showdown",
    "status": "running",
    "started_at": "2026-02-19T14:00:00Z",
    "seeds_released_at": "2026-02-19T13:55:00Z",
    "race_ends_at": "2026-02-19T18:00:00Z"
  }
}
```

| Field  | Type     | Description                       |
| ------ | -------- | --------------------------------- |
| `race` | `object` | Full [RaceInfo](#raceinfo) object |

#### `zone_update`

Unicast to the originating mod after an `event_flag` is processed, after `zone_query` (fast travel), after `auth_ok` (reconnect during a running race), or after `race_start` (for the start node). Contains the entered zone's display name, tier, layer, exits with discovery status, and whether this is the player's first visit to this zone.

An exit is discovered once its destination is in the player's `zone_history`. On a Set Seed race or solo session (`mode` `set_seed`), whose seed the player knew beforehand, every exit is discovered in every `zone_update` of the run, as if the player had visited every destination. The server decides what the overlay may name: an undiscovered exit's `to_name` is `"???"`, never the destination's real name.

```json
{
  "type": "zone_update",
  "node_id": "graveyard_cave_e235",
  "display_name": "Cave of Knowledge",
  "tier": 5,
  "original_tier": 8,
  "layer": 2,
  "is_first_visit": true,
  "unused_exits": 1,
  "defeat_flag": null,
  "exits": [
    {
      "text": "Soldier of Godrick front",
      "to_name": "???",
      "discovered": false
    },
    {
      "text": "Stranded Graveyard first door",
      "to_name": "Magma Wyrm Makar",
      "discovered": true
    }
  ]
}
```

| Field                | Type     | Description                                                                                                                                       |
| -------------------- | -------- | ------------------------------------------------------------------------------------------------------------------------------------------------- |
| `node_id`            | `string` | DAG node ID                                                                                                                                       |
| `display_name`       | `string` | Human-readable zone name (localized)                                                                                                              |
| `tier`               | `int?`   | Node tier in the current graph layout (null for start node)                                                                                       |
| `original_tier`      | `int?`   | Original tier before graph rebalancing (null if same as `tier` or unknown)                                                                        |
| `layer`              | `int?`   | 0-indexed layer of this zone in the graph (used by mod to detect backtracking)                                                                    |
| `is_first_visit`     | `bool`   | Whether this is the player's first visit to this zone (false on reconnect)                                                                        |
| `unused_exits`       | `int?`   | Exits of this zone no edge takes (neither leaving nor the one entered by); null on a seed that predates graph 4.13                                |
| `defeat_flag`        | `int?`   | The zone's boss defeat flag when it is a boss arena, one of the seed's `boss_flags` (the final boss's arena carries none); null elsewhere         |
| `exits`              | `list`   | Fog gates leaving this zone                                                                                                                       |
| `exits[].text`       | `string` | Fog gate label text (may include `[Zone Name]` annotation after i18n)                                                                             |
| `exits[].to_name`    | `string` | Destination zone display name (localized) once discovered, the actual boss name(s), ", "-joined, when it hosts a boss; `"???"` while undiscovered |
| `exits[].discovered` | `bool`   | Whether the destination has been visited (in zone_history), always true on a Set Seed run                                                         |

#### `event_flag_ack`

Unicast ACK sent to the originating mod after an `event_flag` has been durably committed, or after a replay with the same `message_id` has been recognized as already committed.

```json
{
  "type": "event_flag_ack",
  "message_id": 17
}
```

| Field        | Type      | Description                                 |
| ------------ | --------- | ------------------------------------------- |
| `message_id` | `integer` | Echo of the client-supplied `event_flag` id |

#### Item messages (races with items)

Sent only on a race with `race_items` on. The server writes the banner text and the mod draws it; `banner.icon` is the catalog icon key (the three Rune Pouch variants share one). `reminder` is the optional line under the race panel, counting down from the moment the effect applies. A self item (Mushroom, Rune Pouch, Star) sends its effect to the sender's own mod with a null `banner` and `reminder`, right before its `item_result`, which carries both.

```json
{
  "type": "item_effect",
  "item": "red_shell",
  "effect": {
    "kind": "damage",
    "base_pct": 20,
    "floor_pct": 20,
    "tail_pct": 5
  },
  "banner": {
    "icon": "red_shell",
    "title": "Red Shell",
    "line": "Hit for 20% HP",
    "detail": "from Gideohana"
  },
  "reminder": null
}
```

| Message       | Fields                                                          | Description                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                     |
| ------------- | --------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `item_grant`  | `grant_id`, `item`, `banner`                                    | Spawn the item's goods (with the item's icon) and show the banner. Re-sent at every auth until the mod answers `item_received`, and after each `item_inventory` while unconfirmed, the one whose goods confirms it included (the copy may stand for another item: the mod then skips the spawn)                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                 |
| `item_effect` | `item`, `effect`, `banner?`, `reminder?`, `impact_speffect_id?` | An item hits this runner, or applies the runner's own self item (null `banner`). `effect.kind` is `speffect {speffect_id, duration_ms?}`, `damage {base_pct, floor_pct, tail_pct}`, `ink {duration_ms}`, `equip_load {speffect_id, duration_ms, load_pct}`, `vanish {duration_ms}`, `unseen_foes {duration_ms}`, `slow_mo {duration_ms, speed_pct}`, `scale {duration_ms, scale_pct}` (the Giant), `lightning {speffect_id, duration_ms, scale_pct}`, `camera {duration_ms, variant}`, `steal_talisman {talismans, roll, report_id}` (no banner), `talisman {talisman_id, give_flag?}` (to the thief, after the victim's `item_report`; `give_flag`, graph.json 4.19, is the seed's flag whose event awards the talisman through an item lot, with the pickup popup: the mod raises it, and without one, or when the write fails, gives the talisman itself, silently; an older mod ignores it), `junk_weapon {weapon_id}` or `hunter {chr_id, npc_param_id, think_id, duration_ms, report_id}`, dumped without null fields. `impact_speffect_id`, present only when the item has one, is a SpEffect the mod applies once right after the effect (graph.json 4.18 `impact_speffect`: the Red Shell's and the Lightning's explosion, the Banana's slip); an older mod ignores it |
| `item_notice` | `banner`                                                        | A banner with nothing applied: a Star holder's "blocked" banner (shown like a Shield's block banner), or the notice of a steal or Hunter report                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                 |
| `item_result` | `item`, `banner`, `reminder?`                                   | Outcome of the runner's own item use (hit, blocked, missed, or the self item's line)                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                            |
| `item_remove` | `goods`, `banner?`                                              | Raise the goods' `remove_flag` so the game drops it; with a banner to a shield holder whose shield blocked                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                      |

#### Relay messages (relay races)

Sent only on a relay race. `RelayInfo` is the one place a mod reads relay state: it comes with `auth_ok` and again in every `relay_update`. The `RelayInfo` of `auth_ok` reads the runner itself connected and not ready (it sends `relay_ready` after `auth_ok`); a `relay_update` follows at once and is authoritative.

`CharacterState`: the single field `grace_flags`, at most 1000 event flags of the lit graces, each an integer from 0 to 2^31 - 1 (2147483647). A handoff carries the graces and nothing of the character: each runner keeps their own. A `relay_state` out of these bounds is dropped like any malformed message, so a stored state always fits the mod's types. A state carrying other fields (`attributes`, `level`, `runes`, `items`: the shape before this one) is accepted and read as its graces.

`RelayMember`: `{participant_id, name, zones, status, online, ready, validated, is_live, stream_url}`. `ready` is the member's last `relay_ready`, false when offline; `status` is any participant status.

`RelayLootItem`: `{id, qty, gem?}`, an item as the mod's give function takes it: `id` from 0 to 2^32 - 1 (the param id with its category in the top bits), `qty` from 1 to 999, and `gem`, the ash of war a weapon comes with (its `EquipParamGem` row id, with no category in the top bits, from 1 to 2^31 - 1), sent only when set: an item without one is `{id, qty}`. The mod reads an absent `gem` and a null one alike, as none.

`RelayLootEntry`: what one boss gives, the seed's `relay.loot` entry of its defeat flag:

```json
{
  "flag": 10000800,
  "received_flag": 1050297000,
  "pickup_flags": [510060],
  "items": [{ "id": 536874924, "qty": 1 }],
  "rune_speffect": 755891000,
  "runes": 13000
}
```

`flag` is the boss's defeat flag, `received_flag` the flag the mod raises once the entry is in its save, `pickup_flags` the pickup flags of the boss's reward rows (at most 16, possibly none), `items` at most 64 (possibly none), `rune_speffect` the SpEffect that pays `runes` (null when the boss pays none). Every integer but an item's `id` and `qty` is from 0 to 2^31 - 1.

`RelayInfo`:

```json
{
  "team_id": "uuid",
  "team_name": "Red Team",
  "team_status": "playing",
  "cap": 5,
  "holder_id": "uuid",
  "holder_online": true,
  "zone_name": "Leyndell, Royal Capital",
  "zone_boss": null,
  "baton_free_in_s": null,
  "role": "holder",
  "gates_locked": false,
  "members": [],
  "flags": {
    "lock_flag": 1050290500,
    "chapel_warp_flag": 1050290501,
    "travel_lock_flag": 1050290503,
    "roundtable_warp_flag": 1050290504,
    "warp_flag_base": 1050290510,
    "zone_flag_base": 1050294000,
    "token_flag_base": 1050297900,
    "token_bits": 24
  },
  "token": 9021457,
  "bound": false,
  "music_flags": [],
  "music_watch_flags": [10002802]
}
```

- `team_status`: the team's participant status. `finished`, `abandoned` or `disqualified` tells the mod its race is over: it lowers its lock.
- `holder_id`: null when the team has no holder.
- `zone_name`: the `display_name` of the zone a taker would restart (the zone of the team's last fog gate, or the start zone before any gate), its node id when it has none, null when the graph does not know the node.
- `zone_boss` (1.21): when that zone is a boss node (`boss_arena`, `major_boss`, `final_boss`), the boss(es) fought there, as a discovered exit names them (`randomized_bosses`, else `boss_name`, joined with ", "): "Ralva the Great Red Bear" in the arena whose `zone_name` is "Altus Plateau - Lux Ruins - Demi-Human Queen Gilika". Null for any other zone, before the team's first gate, and for a boss node that names no boss. Not translated, like `zone_name`. The mod names the holder's whereabouts with it on the waiting banner (`docs/RELAY.md`, "Overlay" under "Mod"); `zone_name` stays the place a taker restarts.
- `role`: `holder` only for the team's holder while the baton is not free. Once the baton is free (a take nobody acknowledged), the nominal holder reads `waiting` with `baton_free_in_s: 0`, locks again, and may take the baton back like any teammate.
- `gates_locked`: true for a holder at or over their cap.
- `baton_free_in_s`: 0 when the baton is free (a take nobody acknowledged, or no holder), whatever the holder's connection; otherwise null while the holder is online, else the seconds before the baton can be taken (the offline wait is 60 s, counted from the holder's disconnect, from the race start for a holder not connected then (the countdown's end: 60 through the countdown), or from a server restart; the whole 60 until the absence is recorded; never above 60).
- `flags`: the flags of the seed's `relay` block, every key but `warp_flag_count` and `loot` (a seed whose block lacks one of them, or holds one that is not an integer from 0 to 2^32 - 1, what the mod reads each into, is not a relay seed).
- `token`: the receiving member's own save token, from 1 to 2^24 - 1 (`token_bits`), null until their save is validated (their first report after the start, the team's first holder included). Drawn once per validation and sent only to that member: no `members[]` entry carries a token. The mod writes it into the save and confirms with `relay_bound`.
- `bound`: true once the server recorded the member's `relay_bound` with that token. A race reset clears both (`token` null, `bound` false). Server side in `docs/RELAY.md` ("One character per member").
- `music_flags` (1.20): at most 3 flags the receiving member's mod keeps raised while a fight is on (the team plays, its baton is held by a connected holder whose take is not awaited, its current zone is a boss node whose boss it has not killed, and the seed's `relay.music` names that boss), for a member who does not hold the baton and is still in the race: the boss's theme flag, then the first of the seed's two heat flags when the fight's phase (the holder's last `status_update.boss_phase` in that fight since it last connected or took the baton, 0 until it reports one) is 1 or 2, then the second when it is 2. Empty for the holder, for a member who is out, and when no fight is on.
- `music_watch_flags` (1.20): at most 2 flags, to the holder while a fight is on: the boss's heat-up flags (first heat up, then second), which its mod reads to report the phase (`status_update.boss_phase`). Empty for every other member and when no fight is on. A mod reads either list absent (a server older than 1.20) as empty. Server side in `docs/RELAY.md` ("Boss music" under "Baton"), mod side in its "Boss music" under "Mod".

| Message         | Fields                                                                                                                                       | When                                                                                                                                                                                                                                                                                                              |
| --------------- | -------------------------------------------------------------------------------------------------------------------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `relay_update`  | `relay: RelayInfo`                                                                                                                           | Anything in `RelayInfo` changed for this mod's team (each connected member gets its own `role` and `gates_locked`), the race start included; also after each `zone_query` of the holder that resolved, whether or not the zone changed                                                                            |
| `relay_release` | `handoff_id: str`, `to_name: str`, `pulled: bool` (1.22, default false)                                                                      | To the holder: send your state, lock, go to the Roundtable Hold. `pulled`: `to_name` asked for the baton (a pull), the holder did not offer it                                                                                                                                                                    |
| `relay_take`    | `handoff_id: str`, `state: CharacterState \| null`, `igt_ms: int`, `defeat_flags: int[]`, `warp_flag: int \| null`, `zone_name: str \| null` | To the new holder. `state` null: no state known yet. Before the team's first gate `warp_flag` is the Chapel warp flag (waiting runners are at the Roundtable Hold)                                                                                                                                                |
| `relay_refused` | `code: str`, `message: str`                                                                                                                  | A request was refused. Codes: `not_holder`, `target_unavailable`, `target_at_cap`, `at_cap`, `holder_online`, `not_ready`, `not_validated`, `busy`, `holder_changed` (1.22), `holder_unresponsive` (1.22)                                                                                                         |
| `relay_loot`    | `entries: RelayLootEntry[]`, `paid: bool`, `announce: { runner: str, boss: str } \| null`                                                    | What the team's dead bosses give, to a member still in the race: at a counted kill (the killer `paid: true`, `announce` null; each teammate `paid: false` with `announce`), and after every `auth_ok` once the team has a kill, while the team is still in the race (every entry, `paid: false`, `announce` null) |

`relay_loot`: the team shares the loot of its bosses, each runner keeping their own character. At a counted kill (a re-report is none) the entry of that boss goes to each connected member still in the race: the member who reported the kill gets `paid: true` and `announce: null` (their game paid it; their mod only marks it received), each teammate `paid: false` and `announce` (`runner`, the killer's `members[].name`; `boss`, the boss's name) for a banner. After every `auth_ok` of a member still in the race, once the team has a kill, one `relay_loot` follows the `relay_update` of the connection with the entry of every boss the team killed, `paid: false`, `announce: null`: a member who was offline or joined the run late catches up. Nothing goes to a member who is out (`abandoned`, `disqualified`), to a team that is over (`team_status` `finished`, `abandoned` or `disqualified`: a member of a finished team who reconnects gets no `relay_loot`), to another team, or for a boss without a usable entry. The final boss is never in a `relay_loot`: it has no entry, its kill being the finish. The server keeps no trace of what a mod received: the same entry may come any number of times, and the mod decides from its save (`received_flag`). Server side in `docs/RELAY.md` ("Boss loot" under "Baton"), mod side in its "Boss loot" under "Mod".

Handoff: `relay_handoff_request` (holder), the server checks, `relay_release` (holder), `relay_state` with the `handoff_id` (holder), the server stores the state, flips the holder, sends `relay_take` (target) and `relay_update` to the team, and broadcasts the leaderboard (the team's row names its new holder); the giver's mod reads `role: "waiting"` in that update and only then locks and warps to the Roundtable Hold (the lock follows the server's word, so a cancelled handoff never strands a holder locked); `relay_taken` (target), then `relay_update` to the team and a leaderboard broadcast.

Takeover: `relay_take_request` (teammate), the server checks, flips the holder and sends `relay_take` with the stored state and the last team IGT (target), `relay_update` to the team and a leaderboard broadcast; then `relay_taken` (target), `relay_update` to the team and a leaderboard broadcast. A take not acknowledged in 30 s frees the baton: `relay_update` to the team and a leaderboard broadcast, the team's row then naming no holder.

Pull (1.22): `relay_take_request` with `holder_id` (teammate), the server checks (the baton not free, that holder still holding it and online, the asker able to receive: `holder_changed` when another holds it now), then `relay_release` with `pulled: true` and `to_name` the asker (holder); from there it is a handoff: `relay_state` with the `handoff_id` (holder), the flip, `relay_take` (asker), and so on. A pulled release never expires by itself: it blocks every other request of the team (`busy`) until it ends, and every end that hands nothing over sends the asker one `relay_refused`: `holder_unresponsive` when the holder's state does not come within 15 s, when the holder disconnects or goes out, or when its state is refused; the asker's own code when, at the holder's answer, the asker can no longer receive (`not_ready`, `at_cap`, ...). The holder then keeps the baton and gets the `relay_update` it gets for any release that flips nothing; it is never sent `target_at_cap` for a pull. Nothing is sent once the team no longer plays.

A mod sends no progress (`status_update`, `event_flag`, `zone_query`, `relay_state`) between `relay_take` and its `relay_taken`; the server would ignore it. The same holds for the replays of a reconnection while that `relay_taken` is unconfirmed: the acknowledgement may have died with the old socket. The replays wait for the first of the confirmation, a `relay_update` (never an `auth_ok`) naming the runner holder with `role: "holder"`, received while the mod has no take in progress and no acknowledgement due again (the update that follows a take sent again does not count), or the `relay_taken` answering the take sent again, 5 s at most. A `relay_take` may arrive again after a reconnect, with the same `handoff_id` (the server sends it again after `auth_ok`, just before the `relay_update` of the reconnection, while it still awaits that `relay_taken`): the mod applies a given `handoff_id` once and answers it with `relay_taken` again.

A `relay_state` answering a release whose target is by then at or over the cap (the cap drops when a teammate's save is validated) flips nothing: the giver gets `relay_refused` `target_at_cap`, then a `relay_update`, and keeps the baton. A `relay_state` carrying an expired or unknown `handoff_id` is answered with a `relay_update` to its sender, so a giver who already locked learns that it still holds the baton (from the holder, its state is still kept as a checkpoint); so is any `relay_state` from a runner who does not hold the baton (nothing of it is kept). The holder's `relay_state` with `handoff_id` null is a checkpoint (the mod sends one at each zone entry): it is kept, unanswered, for a later takeover. A `relay_state` whose `igt_ms` the wrong-save guard refuses is never kept: as a checkpoint it is dropped, as the answer to `relay_release` it flips nothing (the handoff is dropped, the holder stays holder and gets a `relay_update`). A team whose `team_status` is still `ready` (its first holder has not reported, so its save is not proven fresh) keeps no `relay_state` at all and its IGT stays 0, but its answer to `relay_release` still hands the baton over: the receiver's `relay_take` carries `state: null` and `igt_ms: 0`. A request is refused with `busy` while the race is not running, during the countdown, while the team is neither `ready` nor `playing`, or while a handoff of the team is in flight. A `relay_take` not acknowledged within 30 s sets the baton free; a `relay_take` still awaited whose `relay_taken` arrives after that clears it again (the receiver plays on); a `relay_release` not answered within 15 s cancels the handoff. A flip to a target whose mod is no longer connected sets the baton free at once and sends it no `relay_take` (none is awaited).

A member out (their abandon, the organizer's removal, a disqualification, 30 minutes offline) sends the team a `relay_update`: a baton they held is free at once (`holder_id` null, `baton_free_in_s: 0`, nobody gets it automatically), `cap` is recomputed on the members who share it (so `gates_locked` may drop), a handoff in flight that names them is dropped, and their own `members[].status` reads `abandoned` or `disqualified`: their race is over. A team with nobody left, or whose member was disqualified with the team scope, is out (a runner disqualification is an abandon for the team), and so is a team whose IGT stood still for 30 minutes with no holder; a team finished or out reads it in `team_status`. Server side in `docs/RELAY.md` ("Lifecycle").

`relay_take`: `igt_ms` is the team's IGT; `defeat_flags` holds the defeat flag of every boss the team killed, the current zone's included; `warp_flag` is `warp_flag_base + (n - zone_flag_base)`, n being the connection flag of the last zone the team entered through a fog gate (backtracks never move it), and `zone_name` names that zone; before the team's first gate `warp_flag` is `chapel_warp_flag` (waiting runners are at the Roundtable Hold, so the take warps them to the Chapel) and `zone_name` is null. A runner at or over their cap never receives the baton (`target_at_cap` for a handoff, `at_cap` for a take), the final zone included. `relay_refused.message` is a short English text per code. The refusal order and the server side are in `docs/RELAY.md` ("Baton").

Progress on a relay race: `status_update`, `event_flag` and `zone_query` are applied to the team, and only from the member whose `role` is `holder`, and only once it has sent `relay_taken` for a baton it just received (until then it is treated like a waiting runner, as below). A waiting runner sends them as usual: its `event_flag` and `zone_query` are acknowledged (`event_flag_ack`, `zone_query_ack`) and recorded nowhere, and its `status_update` only runs its own fresh-save gate (its first report once the race runs validates it, `members[].validated`, when the IGT is at most 60 s, else `error` `fresh_save_required`) and keeps the death counter of its own save, so deaths made without the baton are never counted for the team. The holder's reports go through the usual guards on the team's IGT. A holder's `zone_query` that resolves to a node is followed by a `relay_update` to the team, whether or not the zone changed: a death, a quit-out or a fast travel moves the team's zone with no gate or kill, which may start or stop a fight's music (`docs/RELAY.md`, "Boss music" under "Baton"). The legacy `finished` message is ignored; a team finishes on its holder's `finish_event` flag. A reconnecting holder gets the `zone_update` of the team's zone, a waiting runner none.

Mod side (`docs/RELAY.md`, "Mod"): a runner who does not hold the baton waits at the Roundtable Hold, and the mod sends `relay_ready` on every change of its readiness (loaded there with its lock and travel lock raised, on a save that carries its `token`, bound, or none drawn yet) and after every `auth_ok`. It writes the member's `token` into the save's token flags when the save holds none, reads it back after every load, and confirms it with `relay_bound` once per connection while `bound` reads false; a save that holds another value, or none once bound, is a wrong save, into which nothing is written and from which nothing is sent, and the member's save loaded again after one (a load having come since that save was judged wrong, and an earlier read of the process having found the member's token) pays the quit-out penalty, under a quit-out's gates. It sends a `relay_state` (the graces lit) at each zone reveal while it holds the baton (a checkpoint, dropped rather than queued when it cannot be read) and as the answer to a `relay_release`, which it gives up 12 s after receiving it, under the server's 15 s; a `relay_handoff_request` or `relay_take_request` only from the baton key, one at a time, forgotten without an answer after 10 s (a handoff) or 20 s (a take, which a pull answers only once the holder's state came back). It has no local timeout for a take: it applies a received `relay_take` to its end (the team's IGT, the state's graces and the `defeat_flags`, nothing of the character; abandoning the apply at 20 s, under the server's 30 s; an apply a load cut, a death or a quit-out at the Roundtable Hold, is started again, 3 starts at most) and sends `relay_taken` with the first raise of the warp flag. Between the receipt of a `relay_take` and `relay_taken` it sends no `status_update`, `event_flag`, `zone_query` or `relay_state`, and keeps its lock and its travel lock raised; it then keeps the holder role for 5 s after `relay_taken` unless the server speaks first. A `relay_take` it has already acknowledged is answered with `relay_taken` again. A reconnection between its `relay_taken` and the `relay_update` confirming it (one naming it holder with role `holder` while no take is in progress and no acknowledgement is due again) holds the replays of what was in flight until that update or the second `relay_taken`, 5 s at most. It gives the entries of a `relay_loot` into the member's own save, one entry per frame, once that save is loaded and settled, the runner alive, and a read of its token on a settled frame found the member's, and not while a take's apply is in flight: an entry whose `received_flag` reads up is skipped; a `paid` one is only marked (its `received_flag` raised); any other is given (its items one unit at a time, a weapon with its `gem` mounted, at most 64 units, then its `rune_speffect`) and marked, its `pickup_flags` raised with it, unless that save's game paid the boss itself (its `flag` and one of its `pickup_flags` up: marked only). A teammate's live kill (`announce` set, `paid` false) shows a banner.

#### `death_counts`

Aggregated death counts per DAG node across all race participants. Broadcast to all mods when a death is attributed (delta > 0). Also sent as a unicast on reconnect if any deaths have occurred.

The mod uses these counts with `death_flags` from `SeedInfo` to set EMEVD event flags that control in-game bloodstain visibility. Three thresholds: low (1+), med (3+), high (5+).

Never sent on a race attached to an event (`Race.event_slot` set: qualifiers, playoff stages and showcases). A qualifier runs asynchronously over a long window, so bloodstains would leak the early runners' deaths to the later ones; on a playoff or showcase race, they would tell a runner where their opponents died.

```json
{
  "type": "death_counts",
  "counts": {
    "node_a": 4,
    "node_b": 1
  }
}
```

`counts`: sparse dict of node_id to total deaths. Nodes with zero deaths are omitted. Deaths only increase during a race.

#### `player_update`

Single player update, broadcast to all connections (mods + spectators). See also the [Spectator Connection](#websocket-spectator-connection) section.

The participant payload may carry `weapons`: the filtered combo observed in
the runner's hands by the `status_update` this broadcast follows, as raw
runtime IDs in mod-reported order (a single-element list when only one hand
holds a tracked weapon). `null` means "no new observation this tick"
(loading screen, or the broadcast came from another trigger), never
"unarmed": clients keep the last combo they know. Mods ignore the field.

**Async races (mods skipped).** On async races (`Race.projects_ghosts`: Daily Seeds and event qualifier seeds), `player_update` is routed to spectators only. Mods consume `player_update` by overwriting the matching row in their local participant list, which would desync that single row from the projected leaderboard until the next `leaderboard_update` tick (~1s). Mods receive their per-viewer projection through `leaderboard_update` instead.

#### `daily_streak_update`

Daily-streak progression for a user, unicast by the server to **every** connection of that user on the race room, including the mod connection, after a daily run resolves.

```json
{
  "type": "daily_streak_update",
  "current": 7,
  "best": 12,
  "freeze_count": 2,
  "freeze_consumed_for": "2026-06-06"
}
```

The mod has no use for this message and **intentionally ignores it**: it is modeled as a no-op `ServerMessage` variant so it deserializes cleanly instead of tripping a parse-failure warning on every broadcast. The payload (consumed by the web clients) is dropped by the mod's catch-all match arm.

#### `ping`

Heartbeat ping. Sent by the server every 30 seconds. The mod must respond with `pong`.

```json
{
  "type": "ping"
}
```

### Heartbeat

The server sends `{"type": "ping"}` to each connected mod every **30 seconds**. The mod responds with `{"type": "pong"}`. This is an asymmetric design: only the mod detects server absence.

- **Server → Mod:** `ping` every 30s
- **Mod → Server:** `pong` in response
- **Mod timeout:** If no `ping` is received for **60 seconds**, the mod treats the connection as dead and triggers a reconnect
- The server does not track pong responses; it relies on TCP-level `WebSocketDisconnect` for cleanup

### Reconnection

The mod uses exponential backoff for reconnection: 1s → 2s → 4s → ... → 30s (capped).

On reconnect:

- Stale outgoing `EventFlag` messages are re-queued to `pending_event_flags` (not lost)
- Stale `StatusUpdate` messages are discarded
- Mod immediately sends `Ready` (unless training mode)
- Pending event flags are drained and re-sent
- Safety-net rescan: all `event_ids` are re-checked in case flags were set during downtime
- If race is already running, server sends a `zone_update` unicast for the current zone

---

## WebSocket: Spectator Connection

**Endpoint:** `WS /ws/race/{race_id}`

No authentication required (public), but optional auth within a 2-second grace period enables role-based DAG access during SETUP status.

### Client → Server

#### `auth` (optional)

Sent immediately after connecting. If the user is not logged in, send `no_auth` instead so the server can skip the grace period and deliver `race_state` without delay.

```json
{
  "type": "auth",
  "token": "user_api_token"
}
```

#### `no_auth`

Sent immediately after connecting when the user is not logged in. Signals the server to skip the auth grace period timeout (2s) and proceed to sending `race_state` right away. If neither `auth` nor `no_auth` is sent, the server waits the full grace period before proceeding.

```json
{
  "type": "no_auth"
}
```

#### `chat`

Send a chat message to a channel. Requires authentication. Rate-limited to 500 characters. Persisted to the database.

```json
{
  "type": "chat",
  "channel": "participants",
  "message": "glhf",
  "reply_to": null
}
```

| Field      | Type      | Description                                                                                                                                                              |
| ---------- | --------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| `channel`  | `string`  | `"participants"` or `"public"`                                                                                                                                           |
| `message`  | `string`  | Message text (max 500 characters)                                                                                                                                        |
| `reply_to` | `string?` | UUID of the message being answered, or `null`. A stale, cross-channel, or system-message reference silently drops the reply link; the message itself is still delivered. |

See [Chat System](#chat-system) for channel access rules. Sends that violate the matrix are silently dropped by the server.

#### `request_chat_history`

Ask the server to (re)send chat history for a channel. The frontend emits this when its locally-computed access transitions from locked to readable. The server revalidates against the [Chat System](#chat-system) matrix; on accept it replies with a `chat_history` message for the requested channel, otherwise the request is silently dropped.

```json
{
  "type": "request_chat_history",
  "channel": "public"
}
```

| Field     | Type     | Description                    |
| --------- | -------- | ------------------------------ |
| `channel` | `string` | `"participants"` or `"public"` |

For the `public` channel the server also refreshes the connection's cached participant status from the database before evaluating access, so a participant who finished mid-race no longer needs to reconnect to see the unlock.

#### `chat_reaction`

Toggle the sender's reaction on a chat message: adds it if absent, removes it if present. Requires authentication. Channel access follows the same rules as posting (see [Chat System](#chat-system)); violations and unknown `message_id`s are silently dropped. The server answers with a `chat_reaction_update` broadcast to every connection that can read the channel.

```json
{
  "type": "chat_reaction",
  "channel": "public",
  "message_id": "7c9c54d1-93f8-4f1b-9df5-8a4c4a1f0b1e",
  "emoji": "laugh"
}
```

| Field        | Type     | Description                                           |
| ------------ | -------- | ----------------------------------------------------- |
| `channel`    | `string` | `"participants"` or `"public"`                        |
| `message_id` | `string` | UUID of the message (from `chat_message.id`)          |
| `emoji`      | `string` | `"thumbs_up"`, `"thumbs_down"`, `"laugh"`, or `"cry"` |

### Server → Client

#### `race_state`

Sent immediately on connection (after optional auth). Full race state. Also re-sent on status transitions (SETUP → RUNNING, RUNNING → FINISHED), when seeds are released, when a run is abandoned, and when a run finishes on an open event qualifier, with recomputed DAG access. On the initial connection it is immediately followed by a unicast `leaderboard_update` so the client has the gap inputs (`leader_splits` + `layer_entry_igt`) that `race_state` omits; see [Gap Timing](#gap-timing).

```json
{
  "type": "race_state",
  "race": {
    "id": "uuid",
    "name": "Sunday Showdown",
    "status": "running",
    "started_at": "2026-02-19T14:00:00Z",
    "seeds_released_at": "2026-02-19T13:55:00Z",
    "race_ends_at": "2026-02-19T15:30:00Z"
  },
  "seed": {
    "seed_id": "uuid",
    "total_layers": 12,
    "graph_json": { "...": "..." },
    "total_nodes": 45,
    "total_paths": 3
  },
  "participants": [
    {
      "id": "uuid",
      "twitch_username": "player1",
      "twitch_display_name": "Player1",
      "current_zone": "m60_51_36_00",
      "current_layer": 8,
      "current_layer_tier": 3,
      "igt_ms": 123456,
      "death_count": 3,
      "status": "playing",
      "color_index": 0,
      "mod_connected": true,
      "zone_history": null
    }
  ]
}
```

`seed.graph_json` is `null` if the viewer lacks DAG access (see [DAG Access Rules](#dag-access-rules)). It never carries the seed's `relay` block (the relay flags and the loot of each boss, see `RELAY.md`, "Seeds"): no page reads it. For a viewer connected with a non-English `?locale=`, it comes translated: node display names, boss names (`randomized_bosses`, `boss_name`), a translated `display_type` beside each `type`, and exit and entrance texts. `total_nodes` and `total_paths` are always included. `event_ids`, `finish_event`, and `spawn_items` are **not** included for spectators (mod-only).

`zone_history` is always included (as a list, possibly empty) in `race_state` for every participant. It seeds the client's local history store, which is then kept in sync via `zone_history` snapshot messages. See [zone_history updates](#zone_history-updates).

Each participant carries `daily_points` (integer), the per-rank score behind the `+XX` indicator in the web leaderboard. It is set on a **finished daily**, with the Daily Seed score `round(100 * (n - r + 1) / n)` (only rank 1 reaches 100, floor of 1) for qualified participants, and on an **event qualifier**, while it is still running too: there only settled runs (finished or abandoned) score, with the points the event page shows, so a run in progress has none and the settled runs' points move as more runs settle. It is `null` for non-qualified participants and on any other race. It is computed server-side (single source: `event_service.leaderboard_points`). The high-frequency `player_update` and `leaderboard_update` messages do not carry it: the client keeps the value of the last `race_state`, and on an open event qualifier a finish that leaves the race running pushes a fresh `race_state` (an abandon always does).

#### `player_update`

Single player update. **Broadcast to all connections** (mods + spectators). Triggered by periodic `status_update` from mod, revisited nodes, or `zone_query` resolution. Includes `layer_entry_igt` and `layer_entry_igts` so mods can recompute gaps client-side (a mod replaces the runner's whole row, splits included). `zone_history` is always `null` in this message (see [zone_history updates](#zone_history-updates)).

```json
{
  "type": "player_update",
  "player": { ... }
}
```

#### `leaderboard_update`

Full leaderboard broadcast to all mods and spectators (on zone progress, ready, or finish events). Includes `leader_splits` for client-side gap computation (see [Gap Timing](#gap-timing)).

```json
{
  "type": "leaderboard_update",
  "participants": [...],
  "leader_splits": { "0": 0, "1": 30000 }
}
```

#### `race_status_change`

Race status changed. Broadcast to all mods and spectators. On the `setup` -> `running` transition the server also emits a [`race_info_update`](#race_info_update) (and a `race_state` push) so receivers can refresh deadlines.

```json
{
  "type": "race_status_change",
  "status": "finished"
}
```

#### `race_info_update`

Same payload as the [mod variant](#race_info_update). Broadcast to spectators when a race-level field changes via `PATCH /races`, when the race starts, or when a finish moves a playoff race's in-game cutoff. Spectators also receive the same data through `race_state` on transitions that already trigger a full state push (start, finish, seed release), so this message is mostly relevant for in-place edits while the race is live.

#### `spectator_count`

Broadcast to all spectators when spectator count changes (connect/disconnect).

```json
{
  "type": "spectator_count",
  "count": 5
}
```

#### `zone_history`

Full `zone_history` snapshot for a single participant. Broadcast to spectators only (mods don't consume `zone_history`). Emitted whenever the server's view of a participant's `zone_history` changes: new entry appended (spawn, fog gate, zone_query backtrack), existing entry's `deaths` count updated via death attribution, or a boss kill stamped as `boss_kill_igt_ms` on an existing entry, or a relay take recorded (`relay_takes` on the restart zone's entry).

```json
{
  "type": "zone_history",
  "participant_id": "uuid",
  "history": [
    { "node_id": "start_node", "igt_ms": 0, "type": "spawn" },
    { "node_id": "m60_51_36_00", "igt_ms": 123456, "type": "fog", "deaths": 2 }
  ]
}
```

| Field            | Type     | Description                                                                      |
| ---------------- | -------- | -------------------------------------------------------------------------------- |
| `participant_id` | `string` | Participant UUID (or training session UUID)                                      |
| `history`        | `array`  | Full current `zone_history` for this participant (same shape as in `race_state`) |

Clients replace their local `zone_history[participant_id]` with the payload. Sending the full list is self-healing: a client that missed an earlier message still ends up with the correct state on the next emission (no per-entry upsert or sequence tracking needed).

#### `debug_flags_detected`

A participant's game debug flags (cheat detection). Sent only to spectator connections whose race role is `organizer` or `admin`, when the server records flags it had not seen before for that participant.

```json
{
  "type": "debug_flags_detected",
  "participant_id": "uuid",
  "debug_flags": {
    "one_shot": {
      "igt_ms": 83000,
      "node_id": "node_a",
      "detected_at": "2026-10-01T20:14:05+00:00"
    }
  }
}
```

Clients replace their copy of the participant's map with the payload. The initial state comes from `GET /api/races/{id}` (`participants[].debug_flags`, organizer and admins only).

#### `daily_streak_update`

Unicast to a single user on a daily race when their daily streak state changes. Emitted on the qualification crossing (the participant's `zone_history` length just reached 2) and on the explicit-abandon trigger (the player gave up on the current daily without having qualified, so the close-day branch fired immediately). Routed to **every** connection of `user_id` on the race room: their mod connection plus all open spectator tabs. Never broadcast to other spectators; never sent on non-daily races.

```json
{
  "type": "daily_streak_update",
  "current": 7,
  "best": 42,
  "freeze_count": 1,
  "freeze_consumed_for": null
}
```

| Field                 | Type           | Description                                                                                                                                                          |
| --------------------- | -------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `current`             | `int`          | Current consecutive-daily streak length after the update                                                                                                             |
| `best`                | `int`          | Best streak length ever achieved by this user                                                                                                                        |
| `freeze_count`        | `int`          | Number of freeze tokens available to protect a future missed day                                                                                                     |
| `freeze_consumed_for` | `date \| null` | The `daily_date` (YYYY-MM-DD) whose `freeze_protected` flag just flipped to true, when this message reports a freeze consumption. `null` on qualification crossings. |

The message is fire-and-forget: it is not retried, and the canonical state is always re-fetched from REST on the next page load. The mod ignores it (streak state is web-only); the field appears in the catalog because the dispatcher writes to every connection of the user, including the mod.

#### `chat_message`

A chat message broadcast to the connections that have read access to the channel (see [Chat System](#chat-system)). Sent when a user posts in a channel, or when the server generates a system notification (e.g., player finished or abandoned).

```json
{
  "type": "chat_message",
  "id": "7c9c54d1-93f8-4f1b-9df5-8a4c4a1f0b1e",
  "channel": "public",
  "username": "player1",
  "display_name": "Player1",
  "avatar_url": "https://...",
  "role": "participant",
  "dominant_trait": "rusher",
  "equipped_badge_id": null,
  "equipped_name_template_id": null,
  "message": "gg",
  "timestamp": "2026-02-19T14:30:00Z",
  "reply_to": null,
  "reactions": []
}
```

| Field                       | Type      | Description                                                                                                                                                                                                                                                              |
| --------------------------- | --------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| `id`                        | `string?` | DB UUID of the persisted message. `null` only for non-persisted system broadcasts.                                                                                                                                                                                       |
| `channel`                   | `string`  | `"participants"` or `"public"`                                                                                                                                                                                                                                           |
| `username`                  | `string`  | Twitch username (empty string for system messages)                                                                                                                                                                                                                       |
| `display_name`              | `string?` | Twitch display name (`null` for system messages)                                                                                                                                                                                                                         |
| `avatar_url`                | `string?` | Twitch avatar URL (`null` for system messages)                                                                                                                                                                                                                           |
| `role`                      | `string`  | `"organizer"`, `"admin"`, `"caster"`, `"participant"`, `"spectator"`, or `"system"`                                                                                                                                                                                      |
| `dominant_trait`            | `string?` | Player's dominant trait (e.g., `"rusher"`, `"explorer"`), `null` if none                                                                                                                                                                                                 |
| `equipped_badge_id`         | `string?` | Logical id of the badge the user has equipped, `null` when none                                                                                                                                                                                                          |
| `equipped_name_template_id` | `string?` | Logical id of the sender's equipped name template, `null` or `"default"` for the default style                                                                                                                                                                           |
| `message`                   | `string`  | Message text                                                                                                                                                                                                                                                             |
| `timestamp`                 | `string`  | ISO 8601 timestamp                                                                                                                                                                                                                                                       |
| `reply_to`                  | `object?` | Context of the message being answered: `{id, username, display_name, snippet}`. The snippet is the first 120 characters of the original, denormalized so replies render even when the original is older than the history window. `null` when the message is not a reply. |
| `reactions`                 | `list`    | Aggregated reactions, `[{emoji, usernames}]`, in fixed emoji order. Populated in `chat_history`; live broadcasts start empty. Counts derive from `usernames` length.                                                                                                     |

**System messages** (`role: "system"`): Notifications generated by the server for lifecycle events (race start/finish, player finish/abandon, seed reroll/release, join/leave, etc.). They are persisted to the database and replayed in `chat_history` on reconnect. Some events broadcast only to the public channel (e.g. player finish/abandon), others to both channels (race start/finish). The frontend treats them as ambient context: they are excluded from the chat sidebar's unread badge so only real user messages raise a notification.

#### `chat_history`

Sent on connection for each accessible channel. Contains the most recent persisted messages for that channel (up to 100), oldest first. Also sent in response to a [`request_chat_history`](#request_chat_history) message when a viewer's local access for that channel has just unlocked.

```json
{
  "type": "chat_history",
  "channel": "public",
  "messages": [
    {
      "type": "chat_message",
      "channel": "public",
      "username": "player1",
      "...": "..."
    }
  ]
}
```

| Field      | Type     | Description                     |
| ---------- | -------- | ------------------------------- |
| `channel`  | `string` | `"participants"` or `"public"`  |
| `messages` | `list`   | Array of `chat_message` objects |

#### `chat_reaction_update`

Full aggregated reaction state of one message, broadcast after a `chat_reaction` toggle to every connection with read access to the channel (same filter as `chat_message`). Reactions are not chat messages: the frontend applies them to the referenced message and they never raise the unread badge.

```json
{
  "type": "chat_reaction_update",
  "channel": "public",
  "message_id": "7c9c54d1-93f8-4f1b-9df5-8a4c4a1f0b1e",
  "reactions": [{ "emoji": "laugh", "usernames": ["alice", "bob"] }]
}
```

| Field        | Type     | Description                                    |
| ------------ | -------- | ---------------------------------------------- |
| `channel`    | `string` | `"participants"` or `"public"`                 |
| `message_id` | `string` | UUID of the reacted message                    |
| `reactions`  | `list`   | `[{emoji, usernames}]`, empty when none remain |

#### `ping`

Heartbeat ping. Sent every 30 seconds.

```json
{
  "type": "ping"
}
```

---

## Chat System

Chat operates on the spectator WebSocket (`/ws/race/{race_id}`). Two channels with different access rules. The server is authoritative for every send, history load, and broadcast; the frontend mirrors these rules locally to drive the UI but cannot grant access the server denies.

### Participants channel

Readable and writable by authenticated viewers with a race role: participant, organizer, admin, or caster. Anonymous viewers and authenticated viewers without a race role never receive history or broadcasts on this channel.

### Public channel

Readability follows the matrix below. Race role (organizer, admin, caster) does NOT unlock public chat by itself: privileged users follow the same rules as authenticated spectators. Writability adds two requirements on top of readability: the viewer must be authenticated and must not be an active participant. Reacting to a message follows the write rules of its channel.

| Race state                  | Viewer                         | Public chat |
| --------------------------- | ------------------------------ | ----------- |
| `SETUP`                     | anyone                         | locked      |
| `RUNNING`, late-join open   | active participant             | locked      |
| `RUNNING`, late-join open   | finished/abandoned participant | yes         |
| `RUNNING`, late-join open   | spectator (incl. priv. role)   | locked      |
| `RUNNING`, late-join closed | active participant             | locked      |
| `RUNNING`, late-join closed | finished/abandoned participant | yes         |
| `RUNNING`, late-join closed | spectator (incl. priv. role)   | yes         |
| `FINISHED`                  | anyone                         | yes         |

When a participant finishes or abandons mid-race the server flips the connection's cached status so subsequent broadcasts pass the filter. Past public messages are pulled by the client via [`request_chat_history`](#request_chat_history) once it detects the local transition. Late-join window unlocks for a connected spectator are also driven by the client: it ticks its own clock against the deadline and sends `request_chat_history` when the window closes.

### System Messages

The server broadcasts system notifications for the following events:

| Event                       | Channels              | Message                                                      |
| --------------------------- | --------------------- | ------------------------------------------------------------ |
| Race starts                 | participants + public | `"The race has started."`                                    |
| Race finishes               | public                | `"The race has finished."`                                   |
| Player joins                | participants          | `"{display_name} has joined the race"`                       |
| Player leaves               | participants          | `"{display_name} has left the race"`                         |
| Player removed by organizer | participants          | `"{display_name} has been removed from the race"`            |
| Player finishes             | public                | `"{display_name} has finished the race!"`                    |
| Player abandons             | public                | `"{display_name} has abandoned the race."`                   |
| Player inactive (abandoned) | public                | `"{display_name} has abandoned the race due to inactivity."` |

For daily seed races (`Race.daily_date` set), the wording is adjusted so the chat reads naturally for an asynchronous individual format. Events that cannot fire on a daily (start, leave, removed) or that are suppressed on a daily (inactivity-abandon, see `inactivity_monitor.py`) keep no daily variant.

| Event           | Channels     | Message                                      |
| --------------- | ------------ | -------------------------------------------- |
| Daily finishes  | public       | `"The daily seed is over."`                  |
| Player joins    | participants | `"{display_name} started the daily seed"`    |
| Player finishes | public       | `"{display_name} finished the daily seed!"`  |
| Player abandons | public       | `"{display_name} abandoned the daily seed."` |

System messages use `role: "system"` with empty `username`, `null` `display_name` and `avatar_url`.

The "Channels" column lists the channel a message is persisted to. Live delivery on `public` still goes through the per-connection access filter: viewers for whom the public channel is locked at broadcast time will only see the message after their access unlocks and they pull `chat_history`. This is why "Race starts" lands on `public` even though no public viewer is unlocked at that moment.

### Persistence

Both user-sent and system messages are persisted to the database (indexed by `race_id`, `channel`, `created_at`) and replayed as `chat_history` on connection or in response to a `request_chat_history`.

---

## Training Mode

Solo practice mode. Uses the same protocol messages as competitive races but with simplified single-player behavior.

### REST API

| Method | Endpoint                         | Auth             | Description                                                                            |
| ------ | -------------------------------- | ---------------- | -------------------------------------------------------------------------------------- |
| POST   | `/api/training`                  | Bearer           | Create training session (`{ pool_name }`)                                              |
| GET    | `/api/training`                  | Bearer           | List user's training sessions                                                          |
| GET    | `/api/training/{id}`             | -                | Training session detail (public read-only)                                             |
| POST   | `/api/training/{id}/abandon`     | Bearer           | Abandon session (ACTIVE → ABANDONED)                                                   |
| POST   | `/api/training/{id}/reset`       | Bearer           | Restart an ACTIVE Set Seed run on the same pack (owner; see `SPEEDRUN.md`)             |
| GET    | `/api/training/{id}/pack-ticket` | Bearer           | Mint a short-lived download ticket for the training pack (same gating as the download) |
| GET    | `/api/training/{id}/pack`        | Bearer or ticket | Download training seed pack (ZIP with `training = true`)                               |

### Training Session Status

`active` → `finished` | `abandoned`

### WebSocket: Training Mod

**Endpoint:** `WS /ws/training/{session_id}`

Same protocol as `/ws/mod/{race_id}` with differences:

- **Auth**: Uses `mod_token` from the training session (not a race participant token). A ranked session (Speedrun or Set Seed mode) refuses a mod below protocol 1.9 (see [Protocol Version](#protocol-version))
- **Run name**: `auth_ok`'s `race.name` is the pool's display name, followed for a ranked session by its kind as the Speedrun boards name it: "Standard - Random Seed" in Speedrun mode, "Standard - Set Seed" in Set Seed mode; a practice session gets the pool's name alone. The training spectator's `race_state` carries the same name
- **No `ready` phase**: Race starts immediately after `auth_ok`
- **`race_start` sent immediately**: No waiting for other players
- **Single player**: Only one mod connection per session
- **Finish detection**: `finish_event` flag triggers session completion (ACTIVE → FINISHED). In a ranked session it counts only when the zone history contains the seed's final boss node (`reached_final_zone`); otherwise the flag is acked and dropped, and the session stays ACTIVE

Client → Server messages: `auth`, `status_update`, `event_flag`, `zone_query`, `pong` (same format as mod WS).

Server → Client messages: `auth_ok`, `auth_error`, `error`, `race_start`, `zone_update`, `leaderboard_update`, `race_status_change`, `ping`, `death_counts` (same format as mod WS). In training, `death_counts` counts the runner's own deaths in the session, sent on each attributed death and on reconnect.

### WebSocket: Training Spectator

**Endpoint:** `WS /ws/training/{session_id}/spectate`

Live web UI updates during training. Accepts both authenticated and anonymous spectators.

- **Auth handshake required**: An `auth` message must be sent within 5 seconds (connection closed with code 4001 otherwise), but the `token` field is optional (omit it for anonymous access)
- **`race_state`**: Sent on connect with full graph (always included for training), seed info, and participant state (including full `zone_history`)
- **`leaderboard_update`**: Single-participant update on status/zone changes (with `zone_history` omitted)
- **`zone_history`**: Full zone_history snapshots for the session (same shape as the race spectator endpoint)
- **`race_status_change`**: Sent when session finishes or is abandoned
- **`ping`**: Heartbeat every 30 seconds

---

## Data Types

### Race Status

`setup` → `running` → `finished`

### Participant Status

`registered` → `ready` → `playing` → `finished` | `abandoned` | `disqualified`

`disqualified` is set by the race organizer or an admin at any point of a running or finished race. It is terminal and ranked last; the runner gets no result, points or rewards from the race.

### ParticipantInfo

Shared schema across all WebSocket messages:

| Field                       | Type             | Description                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                     |
| --------------------------- | ---------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `id`                        | `string`         | Participant UUID                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                |
| `twitch_username`           | `string`         | Twitch login name                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                               |
| `twitch_display_name`       | `string?`        | Twitch display name                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                             |
| `status`                    | `string`         | Participant status (see above)                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                  |
| `current_zone`              | `string?`        | Current DAG node ID (e.g. `m60_51_36_00`)                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                       |
| `current_layer`             | `int`            | Current layer in the DAG (0 = start)                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                            |
| `current_layer_tier`        | `int?`           | Tier of the current node (computed from graph)                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                  |
| `igt_ms`                    | `int`            | In-game time in milliseconds                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                    |
| `death_count`               | `int`            | Total deaths                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                    |
| `color_index`               | `int`            | Player color assignment (0-indexed)                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                             |
| `mod_connected`             | `bool`           | Whether the mod client is currently connected                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                   |
| `zone_history`              | `list?`          | Zone visit history: included in `race_state` bootstrap, `null` in `leaderboard_update`/`player_update` broadcasts (see [zone_history updates](#zone_history-updates))                                                                                                                                                                                                                                                                                                                                                                                                                           |
| `gap_ms`                    | `int?`           | Gap to the leader in milliseconds (see below)                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                   |
| `layer_entry_igt`           | `int?`           | Player's IGT when entering their current layer                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                  |
| `layer_entry_igts`          | `dict<int,int>?` | Player's first-arrival IGT on each layer reached (keys serialized as strings; the finish recorded as layer `total_layers`), sent with `layer_entry_igt` (except on async-race `player_update`s, which reach spectators only); also sent on `auth_ok`, for the local runner only (a solo session's runner from its zone history, the finish counting once finished; the other participants of a race get none there, as an async race's later leaderboards are projected). A projected ghost's splits stop at the viewer's IGT and never hold the finish, its final `igt_ms` standing in for it. |
| `equipped_badge_id`         | `string?`        | Logical id of the badge the user has equipped (web resolves the icon via `GET /api/rewards/catalog`). `null` when no badge is equipped.                                                                                                                                                                                                                                                                                                                                                                                                                                                         |
| `equipped_name_template_id` | `string?`        | Logical id of the active name template (web resolves `background_css` via the catalog). `null` or `"default"` means no override; render with the default style.                                                                                                                                                                                                                                                                                                                                                                                                                                 |
| `name_template`             | `object?`        | Pre-resolved render payload for the mod overlay: `{ color?: "#RRGGBB", gradient?: ["#RRGGBB","#RRGGBB"] }`. `null` for default users; backgrounds are not transmitted (web-only).                                                                                                                                                                                                                                                                                                                                                                                                               |

`zone_history` entries: `{ "node_id": "m60_51_36_00", "igt_ms": 123456, "deaths"?: 3, "type"?: "spawn"|"fog"|"backtrack", "message_id"?: 17, "weapons"?: [int|null, int|null], "boss_kill_igt_ms"?: 456789, "runner_id"?: "<participant id>", "relay_takes"?: [{ "runner_id": str, "igt_ms": int }] }`. A node may appear multiple times if the player backtracks; each visit is a separate entry with its own `igt_ms` and optional `deaths` count. The `type` field indicates entry source: `"spawn"` (initial placement on first status_update), `"fog"` (fog gate traversal via event_flag), or `"backtrack"` (zone_query detection from death/teleport/quit-out). `message_id` is optional and only present on newer `"fog"` entries; it is used server-side to make replayed `event_flag` messages idempotent after reconnect. `weapons` is a list of per-zone combo counters, `[{ "ids": [int, ...], "ticks": int }, ...]`: each `status_update` that observed a tracked weapon bumps its combo's `ticks` (one id when a single hand is tracked, two in mod-reported order). Filtered to the tracked melee/ranged set; absent on entries pre-dating the feature or when the mod didn't report a value (entries from before the counters may carry the old `[left, right]` pair shape). `boss_kill_igt_ms` is optional: the IGT of the boss kill, stamped on the most recent visit of the boss's node (the first kill is kept); a kill never appends an entry. `runner_id` and `relay_takes` are relay-only keys written by the server on a team's entries: the holder when the entry was written, and the acknowledged takes that restarted that node (see "Relay rows"). Entries without `type` are treated as `"fog"` for backward compatibility.

`name_template` example:

```json
{
  "name_template": { "color": null, "gradient": ["#FFFFFF", "#FFD700"] }
}
```

The mod parses the hex strings to RGBA on receipt and caches the resolved colors per participant; the per-frame leaderboard render reads from that cache. The `default` template is intentionally serialized as `null` (rather than a solid white payload) so the mod and web fall back to the surrounding status color, preserving the functional readability of the leaderboard.

#### Relay rows

On a relay race `race_state`, `leaderboard_update` and `player_update` carry one `ParticipantInfo` per team instead of one per runner (`auth_ok.participants` too). The row is participant-shaped: `id` is the team id, `twitch_display_name` the team name, `twitch_username` is `team-<first 8 characters of the id>`, the progress fields (`status`, zone, layer, `igt_ms`, `death_count`, `zone_history`, `layer_entry_igts`) come from the team (in setup, `status` reads `ready` once the team's first runner is ready, `registered` before, while `RelayInfo.team_status` stays `registered` until the start), `color_index` is the team's, `mod_connected` is whether the holder's mod is connected, `is_live` and `stream_url` are the holder's, and there is no badge and no name template. Teams rank exactly like runners (`sort_leaderboard`). Four optional fields ride every message that carries the row, and are `null` on every other race:

| Field             | Type            | Description                                                                                                        |
| ----------------- | --------------- | ------------------------------------------------------------------------------------------------------------------ |
| `relay_holder`    | `string?`       | Display name of the member holding the baton; in setup, of the team's first runner; null while the baton is free   |
| `relay_holder_id` | `string?`       | The holder's participant id (tells the holder from the waiting members); null while the baton is free and in setup |
| `relay_cap`       | `int?`          | The team's current cap in zones per runner (it moves when a member's save is validated or a member goes out)       |
| `relay_members`   | `RelayMember[]` | The members: `{ participant_id, name, zones, status, online, ready, validated, is_live, stream_url }` (see below)  |

`RelayMember.status` is any participant status value (`registered` in setup, and during the race for a member who has not shown up yet; `finished` or `disqualified` at the end). `online` is whether the member's mod is connected; `ready` is the member's last `relay_ready` and is `false` when offline. Entries of a team's `zone_history` carry a `runner_id` (the participant id of the holder when the entry was written) once the progress handlers write them. An entry may also carry `relay_takes: [{ "runner_id": str, "igt_ms": int }, ...]`, in take order: each acknowledged take that restarted that zone (the receiver and the team IGT at the flip). The take record lands first, on the giver's entry; the receiver's re-entry of the same node, which usually follows, is an entry of its own (stamped with the receiver, not always present), so `relay_takes` is the reliable trace of a swap. `is_live` and `stream_url` are the member's own Twitch live state (the row's own `is_live` follows the holder); the mod ignores them. Of these fields the mod reads `relay_holder` only (the holders' column of its leaderboard).

**Note:** The mod's Rust `ParticipantInfo` struct only declares a subset of these fields (`id`, `twitch_username`, `twitch_display_name`, `status`, `current_zone`, `current_layer`, `current_layer_tier`, `igt_ms`, `death_count`, `gap_ms`, `layer_entry_igt`, `layer_entry_igts`, `name_template`, and `relay_holder` of the relay rows). Extra fields like `color_index`, `mod_connected`, `zone_history`, `equipped_badge_id`, and `equipped_name_template_id` are present on the wire but silently ignored by serde.

### RaceInfo

Included in `auth_ok`, `race_state`, and `race_info_update` messages. The full payload is rebroadcast on change rather than diffed, so receivers replace their cached copy wholesale.

| Field                        | Type      | Description                                                                                                     |
| ---------------------------- | --------- | --------------------------------------------------------------------------------------------------------------- |
| `id`                         | `string`  | Race UUID                                                                                                       |
| `name`                       | `string`  | Race name                                                                                                       |
| `status`                     | `string`  | Race status (see above)                                                                                         |
| `started_at`                 | `string?` | ISO 8601 timestamp of effective gameplay start (server sets it to `now + countdown_seconds` at race launch)     |
| `seeds_released_at`          | `string?` | ISO 8601 timestamp when seeds were released                                                                     |
| `race_ends_at`               | `string?` | ISO 8601 timestamp when the race ends (late-join and time limit cutoff)                                         |
| `igt_cutoff_ms`              | `int?`    | In-game time (ms) a run must finish by; past it the server eliminates a playing runner. Null when none          |
| `deathless`                  | `bool`    | Deathless race: first in-race death abandons the participant (server-side); default false                       |
| `ranked`                     | `bool`    | Speedrun or Set Seed run (race or solo session); a solo session reads debug flags only when true. Default false |
| `race_items`                 | `bool`    | The race has items on (needs protocol 1.18 at auth); default false; the mod reads it to gate items              |
| `relay_team_size`            | `int?`    | Relay race: runners per team (2 to 6); null on every other race; the web reads it                               |
| `relay_runners_create_teams` | `bool`    | Relay race: whether runners may start a team of their own when they join; default true; the web reads it        |
| `seed_id`                    | `string?` | Current seed UUID; lets the mod detect a stale loaded seed pack (e.g. after a reroll)                           |

**Note:** The mod reads `id`, `name`, `status`, `igt_cutoff_ms` and `race_ends_at` (countdown warning when less than 30 minutes remain: in-game time down to the cutoff while the local runner plays, otherwise wall-clock time down to `race_ends_at`), `deathless` (overlay tag and local death banner), `ranked` (a solo session reads debug flags only when true), `race_items` (use flag reads, inventory reports, the SpEffect and params prewarm; see `RACE_ITEMS.md`), and `seed_id` (compared against the configured pack to raise the "SEED OUTDATED" banner). `started_at` and `seeds_released_at` are present on the wire but unused by the mod; the race fields it reads outside this table (`quit_out_penalty_ms`, `attempt_id`) are described in the [`auth_ok`](#auth_ok) note.

### SeedInfo

Included in `auth_ok` (mod) and `race_state` (spectator):

| Field                | Type      | Mod | Spectator | Description                                                                                                                                                                                                                                                                                                                      |
| -------------------- | --------- | --- | --------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `seed_id`            | `string?` | yes | yes       | Seed UUID                                                                                                                                                                                                                                                                                                                        |
| `total_layers`       | `int`     | yes | yes       | Number of layers in the DAG                                                                                                                                                                                                                                                                                                      |
| `graph_json`         | `object?` | no  | yes\*     | Full graph for DAG visualization (\* see DAG rules)                                                                                                                                                                                                                                                                              |
| `total_nodes`        | `int?`    | no  | yes       | Total number of nodes in the DAG                                                                                                                                                                                                                                                                                                 |
| `total_paths`        | `int?`    | no  | yes       | Total number of paths in the DAG                                                                                                                                                                                                                                                                                                 |
| `event_ids`          | `int[]`   | yes | no        | Event flag IDs to monitor                                                                                                                                                                                                                                                                                                        |
| `finish_event`       | `int?`    | yes | no        | Final boss kill flag ID                                                                                                                                                                                                                                                                                                          |
| `spawn_items`        | `list`    | yes | no        | Items for runtime spawning                                                                                                                                                                                                                                                                                                       |
| `items_spawned_flag` | `int?`    | yes | no        | Event flag ID for runtime item spawn prevention                                                                                                                                                                                                                                                                                  |
| `death_flags`        | `object`  | yes | no        | Death marker flags per cluster `{node_id: [low, med, high]}`                                                                                                                                                                                                                                                                     |
| `phantom_skins`      | `object`  | yes | no        | Per-seed skin catalog `{name: {speffects: int[]}}`, resolves `auth_ok.phantom_skin` to SpEffect ids                                                                                                                                                                                                                              |
| `flag_layers`        | `object`  | yes | no        | Layer of every fog flag `{flag_id: layer}` (the finish flag excluded), for LiveSplit segments                                                                                                                                                                                                                                    |
| `seed_number`        | `string?` | yes | no        | The seed's number (LiveSplit `SpeedFog seed`)                                                                                                                                                                                                                                                                                    |
| `category`           | `string?` | yes | no        | The seed's speedrun category key, e.g. `standard` or `standard@12` (LiveSplit `SpeedFog category`)                                                                                                                                                                                                                               |
| `boss_flags`         | `int[]`   | yes | no        | Sorted defeat flag of every boss node except the final boss; empty for spectators                                                                                                                                                                                                                                                |
| `race_item_catalog`  | `object`  | yes | no        | `{goods: {goods_key: {goods_id, use_flag, remove_flag, icon_id}}, items: {item_key: {name, icon, icon_id, goods}}}`; `{}` unless the race has items on (an older mod reads it as no catalog; the Shield goods' `use_flag` is null; an item's `name` and `icon` label the held row, its `icon_id` is written into its goods' row) |

### Leaderboard Sorting

Participants in `leaderboard_update` are pre-sorted by priority:

1. **Finished**: by `igt_ms` ascending (fastest first)
2. **Playing**: by `current_layer` descending (furthest first), then layer entry IGT ascending
3. **Ready**: join order
4. **Registered**: join order
5. **Abandoned**: like Playing, by `current_layer` descending, then layer entry IGT ascending (the first arrival on the deepest layer, whatever the branch), so playing on before abandoning never costs a place
6. **Disqualified**: join order

Both the in-game mod and the web frontend render participants in this server-provided order; neither re-sorts. The server is the single source of ranking truth, which keeps the two displays consistent and avoids the tie-break flicker a client-side re-sort on the ever-changing total `igt_ms` would cause for near-tied playing rows.

### zone_history updates

`zone_history` can grow to ~50 KB per participant (up to 1000 entries × ~50 bytes), which made full-state rebroadcast in every `leaderboard_update` / `player_update` a dominant bandwidth cost. The protocol carves `zone_history` out into its own dedicated snapshot message instead:

- **Bootstrap**: `race_state` (spectator) carries the full `zone_history` for every participant. Sent on initial connection, on race status transitions, on seed release, and on participant add/remove. Clients copy this into a local `zoneHistoryByParticipant` store.
- **Broadcasts**: `leaderboard_update` and `player_update` always carry `zone_history: null`. When a client receives one, it must preserve the locally-held `zone_history` rather than overwriting it with `null`.
- **Snapshots**: each server-side change to a participant's `zone_history` (append, death-attribution update or boss kill) emits a `zone_history` message carrying the full current list. The client replaces its local copy. Because the payload is the full list each time, a client that missed an earlier message self-heals on the next emission.

Emission sites (server-side):

| Trigger                                              | Change                                                              |
| ---------------------------------------------------- | ------------------------------------------------------------------- |
| First `status_update` (READY → PLAYING, spawn node)  | Appends `{type: "spawn", igt_ms: 0, …}`                             |
| `status_update` with `delta > 0` (death attribution) | Bumps `deaths` on the most recent entry at `current_zone`           |
| `event_flag` (fog gate traversal)                    | Appends `{type: "fog", …}` (first visit and revisit alike)          |
| `zone_query` (backtrack via death/teleport/quit-out) | Appends `{type: "backtrack", …}` when resolved node differs         |
| `event_flag` (boss defeat flag, new kill)            | Sets `boss_kill_igt_ms` on the most recent entry of the boss's node |

Mods never receive `zone_history` snapshots (they don't consume `zone_history`). The training spectator endpoint (`/ws/training/{id}/spectate`) uses the same pattern with the training session UUID as `participant_id`.

**No-ops**: mod reconnects don't emit any `zone_history` event (the state is unchanged, the reconnecting mod gets a unicast `zone_update` and, outside event races, `death_counts`). Race/training finish also does not emit a snapshot: instead the server re-broadcasts a fresh `race_state` with the full `zone_history`.

**Rollout caveat**: old clients running against a new backend see `null` `zone_history` in high-frequency broadcasts and ignore unknown `zone_history` messages. Their local DAG view freezes at pre-deploy state, while the rest of the UI (IGT, deaths, layer, gaps) keeps updating. A page reload restores full behavior. Backend and frontend must ship together.

### Gap Timing

Gap timing uses a LiveSplit-style formula. The server computes `gap_ms` and sends `leader_splits` + `layer_entry_igt` (plus each runner's `layer_entry_igts`, for the mod's centered layout and the cast duel scene); the web frontend ignores the `gap_ms` snapshot, and the mod does for runners still racing, both recomputing the gap client-side from those inputs (the mod at frame rate, the web on each store update). The server `gap_ms` field is retained on the wire for contract compatibility.

#### Server-side (`gap_ms`)

Computed during `broadcast_leaderboard` for web spectators:

- **Leader:** `null`
- **Playing (within budget):** `player_layer_entry_igt - leader_splits[current_layer]`, fixed entry delta while the player's IGT is within the leader's time budget on the layer
- **Playing (exceeded budget):** `igt_ms - leader_splits[current_layer + 1]`, gap grows once the player exceeds the leader's exit IGT for that layer
- **Playing (leader on same layer):** entry delta only (no exit split available)
- **Finished:** `igt_ms - leader_igt_ms`, direct time delta
- **Abandoned:** `player_layer_entry_igt - leader_splits[current_layer]`, the entry delta only: a DNF ranks on its arrival on its deepest layer, so the time it spent there before abandoning never adds an overshoot (`null` when the leader has no split for that layer, or on the start layer, which everyone enters at 0)
- **Ready / Registered / Disqualified:** `null`

#### Client-side (mod and web)

The mod ignores `gap_ms` for runners still racing and recomputes their gaps locally each frame using `leader_splits` + `layer_entry_igt`; a finished row, and every row once the race is over, shows the server's `gap_ms` (see the client-side section of `docs/EVENT_FLAG_TRACKING.md`). For the local player, while they play, the mod substitutes the real-time local IGT (read from game memory) instead of the server's snapshot `igt_ms`. For other players, the mod uses their server-provided `igt_ms` directly; gaps step in discrete increments aligned with the server's `player_update` cadence (~1s). A DNF row shows no gap in the mod, during the race or after it: out of the race, its arrival on its deepest layer would read, next to runners still racing, often layers deeper, as a pace it no longer has. The server's `gap_ms` and the web keep it, to explain the DNF order.

The mod's centered leaderboard layout (`[overlay] leaderboard_mode = "centered"`, the default; the leaderboard hotkey cycles it with the top 10 layout and a hidden board) measures every gap between the local player and the row's runner instead, with the same formula: the one of the pair ranked ahead stands in for the leader, its `layer_entry_igts` for `leader_splits`. A runner ahead reads negative (the local player's gap to them), a runner behind positive (theirs to the local player), and the leader's row the local player's leader-relative gap. Comparing each pair on its own splits keeps the arrival delay between two runners of the same layer, which the difference of their leader gaps loses once both have overrun the leader's time there (both then read `igt_ms - leader_splits[current_layer + 1]`). A value contradicting the ranking keeps its sign, as against the leader: the IGT leaves out load fades (see `docs/IGT_TIMING.md`), so over a live race the runners' IGTs drift apart, and a runner on a shallower layer that reached it first can be ahead on the IGT the race is decided on until its IGT passes the one at which the deeper runner left that layer (an async race's ghost short of the viewer's IGT, started later or stopped, can read the same way, see the "In-mod replay leaderboard" section of `docs/DAILY_SEED.md`). A runner ahead then reads positive, a runner behind negative. The local player's IGT is the live one while they play, the server's otherwise. The local row shows no gap, and the board keeps leader-relative gaps when the local player has no gap of their own (DNF or disqualified) or no `layer_entry_igts` (a pre-1.7 server). The top 10 layout and the web show leader-relative gaps, except the cast duel scene, whose head-to-head gap follows the same pairwise rule (`computeGapBetween` in `web/src/lib/gap.ts`, see `docs/CAST_OVERLAYS.md`).

The web frontend recomputes the same gap in `web/src/lib/gap.ts` (a direct port of the server formula, which the mod shares except for a DNF's gap), driven by the race store from the retained `leader_splits` + each participant's `layer_entry_igt` + live `igt_ms`. It has no local-memory IGT, so it uses the server snapshot `igt_ms` for every player including the viewer; gaps refresh on each `leaderboard_update` / `player_update` tick.

`race_state` carries no `leader_splits` / `layer_entry_igt` / `layer_entry_igts`, so the spectator endpoint unicasts a `leaderboard_update` immediately after the initial `race_state` (`send_leaderboard_state`); a freshly connected web client therefore has the gap inputs at once instead of waiting for the next layer-crossing broadcast. This mirrors the mod, whose own connection triggers a room-wide leaderboard broadcast. Because `leader_splits` is rebuilt from the leader's `zone_history`, it is also populated for finished races, so the leaderboard shows each finisher's delta to the winner. When every runner is out (none finished, playing or waiting to start), the first DNF leads, so the other DNFs' gaps show what orders them. Only a pre-race leaderboard (no leader yet) has no gap.

#### Color coding

- **Negative gap** (ahead of the leader's pace, or of the local player's in the mod's centered layout): green (`-M:SS`)
- **Positive gap** (behind the leader's pace, or the local player's in the mod's centered layout): soft red (`+M:SS`)
- **Zero gap**: default text color

The web leaderboard page (`Leaderboard.svelte`) diverges: it formats the gap with `formatGapCompact` (degressive precision: `+M:SS` under 10 min, `+Mm` under 1 h, `+HhMM` from 1 h) and draws a positive gap in gold (`--color-gold`), keeping red for the death count alone and distinguishing the gap from the grey IGT of in-progress runs. Negative gaps stay green. The in-game mod and the OBS overlay keep the verbatim `formatGap` (`+H:MM:SS`) and the colors above.

#### Leader splits

`build_leader_splits(zone_history, graph_json)` walks the leader's `zone_history` and builds `{layer: first_igt_at_layer}`. Skips entries whose `node_id` is not in the graph. Deduplicates by taking the first IGT at each layer. Sent as `leader_splits` in `leaderboard_update`.

`broadcast_player_update()` omits `gap_ms` (computing it requires the full sorted participant list) but includes `layer_entry_igt` and `layer_entry_igts` so mods can compute gaps client-side.

### DAG Access Rules

The `graph_json` field in spectator `seed` is conditionally included based on race status and user role:

| Race Status | Rule                                                             |
| ----------- | ---------------------------------------------------------------- |
| `finished`  | Always visible (race is over)                                    |
| `running`   | Always visible (progressive reveal via zone_history)             |
| `setup`     | Visible only to participants and the organizer; hidden otherwise |

Anonymous (unauthenticated) spectators: visible during `running` and `finished`, hidden during `setup`.

### WebSocket Close Codes

| Code   | Reason                                                    | Endpoints                                    |
| ------ | --------------------------------------------------------- | -------------------------------------------- |
| `1000` | Normal closure: room shutdown, race or Set Seed run reset | All                                          |
| `1013` | Evicted from the room after a failed or timed-out send    | Mod, Spectator, Training, Training Spec      |
| `4000` | Replaced by a new connection (same participant)           | Mod, Training                                |
| `4001` | Auth timeout (no message within deadline) or race deleted | Mod, Training, Training Spec                 |
| `4003` | Auth error (invalid JSON/message, auth fail, version)     | Mod, Training, Training Spec                 |
| `4004` | Resource not found (race or session doesn't exist)        | Spectator, Training Spectator                |
| `4008` | Rate limit exceeded (message loop)                        | Mod, Training, Spectator, Training Spectator |

**Close code notes:**

- `1000` (race reset, Set Seed solo reset): non-permanent; mods reconnect silently and resume where they left off (after a Set Seed solo reset, on the fresh attempt, where a save past 60 s of IGT gets `fresh_save_required` until a New Game). A change of a race's `race_items` option closes its mods (not its spectators) the same way, so they authenticate again under the new setting.
- `1013` (eviction): non-permanent; the client reconnects and receives a fresh state. Sent when a broadcast to the connection failed or exceeded the 5s send timeout, or when the server could not build a `race_state` to broadcast (spectators are then closed so their reconnect resyncs).
- `4001` (race deleted): permanent; organizer deleted the race mid-session. No reconnect.
- `4008` (rate limit): mod or spectator sending messages too frequently; treated as permanent (code >= 4000), no reconnect.

### Security Notes

**Spectator WebSocket authentication (M9):** Spectator connections (`/ws/race/{race_id}`) are intentionally unauthenticated by default. Race leaderboard data is public by design. Optional auth within a 2-second grace period enables role-based DAG visibility during SETUP, which prevents anonymous viewers from seeing the graph before the race starts. During `running` and `finished`, all spectators see the DAG. Clients should send `no_auth` when not logged in to skip the grace period. This is an accepted design trade-off.

**Private races are unlisted, not access-controlled (M11):** `is_public=False` only hides a race from the `/api/races` feed. Its detail (`GET /api/races/{id}`) and spectator WebSocket are still reachable by anyone holding the race ID, by design (share-by-direct-link). DAG and per-runner spoiler visibility follow the same status-based rules as public races (see above), independent of `is_public`. This is an accepted trade-off; there is no members-only enforcement for private races.

**CSRF (M5):** Auth tokens are stored in `localStorage` and sent via `Authorization` header, not auto-attached cookies. This makes CSRF attacks infeasible since the token is never sent automatically. If token storage changes to cookies in the future, CSRF protection must be added.

**localStorage vs cookies (M10):** Tokens in `localStorage` are vulnerable to XSS but not to CSRF. The codebase has no `{@html}` usage (preventing XSS vectors), and CSP headers restrict script sources. This trade-off is accepted for the current threat model.

### Race State Gating

Gameplay messages (`status_update`, `event_flag`, `zone_query`, `finished`) are only accepted when the race status is `running`. This is enforced at three layers:

1. **Server:** Each handler checks `race.status == RUNNING` before processing. If the race is not running, the server responds with an `error` message and discards the payload.
2. **Mod (outgoing):** The mod gates `status_update` and `event_flag` sends behind `is_race_running()` (true from the `race_start` message on, or from `auth_ok` on a race already running) and the end of the countdown. It still captures fog gate flags before that, clearing them in game memory, and decides at the loading exit (see `docs/EVENT_FLAG_TRACKING.md`). A flag whose loading exit comes while the race is in setup is dropped, so a fog crossed before the start normally leaves no `zone_history` entry: until the run's next entry, the server credits its deaths and weapons to the start node. A runner who starts a New Game early, within the fresh save limit below, can cross a fog before the start this way. A flag whose loading exit comes during the countdown moves to `pending_event_flags`, which the mod only sends at its next reconnection. The `finish_event` flag also waits there whenever it cannot be sent, and so does a boss defeat flag while the race runs (one found set before the race runs is left for the first scan of the running race).
3. **Mod (overlay):** The status line's right side reflects the race state: gold "WAITING" (setup), countdown digits then green "GO!" for 3 seconds (start), then the running IGT (green once finished). While the local runner plays, the local IGT the overlay shows (this status line, the cutoff countdown, the leaderboard gaps) holds its last good value when a menu reload reads zero or nothing: the game clock is stopped then, and a race ending meanwhile freezes that value. During setup the overlay also shows an amber "Race has not started yet" waiting line, only while the player is in the world (never on the title screen or during loading screens). On top of that column, the countdown also plays fullscreen (digits, draining ring, vignette, `GO!` burst; see the charter's in-game overlay section), unless `overlay.fullscreen_countdown` is set to `false`. Both are local: they run off the `race_start` message's `countdown_seconds`, so a mod that authenticates mid-countdown shows neither and simply starts on the running IGT.

The `ready` and `pong` messages are not gated; they are valid in any state.

**Participant status gating:** Beyond race status, `event_flag` and `zone_query` require `participant.status == PLAYING`. Messages from READY, REGISTERED, FINISHED, or ABANDONED participants are silently dropped.

**Fresh save validation:** On the READY to PLAYING transition (first `status_update`), the server checks `igt_ms <= 60000`. If the IGT is too high (player loaded a pre-existing save), the server sends an `error` message and the participant stays in READY. The mod displays the error on the overlay via `set_status()`. Self-healing: starting a New Game resets IGT. Training mode applies the same check on first `zone_history` initialization.

### Zone Tracking

Zone tracking uses EMEVD event flags. The mod monitors a list of event flag IDs (received via `auth_ok`) and reports transitions via `event_flag` messages. The server resolves flag IDs to DAG nodes using the seed's `event_map`.

**Per-connection flags:** Each connection in `graph.json` has a unique `flag_id`. The `event_map` is many-to-one: multiple flags can map to the same node (e.g., when a shared entrance merge has 3 branches entering the same cluster). The mod receives all flag IDs as an opaque list; the server performs the flag → node resolution. This ensures the mod detects each fog gate traversal independently, even when the destination cluster was previously visited via a different branch.

### Runtime Item Spawning

Care package items of type 4 (Gem/Ash of War) cannot be given via EMEVD's `DirectlyGivePlayerItem`. Instead, the server extracts them from `graph_json.care_package` and sends them in `auth_ok.seed.spawn_items`. The mod spawns them at runtime using `func_item_inject` after the game is fully loaded (MapItemMan initialized). The `items_spawned_flag` field (sent alongside `spawn_items`) is used to prevent re-giving items on reconnect or game restart: the mod checks the flag before spawning and sets it after. If `items_spawned_flag` is `null`, the flag check is skipped (backward compatibility).

### Broadcasting Strategy

| Event                          | Mods                                                                     | Spectators                                                                                                                                                                                                    |
| ------------------------------ | ------------------------------------------------------------------------ | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Mod connects/disconnects       | `leaderboard_update`                                                     | `leaderboard_update`                                                                                                                                                                                          |
| `ready`                        | `leaderboard_update`                                                     | `leaderboard_update`                                                                                                                                                                                          |
| `status_update` (periodic)     | `player_update`                                                          | `player_update`                                                                                                                                                                                               |
| `status_update` (READY→PLAY)   | `leaderboard_update`                                                     | `leaderboard_update` + `zone_history` (spawn)                                                                                                                                                                 |
| `status_update` (death delta)  | `player_update` + `death_counts`                                         | `player_update` + `zone_history` (deaths update)                                                                                                                                                              |
| `event_flag` (new node)        | `leaderboard_update`                                                     | `leaderboard_update` + `zone_history` (fog)                                                                                                                                                                   |
| `event_flag` (revisit)         | `zone_update` (unicast) + `player_update`                                | `player_update` + `zone_history` (fog)                                                                                                                                                                        |
| `event_flag` (boss kill)       | `event_flag_ack` only                                                    | `zone_history` (kill), on a new kill only                                                                                                                                                                     |
| `event_flag` (finish)          | `leaderboard_update`                                                     | `leaderboard_update` + `chat_message` (system); `race_state` + status change when it ends the race, `race_state` alone on an open event qualifier; `race_info_update` to both when it sets or lowers a cutoff |
| `zone_query` (same zone)       | `zone_update` (unicast) + `player_update`                                | `player_update`                                                                                                                                                                                               |
| `zone_query` (backtrack/new)   | `zone_update` (unicast) + `leaderboard_update` or `player_update`        | `leaderboard_update` or `player_update` + `zone_history` (backtrack)                                                                                                                                          |
| Race starts                    | `race_start` + `zone_update` + `race_status_change` + `race_info_update` | `race_state` + `race_status_change` + `race_info_update`                                                                                                                                                      |
| Race finishes                  | `race_status_change`                                                     | `race_state` + `race_status_change`                                                                                                                                                                           |
| Seeds released                 | (none)                                                                   | `race_state`                                                                                                                                                                                                  |
| `PATCH /races` (field changes) | `race_info_update`                                                       | `race_info_update`                                                                                                                                                                                            |
| Spectator connects/disconnects | (none)                                                                   | `spectator_count` + `chat_history`                                                                                                                                                                            |
| Player abandons                | `leaderboard_update`                                                     | `leaderboard_update` + `race_state` + `chat_message` (system)                                                                                                                                                 |
| Player auto-abandoned          | `leaderboard_update`                                                     | `leaderboard_update` + `race_state` + `chat_message` (system)                                                                                                                                                 |
| Chat message sent              | (none)                                                                   | `chat_message` (filtered per [Chat System](#chat-system) matrix)                                                                                                                                              |
| Chat reaction toggled          | (none)                                                                   | `chat_reaction_update` (filtered per [Chat System](#chat-system) matrix)                                                                                                                                      |

Note: a race attached to an event never sends `death_counts`, on a death or on reconnect (see [`death_counts`](#death_counts)).

Note: `zone_history` snapshots are emitted only to spectators (mods don't consume `zone_history`). `leaderboard_update` and `player_update` carry `zone_history: null` in every broadcast; the full history is only seeded via `race_state` on connect, plus these snapshot messages. See [zone_history updates](#zone_history-updates).

Note on chat unlocks: when a participant finishes/abandons, when the late-join window closes, and when the race transitions to `FINISHED`, the public chat unlocks for some viewers without any dedicated server-initiated push. The client recomputes its local access from data it already receives (participant status updates, `race_info_update`, the registration deadline) and sends a `request_chat_history` to pull the prior messages. See [Chat System](#chat-system).
