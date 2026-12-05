"""Relay pull: a waiting runner takes the baton from a holder who is online.

The server turns the take request into a handoff it starts itself: the holder
gets the ``relay_release`` its own menu would cause, marked ``pulled``, and the
runner who asked always hears how it ended."""

import asyncio
import time
from typing import Any
from uuid import UUID, uuid4

import pytest

import speedfog_racing.websocket.race.relay as relay_ws
from speedfog_racing.models import ParticipantStatus
from speedfog_racing.services.relay import relay_cap
from speedfog_racing.websocket.race.manager import manager

from . import test_integration as _integration
from .relay_fixtures import (
    PROGRESS_TOTAL_LAYERS,
    RelayModClient,
    barrier,
    fail_the_next_team_commit,
    load_team,
    lost_connection,
    patch_member,
    patch_team,
    setup_relay_race,
    started_mods,
)
from .relay_fixtures import make_receiver as _make_receiver
from .relay_fixtures import set_ready as _set_ready
from .relay_fixtures import validate as _validate

integration_db = _integration.integration_db
integration_client = _integration.integration_client

STATE = {"grace_flags": [71000, 76101]}
CAP = relay_cap(PROGRESS_TOTAL_LAYERS, 2)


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


def _pid(relay_race: dict[str, Any], team: int, member: int) -> str:
    pid: str = relay_race["teams"][team]["members"][member]["participant_id"]
    return pid


def _pull(asker: RelayModClient, holder_id: str | None) -> None:
    asker.send({"type": "relay_take_request", "holder_id": holder_id})


def _answer(holder: RelayModClient, release: dict[str, Any], *, igt_ms: int = 5_000) -> None:
    holder.send(
        {
            "type": "relay_state",
            "handoff_id": release["handoff_id"],
            "state": STATE,
            "igt_ms": igt_ms,
        }
    )


def _taken(mod: RelayModClient, take: dict[str, Any]) -> None:
    mod.send({"type": "relay_taken", "handoff_id": take["handoff_id"]})
    barrier(mod)


def _refusal(mod: RelayModClient) -> str:
    code: str = mod.receive_until("relay_refused")["code"]
    return code


def _first_of(mod: RelayModClient, types: tuple[str, ...]) -> dict[str, Any]:
    for _ in range(50):
        msg = mod.receive()
        if msg["type"] in types:
            return msg
    raise TimeoutError(f"none of {types}")


def _no_release_reached(holder: RelayModClient) -> bool:
    barrier(holder)
    return not [m for m in holder.skipped if m["type"] == "relay_release"]


def _pending(relay_race: dict[str, Any]) -> relay_ws.PendingHandoff | None:
    room = manager.get_room(UUID(relay_race["race_id"]))
    assert room is not None
    return room.relay_pending.get(UUID(relay_race["teams"][0]["id"]))


# --- The start of a pull ---


def test_a_waiting_runner_pulls_the_baton_from_an_online_holder(relay_race, mods):
    holder, asker = mods[_pid(relay_race, 0, 0)], mods[_pid(relay_race, 0, 1)]
    _make_receiver(asker)

    _pull(asker, holder.participant_id)

    release = holder.receive_until("relay_release")
    assert (release["to_name"], release["pulled"]) == ("Relay Runner 1", True)
    _answer(holder, release)
    take = asker.receive_until("relay_take")
    assert take["state"] == STATE
    assert load_team(relay_race).holder_id == UUID(asker.participant_id)
    _taken(asker, take)


@pytest.mark.parametrize(
    "case,code",
    [
        ("no_holder_id", "holder_online"),
        ("stale_holder_id", "holder_changed"),
        ("holder_offline", "holder_online"),
        ("asker_is_holder", "holder_online"),
        ("asker_not_validated", "not_validated"),
        ("asker_not_ready", "not_ready"),
        ("asker_at_cap", "at_cap"),
    ],
)
def test_pull_refusals(relay_race, mods, case, code):
    holder_id = _pid(relay_race, 0, 0)
    holder, asker = mods[holder_id], mods[_pid(relay_race, 0, 1)]
    if case == "asker_not_validated":
        _set_ready(asker)
    elif case == "asker_not_ready":
        _validate(asker)
    else:
        _make_receiver(asker)
    if case == "asker_at_cap":
        patch_member(relay_race, asker.participant_id, relay_zones=CAP)
    named: str | None = holder_id
    if case == "no_holder_id":
        named = None
    elif case == "stale_holder_id":
        named = str(uuid4())
    if case == "holder_offline":
        holder.disconnect()
    if case == "asker_is_holder":
        asker = holder

    _pull(asker, named)

    assert _refusal(asker) == code
    assert load_team(relay_race).holder_id == UUID(holder_id)
    if case != "holder_offline":
        assert _no_release_reached(holder)


def test_a_pull_aimed_at_a_baton_gone_free_takes_it(relay_race, mods):
    holder, asker = mods[_pid(relay_race, 0, 0)], mods[_pid(relay_race, 0, 1)]
    _make_receiver(asker)
    patch_team(relay_race, baton_free=True)

    _pull(asker, holder.participant_id)

    take = asker.receive_until("relay_take")
    assert load_team(relay_race).holder_id == UUID(asker.participant_id)
    _taken(asker, take)
    assert _no_release_reached(holder)


def test_two_pulls_at_once_start_one_release(trio_race, trio_mods):
    holder_id = _pid(trio_race, 0, 0)
    holder = trio_mods[holder_id]
    first, second = trio_mods[_pid(trio_race, 0, 1)], trio_mods[_pid(trio_race, 0, 2)]
    _make_receiver(first)
    _make_receiver(second)

    _pull(first, holder_id)
    _pull(second, holder_id)

    release = holder.receive_until("relay_release")
    assert _no_release_reached(holder)
    winner = first if release["to_name"] == "Relay Runner 1" else second
    loser = second if winner is first else first
    assert _refusal(loser) == "busy"
    _answer(holder, release)
    take = winner.receive_until("relay_take")
    assert load_team(trio_race).holder_id == UUID(winner.participant_id)
    _taken(winner, take)


def test_a_pull_blocks_other_requests_past_its_expiry(trio_race, trio_mods):
    holder_id = _pid(trio_race, 0, 0)
    holder = trio_mods[holder_id]
    asker, third = trio_mods[_pid(trio_race, 0, 1)], trio_mods[_pid(trio_race, 0, 2)]
    _make_receiver(asker)
    _make_receiver(third)
    _pull(asker, holder_id)
    release = holder.receive_until("relay_release")
    pending = _pending(trio_race)
    assert pending is not None and pending.pulled
    # Its 15 s are over, its timer not fired yet.
    pending.expires_at = time.monotonic() - 1

    holder.send({"type": "relay_state", "handoff_id": None, "state": STATE, "igt_ms": 3_000})
    barrier(holder)
    assert _pending(trio_race) is pending
    holder.send({"type": "relay_handoff_request", "to_participant_id": third.participant_id})
    assert _refusal(holder) == "busy"
    _pull(third, holder_id)
    assert _refusal(third) == "busy"

    _answer(holder, release)
    take = asker.receive_until("relay_take")
    assert load_team(trio_race).holder_id == UUID(asker.participant_id)
    _taken(asker, take)


def test_an_unanswered_pull_tells_the_asker(monkeypatch, relay_race, mods):
    monkeypatch.setattr(relay_ws, "RELAY_RELEASE_TIMEOUT_S", 0.05)
    holder_id = _pid(relay_race, 0, 0)
    holder, asker = mods[holder_id], mods[_pid(relay_race, 0, 1)]
    _make_receiver(asker)
    _pull(asker, holder_id)
    holder.receive_until("relay_release")

    assert _refusal(asker) == "holder_unresponsive"

    assert load_team(relay_race).holder_id == UUID(holder_id)
    assert _pending(relay_race) is None
    _pull(asker, holder_id)
    assert holder.receive_until("relay_release")["pulled"] is True
    assert _refusal(asker) == "holder_unresponsive"


def test_a_pull_timer_that_fails_still_answers_and_frees_the_team(monkeypatch, relay_race, mods):
    """A database error when the pull's timer fires: the asker still hears how
    it ended, and the release, which never expires by itself, does not stay in
    flight to make every later request ``busy``."""
    monkeypatch.setattr(relay_ws, "RELAY_RELEASE_TIMEOUT_S", 0.05)
    failed: list[UUID] = []
    real = relay_ws._locked_team

    async def flaky(db: Any, graph_json: Any, **found_by: Any) -> Any:
        # Only the timer finds its team by id.
        if found_by.get("team_id") is not None and not failed:
            failed.append(found_by["team_id"])
            raise lost_connection()
        return await real(db, graph_json, **found_by)

    monkeypatch.setattr(relay_ws, "_locked_team", flaky)
    holder_id = _pid(relay_race, 0, 0)
    holder, asker = mods[holder_id], mods[_pid(relay_race, 0, 1)]
    _make_receiver(asker)
    _pull(asker, holder_id)
    holder.receive_until("relay_release")

    assert _refusal(asker) == "holder_unresponsive"
    assert failed
    assert _pending(relay_race) is None
    # The team is not wedged: the holder's own menu works again.
    holder.send({"type": "relay_handoff_request", "to_participant_id": asker.participant_id})
    assert holder.receive_until("relay_release")["pulled"] is False


async def test_a_pulled_release_expires_only_once_its_timer_is_gone() -> None:
    async def idle() -> None:
        await asyncio.sleep(3600)

    timer = asyncio.create_task(idle())
    pending = relay_ws.PendingHandoff(
        handoff_id="h1",
        team_id=uuid4(),
        giver_id=uuid4(),
        target_id=uuid4(),
        phase="release",
        expires_at=0.0,
        timer=timer,
        pulled=True,
    )
    far = time.monotonic() + 3600
    assert not pending.expired(far)
    timer.cancel()
    with pytest.raises(asyncio.CancelledError):
        await timer
    assert pending.expired(time.monotonic())


# --- Every pull ends with one answer to the runner who asked ---


def _pulled(
    relay_race: dict[str, Any], mods: dict[str, RelayModClient]
) -> tuple[RelayModClient, RelayModClient, dict[str, Any]]:
    """Team 0's second member pulls the baton from its first: (holder, asker, release)."""
    holder, asker = mods[_pid(relay_race, 0, 0)], mods[_pid(relay_race, 0, 1)]
    _make_receiver(asker)
    _pull(asker, holder.participant_id)
    return holder, asker, holder.receive_until("relay_release")


def _still_holds(holder: RelayModClient) -> list[dict[str, Any]]:
    """The holder is told it still holds the baton; the messages it got before."""
    holder.receive_until("relay_update", lambda m: m["relay"]["role"] == "holder")
    return holder.skipped


def test_a_pull_answered_after_the_asker_left_the_roundtable_flips_nothing(relay_race, mods):
    holder, asker, release = _pulled(relay_race, mods)
    asker.send({"type": "relay_ready", "ready": False})
    barrier(asker)

    _answer(holder, release)

    assert _refusal(asker) == "not_ready"
    _still_holds(holder)
    assert load_team(relay_race).holder_id == UUID(holder.participant_id)


def test_a_pull_whose_asker_reached_the_cap_tells_only_the_asker(relay_race, mods):
    holder, asker, release = _pulled(relay_race, mods)
    patch_member(relay_race, asker.participant_id, relay_zones=CAP)

    _answer(holder, release)

    assert _refusal(asker) == "at_cap"
    before = _still_holds(holder)
    barrier(holder)
    assert not [m for m in before + holder.skipped if m["type"] == "relay_refused"]
    assert load_team(relay_race).holder_id == UUID(holder.participant_id)


def test_a_pull_answered_on_an_implausible_igt_tells_the_asker(relay_race, mods):
    holder, asker, release = _pulled(relay_race, mods)

    _answer(holder, release, igt_ms=900_000)

    assert _refusal(asker) == "holder_unresponsive"
    _still_holds(holder)
    assert load_team(relay_race).holder_id == UUID(holder.participant_id)


def test_a_holder_disconnect_ends_a_pull(relay_race, mods):
    holder, asker, _ = _pulled(relay_race, mods)

    holder.disconnect()

    assert _refusal(asker) == "holder_unresponsive"
    assert _pending(relay_race) is None


def test_a_member_out_ends_a_pull(integration_client, relay_race, mods):
    holder, asker, _ = _pulled(relay_race, mods)
    user = relay_race["teams"][0]["members"][0]["user"]

    response = integration_client.post(
        f"/api/races/{relay_race['race_id']}/abandon",
        headers={"Authorization": f"Bearer {user.api_token}"},
    )

    assert response.status_code == 200, response.json()
    assert _refusal(asker) == "holder_unresponsive"
    assert _pending(relay_race) is None


def test_a_finished_team_hears_nothing_from_its_pull_timer(monkeypatch, relay_race, mods):
    monkeypatch.setattr(relay_ws, "RELAY_RELEASE_TIMEOUT_S", 1.0)
    _, asker, _ = _pulled(relay_race, mods)
    patch_team(relay_race, status=ParticipantStatus.FINISHED)

    time.sleep(1.3)

    assert _pending(relay_race) is None
    barrier(asker)
    assert not [m for m in asker.skipped if m["type"] == "relay_refused"]


def test_a_finished_team_hears_nothing_from_its_holders_answer(relay_race, mods):
    holder, asker, release = _pulled(relay_race, mods)
    patch_team(relay_race, status=ParticipantStatus.FINISHED)

    _answer(holder, release)
    barrier(holder)

    assert _pending(relay_race) is None
    barrier(asker)
    assert not [m for m in asker.skipped if m["type"] in ("relay_refused", "relay_take")]


def test_a_failed_flip_on_a_pull_tells_the_asker(monkeypatch, relay_race, mods):
    holder, asker, release = _pulled(relay_race, mods)
    armed = fail_the_next_team_commit(monkeypatch)

    _answer(holder, release)

    assert _refusal(asker) == "holder_unresponsive"
    assert not armed
    _still_holds(holder)
    assert load_team(relay_race).holder_id == UUID(holder.participant_id)


def test_a_pull_survives_the_askers_reconnection(integration_client, relay_race, mods):
    holder, asker, release = _pulled(relay_race, mods)
    member = relay_race["teams"][0]["members"][1]
    asker.disconnect()
    asker.close()
    asker = mods[asker.participant_id] = RelayModClient.connect(
        integration_client, relay_race["race_id"], member["mod_token"], member["participant_id"]
    )
    assert asker.auth(protocol_version="1.19")["type"] == "auth_ok"
    _set_ready(asker)

    _answer(holder, release)

    take = asker.receive_until("relay_take")
    assert load_team(relay_race).holder_id == UUID(asker.participant_id)
    _taken(asker, take)
