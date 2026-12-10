import { useState } from "react";
import { Check, Copy, Pencil, RotateCcw } from "lucide-react";
import type { Message } from "@/api";
import { Link } from "@/components/link";
import { Markdown } from "@/components/markdown";
import { QuestionInput } from "@/components/question-input";
import { Sources } from "@/components/sources";
import { Button } from "@/components/ui/button";
import { withoutCitations } from "@/lib/citations";

const FIXED_IN_SETTINGS = ["configuration", "rejected_key", "local_server"];

export function Question({ text, onEdit }: { text: string; onEdit?: (question: string) => void }) {
  const [draft, setDraft] = useState<string | null>(null);

  if (draft !== null && onEdit) {
    const submit = () => {
      if (!draft.trim()) return;
      setDraft(null);
      onEdit(draft.trim());
    };
    return (
      <div className="focus-within:border-ring rounded-lg border p-3">
        <QuestionInput
          aria-label="Edit question"
          autoFocus
          value={draft}
          onChange={setDraft}
          onSubmit={submit}
          onKeyDown={(event) => event.key === "Escape" && setDraft(null)}
        />
        <div className="mt-2 flex justify-end gap-2">
          <Button variant="ghost" size="sm" onClick={() => setDraft(null)}>
            Cancel
          </Button>
          <Button size="sm" disabled={!draft.trim()} onClick={submit}>
            Ask again
          </Button>
        </div>
      </div>
    );
  }
  return (
    <div className="group flex items-start justify-end gap-1">
      {onEdit && (
        <Button
          variant="ghost"
          size="icon-sm"
          aria-label="Edit question"
          title="Edit question"
          className="text-muted-foreground mt-1 opacity-0 group-hover:opacity-100 focus-visible:opacity-100"
          onClick={() => setDraft(text)}
        >
          <Pencil aria-hidden />
        </Button>
      )}
      <p className="bg-muted max-w-[85%] rounded-lg border px-3.5 py-2.5 break-words whitespace-pre-wrap">{text}</p>
    </div>
  );
}

interface ReplyProps {
  reply: Message;
  /** The answer is still arriving. */
  writing?: boolean;
  onRetry?: () => void;
}

export function Reply({ reply, writing = false, onRetry }: ReplyProps) {
  const [highlight, setHighlight] = useState<{ number: number } | null>(null);
  const count = reply.passages?.length ?? 0;

  if (reply.error || reply.retry_question) {
    return <Failure message={reply.content} kind={reply.error} onRetry={onRetry} />;
  }
  return (
    <div>
      <Markdown passages={count} onCite={(number) => setHighlight({ number })}>
        {reply.content}
      </Markdown>
      {reply.stopped && <p className="text-muted-foreground mt-3 text-sm">You stopped this answer.</p>}
      <Sources reply={reply} highlight={highlight} writing={writing} />
      {!writing && (
        <div className="text-muted-foreground mt-2 -ml-2 flex gap-1">
          <CopyButton text={withoutCitations(reply.content, count)} />
          {onRetry && <RetryButton onClick={onRetry} />}
        </div>
      )}
    </div>
  );
}

export function Failure({ message, kind, onRetry }: { message: string; kind?: string; onRetry?: () => void }) {
  const stopped = kind === "stopped";
  return (
    <div role={stopped ? undefined : "alert"} className={stopped ? "text-muted-foreground" : "border-destructive/40 rounded-lg border p-3.5"}>
      <p className="break-words whitespace-pre-wrap">{message}</p>
      <div className="mt-2 flex items-center gap-2">
        {onRetry && (
          <Button variant="outline" size="sm" onClick={onRetry}>
            <RotateCcw aria-hidden /> Try again
          </Button>
        )}
        {kind && FIXED_IN_SETTINGS.includes(kind) && (
          <Button variant="outline" size="sm" asChild>
            <Link to={{ screen: "settings" }}>Open Settings</Link>
          </Button>
        )}
      </div>
    </div>
  );
}

function RetryButton({ onClick }: { onClick: () => void }) {
  return (
    <Button variant="ghost" size="sm" onClick={onClick}>
      <RotateCcw aria-hidden /> Retry
    </Button>
  );
}

function CopyButton({ text }: { text: string }) {
  const [state, setState] = useState<"idle" | "copied" | "failed">("idle");
  async function copy() {
    try {
      await navigator.clipboard.writeText(text);
      setState("copied");
    } catch {
      setState("failed");
    }
    setTimeout(() => setState("idle"), 2000);
  }
  return (
    <Button variant="ghost" size="sm" onClick={() => void copy()}>
      {state === "copied" ? <Check aria-hidden /> : <Copy aria-hidden />}
      <span aria-live="polite">{{ idle: "Copy", copied: "Copied", failed: "Couldn't copy" }[state]}</span>
    </Button>
  );
}
