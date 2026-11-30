"""Training session API routes."""

import logging
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload
from starlette.responses import StreamingResponse

from speedfog_racing.api.helpers import parse_enum_csv, user_response
from speedfog_racing.auth import get_current_user, get_current_user_optional, require_not_banned
from speedfog_racing.config import settings
from speedfog_racing.database import get_db
from speedfog_racing.download_ticket import sign_download_ticket, verify_download_ticket
from speedfog_racing.models import (
    RunMode,
    Seed,
    TrainingSession,
    TrainingSessionStatus,
    User,
    UserRole,
)
from speedfog_racing.rate_limit import limiter
from speedfog_racing.schemas import (
    CreateTrainingRequest,
    DownloadTicketResponse,
    GhostResponse,
    PoolConfig,
    TrainingSessionDetailResponse,
    TrainingSessionResponse,
)
from speedfog_racing.services import get_pool
from speedfog_racing.services.pool_service import format_pool_display_name
from speedfog_racing.services.relay import without_relay
from speedfog_racing.services.seed_nodes import SeedNodes, load_seed_nodes
from speedfog_racing.services.seed_pack_service import (
    MOD_DLL_UNAVAILABLE_DETAIL,
    ModDllUnavailableError,
    generate_training_config,
    load_mod_dll,
    sanitize_filename,
    stream_seed_pack_with_config,
)
from speedfog_racing.services.speedrun_service import seed_category
from speedfog_racing.services.training_service import (
    abandon_active_session,
    create_training_session,
    reset_set_seed_session,
)
from speedfog_racing.websocket.training.manager import training_manager
from speedfog_racing.websocket.training.mod import broadcast_session_reset

logger = logging.getLogger(__name__)

router = APIRouter()


def _session_load_options() -> list[Any]:
    return [
        selectinload(TrainingSession.user),
        selectinload(TrainingSession.seed),
    ]


async def _get_session_or_404(
    db: AsyncSession, session_id: uuid.UUID, user_id: uuid.UUID
) -> TrainingSession:
    """Load training session, verify ownership."""
    result = await db.execute(
        select(TrainingSession)
        .options(*_session_load_options())
        .where(TrainingSession.id == session_id)
    )
    session = result.scalar_one_or_none()
    if not session:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Solo session not found")
    if session.user_id != user_id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Not your solo session")
    return session


async def _get_session_or_404_public(db: AsyncSession, session_id: uuid.UUID) -> TrainingSession:
    """Load training session without ownership check (public read-only)."""
    result = await db.execute(
        select(TrainingSession)
        .options(*_session_load_options())
        .where(TrainingSession.id == session_id)
    )
    session = result.scalar_one_or_none()
    if not session:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Solo session not found")
    return session


def _build_list_response(
    session: TrainingSession, seed_nodes: SeedNodes | None
) -> TrainingSessionResponse:
    current_layer = 0
    if session.zone_history and seed_nodes is not None:
        for entry in session.zone_history:
            node = seed_nodes.nodes.get(entry.get("node_id") or "")
            if node is not None and node.layer > current_layer:
                current_layer = node.layer
        if session.status == TrainingSessionStatus.FINISHED:
            current_layer = session.seed.total_layers

    return TrainingSessionResponse(
        id=session.id,
        user=user_response(session.user),
        status=session.status,
        mode=session.mode,
        pool_name=session.seed.pool_name,
        pool_display_name=format_pool_display_name(session.seed.pool),
        igt_ms=session.igt_ms,
        death_count=session.death_count,
        created_at=session.created_at,
        finished_at=session.finished_at,
        seed_total_layers=session.seed.total_layers,
        seed_total_nodes=seed_nodes.total_nodes if seed_nodes is not None else None,
        current_layer=current_layer,
    )


def _build_detail_response(
    session: TrainingSession, *, include_debug_flags: bool = False
) -> TrainingSessionDetailResponse:
    seed = session.seed
    raw_config = seed.pool.config or None
    return TrainingSessionDetailResponse(
        id=session.id,
        user=user_response(session.user),
        status=session.status,
        mode=session.mode,
        pool_name=seed.pool_name,
        igt_ms=session.igt_ms,
        death_count=session.death_count,
        zone_history=session.zone_history,
        created_at=session.created_at,
        finished_at=session.finished_at,
        seed_number=seed.seed_number,
        category=seed_category(seed.pool, seed.total_layers)[0] if seed.pool else None,
        seed_total_layers=seed.total_layers,
        seed_total_nodes=seed.graph_json.get("total_nodes") if seed.graph_json else None,
        seed_total_paths=seed.graph_json.get("total_paths") if seed.graph_json else None,
        graph_json=without_relay(seed.graph_json),
        pool_config=PoolConfig(**raw_config) if raw_config else None,
        invalidated=session.invalidated_at is not None,
        invalidation_reason=session.invalidation_reason,
        debug_flags=session.debug_flags if include_debug_flags else None,
    )


@router.post("", response_model=TrainingSessionDetailResponse, status_code=status.HTTP_201_CREATED)
@limiter.limit("10/minute")
async def create_session(
    request: Request,
    body: CreateTrainingRequest,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_not_banned),
) -> TrainingSessionDetailResponse:
    """Create a new training session."""
    # SAFETY: TOCTOU race window exists (SELECT then INSERT without partial
    # unique index). Acceptable: training is single-user, rate-limited at
    # 10/min, and the frontend hides the creation form when active sessions
    # exist. A concurrent duplicate would be harmless (two active sessions).
    active_result = await db.execute(
        select(TrainingSession.id).where(
            TrainingSession.user_id == user.id,
            TrainingSession.status == TrainingSessionStatus.ACTIVE,
        )
    )
    if active_result.first() is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="You already have an active training session",
        )

    # Validate pool exists, is enabled, and is a training pool.
    pool = await get_pool(db, body.pool_name)
    raw_config = pool.config if pool and pool.config else None
    if not pool or not pool.enabled or not raw_config:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"'{body.pool_name}' is not available",
        )
    if raw_config.get("type", "race") != "training":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"'{body.pool_name}' is not a training mode",
        )

    try:
        session = await create_training_session(db, user.id, body.pool_name)
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))

    await db.commit()
    return _build_detail_response(session)


@router.get("", response_model=list[TrainingSessionResponse])
async def list_sessions(
    # ``status_filter`` keeps the function body free of the ``fastapi.status``
    # shadow; the URL surface stays ``?status=`` via the alias.
    status_filter: str | None = Query(None, alias="status"),
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> list[TrainingSessionResponse]:
    """List current user's training sessions (most recent first).

    ``status`` is an optional comma-separated list of
    ``TrainingSessionStatus`` values (e.g. ``active``) to restrict the
    response.
    """
    status_enums = parse_enum_csv(status_filter, TrainingSessionStatus)
    # Layers and node counts come from the cached seed projection: decoding
    # every session's graph_json (~120 KB each) made a veteran's list cost
    # hundreds of milliseconds of event-loop time.
    query = (
        select(TrainingSession)
        .options(
            selectinload(TrainingSession.user),
            selectinload(TrainingSession.seed).defer(Seed.graph_json),
        )
        .where(TrainingSession.user_id == user.id)
        .order_by(TrainingSession.created_at.desc())
    )
    if status_enums:
        query = query.where(TrainingSession.status.in_(status_enums))
    result = await db.execute(query)
    sessions = list(result.scalars().all())
    seed_nodes = await load_seed_nodes(db, {s.seed_id for s in sessions})
    return [_build_list_response(s, seed_nodes.get(s.seed_id)) for s in sessions]


@router.get("/{session_id}", response_model=TrainingSessionDetailResponse)
async def get_session(
    session_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    user: User | None = Depends(get_current_user_optional),
) -> TrainingSessionDetailResponse:
    """Get training session detail (public read-only; debug flags for admins)."""
    session = await _get_session_or_404_public(db, session_id)
    return _build_detail_response(
        session, include_debug_flags=user is not None and user.role == UserRole.ADMIN
    )


@router.post("/{session_id}/abandon", response_model=TrainingSessionDetailResponse)
async def abandon_session(
    session_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> TrainingSessionDetailResponse:
    """Abandon an active training session."""
    session = await _get_session_or_404(db, session_id, user.id)
    if session.status == TrainingSessionStatus.ACTIVE:
        # A finish or an expiry committed since the read wins: the refusal
        # below then names the status it left.
        abandoned = await abandon_active_session(db, session, now=datetime.now(UTC))
        await db.commit()
        # The update bypassed the loaded object: read the row again.
        db.expire(session)
        session = await _get_session_or_404(db, session_id, user.id)
        if abandoned:
            return _build_detail_response(session)
    raise HTTPException(
        status_code=status.HTTP_400_BAD_REQUEST,
        detail=f"Cannot abandon session in status '{session.status.value}'",
    )


@router.post("/{session_id}/reset", response_model=TrainingSessionDetailResponse)
async def reset_session(
    session_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_not_banned),
) -> TrainingSessionDetailResponse:
    """Restart an active Set Seed run from scratch on the pack already installed.

    Only Set Seed: a Random Seed attempt must stay blind, and a finished run
    keeps its time on the boards (a new run replays the seed instead).
    """
    session = await _get_session_or_404(db, session_id, user.id)
    if session.mode != RunMode.SET_SEED:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Only a Set Seed run can be reset: start a new run instead",
        )
    if session.status == TrainingSessionStatus.ACTIVE:
        dropped_igt_ms, dropped_zones = session.igt_ms, len(session.zone_history or [])
        # Dropped before the state changes, like a race reset, and waited for:
        # a message its handler was writing would bring the old attempt back.
        # 1000 is not permanent: the mod reconnects and the fresh-save gate
        # asks for a New Game while the old save is loaded.
        await training_manager.close_mod(session_id, code=1000, reason="Run reset", wait=True)
        reset = await reset_set_seed_session(db, session_id)
        await db.commit()
        # The update bypassed the loaded object: read the row again.
        db.expire(session)
        session = await _get_session_or_404(db, session_id, user.id)
        if reset:
            # The attempt leaves nothing in the database: the log keeps it.
            logger.info(
                "Reset set seed session %s for user %s (dropped attempt: igt_ms=%d, zones=%d)",
                session_id,
                user.id,
                dropped_igt_ms,
                dropped_zones,
            )
            await broadcast_session_reset(session)
            return _build_detail_response(session)
    raise HTTPException(
        status_code=status.HTTP_400_BAD_REQUEST,
        detail=f"Cannot reset session in status '{session.status.value}'",
    )


@router.get("/{session_id}/pack-ticket", response_model=DownloadTicketResponse)
async def create_pack_ticket(
    session_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> DownloadTicketResponse:
    """Mint a short-lived signed ticket for a native training-pack download.

    Runs the same gating as the download endpoint so failures surface in the
    web UI instead of a broken browser download.
    """
    session = await _get_session_or_404(db, session_id, user.id)
    if session.status != TrainingSessionStatus.ACTIVE:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Can only download pack for active sessions",
        )
    if not Path(session.seed.folder_path).is_file():
        raise HTTPException(
            status_code=status.HTTP_410_GONE,
            detail="This seed pack is no longer available."
            " Seed files are periodically removed after use.",
        )
    try:
        load_mod_dll(Path(settings.mod_dll_path))
    except ModDllUnavailableError:
        logger.exception("Mod DLL unavailable for training session %s pack", session_id)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=MOD_DLL_UNAVAILABLE_DETAIL,
        )
    ticket = sign_download_ticket("training", user.id, session_id, datetime.now(UTC))
    return DownloadTicketResponse(ticket=ticket)


@router.get("/{session_id}/pack")
async def download_pack(
    session_id: uuid.UUID,
    t: str | None = Query(None),
    db: AsyncSession = Depends(get_db),
    user_opt: User | None = Depends(get_current_user_optional),
) -> StreamingResponse:
    """Download seed pack for a training session.

    Auth via the bearer header or a signed ``?t=`` download ticket.
    """
    if t is not None:
        ticket_user_id = verify_download_ticket(t, "training", session_id, datetime.now(UTC))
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

    session = await _get_session_or_404(db, session_id, user.id)
    if session.status != TrainingSessionStatus.ACTIVE:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Can only download pack for active sessions",
        )

    try:
        config = generate_training_config(session)
        stream, content_length = stream_seed_pack_with_config(
            Path(session.seed.folder_path), config, Path(settings.mod_dll_path)
        )
    except ModDllUnavailableError:
        logger.exception("Mod DLL unavailable for training session %s pack", session_id)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=MOD_DLL_UNAVAILABLE_DETAIL,
        )
    except FileNotFoundError:
        logger.warning("Seed zip missing for training session %s", session_id)
        raise HTTPException(
            status_code=status.HTTP_410_GONE,
            detail="This seed pack is no longer available."
            " Seed files are periodically removed after use.",
        )

    username = sanitize_filename(session.user.twitch_username)
    seed_slug = sanitize_filename(session.seed.seed_number)
    filename = f"speedfog_training_{username}_{seed_slug}.zip"
    return StreamingResponse(
        stream,
        media_type="application/zip",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "Content-Length": str(content_length),
        },
    )


@router.get("/{session_id}/ghosts", response_model=list[GhostResponse])
async def get_ghosts(
    session_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
) -> list[GhostResponse]:
    """Get anonymous ghost data for all finished training sessions on the same seed."""
    # Load the target session to get its seed_id
    result = await db.execute(select(TrainingSession).where(TrainingSession.id == session_id))
    session = result.scalar_one_or_none()
    if not session:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Solo session not found")

    # Find all other finished sessions on the same seed
    result = await db.execute(
        select(TrainingSession)
        .where(
            TrainingSession.seed_id == session.seed_id,
            TrainingSession.status == TrainingSessionStatus.FINISHED,
            TrainingSession.id != session_id,
            TrainingSession.zone_history.isnot(None),
        )
        .limit(100)
    )
    ghosts = list(result.scalars().all())

    return [
        GhostResponse(
            zone_history=g.zone_history or [],
            igt_ms=g.igt_ms,
            death_count=g.death_count,
        )
        for g in ghosts
    ]
