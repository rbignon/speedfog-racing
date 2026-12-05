"""WebSocket message schemas."""

import uuid
from collections.abc import Mapping
from datetime import UTC, date, datetime
from enum import StrEnum
from typing import TYPE_CHECKING, Annotated, Any, Literal

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession

    from speedfog_racing.models import ChatChannel

from pydantic import BaseModel, Field, SerializerFunctionWrapHandler, model_serializer

from speedfog_racing.config import settings
from speedfog_racing.models import RunMode, compute_late_join_deadlines
from speedfog_racing.rewards.catalog import DEFAULT_PHANTOM_SKIN_ID, RANDOM_PHANTOM_SKIN_ID
from speedfog_racing.rewards.service import RewardsService
from speedfog_racing.services.relay import RELAY_TOKEN_MAX

# Wire-protocol version, independent from release numbers. Bump rules:
# breaking change -> major + 1 (minor resets to 0); backward-compatible
# addition worth signalling -> minor + 1; otherwise unchanged. Keep in sync
# with PROTOCOL_VERSION in mod/src/core/protocol.rs and docs/PROTOCOL.md.
PROTOCOL_VERSION = "1.22"

# Oldest protocol a ranked solo session (Speedrun, Set Seed mode) accepts at
# auth: from 1.9 the mod reads and reports debug flags in a solo session
# that RaceInfo.ranked marks. A protocol fact, not a tunable.
RANKED_SOLO_MIN_PROTOCOL = "1.9"

# Oldest protocol a race with items accepts at auth: from 1.18 the mod applies
# the Lightning (`lightning`: its slow walk and its shrink); from 1.17 it plays
# the Talisman Thief, Junk Weapon and Hunter effects and answers them with an
# `item_report`; from 1.16 it runs an Ink held in a boss arena from the boss's
# kill (`defeat_flag`); from 1.15 it applies the memory effects (Vanish, Unseen
# Foes, Slow-mo, Giant, Camera) and shows an `item_notice`; from 1.14 it times
# the timed effects with the duration they carry and applies them again after a
# load, and holds an Ink until the zone has unused exits (`unused_exits`).
RACE_ITEMS_MIN_PROTOCOL = "1.18"

# auth_error for a mod too old for a race with items. The race's pack carries
# the current mod, so downloading it again is the fix.
RACE_ITEMS_OLD_MOD_MESSAGE = (
    "This race has items and needs a newer mod. "
    "Download the race's pack again: it carries the current mod."
)

# Oldest protocol a relay race accepts at auth: from 1.19 the mod speaks the
# relay messages (`relay_*`) and reads `auth_ok.relay`.
RELAY_MIN_PROTOCOL = "1.19"

# auth_error for a mod too old for a relay race. The race's pack carries the
# current mod, so downloading it again is the fix.
RELAY_OLD_MOD_MESSAGE = (
    "This relay race needs a newer mod. Download the race's pack again: it carries the current mod."
)

# --- Client -> Server Messages (Mod) ---


class AuthMessage(BaseModel):
    """Mod authentication message."""

    type: Literal["auth"] = "auth"
    mod_token: str
    # Wire-protocol version spoken by the mod ("major.minor"). Absent on
    # pre-versioning builds, which speak protocol 1.0 by definition.
    protocol_version: str | None = None
    # Mod release version, for logs and admin display only, never decisions.
    mod_version: str | None = None


class ReadyMessage(BaseModel):
    """Player ready signal."""

    type: Literal["ready"] = "ready"


class StatusUpdateMessage(BaseModel):
    """Periodic status update from mod."""

    type: Literal["status_update"] = "status_update"
    igt_ms: int
    death_count: int
    # [left_hand, right_hand] raw runtime weapon IDs (EquipParamWeapon row + upgrade).
    # None per slot means empty hand, two-handed mask on the inactive side, or loading
    # screen. Field-level None means an older mod build that doesn't report weapons.
    weapons: tuple[int | None, int | None] | None = None
    # Wire names of the game debug flags the mod saw since the race start
    # (cheat detection, see services/debug_flags.py). Omitted when empty and
    # by pre-1.5 mods.
    debug_flags: list[str] | None = None
    # Relay races, the holder: how many of its RelayInfo.music_watch_flags the
    # mod reads raised, counted from the first (0 to 2). Omitted when 0 and by
    # pre-1.20 mods. The relay handler reads it from the raw message, so a
    # malformed value counts as 0 and never drops the update.
    boss_phase: int | None = None


class EventFlagMessage(BaseModel):
    """Event flag trigger from mod (replaces zone_entered)."""

    type: Literal["event_flag"] = "event_flag"
    flag_id: int
    igt_ms: int
    message_id: int | None = None


class PongMessage(BaseModel):
    """Heartbeat response from mod."""

    type: Literal["pong"] = "pong"


class SpawnItem(BaseModel):
    """Item to be spawned at runtime by the mod (e.g., Gem/Ash of War)."""

    id: int
    qty: int = 1


class PhantomSkinDirective(BaseModel):
    """Directives the mod should apply when the user equips a given skin name.

    Forward-compatible: unknown keys are ignored by the mod, missing keys are no-ops.
    V1 ships only `speffects`.
    """

    speffects: list[int] = Field(default_factory=list)


def extract_phantom_skins(
    graph_json: dict[str, Any],
) -> dict[str, PhantomSkinDirective]:
    """Extract the per-seed phantom_skins map from graph.json.

    Older seeds without the field return an empty dict; the mod treats that as
    "feature off for this seed" and silently no-ops on any push.
    """
    raw = graph_json.get("phantom_skins") or {}
    out: dict[str, PhantomSkinDirective] = {}
    for name, entry in raw.items():
        if not isinstance(entry, dict):
            continue
        speffects = entry.get("speffects") or []
        if not isinstance(speffects, list):
            continue
        out[name] = PhantomSkinDirective(
            speffects=[int(x) for x in speffects if isinstance(x, int)],
        )
    return out


def extract_spawn_items(graph_json: dict[str, Any]) -> list[SpawnItem]:
    """Extract type-4 (Gem/Ash of War) items from care_package for mod runtime spawning."""
    care_pkg = graph_json.get("care_package", [])
    return [
        SpawnItem(id=item["id"], qty=1)
        for item in care_pkg
        if item.get("type") == 4 and item.get("id", 0) != 0
    ]


# --- Server -> Client Messages ---


class NameTemplatePayload(BaseModel):
    """Mod-side render payload for a name template (color/gradient only).

    Background CSS is web-only and is not transmitted over WebSocket.
    """

    color: str | None = None
    gradient: list[str] | None = None


class RelayMember(BaseModel):
    """One member of a relay team, as the unfolded team row lists them."""

    participant_id: str
    name: str
    zones: int
    # Any ParticipantStatus value (registered in setup, finished or
    # disqualified at the end).
    status: str
    online: bool
    # The member's last relay_ready (false when offline).
    ready: bool
    validated: bool
    # The member's own Twitch live state (the team row's badge follows the holder).
    is_live: bool = False
    stream_url: str | None = None


# The wire range of a CharacterState integer: what the mod's integer types hold,
# so a stored state always deserializes there (a team replays it at every
# take). Event flags fit an i32.
CharacterStateInt = Annotated[int, Field(ge=0, le=2**31 - 1)]


class CharacterState(BaseModel):
    """What a relay handoff carries: the lit graces, nothing of the character
    (each runner keeps their own). A state stored or sent with other fields
    reads as its graces, the rest is ignored."""

    # Event flags of the lit graces.
    grace_flags: list[CharacterStateInt] = Field(default_factory=list, max_length=1000)


# What the mod's ``RelayFlags`` reads each key into (a u32): one outside it
# would fail the parse of the whole ``auth_ok``.
RelayFlagInt = Annotated[int, Field(strict=True, ge=0, le=2**32 - 1)]


class RelayFlags(BaseModel):
    """The integer keys of the seed's relay block but ``warp_flag_count``."""

    lock_flag: RelayFlagInt
    chapel_warp_flag: RelayFlagInt
    travel_lock_flag: RelayFlagInt
    roundtable_warp_flag: RelayFlagInt
    warp_flag_base: RelayFlagInt
    zone_flag_base: RelayFlagInt
    token_flag_base: RelayFlagInt
    token_bits: RelayFlagInt


class RelayInfo(BaseModel):
    """What a mod is told about its relay team and its own role."""

    team_id: str
    team_name: str
    # The team's ParticipantStatus: finished, abandoned or disqualified tells
    # the mod its race is over, so it lowers its lock.
    team_status: str
    cap: int
    # Null when the team has no holder.
    holder_id: str | None
    holder_online: bool
    # Display name of the zone a taker would restart, null when unknown.
    zone_name: str | None
    # Protocol 1.21: the boss(es) of that zone when it is a boss node, named as
    # the overlay's exits name one; null for any other zone.
    zone_boss: str | None = None
    # Null while the holder is online; otherwise seconds before the baton can
    # be taken, 0 when it is free.
    baton_free_in_s: int | None
    # "holder" only for the team's holder while the baton is not free.
    role: Literal["holder", "waiting"]
    # True for a holder at or over their cap.
    gates_locked: bool
    members: list[RelayMember]
    flags: RelayFlags
    # The receiving member's own save token, null until their save is
    # validated (teammates never read it), and whether their mod confirmed it
    # wrote that token into the save (relay_bound).
    token: int | None = None
    bound: bool = False
    # Boss music (protocol 1.20), while the team's holder fights a boss the
    # seed has music for: to a member who waits and is still in the race, the
    # flags its mod keeps raised (the theme's flag, then the heat flags of the
    # fight's phase); to the holder, the boss's heat-up flags its mod reads to
    # report that phase. Both empty otherwise.
    music_flags: list[int] = Field(default_factory=list)
    music_watch_flags: list[int] = Field(default_factory=list)


class ParticipantInfo(BaseModel):
    """Participant info for leaderboard."""

    id: str
    twitch_username: str
    twitch_display_name: str | None
    status: str
    current_zone: str | None
    current_layer: int
    current_layer_tier: int | None = None
    igt_ms: int
    death_count: int
    color_index: int = 0
    mod_connected: bool = False
    zone_history: list[dict[str, object]] | None = None
    gap_ms: int | None = None
    layer_entry_igt: int | None = None
    # First-arrival IGT per layer reached (the finish recorded as layer
    # total_layers): the splits the mod and the cast duel scene measure gaps
    # between two runners against.
    layer_entry_igts: dict[int, int] | None = None
    is_live: bool = False
    stream_url: str | None = None
    equipped_badge_id: str | None = None
    equipped_name_template_id: str | None = None
    name_template: NameTemplatePayload | None = None
    # Per-rank race points (``event_service.leaderboard_points``): a FINISHED
    # daily's field, or an event qualifier's settled runs while it is open
    # too; null otherwise. Carried by race_state only.
    daily_points: int | None = None
    # The filtered combo observed in the runner's hands this tick, raw runtime
    # ids in mod-reported order ([x] when only one hand holds a tracked
    # weapon). Rides the player_update that follows a status_update which saw
    # one: None means "no new observation" (loading screen, every other
    # message), never "unarmed", so clients keep the last combo they know.
    weapons: list[int] | None = None
    # Relay races: the row is a team. Null on every other race.
    relay_holder: str | None = None
    relay_holder_id: str | None = None
    relay_cap: int | None = None
    relay_members: list[RelayMember] | None = None


class RaceInfo(BaseModel):
    """Race info for WebSocket.

    Carries every race-level field that can be displayed by a connected client
    so the same payload feeds both initial state (auth_ok / race_state) and
    live updates (race_info_update emitted on PATCH /races).
    """

    id: str
    name: str
    status: str
    is_public: bool = True
    open_registration: bool = False
    max_participants: int | None = None
    scheduled_at: str | None = None
    started_at: str | None = None
    seeds_released_at: str | None = None
    late_join_window_minutes: int | None = None
    race_duration_minutes: int | None = None
    registration_closes_at: str | None = None
    race_ends_at: str | None = None
    # In-game time (ms) a run must finish by: past it the server eliminates a
    # playing runner, and the mod counts the local IGT down to it. None: no cutoff.
    igt_cutoff_ms: int | None = None
    private_dag: bool = False
    deathless: bool = False
    race_items: bool = False
    # Relay race: the team size (null on a solo race) and whether runners may
    # start a team of their own. Both live-editable, so they ride race_info_update.
    relay_team_size: int | None = None
    relay_runners_create_teams: bool = True
    # Speedrun or Set Seed run. A solo session reads debug flags only when ranked
    # (races always do).
    ranked: bool = False
    countdown_seconds: int = 0
    # Current seed FK, so a connected mod can detect that its loaded seed pack
    # went stale after a reroll (it compares this against its config seed_id).
    seed_id: str | None = None
    # IGT penalty (ms) the mod applies per detected quit-out; 0 disables.
    quit_out_penalty_ms: int = 2000
    # Web-only: organizer race rules shown in the download popup / race page.
    # The mod ignores this field (no deny_unknown_fields), so it is safe for
    # older mod builds.
    custom_rules: str | None = None
    # Opaque id of the run's current attempt: changes when a race is reset and
    # run again, or a Set Seed solo run is reset. The mod saves it with the
    # event flags the server has not acknowledged, and a relaunch drops those
    # of another attempt. In RaceInfo, not auth_ok: a mod that authed in setup
    # gets the race's from the race_info_update pushed at the start.
    attempt_id: str | None = None


def build_race_info(race: Any, *, countdown_seconds: int = 0) -> "RaceInfo":
    """Build a RaceInfo from a Race ORM model.

    Centralized so the auth_ok handshake, the race_state broadcast, and the
    race_info_update broadcast all serialize the same set of fields. The two
    absolute deadlines are computed from ``started_at + duration`` so clients
    never duplicate the math.
    """
    registration_closes_at, race_ends_at = compute_late_join_deadlines(race)
    return RaceInfo(
        id=str(race.id),
        name=race.name,
        status=race.status.value,
        is_public=race.is_public,
        open_registration=race.open_registration,
        max_participants=race.max_participants,
        scheduled_at=race.scheduled_at.isoformat() if race.scheduled_at else None,
        started_at=race.started_at.isoformat() if race.started_at else None,
        seeds_released_at=(race.seeds_released_at.isoformat() if race.seeds_released_at else None),
        late_join_window_minutes=race.late_join_window_minutes,
        race_duration_minutes=race.race_duration_minutes,
        registration_closes_at=(
            registration_closes_at.isoformat() if registration_closes_at else None
        ),
        race_ends_at=race_ends_at.isoformat() if race_ends_at else None,
        igt_cutoff_ms=race.igt_cutoff_ms,
        private_dag=race.private_dag,
        deathless=race.deathless,
        race_items=race.race_items,
        relay_team_size=race.relay_team_size,
        relay_runners_create_teams=race.relay_runners_create_teams,
        ranked=race.mode != RunMode.NORMAL,
        countdown_seconds=countdown_seconds,
        seed_id=str(race.seed_id) if race.seed_id else None,
        quit_out_penalty_ms=settings.quit_out_penalty_ms,
        custom_rules=race.custom_rules,
        # A reset clears started_at and the next start sets a new one; a seed
        # reroll (a daily's, after its start) is a new attempt too.
        attempt_id=f"{race.started_at.isoformat()}/{race.seed_id}" if race.started_at else None,
    )


class RaceItemGoodsWire(BaseModel):
    """What the mod needs of one catalog goods: its id, its flags and its default icon id."""

    goods_id: int
    use_flag: int | None = None
    remove_flag: int
    icon_id: int


class RaceItemWire(BaseModel):
    """What the mod needs of one catalog item: its name and icon (the held
    row), the icon id written into its goods' row, and that goods' key."""

    name: str
    icon: str
    icon_id: int
    goods: str


class RaceItemCatalogWire(BaseModel):
    """A seed's race item catalog as the mod reads it: goods and items by key."""

    goods: dict[str, RaceItemGoodsWire] = Field(default_factory=dict)
    items: dict[str, RaceItemWire] = Field(default_factory=dict)

    @model_serializer(mode="wrap")
    def _drop_empty(self, handler: SerializerFunctionWrapHandler) -> dict[str, Any]:
        """An empty catalog dumps as ``{}``: a mod below 1.13 reads the field
        as a map of items, which ``{}`` satisfies and ``{"goods": {}}`` breaks."""
        data: dict[str, Any] = handler(self)
        if not self.goods and not self.items:
            return {}
        return data


class SeedInfo(BaseModel):
    """Seed info for WebSocket."""

    seed_id: str | None = None
    total_layers: int
    graph_json: dict[str, object] | None = None  # Full graph for client-side progressive reveal
    total_nodes: int | None = None
    total_paths: int | None = None
    event_ids: list[int] = Field(default_factory=list)
    finish_event: int | None = None
    spawn_items: list[SpawnItem] = Field(default_factory=list)
    death_flags: dict[str, list[int]] = Field(default_factory=dict)
    items_spawned_flag: int | None = None
    phantom_skins: dict[str, PhantomSkinDirective] = Field(default_factory=dict)
    # LiveSplit: layer of every fog flag, the seed's identity and its category key.
    flag_layers: dict[str, int] = Field(default_factory=dict)
    seed_number: str | None = None
    category: str | None = None
    # Defeat flag of every boss node but the final boss (mods only).
    boss_flags: list[int] = Field(default_factory=list)
    # Race items: goods and items by key (mods only); ``{}`` unless the race has items on.
    race_item_catalog: RaceItemCatalogWire = Field(default_factory=RaceItemCatalogWire)


async def resolve_phantom_skin_for_auth_ok(
    db: "AsyncSession",
    equipped: str | None,
    *,
    user_id: uuid.UUID,
    seed_catalog: Mapping[str, PhantomSkinDirective],
    draw_key: str,
) -> str | None:
    """Map a stored equip value to the skin name the mod receives.

    ``None`` and the literal ``none`` resolve to ``None``, so the mod applies
    nothing. The ``random`` choice expands to one of the user's own skins,
    drawn once per run from ``draw_key`` (the participant or training-session
    id): the draw must not move while a mod connection lives, see
    ``RewardsService.draw_random_phantom_skin``. Anything else is a real skin
    and passes through.
    """
    if equipped is None or equipped == DEFAULT_PHANTOM_SKIN_ID:
        return None
    if equipped != RANDOM_PHANTOM_SKIN_ID:
        return equipped
    return await RewardsService(db).draw_random_phantom_skin(
        user_id,
        {name: directive.speffects for name, directive in seed_catalog.items()},
        draw_key,
    )


class AuthOkMessage(BaseModel):
    """Successful authentication response."""

    type: Literal["auth_ok"] = "auth_ok"
    participant_id: str
    race: RaceInfo
    seed: SeedInfo
    participants: list[ParticipantInfo]
    phantom_skin: str | None = None
    # Race items: the item the runner holds, confirmed or not, so a restarted
    # mod restores its goods' icon and the held row (null without items).
    held_item: str | None = None
    # Relay races: the runner's team and role (null on any other race).
    relay: RelayInfo | None = None


class AuthErrorMessage(BaseModel):
    """Authentication error response."""

    type: Literal["auth_error"] = "auth_error"
    message: str


class ErrorCode(StrEnum):
    """Machine-readable condition codes carried on ``error`` messages."""

    WRONG_SAVE = "wrong_save"
    FRESH_SAVE_REQUIRED = "fresh_save_required"
    RACE_NOT_RUNNING = "race_not_running"
    COUNTDOWN = "countdown"
    SESSION_INACTIVE = "session_inactive"


# Canonical message per coded condition. The mod renders this text verbatim,
# classified by the code, so the pairing is a wire contract: change it here,
# nowhere else (see docs/PROTOCOL.md).
CONDITION_MESSAGES: dict[ErrorCode, str] = {
    ErrorCode.WRONG_SAVE: "Wrong save loaded, please reload your race save",
    ErrorCode.FRESH_SAVE_REQUIRED: "Please start a New Game",
    ErrorCode.RACE_NOT_RUNNING: "Race not running",
    ErrorCode.COUNTDOWN: "Race countdown in progress",
    ErrorCode.SESSION_INACTIVE: "Solo session not active",
}


class ErrorMessage(BaseModel):
    """Generic error sent during the message loop (not auth phase)."""

    type: Literal["error"] = "error"
    message: str
    # Machine-readable condition code (see docs/PROTOCOL.md): lets the mod
    # render blocking/waiting conditions distinctly. None = plain error.
    code: str | None = None


class DeathCountsMessage(BaseModel):
    """Aggregated death counts per zone, broadcast to mods."""

    type: Literal["death_counts"] = "death_counts"
    counts: dict[str, int]  # node_id -> total deaths across all participants


class RaceStartMessage(BaseModel):
    """Race start broadcast."""

    type: Literal["race_start"] = "race_start"
    countdown_seconds: int = 0


class LeaderboardUpdateMessage(BaseModel):
    """Leaderboard update broadcast."""

    type: Literal["leaderboard_update"] = "leaderboard_update"
    participants: list[ParticipantInfo]
    leader_splits: dict[int, int] | None = None


class DailyStreakUpdateMessage(BaseModel):
    """Unicast to a user when their daily streak state changes.

    Sent on Update A (the user just crossed ``len(zone_history) >= 2`` on a
    daily race) and on the explicit-abandon trigger (close-day branch
    applied immediately). Not broadcast to spectators; not sent for
    non-daily races.

    ``freeze_consumed_for`` is set to the ``daily_date`` of the affected
    daily when this message reports a freeze consumption (currently the
    abandon trigger). The frontend uses it to patch
    ``DailyWeekDay.freeze_protected`` for the matching cell so the strip
    flips to "❄️ Freeze" without waiting for a page reload. ``None`` on
    every other case (qualification crossing, future triggers).
    """

    type: Literal["daily_streak_update"] = "daily_streak_update"
    current: int
    best: int
    freeze_count: int
    freeze_consumed_for: date | None = None


class PendingInviteInfo(BaseModel):
    """Public projection of a pending invite shipped over WebSocket.

    The opaque accept token is intentionally absent: it is sensitive (anyone
    holding it can claim the slot) and only the organizer needs it, fetched
    via REST GET /races/:id. The WS payload only carries what every client
    needs to render the "still waiting on" list.
    """

    id: str
    twitch_username: str
    created_at: str


class RaceStateMessage(BaseModel):
    """Initial race state for spectators."""

    type: Literal["race_state"] = "race_state"
    race: RaceInfo
    seed: SeedInfo
    participants: list[ParticipantInfo]
    pending_invites: list[PendingInviteInfo] = Field(default_factory=list)


class RaceInfoUpdateMessage(BaseModel):
    """Live update of race-level info, broadcast to mod and spectator clients.

    Emitted by PATCH /races whenever a RaceInfo field changes, and when a
    playoff race's first finisher sets its deadline, so connected clients keep
    their cached race state in sync without reconnecting.
    """

    type: Literal["race_info_update"] = "race_info_update"
    race: RaceInfo


class PlayerUpdateMessage(BaseModel):
    """Single player update for spectators."""

    type: Literal["player_update"] = "player_update"
    player: ParticipantInfo


class RaceStatusChangeMessage(BaseModel):
    """Race status change broadcast."""

    type: Literal["race_status_change"] = "race_status_change"
    status: str
    started_at: str | None = None
    countdown_seconds: int | None = None


class SpectatorCountMessage(BaseModel):
    """Spectator count update."""

    type: Literal["spectator_count"] = "spectator_count"
    count: int


class ZoneHistoryMessage(BaseModel):
    """Full zone_history snapshot for a single participant.

    Emitted whenever the server's view of a participant's zone_history
    changes: new entry appended (spawn, fog gate, zone_query backtrack)
    or an existing entry's deaths count updated via death attribution.
    The client replaces its locally-held history for this participant
    with the payload. Sending the full list is self-healing: a client
    that missed an earlier message still ends up with the correct state
    on the next emission.
    """

    type: Literal["zone_history"] = "zone_history"
    participant_id: str
    history: list[dict[str, object]]


class DebugFlagsDetectedMessage(BaseModel):
    """A participant's game debug flags (cheat detection), full current map.

    Sent only to the race's organizer and admins when new flags are
    recorded. Clients replace their copy for this participant.
    """

    type: Literal["debug_flags_detected"] = "debug_flags_detected"
    participant_id: str
    debug_flags: dict[str, dict[str, Any]]


class ExitInfo(BaseModel):
    """Exit info for zone_update message.

    ``to_name`` carries the destination zone's display name once the
    destination is discovered (visited, or any destination on a Set Seed
    run), the actual boss name(s), ", "-joined (one per arena phase), when
    it hosts a boss, and ``UNDISCOVERED_EXIT_NAME`` while undiscovered.
    """

    text: str
    to_name: str
    discovered: bool


class ZoneUpdateMessage(BaseModel):
    """Unicast zone update sent to originating mod."""

    type: Literal["zone_update"] = "zone_update"
    node_id: str
    display_name: str
    tier: int | None = None
    original_tier: int | None = None
    layer: int | None = None
    is_first_visit: bool = False
    exits: list[ExitInfo]
    # Exits of the node no edge takes; None on a seed that predates graph 4.13.
    unused_exits: int | None = None
    # The node's boss defeat flag (a boss arena, the final boss aside), else None.
    defeat_flag: int | None = None
    message_id: int | None = None


class EventFlagAckMessage(BaseModel):
    """Acknowledges persistence of an event_flag message."""

    type: Literal["event_flag_ack"] = "event_flag_ack"
    message_id: int


class ItemBanner(BaseModel):
    """Banner the mod draws for an item event; ``icon`` is the catalog icon key."""

    icon: str
    title: str
    line: str
    detail: str


class ItemReminder(BaseModel):
    """Line under the race panel, counting down from the moment the effect applies."""

    text: str
    duration_ms: int


class TalismanRow(BaseModel):
    """One talisman of the seed's table, as the victim's mod reads it."""

    id: int
    flag: int


class ItemEffectPayload(BaseModel):
    """What an item does to its target; the fields used depend on ``kind``."""

    kind: Literal[
        "speffect",
        "damage",
        "ink",
        "equip_load",
        "vanish",
        "unseen_foes",
        "slow_mo",
        "scale",
        "lightning",
        "camera",
        "steal_talisman",
        "talisman",
        "junk_weapon",
        "hunter",
    ]
    speffect_id: int | None = None
    base_pct: int | None = None
    floor_pct: int | None = None
    tail_pct: int | None = None
    duration_ms: int | None = None
    load_pct: int | None = None
    speed_pct: int | None = None
    scale_pct: int | None = None
    variant: Literal["first_person", "inverted", "wide"] | None = None
    talismans: list[TalismanRow] | None = None
    roll: int | None = None
    report_id: int | None = None
    talisman_id: int | None = None
    give_flag: int | None = None
    weapon_id: int | None = None
    chr_id: int | None = None
    npc_param_id: int | None = None
    think_id: int | None = None

    @model_serializer(mode="wrap")
    def _drop_none(self, handler: SerializerFunctionWrapHandler) -> dict[str, Any]:
        """The wire shape of each kind carries only its own fields."""
        data: dict[str, Any] = handler(self)
        return {k: v for k, v in data.items() if v is not None}


class ItemGrantMessage(BaseModel):
    """Spawn the item's goods; re-sent at every auth until item_received,
    and after each item_inventory while unconfirmed (the one that confirms
    it included: its goods may hold another item's copy)."""

    type: Literal["item_grant"] = "item_grant"
    grant_id: int
    item: str
    banner: ItemBanner


class ItemEffectMessage(BaseModel):
    """An item hits this runner; without a banner for a self item, whose
    ``item_result`` carries it. ``impact_speffect_id`` is the seed's impact
    row for the item, which the mod applies once after the effect (the Red
    Shell's and the Lightning's explosion, the Banana's slip)."""

    type: Literal["item_effect"] = "item_effect"
    item: str
    effect: ItemEffectPayload
    banner: ItemBanner | None = None
    reminder: ItemReminder | None = None
    impact_speffect_id: int | None = None

    @model_serializer(mode="wrap")
    def _drop_absent_impact(self, handler: SerializerFunctionWrapHandler) -> dict[str, Any]:
        """Only an item with an impact carries the field: the others keep the
        shape an older mod reads."""
        data: dict[str, Any] = handler(self)
        if data.get("impact_speffect_id") is None:
            data.pop("impact_speffect_id", None)
        return data


class ItemResultMessage(BaseModel):
    """Outcome of an item use, to its sender."""

    type: Literal["item_result"] = "item_result"
    item: str
    banner: ItemBanner
    reminder: ItemReminder | None = None


class ItemRemoveMessage(BaseModel):
    """Raise the goods' remove flag so the game drops it."""

    type: Literal["item_remove"] = "item_remove"
    goods: str
    banner: ItemBanner | None = None


class ItemNoticeMessage(BaseModel):
    """A banner with nothing applied: the Star holder's "blocked" banner."""

    type: Literal["item_notice"] = "item_notice"
    banner: ItemBanner


class ItemReceivedMessage(BaseModel):
    """Mod to server: the granted goods are in the inventory."""

    type: Literal["item_received"] = "item_received"
    grant_id: int


class ItemInventoryMessage(BaseModel):
    """Mod to server: the race goods currently in the inventory, by goods key."""

    type: Literal["item_inventory"] = "item_inventory"
    goods: list[str] = Field(default_factory=list)


class ItemReportMessage(BaseModel):
    """Mod to server: the outcome of a ``steal_talisman`` or ``hunter`` effect it
    played. ``talisman_id`` is null unless a talisman was taken."""

    type: Literal["item_report"] = "item_report"
    report_id: int
    landed: bool
    talisman_id: int | None = None


class RelayUpdateMessage(BaseModel):
    """Server to mod: something in the team's RelayInfo changed."""

    type: Literal["relay_update"] = "relay_update"
    relay: RelayInfo


class RelayReleaseMessage(BaseModel):
    """Server to mod (the holder): send your state, lock, go to the Roundtable Hold.
    ``pulled`` (protocol 1.22): the receiver asked for the baton, the holder did
    not offer it."""

    type: Literal["relay_release"] = "relay_release"
    handoff_id: str
    to_name: str
    pulled: bool = False


class RelayTakeMessage(BaseModel):
    """Server to mod (the new holder): the state to apply. ``state`` is null when
    none is known yet; ``warp_flag`` is the Chapel warp flag before the team's first gate."""

    type: Literal["relay_take"] = "relay_take"
    handoff_id: str
    state: CharacterState | None
    igt_ms: int
    defeat_flags: list[int] = Field(default_factory=list)
    warp_flag: int | None
    zone_name: str | None


class RelayRefusedMessage(BaseModel):
    """Server to mod: a relay request was refused. ``code`` is a
    ``services.relay.RelayRefusal``, ``message`` its ``RELAY_REFUSAL_MESSAGES``
    text."""

    type: Literal["relay_refused"] = "relay_refused"
    code: str
    message: str


# The wire ranges of a loot entry: what the mod's integer types hold. Event
# flags, SpEffect ids and rune counts fit an i32; an item id is a u32 (its
# category sits in the top bits).
RelayLootInt = Annotated[int, Field(ge=0, le=2**31 - 1)]


class RelayLootItem(BaseModel):
    """One item a boss gives, as the mod's give function takes it."""

    id: Annotated[int, Field(ge=0, le=2**32 - 1)]
    qty: Annotated[int, Field(ge=1, le=999)]
    # The ash of war a weapon comes with: its EquipParamGem row, with no
    # category in the top bits. None for an item that carries none.
    gem: Annotated[int, Field(ge=1, le=2**31 - 1)] | None = None

    @model_serializer(mode="wrap")
    def _drop_no_gem(self, handler: SerializerFunctionWrapHandler) -> dict[str, Any]:
        """An item with no ash of war goes out as ``{id, qty}``."""
        data: dict[str, Any] = handler(self)
        if self.gem is None:
            data.pop("gem", None)
        return data


class RelayLootEntry(BaseModel):
    """What one boss gives: the seed's ``relay.loot`` entry of its defeat flag."""

    # The boss's defeat flag (the entry's key in the seed).
    flag: RelayLootInt
    # Raised by the mod once the entry is in its save.
    received_flag: RelayLootInt
    # The pickup flags of the boss's reward rows, raised with the items.
    pickup_flags: list[RelayLootInt] = Field(max_length=16)
    items: list[RelayLootItem] = Field(max_length=64)
    # The SpEffect that pays the runes; null when the boss pays none.
    rune_speffect: RelayLootInt | None
    runes: RelayLootInt


class RelayLootAnnounce(BaseModel):
    """A teammate's kill, for the receiving mod's banner."""

    runner: str
    boss: str


class RelayLootMessage(BaseModel):
    """Server to mod: what the team's dead bosses give. ``paid``: the receiver's
    own game paid it (the runner who made the kill), so its mod only marks the
    entries received. ``announce`` names a teammate's kill; null for the killer
    and for the catch-up after a connection."""

    type: Literal["relay_loot"] = "relay_loot"
    entries: list[RelayLootEntry]
    paid: bool
    announce: RelayLootAnnounce | None


class RelayReadyMessage(BaseModel):
    """Mod to server: a waiting runner is (or stops being) loaded at the Roundtable Hold
    with its lock raised."""

    type: Literal["relay_ready"] = "relay_ready"
    ready: bool


class RelayHandoffRequestMessage(BaseModel):
    """Mod to server: the holder confirmed a teammate in the menu."""

    type: Literal["relay_handoff_request"] = "relay_handoff_request"
    to_participant_id: str


class RelayTakeRequestMessage(BaseModel):
    """Mod to server: a waiting runner holds F8 to take the baton. ``holder_id``
    (protocol 1.22): the holder the runner saw holding it online, to take it
    from them; null (or absent, before 1.22) when the runner saw it free."""

    type: Literal["relay_take_request"] = "relay_take_request"
    holder_id: str | None = None


class RelayStateMessage(BaseModel):
    """Mod to server: a checkpoint at a zone entry (``handoff_id`` null) or the
    answer to a ``relay_release``."""

    type: Literal["relay_state"] = "relay_state"
    handoff_id: str | None = None
    state: CharacterState
    igt_ms: int


class RelayTakenMessage(BaseModel):
    """Mod to server: the new holder applied everything and raised its warp flag."""

    type: Literal["relay_taken"] = "relay_taken"
    handoff_id: str


class RelayBoundMessage(BaseModel):
    """Mod to server: the member's save carries the token of its ``RelayInfo``."""

    type: Literal["relay_bound"] = "relay_bound"
    # A drawn token's range: a value outside it was never drawn, and the
    # message is dropped as malformed rather than compared.
    token: Annotated[int, Field(ge=1, le=RELAY_TOKEN_MAX)]


class ZoneQueryAckMessage(BaseModel):
    """Acknowledges a zone_query that could not produce a zone_update."""

    type: Literal["zone_query_ack"] = "zone_query_ack"
    message_id: int


class PingMessage(BaseModel):
    """Heartbeat ping from server."""

    type: Literal["ping"] = "ping"


# --- Client -> Server Messages (Chat) ---

# Reaction emoji codes, in the fixed order aggregates are returned in.
REACTION_EMOJIS = ("thumbs_up", "thumbs_down", "laugh", "cry")

# Max characters of the original message carried in a reply context.
REPLY_SNIPPET_LENGTH = 120


class SendChatMessage(BaseModel):
    """Chat message from authenticated spectator/caster."""

    type: Literal["chat"] = "chat"
    channel: str = Field(pattern=r"^(participants|public)$")
    message: str = Field(max_length=500)
    # UUID of the message being answered, or None. A stale or
    # cross-channel reference drops the reply link, never the message.
    reply_to: uuid.UUID | None = None


class RequestChatHistoryMessage(BaseModel):
    """Client request to (re)load history for a chat channel.

    Sent by the frontend when a viewer's local access state transitions
    from locked to readable: the late-join window expired, the viewer
    just finished or abandoned, etc. The server is authoritative and
    revalidates access before sending the history; if access is still
    refused, the request is ignored silently.
    """

    type: Literal["request_chat_history"] = "request_chat_history"
    channel: str = Field(pattern=r"^(participants|public)$")


class ChatReactionMessage(BaseModel):
    """Toggle the sender's reaction on a chat message.

    Adds the (message, user, emoji) reaction if absent, removes it if
    present. Requires authentication; channel access follows the same
    rules as posting.
    """

    type: Literal["chat_reaction"] = "chat_reaction"
    channel: str = Field(pattern=r"^(participants|public)$")
    message_id: uuid.UUID
    emoji: str = Field(pattern=r"^(thumbs_up|thumbs_down|laugh|cry)$")


# --- Server -> Client Messages (Chat) ---


class ChatReplyContext(BaseModel):
    """Denormalized context of the message being answered.

    Carried inline so a reply renders even when the original message is
    older than the history window sent to new viewers.
    """

    id: str
    username: str
    display_name: str | None
    snippet: str


class ChatReactionAggregate(BaseModel):
    """One emoji's reactions on a message.

    The count is derived client-side from ``len(usernames)``; usernames
    also drive the "who reacted" tooltip and own-reaction highlight.
    """

    emoji: str
    usernames: list[str]


class ChatBroadcastMessage(BaseModel):
    """Chat message broadcast to room."""

    type: Literal["chat_message"] = "chat_message"
    # DB UUID of the persisted message. None only for non-persisted
    # system broadcasts (system_chat_message without an id).
    id: str | None = None
    channel: str  # "participants" | "public"
    username: str
    display_name: str | None
    avatar_url: str | None
    role: str  # "organizer" | "admin" | "caster" | "participant"
    dominant_trait: str | None  # e.g. "rusher", "explorer", null
    equipped_badge_id: str | None = None
    equipped_name_template_id: str | None = None
    message: str
    timestamp: str  # ISO format from server
    reply_to: ChatReplyContext | None = None
    # Populated in chat_history; live broadcasts start with no reactions.
    reactions: list[ChatReactionAggregate] = Field(default_factory=list)


class ChatHistoryMessage(BaseModel):
    """Chat history sent on connection for a specific channel."""

    type: Literal["chat_history"] = "chat_history"
    channel: str  # "participants" | "public"
    messages: list[ChatBroadcastMessage]


class ChatReactionUpdateMessage(BaseModel):
    """Full aggregated reaction state of one message after a toggle."""

    type: Literal["chat_reaction_update"] = "chat_reaction_update"
    channel: str  # "participants" | "public"
    message_id: str
    reactions: list[ChatReactionAggregate]


def system_chat_message(channel: str, message: str, message_id: str | None = None) -> str:
    """Build a system chat message JSON string for broadcasting.

    ``message_id`` is the persisted row's id when the caller stored the
    message (``persist_system_chat``); None for fire-and-forget
    broadcasts that skip the database.
    """
    return ChatBroadcastMessage(
        id=message_id,
        channel=channel,
        username="",
        display_name=None,
        avatar_url=None,
        role="system",
        dominant_trait=None,
        message=message,
        timestamp=datetime.now(UTC).isoformat(),
    ).model_dump_json()


async def persist_system_chat(
    db: "AsyncSession",
    race_id: uuid.UUID,
    channel: "ChatChannel",
    message: str,
) -> str:
    """Persist a system chat message to DB and return the broadcast JSON.

    The caller is responsible for broadcasting the returned JSON string
    to the appropriate room channel.

    `created_at` is stamped Python-side so that successive calls produce
    monotonically increasing timestamps: the `server_default=func.now()`
    on ChatMessage maps to PostgreSQL `transaction_timestamp()` (shared
    across a whole transaction) and to SQLite `CURRENT_TIMESTAMP`
    (1-second resolution), neither of which preserves insertion order
    for rows flushed close together.
    """
    from speedfog_racing.models import ChatChannel as ChatChannelModel
    from speedfog_racing.models import ChatMessage

    db_msg = ChatMessage(
        race_id=race_id,
        channel=ChatChannelModel(channel) if isinstance(channel, str) else channel,
        user_id=None,
        message=message,
        created_at=datetime.now(UTC),
    )
    db.add(db_msg)
    await db.flush()

    return system_chat_message(
        channel if isinstance(channel, str) else channel.value,
        message,
        message_id=str(db_msg.id),
    )
