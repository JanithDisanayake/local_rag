import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { expect, it } from "vitest";
import { Sources } from "./sources";

const passages = ["a.md", "b.md", "c.md"].map((source) => ({ source, chunk_index: 0, text: "" }));
const files = (content: string, writing = false) => {
  const reply = { role: "assistant" as const, content, passages };
  const html = renderToStaticMarkup(createElement(Sources, { reply, highlight: null, writing }));
  return [...html.matchAll(/title="Open (.*?)"/g)].map((match) => match[1]);
};

it("shows the cited passages", () => {
  expect(files("Yes [3], and [1].")).toEqual(["a.md", "c.md"]);
});

it("shows every passage when a finished answer cites none", () => {
  expect(files("Yes.", true)).toEqual([]);
  expect(files("Yes.")).toEqual(["a.md", "b.md", "c.md"]);
});
