"""Relay boss music: the seed's table (graph.json 4.20, ``relay.music``), and
the flags each member's ``RelayInfo`` lists while the team's holder fights."""

from datetime import UTC, datetime
from typing import Any
from uuid import UUID

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from speedfog_racing.models import Participant, ParticipantStatus, RelayTeam
from speedfog_racing.services import relay as relay_service
from speedfog_racing.services.relay import (
    FightPhase,
    relay_flags,
    relay_music,
    relay_music_problem,
    seed_has_relay,
    team_fight,
)
from speedfog_racing.websocket.race.manager import manager
from speedfog_racing.websocket.race.relay import build_relay_info
from speedfog_racing.websocket.schemas import RelayInfo
from tests import test_integration as _integration
from tests.relay_fixtures import (
    BOSS_FLAG,
    BOSS_NODE,
    FINAL_BOSS_FLAG,
    FINAL_HEAT_UP_FLAGS,
    FINAL_MUSIC_FLAG,
    FINAL_NODE,
    FOG_FLAG,
    HEAT_FLAGS,
    HEAT_UP_FLAG,
    MUSIC_FLAG,
    PLAIN_NODE,
    PROGRESS_TOTAL_LAYERS,
    RELAY_BLOCK,
    SECOND_FOG_FLAG,
    START_GRACE,
    START_NODE,
    THIRD_FOG_FLAG,
    RelayModClient,
    barrier,
    make_receiver,
    member_view,
    pass_gate,
    progress_graph,
    setup_relay_race,
    started_mods,
)
from tests.test_relay_baton import _hand_off, _taken
from tests.test_relay_protocol import _member, _team

integration_db = _integration.integration_db
integration_client = _integration.integration_client

_HEAT = [1050292900, 1050292901]
# Godrick's grace: its zone (the graces mapping's) is BOSS_NODE's, so a zone
# query naming it resolves to BOSS_NODE.
_BOSS_GRACE = 10002950


def _music(boss: dict) -> dict:
    return {"heat_flags": _HEAT, "bosses": {"10000800": boss}}


def test_the_music_table_reads_the_bosses_by_defeat_flag():
    music = relay_music({"relay": RELAY_BLOCK})
    assert music is not None
    assert music.bosses[BOSS_FLAG].flag == MUSIC_FLAG
    assert music.bosses[FINAL_BOSS_FLAG].heat_up_flags == FINAL_HEAT_UP_FLAGS
    assert music.heat_flags == HEAT_FLAGS


def test_a_relay_block_without_music_is_still_a_relay_seed():
    block = {k: v for k, v in RELAY_BLOCK.items() if k != "music"}
    assert seed_has_relay({"relay": block}) is True
    assert relay_music({"relay": block}) is None
    assert relay_music_problem({"relay": block}) is None
    assert relay_music({}) is None
    assert relay_music_problem({}) is None


def test_a_boss_without_heat_up_flags_is_valid():
    graph = {"relay": {**RELAY_BLOCK, "music": _music({"flag": 1050292000, "heat_up_flags": []})}}
    music = relay_music(graph)
    assert music is not None
    assert music.bosses[BOSS_FLAG].heat_up_flags == []
    assert relay_music_problem(graph) is None


@pytest.mark.parametrize(
    "music",
    [
        "x",
        {"heat_flags": [1050292900], "bosses": {}},
        {"heat_flags": [1050292900, 1050297901], "bosses": {}},  # a heat flag of another category
        {"heat_flags": [1050292900, True], "bosses": {}},
        _music({"flag": 1050297000, "heat_up_flags": []}),
        _music({"flag": 1050292000, "heat_up_flags": [1, 2, 3]}),
        _music({"flag": 1050292000, "heat_up_flags": [0]}),
        _music({"flag": 1050292000, "heat_up_flags": [2**32]}),
        _music({"flag": 1050292000, "heat_up_flags": [True]}),
        _music({"flag": True, "heat_up_flags": []}),
        {"heat_flags": _HEAT, "bosses": {"boss": {"flag": 1050292000, "heat_up_flags": []}}},
        {"heat_flags": _HEAT, "bosses": {"0": {"flag": 1050292000, "heat_up_flags": []}}},
        {"heat_flags": _HEAT, "bosses": {"-5": {"flag": 1050292000, "heat_up_flags": []}}},
        {"heat_flags": _HEAT, "bosses": {" 5": {"flag": 1050292000, "heat_up_flags": []}}},
    ],
)
def test_a_malformed_music_table_is_read_as_absent_and_named(music):
    graph = {"relay": {**RELAY_BLOCK, "music": music}}
    assert relay_music(graph) is None
    assert relay_music_problem(graph)
    assert seed_has_relay(graph) is True


# --- The fight, and what each member is told ---

NOW = datetime(2026, 12, 2, 20, 0, tzinfo=UTC)
GRAPH = progress_graph()


def _fighting(holder: Participant, **fields: Any) -> RelayTeam:
    """A team whose connected holder stands in BOSS_NODE, its boss alive."""
    return _team(
        **{
            "holder_id": holder.id,
            "current_zone": BOSS_NODE,
            "zone_history": [{"node_id": START_NODE}, {"node_id": BOSS_NODE}],
            **fields,
        }
    )


def _info(
    team: RelayTeam,
    members: list[Participant],
    me: Participant,
    *,
    graph: dict[str, Any] = GRAPH,
    connected: set[Any] | None = None,
    take_awaited: bool = False,
    stored_phase: FightPhase | None = None,
) -> RelayInfo:
    flags = relay_flags(graph)
    assert flags is not None
    return build_relay_info(
        team,
        members,
        me,
        total_layers=PROGRESS_TOTAL_LAYERS,
        flags=flags,
        connected={m.id for m in members} if connected is None else connected,
        ready=(),
        now=NOW,
        graph_json=graph,
        take_awaited=take_awaited,
        stored_phase=stored_phase,
    )


def _lists(info: RelayInfo) -> tuple[list[int], list[int]]:
    return info.music_flags, info.music_watch_flags


def test_a_waiting_member_holds_up_the_flag_of_the_boss_being_fought():
    holder, mate = _member("h"), _member("w")
    team = _fighting(holder)
    assert _lists(_info(team, [holder, mate], mate)) == ([MUSIC_FLAG], [])
    assert _lists(_info(team, [holder, mate], holder)) == ([], [HEAT_UP_FLAG])


@pytest.mark.parametrize(
    "change",
    [
        {"status": ParticipantStatus.READY},
        {"status": ParticipantStatus.FINISHED},
        {"baton_free": True},
        {"holder_id": None},
        {"current_zone": PLAIN_NODE},
        {"current_zone": None},
        {
            "zone_history": [
                {"node_id": START_NODE},
                {"node_id": BOSS_NODE, "boss_kill_igt_ms": 40_000},
            ]
        },
    ],
)
def test_no_fight_no_flag(change):
    holder, mate = _member("h"), _member("w")
    team = _fighting(holder, **change)
    for me in (holder, mate):
        assert _lists(_info(team, [holder, mate], me)) == ([], [])


def test_no_flag_while_the_holder_is_offline_or_a_take_is_awaited():
    holder, mate = _member("h"), _member("w")
    team = _fighting(holder)
    assert _lists(_info(team, [holder, mate], mate, connected={mate.id})) == ([], [])
    for me in (holder, mate):
        assert _lists(_info(team, [holder, mate], me, take_awaited=True)) == ([], [])


@pytest.mark.parametrize("status", [ParticipantStatus.ABANDONED, ParticipantStatus.DISQUALIFIED])
def test_a_member_out_holds_up_nothing_while_the_team_fights(status):
    holder, mate, out = _member("h"), _member("w"), _member("o", status=status)
    team = _fighting(holder)
    assert _lists(_info(team, [holder, mate, out], out)) == ([], [])
    assert _lists(_info(team, [holder, mate, out], mate)) == ([MUSIC_FLAG], [])


@pytest.mark.parametrize(
    "music",
    [
        None,  # a seed built before the table
        "x",  # a table that does not validate
        {"heat_flags": _HEAT, "bosses": {}},  # no music found for this boss
    ],
)
def test_a_seed_without_music_lists_nothing(music):
    graph = progress_graph()
    if music is None:
        del graph["relay"]["music"]
    else:
        graph["relay"]["music"] = music
    holder, mate = _member("h"), _member("w")
    team = _fighting(holder)
    for me in (holder, mate):
        assert _lists(_info(team, [holder, mate], me, graph=graph)) == ([], [])


def test_the_stored_phase_adds_the_heat_flags_in_order():
    holder, mate = _member("h"), _member("w")
    team = _fighting(holder)
    phase = FightPhase(defeat_flag=BOSS_FLAG, holder_id=holder.id, phase=1)
    assert _info(team, [holder, mate], mate, stored_phase=phase).music_flags == [
        MUSIC_FLAG,
        HEAT_FLAGS[0],
    ]

    team.current_zone = FINAL_NODE
    for value, heat in ((0, []), (1, [HEAT_FLAGS[0]]), (2, list(HEAT_FLAGS))):
        phase = FightPhase(defeat_flag=FINAL_BOSS_FLAG, holder_id=holder.id, phase=value)
        info = _info(team, [holder, mate], mate, stored_phase=phase)
        assert info.music_flags == [FINAL_MUSIC_FLAG, *heat], value
        # The holder reads the boss's own flags, whatever the phase.
        holder_info = _info(team, [holder, mate], holder, stored_phase=phase)
        assert _lists(holder_info) == ([], FINAL_HEAT_UP_FLAGS)


def test_a_phase_of_another_fight_or_another_holder_counts_for_nothing():
    holder, mate = _member("h"), _member("w")
    team = _fighting(holder)
    for stored in (
        FightPhase(defeat_flag=FINAL_BOSS_FLAG, holder_id=holder.id, phase=1),
        FightPhase(defeat_flag=BOSS_FLAG, holder_id=mate.id, phase=1),
    ):
        assert _info(team, [holder, mate], mate, stored_phase=stored).music_flags == [MUSIC_FLAG]


@pytest.mark.parametrize(
    "heat_up_flags,phase,heat",
    [
        ([HEAT_UP_FLAG], 2, [HEAT_FLAGS[0]]),  # one heat up: never the second heat flag
        ([], 1, []),  # a fight of one movement
        ([HEAT_UP_FLAG], -1, []),  # below the first movement
    ],
)
def test_a_phase_out_of_the_boss_s_heat_up_flags_is_clamped(heat_up_flags, phase, heat):
    graph = progress_graph()
    graph["relay"]["music"] = {
        "heat_flags": _HEAT,
        "bosses": {str(BOSS_FLAG): {"flag": MUSIC_FLAG, "heat_up_flags": heat_up_flags}},
    }
    holder, mate = _member("h"), _member("w")
    team = _fighting(holder)
    stored = FightPhase(defeat_flag=BOSS_FLAG, holder_id=holder.id, phase=phase)
    info = _info(team, [holder, mate], mate, graph=graph, stored_phase=stored)
    assert info.music_flags == [MUSIC_FLAG, *heat]


@pytest.mark.parametrize(
    "change",
    [
        {"status": ParticipantStatus.READY},
        {"baton_free": True},
        {"current_zone": PLAIN_NODE},
        {"zone_history": [{"node_id": BOSS_NODE, "boss_kill_igt_ms": 40_000}]},
    ],
)
def test_the_music_table_is_read_only_while_a_holder_stands_in_an_undefeated_boss_node(
    monkeypatch, change
):
    reads: list[object] = []

    def counted(graph_json):
        reads.append(graph_json)
        return relay_music(graph_json)

    monkeypatch.setattr(relay_service, "relay_music", counted)
    holder = _member("h")
    kwargs = {"holder_connected": True, "take_awaited": False}
    assert team_fight(_fighting(holder, **change), GRAPH, **kwargs) is None
    assert reads == []
    assert team_fight(_fighting(holder), GRAPH, **kwargs) is not None
    assert len(reads) == 1


# --- Through the sockets ---


@pytest.fixture
def relay_race(integration_db, integration_client):
    return setup_relay_race(integration_db)


@pytest.fixture
def mods(integration_client, relay_race):
    yield from started_mods(integration_client, relay_race)


def _pid(relay_race: dict[str, Any], member: int) -> str:
    """A member of the first team: 0 its holder, 1 its waiting runner."""
    pid: str = relay_race["teams"][0]["members"][member]["participant_id"]
    return pid


def _reconnect(
    client: Any, relay_race: dict[str, Any], mods: dict[str, RelayModClient], pid: str
) -> dict[str, Any]:
    """The member's mod leaves and connects again; its ``auth_ok``."""
    mods[pid].disconnect()
    mods[pid].close()
    token = next(
        m["mod_token"] for m in relay_race["teams"][0]["members"] if m["participant_id"] == pid
    )
    mods[pid] = RelayModClient.connect(client, relay_race["race_id"], token, pid)
    auth = mods[pid].auth(protocol_version="1.19")
    assert auth["type"] == "auth_ok"
    return auth


def _at_zones(holder_id: str, zones: int):
    """The ``relay_update`` that counts the holder's ``zones``-th zone."""
    return lambda m: member_view(m, holder_id)["zones"] == zones


def test_the_gate_into_a_boss_node_starts_the_music_and_the_kill_stops_it(relay_race, mods):
    holder_id, mate_id = _pid(relay_race, 0), _pid(relay_race, 1)
    holder, mate = mods[holder_id], mods[mate_id]

    # Into BOSS_NODE: leaving the start counts a zone. The gate's relay_update
    # comes before its zone_update.
    holder.send_event_flag(FOG_FLAG, igt_ms=20_000, message_id=1)
    gate = mate.receive_until("relay_update", _at_zones(holder_id, 1))
    # Nothing played on the start node.
    assert all(m["relay"]["music_flags"] == [] for m in mate.skipped if m["type"] == "relay_update")
    assert (gate["relay"]["music_flags"], gate["relay"]["music_watch_flags"]) == ([MUSIC_FLAG], [])
    held = holder.receive_until("relay_update", _at_zones(holder_id, 1))
    assert (held["relay"]["music_flags"], held["relay"]["music_watch_flags"]) == (
        [],
        [HEAT_UP_FLAG],
    )

    holder.send_event_flag(BOSS_FLAG, igt_ms=40_000, message_id=2)  # the kill counts one more
    kill = mate.receive_until("relay_update", _at_zones(holder_id, 2))
    assert kill["relay"]["music_flags"] == []
    held = holder.receive_until("relay_update", _at_zones(holder_id, 2))
    assert held["relay"]["music_watch_flags"] == []


def test_a_holder_gone_offline_stops_the_music_and_its_return_restarts_it(
    integration_client, relay_race, mods
):
    holder_id, mate_id = _pid(relay_race, 0), _pid(relay_race, 1)
    mate = mods[mate_id]
    pass_gate(mods[holder_id], FOG_FLAG, 20_000, 1)
    assert mate.receive_until("relay_update", _at_zones(holder_id, 1))["relay"]["music_flags"]

    mods[holder_id].disconnect()
    gone = mate.receive_until("relay_update", lambda m: not m["relay"]["holder_online"])
    assert gone["relay"]["music_flags"] == []

    auth = _reconnect(integration_client, relay_race, mods, holder_id)
    assert auth["relay"]["music_watch_flags"] == [HEAT_UP_FLAG]
    back = mate.receive_until("relay_update", lambda m: m["relay"]["holder_online"])
    assert back["relay"]["music_flags"] == [MUSIC_FLAG]


def test_auth_ok_lists_the_flags_of_a_fight_already_on(integration_client, relay_race, mods):
    holder_id, mate_id = _pid(relay_race, 0), _pid(relay_race, 1)
    pass_gate(mods[holder_id], FOG_FLAG, 20_000, 1)

    auth = _reconnect(integration_client, relay_race, mods, mate_id)
    assert (auth["relay"]["music_flags"], auth["relay"]["music_watch_flags"]) == ([MUSIC_FLAG], [])


def test_a_handoff_in_a_boss_node_is_silent_until_the_receiver_has_taken(
    integration_client, relay_race, mods
):
    giver_id, receiver_id = _pid(relay_race, 0), _pid(relay_race, 1)
    giver, receiver = mods[giver_id], mods[receiver_id]
    pass_gate(giver, FOG_FLAG, 20_000, 1)
    make_receiver(receiver)

    take = _hand_off(giver, receiver)
    flip = giver.receive_until("relay_update", lambda m: m["relay"]["holder_id"] == receiver_id)
    assert (flip["relay"]["role"], flip["relay"]["music_flags"]) == ("waiting", [])
    # A connection while the take is awaited reads no fight either.
    assert _reconnect(integration_client, relay_race, mods, giver_id)["relay"]["music_flags"] == []

    _taken(receiver, take)
    on = mods[giver_id].receive_until("relay_update", lambda m: m["relay"]["music_flags"])
    assert on["relay"]["music_flags"] == [MUSIC_FLAG]
    # The connection's own update, sent while the take was awaited, listed none.
    skipped = [m for m in mods[giver_id].skipped if m["type"] == "relay_update"]
    assert skipped and all(m["relay"]["music_flags"] == [] for m in skipped)


# --- The fight's phase (status_update.boss_phase) ---


def _report(mod: RelayModClient, igt_ms: int = 20_000, **fields: Any) -> None:
    """A ``status_update`` carrying ``fields`` (a ``boss_phase``, or none): the
    test client's own has no phase. The default IGT is the gate's."""
    mod.send({"type": "status_update", "igt_ms": igt_ms, "death_count": 0, **fields})


def _fighting_mods(
    relay_race: dict[str, Any], mods: dict[str, RelayModClient]
) -> tuple[RelayModClient, RelayModClient]:
    """The first team's holder in BOSS_NODE and its waiting runner, validated
    and ready, past the gate's ``relay_update`` that started the music."""
    holder, mate = mods[_pid(relay_race, 0)], mods[_pid(relay_race, 1)]
    make_receiver(mate)
    pass_gate(holder, FOG_FLAG, 20_000, 1)
    mate.receive_until("relay_update", lambda m: m["relay"]["music_flags"] == [MUSIC_FLAG])
    return holder, mate


def _next_music(mod: RelayModClient) -> list[int]:
    """The ``music_flags`` of the next ``relay_update`` ``mod`` receives."""
    flags: list[int] = mod.receive_until("relay_update")["relay"]["music_flags"]
    return flags


def _no_update_since(holder: RelayModClient, mate: RelayModClient) -> bool:
    """Whether what ``holder`` sent so far brought ``mate`` no ``relay_update``
    since ``mate``'s last receive: once the server has handled it, sends to the
    team included, ``mate``'s barrier comes after any such update."""
    barrier(holder)
    barrier(mate)
    return not [m for m in mate.skipped if m["type"] == "relay_update"]


def _stored_phase(relay_race: dict[str, Any]) -> FightPhase | None:
    """The first team's phase in the room's memory. Read once the server
    handled the report (its update received, or a barrier)."""
    room = manager.get_room(UUID(relay_race["race_id"]))
    assert room is not None
    return room.relay_fight_phase.get(UUID(relay_race["teams"][0]["id"]))


def test_the_holder_s_phase_reaches_the_waiting_runner_once(relay_race, mods):
    holder, mate = _fighting_mods(relay_race, mods)

    _report(holder, boss_phase=1)
    assert _next_music(mate) == [MUSIC_FLAG, HEAT_FLAGS[0]]

    _report(holder, boss_phase=1)
    assert _no_update_since(holder, mate)


def test_a_report_without_a_phase_brings_the_first_movement_back(relay_race, mods):
    # A 1.19 holder never sends one; a 1.20 holder leaves it out at 0.
    holder, mate = _fighting_mods(relay_race, mods)
    _report(holder, boss_phase=1)
    assert _next_music(mate) == [MUSIC_FLAG, HEAT_FLAGS[0]]

    _report(holder)
    assert _next_music(mate) == [MUSIC_FLAG]
    # The first movement keeps nothing: the reports that follow read nothing.
    assert _stored_phase(relay_race) is None


@pytest.mark.parametrize("raw", [True, "2", -1, 1.5, None])
def test_a_phase_that_is_no_small_integer_counts_as_none(relay_race, mods, raw):
    holder, mate = _fighting_mods(relay_race, mods)
    _report(holder, boss_phase=1)
    assert _next_music(mate) == [MUSIC_FLAG, HEAT_FLAGS[0]]

    _report(holder, igt_ms=21_000, boss_phase=raw)
    assert _next_music(mate) == [MUSIC_FLAG]
    assert _stored_phase(relay_race) is None
    # The rest of the report still reached the team.
    holder.receive_until("player_update", lambda m: m["player"]["igt_ms"] == 21_000)


def test_an_ordinary_holder_report_reads_nothing_more(relay_race, mods, monkeypatch):
    holder, mate = _fighting_mods(relay_race, mods)
    refreshed: list[str] = []
    refresh = AsyncSession.refresh

    async def counted(self: AsyncSession, instance: object, *args: Any, **kwargs: Any) -> None:
        if isinstance(instance, RelayTeam):
            refreshed.append(str(instance.id))
        await refresh(self, instance, *args, **kwargs)

    monkeypatch.setattr(AsyncSession, "refresh", counted)
    # No phase and none stored: nothing to decide, the gate's light read only.
    _report(holder)
    barrier(holder)
    assert refreshed == []

    _report(holder, boss_phase=1)
    assert _next_music(mate) == [MUSIC_FLAG, HEAT_FLAGS[0]]
    assert len(refreshed) == 1
    # A phase stored: the next report is read, and its first movement drops it.
    _report(holder)
    assert _next_music(mate) == [MUSIC_FLAG]
    _report(holder)
    barrier(holder)
    assert len(refreshed) == 2


def test_a_phase_above_the_boss_s_heat_up_flags_is_capped(relay_race, mods):
    # BOSS_NODE's boss has one heat-up flag: its fight has two movements.
    holder, mate = _fighting_mods(relay_race, mods)
    _report(holder, boss_phase=2)
    assert _next_music(mate) == [MUSIC_FLAG, HEAT_FLAGS[0]]

    # Capped, 2 was the same phase as 1.
    _report(holder, boss_phase=1)
    assert _no_update_since(holder, mate)


def test_a_waiting_member_s_phase_is_ignored(relay_race, mods):
    holder, mate = _fighting_mods(relay_race, mods)
    _report(mate, igt_ms=3_000, boss_phase=1)
    barrier(mate)
    assert not [m for m in mate.skipped if m["type"] == "relay_update"]

    # Nor is a receiver's while its take is awaited: it is heard as a waiting
    # runner, so its game's flags never become the fight's phase.
    take = _hand_off(holder, mate)
    _report(mate, igt_ms=3_000, boss_phase=1)
    _taken(mate, take)
    on = holder.receive_until("relay_update", lambda m: m["relay"]["music_flags"])
    assert on["relay"]["music_flags"] == [MUSIC_FLAG]


def test_the_phase_does_not_outlive_its_fight(relay_race, mods):
    holder_id = _pid(relay_race, 0)
    holder, mate = _fighting_mods(relay_race, mods)
    _report(holder, boss_phase=1)
    assert _next_music(mate) == [MUSIC_FLAG, HEAT_FLAGS[0]]

    holder.send_event_flag(BOSS_FLAG, igt_ms=40_000, message_id=2)
    kill = mate.receive_until("relay_update", _at_zones(holder_id, 2))
    assert kill["relay"]["music_flags"] == []
    # The holder's next report, with no phase, finds no fight: the phase is
    # dropped.
    _report(holder, igt_ms=40_000)
    barrier(holder)
    assert _stored_phase(relay_race) is None

    pass_gate(holder, SECOND_FOG_FLAG, 60_000, 3)
    pass_gate(holder, THIRD_FOG_FLAG, 80_000, 4)
    final = mate.receive_until("relay_update", lambda m: m["relay"]["music_flags"])
    assert final["relay"]["music_flags"] == [FINAL_MUSIC_FLAG]


def test_a_phase_left_by_the_last_fight_counts_for_nothing_in_the_next(relay_race, mods):
    holder, mate = _fighting_mods(relay_race, mods)
    _report(holder, boss_phase=1)
    assert _next_music(mate) == [MUSIC_FLAG, HEAT_FLAGS[0]]

    # No report from the kill to the final boss: the phase read in the first
    # fight is still the room's, tied to that fight.
    holder.send_event_flag(BOSS_FLAG, igt_ms=40_000, message_id=2)
    pass_gate(holder, SECOND_FOG_FLAG, 60_000, 3)
    pass_gate(holder, THIRD_FOG_FLAG, 80_000, 4)
    final = mate.receive_until("relay_update", lambda m: m["relay"]["music_flags"])
    assert final["relay"]["music_flags"] == [FINAL_MUSIC_FLAG]
    # The next report, with no phase, drops it, and the music does not move.
    _report(holder, igt_ms=80_000)
    assert _no_update_since(holder, mate)
    assert _stored_phase(relay_race) is None


def test_a_new_holder_starts_the_fight_at_its_first_movement(relay_race, mods):
    giver, receiver = _fighting_mods(relay_race, mods)
    _report(giver, boss_phase=1)
    assert _next_music(receiver) == [MUSIC_FLAG, HEAT_FLAGS[0]]

    take = _hand_off(giver, receiver)
    # The flip drops the giver's phase: a baton back to the giver within the
    # fight, before the receiver reports, does not bring it back.
    assert _stored_phase(relay_race) is None
    _taken(receiver, take)
    on = giver.receive_until("relay_update", lambda m: m["relay"]["music_flags"])
    assert on["relay"]["music_flags"] == [MUSIC_FLAG]


def test_a_holder_s_link_loss_returns_the_fight_to_its_first_movement(
    integration_client, relay_race, mods
):
    holder_id = _pid(relay_race, 0)
    holder, mate = _fighting_mods(relay_race, mods)
    _report(holder, boss_phase=1)
    assert _next_music(mate) == [MUSIC_FLAG, HEAT_FLAGS[0]]

    holder.disconnect()
    gone = mate.receive_until("relay_update", lambda m: not m["relay"]["holder_online"])
    assert gone["relay"]["music_flags"] == []

    # Back after a crash, the game restarted the fight: the theme from its
    # first movement until the holder reports.
    _reconnect(integration_client, relay_race, mods, holder_id)
    back = mate.receive_until("relay_update", lambda m: m["relay"]["holder_online"])
    assert back["relay"]["music_flags"] == [MUSIC_FLAG]
    assert _stored_phase(relay_race) is None

    # A link loss without a reload costs one report.
    _report(mods[holder_id], boss_phase=1)
    assert _next_music(mate) == [MUSIC_FLAG, HEAT_FLAGS[0]]


def test_a_holder_who_respawns_out_of_the_arena_stops_the_music(relay_race, mods):
    holder, mate = _fighting_mods(relay_race, mods)

    # A death in the arena: the zone query resolves to the start node, which
    # sends no gate, kill or baton move. The theme must still stop.
    holder.send_zone_query(START_GRACE, igt_ms=25_000, message_id=5)
    assert _next_music(mate) == []

    # Through the gate again, the fight is back on.
    holder.send_event_flag(FOG_FLAG, igt_ms=30_000, message_id=6)
    assert _next_music(mate) == [MUSIC_FLAG]


def test_a_holder_who_respawns_in_the_arena_keeps_the_music(relay_race, mods):
    holder, mate = _fighting_mods(relay_race, mods)

    # A death that respawns at the arena's grace: the zone query resolves to
    # the boss node again. The team is still sent its update, and the theme
    # goes on.
    holder.send_zone_query(_BOSS_GRACE, igt_ms=25_000, message_id=5)
    assert _next_music(mate) == [MUSIC_FLAG]
