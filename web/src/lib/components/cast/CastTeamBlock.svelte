<script lang="ts">
  /* One relay team in the band of a race's own talk and slates (see "Talk
   * and the slates on a race" in docs/CAST_OVERLAYS.md): its rank, depth and
   * time, then its members as the quad's team cards list them, the holder
   * under the torch and each member's zones on the quota. Before the start,
   * the members alone, ready or not by the Teams scene's rule. */
  import type { Rect } from "$lib/cast/layout";
  import { teamColumnRows } from "$lib/cast/teams";
  import { formatGap } from "$lib/gap";
  import { isOutOfRace } from "$lib/format";
  import { formatIgt } from "$lib/utils/training";
  import type { WsParticipant } from "$lib/websocket";
  import RelayStateIcon from "$lib/components/RelayStateIcon.svelte";

  interface Props {
    rect: Rect;
    /** The team's live row (`raceStore.leaderboard`). */
    row: WsParticipant;
    /** Its place in the standings; null before the start. */
    rank: number | null;
    color: string;
    /** The race status the scene shows (`sceneStatus`). */
    raceStatus: string;
    totalLayers: number | null;
  }

  let { rect, row, rank, color, raceStatus, totalLayers }: Props = $props();

  const HEAD_H = 84;
  /** The member line the type is drawn for; a few members' lines grow to
   * fill the block, up to MAX_LINE_H, the type with them. */
  const BASE_LINE_H = 54;
  const MAX_LINE_H = 76;
  // The roster's figures (races, best, style) are the Teams scene's: the
  // band reads the members' state alone.
  const NO_ROSTER = new Map();

  let setup = $derived(raceStatus === "setup");
  let lines = $derived(teamColumnRows(row, NO_ROSTER, raceStatus, null));
  // The block's 1px borders are inside its rect.
  let lineH = $derived(
    Math.min(
      MAX_LINE_H,
      Math.floor((rect.h - 2 - HEAD_H) / Math.max(1, lines.length)),
    ),
  );
  let depth = $derived(
    Math.min(row.current_layer + 1, totalLayers || Infinity),
  );
  // CastStandings' time cell: the finish time, DNF or DQ once out, else the
  // gap to the leader (none for the leader itself).
  let time = $derived(
    row.status === "disqualified"
      ? "DQ"
      : row.status === "abandoned"
        ? "DNF"
        : row.status === "finished"
          ? formatIgt(row.igt_ms)
          : row.gap_ms != null
            ? formatGap(row.gap_ms)
            : "",
  );
</script>

<div
  class="block"
  style="left: {rect.x}px; top: {rect.y}px; width: {rect.w}px; height: {rect.h}px; --c: {color};"
  style:--lh="{lineH}px"
  style:--ls={lineH / BASE_LINE_H}
>
  <div class="head">
    {#if rank != null}
      <span class="rk" class:first={rank === 1}>{rank}</span>
    {/if}
    <span class="tname">{row.twitch_display_name || row.twitch_username}</span>
    {#if !setup}
      <span class="depth"
        >{depth}{#if totalLayers}<i>/{totalLayers}</i>{/if}</span
      >
    {/if}
    <span
      class="time"
      class:behind={row.status !== "finished" &&
        row.gap_ms != null &&
        row.gap_ms > 0}
      class:finished={row.status === "finished"}
      class:dnf={isOutOfRace(row.status)}>{setup ? "" : time}</span
    >
  </div>
  {#each lines as line (line.participantId)}
    <div
      class="member"
      class:ready={setup && line.ready}
      class:hold={!setup && line.state === "playing"}
    >
      <RelayStateIcon
        state={line.state}
        label={line.label}
        size={Math.round((26 * lineH) / BASE_LINE_H)}
      />
      <span class="name">{line.name}</span>
      {#if !setup}
        <span class="quota"
          ><b>{line.zones}</b>{#if line.cap != null}/{line.cap}{/if}</span
        >
      {/if}
    </div>
  {/each}
</div>

<style>
  .block {
    position: absolute;
    box-sizing: border-box;
    background: var(--color-surface);
    border: 1px solid var(--color-border);
  }

  .block::before {
    content: "";
    position: absolute;
    left: -1px;
    right: -1px;
    top: -1px;
    height: 3px;
    background: var(--c);
  }

  .head {
    display: flex;
    align-items: baseline;
    gap: 16px;
    height: 84px;
    box-sizing: border-box;
    padding: 22px 24px 0;
    border-bottom: 1px solid var(--color-border);
  }

  .rk {
    font-family: var(--font-mono);
    font-size: 30px;
    font-weight: 600;
    color: var(--color-text-secondary);
  }

  .rk.first {
    color: var(--color-gold);
  }

  .tname {
    flex: 1;
    min-width: 0;
    font-family: var(--font-display);
    font-weight: 600;
    font-size: 44px;
    line-height: 1;
    color: var(--c);
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
  }

  .depth {
    font-family: var(--font-mono);
    font-size: 28px;
    font-weight: 600;
  }

  .depth i {
    font-style: normal;
    font-size: 18px;
    color: var(--color-text-secondary);
  }

  .time {
    min-width: 110px;
    text-align: right;
    font-family: var(--font-mono);
    font-size: 28px;
    font-weight: 600;
  }

  .time.behind {
    color: var(--color-danger);
  }

  .time.finished {
    color: var(--color-info);
  }

  .time.dnf {
    color: var(--color-text-secondary);
  }

  .member {
    display: flex;
    align-items: center;
    gap: 14px;
    height: var(--lh);
    box-sizing: border-box;
    padding: 0 24px;
    border-bottom: 1px solid var(--color-border);
    font-family: var(--font-display);
    font-size: calc(28px * var(--ls));
    font-weight: 500;
    white-space: nowrap;
    color: var(--color-text-secondary);
  }

  .member :global(svg) {
    flex: none;
    color: var(--color-text-disabled);
  }

  .name {
    flex: 1;
    min-width: 0;
    overflow: hidden;
    text-overflow: ellipsis;
  }

  .quota {
    font-family: var(--font-mono);
    font-size: calc(22px * var(--ls));
    color: var(--color-text-disabled);
  }

  .quota b {
    font-weight: 600;
    color: var(--color-text-secondary);
  }

  .member.hold {
    font-weight: 600;
    color: var(--color-text);
  }

  .member.hold :global(svg) {
    color: var(--c);
  }

  .member.hold .quota b {
    color: var(--color-text);
  }

  .member.ready :global(svg) {
    color: var(--color-success);
  }
</style>
