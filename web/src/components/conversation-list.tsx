import { useRef, useState } from "react";
import { Ellipsis, Pencil, Search, Trash2 } from "lucide-react";
import { cn } from "cn";
import { api, ApiError, type ConversationSummary } from "@/api";
import { Link } from "@/components/link";
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from "@/components/ui/alert-dialog";
import { Button } from "@/components/ui/button";
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuTrigger } from "@/components/ui/dropdown-menu";
import { navigate } from "@/lib/router";
import { forgetThread } from "@/lib/threads";
import { groupByDay } from "@/lib/time";

interface ConversationListProps {
  conversations: ConversationSummary[];
  open: string | null;
  onChange: () => void;
}

export function ConversationList({ conversations, open, onChange }: ConversationListProps) {
  const [query, setQuery] = useState("");
  const [renaming, setRenaming] = useState<string | null>(null);
  const [deleting, setDeleting] = useState<ConversationSummary | null>(null);
  const [error, setError] = useState<string | null>(null);

  const wanted = query.trim().toLowerCase();
  const found = conversations.filter(({ title }) => title.toLowerCase().includes(wanted));

  async function attempt(work: () => Promise<unknown>) {
    setError(null);
    try {
      await work();
    } catch (error) {
      setError(error instanceof ApiError ? error.message : String(error));
    }
    onChange();
  }
  const rename = ({ id, title }: ConversationSummary, name: string) => {
    setRenaming(null);
    if (name.trim() !== title) void attempt(() => api.renameConversation(id, name.trim() || null));
  };
  const remove = ({ id }: ConversationSummary) =>
    attempt(async () => {
      await api.deleteConversation(id);
      forgetThread(id);
      if (id === open) navigate({ screen: "chat", conversation: null });
    });

  if (!conversations.length) {
    return <p className="text-muted-foreground px-2.5 text-sm">Your conversations will show here.</p>;
  }
  return (
    <>
      <label className="focus-within:border-ring bg-background mb-2 flex items-center gap-2 rounded-md border px-2.5">
        <Search className="text-muted-foreground size-4 shrink-0" aria-hidden />
        <input
          type="search"
          aria-label="Search conversations"
          placeholder="Search"
          value={query}
          onChange={(event) => setQuery(event.target.value)}
          className="placeholder:text-muted-foreground h-8 w-full min-w-0 bg-transparent text-sm outline-none"
        />
      </label>
      {error && (
        <p role="alert" className="text-destructive px-2.5 pb-1 text-sm">
          {error}
        </p>
      )}
      <div className="-m-1 min-h-0 overflow-y-auto p-1">
        {!found.length && <p className="text-muted-foreground px-2.5 text-sm">No conversation has that in its title.</p>}
        {groupByDay(found).map(({ label, items }) => (
          <section key={label} aria-label={label} className="mb-2">
            <h2 className="text-muted-foreground px-2.5 pb-1 text-[13px]">{label}</h2>
            <ul className="flex flex-col gap-px">
              {items.map((item) =>
                item.id === renaming ? (
                  <li key={item.id}>
                    <RenameInput title={item.title} onDone={(name) => rename(item, name ?? item.title)} />
                  </li>
                ) : (
                  <li
                    key={item.id}
                    className={cn(
                      "group hover:bg-accent has-data-[state=open]:bg-accent relative flex items-center rounded-md",
                      item.id === open && "bg-tint hover:bg-tint has-data-[state=open]:bg-tint",
                    )}
                  >
                    <Link
                      to={{ screen: "chat", conversation: item.id }}
                      title={item.title}
                      aria-current={item.id === open ? "page" : undefined}
                      className="flex min-h-9 min-w-0 flex-1 items-center rounded-md px-2.5 text-sm"
                    >
                      <span className="truncate">{item.title}</span>
                    </Link>
                    <DropdownMenu>
                      <DropdownMenuTrigger asChild>
                        <Button
                          variant="ghost"
                          size="icon-sm"
                          aria-label={`Rename or delete ${item.title}`}
                          className="text-muted-foreground w-0 overflow-hidden opacity-0 transition-none group-hover:w-8 group-hover:opacity-100 focus-visible:w-8 focus-visible:opacity-100 data-[state=open]:w-8 data-[state=open]:opacity-100"
                        >
                          <Ellipsis aria-hidden />
                        </Button>
                      </DropdownMenuTrigger>
                      {/* Left to itself, the menu would take the focus back from the rename box. */}
                      <DropdownMenuContent align="start" onCloseAutoFocus={(event) => renaming && event.preventDefault()}>
                        <DropdownMenuItem onSelect={() => setRenaming(item.id)}>
                          <Pencil aria-hidden /> Rename
                        </DropdownMenuItem>
                        <DropdownMenuItem variant="destructive" onSelect={() => setDeleting(item)}>
                          <Trash2 aria-hidden /> Delete…
                        </DropdownMenuItem>
                      </DropdownMenuContent>
                    </DropdownMenu>
                  </li>
                ),
              )}
            </ul>
          </section>
        ))}
      </div>
      <AlertDialog open={deleting !== null} onOpenChange={(isOpen) => !isOpen && setDeleting(null)}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>Delete this conversation?</AlertDialogTitle>
            <AlertDialogDescription className="break-words">
              “{deleting?.title}” will be deleted for good. Your files stay as they are.
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel>Cancel</AlertDialogCancel>
            <AlertDialogAction variant="destructive" onClick={() => deleting && void remove(deleting)}>
              Delete
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </>
  );
}

/** Enter or leaving the box saves, Escape gives up (`onDone(null)`). */
function RenameInput({ title, onDone }: { title: string; onDone: (name: string | null) => void }) {
  const done = useRef(false);
  function finish(name: string | null) {
    if (done.current) return; // taking the box away also makes it lose focus
    done.current = true;
    onDone(name);
  }
  return (
    <input
      aria-label="Conversation name"
      autoFocus
      defaultValue={title}
      onFocus={(event) => event.target.select()}
      onBlur={(event) => finish(event.target.value)}
      onKeyDown={(event) => {
        if (event.key === "Enter" && !event.nativeEvent.isComposing && event.keyCode !== 229) finish(event.currentTarget.value);
        if (event.key === "Escape") finish(null);
      }}
      className="bg-background border-ring h-9 w-full rounded-md border px-2.5 text-sm outline-none"
    />
  );
}
