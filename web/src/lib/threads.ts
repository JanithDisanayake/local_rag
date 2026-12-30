/**
 * Open conversations and the answers on their way.
 *
 * Kept outside the chat screen, so an answer keeps arriving while another
 * conversation or screen is open.
 */
import { useEffect, useSyncExternalStore } from "react";
import { api, ApiError, type Message, type Passage } from "@/api";

export interface Pending {
  question: string;
  replace: boolean;
  /** What the search found; null while searching. */
  passages: Passage[] | null;
  /** The answer so far. */
  text: string;
  /** The question never got to the server, or its reply never came back. */
  error: ApiError | null;
  request: AbortController;
}

export interface Thread {
  /** Null until loaded. While `pending` replaces the last turn, without that turn. */
  messages: Message[] | null;
  error: ApiError | null;
  pending: Pending | null;
}

const EMPTY: Thread = { messages: null, error: null, pending: null };
const threads = new Map<string, Thread>();
const listeners = new Set<() => void>();
const savedListeners = new Set<() => void>();

const toError = (error: unknown) => (error instanceof ApiError ? error : new ApiError("error", String(error)));
const listen = (set: Set<() => void>) => (listener: () => void) => {
  set.add(listener);
  return () => {
    set.delete(listener);
  };
};
const subscribe = listen(listeners);
/** Called when a question and its reply have been saved. */
export const onSaved = listen(savedListeners);

export const getThread = (id: string) => threads.get(id) ?? EMPTY;

function update(id: string, change: Partial<Thread>) {
  threads.set(id, { ...getThread(id), ...change });
  listeners.forEach((listener) => listener());
}

export async function loadThread(id: string) {
  try {
    const { messages } = await api.conversation(id);
    // A question asked meanwhile knows better what to show.
    if (!getThread(id).pending) update(id, { messages, error: null });
  } catch (error) {
    if (!getThread(id).pending) update(id, { error: toError(error) });
  }
}

export function forgetThread(id: string) {
  getThread(id).pending?.request.abort();
  threads.delete(id);
  listeners.forEach((listener) => listener());
}

export interface Turn {
  question: string | null;
  reply: Message | null;
}

/** Questions with their replies. */
export function toTurns(messages: Message[]): Turn[] {
  const turns: Turn[] = [];
  for (const message of messages) {
    const last = turns.at(-1);
    if (message.role === "user") turns.push({ question: message.content, reply: null });
    else if (last && !last.reply) last.reply = message;
    else turns.push({ question: null, reply: message });
  }
  return turns;
}

function withoutLastTurn(messages: Message[]) {
  const last = messages.findLastIndex(({ role }) => role === "user");
  return last < 0 ? messages : messages.slice(0, last);
}

function save(id: string, question: string, reply: Message) {
  const messages = getThread(id).messages ?? [];
  update(id, { messages: [...messages, { role: "user", content: question }, reply], pending: null, error: null });
  savedListeners.forEach((listener) => listener());
}

/** Ask a question. With `replace`, it takes the place of the last one. */
export async function ask(id: string, question: string, replace = false) {
  const { messages, pending: before } = getThread(id);
  if (before && !before.error) return;
  const request = new AbortController();
  // After a failed replace the server still has the turn that is hidden here.
  const pending: Pending = {
    question,
    replace: replace || Boolean(before?.replace),
    passages: null,
    text: "",
    error: null,
    request,
  };
  update(id, { messages: replace && !before ? withoutLastTurn(messages ?? []) : messages, pending });

  const current = () => {
    const { pending } = getThread(id);
    return pending?.request === request ? pending : null;
  };
  const change = (to: (now: Pending) => Partial<Pending>) => {
    const now = current();
    if (now) update(id, { pending: { ...now, ...to(now) } });
  };
  try {
    const reply = await api.ask(id, question, {
      replace: pending.replace,
      signal: request.signal,
      onPassages: (passages) => change(() => ({ passages })),
      onToken: (text) => change((now) => ({ text: now.text + text })),
    });
    if (current()) save(id, question, reply);
  } catch (error) {
    if (!request.signal.aborted) change(() => ({ error: toError(error) }));
  }
}

/** End the answer. The server saves what there is of it. */
export async function stop(id: string) {
  const { pending } = getThread(id);
  if (!pending || pending.error) return;
  const current = () => getThread(id).pending?.request === pending.request;
  try {
    const reply = await api.stopAnswer(id);
    if (!current()) return; // the answer came first
    if (reply) save(id, pending.question, reply);
    else {
      update(id, { pending: null });
      await loadThread(id);
    }
    pending.request.abort();
  } catch (error) {
    if (current()) update(id, { pending: { ...pending, error: toError(error) } });
    pending.request.abort();
  }
}

export function useThread(id: string | null): Thread {
  useEffect(() => {
    if (id) void loadThread(id);
  }, [id]);
  return useSyncExternalStore(subscribe, () => (id ? getThread(id) : EMPTY));
}
