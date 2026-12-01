"""Admin API routes for seed and system management."""

import logging
import uuid
from datetime import UTC, datetime
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Path, Query, Response, status
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator
from sqlalchemy import case, delete, func, literal, select, union_all
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from speedfog_racing.api.helpers import (
    compute_race_stats,
    race_date,
    race_response,
    user_response,
)
from speedfog_racing.api.races import (
    after_disqualification_change,
    apply_seed_reroll,
    disqualify_relay_member,
    remove_participation,
)
from speedfog_racing.api.speedrun import resolve_seed_or_404
from speedfog_racing.api.stats import (
    forget_event_summaries,
    forget_player_profiles,
    forget_speedrun_caches,
)
from speedfog_racing.api.training import _build_detail_response, _get_session_or_404_public
from speedfog_racing.auth import BAN_MESSAGE, require_admin
from speedfog_racing.database import get_db
from speedfog_racing.discord import fire_ban_notification
from speedfog_racing.models import (
    TERMINAL_PARTICIPANT_STATUSES,
    Caster,
    DailySeedSchedule,
    Event,
    EventSignup,
    Feedback,
    FeedbackSource,
    Invite,
    Participant,
    ParticipantStatus,
    Pool,
    Race,
    RaceStatus,
    Seed,
    SeedStatus,
    TrainingSession,
    TrainingSessionStatus,
    User,
    UserRole,
)
from speedfog_racing.rewards.catalog import BADGES, NAME_TEMPLATES, PHANTOM_SKINS
from speedfog_racing.rewards.service import (
    LifecycleMismatchError,
    RewardsService,
    UnknownRewardError,
)
from speedfog_racing.schemas import (
    ActivityItem,
    ActivityTimelineResponse,
    AdminEventResponse,
    AdminFeedbackItem,
    AdminFeedbackListResponse,
    AttachRaceToEventRequest,
    DailyParticipantActivity,
    EventConfig,
    EventRewardBlockResponse,
    EventRewardGrantResponse,
    EventRewardItemResponse,
    EventRewardRecipientResponse,
    EventRewardsResponse,
    EventUpsertRequest,
    RaceCasterActivity,
    RaceListResponse,
    RaceOrganizerActivity,
    RaceParticipantActivity,
    RaceResponse,
    TrainingActivity,
    TrainingSessionDetailResponse,
    UserResponse,
)
from speedfog_racing.services import (
    discard_pool,
    get_pool,
    get_pool_play_progress,
    get_pool_stats,
    list_pools,
    scan_pool,
)
from speedfog_racing.services.analytics_service import compute_analytics
from speedfog_racing.services.event_rewards import (
    RewardBlock,
    RewardRole,
    compute_reward_blocks,
    grant_reward_block,
    owned_refs,
    reward_catalog_errors,
)
from speedfog_racing.services.event_service import (
    compute_phase,
    event_window,
    first_config_date,
    is_event_joinable,
    load_event,
    parse_slot,
    validate_slot,
)
from speedfog_racing.services.layer_service import get_display_name_for_node
from speedfog_racing.services.pool_service import format_pool_display_name
from speedfog_racing.services.sanctions_service import (
    cancel_session_invalidation,
    disqualify,
    invalidate_session,
)
from speedfog_racing.services.seed_service import effective_speedrun_floor
from speedfog_racing.services.speedrun_service import _is_training, _pool_config
from speedfog_racing.services.stats_service import recalculate_all_stats
from speedfog_racing.websocket.race.manager import manager as race_manager
from speedfog_racing.websocket.training.manager import training_manager
from speedfog_racing.websocket.training.mod import ranked_run_name

logger = logging.getLogger(__name__)

router = APIRouter()


class ScanRequest(BaseModel):
    """Request body for seed pool scan."""

    pool_name: str = "standard"


class ScanResponse(BaseModel):
    """Response for seed pool scan."""

    added: int
    pool_name: str


class DiscardRequest(BaseModel):
    """Request body for discarding pool seeds."""

    pool_name: str


class DiscardResponse(BaseModel):
    """Response for pool discard."""

    discarded: int
    pool_name: str


class PoolStats(BaseModel):
    """Statistics for a single pool."""

    available: int
    seen: int = 0
    consumed: int
    discarded: int = 0
    reported: int = 0


class StatsResponse(BaseModel):
    """Response for seed pool statistics."""

    pools: dict[str, PoolStats]


@router.post("/seeds/scan", response_model=ScanResponse)
async def scan_seeds(
    request: ScanRequest | None = None,
    db: AsyncSession = Depends(get_db),
    _admin: User = Depends(require_admin),
) -> ScanResponse:
    """Scan a seed pool directory and sync with database.

    Requires admin role.
    """
    pool_name = request.pool_name if request else "standard"
    added = await scan_pool(db, pool_name)
    return ScanResponse(added=added, pool_name=pool_name)


@router.get("/seeds/stats", response_model=StatsResponse)
async def get_seeds_stats(
    db: AsyncSession = Depends(get_db),
    _admin: User = Depends(require_admin),
) -> StatsResponse:
    """Get availability statistics for all seed pools.

    Requires admin role.
    """
    stats = await get_pool_stats(db)
    pools = {name: PoolStats(**counts) for name, counts in stats.items()}
    return StatsResponse(pools=pools)


@router.post("/seeds/discard", response_model=DiscardResponse)
async def discard_seeds(
    request: DiscardRequest,
    db: AsyncSession = Depends(get_db),
    _admin: User = Depends(require_admin),
) -> DiscardResponse:
    """Mark every seed of a pool that is not DISCARDED yet as DISCARDED.

    Requires admin role.
    """
    count = await discard_pool(db, request.pool_name)
    return DiscardResponse(discarded=count, pool_name=request.pool_name)


# =============================================================================
# Pool Management
# =============================================================================


class SoloPoolProgress(BaseModel):
    """How far the users who played a training pool the most got through it
    (built from ``training_service.PoolPlayProgress``)."""

    model_config = ConfigDict(from_attributes=True)

    max_played: int
    top_players: list[str]
    exhausted_users: int


class AdminPoolResponse(BaseModel):
    """Admin view of a pool row."""

    name: str
    display_name: str
    type: str = "race"
    enabled: bool
    # Admin override (None: the default applies) and the value in force.
    speedrun_floor: int | None = None
    speedrun_floor_effective: int
    last_scanned_at: datetime | None
    available: int = 0
    seen: int = 0
    consumed: int = 0
    discarded: int = 0
    reported: int = 0
    # None until somebody plays the pool, so always None for race pools.
    solo: SoloPoolProgress | None = None


class UpdatePoolRequest(BaseModel):
    """Request body for PATCH ``/admin/pools/{name}``."""

    enabled: bool | None = None
    # Sent as null clears the override; not sent leaves it alone.
    speedrun_floor: int | None = Field(default=None, ge=0)


@router.get("/pools", response_model=list[AdminPoolResponse])
async def admin_list_pools(
    db: AsyncSession = Depends(get_db),
    _admin: User = Depends(require_admin),
) -> list[AdminPoolResponse]:
    """List every pool (enabled and disabled) with seed counts."""
    pools = await list_pools(db, include_disabled=True)
    stats = await get_pool_stats(db)
    progress = await get_pool_play_progress(db)
    return [
        AdminPoolResponse(
            name=p.name,
            display_name=format_pool_display_name(p),
            type=p.config.get("type", "race"),
            enabled=p.enabled,
            speedrun_floor=p.speedrun_floor,
            speedrun_floor_effective=effective_speedrun_floor(p),
            last_scanned_at=p.last_scanned_at,
            **stats.get(p.name, {}),
            solo=(
                SoloPoolProgress.model_validate(progress[p.name]) if p.name in progress else None
            ),
        )
        for p in pools
    ]


@router.patch("/pools/{name}", response_model=AdminPoolResponse)
async def admin_update_pool(
    name: str,
    request: UpdatePoolRequest,
    db: AsyncSession = Depends(get_db),
    _admin: User = Depends(require_admin),
) -> AdminPoolResponse:
    """Update a pool's runtime state: ``enabled`` and/or ``speedrun_floor``."""
    pool = await get_pool(db, name)
    if pool is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=f"Pool '{name}' does not exist"
        )
    if request.enabled is not None:
        pool.enabled = request.enabled
    if "speedrun_floor" in request.model_fields_set:
        pool.speedrun_floor = request.speedrun_floor
    await db.commit()
    await db.refresh(pool)
    stats = (await get_pool_stats(db)).get(pool.name, {})
    progress = (await get_pool_play_progress(db)).get(pool.name)
    return AdminPoolResponse(
        name=pool.name,
        display_name=format_pool_display_name(pool),
        type=pool.config.get("type", "race"),
        enabled=pool.enabled,
        speedrun_floor=pool.speedrun_floor,
        speedrun_floor_effective=effective_speedrun_floor(pool),
        last_scanned_at=pool.last_scanned_at,
        **stats,
        solo=SoloPoolProgress.model_validate(progress) if progress else None,
    )


# =============================================================================
# Daily Seed Schedule
# =============================================================================


class AdminDailyScheduleEntry(BaseModel):
    """One row of the weekday -> pool rotation used to create Daily Seeds."""

    weekday: int
    pool_name: str
    pool_display_name: str
    deathless: bool


class AdminDailySchedulePoolOption(BaseModel):
    """A pool eligible to be selected for a Daily Seed weekday slot."""

    name: str
    display_name: str


class AdminDailyScheduleResponse(BaseModel):
    """Combined payload for the Daily Seed schedule admin UI: the seven rows
    plus the list of pools an admin is allowed to assign to any weekday.

    ``available_pools`` covers pools that are enabled and not training pools,
    independently of whether they currently have any AVAILABLE seeds. The
    daily creation loop will fail later if the chosen pool runs out of
    seeds, but seedless pools should still be selectable here so admins can
    schedule a pool ahead of scanning its seeds.
    """

    schedule: list[AdminDailyScheduleEntry]
    available_pools: list[AdminDailySchedulePoolOption]


class UpdateDailyScheduleRequest(BaseModel):
    """Partial request body for PATCH ``/admin/daily-schedule/{weekday}``.

    Omitted fields leave the schedule row unchanged.
    """

    pool_name: str | None = None
    deathless: bool | None = None


def _is_training_pool(pool: Pool) -> bool:
    return pool.config.get("type") == "training"


@router.get("/daily-schedule", response_model=AdminDailyScheduleResponse)
async def admin_list_daily_schedule(
    db: AsyncSession = Depends(get_db),
    _admin: User = Depends(require_admin),
) -> AdminDailyScheduleResponse:
    """Return the seven schedule rows (Mon=0 .. Sun=6) plus the list of pools
    an admin can assign to any weekday."""
    rows = (
        (await db.execute(select(DailySeedSchedule).order_by(DailySeedSchedule.weekday)))
        .scalars()
        .all()
    )
    schedule = [
        AdminDailyScheduleEntry(
            weekday=row.weekday,
            pool_name=row.pool_name,
            pool_display_name=format_pool_display_name(row.pool),
            deathless=row.deathless,
        )
        for row in rows
    ]

    pools = await list_pools(db, include_disabled=False)
    available_pools = sorted(
        (
            AdminDailySchedulePoolOption(
                name=pool.name,
                display_name=format_pool_display_name(pool),
            )
            for pool in pools
            if not _is_training_pool(pool)
        ),
        key=lambda opt: opt.display_name.lower(),
    )

    return AdminDailyScheduleResponse(schedule=schedule, available_pools=available_pools)


@router.patch("/daily-schedule/{weekday}", response_model=AdminDailyScheduleEntry)
async def admin_update_daily_schedule(
    request: UpdateDailyScheduleRequest,
    weekday: int = Path(..., ge=0, le=6),
    db: AsyncSession = Depends(get_db),
    _admin: User = Depends(require_admin),
) -> AdminDailyScheduleEntry:
    """Update the pool and/or deathless flag for the given weekday; omitted
    fields are left unchanged. The change applies to the next Daily Seed
    created for that weekday (i.e. next week if the weekday is today, since
    today's race has already been emitted)."""
    pool: Pool | None = None
    if request.pool_name is not None:
        pool = await get_pool(db, request.pool_name)
        if pool is None:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Pool {request.pool_name!r} does not exist",
            )
        if not pool.enabled:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Pool {request.pool_name!r} is disabled",
            )
        if _is_training_pool(pool):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Pool {request.pool_name!r} is a training pool",
            )

    row = await db.get(DailySeedSchedule, weekday)
    if row is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Schedule row for weekday={weekday} is missing",
        )
    if pool is not None:
        row.pool_name = pool.name
    if request.deathless is not None:
        row.deathless = request.deathless
    entry = AdminDailyScheduleEntry(
        weekday=row.weekday,
        pool_name=row.pool_name,
        pool_display_name=format_pool_display_name(pool if pool is not None else row.pool),
        deathless=row.deathless,
    )
    await db.commit()
    return entry


# =============================================================================
# Stats Management
# =============================================================================


@router.post("/stats/recalculate")
async def recalculate_stats(
    _admin: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> dict[str, str]:
    """Refresh seed difficulty scores and replay trait data. Requires admin role."""
    await recalculate_all_stats(db)
    forget_player_profiles()
    return {"status": "ok"}


@router.get("/analytics")
async def get_analytics(
    db: AsyncSession = Depends(get_db),
    _admin: User = Depends(require_admin),
) -> dict[str, object]:
    """Get analytics dashboard data. Requires admin role."""
    return await compute_analytics(db)


# =============================================================================
# User Management
# =============================================================================


class AdminUserResponse(BaseModel):
    """User info for admin management."""

    id: uuid.UUID
    twitch_username: str
    twitch_display_name: str | None
    twitch_avatar_url: str | None
    role: str
    created_at: datetime
    last_seen: datetime | None
    training_count: int = 0
    race_count: int = 0
    daily_count: int = 0
    banned_at: datetime | None = None
    ban_reason: str | None = None

    model_config = {"from_attributes": True}


class UpdateUserRoleRequest(BaseModel):
    """Request body for updating a user's role."""

    role: str


_ALLOWED_ROLE_VALUES = {UserRole.USER.value, UserRole.ORGANIZER.value, UserRole.TRUSTED.value}


_training_count_sq = (
    select(func.count(TrainingSession.id))
    .where(TrainingSession.user_id == User.id)
    .correlate(User)
    .scalar_subquery()
)
_race_count_sq = (
    select(func.count(Participant.id))
    .join(Race, Race.id == Participant.race_id)
    .where(Participant.user_id == User.id, Race.daily_date.is_(None))
    .correlate(User)
    .scalar_subquery()
)
# Intentionally diverges from ``UserStatsResponse.daily_count`` on the
# public profile: this admin tally is registration-driven ("how many
# dailies this user touched"), not played-driven ("how many contributed
# to a streak"). Same shape as ``_race_count_sq`` above.
_daily_count_sq = (
    select(func.count(Participant.id))
    .join(Race, Race.id == Participant.race_id)
    .where(Participant.user_id == User.id, Race.daily_date.is_not(None))
    .correlate(User)
    .scalar_subquery()
)


@router.get("/users", response_model=list[AdminUserResponse])
async def list_users(
    db: AsyncSession = Depends(get_db),
    _admin: User = Depends(require_admin),
) -> list[AdminUserResponse]:
    """List all users ordered by last_seen desc, then created_at desc.

    Requires admin role.
    """
    result = await db.execute(
        select(
            User,
            _training_count_sq.label("training_count"),
            _race_count_sq.label("race_count"),
            _daily_count_sq.label("daily_count"),
        ).order_by(
            User.last_seen.desc().nulls_last(),
            User.created_at.desc(),
        )
    )
    return [
        AdminUserResponse(
            **{
                c.key: getattr(row.User, c.key)
                for c in User.__table__.columns
                if c.key in AdminUserResponse.model_fields
            },
            training_count=row.training_count,
            race_count=row.race_count,
            daily_count=row.daily_count,
        )
        for row in result.all()
    ]


@router.patch("/users/{user_id}", response_model=AdminUserResponse)
async def update_user_role(
    user_id: uuid.UUID,
    request: UpdateUserRoleRequest,
    db: AsyncSession = Depends(get_db),
    _admin: User = Depends(require_admin),
) -> AdminUserResponse:
    """Update a user's role. Cannot set admin via this endpoint.

    Requires admin role.
    """
    if request.role not in _ALLOWED_ROLE_VALUES:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Role must be one of: {', '.join(sorted(_ALLOWED_ROLE_VALUES))}",
        )

    result = await db.execute(select(User).where(User.id == user_id))
    user = result.scalar_one_or_none()
    if not user:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="User not found",
        )

    if user.role == UserRole.ADMIN:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Cannot change an admin's role",
        )

    user.role = UserRole(request.role)
    await db.commit()
    await db.refresh(user)
    return await _admin_user_response(db, user)


async def _admin_user_response(db: AsyncSession, user: User) -> AdminUserResponse:
    """One user's admin row, with the same run counts as the users list."""
    counts = await db.execute(
        select(
            _training_count_sq.label("training_count"),
            _race_count_sq.label("race_count"),
            _daily_count_sq.label("daily_count"),
        ).where(User.id == user.id)
    )
    row = counts.one()
    return AdminUserResponse(
        **{
            c.key: getattr(user, c.key)
            for c in User.__table__.columns
            if c.key in AdminUserResponse.model_fields
        },
        training_count=row.training_count,
        race_count=row.race_count,
        daily_count=row.daily_count,
    )


class BanRequest(BaseModel):
    """Why an admin bans an account."""

    reason: str = Field(min_length=1, max_length=500)

    @field_validator("reason")
    @classmethod
    def _strip(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("reason must not be blank")
        return stripped


@router.post("/users/{user_id}/ban", response_model=AdminUserResponse)
async def ban_user(
    user_id: uuid.UUID,
    request: BanRequest,
    db: AsyncSession = Depends(get_db),
    admin: User = Depends(require_admin),
) -> AdminUserResponse:
    """Ban an account (admin only, never an admin or oneself)."""
    target = await db.get(User, user_id)
    if target is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found")
    if target.id == admin.id or target.role == UserRole.ADMIN:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Cannot ban this user")
    if target.banned_at is None:
        target.banned_at = datetime.now(UTC)
        target.banned_by_id = admin.id
        target.ban_reason = request.reason
        await db.commit()
        await _apply_ban_side_effects(db, target, by=admin)
        fire_ban_notification(
            player_name=target.twitch_display_name or target.twitch_username,
            reason=target.ban_reason,
            by_name=admin.twitch_display_name or admin.twitch_username,
            lifted=False,
        )
    return await _admin_user_response(db, target)


@router.delete("/users/{user_id}/ban", response_model=AdminUserResponse)
async def unban_user(
    user_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    admin: User = Depends(require_admin),
) -> AdminUserResponse:
    """Lift a ban (admin only). Nothing removed at ban time is restored."""
    target = await db.get(User, user_id)
    if target is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found")
    was_banned = target.banned_at is not None
    target.banned_at = None
    target.banned_by_id = None
    target.ban_reason = None
    await db.commit()
    if was_banned:
        fire_ban_notification(
            player_name=target.twitch_display_name or target.twitch_username,
            reason=None,
            by_name=admin.twitch_display_name or admin.twitch_username,
            lifted=True,
        )
    return await _admin_user_response(db, target)


class InvalidateRunRequest(BaseModel):
    """Why an admin invalidates a ranked solo run."""

    reason: str = Field(min_length=1, max_length=500)

    @field_validator("reason")
    @classmethod
    def _strip(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("reason must not be blank")
        return stripped


@router.put("/training/{session_id}/invalidation", response_model=TrainingSessionDetailResponse)
async def invalidate_training_session(
    session_id: uuid.UUID,
    request: InvalidateRunRequest,
    db: AsyncSession = Depends(get_db),
    admin: User = Depends(require_admin),
) -> TrainingSessionDetailResponse:
    """Invalidate a ranked solo run: it leaves boards, seed pages and records."""
    session = await _get_session_or_404_public(db, session_id)
    try:
        invalidate_session(session, by_id=admin.id, reason=request.reason, now=datetime.now(UTC))
    except ValueError as e:
        detail = (
            "Only a ranked solo run can be invalidated"
            if session.invalidated_at is None
            else "Already invalidated"
        )
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=detail) from e
    await db.commit()
    forget_speedrun_caches()
    return _build_detail_response(session, include_debug_flags=True)


@router.delete("/training/{session_id}/invalidation", response_model=TrainingSessionDetailResponse)
async def cancel_training_session_invalidation(
    session_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    _admin: User = Depends(require_admin),
) -> TrainingSessionDetailResponse:
    """Undo an invalidation (admin only)."""
    session = await _get_session_or_404_public(db, session_id)
    try:
        cancel_session_invalidation(session)
    except ValueError as e:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail="Not invalidated"
        ) from e
    await db.commit()
    forget_speedrun_caches()
    return _build_detail_response(session, include_debug_flags=True)


async def _apply_ban_side_effects(db: AsyncSession, user: User, *, by: User) -> None:
    """What a ban does to the user's pending and running entries.

    Races not started: the entry is removed, unless it is under review
    (detections or a disqualification), which stays as evidence. Races in
    progress: the entry is disqualified (on a relay race, the runner alone:
    the team plays on with its other members). Pending invitations, signups
    to events still open and active training sessions go; open mod
    connections are closed and open spectator connections lose the chat.
    """
    now = datetime.now(UTC)
    participations = (
        (
            await db.execute(
                select(Participant)
                .where(Participant.user_id == user.id)
                .options(selectinload(Participant.race), selectinload(Participant.user))
            )
        )
        .scalars()
        .all()
    )
    for participant in participations:
        race = participant.race
        if race.status == RaceStatus.SETUP:
            if participant.debug_flags or participant.status == ParticipantStatus.DISQUALIFIED:
                continue
            await remove_participation(db, race, participant)
        elif (
            race.status == RaceStatus.RUNNING
            and participant.status not in TERMINAL_PARTICIPANT_STATUSES
        ):
            if race.is_relay and participant.relay_team_id is not None:
                disqualified = await disqualify_relay_member(
                    db,
                    race.id,
                    participant.id,
                    by_id=by.id,
                    reason="Account banned",
                    now=now,
                    team=False,
                    only_in_race=True,
                )
            else:
                disqualify(participant, by_id=by.id, reason="Account banned", now=now)
                await db.commit()
                disqualified = True
            if disqualified:
                await after_disqualification_change(
                    db, race.id, participant, by=by, cancelled=False
                )
            await race_manager.close_mod(race.id, participant.id, code=4003, reason=BAN_MESSAGE)

    await db.execute(
        delete(Invite).where(
            func.lower(Invite.twitch_username) == user.twitch_username.lower(),
            Invite.accepted.is_(False),
        )
    )
    signups = (
        (
            await db.execute(
                select(EventSignup)
                .where(EventSignup.user_id == user.id)
                .options(selectinload(EventSignup.event))
            )
        )
        .scalars()
        .all()
    )
    for signup in signups:
        if is_event_joinable(signup.event, now):
            await db.delete(signup)
    sessions = (
        (
            await db.execute(
                select(TrainingSession).where(
                    TrainingSession.user_id == user.id,
                    TrainingSession.status == TrainingSessionStatus.ACTIVE,
                )
            )
        )
        .scalars()
        .all()
    )
    for session in sessions:
        # Same rule as abandoning a session by hand.
        session.status = (
            TrainingSessionStatus.ABANDONED
            if session.zone_history
            else TrainingSessionStatus.CANCELLED
        )
        session.finished_at = now
    await db.commit()
    for session in sessions:
        await training_manager.close_mod(session.id, code=4003, reason=BAN_MESSAGE)
    race_manager.mark_user_banned(user.id)


# =============================================================================
# Global Activity Feed
# =============================================================================


@router.get(
    "/activity",
    response_model=ActivityTimelineResponse,
    response_model_exclude_none=True,
)
async def get_global_activity(
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=20, ge=1, le=100),
    db: AsyncSession = Depends(get_db),
    _admin: User = Depends(require_admin),
) -> ActivityTimelineResponse:
    """Get a global activity feed across all users.

    Requires admin role.
    """
    # Pagination is performed at the SQL level via a UNION ALL of (date, kind,
    # source_id) tuples, so only the page's rows are hydrated. The four sources
    # are: participants, organizers (non-daily races whose organizer did not
    # also participate), casters, and training sessions.
    race_date_col = func.coalesce(Race.started_at, Race.scheduled_at, Race.created_at)

    # Daily races are excluded from the organizer feed (they are system-
    # organized). When the organizer also participated, the participant card is
    # tagged ``is_organizer=True`` instead of duplicating the row.
    organizer_is_participant = (
        select(Participant.id)
        .where(
            Participant.race_id == Race.id,
            Participant.user_id == Race.organizer_id,
        )
        .exists()
    )

    part_sub = select(
        race_date_col.label("d"),
        literal("participant").label("kind"),
        Participant.id.label("source_id"),
    ).join(Race, Race.id == Participant.race_id)

    org_sub = select(
        race_date_col.label("d"),
        literal("organizer").label("kind"),
        Race.id.label("source_id"),
    ).where(Race.daily_date.is_(None), ~organizer_is_participant)

    caster_sub = select(
        race_date_col.label("d"),
        literal("caster").label("kind"),
        Caster.id.label("source_id"),
    ).join(Race, Race.id == Caster.race_id)

    training_sub = select(
        TrainingSession.created_at.label("d"),
        literal("training").label("kind"),
        TrainingSession.id.label("source_id"),
    )

    feed = union_all(part_sub, org_sub, caster_sub, training_sub).subquery()

    total = await db.scalar(select(func.count()).select_from(feed)) or 0

    page_rows = (
        await db.execute(
            select(feed.c.d, feed.c.kind, feed.c.source_id)
            # ``source_id`` ties the order across rows that share a date so
            # adjacent pages don't shuffle items.
            .order_by(feed.c.d.desc(), feed.c.source_id)
            .limit(limit)
            .offset(offset)
        )
    ).all()

    ids_by_kind: dict[str, list[uuid.UUID]] = {
        "participant": [],
        "organizer": [],
        "caster": [],
        "training": [],
    }
    for row in page_rows:
        ids_by_kind[row.kind].append(row.source_id)

    participants_by_id: dict[uuid.UUID, Participant] = {}
    if ids_by_kind["participant"]:
        part_result = await db.execute(
            select(Participant)
            .where(Participant.id.in_(ids_by_kind["participant"]))
            .options(
                selectinload(Participant.user),
                selectinload(Participant.race).selectinload(Race.seed),
            )
        )
        participants_by_id = {p.id: p for p in part_result.scalars().all()}

    org_races_by_id: dict[uuid.UUID, Race] = {}
    if ids_by_kind["organizer"]:
        org_result = await db.execute(
            select(Race)
            .where(Race.id.in_(ids_by_kind["organizer"]))
            .options(selectinload(Race.organizer))
        )
        org_races_by_id = {r.id: r for r in org_result.scalars().all()}

    casters_by_id: dict[uuid.UUID, Caster] = {}
    if ids_by_kind["caster"]:
        caster_result = await db.execute(
            select(Caster)
            .where(Caster.id.in_(ids_by_kind["caster"]))
            .options(selectinload(Caster.user), selectinload(Caster.race))
        )
        casters_by_id = {c.id: c for c in caster_result.scalars().all()}

    trainings_by_id: dict[uuid.UUID, TrainingSession] = {}
    if ids_by_kind["training"]:
        training_result = await db.execute(
            select(TrainingSession)
            .where(TrainingSession.id.in_(ids_by_kind["training"]))
            .options(
                selectinload(TrainingSession.user),
                selectinload(TrainingSession.seed),
            )
        )
        trainings_by_id = {t.id: t for t in training_result.scalars().all()}

    page_race_ids: set[uuid.UUID] = set(org_races_by_id.keys())
    for participant in participants_by_id.values():
        page_race_ids.add(participant.race_id)
    total_by_race, starters_by_race, placements = await compute_race_stats(db, list(page_race_ids))

    items: list[ActivityItem] = []
    for row in page_rows:
        if row.kind == "participant":
            p = participants_by_id.get(row.source_id)
            if p is None:
                continue
            race = p.race
            if race.daily_date is not None:
                items.append(
                    DailyParticipantActivity(
                        date=race_date(race),
                        user=user_response(p.user),
                        race_id=race.id,
                        daily_date=race.daily_date,
                        pool_name=race.seed.pool_name if race.seed else "",
                        pool_display_name=(
                            format_pool_display_name(race.seed.pool) if race.seed else None
                        ),
                        status=race.status.value,
                        placement=placements.get((race.id, p.id)),
                        total_starters=starters_by_race.get(race.id, 0),
                        igt_ms=p.igt_ms,
                        death_count=p.death_count,
                        is_mod_connected=race_manager.is_mod_connected(race.id, p.id),
                        mod_version=race_manager.get_mod_version(race.id, p.id),
                    )
                )
            else:
                items.append(
                    RaceParticipantActivity(
                        date=race_date(race),
                        user=user_response(p.user),
                        race_id=race.id,
                        race_name=race.name,
                        status=race.status.value,
                        placement=placements.get((race.id, p.id)),
                        total_starters=starters_by_race.get(race.id, 0),
                        igt_ms=p.igt_ms,
                        death_count=p.death_count,
                        is_mod_connected=race_manager.is_mod_connected(race.id, p.id),
                        mod_version=race_manager.get_mod_version(race.id, p.id),
                        is_organizer=p.user_id == race.organizer_id,
                        mode=race.mode,
                    )
                )
        elif row.kind == "organizer":
            org_race = org_races_by_id.get(row.source_id)
            if org_race is None:
                continue
            items.append(
                RaceOrganizerActivity(
                    date=race_date(org_race),
                    user=user_response(org_race.organizer),
                    race_id=org_race.id,
                    race_name=org_race.name,
                    status=org_race.status.value,
                    participant_count=total_by_race.get(org_race.id, 0),
                    mode=org_race.mode,
                )
            )
        elif row.kind == "caster":
            c = casters_by_id.get(row.source_id)
            if c is None:
                continue
            items.append(
                RaceCasterActivity(
                    date=race_date(c.race),
                    user=user_response(c.user),
                    race_id=c.race.id,
                    race_name=c.race.name,
                    status=c.race.status.value,
                    mode=c.race.mode,
                )
            )
        elif row.kind == "training":
            t = trainings_by_id.get(row.source_id)
            if t is None:
                continue
            items.append(
                TrainingActivity(
                    date=t.created_at,
                    user=user_response(t.user),
                    session_id=t.id,
                    pool_name=t.seed.pool_name,
                    pool_display_name=format_pool_display_name(t.seed.pool),
                    status=t.status.value,
                    igt_ms=t.igt_ms,
                    death_count=t.death_count,
                    is_mod_connected=training_manager.is_mod_connected(t.id),
                    mod_version=training_manager.get_mod_version(t.id),
                    mode=t.mode,
                )
            )

    # ``len(page_rows)`` (not ``len(items)``): if a source row was deleted
    # between the union query and the hydration query, ``items`` may be shorter
    # than ``page_rows``, but the page still consumed that many slots from
    # ``total``.
    has_more = (offset + len(page_rows)) < total
    return ActivityTimelineResponse(items=items, total=total, has_more=has_more)


# =============================================================================
# In-Flight Races
# =============================================================================


@router.get("/races", response_model=RaceListResponse)
async def list_inflight_races(
    db: AsyncSession = Depends(get_db),
    _admin: User = Depends(require_admin),
) -> RaceListResponse:
    """List every non-finished race (SETUP or RUNNING), private ones included.

    Requires admin role. Unlike the public ``/api/races`` feed, this applies no
    visibility filter, so an admin sees private races they are not part of.
    Daily Seed races are excluded; they have their own surfaces under /daily and
    the admin daily schedule. Event qualifier seeds stay listed: this list is
    where they are attached to and detached from their event slot.
    """
    query = (
        select(Race)
        .options(
            selectinload(Race.organizer),
            selectinload(Race.seed),
            selectinload(Race.participants).selectinload(Participant.user),
            selectinload(Race.casters).selectinload(Caster.user),
        )
        .where(
            Race.status.in_([RaceStatus.SETUP, RaceStatus.RUNNING]),
            Race.daily_date.is_(None),
        )
        # Running first, then setup (the only two statuses the filter admits);
        # within a status, soonest scheduled first (nulls last), newest created
        # as the tiebreaker. Mirrors the mixed ordering of ``list_races``.
        .order_by(
            case((Race.status == RaceStatus.RUNNING, 0), else_=1),
            case(
                (Race.scheduled_at.is_(None), 1),
                else_=0,
            ),
            Race.scheduled_at.asc(),
            Race.created_at.desc(),
        )
    )
    result = await db.execute(query)
    races = list(result.scalars().all())
    return RaceListResponse(races=[race_response(r) for r in races])


# =============================================================================
# Cheat detections
# =============================================================================

CHEAT_DETECTIONS_LIMIT = 100


class CheatDetectionResponse(BaseModel):
    """A race participant or a ranked solo run whose mod reported game debug
    flags."""

    # A race detection names its participant and race; a ranked solo run, its
    # session, with race_name naming the run as the admin alert does.
    participant_id: uuid.UUID | None = None
    race_id: uuid.UUID | None = None
    session_id: uuid.UUID | None = None
    race_name: str
    user: UserResponse
    debug_flags: dict[str, dict[str, Any]]
    # Display name of every zone named in debug_flags, from the race's seed
    # (falls back to the node id).
    zone_names: dict[str, str]
    last_detected_at: str


@router.get("/cheat-detections", response_model=list[CheatDetectionResponse])
async def list_cheat_detections(
    db: AsyncSession = Depends(get_db),
    _admin: User = Depends(require_admin),
) -> list[CheatDetectionResponse]:
    """Race participants and ranked solo runs with debug flags detected, most
    recent first (capped). Requires admin role."""
    participants = await db.execute(
        select(Participant)
        .where(Participant.debug_flags.is_not(None))
        .options(
            selectinload(Participant.user),
            selectinload(Participant.race).selectinload(Race.seed),
        )
    )
    # Only ranked sessions record flags (TrainingModHandler._record_debug_flags).
    sessions = await db.execute(
        select(TrainingSession)
        .where(TrainingSession.debug_flags.is_not(None))
        .options(selectinload(TrainingSession.user), selectinload(TrainingSession.seed))
    )
    # (flags, user, seed, participant_id, race_id, session_id, name)
    entries: list[
        tuple[
            dict[str, dict[str, Any]] | None,
            User,
            Seed | None,
            uuid.UUID | None,
            uuid.UUID | None,
            uuid.UUID | None,
            str,
        ]
    ] = [
        (p.debug_flags, p.user, p.race.seed, p.id, p.race_id, None, p.race.name)
        for p in participants.scalars().all()
    ] + [
        # Seed.pool is joined-loaded with the seed.
        (s.debug_flags, s.user, s.seed, None, None, s.id, ranked_run_name(s.seed.pool, s.mode))
        for s in sessions.scalars().all()
    ]
    rows: list[CheatDetectionResponse] = []
    for flags, user, seed, participant_id, race_id, session_id, name in entries:
        if not flags:
            continue
        graph_json = seed.graph_json if seed else None
        node_ids = {f.get("node_id") for f in flags.values()}
        rows.append(
            CheatDetectionResponse(
                participant_id=participant_id,
                race_id=race_id,
                session_id=session_id,
                race_name=name,
                user=user_response(user),
                debug_flags=flags,
                zone_names={
                    node_id: get_display_name_for_node(node_id, graph_json)
                    for node_id in node_ids
                    if isinstance(node_id, str)
                },
                # All detected_at values are UTC isoformat strings, so string
                # order is time order.
                last_detected_at=max(str(f["detected_at"]) for f in flags.values()),
            )
        )
    rows.sort(key=lambda r: r.last_detected_at, reverse=True)
    return rows[:CHEAT_DETECTIONS_LIMIT]


# =============================================================================
# Reported Seed Management
# =============================================================================


class ReportedSeedResponse(BaseModel):
    """A reported seed for admin review."""

    id: uuid.UUID
    seed_number: str
    pool_name: str
    pool_display_name: str
    difficulty_score: float
    reported_by: str
    reported_reason: str | None
    reported_at: datetime | None


class ResolveSeedRequest(BaseModel):
    """Request to resolve a reported seed."""

    action: Literal["discard", "restore"]


@router.get("/reported-seeds", response_model=list[ReportedSeedResponse])
async def list_reported_seeds(
    db: AsyncSession = Depends(get_db),
    _admin: User = Depends(require_admin),
) -> list[ReportedSeedResponse]:
    """List all seeds with REPORTED status. Requires admin role."""
    result = await db.execute(
        select(Seed)
        .where(Seed.status == SeedStatus.REPORTED)
        .options(selectinload(Seed.reported_by))
        .order_by(Seed.reported_at.desc())
    )
    seeds = result.scalars().all()
    return [
        ReportedSeedResponse(
            id=s.id,
            seed_number=s.seed_number,
            pool_name=s.pool_name,
            pool_display_name=format_pool_display_name(s.pool),
            difficulty_score=s.difficulty_score,
            reported_by=s.reported_by.twitch_username if s.reported_by else "unknown",
            reported_reason=s.reported_reason,
            reported_at=s.reported_at,
        )
        for s in seeds
    ]


@router.post("/seeds/{seed_id}/resolve")
async def resolve_reported_seed(
    seed_id: uuid.UUID,
    request: ResolveSeedRequest,
    db: AsyncSession = Depends(get_db),
    _admin: User = Depends(require_admin),
) -> dict[str, str]:
    """Discard or restore a reported seed. Requires admin role.

    A restored seed becomes SEEN, not AVAILABLE: whoever reported it saw it,
    so only normal races may draw it again. In a training pool, whose seeds
    are shared practice seeds, it becomes AVAILABLE again."""
    result = await db.execute(select(Seed).where(Seed.id == seed_id))
    seed = result.scalar_one_or_none()
    if not seed:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Seed not found")
    if seed.status != SeedStatus.REPORTED:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Seed is not in REPORTED status",
        )

    if request.action == "discard":
        seed.status = SeedStatus.DISCARDED
    else:
        seed.status = (
            SeedStatus.AVAILABLE if _is_training(_pool_config(seed.pool)) else SeedStatus.SEEN
        )
        seed.reported_by_id = None
        seed.reported_reason = None
        seed.reported_at = None

    await db.commit()
    return {"status": "ok"}


class SetSeedExclusionRequest(BaseModel):
    """Why an admin excludes a seed from Set Seed."""

    reason: str = Field(min_length=1, max_length=500)

    @field_validator("reason")
    @classmethod
    def _strip(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("reason must not be blank")
        return stripped


@router.put("/seeds/{seed}/set-seed-exclusion", status_code=204)
async def exclude_seed_from_set_seed(
    seed: str,
    request: SetSeedExclusionRequest,
    db: AsyncSession = Depends(get_db),
    admin: User = Depends(require_admin),
) -> Response:
    """Exclude a played seed from Set Seed (full number or 6+ character
    prefix): it is no longer replayable and its runs leave the Set Seed boards
    (they stay on Random Seed). Excluding it again replaces the reason.
    Requires admin role."""
    found = await resolve_seed_or_404(db, seed)
    found.set_seed_excluded_at = datetime.now(UTC)
    found.set_seed_excluded_reason = request.reason
    found.set_seed_excluded_by_id = admin.id
    await db.commit()
    forget_speedrun_caches()
    return Response(status_code=204)


@router.delete("/seeds/{seed}/set-seed-exclusion", status_code=204)
async def restore_seed_to_set_seed(
    seed: str,
    db: AsyncSession = Depends(get_db),
    _admin: User = Depends(require_admin),
) -> Response:
    """Lift a seed's Set Seed exclusion. Requires admin role."""
    found = await resolve_seed_or_404(db, seed)
    found.set_seed_excluded_at = None
    found.set_seed_excluded_reason = None
    found.set_seed_excluded_by_id = None
    await db.commit()
    forget_speedrun_caches()
    return Response(status_code=204)


# =============================================================================
# Feedback Management
# =============================================================================


@router.get("/feedback", response_model=AdminFeedbackListResponse)
async def admin_list_feedback(
    source: FeedbackSource | None = None,
    rating_min: int | None = Query(default=None, ge=1, le=5),
    rating_max: int | None = Query(default=None, ge=1, le=5),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    db: AsyncSession = Depends(get_db),
    _admin: User = Depends(require_admin),
) -> AdminFeedbackListResponse:
    """List feedback rows (paginated) with aggregate stats, for admin panel."""
    stmt = select(Feedback).options(
        selectinload(Feedback.user),
        selectinload(Feedback.race),
    )
    if source is not None:
        stmt = stmt.where(Feedback.source == source)
    if rating_min is not None:
        stmt = stmt.where(Feedback.rating >= rating_min)
    if rating_max is not None:
        stmt = stmt.where(Feedback.rating <= rating_max)

    total = await db.scalar(select(func.count()).select_from(stmt.subquery()))

    page_stmt = (
        stmt.order_by(Feedback.created_at.desc(), Feedback.id.desc()).limit(limit).offset(offset)
    )
    items = list((await db.execute(page_stmt)).scalars().all())

    avg = await db.scalar(select(func.avg(Feedback.rating)))

    distribution: dict[int, int] = {i: 0 for i in range(1, 6)}
    dist_rows = await db.execute(select(Feedback.rating, func.count()).group_by(Feedback.rating))
    for rating, count in dist_rows.all():
        distribution[int(rating)] = int(count)

    return AdminFeedbackListResponse(
        items=[AdminFeedbackItem.model_validate(it) for it in items],
        total=int(total or 0),
        average_rating=float(avg) if avg is not None else None,
        distribution=distribution,
    )


# =============================================================================
# Rewards Management
# =============================================================================


class AdminGrantBadgePayload(BaseModel):
    """Request body for granting a badge to a user."""

    badge_id: str
    reason: str | None = None


class AdminGrantTemplatePayload(BaseModel):
    """Request body for granting a name template to a user."""

    template_id: str
    reason: str | None = None


class AdminGrantSkinPayload(BaseModel):
    """Request body for granting a phantom skin to a user."""

    skin_id: str
    reason: str | None = None


@router.post("/users/{user_id}/badges", status_code=201)
async def admin_grant_badge(
    user_id: uuid.UUID,
    payload: AdminGrantBadgePayload,
    admin: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> dict[str, object]:
    """Grant a permanent badge to a user. Requires admin role."""
    svc = RewardsService(db)
    try:
        grant = await svc.grant_permanent_badge(
            user_id, payload.badge_id, granted_by=admin.id, reason=payload.reason
        )
    except (UnknownRewardError, LifecycleMismatchError) as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e)) from e
    await db.commit()
    return {"granted": grant is not None, "badge_id": payload.badge_id}


@router.delete("/users/{user_id}/badges/{badge_id}", status_code=204)
async def admin_revoke_badge(
    user_id: uuid.UUID,
    badge_id: str,
    _admin: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> Response:
    """Revoke a badge from a user (soft-delete). Requires admin role."""
    svc = RewardsService(db)
    try:
        await svc.revoke_badge(user_id, badge_id)
    except UnknownRewardError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e)) from e
    await db.commit()
    return Response(status_code=204)


@router.post("/users/{user_id}/templates", status_code=201)
async def admin_grant_template(
    user_id: uuid.UUID,
    payload: AdminGrantTemplatePayload,
    admin: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> dict[str, object]:
    """Grant a name template to a user. Requires admin role."""
    svc = RewardsService(db)
    try:
        unlock = await svc.grant_name_template(
            user_id, payload.template_id, granted_by=admin.id, reason=payload.reason
        )
    except UnknownRewardError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e)) from e
    await db.commit()
    return {"granted": unlock is not None, "template_id": payload.template_id}


@router.delete("/users/{user_id}/templates/{template_id}", status_code=204)
async def admin_revoke_template(
    user_id: uuid.UUID,
    template_id: str,
    _admin: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> Response:
    """Revoke a name template from a user. Requires admin role."""
    svc = RewardsService(db)
    try:
        await svc.revoke_name_template(user_id, template_id)
    except UnknownRewardError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e)) from e
    await db.commit()
    return Response(status_code=204)


@router.post("/users/{user_id}/skins", status_code=201)
async def admin_grant_phantom_skin(
    user_id: uuid.UUID,
    payload: AdminGrantSkinPayload,
    admin: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> dict[str, object]:
    """Grant a phantom skin to a user. Requires admin role."""
    svc = RewardsService(db)
    try:
        unlock = await svc.grant_phantom_skin(
            user_id, payload.skin_id, granted_by=admin.id, reason=payload.reason
        )
    except UnknownRewardError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e)) from e
    await db.commit()
    return {"granted": unlock is not None, "skin_id": payload.skin_id}


@router.delete("/users/{user_id}/skins/{skin_id}", status_code=204)
async def admin_revoke_phantom_skin(
    user_id: uuid.UUID,
    skin_id: str,
    _admin: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> Response:
    """Revoke a phantom skin from a user. Requires admin role."""
    svc = RewardsService(db)
    try:
        await svc.revoke_phantom_skin(user_id, skin_id)
    except UnknownRewardError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e)) from e
    await db.commit()
    return Response(status_code=204)


# =============================================================================
# Events
# =============================================================================


def _config_error(exc: ValidationError, limit: int = 8) -> str:
    """A stored document's validation errors on one line, for the operator.

    A thoroughly broken document can raise dozens at once, and this line rides
    in every list row: the first few are the ones acted on, the rest are
    counted.
    """
    parts = [
        f"{'.'.join(str(part) for part in error['loc'])}: {error['msg']}"
        if error["loc"]
        else error["msg"]
        for error in exc.errors()
    ]
    extra = len(parts) - limit
    return "; ".join(parts[:limit]) + (f" (+{extra} more)" if extra > 0 else "")


def _admin_event_response(event: Event) -> AdminEventResponse:
    config: EventConfig | None = None
    config_error: str | None = None
    try:
        config = EventConfig.model_validate(event.config)
    except ValidationError as exc:
        # A document the schema no longer accepts (a validation rule tightened
        # under it) must not take this list down with it: the list is how the
        # document is reached and repaired.
        config_error = _config_error(exc)
    starts_at, qualifier_ends_at, ends_at = event_window(event)
    phase = compute_phase(
        now=datetime.now(UTC),
        starts_at=starts_at,
        qualifier_ends_at=qualifier_ends_at,
        ends_at=ends_at,
        first_stage_at=first_config_date(config) if config else None,
        # The admin list does not group the attached races by stage (unlike the
        # public event page), so it cannot tell whether the brackets are
        # complete; treat them as not complete, which only affects the
        # "playoffs" vs "finished" phase split.
        brackets_complete=False,
        override=config.phase_override if config else None,
    )
    attached = {r.event_slot: r.id for r in event.races if r.event_slot is not None}
    return AdminEventResponse(
        id=event.id,
        slug=event.slug,
        name=event.name,
        partner_name=event.partner_name,
        partner_url=event.partner_url,
        partner_logo_url=event.partner_logo_url,
        starts_at=starts_at,
        qualifier_ends_at=qualifier_ends_at,
        ends_at=ends_at,
        newcomer_threshold=event.newcomer_threshold,
        config=event.config,
        created_at=event.created_at,
        phase=phase,
        config_error=config_error,
        attached=attached,
    )


async def _load_admin_event(db: AsyncSession, event_id: uuid.UUID) -> Event | None:
    stmt = select(Event).where(Event.id == event_id).options(selectinload(Event.races))
    return (await db.execute(stmt)).scalar_one_or_none()


@router.get("/events", response_model=list[AdminEventResponse])
async def admin_list_events(
    db: AsyncSession = Depends(get_db),
    _admin: User = Depends(require_admin),
) -> list[AdminEventResponse]:
    stmt = select(Event).options(selectinload(Event.races)).order_by(Event.starts_at.desc())
    events = (await db.execute(stmt)).scalars().all()
    return [_admin_event_response(e) for e in events]


@router.post("/events", response_model=AdminEventResponse)
async def admin_upsert_event(
    request: EventUpsertRequest,
    db: AsyncSession = Depends(get_db),
    _admin: User = Depends(require_admin),
) -> AdminEventResponse:
    """Create the event named by ``slug`` or update it in place."""
    pools = set((await db.execute(select(Pool.name))).scalars().all())
    unknown = [m.key for m in request.config.modes if m.key not in pools]
    if unknown:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"config.modes keys must be pool names, unknown: {unknown}",
        )
    reward_errors = reward_catalog_errors(request.config)
    if reward_errors:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"config.rewards names rewards it cannot grant: {reward_errors}",
        )
    caster_names = list(request.config.caster_languages)
    listed = [*request.config.withdrawn, *request.config.forfeits, *caster_names]
    if listed:
        wanted = {name.strip().lower() for name in listed}
        known = set(
            (
                await db.execute(
                    select(func.lower(User.twitch_username)).where(
                        func.lower(User.twitch_username).in_(wanted)
                    )
                )
            )
            .scalars()
            .all()
        )
        for field_name, names in (
            ("withdrawn", request.config.withdrawn),
            ("forfeits", request.config.forfeits),
            ("caster_languages", caster_names),
        ):
            unmatched = [n for n in names if n.strip().lower() not in known]
            if unmatched:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                    detail=f"config.{field_name} names must be Twitch usernames, "
                    f"unknown: {unmatched}",
                )
    stmt = select(Event).where(Event.slug == request.slug).options(selectinload(Event.races))
    event = (await db.execute(stmt)).scalar_one_or_none()
    lock = request.config.draw_locks_at
    if lock is not None:
        now = datetime.now(UTC)
        if now < lock and request.config.forfeits:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="config.forfeits takes withdrawals from draw_locks_at on; "
                "before it, list them in config.withdrawn",
            )
        if now >= lock and event is not None:
            # Read raw: a stored document that no longer parses still has its list.
            stored = event.config.get("withdrawn", []) if isinstance(event.config, dict) else []
            before = {str(n).strip().lower() for n in stored}
            after = {n.strip().lower() for n in request.config.withdrawn}
            if before != after:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                    detail="config.withdrawn is locked since draw_locks_at; "
                    "list later withdrawals in config.forfeits",
                )
    if event is not None:
        # ``race.event_slot`` is only ever written by ``admin_attach_race_to_event``
        # below, which already ran it through ``parse_slot``/``validate_slot`` before
        # persisting, so it is always well-formed here; ``parse_slot`` is not
        # expected to raise.
        orphaned = sorted(
            race.event_slot
            for race in event.races
            if race.event_slot is not None
            and validate_slot(parse_slot(race.event_slot), request.config) is not None
        )
        if orphaned:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=(
                    f"config change would orphan attached races: {orphaned}; detach them first"
                ),
            )
    else:
        event = Event(slug=request.slug)
        db.add(event)
    event.name = request.name
    event.partner_name = request.partner_name
    event.partner_url = request.partner_url
    event.partner_logo_url = request.partner_logo_url
    event.starts_at = request.starts_at
    event.qualifier_ends_at = request.qualifier_ends_at
    event.ends_at = request.ends_at
    event.newcomer_threshold = request.newcomer_threshold
    event.config = request.config.model_dump(mode="json", by_alias=True)
    await db.commit()
    forget_event_summaries()
    reloaded = await _load_admin_event(db, event.id)
    assert reloaded is not None
    return _admin_event_response(reloaded)


async def _reward_block_response(db: AsyncSession, block: RewardBlock) -> EventRewardBlockResponse:
    """One block with what each recipient already owns of it."""
    owned = await owned_refs(db, [u.id for u in block.recipients], block.rewards)
    names = {
        "badge": {k: v.name for k, v in BADGES.items()},
        "name_template": {k: v.name for k, v in NAME_TEMPLATES.items()},
        "phantom_skin": {k: v.name for k, v in PHANTOM_SKINS.items()},
    }
    recipients = [
        EventRewardRecipientResponse(
            user=UserResponse.model_validate(u),
            owned=[r.ref for r in block.rewards if r.ref in owned.get(u.id, set())],
        )
        for u in block.recipients
    ]
    return EventRewardBlockResponse(
        bracket_key=block.bracket_key,
        bracket_label=block.bracket_label,
        role=block.role,
        waiting=block.waiting,
        rewards=[
            EventRewardItemResponse(kind=r.kind, id=r.id, name=names[r.kind][r.id])
            for r in block.rewards
        ],
        unknown_rewards=[r.ref for r in block.unknown],
        recipients=recipients,
        banned=[UserResponse.model_validate(u) for u in block.banned],
        new_grants=sum(len(block.rewards) - len(r.owned) for r in recipients),
    )


async def _reward_blocks(db: AsyncSession, event_id: uuid.UUID) -> tuple[Event, list[RewardBlock]]:
    slug = (await db.execute(select(Event.slug).where(Event.id == event_id))).scalar_one_or_none()
    if slug is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Event not found")
    event = await load_event(db, slug)
    assert event is not None
    try:
        return event, await compute_reward_blocks(db, event, datetime.now(UTC))
    except ValidationError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=_config_error(exc)
        ) from exc


@router.get("/events/{event_id}/rewards", response_model=EventRewardsResponse)
async def admin_event_rewards(
    event_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    _admin: User = Depends(require_admin),
) -> EventRewardsResponse:
    """Every reward block of the event: who it would reward and what is new."""
    _, blocks = await _reward_blocks(db, event_id)
    return EventRewardsResponse(blocks=[await _reward_block_response(db, b) for b in blocks])


@router.post(
    "/events/{event_id}/rewards/{bracket_key}/{role}", response_model=EventRewardGrantResponse
)
async def admin_grant_event_rewards(
    event_id: uuid.UUID,
    bracket_key: str,
    role: RewardRole,
    db: AsyncSession = Depends(get_db),
    admin: User = Depends(require_admin),
) -> EventRewardGrantResponse:
    """Grant one block's rewards to its recipients; what they own is skipped."""
    event, blocks = await _reward_blocks(db, event_id)
    block = next((b for b in blocks if (b.bracket_key, b.role) == (bracket_key, role)), None)
    if block is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="No rewards for this block"
        )
    if block.waiting is not None:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=block.waiting)
    granted = await grant_reward_block(db, event.name, block, admin.id)
    await db.commit()
    return EventRewardGrantResponse(granted=granted, block=await _reward_block_response(db, block))


@router.post("/races/{race_id}/event", response_model=RaceResponse)
async def admin_attach_race_to_event(
    race_id: uuid.UUID,
    request: AttachRaceToEventRequest,
    db: AsyncSession = Depends(get_db),
    _admin: User = Depends(require_admin),
) -> RaceResponse:
    """Attach a race to an event slot, or detach it when ``event_id`` is null."""
    stmt = (
        select(Race)
        .where(Race.id == race_id)
        .options(
            selectinload(Race.participants).selectinload(Participant.user),
            selectinload(Race.casters).selectinload(Caster.user),
            selectinload(Race.organizer),
            selectinload(Race.seed),
        )
    )
    race = (await db.execute(stmt)).scalar_one_or_none()
    if race is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Race not found")
    if race.daily_date is not None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="A daily seed cannot join an event",
        )

    if request.event_id is None:
        race.event_id = None
        race.event_slot = None
        await db.commit()
        return race_response(race)

    if race.race_items:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="A race with race items cannot join an event",
        )
    if race.is_relay:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="A relay race cannot join an event",
        )
    if request.slot is None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail="slot is required"
        )
    event = await _load_admin_event(db, request.event_id)
    if event is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Event not found")
    try:
        config = EventConfig.model_validate(event.config)
    except ValidationError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"the event's stored config is invalid: {_config_error(exc)}",
        ) from exc
    try:
        slot = parse_slot(request.slot)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)
        ) from exc
    problem = validate_slot(slot, config)
    if problem is not None:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=problem)

    if slot.kind == "qualifier":
        if race.seed is None or race.seed.pool_name != slot.key:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=f"race pool must be {slot.key!r} for slot {request.slot}",
            )
        if (
            race.late_join_window_minutes is None
            or race.race_duration_minutes is None
            or race.late_join_window_minutes != race.race_duration_minutes
        ):
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=(
                    "qualifier races need late_join_window_minutes and "
                    "race_duration_minutes both set and equal"
                ),
            )
    # A showcase slot has no field to make room for: its runners are whoever races it.
    elif (stage := config.stage(slot.key)) is not None:
        size = config.field_size(stage)
        if race.max_participants is not None and race.max_participants < size:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=f"max_participants must allow the stage's field of {size}",
            )

    occupied = next(
        (r for r in event.races if r.event_slot == request.slot and r.id != race.id), None
    )
    if occupied is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"slot {request.slot} is taken by {occupied.name}",
        )

    race.event_id = event.id
    race.event_slot = request.slot
    try:
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"slot {request.slot} is taken",
        ) from exc

    if race.status == RaceStatus.SETUP and race.seeds_released_at is None and race.seed_was_seen:
        # Created as a normal race, it may have drawn a SEEN seed, which keeps
        # an event race off the boards: reroll it while nobody can have its
        # pack (an event race's reroll draws AVAILABLE seeds only). The attach
        # stands either way; without a fresh seed the Races tab flags the race.
        logger.info("Rerolling race %s off its seen seed on attach to %s", race_id, request.slot)
        try:
            race = await apply_seed_reroll(db, race)
        except HTTPException as exc:
            await db.rollback()
            logger.warning("Race %s keeps its seen seed: %s", race_id, exc.detail)
            race = (
                (await db.execute(stmt.execution_options(populate_existing=True))).scalars().one()
            )
    return race_response(race)
