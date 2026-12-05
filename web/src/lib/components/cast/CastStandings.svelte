<script lang="ts">
  import { isOutOfRace } from "$lib/format";
  import type { Rect } from "$lib/cast/layout";
  import type { WsParticipant } from "$lib/websocket";
  import { PLAYER_COLORS } from "$lib/dag/constants";
  import { rewards } from "$lib/stores/rewards.svelte";
  import { formatGap } from "$lib/gap";
  import { bandRows, rowCapacity, planRows } from "$lib/cast/rows";
  import SkullIcon from "$lib/components/SkullIcon.svelte";

  interface Props {
    /** Already rank-ordered (raceStore.leaderboard): row `i` is rank `i + 1`,
     * and the leader's `gap_ms` is always null by construction (see the race
     * store's `computeGap`), which is what makes its gap cell blank below
     * without special-casing the first row. */
    participants: WsParticipant[];
    totalLayers: number | null;
    /** Node id -> label name (`DagNode.labelName`), from the seed's own graph
     * (`parseDagGraph(raceStore.seed.graph_json)`): `current_zone` on the
     * wire is a graph node id, never a display string. */
    zoneNames: Map<string, string>;
    rect: Rect;
    /** Caster override for how many rows to show, from the metro scene's own
     * `lines` URL parameter (see `/overlay/race/[id]/leaderboard`, which
     * reads the same name for the same reason): `null` or omitted fits as
     * many as the panel allows. Never raises the count past what the panel
     * actually fits: a caster can ask for fewer rows, never for overflow. */
    lines?: number | null;
    /** The race's own status: before the start the rows stand in join
     * order, the only order there is, so none is numbered. */
    raceStatus: string;
    /** A wide, short band (the race's own talk and slates): a small field's
     * rows share its height, a big one flows into two columns
     * (`bandRows`), and before the start the rows show names alone, where
     * every runner would read no death and the first layer. */
    band?: boolean;
  }

  let {
    participants,
    totalLayers,
    zoneNames,
    rect,
    lines = null,
    raceStatus,
    band = false,
  }: Props = $props();
  let ranked = $derived(raceStatus !== "setup");

  // The panel can never overflow: how many rows fit comes from this rect's
  // own height, not a typed number, so a bigger field (or a resized panel)
  // never prints past the panel's bottom. .blk-title reserves font-size (24)
  // + margin-bottom (8) = 32, the same title-reserve convention the metro
  // page's own log-row cap already uses; ROW_HEIGHT is .rrow's own height
  // below, the validated mockup's own 45px row.
  const TITLE_RESERVE = 32;
  const ROW_HEIGHT = 45;
  let capacity = $derived(rowCapacity(rect.h, TITLE_RESERVE, ROW_HEIGHT));
  let effectiveCapacity = $derived(
    lines != null && lines > 0 ? Math.min(capacity, lines) : capacity,
  );
  // The band's rows grow to 76px at most: two runners fill it without
  // reading as headlines.
  const BAND_MAX_ROW_HEIGHT = 76;
  let bandPlan = $derived(
    band
      ? bandRows(
          participants.length,
          rect.h,
          TITLE_RESERVE,
          ROW_HEIGHT,
          BAND_MAX_ROW_HEIGHT,
        )
      : null,
  );
  let scale = $derived(bandPlan ? bandPlan.rowH / ROW_HEIGHT : 1);
  let bare = $derived(band && !ranked);
  let plan = $derived(
    planRows(participants, bandPlan?.capacity ?? effectiveCapacity),
  );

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
  // attribute and silently drop the whole style. Mirrors RunnerCard's and
  // CastMiniStandings' nameStyleFor.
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

  // A resolved node name is a whole route label ("Gravesite Plain - Fog
  // Rift Catacombs - Death Knight"), not a short zone name: strip the
  // region prefix (duplicated rather than shared, this codebase's
  // established way of shortening a node name) and cap the length, a cap
  // this zone column keeps for its own row budget while the cast cards now
  // leave the clipping to their CSS. Without it this column overflowed the
  // row, the earlier bug this same treatment already fixed once.
  const ZONE_LABEL_MAX = 20;
  function zoneLabel(zone: string | null): string {
    if (!zone) return "";
    const name = zoneNames.get(zone);
    if (!name) return "";
    const short = name.includes(" - ") ? name.split(" - ").pop()! : name;
    return short.length > ZONE_LABEL_MAX
      ? short.slice(0, ZONE_LABEL_MAX - 1) + "…"
      : short;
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
</script>

<div
  class="rank"
  class:band
  class:two={bandPlan?.columns === 2}
  style="left: {rect.x}px; top: {rect.y}px; width: {rect.w}px; height: {rect.h}px;"
  style:--rh={bandPlan ? `${bandPlan.rowH}px` : undefined}
  style:--s={bandPlan ? scale : undefined}
>
  <span class="blk-title">Standings</span>
  <div
    class="rows"
    style:grid-template-rows={bandPlan?.columns === 2
      ? `repeat(${bandPlan.capacity / 2}, ${bandPlan.rowH}px)`
      : undefined}
  >
    {#each plan.visible as p, i (p.id)}
      {@const color = PLAYER_COLORS[p.color_index % PLAYER_COLORS.length]}
      {@const depth = Math.min(p.current_layer + 1, totalLayers || Infinity)}
      <div class="rrow" style="--c: {color};">
        <span class="rk" class:first={ranked && i === 0}
          >{ranked ? i + 1 : ""}</span
        >
        <span class="dot"></span>
        <span class="nm" style={nameStyleFor(p)}>{displayName(p)}</span>
        <span class="rzone">{zoneLabel(p.current_zone)}</span>
        {#if !bare}
          <span class="dth"
            ><SkullIcon size={Math.round(17 * scale)} />{p.death_count}</span
          >
          <span class="layer"
            >{depth}{#if totalLayers}<i>/{totalLayers}</i>{/if}</span
          >
        {/if}
        <span
          class="gap"
          class:ahead={p.status !== "finished" &&
            p.gap_ms != null &&
            p.gap_ms < 0}
          class:behind={p.status !== "finished" &&
            p.gap_ms != null &&
            p.gap_ms > 0}
          class:dnf={isOutOfRace(p.status)}
          class:finished={p.status === "finished"}
          >{#if p.status === "disqualified"}DQ{:else if p.status === "abandoned"}DNF{:else if p.status === "finished"}{formatIgt(
              p.igt_ms,
            )}{:else if p.gap_ms != null}{formatGap(p.gap_ms)}{/if}</span
        >
      </div>
    {/each}
    {#if plan.hiddenCount > 0}
      <div class="rrow more">
        <span class="more-text">+ {plan.hiddenCount} more</span>
      </div>
    {/if}
  </div>
</div>

<style>
  .rank {
    position: absolute;
    display: flex;
    flex-direction: column;
  }

  .blk-title {
    display: block;
    margin-bottom: 8px;
    font-family: var(--font-display);
    font-size: 24px;
    font-weight: 600;
    letter-spacing: 0.06em;
    text-transform: uppercase;
    color: var(--color-text-secondary);
  }

  /* The band's rows fill it to the pixel (bandRows), so its title must take
   * exactly the TITLE_RESERVE they leave: at the body's line-height it would
   * stand 36px tall, not 24, and push the last row past the band. */
  .band .blk-title {
    line-height: 24px;
  }

  .rows {
    display: flex;
    flex-direction: column;
  }

  /* Rows flow down the first column, then the second. */
  .two .rows {
    display: grid;
    grid-template-columns: 1fr 1fr;
    grid-auto-flow: column;
    column-gap: 48px;
  }

  /* The band's rows hold their border inside their height, so a field
   * sharing the band's height ends at its bottom edge. Every size below
   * reads the band's row height and its scale; the metro sets neither. */
  .band .rrow {
    box-sizing: border-box;
  }

  .rrow {
    display: flex;
    align-items: center;
    gap: calc(14px * var(--s, 1));
    height: var(--rh, 45px);
    padding: 0 4px;
    border-top: 1px solid var(--color-border);
  }

  .rk {
    font-family: var(--font-mono);
    font-size: calc(24px * var(--s, 1));
    font-weight: 600;
    color: var(--color-text-secondary);
    width: calc(24px * var(--s, 1));
    text-align: center;
    flex-shrink: 0;
  }

  .rk.first {
    color: var(--color-gold);
  }

  .dot {
    width: calc(10px * var(--s, 1));
    height: calc(10px * var(--s, 1));
    border-radius: 50%;
    background: var(--c);
    flex-shrink: 0;
  }

  .nm {
    flex: none;
    min-width: calc(210px * var(--s, 1));
    font-family: var(--font-display);
    font-weight: 600;
    font-size: calc(27px * var(--s, 1));
    letter-spacing: 0.02em;
    display: inline-block;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }

  .rzone {
    flex: 1;
    min-width: 0;
    font-size: calc(19px * var(--s, 1));
    color: var(--color-text-secondary);
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }

  .dth {
    display: flex;
    align-items: center;
    gap: 6px;
    min-width: calc(64px * var(--s, 1));
    font-family: var(--font-mono);
    font-size: calc(19px * var(--s, 1));
    color: var(--color-text-secondary);
    flex-shrink: 0;
  }

  .layer {
    min-width: calc(80px * var(--s, 1));
    font-family: var(--font-mono);
    font-size: calc(26px * var(--s, 1));
    font-weight: 600;
    text-align: right;
    flex-shrink: 0;
  }

  .layer i {
    font-style: normal;
    font-size: calc(17px * var(--s, 1));
    color: var(--color-text-secondary);
  }

  .gap {
    min-width: calc(120px * var(--s, 1));
    font-family: var(--font-mono);
    font-size: calc(26px * var(--s, 1));
    font-weight: 600;
    text-align: right;
    flex-shrink: 0;
  }

  .gap.behind {
    color: var(--color-danger);
  }

  .gap.ahead {
    color: var(--color-success);
  }

  /* DNF is a state, not an alarm: the secondary text colour, not ember.
   * Mirrors RunnerCard's and CastMiniStandings' own Gap row. */
  .gap.dnf {
    color: var(--color-text-secondary);
  }

  /* A finished runner shows their final time, not a gap that reads as if
   * they were still racing: the same finished colour as the talk scene's
   * race cards and status pills. */
  .gap.finished {
    color: var(--color-info);
  }

  /* A quiet line, not a shout: same row rhythm as the data above it, but
   * plain secondary-coloured text instead of columns. Mirrors the in-game
   * overlay's own "+ N more" footer for the same situation. */
  .rrow.more {
    color: var(--color-text-secondary);
  }

  .more-text {
    font-family: var(--font-mono);
    font-size: 20px;
    letter-spacing: 0.04em;
  }
</style>
