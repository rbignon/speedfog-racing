"""Relay boss music: the seed's table (graph.json 4.20, ``relay.music``), and
the flags each member's ``RelayInfo`` lists while the team's holder fights."""

from datetime import UTC, datetime
from typing import Any

import pytest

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
from speedfog_racing.websocket.race.relay import build_relay_info
from speedfog_racing.websocket.schemas import RelayInfo
from tests import test_integration as _integration
from tests.relay_fixtures import (
    BOSS_FLAG,
    BOSS_NODE,
    FINAL_BOSS_FLAG,
    FINAL_MUSIC_FLAG,
    FINAL_NODE,
    FOG_FLAG,
    HEAT_FLAGS,
    HEAT_UP_FLAG,
    MUSIC_FLAG,
    PLAIN_NODE,
    PROGRESS_TOTAL_LAYERS,
    RELAY_BLOCK,
    START_NODE,
    RelayModClient,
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


def _music(boss: dict) -> dict:
    return {"heat_flags": _HEAT, "bosses": {"10000800": boss}}


def test_the_music_table_reads_the_bosses_by_defeat_flag():
    music = relay_music({"relay": RELAY_BLOCK})
    assert music is not None
    assert music.bosses[BOSS_FLAG].flag == MUSIC_FLAG
    assert music.bosses[FINAL_BOSS_FLAG].heat_up_flags == [19002802, 19002803]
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
FINAL_HEAT_UP_FLAGS = [19002802, 19002803]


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
