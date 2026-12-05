"""Tests for relay_bot.py's decisions (no database, no server, no socket).

Run from server/, whose .env holds the settings the state check loads:
cd server && uv run pytest ../tools/test_relay_bot.py
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from relay_bot import (
    FAKE_STATE,
    FRESH_IGT_MS,
    Bot,
    Console,
    bound_reply,
    finish_warning,
    load_state,
    loot_line,
    next_action,
    next_gate,
    parse_team,
    request_pass,
    request_take,
    tick,
)

ME = "p-me"
MATE = "p-mate"
FLAGS = {
    "lock_flag": 1050290500,
    "chapel_warp_flag": 1050290501,
    "travel_lock_flag": 1050290503,
    "roundtable_warp_flag": 1050290504,
    "warp_flag_base": 1050290510,
    "zone_flag_base": 1050294000,
    "token_flag_base": 1050297900,
    "token_bits": 24,
}


def member(pid: str, name: str, **over: Any) -> dict[str, Any]:
    return {
        "participant_id": pid,
        "name": name,
        "zones": 0,
        "status": "playing",
        "online": True,
        "ready": False,
        "validated": False,
        **over,
    }


def info(role: str = "waiting", **over: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "team_id": "t1",
        "team_name": "Alpha",
        "team_status": "playing",
        "cap": 4,
        "holder_id": ME if role == "holder" else MATE,
        "holder_online": True,
        "zone_name": None,
        "baton_free_in_s": None,
        "role": role,
        "gates_locked": False,
        "members": [member(ME, "me"), member(MATE, "mate")],
        "flags": FLAGS,
    }
    return {**base, **over}


class Clock:
    def __init__(self) -> None:
        self.t = 100.0

    def __call__(self) -> float:
        return self.t


@pytest.fixture
def clock() -> Clock:
    return Clock()


@pytest.fixture
def bot(clock: Clock) -> Bot:
    return Bot(
        name="me", participant_id=ME, mod_token="tok", team_name="Alpha", clock=clock
    )


def running(bot: Bot, relay: dict[str, Any], igt_ms: int = 0) -> None:
    """Put the bot where an auth_ok on a running race leaves it."""
    out = next_action(
        bot,
        {
            "type": "auth_ok",
            "race": {"status": "running"},
            "participants": [{"id": relay["team_id"], "igt_ms": igt_ms}],
            "relay": relay,
        },
    )
    del out


TAKE: dict[str, Any] = {
    "type": "relay_take",
    "handoff_id": "h2",
    "state": None,
    "igt_ms": 90_000,
    "defeat_flags": [],
    "warp_flag": None,
    "zone_name": None,
}

GRAPH = {
    "nodes": {
        "start": {"type": "start", "layer": 0, "exits": [{"to": "a"}]},
        "a": {"type": "mini_dungeon", "layer": 1, "exits": [{"to": "b"}]},
        "b": {"type": "mini_dungeon", "layer": 2, "exits": [{"to": "final"}]},
        "final": {"type": "final_boss", "layer": 3, "exits": []},
    },
    "event_map": {"21": "a", "22": "b", "23": "final"},
}


def test_bot_answers_a_release_with_its_state(bot: Bot) -> None:
    running(bot, info("holder"), igt_ms=40_000)
    out = next_action(
        bot, {"type": "relay_release", "handoff_id": "h1", "to_name": "x"}
    )
    assert out is not None
    assert (out["type"], out["handoff_id"], out["state"]) == (
        "relay_state",
        "h1",
        FAKE_STATE,
    )
    # The IGT it answers with is the team's, not its own save's.
    assert out["igt_ms"] == 40_000


def test_release_igt_follows_the_clock(bot: Bot, clock: Clock) -> None:
    running(bot, info("holder"), igt_ms=40_000)
    clock.t += 5
    out = next_action(
        bot, {"type": "relay_release", "handoff_id": "h1", "to_name": "x"}
    )
    assert out is not None and out["igt_ms"] == 45_000


def test_bot_acknowledges_a_take_and_becomes_holder(bot: Bot) -> None:
    running(bot, info("waiting"))
    out = next_action(bot, TAKE)
    assert out == {"type": "relay_taken", "handoff_id": "h2"}
    assert bot.holder is True and bot.igt_ms == 90_000


def test_first_report_after_a_take_is_the_given_team_igt(
    bot: Bot, clock: Clock
) -> None:
    running(
        bot,
        info(
            "waiting", members=[member(ME, "me", validated=True), member(MATE, "mate")]
        ),
    )
    next_action(bot, TAKE)
    clock.t += 3
    (first,) = [m for m in tick(bot) if m["type"] == "status_update"]
    assert first["igt_ms"] == 90_000
    clock.t += 1
    (second,) = [m for m in tick(bot) if m["type"] == "status_update"]
    assert (
        second["igt_ms"] == 91_000
    )  # runs on from the first report, not from the take


def test_muted_bot_does_not_acknowledge(bot: Bot) -> None:
    running(bot, info("waiting"))
    bot.muted = True
    assert next_action(bot, TAKE) is None
    assert bot.holder is False
    # A bot that never took the baton reports nothing, whatever the server says.
    next_action(bot, {"type": "relay_update", "relay": info("holder")})
    assert [m for m in tick(bot) if m["type"] == "status_update"] == []


def test_relay_update_sets_the_role(bot: Bot) -> None:
    running(bot, info("holder"))
    assert bot.holder is True
    next_action(bot, {"type": "relay_update", "relay": info("waiting")})
    assert bot.holder is False


def test_waiting_runner_sends_a_fresh_first_report(bot: Bot) -> None:
    running(bot, info("waiting"), igt_ms=500_000)
    (msg,) = [m for m in tick(bot) if m["type"] == "status_update"]
    # The gate looks at the runner's own save, never the team's.
    assert msg["igt_ms"] <= FRESH_IGT_MS


def test_relay_ready_goes_out_once_validated_and_again_after_auth_ok(bot: Bot) -> None:
    running(bot, info("waiting"))
    assert [m for m in tick(bot) if m["type"] == "relay_ready"] == []
    validated = info(
        "waiting", members=[member(ME, "me", validated=True), member(MATE, "mate")]
    )
    next_action(bot, {"type": "relay_update", "relay": validated})
    assert [m for m in tick(bot) if m["type"] == "relay_ready"] == [
        {"type": "relay_ready", "ready": True}
    ]
    assert [m for m in tick(bot) if m["type"] == "relay_ready"] == []
    # Readiness does not survive the socket.
    out = next_action(
        bot,
        {
            "type": "auth_ok",
            "race": {"status": "running"},
            "participants": [],
            "relay": validated,
        },
    )
    assert out == {"type": "relay_ready", "ready": True}


def test_holder_is_not_ready_and_does_not_send_a_fresh_report_twice(bot: Bot) -> None:
    running(
        bot,
        info(
            "holder", members=[member(ME, "me", validated=True), member(MATE, "mate")]
        ),
    )
    sent = tick(bot)
    assert [m["type"] for m in sent] == ["status_update"]


def test_a_member_out_stops(bot: Bot) -> None:
    running(bot, info("holder"))
    gone = info(
        "waiting",
        members=[member(ME, "me", status="disqualified"), member(MATE, "mate")],
    )
    next_action(bot, {"type": "relay_update", "relay": gone})
    assert bot.out is True
    assert tick(bot) == []
    assert (
        next_action(bot, {"type": "relay_release", "handoff_id": "h", "to_name": "x"})
        is None
    )


def test_a_finished_team_stops(bot: Bot) -> None:
    running(bot, info("holder"))
    next_action(
        bot, {"type": "relay_update", "relay": info("waiting", team_status="finished")}
    )
    assert bot.out is True and tick(bot) == []


def test_pass_needs_the_baton_and_a_named_teammate(bot: Bot) -> None:
    running(bot, info("waiting"))
    assert isinstance(request_pass(bot, "mate"), str)  # not the holder
    running(bot, info("holder"))
    assert request_pass(bot, "mate") == {
        "type": "relay_handoff_request",
        "to_participant_id": MATE,
    }
    assert isinstance(request_pass(bot, "nobody"), str)
    assert isinstance(request_pass(bot, "me"), str)


def test_pass_ignores_the_case_of_a_display_name(bot: Bot) -> None:
    running(bot, info("holder", members=[member(ME, "me"), member(MATE, "Mate")]))
    assert request_pass(bot, "MATE") == {
        "type": "relay_handoff_request",
        "to_participant_id": MATE,
    }


def test_console_names_ignore_case_and_a_bot_username_stands_for_its_display_name(
    bot: Bot, clock: Clock
) -> None:
    console = Console("race", "ws://x", [], FAKE_STATE)
    mate = Bot(
        name="begun_test",
        participant_id=MATE,
        mod_token="t2",
        team_name="Alpha",
        clock=clock,
    )
    console.bots = {"me": bot, "begun_test": mate}
    running(bot, info("holder", members=[member(ME, "me"), member(MATE, "Бегун")]))
    assert console.bot("Begun_Test") is mate
    assert console.member_name(bot, "BEGUN_test") == "Бегун"
    assert request_pass(bot, console.member_name(bot, "begun_test")) == {
        "type": "relay_handoff_request",
        "to_participant_id": MATE,
    }
    # A name that is no bot's (the player's own) is kept for request_pass.
    assert console.member_name(bot, "WoSpins") == "WoSpins"
    # So is a bot the giver's rows do not list (another team's).
    running(bot, info("holder", members=[member(ME, "me")]))
    assert console.member_name(bot, "begun_test") == "begun_test"


def test_take_waits_for_the_baton_to_be_free(bot: Bot) -> None:
    running(bot, info("waiting", baton_free_in_s=42))
    refusal = request_take(bot)
    assert isinstance(refusal, str) and "42" in refusal
    next_action(
        bot, {"type": "relay_update", "relay": info("waiting", baton_free_in_s=0)}
    )
    assert request_take(bot) == {"type": "relay_take_request"}


def test_take_from_an_online_holder_names_it(bot: Bot) -> None:
    running(bot, info("waiting"))
    assert request_take(bot) == {"type": "relay_take_request", "holder_id": MATE}


def test_take_never_pulls_from_the_bot_itself_or_an_offline_holder(
    bot: Bot,
) -> None:
    """A holder named with no wait counted is pulled only when it is an
    online teammate: the server would refuse the rest."""
    running(bot, info("waiting", holder_id=ME))
    assert isinstance(request_take(bot), str)
    running(bot, info("waiting", holder_online=False))
    assert isinstance(request_take(bot), str)


def test_take_counts_the_wait_down_from_the_info_received(
    bot: Bot, clock: Clock
) -> None:
    """No update comes when the wait runs out: the bot counts it down from the
    RelayInfo received, as the mod does."""
    running(bot, info("waiting", baton_free_in_s=60))
    clock.t += 59.5
    refusal = request_take(bot)
    assert isinstance(refusal, str) and "free in 1 s" in refusal
    clock.t += 0.5
    assert request_take(bot) == {"type": "relay_take_request"}


def test_take_counts_from_the_latest_info(bot: Bot, clock: Clock) -> None:
    """A holder that came back then left again: the new wait counts from its
    own receipt, even when it reads the same as the last one."""
    running(bot, info("waiting", baton_free_in_s=60))
    clock.t += 50
    next_action(
        bot, {"type": "relay_update", "relay": info("waiting", baton_free_in_s=60)}
    )
    clock.t += 15
    refusal = request_take(bot)
    assert isinstance(refusal, str) and "free in 45 s" in refusal
    clock.t += 45
    assert request_take(bot) == {"type": "relay_take_request"}


def test_next_gate_steps_one_layer_then_the_final_boss() -> None:
    assert next_gate(GRAPH, "start") == ("a", 21)
    assert next_gate(GRAPH, "a") == ("b", 22)
    # At the deepest layer only the final boss is left.
    assert next_gate(GRAPH, "b") == ("final", 23)
    assert isinstance(next_gate(GRAPH, "final"), str)


def test_parse_team_rejects_what_a_run_cannot_use() -> None:
    assert parse_team("Alpha=a,b") == ("Alpha", ["a", "b"])
    # A team of one bot, which players joining from the web complete.
    assert parse_team("Alpha=a") == ("Alpha", ["a"])
    for bad in ("Alpha", "Alpha=", "=a,b", "Alpha=a,a", "Alpha=a,"):
        with pytest.raises(ValueError):
            parse_team(bad)


def test_finish_warns_unless_the_team_is_at_the_final_boss() -> None:
    assert finish_warning(GRAPH, "a") is not None
    assert finish_warning(GRAPH, "final") is None


STATE: dict[str, Any] = {"grace_flags": [71_190, 76_101]}


def test_bot_answers_a_release_with_the_state_it_was_given(bot: Bot) -> None:
    bot.state = STATE
    running(bot, info("holder"))
    out = next_action(
        bot, {"type": "relay_release", "handoff_id": "h1", "to_name": "x"}
    )
    assert out is not None and out["state"] == STATE


def test_load_state_reads_a_valid_file(tmp_path: Path) -> None:
    path = tmp_path / "state.json"
    path.write_text(json.dumps(STATE), encoding="utf-8")
    assert load_state(path) == STATE
    # The list may be left out: the server's model gives it empty.
    path.write_text("{}", encoding="utf-8")
    assert load_state(path) == {"grace_flags": []}


def test_load_state_names_a_missing_file(tmp_path: Path) -> None:
    missing = tmp_path / "nope.json"
    with pytest.raises(ValueError, match="cannot read") as caught:
        load_state(missing)
    assert str(missing) in str(caught.value)


def test_load_state_refuses_what_the_server_would_drop(tmp_path: Path) -> None:
    path = tmp_path / "state.json"
    for bad in (
        "not json",
        json.dumps({"grace_flags": [71_190, -1]}),
        json.dumps({"grace_flags": list(range(1001))}),
    ):
        path.write_text(bad, encoding="utf-8")
        with pytest.raises(ValueError, match="not a valid CharacterState"):
            load_state(path)


def token_update(token: int | None, bound: bool) -> dict[str, Any]:
    return {"type": "relay_update", "relay": info(token=token, bound=bound)}


def test_bot_confirms_a_token_once_per_token(bot: Bot) -> None:
    unbound = token_update(4242, False)
    next_action(bot, unbound)
    assert bound_reply(bot) == {"type": "relay_bound", "token": 4242}
    # An update that still reads unbound (before the server took the
    # confirmation in) does not draw a second one.
    next_action(bot, unbound)
    assert bound_reply(bot) is None
    next_action(bot, token_update(4242, True))
    assert bound_reply(bot) is None
    # A race reset clears the token; the next one drawn is confirmed again.
    next_action(bot, token_update(None, False))
    assert bound_reply(bot) is None
    next_action(bot, token_update(4242, False))
    assert bound_reply(bot) == {"type": "relay_bound", "token": 4242}


def test_bot_confirms_a_different_token_and_stays_quiet_when_bound(bot: Bot) -> None:
    next_action(bot, token_update(1, False))
    assert bound_reply(bot) == {"type": "relay_bound", "token": 1}
    next_action(bot, token_update(2, False))
    assert bound_reply(bot) == {"type": "relay_bound", "token": 2}
    next_action(bot, token_update(3, True))
    assert bound_reply(bot) is None


def test_bot_confirms_the_token_of_an_auth_ok_again_after_a_reconnection(
    bot: Bot,
) -> None:
    next_action(bot, token_update(7, False))
    assert bound_reply(bot) is not None
    auth_ok = {
        "type": "auth_ok",
        "race": {"status": "setup"},
        "participants": [{"id": "t1", "igt_ms": 0}],
        "relay": info(token=7, bound=False),
    }
    next_action(bot, auth_ok)
    assert bound_reply(bot) == {"type": "relay_bound", "token": 7}


def test_loot_is_reported_and_answers_nothing(bot: Bot) -> None:
    loot = {
        "type": "relay_loot",
        "paid": False,
        "announce": {"runner": "Roger", "boss": "Godrick"},
        "entries": [{"flag": 10000800, "runes": 13000}, {"flag": 10000801}],
    }
    assert next_action(bot, loot) is None
    assert loot_line(loot) == "loot: 2 entries, paid=False, Roger defeated Godrick"
    assert loot_line({**loot, "announce": None, "paid": True, "entries": []}) == (
        "loot: 0 entries, paid=True"
    )


def reported(bot: Bot) -> dict[str, Any]:
    (update,) = [m for m in tick(bot) if m["type"] == "status_update"]
    return update


def test_a_holder_bot_reports_the_phase_it_was_given(bot: Bot) -> None:
    running(bot, info("holder"))
    assert "boss_phase" not in reported(bot)
    bot.boss_phase = 2
    assert reported(bot)["boss_phase"] == 2


def test_a_take_received_returns_the_phase_to_zero(bot: Bot) -> None:
    running(bot, info("waiting"))
    bot.boss_phase = 1
    next_action(bot, TAKE)
    assert bot.boss_phase == 0
    assert "boss_phase" not in reported(bot)


def test_a_bot_logs_its_music_flags_when_they_change(
    bot: Bot, capsys: pytest.CaptureFixture[str]
) -> None:
    running(bot, info("waiting"))
    capsys.readouterr()
    music = info("waiting", music_flags=[1050292000, 1050292900])
    next_action(bot, {"type": "relay_update", "relay": music})
    out = capsys.readouterr().out
    assert out.count("boss music") == 1
    assert "[me] boss music: [1050292000, 1050292900]" in out
    next_action(bot, {"type": "relay_update", "relay": music})
    assert capsys.readouterr().out == ""
    next_action(bot, {"type": "relay_update", "relay": info("waiting", music_flags=[])})
    assert "[me] boss music: off" in capsys.readouterr().out


def test_an_info_without_music_fields_reads_as_no_music(
    bot: Bot, capsys: pytest.CaptureFixture[str]
) -> None:
    running(bot, info("waiting"))
    assert bot.music_flags == []
    assert "boss music" not in capsys.readouterr().out


def test_the_phase_command_checks_its_arguments(
    bot: Bot, capsys: pytest.CaptureFixture[str]
) -> None:
    console = Console("race", "ws://x", [], FAKE_STATE)
    console.bots = {"me": bot}
    running(bot, info("waiting"))
    capsys.readouterr()
    console.set_phase("ghost", "1")
    console.set_phase("me", "3")
    console.set_phase("me", "one")
    assert bot.boss_phase == 0
    console.set_phase("ME", "1")
    assert bot.boss_phase == 1
    assert "only while it holds the baton" in capsys.readouterr().out
    running(bot, info("holder"))
    console.set_phase("me", "2")
    assert bot.boss_phase == 2
    out = capsys.readouterr().out
    assert "phase 2" in out
    assert "only while" not in out
