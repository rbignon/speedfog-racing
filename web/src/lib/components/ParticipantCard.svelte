<script lang="ts">
  import type { Participant } from "$lib/api";
  import LiveBadge from "./LiveBadge.svelte";
  import { rewards } from "$lib/stores/rewards.svelte";

  interface Props {
    participant: Participant;
    liveStatus?: string;
    isOrganizer?: boolean;
    isCurrentUser?: boolean;
    isLive?: boolean;
    streamUrl?: string | null;
    canRemove?: boolean;
    onRemove?: () => void;
    /** Tooltip of the remove button (the cross, or a relay race's three-dot menu). */
    removeTitle?: string;
    /** Glyph of the button: a cross, or a three-dot menu button. */
    removeIcon?: "cross" | "menu";
    /** Whether the menu the button opens is showing (menu icon only). */
    menuOpen?: boolean;
  }

  let {
    participant,
    liveStatus,
    isOrganizer = false,
    isCurrentUser = false,
    isLive = false,
    streamUrl = null,
    canRemove = false,
    onRemove,
    removeTitle = "Remove participant",
    removeIcon = "cross",
    menuOpen = false,
  }: Props = $props();

  let effectiveStatus = $derived(liveStatus ?? participant.status);
  let equippedBadge = $derived(
    rewards.lookupBadge(participant.user.equipped_badge_id),
  );

  function templateFor() {
    const id = participant.user.equipped_name_template_id;
    if (!id || id === "default") return null;
    return rewards.lookupTemplate(id);
  }

  function nameStyleFor(): string {
    const t = templateFor();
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

  function backgroundStyleFor(): string {
    const t = templateFor();
    return t?.background_css ? `background: ${t.background_css};` : "";
  }
</script>

<div
  class="participant-card"
  class:current-user={isCurrentUser}
  style={backgroundStyleFor()}
>
  <span class="status-dot" class:ready={effectiveStatus === "ready"}></span>
  {#if participant.user.twitch_avatar_url}
    <img src={participant.user.twitch_avatar_url} alt="" class="avatar" />
  {:else}
    <div class="avatar-placeholder"></div>
  {/if}
  <div class="info">
    <span class="name">
      <a
        href="/user/{participant.user.twitch_username}"
        class="name-text name-link"
        style={nameStyleFor()}
      >
        {participant.user.twitch_display_name ||
          participant.user.twitch_username}
      </a>
      {#if equippedBadge}
        <img
          src="/badges/{equippedBadge.icon_filename}"
          alt={equippedBadge.name}
          title={equippedBadge.name}
          class="participant-badge"
        />
      {/if}
    </span>
    <span class="status-text">{effectiveStatus}</span>
  </div>
  {#if isLive}
    <LiveBadge
      href={streamUrl ??
        `https://twitch.tv/${participant.user.twitch_username}`}
      onclick={(e) => e.stopPropagation()}
    />
  {/if}
  {#if isOrganizer}
    <span class="organizer-badge">Org</span>
  {/if}
  {#if canRemove}
    {#if removeIcon === "menu"}
      <button
        class="remove-btn menu-btn"
        onclick={onRemove}
        title={removeTitle}
        aria-haspopup="menu"
        aria-expanded={menuOpen}
      >
        <svg width="16" height="16" viewBox="0 0 16 16" fill="currentColor">
          <circle cx="8" cy="3" r="1.5" />
          <circle cx="8" cy="8" r="1.5" />
          <circle cx="8" cy="13" r="1.5" />
        </svg>
      </button>
    {:else}
      <button class="remove-btn" onclick={onRemove} title={removeTitle}
        >&times;</button
      >
    {/if}
  {/if}
</div>

<style>
  .participant-card {
    display: flex;
    align-items: center;
    gap: 0.75rem;
    padding: 0.75rem;
    background: var(--color-bg);
    border-radius: var(--radius-sm);
  }

  /* Brass is the viewer's-own-run hue (route lines, week line): the "you"
   * marker rides it too, keeping fog for transient interaction only. */
  .participant-card.current-user {
    border-left: 3px solid var(--color-warning);
    background: rgba(200, 164, 78, 0.06);
  }

  .status-dot {
    width: 8px;
    height: 8px;
    border-radius: 50%;
    background: var(--color-text-disabled);
    flex-shrink: 0;
  }

  .status-dot.ready {
    background: var(--color-success);
    box-shadow: 0 0 4px var(--color-success);
  }

  .avatar {
    width: 32px;
    height: 32px;
    border-radius: 50%;
    flex-shrink: 0;
  }

  .avatar-placeholder {
    width: 32px;
    height: 32px;
    border-radius: 50%;
    background: var(--color-border);
    flex-shrink: 0;
  }

  .info {
    flex: 1;
    min-width: 0;
  }

  .name {
    display: flex;
    align-items: center;
    gap: 0.4rem;
    font-weight: 500;
    white-space: nowrap;
    overflow: hidden;
    min-width: 0;
  }

  .name-text {
    overflow: hidden;
    text-overflow: ellipsis;
    min-width: 0;
  }

  .name-link {
    color: inherit;
    text-decoration: none;
  }

  .name-link:hover {
    color: var(--color-purple);
  }

  .status-text {
    display: block;
    font-size: var(--font-size-sm);
    color: var(--color-text-secondary);
    text-transform: capitalize;
  }

  .organizer-badge {
    padding: 0.15rem 0.4rem;
    border-radius: var(--radius-sm);
    font-size: var(--font-size-xs);
    font-weight: 600;
    text-transform: uppercase;
    letter-spacing: 0.05em;
    background: rgba(200, 164, 78, 0.15);
    color: var(--color-gold);
    flex-shrink: 0;
  }

  .remove-btn {
    background: none;
    border: none;
    color: var(--color-text-disabled);
    font-size: 1.2rem;
    cursor: pointer;
    padding: 0 0.25rem;
    line-height: 1;
    flex-shrink: 0;
  }

  .remove-btn:hover {
    color: var(--color-danger);
  }

  .remove-btn.menu-btn {
    display: flex;
    align-items: center;
  }

  .remove-btn.menu-btn:hover {
    color: var(--color-text);
  }

  .participant-badge {
    width: 18px;
    height: 18px;
    vertical-align: middle;
    flex-shrink: 0;
  }
</style>
