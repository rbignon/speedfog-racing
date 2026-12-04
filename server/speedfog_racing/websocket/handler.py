"""Base WebSocket handler classes and shared utilities.

Module-level pure functions and constants (moved from common.py and race/mod.py),
plus three base classes: BaseHandler, BaseModHandler, BaseSpectatorHandler.
"""

import asyncio
import json
import logging
import time
from abc import ABC, abstractmethod
from collections import deque
from collections.abc import Callable
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Generic, Protocol, TypeVar

import sentry_sdk
from fastapi import WebSocket, WebSocketDisconnect
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from speedfog_racing.config import settings
from speedfog_racing.services.grace_service import load_graces_mapping, resolve_zone_query
from speedfog_racing.services.i18n import translate_zone_update
from speedfog_racing.services.layer_service import (
    compute_zone_update,
    get_layer_for_node,
    get_start_node,
)
from speedfog_racing.services.race_items import extract_race_item_catalog, use_flag_map
from speedfog_racing.services.weapons import bump_combo, filter_equipped
from speedfog_racing.versioning import evaluate_mod_compat
from speedfog_racing.websocket.schemas import (
    CONDITION_MESSAGES,
    PROTOCOL_VERSION,
    AuthErrorMessage,
    ErrorCode,
    ErrorMessage,
    EventFlagAckMessage,
    PingMessage,
    ZoneQueryAckMessage,
)

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------
HEARTBEAT_INTERVAL = 30.0  # seconds between pings
SEND_TIMEOUT = 5.0  # seconds before a send is considered failed
MOD_AUTH_TIMEOUT = 5.0  # seconds to wait for auth message
MAX_FRESH_IGT_MS = 60_000  # 60s: fresh save reaches first load screen at ~3-5s, with margin
MAX_IGT_MS = 2_147_483_647  # PostgreSQL int4 column max (~24.85 days)
# Forward slack for the wrong-save guard: a reported IGT may exceed the
# recorded one by at most the elapsed wall-clock time plus this margin
# (in-game time can never advance faster than real time).
WRONG_SAVE_FORWARD_SLACK_MS = 60_000
# Rollback size logged as a probable backup restore. Mirrors the mod's
# reload-classification bound (SAVE_RELOAD_IGT_DROP_MS): smaller
# regressions are ordinary quit-outs, not worth a trace.
IGT_ROLLBACK_LOG_MS = 60_000
MAX_DEATH_COUNT = 10_000
MAX_ZONE_HISTORY = 1000  # 1000 event flags allocated per seed
MSG_RATE_WINDOW = 10.0  # sliding window in seconds
MSG_RATE_LIMIT = 200  # max messages per window (normal mod sends ~2/s)

# Shared entrances (DuplicateEntrance in FogMod) inject multiple SetEventFlag
# instructions for the same warp, all resolving to the same node_id via event_map.
# The mod sends each flag as a separate WebSocket message within a single frame,
# so they arrive with near-identical IGT. This tolerance window deduplicates them.
SHARED_ENTRANCE_DEDUP_MS = 1000


def sentry_breadcrumb(func: Callable[..., Any]) -> Callable[..., Any]:
    """Mark a WebSocket message handler as generating a Sentry breadcrumb."""
    func._sentry_breadcrumb = True  # type: ignore[attr-defined]
    return func


# ---------------------------------------------------------------------------
# MessageRateLimiter
# ---------------------------------------------------------------------------
@dataclass
class MessageRateLimiter:
    """Sliding window rate limiter for WebSocket messages."""

    window: float = MSG_RATE_WINDOW
    limit: int = MSG_RATE_LIMIT
    _timestamps: deque[float] = field(init=False, default_factory=deque)

    def check(self) -> bool:
        """Record a message and return True if within limit, False if exceeded."""
        now = time.monotonic()
        cutoff = now - self.window
        while self._timestamps and self._timestamps[0] < cutoff:
            self._timestamps.popleft()
        self._timestamps.append(now)
        return len(self._timestamps) <= self.limit


# ---------------------------------------------------------------------------
# ZoneQueryInput
# ---------------------------------------------------------------------------
@dataclass
class ZoneQueryInput:
    """Parsed zone_query message fields."""

    grace_entity_id: int | None
    map_id: str | None
    position: tuple[Any, ...] | None
    play_region_id: int | None
    igt_ms: int | None
    message_id: int | None
    quit_out: bool


# ---------------------------------------------------------------------------
# Pure functions
# ---------------------------------------------------------------------------
def clamp_igt(value: object) -> int | None:
    """Validate and return igt_ms, or None if out of range."""
    if not isinstance(value, int):
        return None
    if not (0 <= value <= MAX_IGT_MS):
        logger.warning("igt_ms out of range: %s", value)
        return None
    return value


def is_igt_plausible(
    stored_igt_ms: int,
    last_change_at: datetime | None,
    igt_ms: int,
    now: datetime,
) -> bool:
    """True when a reported IGT is physically possible for the tracked save.

    Regressions are always plausible: backup restores legitimately roll
    the save back (see the SpeedFog save-backup system). A forward jump is
    plausible only when it does not outrun wall-clock time since the last
    accepted report. ``last_change_at`` None disables the forward check
    (no reference available, e.g. training sessions).
    """
    delta = igt_ms - stored_igt_ms
    if delta <= 0 or last_change_at is None:
        return True
    if last_change_at.tzinfo is None:
        last_change_at = last_change_at.replace(tzinfo=UTC)
    wall_ms = (now - last_change_at).total_seconds() * 1000
    return delta <= wall_ms + WRONG_SAVE_FORWARD_SLACK_MS


def clamp_death_count(value: object) -> int | None:
    """Validate and return death_count, or None if out of range."""
    if not isinstance(value, int):
        return None
    if not (0 <= value <= MAX_DEATH_COUNT):
        logger.warning("death_count out of range: %s", value)
        return None
    return value


async def heartbeat_loop(
    websocket: WebSocket,
    *,
    interval: float = HEARTBEAT_INTERVAL,
    send_timeout: float = SEND_TIMEOUT,
) -> None:
    """Send periodic ping messages; close on failure so receive_text() raises."""
    ping_json = PingMessage().model_dump_json()
    try:
        while True:
            await asyncio.sleep(interval)
            await asyncio.wait_for(websocket.send_text(ping_json), timeout=send_timeout)
    except Exception:
        logger.debug("Heartbeat failed, closing connection")
        try:
            await websocket.close()
        except Exception:
            pass


# Close code for a connection dropped from its room after a failed send
# ("Try Again Later"). Below 4000, so web and mod clients reconnect and
# resync instead of treating it as a permanent application error.
EVICTED_CLOSE_CODE = 1013

# Strong references to in-flight eviction closes (tasks are otherwise only
# weakly held by the loop).
_eviction_closes: set[asyncio.Task[None]] = set()


def close_evicted(
    websocket: WebSocket,
    code: int = EVICTED_CLOSE_CODE,
    reason: str = "evicted after failed send",
    what: str = "evicted connection",
) -> None:
    """Close a connection just evicted from its room, without waiting for it.

    Eviction stops room broadcasts to the connection, but its handler's
    heartbeat would keep the socket alive and the client would silently stop
    receiving updates. Closing makes the client reconnect. The close runs in
    the background: the handshake with a stalled peer can take seconds (up to
    twice the close timeout, 20 s, with a peer that is gone) and must not hold
    up the caller: the broadcast that detected the failure, or the handler of
    the new connection that replaced this one (``code`` 4000).
    """

    async def _close() -> None:
        try:
            await websocket.close(code=code, reason=reason)
        except Exception:
            logger.debug("Failed to close %s", what, exc_info=True)

    task = asyncio.create_task(_close())
    _eviction_closes.add(task)
    task.add_done_callback(_eviction_closes.discard)


def extract_event_ids(graph_json: dict[str, Any]) -> tuple[list[int], int | None]:
    """Extract sorted event_ids and finish_event from graph_json."""
    finish_event_id: int | None = None
    event_ids: list[int] = []

    event_map = graph_json.get("event_map", {})
    finish = graph_json.get("finish_event")
    if isinstance(finish, int):
        finish_event_id = finish
    if event_map:
        event_ids = sorted(int(k) for k in event_map.keys())
        if finish_event_id is not None and finish_event_id not in event_ids:
            event_ids.append(finish_event_id)

    return event_ids, finish_event_id


def extract_flag_layers(graph_json: dict[str, Any]) -> dict[str, int]:
    """Map each fog flag of ``event_map`` to the layer of its node.

    The finish flag is not in ``event_map``. Flags whose node is missing from
    ``nodes`` are dropped (``get_layer_for_node`` would report layer 0).
    """
    nodes = graph_json.get("nodes", {})
    return {
        flag: get_layer_for_node(node_id, graph_json)
        for flag, node_id in graph_json.get("event_map", {}).items()
        if node_id in nodes
    }


def extract_boss_flags(graph_json: dict[str, Any]) -> dict[int, str]:
    """Map each boss defeat flag of the graph to its node id.

    The final boss is left out (its kill is the run's finish, tracked
    separately): a ``final_boss`` node, and any node carrying
    ``finish_boss_defeat_flag``. A flag carried by two nodes cannot say which
    arena was cleared, so it is dropped.
    """
    nodes = graph_json.get("nodes", {})
    if not isinstance(nodes, dict):
        return {}
    finish_flag = graph_json.get("finish_boss_defeat_flag")
    flags: dict[int, str] = {}
    shared: set[int] = set()
    for node_id, node in nodes.items():
        if not isinstance(node, dict) or node.get("type") == "final_boss":
            continue
        flag = node.get("defeat_flag")
        if not isinstance(flag, int) or isinstance(flag, bool) or flag <= 0:
            continue
        if flag == finish_flag:
            continue
        if flag in flags:
            shared.add(flag)
        flags[flag] = node_id
    return {flag: node_id for flag, node_id in flags.items() if flag not in shared}


def node_defeat_flag(boss_flags: dict[int, str], node_id: str) -> int | None:
    """The defeat flag ``boss_flags`` (``extract_boss_flags``) maps to ``node_id``."""
    return next((flag for flag, node in boss_flags.items() if node == node_id), None)


def final_boss_node(graph_json: dict[str, Any]) -> str | None:
    """The id of the graph's ``final_boss`` node, None when it has none or several."""
    nodes = graph_json.get("nodes", {})
    if not isinstance(nodes, dict):
        return None
    final = [
        node_id
        for node_id, node in nodes.items()
        if isinstance(node, dict) and node.get("type") == "final_boss"
    ]
    return final[0] if len(final) == 1 else None


def reached_final_zone(
    graph_json: dict[str, Any], zone_history: list[dict[str, Any]] | None
) -> bool:
    """True when a zone history contains a node of the seed's final zone.

    The final zone is the ``final_boss`` node. A graph without one (older
    seed eras) ends on the nodes of its highest layer. A graph with no
    layered node has no final zone: nothing reaches it.
    """
    nodes = graph_json.get("nodes", {})
    if not isinstance(nodes, dict):
        return False
    final = {
        node_id
        for node_id, node in nodes.items()
        if isinstance(node, dict) and node.get("type") == "final_boss"
    }
    if not final:
        layers = {
            node_id: node["layer"]
            for node_id, node in nodes.items()
            if isinstance(node, dict) and isinstance(node.get("layer"), int)
        }
        if layers:
            top = max(layers.values())
            final = {node_id for node_id, layer in layers.items() if layer == top}
    return any(entry.get("node_id") in final for entry in zone_history or [])


def attribute_deaths(
    zone_history: list[dict[str, Any]],
    current_zone: str,
    delta: int,
) -> list[dict[str, Any]]:
    """Attribute death delta to the most recent visit of current_zone.

    Deep-copies entries so mutations don't affect the committed state.
    SQLAlchemy compares new vs committed to detect dirt.
    Returns a new list suitable for JSON column assignment.
    """
    history = [dict(e) for e in zone_history]
    for entry in reversed(history):
        if entry.get("node_id") == current_zone:
            entry["deaths"] = entry.get("deaths", 0) + delta
            break
    return history


def record_boss_kill(
    zone_history: list[dict[str, Any]],
    node_id: str,
    igt_ms: int,
) -> list[dict[str, Any]] | None:
    """Stamp a boss kill on the most recent visit of ``node_id``.

    Copies entries like ``attribute_deaths``. Returns None when nothing
    changes: an entry of the node already carries a kill (the first kill is
    kept) or the history never visited the node.
    """
    if any("boss_kill_igt_ms" in e for e in zone_history if e.get("node_id") == node_id):
        return None
    history = [dict(e) for e in zone_history]
    for entry in reversed(history):
        if entry.get("node_id") == node_id:
            entry["boss_kill_igt_ms"] = igt_ms
            return history
    return None


def is_shared_entrance_duplicate(history: list[dict[str, Any]], node_id: str, igt: int) -> bool:
    """Check if this event flag is a duplicate from shared entrance multi-flag injection."""
    return bool(
        history
        and history[-1].get("node_id") == node_id
        and abs(history[-1].get("igt_ms", 0) - igt) <= SHARED_ENTRANCE_DEDUP_MS
    )


def detect_layer_jump(
    graph_json: dict[str, Any],
    zone_history: list[dict[str, Any]],
    new_node_id: str,
) -> tuple[str, int, int, list[str]] | None:
    """Detect an event_flag that skips layers relative to the previous entry.

    Fog gates always traverse from layer N to layer N+1 by design. If a new
    event_flag produces an entry whose layer is not ``last.layer + 1``, a
    backtrack entry was probably missed (for example a respawn inside a
    previously-traversed node that the zone_query resolver could not localize)
    or there is a bug in event_map resolution.

    Returns ``(last_node_id, last_layer, new_layer, bridge_candidates)`` when a
    jump is detected, ``None`` otherwise. ``bridge_candidates`` lists
    already-visited graph neighbors of ``new_node_id`` at ``new_layer - 1``,
    i.e. plausible missed-backtrack nodes, for diagnostic logging.
    """
    if not zone_history:
        return None
    last_node_id = zone_history[-1].get("node_id")
    if not isinstance(last_node_id, str) or last_node_id == new_node_id:
        return None
    nodes = graph_json.get("nodes", {})
    last_node = nodes.get(last_node_id)
    new_node = nodes.get(new_node_id)
    if not isinstance(last_node, dict) or not isinstance(new_node, dict):
        return None
    last_layer = last_node.get("layer")
    new_layer = new_node.get("layer")
    if not isinstance(last_layer, int) or not isinstance(new_layer, int):
        return None
    if new_layer == last_layer + 1:
        return None
    neighbors: set[str] = set()
    for edge in graph_json.get("edges", []):
        if not isinstance(edge, dict):
            continue
        src = edge.get("from")
        dst = edge.get("to")
        if dst == new_node_id and isinstance(src, str):
            neighbors.add(src)
        elif src == new_node_id and isinstance(dst, str):
            neighbors.add(dst)
    explored = {
        entry.get("node_id") for entry in zone_history if isinstance(entry.get("node_id"), str)
    }
    bridges = sorted(
        n
        for n in neighbors
        if n in explored
        and isinstance(nodes.get(n), dict)
        and nodes[n].get("layer") == new_layer - 1
    )
    return (last_node_id, last_layer, new_layer, bridges)


def parse_zone_query_input(msg: dict[str, Any]) -> ZoneQueryInput | None:
    """Parse a zone_query message. Returns None if neither grace nor map_id present."""
    grace_entity_id = msg.get("grace_entity_id")
    if isinstance(grace_entity_id, int) and grace_entity_id != 0:
        pass  # valid
    else:
        grace_entity_id = None

    map_id_str = msg.get("map_id") if isinstance(msg.get("map_id"), str) else None

    if grace_entity_id is None and map_id_str is None:
        return None

    raw_pos = msg.get("position")
    position = tuple(raw_pos) if isinstance(raw_pos, list) and len(raw_pos) == 3 else None
    raw_pr = msg.get("play_region_id")
    play_region_id = raw_pr if isinstance(raw_pr, int) else None
    igt_ms = clamp_igt(msg.get("igt_ms"))

    raw_message_id = msg.get("message_id")
    message_id = raw_message_id if isinstance(raw_message_id, int) else None

    quit_out = msg.get("quit_out") is True

    return ZoneQueryInput(
        grace_entity_id=grace_entity_id,
        map_id=map_id_str,
        position=position,
        play_region_id=play_region_id,
        igt_ms=igt_ms,
        message_id=message_id,
        quit_out=quit_out,
    )


_graces_mapping: dict[str, dict[str, Any]] | None = None


def get_graces_mapping() -> dict[str, dict[str, Any]]:
    """Lazily load and cache the graces mapping."""
    global _graces_mapping  # noqa: PLW0603
    if _graces_mapping is None:
        _graces_mapping = load_graces_mapping()
    return _graces_mapping


# ---------------------------------------------------------------------------
# Protocol for mod entity (Participant or TrainingSession)
# ---------------------------------------------------------------------------
class ModEntity(Protocol):
    zone_history: list[dict[str, Any]] | None
    current_zone: str | None
    igt_ms: int
    death_count: int


T = TypeVar("T", bound=ModEntity)


# ---------------------------------------------------------------------------
# BaseHandler
# ---------------------------------------------------------------------------
class BaseHandler(ABC):
    """Shared WebSocket lifecycle: accept, heartbeat, exception handling, cleanup."""

    def __init__(
        self,
        websocket: WebSocket,
        entity_id: object,
        session_maker: async_sessionmaker[AsyncSession],
    ) -> None:
        self.websocket = websocket
        self.entity_id = entity_id
        self.session_maker = session_maker
        self.locale = "en"
        self._connected = False
        # Subclasses populate in __init__: msg_type -> async handler(msg)
        self._message_handlers: dict[str, Callable[..., Any]] = {}

    @property
    def log_ref(self) -> str:
        """Identify this connection in log lines, as ``key=value`` pairs.

        Several connections can share one entity (every mod of a race
        shares the race id), so a subclass whose entity does not pin down
        a single player overrides this to name the player too.
        """
        return f"entity={self.entity_id}"

    async def run(self) -> None:
        await self.websocket.accept()
        try:
            if not await self._initialize():
                return
            self._connected = True
            self._configure_sentry_scope()
            heartbeat_task = asyncio.create_task(heartbeat_loop(self.websocket))
            try:
                await self._message_loop()
            finally:
                heartbeat_task.cancel()
                try:
                    await heartbeat_task
                except asyncio.CancelledError:
                    pass
        except WebSocketDisconnect:
            logger.info("%s disconnected: %s", type(self).__name__, self.log_ref)
        except Exception:
            logger.exception("%s error: %s", type(self).__name__, self.log_ref)
            sentry_sdk.capture_exception()
        finally:
            if self._connected:
                await self._cleanup()

    async def _message_loop(self) -> None:
        rate_limiter = MessageRateLimiter()
        while True:
            raw = await self.websocket.receive_text()
            if not rate_limiter.check():
                logger.warning("Rate limit exceeded: %s", self.log_ref)
                await self.websocket.close(code=4008, reason="Rate limit exceeded")
                return
            try:
                msg = json.loads(raw)
            except (json.JSONDecodeError, ValueError):
                continue
            if msg.get("type") == "pong":
                continue
            await self._handle_message(msg)

    async def _handle_message(self, msg: dict[str, Any]) -> None:
        msg_type = msg.get("type")
        handler = self._message_handlers.get(msg_type)  # type: ignore[arg-type]
        if handler:
            if getattr(handler, "_sentry_breadcrumb", False):
                sentry_sdk.add_breadcrumb(
                    category="websocket",
                    message=f"Received: {msg_type}",
                    level="info",
                )
            await handler(msg)
        else:
            logger.warning(
                "%s: unknown message type: %s %s", type(self).__name__, msg_type, self.log_ref
            )

    @abstractmethod
    async def _initialize(self) -> bool: ...

    @abstractmethod
    async def _cleanup(self) -> None: ...

    def _configure_sentry_scope(self) -> None:
        """Set Sentry tags for this connection. Override to enrich."""
        sentry_sdk.set_tag("entity_id", str(self.entity_id))
        sentry_sdk.set_tag("handler", type(self).__name__)


# ---------------------------------------------------------------------------
# BaseModHandler
# ---------------------------------------------------------------------------
class BaseModHandler(BaseHandler, Generic[T]):
    """Mod-specific lifecycle: auth, shared game message handlers.

    Type parameter T is the entity type (Participant or TrainingSession).
    """

    def __init__(
        self,
        websocket: WebSocket,
        entity_id: object,
        session_maker: async_sessionmaker[AsyncSession],
    ) -> None:
        super().__init__(websocket, entity_id, session_maker)
        self.mod_version: str | None = None
        self.mod_protocol_version: str | None = None
        # Set at auth: the run's seed is known beforehand (Set Seed), so its
        # zone_updates name every exit's destination, visited or not.
        self._reveal_exits = False
        # extract_boss_flags of the graph held in _boss_flags_graph (see
        # _boss_flags): every event_flag needs it, fog flags included.
        self._boss_flags_graph: dict[str, Any] | None = None
        self._boss_flags_map: dict[int, str] = {}
        # Same for the race item use flags (see _race_item_use_flags).
        self._item_use_flags_graph: dict[str, Any] | None = None
        self._item_use_flags_map: dict[int, str] = {}
        # A stale save and an implausible IGT are refused at every
        # status_update, about once a second for as long as that save is
        # loaded: the first refusal of a stretch warns, the next ones are
        # debug. An accepted report ends the stretch.
        self._stale_save_warned = False
        self._implausible_igt_warned = False
        self._message_handlers = {
            "status_update": self._handle_status_update,
            "event_flag": self._handle_event_flag,
            "zone_query": self._handle_zone_query,
        }

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------
    async def _initialize(self) -> bool:
        if not await self._auth_phase():
            return False
        await self._on_authenticated()
        return True

    async def _cleanup(self) -> None:
        await self._on_disconnect()

    def _configure_sentry_scope(self) -> None:
        super()._configure_sentry_scope()
        sentry_sdk.set_tag("connection_type", "mod")

    async def _auth_phase(self) -> bool:
        """Run the auth handshake: timeout, JSON parse, type/token check, delegate."""
        try:
            auth_data = await asyncio.wait_for(
                self.websocket.receive_text(), timeout=MOD_AUTH_TIMEOUT
            )
        except TimeoutError:
            logger.warning("Mod auth timeout: %s", self.log_ref)
            await self.websocket.close(code=4001, reason="Auth timeout")
            return False

        try:
            auth_msg = json.loads(auth_data)
        except json.JSONDecodeError:
            await self._send_auth_error("Invalid JSON")
            return False

        if auth_msg.get("type") != "auth" or "mod_token" not in auth_msg:
            await self._send_auth_error("Invalid auth message")
            return False

        self.mod_protocol_version = auth_msg.get("protocol_version")
        self.mod_version = auth_msg.get("mod_version")
        compat = evaluate_mod_compat(
            self.mod_protocol_version,
            self.mod_version,
            server_protocol=PROTOCOL_VERSION,
            min_release=settings.min_mod_version,
        )
        if compat.reject_reason is not None:
            logger.info(
                "Mod rejected (version): %s, protocol=%s, version=%s",
                self.log_ref,
                self.mod_protocol_version or "absent",
                self.mod_version or "unknown",
            )
            await self._send_auth_error(compat.reject_reason)
            return False
        logger.info(
            "Mod version: %s, protocol=%s, version=%s",
            self.log_ref,
            self.mod_protocol_version or "absent",
            self.mod_version or "unknown",
        )
        sentry_sdk.set_tag("mod_version", self.mod_version or "unknown")

        return await self._authenticate(auth_msg["mod_token"])

    # ------------------------------------------------------------------
    # Send helpers (use self.websocket, no module-level counterpart)
    # ------------------------------------------------------------------
    async def _send_auth_error(self, message: str) -> None:
        """Send auth error and close connection."""
        logger.warning("Auth error: %s", message)
        try:
            error = AuthErrorMessage(message=message)
            await self.websocket.send_text(error.model_dump_json())
            await self.websocket.close(code=4003, reason=message)
        except Exception:
            pass

    def _progress_session(self) -> AbstractAsyncContextManager[AsyncSession]:
        """The session of a progress handler (status_update, event_flag,
        zone_query). A hook: a handler whose entity load locks a row decides
        here what the row's hold may span."""
        return self.session_maker()

    async def _answer(self, payload: str) -> None:
        """What a progress handler answers its mod from inside its session (a
        condition, an acknowledgement), bounded by ``SEND_TIMEOUT``. A failed
        send is the connection's own end to find."""
        try:
            await asyncio.wait_for(self.websocket.send_text(payload), timeout=SEND_TIMEOUT)
        except Exception:
            pass

    async def _send_condition(self, code: ErrorCode) -> None:
        """Send a coded condition error with its canonical message."""
        await self._send_error(CONDITION_MESSAGES[code], code=code)

    async def _send_error(self, message: str, code: str | None = None) -> None:
        """Send a generic error message to the mod."""
        await self._answer(ErrorMessage(message=message, code=code).model_dump_json())

    async def _send_event_flag_ack(self, message_id: int) -> None:
        """Acknowledge persistence of an event_flag message."""
        await self._answer(EventFlagAckMessage(message_id=message_id).model_dump_json())

    async def _send_zone_query_ack(self, message_id: int) -> None:
        """Acknowledge a zone_query that could not produce a zone_update."""
        await self._answer(ZoneQueryAckMessage(message_id=message_id).model_dump_json())

    async def _send_zone_update(
        self,
        node_id: str,
        graph_json: dict[str, Any],
        zone_history: list[dict[str, Any]] | None,
        *,
        is_first_visit: bool = False,
        message_id: int | None = None,
    ) -> None:
        """Send a zone_update unicast to the originating mod."""
        msg = compute_zone_update(
            node_id,
            graph_json,
            zone_history,
            is_first_visit=is_first_visit,
            reveal_exits=self._reveal_exits,
            defeat_flag=node_defeat_flag(self._boss_flags(graph_json), node_id),
        )
        if msg:
            if message_id is not None:
                msg["message_id"] = message_id
            msg = translate_zone_update(msg, self.locale)
            try:
                await asyncio.wait_for(
                    self.websocket.send_text(json.dumps(msg)), timeout=SEND_TIMEOUT
                )
                logger.info(
                    "zone_update sent: node_id=%s %s",
                    node_id,
                    self.log_ref,
                )
            except Exception:
                logger.warning(
                    "Failed to send zone_update: %s node=%s",
                    self.log_ref,
                    node_id,
                )

    # ------------------------------------------------------------------
    # Shared game handlers
    # ------------------------------------------------------------------
    async def _handle_status_update(self, msg: dict[str, Any]) -> None:
        """Update IGT and death count. Shared logic for race and training."""
        delta = 0
        history_changed = False
        became_active = False

        async with self._progress_session() as db:
            entity = await self._load_entity_for_status_update(db)
            if entity is None:
                return

            if not await self._validate_for_status_update(entity):
                return

            igt_ms_val = clamp_igt(msg.get("igt_ms"))

            if igt_ms_val is None:
                return

            # Gate: reject stale saves on first initialization
            if not entity.zone_history and igt_ms_val > MAX_FRESH_IGT_MS:
                log = logger.debug if self._stale_save_warned else logger.warning
                log("Rejected stale save: %s igt_ms=%d", self.log_ref, igt_ms_val)
                self._stale_save_warned = True
                await self._send_condition(ErrorCode.FRESH_SAVE_REQUIRED)
                return

            # Wrong-save guard: an IGT that outruns wall-clock time cannot
            # come from the tracked save. Record nothing; the error is
            # re-sent on every rejected update, so the mod's banner stays
            # effectively continuous. Recovery is stateless: the next
            # plausible report is simply accepted.
            if not self._igt_plausible(entity, igt_ms_val):
                log = logger.debug if self._implausible_igt_warned else logger.warning
                log(
                    "Rejected implausible IGT (wrong save?): %s reported=%d recorded=%d",
                    self.log_ref,
                    igt_ms_val,
                    entity.igt_ms,
                )
                self._implausible_igt_warned = True
                await self._send_condition(ErrorCode.WRONG_SAVE)
                return
            self._stale_save_warned = False
            self._implausible_igt_warned = False

            # Large rollback: backup restore (or another save); accepted by
            # design. Logs about once per second until the replay catches
            # up, which doubles as the trace of the whole replay window.
            if igt_ms_val + IGT_ROLLBACK_LOG_MS <= entity.igt_ms:
                logger.info(
                    "IGT rollback accepted (backup restore?): %s reported=%d recorded=%d",
                    self.log_ref,
                    igt_ms_val,
                    entity.igt_ms,
                )

            self._on_igt_change(entity, igt_ms_val)

            # Record start node on first status_update.
            # Must happen BEFORE death attribution so current_zone/zone_history exist.
            if not entity.zone_history:
                graph_json = self._get_graph_json(entity)
                if graph_json:
                    start_node = get_start_node(graph_json)
                    if start_node:
                        entity.zone_history = [
                            {"node_id": start_node, "igt_ms": 0, "type": "spawn"}
                        ]
                        entity.current_zone = start_node
                        history_changed = True
                        became_active = True
                        self._on_first_init(entity, start_node)

            new_death_count = clamp_death_count(msg.get("death_count"))
            if new_death_count is not None:
                delta = new_death_count - entity.death_count
                if delta < 0:
                    logger.warning(
                        "Negative death delta %d for %s (stored=%d, received=%d)",
                        delta,
                        self.log_ref,
                        entity.death_count,
                        new_death_count,
                    )
                if delta > 0 and entity.current_zone and entity.zone_history:
                    new_history = attribute_deaths(
                        entity.zone_history,
                        entity.current_zone,
                        delta,
                    )
                    entity.zone_history = new_history
                    history_changed = True
                entity.death_count = new_death_count

            raw_weapons = msg.get("weapons")
            live_weapons: list[int] | None = None
            if isinstance(raw_weapons, list) and len(raw_weapons) == 2 and entity.zone_history:
                left = filter_equipped(raw_weapons[0] if isinstance(raw_weapons[0], int) else None)
                right = filter_equipped(raw_weapons[1] if isinstance(raw_weapons[1], int) else None)
                # Skip when no tracked weapon was observed this tick (loading
                # screen, all-filtered, unreadable memory). Preserves whatever
                # counter was already accumulated for this zone.
                if left is not None or right is not None:
                    # The same canonical shape bump_combo stores: this tick's
                    # observation also rides the broadcast below, so
                    # spectators track the equipped combo live.
                    live_weapons = [w for w in (left, right) if w is not None]
                    current = entity.zone_history[-1].get("weapons", []) or []
                    new_weapons = bump_combo(current, left, right)
                    new_history = [dict(e) for e in entity.zone_history]
                    new_history[-1]["weapons"] = new_weapons
                    entity.zone_history = new_history
                    history_changed = True

            new_debug_flags = self._record_debug_flags(entity, msg.get("debug_flags"), igt_ms_val)

            await db.commit()

        if new_debug_flags:
            await self._on_debug_flags_recorded(entity, new_debug_flags)

        await self._broadcast_after_status_update(
            entity,
            became_active=became_active,
            death_delta=delta,
            history_changed=history_changed,
            weapons=live_weapons,
        )

    @sentry_breadcrumb
    async def _handle_event_flag(self, msg: dict[str, Any]) -> None:
        """Handle a fog gate traversal, boss kill or race item use event flag."""
        flag_id = msg.get("flag_id")
        if not isinstance(flag_id, int):
            return
        raw_message_id = msg.get("message_id")
        message_id = raw_message_id if isinstance(raw_message_id, int) else None

        raw_igt = clamp_igt(msg.get("igt_ms"))
        igt = raw_igt if raw_igt is not None else 0
        is_finish = False
        node_id: str | None = None
        seed_graph: dict[str, Any] | None = None
        is_first_visit = False
        prev_zone_history_len: int | None = None
        entity: T | None = None
        killed_node: str | None = None
        is_boss_flag = False
        used_goods: str | None = None

        async with self._progress_session() as db:
            entity = await self._load_entity_for_event_flag(db, flag_id)
            if entity is None:
                return

            if not await self._validate_for_event_flag(entity, message_id):
                return

            # Guard: zone_history must be initialized by the first valid status_update
            # before processing event flags. Without this, stale flags persisted in a
            # loaded save bypass the fresh-save IGT gate in _handle_status_update.
            if not entity.zone_history:
                if message_id is not None:
                    await self._send_event_flag_ack(message_id)
                return

            seed_graph = self._get_graph_json(entity)
            if not seed_graph:
                if message_id is not None:
                    await self._send_event_flag_ack(message_id)
                return

            # Wrong-save guard: a traversal made on the wrong save is
            # meaningless for the race. Ack (stop the mod's replays) but
            # record nothing.
            if not self._igt_plausible(entity, igt):
                logger.warning(
                    "Ignored event_flag on implausible IGT (wrong save?): "
                    "%s flag_id=%d igt_ms=%d recorded=%d message_id=%s",
                    self.log_ref,
                    flag_id,
                    igt,
                    entity.igt_ms,
                    message_id,
                )
                if message_id is not None:
                    await self._send_event_flag_ack(message_id)
                return

            event_map = seed_graph.get("event_map", {})
            finish_event = seed_graph.get("finish_event")
            boss_node = self._boss_flags(seed_graph).get(flag_id)
            goods_key = self._race_item_use_flags(seed_graph).get(flag_id)

            if goods_key is not None:
                # Race item use flag (a goods'; the held item says what the use
                # does): never a zone_history entry. The hook resolves the use
                # after the session and the ACK follows it, so a use the server
                # never committed (a restart, a failed resolution) is replayed.
                # The hook ignores a runner holding no item of that goods: the
                # replay of a resolved use (ACK lost) or a stray copy is harmless.
                logger.info(
                    "event_flag: flag_id=%d item_use goods=%s igt_ms=%d message_id=%s %s",
                    flag_id,
                    goods_key,
                    igt,
                    message_id,
                    self.log_ref,
                )
                used_goods = goods_key
            elif boss_node is not None:
                # Boss defeat flag: stamp the kill on the node's latest visit.
                # Always acked, a re-report or a kill with no visit changes
                # nothing. Neither does a kill at IGT 0 (missing or unreadable
                # clock): no boss dies at 0, and the first kill is kept for good.
                kill_history = (
                    record_boss_kill(entity.zone_history, boss_node, igt) if igt > 0 else None
                )
                if kill_history is not None:
                    self._on_igt_change(entity, igt)
                    entity.zone_history = kill_history
                    self._on_boss_kill_recorded(entity, boss_node, igt)
                    await db.commit()
                logger.info(
                    "event_flag: flag_id=%d boss_kill node_id=%s igt_ms=%d "
                    "recorded=%s message_id=%s %s",
                    flag_id,
                    boss_node,
                    igt,
                    kill_history is not None,
                    message_id,
                    self.log_ref,
                )
                if message_id is not None:
                    await self._send_event_flag_ack(message_id)
                is_boss_flag = True
                killed_node = boss_node if kill_history is not None else None
            # Check finish event first
            elif flag_id == finish_event:
                logger.info(
                    "event_flag: flag_id=%d finished=true igt_ms=%d message_id=%s %s",
                    flag_id,
                    igt,
                    message_id,
                    self.log_ref,
                )

                self._on_igt_change(entity, igt)
                final_node = final_boss_node(seed_graph)
                if final_node is not None:
                    final_history = record_boss_kill(
                        entity.zone_history or [], final_node, entity.igt_ms
                    )
                    if final_history is not None:
                        entity.zone_history = final_history
                await db.commit()
                if message_id is not None:
                    await self._send_event_flag_ack(message_id)
                is_finish = True
                # Exit DB session before calling _handle_finish_event
                # to avoid nested sessions (deadlocks SQLite in tests)
            else:
                # Resolve flag_id to node_id
                node_id = event_map.get(str(flag_id))
                if node_id is None:
                    logger.warning("Unknown event flag %d from %s", flag_id, self.log_ref)
                    if message_id is not None:
                        await self._send_event_flag_ack(message_id)
                    return

                old_history = entity.zone_history or []

                # message_id dedup
                if message_id is not None and any(
                    entry.get("type", "fog") == "fog" and entry.get("message_id") == message_id
                    for entry in old_history
                ):
                    await self._send_event_flag_ack(message_id)
                    return

                # Shared entrance dedup: must ack so the mod drops the message from its
                # in-flight set. Without the ack, replay_in_flight_event_flags on
                # reconnect would re-send the same flag later, and the shared-entrance
                # check compares to history[-1] rather than the time-proximate entry,
                # so the replay would be accepted as a fresh visit with the original
                # (now-stale) igt_ms. See also is_shared_entrance_duplicate.
                if self._is_shared_entrance_duplicate(old_history, node_id, igt):
                    if message_id is not None:
                        await self._send_event_flag_ack(message_id)
                    return

                if len(old_history) >= MAX_ZONE_HISTORY:
                    logger.warning("zone_history cap reached for %s", self.log_ref)
                    if message_id is not None:
                        await self._send_event_flag_ack(message_id)
                    return

                jump = detect_layer_jump(seed_graph, old_history, node_id)
                if jump is not None:
                    last_nid, last_layer, new_layer, bridges = jump
                    logger.warning(
                        "zone_history layer jump: %s(L%d) -> %s(L%d) "
                        "missing_bridge=%s %s igt=%d message_id=%s",
                        last_nid,
                        last_layer,
                        node_id,
                        new_layer,
                        ",".join(bridges) if bridges else "none",
                        self.log_ref,
                        igt,
                        message_id,
                    )

                is_first_visit = not any(entry.get("node_id") == node_id for entry in old_history)
                # Captured before the append below so subclasses can detect
                # any threshold crossing (e.g. ``prev == 1`` for the daily
                # streak's qualification rule). None means no append happened
                # this frame.
                prev_zone_history_len = len(old_history)

                self._on_igt_change(entity, igt)
                entity.current_zone = node_id
                new_entry: dict[str, Any] = {"node_id": node_id, "igt_ms": igt, "type": "fog"}
                if message_id is not None:
                    new_entry["message_id"] = message_id
                entity.zone_history = [*old_history, new_entry]

                logger.info(
                    "event_flag: flag_id=%d node_id=%s igt_ms=%d first_visit=%s message_id=%s %s",
                    flag_id,
                    node_id,
                    igt,
                    is_first_visit,
                    message_id,
                    self.log_ref,
                )

                self._on_fog_gate(entity, flag_id, node_id, seed_graph)
                self._on_zone_entered(entity, node_id, seed_graph, igt)

                await db.commit()
                if message_id is not None:
                    await self._send_event_flag_ack(message_id)

        # Session closed. Safe to open new sessions or broadcast.

        if is_finish:
            await self._handle_finish_event(entity, igt, message_id)
            return

        if is_boss_flag:
            if killed_node is not None:
                await self._broadcast_after_boss_kill(entity)
                await self._on_boss_killed(entity, killed_node, igt)
            return

        if used_goods is not None:
            resolved = await self._on_item_used(entity, used_goods, igt)
            if resolved and message_id is not None:
                await self._send_event_flag_ack(message_id)
            return

        await self._broadcast_after_event_flag(
            entity,
            node_id,
            seed_graph,
            is_first_visit=is_first_visit,
            prev_zone_history_len=prev_zone_history_len,
        )

        if node_id and seed_graph:
            await self._send_zone_update(
                node_id,
                seed_graph,
                entity.zone_history,
                is_first_visit=is_first_visit,
            )

    @sentry_breadcrumb
    async def _handle_zone_query(self, msg: dict[str, Any]) -> None:
        """Handle zone_query from mod (loading screen exit overlay update)."""
        zq = parse_zone_query_input(msg)
        if zq is None:
            return

        message_id = zq.message_id
        is_first_visit = False
        prev_zone_history_len: int | None = None
        node_id: str | None = None
        graph_json: dict[str, Any] | None = None

        async with self._progress_session() as db:
            entity = await self._load_entity(db)
            if entity is None:
                if message_id is not None:
                    await self._send_zone_query_ack(message_id)
                return

            if not await self._validate_for_zone_query(entity, message_id):
                return

            # Guard: same as _handle_event_flag, require zone_history initialization
            if not entity.zone_history:
                if message_id is not None:
                    await self._send_zone_query_ack(message_id)
                return

            graph_json = self._get_graph_json(entity)
            if not graph_json:
                if message_id is not None:
                    await self._send_zone_query_ack(message_id)
                return

            # Wrong-save guard (igt_ms is optional on zone_query: no IGT,
            # no judgment).
            if zq.igt_ms is not None and not self._igt_plausible(entity, zq.igt_ms):
                logger.warning(
                    "Ignored zone_query on implausible IGT (wrong save?): "
                    "%s igt_ms=%d message_id=%s",
                    self.log_ref,
                    zq.igt_ms,
                    message_id,
                )
                if message_id is not None:
                    await self._send_zone_query_ack(message_id)
                return

            if (
                zq.quit_out
                and entity.current_zone
                and entity.current_zone in graph_json.get("nodes", {})
            ):
                # Quit-out reload: the player reloads exactly where they were,
                # so the zone cannot have changed. Skip the heuristics.
                # `current_zone` must still exist in the (possibly rerolled)
                # graph; otherwise fall through to the resolver, which trusts
                # the reported position for a quit-out (trust_position below).
                node_id = entity.current_zone
                logger.info(
                    "zone_query: quit-out detected, resuming node_id=%s igt_ms=%s message_id=%s %s",
                    node_id,
                    zq.igt_ms,
                    message_id,
                    self.log_ref,
                )
            else:
                result = resolve_zone_query(
                    graph_json,
                    get_graces_mapping(),
                    grace_entity_id=zq.grace_entity_id,
                    map_id=zq.map_id,
                    position=zq.position,
                    play_region_id=zq.play_region_id,
                    zone_history=entity.zone_history,
                    trust_position=zq.quit_out,
                )
                node_id = result.node_id
                if node_id is None:
                    logger.info(
                        "zone_query: unresolved grace=%s map_id=%s igt_ms=%s message_id=%s %s",
                        zq.grace_entity_id,
                        zq.map_id,
                        zq.igt_ms,
                        message_id,
                        self.log_ref,
                    )
                    if message_id is not None:
                        await self._send_zone_query_ack(message_id)
                    return

                logger.info(
                    "zone_query: node_id=%s strategy=%s candidates=%s grace=%s map_id=%s "
                    "igt_ms=%s message_id=%s %s",
                    node_id,
                    result.strategy,
                    ",".join(result.candidates) if result.candidates else "-",
                    zq.grace_entity_id,
                    zq.map_id,
                    zq.igt_ms,
                    message_id,
                    self.log_ref,
                )

                # Fast travel (Strategy 1 grace lookup) bypasses the history
                # filter, so it can resolve to a node that has never been
                # traversed via fog. That is normally impossible in fog rando
                # (unreachable graces are not in the menu) and points at a
                # grace mapping bug or an unexpected warp, so warn for
                # observability. parse_zone_query_input has already replaced
                # a 0 grace_entity_id with None.
                if zq.grace_entity_id is not None and not any(
                    entry.get("node_id") == node_id for entry in entity.zone_history or []
                ):
                    logger.warning(
                        "zone_query resolved to unvisited node via grace: "
                        "node=%s grace_entity_id=%s %s message_id=%s",
                        node_id,
                        zq.grace_entity_id,
                        self.log_ref,
                        message_id,
                    )

            # Record backtrack entry when the player moved to a different node
            # (death/teleport/quit-out, no event flag fired)
            if node_id != entity.current_zone:
                logger.info(
                    "zone_query backtrack: %s -> %s message_id=%s %s",
                    entity.current_zone,
                    node_id,
                    message_id,
                    self.log_ref,
                )
                igt = zq.igt_ms if zq.igt_ms is not None else entity.igt_ms
                old_history = entity.zone_history or []

                if message_id is not None and any(
                    entry.get("type") == "backtrack" and entry.get("message_id") == message_id
                    for entry in old_history
                ):
                    pass  # Dedup: already persisted, skip to zone_update
                elif len(old_history) >= MAX_ZONE_HISTORY:
                    logger.warning("zone_history cap reached for %s", self.log_ref)
                else:
                    is_first_visit = not any(
                        entry.get("node_id") == node_id for entry in old_history
                    )
                    # Captured before the append below, same shape as the
                    # event_flag path. The rare case ``prev == 1`` (a death
                    # or quit-out before crossing the first fog) is the
                    # transition into the daily streak's qualified state.
                    prev_zone_history_len = len(old_history)
                    self._on_igt_change(entity, igt)
                    new_entry: dict[str, Any] = {
                        "node_id": node_id,
                        "igt_ms": igt,
                        "type": "backtrack",
                    }
                    if message_id is not None:
                        new_entry["message_id"] = message_id
                    entity.zone_history = [
                        *old_history,
                        new_entry,
                    ]

                self._on_zone_entered(entity, node_id, graph_json, igt)

            entity.current_zone = node_id
            await db.commit()

        # Unicast zone_update to originating mod
        if node_id and graph_json:
            await self._send_zone_update(
                node_id,
                graph_json,
                entity.zone_history,
                is_first_visit=is_first_visit,
                message_id=message_id,
            )

        await self._broadcast_after_zone_query(
            entity,
            is_first_visit=is_first_visit,
            prev_zone_history_len=prev_zone_history_len,
        )

    # ------------------------------------------------------------------
    # Abstract methods (must be implemented by subclasses)
    # ------------------------------------------------------------------
    @abstractmethod
    async def _authenticate(self, mod_token: str) -> bool: ...

    @abstractmethod
    async def _on_authenticated(self) -> None: ...

    @abstractmethod
    async def _on_disconnect(self) -> None: ...

    @abstractmethod
    async def _load_entity(self, db: AsyncSession) -> T | None: ...

    @abstractmethod
    async def _load_entity_for_status_update(self, db: AsyncSession) -> T | None: ...

    @abstractmethod
    def _get_graph_json(self, entity: T) -> dict[str, Any] | None: ...

    @abstractmethod
    async def _validate_for_status_update(self, entity: T) -> bool: ...

    @abstractmethod
    async def _validate_for_event_flag(self, entity: T, message_id: int | None) -> bool: ...

    @abstractmethod
    async def _validate_for_zone_query(self, entity: T, message_id: int | None) -> bool: ...

    @abstractmethod
    async def _handle_finish_event(
        self,
        entity: T,
        igt: int,
        message_id: int | None,
    ) -> None: ...

    @abstractmethod
    async def _broadcast_after_status_update(
        self,
        entity: T,
        *,
        became_active: bool,
        death_delta: int,
        history_changed: bool,
        weapons: list[int] | None,
    ) -> None: ...

    @abstractmethod
    async def _broadcast_after_event_flag(
        self,
        entity: T,
        node_id: str | None,
        seed_graph: dict[str, Any] | None,
        *,
        is_first_visit: bool,
        prev_zone_history_len: int | None,
    ) -> None: ...

    @abstractmethod
    async def _broadcast_after_boss_kill(self, entity: T) -> None: ...

    @abstractmethod
    async def _broadcast_after_zone_query(
        self,
        entity: T,
        *,
        is_first_visit: bool,
        prev_zone_history_len: int | None,
    ) -> None: ...

    # ------------------------------------------------------------------
    # Virtual methods (with defaults, overridable by subclasses)
    # ------------------------------------------------------------------
    async def _load_entity_for_event_flag(self, db: AsyncSession, flag_id: int) -> T | None:
        """Load the entity for an event_flag. Override to pick a lighter load
        for flags whose handling needs less (race: boss kills, item uses)."""
        return await self._load_entity(db)

    def _boss_flags(self, graph_json: dict[str, Any]) -> dict[int, str]:
        """``extract_boss_flags`` of ``graph_json``, rebuilt only when the
        graph object changes (the reference is held, so identity is safe)."""
        if graph_json is not self._boss_flags_graph:
            self._boss_flags_map = extract_boss_flags(graph_json)
            self._boss_flags_graph = graph_json
        return self._boss_flags_map

    def _race_item_use_flags(self, graph_json: dict[str, Any]) -> dict[int, str]:
        """Use flag to goods key of the seed's race item catalog (empty without
        the plugin), rebuilt only when the graph object changes."""
        if graph_json is not self._item_use_flags_graph:
            self._item_use_flags_map = use_flag_map(extract_race_item_catalog(graph_json))
            self._item_use_flags_graph = graph_json
        return self._item_use_flags_map

    def _on_igt_change(self, entity: T, igt_ms: int) -> None:
        """Update entity IGT, non-decreasing: after a backup restore the
        player replays the lost segment with a lower live IGT and the
        recorded value holds (no time refund). Override to also track
        last_igt_change_at (race)."""
        entity.igt_ms = max(entity.igt_ms, igt_ms)

    def _is_shared_entrance_duplicate(
        self, history: list[dict[str, Any]], node_id: str, igt: int
    ) -> bool:
        """Whether a fog flag repeats the arrival the history's last entry
        records (``is_shared_entrance_duplicate``): acknowledged, then dropped
        with no entry and no zone_update. Override when another arrival may
        land in that window (relay)."""
        return is_shared_entrance_duplicate(history, node_id, igt)

    def _on_fog_gate(
        self, entity: T, flag_id: int, node_id: str, graph_json: dict[str, Any]
    ) -> None:
        """Hook called when a fog gate's ``flag_id`` appends ``node_id`` to the
        history, inside the session, before ``_on_zone_entered``: the new entry
        is the last one and the entity still has the layer the gate left.
        Override to track the gate itself (relay)."""

    def _on_boss_kill_recorded(self, entity: T, node_id: str, igt_ms: int) -> None:
        """Hook called when a new boss kill is stamped on ``node_id``'s visit,
        inside the session, before the commit that records it: what it changes
        commits with the kill (a replay of the flag is a duplicate and never
        comes back here). Override to count the kill (relay)."""

    def _on_zone_entered(
        self, entity: T, node_id: str, graph_json: dict[str, Any], igt: int
    ) -> None:
        """Hook called when a zone is entered. Override for layer tracking (race)."""

    def _on_first_init(self, entity: T, start_node: str) -> None:
        """Hook called on first zone initialization. Override for READY->PLAYING (race)."""

    def _record_debug_flags(self, entity: T, reported: Any, igt_ms: int) -> list[str]:
        """Store the game debug flags reported with a status_update and
        return the names seen for the first time. Override to record them
        (race, ranked solo session); practice sessions ignore them."""
        return []

    async def _on_debug_flags_recorded(self, entity: T, added: list[str]) -> None:
        """Called after the commit when ``_record_debug_flags`` stored new
        flags. Override to alert (race)."""

    async def _on_boss_killed(self, entity: T, node_id: str, igt_ms: int) -> None:
        """Called once per new boss kill, after the commit and the broadcast,
        outside the DB session. Override for features that react to a kill; a
        re-report or a replay never calls it, so what must not be lost belongs
        in ``_on_boss_kill_recorded`` instead. ``entity`` comes from
        ``_load_entity_for_event_flag``, a light load on races (no field, seed
        or casters): load anything else in a session of your own."""

    async def _on_item_used(self, entity: T, goods_key: str, igt_ms: int) -> bool:
        """Called for each race item use flag, with the key of the goods it
        belongs to, outside the DB session and before the ACK, which is sent
        once it returns True: commit the use before returning. False (the
        resolution failed) leaves the flag unacked, so the mod replays it. A
        replay calls it again, so an override acts only on an item the runner
        holds as that goods. ``entity`` is the same light load as for
        ``_on_boss_killed``. Override to resolve the use (race)."""
        return True

    def _wall_reference(self, entity: T) -> datetime | None:
        """Wall-clock timestamp of the last accepted IGT report, for the
        forward-plausibility check. None disables the check: practice
        sessions have no leaderboard to protect. Override to return it (race,
        ranked solo session)."""
        return None

    def _igt_plausible(self, entity: T, igt_ms: int) -> bool:
        return is_igt_plausible(
            entity.igt_ms, self._wall_reference(entity), igt_ms, datetime.now(UTC)
        )


# ---------------------------------------------------------------------------
# BaseSpectatorHandler
# ---------------------------------------------------------------------------
class BaseSpectatorHandler(BaseHandler):
    """Shared spectator lifecycle: optional auth, initial state."""

    async def _initialize(self) -> bool:
        self.locale = self.websocket.query_params.get("locale", "en")
        if not await self._auth_and_setup():
            return False
        await self._register()
        return True

    async def _cleanup(self) -> None:
        await self._unregister()

    # _message_loop, _handle_message, _message_handlers inherited from BaseHandler.
    # Subclasses add entries to _message_handlers in __init__.

    @abstractmethod
    async def _auth_and_setup(self) -> bool: ...

    @abstractmethod
    async def _register(self) -> None: ...

    @abstractmethod
    async def _unregister(self) -> None: ...
