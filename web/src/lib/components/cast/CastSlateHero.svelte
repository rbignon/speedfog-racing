<script lang="ts">
  import { untrack } from "svelte";
  import type { Rect, SlateSceneId } from "$lib/cast/layout";
  import { fitFontSize, introClock, type SlateEnd } from "$lib/cast/slates";
  import { rewards } from "$lib/stores/rewards.svelte";

  // What the slate says, from an event stage or from a race: the page maps
  // its own data onto these words (see "Intro, pause and end" and "Talk and
  // the slates on a race" in docs/CAST_OVERLAYS.md).
  interface Props {
    scene: SlateSceneId;
    /** The band talk gives its cams and lockup. */
    rect: Rect;
    /** The event's name, or the race's. */
    title: string;
    /** In gold with the title: the stage's label, or the race's pool; ""
     * draws none. */
    label: string;
    /** Beside the label on the intro ("Playoff", "Relay"); null for none. */
    kind: string | null;
    /** The event's co-brand, beside SpeedFog Racing; null when it has none. */
    partnerName: string | null;
    /** What the intro counts down to (`introClock`); null shows no clock. */
    start: { date: string | null; timeSet: boolean } | null;
    /** The end slate's line and who stands under it. */
    end: SlateEnd | null;
    /** Shrink the intro's title to its one line (`fitFontSize`), down to
     * TITLE_MIN, rather than cut it at once: a race's name runs longer than
     * an event's. */
    fitTitle?: boolean;
  }

  let {
    scene,
    rect,
    title,
    label,
    kind,
    partnerName,
    start,
    end,
    fitTitle = false,
  }: Props = $props();

  // The intro's countdown ticks as its own second turns over (it reads
  // rounded up, so 12:35 holds until 12:34 begins), and stops once the start
  // has passed: "Starting soon" has nothing left to count.
  let now = $state(Date.now());
  $effect(() => {
    if (scene !== "intro" || !start?.date || !start.timeSet) return;
    const target = Date.parse(start.date);
    let timer: ReturnType<typeof setTimeout> | undefined;
    // Reads its own clock, never `now`: the effect stays keyed on the start.
    const step = () => {
      const at = Date.now();
      now = at;
      const left = target - at;
      if (left > 0) timer = setTimeout(step, (left % 1000) + 5);
    };
    step();
    return () => clearTimeout(timer);
  });

  let clock = $derived(
    scene === "intro" && start
      ? introClock(start.date, start.timeSet, now)
      : null,
  );

  // The intro's title at .ev's own size, shrunk to fit when asked: measured
  // at the size it has now, scaled back to the base, again once the web
  // fonts have loaded (the fallback font measures otherwise).
  const TITLE_SIZE = 170;
  const TITLE_MIN = 100;
  let titleEl = $state<HTMLElement | null>(null);
  let titleSize = $state(TITLE_SIZE);
  $effect(() => {
    const el = titleEl;
    if (!el || !fitTitle) return;
    void title;
    let live = true;
    const measure = () => {
      if (!live) return;
      const current = untrack(() => titleSize);
      titleSize = fitFontSize(
        el.clientWidth,
        (el.scrollWidth * TITLE_SIZE) / current,
        TITLE_SIZE,
        TITLE_MIN,
      );
    };
    measure();
    void document.fonts?.ready.then(measure);
    return () => {
      live = false;
    };
  });

  // Applied through a Svelte style binding, never concatenated into HTML: a
  // template's name_css can carry a double-quoted value. Mirrors
  // CastRoundStandings' own nameStyleFor, so a runner reads the same in the
  // hero and in the standings under it.
  function nameStyleFor(id: string | null): string {
    const t = !id || id === "default" ? null : rewards.lookupTemplate(id);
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

  function initial(name: string): string {
    return name.charAt(0).toUpperCase();
  }
</script>

{#snippet lockup(cls: string)}
  <span class="lock {cls}"
    >Speedfog <em>Racing</em>{#if partnerName}<span class="x">&times;</span
      >{partnerName}{/if}</span
  >
{/snippet}

<div
  class="hero"
  style="left: {rect.x}px; top: {rect.y}px; width: {rect.w}px; height: {rect.h}px;"
>
  {#if scene === "intro"}
    {@render lockup("lock-lg")}
    <span
      class="ev"
      bind:this={titleEl}
      style:font-size={fitTitle ? `${titleSize}px` : undefined}>{title}</span
    >
    {#if label || kind}
      <span class="stage"
        >{label}{#if kind}<span class="kind" class:alone={!label}>{kind}</span
          >{/if}</span
      >
    {/if}
    {#if clock}
      <span class="clock">
        {#if clock.label}<span class="clock-label">{clock.label}</span>{/if}
        <span class="clock-text" class:words={!clock.label}>{clock.text}</span>
      </span>
    {/if}
  {:else if scene === "pause"}
    <span class="brb">Be right back</span>
    <span class="rule"></span>
    <span class="where"
      >{title}{#if label}<span class="sep" aria-hidden="true"></span><span
          class="gold">{label}</span
        >{/if}</span
    >
    {@render lockup("lock-sm")}
  {:else if end}
    <span class="eyebrow">{end.provisional ? "Provisional" : " "}</span>
    <span class="headline"
      >{title}{#if label}<span class="sep" aria-hidden="true"></span><span
          class="gold">{label}</span
        >{/if}<span class="sep" aria-hidden="true"></span>{end.title}</span
    >
    <!-- Before any result the band beneath already says so: the card
         keeps its line alone rather than repeat it. -->
    {#if end.headliners.length > 0}
      <div class="headliners">
        {#each end.headliners as h (h.key)}
          {#if h.members.length > 0}
            <div class="headliner team" style:--c={h.color}>
              <span class="hn" style:color={h.color}>{h.name}</span>
              <div class="members">
                {#each h.members as m (m.key)}
                  <div class="member">
                    {#if m.avatarUrl}
                      <img class="mav" src={m.avatarUrl} alt="" />
                    {:else}
                      <span class="mav hav-placeholder">{initial(m.name)}</span>
                    {/if}
                    <span class="mn">{m.name}</span>
                  </div>
                {/each}
              </div>
              <span class="hl"><span class="hp">{h.value}</span></span>
            </div>
          {:else}
            <div class="headliner">
              {#if h.avatarUrl}
                <img class="hav" src={h.avatarUrl} alt="" />
              {:else}
                <span class="hav hav-placeholder">{initial(h.name)}</span>
              {/if}
              <span class="hn" style={nameStyleFor(h.templateId)}>{h.name}</span
              >
              <span class="hl">
                <span class="hp">{h.value}</span>
                {#if h.chip}<span class="chip">{h.chip}</span>{/if}
              </span>
            </div>
          {/if}
        {/each}
      </div>
    {/if}
  {/if}
</div>

<style>
  .hero {
    position: absolute;
    display: flex;
    flex-direction: column;
    align-items: center;
    justify-content: center;
    gap: 18px;
    text-align: center;
    font-family: var(--font-display);
    font-weight: 600;
    text-transform: uppercase;
  }

  .hero > * {
    max-width: 100%;
  }

  .lock {
    letter-spacing: 0.04em;
  }

  .lock em {
    font-style: normal;
    color: var(--color-gold);
  }

  .lock .x {
    margin: 0 10px;
    color: var(--color-text-secondary);
  }

  .lock-lg {
    font-size: 34px;
  }

  .lock-sm {
    font-size: 28px;
  }

  .ev {
    font-size: 170px;
    line-height: 0.9;
    letter-spacing: 0.02em;
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
  }

  .stage {
    font-size: 96px;
    line-height: 1;
    letter-spacing: 0.03em;
    color: var(--color-gold);
  }

  .stage .kind {
    margin-left: 18px;
    font-size: 48px;
    letter-spacing: 0.12em;
    color: var(--color-text-secondary);
    vertical-align: middle;
  }

  .clock {
    display: flex;
    align-items: baseline;
    gap: 20px;
    margin-top: 6px;
  }

  .clock-label {
    font-family: var(--font-mono);
    font-size: 22px;
    font-weight: 400;
    letter-spacing: 0.2em;
    color: var(--color-text-disabled);
  }

  .clock-text {
    font-family: var(--font-mono);
    font-size: 72px;
    line-height: 1;
    letter-spacing: 0.02em;
    text-transform: none;
  }

  /* "Starting soon" or a day, words rather than digits. */
  .clock-text.words {
    font-family: var(--font-display);
    font-size: 64px;
    letter-spacing: 0.06em;
    text-transform: uppercase;
    color: var(--color-text-secondary);
  }

  .brb {
    font-size: 200px;
    line-height: 0.9;
    letter-spacing: 0.03em;
  }

  .rule {
    width: 120px;
    height: 3px;
    background: var(--color-gold);
  }

  .where {
    font-size: 44px;
    letter-spacing: 0.08em;
  }

  /* The parts of a line stand apart by space alone, the stage in gold. */
  .sep {
    display: inline-block;
    width: 0.9em;
  }

  .gold {
    color: var(--color-gold);
  }

  .eyebrow {
    font-family: var(--font-mono);
    font-size: 18px;
    font-weight: 400;
    line-height: 1;
    letter-spacing: 0.16em;
    color: var(--color-text-disabled);
    white-space: pre;
  }

  /* One line, whatever the labels: a wrap would push the card past its
   * band, onto the topline and the race cards. */
  .headline {
    font-size: 40px;
    line-height: 1;
    letter-spacing: 0.16em;
    color: var(--color-text-secondary);
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
  }

  /* Two runners on a group, one on a final; a stage sending more on
   * (`advance` is the config's call) narrows the columns, the avatars
   * with them, rather than spilling out of the band. */
  .headliners {
    display: flex;
    justify-content: center;
    gap: 120px;
    width: 100%;
    margin-top: 8px;
  }

  .headliner {
    display: flex;
    flex-direction: column;
    align-items: center;
    gap: 14px;
    flex: 0 1 560px;
    min-width: 0;
  }

  .hav {
    width: 260px;
    max-width: 100%;
    aspect-ratio: 1 / 1;
    object-fit: cover;
    border: 3px solid var(--color-gold);
    box-sizing: border-box;
  }

  .hav-placeholder {
    display: flex;
    align-items: center;
    justify-content: center;
    background: var(--color-surface-elevated);
    color: var(--color-text-secondary);
    font-size: 120px;
  }

  .hn {
    max-width: 100%;
    font-size: 72px;
    line-height: 1;
    letter-spacing: 0.02em;
    text-transform: none;
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
  }

  .hl {
    display: flex;
    align-items: center;
    gap: 18px;
  }

  .hp {
    font-family: var(--font-mono);
    font-size: 44px;
    line-height: 1;
    color: var(--color-gold);
  }

  /* The standings panel's advancing chip, larger. Literal colour: OBS
   * builds in the field still ship Chromium 103, which predates
   * color-mix(). */
  .chip {
    font-family: var(--font-mono);
    font-size: 20px;
    font-weight: 400;
    letter-spacing: 0.14em;
    color: var(--color-gold);
    border: 1px solid rgba(200, 164, 78, 0.5);
    padding: 4px 10px;
  }
  /* A relay team: its name in its color over its members, each pictured
   * smaller, bordered in the team's color. */
  .headliner.team {
    flex: 0 1 1400px;
  }

  .members {
    display: flex;
    justify-content: center;
    gap: 40px;
    max-width: 100%;
  }

  .member {
    display: flex;
    flex-direction: column;
    align-items: center;
    gap: 10px;
    min-width: 0;
  }

  .mav {
    width: 150px;
    aspect-ratio: 1 / 1;
    object-fit: cover;
    border: 3px solid var(--c);
    box-sizing: border-box;
  }

  .mav.hav-placeholder {
    font-size: 72px;
  }

  .mn {
    max-width: 100%;
    font-size: 30px;
    line-height: 1;
    text-transform: none;
    color: var(--color-text-secondary);
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
  }

  /* "Relay" with no pool name before it. */
  .stage .kind.alone {
    margin-left: 0;
  }
</style>
