# Deployment: VPS with nginx/systemd

The frontend is built locally and uploaded to the server. The server only needs Python and system packages.

## Prerequisites

**Dev machine (local):**

- Node.js 20+ with npm

**VPS (remote):**

- Debian/Ubuntu with root access
- PostgreSQL installed and running
- nginx installed
- Python 3.11+ (`sudo apt install python3 python3-venv`)
- Emoji and CJK fonts for the share card images (`sudo apt install fonts-noto-color-emoji fonts-noto-cjk`): the server rasterizes them with its bundled latin faces and falls back to the system fonts for any other glyph, so without these packages an emoji or a CJK name renders as boxes. `deploy.sh` warns when either is missing. Installing them later needs no restart, but the PNGs already cached under `OG_CACHE_DIR` keep their boxes until the next `_TEMPLATE_VERSION` bump (or until the cache is cleared).
- A domain pointing to the VPS

## Initial Setup (on the VPS)

### 1. System user and directories

```bash
sudo useradd -r -d /opt/speedfog-racing -s /usr/sbin/nologin speedfog
sudo usermod -aG speedfog rom1  # Allow deploy user to write app files
sudo mkdir -p /opt/speedfog-racing/server /opt/speedfog-racing/web-build
sudo mkdir -p /data/SpeedFog/racing/seeds/standard /data/SpeedFog/racing/seed_packs
sudo chown -R speedfog:speedfog /opt/speedfog-racing /data/SpeedFog
sudo chmod -R g+w /opt/speedfog-racing/server /opt/speedfog-racing/web-build
sudo chmod g+s /opt/speedfog-racing/server /opt/speedfog-racing/web-build  # setgid: new files inherit group
```

### 2. Configure environment

```bash
sudo cp deploy/.env.example /opt/speedfog-racing/server/.env
sudo editor /opt/speedfog-racing/server/.env  # Fill in all values
sudo chmod 600 /opt/speedfog-racing/server/.env
sudo chown speedfog:speedfog /opt/speedfog-racing/server/.env
```

Generate a secret key:

```bash
python3 -c "import secrets; print(secrets.token_urlsafe(32))"
```

### 3. Database

```bash
sudo -u postgres createuser speedfog
sudo -u postgres createdb -O speedfog speedfog_racing
# Set the password to match DATABASE_URL in .env
sudo -u postgres psql -c "ALTER USER speedfog PASSWORD 'CHANGEME';"
```

### 4. Initial deploy

Release the mod first with `deploy/deploy-mod.sh` (see [Releasing a mod build](#releasing-a-mod-build) below): the deploy script refuses a server without one. Then run the deploy script from your dev machine (see [Updating](#updating) below). It will upload the server code, build and upload the frontend, install dependencies, and run migrations.

### 5. Copy seed files

Copy your seed pool JSON files into `/data/SpeedFog/racing/seeds/standard/`.

### 6. systemd service

```bash
sudo cp /opt/speedfog-racing/deploy/speedfog-racing.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now speedfog-racing
sudo journalctl -u speedfog-racing -f  # Check logs
```

### 7. nginx + TLS

```bash
sudo ln -s /opt/speedfog-racing/deploy/speedfog-racing.nginx.conf /etc/nginx/sites-enabled/
sudo nginx -t && sudo systemctl reload nginx

# TLS with Let's Encrypt
sudo certbot --nginx -d racing.speedfog.example
```

After certbot succeeds, uncomment the HTTPS server block in the nginx config and remove the HTTP block contents (keep only the redirect).

### 8. Twitch OAuth

Update your [Twitch app](https://dev.twitch.tv/console/apps) OAuth redirect URL to match `TWITCH_REDIRECT_URI` in `.env`.

## Updating

From your dev machine, at the repo root:

```bash
./deploy/deploy.sh
```

The script:

1. Checks that the server has a mod DLL (see below), and stops otherwise
2. Builds the SvelteKit frontend locally
3. Uploads the build archive via scp
4. Syncs the git-tracked server files via rsync, as they are in the working tree: untracked local files are not sent (a new file must be `git add`ed to ship, and the script lists the untracked ones it leaves out), and files deleted or untracked locally are removed from the server, except its `.venv`, `.env` and caches
5. Installs/updates Python dependencies on the VPS, with the server package installed editable (`pip install -e .`) so the console scripts (`[project.scripts]` in `server/pyproject.toml`, e.g. `speedfog-scan-seeds`) run the synced code and find `server/data/`
6. Runs database migrations
7. Swaps the frontend build atomically
8. Restarts the service and checks health

It never changes the mod.

## Releasing a mod build

Seed zips do not carry the mod: the server appends the DLL at `MOD_DLL_PATH`
(default `/opt/speedfog-racing/mod/speedfog_racing.dll`) to every seed pack at
download, whatever the seed's generation date. A mod release is therefore:

```bash
./tools/download-mod.sh     # master's latest Windows build into tools/assets/
./deploy/deploy-mod.sh      # installs it on the VPS
```

`download-mod.sh` takes the newest run of this repository's master (a push or
a manual run, never a pull request) and refuses it while it is still running
or when it did not succeed, rather than falling back to an older build: wait
for it, or pass the run id of the build to ship (`./tools/download-mod.sh
<run-id>`). It reads the run list unfiltered, since GitHub's status filter can
leave out a recently finished run.

`deploy-mod.sh` refuses an empty file and a DLL that does not carry the
checkout's mod version (the `[package]` version of `mod/Cargo.toml`, which the
DLL embeds between NULs as `speedfog-racing-mod-v<version>`, `VERSION_MARKER`
in `mod/src/lib.rs`): a stale `tools/assets/` copy or an older download never
reaches every pack. The check reads that marker, not the bare version string,
which the linker may fuse with a neighbouring literal; a build from before the
marker has none and is refused. It prints the version it ships (and the hash it
replaces), does nothing when the server already runs that exact build, and
swaps the file atomically (written beside it, then renamed over it). No
restart: the server notices the new file on the next download. Players get the
build on their next download, so avoid releasing during an event, and never
ship a build older than the one running. If the file goes missing, pack
downloads answer 503 until it is back.

### Order and rollback

The pools no longer bundle the DLL either, so a seed generated by the current
`tools/generate_pool.py` only works on a server that appends it:

- First rollout: `deploy/deploy-mod.sh`, then `deploy/deploy.sh` (it refuses a
  server without a mod DLL), then `deploy/deploy-seeds.sh` (it refuses a server
  that does not append the DLL, before generating anything).
- Rollback: once such seeds are on the VPS, never roll the server back past the
  change that appends the DLL: their packs would ship without a mod.
- Ranked solo runs: a Speedrun or Set Seed solo session refuses a mod below
  protocol 1.9 (`RANKED_SOLO_MIN_PROTOCOL` in
  `server/speedfog_racing/websocket/schemas.py`). Before shipping a server
  with that gate, install with `deploy/deploy-mod.sh` a DLL that speaks
  protocol 1.9 or newer (`PROTOCOL_VERSION` in `mod/src/core/protocol.rs` of
  the build): with an older DLL at `MOD_DLL_PATH`, every ranked solo run is
  refused, even after the player downloads the pack again. The file does not
  show its protocol, only its crate version: release that mod with a version
  bump (`mod/Cargo.toml`, then master's build), so that `deploy-mod.sh` tells
  it from the protocol 1.8 build of the same number.
- LiveSplit: the site's "LiveSplit splits" buttons need a mod that drives
  LiveSplit, one speaking protocol 1.10 or newer (`PROTOCOL_VERSION` in
  `mod/src/core/protocol.rs` of the build). Install such a DLL with
  `deploy/deploy-mod.sh` before, or together with, the `deploy/deploy.sh`
  that ships the buttons: with an older DLL, players download splits that
  nothing drives. No gate enforces it (older mods ignore the new fields).
  The file shows only its crate version, as the ranked solo runs note above
  says.
- Seen seeds (migration `168e976c9a4a`, adds `races.seed_played`): races reset
  back to SETUP before this deploy get `seed_played = false`, so their played
  seed would turn SEEN on a reroll or deletion, and a community one would count
  on the Speedrun boards once run again. Before deploying, list the
  candidates with
  `SELECT id, name FROM races WHERE status = 'SETUP' AND seeds_released_at IS NOT NULL AND started_at IS NULL;`
  (a never-started race with released seeds matches too: keep the ones that
  were reset after a start), and after the migration run
  `UPDATE races SET seed_played = true WHERE id IN (...)` for the reset ones.
- Speedrun Discord channel: from this deploy, speedrun and Set Seed races
  stop pinging `@Runner`, post only their creation (no started or finished
  post, no Discord or events.malenia.win calendar event) and, with their records, post to
  `DISCORD_SPEEDRUN_WEBHOOK_URL` (the main webhook while it is unset). Records
  can have a channel of their own, `DISCORD_RECORDS_WEBHOOK_URL` (the speedrun
  webhook while it is unset). Create the channels and their webhooks and set
  the variables in the server's `.env` before deploying to have them apart from
  day one.
- Race items (protocol 1.13): install a DLL that speaks protocol 1.13 with
  `deploy/deploy-mod.sh` together with the server (`deploy/deploy.sh`), while
  no items race is running. An items race refuses a mod below 1.13 at auth
  (`RACE_ITEMS_MIN_PROTOCOL` in `server/speedfog_racing/websocket/schemas.py`);
  older mods keep working on every other race, which sends an empty
  `race_item_catalog` (`{}`) they parse as no catalog. The file shows only its
  crate version, as the ranked solo runs note above says: release that mod
  with a version bump (`mod/Cargo.toml`, then master's build), so that
  `deploy-mod.sh` tells it from the 1.12 build of the same number. A leftover
  `RACE_ITEMS_WEIGHTS` in the production `.env` is now ignored: port any
  tuning to `RACE_ITEMS_TIER_WEIGHTS` (see "Server settings" in
  `docs/RACE_ITEMS.md`). Since protocol 1.18 the Mini is gone and the Lightning
  shrinks: rename a `RACE_ITEMS_MINI_SCALE_PCT` in that `.env` to
  `RACE_ITEMS_LIGHTNING_SCALE_PCT` (the old name is ignored without a word,
  the Lightning then shrinks to 50%), and drop `mini` from a
  `RACE_ITEMS_TIER_WEIGHTS` override (it is only warned about at startup). The migration `24e50b1ae2f9` clears `race_items` on
  the seeds older than graph.json 4.12, so items races draw none of them:
  regenerate the `experimental` pool with the current generator, after a full
  `tools/bootstrap.py` run in the speedfog repo (it republishes both C#
  writers), and scan it (`deploy/deploy-seeds.sh --pool experimental`
  generates, uploads and scans).
- `tools/pools/_base.toml` enables the speedfog `[plugin.relay]` plugin, so every
  pool regenerated afterwards carries the `relay` block of graph.json 4.16 (the
  block a relay seed needs, `docs/RELAY.md`, "Seeds"; a 4.15 block is not one).
  Regenerating needs speedfog at graph.json 4.16 or later on the generation host
  and a republished FogModWrapper (`dotnet publish`, or the speedfog bootstrap
  without `--no-refresh`). Seeds generated before stay valid and simply cannot
  host a relay race. Upload and scan the regenerated pools only once this
  release serves (`deploy/deploy.sh` before `deploy/deploy-seeds.sh`; generating
  them earlier is fine): an older server sends a seed's whole graph to every
  spectator, the `relay` block and its boss loot table included, where this
  release leaves the block out of every graph it sends to a browser
  (`without_relay` in `server/speedfog_racing/services/relay.py`).
- Relay races stay off until `RELAY_RACES_ENABLED=true` is in the production
  `.env` (`docs/RELAY.md`, "Rules" and "Before enabling relay races").
- The relay migrations (`5b9c2e7a4d13` to `fc65bff7c839`) run while the previous
  release still serves, as every deploy's do. The first one holds `seeds` locked
  for a few seconds while it reads every graph (requests on a seed wait, none
  fails). Each migration commits on its own (`transaction_per_migration` in
  `server/alembic/env.py`): run as one transaction, that lock met the next
  migration's lock on `races` and deadlocked against a request reading a race and
  its seed, and PostgreSQL aborted the migration. This holds for every chain
  from now on, downgrades included: one that fails midway leaves the steps before
  it applied, and running it again goes on from there. A migration that alters
  two busy tables (`c6e1a8d3f205`: `races`, then `participants`) can still
  deadlock with requests that read them the other way round, as the mods'
  reports do: PostgreSQL then aborts those requests, not the migration (measured
  on a copy of production data under such traffic: the migration passed five
  times out of five, a handful of requests failing each time). Deploy outside a
  running race, as the restart drops every socket anyway.
- Rolling the server back to an older checkout takes the newer migrations down
  first, while the newer code is still on the VPS: an older checkout lacks
  their files, so its `deploy.sh` stops at `alembic upgrade head` on a database
  it cannot place. The target is the older checkout's own head (in that
  checkout, `cd server && uv run alembic heads`). On the VPS, take a dump
  (`sudo -u postgres pg_dump -Fc speedfog_racing > ~/pre-rollback.dump`), stop
  the service (`sudo systemctl stop speedfog-racing`: the newer code would
  answer 500s on the dropped columns), then
  `cd /opt/speedfog-racing/server && sudo -H -u speedfog .venv/bin/alembic downgrade <target>`,
  and deploy the older checkout (its restart starts the service again). What
  the downgrade drops, for good, depends on how far back it goes:
  - To master before relay races (`63733318`, pushed on 2026-11-29): the target
    is `24e50b1ae2f9`, five migrations down. Gone are the relay teams (their
    progress and their baton), every runner's team, zone count, fresh-save flag
    and save token, and every race's relay settings. The relay races already
    created stay as rows, and nothing tells them apart any more: list them
    before the downgrade
    (`SELECT id, name FROM races WHERE relay_team_size IS NOT NULL;`). The older
    code reads them as ordinary races, their runners as solo participants, no
    longer marked unranked. The members of a finished team who played each carry
    the team's time as their own finish, so they count as solo finishers
    wherever a race's finishers do: the community stats and, when the race meets
    their other conditions, the Speedrun boards (read from the code: the run
    below looked at no board). Deploying the relay release again does not undo
    that: it brings the table and the columns back empty, so those races stay
    ordinary. It does find the relay seeds again (`seeds.relay` is recomputed
    from the graphs); until then the older code sends the `relay` block of those
    seeds to spectators (the pool note above). Run on 2026-12-02 on a copy of
    the production data of 2026-11-22, upgraded and given a running and a
    finished relay race: the five downgrades pass, the schema is the one before
    the upgrade, no race, participant or seed row is lost, that checkout's
    `alembic upgrade head` then has nothing to do, and a sample of its read
    endpoints answers without a server error.
  - To master before the speedrun release: the target is `99ed26786aea`, twenty
    migrations down, the five above included, and rebuilding the seed status
    type locks `seeds`. Besides the above it drops (deploying the release again
    brings them back empty, every race and solo session `normal`): the race and
    solo session modes, the seed protections and Set Seed exclusions, the
    speedrun floors, the ranked solo runs' cheat detections (`debug_flags`), IGT
    tracking and invalidations, and the races' seed bookkeeping (`seed_played`,
    `seed_was_seen`, `rerolled_seed_ids`, `rerolled_without_report`). It turns
    SEEN seeds back into CONSUMED ones (older code raises a `LookupError` on the
    SEEN value, which breaks `/api/pools` and the admin pool list) and brings
    `races.exclude_from_stats` back. That list was written when the speedrun
    release was the newest: the seven migrations between it and relay races
    (the trusted role, the daily freeze cap, the solo reset count and the four
    of race items) go down too, and what they drop is not listed here. It is
    only safe while no DLL-less seed is on the VPS (see the rollback note
    above).

## Site announcement

To show a banner on every page (game patch warnings, maintenance...), set
`ANNOUNCEMENT` (and optionally `ANNOUNCEMENT_URL`, whose link reads "Read
more" unless `ANNOUNCEMENT_LINK_TEXT` says otherwise) in `.env` on the VPS and
`sudo systemctl restart speedfog-racing`. No deploy needed; open tabs pick it
up within 15 minutes. Comment the variables out and restart to remove it.

## Event loop monitor

The server is a single uvicorn process on one asyncio event loop: a coroutine
that computes without awaiting, or a full garbage collection over a large
heap, freezes every request and WebSocket at once. `services/loop_monitor.py`
logs both (logger `speedfog_racing.services.loop_monitor`):

- `GC pause: generation=2 duration=870 ms collected=...` (WARNING): one
  collection took 250 ms or more.
- `Event loop lag: 910 ms (gc 870 ms)` (WARNING): a 0.1 s probe woke up 250 ms
  or more late; `gc` is the collection time spent while it waited. When `gc`
  covers most of the lag, the collector froze the loop (possibly through
  several pauses, each under the threshold). Otherwise something held the
  loop or the GIL: a coroutine computing without awaiting, or a long C call
  in any thread. Profile it with `py-spy record`, which samples all threads.
  The lag can undercount a freeze by up to the probe interval.
- An INFO summary every minute, for the whole window: collections per
  generation, total and longest GC pause, longest lag, slow probes, and the
  process RSS. A steadily growing `rss` across a day points at a leak.

```text
Event loop: gc gen0=... gen1=... gen2=... total=... ms max=... ms, lag max=... ms slow=..., rss=... MB
```

```bash
sudo journalctl -u speedfog-racing --since "1 hour ago" | grep -E "GC pause|Event loop"
```

Sampling profilers do not show the collector itself: on Python 3.13, py-spy
charges a collection to the line right after the allocation that triggered it,
usually `raw_decode (json/decoder.py)`. Read these logs before concluding that
JSON decoding is slow.

The lifespan also tunes the collector for the server's lifetime (`tuned_gc` in
the same module, logged once at startup as `GC tuned: ...`): what startup
allocated is frozen out of the collections, and the youngest generation is
collected every `GC_GEN0_THRESHOLD` net allocations of GC-tracked objects
(50,000 by default, `0` keeps the interpreter's 2,000), so most objects
allocated for a single message die before being promoted toward the full
collections. To judge a threshold, compare the summary lines before and after:
fewer `gen2` collections and a lower `total` are the goal, but young
collections get longer (they show in `max` without reaching the WARNING
threshold), `gen1` should drop too, and `rss` may grow a little since garbage
lives longer.

## Files

| File                         | Purpose                                                   |
| ---------------------------- | --------------------------------------------------------- |
| `speedfog-racing.service`    | systemd unit, runs uvicorn on `127.0.0.1:8000`            |
| `speedfog-racing.nginx.conf` | nginx site config, static frontend + API/WS reverse proxy |
| `.env.example`               | Production environment variable template                  |
| `deploy.sh`                  | One-command deploy script (run from dev machine)          |
| `deploy-mod.sh`              | Mod release: installs the DLL seed packs carry            |

## Continuous Integration

GitHub Actions run on pushes to `master` and on pull requests touching the matching component:

- `Server CI` (`.github/workflows/ci-server.yml`): ruff lint + format check, mypy, pytest (SQLite), and an `alembic upgrade head` run against a PostgreSQL 16 service container to validate the migration chain.
- `Web CI` (`.github/workflows/ci-web.yml`): svelte-check, prettier check, vitest, production build. ESLint is not part of CI yet (deferred error baseline).
- `Build Mod (Windows)` (`.github/workflows/build-mod.yml`): cargo test --lib + release DLL artifact.

CI does not deploy anything; deployment stays manual via `deploy/deploy.sh`.

## Secrets Rotation

### Rotating SECRET_KEY

Rotating the secret key invalidates all existing user sessions (API tokens remain valid since they're stored in the database, not derived from the key).

```bash
# Generate a new key
python3 -c "import secrets; print(secrets.token_urlsafe(32))"

# Update the .env file
sudo editor /opt/speedfog-racing/server/.env  # Replace SECRET_KEY value

# Restart the service
sudo systemctl restart speedfog-racing
```

### Rotating user API tokens

Individual user tokens can be rotated via the logout endpoint (`POST /api/auth/logout`), which regenerates the user's `api_token`. There is currently no bulk rotation mechanism. If the database is compromised, manually update tokens:

```bash
sudo -u postgres psql speedfog_racing -c "
  UPDATE users SET api_token = encode(gen_random_bytes(32), 'base64');"
sudo systemctl restart speedfog-racing
```

### Rotating Twitch OAuth credentials

1. Regenerate the client secret in the [Twitch Developer Console](https://dev.twitch.tv/console/apps)
2. Update `TWITCH_CLIENT_SECRET` in `/opt/speedfog-racing/server/.env`
3. Restart: `sudo systemctl restart speedfog-racing`

## Useful Commands

```bash
# Logs
sudo journalctl -u speedfog-racing -f
sudo journalctl -u speedfog-racing --since "10 min ago"

# Service
sudo systemctl status speedfog-racing
sudo systemctl restart speedfog-racing

# Health check
curl http://127.0.0.1:8000/health

# nginx
sudo nginx -t
sudo systemctl reload nginx
```
