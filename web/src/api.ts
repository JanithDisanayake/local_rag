/**
 * The only place that talks to the local server (interface/server.py).
 * Screens import `api` and never call fetch; ESLint checks that.
 *
 * `npm run dev:fake` swaps in fake-api.ts, so design work needs no Python.
 */

import {
  ApiError,
  type AskOptions,
  type Conversation,
  type ConversationSummary,
  type Documents,
  type Folder,
  type IndexStatus,
  type Message,
  type SearchResults,
  type Settings,
  type SettingsInput,
  type SettingsSummary,
  type Status,
  type SyncCommand,
} from "./api-types";

export * from "./api-types";

async function toError(response: Response): Promise<ApiError> {
  const body = await response.json().catch(() => null);
  if (response.status === 401) return new ApiError("unauthorized", "Open Local RAG from the app.");
  if (typeof body?.kind === "string") return new ApiError(body.kind, body.message);
  // FastAPI's own errors: {"detail": "..."} or a list of problems.
  const detail = typeof body?.detail === "string" ? body.detail : `The server answered ${response.status}.`;
  return new ApiError("error", detail);
}

async function send(method: string, path: string, body?: unknown, init: RequestInit = {}) {
  const form = body instanceof FormData;
  let response: Response;
  try {
    response = await fetch(`/api${path}`, {
      ...init,
      method,
      headers: { ...(body && !form ? { "Content-Type": "application/json" } : {}), ...init.headers },
      body: form ? body : body ? JSON.stringify(body) : undefined,
    });
  } catch (error) {
    if (init.signal?.aborted) throw error;
    throw new ApiError("unreachable", "Local RAG isn't answering.");
  }
  if (!response.ok) throw await toError(response);
  return response;
}

async function request<T>(method: string, path: string, body?: unknown): Promise<T> {
  return (await send(method, path, body)).json();
}

/** Server-sent events from a response body, one at a time. */
export async function* readEvents(body: ReadableStream<Uint8Array>) {
  const reader = body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  try {
    for (;;) {
      const { done, value } = await reader.read();
      buffer += done ? decoder.decode() : decoder.decode(value, { stream: true });
      const blocks = buffer.split(/\r?\n\r?\n/);
      buffer = blocks.pop() ?? "";
      for (const block of blocks) {
        let event = "message";
        const data: string[] = [];
        for (const line of block.split(/\r?\n/)) {
          if (line.startsWith("event:")) event = line.slice(6).trim();
          else if (line.startsWith("data:")) data.push(line.slice(5).replace(/^ /, ""));
        }
        if (data.length) yield { event, data: JSON.parse(data.join("\n")) };
      }
      if (done) return;
    }
  } finally {
    await reader.cancel().catch(() => {}); // leaving early stops the answer
  }
}

/**
 * Ask a question; resolves to the saved answer.
 *
 * Reads a stream of `sources`, `token`, `done` and `error` events (#59). Until
 * the server streams, it sends the whole answer as JSON, which works too.
 */
async function ask(id: string, question: string, options: AskOptions = {}): Promise<Message> {
  const { replace = false, signal, onSources, onToken } = options;
  const response = await send(
    "POST",
    `/conversations/${encodeURIComponent(id)}/ask`,
    { question, replace },
    { signal, headers: { Accept: "text/event-stream, application/json" } },
  );
  if (!response.headers.get("content-type")?.startsWith("text/event-stream") || !response.body) {
    const answer: Message = await response.json();
    onSources?.(answer.sources ?? []);
    onToken?.(answer.content);
    return answer;
  }
  for await (const { event, data } of readEvents(response.body)) {
    if (event === "sources") onSources?.(data);
    else if (event === "token") onToken?.(data);
    else if (event === "done") return data;
    else if (event === "error") throw new ApiError(data.kind ?? "error", data.message);
  }
  throw new ApiError("unreachable", "The answer stopped before it was finished.");
}

const conversation = (id: string) => `/conversations/${encodeURIComponent(id)}`;
// A document is named by its path in the folder, so keep the slashes.
const documentPath = (source: string) =>
  `/documents/${source.split(/[\\/]/).map(encodeURIComponent).join("/")}`;

const serverApi = {
  status: () => request<Status>("GET", "/status"),

  settings: () => request<Settings>("GET", "/settings"),
  saveSettings: (input: SettingsInput) => request<SettingsSummary>("PUT", "/settings", input),
  saveCredentials: (credentials: Record<string, string>) =>
    request<{ saved: string[] }>("PUT", "/credentials", { credentials }),
  models: (provider: string) =>
    request<string[]>("GET", `/providers/${encodeURIComponent(provider)}/models`),

  conversations: () => request<ConversationSummary[]>("GET", "/conversations"),
  createConversation: () => request<{ id: string }>("POST", "/conversations"),
  conversation: (id: string) => request<Conversation>("GET", conversation(id)),
  renameConversation: (id: string, name: string | null) =>
    request<Conversation>("PATCH", conversation(id), { name }),
  deleteConversation: (id: string) => request<{ deleted: string }>("DELETE", conversation(id)),
  ask,
  /** Resolves to what was saved instead of an answer, or null if none was awaited. */
  stopAnswer: (id: string) => request<Message | null>("POST", `${conversation(id)}/stop`),

  refreshIndex: () => request<IndexStatus>("POST", "/index/refresh"),
  documents: () => request<Documents>("GET", "/documents"),
  addDocuments: (files: File[]) => {
    const form = new FormData();
    for (const file of files) form.append("files", file);
    return request<{ saved: string[]; index: IndexStatus | null }>("POST", "/documents", form);
  },
  removeDocument: (source: string) =>
    request<{ removed: string; chunks: number }>("DELETE", documentPath(source)),
  restoreDocument: (source: string) =>
    request<{ restored: string; index: IndexStatus | null }>("POST", `${documentPath(source)}/restore`),
  openDocument: (source: string) =>
    request<{ action: "opened" | "revealed" }>("POST", `${documentPath(source)}/open`),
  revealDocument: (source: string) =>
    request<{ action: "revealed" }>("POST", `${documentPath(source)}/reveal`),
  search: (query: string, k?: number) =>
    request<SearchResults>("GET", `/search?${new URLSearchParams({ q: query, ...(k ? { k: String(k) } : {}) })}`),

  /** When `restarting`, wait for the server to come back, then reload. */
  chooseFolder: () => request<{ folder: Folder | null; restarting: boolean }>("POST", "/folder/choose"),

  sync: (command: SyncCommand) =>
    request<{ ok: boolean; output: string; error: string | null }>("POST", `/sync/${command}`),
};

export type Api = typeof serverApi;

// The mode is fixed at build time, so the fake isn't part of the real build.
export const api: Api = import.meta.env.MODE === "fake" ? (await import("./fake-api")).fakeApi : serverApi;
