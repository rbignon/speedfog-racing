"""Seed pools API routes (public, with optional auth enrichment)."""

from typing import Any

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from speedfog_racing.auth import get_current_user_optional
from speedfog_racing.config import settings
from speedfog_racing.database import get_db
from speedfog_racing.models import User
from speedfog_racing.schemas import PoolConfig
from speedfog_racing.services import get_pool_stats
from speedfog_racing.services import list_pools as list_pool_rows
from speedfog_racing.services.relay import RELAY_CREATOR_ROLE
from speedfog_racing.services.seed_service import (
    effective_speedrun_floor,
    get_race_items_counts,
    get_relay_counts,
)
from speedfog_racing.services.training_service import get_played_seed_counts

router = APIRouter()


class PoolStats(BaseModel):
    """Statistics for a single pool."""

    available: int
    # Drawn by normal races only (see SeedStatus.SEEN).
    seen: int = 0
    # AVAILABLE plus SEEN seeds carrying the race items plugin (what a normal items race draws).
    race_items_available: int = 0
    # AVAILABLE plus SEEN seeds carrying the relay block (what a relay race draws).
    relay_available: int = 0
    # A speedrun race draws only while ``available`` is above it.
    speedrun_floor: int
    consumed: int
    discarded: int = 0
    played_by_user: int | None = None
    pool_config: PoolConfig | None = None


@router.get("", response_model=dict[str, PoolStats])
async def list_pools(
    db: AsyncSession = Depends(get_db),
    pool_type: str | None = Query(None, alias="type"),
    user: User | None = Depends(get_current_user_optional),
) -> dict[str, PoolStats]:
    """Get availability statistics for enabled seed pools.

    Optional filter: ?type=race or ?type=training
    If authenticated, includes played_by_user count for training pools.
    Disabled pools are hidden from this public endpoint.
    """
    stats = await get_pool_stats(db)
    race_items_counts = await get_race_items_counts(db)
    # Relay races off (settings), or a user who may not create one: no relay
    # seed to offer, so no relay format.
    offers_relay = (
        settings.relay_races_enabled and user is not None and user.role.at_least(RELAY_CREATOR_ROLE)
    )
    relay_counts = await get_relay_counts(db) if offers_relay else {}

    played_counts: dict[str, int] = {}
    if user:
        played_counts = await get_played_seed_counts(db, user.id)

    pools_by_name = {p.name: p for p in await list_pool_rows(db)}

    result: dict[str, PoolStats] = {}
    for name, counts in stats.items():
        pool = pools_by_name.get(name)
        if pool is None:
            # Pool was disabled or never scanned; skip.
            continue
        raw_config: dict[str, Any] | None = pool.config or None

        # Filter by type if requested
        if pool_type and raw_config:
            if raw_config.get("type", "race") != pool_type:
                continue
        elif pool_type and not raw_config:
            if pool_type != "race":
                continue

        is_training = raw_config and raw_config.get("type") == "training"
        result[name] = PoolStats(
            available=counts.get("available", 0),
            seen=counts.get("seen", 0),
            race_items_available=race_items_counts.get(name, 0),
            relay_available=relay_counts.get(name, 0),
            speedrun_floor=effective_speedrun_floor(pool),
            consumed=counts.get("consumed", 0),
            discarded=counts.get("discarded", 0),
            played_by_user=played_counts.get(name) if user and is_training else None,
            pool_config=PoolConfig(**raw_config) if raw_config else None,
        )

    return result
