import { MessageScreen } from "@/components/message-screen";

export function ChatScreen({ folder, title }: { folder: string; title: string | null }) {
  return (
    <MessageScreen title={title ?? `Ask about the files in ${folder}`}>
      The chat screen is being built (#63).
    </MessageScreen>
  );
}
