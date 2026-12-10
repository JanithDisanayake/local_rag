/** What the server sends and expects. Import these from api.ts. */

export interface Folder {
  name: string;
  path: string;
}

export interface IndexStatus {
  file_count: number;
  chunk_count: number;
  last_refresh: string | null;
}

export interface SettingsSummary {
  chat_provider: string;
  chat_model: string;
  embedding: string;
  offline: boolean;
  missing_credentials: string[];
}

export interface Status {
  folder: Folder;
  settings: SettingsSummary;
  index: IndexStatus | null;
  index_error: string | null;
  license: string;
  source_url: string;
}

export interface Credential {
  env: string;
  label: string;
  secret: boolean;
  default: string;
  saved: boolean;
  /** Always null for secrets: saved keys never reach the page. */
  value: string | null;
}

export interface Provider {
  id: string;
  label: string;
  help: string;
  default_chat_model: string;
  credentials: Credential[];
}

export interface Settings extends SettingsSummary {
  providers: Provider[];
  embeddings: { id: string; label: string }[];
}

export interface SettingsInput {
  chat_provider: string;
  chat_model: string;
  embedding: string;
  credentials?: Record<string, string>;
}

export interface ConversationSummary {
  id: string;
  title: string;
  name: string | null;
  updated: string | null;
  message_count: number;
}

/** A piece of a file the answer was based on. `[1]` in the answer is the first. */
export interface Passage {
  source: string;
  chunk_index: number | null;
  text: string;
}

export interface Message {
  role: "user" | "assistant";
  content: string;
  sources?: string[];
  /** Missing on answers from the Streamlit app, which have only `sources`. */
  passages?: Passage[];
  /** Cut short: the answer is what had arrived. */
  stopped?: boolean;
  /** Why there is no answer. */
  error?: ApiErrorKind | "stopped";
  /** Set on an answer that failed: the question to ask again. */
  retry_question?: string;
}

export interface Conversation extends ConversationSummary {
  messages: Message[];
}

export interface Documents {
  folder: Folder;
  documents: { source: string; chunks: number }[];
  removed: string[];
  supported_extensions: string[];
}

export interface SearchResults {
  query: string;
  results: { source: string; chunk_index: number | null; text: string; distance: number }[];
}

export interface AskOptions {
  /** Put this question in place of the last one and its answer. */
  replace?: boolean;
  signal?: AbortSignal;
  /** What the search found, before the first word. */
  onPassages?: (passages: Passage[]) => void;
  onToken?: (text: string) => void;
}

export type SyncCommand = "setup" | "status" | "backup" | "restore";

export type ApiErrorKind =
  | "invalid"
  | "not_found"
  | "configuration"
  | "rejected_key"
  | "local_server"
  | "unavailable"
  | "unauthorized" // opened without the launch token
  | "unreachable" // the server isn't answering
  | "error";

export class ApiError extends Error {
  readonly kind: ApiErrorKind;

  constructor(kind: ApiErrorKind, message: string) {
    super(message);
    this.name = "ApiError";
    this.kind = kind;
  }
}
