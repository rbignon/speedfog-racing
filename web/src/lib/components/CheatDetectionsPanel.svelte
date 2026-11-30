<script lang="ts">
  import type { DebugFlags } from "$lib/api";
  import { detectionRows } from "$lib/debugFlags";
  import { formatIgt } from "$lib/dag/popupData";

  interface Props {
    detections: Record<string, DebugFlags>;
    // One row per runner, keyed as the detections are (a relay race's live
    // rows are teams: its runners come from relayRunnerRows).
    participants: {
      id: string;
      twitch_username: string;
      twitch_display_name: string | null;
      status: string;
    }[];
    zoneNames?: Map<string, string> | null;
    // Opens the disqualification flow for a flagged runner, with a
    // suggested reason built from the detected flags.
    onDisqualify?: (participantId: string, suggestedReason: string) => void;
    // Label of that action ("Invalidate" for a solo run).
    actionLabel?: string;
  }

  let {
    detections,
    participants,
    zoneNames = null,
    onDisqualify,
    actionLabel = "Disqualify",
  }: Props = $props();

  function isDisqualified(id: string): boolean {
    return participants.some((p) => p.id === id && p.status === "disqualified");
  }

  let rows = $derived(detectionRows(detections));

  function runnerName(id: string): string {
    const p = participants.find((x) => x.id === id);
    return p ? p.twitch_display_name || p.twitch_username : "Unknown runner";
  }

  function zoneLabel(nodeId: string | null): string {
    if (!nodeId) return "Unknown zone";
    return zoneNames?.get(nodeId) ?? nodeId;
  }
</script>

{#if rows.length > 0}
  <section class="cheat-detections" aria-label="Cheat detections">
    <h3>Cheat detections</h3>
    <ul class="runners">
      {#each rows as row (row.participantId)}
        <li>
          <span class="runner">{runnerName(row.participantId)}</span>
          {#if onDisqualify && !isDisqualified(row.participantId)}
            <button
              type="button"
              class="btn btn-danger disqualify"
              onclick={() =>
                onDisqualify(
                  row.participantId,
                  `Cheat tool detected: ${row.flags.map((f) => f.label).join(", ")}`,
                )}>{actionLabel}</button
            >
          {/if}
          <ul class="flags">
            {#each row.flags as flag (flag.name)}
              <li>
                <span class="flag">{flag.label}</span>
                <span class="igt">{formatIgt(flag.igtMs)}</span>
                <span class="zone">{zoneLabel(flag.nodeId)}</span>
              </li>
            {/each}
          </ul>
        </li>
      {/each}
    </ul>
  </section>
{/if}

<style>
  .cheat-detections {
    border-left: 3px solid var(--color-danger);
    padding: 0.75rem 1rem;
    margin-top: 1rem;
  }

  h3 {
    margin: 0 0 0.5rem;
    font-size: var(--font-size-sm);
    color: var(--color-danger);
    text-transform: uppercase;
    letter-spacing: 0.06em;
  }

  ul {
    list-style: none;
    margin: 0;
    padding: 0;
  }

  .runners > li + li {
    margin-top: 0.5rem;
  }

  .runner {
    font-weight: 600;
  }

  .disqualify {
    margin-left: 0.75rem;
    padding: 0.1rem 0.5rem;
    font-size: var(--font-size-xs);
  }

  .flags li {
    display: flex;
    flex-wrap: wrap;
    gap: 0.75rem;
    font-size: var(--font-size-sm);
  }

  .igt,
  .zone {
    color: var(--color-text-secondary);
    font-family: var(--font-mono);
  }
</style>
