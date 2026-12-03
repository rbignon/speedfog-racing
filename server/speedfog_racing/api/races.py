"""Race management API routes."""

import asyncio
import logging
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import UUID

import sentry_sdk
from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import and_, case, delete, func, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import defer, selectinload
from starlette.responses import StreamingResponse

from speedfog_racing.api import relay_teams as relay_teams_api
from speedfog_racing.api.helpers import (
    caster_response,
    late_join_window_open,
    not_event_qualifier,
    parse_enum_csv,
    participant_response,
    race_response,
    relay_team_out,
    user_response,
)
from speedfog_racing.api.speedrun import resolve_seed_or_404
from speedfog_racing.auth import (
    get_current_user,
    get_current_user_optional,
    get_user_by_twitch_username,
    require_not_banned,
)
from speedfog_racing.config import settings
from speedfog_racing.database import get_db
from speedfog_racing.discord import (
    fire_disqualification_notification,
    fire_race_finished_notifications,
    notify_race_created,
    notify_race_started,
    set_event_status,
)
from speedfog_racing.download_ticket import sign_download_ticket, verify_download_ticket
from speedfog_racing.models import (
    TERMINAL_PARTICIPANT_STATUSES,
    Caster,
    ChatChannel,
    Invite,
    Participant,
    ParticipantStatus,
    Race,
    RaceStatus,
    RelayTeam,
    RunMode,
    Seed,
    SeedStatus,
    User,
    UserRole,
    compute_late_join_deadlines,
)
from speedfog_racing.schemas import (
    AddCasterRequest,
    AddParticipantRequest,
    AddParticipantResponse,
    CasterResponse,
    CreateRaceRequest,
    DisqualifyRequest,
    DownloadTicketResponse,
    InviteResponse,
    ParticipantResponse,
    PendingInviteResponse,
    PoolConfig,
    RaceDetailResponse,
    RaceListResponse,
    RaceResponse,
    RelayTeamChoice,
    RerollSeedRequest,
    UpdateRaceRequest,
    as_aware_utc,
    validate_late_join_durations,
)
from speedfog_racing.services import (
    assign_seed_to_race,
    generate_player_config,
    get_pool,
    reroll_seed_for_race,
)
from speedfog_racing.services.calendar_sync import (
    add_calendar_participant,
    create_calendar_events,
    delete_calendar_events,
    remove_calendar_participant,
    update_calendar_events,
)
from speedfog_racing.services.daily_seed_loop import daily_date_for
from speedfog_racing.services.event_service import leaderboard_points, update_playoff_cutoff
from speedfog_racing.services.pool_service import format_pool_display_name
from speedfog_racing.services.race_items import seed_has_race_items
from speedfog_racing.services.race_lifecycle import (
    check_race_auto_finish,
    finalize_race,
    mark_participant_ready,
)
from speedfog_racing.services.relay import (
    RelayTeamRow,
    leaderboard_entries,
    lock_race_teams,
    prepare_relay_start,
    relay_cap,
    relay_start_error,
    reset_relay_race,
)
from speedfog_racing.services.sanctions_service import (
    cancel_disqualification,
    disqualify,
    reset_participant_progress,
)
from speedfog_racing.services.seed_pack_service import (
    MOD_DLL_UNAVAILABLE_DETAIL,
    ModDllUnavailableError,
    load_mod_dll,
    sanitize_filename,
    stream_seed_pack_with_config,
)
from speedfog_racing.services.seed_service import SpeedrunFloorError, draw_speedrun_seed
from speedfog_racing.services.set_seed_service import seed_replayability
from speedfog_racing.services.speedrun_service import (
    _is_training,
    _pool_config,
    race_unranked_code,
    race_unranked_reason,
    seed_category,
)
from speedfog_racing.services.stats_service import recompute_traits_for_race_async
from speedfog_racing.websocket import (
    broadcast_race_info_update,
    broadcast_race_start,
    broadcast_race_state_update,
)
from speedfog_racing.websocket.race.manager import manager
from speedfog_racing.websocket.race.relay import (
    send_relay_updates,
    send_row_relay_updates,
    take_member_out,
)
from speedfog_racing.websocket.schemas import persist_system_chat

logger = logging.getLogger(__name__)

router = APIRouter()

# Finished races accumulate forever, so a listing that can include them is
# capped when the caller passes no limit. Active-only listings (setup,
# running) stay complete: they are naturally small.
DEFAULT_FEED_LIMIT = 100


async def sentry_race_context(race_id: UUID) -> None:
    """FastAPI dependency: tag the current Sentry scope with race_id."""
    sentry_sdk.set_tag("race_id", str(race_id))


def _seed_total_nodes(seed: Seed) -> int:
    """Compute total node count from graph_json."""
    gj = seed.graph_json or {}
    total = gj.get("total_nodes")
    if total is not None:
        return int(total)
    nodes = gj.get("nodes", {})
    return len(nodes) if isinstance(nodes, dict) else 0


def _seed_total_paths(seed: Seed) -> int:
    """Compute total path count from graph_json."""
    gj = seed.graph_json or {}
    return int(gj.get("total_paths", 0))


def _not_on_relay(option: str) -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_400_BAD_REQUEST,
        detail=f"{option} is not available on a relay race",
    )


def _race_detail_response(race: Race, user: User | None = None) -> RaceDetailResponse:
    """Convert Race model to RaceDetailResponse."""
    casters = (
        [caster_response(c) for c in race.casters]
        if hasattr(race, "casters") and race.casters is not None
        else []
    )
    is_organizer = user is not None and (
        race.organizer_id == user.id or user.role == UserRole.ADMIN
    )
    pending_invites = (
        [
            PendingInviteResponse(
                id=inv.id,
                twitch_username=inv.twitch_username,
                created_at=inv.created_at,
                token=inv.token if is_organizer else None,
            )
            for inv in race.invites
            if not inv.accepted
        ]
        if hasattr(race, "invites") and race.invites is not None
        else []
    )
    pool_config = None
    if race.seed and race.seed.pool.config:
        pool_config = PoolConfig(**race.seed.pool.config)
    registration_closes_at, race_ends_at = compute_late_join_deadlines(race)
    participants_list = [participant_response(p) for p in race.participants]
    points_map = leaderboard_points(race)
    for proj in participants_list:
        proj.daily_points = points_map.get(proj.id)
    for proj, participant in zip(participants_list, race.participants, strict=True):
        if is_organizer:
            proj.debug_flags = participant.debug_flags
        if is_organizer or (user is not None and participant.user_id == user.id):
            proj.disqualification_reason = participant.disqualification_reason
    return RaceDetailResponse(
        id=race.id,
        name=race.name,
        organizer=user_response(race.organizer),
        status=race.status,
        pool_name=race.seed.pool_name if race.seed else None,
        pool_display_name=format_pool_display_name(race.seed.pool) if race.seed else None,
        is_public=race.is_public,
        open_registration=race.open_registration,
        max_participants=race.max_participants,
        created_at=race.created_at,
        scheduled_at=race.scheduled_at,
        started_at=race.started_at,
        seeds_released_at=race.seeds_released_at,
        late_join_window_minutes=race.late_join_window_minutes,
        race_duration_minutes=race.race_duration_minutes,
        registration_closes_at=registration_closes_at,
        race_ends_at=race_ends_at,
        igt_cutoff_ms=race.igt_cutoff_ms,
        private_dag=race.private_dag,
        deathless=race.deathless,
        race_items=race.race_items,
        relay_team_size=race.relay_team_size,
        relay_runners_create_teams=race.relay_runners_create_teams,
        relay_cap=(
            relay_cap(race.seed.total_layers, race.relay_team_size)
            if race.relay_team_size and race.seed and race.seed.total_layers
            else None
        ),
        relay_teams=[relay_team_out(t, race.participants) for t in race.relay_teams],
        custom_rules=race.custom_rules,
        daily_date=race.daily_date,
        mode=race.mode,
        unranked_reason=race_unranked_reason(race),
        unranked_code=race_unranked_code(race),
        participant_count=len(race.participants),
        seed_number=race.seed.seed_number if race.seed else None,
        category=(
            seed_category(race.seed.pool, race.seed.total_layers)[0]
            if race.seed and race.seed.pool
            else None
        ),
        seed_total_layers=race.seed.total_layers if race.seed else None,
        seed_total_nodes=_seed_total_nodes(race.seed) if race.seed else None,
        seed_total_paths=_seed_total_paths(race.seed) if race.seed else None,
        participants=participants_list,
        casters=casters,
        pending_invites=pending_invites,
        pool_config=pool_config,
        event_id=race.event_id,
        event_slot=race.event_slot,
        event_slug=race.event.slug if race.event else None,
    )


async def _get_race_or_404(
    db: AsyncSession,
    race_id: UUID,
    load_participants: bool = False,
    load_casters: bool = False,
    load_invites: bool = False,
    fresh: bool = False,
) -> Race:
    """Get race by ID or raise 404.

    ``fresh``: the rows this session already loaded (the race, its teams and
    participants) are read again, for a caller whose rows changed in another
    session (a relay member going out).
    """
    query = select(Race).where(Race.id == race_id)
    options = [selectinload(Race.organizer), selectinload(Race.seed), selectinload(Race.event)]
    if load_participants:
        options.append(selectinload(Race.participants).selectinload(Participant.user))
    if load_casters:
        options.append(selectinload(Race.casters).selectinload(Caster.user))
    if load_invites:
        options.append(selectinload(Race.invites))
    query = query.options(*options)
    if fresh:
        query = query.execution_options(populate_existing=True)

    result = await db.execute(query)
    race = result.scalar_one_or_none()

    if not race:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Race not found")

    return race


def _require_organizer(race: Race, user: User) -> None:
    """Raise 403 if user is not the race organizer or an admin."""
    if race.organizer_id != user.id and user.role != UserRole.ADMIN:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only the race organizer or an admin can perform this action",
        )


async def _transition_status(
    db: AsyncSession,
    race: Race,
    expected_statuses: list[RaceStatus],
    new_status: RaceStatus,
    **extra_fields: object,
) -> None:
    """Atomically transition race status with optimistic locking.

    Uses UPDATE ... WHERE status IN (...) AND version = :v to prevent
    concurrent status mutations. Raises 409 on conflict.

    Note: updates the in-memory race object directly. Callers must
    commit (or flush) before any ORM query that might refresh the race.
    """
    current_version = race.version
    values: dict[str, object] = {
        "status": new_status,
        "version": current_version + 1,
        **extra_fields,
    }
    result = await db.execute(
        update(Race)
        .where(
            Race.id == race.id,
            Race.status.in_(expected_statuses),
            Race.version == current_version,
        )
        .values(**values)
    )
    if result.rowcount == 0:  # type: ignore[attr-defined]
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Race was modified concurrently, please retry",
        )
    # Sync the in-memory object
    race.status = new_status
    race.version = current_version + 1
    for k, v in extra_fields.items():
        setattr(race, k, v)


@router.post("", response_model=RaceResponse, status_code=status.HTTP_201_CREATED)
async def create_race(
    request: CreateRaceRequest,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_not_banned),
) -> RaceResponse:
    """Create a new race in its mode: a seed drawn from the specified pool
    (normal; speedrun under the pool's floor), or the named seed (Set Seed).

    Every refusal is raised before the commit, so it leaves no race behind.
    """
    if not user.role.at_least(UserRole.ORGANIZER):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You do not have permission to create races",
        )
    if request.relay_team_size is not None and not settings.relay_races_enabled:
        # No released mod speaks the relay protocol yet: nobody could join.
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Relay races are not available yet",
        )

    # Normalize naive datetimes to UTC so the value stored in TIMESTAMPTZ
    # columns doesn't get re-interpreted through the session timezone.
    scheduled_at_aware = as_aware_utc(request.scheduled_at)
    if scheduled_at_aware is not None and scheduled_at_aware < datetime.now(UTC):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Scheduled time cannot be in the past",
        )

    # The seed of a speedrun or Set Seed race, chosen before the race exists.
    seed: Seed | None = None
    if request.mode == RunMode.SET_SEED:
        # The seed was played already: its race consumes nothing, and a retired
        # (disabled) category's seed stays replayable, so no pool guard.
        assert request.seed is not None  # the schema requires it
        seed = await resolve_seed_or_404(db, request.seed)
        replayability = await seed_replayability(db, seed)
        if not replayability.replayable:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=replayability.reason)
    else:
        # Guard: reject unknown or disabled pools so admin toggles aren't
        # bypassable by an organizer passing the raw pool name directly. A
        # speedrun race draws from a race pool only, like a Speedrun-mode solo run.
        pool = await get_pool(db, request.pool_name)
        if (
            pool is None
            or not pool.enabled
            or (
                request.mode == RunMode.SPEEDRUN
                and (pool.config or {}).get("type", "race") == "training"
            )
        ):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Mode '{request.pool_name}' is not available",
            )
        if request.mode == RunMode.SPEEDRUN:
            try:
                seed = await draw_speedrun_seed(db, request.pool_name)
            except SpeedrunFloorError as e:
                raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(e)) from e
            seed.status = SeedStatus.CONSUMED

    # Create race
    race = Race(
        name=request.name,
        organizer_id=user.id,
        organizer=user,
        config=request.config,
        status=RaceStatus.SETUP,
        scheduled_at=scheduled_at_aware,
        is_public=request.is_public,
        open_registration=request.open_registration,
        max_participants=request.max_participants,
        late_join_window_minutes=request.late_join_window_minutes,
        race_duration_minutes=request.race_duration_minutes,
        private_dag=request.private_dag,
        deathless=request.deathless,
        race_items=request.race_items,
        relay_team_size=request.relay_team_size,
        custom_rules=(request.custom_rules or "").strip() or None,
        mode=request.mode,
    )
    if seed is not None:
        race.seed_id = seed.id
        race.seed = seed
    db.add(race)
    await db.flush()

    if seed is None:
        # A normal race may draw a SEEN seed, which keeps it off the boards
        # (``race_unranked_reason``); the draw prefers AVAILABLE seeds while the
        # pool is above its floor, and an event may attach the race later.
        try:
            await assign_seed_to_race(db, race, request.pool_name, allow_seen=True)
        except ValueError as e:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=str(e),
            ) from e
    else:
        logger.info(
            "Race %s created in %s mode on seed %s",
            race.id,
            race.mode.value,
            seed.seed_number,
        )

    # Auto-add organizer as participant if requested
    if request.organizer_participates:
        participant = Participant(
            race_id=race.id,
            user_id=user.id,
            user=user,
            race=race,
            color_index=0,
        )
        db.add(participant)
        if race.is_relay:
            # The organizer opens team 1 as its first runner. Both rows are
            # flushed before the link, since each references the other.
            team = RelayTeam(race_id=race.id, name="Team 1", color_index=0)
            db.add(team)
            await db.flush()
            participant.relay_team_id = team.id
            team.first_runner_id = participant.id

    await db.commit()

    # Reload race with relationships
    race = await _get_race_or_404(db, race.id, load_participants=True)

    # Fire-and-forget Discord notification. Skipped for invite-only races:
    # pinging the @Runner role about a race only invited players can join is noise.
    if race.is_public and race.open_registration:
        scheduled_str = f"<t:{int(race.scheduled_at.timestamp())}:F>" if race.scheduled_at else None
        task = asyncio.create_task(
            notify_race_created(
                race_name=race.name,
                race_id=str(race.id),
                pool=race.seed.pool if race.seed else None,
                organizer_name=race.organizer.twitch_display_name or race.organizer.twitch_username,
                organizer_avatar_url=race.organizer.twitch_avatar_url,
                scheduled_at=scheduled_str,
                mode=race.mode,
                # Only a Set Seed race's seed is public; a drawn one stays secret.
                seed_number=(
                    race.seed.seed_number if race.mode == RunMode.SET_SEED and race.seed else None
                ),
            )
        )
        task.add_done_callback(lambda t: t.exception() if not t.cancelled() else None)

    # Fire-and-forget calendar sync (public races with scheduled_at)
    if race.is_public and race.scheduled_at:
        ev_task = asyncio.create_task(create_calendar_events(race.id))
        ev_task.add_done_callback(lambda t: t.exception() if not t.cancelled() else None)

    return race_response(race, user)


@router.get("/joinable", response_model=RaceListResponse)
async def list_joinable_races(
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> RaceListResponse:
    """List open-registration races the user can join (SETUP or late-join RUNNING)."""
    my_participant_races = select(Participant.race_id).where(Participant.user_id == user.id)
    my_caster_races = select(Caster.race_id).where(Caster.user_id == user.id)

    # Count participants per race for the "not full" check
    participant_count_sq = (
        select(Participant.race_id, func.count().label("cnt"))
        .group_by(Participant.race_id)
        .subquery()
    )

    now = datetime.now(UTC)
    # SQL pre-filter: SETUP races, or RUNNING races with a late-join window configured.
    # The actual "window still open" check is computed in Python below: datetime
    # arithmetic on Race.started_at + late_join_window_minutes is dialect-specific
    # (Postgres supports interval math, SQLite used by tests does not), and the
    # row volume here is small enough that an in-memory filter is fine.
    query = (
        select(Race)
        .options(
            selectinload(Race.organizer),
            selectinload(Race.seed).defer(Seed.graph_json),
            selectinload(Race.participants).options(
                defer(Participant.zone_history), selectinload(Participant.user)
            ),
            selectinload(Race.relay_teams).options(
                defer(RelayTeam.zone_history), defer(RelayTeam.character_state)
            ),
            selectinload(Race.casters).selectinload(Caster.user),
        )
        .outerjoin(participant_count_sq, Race.id == participant_count_sq.c.race_id)
        .where(
            or_(
                Race.status == RaceStatus.SETUP,
                and_(
                    Race.status == RaceStatus.RUNNING,
                    Race.started_at.is_not(None),
                    Race.late_join_window_minutes.is_not(None),
                ),
            ),
            Race.open_registration.is_(True),
            Race.is_public.is_(True),
            # Daily Seeds have their own discovery surface at /daily.
            Race.daily_date.is_(None),
            not_event_qualifier(),
            Race.scheduled_at.is_not(None),
            Race.organizer_id != user.id,
            Race.id.notin_(my_participant_races),
            Race.id.notin_(my_caster_races),
            or_(
                Race.max_participants.is_(None),
                Race.max_participants > func.coalesce(participant_count_sq.c.cnt, 0),
            ),
        )
        .order_by(Race.scheduled_at.asc())
    )

    result = await db.execute(query)
    races = [
        r
        for r in result.scalars().all()
        if r.status == RaceStatus.SETUP or late_join_window_open(r, now)
    ]
    return RaceListResponse(races=[race_response(r, user) for r in races])


@router.get("", response_model=RaceListResponse)
async def list_races(
    status_filter: str | None = Query(None, alias="status"),
    mode_filter: str | None = Query(None, alias="mode"),
    offset: int = Query(0, ge=0),
    limit: int | None = Query(None, ge=1, le=100),
    db: AsyncSession = Depends(get_db),
    _user: User | None = Depends(get_current_user_optional),
) -> RaceListResponse:
    """List races, optionally filtered by status and mode with pagination.

    Without ``limit``, a listing that can include finished races is capped at
    ``DEFAULT_FEED_LIMIT`` (``total``/``has_more`` report the truncation, and
    ``offset`` then applies too).
    """
    status_enums = parse_enum_csv(status_filter, RaceStatus)
    mode_enums = parse_enum_csv(mode_filter, RunMode, "mode")
    if limit is None and (not status_enums or RaceStatus.FINISHED in status_enums):
        limit = DEFAULT_FEED_LIMIT
    # List rows never render the seed graph nor zone histories: skip both
    # heavy JSON columns (graph_json alone averages ~120 KB per seed).
    query = select(Race).options(
        selectinload(Race.organizer),
        selectinload(Race.seed).defer(Seed.graph_json),
        selectinload(Race.participants).options(
            defer(Participant.zone_history), selectinload(Participant.user)
        ),
        selectinload(Race.relay_teams).options(
            defer(RelayTeam.zone_history), defer(RelayTeam.character_state)
        ),
        selectinload(Race.casters).selectinload(Caster.user),
    )
    # Daily Seeds are listed under /api/daily; keep them out of the regular feed.
    query = query.where(Race.daily_date.is_(None), not_event_qualifier())

    # Public races visible to all; private races visible to their participants,
    # organizers, and casters only
    if _user:
        my_participant_races = select(Participant.race_id).where(Participant.user_id == _user.id)
        my_caster_races = select(Caster.race_id).where(Caster.user_id == _user.id)
        query = query.where(
            or_(
                Race.is_public.is_(True),
                Race.organizer_id == _user.id,
                Race.id.in_(my_participant_races),
                Race.id.in_(my_caster_races),
            )
        )
    else:
        query = query.where(Race.is_public.is_(True))

    if status_enums:
        query = query.where(Race.status.in_(status_enums))
    if mode_enums:
        query = query.where(Race.mode.in_(mode_enums))

    # Sort depends on what statuses are requested
    finished_only = status_enums == [RaceStatus.FINISHED]
    if finished_only:
        # Recent results: most recent first
        query = query.order_by(
            Race.started_at.desc().nulls_last(),
            Race.created_at.desc(),
        )
    else:
        # Mixed listing: running first, then setup, then finished
        query = query.order_by(
            case(
                (Race.status == RaceStatus.RUNNING, 0),
                (Race.status == RaceStatus.SETUP, 1),
                else_=2,
            ),
            # Within setup: scheduled_at ASC (nulls last)
            case(
                (Race.scheduled_at.is_(None), 1),
                else_=0,
            ),
            Race.scheduled_at.asc(),
            Race.created_at.desc(),
        )

    # Pagination
    if limit is not None:
        # Count total before applying offset/limit
        count_query = select(func.count()).select_from(query.subquery())
        total = (await db.execute(count_query)).scalar_one()
        query = query.offset(offset).limit(limit)
        result = await db.execute(query)
        races = list(result.scalars().all())
        return RaceListResponse(
            races=[race_response(r, _user) for r in races],
            total=total,
            has_more=(offset + limit) < total,
        )

    result = await db.execute(query)
    races = list(result.scalars().all())
    return RaceListResponse(races=[race_response(r, _user) for r in races])


@router.get("/{race_id}", response_model=RaceDetailResponse)
async def get_race(
    race_id: UUID,
    db: AsyncSession = Depends(get_db),
    user: User | None = Depends(get_current_user_optional),
    _sentry: None = Depends(sentry_race_context),
) -> RaceDetailResponse:
    """Get race details with participants and casters."""
    race = await _get_race_or_404(
        db, race_id, load_participants=True, load_casters=True, load_invites=True
    )
    return _race_detail_response(race, user=user)


@router.patch("/{race_id}", response_model=RaceResponse)
async def update_race(
    race_id: UUID,
    request: UpdateRaceRequest,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
    _sentry: None = Depends(sentry_race_context),
) -> RaceResponse:
    """Update race properties. Organizer only."""
    race = await _get_race_or_404(db, race_id, load_participants=True)
    _require_organizer(race, user)

    # Snapshot every RaceInfo field PATCH can mutate, so we only broadcast
    # race_info_update when something actually changed (no-op PATCHes stay
    # quiet).
    pre_snapshot = (
        race.name,
        race.is_public,
        race.open_registration,
        race.max_participants,
        race.scheduled_at,
        race.late_join_window_minutes,
        race.race_duration_minutes,
        race.private_dag,
        race.custom_rules,
        race.deathless,
        race.race_items,
        race.relay_runners_create_teams,
        race.relay_team_size,
    )

    # relay_team_size: SETUP only, relay races only. The teams are locked before
    # any race field is written (the lock query flushes the session), then the
    # largest one is counted: a size below it would strand runners.
    if "relay_team_size" in request.model_fields_set:
        if race.status != RaceStatus.SETUP:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="relay_team_size can only be edited in SETUP status",
            )
        if not race.is_relay:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Not a relay race")
        if request.relay_team_size is not None:
            await lock_race_teams(db, race.id)
            # A start may have committed while this waited on the locks: decide
            # on the status as it stands now, with the same answer as above.
            current = (await db.execute(select(Race.status).where(Race.id == race.id))).scalar_one()
            if current != RaceStatus.SETUP:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="relay_team_size can only be edited in SETUP status",
                )
            largest = (
                await db.execute(
                    select(func.count(Participant.id))
                    .where(Participant.race_id == race.id, Participant.relay_team_id.is_not(None))
                    .group_by(Participant.relay_team_id)
                    .order_by(func.count(Participant.id).desc())
                    .limit(1)
                )
            ).scalar_one_or_none() or 0
            if request.relay_team_size < largest:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail=f"A team already has {largest} runners",
                )
            race.relay_team_size = request.relay_team_size

    # name: SETUP only (a typo fix before the start; frozen once played)
    if "name" in request.model_fields_set:
        if race.status != RaceStatus.SETUP:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="name can only be edited in SETUP status",
            )
        new_name = (request.name or "").strip()
        if not new_name:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="name cannot be empty",
            )
        race.name = new_name

    # is_public can be changed at any status
    if request.is_public is not None:
        race.is_public = request.is_public

    # scheduled_at only editable in SETUP (includes clearing via null)
    if "scheduled_at" in request.model_fields_set:
        if race.status != RaceStatus.SETUP:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Can only update schedule for setup races",
            )
        scheduled = as_aware_utc(request.scheduled_at)
        if scheduled is not None and scheduled < datetime.now(UTC):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Scheduled time cannot be in the past",
            )
        race.scheduled_at = scheduled

    # open_registration and max_participants only editable in SETUP
    registration_fields = {"open_registration", "max_participants"} & request.model_fields_set
    if registration_fields:
        if race.status != RaceStatus.SETUP:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Can only update registration settings for setup races",
            )
        # Apply field values (use current race values for fields not sent)
        new_open_registration: bool = (
            request.open_registration
            if "open_registration" in request.model_fields_set
            and request.open_registration is not None
            else bool(race.open_registration)
        )
        new_max_participants: int | None = (
            request.max_participants
            if "max_participants" in request.model_fields_set
            else race.max_participants
        )
        # Validate max_participants upper bound
        if new_max_participants is not None and new_max_participants > 100:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="max_participants cannot exceed 100",
            )
        # Cross-field: open_registration requires max_participants >= 2
        if new_open_registration:
            if new_max_participants is None or new_max_participants < 2:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="max_participants must be >= 2 when open_registration is enabled",
                )
        race.open_registration = new_open_registration
        race.max_participants = new_max_participants

    # late_join_window_minutes: SETUP only
    if "late_join_window_minutes" in request.model_fields_set:
        if race.status != RaceStatus.SETUP:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="late_join_window_minutes can only be edited in SETUP status",
            )
        if race.is_relay and request.late_join_window_minutes is not None:
            raise _not_on_relay("late_join_window_minutes")
        race.late_join_window_minutes = request.late_join_window_minutes

    # race_duration_minutes: SETUP always; RUNNING only to extend (never shorten)
    if "race_duration_minutes" in request.model_fields_set:
        new_duration = request.race_duration_minutes
        if race.status == RaceStatus.SETUP:
            race.race_duration_minutes = new_duration
        elif race.status == RaceStatus.RUNNING:
            current_duration = race.race_duration_minutes
            if new_duration is None or current_duration is None or new_duration < current_duration:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Cannot shorten race_duration_minutes once running",
                )
            race.race_duration_minutes = new_duration
        else:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="race_duration_minutes cannot be changed on a finished race",
            )

    # private_dag: SETUP only
    if "private_dag" in request.model_fields_set:
        if race.status != RaceStatus.SETUP:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="private_dag can only be edited in SETUP status",
            )
        race.private_dag = bool(request.private_dag)

    # deathless: SETUP only
    if "deathless" in request.model_fields_set:
        if race.status != RaceStatus.SETUP:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="deathless can only be edited in SETUP status",
            )
        if race.is_relay and request.deathless:
            raise _not_on_relay("deathless")
        race.deathless = bool(request.deathless)

    # race_items: SETUP only, community races only
    if "race_items" in request.model_fields_set:
        if race.status != RaceStatus.SETUP:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="race_items can only be edited in SETUP status",
            )
        if race.mode != RunMode.NORMAL or race.daily_date is not None or race.event_id is not None:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="race_items is only available on community races",
            )
        if race.is_relay and request.race_items:
            raise _not_on_relay("race_items")
        race.race_items = bool(request.race_items)

    # relay_runners_create_teams: SETUP only, relay races only
    if "relay_runners_create_teams" in request.model_fields_set:
        if race.status != RaceStatus.SETUP:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="relay_runners_create_teams can only be edited in SETUP status",
            )
        if not race.is_relay:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Not a relay race")
        race.relay_runners_create_teams = bool(request.relay_runners_create_teams)

    # custom_rules: SETUP or RUNNING only (descriptive text, blank -> None)
    if "custom_rules" in request.model_fields_set:
        if race.status == RaceStatus.FINISHED:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="custom_rules can only be edited in SETUP or RUNNING status",
            )
        race.custom_rules = (request.custom_rules or "").strip() or None

    # Re-enforce late-join duration invariants on the combined post-PATCH state.
    # Only meaningful in SETUP since late_join_window_minutes is immutable in
    # RUNNING and race_duration_minutes can only be extended (preserves invariants).
    if race.status == RaceStatus.SETUP:
        try:
            validate_late_join_durations(
                late_join_window_minutes=race.late_join_window_minutes,
                race_duration_minutes=race.race_duration_minutes,
            )
        except ValueError as e:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=str(e),
            ) from e

    # Last, after every validation: the redraw commits and broadcasts, so a
    # failed edit above must not leave it half applied. The option did the
    # redraw, not a player, so it is no reroll for the boards.
    if (
        "race_items" in request.model_fields_set
        and race.race_items
        and race.seed is not None
        and not seed_has_race_items(race.seed.graph_json)
    ):
        try:
            race = await apply_seed_reroll(db, race, count_as_reroll=False)
        except HTTPException:
            await db.rollback()  # the option stays off
            raise

    await db.commit()

    # Fire-and-forget calendar re-sync across providers (Discord + malenia).
    # metadata_changed drives the malenia title/description repatch; mode/pool is
    # omitted because it is immutable via PATCH, so name and custom_rules are the
    # only description inputs that can change here. name_changed also renames
    # the Discord event, which shows the name alone.
    scheduled_changed = "scheduled_at" in request.model_fields_set
    name_changed = race.name != pre_snapshot[0]
    metadata_changed = name_changed or race.custom_rules != pre_snapshot[8]
    ev_task = asyncio.create_task(
        update_calendar_events(
            race.id,
            scheduled_changed=scheduled_changed,
            metadata_changed=metadata_changed,
            name_changed=name_changed,
        )
    )
    ev_task.add_done_callback(lambda t: t.exception() if not t.cancelled() else None)

    post_snapshot = (
        race.name,
        race.is_public,
        race.open_registration,
        race.max_participants,
        race.scheduled_at,
        race.late_join_window_minutes,
        race.race_duration_minutes,
        race.private_dag,
        race.custom_rules,
        race.deathless,
        race.race_items,
        race.relay_runners_create_teams,
        race.relay_team_size,
    )
    if post_snapshot != pre_snapshot:
        await broadcast_race_info_update(race)
    if race.race_items != pre_snapshot[10]:
        # The item catalog and the mod protocol gate only apply at auth: close
        # the mods as a reset does (non-permanent), so each re-authenticates
        # under the new setting. Spectators stay connected.
        room = manager.get_room(race_id)
        for participant_id in list(room.mods) if room else []:
            await manager.close_mod(race_id, participant_id, code=1000, reason="Race items changed")

    race = await _get_race_or_404(db, race_id, load_participants=True)
    return race_response(race, user)


@router.post("/{race_id}/participants", response_model=AddParticipantResponse)
async def add_participant(
    race_id: UUID,
    request: AddParticipantRequest,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
    _sentry: None = Depends(sentry_race_context),
) -> AddParticipantResponse:
    """Add a participant to a race.

    If the user exists, creates a Participant directly.
    If the user doesn't exist, creates an Invite.
    """
    race = await _get_race_or_404(db, race_id, load_participants=True)
    _require_organizer(race, user)

    # Check race status (allow adds during the late-join window on RUNNING races)
    now = datetime.now(UTC)
    is_late_join_open = late_join_window_open(race, now)
    if race.status != RaceStatus.SETUP and not is_late_join_open:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Cannot add participants to a race that has started",
        )

    # Check if user exists
    target_user = await get_user_by_twitch_username(db, request.twitch_username)
    if target_user is not None and target_user.banned_at is not None:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="This user is banned")

    if target_user:
        # Check if already a participant (DB query to avoid TOCTOU)
        existing_participant = await db.execute(
            select(Participant).where(
                Participant.race_id == race.id,
                Participant.user_id == target_user.id,
            )
        )
        if existing_participant.scalar_one_or_none():
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="User is already a participant in this race",
            )

        # Check if user is a caster (mutual exclusion)
        caster_result = await db.execute(
            select(Caster).where(
                Caster.race_id == race.id,
                Caster.user_id == target_user.id,
            )
        )
        if caster_result.scalar_one_or_none():
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="User is a caster for this race",
            )

        # Organizer irreversibility: non-participating organizer can't join later
        if target_user.id == race.organizer_id:
            has_existing = any(p.user_id == target_user.id for p in race.participants)
            if not has_existing:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="Non-participating organizer cannot join as participant",
                )

        # Compute next color_index
        max_result = await db.execute(
            select(func.max(Participant.color_index)).where(Participant.race_id == race.id)
        )
        max_color = max_result.scalar()
        next_color = (max_color + 1) if max_color is not None else 0

        # Create participant
        participant = Participant(
            race_id=race.id,
            user_id=target_user.id,
            user=target_user,
            race=race,
            color_index=next_color,
        )
        db.add(participant)
        await relay_teams_api.place_in_team(
            db,
            race,
            participant,
            RelayTeamChoice(**request.model_dump(include={"relay_team_id", "create_team"})),
            by_organizer=True,
        )
        try:
            await db.commit()
        except IntegrityError:
            await db.rollback()
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="User is already a participant in this race",
            )
        await db.refresh(participant)
        db.expire(race, ["relay_teams"])

        logger.info("Participant added: race=%s, user=%s", race_id, target_user.twitch_username)

        # Broadcast updated state to spectators and mods
        race = await _get_race_or_404(db, race_id, load_participants=True)
        graph_json = race.seed.graph_json if race.seed else None
        await manager.broadcast_leaderboard(
            race_id,
            leaderboard_entries(race, graph_json),
            graph_json=graph_json,
            project_ghosts=race.projects_ghosts,
        )
        await broadcast_race_state_update(race_id, race)

        # Fire-and-forget: mirror the add to the malenia participant list
        if race.is_public and race.scheduled_at:
            p_task = asyncio.create_task(
                add_calendar_participant(race.id, target_user.twitch_username)
            )
            p_task.add_done_callback(lambda t: t.exception() if not t.cancelled() else None)

        return AddParticipantResponse(participant=participant_response(participant))

    else:
        # Check if invite already exists
        result = await db.execute(
            select(Invite).where(
                Invite.race_id == race.id,
                Invite.twitch_username.ilike(request.twitch_username),
                Invite.accepted == False,  # noqa: E712
            )
        )
        existing_invite = result.scalar_one_or_none()

        if existing_invite:
            return AddParticipantResponse(
                invite=InviteResponse(
                    token=existing_invite.token,
                    twitch_username=existing_invite.twitch_username,
                    race_id=race.id,
                )
            )

        # Create invite
        invite = Invite(
            race_id=race.id,
            twitch_username=request.twitch_username,
        )
        db.add(invite)
        await db.commit()
        await db.refresh(invite)

        # Broadcast so any other connected client (the organizer's other tab,
        # casters watching, etc.) sees the new pending invite live.
        race = await _get_race_or_404(db, race_id, load_participants=True)
        await broadcast_race_state_update(race_id, race)

        return AddParticipantResponse(
            invite=InviteResponse(
                token=invite.token,
                twitch_username=invite.twitch_username,
                race_id=race.id,
            )
        )


@router.delete("/{race_id}/participants/{participant_id}", status_code=status.HTTP_204_NO_CONTENT)
async def remove_participant(
    race_id: UUID,
    participant_id: UUID,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
    _sentry: None = Depends(sentry_race_context),
) -> None:
    """Remove a participant from a race (during a relay race: an abandon)."""
    race = await _get_race_or_404(db, race_id)
    _require_organizer(race, user)

    if race.is_relay and race.status == RaceStatus.RUNNING:
        # The row stays with its team, whose result it carries at the end.
        member = await _load_participant_in_race(db, race_id, participant_id)
        if member.relay_team_id is not None:
            await _relay_member_out(
                db,
                race_id,
                participant_id,
                verb="remove",
                line=(ChatChannel.PARTICIPANTS, "{name} has been removed from the race"),
            )
            return

    # Check race status
    if race.status not in (RaceStatus.SETUP,):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Cannot remove participants from a race that has started",
        )

    # Find participant
    result = await db.execute(
        select(Participant)
        .where(
            Participant.id == participant_id,
            Participant.race_id == race_id,
        )
        .options(selectinload(Participant.user))
    )
    participant = result.scalar_one_or_none()

    if not participant:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Participant not found",
        )

    if participant.status == ParticipantStatus.DISQUALIFIED or participant.debug_flags:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="This participation is under review",
        )

    await remove_participation(db, race, participant)


async def remove_participation(db: AsyncSession, race: Race, participant: Participant) -> None:
    """Delete a participation and tell the race (chat, Malenia, broadcasts).

    Requires ``participant.user`` loaded. Callers have already decided the
    removal is allowed.
    """
    race_id = race.id
    participant_id = participant.id
    display = participant.user.twitch_display_name or participant.user.twitch_username
    removed_username = participant.user.twitch_username
    await relay_teams_api.vacate_team(db, race, participant)
    await db.delete(participant)
    sys_json = await persist_system_chat(
        db, race_id, ChatChannel.PARTICIPANTS, f"{display} has been removed from the race"
    )
    await db.commit()
    db.expire(race, ["relay_teams"])
    logger.info("Participant removed: race=%s, participant=%s", race_id, participant_id)

    # Fire-and-forget: mirror the removal to the malenia participant list
    if race.is_public and race.scheduled_at:
        p_task = asyncio.create_task(remove_calendar_participant(race.id, removed_username))
        p_task.add_done_callback(lambda t: t.exception() if not t.cancelled() else None)

    room = manager.get_room(race_id)
    if room:
        await room.broadcast_chat_participants(sys_json)

    # Broadcast updated state to spectators and mods
    race = await _get_race_or_404(db, race_id, load_participants=True)
    graph_json = race.seed.graph_json if race.seed else None
    await manager.broadcast_leaderboard(
        race_id,
        leaderboard_entries(race, graph_json),
        graph_json=graph_json,
        project_ghosts=race.projects_ghosts,
    )
    await broadcast_race_state_update(race_id, race)


_IN_THE_RACE = (ParticipantStatus.REGISTERED, ParticipantStatus.READY, ParticipantStatus.PLAYING)


def _sessions_like(db: AsyncSession) -> async_sessionmaker[AsyncSession]:
    """Sessions on the request's database, for an operation that reads the rows
    it decides on itself, under its own locks (a relay member going out),
    rather than the rows this request session loaded before them."""
    return async_sessionmaker(db.bind, class_=AsyncSession, expire_on_commit=False)


async def _relay_member_out(
    db: AsyncSession,
    race_id: UUID,
    participant_id: UUID,
    *,
    verb: str,
    line: tuple[ChatChannel, str],
) -> Race:
    """A relay member leaves the run on their abandon or the organizer's removal
    (an abandon too): ``take_member_out`` frees the baton they held, recomputes
    the cap, puts the team out when nobody is left and posts ``line`` (its
    ``{name}`` is the member's), then the broadcasts and auto-finish check of a
    solo abandon. ``verb`` names the action in a refusal. Returns the race,
    read again."""

    def abandon(team: RelayTeam, member: Participant) -> bool:
        if team.race.status != RaceStatus.RUNNING:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST, detail="The race is not running"
            )
        if member.status not in _IN_THE_RACE:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Cannot {verb}: current status is '{member.status.value}'",
            )
        member.status = ParticipantStatus.ABANDONED
        return True

    out = await take_member_out(
        _sessions_like(db), race_id, participant_id, abandon, member_line=line
    )
    if out is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Participant not found")

    race = await _get_race_or_404(
        db, race_id, load_participants=True, load_casters=True, fresh=True
    )
    graph_json = race.seed.graph_json if race.seed else None
    await manager.broadcast_leaderboard(
        race_id, leaderboard_entries(race, graph_json), graph_json=graph_json
    )
    await broadcast_race_state_update(race_id, race)
    if await check_race_auto_finish(db, race):
        fin_public_json = await persist_system_chat(
            db, race_id, ChatChannel.PUBLIC, "The race has finished."
        )
        await db.commit()
        race = await _get_race_or_404(db, race_id, load_participants=True, load_casters=True)
        await broadcast_race_state_update(race_id, race)
        await manager.broadcast_race_status(race_id, "finished")
        room = manager.get_room(race_id)
        if room:
            await room.broadcast_chat_public(fin_public_json, race)
        fire_race_finished_notifications(race)
    return race


async def disqualify_relay_member(
    db: AsyncSession,
    race_id: UUID,
    participant_id: UUID,
    *,
    by_id: UUID,
    reason: str,
    now: datetime,
    team: bool,
    only_in_race: bool = False,
) -> bool:
    """Disqualify a relay member through ``take_member_out``, in one of two
    kinds. ``team``: the whole team is out DISQUALIFIED, since what a cheater
    obtained reached it (a baton they held is free, their teammates still in
    end abandoned). Otherwise only the runner: the same path as an abandon
    (a baton they held is free, the team plays on, and goes out ABANDONED
    only with its last member in; a finished team keeps its result). The
    request session then reads the race again, the participant included,
    for ``after_disqualification_change``.

    ``team`` on a member already disqualified alone puts their team out the
    same way, their own row left as it was. 400 ``Already disqualified`` for
    a member disqualified already otherwise (the runner kind, or their team
    disqualified too); ``only_in_race`` (a ban) instead leaves alone a member
    already out by the time the locks are held. Returns whether the member or
    their team was disqualified.
    """

    def disqualify_member(relay_team: RelayTeam, member: Participant) -> bool:
        if only_in_race and member.status in TERMINAL_PARTICIPANT_STATUSES:
            return False
        if (
            team
            and member.status == ParticipantStatus.DISQUALIFIED
            and relay_team.status != ParticipantStatus.DISQUALIFIED
        ):
            # Disqualified alone before: the team goes out on their account.
            return True
        try:
            disqualify(member, by_id=by_id, reason=reason, now=now)
        except ValueError:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST, detail="Already disqualified"
            ) from None
        return True

    out = await take_member_out(
        _sessions_like(db), race_id, participant_id, disqualify_member, disqualify_team=team
    )
    # The team and its members moved in that operation's session.
    await _get_race_or_404(db, race_id, load_participants=True, load_casters=True, fresh=True)
    return out is not None


async def _load_participant_in_race(
    db: AsyncSession, race_id: UUID, participant_id: UUID
) -> Participant:
    participant = (
        await db.execute(
            select(Participant)
            .where(Participant.id == participant_id, Participant.race_id == race_id)
            .options(selectinload(Participant.user))
        )
    ).scalar_one_or_none()
    if participant is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Participant not found")
    return participant


@router.post(
    "/{race_id}/participants/{participant_id}/disqualify", response_model=RaceDetailResponse
)
async def disqualify_participant(
    race_id: UUID,
    participant_id: UUID,
    request: DisqualifyRequest,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
    _sentry: None = Depends(sentry_race_context),
) -> RaceDetailResponse:
    """Disqualify a participant (race organizer or admin, running or finished race)."""
    race = await _get_race_or_404(db, race_id)
    _require_organizer(race, user)
    if race.status not in (RaceStatus.RUNNING, RaceStatus.FINISHED):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Only a running or finished race can have disqualifications",
        )
    participant = await _load_participant_in_race(db, race_id, participant_id)
    now = datetime.now(UTC)
    team_out: str | None = None
    if race.is_relay and participant.relay_team_id is not None:
        whole_team = request.scope == "team"
        team_was_out = (
            await db.scalar(
                select(RelayTeam.status).where(RelayTeam.id == participant.relay_team_id)
            )
            == ParticipantStatus.DISQUALIFIED
        )
        await disqualify_relay_member(
            db,
            race_id,
            participant_id,
            by_id=user.id,
            reason=request.reason,
            now=now,
            team=whole_team,
        )
        if whole_team and not team_was_out:
            team_out = await db.scalar(
                select(RelayTeam.name).where(RelayTeam.id == participant.relay_team_id)
            )
    else:
        try:
            disqualify(participant, by_id=user.id, reason=request.reason, now=now)
        except ValueError:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST, detail="Already disqualified"
            ) from None
        await db.commit()
    await after_disqualification_change(
        db, race_id, participant, by=user, cancelled=False, team_out=team_out, reason=request.reason
    )
    race = await _get_race_or_404(
        db, race_id, load_participants=True, load_casters=True, load_invites=True
    )
    return _race_detail_response(race, user=user)


@router.delete(
    "/{race_id}/participants/{participant_id}/disqualify", response_model=RaceDetailResponse
)
async def cancel_participant_disqualification(
    race_id: UUID,
    participant_id: UUID,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
    _sentry: None = Depends(sentry_race_context),
) -> RaceDetailResponse:
    """Cancel a disqualification (race organizer or admin; on a relay race only
    once the race is back in setup)."""
    race = await _get_race_or_404(db, race_id)
    _require_organizer(race, user)
    participant = await _load_participant_in_race(db, race_id, participant_id)
    if race.is_relay and race.status != RaceStatus.SETUP:
        # While the race runs or after it ended, the disqualification may have
        # put the member's team out and left their teammates in abandoned:
        # neither can be restored consistently. Back in setup (after a reset)
        # every row starts over, so the member just becomes REGISTERED again.
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(
                "A disqualification on a relay race can only be cancelled "
                "once the race is back in setup"
            ),
        )
    disqualified_at = participant.disqualified_at
    # A reset sends the race back to SETUP and moves started_at on the next
    # start; a daily reroll keeps it running and releases the new seed.
    race_restarted = race.status == RaceStatus.SETUP or (
        disqualified_at is not None
        and any(
            moment is not None and moment > disqualified_at
            for moment in (race.started_at, race.seeds_released_at)
        )
    )
    try:
        cancel_disqualification(
            participant,
            race_restarted=race_restarted,
            race_finished=race.status == RaceStatus.FINISHED,
        )
    except ValueError:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail="Not disqualified"
        ) from None
    room = manager.get_room(race_id)
    if race.status == RaceStatus.SETUP and room is not None and participant.id in room.mods:
        # Their mod sent its ready for this connection while they were
        # disqualified (ignored), and sends none again: without this the
        # runner would stay REGISTERED for as long as it stays connected.
        await mark_participant_ready(db, participant.id)
    await db.commit()
    await after_disqualification_change(db, race_id, participant, by=user, cancelled=True)
    if race.is_relay and participant.relay_team_id is not None:
        # Their mod no longer reads its own entry as disqualified.
        await send_relay_updates(_sessions_like(db), race_id, participant.relay_team_id)
    race = await _get_race_or_404(
        db, race_id, load_participants=True, load_casters=True, load_invites=True
    )
    return _race_detail_response(race, user=user)


async def after_disqualification_change(
    db: AsyncSession,
    race_id: UUID,
    participant: Participant,
    *,
    by: User,
    cancelled: bool,
    team_out: str | None = None,
    reason: str | None = None,
) -> None:
    """Post-commit effects of a disqualification or its cancellation.
    ``team_out``: the name of the relay team a disqualification put out, for
    the notification; ``reason``: the one to announce when it is not the
    participant's own (a relay team put out on account of a member
    disqualified alone before)."""
    from speedfog_racing.rewards.service import RewardsService  # noqa: PLC0415
    from speedfog_racing.services.daily_streak_service import (
        backfill_user,
        qualifies_for_streak,
    )

    race = await _get_race_or_404(db, race_id, load_participants=True, load_casters=True)
    if await update_playoff_cutoff(db, race, only_lower=False):
        # The playoff deadline runs from the best finish still standing.
        await broadcast_race_info_update(race)
    if race.daily_date is not None and qualifies_for_streak(participant.zone_history):
        # A disqualified daily earns no streak credit: re-derive the runner's
        # streak without it (or with it again after a cancel). A run that never
        # qualified has no credit at stake, so its streak is left alone.
        await backfill_user(db, participant.user_id)
        # A cancel can bring the best streak back up to the reward threshold.
        await RewardsService(db).check_daily_streak_eligibility(participant.user_id)
        await db.commit()
        runner = await db.get(User, participant.user_id)
        if runner is not None:
            await manager.send_daily_streak_update_to_user(
                race_id,
                runner.id,
                current=runner.daily_current_streak,
                best=runner.daily_best_streak,
                freeze_count=runner.daily_freeze_count,
            )
    display = participant.user.twitch_display_name or participant.user.twitch_username
    room = manager.get_room(race_id)
    if room:
        # Terminal again (or no longer): public chat access follows the status.
        room.set_participant_status(participant.user_id, participant.status)
    graph_json = race.seed.graph_json if race.seed else None
    await manager.broadcast_leaderboard(
        race_id,
        leaderboard_entries(race, graph_json),
        graph_json=graph_json,
        project_ghosts=race.projects_ghosts,
    )
    await broadcast_race_state_update(race_id, race)
    fire_disqualification_notification(
        race_name=race.name,
        race_id=str(race_id),
        player_name=display,
        reason=None if cancelled else (reason or participant.disqualification_reason),
        by_name=by.twitch_display_name or by.twitch_username,
        cancelled=cancelled,
        team_out=team_out,
    )
    if race.status == RaceStatus.RUNNING and not cancelled:
        if await check_race_auto_finish(db, race):
            finished_msg = (
                "The daily seed is over."
                if race.daily_date is not None
                else "The race has finished."
            )
            fin_public_json = await persist_system_chat(
                db, race_id, ChatChannel.PUBLIC, finished_msg
            )
            await db.commit()
            race = await _get_race_or_404(db, race_id, load_participants=True, load_casters=True)
            await broadcast_race_state_update(race_id, race)
            await manager.broadcast_race_status(race_id, "finished")
            if room:
                await room.broadcast_chat_public(fin_public_json, race)
            fire_race_finished_notifications(race)
    elif race.status == RaceStatus.FINISHED:
        # Results changed after the finish: grants are first-time-only, so
        # re-running them rewards the new winner(s) without touching the
        # rewards already given to anyone.
        rewards_svc = RewardsService(db)
        await rewards_svc.grant_race_win_rewards(race)
        if race.daily_date is not None:
            await rewards_svc.grant_daily_win_rewards(race.daily_date)
            week_starting = race.daily_date - timedelta(days=race.daily_date.weekday())
            today = daily_date_for(datetime.now(UTC))
            last_closed_week = today - timedelta(days=today.weekday() + 7)
            await rewards_svc.refresh_weekly_daily_rewards(
                week_starting, transient=week_starting == last_closed_week
            )
        await db.commit()
        task = asyncio.create_task(recompute_traits_for_race_async(race.id))
        task.add_done_callback(lambda t: t.exception() if not t.cancelled() else None)


@router.delete("/{race_id}/invites/{invite_id}", status_code=status.HTTP_204_NO_CONTENT)
async def revoke_invite(
    race_id: UUID,
    invite_id: UUID,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
    _sentry: None = Depends(sentry_race_context),
) -> None:
    """Revoke a pending invite from a race."""
    race = await _get_race_or_404(db, race_id)
    _require_organizer(race, user)

    if race.status not in (RaceStatus.SETUP,):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Cannot revoke invites for a race that has started",
        )

    result = await db.execute(
        select(Invite).where(
            Invite.id == invite_id,
            Invite.race_id == race_id,
        )
    )
    invite = result.scalar_one_or_none()

    if not invite:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Invite not found",
        )

    if invite.accepted:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Cannot revoke an accepted invite",
        )

    await db.delete(invite)
    await db.commit()

    # Push the new pending_invites list to spectators so the organizer's UI
    # drops the revoked entry without a reload.
    race = await _get_race_or_404(db, race_id, load_participants=True)
    await broadcast_race_state_update(race_id, race)


# =============================================================================
# Caster Management Endpoints
# =============================================================================


@router.post(
    "/{race_id}/casters",
    response_model=CasterResponse,
    status_code=status.HTTP_201_CREATED,
)
async def add_caster(
    race_id: UUID,
    request: AddCasterRequest,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
    _sentry: None = Depends(sentry_race_context),
) -> CasterResponse:
    """Add a caster to a race. Works at any race status."""
    race = await _get_race_or_404(db, race_id, load_participants=True)
    _require_organizer(race, user)

    # Resolve target user
    target_user = await get_user_by_twitch_username(db, request.twitch_username)
    if target_user is not None and target_user.banned_at is not None:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="This user is banned")
    if not target_user:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="User not found",
        )

    # Check if already a caster
    existing = await db.execute(
        select(Caster).where(
            Caster.race_id == race.id,
            Caster.user_id == target_user.id,
        )
    )
    if existing.scalar_one_or_none():
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="User is already a caster for this race",
        )

    # Mutual exclusion: cannot be both caster and participant
    for p in race.participants:
        if p.user_id == target_user.id:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="User is a participant in this race",
            )

    caster = Caster(
        race_id=race.id,
        user_id=target_user.id,
        user=target_user,
    )
    db.add(caster)
    await db.commit()
    await db.refresh(caster)

    return caster_response(caster)


@router.delete(
    "/{race_id}/casters/{caster_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
async def remove_caster(
    race_id: UUID,
    caster_id: UUID,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
    _sentry: None = Depends(sentry_race_context),
) -> None:
    """Remove a caster from a race."""
    race = await _get_race_or_404(db, race_id)
    _require_organizer(race, user)

    result = await db.execute(
        select(Caster).where(
            Caster.id == caster_id,
            Caster.race_id == race_id,
        )
    )
    caster = result.scalar_one_or_none()

    if not caster:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Caster not found",
        )

    await db.delete(caster)
    await db.commit()


# =============================================================================
# Open Registration (Self Join / Leave)
# =============================================================================


async def check_self_registration(db: AsyncSession, race: Race, user: User) -> None:
    """Raise unless ``user`` may register themselves on ``race`` now.

    The checks of ``join_race``: race status, open registration, capacity (in
    runners, never in teams), not already a participant, not a caster, and a
    non-participating organizer stays out. ``race.participants`` must be loaded.
    """
    now = datetime.now(UTC)
    is_late_join_open = late_join_window_open(race, now)

    if race.status != RaceStatus.SETUP and not is_late_join_open:
        if race.status == RaceStatus.RUNNING and race.late_join_window_minutes is not None:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Registration is closed for this race",
            )
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Can only join a race in setup status",
        )

    if not race.open_registration:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="This race does not allow open registration",
        )

    # Check capacity
    if race.max_participants is not None and len(race.participants) >= race.max_participants:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Race is full",
        )

    # Check if already a participant
    existing_participant = await db.execute(
        select(Participant).where(
            Participant.race_id == race.id,
            Participant.user_id == user.id,
        )
    )
    if existing_participant.scalar_one_or_none():
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="You are already a participant in this race",
        )

    # Mutual exclusion: cannot be both caster and participant
    caster_result = await db.execute(
        select(Caster).where(
            Caster.race_id == race.id,
            Caster.user_id == user.id,
        )
    )
    if caster_result.scalar_one_or_none():
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="You are a caster for this race",
        )

    # Organizer irreversibility: non-participating organizer can't join
    if user.id == race.organizer_id:
        has_existing = any(p.user_id == user.id for p in race.participants)
        if not has_existing:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Non-participating organizer cannot join as participant",
            )


@router.post(
    "/{race_id}/join",
    response_model=ParticipantResponse,
    status_code=status.HTTP_200_OK,
)
async def join_race(
    race_id: UUID,
    choice: RelayTeamChoice | None = None,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_not_banned),
    _sentry: None = Depends(sentry_race_context),
) -> ParticipantResponse:
    """Self-register as a participant in an open-registration race.

    On a relay race the body names the team to join (``relay_team_id``) or asks
    for a new one (``create_team``).
    """
    race = await _get_race_or_404(db, race_id, load_participants=True)
    await check_self_registration(db, race, user)

    # Compute next color_index
    max_result = await db.execute(
        select(func.max(Participant.color_index)).where(Participant.race_id == race.id)
    )
    max_color = max_result.scalar()
    next_color = (max_color + 1) if max_color is not None else 0

    participant = Participant(
        race_id=race.id,
        user_id=user.id,
        user=user,
        race=race,
        color_index=next_color,
    )
    db.add(participant)
    await relay_teams_api.place_in_team(
        db, race, participant, choice or RelayTeamChoice(), by_organizer=False
    )
    display = user.twitch_display_name or user.twitch_username
    join_msg = (
        f"{display} started the daily seed"
        if race.daily_date is not None
        else f"{display} has joined the race"
    )
    sys_json = await persist_system_chat(db, race_id, ChatChannel.PARTICIPANTS, join_msg)
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="You are already a participant in this race",
        )
    await db.refresh(participant)
    db.expire(race, ["relay_teams"])

    room = manager.get_room(race_id)
    if room:
        await room.broadcast_chat_participants(sys_json)

    # Broadcast updated state to spectators and mods
    race = await _get_race_or_404(db, race_id, load_participants=True)
    graph_json = race.seed.graph_json if race.seed else None
    await manager.broadcast_leaderboard(
        race_id,
        leaderboard_entries(race, graph_json),
        graph_json=graph_json,
        project_ghosts=race.projects_ghosts,
    )
    await broadcast_race_state_update(race_id, race)

    # Fire-and-forget: mirror the join to the malenia participant list
    if race.is_public and race.scheduled_at:
        p_task = asyncio.create_task(add_calendar_participant(race.id, user.twitch_username))
        p_task.add_done_callback(lambda t: t.exception() if not t.cancelled() else None)

    return participant_response(participant)


@router.post("/{race_id}/leave", status_code=status.HTTP_204_NO_CONTENT)
async def leave_race(
    race_id: UUID,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
    _sentry: None = Depends(sentry_race_context),
) -> None:
    """Self-remove from a race during setup."""
    race = await _get_race_or_404(db, race_id)

    if race.status != RaceStatus.SETUP:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Can only leave a race in setup status",
        )

    # Find participant
    result = await db.execute(
        select(Participant).where(
            Participant.race_id == race_id,
            Participant.user_id == user.id,
        )
    )
    participant = result.scalar_one_or_none()

    if not participant:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="You are not a participant in this race",
        )

    if participant.status == ParticipantStatus.DISQUALIFIED or participant.debug_flags:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="This participation is under review",
        )

    # Organizer cannot leave their own race
    if user.id == race.organizer_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Organizer cannot leave their own race",
        )

    display = user.twitch_display_name or user.twitch_username
    await relay_teams_api.vacate_team(db, race, participant)
    await db.delete(participant)
    sys_json = await persist_system_chat(
        db, race_id, ChatChannel.PARTICIPANTS, f"{display} has left the race"
    )
    await db.commit()
    db.expire(race, ["relay_teams"])

    # Fire-and-forget: mirror the leave to the malenia participant list
    if race.is_public and race.scheduled_at:
        p_task = asyncio.create_task(remove_calendar_participant(race.id, user.twitch_username))
        p_task.add_done_callback(lambda t: t.exception() if not t.cancelled() else None)

    room = manager.get_room(race_id)
    if room:
        await room.broadcast_chat_participants(sys_json)

    # Broadcast updated state to spectators and mods
    race = await _get_race_or_404(db, race_id, load_participants=True)
    graph_json = race.seed.graph_json if race.seed else None
    await manager.broadcast_leaderboard(
        race_id,
        leaderboard_entries(race, graph_json),
        graph_json=graph_json,
        project_ghosts=race.projects_ghosts,
    )
    await broadcast_race_state_update(race_id, race)


@router.post("/{race_id}/cast-join", response_model=RaceDetailResponse)
async def cast_join(
    race_id: UUID,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_not_banned),
    _sentry: None = Depends(sentry_race_context),
) -> RaceDetailResponse:
    """Self-register as a caster for a race."""
    race = await _get_race_or_404(db, race_id, load_participants=True, load_casters=True)

    if race.status not in (RaceStatus.SETUP, RaceStatus.RUNNING):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Can only join as caster during setup or running",
        )

    # Mutual exclusion: cannot be both participant and caster
    for p in race.participants:
        if p.user_id == user.id:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="You are a participant in this race",
            )

    # Check not already a caster
    for c in race.casters:
        if c.user_id == user.id:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="You are already a caster for this race",
            )

    caster = Caster(race_id=race.id, user_id=user.id)
    db.add(caster)
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="You are already a caster for this race",
        )

    # Expire cached race so reload fetches fresh casters
    db.expire(race)
    race = await _get_race_or_404(
        db, race_id, load_participants=True, load_casters=True, load_invites=True
    )
    return _race_detail_response(race, user=user)


@router.post("/{race_id}/cast-leave", response_model=RaceDetailResponse)
async def cast_leave(
    race_id: UUID,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
    _sentry: None = Depends(sentry_race_context),
) -> RaceDetailResponse:
    """Self-remove as a caster from a race."""
    race = await _get_race_or_404(db, race_id)

    result = await db.execute(
        select(Caster).where(
            Caster.race_id == race.id,
            Caster.user_id == user.id,
        )
    )
    caster = result.scalar_one_or_none()

    if not caster:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="You are not a caster for this race",
        )

    await db.delete(caster)
    await db.commit()

    db.expire(race)
    race = await _get_race_or_404(
        db, race_id, load_participants=True, load_casters=True, load_invites=True
    )
    return _race_detail_response(race, user=user)


@router.post("/{race_id}/start", response_model=RaceResponse)
async def start_race(
    race_id: UUID,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
    _sentry: None = Depends(sentry_race_context),
) -> RaceResponse:
    """Start the race immediately."""
    race = await _get_race_or_404(db, race_id, load_participants=True, load_casters=True)
    _require_organizer(race, user)

    if race.status != RaceStatus.SETUP:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Race has already started or finished",
        )

    if race.seeds_released_at is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Seeds must be released before starting the race",
        )

    # started_at is the effective gameplay start (after countdown), so
    # race_ends_at and registration_closes_at reflect real play time.
    started_at = datetime.now(UTC) + timedelta(seconds=settings.countdown_seconds)

    # Two participants make a race. A trusted organizer may start alone when a
    # late-join window lets the field join the running race; an admin, with anyone.
    # A relay race has its own rule, for every role: late join is excluded from it.
    trusted = user.role.at_least(UserRole.TRUSTED)
    if race.is_relay:
        min_participants = 0
        # Teams and members change together: the team rows are locked first,
        # and the start is judged on the teams and members read again under
        # those locks (a first runner may have left or moved since the load).
        await lock_race_teams(db, race.id)
        race = await _get_race_or_404(
            db, race_id, load_participants=True, load_casters=True, fresh=True
        )
        relay_error = relay_start_error(race)
        if relay_error is not None:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=relay_error)
        room = manager.get_room(race.id)
        # A holder not connected is offline from the race start: the 60 s run
        # from the countdown's end.
        prepare_relay_start(race, connected=room.mods if room else (), now=started_at)
    elif user.role.at_least(UserRole.ADMIN):
        min_participants = 0
    elif trusted and race.late_join_window_minutes is not None:
        min_participants = 1
    else:
        min_participants = 2
    if len(race.participants) < min_participants:
        if min_participants == 1:
            detail = "At least 1 participant is required to start a race"
        elif trusted:
            detail = (
                "At least 2 participants are required to start a race without a late-join window"
            )
        else:
            detail = "At least 2 participants are required to start a race"
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=detail)

    await _transition_status(
        db, race, [RaceStatus.SETUP], RaceStatus.RUNNING, started_at=started_at
    )

    start_msg = "The race has started."
    start_participants_json = await persist_system_chat(
        db, race_id, ChatChannel.PARTICIPANTS, start_msg
    )
    start_public_json = await persist_system_chat(db, race_id, ChatChannel.PUBLIC, start_msg)
    await db.commit()
    await db.refresh(race)

    # Notify connected clients
    started_iso = race.started_at.isoformat() if race.started_at else None
    await broadcast_race_start(
        race_id,
        started_at=started_iso,
        graph_json=race.seed.graph_json if race.seed else None,
        countdown_seconds=settings.countdown_seconds,
        reveal_exits=race.mode == RunMode.SET_SEED,
        # A relay race: only each team's holder gets the start zone, a runner
        # waiting for the baton shows no exits.
        zone_update_to=(
            {t.holder_id for t in race.relay_teams if t.holder_id is not None}
            if race.is_relay
            else None
        ),
    )
    # Push the refreshed RaceInfo (race_ends_at, etc.) so mods that authed
    # while the race was in setup pick up the now-populated deadlines without
    # waiting for a PATCH /races. Spectators get the same data via
    # broadcast_race_state_update below; the redundancy is idempotent.
    await broadcast_race_info_update(race)
    await broadcast_race_state_update(race_id, race)

    # Mark participant spectator connections as playing
    room = manager.get_room(race_id)
    if room:
        room.mark_participants_playing()
        # But not the ones the start finds out of the run (a runner disqualified
        # before a reset): their page is past the spoiler wall, as it is after a
        # reload.
        for p in race.participants:
            if p.status in TERMINAL_PARTICIPANT_STATUSES:
                room.set_participant_status(p.user_id, p.status)
        await room.broadcast_chat_participants(start_participants_json)
        await room.broadcast_chat_public(start_public_json, race)
        if race.is_relay and race.seed is not None:
            # The start gave each team its holder and status: every connected
            # member's mod learns its own role now, not at the holder's first
            # report.
            graph = race.seed.graph_json
            for row in leaderboard_entries(race, graph):
                if isinstance(row, RelayTeamRow):
                    await send_row_relay_updates(room, row, graph)

    # Fire-and-forget Discord notification (public races only). Speedrun and Set
    # Seed races are announced at creation only.
    if race.is_public and race.mode == RunMode.NORMAL:
        registration_closes_at, _ = compute_late_join_deadlines(race)
        task = asyncio.create_task(
            notify_race_started(
                race_name=race.name,
                race_id=str(race.id),
                pool=race.seed.pool if race.seed else None,
                participant_count=len(race.participants),
                organizer_name=race.organizer.twitch_display_name or race.organizer.twitch_username,
                organizer_avatar_url=race.organizer.twitch_avatar_url,
                registration_closes_at=registration_closes_at,
            )
        )
        task.add_done_callback(lambda t: t.exception() if not t.cancelled() else None)

    # Fire-and-forget: set Discord event to ACTIVE
    if race.discord_event_id:
        ev_task = asyncio.create_task(set_event_status(race.discord_event_id, 2))
        ev_task.add_done_callback(lambda t: t.exception() if not t.cancelled() else None)

    return race_response(race, user)


@router.post("/{race_id}/reroll-seed", response_model=RaceDetailResponse)
async def reroll_seed(
    race_id: UUID,
    body: RerollSeedRequest | None = None,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
    _sentry: None = Depends(sentry_race_context),
) -> RaceDetailResponse:
    """Re-roll the seed.

    Regular races may only be rerolled while in SETUP. Daily Seeds, by
    contrast, may be rerolled while RUNNING by an admin to recover from a
    bad seed; in that case every participant's progress is reset and the
    public chat receives an explicit invalidation message.
    """
    race = await _get_race_or_404(
        db, race_id, load_participants=True, load_casters=True, load_invites=True
    )
    _require_organizer(race, user)

    is_daily = race.daily_date is not None
    if not is_daily and race.status != RaceStatus.SETUP:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Can only re-roll seed for setup races",
        )
    if is_daily and race.status != RaceStatus.RUNNING:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Can only re-roll a daily seed while it is running",
        )

    report_buggy = body.report_buggy if body else False
    logger.info(
        "Seed reroll requested: race=%s, by=%s, report=%s, daily=%s",
        race_id,
        user.twitch_username,
        report_buggy,
        is_daily,
    )
    race = await apply_seed_reroll(
        db,
        race,
        reporter_id=user.id if report_buggy else None,
        report_reason=body.report_reason if body and report_buggy else None,
    )
    return _race_detail_response(race, user=user)


async def apply_seed_reroll(
    db: AsyncSession,
    race: Race,
    *,
    reporter_id: UUID | None = None,
    report_reason: str | None = None,
    count_as_reroll: bool = True,
) -> Race:
    """Draw a new seed for a race whose reroll the caller allowed, and tell everyone.

    Bumps the race version (optimistic lock), re-gates a SETUP race's seeds,
    resets a Daily Seed's progress, announces the reroll in the participants
    chat and broadcasts the new state to spectators and mods. ``race`` must
    have its seed loaded (and its participants for a Daily Seed); the race is
    re-fetched with every relationship before the broadcasts.

    Returns:
        The race re-fetched with its relationships.

    Raises:
        HTTPException: 409 when a speedrun race's pool is at its floor or the
            race changed concurrently, 400 when no seed can be drawn, for a
            Set Seed race, or for a speedrun race without a seed report and
            a reason. Nothing is committed then; a caller that goes on rolls
            the session back.
    """
    race_id = race.id
    is_daily = race.daily_date is not None
    if race.is_relay:
        # Teams and members change together: the team rows are locked first,
        # before the race's own row (the start's order).
        await lock_race_teams(db, race.id)
    try:
        await reroll_seed_for_race(
            db,
            race,
            reporter_id=reporter_id,
            report_reason=report_reason,
            count_as_reroll=count_as_reroll,
        )
    except SpeedrunFloorError as e:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(e)) from e
    except ValueError as e:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(e),
        ) from e

    # Optimistic locking: atomic version bump.
    # For dailies, seeds are released immediately so participants can grab
    # the new pack without waiting for an organizer; for setup races we
    # keep seeds gated until the explicit /release-seeds call.
    now = datetime.now(UTC)
    current_version = race.version
    new_seeds_released_at = now if is_daily else None
    result = await db.execute(
        update(Race)
        .where(
            Race.id == race.id,
            Race.version == current_version,
        )
        .values(
            version=current_version + 1,
            seed_id=race.seed_id,
            seed_played=race.seed_played,
            seed_was_seen=race.seed_was_seen,
            rerolled_seed_ids=race.rerolled_seed_ids,
            rerolled_without_report=race.rerolled_without_report,
            seeds_released_at=new_seeds_released_at,
        )
    )
    if result.rowcount == 0:  # type: ignore[attr-defined]
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Race was modified concurrently, please retry",
        )
    race.version = current_version + 1
    race.seeds_released_at = new_seeds_released_at

    if is_daily:
        for p in race.participants:
            if p.status == ParticipantStatus.DISQUALIFIED:
                # A disqualification is history, not progress: it survives a
                # restart until the race staff cancel it.
                continue
            reset_participant_progress(p)

        # Re-derive streak state for any user who had qualified for this
        # daily before the reroll: their qualifying zone_history has just
        # been wiped above, so the streak service must roll back to match.
        from speedfog_racing.services.daily_streak_service import (
            rollback_streak_for_reroll,
        )

        await rollback_streak_for_reroll(db, race)

    if race.is_relay:
        # A relay race never is a daily; a reroll in setup finds fresh teams, kept
        # so (their rows are locked since the top).
        reset_relay_race(race)

    # Reroll always announces in the participants chat. The daily page
    # surfaces that channel to anyone with a participant row, so affected
    # players see the message even though spectators never read it.
    message = (
        "Seed has been rerolled. All previous runs are invalidated."
        if is_daily
        else "Seed has been rerolled"
    )
    sys_json = await persist_system_chat(db, race_id, ChatChannel.PARTICIPANTS, message)
    await db.commit()

    room = manager.get_room(race_id)
    if room:
        await room.broadcast_chat_participants(sys_json)

    # Re-fetch with all relationships before broadcasting downstream state.
    race = await _get_race_or_404(
        db, race_id, load_participants=True, load_casters=True, load_invites=True
    )
    if is_daily:
        graph_json = race.seed.graph_json if race.seed else None
        await manager.broadcast_leaderboard(
            race_id,
            leaderboard_entries(race, graph_json),
            graph_json=graph_json,
            project_ghosts=race.projects_ghosts,
        )
    await broadcast_race_state_update(race_id, race)
    # race_state is spectator-only; mods learn the new seed_id (to flag a stale
    # loaded pack) through race_info_update, which reaches mods + spectators.
    await broadcast_race_info_update(race)
    return race


@router.post("/{race_id}/release-seeds", response_model=RaceDetailResponse)
async def release_seeds(
    race_id: UUID,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
    _sentry: None = Depends(sentry_race_context),
) -> RaceDetailResponse:
    """Release seeds so participants can download their packs."""
    race = await _get_race_or_404(
        db, race_id, load_participants=True, load_casters=True, load_invites=True
    )
    _require_organizer(race, user)

    if race.status != RaceStatus.SETUP:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Can only release seeds for setup races",
        )

    if race.seeds_released_at is not None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Seeds are already released",
        )

    # Atomic update with optimistic locking
    now = datetime.now(UTC)
    current_version = race.version
    result = await db.execute(
        update(Race)
        .where(Race.id == race.id, Race.version == current_version)
        .values(seeds_released_at=now, version=current_version + 1)
    )
    if result.rowcount == 0:  # type: ignore[attr-defined]
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Race was modified concurrently, please retry",
        )
    race.seeds_released_at = now
    race.version = current_version + 1
    sys_json = await persist_system_chat(
        db, race_id, ChatChannel.PARTICIPANTS, "Seeds have been released"
    )
    await db.commit()
    room = manager.get_room(race_id)
    if room:
        await room.broadcast_chat_participants(sys_json)

    # Notify connected clients
    await broadcast_race_state_update(race_id, race)

    race = await _get_race_or_404(
        db, race_id, load_participants=True, load_casters=True, load_invites=True
    )
    return _race_detail_response(race, user=user)


@router.post("/{race_id}/reset", response_model=RaceResponse)
async def reset_race(
    race_id: UUID,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
    _sentry: None = Depends(sentry_race_context),
) -> RaceResponse:
    """Reset a race back to SETUP status, clearing all participant progress."""
    race = await _get_race_or_404(db, race_id, load_participants=True, load_casters=True)
    _require_organizer(race, user)

    if race.status not in (RaceStatus.RUNNING, RaceStatus.FINISHED):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Can only reset a running or finished race",
        )
    if race.mode == RunMode.SPEEDRUN:
        # A reset would replay the same seed, and the second attempt would
        # count as blind.
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="A speedrun race cannot be reset: create a new race instead",
        )

    # Close all WebSocket connections before mutating state
    await manager.close_room(race_id, code=1000, reason="Race reset")

    if race.is_relay:
        # Teams and members change together: the team rows are locked first,
        # before the race's own row (the start's order). The members are then
        # read again: a member's own write (its save validated) is committed
        # outside the team's lock, and one landing since the race was loaded
        # would otherwise survive the reset.
        await lock_race_teams(db, race.id)
        await db.execute(
            select(Participant)
            .where(Participant.race_id == race.id)
            .options(selectinload(Participant.user))
            .execution_options(populate_existing=True)
        )

    # Back in SETUP with a played seed: a reroll or a deletion keeps it CONSUMED.
    await _transition_status(
        db,
        race,
        [RaceStatus.RUNNING, RaceStatus.FINISHED],
        RaceStatus.SETUP,
        started_at=None,
        seed_played=True,
    )

    for p in race.participants:
        if p.status == ParticipantStatus.DISQUALIFIED:
            # A disqualification is history, not progress: it survives a
            # restart until the race staff cancel it.
            continue
        reset_participant_progress(p)

    if race.is_relay:
        reset_relay_race(race)

    # The IGT cutoff came from the run's finishes: the replay's first finisher
    # sets a fresh one.
    race.igt_cutoff_ms = None

    await db.commit()

    # Re-query with eager-loaded relationships (refresh only reloads columns)
    race = await _get_race_or_404(db, race.id, load_participants=True)

    return race_response(race, user)


@router.post("/{race_id}/finish", response_model=RaceResponse)
async def finish_race(
    race_id: UUID,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
    _sentry: None = Depends(sentry_race_context),
) -> RaceResponse:
    """Force finish a running race."""
    race = await _get_race_or_404(db, race_id, load_participants=True, load_casters=True)
    _require_organizer(race, user)

    if race.status != RaceStatus.RUNNING:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Can only force-finish a running race",
        )

    if race.is_relay:
        # The team rows before the race's own row, the order of every relay
        # write (``finalize_race`` puts the teams out under these locks).
        await lock_race_teams(db, race.id)

    await _transition_status(
        db, race, [RaceStatus.RUNNING], RaceStatus.FINISHED, finished_at=datetime.now(UTC)
    )

    race = await _get_race_or_404(db, race.id, load_participants=True, load_casters=True)
    await finalize_race(db, race, forced=True)

    return race_response(race, user)


@router.post("/{race_id}/abandon", response_model=RaceResponse)
async def abandon_race(
    race_id: UUID,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
    _sentry: None = Depends(sentry_race_context),
) -> RaceResponse:
    """Abandon a running race as a participant."""
    race = await _get_race_or_404(db, race_id, load_participants=True, load_casters=True)

    if race.status != RaceStatus.RUNNING:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Can only abandon a running race",
        )

    # Find current user's participation
    participant = next((p for p in race.participants if p.user_id == user.id), None)
    if not participant:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="You are not a participant in this race",
        )

    if participant.status not in _IN_THE_RACE:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Cannot abandon: current status is '{participant.status.value}'",
        )

    if race.is_relay and participant.relay_team_id is not None:
        # Alone: the team plays on without them (a baton they held is free at once).
        race = await _relay_member_out(
            db,
            race_id,
            participant.id,
            verb="abandon",
            line=(ChatChannel.PUBLIC, "{name} has abandoned the race."),
        )
        return race_response(race, user)

    participant.status = ParticipantStatus.ABANDONED

    # Daily streak: a player abandoning a daily without having qualified
    # commits to a missed day, so apply the close-day branch immediately
    # rather than waiting for the next 08:00 rotation tick. The unique
    # (race_id, user_id) constraint forbids re-joining, so there's no
    # recovery window to protect. The 08:00 tick still picks up silent
    # no-shows; its NOT EXISTS guard skips users settled here.
    from speedfog_racing.services.daily_streak_service import (
        apply_close_day_to_user,
        qualifies_for_streak,
    )

    streak_result = None
    if race.daily_date is not None and not qualifies_for_streak(participant.zone_history):
        streak_result = await apply_close_day_to_user(
            db, user_id=user.id, daily_date=race.daily_date
        )

    display = user.twitch_display_name or user.twitch_username
    abandon_msg = (
        f"{display} abandoned the daily seed."
        if race.daily_date is not None
        else f"{display} has abandoned the race."
    )
    sys_json = await persist_system_chat(db, race_id, ChatChannel.PUBLIC, abandon_msg)
    await db.commit()

    # Re-query with eager-loaded relationships
    race = await _get_race_or_404(db, race_id, load_participants=True, load_casters=True)

    # Unlock PUBLIC chat channel for abandoned participant
    room = manager.get_room(race_id)
    if room:
        room.set_participant_status(user.id, ParticipantStatus.ABANDONED)

    if room:
        await room.broadcast_chat_public(sys_json, race)

    # Broadcast updates
    graph_json = race.seed.graph_json if race.seed else None
    await manager.broadcast_leaderboard(
        race_id,
        leaderboard_entries(race, graph_json),
        graph_json=graph_json,
        project_ghosts=race.projects_ghosts,
    )
    await broadcast_race_state_update(race_id, race)

    if streak_result is not None:
        streak_state, freeze_used = streak_result
        await manager.send_daily_streak_update_to_user(
            race_id,
            user.id,
            current=streak_state.current_streak,
            best=streak_state.best_streak,
            freeze_count=streak_state.freeze_count,
            freeze_consumed_for=race.daily_date if freeze_used else None,
        )

    # Check auto-finish
    race_transitioned = await check_race_auto_finish(db, race)
    if race_transitioned:
        finished_msg = (
            "The daily seed is over." if race.daily_date is not None else "The race has finished."
        )
        fin_public_json = await persist_system_chat(db, race_id, ChatChannel.PUBLIC, finished_msg)
        await db.commit()
        race = await _get_race_or_404(db, race_id, load_participants=True, load_casters=True)
        await broadcast_race_state_update(race_id, race)
        await manager.broadcast_race_status(race_id, "finished")
        if room:
            await room.broadcast_chat_public(fin_public_json, race)
        fire_race_finished_notifications(race)

    return race_response(race, user)


@router.delete("/{race_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_race(
    race_id: UUID,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
    _sentry: None = Depends(sentry_race_context),
) -> None:
    """Delete a race and all associated data."""
    race = await _get_race_or_404(db, race_id)
    _require_organizer(race, user)

    await manager.close_room(race_id, code=4001, reason="Race deleted")

    # Delete invites explicitly (belt-and-suspenders with ORM cascade)
    await db.execute(delete(Invite).where(Invite.race_id == race_id))

    # A SETUP race's unplayed seed may have been seen (its map reaches every
    # spectator), released or not: it becomes SEEN, as on a reroll (see
    # reroll_seed_for_race), or AVAILABLE again in a training pool, whose
    # seeds are shared practice seeds. A played seed (a started race, or a
    # reset one: seed_played) stays CONSUMED. A Set Seed race's seed was
    # never drawn from the pool: its status is left alone.
    if (
        race.seed_id
        and race.status == RaceStatus.SETUP
        and not race.seed_played
        and race.mode != RunMode.SET_SEED
    ):
        result = await db.execute(select(Seed).where(Seed.id == race.seed_id))
        seed = result.scalar_one_or_none()
        if seed and seed.status != SeedStatus.DISCARDED:
            seed.status = (
                SeedStatus.AVAILABLE if _is_training(_pool_config(seed.pool)) else SeedStatus.SEEN
            )

    discord_event_id = race.discord_event_id
    malenia_event_id = race.malenia_event_id

    await db.delete(race)
    await db.commit()

    # Fire-and-forget: delete the calendar event on both providers
    if discord_event_id or malenia_event_id:
        task = asyncio.create_task(
            delete_calendar_events(
                discord_event_id=discord_event_id, malenia_event_id=malenia_event_id
            )
        )
        task.add_done_callback(lambda t: t.exception() if not t.cancelled() else None)


# =============================================================================
# Seed Pack Download Endpoints
# =============================================================================


@router.get("/{race_id}/seed-pack-ticket", response_model=DownloadTicketResponse)
async def create_seed_pack_ticket(
    race_id: UUID,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
    _sentry: None = Depends(sentry_race_context),
) -> DownloadTicketResponse:
    """Mint a short-lived signed ticket for a native seed-pack download.

    Runs the same gating as the download endpoint so failures surface in the
    download modal instead of a broken browser download.
    """
    race = await _get_race_or_404(db, race_id)
    if race.seeds_released_at is None:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Seeds have not been released yet",
        )
    result = await db.execute(
        select(Participant).where(Participant.race_id == race_id, Participant.user_id == user.id)
    )
    participant = result.scalar_one_or_none()
    if participant is None:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You are not a participant in this race",
        )
    if not race.seed:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Race has no seed assigned",
        )
    if not Path(race.seed.folder_path).is_file():
        logger.warning("Seed zip missing for race %s (cleaned up)", race_id)
        raise HTTPException(
            status_code=status.HTTP_410_GONE,
            detail="This seed pack is no longer available."
            " Seed files are removed after a race ends.",
        )
    try:
        load_mod_dll(Path(settings.mod_dll_path))
    except ModDllUnavailableError:
        logger.exception("Mod DLL unavailable for race %s seed pack", race_id)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=MOD_DLL_UNAVAILABLE_DETAIL,
        )
    ticket = sign_download_ticket("race", user.id, race_id, datetime.now(UTC))
    return DownloadTicketResponse(ticket=ticket)


@router.get("/{race_id}/my-seed-pack")
async def download_my_seed_pack(
    race_id: UUID,
    t: str | None = Query(None),
    db: AsyncSession = Depends(get_db),
    user_opt: User | None = Depends(get_current_user_optional),
    _sentry: None = Depends(sentry_race_context),
) -> StreamingResponse:
    """Download the authenticated user's personalized seed pack for a race.

    Auth via the bearer header or a signed ``?t=`` download ticket (minted by
    ``/seed-pack-ticket``) so the browser can download natively. Streams the
    original seed zip with an injected per-participant config.
    """
    # Resolve the user from a download ticket or the bearer header.
    if t is not None:
        ticket_user_id = verify_download_ticket(t, "race", race_id, datetime.now(UTC))
        if ticket_user_id is None:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Invalid or expired download ticket",
            )
        user = await db.get(User, ticket_user_id)
        if user is None:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Invalid or expired download ticket",
            )
    elif user_opt is not None:
        user = user_opt
    else:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing authentication token",
            headers={"WWW-Authenticate": "Bearer"},
        )

    race = await _get_race_or_404(db, race_id)

    # Gate download on seed release
    if race.seeds_released_at is None:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Seeds have not been released yet",
        )

    # Find participant by race_id and user_id
    result = await db.execute(
        select(Participant)
        .where(Participant.race_id == race_id, Participant.user_id == user.id)
        .options(selectinload(Participant.user))
    )
    participant = result.scalar_one_or_none()

    if not participant:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You are not a participant in this race",
        )

    if not race.seed:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Race has no seed assigned",
        )

    try:
        config = generate_player_config(participant, race)
        stream, content_length = stream_seed_pack_with_config(
            Path(race.seed.folder_path), config, Path(settings.mod_dll_path)
        )
    except ModDllUnavailableError:
        logger.exception("Mod DLL unavailable for race %s seed pack", race_id)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=MOD_DLL_UNAVAILABLE_DETAIL,
        )
    except FileNotFoundError:
        logger.warning("Seed zip missing for race %s (cleaned up)", race_id)
        raise HTTPException(
            status_code=status.HTTP_410_GONE,
            detail="This seed pack is no longer available."
            " Seed files are removed after a race ends.",
        )

    username = sanitize_filename(user.twitch_username)
    seed_slug = sanitize_filename(race.seed.seed_number)
    filename = f"speedfog_{username}_{seed_slug}.zip"
    return StreamingResponse(
        stream,
        media_type="application/zip",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "Content-Length": str(content_length),
        },
    )
