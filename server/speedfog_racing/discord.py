"""Discord webhook notifications and bot API for race events."""

from __future__ import annotations

import asyncio
import logging
import re
import time
import uuid
from datetime import date, datetime, timedelta
from typing import TYPE_CHECKING

import httpx

from speedfog_racing.config import settings
from speedfog_racing.models import RunMode
from speedfog_racing.services.debug_flags import debug_flag_label
from speedfog_racing.services.pool_service import format_pool_display_name
from speedfog_racing.services.twitch_live import twitch_live_service

if TYPE_CHECKING:
    from collections.abc import Sequence

    from speedfog_racing.models import Participant, Pool, Race, RelayTeam, User
    from speedfog_racing.services.speedrun_records import RecordChange

logger = logging.getLogger(__name__)

DISCORD_API_BASE = "https://discord.com/api/v10"


async def _discord_api_request(
    method: str,
    path: str,
    *,
    json: dict[str, object] | None = None,
) -> dict[str, object] | None:
    """Make an authenticated Discord API request. Returns response JSON or None on failure."""
    bot_token = settings.discord_bot_token
    if not bot_token:
        return None
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            response = await client.request(
                method,
                f"{DISCORD_API_BASE}{path}",
                json=json,
                headers={"Authorization": f"Bot {bot_token}"},
            )
            if response.status_code == 429:
                logger.warning("Discord API rate limited: %s", response.headers.get("Retry-After"))
                return None
            if response.status_code == 204:
                return {}
            if response.status_code >= 400:
                logger.warning("Discord API error %d: %s", response.status_code, response.text)
                return None
            return response.json()  # type: ignore[no-any-return]
    except Exception as e:
        logger.warning("Discord API request error: %s", e)
        return None


# ---------------------------------------------------------------------------
# Scheduled events
# ---------------------------------------------------------------------------

EVENT_DURATION = timedelta(hours=3)


async def create_scheduled_event(
    *,
    race_name: str,
    race_id: str,
    scheduled_at: datetime,
) -> str | None:
    """Create a Discord scheduled event for a race. Returns event ID or None."""
    guild_id = settings.discord_guild_id
    if not guild_id:
        return None
    result = await _discord_api_request(
        "POST",
        f"/guilds/{guild_id}/scheduled-events",
        json={
            "name": race_name,
            "entity_type": 3,  # EXTERNAL
            "scheduled_start_time": scheduled_at.isoformat(),
            "scheduled_end_time": (scheduled_at + EVENT_DURATION).isoformat(),
            "entity_metadata": {"location": _race_url(race_id)},
            "privacy_level": 2,  # GUILD_ONLY (required)
        },
    )
    return result["id"] if result and "id" in result else None  # type: ignore[return-value]


async def update_scheduled_event(
    event_id: str,
    *,
    scheduled_at: datetime | None = None,
    name: str | None = None,
) -> None:
    """Update the scheduled time and/or the name of an existing Discord event.

    Only the given fields are sent; with neither, no request is made.
    """
    guild_id = settings.discord_guild_id
    if not guild_id:
        return
    payload: dict[str, object] = {}
    if scheduled_at is not None:
        payload["scheduled_start_time"] = scheduled_at.isoformat()
        payload["scheduled_end_time"] = (scheduled_at + EVENT_DURATION).isoformat()
    if name is not None:
        payload["name"] = name
    if not payload:
        return
    await _discord_api_request(
        "PATCH",
        f"/guilds/{guild_id}/scheduled-events/{event_id}",
        json=payload,
    )


async def delete_scheduled_event(event_id: str) -> None:
    """Delete a Discord scheduled event."""
    guild_id = settings.discord_guild_id
    if not guild_id:
        return
    await _discord_api_request(
        "DELETE",
        f"/guilds/{guild_id}/scheduled-events/{event_id}",
    )


async def set_event_status(event_id: str, status: int) -> None:
    """Update a Discord scheduled event status (2=ACTIVE, 3=COMPLETED)."""
    guild_id = settings.discord_guild_id
    if not guild_id:
        return
    await _discord_api_request(
        "PATCH",
        f"/guilds/{guild_id}/scheduled-events/{event_id}",
        json={"status": status},
    )


# ---------------------------------------------------------------------------
# Role management
# ---------------------------------------------------------------------------


async def assign_runner_role(user_id: str) -> bool:
    """Assign the Runner role to a Discord user."""
    guild_id = settings.discord_guild_id
    role_id = settings.discord_runner_role_id
    if not guild_id or not role_id:
        return False
    result = await _discord_api_request(
        "PUT",
        f"/guilds/{guild_id}/members/{user_id}/roles/{role_id}",
    )
    return result is not None


async def remove_runner_role(user_id: str) -> bool:
    """Remove the Runner role from a Discord user."""
    guild_id = settings.discord_guild_id
    role_id = settings.discord_runner_role_id
    if not guild_id or not role_id:
        return False
    result = await _discord_api_request(
        "DELETE",
        f"/guilds/{guild_id}/members/{user_id}/roles/{role_id}",
    )
    return result is not None


# ---------------------------------------------------------------------------
# Channel messages
# ---------------------------------------------------------------------------


async def post_runner_message() -> bool:
    """Post the Runner role toggle button message to the configured channel."""
    channel_id = settings.discord_channel_id
    if not channel_id:
        return False
    result = await _discord_api_request(
        "POST",
        f"/channels/{channel_id}/messages",
        json={
            "content": "## Runner Role\nClick below to get notified when races are organized",
            "components": [
                {
                    "type": 1,  # ACTION_ROW
                    "components": [
                        {
                            "type": 2,  # BUTTON
                            "style": 3,  # SUCCESS (green)
                            "label": "Become a Runner",
                            "custom_id": "become_runner",
                        },
                        {
                            "type": 2,  # BUTTON
                            "style": 4,  # DANGER (red)
                            "label": "Remove Runner",
                            "custom_id": "remove_runner",
                        },
                    ],
                }
            ],
        },
    )
    return result is not None


# ---------------------------------------------------------------------------
# Webhook helpers
# ---------------------------------------------------------------------------


async def _send_webhook(
    embed: dict[str, object],
    *,
    content: str | None = None,
    allowed_mentions: dict[str, object] | None = None,
    speedrun: bool = False,
    record: bool = False,
) -> None:
    """Send an embed to the Discord webhook. No-op if webhook URL is not configured.

    ``speedrun`` posts to the speedrun webhook instead, when one is configured.
    ``record`` posts to the records webhook, when one is configured, else as
    ``speedrun``.
    """
    webhook_url = settings.discord_webhook_url
    if (speedrun or record) and settings.discord_speedrun_webhook_url:
        webhook_url = settings.discord_speedrun_webhook_url
    if record and settings.discord_records_webhook_url:
        webhook_url = settings.discord_records_webhook_url
    if not webhook_url:
        return

    payload: dict[str, object] = {"embeds": [embed]}
    if content:
        payload["content"] = content
    if allowed_mentions:
        payload["allowed_mentions"] = allowed_mentions
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            response = await client.post(webhook_url, json=payload)
            if response.status_code == 429:
                retry_after = response.headers.get("Retry-After", "unknown")
                logger.warning(
                    "Discord webhook rate limited, retry after %s seconds",
                    retry_after,
                )
            elif response.status_code >= 400:
                logger.warning("Discord webhook failed with status %d", response.status_code)
    except Exception as e:
        logger.warning("Discord webhook error: %s", e)


_DISCORD_MD_RE = re.compile(r"([*_~|>`\[\]()])")


def _escape_discord_md(text: str) -> str:
    """Escape Discord markdown special characters in user-provided text."""
    return _DISCORD_MD_RE.sub(r"\\\1", text)


def _race_label_and_color(pool: Pool | None) -> tuple[str, int]:
    """Return (label, color) based on pool type."""
    pool_name = pool.name if pool else None
    is_training = pool_name.startswith("training_") if pool_name else False
    label = "Solo" if is_training else "Race"
    color = 0x3B82F6 if is_training else 0xF97316  # blue for solo, orange for race
    return label, color


_RACE_MODE_LABELS = {RunMode.SPEEDRUN: "Speedrun race", RunMode.SET_SEED: "Set Seed race"}


def _race_url(race_id: str) -> str:
    base_url = settings.base_url.rstrip("/")
    return f"{base_url}/race/{race_id}"


def _training_url(session_id: str) -> str:
    base_url = settings.base_url.rstrip("/")
    return f"{base_url}/training/{session_id}"


async def notify_race_created(
    *,
    race_name: str,
    race_id: str,
    pool: Pool | None,
    organizer_name: str,
    organizer_avatar_url: str | None,
    scheduled_at: str | None = None,
    mode: RunMode = RunMode.NORMAL,
    seed_number: str | None = None,
) -> None:
    """Send Discord notification when a race is created.

    A speedrun or Set Seed race says so in the title; a Set Seed race also
    shows ``seed_number`` (a drawn seed is never shown). It goes to the
    speedrun channel and never pings the @Runner role.
    """
    label, color = _race_label_and_color(pool)
    label = _RACE_MODE_LABELS.get(mode, label)
    display_pool = format_pool_display_name(pool)

    safe_name = _escape_discord_md(race_name)
    safe_organizer = _escape_discord_md(organizer_name)

    fields: list[dict[str, object]] = [
        {"name": "Mode", "value": display_pool, "inline": True},
        {"name": "Organizer", "value": safe_organizer, "inline": True},
    ]
    if mode == RunMode.SET_SEED and seed_number:
        fields.append({"name": "Seed", "value": seed_number, "inline": True})
    if scheduled_at:
        fields.append({"name": "Scheduled", "value": scheduled_at, "inline": True})

    embed: dict[str, object] = {
        "title": f"📋 New {label}: {safe_name}",
        "url": _race_url(race_id),
        "color": color,
        "fields": fields,
    }
    if organizer_avatar_url:
        embed["thumbnail"] = {"url": organizer_avatar_url}

    if mode != RunMode.NORMAL:
        await _send_webhook(embed, allowed_mentions={"parse": []}, speedrun=True)
        return

    role_id = settings.discord_runner_role_id
    content = f"<@&{role_id}>" if role_id else None
    allowed_mentions: dict[str, object] | None = {"roles": [role_id]} if role_id else None
    await _send_webhook(embed, content=content, allowed_mentions=allowed_mentions)


async def notify_race_started(
    *,
    race_name: str,
    race_id: str,
    pool: Pool | None,
    participant_count: int,
    organizer_name: str,
    organizer_avatar_url: str | None,
    registration_closes_at: datetime | None = None,
) -> None:
    """Send Discord notification when a race is started."""
    label, color = _race_label_and_color(pool)
    display_pool = format_pool_display_name(pool)
    safe_name = _escape_discord_md(race_name)
    safe_organizer = _escape_discord_md(organizer_name)

    fields: list[dict[str, object]] = [
        {"name": "Mode", "value": display_pool, "inline": True},
        {"name": "Participants", "value": str(participant_count), "inline": True},
        {"name": "Organizer", "value": safe_organizer, "inline": True},
    ]
    if registration_closes_at is not None:
        ts = int(registration_closes_at.timestamp())
        fields.append(
            {
                "name": "Late registration",
                "value": f"Open until <t:{ts}:t> (<t:{ts}:R>)",
                "inline": False,
            }
        )

    embed: dict[str, object] = {
        "title": f"🏁 {label} Started: {safe_name}",
        "url": _race_url(race_id),
        "color": color,
        "fields": fields,
    }
    if organizer_avatar_url:
        embed["thumbnail"] = {"url": organizer_avatar_url}

    await _send_webhook(embed)


def _format_igt(igt_ms: int) -> str:
    """Format IGT milliseconds as H:MM:SS."""
    total_seconds = igt_ms // 1000
    hours = total_seconds // 3600
    minutes = (total_seconds % 3600) // 60
    seconds = total_seconds % 60
    if hours:
        return f"{hours}:{minutes:02d}:{seconds:02d}"
    return f"{minutes}:{seconds:02d}"


def build_podium(
    participants: Sequence[Participant], teams: Sequence[RelayTeam] = ()
) -> list[dict[str, str]]:
    """Build podium data (top 3 finishers by IGT).

    A relay race has one entry per finished team, named after the team and
    carrying the team's IGT; the member rows are not read.
    """
    from speedfog_racing.models import ParticipantStatus

    if teams:
        finished_teams = sorted(
            (t for t in teams if t.status == ParticipantStatus.FINISHED), key=lambda t: t.igt_ms
        )
        return [{"name": t.name, "igt": _format_igt(t.igt_ms)} for t in finished_teams[:3]]
    finished = [p for p in participants if p.status == ParticipantStatus.FINISHED]
    finished.sort(key=lambda p: p.igt_ms)
    return [
        {
            "name": p.user.twitch_display_name or p.user.twitch_username,
            "igt": _format_igt(p.igt_ms),
        }
        for p in finished[:3]
    ]


async def notify_race_finished(
    *,
    race_name: str,
    race_id: str,
    pool: Pool | None,
    participant_count: int,
    podium: list[dict[str, str]],
) -> None:
    """Send Discord notification when a race finishes.

    podium is a list of {"name": ..., "igt": ...} dicts for top finishers.
    """
    label, _ = _race_label_and_color(pool)
    safe_name = _escape_discord_md(race_name)

    podium_lines = []
    medals = ["🥇", "🥈", "🥉"]
    for i, entry in enumerate(podium[:3]):
        medal = medals[i] if i < len(medals) else f"{i + 1}."
        safe_player = _escape_discord_md(entry["name"])
        podium_lines.append(f"{medal} **{safe_player}** - {entry['igt']}")
    podium_text = "\n".join(podium_lines) if podium_lines else "No finishers"

    embed: dict[str, object] = {
        "title": f"🏆 {label} Finished: {safe_name}",
        "url": _race_url(race_id),
        "color": 0x22C55E,  # green for finished
        "fields": [
            {"name": "Podium", "value": podium_text, "inline": False},
            {"name": "Participants", "value": str(participant_count), "inline": True},
        ],
    }

    await _send_webhook(embed)


async def notify_daily_seed_created(race: Race, previous_race: Race | None) -> None:
    """Announce the new Daily Seed and (optionally) yesterday's podium.

    The link points at the dedicated daily landing page, not the regular
    race route, so the message ages gracefully once the day rolls over.
    """
    from speedfog_racing.models import ParticipantStatus  # avoid circular import at module load
    from speedfog_racing.services.daily_streak_service import qualifies_for_streak

    pool = race.seed.pool if race.seed else None
    pool_display = format_pool_display_name(pool)
    base_url = settings.base_url.rstrip("/")
    daily_url = f"{base_url}/daily"

    title_date = race.daily_date.strftime("%B %-d") if race.daily_date is not None else race.name
    title = f"🌅 Daily Seed - {title_date}"

    closes_at = race.started_at + timedelta(hours=24) if race.started_at else None
    closes_text = f"<t:{int(closes_at.timestamp())}:R>" if closes_at else "in 24 hours"

    description_lines = [
        f"Today's mode: **{_escape_discord_md(pool_display)}**",
        f"Closes {closes_text}.",
        f"[Play now]({daily_url})",
    ]

    if race.deathless:
        description_lines.insert(1, "💀 **Deathless**: dying once eliminates you.")

    if previous_race is not None:
        finishers = sorted(
            [p for p in previous_race.participants if p.status == ParticipantStatus.FINISHED],
            key=lambda p: p.igt_ms,
        )
        if finishers:
            podium_lines = []
            medals = ["🥇", "🥈", "🥉"]
            for i, p in enumerate(finishers[:3]):
                medal = medals[i] if i < len(medals) else f"{i + 1}."
                safe_player = _escape_discord_md(
                    p.user.twitch_display_name or p.user.twitch_username
                )
                podium_lines.append(f"{medal} **{safe_player}** - {_format_igt(p.igt_ms)}")
            qualified_count = sum(
                1 for p in previous_race.participants if qualifies_for_streak(p.zone_history)
            )
            description_lines.append("")
            description_lines.append("**Yesterday's podium**")
            description_lines.extend(podium_lines)
            description_lines.append(f"_{qualified_count} players._")

    embed: dict[str, object] = {
        "title": title,
        "url": daily_url,
        "color": 0x22C55E,
        "description": "\n".join(description_lines),
    }
    await _send_webhook(embed, allowed_mentions={"parse": []})


async def notify_speedrun_record(change: RecordChange) -> None:
    """Announce a new Set Seed or Random Seed record on the records webhook."""
    run = change.run
    sub_label = "Set Seed" if change.sub == "set" else "Random Seed"
    runner = _escape_discord_md(run.user.twitch_display_name or run.user.twitch_username)
    if change.previous is None:
        previous = "First record"
    else:
        holder = change.previous.user
        previous_name = _escape_discord_md(holder.twitch_display_name or holder.twitch_username)
        previous = f"{_format_igt(change.previous.igt_ms)} by {previous_name}"
    base_url = settings.base_url.rstrip("/")
    embed: dict[str, object] = {
        "title": f"New {_escape_discord_md(change.category_name)} - {sub_label} World Record",
        "url": f"{base_url}/speedrun/seed/{run.seed_number}?run={run.run_id}",
        "color": 0xF5C542,
        "fields": [
            {"name": "Time", "value": _format_igt(run.igt_ms), "inline": True},
            {"name": "Runner", "value": runner, "inline": True},
            {"name": "Seed", "value": run.seed_number[:6], "inline": True},
            {"name": "Previous", "value": previous, "inline": True},
            {"name": "Run", "value": "Blind" if run.blind else "Replay", "inline": True},
        ],
    }
    await _send_webhook(embed, allowed_mentions={"parse": []}, record=True)


def fire_race_finished_notifications(race: Race, *, forced: bool = False) -> None:
    """Fire-and-forget Discord notifications for a finished race.

    Creates background tasks for the webhook notification (public normal
    races, not a Daily Seed), the speedrun record check (races that can count)
    and the scheduled event status update (if a Discord event exists).

    The `forced` flag is plumbed through so future logic (daily seed Discord
    copy, etc.) can differentiate between auto-finish and hard-close paths;
    current implementation ignores it.
    """
    del forced  # currently unused, reserved for future copy differentiation
    # Daily Seeds already announced themselves at creation (notify_daily_seed_created
    # carries yesterday's podium). Posting the regular finished-race embed again at
    # T+24h would double the channel traffic, so we suppress it here. Speedrun and
    # Set Seed races are announced at creation only; their records post on their own.
    if race.is_public and race.daily_date is None and race.mode == RunMode.NORMAL:
        task = asyncio.create_task(
            notify_race_finished(
                race_name=race.name,
                race_id=str(race.id),
                pool=race.seed.pool if race.seed else None,
                participant_count=len(race.participants),
                podium=build_podium(race.participants, race.relay_teams),
            )
        )
        task.add_done_callback(lambda t: t.exception() if not t.cancelled() else None)

    # Local import: speedrun_records imports this module.
    from speedfog_racing.services.speedrun_records import schedule_speedrun_record_check
    from speedfog_racing.services.speedrun_service import race_counts_on_boards

    # A race whose runs can never count would only load every counted run for nothing.
    if race_counts_on_boards(race):
        schedule_speedrun_record_check(race_id=race.id)

    if race.discord_event_id:
        ev_task = asyncio.create_task(set_event_status(race.discord_event_id, 3))
        ev_task.add_done_callback(lambda t: t.exception() if not t.cancelled() else None)


# ---------------------------------------------------------------------------
# Training live notifications
# ---------------------------------------------------------------------------

TRAINING_NOTIF_COOLDOWN_SECONDS = 1800  # 30 minutes

# {user_id: monotonic timestamp of last notification}
_training_notif_cooldowns: dict[uuid.UUID, float] = {}


async def _send_training_webhook(embed: dict[str, object]) -> None:
    """Send an embed to the training Discord webhook. No-op if not configured."""
    webhook_url = settings.discord_training_webhook_url
    if not webhook_url:
        return

    payload: dict[str, object] = {"embeds": [embed]}
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            response = await client.post(webhook_url, json=payload)
            if response.status_code == 429:
                retry_after = response.headers.get("Retry-After", "unknown")
                logger.warning(
                    "Discord training webhook rate limited, retry after %s seconds",
                    retry_after,
                )
            elif response.status_code >= 400:
                logger.warning(
                    "Discord training webhook failed with status %d", response.status_code
                )
    except Exception as e:
        logger.warning("Discord training webhook error: %s", e)


def _check_training_cooldown(user_id: uuid.UUID) -> bool:
    """Check if a training notification can be sent for this user.

    Returns True if allowed (no active cooldown). Prunes expired entries.
    """
    now = time.monotonic()
    # Prune expired entries
    expired = [
        uid
        for uid, ts in _training_notif_cooldowns.items()
        if now - ts >= TRAINING_NOTIF_COOLDOWN_SECONDS
    ]
    for uid in expired:
        del _training_notif_cooldowns[uid]

    last = _training_notif_cooldowns.get(user_id)
    if last is not None and now - last < TRAINING_NOTIF_COOLDOWN_SECONDS:
        logger.debug("Training notification cooldown active for user %d", user_id)
        return False
    return True


async def send_training_live_notification(
    *,
    session_id: str,
    user: User,
    pool: Pool | None,
) -> None:
    """Send Discord notification for a live training session.

    Checks webhook config, cooldown, and Twitch live status before sending.
    Designed to be called via fire-and-forget asyncio.create_task().
    """
    if not settings.discord_training_webhook_url:
        return

    if not _check_training_cooldown(user.id):
        return

    # Direct Twitch API check (not from polling cache which only covers races)
    live_usernames = await twitch_live_service.check_live_status([user.twitch_username])
    if user.twitch_username.lower() not in live_usernames:
        return

    display_name = _escape_discord_md(user.twitch_display_name or user.twitch_username)
    display_pool = format_pool_display_name(pool)
    stream_url = f"https://twitch.tv/{user.twitch_username}"

    embed: dict[str, object] = {
        "title": f"🎮 {display_name} is streaming a solo SpeedFog run",
        "url": f"[twitch.tv/{user.twitch_username}]({stream_url})",
        "color": 0x3B82F6,  # blue (training/solo)
        "fields": [
            {"name": "Mode", "value": display_pool, "inline": True},
        ],
    }
    if user.twitch_avatar_url:
        embed["thumbnail"] = {"url": user.twitch_avatar_url}

    await _send_training_webhook(embed)

    # Record cooldown on success
    _training_notif_cooldowns[user.id] = time.monotonic()


# ---------------------------------------------------------------------------
# Admin alerts (private channel)
# ---------------------------------------------------------------------------


async def _send_admin_webhook(embed: dict[str, object]) -> None:
    """Send an embed to the private admin Discord webhook. No-op if not configured."""
    webhook_url = settings.discord_admin_webhook_url
    if not webhook_url:
        return

    payload: dict[str, object] = {"embeds": [embed]}
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            response = await client.post(webhook_url, json=payload)
            if response.status_code == 429:
                retry_after = response.headers.get("Retry-After", "unknown")
                logger.warning(
                    "Discord admin webhook rate limited, retry after %s seconds",
                    retry_after,
                )
            elif response.status_code >= 400:
                logger.warning("Discord admin webhook failed with status %d", response.status_code)
    except Exception as e:
        logger.warning("Discord admin webhook error: %s", e)


def _debug_flags_target(race_id: str | None, session_id: str | None) -> tuple[str, str]:
    """Alert link and field name: a race page, or a ranked solo session's."""
    if session_id is not None:
        return _training_url(session_id), "Run"
    if race_id is None:
        raise ValueError("a debug flags alert needs a race_id or a session_id")
    return _race_url(race_id), "Race"


async def notify_debug_flags_detected(
    *,
    race_name: str,
    race_id: str | None,
    player_name: str,
    flags: list[str],
    igt_ms: int,
    zone_name: str,
    session_id: str | None = None,
) -> None:
    """Alert the admin channel that a runner's mod saw game debug flags.

    ``race_name`` names the race, or the ranked solo run when ``session_id``
    is given (the embed then links ``/training/<session_id>``).
    """
    url, name_field = _debug_flags_target(race_id, session_id)
    embed: dict[str, object] = {
        "title": f"🚩 Cheat tool detected: {_escape_discord_md(player_name)}",
        "url": url,
        "color": 0xDC6A51,
        "fields": [
            {"name": name_field, "value": _escape_discord_md(race_name), "inline": True},
            {"name": "IGT", "value": _format_igt(igt_ms), "inline": True},
            {"name": "Zone", "value": _escape_discord_md(zone_name), "inline": True},
            {
                "name": "Flags",
                "value": ", ".join(debug_flag_label(f) for f in flags),
                "inline": False,
            },
        ],
    }
    await _send_admin_webhook(embed)


def fire_debug_flags_notification(
    *,
    race_name: str,
    race_id: str | None,
    player_name: str,
    flags: list[str],
    igt_ms: int,
    zone_name: str,
    session_id: str | None = None,
) -> None:
    """Fire-and-forget wrapper around ``notify_debug_flags_detected``."""
    task = asyncio.create_task(
        notify_debug_flags_detected(
            race_name=race_name,
            race_id=race_id,
            player_name=player_name,
            flags=flags,
            igt_ms=igt_ms,
            zone_name=zone_name,
            session_id=session_id,
        )
    )
    task.add_done_callback(lambda t: t.exception() if not t.cancelled() else None)


async def notify_finish_dropped(
    *,
    run_name: str,
    session_id: str,
    player_name: str,
    seed_number: str,
    igt_ms: int,
    reason: str,
) -> None:
    """Alert the admin channel that a ranked solo run's finish was rejected.

    The run stays unfinished; the embed gives the admins what they need to
    look into it (the run's page, its seed, the reported IGT, the reason).
    """
    embed: dict[str, object] = {
        "title": f"Ranked finish rejected: {_escape_discord_md(player_name)}",
        "url": _training_url(session_id),
        "color": 0x8A8F98,
        "fields": [
            {"name": "Run", "value": _escape_discord_md(run_name), "inline": True},
            {"name": "Seed", "value": seed_number, "inline": True},
            {"name": "IGT", "value": _format_igt(igt_ms), "inline": True},
            {"name": "Reason", "value": reason, "inline": False},
        ],
    }
    await _send_admin_webhook(embed)


def fire_finish_dropped_notification(
    *,
    run_name: str,
    session_id: str,
    player_name: str,
    seed_number: str,
    igt_ms: int,
    reason: str,
) -> None:
    """Fire-and-forget wrapper around ``notify_finish_dropped``."""
    task = asyncio.create_task(
        notify_finish_dropped(
            run_name=run_name,
            session_id=session_id,
            player_name=player_name,
            seed_number=seed_number,
            igt_ms=igt_ms,
            reason=reason,
        )
    )
    task.add_done_callback(lambda t: t.exception() if not t.cancelled() else None)


async def notify_daily_seed_unavailable(pool_label: str, day: date) -> None:
    """Alert the admin channel that the day's Daily Seed has no seed to draw."""
    embed: dict[str, object] = {
        "title": "Daily Seed not created: no fresh seed left",
        "color": 0xDC6A51,
        "fields": [
            {"name": "Pool", "value": _escape_discord_md(pool_label), "inline": True},
            {"name": "Day", "value": day.isoformat(), "inline": True},
            {
                "name": "Next",
                "value": "Add seeds to the pool: the daily loop tries again every minute.",
                "inline": False,
            },
        ],
    }
    await _send_admin_webhook(embed)


async def notify_daily_pools_low(pools: Sequence[tuple[str, int, int]]) -> None:
    """Alert the admin channel that Daily Seed pools are down to their speedrun floor.

    ``pools`` holds one ``(display name, AVAILABLE seeds, floor)`` per pool.
    """
    lines = [
        f"**{_escape_discord_md(label)}**: {available} fresh "
        f"seed{'' if available == 1 else 's'} left (floor {floor})"
        for label, available, floor in pools
    ]
    embed: dict[str, object] = {
        "title": "Daily Seed pools running low",
        "description": "\n".join(lines),
        "color": 0xF5C542,
    }
    await _send_admin_webhook(embed)


async def notify_disqualification(
    *,
    race_name: str,
    race_id: str,
    player_name: str,
    reason: str | None,
    by_name: str,
    cancelled: bool,
    team_out: str | None = None,
) -> None:
    """Alert the admin channel that the race staff disqualified a runner (or undid it)."""
    title = "Disqualification cancelled" if cancelled else "Disqualified"
    fields: list[dict[str, object]] = [
        {"name": "Race", "value": _escape_discord_md(race_name), "inline": True},
        {"name": "By", "value": _escape_discord_md(by_name), "inline": True},
    ]
    if team_out:
        fields.append({"name": "Team out", "value": _escape_discord_md(team_out), "inline": True})
    if reason:
        fields.append({"name": "Reason", "value": _escape_discord_md(reason), "inline": False})
    embed: dict[str, object] = {
        "title": f"{title}: {_escape_discord_md(player_name)}",
        "url": _race_url(race_id),
        "color": 0x8A8F98 if cancelled else 0xDC6A51,
        "fields": fields,
    }
    await _send_admin_webhook(embed)


def fire_disqualification_notification(
    *,
    race_name: str,
    race_id: str,
    player_name: str,
    reason: str | None,
    by_name: str,
    cancelled: bool,
    team_out: str | None = None,
) -> None:
    """Fire-and-forget wrapper around ``notify_disqualification``."""
    task = asyncio.create_task(
        notify_disqualification(
            race_name=race_name,
            race_id=race_id,
            player_name=player_name,
            reason=reason,
            by_name=by_name,
            cancelled=cancelled,
            team_out=team_out,
        )
    )
    task.add_done_callback(lambda t: t.exception() if not t.cancelled() else None)


async def notify_ban(
    *,
    player_name: str,
    reason: str | None,
    by_name: str,
    lifted: bool,
) -> None:
    """Alert the admin channel that an admin banned an account (or lifted it)."""
    title = "Unbanned" if lifted else "Banned"
    fields: list[dict[str, object]] = [
        {"name": "By", "value": _escape_discord_md(by_name), "inline": True},
    ]
    if reason:
        fields.append({"name": "Reason", "value": _escape_discord_md(reason), "inline": False})
    embed: dict[str, object] = {
        "title": f"{title}: {_escape_discord_md(player_name)}",
        "color": 0x8A8F98 if lifted else 0xDC6A51,
        "fields": fields,
    }
    await _send_admin_webhook(embed)


def fire_ban_notification(
    *,
    player_name: str,
    reason: str | None,
    by_name: str,
    lifted: bool,
) -> None:
    """Fire-and-forget wrapper around ``notify_ban``."""
    task = asyncio.create_task(
        notify_ban(player_name=player_name, reason=reason, by_name=by_name, lifted=lifted)
    )
    task.add_done_callback(lambda t: t.exception() if not t.cancelled() else None)
