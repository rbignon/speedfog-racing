"""OG image rendering pipeline: Jinja SVG templates → PNG bytes."""

from __future__ import annotations

import asyncio
import base64
import datetime as dt
import hashlib
import logging
import math
import unicodedata
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC
from pathlib import Path
from typing import Any
from uuid import UUID
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import resvg_py
from jinja2 import Environment, FileSystemLoader, select_autoescape

from speedfog_racing.discord import _format_igt
from speedfog_racing.models import (
    Event,
    Participant,
    ParticipantStatus,
    Race,
    RaceStatus,
    RelayTeam,
    User,
)
from speedfog_racing.schemas import EVENT_PHASES, EventConfig, as_aware_utc
from speedfog_racing.services.event_service import (
    JOINABLE_PHASES,
    MIN_UPCOMING_PLAYERS,
    apply_walkovers,
    bracket_draw,
    compute_ladder,
    compute_qualified,
    current_stage_key,
    event_window,
    fed_field,
    newcomer_flags,
    next_stage_key,
    resolve_stages,
    resolve_withdrawn,
    slot_label,
)
from speedfog_racing.services.pool_service import format_pool_display_name
from speedfog_racing.services.relay import RELAY_TEAM_SIZE_MAX
from speedfog_racing.services.speedrun_service import CountedRun, SpeedrunSub

logger = logging.getLogger(__name__)

_TEMPLATES_DIR = Path(__file__).resolve().parent.parent / "templates"
_env = Environment(
    loader=FileSystemLoader(_TEMPLATES_DIR),
    # select_autoescape matches filename suffixes: ".svg" alone would miss
    # our "*.svg.j2" template names and silently disable escaping.
    autoescape=select_autoescape(["svg.j2", "svg", "xml"]),
)

_TEMPLATE_BY_KIND = {
    "setup": "og/setup.svg.j2",
    "relay": "og/relay.svg.j2",
    "running": "og/running.svg.j2",
    "finished": "og/finished.svg.j2",
    "daily": "og/daily.svg.j2",
    "event_upcoming": "og/event_upcoming.svg.j2",
    "event_entrants": "og/event_entrants.svg.j2",
    "event_stage": "og/event_stage.svg.j2",
    "event_brackets": "og/event_brackets.svg.j2",
    "event_winner": "og/event_winner.svg.j2",
    "speedrun_board": "og/speedrun_board.svg.j2",
    "speedrun_seed": "og/speedrun_seed.svg.j2",
}

# Folded into cache filenames so a visual redesign of the templates, or a change
# in how they are rasterized, stops serving stale PNGs. Bump on every refresh.
_TEMPLATE_VERSION = 7

_FONT_DIR = Path(__file__).resolve().parent.parent / "static" / "fonts"


def render_svg(kind: str, ctx: dict[str, Any]) -> str:
    """Render the OG SVG for a given card kind (a race status, or an event shape)."""
    name = _TEMPLATE_BY_KIND[kind]
    template = _env.get_template(name)
    return template.render(**ctx)


def rasterize_svg(svg: str) -> bytes:
    """Rasterize an SVG string to PNG bytes at the SVG's intrinsic size.

    System fonts stay enabled as a fallback for glyphs outside our latin
    subsets (e.g. non-latin Twitch display names, emoji in race names): the
    host needs the emoji and CJK font packages (deploy/README.md).
    """
    return bytes(resvg_py.svg_to_bytes(svg_string=svg, font_dirs=[str(_FONT_DIR)]))


_MAX_RACE_NAME = 28
_MAX_AVATARS = 6


STATUS_LABEL = {
    RaceStatus.SETUP: "Upcoming",
    RaceStatus.RUNNING: "Live",
    RaceStatus.FINISHED: "Finished",
}

ACCENT_COLOR = {
    RaceStatus.SETUP: "#4aae8c",  # verdigris (open)
    RaceStatus.RUNNING: "#dc6a51",  # ember
    RaceStatus.FINISHED: "#7ba2cc",  # steel
}

assert ACCENT_COLOR.keys() == STATUS_LABEL.keys(), (
    "ACCENT_COLOR and STATUS_LABEL must cover the same RaceStatus values"
)


def _truncate(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    return text[: limit - 1].rstrip() + "…"


DAILY_ACCENT_COLOR = "#c8a44e"


def format_daily_date(d: dt.date) -> str:
    """Format a daily date as 'Weekday D Month YYYY' (e.g. 'Monday 27 April 2026')."""
    return f"{d.strftime('%A')} {d.day} {d.strftime('%B %Y')}"


def format_pool(race: Race) -> str:
    """The race's pool as the rest of the site names it, or a card-sized stand-in."""
    if race.seed is None:
        return "Unknown pool"
    return format_pool_display_name(race.seed.pool)


def _build_daily_context(race: Race) -> dict[str, Any]:
    assert race.daily_date is not None
    return {
        "accent_color": DAILY_ACCENT_COLOR,
        "date_label": format_daily_date(race.daily_date),
        "pool_display_name": format_pool(race),
    }


def _format_scheduled(scheduled_at: Any, tz_name: str | None) -> str | None:
    if scheduled_at is None:
        return None
    tz: Any = UTC
    if tz_name:
        try:
            tz = ZoneInfo(tz_name)
        except ZoneInfoNotFoundError:
            logger.warning("invalid organizer timezone %r, falling back to UTC", tz_name)
    local = scheduled_at.astimezone(tz)
    offset = local.utcoffset() or dt.timedelta(0)
    total_minutes = int(offset.total_seconds() // 60)
    sign = "+" if total_minutes >= 0 else "-"
    hours, minutes = divmod(abs(total_minutes), 60)
    if minutes:
        suffix = f"UTC{sign}{hours}:{minutes:02d}"
    elif total_minutes == 0:
        suffix = "UTC"
    else:
        suffix = f"UTC{sign}{hours}"
    return str(local.strftime("%b %d, %H:%M")) + " " + suffix


# resvg trusts the media type declared in a data URI instead of sniffing the
# bytes, and silently draws nothing when the two disagree, so name the format.
_IMAGE_MAGIC = (
    (b"\x89PNG\r\n\x1a\n", "png"),
    (b"\xff\xd8\xff", "jpeg"),
    (b"GIF8", "gif"),
    (b"<svg", "svg+xml"),
    (b"<?xml", "svg+xml"),
)


def _image_subtype(image_bytes: bytes) -> str | None:
    """The image/* subtype these bytes announce, or None if they announce none."""
    head = image_bytes.lstrip()
    subtype = next((s for magic, s in _IMAGE_MAGIC if head.startswith(magic)), None)
    if subtype is None and image_bytes[:4] == b"RIFF" and image_bytes[8:12] == b"WEBP":
        subtype = "webp"
    return subtype


def _b64(image_bytes: bytes) -> str:
    return f"data:image/{_image_subtype(image_bytes) or 'png'};base64," + base64.b64encode(
        image_bytes
    ).decode("ascii")


def _previews(race: Race) -> tuple[list[Any], int, Any]:
    """Return (avatar_previews, overflow_count, winner_participant_or_None)."""
    if race.status == RaceStatus.FINISHED:
        finished = sorted(
            (p for p in race.participants if p.status == ParticipantStatus.FINISHED),
            key=lambda p: p.igt_ms,
        )
        non_finished = [p for p in race.participants if p.status != ParticipantStatus.FINISHED]
        ordered = finished + non_finished
        winner_p = finished[0] if finished else None
    else:
        ordered = list(race.participants)
        winner_p = None

    head = ordered[:_MAX_AVATARS]
    overflow = max(0, len(ordered) - _MAX_AVATARS)
    return head, overflow, winner_p


def _participant_count_label(race: Race) -> str:
    n = len(race.participants)
    if race.status == RaceStatus.SETUP and race.max_participants is not None:
        body = f"{n}/{race.max_participants} player"
    else:
        body = f"{n} player"
    if n != 1:
        body += "s"
    return body


AvatarLookup = Callable[[str | None], bytes] | Callable[[str | None], Awaitable[bytes]]


async def _resolve(lookup: AvatarLookup, url: str | None) -> bytes:
    result = lookup(url)
    if hasattr(result, "__await__"):
        return await result
    return result


async def build_context(race: Race, *, avatar_lookup: AvatarLookup) -> dict[str, Any]:
    head, overflow, winner_p = _previews(race)
    participants = []
    for p in head:
        avatar_bytes = await _resolve(avatar_lookup, p.user.twitch_avatar_url)
        participants.append(
            {
                "name": p.user.twitch_display_name or p.user.twitch_username,
                "avatar_b64": _b64(avatar_bytes),
            }
        )
    organizer_avatar = await _resolve(avatar_lookup, race.organizer.twitch_avatar_url)
    winner_dict = None
    if winner_p is not None:
        winner_avatar = await _resolve(avatar_lookup, winner_p.user.twitch_avatar_url)
        winner_dict = {
            "name": winner_p.user.twitch_display_name or winner_p.user.twitch_username,
            "avatar_b64": _b64(winner_avatar),
        }
    return {
        "race_name": _truncate(race.name, _MAX_RACE_NAME),
        "status_label": STATUS_LABEL[race.status],
        "accent_color": ACCENT_COLOR[race.status],
        "pool_name": format_pool(race),
        "participant_count_label": _participant_count_label(race),
        "organizer_name": race.organizer.twitch_display_name or race.organizer.twitch_username,
        "organizer_avatar_b64": _b64(organizer_avatar),
        "participants": participants,
        "overflow_count": overflow,
        "winner": winner_dict,
        "scheduled_label": (
            _format_scheduled(race.scheduled_at, getattr(race.organizer, "timezone", None))
            if race.status == RaceStatus.SETUP
            else None
        ),
    }


def _cache_key(race: Race) -> str:
    # A relay card shows the teams: their names, colors and members, and once
    # finished their results. A live team's IGT (or a team turning ready) is
    # left out, as the card does not show it: it moves every second.
    finished = race.status == RaceStatus.FINISHED
    teams = (
        "|teams="
        + ";".join(
            f"{t.id}:{t.name}:{t.color_index}:"
            + (f"{t.status.value}:{t.igt_ms}:" if finished else "")
            + ",".join(str(p.user_id) for p in members)
            for t, members in relay_card_teams(race)
        )
        if race.is_relay
        else ""
    )
    if race.status == RaceStatus.FINISHED:
        finishers = sorted(
            (
                (str(p.user_id), p.igt_ms)
                for p in race.participants
                if p.status == ParticipantStatus.FINISHED
            ),
            key=lambda t: t[1],
        )
        snapshot = "F:" + "|".join(f"{uid}@{igt}" for uid, igt in finishers) + teams
    else:
        ids = sorted(str(p.user_id) for p in race.participants)
        scheduled = int(race.scheduled_at.timestamp()) if race.scheduled_at else "none"
        tz = getattr(race.organizer, "timezone", None) or "utc"
        snapshot = (
            race.status.value
            + ":"
            + ",".join(ids)
            + f"|max={race.max_participants}"
            + f"|sched={scheduled}"
            + f"|tz={tz}"
            # Renamable in SETUP only, so the finished snapshot leaves it out.
            + f"|name={race.name}"
            + teams
        )
    return hashlib.sha256(snapshot.encode("utf-8")).hexdigest()[:8]


async def render_race_og(
    race: Race,
    *,
    cache_dir: Path,
    avatar_lookup: AvatarLookup,
) -> tuple[bytes, str]:
    cache_dir.mkdir(parents=True, exist_ok=True)
    key = _cache_key(race)
    cached = cache_dir / f"{race.id}-v{_TEMPLATE_VERSION}-{key}.png"
    if cached.exists():
        return cached.read_bytes(), key
    if race.is_relay:
        ctx = await build_relay_context(race, avatar_lookup=avatar_lookup)
        svg = render_svg("relay", ctx)
    else:
        ctx = await build_context(race, avatar_lookup=avatar_lookup)
        svg = render_svg(race.status.value, ctx)
    png = await asyncio.to_thread(rasterize_svg, svg)
    cached.write_bytes(png)
    return png, key


def race_og_description(race: Race) -> str:
    """The share description of a race: what it is, its field, pool and host."""
    status_label = STATUS_LABEL[race.status]
    organizer = race.organizer.twitch_display_name or race.organizer.twitch_username
    if race.is_relay:
        field = f"relay race, {_relay_teams_label(race, len(relay_card_teams(race)))}"
    else:
        field = f"race, {len(race.participants)} player(s)"
    return f"{status_label} {field}, {format_pool(race)}, hosted by {organizer}"


# --- relay races ------------------------------------------------------------

# The team colors: a copy of the web's PLAYER_COLORS (web/src/lib/dag/constants.ts),
# which stays the source of truth; a test keeps the two lists equal.
PLAYER_COLORS = (
    "#45AEE0",
    "#E9718C",
    "#55CE82",
    "#EE9550",
    "#9184E8",
    "#EFD35D",
    "#3EC4AE",
    "#D876E3",
    "#D95C63",
    "#A8D84C",
    "#7B87E8",
    "#47C495",
    "#E5B24A",
    "#E070AC",
    "#3FC3DE",
    "#8CC8EE",
    "#EDA2A2",
    "#92DFAC",
    "#EFB683",
    "#ABA3EC",
)

# One row per team; past the rows' room, the last row says how many are left out.
_MAX_TEAM_ROWS = 4
_PLACES = ("1st", "2nd", "3rd", "4th")
# The team name runs from its x (after the rank column on a finished card) to
# 20px before the members' avatars (x=640).
_TEAM_NAME_X = 82
_TEAM_NAME_X_RANKED = 150
_TEAM_NAME_END = 620
_TEAM_NAME_SIZE = 36
_TEAM_NAME_FLOOR = 28
_NEVER = dt.datetime.max.replace(tzinfo=UTC)


def relay_card_teams(race: Race) -> list[tuple[RelayTeam, list[Participant]]]:
    """The teams a relay card shows, with their members: an empty team is left
    out. A finished race lists its finished teams by result (IGT, then finish
    time), then the others; otherwise the teams keep the race's order."""
    members: dict[UUID, list[Participant]] = {}
    for p in race.participants:
        if p.relay_team_id is not None:
            members.setdefault(p.relay_team_id, []).append(p)
    teams = [t for t in race.relay_teams if t.id in members]
    if race.status == RaceStatus.FINISHED:
        finished = sorted(
            (t for t in teams if t.status == ParticipantStatus.FINISHED),
            key=lambda t: (t.igt_ms, as_aware_utc(t.finished_at) or _NEVER),
        )
        teams = finished + [t for t in teams if t.status != ParticipantStatus.FINISHED]
    return [(t, members[t.id]) for t in teams]


def team_name_width(name: str, size: int) -> float:
    """Estimated width of a team name in pixels: Barlow Condensed's average
    advance per latin glyph, a full em per wide glyph (CJK, emoji), which a
    system font draws."""
    return sum(
        size if unicodedata.east_asian_width(ch) in ("W", "F") else _BARLOW_MIXED_RATIO * size
        for ch in name
    )


def _fit_team_name(name: str, width: int) -> tuple[str, int]:
    """The team name and its font size: stepped down to a floor, then cut."""
    size = _TEAM_NAME_SIZE
    while size > _TEAM_NAME_FLOOR and team_name_width(name, size) > width:
        size -= 2
    if team_name_width(name, size) > width:
        room = width - team_name_width("…", size)
        while name and team_name_width(name, size) > room:
            name = name[:-1]
        name = name.rstrip() + "…"
    return name, size


def _relay_teams_label(race: Race, teams: int) -> str:
    """ "4 teams of 3": no longer than a solo card's player count, so the bottom
    line holds a long pool name beside the organizer and the schedule."""
    return f"{_count_label(teams, 'team')} of {race.relay_team_size}"


async def build_relay_context(race: Race, *, avatar_lookup: AvatarLookup) -> dict[str, Any]:
    """The relay card: one row per team (color, name, members' avatars), and on a
    finished race the rank and the team's time, or DNF."""
    teams = relay_card_teams(race)
    shown = teams if len(teams) <= _MAX_TEAM_ROWS else teams[: _MAX_TEAM_ROWS - 1]
    ranked = race.status == RaceStatus.FINISHED
    name_width = _TEAM_NAME_END - (_TEAM_NAME_X_RANKED if ranked else _TEAM_NAME_X)
    rows = []
    for index, (team, members) in enumerate(shown):
        name, size = _fit_team_name(team.name, name_width)
        done = ranked and team.status == ParticipantStatus.FINISHED
        rows.append(
            {
                "name": name,
                "name_size": size,
                "color": PLAYER_COLORS[team.color_index % len(PLAYER_COLORS)],
                "members": [
                    {"avatar_b64": _b64(await _resolve(avatar_lookup, p.user.twitch_avatar_url))}
                    for p in members[:RELAY_TEAM_SIZE_MAX]
                ],
                "rank": _PLACES[index] if done else None,
                "time": (_format_igt(team.igt_ms) if done else "DNF") if ranked else None,
            }
        )
    return {
        "status": race.status.value,
        "race_name": _truncate(race.name, _MAX_RACE_NAME),
        "status_label": STATUS_LABEL[race.status],
        "accent_color": ACCENT_COLOR[race.status],
        "pool_name": format_pool(race),
        "participant_count_label": _relay_teams_label(race, len(teams)),
        "organizer_name": race.organizer.twitch_display_name or race.organizer.twitch_username,
        "scheduled_label": (
            _format_scheduled(race.scheduled_at, getattr(race.organizer, "timezone", None))
            if race.status == RaceStatus.SETUP
            else None
        ),
        "name_x": _TEAM_NAME_X_RANKED if ranked else _TEAM_NAME_X,
        "rows": rows,
        "overflow_teams": len(teams) - len(shown),
    }


async def render_daily_og(race: Race, *, cache_dir: Path) -> bytes:
    """Render the OG image for a Daily Seed.

    The cache key is just the daily date: the rendered output is fully
    determined by ``race.daily_date`` and the pool's display name (immutable
    after creation), so there is no need for a hashed key.
    The template version joins the name so redesigns invalidate old renders.
    """
    cache_dir.mkdir(parents=True, exist_ok=True)
    cached = cache_dir / f"daily-v{_TEMPLATE_VERSION}-{race.daily_date}.png"
    if cached.exists():
        return cached.read_bytes()
    ctx = _build_daily_context(race)
    svg = render_svg("daily", ctx)
    png = await asyncio.to_thread(rasterize_svg, svg)
    cached.write_bytes(png)
    return png


# --- events -----------------------------------------------------------------

EVENT_STATUS_LABEL = {
    "upcoming": "Upcoming",
    "qualifier": "Qualifier open",
    "cut": "Playoffs incoming",
    "playoffs": "Playoffs",
    "finished": "Finished",
}

# The event page's phase signals, with verdigris standing in for the page's grey
# on an announced event: an OG card is a poster, and grey reads as disabled.
EVENT_ACCENT_COLOR = {
    "upcoming": "#4aae8c",  # verdigris
    "qualifier": "#dc6a51",  # ember
    "cut": "#c8a44e",  # brass
    "playoffs": "#dc6a51",  # ember
    "finished": "#7ba2cc",  # steel
}

assert EVENT_ACCENT_COLOR.keys() == EVENT_STATUS_LABEL.keys() == set(EVENT_PHASES), (
    "every phase of EVENT_PHASES needs a label and an accent colour"
)

_MAX_ENTRANTS = 14
_MAX_FIELD_SEATS = 8
_MAX_EVENT_NAME = 40
_MAX_PARTNER_NAME = 20
_MAX_STAGE_LABEL = 24
# Content width of the card: the 1200px canvas minus the 60px side margins.
_CONTENT_WIDTH = 1080
# The lockup keeps clear of the partner logo sitting at x=1064.
_LOCKUP_WIDTH_WITH_LOGO = 888
# A stage caption sets its label and its date apart by this much.
_CAPTION_GAP = 76
# The draw card: whole avatars in rows of 16 at most, two rows per bracket,
# each bracket under its label, the blocks centred between the lockup and the
# footer. Their avatars shrink below the cap only when the blocks would not
# fit, never below the floor: the brackets that would push them under it are
# left off the card, the last first.
_BRACKET_ROW_CELLS = 16
_BRACKET_MAX_ROWS = 2
_BRACKET_AVATAR_MAX = 56
_BRACKET_AVATAR_MIN = 28
_BRACKET_AVATAR_GAP = 8
_BRACKET_ROW_GAP = 8
# From a block's top to its first row, and to its label's baseline.
_BRACKET_LABEL_HEIGHT = 34
_BRACKET_LABEL_BASELINE = 20
_BRACKET_SPACING = 22
_BRACKETS_TOP = 250
_BRACKETS_BOTTOM = 530


@dataclass(frozen=True)
class EventOgSlot:
    """One seat of a playoff line-up: its runner, or what it still waits on."""

    user: User | None
    label: str


@dataclass(frozen=True)
class EventOgBracket:
    """One bracket of the draw card: its label over its runners, row by row."""

    label: str
    rows: list[list[User]]
    overflow_count: int


@dataclass(frozen=True)
class EventOgSummary:
    """Everything an event card shows, settled before any avatar is fetched."""

    kind: str
    phase: str
    status_label: str
    accent_color: str
    partner_name: str | None
    event_name: str
    lockup_font_size: int
    logo_url: str | None
    headline_label: str | None
    headline: str | None
    headline_font_size: int
    caption: str | None
    caption_font_size: int
    stage_label: str | None
    stage_date: str | None
    entrants: list[User]
    overflow_count: int
    field: list[EventOgSlot]
    field_overflow_count: int
    field_size: int
    field_gap: int
    brackets: list[EventOgBracket]
    winner: User | None
    winner_font_size: int
    player_count_label: str | None
    window_label: str
    cache_key: str


def _display_chars(text: str) -> int:
    """Length in latin-sized glyphs: CJK and other full-width characters take two.

    Our latin subsets do not cover them, so they come from the system fallback
    at roughly one em each, twice what the advance ratios below assume.
    """
    return sum(2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1 for ch in text)


def _fitted_size(
    chars: int, *, size: int, floor: int, ratio: float, spacing: float, available: float
) -> int:
    """Step a font down until ``chars`` glyphs fit ``available`` pixels.

    ``ratio`` is the typeface's average advance as a fraction of its size
    (0.6 for Spline Sans Mono, 0.42 for Barlow Condensed in caps).
    """
    while size > floor and chars * (ratio * size + spacing) > available:
        size -= 2
    return size


def _fitting_chars(text: str, budget: int) -> int:
    """How many characters of ``text`` fit a cell ``budget`` latin glyphs wide."""
    if not text:
        return budget
    return max(4, round(budget * len(text) / _display_chars(text)))


def _field_geometry(count: int) -> tuple[int, int]:
    """Avatar size and gap of a line-up, so that any field stays centred and legible."""
    for limit, size, gap in ((2, 112, 56), (4, 96, 44), (6, 84, 30)):
        if count <= limit:
            return size, gap
    return 72, 22


def _draw_bracket(label: str, runners: list[User]) -> EventOgBracket:
    """A bracket of the draw card: its label, cut to fit, over its runners in rows
    of at most 16, split as evenly as they go.

    Past two full rows, the last cell becomes a chip counting the runners left out.
    """
    cap = _BRACKET_ROW_CELLS * _BRACKET_MAX_ROWS
    shown = runners if len(runners) <= cap else runners[: cap - 1]
    overflow_count = len(runners) - len(shown)
    cells = len(shown) + (1 if overflow_count else 0)
    per_row = math.ceil(cells / math.ceil(cells / _BRACKET_ROW_CELLS))
    return EventOgBracket(
        label=_truncate(label, _MAX_STAGE_LABEL),
        rows=[shown[i : i + per_row] for i in range(0, len(shown), per_row)],
        overflow_count=overflow_count,
    )


def _draw_height(brackets: list[EventOgBracket], size: int) -> int:
    """How tall the draw's blocks stand with avatars of ``size``."""
    rows = sum(len(b.rows) for b in brackets)
    return (
        len(brackets) * _BRACKET_LABEL_HEIGHT
        + rows * size
        + (rows - len(brackets)) * _BRACKET_ROW_GAP
        + (len(brackets) - 1) * _BRACKET_SPACING
    )


def _draw_avatar_size(brackets: list[EventOgBracket]) -> int:
    """The largest avatar, up to the cap, that lets every block fit the card's body.

    Below the floor once the brackets are too many: the caller drops some first.
    """
    rows = sum(len(b.rows) for b in brackets)
    room = _BRACKETS_BOTTOM - _BRACKETS_TOP - _draw_height(brackets, 0)
    return min(_BRACKET_AVATAR_MAX, room // rows)


def _event_day(moment: dt.datetime, *, weekday: bool = False) -> str:
    """A calendar day in UTC: "23 September", or "Wednesday 23 September".

    Stage times are evening slots, so the day is all the card shows and the
    viewer's own zone never shifts it.
    """
    day = moment.astimezone(UTC)
    label = f"{day.day} {day.strftime('%B')}"
    return f"{day.strftime('%A')} {label}" if weekday else label


def _event_window_label(starts_at: dt.datetime, ends_at: dt.datetime) -> str:
    start, end = starts_at.astimezone(UTC), ends_at.astimezone(UTC)
    if start.year == end.year:
        return f"{_event_day(start)} - {_event_day(end)} {end.year}"
    return f"{_event_day(start)} {start.year} - {_event_day(end)} {end.year}"


def _entrant_count_label(count: int) -> str | None:
    if not count:
        return None
    return f"{count} player" if count == 1 else f"{count} players"


def summarize_event(
    event: Event, *, now: dt.datetime, finished_before: dict[UUID, int]
) -> EventOgSummary:
    """What the event's card shows at ``now``, resolved the way the event page does.

    ``finished_before`` is the caller's ``count_finished_before`` result: it
    decides who counts as a newcomer, and with that the newcomers' line-up.
    """
    starts_at, qualifier_ends_at, ends_at = event_window(event)
    config = EventConfig.model_validate(event.config)

    resolved = resolve_stages(event, config, now)
    qualifier = resolved.qualifier
    results = resolved.results
    phase = resolved.phase
    mode_keys = config.mode_keys()
    # A showcase's runners were picked by hand: they are not the event's entrants.
    showcase_ids = resolved.showcase_race_ids
    users = {
        p.user_id: p.user
        for race in event.races
        if race.id not in showcase_ids
        for p in race.participants
    }

    final = config.final_stage()

    if phase in JOINABLE_PHASES:
        signed_up = [s.user_id for s in event.signups]
        users.update({s.user_id: s.user for s in event.signups})
    else:
        signed_up = []
    ladder = compute_ladder(
        mode_keys,
        qualifier,
        signed_up=signed_up,
        struck=resolve_withdrawn(config.withdrawn, users),
    )
    newcomers = newcomer_flags(finished_before, event.newcomer_threshold, users.keys())
    ladder_final = bool(qualifier) and all(r.status == RaceStatus.FINISHED for _, r in qualifier)
    forfeits = resolve_withdrawn(config.forfeits, users)
    qualified = compute_qualified(ladder, config, newcomers, ladder_final, forfeits)
    apply_walkovers(config, resolved, qualified, forfeits)

    # The ladder already runs best first, then the runners it could not rank;
    # everyone else joined a race without ever scoring and closes the row.
    ranked_ids = {entry.user_id for entry in ladder}
    ordered = [users[entry.user_id] for entry in ladder if entry.user_id in users]
    ordered += sorted(
        (user for user_id, user in users.items() if user_id not in ranked_ids),
        key=lambda u: u.twitch_username,
    )
    entrants = ordered[:_MAX_ENTRANTS]
    overflow_count = max(0, len(ordered) - _MAX_ENTRANTS)
    player_count = len(users)
    if phase == "upcoming" and player_count < MIN_UPCOMING_PLAYERS:
        entrants, overflow_count, player_count = [], 0, 0

    winner = None
    if phase == "finished" and final is not None:
        result = results[final.key]
        if result.complete and result.entries:
            winner = users.get(result.entries[0].user_id)
    key = current_stage_key(config, resolved, now) or next_stage_key(config, resolved, now)
    stage = config.stage(key or "") if phase in ("cut", "playoffs") else None

    def user_of(user_id: UUID | None) -> User | None:
        return users.get(user_id) if user_id is not None else None

    # From the cut, while no evening is current or next, the card shows the draw.
    brackets: list[EventOgBracket] = []
    if phase in ("cut", "playoffs") and stage is None:
        for bracket, seated in bracket_draw(config, qualified):
            runners = [
                users[user_id] for user_id in seated if user_id in users and user_id not in forfeits
            ]
            if runners:
                brackets.append(_draw_bracket(bracket.label, runners))
        # A single bracket always fits: only an extra one can push the avatars
        # under the floor.
        while len(brackets) > 1 and _draw_avatar_size(brackets) < _BRACKET_AVATAR_MIN:
            brackets.pop()

    headline_label = headline = caption = stage_label = stage_date = None
    field: list[EventOgSlot] = []
    if phase == "upcoming":
        kind = "event_upcoming"
        headline_label = "Qualifier opens"
        headline = _event_day(starts_at, weekday=True)
    elif phase == "qualifier":
        kind = "event_entrants"
        caption = f"Qualifier closes on {_event_day(qualifier_ends_at)}"
    elif winner is not None:
        kind = "event_winner"
    elif stage is not None:
        kind = "event_stage"
        stage_label = _truncate(stage.label, _MAX_STAGE_LABEL)
        stage_moment = resolved.dates.get(stage.key)
        stage_date = _event_day(stage_moment, weekday=True) if stage_moment is not None else None
        if stage.from_:
            # "1st of Quarter B" is the page's phrasing; under an empty ring the
            # card only has room for the stage the runner comes from.
            field = [
                EventOgSlot(user_of(slot.user_id), slot.label.split(" of ", 1)[-1])
                for slot in fed_field(stage, config, results)
                if slot.user_id is None or slot.user_id not in forfeits
            ]
        else:
            field = [
                EventOgSlot(user_of(slot.user_id), slot_label(slot))
                for slot in qualified.get(stage.key, [])
                if not slot.forfeited
            ]
    elif brackets:
        kind = "event_brackets"
    else:
        # Playoffs with no runner drawn yet, or a window that ran out before a
        # final was ever played: the field and a plain caption are what is left.
        kind = "event_entrants"
        caption = "Event finished" if phase == "finished" else EVENT_STATUS_LABEL[phase]

    field_overflow_count = max(0, len(field) - _MAX_FIELD_SEATS)
    field = field[:_MAX_FIELD_SEATS]
    partner_name = _truncate(event.partner_name, _MAX_PARTNER_NAME) if event.partner_name else None
    event_name = _truncate(event.name, _MAX_EVENT_NAME)
    # What the lockup line will read, to size it and to key the cache on it.
    lockup = f"SpeedFog × {partner_name} {event_name}" if partner_name else event_name
    caption_chars = len(caption or "") + len(stage_label or "") + len(stage_date or "")
    field_size, field_gap = _field_geometry(len(field) + (1 if field_overflow_count else 0))
    window_label = _event_window_label(starts_at, ends_at)
    player_count_label = _entrant_count_label(player_count)

    cache_key = hashlib.sha256(
        "|".join(
            [
                kind,
                phase,
                # A relabelled phase re-renders its cards, which the phase alone would not.
                EVENT_STATUS_LABEL[phase],
                lockup,
                headline or "",
                caption or "",
                stage_label or "",
                stage_date or "",
                window_label,
                player_count_label or "",
                event.partner_logo_url or "",
                f"+{overflow_count}/{field_overflow_count}",
                *(str(user.id) for user in entrants),
                *(f"{slot.user.id if slot.user else ''}@{slot.label}" for slot in field),
                *(
                    f"{b.label}:{'/'.join(str(u.id) for row in b.rows for u in row)}"
                    f"+{b.overflow_count}"
                    for b in brackets
                ),
                str(winner.id) if winner is not None else "",
            ]
        ).encode("utf-8")
    ).hexdigest()[:8]

    return EventOgSummary(
        kind=kind,
        phase=phase,
        status_label=EVENT_STATUS_LABEL[phase],
        accent_color=EVENT_ACCENT_COLOR[phase],
        partner_name=partner_name,
        event_name=event_name,
        lockup_font_size=_fitted_size(
            len(lockup),
            size=58,
            floor=40,
            ratio=0.42,
            spacing=2.2,
            available=_LOCKUP_WIDTH_WITH_LOGO if event.partner_logo_url else _CONTENT_WIDTH,
        ),
        logo_url=event.partner_logo_url,
        headline_label=headline_label,
        headline=headline,
        headline_font_size=_fitted_size(
            len(headline or ""),
            size=84,
            floor=60,
            ratio=0.42,
            spacing=2.4,
            available=_CONTENT_WIDTH,
        ),
        caption=caption,
        caption_font_size=_fitted_size(
            caption_chars,
            size=34,
            floor=26,
            ratio=0.6,
            spacing=5,
            available=_CONTENT_WIDTH - (_CAPTION_GAP if stage_label else 0),
        ),
        stage_label=stage_label,
        stage_date=stage_date,
        entrants=entrants,
        overflow_count=overflow_count,
        field=field,
        field_overflow_count=field_overflow_count,
        field_size=field_size,
        field_gap=field_gap,
        brackets=brackets,
        winner=winner,
        winner_font_size=_fitted_size(
            _display_chars(winner.twitch_display_name or winner.twitch_username) if winner else 0,
            size=72,
            floor=48,
            ratio=0.42,
            spacing=1.5,
            available=_CONTENT_WIDTH,
        ),
        player_count_label=player_count_label,
        window_label=window_label,
        cache_key=cache_key,
    )


async def build_event_context(
    summary: EventOgSummary, *, avatar_lookup: AvatarLookup, logo_lookup: AvatarLookup
) -> dict[str, Any]:
    entrants = []
    for user in summary.entrants:
        avatar = await _resolve(avatar_lookup, user.twitch_avatar_url)
        entrants.append({"avatar_b64": _b64(avatar)})

    # A name wider than its own cell would run into its neighbour's.
    cell_chars = max(6, int((summary.field_size + summary.field_gap) / 12))
    field = []
    for slot in summary.field:
        seated: bytes | None = None
        if slot.user is not None:
            seated = await _resolve(avatar_lookup, slot.user.twitch_avatar_url)
        name = (slot.user.twitch_display_name or slot.user.twitch_username) if slot.user else None
        field.append(
            {
                "name": _truncate(name, _fitting_chars(name, cell_chars)) if name else None,
                "avatar_b64": _b64(seated) if seated else None,
                "label": _truncate(slot.label, _fitting_chars(slot.label, cell_chars)),
            }
        )

    # The draw: blocks stacked from the top of their centred band, each row
    # centred on the card, its chip (if any) in the cell after its last runner.
    # Up to 40 avatars, fetched together rather than one cold fetch at a time.
    brackets = []
    size = 0
    if summary.brackets:
        size = _draw_avatar_size(summary.brackets)
        avatars = iter(
            await asyncio.gather(
                *(
                    _resolve(avatar_lookup, user.twitch_avatar_url)
                    for bracket in summary.brackets
                    for row in bracket.rows
                    for user in row
                )
            )
        )
        y = (
            _BRACKETS_TOP
            + (_BRACKETS_BOTTOM - _BRACKETS_TOP - _draw_height(summary.brackets, size)) / 2
        )
        step = size + _BRACKET_AVATAR_GAP
        for bracket in summary.brackets:
            label_y = y + _BRACKET_LABEL_BASELINE
            y += _BRACKET_LABEL_HEIGHT
            laid_rows = []
            overflow = None
            for i, row in enumerate(bracket.rows):
                last = i == len(bracket.rows) - 1
                cells = len(row) + (1 if last and bracket.overflow_count else 0)
                x0 = 600 - (step * cells - _BRACKET_AVATAR_GAP) / 2
                laid = [
                    {"x": x0 + j * step, "avatar_b64": _b64(next(avatars))} for j in range(len(row))
                ]
                if last and bracket.overflow_count:
                    overflow = {"x": x0 + len(row) * step, "y": y, "count": bracket.overflow_count}
                laid_rows.append({"y": y, "cells": laid})
                y += size + (_BRACKET_ROW_GAP if not last else 0)
            brackets.append(
                {
                    "label": bracket.label,
                    "label_y": label_y,
                    "rows": laid_rows,
                    "overflow": overflow,
                }
            )
            y += _BRACKET_SPACING

    winner = None
    if summary.winner is not None:
        avatar = await _resolve(avatar_lookup, summary.winner.twitch_avatar_url)
        winner = {
            "name": summary.winner.twitch_display_name or summary.winner.twitch_username,
            "avatar_b64": _b64(avatar),
        }

    logo = await _resolve(logo_lookup, summary.logo_url) if summary.logo_url else b""
    if logo and _image_subtype(logo) is None:
        # A site-relative URL that no longer resolves hands back the SPA shell
        # with a 200; drawing it would put an unreadable smear on the card.
        logger.warning("partner logo at %s is not an image, leaving it out", summary.logo_url)
        logo = b""
    return {
        "accent_color": summary.accent_color,
        "status_label": summary.status_label,
        "partner_name": summary.partner_name,
        "event_name": summary.event_name,
        "lockup_font_size": summary.lockup_font_size,
        "logo_b64": _b64(logo) if logo else None,
        "headline_label": summary.headline_label,
        "headline": summary.headline,
        "headline_font_size": summary.headline_font_size,
        "caption": summary.caption,
        "caption_font_size": summary.caption_font_size,
        "stage_label": summary.stage_label,
        "stage_date": summary.stage_date,
        "entrants": entrants,
        "overflow_count": summary.overflow_count,
        "field": field,
        "field_overflow_count": summary.field_overflow_count,
        "field_size": summary.field_size,
        "field_gap": summary.field_gap,
        "caption_gap": _CAPTION_GAP,
        "brackets": brackets,
        "bracket_avatar_size": size,
        "winner": winner,
        "winner_font_size": summary.winner_font_size,
        "player_count_label": summary.player_count_label,
        "window_label": summary.window_label,
    }


def event_og_description(summary: EventOgSummary) -> str:
    """The og:description twin of the card: the same phase state, in one line."""
    if summary.kind == "event_upcoming":
        parts = [f"{summary.headline_label} {summary.headline}"]
    elif summary.kind == "event_stage":
        # A quarter or semi scheduled with its players has no date until a
        # race is attached: the label alone, rather than "... on None".
        parts = (
            [f"{summary.stage_label} on {summary.stage_date}"]
            if summary.stage_date is not None
            else [f"{summary.stage_label}"]
        )
    elif summary.winner is not None:
        name = summary.winner.twitch_display_name or summary.winner.twitch_username
        parts = [f"Won by {name}"]
    else:
        parts = [summary.caption or summary.status_label]
    if summary.player_count_label:
        parts.append(summary.player_count_label)
    return ", ".join(parts)


async def render_event_og(
    event: Event,
    *,
    now: dt.datetime,
    finished_before: dict[UUID, int],
    cache_dir: Path,
    avatar_lookup: AvatarLookup,
    logo_lookup: AvatarLookup,
) -> bytes:
    """Render (or serve from disk) the OG image of an event at ``now``."""
    cache_dir.mkdir(parents=True, exist_ok=True)
    summary = summarize_event(event, now=now, finished_before=finished_before)
    cached = cache_dir / f"event-{event.slug}-v{_TEMPLATE_VERSION}-{summary.cache_key}.png"
    if cached.exists():
        return cached.read_bytes()
    ctx = await build_event_context(summary, avatar_lookup=avatar_lookup, logo_lookup=logo_lookup)
    svg = render_svg(summary.kind, ctx)
    png = await asyncio.to_thread(rasterize_svg, svg)
    cached.write_bytes(png)
    return png


# --- speedrun.fog -------------------------------------------------------------

# The site's brass, as the Daily Seed card.
SPEEDRUN_ACCENT_COLOR = DAILY_ACCENT_COLOR
SPEEDRUN_SUB_LABEL: dict[SpeedrunSub, str] = {"set": "Set Seed", "random": "Random Seed"}
# Verdigris, the open-race accent: the seed is open to another run.
_REPLAYABLE_COLOR = ACCENT_COLOR[RaceStatus.SETUP]
_MUTED_COLOR = "#96a0ad"

# The record holder's name and the time share one line: the name starts after
# the 80px avatar (x=160), the time ends at the content's right edge (x=1140).
_RECORD_LINE_WIDTH = 1140 - 160 - 30
_RECORD_NAME_SIZE = 48
_RECORD_NAME_FLOOR = 28
_RECORD_TIME_SIZE = 120
_CATEGORY_SIZE = 84
_CATEGORY_FLOOR = 48
# Barlow Condensed averages 0.42 of its size per glyph in caps, a little more
# in mixed case (names, times).
_BARLOW_CAPS_RATIO = 0.42
_BARLOW_MIXED_RATIO = 0.45


@dataclass(frozen=True)
class SpeedrunBoardCard:
    """What a board's card shows: one category in Set or Random Seed, Deathless
    or not, its record (None on an empty board) and how many players rank."""

    category_name: str
    sub: SpeedrunSub
    deathless: bool
    record: CountedRun | None
    players: int


@dataclass(frozen=True)
class SpeedrunSeedCard:
    """What a seed page's card shows: the seed, its category, its best counted
    run (None while a blind run is in progress, or without any), its run and
    player counts (unranked runs included, as on the page) and whether it can
    still be replayed."""

    seed_number: str
    category_name: str
    record: CountedRun | None
    runs: int
    players: int
    replayable: bool


def format_speedrun_time(ms: int) -> str:
    """speedrun.com style, as the boards show it: ``21m 43s``, ``1h 02m 30s``."""
    total = ms // 1000
    hours, minutes, seconds = total // 3600, total // 60 % 60, total % 60
    if hours:
        return f"{hours}h {minutes:02d}m {seconds:02d}s"
    return f"{minutes}m {seconds:02d}s"


def _run_day(moment: dt.datetime) -> str:
    """The UTC day a run finished: "5 November 2026". A naive finish (SQLite)
    is UTC, like the TIMESTAMPTZ column it mirrors."""
    aware = as_aware_utc(moment)
    assert aware is not None
    return f"{_event_day(aware)} {aware.year}"


def _count_label(count: int, noun: str) -> str:
    return f"{count} {noun}" if count == 1 else f"{count} {noun}s"


def _record_name(run: CountedRun) -> str:
    return run.user.twitch_display_name or run.user.twitch_username


def _record_kind(run: CountedRun) -> str:
    return "Blind" if run.blind else "Replay"


def _record_summary(run: CountedRun) -> str:
    """ "23m 43s by Abisxoxo (Replay, 5 November 2026)"."""
    return (
        f"{format_speedrun_time(run.igt_ms)} by {_record_name(run)} "
        f"({_record_kind(run)}, {_run_day(run.finished_at)})"
    )


async def _record_context(run: CountedRun, avatar_lookup: AvatarLookup) -> dict[str, Any]:
    name = _record_name(run)
    time = format_speedrun_time(run.igt_ms)
    time_width = len(time) * _BARLOW_MIXED_RATIO * _RECORD_TIME_SIZE
    return {
        "name": name,
        "name_size": _fitted_size(
            _display_chars(name),
            size=_RECORD_NAME_SIZE,
            floor=_RECORD_NAME_FLOOR,
            ratio=_BARLOW_MIXED_RATIO,
            spacing=0,
            available=_RECORD_LINE_WIDTH - time_width,
        ),
        "avatar_b64": _b64(await _resolve(avatar_lookup, run.user.twitch_avatar_url)),
        "kind": _record_kind(run),
        "day": _run_day(run.finished_at),
        "time": time,
    }


def speedrun_board_sub_label(card: SpeedrunBoardCard) -> str:
    """The board's sub and filter as the page names them: "Set Seed", "Random
    Seed (Deathless)"."""
    label = SPEEDRUN_SUB_LABEL[card.sub]
    return f"{label} (Deathless)" if card.deathless else label


def _seed_counts_label(card: SpeedrunSeedCard) -> str:
    return f"{_count_label(card.runs, 'run')}, {_count_label(card.players, 'player')}"


def _seed_status_label(card: SpeedrunSeedCard) -> str:
    return "Replayable" if card.replayable else "Not replayable"


def _seed_empty_label(card: SpeedrunSeedCard) -> str:
    """What stands in for a missing record: the page lists unranked runs (a
    seen seed, a reset race) even when none of them counts."""
    return "No ranked run yet" if card.runs else "No finished run yet"


def speedrun_board_description(card: SpeedrunBoardCard) -> str:
    """The meta description of a board: its record and player count."""
    if card.record is None:
        return "No run yet"
    return f"World record {_record_summary(card.record)}, {_count_label(card.players, 'player')}"


def speedrun_seed_description(card: SpeedrunSeedCard) -> str:
    """The meta description of a seed page: its record, counts and status."""
    record = f"Record {_record_summary(card.record)}" if card.record else _seed_empty_label(card)
    return f"{record}, {_seed_counts_label(card)}, {_seed_status_label(card)}"


async def build_speedrun_board_context(
    card: SpeedrunBoardCard, *, avatar_lookup: AvatarLookup
) -> dict[str, Any]:
    return {
        "accent_color": SPEEDRUN_ACCENT_COLOR,
        "status_label": "Speedrun",
        "sub_label": speedrun_board_sub_label(card).upper(),
        "category": card.category_name,
        "category_size": _fitted_size(
            _display_chars(card.category_name),
            size=_CATEGORY_SIZE,
            floor=_CATEGORY_FLOOR,
            ratio=_BARLOW_CAPS_RATIO,
            spacing=2.5,
            available=_CONTENT_WIDTH,
        ),
        "record": (
            await _record_context(card.record, avatar_lookup) if card.record is not None else None
        ),
        "players_label": _count_label(card.players, "player"),
        "seed_number": card.record.seed_number if card.record is not None else None,
    }


async def build_speedrun_seed_context(
    card: SpeedrunSeedCard, *, avatar_lookup: AvatarLookup
) -> dict[str, Any]:
    return {
        "accent_color": SPEEDRUN_ACCENT_COLOR,
        "status_label": "Speedrun",
        "category": card.category_name,
        "seed_number": card.seed_number,
        "record": (
            await _record_context(card.record, avatar_lookup) if card.record is not None else None
        ),
        "empty_label": _seed_empty_label(card),
        "counts_label": _seed_counts_label(card),
        "status": _seed_status_label(card),
        "status_color": _REPLAYABLE_COLOR if card.replayable else _MUTED_COLOR,
    }


def _record_snapshot(run: CountedRun | None) -> str:
    """Everything a card draws of its record, so a new record, a renamed
    holder or a new avatar renders afresh."""
    if run is None:
        return "none"
    return "|".join(
        (
            str(run.run_id),
            _record_name(run),
            run.user.twitch_avatar_url or "",
            str(run.igt_ms),
            run.finished_at.isoformat(),
            str(run.blind),
            run.seed_number,
        )
    )


def _speedrun_cache_key(*parts: object) -> str:
    snapshot = "|".join(str(part) for part in parts)
    return hashlib.sha256(snapshot.encode("utf-8")).hexdigest()[:12]


async def render_speedrun_board_og(
    card: SpeedrunBoardCard, *, cache_dir: Path, avatar_lookup: AvatarLookup
) -> bytes:
    """Rasterized board card, cached on disk per what it shows."""
    cache_dir.mkdir(parents=True, exist_ok=True)
    key = _speedrun_cache_key(
        card.category_name, card.sub, card.deathless, card.players, _record_snapshot(card.record)
    )
    cached = cache_dir / f"speedrun-board-v{_TEMPLATE_VERSION}-{key}.png"
    if cached.exists():
        return cached.read_bytes()
    ctx = await build_speedrun_board_context(card, avatar_lookup=avatar_lookup)
    svg = render_svg("speedrun_board", ctx)
    png = await asyncio.to_thread(rasterize_svg, svg)
    cached.write_bytes(png)
    return png


async def render_speedrun_seed_og(
    card: SpeedrunSeedCard, *, cache_dir: Path, avatar_lookup: AvatarLookup
) -> bytes:
    """Rasterized seed card, cached on disk per seed and what it shows."""
    cache_dir.mkdir(parents=True, exist_ok=True)
    key = _speedrun_cache_key(
        card.category_name, card.runs, card.players, card.replayable, _record_snapshot(card.record)
    )
    cached = cache_dir / f"speedrun-seed-v{_TEMPLATE_VERSION}-{card.seed_number}-{key}.png"
    if cached.exists():
        return cached.read_bytes()
    ctx = await build_speedrun_seed_context(card, avatar_lookup=avatar_lookup)
    svg = render_svg("speedrun_seed", ctx)
    png = await asyncio.to_thread(rasterize_svg, svg)
    cached.write_bytes(png)
    return png
