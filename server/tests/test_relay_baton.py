"""Relay baton: handoff, takeover, checkpoints and the two timeouts."""

import asyncio
import json
import time
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock
from uuid import UUID, uuid4

import pytest
from sqlalchemy.dialects import postgresql
from sqlalchemy.exc import OperationalError
from sqlalchemy.ext.asyncio import AsyncSession

import speedfog_racing.websocket.race.relay as relay_ws
import speedfog_racing.websocket.race.relay_mod as relay_mod_ws
from speedfog_racing.models import ParticipantStatus, RaceStatus, RelayTeam
from speedfog_racing.services.relay import relay_cap, team_defeat_flags
from speedfog_racing.websocket.handler import MAX_FRESH_IGT_MS, BaseModHandler
from speedfog_racing.websocket.race.manager import (
    ConnectionManager,
    ModConnection,
    RaceRoom,
    SpectatorConnection,
    manager,
)
from speedfog_racing.websocket.race.mod import RaceModHandler
from speedfog_racing.websocket.race.relay_mod import RelayModHandler
from speedfog_racing.websocket.schemas import CharacterState, ErrorCode

from . import test_integration as _integration
from .relay_fixtures import (
    BOSS_FLAG,
    BOSS_NODE,
    FINAL_NODE,
    FOG_FLAG,
    PLAIN_NODE,
    PROGRESS_TOTAL_LAYERS,
    RELAY_BLOCK,
    SECOND_FOG_FLAG,
    START_GRACE,
    START_NODE,
    THIRD_FOG_FLAG,
    RelayModClient,
    barrier,
    connect_spectator,
    load_race,
    load_team,
    patch_member,
    patch_race,
    patch_team,
    progress_graph,
    setup_relay_race,
    start_relay,
    started_mods,
)
from .relay_fixtures import live_take_timers as _live_take_timers
from .relay_fixtures import make_receiver as _make_receiver
from .relay_fixtures import member_view as _me
from .relay_fixtures import pass_gate as _gate
from .relay_fixtures import set_ready as _set_ready
from .relay_fixtures import validate as _validate
from .relay_fixtures import wait_for_timers as _wait_for_timers

integration_db = _integration.integration_db
integration_client = _integration.integration_client

STATE = {"grace_flags": [71000, 76101]}
OTHER_STATE = {"grace_flags": [71000]}
CAP = relay_cap(PROGRESS_TOTAL_LAYERS, 2)
# The warp flag of the first gate's connection.
WARP = RELAY_BLOCK["warp_flag_base"] + (FOG_FLAG - RELAY_BLOCK["zone_flag_base"])


@pytest.fixture
def relay_race(integration_db, integration_client):
    return setup_relay_race(integration_db)


@pytest.fixture
def mods(integration_client, relay_race):
    yield from started_mods(integration_client, relay_race)


@pytest.fixture
def trio_race(integration_db, integration_client):
    return setup_relay_race(integration_db, team_size=3)


@pytest.fixture
def trio_mods(integration_client, trio_race):
    yield from started_mods(integration_client, trio_race)


def _pid(relay_race, team: int, member: int) -> str:
    return relay_race["teams"][team]["members"][member]["participant_id"]


def _kill(mod: RelayModClient, igt_ms: int, message_id: int) -> None:
    mod.send_event_flag(BOSS_FLAG, igt_ms=igt_ms, message_id=message_id)
    mod.receive_until("event_flag_ack", lambda m: m["message_id"] == message_id)


def _release(holder: RelayModClient, target_id: str) -> dict[str, Any]:
    holder.send({"type": "relay_handoff_request", "to_participant_id": target_id})
    return holder.receive_until("relay_release")


def _hand_off(
    holder: RelayModClient, target: RelayModClient, *, igt_ms: int = 5_000
) -> dict[str, Any]:
    release = _release(holder, target.participant_id)
    holder.send(
        {
            "type": "relay_state",
            "handoff_id": release["handoff_id"],
            "state": STATE,
            "igt_ms": igt_ms,
        }
    )
    return target.receive_until("relay_take")


def _taken(mod: RelayModClient, take: dict[str, Any]) -> None:
    """Acknowledge a take; the barrier proves the server handled it."""
    mod.send({"type": "relay_taken", "handoff_id": take["handoff_id"]})
    barrier(mod)


def _holder_gone(update: dict[str, Any]) -> bool:
    """The team's holder went offline (a setup-time update has no holder)."""
    return update["relay"]["holder_id"] is not None and not update["relay"]["holder_online"]


def _refusal(mod: RelayModClient) -> str:
    code: str = mod.receive_until("relay_refused")["code"]
    return code


def _first_of(mod: RelayModClient, types: tuple[str, ...]) -> dict[str, Any]:
    for _ in range(50):
        msg = mod.receive()
        if msg["type"] in types:
            return msg
    raise TimeoutError(f"none of {types}")


# --- Handoff ---


def test_handoff_sequence(integration_client, relay_race, mods):
    holder_id, target_id = _pid(relay_race, 0, 0), _pid(relay_race, 0, 1)
    holder, target = mods[holder_id], mods[target_id]
    _gate(holder, FOG_FLAG, 20_000, 1)
    _kill(holder, 40_000, 2)
    _make_receiver(target)
    # The giver played on since its last report.
    patch_team(relay_race, last_igt_change_at=datetime.now(UTC) - timedelta(minutes=2))
    spectator = connect_spectator(integration_client, relay_race["race_id"])
    try:
        release = _release(holder, target_id)
        assert release["to_name"] == "Relay Runner 1"
        holder.send(
            {
                "type": "relay_state",
                "handoff_id": release["handoff_id"],
                "state": STATE,
                "igt_ms": 125_000,
            }
        )

        take = target.receive_until("relay_take")
        assert (take["state"], take["igt_ms"], take["handoff_id"]) == (
            STATE,
            125_000,
            release["handoff_id"],
        )
        # The receiver restarts the current zone, whose boss stays dead.
        assert (take["warp_flag"], take["zone_name"], take["defeat_flags"]) == (
            WARP,
            "Godrick the Grafted",
            [BOSS_FLAG],
        )
        team = load_team(relay_race)
        assert (team.holder_id, team.character_state, team.character_state_igt_ms) == (
            UUID(target_id),
            STATE,
            125_000,
        )
        assert team.igt_ms == 125_000
        # The giver locks on the server's word only.
        assert holder.receive_until("relay_update")["relay"]["role"] == "waiting"
        assert target.receive_until("relay_update")["relay"]["role"] == "holder"

        target.send({"type": "relay_taken", "handoff_id": take["handoff_id"]})
        team_id = relay_race["teams"][0]["id"]
        board = spectator.receive_until(
            "leaderboard_update",
            lambda m: any(
                p["id"] == team_id and p["relay_holder_id"] == target_id for p in m["participants"]
            ),
        )
        assert board
        barrier(target)
    finally:
        spectator.close()


def test_an_acknowledged_take_is_recorded_on_the_restart_zone(integration_client, relay_race, mods):
    holder, target = mods[_pid(relay_race, 0, 0)], mods[_pid(relay_race, 0, 1)]
    _gate(holder, FOG_FLAG, 20_000, 1)
    _make_receiver(target)
    # The giver played on since its last report.
    patch_team(relay_race, last_igt_change_at=datetime.now(UTC) - timedelta(minutes=2))
    spectator = connect_spectator(integration_client, relay_race["race_id"])
    try:
        take = _hand_off(holder, target, igt_ms=125_000)
        _taken(target, take)

        expected = [{"runner_id": target.participant_id, "igt_ms": 125_000}]
        entry = [e for e in load_team(relay_race).zone_history if e["node_id"] == BOSS_NODE][-1]
        assert entry["relay_takes"] == expected
        message = spectator.receive_until(
            "zone_history", lambda m: m["participant_id"] == relay_race["teams"][0]["id"]
        )
        assert message["history"][-1]["relay_takes"] == expected
    finally:
        spectator.close()


def test_a_late_take_is_recorded_too(monkeypatch, relay_race, mods):
    monkeypatch.setattr(relay_ws, "RELAY_TAKE_TIMEOUT_S", 0.05)
    giver, target = mods[_pid(relay_race, 0, 0)], mods[_pid(relay_race, 0, 1)]
    _gate(giver, FOG_FLAG, 20_000, 1)
    _make_receiver(target)
    take = _hand_off(giver, target, igt_ms=5_000)
    target.receive_until("relay_update", lambda m: m["relay"]["baton_free_in_s"] == 0)

    _taken(target, take)

    team = load_team(relay_race)
    assert team.baton_free is False
    entry = [e for e in team.zone_history if e["node_id"] == BOSS_NODE][-1]
    assert entry["relay_takes"] == [{"runner_id": target.participant_id, "igt_ms": team.igt_ms}]


def _reenter(mod: RelayModClient, igt_ms: int) -> list[str]:
    """The taker lands in the restart zone and its game raises the zone's entry
    fog flag twice (a shared entrance's flags resolve to one node): the nodes of
    the zone_updates it got back."""
    mod.send_event_flag(FOG_FLAG, igt_ms=igt_ms, message_id=101)
    mod.send_event_flag(FOG_FLAG, igt_ms=igt_ms, message_id=102)
    barrier(mod)
    return [m["node_id"] for m in mod.skipped if m["type"] == "zone_update"]


def test_a_take_right_after_a_gate_is_an_arrival_of_the_receiver(relay_race, mods):
    # The take hands the team's IGT over: the receiver re-enters the zone the
    # giver entered 400 ms of IGT before the handoff, inside the window that
    # folds a shared entrance's flags into one arrival.
    giver, target = mods[_pid(relay_race, 0, 0)], mods[_pid(relay_race, 0, 1)]
    _gate(giver, FOG_FLAG, 20_000, 1)
    _make_receiver(target)
    _taken(target, _hand_off(giver, target, igt_ms=20_400))

    assert _reenter(target, 20_450) == [BOSS_NODE]
    entries = [e for e in load_team(relay_race).zone_history if e["node_id"] == BOSS_NODE]
    assert [e["runner_id"] for e in entries] == [giver.participant_id, target.participant_id]


def test_a_quick_self_retake_is_an_arrival_too(monkeypatch, relay_race, mods):
    # The giver takes its own baton back once freed: the entry it re-enters is
    # its own, but the take between makes the re-entry a new arrival.
    monkeypatch.setattr(relay_ws, "RELAY_TAKE_TIMEOUT_S", 0.05)
    giver, target = mods[_pid(relay_race, 0, 0)], mods[_pid(relay_race, 0, 1)]
    _gate(giver, FOG_FLAG, 20_000, 1)
    _make_receiver(target)
    _hand_off(giver, target, igt_ms=20_400)  # the target never answers
    giver.receive_until("relay_update", lambda m: m["relay"]["baton_free_in_s"] == 0)
    _set_ready(giver)
    giver.send({"type": "relay_take_request"})
    _taken(giver, giver.receive_until("relay_take"))

    assert _reenter(giver, 20_450) == [BOSS_NODE]
    entries = [e for e in load_team(relay_race).zone_history if e["node_id"] == BOSS_NODE]
    assert [e["runner_id"] for e in entries] == [giver.participant_id] * 2


def test_handoff_before_any_gate_warps_to_the_chapel(relay_race, mods):
    holder, target = mods[_pid(relay_race, 0, 0)], mods[_pid(relay_race, 0, 1)]
    _make_receiver(target)

    take = _hand_off(holder, target)

    # No gate taken yet: waiting runners are not at the Chapel, so the take warps there.
    assert (take["warp_flag"], take["zone_name"], take["defeat_flags"]) == (
        RELAY_BLOCK["chapel_warp_flag"],
        None,
        [],
    )
    _taken(target, take)


@pytest.mark.parametrize(
    "case,code",
    [
        ("sender_is_waiting", "not_holder"),
        ("target_offline", "target_unavailable"),
        ("target_not_ready", "target_unavailable"),
        ("target_other_team", "target_unavailable"),
        ("target_abandoned", "target_unavailable"),
        ("target_is_the_holder", "target_unavailable"),
        ("target_not_validated", "not_validated"),
        ("target_at_cap", "target_at_cap"),
        ("handoff_pending", "busy"),
    ],
)
def test_handoff_refusals(relay_race, mods, case, code):
    holder_id, target_id = _pid(relay_race, 0, 0), _pid(relay_race, 0, 1)
    holder, target = mods[holder_id], mods[target_id]
    asker, to = holder, target_id
    if case == "sender_is_waiting":
        _make_receiver(target)
        asker, to = target, holder_id
    elif case == "target_offline":
        _make_receiver(target)
        target.disconnect()
        holder.receive_until("relay_update", lambda m: not _me(m, target_id)["online"])
    elif case == "target_not_ready":
        _validate(target)
    elif case == "target_other_team":
        to = _pid(relay_race, 1, 1)
        _make_receiver(mods[to])
    elif case == "target_abandoned":
        _make_receiver(target)
        patch_member(relay_race, target_id, status=ParticipantStatus.ABANDONED)
    elif case == "target_is_the_holder":
        to = holder_id
    elif case == "target_not_validated":
        _set_ready(target)
    elif case == "target_at_cap":
        _make_receiver(target)
        patch_member(relay_race, target_id, relay_zones=CAP)
    elif case == "handoff_pending":
        _make_receiver(target)
        _release(holder, target_id)

    asker.send({"type": "relay_handoff_request", "to_participant_id": to})

    assert _refusal(asker) == code
    assert load_team(relay_race).holder_id == UUID(holder_id)


def test_a_capped_runner_cannot_receive_even_on_the_final_zone(relay_race, mods):
    holder, target_id = mods[_pid(relay_race, 0, 0)], _pid(relay_race, 0, 1)
    for message_id, flag in enumerate((FOG_FLAG, SECOND_FOG_FLAG, THIRD_FOG_FLAG), start=1):
        _gate(holder, flag, 20_000 * message_id, message_id)
    _make_receiver(mods[target_id])
    patch_member(relay_race, target_id, relay_zones=CAP)

    holder.send({"type": "relay_handoff_request", "to_participant_id": target_id})

    assert _refusal(holder) == "target_at_cap"
    assert load_team(relay_race).current_zone == FINAL_NODE


@pytest.mark.parametrize("when", ["countdown", "race_finished", "team_finished"])
def test_requests_wait_for_a_running_team(relay_race, mods, when):
    holder, waiting = mods[_pid(relay_race, 0, 0)], mods[_pid(relay_race, 0, 1)]
    _make_receiver(waiting)
    if when == "countdown":
        patch_race(relay_race, started_at=datetime.now(UTC) + timedelta(minutes=1))
    elif when == "race_finished":
        patch_race(relay_race, status=RaceStatus.FINISHED)
    else:
        patch_team(relay_race, status=ParticipantStatus.FINISHED)

    holder.send({"type": "relay_handoff_request", "to_participant_id": waiting.participant_id})
    assert _refusal(holder) == "busy"
    waiting.send({"type": "relay_take_request"})
    assert _refusal(waiting) == "busy"


def test_a_flip_to_a_target_gone_offline_frees_the_baton(relay_race, mods):
    giver, target = mods[_pid(relay_race, 0, 0)], mods[_pid(relay_race, 0, 1)]
    target_id = target.participant_id
    _make_receiver(target)
    release = _release(giver, target_id)
    target.disconnect()
    giver.receive_until("relay_update", lambda m: not _me(m, target_id)["online"])

    giver.send(
        {
            "type": "relay_state",
            "handoff_id": release["handoff_id"],
            "state": STATE,
            "igt_ms": 5_000,
        }
    )

    update = giver.receive_until("relay_update", lambda m: m["relay"]["holder_id"] == target_id)
    assert (update["relay"]["role"], update["relay"]["baton_free_in_s"]) == ("waiting", 0)
    team = load_team(relay_race)
    assert (team.holder_id, team.baton_free, team.character_state) == (UUID(target_id), True, STATE)
    assert not _live_take_timers()  # nobody is waited for


# --- Takeover ---


def test_takeover_waits_60_seconds_of_holder_absence(relay_race, mods):
    holder, waiting = mods[_pid(relay_race, 0, 0)], mods[_pid(relay_race, 0, 1)]
    _gate(holder, FOG_FLAG, 20_000, 1)
    holder.send({"type": "relay_state", "handoff_id": None, "state": STATE, "igt_ms": 30_000})
    _kill(holder, 40_000, 2)  # after the checkpoint
    holder.send_status_update(igt_ms=50_000, death_count=0)
    holder.receive_until("player_update", lambda m: m["player"]["igt_ms"] == 50_000)
    _make_receiver(waiting)

    holder.disconnect()
    gone = waiting.receive_until("relay_update", _holder_gone)
    assert gone["relay"]["baton_free_in_s"] == 60
    waiting.send({"type": "relay_take_request"})
    assert _refusal(waiting) == "holder_online"

    patch_team(relay_race, holder_offline_since=datetime.now(UTC) - timedelta(seconds=60))
    waiting.send({"type": "relay_take_request"})

    take = waiting.receive_until("relay_take")
    # The last checkpoint, the last IGT received, and the boss killed after
    # the checkpoint still dead for the taker.
    assert (take["state"], take["igt_ms"], take["defeat_flags"]) == (STATE, 50_000, [BOSS_FLAG])
    assert (take["warp_flag"], take["zone_name"]) == (WARP, "Godrick the Grafted")
    team = load_team(relay_race)
    assert (team.holder_id, team.holder_offline_since) == (UUID(waiting.participant_id), None)
    _taken(waiting, take)


@pytest.mark.parametrize(
    "case,code",
    [
        ("holder_connected", "holder_online"),
        ("asker_abandoned", "target_unavailable"),
        ("asker_not_validated", "not_validated"),
        ("asker_not_ready", "not_ready"),
        ("asker_at_cap", "at_cap"),
    ],
)
def test_takeover_refusals(relay_race, mods, case, code):
    holder_id, waiting = _pid(relay_race, 0, 0), mods[_pid(relay_race, 0, 1)]
    if case == "asker_not_validated":
        _set_ready(waiting)
    elif case == "asker_not_ready":
        _validate(waiting)
    else:
        _make_receiver(waiting)
    if case == "asker_abandoned":
        patch_member(relay_race, waiting.participant_id, status=ParticipantStatus.ABANDONED)
    if case == "asker_at_cap":
        patch_member(relay_race, waiting.participant_id, relay_zones=CAP)
    if case != "holder_connected":
        patch_team(relay_race, baton_free=True)

    waiting.send({"type": "relay_take_request"})

    assert _refusal(waiting) == code
    assert load_team(relay_race).holder_id == UUID(holder_id)


def test_takeover_before_any_checkpoint_sends_no_state(relay_race, mods):
    waiting = mods[_pid(relay_race, 0, 1)]
    _make_receiver(waiting)
    patch_team(relay_race, baton_free=True)

    waiting.send({"type": "relay_take_request"})

    take = waiting.receive_until("relay_take")
    assert (take["state"], take["igt_ms"]) == (None, 1_000)
    _taken(waiting, take)


def test_two_requests_are_serialized(trio_race, trio_mods):
    first, second = trio_mods[_pid(trio_race, 0, 1)], trio_mods[_pid(trio_race, 0, 2)]
    _make_receiver(first)
    _make_receiver(second)
    patch_team(trio_race, baton_free=True)

    first.send({"type": "relay_take_request"})
    second.send({"type": "relay_take_request"})

    answers = {
        mod.participant_id: _first_of(mod, ("relay_take", "relay_refused"))
        for mod in (first, second)
    }
    assert sorted(m["type"] for m in answers.values()) == ["relay_refused", "relay_take"]
    assert next(m for m in answers.values() if m["type"] == "relay_refused")["code"] == "busy"
    taker = next(
        mod for mod in (first, second) if answers[mod.participant_id]["type"] == "relay_take"
    )
    assert load_team(trio_race).holder_id == UUID(taker.participant_id)
    _taken(taker, answers[taker.participant_id])


# --- What the page is told of a baton that moves ---


def _board_holders_until_marker(
    spectator: RelayModClient, marker: RelayModClient, team_id: str, igt_ms: int
) -> list[str | None]:
    """The holder each ``leaderboard_update`` named for the team, up to a
    ``player_update`` the other team's holder causes. That runner first asks
    for a relay operation of its own, which waits for the room's
    ``relay_lock``: a baton operation broadcasts under that lock, so whatever
    it had to tell the page has left before the marker is sent."""
    _set_ready(marker)
    marker.send_status_update(igt_ms=igt_ms, death_count=0)
    spectator.receive_until("player_update", lambda m: m["player"]["igt_ms"] == igt_ms)
    return [
        row["relay_holder_id"]
        for message in spectator.skipped
        if message["type"] == "leaderboard_update"
        for row in message["participants"]
        if row["id"] == team_id
    ]


def test_a_flip_reaches_the_page_before_the_take_is_acknowledged(
    integration_client, relay_race, mods
):
    giver, target = mods[_pid(relay_race, 0, 0)], mods[_pid(relay_race, 0, 1)]
    other = mods[_pid(relay_race, 1, 0)]
    _make_receiver(target)
    spectator = connect_spectator(integration_client, relay_race["race_id"])
    try:
        spectator.receive_until("leaderboard_update")  # the one a connection gets
        take = _hand_off(giver, target)  # not acknowledged yet
        assert giver.receive_until("relay_update")["relay"]["role"] == "waiting"

        holders = _board_holders_until_marker(spectator, other, relay_race["teams"][0]["id"], 7_000)

        assert holders == [target.participant_id]
        _taken(target, take)
    finally:
        spectator.close()


def test_a_baton_freed_by_an_unanswered_take_reaches_the_page(
    monkeypatch, integration_client, relay_race, mods
):
    monkeypatch.setattr(relay_ws, "RELAY_TAKE_TIMEOUT_S", 0.05)
    giver, target = mods[_pid(relay_race, 0, 0)], mods[_pid(relay_race, 0, 1)]
    other = mods[_pid(relay_race, 1, 0)]
    _make_receiver(target)
    spectator = connect_spectator(integration_client, relay_race["race_id"])
    try:
        spectator.receive_until("leaderboard_update")  # the one a connection gets
        _hand_off(giver, target)  # the target never answers
        giver.receive_until("relay_update", lambda m: m["relay"]["baton_free_in_s"] == 0)

        holders = _board_holders_until_marker(spectator, other, relay_race["teams"][0]["id"], 7_000)

        # The flip named the receiver, then nobody: a free baton has no holder to show.
        assert holders == [target.participant_id, None]
    finally:
        spectator.close()


# --- The two timeouts ---


def test_unacknowledged_take_frees_the_baton_for_the_giver_too(monkeypatch, relay_race, mods):
    monkeypatch.setattr(relay_ws, "RELAY_TAKE_TIMEOUT_S", 0.05)
    giver, target = mods[_pid(relay_race, 0, 0)], mods[_pid(relay_race, 0, 1)]
    _make_receiver(target)
    first = _hand_off(giver, target)  # the target never answers

    assert giver.receive_until("relay_update")["relay"]["role"] == "waiting"
    freed = giver.receive_until("relay_update", lambda m: m["relay"]["baton_free_in_s"] == 0)
    assert freed["relay"]["role"] == "waiting"
    assert load_team(relay_race).baton_free is True

    _set_ready(giver)  # back at the Chapel
    giver.send({"type": "relay_take_request"})
    take = giver.receive_until("relay_take")
    assert take["handoff_id"] != first["handoff_id"] and take["state"] == STATE
    _taken(giver, take)
    team = load_team(relay_race)
    assert (team.holder_id, team.baton_free) == (UUID(giver.participant_id), False)


def test_a_nominal_holder_takes_its_free_baton_back(monkeypatch, relay_race, mods):
    monkeypatch.setattr(relay_ws, "RELAY_TAKE_TIMEOUT_S", 0.05)
    giver, target = mods[_pid(relay_race, 0, 0)], mods[_pid(relay_race, 0, 1)]
    _make_receiver(target)
    first_take = _hand_off(giver, target)  # its mod misses it, the timer fires

    freed = target.receive_until("relay_update", lambda m: m["relay"]["baton_free_in_s"] == 0)
    assert freed["relay"]["role"] == "waiting"  # still the nominal holder
    assert load_team(relay_race).holder_id == UUID(target.participant_id)

    target.send({"type": "relay_take_request"})
    take = target.receive_until("relay_take")
    assert take["handoff_id"] != first_take["handoff_id"]
    _taken(target, take)


def test_a_late_relay_taken_takes_the_free_baton_back(monkeypatch, relay_race, mods):
    monkeypatch.setattr(relay_ws, "RELAY_TAKE_TIMEOUT_S", 0.05)
    giver, target = mods[_pid(relay_race, 0, 0)], mods[_pid(relay_race, 0, 1)]
    _make_receiver(target)
    take = _hand_off(giver, target, igt_ms=5_000)
    target.receive_until("relay_update", lambda m: m["relay"]["baton_free_in_s"] == 0)
    # The flip 3 minutes ago: the receiver's ack was lost with its socket, and
    # it reconnects now.
    patch_team(relay_race, last_igt_change_at=datetime.now(UTC) - timedelta(minutes=3))

    target.send({"type": "relay_taken", "handoff_id": take["handoff_id"]})

    back = target.receive_until("relay_update", lambda m: m["relay"]["role"] == "holder")
    assert back["relay"]["baton_free_in_s"] is None
    assert load_team(relay_race).baton_free is False
    barrier(target)
    # Its game played on since the take's IGT write: the wrong-save guard,
    # whose wall reference is the flip's stamp, accepts the report.
    target.send_status_update(igt_ms=5_000 + 120_000, death_count=0)
    barrier(target)
    assert load_team(relay_race).igt_ms == 125_000
    assert not [m for m in target.skipped if m["type"] == "error"]


def test_release_not_answered_leaves_the_holder_in_place(monkeypatch, relay_race, mods):
    monkeypatch.setattr(relay_ws, "RELAY_RELEASE_TIMEOUT_S", 0.05)
    holder_id, target_id = _pid(relay_race, 0, 0), _pid(relay_race, 0, 1)
    holder = mods[holder_id]
    _make_receiver(mods[target_id])
    _release(holder, target_id)

    time.sleep(0.1)

    assert load_team(relay_race).holder_id == UUID(holder_id)
    assert _release(holder, target_id)["to_name"] == "Relay Runner 1"  # not "busy" any more


# --- State checkpoints ---


def test_late_or_foreign_relay_state_flips_nothing(monkeypatch, relay_race, mods):
    monkeypatch.setattr(relay_ws, "RELAY_RELEASE_TIMEOUT_S", 0.05)
    holder_id, waiting_id = _pid(relay_race, 0, 0), _pid(relay_race, 0, 1)
    holder, waiting = mods[holder_id], mods[waiting_id]
    _make_receiver(waiting)
    expired = _release(holder, waiting_id)["handoff_id"]
    time.sleep(0.1)

    holder.send({"type": "relay_state", "handoff_id": expired, "state": STATE, "igt_ms": 30_000})
    # A giver who already locked learns it still holds the baton.
    assert holder.receive_until("relay_update")["relay"]["role"] == "holder"
    team = load_team(relay_race)
    assert (team.holder_id, team.character_state) == (UUID(holder_id), STATE)

    holder.send({"type": "relay_state", "handoff_id": "unknown", "state": STATE, "igt_ms": 31_000})
    assert holder.receive_until("relay_update")["relay"]["role"] == "holder"

    waiting.send({"type": "relay_state", "handoff_id": None, "state": OTHER_STATE, "igt_ms": 1})
    assert waiting.receive_until("relay_update")["relay"]["role"] == "waiting"
    team = load_team(relay_race)
    assert (team.holder_id, team.character_state) == (UUID(holder_id), STATE)


@pytest.mark.parametrize(
    "payload",
    [
        {"state": {"grace_flags": list(range(1001))}},
        # Out of the wire range: a stored value would be replayed at every take.
        {"state": {"grace_flags": [71000, -1]}},
        {"state": {"grace_flags": [2**31]}},
        {"state": "nope"},
        {"state": STATE, "igt_ms": -5},
        {"state": STATE, "igt_ms": "late"},
    ],
)
def test_malformed_relay_state_is_dropped(relay_race, mods, payload):
    holder = mods[_pid(relay_race, 0, 0)]

    holder.send({"type": "relay_state", "handoff_id": None, "igt_ms": 20_000, **payload})
    barrier(holder)  # the socket still works

    team = load_team(relay_race)
    assert (team.character_state, team.igt_ms) == (None, 1_000)
    holder.send({"type": "relay_state", "handoff_id": None, "state": STATE, "igt_ms": 21_000})
    barrier(holder)
    assert load_team(relay_race).character_state == STATE


def test_character_state_takes_the_whole_wire_range():
    edge = {"grace_flags": [0, 2**31 - 1]}

    assert CharacterState.model_validate(edge).model_dump() == edge


def test_a_state_stored_before_the_revision_still_reads_as_its_graces():
    old = {
        "attributes": [40, 20, 25, 30, 14, 9, 9, 7],
        "level": 68,
        "runes": 15230,
        "items": [2000005, 2147493648],
        "grace_flags": [71000, 76101],
    }
    assert CharacterState.model_validate(old).model_dump() == {"grace_flags": [71000, 76101]}


def test_a_state_with_stats_on_the_wire_is_stored_as_its_graces(relay_race, mods):
    holder = mods[_pid(relay_race, 0, 0)]
    _gate(holder, FOG_FLAG, 40_000, 1)
    holder.send(
        {
            "type": "relay_state",
            "handoff_id": None,
            "igt_ms": 80_000,
            "state": {"level": 68, "grace_flags": [71000]},
        }
    )
    barrier(holder)
    assert load_team(relay_race).character_state == {"grace_flags": [71000]}


def test_checkpoint_is_stored_with_the_team_igt(relay_race, mods):
    holder = mods[_pid(relay_race, 0, 0)]
    _gate(holder, FOG_FLAG, 40_000, 1)

    holder.send({"type": "relay_state", "handoff_id": None, "state": STATE, "igt_ms": 80_000})
    barrier(holder)

    team = load_team(relay_race)
    assert (team.character_state, team.character_state_igt_ms, team.igt_ms) == (
        STATE,
        80_000,
        80_000,
    )
    # A state whose IGT the wrong-save guard refuses may come from another
    # save: dropped, the previous checkpoint kept.
    holder.send(
        {"type": "relay_state", "handoff_id": None, "state": OTHER_STATE, "igt_ms": 900_000}
    )
    barrier(holder)
    team = load_team(relay_race)
    assert (team.character_state, team.character_state_igt_ms, team.igt_ms) == (
        STATE,
        80_000,
        80_000,
    )


def test_a_release_answered_on_an_implausible_igt_flips_nothing(relay_race, mods):
    holder_id, target_id = _pid(relay_race, 0, 0), _pid(relay_race, 0, 1)
    holder, target = mods[holder_id], mods[target_id]
    _make_receiver(target)
    release = _release(holder, target_id)

    holder.send(
        {
            "type": "relay_state",
            "handoff_id": release["handoff_id"],
            "state": STATE,
            "igt_ms": 900_000,
        }
    )

    # The giver still holds the baton, and is told so.
    assert holder.receive_until("relay_update")["relay"]["role"] == "holder"
    barrier(target)
    assert not [m for m in target.skipped if m["type"] == "relay_take"]
    team = load_team(relay_race)
    assert (team.holder_id, team.character_state, team.igt_ms) == (UUID(holder_id), None, 1_000)
    assert _release(holder, target_id)["to_name"] == "Relay Runner 1"  # the handoff was dropped


def test_a_release_whose_target_the_cap_overtook_flips_nothing(integration_client, integration_db):
    # The cap drops while a release is out (a third teammate's save is
    # validated): a runner at or over it never receives the baton.
    graph = progress_graph()
    graph["total_layers"] = 12
    trio = setup_relay_race(integration_db, team_size=3, graph=graph)
    mods = start_relay(integration_client, trio)
    try:
        holder_id, target_id, third_id = (_pid(trio, 0, i) for i in range(3))
        holder, target = mods[holder_id], mods[target_id]
        _make_receiver(target)  # two play: cap 7
        patch_member(trio, target_id, relay_zones=5)
        release = _release(holder, target_id)
        _validate(mods[third_id])  # three play: cap 5, the target is at it

        holder.send(
            {
                "type": "relay_state",
                "handoff_id": release["handoff_id"],
                "state": STATE,
                "igt_ms": 3_000,
            }
        )

        assert holder.receive_until("relay_refused")["code"] == "target_at_cap"
        assert holder.receive_until("relay_update")["relay"]["role"] == "holder"
        barrier(target)
        assert not [m for m in target.skipped if m["type"] == "relay_take"]
        assert load_team(trio).holder_id == UUID(holder_id)
    finally:
        for mod in mods.values():
            mod.close()


def test_a_playing_team_without_an_igt_stamp_still_refuses_a_jump_ahead(relay_race, mods):
    holder = mods[_pid(relay_race, 0, 0)]
    # No stamp: the race's start (a second ago) is the guard's wall reference.
    patch_team(relay_race, last_igt_change_at=None)

    holder.send({"type": "relay_state", "handoff_id": None, "state": STATE, "igt_ms": 900_000})
    barrier(holder)

    team = load_team(relay_race)
    assert (team.character_state, team.igt_ms) == (None, 1_000)


def _started_before_any_report(client, relay_race) -> dict[str, RelayModClient]:
    """Every member connected and the race started past its countdown, but no
    holder has reported yet: every team is still READY. The caller closes the
    mods."""
    race_id = relay_race["race_id"]
    mods: dict[str, RelayModClient] = {}
    try:
        for team in relay_race["teams"]:
            for member in team["members"]:
                pid = member["participant_id"]
                mods[pid] = RelayModClient.connect(client, race_id, member["mod_token"], pid)
                assert mods[pid].auth(protocol_version="1.19")["type"] == "auth_ok"
        response = client.post(
            f"/api/races/{race_id}/start",
            headers={"Authorization": f"Bearer {relay_race['organizer'].api_token}"},
        )
        assert response.status_code == 200, response.json()
        patch_race(relay_race, started_at=datetime.now(UTC) - timedelta(seconds=1))
    except BaseException:
        for mod in mods.values():
            mod.close()
        raise
    return mods


def test_the_start_tells_each_member_its_role(integration_client, trio_race):
    late = _pid(trio_race, 0, 2)
    patch_member(trio_race, late, status=ParticipantStatus.REGISTERED)  # not ready

    mods = _started_before_any_report(integration_client, trio_race)
    try:
        updates = {
            pid: mod.receive_until("relay_update", lambda m: m["relay"]["team_status"] == "ready")
            for pid, mod in mods.items()
        }
    finally:
        for mod in mods.values():
            mod.close()

    for team in range(2):
        holder_id = _pid(trio_race, team, 0)
        for index in range(3):
            pid = _pid(trio_race, team, index)
            relay = updates[pid]["relay"]
            assert relay["holder_id"] == holder_id
            assert relay["role"] == ("holder" if pid == holder_id else "waiting")
    # Not ready at the start: still in the race, it may join its team's run.
    assert _me(updates[late], late)["status"] == "registered"


def test_a_ready_team_keeps_no_state_from_its_holder(integration_client, relay_race):
    mods = _started_before_any_report(integration_client, relay_race)
    try:
        holder = mods[_pid(relay_race, 0, 0)]
        # The first runner sits on an old save: its first report would fail
        # the team's fresh-save gate, so nothing it sends is kept, even an IGT
        # the race's age makes plausible.
        patch_race(relay_race, started_at=datetime.now(UTC) - timedelta(minutes=10))
        holder.send({"type": "relay_state", "handoff_id": None, "state": STATE, "igt_ms": 300_000})
        barrier(holder)

        team = load_team(relay_race)
        assert team.status == ParticipantStatus.READY
        assert (team.igt_ms, team.character_state) == (0, None)
    finally:
        for mod in mods.values():
            mod.close()


def test_a_ready_team_hands_off_with_no_state_and_the_receiver_plays(
    integration_client, relay_race
):
    mods = _started_before_any_report(integration_client, relay_race)
    try:
        holder, target = mods[_pid(relay_race, 0, 0)], mods[_pid(relay_race, 0, 1)]
        _make_receiver(target)
        # Ten minutes in, the old save's IGT is plausible against the clock.
        patch_race(relay_race, started_at=datetime.now(UTC) - timedelta(minutes=10))

        take = _hand_off(holder, target, igt_ms=300_000)

        assert (take["state"], take["igt_ms"]) == (None, 0)
        team = load_team(relay_race)
        assert (team.holder_id, team.igt_ms, team.character_state) == (
            UUID(target.participant_id),
            0,
            None,
        )
        _taken(target, take)
        # The receiver's game takes the team's IGT: its first report passes the
        # team's fresh-save gate, and the team plays.
        target.send_status_update(igt_ms=take["igt_ms"] + 2_000, death_count=0)
        target.receive_until("relay_update", lambda m: m["relay"]["team_status"] == "playing")
        team = load_team(relay_race)
        assert (team.status, team.igt_ms) == (ParticipantStatus.PLAYING, 2_000)
    finally:
        for mod in mods.values():
            mod.close()


def test_the_receiver_is_not_listened_to_before_relay_taken(relay_race, mods):
    holder, target = mods[_pid(relay_race, 0, 0)], mods[_pid(relay_race, 0, 1)]
    _make_receiver(target)
    take = _hand_off(holder, target)
    before = load_team(relay_race)

    # Its game still carries its own save's IGT and deaths, and its state.
    target.send({"type": "relay_state", "handoff_id": None, "state": OTHER_STATE, "igt_ms": 7_000})
    target.send_status_update(igt_ms=900_000, death_count=7)
    target.send_event_flag(FOG_FLAG, igt_ms=900_500, message_id=41)

    target.receive_until("event_flag_ack", lambda m: m["message_id"] == 41)
    assert not [m for m in target.skipped if m["type"] in ("error", "player_update")]
    team = load_team(relay_race)
    assert (team.igt_ms, team.death_count, team.current_zone, team.zone_history) == (
        before.igt_ms,
        before.death_count,
        before.current_zone,
        before.zone_history,
    )
    assert (team.entry_flag_id, team.character_state) == (None, STATE)

    _taken(target, take)
    target.send_status_update(igt_ms=6_000, death_count=0)
    target.receive_until("player_update", lambda m: m["player"]["igt_ms"] == 6_000)
    assert load_team(relay_race).igt_ms == 6_000


def test_a_first_runner_absent_at_the_start_waits_60_seconds(integration_client, relay_race):
    race_id = relay_race["race_id"]
    absent = relay_race["teams"][0]["members"][0]
    mods: dict[str, RelayModClient] = {}
    try:
        for team in relay_race["teams"]:
            for member in team["members"]:
                if member is absent:
                    continue
                pid = member["participant_id"]
                mods[pid] = RelayModClient.connect(
                    integration_client, race_id, member["mod_token"], pid
                )
                assert mods[pid].auth(protocol_version="1.19")["type"] == "auth_ok"
        response = integration_client.post(
            f"/api/races/{race_id}/start",
            headers={"Authorization": f"Bearer {relay_race['organizer'].api_token}"},
        )
        assert response.status_code == 200, response.json()
        team = load_team(relay_race)
        assert team.holder_id == UUID(absent["participant_id"])
        # Absent from the race start: the countdown's end, not the request.
        assert team.holder_offline_since == load_race(relay_race).started_at
        patch_race(relay_race, started_at=datetime.now(UTC) - timedelta(seconds=1))
        waiting = mods[_pid(relay_race, 0, 1)]

        waiting.send_status_update(igt_ms=2_000, death_count=0)
        update = waiting.receive_until(
            "relay_update", lambda m: _me(m, waiting.participant_id)["validated"]
        )
        assert update["relay"]["baton_free_in_s"] == 60
        waiting.send({"type": "relay_take_request"})
        assert _refusal(waiting) == "holder_online"

        patch_team(relay_race, holder_offline_since=datetime.now(UTC) - timedelta(seconds=30))
        waiting.send({"type": "relay_ready", "ready": True})
        update = waiting.receive_until(
            "relay_update", lambda m: _me(m, waiting.participant_id)["ready"]
        )
        assert update["relay"]["baton_free_in_s"] in (29, 30)  # counting down

        patch_team(relay_race, holder_offline_since=datetime.now(UTC) - timedelta(seconds=60))
        waiting.send({"type": "relay_take_request"})
        _taken(waiting, waiting.receive_until("relay_take"))
    finally:
        for mod in mods.values():
            mod.close()


def test_a_take_between_the_holder_socket_pop_and_its_stamp_waits(monkeypatch, relay_race):
    holder_id, asker_id = UUID(_pid(relay_race, 0, 0)), UUID(_pid(relay_race, 0, 1))
    patch_race(
        relay_race, status=RaceStatus.RUNNING, started_at=datetime.now(UTC) - timedelta(minutes=1)
    )
    patch_team(relay_race, status=ParticipantStatus.PLAYING, holder_id=holder_id)
    patch_member(relay_race, str(asker_id), status=ParticipantStatus.PLAYING, relay_validated=True)
    # The holder's socket left the room; its disconnect hook has not stamped yet.
    room = RaceRoom(race_id=UUID(relay_race["race_id"]))
    monkeypatch.setitem(manager.rooms, room.race_id, room)
    socket = AsyncMock()
    room.mods[asker_id] = ModConnection(websocket=socket, participant_id=asker_id, user_id=uuid4())
    room.relay_ready.add(asker_id)

    asyncio.run(
        relay_ws.request_take(relay_race["db"], room, asker_id, graph_json=progress_graph())
    )

    sent = [json.loads(call.args[0]) for call in socket.send_text.call_args_list]
    # The team learns the wait started (its countdown runs), the asker is refused.
    assert [m["type"] for m in sent] == ["relay_update", "relay_refused"]
    assert sent[0]["relay"]["baton_free_in_s"] == 60
    assert sent[1]["code"] == "holder_online"
    team = load_team(relay_race)
    assert (team.holder_id, team.baton_free) == (holder_id, False)
    assert team.holder_offline_since is not None  # offline since now: the wait starts
    assert not room.relay_pending


def test_a_failure_after_the_flip_still_frees_the_baton(monkeypatch, relay_race, mods):
    monkeypatch.setattr(relay_ws, "RELAY_TAKE_TIMEOUT_S", 0.05)
    holder, waiting = mods[_pid(relay_race, 0, 0)], mods[_pid(relay_race, 0, 1)]
    _make_receiver(waiting)
    patch_team(relay_race, baton_free=True)

    def broken(*args: Any, **kwargs: Any) -> list[int]:
        raise RuntimeError("after the flip's commit")

    monkeypatch.setattr(relay_ws, "team_defeat_flags", broken)
    waiting.send({"type": "relay_take_request"})

    # No relay_take went out, yet the take still expires.
    freed = waiting.receive_until(
        "relay_update",
        lambda m: (
            m["relay"]["holder_id"] == waiting.participant_id and m["relay"]["baton_free_in_s"] == 0
        ),
    )
    assert not [m for m in waiting.skipped if m["type"] == "relay_take"]
    assert freed["relay"]["role"] == "waiting"
    monkeypatch.setattr(relay_ws, "team_defeat_flags", team_defeat_flags)
    _set_ready(holder)
    holder.send({"type": "relay_take_request"})
    _taken(holder, holder.receive_until("relay_take"))


def _lost_connection() -> OperationalError:
    return OperationalError("statement", {}, Exception("connection lost"))


def _fail_the_next_team_commit(monkeypatch) -> list[bool]:
    """The next commit that writes a team row fails as a lost database
    connection would, once. The returned list empties when it happened."""
    armed = [True]
    real_commit = AsyncSession.commit

    async def commit(self: AsyncSession) -> None:
        if armed and any(isinstance(row, RelayTeam) for row in self.dirty):
            armed.clear()
            raise _lost_connection()
        await real_commit(self)

    monkeypatch.setattr(AsyncSession, "commit", commit)
    return armed


def test_a_take_timer_that_fails_tries_again(monkeypatch, relay_race, mods):
    """A database error when the timer fires must not leave the take awaited:
    its receiver would stay unheard, and the baton theirs, until the 30
    minute rule."""
    monkeypatch.setattr(relay_ws, "RELAY_TAKE_TIMEOUT_S", 0.05)
    monkeypatch.setattr(relay_ws, "RELAY_TAKE_RETRY_S", 0.05)
    giver, target = mods[_pid(relay_race, 0, 0)], mods[_pid(relay_race, 0, 1)]
    _make_receiver(target)
    failed: list[UUID] = []
    real = relay_ws._locked_team

    async def flaky(db: Any, graph_json: Any, **found_by: Any) -> Any:
        # Only the timer finds its team by id.
        if found_by.get("team_id") is not None and not failed:
            failed.append(found_by["team_id"])
            raise _lost_connection()
        return await real(db, graph_json, **found_by)

    monkeypatch.setattr(relay_ws, "_locked_team", flaky)

    _hand_off(giver, target)  # the target never answers
    _wait_for_timers()

    assert failed
    assert load_team(relay_race).baton_free is True
    giver.receive_until("relay_update", lambda m: m["relay"]["baton_free_in_s"] == 0)


def test_a_take_timer_whose_tell_failed_tells_again(monkeypatch, relay_race, mods):
    """The baton was freed but the team never heard it (the same lost
    connection, one statement later): the next try finds the baton free under
    its receiver and says so, or the mods and the page would keep naming a
    holder nobody is."""
    monkeypatch.setattr(relay_ws, "RELAY_TAKE_TIMEOUT_S", 0.3)
    monkeypatch.setattr(relay_ws, "RELAY_TAKE_RETRY_S", 0.05)
    giver, target = mods[_pid(relay_race, 0, 0)], mods[_pid(relay_race, 0, 1)]
    _make_receiver(target)
    armed: list[bool] = []
    real = relay_ws.send_relay_updates

    async def flaky(*args: Any, **kwargs: Any) -> None:
        if armed:
            armed.clear()
            raise _lost_connection()
        await real(*args, **kwargs)

    monkeypatch.setattr(relay_ws, "send_relay_updates", flaky)
    _hand_off(giver, target)  # the target never answers
    giver.receive_until("relay_update", lambda m: m["relay"]["role"] == "waiting")
    armed.append(True)  # the flip is told: the timer's own tell is the next

    _wait_for_timers()

    assert not armed and load_team(relay_race).baton_free is True
    barrier(giver)
    assert [
        m
        for m in giver.skipped
        if m["type"] == "relay_update" and m["relay"]["baton_free_in_s"] == 0
    ]


def test_a_late_relay_taken_whose_write_failed_is_heard_again(monkeypatch, relay_race, mods):
    """The awaited take is forgotten once its acknowledgement is written, not
    before: after a failed write the receiver's next ``relay_taken`` (its mod
    answers the take sent again at a reconnection) still ends the handoff."""
    monkeypatch.setattr(relay_ws, "RELAY_TAKE_TIMEOUT_S", 0.05)
    giver, target = mods[_pid(relay_race, 0, 0)], mods[_pid(relay_race, 0, 1)]
    _make_receiver(target)
    take = _hand_off(giver, target)
    target.receive_until("relay_update", lambda m: m["relay"]["baton_free_in_s"] == 0)
    armed = _fail_the_next_team_commit(monkeypatch)

    _taken(target, take)
    assert not armed and load_team(relay_race).baton_free is True
    _taken(target, take)

    assert load_team(relay_race).baton_free is False
    assert [m for m in target.skipped if m["type"] == "relay_update"][-1]["relay"]["role"] == (
        "holder"
    )


def test_an_on_time_take_whose_record_failed_still_ends_the_handoff(monkeypatch, relay_race, mods):
    """The record is a map annotation: its failed write is logged and the
    handoff ends anyway, so the receiver's progress is heard and no timer frees
    the baton under them."""
    giver, target = mods[_pid(relay_race, 0, 0)], mods[_pid(relay_race, 0, 1)]
    _gate(giver, FOG_FLAG, 20_000, 1)
    _make_receiver(target)
    take = _hand_off(giver, target, igt_ms=5_000)
    armed = _fail_the_next_team_commit(monkeypatch)

    _taken(target, take)

    assert not armed
    team = load_team(relay_race)
    assert not any("relay_takes" in e for e in team.zone_history)
    assert [m for m in target.skipped if m["type"] == "relay_update"][-1]["relay"]["role"] == (
        "holder"
    )
    assert not _live_take_timers()


def test_a_quick_take_whose_record_failed_is_an_arrival_still(monkeypatch, relay_race, mods):
    # No take on the giver's entry to tell the re-entry is new: its runner does.
    giver, target = mods[_pid(relay_race, 0, 0)], mods[_pid(relay_race, 0, 1)]
    _gate(giver, FOG_FLAG, 20_000, 1)
    _make_receiver(target)
    take = _hand_off(giver, target, igt_ms=20_400)
    armed = _fail_the_next_team_commit(monkeypatch)
    _taken(target, take)
    assert not armed

    assert _reenter(target, 20_450) == [BOSS_NODE]
    entries = [e for e in load_team(relay_race).zone_history if e["node_id"] == BOSS_NODE]
    assert [e["runner_id"] for e in entries] == [giver.participant_id, target.participant_id]


def test_a_flip_that_fails_tells_the_giver_it_still_holds_the_baton(monkeypatch, relay_race, mods):
    """The giver's mod has locked its gates to send its state: when the flip
    cannot be written, the update it waits for still comes, and the handoff
    can be asked again."""
    giver, target = mods[_pid(relay_race, 0, 0)], mods[_pid(relay_race, 0, 1)]
    _make_receiver(target)
    release = _release(giver, target.participant_id)
    armed = _fail_the_next_team_commit(monkeypatch)

    giver.send(
        {
            "type": "relay_state",
            "handoff_id": release["handoff_id"],
            "state": STATE,
            "igt_ms": 5_000,
        }
    )
    barrier(giver)

    updates = [m for m in giver.skipped if m["type"] == "relay_update"]
    assert not armed
    assert updates and updates[-1]["relay"]["role"] == "holder"
    assert load_team(relay_race).holder_id == UUID(giver.participant_id)
    assert not _live_take_timers()
    _taken(target, _hand_off(giver, target))
    assert load_team(relay_race).holder_id == UUID(target.participant_id)


def test_a_pending_take_is_sent_again_to_a_reconnecting_receiver(
    integration_client, relay_race, mods
):
    giver, target = mods[_pid(relay_race, 0, 0)], mods[_pid(relay_race, 0, 1)]
    member = relay_race["teams"][0]["members"][1]
    _make_receiver(target)
    take = _hand_off(giver, target)
    # Its game crashed before it could acknowledge.
    target.disconnect()
    giver.receive_until("relay_update", lambda m: not _me(m, target.participant_id)["online"])
    target.close()

    back = mods[member["participant_id"]] = RelayModClient.connect(
        integration_client, relay_race["race_id"], member["mod_token"], member["participant_id"]
    )
    assert back.auth(protocol_version="1.19")["relay"]["role"] == "holder"

    again = back.receive_until("relay_take")
    assert again == take  # the same handoff: the mod applies it once
    _taken(back, again)
    team = load_team(relay_race)
    assert (team.holder_id, team.baton_free) == (UUID(back.participant_id), False)
    back.send_status_update(igt_ms=6_000, death_count=0)
    back.receive_until("player_update", lambda m: m["player"]["igt_ms"] == 6_000)


def test_a_pending_take_survives_every_socket_of_the_race_dropping(
    integration_client, relay_race, mods
):
    giver, target = mods[_pid(relay_race, 0, 0)], mods[_pid(relay_race, 0, 1)]
    member = relay_race["teams"][0]["members"][1]
    _make_receiver(target)
    take = _hand_off(giver, target)
    # A proxy restart: nobody is connected any more, the take is not acknowledged.
    for mod in mods.values():
        mod.disconnect()
    target.close()

    back = mods[member["participant_id"]] = RelayModClient.connect(
        integration_client, relay_race["race_id"], member["mod_token"], member["participant_id"]
    )
    assert back.auth(protocol_version="1.19")["relay"]["role"] == "holder"

    assert back.receive_until("relay_take") == take
    _taken(back, take)
    team = load_team(relay_race)
    assert (team.holder_id, team.baton_free) == (UUID(back.participant_id), False)


def test_an_empty_room_goes_when_its_take_timer_ends(monkeypatch, relay_race, mods):
    # Long enough for the four disconnects below to end before it fires.
    monkeypatch.setattr(relay_ws, "RELAY_TAKE_TIMEOUT_S", 2.0)
    giver, target = mods[_pid(relay_race, 0, 0)], mods[_pid(relay_race, 0, 1)]
    race_id = UUID(relay_race["race_id"])
    _make_receiver(target)
    _hand_off(giver, target)

    for mod in mods.values():
        mod.disconnect()
    assert race_id in manager.rooms  # kept for the take it still awaits

    deadline = time.monotonic() + 6
    while race_id in manager.rooms and time.monotonic() < deadline:
        time.sleep(0.01)
    assert race_id not in manager.rooms
    assert load_team(relay_race).baton_free is True


def test_a_take_timer_frees_nothing_once_the_team_is_out(monkeypatch, relay_race, mods):
    monkeypatch.setattr(relay_ws, "RELAY_TAKE_TIMEOUT_S", 0.5)
    giver, target = mods[_pid(relay_race, 0, 0)], mods[_pid(relay_race, 0, 1)]
    _make_receiver(target)
    _hand_off(giver, target)

    patch_team(relay_race, status=ParticipantStatus.FINISHED)
    _wait_for_timers()

    assert load_team(relay_race).baton_free is False


def test_a_race_reset_stops_a_pending_take_timer(integration_client, relay_race, mods):
    giver, target = mods[_pid(relay_race, 0, 0)], mods[_pid(relay_race, 0, 1)]
    _make_receiver(target)
    _hand_off(giver, target)
    [pending] = manager.rooms[UUID(relay_race["race_id"])].relay_pending.values()

    response = integration_client.post(
        f"/api/races/{relay_race['race_id']}/reset",
        headers={"Authorization": f"Bearer {relay_race['organizer'].api_token}"},
    )

    assert response.status_code == 200, response.json()
    _wait_for_timers()
    assert pending.timer is not None and pending.timer.cancelled()


# --- Connections and readiness ---


def test_a_waiting_runner_flag_or_query_takes_no_team_lock(monkeypatch, relay_race, mods):
    holder, waiting = mods[_pid(relay_race, 0, 0)], mods[_pid(relay_race, 0, 1)]
    locked: list[UUID | None] = []
    original = RelayModHandler._team_select

    def spy(self: RelayModHandler) -> Any:
        locked.append(self._participant_id)
        return original(self)

    monkeypatch.setattr(RelayModHandler, "_team_select", spy)
    waiting.send_event_flag(FOG_FLAG, igt_ms=3_000, message_id=51)
    waiting.receive_until("event_flag_ack", lambda m: m["message_id"] == 51)
    waiting.send_zone_query(START_GRACE, igt_ms=3_500, message_id=52)
    waiting.receive_until("zone_query_ack", lambda m: m["message_id"] == 52)
    barrier(holder)

    # Acknowledged on the lock-free read; only the holder's flag locks the team.
    assert UUID(waiting.participant_id) not in locked
    assert UUID(holder.participant_id) in locked


class _TrackedSession:
    """Stands for a handler's database session: ``open`` while entered."""

    def __init__(self) -> None:
        self.open = False

    async def __aenter__(self) -> "_TrackedSession":
        self.open = True
        return self

    async def __aexit__(self, *exc: object) -> None:
        self.open = False


def _handler_on_a_tracked_session(cls: type[RaceModHandler]) -> tuple[Any, list[tuple[str, bool]]]:
    """A handler of ``cls`` whose socket records each message's type and
    whether the handler's session was open when it was sent."""
    session = _TrackedSession()
    sent: list[tuple[str, bool]] = []

    async def send_text(payload: str) -> None:
        sent.append((json.loads(payload)["type"], session.open))

    socket = AsyncMock()
    socket.send_text.side_effect = send_text
    return cls(socket, uuid4(), lambda: session), sent  # type: ignore[arg-type]


async def test_a_relay_progress_handler_answers_once_its_session_is_closed():
    """The session of a holder's progress handler holds the team's row lock: a
    socket that stalls on an acknowledgement must not hold the row with it, so
    what the handler answers leaves once the session is closed, in order."""
    handler, sent = _handler_on_a_tracked_session(RelayModHandler)

    async with handler._progress_session():
        await handler._send_event_flag_ack(7)
        await handler._send_zone_query_ack(8)
        await handler._send_condition(ErrorCode.WRONG_SAVE)
        assert sent == []

    assert sent == [("event_flag_ack", False), ("zone_query_ack", False), ("error", False)]
    # Outside a progress session nothing is held.
    await handler._send_event_flag_ack(9)
    assert sent[-1] == ("event_flag_ack", False) and len(sent) == 4


async def test_a_relay_progress_handler_that_fails_still_answers():
    handler, sent = _handler_on_a_tracked_session(RelayModHandler)

    with pytest.raises(RuntimeError):
        async with handler._progress_session():
            await handler._send_event_flag_ack(7)
            raise RuntimeError("the commit failed")

    assert sent == [("event_flag_ack", False)]


# Each progress message with the answer the shared handler gives it from
# inside its session, on the stubs of ``_progress_handler``.
_ANSWERED_IN_SESSION = [
    (
        "_handle_zone_query",
        {"type": "zone_query", "message_id": 5, "grace_entity_id": 1},
        "zone_query_ack",
    ),
    (
        "_handle_event_flag",
        {"type": "event_flag", "flag_id": 1, "message_id": 6, "igt_ms": 10},
        "event_flag_ack",
    ),
    (
        "_handle_status_update",
        {"type": "status_update", "igt_ms": MAX_FRESH_IGT_MS + 1},
        "error",
    ),
]


def _progress_handler(cls: type[RaceModHandler]) -> tuple[Any, list[tuple[str, bool]]]:
    """A handler on a tracked session whose loads need no database: no entity
    for a zone_query, and for the two others a run that has not begun, which
    the shared handler answers before it writes anything."""
    handler, sent = _handler_on_a_tracked_session(cls)
    entity = SimpleNamespace(zone_history=None, igt_ms=0)
    handler._load_entity = AsyncMock(return_value=None)
    handler._load_entity_for_event_flag = AsyncMock(return_value=entity)
    handler._validate_for_event_flag = AsyncMock(return_value=True)
    handler._load_entity_for_status_update = AsyncMock(return_value=entity)
    handler._validate_for_status_update = AsyncMock(return_value=True)
    return handler, sent


@pytest.mark.parametrize("method,message,answer", _ANSWERED_IN_SESSION)
async def test_the_shared_handlers_answer_a_relay_holder_once_their_session_is_closed(
    method, message, answer
):
    """The shared handler as the holder's message reaches it: its session is
    the one that locks the team's row."""
    handler, sent = _progress_handler(RelayModHandler)

    await getattr(BaseModHandler, method)(handler, message)

    assert sent == [(answer, False)]


@pytest.mark.parametrize("method,message,answer", _ANSWERED_IN_SESSION)
async def test_the_shared_handlers_answer_a_solo_runner_as_they_go(method, message, answer):
    """No row is locked on a solo race: nothing about its answers changed."""
    handler, sent = _progress_handler(RaceModHandler)

    await getattr(BaseModHandler, method)(handler, message)

    assert sent == [(answer, True)]


async def test_a_member_whose_socket_is_removed_loses_its_readiness():
    room = RaceRoom(race_id=uuid4())
    first, second = uuid4(), uuid4()
    for pid in (first, second):
        socket = AsyncMock()
        socket.send_text.side_effect = RuntimeError("gone")
        room.mods[pid] = ModConnection(websocket=socket, participant_id=pid, user_id=uuid4())
        room.relay_ready.add(pid)

    assert await room.send_to_mod(first, "{}") is False  # evicted on a failed send
    await room.broadcast_to_mods("{}")  # evicted on a failed broadcast
    assert (room.mods, room.relay_ready) == ({}, set())

    rooms = ConnectionManager()
    race_id, third = uuid4(), uuid4()
    await rooms.connect_mod(race_id, third, uuid4(), AsyncMock())
    rooms.rooms[race_id].relay_ready.add(third)
    await rooms.connect_mod(race_id, third, uuid4(), AsyncMock())  # replaced by a new socket
    assert rooms.rooms[race_id].relay_ready == set()
    await asyncio.sleep(0)  # the evicted sockets' background closes


async def test_a_replaced_socket_leaving_after_its_replacement_is_not_a_second_departure(
    monkeypatch,
):
    """A ghost's close runs in the background, so its handler can exit after
    the connection that replaced it has left already (a second drop within
    the ghost's close timeout). The replacement's exit was the member's: the
    ghost's must not stamp the member offline again later, which would push
    back a holder's 60 s wait. A room kept by a spectator lets both exits
    find it."""
    rooms = ConnectionManager()
    race_id, pid, uid = uuid4(), uuid4(), uuid4()
    monkeypatch.setattr(relay_mod_ws, "manager", rooms)
    departures: list[bool] = []

    async def changed(session_maker: Any, room: Any, participant_id: UUID, **kw: Any) -> None:
        departures.append(kw["connected"])

    async def unregister(self: RelayModHandler) -> None:  # the base exit, without its DB work
        assert self._participant_id is not None
        await rooms.disconnect_mod(self._race_id, self._participant_id, self.websocket)

    monkeypatch.setattr(relay_mod_ws, "member_connection_changed", changed)
    monkeypatch.setattr(relay_mod_ws.RaceModHandler, "_on_disconnect", unregister)
    spectator = SpectatorConnection(websocket=AsyncMock())
    rooms.get_or_create_room(race_id).spectators = {spectator.connection_id: spectator}
    ghost, fresh = (RelayModHandler(AsyncMock(), race_id, MagicMock()) for _ in range(2))
    for handler in (ghost, fresh):
        handler._participant_id = pid
        handler._mod_connection = await rooms.connect_mod(race_id, pid, uid, handler.websocket)
    await asyncio.sleep(0)  # the ghost's background close

    await fresh._on_disconnect()
    await ghost._on_disconnect()

    assert departures == [False]


def test_relay_ready_reports_a_member_waiting_at_the_chapel(relay_race, mods):
    holder, waiting = mods[_pid(relay_race, 0, 0)], mods[_pid(relay_race, 0, 1)]

    waiting.send({"type": "relay_ready", "ready": True})
    holder.receive_until("relay_update", lambda m: _me(m, waiting.participant_id)["ready"])
    waiting.send({"type": "relay_ready", "ready": False})

    assert _me(holder.receive_until("relay_update"), waiting.participant_id)["ready"] is False


def test_holder_disconnect_drops_its_release_and_a_reconnect_ends_the_wait(
    integration_client, relay_race, mods
):
    member = relay_race["teams"][0]["members"][0]
    holder_id, waiting = member["participant_id"], mods[_pid(relay_race, 0, 1)]
    _make_receiver(waiting)
    _release(mods[holder_id], waiting.participant_id)

    mods[holder_id].disconnect()
    gone = waiting.receive_until("relay_update", _holder_gone)
    assert gone["relay"]["baton_free_in_s"] == 60
    assert load_team(relay_race).holder_offline_since is not None
    mods[holder_id].close()

    holder = mods[holder_id] = RelayModClient.connect(
        integration_client, relay_race["race_id"], member["mod_token"], holder_id
    )
    auth_ok = holder.auth(protocol_version="1.19")
    # Built before its socket is registered, it still reads the runner connected.
    assert (auth_ok["relay"]["role"], auth_ok["relay"]["holder_online"]) == ("holder", True)
    assert (auth_ok["relay"]["baton_free_in_s"], _me(auth_ok, holder_id)["online"]) == (None, True)
    back = waiting.receive_until("relay_update", lambda m: m["relay"]["holder_online"])
    assert back["relay"]["baton_free_in_s"] is None
    assert load_team(relay_race).holder_offline_since is None
    # The release died with the old socket.
    assert _release(holder, waiting.participant_id)["to_name"] == "Relay Runner 1"


# --- Rules and locks ---


def test_team_defeat_flags_name_each_killed_boss_once():
    graph = progress_graph()
    graph["nodes"][PLAIN_NODE]["defeat_flag"] = 10000700
    history = [
        {"node_id": START_NODE, "type": "spawn"},
        {"node_id": PLAIN_NODE, "boss_kill_igt_ms": 30_000},
        {"node_id": BOSS_NODE, "boss_kill_igt_ms": 50_000},
        {"node_id": BOSS_NODE, "type": "backtrack"},
        {"node_id": "gone_from_the_graph", "boss_kill_igt_ms": 60_000},
    ]

    assert team_defeat_flags(graph, history) == [10000700, BOSS_FLAG]
    assert team_defeat_flags(graph, None) == []


def test_progress_relay_updates_are_sent_under_the_relay_section(
    monkeypatch, integration_client, relay_race
):
    """The relay_update a progress message triggers (the team's first report,
    a teammate's validation, a gate, a kill) is read and sent under the race's
    relay lock, as the baton operations' are: read before a flip's commit and
    delivered after its relay_take, it would name the giver as holder, and the
    receiver's mod would give the take up. The interleaving cannot be forced
    through the test client (the server's loop runs on another thread, and a
    send cannot be paused between its read and its delivery without stalling
    that loop), so each send records whether the lock is held."""
    held: list[bool] = []
    send = relay_mod_ws.send_relay_updates

    async def spy(session_maker: Any, race_id: UUID, team_id: UUID, **kwargs: Any) -> None:
        room = manager.get_room(race_id)
        held.append(room is not None and room.relay_lock.locked())
        await send(session_maker, race_id, team_id, **kwargs)

    monkeypatch.setattr(relay_mod_ws, "send_relay_updates", spy)
    mods = _started_before_any_report(integration_client, relay_race)
    try:
        holder, waiting = mods[_pid(relay_race, 0, 0)], mods[_pid(relay_race, 0, 1)]
        holder.send_status_update(igt_ms=1_000, death_count=0)
        holder.receive_until("relay_update", lambda m: m["relay"]["team_status"] == "playing")
        _validate(waiting)
        _gate(holder, FOG_FLAG, 20_000, 1)
        _kill(holder, 40_000, 2)
        barrier(holder)
    finally:
        for mod in mods.values():
            mod.close()

    # The first report, the validation, the gate and the kill.
    assert held == [True, True, True, True]


def test_flips_and_progress_writes_lock_the_team_row():
    """A flip and a progress write of one team are ordered by the database
    (SQLite ignores the lock, so the PostgreSQL statements are checked)."""
    handler = RelayModHandler(MagicMock(), uuid4(), MagicMock())
    handler._participant_id = uuid4()
    statements = [
        handler._team_select(),
        relay_ws.team_for_update(participant_id=uuid4()),
        relay_ws.team_for_update(team_id=uuid4()),
    ]

    for statement in statements:
        assert str(statement.compile(dialect=postgresql.dialect())).endswith(
            "FOR UPDATE OF relay_teams"
        )
