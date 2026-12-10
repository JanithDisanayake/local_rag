import { useEffect, useState } from "react";
import { api, ApiError } from "@/api";
import { MessageScreen } from "@/components/message-screen";
import { Sidebar } from "@/components/sidebar";
import { Button } from "@/components/ui/button";
import { navigate, useRoute } from "@/lib/router";
import { onSaved } from "@/lib/threads";
import { useLoad } from "@/lib/use-load";
import { ChatScreen } from "@/screens/chat";
import { LibraryScreen } from "@/screens/library";
import { SettingsScreen } from "@/screens/settings";

export function App() {
  const route = useRoute();
  const status = useLoad(api.status);
  const conversations = useLoad(api.conversations);
  const [createError, setCreateError] = useState<string | null>(null);
  const folder = status.data?.folder.name;
  const reloadConversations = conversations.reload;

  useEffect(() => {
    document.title = folder ? `${folder} · Local RAG` : "Local RAG";
  }, [folder]);

  useEffect(() => onSaved(reloadConversations), [reloadConversations]);

  async function newConversation() {
    try {
      const { id } = await api.createConversation();
      setCreateError(null);
      conversations.reload();
      navigate({ screen: "chat", conversation: id });
    } catch (error) {
      setCreateError(error instanceof ApiError ? error.message : String(error));
    }
  }

  if (!status.data) {
    return (
      <main className="h-dvh">
        {status.error ? <StartError error={status.error} retry={status.reload} /> : <MessageScreen title="Opening your folder…" />}
      </main>
    );
  }

  const open = route.screen === "chat" ? route.conversation : null;
  return (
    <div className="grid h-dvh grid-rows-[auto_minmax(0,1fr)] sm:grid-cols-[260px_minmax(0,1fr)] sm:grid-rows-1">
      <Sidebar
        route={route}
        status={status.data}
        conversations={conversations.data}
        conversationsError={createError ?? conversations.error?.message ?? null}
        onNewConversation={newConversation}
        onConversationsChange={conversations.reload}
      />
      <main className="min-h-0 overflow-y-auto">
        {route.screen === "chat" && (
          <ChatScreen key={open} conversation={open} status={status.data} onSettingsChange={status.reload} />
        )}
        {route.screen === "library" && <LibraryScreen />}
        {route.screen === "settings" && <SettingsScreen />}
      </main>
    </div>
  );
}

function StartError({ error, retry }: { error: ApiError; retry: () => void }) {
  if (error.kind === "unauthorized") {
    return (
      <MessageScreen title="Open this page from Local RAG">
        This address only works with the link from the app. In the Local RAG window, choose Local RAG → Open in browser.
      </MessageScreen>
    );
  }
  return (
    <MessageScreen title={error.kind === "unreachable" ? "Local RAG isn't running" : "Local RAG couldn't open the folder"}>
      <p>{error.kind === "unreachable" ? "Start the app, then try again." : error.message}</p>
      <Button className="mt-4" onClick={retry}>
        Try again
      </Button>
    </MessageScreen>
  );
}
