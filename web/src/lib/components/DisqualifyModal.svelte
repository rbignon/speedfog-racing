<script lang="ts">
  import { untrack } from "svelte";
  import {
    cancelDisqualification,
    disqualifyParticipant,
    type Participant,
    type RaceDetail,
  } from "$lib/api";
  import ConfirmModal from "./ConfirmModal.svelte";

  interface Props {
    race: RaceDetail;
    raceStatus: string;
    preselectedId?: string | null;
    suggestedReason?: string;
    onDone: (race: RaceDetail) => void;
    onClose: () => void;
  }

  let {
    race,
    raceStatus,
    preselectedId = null,
    suggestedReason = "",
    onDone,
    onClose,
  }: Props = $props();

  let isRelay = $derived(race.relay_team_size != null);
  // After a reset the race is back in setup with its disqualifications kept:
  // the dialog then only lists them, to cancel.
  let setupView = $derived(raceStatus === "setup");
  // A relay disqualification can only be cancelled once the race is back in setup.
  let canCancel = $derived(setupView || !isRelay);
  let disqualified = $derived(
    race.participants.filter((p) => p.status === "disqualified"),
  );
  let selectedId = $state(untrack(() => preselectedId ?? ""));
  let reason = $state(untrack(() => suggestedReason));
  let scope = $state<"runner" | "team">("team");
  let disqualifiedTeams = $derived(
    new Set(
      (race.relay_teams ?? [])
        .filter((t) => t.status === "disqualified")
        .map((t) => t.id),
    ),
  );
  // The team kind also takes a member disqualified alone before: their team
  // then goes out on their account (never one already disqualified).
  let eligible = $derived(
    race.participants.filter(
      (p) =>
        p.status !== "disqualified" ||
        (isRelay &&
          scope === "team" &&
          p.relay_team_id != null &&
          !disqualifiedTeams.has(p.relay_team_id)),
    ),
  );
  let loading = $state(false);
  let error = $state<string | null>(null);

  function runnerName(p: Participant): string {
    return p.user.twitch_display_name || p.user.twitch_username;
  }

  async function confirm() {
    if (!eligible.some((p) => p.id === selectedId)) {
      error = "Pick a runner.";
      return;
    }
    if (!reason.trim()) {
      error = "A reason is required.";
      return;
    }
    loading = true;
    error = null;
    try {
      onDone(
        await disqualifyParticipant(
          race.id,
          selectedId,
          reason.trim(),
          isRelay ? scope : undefined,
        ),
      );
    } catch (e) {
      error = e instanceof Error ? e.message : "Disqualification failed.";
    } finally {
      loading = false;
    }
  }

  async function cancel(participantId: string) {
    loading = true;
    error = null;
    try {
      onDone(await cancelDisqualification(race.id, participantId));
    } catch (e) {
      error = e instanceof Error ? e.message : "Cancellation failed.";
    } finally {
      loading = false;
    }
  }
</script>

<ConfirmModal
  title={setupView ? "Disqualified runners" : "Disqualify a runner"}
  message={setupView
    ? "A reset kept these disqualifications. Cancelling one lets the runner start over with everyone else."
    : isRelay
      ? "The runner keeps a DQ tag and gets no result, points or rewards from this race. On a relay race it can only be cancelled after a reset sends the race back to setup."
      : "The runner keeps a DQ tag and gets no result, points or rewards from this race. You can cancel it later."}
  confirmLabel="Disqualify"
  cancelLabel={setupView ? "Close" : "Cancel"}
  danger
  {loading}
  {error}
  onConfirm={setupView ? undefined : confirm}
  onCancel={onClose}
>
  {#if !setupView}
    <label class="field">
      <span>Runner</span>
      <select bind:value={selectedId}>
        <option value="" disabled>Choose a runner</option>
        {#each eligible as p (p.id)}
          <option value={p.id}
            >{runnerName(p)}{p.status === "disqualified"
              ? " (disqualified alone)"
              : ""}</option
          >
        {/each}
      </select>
    </label>
    {#if isRelay}
      <div class="field" role="radiogroup" aria-labelledby="dq-scope-label">
        <span id="dq-scope-label">Disqualify</span>
        <label class="radio-label">
          <input type="radio" name="dq-scope" value="team" bind:group={scope} />
          The team: the whole team is out
        </label>
        <label class="radio-label">
          <input
            type="radio"
            name="dq-scope"
            value="runner"
            bind:group={scope}
          />
          This runner only: the team plays on
        </label>
      </div>
    {/if}
    <label class="field">
      <span>Reason</span>
      <textarea bind:value={reason} maxlength="500" rows="3"></textarea>
    </label>
  {/if}
  {#if disqualified.length > 0}
    {#if !setupView}<h3>Disqualified</h3>{/if}
    <ul class="dq-list">
      {#each disqualified as p (p.id)}
        <li>
          <span class="runner">{runnerName(p)}</span>
          {#if p.disqualification_reason}
            <span class="reason">{p.disqualification_reason}</span>
          {/if}
          {#if canCancel}
            <button
              type="button"
              class="btn btn-outline"
              disabled={loading}
              onclick={() => cancel(p.id)}>Cancel disqualification</button
            >
          {/if}
        </li>
      {/each}
    </ul>
  {/if}
</ConfirmModal>

<style>
  .field {
    display: flex;
    flex-direction: column;
    gap: 0.35rem;
    margin-bottom: 0.75rem;
    font-size: var(--font-size-sm);
  }

  .radio-label {
    display: flex;
    align-items: center;
    gap: 0.5rem;
    cursor: pointer;
  }

  select,
  textarea {
    font: inherit;
  }

  h3 {
    margin: 1rem 0 0.5rem;
    font-size: var(--font-size-sm);
    text-transform: uppercase;
    letter-spacing: 0.06em;
    color: var(--color-text-secondary);
  }

  .dq-list {
    list-style: none;
    margin: 0;
    padding: 0;
  }

  .dq-list li {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 0.75rem;
    padding: 0.35rem 0;
  }

  .runner {
    font-weight: 600;
  }

  .reason {
    color: var(--color-text-secondary);
    flex: 1;
  }
</style>
