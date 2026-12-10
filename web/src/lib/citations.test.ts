import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { Markdown } from "@/components/markdown";
import { citedNumbers, withoutCitations } from "./citations";

const render = (children: string, passages = 3) => renderToStaticMarkup(createElement(Markdown, { passages, children }));
const chips = (html: string) => [...html.matchAll(/aria-label="Source (\d+)"/g)].map((match) => Number(match[1]));

describe("citations", () => {
  it("become buttons, alone, side by side or in a list", () => {
    expect(chips(render("Ahead [1]. **Both [2][3]** and\n\n- again [1, 3]"))).toEqual([1, 2, 3, 1, 3]);
  });

  it("stay text when no passage has the number, and in code", () => {
    const html = render("In [2026] and [0] and [4], `row[1]`\n\n```\nrow[2]\n```");
    expect(chips(html)).toEqual([]);
    expect(html).toContain("[2026] and [0] and [4]");
    expect(html).toContain("row[2]");
  });

  it("lists what is cited", () => {
    expect(citedNumbers("b [3] a [1, 3] `x[2]` [9]", 3)).toEqual([1, 3]);
  });

  it("are left out of a copy, but code is not touched", () => {
    expect(withoutCitations("Ahead [1][2]. See `a[1]` in [2026].", 2)).toBe("Ahead. See `a[1]` in [2026].");
  });
});

describe("answers are not trusted", () => {
  it("never load pictures or run HTML", () => {
    const html = render("![x](https://example.com/?q=secret) <img src=https://example.com/a> <script>alert(1)</script>");
    expect(html).not.toMatch(/<img|<script/);
    expect(html).not.toContain('src="');
  });

  it("drop links that would run code", () => {
    expect(render("[x](javascript:alert(1))")).not.toContain("javascript:");
  });
});
