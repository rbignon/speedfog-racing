"""Shared API response helpers."""

import uuid
from collections.abc import Sequence
from datetime import UTC, datetime
from enum import Enum
from typing import TypeVar

from fastapi import HTTPException, status
from sqlalchemy import ColumnElement, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from speedfog_racing.models import (
    Caster,
    Participant,
    ParticipantStatus,
    Race,
    RaceStatus,
    RelayTeam,
    User,
    compute_late_join_deadlines,
)
from speedfog_racing.schemas import (
    CasterResponse,
    ParticipantPreview,
    ParticipantResponse,
    RaceResponse,
    RelayTeamOut,
    UserResponse,
)
from speedfog_racing.services.pool_service import format_pool_display_name
from speedfog_racing.services.twitch_live import twitch_live_service

E = TypeVar("E", bound=Enum)


def parse_enum_csv(
    value: str | None, enum_cls: type[E], param_name: str = "status"
) -> list[E] | None:
    """Parse a comma-separated query string as a list of ``enum_cls`` values.

    Returns ``None`` when the input is missing so callers can distinguish
    "no filter" from "filter to []". Raises HTTP 400 with the offending
    token on the first invalid entry.
    """
    if value is None or not value.strip():
        return None
    try:
        return [enum_cls(token.strip()) for token in value.split(",") if token.strip()]
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Invalid {param_name} value: {exc}",
        ) from exc


def late_join_window_open(race: Race, now: datetime) -> bool:
    """True iff the race is RUNNING with an open late-join registration window.

    Does NOT consult open_registration; the caller composes that where relevant.
    """
    if race.status != RaceStatus.RUNNING:
        return False
    closes, _ = compute_late_join_deadlines(race)
    if closes is None:
        return False
    return closes > now


def not_event_qualifier() -> ColumnElement[bool]:
    """Listing filter: event qualifier seeds live on their event page only."""
    return or_(Race.event_slot.is_(None), Race.event_slot.notlike("qualifier:%"))


def race_date(race: Race) -> datetime:
    """Best date for a race: started_at > scheduled_at > created_at."""
    return race.started_at or race.scheduled_at or race.created_at


def user_response(user: User) -> UserResponse:
    """Convert User model to UserResponse."""
    return UserResponse(
        id=user.id,
        twitch_username=user.twitch_username,
        twitch_display_name=user.twitch_display_name,
        twitch_avatar_url=user.twitch_avatar_url,
        equipped_badge_id=user.equipped_badge_id,
        equipped_name_template_id=user.equipped_name_template_id,
    )


def participant_preview(
    participant: Participant,
    placement: int | None = None,
    relay_team_name: str | None = None,
) -> ParticipantPreview:
    """Convert Participant model to ParticipantPreview.

    ``igt_ms`` is only meaningful for finished runs; for any other status
    the participant has not produced a final time yet, so we surface
    ``None`` to keep the daily-page leaderboard honest. ``relay_team_name``
    is the caller's to give: the participant's team is not loaded here.
    """
    user = participant.user
    return ParticipantPreview(
        id=user.id,
        twitch_username=user.twitch_username,
        twitch_display_name=user.twitch_display_name,
        twitch_avatar_url=user.twitch_avatar_url,
        equipped_badge_id=user.equipped_badge_id,
        equipped_name_template_id=user.equipped_name_template_id,
        placement=placement,
        status=participant.status,
        igt_ms=(
            participant.igt_ms
            if participant.status == ParticipantStatus.FINISHED and participant.igt_ms
            else None
        ),
        relay_team_name=relay_team_name,
    )


def participant_response(participant: Participant) -> ParticipantResponse:
    """Convert Participant model to ParticipantResponse."""
    return ParticipantResponse(
        id=participant.id,
        user=user_response(participant.user),
        status=participant.status,
        current_layer=participant.current_layer,
        igt_ms=participant.igt_ms,
        death_count=participant.death_count,
        color_index=participant.color_index,
        relay_team_id=participant.relay_team_id,
    )


def relay_team_out(team: RelayTeam, participants: Sequence[Participant]) -> RelayTeamOut:
    """A relay team with the ids of its members, in the order of ``participants``."""
    return RelayTeamOut(
        id=team.id,
        name=team.name,
        color_index=team.color_index,
        placeholder=team.placeholder,
        first_runner_id=team.first_runner_id,
        member_ids=[p.id for p in participants if p.relay_team_id == team.id],
        status=team.status,
    )


def caster_response(caster: Caster) -> CasterResponse:
    """Convert Caster model to CasterResponse."""
    username = caster.user.twitch_username
    return CasterResponse(
        id=caster.id,
        user=user_response(caster.user),
        is_live=twitch_live_service.is_live(username),
        stream_url=twitch_live_service.stream_url(username),
    )


def race_response(race: Race, user: User | None = None) -> RaceResponse:
    """Convert Race model to RaceResponse."""
    if race.status == RaceStatus.FINISHED:
        # Teammates of a relay race share the placement of their team, ranked by
        # the team's result (an early leaver's row holds a snapshot, not the result).
        team_igt = {t.id: t.igt_ms for t in race.relay_teams}
        team_name = {t.id: t.name for t in race.relay_teams}

        def preview_key(p: Participant) -> tuple[int, str]:
            igt = team_igt.get(p.relay_team_id, p.igt_ms) if p.relay_team_id else p.igt_ms
            return igt, str(p.relay_team_id or "")

        finished = sorted(
            [p for p in race.participants if p.status == ParticipantStatus.FINISHED],
            key=preview_key,
        )
        placement_of: dict[uuid.UUID, int] = {}
        rank = 0
        previous_team: uuid.UUID | None = None
        for p in finished:
            if p.relay_team_id is None or p.relay_team_id != previous_team:
                rank += 1
            previous_team = p.relay_team_id
            placement_of[p.id] = rank
        non_finished = [p for p in race.participants if p.status != ParticipantStatus.FINISHED]
        all_previews = [
            participant_preview(
                p,
                placement=placement_of[p.id],
                relay_team_name=team_name.get(p.relay_team_id) if p.relay_team_id else None,
            )
            for p in finished
        ] + [participant_preview(p) for p in non_finished]
        previews = all_previews[:5]
    else:
        previews = [participant_preview(p) for p in race.participants[:5]]

    # Compute can_join and my_role
    now = datetime.now(UTC)
    participant_count = len(race.participants)
    is_full = race.max_participants is not None and participant_count >= race.max_participants
    is_open_setup = race.open_registration and race.status == RaceStatus.SETUP
    is_open_late_join = race.open_registration and late_join_window_open(race, now)
    casters = race.casters if "casters" in race.__dict__ else []

    my_role: str | None = None
    my_participant: Participant | None = None
    if user is not None:
        my_participant = next((p for p in race.participants if p.user_id == user.id), None)
        if race.organizer_id == user.id:
            my_role = "organizing"
        elif my_participant is not None:
            my_role = "participating"
        elif any(c.user_id == user.id for c in casters):
            my_role = "casting"

    # A relay race whose runners cannot start a team has room only in a team
    # with a free slot.
    relay_has_room = (
        not race.is_relay
        or race.relay_runners_create_teams
        or any(
            sum(1 for p in race.participants if p.relay_team_id == t.id)
            < (race.relay_team_size or 0)
            for t in race.relay_teams
        )
    )
    if not (is_open_setup or is_open_late_join) or is_full or not relay_has_room:
        can_join = False
    elif user is None:
        can_join = True
    else:
        can_join = my_role is None

    registration_closes_at, race_ends_at = compute_late_join_deadlines(race)
    return RaceResponse(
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
        finished_at=race.finished_at,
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
        custom_rules=race.custom_rules,
        daily_date=race.daily_date,
        mode=race.mode,
        seed_was_seen=race.seed_was_seen,
        participant_count=participant_count,
        participant_previews=previews,
        seed_total_layers=race.seed.total_layers if race.seed else None,
        casters=[caster_response(c) for c in race.casters] if "casters" in race.__dict__ else [],
        can_join=can_join,
        my_role=my_role,
        my_participant_status=my_participant.status if my_participant else None,
        my_current_layer=my_participant.current_layer if my_participant else None,
        my_igt_ms=my_participant.igt_ms if my_participant else None,
        my_death_count=my_participant.death_count if my_participant else None,
        event_id=race.event_id,
        event_slot=race.event_slot,
    )


async def compute_race_stats(
    db: AsyncSession, race_ids: Sequence[uuid.UUID]
) -> tuple[
    dict[uuid.UUID, int],
    dict[uuid.UUID, int],
    dict[tuple[uuid.UUID, uuid.UUID], int],
]:
    """Compute participant counts, starter counts and placements for a batch of races.

    A "starter" is a participant who actually launched their run (igt_ms > 0).
    No-shows (registered/ready but never started) are excluded from the starter
    count so the denominator next to a placement reflects the real competitive
    field. The total participant count (including no-shows) is also returned
    for organizer-facing summaries.

    Returns:
        total_by_race: {race_id: participant_count}
        starters_by_race: {race_id: starter_count}
        placements: {(race_id, participant_id): 1-based placement}
                    Only includes finished participants.
    """
    if not race_ids:
        return {}, {}, {}

    count_q = await db.execute(
        select(
            Participant.race_id,
            func.count().label("total"),
            # A relay team is one starter, however many members carry its progress.
            func.count(func.distinct(func.coalesce(Participant.relay_team_id, Participant.id)))
            .filter(Participant.igt_ms > 0)
            .label("starters"),
        )
        .where(Participant.race_id.in_(race_ids))
        .group_by(Participant.race_id)
    )
    total_by_race: dict[uuid.UUID, int] = {}
    starters_by_race: dict[uuid.UUID, int] = {}
    for count_row in count_q:
        total_by_race[count_row.race_id] = count_row.total
        starters_by_race[count_row.race_id] = count_row.starters

    # A relay team is ranked by its own result, not by its member rows: an early
    # leaver's row holds a snapshot, so a member still in at the end is the one
    # who carries the final result, and teammates share a placement.
    finished_q = await db.execute(
        select(Participant.race_id, Participant.id, Participant.relay_team_id)
        .outerjoin(RelayTeam, RelayTeam.id == Participant.relay_team_id)
        .where(
            Participant.race_id.in_(race_ids),
            Participant.status == ParticipantStatus.FINISHED,
        )
        .order_by(
            Participant.race_id,
            func.coalesce(RelayTeam.igt_ms, Participant.igt_ms),
            func.coalesce(RelayTeam.finished_at, Participant.finished_at),
            Participant.relay_team_id,
        )
    )
    placements: dict[tuple[uuid.UUID, uuid.UUID], int] = {}
    current_race_id: uuid.UUID | None = None
    previous_team_id: uuid.UUID | None = None
    rank = 0
    for row in finished_q:
        if row.race_id != current_race_id:
            current_race_id = row.race_id
            rank = 0
            previous_team_id = None
        if row.relay_team_id is None or row.relay_team_id != previous_team_id:
            rank += 1
        previous_team_id = row.relay_team_id
        placements[(row.race_id, row.id)] = rank

    return total_by_race, starters_by_race, placements
