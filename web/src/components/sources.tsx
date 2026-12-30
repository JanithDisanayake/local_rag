import { useEffect, useRef, useState } from "react";
import { cn } from "cn";
import { api, ApiError, type Message, type Passage } from "@/api";
import { citedNumbers } from "@/lib/citations";

interface Highlight {
  number: number;
}

interface SourcesProps {
  reply: Message;
  highlight: Highlight | null;
  /** The answer is still arriving, so more may be cited. */
  writing: boolean;
}

/** The passages behind an answer: the cited ones, the rest on request. */
export function Sources({ reply, highlight, writing }: SourcesProps) {
  const [all, setAll] = useState(false);
  const passages = reply.passages ?? [];
  if (!passages.length) {
    // An answer from the Streamlit app: it kept only the file names.
    if (!reply.sources?.length) return null;
    return (
      <ul aria-label="Sources" className="mt-3 grid gap-2 sm:grid-cols-2">
        {reply.sources.map((source) => (
          <SourceCard key={source} passage={{ source, chunk_index: null, text: "" }} />
        ))}
      </ul>
    );
  }
  const cited = citedNumbers(reply.content, passages.length);
  // Small models often cite nothing. Then show everything the answer could be based on.
  const uncited = !cited.length && !writing;
  const shown = all || uncited ? passages.map((_, index) => index + 1) : cited;
  const rest = passages.length - cited.length;
  return (
    <>
      {uncited && <p className="text-muted-foreground mt-3 text-sm">This answer doesn’t say where it comes from. The model read:</p>}
      {shown.length > 0 && (
        <ul aria-label="Sources" className="mt-3 grid gap-2 sm:grid-cols-2">
          {shown.map((number) => {
            const passage = passages[number - 1];
            return (
              passage && (
                <SourceCard
                  key={number}
                  number={number}
                  passage={passage}
                  highlight={highlight?.number === number ? highlight : null}
                />
              )
            );
          })}
        </ul>
      )}
      {rest > 0 && !writing && !uncited && (
        <button
          type="button"
          aria-expanded={all}
          onClick={() => setAll(!all)}
          className="text-muted-foreground hover:text-foreground mt-2 text-[13px] underline underline-offset-2"
        >
          {all ? "Show only cited passages" : `Show ${rest} more ${rest === 1 ? "passage" : "passages"} it read`}
        </button>
      )}
    </>
  );
}

function SourceCard({ number, passage, highlight }: { number?: number; passage: Passage; highlight?: Highlight | null }) {
  const ref = useRef<HTMLLIElement>(null);
  const [error, setError] = useState<string | null>(null);
  const { source, chunk_index, text } = passage;
  const name = source.split(/[\\/]/).at(-1);

  // A new object for every click, so a second click scrolls here again.
  useEffect(() => {
    if (highlight) ref.current?.scrollIntoView({ block: "nearest", behavior: "smooth" });
  }, [highlight]);

  async function open() {
    setError(null);
    try {
      await api.openDocument(source);
    } catch (error) {
      setError(error instanceof ApiError ? error.message : String(error));
    }
  }

  return (
    <li ref={ref} className="scroll-m-4">
      <button
        type="button"
        onClick={() => void open()}
        title={`Open ${source}`}
        className={cn(
          "bg-card hover:bg-accent/50 flex h-full w-full flex-col gap-1 rounded-md border p-2.5 text-left text-[13px] leading-snug",
          highlight && "border-primary ring-primary ring-1",
        )}
      >
        <span className="flex w-full min-w-0 items-baseline gap-1.5 font-semibold">
          {number && <span className="cite">{number}</span>}
          <span className="truncate">{name}</span>
        </span>
        <span className="text-muted-foreground w-full truncate">
          {[source !== name && source.slice(0, -(name?.length ?? 0) - 1), chunk_index !== null && `Part ${chunk_index + 1}`]
            .filter(Boolean)
            .join(" · ")}
        </span>
        {text && <span className="line-clamp-3 break-words">{text}</span>}
        {error && (
          <span role="alert" className="text-destructive">
            {error}
          </span>
        )}
      </button>
    </li>
  );
}
