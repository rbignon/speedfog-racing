"""A relay race's roster with each member's level data, for the cast's Teams scene.

The figures are the profile's (races played, the pool stats, the dominant trait),
read for the whole field in a fixed number of queries.
"""

from collections.abc import Collection
from dataclasses import dataclass
from uuid import UUID

from sqlalchemy import case, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from speedfog_racing.models import (
    Participant,
    ParticipantStatus,
    PlayerTraitScores,
    Race,
    RelayTeam,
    Seed,
    TrainingSession,
    TrainingSessionStatus,
    User,
)
from speedfog_racing.schemas import RelayRosterMember, RelayRosterResponse, UserResponse
from speedfog_racing.services.user_stats_service import (
    count_played_races,
    pool_race_run,
    pool_training_run,
    shows_traits,
    trait_race,
)


@dataclass(frozen=True)
class PoolBest:
    """A user's runs in one pool, races and training merged, and the best
    finished IGT among them (None without a finish)."""

    best_ms: int | None
    runs: int


async def pool_bests(
    db: AsyncSession, user_ids: Collection[UUID], pool_name: str
) -> dict[UUID, PoolBest]:
    """Each user's runs and best in ``pool_name``, as the profile's pool stats
    count them (training seeds ``training_<pool>`` merged onto their pool);
    a user with none maps to ``PoolBest(None, 0)``."""
    if not user_ids:
        return {}
    race_best = func.min(
        case((Participant.status == ParticipantStatus.FINISHED, Participant.igt_ms))
    )
    race_rows = await db.execute(
        select(Participant.user_id, func.count(), race_best)
        .select_from(Participant)
        .join(Race, Participant.race_id == Race.id)
        .join(Seed, Race.seed_id == Seed.id)
        .where(Participant.user_id.in_(user_ids), Seed.pool_name == pool_name, pool_race_run())
        .group_by(Participant.user_id)
    )
    training_best = func.min(
        case((TrainingSession.status == TrainingSessionStatus.FINISHED, TrainingSession.igt_ms))
    )
    training_rows = await db.execute(
        select(TrainingSession.user_id, func.count(), training_best)
        .select_from(TrainingSession)
        .join(Seed, TrainingSession.seed_id == Seed.id)
        .where(
            TrainingSession.user_id.in_(user_ids),
            Seed.pool_name.in_((pool_name, f"training_{pool_name}")),
            pool_training_run(),
        )
        .group_by(TrainingSession.user_id)
    )
    runs: dict[UUID, int] = {}
    bests: dict[UUID, int] = {}
    for user_id, count, best in [*race_rows.tuples().all(), *training_rows.tuples().all()]:
        runs[user_id] = runs.get(user_id, 0) + count
        if best is not None:
            bests[user_id] = min(best, bests.get(user_id, best))
    return {user_id: PoolBest(bests.get(user_id), runs.get(user_id, 0)) for user_id in user_ids}


async def dominant_traits(
    db: AsyncSession, user_ids: Collection[UUID]
) -> dict[UUID, tuple[str, str | None]]:
    """The dominant trait and its description of each user the profile shows
    one for (``shows_traits``); users without one are left out."""
    if not user_ids:
        return {}
    scores = (
        (await db.execute(select(PlayerTraitScores).where(PlayerTraitScores.user_id.in_(user_ids))))
        .scalars()
        .all()
    )
    if not scores:
        return {}
    finished_rows = await db.execute(
        select(Participant.user_id, func.count())
        .select_from(Participant)
        .join(Race, Participant.race_id == Race.id)
        .where(Participant.user_id.in_([s.user_id for s in scores]), trait_race())
        .group_by(Participant.user_id)
    )
    finished: dict[UUID, int] = dict(finished_rows.tuples().all())
    return {
        s.user_id: (s.dominant_trait, s.dominant_description)
        for s in scores
        if s.dominant_trait and shows_traits(s, finished.get(s.user_id, 0))
    }


async def relay_roster(db: AsyncSession, race: Race) -> RelayRosterResponse:
    """Every member of ``race`` (a relay race) with their level data, team by
    team in creation order."""
    pool_name = (
        (await db.execute(select(Seed.pool_name).where(Seed.id == race.seed_id))).scalar()
        if race.seed_id
        else None
    )
    rows = (
        await db.execute(
            select(Participant.id, Participant.relay_team_id, User)
            .join(User, Participant.user_id == User.id)
            .join(RelayTeam, Participant.relay_team_id == RelayTeam.id)
            .where(Participant.race_id == race.id)
            .order_by(RelayTeam.color_index, Participant.id)
        )
    ).all()
    user_ids = [user.id for _, _, user in rows]
    race_counts = await count_played_races(db, user_ids)
    bests = await pool_bests(db, user_ids, pool_name) if pool_name else {}
    traits = await dominant_traits(db, user_ids)
    members = []
    for participant_id, team_id, user in rows:
        best = bests.get(user.id, PoolBest(None, 0))
        trait, description = traits.get(user.id, (None, None))
        members.append(
            RelayRosterMember(
                participant_id=participant_id,
                relay_team_id=team_id,
                user=UserResponse.model_validate(user),
                race_count=race_counts.get(user.id, 0),
                pool_best_ms=best.best_ms,
                pool_runs=best.runs,
                trait=trait,
                trait_description=description,
            )
        )
    return RelayRosterResponse(pool_name=pool_name, members=members)
