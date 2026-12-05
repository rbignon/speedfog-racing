import { describe, expect, it } from "vitest";
import { render } from "@testing-library/svelte";
import CastTeamBlock from "$lib/components/cast/CastTeamBlock.svelte";
import type { RelayMember, WsParticipant } from "$lib/websocket";

function member(over: Partial<RelayMember> = {}): RelayMember {
  return {
    participant_id: "a",
    name: "Kiofto",
    zones: 0,
    status: "ready",
    online: true,
    ready: false,
    validated: false,
    ...over,
  };
}

function teamRow(over: Partial<WsParticipant> = {}): WsParticipant {
  return {
    id: "t1",
    twitch_username: "team-t1",
    twitch_display_name: "Alpha",
    status: "registered",
    current_zone: null,
    current_layer: 0,
    igt_ms: 0,
    death_count: 0,
    color_index: 0,
    mod_connected: true,
    zone_history: null,
    relay_holder: null,
    relay_holder_id: null,
    relay_cap: 11,
    relay_members: [
      member({ participant_id: "a", name: "Kiofto" }),
      member({ participant_id: "b", name: "Ugo" }),
    ],
    ...over,
  };
}

function renderBlock(row: WsParticipant, raceStatus: string, rank = 1) {
  return render(CastTeamBlock, {
    props: {
      rect: { x: 16, y: 652, w: 618, h: 412 },
      row,
      rank: raceStatus === "setup" ? null : rank,
      color: "#45AEE0",
      raceStatus,
      totalLayers: 30,
    },
  });
}

const texts = (container: HTMLElement, selector: string) =>
  [...container.querySelectorAll(selector)].map((el) => el.textContent?.trim());

describe("CastTeamBlock", () => {
  // A runner's status stays "ready" once their mod has reported it, even
  // after the game is closed: the Teams scene's rule also needs the mod
  // connected.
  it("reads who is ready by the Teams rule before the start, and shows no rank nor time", () => {
    const { container } = renderBlock(
      teamRow({
        relay_members: [
          member({ participant_id: "a", name: "Kiofto", online: true }),
          member({ participant_id: "b", name: "Ugo", online: false }),
        ],
      }),
      "setup",
    );
    expect(
      [...container.querySelectorAll(".member")].map((el) =>
        el.classList.contains("ready"),
      ),
    ).toEqual([true, false]);
    expect(container.querySelector(".rk")).toBeNull();
    expect(texts(container, ".time")).toEqual([""]);
    expect(container.querySelector(".quota")).toBeNull();
  });

  it("marks the holder and each member's quota once running", () => {
    const { container } = renderBlock(
      teamRow({
        status: "playing",
        current_layer: 17,
        gap_ms: 80_000,
        relay_holder_id: "b",
        relay_members: [
          member({
            participant_id: "a",
            name: "Kiofto",
            status: "playing",
            zones: 4,
          }),
          member({
            participant_id: "b",
            name: "Ugo",
            status: "playing",
            zones: 1,
          }),
        ],
      }),
      "running",
      2,
    );
    expect(texts(container, ".member.hold .name")).toEqual(["Ugo"]);
    expect(texts(container, ".quota")).toEqual(["4/11", "1/11"]);
    expect(texts(container, ".rk")).toEqual(["2"]);
    expect(texts(container, ".time")).toEqual(["+1:20"]);
  });

  it("shows the team's finish time once it has finished, DNF once out", () => {
    const finished = renderBlock(
      teamRow({ status: "finished", igt_ms: 2_749_000 }),
      "running",
    );
    expect(texts(finished.container, ".time")).toEqual(["45:49"]);
    finished.unmount();
    const out = renderBlock(teamRow({ status: "abandoned" }), "running");
    expect(texts(out.container, ".time")).toEqual(["DNF"]);
  });

  // A few members fill the block rather than leave its bottom half empty;
  // six still fit under the header.
  it("grows its member lines to fill the block, up to 76 px", () => {
    const two = renderBlock(teamRow(), "running");
    const block = two.container.querySelector(".block") as HTMLElement;
    expect(block.style.getPropertyValue("--lh")).toBe("76px");
    two.unmount();
    const six = renderBlock(
      teamRow({
        relay_members: ["a", "b", "c", "d", "e", "f"].map((id) =>
          member({ participant_id: id, name: id }),
        ),
      }),
      "running",
    );
    const block6 = six.container.querySelector(".block") as HTMLElement;
    expect(block6.style.getPropertyValue("--lh")).toBe("54px");
  });
});
