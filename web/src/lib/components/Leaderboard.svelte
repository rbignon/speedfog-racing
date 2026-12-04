<script lang="ts">
  import type { User } from "$lib/api";
  import type { WsParticipant } from "$lib/websocket";
  import { SvelteSet } from "svelte/reactivity";
  import UserLink from "./UserLink.svelte";
  import {
    relayHolderLine,
    relayMemberLabel,
    relayMemberState,
  } from "$lib/relay";
  import { PLAYER_COLORS } from "$lib/dag/constants";
  import LiveBadge from "./LiveBadge.svelte";
  import RelayStateIcon from "./RelayStateIcon.svelte";
  import SkullIcon from "./SkullIcon.svelte";
  import { rewards } from "$lib/stores/rewards.svelte";
  import WeaponsPopover from "./WeaponsPopover.svelte";
  import { aggregateAllCombos } from "$lib/weapons";
  import { formatGapCompact } from "$lib/gap";
  import { RUN_KIND_TITLES } from "$lib/speedrun";

  interface Props {
    participants: WsParticipant[];
    totalLayers?: number | null;
    mode?: "running" | "finished";
    zoneNames?: Map<string, string> | null;
    // Gates display of the competitor info that would spoil an in-progress
    // run: current zone, death count, weapon loadout. The owning page
    // computes this from race state (status, my participant, late-join
    // window, private-DAG flag, organizer override). The IGT, status, and
    // identity remain visible regardless.
    showRunDetails?: boolean;
    // Deathless race: an abandoned participant with at least one death was
    // eliminated by the rule, shown as "Dead" instead of "Abandoned".
    deathless?: boolean;
    // The rows' points can still move (an open event qualifier scores its
    // settled runs as they settle): shown in gold instead of green.
    provisionalPoints?: boolean;
    // Cheat detection: ids of runners whose mod reported game debug flags.
    // Each gets a "Flagged" chip. Only the race page passes it, and only to
    // the race organizer and admins.
    flaggedIds?: string[];
    // Disqualification reasons the viewer may see, by participant id; shown
    // as the DQ tag's tooltip.
    disqualificationReasons?: Record<string, string>;
    // Blind, Replay or Unranked chip per row, by participant id: a list that
    // mixes runs played on an unknown seed, replays of a known one and runs
    // that count on no board.
    runKinds?: Record<string, "blind" | "replay" | "unranked">;
    // Each row's place by participant id, when it is not the row's position
    // (shared places, rows without one): a null place shows none and dims
    // the row. Without it, rows count 1, 2, 3.
    ranks?: Record<string, number | null>;
    // Relay races: participant id to user, to link the members of an
    // unfolded team to their profile (a plain name without it).
    memberUsers?: Record<string, User>;
    selectedIds?: Set<string>;
    onToggle?: (id: string, ctrlKey: boolean) => void;
    onClearSelection?: () => void;
  }

  let {
    participants,
    totalLayers = null,
    mode = "running",
    zoneNames = null,
    showRunDetails = false,
    deathless = false,
    provisionalPoints = false,
    flaggedIds = [],
    disqualificationReasons = {},
    runKinds = {},
    ranks,
    memberUsers = {},
    selectedIds,
    onToggle,
    onClearSelection,
  }: Props = $props();

  let hasSelection = $derived(selectedIds != null && selectedIds.size > 0);

  // A team shows its members until the viewer folds it. The folded teams, by
  // row id: kept here, outside the row objects, so it survives their
  // replacement and the re-ordering.
  const folded = new SvelteSet<string>();

  function toggleFolded(id: string) {
    if (!folded.delete(id)) folded.add(id);
  }

  function zoneName(zone: string | null): string | null {
    if (!zone || !zoneNames) return null;
    const name = zoneNames.get(zone);
    if (!name) return null;
    const short = name.includes(" - ") ? name.split(" - ").pop()! : name;
    if (short.length > 20) return short.slice(0, 19) + "\u2026";
    return short;
  }

  function playerColor(participant: WsParticipant): string {
    return PLAYER_COLORS[participant.color_index % PLAYER_COLORS.length];
  }

  function formatIgt(ms: number): string {
    const totalSeconds = Math.floor(ms / 1000);
    const hours = Math.floor(totalSeconds / 3600);
    const minutes = Math.floor((totalSeconds % 3600) / 60);
    const seconds = totalSeconds % 60;
    if (hours > 0) {
      return `${hours}:${minutes.toString().padStart(2, "0")}:${seconds.toString().padStart(2, "0")}`;
    }
    return `${minutes}:${seconds.toString().padStart(2, "0")}`;
  }

  function templateFor(participant: WsParticipant) {
    const id = participant.equipped_name_template_id;
    if (!id || id === "default") return null;
    return rewards.lookupTemplate(id);
  }

  // The player's line color never colors the name: without a template the
  // name stays default ink, the line lives on the row's left border.
  function nameStyleFor(participant: WsParticipant): string {
    const t = templateFor(participant);
    const parts: string[] = [];
    if (t?.gradient) {
      parts.push(
        `background: linear-gradient(90deg, ${t.gradient[0]}, ${t.gradient[1]});`,
        "-webkit-background-clip: text;",
        "background-clip: text;",
        "color: transparent;",
        "padding-inline-end: 0.1em;",
      );
    } else if (t?.color) {
      parts.push(`color: ${t.color};`);
    }
    if (t?.name_css) {
      parts.push(t.name_css);
    }
    return parts.join(" ");
  }

  function backgroundStyleFor(participant: WsParticipant): string {
    const t = templateFor(participant);
    return t?.background_css ? `background: ${t.background_css};` : "";
  }
</script>

<svelte:window
  onkeydown={(e) => {
    // An Escape a widget already handled (e.g. the gap chart releasing a
    // pinned depth) is not a request to drop the selection.
    if (
      e.key === "Escape" &&
      !e.defaultPrevented &&
      hasSelection &&
      onClearSelection
    ) {
      onClearSelection();
    }
  }}
/>

<div class="leaderboard">
  {#if participants.length === 0}
    <p class="empty">No participants yet</p>
  {:else}
    <ol class="list" class:has-selection={hasSelection}>
      {#each participants as participant, index (participant.id)}
        {@const color = playerColor(participant)}
        {@const badge = rewards.lookupBadge(participant.equipped_badge_id)}
        {@const isPlaying = participant.status === "playing"}
        {@const isAbandoned = participant.status === "abandoned"}
        {@const isDisqualified = participant.status === "disqualified"}
        {@const isDead =
          isAbandoned && deathless && participant.death_count > 0}
        {@const isFinished = participant.status === "finished"}
        {@const isPreRace =
          participant.status === "ready" || participant.status === "registered"}
        {@const isTeam = !!participant.relay_members}
        {@const isUnfolded = isTeam && !folded.has(participant.id)}
        {@const isSelected = selectedIds?.has(participant.id) ?? false}
        {@const runKind = runKinds[participant.id]}
        {@const rank = ranks ? ranks[participant.id] : index + 1}
        {@const zone =
          isPlaying && showRunDetails
            ? zoneName(participant.current_zone)
            : null}
        {@const holderLine = isTeam
          ? relayHolderLine(participant, zone, !isUnfolded)
          : null}
        <!-- svelte-ignore a11y_no_noninteractive_tabindex -->
        <li
          class="participant"
          class:abandoned={isAbandoned}
          class:obsolete={rank === null && runKind !== "unranked"}
          class:selected={isSelected}
          style="--player-color: {color}; {backgroundStyleFor(participant)}"
          onclick={(e) => onToggle?.(participant.id, e.ctrlKey || e.metaKey)}
          role={onToggle ? "button" : undefined}
          tabindex={onToggle ? 0 : undefined}
        >
          {#if onToggle && hasSelection}
            <button
              type="button"
              class="select-box"
              class:checked={isSelected}
              aria-pressed={isSelected}
              aria-label="Toggle {participant.twitch_display_name ||
                participant.twitch_username} for comparison"
              title="Add to comparison"
              onclick={(e) => {
                e.stopPropagation();
                onToggle?.(participant.id, true);
              }}
              >{#if isSelected}✓{/if}</button
            >
          {/if}
          <span class="rank"
            >{#if rank != null}{rank}.{/if}</span
          >
          <div class="info">
            <div class="name-row">
              <span class="name name-container">
                {#if isTeam}
                  <button
                    type="button"
                    class="team-toggle"
                    aria-expanded={isUnfolded}
                    title={isUnfolded ? "Fold the team" : "Show the members"}
                    onclick={(e) => {
                      e.stopPropagation();
                      toggleFolded(participant.id);
                    }}
                  >
                    <span class="chevron" aria-hidden="true"
                      >{isUnfolded ? "\u25BE" : "\u25B8"}</span
                    >
                    {#if mode === "running" && (isPlaying || isPreRace)}
                      <span
                        class="conn-dot"
                        class:connected={participant.mod_connected}
                        class:offline={!participant.mod_connected &&
                          !!participant.relay_holder}
                        class:no-holder={isPlaying && !participant.relay_holder}
                        role="img"
                        aria-label={participant.mod_connected
                          ? "Mod connected"
                          : "Mod disconnected"}
                        title={participant.mod_connected
                          ? "Mod connected"
                          : "Mod disconnected"}
                      ></span>
                    {/if}<span
                      >{participant.twitch_display_name ||
                        participant.twitch_username}</span
                    >
                  </button>
                {:else}
                  <a
                    href="/user/{participant.twitch_username}"
                    target="_blank"
                    class="name-link"
                    style={nameStyleFor(participant)}
                    onclick={(e) => e.stopPropagation()}
                  >
                    {#if mode === "running" && (isPlaying || isPreRace)}
                      <span
                        class="conn-dot"
                        class:connected={participant.mod_connected}
                        title={participant.mod_connected
                          ? "Mod connected"
                          : "Mod disconnected"}
                      ></span>
                    {/if}<span
                      >{participant.twitch_display_name ||
                        participant.twitch_username}</span
                    >
                  </a>
                {/if}
                {#if badge}
                  <img
                    src="/badges/{badge.icon_filename}"
                    alt={badge.name}
                    title={badge.name}
                    class="participant-badge"
                  />
                {/if}
              </span>
              {#if participant.is_live}
                <LiveBadge
                  href={participant.stream_url ??
                    `https://twitch.tv/${participant.twitch_username}`}
                  small
                  onclick={(e) => e.stopPropagation()}
                />
              {/if}
              {#if runKind}
                <span
                  class="chip run-chip"
                  class:blind={runKind === "blind"}
                  class:replay={runKind === "replay"}
                  class:unranked={runKind === "unranked"}
                  title={runKind === "unranked"
                    ? "Items, seen seed, reset or re-rolled race: counts on no board"
                    : RUN_KIND_TITLES[runKind]}
                  >{runKind === "blind"
                    ? "Blind"
                    : runKind === "replay"
                      ? "Replay"
                      : "Unranked"}</span
                >
              {/if}
              {#if flaggedIds.includes(participant.id)}
                <span class="chip flagged-chip" title="Cheat tool detected"
                  >Flagged</span
                >
              {/if}
              {#if participant.daily_points != null}
                <!-- The server scores only settled runs (a closed daily's
                     field, an open qualifier's finished and abandoned runs),
                     so points never displace a run in progress's layer; the
                     abandoner's layer sits on the Abandoned line below. -->
                <span
                  class="points-earned"
                  class:provisional={provisionalPoints}
                  title={provisionalPoints
                    ? "Provisional: moves as more runs settle"
                    : undefined}>+{participant.daily_points}</span
                >
              {:else if isPlaying}
                <span class="layer-fraction"
                  >{Math.min(
                    participant.current_layer + 1,
                    totalLayers || Infinity,
                  )}{totalLayers ? `/${totalLayers}` : ""}</span
                >
              {:else if isFinished && mode === "running"}
                <span class="finish-icon">✓</span>
              {/if}
            </div>
            {#if isDisqualified}
              <span
                class="zone abandoned-label dq-label"
                title={disqualificationReasons[participant.id] ?? ""}>DQ</span
              >
            {:else if isAbandoned}
              <span class="zone abandoned-label">
                <span>{isDead ? "Dead" : "DNF"}</span>
                {#if totalLayers}
                  <span class="abandoned-layers"
                    >{Math.min(
                      participant.current_layer + 1,
                      totalLayers,
                    )}/{totalLayers}</span
                  >
                {/if}
              </span>
            {:else if holderLine}
              <span
                class="zone"
                class:baton-free={!participant.relay_holder}
                title={zone
                  ? (zoneNames?.get(participant.current_zone ?? "") ?? "")
                  : ""}>{holderLine}</span
              >
            {:else if zone}
              <span
                class="zone"
                title={zoneNames?.get(participant.current_zone ?? "") ?? ""}
                >{zone}</span
              >
            {/if}
            <span class="stats">
              {#if isPlaying || isAbandoned || isFinished}
                <span class="time" class:finished-time={isFinished}
                  >{formatIgt(participant.igt_ms)}</span
                >
                {#if participant.gap_ms != null && !hasSelection}
                  <span
                    class="gap"
                    class:ahead={participant.gap_ms < 0}
                    class:behind={participant.gap_ms > 0}
                    >{formatGapCompact(participant.gap_ms)}</span
                  >
                {/if}
                <span class="stats-right">
                  {#if showRunDetails && participant.death_count > 0}
                    <span class="death-count">
                      <SkullIcon />
                      {participant.death_count}</span
                    >
                  {/if}
                  {#if showRunDetails && participant.zone_history}
                    {@const combos = aggregateAllCombos(
                      participant.zone_history,
                    )}
                    {#if combos.length > 0}
                      <WeaponsPopover
                        {combos}
                        minPercent={1}
                        title="{participant.twitch_display_name ??
                          participant.twitch_username}'s loadout"
                      />
                    {/if}
                  {/if}
                </span>
              {:else if !isDisqualified}
                <span class="status-text">{participant.status}</span>
              {/if}
            </span>
            {#if isUnfolded}
              <ul class="team-members">
                {#each participant.relay_members ?? [] as member (member.participant_id)}
                  {@const state = relayMemberState(
                    member,
                    participant.relay_holder_id,
                  )}
                  {@const label = relayMemberLabel(
                    member,
                    participant.relay_holder_id,
                    isDisqualified,
                  )}
                  {@const settled = state === "finished" || state === "out"}
                  <li class="team-member" class:holder={state === "playing"}>
                    {#if mode === "running"}
                      <!-- The member's connection while they play, wait or
                           are ready; kept hidden for a member finished or out,
                           so the names stay aligned. -->
                      {@const connection = member.online
                        ? "Mod connected"
                        : "Mod disconnected"}
                      <span
                        class="member-dot"
                        class:online={member.online}
                        class:none={settled}
                        role={settled ? undefined : "img"}
                        aria-label={settled ? undefined : connection}
                        title={settled ? undefined : connection}
                      ></span>
                    {/if}
                    {#if memberUsers[member.participant_id]}
                      <!-- svelte-ignore a11y_click_events_have_key_events, a11y_no_static_element_interactions -->
                      <span
                        class="member-name"
                        onclick={(e) => e.stopPropagation()}
                        ><UserLink
                          user={memberUsers[member.participant_id]}
                          newTab
                        /></span
                      >
                    {:else}
                      <span class="member-name">{member.name}</span>
                    {/if}
                    {#if member.is_live}
                      {@const login =
                        memberUsers[member.participant_id]?.twitch_username}
                      {#if member.stream_url || login}
                        <LiveBadge
                          href={member.stream_url ??
                            `https://twitch.tv/${login}`}
                          small
                          onclick={(e) => e.stopPropagation()}
                        />
                      {/if}
                    {/if}
                    <span class="member-state {state}" title={label}
                      ><RelayStateIcon {state} {label} /></span
                    >
                    <span class="member-zones" title="Zones counted / cap"
                      >{member.zones}{participant.relay_cap != null
                        ? `/${participant.relay_cap}`
                        : ""}</span
                    >
                  </li>
                {/each}
              </ul>
            {/if}
          </div>
        </li>
      {/each}
    </ol>
  {/if}

  {#if hasSelection && onClearSelection}
    <button type="button" class="clear-pill" onclick={onClearSelection}>
      <span class="count">{selectedIds!.size}</span> selected ×
    </button>
  {/if}
</div>

<style>
  .leaderboard {
    flex: 1;
    min-height: 0;
    display: flex;
    flex-direction: column;
    position: relative;
  }

  .select-box {
    width: 15px;
    height: 15px;
    flex-shrink: 0;
    padding: 0;
    border-radius: 2px;
    border: 1px solid var(--color-border);
    background: transparent;
    display: flex;
    align-items: center;
    justify-content: center;
    font-family: inherit;
    font-size: 0.65rem;
    line-height: 1;
    font-weight: 900;
    color: transparent;
    cursor: pointer;
    opacity: 0.4;
    /* Tighten the gap to the rank column (the row gap is 0.6rem). */
    margin-right: -0.25rem;
    transition:
      opacity var(--transition),
      background var(--transition),
      border-color var(--transition);
  }

  .participant:hover .select-box {
    opacity: 1;
  }

  .select-box:hover {
    border-color: var(--color-text-secondary);
  }

  .select-box.checked {
    opacity: 1;
    background: var(--player-color);
    border-color: var(--player-color);
    color: var(--color-ink-on-accent);
  }

  .clear-pill {
    position: absolute;
    bottom: 0.6rem;
    right: 0.6rem;
    z-index: 5;
    display: inline-flex;
    align-items: center;
    gap: 0.35rem;
    padding: 0.25rem 0.7rem;
    background: var(--color-surface-elevated);
    border: 1px solid var(--color-border);
    border-radius: 999px;
    color: var(--color-text-secondary);
    font-family: inherit;
    font-size: var(--font-size-sm);
    cursor: pointer;
    box-shadow: 0 2px 8px rgba(0, 0, 0, 0.4);
    transition:
      color var(--transition),
      border-color var(--transition);
  }

  .clear-pill:hover {
    color: var(--color-text);
    border-color: var(--color-text-secondary);
  }

  .clear-pill .count {
    color: var(--color-text);
    font-weight: 600;
  }

  .list {
    list-style: none;
    padding: 0;
    margin: 0;
    display: flex;
    flex-direction: column;
    overflow-y: auto;
    flex: 1;
    border-top: 1px solid var(--color-border);
  }

  .list.has-selection {
    /* Leave room so the last row can scroll clear of the floating clear pill. */
    padding-bottom: 2.75rem;
  }

  .participant {
    position: relative;
    display: flex;
    align-items: center;
    gap: 0.6rem;
    padding: 0.55rem 0.5rem 0.6rem 0.9rem;
    border-bottom: 1px solid var(--color-border);
    transition: background var(--transition);
    cursor: pointer;
  }

  /* The player's metro line: a 3px inset bar, never the name itself */
  .participant::before {
    content: "";
    position: absolute;
    left: 0;
    top: 9px;
    bottom: 9px;
    width: 3px;
    background: var(--player-color);
  }

  .participant:hover {
    background: var(--color-surface-elevated);
  }

  .participant.selected {
    background: var(--color-surface-elevated);
  }

  .participant.abandoned {
    opacity: 0.55;
  }

  /* A ranked row without a place: dimmed like the speedrun boards' obsolete
     rows, the player's line left as it is. An Unranked row is not dimmed. */
  .participant.obsolete .info {
    opacity: 0.6;
  }

  .rank {
    width: 20px;
    flex-shrink: 0;
    font-family: var(--font-mono);
    font-size: 0.72rem;
    text-align: right;
    color: var(--color-text-secondary);
  }

  .info {
    flex: 1;
    min-width: 0;
  }

  .name {
    display: block;
    font-weight: 500;
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
  }

  .name-link {
    display: inline;
    text-decoration: none;
    color: inherit;
  }

  .name-link:hover {
    text-decoration: underline;
  }

  /* A team's name: a button that folds the members, looking like the name. */
  .team-toggle {
    display: inline;
    padding: 0;
    border: 0;
    background: none;
    font: inherit;
    color: inherit;
    cursor: pointer;
  }

  .team-toggle:focus-visible {
    outline: 2px solid var(--color-purple);
    outline-offset: 2px;
  }

  .team-toggle:hover {
    color: var(--color-text-secondary);
  }

  .chevron {
    display: inline-block;
    width: 0.9rem;
    opacity: 0.6;
  }

  .team-members {
    list-style: none;
    margin: 0.45rem 0 0.1rem;
    padding: 0.4rem 0 0;
    border-top: 1px solid var(--color-border);
    display: flex;
    flex-direction: column;
    gap: 0.3rem;
    font-size: var(--font-size-sm);
  }

  .team-member {
    display: flex;
    align-items: baseline;
    gap: 0.5rem;
  }

  .member-name {
    flex: 1;
    min-width: 0;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }

  /* The holder's row, tinted in the team color (--player-color, set on the
     team row), the negative margin keeping its text in line with the others. */
  .team-member.holder {
    background: color-mix(in srgb, var(--player-color) 16%, transparent);
    border-radius: 4px;
    margin: 0 -0.35rem;
    padding: 0.1rem 0.35rem;
  }

  .team-member.holder .member-name {
    font-weight: 700;
  }

  /* A member's connection dot, the size of the team row's; the negative
     margin brings it as close to the name as the team row's dot is. */
  .member-dot {
    width: 6px;
    height: 6px;
    border-radius: 50%;
    background: var(--color-danger);
    flex-shrink: 0;
    align-self: center;
    margin-right: -0.1rem;
  }

  .member-dot.online {
    background: var(--color-success);
  }

  .member-dot.none {
    visibility: hidden;
  }

  .member-state {
    display: inline-flex;
    align-self: center;
    flex-shrink: 0;
  }

  .member-state.playing {
    color: var(--player-color);
  }

  .member-state.waiting {
    color: var(--color-text-disabled);
  }

  .member-state.ready,
  .member-state.finished {
    color: var(--color-success);
  }

  .member-state.out {
    color: var(--color-danger);
  }

  .member-zones {
    flex-shrink: 0;
    min-width: 1.9rem;
    text-align: right;
    font-family: var(--font-mono);
    font-size: 0.72rem;
    color: var(--color-text-secondary);
  }

  .stats {
    display: flex;
    align-items: center;
    gap: 0.4rem;
    font-family: var(--font-mono);
    font-size: 0.75rem;
    color: var(--color-text-secondary);
  }

  /* Fixed-width time column so the gap that follows lands in the same place on
     every row, independent of time length (M:SS vs H:MM:SS) or death count.
     Sized to fit a single-digit-hour H:MM:SS at the mono stats size; a 10h+
     run would grow past it and nudge only that row's gap, which is
     implausible for this domain. */
  .time {
    flex: 0 0 auto;
    min-width: 3.4rem;
  }

  .stats-right {
    display: inline-flex;
    align-items: center;
    gap: 6px;
    flex-shrink: 0;
    white-space: nowrap;
    margin-left: auto;
  }

  .gap {
    flex-shrink: 0;
    font-family: var(--font-mono);
  }

  .gap.ahead {
    color: var(--color-success);
  }

  .gap.behind {
    color: var(--color-gold);
  }

  .finished-time {
    color: var(--color-success);
    font-weight: 500;
    font-family: var(--font-mono);
  }

  .status-text {
    text-transform: capitalize;
  }

  .finish-icon {
    color: var(--color-success);
    font-size: 1.2rem;
    flex-shrink: 0;
    margin-left: auto;
  }

  .points-earned {
    color: var(--color-success);
    font-family: var(--font-mono);
    font-size: var(--font-size-sm);
    font-weight: 500;
    flex-shrink: 0;
    margin-left: auto;
  }

  /* Points still move while the race is open: gold, as on the event ladder */
  .points-earned.provisional {
    color: var(--color-gold);
  }

  .death-count {
    color: var(--color-danger);
    white-space: nowrap;
    margin-left: 0.25em;
  }

  .zone.abandoned-label {
    color: var(--color-text-secondary);
    display: flex;
    align-items: baseline;
    justify-content: space-between;
    gap: 0.5rem;
  }

  .abandoned-layers {
    flex-shrink: 0;
    font-family: var(--font-mono);
    font-size: 0.72rem;
  }

  .name-row {
    display: flex;
    align-items: baseline;
    gap: 0.5rem;
  }

  .name-row .name {
    flex: 0 1 auto;
    min-width: 0;
  }

  .layer-fraction {
    font-family: var(--font-mono);
    font-size: 0.72rem;
    color: var(--color-text-secondary);
    flex-shrink: 0;
    margin-left: auto;
  }

  .zone {
    display: block;
    font-size: var(--font-size-sm);
    color: var(--color-text);
    font-weight: 500;
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
  }

  .conn-dot {
    display: inline-block;
    width: 6px;
    height: 6px;
    border-radius: 50%;
    background: var(--color-text-disabled, #555);
    margin-right: 0.4rem;
    vertical-align: middle;
  }

  .conn-dot.connected {
    background: var(--color-success, #22c55e);
  }

  /* A relay team's dot is its holder's: red when the holder's mod is not
     connected (a solo row's stays grey), hidden in place while the baton is
     free, so the team name does not shift. */
  .conn-dot.offline {
    background: var(--color-danger);
  }

  .conn-dot.no-holder {
    visibility: hidden;
  }

  .zone.baton-free {
    color: var(--color-warning);
  }

  .empty {
    color: var(--color-text-disabled);
    font-style: italic;
  }

  .zone.dq-label {
    color: var(--color-danger);
  }

  /* The speedrun boards' Run column chip, sized down for the row. */
  .run-chip {
    flex-shrink: 0;
    margin-left: auto;
    padding: 0.05rem 0.35rem;
    font-size: 0.6rem;
  }

  .run-chip.blind {
    color: var(--color-success);
    border-color: color-mix(in srgb, var(--color-success) 60%, transparent);
  }

  .run-chip.replay {
    color: var(--color-purple);
    border-color: color-mix(in srgb, var(--color-purple) 60%, transparent);
  }

  .run-chip.unranked {
    color: var(--color-text-secondary);
    border-color: color-mix(
      in srgb,
      var(--color-text-secondary) 60%,
      transparent
    );
  }

  .flagged-chip {
    border-color: var(--color-danger);
    color: var(--color-danger);
    padding: 0.05rem 0.4rem;
  }

  .participant-badge {
    width: 18px;
    height: 18px;
    vertical-align: middle;
    margin-left: 0.25rem;
    flex-shrink: 0;
  }
</style>
