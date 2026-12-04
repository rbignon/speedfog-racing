<script lang="ts">
  // The team POV of a relay race: an OBS source under a team's POV hole that
  // shows whoever plays for the team, switching the embedded Twitch player's
  // channel when the baton passes. It reads the layout's store, which is
  // already held back by the caster's `delay`, so it switches on the plate's
  // clock. Nothing may ever be drawn over the player: Twitch refuses to
  // autoplay an embed another element covers. See "Relay races" in
  // docs/CAST_OVERLAYS.md.
  import { untrack } from "svelte";
  import { page } from "$app/state";
  import { fetchRace, type RaceDetail } from "$lib/api";
  import { raceStore } from "$lib/stores/race.svelte";
  import { resolveSlots } from "$lib/cast/params";
  import { nextPovLogin, parseSeat } from "$lib/cast/pov";
  import { loadTwitchEmbed, type TwitchPlayer } from "$lib/cast/twitch-embed";
  import {
    coalesced,
    needsRaceRefetch,
    relaySeatKey,
    relaySeatRunnerId,
  } from "$lib/relay";

  let { data } = $props();

  /** How long a failed embed script load waits before the next try. */
  const EMBED_RETRY_MS = 10_000;

  const seat = parseSeat(page.url);

  // The REST race: the members' Twitch logins and each team's first runner.
  // Read again when the teams change (in setup), as the race page does.
  let race = $state<RaceDetail>(untrack(() => data.race));
  const refetch = coalesced(async () => {
    try {
      const fresh = await fetchRace(race.id);
      if (fresh.id === race.id) race = fresh;
    } catch (e) {
      console.error("Failed to refresh the race:", e);
    }
  }, 250);

  let raceStatus = $derived(raceStore.race?.status ?? race.status);
  let team = $derived(
    seat
      ? resolveSlots(raceStore.leaderboard, data.castParams.slots)[seat - 1]
      : null,
  );
  let firstRunnerId = $derived.by(() => {
    const key = team?.twitch_username;
    return (
      race.relay_teams.find((t) => relaySeatKey(t.id) === key)
        ?.first_runner_id ?? null
    );
  });
  let runnerId = $derived(
    team ? relaySeatRunnerId(team, raceStatus, firstRunnerId) : null,
  );
  let logins = $derived(
    new Map(race.participants.map((p) => [p.id, p.user.twitch_username])),
  );

  $effect(() => {
    const rows = raceStore.participants;
    const need = untrack(() =>
      needsRaceRefetch({
        isRelay: true,
        raceStatus,
        loaded: raceStore.race !== null,
        rows,
        restIds: race.participants.map((p) => p.id),
      }),
    );
    if (need) refetch.request();
  });

  // The channel shown. A runner the page cannot name yet keeps the channel up
  // and asks for the race again.
  let login = $state<string | null>(null);
  $effect(() => {
    if (!team) {
      login = null;
      return;
    }
    const id = runnerId;
    if (id && !logins.has(id)) untrack(() => refetch.request());
    login = nextPovLogin(
      untrack(() => login),
      id,
      logins,
    );
  });

  let host = $state<HTMLDivElement | null>(null);
  let retry = $state(0);
  let player: TwitchPlayer | null = null;
  let playerHost: HTMLDivElement | null = null;
  let shown: string | null = null;
  let creating = false;

  $effect(() => {
    const want = login;
    const el = host;
    void retry;
    if (!el) {
      // The seat lost its team: the player went with its element.
      player = null;
      playerHost = null;
      shown = null;
      return;
    }
    if (!want) return;
    if (player && playerHost === el) {
      if (shown !== want) {
        player.setChannel(want);
        shown = want;
      }
      return;
    }
    if (creating) return;
    creating = true;
    loadTwitchEmbed()
      .then((Twitch) => {
        creating = false;
        if (host !== el || !login) return;
        player = new Twitch.Player(el, {
          channel: login,
          width: "100%",
          height: "100%",
          parent: [location.hostname],
          autoplay: true,
          // The OBS source carries the mute, as for the other POV sources.
          muted: false,
        });
        playerHost = el;
        shown = login;
      })
      .catch((e: unknown) => {
        creating = false;
        console.error(e);
        setTimeout(() => (retry += 1), EMBED_RETRY_MS);
      });
  });

  $effect(() => () => refetch.cancel());
</script>

<div class="pov">
  {#if team}
    <div class="player" bind:this={host}></div>
  {/if}
</div>

<style>
  .pov {
    position: fixed;
    inset: 0;
    background: #000;
  }

  .player {
    position: absolute;
    inset: 0;
  }

  .player :global(iframe) {
    width: 100%;
    height: 100%;
    border: 0;
  }
</style>
