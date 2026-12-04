<script lang="ts">
  /* One team's column on the Teams scene (see "The Teams scene" in
   * docs/CAST_OVERLAYS.md): its members, what each has played, and where
   * they stand, the ready state before the start, the state and quota once
   * the race runs. */
  import type { Rect } from "$lib/cast/layout";
  import type { TeamColumnRow } from "$lib/cast/teams";
  import RelayStateIcon from "$lib/components/RelayStateIcon.svelte";

  interface Props {
    rect: Rect;
    name: string;
    color: string;
    rows: TeamColumnRow[];
    /** The race's team size: every column draws that many rows, so the
     * columns' rows line up; before the start a short team's missing rows
     * read "Open spot". */
    teamSize: number;
    /** The race's pool display name, on the best time's label. */
    poolName: string | null;
    setup: boolean;
  }

  let { rect, name, color, rows, teamSize, poolName, setup }: Props = $props();

  // The profile's trait labels and colors (PlayStyle.svelte).
  const TRAITS: Record<string, { label: string; color: string }> = {
    rusher: { label: "Rusher", color: "#DC6A51" },
    cautious: { label: "Cautious", color: "#4AAE8C" },
    boss_slayer: { label: "Boss Slayer", color: "#C8A44E" },
    resilient: { label: "Resilient", color: "#7BA2CC" },
    explorer: { label: "Explorer", color: "#7BA2CC" },
    pathfinder: { label: "Pathfinder", color: "#A99BC9" },
    rage_quitter: { label: "Rage Quitter", color: "#B5462F" },
  };

  const HEAD_H = 78;
  /** Below this width (four columns) the trait takes a line of its own. */
  const COMPACT_W = 560;
  /** Below this row height (six members) a row tightens: a smaller avatar
   * and name, the trait and its percentile line on one line. */
  const DENSE_H = 124;

  let slots = $derived(Math.max(teamSize, rows.length));
  let rowH = $derived(Math.floor((rect.h - HEAD_H) / Math.max(1, slots)));
  let readyCount = $derived(rows.filter((r) => r.ready).length);
</script>

<div
  class="col"
  class:compact={rect.w < COMPACT_W}
  class:dense={rowH < DENSE_H}
  style="left: {rect.x}px; top: {rect.y}px; width: {rect.w}px; height: {rect.h}px; --c: {color}; --rh: {rowH}px;"
>
  <div class="head">
    <span class="tname">{name}</span>
    {#if setup}
      <span class="tready"><b>{readyCount}/{rows.length}</b> ready</span>
    {/if}
  </div>
  {#each rows as row (row.participantId)}
    {@const trait = row.trait ? TRAITS[row.trait] : null}
    <div class="row">
      {#if row.avatarUrl}
        <img class="av" src={row.avatarUrl} alt="" />
      {:else}
        <div class="av placeholder"></div>
      {/if}
      <div class="who">
        <div class="line">
          {#if row.offline}
            <span
              class="offline"
              role="img"
              aria-label="Mod disconnected"
              title="Mod disconnected"
            ></span>
          {/if}
          <span class="pname">{row.name}</span>
          {#if row.starts}<span class="starts">Starts</span>{/if}
        </div>
        <div class="stats">
          <div class="cell">
            <div class="k">Races</div>
            <div class="v">{row.raceCount ?? ""}</div>
          </div>
          <div class="cell">
            <div class="k">Best{poolName ? ` ${poolName}` : ""}</div>
            <div class="v" class:none={row.best === "No finish yet"}>
              {row.best ?? ""}
            </div>
          </div>
          <div class="cell style">
            <div class="k">Style</div>
            {#if trait}
              <div class="tline">
                <span class="trait" style="color: {trait.color};"
                  >{trait.label}</span
                >
                {#if row.traitDescription}
                  <span class="tdesc">{row.traitDescription}</span>
                {/if}
              </div>
            {:else if row.raceCount !== null}
              <div class="v none">Not enough races</div>
            {/if}
          </div>
        </div>
      </div>
      <div
        class="state"
        class:ready={setup && row.ready}
        class:hold={!setup && row.state === "playing"}
      >
        <RelayStateIcon state={row.state} label={row.label} size={30} />
        {#if !setup}
          <span class="quota"
            ><b>{row.zones}</b>{#if row.cap != null}/{row.cap}{/if}</span
          >
        {/if}
      </div>
    </div>
  {/each}
  {#if setup}
    {#each { length: Math.max(0, teamSize - rows.length) }, i (i)}
      <div class="open"><i></i>Open spot</div>
    {/each}
  {/if}
</div>

<style>
  .col {
    position: absolute;
    display: flex;
    flex-direction: column;
    background: var(--color-surface);
    border: 1px solid var(--color-border);
    overflow: hidden;
  }

  .col::before {
    content: "";
    position: absolute;
    left: -1px;
    right: -1px;
    top: -1px;
    height: 3px;
    background: var(--c);
  }

  .head {
    flex: none;
    display: flex;
    align-items: baseline;
    justify-content: space-between;
    height: 78px;
    box-sizing: border-box;
    padding: 18px 24px 14px;
    border-bottom: 1px solid var(--color-border);
  }

  .tname {
    font-family: var(--font-display);
    font-weight: 600;
    font-size: 46px;
    line-height: 1;
    letter-spacing: 0.02em;
    color: var(--c);
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
  }

  .tready {
    flex: none;
    font-family: var(--font-display);
    font-size: 22px;
    font-weight: 500;
    letter-spacing: 0.05em;
    text-transform: uppercase;
    color: var(--color-text-secondary);
  }

  .tready b {
    font-family: var(--font-mono);
    font-size: 26px;
    font-weight: 600;
    color: var(--color-text);
  }

  .row {
    flex: 0 0 var(--rh);
    display: grid;
    grid-template-columns: 88px 1fr auto;
    column-gap: 16px;
    align-items: center;
    padding: 0 24px;
    border-bottom: 1px solid var(--color-border);
    min-height: 0;
    overflow: hidden;
  }

  .av {
    width: 88px;
    height: 88px;
    object-fit: cover;
    border: 2px solid var(--c);
  }

  .av.placeholder {
    background: var(--color-border);
  }

  .who {
    min-width: 0;
  }

  .line {
    display: flex;
    align-items: center;
    gap: 12px;
    min-width: 0;
  }

  .pname {
    font-family: var(--font-display);
    font-weight: 600;
    font-size: 34px;
    line-height: 1.05;
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
  }

  /* A member whose mod is disconnected mid-race: the race page's red
   * connection dot, shown only on the exception. */
  .offline {
    flex: none;
    width: 12px;
    height: 12px;
    border-radius: 50%;
    background: var(--color-danger);
  }

  .starts {
    flex: none;
    padding: 1px 8px 0;
    font-family: var(--font-display);
    font-weight: 600;
    font-size: 17px;
    letter-spacing: 0.08em;
    text-transform: uppercase;
    color: var(--color-ink-on-accent);
    background: var(--c);
  }

  /* The best time's track takes its label's width ("Best Hardcore Boss
   * Shuffle") while the style keeps room; a label longer than its track
   * ends in an ellipsis rather than running into the next. */
  .stats {
    display: grid;
    grid-template-columns: minmax(70px, auto) minmax(120px, max-content) minmax(
        150px,
        1fr
      );
    column-gap: 16px;
    margin-top: 10px;
  }

  .cell {
    min-width: 0;
  }

  .tline {
    display: flex;
    flex-direction: column;
    min-width: 0;
  }

  /* Four columns: a smaller avatar and name, the trait on its own line under
   * the races and the best time, its label and description side by side. */
  .compact .row {
    grid-template-columns: 64px 1fr auto;
    padding: 0 18px;
    column-gap: 14px;
  }

  .compact .av,
  .compact .open i {
    width: 64px;
    height: 64px;
  }

  .compact .open {
    padding: 0 18px;
  }

  .compact .pname {
    font-size: 30px;
  }

  .compact .stats {
    grid-template-columns: minmax(70px, auto) minmax(0, 1fr);
    row-gap: 6px;
    margin-top: 6px;
  }

  .compact .style {
    grid-column: 1 / -1;
  }

  .compact .style .k {
    display: none;
  }

  .compact .tline,
  .dense .tline {
    flex-direction: row;
    align-items: baseline;
    gap: 10px;
  }

  .compact .trait {
    font-size: 22px;
  }

  .dense .row {
    grid-template-columns: 64px 1fr auto;
  }

  .dense .av,
  .dense .open i {
    width: 64px;
    height: 64px;
  }

  .dense .pname {
    font-size: 28px;
  }

  .dense .stats {
    margin-top: 4px;
  }

  .dense .k {
    font-size: 15px;
  }

  .compact.dense .row {
    grid-template-columns: 56px 1fr auto;
  }

  .compact.dense .av,
  .compact.dense .open i {
    width: 56px;
    height: 56px;
  }

  .compact.dense .pname {
    font-size: 26px;
  }

  .compact.dense .stats {
    row-gap: 4px;
  }

  .compact.dense .v {
    font-size: 22px;
  }

  .compact.dense .trait {
    font-size: 20px;
  }

  .k {
    font-family: var(--font-display);
    font-size: 17px;
    font-weight: 500;
    letter-spacing: 0.06em;
    text-transform: uppercase;
    color: var(--color-text-secondary);
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
  }

  .v {
    font-family: var(--font-mono);
    font-size: 26px;
    font-weight: 600;
    line-height: 1.2;
    white-space: nowrap;
  }

  .v.none {
    font-family: var(--font-display);
    font-size: 22px;
    font-weight: 500;
    color: var(--color-text-disabled);
  }

  .trait {
    flex: none;
    font-family: var(--font-display);
    font-size: 25px;
    font-weight: 600;
    line-height: 1.15;
    white-space: nowrap;
  }

  .tdesc {
    min-width: 0;
    font-size: 15px;
    color: var(--color-text-secondary);
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
  }

  .state {
    display: flex;
    flex-direction: column;
    align-items: center;
    gap: 4px;
    color: var(--color-text-disabled);
  }

  .state.ready {
    color: var(--color-success);
  }

  .state.hold {
    color: var(--c);
  }

  .quota {
    font-family: var(--font-mono);
    font-size: 18px;
    color: var(--color-text-disabled);
  }

  .quota b {
    font-weight: 600;
    color: var(--color-text);
  }

  .open {
    flex: 0 0 var(--rh);
    display: flex;
    align-items: center;
    gap: 18px;
    padding: 0 24px;
    border-bottom: 1px solid var(--color-border);
    font-family: var(--font-display);
    font-size: 24px;
    letter-spacing: 0.05em;
    text-transform: uppercase;
    color: var(--color-text-disabled);
  }

  .open i {
    width: 88px;
    height: 88px;
    box-sizing: border-box;
    border: 2px dashed var(--color-border);
  }
</style>
