import { beforeEach, describe, expect, it, vi } from "vitest";
import { render, fireEvent } from "@testing-library/svelte";
import DisqualifyModal from "$lib/components/DisqualifyModal.svelte";
import { disqualifyParticipant, type RaceDetail } from "$lib/api";

vi.mock("$lib/api", async () => {
  const actual = await vi.importActual<typeof import("$lib/api")>("$lib/api");
  return {
    ...actual,
    disqualifyParticipant: vi.fn(),
    cancelDisqualification: vi.fn(),
  };
});

function participant(id: string, name: string, status: string) {
  return {
    id,
    status,
    disqualification_reason: status === "disqualified" ? "cheating" : null,
    user: { twitch_username: name, twitch_display_name: name },
  };
}

function race(relayTeamSize: number | null, statuses: string[]): RaceDetail {
  return {
    id: "race-1",
    relay_team_size: relayTeamSize,
    participants: statuses.map((s, i) => participant(`p${i}`, `runner${i}`, s)),
  } as unknown as RaceDetail;
}

function mount(r: RaceDetail, raceStatus: string) {
  return render(DisqualifyModal, {
    props: {
      race: r,
      raceStatus,
      preselectedId: "p0",
      suggestedReason: "flags",
      onDone: () => {},
      onClose: () => {},
    },
  });
}

function button(container: HTMLElement, label: string) {
  return [...container.querySelectorAll("button")].find(
    (b) => b.textContent?.trim() === label,
  );
}

beforeEach(() => {
  vi.mocked(disqualifyParticipant).mockReset();
  vi.mocked(disqualifyParticipant).mockResolvedValue({} as RaceDetail);
});

describe("DisqualifyModal: scope", () => {
  it("sends the team scope by default on a relay race", async () => {
    const { container } = mount(race(3, ["playing", "playing"]), "running");
    await fireEvent.click(button(container, "Disqualify")!);
    expect(disqualifyParticipant).toHaveBeenCalledWith(
      "race-1",
      "p0",
      "flags",
      "team",
    );
  });

  it("sends the runner scope when chosen", async () => {
    const { container, getByLabelText } = mount(
      race(3, ["playing", "playing"]),
      "running",
    );
    await fireEvent.click(
      getByLabelText(/This runner only: the team plays on/),
    );
    await fireEvent.click(button(container, "Disqualify")!);
    expect(disqualifyParticipant).toHaveBeenCalledWith(
      "race-1",
      "p0",
      "flags",
      "runner",
    );
  });

  it("sends no scope on a solo race", async () => {
    const { container } = mount(race(null, ["playing", "playing"]), "running");
    expect(container.querySelector('input[type="radio"]')).toBeNull();
    await fireEvent.click(button(container, "Disqualify")!);
    const call = vi.mocked(disqualifyParticipant).mock.calls[0];
    expect(call.slice(0, 3)).toEqual(["race-1", "p0", "flags"]);
    expect(call[3]).toBeUndefined();
  });
});

describe("DisqualifyModal: message", () => {
  it("says a relay disqualification is cancelled after a reset", () => {
    const { container } = mount(race(3, ["playing", "playing"]), "running");
    expect(container.textContent).toContain(
      "On a relay race it can only be cancelled after a reset sends the race back to setup.",
    );
    expect(container.textContent).not.toContain("You can cancel it later.");
  });

  it("keeps the cancel-later promise on a solo race", () => {
    const { container } = mount(race(null, ["playing", "playing"]), "running");
    expect(container.textContent).toContain("You can cancel it later.");
    expect(container.textContent).not.toContain("On a relay race");
  });
});

describe("DisqualifyModal: cancel buttons", () => {
  it("hides the cancel buttons of a running relay race", () => {
    const { container } = mount(
      race(3, ["playing", "disqualified"]),
      "running",
    );
    expect(button(container, "Cancel disqualification")).toBeUndefined();
    expect(container.textContent).toContain("runner1");
  });

  it("keeps the cancel buttons of a running solo race", () => {
    const { container } = mount(
      race(null, ["playing", "disqualified"]),
      "running",
    );
    expect(button(container, "Cancel disqualification")).toBeDefined();
  });

  it("lists the cancels only in setup", () => {
    const { container } = mount(
      race(3, ["registered", "disqualified"]),
      "setup",
    );
    expect(container.textContent).toContain("Disqualified runners");
    expect(button(container, "Cancel disqualification")).toBeDefined();
    expect(button(container, "Close")).toBeDefined();
    expect(container.querySelector("select")).toBeNull();
    expect(container.querySelector("textarea")).toBeNull();
    expect(button(container, "Disqualify")).toBeUndefined();
  });
});

describe("DisqualifyModal: a runner disqualified alone", () => {
  function relayRace(teamStatus: string): RaceDetail {
    return {
      id: "race-1",
      relay_team_size: 3,
      relay_teams: [{ id: "t1", status: teamStatus }],
      participants: [
        { ...participant("p0", "runner0", "playing"), relay_team_id: "t1" },
        {
          ...participant("p1", "runner1", "disqualified"),
          relay_team_id: "t1",
        },
      ],
    } as unknown as RaceDetail;
  }

  function runnerOptions(container: HTMLElement): string[] {
    return [...container.querySelectorAll("select option")]
      .map((o) => (o as HTMLOptionElement).value)
      .filter(Boolean);
  }

  it("is offered for the team kind while their team plays", async () => {
    const { container, getByLabelText } = mount(
      relayRace("playing"),
      "running",
    );
    expect(runnerOptions(container)).toEqual(["p0", "p1"]);
    await fireEvent.click(
      getByLabelText(/This runner only: the team plays on/),
    );
    expect(runnerOptions(container)).toEqual(["p0"]);
  });

  it("is left out once their team is disqualified", () => {
    const { container } = mount(relayRace("disqualified"), "running");
    expect(runnerOptions(container)).toEqual(["p0"]);
  });

  it("takes their team out with the team kind", async () => {
    const { container } = render(DisqualifyModal, {
      props: {
        race: relayRace("playing"),
        raceStatus: "running",
        preselectedId: "p1",
        suggestedReason: "team gained",
        onDone: () => {},
        onClose: () => {},
      },
    });
    await fireEvent.click(button(container, "Disqualify")!);
    expect(disqualifyParticipant).toHaveBeenCalledWith(
      "race-1",
      "p1",
      "team gained",
      "team",
    );
  });
});
