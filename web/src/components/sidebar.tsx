import { Library, MessageSquare, Plus, Settings } from "lucide-react";
import { cn } from "cn";
import type { ConversationSummary, Status } from "@/api";
import { ConversationList } from "@/components/conversation-list";
import { Link } from "@/components/link";
import { Button } from "@/components/ui/button";
import type { Route } from "@/lib/router";
import { timeAgo } from "@/lib/time";

const SCREENS = [
  { label: "Chat", icon: MessageSquare, to: { screen: "chat", conversation: null } },
  { label: "Library", icon: Library, to: { screen: "library" } },
  { label: "Settings", icon: Settings, to: { screen: "settings" } },
] as const;

const item = "flex min-h-9 items-center gap-2.5 rounded-md px-2.5 text-sm hover:bg-accent";

interface SidebarProps {
  route: Route;
  status: Status;
  conversations: ConversationSummary[] | null;
  conversationsError: string | null;
  onNewConversation: () => void;
  onConversationsChange: () => void;
}

export function Sidebar({
  route,
  status,
  conversations,
  conversationsError,
  onNewConversation,
  onConversationsChange,
}: SidebarProps) {
  const open = route.screen === "chat" ? route.conversation : null;
  return (
    <aside className="bg-muted flex min-h-0 flex-col gap-2 border-b p-3 sm:border-r sm:border-b-0">
      <FolderCard status={status} />
      <Button variant="outline" className="justify-start" onClick={onNewConversation}>
        <Plus aria-hidden /> New conversation
      </Button>
      <nav aria-label="Screens" className="flex gap-0.5 sm:my-1 sm:flex-col">
        {SCREENS.map(({ label, icon: Icon, to }) => {
          const current = route.screen === to.screen;
          return (
            <Link
              key={label}
              to={to}
              aria-current={current ? "page" : undefined}
              className={cn(item, current && "bg-background ring-border font-semibold ring-1 ring-inset")}
            >
              <Icon className="size-4" aria-hidden /> {label}
            </Link>
          );
        })}
      </nav>
      <section aria-label="Conversations" className="hidden min-h-0 flex-1 flex-col sm:flex">
        {conversationsError && <p className="text-destructive px-2.5 pb-1 text-sm">{conversationsError}</p>}
        {conversations && <ConversationList conversations={conversations} open={open} onChange={onConversationsChange} />}
      </section>
    </aside>
  );
}

function FolderCard({ status: { folder, index, index_error } }: { status: Status }) {
  let detail = "Not indexed yet";
  if (index_error) detail = "Index unavailable";
  else if (index?.last_refresh) {
    const files = index.file_count === 1 ? "1 file" : `${index.file_count.toLocaleString("en")} files`;
    detail = `${files} · indexed ${timeAgo(index.last_refresh)}`;
  }
  return (
    <div className="bg-card flex items-center gap-2.5 rounded-md border p-2" title={index_error ?? folder.path}>
      <img src="/folder.svg" alt="" className="size-8 shrink-0" />
      <div className="min-w-0">
        <div className="truncate text-sm font-semibold">{folder.name}</div>
        <div className="text-muted-foreground text-[13px] leading-tight">{detail}</div>
      </div>
    </div>
  );
}
