"""WebSocket handler for spectator connections."""

import asyncio
import json
import logging
import uuid
from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Any

from fastapi import WebSocket, WebSocketDisconnect
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import selectinload

from speedfog_racing.auth import get_user_by_token
from speedfog_racing.config import settings
from speedfog_racing.models import (
    Caster,
    ChatChannel,
    ChatMessageReaction,
    Invite,
    Participant,
    PlayerTraitScores,
    Race,
    User,
)
from speedfog_racing.models import (
    ChatMessage as ChatMessageModel,
)
from speedfog_racing.services.chat_access import (
    can_read_participants_chat,
    can_read_public_chat,
    can_write_public_chat,
    race_role,
)
from speedfog_racing.services.event_service import leaderboard_points
from speedfog_racing.services.i18n import translate_graph_json
from speedfog_racing.services.relay import leaderboard_entries, without_relay
from speedfog_racing.websocket.handler import BaseSpectatorHandler, close_evicted
from speedfog_racing.websocket.race.manager import (
    SEND_TIMEOUT,
    SpectatorConnection,
    build_leaderboard_payload,
    manager,
    participant_to_info,
    sort_leaderboard,
)
from speedfog_racing.websocket.schemas import (
    REACTION_EMOJIS,
    REPLY_SNIPPET_LENGTH,
    ChatBroadcastMessage,
    ChatHistoryMessage,
    ChatReactionAggregate,
    ChatReactionMessage,
    ChatReactionUpdateMessage,
    ChatReplyContext,
    ParticipantInfo,
    PendingInviteInfo,
    RaceInfoUpdateMessage,
    RaceStateMessage,
    RequestChatHistoryMessage,
    SeedInfo,
    SendChatMessage,
    build_race_info,
)

logger = logging.getLogger(__name__)

MAX_CHAT_HISTORY_MESSAGES = 100  # recent messages sent to each new spectator


def build_seed_info(
    race: Race,
    locale: str = "en",
) -> SeedInfo:
    """Build SeedInfo with graph_json for all spectators.

    Graph structure is always included. Participants already receive it
    in SETUP (for the race detail DAG), so hiding it from anonymous
    spectators provides no real benefit and breaks the OBS overlay.
    """
    seed = race.seed
    if not seed:
        return SeedInfo(total_layers=0)

    graph_json = seed.graph_json or {}

    total_nodes = graph_json.get("total_nodes")
    if total_nodes is None:
        nodes = graph_json.get("nodes", {})
        total_nodes = len(nodes) if isinstance(nodes, dict) else 0

    total_paths = graph_json.get("total_paths", 0)

    graph = seed.graph_json
    if graph is not None:
        graph = without_relay(graph)
        if locale != "en":
            graph = translate_graph_json(graph, locale)

    return SeedInfo(
        seed_id=str(seed.id),
        total_layers=seed.total_layers,
        graph_json=graph,
        total_nodes=total_nodes,
        total_paths=total_paths,
    )


async def load_chat_history(
    session_maker: async_sessionmaker[AsyncSession],
    race_id: uuid.UUID,
    race: Race,
    channel: ChatChannel,
) -> ChatHistoryMessage:
    """Load the most recent chat messages from DB and return the message.

    Capped at MAX_CHAT_HISTORY_MESSAGES (most recent). This keeps the
    payload and DB load bounded when a long-running race accumulates
    hundreds of messages and many spectators connect in rapid succession.
    """
    async with session_maker() as db:
        # Fetch the most recent N messages via created_at DESC + LIMIT, then
        # reverse in-memory so the client still receives them chronologically.
        # Outer-join PlayerTraitScores so users without scored races still
        # appear (trait = None).
        result = await db.execute(
            select(ChatMessageModel, User, PlayerTraitScores)
            .outerjoin(User, ChatMessageModel.user_id == User.id)
            .outerjoin(PlayerTraitScores, PlayerTraitScores.user_id == User.id)
            .where(
                ChatMessageModel.race_id == race_id,
                ChatMessageModel.channel == channel,
            )
            .order_by(ChatMessageModel.created_at.desc(), ChatMessageModel.id.desc())
            .limit(MAX_CHAT_HISTORY_MESSAGES)
        )
        rows = list(reversed(result.all()))

        if not rows:
            return ChatHistoryMessage(channel=channel.value, messages=[])

        traits_by_user = {
            user.id: traits.dominant_trait
            for _, user, traits in rows
            if user is not None and traits is not None
        }

        # Reply contexts: fetch the referenced originals by id (they may be
        # older than the history window). The inner join on User skips
        # system originals; a missing original simply omits the quote.
        reply_ids = {m.reply_to_id for m, _, _ in rows if m.reply_to_id is not None}
        reply_ctx_by_id: dict[uuid.UUID, ChatReplyContext] = {}
        if reply_ids:
            reply_rows = await db.execute(
                select(ChatMessageModel, User)
                .join(User, ChatMessageModel.user_id == User.id)
                .where(ChatMessageModel.id.in_(reply_ids))
            )
            for original, author in reply_rows.all():
                reply_ctx_by_id[original.id] = ChatReplyContext(
                    id=str(original.id),
                    username=author.twitch_username,
                    display_name=author.twitch_display_name,
                    snippet=original.message[:REPLY_SNIPPET_LENGTH],
                )

        reactions_by_msg = await load_reaction_aggregates(db, [m.id for m, _, _ in rows])

    def _resolve_role(user: User) -> str:
        return race_role(race, user) or "spectator"

    messages = []
    for chat_msg, user, _traits in rows:
        if user is None:
            # System message (no user)
            messages.append(
                ChatBroadcastMessage(
                    id=str(chat_msg.id),
                    channel=channel.value,
                    username="",
                    display_name=None,
                    avatar_url=None,
                    role="system",
                    dominant_trait=None,
                    message=chat_msg.message,
                    timestamp=chat_msg.created_at.isoformat(),
                    reactions=reactions_by_msg.get(chat_msg.id, []),
                )
            )
        else:
            messages.append(
                ChatBroadcastMessage(
                    id=str(chat_msg.id),
                    channel=channel.value,
                    username=user.twitch_username,
                    display_name=user.twitch_display_name,
                    avatar_url=user.twitch_avatar_url,
                    role=_resolve_role(user),
                    dominant_trait=traits_by_user.get(chat_msg.user_id),
                    equipped_badge_id=user.equipped_badge_id,
                    equipped_name_template_id=user.equipped_name_template_id,
                    message=chat_msg.message,
                    timestamp=chat_msg.created_at.isoformat(),
                    reply_to=(
                        reply_ctx_by_id.get(chat_msg.reply_to_id)
                        if chat_msg.reply_to_id is not None
                        else None
                    ),
                    reactions=reactions_by_msg.get(chat_msg.id, []),
                )
            )

    return ChatHistoryMessage(channel=channel.value, messages=messages)


async def load_reaction_aggregates(
    db: AsyncSession,
    message_ids: Sequence[uuid.UUID],
) -> dict[uuid.UUID, list[ChatReactionAggregate]]:
    """Aggregate reactions for the given messages.

    Returns, per message id, one aggregate per emoji that has at least
    one reaction, in REACTION_EMOJIS order so clients render the pills
    stably. Usernames are alphabetical for deterministic payloads.
    """
    if not message_ids:
        return {}
    result = await db.execute(
        select(ChatMessageReaction.message_id, ChatMessageReaction.emoji, User.twitch_username)
        .join(User, ChatMessageReaction.user_id == User.id)
        .where(ChatMessageReaction.message_id.in_(message_ids))
        .order_by(User.twitch_username)
    )
    per_message: dict[uuid.UUID, dict[str, list[str]]] = {}
    for message_id, emoji, username in result.all():
        per_message.setdefault(message_id, {}).setdefault(emoji, []).append(username)
    return {
        message_id: [
            ChatReactionAggregate(emoji=emoji, usernames=by_emoji[emoji])
            for emoji in REACTION_EMOJIS
            if emoji in by_emoji
        ]
        for message_id, by_emoji in per_message.items()
    }


class RaceSpectatorHandler(BaseSpectatorHandler):
    """Spectator WebSocket handler for race connections."""

    AUTH_GRACE_PERIOD = 2.0

    def __init__(
        self,
        websocket: WebSocket,
        race_id: uuid.UUID,
        session_maker: async_sessionmaker[AsyncSession],
    ) -> None:
        super().__init__(websocket, race_id, session_maker)
        self._conn = SpectatorConnection(websocket=websocket, locale=self.locale)
        self._chat_info: dict[str, str | None] | None = None
        self._message_handlers["chat"] = self._handle_chat
        self._message_handlers["chat_reaction"] = self._handle_chat_reaction
        self._message_handlers["request_chat_history"] = self._handle_request_chat_history

    async def _auth_and_setup(self) -> bool:
        async with self.session_maker() as db:
            race = await get_race_with_details(db, self.entity_id)  # type: ignore[arg-type]
            if not race:
                await self.websocket.close(code=4004, reason="Race not found")
                return False

            user_obj = await self._try_auth(db)
            user_id = user_obj.id if user_obj else None
            self._conn.user_id = user_id
            self._conn.locale = self.locale

            if user_obj:
                # Prefer user's DB locale over query param
                if user_obj.locale:
                    self._conn.locale = user_obj.locale
                    self.locale = user_obj.locale

                role = race_role(race, user_obj)
                if role is not None:
                    self._conn.role = role
                self._conn.banned = user_obj.banned_at is not None

                participant = next((p for p in race.participants if p.user_id == user_id), None)
                if participant:
                    self._conn.participant_id = participant.id
                    self._conn.participant_status = participant.status

                # Load dominant_trait from PlayerTraitScores
                trait_scores = await db.get(PlayerTraitScores, user_id)
                dominant_trait = trait_scores.dominant_trait if trait_scores else None

                # Snapshot of identity at WS auth time. Changes to equipped
                # rewards mid-session only land in new live broadcasts after
                # a reconnect, but ``load_chat_history`` joins ``User`` so
                # later viewers see the up-to-date values.
                self._chat_info = {
                    "username": user_obj.twitch_username,
                    "display_name": user_obj.twitch_display_name,
                    "avatar_url": user_obj.twitch_avatar_url,
                    "role": role or "spectator",
                    "dominant_trait": dominant_trait,
                    "equipped_badge_id": user_obj.equipped_badge_id,
                    "equipped_name_template_id": user_obj.equipped_name_template_id,
                }

            # Send initial race state (session still open for lazy access)
            await send_race_state(self.websocket, race, locale=self._conn.locale)
            # Follow it with a leaderboard_update so the gap (which rides on
            # leader_splits + layer_entry_igt, absent from race_state) shows
            # immediately instead of after the next layer-crossing broadcast.
            await send_leaderboard_state(self.websocket, race)
        # Session closed, released back to pool within ~2s of connect

        # Load chat history in parallel, send sequentially (safe for single WS).
        # Both gates go through the same chat_access helpers used by the
        # send and broadcast paths so server authorization is consistent.
        now = datetime.now(UTC)
        chat_loads: list[Any] = []
        if can_read_participants_chat(role=self._conn.role):
            chat_loads.append(
                load_chat_history(
                    self.session_maker,
                    self.entity_id,  # type: ignore[arg-type]
                    race,
                    ChatChannel.PARTICIPANTS,
                )
            )
        if can_read_public_chat(
            race,
            role=self._conn.role,
            participant_status=self._conn.participant_status,
            now=now,
        ):
            chat_loads.append(
                load_chat_history(
                    self.session_maker,
                    self.entity_id,  # type: ignore[arg-type]
                    race,
                    ChatChannel.PUBLIC,
                )
            )
        if chat_loads:
            histories = await asyncio.gather(*chat_loads)
            for hist in histories:
                await self.websocket.send_text(hist.model_dump_json())

        return True

    async def _register(self) -> None:
        await manager.connect_spectator(self.entity_id, self._conn)  # type: ignore[arg-type]

    async def _unregister(self) -> None:
        await manager.disconnect_spectator(self.entity_id, self._conn)  # type: ignore[arg-type]

    async def _handle_chat(self, msg: dict[str, Any]) -> None:
        if self._chat_info is None:
            return  # Not authenticated
        if self._conn.banned:
            return

        try:
            chat_msg = SendChatMessage.model_validate(msg)
        except Exception:
            return

        channel = chat_msg.channel
        room = manager.get_room(self.entity_id)  # type: ignore[arg-type]
        if room is None:
            return

        # Validate channel access via the shared chat_access helpers. Public
        # chat additionally needs a fresh race row for the late-join
        # deadline; load it once here and reuse for the broadcast filter.
        now = datetime.now(UTC)
        if channel == "participants" and not can_read_participants_chat(role=self._conn.role):
            return

        # For the public channel we need a fresh race row to evaluate the
        # late-join deadline; it's loaded once in the same session that
        # persists the message and reused for the broadcast filter.
        race: Race | None = None
        async with self.session_maker() as db:
            if channel == "public":
                race = await db.get(Race, self.entity_id)
                if race is None:
                    return
                if not can_write_public_chat(
                    race,
                    user_id=self._conn.user_id,
                    role=self._conn.role,
                    participant_status=self._conn.participant_status,
                    now=now,
                ):
                    return

            # Resolve the reply target in the same race and channel. A stale
            # or cross-channel reference drops the reply link, never the
            # typed message. The inner join on User also excludes system
            # messages (user_id NULL) as reply targets.
            reply_ctx: ChatReplyContext | None = None
            reply_to_id: uuid.UUID | None = None
            if chat_msg.reply_to is not None:
                row = (
                    await db.execute(
                        select(ChatMessageModel, User)
                        .join(User, ChatMessageModel.user_id == User.id)
                        .where(
                            ChatMessageModel.id == chat_msg.reply_to,
                            ChatMessageModel.race_id == self.entity_id,
                            ChatMessageModel.channel == ChatChannel(channel),
                        )
                    )
                ).first()
                if row is not None:
                    original, author = row
                    reply_to_id = original.id
                    reply_ctx = ChatReplyContext(
                        id=str(original.id),
                        username=author.twitch_username,
                        display_name=author.twitch_display_name,
                        snippet=original.message[:REPLY_SNIPPET_LENGTH],
                    )

            db_msg = ChatMessageModel(
                race_id=self.entity_id,
                channel=ChatChannel(channel),
                user_id=self._conn.user_id,
                message=chat_msg.message,
                reply_to_id=reply_to_id,
            )
            db.add(db_msg)
            # Flush assigns the Python-side id and created_at defaults so
            # the broadcast can carry them.
            await db.flush()
            message_id = str(db_msg.id)
            timestamp = db_msg.created_at.isoformat()
            await db.commit()

        broadcast = ChatBroadcastMessage(
            id=message_id,
            channel=channel,
            username=self._chat_info["username"],  # type: ignore[arg-type]
            display_name=self._chat_info["display_name"],
            avatar_url=self._chat_info["avatar_url"],
            role=self._chat_info["role"],  # type: ignore[arg-type]
            dominant_trait=self._chat_info["dominant_trait"],
            equipped_badge_id=self._chat_info["equipped_badge_id"],
            equipped_name_template_id=self._chat_info["equipped_name_template_id"],
            message=chat_msg.message,
            timestamp=timestamp,
            reply_to=reply_ctx,
        )

        msg_json = broadcast.model_dump_json()
        if channel == "participants":
            await room.broadcast_chat_participants(msg_json)
        else:
            assert race is not None  # validated above
            await room.broadcast_chat_public(msg_json, race)

    async def _handle_chat_reaction(self, msg: dict[str, Any]) -> None:
        """Toggle a reaction and broadcast the message's aggregated state.

        Permission mirrors posting: authenticated, and the channel's
        write gate (participants role check / public write check).
        Invalid payloads and unknown targets are silently ignored, like
        every other chat message.
        """
        if self._conn.user_id is None or self._conn.banned:
            return

        try:
            reaction = ChatReactionMessage.model_validate(msg)
        except Exception:
            return

        channel = reaction.channel
        room = manager.get_room(self.entity_id)  # type: ignore[arg-type]
        if room is None:
            return

        if channel == "participants" and not can_read_participants_chat(role=self._conn.role):
            return

        race: Race | None = None
        async with self.session_maker() as db:
            if channel == "public":
                race = await db.get(Race, self.entity_id)
                if race is None:
                    return
                if not can_write_public_chat(
                    race,
                    user_id=self._conn.user_id,
                    role=self._conn.role,
                    participant_status=self._conn.participant_status,
                    now=datetime.now(UTC),
                ):
                    return

            target = (
                await db.execute(
                    select(ChatMessageModel).where(
                        ChatMessageModel.id == reaction.message_id,
                        ChatMessageModel.race_id == self.entity_id,
                        ChatMessageModel.channel == ChatChannel(channel),
                    )
                )
            ).scalar_one_or_none()
            if target is None:
                return

            existing = await db.get(
                ChatMessageReaction,
                (reaction.message_id, self._conn.user_id, reaction.emoji),
            )
            if existing is not None:
                await db.delete(existing)
            else:
                db.add(
                    ChatMessageReaction(
                        message_id=reaction.message_id,
                        user_id=self._conn.user_id,
                        emoji=reaction.emoji,
                    )
                )
            try:
                await db.flush()
            except IntegrityError:
                # Concurrent duplicate toggle (two tabs): the other write
                # won and already broadcast; treat as a no-op.
                await db.rollback()
                return
            aggregates = await load_reaction_aggregates(db, [reaction.message_id])
            await db.commit()

        update = ChatReactionUpdateMessage(
            channel=channel,
            message_id=str(reaction.message_id),
            reactions=aggregates.get(reaction.message_id, []),
        )
        msg_json = update.model_dump_json()
        if channel == "participants":
            await room.broadcast_chat_participants(msg_json)
        else:
            assert race is not None  # validated above
            await room.broadcast_chat_public(msg_json, race)

    async def _handle_request_chat_history(self, msg: dict[str, Any]) -> None:
        """Re-send chat history to a viewer whose access just unlocked.

        The frontend computes ``publicAccess`` locally and sends this
        request when it transitions from locked to readable (late-join
        window expired, viewer just finished/abandoned). The server
        revalidates with the chat_access helpers; rejection is silent.

        For the public channel we also refresh the cached
        ``participant_status`` from DB so a participant who finished
        between auth and now sees the unlock without needing a reconnect.
        """
        try:
            req = RequestChatHistoryMessage.model_validate(msg)
        except Exception:
            return

        channel = req.channel

        if channel == "participants":
            if not can_read_participants_chat(role=self._conn.role):
                return
            async with self.session_maker() as db:
                race = await get_race_with_details(db, self.entity_id)  # type: ignore[arg-type]
            if race is None:
                return
            history = await load_chat_history(
                self.session_maker,
                self.entity_id,  # type: ignore[arg-type]
                race,
                ChatChannel.PARTICIPANTS,
            )
            await self.websocket.send_text(history.model_dump_json())
            return

        # channel == "public"
        async with self.session_maker() as db:
            race = await get_race_with_details(db, self.entity_id)  # type: ignore[arg-type]
            if race is None:
                return
            if self._conn.user_id is not None:
                fresh_participant = next(
                    (p for p in race.participants if p.user_id == self._conn.user_id),
                    None,
                )
                if fresh_participant is not None:
                    self._conn.participant_status = fresh_participant.status

        if not can_read_public_chat(
            race,
            role=self._conn.role,
            participant_status=self._conn.participant_status,
            now=datetime.now(UTC),
        ):
            return

        history = await load_chat_history(
            self.session_maker,
            self.entity_id,  # type: ignore[arg-type]
            race,
            ChatChannel.PUBLIC,
        )
        await self.websocket.send_text(history.model_dump_json())

    async def _try_auth(self, db: AsyncSession) -> User | None:
        """Wait briefly for an auth message. Returns User or None.

        Clients should send either ``{"type": "auth", "token": "..."}`` or
        ``{"type": "no_auth"}`` immediately after connect so the server does
        not have to wait for the full grace period before sending race_state.
        """
        try:
            data = await asyncio.wait_for(
                self.websocket.receive_text(), timeout=self.AUTH_GRACE_PERIOD
            )
            msg = json.loads(data)
            if msg.get("type") == "auth" and isinstance(msg.get("token"), str):
                user = await get_user_by_token(db, msg["token"])
                if user:
                    user.last_seen = datetime.now(UTC)
                    await db.commit()
                    return user
        except TimeoutError:
            pass
        except (json.JSONDecodeError, WebSocketDisconnect):
            pass
        return None


async def handle_spectator_websocket(
    websocket: WebSocket, race_id: uuid.UUID, session_maker: async_sessionmaker[AsyncSession]
) -> None:
    """Handle a spectator WebSocket connection with optional auth."""
    handler = RaceSpectatorHandler(websocket, race_id, session_maker)
    await handler.run()


async def get_race_with_details(db: AsyncSession, race_id: uuid.UUID) -> Race | None:
    """Get race with seed, participants, and casters loaded."""
    result = await db.execute(
        select(Race)
        .options(
            selectinload(Race.seed),
            selectinload(Race.participants).selectinload(Participant.user),
            selectinload(Race.casters).selectinload(Caster.user),
        )
        .where(Race.id == race_id)
    )
    return result.scalar_one_or_none()


async def load_pending_invites(race_id: uuid.UUID) -> list[PendingInviteInfo]:
    """Pending (not yet accepted) invites of a race, oldest first.

    Always re-queried rather than relying on callers to eager-load
    Race.invites: every race_state call site would otherwise need an extra
    option, and the tiny dedicated query is cheaper than auditing every path.
    """
    from speedfog_racing.database import async_session_maker

    async with async_session_maker() as inv_db:
        pending_rows = (
            (
                await inv_db.execute(
                    select(Invite)
                    .where(Invite.race_id == race_id, Invite.accepted.is_(False))
                    .order_by(Invite.created_at.asc())
                )
            )
            .scalars()
            .all()
        )
    return [
        PendingInviteInfo(
            id=str(inv.id),
            twitch_username=inv.twitch_username,
            created_at=inv.created_at.isoformat(),
        )
        for inv in pending_rows
    ]


def build_race_state_payload(
    race: Race,
    *,
    locale: str,
    pending_invites: list[PendingInviteInfo],
) -> str:
    """Serialize the full race_state message (seed graph translated to ``locale``)."""
    room = manager.get_room(race.id)
    connected_ids = set(room.mods.keys()) if room else set()
    graph = race.seed.graph_json if race.seed else None
    sorted_participants, _ = sort_leaderboard(leaderboard_entries(race, graph), graph_json=graph)
    points_map = leaderboard_points(race)
    participant_infos: list[ParticipantInfo] = [
        participant_to_info(
            p,
            connected_ids=connected_ids,
            graph_json=graph,
            include_zone_history=True,
            daily_points=points_map.get(p.id),
        )
        for p in sorted_participants
    ]
    message = RaceStateMessage(
        race=build_race_info(race, countdown_seconds=settings.countdown_seconds),
        seed=build_seed_info(race, locale=locale),
        participants=participant_infos,
        pending_invites=pending_invites,
    )
    return message.model_dump_json()


async def send_race_state(
    websocket: WebSocket,
    race: Race,
    *,
    locale: str = "en",
) -> None:
    """Send current race state to a spectator."""
    pending_invites = await load_pending_invites(race.id)
    await websocket.send_text(
        build_race_state_payload(race, locale=locale, pending_invites=pending_invites)
    )


async def send_leaderboard_state(websocket: WebSocket, race: Race) -> None:
    """Unicast a ``leaderboard_update`` to a just-connected spectator.

    ``race_state`` carries no gap inputs, so without this the web leaderboard
    shows no gap until the next layer-crossing broadcast. Mirrors the in-game
    mod, whose own connection triggers a room-wide leaderboard broadcast.
    """
    room = manager.get_room(race.id)
    connected_ids = set(room.mods.keys()) if room else set()
    graph = race.seed.graph_json if race.seed else None
    payload = build_leaderboard_payload(
        leaderboard_entries(race, graph), connected_ids=connected_ids, graph_json=graph
    )
    await websocket.send_text(payload)


async def broadcast_race_state_update(race_id: uuid.UUID, race: Race) -> None:
    """Send race_state to each spectator with per-connection locale.

    The state (tens to hundreds of KB with the seed graph) is built once per
    locale and the pending invites are queried once, however many spectators
    are watching.
    """
    room = manager.get_room(race_id)
    if not room:
        return

    # Snapshot to avoid issues with concurrent dict modification
    snapshot = list(room.spectators.values())
    if not snapshot:
        return

    pending_invites: list[PendingInviteInfo] | None
    try:
        # Bounded like a send: callers (HTTP handlers, the mod message loop)
        # await the broadcast, and a saturated connection pool would
        # otherwise hold them for the pool timeout.
        pending_invites = await asyncio.wait_for(
            load_pending_invites(race_id), timeout=SEND_TIMEOUT
        )
    except Exception:
        logger.warning("Error loading pending invites for race %s", race_id, exc_info=True)
        pending_invites = None
    payloads: dict[str, str] = {}

    async def _send_to(conn: SpectatorConnection) -> SpectatorConnection | None:
        try:
            if pending_invites is None:
                return conn  # evicted below, the reconnect resyncs the state
            payload = payloads.get(conn.locale)
            if payload is None:
                payload = build_race_state_payload(
                    race, locale=conn.locale, pending_invites=pending_invites
                )
                payloads[conn.locale] = payload
            await asyncio.wait_for(conn.websocket.send_text(payload), timeout=SEND_TIMEOUT)
        except Exception:
            logger.warning(
                "Error sending race state to spectator in race %s", race_id, exc_info=True
            )
            return conn
        return None

    results = await asyncio.gather(*(_send_to(conn) for conn in snapshot))
    for conn in results:
        if conn is not None and room.spectators.pop(conn.connection_id, None) is not None:
            close_evicted(conn.websocket)


async def broadcast_race_info_update(race: Race) -> None:
    """Push a RaceInfo snapshot to every connected mod and spectator.

    Called whenever a race-level field changes (PATCH /races, a playoff
    race's first finish setting its deadline) so clients can refresh their
    cached state (race_duration_minutes extension, max_participants bump,
    etc.) without reconnecting.
    """
    room = manager.get_room(race.id)
    if not room:
        return
    message = RaceInfoUpdateMessage(
        race=build_race_info(race, countdown_seconds=settings.countdown_seconds),
    )
    await room.broadcast_to_all(message.model_dump_json())
