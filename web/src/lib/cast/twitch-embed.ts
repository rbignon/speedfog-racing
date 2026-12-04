/**
 * Twitch's embed script (https://dev.twitch.tv/docs/embed/video-and-clips/),
 * loaded once per page. Only what the team POV page uses is typed.
 */

const EMBED_SCRIPT = "https://player.twitch.tv/js/embed/v1.js";

export interface TwitchPlayer {
  setChannel(channel: string): void;
  setMuted(muted: boolean): void;
  isPaused(): boolean;
  play(): void;
  addEventListener(event: string, callback: () => void): void;
}

export interface TwitchPlayerOptions {
  channel: string;
  width: string;
  height: string;
  /** Every hostname the page is embedded under: the page's own. */
  parent: string[];
  autoplay: boolean;
  muted: boolean;
}

export interface TwitchNs {
  Player: new (
    element: string | HTMLElement,
    options: TwitchPlayerOptions,
  ) => TwitchPlayer;
}

let loading: Promise<TwitchNs> | null = null;

/** The embed API, its script injected on the first call. A failed load
 * rejects and is forgotten, so a later call tries again: an OBS source stays
 * up for hours and must not keep a network blip for good. */
export function loadTwitchEmbed(): Promise<TwitchNs> {
  const w = window as unknown as { Twitch?: TwitchNs };
  if (w.Twitch) return Promise.resolve(w.Twitch);
  if (loading) return loading;
  loading = new Promise<TwitchNs>((resolve, reject) => {
    const script = document.createElement("script");
    script.src = EMBED_SCRIPT;
    script.onload = () =>
      w.Twitch ? resolve(w.Twitch) : reject(new Error("no Twitch embed API"));
    script.onerror = () => {
      script.remove();
      reject(new Error("Twitch embed script failed to load"));
    };
    document.head.appendChild(script);
  }).catch((e: unknown) => {
    loading = null;
    throw e;
  });
  return loading;
}
