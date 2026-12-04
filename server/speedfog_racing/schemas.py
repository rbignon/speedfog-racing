"""Pydantic schemas for API requests and responses."""

import re
from datetime import UTC, date, datetime, time
from typing import Annotated, Any, Literal
from uuid import UUID

from pydantic import (
    AfterValidator,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    field_validator,
    model_validator,
)

from speedfog_racing.models import (
    FeedbackSource,
    ParticipantStatus,
    RaceStatus,
    RunMode,
    TrainingSessionStatus,
)


def as_aware_utc(dt: datetime | None) -> datetime | None:
    """Normalize naive datetimes to UTC.

    Public helper so API handlers can apply the same conversion before
    persisting client-supplied datetimes (otherwise a naive value lands on
    a TIMESTAMPTZ column and Postgres re-interprets it through the session
    timezone, which silently shifts the stored instant).
    """
    if dt is None or dt.tzinfo is not None:
        return dt
    return dt.replace(tzinfo=UTC)


# Internal alias kept for backward-compat with the validator below.
_as_aware = as_aware_utc


def validate_late_join_durations(
    *,
    late_join_window_minutes: int | None,
    race_duration_minutes: int | None,
) -> None:
    """Enforce the late-join / race-duration invariants. Raises ValueError on violation.

    Shared between CreateRaceRequest's validator and PATCH /races so a partial
    update cannot leave the race in a state that the create endpoint would
    have rejected.

    Both durations are counted in minutes from ``started_at``; the absolute
    deadlines are computed on read by :func:`compute_late_join_deadlines`.
    """
    if late_join_window_minutes is not None and late_join_window_minutes <= 0:
        raise ValueError("late_join_window_minutes must be > 0")
    if race_duration_minutes is not None and race_duration_minutes <= 0:
        raise ValueError("race_duration_minutes must be > 0")
    if (
        late_join_window_minutes is not None
        and race_duration_minutes is not None
        and late_join_window_minutes > race_duration_minutes
    ):
        raise ValueError("late_join_window_minutes must be <= race_duration_minutes")


# =============================================================================
# Request Schemas
# =============================================================================


class CreateRaceRequest(BaseModel):
    """Request to create a new race.

    ``mode`` is fixed at creation (``UpdateRaceRequest`` has no such field). A
    ``set_seed`` race names its ``seed`` (full number or prefix) and takes its
    pool from it, ignoring ``pool_name``; the other modes draw from ``pool_name``
    and refuse a ``seed``.
    """

    name: str = Field(min_length=1, max_length=200)
    mode: RunMode = RunMode.NORMAL
    seed: str | None = None
    pool_name: str = "standard"
    config: dict[str, Any] = {}
    organizer_participates: bool = False
    scheduled_at: datetime | None = None
    is_public: bool = False
    open_registration: bool = False
    max_participants: int | None = None
    late_join_window_minutes: int | None = None
    race_duration_minutes: int | None = None
    private_dag: bool = False
    deathless: bool = False
    race_items: bool = False
    # Relay race: teams of this many runners share one run (2 to 6).
    relay_team_size: int | None = Field(default=None, ge=2, le=6)
    custom_rules: str | None = Field(default=None, max_length=1000)

    @model_validator(mode="after")
    def validate_open_registration(self) -> "CreateRaceRequest":
        if self.open_registration:
            if self.max_participants is None or self.max_participants < 2:
                raise ValueError("max_participants must be >= 2 when open_registration is enabled")
        if self.max_participants is not None and self.max_participants > 100:
            raise ValueError("max_participants cannot exceed 100")
        return self

    @model_validator(mode="after")
    def validate_public_requires_schedule(self) -> "CreateRaceRequest":
        # Public races are announced on Discord and listed on the homepage,
        # so an announcement without a scheduled time gives no useful info.
        if self.is_public and self.scheduled_at is None:
            raise ValueError("scheduled_at is required when is_public is true")
        return self

    @model_validator(mode="after")
    def validate_late_join(self) -> "CreateRaceRequest":
        validate_late_join_durations(
            late_join_window_minutes=self.late_join_window_minutes,
            race_duration_minutes=self.race_duration_minutes,
        )
        return self

    @model_validator(mode="after")
    def validate_seed_for_mode(self) -> "CreateRaceRequest":
        if (self.seed is not None) != (self.mode == RunMode.SET_SEED):
            raise ValueError("seed is required for a set_seed race and refused otherwise")
        return self

    @model_validator(mode="after")
    def validate_race_items_mode(self) -> "CreateRaceRequest":
        if self.race_items and self.mode != RunMode.NORMAL:
            raise ValueError("race_items is only available on normal races")
        return self

    @model_validator(mode="after")
    def validate_relay(self) -> "CreateRaceRequest":
        if self.relay_team_size is None:
            return self
        if self.mode != RunMode.NORMAL:
            raise ValueError("relay_team_size is only available on normal races")
        for option, on in (
            ("race_items", self.race_items),
            ("deathless", self.deathless),
            ("late_join_window_minutes", self.late_join_window_minutes is not None),
        ):
            if on:
                raise ValueError(f"{option} is not available on a relay race")
        return self


class UpdateRaceRequest(BaseModel):
    """Request to update race properties. Organizer only.

    name: SETUP only; trimmed, blank or null refused.
    scheduled_at / open_registration / max_participants / private_dag / deathless /
    race_items / relay_runners_create_teams / relay_team_size: SETUP only.
    is_public: editable at any status.
    late_join_window_minutes: SETUP only.
    race_duration_minutes: SETUP, or RUNNING to extend (never shorten).
    custom_rules: SETUP or RUNNING only; blank/whitespace is stored as null.
    """

    name: str | None = Field(default=None, max_length=200)
    scheduled_at: datetime | None = None
    is_public: bool | None = None
    open_registration: bool | None = None
    max_participants: int | None = None
    late_join_window_minutes: int | None = None
    race_duration_minutes: int | None = None
    private_dag: bool | None = None
    deathless: bool | None = None
    race_items: bool | None = None
    # Relay race only: whether runners may start a team of their own when they join.
    relay_runners_create_teams: bool | None = None
    # Relay race only: the team size, never below the largest team.
    relay_team_size: int | None = Field(default=None, ge=2, le=6)
    custom_rules: str | None = Field(default=None, max_length=1000)


class RelayRosterMember(BaseModel):
    """A relay race member's level data, for the cast's Teams scene: what the
    runner has played, not how the run is going."""

    participant_id: UUID
    relay_team_id: UUID
    user: "UserResponse"
    # Races played (``count_played_runs``'s race_count).
    race_count: int
    # Best finished IGT in the race's pool, races and training merged (the
    # profile's pool stats rule); None without a finish there.
    pool_best_ms: int | None
    pool_runs: int
    # The profile's dominant trait, None below the race floor.
    trait: str | None
    trait_description: str | None


class RelayRosterResponse(BaseModel):
    """Every member of a relay race with their level data."""

    pool_name: str | None
    members: list[RelayRosterMember]


class RelayTeamChoice(BaseModel):
    """The team a runner enters on a relay race: an existing one, or a new one."""

    relay_team_id: UUID | None = None
    create_team: bool = False


class AddParticipantRequest(RelayTeamChoice):
    """Request to add a participant to a race.

    On a relay race the team choice places an existing user; an invite carries
    none, the invitee picks when accepting.
    """

    twitch_username: str


def _clean_team_name(value: str | None) -> str | None:
    # Imported here: the services package imports this module.
    from speedfog_racing.services.relay import RELAY_TEAM_NAME_MAX

    if value is None:
        return None
    name = value.strip()
    if not name:
        raise ValueError("A team name cannot be blank")
    if len(name) > RELAY_TEAM_NAME_MAX:
        raise ValueError(f"A team name is at most {RELAY_TEAM_NAME_MAX} characters")
    return name


class CreateRelayTeamRequest(BaseModel):
    """Body of ``POST /races/{id}/relay-teams``."""

    name: str | None = None

    _clean_name = field_validator("name")(_clean_team_name)


class UpdateRelayTeamRequest(BaseModel):
    """Body of ``PATCH /races/{id}/relay-teams/{team_id}``."""

    name: str | None = None
    first_runner_id: UUID | None = None

    _clean_name = field_validator("name")(_clean_team_name)


class MoveToRelayTeamRequest(BaseModel):
    """Body of ``POST /races/{id}/participants/{participant_id}/relay-team``."""

    team_id: UUID


class AddCasterRequest(BaseModel):
    """Request to add a caster to a race."""

    twitch_username: str


class RerollSeedRequest(BaseModel):
    """Optional request body for re-rolling a seed with bug report."""

    report_buggy: bool = False
    report_reason: str | None = Field(None, max_length=500)


# =============================================================================
# Response Schemas
# =============================================================================


class UserResponse(BaseModel):
    """User information in responses."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    twitch_username: str
    twitch_display_name: str | None
    twitch_avatar_url: str | None
    equipped_badge_id: str | None = None
    equipped_name_template_id: str | None = None


class DownloadTicketResponse(BaseModel):
    """Short-lived signed ticket for a native (header-less) pack download."""

    ticket: str


class ParticipantPreview(UserResponse):
    """User with optional placement for race previews.

    ``status`` and ``igt_ms`` let the daily-page leaderboard render finished
    runs without paying for the full ``ParticipantResponse`` payload.
    """

    placement: int | None = None
    status: ParticipantStatus
    igt_ms: int | None = None
    # The team of a relay race's finisher: the result (and the placement) is
    # the team's, so a card names it, not the member.
    relay_team_name: str | None = None


class UserStatsWeekly(BaseModel):
    """Per-category weekly counts since the user joined (capped at 52w)."""

    races: list[int]
    daily: list[int]
    solo: list[int]
    organized: list[int]
    weeks_count: int
    capped: bool


class UserDailyStreakStats(BaseModel):
    """Public-facing snapshot of a user's daily-seed streak state."""

    current: int
    best: int
    freeze_count: int

    @classmethod
    def from_user(cls, user: Any) -> "UserDailyStreakStats":
        return cls(
            current=user.daily_current_streak,
            best=user.daily_best_streak,
            freeze_count=user.daily_freeze_count,
        )


class UserStatsResponse(BaseModel):
    """Aggregated user statistics."""

    race_count: int  # terminal-played regular races (FINISHED or ABANDONED with igt > 0)
    daily_count: int  # qualifying daily participations (len(zone_history) >= 2)
    training_count: int
    organized_count: int
    casted_count: int
    weekly: UserStatsWeekly
    daily_streak: UserDailyStreakStats


class PoolTypeStatsResponse(BaseModel):
    """Stats for one type (race or training) in a pool."""

    runs: int
    best_time_ms: int | None = None


class UserPoolStatsEntry(BaseModel):
    """Per-pool stats for a user."""

    pool_name: str
    pool_display_name: str | None = None
    race: PoolTypeStatsResponse | None = None
    training: PoolTypeStatsResponse | None = None
    total_runs: int


class UserPoolStatsResponse(BaseModel):
    """Aggregated pool stats for a user."""

    pools: list[UserPoolStatsEntry]


class ProfileBadge(BaseModel):
    """A badge displayed on a user's profile page."""

    id: str
    name: str
    icon_filename: str
    description: str | None = None


class UserProfileDetailResponse(BaseModel):
    """Public user profile with stats."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    twitch_username: str
    twitch_display_name: str | None
    twitch_avatar_url: str | None
    role: str
    created_at: datetime
    stats: UserStatsResponse
    held_badges: list[ProfileBadge] = []
    equipped_name_template_id: str | None = None
    equipped_phantom_skin_id: str | None = None


class ActivityItemBase(BaseModel):
    """Base for activity timeline items."""

    type: str
    date: datetime
    user: UserResponse | None = None


class RaceParticipantActivity(ActivityItemBase):
    type: str = "race_participant"
    race_id: UUID
    race_name: str
    status: str
    placement: int | None = None
    total_starters: int
    igt_ms: int
    death_count: int
    is_mod_connected: bool = False
    mod_version: str | None = None
    is_organizer: bool = False
    mode: RunMode
    # Relay races: the team the runner played for; placement and IGT are the team's.
    relay_team_name: str | None = None


class DailyParticipantActivity(ActivityItemBase):
    type: str = "daily_participant"
    race_id: UUID
    daily_date: date
    pool_name: str
    pool_display_name: str | None = None
    status: str
    placement: int | None = None
    total_starters: int
    igt_ms: int
    death_count: int
    is_mod_connected: bool = False
    mod_version: str | None = None


class RaceOrganizerActivity(ActivityItemBase):
    type: str = "race_organizer"
    race_id: UUID
    race_name: str
    status: str
    participant_count: int
    mode: RunMode


class RaceCasterActivity(ActivityItemBase):
    type: str = "race_caster"
    race_id: UUID
    race_name: str
    status: str
    mode: RunMode


class TrainingActivity(ActivityItemBase):
    type: str = "training"
    session_id: UUID
    pool_name: str
    pool_display_name: str | None = None
    status: str
    igt_ms: int
    death_count: int
    is_mod_connected: bool = False
    mod_version: str | None = None
    mode: RunMode


ActivityItem = (
    RaceParticipantActivity
    | RaceOrganizerActivity
    | RaceCasterActivity
    | TrainingActivity
    | DailyParticipantActivity
)


class ActivityTimelineResponse(BaseModel):
    items: list[ActivityItem]
    total: int
    has_more: bool


class ParticipantResponse(BaseModel):
    """Participant information in responses."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    user: UserResponse
    status: ParticipantStatus
    current_layer: int
    igt_ms: int
    death_count: int
    color_index: int = 0
    daily_points: int | None = None
    # Game debug flags (cheat detection), filled only for the race organizer
    # and admins; null for everyone else.
    debug_flags: dict[str, dict[str, Any]] | None = None
    # Disqualification reason, filled only for the participant themselves,
    # the race organizer and admins; null for everyone else.
    disqualification_reason: str | None = None
    # Relay race: the team this runner belongs to (null on every other race).
    relay_team_id: UUID | None = None


class DisqualifyRequest(BaseModel):
    """Why the race staff disqualify a participant."""

    reason: str = Field(min_length=1, max_length=500)
    # Relay race only: "team" puts the runner's whole team out, "runner" only
    # the runner (as an abandon would). A solo race ignores it.
    scope: Literal["runner", "team"] = "team"

    @field_validator("reason")
    @classmethod
    def _strip(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("reason must not be blank")
        return stripped


class CasterResponse(BaseModel):
    """Caster information in responses."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    user: UserResponse
    is_live: bool = False
    stream_url: str | None = None


class RaceResponse(BaseModel):
    """Race information in responses."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    name: str
    organizer: UserResponse
    status: RaceStatus
    pool_name: str | None
    pool_display_name: str | None = None
    is_public: bool
    open_registration: bool = False
    max_participants: int | None = None
    created_at: datetime
    scheduled_at: datetime | None = None
    started_at: datetime | None = None
    finished_at: datetime | None = None
    seeds_released_at: datetime | None = None
    late_join_window_minutes: int | None = None
    race_duration_minutes: int | None = None
    registration_closes_at: datetime | None = None
    race_ends_at: datetime | None = None
    igt_cutoff_ms: int | None = None
    private_dag: bool = False
    deathless: bool = False
    race_items: bool = False
    custom_rules: str | None = None
    daily_date: date | None = None
    mode: RunMode
    # The race drew a SEEN seed: it counts on no speedrun board until a reroll.
    seed_was_seen: bool = False
    # Runners per team on a relay race, null on every other race.
    relay_team_size: int | None = None
    participant_count: int
    participant_previews: list[ParticipantPreview] = []
    seed_total_layers: int | None = None
    casters: list[CasterResponse] = []
    can_join: bool = False
    my_role: str | None = None
    my_participant_status: ParticipantStatus | None = None
    my_current_layer: int | None = None
    my_igt_ms: int | None = None
    my_death_count: int | None = None
    event_id: UUID | None = None
    event_slot: str | None = None


class PoolConfig(BaseModel):
    name: str | None = None
    type: str = "race"
    sort_order: int = 99
    estimated_duration: str | None = None
    description: str | None = None
    rules: str | None = None
    layers_count: int | None = None
    final_tier: int | None = None
    starting_runes: int | None = None
    starting_upgrades: list[str] | None = None
    starting_items: list[str] | None = None
    care_package: bool | None = None
    weapon_upgrade: int | None = None
    care_package_items: list[str] | None = None
    items_randomized: bool | None = None
    auto_upgrade_weapons: bool | None = None
    auto_equip: bool | None = None
    remove_requirements: bool | None = None
    major_boss_ratio: str | None = None
    randomize_bosses: str | None = None
    difficulty_curve: str | None = None
    nerf_gargoyles: bool | None = None
    nerf_malenia: bool | None = None
    allcraft: bool | None = None
    sentry_torch_shop: bool | None = None

    @model_validator(mode="before")
    @classmethod
    def _derive_layers_count_from_legacy(cls, data: Any) -> Any:
        # Pool.config rows persisted before the speedfog layers_count refactor
        # carry min_layers/max_layers instead. Derive layers_count from the
        # upper bound so the field is populated until the next pool scan
        # rewrites the JSON in-place.
        if isinstance(data, dict) and data.get("layers_count") is None:
            legacy_max = data.get("max_layers")
            if legacy_max is not None:
                data = {**data, "layers_count": legacy_max}
        return data


class PendingInviteResponse(BaseModel):
    """Pending invite information. Token only included for the organizer."""

    id: UUID
    twitch_username: str
    created_at: datetime
    token: str | None = None


# Why a race's finishers count on no Speedrun board (``race_unranked_code``).
UnrankedCode = Literal["relay", "race_items", "seen_seed", "reset", "rerolled"]


class RelayTeamOut(BaseModel):
    """A team of a relay race as the race page lists it."""

    id: UUID
    name: str
    color_index: int
    placeholder: bool
    first_runner_id: UUID | None = None
    member_ids: list[UUID] = []
    # The team's own status, as a runner's (a disqualified team is out).
    status: ParticipantStatus


class RaceDetailResponse(BaseModel):
    """Detailed race information with participants."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    name: str
    organizer: UserResponse
    status: RaceStatus
    pool_name: str | None
    pool_display_name: str | None = None
    is_public: bool
    open_registration: bool = False
    max_participants: int | None = None
    created_at: datetime
    scheduled_at: datetime | None = None
    started_at: datetime | None = None
    seeds_released_at: datetime | None = None
    late_join_window_minutes: int | None = None
    race_duration_minutes: int | None = None
    registration_closes_at: datetime | None = None
    race_ends_at: datetime | None = None
    igt_cutoff_ms: int | None = None
    private_dag: bool = False
    deathless: bool = False
    race_items: bool = False
    relay_team_size: int | None = None
    relay_runners_create_teams: bool = True
    # Zones one runner may play on a full team (null on a solo race).
    relay_cap: int | None = None
    relay_teams: list[RelayTeamOut] = []
    custom_rules: str | None = None
    daily_date: date | None = None
    mode: RunMode
    # Why the race's finishers count on no Speedrun board (a seen seed, a
    # community race reset after its start or re-rolled without a seed
    # report), null when they can count.
    unranked_reason: str | None = None
    # The same reason as a code, for the web to branch on.
    unranked_code: UnrankedCode | None = None
    participant_count: int
    seed_number: str | None = None
    # The seed's speedrun category key (null without a seed).
    category: str | None = None
    seed_total_layers: int | None
    seed_total_nodes: int | None = None
    seed_total_paths: int | None = None
    participants: list[ParticipantResponse]
    casters: list[CasterResponse] = []
    pending_invites: list[PendingInviteResponse] = []
    pool_config: PoolConfig | None = None
    event_id: UUID | None = None
    event_slot: str | None = None
    # The attached event's slug: clients address events by slug, and no
    # public endpoint resolves an event id.
    event_slug: str | None = None


class RaceListResponse(BaseModel):
    """Response for race listing."""

    races: list[RaceResponse]
    total: int | None = None
    has_more: bool | None = None


# =============================================================================
# Daily Week Grid Schemas
# =============================================================================


class DailyPodiumEntry(BaseModel):
    """Podium entry for a daily race."""

    placement: int
    twitch_username: str
    twitch_display_name: str | None
    twitch_avatar_url: str | None
    igt_ms: int


class DailyMyResult(BaseModel):
    """Current user's result in a daily race."""

    status: ParticipantStatus
    placement: int | None  # only when status == FINISHED
    total_starters: int
    igt_ms: int | None  # only when status == FINISHED
    death_count: int
    qualifies: bool  # True iff len(zone_history) >= 2 on the participant row


class DailyWeekDay(BaseModel):
    """Information about a single day in the daily week grid."""

    weekday: int  # 0=Mon .. 6=Sun
    date: date
    state: Literal["missing_past", "past", "today", "future"]
    pool_name: str | None
    pool_display_name: str | None
    race_id: str | None  # uuid; None for missing_past, future, today-pending
    started_at: datetime | None
    ends_at: datetime | None
    starters_count: int  # participants who launched their run (igt_ms > 0)
    participants_count: int  # all sign-ups including no-shows; for "today" social proof
    podium: list[DailyPodiumEntry]
    my_result: DailyMyResult | None
    freeze_protected: bool = False
    deathless: bool = False


class DailyWeekResponse(BaseModel):
    """Response for the daily week grid endpoint."""

    week_start: date
    today: date
    days: list[DailyWeekDay]
    has_earlier: bool
    my_streak: UserDailyStreakStats | None = None
    winners: list["WinnerSummary"] | None = None


class WeeklyLeaderboardUser(BaseModel):
    """User identity carried by weekly-leaderboard rows."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    twitch_username: str
    twitch_display_name: str | None = None
    twitch_avatar_url: str | None = None
    equipped_badge_id: str | None = None
    equipped_name_template_id: str | None = None
    equipped_phantom_skin_id: str | None = None


class WeeklyLeaderboardEntry(BaseModel):
    rank: int
    user: WeeklyLeaderboardUser
    total_points: int
    dailies_played: int
    total_deaths: int
    weapon_combos: list[dict[str, object]] = []


class WeeklyLeaderboardResponse(BaseModel):
    week_starting: date
    week_ending: date
    dailies_total: int
    entries: list[WeeklyLeaderboardEntry]


class WinnerSummary(BaseModel):
    """Identity + total points of a weekly champion (or co-champion)."""

    user: WeeklyLeaderboardUser
    total_points: int


# Resolve the forward reference to WinnerSummary in DailyWeekResponse.
DailyWeekResponse.model_rebuild()


class InviteInfoResponse(BaseModel):
    """Public information about an invite."""

    token: str
    race_name: str
    organizer_name: str
    race_status: RaceStatus
    # The invite page warns that a Set Seed race replays a played seed.
    race_mode: RunMode
    twitch_username: str
    # The invite page of a relay race picks a team.
    race_id: UUID
    relay_team_size: int | None = None
    relay_runners_create_teams: bool = True
    relay_teams: list[RelayTeamOut] = []


class InviteResponse(BaseModel):
    """Response when an invite is created."""

    model_config = ConfigDict(from_attributes=True)

    token: str
    twitch_username: str
    race_id: UUID


class AddParticipantResponse(BaseModel):
    """Response when adding a participant."""

    participant: ParticipantResponse | None = None
    invite: InviteResponse | None = None


class AcceptInviteResponse(BaseModel):
    """Response when accepting an invite."""

    participant: ParticipantResponse
    race_id: UUID


# =============================================================================
# Training Schemas
# =============================================================================


class CreateTrainingRequest(BaseModel):
    """Request to create a training session."""

    pool_name: str = "training_standard"


class TrainingSessionResponse(BaseModel):
    """Training session in list responses."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    user: UserResponse
    status: TrainingSessionStatus
    mode: RunMode
    pool_name: str
    pool_display_name: str | None = None
    igt_ms: int
    death_count: int
    created_at: datetime
    finished_at: datetime | None = None
    seed_total_layers: int | None = None
    seed_total_nodes: int | None = None
    current_layer: int = 0


class TrainingSessionDetailResponse(BaseModel):
    """Detailed training session with graph data."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    user: UserResponse
    status: TrainingSessionStatus
    mode: RunMode
    pool_name: str
    igt_ms: int
    death_count: int
    zone_history: list[dict[str, Any]] | None = None
    created_at: datetime
    finished_at: datetime | None = None
    seed_number: str | None = None
    # The seed's speedrun category key.
    category: str | None = None
    seed_total_layers: int | None = None
    seed_total_nodes: int | None = None
    seed_total_paths: int | None = None
    graph_json: dict[str, Any] | None = None
    pool_config: PoolConfig | None = None
    # Admin invalidation of a ranked session; the reason is public.
    invalidated: bool = False
    invalidation_reason: str | None = None
    # Admins only (None for everyone else).
    debug_flags: dict[str, dict[str, Any]] | None = None


class GhostResponse(BaseModel):
    """Anonymous ghost data for replay."""

    zone_history: list[dict[str, Any]]
    igt_ms: int
    death_count: int


# --- Stats ---


class OverviewKpis(BaseModel):
    total_races: int
    active_players: int
    total_deaths: int
    hours_raced: float


class OverviewWeekly(BaseModel):
    weeks: list[str]
    races: list[int]
    active_users: list[int]
    deaths: list[int]
    hours: list[float]


class StatsOverviewResponse(BaseModel):
    kpis: OverviewKpis
    weekly: OverviewWeekly


class HeatmapResponse(BaseModel):
    timezone: str
    grid: list[list[int]]
    weeks: int


class ZoneStatEntry(BaseModel):
    node_id: str
    display_name: str
    type: str
    total_deaths: int
    avg_deaths_per_visit: float


class ZoneBacktrackEntry(BaseModel):
    node_id: str
    display_name: str
    type: str
    backtrack_count: int
    # Share of visits ending in a turn-away, bounded to [0, 1].
    backtrack_rate: float


class ZoneTimeEntry(BaseModel):
    node_id: str
    display_name: str
    type: str
    median_time_ms: int
    # Number of participants whose clear time feeds the median (one total
    # per participant, not one per visit).
    players: int


class ZoneStatsResponse(BaseModel):
    deadliest: list[ZoneStatEntry]
    most_backtracked: list[ZoneBacktrackEntry]
    slowest: list[ZoneTimeEntry]
    fastest: list[ZoneTimeEntry]


class ZoneIndexEntry(BaseModel):
    node_id: str
    display_name: str
    type: str
    visits: int
    median_time_ms: int
    # Fastest participant clear (min of the same cleared totals the median
    # is computed from); 0 when nobody cleared the zone in the window.
    fastest_time_ms: int
    avg_deaths_per_visit: float
    backtrack_rate: float
    zones: list[str]


class ZoneIndexResponse(BaseModel):
    zones: list[ZoneIndexEntry]


class ZoneDetailResponse(BaseModel):
    node_id: str
    display_name: str
    type: str
    visits: int
    race_count: int
    median_time_ms: int | None
    # Fastest participant clear; None whenever median_time_ms is None.
    fastest_time_ms: int | None
    avg_deaths_per_visit: float
    backtrack_rate: float
    zones: list[str]


class BossStatEntry(BaseModel):
    display_name: str
    type: str
    encounters: int
    avg_deaths: float
    max_deaths: int
    # Median kill time when kill_count > 0, else median time in the arena.
    median_time_ms: int
    # Kills behind median_time_ms; 0 when it falls back.
    kill_count: int
    back_ratio: float


class BossStatsResponse(BaseModel):
    bosses: list[BossStatEntry]


class TraitPlayerEntry(BaseModel):
    twitch_username: str
    twitch_display_name: str | None
    twitch_avatar_url: str | None
    score: int


class PlayerProfilesResponse(BaseModel):
    profiles: dict[str, list[TraitPlayerEntry]]


class TraitScoresDetail(BaseModel):
    rusher: int
    cautious: int
    resilient: int
    rage_quitter: int
    explorer: int
    pathfinder: int
    boss_slayer: int


class UserTraitsResponse(BaseModel):
    dominant_trait: str | None
    dominant_description: str | None
    scores: TraitScoresDetail | None
    finished_races: int
    races_required: int


# =============================================================================
# Feedback Schemas
# =============================================================================


class FeedbackCreate(BaseModel):
    """Payload for submitting user feedback."""

    rating: int = Field(ge=1, le=5)
    comment: str | None = Field(default=None, max_length=1000)
    source: FeedbackSource
    race_id: UUID | None = None


class FeedbackResponse(BaseModel):
    """Feedback row returned to the submitter."""

    id: UUID
    rating: int
    comment: str | None
    source: FeedbackSource
    race_id: UUID | None
    races_played_at_feedback: int
    created_at: datetime

    model_config = ConfigDict(from_attributes=True)


class AdminFeedbackUser(BaseModel):
    """User info joined into admin feedback listings."""

    id: UUID
    twitch_username: str
    twitch_display_name: str | None

    model_config = ConfigDict(from_attributes=True)


class AdminFeedbackRace(BaseModel):
    """Race info joined into admin feedback listings (extensible with more fields later)."""

    id: UUID

    model_config = ConfigDict(from_attributes=True)


class AdminFeedbackItem(BaseModel):
    """Feedback row with joined user and race info (admin view)."""

    id: UUID
    rating: int
    comment: str | None
    source: FeedbackSource
    race_id: UUID | None
    races_played_at_feedback: int
    created_at: datetime
    user: AdminFeedbackUser
    race: AdminFeedbackRace | None

    model_config = ConfigDict(from_attributes=True)


class AdminFeedbackListResponse(BaseModel):
    """Paginated admin feedback list with aggregate stats."""

    items: list[AdminFeedbackItem]
    total: int
    average_rating: float | None
    distribution: dict[int, int]


class WeaponCatalogueEntry(BaseModel):
    """OpenAPI schema for weapon catalogue entries.

    Not wired as ``response_model`` today (the handler returns a raw dict
    keyed by weapon ID string). Provided for documentation completeness and
    reuse when locale-aware variants ship.
    """

    name: str
    wep_type: int


class WeaponComboStat(BaseModel):
    ids: list[int]
    total_ticks: int
    race_count: int
    player_count: int
    top_player_username: str | None = None
    top_player_display_name: str | None = None
    top_player_avatar_url: str | None = None


class WeaponStatsResponse(BaseModel):
    combos: list[WeaponComboStat]


# speedrun.fog: the /speedrun page, with Set Seed and Random Seed boards (see docs/SPEEDRUN.md).

RunType = Literal["race", "daily", "event", "solo"]
# Why a seed cannot be replayed in Set Seed, in precedence order.
NotReplayableCode = Literal["in_progress", "excluded", "old_game_version", "old_category", "purged"]


class SpeedrunCategory(BaseModel):
    pool: str
    name: str
    retired: bool
    description: str | None = None
    estimated_duration: str | None = None
    rules: str | None = None
    # First seed of the pool at its current layer count: when this "version"
    # of the category came out. An archived category's is its earliest seed
    # at its archived count.
    released_at: datetime | None = None


class SpeedrunRun(BaseModel):
    # Participant id for a race run, session id for a solo run.
    run_id: UUID
    user: UserResponse
    # None for an obsolete run (not its player's best) and for history entries.
    rank: int | None
    igt_ms: int
    finished_at: datetime
    # None for a solo run (it has a session instead of a race).
    race_id: UUID | None
    race_name: str | None
    session_id: UUID | None
    # False for a replay (Set Seed): the runner knew the seed beforehand.
    blind: bool
    daily_date: date | None
    seed_number: str
    deaths: int
    weapon: list[int] | None
    # The seed can still be played in Set Seed (a purged seed's runs stay on
    # the Set Seed boards).
    replayable: bool


class SpeedrunRecentRun(SpeedrunRun):
    """A recent personal best; ``rank`` carries its place on its Set Seed board."""

    pool: str
    category: str
    deathless: bool


class SpeedrunPracticedSeed(BaseModel):
    """A seed practiced in Set Seed over the practiced-seeds window."""

    seed_number: str
    category: str
    category_name: str
    attempts: int
    players: int


class SpeedrunOverviewResponse(BaseModel):
    categories: list[SpeedrunCategory]
    runs: int
    players: int
    recent_runs: list[SpeedrunRecentRun]
    practiced_seeds: list[SpeedrunPracticedSeed]
    # The window (days) practiced_seeds covers.
    practiced_seeds_days: int


class SpeedrunRecordSeed(BaseModel):
    seed_number: str
    # Runs of the board on that seed, obsolete ones included.
    runs: int
    # It can still be played in Set Seed (a record may be on a seed that
    # cannot, a purged one for instance): the Start a run window offers it
    # only then.
    replayable: bool


class SpeedrunBoardResponse(BaseModel):
    runs: list[SpeedrunRun]
    # The record holder's seed; None on an empty board.
    record_seed: SpeedrunRecordSeed | None
    # Successive records, oldest first.
    history: list[SpeedrunRun]


class SpeedrunSeedRun(SpeedrunRun):
    """A run on a seed page; ``rank`` is its place among the seed's ranked runs
    (None for an unranked run and for a player's slower ranked runs)."""

    run_type: RunType
    zone_history: list[dict[str, Any]] | None
    # False for a finished run of a race off the boards (a seen seed, a reset
    # community race): listed, never placed.
    ranked: bool = True


class SpeedrunSeedOrigin(BaseModel):
    """Where a seed was first played: its earliest blind race, else its
    earliest Speedrun-mode solo session (race fields None)."""

    race_id: UUID | None
    race_name: str | None
    daily_date: date | None
    played_at: datetime


class SpeedrunSeedStats(BaseModel):
    best_igt_ms: int | None
    # The lower middle time on an even count: always a real run's time.
    median_igt_ms: int | None
    runs: int
    players: int


class SpeedrunSeedViewer(BaseModel):
    """The logged-in viewer's protection state."""

    # The viewer has a finished run on the seed: a race of any mode, or a
    # ranked solo session. False for a banned viewer.
    can_protect: bool
    protected: bool
    # Seed numbers the viewer protects, oldest protection first.
    protected_seeds: list[str]
    protection_limit: int


class StartSpeedrunSoloRequest(BaseModel):
    """Start a ranked solo run: a Speedrun-mode run on a fresh seed of ``pool``,
    or a Set Seed run on ``seed``. Exactly one is set."""

    pool: str | None = None
    seed: str | None = None

    @model_validator(mode="after")
    def _exactly_one(self) -> "StartSpeedrunSoloRequest":
        if (self.pool is None) == (self.seed is None):
            raise ValueError("Set exactly one of pool and seed")
        return self


class SpeedrunRecordHolder(BaseModel):
    """The best counted run on a seed."""

    igt_ms: int
    user: UserResponse


class SpeedrunSeedSummary(BaseModel):
    """What the Set Seed field shows while typing: no map, no run list."""

    seed_number: str
    category: str
    category_name: str
    replayable: bool
    not_replayable_reason: str | None
    record: SpeedrunRecordHolder | None


class SpeedrunSoloQuota(BaseModel):
    """The viewer's unfinished Random Seed solo runs against the limit, over
    the last ``window_hours``. ``frees_at``: at the limit, when a new run can
    start; null under it."""

    limit: int
    unfinished: int
    window_hours: int
    frees_at: datetime | None


class SpeedrunRunPlace(BaseModel):
    """Where a finished ranked solo run's time places on its board: Random
    Seed for a blind run, Set Seed for a replay (Deathless filter off, every
    run type). ``place`` counts the other players whose best is strictly
    faster; ``personal_best`` says whether the run is its player's best
    there."""

    category: str
    category_name: str
    sub: Literal["set", "random"]
    place: int
    players: int
    personal_best: bool


class LiveSplitReference(BaseModel):
    """A run a LiveSplit file compares against: its time and its first-arrival
    IGT per layer (the finish under the seed's layer count)."""

    igt_ms: int
    user: UserResponse
    layer_entry_igts: dict[int, int]


class LiveSplitCategoryResponse(BaseModel):
    """What a LiveSplit file of a category needs: the Random Seed record and
    the viewer's best run (null for a logged-out viewer or one without a run)."""

    category: str
    category_name: str
    total_layers: int | None
    wr: LiveSplitReference | None
    pb: LiveSplitReference | None


class SpeedrunSeedResponse(BaseModel):
    """A played seed's page. While a blind run on it is in progress
    (``public`` false), ``graph_json`` is None, ``runs`` empty and ``stats``
    zero."""

    seed_number: str
    # The seed's category key ("<pool>" or "<pool>@<layers>") and name.
    category: str
    category_name: str
    pool_config: PoolConfig | None
    total_layers: int
    origin: SpeedrunSeedOrigin | None
    public: bool
    replayable: bool
    not_replayable_code: NotReplayableCode | None
    not_replayable_reason: str | None
    # A protection would keep the seed's files: false once they are purged or
    # the seed can never be replayed again (codes purged, old_game_version,
    # old_category), where protecting it answers 409.
    protectable: bool
    # Why the seed's files are kept from the purge; empty when nothing keeps them.
    kept_reasons: list[str]
    protected_by: int
    excluded_reason: str | None
    # None for a logged-out viewer.
    viewer: SpeedrunSeedViewer | None
    graph_json: dict[str, Any] | None
    runs: list[SpeedrunSeedRun]
    stats: SpeedrunSeedStats


# =============================================================================
# Events
# =============================================================================

EVENT_PHASES: tuple[str, ...] = ("upcoming", "qualifier", "cut", "playoffs", "finished")

# Playoff scoring of an event whose config does not set its own: points per
# finishing rank, and the minutes the rest of the field has once the first
# runner of a playoff race finishes.
DEFAULT_PLAYOFF_POINTS: tuple[int, ...] = (100, 70, 40, 20)
DEFAULT_PLAYOFF_CUTOFF_MINUTES = 10


def _read_day(value: Any) -> Any:
    # Left to the union, "2026-11-01" would parse as a naive midnight.
    if isinstance(value, str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        return date.fromisoformat(value)
    return value


def _check_aware(value: datetime | date) -> datetime | date:
    if isinstance(value, datetime) and value.tzinfo is None:
        raise ValueError(
            "date must be a day (2026-11-01) or a timezone-aware datetime (2026-11-01T19:00:00Z)"
        )
    return value


# A stage's or a showcase's date: an instant, or a day whose time is not set yet.
StageDate = Annotated[datetime | date, BeforeValidator(_read_day), AfterValidator(_check_aware)]


def _stage_moment(when: datetime | date | None) -> datetime | None:
    """A stage date as an instant: a day stands at noon UTC, the same day for
    every viewer from UTC-11 to UTC+11."""
    if when is None or isinstance(when, datetime):
        return when
    return datetime.combine(when, time(12), tzinfo=UTC)


class EventMode(BaseModel):
    key: str = Field(min_length=1, max_length=50)
    label: str = Field(min_length=1, max_length=50)


class EventFact(BaseModel):
    """One tile of the format block: a small caps title over one line per entry."""

    title: str = Field(min_length=1, max_length=40)
    lines: list[str] = Field(min_length=1, max_length=4)

    @model_validator(mode="after")
    def _check_text(self) -> "EventFact":
        if not self.title.strip():
            raise ValueError("title must not be blank")
        if any(not line.strip() or len(line) > 60 for line in self.lines):
            raise ValueError("each fact line is 1 to 60 characters")
        return self


class EventStage(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    key: str = Field(min_length=1, max_length=30)
    label: str = Field(min_length=1, max_length=60)
    kind: Literal["round", "quarter", "semi", "final"]
    date: StageDate | None = None
    races: int = Field(ge=1, le=5)
    seeds: list[int] | None = None
    from_: list[str] | None = Field(default=None, alias="from")
    # How many of this stage's runners go on, per place, to the stages naming it in ``from``.
    advance: int | None = Field(default=None, ge=1, le=3)
    modes: list[str] = []

    @property
    def moment(self) -> datetime | None:
        return _stage_moment(self.date)

    @property
    def sources(self) -> list[tuple[str, int | None]]:
        """``from`` parsed: (stage key, place), the place None for a whole stage."""
        parsed: list[tuple[str, int | None]] = []
        for item in self.from_ or []:
            key, sep, place = item.partition(":")
            parsed.append((key, int(place) if sep else None))
        return parsed

    @property
    def source_keys(self) -> list[str]:
        """The stages this one takes runners from, each once, in ``from`` order."""
        return list(dict.fromkeys(key for key, _ in self.sources))

    @model_validator(mode="after")
    def _check_field_source(self) -> "EventStage":
        if self.seeds is not None:
            if not self.seeds or any(s < 1 for s in self.seeds):
                raise ValueError("seeds must be positive positions in the bracket's pool")
            if len(set(self.seeds)) != len(self.seeds):
                raise ValueError("seeds must be distinct")
        if self.from_ is not None and not self.from_:
            raise ValueError("from must name at least one stage")
        for item in self.from_ or []:
            key, sep, place = item.partition(":")
            if not key or (sep and not (place.isdecimal() and int(place) >= 1)):
                raise ValueError(f"from items are a stage key or key:place, got {item!r}")
        if (self.seeds is None) == (self.from_ is None):
            raise ValueError("a stage takes its field from exactly one of seeds or from")
        return self


class EventRewardSet(BaseModel):
    """Catalog ids an event grants together: shape only, the admin save checks the catalog.

    The ids are never looked up here, so a later catalog change cannot make a
    stored config fail validation (which would hide the public event page).
    """

    badges: list[str] = Field(default_factory=list, max_length=8)
    name_templates: list[str] = Field(default_factory=list, max_length=8)
    phantom_skins: list[str] = Field(default_factory=list, max_length=8)

    @field_validator("badges", "name_templates", "phantom_skins")
    @classmethod
    def _ids_are_filled_and_distinct(cls, ids: list[str]) -> list[str]:
        if any(not i.strip() for i in ids):
            raise ValueError("reward ids must not be blank")
        if len(set(ids)) != len(ids):
            raise ValueError("reward ids must not repeat")
        return ids


class EventBracketRewards(BaseModel):
    """What a bracket grants: to every runner it seats, and to its champion."""

    seated: EventRewardSet | None = None
    champion: EventRewardSet | None = None


class EventBracket(BaseModel):
    """A chain of stages drawing its runners from one pool of the ladder.

    Brackets draw in config order: a runner an earlier bracket drew,
    forfeits included, never enters a later one's pool.
    """

    key: str = Field(min_length=1, max_length=30)
    label: str = Field(min_length=1, max_length=60)
    # Who the pool holds: every ranked runner, or the newcomers only.
    entry: Literal["all", "newcomers"]
    stages: list[EventStage] = Field(min_length=1)
    rewards: EventBracketRewards | None = None

    def final_stage(self) -> EventStage | None:
        return next((s for s in self.stages if s.kind == "final"), None)

    def closing_stage(self) -> EventStage:
        """The stage whose completion completes the bracket: its final, else its last."""
        return self.final_stage() or self.stages[-1]


class EventShowcase(BaseModel):
    """An evening outside the bracket: its races score like a stage's, for the cast scenes only.

    Its runners are whoever races it, so it has no field of its own to declare.
    """

    key: str = Field(min_length=1, max_length=30)
    label: str = Field(min_length=1, max_length=60)
    date: StageDate | None = None
    races: int = Field(ge=1, le=5)
    modes: list[str] = []

    @property
    def moment(self) -> datetime | None:
        return _stage_moment(self.date)


# A caster's language as the event page shows it beside their name ("EN", "FR").
CASTER_LANGUAGE_CODE = re.compile(r"[A-Z]{2,3}")


class EventConfig(BaseModel):
    modes: list[EventMode] = Field(min_length=1, max_length=6)
    seeds_per_mode: int = Field(default=2, ge=1, le=4)
    brackets: list[EventBracket] = []
    showcases: list[EventShowcase] = []
    rules: list[str] = []
    playoff_rules: list[str] = []
    # Points per finishing rank in a playoff race; a finisher past the table
    # scores its last value, a DNF scores nothing.
    playoff_points: list[int] = Field(
        default_factory=lambda: list(DEFAULT_PLAYOFF_POINTS), min_length=1, max_length=8
    )
    playoff_cutoff_minutes: int = Field(default=DEFAULT_PLAYOFF_CUTOFF_MINUTES, ge=1, le=120)
    facts: list[EventFact] | None = Field(default=None, max_length=8)
    phase_override: str | None = None
    announced_at: datetime | None = None
    # Twitch usernames of qualified runners who withdrew before the draw
    # locks: struck from the ladder, the runners below them move up a place
    # and the draw is redrawn from that ranking (see compute_ladder).
    withdrawn: list[str] = Field(default_factory=list, max_length=64)
    # Withdrawals from draw_locks_at on: the runner keeps their seat, flagged,
    # and nobody replaces them.
    forfeits: list[str] = Field(default_factory=list, max_length=64)
    # Twitch username -> the language a caster casts in, shown beside them on
    # the event page. The language belongs to the person, not to a race.
    caster_languages: dict[str, str] = Field(default_factory=dict, max_length=64)
    # The end of the redraws, one instant for the whole event. Unset, every
    # withdrawal redraws.
    draw_locks_at: datetime | None = None

    @model_validator(mode="before")
    @classmethod
    def _refuse_flat_stages(cls, data: Any) -> Any:
        # The stage list moved into brackets; a document still carrying it
        # would otherwise parse as an event without any playoffs.
        if isinstance(data, dict) and "stages" in data:
            raise ValueError("stages moved into brackets: wrap them in a bracket")
        return data

    @property
    def stages(self) -> list[EventStage]:
        """Every bracket's stages, in bracket order, then stage order."""
        return [stage for bracket in self.brackets for stage in bracket.stages]

    @model_validator(mode="after")
    def _check_structure(self) -> "EventConfig":
        keys = [m.key for m in self.modes]
        if len(set(keys)) != len(keys):
            raise ValueError("mode keys must be unique")
        bracket_keys = [b.key for b in self.brackets]
        if len(set(bracket_keys)) != len(bracket_keys):
            raise ValueError("bracket keys must be unique")
        # Stages and showcases share the "<key>:<n>" slot namespace.
        stage_keys = [s.key for s in self.stages] + [s.key for s in self.showcases]
        if len(set(stage_keys)) != len(stage_keys):
            raise ValueError("stage and showcase keys must be unique")
        # The home band, the share card, the live zone and the race names show
        # a stage's label alone, so two brackets' "Semi A" would read the same.
        labels = [s.label for s in self.stages]
        repeated = sorted({label for label in labels if labels.count(label) > 1})
        if repeated:
            raise ValueError(f"stage labels must be unique across brackets, repeated: {repeated}")
        for bracket in self.brackets:
            self._check_bracket(bracket)
        # The announcement is the newcomer cut. A newcomers bracket draws its
        # pool from that cut, so it must be an explicit date, never the
        # timeline's display default.
        if self.announced_at is None and any(b.entry == "newcomers" for b in self.brackets):
            raise ValueError("a newcomers bracket needs announced_at")
        if any(len(r) > 300 for r in self.rules + self.playoff_rules):
            raise ValueError("each rule is at most 300 characters")
        # A finish always outscores a DNF, and a better rank never scores less.
        if any(p < 1 for p in self.playoff_points):
            raise ValueError("playoff_points must be positive")
        if any(b > a for a, b in zip(self.playoff_points, self.playoff_points[1:], strict=False)):
            raise ValueError("playoff_points must not rise down the ranks")
        if self.phase_override is not None and self.phase_override not in EVENT_PHASES:
            raise ValueError(f"phase_override must be one of {EVENT_PHASES}")
        if self.announced_at is not None and self.announced_at.tzinfo is None:
            raise ValueError("announced_at must be timezone-aware")
        names = [name.strip().lower() for name in self.withdrawn]
        if any(not name for name in names):
            raise ValueError("withdrawn names must not be blank")
        if len(set(names)) != len(names):
            raise ValueError("withdrawn names must be unique")
        forfeits = [name.strip().lower() for name in self.forfeits]
        if any(not name for name in forfeits):
            raise ValueError("forfeits names must not be blank")
        if len(set(forfeits)) != len(forfeits):
            raise ValueError("forfeits names must be unique")
        both = sorted(set(names) & set(forfeits))
        if both:
            raise ValueError(f"names listed in both withdrawn and forfeits: {both}")
        caster_names = [name.strip().lower() for name in self.caster_languages]
        if any(not name for name in caster_names):
            raise ValueError("caster_languages names must not be blank")
        if len(set(caster_names)) != len(caster_names):
            raise ValueError("caster_languages names must be unique")
        bad_codes = sorted(
            code
            for code in self.caster_languages.values()
            if not CASTER_LANGUAGE_CODE.fullmatch(code)
        )
        if bad_codes:
            raise ValueError(f"caster_languages codes are 2 or 3 capital letters, got: {bad_codes}")
        if self.draw_locks_at is not None and self.draw_locks_at.tzinfo is None:
            raise ValueError("draw_locks_at must be timezone-aware")
        return self

    def _check_bracket(self, bracket: EventBracket) -> None:
        """One bracket's seeds, ``from`` chain, ``advance``, final and dates."""
        stages = bracket.stages
        all_seeds = [seed for s in stages for seed in s.seeds or []]
        duplicated = sorted({seed for seed in all_seeds if all_seeds.count(seed) > 1})
        if duplicated:
            raise ValueError(
                f"{bracket.key}: seeds must be distinct across stages, duplicated: {duplicated}"
            )
        # A gap would leave those ladder positions to no stage of the bracket,
        # and the page reads the cut off the seeded fields' sizes, which a gap
        # makes a smaller number than the positions the seeds reach into.
        missing = sorted(set(range(1, len(all_seeds) + 1)) - set(all_seeds))
        if missing:
            raise ValueError(
                f"{bracket.key}: seeds must cover its pool from 1 without a gap, missing: {missing}"
            )
        position = {s.key: i for i, s in enumerate(stages)}
        # source key -> the places taken from it (None: all of them)
        taken: dict[str, list[tuple[str, int | None]]] = {}
        for stage in stages:
            for source, place in stage.sources:
                if source not in position and self.stage(source) is not None:
                    raise ValueError(
                        f"from must name a stage of its own bracket ({stage.key} names {source!r})"
                    )
                if position.get(source, len(stages)) >= position[stage.key]:
                    raise ValueError(
                        f"from must name stages placed before {stage.key}, got {source!r}"
                    )
                taken.setdefault(source, []).append((stage.key, place))
        for stage in stages:
            refs = taken.get(stage.key, [])
            if refs and stage.advance is None:
                raise ValueError(f"{stage.key} feeds {refs[0][0]} and needs advance")
            if not refs and stage.advance is not None:
                raise ValueError(f"{stage.key} has advance but no stage takes from it")
            if stage.advance is not None and stage.advance > self.field_size(stage):
                raise ValueError(
                    f"{stage.key}: advance {stage.advance} exceeds its field of "
                    f"{self.field_size(stage)}"
                )
            if stage.advance is None or not refs:
                continue
            # Every place it sends on goes to exactly one seat: a whole-stage
            # item takes them all, a key:place item one.
            places = [
                p
                for _, place in refs
                for p in ([place] if place is not None else range(1, stage.advance + 1))
            ]
            missing_places = sorted({p for p in places if p > stage.advance})
            if missing_places:
                raise ValueError(
                    f"{stage.key} sends on {stage.advance}, "
                    f"places {', '.join(map(str, missing_places))} do not exist"
                )
            twice = sorted({p for p in places if places.count(p) > 1})
            if twice:
                raise ValueError(f"{stage.key}: places taken more than once: {twice}")
            untaken = sorted(set(range(1, stage.advance + 1)) - set(places))
            if untaken:
                raise ValueError(f"{stage.key}: places nobody takes: {untaken}")
        if sum(1 for s in stages if s.kind == "final") > 1:
            raise ValueError(f"{bracket.key}: at most one final")
        # A stage without a date is scheduled with its players: only the dated
        # ones fix an order, and only within a bracket (another bracket's
        # evenings fall wherever they fall).
        dates = [s.moment for s in stages if s.moment is not None]
        if any(b <= a for a, b in zip(dates, dates[1:], strict=False)):
            raise ValueError(
                "stage dates must be ascending within a bracket (a day alone counts as noon UTC)"
            )

    def mode_keys(self) -> list[str]:
        return [m.key for m in self.modes]

    def stage(self, key: str) -> EventStage | None:
        return next((s for s in self.stages if s.key == key), None)

    def showcase(self, key: str) -> EventShowcase | None:
        return next((s for s in self.showcases if s.key == key), None)

    def final_stage(self) -> EventStage | None:
        """The first bracket's final: its winner is the event's champion."""
        return self.brackets[0].final_stage() if self.brackets else None

    def field_size(self, stage: EventStage) -> int:
        """Runners a stage seats: its seeds, or one per place its sources send it."""
        if stage.seeds is not None:
            return len(stage.seeds)
        total = 0
        for key, place in stage.sources:
            source = self.stage(key)
            if source is not None:
                total += 1 if place is not None else (source.advance or 0)
        return total


class EventTimelineStopResponse(BaseModel):
    key: str
    label: str
    date: datetime
    kind: str


class EventMyResultResponse(BaseModel):
    status: Literal["not_played", "joined", "playing", "done"]
    # ``done`` covers a finished run and an abandoned one; the page shows DNF
    # for the latter, which still holds a rank and points below the finishers.
    finished: bool = False
    rank: int | None = None
    igt_ms: int | None = None
    points: int | None = None
    provisional: bool = False


class EventQualifierRaceResponse(BaseModel):
    slot: str
    mode: str
    index: int
    race: RaceResponse
    closes_at: datetime | None
    my_result: EventMyResultResponse | None


class EventLadderEntryResponse(BaseModel):
    rank: int | None
    user: UserResponse
    newcomer: bool
    withdrawn: bool
    # Struck before the lock; withdrew after it, seat kept.
    forfeited: bool
    mode_points: dict[str, int | None]
    total: int | None
    modes_scored: int
    igt_total: int
    provisional: bool


class EventLadderResponse(BaseModel):
    provisional: bool
    # Runners with at least one scoring run.
    entered: int
    ranked_count: int
    # Signed-up runners listed without a run; zero once the event can no longer be joined.
    signed_up: int
    entries: list[EventLadderEntryResponse]


class EventQualifiedSlotResponse(BaseModel):
    seed: int | None
    user: UserResponse | None
    newcomer: bool
    note: str | None


class EventQualifiedGroupResponse(BaseModel):
    stage_key: str
    label: str
    entries: list[EventQualifiedSlotResponse]


class EventQualifiedResponse(BaseModel):
    provisional: bool
    groups: list[EventQualifiedGroupResponse]


class EventLiveRunnerResponse(ParticipantPreview):
    current_layer: int


class EventStageRaceResponse(BaseModel):
    slot: str
    index: int
    race: RaceResponse
    # This race's own playoff points, user id -> points, from the same scoring
    # the stage totals sum (``score_playoff_race``): a finished race scores its
    # whole field (a DNF on 0), a live race its settled finishers (the rest
    # provisionally on 0), a race nobody finished carries none.
    points: dict[str, int] = {}
    # A running race's whole field in the race page's live order (finishers
    # by IGT, then the deepest layer first, DNFs after), each runner with the
    # layer it stands on; never capped, unlike the race's previews; empty
    # once the race is no longer running.
    live: list[EventLiveRunnerResponse] = []


class EventWeaponResponse(BaseModel):
    id: int
    name: str


class EventStageEntryResponse(BaseModel):
    user: UserResponse
    newcomer: bool
    points: int
    igt_total: int
    advances: bool
    # The weapon the runner carried the longest over every event race they entered.
    signature_weapon: EventWeaponResponse | None = None


class EventFieldSlotResponse(BaseModel):
    user: UserResponse | None
    label: str
    # Withdrew after the lock: the seat stays theirs, nobody replaces them.
    forfeited: bool = False
    # A fed seat: the stage it comes from and the place it takes there
    # (null on a seeded seat).
    source: str | None = None
    place: int | None = None


class EventStageResponse(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    key: str
    label: str
    kind: str
    # The key of the bracket holding the stage; None for a showcase.
    bracket: str | None = None
    # The config's datetime, else the earliest of the stage's races, else the
    # config's day at noon UTC; None until one exists.
    date: datetime | None
    # Whether the config fixes the date rather than the races scheduled with the players.
    date_fixed: bool
    # False while the date is a config day no race has given a time yet: the
    # date then stands at noon UTC, and only its day is meant to be shown.
    time_set: bool
    from_: list[str] = Field(default_factory=list, alias="from")
    # How many of the stage's runners go on to the stages that take from it;
    # None for a stage nobody takes from, and for a showcase.
    advance: int | None = None
    races_expected: int
    complete: bool
    # Complete with no match: the stage was left with no more runners than it sends on.
    walkover: bool = False
    modes: list[str]
    races: list[EventStageRaceResponse]
    results: list[EventStageEntryResponse]
    # The same standings over the stage's finished races alone: `results`
    # also scores a running race, its runners still on course provisionally
    # on 0. What a broadcast saying "after N of M races" lists.
    settled_results: list[EventStageEntryResponse]
    field: list[EventFieldSlotResponse]


class EventNextStageResponse(BaseModel):
    key: str
    label: str
    date: datetime
    # As on EventStageResponse.
    time_set: bool


class EventBracketResponse(BaseModel):
    key: str
    label: str
    entry: Literal["all", "newcomers"]
    # This bracket's own current and next evening, computed on its stages
    # alone, so each tab of the page shows its own evening; the detail's
    # top-level fields stay event-wide.
    current_stage_key: str | None
    next_stage: EventNextStageResponse | None


class EventDetailResponse(BaseModel):
    slug: str
    name: str
    partner_name: str | None
    partner_url: str | None
    partner_logo_url: str | None
    starts_at: datetime
    qualifier_ends_at: datetime
    ends_at: datetime
    newcomer_threshold: int
    phase: str
    ladder_final: bool
    draw_locks_at: datetime | None = None
    my_signup: bool
    modes: list[EventMode]
    seeds_per_mode: int
    rules: list[str]
    playoff_rules: list[str]
    facts: list[EventFact] | None
    timeline: list[EventTimelineStopResponse]
    qualifier_races: list[EventQualifierRaceResponse]
    ladder: EventLadderResponse
    qualified: EventQualifiedResponse
    brackets: list[EventBracketResponse]
    stages: list[EventStageResponse]
    # For the cast scenes: the event page never renders them.
    showcases: list[EventStageResponse]
    current_stage_key: str | None
    live_race: RaceResponse | None
    next_stage: EventNextStageResponse | None
    # Caster user id -> language code, for the casters attached to the
    # event's races (``EventConfig.caster_languages`` resolved).
    caster_languages: dict[UUID, str]


class EventLiveRaceResponse(BaseModel):
    """A playoff race running right now, with the slot it fills in its stage."""

    race: RaceResponse
    stage_label: str
    index: int
    races_expected: int


class StageCurrentRaceResponse(BaseModel):
    """The race of a stage or showcase a cast scene shows now (null before any is attached)."""

    race_id: UUID | None
    done: bool


class EventSummaryBracketResponse(BaseModel):
    key: str
    label: str
    # The bracket's qualified runners in seed order; a seat nobody holds is left out.
    qualified: list[UserResponse]
    # The ids of those a complete stage knocked out, in the same order.
    eliminated: list[UUID]
    # The ids of those who withdrew once the draw locked (they keep their seat),
    # in the same order; a forfeit a complete stage knocked out is in both lists.
    forfeited: list[UUID]


class EventSummaryResponse(BaseModel):
    """An event on the bill, as the home page and the navbar show it.

    The phase, the player count and previews under the Open Graph card's rule
    (the ladder orders them, best first), the next stage, the live playoff
    race, the champion once the final is complete, and from the cut until the
    playoffs are over each bracket's qualified runners, the eliminated and the
    forfeits flagged.
    """

    slug: str
    name: str
    partner_name: str | None
    partner_logo_url: str | None
    starts_at: datetime
    qualifier_ends_at: datetime
    ends_at: datetime
    phase: str
    my_signup: bool
    players: int
    player_previews: list[UserResponse]
    next_stage: EventNextStageResponse | None
    live: EventLiveRaceResponse | None
    # During the playoffs, the stages on air (the event page's live zone rule,
    # ``on_air_stage_keys``) shaped as the detail shapes them, save that no
    # entry carries a signature weapon and ``newcomer`` is only read for an
    # event with a newcomers bracket; and the languages of their casters
    # (caster user id -> code): the band gives each match a block. Empty in
    # every other phase.
    on_air_stages: list[EventStageResponse] = []
    caster_languages: dict[UUID, str] = {}
    champion: UserResponse | None
    brackets: list[EventSummaryBracketResponse] = []


class EventUpsertRequest(BaseModel):
    slug: str = Field(min_length=1, max_length=50, pattern=r"^[a-z0-9-]+$")
    name: str = Field(min_length=1, max_length=200)
    partner_name: str | None = Field(default=None, max_length=100)
    partner_url: str | None = Field(default=None, max_length=500)
    partner_logo_url: str | None = Field(default=None, max_length=500)
    starts_at: datetime
    qualifier_ends_at: datetime
    ends_at: datetime
    newcomer_threshold: int = Field(default=5, ge=0, le=100)
    config: EventConfig

    @model_validator(mode="after")
    def _check_dates(self) -> "EventUpsertRequest":
        for field_name in ("starts_at", "qualifier_ends_at", "ends_at"):
            if getattr(self, field_name).tzinfo is None:
                raise ValueError(f"{field_name} must be timezone-aware")
        if not self.starts_at < self.qualifier_ends_at:
            raise ValueError("starts_at must be before qualifier_ends_at")
        # The announcement is the newcomer cut: at or after the opening, the
        # qualifier's own runs would count towards it.
        if self.config.announced_at is not None and self.config.announced_at >= self.starts_at:
            raise ValueError("announced_at must be before starts_at")
        # Brackets date their evenings apart, so the list order says nothing.
        dated = sorted(s.moment for s in self.config.stages if s.moment is not None)
        if dated:
            if self.qualifier_ends_at > dated[0]:
                raise ValueError("qualifier_ends_at must not be after the first dated stage")
            if dated[-1] >= self.ends_at:
                raise ValueError("ends_at must be after the last dated stage")
        elif self.qualifier_ends_at >= self.ends_at:
            raise ValueError("ends_at must be after qualifier_ends_at")
        lock = self.config.draw_locks_at
        if lock is not None:
            if lock < self.qualifier_ends_at:
                raise ValueError("draw_locks_at must not be before qualifier_ends_at")
            if dated and lock > dated[0]:
                raise ValueError("draw_locks_at must not be after the first dated stage")
        return self


class EventRewardItemResponse(BaseModel):
    """One catalog reward a bracket block grants."""

    kind: Literal["badge", "name_template", "phantom_skin"]
    id: str
    name: str


class EventRewardRecipientResponse(BaseModel):
    user: UserResponse
    # The block's ``kind:id`` refs this user already owns.
    owned: list[str]


class EventRewardBlockResponse(BaseModel):
    """One bracket's rewards for one role, and who they would go to."""

    bracket_key: str
    bracket_label: str
    role: Literal["seated", "champion"]
    waiting: (
        Literal["ladder_provisional", "draw_not_locked", "stage_incomplete", "no_champion"] | None
    )
    rewards: list[EventRewardItemResponse]
    # ``kind:id`` refs the catalog refuses: listed, never granted.
    unknown_rewards: list[str]
    recipients: list[EventRewardRecipientResponse]
    banned: list[UserResponse]
    # Recipient x reward pairs not owned yet.
    new_grants: int


class EventRewardsResponse(BaseModel):
    blocks: list[EventRewardBlockResponse]


class EventRewardGrantResponse(BaseModel):
    granted: int
    # The block recomputed after the grant.
    block: EventRewardBlockResponse


class AdminEventResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    slug: str
    name: str
    partner_name: str | None
    partner_url: str | None
    partner_logo_url: str | None
    starts_at: datetime
    qualifier_ends_at: datetime
    ends_at: datetime
    newcomer_threshold: int
    config: dict[str, Any]
    created_at: datetime
    phase: str
    # Set when the stored config no longer validates, so the tab that repairs
    # the document can say what is wrong with it.
    config_error: str | None = None
    attached: dict[str, UUID]


class AttachRaceToEventRequest(BaseModel):
    event_id: UUID | None = None
    slot: str | None = Field(default=None, max_length=50)
