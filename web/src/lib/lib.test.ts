import { describe, expect, it } from "vitest";
import { parse, toPath } from "./router";
import { groupByDay, timeAgo } from "./time";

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

it("groupByDay goes by the calendar, not by 24 hours", () => {
  const now = new Date(2026, 11, 10, 9, 0);
  const at = (day: number, hour: number) => ({ updated: new Date(2026, 11, day, hour).toISOString() });
  const items = [at(10, 8), at(10, 0), at(9, 23), at(8, 12), at(3, 12), at(2, 12), { updated: null }];
  expect(groupByDay(items, now).map(({ label, items }) => [label, items.length])).toEqual([
    ["Today", 2],
    ["Yesterday", 1],
    ["Last 7 days", 2],
    ["Earlier", 2],
  ]);
});
