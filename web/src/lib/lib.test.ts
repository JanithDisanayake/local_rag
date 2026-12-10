import { describe, expect, it } from "vitest";
import { parse, toPath } from "./router";
import { timeAgo } from "./time";

describe("router", () => {
  it("reads back every address it writes", () => {
    for (const route of [
      { screen: "chat", conversation: null },
      { screen: "chat", conversation: "a/b 1" },
      { screen: "library" },
      { screen: "settings" },
    ] as const) {
      expect(parse(toPath(route))).toEqual(route);
    }
  });

  it("opens chat for an unknown address", () => {
    expect(parse("/")).toEqual({ screen: "chat", conversation: null });
    expect(parse("/nope/1")).toEqual({ screen: "chat", conversation: null });
  });
});

it("timeAgo", () => {
  const now = Date.parse("2026-12-10T12:00:00Z");
  expect(timeAgo("2026-12-10T11:59:50Z", now)).toBe("just now");
  expect(timeAgo("2026-12-10T11:58:00+00:00", now)).toBe("2 min. ago");
  expect(timeAgo("2026-12-09T11:00:00Z", now)).toBe("yesterday");
});
