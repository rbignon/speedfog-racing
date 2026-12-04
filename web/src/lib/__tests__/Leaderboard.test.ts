import { fireEvent, render, screen, within } from "@testing-library/svelte";
import { describe, expect, it, vi } from "vitest";
import Leaderboard from "$lib/components/Leaderboard.svelte";

function fakeParticipant(over: Record<string, unknown> = {}) {
  return {
    id: "p-1",
    twitch_username: "alice",
    twitch_display_name: "Alice",
    twitch_avatar_url: null,
    status: "finished",
    current_zone: null,
    current_layer: 0,
    igt_ms: 1500,
    death_count: 0,
    color_index: 0,
    mod_connected: false,
    zone_history: [],
    daily_points: 50,
    ...over,
  };
}

describe("Leaderboard: +XX indicator (finished mode)", () => {
  it("renders +XX in the top-right slot when daily_points is set", () => {
    const { container } = render(Leaderboard, {
      props: {
        participants: [fakeParticipant({ daily_points: 33 })],
        mode: "finished",
        showRunDetails: true,
      },
    });
    const indicator = container.querySelector(".points-earned");
    expect(indicator?.textContent ?? "").toMatch(/\+33/);
  });

  it("does not render +XX when daily_points is null", () => {
    const { container } = render(Leaderboard, {
      props: {
        participants: [fakeParticipant({ daily_points: null })],
        mode: "finished",
        showRunDetails: true,
      },
    });
    const indicator = container.querySelector(".points-earned");
    expect(indicator).toBeNull();
  });

  it("renders +XX for a qualified abandoner and moves the layer to the Abandoned line", () => {
    const { container } = render(Leaderboard, {
      props: {
        participants: [
          fakeParticipant({
            status: "abandoned",
            current_layer: 11,
            daily_points: 7,
          }),
        ],
        mode: "finished",
        totalLayers: 12,
        showRunDetails: true,
      },
    });
    // Points take the top-right slot, even for abandoners.
    expect(
      container.querySelector(".points-earned")?.textContent ?? "",
    ).toMatch(/\+7/);
    // The layer fraction is no longer in the top-right slot...
    expect(container.querySelector(".layer-fraction")).toBeNull();
    // ...it sits on the Abandoned line instead.
    expect(
      container.querySelector(".abandoned-label")?.textContent ?? "",
    ).toMatch(/DNF.*12\/12/s);
  });

  it("keeps the ✓ behavior in running mode", () => {
    const { container } = render(Leaderboard, {
      props: {
        participants: [fakeParticipant({ daily_points: null })],
        mode: "running",
        showRunDetails: true,
      },
    });
    const check = container.querySelector(".finish-icon");
    expect(check?.textContent ?? "").toContain("✓");
  });
});

describe("Leaderboard: +XX indicator (open qualifier, running mode)", () => {
  it("shows a settled run's points in place of the ✓, marked provisional", () => {
    const { container } = render(Leaderboard, {
      props: {
        participants: [fakeParticipant({ daily_points: 67 })],
        mode: "running",
        provisionalPoints: true,
        showRunDetails: true,
      },
    });
    const indicator = container.querySelector(".points-earned");
    expect(indicator?.textContent ?? "").toMatch(/\+67/);
    expect(indicator?.classList.contains("provisional")).toBe(true);
    expect(container.querySelector(".finish-icon")).toBeNull();
  });
});

describe("Leaderboard: clear-selection pill", () => {
  it("renders the pill with the selected count when there is a selection", () => {
    const { container } = render(Leaderboard, {
      props: {
        participants: [fakeParticipant()],
        mode: "running",
        showRunDetails: true,
        selectedIds: new Set(["p-1"]),
        onClearSelection: () => {},
      },
    });
    const pill = container.querySelector(".clear-pill");
    expect(pill).not.toBeNull();
    expect(pill?.querySelector(".count")?.textContent).toBe("1");
  });

  it("does not render the pill when selection is empty", () => {
    const { container } = render(Leaderboard, {
      props: {
        participants: [fakeParticipant()],
        mode: "running",
        showRunDetails: true,
        selectedIds: new Set<string>(),
        onClearSelection: () => {},
      },
    });
    expect(container.querySelector(".clear-pill")).toBeNull();
  });
});

describe("Leaderboard: select-box checkbox", () => {
  it("hides the checkboxes until at least one player is selected", () => {
    const empty = render(Leaderboard, {
      props: {
        participants: [fakeParticipant()],
        mode: "running",
        showRunDetails: true,
        selectedIds: new Set<string>(),
        onToggle: () => {},
      },
    });
    expect(empty.container.querySelector(".select-box")).toBeNull();

    // Once something is selected, every row exposes its checkbox.
    const withSelection = render(Leaderboard, {
      props: {
        participants: [fakeParticipant(), fakeParticipant({ id: "p-2" })],
        mode: "running",
        showRunDetails: true,
        selectedIds: new Set(["p-1"]),
        onToggle: () => {},
      },
    });
    expect(
      withSelection.container.querySelectorAll(".select-box"),
    ).toHaveLength(2);
  });

  it("toggles a row additively (ctrl-style) without firing the row's single-select", async () => {
    const onToggle = vi.fn();
    const { container } = render(Leaderboard, {
      props: {
        participants: [fakeParticipant(), fakeParticipant({ id: "p-2" })],
        mode: "running",
        showRunDetails: true,
        // p-1 already selected, so the checkboxes are visible.
        selectedIds: new Set(["p-1"]),
        onToggle,
      },
    });
    // Click the unselected row's box to add it to the comparison.
    const box = container.querySelector(".select-box:not(.checked)");
    expect(box).not.toBeNull();
    await fireEvent.click(box!);
    // stopPropagation keeps the row's onclick from also firing, so the
    // callback is invoked exactly once, with the additive (ctrlKey) flag.
    expect(onToggle).toHaveBeenCalledTimes(1);
    expect(onToggle).toHaveBeenCalledWith("p-2", true);
  });

  it("single-selects via a row-body click (ctrlKey false), distinct from the checkbox", async () => {
    const onToggle = vi.fn();
    const { container } = render(Leaderboard, {
      props: {
        participants: [fakeParticipant()],
        mode: "running",
        showRunDetails: true,
        selectedIds: new Set<string>(),
        onToggle,
      },
    });
    await fireEvent.click(container.querySelector(".participant")!);
    // Row body is the single-select path: no additive flag.
    expect(onToggle).toHaveBeenCalledWith("p-1", false);
  });

  it("marks the box checked for selected participants", () => {
    const { container } = render(Leaderboard, {
      props: {
        participants: [fakeParticipant()],
        mode: "running",
        showRunDetails: true,
        selectedIds: new Set(["p-1"]),
        onToggle: () => {},
      },
    });
    expect(container.querySelector(".select-box.checked")).not.toBeNull();
  });
});

describe("Leaderboard: gap visibility in selection mode", () => {
  it("shows the gap normally but hides it once a selection is active", () => {
    // Selection mode narrows the row (select-boxes appear), so the gap is
    // dropped to keep the row readable.
    const noSelection = render(Leaderboard, {
      props: {
        participants: [fakeParticipant({ gap_ms: 49_000 })],
        mode: "running",
        showRunDetails: true,
        selectedIds: new Set<string>(),
        onToggle: () => {},
      },
    });
    expect(noSelection.container.querySelector(".gap")).not.toBeNull();

    const withSelection = render(Leaderboard, {
      props: {
        participants: [fakeParticipant({ gap_ms: 49_000 })],
        mode: "running",
        showRunDetails: true,
        selectedIds: new Set(["p-1"]),
        onToggle: () => {},
      },
    });
    expect(withSelection.container.querySelector(".gap")).toBeNull();
  });
});

describe("Leaderboard: relay team rows", () => {
  const members = [
    {
      participant_id: "m1",
      name: "Kiofto",
      zones: 3,
      status: "playing",
      online: true,
      ready: false,
      validated: false,
    },
    {
      participant_id: "m2",
      name: "wospince",
      zones: 5,
      status: "playing",
      online: true,
      ready: false,
      validated: false,
    },
  ];
  const teamRow = (over: Record<string, unknown> = {}) =>
    fakeParticipant({
      id: "t1",
      twitch_username: "red_team",
      twitch_display_name: "Red Team",
      status: "playing",
      mod_connected: true,
      daily_points: null,
      relay_holder: "Kiofto",
      relay_holder_id: "m1",
      relay_cap: 5,
      relay_members: members,
      ...over,
    });
  const props = (over: Record<string, unknown> = {}) => ({
    participants: [teamRow()],
    mode: "running" as const,
    showRunDetails: true,
    ...over,
  });

  it("a team name is not a profile link", () => {
    const { container } = render(Leaderboard, { props: props() });
    expect(container.querySelector('a[href^="/user/"]')).toBeNull();
  });

  it("shows a team's members until the chevron or the name folds them", async () => {
    const onToggle = vi.fn();
    render(Leaderboard, { props: props({ onToggle }) });
    expect(screen.getByText("3/5")).toBeTruthy();
    expect(screen.getByText("5/5")).toBeTruthy();
    expect(
      screen.getByRole("img", { name: "Waiting for the baton" }),
    ).toBeTruthy();
    await fireEvent.click(
      screen.getByRole("button", { name: /Red Team/, expanded: true }),
    );
    expect(onToggle).not.toHaveBeenCalled();
    expect(screen.queryByText("3/5")).toBeNull();
    await fireEvent.click(
      screen.getByRole("button", { name: /Red Team/, expanded: false }),
    );
    expect(screen.getByText("3/5")).toBeTruthy();
  });

  it("a click elsewhere on the team row still selects it", async () => {
    const onToggle = vi.fn();
    const { container } = render(Leaderboard, { props: props({ onToggle }) });
    await fireEvent.click(container.querySelector(".stats")!);
    expect(onToggle).toHaveBeenCalledWith("t1", false);
  });

  it("a folded team stays folded when its row object is replaced", async () => {
    const { rerender } = render(Leaderboard, { props: props() });
    await fireEvent.click(
      screen.getByRole("button", { name: /Red Team/, expanded: true }),
    );
    await rerender(props({ participants: [teamRow({ igt_ms: 9000 })] }));
    expect(screen.queryByText("3/5")).toBeNull();
  });

  it("a folded team stays folded when the order changes", async () => {
    const other = teamRow({ id: "t2", twitch_display_name: "Blue Team" });
    const { rerender } = render(Leaderboard, {
      props: props({ participants: [teamRow(), other] }),
    });
    await fireEvent.click(
      screen.getByRole("button", { name: /Red Team/, expanded: true }),
    );
    await rerender(props({ participants: [other, teamRow()] }));
    // The fold follows Red, not its old place; Blue stays open.
    expect(
      screen.getByRole("button", { name: /Red Team/, expanded: false }),
    ).toBeTruthy();
    expect(
      screen.getByRole("button", { name: /Blue Team/, expanded: true }),
    ).toBeTruthy();
  });

  const zoneNames = new Map([["z1", "Leyndell, Royal Capital"]]);
  const fold = () =>
    fireEvent.click(
      screen.getByRole("button", { name: /Red Team/, expanded: true }),
    );

  it("writes the zone alone under an unfolded team, the holder again once folded", async () => {
    const { container } = render(Leaderboard, {
      props: props({
        participants: [teamRow({ current_zone: "z1" })],
        zoneNames,
      }),
    });
    const line = () => container.querySelector(".zone");
    expect(line()?.textContent).toBe("Leyndell, Royal Cap\u2026");
    expect(line()?.getAttribute("title")).toBe("Leyndell, Royal Capital");
    await fold();
    expect(line()?.textContent).toBe("Kiofto, Leyndell, Royal Cap\u2026");
  });

  it("run details hidden: no line under an unfolded team, the holder alone once folded", async () => {
    const { container } = render(Leaderboard, {
      props: props({
        showRunDetails: false,
        participants: [teamRow({ current_zone: "z1" })],
        zoneNames,
      }),
    });
    expect(container.querySelector(".zone")).toBeNull();
    await fold();
    expect(container.querySelector(".zone")?.textContent).toBe("Kiofto");
    expect(container.querySelector(".zone")?.getAttribute("title") ?? "").toBe(
      "",
    );
  });

  it("holder offline: the team dot turns red and no line says offline", () => {
    const { container } = render(Leaderboard, {
      props: props({
        participants: [teamRow({ current_zone: "z1", mod_connected: false })],
        zoneNames,
      }),
    });
    const dot = container.querySelector(".team-toggle .conn-dot")!;
    expect(dot.classList.contains("offline")).toBe(true);
    expect(dot.classList.contains("connected")).toBe(false);
    expect(container.textContent).not.toMatch(/offline/i);
    // The line no longer says it: the team's dot names it for screen readers.
    expect(
      screen.getByRole("button", { name: /Mod disconnected.*Red Team/ }),
    ).toBeTruthy();
  });

  it("baton free: an amber line and the team dot hidden in its place", () => {
    const { container } = render(Leaderboard, {
      props: props({
        participants: [
          teamRow({
            relay_holder: null,
            relay_holder_id: null,
            mod_connected: false,
          }),
        ],
      }),
    });
    const line = container.querySelector(".zone")!;
    expect(line.textContent).toBe("Baton free");
    expect(line.classList.contains("baton-free")).toBe(true);
    const dot = container.querySelector(".team-toggle .conn-dot")!;
    expect(dot.classList.contains("no-holder")).toBe(true);
    expect(dot.classList.contains("offline")).toBe(false);
  });

  it("a solo row's disconnected dot stays grey", () => {
    const { container } = render(Leaderboard, {
      props: {
        participants: [
          fakeParticipant({ status: "playing", daily_points: null }),
        ],
        mode: "running",
      },
    });
    expect(
      container.querySelector(".conn-dot")!.classList.contains("offline"),
    ).toBe(false);
  });

  const withMembers = (
    list: Record<string, unknown>[],
    over: Record<string, unknown> = {},
  ) =>
    teamRow({
      relay_members: list.map((m, i) => ({ ...members[i % 2], ...m })),
      ...over,
    });

  it("draws one state icon per member and tints the holder's row only", () => {
    const { container } = render(Leaderboard, { props: props() });
    expect(screen.getByRole("img", { name: "Holding the baton" })).toBeTruthy();
    expect(
      screen.getByRole("img", { name: "Waiting for the baton" }),
    ).toBeTruthy();
    const tinted = container.querySelectorAll(".team-member.holder");
    expect(tinted).toHaveLength(1);
    expect(tinted[0].textContent).toContain("Kiofto");
    expect(container.querySelector(".team-members")!.textContent).not.toMatch(
      /playing|waiting/,
    );
  });

  it("member dots: green online, red offline, kept hidden for out and finished", () => {
    const { container } = render(Leaderboard, {
      props: props({
        participants: [
          withMembers([
            {},
            { online: false },
            { participant_id: "m3", name: "Out", status: "disqualified" },
            { participant_id: "m4", name: "Done", status: "finished" },
          ]),
        ],
      }),
    });
    const dots = [...container.querySelectorAll(".team-member .member-dot")];
    expect(dots).toHaveLength(4);
    expect(dots[0].classList.contains("online")).toBe(true);
    expect(dots[0].getAttribute("title")).toBe("Mod connected");
    expect(dots[1].classList.contains("online")).toBe(false);
    expect(dots[1].getAttribute("title")).toBe("Mod disconnected");
    expect(dots[2].classList.contains("none")).toBe(true);
    expect(dots[3].classList.contains("none")).toBe(true);
    expect(screen.getByRole("img", { name: "Out: disqualified" })).toBeTruthy();
  });

  it("a disqualified team's other members read as out with the team", () => {
    render(Leaderboard, {
      props: props({
        participants: [
          withMembers([{ status: "disqualified" }, { status: "abandoned" }], {
            status: "disqualified",
          }),
        ],
      }),
    });
    expect(screen.getByRole("img", { name: "Out: disqualified" })).toBeTruthy();
    expect(
      screen.getByRole("img", { name: "Out: team disqualified" }),
    ).toBeTruthy();
  });

  it("screen readers hear a member's connection, not a hidden dot's", () => {
    const { container } = render(Leaderboard, {
      props: props({
        participants: [
          withMembers([
            {},
            { online: false },
            { participant_id: "m3", name: "Out", status: "abandoned" },
          ]),
        ],
      }),
    });
    const list = within(
      container.querySelector(".team-members") as HTMLElement,
    );
    expect(list.getAllByRole("img", { name: "Mod connected" })).toHaveLength(1);
    expect(list.getAllByRole("img", { name: "Mod disconnected" })).toHaveLength(
      1,
    );
  });

  it("no member dot once the race is finished", () => {
    const { container } = render(Leaderboard, {
      props: props({
        mode: "finished",
        participants: [
          withMembers([{ status: "finished" }, { status: "finished" }], {
            status: "finished",
          }),
        ],
      }),
    });
    expect(container.querySelector(".member-dot")).toBeNull();
    expect(screen.getAllByRole("img", { name: "Finished" })).toHaveLength(2);
  });

  it("baton free: every member waits and no row is tinted", () => {
    const { container } = render(Leaderboard, {
      props: props({
        participants: [teamRow({ relay_holder: null, relay_holder_id: null })],
      }),
    });
    expect(container.querySelector(".team-member.holder")).toBeNull();
    expect(
      screen.getAllByRole("img", { name: "Waiting for the baton" }),
    ).toHaveLength(2);
  });

  it("a member's profile link opens a new tab and does not select the row", async () => {
    const onToggle = vi.fn();
    const user = {
      id: "u1",
      twitch_username: "kiofto",
      twitch_display_name: "Kiofto",
      twitch_avatar_url: null,
    };
    const { container } = render(Leaderboard, {
      props: props({ onToggle, memberUsers: { m1: user } }),
    });
    const link = container.querySelector(
      '.team-members a[href="/user/kiofto"]',
    ) as HTMLAnchorElement;
    expect(link.target).toBe("_blank");
    await fireEvent.click(link);
    expect(onToggle).not.toHaveBeenCalled();
  });
});
