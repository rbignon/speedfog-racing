import { describe, expect, it, vi } from "vitest";
import { render, fireEvent } from "@testing-library/svelte";
import CheatDetectionsPanel from "$lib/components/CheatDetectionsPanel.svelte";
import { relayRunnerRows } from "$lib/relay";

const detections = {
  p1: {
    no_death: {
      detected_at: "2026-10-30T00:00:00Z",
      igt_ms: 1000,
      node_id: null,
    },
  },
};
const participants = [
  {
    id: "p1",
    twitch_username: "runner",
    twitch_display_name: "Runner",
    status: "playing",
  },
] as never;

describe("CheatDetectionsPanel action", () => {
  it("is labelled Disqualify by default and passes the runner and reason", async () => {
    const onDisqualify = vi.fn();
    const { getByText } = render(CheatDetectionsPanel, {
      detections,
      participants,
      onDisqualify,
    });

    await fireEvent.click(getByText("Disqualify"));

    expect(onDisqualify).toHaveBeenCalledWith(
      "p1",
      expect.stringContaining("Cheat tool"),
    );
  });

  it("takes the label of another action", () => {
    const { getByText, queryByText } = render(CheatDetectionsPanel, {
      detections,
      participants,
      onDisqualify: vi.fn(),
      actionLabel: "Invalidate",
    });

    expect(getByText("Invalidate")).toBeTruthy();
    expect(queryByText("Disqualify")).toBeNull();
  });
});

describe("CheatDetectionsPanel on a relay race", () => {
  // The live rows of a relay race are its teams: a detection names a runner.
  const teamRows = (status: string) =>
    [
      {
        id: "t1",
        twitch_username: "team-t1",
        twitch_display_name: "Red Team",
        status: "playing",
        relay_members: [{ participant_id: "p1", name: "Kiofto", status }],
      },
    ] as never;

  it("names the flagged runner of a team", () => {
    const { getByText, queryByText } = render(CheatDetectionsPanel, {
      detections,
      participants: relayRunnerRows(teamRows("playing")),
      onDisqualify: vi.fn(),
    });

    expect(getByText("Kiofto")).toBeTruthy();
    expect(queryByText("Unknown runner")).toBeNull();
  });

  it("offers no disqualification of a runner already disqualified", () => {
    const { queryByText } = render(CheatDetectionsPanel, {
      detections,
      participants: relayRunnerRows(teamRows("disqualified")),
      onDisqualify: vi.fn(),
    });

    expect(queryByText("Disqualify")).toBeNull();
  });
});
