<script lang="ts">
  /* What a race's own talk and slates draw around their cams or their hero
   * (see "Talk and the slates on a race" in docs/CAST_OVERLAYS.md): the
   * topline naming the race and its scheduled start, and the band listing
   * its field live, where an event stage's draw its race cards and
   * standings: the metro's rows on a solo race, one block per team on a
   * relay race. */
  import type { Snippet } from "svelte";
  import type { RaceDetail } from "$lib/api";
  import { sceneLayout, type SlateSceneId } from "$lib/cast/layout";
  import { parseDagGraph } from "$lib/dag";
  import { PLAYER_COLORS } from "$lib/dag/constants";
  import { formatEventDay, formatEventTime } from "$lib/events";
  import { relaySeatPool } from "$lib/relay";
  import { raceStore } from "$lib/stores/race.svelte";
  import CastStandings from "./CastStandings.svelte";
  import CastTeamBlock from "./CastTeamBlock.svelte";

  interface Props {
    scene: "talk" | SlateSceneId;
    race: RaceDetail;
    /** The race status the scene shows (`sceneStatus`). */
    raceStatus: string;
    /** The cams' or the hero's content, drawn above the band. */
    children?: Snippet;
  }

  let { scene, race, raceStatus, children }: Props = $props();

  // The band holds four team blocks at most: a bigger relay field shows its
  // first four in the standings. A team without members is left out, as on
  // every scene.
  const MAX_TEAMS = 4;
  let isRelay = $derived(race.relay_team_size != null);
  let teams = $derived(
    isRelay ? relaySeatPool(raceStore.leaderboard).slice(0, MAX_TEAMS) : [],
  );
  let layout = $derived(
    sceneLayout(scene, isRelay ? { teams: teams.length || 1 } : {}),
  );

  // The organizer can rename or reschedule the race after the scene loaded:
  // race_info_update brings both, on the delay, where the REST race keeps
  // the first. A schedule cleared there is cleared here too.
  let live = $derived(raceStore.race?.id === race.id ? raceStore.race : null);
  let name = $derived(live?.name ?? race.name);
  let scheduledAt = $derived(
    live ? (live.scheduled_at ?? null) : race.scheduled_at,
  );
  // Rendered in the viewer's own timezone, like every other date on the
  // site.
  let dateText = $derived(
    scheduledAt
      ? `${formatEventDay(scheduledAt)}, ${formatEventTime(scheduledAt)}`
      : "",
  );
  let totalLayers = $derived(
    raceStore.seed?.total_layers ?? race.seed_total_layers ?? null,
  );
  // Node id -> label name, the metro's own nodeNames.
  let nodeNames = $derived(
    new Map(
      raceStore.seed?.graph_json
        ? parseDagGraph(raceStore.seed.graph_json).nodes.map((n) => [
            n.id,
            n.labelName,
          ])
        : [],
    ),
  );
</script>

<div
  class="topline"
  style="left: {layout.panels.topline.x}px; top: {layout.panels.topline
    .y}px; width: {layout.panels.topline.w}px; height: {layout.panels.topline
    .h}px;"
>
  <span class="tl-left">{name}</span>
  <span class="tl-right">{dateText}</span>
</div>

{@render children?.()}

{#if isRelay}
  {#each teams as row, i (row.id)}
    <CastTeamBlock
      rect={layout.panels[`band${i + 1}`]}
      {row}
      rank={raceStatus === "setup" ? null : i + 1}
      color={PLAYER_COLORS[row.color_index % PLAYER_COLORS.length]}
      {raceStatus}
      {totalLayers}
    />
  {/each}
{:else}
  <CastStandings
    band
    participants={raceStore.leaderboard}
    {totalLayers}
    zoneNames={nodeNames}
    rect={layout.panels.field}
    {raceStatus}
  />
{/if}

<style>
  /* CastEvening's topline, the race in place of the stage. */
  .topline {
    position: absolute;
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 32px;
    font-family: var(--font-display);
    font-size: 28px;
    font-weight: 600;
    letter-spacing: 0.05em;
    text-transform: uppercase;
    color: var(--color-text-secondary);
  }

  .tl-left {
    min-width: 0;
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
  }

  .tl-right {
    flex: none;
    font-family: var(--font-mono);
    font-size: 20px;
    letter-spacing: 0.04em;
    text-transform: none;
  }
</style>
