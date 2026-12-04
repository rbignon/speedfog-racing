<script lang="ts">
  import { onMount, untrack } from "svelte";
  import { copyToClipboard } from "$lib/utils/clipboard";
  import {
    fetchEvents,
    fetchEvent,
    type RaceDetail,
    type EventDetail,
    type EventSummary,
    type EventShowcase,
    type EventStage,
  } from "$lib/api";
  import {
    sceneLayout,
    formatGeo,
    isEveningScene,
    isSlateScene,
    sceneSeatCount,
    SLATE_SCENES,
    type CastSceneId,
  } from "$lib/cast/layout";
  import {
    buildCastUrl,
    buildTeamPovUrl,
    type CastUrlOpts,
  } from "$lib/cast/urls";
  import { buildObsCollection } from "$lib/cast/obs";
  import {
    downloadJson,
    duelHoleSeats,
    obsFileName,
    raceSeats,
    relayRaceSeats,
    stageFieldSettled,
    stageFieldSize,
    stageKeyOf,
    stageSeats,
  } from "$lib/cast/obs-export";
  import { relaySeatKey } from "$lib/relay";

  interface Props {
    race: RaceDetail;
    onClose: () => void;
  }

  let { race, onClose }: Props = $props();

  interface SceneOption {
    id: CastSceneId;
    focus?: number;
    label: string;
  }

  const SCENE_OPTIONS: SceneOption[] = [
    { id: "quad", label: "Quad" },
    { id: "focus", focus: 1, label: "Focus 1" },
    { id: "focus", focus: 2, label: "Focus 2" },
    { id: "focus", focus: 3, label: "Focus 3" },
    { id: "focus", focus: 4, label: "Focus 4" },
    { id: "duel", label: "Duel" },
    { id: "metro", label: "Metro" },
    { id: "browser", label: "Browser" },
    { id: "intro", label: "Intro" },
    { id: "talk", label: "Talk" },
    { id: "pause", label: "Pause" },
    { id: "end", label: "End" },
  ];

  // A relay race seats teams where any other race seats runners (see "Relay
  // races" in docs/CAST_OVERLAYS.md): its scenes' rows are teams, keyed by
  // their seat key, and the Teams scene presents them before the start.
  let isRelay = $derived(race.relay_team_size != null);
  let sceneOptions = $derived<SceneOption[]>(
    isRelay
      ? [{ id: "teams", label: "Teams" }, ...SCENE_OPTIONS]
      : SCENE_OPTIONS,
  );
  // What a hole can seat: the race's runners, or a relay race's teams with
  // at least one member (the ones its scenes show).
  let seatOptions = $derived(
    isRelay
      ? race.relay_teams
          .filter((t) => t.member_ids.length > 0)
          .map((t) => ({ value: relaySeatKey(t.id), label: t.name }))
      : race.participants.map((p) => ({
          value: p.user.twitch_username,
          label: p.user.twitch_display_name || p.user.twitch_username,
        })),
  );
  // The seats the scenes fill for these pins, as the race file writes them.
  function seatsFor(pins: (string | null)[]) {
    return isRelay ? relayRaceSeats(race, pins) : raceSeats(race, pins);
  }

  interface StoredSettings {
    scene: CastSceneId;
    focusSlot: number;
    slots: (string | null)[];
    cams: number;
    caster1: string;
    caster2: string;
    delayS: number;
    eventSlug: string;
    stageKey: string;
  }

  /** What a first visit to the panel for this race starts from. A setup
   * already saved for it wins, a cleared co-brand included (see
   * `loadSettings`). Every hole starts silent, so its URL leaves it to the
   * scene's own join-order fallback (`resolveSlots` in cast/params.ts):
   * naming the field as it stands when the panel opens would freeze a
   * field still forming, and a runner who later leaves would keep a hole
   * nobody fills. The price: a pick takes its runner out of that pool, so
   * the auto holes after it shift (see "The setup panel" in
   * docs/CAST_OVERLAYS.md). */
  function defaultSettings(): StoredSettings {
    return {
      scene: "quad",
      focusSlot: 1,
      slots: [null, null, null, null],
      cams: 2,
      caster1: race.casters[0]?.user.twitch_username ?? "",
      caster2: race.casters[1]?.user.twitch_username ?? "",
      delayS: 0,
      eventSlug: race.event_slug ?? "",
      stageKey: stageKeyOf(race.event_slot),
    };
  }

  const SCENE_IDS: CastSceneId[] = [
    "teams",
    "quad",
    "focus",
    "metro",
    "duel",
    "browser",
    "talk",
    ...SLATE_SCENES,
  ];

  // Where the settings are saved: under the race, until the race's own
  // event detail shows its slot is a stage (see below), whose races then
  // share one entry.
  let stageSettingsKey = $state<string | null>(null);

  // A function, not a top-level const: `race` is a prop, and reading it
  // outside a closure would only ever capture its initial value.
  function storageKey(): string {
    return stageSettingsKey ?? `cast-setup:${race.id}`;
  }

  /** The settings saved under `key`, each field checked; null when nothing
   * is saved there. A private window throws on any `localStorage` access,
   * and the panel must still open: every read and write here is wrapped. */
  function loadSettings(key: string): StoredSettings | null {
    const fallback = defaultSettings();
    try {
      const raw = localStorage.getItem(key);
      if (!raw) return null;
      const saved = JSON.parse(raw) as Partial<StoredSettings>;
      return {
        scene: SCENE_IDS.includes(saved.scene as CastSceneId)
          ? (saved.scene as CastSceneId)
          : fallback.scene,
        focusSlot:
          typeof saved.focusSlot === "number" &&
          saved.focusSlot >= 1 &&
          saved.focusSlot <= 4
            ? saved.focusSlot
            : fallback.focusSlot,
        slots:
          Array.isArray(saved.slots) && saved.slots.length === 4
            ? saved.slots
            : fallback.slots,
        cams:
          typeof saved.cams === "number" && saved.cams >= 0 && saved.cams <= 2
            ? saved.cams
            : fallback.cams,
        caster1:
          typeof saved.caster1 === "string" ? saved.caster1 : fallback.caster1,
        caster2:
          typeof saved.caster2 === "string" ? saved.caster2 : fallback.caster2,
        delayS:
          typeof saved.delayS === "number" ? saved.delayS : fallback.delayS,
        eventSlug:
          typeof saved.eventSlug === "string"
            ? saved.eventSlug
            : fallback.eventSlug,
        stageKey:
          typeof saved.stageKey === "string"
            ? saved.stageKey
            : fallback.stageKey,
      };
    } catch {
      return null;
    }
  }

  const initial = loadSettings(storageKey()) ?? defaultSettings();

  let scene = $state<CastSceneId>(initial.scene);
  let focusSlot = $state(initial.focusSlot);
  let slots = $state<(string | null)[]>(initial.slots);
  let slotErrors = $state<(string | null)[]>([null, null, null, null]);
  let cams = $state(initial.cams);
  let caster1 = $state(initial.caster1);
  let caster2 = $state(initial.caster2);
  let delayS = $state(initial.delayS);
  let eventSlug = $state(initial.eventSlug);
  let stageKey = $state(initial.stageKey);

  $effect(() => {
    const settings: StoredSettings = {
      scene,
      focusSlot,
      slots: [...slots],
      cams,
      caster1,
      caster2,
      delayS,
      eventSlug,
      stageKey,
    };
    try {
      localStorage.setItem(storageKey(), JSON.stringify(settings));
    } catch {
      // Private window or storage disabled: settings just don't persist.
    }
  });

  // Whether the OBS files name their Focus and Duel scenes by POV number.
  // One choice for every race, not saved with the race's settings: a caster
  // who maps scene names on a control deck wants them on every file without
  // ticking the box again for each race.
  const POSITION_NAMES_KEY = "cast-setup:position-names";
  function loadPositionNames(): boolean {
    try {
      return localStorage.getItem(POSITION_NAMES_KEY) === "1";
    } catch {
      return false;
    }
  }
  let positionNames = $state(loadPositionNames());
  $effect(() => {
    const value = positionNames ? "1" : "0";
    try {
      localStorage.setItem(POSITION_NAMES_KEY, value);
    } catch {
      // Private window or storage disabled: the choice just doesn't persist.
    }
  });

  function selectScene(option: SceneOption) {
    scene = option.id;
    if (option.focus) focusSlot = option.focus;
  }

  /** Refuses to seat the same runner in two holes: the scenes seat by join
   * order when a hole is silent, and a duplicate would leave another
   * runner unshown instead of failing loudly. */
  function handleSlotChange(i: number, e: Event) {
    const target = e.currentTarget as HTMLSelectElement;
    const name = target.value || null;
    if (name) {
      const dupIndex = slots.findIndex(
        (s, j) =>
          j !== i && s !== null && s.toLowerCase() === name.toLowerCase(),
      );
      if (dupIndex !== -1) {
        // The refusal protects holes actually on screen from silently
        // losing their runner; a duplicate sitting in a hole the current
        // scene doesn't render (the duel scene shows two of the four, and
        // a quad or focus pick keeps the other two) can't be freed from
        // the UI, so it is cleared instead.
        if (dupIndex >= seatCount) {
          slots[dupIndex] = null;
        } else {
          slotErrors[i] = `Already seated in POV ${dupIndex + 1}.`;
          target.value = slots[i] ?? "";
          return;
        }
      }
    }
    slotErrors[i] = null;
    slots[i] = name;
  }

  // The race's own event detail, asked for once whatever the co-brand and
  // stage pickers say: the match file is built from the race's own stage (or
  // showcase), and a stage's races share their settings. Only a race in a
  // stage or showcase slot asks, and the pickers below reuse this request
  // for the same event: the detail is heavy (every race's zone history). A
  // failed request just leaves the match file out.
  function requestOwnEvent(): Promise<EventDetail | null> | null {
    const slug = race.event_slug;
    if (!slug || !stageKeyOf(race.event_slot)) return null;
    return fetchEvent(slug).catch(() => null);
  }
  const ownEventRequest = requestOwnEvent();

  let ownEvent = $state<EventDetail | null>(null);
  let ownStageKey = $derived(stageKeyOf(race.event_slot));
  let ownStage = $derived(
    ownEvent?.stages.find((st) => st.key === ownStageKey) ?? null,
  );
  let ownShowcase = $derived(
    ownEvent?.showcases.find((sc) => sc.key === ownStageKey) ?? null,
  );

  // On a stage, the settings move to the stage's entry, once: the panel
  // adopts what an earlier race of the stage saved there, or else seeds it
  // with its own. From then on the save effect writes there. A showcase
  // keeps its settings per race: its races may seat different runners, and
  // a pin naming someone absent would leave its hole empty.
  onMount(() => {
    ownEventRequest?.then((detail) => {
      ownEvent = detail;
      if (!detail?.stages.some((st) => st.key === ownStageKey)) return;
      const key = `cast-setup:stage:${detail.slug}:${ownStageKey}`;
      const saved = loadSettings(key);
      if (saved) {
        scene = saved.scene;
        focusSlot = saved.focusSlot;
        slots = saved.slots;
        cams = saved.cams;
        caster1 = saved.caster1;
        caster2 = saved.caster2;
        delayS = saved.delayS;
        eventSlug = saved.eventSlug;
        stageKey = saved.stageKey;
      }
      stageSettingsKey = key;
    });
  });

  // The co-brand picker. A failed fetch just leaves the list empty: casting
  // a race outside an event is the common case, not an error. fetchEvents
  // only holds the events on the bill, so a race of an older season adds
  // its own event, fetched by slug: the picker then names the co-brand
  // prefilled from it rather than showing "None" while the URL carries it.
  let events = $state<Pick<EventSummary, "slug" | "name">[]>([]);
  onMount(async () => {
    const list: Pick<EventSummary, "slug" | "name">[] =
      await fetchEvents().catch(() => []);
    const own = race.event_slug;
    if (own && !list.some((ev) => ev.slug === own)) {
      const detail = await (ownEventRequest ??
        fetchEvent(own).catch(() => null));
      if (detail) {
        events = [...list, { slug: detail.slug, name: detail.name }];
        return;
      }
    }
    events = list;
  });

  // The evening scenes' stage picker: only the chosen event's own stages
  // (and showcases) are valid, so this refetches whenever eventSlug changes.
  let stages = $state<(EventStage | EventShowcase)[]>([]);
  $effect(() => {
    const slug = eventSlug;
    if (!slug) {
      stages = [];
      return;
    }
    let cancelled = false;
    // Untracked: a refetched race prop must not refetch the event. A shared
    // read that failed is asked again rather than reused, so a passing
    // network error does not leave the picker empty until a reload.
    const fresh = () => fetchEvent(slug).catch(() => null);
    const request =
      ownEventRequest && slug === untrack(() => race.event_slug)
        ? ownEventRequest.then((detail) => detail ?? fresh())
        : fresh();
    request.then((detail) => {
      if (!cancelled)
        stages = detail ? [...detail.stages, ...detail.showcases] : [];
    });
    return () => {
      cancelled = true;
    };
  });

  function handleEventChange(e: Event) {
    eventSlug = (e.currentTarget as HTMLSelectElement).value;
    stageKey = "";
  }

  let origin = $derived(
    typeof window !== "undefined" ? window.location.origin : "",
  );

  let urlOpts = $derived<CastUrlOpts>({
    raceId: race.id,
    slots,
    cams,
    casters: [caster1 || null, caster2 || null],
    delayS,
    focus: focusSlot,
    event: eventSlug || null,
    eventSlug,
    stageKey,
  });

  let castUrl = $derived(buildCastUrl(origin, scene, urlOpts));
  let guidesUrl = $derived(
    `${castUrl}${castUrl.includes("?") ? "&" : "?"}guides=1`,
  );

  // Selecting an evening scene (talk or a slate) before an event and stage
  // are both chosen builds a URL with an empty path segment
  // (`/overlay/cast/event//talk?...`), which 404s: nothing derived from
  // castUrl should be handed to the caster as if it were usable until then.
  // Every race scene's URL is always valid, whatever slots or casters are
  // filled in.
  let castUrlReady = $derived(
    !isEveningScene(scene) || (!!eventSlug && !!stageKey),
  );
  // The slates show no caster and no cam: the panel's cam settings say
  // nothing about them.
  let isSlate = $derived(isSlateScene(scene));

  // The iframe's own `src` only settles a moment after typing stops, so a
  // caster typing a caster or runner name doesn't reload the preview (and
  // its spectator WebSocket, rebroadcasting the spectator count) on every
  // keystroke. Everything else in the panel stays live off castUrl/urlOpts
  // directly.
  let previewUrl = $state(untrack(() => castUrl));
  $effect(() => {
    const next = castUrlReady ? castUrl : "";
    const timer = setTimeout(() => {
      previewUrl = next;
    }, 500);
    return () => clearTimeout(timer);
  });

  let layout = $derived(sceneLayout(scene, { cams, focus: focusSlot }));
  // One POV dropdown per seat the scene reads (`sceneSeatCount`, the count
  // of p<n> buildCastUrl carries): four on quad, focus and teams, two on
  // duel, none on metro, browser and the evening scenes, which seat nobody.
  let seatCount = $derived(sceneSeatCount(scene));
  // Each hole's auto option names whoever the scene would seat there with
  // that hole silent: the same resolveSlots the scenes run (through
  // raceSeats, which seats the race file too), over the same holes they
  // read (two on duel). A pick moves the auto holes after it, and this is
  // where the caster sees it. `race` is refetched whenever the field
  // changes, so the names follow joins and leaves.
  let autoLabels = $derived.by(() => {
    const wanted = slots.slice(0, seatCount);
    return wanted.map((_, i) => {
      const seated = seatsFor(wanted.map((s, j) => (j === i ? null : s)))[i];
      return seated ? `(auto: ${seated.name})` : "(auto: nobody)";
    });
  });
  // The map is drawn by the page, not pierced: it is listed in the layout
  // only so the guides mode can print its box (see CastPlate's own
  // `role !== "map"` filter). Printing it here too would tell the caster to
  // place a video source over the map itself.
  let positionLines = $derived(
    layout.holes.filter((h) => h.role !== "map").map(formatGeo),
  );

  // Every race scene this race can show, plus the evening scenes once the
  // caster has actually picked which stage they show: an unconfigured
  // evening URL would just point at a 404. On a relay race, then the team
  // POV page of each seated team, what its POV holes take (on the plates'
  // seats and delay, so it follows the holder on their clock).
  let allUrls = $derived.by(() => {
    const ids: CastSceneId[] = ["quad", "focus", "duel", "metro", "browser"];
    if (isRelay) ids.unshift("teams");
    if (eventSlug && stageKey) ids.push("intro", "talk", "pause", "end");
    const urls = ids.map((id) => buildCastUrl(origin, id, urlOpts));
    if (isRelay) {
      seatsFor(slots).forEach((seat, i) => {
        if (seat) {
          urls.push(
            buildTeamPovUrl(origin, {
              raceId: race.id,
              seat: i + 1,
              slots,
              delayS,
            }),
          );
        }
      });
    }
    return urls;
  });

  let urlCopied = $state(false);
  let allCopied = $state(false);

  async function copyUrl() {
    if (!castUrlReady) return;
    if (!(await copyToClipboard(castUrl))) return;
    urlCopied = true;
    setTimeout(() => (urlCopied = false), 2000);
  }

  async function copyAllUrls() {
    if (!(await copyToClipboard(allUrls.join("\n")))) return;
    allCopied = true;
    setTimeout(() => (allCopied = false), 2000);
  }

  // The OBS scene collections (see "The OBS scene collection" in
  // docs/CAST_OVERLAYS.md). Both take the co-brand, casters, cams, delay,
  // pins and scene naming from the panel as it stands, and write every seat
  // out by name.
  // The race file names this race, and opens on the evening scenes under
  // the same rule as allUrls.
  function downloadRaceFile() {
    downloadJson(
      obsFileName("race", race),
      buildObsCollection({
        origin,
        collectionName: `SpeedFog - ${race.name}`,
        seats: seatsFor(slots),
        duelSeats: duelHoleSeats(seatsFor, slots),
        fieldSize: isRelay ? seatOptions.length : race.participants.length,
        url: {
          raceId: race.id,
          cams,
          casters: [caster1 || null, caster2 || null],
          delayS,
          event: eventSlug || null,
          eventSlug,
          stageKey,
        },
        includeEvening: !!eventSlug && !!stageKey,
        positionNames,
        relay: isRelay,
      }),
    );
  }

  // The match file names no race: its scenes are keyed by the race's own
  // stage (never the stage picker's) and follow its current race. A stage
  // seats its declared field, the same from any of its races, and sizes it
  // by who races it (the duel rule); a showcase declares none, so this
  // race's runners stand in. The caster downloads it again once a seat's
  // runner is known, maybe from a panel open since before, so it reads the
  // race's own event afresh (the hint follows; the settings adoption above
  // ran once and does not again). A failed read builds from the detail
  // already loaded.
  async function downloadMatchFile() {
    const slug = race.event_slug;
    if (!ownEvent || !slug) return;
    ownEvent = (await fetchEvent(slug).catch(() => null)) ?? ownEvent;
    const match = ownStage ?? ownShowcase;
    if (!match) return;
    const field = ownStage?.field;
    const seatsFor = (pins: (string | null)[]) =>
      field ? stageSeats(field, pins) : raceSeats(race, pins);
    downloadJson(
      obsFileName("match", race),
      buildObsCollection({
        origin,
        collectionName: `SpeedFog - ${ownEvent.name} - ${match.label}`,
        seats: seatsFor(slots),
        duelSeats: duelHoleSeats(seatsFor, slots),
        fieldSize: field ? stageFieldSize(field) : race.participants.length,
        url: {
          cams,
          casters: [caster1 || null, caster2 || null],
          delayS,
          event: eventSlug || null,
          eventSlug: slug,
          stageKey: ownStageKey,
          stageKeyed: true,
        },
        includeEvening: true,
        positionNames,
      }),
    );
  }
</script>

<div class="cast-setup">
  <div class="cast-setup-header">
    <h2>Cast Setup</h2>
    <button class="close-btn" onclick={onClose} aria-label="Close cast setup"
      >&times;</button
    >
  </div>

  <div class="preview-wrap">
    {#if castUrlReady}
      <!-- The real scene at its real URL, scaled to a third by CastPlate's
           own innerWidth/innerHeight sizing: this is the live race, not a
           drawing of it. It opens its own WebSocket connection, which is
           fine for a setup surface nobody keeps open for the whole race.
           `previewUrl` settles a moment after typing stops rather than
           reloading (and reopening that connection) on every keystroke. -->
      <iframe
        class="preview"
        src={previewUrl}
        width="640"
        height="360"
        title="Scene preview"
      ></iframe>
    {:else}
      <div class="preview preview-empty">
        Pick an event and stage below to preview this scene.
      </div>
    {/if}
  </div>

  <div class="scene-picker">
    {#each sceneOptions as option (option.label)}
      <button
        type="button"
        class="pill"
        class:active={scene === option.id &&
          (option.id !== "focus" || focusSlot === option.focus)}
        onclick={() => selectScene(option)}
      >
        {option.label}
      </button>
    {/each}
  </div>

  {#if seatCount > 0}
    <div class="section">
      <h3>Hole assignment</h3>
      <div class="hole-grid">
        <!-- Only the scene's own POV holes (two on duel); a slot past them
             would be dropped from its URL anyway (see buildCastUrl). -->
        {#each [0, 1, 2, 3].slice(0, seatCount) as i (i)}
          <label class="field">
            <span>POV {i + 1}</span>
            <select
              value={slots[i] ?? ""}
              onchange={(e) => handleSlotChange(i, e)}
            >
              <option value="">{autoLabels[i]}</option>
              {#each seatOptions as option (option.value)}
                <option value={option.value}>{option.label}</option>
              {/each}
            </select>
            {#if slotErrors[i]}
              <span class="field-error">{slotErrors[i]}</span>
            {/if}
          </label>
        {/each}
      </div>
    </div>
  {/if}

  {#if !isSlate}
    <div class="section">
      <h3>Cams</h3>
      <div class="pill-group">
        {#each [0, 1, 2] as n (n)}
          <button
            type="button"
            class="pill"
            class:active={cams === n}
            onclick={() => (cams = n)}
          >
            {n}
          </button>
        {/each}
      </div>
      <label class="field">
        <span>Caster 1</span>
        <input type="text" bind:value={caster1} placeholder="twitch username" />
      </label>
      <label class="field">
        <span>Caster 2</span>
        <input type="text" bind:value={caster2} placeholder="twitch username" />
      </label>
    </div>
  {/if}

  <div class="section">
    <h3>Event</h3>
    <label class="field">
      <span>Co-brand</span>
      <select value={eventSlug} onchange={handleEventChange}>
        <option value="">None</option>
        {#each events as ev (ev.slug)}
          <option value={ev.slug}>{ev.name}</option>
        {/each}
      </select>
    </label>
    {#if isEveningScene(scene)}
      <label class="field">
        <span>Stage</span>
        <select bind:value={stageKey} disabled={!eventSlug}>
          <option value="">Select a stage</option>
          {#each stages as st (st.key)}
            <option value={st.key}>{st.label}</option>
          {/each}
        </select>
      </label>
    {/if}
  </div>

  {#if !isEveningScene(scene)}
    <div class="section">
      <h3>Delay</h3>
      <label class="field">
        <span>Seconds</span>
        <input type="number" min="0" max="60" bind:value={delayS} />
      </label>
    </div>
  {/if}

  <div class="section">
    <h3>URL</h3>
    {#if castUrlReady}
      <div class="url-row">
        <input type="text" readonly value={castUrl} class="url-input" />
        <button class="btn btn-primary" onclick={copyUrl}>
          {urlCopied ? "Copied!" : "Copy"}
        </button>
      </div>
    {:else}
      <p class="hint">Pick an event and stage above to get this scene's URL.</p>
    {/if}
    <div class="url-actions">
      <button class="btn btn-outline" onclick={copyAllUrls}>
        {allCopied ? "Copied!" : "Copy all scene URLs"}
      </button>
      <button class="btn btn-outline" onclick={downloadRaceFile}>
        Download OBS scenes
      </button>
      {#if ownStage || ownShowcase}
        <button class="btn btn-outline" onclick={downloadMatchFile}>
          Download OBS scenes for the match
        </button>
      {/if}
    </div>
    {#if ownStage && !stageFieldSettled(ownStage.field)}
      <p class="hint url-actions-hint">
        The match's field is not settled yet: seats without a runner stay empty.
      </p>
    {/if}
    <label
      class="check"
      title="Names the Focus and Duel scenes by POV number (Focus: 1, Duel: 1 vs 2 and so on) instead of by runner, so they keep their names from one race to the next (handy for a control deck)."
    >
      <input type="checkbox" bind:checked={positionNames} />
      Name scenes by position
    </label>
  </div>

  <!-- A slate pierces no hole: nothing to place under it. -->
  {#if !isSlate}
    <div class="section">
      <h3>OBS positions</h3>
      <p class="hint">
        Add a Browser source at 1920&times;1080 and place the video sources
        underneath at these positions.
      </p>
      <div class="positions">
        {#each positionLines as line (line)}
          <div class="position-row">{line}</div>
        {/each}
      </div>
      {#if castUrlReady}
        <a href={guidesUrl} target="_blank" rel="noopener noreferrer"
          >Open with position guides</a
        >
      {:else}
        <span class="hint"
          >Pick an event and stage above to open this link.</span
        >
      {/if}
    </div>
  {/if}
</div>

<style>
  .cast-setup {
    background: var(--color-surface);
    border: 1px solid var(--color-border);
    border-radius: var(--radius-lg);
    padding: 1.5rem;
  }

  .cast-setup-header {
    display: flex;
    justify-content: space-between;
    align-items: center;
    margin-bottom: 1rem;
  }

  .cast-setup-header h2 {
    margin: 0;
    color: var(--color-gold);
    font-size: var(--font-size-lg);
    font-weight: 600;
    letter-spacing: 0.06em;
    text-transform: uppercase;
  }

  .close-btn {
    background: none;
    border: none;
    color: var(--color-text-secondary);
    font-size: 1.5rem;
    cursor: pointer;
    padding: 0;
    line-height: 1;
  }

  .close-btn:hover {
    color: var(--color-text);
  }

  .preview-wrap {
    margin-bottom: 1.25rem;
  }

  .preview {
    display: block;
    width: 640px;
    max-width: 100%;
    height: 360px;
    border: 1px solid var(--color-border);
    border-radius: var(--radius-sm);
    background: #000;
  }

  .preview-empty {
    display: flex;
    align-items: center;
    justify-content: center;
    padding: 1rem;
    text-align: center;
    color: var(--color-text-secondary);
    font-size: var(--font-size-sm);
  }

  .scene-picker,
  .pill-group {
    display: flex;
    flex-wrap: wrap;
    gap: 0.4rem;
    margin-bottom: 1.25rem;
  }

  .pill {
    padding: 0.35rem 0.8rem;
    border: 1px solid var(--color-border);
    border-radius: 999px;
    background: var(--color-bg);
    color: var(--color-text-secondary);
    font-size: var(--font-size-sm);
    cursor: pointer;
  }

  .pill:hover {
    color: var(--color-text);
  }

  .pill.active {
    background: var(--color-gold);
    border-color: var(--color-gold);
    color: var(--color-bg);
  }

  .section {
    margin-bottom: 1.25rem;
  }

  .section:last-child {
    margin-bottom: 0;
  }

  .section h3 {
    margin: 0 0 0.5rem 0;
    font-size: var(--font-size-base);
    color: var(--color-text);
  }

  .hole-grid {
    display: grid;
    grid-template-columns: repeat(2, minmax(0, 1fr));
    gap: 0.75rem;
  }

  .field {
    display: flex;
    flex-direction: column;
    gap: 0.25rem;
    font-size: var(--font-size-sm);
    color: var(--color-text-secondary);
    margin-bottom: 0.5rem;
  }

  .field:last-child {
    margin-bottom: 0;
  }

  .field-error {
    color: var(--color-danger);
    font-size: var(--font-size-xs);
  }

  .url-row {
    display: flex;
    gap: 0.5rem;
    margin-bottom: 0.5rem;
  }

  .url-input {
    flex: 1;
    font-family: var(--font-mono);
    font-size: var(--font-size-sm);
    min-width: 0;
  }

  .url-actions {
    display: flex;
    flex-wrap: wrap;
    gap: 0.5rem;
  }

  .url-actions-hint {
    margin-top: 0.5rem;
  }

  /* As wide as the box and its label: the tooltip should not answer a
   * hover over the empty row beside them. */
  .check {
    display: flex;
    width: fit-content;
    align-items: center;
    gap: 0.4rem;
    margin-top: 0.75rem;
    font-size: var(--font-size-sm);
    color: var(--color-text);
    cursor: pointer;
  }

  .positions {
    font-family: var(--font-mono);
    font-size: var(--font-size-sm);
    background: var(--color-bg);
    border: 1px solid var(--color-border);
    border-radius: var(--radius-sm);
    padding: 0.5rem 0.75rem;
    margin-bottom: 0.5rem;
  }

  .position-row {
    padding: 0.15rem 0;
  }

  .hint {
    color: var(--color-text-secondary);
    font-size: var(--font-size-sm);
    margin: 0 0 0.5rem 0;
  }
</style>
