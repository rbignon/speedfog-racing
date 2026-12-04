<script lang="ts">
  /* The state icon of a relay team's member: torch for the holder, hourglass
   * waiting, check in a circle ready, checkered flag finished, no-entry sign
   * out. Drawn in currentColor: the parent colors it. */
  import type { RelayMemberState } from "$lib/relay";

  let {
    state,
    label,
    size = 13,
  }: { state: RelayMemberState; label: string; size?: number } = $props();
</script>

<svg
  viewBox="0 0 16 16"
  width={size}
  height={size}
  role="img"
  aria-label={label}
>
  {#if state === "playing"}
    <path
      d="M8 .4c.9 2.4 4.8 3.8 4.8 7.8A4.8 4.8 0 0 1 8 12.5a4.8 4.8 0 0 1-4.8-4.3c0-2.2 1.2-3.4 2.3-4.2-.1 1.6.6 2.6 1.6 2.8C7 4.6 7.4 2.4 8 .4z"
      fill="currentColor"
    />
    <path d="M6.1 13h3.8l-1 2.7H7.1z" fill="currentColor" opacity=".7" />
  {:else if state === "waiting"}
    <path
      d="M4 1.8h8M4 14.2h8"
      stroke="currentColor"
      stroke-width="1.6"
      stroke-linecap="round"
    />
    <path
      d="M5 1.8c0 3.2 3 4 3 6.2s-3 3-3 6.2M11 1.8c0 3.2-3 4-3 6.2s3 3 3 6.2"
      fill="none"
      stroke="currentColor"
      stroke-width="1.5"
    />
    <path
      d="M5.7 14.2c.4-1.7 1.3-2.3 2.3-2.3s1.9.6 2.3 2.3z"
      fill="currentColor"
    />
  {:else if state === "finished"}
    <path
      d="M3.2 1.5v13.2"
      stroke="currentColor"
      stroke-width="1.6"
      stroke-linecap="round"
    />
    <path
      d="M3.9 2.2h9.3v6.4H3.9z"
      fill="none"
      stroke="currentColor"
      stroke-width="1.1"
    />
    <path
      d="M3.9 2.2h3.1v3.2H3.9zM10.1 2.2h3.1v3.2h-3.1zM7 5.4h3.1v3.2H7z"
      fill="currentColor"
    />
  {:else if state === "out"}
    <circle
      cx="8"
      cy="8"
      r="5.6"
      fill="none"
      stroke="currentColor"
      stroke-width="1.8"
    />
    <path d="M4.1 11.9l7.8-7.8" stroke="currentColor" stroke-width="1.8" />
  {:else}
    <circle
      cx="8"
      cy="8"
      r="5.6"
      fill="none"
      stroke="currentColor"
      stroke-width="1.8"
    />
    <path
      d="M5.4 8.2l1.8 1.8 3.5-3.7"
      fill="none"
      stroke="currentColor"
      stroke-width="1.8"
      stroke-linecap="round"
      stroke-linejoin="round"
    />
  {/if}
</svg>

<style>
  svg {
    flex: none;
    display: block;
  }
</style>
