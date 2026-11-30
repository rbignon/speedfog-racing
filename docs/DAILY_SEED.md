# Daily Seed

A "Daily Seed" is a single race created automatically every day at 08:00 UTC, open for 24 hours, that anyone can play and compare with other players. It stays out of the admin analytics' race aggregates but feeds the community statistics and the profile's per-pool stats (runs and Best Time) like any normal race, has its own dedicated landing page, and reuses the regular Race entity (one Race per UTC calendar day).

## Overview

```
Daily creation loop (every 60s)
        │
        ▼
  close_expired_races()             ── close yesterday's daily if still RUNNING
        │
        ▼
  Lookup Race WHERE daily_date = today
        │
   exists ──────────────────────────► skip
        │ no
        ▼
  daily_seed_schedule[today.weekday()] -> pool_name
        │
        ▼
  INSERT Race (organizer = system:daily, daily_date,
               status=RUNNING, started_at = 08:00 UTC, late_join = duration = 1440)
        │
        ▼
  assign_seed_to_race  +  notify_daily_seed_created (Discord)
```

The race lives in the regular `races` table, plays through the regular state machine ([RACE_LIFECYCLE.md](RACE_LIFECYCLE.md)), and is exposed through dedicated discovery endpoints (`/api/daily/*`). The `late_join_window_minutes = race_duration_minutes = 1440` setup means the registration window covers the entire 24h, so any visitor can join until the race ends.

---

## Data Model

### Race columns

| Column       | Type             | Notes                                                                                                    |
| ------------ | ---------------- | -------------------------------------------------------------------------------------------------------- |
| `daily_date` | `date`, nullable | Canonical UTC rotation date. NULL on regular races. A race is a Daily Seed iff `daily_date IS NOT NULL`. |

Two indexes back the column:

- `uq_races_daily_date`: partial UNIQUE index `WHERE daily_date IS NOT NULL`. Hard guarantee that two Daily Seeds cannot share a rotation date. Backed by `IntegrityError` handling in the creation loop for concurrent ticks.
- `ix_races_daily_date`: regular index, used by lookups (`/api/daily/{date}`, `/api/daily/recent`, exclusion filters in regular race listings).

`daily_date` is exposed on `RaceResponse` and `RaceDetailResponse`, so the frontend branches on it without a separate flag.

### `daily_seed_schedule` table

```
weekday    int   primary key   -- 0 = Monday, 6 = Sunday
pool_name  text  not null      -- FK pools.name
deathless  bool  not null default false  -- next daily for this weekday is deathless
```

The Alembic migration seeds the seven rows with `pool_name = 'standard'`. Admins rotate themes from the `Daily` tab in `/admin` (see "Pool Rotation Schedule" below). The pool name capitalized is the theme label rendered in UI and Discord. `deathless` follows the same per-weekday rotation: the flag is copied onto the race at creation time (see the Tick procedure below) and, once set on the race, behaves exactly like a manually configured deathless race (see [Deathless](RACE_LIFECYCLE.md#deathless)).

A weekday-based pattern (Monday = X, Tuesday = Y, ...) gives the community a recognizable rhythm. Per-date overrides are out of scope.

### System user

A row inserted by the migration:

```
twitch_id            'system:daily'
twitch_username      'speedfog_daily'
twitch_display_name  'Daily Seed'
role                 UserRole.SYSTEM
api_token            null
```

The `system:` prefix on `twitch_id` keeps the namespace disjoint from real Twitch IDs. `UserRole.SYSTEM` is a dedicated role with no login path, so `api_token` is null.

The user only exists to satisfy the non-nullable `Race.organizer_id` foreign key on Daily Seeds. Because `users.api_token` was non-nullable before this feature, the same migration relaxes the column to `NULL`.

### `ParticipantPreview` additions

`ParticipantPreview` (used by `RaceResponse.participant_previews` and `RaceListResponse`) gains two fields on top of the existing `placement: int | None`:

| Field    | Type                | Notes                                                                |
| -------- | ------------------- | -------------------------------------------------------------------- |
| `status` | `ParticipantStatus` | Always populated.                                                    |
| `igt_ms` | `int \| None`       | Final IGT when `status == FINISHED`; treat as in-progress otherwise. |

The dashboard summary and `RaceCard` use these fields to render finishers count and fastest IGT without paying for the full `ParticipantResponse` payload.

### Migration

A single Alembic migration (`ba25d0d70148_add_daily_seed_support`):

1. Adds `daily_date` (nullable) and `exclude_from_elo` (NOT NULL DEFAULT false; renamed `exclude_from_stats` by `8a558a690dae`, dropped by `4c8d1e6f2a37`) on `races`.
2. Creates `uq_races_daily_date` (partial unique) and `ix_races_daily_date`.
3. Relaxes `users.api_token` to nullable.
4. Adds the `SYSTEM` value to the PostgreSQL `userrole` enum inside an `autocommit_block()` (`ALTER TYPE ... ADD VALUE` cannot run inside a transaction).
5. Inserts the system user (idempotent: `ON CONFLICT DO NOTHING` on PostgreSQL, `INSERT OR IGNORE` on SQLite).
6. Creates `daily_seed_schedule` and seeds it with seven rows pointing at `standard`. The `standard` pool itself is created first if missing (fresh database; empty `config`, populated later by `speedfog-scan-seeds`), idempotent like the system-user insert.

---

## Daily Creation Loop

Module: `services/daily_seed_loop.py`. Started in the FastAPI lifespan alongside `inactivity_monitor_loop` and `hard_close_loop`. Polls every 60 seconds.

### Rotation date

```python
def daily_date_for(now: datetime) -> date:
    return (now.astimezone(UTC) - timedelta(hours=8)).date()
```

The Daily Seed window starts at 08:00 UTC; instants before that hour still belong to the previous day's seed. This is the single source of truth used by both the creation loop and the lookup endpoints.

### Tick procedure

Each tick (`create_daily_seed_if_needed`) does:

1. **Roll yesterday.** Call `close_expired_races(session_maker)`. Same idempotent primitive used by `hard_close_loop`; safe under concurrent ticks because it relies on the optimistic-locking status transition.
2. **Existence check.** Look up `Race WHERE daily_date = today`. Skip if found.
3. **Overlap guard.** Look up any prior daily still in `RUNNING` (`daily_date < today AND status == RUNNING`). If one remains after step 1, log an error and skip. Two RUNNING dailies must never be exposed by the API.
4. **Schedule lookup.** `daily_seed_schedule[today.weekday()]`. Missing row -> log an error, skip.
5. **Pool check.** Resolve the pool by name; if it is missing or `enabled = False`, log an error and skip.
6. **System user check.** Resolve `twitch_id = 'system:daily'`. Missing -> log and skip.
7. **Insert + seed assignment + commit.** The race is created with strict 08:00 UTC alignment regardless of how late the tick fires:

   ```
   organizer_id              = system_user.id
   daily_date                = today
   is_public                 = True
   open_registration         = True
   max_participants          = None
   private_dag               = False
   late_join_window_minutes  = 1440
   race_duration_minutes     = 1440
   status                    = RUNNING
   started_at                = datetime(today, 08:00, UTC)
   seeds_released_at         = started_at
   deathless                 = schedule.deathless
   ```

   `assign_seed_to_race` picks a seed in the same transaction (an AVAILABLE one: a Daily Seed counts on the boards, so it never draws a SEEN seed). The whole `add` / `flush` / `assign` / `commit` is wrapped in an `IntegrityError` guard: PostgreSQL enforces the partial unique index at flush time, so a concurrent tick (e.g. on boot) loses its INSERT and falls through to a clean rollback + INFO log.

8. **Re-fetch + Discord.** Re-fetch the race with eager-loaded `organizer`, `seed`, `participants.user`, then call `notify_daily_seed_created(race, previous_race)` outside the DB session. The previous race is looked up for `daily_date = today - 1 day` to render yesterday's podium.

9. **Low pools.** `scheduled_pools_at_floor` lists the pools of the weekly schedule with no more AVAILABLE seeds than their speedrun floor (`Pool.speedrun_floor`, else `SPEEDRUN_DEFAULT_FLOOR`), and `notify_daily_pools_low` posts them to the admin channel (`DISCORD_ADMIN_WEBHOOK_URL`): display name, AVAILABLE seeds and floor per pool. A Daily Seed ignores the floor, so a pool at its floor feeds its dailies and event races from the reserve: time to refill it. This runs once per rotation day, after the creation.

### Skip conditions (return None)

| Condition                                         | Severity | Recovery                                                                                                                                                            |
| ------------------------------------------------- | -------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Race already exists for `today`                   | normal   | Next tick when `today` rolls over.                                                                                                                                  |
| Previous daily still RUNNING                      | error    | Operator intervention; next tick retries.                                                                                                                           |
| Schedule row missing for `today.weekday()`        | error    | Insert the row; next tick retries.                                                                                                                                  |
| Pool missing or disabled                          | error    | Re-enable the pool or reassign the schedule row.                                                                                                                    |
| System user missing                               | error    | Re-run the migration.                                                                                                                                               |
| `assign_seed_to_race` raised (no available seeds) | error    | Top up the pool; next tick retries. The admin channel gets one "Daily Seed not created" alert per rotation day (`notify_daily_seed_unavailable`), not one per tick. |
| `IntegrityError` on insert (concurrent tick)      | info     | Other worker won; next tick is a no-op.                                                                                                                             |

### Strict 08:00 alignment

`started_at` is hard-coded to `08:00 UTC` of the rotation date, even when the loop fires at 08:03 (server restart at 08:02). Combined with `seeds_released_at = started_at`, this means `GET /api/races/{id}/my-seed-pack` is immediately available after a participant joins, including when creation catches up a few minutes late.

---

## Pool Rotation Schedule

The schedule is data, not code: `daily_seed_schedule` rows define which pool runs on which weekday, and whether that day's daily is deathless. Admins edit the rotation from the `Daily` tab in `/admin`, which calls:

- `GET /api/admin/daily-schedule` -> the seven rows plus the list of pools eligible to be assigned (enabled, non-training).
- `PATCH /api/admin/daily-schedule/{weekday}` with a partial body `{ "pool_name": "<name>", "deathless": <bool> }` (omitted fields unchanged) -> updates one row; when `pool_name` is present it is validated (exists, enabled, not a training pool).

The admin UI exposes a per-weekday Deathless checkbox next to the pool select on each row, driving the `deathless` field of the same PATCH call.

A change to the row for the _current_ weekday does not affect today's already-emitted Daily Seed (both `pool_name` and `deathless` were read at creation time and are stored on the race row); it takes effect the next time that weekday rolls around. The admin UI surfaces this with a `Today` badge and an inline note.

The pool must exist in `pools` and be `enabled = True`; otherwise the next 08:00 tick logs an error and skips creation. The fallback seeded by the migration is `standard` for all seven weekdays.

---

## API Endpoints

Discovery surface for Daily Seeds. All four live under `/api/daily`.

| Endpoint                        | Returns              | Description                                                                                                                                                                                                                                                                                                                                                                                      |
| ------------------------------- | -------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| `GET /api/daily/today`          | `RaceResponse`       | The current rotation day's daily, or 404 if creation has not happened yet.                                                                                                                                                                                                                                                                                                                       |
| `GET /api/daily/{yyyy-mm-dd}`   | `RaceDetailResponse` | Look up by rotation date. Used by `/daily/[date]`.                                                                                                                                                                                                                                                                                                                                               |
| `GET /api/daily/recent?limit=N` | `RaceListResponse`   | Past dailies (`daily_date IS NOT NULL AND daily_date < today`) ordered by date desc. `limit` clamped to `[1, 30]`, default 7.                                                                                                                                                                                                                                                                    |
| `GET /api/daily/week`           | `DailyWeekResponse`  | The seven calendar-week cells (Mon..Sun ISO order) consumed by the home, dashboard, and daily-detail grid. Optional `?date=YYYY-MM-DD` query parameter anchors the returned week on the date's ISO week (defaults to today). Each cell carries `deathless`, read from the race when one exists for that day and from the schedule row otherwise, so `future` cells preview the upcoming setting. |

Route resolution is unambiguous: `today` and `recent` are literal segments, `{daily_date}` only matches strings parseable as `%Y-%m-%d` (otherwise 404). The "today" lookup uses `daily_date_for(now_utc)` so it switches over at exactly 08:00 UTC.

`POST /api/races/{race_id}/join` is unchanged: the existing late-join logic accepts joins on RUNNING races while `late_join_window_minutes` is set and the registration window is still open. Daily Seeds inherit this behavior with no special code path.

### Exclusion from regular surfaces

Endpoints whose audience is "regular races" filter Daily Seeds out explicitly:

- `GET /api/races` and the joinable subquery: `WHERE Race.daily_date IS NULL`.
- `services/analytics_service.py` admin dashboard: race-side volume aggregates filter with `Race.daily_date.is_(None)` so KPIs, weekly trends, heatmaps, pool usage and top organizers reflect community-organized racing only. The exceptions are the "Active players per week" series and the "Players (30D)" KPI derived from it, which measure distinct active people rather than race volume and so count daily participations too (see [Stats and Analytics Skip](#stats-and-analytics-skip)).

The Daily nav indicator on the frontend uses `GET /api/daily/today` rather than `GET /api/races/joinable`, which assumes scheduled races and would not yield the right answer.

---

## Reroll Path

The existing endpoint `POST /api/races/{race_id}/reroll-seed` is the recovery tool when the daily seed is broken (e.g. crashes the game at launch, no one can play). It accepts Daily Seeds in `RUNNING` status, reusing the same handler as setup-phase rerolls.

Branching inside the handler:

| Aspect              | Regular race                              | Daily Seed                                                                                                                                                                                                                  |
| ------------------- | ----------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Allowed status      | `SETUP`                                   | `RUNNING`                                                                                                                                                                                                                   |
| Permission          | `_require_organizer` (organizer or admin) | Same. Organizer is the system user, so in practice only admins.                                                                                                                                                             |
| Participant reset   | n/a (no participants yet)                 | All participants except disqualified ones reset to `REGISTERED` (`current_zone`, `current_layer`, `igt_ms`, `death_count`, `finished_at`, `zone_history`, `last_igt_change_at` cleared; `layer_entry_igts` set to `{}`).    |
| `seeds_released_at` | cleared (gated until the next release)    | Set to `now()` so participants can re-download immediately.                                                                                                                                                                 |
| Public chat message | "Seed has been rerolled"                  | "Seed has been rerolled. All previous runs are invalidated."                                                                                                                                                                |
| Streak rollback     | n/a                                       | Every user whose streak state references this `daily_date` (qualifiers and abandon-trigger freeze-consumers) has their streak re-derived via `rollback_streak_for_reroll`. `best_streak` is preserved as a high water mark. |

Race version bumps via the existing optimistic-lock UPDATE; `reroll_seed_for_race` assigns a fresh seed from the same pool. A running daily was played, so its previous seed stays CONSUMED (REPORTED with a report, DISCARDED stays), never drawn again; the new seed is an AVAILABLE one, never a SEEN one (see "Seen seeds" and "Draws" in `RACE_LIFECYCLE.md`). The frontend detects the participant reset via the standard `race_state` push and shows a toast.

---

## Stats and Analytics Skip

A Daily Seed is a normal race for the statistics that describe blind play (`counts_for_community_stats`, on the race's mode): its runs feed zone, boss and weapon stats and its players' traits, at its end and in the full rebuild (`recalculate_all_stats`) alike, and the race side of the profile's per-pool stats (`GET /users/{username}/pool-stats`: runs and Best Time).

Admin analytics (`services/analytics_service.py`) excludes Daily Seeds from race-side aggregates by filtering on `Race.daily_date.is_(None)`. The Stats tab measures community racing activity; system-organized dailies would inflate counts and skew per-race averages. Training-side aggregates are unaffected because training sessions have no daily concept.

Daily participation is surfaced on the same dashboard through two dedicated surfaces: the `Daily Participants` KPI (cumulative all-time) and a `daily` series in the "Races, Daily & Solo per Week" chart. Both count qualified participations only (`len(zone_history) >= 2`, the same predicate as `qualifies_for_streak`), across all daily races regardless of `Race.status` or `Participant.status`. A still-running daily contributes its already-qualified runners immediately; participants who joined but never crossed the qualification threshold are not counted.

The "Active players per week" series is the deliberate exception to the Daily exclusion above. It counts distinct users who actually played per ISO week over the last 26 weeks: a qualified participation (`len(zone_history) >= 2`) on any race, daily or community, or any training session, deduplicated by `user_id` across all three modes. Because it measures engaged people rather than community-race volume, daily players count: a user whose only activity that week was the daily is still active. The series keeps its own 26-week window, separate from the 12-week `weekly` trends. Its rows also give the "Players (30D)" KPI (distinct users with such play over the last 30 days), shown next to "Visitors (30D)", the `last_seen`-based count of users the site saw (a Twitch login or a logged-in race page), played or not.

---

## Frontend Surfaces

The frontend exposes a Daily Seed through three surfaces, all consuming `daily_date` from the standard `RaceResponse`/`RaceDetailResponse` payloads.

### Routes

- `/`, `/dashboard`, and `/daily/[date]`: all three surfaces call `GET /api/daily/week` to populate the `DailyWeekGrid.svelte` component. `/daily/[date]` passes the URL date as the `?date=` anchor so the grid lands on the week containing the viewed daily, with that cell highlighted ("you are here"). The grid renders prev/next arrows on every surface for inline week navigation. On `/daily/[date]` the cell matching the viewed race is patched live from the page's existing WebSocket subscription via `applyLiveDailyDayUpdate` (`web/src/lib/daily.ts`), so participant counts and the viewer's status strip stay in sync with the rest of the page; `/` and `/dashboard` have no race-scoped WS, so they keep using the server snapshot directly. When the daily window crosses its end while the page is open (`now > race_ends_at`), `/daily/[date]` refetches `/api/daily/week` once so the canonical "today" badge moves from the just-finished cell to the new active day (and picks up the next daily's `race_id` if the 08:00 UTC cron has already generated it).
- `/daily` (`web/src/routes/daily/+page.ts`): server-side load that fetches `GET /api/daily/today`. If a daily exists, it issues a 307 to `/daily/{daily_date}`. If the request fails (404 or network), the route falls through to an empty-state component.
- `/daily/[date]/+page.svelte`: the dedicated landing page for a given rotation date. The same component renders the live daily and any past daily; it branches on whether `now < race_ends_at`. Layout mirrors `/race/[id]` with daily-specific adaptations (single public chat tab, no `RaceStatus` badge, no participants list during setup). While the daily is still open, the DAG area carries the `JoinRaceCta` component for a viewer who is not yet a participant: the future map slot, filled with a ghost path silhouette behind the call to action ("Play now" here, "Join race" / "Join now" on `/race/[id]`, which renders the same component while the race is joinable). A logged-out click stores the current path as `redirect_after_login` and leaves for Twitch login. The `DownloadModal` is reused with `actionLabel = "Download Seed Pack"` so the same flow lands the per-participant zip. Between the `DailyWeekGrid` and the DAG, the page renders a read-only copy of the race page's rules card: a "Mode Rules" section listing the pool's `rules` lines, then, on a deathless daily, a "Race Rules" section with the deathless rule (dailies have no custom rules, so that is its only line). The card is omitted when neither section has content. On a deathless daily the header also carries a `Deathless` chip, and the modal opens with its ember `Deathless` callout, as on any deathless race.

### Components

#### `DailyWeekGrid.svelte`

Rendered on `/` (variant `home`, replaces the previous banner) and `/dashboard` (variant `dashboard`, replaces the previous "Today + recent dailies" section). Shows seven cells for the current calendar week (Monday through Sunday in ISO order), each in one of four states:

| State          | Body                                                                                                                                                                  |
| -------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `missing_past` | Empty (no race row for that past day).                                                                                                                                |
| `past`         | Placement-1 finisher only (medal + name + IGT, single line) and the participants count. The rest of the API-supplied podium is unused so the cell stays one row tall. |
| `today`        | "Daily seed incoming" or "X players" placeholder. Never renders a winner row even after the first finisher comes in, to avoid spoiling the in-progress race.          |
| `future`       | Greyed out, pool from `daily_seed_schedule`, "Opens in" countdown that adapts to the remaining time (`Xd Yh` -> `Xh YYm` -> `Xm YYs` -> `Xs`).                        |

A skull icon (💀) renders next to the pool name whenever the cell's `deathless` flag is set, on every cell that shows a pool name (today, past, and future), so the icon previews a scheduled deathless day before it goes live.

The `today` cell uses the standard neutral border with a soft gold outer glow and a small gold "TODAY" header badge. Both `today` and any played `past` cell carry a full-width bottom strip whose label and color depend on the viewer's participant status:

| Strip                        | Color                    | Condition                                                                    |
| ---------------------------- | ------------------------ | ---------------------------------------------------------------------------- |
| `PLAY NOW`                   | green                    | Anonymous, or `my_result == null` on today with no active streak.            |
| `KEEP STREAK`                | green (play-now style)   | `my_streak.current > 0` and viewer has not yet qualified today.              |
| `IN PROGRESS`                | orange                   | `registered` / `ready` / `playing`.                                          |
| `✓` + `placement/total, IGT` | green text on muted grey | `finished`. Split layout: check-mark badge on the left, score on the right.  |
| `ABANDONED`                  | muted grey               | Abandoned, or signed up but never played.                                    |
| `DISQUALIFIED`               | muted grey               | `disqualified` (see the "Sanctions" section of `CHEAT_DETECTION.md`).        |
| `❄️ Freeze`                  | blue                     | Past day with `freeze_protected = true` (see [Daily Streak](#daily-streak)). |
| `✓ DNF, {igt}`               | green (`dnf` variant)    | Past day where viewer abandoned with `qualifies = true`.                     |

Cell bodies are vertically centered between the pool name and the bottom strip so the row lines up regardless of which placeholder a cell shows; past cells the viewer did not participate in render an invisible placeholder strip to keep the same vertical alignment as sibling cells. The grid is horizontally scrollable when seven cells (min 150px each) don't fit; the today cell (or `selectedDate` on `/daily/[date]`) is auto-centered on mount, and mobile adds horizontal scroll-snap so touch-flicking lands cleanly on a cell.

A toolbar above the cells carries streak info on the left and prev/next-week arrows on the right; see [Daily Streak > Frontend surfaces](#frontend-surfaces-1) for the streak content and live-update wiring.

#### `RaceControls.svelte`

Detects `race.daily_date !== null` (`isDaily`) and adapts the reroll confirmation copy to "Rerolling will discard all current and finished runs for this Daily Seed". The button is admin-only because the system organizer cannot log in.

### Top-bar nav indicator

The root layout (`web/src/routes/+layout.svelte`) calls `GET /api/daily/today` for logged-in users and renders a green dot next to the `Daily` link when `daily.my_role !== 'participating'`. The dot disappears as soon as the user has joined, regardless of subsequent finished or abandoned status.

### DAG visibility

DAG rendering on `/daily/[date]` follows the standard race rules with `late_join_window_minutes == race_duration_minutes`, so `private_dag` has no effect during the 24h window:

| Viewer                               | Daily running                         | Daily ended    |
| ------------------------------------ | ------------------------------------- | -------------- |
| Non-logged or non-participant        | `JoinRaceCta` ("Play now")            | `MetroDagFull` |
| Participant `REGISTERED` / `READY`   | Empty `MetroDagProgressive`           | `MetroDagFull` |
| Participant `PLAYING`                | `MetroDagProgressive` (own path)      | `MetroDagFull` |
| Participant `FINISHED` / `ABANDONED` | `MetroDagFull` (with other finishers) | `MetroDagFull` |

The DAG is hidden from non-participants while the daily is running because every spectator is a potential player, and exposing the path graph would spoil approach choices that the player should make blind. After T+24h the DAG becomes public for everyone.

The leaderboard, by contrast, is always visible to everyone, even on a running daily, even to non-participants. That visibility is the social pressure that makes the format work. Per-runner details that would spoil the format (current zone, death count, weapon loadout) follow the same rule as `/race/[id]`: hidden while the late-join window is open (so a potential late joiner cannot harvest positional intel by spectating) or while the viewer is still racing themselves; revealed to participants who have finished or abandoned, and to everyone once the daily ends. Identity, status, and IGT remain visible throughout. Selecting a leaderboard row highlights that runner's path on `MetroDagFull`, mirroring the race page (Ctrl/Cmd-click extends the selection, Escape clears it).

---

## Discord Notification

A single message per rotation day, sent right after a successful daily creation, in the community channel. No mention.

`notify_daily_seed_created(race, previous_race)` in `discord.py`:

- Title: `🌅 Daily Seed - {Month Day}` using the UTC rotation date so every viewer reads the same day label.
- Body: pool display name (capitalized), closes-at line as `<t:UNIX:R>` (so each viewer sees their own local time), `[Play now](/daily)` link.
- Yesterday's podium block: top three finishers with medals and IGT, plus the total count of qualified players (participants whose `zone_history` has at least two entries, matching the streak qualification predicate). Computed from `previous_race.participants`. Omitted if `previous_race` is `None` (first ever, or yesterday was skipped) or had no finishers.

The notification is best-effort: any HTTP error is logged but does not fail the loop tick. To avoid double-posting, `fire_race_finished_notifications` suppresses the regular finished-race embed for races where `daily_date is not None`: the daily already announced itself at creation with the prior podium.

---

## In-mod replay leaderboard

Daily Seeds are async: a player joining at hour 18 of the 24h window would otherwise see a leaderboard already populated with finishers, killing the sense of competition. To preserve immersion in the in-game overlay, the server projects each mod's `leaderboard_update` to its viewer's current IGT, so finishers and concurrent runners appear at the position they had when their own IGT matched the viewer's.

The mechanism applies to every race whose `Race.projects_ghosts` property holds: Daily Seeds (`daily_date` set) and event qualifier seeds (`event_slot` of the form `qualifier:<mode>:<n>`, see [EVENTS.md](EVENTS.md#qualifier-races)), which run over their whole qualifier window with the same anytime-start shape. Nothing else in this document extends to qualifiers: streaks, weekly points, freezes, the reroll path and the `/daily` surfaces stay daily-only.

Scope is **mod-only**: web spectators (`/daily/[date]`, `/race/[id]`, OBS overlays) keep seeing the real state, since the daily page and the event ladder are already explicitly spoilers-OK on the web side. The wire format is unchanged; see [PROTOCOL.md](PROTOCOL.md#leaderboard_update).

`player_update` is routed to spectators only on these races: the mod overwrites the matching participant row from any `player_update`, which would desync that single row from the rest of the projection until the next leaderboard tick. Updates that need to reach mods (a ghost progressing in real time) are picked up from the next projected `leaderboard_update`.

### Projection rules

For each viewer at IGT `T`, the server walks every other participant's `zone_history` and produces a projected snapshot. Let `R` be the IGT the participant's run has reached: its recorded `igt_ms`, non-decreasing (the live heartbeat value, then the IGT it finished or abandoned at), or its last `zone_history` entry for an older row whose `igt_ms` trails it.

| Real status    | Condition        | Projected status | Projected `igt_ms` |
| -------------- | ---------------- | ---------------- | ------------------ |
| `finished`     | `final_igt <= T` | `finished`       | `final_igt`        |
| `finished`     | `final_igt > T`  | `playing`        | `T`                |
| `playing`      | (any T)          | `playing`        | `min(T, R)`        |
| `abandoned`    | `R <= T`         | `abandoned`      | `R`                |
| `abandoned`    | `R > T`          | `playing`        | `T`                |
| `disqualified` | (any T)          | `disqualified`   | `min(T, R)`        |

Every ghost whose run has reached the viewer's IGT therefore stands exactly at `T`, even while it has stayed in one zone since (a boss fight, or the last zone before a finish, which adds no history entry): its gaps keep growing as a stuck runner's do in a live race, and a ghost ranked behind another runner never reads ahead of it. Only a ghost still `playing` that has not reached `T` stands at its own IGT, `R`, the furthest anything is known of it: one that started later, or one whose run stopped reporting (a crash, or a run left without abandoning). A Daily Seed keeps the latter `playing` until it closes, since the inactivity monitor skips Daily Seeds; a qualifier abandons it after the 30 min inactivity timeout. Such a ghost can read ahead of a runner it ranks behind.

Other projected fields (computed from the slice of `zone_history` with `igt_ms <= T`):

- `current_zone`: node_id of the last entry in the slice.
- `current_layer`: max layer visited in the slice (monotonic, mirroring the real-race `current_layer` invariant).
- `death_count`: sum of `entry.deaths` over the slice.
- `zone_history`: the slice itself, used to derive `leader_splits` for the projected leader; an entry whose `boss_kill_igt_ms` is past `T` is projected without that field.
- `layer_entry_igts`: the first IGT on each layer within the slice, never the real per-layer cache, which would leak the ghost's later arrivals into the mod's pairwise gaps.

Participants with empty `zone_history` (registered or ready but never started) are **excluded** from the projected payload, so the viewer only sees ghosts of players who actually played.

The viewer's own row is **never projected**: it carries the real participant data (real IGT, real zone, real status), so the player's own splits and gap timing remain truthful.

### When the projection is live

The projection only kicks in once the viewer transitions to `playing`. Before that (setup / ready / already-finished / abandoned), the mod receives the same real-state payload the spectators get, so a player browsing the leaderboard before pressing Play sees the real turnout. The "leaderboard rearranges when the run starts" transition doubles as an implicit cue that the replay has begun.

### Trigger model

The projected payload is recomputed and unicast on:

1. Any real progression of any participant (event_flag, finish, abandon, ready, register). The standard `broadcast_leaderboard` path runs, sending the real payload to web spectators and the per-viewer projected payload to each connected mod.
2. The viewer's own 1Hz `status_update` heartbeat. The viewer's IGT just advanced, so its projection of the rest of the field has shifted; the server unicasts a fresh projected payload back to that single mod, without disturbing the others.

The heartbeat projects the field from a snapshot shared by the whole room (`RaceRoom.ghost_participants`) instead of reloading every participant on each message: with a dozen runners at 1Hz on a 90-player daily, the per-message reload decoded every `zone_history` several times a second. The snapshot lives at most `GHOST_SNAPSHOT_TTL` (5 s), every `broadcast_leaderboard` (trigger 1) drops it, and the viewer's own row always comes from the participant the heartbeat just updated. A ghost's deaths and backtracks (which do not broadcast a leaderboard), the IGT of a ghost that has not reached the viewer's yet, and other runners' cosmetics (display name, badge, name template), can therefore show up to 5 s late in another runner's overlay; a ghost's progression never does: a heartbeat whose snapshot was invalidated while it loaded sends nothing, since the broadcast behind the invalidation has just delivered a fresh projection.

There is no periodic server-side tick beyond what the mods themselves drive at 1Hz.

### Edge cases

- **Daily ends at T+24h.** The race transitions to `finished` and any remaining mods are evicted by the lifecycle. No special teardown for the projection.
- **Qualifier attached or detached mid-race.** `projects_ghosts` is read at each broadcast, so attaching a running race to a qualifier slot turns the projection on at the next update and detaching turns it off, with no state to reset on either side.
- **Reroll during a running daily.** The reroll path resets every participant's `zone_history`, so the projected ghost set becomes empty until participants restart, exactly mirroring the real-race semantics.
- **Concurrent live runners.** A ghost still racing in real time that has not reached the viewer's IGT stands at its own IGT, in its last known zone, until it advances further (or for good, if its run has silently stopped). Their progression naturally propagates via the trigger above.

---

## Daily Streak

A streak system layered on top of the Daily Seed rewards consistent play. Each day a participant crosses `len(zone_history) >= 2` on the daily, their streak grows by one; missing a day breaks it, with banked "freezes" absorbing the misses: up to three (`FREEZE_CAP`), more for a count banked under the former cap of seven. Updates fire in five places:

- **Real time** when a participant first crosses `len(zone_history) >= 2` on a daily race, unicasting `daily_streak_update` over WS (see [PROTOCOL.md](PROTOCOL.md#daily_streak_update)).
- **On explicit abandon** of a daily race without having qualified, `apply_close_day_to_user` runs inside the abandon handler and applies the same close-day branch (freeze or break) immediately, so the UI reflects the outcome without waiting for the rotation. The unique `(race_id, user_id)` constraint forbids re-joining, so there's no recovery window to protect.
- **At the 08:00 UTC daily-creation tick**, `apply_close_day_for_all_users` walks every user with an active streak who did not qualify yesterday and either consumes a freeze (writes a `daily_streak_freezes` row) or breaks the streak. The `NOT EXISTS` guard on `daily_streak_freezes` naturally skips users already settled by the abandon path.
- **On reroll**, every user whose streak state references the rerolled `daily_date` has their streak re-derived via `rollback_streak_for_reroll`. Two categories are picked up: participants who had qualified (`daily_last_qualifying_date == race.daily_date`) and participants who had consumed a freeze for this date via the abandon trigger. `best_streak` is preserved as a high water mark.
- **On a disqualification or its cancellation** of a daily runner whose run had qualified, `after_disqualification_change` re-derives their streak with `backfill_user`: a disqualified participation earns no credit, so the day becomes a miss (a freeze or a break), and a cancel counts it again. Unlike the reroll rollback, `best_streak` is re-derived rather than kept as a high water mark, on purpose: a streak built on a disqualified run must not stay on record. The same handler checks the streak reward (a cancel can bring `best_streak` back to the threshold) and unicasts `daily_streak_update`. A run that never qualified has no credit at stake, so its DQ or cancel leaves the streak alone.

A migration-time backfill (`_backfill_streaks` inside the Alembic migration) replays each historical user's participation chronologically through the same algorithm so the rollout doesn't reset existing players' streak state.

Revision `051608e6d0ba` raised the freeze cap from 2 to 7 retroactively, so that the first reroll or disqualification, whose `backfill_user` replay applied the then-current cap to the whole history, did not hand the new cap to its own runners alone. It replays at cap 7 every player whose history the old cap held back: their freeze count can rise, a streak a missed day broke can come back (raising the best streak with it), and the newly protected days get their `daily_streak_freezes` rows. A cap-7 replay never does worse than a cap-2 one, so the migration only adds rows. Hand-inserted vacation rows (see [Extended protection](#extended-protection-vacations)) are recognized by a `consumed_at` earlier than their day's 08:00 UTC start, shared by the whole inserted batch, and are skipped the way the 08:00 tick skips them. A player whose stored state a cap-2 replay does not reproduce, for any reason (a hand edit, a missed 08:00 tick, a best streak kept through a reroll), is left untouched and logged as a warning by the migration, which should not run in the first minutes after 08:00 UTC: until the tick has settled yesterday's misses, every player who missed it reads as drifted.

The cap then went down from 7 to 3 with the daily of 2026-11-21 (`FREEZE_CAP_SINCE`), this time without touching anyone's state and without a migration. The cap is a function of the daily's date (`freeze_cap_for`): a daily dated before the change grants up to 7 (`FREEZE_CAP_BEFORE`), a later one up to 3. A player holding more than 3 freezes keeps them and earns none until the count drops below 3. Because the `backfill_user` replay reads the cap of each replayed day, a reroll or a disqualification grants on each replayed day what the live path granted that day, on both sides of the change. This only holds if the change is deployed before the daily of `FREEZE_CAP_SINCE` opens (08:00 UTC that day): a freeze the old code grants past that date is taken back by the next replay, so a late deploy must move the date.

### Data model

Four columns on `users`, added by Alembic revision `b28f8a846049`:

| Column                       | Type               | Notes                                                                                                    |
| ---------------------------- | ------------------ | -------------------------------------------------------------------------------------------------------- |
| `daily_current_streak`       | `int`, default `0` | Current consecutive qualifying days. Reset to 0 on a missed day with no freeze available.                |
| `daily_best_streak`          | `int`, default `0` | High water mark; never decreases, except when a disqualification re-derives it (see above).              |
| `daily_freeze_count`         | `int`, default `0` | Available freezes, in `[0, 7]`: 7 is the former cap, a count banked under it is kept.                    |
| `daily_last_qualifying_date` | `date`, nullable   | Most recent `daily_date` the user qualified for. Drives the idempotency guard and the close-tick filter. |

Check constraints (mirrored on the ORM):

- `ck_users_daily_freeze_count_range`: `daily_freeze_count BETWEEN 0 AND 7`.
- `ck_users_daily_current_streak_nonneg`: `daily_current_streak >= 0`.
- `ck_users_daily_best_ge_current`: `daily_best_streak >= daily_current_streak`.

Freeze ledger:

```sql
CREATE TABLE daily_streak_freezes (
    user_id     uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    daily_date  date NOT NULL,
    consumed_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (user_id, daily_date)
);
```

One row per freeze-protected day. Written by the close-day evaluator and by the backfill. Read by `/api/daily/week` to mark `freeze_protected` cells.

### Extended protection (vacations)

`daily_freeze_count` cannot be raised past 7 (the former cap, still the bound of the column): `ck_users_daily_freeze_count_range` rejects the write. To cover a longer planned absence, pre-insert ledger rows instead. `apply_close_day_for_all_users` filters its candidates with `NOT EXISTS` on `daily_streak_freezes` for the evaluated date, so a pre-existing row makes the 08:00 tick skip the user entirely: no freeze consumed, `daily_current_streak` and `daily_freeze_count` both untouched. `daily_last_qualifying_date` stays pinned at the pre-absence date, so `apply_qualification` resumes at `current_streak + 1` on the first qualifying day after the return.

The range must start at `daily_last_qualifying_date + 1` and end the day before the user plays again. It is the last qualifying date that matters, not the travel dates: a day already missed before departure still needs a row, and any uncovered date inside the span runs the normal close-day branch and eats a freeze or breaks the streak.

```sql
INSERT INTO daily_streak_freezes (user_id, daily_date)
SELECT '<user_id>'::uuid, d::date
FROM generate_series('<first_day>'::date, '<last_day>'::date, '1 day') AS d
ON CONFLICT DO NOTHING;
```

Two caveats:

- **Display.** `cellStrip` short-circuits on `freeze_protected` ahead of its `today` branch, so every covered day renders the `❄️ Freeze` strip and suppresses the `PLAY NOW` / `KEEP STREAK` call to action on that cell. Do not cover a day the user may still play. The marking is viewer-scoped (`freeze_dates` is filtered on the viewer's own `user_id`), so nobody else sees those cells as frozen.
- **Reroll after the return.** `_persist_state` deletes _all_ of a user's `daily_streak_freezes` rows before re-emitting the ones its own walk derived, with no date filter. The absence is safe while it lasts, since `rollback_streak_for_reroll` only picks up users present in `race.participants`. But once the user plays again, a reroll of a daily they participated in routes them through `backfill_user`, which wipes the pre-inserted rows and re-walks the whole history treating each uncovered absence day as a miss. The reroll handler and a disqualification on a daily (or its cancellation) are the only production callers of `backfill_user`. Re-run the insert if it happens.

### Streak rules

- Qualification is derived (never persisted as a flag): `len(zone_history) >= 2` on the participant row. A disqualified participation earns no credit (see the disqualification trigger above).
- A qualifying day increments `current_streak`. The freeze-grant check fires on every multiple of 7 independently: if `freeze_count` is below the cap of that daily's date (`freeze_cap_for`: 3, or 7 before 2026-11-21), one freeze is granted; otherwise nothing happens that day, but a later multiple after a freeze is consumed can grant one. There is no deferred-grant bookkeeping.
- A missed day either consumes one freeze (streak preserved, `daily_streak_freezes` row written) or, when `freeze_count == 0`, breaks the streak to 0. `daily_last_qualifying_date` is left untouched on a break so the field always reflects the user's last qualifying participation, never a break event.
- `best_streak` is rewritten to `max(best_streak, current_streak)` on each qualification, and never decreases otherwise (including on rollback after a reroll, where the prior value is restored as a high water mark), except on purpose when a disqualification re-derives the streak without the disqualified day.
- Re-applying qualification for the same daily date is a no-op: the evaluator short-circuits when `daily_last_qualifying_date >= D`.
- First-ever qualification: `current_streak` goes `0 -> 1`, `best_streak` goes `0 -> 1`, no freeze granted (`1 % 7 != 0`).

### Rewards hook

After each successful qualification (inside `_apply_daily_streak`, before the WS unicast), `RewardsService.check_daily_streak_eligibility(user_id)` is called. It reads `daily_best_streak` and idempotently grants the permanent `molten-aura` phantom skin once the value reaches `DAILY_STREAK_REWARD_THRESHOLD` (currently `14`, defined in `rewards/catalog.py`). Reading the best-streak field (rather than the current one) means the unlock survives a later streak break and lets the rewards backfill use the same predicate. See [REWARDS.md](REWARDS.md#phantom-skins) for the catalog entry.

### API surface

Daily-streak state surfaces through existing responses; no new endpoints are added.

| Response            | Added field        | Type                           | Notes                                                                                           |
| ------------------- | ------------------ | ------------------------------ | ----------------------------------------------------------------------------------------------- |
| `UserStatsResponse` | `daily_streak`     | `UserDailyStreakStats`         | `{ current, best, freeze_count }`. Nested under `stats` in `/api/users/{username}`.             |
| `DailyWeekResponse` | `my_streak`        | `UserDailyStreakStats \| null` | Same shape as above. `null` for anonymous viewers. Returned by `/api/daily/week`.               |
| `DailyWeekDay`      | `freeze_protected` | `bool`                         | `true` iff a `daily_streak_freezes` row exists for the viewer on this day.                      |
| `DailyMyResult`     | `qualifies`        | `bool`                         | Mirrors the qualification predicate (`len(zone_history) >= 2`) on the viewer's participant row. |

### Frontend surfaces

- `DailyWeekGrid` consumes `freeze_protected` and the streak-driven strip variants (`KEEP STREAK`, `❄️ Freeze`, `✓ DNF`); see the strip table in [Components > DailyWeekGrid.svelte](#dailyweekgridsvelte) for the conditions.
- The grid's toolbar carries streak info on the left (`{N}-day streak` then `❄ {F} freeze[s]`, set apart by a margin, hidden when `current_streak == 0`, the freeze part rendered only when `freeze_count > 0`) and prev/next-week arrows on the right. The toolbar row itself is always present so the arrows stay right-aligned regardless. The streak info reads from `displayedWeek.my_streak` and updates live via the `daily_streak_update` WS message; when that message carries `freeze_consumed_for`, the page also patches the matching day's `freeze_protected` so the cell strip flips to "❄️ Freeze" in the same frame as the toolbar (without it, the cell would stay "Abandoned" until the next reload).
- `UserStatsCards` takes a `streakDisplay?: "current" | "best" | null` prop. `/dashboard` passes `current` (`🔥 N` corner badge on the Daily cell when `current > 0`); `/user/[username]` passes `best` (`🏆 N` when `best > 0`). The badge is hidden when the relevant value is 0.

## Weekly Points

Closed dailies score qualified participants with `points(r, n) = round(100 * (n - r + 1) / n)`, where `n` is the number of qualified participants in the daily (`zone_history` length >= 2) and `r` is the participant's rank in the intra-daily ordering (FINISHED by `igt_ms` ascending, then qualified ABANDONED by `current_layer` descending then by the first arrival on that layer ascending (its `layer_entry_igts` entry, whatever the branch, the final `igt_ms` when unrecorded), sport-standard ties). The abandoned ordering mirrors `sort_leaderboard`, so the points never contradict the rank shown in the live and results leaderboard: a deeper run always outscores a shallower one, regardless of how many zones each logged, and a runner who reached a layer first loses no place by playing on there before abandoning. The weekly totals sum the same per-daily points (`daily_points_for_race`).

A disqualified participant (see the "Sanctions" section of [CHEAT_DETECTION.md](CHEAT_DETECTION.md)) is neither counted in `n` nor ranked, so the others score as if they had not run. A disqualification after the daily closed changes the points on the next computation, and the daily win rewards are granted again from the new standings. For the weekly rewards, the transient badges (`weekly_daily_champion`, `weekly_daily_winner`) belong to the latest closed week only: a disqualification in that week moves them to its new champions, one in an older week leaves the current holders alone and only grants that week's new champions the permanent rewards (`gold-aura`, `daily_crown`).

The result is bounded so that only the 1st place ever reaches 100 (every other rank is capped at 99) and every qualified runner scores at least 1. The cap and floor only bite on very large fields (n >= ~200), where rounding would otherwise let rank 2 tie the winner or push the tail to 0; below that they are inert and the raw formula stands. The 100-point maximum makes a perfect week read as 700.

Points appear:

- On the per-row top-right slot of the daily leaderboard once the daily transitions to `FINISHED`. The slot renders `+XX` in green, alongside the existing `✓` shown during `mode === "running"` for finished participants. The value is computed server-side and delivered as `daily_points` on each participant in the WebSocket `race_state` (see [PROTOCOL.md](PROTOCOL.md)); the live leaderboard reads it from the WS store, so the same value also rides the REST `RaceDetailResponse`.
- Aggregated weekly on the Daily/Week toggle in the `/daily/[date]` leaderboard. The Week view sums points across the closed dailies of the displayed week, with cumulative deaths and weapon combos. The current daily contributes only after closing.

API surface:

- `GET /api/daily/week/leaderboard?date=YYYY-MM-DD` returns the ranking for the week containing the date. Public, no auth required.
- `GET /api/daily/week?date=YYYY-MM-DD` carries a `winners` field: `null` for the current or future week, `[]` for a past week with no qualified runs, otherwise the list of users tied at max points. Drives the `🏆` block on the `DailyWeekGrid` toolbar (past weeks only, truncated to `Name & Name` for 2 or `Name +N` for 3+).

The `weekly_daily_champion` transient badge and the `cyan-aura` permanent skin are granted to the points champion(s) of the prior week. See [REWARDS.md](REWARDS.md) for the badge lifecycle.

Computation is on demand, no schema change: the helpers in `services/daily_points_service.py` (`compute_daily_points`, `compute_weekly_leaderboard`, `compute_weekly_winners`, plus `daily_points_for_race` which gates per-race scoring to closed dailies) are called from the race-detail builder, the WebSocket `race_state` broadcast (both through `event_service.leaderboard_points`, which also scores event qualifiers), the two daily endpoints, and the rewards hook.

## See also

- [RACE_LIFECYCLE.md](RACE_LIFECYCLE.md) for the underlying race / participant state machines (Daily Seeds reuse them as-is).
- [SEED_PIPELINE.md](SEED_PIPELINE.md) for seed assignment and reroll mechanics.
- [STATS.md](STATS.md) for the statistics and the trait rebuild.
- [PROTOCOL.md](PROTOCOL.md) for the REST and WebSocket payload reference.
