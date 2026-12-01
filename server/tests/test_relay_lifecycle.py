"""Relay lifecycle: a member going out (abandon, removal, disqualification,
inactivity), a team going out, the forced end and a server restart."""

import asyncio
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from typing import Any
from unittest.mock import AsyncMock, MagicMock
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select, update
from sqlalchemy.dialects import postgresql
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

import speedfog_racing.api.races as races_api
import speedfog_racing.services.inactivity_monitor as monitor
import speedfog_racing.websocket.race.mod as mod_ws
import speedfog_racing.websocket.race.relay as relay_ws
from speedfog_racing.api.relay_teams import vacate_team
from speedfog_racing.database import Base
from speedfog_racing.models import (
    TERMINAL_PARTICIPANT_STATUSES,
    ChatChannel,
    ChatMessage,
    Participant,
    ParticipantStatus,
    Race,
    RaceStatus,
    RelayTeam,
    User,
    UserRole,
)
from speedfog_racing.services.relay import (
    baton_free_in_s,
    is_active_member,
    race_teams_for_update,
)
from speedfog_racing.services.sanctions_service import disqualify
from speedfog_racing.websocket.race.manager import ModConnection, RaceRoom, manager
from speedfog_racing.websocket.race.relay_mod import RelayModHandler

from . import test_integration as _integration
from .relay_fixtures import (
    FOG_FLAG,
    SECOND_FOG_FLAG,
    THIRD_FOG_FLAG,
    RelayModClient,
    barrier,
    connect_spectator,
    load_member,
    load_members,
    load_race,
    load_team,
    make_receiver,
    make_relay_race,
    make_relay_seed,
    member_view,
    pass_gate,
    patch_member,
    patch_race,
    patch_team,
    progress_graph,
    run_relay_race,
    setup_relay_race,
    start_relay,
    started_mods,
    validate,
)

integration_db = _integration.integration_db
integration_client = _integration.integration_client

STATE = {"grace_flags": []}


def _twelve_layers() -> dict[str, Any]:
    graph = progress_graph()
    graph["total_layers"] = 12
    return graph


@pytest.fixture
def relay_race(integration_db, integration_client):
    return setup_relay_race(integration_db)


@pytest.fixture
def mods(integration_client, relay_race):
    yield from started_mods(integration_client, relay_race)


@pytest.fixture
def trio(integration_db, integration_client):
    """Two teams of three on a 12-layer seed: cap 5, and 7 once a member is out."""
    return setup_relay_race(integration_db, team_size=3, graph=_twelve_layers())


@pytest.fixture
def trio_mods(integration_client, trio):
    yield from started_mods(integration_client, trio)


def _member(relay_race: dict[str, Any], team: int, index: int) -> dict[str, Any]:
    member: dict[str, Any] = relay_race["teams"][team]["members"][index]
    return member


def _auth(user: User) -> dict[str, str]:
    return {"Authorization": f"Bearer {user.api_token}"}


def _abandon(client, relay_race: dict[str, Any], team: int, index: int) -> None:
    user = _member(relay_race, team, index)["user"]
    response = client.post(f"/api/races/{relay_race['race_id']}/abandon", headers=_auth(user))
    assert response.status_code == 200, response.json()


def _take(mod: RelayModClient) -> None:
    """Take the free baton and acknowledge it (no take timer left behind)."""
    mod.send({"type": "relay_take_request"})
    take = mod.receive_until("relay_take")
    mod.send({"type": "relay_taken", "handoff_id": take["handoff_id"]})
    barrier(mod)


def _chat(relay_race: dict[str, Any]) -> list[tuple[ChatChannel, str]]:
    async def read() -> list[tuple[ChatChannel, str]]:
        async with relay_race["db"]() as db:
            result = await db.execute(
                select(ChatMessage)
                .where(ChatMessage.race_id == UUID(relay_race["race_id"]))
                .order_by(ChatMessage.created_at)
            )
            return [(m.channel, m.message) for m in result.scalars()]

    return asyncio.run(read())


def _statuses(members: list[Participant]) -> dict[str, ParticipantStatus]:
    return {str(m.id): m.status for m in members}


# --- A member out ---


def test_holder_abandon_frees_the_baton_at_once(integration_client, trio, trio_mods):
    holder = _member(trio, 0, 0)
    waiting = trio_mods[_member(trio, 0, 1)["participant_id"]]
    make_receiver(waiting)
    validate(trio_mods[_member(trio, 0, 2)["participant_id"]])  # plays: shares the cap

    _abandon(integration_client, trio, 0, 0)

    upd = waiting.receive_until("relay_update", lambda m: m["relay"]["holder_id"] is None)
    # 12 layers, 2 members left: no 60 s wait, the cap recomputed.
    assert (upd["relay"]["baton_free_in_s"], upd["relay"]["cap"]) == (0, 7)
    assert member_view(upd, holder["participant_id"])["status"] == "abandoned"
    assert (ChatChannel.PUBLIC, "Relay Runner 0 has abandoned the race.") in _chat(trio)
    _take(waiting)
    assert load_team(trio).holder_id == UUID(waiting.participant_id)


def test_abandon_lifts_the_cap_lock_of_a_remaining_holder(integration_client, trio, trio_mods):
    holder_id = _member(trio, 0, 0)["participant_id"]
    for index in (1, 2):  # the whole team plays: cap 5
        validate(trio_mods[_member(trio, 0, index)["participant_id"]])
    patch_member(trio, holder_id, relay_zones=5)  # at the cap of a team of 3

    _abandon(integration_client, trio, 0, 2)

    upd = trio_mods[holder_id].receive_until("relay_update", lambda m: m["relay"]["cap"] == 7)
    assert (upd["relay"]["role"], upd["relay"]["gates_locked"]) == ("holder", False)
    assert load_team(trio).holder_id == UUID(holder_id)


def test_team_is_out_when_its_last_member_abandons_and_the_race_can_end(
    integration_client, relay_race, mods
):
    patch_team(relay_race, 1, status=ParticipantStatus.FINISHED)
    for member in relay_race["teams"][1]["members"]:
        patch_member(relay_race, member["participant_id"], status=ParticipantStatus.FINISHED)

    _abandon(integration_client, relay_race, 0, 0)
    assert load_team(relay_race).status == ParticipantStatus.PLAYING  # one member left
    _abandon(integration_client, relay_race, 0, 1)

    assert load_team(relay_race).status == ParticipantStatus.ABANDONED
    assert load_race(relay_race).status == RaceStatus.FINISHED  # the other team had finished
    # The team's mods learn their race is over and lower their lock.
    mods[_member(relay_race, 0, 1)["participant_id"]].receive_until(
        "relay_update", lambda m: m["relay"]["team_status"] == "abandoned"
    )
    assert (ChatChannel.PUBLIC, "Team 1 is out.") in _chat(relay_race)


def test_a_member_who_shows_up_late_joins_the_run_and_the_cap(integration_client, integration_db):
    trio = setup_relay_race(integration_db, team_size=3, graph=_twelve_layers())
    late = _member(trio, 0, 2)["participant_id"]
    holder_id = _member(trio, 0, 0)["participant_id"]
    patch_member(trio, late, status=ParticipantStatus.REGISTERED)
    mods: dict[str, RelayModClient] = {}
    try:
        for team in trio["teams"]:
            for member in team["members"]:
                if member["participant_id"] == late:
                    continue
                mod = RelayModClient.connect(
                    integration_client,
                    trio["race_id"],
                    member["mod_token"],
                    member["participant_id"],
                )
                mods[member["participant_id"]] = mod
                assert mod.auth(protocol_version="1.19")["type"] == "auth_ok"
        started = integration_client.post(
            f"/api/races/{trio['race_id']}/start", headers=_auth(trio["organizer"])
        )
        assert started.status_code == 200, started.json()
        holder = mods[holder_id]
        upd = holder.receive_until("relay_update", lambda m: m["relay"]["team_status"] == "ready")
        # Still in the race, not out: it may show up later.
        assert member_view(upd, late)["status"] == "registered"
        patch_race(trio, started_at=datetime.now(UTC) - timedelta(seconds=1))
        holder.send_status_update(igt_ms=1_000, death_count=0)
        holder.receive_until("relay_update", lambda m: m["relay"]["team_status"] == "playing")
        validate(mods[_member(trio, 0, 1)["participant_id"]])
        # Two runners play on 12 layers; the absent one takes no share.
        holder.receive_until("relay_update", lambda m: m["relay"]["cap"] == 7)

        late_mod = RelayModClient.connect(
            integration_client, trio["race_id"], _member(trio, 0, 2)["mod_token"], late
        )
        mods[late] = late_mod
        assert late_mod.auth(protocol_version="1.19")["type"] == "auth_ok"
        late_mod.send_ready()
        barrier(late_mod)
        barrier(holder)
        # Connected is not playing: the cap waits for its validated save.
        caps = {m["relay"]["cap"] for m in holder.skipped if m["type"] == "relay_update"}
        assert caps <= {7}
        assert load_member(trio, late).status == ParticipantStatus.READY

        # Its first report validates its fresh save: it plays for its team, and
        # the holder's mod learns the cap of three runners.
        late_mod.send_status_update(igt_ms=2_000, death_count=0)
        late_mod.receive_until("relay_update", lambda m: member_view(m, late)["validated"])
        assert load_member(trio, late).status == ParticipantStatus.PLAYING
        holder.receive_until("relay_update", lambda m: m["relay"]["cap"] == 5)
    finally:
        for mod in mods.values():
            mod.close()


def test_a_ready_read_before_the_member_went_out_leaves_them_out(
    integration_client, integration_db, monkeypatch
):
    # A member still registered while the race runs: their mod's ready is read,
    # then the no-show rule (or the organizer) takes them out before it is
    # written. The write must not bring them back.
    trio = setup_relay_race(integration_db, team_size=3, graph=_twelve_layers())
    late = _member(trio, 0, 2)["participant_id"]
    patch_member(trio, late, status=ParticipantStatus.REGISTERED)
    patch_race(trio, status=RaceStatus.RUNNING, started_at=datetime.now(UTC))
    real_load = mod_ws._load_participant
    armed = {"on": False}

    async def load_then_go_out(db, participant_id):
        participant = await real_load(db, participant_id)
        if armed["on"] and participant is not None and str(participant.id) == late:
            armed["on"] = False
            async with trio["db"]() as other:
                await other.execute(
                    update(Participant)
                    .where(Participant.id == participant.id)
                    .values(status=ParticipantStatus.ABANDONED)
                )
                await other.commit()
        return participant

    monkeypatch.setattr(mod_ws, "_load_participant", load_then_go_out)
    late_mod = RelayModClient.connect(
        integration_client, trio["race_id"], _member(trio, 0, 2)["mod_token"], late
    )
    try:
        assert late_mod.auth(protocol_version="1.19")["type"] == "auth_ok"
        armed["on"] = True
        late_mod.send_ready()
        barrier(late_mod)
    finally:
        late_mod.close()
    assert not armed["on"]  # the ready was read before the write
    assert load_member(trio, late).status == ParticipantStatus.ABANDONED


def test_a_team_stays_in_while_a_member_may_still_show_up(integration_client, integration_db):
    relay_race = setup_relay_race(integration_db)
    late = _member(relay_race, 0, 1)["participant_id"]
    patch_member(relay_race, late, status=ParticipantStatus.REGISTERED)
    mods = start_relay(integration_client, relay_race)
    try:
        _abandon(integration_client, relay_race, 0, 0)
        # Its only runner is out, but the absent member may still connect and
        # take the free baton (the no-show rule takes them out otherwise).
        team = load_team(relay_race)
        assert (team.status, team.holder_id, team.baton_free) == (
            ParticipantStatus.PLAYING,
            None,
            True,
        )
        assert load_member(relay_race, late).status == ParticipantStatus.REGISTERED
    finally:
        for mod in mods.values():
            mod.close()


def test_a_registered_member_validated_plays_even_without_a_ready(
    integration_client, integration_db
):
    # A report that comes before the mod's ready (or without it) still brings
    # them in: a member who passed the fresh-save gate is no no-show.
    trio = setup_relay_race(integration_db, team_size=3, graph=_twelve_layers())
    late = _member(trio, 0, 2)["participant_id"]
    patch_member(trio, late, status=ParticipantStatus.REGISTERED)
    mods: dict[str, RelayModClient] = {}
    try:
        for team in trio["teams"]:
            for member in team["members"]:
                mod = RelayModClient.connect(
                    integration_client,
                    trio["race_id"],
                    member["mod_token"],
                    member["participant_id"],
                )
                mods[member["participant_id"]] = mod
                assert mod.auth(protocol_version="1.19")["type"] == "auth_ok"
        started = integration_client.post(
            f"/api/races/{trio['race_id']}/start", headers=_auth(trio["organizer"])
        )
        assert started.status_code == 200, started.json()
        patch_race(trio, started_at=datetime.now(UTC) - timedelta(seconds=1))
        mods[late].send_status_update(igt_ms=2_000, death_count=0)
        mods[late].receive_until("relay_update", lambda m: member_view(m, late)["validated"])
        assert load_member(trio, late).status == ParticipantStatus.PLAYING
    finally:
        for mod in mods.values():
            mod.close()


def test_organizer_removes_a_member_during_the_race(integration_client, trio, trio_mods):
    pid = _member(trio, 0, 1)["participant_id"]
    for index in (1, 2):  # the whole team plays: cap 5
        validate(trio_mods[_member(trio, 0, index)["participant_id"]])

    response = integration_client.delete(
        f"/api/races/{trio['race_id']}/participants/{pid}", headers=_auth(trio["organizer"])
    )

    assert response.status_code == 204
    member = load_member(trio, pid)
    assert member.status == ParticipantStatus.ABANDONED
    assert member.relay_team_id == UUID(trio["teams"][0]["id"])  # the row is kept
    holder = trio_mods[_member(trio, 0, 0)["participant_id"]]
    holder.receive_until("relay_update", lambda m: m["relay"]["cap"] == 7)
    assert (ChatChannel.PARTICIPANTS, "Relay Runner 1 has been removed from the race") in _chat(
        trio
    )


def test_removing_a_member_already_out_is_refused(integration_client, trio, trio_mods):
    _abandon(integration_client, trio, 0, 1)

    response = integration_client.delete(
        f"/api/races/{trio['race_id']}/participants/{_member(trio, 0, 1)['participant_id']}",
        headers=_auth(trio["organizer"]),
    )

    assert response.status_code == 400


def test_disqualifying_a_member_puts_the_team_out(integration_client, trio, trio_mods):
    team_id = trio["teams"][0]["id"]
    cheater = _member(trio, 0, 1)["participant_id"]
    spectator = connect_spectator(integration_client, trio["race_id"])
    try:
        spectator.receive_until("leaderboard_update")  # the snapshot sent at connect
        response = integration_client.post(
            f"/api/races/{trio['race_id']}/participants/{cheater}/disqualify",
            json={"reason": "Cheating"},
            headers=_auth(trio["organizer"]),
        )
        assert response.status_code == 200, response.json()

        assert load_team(trio).status == ParticipantStatus.DISQUALIFIED
        statuses = _statuses(load_members(trio))
        assert statuses.pop(cheater) == ParticipantStatus.DISQUALIFIED
        assert set(statuses.values()) == {ParticipantStatus.ABANDONED}
        board = spectator.receive_until("leaderboard_update")
        leaderboard_row = next(p for p in board["participants"] if p["id"] == team_id)
        assert leaderboard_row["status"] == "disqualified"
        trio_mods[_member(trio, 0, 0)["participant_id"]].receive_until(
            "relay_update", lambda m: m["relay"]["team_status"] == "disqualified"
        )
    finally:
        spectator.close()


def _disqualify(client, relay_race, team: int, index: int, **body: Any):
    return client.post(
        f"/api/races/{relay_race['race_id']}/participants/"
        f"{_member(relay_race, team, index)['participant_id']}/disqualify",
        json={"reason": "Cheating", **body},
        headers=_auth(relay_race["organizer"]),
    )


def test_a_runner_disqualification_leaves_the_team_playing(integration_client, trio, trio_mods):
    holder = _member(trio, 0, 0)["participant_id"]

    response = _disqualify(integration_client, trio, 0, 0, scope="runner")

    assert response.status_code == 200, response.json()
    team = load_team(trio)
    assert team.status not in (
        ParticipantStatus.DISQUALIFIED,
        ParticipantStatus.ABANDONED,
        ParticipantStatus.FINISHED,
    )
    assert (team.holder_id, team.baton_free) == (None, True)
    statuses = _statuses(load_members(trio))
    assert statuses.pop(holder) == ParticipantStatus.DISQUALIFIED
    assert ParticipantStatus.DISQUALIFIED not in statuses.values()
    assert ParticipantStatus.ABANDONED not in statuses.values()
    update = trio_mods[_member(trio, 0, 1)["participant_id"]].receive_until(
        "relay_update", lambda m: m["relay"]["holder_id"] is None
    )
    assert update["relay"]["team_status"] != "disqualified"
    assert all(f"{trio['teams'][0]['name']} is out." not in text for _, text in _chat(trio))


def test_a_runner_disqualification_of_the_last_member_in_puts_the_team_out_abandoned(
    integration_client, trio, trio_mods
):
    _abandon(integration_client, trio, 0, 1)
    _abandon(integration_client, trio, 0, 2)

    response = _disqualify(integration_client, trio, 0, 0, scope="runner")

    assert response.status_code == 200, response.json()
    assert load_team(trio).status == ParticipantStatus.ABANDONED
    statuses = _statuses(load_members(trio))
    assert statuses.pop(_member(trio, 0, 0)["participant_id"]) == ParticipantStatus.DISQUALIFIED


def test_a_runner_disqualification_keeps_a_finished_teams_result(
    integration_client, trio, trio_mods
):
    patch_team(trio, 0, status=ParticipantStatus.FINISHED)
    for member in trio["teams"][0]["members"]:
        patch_member(trio, member["participant_id"], status=ParticipantStatus.FINISHED)

    response = _disqualify(integration_client, trio, 0, 1, scope="runner")

    assert response.status_code == 200, response.json()
    assert load_team(trio).status == ParticipantStatus.FINISHED
    statuses = _statuses(load_members(trio))
    assert statuses.pop(_member(trio, 0, 1)["participant_id"]) == ParticipantStatus.DISQUALIFIED
    assert set(statuses.values()) == {ParticipantStatus.FINISHED}


def test_the_team_scope_is_the_default(integration_client, trio, trio_mods):
    cheater = _member(trio, 0, 1)["participant_id"]

    response = _disqualify(integration_client, trio, 0, 1)

    assert response.status_code == 200, response.json()
    assert load_team(trio).status == ParticipantStatus.DISQUALIFIED
    statuses = _statuses(load_members(trio))
    assert statuses.pop(cheater) == ParticipantStatus.DISQUALIFIED
    assert set(statuses.values()) == {ParticipantStatus.ABANDONED}


def test_the_discord_line_names_the_team_on_a_team_disqualification(
    monkeypatch, integration_client, trio, trio_mods
):
    fire = MagicMock()
    monkeypatch.setattr(races_api, "fire_disqualification_notification", fire)

    assert _disqualify(integration_client, trio, 0, 1, scope="team").status_code == 200
    assert _disqualify(integration_client, trio, 1, 1, scope="runner").status_code == 200
    # A member of a team already out: nothing more went out.
    assert _disqualify(integration_client, trio, 0, 0, scope="team").status_code == 200

    assert [c.kwargs["team_out"] for c in fire.call_args_list] == [
        trio["teams"][0]["name"],
        None,
        None,
    ]


def test_a_runner_disqualified_alone_can_take_their_team_out_later(
    monkeypatch, integration_client, trio, trio_mods
):
    fire = MagicMock()
    monkeypatch.setattr(races_api, "fire_disqualification_notification", fire)
    cheater = _member(trio, 0, 1)["participant_id"]
    first = _disqualify(integration_client, trio, 0, 1, scope="runner", reason="Flags")
    assert first.status_code == 200, first.json()

    response = _disqualify(integration_client, trio, 0, 1, scope="team", reason="Team gained")

    assert response.status_code == 200, response.json()
    assert load_team(trio).status == ParticipantStatus.DISQUALIFIED
    statuses = _statuses(load_members(trio))
    assert statuses.pop(cheater) == ParticipantStatus.DISQUALIFIED
    assert set(statuses.values()) == {ParticipantStatus.ABANDONED}
    # Their own disqualification stands as it was given.
    row = next(m for m in load_members(trio) if str(m.id) == cheater)
    assert row.disqualification_reason == "Flags"
    # The announcement carries the team disqualification's reason.
    last = fire.call_args_list[-1].kwargs
    assert (last["reason"], last["team_out"]) == ("Team gained", trio["teams"][0]["name"])
    team_row = next(t for t in response.json()["relay_teams"] if t["id"] == trio["teams"][0]["id"])
    assert team_row["status"] == "disqualified"


def test_a_team_already_disqualified_refuses_another_team_disqualification(
    integration_client, trio, trio_mods
):
    assert _disqualify(integration_client, trio, 0, 1, scope="team").status_code == 200

    response = _disqualify(integration_client, trio, 0, 1, scope="team")

    assert response.status_code == 400
    assert response.json()["detail"] == "Already disqualified"


def test_a_runner_disqualified_alone_refuses_the_runner_scope_again(
    integration_client, trio, trio_mods
):
    assert _disqualify(integration_client, trio, 0, 1, scope="runner").status_code == 200

    response = _disqualify(integration_client, trio, 0, 1, scope="runner")

    assert response.status_code == 400
    assert response.json()["detail"] == "Already disqualified"
    assert load_team(trio).status != ParticipantStatus.DISQUALIFIED


CANCEL_REFUSED = (
    "A disqualification on a relay race can only be cancelled once the race is back in setup"
)


def test_a_relay_disqualification_cannot_be_cancelled_while_the_race_runs(
    integration_client, trio, trio_mods
):
    cheater = _member(trio, 0, 1)["participant_id"]
    path = f"/api/races/{trio['race_id']}/participants/{cheater}/disqualify"
    headers = _auth(trio["organizer"])
    assert integration_client.post(path, json={"reason": "x"}, headers=headers).status_code == 200

    response = integration_client.delete(path, headers=headers)

    # The team went out with them and their teammates ended abandoned.
    assert response.status_code == 400
    assert response.json()["detail"] == CANCEL_REFUSED
    assert load_team(trio).status == ParticipantStatus.DISQUALIFIED
    statuses = _statuses(load_members(trio))
    assert statuses.pop(cheater) == ParticipantStatus.DISQUALIFIED
    assert set(statuses.values()) == {ParticipantStatus.ABANDONED}


def test_a_relay_disqualification_cannot_be_cancelled_once_the_race_finished(
    integration_client, trio, trio_mods
):
    cheater = _member(trio, 0, 1)["participant_id"]
    path = f"/api/races/{trio['race_id']}/participants/{cheater}/disqualify"
    headers = _auth(trio["organizer"])
    assert integration_client.post(path, json={"reason": "x"}, headers=headers).status_code == 200
    finish = integration_client.post(f"/api/races/{trio['race_id']}/finish", headers=headers)
    assert finish.status_code == 200, finish.json()

    response = integration_client.delete(path, headers=headers)

    assert response.status_code == 400
    assert response.json()["detail"] == CANCEL_REFUSED


@pytest.mark.parametrize("scope", ["runner", "team"])
def test_a_relay_disqualification_is_cancelled_in_setup_after_a_reset(
    integration_client, trio, trio_mods, scope
):
    cheater = _member(trio, 0, 1)
    pid = cheater["participant_id"]
    rid = trio["race_id"]
    path = f"/api/races/{rid}/participants/{pid}/disqualify"
    headers = _auth(trio["organizer"])
    body = {"reason": "x", "scope": scope}
    assert integration_client.post(path, json=body, headers=headers).status_code == 200
    team_id = next(m.relay_team_id for m in load_members(trio) if str(m.id) == pid)
    assert integration_client.post(f"/api/races/{rid}/reset", headers=headers).status_code == 200
    after_reset = next(m for m in load_members(trio) if str(m.id) == pid)
    assert after_reset.status == ParticipantStatus.DISQUALIFIED
    assert load_team(trio).status == ParticipantStatus.REGISTERED

    response = integration_client.delete(path, headers=headers)

    assert response.status_code == 200, response.json()
    cancelled = next(m for m in load_members(trio) if str(m.id) == pid)
    assert cancelled.status == ParticipantStatus.REGISTERED
    assert cancelled.relay_team_id == team_id
    # The start needs ready members; the cancelled one stays as the cancel left them.
    for team in range(2):
        for member in trio["teams"][team]["members"]:
            if member["participant_id"] != pid:
                patch_member(trio, member["participant_id"], status=ParticipantStatus.READY)
    started = integration_client.post(f"/api/races/{rid}/start", headers=headers)
    assert started.status_code == 200, started.json()
    assert load_team(trio).status == ParticipantStatus.READY
    assert all(is_active_member(m) for m in load_members(trio) if str(m.id) == pid)


def test_a_pending_take_whose_receiver_goes_out_frees_the_baton(
    integration_client, relay_race, mods
):
    giver = mods[_member(relay_race, 0, 0)["participant_id"]]
    target = mods[_member(relay_race, 0, 1)["participant_id"]]
    make_receiver(target)
    giver.send({"type": "relay_handoff_request", "to_participant_id": target.participant_id})
    release = giver.receive_until("relay_release")
    giver.send(
        {
            "type": "relay_state",
            "handoff_id": release["handoff_id"],
            "state": STATE,
            "igt_ms": 3_000,
        }
    )
    target.receive_until("relay_take")

    _abandon(integration_client, relay_race, 0, 1)

    upd = giver.receive_until("relay_update", lambda m: m["relay"]["holder_id"] is None)
    assert upd["relay"]["baton_free_in_s"] == 0
    team = load_team(relay_race)
    assert (team.holder_id, team.baton_free) == (None, True)
    # The take is dropped, its timer cancelled (the fixture checks none outlives the test).
    room = manager.get_room(UUID(relay_race["race_id"]))
    assert not relay_ws.awaiting_take(room, team.id, UUID(target.participant_id))


def test_a_release_whose_target_goes_out_is_dropped(integration_client, trio, trio_mods):
    holder = trio_mods[_member(trio, 0, 0)["participant_id"]]
    target = trio_mods[_member(trio, 0, 1)["participant_id"]]
    make_receiver(target)
    validate(trio_mods[_member(trio, 0, 2)["participant_id"]])  # plays: cap 5
    holder.send({"type": "relay_handoff_request", "to_participant_id": target.participant_id})
    release = holder.receive_until("relay_release")

    _abandon(integration_client, trio, 0, 1)
    holder.receive_until("relay_update", lambda m: m["relay"]["cap"] == 7)
    holder.send(
        {
            "type": "relay_state",
            "handoff_id": release["handoff_id"],
            "state": STATE,
            "igt_ms": 3_000,
        }
    )

    # An unknown handoff now: answered with the holder's own role.
    assert holder.receive_until("relay_update")["relay"]["role"] == "holder"
    assert load_team(trio).holder_id == UUID(holder.participant_id)


def test_a_member_offline_stamp_follows_their_mod(integration_client, relay_race, mods):
    member = _member(relay_race, 0, 1)
    holder = mods[_member(relay_race, 0, 0)["participant_id"]]

    mods[member["participant_id"]].disconnect()
    holder.receive_until(
        "relay_update", lambda m: not member_view(m, member["participant_id"])["online"]
    )
    assert load_member(relay_race, member["participant_id"]).last_igt_change_at is not None

    mods[member["participant_id"]].close()
    back = mods[member["participant_id"]] = RelayModClient.connect(
        integration_client, relay_race["race_id"], member["mod_token"], member["participant_id"]
    )
    assert back.auth(protocol_version="1.19")["type"] == "auth_ok"
    holder.receive_until(
        "relay_update", lambda m: member_view(m, member["participant_id"])["online"]
    )
    assert load_member(relay_race, member["participant_id"]).last_igt_change_at is None


def test_banning_a_member_takes_only_them_out(integration_client, trio, trio_mods):
    admin = trio["organizer"]

    async def promote() -> None:
        async with trio["db"]() as db:
            user = await db.get(User, admin.id)
            assert user is not None
            user.role = UserRole.ADMIN
            await db.commit()

    asyncio.run(promote())
    holder = _member(trio, 0, 0)

    response = integration_client.post(
        f"/api/admin/users/{holder['user'].id}/ban",
        json={"reason": "Cheating"},
        headers=_auth(admin),
    )

    assert response.status_code == 200, response.json()
    team = load_team(trio)
    # The banned holder's baton does not wait for their mod's 60 s, and the
    # team plays on without them.
    assert team.status not in TERMINAL_PARTICIPANT_STATUSES
    assert (team.holder_id, team.baton_free) == (None, True)
    statuses = _statuses(load_members(trio))
    assert statuses.pop(holder["participant_id"]) == ParticipantStatus.DISQUALIFIED
    assert ParticipantStatus.DISQUALIFIED not in statuses.values()
    assert ParticipantStatus.ABANDONED not in statuses.values()


def test_a_cancelled_first_runner_with_a_connected_mod_is_ready_to_start(
    integration_client, trio, trio_mods
):
    first_id = str(load_team(trio, 0).first_runner_id)
    other_first = str(load_team(trio, 1).first_runner_id)
    rid = trio["race_id"]
    path = f"/api/races/{rid}/participants/{first_id}/disqualify"
    headers = _auth(trio["organizer"])
    assert integration_client.post(path, json={"reason": "x"}, headers=headers).status_code == 200
    assert integration_client.post(f"/api/races/{rid}/reset", headers=headers).status_code == 200
    # The reset closed the room: the mod reconnects (its ready is ignored while
    # the runner is disqualified).
    trio_mods[first_id].close()
    member = _member(trio, 0, 0)
    assert member["participant_id"] == first_id
    trio_mods[first_id] = RelayModClient.connect(
        integration_client, rid, member["mod_token"], first_id
    )
    assert trio_mods[first_id].auth(protocol_version="1.19")["type"] == "auth_ok"

    response = integration_client.delete(path, headers=headers)

    assert response.status_code == 200, response.json()
    cancelled = next(m for m in load_members(trio) if str(m.id) == first_id)
    assert cancelled.status == ParticipantStatus.READY
    update = trio_mods[first_id].receive_until(
        "relay_update", lambda m: member_view(m, first_id)["status"] != "disqualified"
    )
    assert member_view(update, first_id)["status"] == "ready"
    # The other team's first runner has no such help: their mod sent no ready here.
    patch_member(trio, other_first, status=ParticipantStatus.READY)
    started = integration_client.post(f"/api/races/{rid}/start", headers=headers)
    assert started.status_code == 200, started.json()


def test_a_member_going_out_keeps_how_far_the_team_was(integration_client, trio, trio_mods):
    holder = trio_mods[_member(trio, 0, 0)["participant_id"]]

    pass_gate(holder, FOG_FLAG, 20_000, 1)  # layer 1
    _abandon(integration_client, trio, 0, 2)
    pass_gate(holder, SECOND_FOG_FLAG, 40_000, 2)  # layer 2
    _abandon(integration_client, trio, 0, 1)
    pass_gate(holder, THIRD_FOG_FLAG, 60_000, 3)  # layer 3
    _abandon(integration_client, trio, 0, 0)  # the last one: the team is out

    assert load_team(trio).status == ParticipantStatus.ABANDONED
    rows = {
        str(m.id): (m.status, m.current_layer, m.igt_ms, m.finished_at) for m in load_members(trio)
    }
    assert rows == {
        _member(trio, 0, 2)["participant_id"]: (ParticipantStatus.ABANDONED, 1, 20_000, None),
        _member(trio, 0, 1)["participant_id"]: (ParticipantStatus.ABANDONED, 2, 40_000, None),
        _member(trio, 0, 0)["participant_id"]: (ParticipantStatus.ABANDONED, 3, 60_000, None),
    }


def test_a_take_restarts_the_team_inactivity_clock(relay_race, mods):
    waiting = mods[_member(relay_race, 0, 1)["participant_id"]]
    make_receiver(waiting)
    patch_team(relay_race, baton_free=True, last_igt_change_at=_ago(29))

    _take(waiting)

    # The new holder gets the whole 30 minutes for their first report.
    assert _aware(load_team(relay_race).last_igt_change_at) > _ago(1)


def test_start_and_reset_lock_the_teams_before_any_member_changes(
    monkeypatch, integration_client, relay_race
):
    seen: list[bool] = []
    real = races_api.lock_race_teams

    async def spy(db: AsyncSession, race_id: UUID) -> Any:
        seen.append(any(isinstance(row, Participant) for row in (*db.dirty, *db.new)))
        return await real(db, race_id)

    monkeypatch.setattr(races_api, "lock_race_teams", spy)
    headers = _auth(relay_race["organizer"])
    rid = relay_race["race_id"]

    assert integration_client.post(f"/api/races/{rid}/start", headers=headers).status_code == 200
    assert integration_client.post(f"/api/races/{rid}/reset", headers=headers).status_code == 200

    assert seen == [False, False]  # called by both, no member changed yet
    statement = race_teams_for_update(uuid4()).compile(dialect=postgresql.dialect())
    assert str(statement).endswith("FOR UPDATE OF relay_teams")


def test_the_start_judges_the_teams_read_under_their_locks(
    monkeypatch, integration_client, relay_race
):
    """A first runner leaves while the organizer clicks Start: the start is
    judged on the team as its lock finds it, whose next first runner is not
    ready."""
    leaver = UUID(_member(relay_race, 0, 0)["participant_id"])
    patch_member(
        relay_race, _member(relay_race, 0, 1)["participant_id"], status=ParticipantStatus.REGISTERED
    )
    real = races_api.lock_race_teams

    async def lock_after_a_departure(db: AsyncSession, race_id: UUID) -> Any:
        # Committed by the leaver's request while this one waited for the rows.
        async with relay_race["db"]() as other:
            race = await other.get(Race, race_id)
            member = await other.get(Participant, leaver)
            await vacate_team(other, race, member)
            await other.delete(member)
            await other.commit()
        return await real(db, race_id)

    monkeypatch.setattr(races_api, "lock_race_teams", lock_after_a_departure)

    response = integration_client.post(
        f"/api/races/{relay_race['race_id']}/start", headers=_auth(relay_race["organizer"])
    )

    assert response.status_code == 400, response.json()
    name = relay_race["teams"][0]["name"]
    assert response.json()["detail"] == f"{name}'s first runner is not ready"
    assert load_race(relay_race).status == RaceStatus.SETUP
    assert load_team(relay_race).holder_id is None


def test_the_start_leaves_out_a_team_deleted_while_it_waited(
    monkeypatch, integration_client, integration_db
):
    """A runner alone in their team leaves while the organizer clicks Start:
    the team is deleted with them, and the start, which reads the teams again
    under their locks, starts the others."""
    relay_race = setup_relay_race(integration_db, team_count=3, team_size=1)
    leaver = UUID(_member(relay_race, 2, 0)["participant_id"])
    real = races_api.lock_race_teams

    async def lock_after_a_departure(db: AsyncSession, race_id: UUID) -> Any:
        async with relay_race["db"]() as other:
            race = await other.get(Race, race_id)
            member = await other.get(Participant, leaver)
            await vacate_team(other, race, member)
            await other.delete(member)
            await other.commit()
        return await real(db, race_id)

    monkeypatch.setattr(races_api, "lock_race_teams", lock_after_a_departure)

    response = integration_client.post(
        f"/api/races/{relay_race['race_id']}/start", headers=_auth(relay_race["organizer"])
    )

    assert response.status_code == 200, response.json()
    assert load_race(relay_race).status == RaceStatus.RUNNING
    for index in (0, 1):
        team = load_team(relay_race, index)
        assert team.status == ParticipantStatus.READY
        assert str(team.holder_id) == _member(relay_race, index, 0)["participant_id"]


def test_a_reset_clears_a_validation_committed_while_it_waited(
    monkeypatch, integration_client, relay_race
):
    """A member's save is validated (its own write, outside the team's lock)
    while the reset closes the room: the reset decides on the members read
    under the team locks, so the next start validates that member again."""
    headers = _auth(relay_race["organizer"])
    rid = relay_race["race_id"]
    assert integration_client.post(f"/api/races/{rid}/start", headers=headers).status_code == 200
    late = _member(relay_race, 0, 1)["participant_id"]
    real = races_api.lock_race_teams

    async def lock_after_a_validation(db: AsyncSession, race_id: UUID) -> Any:
        async with relay_race["db"]() as other:
            await other.execute(
                update(Participant)
                .where(Participant.id == UUID(late))
                .values(
                    status=ParticipantStatus.PLAYING,
                    relay_validated=True,
                    relay_token=123456,
                    relay_bound=True,
                )
            )
            await other.commit()
        return await real(db, race_id)

    monkeypatch.setattr(races_api, "lock_race_teams", lock_after_a_validation)

    assert integration_client.post(f"/api/races/{rid}/reset", headers=headers).status_code == 200

    member = load_member(relay_race, late)
    assert (member.status, member.relay_validated, member.relay_token, member.relay_bound) == (
        ParticipantStatus.REGISTERED,
        False,
        None,
        False,
    )


@pytest.mark.parametrize("route", ["reset", "finish", "reroll-seed"])
def test_every_route_locks_the_teams_before_the_race_row(
    monkeypatch, integration_client, relay_race, route
):
    """One order for every relay write, the start's: the team rows, then the
    race's own row. Two routes taking them in opposite orders (a reset and a
    forced end on one running race, say) could each wait on the other."""
    headers = _auth(relay_race["organizer"])
    rid = relay_race["race_id"]
    if route != "reroll-seed":
        started = integration_client.post(f"/api/races/{rid}/start", headers=headers)
        assert started.status_code == 200, started.json()
    else:

        async def spare_seed() -> None:
            async with relay_race["db"]() as db:
                await make_relay_seed(db, suffix="spare")
                await db.commit()

        asyncio.run(spare_seed())
    seen: list[str] = []
    real_lock = races_api.lock_race_teams
    real_execute = AsyncSession.execute

    async def lock(db: AsyncSession, race_id: UUID) -> Any:
        seen.append("teams")
        return await real_lock(db, race_id)

    async def execute(self: AsyncSession, statement: Any, *args: Any, **kwargs: Any) -> Any:
        if getattr(statement, "is_update", False) and statement.table.name == "races":
            seen.append("race")
        return await real_execute(self, statement, *args, **kwargs)

    monkeypatch.setattr(races_api, "lock_race_teams", lock)
    monkeypatch.setattr(AsyncSession, "execute", execute)

    response = integration_client.post(f"/api/races/{rid}/{route}", headers=headers)

    assert response.status_code == 200, response.json()
    assert seen[:2] == ["teams", "race"]


# --- Forced end ---


def test_force_finish_puts_unfinished_teams_out(integration_client, relay_race, mods):
    patch_team(relay_race, 1, status=ParticipantStatus.FINISHED)
    for member in relay_race["teams"][1]["members"]:
        patch_member(relay_race, member["participant_id"], status=ParticipantStatus.FINISHED)

    response = integration_client.post(
        f"/api/races/{relay_race['race_id']}/finish", headers=_auth(relay_race["organizer"])
    )

    assert response.status_code == 200, response.json()
    assert load_team(relay_race).status == ParticipantStatus.ABANDONED
    assert all(m.status == ParticipantStatus.ABANDONED for m in load_members(relay_race))
    assert load_team(relay_race, 1).status == ParticipantStatus.FINISHED  # kept
    mods[_member(relay_race, 0, 1)["participant_id"]].receive_until(
        "relay_update", lambda m: m["relay"]["team_status"] == "abandoned"
    )


# --- Inactivity and restart (rows only, no mod) ---


@pytest.fixture
async def session_maker() -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    yield async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    await engine.dispose()


@pytest.fixture
async def own_connections(tmp_path) -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    """``session_maker`` with a connection per session (a file, no pool), for a
    test that reads while another task writes: the in-memory database is one
    connection shared by every session, where a reader that closes rolls back
    what the writer has not committed yet."""
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path}/relay.db", poolclass=NullPool)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    yield async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    await engine.dispose()


async def _relay(
    session_maker: async_sessionmaker[AsyncSession], *, minutes: int = 120
) -> dict[str, Any]:
    """Two teams (3 and 2 members) playing for ``minutes``, each held by its
    first member. Returns the race id, the team ids and the member ids."""
    async with session_maker() as db:
        organizer = User(
            twitch_id="org", twitch_username="org", api_token="org", role=UserRole.ORGANIZER
        )
        users = [
            User(
                twitch_id=f"runner_{i}",
                twitch_username=f"runner_{i}",
                twitch_display_name=f"Runner {i}",
                api_token=f"runner_{i}",
            )
            for i in range(5)
        ]
        db.add_all([organizer, *users])
        await db.flush()
        race = await make_relay_race(db, organizer, team_size=3, teams=[users[:3], users[3:]])
        await run_relay_race(db, race, started_at=datetime.now(UTC) - timedelta(minutes=minutes))
        by_user = {p.user_id: p.id for p in race.participants}
        teams = sorted(race.relay_teams, key=lambda t: t.name)
        return {
            "race_id": race.id,
            "organizer": organizer.id,
            "teams": [t.id for t in teams],
            "members": [[by_user[u.id] for u in users[:3]], [by_user[u.id] for u in users[3:]]],
        }


async def _patch(session_maker, model: type, row_id: UUID, **fields: Any) -> None:
    async with session_maker() as db:
        row = await db.get(model, row_id)
        for key, value in fields.items():
            setattr(row, key, value)
        await db.commit()


async def _get(session_maker, model: type, row_id: UUID) -> Any:
    async with session_maker() as db:
        return await db.get(model, row_id)


async def _public_lines(session_maker, race_id: UUID) -> list[str]:
    async with session_maker() as db:
        result = await db.execute(
            select(ChatMessage)
            .where(ChatMessage.race_id == race_id, ChatMessage.channel == ChatChannel.PUBLIC)
            .order_by(ChatMessage.created_at)
        )
        return [m.message for m in result.scalars()]


def _ago(minutes: int) -> datetime:
    return datetime.now(UTC) - timedelta(minutes=minutes)


def _aware(moment: datetime) -> datetime:
    return moment if moment.tzinfo else moment.replace(tzinfo=UTC)


async def test_stale_team_igt_abandons_the_holder_not_the_waiting_runners(session_maker):
    relay = await _relay(session_maker)
    team_id, (holder, *waiting) = relay["teams"][0], relay["members"][0]
    await _patch(session_maker, RelayTeam, team_id, last_igt_change_at=_ago(31))

    races, abandoned = await monitor.abandon_stale_relay_teams(session_maker)

    assert (races, abandoned) == ([relay["race_id"]], {holder})
    team = await _get(session_maker, RelayTeam, team_id)
    assert (team.status, team.holder_id, team.baton_free) == (
        ParticipantStatus.PLAYING,
        None,
        True,
    )
    for pid in waiting:
        assert (await _get(session_maker, Participant, pid)).status == ParticipantStatus.PLAYING
    other = await _get(session_maker, RelayTeam, relay["teams"][1])
    assert other.holder_id == relay["members"][1][0]
    assert await _public_lines(session_maker, relay["race_id"]) == [
        "Runner 0 has abandoned the race due to inactivity."
    ]
    # The baton it freed is not timed: the next pass leaves the team alone.
    assert await monitor.abandon_stale_relay_teams(session_maker) == ([], set())


@pytest.mark.parametrize("nominal_holder", [False, True], ids=["no holder", "nominal holder"])
async def test_a_free_baton_is_never_timed(session_maker, nominal_holder):
    # A free baton nobody took for hours, with no holder (theirs went out) or
    # under a nominal one (a take nobody acknowledged): its members wait.
    relay = await _relay(session_maker)
    team_id = relay["teams"][0]
    await _patch(
        session_maker,
        RelayTeam,
        team_id,
        holder_id=relay["members"][0][1] if nominal_holder else None,
        baton_free=True,
        last_igt_change_at=_ago(240),
    )

    assert await monitor.abandon_stale_relay_teams(session_maker) == ([], set())
    assert await monitor.abandon_inactive_participants(session_maker) == ([], set())

    assert (await _get(session_maker, RelayTeam, team_id)).status == ParticipantStatus.PLAYING
    for pid in relay["members"][0]:
        assert (await _get(session_maker, Participant, pid)).status == ParticipantStatus.PLAYING
    # Under the baton's locks too: the team read there decides (the take timer
    # may free the baton of an active holder between the query and the lock).
    nominal = Participant(id=uuid4(), status=ParticipantStatus.PLAYING)
    team = RelayTeam(
        race=Race(status=RaceStatus.RUNNING),
        baton_free=True,
        holder_id=nominal.id,
        members=[nominal],
    )
    team.status = ParticipantStatus.PLAYING
    team.last_igt_change_at = _ago(240)
    assert monitor._stale_team_out(_ago(30))(team) is None
    assert nominal.status == ParticipantStatus.PLAYING


@pytest.mark.parametrize("index", [0, 1], ids=["holder", "waiting"])
async def test_member_offline_for_30_minutes_is_abandoned(session_maker, index):
    relay = await _relay(session_maker)
    holder, offline_member = relay["members"][0][0], relay["members"][0][index]
    await _patch(session_maker, Participant, offline_member, last_igt_change_at=_ago(31))

    _, abandoned = await monitor.abandon_inactive_participants(session_maker)

    assert abandoned == {offline_member}
    team = await _get(session_maker, RelayTeam, relay["teams"][0])
    assert team.status == ParticipantStatus.PLAYING
    if offline_member == holder:
        assert (team.holder_id, team.baton_free) == (None, True)
    else:
        assert (team.holder_id, team.baton_free) == (holder, False)
    assert await _public_lines(session_maker, relay["race_id"]) == [
        f"Runner {index} has abandoned the race due to inactivity."
    ]


@pytest.mark.parametrize("index", [0, 1], ids=["holder", "waiting"])
async def test_a_no_show_is_abandoned_on_a_relay_race_with_a_duration(session_maker, index):
    # A solo race with a duration leaves its no-shows to the hard close. A
    # relay team cannot wait that long: a holder who never plays keeps the
    # baton, and any other no-show keeps their share of the cap.
    relay = await _relay(session_maker)
    await _patch(session_maker, Race, relay["race_id"], race_duration_minutes=240)
    no_show = relay["members"][0][index]
    await _patch(
        session_maker,
        Participant,
        no_show,
        status=ParticipantStatus.READY,
        relay_validated=False,
        created_at=_ago(120),
    )

    _, abandoned = await monitor.abandon_inactive_participants(session_maker)

    assert abandoned == {no_show}
    assert (await _get(session_maker, Participant, no_show)).status == ParticipantStatus.ABANDONED


async def test_a_baton_freed_for_inactivity_gets_30_minutes_before_the_team_is_out(
    session_maker,
):
    # The holder's mod left 31 minutes ago: the team's IGT stopped then too.
    relay = await _relay(session_maker)
    team_id, holder = relay["teams"][0], relay["members"][0][0]
    await _patch(session_maker, Participant, holder, last_igt_change_at=_ago(31))
    await _patch(session_maker, RelayTeam, team_id, last_igt_change_at=_ago(31))

    # One pass of the monitor, in the loop's order.
    _, abandoned = await monitor.abandon_inactive_participants(session_maker)
    _, stale = await monitor.abandon_stale_relay_teams(session_maker)

    assert (abandoned, stale) == ({holder}, set())
    team = await _get(session_maker, RelayTeam, team_id)
    assert (team.status, team.holder_id, team.baton_free) == (
        ParticipantStatus.PLAYING,
        None,
        True,
    )


async def test_connected_waiting_runner_is_never_inactive(session_maker):
    relay = await _relay(session_maker, minutes=120)  # stamps null: every mod connected

    assert (await monitor.abandon_inactive_participants(session_maker))[1] == set()
    assert (await monitor.abandon_stale_relay_teams(session_maker))[1] == set()
    assert (await _get(session_maker, RelayTeam, relay["teams"][0])).holder_id is not None


async def test_restart_makes_an_absent_holder_takeable(session_maker):
    relay = await _relay(session_maker)  # RUNNING, holders set, no stamp anywhere

    await relay_ws.stamp_offline_runners(session_maker)

    team = await _get(session_maker, RelayTeam, relay["teams"][0])
    assert team.holder_offline_since is not None
    since = _aware(team.holder_offline_since)
    assert baton_free_in_s(team, holder_connected=False, now=since) == 60
    assert baton_free_in_s(team, holder_connected=False, now=since + timedelta(seconds=60)) == 0
    # Every member's 30 minutes offline start at the restart too.
    for pid in relay["members"][1]:
        assert (await _get(session_maker, Participant, pid)).last_igt_change_at is not None


async def test_a_late_socket_exit_keeps_the_departure_already_stamped(session_maker):
    """A socket evicted on a failed send closes in the background: its handler
    can exit after the member came back on another socket and left again. That
    exit is no second departure, so the holder's 60 s and the member's 30
    minutes keep counting from the one already stamped."""
    relay = await _relay(session_maker)
    team_id, holder = relay["teams"][0], relay["members"][0][0]
    since = _ago(1)
    await _patch(session_maker, RelayTeam, team_id, holder_offline_since=since)
    await _patch(session_maker, Participant, holder, last_igt_change_at=since)
    room = RaceRoom(race_id=relay["race_id"])  # none of the member's sockets is left in it

    await relay_ws.member_connection_changed(session_maker, room, holder, connected=False)

    team = await _get(session_maker, RelayTeam, team_id)
    member = await _get(session_maker, Participant, holder)
    assert _aware(team.holder_offline_since) == since
    assert _aware(member.last_igt_change_at) == since


async def test_a_departure_stamps_a_member_who_was_online(session_maker):
    relay = await _relay(session_maker)  # no stamp anywhere: everyone online
    team_id, holder = relay["teams"][0], relay["members"][0][0]
    room = RaceRoom(race_id=relay["race_id"])

    await relay_ws.member_connection_changed(session_maker, room, holder, connected=False)

    team = await _get(session_maker, RelayTeam, team_id)
    member = await _get(session_maker, Participant, holder)
    assert _aware(team.holder_offline_since) > _ago(1)
    assert _aware(member.last_igt_change_at) > _ago(1)


def _connected(race_id: UUID, *participant_ids: UUID) -> RaceRoom:
    """The race's room with a mod connected for each of ``participant_ids``;
    the caller drops it from the manager."""
    room = manager.get_or_create_room(race_id)
    for pid in participant_ids:
        room.mods[pid] = ModConnection(websocket=AsyncMock(), participant_id=pid, user_id=uuid4())
    return room


async def test_a_pass_stamps_the_runners_whose_departure_nothing_recorded(session_maker):
    """A socket evicted on a failed send whose room went before its handler
    exited, or a departure the database refused to write: the member is
    offline with no stamp, and neither the 60 s nor the 30 minutes would ever
    start. The monitor's pass starts them."""
    relay = await _relay(session_maker)  # no stamp anywhere
    team_id, (holder, waiting, third) = relay["teams"][0], relay["members"][0]
    await _patch(session_maker, Participant, third, status=ParticipantStatus.READY)
    _connected(relay["race_id"], relay["members"][1][0])  # someone of the other team only

    try:
        await relay_ws.sync_offline_stamps(session_maker)
    finally:
        manager.rooms.pop(relay["race_id"], None)

    team = await _get(session_maker, RelayTeam, team_id)
    assert _aware(team.holder_offline_since) > _ago(1)
    for pid in (holder, waiting):
        assert _aware((await _get(session_maker, Participant, pid)).last_igt_change_at) > _ago(1)
    # A member not validated yet is a no-show, judged on the race's start.
    assert (await _get(session_maker, Participant, third)).last_igt_change_at is None
    # The connected holder of the other team is left alone.
    other = await _get(session_maker, RelayTeam, relay["teams"][1])
    assert other.holder_offline_since is None
    connected = await _get(session_maker, Participant, relay["members"][1][0])
    assert connected.last_igt_change_at is None


async def test_a_pass_clears_the_stamps_of_a_runner_whose_mod_is_connected(session_maker):
    """An arrival the database refused to write leaves the member stamped
    offline while connected. The stamp must go, not merely be ignored: their
    next departure would keep it, and count from long before it happened."""
    relay = await _relay(session_maker)
    team_id, (holder, waiting, _) = relay["teams"][0], relay["members"][0]
    stale = _ago(45)
    await _patch(session_maker, RelayTeam, team_id, holder_offline_since=stale)
    for pid in (holder, waiting):
        await _patch(session_maker, Participant, pid, last_igt_change_at=stale)
    _connected(relay["race_id"], holder)

    try:
        await relay_ws.sync_offline_stamps(session_maker)
    finally:
        manager.rooms.pop(relay["race_id"], None)

    team = await _get(session_maker, RelayTeam, team_id)
    assert team.holder_offline_since is None
    assert (await _get(session_maker, Participant, holder)).last_igt_change_at is None
    # The member really offline keeps the departure already stamped.
    left = await _get(session_maker, Participant, waiting)
    assert _aware(left.last_igt_change_at) == stale


async def test_a_pass_stamps_no_holder_of_a_free_baton(session_maker):
    relay = await _relay(session_maker)
    team_id = relay["teams"][0]
    await _patch(session_maker, RelayTeam, team_id, baton_free=True)

    await relay_ws.sync_offline_stamps(session_maker)

    # Nobody waits for a free baton: its 60 s mean nothing.
    assert (await _get(session_maker, RelayTeam, team_id)).holder_offline_since is None


async def test_a_holder_stamped_by_a_pass_is_counted_down_to_its_team(session_maker, monkeypatch):
    relay = await _relay(session_maker)
    team_id, (_, waiting, _) = relay["teams"][0], relay["members"][0]
    told: list[UUID] = []

    async def updates(_maker: Any, _race_id: UUID, team: UUID, **_: Any) -> None:
        told.append(team)

    monkeypatch.setattr(relay_ws, "send_relay_updates", updates)
    _connected(relay["race_id"], waiting, *relay["members"][1])  # team 2 whole: nothing to fix

    try:
        await relay_ws.sync_offline_stamps(session_maker)
    finally:
        manager.rooms.pop(relay["race_id"], None)

    assert told == [team_id]  # the waiting runner's mod starts the 60 s countdown


async def test_a_connected_runner_is_never_abandoned_on_a_stale_stamp(session_maker):
    relay = await _relay(session_maker)
    holder, waiting, _ = relay["members"][0]
    for pid in (holder, waiting):
        await _patch(session_maker, Participant, pid, last_igt_change_at=_ago(45))
    _connected(relay["race_id"], holder)

    try:
        _, abandoned = await monitor.abandon_inactive_participants(session_maker)
    finally:
        manager.rooms.pop(relay["race_id"], None)

    assert abandoned == {waiting}
    assert (await _get(session_maker, Participant, holder)).status == ParticipantStatus.PLAYING


async def test_restart_keeps_the_stamps_already_there(session_maker):
    relay = await _relay(session_maker)
    since = _ago(5)
    await _patch(session_maker, RelayTeam, relay["teams"][0], holder_offline_since=since)
    await _patch(session_maker, Participant, relay["members"][1][1], last_igt_change_at=since)

    await relay_ws.stamp_offline_runners(session_maker)

    team = await _get(session_maker, RelayTeam, relay["teams"][0])
    assert _aware(team.holder_offline_since) == since
    member = await _get(session_maker, Participant, relay["members"][1][1])
    assert _aware(member.last_igt_change_at) == since
    other = await _get(session_maker, RelayTeam, relay["teams"][1])
    assert _aware(other.holder_offline_since) > since  # stamped at the restart


@pytest.mark.parametrize(
    "status,offline_min,race_status,expected",
    [
        (ParticipantStatus.PLAYING, 31, RaceStatus.RUNNING, True),
        (ParticipantStatus.PLAYING, 29, RaceStatus.RUNNING, False),
        # Their mod came back since the query: no stamp any more.
        (ParticipantStatus.PLAYING, None, RaceStatus.RUNNING, False),
        # A no-show: never validated.
        (ParticipantStatus.READY, None, RaceStatus.RUNNING, True),
        (ParticipantStatus.REGISTERED, None, RaceStatus.RUNNING, True),
        (ParticipantStatus.READY, None, RaceStatus.FINISHED, False),
        (ParticipantStatus.ABANDONED, 31, RaceStatus.RUNNING, False),
    ],
)
def test_a_relay_member_is_judged_inactive_again_under_the_locks(
    status, offline_min, race_status, expected
):
    team = RelayTeam(race=Race(status=race_status))
    member = Participant(
        status=status,
        last_igt_change_at=_ago(offline_min) if offline_min is not None else None,
    )

    assert monitor._still_inactive(_ago(30))(team, member) is expected
    if expected:
        assert member.status == ParticipantStatus.ABANDONED


async def test_a_team_whose_first_holder_never_reported_is_out_with_its_last_member(
    session_maker,
):
    relay = await _relay(session_maker)
    team_id, (holder, *waiting) = relay["teams"][0], relay["members"][0]
    await _patch(
        session_maker, RelayTeam, team_id, status=ParticipantStatus.READY, last_igt_change_at=None
    )
    await _patch(
        session_maker,
        Participant,
        holder,
        status=ParticipantStatus.READY,
        relay_validated=False,
        created_at=_ago(120),
    )

    # The holder is a no-show: the baton is free, and it waits for a taker.
    _, abandoned = await monitor.abandon_inactive_participants(session_maker)
    assert abandoned == {holder}
    team = await _get(session_maker, RelayTeam, team_id)
    assert (team.status, team.holder_id, team.baton_free) == (ParticipantStatus.READY, None, True)
    assert await monitor.abandon_stale_relay_teams(session_maker) == ([], set())

    # Its members connected, nobody takes it: the team stays. Once their mods
    # have been away 30 minutes, they go out, and the team with the last.
    for pid in waiting:
        await _patch(session_maker, Participant, pid, last_igt_change_at=_ago(31))
    races, abandoned = await monitor.abandon_inactive_participants(session_maker)

    assert (races, abandoned) == ([relay["race_id"]], set(waiting))
    assert (await _get(session_maker, RelayTeam, team_id)).status == ParticipantStatus.ABANDONED


async def test_one_failing_relay_member_does_not_stop_the_pass(session_maker, monkeypatch):
    relay = await _relay(session_maker)
    for pid in (relay["members"][0][1], relay["members"][1][1]):
        await _patch(session_maker, Participant, pid, last_igt_change_at=_ago(31))
    real = relay_ws.take_member_out
    calls: list[UUID] = []

    async def flaky(session_maker: Any, race_id: UUID, pid: UUID, *args: Any, **kw: Any) -> Any:
        calls.append(pid)
        if len(calls) == 1:
            raise RuntimeError("deadlock detected")
        return await real(session_maker, race_id, pid, *args, **kw)

    monkeypatch.setattr(relay_ws, "take_member_out", flaky)

    _, abandoned = await monitor.abandon_inactive_participants(session_maker)

    assert len(calls) == 2
    assert abandoned == {calls[1]}


async def test_one_failing_stale_team_does_not_stop_the_others(session_maker, monkeypatch):
    relay = await _relay(session_maker)
    for team_id in relay["teams"]:
        await _patch(session_maker, RelayTeam, team_id, last_igt_change_at=_ago(31))
    real = relay_ws.member_out
    calls: list[UUID] = []

    async def flaky(session_maker: Any, race_id: UUID, change: Any, **kw: Any) -> Any:
        calls.append(kw["team_id"])
        if len(calls) == 1:
            raise RuntimeError("deadlock detected")
        return await real(session_maker, race_id, change, **kw)

    monkeypatch.setattr(relay_ws, "member_out", flaky)

    races, abandoned = await monitor.abandon_stale_relay_teams(session_maker)

    holders = {relay["teams"][i]: relay["members"][i][0] for i in (0, 1)}
    assert (races, abandoned) == ([relay["race_id"]], {holders[calls[1]]})


async def test_the_monitor_pass_goes_on_when_the_stale_team_check_fails(
    own_connections, monkeypatch
):
    # The loop runs as a task while this test reads the chat: each needs its
    # own connection.
    session_maker = own_connections
    relay = await _relay(session_maker)
    # The other team finished; this one's last member still in, its holder, went
    # offline 31 minutes ago.
    await _patch(session_maker, RelayTeam, relay["teams"][1], status=ParticipantStatus.FINISHED)
    for pid in relay["members"][1]:
        await _patch(session_maker, Participant, pid, status=ParticipantStatus.FINISHED)
    for pid in relay["members"][0][1:]:
        await _patch(session_maker, Participant, pid, status=ParticipantStatus.ABANDONED)
    await _patch(session_maker, Participant, relay["members"][0][0], last_igt_change_at=_ago(31))

    async def broken(session_maker: Any) -> Any:
        raise RuntimeError("deadlock detected")

    monkeypatch.setattr(monitor, "abandon_stale_relay_teams", broken)
    task = asyncio.create_task(monitor.inactivity_monitor_loop(session_maker))
    try:
        for _ in range(40):
            await asyncio.sleep(0.05)
            if "The race has finished." in await _public_lines(session_maker, relay["race_id"]):
                break
    finally:
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass

    race = await _get(session_maker, Race, relay["race_id"])
    assert race.status == RaceStatus.FINISHED
    assert await _public_lines(session_maker, relay["race_id"]) == [
        "Runner 0 has abandoned the race due to inactivity.",
        "Team 1 is out.",
        "The race has finished.",
    ]


async def test_a_validation_never_brings_back_a_member_who_went_out(session_maker, monkeypatch):
    relay = await _relay(session_maker)
    pid = relay["members"][0][1]
    await _patch(
        session_maker, Participant, pid, status=ParticipantStatus.READY, relay_validated=False
    )
    handler = RelayModHandler(AsyncMock(), relay["race_id"], session_maker)
    handler._participant_id = pid
    real = RelayModHandler._read_gate

    async def gate_then_removed(self: RelayModHandler, db: AsyncSession) -> Any:
        gate = await real(self, db)
        # Between the lock-free read and the write, the member is removed.
        await _patch(session_maker, Participant, pid, status=ParticipantStatus.ABANDONED)
        return gate

    monkeypatch.setattr(RelayModHandler, "_read_gate", gate_then_removed)

    await handler._handle_status_update({"type": "status_update", "igt_ms": 2_000})

    member = await _get(session_maker, Participant, pid)
    assert (member.status, member.relay_validated) == (ParticipantStatus.ABANDONED, False)


async def test_disqualifying_a_member_already_out_keeps_their_snapshot(session_maker):
    relay = await _relay(session_maker)
    race_id, team_id, leaver = relay["race_id"], relay["teams"][0], relay["members"][0][1]

    def abandon(team: RelayTeam, member: Participant) -> bool:
        member.status = ParticipantStatus.ABANDONED
        return True

    def cheat(team: RelayTeam, member: Participant) -> bool:
        disqualify(member, by_id=relay["organizer"], reason="Cheating", now=datetime.now(UTC))
        return True

    await relay_ws.take_member_out(session_maker, race_id, leaver, abandon)
    # The team plays on, then the leaver is found to have cheated.
    await _patch(session_maker, RelayTeam, team_id, igt_ms=300_000, death_count=4, current_layer=3)
    await relay_ws.take_member_out(session_maker, race_id, leaver, cheat, disqualify_team=True)

    member = await _get(session_maker, Participant, leaver)
    # How far the team was when they left: 60 s in (run_relay_race), no death, layer 0.
    assert (member.status, member.igt_ms, member.death_count, member.current_layer) == (
        ParticipantStatus.DISQUALIFIED,
        60_000,
        0,
        0,
    )
    assert (await _get(session_maker, RelayTeam, team_id)).status == (
        ParticipantStatus.DISQUALIFIED
    )


async def test_a_team_is_announced_out_once_and_only_while_the_race_runs(session_maker):
    relay = await _relay(session_maker)

    def abandon(team: RelayTeam, member: Participant) -> bool:
        member.status = ParticipantStatus.ABANDONED
        return True

    def cheat(team: RelayTeam, member: Participant) -> bool:
        disqualify(member, by_id=relay["organizer"], reason="Cheating", now=datetime.now(UTC))
        return True

    race_id = relay["race_id"]
    for pid in relay["members"][1]:
        await relay_ws.take_member_out(session_maker, race_id, pid, abandon)
    # A member of a team already out is disqualified: the team was out already.
    await relay_ws.take_member_out(
        session_maker, race_id, relay["members"][1][0], cheat, disqualify_team=True
    )
    assert (await _get(session_maker, RelayTeam, relay["teams"][1])).status == (
        ParticipantStatus.DISQUALIFIED
    )
    # A disqualification once the race finished puts its team out, without a line.
    await _patch(session_maker, Race, race_id, status=RaceStatus.FINISHED)
    await relay_ws.take_member_out(
        session_maker, race_id, relay["members"][0][0], cheat, disqualify_team=True
    )
    assert (await _get(session_maker, RelayTeam, relay["teams"][0])).status == (
        ParticipantStatus.DISQUALIFIED
    )

    assert await _public_lines(session_maker, race_id) == ["Team 2 is out."]
