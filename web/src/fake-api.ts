/** Sample data in place of the server, for design work: `npm run dev:fake`. */
import type { Api } from "./api"; // types only: api.ts waits for this file to load
import { ApiError, type Conversation, type Message } from "./api-types";

const wait = (ms: number) => new Promise((resolve) => setTimeout(resolve, ms));
const ago = (minutes: number) => new Date(Date.now() - minutes * 60_000).toISOString();

const folder = { name: "Reports", path: "/Users/sample/Documents/Reports" };
const index = { file_count: 6, chunk_count: 262, last_refresh: ago(2) };
const documents = [
  { source: "contracts/vendor-msa.docx", chunks: 91 },
  { source: "finance/forecast.xlsx", chunks: 64 },
  { source: "notes/board-update.docx", chunks: 22 },
  { source: "q3-summary.pdf", chunks: 48 },
  { source: "slides/all-hands-oct.pptx", chunks: 37 },
];
const removed: string[] = [];
const answer: Message = {
  role: "assistant",
  content:
    "Q3 revenue was **$4.82M against a $4.50M plan**, about 7% ahead. Most of the gain came from two enterprise renewals that closed in September instead of Q4.",
  sources: ["q3-summary.pdf", "notes/board-update.docx"],
};

let nextId = 1;
const make = (title: string, minutes: number, messages: Message[]): Conversation => ({
  id: `sample-${nextId++}`,
  title,
  name: null,
  updated: ago(minutes),
  message_count: messages.length,
  messages,
});
let conversations = [
  make("How did Q3 revenue compare wit", 4, [
    { role: "user", content: "How did Q3 revenue compare with the plan, and why?" },
    answer,
  ]),
  make("Hiring plan for 2027", 95, [{ role: "user", content: "Hiring plan for 2027" }, answer]),
  make("Summarise the vendor contract", 60 * 26, [
    { role: "user", content: "Summarise the vendor contract" },
    answer,
  ]),
  make("What changed in pricing v4?", 60 * 24 * 9, [
    { role: "user", content: "What changed in pricing v4?" },
    answer,
  ]),
];

const settings = {
  chat_provider: "anthropic",
  chat_model: "claude-sonnet-5-5",
  embedding: "local",
  offline: false,
  missing_credentials: [] as string[],
};

function find(id: string) {
  const found = conversations.find((item) => item.id === id);
  if (!found) throw new ApiError("not_found", "No such conversation.");
  return found;
}

export const fakeApi: Api = {
  status: async () => ({
    folder,
    settings,
    index,
    index_error: null,
    license: "AGPL-3.0-or-later",
    source_url: "https://github.com/JanithDisanayake/local_rag",
  }),

  settings: async () => ({
    ...settings,
    providers: [
      {
        id: "anthropic",
        label: "Claude (Anthropic)",
        help: "Anthropic has no embeddings API, so pick another embeddings option.",
        default_chat_model: "claude-opus-5-5",
        credentials: [
          { env: "ANTHROPIC_API_KEY", label: "Anthropic API key", secret: true, default: "", saved: true, value: null },
        ],
      },
    ],
    embeddings: [{ id: "local", label: "On this computer" }],
  }),
  saveSettings: async ({ chat_provider, chat_model, embedding }) =>
    Object.assign(settings, { chat_provider, chat_model, embedding }),
  saveCredentials: async (credentials) => ({ saved: Object.keys(credentials).sort() }),
  models: async () => ["claude-haiku-5-5", "claude-opus-5-5", "claude-sonnet-5-5"],

  conversations: async () => [...conversations],
  createConversation: async () => {
    const empty = conversations.find((item) => !item.messages.length);
    if (empty) return { id: empty.id };
    const created = make("New conversation", 0, []);
    conversations = [created, ...conversations];
    return { id: created.id };
  },
  conversation: async (id) => find(id),
  renameConversation: async (id, name) =>
    Object.assign(find(id), {
      name,
      title: name || find(id).messages[0]?.content.slice(0, 30) || "New conversation",
    }),
  deleteConversation: async (id) => {
    find(id);
    conversations = conversations.filter((item) => item.id !== id);
    return { deleted: id };
  },
  ask: async (id, question, { signal, onSources, onToken } = {}) => {
    const target = find(id);
    await wait(400);
    onSources?.(answer.sources ?? []);
    for (const word of answer.content.split(/(?<= )/)) {
      signal?.throwIfAborted();
      await wait(40);
      onToken?.(word);
    }
    target.messages = [...target.messages, { role: "user", content: question }, answer];
    target.message_count = target.messages.length;
    if (!target.name) target.title = target.messages[0]?.content.slice(0, 30) ?? target.title;
    return answer;
  },

  refreshIndex: async () => {
    await wait(800);
    return { ...index, last_refresh: ago(0) };
  },
  documents: async () => ({
    folder,
    documents: documents.filter((item) => !removed.includes(item.source)),
    removed: [...removed],
    supported_extensions: [".pdf", ".docx", ".xlsx", ".pptx", ".md", ".txt"],
  }),
  addDocuments: async (files) => {
    documents.push(...files.map((file) => ({ source: file.name, chunks: 1 })));
    return { saved: files.map((file) => file.name), index };
  },
  removeDocument: async (source) => {
    removed.push(source);
    return { removed: source, chunks: documents.find((item) => item.source === source)?.chunks ?? 0 };
  },
  restoreDocument: async (source) => {
    removed.splice(removed.indexOf(source), 1);
    return { restored: source, index };
  },
  openDocument: async () => ({ action: "opened" }),
  revealDocument: async () => ({ action: "revealed" }),
  search: async (query) => ({
    query,
    results: [
      { source: "q3-summary.pdf", chunk_index: 1, text: "Revenue closed at $4.82M against a $4.50M plan.", distance: 0.21 },
    ],
  }),

  chooseFolder: async () => {
    throw new ApiError("unavailable", "Choosing a folder needs the app window.");
  },
  sync: async (command) => ({ ok: true, output: `${command}: sample output\n`, error: null }),
};
