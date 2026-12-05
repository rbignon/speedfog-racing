# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project Overview

SpeedFog Racing is a competitive Elden Ring speedrunning platform with three components:

- **server/**: Python 3.11+ FastAPI backend (PostgreSQL, SQLAlchemy async, Alembic migrations)
- **web/**: SvelteKit 2 frontend (Svelte 5, TypeScript, static adapter with SPA fallback)
- **mod/**: Rust DLL injected into Elden Ring (Windows MSVC only; hudhook/ImGui overlay, libeldenring memory reading)

## Common Commands

### Backend (server/)

```bash
cd server
uv sync --all-extras              # Install all deps including dev/test
uv run speedfog-racing            # Start dev server on :8000 (API docs at /docs)
uv run pytest                     # Run all tests (uses SQLite, no Postgres needed)
uv run pytest tests/test_races.py # Run single test file
uv run pytest tests/test_races.py::test_create_race -v  # Single test
uv run ruff check .               # Lint
uv run ruff format .              # Format
uv run mypy speedfog_racing/      # Type check (strict mode)
uv run alembic revision --autogenerate -m "description"  # Create migration
uv run alembic upgrade head       # Apply migrations
```

### Frontend (web/)

```bash
cd web
npm install                       # Install deps
npm run dev                       # Dev server on :5173 (proxies /api, /ws and /health to :8000)
npm run check                     # svelte-check + TypeScript
npm run lint                      # Prettier + ESLint
npm run format                    # Prettier write
npm run test                      # Vitest
npm run build                     # Production build (static adapter)
```

### Mod (mod/)

```bash
cd mod
cargo check --lib                 # Syntax check (works on Linux)
cargo test                        # Run tests
cargo build --lib --release       # Build DLL (Windows MSVC only)
```

### Deploy

```bash
./deploy/deploy.sh                # Builds frontend, uploads to VPS, runs migrations, restarts service
```

## Architecture

### Backend layers

REST routes (`api/`) and WebSocket handlers (`websocket/`) call into a services layer (`services/`). Models are in `models.py`, Pydantic schemas in `schemas.py`, config in `config.py` (Pydantic settings from `.env`).

User roles form a ladder, user < organizer (every new account) < trusted < admin, so a right granted to a role goes to every role above it: check one with `UserRole.at_least` (web: `auth.canCreateRace`, `auth.isTrusted`), never by listing roles. An admin-only check may stay an equality with `UserRole.ADMIN`, the top rung.

### WebSocket protocol

Two connection types: **mod connections** (`/ws/mod/{race_id}`) for the in-game overlay sending game state (zones, event flags, IGT), and **spectator connections** (`/ws/race/{race_id}/spectate`) for the web UI receiving live updates. `websocket/manager.py` manages rooms and broadcast. See `docs/PROTOCOL.md` and `docs/WEBSOCKET_LIFECYCLE.md`.

The wire protocol carries its own version (`PROTOCOL_VERSION`, identical in `server/speedfog_racing/websocket/schemas.py` and `mod/src/core/protocol.rs`), decoupled from release numbers: bump it only when the wire format changes (breaking change: major + 1; compatible addition worth signalling: minor + 1). Release versions never gate connections except the emergency `MIN_MOD_VERSION` setting. See the "Protocol Version" section of `docs/PROTOCOL.md`.

### Race lifecycle

`RaceStatus`: setup -> running -> finished. `ParticipantStatus`: registered -> ready -> playing -> finished/abandoned/disqualified. The organizer controls transitions (starting needs 2 participants, 1 for a `trusted` user on a race with a late-join window); a race also finishes on its own once every participant reaches a terminal status (deferred while a late-join window is open) or when its `race_duration_minutes` runs out (see `docs/RACE_LIFECYCLE.md`). On finish, race-win and finish-milestone rewards are granted (see `docs/REWARDS.md`) and the participants' behavioral traits are recomputed in the background (see `docs/STATS.md`). There is no ELO or player rating. A relay race (`Race.relay_team_size`) has teams as the unit of progress and a baton the server arbitrates; a team shares the world and the boss loot, each runner keeping their own character, and a member abandons alone while the team plays on (see `docs/RELAY.md`, whose "Mod" and "In-game checklist" sections cover the mod side). It finishes when every team has finished or is out.

### Dual chat

Two channels per race: "participants" (private during race, no spoilers) and "public" (spoilers, unlocked after finishing). Messages are persistent in the database.

### Zone tracking

Game event flags map to map zones. The frontend renders a DAG (directed acyclic graph) of possible paths. Zone history is stored per participant.

### Frontend routing

SvelteKit file-based routing under `web/src/routes/`. Key paths: `/race/[id]` (race page, with its Cast Setup panel and the layer comparison under the map, see `docs/LAYER_COMPARISON.md`; on a relay race its setup team list, team leaderboard rows and team map, see the Web section of `docs/RELAY.md`), `/overlay/race/[id]/leaderboard`, `/overlay/race/[id]/dag` and `/overlay/speedrun/[pool]` (transparent OBS widget overlays; the last one is a speedrun.fog board, see `docs/SPEEDRUN.md`), `/overlay/cast/race/[id]/{teams,quad,focus,duel,metro,browser,pov,intro,talk,pause,end}` and `/overlay/cast/event/[slug]/[stage]/{intro,talk,pause,end,quad,focus,duel,metro,browser}` (full-screen OBS caster scenes; intro, pause and end are cam-less slates, on an event stage or on a lone race, whose own talk and slates list its field live; the stage-keyed race scenes hand over to the stage's current race and follow it, see `docs/CAST_OVERLAYS.md`), `/stats` (leaderboards), `/speedrun` (speedrun.com style boards) and `/speedrun/seed/[seed]` (a played seed's runs, map and replayable status; both in `docs/SPEEDRUN.md`), `/race/new` (race creation; `?mode=speedrun&pool=<pool>` and `?seed=<n>` open it on a speedrun or Set Seed race, see `docs/SPEEDRUN.md`), `/training/[id]` (solo sessions), `/events/[slug]` (tournament event page), `/admin` (admin panel). API client in `lib/api.ts`, WebSocket client in `lib/websocket.ts`.

### Mod architecture

Rust DLL entry point in `lib.rs`. `dll/` has the main loop (`mod.rs`), ImGui overlay (`ui.rs`), WebSocket client (`websocket.rs`), and the thin Windows shell (`tracker.rs`): memory reads, effect execution, threads, render caches. The race state machine itself is pure and lives in `core/race_machine.rs` (`RaceMachine`): `handle_message` and `tick` consume shell-gathered inputs and return `Effect`s to execute; this is where all race logic and its Linux-runnable scenario tests live. `eldenring/` has game-specific logic: memory reading (`game_state.rs`), event flags (`event_flags.rs`), warp detection (`warp_hook.rs`). Cross-platform core in `core/` (protocol, types, constants, race machine). LiveSplit is driven through its named pipe: the pure sync state machine is `core/livesplit.rs`, the thread that owns the pipe `dll/livesplit.rs` (see `docs/LIVESPLIT.md`). Relay races: the baton rules (the locks, the Roundtable return, release, take, the save token) live in `core/race_machine.rs` (`maintain_relay`, `judge_relay_token`) with `core/relay.rs`, the token rules in `core/relay_token.rs`, the boss loot rules in `core/relay_loot.rs`, the apply plan in `core/relay_apply.rs`, the capture rules in `core/relay_capture.rs`, the worker queue in `core/job_queue.rs`, the key and menu in `core/relay_menu.rs`, the overlay strings in `core/relay_view.rs`, the boss music's flag rules in `core/relay_music.rs` (driven by `maintain_relay_music` in `core/race_machine.rs`); the game access is `eldenring/relay.rs`, driven from `dll/tracker.rs` (see `docs/RELAY.md`, "Mod").

**Per-frame perf is non-negotiable.** `RaceTracker::update` and `ImguiRenderLoop::render` run once per game frame (60+ FPS). Anything done in those paths, or in helpers they call (`render_*`, `write_*`), runs that often. Before adding work to a per-frame path:

- Parse, format, allocate, or compute on receipt (WS message handler, config load) and cache the result on the struct that owns the data. See `CachedColors` (parsed once from hex strings), `RaceInfo::race_ends_at_dt` (parsed in `reparse_dates` on AuthOk / RaceInfoUpdate), `FrameSnapshot` (memory reads cached for the current frame), `LeaderboardCache` (recomputed only when `leaderboard_version` bumps), pre-allocated `RenderBuffers`.
- Avoid per-frame heap allocations: reuse `String` buffers via `RenderBuffers` and `write!`, never `format!` into a fresh `String` if a buffer is already in scope. The exception is rare cosmetic UI text that only renders for a few seconds (e.g. countdown banners), where allocation cost is negligible.
- Memory reads from the game process are expensive: route them through `FrameSnapshot` so the same value is read at most once per frame.
- Use `profile_span!` around any new non-trivial block so Tracy can confirm the cost. If a change is plausibly a hotspot, validate with Tracy (see `docs/MOD_PROFILING.md`) before merging.

### Live page perf (web)

`raceStore` (`web/src/lib/stores/race.svelte.ts`) feeds every live surface (race, daily, overlays, cast) and receives a `player_update` about every second per playing runner, so a 90-player daily delivers several messages per second, each touching one runner. A message must cost O(changed runner), not O(field):

- `participants` is `$state.raw` and only ever replaced wholesale: never mutate a participant in place, and don't make it deep `$state` again (proxy reads dominated the profile).
- `raceStore.leaderboard` hands back the previous row object for a runner whose participant and gap are unchanged, and `leaderboard_update` keeps the unchanged participants' objects (`reuseIfUnchanged`). Key `{#each}` blocks by participant id so untouched rows skip the update.
- A derived that aggregates over the whole field recomputes on every tick unless it narrows its input first: see `pathParticipants` in `MetroDagFull.svelte`, which only changes when a zone history, current zone, color, name or the order does.

## Code Style

- **Python**: ruff (line-length 100, rules E/F/I/UP), mypy strict, async/await for all I/O
- **Frontend**: Prettier + ESLint, strict TypeScript, Svelte 5 runes (`$state`, `$derived`)
- **Rust**: Edition 2021, stable toolchain, MSVC only for builds

## Testing Notes

- Backend tests use SQLite via aiosqlite (no PostgreSQL setup needed). Fixtures in `server/tests/conftest.py`.
- Test databases never use a fixed path, so parallel runs in the same checkout do not collide: the app's lives in a temp directory of the run's own (`conftest.py`), and a file-backed one in a fixture goes in pytest's `tmp_path`.
- Frontend tests use Vitest, located in `web/src/lib/__tests__/`.
- pytest is configured with `asyncio_mode = "auto"` and 30s timeout per test.

### What to test (and what not to)

A test should fail when a real bug is introduced, not when the code under test is edited in a way that's also reflected in the test. Before adding a test, ask: "if this assertion fails, did something break, or did someone just change a value?"

Avoid these tautological patterns:

- **Mirror tests on constants/catalogs.** Re-asserting that `BADGES["x"].color == "#FFFFFF"` when the catalog literally defines it that way only catches "the constant changed", which is exactly what we want when we edit the catalog. Test invariants instead (uniqueness, derivation rules, structural constraints).
- **Framework default tests.** Asserting that a Pydantic field with `default=0` returns `0`, that an SQLAlchemy nullable column defaults to `None`, or that serde `#[serde(default)]` produces the declared default. Those exercise the framework, not our code. Backward-compat deserialization tests with a specific old-shape JSON payload are fine: they pin a wire contract.
- **Pure getter tests.** A test that calls `pos.pos()` and asserts it returns the `(x, y, z)` it was just constructed with tests nothing.
- **Round-trip-through-nothing tests.** Constructing an object with field `x = "foo"` then asserting `obj.x == "foo"` two lines later. Real round-trips go through DB constraints, serializers with edge cases, or schema validation.
- **Asset snapshot tests.** Asserting an SVG path's `d=` substring or a hardcoded HTML fragment that mirrors the template. They break on any cosmetic edit.
- **Mount-and-read-prop tests in Svelte.** Rendering a component with `text="Alice"` and asserting "Alice" appears just tests Svelte's `{#if}`. Test derived values, branches, or interactions.

What to keep: tests of computed values with edge cases (empty, zero, overflow, locale boundaries), tests of business rules combining multiple inputs, tests of invariants that aren't a single source line (e.g. "all sort_orders are unique"), and tests of error/edge paths (timeouts, 404s, malformed inputs).
