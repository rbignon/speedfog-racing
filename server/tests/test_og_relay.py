"""Tests for the relay race OG card."""

from __future__ import annotations

import datetime as dt
import re
import uuid
from pathlib import Path
from types import SimpleNamespace
from xml.etree import ElementTree as ET

from speedfog_racing.models import ParticipantStatus, RaceStatus
from speedfog_racing.services.og_image import (
    _TEAM_NAME_END,
    _TEAM_NAME_X_RANKED,
    PLAYER_COLORS,
    _cache_key,
    build_relay_context,
    race_og_description,
    render_race_og,
    render_svg,
    team_name_width,
)

_PNG_MAGIC = b"\x89PNG\r\n\x1a\n"
_WEB_CONSTANTS = (
    Path(__file__).resolve().parents[2] / "web" / "src" / "lib" / "dag" / "constants.ts"
)


def _user(name: str) -> SimpleNamespace:
    return SimpleNamespace(
        id=uuid.uuid4(),
        twitch_username=name,
        twitch_display_name=name.capitalize(),
        twitch_avatar_url=f"https://cdn/{name}.png",
    )


def _team(
    name: str,
    *,
    status: ParticipantStatus = ParticipantStatus.REGISTERED,
    igt_ms: int = 0,
    color_index: int = 0,
) -> SimpleNamespace:
    return SimpleNamespace(
        id=uuid.uuid4(),
        name=name,
        color_index=color_index,
        status=status,
        igt_ms=igt_ms,
        finished_at=None,
    )


def _member(team: SimpleNamespace, name: str) -> SimpleNamespace:
    user = _user(name)
    return SimpleNamespace(
        user=user,
        user_id=user.id,
        relay_team_id=team.id,
        status=team.status,
        igt_ms=team.igt_ms,
    )


def _relay_race(
    *,
    status: str,
    teams: list[SimpleNamespace],
    members_per_team: int = 3,
    max_participants: int | None = None,
) -> SimpleNamespace:
    organizer = _user("organizer")
    participants = [
        _member(team, f"{team.name.lower().replace(' ', '')}{i}")
        for team in teams
        for i in range(members_per_team)
    ]
    return SimpleNamespace(
        id=uuid.uuid4(),
        name="Relay Runback",
        status=RaceStatus(status),
        organizer=organizer,
        organizer_id=organizer.id,
        participants=participants,
        seed=SimpleNamespace(
            pool=SimpleNamespace(name="linear_route", config={"name": "Linear Route"})
        ),
        scheduled_at=None,
        max_participants=max_participants,
        is_relay=True,
        relay_team_size=members_per_team,
        relay_teams=teams,
    )


async def _context(race: SimpleNamespace) -> dict:
    return await build_relay_context(race, avatar_lookup=lambda url: b"AVATAR")


def test_player_colors_match_web_palette() -> None:
    source = _WEB_CONSTANTS.read_text(encoding="utf-8")
    block = source.split("PLAYER_COLORS = [", 1)[1].split("];", 1)[0]
    web = [hex_.lower() for hex_ in re.findall(r'"(#[0-9a-fA-F]{6})"', block)]
    assert [c.lower() for c in PLAYER_COLORS] == web


async def test_finished_rows_rank_teams_and_name_the_winning_team() -> None:
    a = _team("Alpha", status=ParticipantStatus.FINISHED, igt_ms=2380128)
    b = _team("Bravo", status=ParticipantStatus.FINISHED, igt_ms=2177358)
    c = _team("Charlie", status=ParticipantStatus.ABANDONED, igt_ms=900000)
    ctx = await _context(_relay_race(status="finished", teams=[a, c, b]))
    rows = ctx["rows"]
    assert [r["name"] for r in rows] == ["Bravo", "Alpha", "Charlie"]
    assert [r["rank"] for r in rows] == ["1st", "2nd", None]
    assert [r["time"] for r in rows] == ["36:17", "39:40", "DNF"]


async def test_finished_tie_breaks_on_finish_time() -> None:
    early = _team("Early", status=ParticipantStatus.FINISHED, igt_ms=2000000)
    late = _team("Late", status=ParticipantStatus.FINISHED, igt_ms=2000000)
    early.finished_at = dt.datetime(2026, 12, 4, 20, 0)  # naive, as SQLite returns it
    late.finished_at = dt.datetime(2026, 12, 4, 20, 5, tzinfo=dt.UTC)
    ctx = await _context(_relay_race(status="finished", teams=[late, early]))
    assert [r["name"] for r in ctx["rows"]] == ["Early", "Late"]


async def test_finished_with_no_finished_team_has_no_rank() -> None:
    teams = [_team(n, status=ParticipantStatus.ABANDONED) for n in ("Alpha", "Bravo")]
    ctx = await _context(_relay_race(status="finished", teams=teams))
    assert [r["rank"] for r in ctx["rows"]] == [None, None]
    assert [r["time"] for r in ctx["rows"]] == ["DNF", "DNF"]


async def test_empty_teams_are_left_out() -> None:
    alpha, empty, bravo = _team("Alpha"), _team("Team 3"), _team("Bravo")
    race = _relay_race(status="setup", teams=[alpha, empty, bravo], members_per_team=4)
    race.participants = [_member(alpha, f"a{i}") for i in range(4)] + [_member(bravo, "b")]
    ctx = await _context(race)
    assert [r["name"] for r in ctx["rows"]] == ["Alpha", "Bravo"]
    assert ctx["participant_count_label"] == "2 teams of 4"

    race.participants = []
    ctx = await _context(race)
    assert ctx["rows"] == []
    assert ctx["participant_count_label"] == "0 teams of 4"
    assert "No teams yet" in render_svg("relay", ctx)


async def test_rows_overflow_past_four_teams() -> None:
    four = await _context(_relay_race(status="setup", teams=[_team(f"T{i}") for i in range(4)]))
    assert len(four["rows"]) == 4
    assert four["overflow_teams"] == 0

    five = await _context(_relay_race(status="setup", teams=[_team(f"T{i}") for i in range(5)]))
    assert len(five["rows"]) == 3
    assert five["overflow_teams"] == 2
    assert "+2 more teams" in render_svg("relay", five)


async def test_running_rows_have_no_rank_or_time() -> None:
    teams = [_team("Alpha", status=ParticipantStatus.PLAYING, igt_ms=1000), _team("Bravo")]
    ctx = await _context(_relay_race(status="running", teams=teams))
    assert [r["name"] for r in ctx["rows"]] == ["Alpha", "Bravo"]
    assert all(r["rank"] is None and r["time"] is None for r in ctx["rows"])


async def test_long_team_name_fits_its_column() -> None:
    """Against the width estimate (a full em per wide glyph), not rendered pixels."""
    long_latin = "The Extraordinarily Long Team Name Here!"  # 40, the column's maximum
    cjk = "速霧接力隊" * 4
    teams = [
        _team(long_latin, status=ParticipantStatus.FINISHED, igt_ms=1000),
        _team(cjk, status=ParticipantStatus.FINISHED, igt_ms=2000),
    ]
    ctx = await _context(_relay_race(status="finished", teams=teams))
    column = _TEAM_NAME_END - _TEAM_NAME_X_RANKED
    for row in ctx["rows"]:
        assert team_name_width(row["name"], row["name_size"]) <= column
        assert row["name"].rstrip("…")
    assert ctx["rows"][0]["name"].endswith("…")
    assert ctx["rows"][1]["name"].endswith("…")


async def test_team_name_markup_is_escaped() -> None:
    teams = [_team("Fog & <Friends>", status=ParticipantStatus.FINISHED, igt_ms=1000)]
    svg = render_svg("relay", await _context(_relay_race(status="finished", teams=teams)))
    ET.fromstring(svg)
    assert "Fog &amp; &lt;Friends&gt;" in svg
    assert "RELAY, FINISHED" in svg


def test_cache_key_follows_teams() -> None:
    alpha, bravo = _team("Alpha"), _team("Bravo")
    race = _relay_race(status="setup", teams=[alpha, bravo])
    key = _cache_key(race)
    alpha.name = "Alpha Renamed"
    assert _cache_key(race) != key

    key = _cache_key(race)
    race.participants[0].relay_team_id = bravo.id
    assert _cache_key(race) != key

    # What the setup and live cards do not show leaves the key alone.
    key = _cache_key(race)
    alpha.status = ParticipantStatus.READY
    assert _cache_key(race) == key
    race.status = RaceStatus.RUNNING
    key = _cache_key(race)
    alpha.status, alpha.igt_ms = ParticipantStatus.PLAYING, 61000
    assert _cache_key(race) == key

    done = _team("Done", status=ParticipantStatus.FINISHED, igt_ms=1000)
    finished = _relay_race(status="finished", teams=[done])
    key = _cache_key(finished)
    done.igt_ms = 2000
    assert _cache_key(finished) != key


async def test_render_race_og_relay_writes_png(tmp_path: Path) -> None:
    teams = [_team("Alpha", status=ParticipantStatus.FINISHED, igt_ms=1000), _team("Bravo")]
    race = _relay_race(status="finished", teams=teams)
    race.scheduled_at = dt.datetime(2026, 12, 4, 20, 0, tzinfo=dt.UTC)
    png, _ = await render_race_og(race, cache_dir=tmp_path, avatar_lookup=lambda url: b"AVATAR")
    assert png.startswith(_PNG_MAGIC)


def test_relay_description() -> None:
    teams = [_team("Alpha", status=ParticipantStatus.FINISHED, igt_ms=1000), _team("Bravo")]
    race = _relay_race(status="finished", teams=[*teams, _team("Empty")])
    race.participants = [p for p in race.participants if p.relay_team_id != race.relay_teams[2].id]
    assert race_og_description(race) == (
        "Finished relay race, 2 teams of 3, Linear Route, hosted by Organizer"
    )
