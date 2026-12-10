import type { Link, PhrasingContent, Root, RootContent } from "mdast";

/* Answers cite passages as [1], [2][3] or [1, 2]. A number that no passage has
   is left as text: it is something else, or the model made it up. */
const MARK = /\[(\d+(?:\s*,\s*\d+)*)\]/g;
const CODE_OR_MARK = /(```[\s\S]*?(?:```|$)|`[^`\n]*`)|[ \t]*\[(\d+(?:\s*,\s*\d+)*)\]/g;

function numbers(list: string, count: number): number[] | null {
  const found = list.split(",").map(Number);
  return found.every((number) => number >= 1 && number <= count) ? found : null;
}

/** The numbers an answer cites, lowest first. */
export function citedNumbers(content: string, count: number): number[] {
  const cited = new Set<number>();
  for (const [, code, list] of content.matchAll(CODE_OR_MARK)) {
    if (!code) numbers(list ?? "", count)?.forEach((number) => cited.add(number));
  }
  return [...cited].sort((a, b) => a - b);
}

/** The answer to paste elsewhere, where the numbers would mean nothing. */
export function withoutCitations(content: string, count: number): string {
  return content.replace(CODE_OR_MARK, (all: string, code?: string, list?: string) =>
    !code && numbers(list ?? "", count) ? "" : all,
  );
}

const PREFIX = "#passage-";

/** The passage a link made by `remarkCitations` points to. */
export function citationNumber(href: string | undefined): number | null {
  return href?.startsWith(PREFIX) ? Number(href.slice(PREFIX.length)) : null;
}

/** A Markdown plugin that turns citations into links to `#passage-1`. */
export function remarkCitations({ count }: { count: number }) {
  function split(text: string): PhrasingContent[] {
    const parts: PhrasingContent[] = [];
    let end = 0;
    for (const match of text.matchAll(MARK)) {
      const found = numbers(match[1] ?? "", count);
      if (!found) continue;
      if (match.index > end) parts.push({ type: "text", value: text.slice(end, match.index) });
      parts.push(
        ...found.map((number): Link => ({
          type: "link",
          url: `${PREFIX}${number}`,
          children: [{ type: "text", value: String(number) }],
        })),
      );
      end = match.index + match[0].length;
    }
    if (end < text.length) parts.push({ type: "text", value: text.slice(end) });
    return parts;
  }

  function visit(node: Root | RootContent) {
    if (!("children" in node) || node.type === "link") return;
    node.children = node.children.flatMap((child): RootContent[] => {
      if (child.type === "text") return split(child.value);
      visit(child);
      return [child];
    }) as typeof node.children;
  }
  return (tree: Root) => visit(tree);
}
