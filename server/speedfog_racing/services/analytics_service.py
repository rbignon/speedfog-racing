"""Analytics service: compute dashboard KPIs, weekly trends, heatmaps, and timezone data."""

from __future__ import annotations

import logging
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from speedfog_racing.models import (
    Participant,
    ParticipantStatus,
    Pool,
    Race,
    RaceStatus,
    RelayTeam,
    Seed,
    TrainingSession,
    TrainingSessionStatus,
    User,
)
from speedfog_racing.services.daily_streak_service import qualifies_for_streak_sql

logger = logging.getLogger(__name__)

# Window (in ISO weeks) of the public /stats overview and heatmap. The admin
# analytics dashboard keeps its own separate 12/26-week windows.
PUBLIC_STATS_WEEKS = 20


def _hour_to_bucket(hour: int) -> int:
    """Map an hour (0-23) to a heatmap row index (0-11).

    Buckets cover the full 24h day in 2-hour slices:
      row 0: 00-01   row 4: 08-09   row 8:  16-17
      row 1: 02-03   row 5: 10-11   row 9:  18-19
      row 2: 04-05   row 6: 12-13   row 10: 20-21
      row 3: 06-07   row 7: 14-15   row 11: 22-23
    """
    return hour // 2


def _iso_week_key(dt: datetime) -> tuple[int, int]:
    """Return (iso_year, iso_week) for the given datetime."""
    iso = dt.isocalendar()
    return (iso.year, iso.week)


def _build_week_list(now: datetime, count: int = 12) -> list[tuple[int, int]]:
    """Build a list of the last `count` ISO week keys, oldest first."""
    weeks: list[tuple[int, int]] = []
    current = now
    for _ in range(count):
        weeks.append(_iso_week_key(current))
        current -= timedelta(weeks=1)
    return list(reversed(weeks))


async def compute_analytics(db: AsyncSession, *, now: datetime | None = None) -> dict[str, Any]:
    """Compute all dashboard analytics data from the database.

    Returns a dict with keys: kpis, weekly, heatmaps, timezones.
    Uses Python-side aggregation to stay compatible with SQLite (test) and PostgreSQL (prod).
    ``now`` is injectable for tests.
    """
    now = now or datetime.now(tz=UTC)
    first_of_month = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    cutoff_30d = now - timedelta(days=30)
    # Weekly and heatmap sections look back 12 ISO weeks; use 13 weeks as
    # the load cutoff so week boundary rounding never excludes data.
    window_cutoff = now - timedelta(weeks=13)

    # ------------------------------------------------------------------
    # KPIs via aggregate queries (all-time counts, O(1) via index)
    # ------------------------------------------------------------------
    total_users = (await db.execute(select(func.count(User.id)))).scalar_one()
    new_users_this_month = (
        await db.execute(select(func.count(User.id)).where(User.created_at >= first_of_month))
    ).scalar_one()
    # Visitors: anyone the site saw (Twitch login or a logged-in race page),
    # played or not. The players KPI (anyone who played, seen on the site or
    # not) comes from the active-players series rows further down.
    visitors_30d = (
        await db.execute(select(func.count(User.id)).where(User.last_seen >= cutoff_30d))
    ).scalar_one()
    visitors_pct = round(visitors_30d / total_users * 100, 1) if total_users > 0 else 0.0

    # Daily races (daily_date IS NOT NULL) are excluded from admin analytics:
    # they are system-organized and would inflate counts and skew per-race
    # averages relative to community-organized racing activity. The audience
    # they reach is surfaced separately via ``total_daily_participants``,
    # the cumulative participant count summed across all daily races.
    total_races_finished = (
        await db.execute(
            select(func.count(Race.id)).where(
                Race.status == RaceStatus.FINISHED,
                Race.daily_date.is_(None),
            )
        )
    ).scalar_one()
    # SQL counterpart of qualifies_for_streak (see daily_streak_service).
    # Race status is not filtered: a still-running daily contributes its
    # already-qualified runners immediately.
    daily_qualified_filter = qualifies_for_streak_sql()
    total_daily_participants = (
        await db.execute(
            select(func.count(Participant.id))
            .join(Race, Race.id == Participant.race_id)
            .where(
                Race.daily_date.is_not(None),
                daily_qualified_filter,
            )
        )
    ).scalar_one()

    # Average participants across all finished races: GROUP BY in SQL,
    # average in Python (avoids dialect differences for AVG over counts).
    per_race_counts = (
        (
            await db.execute(
                select(func.count(Participant.id))
                .join(Race, Participant.race_id == Race.id)
                .where(Race.status == RaceStatus.FINISHED, Race.daily_date.is_(None))
                .group_by(Participant.race_id)
            )
        )
        .scalars()
        .all()
    )
    avg_participants = (
        round(sum(per_race_counts) / len(per_race_counts), 1) if per_race_counts else 0.0
    )

    total_solo = (await db.execute(select(func.count(TrainingSession.id)))).scalar_one()
    solo_finished = (
        await db.execute(
            select(func.count(TrainingSession.id)).where(
                TrainingSession.status == TrainingSessionStatus.FINISHED
            )
        )
    ).scalar_one()
    solo_abandoned = (
        await db.execute(
            select(func.count(TrainingSession.id)).where(
                TrainingSession.status == TrainingSessionStatus.ABANDONED
            )
        )
    ).scalar_one()
    denom = solo_finished + solo_abandoned
    solo_completion_pct = round(solo_finished / denom * 100, 1) if denom > 0 else 0.0

    # ------------------------------------------------------------------
    # Load windowed raw data for weekly / heatmap / timezone sections
    # ------------------------------------------------------------------
    users: list[User] = list(
        (
            await db.execute(
                select(User).where((User.created_at >= window_cutoff) | (User.timezone.isnot(None)))
            )
        )
        .scalars()
        .all()
    )
    races: list[Race] = list(
        (
            await db.execute(
                select(Race).where(
                    Race.started_at >= window_cutoff,
                    Race.daily_date.is_(None),
                )
            )
        )
        .scalars()
        .all()
    )
    training_sessions: list[TrainingSession] = list(
        (
            await db.execute(
                select(TrainingSession).where(TrainingSession.created_at >= window_cutoff)
            )
        )
        .scalars()
        .all()
    )

    # Per-daily-race qualified participant counts, restricted to the 13-week
    # window so the weekly bucketing has the rows it needs. Kept separate
    # from the ``races`` load above because that load filters out dailies
    # for the weekly races / ``avg_participants`` paths.
    daily_qualified_rows = (
        await db.execute(
            select(Race.started_at, func.count(Participant.id))
            .join(Participant, Participant.race_id == Race.id)
            .where(
                Race.daily_date.is_not(None),
                Race.started_at >= window_cutoff,
                daily_qualified_filter,
            )
            .group_by(Race.id, Race.started_at)
        )
    ).all()

    # Participant counts for the windowed races only
    race_ids_window = [r.id for r in races]
    race_participant_counts: dict[str, int] = {}
    if race_ids_window:
        windowed_counts = (
            await db.execute(
                select(Participant.race_id, func.count(Participant.id))
                .where(Participant.race_id.in_(race_ids_window))
                .group_by(Participant.race_id)
            )
        ).all()
        for race_id, count in windowed_counts:
            race_participant_counts[str(race_id)] = count

    kpis = {
        "total_users": total_users,
        "new_users_this_month": new_users_this_month,
        "visitors_30d": visitors_30d,
        "visitors_pct": visitors_pct,
        "total_races_finished": total_races_finished,
        "total_daily_participants": total_daily_participants,
        "avg_participants": avg_participants,
        "total_solo": total_solo,
        "solo_completion_pct": solo_completion_pct,
    }

    # ------------------------------------------------------------------
    # Weekly trends (last 12 ISO weeks)
    # ------------------------------------------------------------------
    week_keys = _build_week_list(now, 12)
    week_set = set(week_keys)

    # Build per-week counts
    week_new_users: dict[tuple[int, int], int] = {k: 0 for k in week_keys}
    week_races: dict[tuple[int, int], int] = {k: 0 for k in week_keys}
    week_race_participant_sum: dict[tuple[int, int], int] = {k: 0 for k in week_keys}
    week_race_count: dict[tuple[int, int], int] = {k: 0 for k in week_keys}
    week_solo: dict[tuple[int, int], int] = {k: 0 for k in week_keys}
    week_solo_finished: dict[tuple[int, int], int] = {k: 0 for k in week_keys}
    week_solo_abandoned: dict[tuple[int, int], int] = {k: 0 for k in week_keys}
    week_daily: dict[tuple[int, int], int] = {k: 0 for k in week_keys}

    for u in users:
        if u.created_at is not None:
            wk = _iso_week_key(_ensure_utc(u.created_at))
            if wk in week_set:
                week_new_users[wk] += 1

    for r in races:
        if r.started_at is not None and r.status in (RaceStatus.RUNNING, RaceStatus.FINISHED):
            wk = _iso_week_key(_ensure_utc(r.started_at))
            if wk in week_set:
                week_races[wk] += 1
                week_race_participant_sum[wk] += race_participant_counts.get(str(r.id), 0)
                week_race_count[wk] += 1

    for ts in training_sessions:
        if ts.created_at is not None:
            wk = _iso_week_key(_ensure_utc(ts.created_at))
            if wk in week_set:
                week_solo[wk] += 1
                if ts.status == TrainingSessionStatus.FINISHED:
                    week_solo_finished[wk] += 1
                elif ts.status == TrainingSessionStatus.ABANDONED:
                    week_solo_abandoned[wk] += 1

    for started_at, qualified_count in daily_qualified_rows:
        if started_at is None:
            continue
        wk = _iso_week_key(_ensure_utc(started_at))
        if wk in week_set:
            week_daily[wk] += qualified_count

    weekly = {
        "weeks": [f"W{wk[1]}" for wk in week_keys],
        "new_users": [week_new_users[wk] for wk in week_keys],
        "races": [week_races[wk] for wk in week_keys],
        "solo": [week_solo[wk] for wk in week_keys],
        "solo_finished": [week_solo_finished[wk] for wk in week_keys],
        "solo_abandoned": [week_solo_abandoned[wk] for wk in week_keys],
        "daily": [week_daily[wk] for wk in week_keys],
        "avg_participants": [
            round(week_race_participant_sum[wk] / week_race_count[wk], 1)
            if week_race_count[wk] > 0
            else 0.0
            for wk in week_keys
        ],
    }

    # ------------------------------------------------------------------
    # Active players per week (last 26 ISO weeks)
    # ------------------------------------------------------------------
    # Distinct users who actually played a daily, race, or solo in each
    # ISO week. This is a deeper, separate window from the 12-week
    # ``weekly`` section above, so it loads its own rows and keeps its own
    # week axis; the existing charts are unchanged. The same rows give the
    # 30-day players KPI, so the KPI and the series share one definition.
    active_week_keys = _build_week_list(now, 26)
    active_week_set = set(active_week_keys)
    active_window_cutoff = now - timedelta(weeks=27)
    week_active: dict[tuple[int, int], set[uuid.UUID]] = {k: set() for k in active_week_keys}
    players_30d: set[uuid.UUID] = set()

    # Daily and non-daily participations are one query: the only difference
    # between them (``daily_date``) is irrelevant to "did this user play",
    # and the qualification bar is identical. ``daily_qualified_filter`` is
    # reused here as the "actually played" predicate (zone_history >= 2).
    play_rows = (
        await db.execute(
            select(Participant.user_id, Race.started_at)
            .join(Race, Race.id == Participant.race_id)
            .where(
                Race.started_at >= active_window_cutoff,
                daily_qualified_filter,
            )
        )
    ).all()
    for user_id, started_at in play_rows:
        if user_id is None or started_at is None:
            continue
        played_at = _ensure_utc(started_at)
        wk = _iso_week_key(played_at)
        if wk in active_week_set:
            week_active[wk].add(user_id)
        if played_at >= cutoff_30d:
            players_30d.add(user_id)

    # Solo: creating a training session is itself a play action.
    solo_rows = (
        await db.execute(
            select(TrainingSession.user_id, TrainingSession.created_at).where(
                TrainingSession.created_at >= active_window_cutoff
            )
        )
    ).all()
    for user_id, created_at in solo_rows:
        if user_id is None or created_at is None:
            continue
        played_at = _ensure_utc(created_at)
        wk = _iso_week_key(played_at)
        if wk in active_week_set:
            week_active[wk].add(user_id)
        if played_at >= cutoff_30d:
            players_30d.add(user_id)

    kpis["active_players_30d"] = len(players_30d)
    kpis["active_players_pct"] = (
        round(len(players_30d) / total_users * 100, 1) if total_users > 0 else 0.0
    )

    active_users = {
        "weeks": [f"W{wk[1]}" for wk in active_week_keys],
        "counts": [len(week_active[wk]) for wk in active_week_keys],
    }

    # ------------------------------------------------------------------
    # Heatmaps (12 rows x 7 cols, UTC)
    # ------------------------------------------------------------------
    # row = 2-hour bucket (00-01 ... 22-23), col = weekday (0=Mon, 6=Sun)
    race_grid = [[0] * 7 for _ in range(12)]
    solo_grid = [[0] * 7 for _ in range(12)]

    # One count per participation that actually played, at the moment the
    # runner joined: the race start for those registered before it, their
    # own join time for late joiners. A long race with a late-join window
    # (an event qualifier) then spreads over when people really played
    # instead of piling up on its opening cell. A race opened before the
    # window still counts the runners who joined inside it. Same rule as
    # ``compute_public_heatmap``, whose docstring says why "played" is any
    # IGT recorded here rather than the zone count used above.
    race_player_rows = (
        await db.execute(
            select(Race.started_at, Participant.created_at)
            .join(Participant, Participant.race_id == Race.id)
            .where(
                Race.daily_date.is_(None),
                Race.status.in_([RaceStatus.RUNNING, RaceStatus.FINISHED]),
                or_(Race.started_at >= window_cutoff, Participant.created_at >= window_cutoff),
                Participant.igt_ms > 0,
            )
        )
    ).all()
    for started_at, joined_at in race_player_rows:
        if started_at is None:
            continue
        played = max(_ensure_utc(started_at), _ensure_utc(joined_at))
        race_grid[_hour_to_bucket(played.hour)][played.weekday()] += 1

    for ts in training_sessions:
        if ts.created_at is None:
            continue
        created = _ensure_utc(ts.created_at)
        bucket = _hour_to_bucket(created.hour)
        col = created.weekday()
        solo_grid[bucket][col] += 1

    heatmaps = {
        "race_players": race_grid,
        "solo": solo_grid,
    }

    # ------------------------------------------------------------------
    # Timezones
    # ------------------------------------------------------------------
    tz_counts: dict[str, int] = {}
    for u in users:
        if u.timezone:
            tz_counts[u.timezone] = tz_counts.get(u.timezone, 0) + 1

    tz_list: list[dict[str, int | str]] = []
    for tz_name, count in tz_counts.items():
        try:
            tz = ZoneInfo(tz_name)
            offset = datetime.now(tz).utcoffset()
            offset_minutes = int(offset.total_seconds() // 60) if offset is not None else 0
        except Exception:
            offset_minutes = 0
        tz_list.append({"timezone": tz_name, "offset_minutes": offset_minutes, "count": count})

    tz_list.sort(key=lambda x: int(x["offset_minutes"]))

    pool_usage = await _compute_pool_usage(db)
    top_organizers = await _compute_top_organizers(db)

    return {
        "kpis": kpis,
        "weekly": weekly,
        "active_users": active_users,
        "heatmaps": heatmaps,
        "timezones": tz_list,
        "pool_usage": pool_usage,
        "top_organizers": top_organizers,
    }


async def _compute_pool_usage(db: AsyncSession) -> list[dict[str, Any]]:
    """Aggregate runs per pool, site-wide.

    Races: one count per race (any status), so that each race weighs the same
    regardless of its number of participants. Training: sessions with status
    FINISHED or (ABANDONED and igt_ms > 0), matching the per-user pool-stats
    semantics. Training pool names are normalized by stripping the "training_"
    prefix so they merge with their race pool.
    """
    race_counts_q = await db.execute(
        select(Seed.pool_name, func.count(Race.id))
        .select_from(Race)
        .join(Seed, Race.seed_id == Seed.id)
        .where(Race.daily_date.is_(None))
        .group_by(Seed.pool_name)
    )
    race_counts: dict[str, int] = {row[0]: row[1] for row in race_counts_q.all()}

    training_counts_q = await db.execute(
        select(Seed.pool_name, func.count(TrainingSession.id))
        .select_from(TrainingSession)
        .join(Seed, TrainingSession.seed_id == Seed.id)
        .where(
            or_(
                TrainingSession.status == TrainingSessionStatus.FINISHED,
                (TrainingSession.status == TrainingSessionStatus.ABANDONED)
                & (TrainingSession.igt_ms > 0),
            ),
        )
        .group_by(Seed.pool_name)
    )
    training_counts: dict[str, int] = {}
    for raw_pool, count in training_counts_q.all():
        pool = raw_pool.removeprefix("training_")
        training_counts[pool] = training_counts.get(pool, 0) + count

    # Map each normalized pool name to its configured display name. Training
    # rows were merged onto their race pool name above, so the lookup keys off
    # the race pool. Missing entries (pool removed, or no display name in the
    # config) stay None; the frontend title-cases pool_name as a fallback.
    pool_configs_q = await db.execute(select(Pool.name, Pool.config))
    display_by_name: dict[str, str | None] = {
        name: (config or {}).get("name") for name, config in pool_configs_q.all()
    }

    all_pools = set(race_counts) | set(training_counts)
    entries: list[dict[str, Any]] = [
        {
            "pool_name": pool,
            "pool_display_name": display_by_name.get(pool),
            "race_runs": race_counts.get(pool, 0),
            "training_runs": training_counts.get(pool, 0),
            "total_runs": race_counts.get(pool, 0) + training_counts.get(pool, 0),
        }
        for pool in all_pools
    ]
    entries.sort(key=lambda e: (-int(e["total_runs"]), str(e["pool_name"])))
    return entries


async def _compute_top_organizers(db: AsyncSession, limit: int = 20) -> list[dict[str, Any]]:
    """Top organizers by count of finished races, with average participants.

    Participant count per race is computed in SQL, then averaged in Python to
    stay dialect-agnostic (SQLite test DB does not support AVG of subquery
    aggregates in a single statement the same way as PostgreSQL).
    """
    # race_id -> participant count, restricted to finished races
    per_race_q = await db.execute(
        select(Race.id, Race.organizer_id, func.count(Participant.id))
        .select_from(Race)
        .outerjoin(Participant, Participant.race_id == Race.id)
        .where(Race.status == RaceStatus.FINISHED, Race.daily_date.is_(None))
        .group_by(Race.id, Race.organizer_id)
    )
    per_organizer_counts: dict[uuid.UUID, list[int]] = {}
    for _race_id, organizer_id, participant_count in per_race_q.all():
        per_organizer_counts.setdefault(organizer_id, []).append(participant_count)

    if not per_organizer_counts:
        return []

    users_q = await db.execute(select(User).where(User.id.in_(list(per_organizer_counts.keys()))))
    users_by_id = {u.id: u for u in users_q.scalars().all()}

    entries: list[dict[str, Any]] = []
    for organizer_id, counts in per_organizer_counts.items():
        user = users_by_id.get(organizer_id)
        if user is None:
            logger.warning("Finished race organizer %s not found in users table", organizer_id)
            continue
        race_count = len(counts)
        avg_participants = round(sum(counts) / race_count, 1) if race_count > 0 else 0.0
        entries.append(
            {
                "user_id": str(user.id),
                "twitch_username": user.twitch_username,
                "twitch_display_name": user.twitch_display_name,
                "twitch_avatar_url": user.twitch_avatar_url,
                "race_count": race_count,
                "avg_participants": avg_participants,
            }
        )

    entries.sort(key=lambda e: (-e["race_count"], e["twitch_username"]))
    return entries[:limit]


def _ensure_utc(dt: datetime) -> datetime:
    """Ensure a datetime is UTC-aware. Treat naive datetimes as UTC."""
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


async def compute_public_overview(db: AsyncSession) -> dict[str, Any]:
    """Public /stats overview: community KPIs plus weekly trend series.

    Scope is public finished races, dailies included (community KPIs describe
    total racing activity). Active players are the exception: the KPI and its
    weekly series count people who played anything, private races and solo
    training included, mirroring the admin active-players KPI and series.
    Computed over PUBLIC_STATS_WEEKS ISO weeks.
    """
    now = datetime.now(UTC)
    week_keys = _build_week_list(now, PUBLIC_STATS_WEEKS)
    week_set = set(week_keys)
    window_cutoff = now - timedelta(weeks=PUBLIC_STATS_WEEKS + 1)

    public_finished = (Race.status == RaceStatus.FINISHED) & (Race.is_public == True)  # noqa: E712
    participated = or_(
        Participant.status == ParticipantStatus.FINISHED,
        (Participant.status == ParticipantStatus.ABANDONED) & (Participant.igt_ms > 0),
    )
    # A relay team is one run its members share, and each member's row carries
    # a copy of it: the deaths and the time are taken once, from the team.
    solo_run = Race.relay_team_size.is_(None)
    team_played = or_(
        RelayTeam.status == ParticipantStatus.FINISHED,
        (RelayTeam.status == ParticipantStatus.ABANDONED) & (RelayTeam.igt_ms > 0),
    )

    # --- KPIs (definitions of the former /stats/leaderboard block, active players aside) ---
    total_races = (
        await db.execute(select(func.count()).select_from(Race).where(public_finished))
    ).scalar() or 0

    total_deaths = (
        await db.execute(
            select(func.sum(Participant.death_count))
            .select_from(Participant)
            .join(Race, Participant.race_id == Race.id)
            .where(participated, public_finished, solo_run)
        )
    ).scalar() or 0

    total_igt_ms = (
        await db.execute(
            select(func.sum(Participant.igt_ms))
            .select_from(Participant)
            .join(Race, Participant.race_id == Race.id)
            .where(participated, public_finished, solo_run)
        )
    ).scalar() or 0

    team_deaths, team_igt_ms = (
        await db.execute(
            select(func.sum(RelayTeam.death_count), func.sum(RelayTeam.igt_ms))
            .select_from(RelayTeam)
            .join(Race, RelayTeam.race_id == Race.id)
            .where(team_played, public_finished)
        )
    ).one()
    total_deaths += team_deaths or 0
    total_igt_ms += team_igt_ms or 0

    # --- Weekly series (PUBLIC_STATS_WEEKS ISO weeks, oldest first) ---
    week_races: dict[tuple[int, int], int] = {k: 0 for k in week_keys}
    week_deaths: dict[tuple[int, int], int] = {k: 0 for k in week_keys}
    week_igt_ms: dict[tuple[int, int], int] = {k: 0 for k in week_keys}
    week_active: dict[tuple[int, int], set[uuid.UUID]] = {k: set() for k in week_keys}

    race_rows = (
        await db.execute(
            select(Race.started_at).where(public_finished, Race.started_at >= window_cutoff)
        )
    ).all()
    for (started_at,) in race_rows:
        if started_at is None:
            continue
        wk = _iso_week_key(_ensure_utc(started_at))
        if wk in week_set:
            week_races[wk] += 1

    part_rows = (
        await db.execute(
            select(
                Race.started_at,
                func.sum(Participant.death_count),
                func.sum(Participant.igt_ms),
            )
            .select_from(Participant)
            .join(Race, Participant.race_id == Race.id)
            .where(participated, public_finished, solo_run, Race.started_at >= window_cutoff)
            .group_by(Race.id, Race.started_at)
        )
    ).all()
    team_rows = (
        await db.execute(
            select(
                Race.started_at,
                func.sum(RelayTeam.death_count),
                func.sum(RelayTeam.igt_ms),
            )
            .select_from(RelayTeam)
            .join(Race, RelayTeam.race_id == Race.id)
            .where(team_played, public_finished, Race.started_at >= window_cutoff)
            .group_by(Race.id, Race.started_at)
        )
    ).all()
    for started_at, deaths, igt_ms in [*part_rows, *team_rows]:
        if started_at is None:
            continue
        wk = _iso_week_key(_ensure_utc(started_at))
        if wk in week_set:
            week_deaths[wk] += int(deaths or 0)
            week_igt_ms[wk] += int(igt_ms or 0)

    # Active players: qualified race participation or a training session,
    # same predicates as compute_analytics' active_users series. The same
    # rows give the 30-day KPI, so the tile's value and sparkline agree.
    # Loading from the earlier of the two cutoffs keeps the KPI whole
    # whatever PUBLIC_STATS_WEEKS is.
    cutoff_30d = now - timedelta(days=30)
    play_cutoff = min(window_cutoff, cutoff_30d)
    players_30d: set[uuid.UUID] = set()
    play_rows = (
        await db.execute(
            select(Participant.user_id, Race.started_at)
            .join(Race, Race.id == Participant.race_id)
            .where(Race.started_at >= play_cutoff, qualifies_for_streak_sql())
        )
    ).all()
    for user_id, started_at in play_rows:
        if user_id is None or started_at is None:
            continue
        played_at = _ensure_utc(started_at)
        wk = _iso_week_key(played_at)
        if wk in week_set:
            week_active[wk].add(user_id)
        if played_at >= cutoff_30d:
            players_30d.add(user_id)

    solo_rows = (
        await db.execute(
            select(TrainingSession.user_id, TrainingSession.created_at).where(
                TrainingSession.created_at >= play_cutoff
            )
        )
    ).all()
    for user_id, created_at in solo_rows:
        if user_id is None or created_at is None:
            continue
        played_at = _ensure_utc(created_at)
        wk = _iso_week_key(played_at)
        if wk in week_set:
            week_active[wk].add(user_id)
        if played_at >= cutoff_30d:
            players_30d.add(user_id)

    return {
        "kpis": {
            "total_races": total_races,
            "active_players": len(players_30d),
            "total_deaths": int(total_deaths),
            "hours_raced": round(total_igt_ms / 3_600_000, 1),
        },
        "weekly": {
            "weeks": [f"W{wk[1]}" for wk in week_keys],
            "races": [week_races[wk] for wk in week_keys],
            "active_users": [len(week_active[wk]) for wk in week_keys],
            "deaths": [week_deaths[wk] for wk in week_keys],
            "hours": [round(week_igt_ms[wk] / 3_600_000, 1) for wk in week_keys],
        },
    }


async def compute_public_heatmap(
    db: AsyncSession, tz_name: str | None, *, now: datetime | None = None
) -> dict[str, Any]:
    """Public activity heatmap: 12 rows (2-hour buckets) x 7 columns (Mon-Sun).

    Counts every race participation that actually played (public and
    private, dailies included; anonymous aggregate), and training sessions
    (at created_at), over the last ``PUBLIC_STATS_WEEKS`` ISO weeks. A race
    participation counts once, at the moment the runner joined: the race
    start for those registered before it, their own join time for late
    joiners. A long race with a late-join window (an event qualifier, a
    Daily Seed whose started_at is the synthetic 08:00 UTC rotation time)
    then spreads over when people really played instead of piling up on its
    opening cell. "Actually played" means any IGT recorded (``igt_ms > 0``):
    no-shows count nothing, abandons after playing count. It is a column
    check rather than the ``qualifies_for_streak`` zone count, which would
    parse every participant's zone history (an order of magnitude slower on
    a query recomputed per requested timezone) for a few runs of difference.

    Each event's UTC timestamp is converted to ``tz_name`` before bucketing,
    so a window spanning a DST change buckets every event at its true local
    hour (the reason this is server-side rather than a client grid rotation).
    Invalid or missing tz falls back to UTC. ``now`` is injectable for tests.
    """
    try:
        tz = ZoneInfo(tz_name) if tz_name else UTC
        resolved = tz_name if tz_name else "UTC"
    except Exception:
        tz = UTC
        resolved = "UTC"

    now_utc = now or datetime.now(UTC)
    week_set = set(_build_week_list(now_utc, PUBLIC_STATS_WEEKS))
    window_cutoff = now_utc - timedelta(weeks=PUBLIC_STATS_WEEKS + 1)

    grid = [[0] * 7 for _ in range(12)]

    def add(dt_utc: datetime, weight: int) -> None:
        if _iso_week_key(dt_utc) not in week_set:
            return
        local = dt_utc.astimezone(tz)
        grid[_hour_to_bucket(local.hour)][local.weekday()] += weight

    # A race opened before the window still counts the runners who joined
    # inside it.
    race_rows = (
        await db.execute(
            select(Race.started_at, Participant.created_at)
            .join(Participant, Participant.race_id == Race.id)
            .where(
                Race.status.in_([RaceStatus.RUNNING, RaceStatus.FINISHED]),
                or_(Race.started_at >= window_cutoff, Participant.created_at >= window_cutoff),
                Participant.igt_ms > 0,
            )
        )
    ).all()
    for started_at, joined_at in race_rows:
        if started_at is None:
            continue
        add(max(_ensure_utc(started_at), _ensure_utc(joined_at)), 1)

    solo_rows = (
        await db.execute(
            select(TrainingSession.created_at).where(TrainingSession.created_at >= window_cutoff)
        )
    ).all()
    for (created_at,) in solo_rows:
        if created_at is None:
            continue
        add(_ensure_utc(created_at), 1)

    return {"timezone": resolved, "grid": grid, "weeks": PUBLIC_STATS_WEEKS}
