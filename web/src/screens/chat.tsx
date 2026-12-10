import { useEffect, useRef, useState } from "react";
import { cn } from "cn";
import { api, ApiError, type Status } from "@/api";
import { Composer } from "@/components/composer";
import { Link } from "@/components/link";
import { MessageScreen } from "@/components/message-screen";
import { Failure, Question, Reply } from "@/components/turn";
import { Button } from "@/components/ui/button";
import { navigate } from "@/lib/router";
import { ask, loadThread, stop, toTurns, useThread, type Pending } from "@/lib/threads";

const EXAMPLES = ["What are these files about?", "What are the most important dates and deadlines?", "Which decisions are written down here?"];

interface ChatScreenProps {
  conversation: string | null;
  status: Status;
  onSettingsChange: () => void;
}

/** Give it the conversation as its `key`, so each one starts afresh. */
export function ChatScreen({ conversation, status, onSettingsChange }: ChatScreenProps) {
  const { messages, error, pending } = useThread(conversation);
  const [createError, setCreateError] = useState<ApiError | null>(null);
  const lastTurn = useRef<HTMLElement>(null);
  const turns = toTurns(messages ?? []);
  const answering = Boolean(pending && !pending.error);

  // Put the newest question at the top, with its answer growing below it.
  const count = turns.length + (pending ? 1 : 0);
  useEffect(() => {
    lastTurn.current?.scrollIntoView({ block: "start" });
  }, [count]);

  async function askHere(question: string) {
    if (conversation) return ask(conversation, question);
    try {
      const { id } = await api.createConversation();
      void ask(id, question);
      navigate({ screen: "chat", conversation: id });
    } catch (error) {
      setCreateError(error instanceof ApiError ? error : new ApiError("error", String(error)));
    }
  }

  let body;
  if (error && !messages) {
    body =
      error.kind === "not_found" ? (
        <MessageScreen title="This conversation is gone">It was deleted. Open another one, or start a new conversation.</MessageScreen>
      ) : (
        <MessageScreen title="Couldn't open this conversation">
          <p>{error.message}</p>
          <Button className="mt-4" onClick={() => conversation && void loadThread(conversation)}>
            Try again
          </Button>
        </MessageScreen>
      );
  } else if (conversation && !messages && !pending) {
    body = null; // loading takes a few milliseconds; a message would only flash
  } else if (!count) {
    body = <EmptyState status={status} onAsk={(question) => void askHere(question)} />;
  } else {
    body = (
      <div className="mx-auto max-w-[680px]">
        {turns.map(({ question, reply }, index) => {
          const last = index === count - 1;
          const again = (text: string) => conversation && void ask(conversation, text, true);
          return (
            <Turn key={index} ref={last ? lastTurn : undefined} fill={last && count > 1}>
              {question !== null && <Question text={question} onEdit={last ? again : undefined} />}
              {reply && <Reply reply={reply} onRetry={last && question !== null ? () => again(question) : undefined} />}
            </Turn>
          );
        })}
        {pending && (
          <Turn key={turns.length} ref={lastTurn} fill={count > 1}>
            <Question text={pending.question} />
            <PendingReply pending={pending} onRetry={() => conversation && void ask(conversation, pending.question)} />
          </Turn>
        )}
      </div>
    );
  }

  return (
    <div className="flex h-full flex-col">
      <div className="min-h-0 flex-1 overflow-y-auto px-4 [container-type:size] sm:px-8">{body}</div>
      <p role="status" className="sr-only">
        {answering ? "Waiting for the answer" : turns.at(-1)?.reply ? "Answer ready" : ""}
      </p>
      {createError && (
        <p role="alert" className="text-destructive px-4 pb-2 text-center text-sm">
          {createError.message}
        </p>
      )}
      {error?.kind !== "not_found" && (
        <Composer
          conversation={conversation}
          folder={status.folder.name}
          settings={status.settings}
          answering={answering}
          onAsk={(question) => void askHere(question)}
          onStop={() => conversation && void stop(conversation)}
          onSettingsChange={onSettingsChange}
        />
      )}
    </div>
  );
}

function PendingReply({ pending: { text, passages, error }, onRetry }: { pending: Pending; onRetry: () => void }) {
  if (error) return <Failure message={error.message} kind={error.kind} onRetry={onRetry} />;
  if (text) return <Reply writing reply={{ role: "assistant", content: text, passages: passages ?? [] }} />;
  return (
    <p className="text-muted-foreground animate-pulse motion-reduce:animate-none">
      {passages ? "Writing the answer…" : "Reading your files…"}
    </p>
  );
}

function Turn({ fill, ...props }: React.ComponentProps<"article"> & { fill: boolean }) {
  return <article {...props} className={cn("flex flex-col gap-4 py-5", fill && "min-h-[100cqh]")} />;
}

function EmptyState({ status, onAsk }: { status: Status; onAsk: (question: string) => void }) {
  const { folder, settings, index, index_error } = status;
  if (settings.missing_credentials.length || index_error) {
    return (
      <MessageScreen title="Finish setting up Local RAG">
        <p>{index_error ?? "The chat provider needs an API key before it can answer."}</p>
        <Button className="mt-4" asChild>
          <Link to={{ screen: "settings" }}>Open Settings</Link>
        </Button>
      </MessageScreen>
    );
  }
  if (!index?.chunk_count) {
    return (
      <MessageScreen title={`Nothing in ${folder.name} is indexed yet`}>
        <p>Local RAG answers from its index of the folder, so index the files first.</p>
        <Button className="mt-4" asChild>
          <Link to={{ screen: "library" }}>Open Library</Link>
        </Button>
      </MessageScreen>
    );
  }
  return (
    <MessageScreen title={`Ask about the files in ${folder.name}`}>
      <p>Answers show which files they came from.</p>
      <ul className="mt-5 flex flex-col gap-2">
        {EXAMPLES.map((example) => (
          <li key={example}>
            <Button variant="outline" className="text-foreground h-auto w-full py-2 whitespace-normal" onClick={() => onAsk(example)}>
              {example}
            </Button>
          </li>
        ))}
      </ul>
    </MessageScreen>
  );
}
