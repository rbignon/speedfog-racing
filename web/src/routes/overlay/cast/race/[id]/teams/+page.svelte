<script lang="ts">
  // The Teams scene of a relay race: the seated teams' rosters, with what
  // each runner has played (the relay roster: races, best in the race's
  // pool, dominant trait), shown mostly before the start. See "The Teams
  // scene" in docs/CAST_OVERLAYS.md.
  import { untrack } from "svelte";
  import { SvelteSet } from "svelte/reactivity";
  import { fetchRelayRoster, type RelayRosterMember } from "$lib/api";
  import { raceStore } from "$lib/stores/race.svelte";
  import { sceneStatus } from "$lib/cast/scene-status.svelte";
  import { sceneLayout } from "$lib/cast/layout";
  import { resolveSlots } from "$lib/cast/params";
  import { castRace } from "$lib/cast/race.svelte";
  import { teamColumnRows } from "$lib/cast/teams";
  import { coalesced, relaySeatKey, relaySeatPool } from "$lib/relay";
  import { PLAYER_COLORS } from "$lib/dag/constants";
  import CastPlate from "$lib/components/cast/CastPlate.svelte";
  import CastDesk from "$lib/components/cast/CastDesk.svelte";
  import CastTeamColumn from "$lib/components/cast/CastTeamColumn.svelte";

  let { data } = $props();
  let params = $derived(data.castParams);

  // The teams of the seats p1..p4, in seat order; an empty seat draws no
  // column.
  let teams = $derived(
    resolveSlots(relaySeatPool(raceStore.leaderboard), params.slots).filter(
      (row) => row !== null,
    ),
  );
  let layout = $derived(
    sceneLayout("teams", { cams: params.cams, teams: teams.length || 1 }),
  );
  // "setup" until the start countdown is over: see sceneStatus.
  const shownStatus = sceneStatus(() => ({
    status: raceStore.race?.status ?? data.race.status,
    startedAt: raceStore.race?.started_at ?? data.race.started_at,
    delayMs: params.delayMs,
  }));
  let raceStatus = $derived(shownStatus.current);

  // The REST race: each team's first runner, the team size and the pool's
  // name, read again when the teams change.
  const rest = castRace(() => data.race);
  let poolName = $derived(
    rest.current.pool_display_name ?? rest.current.pool_name ?? null,
  );

  // The roster's figures, by participant id. Read on load, and again for a
  // member it does not list yet (a runner who joined since); a member is
  // asked for once, unless the read fails.
  let roster = $state<Map<string, RelayRosterMember>>(new Map());
  const askedFor = new SvelteSet<string>();
  const rosterFetch = coalesced(async () => {
    try {
      const fresh = await fetchRelayRoster(data.race.id);
      roster = new Map(fresh.members.map((m) => [m.participant_id, m]));
    } catch (e) {
      askedFor.clear();
      console.error("Failed to load the relay roster:", e);
    }
  }, 250);
  $effect(() => {
    const ids = teams.flatMap((row) =>
      (row.relay_members ?? []).map((m) => m.participant_id),
    );
    const missing = untrack(() =>
      ids.filter((id) => !roster.has(id) && !askedFor.has(id)),
    );
    if (missing.length === 0) return;
    for (const id of missing) askedFor.add(id);
    rosterFetch.request();
  });
  $effect(() => () => rosterFetch.cancel());

  let columns = $derived(
    teams.map((row) => {
      const firstRunnerId =
        rest.current.relay_teams.find(
          (t) => relaySeatKey(t.id) === row.twitch_username,
        )?.first_runner_id ?? null;
      return {
        id: row.id,
        name: row.twitch_display_name || row.twitch_username,
        color: PLAYER_COLORS[row.color_index % PLAYER_COLORS.length],
        rows: teamColumnRows(row, roster, raceStatus, firstRunnerId),
      };
    }),
  );
</script>

<CastPlate scene="teams" cams={params.cams} guides={params.guides}>
  {#each columns as column, i (column.id)}
    <CastTeamColumn
      rect={layout.panels[`team${i + 1}`]}
      name={column.name}
      color={column.color}
      rows={column.rows}
      teamSize={rest.current.relay_team_size ?? column.rows.length}
      {poolName}
      setup={raceStatus === "setup"}
    />
  {/each}
  <CastDesk
    scene="teams"
    race={data.race}
    cams={params.cams}
    casters={params.casters}
    partnerName={data.partnerName}
  />
</CastPlate>
