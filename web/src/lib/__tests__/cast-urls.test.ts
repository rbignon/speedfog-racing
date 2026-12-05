import { describe, it, expect } from "vitest";
import { buildCastUrl, buildTeamPovUrl } from "$lib/cast/urls";

const base = {
  raceId: "r1",
  slots: ["nicky_rr", "mm420_", "isumami", "funion_"],
  cams: 2,
  casters: ["fogcaster", "nightbell"] as [string, string],
  delayS: 8,
};

describe("buildCastUrl", () => {
  it("builds a scene URL with the seating, the casters and the delay", () => {
    expect(buildCastUrl("https://x.tv", "quad", base)).toBe(
      "https://x.tv/overlay/cast/race/r1/quad?p1=nicky_rr&p2=mm420_&p3=isumami&p4=funion_&c1=fogcaster&c2=nightbell&cams=2&delay=8",
    );
  });

  it("carries the focused slot on the focus scene only", () => {
    expect(
      buildCastUrl("https://x.tv", "focus", { ...base, focus: 3 }),
    ).toContain("focus=3");
    expect(
      buildCastUrl("https://x.tv", "quad", { ...base, focus: 3 }),
    ).not.toContain("focus=");
  });

  it("seats only the duel scene's two holes, dropping the slots it cannot show", () => {
    expect(buildCastUrl("https://x.tv", "duel", base)).toBe(
      "https://x.tv/overlay/cast/race/r1/duel?p1=nicky_rr&p2=mm420_&c1=fogcaster&c2=nightbell&cams=2&delay=8",
    );
  });

  it("carries no seating on the metro and browser scenes, which seat nobody", () => {
    for (const scene of ["metro", "browser"] as const) {
      expect(buildCastUrl("https://x.tv", scene, base)).toBe(
        `https://x.tv/overlay/cast/race/r1/${scene}?c1=fogcaster&c2=nightbell&cams=2&delay=8`,
      );
    }
  });

  it("leaves out what is already the default, so the URL stays readable", () => {
    const url = buildCastUrl("https://x.tv", "quad", {
      ...base,
      cams: 2,
      delayS: 0,
    });
    expect(url).not.toContain("delay=");
    expect(url).toContain("cams=2");
  });

  it("skips a hole nobody named, leaving it to the scene's own join order", () => {
    const url = buildCastUrl("https://x.tv", "quad", {
      ...base,
      slots: ["nicky_rr", null, "isumami", null],
    });
    expect(url).toContain("p1=nicky_rr");
    expect(url).not.toContain("p2=");
    expect(url).toContain("p3=isumami");
    expect(url).not.toContain("p4=");
  });

  it("carries the event slug as a query param on a race scene when one is chosen", () => {
    const url = buildCastUrl("https://x.tv", "quad", {
      ...base,
      event: "season-one",
    });
    expect(url).toContain("event=season-one");
  });

  it("shows no co-brand on a race scene when no event is chosen", () => {
    const url = buildCastUrl("https://x.tv", "quad", base);
    expect(url).not.toContain("event=");
  });

  it("orders p1..p4, focus, c1/c2, event, cams, delay", () => {
    const url = buildCastUrl("https://x.tv", "focus", {
      ...base,
      focus: 2,
      event: "season-one",
    });
    expect(url).toBe(
      "https://x.tv/overlay/cast/race/r1/focus?p1=nicky_rr&p2=mm420_&p3=isumami&p4=funion_&focus=2&c1=fogcaster&c2=nightbell&event=season-one&cams=2&delay=8",
    );
  });

  it("names the casters on the talk scene, which has no race", () => {
    expect(
      buildCastUrl("https://x.tv", "talk", {
        ...base,
        eventSlug: "season-one",
        stageKey: "semi_b",
      }),
    ).toBe(
      "https://x.tv/overlay/cast/event/season-one/semi_b/talk?c1=fogcaster&c2=nightbell&cams=2",
    );
  });

  it("carries no seating, no event param and no delay on the talk scene", () => {
    const url = buildCastUrl("https://x.tv", "talk", {
      ...base,
      eventSlug: "season-one",
      stageKey: "semi_b",
      event: "season-one",
    });
    expect(url).not.toContain("p1=");
    expect(url).not.toContain("event=");
    expect(url).not.toContain("delay=");
  });

  // A slate shows no caster, no cam and no runner: whatever the panel
  // holds, its URL names the stage alone.
  it("names the stage alone on the intro, pause and end slates", () => {
    for (const scene of ["intro", "pause", "end"] as const) {
      expect(
        buildCastUrl("https://x.tv", scene, {
          ...base,
          raceId: "r1",
          event: "season-one",
          eventSlug: "season-one",
          stageKey: "semi_b",
        }),
      ).toBe(`https://x.tv/overlay/cast/event/season-one/semi_b/${scene}`);
    }
  });

  // Without an event stage, the evening scenes are the race's own: they list
  // its field live, so they carry the co-brand and the delay like the race
  // scenes, and talk its casters and cams.
  it("builds the race's own talk when no stage is named", () => {
    expect(
      buildCastUrl("https://x.tv", "talk", {
        ...base,
        event: "season-one",
        delayS: 5,
      }),
    ).toBe(
      "https://x.tv/overlay/cast/race/r1/talk?c1=fogcaster&c2=nightbell&event=season-one&cams=2&delay=5",
    );
  });

  it("builds the race's own slate from the co-brand and the delay alone", () => {
    expect(
      buildCastUrl("https://x.tv", "intro", {
        ...base,
        event: "season-one",
        delayS: 5,
      }),
    ).toBe("https://x.tv/overlay/cast/race/r1/intro?event=season-one&delay=5");
    expect(buildCastUrl("https://x.tv", "end", { raceId: "r1", cams: 2 })).toBe(
      "https://x.tv/overlay/cast/race/r1/end",
    );
  });

  it("keeps the race version while the co-brand's stage is not picked", () => {
    expect(
      buildCastUrl("https://x.tv", "pause", {
        raceId: "r1",
        cams: 2,
        event: "season-one",
        eventSlug: "season-one",
        stageKey: "",
      }),
    ).toBe("https://x.tv/overlay/cast/race/r1/pause?event=season-one");
  });

  it("escapes a username that needs it", () => {
    const url = buildCastUrl("https://x.tv", "quad", {
      ...base,
      slots: ["a b", "mm420_", "isumami", "funion_"],
    });
    expect(url).toContain("p1=a%20b");
  });

  it("stage-keyed race scenes name the stage, not the race", () => {
    const url = buildCastUrl("https://x.tv", "quad", {
      ...base,
      stageKeyed: true,
      eventSlug: "season-one",
      stageKey: "group_g",
    });
    expect(url).toContain("/overlay/cast/event/season-one/group_g/quad?");
    expect(url).not.toContain("r1");
  });

  it("stage-keyed scenes keep the race scenes' query", () => {
    const opts = { ...base, event: "season-one" };
    const query = (u: string) => u.slice(u.indexOf("?"));
    expect(
      query(
        buildCastUrl("https://x.tv", "quad", {
          ...opts,
          stageKeyed: true,
          eventSlug: "season-one",
          stageKey: "group_g",
        }),
      ),
    ).toBe(query(buildCastUrl("https://x.tv", "quad", opts)));
  });

  it("an empty seat is written as p<n>=-", () => {
    const url = buildCastUrl("https://x.tv", "quad", {
      cams: 2,
      raceId: "r1",
      slots: ["a", "-", null, null],
    });
    expect(url).toContain("p2=-");
    expect(url).not.toContain("p3");
  });
});

describe("relay URLs", () => {
  it("carries every seat on the teams scene", () => {
    const url = new URL(buildCastUrl("https://x.tv", "teams", base));
    expect(url.pathname).toBe("/overlay/cast/race/r1/teams");
    expect([1, 2, 3, 4].map((n) => url.searchParams.get(`p${n}`))).toEqual(
      base.slots,
    );
  });

  it("builds a team POV URL with its seat, every seat and the delay", () => {
    const url = new URL(
      buildTeamPovUrl("https://x.tv", {
        raceId: "r1",
        seat: 3,
        slots: ["team-a", "-", null, "team-d"],
        delayS: 5,
      }),
    );
    expect(url.pathname).toBe("/overlay/cast/race/r1/pov");
    expect(url.searchParams.get("seat")).toBe("3");
    expect(url.searchParams.get("p1")).toBe("team-a");
    expect(url.searchParams.get("p2")).toBe("-");
    expect(url.searchParams.has("p3")).toBe(false);
    expect(url.searchParams.get("p4")).toBe("team-d");
    expect(url.searchParams.get("delay")).toBe("5");
  });

  it("leaves a zero delay off the team POV URL", () => {
    const url = new URL(
      buildTeamPovUrl("https://x.tv", {
        raceId: "r1",
        seat: 1,
        slots: [],
        delayS: 0,
      }),
    );
    expect(url.searchParams.has("delay")).toBe(false);
  });
});
