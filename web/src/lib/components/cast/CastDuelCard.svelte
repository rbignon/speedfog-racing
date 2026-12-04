<script lang="ts">
  import { isOutOfRace } from "$lib/format";
  import type { Rect } from "$lib/cast/layout";
  import type { WsParticipant } from "$lib/websocket";
  import { PLAYER_COLORS } from "$lib/dag/constants";
  import { rewards } from "$lib/stores/rewards.svelte";
  import SkullIcon from "$lib/components/SkullIcon.svelte";
  import RelayStateIcon from "$lib/components/RelayStateIcon.svelte";
  import type { RelayRosterLine } from "$lib/relay";

  interface Props {
    participant: WsParticipant;
    rank: number;
    avatarUrl: string | null;
    rect: Rect;
    /** The right card faces inward, toward the versus block, the same way
     * the quad scene's right column mirrors its cards toward their POV. */
    mirrored: boolean;
    /** Rank 1: brass border and rank digit, like RunnerCard. */
    leader: boolean;
    /** The race's own status: before the start the card carries no rank
     * and no leader brass (join order is the only order there is). */
    raceStatus: string;
    /** Node id -> label name (`DagNode.labelName`), from the seed's own
     * graph: `current_zone` on the wire is a graph node id, never a display
     * string. On a miss the zone line is left blank, same as RunnerCard's
     * zoneLabel. */
    zoneNames?: Map<string, string> | null;
    /** What the runner is wielding, already resolved to display names
     * ("Moonveil + Misericorde"); empty hides the line (catalogue still
     * loading, or nothing observed yet). No upgrade level on purpose:
     * competitive modes play at max upgrade, so it would be noise. */
    weapons?: string;
    /** A relay team's roster (`relaySeatCard`): non-empty, the card is the
     * team's, tightened to fit its 196px: the team name in its color (no
     * name template, no badge), the holder line, the zone, the weapons on
     * one line and the roster in two columns (three from five members). */
    roster?: RelayRosterLine[];
    /** The member the team's POV shows, named on the holder line. */
    holderName?: string | null;
  }

  let {
    participant,
    rank,
    avatarUrl,
    rect,
    mirrored,
    leader,
    raceStatus,
    zoneNames = null,
    weapons = "",
    roster = [],
    holderName = null,
  }: Props = $props();

  let isTeam = $derived(roster.length > 0);

  let color = $derived(
    PLAYER_COLORS[participant.color_index % PLAYER_COLORS.length],
  );
  let badge = $derived(rewards.lookupBadge(participant.equipped_badge_id));
  let ranked = $derived(raceStatus !== "setup");

  function displayName(p: WsParticipant): string {
    return p.twitch_display_name || p.twitch_username;
  }

  function templateFor(p: WsParticipant) {
    const id = p.equipped_name_template_id;
    if (!id || id === "default") return null;
    return rewards.lookupTemplate(id);
  }

  // Applied through a Svelte style binding, never concatenated into HTML: a
  // template's name_css can carry a double-quoted value (the Pioneer
  // template's "Times New Roman"), which would close an HTML-built style
  // attribute and silently drop the whole style. Mirrors RunnerCard's
  // nameStyleFor.
  function nameStyleFor(p: WsParticipant): string {
    const t = templateFor(p);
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

  // A route label is shortened to its last leg, but no character cap: the
  // CSS ellipsizes at the card's real width, which a count can only guess.
  function zoneLabel(zone: string | null): string {
    if (!zone) return "";
    const name = zoneNames?.get(zone);
    if (!name) return "";
    return name.includes(" - ") ? name.split(" - ").pop()! : name;
  }

  // Duplicated in every card that shows an IGT (RunnerCard, CastLog, ...),
  // this codebase's established way of formatting one rather than a shared
  // helper.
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

  // The card has no Gap row to carry a runner's state, so the zone line
  // does. A bare zone under a runner who is out would read as if they were
  // still racing there: their DNF/DQ goes before it, in the same quiet
  // secondary tone the standings use, the zone still saying where they
  // stopped. Every finisher stands in the final boss's zone, so a finish
  // replaces it.
  let zoneLine = $derived.by(() => {
    if (participant.status === "finished") return "Finished";
    const zone = zoneLabel(participant.current_zone);
    const state =
      participant.status === "disqualified"
        ? "DQ"
        : participant.status === "abandoned"
          ? "DNF"
          : null;
    if (!state) return zone;
    return zone ? `${state}: ${zone}` : state;
  });
</script>

<div
  class="dcard"
  class:mirror={mirrored}
  class:lead={leader && ranked}
  class:team={isTeam}
  style="left: {rect.x}px; top: {rect.y}px; width: {rect.w}px; height: {rect.h}px; --c: {color};"
>
  <div class="dhead">
    {#if avatarUrl}
      <img class="dav" src={avatarUrl} alt="" />
    {:else}
      <div class="dav placeholder"></div>
    {/if}
    <div class="dwho">
      <span class="dname" style={isTeam ? "" : nameStyleFor(participant)}
        >{displayName(participant)}{#if badge && !isTeam}<img
            src="/badges/{badge.icon_filename}"
            alt={badge.name}
            title={badge.name}
            class="dbadge"
          />{/if}</span
      >
      {#if isTeam && holderName}
        <span class="dhold"
          ><RelayStateIcon
            state="playing"
            label="Holding the baton"
            size={16}
          /><span class="dhold-name">{holderName}</span></span
        >
      {/if}
      <span
        class="dzone"
        class:out={isOutOfRace(participant.status)}
        class:finished={participant.status === "finished"}>{zoneLine}</span
      >
    </div>
    <span class="drk">{ranked ? rank : ""}</span>
  </div>
  {#if weapons}
    <span class="dweap">{weapons}</span>
  {/if}
  {#if isTeam}
    <div class="droster" class:wide={roster.length > 4}>
      {#each roster as line (line.participantId)}
        <div class="drl" class:hold={line.state === "playing"}>
          <RelayStateIcon state={line.state} label={line.label} size={14} />
          <span class="drl-name">{line.name}</span>
          <span class="drl-zones"
            ><b>{line.zones}</b>{#if line.cap != null}/{line.cap}{/if}</span
          >
        </div>
      {/each}
    </div>
  {/if}
  <!-- Depth lives in the versus block beside the card, each side's in the
       column next to its own runner: the card keeps what only it shows. -->
  <div class="dstats">
    <div class="dstat">
      <span class="dk">Deaths</span>
      <span class="dv"><SkullIcon size={19} />{participant.death_count}</span>
    </div>
    <div class="dstat">
      <span class="dk">IGT</span>
      <span class="dv digt" class:finished={participant.status === "finished"}
        >{formatIgt(participant.igt_ms)}</span
      >
    </div>
  </div>
</div>

<style>
  .dcard {
    position: absolute;
    display: flex;
    flex-direction: column;
    justify-content: space-between;
    padding: 14px 16px;
    background: var(--color-surface);
    border: 1px solid var(--color-border);
    overflow: hidden;
  }

  /* The route colour runs along the card's top edge, the same line colour
   * as the POV frame it stands beneath. */
  .dcard::before {
    content: "";
    position: absolute;
    left: -1px;
    right: -1px;
    top: -1px;
    height: 3px;
    background: var(--c, var(--color-gold));
  }

  .dcard.lead {
    border: 2px solid var(--color-gold);
    /* Literal fallback first: OBS builds in the field still ship Chromium
     * 103, which predates color-mix() (needs 111), and an unsupported value
     * anywhere in a shorthand drops the whole declaration, not just that
     * stop. */
    background:
      linear-gradient(
        180deg,
        rgba(200, 164, 78, 0.1),
        rgba(200, 164, 78, 0.03)
      ),
      var(--color-surface);
    background:
      linear-gradient(
        180deg,
        color-mix(in srgb, var(--color-gold) 10%, transparent),
        color-mix(in srgb, var(--color-gold) 3%, transparent)
      ),
      var(--color-surface);
  }

  .dhead {
    display: flex;
    align-items: center;
    gap: 14px;
    min-height: 0;
  }

  .dav {
    width: 72px;
    height: 72px;
    object-fit: cover;
    border: 2px solid var(--c);
    flex-shrink: 0;
  }

  .dav.placeholder {
    background: var(--color-border);
  }

  .dwho {
    flex: 1;
    min-width: 0;
    display: flex;
    flex-direction: column;
  }

  .dname {
    font-family: var(--font-display);
    font-weight: 600;
    font-size: 30px;
    letter-spacing: 0.02em;
    line-height: 1.05;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }

  .dbadge {
    width: 22px;
    height: 22px;
    margin-left: 0.25rem;
    vertical-align: middle;
  }

  .dzone {
    margin-top: 2px;
    font-size: 20px;
    color: var(--color-text-secondary);
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }

  .dzone.finished {
    color: var(--color-info);
  }

  .drk {
    font-family: var(--font-mono);
    font-size: 42px;
    font-weight: 600;
    line-height: 1;
    color: var(--color-text-secondary);
    flex-shrink: 0;
  }

  .dcard.lead .drk {
    color: var(--color-gold);
  }

  .dstats {
    display: flex;
    align-items: baseline;
    justify-content: space-between;
    gap: 12px;
    padding-top: 10px;
    border-top: 1px solid var(--color-border);
  }

  .dstat {
    display: flex;
    align-items: baseline;
    gap: 8px;
  }

  .dk {
    font-family: var(--font-display);
    font-size: 19px;
    font-weight: 500;
    letter-spacing: 0.05em;
    text-transform: uppercase;
    color: var(--color-text-secondary);
  }

  .dv {
    display: flex;
    align-items: center;
    gap: 5px;
    font-family: var(--font-mono);
    font-size: 24px;
    font-weight: 600;
  }

  /* A finished runner's time is their result: the same finished colour the
   * standings' final-time cell uses. */
  .digt.finished {
    color: var(--color-info);
  }

  /* The wielded combo, between the head and the stats row. A paired combo
   * of long names ellipsizes rather than growing the card. */
  .dweap {
    font-family: var(--font-mono);
    font-size: 18px;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }

  .dcard.mirror .dhead {
    flex-direction: row-reverse;
  }

  .dcard.mirror .dwho {
    text-align: right;
  }

  .dcard.mirror .dweap {
    text-align: right;
  }

  .dcard.mirror .dstats {
    flex-direction: row-reverse;
  }

  .dcard.mirror .dstat {
    flex-direction: row-reverse;
  }

  /* A relay team (see "Relay races" in docs/CAST_OVERLAYS.md): the head,
   * the weapons and the roster stack from the top, the stats stay at the
   * bottom. */
  .dcard.team {
    justify-content: flex-start;
    padding: 12px 16px;
  }

  .dcard.team .dav {
    width: 66px;
    height: 66px;
  }

  .dcard.team .dname {
    font-size: 28px;
    color: var(--c);
  }

  .dcard.team .dzone {
    margin-top: 0;
    font-size: 18px;
  }

  .dcard.team .dweap {
    margin-top: 6px;
    font-size: 16px;
  }

  .dcard.team .dstats {
    margin-top: auto;
    padding-top: 6px;
  }

  .dhold {
    display: flex;
    align-items: center;
    gap: 6px;
    font-family: var(--font-display);
    font-size: 20px;
    font-weight: 600;
    line-height: 1.1;
    white-space: nowrap;
    color: var(--c);
  }

  .dhold-name {
    overflow: hidden;
    text-overflow: ellipsis;
    color: var(--color-text);
  }

  .dcard.mirror .dhold {
    flex-direction: row-reverse;
  }

  .droster {
    display: grid;
    grid-template-columns: 1fr 1fr;
    column-gap: 22px;
    margin-top: 4px;
  }

  .droster.wide {
    grid-template-columns: 1fr 1fr 1fr;
    column-gap: 14px;
  }

  .drl {
    display: flex;
    align-items: center;
    gap: 6px;
    min-width: 0;
    height: 19px;
    font-family: var(--font-display);
    font-size: 17px;
    font-weight: 500;
    white-space: nowrap;
    color: var(--color-text-secondary);
  }

  .drl-name {
    flex: 1;
    min-width: 0;
    overflow: hidden;
    text-overflow: ellipsis;
  }

  .drl-zones {
    font-family: var(--font-mono);
    font-size: 14px;
    color: var(--color-text-disabled);
  }

  .drl-zones b {
    font-weight: 600;
    color: var(--color-text-secondary);
  }

  .drl.hold {
    font-weight: 600;
    color: var(--color-text);
  }

  .drl.hold :global(svg) {
    color: var(--c);
  }

  .drl.hold .drl-zones b {
    color: var(--color-text);
  }

  .dcard.mirror .drl {
    flex-direction: row-reverse;
    text-align: right;
  }
</style>
