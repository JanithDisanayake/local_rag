import { afterEach, describe, expect, it, vi } from "vitest";
import { api, readEvents } from "./api";

function answer(body: BodyInit, init: ResponseInit = {}) {
  const fetch = vi.fn(async () => new Response(body, init));
  vi.stubGlobal("fetch", fetch);
  return fetch as unknown as ReturnType<typeof vi.fn<typeof globalThis.fetch>>;
}

function stream(chunks: (string | Uint8Array)[], onCancel?: () => void) {
  const encoder = new TextEncoder();
  let next = 0;
  return new ReadableStream<Uint8Array>({
    pull(controller) {
      const chunk = chunks[next++];
      if (chunk === undefined) controller.close();
      else controller.enqueue(typeof chunk === "string" ? encoder.encode(chunk) : chunk);
    },
    cancel: onCancel,
  });
}

const sse = { headers: { "content-type": "text/event-stream; charset=utf-8" } };

afterEach(() => vi.unstubAllGlobals());

it("uses the sample data in fake mode", async () => {
  vi.stubEnv("MODE", "fake");
  vi.resetModules();
  const fake = await import("./api");
  vi.unstubAllEnvs();
  expect((await fake.api.status()).folder.name).toBe("Reports");
});

describe("requests", () => {
  it("keeps the slashes in a document's path and escapes the rest", async () => {
    const fetch = answer("{}");
    await api.openDocument("notes/a b#1?.md");
    expect(fetch.mock.calls[0]?.[0]).toBe("/api/documents/notes/a%20b%231%3F.md/open");
  });

  it("accepts the paths a Windows server sends", async () => {
    const fetch = answer("{}");
    await api.removeDocument("notes\\plan.md");
    expect(fetch.mock.calls[0]?.[0]).toBe("/api/documents/notes/plan.md");
  });

  it("uploads as a form, so the browser sets the content type", async () => {
    const fetch = answer("{}");
    await api.addDocuments([new File(["x"], "a.md")]);
    const init = fetch.mock.calls[0]?.[1];
    expect(init?.body).toBeInstanceOf(FormData);
    expect(init?.headers).not.toHaveProperty("Content-Type");
  });
});

describe("errors", () => {
  it("keeps the server's kind and message", async () => {
    answer(JSON.stringify({ kind: "not_found", name: "NotFound", message: "No such conversation." }), { status: 404 });
    await expect(api.conversation("x")).rejects.toMatchObject({ kind: "not_found", message: "No such conversation." });
  });

  it("says when the page was opened without the token", async () => {
    answer(JSON.stringify({ detail: "Missing or wrong token." }), { status: 401 });
    await expect(api.status()).rejects.toMatchObject({ kind: "unauthorized" });
  });

  it("copes with an answer that isn't JSON", async () => {
    answer("Internal Server Error", { status: 500 });
    await expect(api.status()).rejects.toMatchObject({ kind: "error", message: "The server answered 500." });
  });

  it("says when the server isn't there", async () => {
    vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new TypeError("Failed to fetch")));
    await expect(api.status()).rejects.toMatchObject({ kind: "unreachable" });
  });
});

describe("ask", () => {
  const saved = { role: "assistant", content: "Hi there", sources: ["a.md"] };

  it("reports sources and tokens as they stream, then the saved answer", async () => {
    answer(
      stream([
        'event: sources\ndata: ["a.md"]\n\nevent: tok',
        'en\ndata: "Hi "\n\nevent: token\ndata: "there"\n\n',
        `event: done\ndata: ${JSON.stringify(saved)}\n\n`,
      ]),
      sse,
    );
    const onSources = vi.fn();
    const tokens: string[] = [];
    await expect(api.ask("t", "Hello?", { onSources, onToken: (text) => tokens.push(text) })).resolves.toEqual(saved);
    expect(onSources).toHaveBeenCalledWith(["a.md"]);
    expect(tokens).toEqual(["Hi ", "there"]);
  });

  it("works with a server that sends the whole answer at once", async () => {
    answer(JSON.stringify(saved), { headers: { "content-type": "application/json" } });
    const onToken = vi.fn();
    await expect(api.ask("t", "Hello?", { onToken })).resolves.toEqual(saved);
    expect(onToken).toHaveBeenCalledExactlyOnceWith("Hi there");
  });

  it("fails when the stream reports an error or ends early", async () => {
    answer(stream(['event: error\ndata: {"kind":"rejected_key","message":"Bad key"}\n\n']), sse);
    await expect(api.ask("t", "Hello?")).rejects.toMatchObject({ kind: "rejected_key", message: "Bad key" });
    answer(stream(['event: token\ndata: "Hi"\n\n']), sse);
    await expect(api.ask("t", "Hello?")).rejects.toMatchObject({ kind: "unreachable" });
  });
});

describe("readEvents", () => {
  it("puts characters split between chunks back together", async () => {
    const bytes = new TextEncoder().encode('data: "é"\r\n\r\n');
    const events = [];
    for await (const event of readEvents(stream([bytes.slice(0, 8), bytes.slice(8)]))) events.push(event);
    expect(events).toEqual([{ event: "message", data: "é" }]);
  });

  it("cancels the response when the reader leaves early", async () => {
    const onCancel = vi.fn();
    for await (const event of readEvents(stream(["data: 1\n\n", "data: 2\n\n", "data: 3\n\n"], onCancel))) {
      expect(event.data).toBe(1);
      break;
    }
    expect(onCancel).toHaveBeenCalled();
  });
});
