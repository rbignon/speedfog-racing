"""Race lifecycle helpers (auto-finish, abandon)."""

import asyncio
import logging
import uuid
from collections import defaultdict
from datetime import UTC, datetime, timedelta

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from speedfog_racing.models import (
    TERMINAL_PARTICIPANT_STATUSES,
    ChatChannel,
    Participant,
    ParticipantStatus,
    Race,
    RaceStatus,
)

# `rewards.service` imports back into `services.stats_service`; importing it at
# module top would re-enter `services/__init__.py` mid-load and crash anything
# that loads `rewards.service` first (e.g. the backfill CLI). We import lazily
# inside the two call sites instead.
from speedfog_racing.services.relay import (
    RelayTeamRow,
    abandon_team,
    leaderboard_entries,
    lock_race_teams,
)
from speedfog_racing.services.stats_service import recompute_traits_for_race_async

logger = logging.getLogger(__name__)


async def mark_participant_ready(db: AsyncSession, participant_id: uuid.UUID) -> bool:
    """Move a REGISTERED participant to READY; the caller commits.

    Guarded on the status: a runner who went out meanwhile (the no-show rule, a
    removal, a disqualification) stays out. The ORM update also moves a loaded
    row. Returns whether the participant moved.
    """
    result = await db.execute(
        update(Participant)
        .where(
            Participant.id == participant_id,
            Participant.status == ParticipantStatus.REGISTERED,
        )
        .values(status=ParticipantStatus.READY)
    )
    return bool(result.rowcount)  # type: ignore[attr-defined]


async def check_race_auto_finish(db: AsyncSession, race: Race) -> bool:
    """Transition race to FINISHED once every participant is in a terminal status.

    Uses optimistic locking (version column) to handle concurrent updates.
    Returns True if the race was transitioned.

    If the race has a late_join_window, auto-finish is held off until the
    window has elapsed, so a late-joiner can still enter even when every
    currently-registered participant has finished. The hard_close_loop is
    responsible for re-running this check once the window expires.

    Requires: race.participants must be eagerly loaded.
    """
    all_done = all(p.status in TERMINAL_PARTICIPANT_STATUSES for p in race.participants)
    if not all_done:
        return False

    now = datetime.now(UTC)

    if race.late_join_window_minutes is not None and race.started_at is not None:
        started_at = race.started_at
        if started_at.tzinfo is None:
            started_at = started_at.replace(tzinfo=UTC)
        if now < started_at + timedelta(minutes=race.late_join_window_minutes):
            return False

    result = await db.execute(
        update(Race)
        .where(
            Race.id == race.id,
            Race.status == RaceStatus.RUNNING,
            Race.version == race.version,
        )
        .values(status=RaceStatus.FINISHED, version=race.version + 1, finished_at=now)
    )
    if result.rowcount == 0:  # type: ignore[attr-defined]
        logger.warning("Race %s already transitioned (concurrent update)", race.id)
        await db.commit()
        return False

    race.status = RaceStatus.FINISHED
    race.version += 1
    race.finished_at = now
    await db.commit()

    logger.info("Race %s auto-finished (all participants done)", race.id)

    from speedfog_racing.rewards.service import RewardsService  # noqa: PLC0415

    rewards_svc = RewardsService(db)
    await rewards_svc.grant_race_win_rewards(race)
    for p in race.participants:
        if p.status == ParticipantStatus.FINISHED:
            await rewards_svc.check_finish_reward_milestones(p.user_id)
    await db.commit()
    # Trait recomputation rescans each finisher's full race history, so
    # run it in the background to keep the request/tick responsive.
    task = asyncio.create_task(recompute_traits_for_race_async(race.id))
    task.add_done_callback(lambda t: t.exception() if not t.cancelled() else None)

    return True


async def _put_relay_teams_out(db: AsyncSession, race: Race) -> set[uuid.UUID]:
    """A relay race's forced end: every team neither finished nor out is out
    (ABANDONED), its result copied onto its members (``abandon_team``).

    The team rows are locked first (``lock_race_teams``), then read again with
    the members, before any member row is written: the order of every relay
    write to both, and a team that finished since the race was loaded keeps
    its finish. Returns the teams put out.
    """
    teams = await lock_race_teams(db, race.id)
    await db.execute(
        select(Participant)
        .where(Participant.race_id == race.id)
        .options(selectinload(Participant.user))
        .execution_options(populate_existing=True)
    )
    members: dict[uuid.UUID, list[Participant]] = defaultdict(list)
    for p in race.participants:
        if p.relay_team_id is not None:
            members[p.relay_team_id].append(p)
    out: set[uuid.UUID] = set()
    for team in teams:
        if team.status not in TERMINAL_PARTICIPANT_STATUSES:
            abandon_team(team, members[team.id])
            out.add(team.id)
    return out


async def finalize_race(
    db: AsyncSession,
    race: Race,
    *,
    forced: bool = False,
) -> None:
    """End-of-race pipeline shared by manual force-finish and hard-close loop.

    Caller must have loaded race with participants and casters, and must have
    already transitioned race.status to FINISHED (with finished_at set) and
    committed the transition.

    finalize_race then:
    - on a relay race, puts every team not finished or out out (ABANDONED),
      its result copied onto its members, and tells its mods (``relay_update``)
    - marks any non-terminal participant (REGISTERED, READY, PLAYING) as ABANDONED
    - posts the public chat "race has finished" message
    - triggers victory rewards and trait recomputation (background)
    - broadcasts leaderboard + race_state + race_status + chat
    - fires Discord notifications

    No per-connection participant_status refresh is needed here: once the
    race is FINISHED the chat-access predicate short-circuits to True for
    everyone, so the cached connection state is no longer consulted.

    Caller must also have eagerly loaded ``race.seed`` so the leaderboard
    broadcast can ship the graph_json mods need for layer naming.
    """
    from speedfog_racing.discord import fire_race_finished_notifications
    from speedfog_racing.websocket.race.manager import manager
    from speedfog_racing.websocket.race.relay import send_row_relay_updates
    from speedfog_racing.websocket.race.spectator import broadcast_race_state_update
    from speedfog_racing.websocket.schemas import persist_system_chat

    assert race.status == RaceStatus.FINISHED, "finalize_race: race must be FINISHED already"

    teams_out = await _put_relay_teams_out(db, race) if race.is_relay else set()

    # Late-joiners who never connected stay REGISTERED; players who set ready but
    # never started stay READY. Both must be moved to ABANDONED so the race
    # leaves no participant in a non-terminal status after FINISHED.
    non_terminal = {
        ParticipantStatus.REGISTERED,
        ParticipantStatus.READY,
        ParticipantStatus.PLAYING,
    }
    for p in race.participants:
        if p.status in non_terminal:
            p.status = ParticipantStatus.ABANDONED

    finished_msg = (
        "The daily seed is over." if race.daily_date is not None else "The race has finished."
    )
    finished_public_json = await persist_system_chat(db, race.id, ChatChannel.PUBLIC, finished_msg)
    await db.commit()

    room = manager.get_room(race.id)

    from speedfog_racing.rewards.service import RewardsService  # noqa: PLC0415

    rewards_svc = RewardsService(db)
    await rewards_svc.grant_race_win_rewards(race)
    for p in race.participants:
        if p.status == ParticipantStatus.FINISHED:
            await rewards_svc.check_finish_reward_milestones(p.user_id)
    await db.commit()

    task = asyncio.create_task(recompute_traits_for_race_async(race.id))
    task.add_done_callback(lambda t: t.exception() if not t.cancelled() else None)

    # Push the post-abandon participant list to mods. broadcast_race_state_update
    # below handles spectators (race_state carries the full participants), but
    # mods only consume leaderboard_update / player_update; without this they
    # keep stale "playing" status for participants the hard-close just bumped
    # to ABANDONED, so the in-game overlay can't react to its own auto-abandon.
    graph_json = race.seed.graph_json if race.seed else None
    entries = leaderboard_entries(race, graph_json)
    await manager.broadcast_leaderboard(
        race.id,
        entries,
        graph_json=graph_json,
        project_ghosts=race.projects_ghosts,
    )
    if room is not None and graph_json is not None:
        # The teams put out above: their mods lower their lock.
        for row in entries:
            if isinstance(row, RelayTeamRow) and row.id in teams_out:
                await send_row_relay_updates(room, row, graph_json)

    await broadcast_race_state_update(race.id, race)
    await manager.broadcast_race_status(race.id, "finished")
    if room:
        await room.broadcast_chat_public(finished_public_json, race)

    fire_race_finished_notifications(race, forced=forced)
