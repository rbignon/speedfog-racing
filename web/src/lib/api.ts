/**
 * REST API client for SpeedFog Racing backend.
 */

const API_BASE = "/api";

// =============================================================================
// Types (matching backend schemas)
// =============================================================================

export interface User {
  id: string;
  twitch_username: string;
  twitch_display_name: string | null;
  twitch_avatar_url: string | null;
  equipped_badge_id?: string | null;
  equipped_name_template_id?: string | null;
  equipped_phantom_skin_id?: string | null;
}

export interface ParticipantPreview extends User {
  placement: number | null;
  status: ParticipantStatus;
  igt_ms: number | null;
  /** The runner's team on a relay race, whose result is the team's. */
  relay_team_name?: string | null;
}

/** Leaderboard layout the in-game overlay starts on (F10 cycles it). */
export type LeaderboardMode = "centered" | "top";

export interface OverlaySettings {
  font_size?: number;
  leaderboard_mode?: LeaderboardMode;
  relay_boss_music?: boolean;
}

export interface AuthUser extends User {
  role: string;
  locale: string | null;
  overlay_settings: OverlaySettings | null;
  feedback_prompted_at: string | null;
  /**
   * Played-run counts (same predicates as the public profile). A user
   * object cached by an older build lacks them until the next refresh, so
   * consumers must treat them as possibly undefined.
   */
  race_count: number;
  daily_count: number;
  training_count: number;
  /** Ban state (absent on a user object cached by an older build). */
  banned_at?: string | null;
  ban_reason?: string | null;
}

export type RaceStatus = "setup" | "running" | "finished";

/** What a race or solo session is for, fixed at creation: an ordinary run,
 * or a ranked speedrun.fog run on a random seed (`speedrun`) or on a chosen
 * one (`set_seed`, a replay). See docs/SPEEDRUN.md. */
export type RunMode = "normal" | "speedrun" | "set_seed";

export interface Race {
  id: string;
  name: string;
  organizer: User;
  status: RaceStatus;
  pool_name: string | null;
  pool_display_name?: string | null;
  is_public: boolean;
  open_registration: boolean;
  max_participants: number | null;
  created_at: string;
  scheduled_at: string | null;
  started_at: string | null;
  /** When the race finished; set on every FINISHED race. */
  finished_at: string | null;
  seeds_released_at: string | null;
  late_join_window_minutes: number | null;
  race_duration_minutes: number | null;
  registration_closes_at: string | null;
  race_ends_at: string | null;
  /** In-game time (ms) a run must finish by; null on a race without one. */
  igt_cutoff_ms: number | null;
  private_dag: boolean;
  deathless: boolean;
  race_items: boolean;
  /** Runners per team on a relay race, null on every other race. */
  relay_team_size?: number | null;
  custom_rules: string | null;
  daily_date: string | null;
  mode: RunMode;
  /** The race drew a seen seed: it counts on no Speedrun board until a
   * reroll. Only list payloads (`RaceResponse`) carry it, not a race's
   * detail. */
  seed_was_seen?: boolean;
  participant_count: number;
  participant_previews: ParticipantPreview[];
  casters: Caster[];
  seed_total_layers?: number | null;
  my_participant_status?: ParticipantStatus | null;
  my_current_layer?: number | null;
  my_igt_ms?: number | null;
  my_death_count?: number | null;
  can_join: boolean;
  my_role: string | null;
  event_id: string | null;
  event_slot: string | null;
}

export interface RaceListResponse {
  races: Race[];
  total?: number | null;
  has_more?: boolean | null;
}

export type ParticipantStatus =
  | "registered"
  | "ready"
  | "playing"
  | "finished"
  | "abandoned"
  | "disqualified";

/** First observation of a game debug flag (cheat detection). */
export interface DebugFlagObservation {
  igt_ms: number;
  node_id: string | null;
  detected_at: string;
}

/** Wire flag name -> first observation. */
export type DebugFlags = Record<string, DebugFlagObservation>;

export interface Participant {
  id: string;
  /** Relay race: the team this runner belongs to (null on every other race). */
  relay_team_id: string | null;
  user: User;
  status: ParticipantStatus;
  current_layer: number;
  igt_ms: number;
  death_count: number;
  color_index: number;
  daily_points?: number | null;
  // Cheat detections, filled only for the race organizer and admins.
  debug_flags?: DebugFlags | null;
  // Disqualification reason, for the runner, the organizer and admins only.
  disqualification_reason?: string | null;
}

export interface Caster {
  id: string;
  user: User;
  is_live: boolean;
  stream_url: string | null;
}

export interface PoolConfig {
  name: string | null;
  type: string | null;
  sort_order: number;
  estimated_duration: string | null;
  description: string | null;
  rules: string | null;
  layers_count: number | null;
  final_tier: number | null;
  starting_runes: number | null;
  starting_upgrades: string[] | null;
  starting_items: string[] | null;
  care_package: boolean | null;
  weapon_upgrade: number | null;
  care_package_items: string[] | null;
  items_randomized: boolean | null;
  auto_upgrade_weapons: boolean | null;
  auto_equip: boolean | null;
  remove_requirements: boolean | null;
  major_boss_ratio: string | null;
  randomize_bosses: string | null;
  difficulty_curve: string | null;
  nerf_gargoyles: boolean | null;
  nerf_malenia: boolean | null;
  allcraft: boolean | null;
  sentry_torch_shop: boolean | null;
}

export interface PendingInvite {
  id: string;
  twitch_username: string;
  created_at: string;
  token: string | null;
}

/** Why a race counts on no Speedrun board (the server's race_unranked_code). */
export type UnrankedCode =
  | "relay"
  | "race_items"
  | "seen_seed"
  | "reset"
  | "rerolled";

/** The team a runner enters on a relay race: an existing one, or a new one. */
export interface RelayTeamChoice {
  relay_team_id?: string;
  create_team?: boolean;
}

/** A team of a relay race as the race page lists it. */
export interface RelayTeam {
  id: string;
  name: string;
  color_index: number;
  placeholder: boolean;
  /** The runner the team starts with; null exactly when it has no member. */
  first_runner_id: string | null;
  member_ids: string[];
  /** The team's own status, as a runner's (a disqualified team is out). */
  status: ParticipantStatus;
}

export interface RaceDetail extends Race {
  /** The category key (`<pool>` or `<pool>@<layers>`), null before a seed. */
  category: string | null;
  seed_number: string | null;
  seed_total_layers: number | null;
  seed_total_nodes: number | null;
  seed_total_paths: number | null;
  participants: Participant[];
  pending_invites: PendingInvite[];
  pool_config: PoolConfig | null;
  /** Why the race's finishers count on no Speedrun board (a seen seed, a
   * community race reset after its start or re-rolled without a seed report),
   * null when they can count. */
  unranked_reason: string | null;
  /** The same reason as a code. */
  unranked_code: UnrankedCode | null;
  /** The slug of the event the race is attached to (`event_id`): clients
   * address events by slug, and no public endpoint resolves an event id. */
  event_slug: string | null;
  /** Runners per team on a relay race, null on every other race. */
  relay_team_size: number | null;
  /** Relay race: whether runners may start a team of their own when they join. */
  relay_runners_create_teams: boolean;
  /** Zones one runner may play on a full team (null on a solo race). */
  relay_cap: number | null;
  relay_teams: RelayTeam[];
}

export interface PoolInfo {
  available: number;
  /** Seeds a normal race may draw too, never a speedrun one. */
  seen: number;
  /** The pool's speedrun floor in force: a speedrun race draws only while
   * `available` is above it. */
  speedrun_floor: number;
  consumed: number;
  discarded: number;
  played_by_user: number | null;
  pool_config: PoolConfig | null;
  /** Seeds of the pool carrying the race items plugin. */
  race_items_available: number;
  /** AVAILABLE plus SEEN seeds carrying the relay block: what a relay race draws. */
  relay_available: number;
}

export type PoolStats = Record<string, PoolInfo>;

export interface AddParticipantResponse {
  participant: Participant | null;
  invite: {
    token: string;
    twitch_username: string;
    race_id: string;
  } | null;
}

export interface ApiError {
  detail: string | unknown[];
}

/**
 * Format an API error's `detail` field for display. FastAPI handler-raised
 * HTTPExceptions send a plain string, but Pydantic validation failures come
 * back as a list of `{loc, msg, type}` objects; render those as
 * "<field path>: <message>" pairs instead of leaking "[object Object]".
 */
export function formatApiErrorDetail(detail: unknown): string {
  if (typeof detail === "string") {
    return detail;
  }
  if (Array.isArray(detail)) {
    const items = detail
      .map((item) => {
        if (item && typeof item === "object" && "msg" in item) {
          const rec = item as { loc?: unknown; msg?: unknown };
          const msg = typeof rec.msg === "string" ? rec.msg : String(rec.msg);
          const loc = Array.isArray(rec.loc)
            ? rec.loc.filter((part) => part !== "body").join(".")
            : "";
          return loc ? `${loc}: ${msg}` : msg;
        }
        return null;
      })
      .filter((item): item is string => item !== null);
    if (items.length > 0) {
      return items.join("; ");
    }
  }
  return "Unknown error";
}

// =============================================================================
// Token management
// =============================================================================

const TOKEN_KEY = "speedfog_token";
const USER_KEY = "speedfog_user";

export function getStoredToken(): string | null {
  if (typeof localStorage === "undefined") return null;
  return localStorage.getItem(TOKEN_KEY);
}

export function setStoredToken(token: string): void {
  if (typeof localStorage === "undefined") return;
  localStorage.setItem(TOKEN_KEY, token);
}

export function clearStoredToken(): void {
  if (typeof localStorage === "undefined") return;
  localStorage.removeItem(TOKEN_KEY);
  localStorage.removeItem(USER_KEY);
}

export function getStoredUser(): AuthUser | null {
  if (typeof localStorage === "undefined") return null;
  const raw = localStorage.getItem(USER_KEY);
  if (!raw) return null;
  try {
    const parsed = JSON.parse(raw);
    if (
      !parsed ||
      typeof parsed.id !== "string" ||
      typeof parsed.twitch_username !== "string"
    ) {
      localStorage.removeItem(USER_KEY);
      return null;
    }
    return parsed as AuthUser;
  } catch {
    localStorage.removeItem(USER_KEY);
    return null;
  }
}

export function setStoredUser(user: AuthUser): void {
  if (typeof localStorage === "undefined") return;
  localStorage.setItem(USER_KEY, JSON.stringify(user));
}

// =============================================================================
// HTTP helpers
// =============================================================================

function getAuthHeaders(): HeadersInit {
  const token = getStoredToken();
  if (token) {
    return { Authorization: `Bearer ${token}` };
  }
  return {};
}

async function handleResponse<T>(response: Response): Promise<T> {
  if (!response.ok) {
    const error: ApiError = await response
      .json()
      .catch(() => ({ detail: "Unknown error" }));
    throw new Error(formatApiErrorDetail(error.detail));
  }
  return response.json();
}

/** `fetch` options for a POST that sends `body` as JSON when there is one
 * (the relay team choice is optional on the join routes). */
function jsonBodyInit(body?: object): RequestInit {
  return body
    ? {
        headers: { ...getAuthHeaders(), "Content-Type": "application/json" },
        body: JSON.stringify(body),
      }
    : { headers: getAuthHeaders() };
}

// =============================================================================
// API functions
// =============================================================================

/**
 * Fetch list of races, optionally filtered by status and mode (each a
 * comma-separated list).
 */
export async function fetchRaces(
  status?: string,
  mode?: string,
): Promise<Race[]> {
  const params = new URLSearchParams();
  if (status) params.set("status", status);
  if (mode) params.set("mode", mode);
  const query = params.toString();
  const url = query ? `${API_BASE}/races?${query}` : `${API_BASE}/races`;

  const response = await fetch(url, {
    headers: getAuthHeaders(),
  });

  const data = await handleResponse<RaceListResponse>(response);
  return data.races;
}

/**
 * Fetch list of races with pagination support, optionally filtered by mode
 * (a comma-separated list).
 */
export async function fetchRacesPaginated(
  status: string,
  offset: number,
  limit: number,
  mode?: string,
): Promise<RaceListResponse> {
  const params = new URLSearchParams({
    status,
    offset: String(offset),
    limit: String(limit),
  });
  if (mode) params.set("mode", mode);
  const response = await fetch(`${API_BASE}/races?${params}`, {
    headers: getAuthHeaders(),
  });
  return handleResponse<RaceListResponse>(response);
}

/**
 * Fetch open-registration races the current user can join.
 * Requires authentication.
 */
export async function fetchJoinableRaces(): Promise<Race[]> {
  const response = await fetch(`${API_BASE}/races/joinable`, {
    headers: getAuthHeaders(),
  });
  const data = await handleResponse<RaceListResponse>(response);
  return data.races;
}

export interface DailyPodiumEntry {
  placement: number;
  twitch_username: string;
  twitch_display_name: string | null;
  twitch_avatar_url: string | null;
  igt_ms: number;
}

export interface DailyMyResult {
  status: ParticipantStatus;
  placement: number | null;
  total_starters: number;
  igt_ms: number | null;
  death_count: number;
  qualifies: boolean;
}

export type DailyWeekDayState = "missing_past" | "past" | "today" | "future";

export interface DailyWeekDay {
  weekday: number;
  date: string;
  state: DailyWeekDayState;
  pool_name: string | null;
  pool_display_name: string | null;
  race_id: string | null;
  started_at: string | null;
  ends_at: string | null;
  starters_count: number;
  participants_count: number;
  podium: DailyPodiumEntry[];
  my_result: DailyMyResult | null;
  freeze_protected: boolean;
  deathless: boolean;
}

export interface WeeklyLeaderboardUser {
  id: string;
  twitch_username: string;
  twitch_display_name: string | null;
  twitch_avatar_url: string | null;
  equipped_badge_id: string | null;
  equipped_name_template_id: string | null;
  equipped_phantom_skin_id: string | null;
}

export interface WinnerSummary {
  user: WeeklyLeaderboardUser;
  total_points: number;
}

export interface WeeklyLeaderboardEntry {
  rank: number;
  user: WeeklyLeaderboardUser;
  total_points: number;
  dailies_played: number;
  total_deaths: number;
  weapon_combos: { ids: number[]; ticks: number }[];
}

export interface WeeklyLeaderboardResponse {
  week_starting: string; // ISO date
  week_ending: string; // ISO date
  dailies_total: number;
  entries: WeeklyLeaderboardEntry[];
}

export interface DailyWeekResponse {
  week_start: string;
  today: string;
  days: DailyWeekDay[];
  has_earlier: boolean;
  my_streak: UserDailyStreakStats | null;
  winners: WinnerSummary[] | null;
}

// --- Events ---------------------------------------------------------------

export type EventPhase =
  | "upcoming"
  | "qualifier"
  | "cut"
  | "playoffs"
  | "finished";

export interface EventMode {
  key: string;
  label: string;
}

/** One tile of the event page's format block: a title over one line per entry. */
export interface EventFact {
  title: string;
  lines: string[];
}

export interface EventTimelineStop {
  key: string;
  label: string;
  date: string;
  kind:
    | "announce"
    | "open"
    | "cut"
    | "playoffs"
    | "round"
    | "quarter"
    | "semi"
    | "final";
}

export interface EventMyResult {
  status: "not_played" | "joined" | "playing" | "done";
  /** False for an abandoned run: still scored below the finishers, shown as DNF. */
  finished: boolean;
  rank: number | null;
  igt_ms: number | null;
  points: number | null;
  provisional: boolean;
}

export interface EventQualifierRace {
  slot: string;
  mode: string;
  index: number;
  race: Race;
  closes_at: string | null;
  my_result: EventMyResult | null;
}

export interface EventLadderEntry {
  rank: number | null;
  user: User;
  newcomer: boolean;
  /** Struck from the ranking: withdrew before the draw locked. */
  withdrawn: boolean;
  /** Withdrew after the lock: rank and seat kept. */
  forfeited: boolean;
  mode_points: Record<string, number | null>;
  total: number | null;
  modes_scored: number;
  igt_total: number;
  provisional: boolean;
}

export interface EventLadder {
  provisional: boolean;
  entered: number;
  ranked_count: number;
  /** Signed-up runners listed without a run; zero once the event can no longer be joined. */
  signed_up: number;
  entries: EventLadderEntry[];
}

export interface EventQualifiedSlot {
  seed: number | null;
  user: User | null;
  newcomer: boolean;
  note: string | null;
}

export interface EventQualifiedGroup {
  stage_key: string;
  label: string;
  entries: EventQualifiedSlot[];
}

export interface EventQualified {
  provisional: boolean;
  groups: EventQualifiedGroup[];
}

export interface EventStageRace {
  slot: string;
  index: number;
  race: Race;
  // This race's own playoff points, user id -> points (mirrors
  // EventStageRaceResponse): empty until someone finishes, then the whole
  // field is keyed, with everyone not yet finished provisionally on 0.
  // Gate display on the runner's own status, never on key presence.
  points: Record<string, number>;
  /** A running race's whole field in the race page's live order, each
   * runner with the layer it stands on; never capped, unlike the race's
   * previews; empty once the race is no longer running. */
  live: (ParticipantPreview & { current_layer: number })[];
}

export interface EventStageEntry {
  user: User;
  newcomer: boolean;
  points: number;
  igt_total: number;
  advances: boolean;
  /** The weapon carried the longest over every event race the runner entered. */
  signature_weapon: { id: number; name: string } | null;
}

export interface EventFieldSlot {
  user: User | null;
  label: string;
  /** Withdrew after the lock: the seat stays theirs, nobody replaces them. */
  forfeited: boolean;
  /** A fed seat: the stage it comes from and the place it takes there; null on a seeded seat. */
  source: string | null;
  place: number | null;
}

export interface EventStage {
  key: string;
  label: string;
  kind: "round" | "quarter" | "semi" | "final";
  /** The key of the bracket holding the stage; null for a showcase. */
  bracket: string | null;
  /**
   * The config's datetime, else the earliest of the stage's races, else the
   * config's day at noon UTC; null until one exists.
   */
  date: string | null;
  /** Whether the config fixes the date, rather than the races scheduled with the players. */
  date_fixed: boolean;
  /**
   * False while the date is a config day no race has given a time yet: the
   * date then stands at noon UTC, and only its day is meant to be shown.
   */
  time_set: boolean;
  /** The stages this one takes its runners from (empty for a seeded stage). */
  from: string[];
  /** How many of its runners go on to the stages that take from it; null for
   * a stage nobody takes from (and for a showcase). */
  advance: number | null;
  races_expected: number;
  complete: boolean;
  /** Complete without a match: no more runners than it sends on. */
  walkover: boolean;
  modes: string[];
  races: EventStageRace[];
  results: EventStageEntry[];
  /** The same standings over the finished races alone: `results` also
   * scores a running race, its runners still on course provisionally on 0.
   * What the talk scene lists under "After N of M races". */
  settled_results: EventStageEntry[];
  field: EventFieldSlot[];
}

/** An evening outside the bracket, scored like a stage for the talk scene;
 * the event page never renders it. Its field is whoever races it. */
export interface EventShowcase extends Omit<EventStage, "kind"> {
  kind: "showcase";
}

export interface EventNextStage {
  key: string;
  label: string;
  date: string;
  /** As on EventStage. */
  time_set: boolean;
}

/** A chain of stages drawing its runners from one pool of the ladder. */
export interface EventBracket {
  key: string;
  label: string;
  /** Who the bracket's pool holds: every ranked runner, or the newcomers. */
  entry: "all" | "newcomers";
  /** The stage of this bracket being played, during the playoffs. */
  current_stage_key: string | null;
  /** This bracket's next evening that can honestly be announced. */
  next_stage: EventNextStage | null;
}

export interface EventDetail {
  slug: string;
  name: string;
  partner_name: string | null;
  partner_url: string | null;
  partner_logo_url: string | null;
  starts_at: string;
  qualifier_ends_at: string;
  ends_at: string;
  newcomer_threshold: number;
  phase: EventPhase;
  ladder_final: boolean;
  /** The end of the redraws; null when every withdrawal redraws. */
  draw_locks_at: string | null;
  my_signup: boolean;
  modes: EventMode[];
  seeds_per_mode: number;
  rules: string[];
  playoff_rules: string[];
  facts: EventFact[] | null;
  timeline: EventTimelineStop[];
  qualifier_races: EventQualifierRace[];
  ladder: EventLadder;
  qualified: EventQualified;
  brackets: EventBracket[];
  stages: EventStage[];
  showcases: EventShowcase[];
  current_stage_key: string | null;
  live_race: Race | null;
  next_stage: EventNextStage | null;
  /**
   * Caster user id -> language code ("EN", "FR"), for the casters attached to
   * the event's races. Absent from an older server's payload (a deploy uploads
   * the page before restarting the server), so consumers default it.
   */
  caster_languages?: Record<string, string>;
}

/** A playoff race running right now, with the slot it fills in its stage. */
export interface EventLiveRace {
  race: Race;
  stage_label: string;
  index: number;
  races_expected: number;
}

/**
 * An event on the bill, as the home page band and the navbar show it: what
 * the detail computes without the ladder.
 */
export interface EventSummary {
  slug: string;
  name: string;
  partner_name: string | null;
  partner_logo_url: string | null;
  starts_at: string;
  qualifier_ends_at: string;
  ends_at: string;
  phase: EventPhase;
  my_signup: boolean;
  /** Runners plus signups; zero while an upcoming event has too few to advertise. */
  players: number;
  /** The first of them, the ladder's best first; the count carries the rest. */
  player_previews: User[];
  next_stage: EventNextStage | null;
  live: EventLiveRace | null;
  champion: User | null;
  /** From the cut until the playoffs are over, each bracket's qualified runners in seed order. */
  brackets: EventSummaryBracket[];
  /**
   * During the playoffs, the stages on air (the live zone's rule), shaped as
   * the detail's `stages`, and their casters' languages (user id -> code).
   * Absent from an older server's payload, so consumers default them.
   */
  on_air_stages?: EventStage[];
  caster_languages?: Record<string, string>;
}

/** A bracket on the home band: its label and the runners it seats. */
export interface EventSummaryBracket {
  key: string;
  label: string;
  qualified: User[];
  /** The ids of the qualified a complete stage knocked out, in seed order. */
  eliminated: string[];
  /** The ids of the qualified who withdrew once the draw locked, in seed order. */
  forfeited: string[];
}

/** One catalog reward an event bracket block grants. */
export interface EventRewardItem {
  kind: "badge" | "name_template" | "phantom_skin";
  id: string;
  name: string;
}

export interface EventRewardRecipient {
  user: User;
  /** The block's `kind:id` refs this user already owns. */
  owned: string[];
}

/** One bracket's rewards for one role, and who they would go to. */
export interface EventRewardBlock {
  bracket_key: string;
  bracket_label: string;
  role: "seated" | "champion";
  waiting:
    | "ladder_provisional"
    | "draw_not_locked"
    | "stage_incomplete"
    | "no_champion"
    | null;
  rewards: EventRewardItem[];
  /** `kind:id` refs the catalog refuses: listed, never granted. */
  unknown_rewards: string[];
  recipients: EventRewardRecipient[];
  banned: User[];
  /** Recipient x reward pairs not owned yet. */
  new_grants: number;
}

export interface EventRewards {
  blocks: EventRewardBlock[];
}

export interface EventRewardGrant {
  granted: number;
  /** The block recomputed after the grant. */
  block: EventRewardBlock;
}

export interface AdminEvent {
  id: string;
  slug: string;
  name: string;
  partner_name: string | null;
  partner_url: string | null;
  partner_logo_url: string | null;
  starts_at: string;
  qualifier_ends_at: string;
  ends_at: string;
  newcomer_threshold: number;
  config: Record<string, unknown>;
  created_at: string;
  phase: EventPhase;
  /** Why the stored document fails validation, null while it passes. */
  config_error: string | null;
  attached: Record<string, string>;
}

/**
 * Fetch the seven-cell weekly grid (Monday through Sunday in ISO order)
 * for the home page and dashboard.
 */
export async function fetchDailyWeek(
  date?: string,
  customFetch: typeof fetch = fetch,
): Promise<DailyWeekResponse> {
  const url = date
    ? `${API_BASE}/daily/week?date=${encodeURIComponent(date)}`
    : `${API_BASE}/daily/week`;
  const response = await customFetch(url, {
    headers: getAuthHeaders(),
  });
  return handleResponse<DailyWeekResponse>(response);
}

/**
 * Fetch the weekly leaderboard for the week that contains the given date
 * (YYYY-MM-DD). Returns ranked entries with per-daily points totals.
 */
export async function fetchWeeklyLeaderboard(
  date: string,
  customFetch: typeof fetch = fetch,
): Promise<WeeklyLeaderboardResponse> {
  const response = await customFetch(
    `${API_BASE}/daily/week/leaderboard?date=${encodeURIComponent(date)}`,
    {
      headers: getAuthHeaders(),
    },
  );
  return handleResponse<WeeklyLeaderboardResponse>(response);
}

/**
 * Fetch the running Daily Seed for the current UTC rotation day.
 * 404 when no daily is active.
 *
 * Returns the ``Race`` summary shape (with ``participant_previews`` and the
 * ``my_*`` fields scoped to the current user). Surfaces that need the full
 * detail (e.g. the dedicated daily page) call ``fetchDailyByDate`` instead.
 */
export async function fetchTodayDaily(
  customFetch: typeof fetch = fetch,
): Promise<Race> {
  const response = await customFetch(`${API_BASE}/daily/today`, {
    headers: getAuthHeaders(),
  });
  return handleResponse<Race>(response);
}

/**
 * Fetch a Daily Seed by its rotation date (YYYY-MM-DD).
 */
export async function fetchDailyByDate(
  date: string,
  customFetch: typeof fetch = fetch,
): Promise<RaceDetail> {
  const response = await customFetch(`${API_BASE}/daily/${date}`, {
    headers: getAuthHeaders(),
  });
  return handleResponse<RaceDetail>(response);
}

/**
 * Fetch the most recent past Daily Seeds (excluding today).
 */
export async function fetchRecentDailies(
  limit = 7,
  customFetch: typeof fetch = fetch,
): Promise<Race[]> {
  const response = await customFetch(
    `${API_BASE}/daily/recent?limit=${limit}`,
    {
      headers: getAuthHeaders(),
    },
  );
  const data = await handleResponse<RaceListResponse>(response);
  return data.races;
}

/**
 * Fetch current authenticated user.
 * Returns null if not authenticated or token is invalid.
 */
export async function fetchCurrentUser(): Promise<AuthUser | null> {
  const token = getStoredToken();
  if (!token) return null;

  let url = `${API_BASE}/auth/me`;
  try {
    const tz = Intl.DateTimeFormat().resolvedOptions().timeZone;
    if (tz) {
      url += `?timezone=${encodeURIComponent(tz)}`;
    }
  } catch {
    // Intl API unavailable, proceed without timezone
  }

  const response = await fetch(url, {
    headers: getAuthHeaders(),
  });

  if (response.status === 401) {
    clearStoredToken();
    return null;
  }

  return await handleResponse<AuthUser>(response);
}

/**
 * Exchange an ephemeral auth code for an API token.
 * Called after the OAuth redirect with ?code=... in the URL.
 */
export async function exchangeAuthCode(code: string): Promise<string> {
  const response = await fetch(`${API_BASE}/auth/exchange`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ code }),
  });
  const data = await handleResponse<{ token: string }>(response);
  return data.token;
}

/**
 * Get the Twitch OAuth login URL.
 * Redirects to /auth/callback after successful authentication.
 */
export function getTwitchLoginUrl(): string {
  if (typeof window === "undefined") return "#";
  const callbackUrl = `${window.location.origin}/auth/callback`;
  const lang = navigator.language?.split("-")[0] || "en";
  return `${API_BASE}/auth/twitch?redirect_url=${encodeURIComponent(callbackUrl)}&locale=${encodeURIComponent(lang)}`;
}

/**
 * Fetch a single race with full details.
 */
export async function fetchRace(
  id: string,
  customFetch: typeof fetch = fetch,
): Promise<RaceDetail> {
  const response = await customFetch(`${API_BASE}/races/${id}`, {
    headers: getAuthHeaders(),
  });
  return handleResponse<RaceDetail>(response);
}

/** A relay race member's level data (`GET /races/{id}/relay-roster`): the
 * figures their profile shows, for the cast's Teams scene. */
export interface RelayRosterMember {
  participant_id: string;
  relay_team_id: string;
  user: User;
  race_count: number;
  /** Best finished IGT in the race's pool, races and training merged. */
  pool_best_ms: number | null;
  pool_runs: number;
  trait: string | null;
  trait_description: string | null;
}

export interface RelayRoster {
  pool_name: string | null;
  members: RelayRosterMember[];
}

/** Every member of a relay race with their level data. */
export async function fetchRelayRoster(
  raceId: string,
  customFetch: typeof fetch = fetch,
): Promise<RelayRoster> {
  const response = await customFetch(
    `${API_BASE}/races/${raceId}/relay-roster`,
  );
  return handleResponse<RelayRoster>(response);
}

/**
 * Fetch pool statistics (available/consumed seeds per pool).
 */
export async function fetchPoolStats(): Promise<PoolStats> {
  const response = await fetch(`${API_BASE}/pools?type=race`, {
    headers: getAuthHeaders(),
  });
  return handleResponse<PoolStats>(response);
}

/**
 * Create a new race.
 */
export async function createRace(
  name: string,
  poolName: string = "standard",
  organizerParticipates: boolean = false,
  config: Record<string, unknown> = {},
  scheduledAt: string | null = null,
  isPublic: boolean = true,
  openRegistration: boolean = false,
  maxParticipants: number | null = null,
  lateJoinWindowMinutes: number | null = null,
  raceDurationMinutes: number | null = null,
  privateDag: boolean = false,
  customRules: string | null = null,
  deathless: boolean = false,
  // Fixed at creation. A `set_seed` race names its played `seed` and takes
  // its pool from it; the other modes draw from `poolName`.
  mode: RunMode = "normal",
  seed: string | null = null,
  raceItems: boolean = false,
  // Runners per team (2 to 6) makes a relay race; null is a solo race.
  relayTeamSize: number | null = null,
): Promise<Race> {
  const response = await fetch(`${API_BASE}/races`, {
    method: "POST",
    headers: {
      ...getAuthHeaders(),
      "Content-Type": "application/json",
    },
    body: JSON.stringify({
      name,
      pool_name: poolName,
      organizer_participates: organizerParticipates,
      config,
      scheduled_at: scheduledAt,
      is_public: isPublic,
      open_registration: openRegistration,
      max_participants: maxParticipants,
      late_join_window_minutes: lateJoinWindowMinutes,
      race_duration_minutes: raceDurationMinutes,
      private_dag: privateDag,
      custom_rules: customRules,
      deathless,
      mode,
      seed,
      race_items: raceItems,
      relay_team_size: relayTeamSize,
    }),
  });
  return handleResponse<Race>(response);
}

/**
 * Update race properties (PATCH). Organizer only.
 */
export async function updateRace(
  raceId: string,
  data: {
    name?: string;
    scheduled_at?: string | null;
    is_public?: boolean;
    open_registration?: boolean;
    max_participants?: number | null;
    late_join_window_minutes?: number | null;
    race_duration_minutes?: number | null;
    private_dag?: boolean;
    deathless?: boolean;
    race_items?: boolean;
    custom_rules?: string | null;
    /** Relay race in setup: whether runners may start teams of their own. */
    relay_runners_create_teams?: boolean;
    /** Relay race in setup: the team size, 2 to 6, not below the largest team. */
    relay_team_size?: number;
  },
): Promise<Race> {
  const response = await fetch(`${API_BASE}/races/${raceId}`, {
    method: "PATCH",
    headers: {
      ...getAuthHeaders(),
      "Content-Type": "application/json",
    },
    body: JSON.stringify(data),
  });
  return handleResponse<Race>(response);
}

/**
 * Add a participant to a race by Twitch username.
 */
export async function addParticipant(
  raceId: string,
  twitchUsername: string,
  choice: RelayTeamChoice = {},
): Promise<AddParticipantResponse> {
  const response = await fetch(`${API_BASE}/races/${raceId}/participants`, {
    method: "POST",
    headers: {
      ...getAuthHeaders(),
      "Content-Type": "application/json",
    },
    body: JSON.stringify({ twitch_username: twitchUsername, ...choice }),
  });
  return handleResponse<AddParticipantResponse>(response);
}

/**
 * Remove a participant from a race.
 */
export async function removeParticipant(
  raceId: string,
  participantId: string,
): Promise<void> {
  const response = await fetch(
    `${API_BASE}/races/${raceId}/participants/${participantId}`,
    {
      method: "DELETE",
      headers: getAuthHeaders(),
    },
  );
  if (!response.ok) {
    const error: ApiError = await response
      .json()
      .catch(() => ({ detail: "Unknown error" }));
    throw new Error(formatApiErrorDetail(error.detail));
  }
}

/**
 * Self-register as a participant in an open-registration race.
 */
export async function joinRace(
  raceId: string,
  choice?: RelayTeamChoice,
): Promise<Participant> {
  const response = await fetch(`${API_BASE}/races/${raceId}/join`, {
    method: "POST",
    ...jsonBodyInit(choice),
  });
  return handleResponse<Participant>(response);
}

/**
 * Disqualify a participant (race organizer or admin). On a relay race,
 * `scope` picks the runner alone or the whole team (the server's default).
 */
export async function disqualifyParticipant(
  raceId: string,
  participantId: string,
  reason: string,
  scope?: "runner" | "team",
): Promise<RaceDetail> {
  const response = await fetch(
    `${API_BASE}/races/${raceId}/participants/${participantId}/disqualify`,
    {
      method: "POST",
      headers: { ...getAuthHeaders(), "Content-Type": "application/json" },
      body: JSON.stringify(scope ? { reason, scope } : { reason }),
    },
  );
  return handleResponse<RaceDetail>(response);
}

/**
 * Cancel a disqualification (race organizer or admin).
 */
export async function cancelDisqualification(
  raceId: string,
  participantId: string,
): Promise<RaceDetail> {
  const response = await fetch(
    `${API_BASE}/races/${raceId}/participants/${participantId}/disqualify`,
    { method: "DELETE", headers: getAuthHeaders() },
  );
  return handleResponse<RaceDetail>(response);
}

/**
 * Self-remove from a race during setup.
 */
export async function leaveRace(raceId: string): Promise<void> {
  const response = await fetch(`${API_BASE}/races/${raceId}/leave`, {
    method: "POST",
    headers: getAuthHeaders(),
  });
  if (!response.ok) {
    const error: ApiError = await response
      .json()
      .catch(() => ({ detail: "Unknown error" }));
    throw new Error(formatApiErrorDetail(error.detail));
  }
}

/**
 * Self-register as a caster for a race.
 */
export async function castJoin(raceId: string): Promise<RaceDetail> {
  const response = await fetch(`${API_BASE}/races/${raceId}/cast-join`, {
    method: "POST",
    headers: getAuthHeaders(),
  });
  return handleResponse<RaceDetail>(response);
}

/**
 * Self-remove as a caster from a race.
 */
export async function castLeave(raceId: string): Promise<RaceDetail> {
  const response = await fetch(`${API_BASE}/races/${raceId}/cast-leave`, {
    method: "POST",
    headers: getAuthHeaders(),
  });
  return handleResponse<RaceDetail>(response);
}

/**
 * Start a race immediately.
 */
export async function startRace(raceId: string): Promise<Race> {
  const response = await fetch(`${API_BASE}/races/${raceId}/start`, {
    method: "POST",
    headers: getAuthHeaders(),
  });
  return handleResponse<Race>(response);
}

/**
 * Re-roll the seed for a SETUP race, optionally reporting it as buggy.
 */
export async function rerollSeed(
  raceId: string,
  reportBuggy?: boolean,
  reportReason?: string,
): Promise<RaceDetail> {
  const body =
    reportBuggy != null && reportBuggy
      ? { report_buggy: true, report_reason: reportReason || null }
      : undefined;
  const response = await fetch(`${API_BASE}/races/${raceId}/reroll-seed`, {
    method: "POST",
    headers: {
      ...getAuthHeaders(),
      ...(body ? { "Content-Type": "application/json" } : {}),
    },
    body: body ? JSON.stringify(body) : undefined,
  });
  return handleResponse<RaceDetail>(response);
}

/**
 * Release seeds for a SETUP race. Organizer only.
 */
export async function releaseSeeds(raceId: string): Promise<RaceDetail> {
  const response = await fetch(`${API_BASE}/races/${raceId}/release-seeds`, {
    method: "POST",
    headers: getAuthHeaders(),
  });
  return handleResponse<RaceDetail>(response);
}

/**
 * Reset a race back to SETUP status, clearing all participant progress.
 */
export async function resetRace(raceId: string): Promise<Race> {
  const response = await fetch(`${API_BASE}/races/${raceId}/reset`, {
    method: "POST",
    headers: getAuthHeaders(),
  });
  return handleResponse<Race>(response);
}

/**
 * Force finish a running race.
 */
export async function finishRace(raceId: string): Promise<Race> {
  const response = await fetch(`${API_BASE}/races/${raceId}/finish`, {
    method: "POST",
    headers: getAuthHeaders(),
  });
  return handleResponse<Race>(response);
}

/**
 * Abandon a running race as a participant.
 */
export async function abandonRace(raceId: string): Promise<Race> {
  const response = await fetch(`${API_BASE}/races/${raceId}/abandon`, {
    method: "POST",
    headers: getAuthHeaders(),
  });
  return handleResponse<Race>(response);
}

// Relay teams (setup only). Each route answers with the race, except delete.

/** Add a team: the organizer's is an empty placeholder, a runner's is one they join. */
export async function createRelayTeam(
  raceId: string,
  name: string | null,
): Promise<RaceDetail> {
  const response = await fetch(`${API_BASE}/races/${raceId}/relay-teams`, {
    method: "POST",
    ...jsonBodyInit({ name }),
  });
  return handleResponse<RaceDetail>(response);
}

/** Rename a team or choose its first runner (its members and the organizer). */
export async function updateRelayTeam(
  raceId: string,
  teamId: string,
  patch: { name?: string; first_runner_id?: string },
): Promise<RaceDetail> {
  const response = await fetch(
    `${API_BASE}/races/${raceId}/relay-teams/${teamId}`,
    { method: "PATCH", ...jsonBodyInit(patch) },
  );
  return handleResponse<RaceDetail>(response);
}

/** Delete an empty team (organizer). */
export async function deleteRelayTeam(
  raceId: string,
  teamId: string,
): Promise<void> {
  const response = await fetch(
    `${API_BASE}/races/${raceId}/relay-teams/${teamId}`,
    { method: "DELETE", headers: getAuthHeaders() },
  );
  if (!response.ok) {
    const error: ApiError = await response
      .json()
      .catch(() => ({ detail: "Unknown error" }));
    throw new Error(formatApiErrorDetail(error.detail));
  }
}

/** Join the race into this team, or move there from another team. */
export async function joinRelayTeam(
  raceId: string,
  teamId: string,
): Promise<RaceDetail> {
  const response = await fetch(
    `${API_BASE}/races/${raceId}/relay-teams/${teamId}/join`,
    { method: "POST", headers: getAuthHeaders() },
  );
  return handleResponse<RaceDetail>(response);
}

/** Move a runner to another team (organizer). */
export async function moveRelayParticipant(
  raceId: string,
  participantId: string,
  teamId: string,
): Promise<RaceDetail> {
  const response = await fetch(
    `${API_BASE}/races/${raceId}/participants/${participantId}/relay-team`,
    { method: "POST", ...jsonBodyInit({ team_id: teamId }) },
  );
  return handleResponse<RaceDetail>(response);
}

/**
 * Delete a race and all associated data.
 */
export async function deleteRace(raceId: string): Promise<void> {
  const response = await fetch(`${API_BASE}/races/${raceId}`, {
    method: "DELETE",
    headers: getAuthHeaders(),
  });
  if (!response.ok) {
    const error = await response
      .json()
      .catch(() => ({ detail: "Unknown error" }));
    throw new Error(formatApiErrorDetail(error.detail));
  }
}

// =============================================================================
// Invite API
// =============================================================================

export interface InviteInfo {
  token: string;
  race_name: string;
  organizer_name: string;
  race_status: RaceStatus;
  race_mode: RunMode;
  twitch_username: string;
  race_id: string;
  /** Relay race: runners per team (null on every other race) and the teams
   * the invitee picks from. */
  relay_team_size: number | null;
  relay_runners_create_teams: boolean;
  relay_teams: RelayTeam[];
}

export interface AcceptInviteResponse {
  participant: Participant;
  race_id: string;
}

/**
 * Get public information about an invite.
 */
export async function getInvite(
  token: string,
  customFetch: typeof fetch = fetch,
): Promise<InviteInfo> {
  const response = await customFetch(`${API_BASE}/invite/${token}`);
  return handleResponse<InviteInfo>(response);
}

/**
 * Accept an invite and become a participant.
 */
export async function acceptInvite(
  token: string,
  choice?: RelayTeamChoice,
): Promise<AcceptInviteResponse> {
  const response = await fetch(`${API_BASE}/invite/${token}/accept`, {
    method: "POST",
    ...jsonBodyInit(choice),
  });
  return handleResponse<AcceptInviteResponse>(response);
}

/**
 * Revoke a pending invite.
 */
export async function deleteInvite(
  raceId: string,
  inviteId: string,
): Promise<void> {
  const response = await fetch(
    `${API_BASE}/races/${raceId}/invites/${inviteId}`,
    {
      method: "DELETE",
      headers: getAuthHeaders(),
    },
  );
  if (!response.ok) {
    const error: ApiError = await response
      .json()
      .catch(() => ({ detail: "Unknown error" }));
    throw new Error(formatApiErrorDetail(error.detail));
  }
}

// =============================================================================
// Caster API
// =============================================================================

/**
 * Add a caster to a race by Twitch username.
 */
export async function addCaster(
  raceId: string,
  twitchUsername: string,
): Promise<Caster> {
  const response = await fetch(`${API_BASE}/races/${raceId}/casters`, {
    method: "POST",
    headers: {
      ...getAuthHeaders(),
      "Content-Type": "application/json",
    },
    body: JSON.stringify({ twitch_username: twitchUsername }),
  });
  return handleResponse<Caster>(response);
}

/**
 * Remove a caster from a race.
 */
export async function removeCaster(
  raceId: string,
  casterId: string,
): Promise<void> {
  const response = await fetch(
    `${API_BASE}/races/${raceId}/casters/${casterId}`,
    {
      method: "DELETE",
      headers: getAuthHeaders(),
    },
  );
  if (!response.ok) {
    const error: ApiError = await response
      .json()
      .catch(() => ({ detail: "Unknown error" }));
    throw new Error(formatApiErrorDetail(error.detail));
  }
}

// =============================================================================
// User API
// =============================================================================

/**
 * Search users by Twitch username or display name (prefix match).
 */
export async function searchUsers(query: string): Promise<User[]> {
  const response = await fetch(
    `${API_BASE}/users/search?q=${encodeURIComponent(query)}`,
    {
      headers: getAuthHeaders(),
    },
  );
  return handleResponse<User[]>(response);
}

/**
 * Fetch races where the current user is organizer or participant.
 *
 * ``status`` is an optional comma-separated list of ``RaceStatus`` values
 * (e.g. ``"setup,running"``) handled server-side.
 */
export async function fetchMyRaces(status?: string): Promise<Race[]> {
  const url = status
    ? `${API_BASE}/users/me/races?status=${encodeURIComponent(status)}`
    : `${API_BASE}/users/me/races`;
  const response = await fetch(url, {
    headers: getAuthHeaders(),
  });
  const data = await handleResponse<RaceListResponse>(response);
  return data.races;
}

/**
 * Fetch a user's public profile by Twitch username.
 */
export async function fetchUserProfile(
  username: string,
  customFetch: typeof fetch = fetch,
): Promise<UserProfile> {
  const response = await customFetch(
    `${API_BASE}/users/${encodeURIComponent(username)}`,
  );
  if (!response.ok)
    throw new Error(`Failed to fetch profile: ${response.status}`);
  return response.json();
}

/**
 * Fetch a user's activity timeline.
 */
export async function fetchUserActivity(
  username: string,
  offset = 0,
  limit = 20,
): Promise<ActivityTimeline> {
  const response = await fetch(
    `${API_BASE}/users/${encodeURIComponent(username)}/activity?offset=${offset}&limit=${limit}`,
  );
  if (!response.ok)
    throw new Error(`Failed to fetch activity: ${response.status}`);
  return response.json();
}

/**
 * Fetch per-pool aggregated stats for a user.
 */
export async function fetchUserPoolStats(
  username: string,
): Promise<UserPoolStats> {
  const response = await fetch(
    `${API_BASE}/users/${encodeURIComponent(username)}/pool-stats`,
  );
  if (!response.ok)
    throw new Error(`Failed to fetch pool stats: ${response.status}`);
  return response.json();
}

// =============================================================================
// i18n / Locale API
// =============================================================================

export interface LocaleInfo {
  code: string;
  name: string;
}

/**
 * Fetch available locales (public, no auth).
 */
export async function fetchLocales(): Promise<LocaleInfo[]> {
  const response = await fetch(`${API_BASE}/i18n/locales`);
  return handleResponse<LocaleInfo[]>(response);
}

/**
 * Update the current user's locale preference.
 */
export async function updateLocale(
  locale: string,
): Promise<{ locale: string }> {
  const response = await fetch(`${API_BASE}/users/me/locale`, {
    method: "PATCH",
    headers: {
      ...getAuthHeaders(),
      "Content-Type": "application/json",
    },
    body: JSON.stringify({ locale }),
  });
  return handleResponse<{ locale: string }>(response);
}

/**
 * Update the current user's overlay settings.
 */
export async function updateOverlaySettings(
  settings: OverlaySettings,
): Promise<{ overlay_settings: OverlaySettings }> {
  const response = await fetch(`${API_BASE}/users/me/settings`, {
    method: "PATCH",
    headers: {
      ...getAuthHeaders(),
      "Content-Type": "application/json",
    },
    body: JSON.stringify(settings),
  });
  return handleResponse<{ overlay_settings: OverlaySettings }>(response);
}

/**
 * Detect locale from browser language, mapped to available locale codes.
 * Returns "en" if no match.
 */
export function detectBrowserLocale(availableLocales: LocaleInfo[]): string {
  if (typeof navigator === "undefined") return "en";
  const lang = navigator.language?.split("-")[0];
  if (!lang) return "en";
  const codes = new Set(availableLocales.map((l) => l.code));
  return codes.has(lang) ? lang : "en";
}

// =============================================================================
// Admin API
// =============================================================================

export interface AdminUser {
  id: string;
  twitch_username: string;
  twitch_display_name: string | null;
  twitch_avatar_url: string | null;
  role: string;
  created_at: string;
  last_seen: string | null;
  training_count: number;
  race_count: number;
  daily_count: number;
  banned_at: string | null;
  ban_reason: string | null;
}

// User profile
export interface UserStatsWeekly {
  races: number[];
  daily: number[];
  solo: number[];
  organized: number[];
  weeks_count: number;
  capped: boolean;
}

export interface UserDailyStreakStats {
  current: number;
  best: number;
  freeze_count: number;
}

export interface UserStats {
  race_count: number;
  daily_count: number;
  training_count: number;
  organized_count: number;
  casted_count: number;
  weekly: UserStatsWeekly;
  daily_streak: UserDailyStreakStats;
}

export interface ProfileBadgeDto {
  id: string;
  name: string;
  icon_filename: string;
  description?: string | null;
}

export interface UserProfile {
  id: string;
  twitch_username: string;
  twitch_display_name: string | null;
  twitch_avatar_url: string | null;
  role: string;
  created_at: string;
  stats: UserStats;
  held_badges?: ProfileBadgeDto[];
  equipped_name_template_id?: string | null;
  equipped_phantom_skin_id?: string | null;
}

export interface PoolTypeStats {
  runs: number;
  best_time_ms: number | null;
}

export interface UserPoolStatsEntry {
  pool_name: string;
  pool_display_name: string | null;
  race: PoolTypeStats | null;
  training: PoolTypeStats | null;
  total_runs: number;
}

export interface UserPoolStats {
  pools: UserPoolStatsEntry[];
}

export type ActivityType =
  | "race_participant"
  | "race_organizer"
  | "race_caster"
  | "training"
  | "daily_participant";

export interface ActivityItemBase {
  type: ActivityType;
  date: string;
  user?: User;
}

export interface RaceParticipantActivity extends ActivityItemBase {
  type: "race_participant";
  race_id: string;
  race_name: string;
  status: string;
  placement: number | null;
  total_starters: number;
  igt_ms: number;
  death_count: number;
  is_mod_connected: boolean;
  mod_version?: string | null;
  is_organizer: boolean;
  mode: RunMode;
  /** Relay races: the team the runner played for (placement and time are the team's). */
  relay_team_name?: string | null;
}

export interface DailyParticipantActivity extends ActivityItemBase {
  type: "daily_participant";
  race_id: string;
  daily_date: string;
  pool_name: string;
  pool_display_name: string | null;
  status: string;
  placement: number | null;
  total_starters: number;
  igt_ms: number;
  death_count: number;
  is_mod_connected: boolean;
  mod_version?: string | null;
}

export interface RaceOrganizerActivity extends ActivityItemBase {
  type: "race_organizer";
  race_id: string;
  race_name: string;
  status: string;
  participant_count: number;
  mode: RunMode;
}

export interface RaceCasterActivity extends ActivityItemBase {
  type: "race_caster";
  race_id: string;
  race_name: string;
  status: string;
  mode: RunMode;
}

export interface TrainingActivityItem extends ActivityItemBase {
  type: "training";
  session_id: string;
  pool_name: string;
  pool_display_name: string | null;
  status: string;
  igt_ms: number;
  death_count: number;
  is_mod_connected: boolean;
  mod_version?: string | null;
  mode: RunMode;
}

export type ActivityItem =
  | RaceParticipantActivity
  | RaceOrganizerActivity
  | RaceCasterActivity
  | TrainingActivityItem
  | DailyParticipantActivity;

export interface ActivityTimeline {
  items: ActivityItem[];
  total: number;
  has_more: boolean;
}

/**
 * Fetch all users (admin only).
 */
export async function fetchAdminUsers(): Promise<AdminUser[]> {
  const response = await fetch(`${API_BASE}/admin/users`, {
    headers: getAuthHeaders(),
  });
  return handleResponse<AdminUser[]>(response);
}

/**
 * Update a user's role (admin only).
 */
export async function updateAdminUserRole(
  userId: string,
  role: string,
): Promise<AdminUser> {
  const response = await fetch(`${API_BASE}/admin/users/${userId}`, {
    method: "PATCH",
    headers: {
      ...getAuthHeaders(),
      "Content-Type": "application/json",
    },
    body: JSON.stringify({ role }),
  });
  return handleResponse<AdminUser>(response);
}

/**
 * Ban a user with a reason shown to them (admin only).
 */
export async function banUser(
  userId: string,
  reason: string,
): Promise<AdminUser> {
  const response = await fetch(`${API_BASE}/admin/users/${userId}/ban`, {
    method: "POST",
    headers: { ...getAuthHeaders(), "Content-Type": "application/json" },
    body: JSON.stringify({ reason }),
  });
  return handleResponse<AdminUser>(response);
}

/**
 * Lift a user's ban (admin only).
 */
export async function unbanUser(userId: string): Promise<AdminUser> {
  const response = await fetch(`${API_BASE}/admin/users/${userId}/ban`, {
    method: "DELETE",
    headers: getAuthHeaders(),
  });
  return handleResponse<AdminUser>(response);
}

/** How far the users who played a solo pool the most got through it. */
export interface SoloPoolProgress {
  max_played: number;
  /** Everyone tied at `max_played`, sorted. */
  top_players: string[];
  /** Users who played every available seed: their next seeds repeat. */
  exhausted_users: number;
}

export interface AdminPool {
  name: string;
  display_name: string;
  type: string;
  enabled: boolean;
  last_scanned_at: string | null;
  available: number;
  /** Seeds whose map may have been seen before their race started: only
   * normal races draw them again. */
  seen: number;
  consumed: number;
  discarded: number;
  reported: number;
  /** Null until somebody plays the pool, so always null for race pools. */
  solo: SoloPoolProgress | null;
  /** The pool's own Speedrun floor; null uses the server default. */
  speedrun_floor: number | null;
  /** The floor in force: `speedrun_floor`, else the server default. */
  speedrun_floor_effective: number;
}

export interface AnalyticsKpis {
  total_users: number;
  new_users_this_month: number;
  /** Users the site saw (Twitch login or a logged-in race page), played or not. */
  visitors_30d: number;
  visitors_pct: number;
  /** Users who played a race (qualified) or a training session, seen or not. */
  active_players_30d: number;
  active_players_pct: number;
  total_races_finished: number;
  total_daily_participants: number;
  avg_participants: number;
  total_solo: number;
  solo_completion_pct: number;
}

export interface AnalyticsWeekly {
  weeks: string[];
  new_users: number[];
  races: number[];
  solo: number[];
  solo_finished: number[];
  solo_abandoned: number[];
  daily: number[];
  avg_participants: number[];
}

export interface AnalyticsActiveUsers {
  weeks: string[];
  counts: number[];
}

export interface AnalyticsTimezone {
  timezone: string;
  offset_minutes: number;
  count: number;
}

export interface AnalyticsPoolUsage {
  pool_name: string;
  pool_display_name: string | null;
  race_runs: number;
  training_runs: number;
  total_runs: number;
}

export interface AnalyticsTopOrganizer {
  user_id: string;
  twitch_username: string;
  twitch_display_name: string | null;
  twitch_avatar_url: string | null;
  race_count: number;
  avg_participants: number;
}

export interface AdminAnalytics {
  kpis: AnalyticsKpis;
  weekly: AnalyticsWeekly;
  active_users: AnalyticsActiveUsers;
  heatmaps: {
    race_players: number[][];
    solo: number[][];
  };
  timezones: AnalyticsTimezone[];
  pool_usage: AnalyticsPoolUsage[];
  top_organizers: AnalyticsTopOrganizer[];
}

/**
 * Fetch admin analytics data (admin only).
 */
export async function fetchAdminAnalytics(): Promise<AdminAnalytics> {
  const response = await fetch(`${API_BASE}/admin/analytics`, {
    headers: getAuthHeaders(),
  });
  return handleResponse<AdminAnalytics>(response);
}

/**
 * Discard all available seeds in a pool (admin only).
 */
export async function adminDiscardPool(
  poolName: string,
): Promise<{ discarded: number; pool_name: string }> {
  const response = await fetch(`${API_BASE}/admin/seeds/discard`, {
    method: "POST",
    headers: {
      ...getAuthHeaders(),
      "Content-Type": "application/json",
    },
    body: JSON.stringify({ pool_name: poolName }),
  });
  return handleResponse<{ discarded: number; pool_name: string }>(response);
}

/**
 * Scan a seed pool directory (admin only).
 */
export async function adminScanPool(
  poolName: string,
): Promise<{ added: number; pool_name: string }> {
  const response = await fetch(`${API_BASE}/admin/seeds/scan`, {
    method: "POST",
    headers: {
      ...getAuthHeaders(),
      "Content-Type": "application/json",
    },
    body: JSON.stringify({ pool_name: poolName }),
  });
  return handleResponse<{ added: number; pool_name: string }>(response);
}

/**
 * List all pools with admin metadata (enabled, last_scanned_at, seed counts).
 */
export async function fetchAdminPools(): Promise<AdminPool[]> {
  const response = await fetch(`${API_BASE}/admin/pools`, {
    headers: getAuthHeaders(),
  });
  return handleResponse<AdminPool[]>(response);
}

/**
 * Enable or disable a pool for end users (admin only).
 */
export async function setAdminPoolEnabled(
  poolName: string,
  enabled: boolean,
): Promise<AdminPool> {
  const response = await fetch(
    `${API_BASE}/admin/pools/${encodeURIComponent(poolName)}`,
    {
      method: "PATCH",
      headers: {
        ...getAuthHeaders(),
        "Content-Type": "application/json",
      },
      body: JSON.stringify({ enabled }),
    },
  );
  return handleResponse<AdminPool>(response);
}

/**
 * Set a pool's Speedrun floor (admin only): a speedrun draw is refused while
 * the pool has that many available seeds or fewer. Null clears the override.
 */
export async function setAdminPoolSpeedrunFloor(
  poolName: string,
  floor: number | null,
): Promise<AdminPool> {
  const response = await fetch(
    `${API_BASE}/admin/pools/${encodeURIComponent(poolName)}`,
    {
      method: "PATCH",
      headers: {
        ...getAuthHeaders(),
        "Content-Type": "application/json",
      },
      body: JSON.stringify({ speedrun_floor: floor }),
    },
  );
  return handleResponse<AdminPool>(response);
}

export interface AdminDailyScheduleEntry {
  weekday: number;
  pool_name: string;
  pool_display_name: string;
  deathless: boolean;
}

export interface AdminDailySchedulePoolOption {
  name: string;
  display_name: string;
}

export interface AdminDailyScheduleResponse {
  schedule: AdminDailyScheduleEntry[];
  available_pools: AdminDailySchedulePoolOption[];
}

/**
 * Fetch the seven weekday rows (Mon=0 .. Sun=6) of the Daily Seed schedule
 * along with the list of pools an admin can assign to any weekday.
 */
export async function fetchAdminDailySchedule(): Promise<AdminDailyScheduleResponse> {
  const response = await fetch(`${API_BASE}/admin/daily-schedule`, {
    headers: getAuthHeaders(),
  });
  return handleResponse<AdminDailyScheduleResponse>(response);
}

/**
 * Update the pool and/or deathless flag for a given weekday in the Daily
 * Seed schedule. Omitted fields are left unchanged.
 *
 * The change applies to the next Daily Seed created for that weekday;
 * today's already-emitted race is unaffected.
 */
export async function updateAdminDailySchedule(
  weekday: number,
  changes: { pool_name?: string; deathless?: boolean },
): Promise<AdminDailyScheduleEntry> {
  const response = await fetch(`${API_BASE}/admin/daily-schedule/${weekday}`, {
    method: "PATCH",
    headers: {
      ...getAuthHeaders(),
      "Content-Type": "application/json",
    },
    body: JSON.stringify(changes),
  });
  return handleResponse<AdminDailyScheduleEntry>(response);
}

export interface ReportedSeed {
  id: string;
  seed_number: string;
  pool_name: string;
  pool_display_name: string;
  difficulty_score: number;
  reported_by: string;
  reported_reason: string | null;
  reported_at: string;
}

/**
 * Fetch reported seeds (admin only).
 */
export async function fetchReportedSeeds(): Promise<ReportedSeed[]> {
  const response = await fetch(`${API_BASE}/admin/reported-seeds`, {
    headers: getAuthHeaders(),
  });
  return handleResponse<ReportedSeed[]>(response);
}

export interface CheatDetection {
  // A race detection names its participant and race; a ranked solo run, its
  // session, with race_name naming the run ("Solo - <pool> - Set Seed").
  participant_id: string | null;
  race_id: string | null;
  session_id: string | null;
  race_name: string;
  user: User;
  debug_flags: DebugFlags;
  // Display name of every zone named in debug_flags (node id fallback).
  zone_names: Record<string, string>;
  last_detected_at: string;
}

/**
 * Fetch race participants and ranked solo runs with cheat detections, most
 * recent first (admin only).
 */
export async function fetchCheatDetections(): Promise<CheatDetection[]> {
  const response = await fetch(`${API_BASE}/admin/cheat-detections`, {
    headers: getAuthHeaders(),
  });
  return handleResponse<CheatDetection[]>(response);
}

/**
 * Resolve a reported seed (admin only).
 */
export async function resolveReportedSeed(
  seedId: string,
  action: "discard" | "restore",
): Promise<{ status: string }> {
  const response = await fetch(`${API_BASE}/admin/seeds/${seedId}/resolve`, {
    method: "POST",
    headers: {
      ...getAuthHeaders(),
      "Content-Type": "application/json",
    },
    body: JSON.stringify({ action }),
  });
  return handleResponse<{ status: string }>(response);
}

/**
 * Fetch global activity feed (admin only).
 */
export async function fetchAdminActivity(
  offset = 0,
  limit = 20,
): Promise<ActivityTimeline> {
  const response = await fetch(
    `${API_BASE}/admin/activity?offset=${offset}&limit=${limit}`,
    {
      headers: getAuthHeaders(),
    },
  );
  return handleResponse<ActivityTimeline>(response);
}

/**
 * Fetch all non-finished races, private ones included (admin only).
 */
export async function fetchAdminRaces(): Promise<Race[]> {
  const response = await fetch(`${API_BASE}/admin/races`, {
    headers: getAuthHeaders(),
  });
  const data = await handleResponse<RaceListResponse>(response);
  return data.races;
}

/**
 * Recalculate all user/participant stats (admin only).
 */
export async function adminRecalculateStats(): Promise<{ status: string }> {
  const response = await fetch(`${API_BASE}/admin/stats/recalculate`, {
    method: "POST",
    headers: getAuthHeaders(),
  });
  return handleResponse<{ status: string }>(response);
}

// =============================================================================
// Training API
// =============================================================================

export interface TrainingSession {
  id: string;
  user: User;
  status: "active" | "finished" | "abandoned" | "cancelled";
  mode: RunMode;
  pool_name: string;
  pool_display_name: string | null;
  igt_ms: number;
  death_count: number;
  created_at: string;
  finished_at: string | null;
  seed_total_layers: number | null;
  seed_total_nodes: number | null;
  current_layer: number;
}

export interface TrainingSessionDetail extends TrainingSession {
  /** The category key (`<pool>` or `<pool>@<layers>`), null before a seed. */
  category: string | null;
  seed_number: string | null;
  seed_total_paths: number | null;
  zone_history: Array<{
    node_id: string;
    igt_ms: number;
    deaths?: number;
    type?: string;
    weapons?: Array<{ ids: number[]; ticks: number }>;
  }> | null;
  graph_json: Record<string, unknown> | null;
  pool_config: PoolConfig | null;
  // Admin invalidation of a ranked session; the reason is public.
  invalidated?: boolean;
  invalidation_reason?: string | null;
  // Admins only.
  debug_flags?: DebugFlags | null;
}

export async function fetchTrainingPools(): Promise<PoolStats> {
  const response = await fetch(`${API_BASE}/pools?type=training`, {
    headers: getAuthHeaders(),
  });
  return handleResponse<PoolStats>(response);
}

export async function createTrainingSession(
  poolName: string,
): Promise<TrainingSessionDetail> {
  const response = await fetch(`${API_BASE}/training`, {
    method: "POST",
    headers: {
      ...getAuthHeaders(),
      "Content-Type": "application/json",
    },
    body: JSON.stringify({
      pool_name: poolName,
    }),
  });
  return handleResponse<TrainingSessionDetail>(response);
}

/**
 * Fetch the current user's training sessions.
 *
 * ``status`` is an optional comma-separated list of
 * ``TrainingSessionStatus`` values (e.g. ``"active"``) handled server-side.
 */
export async function fetchTrainingSessions(
  status?: string,
): Promise<TrainingSession[]> {
  const url = status
    ? `${API_BASE}/training?status=${encodeURIComponent(status)}`
    : `${API_BASE}/training`;
  const response = await fetch(url, {
    headers: getAuthHeaders(),
  });
  return handleResponse<TrainingSession[]>(response);
}

export async function fetchTrainingSession(
  id: string,
  customFetch: typeof fetch = fetch,
): Promise<TrainingSessionDetail> {
  const response = await customFetch(`${API_BASE}/training/${id}`, {
    headers: getAuthHeaders(),
  });
  return handleResponse<TrainingSessionDetail>(response);
}

export async function abandonTrainingSession(
  id: string,
): Promise<TrainingSessionDetail> {
  const response = await fetch(`${API_BASE}/training/${id}/abandon`, {
    method: "POST",
    headers: getAuthHeaders(),
  });
  return handleResponse<TrainingSessionDetail>(response);
}

/**
 * Restart an active Set Seed run from scratch on the pack already installed.
 */
export async function resetTrainingSession(
  id: string,
): Promise<TrainingSessionDetail> {
  const response = await fetch(`${API_BASE}/training/${id}/reset`, {
    method: "POST",
    headers: getAuthHeaders(),
  });
  return handleResponse<TrainingSessionDetail>(response);
}

/**
 * Invalidate a ranked solo run (admin only): it leaves boards and seed pages.
 */
export async function invalidateSession(
  id: string,
  reason: string,
): Promise<TrainingSessionDetail> {
  const response = await fetch(
    `${API_BASE}/admin/training/${id}/invalidation`,
    {
      method: "PUT",
      headers: { ...getAuthHeaders(), "Content-Type": "application/json" },
      body: JSON.stringify({ reason }),
    },
  );
  return handleResponse<TrainingSessionDetail>(response);
}

/**
 * Undo the invalidation of a ranked solo run (admin only).
 */
export async function cancelSessionInvalidation(
  id: string,
): Promise<TrainingSessionDetail> {
  const response = await fetch(
    `${API_BASE}/admin/training/${id}/invalidation`,
    {
      method: "DELETE",
      headers: getAuthHeaders(),
    },
  );
  return handleResponse<TrainingSessionDetail>(response);
}

export interface Ghost {
  zone_history: Array<{
    node_id: string;
    igt_ms: number;
    deaths?: number;
    type?: string;
    weapons?: Array<{ ids: number[]; ticks: number }>;
  }>;
  igt_ms: number;
  death_count: number;
}

export async function fetchTrainingGhosts(sessionId: string): Promise<Ghost[]> {
  const res = await fetch(`${API_BASE}/training/${sessionId}/ghosts`);
  if (!res.ok) return [];
  return res.json();
}

export async function downloadTrainingPack(sessionId: string): Promise<void> {
  const response = await fetch(
    `${API_BASE}/training/${sessionId}/pack-ticket`,
    {
      headers: getAuthHeaders(),
    },
  );
  const { ticket } = await handleResponse<{ ticket: string }>(response);
  const a = document.createElement("a");
  a.href = `${API_BASE}/training/${sessionId}/pack?t=${encodeURIComponent(ticket)}`;
  a.download = "";
  document.body.appendChild(a);
  a.click();
  document.body.removeChild(a);
}

// =============================================================================
// Download helpers
// =============================================================================

/**
 * Mint a download ticket, then trigger a native browser download for the
 * authenticated user's seed pack.
 */
export async function downloadMySeedPack(raceId: string): Promise<void> {
  const response = await fetch(`${API_BASE}/races/${raceId}/seed-pack-ticket`, {
    headers: getAuthHeaders(),
  });
  const { ticket } = await handleResponse<{ ticket: string }>(response);
  const a = document.createElement("a");
  a.href = `${API_BASE}/races/${raceId}/my-seed-pack?t=${encodeURIComponent(ticket)}`;
  a.download = "";
  document.body.appendChild(a);
  a.click();
  document.body.removeChild(a);
}

// =============================================================================
// Stats API
// =============================================================================

export interface OverviewKpis {
  total_races: number;
  active_players: number;
  total_deaths: number;
  hours_raced: number;
}

export interface OverviewWeekly {
  weeks: string[];
  races: number[];
  active_users: number[];
  deaths: number[];
  hours: number[];
}

export interface StatsOverviewResponse {
  kpis: OverviewKpis;
  weekly: OverviewWeekly;
}

export interface ZoneStatEntry {
  node_id: string;
  display_name: string;
  type: string;
  total_deaths: number;
  avg_deaths_per_visit: number;
}

export interface ZoneBacktrackEntry {
  node_id: string;
  display_name: string;
  type: string;
  backtrack_count: number;
  backtrack_rate: number;
}

export interface ZoneTimeEntry {
  node_id: string;
  display_name: string;
  type: string;
  median_time_ms: number;
  players: number;
}

export interface ZoneStatsResponse {
  deadliest: ZoneStatEntry[];
  most_backtracked: ZoneBacktrackEntry[];
  slowest: ZoneTimeEntry[];
  fastest: ZoneTimeEntry[];
}

export interface ZoneIndexEntry {
  node_id: string;
  display_name: string;
  type: string;
  visits: number;
  median_time_ms: number;
  fastest_time_ms: number;
  avg_deaths_per_visit: number;
  backtrack_rate: number;
  zones: string[];
}

export interface ZoneIndexResponse {
  zones: ZoneIndexEntry[];
}

export interface ZoneDetailResponse {
  node_id: string;
  display_name: string;
  type: string;
  visits: number;
  race_count: number;
  median_time_ms: number | null;
  fastest_time_ms: number | null;
  avg_deaths_per_visit: number;
  backtrack_rate: number;
  zones: string[];
}

export interface WeaponComboStat {
  ids: number[];
  total_ticks: number;
  race_count: number;
  player_count: number;
  top_player_username: string | null;
  top_player_display_name: string | null;
  top_player_avatar_url: string | null;
}

export interface WeaponStatsResponse {
  combos: WeaponComboStat[];
}

/** The /speedrun page: speedrun.com style boards. */
export type SpeedrunRunType = "race" | "daily" | "event" | "solo";

export interface SpeedrunCategory {
  pool: string;
  name: string;
  retired: boolean;
  description: string | null;
  estimated_duration: string | null;
  rules: string | null;
  /**
   * First seed at the pool's current layer count: this version's release.
   * An archived category's is its earliest seed at its archived count.
   */
  released_at: string | null;
}

export interface SpeedrunRun {
  /** The participant id of a race run, the session id of a solo run. */
  run_id: string;
  user: User;
  /** Null for an obsolete run (not its player's best) and history entries. */
  rank: number | null;
  igt_ms: number;
  finished_at: string;
  /** Null for a solo run. */
  race_id: string | null;
  race_name: string | null;
  /** The solo session of a solo run; null for a race run. */
  session_id: string | null;
  daily_date: string | null;
  seed_number: string;
  /**
   * Played on a seed the runner could not study first: every racer of an
   * ordinary race, daily or event, and Speedrun-mode solo runs. Replays (Set
   * Seed mode races and sessions) are not blind.
   */
  blind: boolean;
  deaths: number;
  weapon: number[] | null;
  /** The seed can still be played in Set Seed (a purged seed's runs stay on
   * the Set Seed boards). */
  replayable: boolean;
}

/** A recent personal best; `rank` carries its place on its Set Seed board. */
export interface SpeedrunRecentRun extends SpeedrunRun {
  pool: string;
  category: string;
  deathless: boolean;
}

export interface SpeedrunPracticedSeed {
  seed_number: string;
  category: string;
  category_name: string;
  attempts: number;
  players: number;
}

export interface SpeedrunOverviewResponse {
  categories: SpeedrunCategory[];
  runs: number;
  players: number;
  recent_runs: SpeedrunRecentRun[];
  /** Most practiced Set Seed seeds of the last `practiced_seeds_days` days. */
  practiced_seeds: SpeedrunPracticedSeed[];
  /** The window, in days, `practiced_seeds` covers. */
  practiced_seeds_days: number;
}

export interface SpeedrunBoardResponse {
  runs: SpeedrunRun[];
  /** Successive records, oldest first. */
  history: SpeedrunRun[];
  /** The record's seed and the runs on it; null on an empty board.
   * `replayable` when Set Seed can still play it (the Start a run window
   * offers it only then). */
  record_seed: {
    seed_number: string;
    runs: number;
    replayable: boolean;
  } | null;
}

/** A run on a seed page; `rank` is its place among the seed's ranked runs
 * (null for a player's slower runs and for unranked runs). */
export interface SpeedrunSeedRun extends SpeedrunRun {
  run_type: SpeedrunRunType;
  /** False for a finished run of a race off the boards (a seen seed, a reset
   * or re-rolled community race): listed, never placed. */
  ranked: boolean;
  zone_history: Array<{
    node_id: string;
    igt_ms: number;
    deaths?: number;
    type?: string;
    weapons?: Array<{ ids: number[]; ticks: number }>;
  }> | null;
}

/** Where a seed was first played: its earliest blind race, else its earliest
 * Speedrun-mode solo session (race fields null). */
export interface SpeedrunSeedOrigin {
  race_id: string | null;
  race_name: string | null;
  daily_date: string | null;
  played_at: string;
}

export interface SpeedrunSeedStats {
  best_igt_ms: number | null;
  /** The lower middle time on an even count: always a real run's time. */
  median_igt_ms: number | null;
  runs: number;
  players: number;
}

/** The logged-in viewer's protection state on a seed. */
export interface SpeedrunSeedViewer {
  /** The viewer has a finished run on the seed: a race of any mode, or a
   * ranked solo session. False for a banned viewer. */
  can_protect: boolean;
  protected: boolean;
  /** Seed numbers the viewer protects, oldest protection first. */
  protected_seeds: string[];
  protection_limit: number;
}

/** Why a seed cannot be replayed in Set Seed, in precedence order. */
export type SpeedrunNotReplayableCode =
  | "in_progress"
  | "excluded"
  | "old_game_version"
  | "old_category"
  | "purged";

/** A played seed's page. While a blind run on it is in progress (`public`
 * false), `graph_json` is null, `runs` empty and `stats` zero. */
export interface SpeedrunSeed {
  seed_number: string;
  /** The seed's category key (`<pool>` or `<pool>@<layers>`) and name. */
  category: string;
  category_name: string;
  pool_config: PoolConfig | null;
  total_layers: number;
  origin: SpeedrunSeedOrigin | null;
  public: boolean;
  replayable: boolean;
  not_replayable_code: SpeedrunNotReplayableCode | null;
  not_replayable_reason: string | null;
  /** A protection would keep the seed's files: false once they are purged or
   * the seed can never be replayed again (codes `purged`, `old_game_version`,
   * `old_category`), where protecting it answers 409. */
  protectable: boolean;
  /** Why the seed's files are kept from the purge; empty when nothing keeps them. */
  kept_reasons: string[];
  protected_by: number;
  excluded_reason: string | null;
  /** Null for a logged-out viewer. */
  viewer: SpeedrunSeedViewer | null;
  graph_json: Record<string, unknown> | null;
  runs: SpeedrunSeedRun[];
  stats: SpeedrunSeedStats;
}

export interface BossStatEntry {
  display_name: string;
  type: string;
  encounters: number;
  avg_deaths: number;
  max_deaths: number;
  median_time_ms: number;
  kill_count: number;
  back_ratio: number;
}

export interface BossStatsResponse {
  bosses: BossStatEntry[];
}

export interface TraitPlayerEntry {
  twitch_username: string;
  twitch_display_name: string | null;
  twitch_avatar_url: string | null;
  score: number;
}

export interface PlayerProfilesResponse {
  profiles: Record<string, TraitPlayerEntry[]>;
}

export interface TraitScoresDetail {
  rusher: number;
  cautious: number;
  resilient: number;
  rage_quitter: number;
  explorer: number;
  pathfinder: number;
  boss_slayer: number;
}

export interface UserTraitsResponse {
  dominant_trait: string | null;
  dominant_description: string | null;
  scores: TraitScoresDetail | null;
  finished_races: number;
  races_required: number;
}

/**
 * Fetch community-wide activity KPIs with 20-week trends.
 */
export async function fetchStatsOverview(): Promise<StatsOverviewResponse> {
  const res = await fetch(`${API_BASE}/stats/overview`);
  if (!res.ok) throw new Error("Failed to fetch stats overview");
  return res.json();
}

export interface HeatmapResponse {
  timezone: string;
  grid: number[][];
  weeks: number;
}

/**
 * Fetch the community activity heatmap, bucketed in the given timezone.
 */
export async function fetchActivityHeatmap(
  tz: string,
): Promise<HeatmapResponse> {
  const res = await fetch(
    `${API_BASE}/stats/heatmap?tz=${encodeURIComponent(tz)}`,
  );
  if (!res.ok) throw new Error("Failed to fetch activity heatmap");
  return res.json();
}

/**
 * Fetch zone death/visit statistics, optionally filtered by pool.
 * Pins days=90 (the API default is 30) so the stats page panels rank
 * zones over the same window as the zone codex index/detail below;
 * otherwise the two pages disagree on e.g. the most backtracked zone.
 */
export async function fetchZoneStats(
  pool?: string,
): Promise<ZoneStatsResponse> {
  const params = pool ? `&pool=${pool}` : "";
  const res = await fetch(`${API_BASE}/stats/zones?days=90${params}`);
  if (!res.ok) throw new Error("Failed to fetch zone stats");
  return res.json();
}

/**
 * Fetch every explorable zone with aggregate stats, for the zone codex index.
 */
export async function fetchZoneIndex(): Promise<ZoneIndexResponse> {
  const res = await fetch(`${API_BASE}/stats/zones/index?days=90`);
  if (!res.ok) throw new Error("Failed to fetch zone index");
  return res.json();
}

/**
 * Fetch aggregate stats for a single zone, for the zone codex detail sheet.
 * Returns null when the zone has no data in the lookback window (e.g. a
 * fresh cluster variant or an unknown deep-link target), which callers
 * should render as a no-data state rather than an error.
 */
export async function fetchZoneDetail(
  nodeId: string,
): Promise<ZoneDetailResponse | null> {
  const res = await fetch(
    `${API_BASE}/stats/zones/${encodeURIComponent(nodeId)}?days=90`,
  );
  if (res.status === 404) return null;
  if (!res.ok) throw new Error("Failed to fetch zone detail");
  return res.json();
}

/**
 * Fetch boss encounter statistics, optionally filtered by pool.
 */
export async function fetchBossStats(
  pool?: string,
): Promise<BossStatsResponse> {
  const params = pool ? `&pool=${pool}` : "";
  const res = await fetch(`${API_BASE}/stats/bosses?days=90${params}`);
  if (!res.ok) throw new Error("Failed to fetch boss stats");
  return res.json();
}

/**
 * Fetch per-trait player leaderboards.
 */
export async function fetchPlayerProfiles(): Promise<PlayerProfilesResponse> {
  const res = await fetch(`${API_BASE}/stats/players`);
  if (!res.ok) throw new Error("Failed to fetch player profiles");
  return res.json();
}

/**
 * Fetch weapon combo usage statistics across races.
 */
export async function fetchWeaponStats(): Promise<WeaponStatsResponse> {
  const response = await fetch(`${API_BASE}/stats/weapons`);
  return handleResponse<WeaponStatsResponse>(response);
}

export async function fetchSpeedrunOverview(): Promise<SpeedrunOverviewResponse> {
  const response = await fetch(`${API_BASE}/stats/speedrun`);
  return handleResponse<SpeedrunOverviewResponse>(response);
}

/** Params equal to the API defaults are left out of the query. */
export async function fetchSpeedrunBoard(
  pool: string,
  opts: {
    sub: "set" | "random";
    deathless: boolean;
    types: SpeedrunRunType[];
    obsolete: boolean;
  },
): Promise<SpeedrunBoardResponse> {
  const params = new URLSearchParams();
  if (opts.sub !== "set") params.set("sub", opts.sub);
  if (opts.deathless) params.set("deathless", "true");
  if (opts.types.length < 4) params.set("types", opts.types.join(","));
  if (opts.obsolete) params.set("obsolete", "true");
  const query = params.toString();
  const response = await fetch(
    `${API_BASE}/stats/speedrun/${encodeURIComponent(pool)}${query ? `?${query}` : ""}`,
  );
  return handleResponse<SpeedrunBoardResponse>(response);
}

/** A seed lookup with no page to show: no played seed has that ID
 * ("unknown", 404) or several share the prefix ("ambiguous", 409). */
export class SeedLookupError extends Error {
  readonly kind: "unknown" | "ambiguous";

  constructor(kind: "unknown" | "ambiguous") {
    super(kind === "unknown" ? "Unknown seed" : "Ambiguous seed ID");
    this.kind = kind;
  }
}

/** A played seed's page, by full seed number or 6+ character prefix. Throws
 * `SeedLookupError` when the server knows no such seed or several. */
export async function fetchSpeedrunSeed(
  seed: string,
  customFetch: typeof fetch = fetch,
): Promise<SpeedrunSeed> {
  const response = await customFetch(
    `${API_BASE}/speedrun/seeds/${encodeURIComponent(seed)}`,
    { headers: getAuthHeaders() },
  );
  if (response.status === 404) throw new SeedLookupError("unknown");
  if (response.status === 409) throw new SeedLookupError("ambiguous");
  return handleResponse<SpeedrunSeed>(response);
}

/** A run on a LiveSplit category answer: its time and per-layer arrival IGTs
 * (string layer keys; the finish is under the key equal to total_layers). */
export interface LiveSplitReference {
  igt_ms: number;
  user: User;
  layer_entry_igts: Record<string, number>;
}

/** What a category's splits file is built from: the category's record and the
 * viewer's best run, either null without one. */
export interface LiveSplitCategory {
  category: string;
  category_name: string;
  total_layers: number | null;
  wr: LiveSplitReference | null;
  pb: LiveSplitReference | null;
}

/** The data behind a category's LiveSplit file. Throws "Unknown category" on
 * a 404. */
export async function fetchLiveSplitCategory(
  category: string,
): Promise<LiveSplitCategory> {
  const response = await fetch(
    `${API_BASE}/speedrun/livesplit/${encodeURIComponent(category)}`,
    { headers: getAuthHeaders() },
  );
  return handleResponse<LiveSplitCategory>(response);
}

/** What the Set Seed field shows while a player types a seed ID. */
export interface SpeedrunSeedSummary {
  seed_number: string;
  /** The seed's category key (`<pool>` or `<pool>@<layers>`) and name. */
  category: string;
  category_name: string;
  replayable: boolean;
  not_replayable_reason: string | null;
  /** The seed's best counted run; null without one, or while a blind run on
   * it is in progress. */
  record: { igt_ms: number; user: User } | null;
}

/** A seed's summary, by full seed number or 6+ character prefix. Throws with
 * the server's text: "Unknown seed" (an unplayed seed too) or "Ambiguous seed
 * ID". */
export async function fetchSpeedrunSeedSummary(
  seed: string,
): Promise<SpeedrunSeedSummary> {
  const response = await fetch(
    `${API_BASE}/speedrun/seeds/${encodeURIComponent(seed)}/summary`,
  );
  return handleResponse<SpeedrunSeedSummary>(response);
}

/** Whether a Speedrun-mode run could start on `pool` now: false at the
 * pool's floor, null for a pool that cannot host one (the server's 404:
 * missing, disabled or training). */
export async function fetchFreshSpeedrunSeeds(
  pool: string,
): Promise<{ fresh: boolean } | null> {
  const response = await fetch(
    `${API_BASE}/speedrun/fresh-seeds?pool=${encodeURIComponent(pool)}`,
  );
  if (response.status === 404) return null;
  return handleResponse<{ fresh: boolean }>(response);
}

/** The viewer's unfinished Random Seed solo runs over the last
 * `window_hours`, against the limit. `frees_at`: at the limit, when a new run
 * can start; null under it. */
export interface SpeedrunSoloQuota {
  limit: number;
  unfinished: number;
  window_hours: number;
  frees_at: string | null;
}

/** The logged-in viewer's quota; null when the limit is off. */
export async function fetchSpeedrunSoloQuota(): Promise<SpeedrunSoloQuota | null> {
  const response = await fetch(`${API_BASE}/speedrun/solo/quota`, {
    headers: getAuthHeaders(),
  });
  return handleResponse<SpeedrunSoloQuota | null>(response);
}

/** Where a finished ranked solo run's time places on its own board (Random
 * Seed for a blind run, Set Seed for a replay). `place` counts the other
 * players whose best is strictly faster. */
export interface SpeedrunRunPlace {
  category: string;
  category_name: string;
  sub: "set" | "random";
  place: number;
  players: number;
  personal_best: boolean;
}

/** A solo session's board place; null when it counts on no board. */
export async function fetchSessionPlace(
  sessionId: string,
): Promise<SpeedrunRunPlace | null> {
  const response = await fetch(
    `${API_BASE}/speedrun/sessions/${encodeURIComponent(sessionId)}/place`,
  );
  return handleResponse<SpeedrunRunPlace | null>(response);
}

/** Start a ranked solo run: Speedrun mode on a fresh seed of `pool`, or Set
 * Seed on a played `seed`. */
export async function startSpeedrunSolo(
  target: { pool: string } | { seed: string },
): Promise<TrainingSessionDetail> {
  const response = await fetch(`${API_BASE}/speedrun/solo`, {
    method: "POST",
    headers: {
      ...getAuthHeaders(),
      "Content-Type": "application/json",
    },
    body: JSON.stringify(target),
  });
  return handleResponse<TrainingSessionDetail>(response);
}

/** Keep a seed's files from the purge; answers the viewer's new state. */
export async function protectSeed(seed: string): Promise<SpeedrunSeedViewer> {
  const response = await fetch(
    `${API_BASE}/speedrun/seeds/${encodeURIComponent(seed)}/protection`,
    { method: "PUT", headers: getAuthHeaders() },
  );
  return handleResponse<SpeedrunSeedViewer>(response);
}

/** Stop protecting a seed, which frees the slot. */
export async function unprotectSeed(seed: string): Promise<SpeedrunSeedViewer> {
  const response = await fetch(
    `${API_BASE}/speedrun/seeds/${encodeURIComponent(seed)}/protection`,
    { method: "DELETE", headers: getAuthHeaders() },
  );
  return handleResponse<SpeedrunSeedViewer>(response);
}

/** Admin: exclude a seed from Set Seed (no longer replayable, its runs
 * leave the Set Seed boards). */
export async function excludeSeedFromSetSeed(
  seed: string,
  reason: string,
): Promise<void> {
  const response = await fetch(
    `${API_BASE}/admin/seeds/${encodeURIComponent(seed)}/set-seed-exclusion`,
    {
      method: "PUT",
      headers: { ...getAuthHeaders(), "Content-Type": "application/json" },
      body: JSON.stringify({ reason }),
    },
  );
  if (!response.ok) {
    const error: ApiError = await response
      .json()
      .catch(() => ({ detail: "Unknown error" }));
    throw new Error(formatApiErrorDetail(error.detail));
  }
}

/** Admin: lift a seed's Set Seed exclusion. */
export async function restoreSeedToSetSeed(seed: string): Promise<void> {
  const response = await fetch(
    `${API_BASE}/admin/seeds/${encodeURIComponent(seed)}/set-seed-exclusion`,
    { method: "DELETE", headers: getAuthHeaders() },
  );
  if (!response.ok) {
    const error: ApiError = await response
      .json()
      .catch(() => ({ detail: "Unknown error" }));
    throw new Error(formatApiErrorDetail(error.detail));
  }
}

/**
 * Fetch a user's trait scores.
 */
export async function fetchUserTraits(
  username: string,
): Promise<UserTraitsResponse> {
  const res = await fetch(`${API_BASE}/users/${username}/traits`);
  if (!res.ok) throw new Error("Failed to fetch user traits");
  return res.json();
}

// =============================================================================
// Rewards
// =============================================================================

export interface BadgeDef {
  id: string;
  name: string;
  description?: string;
  icon_filename: string;
  lifecycle: "permanent" | "transient";
  sort_order: number;
}

export interface NameTemplateDef {
  id: string;
  name: string;
  description?: string;
  color: string | null;
  gradient: [string, string] | null;
  name_css: string | null;
  background_css: string | null;
  sort_order: number;
}

export interface PhantomSkinDef {
  id: string;
  name: string;
  description?: string;
  screenshot_filename: string;
  sort_order: number;
  obtainable?: boolean;
  /** Stands for a choice (None, Random), not an aura the player owns. */
  pseudo?: boolean;
}

export interface RewardsCatalog {
  badges: BadgeDef[];
  name_templates: NameTemplateDef[];
  phantom_skins: PhantomSkinDef[];
}

export interface RewardNotificationDto {
  id: string;
  kind:
    | "badge_granted"
    | "badge_revoked"
    | "name_template_unlocked"
    | "phantom_skin_unlocked";
  reward_id: string;
  created_at: string;
}

export interface MyInventoryDto {
  held_badges: { id: string; name: string; icon_filename: string }[];
  unlocked_templates: NameTemplateDef[];
  unlocked_phantom_skins: PhantomSkinDef[];
  equipped_badge_id: string | null;
  equipped_name_template_id: string | null;
  equipped_phantom_skin_id: string | null;
}

/**
 * Fetch pending reward notifications for the current user.
 * Returns an empty array when unauthenticated or on error.
 */
export async function fetchRewardNotifications(): Promise<
  RewardNotificationDto[]
> {
  const token = getStoredToken();
  if (!token) return [];
  const resp = await fetch(`${API_BASE}/rewards/notifications`, {
    headers: { Authorization: `Bearer ${token}` },
  });
  if (!resp.ok) return [];
  return resp.json();
}

/**
 * Bulk-dismiss all pending reward notifications for the current user.
 */
export async function dismissRewardNotifications(): Promise<void> {
  const token = getStoredToken();
  if (!token) return;
  await fetch(`${API_BASE}/rewards/notifications/dismiss`, {
    method: "POST",
    headers: { Authorization: `Bearer ${token}` },
  });
}

/**
 * Fetch the current user's reward inventory (held badges + unlocked templates + equipped ids).
 * Returns null when unauthenticated or on error.
 */
export async function fetchMyInventory(): Promise<MyInventoryDto | null> {
  const token = getStoredToken();
  if (!token) return null;
  const resp = await fetch(`${API_BASE}/rewards/me`, {
    headers: { Authorization: `Bearer ${token}` },
  });
  if (!resp.ok) return null;
  return resp.json();
}

/**
 * Update the current user's equipped badge and/or name template.
 * Pass null for a field to actively clear it; omit it to leave it unchanged.
 */
export async function patchEquipped(payload: {
  equipped_badge_id?: string | null;
  equipped_name_template_id?: string | null;
  equipped_phantom_skin_id?: string | null;
}): Promise<{
  equipped_badge_id: string | null;
  equipped_name_template_id: string | null;
  equipped_phantom_skin_id: string | null;
} | null> {
  const token = getStoredToken();
  if (!token) return null;
  const resp = await fetch(`${API_BASE}/rewards/me/equipped`, {
    method: "PATCH",
    headers: {
      Authorization: `Bearer ${token}`,
      "Content-Type": "application/json",
    },
    body: JSON.stringify(payload),
  });
  if (!resp.ok) return null;
  return resp.json();
}

// =============================================================================
// Feedback API
// =============================================================================

export type FeedbackSource = "post_first_race" | "user_menu";

export interface FeedbackInput {
  rating: number;
  comment?: string | null;
  source: FeedbackSource;
  race_id?: string | null;
}

export interface Feedback {
  id: string;
  rating: number;
  comment: string | null;
  source: FeedbackSource;
  race_id: string | null;
  races_played_at_feedback: number;
  created_at: string;
}

export interface AdminFeedbackItem extends Feedback {
  user: {
    id: string;
    twitch_username: string;
    twitch_display_name: string | null;
  };
  race: { id: string } | null;
}

export interface AdminFeedbackList {
  items: AdminFeedbackItem[];
  total: number;
  average_rating: number | null;
  distribution: Record<string, number>;
}

/**
 * Submit user feedback (rating + optional comment).
 */
export async function submitFeedback(input: FeedbackInput): Promise<Feedback> {
  const response = await fetch(`${API_BASE}/feedback`, {
    method: "POST",
    headers: {
      ...getAuthHeaders(),
      "Content-Type": "application/json",
    },
    body: JSON.stringify(input),
  });
  return handleResponse<Feedback>(response);
}

/**
 * Mark the current user as having been prompted for feedback (idempotent, 204).
 */
export async function markFeedbackPrompted(): Promise<void> {
  const response = await fetch(`${API_BASE}/feedback/mark-prompted`, {
    method: "POST",
    headers: getAuthHeaders(),
  });
  if (!response.ok) {
    const error: ApiError = await response
      .json()
      .catch(() => ({ detail: "Unknown error" }));
    throw new Error(formatApiErrorDetail(error.detail));
  }
}

/**
 * List feedback entries (admin only).
 */
export async function adminListFeedback(params: {
  source?: FeedbackSource;
  rating_min?: number;
  rating_max?: number;
  limit?: number;
  offset?: number;
}): Promise<AdminFeedbackList> {
  const query = new URLSearchParams();
  if (params.source !== undefined) query.set("source", params.source);
  if (params.rating_min !== undefined)
    query.set("rating_min", String(params.rating_min));
  if (params.rating_max !== undefined)
    query.set("rating_max", String(params.rating_max));
  if (params.limit !== undefined) query.set("limit", String(params.limit));
  if (params.offset !== undefined) query.set("offset", String(params.offset));
  const qs = query.toString();
  const url = qs
    ? `${API_BASE}/admin/feedback?${qs}`
    : `${API_BASE}/admin/feedback`;
  const response = await fetch(url, {
    headers: getAuthHeaders(),
  });
  return handleResponse<AdminFeedbackList>(response);
}

// --- Events ---------------------------------------------------------------

/**
 * The events on the bill, from the announcement until, once over, a later
 * event is announced: the seasons still to come or running first, then the
 * finished ones.
 */
export async function fetchEvents(): Promise<EventSummary[]> {
  const response = await fetch(`${API_BASE}/events`, {
    headers: getAuthHeaders(),
  });
  return handleResponse<EventSummary[]>(response);
}

/** Everything the event page needs, in one request. */
export async function fetchEvent(
  slug: string,
  customFetch: typeof fetch = fetch,
): Promise<EventDetail> {
  const response = await customFetch(
    `${API_BASE}/events/${encodeURIComponent(slug)}`,
    {
      headers: getAuthHeaders(),
    },
  );
  return handleResponse<EventDetail>(response);
}

/** Where an event stage stands: its current race, and whether it is over. */
export interface StageCurrentRace {
  race_id: string | null;
  done: boolean;
}

/** The race an event stage is on now, for scenes that follow a stage. */
export async function fetchStageCurrentRace(
  slug: string,
  stageKey: string,
  customFetch: typeof fetch = fetch,
): Promise<StageCurrentRace> {
  const response = await customFetch(
    `${API_BASE}/events/${encodeURIComponent(slug)}/stages/${encodeURIComponent(stageKey)}/current-race`,
    {
      headers: getAuthHeaders(),
    },
  );
  return handleResponse<StageCurrentRace>(response);
}

/** Say you are in for an event: the ladder lists you before you run. */
export async function signUpForEvent(slug: string): Promise<void> {
  const response = await fetch(
    `${API_BASE}/events/${encodeURIComponent(slug)}/signup`,
    { method: "POST", headers: getAuthHeaders() },
  );
  if (!response.ok) {
    const error: ApiError = await response
      .json()
      .catch(() => ({ detail: "Unknown error" }));
    throw new Error(formatApiErrorDetail(error.detail));
  }
}

/** Take your word back; a runner who scored stays on the ladder through their runs. */
export async function withdrawFromEvent(slug: string): Promise<void> {
  const response = await fetch(
    `${API_BASE}/events/${encodeURIComponent(slug)}/signup`,
    { method: "DELETE", headers: getAuthHeaders() },
  );
  if (!response.ok) {
    const error: ApiError = await response
      .json()
      .catch(() => ({ detail: "Unknown error" }));
    throw new Error(formatApiErrorDetail(error.detail));
  }
}

export async function fetchAdminEvents(): Promise<AdminEvent[]> {
  const response = await fetch(`${API_BASE}/admin/events`, {
    headers: getAuthHeaders(),
  });
  return handleResponse<AdminEvent[]>(response);
}

/** Create or update an event; the document is the full event including its config. */
export async function upsertAdminEvent(
  doc: Record<string, unknown>,
): Promise<AdminEvent> {
  const response = await fetch(`${API_BASE}/admin/events`, {
    method: "POST",
    headers: { ...getAuthHeaders(), "Content-Type": "application/json" },
    body: JSON.stringify(doc),
  });
  return handleResponse<AdminEvent>(response);
}

/** Preview every reward block of an event: who would get what, and what waits. */
export async function fetchAdminEventRewards(
  eventId: string,
): Promise<EventRewards> {
  const response = await fetch(`${API_BASE}/admin/events/${eventId}/rewards`, {
    headers: getAuthHeaders(),
  });
  return handleResponse<EventRewards>(response);
}

/** Grant one reward block (a bracket's seated runners or its champion). */
export async function grantAdminEventRewards(
  eventId: string,
  bracketKey: string,
  role: "seated" | "champion",
): Promise<EventRewardGrant> {
  const response = await fetch(
    `${API_BASE}/admin/events/${eventId}/rewards/${encodeURIComponent(bracketKey)}/${role}`,
    { method: "POST", headers: getAuthHeaders() },
  );
  return handleResponse<EventRewardGrant>(response);
}

/** Attach a race to an event slot, or detach it with a null event id. */
export async function attachRaceToEvent(
  raceId: string,
  eventId: string | null,
  slot: string | null,
): Promise<Race> {
  const response = await fetch(`${API_BASE}/admin/races/${raceId}/event`, {
    method: "POST",
    headers: { ...getAuthHeaders(), "Content-Type": "application/json" },
    body: JSON.stringify({ event_id: eventId, slot }),
  });
  return handleResponse<Race>(response);
}
