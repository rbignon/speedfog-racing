import { describe, expect, it } from "vitest";
import { nextPovLogin, parseSeat } from "$lib/cast/pov";

const logins = new Map([["p1", "alice"]]);
const url = (qs: string) =>
  new URL(`https://speedfog.racing/overlay/cast/race/r1/pov${qs}`);

describe("nextPovLogin", () => {
  it("switches to the seat runner's login", () => {
    expect(nextPovLogin(null, "p1", logins)).toBe("alice");
  });

  it("keeps the current channel for a runner whose login is not known yet", () => {
    expect(nextPovLogin("alice", "p2", logins)).toBe("alice");
  });

  it("keeps the current channel when the seat names no runner", () => {
    expect(nextPovLogin("alice", null, logins)).toBe("alice");
    expect(nextPovLogin(null, null, logins)).toBeNull();
  });
});

describe("parseSeat", () => {
  it("reads a seat from 1 to 4", () => {
    expect(parseSeat(url("?seat=3"))).toBe(3);
  });

  it("refuses a seat out of range or missing", () => {
    for (const qs of ["?seat=0", "?seat=5", "?seat=x", "?seat=2.5", ""]) {
      expect(parseSeat(url(qs))).toBeNull();
    }
  });
});
