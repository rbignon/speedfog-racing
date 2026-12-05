import { describe, expect, it } from "vitest";
import { render } from "@testing-library/svelte";
import CastStandings from "$lib/components/cast/CastStandings.svelte";

const baseProps = {
  totalLayers: 10,
  zoneNames: new Map<string, string>(),
  rect: { x: 0, y: 0, w: 972, h: 230 },
  raceStatus: "running",
};

function fakeParticipant(over: Record<string, unknown> = {}) {
  return {
    id: "p-1",
    twitch_username: "alice",
    twitch_display_name: "Alice",
    status: "playing",
    current_zone: null,
    current_layer: 3,
    igt_ms: 90_000,
    death_count: 0,
    color_index: 0,
    mod_connected: false,
    zone_history: null,
    gap_ms: null,
    equipped_badge_id: null,
    equipped_name_template_id: null,
    ...over,
  };
}

/** The gap cell of the row at index `i` (rows are rendered in the order
 * `participants` is given, matching the already rank-ordered leaderboard). */
function gapCell(container: HTMLElement, i: number): Element | null {
  return container.querySelectorAll(".rrow")[i]?.querySelector(".gap") ?? null;
}

describe("CastStandings: gap column", () => {
  it("shows nothing, not a placeholder, for the leader (gap_ms null)", () => {
    const { container } = render(CastStandings, {
      props: {
        ...baseProps,
        participants: [fakeParticipant({ id: "p-1", gap_ms: null })],
      },
    });
    const cell = gapCell(container, 0);
    expect(cell).not.toBeNull();
    expect(cell?.textContent).toBe("");
  });

  it("reads DNF for an abandoned runner", () => {
    const { container } = render(CastStandings, {
      props: {
        ...baseProps,
        participants: [
          fakeParticipant({ id: "p-1", gap_ms: null }),
          fakeParticipant({
            id: "p-2",
            status: "abandoned",
            gap_ms: null,
          }),
        ],
      },
    });
    const cell = gapCell(container, 1);
    expect(cell?.textContent).toBe("DNF");
    expect(cell?.classList.contains("dnf")).toBe(true);
  });

  it("renders the signed value with the behind colour for a runner behind", () => {
    const { container } = render(CastStandings, {
      props: {
        ...baseProps,
        participants: [
          fakeParticipant({ id: "p-1", gap_ms: null }),
          fakeParticipant({ id: "p-2", gap_ms: 12_345 }),
        ],
      },
    });
    const cell = gapCell(container, 1);
    expect(cell?.textContent).toBe("+0:12");
    expect(cell?.classList.contains("behind")).toBe(true);
    expect(cell?.classList.contains("ahead")).toBe(false);
  });

  it("renders the signed value with the ahead colour for a runner ahead", () => {
    const { container } = render(CastStandings, {
      props: {
        ...baseProps,
        participants: [
          fakeParticipant({ id: "p-1", gap_ms: null }),
          fakeParticipant({ id: "p-2", gap_ms: -8_000 }),
        ],
      },
    });
    const cell = gapCell(container, 1);
    expect(cell?.textContent).toBe("-0:08");
    expect(cell?.classList.contains("ahead")).toBe(true);
    expect(cell?.classList.contains("behind")).toBe(false);
  });

  it("shows a finished runner's final time in the finished colour, over their gap", () => {
    const { container } = render(CastStandings, {
      props: {
        ...baseProps,
        participants: [
          fakeParticipant({ id: "p-1", gap_ms: null }),
          fakeParticipant({
            id: "p-2",
            status: "finished",
            igt_ms: 3_725_000,
            gap_ms: 12_345,
          }),
        ],
      },
    });
    const cell = gapCell(container, 1);
    expect(cell?.textContent).toBe("1:02:05");
    expect(cell?.classList.contains("finished")).toBe(true);
    expect(cell?.classList.contains("behind")).toBe(false);
    expect(cell?.classList.contains("ahead")).toBe(false);
  });
});

describe("CastStandings: row cap", () => {
  // baseProps.rect is 972x230, the real METRO_STANDINGS rect from layout.ts:
  // (230 - 32 title reserve) / 45 row height = 4 rows fit.
  function participants(n: number) {
    return Array.from({ length: n }, (_, i) =>
      fakeParticipant({ id: `p-${i}`, twitch_username: `runner${i}` }),
    );
  }

  it("shows every row and no overflow line when the field fits under capacity", () => {
    const { container } = render(CastStandings, {
      props: { ...baseProps, participants: participants(2) },
    });
    expect(container.querySelectorAll(".rrow.more")).toHaveLength(0);
    expect(container.querySelectorAll(".rrow")).toHaveLength(2);
  });

  it("shows every row and no overflow line when the field exactly fills capacity", () => {
    const { container } = render(CastStandings, {
      props: { ...baseProps, participants: participants(4) },
    });
    expect(container.querySelectorAll(".rrow.more")).toHaveLength(0);
    expect(container.querySelectorAll(".rrow")).toHaveLength(4);
  });

  it("caps rows and reports the rest once the field exceeds capacity, never overflowing the panel", () => {
    const { container } = render(CastStandings, {
      props: { ...baseProps, participants: participants(13) },
    });
    // capacity 4, last slot given up to the overflow line: 3 data rows shown.
    const rows = container.querySelectorAll(".rrow");
    expect(rows).toHaveLength(4); // 3 data rows + 1 overflow row
    const more = container.querySelector(".rrow.more .more-text");
    expect(more?.textContent).toBe("+ 10 more");
  });

  it("lets a caster's lines override show fewer rows than the panel fits", () => {
    const { container } = render(CastStandings, {
      props: { ...baseProps, participants: participants(13), lines: 2 },
    });
    const rows = container.querySelectorAll(".rrow");
    expect(rows).toHaveLength(2); // 1 data row + 1 overflow row
    const more = container.querySelector(".rrow.more .more-text");
    expect(more?.textContent).toBe("+ 12 more");
  });

  it("never lets a caster's lines override exceed what the panel actually fits", () => {
    const { container } = render(CastStandings, {
      props: { ...baseProps, participants: participants(13), lines: 100 },
    });
    const rows = container.querySelectorAll(".rrow");
    expect(rows).toHaveLength(4); // same cap as no override at all
    const more = container.querySelector(".rrow.more .more-text");
    expect(more?.textContent).toBe("+ 10 more");
  });
});

describe("CastStandings: zone column", () => {
  it("shortens a resolved route label to its last leg, like RunnerCard", () => {
    const { container } = render(CastStandings, {
      props: {
        ...baseProps,
        zoneNames: new Map([
          ["n1", "Gravesite Plain - Fog Rift Catacombs - Death Knight"],
        ]),
        participants: [fakeParticipant({ current_zone: "n1" })],
      },
    });
    const cell = container.querySelector(".rrow .rzone");
    expect(cell?.textContent).toBe("Death Knight");
  });

  it("shows nothing when the seed hasn't resolved the zone yet", () => {
    const { container } = render(CastStandings, {
      props: {
        ...baseProps,
        zoneNames: new Map(),
        participants: [fakeParticipant({ current_zone: "n1" })],
      },
    });
    const cell = container.querySelector(".rrow .rzone");
    expect(cell?.textContent).toBe("");
  });
});

describe("CastStandings: before the start", () => {
  it("numbers no row while the field is only in join order", () => {
    const { container } = render(CastStandings, {
      props: {
        ...baseProps,
        raceStatus: "setup",
        participants: [
          fakeParticipant({ id: "p-1", status: "ready" }),
          fakeParticipant({ id: "p-2", status: "registered" }),
        ],
      },
    });
    const ranks = [...container.querySelectorAll(".rrow .rk")].map(
      (el) => el.textContent,
    );
    expect(ranks).toEqual(["", ""]);
    expect(container.querySelector(".rk.first")).toBeNull();
  });
});

// The race's own talk and slates list the field across their bottom band
// (1888 x 412): a small field shares the height, a big one flows into two
// columns of the metro's rows, never past the band.
describe("CastStandings: band", () => {
  const band = {
    ...baseProps,
    rect: { x: 16, y: 652, w: 1888, h: 412 },
    band: true,
  };
  function participants(n: number, over: Record<string, unknown> = {}) {
    return Array.from({ length: n }, (_, i) =>
      fakeParticipant({ id: `p-${i}`, twitch_username: `runner${i}`, ...over }),
    );
  }

  it("shares the band's height among a small field, in one column", () => {
    const { container } = render(CastStandings, {
      props: { ...band, participants: participants(4) },
    });
    const panel = container.querySelector(".rank") as HTMLElement;
    expect(panel.style.getPropertyValue("--rh")).toBe("76px");
    expect(panel.classList.contains("two")).toBe(false);
    expect(container.querySelectorAll(".rrow")).toHaveLength(4);
  });

  it("flows a big field into two columns, never past the band", () => {
    const { container } = render(CastStandings, {
      props: { ...band, participants: participants(20) },
    });
    const panel = container.querySelector(".rank") as HTMLElement;
    expect(panel.classList.contains("two")).toBe(true);
    expect(panel.style.getPropertyValue("--rh")).toBe("45px");
    expect(container.querySelectorAll(".rrow:not(.more)")).toHaveLength(15);
    expect(container.querySelector(".more-text")?.textContent).toBe("+ 5 more");
  });

  // Before the start every runner would read no death and the first layer.
  it("shows names alone before the start", () => {
    const { container } = render(CastStandings, {
      props: {
        ...band,
        raceStatus: "setup",
        participants: participants(3, { status: "ready", current_layer: 0 }),
      },
    });
    expect(container.querySelectorAll(".rrow .dth")).toHaveLength(0);
    expect(container.querySelectorAll(".rrow .layer")).toHaveLength(0);
    expect(container.querySelectorAll(".rrow .nm")).toHaveLength(3);
  });

  it("keeps the metro's rows whole before the start", () => {
    const { container } = render(CastStandings, {
      props: {
        ...baseProps,
        raceStatus: "setup",
        participants: participants(2, { status: "ready" }),
      },
    });
    expect(container.querySelectorAll(".rrow .dth")).toHaveLength(2);
    expect(container.querySelectorAll(".rrow .layer")).toHaveLength(2);
  });
});
