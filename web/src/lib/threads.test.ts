import { beforeEach, expect, it, vi } from "vitest";
import { api, ApiError, type AskOptions, type Message, type Passage } from "@/api";
import { ask, forgetThread, getThread, loadThread, onSaved, stop, toTurns } from "./threads";

const user = (content: string): Message => ({ role: "user", content });
const reply = (content: string): Message => ({ role: "assistant", content });
const contents = () => getThread("t").messages?.map(({ content }) => content);

/** Answers when told to, like the server. */
function slowAsk() {
  let finish: (answer: Message) => void = () => {};
  let fail: (error: unknown) => void = () => {};
  let options: AskOptions = {};
  const spy = vi.spyOn(api, "ask").mockImplementation((_id, _question, given = {}) => {
    options = given;
    return new Promise((resolve, reject) => {
      finish = resolve;
      fail = reject;
    });
  });
  return { spy, finish: (a: Message) => finish(a), fail: (e: unknown) => fail(e), token: (t: string) => options.onToken?.(t), passages: (p: Passage[]) => options.onPassages?.(p) };
}

beforeEach(async () => {
  vi.restoreAllMocks();
  forgetThread("t");
  vi.spyOn(api, "conversation").mockResolvedValue({
    id: "t", title: "", name: null, updated: null, message_count: 2, messages: [user("q1"), reply("a1")],
  });
  await loadThread("t");
});

it("shows the answer as it arrives, then the saved one", async () => {
  const server = slowAsk();
  const saved = vi.fn();
  const unsubscribe = onSaved(saved);
  const asking = ask("t", "q2");
  const passages = [{ source: "a.md", chunk_index: 0, text: "a" }];
  expect(getThread("t").pending?.passages).toBeNull();
  server.passages(passages);
  server.token("a");
  server.token("2");
  expect(getThread("t").pending).toMatchObject({ question: "q2", text: "a2", passages });
  expect(contents()).toEqual(["q1", "a1"]);

  server.finish(reply("a2!"));
  await asking;
  unsubscribe();
  expect(getThread("t").pending).toBeNull();
  expect(contents()).toEqual(["q1", "a1", "q2", "a2!"]);
  expect(saved).toHaveBeenCalledOnce();
});

it("hides the old turn as soon as its question is edited", async () => {
  const server = slowAsk();
  const asking = ask("t", "q1, edited", true);
  expect(contents()).toEqual([]);
  server.finish(reply("new"));
  await asking;
  expect(contents()).toEqual(["q1, edited", "new"]);
});

it("takes one question at a time", async () => {
  const server = slowAsk();
  const asking = ask("t", "q2");
  await ask("t", "q3");
  expect(server.spy).toHaveBeenCalledOnce();
  server.finish(reply("a2"));
  await asking;
});

it("shows what the server saved after Stop, and ignores the late answer", async () => {
  const server = slowAsk();
  const asking = ask("t", "q2");
  vi.spyOn(api, "stopAnswer").mockResolvedValue({ ...reply("Stopped."), error: "stopped" });
  await stop("t");
  server.finish(reply("too late"));
  await asking;
  expect(contents()).toEqual(["q1", "a1", "q2", "Stopped."]);
});

it("still replaces the old turn when an edited question fails to send and is asked again", async () => {
  const server = slowAsk();
  let asking = ask("t", "edited", true);
  server.fail(new ApiError("unreachable", "gone"));
  await asking;
  expect(getThread("t").pending?.error?.kind).toBe("unreachable");

  asking = ask("t", "edited");
  expect(server.spy.mock.lastCall?.[2]?.replace).toBe(true);
  server.finish(reply("ok"));
  await asking;
  expect(contents()).toEqual(["edited", "ok"]);
});

it("pairs questions with replies", () => {
  expect(toTurns([user("q1"), user("q2"), reply("a2")])).toEqual([
    { question: "q1", reply: null },
    { question: "q2", reply: reply("a2") },
  ]);
});
