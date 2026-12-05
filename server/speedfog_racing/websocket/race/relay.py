"""Relay races on the mod socket: what a mod is told about its team and its
role, the baton operations, the loot of the team's bosses, and a member or a
team going out.

The operations (``request_handoff``, ``store_state``, ``request_take``,
``confirm_taken``, ``set_ready``, ``confirm_bound``,
``member_connection_changed``, and the take timer) each take
``RaceRoom.relay_lock``, so they run one at a time per race. All but
``set_ready`` and ``confirm_bound`` read the team through ``team_for_update``,
whose row lock orders a flip and a progress write of the same team;
``set_ready`` reads only the member's team id, and ``confirm_bound`` writes the
member's row alone, without a team lock. ``member_out`` (a REST route or a
background loop taking a member or a team out) keeps the same discipline
through ``relay_section``. See ``docs/RELAY.md`` ("Baton", "Lifecycle").
"""

import asyncio
import logging
import time
import uuid
from collections.abc import AsyncIterator, Callable, Collection, Mapping, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, Literal

from sqlalchemy import Select, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import selectinload

from speedfog_racing.discord import fire_race_finished_notifications
from speedfog_racing.models import (
    TERMINAL_PARTICIPANT_STATUSES,
    Caster,
    ChatChannel,
    Participant,
    ParticipantStatus,
    Race,
    RaceStatus,
    RelayTeam,
)
from speedfog_racing.services.layer_service import boss_names, get_start_node
from speedfog_racing.services.race_lifecycle import check_race_auto_finish
from speedfog_racing.services.relay import (
    RELAY_REFUSAL_MESSAGES,
    RELAY_RELEASE_TIMEOUT_S,
    RELAY_TAKE_FREE_ATTEMPTS,
    RELAY_TAKE_RETRY_S,
    RELAY_TAKE_TIMEOUT_S,
    FightPhase,
    RelayRefusal,
    RelayTeamRow,
    apply_member_out,
    baton_free_in_s,
    baton_is_free,
    copy_team_result,
    fight_phase,
    holds_baton,
    is_active_member,
    leaderboard_entries,
    load_relay_row,
    loot_entry,
    receive_refusal,
    record_relay_take,
    relay_flags,
    relay_warp_flag,
    team_cap,
    team_defeat_flags,
    team_fight,
    team_loot,
)
from speedfog_racing.services.stats_service import BOSS_NODE_TYPES
from speedfog_racing.services.twitch_live import twitch_live_service
from speedfog_racing.websocket.handler import extract_boss_flags, is_igt_plausible
from speedfog_racing.websocket.schemas import (
    CharacterState,
    RelayFlags,
    RelayInfo,
    RelayLootAnnounce,
    RelayLootMessage,
    RelayMember,
    RelayRefusedMessage,
    RelayReleaseMessage,
    RelayTakeMessage,
    RelayUpdateMessage,
    persist_system_chat,
)

if TYPE_CHECKING:
    from speedfog_racing.websocket.race.manager import RaceRoom

logger = logging.getLogger(__name__)


@dataclass
class PendingHandoff:
    """A handoff in flight, kept per team on ``RaceRoom.relay_pending``.

    Phase ``release``: the holder was asked for its state (``relay_release``),
    which must come back before ``expires_at``. Phase ``take``: the baton went
    to ``target_id`` (``relay_take``), whose ``relay_taken`` is awaited; its
    ``timer`` frees the baton at ``expires_at``. A take whose timer fired stays
    here, so its late ``relay_taken`` is still recognised. ``take`` is the
    message sent, sent again when the receiver's mod reconnects before its
    ``relay_taken``. ``expires_at`` is on ``time.monotonic()``; an expired
    handoff blocks no request.

    ``pulled``: a release the receiver asked for (a take from an online
    holder). It never expires by itself: it stays in flight until its
    ``timer`` or another end goes through ``_end_pull``, which tells the
    receiver, so that nothing replaces or drops it unheard. Only a timer that
    died without ending it lets it expire, so it cannot block the team for
    good.
    """

    handoff_id: str
    team_id: uuid.UUID
    giver_id: uuid.UUID | None
    target_id: uuid.UUID
    phase: Literal["release", "take"]
    expires_at: float
    timer: asyncio.Task[None] | None = None
    take: RelayTakeMessage | None = None
    pulled: bool = False

    def expired(self, now: float) -> bool:
        if self.pulled and self.phase == "release":
            # Its timer ends it, telling the asker; a timer that died before
            # it could must not leave it in flight for good.
            return self.timer is not None and self.timer.done()
        return now >= self.expires_at


def relay_member_wire(
    member: Participant, *, connected: Collection[uuid.UUID], ready: Collection[uuid.UUID]
) -> RelayMember:
    """One member as the team row and ``RelayInfo`` list them. ``ready`` is the
    member's last ``relay_ready``, false while the mod is not connected."""
    return RelayMember(
        participant_id=str(member.id),
        name=member.user.twitch_display_name or member.user.twitch_username,
        zones=member.relay_zones,
        status=member.status.value,
        online=member.id in connected,
        ready=member.id in connected and member.id in ready,
        validated=member.relay_validated,
        is_live=twitch_live_service.is_live(member.user.twitch_username),
        stream_url=twitch_live_service.stream_url(member.user.twitch_username),
    )


def relay_restart_node(team: RelayTeam, graph_json: Mapping[str, Any] | None) -> str | None:
    """Id of the zone a taker would restart: the node of the team's
    ``entry_flag_id`` in ``event_map``, or the start node before any gate.
    None when the graph does not know it."""
    if not graph_json or not isinstance(graph_json.get("nodes"), dict):
        return None
    if team.entry_flag_id is None:
        node_id = get_start_node(dict(graph_json))
    else:
        node_id = (graph_json.get("event_map") or {}).get(str(team.entry_flag_id))
    return node_id if isinstance(node_id, str) else None


def relay_zone_name(team: RelayTeam, graph_json: Mapping[str, Any] | None) -> str | None:
    """Display name of the zone a taker would restart (``relay_restart_node``).
    None when the graph does not know it."""
    node_id = relay_restart_node(team, graph_json)
    if node_id is None or graph_json is None:
        return None
    node = graph_json["nodes"].get(node_id)
    if not isinstance(node, dict):
        return None
    name = node.get("display_name")
    return name if isinstance(name, str) and name else node_id


def relay_zone_boss(team: RelayTeam, graph_json: Mapping[str, Any] | None) -> str | None:
    """The boss(es) of the zone a taker would restart (``relay_restart_node``),
    named as the overlay names a boss node (``boss_names``, ", "-joined), when
    that zone is a boss node. None for any other zone, or when it names no boss."""
    node_id = relay_restart_node(team, graph_json)
    if node_id is None or graph_json is None:
        return None
    node = graph_json["nodes"].get(node_id)
    if not isinstance(node, dict) or node.get("type") not in BOSS_NODE_TYPES:
        return None
    return ", ".join(boss_names(node)) or None


def relay_boss_name(node: Mapping[str, Any], node_id: str) -> str:
    """The boss a kill's announce names, for the graph node ``node_id``: its
    ``boss_name`` (the boss fought, which a swapped boss changes), else the
    node's ``display_name`` (the zone), else its id."""
    names = (node.get("boss_name"), node.get("display_name"))
    return next((n for n in names if isinstance(n, str) and n), node_id)


def build_relay_info(
    team: RelayTeam,
    members: Sequence[Participant],
    me: Participant,
    *,
    total_layers: int,
    flags: dict[str, int],
    connected: Collection[uuid.UUID],
    ready: Collection[uuid.UUID],
    now: datetime,
    graph_json: Mapping[str, Any] | None = None,
    take_awaited: bool = False,
    stored_phase: FightPhase | None = None,
) -> RelayInfo:
    """``me``'s view of ``team``. A holder is a holder only while the baton is
    not free: after a take nobody acknowledged, the nominal holder waits like
    the others and may take the baton back. ``token`` is ``me``'s own, once
    their save is validated; no teammate's is ever listed.

    While the team's holder fights (``team_fight``; ``take_awaited``: a take
    of the team's baton awaits its ``relay_taken``), ``me`` waiting and still
    in the race gets ``music_flags``, the theme's flag and the heat flags of
    the fight's phase (``fight_phase`` of ``stored_phase``), and the holder
    gets ``music_watch_flags``, the boss's heat-up flags."""
    cap = team_cap(total_layers, members)
    holder_online = team.holder_id is not None and team.holder_id in connected
    is_holder = holds_baton(team, me.id)
    fight = (
        team_fight(team, graph_json, holder_connected=holder_online, take_awaited=take_awaited)
        if graph_json is not None
        else None
    )
    music_flags: list[int] = []
    music_watch_flags: list[int] = []
    if fight is not None and is_holder:
        music_watch_flags = list(fight.entry.heat_up_flags)
    elif fight is not None and me.status not in TERMINAL_PARTICIPANT_STATUSES:
        phase = fight_phase(stored_phase, team, fight)
        music_flags = [fight.entry.flag, *fight.heat_flags[:phase]]
    return RelayInfo(
        team_id=str(team.id),
        team_name=team.name,
        team_status=team.status.value,
        cap=cap,
        holder_id=str(team.holder_id) if team.holder_id else None,
        holder_online=holder_online,
        zone_name=relay_zone_name(team, graph_json),
        zone_boss=relay_zone_boss(team, graph_json),
        baton_free_in_s=baton_free_in_s(team, holder_connected=holder_online, now=now),
        role="holder" if is_holder else "waiting",
        gates_locked=is_holder and me.relay_zones >= cap,
        members=[relay_member_wire(m, connected=connected, ready=ready) for m in members],
        flags=RelayFlags(**flags),
        token=me.relay_token if me.relay_validated else None,
        bound=me.relay_bound,
        music_flags=music_flags,
        music_watch_flags=music_watch_flags,
    )


def note_boss_phase(
    room: "RaceRoom", team: RelayTeam, graph: Mapping[str, Any], raw: object
) -> bool:
    """Keep the phase ``team``'s holder reported (``status_update.boss_phase``,
    ``raw``) in the room's memory (``RaceRoom.relay_fight_phase``), tied to the
    fight it was read in; True when the phase the waiting members read
    (``fight_phase``) changed.

    The caller is the listened holder: connected, no take awaited. With no
    fight (``team_fight``) the team's stored phase is dropped. Otherwise the
    phase is ``raw`` when it is an integer that is no boolean, else 0 (left out
    at 0, and never sent by a 1.19 mod), kept between 0 and the boss's heat-up
    flags. A phase of 0 drops the stored one too rather than storing it (the
    same for ``fight_phase``): only a phase above 0 is kept, so a holder's
    report with no phase and nothing stored has nothing to decide."""
    fight = team_fight(team, graph, holder_connected=True, take_awaited=False)
    if fight is None or team.holder_id is None:
        room.relay_fight_phase.pop(team.id, None)
        return False
    reported = raw if isinstance(raw, int) and not isinstance(raw, bool) else 0
    phase = max(0, min(reported, len(fight.entry.heat_up_flags)))
    before = fight_phase(room.relay_fight_phase.get(team.id), team, fight)
    if phase == 0:
        room.relay_fight_phase.pop(team.id, None)
    else:
        room.relay_fight_phase[team.id] = FightPhase(fight.defeat_flag, team.holder_id, phase)
    return phase != before


async def send_relay_updates(
    session_maker: async_sessionmaker[AsyncSession],
    race_id: uuid.UUID,
    team_id: uuid.UUID,
    *,
    graph_json: Mapping[str, Any] | None = None,
    to: Collection[uuid.UUID] | None = None,
) -> None:
    """Send each connected mod of the team a ``relay_update`` with its own role
    (only the members in ``to`` when given).

    ``graph_json`` is the race's seed graph when the caller holds it (a mod
    handler caches it): the seed is then not loaded again.
    """
    from speedfog_racing.websocket.race.manager import manager

    room = manager.get_room(race_id)
    if room is None:
        return
    async with session_maker() as db:
        graph = graph_json if graph_json is not None else await _race_graph(db, race_id)
        row = await load_relay_row(db, team_id, graph)
    if row is None or graph is None:
        return
    await send_row_relay_updates(room, row, graph, to=to)


async def send_row_relay_updates(
    room: "RaceRoom",
    row: RelayTeamRow,
    graph: Mapping[str, Any],
    *,
    to: Collection[uuid.UUID] | None = None,
) -> None:
    """``send_relay_updates`` for a team row the caller already holds (its
    members' users loaded)."""
    flags = relay_flags(graph)
    if flags is None:
        return
    connected = set(room.mods.keys())
    now = datetime.now(UTC)
    pending = room.relay_pending.get(row.team.id)
    take_awaited = pending is not None and pending.phase == "take"
    stored_phase = room.relay_fight_phase.get(row.team.id)
    for member in row.members:
        if member.id not in connected or (to is not None and member.id not in to):
            continue
        info = build_relay_info(
            row.team,
            row.members,
            member,
            total_layers=int(graph.get("total_layers") or 0),
            flags=flags,
            connected=connected,
            ready=room.relay_ready,
            now=now,
            graph_json=graph,
            take_awaited=take_awaited,
            stored_phase=stored_phase,
        )
        await room.send_to_mod(member.id, RelayUpdateMessage(relay=info).model_dump_json())


async def send_kill_loot(
    room: "RaceRoom | None",
    members: Sequence[Participant],
    graph: Mapping[str, Any],
    node_id: str,
    killer_id: uuid.UUID,
) -> None:
    """A counted boss kill's ``relay_loot`` to the team's connected mods of
    members still in the race (``members``: the team's, their users loaded).
    The killer's own game paid the boss: ``paid``, no announce. Each teammate
    gets the announce of the kill: the killer's name and the boss's
    (``relay_boss_name``). Nothing when the node's defeat flag has no usable
    loot entry (``loot_entry`` logs it)."""
    nodes = graph.get("nodes")
    node = nodes.get(node_id) if isinstance(nodes, dict) else None
    flag = node.get("defeat_flag") if isinstance(node, dict) else None
    killer = next((m for m in members if m.id == killer_id), None)
    if room is None or not isinstance(node, dict) or not isinstance(flag, int) or killer is None:
        return
    entry = loot_entry(graph, flag)
    if entry is None:
        return
    announce = RelayLootAnnounce(
        runner=killer.user.twitch_display_name or killer.user.twitch_username,
        boss=relay_boss_name(node, node_id),
    )
    to_killer = RelayLootMessage(entries=[entry], paid=True, announce=None).model_dump_json()
    to_teammate = RelayLootMessage(entries=[entry], paid=False, announce=announce).model_dump_json()
    for member in members:
        if is_active_member(member):
            await room.send_to_mod(member.id, to_killer if member.id == killer_id else to_teammate)


async def send_team_loot(
    room: "RaceRoom | None", team: RelayTeam, member: Participant, graph: dict[str, Any]
) -> None:
    """Every loot entry of the team's dead bosses to ``member``'s mod, in one
    ``relay_loot`` (``paid`` false, no announce): the catch-up after a
    connection, its mod giving what its save has not received yet. Nothing to
    a member who is out, nor to a team that is over (finished or out: its run
    is done), nor before the team's first kill."""
    if room is None or team.status in TERMINAL_PARTICIPANT_STATUSES or not is_active_member(member):
        return
    entries = team_loot(extract_boss_flags(graph), graph, team.zone_history)
    if entries:
        message = RelayLootMessage(entries=entries, paid=False, announce=None)
        await room.send_to_mod(member.id, message.model_dump_json())


async def finish_team(
    session_maker: async_sessionmaker[AsyncSession],
    team_id: uuid.UUID,
    holder_id: uuid.UUID,
    igt_ms: int,
) -> None:
    """A relay team's finish: its holder killed the final boss at ``igt_ms``.

    ``handle_finished`` on the team: FINISHED, ``finished_at``, the layer set to
    the seed's total, the result copied onto the members still in
    (``copy_team_result``), the final boss counted for the holder (the cap
    never refuses it), the public chat line, auto-finish, then the same
    broadcasts, plus a ``relay_update`` that tells the team's mods their race
    is over. A relay race has no deathless rule, IGT cutoff or projection.

    The commit writes the team and its members: the team row is locked first,
    as in every relay write to both (a member going out, a progress commit).
    """
    # Local imports: these modules import this one.
    from speedfog_racing.websocket.race.manager import manager
    from speedfog_racing.websocket.race.mod import _set_layer
    from speedfog_racing.websocket.race.spectator import broadcast_race_state_update

    race_transitioned = False
    async with session_maker() as db:
        team = await _load_finishing_team(db, team_id, lock=True)
        if team is None:
            return
        race = team.race
        if race.status != RaceStatus.RUNNING or team.status in TERMINAL_PARTICIPANT_STATUSES:
            return

        team.status = ParticipantStatus.FINISHED
        # Never below the recorded IGT: replays after a restore report stale values.
        team.igt_ms = max(team.igt_ms, igt_ms)
        team.finished_at = datetime.now(UTC)
        if race.seed:
            _set_layer(team, race.seed.total_layers, team.igt_ms)
        holder = next((m for m in team.members if m.id == holder_id), None)
        if holder is not None:
            holder.relay_zones += 1
        copy_team_result(team, team.members)
        await db.commit()
        logger.info("Relay team finished: %s, igt=%dms", team.id, team.igt_ms)

        # Fresh rows of the whole field: another team may have finished
        # meanwhile, and auto-finish reads every participant.
        db.expire_all()
        team = await _load_finishing_team(db, team_id)
        if team is None:
            return
        race, members = team.race, list(team.members)
        team_finished_json = await persist_system_chat(
            db, race.id, ChatChannel.PUBLIC, f"{team.name} has finished the race!"
        )
        race_transitioned = await check_race_auto_finish(db, race)
        race_finished_json: str | None = None
        if race_transitioned:
            logger.info("Race finished: %s", race.id)
            race_finished_json = await persist_system_chat(
                db, race.id, ChatChannel.PUBLIC, "The race has finished."
            )
        await db.commit()

    # Session closed. All broadcasts use detached objects.
    graph = race.seed.graph_json if race.seed else None
    if race_transitioned:
        # race_state first, so spectators get status=finished and the history together.
        await broadcast_race_state_update(race.id, race)
        await manager.broadcast_race_status(race.id, "finished")
        fire_race_finished_notifications(race)

    await manager.broadcast_leaderboard(race.id, leaderboard_entries(race, graph), graph_json=graph)
    await send_relay_updates(session_maker, race.id, team.id, graph_json=graph)

    # Unlock the PUBLIC channel for the finished members before the notice.
    room = manager.get_room(race.id)
    if room:
        for member in members:
            if member.status == ParticipantStatus.FINISHED:
                room.set_participant_status(member.user_id, ParticipantStatus.FINISHED)
        await room.broadcast_chat_public(team_finished_json, race)
        if race_finished_json is not None:
            await room.broadcast_chat_public(race_finished_json, race)


async def _load_finishing_team(
    db: AsyncSession, team_id: uuid.UUID, *, lock: bool = False
) -> RelayTeam | None:
    """A team with its members and its race as ``handle_finished`` loads a
    runner's: seed, field with users and teams, casters (the race's teams are
    named: reached through ``RelayTeam.race``, their default selectin is not
    followed). ``lock``: the team row is locked (``FOR UPDATE``) for a commit."""
    race = selectinload(RelayTeam.race)
    statement = (
        select(RelayTeam)
        .where(RelayTeam.id == team_id)
        .options(
            selectinload(RelayTeam.members).selectinload(Participant.user),
            race.selectinload(Race.seed),
            race.selectinload(Race.relay_teams),
            race.selectinload(Race.participants).selectinload(Participant.user),
            race.selectinload(Race.casters).selectinload(Caster.user),
        )
    )
    if lock:
        statement = statement.with_for_update(of=RelayTeam)
    result = await db.execute(statement)
    return result.scalar_one_or_none()


async def _race_graph(db: AsyncSession, race_id: uuid.UUID) -> dict[str, Any] | None:
    result = await db.execute(
        select(Race).where(Race.id == race_id).options(selectinload(Race.seed))
    )
    race = result.scalar_one_or_none()
    return race.seed.graph_json if race and race.seed else None


# ---------------------------------------------------------------------------
# Baton operations
# ---------------------------------------------------------------------------
def team_for_update(
    *, participant_id: uuid.UUID | None = None, team_id: uuid.UUID | None = None
) -> Select[tuple[RelayTeam]]:
    """A team row-locked (``FOR UPDATE``, a no-op on SQLite), found through one
    of its members or by id, with its members and their users, and its race
    (without the race's teams). The progress handlers' committing loads take
    the same lock (``RelayModHandler._team_select``): a flip and a progress
    write of one team are ordered by the database."""
    statement = select(RelayTeam)
    if participant_id is not None:
        statement = statement.join(Participant, Participant.relay_team_id == RelayTeam.id).where(
            Participant.id == participant_id
        )
    else:
        statement = statement.where(RelayTeam.id == team_id)
    return statement.options(
        selectinload(RelayTeam.members).selectinload(Participant.user),
        selectinload(RelayTeam.race).raiseload(Race.relay_teams),
    ).with_for_update(of=RelayTeam)


async def _locked_team(
    db: AsyncSession,
    graph_json: dict[str, Any] | None,
    *,
    participant_id: uuid.UUID | None = None,
    team_id: uuid.UUID | None = None,
) -> tuple[RelayTeam, dict[str, Any]] | None:
    """``team_for_update``'s team and the race's seed graph (``graph_json``
    when the caller holds it), or None."""
    statement = team_for_update(participant_id=participant_id, team_id=team_id)
    if graph_json is None:
        statement = statement.options(selectinload(RelayTeam.race).selectinload(Race.seed))
    team = (await db.execute(statement)).scalar_one_or_none()
    if team is None:
        return None
    graph = graph_json
    if graph is None and team.race.seed is not None:
        graph = team.race.seed.graph_json
    if graph is None:
        return None
    return team, graph


def _baton_moves(team: RelayTeam) -> bool:
    """Whether the team's baton may move now: its race runs, past the
    countdown, and the team is still in it."""
    # Local import: mod.py imports this module.
    from speedfog_racing.websocket.race.mod import _is_countdown_active

    return (
        team.race.status == RaceStatus.RUNNING
        and not _is_countdown_active(team.race)
        and team.status in (ParticipantStatus.READY, ParticipantStatus.PLAYING)
    )


def _in_flight(room: "RaceRoom", team_id: uuid.UUID) -> bool:
    pending = room.relay_pending.get(team_id)
    return pending is not None and not pending.expired(time.monotonic())


def _set_pending(room: "RaceRoom", team_id: uuid.UUID, pending: PendingHandoff | None) -> None:
    """Replace (or with None drop) the team's handoff, stopping its timer."""
    old = room.relay_pending.pop(team_id, None)
    if old is not None and old.timer is not None and not old.timer.done():
        old.timer.cancel()
    if pending is not None:
        room.relay_pending[team_id] = pending


def awaiting_take(room: "RaceRoom | None", team_id: uuid.UUID, participant_id: uuid.UUID) -> bool:
    """Whether the team's baton went to ``participant_id`` and their
    ``relay_taken`` is still awaited (a take whose timer fired too, the baton
    being free then). Until it comes, their game still carries their own
    save's IGT and deaths: the progress gate hears them as a waiting runner.
    In memory only, so a server restart forgets it."""
    pending = room.relay_pending.get(team_id) if room is not None else None
    return pending is not None and pending.phase == "take" and pending.target_id == participant_id


def _cap(team: RelayTeam, graph: Mapping[str, Any]) -> int:
    return team_cap(int(graph.get("total_layers") or 0), team.members)


async def _refuse(room: "RaceRoom", participant_id: uuid.UUID, code: str) -> None:
    logger.info("Relay request refused: participant=%s code=%s", participant_id, code)
    message = RelayRefusedMessage(code=code, message=RELAY_REFUSAL_MESSAGES[RelayRefusal(code)])
    await room.send_to_mod(participant_id, message.model_dump_json())


def _store_state(team: RelayTeam, state: CharacterState, igt_ms: int) -> bool:
    """Keep ``state`` as the team's last character state, the team's IGT raised
    first to ``igt_ms``. False, and nothing kept, when the wrong-save guard
    refuses ``igt_ms`` (as it would the holder's ``status_update``): the state
    may come from another save, and the next receiver would get it. The
    guard's wall reference is the team's last IGT change, else the race's
    start: the forward check is never off."""
    now = datetime.now(UTC)
    since = team.last_igt_change_at or team.race.started_at
    if not is_igt_plausible(team.igt_ms, since, igt_ms, now):
        logger.warning(
            "Dropped relay_state on implausible IGT (wrong save?): team=%s reported=%d recorded=%d",
            team.id,
            igt_ms,
            team.igt_ms,
        )
        return False
    if igt_ms > team.igt_ms:
        team.igt_ms = igt_ms
        team.last_igt_change_at = now
    team.character_state = state.model_dump()
    team.character_state_igt_ms = team.igt_ms
    return True


@dataclass
class _Flip:
    """A committed flip, for what follows the session."""

    race_id: uuid.UUID
    team_id: uuid.UUID
    target_id: uuid.UUID
    pending: PendingHandoff | None
    take: RelayTakeMessage


async def _flip(
    session_maker: async_sessionmaker[AsyncSession],
    db: AsyncSession,
    room: "RaceRoom",
    team: RelayTeam,
    target: Participant,
    *,
    handoff_id: str,
    graph: dict[str, Any],
) -> _Flip:
    """Give ``target`` the baton and commit. A target whose mod is no longer
    connected gets a free baton at once (``baton_free``), and no take is
    awaited from them. The team's IGT stamp restarts: the inactivity monitor
    gives the new holder the whole timeout.

    The awaited take is in the room, with its timer running, before the
    commit: no progress message of the receiver is heard between the two
    (``awaiting_take``), and whatever fails after the commit, the take still
    expires and frees the baton."""
    # Local import: manager.py imports this module.
    from speedfog_racing.websocket.race.manager import manager

    connected = target.id in room.mods
    giver_id = team.holder_id
    team.holder_id = target.id
    team.holder_offline_since = None
    team.baton_free = not connected
    # A new holder gets the whole inactivity timeout to make their first report.
    team.last_igt_change_at = datetime.now(UTC)
    pending = None
    if connected:
        pending = PendingHandoff(
            handoff_id=handoff_id,
            team_id=team.id,
            giver_id=giver_id,
            target_id=target.id,
            phase="take",
            expires_at=time.monotonic() + RELAY_TAKE_TIMEOUT_S,
        )
        pending.timer = asyncio.create_task(_take_timeout(session_maker, room, pending, graph))
        # The room outlives its last connection while this take is awaited:
        # the timer's end (fired, or stopped with its handoff) lets it go.
        pending.timer.add_done_callback(lambda _: manager.drop_room_if_idle(room.race_id))
    _set_pending(room, team.id, pending)
    try:
        await db.commit()
    except BaseException:
        _set_pending(room, team.id, None)
        raise
    # A new holder's fight starts at its first movement: the phase the giver
    # reported goes, so a baton back to the giver within the fight does not
    # bring it back before the giver reports again.
    room.relay_fight_phase.pop(team.id, None)
    flags = relay_flags(graph) or {}
    take = RelayTakeMessage(
        handoff_id=handoff_id,
        state=CharacterState.model_validate(team.character_state)
        if team.character_state is not None
        else None,
        igt_ms=team.igt_ms,
        defeat_flags=team_defeat_flags(graph, team.zone_history),
        warp_flag=relay_warp_flag(flags, team.entry_flag_id) if flags else None,
        zone_name=relay_zone_name(team, graph) if team.entry_flag_id is not None else None,
    )
    if pending is not None:
        pending.take = take
    logger.info(
        "Relay baton flipped: team=%s from=%s to=%s handoff=%s connected=%s",
        team.id,
        giver_id,
        target.id,
        handoff_id,
        connected,
    )
    return _Flip(team.race_id, team.id, target.id, pending, take)


async def _after_flip(
    session_maker: async_sessionmaker[AsyncSession],
    room: "RaceRoom",
    flip: _Flip,
    graph: dict[str, Any],
) -> None:
    """Send the take to the receiver (when one is awaited), tell the team, and
    broadcast the leaderboard: the team's row names its holder, which no other
    message tells the page or the other teams' mods."""
    if flip.pending is not None:
        await room.send_to_mod(flip.target_id, flip.take.model_dump_json())
    # The giver's mod locks and goes to the Roundtable Hold on the role this tells it.
    await send_relay_updates(session_maker, flip.race_id, flip.team_id, graph_json=graph)
    await _broadcast_leaderboard(session_maker, flip.race_id, graph)


async def _take_timeout(
    session_maker: async_sessionmaker[AsyncSession],
    room: "RaceRoom",
    pending: PendingHandoff,
    graph: dict[str, Any],
) -> None:
    """A take nobody acknowledged in time frees the baton: any teammate under
    their cap, the giver and the nominal holder included, may take it. Only
    while it is still this team's awaited take, its receiver still holds the
    baton and the baton can still move (a reset or a finish stops it). The
    leaderboard is broadcast: the team's row stops naming a holder.

    A failure (the database refusing the write) is tried again,
    ``RELAY_TAKE_FREE_ATTEMPTS`` times in all: a take left awaited keeps its
    receiver unheard, and the baton theirs, until the 30 minute rule."""
    await asyncio.sleep(RELAY_TAKE_TIMEOUT_S)
    for attempt in range(1, RELAY_TAKE_FREE_ATTEMPTS + 1):
        try:
            await _free_unanswered_take(session_maker, room, pending, graph, retry=attempt > 1)
            return
        except Exception:
            logger.exception(
                "Relay take timeout failed: team=%s attempt=%d", pending.team_id, attempt
            )
        if attempt < RELAY_TAKE_FREE_ATTEMPTS:
            await asyncio.sleep(RELAY_TAKE_RETRY_S)


async def _free_unanswered_take(
    session_maker: async_sessionmaker[AsyncSession],
    room: "RaceRoom",
    pending: PendingHandoff,
    graph: dict[str, Any],
    *,
    retry: bool,
) -> None:
    """One attempt of ``_take_timeout``, under the baton's locks. It changes
    nothing once the take is no longer awaited or its receiver no longer holds
    the baton. A baton found free already is another's doing on the first
    attempt, and nothing is said; on a ``retry`` it is the previous attempt's
    write, whose tells may not have left: they are sent again."""
    async with room.relay_lock:
        if room.relay_pending.get(pending.team_id) is not pending:
            return
        async with session_maker() as db:
            loaded = await _locked_team(db, graph, team_id=pending.team_id)
            if loaded is None:
                return
            team, _ = loaded
            if team.holder_id != pending.target_id or not _baton_moves(team):
                return
            race_id = team.race_id
            if not team.baton_free:
                team.baton_free = True
                await db.commit()
                logger.info(
                    "Relay take not acknowledged, baton free: team=%s handoff=%s",
                    pending.team_id,
                    pending.handoff_id,
                )
            elif not retry:
                return
        await send_relay_updates(session_maker, race_id, pending.team_id, graph_json=graph)
        await _broadcast_leaderboard(session_maker, race_id, graph)


async def request_handoff(
    session_maker: async_sessionmaker[AsyncSession],
    room: "RaceRoom",
    participant_id: uuid.UUID,
    to_participant_id: str,
    *,
    graph_json: dict[str, Any] | None = None,
) -> None:
    """The holder asks to hand the baton to a teammate: ``relay_release`` back
    when every check passes (a release awaits its state for 15 s), else
    ``relay_refused``. See ``docs/RELAY.md`` ("Baton") for the checks' order."""
    async with room.relay_lock:
        async with session_maker() as db:
            loaded = await _locked_team(db, graph_json, participant_id=participant_id)
            if loaded is None:
                return
            team, graph = loaded
        try:
            wanted: uuid.UUID | None = uuid.UUID(to_participant_id)
        except ValueError:
            wanted = None
        target = next((m for m in team.members if m.id == wanted and m.id != participant_id), None)
        refusal: str | None
        if not _baton_moves(team) or _in_flight(room, team.id):
            refusal = RelayRefusal.BUSY
        elif not holds_baton(team, participant_id):
            refusal = RelayRefusal.NOT_HOLDER
        elif target is None:
            refusal = RelayRefusal.TARGET_UNAVAILABLE
        else:
            refusal = receive_refusal(
                target,
                cap=_cap(team, graph),
                connected=target.id in room.mods,
                ready=target.id in room.relay_ready,
                asking=False,
            )
        if refusal is not None or target is None:
            await _refuse(room, participant_id, refusal or RelayRefusal.TARGET_UNAVAILABLE)
            return
        pending = PendingHandoff(
            handoff_id=uuid.uuid4().hex,
            team_id=team.id,
            giver_id=participant_id,
            target_id=target.id,
            phase="release",
            expires_at=time.monotonic() + RELAY_RELEASE_TIMEOUT_S,
        )
        _set_pending(room, team.id, pending)
        logger.info(
            "Relay release asked: team=%s from=%s to=%s handoff=%s",
            team.id,
            participant_id,
            target.id,
            pending.handoff_id,
        )
        release = RelayReleaseMessage(
            handoff_id=pending.handoff_id,
            to_name=target.user.twitch_display_name or target.user.twitch_username,
        )
        await room.send_to_mod(participant_id, release.model_dump_json())


async def store_state(
    session_maker: async_sessionmaker[AsyncSession],
    room: "RaceRoom",
    participant_id: uuid.UUID,
    handoff_id: str | None,
    state: CharacterState,
    igt_ms: int,
    *,
    graph_json: dict[str, Any] | None = None,
) -> None:
    """A ``relay_state``: a checkpoint (``handoff_id`` null) or the answer to a
    ``relay_release``.

    From the holder of a PLAYING team the state is kept (``_store_state``,
    which drops a state on an implausible IGT); when it is kept and answers the
    pending release in time, the baton then flips to its target (still a member
    in the race, and under the cap, which may have dropped since the request:
    the giver is refused ``target_at_cap`` otherwise). A READY team has not
    passed its fresh-save gate yet (its
    first holder never reported), so its holder's save may be an old one:
    nothing of the state is kept and the team IGT stays where it is, but an
    answer to the release still flips, the receiver getting no state. Anything
    else flips nothing (the release it answers is dropped), and the sender of
    any ``relay_state`` but a plain checkpoint gets a ``relay_update``: a giver
    who already locked learns it still holds the baton. So does the giver of
    a flip the database refused to write.

    A pulled release (the receiver asked for it) is answered the same way,
    except that its receiver is checked again as a take checks the asker
    (``receive_refusal``, asking) and is told how it ended when nothing flips
    (``_end_pull``: the refusal's code, else ``holder_unresponsive``); the
    giver is then never refused ``target_at_cap``.
    """
    async with room.relay_lock:
        flip: _Flip | None = None
        at_cap = False
        # What a pull that hands nothing over tells its asker (``_end_pull``).
        pull_code = RelayRefusal.HOLDER_UNRESPONSIVE
        async with session_maker() as db:
            loaded = await _locked_team(db, graph_json, participant_id=participant_id)
            if loaded is None:
                return
            team, graph = loaded
            # Read now: a failed commit leaves the row expired.
            race_id, team_id = team.race_id, team.id
            playing = _baton_moves(team)
            pending = room.relay_pending.get(team.id)
            answered = (
                pending
                if pending is not None
                and handoff_id is not None
                and pending.phase == "release"
                and pending.handoff_id == handoff_id
                and pending.giver_id == participant_id
                and not pending.expired(time.monotonic())
                else None
            )
            # A pull is never dropped here: a flip replaces it, ``_end_pull``
            # ends it otherwise, telling its asker.
            pulled = answered if answered is not None and answered.pulled else None
            if (
                pending is not None
                and pending.phase == "release"
                and (answered is not None or pending.expired(time.monotonic()))
                and pulled is None
            ):
                _set_pending(room, team.id, None)
            # Heard like a progress message: not before the holder's
            # relay_taken for a baton just received (``awaiting_take``).
            holder = (
                holds_baton(team, participant_id)
                and not awaiting_take(room, team.id, participant_id)
                and _baton_moves(team)
            )
            # A READY team's holder has not passed the team's fresh-save gate:
            # its state is never kept, but its answer to a release still flips.
            ready_team = team.status == ParticipantStatus.READY
            if holder and ready_team:
                logger.info(
                    "Relay state not kept, team not playing yet: team=%s handoff=%s",
                    team.id,
                    handoff_id,
                )
            kept = holder and not ready_team and _store_state(team, state, igt_ms)
            if holder and (kept or ready_team):
                target: Participant | None
                if pulled is not None:
                    # The asker is checked again as a take would check them:
                    # their readiness and the cap may have changed while the
                    # holder's state was captured.
                    target = next((m for m in team.members if m.id == pulled.target_id), None)
                    refusal = (
                        None
                        if target is None
                        else receive_refusal(
                            target,
                            cap=_cap(team, graph),
                            connected=target.id in room.mods,
                            ready=target.id in room.relay_ready,
                            asking=True,
                        )
                    )
                    if target is None or refusal is not None:
                        pull_code = RelayRefusal(refusal or RelayRefusal.TARGET_UNAVAILABLE)
                        logger.info(
                            "Relay pull dropped, asker cannot receive: team=%s handoff=%s code=%s",
                            team.id,
                            handoff_id,
                            pull_code,
                        )
                        target = None
                else:
                    target = next(
                        (
                            m
                            for m in team.members
                            if answered is not None
                            and m.id == answered.target_id
                            and m.status not in TERMINAL_PARTICIPANT_STATUSES
                        ),
                        None,
                    )
                    if target is not None and target.relay_zones >= _cap(team, graph):
                        # The cap dropped since the request (a teammate's save
                        # was validated): nobody at or over it receives the baton.
                        logger.info(
                            "Relay handoff dropped, target at the cap: team=%s handoff=%s",
                            team.id,
                            handoff_id,
                        )
                        at_cap = True
                        target = None
                if target is not None:
                    assert handoff_id is not None
                    try:
                        flip = await _flip(
                            session_maker,
                            db,
                            room,
                            team,
                            target,
                            handoff_id=handoff_id,
                            graph=graph,
                        )
                    except Exception:
                        # Nothing changed hands. The giver's mod locked its
                        # gates to send this state: the update below tells it
                        # that it still holds the baton.
                        logger.exception(
                            "Relay flip failed: team=%s handoff=%s", team_id, handoff_id
                        )
                elif kept:
                    await db.commit()
        if flip is not None:
            await _after_flip(session_maker, room, flip, graph)
            return
        if pulled is not None:
            await _end_pull(room, pulled, pull_code, team_playing=playing)
        if handoff_id is not None or not holder:
            if at_cap:
                await _refuse(room, participant_id, RelayRefusal.TARGET_AT_CAP)
            await send_relay_updates(
                session_maker, race_id, team_id, graph_json=graph, to=(participant_id,)
            )


def _start_pull(
    session_maker: async_sessionmaker[AsyncSession],
    room: "RaceRoom",
    team: RelayTeam,
    asker: Participant,
    graph: dict[str, Any],
) -> RelayReleaseMessage:
    """Register a pulled release, the holder's state asked for ``asker``, with
    the timer that ends it unanswered, and return the release to send to the
    holder. Under ``room.relay_lock``."""
    # Local import: manager.py imports this module.
    from speedfog_racing.websocket.race.manager import manager

    pending = PendingHandoff(
        handoff_id=uuid.uuid4().hex,
        team_id=team.id,
        giver_id=team.holder_id,
        target_id=asker.id,
        phase="release",
        expires_at=time.monotonic() + RELAY_RELEASE_TIMEOUT_S,
        pulled=True,
    )
    pending.timer = asyncio.create_task(_pull_timeout(session_maker, room, pending, graph))
    # The room outlives its last connection while the pull runs, as for a take.
    pending.timer.add_done_callback(lambda _: manager.drop_room_if_idle(room.race_id))
    _set_pending(room, team.id, pending)
    logger.info(
        "Relay pull asked: team=%s from=%s to=%s handoff=%s",
        team.id,
        team.holder_id,
        asker.id,
        pending.handoff_id,
    )
    return RelayReleaseMessage(
        handoff_id=pending.handoff_id,
        to_name=asker.user.twitch_display_name or asker.user.twitch_username,
        pulled=True,
    )


async def _end_pull(
    room: "RaceRoom",
    pending: PendingHandoff,
    code: RelayRefusal,
    *,
    team_playing: bool,
    from_timer: bool = False,
) -> None:
    """End a pulled release that hands nothing over, under ``room.relay_lock``:
    drop it while it is still the team's (its timer cancelled, unless the timer
    itself ends it), then tell the runner who asked, while their team still
    plays. The one way a pull ends without a flip."""
    if room.relay_pending.get(pending.team_id) is pending:
        if from_timer:
            room.relay_pending.pop(pending.team_id, None)
        else:
            _set_pending(room, pending.team_id, None)
    logger.info(
        "Relay pull ended: team=%s handoff=%s code=%s told=%s",
        pending.team_id,
        pending.handoff_id,
        code,
        team_playing,
    )
    if team_playing:
        await _refuse(room, pending.target_id, code)


async def _pull_timeout(
    session_maker: async_sessionmaker[AsyncSession],
    room: "RaceRoom",
    pending: PendingHandoff,
    graph: dict[str, Any],
) -> None:
    """A pulled release whose holder did not answer in time: its asker hears
    ``holder_unresponsive`` (nothing once the team no longer plays), the holder
    keeps the baton."""
    await asyncio.sleep(RELAY_RELEASE_TIMEOUT_S)
    async with room.relay_lock:
        if room.relay_pending.get(pending.team_id) is not pending:
            return
        try:
            async with session_maker() as db:
                loaded = await _locked_team(db, graph, team_id=pending.team_id)
                playing = loaded is not None and _baton_moves(loaded[0])
        except Exception:
            # The pull still ends: a pulled release never expires by itself,
            # so left in flight it would make every request ``busy``. The
            # asker is told, the team's state unread.
            logger.exception("Relay pull timer failed: team=%s", pending.team_id)
            playing = True
        await _end_pull(
            room,
            pending,
            RelayRefusal.HOLDER_UNRESPONSIVE,
            team_playing=playing,
            from_timer=True,
        )


async def request_take(
    session_maker: async_sessionmaker[AsyncSession],
    room: "RaceRoom",
    participant_id: uuid.UUID,
    *,
    holder_id: str | None = None,
    graph_json: dict[str, Any] | None = None,
) -> None:
    """A teammate asks for the baton: ``relay_take`` with the last stored state
    and the team's IGT when the baton is free and every check passes; a pull
    (``relay_release`` to the holder, marked ``pulled``) when ``holder_id``
    names the holder, who is online; else ``relay_refused``. The nominal holder
    of a free baton may ask too. See ``docs/RELAY.md`` ("Baton") for the order."""
    async with room.relay_lock:
        flip: _Flip | None = None
        release: RelayReleaseMessage | None = None
        giver_id: uuid.UUID | None = None
        stamped = False
        async with session_maker() as db:
            loaded = await _locked_team(db, graph_json, participant_id=participant_id)
            if loaded is None:
                return
            team, graph = loaded
            me = next(m for m in team.members if m.id == participant_id)
            holder_connected = team.holder_id is not None and team.holder_id in room.mods
            if (
                team.holder_id is not None
                and not holder_connected
                and not team.baton_free
                and team.holder_offline_since is None
                and _baton_moves(team)
            ):
                # Its socket is gone but its disconnect not recorded yet (or it
                # never connected): offline since now, the whole wait ahead.
                team.holder_offline_since = datetime.now(UTC)
                await db.commit()
                stamped = True
            refusal: str | None
            free = baton_is_free(team, holder_connected=holder_connected, now=datetime.now(UTC))
            pull = False
            if not _baton_moves(team) or _in_flight(room, team.id):
                refusal = RelayRefusal.BUSY
            elif not free and (
                holder_id is None or not holder_connected or team.holder_id == participant_id
            ):
                refusal = RelayRefusal.HOLDER_ONLINE
            elif not free and holder_id != str(team.holder_id):
                refusal = RelayRefusal.HOLDER_CHANGED
            else:
                pull = not free
                refusal = receive_refusal(
                    me,
                    cap=_cap(team, graph),
                    connected=True,
                    ready=participant_id in room.relay_ready,
                    asking=True,
                )
            if refusal is None and pull:
                release = _start_pull(session_maker, room, team, me, graph)
                giver_id = team.holder_id
            elif refusal is None:
                flip = await _flip(
                    session_maker, db, room, team, me, handoff_id=uuid.uuid4().hex, graph=graph
                )
            race_id, team_id = team.race_id, team.id
        if release is not None and giver_id is not None:
            await room.send_to_mod(giver_id, release.model_dump_json())
            return
        if flip is None:
            if stamped:
                # The wait starts now: the team's mods count it down.
                await send_relay_updates(session_maker, race_id, team_id, graph_json=graph)
            await _refuse(room, participant_id, refusal or RelayRefusal.BUSY)
            return
        await _after_flip(session_maker, room, flip, graph)


async def confirm_taken(
    session_maker: async_sessionmaker[AsyncSession],
    room: "RaceRoom",
    participant_id: uuid.UUID,
    handoff_id: str,
    *,
    graph_json: dict[str, Any] | None = None,
) -> None:
    """The receiver acknowledges the pending take: the handoff is over, the
    team is told and the leaderboard broadcast. Late (the timer had freed the
    baton and nobody took it since), it clears ``baton_free``: the receiver
    plays on. The team's IGT stamp stays the flip's: it is the wrong-save
    guard's wall reference too, and a game whose ack was lost with its socket
    has played on since the take's IGT write (the first report accepted moves
    the stamp)."""
    async with room.relay_lock:
        async with session_maker() as db:
            loaded = await _locked_team(db, graph_json, participant_id=participant_id)
            if loaded is None:
                return
            team, graph = loaded
            pending = room.relay_pending.get(team.id)
            if (
                pending is None
                or pending.phase != "take"
                or pending.handoff_id != handoff_id
                or pending.target_id != participant_id
            ):
                logger.info(
                    "Ignored relay_taken: participant=%s handoff=%s", participant_id, handoff_id
                )
                return
            race_id, team_id = team.race_id, team.id
            essential = team.holder_id == participant_id and team.baton_free
            if essential:
                team.baton_free = False
            node = relay_restart_node(team, graph)
            history = (
                record_relay_take(team.zone_history, node, str(participant_id), team.igt_ms)
                if node is not None
                else None
            )
            if history is not None:
                team.zone_history = history
            if essential:
                await db.commit()
            elif history is not None:
                # The record is a map annotation: its failure must not keep the
                # handoff open (the take would stall the receiver's progress).
                try:
                    await db.commit()
                except Exception:
                    logger.exception(
                        "Relay take record failed: team=%s handoff=%s", team_id, handoff_id
                    )
                    await db.rollback()
                    history = None
            # Forgotten once written: after a failed write the take is still
            # awaited, and the receiver's next relay_taken ends it.
            _set_pending(room, team_id, None)
        logger.info("Relay take acknowledged: team=%s handoff=%s", team_id, handoff_id)
        await send_relay_updates(session_maker, race_id, team_id, graph_json=graph)
        if history is not None:
            from speedfog_racing.websocket.race.manager import manager

            await manager.broadcast_zone_history(race_id, team_id, history)
        await _broadcast_leaderboard(session_maker, race_id, graph)


async def set_ready(
    session_maker: async_sessionmaker[AsyncSession],
    room: "RaceRoom",
    participant_id: uuid.UUID,
    ready: bool,
    *,
    graph_json: dict[str, Any] | None = None,
) -> None:
    """A member's ``relay_ready``: whether its mod waits at the Roundtable Hold with its
    lock raised (``RaceRoom.relay_ready``, read by ``members[].ready`` and by
    the handoff and take checks). The team is told when it changes."""
    async with room.relay_lock:
        if ready == (participant_id in room.relay_ready):
            return
        if ready:
            if participant_id not in room.mods:
                return
            room.relay_ready.add(participant_id)
        else:
            room.relay_ready.discard(participant_id)
        async with session_maker() as db:
            row = (
                await db.execute(
                    select(Participant.race_id, Participant.relay_team_id).where(
                        Participant.id == participant_id
                    )
                )
            ).one_or_none()
        if row is None or row.relay_team_id is None:
            return
        await send_relay_updates(
            session_maker, row.race_id, row.relay_team_id, graph_json=graph_json
        )


async def confirm_bound(
    session_maker: async_sessionmaker[AsyncSession],
    room: "RaceRoom",
    participant_id: uuid.UUID,
    token: int,
    *,
    graph_json: dict[str, Any] | None = None,
) -> None:
    """A member's ``relay_bound``: their mod wrote their token into the save
    their validation proved fresh. Recorded once, for the token drawn for
    them: one UPDATE of the member alone, guarded on a validated save, that
    token and no binding yet, so it needs no team row lock. The member is
    then answered with a ``relay_update`` (its ``bound``); any other
    ``relay_bound`` changes nothing and is answered by nothing."""
    async with room.relay_lock:
        async with session_maker() as db:
            result = await db.execute(
                update(Participant)
                .where(
                    Participant.id == participant_id,
                    Participant.relay_validated.is_(True),
                    Participant.relay_token == token,
                    Participant.relay_bound.is_(False),
                )
                .values(relay_bound=True)
                .returning(Participant.race_id, Participant.relay_team_id)
                .execution_options(synchronize_session=False)
            )
            row = result.one_or_none()
            await db.commit()
        if row is None or row.relay_team_id is None:
            logger.info("Ignored relay_bound: participant=%s", participant_id)
            return
        logger.info("Relay member bound to their save: participant=%s", participant_id)
        await send_relay_updates(
            session_maker,
            row.race_id,
            row.relay_team_id,
            graph_json=graph_json,
            to=(participant_id,),
        )


async def member_connection_changed(
    session_maker: async_sessionmaker[AsyncSession],
    room: "RaceRoom",
    participant_id: uuid.UUID,
    *,
    connected: bool,
    graph_json: dict[str, Any] | None = None,
) -> None:
    """A member's mod connected or disconnected.

    A member still in the race is offline since now, or no longer:
    ``Participant.last_igt_change_at`` holds that stamp on a relay race, for
    the 30 minute inactivity rule. For the holder of a team still in the race,
    ``holder_offline_since`` too (the mods count the 60 s down from
    ``baton_free_in_s``), and a disconnect drops their pending release; a
    holder's disconnect drops the team's fight phase (``note_boss_phase``). A
    receiver whose mod connects while its take awaits its ``relay_taken``
    (``awaiting_take``) gets that ``relay_take`` again, same ``handoff_id``:
    the first one may have died with the old socket, and until it is
    acknowledged nothing they send is heard. The team's mods are told either
    way (``online``, ``holder_online``). After that update, a member still in
    the race who connects, in a team still in it, gets the loot of every boss
    the team killed (``send_team_loot``). The disconnect of a socket a newer
    one replaced changes nothing, and one that finds the member stamped
    offline already keeps that stamp: a socket evicted on a failed send closes
    in the background, so its handler can exit after the member came back on
    another socket and left again, and the wait counts from that departure.
    The team row is locked before the member's row is written, as in every
    relay write to both.
    """
    async with room.relay_lock:
        if connected != (participant_id in room.mods):
            return
        async with session_maker() as db:
            loaded = await _locked_team(db, graph_json, participant_id=participant_id)
            if loaded is None:
                return
            team, graph = loaded
            now = datetime.now(UTC)
            member = next((m for m in team.members if m.id == participant_id), None)
            if member is not None and member.status not in TERMINAL_PARTICIPANT_STATUSES:
                member.last_igt_change_at = None if connected else member.last_igt_change_at or now
            if (
                team.holder_id == participant_id
                and team.status not in TERMINAL_PARTICIPANT_STATUSES
            ):
                team.holder_offline_since = None if connected else team.holder_offline_since or now
            await db.commit()
            race_id, team_id, holder_id = team.race_id, team.id, team.holder_id
        if not connected and holder_id == participant_id:
            # A game that comes back after a crash restarts the fight at its
            # first movement: the phase waits for the holder's next report.
            room.relay_fight_phase.pop(team_id, None)
        pending = room.relay_pending.get(team_id)
        if (
            not connected
            and pending is not None
            and pending.phase == "release"
            and pending.giver_id == participant_id
        ):
            if pending.pulled:
                await _end_pull(room, pending, RelayRefusal.HOLDER_UNRESPONSIVE, team_playing=True)
            else:
                _set_pending(room, team_id, None)
        if (
            connected
            and pending is not None
            and pending.take is not None
            and awaiting_take(room, team_id, participant_id)
        ):
            logger.info(
                "Relay take sent again on reconnect: team=%s handoff=%s",
                team_id,
                pending.handoff_id,
            )
            await room.send_to_mod(participant_id, pending.take.model_dump_json())
        await send_relay_updates(session_maker, race_id, team_id, graph_json=graph)
        if connected and member is not None:
            await send_team_loot(room, team, member, graph)


async def _broadcast_leaderboard(
    session_maker: async_sessionmaker[AsyncSession],
    race_id: uuid.UUID,
    graph: dict[str, Any],
) -> None:
    # Local imports: these modules import this one.
    from speedfog_racing.websocket.race.manager import manager
    from speedfog_racing.websocket.race.mod import _load_race_with_participants

    async with session_maker() as db:
        race = await _load_race_with_participants(db, race_id)
    if race is not None:
        await manager.broadcast_leaderboard(
            race_id, leaderboard_entries(race, graph), graph_json=graph
        )


# ---------------------------------------------------------------------------
# Lifecycle: a member or a team going out
# ---------------------------------------------------------------------------
@asynccontextmanager
async def relay_section(race_id: uuid.UUID) -> AsyncIterator[None]:
    """The baton discipline for a caller without a mod handler (a REST route, a
    background loop): hold the race room's ``relay_lock`` when the race has a
    room. Without a room nobody is connected: no handoff is in flight (they
    live in the room) and there is nobody to tell, so the team row lock alone
    orders the write; a mod connecting meanwhile waits on that row lock in its
    own operations. No room is created: nothing would drop it."""
    from speedfog_racing.websocket.race.manager import manager

    room = manager.get_room(race_id)
    if room is None:
        yield
        return
    async with room.relay_lock:
        yield


@dataclass(frozen=True)
class RelayOut:
    """What ``member_out`` committed: ``member_id`` went out of ``team_id``
    (None: the team went out with nobody leaving it), and whether the team is
    out now."""

    team_id: uuid.UUID
    member_id: uuid.UUID | None
    team_out: bool


# Decides on the locked team: the member moved out with whether the team, still
# in the race until then, went out (``apply_member_out``), ``(None, True)`` for a
# team put out on its own, or None to change nothing.
OutChange = Callable[[RelayTeam], "tuple[Participant | None, bool] | None"]


async def member_out(
    session_maker: async_sessionmaker[AsyncSession],
    race_id: uuid.UUID,
    change: OutChange,
    *,
    participant_id: uuid.UUID | None = None,
    team_id: uuid.UUID | None = None,
    member_line: tuple[ChatChannel, str] | None = None,
) -> RelayOut | None:
    """Take a member, or a team, out of a relay race, with the baton
    discipline: ``relay_section``, then the team row lock (``team_for_update``,
    the team found through ``participant_id`` or by ``team_id``), the decision
    in that one session on rows read under the locks, the sends after it.

    ``change`` decides (see ``OutChange``). The chat lines go in the same
    commit: ``member_line`` (a channel and a text whose ``{name}`` is the
    member's display name) and, for a team that was still in the race and
    went out while the race runs, ``{team name} is out.`` on the public
    channel. After the commit, ``after_member_out``, then the lines
    are broadcast. Every member row it writes is written once the team row is
    locked, the order of the progress commits and of ``finish_team``. None when
    nothing changed.
    """
    from speedfog_racing.websocket.race.manager import manager

    async with relay_section(race_id):
        lines: list[tuple[ChatChannel, str]] = []
        async with session_maker() as db:
            statement = team_for_update(participant_id=participant_id, team_id=team_id)
            team = (await db.execute(statement)).scalar_one_or_none()
            decided = change(team) if team is not None else None
            if team is None or decided is None:
                return None
            member, team_out = decided
            if member is not None and member_line is not None:
                channel, text = member_line
                name = member.user.twitch_display_name or member.user.twitch_username
                message = await persist_system_chat(db, race_id, channel, text.format(name=name))
                lines.append((channel, message))
            if team_out and team.race.status == RaceStatus.RUNNING:
                message = await persist_system_chat(
                    db, race_id, ChatChannel.PUBLIC, f"{team.name} is out."
                )
                lines.append((ChatChannel.PUBLIC, message))
            race = team.race
            out = RelayOut(team.id, member.id if member is not None else None, team_out)
            await db.commit()
        logger.info(
            "Relay member out: race=%s team=%s member=%s team_out=%s",
            race_id,
            out.team_id,
            out.member_id,
            out.team_out,
        )
        await after_member_out(session_maker, race_id, out.team_id)
        room = manager.get_room(race_id)
        if room is not None:
            for channel, message in lines:
                if channel == ChatChannel.PARTICIPANTS:
                    await room.broadcast_chat_participants(message)
                else:
                    await room.broadcast_chat_public(message, race)
    return out


async def take_member_out(
    session_maker: async_sessionmaker[AsyncSession],
    race_id: uuid.UUID,
    participant_id: uuid.UUID,
    out: Callable[[RelayTeam, Participant], bool],
    *,
    member_line: tuple[ChatChannel, str] | None = None,
    disqualify_team: bool = False,
) -> RelayOut | None:
    """``member_out`` for one member: ``out`` moves them, read under the locks,
    to ABANDONED or DISQUALIFIED (False: it declines, nothing is written), then
    ``apply_member_out`` frees the baton they held and puts the team out when
    it must: DISQUALIFIED when ``disqualify_team``, whatever the member's own
    status, otherwise ABANDONED once no member is left in.
    A member already out before (a disqualification after an abandon) keeps
    the snapshot of their row taken when they went out."""

    def change(team: RelayTeam) -> tuple[Participant | None, bool] | None:
        member = next((m for m in team.members if m.id == participant_id), None)
        if member is None:
            return None
        was_active = is_active_member(member)
        if not out(team, member):
            return None
        return member, apply_member_out(
            team, team.members, member, disqualified=disqualify_team, snapshot=was_active
        )

    return await member_out(
        session_maker, race_id, change, participant_id=participant_id, member_line=member_line
    )


async def after_member_out(
    session_maker: async_sessionmaker[AsyncSession],
    race_id: uuid.UUID,
    team_id: uuid.UUID,
) -> None:
    """What follows a member (or their team) going out, once committed, still
    under ``relay_section``.

    A handoff in flight that names someone out is dropped: a release whose
    giver or target is out, a take whose receiver is out (its timer
    cancelled; the baton they held is already free), any handoff of a team
    that is out. The team's members who are out get the public chat
    (``set_participant_status``), and its mods a ``relay_update``: cap,
    ``gates_locked``, holder, ``team_status``. Nothing to do without a room.
    """
    from speedfog_racing.websocket.race.manager import manager

    room = manager.get_room(race_id)
    if room is None:
        return
    async with session_maker() as db:
        graph = await _race_graph(db, race_id)
        row = await load_relay_row(db, team_id, graph)
    if row is None or graph is None:
        return
    out = {m.id for m in row.members if not is_active_member(m)}
    pending = room.relay_pending.get(team_id)
    if pending is not None and (
        row.team.status in TERMINAL_PARTICIPANT_STATUSES
        or pending.target_id in out
        or (pending.phase == "release" and pending.giver_id in out)
    ):
        logger.info("Relay handoff dropped: team=%s handoff=%s", team_id, pending.handoff_id)
        if pending.pulled and pending.phase == "release":
            await _end_pull(
                room,
                pending,
                RelayRefusal.HOLDER_UNRESPONSIVE,
                team_playing=row.team.status not in TERMINAL_PARTICIPANT_STATUSES
                and pending.target_id not in out,
            )
        else:
            _set_pending(room, team_id, None)
    for member in row.members:
        if member.status in TERMINAL_PARTICIPANT_STATUSES:
            room.set_participant_status(member.user_id, member.status)
    await send_row_relay_updates(room, row, graph)


async def stamp_offline_runners(session_maker: async_sessionmaker[AsyncSession]) -> None:
    """At server start no mod is connected: on every running relay race, the
    holder of a team still in the race with no offline stamp is offline from
    now (the 60 s wait starts; an absent holder would otherwise keep the baton
    for good), and so is every PLAYING member with no stamp (the 30 minute
    inactivity rule). Teams before members, in one transaction."""
    now = datetime.now(UTC)
    running = select(Race.id).where(
        Race.status == RaceStatus.RUNNING, Race.relay_team_size.is_not(None)
    )
    async with session_maker() as db:
        teams = await db.execute(
            update(RelayTeam)
            .where(
                RelayTeam.race_id.in_(running),
                RelayTeam.status.in_((ParticipantStatus.READY, ParticipantStatus.PLAYING)),
                RelayTeam.holder_id.is_not(None),
                RelayTeam.holder_offline_since.is_(None),
            )
            .values(holder_offline_since=now)
            .execution_options(synchronize_session=False)
        )
        members = await db.execute(
            update(Participant)
            .where(
                Participant.race_id.in_(running),
                Participant.status == ParticipantStatus.PLAYING,
                Participant.last_igt_change_at.is_(None),
            )
            .values(last_igt_change_at=now)
            .execution_options(synchronize_session=False)
        )
        await db.commit()
    holders, runners = teams.rowcount, members.rowcount  # type: ignore[attr-defined]
    if holders or runners:
        logger.info(
            "Relay runners offline since the server start: holders=%d members=%d",
            holders,
            runners,
        )


def _stamp_is_wrong(stamp: datetime | None, *, connected: bool, timed: bool) -> bool:
    """Whether an offline stamp disagrees with the runner's socket: one left on
    a connected runner, or none on an absent runner whose absence is ``timed``."""
    return stamp is not None if connected else timed and stamp is None


async def sync_offline_stamps(session_maker: async_sessionmaker[AsyncSession]) -> None:
    """At each pass of the inactivity monitor: on every running relay race, the
    offline stamps of the teams still in the race are brought back in line
    with the sockets, for what the connection hooks missed
    (``member_connection_changed`` refused by the database, or never called:
    a socket evicted on a failed send whose room went before its handler
    exited).

    - A member in the race whose mod is connected carries no stamp, and
      neither does their team when they hold its baton. A stamp left there
      would be kept by their next departure, and count from long before it.
    - A PLAYING member whose mod is absent, with no stamp, is offline from
      now, and so is an absent holder (a free baton excepted: nobody waits for
      it), as at a server start (``stamp_offline_runners``). The team's mods
      are told when the holder's stamp changed: they count the 60 s down.

    The teams are found without a lock; each one that needs a change is read
    again and written under the baton's locks, the sockets being read once
    its row is held: a mod connecting meanwhile waits on that row in its own
    hook, which then has the last word. A team that fails is logged and
    skipped.
    """
    from speedfog_racing.websocket.race.manager import manager

    def online(race_id: uuid.UUID) -> Collection[uuid.UUID]:
        room = manager.get_room(race_id)
        return room.mods if room is not None else ()

    in_race = (ParticipantStatus.READY, ParticipantStatus.PLAYING)
    async with session_maker() as db:
        rows = (
            await db.execute(
                select(
                    RelayTeam.race_id,
                    RelayTeam.id,
                    RelayTeam.holder_id,
                    RelayTeam.baton_free,
                    RelayTeam.holder_offline_since,
                    Participant.id,
                    Participant.status,
                    Participant.last_igt_change_at,
                )
                .join(Race, Race.id == RelayTeam.race_id)
                .join(Participant, Participant.relay_team_id == RelayTeam.id)
                .where(
                    Race.status == RaceStatus.RUNNING,
                    RelayTeam.status.in_(in_race),
                    Participant.status.not_in(TERMINAL_PARTICIPANT_STATUSES),
                )
            )
        ).all()
    wrong: dict[uuid.UUID, uuid.UUID] = {}
    for race_id, team_id, holder_id, baton_free, holder_since, member_id, status, since in rows:
        here = member_id in online(race_id)
        if _stamp_is_wrong(since, connected=here, timed=status == ParticipantStatus.PLAYING) or (
            holder_id == member_id
            and _stamp_is_wrong(holder_since, connected=here, timed=not baton_free)
        ):
            wrong[team_id] = race_id

    for team_id, race_id in wrong.items():
        try:
            await _sync_team_stamps(session_maker, race_id, team_id, online)
        except Exception:
            logger.exception("Relay offline stamps not set right: team=%s", team_id)


async def _sync_team_stamps(
    session_maker: async_sessionmaker[AsyncSession],
    race_id: uuid.UUID,
    team_id: uuid.UUID,
    online: Callable[[uuid.UUID], Collection[uuid.UUID]],
) -> None:
    """``sync_offline_stamps`` for one team, under the baton's locks."""
    async with relay_section(race_id):
        changed = holder_changed = False
        async with session_maker() as db:
            team = (await db.execute(team_for_update(team_id=team_id))).scalar_one_or_none()
            if (
                team is None
                or team.race.status != RaceStatus.RUNNING
                or team.status not in (ParticipantStatus.READY, ParticipantStatus.PLAYING)
            ):
                return
            # Read once the row is held: see ``sync_offline_stamps``.
            connected = online(race_id)
            now = datetime.now(UTC)
            for member in team.members:
                if member.status in TERMINAL_PARTICIPANT_STATUSES:
                    continue
                here = member.id in connected
                if _stamp_is_wrong(
                    member.last_igt_change_at,
                    connected=here,
                    timed=member.status == ParticipantStatus.PLAYING,
                ):
                    member.last_igt_change_at = None if here else now
                    changed = True
                if team.holder_id == member.id and _stamp_is_wrong(
                    team.holder_offline_since, connected=here, timed=not team.baton_free
                ):
                    team.holder_offline_since = None if here else now
                    changed = holder_changed = True
            if changed:
                await db.commit()
        if changed:
            logger.info("Relay offline stamps set right: team=%s", team_id)
        if holder_changed:
            await send_relay_updates(session_maker, race_id, team_id)
